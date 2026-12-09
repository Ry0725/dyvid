# -*- coding: utf-8 -*-
# PyInstaller 鎵撳寘閰嶇疆锛氱敓鎴?dist/dyvid/dyvid.exe锛堝崟鐩綍锛屼究浜庝竴璧峰帇缂╋級
from pathlib import Path

from PyInstaller.utils.hooks import collect_all

HERE = Path(r"D:\Deepseek Harness\tools\dyvid")
datas = [
    (str(HERE / "dy.ico"), "."),
    (str(HERE / "config.example.json"), "."),
    (str(HERE / "README.md"), "."),
]
binaries = []
hidden = ["faster_whisper", "ctranslate2", "av", "onnxruntime", "playwright", "tokenizers", "PIL"]

for pkg in ("customtkinter",):
    d, b, h = collect_all(pkg)
    datas += d
    binaries += b
    hidden += h

a = Analysis(
    [str(HERE / "dyvid_app.py")],
    pathex=[str(HERE)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hidden,
    hookspath=[],
    runtime_hooks=[str(HERE / 'pyi_rth_stdio.py')],
    excludes=["tkinter.test", "test", "unittest", "pydoc_data"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="dyvid",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    icon=str(HERE / "dy.ico"),
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="dyvid",
)

