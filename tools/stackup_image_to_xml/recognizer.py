"""Turn a stackup-table picture (or pasted table text) into stackup rows.

Two independent front ends feed the same row model:

* ``recognize_image`` sends the picture to an OpenAI-compatible vision endpoint
  and asks for strict JSON back.
* ``rows_from_table_text`` parses tab-separated text copied straight out of the
  spreadsheet or PDF the table came from, which needs no network at all.

Developer: Yetaikunle
Copyright © 2026 Yetaikunle. All rights reserved.
"""

from __future__ import annotations

import base64
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

COPPER = "copper"
PREPREG = "pp"
CORE = "core"
KINDS = (COPPER, PREPREG, CORE)

DEFAULT_BASE_URL = "https://ark.cn-beijing.volces.com/api/v3"
DEFAULT_TIMEOUT = 120

VISION_PROMPT = """这是一张 PCB 板厂的层叠结构表。请把它读成严格的 JSON 数组，不要输出任何解释、Markdown 或注释。

每行一个对象，字段：
- "name": 层名。铜层用表里 LAYER 列的名字（如 "L1"、"TOP"、"BOTTOM"）。介质层用 LAYER DETAIL 里的材料描述（如 "PP 1078 RC71"、"CORE"）。阻焊层写 "SM_TOP" / "SM_BOTTOM"。
- "type": "copper" 表示铜层，"dielectric" 表示介质或阻焊层。
- "thickness_um": 厚度数值，单位微米，只写数字。优先取 "Typical THK" 列；该列没有数值时才取 "THK" 列里的数字（例如 "min20um" 取 20，"58+/-18um" 取 58）。阻焊层通常 25。
- "material": 介质层的材料名（如 "PP 1035 RC75"、"CORE"），铜层留空字符串。
- "dk": 介电常数，没有就填 null。
- "df": 损耗角正切，没有就填 null。
- "copper_type": 铜层写的铜箔类型（如 "HVLP"、"RTF"），介质层留空字符串。

要求：
1. 按表格从上到下的顺序输出，包含顶部和底部的阻焊层。
2. 表里如果 THK 列和 Typical THK 列冲突（例如 THK 写 360 但 Typical 写 82），以 Typical THK 为准。
3. 不要臆造表格里没有的层。
4. 只输出 JSON 数组本身。"""


@dataclass
class VisionConfig:
    """Where the picture gets recognised."""

    base_url: str = DEFAULT_BASE_URL
    api_key: str = ""
    model: str = ""
    timeout: int = DEFAULT_TIMEOUT

    @property
    def endpoint(self) -> str:
        base = self.base_url.rstrip("/")
        if base.endswith("/chat/completions"):
            return base
        return f"{base}/chat/completions"

    @property
    def ready(self) -> bool:
        return bool(self.api_key.strip() and self.model.strip())


@dataclass
class SimpleLayer:
    """Field-compatible with the builder's ``Layer``, without the pyaedt import."""

    name: str
    kind: str
    thickness: str
    dk: float | None = None
    df: float | None = None
    material_name: str = ""
    copper_type: str = ""
    role: str = "ground"

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "kind": self.kind,
            "thickness": self.thickness,
            "dk": self.dk,
            "df": self.df,
            "material_name": self.material_name,
            "copper_type": self.copper_type,
            "role": self.role,
        }


@dataclass
class RawRow:
    """One recognised line, before it becomes a :class:`Layer`."""

    name: str
    kind: str
    thickness_um: float
    material: str = ""
    dk: float | None = None
    df: float | None = None
    copper_type: str = ""

    def normalised(self, index: int) -> "RawRow":
        kind = self.kind if self.kind in KINDS else (
            COPPER if self.material.strip().upper() == "COPPER" else PREPREG
        )
        name = self.name.strip() or (f"L{index + 1}" if kind == COPPER else f"PP_{index + 1}")
        return RawRow(
            name=name,
            kind=kind,
            thickness_um=max(0.0, float(self.thickness_um)),
            material=self.material.strip(),
            dk=self.dk,
            df=self.df,
            copper_type=self.copper_type.strip(),
        )


# --------------------------------------------------------------------------- #
# thickness text
# --------------------------------------------------------------------------- #

_NUMBER = re.compile(r"-?\d+(?:\.\d+)?")


