@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
    echo [VibeDisc] .venv bulunamadi. Kurulum baslatiliyor...
    python -m venv .venv
    ".venv\Scripts\pip.exe" install -r requirements.txt
)
start "" /B ".venv\Scripts\pythonw.exe" desktop_widget.py
