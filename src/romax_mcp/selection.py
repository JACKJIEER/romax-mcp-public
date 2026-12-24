"""Constraint-based component selection. All catalogue access is read-only."""

import sqlite3
from collections import Counter
from math import cos, dist, isfinite, radians
from typing import Literal

from pydantic import Field, PositiveFloat

from . import catalog, core, native
from .rexs import RollingSupport, Spec, Train

BALL = "SSDRadialBallBearingType"
BearingKind = Literal[
    "radial_ball",
    "angular_contact",
    "cylindrical",
    "tapered",
    "spherical",
    "needle",
    "all",
]
CLASSES = {
    "radial_ball": BALL,
    "angular_contact": "SSDAngularContactBallBearingType",
    "cylindrical": "SSDCylindricalRollerBearingType",
    "tapered": "SSDTaperRollerBearingType",
    "spherical": "SSDSphericalRollerBearingType",
    "needle": "SSDNeedleRollerBearingType",
}


class Seat(Spec):
    bore_mm: PositiveFloat
    od_mm: PositiveFloat
    width_mm: PositiveFloat
    kind: BearingKind = "all"
    manufacturers: list[str] = Field(default_factory=list, max_length=25)
    min_dynamic_n: float = Field(default=0, ge=0)
    designation: str | None = None


def candidates(seat):
    if seat.bore_mm >= seat.od_mm:
        raise ValueError("Bearing OD must exceed bore")
    failures = []
    records = {}
    folder = core.install() / "catalogs"
    if not folder.is_dir():
        raise FileNotFoundError("Missing Romax catalogues")
    manufacturers = [m.strip().casefold() for m in seat.manufacturers]
    for db in sorted(folder.glob("*.db")):
        if db.stem in (
            "EngineDefinitions",
            "RomaxGearMaterials",
            "RomaxShaftMaterials",
            "StiffnessConnections",
        ):
            continue
        try:
            rows = catalog.query(
                db,
                """select catalog manufacturer,designation,realClass bearing_class,
            round(bore*1000,6) bore_mm,round(od*1000,6) od_mm,round(width*1000,6) width_mm,
            dynamicCapacity dynamic_n,rows row_count from Bearings
            where abs(bore*1000-?)<0.00001 and abs(od*1000-?)<0.00001 and abs(width*1000-?)<0.00001""",
                (seat.bore_mm, seat.od_mm, seat.width_mm),
            )
        except sqlite3.Error:
            failures.append(db.name)
            continue
        for row in rows:
            man = row["manufacturer"]
            if not man or not row["designation"]:
                continue
            if manufacturers and man.casefold() not in manufacturers:
                continue
            if seat.kind != "all" and CLASSES[seat.kind] != row["bearing_class"]:
                continue
            if (
                seat.designation
                and seat.designation.casefold() != row["designation"].casefold()
            ):
                continue
            cap = row["dynamic_n"]
            if not isinstance(cap, (float, int)) or not isfinite(cap) or cap <= 0:
                row["dynamic_n"] = None
            if (row["dynamic_n"] or 0) < seat.min_dynamic_n:
                continue
            row["native_candidate"] = (
                row["bearing_class"] == BALL and row["row_count"] == 1
            )
            row["configure_role"] = (
                "either"
                if row["native_candidate"]
                else (
                    "floating"
                    if row["row_count"] == 1
                    and row["bearing_class"] == CLASSES["cylindrical"]
                    and native.is_nu(row["designation"])
                    else None
                )
            )
            if row["row_count"] == 1 and row["bearing_class"] in (
                CLASSES["angular_contact"],
                CLASSES["tapered"],
            ):
                row["configure_role"] = "opposed_pair_DB_or_DF"
            records[tuple(row.values())] = row

    def rank(r):
        return (
            manufacturers.index(r["manufacturer"].casefold()) if manufacturers else 0,
            -(r["dynamic_n"] or 0),
            r["manufacturer"],
            r["designation"],
        )

    return sorted(records.values(), key=rank), failures


def options(seat, limit):
    rows, failed = candidates(seat)
    return {
        "count": len(rows),
        "by_class": dict(Counter(r["bearing_class"] for r in rows)),
        "matches": rows[:limit],
        "unreadable": failed,
        "scope": "Exact envelope. Filter by class before comparing dynamic ratings. Check fits, speed, load, clearance and lubrication separately.",
    }


