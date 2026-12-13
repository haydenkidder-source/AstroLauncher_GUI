"""
AstroLauncher GUI

A PySide6 front-end that runs AstroLauncher as a child process, shows its
console output live, and provides Start / Stop / Restart controls plus a
status indicator.

The launcher is intentionally run out-of-process: AstroDedicatedServer.kill_server()
ends by killing its own process, which would take the GUI down with it.

Run:
    python AstroLauncherGUI.py [-p SERVER_PATH] [-i LAUNCHER_INI]
"""
import argparse
import html
import os
import re
import signal
import sys

from PySide6.QtCore import QProcess, QProcessEnvironment, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPalette, QTextCursor
from PySide6.QtWidgets import (QApplication, QCheckBox, QFileDialog, QHBoxLayout,
                               QLabel, QLineEdit, QMainWindow, QPlainTextEdit,
                               QPushButton, QTextEdit, QVBoxLayout, QWidget)

IS_WINDOWS = os.name == "nt"
STOP_TIMEOUT_MS = 20000
MAX_LOG_BLOCKS = 5000

ANSI_RE = re.compile(r"\x1b\[([0-9;]*)m")
ANSI_COLORS = {
    "30": "#6e7681", "31": "#ff6b6b", "32": "#5fd27a", "33": "#e6c15a",
    "34": "#5aa9ff", "35": "#d08aff", "36": "#4fd1d9", "37": "#d0d7de",
    "90": "#8b949e", "91": "#ff8c8c", "92": "#7ee89a", "93": "#f0d070",
    "94": "#7dbaff", "95": "#e0a8ff", "96": "#7fe3ea", "97": "#ffffff",
}
ANSI_BG = {"47": "#d0d7de", "107": "#ffffff"}

# status -> (label, colour)
STATUSES = {
    "stopped":  ("Stopped", "#8b949e"),
    "starting": ("Starting…", "#e6c15a"),
    "ready":    ("Running", "#5fd27a"),
    "stopping": ("Stopping…", "#ff9f43"),
}


def ansi_to_html(line: str) -> str:
    """Convert one line containing ANSI SGR codes into an HTML fragment."""
    out, pos, fg, bg, open_span = [], 0, None, None, False

    def emit_style():
        nonlocal open_span
        if open_span:
            out.append("</span>")
            open_span = False
        style = []
        if fg:
            style.append(f"color:{fg}")
        if bg:
            style.append(f"background-color:{bg}")
        if style:
            out.append(f'<span style="{";".join(style)}">')
            open_span = True

    for m in ANSI_RE.finditer(line):
        out.append(html.escape(line[pos:m.start()]))
        pos = m.end()
        for code in (m.group(1) or "0").split(";"):
            if code in ("0", ""):
                fg = bg = None
            elif code in ANSI_COLORS:
                fg = ANSI_COLORS[code]
            elif code in ANSI_BG:
                bg = ANSI_BG[code]
            elif code == "49":
                bg = None
            elif code == "39":
                fg = None
        emit_style()
    out.append(html.escape(line[pos:]))
    if open_span:
        out.append("</span>")
    return "".join(out).replace("  ", "&nbsp; ")


def status_from_line(line: str):
    """Map a launcher log line to a status, or None if it doesn't change it."""
    if "Starting Server process" in line:
        return "starting"
    if "Server ready!" in line:
        return "ready"
    if "Kill Server:" in line:
        return "stopping"
    return None


def launcher_command(server_path, ini):
    """Build (program, args) used to start the launcher process."""
    base = os.path.dirname(os.path.abspath(
        sys.executable if getattr(sys, "frozen", False) else __file__))
    if getattr(sys, "frozen", False):
        exe = os.path.join(base, "AstroLauncher.exe")
        program, args = exe, []
    else:
        program = sys.executable
        args = ["-u", os.path.join(base, "AstroLauncher.py")]
    if server_path:
        args += ["-p", server_path]
    if ini:
        args += ["-i", ini]
    return program, args, base


