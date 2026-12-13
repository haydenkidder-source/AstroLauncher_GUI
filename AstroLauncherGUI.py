"""Entry point for the AstroLauncher desktop GUI."""

import argparse
import sys

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from astro_gui.launcher import ansi_to_html
from astro_gui.main_window import MainWindow


def main():
    p = argparse.ArgumentParser()
    p.add_argument("-p", "--path", default="", help="Server folder path")
    p.add_argument("-i", "--ini", default="Launcher.ini")
    p.add_argument("--launcher-script", help=argparse.SUPPRESS)  # for testing
    p.add_argument("--autostart", action="store_true")
    args = p.parse_args()

    app = QApplication(sys.argv[:1])
    app.setStyle("Fusion")
    win = MainWindow(args.path, args.ini, args.launcher_script)
    win.show()
    if args.autostart:
        QTimer.singleShot(200, win.start)
    sys.exit(app.exec())


if __name__ == "__main__":
    if sys.platform == "win32" and sys.argv[1:2] == ["--windows-launcher-child"]:
        from astro_gui.windows_launcher import run

        sys.exit(run(sys.argv[2:]))
    main()