class MaterialFilter(Spec):
    name_contains: str = Field(min_length=1, max_length=120)
    material_type: str | None = None
    surface_treatment: str | None = None
    min_modulus_gpa: float = Field(default=0, ge=0)
    priority: Literal["unique", "low_density", "high_modulus"] = "unique"


def material(kind, rule, *, exact_standard=False):
    if not rule.name_contains.strip():
        raise ValueError("Specify a material family or grade")
    if kind == "shaft" and rule.surface_treatment:
        raise ValueError("No shaft treatment field in catalogue query")
    table = {"gear": "GearMaterial", "shaft": "ShaftMaterial"}[kind]
    extra = ",surfaceTreatment" if kind == "gear" else ""
    rows = catalog.query(
        core.install() / "catalogs" / ("Romax" + table + "s.db"),
        f"""select catalog,name,materialType,youngsMod,density{extra} from {table}
      where instr(lower(name),lower(?))>0 and youngsMod>=? and density>0
      order by catalog,name""",
        (rule.name_contains.strip(), rule.min_modulus_gpa * 1e9),
    )
    rows = [
        r
        for r in rows
        if (
            not exact_standard
            or (r["catalog"] == "Standard" and r["name"] == rule.name_contains)
        )
        and (not rule.material_type or rule.material_type == r["materialType"])
        and (
            not rule.surface_treatment
            or rule.surface_treatment == r.get("surfaceTreatment")
        )
    ]
    if rule.priority != "unique":
        key = (
            (lambda r: r["density"])
            if rule.priority == "low_density"
            else (lambda r: -r["youngsMod"])
        )
        rows.sort(key=key)
        best = [r for r in rows if key(r) == key(rows[0])]
    else:
        best = rows
    return {
        "count": len(rows),
        "selected": best[0] if len(best) == 1 else None,
        "candidates": rows[:8],
        "tied": len(best),
        "assigned": False,
    }


class Strategy(Spec):
    gear_goal: Literal["preserve", "avoid_gear_thrust", "helical"] = "preserve"
    helix_deg: float | None = Field(
        default=None,
        gt=0,
        lt=70,
        description="Magnitude for helical conversion. Existing hand retained. Specify signed stage angles for new hands.",
    )
    stage_angles: tuple[float, float] | None = None
    manufacturer_order: list[str] = Field(
        default_factory=list,
        max_length=20,
        description="Allowed brands, in order. Empty keeps each specified brand.",
    )
    bearing_goal: Literal["keep_designation", "highest_dynamic"] = "keep_designation"
    min_dynamic_n: float = Field(default=0, ge=0)
    mounting: Literal["preserve", "fixed_low", "fixed_high", "nearest_mesh"] = (
        "preserve"
    )
    gear_material: MaterialFilter | None = None
    shaft_material: MaterialFilter | None = None


