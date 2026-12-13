"""Exercise the real World page offscreen with synthetic local saves."""

from datetime import datetime, timedelta, timezone
import gc
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
import time
import unittest
from unittest.mock import patch
import weakref

os.environ["QT_QPA_PLATFORM"] = "offscreen"

try:
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QLabel
except ImportError:
    raise unittest.SkipTest("PySide6 is not importable")

from astro_gui.api_client import ServerSnapshot
from astro_gui.main_window import MainWindow
from astro_gui.world.history import WorldHistory
from astro_gui.world.load_report import ESTIMATED_CAVEAT, FALLBACK_CAVEAT
from astro_gui.world.snapshot import estimate_attachment


FAKE_LAUNCHER = Path(__file__).resolve().parents[1] / "tools" / "fake_launcher.py"


def parse_fixture(path):
    payload = path.read_bytes()
    if payload == b"bad":
        raise ValueError("synthetic read failure")
    nuggets = int(payload) if payload.isdigit() else 3
    inventory = [
        {"class": "ResourceNugget_Zinc_C", "category": "resource_nugget",
         "planet": "Sylva", "x": 12000 + index, "y": -8000, "z": 3600}
        for index in range(nuggets)
    ]
    return {"tether_count": nuggets * 2, "actor_count": nuggets}, inventory, 0


def parse_estimated(path):
    """Four loose zinc nuggets, a stored crate of them, and one unknown actor per payload digit."""
    loose = int(path.read_bytes())
    rows = [("ResourceNugget_Zinc_C", "resource_nugget", "loose")] * loose
    rows += [("ResourceNugget_Zinc_C", "resource_nugget", "stored")] * 6 + [("Mystery_C", "other", "unknown")]
    inventory = [{"class": kind, "category": category, "planet": "Sylva", "x": 12000 + index, "y": -8000, "z": 3600}
                 for index, (kind, category, _) in enumerate(rows)]
    classified = [{"state": state, "confidence": "medium"} for *_, state in rows]
    return ({"tether_count": 1, "actor_count": len(rows)}, inventory, 0,
            estimate_attachment(inventory, classified))


class WorldPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setStyle("Fusion")

    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.save_dir = self.root / "Astro" / "Saved" / "SaveGames"
        self.save_dir.mkdir(parents=True)

    def open_window(self, *, parse=parse_fixture, folder=None, launcher_args=(), cleanup=True):
        window = MainWindow(str(self.root if folder is None else folder),
                            launcher_script=str(FAKE_LAUNCHER),
                            launcher_args=launcher_args, world_parse=parse)
        if cleanup:
            self.addCleanup(self.close_window, window)
        window.show()
        window.nav.button(3).click()
        return window

    def close_window(self, window):
        window.close()
        self.wait_for(lambda: not window.isVisible(), "window shutdown")

    def wait_for(self, predicate, description, timeout=8):
        deadline = time.monotonic() + timeout
        while not predicate():
            if time.monotonic() >= deadline:
                self.fail(f"Timed out waiting for {description}")
            QTest.qWait(15)

    def write_save(self, payload, name="Fixture.savegame"):
        (self.save_dir / name).write_bytes(payload)

    def test_static_folder_empty_live_deltas_and_read_failure(self):
        window = self.open_window()
        page = window.world_page
        self.assertEqual([window.nav.button(index).text() for index in range(5)],
                         ["Overview", "Console", "Players", "World", "Settings"])
        for index in (2, 4):
            self.assertIn("Coming soon", [item.text() for item in window.pages.widget(index).findChildren(QLabel)])
        self.assertEqual(page.subtitle.text(), "No save read yet")
        self.assertTrue(page.waiting.isVisible())
        self.assertTrue(page.refresh_button.isEnabled())
        self.assertIn("no ready launcher", page.refresh_button.toolTip())
        self.assertIsNone(window.proc)

        self.write_save(b"2")
        page.refresh_button.click()
        self.wait_for(lambda: page.report is not None, "the first world report")
        self.assertFalse(page.waiting.isVisible())
        self.assertEqual(page.loose_table.item(0, 1).text(), "2")
        self.assertEqual(page.loose_table.item(0, 2).text(), "—")
        self.assertEqual(page.hotspot_table.item(0, 0).text(), "Sylva")
        self.assertEqual(page.hotspot_table.item(0, 1).text(), "X 120 · Y −80 · Z 36")
        self.assertEqual(page.hotspot_table.item(0, 2).text(), "2")
        self.assertEqual(page.hotspot_table.item(0, 3).text(), "Zinc")
        self.assertRegex(page.subtitle.text(), r"Last save read \d\d:\d\d \(0 min ago\) · \d\.\d s parse")

        # This read is discovered by the watcher without a manual refresh.
        self.write_save(b"5", "Later.savegame")
        self.wait_for(lambda: page.tether_value.text() == "10", "the next world report", timeout=10)
        self.assertEqual(page.loose_table.item(0, 2).text(), "+3")
        self.assertEqual(page.mineral_table.item(0, 2).text(), "+3")
        self.assertEqual(page.tether_delta.text(), "+6 vs previous read")

        self.write_save(b"bad", "Later.savegame")
        page.refresh_button.click()
        self.wait_for(page.warning.isVisible, "the read warning")
        self.assertEqual(page.warning.text(), "Save could not be read · Showing the last successful read")
        self.assertEqual(page.loose_table.item(0, 1).text(), "5")
        self.assertEqual(page.hotspot_table.item(0, 2).text(), "5")

        self.write_save(b"4", "Later.savegame")
        page.refresh_button.click()
        self.wait_for(lambda: page.tether_value.text() == "8", "recovery from a corrupt save")
        self.assertFalse(page.warning.isVisible())
        self.assertEqual(page.loose_table.item(0, 2).text(), "-1")

    def test_estimated_counts_text_and_backfill_subtitle_keep_the_layout(self):
        self.write_save(b"3")
        window = self.open_window(parse=parse_estimated)
        page = window.world_page
        page.refresh_button.click()
        self.wait_for(lambda: page.report is not None, "the estimated report")
        self.assertEqual(page.caveat.text(), ESTIMATED_CAVEAT)
        self.assertEqual([page.legend_captions[name].text() for name in ("Loose candidates", "Nuggets", "Server FPS")],
                         ["Loose (est.)", "Nuggets (est.)", "Server FPS"])
        self.assertEqual(page.loose_table.item(0, 0).text(), "Resource nuggets")
        self.assertEqual(page.loose_table.item(0, 1).text(), "3")  # stored nuggets are excluded
        self.assertEqual(page.mineral_table.item(0, 1).text(), "3")
        self.assertEqual(page.hotspot_table.item(0, 2).text(), "3")  # hotspots use loose actors only
        self.assertEqual(page.report["unknown_state_count"], 1)
        self.wait_for(lambda: page.chart.series[0] and page.chart.series[0][-1][1] == 3, "estimated trend")
        self.assertEqual(page.chart.series[1][-1][1], 3)
        self.assertEqual(page.loose_table.columnCount(), 3)
        self.assertEqual(page.mineral_table.columnCount(), 3)

        page.set_backfill(3, 12)
        self.assertEqual(page.subtitle.text(), "Backfilling history (3/12)...")
        self.assertIn("Last save read", page.subtitle.toolTip())
        page.set_backfill(0, 0)
        self.assertRegex(page.subtitle.text(), r"^Last save read ")

        self.write_save(b"1", "Later.savegame")
        self.wait_for(lambda: page.loose_table.item(0, 1).text() == "1", "the next estimated report")
        self.assertEqual(page.loose_table.item(0, 2).text(), "-2")

    def test_fallback_without_an_estimate_shows_the_candidate_text(self):
        self.write_save(b"2")
        window = self.open_window()
        page = window.world_page
        page.refresh_button.click()
        self.wait_for(lambda: page.report is not None, "the candidate report")
        self.assertEqual(page.caveat.text(), FALLBACK_CAVEAT)
        self.assertEqual(page.legend_captions["Loose candidates"].text(), "Loose candidates")
        self.assertEqual(page.legend_captions["Nuggets"].text(), "Nuggets")
        self.assertEqual(page.loose_table.item(0, 1).text(), "2")
        self.assertEqual(page.subtitle.toolTip(), "")

    def test_a_save_stamped_a_few_milliseconds_before_the_request_still_counts(self):
        # Windows file times can trail the clock that stamped the click by one tick (~16 ms)
        window = self.open_window()
        page = window.world_page
        requested_at = time.time()
        page.begin_save(requested_at)
        self.assertEqual(page.refresh_button.text(), "Saving...")
        with patch.object(page.data, "submit"):
            page.record_snapshot(SimpleNamespace(mtime=requested_at - 0.05))
        self.assertEqual(page.refresh_button.text(), "Refresh now")
        page.begin_save(requested_at)
        with patch.object(page.data, "submit"):
            page.record_snapshot(SimpleNamespace(mtime=requested_at - 5))
        self.assertEqual(page.refresh_button.text(), "Saving...")  # a clearly older save does not
        page._end_save()

    def test_refresh_sends_stdin_save_and_clears_when_new_save_arrives(self):
        (self.root / "Launcher.ini").write_text(
            "[AstroLauncher]\nDisableWebServer=true\n", encoding="utf-8",
        )
        self.write_save(b"2")
        window = self.open_window(launcher_args=("--no-api", "--save-dir", str(self.save_dir)))
        page = window.world_page
        window.start()
        self.wait_for(lambda: window.status == "ready" and page.report is not None, "fake launcher")
        self.assertIn("Ask the launcher to save", page.refresh_button.toolTip())
        page.refresh_button.click()
        self.assertEqual(page.refresh_button.text(), "Saving...")
        self.assertFalse(page.refresh_button.isEnabled())
        self.wait_for(lambda: "GUI requested a save" in window.console.toPlainText(), "stdin save command")
        self.assertEqual(page.refresh_button.text(), "Saving...")
        self.wait_for(lambda: page.refresh_button.text() == "Refresh now", "save button to clear", timeout=25)
        self.wait_for(lambda: page.report["save_file"].startswith("MY BASE$"), "new launcher save", timeout=25)
        self.assertEqual(page.mineral_table.item(0, 1).text(), "3")
        self.assertTrue(page.refresh_button.isEnabled())

        with patch.object(window, "request_save", return_value=True), \
                patch("astro_gui.world_page.SAVE_TIMEOUT_MS", 100):
            page.refresh_button.click()
            self.assertEqual(page.refresh_button.text(), "Saving...")
            self.wait_for(lambda: page.refresh_button.text() == "Refresh now", "save timeout")
            self.assertTrue(page.refresh_button.isEnabled())

        now = datetime.now(timezone.utc)
        active = now - timedelta(seconds=10)
        window._receive_snapshot(window._session, ServerSnapshot(
            True, launcher_status="ready", players_in_game=2, avg_fps=42, fetched_at=active,
        ))
        window._receive_snapshot(window._session, ServerSnapshot(
            True, launcher_status="ready", players_in_game=0, avg_fps=3, fetched_at=now,
        ))
        self.wait_for(lambda: len(page.chart.series[2]) == 2, "API health samples on the chart")
        self.assertEqual(page.chart.series[2], [(active.timestamp(), 42), (now.timestamp(), None)])

    def test_history_marks_and_alerts_survive_two_window_lifecycles(self):
        self.write_save(b"4")
        first = self.open_window(cleanup=False)
        page = first.world_page
        try:
            self.wait_for(lambda: bool(page.chart.series[0]), "world history point")
            self.assertEqual(page.alerts.caption.text(), "Alerts off")
            self.assertTrue(first.world_badge.isHidden())
            page.mark_button.click()
            self.wait_for(lambda: len(page.chart.marks) == 1, "the lag mark on the chart")
            history = WorldHistory(self.root)
            self.assertEqual(history.lag_marks(0), page.chart.marks)

            page.settings_button.click()
            dialog = page.settings_dialog
            dialog.switch.click()
            dialog.thresholds["loose_candidates"].setText("3")
            dialog.thresholds["nuggets"].setText("4")
            dialog.save.click()
            self.wait_for(lambda: not dialog.isVisible(), "saved settings")
            self.assertEqual(page.alerts.caption.text(), "Alerts on · 1 triggered")
            self.assertTrue(first.world_badge.isVisible())
            self.assertIn("1 world alert triggered", first.description.text())
            config = json.loads((history.path.parent / "settings.json").read_text(encoding="utf-8"))
            self.assertEqual(config["world_alerts"], {"enabled": True, "loose_candidates": 3, "nuggets": 4})

            mark_started = Event()
            release_mark = Event()
            original_mark = WorldHistory.mark_lag

            def mark_during_close(store):
                mark_started.set()
                if not release_mark.wait(5):
                    raise ValueError("test did not release history writer")
                return original_mark(store)

            with patch.object(WorldHistory, "mark_lag", mark_during_close):
                page.mark_button.click()
                try:
                    self.wait_for(mark_started.is_set, "pending lag mark")
                    self.assertFalse(first.close())
                    self.assertTrue(first.isVisible())
                finally:
                    release_mark.set()
                self.wait_for(lambda: not first.isVisible(), "lag mark to finish before close")
            self.assertEqual(len(history.lag_marks(0)), 2)
        finally:
            self.close_window(first)
            self.assertFalse(first.save_watcher._timer.isActive())
            self.assertFalse(page.age_timer.isActive())
            self.assertFalse(page.results_timer.isActive())
            self.assertFalse(first.close_timer.isActive())
            self.assertFalse(page.writes_pending())
        first_ref = weakref.ref(first)
        del first, page, dialog
        gc.collect()
        self.assertIsNone(first_ref())

        entered = Event()
        release = Event()

        def hold_first_live_read(path):
            entered.set()
            if not release.wait(8):
                raise ValueError("test did not release parser")
            return parse_fixture(path)

        second = self.open_window(parse=hold_first_live_read)
        self.addCleanup(release.set)
        page = second.world_page
        self.wait_for(lambda: "from history" in page.subtitle.text(), "restored historic counts")
        self.assertIsNone(second.world_snapshot)
        self.assertEqual(page.mineral_table.item(0, 1).text(), "4")
        self.assertEqual(page.hotspot_detail.text(), "Updates after the next read")
        self.assertEqual(page.chart.marks, history.lag_marks(0))
        self.assertEqual(page.alerts.caption.text(), "Alerts on · 1 triggered")
        self.wait_for(entered.is_set, "second window parse worker")

        page.settings_button.click()
        dialog = page.settings_dialog
        self.assertTrue(dialog.switch.isChecked())
        dialog.switch.click()
        dialog.save.click()
        self.wait_for(lambda: page.alerts.caption.text() == "Alerts off", "alerts toggled off")
        self.assertTrue(second.world_badge.isHidden())
        self.assertNotIn("world alert", second.description.text())
        release.set()
        self.wait_for(lambda: "from history" not in page.subtitle.text(), "first live read after reopen")
        self.assertEqual(page.hotspot_table.rowCount(), 1)

    def test_refresh_and_mark_are_disabled_without_a_server_folder(self):
        window = self.open_window(folder=self.root / "unavailable")
        self.assertIsNone(window.save_watcher)
        self.assertFalse(window.world_page.refresh_button.isEnabled())
        self.assertFalse(window.world_page.mark_button.isEnabled())
