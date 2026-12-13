"""Compact status strip above a console and collapsible player drawer."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QPushButton, QVBoxLayout, QWidget

from .shared import (
    MockupWindow, actions, column, console_panel, empty_players, heading, label,
    metric_values, panel, row, rule, server_name, server_status, status,
)


def _strip(snapshot, process):
    frame = QFrame()
    frame.setObjectName("toolbar")
    layout = row(16, (16, 8, 16, 8))
    frame.setLayout(layout)

    identity = QVBoxLayout()
    identity.setSpacing(3)
    identity.addWidget(label(server_name(snapshot), "section"))
    identity.addWidget(server_status(snapshot, role="muted"))
    layout.addLayout(identity)
    separator = QFrame()
    separator.setObjectName("rule")
    separator.setFixedSize(1, 28)
    layout.addWidget(separator)
    layout.addSpacing(8)

    widths = (64, 72, 72, 120)
    for (caption, value, _), width in zip(metric_values(snapshot, process), widths):
        group = QVBoxLayout()
        group.setSpacing(3)
        metric_label = label(caption, "muted")
        metric_label.setMinimumWidth(width)
        group.addWidget(metric_label)
        group.addWidget(label(value, "strong"))
        layout.addLayout(group)

    layout.addStretch()
    if snapshot.has_update:
        layout.addWidget(label("Update available", "update"), 0, Qt.AlignmentFlag.AlignVCenter)
    layout.addLayout(actions(snapshot))
    return frame


def _drawer(snapshot):
    drawer, layout = panel(12)
    drawer.setFixedWidth(272)
    known = f"{snapshot.players_known} known" if snapshot.reachable else None
    layout.addLayout(heading("Players", known))
    layout.addWidget(rule())

    if not snapshot.players:
        layout.addWidget(empty_players(), 1)
        return drawer

    for player in snapshot.players:
        entry = row(8)
        identity = QVBoxLayout()
        identity.setSpacing(4)
        identity.addWidget(label(player.name, "strong"))
        identity.addWidget(label(player.category, "muted"))
        entry.addLayout(identity, 1)
        entry.addWidget(status("In game" if player.in_game else "Offline",
                               player.in_game, role="muted"))
        layout.addLayout(entry)
        layout.addWidget(rule())
    layout.addStretch()
    return drawer


class CompactWindow(MockupWindow):
    def __init__(self, snapshot, process):
        super().__init__("AstroLauncher · Compact strip")
        body = column(self, 0)
        body.addWidget(_strip(snapshot, process))
        workspace = QWidget()
        workspace.setLayout(row(8, (16, 16, 16, 16)))
        body.addWidget(workspace, 1)

        drawer = _drawer(snapshot)
        toggle = QPushButton("Hide players" if snapshot.reachable else "Show players")
        toggle.setCheckable(True)
        toggle.setChecked(snapshot.reachable)
        toggle.setFixedWidth(106)
        drawer.setVisible(toggle.isChecked())
        toggle.toggled.connect(drawer.setVisible)
        toggle.toggled.connect(lambda shown: toggle.setText(
            "Hide players" if shown else "Show players"
        ))

        console, self.log = console_panel(snapshot, control=toggle)
        workspace.layout().addWidget(console, 1)
        workspace.layout().addWidget(drawer)
