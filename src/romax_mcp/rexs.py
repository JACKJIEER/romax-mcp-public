"""REXS 1.4 concept models: parallel external gears on consecutive shafts."""

from collections import Counter
from datetime import datetime
from math import cos, dist, radians
from typing import Annotated, Literal

from lxml import etree as E
from pydantic import BaseModel, ConfigDict, Field, PositiveFloat

from .core import install, job, relative, save, write_xml


class Spec(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Support(Spec):
    x: float
    width: PositiveFloat
    radial_n_m: PositiveFloat
    axial_n_m: float = Field(ge=0)


class RollingSupport(Spec):
    x: float
    width: PositiveFloat
    manufacturer: str = Field(min_length=1, max_length=80)
    designation: str = Field(min_length=1, max_length=80)
    bore_mm: PositiveFloat
    od_mm: PositiveFloat
    axial: Literal["both_directions", "no_direction", "positive", "negative"]


class PowerPorts(Spec):
    input_x: float
    output_x: float


class Shaft(Spec):
    origin: tuple[float, float, float]
    sections: list[tuple[PositiveFloat, PositiveFloat]] = Field(
        min_length=1,
        max_length=250,
        description="Contiguous [length, outer diameter] in mm from shaft origin along +X",
    )
    supports: list[Support | RollingSupport] = Field(
        min_length=2,
        max_length=30,
        description="Supports with global centre X, width in mm and either stiffness in N/m or rolling-bearing dimensions and catalogue ID",
    )


class Pair(Spec):
    x: float = Field(description="Global axial midpoint of both gears in mm")
    teeth: tuple[Annotated[int, Field(ge=3)], Annotated[int, Field(ge=3)]]
    widths: tuple[PositiveFloat, PositiveFloat]
    mn: PositiveFloat
    alpha_n_deg: float = Field(gt=0, lt=60)
    beta_deg: float = Field(
        gt=-70, lt=70, description="Signed helix angle of first gear, opposite on mate"
    )


class Train(Spec):
    ports: PowerPorts | None = None
    name: str = Field(pattern=r"^[a-zA-Z][a-zA-Z0-9_-]{0,60}$")
    shafts: list[Shaft] = Field(min_length=2, max_length=12)
    pairs: list[Pair] = Field(min_length=1, max_length=11)


def make(t):
    if len(t.shafts) != len(t.pairs) + 1:
        raise ValueError("One pair required between each consecutive shaft")
    root = E.Element(
        "model",
        version="1.4",
        applicationId="romax-mcp",
        applicationVersion="0.5",
        date=datetime.now().astimezone().isoformat(timespec="seconds"),
    )
    rels = E.SubElement(root, "relations")
    cs = E.SubElement(root, "components")

    def rel(kind, **refs):
        r = E.SubElement(rels, "relation", id=str(len(rels) + 1), type=kind)
        for role, c in refs.items():
            E.SubElement(r, "ref", role=role, id=c.get("id"), hint=c.get("type"))

    def comp(kind, name, parent=None):
        c = E.SubElement(cs, "component", id=str(len(cs) + 1), type=kind, name=name)
        if parent is not None:
            rel("assembly", assembly=parent, part=c)
        return c

    def attr(c, k, v, unit="mm"):
        a = E.SubElement(c, "attribute", id=k, unit=unit)
        if isinstance(v, tuple):
            ar = E.SubElement(a, "array")
            for val in v:
                E.SubElement(ar, "c").text = str(val)
        else:
            a.text = str(v)

    def pos(c, xyz):
        attr(c, "support_vector", xyz)
        attr(c, "u_axis_vector", (1, 0, 0))
        attr(c, "w_axis_vector", (0, 0, 1))
        attr(c, "reference_component_for_position", 1, "")

    unit = comp("gear_unit", t.name)
    pos(unit, (0, 0, 0))
    ground = comp("gear_casing", "Ground", unit)
    shafts = []
    report = []

    def place(i, x, width):
        shaft = t.shafts[i]
        dx = x - shaft.origin[0]
        if (
            dx < width / 2 - 1e-6
            or dx + width / 2 > sum(s[0] for s in shaft.sections) + 1e-6
        ):
            raise ValueError(f"Shaft {i + 1}: component extends past shaft ends")
        return dx

    for i, s in enumerate(t.shafts):
        tag = f"Shaft{i + 1}"
        sh = comp("shaft", tag, unit)
        pos(sh, s.origin)
        shafts.append(sh)
        u = 0.0
        for j, (length, d) in enumerate(s.sections):
            sec = comp("shaft_section", f"{tag}_sec{j + 1}", sh)
            attr(sec, "u_coordinate_on_shaft", u)
            attr(sec, "length", length)
            for k in ["begin", "end"]:
                attr(sec, "outer_diameter_" + k, d)
                attr(sec, "inner_diameter_" + k, 0)
            u += length
        if len({b.x for b in s.supports}) < 2:
            raise ValueError("Need distinct support centres")
        for j, b in enumerate(s.supports):
            rolling = isinstance(b, RollingSupport)
            c = comp(
                "rolling_bearing_with_catalog_geometry"
                if rolling
                else "concept_bearing",
                f"{tag}_B{j + 1}",
            )
            rel("side", assembly=c, inner_part=sh, outer_part=ground)
            attr(c, "u_coordinate_on_shaft_inner_side", place(i, b.x, b.width))
            attr(c, "u_coordinate_on_shaft_outer_side", b.x)
            if rolling:
                if b.od_mm <= b.bore_mm:
                    raise ValueError("Bearing OD must exceed bore")
                attr(c, "manufacturer", b.manufacturer, "")
                attr(c, "catalogue_designation", b.designation, "")
                attr(c, "axial_force_absorption", b.axial, "")
                attr(c, "radial_force_absorption", "true", "")
                attr(c, "bearing_type", "radial_grooved_ball_bearing", "")
            else:
                attr(c, "width", b.width)
                attr(c, "radial_stiffness", b.radial_n_m, "N / m")
                attr(c, "axial_stiffness", b.axial_n_m, "N / m")
            pos(c, (b.x, *s.origin[1:]))
    for i, p in enumerate(t.pairs):
        actual = dist(t.shafts[i].origin[1:], t.shafts[i + 1].origin[1:])
        ref = sum(p.teeth) * p.mn / (2 * cos(radians(p.beta_deg)))
        if actual <= 0:
            raise ValueError("Coincident shaft axes")
        report.append(
            {"centre_mm": actual, "reference_mm": ref, "delta_mm": actual - ref}
        )
        stage = comp("cylindrical_stage", f"Stage{i + 1}", unit)
        gears = []
        for k, z in enumerate(p.teeth):
            idx = i + k
            name = f"G{i + 1}_{k + 1}_Z{z}"
            g = comp("cylindrical_gear", name, shafts[idx])
            gears.append(g)
            attr(g, "u_coordinate_on_shaft", place(idx, p.x, p.widths[k]))
            attr(g, "face_width", p.widths[k])
            attr(g, "normal_module", p.mn)
            attr(g, "number_of_teeth", z, "")
            attr(g, "helix_angle_reference_diameter", p.beta_deg * (-1) ** k, "deg")
            pos(g, (p.x, *t.shafts[idx].origin[1:]))
            flanks = []
            for side in ("L", "R"):
                f = comp("cylindrical_gear_flank", name + "_" + side)
                flanks.append(f)
                attr(f, "normal_pressure_angle", p.alpha_n_deg, "deg")
            rel("flank", gear=g, left=flanks[0], right=flanks[1])
        rel("stage", stage=stage, gear_1=gears[0], gear_2=gears[1])
    if t.ports:
        for i, name, x in [
            (0, "Driver", t.ports.input_x),
            (len(shafts) - 1, "Driven", t.ports.output_x),
        ]:
            c = comp("external_load", name, shafts[i])
            attr(c, "u_coordinate_on_shaft", place(i, x, 0))
            attr(c, "transmits_torque", "true", "")
    return root, report


def describe(root):
    if root.tag != "model" or root.getroottree().docinfo.doctype:
        raise ValueError("Expected REXS XML without DTD")
    schema = install() / "3rdPartySchemaFiles" / "rexs-schema.xsd"
    if schema.is_file():
        E.XMLSchema(E.parse(str(schema))).assertValid(root)
    cs = root.findall("components/component")
    ids = {c.get("id") for c in cs}
    if (
        len(ids) != len(cs)
        or not ids
        or any(r.get("id") not in ids for r in root.findall("relations/relation/ref"))
    ):
        raise ValueError("Missing, duplicate or dangling component ID")
    rows = []
    warnings = []
    for c in cs:
        kind = c.get("type")
        if kind not in (
            "shaft",
            "cylindrical_gear",
            "concept_bearing",
            "rolling_bearing_with_catalog_geometry",
            "external_load",
            "shaft_section",
        ):
            continue
        attrs = {
            a.get("id"): " ".join(v.strip() for v in a.itertext() if v.strip())
            for a in c.findall("attribute")
        }
        if kind == "concept_bearing" and all(
            float(attrs.get(k, "0")) == 0
            for k in ["axial_stiffness", "radial_stiffness", "bending_stiffness"]
        ):
            warnings.append(f"{c.get('name')}: zero stiffness, Romax may omit support")
        rows.append({"type": kind, "name": c.get("name"), "attributes": attrs})
    return {
        "version": root.get("version"),
        "xsd_checked": schema.is_file(),
        "counts": dict(Counter(c.get("type") for c in cs)),
        "warnings": warnings,
        "components": rows[:100],
        "truncated": len(rows) > 100,
    }


def generate(t):
    root, distances = make(t)
    info = describe(root)
    folder = job("design")
    path = folder / "design.rexs"
    write_xml(path, root)
    save(folder / "design.json", t.model_dump())
    return {
        "file": relative(path),
        "centres": distances,
        "counts": info["counts"],
        "xsd_checked": info["xsd_checked"],
        "scope": "Concept geometry only. No duty cycle, production rating or collision check.",
    }
