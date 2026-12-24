"""Detailed involute models and strict parsing of Chinese DT 2022.1 worksheet tables."""

import csv
from math import cos, isfinite, radians
from typing import Literal

from lxml import html
from pydantic import Field

from . import analysis, native
from . import core as c
from .rexs import Spec


class Flank(Spec):
    side: Literal["left", "right"]
    lead_crown_um: float = Field(ge=0)
    lead_slope_um: float
    profile_crown_um: float = Field(ge=0)
    profile_slope_um: float


class Tooth(Spec):
    addendum_mm: float = Field(
        gt=0,
        description="Actual radial height above reference circle, including any shift",
    )
    flanks: list[Flank] = Field(
        default_factory=list,
        max_length=2,
        description="Explicit default-tooth flank targets in micrometres. Unlisted sides retain conversion defaults.",
    )


class Stage(Spec):
    profile: Literal["involute"] = "involute"
    pinion_shift: float = Field(
        description="Dimensionless x1. DT computes x2 at unchanged standard centre distance."
    )
    pinion: Tooth
    wheel: Tooth


class Design(Spec):
    stages: tuple[Stage, Stage]
    mounting: Literal["simple_fixed"] = Field(
        description="Separate gears with simple web and fixed shaft connections, not integral shafts"
    )
    case_name: str | None = Field(
        default=None,
        pattern=r"^[a-zA-Z][a-zA-Z0-9_-]{0,30}$",
        description="Existing single load case. Omit only for an unloaded model.",
    )
    port_offsets_mm: tuple[float, float] | None = None


def prepare(train, design, rate):
    plan = native.plan(train, opposed=True)
    if not design.case_name and (rate or design.port_offsets_mm):
        raise ValueError("Rating and ports require case_name")
    if design.case_name:
        lengths = [sum(x[0] for x in train.shafts[i].sections) for i in (0, 2)]
        for n, port, offset, length in zip(
            (1, 3), ("Driver", "Driven"), design.port_offsets_mm or lengths, lengths
        ):
            if not 0 <= offset <= length:
                raise ValueError("Port outside shaft")
            plan["expected_offsets_mm"].append([f"Shaft{n} 装配", port, offset])
    data = design.model_dump()
    for p, stage in zip(train.pairs, data["stages"]):
        for z, gear in zip(p.teeth, (stage["pinion"], stage["wheel"])):
            if len({f["side"] for f in gear["flanks"]}) != len(gear["flanks"]):
                raise ValueError("Duplicate flank")
            d = z * p.mn / cos(radians(p.beta_deg))
            gear["tip_mm"] = round(d + 2 * gear["addendum_mm"], 6)
    plan.update(
        detail=data,
        rate=rate,
        scope="Detailed native copy. Check geometry, material, mounting, loads, rating assumptions and warnings independently. No design approval.",
    )
    return plan


def table(data):
    root = html.fromstring(
        data, parser=html.HTMLParser(no_network=True, encoding="utf-8")
    )
    return [
        [" ".join(cell.text_content().split()) for cell in row.xpath("./td|./th")]
        for row in root.xpath("//tr")
    ]


def numeric_pair(rows, key):
    hits = [r for r in rows if r and r[0].replace(" ", "") == key]
    if len(hits) != 1:
        raise ValueError(f"Missing or ambiguous geometry: {key}")
    vals = [float(x.split()[0]) for x in hits[0][1:] if x and not x.startswith("(")]
    if len(vals) != 2 or not all(map(isfinite, vals)):
        raise ValueError(f"Invalid pair: {hits}")
    return vals


