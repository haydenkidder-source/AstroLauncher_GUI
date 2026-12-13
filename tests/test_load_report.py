"""Check report counts, changes, alerts and the read-only CLI."""

from collections import Counter
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from io import StringIO
from pathlib import Path
import time
import unittest
from unittest.mock import patch

from astro_gui.world import load_report
from astro_gui.world.snapshot import WorldSnapshot


SAMPLE = Path(__file__).resolve().parents[1] / "research" / "crew.savegame"


def item(kind, category, x=1):
    return {"class": kind, "category": category, "planet": "Terran", "x": x, "y": 2, "z": 3}


def snapshot(items, size=400, tethers=3, warning_count=0, complete=True):
    return WorldSnapshot("fixture.savegame", 0, size, datetime.now(timezone.utc), 0.01,
                         {"tether_count": tethers, "actor_count": len(items), "actor_table_complete": complete},
                         items, warning_count)


class LoadReportTests(unittest.TestCase):
    def test_counts_use_verified_resource_labels_and_disclose_location_uncertainty(self):
        zinc = item("ResourceNugget_Zinc_C", "resource_nugget")
        zinc["label"] = "Synthetic incorrect label"
        rows = [zinc, item("ResourceNugget13_C", "resource_nugget", x=2),
                item("ResourceNugget12345_C", "resource_nugget", x=None),
                item("Dynamite_C", "tool", x=3), item("TetherPost_C", "tether")]
        report = load_report.build_report(snapshot(rows, warning_count=2, complete=False))
        self.assertEqual(report["total_actors"], 5)
        self.assertEqual(report["category_counts"], {"resource_nugget": 3, "tether": 1, "tool": 1})
        self.assertEqual(report["top_classes"][0], ("Dynamite_C", 1))
        self.assertEqual(report["loose_candidates"]["by_mineral"], {"Zinc": 1, "Organic": 1})
        self.assertEqual(report["loose_candidates"]["unverified_nuggets_by_class"], {"ResourceNugget12345_C": 1})
        self.assertEqual(report["loose_candidates"]["total"], 4)
        self.assertEqual(report["top_hotspots"][0]["count"], 3)
        self.assertEqual(report["unmapped_candidates"], 1)
        self.assertEqual(report["tether_count"], 3)
        self.assertFalse(report["attachment_information_available"])
        messages = " ".join(report["warnings"])
        for fragment in ("stored or attached", "2 warnings", "incomplete", "lack usable XYZ"):
            self.assertIn(fragment, messages)
        self.assertIsNone(report["deltas"])
        self.assertEqual(report["alerts"], [])

    def test_deltas_include_removed_classes_and_save_growth(self):
        zinc = item("ResourceNugget_Zinc_C", "resource_nugget")
        before = snapshot([zinc, item("Debris_Base_01_C", "debris")], size=400, tethers=2)
        after = snapshot([zinc, zinc, item("Dynamite_C", "tool")], size=500, tethers=5)
        report = load_report.build_report(after, before)
        self.assertEqual(report["deltas"], {
            "total_actors": 1, "category_counts": {"debris": -1, "resource_nugget": 1, "tool": 1},
            "class_counts": {"Debris_Base_01_C": -1, "Dynamite_C": 1, "ResourceNugget_Zinc_C": 1},
            "loose_candidates": 1, "by_mineral": {"Zinc": 1}, "tether_count": 3,
            "save_growth_bytes": 100, "save_growth_percent": 25,
        })
        empty = load_report.build_report(snapshot([], tethers=None), snapshot([], size=0))
        self.assertIsNone(empty["deltas"]["save_growth_percent"])
        self.assertIsNone(empty["deltas"]["tether_count"])
        self.assertEqual(empty["top_hotspots"], [])

    def test_scenery_stays_in_inventory_but_is_excluded_from_loose_counts(self):
        scenery = item("Item_ModernPOI_Wrecked_DropshipDoor_C", "debris")
        debris = item("Debris_Base_01_C", "debris")
        report = load_report.build_report(snapshot([scenery, debris]))
        self.assertEqual(report["category_counts"], {"debris": 2})
        self.assertEqual(report["loose_candidates"]["by_category"], {"Debris": 1})
        self.assertEqual(report["loose_candidates"]["total"], 1)
        self.assertEqual(report["top_hotspots"], [])

    def test_only_configured_and_available_thresholds_trigger(self):
        zinc = item("ResourceNugget_Zinc_C", "resource_nugget")
        after = snapshot([zinc, zinc], tethers=None)
        thresholds = {"loose_candidates": 2, "largest_hotspot": 3, "tether_count": 1, "save_growth_bytes": 10}
        report = load_report.build_report(after, thresholds=thresholds)
        self.assertEqual(report["alerts"], [{"metric": "loose_candidates", "value": 2, "threshold": 2}])
        report = load_report.build_report(after, snapshot([], size=100), thresholds=thresholds)
        self.assertEqual(report["alerts"][-1], {"metric": "save_growth_bytes", "value": 300, "threshold": 10})
        self.assertEqual(load_report.build_report(after, thresholds={})["alerts"], [])
        for bad in ({"missing_metric": 10}, {"tether_count": -1}):
            with self.subTest(thresholds=bad), self.assertRaises(ValueError):
                load_report.build_report(after, thresholds=bad)

    def test_cli_output_and_safe_parser_error(self):
        zinc = item("ResourceNugget_Zinc_C", "resource_nugget")
        with patch.object(load_report, "read_snapshot", return_value=snapshot([zinc, zinc])), \
                redirect_stdout(StringIO()) as output:
            load_report.main(["fixture.savegame"])
        for fragment in ("2 world actors", "Zinc", "Loose-candidate hotspots", "On Terran", "may include stored"):
            self.assertIn(fragment, output.getvalue())
        with patch.object(load_report, "read_snapshot", side_effect=ValueError("private save contents")), \
                redirect_stderr(StringIO()) as output, self.assertRaises(SystemExit) as error:
            load_report.main(["fixture.savegame"])
        self.assertEqual(error.exception.code, 2)
        self.assertNotIn("private save contents", output.getvalue())

    @unittest.skipUnless(SAMPLE.is_file(), "local crew.savegame sample is unavailable")
    def test_local_sample_report_matches_inventory_and_builds_in_under_four_seconds(self):
        start = time.monotonic()
        world = load_report.read_snapshot(SAMPLE)
        report = load_report.build_report(world)
        self.assertLess(time.monotonic() - start, 4)
        self.assertEqual(report["total_actors"], len(world.inventory))
        self.assertEqual(report["category_counts"], Counter(row["category"] for row in world.inventory))
        self.assertEqual(report["class_counts"], Counter(row["class"] for row in world.inventory))
        loose = report["loose_candidates"]
        self.assertEqual(loose["total"], sum(loose["by_class"].values()))
        self.assertEqual(loose["total"], 159)
        self.assertEqual(load_report.nugget_total(loose), 53)
        self.assertEqual(report["unknown_state_count"], 66)
        self.assertEqual(sum(counts.get("stored", 0)
                             for counts in report["attachment_counts"]["nuggets_by_mineral"].values()), 187)
        self.assertEqual(report["tether_count"], world.summary["tether_count"])
        self.assertTrue(report["top_hotspots"])
