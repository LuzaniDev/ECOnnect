# -*- mode: python ; coding: utf-8 -*-
import os

BUILD_MODE = os.environ.get("BUILD_MODE", "onefile")

datas = []
binaries = []
hiddenimports = [
    'fdb',
    'fitz', 'pymupdf',
    'watchdog',
]

excludes = [
    'matplotlib', 'scipy', 'pandas', 'sklearn', 'tkinter',
    'PySide6', 'shiboken6',
    'numpy', 'PIL', 'lxml', 'cryptography',
    'uvicorn', 'fastapi', 'httpx', 'certifi', 'charset_normalizer',
    'jose', 'python_jose',
    'sqlalchemy', 'pydantic', 'passlib', 'bcrypt',
    'asyncpg',
]

a = Analysis(
    ['watcher\\main.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='ECOnnectWatcher',
    icon='frontend/assets/app_icon.ico',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

if BUILD_MODE == "onedir":
    COLLECT(exe, a.binaries, a.datas,
            strip=False,
            upx=False,
            upx_exclude=[],
            name='ECOnnectWatcher')
