"""Numerical references and fail-closed checks for v0.8."""

import math
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from romax_mcp import core as c
from romax_mcp import detail
from romax_mcp import review as rv


def material():
    return rv.Material(
        name="test",
        yield_mpa=360,
        ultimate_mpa=600,
        endurance_mpa=200,
        kt_bending=1.5,
        kf_bending=1.25,
        kt_axial=1.0,
        kt_torsion=1.1,
    )


def make_point(name, duration=1):
    return rv.Point(
        name=name, duration_h=duration, temperature_c=55, torque_nm=1, speed_rpm=900
    )


def bearing(life):
    return {
        "staticSafetyFactor": (2, "none"),
        "radialLoadMagnitude": (25, "force"),
        "dynamicEquivLoad": (60, "force"),
        "referenceLifeSec": (life * 3600, "time"),
    }


def grid():
    return [
        [],
        ["实际总重合度:", "1.4"],
        ["计算值khbeta", "1.1"],
        ["", "齿面距离 (mm)", "滚动角 (deg)", "单位长度载荷 (N/mm)"],
        ["最大值:", "3", "10", "6"],
        [],
        [],
        [],
        ["", "", "1", "2", "3"],
        ["滚动角 (deg)", "5", "1", "6", "2"],
        ["10", "3", "4", "1"],
    ]


class Shafts(unittest.TestCase):
    def test_rotation_steady_torque(self):
        vm, nstat, nfat = rv.stress(-40, -15, -20, material())
        self.assertAlmostEqual(vm, math.sqrt(55**2 + 3 * 20**2))
        self.assertAlmostEqual(nstat, 360 / math.sqrt(75**2 + 3 * 22**2))
        self.assertAlmostEqual(
            nfat, 1 / (50 / 200 + math.sqrt(15**2 + 3 * 22**2) / 600)
        )
        self.assertEqual(rv.stress(0, 0, 0, material()), (0, None, None))
        self.assertEqual(rv.stress(10, 0, 0, None), (10, None, None))

    def test_material_rejected(self):
        for update in [
            {"kt_bending": 1},
            {"ultimate_mpa": 250},
            {"endurance_mpa": math.inf},
        ]:
            with self.assertRaises(ValueError):
                rv.Material(**(material().model_dump() | update))

    def test_side_envelope_and_chord(self):
        d = [
            ["工况名称:", "Shaft1 (A)"],
            ["失败:", "0"],
            ["位置 (mm)", "", "0", "20"],
            [
                "节点",
                "偏置距",
                "径向",
                "X",
                "Y",
                "Z",
                "关于X的斜率",
                "关于Y的斜率",
                "关于Z轴的扭转",
            ],
            ["", "(mm)"] + ["(um)"] * 4 + ["(mrad)"] * 3,
        ]
        for i, y in enumerate((1, 6, 3)):
            d.append([str(i + 1), str(i * 10), str(y), "0", str(y), "0", "0", "0", "0"])
        d.extend(
            [
                [
                    "节点",
                    "偏置距",
                    "左侧弯曲",
                    "右侧弯曲",
                    "",
                    "拉应力(左)",
                    "拉应力(右)",
                    "",
                    "左向扭转",
                    "右向扭转",
                ],
                [
                    "",
                    "(mm)",
                    "(MPa)",
                    "(MPa)",
                    "",
                    "(MPa)",
                    "(MPa)",
                    "",
                    "(MPa)",
                    "(MPa)",
                ],
            ]
        )
        for i in range(3):
            d.append([str(i + 1), str(i * 10), "10", "0", "", "0", "0", "", "0", "5"])
        a, data = rv.shaft(d, 1, "A", rv.ShaftLimits())
        self.assertEqual(len(data), 6)
        self.assertEqual(a["deflection_um"], 4)
        self.assertEqual(a["peak"]["vm_mpa"], 10)
        d[-1][1] = "19"
        with self.assertRaises(ValueError):
            rv.shaft(d, 1, "A", rv.ShaftLimits())

    def test_warnings_block_pass_but_preserve_failure(self):
        self.assertEqual(rv.verdict(["满足"], True, ["warning"]), "待确认")
        self.assertEqual(rv.verdict(["不满足"], True, ["warning"]), "不合格")
        self.assertEqual(rv.verdict(["不满足"], False), "试算未达标")

    def test_decision(self):
        self.assertEqual(rv.verdict(["满足"], False), "待确认")
        self.assertEqual(rv.verdict(["满足", "待确认"], True), "待确认")
        self.assertEqual(rv.verdict(["满足", "不满足"], True), "不合格")
        self.assertEqual(rv.verdict(["满足"], True), "合格")
        self.assertEqual(rv.judge(None, 1), "待确认")
        self.assertEqual(rv.judge(1, 1), "满足")


