"""Controlled native shaft and LTCA runs on independent model copies."""

import csv
import hashlib
import itertools
import json
import os
import shutil
import subprocess
import sys
from math import hypot, isfinite, sqrt
from typing import Literal

from pydantic import Field, PositiveFloat, model_validator

from . import analysis, detail
from . import core as c
from .rexs import Spec


class Case(Spec):
    assembly: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,47}$")
    case_name: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,30}$")


def read(p):
    return json.loads(p.read_text("utf8"))


def sha(p):
    with p.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def table(path, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as file:
        w = csv.DictWriter(file, fieldnames=list(rows[0]))
        w.writeheader()
        for r in rows:
            w.writerow(
                {
                    k: "'" + v
                    if isinstance(v, str)
                    and v.lstrip().startswith(("=", "+", "-", "@"))
                    else v
                    for k, v in r.items()
                }
            )


def desktop(src, folder, case, mode, **extras):
    if os.name != "nt" or os.getenv("ROMAX_ENABLE_DESKTOP") != "1":
        raise RuntimeError("Chinese DT 2022.1 and ROMAX_ENABLE_DESKTOP=1 required")
    folder.mkdir(exist_ok=True)
    shutil.copyfile(src, folder / "source.rnx")
    c.save(folder / "recipe.json", {})
    c.save(
        folder / "plan.json",
        dict(
            name=case.assembly, case=case.case_name, bearings=[], review=mode, **extras
        ),
    )
    with c.lock(), (folder / "worker.log").open("w", encoding="utf8") as log:
        proc = subprocess.Popen(
            [str(c.exe())],
            cwd=folder,
            env=c.native_environment(),
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=log,
        )
        try:
            subprocess.run(
                [
                    sys.executable,
                    "-P",
                    "-m",
                    "romax_mcp.native_ui",
                    str(proc.pid),
                    str(folder),
                    "review",
                ],
                env={**os.environ, "PYTHONUTF8": "1", "PYTHONUNBUFFERED": "1"},
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=log,
                check=True,
                timeout=360,
            )
            if proc.wait(timeout=20):
                raise RuntimeError("DT exit failed")
        except subprocess.SubprocessError as e:
            fail = folder / "failure.json"
            raise RuntimeError(
                f"{c.relative(folder)}: {read(fail) if fail.is_file() else str(e)}"
            ) from e
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=10)


class Material(Spec):
    name: str = Field(min_length=1, max_length=70)
    yield_mpa: PositiveFloat
    ultimate_mpa: PositiveFloat
    endurance_mpa: PositiveFloat = Field(
        description="Corrected fully reversed bending endurance at the section, before Kf."
    )
    kf_bending: float = Field(ge=1)
    kt_bending: float = Field(ge=1)
    kt_axial: float = Field(ge=1)
    kt_torsion: float = Field(ge=1)

    @model_validator(mode="after")
    def physical(self):
        if (
            self.yield_mpa > self.ultimate_mpa
            or self.endurance_mpa > self.ultimate_mpa
            or self.kf_bending > self.kt_bending
        ):
            raise ValueError("Require Sy and Se <= Su, Kf <= Kt")
        return self


class ShaftLimits(Spec):
    material: Material | None = None
    min_static: PositiveFloat | None = None
    min_fatigue: PositiveFloat | None = None
    max_deflection_um: PositiveFloat | None = None


class ShaftRequest(Case):
    limits: tuple[ShaftLimits, ShaftLimits, ShaftLimits]
    confirmed: bool = False


def stress(bending, axial, torsion, m):
    b, a, t = map(abs, (bending, axial, torsion))
    vm = hypot(b + a, sqrt(3) * t)
    if m is None:
        return vm, None, None
    local = hypot(m.kt_bending * b + m.kt_axial * a, sqrt(3) * m.kt_torsion * t)
    mean = hypot(m.kt_axial * a, sqrt(3) * m.kt_torsion * t)
    ratio = m.kf_bending * b / m.endurance_mpa + mean / m.ultimate_mpa
    return vm, m.yield_mpa / local if local else None, 1 / ratio if ratio else None


def judge(value, limit, minimum=True):
    if limit is None or value is None or not isfinite(value):
        return "待确认"
    return "满足" if (value >= limit if minimum else value <= limit) else "不满足"


