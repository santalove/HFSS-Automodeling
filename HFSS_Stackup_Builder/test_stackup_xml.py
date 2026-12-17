"""Tests for the AEDT stackup XML import/export.

Developer: Yetaikunle
"""

from __future__ import annotations

import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from hfss_stackup_builder import Layer, eight_layer_example
from stackup_xml import (
    CONTROL_NAMESPACE,
    layers_from_xml,
    read_stackup_xml,
    stackup_to_xml,
    write_stackup_xml,
)

AEDT_SAMPLE = """<?xml version="1.0" encoding="UTF-8" standalone="no" ?>
<c:Control xmlns:c="http://www.ansys.com/control" schemaVersion="1.0">

  <Stackup schemaVersion="1.0">
    <Materials>
      <Material Name="AIR">
        <Permittivity>
          <Double>1</Double>
        </Permittivity>
        <Permeability>
          <Double>1</Double>
        </Permeability>
        <DielectricLossTangent>
          <Double>0</Double>
        </DielectricLossTangent>
      </Material>
      <Material Name="COPPER">
        <Conductivity>
          <Double>59590000</Double>
        </Conductivity>
      </Material>
      <Material Name="FR-4">
        <Permittivity>
          <Double>4.5</Double>
        </Permittivity>
        <Permeability>
          <Double>1</Double>
        </Permeability>
        <DielectricLossTangent>
          <Double>0.035</Double>
        </DielectricLossTangent>
      </Material>
    </Materials>
    <Layers LengthUnit="mil">
      <Layer Color="#264a33" Material="AIR" Name="UNNAMED_000" Thickness="0" Type="dielectric"/>
      <Layer Color="#553755" FillMaterial="FR-4" Material="COPPER" Name="TOP" Thickness="1.5" Type="conductor"/>
      <Layer Color="#1a291f" Material="FR-4" Name="PP_TOP" Thickness="3.31" Type="dielectric"/>
      <Layer Color="#289889" FillMaterial="FR-4" Material="COPPER" Name="L2" Thickness="1.2" Type="conductor"/>
      <Layer Color="#44614c" Material="FR-4" Name="CORE" Thickness="8" Type="dielectric"/>
      <Layer Color="#868feb" FillMaterial="FR-4" Material="COPPER" Name="BOTTOM" Thickness="1.5" Type="conductor"/>
      <Layer Color="#44614c" Material="AIR" Name="UNNAMED_016" Thickness="0" Type="dielectric"/>
      <Layer Color="#d198b1" Name="Outline" Type="outline"/>
    </Layers>
  </Stackup>

</c:Control>
"""


def simple_rows() -> list[Layer]:
    return [
        Layer("L1", "copper", "1.7mil", copper_type="HVLP2"),
        Layer("PP_L1", "pp", "3.3mil", 2.84, 0.0018, "PP284"),
        Layer("L2", "copper", "1.23mil", copper_type="HVLP2", role="signal"),
        Layer("CORE", "core", "8mil", 2.99, 0.0019, "CORE299"),
        Layer("L3", "copper", "1.4mil", copper_type="HVLP2"),
    ]


