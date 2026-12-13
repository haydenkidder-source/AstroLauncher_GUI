"""Exercise the local history without a launcher or a save file."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest
from unittest.mock import patch

from astro_gui.api_client import ServerSnapshot
from astro_gui.world.history import HEALTH_RETENTION_SECONDS, WorldHistory
from astro_gui.world.load_report import build_report
from astro_gui.world.snapshot import WorldSnapshot


NOW = 1_800_000_000


def utc(ts):
    return datetime.fromtimestamp(ts, timezone.utc)


def world(ts, zinc=1, other=0):
    inventory = ([{"class": "ResourceNugget_Zinc_C", "category": "resource_nugget"}] * zinc
                 + [{"class": "Fixture_C", "category": "other"}] * other)
    return WorldSnapshot("test.savegame", ts - 1, 500, utc(ts), 0.1,
                         {"actor_count": len(inventory), "tether_count": 2}, inventory, 0)


def health(ts, fps=42, players=2, reachable=True):
    return ServerSnapshot(reachable, launcher_status="ready", avg_fps=fps,
                          players_in_game=players, players_known=4, fetched_at=utc(ts))


class WorldHistoryTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        clock = patch("astro_gui.world.history.time.time", return_value=NOW)
        self.clock = clock.start()
        self.addCleanup(clock.stop)
        self.history = WorldHistory(self.root)

    def test_open_reopen_and_query_counts(self):
        self.assertEqual(self.history.path.resolve(),
                         (self.root / "AstroLauncherGUI" / "history.sqlite").resolve())
        self.assertTrue(self.history.path.is_file())
        self.assertIsNone(self.history.latest_snapshot())
        self.assertEqual(self.history.series("total_actors"), [])
        newest = self.history.record_world_snapshot(world(NOW, 2))
        self.history.record_world_snapshot(world(NOW - 60, 0, 3))
        reopened = WorldHistory(self.root)
        latest = reopened.latest_snapshot()
        self.assertEqual(latest["id"], newest)
        self.assertEqual(latest["save_file"], "test.savegame")
        self.assertEqual(latest["class_counts"], {"ResourceNugget_Zinc_C": 2})
        self.assertEqual(latest["loose_candidates"]["by_mineral"], {"Zinc": 2})
        self.assertFalse(latest["loose_candidates"]["attachment_information_available"])
        self.assertEqual(reopened.series("total_actors", utc(NOW)), [(NOW, 2)])
        self.assertEqual(reopened.series("tether_count"), [(NOW - 60, 2), (NOW, 2)])
        self.assertEqual(reopened.series("category:other"), [(NOW - 60, 3), (NOW, 0)])
        self.assertEqual(reopened.series("class:ResourceNugget_Zinc_C"), [(NOW - 60, 0), (NOW, 2)])
        self.assertEqual(reopened.series("mineral:Zinc"), reopened.series("loose_candidates"))
        self.assertEqual(reopened.series("nuggets"), reopened.series("loose_candidates"))
        self.assertEqual(build_report(world(NOW + 60, 4), latest)["deltas"]["loose_candidates"], 2)
        with self.assertRaises(ValueError):
            reopened.series("nonexistent")
        custom = WorldHistory(self.root, db_path=self.root / "custom" / "history.sqlite")
        self.assertTrue(custom.path.is_file())
        self.assertIsNone(custom.latest_snapshot())

    def test_legacy_history_excludes_world_scenery_from_trends(self):
        row_id = self.history.record_world_snapshot(world(NOW, 2))
        loose = self.history.latest_snapshot()["loose_candidates"]
        del loose["by_category"]
        scenery = "Item_ModernPOI_Wrecked_DropshipDoor_C"
        loose["total"] += 2
        loose["by_class"][scenery] = 2
        loose["unverified_nuggets_by_class"][scenery] = 1
        with closing(sqlite3.connect(self.history.path)) as connection, connection:
            connection.execute("UPDATE world_snapshots SET loose_candidates_json = ? WHERE id = ?",
                               (json.dumps(loose), row_id))
        restored = self.history.latest_snapshot()["loose_candidates"]
        self.assertEqual(restored["by_category"], {"Resource nuggets": 2})
        self.assertEqual(self.history.series("loose_candidates"), [(NOW, 2)])
        self.assertEqual(self.history.series("nuggets"), [(NOW, 2)])

    def test_downsample_reachable_polls_at_least_ten_seconds_apart(self):
        start = NOW - 70
        self.assertFalse(self.history.record_health(health(start, reachable=False)))
        self.assertTrue(self.history.record_health(health(start + 10)))
        self.assertFalse(self.history.record_health(health(start + 9.5, fps=10)))
        self.assertFalse(self.history.record_health(health(start + 19.5, fps=10)))
        self.assertTrue(self.history.record_health(health(start, fps=18)))
        self.assertTrue(self.history.record_health(health(start + 20, fps=32)))
        self.assertEqual(self.history.series("avg_fps"), [(start, 18), (start + 10, 42), (start + 20, 32)])
        self.assertEqual(self.history.series("players_known", start + 10), [(start + 10, 4), (start + 20, 4)])

    def test_health_summary_excludes_idle_and_missing_data(self):
        for offset, fps, players in ((80, 1, 2), (70, 61, 0), (60, 3.5, 3), (50, None, 1),
                                     (40, 40, None), (30, 25, 1), (20, 50, 2), (10, 15, 1)):
            self.assertTrue(self.history.record_health(health(NOW - offset, fps, players)))
        self.assertEqual(self.history.series("active_fps", NOW - 70), [
            (NOW - 70, None), (NOW - 60, None), (NOW - 50, None), (NOW - 40, None),
            (NOW - 30, 25), (NOW - 20, 50), (NOW - 10, 15),
        ])
        result = self.history.health_summary(timedelta(seconds=70), fps_below=25)
        self.assertEqual(result, {"samples": 7, "idle_samples": 2, "unknown_samples": 2,
                                  "active_samples": 3, "avg_fps": 30, "min_fps": 15,
                                  "max_fps": 50, "low_fps_samples": 1})
        self.assertIsNone(self.history.health_summary()["low_fps_samples"])
        self.assertIsNone(self.history.health_summary(5)["avg_fps"])

    def test_prune_health_and_keep_old_world_counts_and_marks(self):
        cutoff = NOW - HEALTH_RETENTION_SECONDS
        self.clock.return_value = NOW - 60
        for ts in (cutoff - 21, cutoff - 10, cutoff, cutoff + 10):
            self.assertTrue(self.history.record_health(health(ts)))
        world_id = self.history.record_world_snapshot(world(cutoff - 60))
        self.history.mark_lag("retained observation")
        self.clock.return_value = NOW
        self.assertEqual(self.history.series("avg_fps"), [(cutoff, 42), (cutoff + 10, 42)])
        self.assertEqual(self.history.prune(), 2)
        self.assertEqual(self.history.prune(), 0)
        self.assertFalse(self.history.record_health(health(cutoff - 30)))
        self.assertEqual(self.history.latest_snapshot()["id"], world_id)
        self.assertEqual(self.history.compare_lag_to_baseline()["lag_marks"], 1)
        self.clock.return_value = NOW + 1
        self.assertTrue(self.history.record_health(health(NOW)))
        self.clock.return_value = NOW + 11
        reopened = WorldHistory(self.root)
        with closing(sqlite3.connect(reopened.path)) as connection:
            self.assertEqual(connection.execute("SELECT ts FROM health_samples").fetchall(), [(NOW,)])
            self.assertEqual(connection.execute("SELECT note FROM lag_marks").fetchone()[0],
                             "retained observation")

    def test_concurrent_writes_from_separate_connections(self):
        histories = [self.history, WorldHistory(self.root)]
        start = Barrier(2)

        def write(worker):
            history = histories[worker]
            start.wait(timeout=5)
            ids = [history.record_world_snapshot(world(NOW + 2 * index + worker))
                   for index in range(12)]
            return ids, history.record_health(health(NOW))

        with ThreadPoolExecutor(max_workers=2) as pool:
            first, second = pool.map(write, range(2))
        self.assertEqual(len(set(first[0] + second[0])), 24)
        self.assertEqual(len(self.history.series("total_actors")), 24)
        self.assertEqual([first[1], second[1]].count(True), 1)
        self.assertEqual(self.history.series("avg_fps"), [(NOW, 42)])

    def test_lag_comparison_uses_nearest_save_and_zero_for_absent_classes(self):
        for offset, zinc, other in ((0, 9, 0), (10, 0, 2), (20, 3, 0), (30, 0, 1), (40, 3, 0)):
            self.history.record_world_snapshot(world(NOW + offset, zinc, other))
        for offset in (5, 22, 23):  # The tie at five picks the earlier snapshot.
            self.clock.return_value = NOW + offset
            self.history.mark_lag()
        result = self.history.compare_lag_to_baseline()
        self.assertEqual(result["status"], "ok")
        self.assertEqual((result["lag_samples"], result["lag_snapshot_count"], result["baseline_samples"]),
                         (3, 2, 3))
        self.assertEqual(result["categories"]["resource_nugget"], {"lag_average": 5, "baseline_average": 1})
        self.assertEqual(result["classes"]["Fixture_C"], {"lag_average": 0, "baseline_average": 1})

    def test_lag_comparison_requires_marks_snapshots_and_a_baseline(self):
        for offset in range(5):
            self.history.record_world_snapshot(world(NOW + offset))
        self.history.mark_lag()
        self.assertEqual(self.history.compare_lag_to_baseline()["status"], "not enough data")
        other = WorldHistory(db_path=self.root / "small.sqlite")
        other.mark_lag()
        other.mark_lag()
        for offset in range(4):
            other.record_world_snapshot(world(NOW + offset))
        result = other.compare_lag_to_baseline()
        self.assertEqual((result["status"], result["lag_marks"], result["snapshot_count"]),
                         ("not enough data", 2, 4))
        for offset in range(1, 5):
            self.clock.return_value = NOW + offset
            self.history.mark_lag()
        result = self.history.compare_lag_to_baseline()
        self.assertEqual((result["status"], result["baseline_samples"]), ("not enough data", 0))
