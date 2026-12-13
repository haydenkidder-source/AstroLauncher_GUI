"""Shared Qt styling and widgets for the three layouts."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QTextCursor
from PySide6.QtWidgets import (
    QAbstractItemView, QFrame, QHBoxLayout, QHeaderView, QLabel, QPushButton,
    QPlainTextEdit, QSizePolicy, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from .sample_data import RUNNING_LOG, STOPPED_LOG, ansi_to_html


STYLESHEET = """
QWidget { color: #d0d7de; font-family: Inter, 'Segoe UI', sans-serif; font-size: 13px; }
QWidget#window { background: #0d1117; }
QFrame#panel { background: #161b22; border: 1px solid #30363d; border-radius: 6px; }
QFrame#rail { background: #161b22; border-right: 1px solid #30363d; }
QFrame#toolbar { background: #161b22; border-bottom: 1px solid #30363d; }
QFrame#rule { background: #30363d; }
QLabel[role="title"] { color: #f0f3f6; font-size: 25px; font-weight: 700; }
QLabel[role="section"] { color: #f0f3f6; font-size: 16px; font-weight: 650; }
QLabel[role="muted"] { color: #8b949e; font-size: 12px; }
QLabel[role="brand"] { color: #ff8a3d; font-size: 13px; font-weight: 700; }
QLabel[role="metric"] { color: #f0f3f6; font-size: 23px; font-weight: 650; }
QLabel[role="metricLabel"] { color: #8b949e; font-size: 12px; font-weight: 600; }
QLabel[role="strong"] { color: #f0f3f6; font-weight: 600; }
QLabel[role="update"] {
    background: #2d211b; color: #ffad78; border: 1px solid #6a4129;
    padding: 4px 8px; border-radius: 6px; font-size: 11px; font-weight: 650;
}
QPushButton {
    background: #212830; border: 1px solid #3a444f; border-radius: 6px;
    padding: 7px 12px; font-weight: 600;
}
QPushButton:hover { background: #2a343e; }
QPushButton:checked { background: #2d211b; color: #ffad78; border-color: #6a4129; }
QPushButton[role="primary"] { background: #ff8a3d; color: #22130a; border-color: #ff8a3d; }
QPushButton[role="primary"]:hover { background: #ffa366; }
QPushButton:disabled { background: #161b22; color: #777f8b; border-color: #2b3139; }
QPushButton[role="nav"] {
    text-align: left; padding: 10px 12px; background: transparent;
    border: 1px solid transparent; color: #b5bec8;
}
QPushButton[role="nav"]:hover { background: #212830; }
QPushButton[role="nav"]:checked {
    background: #2d211b; border: 1px solid #563923; border-left: 3px solid #ff8a3d;
    padding-left: 10px; color: #ffc19a;
}
QPlainTextEdit#log {
    background: #0d1117; border: 1px solid #30363d; border-radius: 6px;
    padding: 7px 11px; font-family: 'DejaVu Sans Mono', Consolas, monospace;
    font-size: 13px;
}
QTableWidget {
    background: #161b22; alternate-background-color: #141920;
    gridline-color: #252c34; border: 0;
}
QTableWidget::item { padding: 0 9px; }
QHeaderView { background: #11161d; border-radius: 6px; }
QHeaderView::section {
    background: #11161d; color: #8b949e; border: 0; padding: 6px 9px;
    font-size: 12px; font-weight: 600;
}
QScrollBar:vertical { background: #0d1117; width: 10px; margin: 2px 0; }
QScrollBar::handle:vertical { background: #3a444f; border-radius: 3px; min-height: 24px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
QSplitter::handle:vertical {
    image: none; background: #30363d; border-radius: 2px; margin: 3px 0;
}
"""

GREEN = "#5fd27a"
MUTED = "#8b949e"


def label(text, role=None):
    widget = QLabel(text)
    if role:
        widget.setProperty("role", role)
    return widget


def row(spacing=8, margins=(0, 0, 0, 0)):
    layout = QHBoxLayout()
    layout.setContentsMargins(*margins)
    layout.setSpacing(spacing)
    return layout


def column(widget, spacing=8, margins=(0, 0, 0, 0)):
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(*margins)
    layout.setSpacing(spacing)
    return layout


def panel(spacing=8, padding=16):
    frame = QFrame()
    frame.setObjectName("panel")
    return frame, column(frame, spacing, (padding,) * 4)


def rule():
    line = QFrame()
    line.setObjectName("rule")
    line.setFixedHeight(1)
    return line


def status(text, active, *, role="strong"):
    widget = QWidget()
    layout = row(8)
    widget.setLayout(layout)
    dot = QLabel()
    dot.setFixedSize(8, 8)
    color = GREEN if active else MUTED
    dot.setStyleSheet(f"background: {color}; border-radius: 4px;")
    layout.addWidget(dot)
    layout.addWidget(label(text, role))
    widget.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
    return widget


def server_status(snapshot, *, role="strong"):
    return status("Running" if snapshot.reachable else "Stopped", snapshot.reachable, role=role)


def server_name(snapshot):
    # Retain the configured name in the window even while the API is offline.
    return snapshot.server_name or "Demo Server"


def actions(snapshot):
    layout = row()
    for caption in ("Start", "Stop", "Restart"):
        button = QPushButton(caption)
        button.setEnabled(snapshot.reachable == (caption != "Start"))
        if (caption == "Start" and not snapshot.reachable) or (
            caption == "Restart" and snapshot.reachable
        ):
            button.setProperty("role", "primary")
        layout.addWidget(button)
    return layout


def heading(title, detail=None):
    layout = row()
    layout.addWidget(label(title, "section"))
    layout.addStretch()
    if detail:
        layout.addWidget(label(detail, "muted"))
    return layout


def metric_values(snapshot, process):
    if not snapshot.reachable:
        return (
            ("Players", "—", "Capacity unavailable"),
            ("Server FPS", "—", "No server telemetry"),
            ("Uptime", "—", "Server stopped"),
            ("CPU / RAM", "—", "No server process"),
        )

    hours, remainder = divmod(snapshot.seconds_in_game, 3600)
    minutes, _ = divmod(remainder, 60)
    return (
        ("Players", f"{snapshot.players_in_game} / {snapshot.max_players}",
         f"{snapshot.players_known} known players"),
        ("Server FPS", f"{snapshot.avg_fps:g}", f"{snapshot.max_framerate:g} FPS limit"),
        ("Uptime", f"{hours}h {minutes:02d}m", "Server session"),
        ("CPU / RAM", f"{process.cpu_percent:.1f}% · {process.rss_mb / 1024:.2f} GiB",
         "Server process"),
    )


def metric_card(name, value, detail):
    frame, layout = panel(4)
    layout.addWidget(label(name, "metricLabel"))
    layout.addWidget(label(value, "metric") if isinstance(value, str) else value)
    layout.addWidget(label(detail, "muted"))
    return frame


def empty_players():
    widget = QWidget()
    layout = column(widget, 4)
    layout.addStretch()
    for text, role in (
        ("No player data", "strong"),
        ("Player data will appear when the server is running.", "muted"),
    ):
        message = label(text, role)
        message.setAlignment(Qt.AlignmentFlag.AlignCenter)
        message.setWordWrap(True)
        layout.addWidget(message)
    layout.addStretch()
    return widget


def player_table(snapshot, row_height):
    if not snapshot.players:
        return empty_players()

    table = QTableWidget(len(snapshot.players), 3)
    table.setHorizontalHeaderLabels(("Player", "Category", "Presence"))
    table.verticalHeader().hide()
    table.verticalHeader().setDefaultSectionSize(row_height)
    table.horizontalHeader().setFixedHeight(32)
    table.setAlternatingRowColors(True)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
    table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    header = table.horizontalHeader()
    for index in range(3):
        header.setSectionResizeMode(index, QHeaderView.ResizeMode.Stretch)
        table.horizontalHeaderItem(index).setTextAlignment(Qt.AlignmentFlag.AlignLeft)
    for index, player in enumerate(snapshot.players):
        name = QTableWidgetItem(player.name)
        font = QFont(name.font())
        font.setWeight(QFont.Weight.DemiBold)
        name.setFont(font)
        table.setItem(index, 0, name)
        table.setItem(index, 1, QTableWidgetItem(player.category))
        cell = status("In game" if player.in_game else "Offline", player.in_game, role=None)
        cell.layout().setContentsMargins(9, 0, 0, 0)
        table.setCellWidget(index, 2, cell)
    return table


def console_panel(snapshot, title="Console", control=None):
    lines = RUNNING_LOG if snapshot.reachable else STOPPED_LOG
    frame, layout = panel(padding=12)
    header = heading(title, f"{len(lines)} lines  ·  " + (
        "Live output" if snapshot.reachable else "Last session"
    ))
    if control is not None:
        header.addWidget(control)
    layout.addLayout(header)
    log = QPlainTextEdit()
    log.setObjectName("log")
    log.setReadOnly(True)
    log.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
    log.document().setDocumentMargin(4)
    cursor = log.textCursor()
    cursor.insertHtml(ansi_to_html(lines[0]))
    for line in lines[1:]:
        cursor.insertBlock()
        cursor.insertHtml(ansi_to_html(line))
    log.moveCursor(QTextCursor.MoveOperation.End)
    layout.addWidget(log, 1)
    return frame, log


class MockupWindow(QWidget):
    def __init__(self, title):
        super().__init__()
        self.setObjectName("window")
        self.setWindowTitle(title)
        self.setStyleSheet(STYLESHEET)