def verdict(checks, confirmed, warnings=()):
    if "不满足" in checks:
        return "不合格" if confirmed else "试算未达标"
    return (
        "合格"
        if checks and confirmed and not warnings and all(v == "满足" for v in checks)
        else "待确认"
    )


def section(rows, header, units):
    (i,) = [k for k, r in enumerate(rows) if r == header]
    if rows[i + 1] != units:
        raise ValueError("Unexpected DT shaft units")
    block = []
    for r in rows[i + 2 :]:
        if not r or not r[0].isdigit():
            break
        if len(r) != len(units) or int(r[0]) != len(block) + 1:
            raise ValueError("Incomplete node table")
        block.append(r)
    if len(block) < 2:
        raise ValueError("No shaft nodes")
    return block


def number(x):
    n = float(x)
    if not isfinite(n):
        raise ValueError("Non-finite DT result")
    return n


def shaft(rows, i, case, limits):
    if rows[0] != ["工况名称:", f"Shaft{i} ({case})"] or ["失败:", "0"] not in rows:
        raise ValueError("Wrong or failed shaft result")
    d = section(
        rows,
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
    )
    s = section(
        rows,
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
        ["", "(mm)", "(MPa)", "(MPa)", "", "(MPa)", "(MPa)", "", "(MPa)", "(MPa)"],
    )
    if [r[:2] for r in d] != [r[:2] for r in s]:
        raise ValueError("Mismatched shaft stations")
    (supports,) = [
        sorted(map(number, r[2:]))
        for r in rows
        if len(r) == 4 and r[:2] == ["位置 (mm)", ""]
    ]

    def at(z):
        (row,) = [r for r in d if abs(number(r[1]) - z) < 0.0011]
        return list(map(number, row[3:5]))

    z1, z2 = supports
    if z2 <= z1:
        raise ValueError("Coincident supports")
    v1, v2 = at(z1), at(z2)
    data = []
    for point, st in zip(d, s):
        z, radial, x, y, uz = map(number, point[1:6])
        frac = (z - z1) / (z2 - z1)
        defl = hypot(*(q - p - frac * (r - p) for q, p, r in zip([x, y], v1, v2)))
        for k, side in enumerate(("L", "R")):
            b, a, t = [number(st[j + k]) for j in (2, 5, 8)]
            vm, ns, nf = stress(b, a, t, limits.material)
            data.append(
                {
                    "shaft": i,
                    "node": int(st[0]),
                    "side": side,
                    "z_mm": z,
                    "radial_um": radial,
                    "x_um": x,
                    "y_um": y,
                    "axial_um": uz,
                    "deflection_um": defl,
                    "bending_mpa": b,
                    "axial_mpa": a,
                    "torsion_mpa": t,
                    "vm_mpa": vm,
                    "static_sf": ns,
                    "fatigue_sf": nf,
                }
            )

    def low(key):
        return min((x[key] for x in data if x[key] is not None), default=None)

    peak = max(data, key=lambda r: r["vm_mpa"])
    worst = min(data, key=lambda r: r["fatigue_sf"] or float("inf"))
    out = {
        "shaft": i,
        "nodes": len(d),
        "supports_mm": supports,
        "peak": peak,
        "radial_um": max(x["radial_um"] for x in data),
        "deflection_um": max(x["deflection_um"] for x in data),
        "static_sf": low("static_sf"),
        "fatigue_sf": low("fatigue_sf"),
        "fatigue_station_mm": worst["z_mm"] if worst["fatigue_sf"] else None,
    }
    out["checks"] = {
        "static": judge(out["static_sf"], limits.min_static),
        "fatigue": judge(out["fatigue_sf"], limits.min_fatigue),
        "deflection": judge(out["deflection_um"], limits.max_deflection_um, False),
    }
    return out, data


def run_shafts(model, request):
    src = c.source(model, ".rnx")
    folder = c.job("shafts")
    desktop(src, folder, request, "shaft")
    summaries, data, warnings = shaft_results(c.relative(folder), request)
    return save_shafts(folder, model, request, summaries, data, warnings)


def shaft_results(folder, request):
    summaries = []
    data = []
    warnings = []
    for i, lim in enumerate(request.limits, 1):
        rows = read(c.source(folder + f"/shaft{i}.json", ".json"))
        result, values = shaft(rows, i, request.case_name, lim)
        summaries.append(result)
        data.extend(values)
        warnings.extend(
            " ".join(r) for r in rows if r and (r[0] == "警告" or "警告" in r[1:])
        )
    warnings = list(dict.fromkeys(warnings))
    return summaries, data, warnings


