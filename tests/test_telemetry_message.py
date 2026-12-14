"""The Server FPS card explains why there is no telemetry instead of one vague message."""

import os
import shutil
import tempfile
import unittest
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtWidgets import QApplication  # noqa: E402

from astro_gui.api_client import ServerSnapshot  # noqa: E402
from astro_gui.main_window import MainWindow  # noqa: E402


class TelemetryMessageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def make_window(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        Path(folder, "AstroServer.exe").write_bytes(b"")
        window = MainWindow(folder)
        self.addCleanup(self.close_window, window)
        return window

    @staticmethod
    def close_window(window):
        window.proc = None  # never a real process in these tests
        window.close()

    def detail(self, window):
        window._refresh_metrics()
        return window.metrics["Server FPS"][1].text()

    def test_not_running(self):
        self.assertEqual(self.detail(self.make_window()), "Server not running")

    def test_launcher_still_starting(self):
        window = self.make_window()
        window.proc = object()
        window.status = "starting"
        self.assertEqual(self.detail(window), "Launcher still starting…")

    def test_web_server_disabled(self):
        window = self.make_window()
        window.proc = object()
        window._web_disabled = True
        self.assertIn("disabled", self.detail(window))

    def test_stopping(self):
        window = self.make_window()
        window.proc = object()
        window.status = "stopping"
        self.assertEqual(self.detail(window), "Server stopping")

    def test_running_but_api_not_answering_keeps_the_real_failure_message(self):
        window = self.make_window()
        window.proc = object()
        window.status = "ready"
        self.assertEqual(self.detail(window), "No server telemetry")

    def test_limit_is_shown_once_the_api_answers(self):
        window = self.make_window()
        window.proc = object()
        window.status = "ready"
        window.snapshot = ServerSnapshot(True, max_framerate=30.0)
        self.assertEqual(self.detail(window), "30 FPS limit")


if __name__ == "__main__":
    unittest.main()
