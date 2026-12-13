"""Estimated loose counts in history, the report, and the older-save backfill."""

from contextlib import closing
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
from queue import SimpleQueue
from tempfile import TemporaryDirectory
from threading import Event, Lock, Thread
import time
import unittest
from unittest.mock import patch
from weakref import ref

from astro_gui.world import backfill, load_report, snapshot as snapshot_module
from astro_gui.world.history import WorldHistory
from astro_gui.world.snapshot import SaveFile, WorldSnapshot, estimate_attachment, parse_world


NOW = 1_800_000_000
ZINC = "ResourceNugget_Zinc_C"


def utc(ts):
    return datetime.fromtimestamp(ts, timezone.utc)


def rows(*spec):
    """Each entry is (class, category, planet, state)."""
    inventory = [{"class": kind, "category": category, "planet": planet, "x": 1000 * index, "y": 0, "z": 0}
                 for index, (kind, category, planet, _) in enumerate(spec)]
    return inventory, [{"state": state, "confidence": "high"} for *_, state in spec]


def estimated(ts, *spec, name="Crew$2026.12.13-12.00.00.savegame", mtime_ns=None):
    inventory, classified = rows(*spec)
    return WorldSnapshot(name, ts - 1, 500, utc(ts), 0.1, {"actor_count": len(inventory), "tether_count": 2},
                         inventory, 0, estimate_attachment(inventory, classified), mtime_ns)


def plain(ts, count=2):
    inventory = [{"class": ZINC, "category": "resource_nugget", "planet": "Sylva"}] * count
    return WorldSnapshot("plain.savegame", ts - 1, 500, utc(ts), 0.1,
                         {"actor_count": count, "tether_count": 2}, inventory, 0)


ARRIVAL = (
    (ZINC, "resource_nugget", "Sylva", "loose"), (ZINC, "resource_nugget", "Sylva", "loose"),
    ("ResourceNugget13_C", "resource_nugget", "Desolo", "stored"), ("Dynamite_C", "tool", "Sylva", "loose"),
    ("Crate_C", "storage", "Desolo", "attached"), ("Rock_C", "other", "Desolo", "natural"),
    ("Mystery_C", "other", "Desolo", "unknown"),
)
SETTLED = (
    (ZINC, "resource_nugget", "Sylva", "stored"), (ZINC, "resource_nugget", "Sylva", "stored"),
    ("ResourceNugget13_C", "resource_nugget", "Desolo", "stored"), ("Dynamite_C", "tool", "Sylva", "loose"),
)


