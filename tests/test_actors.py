"""Actor inventory checks using small parser-shaped fixtures."""

from collections import Counter
from contextlib import redirect_stderr, redirect_stdout
import csv
from io import StringIO
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from astro_gui.world import actors as astro_actors
from astro_gui.world import astro_save


ROOT = Path(__file__).resolve().parents[1]
FIELDS = {"class", "label", "category", "confidence", "planet", "x", "y", "z"}
CATEGORIES = {
    "resource_nugget", "harvestable", "research", "poi", "tether", "power", "storage",
    "vehicle", "tool", "beacon", "decor", "creature", "debris", "other",
}


def mini_save(*records):
    objects, actors = [], []
    for kind, position in records:
        actor = {"object": len(objects), "components": [], "children": []}
        if position is not None:
            actor["position"] = position
        objects.append({"type": kind})
        actors.append(actor)
    return {"world": {"objects": objects, "actors": actors, "actor_count": len(actors)},
            "warnings": []}


class ActorInventoryTests(unittest.TestCase):
    def test_catalog_positions_and_summary(self):
        save = mini_save(
            ("T2_Planet_Terran_C", (0, 0, 0)),
            ("T2_Planet_Tundra_C", (500000, 0, 0)),
            ("ResourceNugget_Zinc_C", (10, 20, 30)),
            ("ResourceNugget_Zinc_C", (499991, 2, 3)),
            ("ResourceNugget13_C", (11, 20, 30)),
            ("ResourceNugget12345_C", (12, 20, 30)),
            ("UnknownActor_C", (250000, 0, 0)),
            ("UnknownActor_C", None),
        )
        items = astro_actors.actor_inventory(save)
        self.assertEqual(set(items[2]), FIELDS)
        self.assertEqual(items[2], {
            "class": "ResourceNugget_Zinc_C",
            "label": "Zinc nuggets", "category": "resource_nugget", "confidence": "verified",
            "planet": "Terran", "x": 10, "y": 20, "z": 30,
        })
        self.assertEqual(items[3]["planet"], "Tundra")
        self.assertEqual(items[4]["label"], "Organic nuggets")
        self.assertEqual(items[5]["label"], "ResourceNugget12345_C")
        self.assertEqual(items[5]["category"], "resource_nugget")
        self.assertEqual(items[5]["confidence"], "unknown")
        self.assertEqual(items[6]["category"], "other")
        self.assertIsNone(items[6]["planet"])
        self.assertEqual(items[6]["x"], 250000)
        summary = astro_actors.summarize_inventory(iter(items), top_n=2)
        self.assertEqual(summary["total"], 8)
        self.assertEqual(summary["positioned"], 6)
        self.assertEqual(summary["unpositioned"], 2)
        self.assertEqual(summary["positioned_without_planet"], 2)
        self.assertEqual(summary["by_category"]["resource_nugget"], 4)
        self.assertEqual(summary["by_label"]["Zinc nuggets"], 2)
        self.assertEqual(summary["by_planet"], {"Terran": 3, "Tundra": 1, "unknown": 4})
        self.assertEqual(summary["top_classes"], [("ResourceNugget_Zinc_C", 2), ("UnknownActor_C", 2)])
        self.assertIn(("UnknownActor_C", 2), summary["unknown_classes"])
        self.assertIn(("ResourceNugget12345_C", 1), summary["unknown_classes"])

    def test_empty_and_unusable_positions(self):
        self.assertEqual(astro_actors.actor_inventory({}), [])
        self.assertEqual(astro_actors.summarize_inventory([])["total"], 0)
        invalid = (None, (0, -0.0, 0), (float("nan"), 1, 2), (1, float("inf"), 2),
                   (1, 2), ("1", 2, 3))
        items = astro_actors.actor_inventory(mini_save(*[("TetherPost_C", pos) for pos in invalid]))
        for row in items:
            with self.subTest(row=row):
                self.assertTrue(all(row[key] is None for key in ("planet", "x", "y", "z")))

    def test_cli_tables_and_exports(self):
        save = mini_save(("T2_Planet_Terran_C", (0, 0, 0)), ("ResourceNugget_Zinc_C", (1, 2, 3)),
                         ("UnknownActor_C", None), ("SpaceActor_C", (300000, 0, 0)))
        with TemporaryDirectory() as directory:
            root = Path(directory)
            input_path = root / "fixture.savegame"
            csv_path = root / "actors.csv"
            json_path = root / "actors.json"
            output = StringIO()
            with patch.object(astro_actors.astro_save, "load_save", return_value=save) as load_save:
                with redirect_stdout(output):
                    astro_actors.main([str(input_path), "--by-category", "--by-planet",
                                       "--resource-nuggets", "--unknown", "--csv", str(csv_path),
                                       "--json", str(json_path)])
                load_save.assert_called_once_with(input_path)
            for fragment in (
                "4 world actors | 2 with XYZ | 2 without XYZ", "1 zero XYZ", "1 missing XYZ",
                "1 with XYZ have no planet assignment", "Category", "Nearest planet",
                "Resource nugget", "Zinc nuggets", "Unknown class", "UnknownActor_C",
            ):
                self.assertIn(fragment, output.getvalue())
            exported = json.loads(json_path.read_text(encoding="utf-8"))
            self.assertEqual(exported, astro_actors.actor_inventory(save))
            with csv_path.open(encoding="utf-8", newline="") as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual(len(rows), len(exported))
            self.assertEqual(set(rows[0]), FIELDS)
            self.assertEqual(rows[1]["planet"], "Terran")
            self.assertEqual([rows[1][axis] for axis in "xyz"], ["1", "2", "3"])
            self.assertEqual([rows[2][axis] for axis in "xyz"], ["", "", ""])
        with patch.object(astro_actors.astro_save, "load_save", return_value=save):
            with redirect_stdout(StringIO()) as default_output:
                astro_actors.main(["fixture.savegame"])
        self.assertIn("Most common actors by label", default_output.getvalue())
        self.assertIn("Zinc nuggets", default_output.getvalue())

    def test_cli_protects_input_from_export(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "fixture.savegame"
            path.write_bytes(b"fixture bytes")
            with redirect_stderr(StringIO()) as output:
                with self.assertRaises(SystemExit) as error:
                    astro_actors.main([str(path), "--json", str(path)])
            self.assertEqual(error.exception.code, 2)
            self.assertIn("must refer to different files", output.getvalue())
            self.assertEqual(path.read_bytes(), b"fixture bytes")

    def test_sample_agrees_with_parser_and_dump_types(self):
        path = ROOT / "research" / "crew.savegame"
        if not path.is_file():
            self.skipTest("local crew.savegame sample is unavailable")
        save = astro_save.load_save(path)
        items = astro_actors.actor_inventory(save)
        parsed = astro_save.summarize(save)
        self.assertTrue(parsed["actor_table_complete"])
        self.assertEqual(len(items), parsed["actor_count"])
        self.assertEqual(Counter(row["class"] for row in items), parsed["actor_types"])
        by_planet = Counter((row["planet"] or "unknown", row["class"]) for row in items)
        self.assertEqual(by_planet, {
            (planet, kind): count for planet, kinds in parsed["actor_types_by_planet"].items()
            for kind, count in kinds.items()
        })
        catalog = astro_actors._catalog()
        for kind, count in parsed["actor_types"].items():
            if count >= 5:
                self.assertIn(kind, catalog)
        for row in items:
            if row["confidence"] != "unknown":
                self.assertIn(row["class"], catalog)
            self.assertIn(row["confidence"], {"verified", "inferred", "unknown"})
            self.assertIn(row["category"], CATEGORIES)
            self.assertTrue(row["label"])
        dumped = subprocess.check_output(
            [sys.executable, str(ROOT / "tools" / "astro_save.py"), str(path), "--dump-types"],
            text=True,
        )
        expected = {}
        for line in dumped.splitlines():
            count, kind = line.split(maxsplit=1)
            if kind.startswith("ResourceNugget"):
                expected[kind] = int(count)
        self.assertTrue(expected)
        self.assertEqual(Counter(row["class"] for row in items
                                 if row["category"] == "resource_nugget"), expected)


if __name__ == "__main__":
    unittest.main()
