"""Independent native point solves and governing cases. No stress scaling."""

import math
import os
import re
import shutil
import subprocess
import sys

from pydantic import Field, PositiveFloat, model_validator

from . import core as c
from . import detail, housing, review, twin
from .rexs import Spec


class Branch(review.ShaftRequest):
    points: list[review.Point] = Field(min_length=1, max_length=12)
    min_bending: PositiveFloat | None = None
    min_contact: PositiveFloat | None = None

    @model_validator(mode="after")
    def validate_points(self):
        names(self.points)
        return self


class HousingPoints(Spec):
    points: list[twin.Point] = Field(min_length=1, max_length=12)
    max_displacement_um: PositiveFloat | None = None
    max_centroid_mpa: PositiveFloat | None = None

    @model_validator(mode="after")
    def validate_points(self):
        names(self.points)
        return self


def names(points):
    if len({p.name.casefold() for p in points}) != len(points):
        raise ValueError("Duplicate operating point")


def operating(rows, stage, pt, previous=None):
    """Use the native rating conditions rather than cached power fields."""

    def values(key, unit, count):
        (r,) = [r for r in rows if r and r[0] == key and unit in r]
        if len(r) != 4 or r[-count - 1] != unit:
            raise ValueError("Unexpected condition units or column count: " + key)
        return [review.number(v) for v in r[-count:]]

    def check(key, obs, target, tol):
        if (target != 0 and obs * target <= 0) or not math.isclose(
            obs, target, abs_tol=tol, rel_tol=1e-5
        ):
            raise ValueError(
                f"Stage {stage} {key}: native rating used {obs}, expected {target}"
            )

    (temp,) = values("运行时温度:", "C", 1)
    (hours,) = values("所需寿命:", "hrs", 1)
    t = values("扭矩:", "Nm", 2)
    n = values("为标定的转速:", "rpm", 2)
    check("temperature", temp, pt.temperature_c, 0.00051)
    check("duration", hours, pt.duration_h, 0.000051)
    if stage == 1:
        check("torque", t[0], pt.torque_nm, 0.00005)
        check("speed", n[0], pt.speed_rpm, 0.50001)
    else:
        check("intermediate torque", t[0], -previous["torque_nm"][1], 0.0001)
        check("intermediate speed", n[0], previous["rpm"][1], 0.01)
    return {
        "stage": stage,
        "rpm": n,
        "torque_nm": t,
        "temperature_c": temp,
        "duration_h": hours,
    }


def branch_result(folder, req, pt, *, export=True):
    reports = review.read(folder / "ratings.json")
    if len(reports) != 2:
        raise ValueError("Two stage reports required")
    conditions = []
    gears = []
    warnings = []
    for i, report in enumerate(reports, 1):
        data = review.read(folder / f"stage{i}-case.json")
        conditions.append(
            operating(data, i, pt, conditions[-1] if conditions else None)
        )
        rows, msg = detail.parse_rating(
            review.read(folder / f"stage{i}-rating.json"),
            "载荷谱 " + req.assembly,
            req.case_name,
            i,
        )
        if rows != report["rows"]:
            raise ValueError("Gear rating identity mismatch")
        warnings.extend(
            f"Stage {i} {s}"
            for s in msg
            if s != "校核 通过" and not s.startswith("最差安全系数")
        )
        for row in rows:
            gears.append(
                {
                    **row,
                    "sf_check": review.judge(row["bending_safety"], req.min_bending),
                    "sh_check": review.judge(row["contact_safety"], req.min_contact),
                }
            )
    shafts, nodes, notes = review.shaft_results(c.relative(folder), req)
    if export:
        review.table(folder / "nodes.csv", nodes)
        detail.export(folder, reports)
    checks = [x for r in shafts for x in r["checks"].values()] + [
        r[k] for r in gears for k in ("sf_check", "sh_check")
    ]
    return {
        "conditions": conditions,
        "shafts": shafts,
        "gears": gears,
        "warnings": notes + warnings,
        "checks": checks,
    }


