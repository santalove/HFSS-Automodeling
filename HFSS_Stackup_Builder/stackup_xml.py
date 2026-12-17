"""AEDT layer-stackup XML import/export.

HFSS 3D Layout reads and writes its stackup as an XML document whose root is
``<c:Control xmlns:c="http://www.ansys.com/control">`` and whose payload is a
single ``<Stackup schemaVersion="1.0">`` element holding one ``<Materials>``
list and one ``<Layers>`` list.  Writing that document lets the stackup table
travel into AEDT, be edited there, and come back.

Developer: Yetaikunle
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from xml.sax.saxutils import quoteattr

CONTROL_NAMESPACE = "http://www.ansys.com/control"
SCHEMA_VERSION = "1.0"
COPPER_CONDUCTIVITY = 5.96e7
DEFAULT_DK = 4.2
DEFAULT_DF = 0.02
OUTLINE_COLOR = "#d198b1"

_DIELECTRIC_COLORS = ("#1a291f", "#44614c", "#264a33", "#7f7f7f", "#553755")
_CONDUCTOR_COLORS = (
    "#553755", "#289889", "#868feb", "#efa15d", "#f67fc1",
    "#fd777a", "#8db7ca", "#5c4300", "#c4ab1e", "#988fc0",
)

_LENGTH = re.compile(
    r"\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+))\s*(mm|mil|um|in)\s*", re.IGNORECASE
)
_LENGTH_FACTORS = {"mm": 1.0, "mil": 0.0254, "um": 0.001, "in": 25.4}


@dataclass
class _PlainLayer:
    """Stand-in used when the builder package is not importable."""

    name: str
    kind: str = "copper"
    thickness: str = "0um"
    dk: float | None = None
    df: float | None = None
    material_name: str = ""
    copper_type: str = ""
    role: str = "ground"


def _layer_class():
    """Prefer the builder's ``Layer``; fall back so this module stays standalone."""
    try:
        from hfss_stackup_builder import Layer
    except Exception:  # pyaedt missing, or the file is used on its own
        return _PlainLayer
    return Layer


def length_mm(value: str, field_name: str = "length") -> float:
    """Read one literal length (``mm``/``mil``/``um``/``in``) as millimetres."""
    match = _LENGTH.fullmatch(str(value))
    if not match:
        raise ValueError(
            f"{field_name} must be a literal length with unit mm, mil, um, or in."
        )
    return float(match.group(1)) * _LENGTH_FACTORS[match.group(2).lower()]


def _number(value: float, digits: int = 6) -> str:
    text = f"{float(value):.{digits}f}".rstrip("0").rstrip(".")
    return "0" if text in {"", "-0"} else text


def _layer_thickness_mm(layer: _PlainLayer) -> float:
    """Resolve one layer thickness, raising a readable error on bad text."""
    text = str(layer.thickness).strip().lower()
    if text.endswith("oz"):  # copper foil weight, 1 oz ~ 34.8 um
        try:
            return float(text[:-2]) * 0.0348
        except ValueError:
            pass
    return length_mm(str(layer.thickness), f"{layer.name} thickness")


def _material_name(text: str, fallback: str) -> str:
    """Keep material names inside the plain ``[A-Za-z0-9_.-]`` AEDT accepts."""
    cleaned = "".join(
        ch if (ch.isalnum() or ch in "_.-") else "_" for ch in text.strip()
    ).strip("_")
    return cleaned or fallback


def _dielectric_materials(layers: list[Layer]) -> dict[str, dict[str, float]]:
    """Give every distinct dielectric stack a unique, stable material name."""
    materials: dict[str, dict[str, float]] = {}
    used: dict[str, tuple[float, float]] = {}
    for layer in layers:
        if layer.kind == "copper":
            continue
        dk = DEFAULT_DK if layer.dk is None else float(layer.dk)
        df = DEFAULT_DF if layer.df is None else float(layer.df)
        base = _material_name(layer.material_name, "FR-4")
        name = base
        index = 1
        while name in used and used[name] != (round(dk, 6), round(df, 6)):
            name = f"{base}_{index}"
            index += 1
        used[name] = (round(dk, 6), round(df, 6))
        materials[name] = {"dk": dk, "df": df}
    return materials


def _fill_material(layer: Layer) -> str:
    """AEDT gives every conductor its own void-fill material (Dk 1).

    Reusing a real dielectric here is what AEDT itself never writes, and its
    stackup importer rejects it, so each conductor gets ``<NAME>_FILL``.
    """
    return f"{_material_name(layer.name, 'COPPER')}_FILL"