def select(train, policy):
    t = train.model_copy(deep=True)
    if len(t.shafts) != 3 or len(t.pairs) != 2 or t.ports:
        raise ValueError("Use an unloaded three-shaft, two-stage recipe")
    if policy.stage_angles and (policy.helix_deg or policy.gear_goal != "preserve"):
        raise ValueError("Use explicit stage angles or a gear goal")
    if policy.helix_deg and policy.gear_goal != "helical":
        raise ValueError("helix_deg requires helical goal")
    issues = []
    stages = []
    mounts = []
    materials = {}
    notes = []
    failed = set()
    for i, p in enumerate(t.pairs):
        old = p.beta_deg
        beta = old
        if policy.stage_angles:
            beta = policy.stage_angles[i]
        elif policy.gear_goal == "avoid_gear_thrust":
            beta = 0
        elif policy.gear_goal == "helical":
            if not old:
                raise ValueError(
                    "Specify signed stage_angles to convert a spur stage to helical"
                )
            if policy.helix_deg:
                beta = policy.helix_deg * (-1 if old < 0 else 1)
        if abs(beta) >= 70:
            raise ValueError("Angle outside supported range")
        a = dist(t.shafts[i].origin[1:], t.shafts[i + 1].origin[1:])
        old_mn = p.mn
        if beta != old:
            p.beta_deg = beta
            p.mn = 2 * a * cos(radians(beta)) / sum(p.teeth)
            notes.append(
                f"Stage {i + 1}: normal module recomputed for fixed centres and teeth. Review cutter, profile, clearance and contact."
            )
        stages.append(
            {
                "stage": i + 1,
                "style": "spur" if not beta else "helical",
                "beta_deg": beta,
                "previous_beta_deg": old,
                "previous_mn": old_mn,
                "mn": p.mn,
                "centre_mm": a,
            }
        )
    for i, s in enumerate(t.shafts):
        if len(s.supports) != 2 or not all(
            isinstance(b, RollingSupport) for b in s.supports
        ):
            raise ValueError(
                "Use two rolling seats with explicit d, D and width per shaft"
            )
        low, high = sorted(s.supports, key=lambda b: b.x)
        if policy.mounting == "preserve":
            if {b.axial for b in s.supports} != {"both_directions", "no_direction"}:
                raise ValueError(
                    "Specify one fixed and one floating end or a mounting rule"
                )
            fixed = next(b for b in s.supports if b.axial == "both_directions")
        elif policy.mounting == "nearest_mesh":
            planes = [p.x for j, p in enumerate(t.pairs) if i in (j, j + 1)]
            fixed = min([low, high], key=lambda b: max(abs(x - b.x) for x in planes))
        else:
            fixed = low if policy.mounting == "fixed_low" else high
        s.supports = [fixed, high if fixed is low else low]
        for j, b in enumerate(s.supports):
            previous_axial = b.axial
            b.axial = "no_direction" if j else "both_directions"
            seat = Seat(
                bore_mm=b.bore_mm,
                od_mm=b.od_mm,
                width_mm=b.width,
                kind="radial_ball",
                manufacturers=policy.manufacturer_order or [b.manufacturer],
                designation=b.designation
                if policy.bearing_goal == "keep_designation"
                else None,
                min_dynamic_n=policy.min_dynamic_n,
            )
            rows, unread = candidates(seat)
            failed.update(unread)
            viable = [r for r in rows if r["native_candidate"] and r["dynamic_n"]]
            item = {
                "shaft": i + 1,
                "x_mm": b.x,
                "outer_axial": b.axial,
                "previous_axial": previous_axial,
                "mounting_rule": policy.mounting,
                "bearing_rule": policy.bearing_goal,
                "previous": [b.manufacturer, b.designation],
                "matches": len(viable),
            }
            if not viable:
                issues.append(
                    f"Shaft {i + 1} at {b.x} mm: no matching single-row radial ball bearing"
                )
            else:
                chosen = viable[0]
                if any(
                    (r["manufacturer"], r["designation"])
                    == (chosen["manufacturer"], chosen["designation"])
                    for r in viable[1:]
                ):
                    issues.append(f"Ambiguous bearing at shaft {i + 1}, {b.x} mm")
                if (chosen["manufacturer"], chosen["designation"]) != (
                    b.manufacturer,
                    b.designation,
                ):
                    notes.append(
                        f"Shaft {i + 1}, x={b.x} mm: changed bearing. Review suffix, clearance, seals and speed limits."
                    )
                b.manufacturer = chosen["manufacturer"]
                b.designation = chosen["designation"]
                item.update(selected=chosen, alternatives=viable[1:3])
            mounts.append(item)
    for kind, rule in (
        ("gear", policy.gear_material),
        ("shaft", policy.shaft_material),
    ):
        if rule:
            materials[kind] = material(kind, rule)
            if not materials[kind]["selected"]:
                issues.append(f"{kind} material: no unique best match")
    t = Train.model_validate(t.model_dump())
    planned = native.plan(t)
    notes.extend(planned["notes"])
    if failed:
        notes.append(
            "Some catalogues could not be read. Ranking covers readable entries only."
        )
    if any(r["outer_axial"] != r["previous_axial"] for r in mounts):
        notes.append(
            "Locating end changed. Check axial reactions, retention, thermal growth and shaft shoulders."
        )
    folder = core.job("selection")
    core.save(folder / "input.json", train.model_dump())
    core.save(folder / "policy.json", policy.model_dump())
    result = {
        "ok": not issues,
        "issues": issues,
        "notes": notes,
        "folder": core.relative(folder),
        "stages": stages,
        "ratio": planned["ratio"],
        "bearings": mounts,
        "materials": materials,
        "unreadable": sorted(failed),
        "selection_only": True,
        "scope": "Catalogue screening. No strength, speed or life verification. Materials retained in selection.json. Use romax_native_configure to assign them on a copy.",
    }
    if not issues:
        core.save(folder / "recipe.json", t.model_dump())
        result["recipe"] = core.relative(folder / "recipe.json")
    core.save(folder / "selection.json", result)
    return result
