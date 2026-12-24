"""Experimental blank-design assembly. No CAD, REXS or model XML import."""

import json
import os
import re
import shutil
import subprocess
import sys
from itertools import pairwise
from math import cos, dist, prod, radians

from . import core as c
from .rexs import RollingSupport

SCOPE = (
    "Unloaded concept assembly only. No strength, interference, life or solve approval."
)


def is_nu(code):
    return re.fullmatch(r"NU[0-9]+R?", code) is not None


def plan(train, *, opposed=False):
    """Compile an explicit Train to wizard inputs in mm. No desktop or licence needed."""
    if train.ports or len(train.shafts) != 3 or len(train.pairs) != 2:
        raise ValueError(
            "Native assembly requires three shafts, two pairs and no power ports"
        )
    bearings, expected, centres, notes, origins = [], [], [], [], []
    for stage, p in enumerate(train.pairs, 1):
        if max(p.teeth) > 999:
            raise ValueError(
                "Native wizard supports cylindrical pairs with up to 999 teeth"
            )
        centre = dist(
            train.shafts[stage - 1].origin[1:], train.shafts[stage].origin[1:]
        )
        nominal = p.mn * sum(p.teeth) / (2 * cos(radians(p.beta_deg)))
        if abs(centre - nominal) > 1e-4:
            raise ValueError(
                f"Stage {stage}: shaft spacing {centre} vs unshifted pitch {nominal} mm"
            )
        centres.append(centre)
    for i, s in enumerate(train.shafts, 1):
        x, y, z = s.origin
        origins.append([y, z, x])
        if len(s.sections) > 8 or len(s.supports) != 2:
            raise ValueError(
                "Native recipe needs 1–8 solid sections and two bearings per shaft"
            )
        end = x
        seats = []
        spans = []
        for length, d in s.sections:
            seats.append((end, end + length, d))
            end += length
        paired = (
            opposed
            and all(isinstance(b, RollingSupport) for b in s.supports)
            and {b.axial for b in s.supports} == {"positive", "negative"}
        )
        for k, b in enumerate(s.supports):
            if (
                not isinstance(b, RollingSupport)
                or not re.fullmatch(r"[A-Za-z0-9_. -]{1,30}", b.manufacturer)
                or not re.fullmatch(r"[A-Za-z0-9_./ +\-]{1,32}", b.designation)
            ):
                raise ValueError(
                    "Specify explicit catalogue and radial ball designation. No automatic substitution"
                )
            if is_nu(b.designation) and not k:
                raise ValueError("NU bearings require a floating end")
            if not paired and b.axial != ("both_directions", "no_direction")[k]:
                raise ValueError("Order supports as fixed, then floating")
            lo, hi = b.x - b.width / 2, b.x + b.width / 2
            if b.od_mm <= b.bore_mm or not any(
                a <= lo + 1e-6 and hi <= e + 1e-6 and abs(d - b.bore_mm) < 1e-6
                for a, e, d in seats
            ):
                raise ValueError(f"Shaft {i}: invalid bearing dimensions or seat")
            n = len(bearings) + 1
            suffix = re.sub(r"[^a-zA-Z0-9_-]", "_", b.manufacturer + b.designation)
            label = f"B{n}_{suffix}_" + ("Float" if k else "Fixed")
            if paired:
                label = f"B{n}_{suffix}_" + ("Pos" if b.axial == "positive" else "Neg")
            owner = f"Shaft{i} 装配"
            bearings.append(
                [
                    i,
                    b.designation,
                    [b.bore_mm, b.od_mm, b.width],
                    round(b.x - x, 6),
                    b.manufacturer,
                    label,
                ]
            )
            spans.append((lo, hi, label))
            expected.append([owner, label, b.x - x])
        for stage, p in enumerate(train.pairs, 1):
            if i in (stage, stage + 1):
                half = p.widths[i - stage] / 2
                label = f"齿轮 {stage}_{i - stage + 1}"
                spans.append((p.x - half, p.x + half, label))
                expected.append([f"Stage{stage}", label, p.x - x])
        if any(lo < x - 1e-6 or hi > end + 1e-6 for lo, hi, _ in spans):
            raise ValueError(f"Shaft {i}: component outside shaft")
        for a, b in pairwise(sorted(spans)):
            gap = b[0] - a[1]
            if gap < -1e-6:
                raise ValueError(f"Shaft {i}: overlap {a[2]}, {b[2]}")
            if gap < 0.1:
                notes.append(
                    f"Shaft {i}: {gap:.6g} mm between {a[2]} and {b[2]}. Review axial clearance."
                )
    return {
        "gear_types": ["spur" if not p.beta_deg else "helical" for p in train.pairs],
        "name": train.name,
        "origins_mm": origins,
        "centres_mm": centres,
        "bearings": bearings,
        "expected_offsets_mm": expected,
        "notes": notes,
        "scope": SCOPE,
        "ratio": prod(p.teeth[1] / p.teeth[0] for p in train.pairs),
    }


