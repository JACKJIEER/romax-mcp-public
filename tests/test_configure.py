"""Offline tests with synthetic catalogue records only."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_selection import example

from romax_mcp import analysis, configure, core, native, server

LOAD = {
    "name": "Test05",
    "speed_rpm": 1000,
    "torque_nm": 1,
    "duration_h": 1,
    "temperature_c": 70,
}
ROLLER = {
    "shaft": 1,
    "end": "floating",
    "manufacturer": "Sample",
    "designation": "NU205",
    "kind": "cylindrical",
}


class ConfigureTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(os.environ, ROMAX_WORKSPACE=tmp.name)
        env.start()
        self.addCleanup(env.stop)

    def prepare(self, **options):
        return configure.prepare(example(), configure.Setup(**options))

    @patch(
        "romax_mcp.selection.candidates",
        return_value=(
            [{"manufacturer": "Sample", "designation": "NU205", "row_count": 1}],
            [],
        ),
    )
    def test_loaded_roller(self, mock):
        t, spec = self.prepare(load=LOAD, replacements=[ROLLER])
        self.assertEqual(len(spec["expected_offsets_mm"]), 12)
        self.assertEqual(
            spec["expected_offsets_mm"][-2:],
            [["Shaft1 装配", "Driver", 110], ["Shaft3 装配", "Driven", 110]],
        )
        self.assertEqual(spec["setup"]["original"][1][1], "A")
        self.assertEqual(spec["bearings"][1][1], "NU205")
        f = analysis.static_template(
            t, {"case": LOAD, "cycle": "Test"}, native_spec=spec
        )
        root = core.read_xml(core.source(f, ".xml"))
        variables = analysis.check_driver(root)
        self.assertEqual(
            variables[0]["owner"], r"Sample\Shaft1 装配\Driver>>Test\Test05"
        )
        self.assertEqual(len(root.findall(".//Result")), 63)
        self.assertEqual(
            len(root.findall(".//Result[@name='isoTS16281ReferenceLifeSec']")), 5
        )
        self.assertIn("NU205", root.findall("./Case")[3].get("name"))
        self.assertTrue(
            any("Stage1@@齿轮 1_1 -> 齿轮 1_2" in n.get("name") for n in root)
        )
        root[0].set("name", r"Sample\Shaft3 装配\Driver>>Test\Test05")
        with self.assertRaises(ValueError):
            analysis.check_driver(root)

    def test_reject_unhandled_rollers(self):
        for override in [
            {"end": "fixed"},
            {"designation": "NUP205"},
            {"designation": "NJ205"},
        ]:
            with self.assertRaisesRegex(ValueError, "NU"):
                self.prepare(replacements=[{**ROLLER, **override}])

    @patch("romax_mcp.selection.candidates", return_value=([], []))
    def test_bad_catalogue(self, mock):
        with self.assertRaisesRegex(ValueError, "catalogue"):
            self.prepare(replacements=[ROLLER])

    @patch(
        "romax_mcp.selection.material",
        return_value={"selected": {"catalog": "Standard", "name": "Steel (Medium)"}},
    )
    def test_material_requires_exact_match(self, mock):
        with self.assertRaises(ValueError):
            self.prepare(shaft_material="Steel")
        _, s = self.prepare(shaft_material="Steel (Medium)")
        self.assertFalse(s["setup"]["allow_legacy_flange"])
        self.assertEqual(len(s["expected_offsets_mm"]), 10)

    @patch("romax_mcp.core.install", return_value=Path("."))
    @patch("romax_mcp.catalog.query")
    def test_exact_standard_ignores_prefix_matches(self, query, install):
        query.return_value = [
            {"catalog": "Other", "name": "Steel"},
            {"catalog": "Standard", "name": "Steel (High Tensile)"},
            {"catalog": "Standard", "name": "Steel"},
        ]
        self.prepare(shaft_material="Steel")
        query.return_value.append({"catalog": "Standard", "name": "Steel"})
        with self.assertRaisesRegex(ValueError, "unique exact"):
            self.prepare(shaft_material="Steel")

    def test_ports(self):
        with self.assertRaises(ValueError):
            self.prepare(load=LOAD, port_offsets_mm=(0, 111))
        with self.assertRaises(ValueError):
            self.prepare(port_offsets_mm=(1, 1), shaft_material="test")
        t, spec = self.prepare(load=LOAD, port_offsets_mm=(0, 65))
        self.assertEqual(spec["expected_offsets_mm"][-1][-1], 65)
        self.assertIsNone(t.ports)
        self.assertFalse(native.is_nu("NUP205"))

    @patch("romax_mcp.native.build")
    @patch("romax_mcp.native.verify", return_value={"ok": False})
    def test_mismatch_before_edit(self, check, build):
        r = server.romax_native_configure(
            "copy.rnx", configure.Setup(load=LOAD), train=example()
        )
        self.assertFalse(r["ok"])
        build.assert_not_called()