def verify_solve(folder, ui):
    case = review.read(folder / "plan.json")["case"]
    lines = review.read(c.source(c.relative(folder) + "/solve.json", ".json"))
    if (
        ui["case"] != case
        or "错误: 0" not in lines
        or not any(
            "静态挠度分析" in line and case in line and "完整" in line for line in lines
        )
    ):
        raise ValueError("Incomplete or mismatched native FE solve")


def field_result(folder, req, ref):
    for f in ["mesh.npz", "analysis.json", "map.json"]:
        shutil.copyfile(c.source(ref + "/" + f, "." + f.split(".")[-1]), folder / f)
    ui = review.read(folder / "fe.json")
    verify_solve(folder, ui)
    u = housing.numerical(folder, "field")
    stress = review.read(folder / "recovered.json")
    peak = 1000 * u["max_mm"]
    checks = [
        review.judge(peak, req.max_displacement_um, False),
        review.judge(stress["max_mpa"], req.max_centroid_mpa, False),
    ]
    return {
        "fe": ui,
        "displacement": u,
        "max_um": peak,
        "centroid": stress,
        "checks": checks,
        "warnings": [],
    }


def worst(rows, key, minimum=False):
    valid = [r for r in rows if r[key] is not None]
    if not valid:
        return None
    row = (min if minimum else max)(valid, key=lambda r: r[key])
    return {"point": row["point"], "value": row[key]}


def summarize(folder, points, is_fe):
    if is_fe:
        rows = [
            {
                "point": p["inputs"]["name"],
                "max_um": p["max_um"],
                "node": p["displacement"]["node"],
                "max_mpa": p["centroid"]["max_mpa"],
                "element": p["centroid"]["element"],
                "p99_mpa": p["centroid"]["p99_mpa"],
            }
            for p in points
        ]
        review.table(folder / "fields.csv", rows)
        seats = [
            {
                "point": p["inputs"]["name"],
                "seat": k,
                "u_um": 1000 * math.hypot(*vec),
                "dt_x_um": 1000 * vec[0],
                "dt_y_um": 1000 * vec[1],
                "dt_z_um": 1000 * vec[2],
            }
            for p in points
            for k, vec in p["displacement"]["seat_u_mm"].items()
        ]
        review.table(folder / "seats.csv", seats)
        return {k: worst(rows, k) for k in ("max_um", "max_mpa", "p99_mpa")}
    gears = [{"point": p["inputs"]["name"], **r} for p in points for r in p["gears"]]
    shafts = [
        {
            "point": p["inputs"]["name"],
            "shaft": r["shaft"],
            "vm_mpa": r["peak"]["vm_mpa"],
            "z_mm": r["peak"]["z_mm"],
            "side": r["peak"]["side"],
            "deflection_um": r["deflection_um"],
            "static_sf": r["static_sf"],
            "fatigue_sf": r["fatigue_sf"],
        }
        for p in points
        for r in p["shafts"]
    ]
    review.table(folder / "gears.csv", gears)
    review.table(folder / "shafts.csv", shafts)
    result = {}
    for field, rows, metrics in [
        (
            "gear",
            gears,
            ("bending_mpa", "contact_mpa", "bending_safety", "contact_safety"),
        ),
        ("shaft", shafts, ("vm_mpa", "deflection_um", "static_sf", "fatigue_sf")),
    ]:
        for name in dict.fromkeys(r[field] for r in rows):
            subset = [r for r in rows if r[field] == name]
            result[f"{field}_{name}"] = {
                k: worst(subset, k, k.endswith(("_sf", "_safety"))) for k in metrics
            }
    return result


def previous(folder):
    if not re.fullmatch(r"runs/\d{8}-\d{6}-(?:branch|fields)-[0-9a-f]{8}", folder):
        raise ValueError("Expected a branch or fields job")
    data = review.read(c.source(folder + "/summary.json", ".json"))
    if (
        data["folder"] != folder
        or data["kind"] not in ("fields", "branch")
        or "-" + data["kind"] + "-" not in folder
    ):
        raise ValueError("Unexpected sweep source")
    if review.sha(c.source(data["model"], ".rnx")) != data["sha256"]:
        raise ValueError("Source model changed")
    return data


