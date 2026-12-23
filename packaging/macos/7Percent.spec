# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller specification file for 7 percent.app on macOS."""

from pathlib import Path

ROOT = Path(SPECPATH).resolve().parent.parent
ICNS_PATH = ROOT / "assets" / "7 percent.icns"

a = Analysis(
    [str(ROOT / "main.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=[
        (str(ROOT / "assets"), "assets"),
    ],
    hiddenimports=[
        "PySide6.QtSvg",
        "PySide6.QtCore",
        "PySide6.QtGui",
        "PySide6.QtWidgets",
        "pyqtgraph",
        "psutil",
        "sqlite3",
        "plistlib",
        "platforms.macos_provider",
        "platforms.macos_bluetooth",
        "platforms.autostart",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "scipy", "pandas", "PyQt5", "PyQt6"],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="7 percent",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="7 percent",
)

app = BUNDLE(
    coll,
    name="7 percent.app",
    icon=str(ICNS_PATH) if ICNS_PATH.exists() else None,
    bundle_identifier="com.sevenpercent.desktop",
    info_plist={
        "CFBundleDisplayName": "7 percent",
        "CFBundleName": "7 percent",
        "CFBundleShortVersionString": "1.0.0",
        "CFBundleVersion": "1.0.0",
        "LSMinimumSystemVersion": "12.0",
        "NSHighResolutionCapable": True,
        "LSApplicationCategoryType": "public.app-category.utilities",
        "NSRequiresAquaSystemAppearance": False,
    },
)
