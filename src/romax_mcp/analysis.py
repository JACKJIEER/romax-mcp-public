"""Engineering preflight and small, explicitly scoped native result requests."""

import csv
import itertools
import json
from math import isfinite, prod

from lxml import etree as E

from . import catalog
from . import core as c
from .rexs import RollingSupport, Train, describe, make


def read_train(recipe):
    return Train.model_validate_json(c.source(recipe, ".json").read_text("utf-8-sig"))


def inspect_train(t):
    root, centres = make(t)
    info = describe(root)
    errors = []
    notes = []
    matches = {}
    for i, shaft in enumerate(t.shafts, 1):
        left = shaft.origin[0]
        lands = []
        for length, d in shaft.sections:
            lands.append((left, left + length, d))
            left += length
        spans = []
        for j, b in enumerate(shaft.supports, 1):
            label = f"Shaft{i}_B{j}"
            low, high = b.x - b.width / 2, b.x + b.width / 2
            spans.append((low, high, label))
            if not isinstance(b, RollingSupport):
                notes.append(label + ": stiffness support, no catalogue rating")
                continue
            key = (b.designation, b.manufacturer)
            if key not in matches:
                matches[key] = catalog.bearings(*key)["matches"]
            exact = [
                a
                for a in matches[key]
                if a["bearing_class"] == "SSDRadialBallBearingType"
                and all(
                    a[k] is not None and abs(a[k] - v) < 1e-5
                    for k, v in [
                        ("bore_mm", b.bore_mm),
                        ("od_mm", b.od_mm),
                        ("width_mm", b.width),
                    ]
                )
            ]
            if len(exact) != 1:
                errors.append(
                    label + ": no unique radial ball catalogue match for " + str(key)
                )
            if not any(
                l <= low + 1e-6 and r >= high - 1e-6 and abs(d - b.bore_mm) < 1e-6
                for l, r, d in lands
            ):
                errors.append(label + ": bore/width does not fit one continuous seat")
        for direction in ("positive", "negative"):
            if not any(
                (
                    b.axial in ("both_directions", direction)
                    if isinstance(b, RollingSupport)
                    else b.axial_n_m > 0
                )
                for b in shaft.supports
            ):
                errors.append(f"Shaft{i}: missing {direction} axial restraint")
        for j, p in enumerate(t.pairs, 1):
            if i in (j, j + 1):
                half = p.widths[i - j] / 2
                spans.append((p.x - half, p.x + half, f"G{j}_{i - j + 1}"))
        spans.sort()
        for a, b in itertools.pairwise(spans):
            if a[1] - b[0] > 1e-5:
                errors.append(f"Axial overlap on shaft {i}: {a[2]}, {b[2]}")
            gap = b[0] - a[1]
            if gap > 1e-5:
                diameter = next(
                    (d for l, r, d in lands if l <= a[1] and r >= b[0]), None
                )
                if diameter and diameter / gap > 100:
                    notes.append(
                        f"Shaft{i}: {gap:.6g} mm between {a[2]} and {b[2]}, diameter/gap={diameter / gap:.6g}. Review narrow segment before using results."
                    )
    if not t.ports:
        notes.append("No power ports")
    if any(abs(x["delta_mm"]) > 1e-5 for x in centres):
        notes.append("Review centre distances and profile shifts")
    return {
        "ok": not errors,
        "ready_for_loadcase": not errors and t.ports is not None,
        "errors": errors,
        "notes": notes,
        "counts": info["counts"],
        "centres": centres,
        "ratio": prod(p.teeth[1] / p.teeth[0] for p in t.pairs),
        "scope": "Geometric and catalogue preflight only. No material, contact, life or strength approval.",
    }


def raw_inputs(case):
    return {
        "0": case.torque_nm,
        "1": case.speed_rpm / 60,
        "2": case.duration_h * 3600,
        "3": case.temperature_c + 273.15,
    }


def check_driver(root):
    clean, variables = c.control(root)
    expected = [
        ("torque", "momentTorque"),
        ("speed", "speedRotation"),
        ("time", "time"),
        ("temperature", "temperature"),
    ]
    if any(owner.tag != "Case" for owner in clean) or any(
        v.get("type") != "float" for v in clean.iter("Variable")
    ):
        raise ValueError("Expected floating point Case variables")
    if [(v["name"], v.get("unit")) for v in variables] != expected:
        raise ValueError(
            "Expected a loadcase or native static template with torque, speed, time and temperature"
        )
    driver, other, case, temp = (v["owner"] for v in variables)
    box, sep, path = case.partition(">>")
    if (
        not sep
        or not path
        or not box
        or driver != other
        or case != temp
        or driver
        not in (
            box + "\\Shaft1 Assembly\\Driver>>" + path,
            box + "\\Shaft1 装配\\Driver>>" + path,
        )
    ):
        raise ValueError("Power input and operating case do not match")
    if [(e.getparent().get("name"), e.get("name")) for e in clean.iter("Action")] != [
        (case, "runStaticAnalysisNotify")
    ]:
        raise ValueError("Expected a static analysis of the target load case")
    return variables


