"""Save snapshot data and parsing shared by the watcher and the report CLI."""

from dataclasses import dataclass
from datetime import datetime

from . import actors, astro_save


MAX_SAVE_BYTES = 256 * 1024 * 1024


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


def parse_world(path):
    """Return (summary, inventory, warning_count) for a save path."""
    save = astro_save.load_save(path)
    if "raw" in save:
        raise ValueError("incomplete GVAS data")
    return astro_save.summarize(save), actors.actor_inventory(save), len(save["warnings"])
