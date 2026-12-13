"""Build local world-load reports from actor inventories and save metadata."""

import argparse
from collections import Counter
from collections.abc import Mapping
from datetime import datetime, timezone
import math
from pathlib import Path
import time

from .actors import _catalog
from .hotspots import DEFAULT_CELL_SIZE, find_hotspots, is_world_scenery, loose_candidate_group
from .snapshot import MAX_SAVE_BYTES, WorldSnapshot, mineral_name, parse_world


ESTIMATED_CAVEAT = "Estimated from save data. Items in storage or attached to bases are excluded."
FALLBACK_CAVEAT = "Loose counts may include stored or attached items."


def _rank(counts):
    return sorted(counts.items(), key=lambda item: (-item[1], item[0]))


def snapshot_counts(snapshot):
    """Return the aggregate fields shared by reports and recorded snapshots."""
    categories, classes = Counter(), Counter()
    for item in snapshot.inventory:
        classes[item["class"]] += 1
        categories[item["category"]] += 1
    estimate = snapshot.attachment
    return {
        "save_file": snapshot.file_name, "size_bytes": snapshot.size_bytes,
        "total_actors": len(snapshot.inventory), "parse_seconds": snapshot.parse_seconds,
        "tether_count": snapshot.summary.get("tether_count"),
        "category_counts": dict(_rank(categories)), "class_counts": dict(_rank(classes)),
        "loose_candidates": _loose_counts(snapshot.inventory if estimate is None else estimate.loose_actors,
                                         classified=estimate is not None),
        "attachment_counts": estimate.counts if estimate is not None else None,
    }


def _loose_counts(inventory, *, classified):
    classes, groups, minerals, unverified = (Counter() for _ in range(4))
    for item in inventory:
        kind, category = item["class"], item["category"]
        group = loose_candidate_group(kind, category)
        if group is None:
            if not classified:
                continue
            group = category.replace("_", " ").capitalize()
        classes[kind] += 1
        groups[group] += 1
        if category == "resource_nugget":
            mineral = mineral_name(kind)
            if mineral is None:
                unverified[kind] += 1
            else:
                minerals[mineral] += 1
    return {
        "total": sum(classes.values()), "by_class": dict(_rank(classes)),
        "by_category": dict(_rank(groups)), "by_mineral": dict(_rank(minerals)),
        "unverified_nuggets_by_class": dict(_rank(unverified)),
        "attachment_information_available": classified,
    }


def restore_loose_counts(loose):
    """Restore groups and filter scenery in history rows written before Layout B."""
    if "by_category" in loose:
        return loose
    catalog = _catalog()
    groups = Counter()
    candidates = {kind: count for kind, count in loose["by_class"].items()
                  if not is_world_scenery(kind)}
    unverified = {kind: count for kind, count in loose["unverified_nuggets_by_class"].items()
                  if not is_world_scenery(kind)}
    for kind, count in candidates.items():
        category = "resource_nugget" if kind in unverified else catalog.get(kind, {}).get("category")
        group = loose_candidate_group(kind, category)
        groups[group or "Other candidates"] += count
    return dict(loose, total=sum(candidates.values()), by_class=candidates,
                by_category=dict(_rank(groups)), unverified_nuggets_by_class=unverified)


def nugget_total(loose):
    return sum(loose["by_mineral"].values()) + sum(loose["unverified_nuggets_by_class"].values())


def _count_changes(current, previous):
    changes = {key: current.get(key, 0) - previous.get(key, 0)
               for key in current.keys() | previous.keys()}
    return {key: changes[key] for key in sorted(changes) if changes[key]}


def _compare(current, previous):
    loose, before_loose = current["loose_candidates"], previous["loose_candidates"]
    comparable = (loose.get("attachment_information_available", False)
                  == before_loose.get("attachment_information_available", False))
    tethers, before_tethers = current["tether_count"], previous["tether_count"]
    growth = current["size_bytes"] - previous["size_bytes"]
    return {
        "total_actors": current["total_actors"] - previous["total_actors"],
        "category_counts": _count_changes(current["category_counts"], previous["category_counts"]),
        "class_counts": _count_changes(current["class_counts"], previous["class_counts"]),
        "loose_candidates": loose["total"] - before_loose["total"] if comparable else None,
        "by_mineral": _count_changes(loose["by_mineral"], before_loose["by_mineral"]) if comparable else None,
        "tether_count": tethers - before_tethers if None not in (tethers, before_tethers) else None,
        "save_growth_bytes": growth,
        "save_growth_percent": 100 * growth / previous["size_bytes"] if previous["size_bytes"] else None,
    }


def evaluate_alerts(report, thresholds=None):
    """Return values at or above explicitly configured limits. Defaults to off.

    Keys are total_actors, loose_candidates, largest_hotspot, tether_count,
    size_bytes, and save_growth_bytes. Unavailable values skip evaluation.
    """
    if not thresholds:
        return []
    values = {key: report[key] for key in ("total_actors", "tether_count", "size_bytes")}
    values.update(
        loose_candidates=report["loose_candidates"]["total"],
        largest_hotspot=report["top_hotspots"][0]["count"] if report["top_hotspots"] else 0,
        save_growth_bytes=report["deltas"]["save_growth_bytes"] if report["deltas"] else None,
    )
    triggered = []
    for metric, threshold in thresholds.items():
        if metric not in values:
            raise ValueError(f"Unknown alert metric {metric!r}")
        if type(threshold) not in (int, float) or not math.isfinite(threshold) or threshold < 0:
            raise ValueError(f"Alert threshold for {metric!r} must be nonnegative and finite")
        value = values[metric]
        if value is not None and value >= threshold:
            triggered.append({"metric": metric, "value": value, "threshold": threshold})
    return triggered


