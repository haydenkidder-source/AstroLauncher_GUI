"""The live AstroLauncher sidebar and launcher process controls."""

import codecs
import configparser
import os
import signal
import sys
from pathlib import Path
from queue import Empty, SimpleQueue
import time

from PySide6.QtCore import QProcess, QProcessEnvironment, QSettings, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QGuiApplication, QTextCursor
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QFileDialog, QFrame, QLineEdit, QMainWindow, QMessageBox,
    QPlainTextEdit, QPushButton, QStackedWidget, QVBoxLayout, QWidget,
)

from .api_client import Poller, ServerSnapshot
from .launcher import ANSI_RE, ansi_to_html, launcher_command, status_from_line
from .procstats import ProcessTreeSampler, uptime_metric
from .theme import (
    GREEN, MUTED, STYLESHEET, ActionButton, Status, column, empty_players, heading, label,
    metric_card, panel, player_table, populate_players, row, rule,
)
from .world.watcher import SaveWatcher
from .world_page import ALERT_COLOR, WorldPage

IS_WINDOWS = os.name == "nt"
STOP_SIGNAL_DELAY_MS = 40000  # fall back to a console signal if the stdin stop is ignored
STOP_TIMEOUT_MS = 75000
MAX_LOG_BLOCKS = 5000
STALE_POLLS = 3  # consecutive failed polls before the last good snapshot is dropped
STALE_SECONDS = 5.0  # ... or this long without a successful poll
HEADLESS_PLATFORMS = ("offscreen", "minimal")  # no user can answer the close prompt there
CLOSE_PROMPT = ("The server is running. Closing the GUI will stop it, saving first. "
                "Stop the server and close?")
SETUP_PROMPT = ("Choose your server folder first: the folder that contains AstroServer.exe "
                "(for example D:\\AstroneerServer). Then press Start.")
PAGES = ("Overview", "Console", "Players", "World", "Settings")
STATUSES = {
    "stopped": ("Stopped", MUTED),
    "starting": ("Starting…", "#e6c15a"),
    "ready": ("Running", GREEN),
    "stopping": ("Stopping…", "#ff9f43"),
}
API_STATUSES = {
    "off": "stopped", "starting": "starting", "ready": "ready", "shutdown": "stopping",
}


def web_configuration(path):
    config = configparser.ConfigParser(interpolation=None, strict=False)
    try:
        with open(path, encoding="utf-8-sig", errors="replace") as ini_file:
            config.read_file(ini_file)
    except (OSError, configparser.Error):
        return 5000, False

    try:
        port = config.getint("AstroLauncher", "WebServerPort", fallback=5000)
    except ValueError:
        port = 5000
    try:
        disabled = config.getboolean("AstroLauncher", "DisableWebServer", fallback=False)
    except ValueError:
        disabled = False
    return port if 1 <= port <= 65535 else 5000, disabled


def metric_number(value):
    return "—" if value is None else f"{value:g}"


