"""Bridge to the main tool's stackup XML writer.

The main tool owns the XML format, so this small utility only locates that
source tree and re-exports what it needs.  Order of search:

1. ``$STACKUP_BUILDER_DIR``
2. ``../../HFSS_Stackup_Builder`` relative to this file (repo layout)
3. the folder next to the frozen exe, and the PyInstaller bundle directory

Developer: Yetaikunle
Copyright © 2026 Yetaikunle. All rights reserved.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path


def _candidates() -> list[Path]:
    found: list[Path] = []
    override = os.environ.get("STACKUP_BUILDER_DIR", "").strip()
    if override:
        found.append(Path(override))
    here = Path(__file__).resolve().parent
    found.append(here.parent.parent / "HFSS_Stackup_Builder")
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        found.extend([exe_dir / "builder", exe_dir])
        bundle = getattr(sys, "_MEIPASS", "")
        if bundle:
            found.append(Path(bundle) / "builder")
    return found


def source_dir() -> Path:
    for candidate in _candidates():
        if (candidate / "stackup_xml.py").is_file():
            return candidate
    raise RuntimeError(
        "找不到 stackup_xml.py：请把本工具放在 HFSS_Stackup_Builder 同级，"
        "或设置环境变量 STACKUP_BUILDER_DIR 指向主程序源码目录。"
    )


_DIR = source_dir()
if str(_DIR) not in sys.path:
    sys.path.insert(0, str(_DIR))

from stackup_xml import (  # noqa: E402
    layers_from_xml, length_mm, stackup_to_xml, write_stackup_xml,
)

__all__ = [
    "layers_from_xml", "length_mm", "stackup_to_xml", "write_stackup_xml",
    "source_dir",
]