def stackup_to_xml(layers: list[Layer], length_unit: str = "um") -> str:
    """Render the stackup rows as an AEDT ``<Control>/<Stackup>`` document.

    ``um`` keeps the thicknesses identical to the board-fab table; ``mil`` and
    ``mm`` work too, AEDT accepts all three.
    """
    rows = list(layers)
    if not rows:
        raise ValueError("The stackup has no layers to export.")
    if not any(layer.kind == "copper" for layer in rows):
        raise ValueError("The stackup needs at least one copper layer.")
    unit = (length_unit or "um").strip().lower()
    if unit not in {"um", "mil", "mm"}:
        raise ValueError("length_unit must be 'um', 'mil' or 'mm'.")
    scale = {"um": 1000.0, "mil": 1 / 0.0254, "mm": 1.0}[unit]

    materials = _dielectric_materials(rows)
    fill_names: list[str] = []
    dielectric_index = 0
    conductor_index = 0
    layer_lines: list[str] = []
    # AEDT pads the stack with zero-thickness air on both sides.
    layer_lines.append(
        f'      <Layer Color="{_DIELECTRIC_COLORS[0]}" Material="AIR" '
        f'Name="UNNAMED_000" Thickness="0" Type="dielectric"/>'
    )
    for layer in rows:
        thickness = _number(_layer_thickness_mm(layer) * scale)
        if layer.kind == "copper":
            color = _CONDUCTOR_COLORS[conductor_index % len(_CONDUCTOR_COLORS)]
            conductor_index += 1
            fill = _fill_material(layer)
            if fill not in fill_names:
                fill_names.append(fill)
            layer_lines.append(
                f'      <Layer Color="{color}" FillMaterial={quoteattr(fill)} '
                f'Material="COPPER" Name={quoteattr(layer.name)} '
                f'Thickness="{thickness}" Type="conductor"/>'
            )
        else:
            color = _DIELECTRIC_COLORS[dielectric_index % len(_DIELECTRIC_COLORS)]
            dielectric_index += 1
            dk = DEFAULT_DK if layer.dk is None else float(layer.dk)
            df = DEFAULT_DF if layer.df is None else float(layer.df)
            material = _material_name(layer.material_name, "FR-4")
            for name, values in materials.items():
                if round(values["dk"], 6) == round(dk, 6) and round(values["df"], 6) == round(df, 6):
                    material = name
                    break
            layer_lines.append(
                f'      <Layer Color="{color}" Material={quoteattr(material)} '
                f'Name={quoteattr(layer.name)} Thickness="{thickness}" Type="dielectric"/>'
            )
    layer_lines.append(
        f'      <Layer Color="{_DIELECTRIC_COLORS[0]}" Material="AIR" '
        f'Name="UNNAMED_AIR_BOTTOM" Thickness="0" Type="dielectric"/>'
    )
    layer_lines.append(f'      <Layer Color="{OUTLINE_COLOR}" Name="Outline" Type="outline"/>')

    material_lines: list[str] = [
        _material_xml("AIR", permittivity=1.0, permeability=1.0, loss_tangent=0.0),
    ]
    # AEDT writes a Dk-1 fill material per conductor instead of reusing a dielectric.
    for fill in fill_names:
        material_lines.append(
            _material_xml(fill, permittivity=1.0, permeability=1.0, loss_tangent=0.0)
        )
    # A conductor material carries conductivity only; extra children upset the importer.
    material_lines.append(
        f'      <Material Name="COPPER">\n'
        f"        <Conductivity>\n          <Double>{_number(COPPER_CONDUCTIVITY, 3)}</Double>\n"
        f"        </Conductivity>\n"
        f"      </Material>"
    )
    for name, values in materials.items():
        material_lines.append(
            _material_xml(
                name, permittivity=values["dk"], permeability=1.0,
                loss_tangent=values["df"],
            )
        )

    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="no" ?>\n'
        f'<c:Control xmlns:c="{CONTROL_NAMESPACE}" schemaVersion="{SCHEMA_VERSION}">\n'
        "\n"
        f'  <Stackup schemaVersion="{SCHEMA_VERSION}">\n'
        "    <Materials>\n"
        + "\n".join(material_lines)
        + "\n    </Materials>\n"
        f'    <Layers LengthUnit="{unit}">\n'
        + "\n".join(layer_lines)
        + "\n    </Layers>\n"
        "  </Stackup>\n"
        "\n"
        "</c:Control>\n"
    )