def skip_reference_life(spec, index):
    from .native import is_nu

    setup = spec.get("setup", {})
    if setup.get("changes", {}).get(str(index)) == "tapered":
        return bool(setup.get("omit_tapered_reference_life"))
    return is_nu(spec["bearings"][index - 1][1])


def static_template(t, duty, modified_life=False, *, native_spec=None):
    from .duty import Load

    case = Load.model_validate(duty["case"])
    raw = raw_inputs(case)
    path = duty["cycle"] + "\\" + duty["case"]["name"]
    root = E.Element("ParametricModification", forceReload="true")
    driver = E.SubElement(
        root,
        "Case",
        name=t.name
        + ("\\Shaft1 装配\\Driver>>" if native_spec else "\\Shaft1 Assembly\\Driver>>")
        + path,
    )
    action = E.SubElement(root, "Case", name=t.name + ">>" + path)
    for i, (node, key, unit) in enumerate(
        [
            (driver, "torque", "momentTorque"),
            (driver, "speed", "speedRotation"),
            (action, "time", "time"),
            (action, "temperature", "temperature"),
        ]
    ):
        E.SubElement(
            node, "Variable", name=key, type="float", unit=unit, value=str(raw[str(i)])
        )
    if native_spec and native_spec.get("twin"):
        other = Load.model_validate(duty["left"])
        extra = E.Element("Case", name=t.name + "\\Shaft4 装配\\DriverL>>" + path)
        for name, unit, value in [
            ("torque", "momentTorque", other.torque_nm),
            ("speed", "speedRotation", other.speed_rpm / 60),
        ]:
            E.SubElement(
                extra, "Variable", name=name, type="float", unit=unit, value=str(value)
            )
        root.insert(1, extra)
    E.SubElement(action, "Action", name="runStaticAnalysisNotify", priority="1")
    for i, sh in enumerate(t.shafts, 1):
        for j, b in enumerate(sh.supports, 1):
            if not isinstance(b, RollingSupport):
                continue
            name = (
                f"{t.name}\\Shaft{i} Assembly\\Shaft{i}_B{j}>>"
                + path
                + "\\"
                + duty["case"]["name"]
            )
            if native_spec:
                label = native_spec["bearings"][2 * (i - 1) + j - 1][-1]
                name = f"{t.name}\\Shaft{i} 装配\\{label}>>" + path + "\\" + case.name
            node = E.SubElement(root, "Case", name=name)
            fields = [
                ("radialLoadMagnitude", "force"),
                ("magMisalignmentNormalToLoad", "angleSmall"),
            ]
            fields.extend(
                [
                    ("referenceLifeSec", "time"),
                    ("dynamicEquivLoad", "force"),
                    ("staticSafetyFactor", "none"),
                    ("isoTS16281ReferenceLifeSec", "time"),
                ]
            )
            if native_spec and skip_reference_life(native_spec, 2 * (i - 1) + j):
                fields = [x for x in fields if x[0] != "isoTS16281ReferenceLifeSec"]
            if modified_life:
                fields.append(("isoTS16281ModifiedLifeSec", "time"))
            for key, unit in fields:
                E.SubElement(node, "Result", name=key, unit=unit, value="nil")
    for i, p in enumerate(t.pairs, 1):
        stage = f"{t.name}\\ Cylindrical Stage GearSet {i}"
        gears = [f"G{i}_{j}_Z{z}" for j, z in enumerate(p.teeth, 1)]
        if native_spec:
            stage = f"{t.name}\\Stage{i}"
            gears = [f"齿轮 {i}_1", f"齿轮 {i}_2"]
        mesh = E.SubElement(
            root, "Case", name=stage + "@@" + " -> ".join(gears) + ">>" + path
        )
        for k in [
            "part1Torque",
            "part2Torque",
            "drivingForceSeparating",
            "drivingForceTangential",
            "drivingForceAxial",
            "drivingForceRadial",
        ]:
            E.SubElement(
                mesh,
                "Result",
                name=k,
                unit="momentTorque" if k.endswith("Torque") else "force",
                value="nil",
            )
        for gear in gears:
            node = E.SubElement(root, "Case", name=stage + "\\" + gear + ">>" + path)
            for k in [
                "displacementSCSX",
                "displacementSCSY",
                "displacementSCSZ",
                "speed",
            ]:
                E.SubElement(
                    node,
                    "Result",
                    name=k,
                    unit="speedRotation" if k == "speed" else "lengthSmall",
                    value="nil",
                )
    c.control(root)
    folder = c.job("control")
    c.write_xml(folder / "control.xml", root)
    return c.relative(folder / "control.xml")


