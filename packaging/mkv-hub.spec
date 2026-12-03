# -*- mode: python ; coding: utf-8 -*-

from pathlib import Path
from PyInstaller.utils.hooks import collect_submodules

ROOT = Path(SPECPATH).resolve().parent
SRC_DIR = ROOT / "src"
ENTRY_SCRIPT = SRC_DIR / "mkv_hub" / "ui_app" / "main.py"
STATIC_DIR = SRC_DIR / "mkv_hub" / "ui_app" / "static"

hidden_imports = [
    *collect_submodules("mkv_hub"),
    *collect_submodules("webview"),
]

datas = []
if STATIC_DIR.exists():
    datas.append((str(STATIC_DIR), "mkv_hub/ui_app/static"))

a = Analysis(
    [str(ENTRY_SCRIPT)],
    pathex=[str(SRC_DIR)],
    binaries=[],
    datas=datas,
    hiddenimports=hidden_imports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="mkv-hub",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="mkv-hub",
)