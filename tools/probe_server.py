"""Inspect a local Astroneer dedicated server without changing its data.

Run probe_server.py [--path SERVER_DIR] [--rcon] [--explore] [--out FILE].
By default, inspect files and processes locally without opening a socket.
--rcon enables fixed read-only queries. A second connection can disconnect
the launcher, so the probe warns and waits five seconds before connecting.
--explore adds fixed command guesses and requires --rcon. Ctrl+C aborts.
The report defaults to probe_report_<timestamp>.txt and must be a new file.
"""

import argparse
from collections import Counter, deque
from contextlib import contextmanager
from datetime import datetime, timezone
import ipaddress
import json
from pathlib import Path
import re
import socket
import stat
import time


SERVER_SECTION = "/Script/Astro.AstroServerSettings"
PRIVATE_KEYS = {"consolepassword", "serverguid", "ownerguid", "serverpassword", "publicip"}
GUID = re.compile(
    r"(?<![\da-f])(?:[\da-f]{32}|[\da-f]{8}(?:-[\da-f]{8}){3}|"
    r"[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12})(?![\da-f])", re.I
)
DECIMAL_ID = re.compile(r"(?<!\d)\d{15,}(?!\d)")  # numeric player IDs, e.g. PlayerGuid="7530..."
IPV4 = re.compile(r"(?<![\d.])(?:[0-9]{1,3}\.){3}[0-9]{1,3}(?!\d)")
IPV6 = re.compile(r"(?<!\w)[0-9a-f:.]*:[0-9a-f:.]*:[0-9a-f:.]*(?:%[\w.-]+)?", re.I)
LOG_PREFIX = re.compile(r"^\[.*?\]\[.*?\]\s*")
LOG_CATEGORY = re.compile(r"^(Log\w+):")
WORLD_EVENT = re.compile(r"tether|base|habitat|beacon|planet|player|join|leave|autosave|save", re.I)

RCON_COMMANDS = ("DSServerStatistics", "DSListPlayers", "DSListGames")
EXPLORE_COMMANDS = (
    "help", "DSHelp", "DSListCommands", "DSGetStatistics", "DSServerInfo",
    "DSListWorld", "DSGetWorldInfo", "DSListTethers", "DSListBases",
)
BLOCKLIST = (
    "shutdown", "kick", "save", "newgame", "loadgame", "set", "delete", "rename",
    "quit", "exit", "travel", "destroy", "kill", "reboot", "restart", "ban",
    "whitelist", "category",
)
TIMEOUT = 3


@contextmanager
def section(report, title):
    report.append(f"\n[{title}]")
    try:
        yield
    except Exception as exc:
        report.append(f"Error ({type(exc).__name__}): {exc}")


def ini_entries(path, section_name):
    data = path.read_bytes()
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        content = data.decode("utf-16")
    else:
        try:
            content = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            content = data.decode("cp1252", errors="replace")
    current = None
    entries = []
    for line in content.splitlines():
        line = line.strip()
        if line.startswith("[") and line.endswith("]"):
            current = line[1:-1].casefold()
        elif current == section_name.casefold() and not line.startswith((";", "#")):
            key, sep, value = line.partition("=")
            if sep and key.strip():
                entries.append((key.strip(), value.strip()))
    if not entries:
        raise ValueError(f"No entries in [{section_name}] in {path}")
    return entries


def settings_report(report, path, section_name, only=None):
    report.append(str(path))
    entries = ini_entries(path, section_name)
    for key, value in entries:
        normalized = key.casefold()
        if normalized in PRIVATE_KEYS:
            value = "<redacted>"
        elif normalized == "playerproperties":
            value = DECIMAL_ID.sub(lambda m: m[0][:4] + "***", GUID.sub("<redacted>", value))
        if only is None or normalized == only:
            report.append(f"  {key} = {value}")
    if only and not any(key.casefold() == only for key, _ in entries):
        report.append("  Port is missing")
    return entries


