"""Cross-platform application path resolution and logging configuration."""

from __future__ import annotations

import logging
import os
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from config.constants import APP_NAME


def get_app_data_dir() -> Path:
    """Return the OS-standard persistent local data directory for 7 percent."""
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
        if base:
            return Path(base) / APP_NAME
        return Path.home() / "AppData" / "Local" / APP_NAME
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / APP_NAME
    xdg = os.environ.get("XDG_DATA_HOME")
    if xdg:
        return Path(xdg) / APP_NAME.lower()
    return Path.home() / ".local" / "share" / APP_NAME.lower()


def get_log_dir() -> Path:
    """Return the OS-standard log directory for 7 percent."""
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Logs" / APP_NAME
    return get_app_data_dir() / "logs"


def get_database_path() -> Path:
    """Return the path to the local SQLite database file."""
    return get_app_data_dir() / "sevenpercent.db"


def get_backup_dir() -> Path:
    """Return the default backup directory."""
    return get_app_data_dir() / "backups"


def setup_logging(level: int = logging.INFO) -> logging.Logger:
    """Configure rotating file logging and stderr logging once."""
    root = logging.getLogger("sevenpercent")
    if root.handlers:
        return root

    root.setLevel(level)
    formatter = logging.Formatter(
        fmt="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    try:
        log_dir = get_log_dir()
        log_dir.mkdir(parents=True, exist_ok=True)
        log_file = log_dir / "sevenpercent.log"
        file_handler = RotatingFileHandler(
            log_file, maxBytes=2 * 1024 * 1024, backupCount=3, encoding="utf-8"
        )
        file_handler.setFormatter(formatter)
        file_handler.setLevel(level)
        root.addHandler(file_handler)
    except OSError:
        # Never block startup if log directory cannot be created.
        pass

    console_handler = logging.StreamHandler(sys.stderr)
    console_handler.setFormatter(formatter)
    console_handler.setLevel(level)
    root.addHandler(console_handler)

    return root
