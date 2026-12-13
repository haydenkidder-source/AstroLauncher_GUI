# Testing AstroLauncher GUI (first test build)

## 0. Before you start
- Stop your current (stock) AstroLauncher and the Astroneer server. Two launchers can't share the server and ports.
- Back up `D:\AstroneerServer\Astro\Saved\SaveGames` (copy the folder somewhere) just in case.

## 1. Get the code
Download or `git clone` branch `claude/sleepy-shannon-zuxake` into a folder (not inside the server folder).

## 2. Run
Double-click `run_gui.bat`. The first run creates a `.venv` and installs packages (a few minutes, needs internet).
Then in the window: Console page -> Launch options -> Server path = `D:\AstroneerServer` -> press Start.
(The launcher reads/writes `Launcher.ini` in the server folder, the same one your stock launcher uses.)

## 3. What to check (tell me yes/no for each)
1. Console shows launcher output and the server reaches "Server ready!".
2. Overview shows: Running, players n/max, FPS, uptime, CPU/RAM; players table fills when someone joins.
3. Stop button: server saves and shuts down cleanly (console shows the shutdown; no orphan AstroServer.exe in Task Manager).
4. Restart button works end-to-end.
5. World page (if included in this build): "Refresh now" triggers a save and the numbers update; "Mark lag now" adds a dashed line.
6. Nothing crashes when you close the window while the server runs (server should stop too).

## If the install fails
If pip says `No matching distribution found for PySide6`, your Python is too new for it. Install Python 3.13 from python.org (keep "Add to PATH" ticked), delete the `.venv` folder, and run `run_gui.bat` again (it prefers 3.13/3.12/3.11 automatically).

## If something fails
Copy the console text and the last lines of the window, plus what you clicked, and send them over.
