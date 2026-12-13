"""Deterministic fixture data for the window mockups."""

from AstroLauncherGUI import ansi_to_html
from astro_gui.api_client import PlayerInfo, ServerSnapshot
from astro_gui.procstats import ProcessStats


RUNNING = ServerSnapshot(
    reachable=True,
    launcher_status="ready",
    rcon_ready=True,
    server_version="1.2.x",
    has_update=True,
    server_name="Demo Server",
    owner_name="Nova",
    public_port=8777,
    max_players=8,
    players_in_game=3,
    players_known=4,
    max_framerate=60,
    avg_fps=58,
    seconds_in_game=93784,
    save_name="MY BASE",
    build="1.2.x",
    has_password=True,
    whitelist_enforced=False,
    creative_mode=False,
    players=[
        PlayerInfo("demo-nova", "Nova", "Owner", False),
        PlayerInfo("demo-orbit", "Orbit", "Admin", True),
        PlayerInfo("demo-vela", "Vela", "Whitelisted", True),
        PlayerInfo("demo-kepler", "Kepler", "Pending", True),
    ],
)
RUNNING_PROCESS = ProcessStats(
    cpu_percent=12.4, rss_mb=2300, num_threads=42, pids=(4200,), uptime_s=93784,
)
STOPPED = ServerSnapshot(
    reachable=False, error="Connection refused", launcher_status="off",
)
STOPPED_PROCESS = None


# AstroLogging's time and level format, with amber for mockup warnings.
LOG_COLORS = {"INFO": 32, "WARNING": 33, "CHAT": 36}


def _log(timestamp, level, message):
    return f"\x1b[90m{timestamp}\x1b[0m - \x1b[{LOG_COLORS[level]}m{level:<6}\x1b[0m {message}"


RUNNING_LOG = tuple(_log(*entry) for entry in (
    ("11:59:50", "INFO", "AstroLauncher starting."),
    ("11:59:50", "INFO", "Loaded launcher settings."),
    ("11:59:51", "INFO", "Checking dedicated server files."),
    ("11:59:51", "INFO", "Installed server build: 1.2.x"),
    ("11:59:52", "INFO", "Starting Server process"),
    ("11:59:52", "INFO", "Using save MY BASE."),
    ("11:59:53", "INFO", "Waiting for server registration."),
    ("11:59:58", "INFO", "Connected to server RCON."),
    ("12:00:01", "INFO", "Server ready! Took 8.2 seconds to register."),
    ("12:00:01", "INFO", "Demo Server listening on UDP port 8777."),
    ("12:01:04", "INFO", "Nova joined the server."),
    ("12:01:08", "CHAT", "Nova: Opening the gate by the landing pad."),
    ("12:02:20", "INFO", "Orbit joined the server."),
    ("12:02:34", "CHAT", "Orbit: I brought extra oxygen filters."),
    ("12:03:10", "INFO", "Vela joined the server."),
    ("12:03:27", "CHAT", "Vela: I will set up the research chamber."),
    ("12:04:00", "INFO", "Autosave completed for MY BASE."),
    ("12:04:48", "CHAT", "Nova: Resin is on the platform by the printer."),
    ("12:06:31", "INFO", "Kepler joined the server."),
    ("12:06:45", "CHAT", "Kepler: Anyone heading to the caves?"),
    ("12:07:02", "CHAT", "Orbit: Meet at the shuttle in two minutes."),
    ("12:09:00", "INFO", "Autosave completed for MY BASE."),
    ("12:10:16", "CHAT", "Vela: The chamber has power now."),
    ("12:12:44", "INFO", "Nova left the server."),
    ("12:13:01", "INFO", "3 of 8 players in game."),
    ("12:14:00", "INFO", "Autosave completed for MY BASE."),
    ("12:16:32", "CHAT", "Kepler: Dropped some quartz by the beacon."),
    ("12:18:26", "INFO", "Refreshed server stats over RCON."),
    ("12:19:00", "INFO", "Autosave completed for MY BASE."),
    ("12:20:18", "WARNING", "RCON response delayed; retrying."),
    ("12:20:19", "INFO", "RCON connection recovered."),
    ("12:21:07", "CHAT", "Orbit: The rover is fully charged."),
    ("12:22:44", "CHAT", "Vela: Bringing back two research samples."),
    ("12:24:00", "INFO", "Autosave completed for MY BASE."),
    ("12:25:13", "CHAT", "Kepler: Park the rover near the blue beacon."),
    ("12:26:48", "INFO", "A dedicated server update is available."),
    ("12:27:30", "INFO", "Dedicated server build: 1.2.x"),
    ("12:28:02", "CHAT", "Orbit: Back at base."),
    ("12:29:00", "INFO", "Autosave completed for MY BASE."),
    ("12:29:08", "INFO", "3 of 8 players in game."),
))

STOPPED_LOG = RUNNING_LOG + tuple(_log(*entry) for entry in (
    ("12:30:04", "CHAT", "Vela: Thanks for the run, everyone."),
    ("12:30:12", "INFO", "Vela left the server."),
    ("12:30:16", "INFO", "Kepler left the server."),
    ("12:30:21", "INFO", "Orbit left the server."),
    ("12:30:26", "INFO", "Kill Server: Saving MY BASE."),
    ("12:30:27", "INFO", "Dedicated server process exited."),
    ("12:30:28", "WARNING", "Launcher API unreachable: connection refused."),
))
