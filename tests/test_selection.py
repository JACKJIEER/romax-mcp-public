"""Synthetic catalogue tests. No desktop or proprietary files."""

import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from romax_mcp import selection as sel
from romax_mcp.rexs import Train


def example():
    return Train.model_validate(
        {
            "name": "Sample",
            "shafts": [
                {
                    "origin": [0, y, 0],
                    "sections": [[110, 25]],
                    "supports": [
                        {
                            "x": x,
                            "bore_mm": 25,
                            "od_mm": 52,
                            "width": 15,
                            "manufacturer": "Sample",
                            "designation": "A",
                            "axial": side,
                        }
                        for x, side in [(10, "both_directions"), (100, "no_direction")]
                    ],
                }
                for y in (0, 80, 160)
            ],
            "pairs": [
                {
                    "x": x,
                    "teeth": [20, 60],
                    "widths": [16, 17],
                    "mn": 2,
                    "alpha_n_deg": 20,
                    "beta_deg": 0,
                }
                for x in (40, 70)
            ],
        }
    )


class SelectionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        env = patch.dict(
            os.environ, ROMAX_WORKSPACE=str(root / "work"), ROMAX_INSTALL=str(root)
        )
        env.start()
        self.addCleanup(env.stop)
        db = root / "catalogs"
        db.mkdir()
        conn = sqlite3.connect(db / "vendor.db")
        conn.execute(
            "create table Bearings(catalog,designation,bore,od,width,realClass,dynamicCapacity,rows)"
        )
        conn.executemany(
            "insert into Bearings values (?,?,.025,.052,.015,?,?,1)",
            [
                ("Sample", "A", sel.BALL, 1000),
                ("Sample", "B", sel.BALL, 1100),
                ("Other", "C", sel.BALL, 1200),
                ("Sample", "D", sel.CLASSES["angular_contact"], 5000),
            ],
        )
        conn.commit()
        conn.close()
        conn = sqlite3.connect(db / "RomaxShaftMaterials.db")
        conn.execute(
            "create table ShaftMaterial(catalog,name,materialType,youngsMod,density)"
        )
        conn.executemany(
            "insert into ShaftMaterial values ('Example',?,'steel',207e9,?)",
            [("Steel A", 7800), ("Steel B", 7900)],
        )
        conn.commit()
        conn.close()

    def test_native_shortlist(self):
        original = example()
        r = sel.select(
            original,
            sel.Strategy(
                stage_angles=(-20, 25),
                mounting="fixed_high",
                bearing_goal="highest_dynamic",
            ),
        )
        self.assertTrue(r["ok"])
        self.assertEqual(original.shafts[0].supports[0].designation, "A")
        self.assertEqual(r["bearings"][0]["selected"]["designation"], "B")
        self.assertEqual(r["bearings"][0]["x_mm"], 100)
        self.assertAlmostEqual(r["stages"][0]["mn"], 1.87938524)
        self.assertEqual(r["stages"][1]["style"], "helical")

    def test_preferences_and_missing(self):
        t = example()
        r = sel.select(
            t,
            sel.Strategy(
                manufacturer_order=["Other", "Sample"], bearing_goal="highest_dynamic"
            ),
        )
        self.assertEqual(r["bearings"][0]["selected"]["manufacturer"], "Other")
        for rule in [{"manufacturer_order": ["Missing"]}, {"min_dynamic_n": 1400}]:
            result = sel.select(t, sel.Strategy(**rule))
            self.assertFalse(result["ok"])
            self.assertNotIn("recipe", result)

    def test_types(self):
        seat = sel.Seat(bore_mm=25, od_mm=52, width_mm=15, kind="angular_contact")
        matches = sel.options(seat, 10)
        self.assertEqual(matches["count"], 1)
        self.assertFalse(matches["matches"][0]["native_candidate"])
        seat.width_mm = 14
        self.assertEqual(sel.options(seat, 10)["count"], 0)

    def test_material_ambiguity(self):
        rule = sel.MaterialFilter(name_contains="Steel")
        self.assertIsNone(sel.material("shaft", rule)["selected"])
        rule.priority = "low_density"
        m = sel.material("shaft", rule)
        self.assertEqual(m["selected"]["name"], "Steel A")
        self.assertFalse(m["assigned"])

    def test_gear_policies(self):
        with self.assertRaises(ValueError):
            sel.select(example(), sel.Strategy(gear_goal="helical"))
        t = example()
        t.pairs[0].beta_deg = -23
        r = sel.select(t, sel.Strategy(gear_goal="avoid_gear_thrust"))
        self.assertEqual(r["stages"][0]["beta_deg"], 0)
        self.assertEqual(r["stages"][0]["mn"], 2)

    def test_unsupported_designation_cannot_be_substituted(self):
        t = example()
        t.shafts[0].supports[0].designation = "D"
        result = sel.select(t, sel.Strategy())
        self.assertFalse(result["ok"])
        self.assertNotIn("recipe", result)

    def test_mounting_and_replay(self):
        result = sel.select(example(), sel.Strategy(mounting="nearest_mesh"))
        self.assertEqual([x["x_mm"] for x in result["bearings"][::2]], [10, 10, 100])
        self.assertTrue(any("Locating end" in s for s in result["notes"]))
        folder = sel.core.workspace() / result["folder"]
        replay = Train.model_validate_json((folder / "recipe.json").read_text("utf8"))
        self.assertEqual(sel.native.plan(replay)["ratio"], 9)
        self.assertEqual(replay.shafts[2].supports[0].axial, "both_directions")
        original = Train.model_validate_json((folder / "input.json").read_text("utf8"))
        self.assertEqual(original.shafts[2].supports[0].x, 10)

    def test_no_material_substitution(self):
        result = sel.select(
            example(), sel.Strategy(shaft_material={"name_contains": "NoGrade"})
        )
        self.assertFalse(result["ok"])
        self.assertIsNone(result["materials"]["shaft"]["selected"])
        self.assertNotIn("recipe", result)

    def test_overlap_and_invalid_dimensions(self):
        t = example()
        t.pairs[1].x = 42
        with self.assertRaisesRegex(ValueError, "overlap"):
            sel.select(t, sel.Strategy())
        with self.assertRaisesRegex(ValueError, "OD"):
            sel.options(sel.Seat(bore_mm=50, od_mm=49, width_mm=14), 10)

    def test_offset_audit_is_identity_based(self):
        spec = sel.native.plan(example())
        rows = {".": ["SSDGearbox{'/Sample'}"], "Sample": []}
        for owner, label, offset in spec["expected_offsets_mm"]:
            key = "Sample" + chr(92) + owner
            shaft = owner.startswith("Shaft")
            if key not in rows:
                root_class = "SSDShaftAssembly" if shaft else "SSDConceptHelicalGearSet"
                rows["Sample"].append(root_class + "{'/Sample/" + owner + "'}")
                rows[key] = []
                if shaft:
                    rows[key].append(
                        "SSDShaft{'/Sample/" + owner + "/" + owner.split()[0] + "'}"
                    )
            cls = "SSDBearing" if shaft else "SSDConceptHelicalGear"
            rows[key].insert(
                0,
                cls
                + "{'/Sample/"
                + owner
                + "/"
                + label
                + "'} offset = "
                + str(offset / 1000),
            )

        def check():
            return sel.native.audit(
                spec,
                {
                    "ok": True,
                    "results": [
                        {"owner": k, "name": "parts", "value": " ".join(v)}
                        for k, v in rows.items()
                    ],
                },
            )

        self.assertEqual(len(check()), 10)
        stage = rows["Sample" + chr(92) + "Stage1"]
        stage.append(stage[0])
        with self.assertRaises(ValueError):
            check()
        stage.pop()
        stage[0] = stage[0].split("=")[0] + "= 0"
        with self.assertRaises(ValueError):
            check()
