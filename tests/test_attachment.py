"""Check graph joins and conservative classification on parser-shaped data."""

from contextlib import redirect_stderr, redirect_stdout
import csv
from io import StringIO
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from astro_gui.world import attachment
from astro_gui.world.actors import actor_inventory
from astro_gui.world.astro_save import load_save


SAMPLE = Path(__file__).resolve().parents[1] / "research" / "crew.savegame"


def tags(**props):
    return [{"name": name, "value": value} for name, value in props.items()]


def slots(parent=-1, entries=()):
    data = bytearray(struct.pack("<i", len(entries)))
    for key, occupants in entries:
        n = len(occupants)
        data.extend(struct.pack("<ii", key, n))
        for ref in occupants:
            data.extend(struct.pack("<i", ref))
        data.extend(struct.pack("<i", n) + bytes(range(n)))
        data.extend(struct.pack("<i", n) + bytes(4 * n))
    return bytes(data) + struct.pack("<i", parent)


class AttachmentTests(unittest.TestCase):
    def setUp(self):
        self.objects, self.actors = [], []
        self.world = dict(objects=self.objects, actors=self.actors,
                          names=["Body Slot", "ChildSlot1", "ResourceSlot-Primary"])
        self.save = {"world": self.world, "format_version": 52}

    def actor(self, kind, **props):
        index = len(self.objects)
        self.objects.append(dict(type=kind, properties=tags(**props)))
        self.actors.append(dict(object=index, components=[], children=[], position=(100, 200, 300)))
        return index

    def part(self, owner, kind, custom=b"", **props):
        index = len(self.objects)
        self.objects.append(dict(type=kind, outer=owner, properties=tags(**props), custom=custom))
        actor = next(a for a in self.actors if a["object"] == owner)
        actor["components"].append((kind, index))
        return index

    def nugget(self, parent=-1, lod=0):
        i = self.actor("ResourceNugget13_C", IsMovable=True)
        self.part(i, "WorldGravity", TerrainLODAtLastSleep=lod)
        self.part(i, "ItemComponent", ItemType="/Game/Items/Organic")
        self.part(i, "TerrainPhysicsComponent", Buried=False, bIsAttachedToTerrain=False)
        self.part(i, "ProceduralStateComponent", ProceduralPlacementSaveID=0xFFFFFFFF,
                  bRuntimeGenerated=True)
        self.part(i, "SlotsComponent", slots(parent, [(0, [])]))
        return i

    def rows(self):
        return attachment.classify_actors(self.save)

    def test_nested_storage_two_occupants_and_unreferenced_neighbour(self):
        base = self.actor("Breadboard_T3_C")
        mount = self.part(base, "StaticMeshComponent")
        rack = self.actor("Storage_Medium_C")
        socket = self.part(rack, "SceneComponent")
        first, second = self.nugget(socket), self.nugget(socket, lod=255)
        self.nugget()
        self.part(base, "SlotsComponent", slots(entries=[(2, [rack])]))
        self.part(rack, "SlotsComponent", slots(mount, [(1, [first, second]), (0, [])]))
        inventory = actor_inventory(self.save)
        rows = attachment.classify_actors(self.save, inventory)
        self.assertEqual([r["state"] for r in rows],
                         ["unknown", "attached", "stored", "stored", "loose"])
        self.assertEqual(rows[1]["host_object"], base)
        self.assertEqual(rows[2]["host_object"], rack)
        self.assertEqual(rows[3]["slot"], "ChildSlot1")
        self.assertEqual(rows[4]["confidence"], "medium")
        self.assertNotIn("state", inventory[0])
        summary = attachment.summarize_states(rows)
        self.assertEqual(summary["by_class"]["ResourceNugget13_C"]["stored"], 2)
        self.assertEqual(sum(summary["by_state"].values()), 5)
        with self.assertRaises(ValueError):
            attachment.classify_actors(self.save, inventory[:-1])

    def test_unplaced_unknown_terrain_and_procedural_precedence(self):
        for placed in (True, False):
            i = self.actor("TetherPost_C")
            self.part(i, "TetherPostComponent", Placed=placed)
            self.part(i, "TerrainPhysicsComponent", bIsAttachedToTerrain=placed)
        site = self.actor("ModernPOI_Test_C")
        self.part(site, "ProceduralStateComponent", ProceduralPlacementSaveID=2**50,
                  bRuntimeGenerated=False)
        self.part(site, "TerrainPhysicsComponent", bIsAttachedToTerrain=True)
        self.part(site, "TerrainPhysicsComponent", bIsAttachedToTerrain=False)
        self.nugget(lod=255)
        self.nugget(lod=b"opaque")
        rows = self.rows()
        self.assertEqual([r["state"] for r in rows],
                         ["attached", "unknown", "natural", "unknown", "unknown"])
        self.assertTrue(rows[2]["terrain_attached"])

    def test_child_index_is_actor_row_and_pad_has_reverse_link(self):
        item = self.actor("Beacon_Small_Item_C")
        self.part(item, "ItemComponent")
        self.actor("Beacon_Small_C")
        self.actors[0]["children"].append(("Beacon", 1))
        light = self.actor("WorkLight_C")
        mesh = self.part(light, "StaticMeshComponent")
        pad = self.actor("ChassisPad_Test_C")
        owner = self.part(light, "ItemPad", Pad=pad)
        self.objects[pad]["properties"] = tags(OwnerComponent=owner)
        self.part(pad, "SlotsComponent", slots(mesh))
        rows = self.rows()
        self.assertEqual(rows[1]["host_object"], item)
        self.assertEqual(rows[2]["pad"], pad)
        self.assertEqual(rows[3]["host_object"], light)
        self.assertTrue(all(r["state"] == "attached" for r in rows[1:]))

    def test_malformed_and_unconfirmed_links_never_imply_loose(self):
        host = self.actor("Storage_Medium_C")
        orphan = self.nugget()
        self.part(host, "SlotsComponent", slots(entries=[(1, [orphan])]))
        self.nugget(parent=9999)
        self.nugget()
        record = self.objects[-1]
        valid = record["custom"]
        for bad in (b"", valid[:-1], valid + b"x", slots(entries=[(-1, [])]),
                    valid[:12] + struct.pack("<i", 2) + valid[16:]):
            record["custom"] = bad
            self.assertTrue(all(row["state"] == "unknown" for row in self.rows()))
        record["custom"] = valid
        record["outer"] = host
        self.assertEqual(self.rows()[-1]["state"], "unknown")

    def test_incomplete_or_unsupported_save(self):
        self.assertEqual(self.rows(), [])
        self.nugget()
        self.world["actor_count"] = 2
        self.assertEqual(self.rows()[0]["state"], "unknown")
        self.world["actor_count"] = 1
        self.save["format_version"] = 53
        self.assertEqual(self.rows()[0]["state"], "unknown")

    def test_cli_filtered_metres_and_input_protection(self):
        self.nugget()
        self.actor("Other_C")
        with TemporaryDirectory() as folder, patch.object(attachment, "load_save", return_value=self.save):
            source = Path(folder) / "fixture"
            source.write_bytes(b"fixture")
            out = Path(folder) / "out.csv"
            with redirect_stdout(StringIO()) as output:
                attachment.main([str(source), "--state", "loose", "--by-class", "--csv", str(out)])
            self.assertIn("1.00 2.00 3.00", output.getvalue())
            with out.open(encoding="utf-8", newline="") as stream:
                row, = csv.DictReader(stream)
            self.assertEqual(float(row["x_m"]), 1.0)
            self.assertEqual(row["state"], "loose")
            with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                attachment.main([str(source), "--csv", str(source)])
            self.assertEqual(source.read_bytes(), b"fixture")


@unittest.skipUnless(SAMPLE.is_file(), "private research snapshot unavailable")
class SnapshotTests(unittest.TestCase):
    def test_world_totals_and_controls(self):
        rows = attachment.classify_actors(load_save(SAMPLE))
        summary = attachment.summarize_states(rows)
        self.assertEqual(summary["total"], 5460)
        self.assertEqual(summary["by_state"], dict(loose=159, attached=1744, stored=1079,
                                                   natural=2412, unknown=66))
        self.assertEqual(summary["by_class"]["TetherPost_C"]["attached"], 738)
        self.assertEqual(sum(r["slot"] is not None for r in rows), 1469)
        nuggets = [r for r in rows if r["class"].startswith("ResourceNugget")]
        self.assertEqual(sum(r["state"] == "loose" for r in nuggets), 53)
        self.assertEqual(sum(r["state"] == "stored" for r in nuggets), 187)
        self.assertEqual(sum(r["host_class"] == "Storage_Medium_C" for r in nuggets), 142)
        self.assertTrue(any(r["slot"] == "Resource Out Slot" and r["sleep_lod"] == 0
                            and r["state"] == "stored" for r in nuggets))