def resume(folder):
    data = previous(folder)
    if data["ok"]:
        raise ValueError("Sweep already complete")
    is_fe = data["kind"] == "fields"
    req = (HousingPoints if is_fe else Branch).model_validate(data["request"])
    source = data["model"].rsplit("/", 1)[0] if is_fe else data["model"]
    return run(source, req, data)


def reuse(job, old, idx, is_fe):
    prefix = old["folder"] + f"/point_{idx:02}"
    entry = old["points"][idx]
    if entry["folder"] != prefix or entry["model"] != prefix + "/loaded.rnx":
        raise ValueError("Mismatched prior point paths")
    files = ["source.rnx", "loaded.rnx", "echo.json", "plan.json", "worker.log"]
    files += (
        ["fe.json", "displacement.csv", "solve.json"]
        if is_fe
        else [
            "shaft1.json",
            "shaft2.json",
            "shaft3.json",
            "ratings.json",
            "stage1-rating.json",
            "stage1-case.json",
            "stage2-rating.json",
            "stage2-case.json",
        ]
    )
    job.mkdir()
    for f in files:
        shutil.copyfile(c.source(prefix + "/" + f, "." + f.split(".")[-1]), job / f)
    if (
        "loaded_sha256" in entry
        and review.sha(job / "loaded.rnx") != entry["loaded_sha256"]
    ):
        raise ValueError("Prior loaded model changed")
    if not is_fe and (c.workspace() / prefix / "messages.json").is_file():
        shutil.copyfile(
            c.source(prefix + "/messages.json", ".json"), job / "messages.json"
        )


def verify_echo(job, point, is_fe):
    echo = review.read(job / "echo.json")
    plan = review.read(job / "plan.json")
    if plan["point"] != point or plan["twin"] != is_fe:
        raise ValueError("Point plan mismatch")
    clean = {}
    for key, side in [("Driver", "right"), ("DriverL", "left")][: 2 if is_fe else 1]:
        # The third column is a stale power value before a fresh static solve.
        rpm, torque = map(review.number, echo[key][:2])
        if (
            rpm * point[side + "_rpm"] <= 0
            or (point[side + "_nm"] != 0 and torque * point[side + "_nm"] <= 0)
            or abs(rpm - point[side + "_rpm"]) > 0.500001
            or abs(torque - point[side + "_nm"]) > 0.00000051
        ):
            raise ValueError("Driver readback mismatch")
        clean[key] = [rpm, torque]
    for k, tol in [("duration_h", 0.000051), ("temperature_c", 0.00051)]:
        clean[k] = review.number(echo[k])
        if (k == "duration_h" and clean[k] <= 0) or abs(clean[k] - point[k]) > tol:
            raise ValueError("Case readback mismatch")
    return clean


