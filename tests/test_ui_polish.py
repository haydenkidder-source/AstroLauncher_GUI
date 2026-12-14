"""Regression tests for the Overview layout and poll-failure polish."""

import os
import shutil
import tempfile
import unittest
from unittest import mock

os.environ["QT_QPA_PLATFORM"] = "offscreen"

try:
    from PySide6.QtCore import QProcess
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QCheckBox
except ImportError:
    raise unittest.SkipTest("PySide6 is not importable")

from astro_gui import main_window
from astro_gui.api_client import PlayerInfo, ServerSnapshot
from astro_gui.main_window import MainWindow
from astro_gui.theme import STYLESHEET, ElidedLabel


class FakeProcess:
    """Stands in for a running launcher so the window shows its live state."""

    def state(self):
        return QProcess.ProcessState.Running

    def processId(self):
        return 0

    def kill(self):
        pass

    def readAllStandardOutput(self):
        return b""

    def deleteLater(self):
        pass


def snapshot(count=3, name="Demo Server", save="MY BASE", owner="Nova"):
    players = [PlayerInfo(str(i + 1), f"Player{i + 1}", "Whitelisted", i % 2 == 0)
               for i in range(count)]
    return ServerSnapshot(
        True, launcher_status="ready", rcon_ready=True, server_name=name, owner_name=owner,
        save_name=save, build="1.2.x", max_players=8, players_in_game=3, players_known=count,
        avg_fps=58, max_framerate=60, seconds_in_game=3600, players=players,
    )


FAILED = ServerSnapshot(False, "Request timed out")


class UiTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def make_window(self):
        temporary = tempfile.mkdtemp()
        # ignore_errors: the history writer may still be closing its database
        self.addCleanup(shutil.rmtree, temporary, ignore_errors=True)
        server = os.path.join(temporary, "server")  # a set-up folder: no first-run card
        os.makedirs(server)
        open(os.path.join(server, "AstroServer.exe"), "wb").close()
        window = MainWindow(server)
        self.addCleanup(self.close_window, window)
        window.show()
        return window

    @staticmethod
    def close_window(window):
        window.proc = None
        window.close()

    def settle(self, window, size=None):
        if size:
            window.resize(*size)
        QTest.qWait(80)

    def go_live(self, window, live):
        window.proc = FakeProcess()
        window._log_status = "ready"
        window._receive_snapshot(window._session, live)


class TestPlayerTableSizing(UiTestCase):
    def test_window_shrinks_back_after_growing(self):
        for count in (8, 16):
            with self.subTest(players=count):
                window = self.make_window()
                self.settle(window, (1280, 720))
                self.go_live(window, snapshot(count))
                self.settle(window)
                self.settle(window, (1280, 1000))
                self.assertEqual(window.height(), 1000)
                self.settle(window, (1280, 720))
                self.assertEqual(window.height(), 720)
                narrow = max(1100, window.minimumSizeHint().width())  # platform fonts set the real minimum
                self.settle(window, (narrow, 600))
                self.assertEqual((window.width(), window.height()), (narrow, 600))
                table = window.players_table
                self.assertGreaterEqual(table.height(), 88)
                self.assertLess(table.height(), 32 + 56 * count)
                self.assertEqual(table.minimumHeight(), 88)

    def test_few_players_keep_their_natural_height(self):
        window = self.make_window()
        self.settle(window, (1280, 720))
        self.go_live(window, snapshot(3))
        self.settle(window)
        self.assertEqual(window.players_table.height(), 32 + 56 * 3)
        self.settle(window, (1280, 1000))
        self.assertEqual(window.players_table.height(), 32 + 56 * 3)
        self.assertFalse(window.players_table.verticalScrollBar().isVisible())

    def test_empty_state_panel_is_not_squeezed(self):
        window = self.make_window()
        self.settle(window, (1280, 720))
        self.assertEqual(window.player_empty.height(), 180)
        self.assertGreaterEqual(window.player_panel.height(),
                                window.player_panel.layout().minimumSize().height())
        self.assertLess(window.player_panel.height(), 260)  # not stretched to the window bottom

    def test_window_does_not_grow_when_players_appear(self):
        window = self.make_window()
        self.settle(window, (1024, 600))
        self.go_live(window, snapshot(3))
        self.assertEqual(window.height(), 600)
        self.settle(window)
        self.assertEqual(window.height(), 600)


