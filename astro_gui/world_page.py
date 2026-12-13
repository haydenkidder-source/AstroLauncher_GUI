"""Live World page in the approved two-column layout."""

from datetime import datetime
from queue import Empty
import time

from PySide6.QtCore import QRegularExpression, Qt, QTimer, Signal
from PySide6.QtGui import QRegularExpressionValidator
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QFormLayout, QHeaderView, QLineEdit,
    QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from .theme import GREEN, MUTED, Status, column, heading, label, metric_card, panel, row
from .world.actors import _catalog
from .world.load_report import ESTIMATED_CAVEAT, FALLBACK_CAVEAT, nugget_total
from .world.page_data import ALERT_FIELDS, DEFAULT_ALERTS, WorldPageData
from .world_chart import CENTER, ESTIMATED_CAPTIONS, LEFT, RIGHT, SERIES, TrendChart


ALERT_COLOR = "#ff8a3d"
SAVE_TIMEOUT_MS = 60000
CLOCK_TOLERANCE_S = 0.25
DASH = "—"
UNVERIFIED = "Unverified"


class WorldTable(QTableWidget):
    def __init__(self, headers, widths, numeric):
        super().__init__(0, len(headers))
        self.setHorizontalHeaderLabels(headers)
        self.setAlternatingRowColors(True)
        self.setShowGrid(False)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.verticalHeader().hide()
        self.verticalHeader().setMinimumSectionSize(22)
        self.verticalHeader().setDefaultSectionSize(22)
        header = self.horizontalHeader()
        header.setFixedHeight(26)
        self.alignments = [RIGHT if index in numeric else LEFT for index in range(len(headers))]
        for index, width in enumerate(widths):
            if width is None:
                header.setSectionResizeMode(index, QHeaderView.ResizeMode.Stretch)
            else:
                header.setSectionResizeMode(index, QHeaderView.ResizeMode.Fixed)
                self.setColumnWidth(index, width)
            self.horizontalHeaderItem(index).setTextAlignment(self.alignments[index])

    def set_rows(self, rows, visible_rows=None):
        self.setRowCount(len(rows))
        shown = len(rows) if visible_rows is None else min(len(rows), visible_rows)
        self.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded if shown < len(rows)
            else Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.setFixedHeight(26 + 22 * shown)
        for index, values in enumerate(rows):
            for col, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setTextAlignment(self.alignments[col])
                item.setToolTip(value)
                self.setItem(index, col, item)


def _count_card(title, group):
    frame, layout = panel(spacing=6, padding=12)
    layout.addWidget(label(title, "section"))
    table = WorldTable((group, "Count", "Δ vs prior"), (None, 58, 80), (1, 2))
    table.horizontalHeaderItem(2).setToolTip("Change vs previous save read")
    layout.addWidget(table)
    layout.addStretch()
    return frame, table


def _delta(value):
    if value is None:
        return DASH
    return f"{value:+,}" if value else "0"


def _count_rows(current, previous):
    if current is None:
        return [(DASH, DASH, DASH)]
    names = current.keys() | (previous or {}).keys()
    names = sorted(names, key=lambda name: (-current.get(name, 0), name))
    return [(name, f"{current.get(name, 0):,}",
             _delta(current.get(name, 0) - previous.get(name, 0) if previous is not None else None))
            for name in names] or [(DASH, "0", _delta(0 if previous is not None else None))]


def _mineral_counts(loose):
    counts = loose["by_mineral"].copy()
    unverified = sum(loose["unverified_nuggets_by_class"].values())
    if unverified:
        counts[UNVERIFIED] = unverified
    return counts


