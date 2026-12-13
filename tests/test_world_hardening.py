"""Regression tests for World page review findings: bad saves, bad numbers, locked files."""

from datetime import datetime, timezone
import math
import os
from pathlib import Path
import sqlite3
from contextlib import closing
from queue import Empty, SimpleQueue
from tempfile import TemporaryDirectory
from threading import Event
import time
import unittest
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"

try:
    from PySide6.QtWidgets import QApplication
except ImportError:
    raise unittest.SkipTest("PySide6 is not importable")

from astro_gui.api_client import ServerSnapshot
from astro_gui.world import snapshot as snapshot_module, watcher as watcher_module
from astro_gui.world.history import WorldHistory
from astro_gui.world.page_data import WorldPageData
from astro_gui.world.snapshot import SaveFile, WorldSnapshot, parse_world
from astro_gui.world.watcher import SaveWatcher
from astro_gui.world_chart import TrendChart


NOW = 1_800_000_000


def utc(ts):
    return datetime.fromtimestamp(ts, timezone.utc)


def world(ts=NOW, *, name="test.savegame", size=500, mtime_ns=100):
    inventory = [{"class": "ResourceNugget_Zinc_C", "category": "resource_nugget"}] * 2
    return WorldSnapshot(name, ts - 1, size, utc(ts), 0.1,
                         {"actor_count": 2, "tether_count": 2}, inventory, 0, mtime_ns=mtime_ns)


def health(ts=NOW, **fields):
    fields = dict(avg_fps=42, players_in_game=2, players_known=4) | fields
    return ServerSnapshot(True, launcher_status="ready", fetched_at=utc(ts), **fields)