def thickness_um(text: object) -> float | None:
    """Read one thickness cell, preferring a plain µm number.

    ``"58+/-18µm"`` -> 58, ``"min20um"`` -> 20, ``"1.2 mil"`` -> 30.48,
    ``"1/3oz+plating"`` -> 11.6 (foil weight, 1 oz ~ 34.8 µm).
    """
    if isinstance(text, (int, float)):
        return float(text)
    raw = str(text or "").strip().lower().replace("μ", "u").replace("µ", "u")
    if not raw:
        return None
    if "oz" in raw and "plating" not in raw:
        weight_text = raw.split("oz")[0].strip()
        fraction = re.fullmatch(r"(\d+(?:\.\d+)?)\s*/\s*(\d+(?:\.\d+)?)", weight_text)
        if fraction:
            return float(fraction.group(1)) / float(fraction.group(2)) * 34.8
        weight = _NUMBER.search(weight_text)
        if weight:
            return float(weight.group()) * 34.8
    numbers = [float(value) for value in _NUMBER.findall(raw)]
    if not numbers:
        return None
    value = numbers[0]
    if "mil" in raw:
        return value * 25.4
    if " mm" in raw or raw.endswith("mm"):
        return value * 1000.0
    return value


def _float_or_none(value: object) -> float | None:
    if value in (None, "", "-", "n/a", "N/A"):
        return None
    try:
        return float(str(value).strip())
    except ValueError:
        found = _NUMBER.search(str(value))
        return float(found.group()) if found else None


# --------------------------------------------------------------------------- #
# vision endpoint
# --------------------------------------------------------------------------- #

def _image_data_uri(path: str | Path) -> str:
    target = Path(path)
    suffix = target.suffix.lower().lstrip(".") or "png"
    if suffix == "jpg":
        suffix = "jpeg"
    encoded = base64.b64encode(target.read_bytes()).decode("ascii")
    return f"data:image/{suffix};base64,{encoded}"


