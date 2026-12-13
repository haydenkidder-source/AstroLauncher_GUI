"""Find clusters of loose-candidate actors in the saved packed map."""

from collections import Counter, defaultdict
from itertools import product
import math


DEFAULT_CELL_SIZE = 5000  # Unreal cm. 50 m groups nearby piles at roughly base scale.
_NEIGHBORS = tuple(product((-1, 0, 1), repeat=3))

# actor_inventory supplies categories from actor_names.json, with a fallback for
# unverified ResourceNugget classes. Bundles, canisters, packaged items,
# explosives and portable gear share inventory categories with fixtures and
# helpers, so select them by class. World-generated POI scenery is excluded
# even where the catalog calls it debris. Candidates may be stored or attached.
_CANDIDATE_CATEGORIES = {"resource_nugget": "Resource nuggets", "debris": "Debris"}
_CLASS_GROUPS = {
    "Bundles": ("ExtenderBundle_C", "Filter_Bundle_C", "Power_Cell_Bundle_C", "TetherBundle_C"),
    "Packaged items": ("PackagedItem_T1_C", "PackagedItem_T2_C", "PackagedItem_T2_Debris_C"),
    "Canisters": ("ResourceCanister_Reusable_C", "ExtraLargeResourceCanister_BP_C"),
    "Explosives": ("Dynamite_C", "Firework_Rocket_C"),
    "Portable gear": (
        "Battery_C", "ConsumableJumpjet_BP_C", "FloodLight_BP_C", "Generator_Small_C",
        "Oxygen_Tank_Small_C", "Repackager_C", "Small_Wind_C", "Solar_Small_C", "WorkLight_C",
    ),
}
_EXTRA_CANDIDATE_CLASSES = {kind: group for group, kinds in _CLASS_GROUPS.items() for kind in kinds}
_SCENERY_PREFIXES = (
    "modernpoi", "organicpoi", "tappablepoi", "item_modernpoi", "item_organicpoi", "item_tappablepoi",
)

# The current actor inventory has no verified attachment or storage state.
ATTACHMENT_INFORMATION_AVAILABLE = False


def is_loose_candidate(item):
    """Return whether the actor belongs to a tracked class or category."""
    return loose_candidate_group(item["class"], item["category"]) is not None


def is_world_scenery(kind):
    return kind.casefold().startswith(_SCENERY_PREFIXES)


def loose_candidate_group(kind, category):
    if is_world_scenery(kind):
        return None
    return _CANDIDATE_CATEGORIES.get(category) or _EXTRA_CANDIDATE_CLASSES.get(kind)


def find_hotspots(inventory, cell_size=DEFAULT_CELL_SIZE, *, min_count=2, classified=False):
    """Group candidates linked by gaps of at most cell_size on the same planet.

    The grid, centre and radius use Unreal centimetres. The 50 m default is a
    map grouping scale. It has no bearing on when a server might lag. A chain
    of nearby actors can span several cells. The radius reaches the furthest
    member from the arithmetic centre. Candidates with missing or unusable
    locations still count toward unmapped_candidates. Isolated points are
    omitted by default. With classified=True, inventory contains only actors
    classified as loose and no additional class filter is applied.
    """
    if not math.isfinite(cell_size) or cell_size <= 0:
        raise ValueError("cell_size must be positive and finite")
    if type(min_count) is not int or min_count < 1:
        raise ValueError("min_count must be a positive integer")

    grid = defaultdict(set)
    points = []
    unmapped = 0
    for item in inventory:
        if not classified and not is_loose_candidate(item):
            continue
        planet = item.get("planet")
        position = tuple(item.get(axis) for axis in "xyz")
        if not planet or not all(type(axis) in (int, float) and math.isfinite(axis)
                                 for axis in position):
            unmapped += 1
            continue
        cell = (planet, *(math.floor(axis / cell_size) for axis in position))
        grid[cell].add(len(points))
        points.append((cell, position, item["class"]))

    clusters = []
    for seed, (cell, _, _) in enumerate(points):
        if seed not in grid.get(cell, ()):
            continue
        grid[cell].remove(seed)
        members = [seed]
        for index in members:
            (planet, i, j, k), position, _ = points[index]
            for di, dj, dk in _NEIGHBORS:
                bucket = grid.get((planet, i + di, j + dj, k + dk))
                if bucket:
                    nearby = [other for other in bucket
                              if math.dist(position, points[other][1]) <= cell_size]
                    members.extend(nearby)
                    bucket.difference_update(nearby)
        if len(members) >= min_count:
            clusters.append(_describe_cluster(points, members))

    clusters.sort(key=lambda cluster: (-cluster["count"], cluster["planet"], cluster["centre"]))
    return {"clusters": clusters, "unmapped_candidates": unmapped,
            "attachment_information_available": classified}


def _describe_cluster(points, members):
    planet = points[members[0]][0][0]
    positions = [points[index][1] for index in members]
    centre = tuple(math.fsum(axes) / len(members) for axes in zip(*positions))
    radius = max(math.dist(centre, position) for position in positions)
    counts = Counter(points[index][2] for index in members)
    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    x, y, z = (axis / 100 for axis in centre)
    return {
        "planet": planet, "centre": centre, "radius": radius, "count": len(members),
        "class_counts": dict(ranked), "top_classes": ranked[:3],
        "location": f"On {planet} near saved map coordinates X {x:,.0f} m, Y {y:,.0f} m, Z {z:,.0f} m",
    }
