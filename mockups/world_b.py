"""World mockup B: trends and hotspots beside a column of count cards."""

from PySide6.QtWidgets import QWidget

from astro_gui.theme import column, label, row
from mockups.world_a import (
    CATEGORIES, MINERALS, WorldMockup, count_card, hotspots_card,
    tether_card, trends_card,
)


class WorldB(WorldMockup):
    def build_body(self, layout, empty):
        body = row(12)
        summary = QWidget()
        summary.setFixedWidth(330)
        counts = column(summary, 10)
        counts.addWidget(count_card("Loose-object candidates", "Category", CATEGORIES, empty=empty))
        counts.addWidget(count_card("Nuggets by mineral", "Mineral", MINERALS, empty=empty))
        counts.addWidget(tether_card(empty))
        if not empty:
            caveat = label("Loose counts may include stored or attached items.", "muted")
            caveat.setWordWrap(True)
            counts.addWidget(caveat)
        counts.addStretch()
        body.addWidget(summary)

        detail = QWidget()
        evidence = column(detail, 10)
        evidence.addWidget(trends_card(empty, waiting=empty), 1)
        evidence.addWidget(hotspots_card(empty, compact=True))
        body.addWidget(detail, 1)
        layout.addLayout(body, 1)
