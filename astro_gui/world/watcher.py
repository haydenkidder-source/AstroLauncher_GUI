"""Poll the local save directory and parse stable files off the Qt thread."""

from functools import partial
import os
from pathlib import Path
from queue import Empty, SimpleQueue
import stat
from threading import Event, Lock, Thread
import time

from PySide6.QtCore import QObject, QTimer, Signal, Slot

from .backfill import BACKFILL_ENABLED, backfill_history
from .snapshot import MAX_SAVE_BYTES, SAVE_NAME, SaveFile, parse_world


QUICK_POLL_MS = 250
SAVE_REQUEST_TIMEOUT = 60
BACKFILL_POLL_MS = 250
# The game server can hold a save open while it writes. Wait for it instead of giving up.
READ_ATTEMPTS = 4
READ_RETRY_SECONDS = 2.0


def _read_save(save_file, parse, results, read_lock=None, live_pending=None, stopping=None):
    """Read one save and put (snapshot, error, retry) on results.

    The game server can hold a save open while it writes, which raises OSError here.
    That is retried a few times, without holding the read lock. If it persists, retry
    is the save file, so the watcher reads that version again instead of skipping it.
    """
    snapshot = error = retry = None
    try:
        if save_file.size_bytes > MAX_SAVE_BYTES:
            error = f"{save_file.path.name} exceeds the 256 MiB save limit."
        for attempt in range(READ_ATTEMPTS if error is None else 0):
            try:
                if read_lock is None:
                    snapshot = save_file.read(parse)
                else:
                    # Backfill waits for this lock, so one save is decoded at a time.
                    with read_lock:
                        snapshot = save_file.read(parse)
                break
            except FileNotFoundError:
                raise
            except OSError:
                if attempt + 1 == READ_ATTEMPTS:
                    error = f"Could not read {save_file.path.name} (the file may be in use)."
                    retry = save_file
                elif (stopping or Event()).wait(READ_RETRY_SECONDS):
                    break
    except FileNotFoundError:
        error = f"{save_file.path.name} disappeared while being read."
    except Exception as exc:
        # Parser exceptions can include data from inside the save.
        error = f"Could not parse {save_file.path.name} ({type(exc).__name__})."
    finally:
        if live_pending is not None:
            live_pending.clear()
    results.put((snapshot, error, retry))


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
                candidate = SaveFile(Path(entry.path), info.st_mtime_ns, info.st_size)
                paths.add(candidate.path)
                key = candidate.mtime_ns, entry.name
                if newest is None or key > (newest.mtime_ns, newest.path.name):
                    newest = candidate
                match = SAVE_NAME.fullmatch(entry.name)
                # Autosaves carry a timestamp. A manual or renamed save is just <name>.savegame.
                family = (match[1] if match else entry.name[:-len(".savegame")]).casefold()
                if active and family == active:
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
    backfillProgress = Signal(int, int)  # (done, total); total 0 means no import is running

    def __init__(self, server_folder, get_save_name=lambda: None, *, parse=None, classifier=None,
                 poll_interval_ms=5000, stable_ms=2000, backfill=False, parent=None):
        """Start watching. The injected parser accepts a Path and runs in a worker.

        With backfill=True, older saves are imported once on a separate worker.
        """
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
        self._backfill = backfill and BACKFILL_ENABLED
        self._backfill_started = False
        self._backfill_progress = SimpleQueue()
        self._read_lock = Lock()
        self._live_pending = Event()
        self._progress_timer = QTimer(self, interval=BACKFILL_POLL_MS)
        self._progress_timer.timeout.connect(self._emit_backfill_progress)
        Thread(target=_run_tasks, args=(self._tasks, self._stopping),
               name="AstroSaveWatcher", daemon=True).start()
        self._timer = QTimer(self, singleShot=True)
        self._timer.timeout.connect(self._poll)
        self._timer.start(0)

    @Slot()
    def stop(self):
        """Stop polling and discard any result still being parsed."""
        self._timer.stop()
        self._progress_timer.stop()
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
                snapshot, error, retry = self._results.get_nowait()
                self._working = False
                if retry is not None and self._processed.get(retry.path) == retry:
                    del self._processed[retry.path]  # The read failed, so try this version again.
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
            self._live_pending.set()
            self._tasks.put((_read_save, (candidate, self._parse, self._results,
                                          self._read_lock, self._live_pending, self._stopping)))
        elif candidate is None and self._force:
            self._force = False
            if scan_error is None:
                scan_error = "No world save file found."

        if self._backfill and not self._backfill_started and candidate is not None:
            self._start_backfill(candidate, (self._get_save_name() or "").casefold())
        fast = pending or self._working or now < self._expected_until
        self._timer.start(min(self._poll_interval_ms, QUICK_POLL_MS) if fast else self._poll_interval_ms)
        previous_scan_error, self._folder_error = self._folder_error, scan_error
        if scan_error and scan_error != previous_scan_error:
            self.error.emit(scan_error)
        if error:
            self.error.emit(error)
        if snapshot is not None:
            self.snapshotReady.emit(snapshot)

    def _start_backfill(self, current, active):
        self._backfill_started = True
        Thread(target=backfill_history, name="AstroSaveBackfill", daemon=True, args=(
            self.server_folder, self.directory, current, active, self._parse, self._read_lock,
            self._live_pending, self._stopping, self._backfill_progress)).start()
        self._progress_timer.start()

    def _emit_backfill_progress(self):
        latest, finished = None, False
        try:
            while True:
                item = self._backfill_progress.get_nowait()
                if item is None:
                    finished = True
                    break
                latest = item
        except Empty:
            pass
        if latest is not None:
            self.backfillProgress.emit(*latest)
        if finished:
            self._progress_timer.stop()
            self.backfillProgress.emit(0, 0)
