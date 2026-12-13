"""Print which widgets set the main window's minimum width (diagnostic for CI, no side effects)."""

import os
import sys
import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QFontDatabase, QFontInfo, QFontMetrics  # noqa: E402
from PySide6.QtWidgets import QApplication, QStackedWidget, QWidget  # noqa: E402

from astro_gui.main_window import MainWindow  # noqa: E402


def describe(widget):
    text = ""
    for attr in ("text", "title", "windowTitle"):
        getter = getattr(widget, attr, None)
        if callable(getter):
            try:
                text = str(getter())[:30]
            except TypeError:
                pass
            if text:
                break
    return f"{type(widget).__name__}({widget.objectName() or '-'}) '{text}'"


def walk(widget, depth, limit, out):
    width = widget.minimumSizeHint().width()
    out.append(f"{'  ' * depth}{width:5d} min={widget.minimumWidth()} {describe(widget)}")
    if width < limit or depth > 7:
        return
    for child in widget.findChildren(QWidget, options=Qt.FindDirectChildrenOnly):
        walk(child, depth + 1, limit if depth < 3 else 120, out)


def main():
    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    font = app.font()
    print("platform", sys.platform, "font", font.family(), font.pointSizeF(), flush=True)
    info = QFontInfo(font)
    print("resolved font", info.family(), info.pointSizeF(), "px", info.pixelSize(), flush=True)
    print("sample text width", QFontMetrics(font).horizontalAdvance("Dedicated Server  Running"),
          "families", len(QFontDatabase.families()), QFontDatabase.families()[:8], flush=True)
    with tempfile.TemporaryDirectory() as folder:
        window = MainWindow(folder)
        window.resize(1180, 720)
        window.show()
        for _ in range(20):
            app.processEvents()
        print("window minimumSizeHint", window.minimumSizeHint(), "size", window.size(), flush=True)
        for stack in window.findChildren(QStackedWidget):
            for index in range(stack.count()):
                page = stack.widget(index)
                print(f"page {index} {describe(page)} min-hint-width {page.minimumSizeHint().width()}", flush=True)
        lines = []
        walk(window, 0, 400, lines)
        print("\n".join(lines[:140]), flush=True)
        window.close()
        for _ in range(50):
            app.processEvents()


if __name__ == "__main__":
    main()
    sys.stdout.flush()
    os._exit(0)  # a still-running history worker thread must not keep this diagnostic alive
