"""Print which widgets set the main window's minimum width (diagnostic for CI, no side effects)."""

import os
import sys
import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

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
    if width >= limit:
        out.append(f"{'  ' * depth}{width:5d} min={widget.minimumWidth()} {describe(widget)}")
        for child in widget.findChildren(QWidget, options=__import__("PySide6.QtCore", fromlist=["Qt"]).Qt.FindDirectChildrenOnly):
            walk(child, depth + 1, limit, out)


def main():
    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    font = app.font()
    print("platform", sys.platform, "font", font.family(), font.pointSizeF(), flush=True)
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
        walk(window, 0, 700, lines)
        print("\n".join(lines[:80]), flush=True)
        window.close()
        for _ in range(50):
            app.processEvents()


if __name__ == "__main__":
    main()
