@echo off
rem Starts AstroLauncher GUI. First run creates a private Python environment (.venv) and installs dependencies.
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Creating Python environment, this only happens once...
    rem prefer a Python that PySide6 definitely supports, then fall back to the default
    py -3.13 -m venv .venv 2>nul || py -3.12 -m venv .venv 2>nul || py -3.11 -m venv .venv 2>nul || py -m venv .venv 2>nul || python -m venv .venv
    if errorlevel 1 (
        echo Could not create the environment. Is Python installed and on PATH?
        pause
        exit /b 1
    )
    ".venv\Scripts\python.exe" -m pip install --upgrade pip
    ".venv\Scripts\python.exe" -m pip install -r requirements-gui.txt
    if errorlevel 1 (
        echo Dependency install failed. Copy the messages above and send them over.
        pause
        exit /b 1
    )
)
".venv\Scripts\python.exe" AstroLauncherGUI.py %*
if errorlevel 1 pause
