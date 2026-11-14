# -*- mode: python ; coding: utf-8 -*-
# Run from the repo root: pyinstaller packaging/research_panel.spec
import sys
from pathlib import Path

from PyInstaller.utils.hooks import (
    collect_data_files,
    collect_dynamic_libs,
    collect_submodules,
)

ROOT = Path(SPECPATH).parent

datas = collect_data_files("akshare")
# AKShare imports py_mini_racer (V8): it needs its snapshot/ICU data and mini_racer.dll
datas += collect_data_files("py_mini_racer")
# Phase 5a: RapidOCR ships its own models/config inside the package; embedding model is bundled under models/
datas += collect_data_files("rapidocr_onnxruntime")
datas += collect_data_files("tokenizers")
datas += [(str(ROOT / "packaging" / "cache" / "models" / "bge-small-zh-v1.5"), "models/bge-small-zh-v1.5")]
datas += [(str(ROOT / "backend" / "panel" / "migrations"), "panel/migrations")]
datas += [(str(ROOT / "frontend" / "dist"), "web")]

# When the venv is based on an Anaconda Python, stdlib extension modules
# (_ctypes, _sqlite3, _bz2, _lzma, pyexpat, _ssl) depend on DLLs in
# <base>/Library/bin which PyInstaller cannot resolve; bundle them explicitly.
binaries = collect_dynamic_libs("py_mini_racer")
binaries += collect_dynamic_libs("onnxruntime")
_conda_bin = Path(sys.base_prefix) / "Library" / "bin"
if _conda_bin.is_dir():
    for _name in (
        "ffi.dll",
        "sqlite3.dll",
        "libbz2.dll",
        "liblzma.dll",
        "libexpat.dll",
        # _ssl.pyd and curl_cffi need OpenSSL; without these the frozen exe
        # fails with "DLL load failed while importing _ssl".
        "libssl-3-x64.dll",
        "libcrypto-3-x64.dll",
    ):
        if (_conda_bin / _name).is_file():
            binaries.append((str(_conda_bin / _name), "."))

hiddenimports = collect_submodules("uvicorn")
hiddenimports += [
    "webview.platforms.winforms",
    "webview.platforms.edgechromium",
    "pystray._win32",
    "keyring.backends.Windows",
    "multipart",
    "python_multipart",
]

a = Analysis(
    [str(ROOT / "desktop" / "launcher.py")],
    pathex=[str(ROOT), str(ROOT / "backend")],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)
# opencv's ffmpeg DLL is large and unused (no video)
a.binaries = [b for b in a.binaries if not Path(b[0]).name.lower().startswith("opencv_videoio_ffmpeg")]
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="ResearchPanel",
    debug=False,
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
    name="ResearchPanel",
)
