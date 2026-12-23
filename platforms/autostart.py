"""Cross-platform Start with Operating System management.

Windows: HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run registry key.
macOS:   ~/Library/LaunchAgents/com.sevenpercent.desktop.plist LaunchAgent file.
"""

from __future__ import annotations

import logging
import plistlib
import sys
from pathlib import Path

from config.constants import APP_IDENTIFIER, APP_NAME

logger = logging.getLogger("sevenpercent.autostart")

WINDOWS_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def _launch_command() -> list[str]:
    """Build the command line that relaunches 7 percent."""
    if getattr(sys, "frozen", False):
        return [sys.executable, "--minimized"]
    main_script = Path(__file__).resolve().parent.parent / "main.py"
    return [sys.executable, str(main_script), "--minimized"]


def build_macos_launch_agent_plist(program_args: list[str] | None = None) -> bytes:
    """Generate a valid macOS LaunchAgent property list payload."""
    args = program_args if program_args is not None else _launch_command()
    doc = {
        "Label": APP_IDENTIFIER,
        "ProgramArguments": args,
        "RunAtLoad": True,
        "KeepAlive": False,
        "ProcessType": "Interactive",
    }
    return plistlib.dumps(doc, fmt=plistlib.FMT_XML)


def _macos_plist_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{APP_IDENTIFIER}.plist"


def is_autostart_enabled() -> bool:
    if sys.platform == "win32":
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, WINDOWS_RUN_KEY, 0, winreg.KEY_READ) as key:
                winreg.QueryValueEx(key, APP_NAME)
                return True
        except OSError:
            return False
    if sys.platform == "darwin":
        return _macos_plist_path().is_file()
    return False


def set_autostart_enabled(enabled: bool) -> tuple[bool, str]:
    """Enable or disable launch-at-login. Returns (success, human message)."""
    if sys.platform == "win32":
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, WINDOWS_RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
                if enabled:
                    cmd = " ".join(f'"{part}"' if " " in part else part for part in _launch_command())
                    winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, cmd)
                    return True, "7 percent will start automatically when you sign in to Windows."
                try:
                    winreg.DeleteValue(key, APP_NAME)
                except FileNotFoundError:
                    pass
                return True, "Automatic startup disabled."
        except OSError as exc:
            logger.error("Failed updating Windows startup registry key: %s", exc)
            return False, f"Could not update Windows startup setting: {exc}"

    if sys.platform == "darwin":
        plist_path = _macos_plist_path()
        try:
            if enabled:
                plist_path.parent.mkdir(parents=True, exist_ok=True)
                plist_path.write_bytes(build_macos_launch_agent_plist())
                return True, "7 percent LaunchAgent created for automatic login startup."
            if plist_path.is_file():
                plist_path.unlink()
            return True, "Automatic startup disabled."
        except OSError as exc:
            logger.error("Failed updating macOS LaunchAgent: %s", exc)
            return False, f"Could not update macOS startup item: {exc}"

    return False, "Automatic startup integration is configured for Windows 10/11 and macOS."