class EstimateTests(unittest.TestCase):
    def test_classifier_results_are_aggregated_without_raw_inventory(self):
        world = estimated(NOW, *ARRIVAL)
        counts = world.attachment.counts
        self.assertEqual(counts["by_state"], dict(loose=3, attached=1, stored=1, natural=1, unknown=1))
        self.assertEqual(counts["nuggets_by_mineral"], {"Zinc": {"loose": 2}, "Organic": {"stored": 1}})
        self.assertEqual(counts["by_planet"]["Sylva"], {"loose": 3})
        self.assertEqual(counts["by_category"]["tool"], {"loose": 1})
        self.assertEqual(counts["by_confidence"], {"high": 7})
        self.assertEqual(len(world.attachment.loose_actors), 3)
        with self.assertRaises(ValueError):
            estimate_attachment(world.inventory, [])

    def test_report_uses_loose_state_only_and_exposes_unknown_count(self):
        report = load_report.build_report(estimated(NOW, *ARRIVAL))
        loose = report["loose_candidates"]
        self.assertTrue(loose["attachment_information_available"])
        self.assertEqual(loose["total"], 3)
        self.assertEqual(loose["by_category"], {"Resource nuggets": 2, "Explosives": 1})
        self.assertEqual(loose["by_mineral"], {"Zinc": 2})
        self.assertEqual(report["unknown_state_count"], 1)
        self.assertEqual(report["top_hotspots"][0]["planet"], "Sylva")
        self.assertEqual(report["top_hotspots"][0]["count"], 3)
        self.assertIn(load_report.ESTIMATED_CAVEAT, report["warnings"])

    def test_deltas_against_a_candidate_only_read_are_withheld(self):
        report = load_report.build_report(estimated(NOW, *ARRIVAL), plain(NOW - 60))
        self.assertIsNone(report["deltas"]["loose_candidates"])
        self.assertIsNone(report["deltas"]["by_mineral"])
        report = load_report.build_report(estimated(NOW, *SETTLED), estimated(NOW - 60, *ARRIVAL))
        self.assertEqual(report["deltas"]["loose_candidates"], -2)
        self.assertEqual(report["deltas"]["by_mineral"], {"Zinc": -2})

    def test_fallback_without_a_classifier_result_keeps_the_candidate_logic(self):
        report = load_report.build_report(plain(NOW))
        self.assertFalse(report["loose_candidates"]["attachment_information_available"])
        self.assertIsNone(report["unknown_state_count"])
        self.assertIsNone(report["attachment_counts"])
        self.assertEqual(report["loose_candidates"]["total"], 2)
        self.assertIn("Attachment information is unavailable", " ".join(report["warnings"]))

    def test_parse_world_injects_classifier_and_survives_its_failure(self):
        inventory, classified = rows(*ARRIVAL)
        save = {"warnings": [1, 2]}
        summary = {"format_version": 52, "actor_table_complete": True}
        with patch.object(snapshot_module.astro_save, "load_save", return_value=save), \
                patch.object(snapshot_module.astro_save, "summarize", return_value=summary), \
                patch.object(snapshot_module.actors, "actor_inventory", return_value=inventory):
            seen = []

            def classifier(data, actors):
                seen.append((data, actors))
                return classified

            *_, warnings, result = parse_world(Path("x.savegame"), classifier=classifier)
            self.assertEqual(warnings, 2)
            self.assertEqual(result.counts["by_state"]["loose"], 3)
            self.assertEqual(seen[0][0], save)

            def broken(data, actors):
                raise ValueError("private save contents")

            self.assertIsNone(parse_world(Path("x.savegame"), classifier=broken)[3])
            self.assertIsNone(parse_world(Path("x.savegame"), classifier=lambda *_: classified[:1])[3])
            summary["actor_table_complete"] = False
            self.assertIsNone(parse_world(Path("x.savegame"), classifier=classifier)[3])


class HistoryEstimateTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        clock = patch("astro_gui.world.history.time.time", return_value=NOW)
        clock.start()
        self.addCleanup(clock.stop)
        self.history = WorldHistory(self.root)

    def test_series_cover_total_nuggets_and_each_planet(self):
        self.history.record_world_snapshot(estimated(NOW - 120, *ARRIVAL))
        self.history.record_world_snapshot(estimated(NOW - 60, *SETTLED))
        self.history.record_world_snapshot(plain(NOW))
        self.assertEqual(self.history.series("loose_total"), [(NOW - 120, 3), (NOW - 60, 1), (NOW, None)])
        self.assertEqual(self.history.series("loose_nuggets"), [(NOW - 120, 2), (NOW - 60, 0), (NOW, None)])
        self.assertEqual(self.history.series("loose_planet:Sylva"), [(NOW - 120, 3), (NOW - 60, 1), (NOW, None)])
        self.assertEqual(self.history.series("loose_planet:Desolo"), [(NOW - 120, 0), (NOW - 60, 0), (NOW, None)])
        self.assertEqual([value for _, value in self.history.series("loose_candidates")], [3, 1, 2])

    def test_latest_row_restores_counts_and_unknown_total(self):
        self.history.record_world_snapshot(estimated(NOW, *ARRIVAL))
        row = self.history.latest_snapshot()
        self.assertTrue(row["attachment_information_available"])
        self.assertEqual(row["unknown_state_count"], 1)
        self.assertEqual(row["attachment_counts"]["by_planet"]["Desolo"]["stored"], 1)
        self.assertEqual(row["loose_candidates"]["by_mineral"], {"Zinc": 2})
        self.assertEqual(row["backfilled"], 0)
        with closing(sqlite3.connect(self.history.path)) as connection:
            stored = connection.execute("SELECT attachment_counts_json FROM world_snapshots").fetchone()[0]
        self.assertNotIn("Crate_C", stored)
        self.assertNotIn("Mystery_C", stored)

    def test_database_from_the_previous_schema_is_migrated_in_place(self):
        path = self.root / "older" / "AstroLauncherGUI" / "history.sqlite"
        path.parent.mkdir(parents=True)
        loose = {"total": 2, "by_class": {ZINC: 2}, "by_category": {"Resource nuggets": 2},
                 "by_mineral": {"Zinc": 2}, "unverified_nuggets_by_class": {},
                 "attachment_information_available": False}
        with closing(sqlite3.connect(path)) as connection, connection:
            connection.executescript("""
                CREATE TABLE world_snapshots (
                    id INTEGER PRIMARY KEY, ts REAL NOT NULL, save_file TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL, total_actors INTEGER NOT NULL,
                    category_counts_json TEXT NOT NULL, class_counts_json TEXT NOT NULL,
                    loose_candidates_json TEXT NOT NULL, tether_count INTEGER, parse_seconds REAL NOT NULL);
                CREATE INDEX world_snapshots_ts ON world_snapshots (ts, id);
                CREATE TABLE health_samples (ts REAL PRIMARY KEY, launcher_status TEXT NOT NULL, avg_fps REAL,
                    players_in_game INTEGER, players_known INTEGER);
                CREATE TABLE lag_marks (id INTEGER PRIMARY KEY, ts REAL NOT NULL, note TEXT);""")
            connection.execute(
                "INSERT INTO world_snapshots VALUES (1, ?, 'Old.savegame', 10, 2, '{}', '{}', ?, 1, 0.5)",
                (NOW - 600, json.dumps(loose)))
        history = WorldHistory(self.root / "older")
        self.assertEqual(history.series("loose_candidates"), [(NOW - 600, 2)])
        self.assertEqual(history.series("loose_total"), [(NOW - 600, None)])
        old = history.latest_snapshot()
        self.assertFalse(old["attachment_information_available"])
        self.assertEqual(old["backfilled"], 0)
        history.record_world_snapshot(estimated(NOW, *SETTLED))
        self.assertEqual(history.series("loose_total"), [(NOW - 600, None), (NOW, 1)])
        self.assertEqual(WorldHistory(self.root / "older").snapshot_count(), 2)  # reopening is harmless

    def test_lag_comparison_includes_loose_total(self):
        for index in range(6):
            spec = ARRIVAL if index in (2, 3) else SETTLED
            self.history.record_world_snapshot(estimated(NOW - 600 + index * 60, *spec))
        with patch("astro_gui.world.history.time.time", return_value=NOW - 600 + 150):
            self.history.mark_lag()
        with patch("astro_gui.world.history.time.time", return_value=NOW - 600 + 170):
            self.history.mark_lag()
        result = self.history.compare_lag_to_baseline()
        self.assertEqual(result["status"], "ok")
        self.assertGreater(result["loose_total"]["lag_average"], result["loose_total"]["baseline_average"])

    def test_backfilled_rows_use_the_save_time_flag_and_dedupe(self):
        then = utc(NOW - 86400)
        first = self.history.record_world_snapshot(estimated(NOW, *ARRIVAL, mtime_ns=7), historical_at=then)
        again = self.history.record_world_snapshot(estimated(NOW, *ARRIVAL, mtime_ns=7), historical_at=then)
        self.assertEqual(first, again)
        self.assertEqual(self.history.snapshot_count(), 1)
        self.assertEqual(self.history.series("loose_total"), [(NOW - 86400, 3)])
        self.assertEqual(self.history.latest_snapshot()["backfilled"], 1)
        self.assertEqual(self.history.recorded_sources(), {("crew$2026.12.13-12.00.00.savegame", 7)})
        self.history.record_world_snapshot(estimated(NOW, *ARRIVAL, mtime_ns=8), historical_at=then)
        self.assertEqual(self.history.snapshot_count(), 2)

    def test_trend_window_widens_to_cover_recent_backfilled_points(self):
        for index in range(5):
            self.history.record_world_snapshot(estimated(NOW, *ARRIVAL, mtime_ns=index),
                                               historical_at=utc(NOW - (10 - index) * 86400))
        day_ago = NOW - 86400
        self.assertEqual(self.history.trend_start(day_ago, 3), NOW - 8 * 86400)
        self.assertEqual(self.history.trend_start(NOW - 30 * 86400, 3), NOW - 30 * 86400)