def run(source, req, old=None):
    is_fe = isinstance(req, HousingPoints)
    if is_fe:
        if not re.fullmatch(r"runs/\d{8}-\d{6}-housing-solve-[0-9a-f]{8}", source):
            raise ValueError("Expected twin housing job")
        meta = review.read(c.source(source + "/summary.json", ".json"))
        spec = review.read(c.source(source + "/plan.json", ".json"))
        if (
            not meta["ok"]
            or meta["folder"] != source
            or meta["model"] != source + "/assembly.rnx"
            or not spec.get("twin")
            or len(meta["ui"]["connections"]) != 12
        ):
            raise ValueError("Require successful twin housing model")
        case = review.Case(assembly=spec["name"], case_name=spec["case"])
        model = meta["model"]
        prep = review.read(c.source(meta["prepared"] + "/summary.json", ".json"))
        for f in ("analysis.json", "mesh.npz", "map.json"):
            if (
                review.sha(c.source(source + "/" + f, "." + f.split(".")[-1]))
                != prep["sha256"][f]
            ):
                raise ValueError("Mesh file changed: " + f)
    else:
        model = source
        case = req
    src = c.source(model, ".rnx")
    root = c.job("fields" if is_fe else "branch")
    out = {
        "ok": False,
        "kind": "fields" if is_fe else "branch",
        "folder": c.relative(root),
        "model": model,
        "sha256": review.sha(src),
        "request": req.model_dump(),
        "points": [],
        "scope": housing.SCOPE
        if is_fe
        else "ISO 6336:2019 and steady-load shaft checks per point. No variable-amplitude fatigue approval.",
    }
    for i, pt in enumerate(req.points):
        job = root / f"point_{i:02}"
        item = {"ok": False, "inputs": pt.model_dump(), "folder": c.relative(job)}
        out["points"].append(item)
        point = (
            pt.model_dump()
            if is_fe
            else {
                "right_nm": pt.torque_nm,
                "right_rpm": pt.speed_rpm,
                "duration_h": pt.duration_h,
                "temperature_c": pt.temperature_c,
            }
        )
        try:
            prior = old["points"][i] if old and i < len(old["points"]) else None
            if prior and prior["ok"] and prior["inputs"] == item["inputs"]:
                reuse(job, old, i, is_fe)
                item["reused_from"] = prior["folder"]
            else:
                review.desktop(src, job, case, "sweep", point=point, twin=is_fe)
            echo = verify_echo(job, point, is_fe)
            if review.sha(job / "source.rnx") != out["sha256"]:
                raise ValueError("Source changed")
            result = (
                field_result(job, req, source) if is_fe else branch_result(job, req, pt)
            )
            if item.get("reused_from") and any(result[k] != prior[k] for k in result):
                raise ValueError("Prior results no longer match native tables")
            item.update(
                **result,
                ok=True,
                model=c.relative(job / "loaded.rnx"),
                echo=echo,
                loaded_sha256=review.sha(job / "loaded.rnx"),
            )
        except (
            ValueError,
            KeyError,
            RuntimeError,
            OSError,
            IndexError,
            subprocess.SubprocessError,
        ) as exc:
            item["error"] = str(exc)[:650]
        c.save(root / "summary.json", out)
    out["completed"] = sum(p["ok"] for p in out["points"])
    out["decision"] = "待确认"
    if out["completed"] == len(req.points):
        out["governing"] = summarize(root, out["points"], is_fe)
        out["ok"] = True
        out["decision"] = review.verdict(
            [x for p in out["points"] for x in p["checks"]],
            not is_fe and req.confirmed,
            [x for p in out["points"] for x in p["warnings"]],
        )
    c.save(root / "summary.json", out)
    return out


def margin(node, limit):
    """At fixed nominal stresses, solve the Goodman equation for required Se."""
    m = limit.material
    target = limit.min_fatigue
    if not m or not target or node["fatigue_sf"] is None:
        return None
    alternating = m.kf_bending * abs(node["bending_mpa"])
    mean = math.hypot(
        m.kt_axial * node["axial_mpa"],
        math.sqrt(3) * m.kt_torsion * node["torsion_mpa"],
    )
    available = 1 / target - mean / m.ultimate_mpa
    return {
        "shaft": node["shaft"],
        "node": node["node"],
        "side": node["side"],
        "z_mm": node["z_mm"],
        "fatigue_sf": node["fatigue_sf"],
        "minimum": target,
        "margin_pct": 100 * (node["fatigue_sf"] / target - 1),
        "se_mpa": m.endurance_mpa,
        "required_se_mpa": alternating / available if available > 0 else None,
        "mean_mpa": mean,
        "alternating_mpa": alternating,
    }


