"""Explicit, copy-only native model changes. No import or database writes."""

from typing import Literal

from pydantic import Field

from . import catalog, native, selection
from .duty import Load
from .rexs import Spec


class Replacement(Spec):
    shaft: int = Field(ge=1, le=3)
    end: Literal["fixed", "floating"]
    manufacturer: str = Field(min_length=1, max_length=30)
    designation: str = Field(min_length=1, max_length=32)
    kind: Literal["radial_ball", "cylindrical"]


class BearingID(Spec):
    manufacturer: str = Field(min_length=1, max_length=30)
    designation: str = Field(min_length=1, max_length=32)


class OpposedPair(Spec):
    shaft: int = Field(ge=1, le=3)
    kind: Literal["angular_contact", "tapered"]
    arrangement: Literal["DB", "DF"] = Field(
        description="DB back-to-back (O), DF face-to-face (X)"
    )
    low: BearingID = Field(description="Bearing at lower shaft coordinate")
    high: BearingID = Field(description="Bearing at higher shaft coordinate")
    allow_envelope_change: bool = Field(
        default=False,
        description="Explicitly allow different OD/width on housing-free trial copies. Bore and support centres stay fixed.",
    )


def apply_pairs(train, pairs, changes):
    directions = {}
    for pair in pairs:
        k = pair.shaft - 1
        seats = train.shafts[k].supports
        ordered = sorted(range(2), key=lambda j: seats[j].x)
        for low, j, part in zip((True, False), ordered, (pair.low, pair.high)):
            key = str(2 * k + j + 1)
            if key in changes:
                raise ValueError("Duplicate or conflicting bearing assignment")
            b = seats[j]
            rows = [
                r
                for r in catalog.bearings(part.designation, part.manufacturer)[
                    "matches"
                ]
                if r["bearing_class"] == selection.CLASSES[pair.kind]
                and r["manufacturer"] == part.manufacturer
                and r["designation"] == part.designation
            ]
            if len(rows) != 1 or abs(rows[0]["bore_mm"] - b.bore_mm) > 1e-6:
                raise ValueError("Expected one catalogue match with unchanged bore")
            dims = rows[0]
            if not pair.allow_envelope_change and (
                abs(dims["od_mm"] - b.od_mm) > 1e-6
                or abs(dims["width_mm"] - b.width) > 1e-6
            ):
                raise ValueError("Bearing envelope change requires explicit opt-in")
            seat = selection.Seat(
                bore_mm=b.bore_mm,
                od_mm=dims["od_mm"],
                width_mm=dims["width_mm"],
                kind=pair.kind,
                manufacturers=[part.manufacturer],
                designation=part.designation,
            )
            matches, _ = selection.candidates(seat)
            if len(matches) != 1 or matches[0]["row_count"] != 1:
                raise ValueError("Opposed pairs require two single-row bearings")
            b.manufacturer, b.designation = part.manufacturer, part.designation
            b.width, b.od_mm = seat.width_mm, seat.od_mm
            # DT arrows describe supported shaft load, opposite to the pressure centre offset.
            b.axial = "positive" if low == (pair.arrangement == "DB") else "negative"
            directions[key] = b.axial
            changes[key] = pair.kind
    return directions


class Setup(Spec):
    bearing_pairs: list[OpposedPair] = Field(default_factory=list, max_length=3)
    gear_material: str | None = Field(
        default=None,
        min_length=1,
        max_length=120,
        description="Exact Standard catalogue name for both gear pairs",
    )
    shaft_material: str | None = Field(
        default=None,
        min_length=1,
        max_length=120,
        description="Exact Standard name for every shaft section. Does not change surface treatment.",
    )
    replacements: list[Replacement] = Field(default_factory=list, max_length=6)
    load: Load | None = None
    port_offsets_mm: tuple[float, float] | None = Field(
        default=None,
        description="From Shaft1 and Shaft3 origins respectively. Defaults to each shaft's far end for a load.",
    )
    allow_legacy_flange: bool = False
    omit_tapered_reference_life: bool = Field(
        default=False,
        description="Skip isoTS16281ReferenceLifeSec for tapered rollers only if confirmed unavailable. Recorded in omitted_results.",
    )


def prepare(train, config):
    source = native.plan(train)
    if not any(
        [
            config.gear_material,
            config.shaft_material,
            config.replacements,
            config.bearing_pairs,
            config.load,
        ]
    ):
        raise ValueError("Specify a material, replacement or operating case")
    if config.port_offsets_mm and not config.load:
        raise ValueError("Ports require a load")
    data = config.model_dump()
    for kind in ("gear", "shaft"):
        target = data[kind + "_material"]
        if target:
            matches = selection.material(
                kind,
                selection.MaterialFilter(name_contains=target),
                exact_standard=True,
            )["selected"]
            if (
                not matches
                or matches["catalog"] != "Standard"
                or matches["name"] != target
            ):
                raise ValueError(
                    f"Expected unique exact Standard {kind} material: {target}"
                )
    changed = train.model_copy(deep=True)
    changes = {}
    for r in config.replacements:
        j = 0 if r.end == "fixed" else 1
        position = 2 * (r.shaft - 1) + j + 1
        if str(position) in changes:
            raise ValueError("Duplicate replacement")
        if r.kind == "cylindrical" and (not j or not native.is_nu(r.designation)):
            raise ValueError(
                "Only a single-row NU cylindrical roller at a floating end is supported"
            )
        b = changed.shafts[r.shaft - 1].supports[j]
        seat = selection.Seat(
            bore_mm=b.bore_mm,
            od_mm=b.od_mm,
            width_mm=b.width,
            designation=r.designation,
            manufacturers=[r.manufacturer],
            kind=r.kind,
        )
        rows, _ = selection.candidates(seat)
        if len(rows) != 1 or rows[0]["row_count"] != 1:
            raise ValueError(
                f"No unique single-row catalogue match for {r.designation} on shaft {r.shaft}"
            )
        b.manufacturer = rows[0]["manufacturer"]
        b.designation = rows[0]["designation"]
        changes[str(position)] = r.kind
    directions = apply_pairs(changed, config.bearing_pairs, changes)
    spec = native.plan(changed, opposed=True)
    data["directions"] = directions
    if directions:
        spec["notes"].append(
            "Opposed single rows, both rings located, no imposed preload. Verify ring widths, pressure centres, fits, housing and endplay."
        )
    data.update(changes=changes, original=source["bearings"])
    if config.load:
        lengths = [sum(x[0] for x in train.shafts[i].sections) for i in (0, 2)]
        offsets = config.port_offsets_mm or lengths
        for length, offset in zip(lengths, offsets):
            if not 0 <= offset <= length:
                raise ValueError("Power port outside shaft")
        data["port_offsets_mm"] = offsets
        spec["expected_offsets_mm"].extend(
            [
                ["Shaft1 装配", "Driver", offsets[0]],
                ["Shaft3 装配", "Driven", offsets[1]],
            ]
        )
    spec["setup"] = data
    spec["scope"] = (
        "Native configuration. No strength, life, interference or material suitability approval."
    )
    return changed, spec
