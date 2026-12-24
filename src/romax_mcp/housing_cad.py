"""OCP worker. Preserve product locations, including nested face locations."""

import hashlib
import json
import sys
from pathlib import Path

from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepGProp import BRepGProp
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.GProp import GProp_GProps
from OCP.Quantity import Quantity_Color, Quantity_TOC_RGB
from OCP.STEPCAFControl import STEPCAFControl_Reader, STEPCAFControl_Writer
from OCP.STEPControl import STEPControl_AsIs
from OCP.StlAPI import StlAPI_Writer
from OCP.TCollection import TCollection_ExtendedString as S
from OCP.TopLoc import TopLoc_Location
from OCP.XCAFDoc import XCAFDoc_ColorGen, XCAFDoc_DocumentTool

from .geometry import (
    ST,
    BRepAdaptor_Surface,
    GeomAbs_Cylinder,
    IFSelect_RetDone,
    TDataStd_Name,
    TDF_Label,
    TDF_LabelSequence,
    TDocStd_Document,
    TopAbs_FACE,
    TopAbs_REVERSED,
    TopAbs_SOLID,
    TopoDS,
    bbox,
    explore,
    name,
)


def read(path):
    doc = TDocStd_Document(S("BinXCAF"))
    r = STEPCAFControl_Reader()
    r.SetNameMode(True)
    if r.ReadFile(str(path)) != IFSelect_RetDone or not r.Transfer(doc):
        raise ValueError("STEP transfer failed")
    tool = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
    roots = TDF_LabelSequence()
    tool.GetFreeShapes(roots)
    if roots.Length() != 1:
        raise ValueError("Expected one assembly")
    components = TDF_LabelSequence()
    ST.GetComponents_s(roots.Value(1), components)
    solids = {}
    for j in range(1, components.Length() + 1):
        inst = components.Value(j)
        ref = TDF_Label()
        if not ST.GetReferredShape_s(inst, ref) or ST.IsAssembly_s(ref):
            raise ValueError("Expected flat STEP assembly")
        key = name(ref)
        if not key or key in solids:
            raise ValueError("Require unique product names")
        (solid,) = explore(ST.GetShape_s(inst), TopAbs_SOLID)
        solids[key] = solid
    return solids


def signature(s):
    g = GProp_GProps()
    BRepGProp.VolumeProperties_s(s, g)
    if g.Mass() <= 0 or not BRepCheck_Analyzer(s).IsValid():
        raise ValueError("Invalid case solid")
    return {
        "volume_mm3": g.Mass(),
        "bounds": bbox(s),
        "faces": sum(1 for _ in explore(s, TopAbs_FACE)),
    }


def cylinders(s):
    for face in explore(s, TopAbs_FACE):
        if face.Orientation() != TopAbs_REVERSED:
            continue
        a = BRepAdaptor_Surface(TopoDS.Face(face))
        if (
            a.GetType() != GeomAbs_Cylinder
            or a.LastUParameter() - a.FirstUParameter() < 2
        ):
            continue
        q = a.Cylinder()
        axis = q.Axis().Direction().Coord()
        k = max(range(3), key=lambda i: abs(axis[i]))
        if abs(axis[k]) < 0.999999:
            continue
        box = bbox(face)
        pt = q.Location().Coord()
        if box[k + 3] - box[k] < 1:
            continue
        yield dict(
            axis="XYZ"[k],
            centre=[round(v, 6) for j, v in enumerate(pt) if j != k],
            span=[box[k], box[k + 3]],
            diameter=round(2 * q.Radius(), 6),
        )


def build(path, params):
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    parts = read(path)
    print("read", len(parts), flush=True)
    doc = TDocStd_Document(S("BinXCAF"))
    tool = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
    colors = XCAFDoc_DocumentTool.ColorTool_s(doc.Main())
    tool.SetAutoNaming_s(False)
    top = tool.NewShape()
    TDataStd_Name.Set_s(top, S("Reducer_Housing"))
    cases = {}
    for i, key in enumerate(params["parts"]):
        shape = parts[key]
        info = signature(shape)
        info["bores"] = list(cylinders(shape))
        label = tool.AddShape(shape, False)
        TDataStd_Name.Set_s(label, S(key))
        rgb = [(0.24, 0.45, 0.60), (0.62, 0.72, 0.78), (0.18, 0.47, 0.52)][i % 3]
        colors.SetColor(label, Quantity_Color(*rgb, Quantity_TOC_RGB), XCAFDoc_ColorGen)
        link = tool.AddComponent(top, label, TopLoc_Location())
        TDataStd_Name.Set_s(link, S(key))
        stem = f"body{i + 1}"
        info["stl"] = stem + ".stl"
        BRepMesh_IncrementalMesh(shape, 0.075, False, 0.23, False)
        writer = StlAPI_Writer()
        writer.ASCIIMode = False
        if not writer.Write(shape, info["stl"]):
            raise ValueError("STL export failed")
        cases[key] = info
        print(key, info["volume_mm3"], len(info["bores"]), flush=True)
    seats = {}
    for b in params["bearings"]:
        lo = bbox(parts[b])
        x, y, z = [(lo[j] + lo[j + 3]) / 2 for j in range(3)]
        d = lo[3] - lo[0]
        if abs(d - (lo[5] - lo[2])) > 0.01:
            raise ValueError("Expected Y-parallel bearing")
        candidates = []
        for key, info in cases.items():
            for q in info["bores"]:
                if q["axis"] != "Y" or abs(q["diameter"] - d) > 0.01:
                    continue
                if max(abs(p - r) for p, r in zip(q["centre"], (x, z))) > 0.01:
                    continue
                a = max(lo[1], q["span"][0])
                e = min(lo[4], q["span"][1])
                if e - a > 0.5 * (lo[4] - lo[1]):
                    candidates.append((key, a, e))
        if len(set(candidates)) != 1:
            raise ValueError(f"Ambiguous bearing seat: {b}: {candidates}")
        key, a, e = candidates[0]
        seats[b] = dict(body=key, centre_mm=[x, y, z], diameter_mm=d, span_mm=[a, e])
    tool.UpdateAssemblies()
    w = STEPCAFControl_Writer()
    w.SetNameMode(True)
    w.SetColorMode(True)
    if (
        not w.Transfer(doc, STEPControl_AsIs)
        or w.Write("housing.step") != IFSelect_RetDone
    ):
        raise ValueError("STEP export failed")
    del parts, w, doc, tool, colors
    check = read(Path("housing.step"))
    if set(check) != set(cases):
        raise ValueError("STEP name mismatch")
    for key, shape in check.items():
        row = signature(shape)
        orig = cases[key]
        if (
            row["faces"] != orig["faces"]
            or abs(row["volume_mm3"] / orig["volume_mm3"] - 1) > 1e-6
            or max(abs(a - b) for a, b in zip(orig["bounds"], row["bounds"])) > 0.001
        ):
            raise ValueError(f"STEP readback mismatch: {key}")
        orig["readback"] = row
        with Path(orig["stl"]).open("rb") as stream:
            orig["sha256"] = hashlib.file_digest(stream, "sha256").hexdigest()
    Path("housing.json").write_text(
        json.dumps(
            dict(source_sha256=digest, bodies=cases, seats=seats),
            ensure_ascii=False,
            indent=2,
        ),
        "utf8",
    )


if __name__ == "__main__":
    build(Path(sys.argv[1]), json.loads(Path("selection.json").read_text("utf8")))
