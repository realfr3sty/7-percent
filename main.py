"""7 percent — Desktop Battery Monitoring Application entry point.

Supported target platforms: Windows 10/11 (.exe) and macOS (.app / .dmg).
Stores all battery readings and sessions locally in SQLite. Requires no internet
connection, account, phone, or external hardware.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys


def _run_iops_probe_cli() -> int:
    """Isolated main-thread helper for macOS IOKit accessory batteries (no Qt loaded)."""
    try:
        from platforms.macos_bluetooth import probe_iops_accessory_descriptions

        descriptions = probe_iops_accessory_descriptions()
        sys.stdout.write(json.dumps(descriptions) + "\n")
        sys.stdout.flush()
        return 0
    except Exception:
        return 1


def _run_iops_probe_server_cli() -> int:
    """Persistent headless JSON-lines server for macOS IOKit accessory batteries.

    Started once before 7 percent enters Full Screen and exits immediately on EOF
    when 7 percent closes, so polling every 5 seconds never spawns Python.app or
    steals focus/Spaces on macOS.
    """
    try:
        from platforms.macos_bluetooth import probe_iops_accessory_descriptions

        while True:
            line = sys.stdin.readline()
            if not line:
                break
            cmd = line.strip().lower()
            if cmd in ("quit", "exit"):
                break
            try:
                descriptions = probe_iops_accessory_descriptions()
            except Exception:
                descriptions = []
            sys.stdout.write(json.dumps(descriptions) + "\n")
            sys.stdout.flush()
        return 0
    except Exception:
        return 1


def parse_args(argv: list[str]) -> argparse.Namespace:
    from config.constants import APP_NAME

    parser = argparse.ArgumentParser(description=f"{APP_NAME} — Desktop Battery Monitor")
    parser.add_argument("--minimized", action="store_true", help="Start minimized to the system tray.")
    parser.add_argument("--debug", action="store_true", help="Enable verbose debug logging.")
    parser.add_argument(
        "--probe-iops-accessories",
        action="store_true",
        help=argparse.SUPPRESS,
    )
    parser.add_argument(
        "--probe-iops-server",
        action="store_true",
        help=argparse.SUPPRESS,
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    raw_argv = sys.argv[1:] if argv is None else argv
    if "--probe-iops-server" in raw_argv:
        return _run_iops_probe_server_cli()
    if "--probe-iops-accessories" in raw_argv:
        return _run_iops_probe_cli()

    from PySide6.QtCore import QLockFile, Qt
    from PySide6.QtWidgets import QApplication, QMessageBox

    from config.constants import APP_IDENTIFIER, APP_NAME, APP_VERSION
    from config.logging_config import get_app_data_dir, get_database_path, setup_logging
    from config.settings import SettingsManager
    from database.connection import DatabaseManager
    from database.migrations import run_migrations
    from database.repository import BatteryRepository
    from platforms.factory import create_battery_provider
    from ui.main_window import MainWindow

    args = parse_args(raw_argv)
    setup_logging(logging.DEBUG if args.debug else logging.INFO)
    logger = logging.getLogger("sevenpercent.main")
    logger.info("Starting %s v%s on %s", APP_NAME, APP_VERSION, sys.platform)

    # Pre-launch the single headless macOS IOKit helper before Qt creates/shows the
    # window so entering Full Screen never triggers repeated Python.app activations.
    stop_iops_helper = None
    if sys.platform == "darwin":
        try:
            from platforms.macos_bluetooth import start_iops_probe_server, stop_iops_probe_server

            stop_iops_helper = stop_iops_probe_server
            start_iops_probe_server()
        except Exception as exc:
            logger.debug("Pre-starting IOKit helper skipped: %s", exc)

    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(APP_VERSION)
    app.setOrganizationDomain(APP_IDENTIFIER)
    app.setQuitOnLastWindowClosed(False)

    # Single-instance guard prevents duplicate SQLite polling processes
    data_dir = get_app_data_dir()
    data_dir.mkdir(parents=True, exist_ok=True)
    lock_file = QLockFile(str(data_dir / "sevenpercent.lock"))
    lock_file.setStaleLockTime(0)
    if not lock_file.tryLock(100):
        if stop_iops_helper is not None:
            stop_iops_helper()
        QMessageBox.information(
            None,
            APP_NAME,
            f"{APP_NAME} is already running. Check your system tray or taskbar.",
        )
        return 0

    try:
        db_path = get_database_path()
        db = DatabaseManager(db_path)
        run_migrations(db)
        ok, integrity_msg = db.check_integrity()
        if not ok:
            logger.error("SQLite integrity check warning: %s", integrity_msg)

        repo = BatteryRepository(db)
        settings = SettingsManager(repo)
        provider = create_battery_provider()
        capabilities = provider.get_capabilities()

        window = MainWindow(
            provider=provider,
            db=db,
            repository=repo,
            settings=settings,
            capabilities=capabilities,
            start_minimized=args.minimized,
        )
        if not (args.minimized and window.isHidden()):
            window.show()

        exit_code = app.exec()
        logger.info("%s exited cleanly with code %d", APP_NAME, exit_code)
        return exit_code
    except Exception as exc:
        logger.exception("Fatal startup error: %s", exc)
        QMessageBox.critical(None, f"{APP_NAME} Startup Error", str(exc))
        return 1
    finally:
        if stop_iops_helper is not None:
            stop_iops_helper()
        lock_file.unlock()


if __name__ == "__main__":
    raise SystemExit(main())