def complete(folder, kind):
    data = previous(folder)
    is_fe = kind == "fields"
    req = (HousingPoints if is_fe else Branch).model_validate(data["request"])
    if not data["ok"] or data["kind"] != kind or len(req.points) != len(data["points"]):
        raise ValueError("Expected complete " + kind + " sweep")
    for i, (pt, row) in enumerate(zip(req.points, data["points"], strict=True)):
        prefix = folder + f"/point_{i:02}"
        if (
            not row["ok"]
            or row["inputs"] != pt.model_dump()
            or row["folder"] != prefix
            or row["model"] != prefix + "/loaded.rnx"
        ):
            raise ValueError("Wrong point identity")
        src = c.source(prefix + "/source.rnx", ".rnx")
        if review.sha(src) != data["sha256"]:
            raise ValueError("Source copy changed")
        job = src.parent
        loaded = review.sha(c.source(row["model"], ".rnx"))
        if row.setdefault("loaded_sha256", loaded) != loaded:
            raise ValueError("Loaded model changed")
        plan = review.read(c.source(prefix + "/plan.json", ".json"))
        c.source(prefix + "/echo.json", ".json")
        if plan.get("review") != "sweep":
            raise ValueError("Unexpected analysis")
        if not is_fe and (
            plan["case"] != req.case_name or plan["name"] != req.assembly
        ):
            raise ValueError("Wrong branch model or case")
        point = (
            pt.model_dump()
            if is_fe
            else {
                "right_nm": pt.torque_nm,
                "right_rpm": pt.speed_rpm,
                "temperature_c": pt.temperature_c,
                "duration_h": pt.duration_h,
            }
        )
        if not is_fe:
            for name in [
                "ratings",
                "stage1-case",
                "stage1-rating",
                "stage2-case",
                "stage2-rating",
            ]:
                c.source(prefix + "/" + name + ".json", ".json")
            verify = branch_result(job, req, pt, export=False)
            _, nodes, _ = review.shaft_results(prefix, req)
            row["margins"] = [
                m
                for node in nodes
                if (m := margin(node, req.limits[node["shaft"] - 1])) is not None
            ]
            if any(row[k] != v for k, v in verify.items()):
                raise ValueError("Branch summary changed")
        else:
            verify_solve(job, row["fe"])
            base = data["model"].rsplit("/", 1)[0]
            original = review.read(c.source(base + "/plan.json", ".json"))
            if (
                plan["case"] != original["case"]
                or plan["name"] != original["name"]
                or not original.get("twin")
            ):
                raise ValueError("Unexpected twin assembly or case")
            for f, ext in (("mesh", ".npz"), ("analysis", ".json"), ("map", ".json")):
                if review.sha(c.source(prefix + "/" + f + ext, ext)) != review.sha(
                    c.source(base + "/" + f + ext, ext)
                ):
                    raise ValueError("FE mesh or analysis changed")
            if (
                row["fe"] != review.read(c.source(prefix + "/fe.json", ".json"))
                or row["fe"]["case"] != plan["case"]
                or row["checks"]
                != [
                    review.judge(row["max_um"], req.max_displacement_um, False),
                    review.judge(
                        row["centroid"]["max_mpa"], req.max_centroid_mpa, False
                    ),
                ]
                or row["displacement"]
                != review.read(c.source(prefix + "/field.json", ".json"))
                or row["centroid"]
                != review.read(c.source(prefix + "/recovered.json", ".json"))
                or row["max_um"] != row["displacement"]["max_mm"] * 1000
            ):
                raise ValueError("FE summary changed")
        if row["echo"] != verify_echo(job, point, is_fe):
            raise ValueError("Point readback changed")
    return data


