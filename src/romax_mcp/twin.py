"""Symmetric dual drive. Keep the single-branch rating model separate."""

from pydantic import Field, model_validator

from . import analysis, housing, native, review
from . import core as c
from .duty import Load
from .rexs import Spec


class Inputs(Spec):
    right: Load
    left_speed_rpm: float = Field(gt=0, le=200000)
    left_torque_nm: float = Field(gt=0, le=1e7)

    def left(self):
        return self.right.model_copy(
            update={"speed_rpm": self.left_speed_rpm, "torque_nm": self.left_torque_nm}
        )


def mirror(right):
    """Reflect about DT Z=0, preserving +Z as local shaft direction."""
    native.plan(right)
    t = right.model_copy(deep=True)
    for s in right.shafts:
        x, y, z = s.origin
        if x <= 0:
            raise ValueError("Right shafts must lie strictly on positive DT Z")
        t.shafts.append(
            s.model_copy(
                update={
                    "origin": (-x - sum(length for length, _ in s.sections), y, z),
                    "sections": s.sections[::-1],
                    "supports": [b.model_copy(update={"x": -b.x}) for b in s.supports],
                }
            )
        )
    for pair in right.pairs:
        t.pairs.append(
            pair.model_copy(update={"x": -pair.x, "beta_deg": -pair.beta_deg})
        )
    return t


def plan(right, inputs):
    """Validate each half with native.plan before combining names and offsets."""
    t = mirror(right)
    spec = native.plan(right)
    other = native.plan(
        t.model_copy(update={"shafts": t.shafts[3:], "pairs": t.pairs[2:]})
    )
    for k in ("gear_types", "origins_mm", "centres_mm"):
        spec[k].extend(other[k])
    for i, code, dim, off, manufacturer, label in other["bearings"]:
        n = len(spec["bearings"]) + 1
        target = f"B{n}_" + label.split("_", 1)[1]
        spec["bearings"].append([i + 3, code, dim, off, manufacturer, target])
        spec["expected_offsets_mm"].append([f"Shaft{i + 3} 装配", target, off])
    for stage, p in enumerate(t.pairs[2:], 3):
        for j in (1, 2):
            spec["expected_offsets_mm"].append(
                [
                    f"Stage{stage}",
                    f"齿轮 {stage}_{j}",
                    p.x - t.shafts[stage + j - 1].origin[0],
                ]
            )
    ports = [
        [1, "Driver", sum(x for x, _ in t.shafts[0].sections)],
        [3, "Driven", sum(x for x, _ in t.shafts[2].sections)],
        [4, "DriverL", 0.0],
        [6, "DrivenL", 0.0],
    ]
    spec["expected_offsets_mm"].extend(
        [[f"Shaft{i} 装配", name, z] for i, name, z in ports]
    )
    spec.update(
        twin=True,
        mesh_starts={"1": 1, "2": 2, "3": 4, "4": 5},
        ports=ports,
        setup={"load": inputs.right.model_dump(), "left": inputs.left().model_dump()},
        scope="Mirrored twin concept drive for shared housing loads. DT coordinates, +Z rotation on both branches. No strength approval.",
    )
    spec["notes"].append(
        "Helix reversed across DT Z=0. Verify rotation, active flank, catalogue fits and actual duty. Default DT materials."
    )
    return t, spec


def check_seats(spec, seats):
    """Match physical centres and outside diameters, independent of seat naming."""
    if len(seats) != 12:
        raise ValueError("Need 12 selected housing interfaces")
    matches = {}
    for i, _, dims, z, _, name in spec["bearings"]:
        x, y, z0 = spec["origins_mm"][i - 1]
        pos = (-x, z0 + z, y)
        keys = [
            k
            for k, s in seats.items()
            if abs(dims[1] - s["diameter_mm"]) < 0.01
            and max(abs(a - b) for a, b in zip(pos, s["centre_mm"], strict=True))
            < 0.0006
        ]
        if len(keys) != 1 or keys[0] in matches:
            raise ValueError("Missing or ambiguous seat for " + name)
        matches[keys[0]] = name
    return matches


