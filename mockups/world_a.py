"""World mockup A: counts first, with full-width hotspots and trends."""

from PySide6.QtCore import QLineF, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (
    QAbstractItemView, QButtonGroup, QFrame, QHeaderView, QPushButton,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from astro_gui.theme import (
    GREEN, MUTED, STYLESHEET, Status, column, heading, label, metric_card, panel, row, rule,
)


# Hand-authored examples. No save files, server snapshots, or player data are used.
CATEGORIES = (
    ("Resource nuggets", 428, 31),
    ("Debris", 166, -8),
    ("Portable gear", 102, 19),
    ("Bundles", 48, 0),
)
MINERALS = (
    ("Laterite", 142, 18),
    ("Malachite", 106, -3),
    ("Quartz", 78, 7),
    ("Sphalerite", 62, 9),
    ("Wolframite", 40, 0),
)
HOTSPOTS = (
    ("Sylva", "X 120 · Y −80 · Z 36", 182, "Laterite · Debris"),
    ("Desolo", "X −240 · Y 160 · Z 52", 136, "Wolframite · Bundles"),
    ("Sylva", "X 440 · Y 310 · Z −20", 94, "Malachite · Debris"),
    ("Calidor", "X 90 · Y −320 · Z 80", 71, "Quartz · Portable gear"),
    ("Desolo", "X −610 · Y 90 · Z −48", 49, "Sphalerite · Debris"),
)
TETHERS = 126
SERIES = (
    ("Loose candidates", "#ff8a3d", 800, (472, 490, 531, 620, 588, 670, 702, 744)),
    ("Nuggets", "#ffad78", 800, (226, 252, 270, 331, 310, 380, 397, 428)),
    ("Server FPS", GREEN, 60, (57, 54, 55, 37, 52, 47, 30, 53)),
)
MINUTES = (0, 9, 18, 27, 36, 45, 54, 58)
LAG_MINUTES = (27, 54)

LEFT = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
RIGHT = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
CENTER = Qt.AlignmentFlag.AlignCenter


class TrendChart(QWidget):
    """Paint the example history with separate count and FPS scales."""

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(106)
        self.setAccessibleName("Example trends for loose candidates, nuggets, and server FPS")
        self.setAccessibleDescription("Two lag marks at 13:47 and 14:14.")

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        font = painter.font()
        font.setPixelSize(11)
        painter.setFont(font)
        plot = QRectF(37, 19, self.width() - 74, self.height() - 40)
        fps_max = SERIES[-1][2]
        count_max = SERIES[0][2]

        def x_at(minute):
            return plot.left() + plot.width() * minute / 60

        painter.setPen(QColor(MUTED))
        painter.drawText(QRectF(0, 0, 65, 14), LEFT, "Count")
        painter.drawText(QRectF(self.width() - 60, 0, 60, 14), RIGHT, "FPS")
        for tick in range(5):
            y = plot.bottom() - plot.height() * tick / 4
            painter.setPen(QColor("#30363d"))
            painter.drawLine(QLineF(plot.left(), y, plot.right(), y))
            painter.setPen(QColor(MUTED))
            painter.drawText(QRectF(0, y - 7, 29, 14), RIGHT, str(count_max * tick // 4))
            painter.drawText(QRectF(plot.right() + 8, y - 7, 29, 14), LEFT, str(fps_max * tick // 4))
        for minute, caption in zip(range(0, 61, 15), ("13:20", "13:35", "13:50", "14:05", "14:20")):
            painter.drawText(QRectF(x_at(minute) - 26, plot.bottom() + 5, 52, 15), CENTER, caption)

        painter.setPen(QPen(QColor(MUTED), 1, Qt.PenStyle.DashLine))
        for minute in LAG_MINUTES:
            x = x_at(minute)
            painter.drawLine(QLineF(x, plot.top(), x, plot.bottom()))

        for _, color, maximum, values in SERIES:
            points = QPolygonF([
                QPointF(x_at(minute), plot.bottom() - plot.height() * value / maximum)
                for minute, value in zip(MINUTES, values)
            ])
            painter.setPen(QPen(QColor(color), 2))
            painter.drawPolyline(points)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(color))
            for point in points:
                painter.drawEllipse(point, 2.5, 2.5)


def _table(headers, rows, widths, numeric):
    row_height = 22
    header_height = 26
    table = QTableWidget(len(rows), len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.setAlternatingRowColors(True)
    table.setShowGrid(False)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
    table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    table.verticalHeader().hide()
    table.verticalHeader().setMinimumSectionSize(row_height)
    table.verticalHeader().setDefaultSectionSize(row_height)
    header = table.horizontalHeader()
    header.setFixedHeight(header_height)
    table.setFixedHeight(header_height + row_height * len(rows))
    for index, width in enumerate(widths):
        if width is None:
            header.setSectionResizeMode(index, QHeaderView.ResizeMode.Stretch)
        else:
            header.setSectionResizeMode(index, QHeaderView.ResizeMode.Fixed)
            table.setColumnWidth(index, width)
        alignment = RIGHT if index in numeric else LEFT
        table.horizontalHeaderItem(index).setTextAlignment(alignment)
        for row_index, values in enumerate(rows):
            item = QTableWidgetItem(str(values[index]))
            item.setTextAlignment(alignment)
            table.setItem(row_index, index, item)
    return table


def count_card(title, group, counts, *, empty=False):
    frame, layout = panel(spacing=6, padding=12)
    layout.addWidget(label(title, "section"))
    rows = [(name, f"{count:,}", f"{delta:+,}" if delta else "0")
            for name, count, delta in counts]
    if empty:
        rows = [("—", "—", "—")]
    table = _table((group, "Count", "Δ vs prior"), rows, (None, 58, 80), (1, 2))
    table.horizontalHeaderItem(2).setToolTip("Change vs previous save read")
    layout.addWidget(table)
    layout.addStretch()
    return frame


def tether_card(empty):
    return metric_card(
        "Tether count", label("—" if empty else str(TETHERS), "metric"),
        label("Awaiting save data" if empty else "+4 vs previous read", "muted"),
    )


def hotspots_card(empty=False, *, compact=False, waiting=False):
    frame, layout = panel(spacing=6, padding=12)
    layout.addLayout(heading("Hotspots", None if empty else "Top 5 by count"))
    rows = [] if empty else [
        (planet, area, f"{count:,}", classes) for planet, area, count, classes in HOTSPOTS
    ]
    widths = (82, 168, 58, None) if compact else (124, 242, 68, None)
    layout.addWidget(_table(("Planet", "Area (m)", "Count", "Top classes"), rows, widths, (2,)))
    if waiting:
        layout.addWidget(autosave_message(), 1)
    return frame


def trends_card(empty=False, *, waiting=False):
    frame, layout = panel(spacing=6, padding=12)
    header = heading("Trends")
    mark = QPushButton("Mark lag now")
    mark.setEnabled(not empty)
    header.addWidget(mark)
    layout.addLayout(header)
    if empty:
        if waiting:
            layout.addWidget(autosave_message(), 1)
        return frame

    legend = row(14)
    for caption, color in [(name, color) for name, color, _, _ in SERIES] + [("Lag mark", MUTED)]:
        entry = row(4)
        swatch = label("┊" if caption == "Lag mark" else "━")
        swatch.setStyleSheet(f"color: {color};")
        entry.addWidget(swatch)
        entry.addWidget(label(caption, "muted"))
        legend.addLayout(entry)
    legend.addStretch()
    layout.addLayout(legend)
    layout.addWidget(TrendChart(), 1)
    return frame


def autosave_message():
    widget = QWidget()
    layout = column(widget)
    layout.addStretch()
    for caption, role in (
        ("Waiting for the first autosave...", "section"),
        ("World counts and hotspots will appear after the save is read.", "muted"),
    ):
        message = label(caption, role)
        message.setAlignment(CENTER)
        message.setWordWrap(True)
        layout.addWidget(message)
    layout.addStretch()
    return widget


class WorldMockup(QWidget):
    """Render the approved sidebar shell around a standalone World layout."""

    def __init__(self, state="data"):
        super().__init__()
        if state not in ("data", "empty", "warning"):
            raise ValueError(f"Unknown World state: {state}")
        self.setObjectName("window")
        self.setWindowTitle("AstroLauncher · World")
        self.setStyleSheet(STYLESHEET)
        outer = row(0)
        self.setLayout(outer)
        outer.addWidget(self._sidebar())
        workspace = QWidget()
        layout = column(workspace, 10, (24, 16, 24, 16))
        outer.addWidget(workspace, 1)

        empty = state == "empty"
        header = row(8)
        title = QVBoxLayout()
        title.setSpacing(4)
        title.addWidget(label("World", "title"))
        title.addWidget(label(
            "No save read yet" if empty else "Last save read 14:18 (3 min ago) · 1.3 s parse",
            "muted",
        ))
        header.addLayout(title)
        header.addStretch()
        alerts = Status(role="muted")
        alerts.update_status("Alerts off", MUTED)
        header.addWidget(alerts)
        settings = QPushButton("Settings")
        settings.setAccessibleName("Alert settings")
        settings.setToolTip("Alert settings")
        header.addWidget(settings)
        header.addSpacing(8)
        header.addWidget(QPushButton("Refresh now"))
        layout.addLayout(header)
        if state == "warning":
            warning = label("Save could not be read · Showing the last successful read", "update")
            layout.addWidget(warning)
        self.build_body(layout, empty)

    @staticmethod
    def _sidebar():
        rail = QFrame()
        rail.setObjectName("rail")
        rail.setFixedWidth(208)
        layout = column(rail, 8, (16, 24, 16, 16))
        brand = QVBoxLayout()
        brand.setContentsMargins(8, 0, 0, 0)
        brand.setSpacing(4)
        brand.addWidget(label("AstroLauncher", "brand"))
        brand.addWidget(label("Demo Server", "strong"))
        layout.addLayout(brand)
        layout.addSpacing(8)
        layout.addWidget(rule())
        layout.addSpacing(8)

        nav = QButtonGroup(rail)
        for name in ("Overview", "Console", "Players", "World", "Settings"):
            button = QPushButton(name)
            button.setProperty("role", "nav")
            button.setCheckable(True)
            button.setChecked(name == "World")
            nav.addButton(button)
            layout.addWidget(button)
        layout.addStretch()
        layout.addWidget(rule())
        rcon = Status(role="muted")
        rcon.update_status("RCON ready", GREEN)
        layout.addWidget(rcon)
        return rail


class WorldA(WorldMockup):
    def build_body(self, layout, empty):
        counts = row(8)
        counts.addWidget(count_card("Loose-object candidates", "Category", CATEGORIES, empty=empty), 5)
        counts.addWidget(count_card("Nuggets by mineral", "Mineral", MINERALS, empty=empty), 5)
        tether = QVBoxLayout()
        tether.setSpacing(8)
        tether.addWidget(tether_card(empty))
        if not empty:
            caveat = label("Loose counts may include stored or attached items.", "muted")
            caveat.setWordWrap(True)
            tether.addWidget(caveat)
        tether.addStretch()
        counts.addLayout(tether, 3)
        layout.addLayout(counts)
        if empty:
            layout.addWidget(hotspots_card(empty=True, waiting=True), 1)
            layout.addWidget(trends_card(empty=True))
        else:
            layout.addWidget(hotspots_card())
            layout.addWidget(trends_card(), 1)