def _material_xml(
    name: str, *, permittivity: float, permeability: float, loss_tangent: float
) -> str:
    return (
        f"      <Material Name={quoteattr(name)}>\n"
        f"        <Permittivity>\n          <Double>{_number(permittivity)}</Double>\n"
        f"        </Permittivity>\n"
        f"        <Permeability>\n          <Double>{_number(permeability)}</Double>\n"
        f"        </Permeability>\n"
        f"        <DielectricLossTangent>\n          <Double>{_number(loss_tangent)}</Double>\n"
        f"        </DielectricLossTangent>\n"
        f"      </Material>"
    )


def write_stackup_xml(path: str | Path, layers: list[Layer], length_unit: str = "um") -> Path:
    target = Path(path)
    target.write_text(stackup_to_xml(layers, length_unit), encoding="utf-8")
    return target


def _stackup_element(root: ET.Element) -> ET.Element:
    for element in root.iter():
        if element.tag.rsplit("}", 1)[-1] == "Stackup":
            return element
    raise ValueError("No <Stackup> element found; this is not an AEDT stackup XML.")


def _material_values(materials: ET.Element | None) -> dict[str, tuple[float | None, float | None]]:
    values: dict[str, tuple[float | None, float | None]] = {}
    if materials is None:
        return values
    for material in materials:
        if material.tag.rsplit("}", 1)[-1] != "Material":
            continue

        def text_of(tag: str) -> float | None:
            for child in material:
                if child.tag.rsplit("}", 1)[-1] != tag:
                    continue
                for grandchild in child:
                    try:
                        return float((grandchild.text or "").strip())
                    except ValueError:
                        return None
            return None

        values[material.get("Name", "")] = (
            text_of("Permittivity"), text_of("DielectricLossTangent")
        )
    return values


def layers_from_xml(text: str) -> list[Layer]:
    """Read the conductor/dielectric rows back out of an AEDT stackup XML."""
    root = ET.fromstring(text)
    stackup = _stackup_element(root)
    materials: ET.Element | None = None
    layer_table: ET.Element | None = None
    for child in stackup:
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "Materials":
            materials = child
        elif tag == "Layers":
            layer_table = child
    if layer_table is None:
        raise ValueError("No <Layers> element found; this is not an AEDT stackup XML.")
    unit = (layer_table.get("LengthUnit") or "um").strip().lower()
    if unit not in {"um", "mil", "mm"}:
        raise ValueError(f"Unsupported LengthUnit {unit!r} in the stackup XML.")
    properties = _material_values(materials)

    layers: list[Layer] = []
    for element in layer_table:
        if element.tag.rsplit("}", 1)[-1] != "Layer":
            continue
        layer_type = (element.get("Type") or "").strip().lower()
        if layer_type == "outline":
            continue
        name = (element.get("Name") or "").strip()
        thickness_text = (element.get("Thickness") or "0").strip()
        try:
            thickness_mm = float(thickness_text) * {"um": 1e-3, "mil": 0.0254, "mm": 1.0}[unit]
        except ValueError as error:
            raise ValueError(
                f"Layer {name!r} has a non-numeric Thickness {thickness_text!r}."
            ) from error
        material = (element.get("Material") or "COPPER").strip()
        layer_class = _layer_class()
        if layer_type == "conductor":
            layers.append(layer_class(
                name=name or f"L{len(layers) + 1}",
                kind="copper",
                thickness=f"{_number(thickness_mm * 1000)}um",
                material_name=material,
            ))
            continue
        if material.upper() == "AIR" and abs(thickness_mm) < 1e-9:
            # Zero-thickness air padding AEDT always writes around the stack.
            continue
        dk, df = properties.get(material, (None, None))
        kind = "core" if "core" in name.lower() else "pp"
        layers.append(layer_class(
            name=name or f"D{len(layers) + 1}",
            kind=kind,
            thickness=f"{_number(thickness_mm * 1000)}um",
            dk=dk,
            df=df,
            material_name=material,
        ))
    if len(layers) < 2:
        raise ValueError("The stackup XML defines fewer than two layers.")
    names = [layer.name for layer in layers]
    if len(set(names)) != len(names):
        raise ValueError("The stackup XML uses duplicate layer names.")
    return layers


def read_stackup_xml(path: str | Path) -> list[Layer]:
    return layers_from_xml(Path(path).read_text(encoding="utf-8-sig"))
