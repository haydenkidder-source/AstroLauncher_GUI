"""Run `python mockups/render_all.py` to render all mockup PNGs."""

import os
import sys
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["QT_SCALE_FACTOR"] = "1"
os.environ.pop("QT_SCREEN_SCALE_FACTORS", None)
sys.dont_write_bytecode = True

OUTPUT = Path(__file__).resolve().parent
sys.path.insert(0, str(OUTPUT.parent))

from PySide6.QtCore import QSize
from PySide6.QtWidgets import QApplication

from mockups.sample_data import RUNNING, RUNNING_PROCESS, STOPPED, STOPPED_PROCESS
from mockups.variant_a import DashboardWindow
from mockups.variant_b import SidebarWindow
from mockups.variant_c import CompactWindow


SIZE = QSize(1180, 720)


def main():
    app = QApplication([])
    app.setStyle("Fusion")
    renders = (
        ("variant_a_running", DashboardWindow, RUNNING, RUNNING_PROCESS),
        ("variant_a_stopped", DashboardWindow, STOPPED, STOPPED_PROCESS),
        ("variant_b_overview", SidebarWindow, RUNNING, RUNNING_PROCESS, "Overview"),
        ("variant_b_console", SidebarWindow, RUNNING, RUNNING_PROCESS, "Console"),
        ("variant_b_stopped", SidebarWindow, STOPPED, STOPPED_PROCESS, "Overview"),
        ("variant_c_running", CompactWindow, RUNNING, RUNNING_PROCESS),
        ("variant_c_stopped", CompactWindow, STOPPED, STOPPED_PROCESS),
    )
    for name, window_type, snapshot, process, *args in renders:
        window = window_type(snapshot, process, *args)
        window.resize(SIZE)
        window.show()
        app.processEvents()
        focused = app.focusWidget()
        if focused:
            focused.clearFocus()
        scroll = window.log.verticalScrollBar()
        scroll.setValue(scroll.maximum())
        app.processEvents()
        png = window.grab()
        if png.size() != SIZE or png.devicePixelRatio() != 1:
            raise RuntimeError(f"Unexpected screenshot size or scale for {name}")
        destination = OUTPUT / f"{name}.png"
        if not png.save(str(destination)):
            raise RuntimeError(f"Could not write {destination}")
        print(destination.name)
        window.close()


if __name__ == "__main__":
    main()
