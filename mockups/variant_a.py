"""Dashboard layout with a vertically resizable console."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QSplitter, QVBoxLayout, QWidget

from .shared import (
    MockupWindow, actions, column, console_panel, heading, label, metric_card,
    metric_values, panel, player_table, row, rule, server_name, server_status,
    status,
)


def _server_details(snapshot):
    frame, layout = panel()
    layout.addLayout(heading("Server details"))
    details = row(24)
    for caption, value in (
        ("Active save", snapshot.save_name),
        ("Owner", snapshot.owner_name),
        ("Build", snapshot.build),
    ):
        group = QVBoxLayout()
        group.setSpacing(4)
        group.addWidget(label(caption, "muted"))
        group.addWidget(label(value or "—", "strong"))
        details.addLayout(group, 1)
    layout.addLayout(details)
    layout.addWidget(rule())

    for caption, enabled, enabled_text in (
        ("Password", snapshot.has_password, "Yes"),
        ("Whitelist", snapshot.whitelist_enforced, "On"),
        ("Creative mode", snapshot.creative_mode, "On"),
    ):
        line = row()
        line.addWidget(label(caption, "muted"))
        line.addStretch()
        value = "—" if enabled is None else enabled_text if enabled else "Off"
        line.addWidget(label(value, "strong"))
        layout.addLayout(line)
    layout.addWidget(rule())
    layout.addWidget(status("RCON ready" if snapshot.rcon_ready else "RCON unavailable",
                            snapshot.rcon_ready, role="muted"))
    layout.addStretch()
    return frame


class DashboardWindow(MockupWindow):
    def __init__(self, snapshot, process):
        super().__init__("AstroLauncher · Dashboard")
        body = column(self, 16, (24, 16, 24, 16))

        header = row(16)
        identity = QVBoxLayout()
        identity.setSpacing(2)
        identity.addWidget(label("AstroLauncher", "brand"))
        identity.addWidget(label(server_name(snapshot), "title"))
        header.addLayout(identity)
        if snapshot.has_update:
            header.addWidget(label("Update available", "update"), 0, Qt.AlignmentFlag.AlignVCenter)
        header.addStretch()
        header.addLayout(actions(snapshot))
        body.addLayout(header)

        cards = row(8)
        cards.addWidget(metric_card(
            "Status", server_status(snapshot, role="metric"),
            "Launcher ready" if snapshot.reachable else "API unreachable",
        ), 1)
        for metric in metric_values(snapshot, process):
            cards.addWidget(metric_card(*metric), 1)
        body.addLayout(cards)

        splitter = QSplitter(Qt.Orientation.Vertical)
        splitter.setHandleWidth(10)
        splitter.setChildrenCollapsible(False)
        middle = QWidget()
        middle.setLayout(row(16))
        players, players_layout = panel()
        known = f"{snapshot.players_known} known" if snapshot.reachable else None
        players_layout.addLayout(heading("Players", known))
        players_layout.addWidget(player_table(snapshot, 38), 1)
        middle.layout().addWidget(players, 5)
        middle.layout().addWidget(_server_details(snapshot), 3)
        middle.setMinimumHeight(248)
        splitter.addWidget(middle)
        console, self.log = console_panel(snapshot)
        console.setMinimumHeight(152)
        splitter.addWidget(console)
        splitter.setSizes([254, 246])
        body.addWidget(splitter, 1)
