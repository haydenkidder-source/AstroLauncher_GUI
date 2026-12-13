"""Sidebar layout with overview and dedicated console pages."""

from PySide6.QtWidgets import (
    QButtonGroup, QFrame, QPushButton, QStackedWidget, QVBoxLayout, QWidget,
)

from .shared import (
    MockupWindow, actions, column, console_panel, heading, label, metric_card,
    metric_values, panel, player_table, row, rule, server_name, server_status,
    status,
)


PAGES = ("Overview", "Console", "Players", "Saves", "Settings")


def _overview(snapshot, process):
    frame = QWidget()
    layout = column(frame, 16)
    layout.addWidget(label("Overview", "title"))

    banner, banner_layout = panel(spacing=8)
    top = row(12)
    top.addWidget(label(server_name(snapshot), "section"))
    top.addWidget(server_status(snapshot))
    if snapshot.has_update:
        top.addWidget(label("Update available", "update"))
    top.addStretch()
    top.addLayout(actions(snapshot))
    banner_layout.addLayout(top)
    description = (
        f"Save {snapshot.save_name}  ·  Owner {snapshot.owner_name}  ·  Build {snapshot.build}"
        if snapshot.reachable else "Launcher API unreachable"
    )
    banner_layout.addWidget(label(description, "muted"))
    layout.addWidget(banner)

    metrics = row(8)
    for metric in metric_values(snapshot, process):
        metrics.addWidget(metric_card(*metric), 1)
    layout.addLayout(metrics)

    players, player_layout = panel()
    known = f"{snapshot.players_known} known" if snapshot.reachable else None
    player_layout.addLayout(heading("Players", known))
    listing = player_table(snapshot, 56)
    listing.setFixedHeight(32 + 56 * len(snapshot.players) if snapshot.players else 180)
    player_layout.addWidget(listing)
    layout.addWidget(players)
    layout.addStretch()
    return frame


class SidebarWindow(MockupWindow):
    def __init__(self, snapshot, process, initial_page="Overview"):
        super().__init__("AstroLauncher · Sidebar")
        outer = row(0)
        self.setLayout(outer)

        rail = QFrame()
        rail.setObjectName("rail")
        rail.setFixedWidth(208)
        rail_layout = column(rail, 8, (16, 24, 16, 16))
        brand = QVBoxLayout()
        brand.setContentsMargins(8, 0, 0, 0)
        brand.setSpacing(4)
        brand.addWidget(label("AstroLauncher", "brand"))
        brand.addWidget(label(server_name(snapshot), "strong"))
        rail_layout.addLayout(brand)
        rail_layout.addSpacing(8)
        rail_layout.addWidget(rule())
        rail_layout.addSpacing(8)

        self.pages = QStackedWidget()
        self.nav = QButtonGroup(self)
        for index, name in enumerate(PAGES):
            button = QPushButton(name)
            button.setProperty("role", "nav")
            button.setCheckable(True)
            self.nav.addButton(button, index)
            rail_layout.addWidget(button)
        self.nav.idClicked.connect(self.pages.setCurrentIndex)
        rail_layout.addStretch()
        rail_layout.addWidget(rule())
        rail_layout.addWidget(status("RCON ready" if snapshot.rcon_ready else "RCON unavailable",
                                     snapshot.rcon_ready, role="muted"))

        self.pages.addWidget(_overview(snapshot, process))
        console_page = QWidget()
        console_layout = column(console_page, 16)
        top = row()
        top.addWidget(label("Console", "title"))
        top.addStretch()
        top.addWidget(server_status(snapshot))
        top.addSpacing(8)
        top.addLayout(actions(snapshot))
        console_layout.addLayout(top)
        console, self.log = console_panel(snapshot, "Launcher output")
        console_layout.addWidget(console, 1)
        self.pages.addWidget(console_page)

        for name in PAGES[2:]:
            stub = QWidget()
            layout = column(stub)
            layout.addWidget(label(name, "title"))
            layout.addStretch()
            self.pages.addWidget(stub)

        index = PAGES.index(initial_page)
        self.nav.button(index).setChecked(True)
        self.pages.setCurrentIndex(index)
        workspace = QWidget()
        column(workspace, margins=(24, 16, 24, 16)).addWidget(self.pages)
        outer.addWidget(rail)
        outer.addWidget(workspace, 1)