def geometry(rows, stage, p, i):
    actual = {}
    if not any(r[-2:] == [f"齿轮 {i}_1", f"齿轮 {i}_2"] for r in rows):
        raise ValueError("Wrong gear worksheet")
    x = stage["pinion_shift"]
    for name, key, target, tol in [
        ("teeth", "齿数:", p["teeth"], 0),
        ("width_mm", "齿宽:(mm)", p["widths"], 0.00051),
        ("profile_shift", "变位系数:", [x, -x], 0.000051),
        (
            "tip_mm",
            "齿顶圆直径:(mm)",
            [stage[k]["tip_mm"] for k in ("pinion", "wheel")],
            0.00055,
        ),
        (
            "addendum_mm",
            "齿顶高:(mm)",
            [stage[k]["addendum_mm"] for k in ("pinion", "wheel")],
            0.00055,
        ),
    ]:
        v = numeric_pair(rows, key)
        if any(abs(a - b) > tol for a, b in zip(v, target)):
            raise ValueError(f"{name}: {v} vs {target}")
        actual[name] = v
    actual["root_mm"] = numeric_pair(rows, "齿根圆直径:(mm)")
    actual["tip_clearance_mm"] = numeric_pair(rows, "顶隙:(mm)")
    if min(actual["tip_clearance_mm"]) <= 0:
        raise ValueError("Non-positive tip clearance")
    for field, key, tol in [
        ("mn", "法向模数:(mm)", 0.00055),
        ("alpha_n_deg", "法向压力角:(deg)", 0.00055),
        ("beta_deg", "螺旋角:(deg)", 0.00055),
    ]:
        (r,) = [r for r in rows if r and r[0].replace(" ", "") == key]
        value = float(r[1].split()[0])
        if not abs(value - abs(p[field])) <= tol:
            raise ValueError(f"Wrong {field}: {value}")
        actual[field] = value
    if p["beta_deg"]:
        hand = "左" if p["beta_deg"] < 0 else "右"
        if not any(r and r[0] == f"齿轮 {i}_1 旋向:" and r[-1] == hand for r in rows):
            raise ValueError("Wrong helix hand")
        actual["beta_deg"] *= -1 if hand == "左" else 1
    actual["sap_margin_mm"] = numeric_pair(
        rows, "成形直径至有效工作齿廓起始点(SAP)的间距:(mm)"
    )
    if min(actual["sap_margin_mm"]) < 0:
        raise ValueError(
            f"Stage{i} negative SAP margin (mm): {actual['sap_margin_mm']}. Review mating addendum and cutter."
        )
    return actual


def parse_rating(rows, cycle, case, i):
    expected = f"ISO6336:2019 啮合结果总结: {case} (Stage{i})"
    lines = [" ".join(" ".join(r).split()) for r in rows]
    if lines[:3] != [
        expected,
        "啮合 齿轮 接触 弯曲",
        "安全系数 实际应力 (MPa) 安全系数 实际应力 (MPa)",
    ]:
        raise ValueError(f"Unexpected case, standard or stress columns: {lines[:3]}")
    mesh = f"齿轮 {i}_1 -> 齿轮 {i}_2"
    results = []
    for j, r in enumerate(rows[3:5], 1):
        if len(r) != 6 or r[:2] != [mesh, f"齿轮 {i}_{j}"]:
            raise ValueError(f"Unexpected gear identity: {r}")
        sh, h, sf, f = map(float, r[2:])
        if not all(isfinite(v) and v > 0 for v in (sh, h, sf, f)):
            raise ValueError("Invalid rating result")
        results.append(
            {
                "duty": cycle,
                "case": case,
                "mesh": mesh,
                "gear": r[1],
                "contact_mpa": h,
                "bending_mpa": f,
                "contact_safety": sh,
                "bending_safety": sf,
            }
        )
    if len(results) != 2 or not lines[5].startswith("重合度总结"):
        raise ValueError("Expected exactly two rating rows")
    # Cross-check the summary against the two detailed stress tables.
    for symbol, key, tol in [
        ("σF MPa", "bending_mpa", 0.00001),
        ("σH MPa", "contact_mpa", 0.00001),
        ("安全系数 SF", "bending_safety", 0.00051),
        ("安全系数 SH", "contact_safety", 0.00051),
    ]:
        (hit,) = [s for s in lines if symbol + " " in s]
        if any(
            not abs(float(v) - row[key]) <= tol
            for v, row in zip(hit.split()[-2:], results)
        ):
            raise ValueError("Inconsistent rating tables: " + hit)
    start = lines.index("警告：" + mesh)
    end = next(
        n for n, s in enumerate(lines) if s.startswith("ISO6336:2019 校核弯曲应力")
    )
    return results, lines[start + 1 : end]


def export(folder, stages):
    rows = [r for s in stages for r in s["rows"]]
    if len(rows) != 4 or len({(r["case"], r["duty"]) for r in rows}) != 1:
        raise ValueError("Expected two stages for one case")
    path = folder / "ratings.csv"
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(
            [
                "Dutycycle_name",
                "Loadcase_name",
                "Gear_name",
                "GearMesh_name",
                *analysis.RATING_FIELDS,
            ]
        )
        for row in rows:
            writer.writerow(
                [
                    row[k]
                    for k in (
                        "duty",
                        "case",
                        "gear",
                        "mesh",
                        "bending_mpa",
                        "contact_mpa",
                        "bending_safety",
                        "contact_safety",
                    )
                ]
            )
    return {
        "standard": "ISO 6336:2019",
        "csv": c.relative(path),
        "rows": rows,
        "minimum_bending_safety": min(r["bending_safety"] for r in rows),
        "minimum_contact_safety": min(r["contact_safety"] for r in rows),
    }
