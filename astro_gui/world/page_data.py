"""Background report, history, and alert settings work for the World page."""

import json
import os
from pathlib import Path
from queue import SimpleQueue
from tempfile import NamedTemporaryFile
from threading import Event, Thread
import time

from .history import WorldHistory
from .load_report import build_report


TREND_SECONDS = 24 * 60 * 60
TREND_MIN_POINTS = 30
ALERT_FIELDS = ("loose_candidates", "nuggets")
DEFAULT_ALERTS = dict(enabled=False, loose_candidates=None, nuggets=None)


def _read_settings(path):
    settings = DEFAULT_ALERTS.copy()
    try:
        alerts = json.loads(path.read_text(encoding="utf-8")).get("world_alerts", {})
        settings["enabled"] = alerts.get("enabled") is True
        for key in ALERT_FIELDS:
            value = alerts.get(key)
            if type(value) is int and value >= 0:
                settings[key] = value
    except (OSError, ValueError, AttributeError):
        pass
    return settings


def _write_settings(path, alerts):
    try:
        settings = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        settings = {}
    settings["world_alerts"] = alerts
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(settings, stream, indent=2)
            stream.write("\n")
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _read_trends(history):
    """Return chart series and lag marks. Estimated loose counts replace candidates when present."""
    since = history.trend_start(time.time() - TREND_SECONDS, TREND_MIN_POINTS)
    loose = [sample for sample in history.series("loose_total", since) if sample[1] is not None]
    if loose:
        nuggets = [sample for sample in history.series("loose_nuggets", since) if sample[1] is not None]
    else:
        loose, nuggets = history.series("loose_candidates", since), history.series("nuggets", since)
    return (
        tuple(_chart_samples(samples) for samples in (loose, nuggets, history.series("active_fps", since))),
        history.lag_marks(since),
    )


def _chart_samples(samples):
    """Keep extrema and idle gaps when many readings fit in the same plot."""
    if len(samples) <= 256:
        return samples
    stride = (len(samples) + 127) // 128
    result = []
    for start in range(0, len(samples), stride):
        stop = min(len(samples), start + stride)
        active = [index for index in range(start, stop) if samples[index][1] is not None]
        idle = next((index for index in range(start, stop) if samples[index][1] is None), None)
        keep = {start, stop - 1}
        if active:
            keep.add(min(active, key=lambda index: samples[index][1]))
            keep.add(max(active, key=lambda index: samples[index][1]))
        if idle is not None:
            keep.add(idle)
        result.extend(samples[index] for index in sorted(keep))
    return result


class WorldPageData:
    """Serialize work per folder and deliver plain Python results to the GUI."""

    def __init__(self, folder, previous=None):
        self.results = SimpleQueue()
        self._requests = SimpleQueue()
        self._stopping = Event()
        self._thread = Thread(target=self._run, args=(folder, previous), name="AstroWorldHistory")
        self._thread.start()

    def is_running(self):
        return self._thread.is_alive()

    def submit(self, action, value=None):
        self._requests.put((action, value))

    def stop(self):
        # Finish writes already requested. The worker never references a Qt object.
        self._stopping.set()
        self.submit("stop")

    def _run(self, folder, previous):
        if previous is not None:
            previous._thread.join()
        settings_path = folder / "AstroLauncherGUI" / "settings.json"
        history = None
        report = previous = None
        try:
            history = WorldHistory(folder)
            rows = history.recent_snapshots()
            report = rows[0] if rows else None
            previous = rows[1] if len(rows) > 1 else None
            trends = _read_trends(history)
        except Exception:
            # Storage trouble, or an unexpected failure, must not stop the first result.
            history, trends = None, None
        self.results.put(("initial", (report, previous, _read_settings(settings_path), trends)))
        while True:
            action, value = self._requests.get()
            if action == "stop":
                return
            if action == "read_error":
                self.results.put(("read_error", None))
                continue
            if action == "trends" and self._stopping.is_set():
                continue
            if action == "snapshot":
                try:
                    current = build_report(value, report)
                    read_at = value.parsed_at.timestamp()
                except Exception:
                    # Parser-shaped data may still fail at the reporting stage.
                    self.results.put(("read_error", None))
                    continue
                self.results.put(("report", (current, report, read_at)))
                report = current
            try:
                if action == "settings":
                    _write_settings(settings_path, value)
                    self.results.put(("settings", value))
                elif history is not None:
                    if action == "snapshot":
                        history.record_world_snapshot(value, counts=report)
                    elif action == "health" and not history.record_health(value):
                        continue
                    elif action == "mark":
                        history.mark_lag()
                    if not self._stopping.is_set():
                        self.results.put(("trends", _read_trends(history)))
            except Exception:
                # Storage errors and anything unexpected are reported to the page. The worker
                # keeps serving later requests instead of leaving them queued forever.
                if action == "settings":
                    self.results.put(("settings_error", None))
                else:
                    history = None
                    self.results.put(("history_error", None))