def converted(row):
    """Preserve raw data. Convert only fields with identified units."""
    key = (row.get("name"), row.get("unit"))
    value = float(row["value"])
    if key == ("speed", "speedRotation"):
        return {"rpm": value * 60}
    if key[1] == "time" and key[0] in {
        "referenceLifeSec",
        "isoTS16281ReferenceLifeSec",
        "isoTS16281ModifiedLifeSec",
    }:
        return {"hours": value / 3600}
    return {}


def read_results(file, offset=0, limit=50):
    path = c.source(file, ".json")
    doc = json.loads(path.read_text("utf-8-sig"))
    cases = doc if isinstance(doc, list) else [doc]
    if not cases or not all(
        isinstance(d, dict)
        and isinstance(d.get("results", []), list)
        and isinstance(d.get("ok"), bool)
        for d in cases
    ):
        raise ValueError("Expected solve summary.json or study.json")
    valid = []
    problems = []
    for i, d in enumerate(cases):
        if not d["ok"] or not d.get("results"):
            problems.append({"case": i, "errors": d.get("errors", [])})
        for row in d.get("results", []):
            try:
                if not isinstance(row, dict) or not isfinite(float(row["value"])):
                    raise ValueError
            except (ValueError, TypeError, KeyError):
                problems.append({"case": i, "invalid": row})
                continue
            valid.append(
                {"case": i, "case_ok": d["ok"], "result": row, **converted(row)}
            )
    return {
        "ok": not problems,
        "source": file,
        "count": len(cases),
        "valid_count": len(valid),
        "cases": [
            {
                "index": i,
                "ok": d["ok"],
                "point": d.get("operating_point"),
                "inputs": d.get("inputs"),
                "variables": d.get("variables", [])[:10],
            }
            for i, d in enumerate(cases)
        ][:30],
        "rows": valid[offset : offset + limit],
        "next_offset": offset + limit if len(valid) > offset + limit else None,
        "issues": problems[:100],
        "issue_count": len(problems),
        "exceptions": [
            {"case": i, "exception": e}
            for i, d in enumerate(cases)
            for e in d.get("exceptions", [])
        ][:100],
    }


RATING_FIELDS = [
    "GearRatingResults_" + s
    for s in [
        "actualBendingStress",
        "actualContactStress",
        "safetyFactorInBending",
        "safetyFactorInContact",
    ]
]


def rating_csv(file, pressure_unit, standard):
    path = c.source(file, ".csv")
    if not standard.strip():
        raise ValueError("Specify the documented rating standard")
    if path.stat().st_size > 16 * 1024 * 1024:
        raise ValueError("CSV exceeds 16 MiB")
    data = []
    required = [
        "Dutycycle_name",
        "Loadcase_name",
        "Gear_name",
        "GearMesh_name",
        *RATING_FIELDS,
    ]
    with path.open(encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        if (
            not reader.fieldnames
            or len(set(reader.fieldnames)) != len(reader.fieldnames)
            or not set(required) <= set(reader.fieldnames)
        ):
            raise ValueError("Expected Gear Rating Results fields " + str(required))
        for r in reader:
            if None in r or not all((r[k] or "").strip() for k in required):
                raise ValueError("Incomplete rating")
            values = [float(r[k]) for k in RATING_FIELDS]
            if not all(isfinite(v) and v >= 0 for v in values):
                raise ValueError("Invalid stress or safety factor")
            factor = {"Pa": 1e-6, "MPa": 1.0}[pressure_unit]
            data.append(
                {
                    "duty": r["Dutycycle_name"],
                    "case": r["Loadcase_name"],
                    "gear": r["Gear_name"],
                    "mesh": r["GearMesh_name"],
                    "bending_mpa": values[0] * factor,
                    "contact_mpa": values[1] * factor,
                    "bending_safety": values[2],
                    "contact_safety": values[3],
                }
            )
    if not data:
        raise ValueError("Empty ratings")
    report = {
        "source": file,
        "standard_as_provided": standard,
        "pressure_unit": pressure_unit,
        "rows": data,
        "minimum_bending_safety": min(x["bending_safety"] for x in data),
        "minimum_contact_safety": min(x["contact_safety"] for x in data),
        "scope": "Parsed report only. No solver execution, standard validation or pass/fail.",
    }
    dest = c.job("rating") / "ratings.json"
    c.save(dest, report)
    return dict(report, rows=data[:50], count=len(data), report=c.relative(dest))
