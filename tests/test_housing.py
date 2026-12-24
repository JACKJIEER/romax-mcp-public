"""Pure parameter tests and optional numeric readback checks."""

import importlib.util
import tempfile
import unittest
from pathlib import Path

from romax_mcp import core, housing


def design(**kw):
    return housing.Design(
        **(
            dict(
                parts=["case"],
                bearings=["b1", "b2"],
                interfaces=["b1"],
                mounts=[dict(centre_yz_mm=[0, 5], x_span_mm=[0, 10], diameter_mm=12)],
                mesh_mm=3,
                young_mpa=70000,
                poisson=0.33,
                density_kg_m3=2700,
            )
            | kw
        )
    )


class Housing(unittest.TestCase):
    def test_invalid(self):
        for args in (
            dict(parts=["case", "case"]),
            dict(bearings=["case"]),
            dict(interfaces=["b3"]),
            dict(interfaces=["b1", "b1"]),
            dict(mesh_mm=5),
            dict(young_mpa=float("nan")),
            dict(poisson=0.5),
            dict(include="other.dat"),
        ):
            with self.subTest(args=args), self.assertRaises(ValueError):
                design(**args)
        for path in (
            "../runs/test",
            "job.dat",
            "runs/20260912-120000-housing-12345678/../../foo",
        ):
            with self.assertRaises(ValueError):
                housing.copy_mesh(path, Path("."))

    def test_mounts(self):
        bore = dict(axis="X", centre=[0, 5], span=[0, 10], diameter=12)
        geo = dict(bodies={"case": dict(bores=[bore])})
        housing.check_mounts(geo, design())
        bore.update(axis="Z")
        with self.assertRaises(ValueError):
            housing.check_mounts(geo, design())

    @unittest.skipUnless(importlib.util.find_spec("numpy"), "optional housing extra")
    def test_readback(self):
        import numpy as np

        with tempfile.TemporaryDirectory() as temp:
            p = Path(temp)
            np.savez(p / "mesh.npz", xyz=np.array([[1, 2, 3], [3, 4, 5]]), fixed=[0])
            mapping = dict(b1=dict(node=3, position=[1, 2, 3]))
            row = np.array(
                [
                    [1, -1, 3, 2, 0, 0, 0, 0, 0, 0],
                    [2, -3, 5, 4, 0.003, 0.004, 0, 0, 0, 0],
                    [3, 1, 2, 3, 0, 0, 0, 0, 0, 0],
                ]
            )

            def evaluate():
                np.savetxt(
                    p / "displacement.csv", row, delimiter=",", header="first\nsecond"
                )
                return housing.displacement(p, mapping)

            self.assertAlmostEqual(evaluate()["max_mm"], 0.005)
            for i, j, value in [
                (0, 4, 0.0001),
                (1, 0, 1),
                (2, 2, 5),
                (1, 5, float("nan")),
            ]:
                old = row[i, j]
                row[i, j] = value
                with self.assertRaises(ValueError):
                    evaluate()
                row[i, j] = old

    @unittest.skipUnless(importlib.util.find_spec("numpy"), "optional housing extra")
    def test_centroid(self):
        import numpy as np

        xyz = (
            np.array(
                [
                    [0, 0, 0],
                    [1, 0, 0],
                    [1, 1, 0],
                    [0, 1, 0],
                    [0, 0, 1],
                    [1, 0, 1],
                    [1, 1, 1],
                    [0, 1, 1],
                ],
                dtype=float,
            )
            * 3
        )

        def vm(u):
            return housing.centroid_vm(
                u, np.arange(8).reshape(1, 8), 3.0, 70000.0, 0.33
            )[0]

        rigid = np.cross([0.003, 0.002, 0.001], xyz) + [1.0, -3.0, 4.0]
        self.assertAlmostEqual(vm(rigid), 0.0)
        self.assertAlmostEqual(vm(xyz * [0.001, -0.00033, -0.00033] + rigid), 70.0)
        self.assertAlmostEqual(vm(xyz * 0.002), 0.0)

    def test_offset_input(self):
        from pydantic import TypeAdapter

        values = TypeAdapter(housing.Offsets)
        self.assertEqual(values.validate_python({"B4": 6.5}), {"B4": 6.5})
        for d in ({"B0": 0}, {"B1": float("nan")}, {"B6": -1}):
            with self.assertRaises(ValueError):
                values.validate_python(d)

    def test_source_scope(self):
        for source in ("../drive.step", "C:/drive.step", "//drive/share/drive.step"):
            with self.assertRaises(ValueError):
                core.source(source, ".step")
