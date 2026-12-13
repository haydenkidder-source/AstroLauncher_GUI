"""Poll the local save directory and parse stable files off the Qt thread."""

from dataclasses import dataclass
from datetime import datetime, timezone
from functools import partial
import os
from pathlib import Path
from queue import Empty, SimpleQueue
import re
import stat
from threading import Event, Thread
import time

from PySide6.QtCore import QObject, QTimer, Signal, Slot

from .snapshot import MAX_SAVE_BYTES, WorldSnapshot, parse_world


SAVE_NAME = re.compile(
    r"(.+)\$c?\d{4}\.\d{2}\.\d{2}-\d{2}\.\d{2}\.\d{2}\.savegame", re.IGNORECASE,
)
QUICK_POLL_MS = 250
SAVE_REQUEST_TIMEOUT = 60


@dataclass(frozen=True)
class _SaveFile:
    path: Path
    mtime_ns: int
    size_bytes: int

    def matches_disk(self):
        info = self.path.stat()
        return (stat.S_ISREG(info.st_mode) and info.st_mtime_ns == self.mtime_ns
                and info.st_size == self.size_bytes)


def _read_save(save_file, parse, results):
    snapshot = error = None
    try:
        if save_file.size_bytes > MAX_SAVE_BYTES:
            error = f"{save_file.path.name} exceeds the 256 MiB save limit."
        elif save_file.matches_disk():
            start = time.monotonic()
            summary, inventory, warnings, *estimate = parse(save_file.path)
            if save_file.matches_disk():
                snapshot = WorldSnapshot(
                    save_file.path.name, save_file.mtime_ns / 1e9, save_file.size_bytes,
                    datetime.now(timezone.utc), time.monotonic() - start, summary, inventory, warnings,
                    attachment=estimate[0] if estimate else None, mtime_ns=save_file.mtime_ns,
                )
    except FileNotFoundError:
        error = f"{save_file.path.name} disappeared while being read."
    except Exception as exc:
        # Parser exceptions can include data from inside the save.
        error = f"Could not parse {save_file.path.name} ({type(exc).__name__})."
    results.put((snapshot, error))


def _scan_saves(directory, active, results):
    newest = preferred = None
    paths = set()
    error = None
    try:
        with os.scandir(directory) as entries:
            for entry in entries:
                if not entry.name.lower().endswith(".savegame"):
                    continue
                try:
                    info = entry.stat()
                except FileNotFoundError:
                    continue
                if not stat.S_ISREG(info.st_mode):
                    continue
                candidate = _SaveFile(Path(entry.path), info.st_mtime_ns, info.st_size)
                paths.add(candidate.path)
                key = candidate.mtime_ns, entry.name
                if newest is None or key > (newest.mtime_ns, newest.path.name):
                    newest = candidate
                match = SAVE_NAME.fullmatch(entry.name)
                if match and match[1].casefold() == active:
                    if preferred is None or key > (preferred.mtime_ns, preferred.path.name):
                        preferred = candidate
    except (FileNotFoundError, NotADirectoryError):
        pass
    except OSError:
        error = "Could not scan the world save directory."
    results.put((newest, preferred, paths, error))


def _run_tasks(tasks, stopping):
    while not stopping.is_set():
        task = tasks.get()
        if task is None or stopping.is_set():
            return
        function, args = task
        function(*args)


class SaveWatcher(QObject):
    snapshotReady = Signal(object)
    error = Signal(str)

    def __init__(self, server_folder, get_save_name=lambda: None, *, parse=None, classifier=None,
                 poll_interval_ms=5000, stable_ms=2000, parent=None):
        """Start watching. The injected parser accepts a Path and runs in a worker."""
        super().__init__(parent)
        self.server_folder = Path(server_folder)
        self.directory = self.server_folder / "Astro" / "Saved" / "SaveGames"
        self._get_save_name = get_save_name
        self._parse = partial(parse_world, classifier=classifier) if parse is None else parse
        self._poll_interval_ms = poll_interval_ms
        self._stable_seconds = stable_ms / 1000
        self._candidate = None
        self._stable_since = 0
        self._processed = {}
        self._force = False
        self._expected_until = 0
        self._expected_mtime = 0
        self._folder_error = None
        self._working = False
        self._results = SimpleQueue()
        self._scan_results = SimpleQueue()
        self._scan_pending = False
        self._tasks = SimpleQueue()
        self._stopping = Event()
        Thread(target=_run_tasks, args=(self._tasks, self._stopping),
               name="AstroSaveWatcher", daemon=True).start()
        self._timer = QTimer(self, singleShot=True)
        self._timer.timeout.connect(self._poll)
        self._timer.start(0)

    @Slot()
    def stop(self):
        """Stop polling and discard any result still being parsed."""
        self._timer.stop()
        self._stopping.set()
        self._tasks.put(None)
        self._get_save_name = None

    @Slot()
    def request_refresh(self):
        """Immediately check for a save and re-read it once stable."""
        self._force = True
        self._poll()

    @Slot()
    def expect_new_save(self):
        """Check quickly for the file created by a launcher save command."""
        if self._stopping.is_set():
            return
        self._expected_until = time.monotonic() + SAVE_REQUEST_TIMEOUT
        self._expected_mtime = time.time_ns()
        self._timer.start(min(self._poll_interval_ms, QUICK_POLL_MS))

    def _poll(self):
        if self._stopping.is_set():
            return
        snapshot = error = None
        if self._working:
            try:
                snapshot, error = self._results.get_nowait()
                self._working = False
            except Empty:
                pass

        now = time.monotonic()
        if not self._scan_pending and not self._working:
            active = (self._get_save_name() or "").casefold()
            self._tasks.put((_scan_saves, (self.directory, active, self._scan_results)))
            self._scan_pending = True
        try:
            newest, preferred, paths, scan_error = self._scan_results.get_nowait()
            self._scan_pending = False
        except Empty:
            self._timer.start(min(self._poll_interval_ms, QUICK_POLL_MS if self._working else 15))
            if error:
                self.error.emit(error)
            if snapshot is not None:
                self.snapshotReady.emit(snapshot)
            return
        if scan_error is None:
            self._processed = {path: version for path, version in self._processed.items() if path in paths}
        candidate = newest if self._force else preferred or newest
        if candidate != self._candidate:
            self._candidate = candidate
            self._stable_since = now
        if self._expected_until and candidate is not None and candidate.mtime_ns >= self._expected_mtime:
            self._expected_until = 0

        pending = candidate is not None and (
            self._force or candidate != self._processed.get(candidate.path)
        )
        if pending and not self._working and now - self._stable_since >= self._stable_seconds:
            self._processed[candidate.path] = candidate
            self._force = False
            self._working = True
            self._tasks.put((_read_save, (candidate, self._parse, self._results)))
        elif candidate is None and self._force:
            self._force = False
            if scan_error is None:
                scan_error = "No world save file found."

        fast = pending or self._working or now < self._expected_until
        self._timer.start(min(self._poll_interval_ms, QUICK_POLL_MS) if fast else self._poll_interval_ms)
        previous_scan_error, self._folder_error = self._folder_error, scan_error
        if scan_error and scan_error != previous_scan_error:
            self.error.emit(scan_error)
        if error:
            self.error.emit(error)
        if snapshot is not None:
            self.snapshotReady.emit(snapshot)