class StackupXmlExportTests(unittest.TestCase):
    def test_document_uses_the_aedt_control_root(self) -> None:
        text = stackup_to_xml(simple_rows())
        self.assertTrue(text.startswith('<?xml version="1.0" encoding="UTF-8" standalone="no" ?>'))
        root = ET.fromstring(text)
        self.assertEqual(root.tag, f"{{{CONTROL_NAMESPACE}}}Control")
        self.assertEqual(root.get("schemaVersion"), "1.0")
        stackup = root.find("Stackup")
        self.assertIsNotNone(stackup)
        self.assertEqual(stackup.get("schemaVersion"), "1.0")

    def test_layers_keep_order_names_types_and_thickness(self) -> None:
        text = stackup_to_xml(simple_rows(), length_unit="um")
        layers = ET.fromstring(text).find("Stackup/Layers")
        self.assertEqual(layers.get("LengthUnit"), "um")
        entries = list(layers)
        self.assertEqual(entries[0].get("Type"), "dielectric")
        self.assertEqual(entries[0].get("Thickness"), "0")
        self.assertEqual(entries[0].get("Material"), "AIR")
        self.assertEqual([e.get("Name") for e in entries[1:-2]], ["L1", "PP_L1", "L2", "CORE", "L3"])
        self.assertAlmostEqual(float(entries[1].get("Thickness")), 43.18, places=3)
        self.assertAlmostEqual(float(entries[2].get("Thickness")), 83.82, places=3)
        self.assertAlmostEqual(float(entries[4].get("Thickness")), 203.2, places=3)
        self.assertEqual(entries[1].get("Type"), "conductor")
        self.assertEqual(entries[1].get("Material"), "COPPER")
        self.assertEqual(entries[2].get("Type"), "dielectric")
        self.assertEqual(entries[-1].get("Name"), "Outline")
        self.assertEqual(entries[-1].get("Type"), "outline")

    def test_materials_carry_dk_df_and_copper_conductivity(self) -> None:
        text = stackup_to_xml(simple_rows())
        materials = {
            m.get("Name"): m
            for m in ET.fromstring(text).find("Stackup/Materials")
        }
        self.assertEqual(
            materials["COPPER"].findtext("Conductivity/Double"), "59600000"
        )
        self.assertEqual(materials["AIR"].findtext("Permittivity/Double"), "1")
        self.assertEqual(materials["PP284"].findtext("Permittivity/Double"), "2.84")
        self.assertEqual(
            materials["PP284"].findtext("DielectricLossTangent/Double"), "0.0018"
        )
        self.assertEqual(materials["CORE299"].findtext("Permittivity/Double"), "2.99")

    def test_copper_material_carries_conductivity_only(self) -> None:
        """AEDT writes copper with conductivity alone and rejects extras."""
        text = stackup_to_xml(simple_rows())
        copper = [
            m for m in ET.fromstring(text).find("Stackup/Materials")
            if m.get("Name") == "COPPER"
        ][0]
        self.assertEqual([child.tag for child in copper], ["Conductivity"])

    def test_every_conductor_gets_its_own_dk1_fill_material(self) -> None:
        text = stackup_to_xml(simple_rows())
        root = ET.fromstring(text)
        materials = {m.get("Name"): m for m in root.find("Stackup/Materials")}
        conductors = [
            layer for layer in root.find("Stackup/Layers")
            if layer.get("Type") == "conductor"
        ]
        self.assertEqual(
            [c.get("FillMaterial") for c in conductors],
            ["L1_FILL", "L2_FILL", "L3_FILL"],
        )
        for fill in ("L1_FILL", "L2_FILL", "L3_FILL"):
            self.assertEqual(materials[fill].findtext("Permittivity/Double"), "1")
            self.assertEqual(
                materials[fill].findtext("DielectricLossTangent/Double"), "0"
            )

    def test_repeated_dielectric_names_are_deduplicated(self) -> None:
        rows = [
            Layer("L1", "copper", "1oz"),
            Layer("PP1", "pp", "3mil", 3.0, 0.004, material_name="M3"),
            Layer("L2", "copper", "1oz"),
            Layer("PP2", "pp", "3mil", 3.6, 0.004, material_name="M3"),
            Layer("L3", "copper", "1oz"),
        ]
        text = stackup_to_xml(rows)
        names = [m.get("Name") for m in ET.fromstring(text).find("Stackup/Materials")]
        self.assertIn("M3", names)
        self.assertIn("M3_1", names)
        rebuilt = layers_from_xml(text)
        self.assertEqual([(x.dk) for x in rebuilt if x.kind != "copper"], [3.0, 3.6])

    def test_um_unit_is_supported(self) -> None:
        text = stackup_to_xml(simple_rows(), length_unit="um")
        layers = ET.fromstring(text).find("Stackup/Layers")
        self.assertEqual(layers.get("LengthUnit"), "um")
        self.assertAlmostEqual(float(list(layers)[1].get("Thickness")), 43.18, places=3)

    def test_default_unit_is_um_like_the_stackup_table(self) -> None:
        layers = ET.fromstring(stackup_to_xml(simple_rows())).find("Stackup/Layers")
        self.assertEqual(layers.get("LengthUnit"), "um")
        self.assertAlmostEqual(float(list(layers)[1].get("Thickness")), 43.18, places=3)

    def test_mil_unit_is_still_available(self) -> None:
        layers = ET.fromstring(stackup_to_xml(simple_rows(), length_unit="mil")).find("Stackup/Layers")
        self.assertEqual(layers.get("LengthUnit"), "mil")
        self.assertAlmostEqual(float(list(layers)[1].get("Thickness")), 1.7, places=3)

    def test_unnamed_dielectrics_fall_back_to_aedt_style_names(self) -> None:
        rows = [Layer("L1", "copper", "1oz"), Layer("PP1", "pp", "3mil", 3.0, 0.004),
                Layer("L2", "copper", "1oz"), Layer("PP2", "pp", "3mil", 3.6, 0.004),
                Layer("L3", "copper", "1oz")]
        names = [m.get("Name") for m in ET.fromstring(stackup_to_xml(rows)).find("Stackup/Materials")]
        self.assertIn("FR-4", names)
        self.assertIn("FR-4_1", names)

    def test_bad_input_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            stackup_to_xml([])
        with self.assertRaises(ValueError):
            stackup_to_xml([Layer("PP1", "pp", "3mil", 3.0, 0.004)])
        with self.assertRaises(ValueError):
            stackup_to_xml(simple_rows(), length_unit="inch")
        with self.assertRaises(ValueError):
            stackup_to_xml([Layer("L1", "copper", "abc")])

    def test_missing_dk_and_df_fall_back_to_readable_defaults(self) -> None:
        rows = [Layer("L1", "copper", "1oz"), Layer("PP1", "pp", "3mil"),
                Layer("L2", "copper", "1oz")]
        rebuilt = layers_from_xml(stackup_to_xml(rows))
        dielectric = [x for x in rebuilt if x.kind != "copper"][0]
        self.assertEqual((dielectric.dk, dielectric.df), (4.2, 0.02))