class AlertSettingsDialog(QDialog):
    save_requested = Signal(object)

    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("World alert settings")
        self.setMinimumWidth(372)
        self.setStyleSheet(
            "QDialog { background: #161b22; border: 1px solid #30363d; }"
            "QLineEdit { background: #0d1117; border: 1px solid #30363d;"
            " border-radius: 6px; padding: 6px 8px; }"
        )
        layout = column(self, 12, (16,) * 4)
        layout.addWidget(label("World alerts", "section"))
        layout.addWidget(label("Alerts appear in AstroLauncher on this machine.", "muted"))

        fields = QFormLayout()
        fields.setHorizontalSpacing(12)
        fields.setVerticalSpacing(8)
        self.switch = QPushButton()
        self.switch.setAccessibleName("World alerts")
        self.switch.setCheckable(True)
        self.switch.toggled.connect(self._update_switch)
        fields.addRow(label("Alerts", "strong"), self.switch)
        self.thresholds = {}
        for key, caption in zip(ALERT_FIELDS, ("Total loose candidates", "Total nuggets")):
            entry = QLineEdit()
            entry.setAccessibleName(caption)
            entry.setPlaceholderText("No threshold")
            entry.setValidator(QRegularExpressionValidator(QRegularExpression("[0-9]{0,64}"), entry))
            self.thresholds[key] = entry
            fields.addRow(label(caption), entry)
        layout.addLayout(fields)
        self.error = label("Could not save alert settings.", "update")
        self.error.hide()
        layout.addWidget(self.error)
        buttons = row()
        buttons.addStretch()
        self.cancel = QPushButton("Cancel")
        self.cancel.clicked.connect(self.reject)
        self.save = QPushButton("Save")
        self.save.setProperty("role", "primary")
        self.save.setDefault(True)
        self.save.clicked.connect(self._save)
        buttons.addWidget(self.cancel)
        buttons.addWidget(self.save)
        layout.addLayout(buttons)

    def load_settings(self, settings):
        self.error.hide()
        self.save.setEnabled(True)
        self.switch.setChecked(settings["enabled"])
        self._update_switch(self.switch.isChecked())
        for key, field in self.thresholds.items():
            field.setText("" if settings[key] is None else str(settings[key]))

    def _update_switch(self, on):
        self.switch.setText("On" if on else "Off")

    def _save(self):
        self.error.hide()
        self.save.setEnabled(False)
        settings = {"enabled": self.switch.isChecked()}
        for key, field in self.thresholds.items():
            settings[key] = int(field.text()) if field.text() else None
        self.save_requested.emit(settings)

    def save_failed(self):
        self.error.show()
        self.save.setEnabled(True)