class TestPollFailures(UiTestCase):
    def poll(self, window, *results):
        for result in results:
            window._receive_snapshot(window._session, result)

    def shown(self, window):
        return (window.metrics["Players"][0].text(), window.players_table.isVisible(),
                window.rcon_status.caption.text(), window.description.text())

    def test_one_failed_poll_keeps_last_good_data(self):
        window = self.make_window()
        good = snapshot(3)
        self.go_live(window, good)
        before = self.shown(window)
        self.assertEqual(before[:3], ("3 / 8", True, "RCON ready"))
        self.assertNotIn("stale", before[3])

        self.poll(window, FAILED)
        self.assertIs(window.snapshot, good)
        self.assertEqual(self.shown(window)[:3], before[:3])
        self.assertEqual(window.status, "ready")
        self.assertTrue(window.description.text().endswith(" (stale)"))
        self.assertEqual(window.status_label.text(), "Running")

        self.poll(window, good)
        self.assertEqual(self.shown(window), before)

    def test_three_failures_in_a_row_blank_the_overview(self):
        window = self.make_window()
        good = snapshot(3)
        self.go_live(window, good)
        self.poll(window, FAILED)
        self.poll(window, FAILED)
        self.assertIs(window.snapshot, good)
        self.assertTrue(window.description.text().endswith(" (stale)"))
        self.poll(window, FAILED)
        self.assertFalse(window.snapshot.reachable)
        self.assertEqual(window.metrics["Players"][0].text(), "—")
        self.assertFalse(window.players_table.isVisible())
        self.assertEqual(window.rcon_status.caption.text(), "RCON not ready")
        self.assertEqual(window.description.text(), "Waiting for launcher web server...")

    def test_recovery_between_failures_resets_the_count(self):
        window = self.make_window()
        good = snapshot(3)
        self.go_live(window, good)
        self.poll(window, FAILED, FAILED, good, FAILED, FAILED)
        self.assertIs(window.snapshot, good)

    def test_long_outage_without_three_polls_still_expires(self):
        window = self.make_window()
        good = snapshot(3)
        clock = [100.0]
        with mock.patch.object(main_window.time, "monotonic", lambda: clock[0]):
            self.go_live(window, good)
            clock[0] += main_window.STALE_SECONDS + 1
            self.poll(window, FAILED)
        self.assertFalse(window.snapshot.reachable)

    def test_failure_before_any_success_shows_waiting(self):
        window = self.make_window()
        self.go_live(window, FAILED)
        self.assertFalse(window.snapshot.reachable)
        self.assertEqual(window.description.text(), "Waiting for launcher web server...")

    def test_stopped_launcher_is_stopped_immediately(self):
        window = self.make_window()
        self.go_live(window, snapshot(3))
        self.poll(window, FAILED)
        self.assertEqual(window.status, "ready")
        window.proc = None
        window.snapshot = ServerSnapshot(False)
        window._refresh_status()
        window._refresh_overview()
        self.assertEqual(window.status, "stopped")
        self.assertEqual(window.status_label.text(), "Stopped")
        self.assertEqual(window.rcon_status.caption.text(), "Launcher not running")
        self.assertEqual(window.description.text(), "Launcher not running")
        self.assertFalse(window.players_table.isVisible())

    def test_failed_polls_of_an_old_session_do_not_borrow_new_data(self):
        window = self.make_window()
        self.go_live(window, snapshot(3))
        window._session += 1
        self.poll(window, FAILED)
        self.assertFalse(window.snapshot.reachable)
        self.assertFalse(window._stale)