def save_shafts(folder, model, request, summaries, data, warnings):
    table(folder / "nodes.csv", data)
    checks = [v for row in summaries for v in row["checks"].values()]
    report = {
        "ok": True,
        "kind": "shafts",
        "model": model,
        "sha256": sha(folder / "source.rnx"),
        "request": request.model_dump(),
        "folder": c.relative(folder),
        "shafts": summaries,
        "csv": c.relative(folder / "nodes.csv"),
        "warnings": warnings,
        "decision": verdict(checks, request.confirmed, warnings),
        "scope": "DT static nodes, support chord incl. extensions. Goodman screening: fully reversed rotating bending, steady axial/torsional mean. No shock, variable-amplitude damage or DIN 743.",
    }
    c.save(folder / "summary.json", report)
    return report


class Point(Spec):
    name: str = Field(min_length=1, max_length=48, pattern=r"^[\w-]+$")
    speed_rpm: float = Field(ge=-200000, le=200000)
    torque_nm: float = Field(ge=-1e7, le=1e7)
    duration_h: PositiveFloat = Field(le=1e8)
    temperature_c: float = Field(gt=-273.15, le=1000)

    @model_validator(mode="after")
    def rotating(self):
        if not self.speed_rpm or not self.torque_nm:
            raise ValueError(
                "Rotating loaded blocks only. Separate standstill/static and coast checks."
            )
        return self


class Mesh(Spec):
    pinion_teeth: int = Field(ge=3, le=999)
    wheel_teeth: int = Field(ge=3, le=999)
    centre_mm: PositiveFloat


class Spectrum(Spec):
    points: list[Point] = Field(min_length=1, max_length=120)
    target_h: PositiveFloat
    min_static_sf: PositiveFloat | None = None
    basis: Literal[
        "referenceLifeSec", "isoTS16281ReferenceLifeSec", "isoTS16281ModifiedLifeSec"
    ] = "referenceLifeSec"
    meshes: tuple[Mesh, Mesh] | None = None
    confirmed: bool = False

    @model_validator(mode="after")
    def unique(self):
        if len({p.name for p in self.points}) != len(self.points):
            raise ValueError("Duplicate duty block")
        return self


LIVES = ("referenceLifeSec", "isoTS16281ReferenceLifeSec", "isoTS16281ModifiedLifeSec")


def extract(rows):
    groups = {}
    for row in rows:
        g = groups.setdefault(row["owner"], {})
        name = row["name"]
        if name in g:
            raise ValueError("Duplicate result at " + row["owner"])
        g[name] = (number(row["value"]), row["unit"])
    return groups


def field(g, k, unit):
    x, u = g[k]
    if u != unit:
        raise ValueError("Unexpected unit for " + k)
    return x


def bearings(cases, request, owners):
    totals = []
    details = []
    hours = sum(p.duration_h for p in request.points)
    if len(cases) != len(request.points) or not owners:
        raise ValueError("Incomplete spectrum")
    for owner in sorted(owners):
        damage = {k: [] for k in LIVES}
        name = owner.split(">>")[0].rsplit("\\", 1)[-1]
        static = []
        radial = []
        for case, p in zip(cases, request.points):
            group = case[owner]
            sf = field(group, "staticSafetyFactor", "none")
            load = field(group, "radialLoadMagnitude", "force")
            equiv = field(group, "dynamicEquivLoad", "force")
            if min(sf, load, equiv) < 0 or not sf:
                raise ValueError("Invalid bearing result")
            static.append(sf)
            radial.append(load)
            values = {
                "bearing": name,
                "owner": owner,
                "point": p.name,
                "duration_h": p.duration_h,
                "share": p.duration_h / hours,
                "rpm": p.speed_rpm,
                "torque_nm": p.torque_nm,
                "temperature_c": p.temperature_c,
                "radial_n": load,
                "dynamic_equivalent_n": equiv,
                "static_sf": sf,
            }
            for key in LIVES:
                life = field(group, key, "time") / 3600 if key in group else None
                if life is not None and life <= 0:
                    raise ValueError("Invalid life returned by DT")
                values[key + "_h"] = life
                values[key + "_damage"] = p.duration_h / life if life else None
                if life:
                    damage[key].append(p.duration_h / life)
            details.append(values)
        bases = {}
        for key, terms in damage.items():
            if len(terms) != len(cases):
                continue
            total = sum(terms)
            if total <= 0:
                raise ValueError("Zero or invalid damage")
            bases[key] = {
                "block_damage": total,
                "equivalent_h": hours / total,
                "target_damage": request.target_h * total / hours,
                "worst_point": request.points[terms.index(max(terms))].name,
            }
        choice = bases.get(request.basis, {})
        eq = choice.get("equivalent_h")
        totals.append(
            {
                "bearing": name,
                "owner": owner,
                "max_radial_n": max(radial),
                "min_static_sf": min(static),
                "bases": bases,
                "equivalent_h": eq,
                "target_damage": choice.get("target_damage"),
                "worst_point": choice.get("worst_point"),
                "checks": {
                    "life": judge(eq, request.target_h),
                    "static": judge(min(static), request.min_static_sf),
                },
            }
        )
    return totals, details


