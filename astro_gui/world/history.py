"""Local SQLite history for one server, with UTC Unix timestamps.

Save reads record aggregate actor counts, including attachment states by
category, nugget mineral, and planet, plus classifier confidence. Backfilled
reads use the save's timestamp and carry a flag. Trending estimated loose
counts tests whether they spike on arrival at a planet and drop as items
move into storage. Health samples and lag marks provide timing context.
"""

from bisect import bisect_left
from collections import Counter
from contextlib import closing, contextmanager
from datetime import datetime, timedelta
import json
import math
from pathlib import Path
import sqlite3
import time

from .load_report import nugget_total, restore_loose_counts, snapshot_counts


HEALTH_RETENTION_SECONDS = 30 * 24 * 60 * 60
HEALTH_INTERVAL_SECONDS = 10
IDLE_FPS = 3.5

_SCHEMA = """
CREATE TABLE IF NOT EXISTS world_snapshots (
    id INTEGER PRIMARY KEY, ts REAL NOT NULL, save_file TEXT NOT NULL,
    size_bytes INTEGER NOT NULL, total_actors INTEGER NOT NULL,
    category_counts_json TEXT NOT NULL, class_counts_json TEXT NOT NULL,
    loose_candidates_json TEXT NOT NULL, tether_count INTEGER, parse_seconds REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS world_snapshots_ts ON world_snapshots (ts, id);
CREATE TABLE IF NOT EXISTS health_samples (
    ts REAL PRIMARY KEY, launcher_status TEXT NOT NULL, avg_fps REAL,
    players_in_game INTEGER, players_known INTEGER
);
CREATE TABLE IF NOT EXISTS lag_marks (
    id INTEGER PRIMARY KEY, ts REAL NOT NULL, note TEXT
);
"""
_COUNT_FIELDS = ("category_counts", "class_counts", "loose_candidates")
_WORLD_METRICS = ("total_actors", "size_bytes", "tether_count", "parse_seconds")
_HEALTH_METRICS = ("avg_fps", "players_in_game", "players_known")
_INT64_MIN, _INT64_MAX = -(2 ** 63), 2 ** 63 - 1
_SNAPSHOT_COLUMNS = {
    "attachment_counts_json": "TEXT",
    "save_mtime_ns": "INTEGER",
    "backfilled": "INTEGER NOT NULL DEFAULT 0",
}


def _clamped_int(value):
    """Return an int64 for a required column. Non-finite or non-numeric input becomes zero."""
    try:
        if isinstance(value, float):
            value = round(value) if math.isfinite(value) else 0
        return max(_INT64_MIN, min(_INT64_MAX, int(value)))
    except (TypeError, ValueError, OverflowError):
        return 0


def _optional_int(value):
    """Return an int64 for a nullable column, or None when the value is missing or unusable."""
    if value is None or isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, float) and not math.isfinite(value):
        return None
    value = int(value)
    return value if _INT64_MIN <= value <= _INT64_MAX else None


