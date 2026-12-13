"""Save snapshot data and parsing shared by the watcher and the report CLI."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

from . import actors, astro_save, attachment


MAX_SAVE_BYTES = 256 * 1024 * 1024


@dataclass(frozen=True)
class AttachmentEstimate:
    counts: dict
    loose_actors: tuple


@dataclass(frozen=True)
class WorldSnapshot:
    file_name: str
    mtime: float  # Unix timestamp
    size_bytes: int
    parsed_at: datetime
    parse_seconds: float
    summary: dict
    inventory: list
    warning_count: int
    attachment: Optional[AttachmentEstimate] = None
    mtime_ns: Optional[int] = None


def mineral_name(kind):
    """Return the verified mineral label for a nugget class, if available."""
    entry = actors._catalog().get(kind)
    if entry and entry["confidence"] == "verified" and entry["category"] == "resource_nugget":
        label = entry["label"]
        return label[:-len(" nuggets")] if label.endswith(" nuggets") else label
    return None


def estimate_attachment(inventory, classified):
    """Aggregate states in actor-table order and retain loose actors for clustering."""
    if len(classified) != len(inventory):
        raise ValueError("incomplete attachment classification")
    states = dict.fromkeys(attachment.STATES, 0)
    categories, minerals, planets = (defaultdict(Counter) for _ in range(3))
    confidence = Counter()
    loose = []
    for item, row in zip(inventory, classified):
        state = row["state"]
        states[state] += 1
        confidence[row["confidence"]] += 1
        category = item["category"]
        categories[category][state] += 1
        planets[item.get("planet") or "unknown"][state] += 1
        if category == "resource_nugget":
            kind = item["class"]
            minerals[mineral_name(kind) or kind][state] += 1
        if state == "loose":
            loose.append(item)
    return AttachmentEstimate(dict(by_state=states, by_category=dict(categories),
                                   nuggets_by_mineral=dict(minerals), by_planet=dict(planets),
                                   by_confidence=dict(confidence)), tuple(loose))


def parse_world(path, *, classifier=None):
    """Decode one save and estimate attachment using the same world inventory."""
    save = astro_save.load_save(path)
    if "raw" in save:
        raise ValueError("incomplete GVAS data")
    summary, inventory = astro_save.summarize(save), actors.actor_inventory(save)
    estimate = None
    if summary.get("format_version") == 52 and summary.get("actor_table_complete"):
        try:
            classify = attachment.classify_actors if classifier is None else classifier
            estimate = estimate_attachment(inventory, classify(save, inventory))
        except Exception:
            # Keep the decoded inventory usable if attachment classification fails.
            pass
    return summary, inventory, len(save["warnings"]), estimate
