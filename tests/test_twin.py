"""Synthetic symmetric right and left trains and negative checks."""

import os
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import patch

from romax_mcp import core, twin
from romax_mcp.rexs import Train


def model():
    return Train.model_validate(
        {
            "name": "Dual",
            "shafts": [
                {
                    "origin": [5, 60 * i, 0],
                    "sections": [[80, 25], [10, 20]],
                    "supports": [
                        {
                            "x": x,
                            "width": 10,
                            "manufacturer": "Example",
                            "designation": "TestBearing",
                            "bore_mm": 25,
                            "od_mm": 52,
                            "axial": kind,
                        }
                        for x, kind in [(12, "both_directions"), (76, "no_direction")]
                    ],
                }
                for i in range(3)
            ],
            "pairs": [
                {
                    "x": x,
                    "teeth": [20, 40],
                    "widths": [10, 10],
                    "mn": 2,
                    "alpha_n_deg": 20,
                    "beta_deg": 0,
                }
                for x in (28, 51)
            ],
        }
    )


def power():
    return twin.Inputs(
        right=twin.Load(
            name="A", speed_rpm=600, torque_nm=4, duration_h=2, temperature_c=50
        ),
        left_speed_rpm=1200,
        left_torque_nm=7,
    )


class Twin(unittest.TestCase):
    def test_plan(self):
        t = model()
        combined, p = twin.plan(t, power())
        self.assertEqual(len(p["expected_offsets_mm"]), 24)
        self.assertEqual([p["mesh_starts"][str(i)] for i in range(1, 5)], [1, 2, 4, 5])
        self.assertEqual(len(t.shafts), 3)
        self.assertEqual(combined.shafts[3].origin, (-95, 0, 0))
        self.assertEqual(combined.shafts[3].sections[0], (10, 20))
        self.assertEqual(p["bearings"][6][3], 83)
        self.assertIn(["Stage3", "齿轮 3_2", 67], p["expected_offsets_mm"])
        self.assertEqual(p["ratio"], 4)

    def test_touching_or_overlapping(self):
        t = model()
        t.shafts[0].origin = (0, 0, 0)
        with self.assertRaises(ValueError):
            twin.plan(t, power())

    def test_match(self):
        _, p = twin.plan(model(), power())
        seats = {
            n: {
                "diameter_mm": 52,
                "centre_mm": [-60 * ((i - 1) % 3), p["origins_mm"][i - 1][2] + off, 0],
            }
            for i, _, _, off, _, n in reversed(p["bearings"])
        }
        self.assertEqual(twin.check_seats(p, seats), {k: k for k in seats})
        key = next(iter(seats))
        seats[key]["diameter_mm"] = 50
        with self.assertRaises(ValueError):
            twin.check_seats(p, seats)
        seats.pop(key)
        with self.assertRaises(ValueError):
            twin.check_seats(p, seats)

    def test_template(self):
        with TemporaryDirectory() as root, patch.dict(os.environ, ROMAX_WORKSPACE=root):
            out = twin.template(model(), power())
            self.assertEqual(
                [v["value"] for v in out["variables"]], [4, 10, 7, 20, 7200, 323.15]
            )
            self.assertIn(r"\Shaft4 装配\DriverL>>", out["variables"][2]["owner"])
            doc = core.read_xml(core.source(out["template"], ".xml"))
            self.assertEqual(len(doc.findall(".//Action")), 1)
            self.assertEqual(
                len(doc.findall(".//Result[@name='radialLoadMagnitude']")), 12
            )
            self.assertEqual(len(doc.findall(".//Result[@name='part1Torque']")), 4)

    def test_side_by_position(self):
        bearings = [
            {"bearing": f"B{i}_type", "radial_n": float(i)} for i in range(1, 13)
        ]
        pt = {"ok": True, "inputs": {"name": "Split"}, "bearings": bearings}
        pairs = twin.comparisons([pt, {"ok": False}])
        self.assertEqual(len(pairs), 6)
        self.assertEqual(pairs[0]["larger_radial_side"], "L")
        self.assertAlmostEqual(pairs[0]["relative_to_larger"], 6 / 7)
        bearings.reverse()
        with self.assertRaises(ValueError):
            twin.comparisons([pt])

    def test_single_motor(self):
        pt = twin.Point(
            name="A",
            right_rpm=900,
            left_rpm=600,
            right_nm=1,
            left_nm=0,
            duration_h=2,
            temperature_c=20,
        )
        self.assertEqual(list(pt.values().values()), [1, 15, 0, 10, 7200, 293.15])
        with self.assertRaises(ValueError):
            twin.Point.model_validate(pt.model_dump() | {"right_nm": 0})
        with self.assertRaises(ValueError):
            twin.study("unused", model(), power(), [pt, pt], 180)