class MainWindow(QMainWindow):
    def __init__(self, server_path="", ini="Launcher.ini", launcher_script=None):
        super().__init__()
        self.setWindowTitle("AstroLauncher")
        self.resize(980, 640)
        self.launcher_script = launcher_script  # test hook: override command
        self.proc = None
        self.status = "stopped"
        self.restart_pending = False
        self._buffer = ""

        # --- controls
        self.path_edit = QLineEdit(server_path)
        self.path_edit.setPlaceholderText(
            "Server folder (containing AstroServer.exe) — blank = launcher folder")
        browse = QPushButton("Browse…")
        browse.clicked.connect(self.browse)
        self.ini_edit = QLineEdit(ini)
        self.ini_edit.setFixedWidth(160)

        self.start_btn = QPushButton("Start")
        self.stop_btn = QPushButton("Stop")
        self.restart_btn = QPushButton("Restart")
        self.start_btn.clicked.connect(self.start)
        self.stop_btn.clicked.connect(self.stop)
        self.restart_btn.clicked.connect(self.restart)

        self.dot = QLabel("●")
        self.status_label = QLabel()
        self.status_label.setStyleSheet("font-weight:600;")
        self.pid_label = QLabel("")
        self.pid_label.setStyleSheet("color:#8b949e;")

        top = QHBoxLayout()
        top.addWidget(QLabel("Server path"))
        top.addWidget(self.path_edit, 1)
        top.addWidget(browse)
        top.addWidget(QLabel("INI"))
        top.addWidget(self.ini_edit)

        bar = QHBoxLayout()
        bar.addWidget(self.start_btn)
        bar.addWidget(self.stop_btn)
        bar.addWidget(self.restart_btn)
        bar.addSpacing(16)
        bar.addWidget(self.dot)
        bar.addWidget(self.status_label)
        bar.addWidget(self.pid_label)
        bar.addStretch(1)
        self.autoscroll = QCheckBox("Auto-scroll")
        self.autoscroll.setChecked(True)
        clear = QPushButton("Clear")
        clear.clicked.connect(lambda: self.console.clear())
        bar.addWidget(self.autoscroll)
        bar.addWidget(clear)

        # --- console
        self.console = QTextEdit()
        self.console.setReadOnly(True)
        self.console.document().setMaximumBlockCount(MAX_LOG_BLOCKS)
        self.console.setLineWrapMode(QTextEdit.NoWrap)
        mono = QFont("Consolas" if IS_WINDOWS else "monospace")
        mono.setStyleHint(QFont.Monospace)
        mono.setPointSize(10)
        self.console.setFont(mono)
        pal = self.console.palette()
        pal.setColor(QPalette.Base, QColor("#0d1117"))
        pal.setColor(QPalette.Text, QColor("#d0d7de"))
        self.console.setPalette(pal)

        central = QWidget()
        lay = QVBoxLayout(central)
        lay.addLayout(top)
        lay.addLayout(bar)
        lay.addWidget(self.console, 1)
        self.setCentralWidget(central)

        self.kill_timer = QTimer(self, singleShot=True)
        self.kill_timer.timeout.connect(self.force_kill)
        self.set_status("stopped")

    # ------------------------------------------------------------ status/UI
    def set_status(self, status):
        self.status = status
        label, colour = STATUSES[status]
        self.status_label.setText(label)
        self.dot.setStyleSheet(f"color:{colour};font-size:16px;")
        running = status != "stopped"
        self.start_btn.setEnabled(not running)
        self.stop_btn.setEnabled(running and status != "stopping")
        self.restart_btn.setEnabled(running and status != "stopping")
        self.path_edit.setEnabled(not running)
        self.ini_edit.setEnabled(not running)
        self.pid_label.setText(
            f"PID {self.proc.processId()}" if running and self.proc else "")

    def browse(self):
        d = QFileDialog.getExistingDirectory(self, "Select server folder",
                                             self.path_edit.text())
        if d:
            self.path_edit.setText(d)

    def append_line(self, line):
        bar = self.console.verticalScrollBar()
        at_bottom = bar.value() >= bar.maximum() - 4
        cur = self.console.textCursor()
        cur.movePosition(QTextCursor.End)
        cur.insertHtml(ansi_to_html(line) + "<br>")
        if self.autoscroll.isChecked() and at_bottom:
            bar.setValue(bar.maximum())

    def system_message(self, text):
        self.append_line(f"\x1b[90m[GUI] {text}\x1b[0m")

    # ------------------------------------------------------------- process
    def start(self):
        if self.proc is not None:
            return
        if self.launcher_script:
            program, args, workdir = sys.executable, ["-u", self.launcher_script], os.getcwd()
        else:
            program, args, workdir = launcher_command(
                self.path_edit.text().strip(), self.ini_edit.text().strip())
        # run from the server folder if given, since the launcher uses cwd for
        # Launcher.ini and (when no -p) for AstroServer.exe
        cwd = self.path_edit.text().strip() or workdir
        self.proc = QProcess(self)
        self.proc.setProgram(program)
        self.proc.setArguments(args)
        self.proc.setWorkingDirectory(cwd if os.path.isdir(cwd) else workdir)
        env = QProcessEnvironment.systemEnvironment()
        env.insert("PYTHONUNBUFFERED", "1")
        env.insert("PYTHONIOENCODING", "utf-8")
        env.insert("FORCE_COLOR", "1")
        self.proc.setProcessEnvironment(env)
        self.proc.setProcessChannelMode(QProcess.MergedChannels)
        if IS_WINDOWS:
            # own process group so we can send CTRL_BREAK for a graceful stop
            self.proc.setCreateProcessArgumentsModifier(self._win_modifier)
        self.proc.readyReadStandardOutput.connect(self.on_output)
        self.proc.finished.connect(self.on_finished)
        self.proc.errorOccurred.connect(self.on_error)
        self.system_message("Starting: " + " ".join([program] + args))
        self._buffer = ""
        self.proc.start()
        self.set_status("starting")

    @staticmethod
    def _win_modifier(args):
        CREATE_NEW_PROCESS_GROUP = 0x00000200
        CREATE_NO_WINDOW = 0x08000000
        args.flags |= CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW

    def stop(self):
        if self.proc is None or self.status == "stopping":
            return
        self.system_message("Stopping launcher (saving and shutting down server)…")
        self.set_status("stopping")
        pid = int(self.proc.processId())
        try:
            if IS_WINDOWS:
                os.kill(pid, signal.CTRL_BREAK_EVENT)
            else:
                os.kill(pid, signal.SIGINT)
        except OSError:
            self.proc.terminate()
        self.kill_timer.start(STOP_TIMEOUT_MS)

    def restart(self):
        if self.proc is None:
            self.start()
            return
        self.restart_pending = True
        self.stop()

    def force_kill(self):
        if self.proc is not None:
            self.system_message("Launcher did not exit in time; force killing.")
            self.proc.kill()

    def on_output(self):
        data = bytes(self.proc.readAllStandardOutput()).decode("utf-8", "replace")
        self._buffer += data.replace("\r\n", "\n").replace("\r", "\n")
        *lines, self._buffer = self._buffer.split("\n")
        for line in lines:
            if not line.strip():
                continue
            self.append_line(line)
            new = status_from_line(ANSI_RE.sub("", line))
            if new and new != self.status:
                self.set_status(new)

    def on_finished(self, code, _status):
        self.kill_timer.stop()
        if self._buffer.strip():
            self.append_line(self._buffer)
        self._buffer = ""
        self.system_message(f"Launcher exited (code {code}).")
        self.proc.deleteLater()
        self.proc = None
        self.set_status("stopped")
        if self.restart_pending:
            self.restart_pending = False
            QTimer.singleShot(1000, self.start)

    def on_error(self, err):
        if err == QProcess.FailedToStart:
            self.system_message(f"Failed to start launcher: {self.proc.errorString()}")
            self.proc.deleteLater()
            self.proc = None
            self.restart_pending = False
            self.set_status("stopped")

    def closeEvent(self, event):
        if self.proc is not None:
            self.proc.kill()
            self.proc.waitForFinished(3000)
        event.accept()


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
    main()