def audit(spec, result):
    """Match complete native paths and offsets by identity, independent of return order."""
    if not result.get("ok") or result.get("errors") or result.get("exceptions"):
        raise ValueError("Batch readback failed")
    box = spec["name"]
    rows = {r["owner"]: r["value"] for r in result["results"] if r["name"] == "parts"}

    def objects(owner):
        return re.findall(
            r"(\w+)\{'([^']+)'\}(?:\s+offset\s*=\s*([+\-\deE.]+))?", rows[owner]
        )

    def paths(owner):
        return sorted((kind, path) for kind, path, _ in objects(owner))

    if paths(".") != [("SSDGearbox", "/" + box)]:
        raise ValueError("Unexpected root")
    expected = {}
    for owner, label, offset in spec["expected_offsets_mm"]:
        expected.setdefault(owner, {})[label] = offset
    prefix_class = (
        "SSDDetailedHelicalGear" if spec.get("detail") else "SSDConceptHelicalGear"
    )
    children = [
        (
            "SSDShaftAssembly" if k.startswith("Shaft") else prefix_class + "Set",
            f"/{box}/{k}",
        )
        for k in expected
    ]
    if paths(box) != sorted(children):
        raise ValueError("Unexpected shaft assemblies or stages")
    measured = []
    for owner, items in expected.items():
        prefix = f"/{box}/{owner}/"
        shaft = owner.startswith("Shaft")
        kind = "SSDBearing" if shaft else prefix_class
        members = [
            (
                "SSDPowerLoad"
                if n in ("Driver", "Driven", "DriverL", "DrivenL")
                else kind,
                prefix + n,
            )
            for n in items
        ]
        if shaft:
            members.append(("SSDShaft", prefix + owner.split()[0]))
        key = box + "\\" + owner
        if paths(key) != sorted(members):
            raise ValueError(f"Missing, duplicate or unexpected part in {owner}")
        for cls, path, raw in objects(key):
            if cls not in (kind, "SSDPowerLoad"):
                continue
            target = items[path[len(prefix) :]]
            actual = float(raw) * 1000
            if not abs(actual - target) <= 0.00051:
                raise ValueError(f"{path}: {actual} vs {target} mm")
            measured.append({"path": path, "expected_mm": target, "read_mm": actual})
    return measured


def verify(spec, model, parts):
    box = spec["name"]
    owners = list(dict.fromkeys(row[0] for row in spec["expected_offsets_mm"]))
    report = parts(model, [".", box] + [box + "\\" + o for o in owners])
    data = {"ok": False, "model": model, "batch": report.get("folder"), "scope": SCOPE}
    try:
        data.update(offsets=audit(spec, report), ok=True)
    except (KeyError, ValueError, TypeError) as e:
        data.update(error=str(e))
    return data


def build(train, parts, *, inspect_model=None, configure_model=None, spec=None):
    spec = spec or plan(train)
    if os.name != "nt" or os.getenv("ROMAX_ENABLE_DESKTOP") != "1":
        raise RuntimeError("Requires Windows and ROMAX_ENABLE_DESKTOP=1")
    housing_job = spec.get("housing")
    folder = c.job(
        "housing-solve"
        if housing_job
        else "native-inspect"
        if inspect_model
        else "native"
    )
    c.save(folder / "recipe.json", train.model_dump() if train is not None else {})
    c.save(folder / "plan.json", spec)
    out = {
        "ok": False,
        "folder": c.relative(folder),
        "log": c.relative(folder / "worker.log"),
        "scope": spec["scope"],
        "notes": spec["notes"],
    }
    target = folder / "assembly.rnx"
    if configure_model:
        shutil.copyfile(c.source(configure_model, ".rnx"), folder / "source.rnx")
        out["configured_copy_of"] = configure_model
    if inspect_model:
        shutil.copyfile(c.source(inspect_model, ".rnx"), target)
        out["inspected_copy_of"] = inspect_model
    try:
        if housing_job:
            from . import housing

            housing.copy_mesh(housing_job, folder, count=12 if spec.get("twin") else 6)
            out["prepared"] = housing_job
        with c.lock(), (folder / "worker.log").open("w", encoding="utf8") as log:
            env = {**os.environ, "PYTHONUTF8": "1", "PYTHONUNBUFFERED": "1"}
            proc = subprocess.Popen(
                [str(c.exe())],
                cwd=folder,
                env=c.native_environment(),
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=log,
            )
            out["pid"] = proc.pid
            try:
                subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "romax_mcp.native_ui",
                        str(proc.pid),
                        str(folder),
                        "configure"
                        if configure_model
                        else "inspect"
                        if inspect_model
                        else "build",
                    ],
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=log,
                    timeout=1200 if spec.get("twin") else 480,
                    check=True,
                )
                if (
                    proc.wait(timeout=25) != 0
                    or not target.is_file()
                    or not target.stat().st_size
                ):
                    raise RuntimeError("RNX save or clean desktop exit failed")
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait(timeout=10)
        out["ui"] = json.loads((folder / "ui.json").read_text("utf8"))
        if (configure_model or spec.get("twin")) and spec.get("setup", {}).get("load"):
            out["duty"] = json.loads((folder / "duty.json").read_text("utf8"))
        if housing_job:
            result = housing.numerical(folder, "field")
            out.update(
                ok=True,
                model=c.relative(target),
                displacement=result,
                recovered_centroid=housing.read(folder / "recovered.json"),
                recovered_csv=c.relative(folder / "centroid.csv"),
                csv=c.relative(folder / "displacement.csv"),
            )
        else:
            out.update(verify(spec, c.relative(target), parts))
        out["scope"] = spec["scope"]
    except (
        RuntimeError,
        OSError,
        ValueError,
        KeyError,
        subprocess.SubprocessError,
    ) as e:
        out.update(ok=False, error=str(e))
        if (folder / "failure.json").is_file():
            out["failure"] = json.loads((folder / "failure.json").read_text("utf8"))
        if target.is_file() and target.stat().st_size:
            out["unverified_model"] = c.relative(target)
        if (folder / "ui.json").is_file():
            out["ui_record"] = c.relative(folder / "ui.json")
    c.save(folder / "summary.json", out)
    return out
