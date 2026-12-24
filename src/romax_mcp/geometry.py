import collections
import hashlib
import json
import sys
from pathlib import Path

from OCP.Bnd import Bnd_Box
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBndLib import BRepBndLib
from OCP.collections import Sequence_TDF_Label as TDF_LabelSequence
from OCP.GeomAbs import GeomAbs_Cylinder
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPCAFControl import STEPCAFControl_Reader
from OCP.TCollection import TCollection_ExtendedString
from OCP.TDataStd import TDataStd_Name
from OCP.TDF import TDF_Label
from OCP.TDocStd import TDocStd_Document
from OCP.TopAbs import TopAbs_FACE, TopAbs_REVERSED, TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS
from OCP.XCAFDoc import XCAFDoc_DocumentTool
from OCP.XCAFDoc import XCAFDoc_ShapeTool as ST


def name(label):
    a = TDataStd_Name()
    return a.Get().ToExtString() if label.FindAttribute(a.GetID_s(), a) else None


def explore(sh, k):
    x = TopExp_Explorer(sh, k)
    while x.More():
        yield x.Current()
        x.Next()


def bbox(s):
    b = Bnd_Box()
    BRepBndLib.AddOptimal_s(s, b, False, False)
    return [round(v, 6) for v in (*b.CornerMin().Coord(), *b.CornerMax().Coord())]


def solid(s):
    c = collections.Counter()
    for f in explore(s, TopAbs_FACE):
        a = BRepAdaptor_Surface(TopoDS.Face(f))
        if a.GetType() != GeomAbs_Cylinder:
            continue
        cy = a.Cylinder()
        p = cy.Location()
        if abs(cy.Axis().Direction().Y()) < 0.9999999:
            continue
        box = bbox(f)
        k = (
            round(p.X(), 5),
            round(p.Z(), 5),
            round(cy.Radius() * 2, 5),
            box[1],
            box[4],
            "inner" if f.Orientation() == TopAbs_REVERSED else "outer",
        )
        c[k] += 1
    return {
        "bounds": bbox(s),
        "parallel_cylinders_x_z_d_ymin_ymax_side_count": [
            [*k, n] for k, n in c.most_common()
        ],
    }


def main():
    file = Path(sys.argv[1])
    doc = TDocStd_Document(TCollection_ExtendedString("XCAF"))
    r = STEPCAFControl_Reader()
    r.SetNameMode(True)
    if r.ReadFile(str(file)) != IFSelect_RetDone or not r.Transfer(doc):
        raise ValueError("STEP read failed")
    tool = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
    roots = TDF_LabelSequence()
    tool.GetFreeShapes(roots)
    if roots.Length() != 1:
        raise ValueError("Expected a single STEP root")
    root = roots.Value(1)
    comps = TDF_LabelSequence()
    ST.GetComponents_s(root, comps)
    obj = {
        "root": name(root),
        "sha256": hashlib.file_digest(file.open("rb"), "sha256").hexdigest(),
        "units": "mm",
        "axis": "Y",
        "components": [],
    }
    if not comps.Length():
        raise ValueError("No assembly children")
    for j in range(1, comps.Length() + 1):
        label = comps.Value(j)
        ref = TDF_Label()
        ok = ST.GetReferredShape_s(label, ref)
        if not ok or ST.IsAssembly_s(ref):
            raise ValueError("Flat assemblies only")
        sh = ST.GetShape_s(label)
        tr = sh.Location().Transformation()
        row = {
            "product": name(ref),
            "instance": name(label),
            "matrix": [[tr.Value(i, k) for k in range(1, 5)] for i in range(1, 4)],
            "solids": [solid(s) for s in explore(sh, TopAbs_SOLID)],
        }
        obj["components"].append(row)
    Path(sys.argv[2]).write_text(
        json.dumps(obj, indent=1, ensure_ascii=False), encoding="utf8"
    )


if __name__ == "__main__":
    main()
