"""Verify spatial grouping and loose-candidate selection on synthetic inventories."""

from math import sqrt
import unittest

from astro_gui.world.hotspots import find_hotspots, is_loose_candidate


def actor(kind="ResourceNugget13_C", category="resource_nugget", planet="Terran", xyz=(0, 0, 0)):
    return {"class": kind, "category": category, "planet": planet, **dict(zip("xyz", xyz))}


class HotspotTests(unittest.TestCase):
    def test_candidate_classes_use_categories_and_named_items(self):
        for kind, category in (
            ("ResourceNuggetUncataloged_C", "resource_nugget"), ("Debris_Base_01_C", "debris"),
            ("TetherBundle_C", "tether"), ("Power_Cell_Bundle_C", "power"),
            ("PackagedItem_T1_C", "storage"), ("ResourceCanister_Reusable_C", "storage"),
            ("PackagedItem_T2_Debris_C", "other"), ("ExtraLargeResourceCanister_BP_C", "other"),
            ("Dynamite_C", "tool"), ("Firework_Rocket_C", "decor"), ("WorkLight_C", "tool"),
        ):
            with self.subTest(kind=kind):
                self.assertTrue(is_loose_candidate(actor(kind, category)))
        for kind, category in (("Shelter_T4_Starter_C", "other"), ("Storage_Large_C", "storage"),
                               ("TetherPost_C", "tether"), ("PowerCable_Streaming_C", "power")):
            with self.subTest(kind=kind):
                self.assertFalse(is_loose_candidate(actor(kind, category)))

    def test_world_generated_poi_scenery_cannot_become_a_hotspot(self):
        props = [actor(kind, "debris") for kind in (
            "Item_ModernPOI_Wrecked_DropshipDoor_C", "ModernPOI_Rover_A-01_Small_C",
            "OrganicPOI_Terran_Crevasses_C", "TappablePOI_Terran_Forests_a_C",
        )]
        self.assertTrue(all(not is_loose_candidate(prop) for prop in props))
        self.assertEqual(find_hotspots(props + [actor()])["clusters"], [])

    def test_clusters_cross_cell_boundaries_in_all_axes_and_stay_on_planet(self):
        inventory = [actor(xyz=(-1, -1, -1)), actor(xyz=(1, 1, 1)), actor(xyz=(5, 5, 5)),
                     actor(xyz=(-1, -1, -1), planet="Tundra"), actor(xyz=(1, 1, 1), planet="Tundra"),
                     actor(xyz=(20, 20, 20))]
        result = find_hotspots(inventory, cell_size=7)
        self.assertFalse(result["attachment_information_available"])
        terran, tundra = result["clusters"]
        self.assertEqual((terran["planet"], terran["count"]), ("Terran", 3))
        self.assertEqual((tundra["planet"], tundra["count"]), ("Tundra", 2))
        self.assertEqual(terran["centre"], (5 / 3, 5 / 3, 5 / 3))
        self.assertAlmostEqual(terran["radius"], 10 * sqrt(3) / 3)
        self.assertEqual(tundra["centre"], (0, 0, 0))
        self.assertIn("On Terran near saved map coordinates", terran["location"])

    def test_ties_are_deterministic_and_distant_points_in_one_cell_stay_separate(self):
        inventory = [actor("Dynamite_C", "tool", xyz=(0, 0, 0)), actor(xyz=(0, 0, 0)),
                     actor(xyz=(9, 9, 9)), actor("Dynamite_C", "tool", xyz=(9, 9, 9))]
        result = find_hotspots(inventory, cell_size=10)
        self.assertEqual(result, find_hotspots(reversed(inventory), cell_size=10))
        first, second = result["clusters"]
        self.assertEqual(first["centre"], (0, 0, 0))
        self.assertEqual(second["centre"], (9, 9, 9))
        self.assertEqual(first["top_classes"], [("Dynamite_C", 1), ("ResourceNugget13_C", 1)])
        self.assertEqual(first["class_counts"], {"Dynamite_C": 1, "ResourceNugget13_C": 1})

    def test_missing_coordinates_and_empty_or_isolated_inventory(self):
        inventory = [actor(xyz=(1, 2)), actor(xyz=(1, None, 2)), actor(xyz=(1, 2, float("nan"))),
                     actor(planet=None), actor("fixture", "other", xyz=()), actor(xyz=(1, 2, 3))]
        self.assertEqual(find_hotspots(inventory)["unmapped_candidates"], 4)
        self.assertEqual(find_hotspots(inventory)["clusters"], [])
        self.assertEqual(find_hotspots(inventory, min_count=1)["clusters"][0]["count"], 1)
        self.assertEqual(find_hotspots([]), {"clusters": [], "unmapped_candidates": 0,
                                             "attachment_information_available": False})
        for args in ({"cell_size": 0}, {"cell_size": float("inf")}, {"min_count": 0}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                find_hotspots([], **args)

    def test_default_grid_scale_is_fifty_metres(self):
        points = [actor(xyz=(1000, 0, 0)), actor(xyz=(6000, 0, 0)), actor(xyz=(11001, 0, 0))]
        clusters = find_hotspots(points)["clusters"]
        self.assertEqual(len(clusters), 1)
        self.assertEqual((clusters[0]["count"], clusters[0]["radius"]), (2, 2500))