def mesh_check(groups, point, meshes):
    rows = []
    ratio = 1.0
    for index, m in enumerate(meshes, 1):
        (g,) = [
            v
            for k, v in groups.items()
            if f"\\Stage{index}@@" in k and "drivingForceTangential" in v
        ]
        dw = 2 * m.centre_mm * m.pinion_teeth / (m.pinion_teeth + m.wheel_teeth)
        torque = abs(point.torque_nm) * ratio
        ft = 2000 * torque / dw
        observed = abs(field(g, "drivingForceTangential", "force"))
        ratio *= m.wheel_teeth / m.pinion_teeth
        rows.append(
            {
                "point": point.name,
                "stage": index,
                "dw_mm": dw,
                "ideal_nm": torque,
                "hand_n": ft,
                "romax_n": observed,
                "relative": abs(ft - observed) / ft,
            }
        )
    return rows


def spectrum(model, template, request, timeout):
    src = c.source(model, ".rnx")
    root = c.read_xml(c.source(template, ".xml"))
    variables = analysis.check_driver(root)
    box, cycle = variables[2]["owner"].split(">>")
    path = cycle.split("\\")
    if len(path) != 2 or not all(path):
        raise ValueError("Expected a named duty cycle and case")
    for r in root.iter("Result"):
        if r.get("name") == "drivingForceTangential":
            owner = r.getparent().get("name").removeprefix(".\\")
            if not owner.startswith(box + "\\") or owner.partition(">>")[2] != cycle:
                raise ValueError("Mesh output outside target model or case")
    owners = {
        r.getparent().get("name").removeprefix(".\\")
        for r in root.iter("Result")
        if r.get("name")
        in (*LIVES, "staticSafetyFactor", "dynamicEquivLoad", "radialLoadMagnitude")
    }
    if not owners or any(
        not k.startswith(box + "\\") or k.partition(">>")[2] != cycle + "\\" + path[1]
        for k in owners
    ):
        raise ValueError("Expected bearing outputs for one native case")
    folder = c.job("spectrum")
    source = folder / "source.rnx"
    shutil.copyfile(src, source)
    out = {
        "ok": False,
        "kind": "spectrum",
        "folder": c.relative(folder),
        "model": model,
        "sha256": sha(source),
        "template": template,
        "request": request.model_dump(),
        "variables": variables,
        "requested": len(request.points),
        "attempted": 0,
        "exceptions": [],
        "scope": "Duration-weighted life from independent DT static points. Only named template bearings. No standstill, transient or sequence effects.",
    }
    study = []
    checks = []
    try:
        for i, p in enumerate(request.points):
            control, echo = c.control(root, analysis.raw_inputs(p))
            row = c.batch(source, control, folder / f"case_{i:03}", timeout)
            row.update(
                operating_point=p.model_dump(),
                variables=echo,
                inputs=analysis.raw_inputs(p),
            )
            study.append(row)
            c.save(folder / "study.json", study)
            out["attempted"] = i + 1
            out["exceptions"].extend(
                {"point": p.name, "detail": e} for e in row.get("exceptions", [])
            )
            if not row["ok"]:
                raise ValueError(
                    f"{p.name}: {row['errors']}. No partial life estimate."
                )
        groups = [extract(r["results"]) for r in study]
        totals, parts = bearings(groups, request, owners)
        hand = (
            [
                item
                for g, p in zip(groups, request.points)
                for item in mesh_check(g, p, request.meshes)
            ]
            if request.meshes
            else []
        )
        if hand:
            table(folder / "hand.csv", hand)
        table(folder / "bearings.csv", parts)
        c.export_csv(folder / "results.csv", study)
        checks = [x for t in totals for x in t["checks"].values()]
        out.update(
            ok=True,
            bearings=totals,
            block_h=sum(p.duration_h for p in request.points),
            decision=verdict(checks, request.confirmed, out["exceptions"]),
            hand=hand,
            csv=c.relative(folder / "bearings.csv"),
            raw=c.relative(folder / "study.json"),
        )
    except (ValueError, KeyError, RuntimeError, OSError) as e:
        out.update(error=str(e), decision="待确认")
    c.save(folder / "summary.json", out)
    return out


