# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files
from PyInstaller.utils.hooks import collect_submodules
from PyInstaller.utils.hooks import collect_all

try:
    repo_root = Path(__file__).resolve().parent
except Exception:
    repo_root = Path(".").resolve()
datas = [
    (str(repo_root / 'voltage_cluster.py'), '.'),
    (str(repo_root / 'efficiency_report.py'), '.'),
    (str(repo_root / 'bms_mod' / 'dvdq_algo'), str(Path('bms_mod') / 'dvdq_algo')),
    (str(repo_root / 'bms_mod' / 'dvdq_algo'), 'dvdqAlgo'),
    (str(repo_root / 'bms_mod' / 'dvdq_algo' / 'dVdQ_SOC_lookup.csv'), str(Path('bms_mod') / 'dvdq_algo')),
    # bilingual bundle: ship English GUI and modules
    (str(repo_root / 'run_batch_gui_en.py'), '.'),
    (str(repo_root / 'voltage_cluster_en.py'), '.'),
    (str(repo_root / 'bms_mod_en'), str(Path('bms_mod_en'))),
    # bundled Playwright browser for offline PDF/PNG export
    (str(repo_root / "playwright-browsers"), "playwright-browsers"),
]
binaries = []
# include English GUI module so we can import it in-process when exe is missing
hiddenimports = ['tkinterdnd2', 'efficiency_report', 'run_batch_gui_en']
datas += collect_data_files('matplotlib')
datas += collect_data_files('pandas')
datas += collect_data_files('tzdata')
hiddenimports += collect_submodules('matplotlib')
# Ensure Playwright python modules and driver get packaged for PDF/PNG export
pw_all = collect_all('playwright')
datas += pw_all[0]; binaries += pw_all[1]; hiddenimports += pw_all[2]
tmp_ret = collect_all('sklearn')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]

a = Analysis(
    ['run_batch_gui.py'],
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
    name='RackEye',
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
    icon=str(repo_root / 'monster_icon_nobg.ico'),
)
