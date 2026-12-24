"""v0.6 native design and rating safeguards. Synthetic records, no DT."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_selection import example

from romax_mcp import analysis, configure, detail, native, selection, server

flank = {
    "side": "left",
    "lead_crown_um": 2,
    "lead_slope_um": -2,
    "profile_crown_um": 4,
    "profile_slope_um": 0,
}
stage = {
    "pinion_shift": 0.12,
    "pinion": {"addendum_mm": 2, "flanks": [flank]},
    "wheel": {"addendum_mm": 1.85},
}
design = {"stages": [stage, stage], "mounting": "simple_fixed", "case_name": "Test"}
brand = {"manufacturer": "Sample", "designation": "AC"}
pair = {
    "shaft": 1,
    "kind": "angular_contact",
    "low": brand,
    "high": brand,
    "arrangement": "DB",
}


def table(i):
    mesh = f"齿轮 {i}_1 -> 齿轮 {i}_2"
    return [
        [f"ISO6336:2019 啮合结果总结: Test (Stage{i})"],
        ["啮合", "齿轮", "接触", "弯曲"],
        ["安全系数", "实际应力 (MPa)", "安全系数", "实际应力 (MPa)"],
        [mesh, f"齿轮 {i}_1", "1.2", "820", "2.2", "223.68"],
        [mesh, f"齿轮 {i}_2", "1.55", "812", "3.8", "128"],
        ["重合度总结："],
        ["警告：" + mesh],
        ["试验提醒"],
        ["ISO6336:2019 校核弯曲应力： " + mesh],
        ["实际弯曲应力：", "σF", "MPa", "223.68", "128"],
        ["安全系数", "SF", "2.2", "3.8"],
        ["实际接触应力", "σH", "MPa", "820", "812"],
        ["安全系数", "SH", "1.2", "1.55"],
    ]


class DesignTests(unittest.TestCase):
    def plan(self, rate=True, **extra):
        return detail.prepare(example(), detail.Design(**(design | extra)), rate)

    def test_height_includes_shift(self):
        p = self.plan()
        self.assertEqual(len(p["expected_offsets_mm"]), 12)
        g = p["detail"]["stages"][0]
        self.assertEqual(g["pinion"]["tip_mm"], 44)
        self.assertEqual(g["wheel"]["tip_mm"], 123.7)
        self.assertEqual(
            len(self.plan(False, case_name=None)["expected_offsets_mm"]), 10
        )

    def test_invalid(self):
        for args in [
            {"case_name": None},
            {"port_offsets_mm": [111, 2]},
            {"stages": [stage]},
            {"mounting": "other"},
        ]:
            with self.assertRaises(ValueError):
                self.plan(**args)
        for bad in [
            {"addendum_mm": -1},
            {"addendum_mm": 1, "flanks": [flank] * 2},
            {"addendum_mm": float("inf")},
        ]:
            with self.assertRaises(ValueError):
                self.plan(stages=[stage, stage | {"pinion": bad}])

    def test_sap_and_tip(self):
        rows = [
            ["齿轮:", "齿轮 1_1", "齿轮 1_2"],
            ["齿数:", "20", "60"],
            ["齿宽:(mm)", "16", "17"],
            ["变位系数:", "0.12", "-0.12"],
            ["齿顶圆直径:(mm)", "44 (输入)", "123.7 (输入)"],
            ["齿顶高:(mm)", "2", "1.85"],
            ["齿根圆直径:(mm)", "35", "115"],
            ["顶隙: (mm)", "0.3", "0.3"],
            ["法向模数: (mm)", "2"],
            ["法向压力角: (deg)", "20"],
            ["螺旋角: (deg)", "0"],
            ["成形直径至有效工作齿廓起始点(SAP)的间距: (mm)", "0.05", "0.2"],
        ]

        def check():
            return detail.geometry(
                rows,
                self.plan()["detail"]["stages"][0],
                example().pairs[0].model_dump(),
                1,
            )

        self.assertEqual(check()["tip_mm"], [44, 123.7])
        for idx in (1, 2, 3, 4, 5, 7, 8, 9, 10, 11):
            old = rows[idx][1]
            rows[idx][1] = "-1"
            with self.assertRaises(ValueError):
                check()
            rows[idx][1] = old

    def test_rating_roundtrip(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(os.environ, ROMAX_WORKSPACE=tmp),
        ):
            stages = []
            for i in (1, 2):
                rows, messages = detail.parse_rating(table(i), "Cycle", "Test", i)
                self.assertIn("试验提醒", messages)
                self.assertEqual(rows[0]["bending_mpa"], 223.68)
                self.assertEqual(rows[1]["contact_safety"], 1.55)
                stages.append({"rows": rows})
            d = detail.export(Path(tmp), stages)
            reread = analysis.rating_csv(d["csv"], "MPa", d["standard"])
            self.assertEqual(d["rows"], reread["rows"])
            self.assertEqual(d["minimum_bending_safety"], 2.2)
            self.assertEqual(d["minimum_contact_safety"], 1.2)

    def test_fail_closed(self):
        for r, col, value in (
            (0, 0, "Other"),
            (2, 1, "Pa"),
            (3, 1, "other"),
            (3, 3, "nil"),
            (4, 4, "nan"),
            (4, 5, "-14"),
            (9, 3, "999"),
        ):
            t = table(1)
            t[r][col] = value
            with self.assertRaises(ValueError):
                detail.parse_rating(t, "Cycle", "Test", 1)

    @patch("romax_mcp.native.build")
    @patch("romax_mcp.native.verify", return_value={"ok": False})
    def test_source_before_conversion(self, verify, build):
        r = server.romax_native_detail(
            "missing.rnx", detail.Design(**design), train=example()
        )
        self.assertFalse(r["rated"])
        build.assert_not_called()


class MountTests(unittest.TestCase):
    def make(self, record=None, rows=1, **options):
        match = {
            **brand,
            "bore_mm": 25,
            "od_mm": 52,
            "width_mm": 15,
            "bearing_class": selection.CLASSES["angular_contact"],
        }
        match.update(record or {})
        with (
            patch("romax_mcp.catalog.bearings", return_value={"matches": [match]}),
            patch(
                "romax_mcp.selection.candidates",
                return_value=([{"row_count": rows}], []),
            ),
        ):
            return configure.prepare(
                example(), configure.Setup(bearing_pairs=[pair | options])
            )

    def test_db_df(self):
        for arrangement, expected in (
            ("DB", ["positive", "negative"]),
            ("DF", ["negative", "positive"]),
        ):
            t, spec = self.make(arrangement=arrangement)
            self.assertEqual([b.axial for b in t.shafts[0].supports], expected)
            self.assertEqual(list(spec["setup"]["directions"].values()), expected)
            with self.assertRaises(ValueError):
                native.plan(t)

    def test_pair_guard(self):
        for args in [
            {"record": {"od_mm": 55}},
            {"record": {"bore_mm": 24}, "allow_envelope_change": True},
            {"rows": 2},
            {"kind": "tapered"},
            {"record": {"width_mm": 24}, "allow_envelope_change": True},
        ]:
            with self.assertRaises(ValueError):
                self.make(**args)

    def test_tapered_omission_is_opt_in(self):
        spec = {
            "setup": {"changes": {"1": "tapered"}},
            "bearings": [[1, "T"], [1, "A"]],
        }
        self.assertFalse(analysis.skip_reference_life(spec, 1))
        spec["setup"]["omit_tapered_reference_life"] = True
        self.assertTrue(analysis.skip_reference_life(spec, 1))
        self.assertFalse(analysis.skip_reference_life(spec, 2))

    def test_axial_order_is_spatial(self):
        t = example()
        # Fixed end first in the recipe but physically at the high coordinate.
        t.shafts[0].supports[0].x = 100
        t.shafts[0].supports[1].x = 10
        with patch("test_detail.example", return_value=t):
            updated, spec = self.make()
        self.assertEqual(
            spec["setup"]["directions"], {"1": "negative", "2": "positive"}
        )
        self.assertTrue(spec["bearings"][0][-1].endswith("_Neg"))
        self.assertEqual(
            detail.prepare(updated, detail.Design(**design), True)["bearings"],
            spec["bearings"],
        )
        self.assertEqual(t.shafts[0].supports[0].designation, "A")

    def test_not_both_replacement_and_pair(self):
        with self.assertRaisesRegex(ValueError, "conflicting"):
            configure.apply_pairs(
                example(), [configure.OpposedPair(**pair)], {"1": "radial_ball"}
            )

    def test_tapered_template(self):
        t, spec = self.make(
            kind="tapered", record={"bearing_class": selection.CLASSES["tapered"]}
        )
        duty = {
            "case": {
                "name": "Test",
                "speed_rpm": 1000,
                "torque_nm": 1,
                "duration_h": 1,
                "temperature_c": 60,
            },
            "cycle": "Cycle",
        }
        with (
            tempfile.TemporaryDirectory() as temp,
            patch.dict(os.environ, ROMAX_WORKSPACE=temp),
        ):
            for omit, n in ((False, 64), (True, 62)):
                spec["setup"]["omit_tapered_reference_life"] = omit
                file = analysis.static_template(t, duty, native_spec=spec)
                root = analysis.c.read_xml(analysis.c.source(file, ".xml"))
                self.assertEqual(len(root.findall(".//Result")), n)
                self.assertEqual(
                    len(root.findall(".//Result[@name='isoTS16281ReferenceLifeSec']")),
                    n - 58,
                )