def build(right, inputs, parts):
    t, spec = plan(right, inputs)
    return native.build(t, parts, spec=spec)


def solve(prepared, model, right, inputs, parts):
    _, spec = plan(right, inputs)
    geom = housing.read(c.source(prepared + "/summary.json", ".json"))
    matches = check_seats(spec, {k: geom["seats"][k] for k in geom["mapping"]})
    audit = native.verify(spec, model, parts)
    if not audit["ok"]:
        raise ValueError("Drive readback failed: " + str(audit.get("error")))
    spec.update(
        case=inputs.right.name,
        housing=prepared,
        seat_names=matches,
        scope=housing.SCOPE
        + " Both branches in one model. Input settings must be checked against the saved duty.",
    )
    spec.pop("setup")
    result = native.build(None, None, configure_model=model, spec=spec)
    result["input_readback"] = audit["batch"]
    result["offsets_checked"] = len(audit["offsets"])
    c.save(c.source(result["folder"] + "/summary.json", ".json"), result)
    return result


class Point(Spec):
    name: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,30}$")
    right_rpm: float = Field(gt=0, le=200000)
    left_rpm: float = Field(gt=0, le=200000)
    right_nm: float = Field(ge=-1e7, le=1e7)
    left_nm: float = Field(ge=-1e7, le=1e7)
    duration_h: float = Field(gt=0, le=1e8)
    temperature_c: float = Field(gt=-273.15, le=1000)

    @model_validator(mode="after")
    def loaded(self):
        if self.right_nm == 0 and self.left_nm == 0:
            raise ValueError("Both drives unloaded")
        return self

    def values(self):
        return {
            str(i): v
            for i, v in enumerate(
                [
                    self.right_nm,
                    self.right_rpm / 60,
                    self.left_nm,
                    self.left_rpm / 60,
                    self.duration_h * 3600,
                    self.temperature_c + 273.15,
                ]
            )
        }


def template(right, inputs):
    t, spec = plan(right, inputs)
    duty = {
        "cycle": "载荷谱 " + t.name,
        "case": inputs.right.model_dump(),
        "left": inputs.left().model_dump(),
    }
    xml = analysis.static_template(t, duty, native_spec=spec)
    root = c.read_xml(c.source(xml, ".xml"))
    # Do not request life at a potentially unloaded bearing.
    for node in root.iter("Case"):
        for r in list(node.findall("Result")):
            if r.get("name") in (
                *review.LIVES,
                "staticSafetyFactor",
                "magMisalignmentNormalToLoad",
            ):
                node.remove(r)
    clean, variables = c.control(root)
    dest = c.job("control") / "control.xml"
    c.write_xml(dest, clean)
    return {"template": c.relative(dest), "variables": variables, "plan": spec}


def measure(results, pt):
    groups = review.extract(results)
    stages = []
    loads = []
    for i in range(1, 5):
        (mesh,) = [g for k, g in groups.items() if f"\\Stage{i}@@" in k]
        (pinion,) = [g for k, g in groups.items() if f"\\Stage{i}\\齿轮 {i}_1>>" in k]
        torque = review.field(mesh, "part1Torque", "momentTorque")
        rpm = review.field(pinion, "speed", "speedRotation") * 60
        if i in (1, 3):
            expected = pt.right_nm if i == 1 else pt.left_nm
            speed = pt.right_rpm if i == 1 else pt.left_rpm
            if (
                abs(torque + expected) > max(0.005, abs(expected) * 0.005)
                or abs(rpm - speed) > 0.02
            ):
                raise ValueError(
                    f"Stage {i} input torque or speed mismatch: {torque}, {rpm}"
                )
        stages.append(
            {
                "stage": i,
                "rpm": rpm,
                "mesh_reaction_nm": torque,
                "tangential_n": review.field(mesh, "drivingForceTangential", "force"),
                "axial_n": review.field(mesh, "drivingForceAxial", "force"),
            }
        )
    for i in range(1, 13):
        ((owner, g),) = [(k, g) for k, g in groups.items() if f"\\B{i}_" in k]
        loads.append(
            {
                "bearing": owner.split(">>")[0].split("\\")[-1],
                "radial_n": review.field(g, "radialLoadMagnitude", "force"),
                "dynamic_n": review.field(g, "dynamicEquivLoad", "force"),
            }
        )
    return {"stages": stages, "bearings": loads}