class TestExitNote(UiTestCase):
    def test_nonzero_exit_is_explained_on_the_overview(self):
        window = self.make_window()
        window.proc = FakeProcess()
        window.on_finished(3, QProcess.ExitStatus.NormalExit)
        self.assertIsNone(window.proc)
        self.assertEqual(window.description.text(), "Launcher exited with code 3 — see Console")

    def test_clean_exit_reads_not_running(self):
        window = self.make_window()
        window.proc = FakeProcess()
        window.on_finished(0, QProcess.ExitStatus.NormalExit)
        self.assertEqual(window.description.text(), "Launcher not running")

    def test_requested_stop_with_nonzero_code_is_not_reported_as_a_crash(self):
        window = self.make_window()
        window.proc = FakeProcess()
        window._stop_requested = True
        window.on_finished(130, QProcess.ExitStatus.NormalExit)
        self.assertEqual(window.description.text(), "Launcher not running")


class TestLongText(UiTestCase):
    LONG = "N" * 90

    def test_long_values_do_not_widen_the_window(self):
        window = self.make_window()
        self.settle(window, (1280, 720))
        baseline = window.minimumSizeHint().width()
        width_before = window.width()  # the platform's fonts may force more than the 1280 requested
        self.go_live(window, snapshot(3, name=self.LONG, save="S" * 90, owner="O" * 90))
        self.settle(window)
        # absolute widths depend on the platform's fonts; long values must never widen it at all
        self.assertLessEqual(window.minimumSizeHint().width(), baseline)
        self.assertEqual(window.width(), width_before)

    def test_waiting_description_does_not_raise_minimum_width(self):
        window = self.make_window()
        baseline = window.minimumSizeHint().width()
        window.proc = FakeProcess()
        window._refresh_overview()
        self.assertEqual(window.description.text(), "Waiting for launcher web server...")
        self.assertLessEqual(window.minimumSizeHint().width(), baseline)
        self.assertLess(window.description.minimumSizeHint().width(), 100)

    def test_labels_elide_with_a_tooltip(self):
        window = self.make_window()
        self.settle(window, (1280, 720))
        self.go_live(window, snapshot(3, name=self.LONG, save="S" * 90, owner="O" * 90))
        self.settle(window)
        for widget in (window.rail_name, window.server_name, window.description):
            self.assertIsInstance(widget, ElidedLabel)
            self.assertLess(widget.width(), widget.sizeHint().width())
            self.assertIn(widget.text(), widget.toolTip())
        self.assertEqual(window.rail_name.text(), self.LONG)
        self.assertEqual(window.rail_name.toolTip(), self.LONG)
        window.grab()  # painting the elided text must not raise


class TestThemeWidgets(UiTestCase):
    def test_stylesheet_covers_horizontal_scrollbar_and_checkbox(self):
        for selector in ("QScrollBar:horizontal", "QScrollBar::handle:horizontal",
                         "QCheckBox", "QCheckBox::indicator", "QCheckBox::indicator:checked"):
            self.assertIn(selector, STYLESHEET)

    def test_console_widgets_render_dark(self):
        window = self.make_window()
        window.nav.button(1).click()
        window.resize(900, 560)
        for _ in range(40):
            window.append_line("x" * 400)
        self.settle(window)
        scrollbar = window.console.horizontalScrollBar()
        self.assertTrue(scrollbar.isVisible())
        image = window.console.grab().toImage()
        bar = scrollbar.geometry()
        # A white horizontal scrollbar track would be the brightest thing in this strip.
        brightest = max(image.pixelColor(x, bar.center().y()).lightness()
                        for x in range(bar.left(), bar.right(), 3))
        self.assertLess(brightest, 120)
        box = window.autoscroll
        self.assertIsInstance(box, QCheckBox)
        box.setChecked(False)
        self.settle(window)
        pixels = box.grab().toImage()
        middle = pixels.height() // 2
        # The unchecked indicator is a dark box and the label text is light, not white-on-white.
        self.assertLess(pixels.pixelColor(7, middle).lightness(), 60)
        self.assertLess(pixels.pixelColor(1, middle).lightness(), 100)


if __name__ == "__main__":
    unittest.main()
