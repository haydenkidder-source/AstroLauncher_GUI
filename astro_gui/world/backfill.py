"""Import a limited batch of older saves on a low-priority worker."""

from datetime import datetime, timezone
import os
import sqlite3
from threading import Lock

from .history import WorldHistory
from .snapshot import MAX_SAVE_BYTES, SAVE_NAME, scan_save_files


# Master switch: set to False to ship without importing older saves.
BACKFILL_ENABLED = True
BACKFILL_MIN_SNAPSHOTS = 12
BACKFILL_LIMIT = 100
PAUSE_SECONDS = 0.25
_BACKFILL_LOCK = Lock()
_FAILED_VERSIONS = {}  # By history path, protected by _BACKFILL_LOCK.


def save_family(name):
    match = SAVE_NAME.fullmatch(name)
    return (match[1] if match else name[:-len(".savegame")]).casefold()


def _family_snapshot_count(history, family):
    # Count rows without reading the aggregate payloads, including rows from older schemas.
    with history._connect() as connection:
        return sum(count for name, count in connection.execute(
            "SELECT save_file, COUNT(*) FROM world_snapshots GROUP BY save_file"
        ) if save_family(name) == family)


def _candidates(directory, current, family, excluded, stopping):
    backup = directory.parent / "Backup" / "SaveGames"
    cutoff = (current.saved_at(), current.mtime_ns) if current else (datetime.now(timezone.utc), 0)
    seen = set(excluded)
    if current is not None:
        seen.add(current.version)
    files = []
    for folder in (directory, backup):
        try:
            for source in scan_save_files(folder):
                if stopping.is_set():
                    return []
                if source.size_bytes > MAX_SAVE_BYTES or source.version in seen:
                    continue
                if save_family(source.path.name) != family:
                    continue
                saved_at = source.saved_at()
                if (saved_at, source.mtime_ns) < cutoff:
                    files.append((saved_at, source))
                    seen.add(source.version)
        except OSError:
            continue
    files.sort(key=lambda pair: (pair[0], pair[1].mtime_ns, pair[1].path.name), reverse=True)
    return files[:BACKFILL_LIMIT]


def _lower_priority():
    if os.name != "nt":
        return
    try:
        from ctypes import WinDLL, c_int, wintypes

        kernel = WinDLL("kernel32", use_last_error=True)
        kernel.GetCurrentThread.restype = wintypes.HANDLE
        kernel.SetThreadPriority.argtypes = (wintypes.HANDLE, c_int)
        kernel.SetThreadPriority(kernel.GetCurrentThread(), -1)  # THREAD_PRIORITY_BELOW_NORMAL
    except Exception:
        # Running at normal priority is acceptable.
        pass


def _read_when_idle(source, parse, read_lock, live_pending, stopping):
    if source.size_bytes > MAX_SAVE_BYTES:
        return None
    while not stopping.wait(0.05):
        if live_pending.is_set() or not read_lock.acquire(blocking=False):
            continue
        try:
            if not live_pending.is_set() and not stopping.is_set():
                return source.read(parse)
        finally:
            read_lock.release()
    return None


def backfill_history(folder, directory, current, active, parse, read_lock, live_pending, stopping, progress):
    """Run one cancellable import batch. A running decode can finish in memory."""
    if not active:
        progress.put(None)
        return
    family = active.casefold()
    if current is not None and save_family(current.path.name) != family:
        current = None
    while not stopping.is_set():
        if _BACKFILL_LOCK.acquire(timeout=0.05):
            break
    else:
        return
    try:
        _lower_priority()
        history = WorldHistory(folder)
        if _family_snapshot_count(history, family) >= BACKFILL_MIN_SNAPSHOTS:
            return
        failed = _FAILED_VERSIONS.setdefault(history.path, set())
        files = _candidates(directory, current, family, history.recorded_sources() | failed, stopping)
        if not files:
            return
        progress.put((0, len(files)))
        for index, (saved_at, source) in enumerate(files, 1):
            if stopping.is_set():
                return
            try:
                snapshot = _read_when_idle(source, parse, read_lock, live_pending, stopping)
            except OSError:
                # A backup may be temporarily unreadable or removed during retention.
                snapshot = None
            except Exception:
                failed.add(source.version)
                snapshot = None
            if stopping.is_set():
                return
            if snapshot is not None:
                try:
                    history.record_world_snapshot(snapshot, historical_at=saved_at)
                except sqlite3.Error:
                    return
                except Exception:
                    # An unusable parse result is skipped like a corrupt file.
                    failed.add(source.version)
                finally:
                    snapshot = None
            progress.put((index, len(files)))
            stopping.wait(PAUSE_SECONDS)
    except (OSError, sqlite3.Error):
        return
    finally:
        _BACKFILL_LOCK.release()
        progress.put(None)
