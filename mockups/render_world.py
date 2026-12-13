"""Render the World mockups with python mockups/render_world.py."""

import argparse
import os
from pathlib import Path
import sys

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["QT_SCALE_FACTOR"] = "1"
os.environ.pop("QT_SCREEN_SCALE_FACTORS", None)
sys.dont_write_bytecode = True

MOCKUPS = Path(__file__).resolve().parent
sys.path.insert(0, str(MOCKUPS.parent))

from PySide6.QtCore import QSize
from PySide6.QtWidgets import QApplication

from mockups.world_a import WorldA
from mockups.world_b import WorldB


SIZE = QSize(1180, 720)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--warning", action="store_true", help="also render the read-error states")
    args = parser.parse_args()

    app = QApplication([])
    app.setStyle("Fusion")
    output = MOCKUPS / "out"
    output.mkdir(exist_ok=True)

    states = ("data", "empty", "warning") if args.warning else ("data", "empty")
    for name, window_type in (("world_a", WorldA), ("world_b", WorldB)):
        for state in states:
            window = window_type(state)
            window.resize(SIZE)
            window.show()
            app.processEvents()
            focused = app.focusWidget()
            if focused:
                focused.clearFocus()
            app.processEvents()
            png = window.grab()
            filename = output / f"{name}_{state}.png"
            if png.size() != SIZE or png.devicePixelRatio() != 1:
                raise RuntimeError(f"Unexpected screenshot size or scale for {filename.name}")
            if not png.save(str(filename)):
                raise RuntimeError(f"Could not write {filename}")
            print(filename.name)
            window.close()


if __name__ == "__main__":
    main()