def build_report(world_snapshot, previous_snapshot=None, *, thresholds=None, cell_size=DEFAULT_CELL_SIZE):
    """Build a report. The previous snapshot can also be a WorldHistory row."""
    report = snapshot_counts(world_snapshot)
    estimate = world_snapshot.attachment
    hotspots = find_hotspots(world_snapshot.inventory if estimate is None else estimate.loose_actors,
                             cell_size, classified=estimate is not None)
    warnings = [ESTIMATED_CAVEAT if estimate is not None else
                "Loose candidates may include stored or attached items. Attachment information is unavailable."]
    if world_snapshot.warning_count:
        warnings.append(f"Save parser reported {world_snapshot.warning_count:,} warnings.")
    if world_snapshot.summary.get("actor_table_complete") is False:
        warnings.append("The actor table is incomplete. Counts cover the decoded rows.")
    elif "actor_count" not in world_snapshot.summary and not world_snapshot.inventory:
        warnings.append("No world actor table was decoded.")
    if hotspots["unmapped_candidates"]:
        warnings.append(f"{hotspots['unmapped_candidates']:,} loose candidates lack usable XYZ or a planet assignment.")
    previous = (snapshot_counts(previous_snapshot) if previous_snapshot is not None
                and not isinstance(previous_snapshot, Mapping) else previous_snapshot)
    report.update(
        deltas=_compare(report, previous) if previous is not None else None,
        top_classes=list(report["class_counts"].items())[:10],
        top_hotspots=hotspots["clusters"][:5],
        unmapped_candidates=hotspots["unmapped_candidates"],
        unknown_state_count=estimate.counts["by_state"]["unknown"] if estimate is not None else None,
        attachment_information_available=hotspots["attachment_information_available"],
        warnings=warnings,
    )
    report["alerts"] = evaluate_alerts(report, thresholds)
    return report


def read_snapshot(path):
    """Read a save in place for a one-off report without importing Qt."""
    path = Path(path)
    before = path.stat()
    if before.st_size > MAX_SAVE_BYTES:
        raise ValueError("save exceeds the 256 MiB limit")
    start = time.monotonic()
    summary, inventory, warnings, estimate = parse_world(path)
    after = path.stat()
    if (before.st_mtime_ns, before.st_size) != (after.st_mtime_ns, after.st_size):
        raise ValueError("save changed while being read")
    return WorldSnapshot(path.name, before.st_mtime, before.st_size, datetime.now(timezone.utc),
                         time.monotonic() - start, summary, inventory, warnings, estimate, before.st_mtime_ns)


def _print_counts(heading, rows):
    print(f"\n{heading}")
    for name, count in rows:
        print(f"  {count:>7,d}  {name}")
    if not rows:
        print("  None")


def _display_class(kind):
    label = _catalog().get(kind, {}).get("label")
    return f"{label} ({kind})" if label else kind


def _print_report(report):
    print(f"World load for {report['save_file']}")
    print(f"{report['total_actors']:,} world actors | {report['size_bytes']:,} bytes on disk")
    tethers = report["tether_count"]
    print(f"Placed tether posts  {tethers:,}" if tethers is not None else "Placed tether posts  unavailable")
    loose = report["loose_candidates"]
    estimated = loose["attachment_information_available"]
    caption = "Estimated loose objects" if estimated else "Loose candidates"
    print(f"{caption}  {loose['total']:,}")
    _print_counts("Actor categories", list(report["category_counts"].items()))
    _print_counts("Top actor classes", [(_display_class(kind), n) for kind, n in report["top_classes"]])
    caption = "Estimated loose" if estimated else "Loose-candidate"
    _print_counts(f"{caption} nuggets by verified resource label", list(loose["by_mineral"].items()))
    if loose["unverified_nuggets_by_class"]:
        _print_counts("Nuggets with unverified labels", list(loose["unverified_nuggets_by_class"].items()))
    print(f"\n{caption} hotspots")
    for cluster in report["top_hotspots"]:
        classes = ", ".join(f"{_display_class(kind)} ({count:,})" for kind, count in cluster["top_classes"])
        print(f"  {cluster['count']:,} items within {cluster['radius'] / 100:,.1f} m of the centre")
        print(f"    {cluster['location']}")
        print(f"    {classes}")
    if not report["top_hotspots"]:
        print("  None")
    for warning in report["warnings"]:
        print(f"\n{warning}")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Report world load and loose-candidate hotspots from a local save.")
    parser.add_argument("file", type=Path, metavar="FILE")
    args = parser.parse_args(argv)
    try:
        report = build_report(read_snapshot(args.file))
    except Exception as exc:
        # Parser exceptions can include private data from the save.
        parser.error(f"Could not build a report for {args.file.name} ({type(exc).__name__}).")
    _print_report(report)


if __name__ == "__main__":
    main()