class Spectrum(unittest.TestCase):
    def test_duration_weighting(self):
        cfg = rv.Spectrum(
            points=[make_point("A", 1), make_point("B", 3)],
            target_h=1000,
            min_static_sf=1.5,
        )
        a = bearing(1000)
        b = bearing(3000)
        a["isoTS16281ReferenceLifeSec"] = (3600, "time")
        totals, details = rv.bearings([{"br": a}, {"br": b}], cfg, {"br"})
        self.assertAlmostEqual(totals[0]["equivalent_h"], 2000)
        self.assertAlmostEqual(totals[0]["target_damage"], 0.5)
        self.assertEqual(details[1]["share"], 0.75)
        cfg.basis = "isoTS16281ReferenceLifeSec"
        totals, _ = rv.bearings([{"br": a}, {"br": b}], cfg, {"br"})
        self.assertIsNone(totals[0]["equivalent_h"])
        self.assertEqual(totals[0]["checks"]["life"], "待确认")

    def test_partial_and_units(self):
        cfg = rv.Spectrum(points=[make_point("A")], target_h=100)
        for rows in (
            [],
            [{"br": bearing(0)}],
            [{"br": bearing(1) | {"referenceLifeSec": (100, "force")}}],
        ):
            with self.assertRaises(ValueError):
                rv.bearings(rows, cfg, {"br"})
        with self.assertRaises(ValueError):
            rv.Spectrum(points=[make_point("A")] * 2, target_h=1000)
        with self.assertRaises(ValueError):
            make_point("bad", 0)

    def test_failed_spectrum_never_reports_life(self):
        with TemporaryDirectory() as td, patch.dict(os.environ, ROMAX_WORKSPACE=td):
            Path(td, "m.rnx").write_bytes(b"example")
            Path(td, "c.xml").write_text(
                r"""<ParametricModification><Case name="Box\Shaft1 Assembly\Driver&gt;&gt;Cycle\A"><Variable name="torque" unit="momentTorque" value="1"/><Variable name="speed" unit="speedRotation" value="10"/></Case><Case name="Box&gt;&gt;Cycle\A"><Variable name="time" unit="time" value="3600"/><Variable name="temperature" unit="temperature" value="315"/><Action name="runStaticAnalysisNotify"/></Case><Case name="Box\B&gt;&gt;Cycle\A\A"><Result name="referenceLifeSec" unit="time"/></Case></ParametricModification>""",
                encoding="utf8",
            )
            cfg = rv.Spectrum(points=[make_point("A"), make_point("B")], target_h=1000)
            with patch.object(
                c,
                "batch",
                side_effect=[
                    {"ok": True, "results": []},
                    {"ok": False, "errors": ["fail"]},
                ],
            ):
                out = rv.spectrum("m.rnx", "c.xml", cfg, 30)
                self.assertFalse(out["ok"])
                self.assertNotIn("bearings", out)
                self.assertEqual(out["attempted"], 2)

    def test_wrong_assembly_or_duty_rejected_before_run(self):
        with TemporaryDirectory() as td, patch.dict(os.environ, ROMAX_WORKSPACE=td):
            Path(td, "m.rnx").write_bytes(b"test")
            cfg = rv.Spectrum(points=[make_point("A")], target_h=1000)
            for owner in (r"Other\B>>Duty\A\A", r"Box\B>>Duty\A\B"):
                xml = (
                    r'<ParametricModification><Case name="'
                    + owner
                    + r'"><Result name="referenceLifeSec"/></Case></ParametricModification>'
                )
                Path(td, "c.xml").write_text(xml, encoding="utf8")
                with (
                    patch.object(
                        rv.analysis,
                        "check_driver",
                        return_value=[{}, {}, {"owner": r"Box>>Duty\A"}],
                    ),
                    patch.object(c, "batch") as run,
                ):
                    with self.assertRaisesRegex(ValueError, "bearing outputs"):
                        rv.spectrum("m.rnx", "c.xml", cfg, 30)
                    run.assert_not_called()

    def test_mesh(self):
        m = rv.Mesh(pinion_teeth=20, wheel_teeth=60, centre_mm=100)
        r = rv.mesh_check(
            {
                r"A\Stage1@@x": {"drivingForceTangential": (-40, "force")},
                r"A\Stage2@@x": {"drivingForceTangential": (120, "force")},
            },
            make_point("A"),
            [m, m],
        )
        self.assertEqual([t["relative"] for t in r], [0, 0])


