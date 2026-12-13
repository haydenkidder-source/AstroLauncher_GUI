"""List world actor classes and saved XYZ from an astro_save snapshot."""

import argparse
from collections import Counter
import csv
from functools import lru_cache
from itertools import combinations
import json
import math
from pathlib import Path
import sys

from . import astro_save


_FIELDS = ("class", "label", "category", "confidence", "planet", "x", "y", "z")
_PLANET_PREFIX = "T2_Planet_"


def _catalog_path():
    bundle_dir = getattr(sys, "_MEIPASS", None)
    if bundle_dir is not None:
        return Path(bundle_dir) / "astro_gui" / "world" / "actor_names.json"
    return Path(__file__).with_name("actor_names.json")


@lru_cache(maxsize=1)
def _catalog():
    with _catalog_path().open(encoding="utf-8") as stream:
        return json.load(stream)


def _position_issue(position):
    if position is None:
        return "missing XYZ"
    if (not isinstance(position, (tuple, list)) or len(position) != 3
            or any(type(axis) not in (int, float) for axis in position)):
        return "invalid XYZ"
    if not all(map(math.isfinite, position)):
        return "non-finite XYZ"
    if not any(position):
        return "zero XYZ"
    return None


def actor_inventory(save):
    """Return one row per decoded world actor, in actor-table order.

    XYZ is the saved packed-map translation. Unusable triples become three
    Nones. A valid translation can still lack a nearest-planet assignment.
    """
    world = save.get("world", {})
    objects = world.get("objects", ())
    actor_rows = [(objects[actor["object"]]["type"], actor.get("position"))
                  for actor in world.get("actors", ())]
    centers = {
        kind[len(_PLANET_PREFIX):-2]: position
        for kind, position in actor_rows
        if kind.startswith(_PLANET_PREFIX) and kind.endswith("_C")
        and _position_issue(position) in (None, "zero XYZ")
    }
    catalog = _catalog()
    items = []
    for kind, position in actor_rows:
        entry = catalog.get(kind)
        if entry is None:
            label = kind
            category = "resource_nugget" if kind.startswith("ResourceNugget") else "other"
            confidence = "unknown"
        else:
            label, category, confidence = (entry[key] for key in ("label", "category", "confidence"))
        if _position_issue(position) is None:
            planet = astro_save._planet(position, centers)
            x, y, z = position
        else:
            planet = x = y = z = None
        items.append({"class": kind, "label": label, "category": category,
                      "confidence": confidence, "planet": planet, "x": x, "y": y, "z": z})
    return items


def summarize_inventory(items, top_n=10):
    """Count categories, labels, and planets, with ranked (class, count) lists.

    The "unknown" planet bucket includes every row without a planet assignment.
    """
    categories, labels, planets, classes, unknown = (Counter() for _ in range(5))
    positioned = unpositioned = positioned_without_planet = 0
    for item in items:
        categories[item["category"]] += 1
        labels[item["label"]] += 1
        planets[item["planet"] or "unknown"] += 1
        classes[item["class"]] += 1
        if item["confidence"] == "unknown":
            unknown[item["class"]] += 1
        if any(item[axis] is None for axis in ("x", "y", "z")):
            unpositioned += 1
        else:
            positioned += 1
            positioned_without_planet += item["planet"] is None
    return {
        "total": positioned + unpositioned,
        "positioned": positioned,
        "unpositioned": unpositioned,
        "positioned_without_planet": positioned_without_planet,
        "by_category": dict(categories.most_common()),
        "by_label": dict(labels.most_common()),
        "by_planet": dict(planets.most_common()),
        "top_classes": classes.most_common(top_n),
        "unknown_classes": unknown.most_common(),
    }


def _print_table(heading, rows):
    print("\n{:>7}  {}".format("Count", heading))
    for label, count in rows:
        print("{:7,d}  {}".format(count, label))
    if not rows:
        print("      –  None")


def _same_file(first, second):
    if first.resolve() == second.resolve():
        return True
    try:
        return first.samefile(second)
    except FileNotFoundError:
        return False


def main(argv=None):
    parser = argparse.ArgumentParser(description="Inventory Astroneer world actors and saved positions.")
    parser.add_argument("file", type=Path, metavar="FILE")
    parser.add_argument("--by-category", action="store_true", help="show totals by actor category")
    parser.add_argument("--by-planet", action="store_true", help="show totals by nearest planet")
    parser.add_argument("--resource-nuggets", action="store_true", help="show nugget counts by label")
    parser.add_argument("--unknown", action="store_true", help="show all unknown classes and counts")
    parser.add_argument("--csv", type=Path, metavar="OUT.csv", help="export all actor rows as CSV")
    parser.add_argument("--json", type=Path, metavar="OUT.json", help="export all actor rows as JSON")
    args = parser.parse_args(argv)

    try:
        paths = [path for path in (args.file, args.csv, args.json) if path is not None]
        if any(_same_file(first, second) for first, second in combinations(paths, 2)):
            parser.error("input and export paths must refer to different files")
        save = astro_save.load_save(args.file)
        items = actor_inventory(save)
        if args.csv is not None:
            with args.csv.open("w", encoding="utf-8", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=_FIELDS)
                writer.writeheader()
                writer.writerows(items)
        if args.json is not None:
            with args.json.open("w", encoding="utf-8") as stream:
                json.dump(items, stream, indent=2, ensure_ascii=False, allow_nan=False)
                stream.write("\n")
    except (ValueError, OSError) as exc:
        parser.error(str(exc))

    summary = summarize_inventory(items)
    print("{total:,} world actors | {positioned:,} with XYZ | {unpositioned:,} without XYZ".format(**summary))
    world = save.get("world", {})
    if "actors" not in world:
        print("No world actor table decoded.")
    elif summary["total"] != world.get("actor_count"):
        print("The world actor table is incomplete. Counts cover the decoded rows.")
    if summary["unpositioned"]:
        reasons = Counter(_position_issue(actor.get("position"))
                          for actor, item in zip(world["actors"], items) if item["x"] is None)
        print("XYZ unavailable (" + ", ".join("{:,} {}".format(count, reason)
                                               for reason, count in reasons.most_common()) + ").")
    if summary["positioned_without_planet"]:
        print("{positioned_without_planet:,} with XYZ have no planet assignment under "
              "the nearest-center rule (requires a nonzero distance of at most 160,000 units)."
              .format(**summary))
    if args.by_category:
        _print_table("Category", list(summary["by_category"].items()))
    if args.by_planet:
        _print_table("Nearest planet", list(summary["by_planet"].items()))
    if args.resource_nuggets:
        nuggets = Counter(item["label"] for item in items if item["category"] == "resource_nugget")
        _print_table("Resource nugget", nuggets.most_common())
    if args.unknown:
        _print_table("Unknown class", summary["unknown_classes"])
    if not any((args.by_category, args.by_planet, args.resource_nuggets, args.unknown)):
        _print_table("Most common actors by label", list(summary["by_label"].items())[:10])


if __name__ == "__main__":
    main()
