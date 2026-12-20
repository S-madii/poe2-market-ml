# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec: PoE 2 Market & Farm Advisor (Linux + Windows release).

Builds an onedir bundle (not onefile) — see the note in
scripts/build_release.sh for why. All paths are relative to this spec
file, so the build works from any checkout location, on either
platform: Linux via ``make release`` (scripts/build_release.sh),
Windows via .github/workflows/release.yml
(``pyinstaller poe2-market-advisor.spec`` on windows-latest).
No .ico is bundled: the app draws its own icon at runtime into
cache/app_icon.png. console=False keeps the app double-clickable
with no terminal window on both platforms.
"""
import sys
from pathlib import Path

SPEC_DIR = Path(SPECPATH)  # injected by PyInstaller: dir containing this spec
sys.path.insert(0, str(SPEC_DIR / "src"))  # so collect_data_files finds the package

from PyInstaller.utils.hooks import collect_data_files, collect_submodules  # noqa: E402

block_cipher = None

a = Analysis(
    [str(SPEC_DIR / "src" / "poe2_market_ml" / "main.py")],
    pathex=[str(SPEC_DIR / "src"), str(SPEC_DIR / "scripts")],
    binaries=[],
    datas=collect_data_files("poe2_market_ml")
    + collect_data_files("certifi")
    + [
        # Belt and braces: the two data files the app reads via __file__
        # (act_mapper reads domain/drop_rules.json, widgets.py reads
        # ui/assets/*.svg). collect_data_files already covers them; the
        # explicit entries make the dependency visible here.
        (str(SPEC_DIR / "src" / "poe2_market_ml" / "domain" / "drop_rules.json"),
         "poe2_market_ml/domain"),
        (str(SPEC_DIR / "src" / "poe2_market_ml" / "ui" / "assets"),
         "poe2_market_ml/ui/assets"),
    ],
    hiddenimports=[
        # main.py does `sys.path.insert(0, APP_DIR / "scripts")` then
        # `import collector` (background collector install/status). The
        # scripts/ dir is not part of the package, so freeze the module
        # explicitly; its own sys.path insert of a missing src/ dir is
        # harmless under frozen mode.
        "collector",
        # sklearn -> scipy._lib._array_api imports
        # scipy._external.array_api_compat.numpy.* lazily (via importlib);
        # PyInstaller's static analysis misses e.g. .numpy.fft, so the
        # frozen app died at startup with
        # "No module named 'scipy._external.array_api_compat.numpy.fft'".
        # Collect the whole subpackage explicitly.
        *collect_submodules("scipy._external.array_api_compat"),
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="poe2-market-advisor",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,  # no terminal window: double-clickable desktop app
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="poe2-market-advisor",
)