def _strip_code_fence(text: str) -> str:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```[a-zA-Z]*\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    return cleaned.strip()


def parse_rows_payload(text: str) -> list[RawRow]:
    """Turn whatever the model answered into rows, tolerating stray prose."""
    body = _strip_code_fence(text)
    if not body:
        raise ValueError("The vision endpoint returned an empty answer.")
    start = body.find("[")
    end = body.rfind("]")
    if start < 0 or end < start:
        raise ValueError("The answer contains no JSON array.")
    payload = json.loads(body[start:end + 1])
    if not isinstance(payload, list):
        raise ValueError("The answer is not a JSON array.")
    rows: list[RawRow] = []
    for item in payload:
        if not isinstance(item, dict):
            continue
        kind_text = str(item.get("type", "")).strip().lower()
        kind = COPPER if kind_text in {"copper", "conductor"} else (
            CORE if "core" in str(item.get("name", "")).lower() else PREPREG
        )
        thickness = _float_or_none(item.get("thickness_um"))
        if thickness is None:
            thickness = thickness_um(item.get("thickness_um") or item.get("thickness"))
        if thickness is None:
            continue
        rows.append(RawRow(
            name=str(item.get("name", "")),
            kind=kind,
            thickness_um=thickness,
            material=str(item.get("material", "") or ""),
            dk=_float_or_none(item.get("dk")),
            df=_float_or_none(item.get("df")),
            copper_type=str(item.get("copper_type", "") or ""),
        ))
    if not rows:
        raise ValueError("The answer contained no usable layer row.")
    return rows


def recognize_image(path: str | Path, config: VisionConfig) -> list[RawRow]:
    """Ask the configured vision model to read the table in ``path``."""
    if not config.ready:
        raise ValueError(
            "视觉模型还没配置好：请先在“设置”里填 API Key 和模型名。"
        )
    import requests  # imported lazily so the text path works without it

    payload = {
        "model": config.model,
        "temperature": 0,
        "messages": [{
            "role": "user",
            "content": [
                {"type": "text", "text": VISION_PROMPT},
                {"type": "image_url", "image_url": {"url": _image_data_uri(path)}},
            ],
        }],
    }
    response = requests.post(
        config.endpoint,
        headers={
            "Authorization": f"Bearer {config.api_key}",
            "Content-Type": "application/json",
        },
        json=payload,
        timeout=config.timeout,
    )
    if response.status_code >= 400:
        raise RuntimeError(
            f"接口返回 {response.status_code}: {response.text[:400]}"
        )
    data = response.json()
    try:
        content = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as error:
        raise RuntimeError(f"接口返回的结构无法识别: {str(data)[:400]}") from error
    if isinstance(content, list):
        content = "".join(
            part.get("text", "") for part in content if isinstance(part, dict)
        )
    return parse_rows_payload(str(content))


# --------------------------------------------------------------------------- #
# pasted table text
# --------------------------------------------------------------------------- #

_NAME_KEYS = ("layer", "层", "叠层")
_DETAIL_KEYS = ("detail", "说明", "材料")
_THK_KEYS = ("typ thk", "typical", "typ", "thk", "厚度")
_DK_KEYS = ("dk", "介电常数")
_DF_KEYS = ("df", "损耗")
_COPPER_KEYS = ("copper", "铜")


def _split_cells(line: str) -> list[str]:
    if "\t" in line:
        return [cell.strip() for cell in line.split("\t")]
    if "|" in line:
        return [cell.strip() for cell in line.strip().strip("|").split("|")]
    return [cell.strip() for cell in re.split(r"\s{2,}", line.strip())]


def _find_column(header: list[str], keys: Iterable[str]) -> int | None:
    for index, cell in enumerate(header):
        lowered = cell.lower()
        if any(key in lowered for key in keys):
            return index
    return None


def _cell(cells: list[str], index: int | None) -> str:
    if index is None or index >= len(cells):
        return ""
    return cells[index]


def rows_from_table_text(text: str) -> list[RawRow]:
    """Parse table text copied from Excel/PDF into rows.

    Understands a header row (LAYER / LAYER DETAIL / THK / Typical THK / Dk /
    Df / Copper TYPE) and falls back to that column order when no header fits.
    """
    lines = [line for line in text.splitlines() if line.strip()]
    if not lines:
        raise ValueError("没有可解析的表格内容。")
    table = [_split_cells(line) for line in lines]

    header_index = next(
        (
            index for index, cells in enumerate(table)
            if _find_column(cells, _DK_KEYS) is not None
            and _find_column(cells, _THK_KEYS) is not None
        ),
        None,
    )
    if header_index is None:
        name_col, detail_col = 0, 1
        typical_col, thk_col = 3, 2
        dk_col, df_col, copper_col = 4, 5, 6
        body = table
    else:
        header = table[header_index]
        name_col = _find_column(header, _NAME_KEYS)
        detail_col = _find_column(header, _DETAIL_KEYS)
        typical_col = next(
            (index for index, cell in enumerate(header) if "typ" in cell.lower()),
            None,
        )
        thk_col = _find_column(header, _THK_KEYS)
        dk_col = _find_column(header, _DK_KEYS)
        df_col = _find_column(header, _DF_KEYS)
        copper_col = _find_column(header, _COPPER_KEYS)
        body = table[header_index + 1:]

    rows: list[RawRow] = []
    for cells in body:
        name_text = _cell(cells, name_col)
        detail_text = _cell(cells, detail_col)
        copper_text = _cell(cells, copper_col)
        dk = _float_or_none(_cell(cells, dk_col))
        df = _float_or_none(_cell(cells, df_col))
        typical = thickness_um(_cell(cells, typical_col))
        plain = thickness_um(_cell(cells, thk_col))
        thickness = typical if typical not in (None, 0) else plain
        if thickness in (None, 0):
            continue
        joined = f"{name_text} {detail_text}".lower()
        is_copper = bool(copper_text) or "plating" in joined or "oz+" in joined
        label = detail_text if (not name_text or name_text.lower() in {"s/m", "sm"}) else name_text
        if "solder mask" in joined:
            label = "SM_TOP" if not any(row.name.startswith("SM") for row in rows) else "SM_BOTTOM"
            is_copper = False
            dk = dk if dk is not None else 3.3
        kind = COPPER if is_copper else (CORE if "core" in joined else PREPREG)
        rows.append(RawRow(
            name=label,
            kind=kind,
            thickness_um=thickness,
            material="" if is_copper else (detail_text or label),
            dk=None if is_copper else dk,
            df=None if is_copper else df,
            copper_type=copper_text if is_copper else "",
        ))
    if not rows:
        raise ValueError("没解析出任何层，检查一下是否复制到了完整表格。")
    return rows


# --------------------------------------------------------------------------- #
# rows -> layers
# --------------------------------------------------------------------------- #

def _unique_names(rows: list[RawRow]) -> list[RawRow]:
    seen: dict[str, int] = {}
    result: list[RawRow] = []
    for index, row in enumerate(rows):
        row = row.normalised(index)
        count = seen.get(row.name, 0) + 1
        seen[row.name] = count
        if count > 1:
            row = RawRow(
                name=f"{row.name}_{count}", kind=row.kind,
                thickness_um=row.thickness_um, material=row.material,
                dk=row.dk, df=row.df, copper_type=row.copper_type,
            )
        result.append(row)
    return result


def layers_from_rows(rows: list[RawRow]):
    """Convert recognised rows into layer objects the XML writer accepts."""
    layers = []
    for row in _unique_names(rows):
        number = f"{row.thickness_um:g}"
        layers.append(SimpleLayer(
            name=row.name,
            kind=row.kind,
            thickness=f"{number}um",
            dk=None if row.kind == COPPER else row.dk,
            df=None if row.kind == COPPER else row.df,
            material_name=row.material,
            copper_type=row.copper_type,
            role="signal" if row.kind == COPPER else "ground",
        ))
    return layers


def total_thickness_um(rows: list[RawRow]) -> float:
    return sum(row.thickness_um for row in rows)


def acknowledgement(rows: list[RawRow]) -> str:
    """One-line summary shown under the table."""
    copper = sum(1 for row in rows if row.kind == COPPER)
    total = total_thickness_um(rows)
    return f"{len(rows)} 层（铜层 {copper}）  总厚 {total:g} µm = {total / 1000:.3f} mm"
