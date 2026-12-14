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

    def test_setup_card_and_launch_options_show_until_the_folder_is_set(self):
        folder = self.make_folder()
        window = self.make_window("")
        self.assertFalse(window.setup_banner.isHidden())
        self.assertFalse(window.launch_options.isHidden())  # the path box is not tucked away
        Path(folder, "AstroServer.exe").write_bytes(b"")
        window.path_edit.setText(folder)
        self.assertTrue(window.setup_banner.isHidden())

    def test_setup_card_is_not_shown_for_a_valid_folder(self):
        folder = self.make_folder()
        Path(folder, "AstroServer.exe").write_bytes(b"")
        window = self.make_window(folder)
        self.assertTrue(window.setup_banner.isHidden())
        self.assertTrue(window.launch_options.isHidden())

    def test_start_without_a_folder_asks_for_one(self):
        window = self.make_window("")
        with mock.patch.object(window, "_ask_for_server_folder") as ask:
            window.start()
        ask.assert_called_once()
        self.assertIsNone(window.proc)

    def test_the_prompt_offers_the_folder_chooser(self):
        window = self.make_window("")
        with mock.patch("astro_gui.main_window.QGuiApplication.platformName", return_value="windows"), \
                mock.patch("astro_gui.main_window.QMessageBox") as box_class, \
                mock.patch.object(window, "browse") as browse:
            box = box_class.return_value
            choose, cancel = object(), object()
            box.addButton.side_effect = [choose, cancel, choose, cancel]
            box.clickedButton.return_value = choose
            window._ask_for_server_folder()
            browse.assert_called_once()
            box.clickedButton.return_value = cancel
            window._ask_for_server_folder()
            browse.assert_called_once()  # cancelling does not open the chooser


if __name__ == "__main__":
    unittest.main()
