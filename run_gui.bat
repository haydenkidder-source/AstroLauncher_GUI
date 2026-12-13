@echo off
rem Starts AstroLauncher GUI. First run creates a private Python environment (.venv) and installs dependencies.
rem The dependencies are reinstalled whenever requirements-gui.txt changes or an earlier install did not finish.
cd /d "%~dp0"
set "VENV_PY=.venv\Scripts\python.exe"
set "STAMP=.venv\requirements-gui.installed"

if not exist "%VENV_PY%" (
    echo Creating Python environment, this only happens once...
    rem prefer a Python that PySide6 definitely supports, then fall back to the default
    py -3.13 -m venv .venv 2>nul || py -3.12 -m venv .venv 2>nul || py -3.11 -m venv .venv 2>nul || py -m venv .venv 2>nul || python -m venv .venv
)
if not exist "%VENV_PY%" (
    echo Could not create the environment. Is Python installed and on PATH?
    pause
    exit /b 1
)

fc /b requirements-gui.txt "%STAMP%" >nul 2>&1
if errorlevel 1 (
    echo Installing dependencies, this can take a few minutes...
    "%VENV_PY%" -m ensurepip --upgrade >nul 2>&1
    "%VENV_PY%" -m pip install --upgrade pip
    "%VENV_PY%" -m pip install -r requirements-gui.txt
    if errorlevel 1 (
        echo Dependency install failed. Copy the messages above and send them over.
        pause
        exit /b 1
    )
    copy /y requirements-gui.txt "%STAMP%" >nul
)

"%VENV_PY%" AstroLauncherGUI.py %*
if errorlevel 1 pause
