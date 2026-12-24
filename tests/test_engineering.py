"""Local protocol and model checks. Catalogue and ratings are synthetic fixtures."""

import csv
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from romax_mcp import analysis, core, server
from romax_mcp.duty import Load
from romax_mcp.rexs import Train, make

ROOT = Path(__file__).resolve().parents[1]
POINT = {
    "name": "Check",
    "speed_rpm": 1200,
    "torque_nm": 1.2,
    "duration_h": 0.5,
    "temperature_c": 25,
}
FIELDS = [
    "Dutycycle_name",
    "Loadcase_name",
    "Gear_name",
    "GearMesh_name",
    *analysis.RATING_FIELDS,
]


def sample():
    t = json.loads((ROOT / "examples/single-stage.json").read_text("utf8"))
    t["ports"] = {"input_x": 0, "output_x": 110}
    for index, shaft in enumerate(t["shafts"]):
        shaft["supports"] = [
            {
                "x": x,
                "width": 14,
                "manufacturer": "Example",
                "designation": f"Test{index}",
                "bore_mm": shaft["sections"][0][1],
                "od_mm": 50,
                "axial": "both_directions" if x == 12 else "no_direction",
            }
            for x in [12, 98]
        ]
    return t


class Checks(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.base = Path(d.name)
        self.env = {
            "ROMAX_WORKSPACE": d.name,
            "ROMAX_INSTALL": d.name,
            "ROMAX_ENABLE_DESKTOP": "0",
            "PYTHONUTF8": "1",
        }
        settings = patch.dict(os.environ, self.env)
        settings.start()
        self.addCleanup(settings.stop)
        cat = self.base / "catalogs"
        cat.mkdir()
        db = sqlite3.connect(cat / "Test.db")
        db.execute("CREATE TABLE Bearings(catalog,designation,bore,od,width,realClass)")
        db.executemany(
            "INSERT INTO Bearings VALUES('Example',?,?,0.05,0.014,'SSDRadialBallBearingType')",
            [("Test0", 0.020), ("Test1", 0.025)],
        )
        db.commit()
        db.close()
        self.t = Train.model_validate(sample())
        core.save(self.base / "demo.json", sample())
        self.point = Load.model_validate(POINT)

    def test_catalogue_readonly(self):
        file = self.base / "catalogs/Test.db"
        initial = file.read_bytes()
        self.assertEqual(
            server.romax_bearing("Test0", "Example")["matches"][0]["bore_mm"], 20
        )
        self.assertFalse(server.romax_bearing("Test0", "Unknown")["matches"])
        self.assertFalse(server.romax_bearing("' OR 1=1 --")["matches"])
        self.assertEqual(file.read_bytes(), initial)

    def test_support_and_port_geometry(self):
        report = server.romax_validate(recipe="demo.json")
        self.assertTrue(report["ready_for_loadcase"])
        self.assertEqual(report["ratio"], 3)
        root, _ = make(self.t)
        self.assertEqual(
            len(
                root.findall(
                    'components/component[@type="rolling_bearing_with_catalog_geometry"]'
                )
            ),
            4,
        )
        self.assertEqual(
            len(root.findall('components/component[@type="external_load"]')), 2
        )
        self.t.ports.output_x = 110.5
        with self.assertRaises(ValueError):
            make(self.t)

    def test_bad_seat_blocks_import(self):
        self.t.shafts[0].supports[0].bore_mm = 21
        with patch("romax_mcp.server.convert") as launch:
            report = server.romax_loadcase(self.point, train=self.t, solve=True)
            self.assertFalse(report["ok"])
            self.assertGreaterEqual(len(report["preflight"]["errors"]), 2)
            launch.assert_not_called()

    def test_restraint_and_ports(self):
        self.t.ports = None
        self.assertFalse(server.romax_loadcase(self.point, train=self.t)["ok"])
        self.t.shafts[0].supports[0].axial = "positive"
        self.assertFalse(server.romax_validate(train=self.t)["ok"])

    def test_gap_and_overlap(self):
        self.t.pairs[0].x = 29.04
        report = analysis.inspect_train(self.t)
        self.assertTrue(any("0.04 mm" in s for s in report["notes"]))
        self.t.pairs[0].x = 28
        self.assertFalse(analysis.inspect_train(self.t)["ok"])

    def template(self):
        return analysis.static_template(self.t, {"cycle": "Cycle", "case": POINT})

    def test_control_and_units(self):
        tree = core.read_xml(core.source(self.template(), ".xml"))
        self.assertEqual(
            [v["value"] for v in analysis.check_driver(tree)], [1.2, 20, 1800, 298.15]
        )
        self.assertEqual(len(tree.findall(".//Result")), 38)
        tree[0].set("name", "Wrong")
        with self.assertRaises(ValueError):
            analysis.check_driver(tree)

    def test_known_units(self):
        self.assertEqual(
            analysis.converted(
                {"name": "speed", "unit": "speedRotation", "value": "-5"}
            ),
            {"rpm": -300},
        )
        self.assertEqual(
            analysis.converted(
                {"name": "referenceLifeSec", "unit": "time", "value": "7200"}
            ),
            {"hours": 2},
        )
        self.assertEqual(
            analysis.converted({"name": "speed", "unit": "other", "value": "5"}), {}
        )

    def test_typed_study(self):
        (self.base / "stub.rnx").write_bytes(b"stub")

        def fake_batch(src, root, folder, timeout):
            folder.mkdir()
            return {"ok": folder.name == "case_000"}

        points = [
            self.point,
            self.point.model_copy(update={"speed_rpm": 600, "name": "B"}),
        ]
        with patch("romax_mcp.core.batch", side_effect=fake_batch) as batch:
            a = server.romax_study("stub.rnx", self.template(), operating_points=points)
            self.assertFalse(a["ok"])
            self.assertEqual(a["succeeded"], 1)
            self.assertEqual(batch.call_args_list[1].args[1][0][1].get("value"), "10.0")
            self.assertEqual(a["last_case"]["operating_point"]["name"], "B")
        with self.assertRaises(ValueError):
            server.romax_study(
                "stub.rnx", self.template(), cases=[{}], operating_points=points
            )

    def test_reject_malformed_load(self):
        for key, val in (
            ("torque_nm", 0),
            ("duration_h", -1),
            ("speed_rpm", float("inf")),
            ("temperature_c", -273.15),
            ("name", "a\\b"),
        ):
            with self.assertRaises(ValueError):
                Load.model_validate({**POINT, key: val})

    def test_failed_cases_and_paging(self):
        core.save(
            self.base / "study.json",
            [
                {"ok": True, "results": [{"value": "12"}, {"value": "13"}]},
                {"ok": False, "results": [{"value": "不可用"}]},
                {"ok": False, "errors": ["timeout"]},
            ],
        )
        a = server.romax_results("study.json", limit=1)
        self.assertFalse(a["ok"])
        self.assertEqual(a["valid_count"], 2)
        self.assertEqual(a["next_offset"], 1)
        self.assertEqual(
            server.romax_results("study.json", 1)["rows"][0]["result"]["value"], "13"
        )
        self.assertIn("timeout", str(a["issues"]))

    def rating(self, value):
        with (self.base / "fixture.csv").open(
            "w", encoding="utf-8-sig", newline=""
        ) as f:
            w = csv.writer(f)
            w.writerow(FIELDS)
            w.writerow(["A", "B", "C", "D", value, 5000000, 1.7, 1.5])

    def test_invalid_rating(self):
        for bad in ["", "nil", "nan", -1]:
            self.rating(bad)
            with self.assertRaises(ValueError):
                server.romax_gear_rating("fixture.csv", "MPa", "test")

    async def test_stdio_engineering(self):
        self.rating(2000000)
        p = StdioServerParameters(
            command=sys.executable, args=[str(ROOT / "run_server.py")], env=self.env
        )
        async with stdio_client(p) as (rx, tx), ClientSession(rx, tx) as s:
            await s.initialize()
            self.assertEqual(len((await s.list_tools()).tools), 40)

            async def ask(name, **kwargs):
                r = await s.call_tool("romax_" + name, kwargs)
                self.assertFalse(r.isError, r.content[0].text)
                return r.structuredContent or json.loads(r.content[0].text)

            self.assertTrue((await ask("validate", recipe="demo.json"))["ok"])
            t = sample()
            del t["ports"]
            self.assertFalse((await ask("loadcase", train=t, load=POINT))["ok"])
            a = await ask(
                "gear_rating",
                file="fixture.csv",
                pressure_unit="Pa",
                standard="synthetic test",
            )
            self.assertEqual(a["rows"][0]["bending_mpa"], 2)
            self.assertEqual(a["minimum_contact_safety"], 1.5)
            self.assertTrue((self.base / a["report"]).is_file())
