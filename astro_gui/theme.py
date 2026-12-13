"""Shared styling for the approved sidebar layout."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QPainter, QPalette
from PySide6.QtWidgets import (
    QAbstractItemView, QFrame, QHBoxLayout, QHeaderView, QLabel, QSizePolicy,
    QPushButton, QStyle, QStyleOptionButton, QStylePainter, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)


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
QPushButton:disabled, QPushButton[role="primary"]:disabled {
    background: #161b22; color: #777f8b; border-color: #2b3139;
}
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
QScrollBar:horizontal { background: #0d1117; height: 10px; margin: 0 2px; }
QScrollBar::handle:horizontal { background: #3a444f; border-radius: 3px; min-width: 24px; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; }
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal { background: transparent; }
QCheckBox { color: #d0d7de; spacing: 6px; }
QCheckBox:disabled { color: #777f8b; }
QCheckBox::indicator {
    width: 14px; height: 14px; background: #0d1117; border: 1px solid #3a444f;
    border-radius: 3px;
}
QCheckBox::indicator:hover { border-color: #ff8a3d; }
QCheckBox::indicator:checked { background: #ff8a3d; border-color: #ff8a3d; }
QCheckBox::indicator:disabled { background: #161b22; border-color: #2b3139; }
QSplitter::handle:vertical {
    image: none; background: #30363d; border-radius: 2px; margin: 3px 0;
}
"""

GREEN = "#5fd27a"
MUTED = "#8b949e"


class ActionButton(QPushButton):
    def paintEvent(self, event):
        if self.isEnabled():
            super().paintEvent(event)
            return

        # Draw disabled text in one pass to bypass the style's etched label.
        option = QStyleOptionButton()
        self.initStyleOption(option)
        text = option.text
        option.text = ""
        painter = QStylePainter(self)
        painter.drawControl(QStyle.ControlElement.CE_PushButton, option)
        contents = self.style().subElementRect(QStyle.SubElement.SE_PushButtonContents,
                                               option, self)
        painter.setPen(option.palette.color(QPalette.ColorGroup.Disabled,
                                            QPalette.ColorRole.ButtonText))
        painter.drawText(contents, Qt.AlignmentFlag.AlignCenter, text)


class ElidedLabel(QLabel):
    """A one-line label that shortens long text with an ellipsis instead of widening its window."""

    MINIMUM_WIDTH = 24

    def __init__(self, text=""):
        super().__init__()
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.setText(text)

    def setText(self, text):
        super().setText(text)
        self.setToolTip(text)
        self.update()

    def minimumSizeHint(self):
        hint = super().minimumSizeHint()
        hint.setWidth(min(hint.width(), self.MINIMUM_WIDTH))
        return hint

    def paintEvent(self, event):
        rect = self.contentsRect()
        text = self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight, rect.width())
        painter = QPainter(self)
        painter.setPen(self.palette().color(QPalette.ColorRole.WindowText))
        painter.drawText(rect, int(self.alignment()), text)


def label(text, role=None, elide=False):
    widget = ElidedLabel(text) if elide else QLabel(text)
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


class Status(QWidget):
    def __init__(self, role="strong"):
        super().__init__()
        self.setLayout(row(8))
        self.dot = QLabel()
        self.dot.setFixedSize(8, 8)
        self.caption = label("", role)
        self.layout().addWidget(self.dot)
        self.layout().addWidget(self.caption)
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)

    def update_status(self, text, color):
        self.caption.setText(text)
        self.dot.setStyleSheet(f"background: {color}; border-radius: 4px;")


def heading(title, detail=None):
    layout = row()
    layout.addWidget(label(title, "section"))
    layout.addStretch()
    if detail:
        layout.addWidget(label(detail, "muted"))
    return layout


def metric_card(name, value, detail):
    frame, layout = panel(4)
    layout.addWidget(label(name, "metricLabel"))
    layout.addWidget(value)
    layout.addWidget(detail)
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
        if role == "muted":
            widget.detail = message
        layout.addWidget(message)
    layout.addStretch()
    return widget


def player_table(row_height):
    table = QTableWidget(0, 3)
    # Take the room the page leaves; scroll rather than force the window taller.
    table.setMinimumHeight(88)
    table.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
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
    return table


def populate_players(table, players):
    table.setRowCount(0)
    table.setRowCount(len(players))
    for index, player in enumerate(players):
        name = QTableWidgetItem(player.name)
        font = QFont(name.font())
        font.setWeight(QFont.Weight.DemiBold)
        name.setFont(font)
        table.setItem(index, 0, name)
        table.setItem(index, 1, QTableWidgetItem(player.category))
        cell = Status(role=None)
        cell.update_status("In game" if player.in_game else "Offline",
                           GREEN if player.in_game else MUTED)
        cell.layout().setContentsMargins(9, 0, 0, 0)
        table.setCellWidget(index, 2, cell)