def save_name(stamp):
    return f"Crew${stamp}.savegame"


class BackfillTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.saves = self.root / "Astro" / "Saved" / "SaveGames"
        self.backup = self.root / "Astro" / "Saved" / "Backup" / "SaveGames"
        self.saves.mkdir(parents=True)
        self.backup.mkdir(parents=True)
        self.parsed = []
        self.stopping = Event()
        self.live_pending = Event()
        self.progress = SimpleQueue()
        pause = patch.object(backfill, "PAUSE_SECONDS", 0)
        pause.start()
        self.addCleanup(pause.stop)

    def put(self, folder, stamp, data=b"ok", family="Crew"):
        path = folder / f"{family}${stamp}.savegame"
        path.write_bytes(data)
        os.utime(path, (1_700_000_000, 1_700_000_000))
        return path

    def parse(self, path):
        self.parsed.append(path.name)
        data = path.read_bytes()
        if data == b"corrupt":
            raise ValueError("bad fixture")
        if data == b"malformed":
            return {}, [{"unexpected": 1}], 0, None
        spec = ARRIVAL if data == b"arrive" else SETTLED
        inventory, classified = rows(*spec)
        return {"actor_count": len(inventory), "tether_count": 1}, inventory, 0, estimate_attachment(
            inventory, classified)

    def run_backfill(self, current_name=None, parse=None):
        current = None
        if current_name is not None:
            path = self.saves / current_name
            info = path.stat()
            current = SaveFile(path, info.st_mtime_ns, info.st_size)
        backfill.backfill_history(self.root, self.saves, current, "crew", parse or self.parse,
                                  Lock(), self.live_pending, self.stopping, self.progress)

    def drain(self):
        items = []
        while not self.progress.empty():
            items.append(self.progress.get_nowait())
        return items

    def test_imports_newest_first_with_save_timestamps_and_the_flag(self):
        self.put(self.saves, "2026.12.13-12.00.00", b"live")
        self.put(self.saves, "2026.12.13-11.00.00", b"arrive")
        self.put(self.backup, "2026.12.12-09.30.00", b"settled")
        self.put(self.backup, "2026.12.13-12.30.00", b"future")      # newer than the live save
        self.put(self.backup, "2026.12.10-09.30.00", b"settled", family="Other")  # another save game
        self.run_backfill("Crew$2026.12.13-12.00.00.savegame")
        self.assertEqual(self.parsed, [save_name("2026.12.13-11.00.00"), save_name("2026.12.12-09.30.00")])
        history = WorldHistory(self.root)
        series = history.series("loose_total")
        expected = [datetime(2026, 12, 12, 9, 30).astimezone(timezone.utc).timestamp(),
                    datetime(2026, 12, 13, 11, 0).astimezone(timezone.utc).timestamp()]
        self.assertEqual([ts for ts, _ in series], expected)
        self.assertEqual([value for _, value in series], [1, 3])
        self.assertEqual(history.latest_snapshot()["backfilled"], 1)
        self.assertEqual(self.drain(), [(0, 2), (1, 2), (2, 2), None])

    def test_other_families_do_not_count_towards_the_trigger(self):
        current = self.put(self.saves, "2026.12.13-12.00.00", b"live")
        older = self.put(self.backup, "2026.12.12-10.00.00")
        self.put(self.backup, "2026.12.12-11.00.00", family="Crew$Manual")
        history = WorldHistory(self.root)
        for index in range(backfill.BACKFILL_MIN_SNAPSHOTS):
            history.record_world_snapshot(estimated(NOW, *ARRIVAL, name="Other.savegame", mtime_ns=index))

        self.run_backfill(current.name)

        self.assertEqual(self.parsed, [older.name])
        self.assertEqual(history.snapshot_count(), backfill.BACKFILL_MIN_SNAPSHOTS + 1)

    def test_recorded_files_are_not_parsed_again_and_live_reads_are_skipped(self):
        self.put(self.saves, "2026.12.13-12.00.00", b"live")
        live = self.put(self.saves, "2026.12.13-11.00.00", b"arrive")
        self.put(self.backup, "2026.12.12-09.30.00", b"settled")
        info = live.stat()
        WorldHistory(self.root).record_world_snapshot(
            estimated(NOW, *ARRIVAL, name=live.name, mtime_ns=info.st_mtime_ns))
        self.run_backfill("Crew$2026.12.13-12.00.00.savegame")
        self.assertEqual(self.parsed, [save_name("2026.12.12-09.30.00")])
        self.parsed.clear()
        self.run_backfill("Crew$2026.12.13-12.00.00.savegame")
        self.assertEqual(self.parsed, [])
        self.assertEqual(WorldHistory(self.root).snapshot_count(), 2)

    def test_corrupt_files_are_skipped_and_the_rest_are_imported(self):
        self.put(self.saves, "2026.12.13-12.00.00", b"live")
        self.put(self.backup, "2026.12.13-10.00.00", b"corrupt")
        self.put(self.backup, "2026.12.13-09.30.00", b"malformed")
        self.put(self.backup, "2026.12.13-09.00.00", b"settled")
        self.run_backfill("Crew$2026.12.13-12.00.00.savegame")
        self.assertEqual(len(self.parsed), 3)
        self.assertEqual([value for _, value in WorldHistory(self.root).series("loose_total")], [1])
        self.assertEqual(self.drain()[-2:], [(3, 3), None])

    def test_oversized_and_previously_failed_versions_do_not_use_batch_slots(self):
        current = self.put(self.saves, "2026.12.13-12.00.00", b"live")
        self.put(self.backup, "2026.12.13-11.00.00", b"oversized data")
        corrupt = self.put(self.backup, "2026.12.13-10.00.00", b"corrupt")
        malformed = self.put(self.backup, "2026.12.13-09.30.00", b"malformed")
        older = self.put(self.backup, "2026.12.13-09.00.00", b"settled")

        with patch.multiple(backfill, BACKFILL_LIMIT=2, MAX_SAVE_BYTES=9):
            self.run_backfill(current.name)
            self.assertEqual(self.parsed, [corrupt.name, malformed.name])
            self.parsed.clear()

            self.run_backfill(current.name)
            self.assertEqual(self.parsed, [older.name])
            self.parsed.clear()

            corrupt.write_bytes(b"settled")
            os.utime(corrupt, (1700000001, 1700000001))
            self.run_backfill(current.name)
            self.assertEqual(self.parsed, [corrupt.name])

        self.assertEqual(WorldHistory(self.root).snapshot_count(), 2)

    def test_previous_inventory_is_released_before_the_next_decode(self):
        class Inventory(list):
            pass

        current = self.put(self.saves, "2026.12.13-12.00.00", b"live")
        self.put(self.backup, "2026.12.12-11.00.00")
        self.put(self.backup, "2026.12.12-10.00.00")
        inventories = []
        alive_at_decode = []

        def parse(path):
            alive_at_decode.append(any(previous() is not None for previous in inventories))
            summary, rows, warnings, estimate = self.parse(path)
            inventory = Inventory(rows)
            inventories.append(ref(inventory))
            return summary, inventory, warnings, estimate

        self.run_backfill(current.name, parse=parse)

        self.assertEqual(alive_at_decode, [False, False])
        self.assertEqual(WorldHistory(self.root).snapshot_count(), 2)

    def test_batch_is_limited_and_skipped_when_history_is_already_deep(self):
        self.put(self.saves, "2026.12.13-12.00.00", b"live")
        for hour in range(5):
            self.put(self.backup, f"2026.12.12-0{hour}.00.00", b"settled")
        with patch.object(backfill, "BACKFILL_LIMIT", 3):
            self.run_backfill("Crew$2026.12.13-12.00.00.savegame")
        self.assertEqual(len(self.parsed), 3)
        self.assertEqual(self.parsed[0], save_name("2026.12.12-04.00.00"))
        self.parsed.clear()
        with patch.object(backfill, "BACKFILL_MIN_SNAPSHOTS", 3):
            self.run_backfill("Crew$2026.12.13-12.00.00.savegame")
        self.assertEqual(self.parsed, [])

    def test_names_without_timestamps_fall_back_to_modification_time(self):
        path = self.saves / "Crew.savegame"
        path.write_bytes(b"settled")
        os.utime(path, (1_700_000_000, 1_700_000_000))
        newer = self.put(self.saves, "2026.12.13-12.00.00", b"live")
        os.utime(newer, (1_800_000_000, 1_800_000_000))
        self.run_backfill("Crew$2026.12.13-12.00.00.savegame")
        self.assertEqual(self.parsed, ["Crew.savegame"])
        self.assertEqual([ts for ts, _ in WorldHistory(self.root).series("loose_total")], [1_700_000_000])

    def test_cancellation_stops_between_files_and_while_waiting_for_a_live_read(self):
        self.put(self.saves, "2026.12.13-12.00.00", b"live")
        for hour in range(4):
            self.put(self.backup, f"2026.12.12-0{hour}.00.00", b"settled")

        def stopping_parse(path):
            result = self.parse(path)
            self.stopping.set()
            return result

        self.run_backfill("Crew$2026.12.13-12.00.00.savegame", parse=stopping_parse)
        self.assertEqual(len(self.parsed), 1)
        self.assertEqual(WorldHistory(self.root).snapshot_count(), 0)  # a cancelled read is dropped
        self.assertIsNone(self.drain()[-1])

        self.stopping.clear()
        self.live_pending.set()
        worker = Thread(target=self.run_backfill, args=("Crew$2026.12.13-12.00.00.savegame",))
        worker.start()
        time.sleep(0.4)
        self.assertEqual(len(self.parsed), 1)  # nothing is read while a live parse is pending
        self.stopping.set()
        worker.join(5)
        self.assertFalse(worker.is_alive())
        self.assertEqual(len(self.parsed), 1)

    def test_a_pending_live_read_delays_the_import_until_it_finishes(self):
        self.put(self.saves, "2026.12.13-12.00.00", b"live")
        self.put(self.backup, "2026.12.12-09.00.00", b"settled")
        self.live_pending.set()
        worker = Thread(target=self.run_backfill, args=("Crew$2026.12.13-12.00.00.savegame",))
        worker.start()
        time.sleep(0.3)
        self.assertEqual(self.parsed, [])
        self.live_pending.clear()
        worker.join(5)
        self.assertEqual(len(self.parsed), 1)
        self.assertEqual(WorldHistory(self.root).snapshot_count(), 1)


if __name__ == "__main__":
    unittest.main()
