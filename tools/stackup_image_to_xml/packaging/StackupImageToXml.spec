# -*- mode: python ; coding: utf-8 -*-
# Developer: Yetaikunle
"""Bundle the picture -> XML utility as a onedir app.

The stackup XML writer is copied into a ``builder`` folder and loaded at
runtime, so this tool always ships exactly the same XML format as the main
HFSS_Stackup_Builder tool.
"""

import os

datas = [
    ('../../../HFSS_Stackup_Builder/stackup_xml.py', 'builder'),
]
binaries = []
# stackup_xml.py travels as a plain file, so PyInstaller never walks its
# imports: list them explicitly or the frozen app fails on xml.etree.
hiddenimports = [
    'xml',
    'xml.etree',
    'xml.etree.ElementTree',
    'xml.sax',
    'xml.sax.saxutils',
    'xml.parsers',
    'xml.parsers.expat',
]


a = Analysis(
    ['../stackup_image_to_xml.py'],
    pathex=['..', '../../../HFSS_Stackup_Builder'],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['pyaedt', 'ansys', 'matplotlib', 'scipy', 'pandas'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='StackupImageToXml',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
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
    upx=True,
    upx_exclude=[],
    name='StackupImageToXml',
)