class StackupXmlRoundTripTests(unittest.TestCase):
    def test_example_stackup_survives_a_round_trip(self) -> None:
        original = eight_layer_example().layers
        rebuilt = layers_from_xml(stackup_to_xml(original))
        self.assertEqual(len(rebuilt), len(original))
        for before, after in zip(original, rebuilt):
            self.assertEqual(after.name, before.name)
            self.assertEqual(after.kind, before.kind)
            self.assertAlmostEqual(
                float(after.thickness.replace("um", "")) / 1000.0,
                float(before.thickness.replace("mil", "")) * 0.0254,
                places=6,
            )
            if before.kind != "copper":
                self.assertAlmostEqual(after.dk, before.dk, places=6)
                self.assertAlmostEqual(after.df, before.df, places=6)

    def test_file_helpers_use_utf8(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "stackup.xml"
            write_stackup_xml(target, simple_rows())
            self.assertIn("Stackup", target.read_text(encoding="utf-8"))
            self.assertEqual(len(read_stackup_xml(target)), len(simple_rows()))

    def test_aedt_sample_is_parsed(self) -> None:
        layers = layers_from_xml(AEDT_SAMPLE)
        self.assertEqual([x.name for x in layers], ["TOP", "PP_TOP", "L2", "CORE", "BOTTOM"])
        self.assertEqual(layers[0].kind, "copper")
        self.assertAlmostEqual(float(layers[0].thickness.replace("um", "")), 38.1, places=3)
        self.assertEqual(layers[1].kind, "pp")
        self.assertAlmostEqual(layers[1].dk, 4.5, places=6)
        self.assertAlmostEqual(layers[1].df, 0.035, places=6)
        self.assertEqual(layers[3].kind, "core")
        self.assertAlmostEqual(float(layers[3].thickness.replace("um", "")), 203.2, places=3)

    def test_export_matches_the_shape_of_an_aedt_written_document(self) -> None:
        """Attribute sets and material contents must mirror AEDT's own output."""
        def shape(root: ET.Element) -> tuple[set[str], set[str], dict[str, list[str]]]:
            layer_attrs = set()
            for layer in root.find("Stackup/Layers"):
                layer_attrs |= set(layer.attrib)
            materials = {
                m.get("Name"): [c.tag for c in m] for m in root.find("Stackup/Materials")
            }
            kinds = {tuple(sorted(children)) for children in materials.values()}
            return layer_attrs, kinds, materials

        aedt_root = ET.fromstring(AEDT_SAMPLE)
        our_root = ET.fromstring(stackup_to_xml(layers_from_xml(AEDT_SAMPLE)))
        self.assertEqual(shape(aedt_root)[0], shape(our_root)[0])
        self.assertEqual(shape(aedt_root)[1], shape(our_root)[1])
        # Every fill material AEDT named must still be declared by us.
        self.assertTrue(
            {"TOP_FILL", "L2_FILL", "BOTTOM_FILL"} <= set(shape(our_root)[2])
        )

    def test_reimporting_an_exported_aedt_document_is_stable(self) -> None:
        once = stackup_to_xml(layers_from_xml(AEDT_SAMPLE))
        twice = stackup_to_xml(layers_from_xml(once))
        self.assertEqual(once, twice)

    def test_rejects_documents_that_are_not_a_stackup(self) -> None:
        with self.assertRaises(ValueError):
            layers_from_xml("<root><foo/></root>")
        with self.assertRaises(ValueError):
            layers_from_xml(AEDT_SAMPLE.replace('LengthUnit="mil"', 'LengthUnit="inch"'))
        duplicate = AEDT_SAMPLE.replace('Name="PP_TOP"', 'Name="L2"')
        with self.assertRaises(ValueError):
            layers_from_xml(duplicate)
        too_small = (
            '<?xml version="1.0" encoding="UTF-8" standalone="no" ?>'
            f'<c:Control xmlns:c="{CONTROL_NAMESPACE}" schemaVersion="1.0">'
            '<Stackup schemaVersion="1.0"><Layers LengthUnit="mil">'
            '<Layer Color="#553755" Material="COPPER" Name="TOP" Thickness="1.5" Type="conductor"/>'
            '<Layer Color="#d198b1" Name="Outline" Type="outline"/>'
            "</Layers></Stackup></c:Control>"
        )
        with self.assertRaises(ValueError):
            layers_from_xml(too_small)


if __name__ == "__main__":
    unittest.main()
