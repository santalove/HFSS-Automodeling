"""Tests for the picture -> XML utility (no network, no AEDT).

Developer: Yetaikunle
Copyright © 2026 Yetaikunle. All rights reserved.
"""

from __future__ import annotations

import json
import sys
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from recognizer import (  # noqa: E402
    COPPER, CORE, PREPREG, RawRow, acknowledgement, layers_from_rows,
    parse_rows_payload, rows_from_table_text, thickness_um, total_thickness_um,
)

# The EM-890K table, copied as Excel would put it on the clipboard.
EM890K_TSV = """LAYER\tLAYER DETAIL\tTHK\tTypical THK\tDk\tDf\tCopper TYPE
S/M\tSolder mask\t25\t25\t3.3\t\t
L1\t1/3oz+plating\tmin20μm\t39\t\t\tHVLP
\tPP 1035 RC75\t58+/-18μm\t58\t2.57\t0.004\t
L2\t1/3oz+plating\tmin20μm\t30\t\t\tRTF
\tPP 1078 RC71\t80+/-18μm\t80\t2.64\t0.004\t
L3\t1/3oz+plating\tmin20μm\t34\t\t\tHVLP
\tPP 1078 RC71\t82+/-18μm\t82\t2.64\t0.004\t
L4\t1/3oz+plating\tmin20μm\t30\t\t\tRTF
\tPP 1078 RC71\t82+/-18μm\t82\t2.64\t0.004\t
L5\t1/3oz+plating\tmin20μm\t30\t\t\tHVLP
\tPP 1078 RC71\t80+/-18μm\t80\t2.64\t0.004\t
L6\t1/3oz+plating\tmin20μm\t30\t\t\tRTF/HVLP
CORE\t\t360+/-18μm\t360\t2.71\t0.004\t
L7\t1/3oz+plating\tmin20μm\t30\t\t\tRTF/HVLP
\tPP 1078 RC71\t80+/-18μm\t80\t2.64\t0.004\t
L8\t1/3oz+plating\tmin20μm\t30\t\t\tHVLP
\tPP 1078 RC71\t360+/-18μm\t82\t2.64\t0.004\t
L9\t1/3oz+plating\tmin20μm\t34\t\t\tRTF
\tPP 1078 RC71\t80+/-18μm\t82\t2.64\t0.004\t
L10\t1/3oz+plating\tmin20μm\t34\t\t\tHVLP
\tPP 1078 RC71\t82+/-18μm\t80\t2.64\t0.004\t
L11\t1/3oz+plating\tmin20μm\t30\t\t\tRTF
\tPP 1078 RC71\t82+/-18μm\t58\t2.64\t0.004\t
L12\t1/3oz+plating\tmin20μm\t39\t\t\tHVLP
S/M\tSolder mask\t25\t25\t3.3\t\t
"""


class ThicknessTests(unittest.TestCase):
    def test_reads_the_typical_cell_forms(self) -> None:
        self.assertEqual(thickness_um("58+/-18μm"), 58)
        self.assertEqual(thickness_um("min20μm"), 20)
        self.assertEqual(thickness_um("360 +/- 18 um"), 360)
        self.assertEqual(thickness_um("25"), 25)
        self.assertAlmostEqual(thickness_um("1.2 mil"), 30.48)
        self.assertAlmostEqual(thickness_um("40 um"), 40)
        self.assertIsNone(thickness_um("n/a"))

    def test_foil_weight_maps_to_microns(self) -> None:
        self.assertAlmostEqual(thickness_um("1/3oz"), 11.6, places=3)


