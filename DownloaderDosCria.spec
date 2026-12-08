# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_all

yt_datas, yt_bins, yt_hidden = collect_all('yt_dlp')


a = Analysis(
    ['DownloaderDosCria.py'],
    pathex=[],
    binaries=yt_bins,
    datas=[('Downloads.ico', '.')] + yt_datas,
    hiddenimports=yt_hidden,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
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
    name='DownloaderDosCria',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon='Downloads.ico',
)