def _finite(value, default=None):
    """Return a finite float, or the default for missing, non-numeric or non-finite input."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    try:
        value = float(value)
    except OverflowError:
        return default
    return value if math.isfinite(value) else default


class WorldHistory:
    """Open or create <server>/AstroLauncherGUI/history.sqlite, or use db_path.

    Connections belong to individual calls. SQLite serializes writers even
    when different WorldHistory instances use the same file.
    """

    def __init__(self, server_folder=None, *, db_path=None):
        if db_path is None:
            if server_folder is None:
                raise ValueError("A server folder or db_path is required")
            db_path = Path(server_folder) / "AstroLauncherGUI" / "history.sqlite"
        self.path = Path(db_path).resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            connection.executescript(_SCHEMA)
            connection.execute("BEGIN IMMEDIATE")
            existing = {row["name"] for row in connection.execute("PRAGMA table_info(world_snapshots)")}
            for name, definition in _SNAPSHOT_COLUMNS.items():
                if name not in existing:
                    connection.execute(f"ALTER TABLE world_snapshots ADD COLUMN {name} {definition}")
            connection.execute(
                """CREATE INDEX IF NOT EXISTS world_snapshots_source
                   ON world_snapshots (save_file COLLATE NOCASE, save_mtime_ns)"""
            )
            self._prune_health(connection, time.time())

    @contextmanager
    def _connect(self):
        with closing(sqlite3.connect(self.path, timeout=10)) as connection:
            connection.row_factory = sqlite3.Row
            with connection:
                yield connection

    def record_world_snapshot(self, snapshot, *, counts=None, historical_at=None):
        """Record aggregate counts and return the row ID.

        A save already recorded with the same name and modification time (and size, for
        live reads) is not recorded again. Its existing row ID is returned.
        """
        if counts is None:
            counts = snapshot_counts(snapshot)
        payloads = [json.dumps(counts[key], ensure_ascii=False) for key in _COUNT_FIELDS]
        estimate = counts.get("attachment_counts")
        estimate_json = json.dumps(estimate, ensure_ascii=False) if estimate is not None else None
        # Values come from parsers and the server API. SQLite integers are signed 64-bit.
        mtime_ns = _clamped_int(snapshot.mtime_ns if snapshot.mtime_ns is not None else snapshot.mtime * 1e9)
        row_values = (_clamped_int(counts["size_bytes"]), _clamped_int(counts["total_actors"]))
        tether_count = _optional_int(counts["tether_count"])
        parse_seconds = _finite(counts["parse_seconds"], 0.0)
        backfilled = historical_at is not None
        timestamp = historical_at if backfilled else snapshot.parsed_at
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            # A refresh or reopen of an unchanged file must not add a row. Imported files are
            # matched by name and modification time alone, live reads by size as well.
            stored = connection.execute(
                """SELECT id FROM world_snapshots
                   WHERE save_file = ? COLLATE NOCASE AND save_mtime_ns = ?
                     AND (? OR size_bytes = ?)""",
                (counts["save_file"], mtime_ns, backfilled, row_values[0]),
            ).fetchone()
            if stored is not None:
                return stored["id"]
            cursor = connection.execute(
                """INSERT INTO world_snapshots
                   (ts, save_file, size_bytes, total_actors, category_counts_json,
                    class_counts_json, loose_candidates_json, tether_count, parse_seconds,
                    attachment_counts_json, save_mtime_ns, backfilled)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (timestamp.timestamp(), counts["save_file"], *row_values, *payloads,
                 tether_count, parse_seconds, estimate_json, mtime_ns, backfilled),
            )
            return cursor.lastrowid

    def snapshot_count(self):
        with self._connect() as connection:
            return connection.execute("SELECT COUNT(*) FROM world_snapshots").fetchone()[0]

    def recorded_sources(self):
        """Return known file versions. Databases from Layout B lack older mtimes."""
        with self._connect() as connection:
            return {(name.casefold(), mtime) for name, mtime in connection.execute(
                "SELECT DISTINCT save_file, save_mtime_ns FROM world_snapshots WHERE save_mtime_ns IS NOT NULL"
            )}

    def trend_start(self, since, minimum_points):
        """Widen the default window when the last few saves span a longer period."""
        with self._connect() as connection:
            earliest = connection.execute(
                """SELECT MIN(ts) FROM
                   (SELECT ts FROM world_snapshots ORDER BY ts DESC, id DESC LIMIT ?)""",
                (minimum_points,),
            ).fetchone()[0]
        return min(earliest, since) if earliest is not None else since

    def record_health(self, snapshot):
        """Record reachable ServerSnapshot telemetry if ten seconds from any stored sample."""
        if not snapshot.reachable:
            return False
        ts = snapshot.fetched_at.timestamp()
        now = time.time()
        with self._connect() as connection:
            self._prune_health(connection, now)
            if ts < now - HEALTH_RETENTION_SECONDS:
                return False
            cursor = connection.execute(
                """INSERT INTO health_samples (ts, launcher_status, avg_fps, players_in_game, players_known)
                   SELECT ?, ?, ?, ?, ?
                   WHERE NOT EXISTS (SELECT 1 FROM health_samples WHERE ts > ? AND ts < ?)""",
                (ts, snapshot.launcher_status, _finite(snapshot.avg_fps),
                 _optional_int(snapshot.players_in_game), _optional_int(snapshot.players_known),
                 ts - HEALTH_INTERVAL_SECONDS, ts + HEALTH_INTERVAL_SECONDS),
            )
            return cursor.rowcount == 1

    def mark_lag(self, note=None):
        """Store a lag observation at the current time and return its row ID."""
        with self._connect() as connection:
            return connection.execute("INSERT INTO lag_marks (ts, note) VALUES (?, ?)",
                                      (time.time(), note)).lastrowid

    def latest_snapshot(self):
        """Return the newest world snapshot as a dict with decoded counts, or None."""
        return next(iter(self.recent_snapshots(1)), None)

    def recent_snapshots(self, limit=2):
        """Return the most recent aggregate world reads, newest first."""
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM world_snapshots ORDER BY ts DESC, id DESC LIMIT ?", (limit,),
            )
            result = []
            for row in rows:
                counts = dict(row)
                for field in _COUNT_FIELDS:
                    counts[field] = json.loads(counts.pop(field + "_json"))
                counts["loose_candidates"] = restore_loose_counts(counts["loose_candidates"])
                payload = counts.pop("attachment_counts_json")
                estimate = json.loads(payload) if payload is not None else None
                counts["attachment_counts"] = estimate
                counts["attachment_information_available"] = estimate is not None
                counts["unknown_state_count"] = estimate["by_state"]["unknown"] if estimate is not None else None
                result.append(counts)
        return result

    def lag_marks(self, since):
        """Return ordered timestamps for lag marks within the chart window."""
        with self._connect() as connection:
            return [row[0] for row in connection.execute(
                "SELECT ts FROM lag_marks WHERE ts >= ? ORDER BY ts", (since,),
            )]

    def series(self, metric, since=None):
        """Return ordered (ts, value) pairs at or after since (UTC seconds or datetime).

        Metrics include total_actors, tether_count, size_bytes, parse_seconds,
        loose_candidates, nuggets, category:<name>, class:<name>,
        mineral:<verified name>, loose_total, loose_nuggets, loose_planet:<name>,
        avg_fps, active_fps, players_in_game, and players_known. Missing count
        keys give zero. Estimated metrics leave gaps when classification is
        unavailable. active_fps leaves gaps for idle or unknown samples.
        """
        start = since.timestamp() if isinstance(since, datetime) else since
        if start is None:
            start = -math.inf
        with self._connect() as connection:
            if metric == "active_fps":
                return [tuple(row) for row in connection.execute(
                    """SELECT ts, CASE WHEN players_in_game > 0 AND avg_fps > ? THEN avg_fps END
                       FROM health_samples WHERE ts >= ? ORDER BY ts""",
                    (IDLE_FPS, max(start, time.time() - HEALTH_RETENTION_SECONDS)),
                )]
            if metric in _HEALTH_METRICS:
                start = max(start, time.time() - HEALTH_RETENTION_SECONDS)
                return [tuple(row) for row in connection.execute(
                    f"SELECT ts, {metric} FROM health_samples WHERE ts >= ? ORDER BY ts", (start,))]
            if metric in _WORLD_METRICS:
                return [tuple(row) for row in connection.execute(
                    f"SELECT ts, {metric} FROM world_snapshots WHERE ts >= ? ORDER BY ts, id", (start,))]

            group, sep, name = metric.partition(":")
            if metric in ("loose_total", "loose_nuggets") or (group == "loose_planet" and sep and name):
                rows = connection.execute(
                    """SELECT ts, attachment_counts_json FROM world_snapshots
                       WHERE ts >= ? ORDER BY ts, id""", (start,),
                )
                return [(ts, _loose_value(data, metric, name)) for ts, data in rows]
            if sep and name and group in ("category", "class"):
                column = group + "_counts_json"
                rows = connection.execute(
                    f"SELECT ts, {column} FROM world_snapshots WHERE ts >= ? ORDER BY ts, id", (start,))
                return [(ts, json.loads(counts).get(name, 0)) for ts, counts in rows]
            if (group == "mineral" and sep and name) or metric in ("loose_candidates", "nuggets"):
                rows = connection.execute(
                    "SELECT ts, loose_candidates_json FROM world_snapshots WHERE ts >= ? ORDER BY ts, id", (start,))
                counts = ((ts, restore_loose_counts(json.loads(data))) for ts, data in rows)
                if group == "mineral":
                    return [(ts, loose["by_mineral"].get(name, 0)) for ts, loose in counts]
                if metric == "nuggets":
                    return [(ts, nugget_total(loose)) for ts, loose in counts]
                return [(ts, loose["total"]) for ts, loose in counts]
        raise ValueError(f"Unknown history metric {metric!r}")

    def compare_lag_to_baseline(self):
        """Compare the nearest save per lag mark with the unmatched saves.

        Lag averages weight each mark equally, including repeated matches.
        Timestamp ties favor the earlier save. A count absent from a save is
        zero. Sample sizes include both marks and distinct matched snapshots.
        """
        with self._connect() as connection:
            connection.execute("BEGIN")
            marks = [row[0] for row in connection.execute("SELECT ts FROM lag_marks")]
            rows = connection.execute(
                """SELECT ts, category_counts_json, class_counts_json, attachment_counts_json
                   FROM world_snapshots ORDER BY ts, id"""
            ).fetchall()

        times = [row[0] for row in rows]
        matches = Counter(_nearest_index(times, mark) for mark in marks) if times else Counter()
        baseline_size = len(rows) - len(matches)
        result = {"status": "ok", "lag_marks": len(marks), "snapshot_count": len(rows),
                  "lag_samples": sum(matches.values()), "lag_snapshot_count": len(matches),
                  "baseline_samples": baseline_size, "categories": {}, "classes": {}, "loose_total": None}
        if len(marks) < 2 or len(rows) < 5:
            result.update(status="not enough data", reason="At least two lag marks and five snapshots are required.")
        elif not baseline_size:
            result.update(status="not enough data", reason="Every snapshot matched a lag mark. A baseline is required.")
        else:
            result["categories"] = _compare_counts(rows, 1, matches, len(marks), baseline_size)
            result["classes"] = _compare_counts(rows, 2, matches, len(marks), baseline_size)
            lag, baseline = [], []
            for index, row in enumerate(rows):
                loose = _loose_value(row["attachment_counts_json"], "loose_total")
                if loose is None:
                    continue
                weight = matches.get(index)
                if weight is None:
                    baseline.append(loose)
                else:
                    lag.extend([loose] * weight)
            if lag and baseline:
                result["loose_total"] = {"lag_average": sum(lag) / len(lag),
                                         "baseline_average": sum(baseline) / len(baseline),
                                         "lag_samples": len(lag), "baseline_samples": len(baseline)}
        return result

    def health_summary(self, window=3600, *, fps_below=None):
        """Summarize a trailing window in seconds (or timedelta) over active FPS.

        Idle samples have zero players or FPS at or below 3.5. Samples with
        missing FPS or unconfirmed player activity are counted separately.
        low_fps_samples is None until a caller supplies an FPS cutoff.
        """
        seconds = window.total_seconds() if isinstance(window, timedelta) else window
        if not math.isfinite(seconds) or seconds < 0:
            raise ValueError("window must be finite and nonnegative")
        if fps_below is not None and (not math.isfinite(fps_below) or fps_below <= 0):
            raise ValueError("fps_below must be positive and finite")
        now = time.time()
        start = now - min(seconds, HEALTH_RETENTION_SECONDS)
        with self._connect() as connection:
            row = connection.execute(
                """WITH readings AS (
                       SELECT CASE
                                  WHEN players_in_game = 0 OR avg_fps <= ? THEN 'idle'
                                  WHEN players_in_game > 0 AND avg_fps IS NOT NULL THEN 'active'
                                  ELSE 'unknown'
                              END AS state, avg_fps AS fps
                       FROM health_samples WHERE ts BETWEEN ? AND ?
                   )
                   SELECT COUNT(*) AS samples,
                          COUNT(CASE WHEN state = 'idle' THEN 1 END) AS idle_samples,
                          COUNT(CASE WHEN state = 'unknown' THEN 1 END) AS unknown_samples,
                          COUNT(CASE WHEN state = 'active' THEN 1 END) AS active_samples,
                          AVG(CASE WHEN state = 'active' THEN fps END) AS avg_fps,
                          MIN(CASE WHEN state = 'active' THEN fps END) AS min_fps,
                          MAX(CASE WHEN state = 'active' THEN fps END) AS max_fps,
                          CASE WHEN ? IS NOT NULL
                               THEN COUNT(CASE WHEN state = 'active' AND fps < ? THEN 1 END)
                          END AS low_fps_samples
                   FROM readings""",
                (IDLE_FPS, start, now, fps_below, fps_below),
            ).fetchone()
        return dict(row)

    def prune(self):
        """Delete health samples older than 30 days and return the deleted count."""
        with self._connect() as connection:
            return self._prune_health(connection, time.time())

    @staticmethod
    def _prune_health(connection, now):
        return connection.execute("DELETE FROM health_samples WHERE ts < ?",
                                  (now - HEALTH_RETENTION_SECONDS,)).rowcount


def _nearest_index(times, mark):
    insert_at = bisect_left(times, mark)
    if insert_at == 0:
        return 0
    earlier = times[insert_at - 1]
    if insert_at == len(times) or mark - earlier <= times[insert_at] - mark:
        return bisect_left(times, earlier)
    return insert_at


def _loose_value(data, metric, planet=None):
    if data is None:
        return None
    estimate = json.loads(data)
    if metric == "loose_total":
        return estimate["by_state"]["loose"]
    if metric == "loose_nuggets":
        return sum(counts.get("loose", 0) for counts in estimate["nuggets_by_mineral"].values())
    return estimate["by_planet"].get(planet, {}).get("loose", 0)


def _compare_counts(rows, column, matches, lag_size, baseline_size):
    lag, baseline = Counter(), Counter()
    for index, row in enumerate(rows):
        counts = json.loads(row[column])
        weight = matches.get(index)
        if weight is None:
            baseline.update(counts)
        else:
            lag.update({name: count * weight for name, count in counts.items()})
    return {name: {"lag_average": lag[name] / lag_size, "baseline_average": baseline[name] / baseline_size}
            for name in sorted(lag.keys() | baseline.keys())}