class TableTextTests(unittest.TestCase):
    def setUp(self) -> None:
        self.rows = rows_from_table_text(EM890K_TSV)

    def test_every_row_of_the_fab_table_survives(self) -> None:
        self.assertEqual(len(self.rows), 25)

    def test_copper_rows_use_the_layer_column(self) -> None:
        self.assertEqual(self.rows[1].name, "L1")
        self.assertEqual(self.rows[1].kind, COPPER)
        self.assertEqual(self.rows[1].thickness_um, 39)
        self.assertEqual(self.rows[1].copper_type, "HVLP")

    def test_prepreg_rows_take_their_name_from_the_detail_column(self) -> None:
        prepreg = self.rows[2]
        self.assertEqual(prepreg.kind, PREPREG)
        self.assertEqual(prepreg.name, "PP 1035 RC75")
        self.assertEqual(prepreg.thickness_um, 58)
        self.assertAlmostEqual(prepreg.dk, 2.57)
        self.assertAlmostEqual(prepreg.df, 0.004)

    def test_typical_column_wins_over_a_wrong_thk_cell(self) -> None:
        # PP 1078 under L8 says "360+/-18μm" in THK but 82 in Typical THK.
        thicknesses = [row.thickness_um for row in self.rows]
        self.assertEqual(thicknesses.count(360), 1)  # only the real core
        self.assertEqual(
            sum(1 for row in self.rows if row.kind == PREPREG and row.thickness_um == 82),
            4,
        )

    def test_core_is_detected(self) -> None:
        core = [row for row in self.rows if row.kind == CORE]
        self.assertEqual(len(core), 1)
        self.assertEqual(core[0].thickness_um, 360)
        self.assertAlmostEqual(core[0].dk, 2.71)

    def test_solder_mask_becomes_two_layers(self) -> None:
        masks = [row for row in self.rows if row.name.startswith("SM_")]
        self.assertEqual([row.name for row in masks], ["SM_TOP", "SM_BOTTOM"])
        self.assertTrue(all(row.thickness_um == 25 and row.dk == 3.3 for row in masks))

    def test_total_matches_the_table(self) -> None:
        self.assertAlmostEqual(total_thickness_um(self.rows), 1564)
        self.assertIn("1.564 mm", acknowledgement(self.rows))

    def test_positional_fallback_without_a_header(self) -> None:
        rows = rows_from_table_text("L1\t1/3oz+plating\tmin20μm\t39\t\t\tHVLP")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].name, "L1")


class PayloadTests(unittest.TestCase):
    ROWS = [
        {"name": "L1", "type": "copper", "thickness_um": 39, "material": "",
         "dk": None, "df": None, "copper_type": "HVLP"},
        {"name": "PP 1078 RC71", "type": "dielectric", "thickness_um": 80,
         "material": "PP 1078 RC71", "dk": 2.64, "df": 0.004, "copper_type": ""},
    ]

    def test_plain_json_array(self) -> None:
        rows = parse_rows_payload(json.dumps(self.ROWS))
        self.assertEqual([row.name for row in rows], ["L1", "PP 1078 RC71"])
        self.assertEqual(rows[0].kind, COPPER)
        self.assertAlmostEqual(rows[1].dk, 2.64)

    def test_fenced_json_with_prose_around_it(self) -> None:
        text = "结果如下：\n```json\n" + json.dumps(self.ROWS) + "\n```\n以上。"
        self.assertEqual(len(parse_rows_payload(text)), 2)

    def test_rows_without_a_usable_thickness_are_dropped(self) -> None:
        payload = json.dumps([{"name": "L1", "type": "copper", "thickness_um": None}])
        with self.assertRaises(ValueError):
            parse_rows_payload(payload)

    def test_non_json_answer_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            parse_rows_payload("抱歉，我看不清这张图。")


class LayerTests(unittest.TestCase):
    def test_rows_become_exportable_layers(self) -> None:
        from stackup_bridge import stackup_to_xml

        rows = rows_from_table_text(EM890K_TSV)
        layers = layers_from_rows(rows)
        self.assertEqual(len(layers), 25)
        text = stackup_to_xml(layers)
        root = ET.fromstring(text)
        layers_element = root.find("Stackup/Layers")
        self.assertEqual(layers_element.get("LengthUnit"), "um")
        names = [layer.get("Name") for layer in layers_element]
        self.assertIn("L1", names)
        self.assertIn("CORE", names)

    def test_duplicate_layer_names_get_a_suffix(self) -> None:
        rows = [
            RawRow("L1", COPPER, 30),
            RawRow("PP", PREPREG, 80, "PP", 2.64, 0.004),
            RawRow("L2", COPPER, 30),
            RawRow("PP", PREPREG, 80, "PP", 2.64, 0.004),
        ]
        names = [layer.name for layer in layers_from_rows(rows)]
        self.assertEqual(names, ["L1", "PP", "L2", "PP_2"])

    def test_xml_carries_dk_df_of_each_dielectric(self) -> None:
        from stackup_bridge import stackup_to_xml

        text = stackup_to_xml(layers_from_rows(rows_from_table_text(EM890K_TSV)))
        root = ET.fromstring(text)
        materials = {
            m.get("Name"): (m.findtext("Permittivity/Double"), m.findtext("DielectricLossTangent/Double"))
            for m in root.find("Stackup/Materials")
        }
        self.assertEqual(materials["PP_1035_RC75"], ("2.57", "0.004"))
        self.assertEqual(materials["CORE"], ("2.71", "0.004"))


if __name__ == "__main__":
    unittest.main()
