# 7 percent — Desktop Battery Monitor

7 percent is a local-first Python 3.11+ & PySide6 desktop application for **Windows 10/11** and **macOS** that monitors real computer battery status, records persistent history in SQLite, renders interactive PyQtGraph timelines, tracks charging/discharging sessions, computes analytics, and sends desktop threshold notifications.

7 percent is built **exclusively for computers**. It requires no account, no cloud service, no internet connection, no phone, and no external sensors/microcontrollers.

## Key Features

- **Real Hardware Monitoring (No Fabricated Metrics)**
  - **Windows 10/11**: Win32 `GetSystemPowerStatus` (`ctypes`), `psutil.sensors_battery()`, and PowerShell CIM queries against `root\wmi` (`BatteryStatus`, `BatteryStaticData`, `BatteryFullChargedCapacity`, `BatteryCycleCount`) and `Win32_Battery`.
  - **macOS**: `ioreg -r -c AppleSmartBattery -a` (parsed safely via `plistlib`), `pmset -g batt`, `system_profiler SPPowerDataType -json`, and `psutil`.
  - **Linux (dev/testing)**: `/sys/class/power_supply` sysfs + `psutil`.
  - Unavailable measurements remain `None` internally and display as **Unavailable** in the UI.
- **Premium macOS-Inspired Desktop UI (PySide6)**
  - Dark default theme, Light mode, and Automatic OS-matching theme.
  - Customizable accent colors (System Blue, Emerald, Indigo, Amber, Graphite, Rose).
  - Smooth animated battery capsule and progress bar (`QPainter` + `QPropertyAnimation`).
- **Interactive Battery History Graph (PyQtGraph)**
  - Local date/time X-axis (`DateAxisItem`), 0–100% Y-axis.
  - Hover crosshair with exact timestamp, percentage, status, and OS wattage (when exposed).
  - Mouse scroll zoom, drag pan, Reset Zoom button, charging/discharging shaded regions, optional smoothed curve & marker points.
  - Range filters: `1H`, `6H`, `12H`, `24H`, `7D`, `30D`, `All`, and `Custom` date range.
  - Honest empty state when no history exists yet.
- **Charging & Discharging Sessions**
  - Automatic session detection across samples, sleep/wake gap closure, and restart recovery.
  - Clearly distinguishes calculated `%/hr` speed from actual OS electrical power (`W`).
  - Interactive session inspector graph per row.
- **Analytics & Data Management**
  - Average daily battery level, charging/discharging time per day, average rates, and weekly/monthly comparisons.
  - SQLite WAL database with automatic versioned migrations, integrity checks, retention pruning, duplicate suppression on restarts, CSV/JSON export, online backup/restore, and clear-history confirmation.
- **Desktop Notifications & Tray**
  - Configurable alerts for 20%, 10%, 80%, 100%, charger connected, and charger disconnected.
  - Hysteresis & deduplication prevent repeated spam.
  - Minimize to system tray + optional Launch at Login (Windows Registry / macOS LaunchAgent).

## Architecture

```text
7 percent/
  main.py                  # Entry point, single-instance lock, Qt bootstrap
  requirements.txt         # Runtime dependencies (PySide6, pyqtgraph, psutil)
  requirements-dev.txt     # Packaging & test dependencies
  config/                  # Constants, OS paths, logging, SettingsManager
  models/                  # BatteryReading, BatteryStatus, BatterySession, QuickStats
  platforms/               # OS hardware abstraction (named plural to avoid shadowing stdlib `platform`)
    windows_provider.py    # Win32 + CIM/WMI + psutil
    macos_provider.py      # AppleSmartBattery ioreg + pmset + system_profiler + psutil
    linux_provider.py      # Linux sysfs + psutil
    factory.py             # OS auto-detection
    autostart.py           # Windows Run key / macOS LaunchAgent plist
  database/                # SQLite connection (WAL), migrations, repository, CSV/JSON export, backup/restore
  monitoring/              # SessionTracker state machine + QThread BatteryMonitorWorker
  analytics/               # Quick stats, daily rollups, period comparisons
  notifications/           # NotificationEvaluator with hysteresis & deduplication
  ui/
    main_window.py         # Main window, system tray, theme switching, graceful shutdown
    pages/                 # Dashboard, History, Charging, Discharging, Analytics, Settings, About
    widgets/               # Sidebar, AnimatedBatteryGauge, BatteryChart, BarChart, StatCard, EmptyState, Toast
    styles/                # Theme palettes, QSS stylesheet builder, SVG icon generator
  assets/                  # SVG master icon, generated PNG set, sevenpercent.ico
  packaging/
    windows/               # PyInstaller .spec, version_info.txt, build_windows.ps1 / .bat
    macos/                 # PyInstaller .spec, Info.plist.template, entitlements.plist, build_macos.sh
  tests/                   # Automated unittest suite
```

## Running From Source

```bash
python3 -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python main.py
```

Optional flags:
- `--minimized`: start hidden to the system tray.
- `--debug`: enable verbose debug logs.

## Running Automated Tests

```bash
python3 -m unittest discover -s tests -v
```

## Packaging for Windows 10/11 (`.exe`)

**Must be run natively on Windows 10 or Windows 11.** A macOS or Linux build cannot produce a working Windows executable.

```powershell
.\packaging\windows\build_windows.ps1
```

Output: `dist\7 percent\7 percent.exe` (with bundled assets, icon, and PE version metadata).

## Packaging for macOS (`.app` and `.dmg`)

**Must be run natively on macOS.** A Windows or Linux build cannot produce a working macOS `.app` or `.dmg`.

```bash
chmod +x packaging/macos/build_macos.sh
./packaging/macos/build_macos.sh
```

Output:
- `dist/7 percent.app`
- `dist/7-percent-1.0.0.dmg`

For distribution outside the Mac App Store, pass your Developer ID certificate:

```bash
SIGN_IDENTITY="Developer ID Application: Your Name (TEAMID)" ./packaging/macos/build_macos.sh
```

Then submit and staple the DMG with `xcrun notarytool` and `xcrun stapler`.

## Verification Status & Untested Environments

The core pure-Python layers (`config`, `models`, `database`, `monitoring.session_tracker`, `analytics`, `notifications`, `platforms` parsers, and `autostart` plist builder) plus full syntax compilation across all modules (`py_compile`) can be verified directly via Python 3.11 on Linux.

What remains **untested** unless executed on native target hardware:
- Live Windows 10/11 `GetSystemPowerStatus`, `root\wmi` CIM queries, Windows Registry autostart, and PyInstaller `.exe` packaging.
- Live macOS `ioreg AppleSmartBattery`, `pmset`, `system_profiler`, LaunchAgent startup, `iconutil`, code signing, notarization, and `.dmg` packaging.
- Live PySide6 / PyQtGraph GUI rendering, animation smoothness, and tray notifications on desktop displays (requires `PySide6` & `pyqtgraph` installed in a graphical session).