class Contact(unittest.TestCase):
    def test_chart(self):
        v = rv.contact(grid())
        self.assertEqual(v["edge_n_mm"], 3.0)
        self.assertEqual(v["peak_n_mm"], 6.0)
        self.assertEqual(v["contact_ratio"], 1.4)
        for i, j, x in [
            (10, 2, "-2"),
            (8, 3, "1"),
            (4, 3, "9"),
            (3, 3, "N/m"),
            (10, 2, "NaN"),
        ]:
            d = grid()
            d[i][j] = x
            with self.assertRaises(ValueError):
                rv.contact(d)

    def test_choice(self):
        a = rv.contact(grid())
        b = a | {"khbeta": 1.01}
        for candidate in (
            b | {"peak_n_mm": 8},
            b | {"edge_n_mm": 3.1},
            b | {"contact_ratio": 1.39},
            a | {"khbeta": 1.09999},
        ):
            self.assertIs(rv.select_best([a, candidate]), a)
        self.assertIs(rv.select_best([a, b]), b)

    def test_duplicate_flanks(self):
        mod = detail.Flank(
            side="left",
            lead_crown_um=1,
            lead_slope_um=0,
            profile_crown_um=0,
            profile_slope_um=0,
        )
        with self.assertRaises(ValueError):
            rv.Lead(assembly="Box", case_name="A", stage=1, candidates=[mod] * 2)

    def test_input_scope(self):
        with self.assertRaises(ValueError):
            rv.artifact("../fake", "shafts")


class Report(unittest.TestCase):
    def test_different_source_or_case(self):
        sh = {"sha256": "a", "request": {"case_name": "A", "assembly": "Box"}}
        for sig, owner in [
            ("b", r"Box>>Duty\A"),
            ("a", r"Box>>Duty\B"),
            ("a", r"Other>>Duty\A"),
        ]:
            sp = {"sha256": sig, "variables": [{}, {}, {"owner": owner}]}
            with (
                patch.object(rv, "artifact", side_effect=[sh, sp]),
                self.assertRaisesRegex(ValueError, "Mixed model"),
            ):
                rv.report("sh", "sp", [], None, "test", rv.ReportCriteria())

    def test_changed_model(self):
        with TemporaryDirectory() as td, patch.dict(os.environ, ROMAX_WORKSPACE=td):
            folder = c.job("shafts")
            c.save(
                folder / "summary.json",
                {
                    "kind": "shafts",
                    "folder": c.relative(folder),
                    "ok": True,
                    "sha256": "changed",
                },
            )
            (folder / "source.rnx").write_bytes(b"test")
            with self.assertRaisesRegex(ValueError, "Model copy changed"):
                rv.artifact(c.relative(folder), "shafts")

    def test_edited_station(self):
        with TemporaryDirectory() as td, patch.dict(os.environ, ROMAX_WORKSPACE=td):
            folder = c.job("shafts")
            (folder / "nodes.csv").write_text("z_mm\n9\n", encoding="utf8")
            request = {"case_name": "A", "assembly": "Box", "limits": [{}, {}, {}]}
            sh = {
                "folder": c.relative(folder),
                "request": request,
                "shafts": [],
                "warnings": [],
                "csv": c.relative(folder / "nodes.csv"),
            }
            with (
                patch.object(
                    rv, "shaft_results", return_value=([], [{"z_mm": 10}], [])
                ),
                self.assertRaisesRegex(ValueError, "stations"),
            ):
                rv.verify_sources(sh, {})