class Lead(Case):
    stage: Literal[1, 2]
    gear: Literal[1, 2] = 1
    candidates: list[detail.Flank] = Field(default_factory=list, max_length=10)
    max_khbeta: PositiveFloat | None = None
    max_line_load_n_mm: PositiveFloat | None = None

    @model_validator(mode="after")
    def comparable(self):
        if len({q.side for q in self.candidates}) > 1 or len(
            {q.model_dump_json() for q in self.candidates}
        ) != len(self.candidates):
            raise ValueError("Compare distinct modifications on one flank")
        for q in self.candidates:
            if max(abs(x) for k, x in q.model_dump().items() if k != "side") > 100:
                raise ValueError("Trial changes limited to 100 um")
        return self


def contact(data):
    if (
        len(data) < 11
        or data[2][0] != "计算值khbeta"
        or data[3] != ["", "齿面距离 (mm)", "滚动角 (deg)", "单位长度载荷 (N/mm)"]
        or data[9][0] != "滚动角 (deg)"
    ):
        raise ValueError("Unknown DT LTCA chart or units")
    face = list(map(number, data[8][2:]))
    grid = [list(map(number, row)) for row in [data[9][1:], *data[10:]]]
    if len(face) < 3 or any(len(r) != len(face) + 1 for r in grid):
        raise ValueError("Incomplete LTCA grid")
    angle = [r[0] for r in grid]
    loads = [r[1:] for r in grid]
    for axis in (face, angle):
        if any(a >= b for a, b in itertools.pairwise(axis)):
            raise ValueError("Non-increasing chart axis")
    peak = max(map(max, loads))
    if data[1][0] != "实际总重合度:" or number(data[1][1]) <= 0:
        raise ValueError("Missing actual overlap")
    kh = number(data[2][1])
    if (
        kh <= 0
        or peak <= 0
        or min(map(min, loads)) < 0
        or abs(peak - number(data[4][-1])) > max(0.002, peak * 0.0005)
    ):
        raise ValueError("Invalid LTCA scale")
    band = [
        i
        for i, x in enumerate(face)
        if min(x - face[0], face[-1] - x) <= 0.1 * (face[-1] - face[0])
    ]
    edge = max(max(r[j] for j in band) for r in loads)
    return {
        "contact_ratio": number(data[1][1]),
        "khbeta": kh,
        "peak_n_mm": peak,
        "edge_n_mm": edge,
        "face_mm": face,
        "roll_deg": angle,
        "load_n_mm": loads,
    }


def select_best(trials):
    # Conservative discrete search. Require a significant improvement without worsening the other two measures.
    baseline = trials[0]
    keys = ("khbeta", "peak_n_mm", "edge_n_mm")

    def score(t):
        return sum(t[k] / max(baseline[k], 1e-8) for k in keys) / len(keys)

    eligible = [
        t
        for t in trials
        if t["contact_ratio"] >= baseline["contact_ratio"]
        and all(t[k] <= baseline[k] * (1 + 1e-6) for k in keys)
    ]
    winner = min(eligible, key=score)
    return winner if score(winner) < score(baseline) * 0.999 else baseline


