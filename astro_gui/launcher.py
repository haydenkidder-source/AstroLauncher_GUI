"""Command, ANSI formatting, and log status parsing for the launcher child."""

import html
import os
import re
import sys

ANSI_RE = re.compile(r"\x1b\[([0-9;]*)m")
ANSI_COLORS = {
    "30": "#6e7681", "31": "#ff6b6b", "32": "#5fd27a", "33": "#e6c15a",
    "34": "#5aa9ff", "35": "#d08aff", "36": "#4fd1d9", "37": "#d0d7de",
    "90": "#8b949e", "91": "#ff8c8c", "92": "#7ee89a", "93": "#f0d070",
    "94": "#7dbaff", "95": "#e0a8ff", "96": "#7fe3ea", "97": "#ffffff",
}
ANSI_BG = {"47": "#d0d7de", "107": "#ffffff"}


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
    if getattr(sys, "frozen", False):
        base = os.path.dirname(os.path.abspath(sys.executable))
        exe = os.path.join(base, "AstroLauncher.exe")
        # -U: a frozen launcher would otherwise replace itself with upstream's
        # AstroLauncher.exe (a different program) whenever upstream has a newer tag.
        program, args = exe, ["-U"]
    else:
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        program = sys.executable
        args = ["-u", os.path.join(base, "AstroLauncher.py")]
    if server_path:
        args += ["-p", server_path]
    if ini:
        args += ["-i", ini]
    return program, args, base
