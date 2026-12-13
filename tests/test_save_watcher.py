"""Offscreen checks for save selection, debouncing, and worker recovery."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Lock, get_ident
import time
import unittest
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"

try:
    from PySide6.QtWidgets import QApplication
except ImportError:
    raise unittest.SkipTest("PySide6 is not importable")

from astro_gui.world import backfill
from astro_gui.world.history import WorldHistory
from astro_gui.world.watcher import SaveWatcher


SAMPLE = Path(__file__).resolve().parents[1] / "research" / "crew.savegame"


class SaveWatcherTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.snapshots = []
        self.errors = []
        self.reads = []
        self.save_name = None

    def make_watcher(self, **options):
        watcher = SaveWatcher(self.root, lambda: self.save_name, poll_interval_ms=25,
                              stable_ms=180, **options)
        watcher.snapshotReady.connect(self.snapshots.append)
        watcher.error.connect(self.errors.append)
        self.addCleanup(watcher.stop)
        return watcher

    def wait_for(self, predicate, timeout=4):
        deadline = time.monotonic() + timeout
        while True:
            self.app.processEvents()
            if predicate():
                return
            if time.monotonic() >= deadline:
                self.fail("Timed out waiting for the save watcher")
            time.sleep(0.005)

    def pump(self, milliseconds):
        until = time.monotonic() + milliseconds / 1000
        self.wait_for(lambda: time.monotonic() >= until)

    def parse(self, path):
        data = path.read_bytes()
        self.reads.append((path.name, data, get_ident()))
        if data == b"corrupt":
            raise ValueError("bad fixture")
        return {"length": len(data)}, [], 0

    def create(self, watcher, name, data):
        watcher.directory.mkdir(parents=True, exist_ok=True)
        path = watcher.directory / name
        path.write_bytes(data)
        return path

    def test_missing_folder_and_partial_writes_emit_once_off_thread(self):
        watcher = self.make_watcher(parse=self.parse)
        self.pump(240)
        self.assertEqual(self.errors, [])
        path = self.create(watcher, "Crew$2026.12.13-12.00.00.savegame", b"one")
        for part in (b"two", b"three", b"four"):
            self.pump(85)
            self.assertEqual(self.reads, [])
            with path.open("ab") as stream:
                stream.write(part)
        self.wait_for(lambda: bool(self.snapshots))
        self.pump(300)
        self.assertEqual(len(self.snapshots), 1)
        self.assertEqual(len(self.reads), 1)
        name, data, thread = self.reads[0]
        self.assertNotEqual(thread, get_ident())
        self.assertEqual(data, b"onetwothreefour")
        snapshot = self.snapshots[0]
        self.assertEqual(snapshot.file_name, name)
        self.assertEqual(snapshot.size_bytes, len(data))
        self.assertEqual(snapshot.summary, {"length": len(data)})
        self.assertEqual(snapshot.mtime, path.stat().st_mtime_ns / 1e9)

    def test_prefers_active_name_and_uses_mtime_then_falls_back(self):
        self.save_name = "crew"
        watcher = self.make_watcher(parse=self.parse)
        older = self.create(watcher, "Crew$2026.12.13-12.00.02.savegame", b"old")
        preferred = self.create(watcher, "Crew$c2026.12.13-12.00.01.savegame", b"active")
        newest = self.create(watcher, "Other.savegame", b"fallback")
        for index, path in enumerate((older, preferred, newest)):
            os.utime(path, (1700000000 + index, 1700000000 + index))
        self.wait_for(lambda: len(self.snapshots) == 1)
        self.assertEqual(self.snapshots[0].file_name, preferred.name)

        watcher.request_refresh()
        self.wait_for(lambda: len(self.snapshots) == 2)
        self.assertEqual(self.snapshots[1].file_name, newest.name)

        self.save_name = "missing"
        later = self.create(watcher, "Later.savegame", b"newest fallback")
        self.wait_for(lambda: len(self.snapshots) == 3)
        self.assertEqual(self.snapshots[2].file_name, later.name)

    def test_corrupt_file_is_reported_once_then_changed_file_recovers(self):
        watcher = self.make_watcher(parse=self.parse)
        path = self.create(watcher, "Crew.savegame", b"corrupt")
        self.wait_for(lambda: bool(self.errors))
        self.pump(300)
        self.assertEqual(len(self.errors), 1)
        self.assertEqual(self.snapshots, [])
        path.write_bytes(b"fixed")
        self.wait_for(lambda: bool(self.snapshots))
        self.assertEqual(self.snapshots[0].size_bytes, 5)

    def test_deleted_during_parse_recovers_on_next_save(self):
        entered = Event()
        release = Event()

        def parse(path):
            entered.set()
            release.wait(4)
            return self.parse(path)

        watcher = self.make_watcher(parse=parse)
        self.addCleanup(release.set)
        path = self.create(watcher, "Crew$2026.12.13-12.00.00.savegame", b"first")
        self.wait_for(entered.is_set)
        path.unlink()
        release.set()
        self.wait_for(lambda: bool(self.errors))
        self.assertIn("disappeared", self.errors[0])
        later = self.create(watcher, "Crew$2026.12.13-12.00.01.savegame", b"second")
        self.wait_for(lambda: bool(self.snapshots))
        self.assertEqual(self.snapshots[0].file_name, later.name)

    def test_newer_autosave_is_parsed_after_an_in_flight_read(self):
        entered = Event()
        release = Event()

        def parse(path):
            entered.set()
            release.wait(4)
            return self.parse(path)

        watcher = self.make_watcher(parse=parse)
        self.addCleanup(release.set)
        first = self.create(watcher, "Crew$2026.12.13-12.00.00.savegame", b"first")
        self.wait_for(entered.is_set)
        second = self.create(watcher, "Crew$2026.12.13-12.00.01.savegame", b"second")
        self.pump(220)
        release.set()
        self.wait_for(lambda: len(self.snapshots) == 2)
        self.assertEqual([snapshot.file_name for snapshot in self.snapshots], [first.name, second.name])

    def test_refresh_rereads_the_same_file_without_waiting_for_regular_poll(self):
        watcher = SaveWatcher(self.root, parse=self.parse, stable_ms=100)
        self.addCleanup(watcher.stop)
        watcher.snapshotReady.connect(self.snapshots.append)
        watcher.error.connect(self.errors.append)
        self.create(watcher, "Crew.savegame", b"original")
        self.wait_for(lambda: len(self.snapshots) == 1)
        watcher.request_refresh()
        self.wait_for(lambda: len(self.snapshots) == 2, timeout=1)
        self.assertEqual(self.snapshots[0].file_name, self.snapshots[1].file_name)
        self.assertEqual(len(self.reads), 2)

    def test_oversized_file_is_rejected_without_parsing(self):
        with patch("astro_gui.world.watcher.MAX_SAVE_BYTES", 4):
            watcher = self.make_watcher(parse=self.parse)
            self.create(watcher, "Crew.savegame", b"large")
            self.wait_for(lambda: bool(self.errors))
            self.assertIn("256 MiB", self.errors[0])
            self.assertEqual(self.reads, [])

    def backfill_fixture(self):
        backup = self.root / "Astro" / "Saved" / "Backup" / "SaveGames"
        saves = self.root / "Astro" / "Saved" / "SaveGames"
        backup.mkdir(parents=True)
        saves.mkdir(parents=True)
        (saves / "Crew$2026.12.13-12.00.00.savegame").write_bytes(b"live")
        (saves / "Crew$2026.12.13-11.00.00.savegame").write_bytes(b"older")
        (backup / "Crew$2026.12.12-10.00.00.savegame").write_bytes(b"backup")
        (backup / "Crew$2026.12.11-10.00.00.savegame").write_bytes(b"corrupt")
        for index, path in enumerate(sorted((*saves.iterdir(), *backup.iterdir()))):
            os.utime(path, (1700000000 + index, 1700000000 + index))
        os.utime(saves / "Crew$2026.12.13-12.00.00.savegame", (1800000000, 1800000000))
        self.save_name = "crew"

    def test_backfill_imports_older_saves_off_thread_one_parse_at_a_time(self):
        self.backfill_fixture()
        progress = []
        running, peak, threads = [0], [0], set()
        guard = Lock()

        def parse(path):
            with guard:
                running[0] += 1
                peak[0] = max(peak[0], running[0])
                threads.add(get_ident())
            try:
                time.sleep(0.05)
                return self.parse(path)
            finally:
                with guard:
                    running[0] -= 1

        with patch.object(backfill, "PAUSE_SECONDS", 0):
            watcher = self.make_watcher(parse=parse, backfill=True)
            watcher.backfillProgress.connect(lambda done, total: progress.append((done, total)))
            self.wait_for(lambda: progress[-1:] == [(0, 0)] and len(progress) > 2, timeout=8)
        self.assertEqual({total for _, total in progress[:-1]}, {3})  # updates are coalesced
        self.assertEqual(progress[-2], (3, 3))
        self.assertEqual(len(self.snapshots), 1)
        self.assertEqual(self.snapshots[0].file_name, "Crew$2026.12.13-12.00.00.savegame")
        self.assertEqual(peak[0], 1)
        self.assertNotIn(get_ident(), threads)
        history = WorldHistory(self.root)
        self.assertEqual(history.snapshot_count(), 2)  # the corrupt backup is skipped
        self.assertEqual(history.latest_snapshot()["backfilled"], 1)

    def test_backfill_is_off_by_default_and_by_its_flag(self):
        self.backfill_fixture()
        plain = self.make_watcher(parse=self.parse)
        self.wait_for(lambda: len(self.snapshots) == 1)
        self.pump(300)
        self.assertEqual(len(self.reads), 1)
        self.assertFalse(plain._backfill)
        with patch("astro_gui.world.watcher.BACKFILL_ENABLED", False):
            self.assertFalse(self.make_watcher(parse=self.parse, backfill=True)._backfill)
        self.assertFalse((self.root / "AstroLauncherGUI").exists())

    def test_parse_local_sample_in_place(self):
        if not SAMPLE.is_file():
            self.skipTest("local crew.savegame sample is unavailable")
        self.save_name = SAMPLE.stem
        watcher = self.make_watcher()
        watcher.directory = SAMPLE.parent
        self.wait_for(lambda: bool(self.snapshots), timeout=10)
        snapshot = self.snapshots[0]
        self.assertEqual(snapshot.file_name, SAMPLE.name)
        self.assertTrue(snapshot.summary["actor_table_complete"])
        self.assertEqual(snapshot.summary["actor_count"], len(snapshot.inventory))
        self.assertEqual(snapshot.summary["warning_count"], snapshot.warning_count)
