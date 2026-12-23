@echo off
REM Build 7 percent.exe on Windows 10/11 (Command Prompt)
setlocal enabledelayedexpansion

cd /d "%~dp0\..\.."
echo Building 7 percent for Windows...

if not exist .venv (
    python -m venv .venv
)

call .venv\Scripts\activate.bat
python -m pip install --upgrade pip
python -m pip install -r requirements-dev.txt
python assets\generate_icons.py
pyinstaller --clean --noconfirm "packaging\windows\7Percent.spec"

echo.
echo Build finished: dist\7 percent\7 percent.exe
endlocal