class MissingActorTableTests(unittest.TestCase):
    def test_envelope_without_a_decoded_actor_table_is_a_parse_error(self):
        for world_section in ({}, {"actors": [], "objects": []}):
            save = {"warnings": [], "world": world_section}
            with patch.object(snapshot_module.astro_save, "load_save", return_value=save):
                with self.assertRaises(ValueError):
                    parse_world(Path("x.savegame"))

    def test_read_reports_an_error_and_returns_no_snapshot(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "Crew.savegame"
            path.write_bytes(b"x")
            info = path.stat()
            save_file = SaveFile(path, info.st_mtime_ns, info.st_size)
            results = SimpleQueue()
            with patch.object(snapshot_module.astro_save, "load_save",
                              return_value={"warnings": [], "world": {}}):
                watcher_module._read_save(save_file, parse_world, results)
            snapshot, error, retry = results.get_nowait()
            self.assertIsNone(snapshot)
            self.assertIsNone(retry)
            self.assertIn("Could not parse Crew.savegame", error)


class HistoryIngestionTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.history = WorldHistory(self.root)

    def test_out_of_range_numbers_are_stored_safely(self):
        self.assertTrue(self.history.record_health(health(
            NOW, avg_fps=math.inf, players_in_game=10 ** 20, players_known=-10 ** 20)))
        with closing(sqlite3.connect(self.history.path)) as connection:
            row = connection.execute(
                "SELECT avg_fps, players_in_game, players_known FROM health_samples").fetchone()
        self.assertEqual(row, (None, None, None))
        snapshot = world(NOW, size=10 ** 20)
        object.__setattr__(snapshot, "parse_seconds", math.nan)
        self.history.record_world_snapshot(snapshot)
        latest = self.history.latest_snapshot()
        self.assertEqual(latest["size_bytes"], 2 ** 63 - 1)
        self.assertEqual(latest["parse_seconds"], 0.0)

    def test_unchanged_save_is_recorded_once_and_a_changed_save_again(self):
        first = self.history.record_world_snapshot(world(NOW))
        self.assertEqual(self.history.record_world_snapshot(world(NOW + 30)), first)  # refresh
        self.assertEqual(self.history.record_world_snapshot(world(NOW + 60, name="TEST.savegame")), first)
        self.assertEqual(self.history.snapshot_count(), 1)
        self.history.record_world_snapshot(world(NOW + 90, size=501))  # same mtime, new size
        self.history.record_world_snapshot(world(NOW + 120, mtime_ns=5))  # new mtime
        self.assertEqual(self.history.snapshot_count(), 3)


class WorkerSurvivalTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.data = WorldPageData(Path(directory.name))
        self.addCleanup(self.data.stop)
        self.root = Path(directory.name)

    def next_result(self, wanted, timeout=5):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                action, value = self.data.results.get(timeout=0.05)
            except Empty:
                continue
            if action == wanted:
                return value
        self.fail(f"No {wanted!r} result")

    def test_huge_api_integer_does_not_kill_the_worker(self):
        self.next_result("initial")
        self.data.submit("health", health(time.time(), players_in_game=10 ** 20))
        self.next_result("trends")
        self.assertTrue(self.data.is_running())
        self.data.submit("settings", dict(enabled=True, loose_candidates=5, nuggets=None))
        self.assertEqual(self.next_result("settings")["loose_candidates"], 5)

    def test_unexpected_task_failure_is_reported_and_the_worker_keeps_running(self):
        self.next_result("initial")
        with patch.object(WorldHistory, "record_health", side_effect=OverflowError("boom")):
            self.data.submit("health", health(time.time()))
            self.next_result("history_error")
        self.assertTrue(self.data.is_running())
        self.data.submit("settings", dict(enabled=False, loose_candidates=None, nuggets=None))
        self.next_result("settings")

    def test_refreshing_an_unchanged_save_shows_the_report_without_a_new_row(self):
        self.next_result("initial")
        for offset in (0, 30):
            self.data.submit("snapshot", world(time.time() + offset))
            self.assertEqual(self.next_result("report")[0]["total_actors"], 2)
            self.next_result("trends")
        self.assertEqual(WorldHistory(self.root).snapshot_count(), 1)


class WatcherTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.snapshots, self.errors, self.save_name = [], [], None
        patcher = patch.multiple(watcher_module, READ_RETRY_SECONDS=0.02, READ_ATTEMPTS=4)
        patcher.start()
        self.addCleanup(patcher.stop)

    def make_watcher(self, parse, **options):
        watcher = SaveWatcher(self.root, lambda: self.save_name, parse=parse,
                              poll_interval_ms=25, stable_ms=100, **options)
        watcher.snapshotReady.connect(self.snapshots.append)
        watcher.error.connect(self.errors.append)
        self.addCleanup(watcher.stop)
        return watcher

    def wait_for(self, predicate, timeout=5):
        deadline = time.monotonic() + timeout
        while not predicate():
            self.app.processEvents()
            if time.monotonic() > deadline:
                self.fail("Timed out")
            time.sleep(0.005)

    def create(self, watcher, name, data=b"data"):
        watcher.directory.mkdir(parents=True, exist_ok=True)
        path = watcher.directory / name
        path.write_bytes(data)
        return path

    def test_transient_sharing_violation_is_retried_off_the_gui_thread(self):
        calls = []

        def parse(path):
            calls.append(path.name)
            if len(calls) < 3:
                raise PermissionError("sharing violation")
            return {}, [], 0

        watcher = self.make_watcher(parse)
        self.create(watcher, "Crew.savegame")
        self.wait_for(lambda: bool(self.snapshots))
        self.assertEqual(len(calls), 3)
        self.assertEqual(self.errors, [])

    def test_persistent_failure_is_reported_and_the_same_version_is_read_again(self):
        unlocked = Event()
        calls = []

        def parse(path):
            calls.append(path.name)
            if not unlocked.is_set():
                raise PermissionError("locked")
            return {}, [], 0

        watcher = self.make_watcher(parse)
        self.create(watcher, "Crew.savegame")
        self.wait_for(lambda: bool(self.errors))
        self.assertIn("Crew.savegame", self.errors[0])
        self.assertEqual(self.snapshots, [])
        unlocked.set()  # no new write: the unchanged version must still be read
        self.wait_for(lambda: bool(self.snapshots))
        self.assertEqual(self.snapshots[0].file_name, "Crew.savegame")

    def test_plain_named_save_is_preferred_for_the_active_name(self):
        self.save_name = "CREW"
        reads = []

        def parse(path):
            reads.append(path.name)
            return {}, [], 0

        watcher = self.make_watcher(parse)
        plain = self.create(watcher, "crew.SaveGame")
        other = self.create(watcher, "Other.savegame")
        os.utime(plain, (1700000000, 1700000000))
        os.utime(other, (1700000100, 1700000100))
        self.wait_for(lambda: bool(self.snapshots))
        self.assertEqual(self.snapshots[0].file_name, plain.name)

    def test_backfill_waits_for_the_active_name_after_a_fallback_read(self):
        def parse(path):
            return {"actor_count": 0}, [], 0

        watcher = self.make_watcher(parse, backfill=True)
        progress = []
        watcher.backfillProgress.connect(lambda done, total: progress.append((done, total)))
        active = self.create(watcher, "Crew$2026.12.13-12.00.00.savegame")
        fallback = self.create(watcher, "Other$2026.12.13-12.00.00.savegame")
        os.utime(active, (1700000000, 1700000000))
        os.utime(fallback, (1700000010, 1700000010))
        backup = watcher.directory.parent / "Backup" / "SaveGames"
        backup.mkdir(parents=True)
        active_backup = backup / "Crew$2026.12.12-12.00.00.savegame"
        active_backup.write_bytes(b"backup")
        (backup / "Other$2026.12.12-12.00.00.savegame").write_bytes(b"backup")

        self.wait_for(lambda: bool(self.snapshots))
        self.assertEqual(self.snapshots[0].file_name, fallback.name)
        self.assertFalse(watcher._backfill_started)
        self.assertFalse((self.root / "AstroLauncherGUI").exists())

        self.save_name = "CREW"
        self.wait_for(lambda: progress[-1:] == [(0, 0)])
        saved = WorldHistory(self.root).recent_snapshots()
        self.assertEqual([(row["save_file"], row["backfilled"]) for row in saved], [(active_backup.name, 1)])


class ChartTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_non_finite_fps_and_timestamps_are_ignored(self):
        chart = TrendChart()
        chart.resize(400, 160)
        series = ([(NOW, 3), (math.nan, 4)], [(NOW, 1)],
                  [(NOW, 42), (NOW + 10, math.inf), (NOW + 20, math.nan), (math.inf, 50)])
        chart.set_trends(series, [NOW, math.inf])
        self.assertEqual(chart.series[2], [(NOW, 42), (NOW + 10, None), (NOW + 20, None)])
        self.assertEqual(chart.series[0], [(NOW, 3)])
        self.assertEqual(chart.marks, [NOW])
        self.assertTrue(all(map(math.isfinite, chart.timestamps)))
        self.assertEqual(chart.fps_max, 60)
        self.assertFalse(chart.grab().isNull())


if __name__ == "__main__":
    unittest.main()
