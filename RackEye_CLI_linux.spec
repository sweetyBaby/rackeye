# -*- mode: python ; coding: utf-8 -*-
# CLI 打包配置：面向 Linux，无图形界面，包含中英文模块与 Playwright 浏览器

from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, collect_submodules, collect_all

try:
    repo_root = Path(__file__).resolve().parent
except Exception:
    repo_root = Path(".").resolve()

datas = [
    (str(repo_root / "voltage_cluster.py"), "."),
    (str(repo_root / "voltage_cluster_en.py"), "."),
    (str(repo_root / "efficiency_report.py"), "."),
    (str(repo_root / "bms_mod" / "dvdq_algo"), str(Path("bms_mod") / "dvdq_algo")),
    (str(repo_root / "bms_mod" / "dvdq_algo" / "dVdQ_SOC_lookup.csv"), str(Path("bms_mod") / "dvdq_algo")),
    # bilingual: ship English module for dual-en CLI output
    (str(repo_root / "bms_mod_en"), str(Path("bms_mod_en"))),
    (str(repo_root / "run_batch_gui_en.py"), "."),
    # bundled Playwright browsers (linux + windows) for offline PDF/PNG export
    (str(repo_root / "playwright-browsers"), "playwright-browsers"),
]

binaries = []
hiddenimports = []

datas += collect_data_files("matplotlib")
datas += collect_data_files("pandas")
datas += collect_data_files("tzdata")
hiddenimports += collect_submodules("matplotlib")

# Pack Playwright python modules and drivers
pw_all = collect_all("playwright")
datas += pw_all[0]
binaries += pw_all[1]
hiddenimports += pw_all[2]

# scikit-learn bundle
sk_all = collect_all("sklearn")
datas += sk_all[0]
binaries += sk_all[1]
hiddenimports += sk_all[2]

a = Analysis(
    ["run_batch_cli.py"],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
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
    name="RackEye_CLI",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
