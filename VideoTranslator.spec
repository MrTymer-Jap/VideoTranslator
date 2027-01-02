# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for VideoTranslator (single-file exe)."""

import os
from pathlib import Path

from PyInstaller.utils.hooks import collect_all

# Packages that ship data files / native libraries and need explicit collection.
PACKAGES = [
    "faster_whisper",
    "ctranslate2",
    "av",
    "onnxruntime",
    "tokenizers",
    "huggingface_hub",
    "hf_xet",
    "fugashi",
    "unidic_lite",
    "imageio_ffmpeg",
    "customtkinter",
    "darkdetect",
]

datas = []
binaries = []
hiddenimports = []
for package in PACKAGES:
    pkg_datas, pkg_binaries, pkg_hidden = collect_all(package)
    datas.extend(pkg_datas)
    binaries.extend(pkg_binaries)
    hiddenimports.extend(pkg_hidden)

# Offline dictionaries: curated list, JMdict (RU), Warodai and Kolobok.
datas.append(("dict/ja_en_mini.json", "dict"))
datas.append(("dict/jmdict_ru_common.json", "dict"))
datas.append(("dict/warodai_txt.zip", "dict"))
datas.append(("dict/kolobok_ru_index.json.gz", "dict"))
for _path in sorted(Path("dict").glob("lang_*_ru.json.gz")):
    datas.append((str(_path), "dict"))
for _path in sorted(Path("dict").glob("phrases_*_ru.json.gz")):
    datas.append((str(_path), "dict"))
datas.append(("dict/custom_glossary.json", "dict"))
datas.append(("dict/spell_ignore.txt", "dict"))

hiddenimports.extend(
    [
        "tkinter",
        "core.audio",
        "core.dictionary",
        "core.glossary",
        "core.kolobok",
        "core.multidict",
        "core.phrasetm",
        "core.pipeline",
        "core.spellcheck",
        "core.subtitles",
        "core.transcribe",
        "core.translate",
        "core.warodai",
    ]
)

a = Analysis(
    ["app.py"],
    pathex=[os.path.abspath(".")],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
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
    a.binaries,
    a.datas,
    [],
    name="VideoTranslator",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