class WorldPage(QWidget):
    refresh_requested = Signal()
    alerts_changed = Signal(int)

    def __init__(self):
        super().__init__()
        self.data = None
        self._stopping_data = None
        self.report = None
        self.settings = DEFAULT_ALERTS.copy()
        self.alert_count = 0
        self.settings_dialog = None
        self._settings_loaded = False
        self._history_available = False
        self._from_history = False
        self._read_at = None
        self._can_refresh = self._can_save = False
        self._save_requested_at = None
        self._backfill = None
        self._backfill_refresh = 0

        layout = column(self, 10)
        header = row()
        title = QVBoxLayout()
        title.setSpacing(4)
        title.addWidget(label("World", "title"))
        self.subtitle = label("", "muted")
        title.addWidget(self.subtitle)
        header.addLayout(title)
        header.addStretch()
        self.alerts = Status(role="muted")
        header.addWidget(self.alerts)
        self.settings_button = QPushButton("Settings")
        self.settings_button.setAccessibleName("Alert settings")
        self.settings_button.setToolTip("Alert settings")
        self.settings_button.clicked.connect(self.open_settings)
        header.addWidget(self.settings_button)
        header.addSpacing(8)
        self.refresh_button = QPushButton("Refresh now")
        self.refresh_button.clicked.connect(self.refresh_requested)
        header.addWidget(self.refresh_button)
        layout.addLayout(header)
        self.warning = label("", "update")
        self.warning.hide()
        layout.addWidget(self.warning)
        self._build_body(layout)

        self.age_timer = QTimer(self, interval=30000)
        self.age_timer.timeout.connect(self._refresh_age)
        self.age_timer.timeout.connect(self._refresh_trends)
        self.age_timer.start()
        self.results_timer = QTimer(self, interval=30)
        self.results_timer.timeout.connect(self._receive_results)
        self.save_timer = QTimer(self, singleShot=True)
        self.save_timer.timeout.connect(self._end_save)
        self._show_counts(None)
        self.set_refresh_mode(False, False)

    def _build_body(self, layout):
        body = row(12)
        summary = QWidget()
        summary.setFixedWidth(330)
        counts = column(summary, 10)
        loose, self.loose_table = _count_card("Loose-object candidates", "Category")
        minerals, self.mineral_table = _count_card("Nuggets by mineral", "Mineral")
        counts.addWidget(loose)
        counts.addWidget(minerals)
        self.tether_value = label(DASH, "metric")
        self.tether_delta = label("", "muted")
        counts.addWidget(metric_card("Tether count", self.tether_value, self.tether_delta))
        self.caveat = label(FALLBACK_CAVEAT, "muted")
        self.caveat.setWordWrap(True)
        counts.addWidget(self.caveat)
        counts.addStretch()
        body.addWidget(summary)

        detail = QWidget()
        evidence = column(detail, 10)
        trends, trend_layout = panel(spacing=6, padding=12)
        header = heading("Trends")
        self.mark_button = QPushButton("Mark lag now")
        self.mark_button.clicked.connect(self._mark_lag)
        header.addWidget(self.mark_button)
        trend_layout.addLayout(header)

        self.legend = QWidget()
        legend = row(14)
        self.legend.setLayout(legend)
        self.legend_captions = {}
        for caption, color in (*SERIES, ("Lag mark", MUTED)):
            entry = row(4)
            swatch = label("┊" if caption == "Lag mark" else "━")
            swatch.setStyleSheet(f"color: {color};")
            entry.addWidget(swatch)
            self.legend_captions[caption] = label(caption, "muted")
            entry.addWidget(self.legend_captions[caption])
            legend.addLayout(entry)
        legend.addStretch()
        trend_layout.addWidget(self.legend)
        self.chart = TrendChart()
        trend_layout.addWidget(self.chart, 1)

        self.waiting = QWidget()
        waiting = column(self.waiting)
        waiting.addStretch()
        for caption, role in (
            ("Waiting for the first autosave...", "section"),
            ("World counts and hotspots will appear after the save is read.", "muted"),
        ):
            message = label(caption, role)
            message.setAlignment(CENTER)
            message.setWordWrap(True)
            waiting.addWidget(message)
        waiting.addStretch()
        trend_layout.addWidget(self.waiting, 1)
        evidence.addWidget(trends, 1)

        hotspots, hotspot_layout = panel(spacing=6, padding=12)
        hot_header = heading("Hotspots")
        self.hotspot_detail = label("", "muted")
        hot_header.addWidget(self.hotspot_detail)
        hotspot_layout.addLayout(hot_header)
        self.hotspot_table = WorldTable(("Planet", "Area (m)", "Count", "Top classes"),
                                        (82, 168, 58, None), (2,))
        hotspot_layout.addWidget(self.hotspot_table)
        evidence.addWidget(hotspots)
        body.addWidget(detail, 1)
        layout.addLayout(body, 1)

    def set_folder(self, folder):
        self._stop_data()
        self._end_save()
        self._settings_loaded = self._history_available = self._from_history = False
        self._read_at = self._backfill = None
        self.settings = DEFAULT_ALERTS.copy()
        self.warning.hide()
        self.chart.set_trends(([], [], []), [])
        self._show_counts(None)
        if folder is not None:
            self.data = WorldPageData(folder, self._stopping_data)
            self._stopping_data = None
            self.results_timer.start()

    def _stop_data(self):
        self.results_timer.stop()
        if self.settings_dialog is not None:
            self.settings_dialog.reject()
        if self.data is not None:
            self.data.stop()
            self._stopping_data = self.data
            self.data = None

    def stop(self):
        self.age_timer.stop()
        self.save_timer.stop()
        self._stop_data()

    def writes_pending(self):
        return self._stopping_data is not None and self._stopping_data.is_running()

    def record_snapshot(self, snapshot):
        if self.data is not None:
            self.data.submit("snapshot", snapshot)
        # File times can trail the clock that stamped the request by one clock tick (~16 ms on Windows),
        # so a save finished a few milliseconds after the click must still count as new.
        if (self._save_requested_at is not None
                and snapshot.mtime >= self._save_requested_at - CLOCK_TOLERANCE_S):
            self._end_save()

    def record_health(self, snapshot):
        if self.data is not None:
            self.data.submit("health", snapshot)

    def record_error(self):
        if self.data is not None:
            self.data.submit("read_error")

    def _refresh_trends(self):
        if self.data is not None and self._history_available:
            self.data.submit("trends")

    def _mark_lag(self):
        if self.data is not None and self._history_available:
            self.data.submit("mark")

    def _receive_results(self):
        try:
            while self.data is not None:
                action, value = self.data.results.get_nowait()
                if action == "initial":
                    report, previous, self.settings, trends = value
                    self._settings_loaded = True
                    self._history_available = trends is not None
                    if trends is not None:
                        self.chart.set_trends(*trends)
                    if report is not None:
                        self._from_history = True
                        self._read_at = report["ts"]
                    self._show_counts(report, previous)
                elif action == "report":
                    report, previous, self._read_at = value
                    self._from_history = False
                    self.warning.hide()
                    self._show_counts(report, previous)
                elif action == "trends":
                    self.chart.set_trends(*value)
                elif action == "history_error":
                    self._history_available = False
                    self.mark_button.setEnabled(False)
                    self.mark_button.setToolTip("World history is unavailable.")
                elif action == "read_error":
                    self.show_read_error()
                elif action == "settings":
                    self.settings = value
                    self._refresh_alerts()
                    if self.settings_dialog is not None:
                        self.settings_dialog.accept()
                elif action == "settings_error" and self.settings_dialog is not None:
                    self.settings_dialog.save_failed()
        except Empty:
            return

    def show_read_error(self):
        caption = "Save could not be read"
        if self.report is not None:
            caption += " · Showing the last successful read"
        self.warning.setText(caption)
        self.warning.show()

    def _show_counts(self, report, previous=None):
        self.report = report
        self._refresh_age()
        self._refresh_alerts()
        self.settings_button.setEnabled(self._settings_loaded)
        has_report = report is not None
        self.waiting.setVisible(not has_report)
        for widget in (self.caveat, self.legend, self.chart):
            widget.setVisible(has_report)
        self.mark_button.setEnabled(self._history_available and has_report)
        self.mark_button.setToolTip("" if self._history_available else "World history is unavailable.")
        loose = report["loose_candidates"] if has_report else None
        before = previous["loose_candidates"] if previous is not None else None
        estimated = bool(loose and loose.get("attachment_information_available"))
        if before is not None and bool(before.get("attachment_information_available")) != estimated:
            before = None  # Candidate counts and estimated loose counts are not comparable.
        self.caveat.setText(ESTIMATED_CAVEAT if estimated else FALLBACK_CAVEAT)
        for (caption, _), estimated_caption in zip(SERIES, ESTIMATED_CAPTIONS):
            self.legend_captions[caption].setText(estimated_caption if estimated else caption)
        self.loose_table.set_rows(_count_rows(loose["by_category"] if loose else None,
                                            before["by_category"] if before else None), visible_rows=4)
        self.mineral_table.set_rows(_count_rows(_mineral_counts(loose) if loose else None,
                                               _mineral_counts(before) if before else None), visible_rows=5)
        tethers = report["tether_count"] if has_report else None
        prior_tethers = previous["tether_count"] if previous is not None else None
        self.tether_value.setText(DASH if tethers is None else f"{tethers:,}")
        self.tether_delta.setText(
            "Awaiting save data" if not has_report else
            "No previous read" if previous is None else
            "Change unavailable" if None in (tethers, prior_tethers) else
            f"{_delta(tethers - prior_tethers)} vs previous read"
        )
        self._show_hotspots(report)

    def _show_hotspots(self, report):
        hotspots = report.get("top_hotspots", ()) if report is not None else ()
        detail = ""
        if self._from_history:
            detail = "Updates after the next read"
        elif report is not None:
            detail = "Top 5 by count" if hotspots else "No hotspots found"
        self.hotspot_detail.setText(detail)
        catalog = _catalog() if hotspots else {}
        rows = []
        for cluster in hotspots:
            coords = " · ".join(f"{axis} {value / 100:,.0f}".replace("-", "−")
                                for axis, value in zip("XYZ", cluster["centre"]))
            classes = []
            for kind, _ in cluster["top_classes"]:
                name = catalog.get(kind, {}).get("label", kind)
                if name.endswith(" nuggets"):
                    name = name[:-len(" nuggets")]
                classes.append(name)
            rows.append((cluster["planet"], coords, f"{cluster['count']:,}", " · ".join(classes[:2])))
        self.hotspot_table.set_rows(rows)
        for index, cluster in enumerate(hotspots):
            self.hotspot_table.item(index, 1).setToolTip(
                f"{cluster['location']} · {cluster['radius'] / 100:,.1f} m radius"
            )
            self.hotspot_table.item(index, 3).setToolTip("\n".join(
                f"{catalog.get(kind, {}).get('label', kind)} ({count:,})"
                for kind, count in cluster["top_classes"]
            ))

    def _refresh_age(self):
        if self._read_at is None:
            caption = "No save read yet"
        else:
            age = max(0, int((time.time() - self._read_at) / 60))
            stamp = datetime.fromtimestamp(self._read_at).strftime("%H:%M")
            history = " · from history" if self._from_history else ""
            caption = (f"Last save read {stamp} ({age} min ago) · "
                       f"{self.report['parse_seconds']:.1f} s parse{history}")
        if self._backfill is None:
            self.subtitle.setText(caption)
            self.subtitle.setToolTip("")
        else:
            self.subtitle.setText("Backfilling history ({}/{})...".format(*self._backfill))
            self.subtitle.setToolTip(caption)

    def set_backfill(self, done, total):
        """Show import progress in the subtitle. A total of zero means it has finished."""
        self._backfill = (done, total) if total else None
        self._refresh_age()
        now = time.monotonic()
        if self.data is not None and self._history_available and (not total or now - self._backfill_refresh >= 3):
            self._backfill_refresh = now
            self.data.submit("trends")

    def _refresh_alerts(self):
        on = self.settings["enabled"]
        count = 0
        if on and self.report is not None:
            loose = self.report["loose_candidates"]
            values = (loose["total"], nugget_total(loose))
            count = sum(self.settings[key] is not None and value > self.settings[key]
                        for key, value in zip(ALERT_FIELDS, values))
        caption = "Alerts on" if on else "Alerts off"
        if count:
            caption += f" · {count} triggered"
        self.alerts.update_status(caption, ALERT_COLOR if count else GREEN if on else MUTED)
        self.alerts.caption.setStyleSheet("color: #ffad78;" if count else "")
        if count != self.alert_count:
            self.alert_count = count
            self.alerts_changed.emit(count)

    def open_settings(self):
        if not self._settings_loaded:
            return
        if self.settings_dialog is None:
            self.settings_dialog = AlertSettingsDialog(self)
            self.settings_dialog.save_requested.connect(self._save_settings)
        self.settings_dialog.load_settings(self.settings)
        self.settings_dialog.open()

    def _save_settings(self, settings):
        if self.data is not None:
            self.data.submit("settings", settings)

    def set_refresh_mode(self, can_refresh, can_save):
        self._can_refresh, self._can_save = can_refresh, can_save
        self._update_refresh_button()

    def _update_refresh_button(self):
        saving = self.save_timer.isActive()
        self.refresh_button.setText("Saving..." if saving else "Refresh now")
        self.refresh_button.setEnabled(self._can_refresh and not saving)
        if saving:
            hint = "Waiting for the launcher to produce a new save."
        elif self._can_save:
            hint = "Ask the launcher to save, then read the new save."
        elif self._can_refresh:
            hint = "Re-read the newest save because this window has no ready launcher."
        else:
            hint = "Select a server folder to read world saves."
        self.refresh_button.setToolTip(hint)

    def begin_save(self, requested_at):
        self._save_requested_at = requested_at
        self.save_timer.start(SAVE_TIMEOUT_MS)
        self._update_refresh_button()

    def _end_save(self):
        self.save_timer.stop()
        self._save_requested_at = None
        self._update_refresh_button()
