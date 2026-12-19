# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec：网络配置生成器（netcfg-gen）目录版打包。

用法：
    python -m PyInstaller netcfg-gen.spec --noconfirm --clean

产物：
    dist/netcfg-gen/netcfg-gen.exe  （目录版，绿色、不写注册表）
"""
from pathlib import Path

ROOT = Path(SPECPATH) if "SPECPATH" in globals() else Path(".").resolve()

datas = [
    # 骨架（生成 cfg 必须）
    (str(ROOT / "skeletons"), "skeletons"),
    # 空白模板（GUI 引导 / 校验用）
    (str(ROOT / "templates"), "templates"),
    # 窗口图标
    (str(ROOT / "gui" / "icon.ico"), "."),
]

excludes = [
    # 环境里装了但程序不用的重型库：不打进去，减小体积
    "numpy", "pandas", "matplotlib", "scipy", "PIL", "SymPy",
    "IPython", "jupyter", "pytest", "sqlalchemy",
]

a = Analysis(
    ["gui/app.py"],
    pathex=[str(ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=[
        "openpyxl",
        "openpyxl.cell._writer",
        "make_template",
    ],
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
    [],
    exclude_binaries=True,
    name="netcfg-gen",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    windowed=True,
    icon=str(ROOT / "gui" / "icon.ico"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="netcfg-gen",
)
