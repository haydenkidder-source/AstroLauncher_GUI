"""Start must refuse a missing or wrong server folder instead of letting the launcher download a server."""

import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtWidgets import QApplication  # noqa: E402

from astro_gui.main_window import MainWindow  # noqa: E402


class StartGuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def make_folder(self):
        folder = tempfile.mkdtemp()
        # registered first, so it runs after the window (and its history writes) is closed
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        return folder

    def make_window(self, path):
        window = MainWindow(path)
        self.addCleanup(self.close_window, window)
        return window

    def close_window(self, window):
        window.close()
        for _ in range(100):
            self.app.processEvents()
            if window.proc is None and not window.world_page.writes_pending():
                break

    def test_empty_path_is_refused(self):
        # a blank path would otherwise put the history database in the repository folder
        patcher = mock.patch.object(MainWindow, "_watch_saves")
        patcher.start()
        self.addCleanup(patcher.stop)
        window = self.make_window("")
        window.start()
        self.assertIsNone(window.proc)
        self.assertIn("server path", window.console.toPlainText().lower())

    def test_folder_without_server_exe_is_refused(self):
        folder = self.make_folder()
        window = self.make_window(folder)
        window.start()
        self.assertIsNone(window.proc)
        self.assertFalse(window._server_path_valid())

    def test_folder_with_server_exe_is_valid(self):
        folder = self.make_folder()
        Path(folder, "AstroServer.exe").write_bytes(b"")
        window = self.make_window(folder)
        self.assertTrue(window._server_path_valid())


if __name__ == "__main__":
    unittest.main()