def optimize(model, request):
    src = c.source(model, ".rnx")
    folder = c.job("lead")
    trials = []
    source = folder / "original.rnx"
    shutil.copyfile(src, source)
    out = {
        "kind": "lead",
        "folder": c.relative(folder),
        "model": model,
        "sha256": sha(source),
        "request": request.model_dump(),
        "ok": False,
        "trials": trials,
        "scope": "Native single-mesh LTCA. Discrete comparison in a single linked case. No strength or manufacturing approval.",
    }
    for i, q in enumerate([None] + request.candidates):
        job = folder / f"trial_{i:02}"
        try:
            desktop(
                source,
                job,
                request,
                "contact",
                stage=request.stage,
                gear=request.gear,
                flank=q.model_dump() if q else None,
            )
            raw = read(job / "contact.json")
            values = contact(raw)
            grid = {k: values.pop(k) for k in ("face_mm", "roll_deg", "load_n_mm")}
            c.save(job / "grid.json", grid)
            with (job / "grid.csv").open(
                "w", newline="", encoding="utf-8-sig"
            ) as stream:
                writer = csv.writer(stream)
                writer.writerow(["roll_deg/face_mm", *grid["face_mm"]])
                for angle, row in zip(grid["roll_deg"], grid["load_n_mm"]):
                    writer.writerow([angle, *row])
            warnings = (
                read(job / "messages.json") if (job / "messages.json").exists() else []
            )
            trials.append(
                dict(
                    index=i,
                    model=c.relative(job / ("candidate.rnx" if q else "source.rnx")),
                    grid=c.relative(job / "grid.json"),
                    flank=read(job / "flank.json") if q else None,
                    warnings=warnings,
                    **values,
                )
            )
            c.save(folder / "summary.json", out)
        except (RuntimeError, ValueError, OSError, IndexError) as e:
            out.update(error=str(e), failed_trial=i)
            c.save(folder / "summary.json", out)
            return out
    best = select_best(trials)
    out.update(
        ok=True,
        best_index=best["index"],
        best_model=best["model"],
        checks={
            "khbeta": judge(best["khbeta"], request.max_khbeta, False),
            "peak": judge(best["peak_n_mm"], request.max_line_load_n_mm, False),
        },
    )
    c.save(folder / "summary.json", out)
    return out


class ReportCriteria(Spec):
    min_bending: PositiveFloat | None = None
    min_contact: PositiveFloat | None = None
    max_hand_relative: PositiveFloat | None = None
    confirmed: bool = False


def artifact(folder, kind):
    path = c.source(folder + "/summary.json", ".json")
    obj = read(path)
    if (
        not obj["ok"]
        or obj["kind"] != kind
        or obj["folder"] != folder
        or c.relative(path.parent) != folder
    ):
        raise ValueError("Expected successful " + kind + " job")
    name = "original.rnx" if kind == "lead" else "source.rnx"
    if sha(c.source(folder + "/" + name, ".rnx")) != obj["sha256"]:
        raise ValueError("Model copy changed")
    return obj


def verify_sources(sh, sp):
    """Recompute the checks from the native node tables and operating point results."""
    req = ShaftRequest.model_validate(sh["request"])
    summaries, expected, warnings = shaft_results(sh["folder"], req)
    if (
        summaries != sh["shafts"]
        or warnings != sh["warnings"]
        or sh["csv"] != sh["folder"] + "/nodes.csv"
    ):
        raise ValueError("Shaft summary mismatch")
    with c.source(sh["csv"], ".csv").open(encoding="utf-8-sig") as f:
        nodes = list(csv.DictReader(f))
    if nodes != [
        {k: str(v) if v is not None else "" for k, v in row.items()} for row in expected
    ]:
        raise ValueError("Shaft stations missing or modified")
    cfg = Spectrum.model_validate(sp["request"])
    rows = read(c.source(sp["folder"] + "/study.json", ".json"))
    if len(rows) != len(cfg.points) or any(
        not row["ok"]
        or row["operating_point"] != pt.model_dump()
        or row["inputs"] != analysis.raw_inputs(pt)
        or row["folder"] != sp["folder"] + f"/case_{i:03}"
        for i, (row, pt) in enumerate(zip(rows, cfg.points))
    ):
        raise ValueError("Incomplete or modified spectrum")
    groups = [extract(row["results"]) for row in rows]
    owners = {
        owner
        for g in groups
        for owner, fields in g.items()
        if "staticSafetyFactor" in fields
    }
    box, duty = sp["variables"][2]["owner"].split(">>")
    if any(
        not k.startswith(box + "\\")
        or k.partition(">>")[2] != duty + "\\" + req.case_name
        for k in owners
    ):
        raise ValueError("Bearing outputs differ from source case")
    totals, _ = bearings(groups, cfg, owners)
    hand = (
        [
            item
            for g, pt in zip(groups, cfg.points)
            for item in mesh_check(g, pt, cfg.meshes)
        ]
        if cfg.meshes
        else []
    )
    exceptions = [
        {"point": pt.name, "detail": exc}
        for row, pt in zip(rows, cfg.points)
        for exc in row.get("exceptions", [])
    ]
    if (
        totals != sp["bearings"]
        or hand != sp["hand"]
        or exceptions != sp["exceptions"]
        or sum(p.duration_h for p in cfg.points) != sp["block_h"]
    ):
        raise ValueError("Bearing or hand check mismatch")
    for obj, name, issues in [(sh, "shafts", warnings), (sp, "bearings", exceptions)]:
        obj["decision"] = verdict(
            [v for row in obj[name] for v in row["checks"].values()],
            obj["request"]["confirmed"],
            issues,
        )
    return nodes


