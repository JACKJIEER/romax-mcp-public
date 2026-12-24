"""Multi-point checks with synthetic worksheet and driver data."""

import os
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import patch

from romax_mcp import core as c
from romax_mcp import review, sweep


def branch():
    return sweep.Branch(
        assembly="Test",
        case_name="A",
        limits=[{}, {}, {}],
        points=[
            {
                "name": "Load",
                "speed_rpm": 1000,
                "torque_nm": 10,
                "temperature_c": 60,
                "duration_h": 2,
            }
        ],
    )


def worksheet(t=10, n=1000, temp=60):
    return [
        ["运行时温度:", "", "C", str(temp)],
        ["所需寿命:", "", "hrs", "2"],
        ["所需寿命:", "cycles", "123", "345"],
        ["扭矩:", "Nm", str(t), "30"],
        ["为标定的转速:", "rpm", str(n), "-333"],
    ]


def limits():
    return review.ShaftLimits(
        min_fatigue=1.5,
        material={
            "name": "demo",
            "yield_mpa": 400,
            "ultimate_mpa": 650,
            "endurance_mpa": 200,
            "kf_bending": 1.2,
            "kt_bending": 1.5,
            "kt_axial": 1.2,
            "kt_torsion": 1.1,
        },
    )


def node(b, a, t):
    n = review.stress(b, a, t, limits().material)[2]
    return {
        "shaft": 1,
        "node": 1,
        "side": "R",
        "z_mm": 5,
        "fatigue_sf": n,
        "bending_mpa": b,
        "axial_mpa": a,
        "torsion_mpa": t,
    }


class SweepTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, ROMAX_WORKSPACE=tmp.name)
        env.start()
        self.addCleanup(env.stop)
        self.root = c.workspace()
        self.pt = branch().points[0]

    def test_conditions(self):
        first = sweep.operating(worksheet(), 1, self.pt)
        second = sweep.operating(worksheet(-30, -333), 2, self.pt, first)
        self.assertEqual(second["rpm"][0], -333)
        with self.assertRaisesRegex(ValueError, "intermediate torque"):
            sweep.operating(worksheet(30, -333), 2, self.pt, first)

    def test_native_temperature_and_hours(self):
        with self.assertRaisesRegex(ValueError, "temperature"):
            sweep.operating(worksheet(temp=70), 1, self.pt)
        rows = worksheet()
        rows[1][-1] = "3"
        with self.assertRaisesRegex(ValueError, "duration"):
            sweep.operating(rows, 1, self.pt)
        with self.assertRaises(ValueError):
            sweep.operating(worksheet() + worksheet(), 1, self.pt)

    def test_limits(self):
        for params in (
            {"min_bending": 0},
            {"min_contact": float("inf")},
            {"points": []},
            {"points": [self.pt] * 13},
            {"points": [self.pt, self.pt.model_copy(update={"name": "load"})]},
        ):
            with self.assertRaises(ValueError):
                sweep.Branch.model_validate({**branch().model_dump(), **params})

    def test_one_active_drive(self):
        pt = {
            "name": "Single",
            "right_rpm": 1000,
            "left_rpm": 1000,
            "right_nm": 12,
            "left_nm": 0,
            "temperature_c": 60,
            "duration_h": 1,
        }
        sweep.HousingPoints(points=[pt])
        c.save(self.root / "plan.json", {"point": pt, "twin": True})
        echo = {
            "Driver": [1000, 12, 999],
            "DriverL": [1000, 0, 888],
            "temperature_c": 60,
            "duration_h": 1,
        }
        c.save(self.root / "echo.json", echo)
        self.assertEqual(sweep.verify_echo(self.root, pt, True)["DriverL"], [1000, 0])
        c.save(self.root / "echo.json", {**echo, "DriverL": [1000, 12]})
        with self.assertRaisesRegex(ValueError, "Driver"):
            sweep.verify_echo(self.root, pt, True)
        with self.assertRaises(ValueError):
            sweep.HousingPoints(points=[{**pt, "right_nm": 0}])

    def test_goodman_inverse(self):
        v = node(-140, -4, 31)
        row = sweep.margin(v, limits())
        self.assertLess(row["margin_pct"], 0)
        m = limits().material.model_copy(
            update={"endurance_mpa": row["required_se_mpa"]}
        )
        self.assertAlmostEqual(review.stress(-140, -4, 31, m)[2], 1.5)
        self.assertIsNone(sweep.margin(v, review.ShaftLimits()))
        self.assertIsNone(sweep.margin(node(1, 450, 1), limits())["required_se_mpa"])

    def test_no_rounding_before_verdict(self):
        self.assertEqual(review.judge(1.4999, 1.5), "不满足")
        self.assertEqual(review.verdict(["不满足"], False), "试算未达标")

    def test_envelope(self):
        rows = [
            {"point": "A", "v": 1},
            {"point": "B", "v": 2},
            {"point": "C", "v": None},
        ]
        self.assertEqual(sweep.worst(rows, "v", True)["point"], "A")
        self.assertEqual(sweep.worst(rows, "v")["point"], "B")
        self.assertIsNone(sweep.worst(rows[2:], "v"))

    def test_independent_field_peaks(self):
        pts = [
            {
                "inputs": {"name": k},
                "max_um": u,
                "displacement": {"node": 1, "seat_u_mm": {"seat": [0.003, 0.004, 0]}},
                "centroid": {"max_mpa": s, "element": 2, "p99_mpa": 1},
            }
            for k, u, s in [("A", 5, 20), ("B", 4, 30)]
        ]
        g = sweep.summarize(self.root, pts, True)
        self.assertEqual(g["max_um"]["point"], "A")
        self.assertEqual(g["max_mpa"]["point"], "B")
        self.assertIn("seat,5.0", (self.root / "seats.csv").read_text("utf-8-sig"))

    def test_incomplete_and_resume(self):
        model = self.root / "model.rnx"
        model.write_bytes(b"demo")
        with patch.object(review, "desktop", side_effect=RuntimeError("save failed")):
            out = sweep.run("model.rnx", branch())
            self.assertFalse(out["ok"])
            self.assertNotIn("governing", out)
            with self.assertRaisesRegex(ValueError, "complete"):
                sweep.report(out["folder"], None, "test")
            resumed = sweep.resume(out["folder"])
            self.assertNotEqual(resumed["folder"], out["folder"])
            model.write_bytes(b"updated")
            with self.assertRaisesRegex(ValueError, "changed"):
                sweep.resume(out["folder"])

    def test_support_slopes(self):
        plan = {"seat_names": {}, "bearings": []}
        mapping = {}
        seats = {}
        for shaft in range(1, 7):
            for z in (50, -50):
                k = f"s{shaft}_{z}"
                plan["seat_names"][k] = "B" + k
                plan["bearings"].append([shaft, "B" + k])
                mapping[k] = {"position": [shaft * 10, 0, z]}
                seats[k] = [0.3 + z * 0.0001, -0.5, z * 0.0002]
        pt = {"inputs": {"name": "test"}, "displacement": {"seat_u_mm": seats}}
        lines, pairs = sweep.support_lines(plan, mapping, pt)
        self.assertAlmostEqual(lines[0]["slope_mrad"], 0.1)
        self.assertAlmostEqual(lines[0]["axial_um"], 20)
        self.assertEqual(len(pairs), 4)
        self.assertTrue(all(r["relative_mrad"] == 0 for r in pairs))
        seats["s5_50"][1] += 0.005
        _, pairs = sweep.support_lines(plan, mapping, pt)
        self.assertAlmostEqual(pairs[2]["relative_mrad"], 0.05)
        self.assertAlmostEqual(pairs[3]["relative_mrad"], 0.05)
        mapping["s1_50"]["position"][0] += 2
        with self.assertRaisesRegex(ValueError, "axis"):
            sweep.support_lines(plan, mapping, pt)

    def test_fe_solve_identity(self):
        c.save(self.root / "plan.json", {"case": "Base"})
        lines = ["部件静态挠度分析箱体 和工况 Base 完整的", "错误: 0"]
        c.save(self.root / "solve.json", lines)
        sweep.verify_solve(self.root, {"case": "Base"})
        with self.assertRaises(ValueError):
            sweep.verify_solve(self.root, {"case": "Wrong"})
        c.save(self.root / "solve.json", [lines[0], "错误: 2"])
        with self.assertRaises(ValueError):
            sweep.verify_solve(self.root, {"case": "Base"})

    def test_reject_rounded_zero(self):
        with self.assertRaisesRegex(ValueError, "torque"):
            sweep.operating(
                worksheet(t=0), 1, self.pt.model_copy(update={"torque_nm": 0.000001})
            )

    def test_invalid_source(self):
        with self.assertRaises(ValueError):
            sweep.previous("../runs/20260101-123456-branch-12345678")
        with self.assertRaises(ValueError):
            sweep.report(None, None, "empty")
        with self.assertRaises(ValueError):
            sweep.reuse(
                self.root, {"folder": "job", "points": [{"folder": "other"}]}, 0, False
            )