def comparisons(points):
    """Compare like positions. The larger radial force need not govern fatigue."""
    rows = []
    for pt in points:
        if not pt["ok"]:
            continue
        loads = pt["bearings"]
        if len(loads) != 12:
            raise ValueError("Expected bearing order B1..B12")
        for i, (right, left) in enumerate(zip(loads[:6], loads[6:], strict=True), 1):
            if not right["bearing"].startswith(f"B{i}_") or not left[
                "bearing"
            ].startswith(f"B{i + 6}_"):
                raise ValueError("Unexpected bearing order")
            r, l = right["radial_n"], left["radial_n"]
            if min(r, l) < 0:
                raise ValueError("Negative radial magnitude")
            rows.append(
                {
                    "case": pt["inputs"]["name"],
                    "right": right["bearing"],
                    "left": left["bearing"],
                    "right_n": r,
                    "left_n": l,
                    "difference_n": abs(r - l),
                    "relative_to_larger": abs(r - l) / max(r, l)
                    if max(r, l) > 0
                    else None,
                    "larger_radial_side": "R" if r > l else "L" if l > r else "equal",
                }
            )
    return rows


def study(model, right, inputs, points, timeout):
    if not 1 <= len(points) <= 40 or len({pt.name for pt in points}) != len(points):
        raise ValueError("Use 1..40 unique load points")
    src = c.source(model, ".rnx")
    ctrl = template(right, inputs)
    root = c.read_xml(c.source(ctrl["template"], ".xml"))
    folder = c.job("twin-study")
    out = {
        "folder": c.relative(folder),
        "model": model,
        "sha256": review.sha(src),
        "template": ctrl["template"],
        "variables": ctrl["variables"],
        "points": [],
        "ok": False,
        "scope": "Independent rotating static points. Stage loads and bearing reactions only. Housing fields require a separate FE solve.",
    }
    for i, pt in enumerate(points):
        control, echo = c.control(root, pt.values())
        if review.sha(src) != out["sha256"]:
            raise ValueError("Source RNX changed during study")
        row = c.batch(src, control, folder / f"case_{i:03}", timeout)
        item = {
            "inputs": pt.model_dump(),
            "folder": row["folder"],
            "variables": echo,
            "exceptions": row.get("exceptions", []),
            "ok": False,
        }
        out["points"].append(item)
        if row["ok"]:
            try:
                item.update(**measure(row["results"], pt), ok=True)
            except (ValueError, KeyError) as exc:
                item["error"] = str(exc)
        else:
            item["error"] = str(row.get("errors"))[:400]
        c.save(folder / "summary.json", out)
    out["ok"] = all(p["ok"] for p in out["points"])
    pairs = comparisons(out["points"])
    if pairs:
        review.table(folder / "pairs.csv", pairs)
        out["pairs_csv"] = c.relative(folder / "pairs.csv")
        out["completed"] = sum(p["ok"] for p in out["points"])
    if out["ok"]:
        for field in ("bearings", "stages"):
            review.table(
                folder / (field + ".csv"),
                [
                    {"point": p["inputs"]["name"], **r}
                    for p in out["points"]
                    for r in p[field]
                ],
            )
    c.save(folder / "summary.json", out)
    return out
