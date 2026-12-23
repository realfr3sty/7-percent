# Build 7 percent.exe on Windows 10/11 (PowerShell)
# Run this script ON Windows 10 or Windows 11 with Python 3.11+ installed.
$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RootDir = (Resolve-Path "$ScriptDir\..\..").Path

Set-Location $RootDir
Write-Host "Building 7 percent for Windows from: $RootDir"

if (-not (Test-Path "$RootDir\.venv")) {
    python -m venv "$RootDir\.venv"
}

& "$RootDir\.venv\Scripts\python.exe" -m pip install --upgrade pip
& "$RootDir\.venv\Scripts\python.exe" -m pip install -r "$RootDir\requirements-dev.txt"

# Ensure icon assets exist
& "$RootDir\.venv\Scripts\python.exe" "$RootDir\assets\generate_icons.py"

# Build via PyInstaller spec
& "$RootDir\.venv\Scripts\pyinstaller.exe" `
    --clean `
    --noconfirm `
    "$RootDir\packaging\windows\7Percent.spec"

Write-Host ""
Write-Host "Build complete! Output located at:"
Write-Host "  $RootDir\dist\7 percent\7 percent.exe"