def support_lines(plan, mapping, point):
    """Small-rotation slopes in the common DT frame, always toward increasing Z."""
    seats = point["displacement"]["seat_u_mm"]
    by_name = {name: seat for seat, name in plan["seat_names"].items()}
    if (
        len(by_name) != 12
        or set(mapping) != set(seats)
        or set(by_name.values()) != set(seats)
    ):
        raise ValueError("Expected twelve unique housing seats")
    if sorted(b[-1] for b in plan["bearings"]) != sorted(by_name):
        raise ValueError("Bearing labels do not match seats")
    lines = []
    for shaft in range(1, 7):
        pair = [by_name[b[-1]] for b in plan["bearings"] if b[0] == shaft]
        lo, hi = sorted(pair, key=lambda k: mapping[k]["position"][2])
        a, b = (mapping[k]["position"] for k in (lo, hi))
        span = b[2] - a[2]
        if span <= 0 or math.dist(a[:2], b[:2]) > 0.001:
            raise ValueError("Support centres must lie on one DT Z axis")
        dx, dy, dz = [1000 * (h - l) for h, l in zip(seats[hi], seats[lo], strict=True)]
        lines.append(
            {
                "point": point["inputs"]["name"],
                "shaft": shaft,
                "low_z": lo,
                "high_z": hi,
                "span_mm": span,
                "radial_um": math.hypot(dx, dy),
                "axial_um": dz,
                "slope_x_mrad": dx / span,
                "slope_y_mrad": dy / span,
                "slope_mrad": math.hypot(dx, dy) / span,
            }
        )
    pairs = []
    for i in (0, 1, 3, 4):
        first, second = lines[i : i + 2]
        delta = math.hypot(
            *(second[k] - first[k] for k in ("slope_x_mrad", "slope_y_mrad"))
        )
        pairs.append(
            {
                "point": point["inputs"]["name"],
                "side": "R" if i < 3 else "L",
                "stage": i % 3 + 1,
                "shaft_a": i + 1,
                "shaft_b": i + 2,
                "relative_mrad": delta,
            }
        )
    return lines, pairs


def report(branch, fields, title):
    if not branch and not fields:
        raise ValueError("Provide at least one sweep")
    studies = [
        complete(k, kind) for k, kind in [(branch, "branch"), (fields, "fields")] if k
    ]
    root = c.job("sweep-report")
    for study in studies:
        folder = root / study["kind"]
        folder.mkdir()
        if study["kind"] == "fields":
            base = study["model"].rsplit("/", 1)[0]
            plan = review.read(c.source(base + "/plan.json", ".json"))
            mapping = review.read(c.source(base + "/map.json", ".json"))
            for point in study["points"]:
                point["lines"], point["pairs"] = support_lines(plan, mapping, point)
            for name in ("lines", "pairs"):
                review.table(
                    folder / (name + ".csv"),
                    [row for point in study["points"] for row in point[name]],
                )
        if study["kind"] == "branch":
            margins = [
                {"point": p["inputs"]["name"], **m}
                for p in study["points"]
                for m in p["margins"]
            ]
            if margins:
                review.table(folder / "margins.csv", margins)
        if (
            summarize(folder, study["points"], study["kind"] == "fields")
            != study["governing"]
        ):
            raise ValueError("Governing point mismatch")
        study["decision"] = review.verdict(
            [x for p in study["points"] for x in p["checks"]],
            study["kind"] == "branch" and study["request"]["confirmed"],
            [x for p in study["points"] for x in p["warnings"]],
        )
    c.save(root / "data.json", {"title": title, "studies": studies})
    with (root / "render.log").open("w", encoding="utf8") as log:
        proc = subprocess.run(
            [sys.executable, "-P", "-m", "romax_mcp.sweep_pdf"],
            cwd=root,
            env={
                **os.environ,
                "ROMAX_WORKSPACE": str(c.workspace()),
                "PYTHONUTF8": "1",
            },
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=log,
            check=False,
            timeout=180,
        )
    if proc.returncode or not (root / "review.pdf").is_file():
        raise ValueError(
            "Report generation failed. Check " + c.relative(root / "render.log")
        )
    out = {
        "ok": True,
        "pdf": c.relative(root / "review.pdf"),
        "folder": c.relative(root),
        "data": c.relative(root / "data.json"),
        "decisions": {s["kind"]: s["decision"] for s in studies},
    }
    c.save(root / "summary.json", out)
    return out