def timestamp(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat(timespec="seconds")


def process_report(report):
    try:
        import psutil
    except ImportError:
        report.append("Skipped (psutil unavailable).")
        return
    processes = []
    names = {"astroserver", "astroserver.exe", "astroserver-win64-shipping.exe", "astroserver-win"}
    for process in psutil.process_iter(["name"]):
        if (process.info["name"] or "").casefold() in names:
            processes.append(process)
    if not processes:
        report.append("No AstroServer processes found.")
        return
    sampling = []
    for process in processes:
        try:
            process.cpu_percent()
            sampling.append(process)
        except psutil.Error as exc:
            report.append(f"  PID {process.pid}: {exc}")
    if sampling:
        time.sleep(0.2)
    for process in sampling:
        try:
            cpu = process.cpu_percent()
            with process.oneshot():
                rss = process.memory_info().rss / 1_000_000
                threads = process.num_threads()
                created = timestamp(process.create_time())
            report.append(f"  PID {process.pid}, CPU {cpu:.1f}%, RSS {rss:.1f} MB, "
                          f"{threads} threads, created {created}")
            if hasattr(process, "num_handles"):
                report.append(f"    Open handles (all types): {process.num_handles()}")
            elif hasattr(process, "num_fds"):
                report.append(f"    Open file descriptors: {process.num_fds()}")
        except (psutil.Error, OSError) as exc:
            report.append(f"  PID {process.pid}: {exc}")


def files_by_mtime(directory, suffix=None):
    files = []
    for path in directory.iterdir():
        if suffix and path.suffix.casefold() != suffix:
            continue
        try:
            info = path.stat()
        except FileNotFoundError:
            continue  # The running server can rotate files during enumeration.
        if stat.S_ISREG(info.st_mode):
            files.append((path, info))
    return sorted(files, key=lambda item: (item[1].st_mtime_ns, item[0].name), reverse=True)


def file_summary(path, info):
    return f"{path.name} | {info.st_size} bytes | {timestamp(info.st_mtime)}"


def saves_report(report, directory, backups=False):
    report.append(str(directory))
    files = files_by_mtime(directory)
    report.append(f"File count: {len(files)}")
    if not files:
        return
    if backups:
        report.append(f"Newest: {file_summary(*files[0])}")
    else:
        report.extend(f"  {file_summary(*item)}" for item in files)
    with files[0][0].open("rb") as stream:
        header = stream.read(32)
    kind = "other"
    if header.startswith(b"\x1f\x8b"):
        kind = "gzip"
    elif (len(header) >= 2 and header[0] & 0x0f == 8 and header[0] >> 4 <= 7
          and int.from_bytes(header[:2], "big") % 31 == 0):
        kind = "zlib"
    report.append(f"Newest header ({kind}, first {len(header)} bytes): {header.hex(' ')}")


def redact_ipv6(match):
    value = match.group()
    address = value.rstrip(".")
    try:
        ipaddress.IPv6Address(address)
    except ValueError:
        return value
    return "<redacted>" + value[len(address):]


def logs_report(report, directory):
    report.append(str(directory))
    files = files_by_mtime(directory, ".log")
    if not files:
        report.append("No .log files found.")
        return
    path, info = files[0]
    report.append(f"Newest: {file_summary(path, info)}")
    tail = deque(maxlen=100)
    categories = Counter()
    events = {}
    with path.open(encoding="utf-8-sig", errors="replace") as stream:
        for line in stream:
            line = line.rstrip("\r\n")
            line = DECIMAL_ID.sub("<redacted>", GUID.sub("<redacted>", IPV4.sub("<redacted>", IPV6.sub(redact_ipv6, line))))
            tail.append(line)
            message = LOG_PREFIX.sub("", line, count=1)
            category = LOG_CATEGORY.match(message)
            if category:
                categories[category[1]] += 1
            if len(events) < 50 and WORLD_EVENT.search(message):
                events.setdefault(message, line)
    report.append("\nLast 100 lines:")
    report.extend(tail or ["  (none)"])
    report.append("\nLog category frequencies:")
    report.extend([f"  {name}: {count}" for name, count in categories.most_common()] or ["  (none)"])
    report.append("\nMatching world events (up to 50 distinct messages):")
    report.extend(events.values() if events else ["  (none)"])


def send_command(connection, command):
    if any(word in command.casefold() for word in BLOCKLIST):
        raise ValueError("RCON command contains a blocked term")
    if command not in RCON_COMMANDS + EXPLORE_COMMANDS:
        raise ValueError("RCON command is outside the fixed probe list")
    deadline = time.monotonic() + TIMEOUT
    connection.settimeout(TIMEOUT)
    connection.sendall(f"{command}\n".encode("ascii"))
    reply = bytearray()
    while len(reply) < 1024 * 1024:
        try:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise socket.timeout
            connection.settimeout(remaining)
            chunk = connection.recv(4096)
        except socket.timeout:
            return reply.decode("utf-8", errors="replace").strip(), "Timed out after 3 seconds"
        if not chunk:
            return reply.decode("utf-8", errors="replace").strip(), "Connection closed by server"
        reply.extend(chunk)
        raw = reply.decode("utf-8", errors="replace").strip()
        try:
            json.loads(raw)
        except ValueError:
            if raw and not raw.startswith(("{", "[")) and b"\n" in reply.lstrip():
                return raw, None
        else:
            return raw, None
    return raw, "Reply exceeded the 1 MiB read limit"


def reply_report(report, raw, password):
    def redact(value):
        escaped = json.dumps(password, ensure_ascii=False)[1:-1]
        ascii_escaped = json.dumps(password)[1:-1]
        for secret in dict.fromkeys((escaped, ascii_escaped, password)):
            if secret:
                value = value.replace(secret, "<redacted>")
        value = IPV4.sub("<redacted>", value)
        value = DECIMAL_ID.sub(lambda match: match[0][:4] + "***", value)
        return GUID.sub(lambda match: match[0][:4] + "***", value)

    safe = redact(raw)
    report.append(safe[:4000])
    if len(safe) > 4000:
        report.append("  (raw reply truncated to 4000 characters)")
    try:
        data = json.loads(raw)
    except ValueError:
        report.append("  No parsed JSON keys.")
        return
    keys = list(data) if isinstance(data, dict) else []
    report.append(f"  Top-level JSON keys: {redact(json.dumps(keys))}")
    values = data.items() if isinstance(data, dict) else [("<root>", data)]
    for key, value in values:
        if isinstance(value, list):
            keys = list(value[0]) if value and isinstance(value[0], dict) else []
            report.append(f"  {redact(key)} first item keys: {redact(json.dumps(keys))}")


def rcon_report(report, entries, explore):
    ports = [value for key, value in entries if key.casefold() == "consoleport"]
    passwords = [value for key, value in entries if key.casefold() == "consolepassword"]
    if len(ports) != 1 or not re.fullmatch(r"[0-9]{1,5}", ports[0]) or not 1 <= int(ports[0]) <= 65535:
        raise ValueError("A single valid ConsolePort is required")
    if len(passwords) != 1:
        raise ValueError("A single ConsolePassword setting is required")
    port, password = int(ports[0]), passwords[0]
    warning = "Warning: a second RCON connection might disconnect a running launcher."
    print(f"{warning} Connecting in 5 seconds. Press Ctrl+C to abort.", flush=True)
    report.append(warning)
    time.sleep(5)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as connection:
        connection.settimeout(TIMEOUT)
        connection.connect(("127.0.0.1", port))
        connection.sendall(f"{password}\n".encode("utf-8"))
        commands = RCON_COMMANDS + (EXPLORE_COMMANDS if explore else ())
        for command in commands:
            with section(report, command):
                raw, status = send_command(connection, command)
                if status:
                    report.append(status)
                if raw:
                    reply_report(report, raw, password)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--path", type=Path, default=Path.cwd(), metavar="SERVER_DIR")
    parser.add_argument("--rcon", action="store_true", help="enable localhost RCON queries")
    parser.add_argument("--explore", action="store_true", help="try extra RCON command guesses")
    parser.add_argument("--out", type=Path, default=None, metavar="FILE")
    args = parser.parse_args()
    if args.explore and not args.rcon:
        parser.error("--explore requires --rcon")

    if args.out is None:
        args.out = Path(time.strftime("probe_report_%Y%m%d_%H%M%S.txt"))
    saved = args.path / "Astro" / "Saved"
    config = saved / "Config" / "WindowsServer"
    report = [f"Astroneer server probe | Server directory: {args.path.absolute()}"]
    entries = []
    try:
        with args.out.open("x", encoding="utf-8") as output:
            with section(report, "Settings"):
                entries = settings_report(report, config / "AstroServerSettings.ini", SERVER_SECTION)
            with section(report, "Settings / Engine port"):
                settings_report(report, config / "Engine.ini", "URL", only="port")
            with section(report, "Process"):
                process_report(report)
            with section(report, "Save files"):
                saves_report(report, saved / "SaveGames")
            with section(report, "Backups"):
                saves_report(report, saved / "Backup" / "SaveGames", backups=True)
            with section(report, "Logs"):
                logs_report(report, saved / "Logs")
            if args.rcon:
                with section(report, "RCON"):
                    try:
                        rcon_report(report, entries, args.explore)
                    except KeyboardInterrupt:
                        report.append("Aborted by user.")
            output.write("\n".join(report) + "\n")
    except OSError as exc:
        parser.exit(1, f"Could not write report: {exc}\n")
    print(f"Probe report written to {args.out} ({'RCON requested' if args.rcon else 'local only'}).")


if __name__ == "__main__":
    main()