def report(shafts, spectrum, leads, gear_detail, title, criteria):
    sh = artifact(shafts, "shafts")
    sp = artifact(spectrum, "spectrum")
    studies = [artifact(p, "lead") for p in leads]
    case = sh["request"]["case_name"]
    signature = sh["sha256"]
    box = sh["request"]["assembly"]
    owner = sp["variables"][2]["owner"]
    if (
        any(x["sha256"] != signature for x in [sp, *studies])
        or not owner.startswith(box + ">>")
        or owner.split("\\")[-1] != case
        or any(
            (x["request"]["case_name"], x["request"]["assembly"]) != (case, box)
            for x in studies
        )
    ):
        raise ValueError("Mixed model, assembly or source case")
    plan = read(c.source(shafts + "/plan.json", ".json"))
    if (plan["name"], plan["case"], plan["review"]) != (box, case, "shaft"):
        raise ValueError("Shaft plan mismatch")
    stages = [s["request"]["stage"] for s in studies]
    if len(stages) != len(set(stages)):
        raise ValueError("Duplicate LTCA stage")
    warnings = list(sh["warnings"]) + [
        e["point"] + " " + e["detail"]["text"] for e in sp["exceptions"]
    ]
    checks = [
        x for item in sh["shafts"] + sp["bearings"] for x in item["checks"].values()
    ]
    gears = []
    if gear_detail:
        doc = read(c.source(gear_detail, ".json"))
        if (
            not doc["ok"]
            or not doc["rated"]
            or sha(c.source(doc["model"], ".rnx")) != signature
            or doc["rating"]["standard"] != "ISO 6336:2019"
        ):
            raise ValueError("Gear rating mismatch")
        native_plan = read(c.source(doc["folder"] + "/plan.json", ".json"))
        if native_plan["name"] != box or {b[-1] for b in native_plan["bearings"]} != {
            b["bearing"] for b in sp["bearings"]
        }:
            raise ValueError("Spectrum must cover the rated model bearing set")
        if doc["rating"]["csv"] != doc["folder"] + "/ratings.csv":
            raise ValueError("Wrong rating source")
        with c.source(doc["rating"]["csv"], ".csv").open(
            encoding="utf-8-sig"
        ) as stream:
            records = list(csv.DictReader(stream))
        if len(records) != len(doc["rating"]["rows"]):
            raise ValueError("Rating table incomplete")
        for gear, record in zip(doc["rating"]["rows"], records):
            if gear["case"] != case or box + ">>" + gear["duty"] + "\\" + case != owner:
                raise ValueError("Rating case mismatch")
            if [
                record[k]
                for k in (
                    "Dutycycle_name",
                    "Loadcase_name",
                    "Gear_name",
                    "GearMesh_name",
                )
            ] != [gear[k] for k in ("duty", "case", "gear", "mesh")] or [
                number(record[k]) for k in analysis.RATING_FIELDS
            ] != [
                gear[k]
                for k in (
                    "bending_mpa",
                    "contact_mpa",
                    "bending_safety",
                    "contact_safety",
                )
            ]:
                raise ValueError("Rating summary differs from CSV")
            gear["sf_check"] = judge(gear["bending_safety"], criteria.min_bending)
            gear["sh_check"] = judge(gear["contact_safety"], criteria.min_contact)
            checks.extend([gear["sf_check"], gear["sh_check"]])
            gears.append(gear)
        if len({g["gear"] for g in gears}) != 4 or len(gears) != 4:
            raise ValueError("Expected four rated gears")
        warnings.extend(doc.get("notes", []))
        for stage in doc["ui"]["stages"]:
            warnings.extend(
                f"Stage {stage['stage']}  {s}"
                for s in stage["rating_messages"]
                if s != "校核 通过" and not s.startswith("最差安全系数")
            )
    else:
        checks.append("待确认")
    if not sp["hand"] or len(stages) < 2:
        checks.append("待确认")
    for row in sp["hand"]:
        checks.append(judge(row["relative"], criteria.max_hand_relative, False))
    for s in studies:
        # Only baseline metrics can contribute to a decision about the input model.
        request = Lead.model_validate(s["request"])
        if [t["index"] for t in s["trials"]] != list(
            range(len(request.candidates) + 1)
        ):
            raise ValueError("Missing or reordered LTCA trials")
        baseline = s["trials"][0]
        for k, t in [("khbeta", "max_khbeta"), ("peak_n_mm", "max_line_load_n_mm")]:
            checks.append(judge(baseline[k], s["request"][t], False))
        for t in s["trials"]:
            if t.get("warnings"):
                warnings.append(
                    f"Stage {s['request']['stage']} 方案 {t['index']} 有求解消息，请查阅原始记录。"
                )
            raw = c.source(t["grid"], ".json")
            if c.relative(raw.parent) != s["folder"] + f"/trial_{t['index']:02}":
                raise ValueError("Grid outside trial")
            plan = read(c.source(c.relative(raw.parent) + "/plan.json", ".json"))
            if (
                plan["name"],
                plan["case"],
                plan["stage"],
                plan["gear"],
                plan["flank"],
            ) != (
                box,
                case,
                request.stage,
                request.gear,
                request.candidates[t["index"] - 1].model_dump() if t["index"] else None,
            ):
                raise ValueError("LTCA input mismatch")
            if (
                t["index"]
                and read(c.source(c.relative(raw.parent) + "/flank.json", ".json"))
                != t["flank"]
            ):
                raise ValueError("LTCA flank mismatch")
            native = contact(
                read(c.source(c.relative(raw.parent) + "/contact.json", ".json"))
            )
            for key in ("khbeta", "peak_n_mm", "edge_n_mm"):
                if t[key] != native[key]:
                    raise ValueError("Modified LTCA metrics")
            t["contact_ratio"] = native["contact_ratio"]
            grid = read(raw)
            if any(grid[k] != native[k] for k in ("load_n_mm", "roll_deg", "face_mm")):
                raise ValueError("Edited LTCA field")
            if (
                len(grid["load_n_mm"]) != len(grid["roll_deg"])
                or any(len(r) != len(grid["face_mm"]) for r in grid["load_n_mm"])
                or max(map(max, grid["load_n_mm"])) != t["peak_n_mm"]
            ):
                raise ValueError("LTCA data mismatch")
            t["data"] = grid
        if select_best(s["trials"])["index"] != s["best_index"]:
            raise ValueError("Rerun LTCA selection with contact ratio safeguard")
    confirmed = (
        criteria.confirmed and sh["request"]["confirmed"] and sp["request"]["confirmed"]
    )
    decision = verdict(checks, confirmed, warnings)
    nodes = verify_sources(sh, sp)
    folder = c.job("review")
    package = {
        "title": title,
        "case": case,
        "assembly": box,
        "sha256": signature,
        "shafts": sh,
        "nodes": nodes,
        "spectrum": sp,
        "leads": studies,
        "gears": gears,
        "warnings": warnings,
        "criteria": criteria.model_dump(),
        "decision": decision,
        "confirmed": confirmed,
    }
    c.save(folder / "data.json", package)
    with (folder / "render.log").open("w", encoding="utf8") as log:
        proc = subprocess.run(
            [sys.executable, "-P", "-m", "romax_mcp.review_pdf"],
            cwd=folder,
            check=False,
            env={**os.environ, "PYTHONUTF8": "1"},
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=log,
            timeout=120,
        )
    dest = folder / "review.pdf"
    if proc.returncode or not dest.is_file() or dest.stat().st_size < 5000:
        raise ValueError(
            f"PDF failed. Install the report extra and a CJK font. See {c.relative(folder / 'render.log')}"
        )
    out = {
        "ok": True,
        "folder": c.relative(folder),
        "pdf": c.relative(dest),
        "data": c.relative(folder / "data.json"),
        "decision": decision,
        "warning_count": len(warnings),
        "scope": "Supplied baseline checks only. No full gearbox approval.",
    }
    c.save(folder / "summary.json", out)
    return out