class MainWindow(QMainWindow):
    world_snapshot_ready = Signal(object)
    world_snapshot_error = Signal(str)

    def __init__(self, server_path="", ini="Launcher.ini", launcher_script=None, *,
                 launcher_args=(), world_parse=None, confirm_close=True):
        super().__init__()
        self.confirm_close = confirm_close  # False: closing a running server never asks
        self.setWindowTitle("AstroLauncher")
        self.resize(1180, 720)
        self.launcher_script = launcher_script
        self.launcher_args = launcher_args
        self.proc = None
        self._closing = False
        self.status = "stopped"
        self.restart_pending = False
        self._stop_requested = False
        self._log_status = "starting"
        self._buffer = ""
        self._decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self._log_lines = 0
        self._session = 0
        self._poller = None
        self._api_results = SimpleQueue()
        self._web_disabled = False
        self._web_port = 5000
        self.snapshot = ServerSnapshot(False)
        self.world_snapshot = None
        self.save_watcher = None
        self._world_parse = world_parse
        self._server_name = "Dedicated Server"
        self._process_stats = None
        self._sampler = ProcessTreeSampler()
        self._launcher_executable = None
        self._players = []
        self._overview_description = ""
        self._last_good = None  # (session, snapshot, time) of the newest successful poll
        self._poll_failures = 0
        self._stale = False
        self._exit_note = ""

        self.kill_timer = QTimer(self, singleShot=True)
        self.kill_timer.timeout.connect(self.force_kill)
        self.signal_timer = QTimer(self, singleShot=True)
        self.signal_timer.timeout.connect(self._stop_signal_fallback)
        self.restart_timer = QTimer(self, singleShot=True)
        self.restart_timer.timeout.connect(self.start)
        self.poll_timer = QTimer(self, singleShot=True)
        self.poll_timer.timeout.connect(self._start_polling)
        self.stats_timer = QTimer(self, interval=2000)
        self.stats_timer.timeout.connect(self._sample_process)
        self.api_results_timer = QTimer(self, interval=100)
        self.api_results_timer.timeout.connect(self._drain_api_results)
        self.close_timer = QTimer(self, singleShot=True, interval=20)
        self.close_timer.timeout.connect(self.close)

        self._build_window(server_path, ini)
        self._refresh_status()
        self._refresh_web_settings()

    def _build_window(self, server_path, ini):
        central = QWidget()
        central.setObjectName("window")
        outer = row(0)
        central.setLayout(outer)
        self.setCentralWidget(central)
        self.setStyleSheet(STYLESHEET)

        rail = QFrame()
        rail.setObjectName("rail")
        rail.setFixedWidth(208)
        rail_layout = column(rail, 8, (16, 24, 16, 16))
        brand = QVBoxLayout()
        brand.setContentsMargins(8, 0, 0, 0)
        brand.setSpacing(4)
        brand.addWidget(label("AstroLauncher", "brand"))
        self.rail_name = label("", "strong", elide=True)
        self.rail_name.setTextFormat(Qt.TextFormat.PlainText)
        brand.addWidget(self.rail_name)
        rail_layout.addLayout(brand)
        rail_layout.addSpacing(8)
        rail_layout.addWidget(rule())
        rail_layout.addSpacing(8)

        self.pages = QStackedWidget()
        self.nav = QButtonGroup(self)
        for index, name in enumerate(PAGES):
            button = QPushButton(name)
            button.setProperty("role", "nav")
            button.setCheckable(True)
            self.nav.addButton(button, index)
            rail_layout.addWidget(button)
            if name == "World":
                indicator = row(margins=(0, 0, 12, 0))
                indicator.addStretch()
                self.world_badge = label("")
                self.world_badge.setFixedSize(8, 8)
                self.world_badge.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
                self.world_badge.setStyleSheet(f"background: {ALERT_COLOR}; border-radius: 4px;")
                self.world_badge.hide()
                indicator.addWidget(self.world_badge, 0, Qt.AlignmentFlag.AlignVCenter)
                button.setLayout(indicator)
        self.nav.idClicked.connect(self.pages.setCurrentIndex)
        self.nav.button(0).setChecked(True)
        rail_layout.addStretch()
        rail_layout.addWidget(rule())
        self.rcon_status = Status(role="muted")
        rail_layout.addWidget(self.rcon_status)

        self.pages.addWidget(self._build_overview())
        self.pages.addWidget(self._build_console(server_path, ini))
        for name in PAGES[2:]:
            if name == "World":
                self.world_page = WorldPage()
                self.world_page.refresh_requested.connect(self._refresh_world_now)
                self.world_page.alerts_changed.connect(self._show_world_alerts)
                self.world_snapshot_error.connect(self.world_page.record_error)
                self.pages.addWidget(self.world_page)
                continue
            stub = QWidget()
            layout = column(stub)
            layout.addWidget(label(name, "title"))
            layout.addWidget(label("Coming soon", "muted"))
            layout.addStretch()
            self.pages.addWidget(stub)
        workspace = QWidget()
        column(workspace, margins=(24, 16, 24, 16)).addWidget(self.pages)
        outer.addWidget(rail)
        outer.addWidget(workspace, 1)

    def _actions(self):
        layout = row()
        buttons = (
            ActionButton("Start"), ActionButton("Stop"), ActionButton("Restart"),
        )
        for button, callback in zip(buttons, (self.start, self.stop, self.restart)):
            button.clicked.connect(callback)
            layout.addWidget(button)
        return layout, buttons

    def _build_overview(self):
        self.overview = QWidget()
        layout = column(self.overview, 16)
        self.overview_title = label("Overview", "title")
        layout.addWidget(self.overview_title)

        self.banner, banner_layout = panel()
        top = row(12)
        self.server_name = label("", "section", elide=True)
        self.server_name.setTextFormat(Qt.TextFormat.PlainText)
        self.overview_status = Status()
        self.status_label = self.overview_status.caption
        self.update_badge = label("Update available", "update")
        top.addWidget(self.server_name)
        top.addWidget(self.overview_status)
        top.addWidget(self.update_badge)
        top.addStretch()
        actions, buttons = self._actions()
        self.start_btn, self.stop_btn, self.restart_btn = buttons
        top.addLayout(actions)
        banner_layout.addLayout(top)
        self.description = label("", "muted", elide=True)
        self.description.setTextFormat(Qt.TextFormat.PlainText)
        banner_layout.addWidget(self.description)
        layout.addWidget(self.banner)

        self.setup_banner, setup_layout = panel()
        setup_layout.addWidget(label("Choose your server folder to get started", "section"))
        setup_layout.addWidget(label(
            "Pick the folder that contains AstroServer.exe (for example D:\\AstroneerServer). "
            "The GUI remembers it. You can change it later under Console > Launch options.", "muted"))
        choose_row = row(8)
        self.choose_folder_btn = QPushButton("Choose server folder…")
        self.choose_folder_btn.setProperty("role", "primary")
        self.choose_folder_btn.clicked.connect(self.browse)
        choose_row.addWidget(self.choose_folder_btn)
        choose_row.addStretch()
        setup_layout.addLayout(choose_row)
        self.setup_banner.hide()
        layout.addWidget(self.setup_banner)

        self.metrics_row = row(8)
        self.metrics = {}
        for name in ("Players", "Server FPS", "Uptime", "CPU / RAM"):
            value = label("", "metric")
            detail = label("", "muted")
            self.metrics[name] = (value, detail)
            self.metrics_row.addWidget(metric_card(name, value, detail), 1)
        layout.addLayout(self.metrics_row)

        player_panel, self.player_layout = panel()
        self.player_panel = player_panel
        self.player_heading = heading("Players")
        self.known_players = label("", "muted")
        self.player_heading.addWidget(self.known_players)
        self.player_layout.addLayout(self.player_heading)
        self.players_table = player_table(56)
        self.player_empty = empty_players()
        self.player_empty.setFixedHeight(180)
        self.player_layout.addWidget(self.players_table)
        self.player_layout.addWidget(self.player_empty)
        layout.addWidget(player_panel, 1)
        layout.addStretch()
        return self.overview

    def _build_console(self, server_path, ini):
        page = QWidget()
        layout = column(page, 16)
        top = row()
        top.addWidget(label("Console", "title"))
        top.addStretch()
        self.console_status = Status()
        top.addWidget(self.console_status)
        top.addSpacing(8)
        actions, self.console_buttons = self._actions()
        top.addLayout(actions)
        layout.addLayout(top)

        frame, log_layout = panel(padding=12)
        header = heading("Launcher output")
        self.log_detail = label("", "muted")
        header.addWidget(self.log_detail)
        self.autoscroll = QCheckBox("Auto-scroll")
        self.autoscroll.setChecked(True)
        header.addWidget(self.autoscroll)
        clear = QPushButton("Clear")
        clear.clicked.connect(self._clear_console)
        header.addWidget(clear)
        options = QPushButton("Launch options")
        options.setCheckable(True)
        self.launch_options_btn = options
        header.addWidget(options)
        for button in (clear, options):
            button.setStyleSheet("padding: 1px 8px;")
        log_layout.addLayout(header)

        launch_options = QWidget()
        controls = row()
        launch_options.setLayout(controls)
        launch_options.setStyleSheet(
            "QLineEdit { background: #0d1117; border: 1px solid #30363d;"
            " border-radius: 6px; padding: 6px 8px; }"
            "QLineEdit:disabled { color: #8b949e; }"
        )
        self.path_edit = QLineEdit(server_path)
        self.path_edit.setPlaceholderText("Server folder (the one containing AstroServer.exe)")
        self.path_edit.editingFinished.connect(self._refresh_web_settings)
        self.path_edit.textChanged.connect(self._update_setup_banner)
        self.browse_btn = QPushButton("Browse…")
        self.browse_btn.clicked.connect(self.browse)
        self.ini_edit = QLineEdit(ini)
        self.ini_edit.setFixedWidth(160)
        self.ini_edit.editingFinished.connect(self._refresh_web_settings)
        controls.addWidget(label("Server path", "muted"))
        controls.addWidget(self.path_edit, 1)
        controls.addWidget(self.browse_btn)
        controls.addWidget(label("INI", "muted"))
        controls.addWidget(self.ini_edit)
        launch_options.hide()
        options.toggled.connect(launch_options.setVisible)
        log_layout.addWidget(launch_options)
        self.launch_options = launch_options
        if not self.launcher_script and not self._server_path_valid():
            options.setChecked(True)  # show where the server folder goes until it is set

        self.console = QPlainTextEdit()
        self.console.setObjectName("log")
        self.console.setReadOnly(True)
        self.console.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.console.document().setDocumentMargin(4)
        self.console.setMaximumBlockCount(MAX_LOG_BLOCKS)
        log_layout.addWidget(self.console, 1)
        layout.addWidget(frame, 1)
        return page

    def _refresh_status(self):
        self.status = "stopped"
        running = self.proc is not None
        if running:
            if self._stop_requested:
                self.status = "stopping"
            elif self.snapshot.reachable:
                self.status = API_STATUSES.get(self.snapshot.launcher_status, self._log_status)
            else:
                self.status = self._log_status

        for widget in (self.overview_status, self.console_status):
            widget.update_status(*STATUSES[self.status])

        can_stop = running and self.status != "stopping"
        for start, stop, restart in (
            (self.start_btn, self.stop_btn, self.restart_btn), self.console_buttons,
        ):
            for button, enabled, primary in (
                (start, not running, not running),
                (stop, can_stop, False),
                (restart, can_stop, can_stop),
            ):
                button.setEnabled(enabled)
                role = "primary" if primary else ""
                if button.property("role") != role:
                    button.setProperty("role", role)
                    button.style().unpolish(button)
                    button.style().polish(button)

        for control in (self.path_edit, self.ini_edit, self.browse_btn):
            control.setEnabled(not running)
        self._update_world_controls()
        self._update_log_detail()
        self._update_setup_banner()

    def _update_setup_banner(self):
        """Show the 'choose your server folder' card until a valid folder is set."""
        needed = (self.proc is None and not self.launcher_script
                  and not self._server_path_valid())
        self.setup_banner.setVisible(needed)

    def _refresh_overview(self):
        snapshot = self.snapshot
        running = self.proc is not None
        if snapshot.server_name:
            self._server_name = snapshot.server_name
        self.server_name.setText(self._server_name)
        self.rail_name.setText(self._server_name)
        self.update_badge.setVisible(snapshot.has_update)

        if self._exit_note and not running:
            description = self._exit_note
        elif self._web_disabled:
            description = "Live stats unavailable: launcher web server is disabled"
        elif snapshot.reachable:
            description = (
                f"Save {snapshot.save_name or '—'}  ·  "
                f"Owner {snapshot.owner_name or '—'}  ·  "
                f"Build {snapshot.build or snapshot.server_version or '—'}"
            )
            if self._stale:
                description += " (stale)"
        elif running:
            description = "Waiting for launcher web server..."
        else:
            description = "Launcher not running"
        self._overview_description = description
        self._update_overview_subtitle(self.world_page.alert_count)

        if not running:
            footer = "Launcher not running"
        elif snapshot.rcon_ready:
            footer = "RCON ready"
        else:
            footer = "RCON not ready"
        self.rcon_status.update_status(footer, GREEN if snapshot.rcon_ready else MUTED)

        known = snapshot.players_known
        self.known_players.setText(f"{known} known" if known is not None else "")
        players = snapshot.players if self.status == "ready" else []
        if players != self._players:
            populate_players(self.players_table, players)
            self._players = players
        self._fit_player_table()
        if players:  # hide before show: the page must never need both at once
            self.player_empty.hide()
            self.players_table.show()
        else:
            self.players_table.hide()
            self.player_empty.show()
        self.player_empty.detail.setText(
            "No players are known to the server yet." if self.status == "ready" and snapshot.reachable
            else "Player data will appear when the server is running."
        )
        self._refresh_metrics()

    def _show_world_alerts(self, count):
        self.world_badge.setVisible(bool(count))
        nav = self.nav.button(PAGES.index("World"))
        nav.setAccessibleDescription(f"{count} world alerts triggered" if count else "")
        self._update_overview_subtitle(count)

    def _update_overview_subtitle(self, count):
        noun = "alert" if count == 1 else "alerts"
        suffix = f"  ·  {count} world {noun} triggered" if count else ""
        self.description.setText(self._overview_description + suffix)

    def _fit_player_table(self):
        # The panel is never taller than its content; the layout gives it the rest of the
        # page and the table scrolls. No height comes from the window, so it can shrink again.
        rows = 32 + 56 * max(len(self._players), 1)
        self.players_table.setMaximumHeight(rows)
        margins = self.player_layout.contentsMargins()
        content = rows if self._players else self.player_empty.maximumHeight()
        self.player_panel.ensurePolished()  # measure with the stylesheet fonts applied
        self.player_heading.invalidate()
        self.player_panel.setMaximumHeight(
            content + self.player_heading.sizeHint().height() + self.player_layout.spacing()
            + margins.top() + margins.bottom() + 2  # the panel's 1px border
        )

    def _refresh_metrics(self):
        snapshot = self.snapshot
        limit = snapshot.max_framerate
        known = snapshot.players_known
        count, capacity = snapshot.players_in_game, snapshot.max_players
        players = f"{metric_number(count)} / {metric_number(capacity)}"
        values = (
            (players if count is not None or capacity is not None else "—",
             f"{known} known players" if known is not None else "Capacity unavailable"),
            (metric_number(snapshot.avg_fps),
             self._fps_detail()),
        )
        for (value, detail), (text, subtext) in zip(self.metrics.values(), values):
            value.setText(text)
            detail.setText(subtext)
        self._refresh_process_metrics()

    def _fps_detail(self):
        """Say why there is no FPS yet instead of one vague message for every case."""
        limit = self.snapshot.max_framerate
        if limit is not None:
            return f"{limit:g} FPS limit"
        if self.proc is None:
            return "Server not running"
        if self._web_disabled:
            return "Launcher web server is disabled"
        if self.status == "starting":
            return "Launcher still starting…"  # its web server comes up after the update checks
        if self.status == "stopping":
            return "Server stopping"
        return "No server telemetry"  # running, but the launcher's API is not answering

    def _refresh_process_metrics(self):
        stats = self._process_stats
        value, detail = self.metrics["Uptime"]
        uptime, subtitle = uptime_metric(self.snapshot.seconds_in_game, stats, self.proc is not None)
        value.setText(uptime)
        detail.setText(subtitle)

        value, detail = self.metrics["CPU / RAM"]
        value.setText(f"{stats.cpu_percent:.1f}% · {stats.rss_mb / 1024:.2f} GiB" if stats else "—")
        detail.setText("Server process" if self.proc else "No server process")

    def _update_log_detail(self):
        session = "Live output" if self.proc is not None else "Last session"
        self.log_detail.setText(f"{self._log_lines} lines  ·  {session}")

    def _clear_console(self):
        self.console.clear()
        self._log_lines = 0
        self._update_log_detail()

    def browse(self):
        path = QFileDialog.getExistingDirectory(self, "Select server folder", self.path_edit.text())
        if path:
            self.path_edit.setText(path)
            self._refresh_web_settings()

    def append_line(self, line):
        bar = self.console.verticalScrollBar()
        previous_position = bar.value()
        follow = self.autoscroll.isChecked() and previous_position >= bar.maximum() - 4
        cursor = QTextCursor(self.console.document())
        cursor.movePosition(QTextCursor.MoveOperation.End)
        if self._log_lines:
            cursor.insertBlock()
        cursor.insertHtml(ansi_to_html(line))
        self._log_lines = self.console.document().blockCount()
        bar.setValue(bar.maximum() if follow else previous_position)
        self._update_log_detail()

    def system_message(self, text):
        self.append_line(f"\x1b[90m[GUI] {text}\x1b[0m")

    def _ask_for_server_folder(self):
        """Tell the user why Start did nothing and offer the folder chooser."""
        if QGuiApplication.platformName() in HEADLESS_PLATFORMS:
            return
        box = QMessageBox(QMessageBox.Icon.Information, "AstroLauncher", SETUP_PROMPT,
                          QMessageBox.StandardButton.NoButton, self)
        choose = box.addButton("Choose folder…", QMessageBox.ButtonRole.AcceptRole)
        cancel = box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(choose)
        box.setEscapeButton(cancel)
        box.exec()
        if box.clickedButton() is choose:
            self.browse()

    def _server_path_valid(self):
        path = self.path_edit.text().strip()
        return bool(path) and os.path.isfile(os.path.join(path, "AstroServer.exe"))

    def _launcher_invocation(self):
        path = self.path_edit.text().strip()
        ini = self.ini_edit.text().strip() or "Launcher.ini"
        if self.launcher_script:
            script = os.path.abspath(self.launcher_script)
            program, args, workdir = sys.executable, ["-u", script, *self.launcher_args], os.getcwd()
        else:
            program, args, workdir = launcher_command(os.path.abspath(path) if path else "", ini)
        cwd = path if os.path.isdir(path) else workdir
        return program, [*args, "--stdin-control"], cwd, ini

    def _refresh_web_settings(self):
        if self.proc is None and not self._closing:
            _, _, cwd, ini = self._launcher_invocation()
            self._web_port, self._web_disabled = web_configuration(os.path.join(cwd, ini))
            self._watch_saves(cwd)
            self._refresh_overview()

    def _watch_saves(self, cwd):
        server_folder = Path(os.path.abspath(self.path_edit.text().strip() or cwd))
        if not server_folder.is_dir():
            server_folder = None
        if self.save_watcher is not None:
            if self.save_watcher.server_folder == server_folder:
                return
            self.save_watcher.stop()
            self.save_watcher.setParent(None)
            self.save_watcher = None
        self.world_snapshot = None
        self.world_page.set_folder(server_folder)
        if server_folder is not None:
            # Older saves are imported only with the real parser, never with an injected one.
            options = {"backfill": True} if self._world_parse is None else {"parse": self._world_parse}
            self.save_watcher = SaveWatcher(server_folder, lambda: self.snapshot.save_name,
                                            parent=self, **options)
            self.save_watcher.snapshotReady.connect(self._receive_world_snapshot)
            self.save_watcher.backfillProgress.connect(self.world_page.set_backfill)
            self.save_watcher.error.connect(self.world_snapshot_error)
        self._update_world_controls()

    @Slot(object)
    def _receive_world_snapshot(self, snapshot):
        self.world_snapshot = snapshot
        self.world_page.record_snapshot(snapshot)
        self.world_snapshot_ready.emit(snapshot)

    def _update_world_controls(self):
        available = self.save_watcher is not None and not self._closing
        can_save = self.status == "ready" and self._can_request_save()
        self.world_page.set_refresh_mode(available, can_save)

    def _refresh_world_now(self):
        if self.save_watcher is None or self._closing:
            return
        requested_at = time.time()
        if self.status == "ready" and self.request_save():
            self.world_page.begin_save(requested_at)
        else:
            self.request_refresh()

    @Slot()
    def request_refresh(self):
        if self.save_watcher is not None:
            self.save_watcher.request_refresh()

    def _can_request_save(self):
        return (not self._closing and self.proc is not None and self.save_watcher is not None
                and not self._stop_requested and self.proc.state() == QProcess.ProcessState.Running)

    @Slot(result=bool)
    def request_save(self):
        """Queue a save command on the GUI-owned launcher process."""
        command = b"save\n"
        if not self._can_request_save() or self.proc.write(command) != len(command):
            return False
        self.save_watcher.expect_new_save()
        return True

    def start(self):
        if self.proc is not None or self._closing:
            return
        self.restart_timer.stop()
        if not self.launcher_script and not self._server_path_valid():
            # without a valid folder the launcher would download a whole server into the wrong place
            self.system_message(
                "Set the server path (the folder that contains AstroServer.exe) "
                "in Launch options, then press Start.")
            self._ask_for_server_folder()
            return
        if not self.launcher_script:
            # remember the server folder for the next run
            QSettings("AstroLauncherGUI", "AstroLauncherGUI").setValue(
                "server_path", self.path_edit.text().strip())
        program, args, cwd, ini = self._launcher_invocation()
        self._web_port, self._web_disabled = web_configuration(os.path.join(cwd, ini))
        self._watch_saves(cwd)

        self._session += 1
        self._exit_note = ""
        self._stop_requested = False
        self._log_status = "starting"
        self._buffer = ""
        self._decoder.reset()
        self.proc = QProcess()
        child_program, child_args = program, args
        if IS_WINDOWS:
            self._launcher_executable = os.path.basename(program)
            child_program = sys.executable
            command = [program, *args]
            if getattr(sys, "frozen", False):
                child_args = ["--windows-launcher-child", *command]
            else:
                helper = os.path.join(os.path.dirname(os.path.abspath(__file__)), "windows_launcher.py")
                child_args = ["-u", helper, *command]
        self.proc.setProgram(child_program)
        self.proc.setArguments(child_args)
        self.proc.setWorkingDirectory(cwd)
        env = QProcessEnvironment.systemEnvironment()
        env.insert("PYTHONUNBUFFERED", "1")
        env.insert("PYTHONIOENCODING", "utf-8")
        env.insert("FORCE_COLOR", "1")
        self.proc.setProcessEnvironment(env)
        self.proc.setProcessChannelMode(QProcess.MergedChannels)
        self.proc.started.connect(self._on_started)
        self.proc.readyReadStandardOutput.connect(self.on_output)
        self.proc.finished.connect(self.on_finished)
        self.proc.errorOccurred.connect(self.on_error)
        self.system_message("Starting: " + " ".join([program] + args))
        self._refresh_status()
        self._refresh_overview()
        self.proc.start()

    def _on_started(self):
        if self._stop_requested:
            self._send_stop_command()
        if self._closing:
            return  # a graceful stop is under way; nothing to poll or sample
        if not self._web_disabled:
            self.poll_timer.start(150)
        self._sample_process()
        self.stats_timer.start()

    def _start_polling(self):
        if self.proc is None or self.proc.state() != QProcess.ProcessState.Running:
            return
        session = self._session
        put = self._api_results.put
        self._poller = Poller(lambda snapshot: put((session, snapshot)),
                              port=self._web_port, timeout=0.5)
        self._poller.start()
        self.api_results_timer.start()

    def _drain_api_results(self):
        try:
            while True:
                self._receive_snapshot(*self._api_results.get_nowait())
        except Empty:
            return

    def _receive_snapshot(self, session, snapshot):
        if session != self._session or self.proc is None or self._closing:
            return
        self.world_page.record_health(snapshot)
        self.snapshot = self._held_snapshot(session, snapshot)
        self._refresh_status()
        self._refresh_overview()

    def _held_snapshot(self, session, snapshot):
        """Keep showing the last good poll through brief failures, marked stale.

        One slow reply must not blank the Overview. The data is dropped after
        STALE_POLLS failures in a row or STALE_SECONDS without a success. A stopped
        launcher never reaches here: that comes from the process, not from polling.
        """
        now = time.monotonic()
        if snapshot.reachable:
            self._last_good = (session, snapshot, now)
            self._poll_failures = 0
            self._stale = False
            return snapshot
        good = self._last_good
        if good is not None and good[0] == session:
            self._poll_failures += 1
            if self._poll_failures < STALE_POLLS and now - good[2] < STALE_SECONDS:
                self._stale = True
                return good[1]
        self._last_good = None
        self._poll_failures = 0
        self._stale = False
        return snapshot

    def _sample_process(self):
        if self.proc is None or self.proc.state() != QProcess.ProcessState.Running:
            return
        self._process_stats = self._sampler.sample(
            int(self.proc.processId()), launcher_executable=self._launcher_executable,
        )
        self._refresh_process_metrics()

    def stop(self):
        if self.proc is None or self.status == "stopping":
            return
        self._begin_stop()

    def _begin_stop(self):
        self.system_message("Stopping launcher (saving and shutting down server)…")
        self._stop_requested = True
        self._refresh_status()
        self._refresh_overview()
        self._send_stop_command()
        # Escalate: stop command (now), console signal (after a grace period), force kill (last).
        self.signal_timer.start(STOP_SIGNAL_DELAY_MS)
        self.kill_timer.start(STOP_TIMEOUT_MS)

    def _send_stop_command(self):
        """Ask the launcher to stop over its stdin control channel; signal if that fails."""
        if self.proc.state() != QProcess.ProcessState.Running:
            return  # _on_started repeats the request once the launcher is running
        command = b"stop\n"
        if self.proc.write(command) != len(command):
            self._send_stop_signal()

    def _stop_signal_fallback(self):
        if (self.proc is not None and self._stop_requested
                and self.proc.state() == QProcess.ProcessState.Running):
            self.system_message("Launcher did not stop on request; sending a stop signal.")
            self._send_stop_signal()

    def _send_stop_signal(self):
        if self.proc is None or not self.proc.processId():
            return
        if IS_WINDOWS:
            self.proc.write(b"q\n")
            return
        pid = int(self.proc.processId())
        try:
            os.kill(pid, signal.SIGINT)
        except OSError:
            self.proc.terminate()

    def restart(self):
        if self.proc is None:
            self.start()
        elif self.status != "stopping":
            self.restart_pending = True
            self.stop()

    def force_kill(self):
        if self.proc is not None:
            self.system_message("Launcher did not exit in time; force killing.")
            self.proc.kill()

    def on_output(self):
        data = self._decoder.decode(bytes(self.proc.readAllStandardOutput()))
        self._buffer += data.replace("\r\n", "\n").replace("\r", "\n")
        *lines, self._buffer = self._buffer.split("\n")
        previous = self._log_status
        for line in lines:
            if line.strip():
                self.append_line(line)
                new = status_from_line(ANSI_RE.sub("", line))
                if new:
                    self._log_status = new
        if self._log_status != previous and not self.snapshot.reachable:
            self._refresh_status()
            self._refresh_overview()

    def on_finished(self, code, _status):
        self.on_output()
        self._buffer += self._decoder.decode(b"", final=True)
        if self._buffer.strip():
            self.append_line(self._buffer)
        self._buffer = ""
        self.system_message(f"Launcher exited (code {code}).")
        if code != 0 and not self._stop_requested:
            self._exit_note = f"Launcher exited with code {code} — see Console"
        self._reset_session()
        if self._closing:
            self.close()
        elif self.restart_pending:
            self.restart_pending = False
            self.restart_timer.start(1000)

    def on_error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self.system_message(f"Failed to start launcher: {self.proc.errorString()}")
            self.restart_pending = False
            self._exit_note = "Launcher failed to start — see Console"
            self._reset_session()
            if self._closing:
                self.close()

    def _stop_polling(self):
        self._session += 1
        self.api_results_timer.stop()
        self._api_results = SimpleQueue()
        if self._poller is not None:
            self._poller.stop(wait=False)
            self._poller = None

    def _reset_session(self):
        self.kill_timer.stop()
        self.signal_timer.stop()
        self.poll_timer.stop()
        self.stats_timer.stop()
        self._stop_polling()
        self.proc.deleteLater()
        self.proc = None
        self.snapshot = ServerSnapshot(False)
        self._process_stats = None
        self._refresh_status()
        self._refresh_overview()

    def _confirm_stop_and_close(self):
        """Ask whether closing the window may stop the running server."""
        if not self.confirm_close or QGuiApplication.platformName() in HEADLESS_PLATFORMS:
            return True
        box = QMessageBox(QMessageBox.Icon.Question, "AstroLauncher", CLOSE_PROMPT,
                          QMessageBox.StandardButton.NoButton, self)
        stop_button = box.addButton("Stop and close", QMessageBox.ButtonRole.AcceptRole)
        cancel_button = box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel_button)
        box.setEscapeButton(cancel_button)
        box.exec()
        return box.clickedButton() is stop_button

    def closeEvent(self, event):
        if not self._closing:
            # A stop already under way needs no second prompt; the close just waits for it.
            if self.proc is not None and not self._stop_requested \
                    and not self._confirm_stop_and_close():
                event.ignore()
                return
            self._closing = True
            self.restart_pending = False
            for timer in (self.restart_timer, self.poll_timer, self.stats_timer):
                timer.stop()
            self._stop_polling()
            if self.save_watcher is not None:
                self.save_watcher.stop()
            self.world_page.stop()
            self._update_world_controls()
            if self.proc is None:
                self.kill_timer.stop()
                self.signal_timer.stop()
            elif not self._stop_requested:
                # Stop gracefully so the server saves; the stop/signal/kill timers it arms
                # keep this from waiting forever, and on_finished completes the close.
                self._begin_stop()
        if self.proc is not None:
            # Finish closing from the process callback, without waiting on Qt's thread.
            event.ignore()
        elif self.world_page.writes_pending():
            # Let queued SQLite and settings writes finish before the window closes.
            event.ignore()
            self.close_timer.start()
        else:
            self.close_timer.stop()
            event.accept()
