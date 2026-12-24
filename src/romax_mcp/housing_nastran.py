"""Nastran bulk data for DT, millimetre - tonne - second convention."""

import json
from pathlib import Path

import numpy as np


def real(v):
    for n in range(6, -1, -1):
        s = f"{v:.{n}f}"
        if "." not in s:
            s += "."
        if len(s) <= 8 and abs(float(s) - v) < 0.00051:
            return s
    raise ValueError("Coordinate not representable in short format")


def write(mesh, geometry, keys, density=2700.0, filename="Housing.dat", fixed=True):
    data = np.load(mesh / "mesh.npz")
    spec = json.loads((mesh / "analysis.json").read_text("utf8"))
    info = json.loads((mesh / "mesh.json").read_text("utf8"))
    seats = json.loads((geometry / "housing.json").read_text("utf8"))["seats"]
    xyz, conn = data["xyz"], data["conn"]
    if (
        xyz.ndim != 2
        or xyz.shape[1] != 3
        or conn.ndim != 2
        or conn.shape[1] != 8
        or not np.issubdtype(conn.dtype, np.integer)
        or not np.issubdtype(xyz.dtype, np.number)
        or not np.isfinite(xyz).all()
        or len(conn) > 700000
        or conn.min() < 0
        or conn.max() >= len(xyz)
    ):
        raise ValueError("Invalid solid mesh")
    nodes = list(info["seats"])
    panels = [data[f"seat{nodes.index(k)}"] + 1 for k in keys]
    allnodes = np.concatenate(panels + [data["fixed"] + 1])
    if len(np.unique(allnodes)) != len(allnodes):
        raise ValueError("Overlapping interfaces")
    if (
        not np.issubdtype(allnodes.dtype, np.integer)
        or allnodes.min() < 1
        or allnodes.max() > len(xyz)
        or any(len(p) < 10 for p in panels)
        or len(data["fixed"]) < 10
    ):
        raise ValueError("Invalid interface indices")
    ref = [seats[k]["centre_mm"] for k in keys]
    mapped = np.vstack([xyz, np.asarray(ref, dtype=float)])[:, [0, 2, 1]] * [-1, 1, 1]
    with Path(filename).open("w", encoding="ascii") as f:
        f.write(
            "$ Housing mesh, mm tonne s N MPa. DT global axes = -X Z Y\nSOL 101\nCEND\n"
        )
        if fixed:
            f.write("SPC = 1\n")
        f.write("BEGIN BULK\n")
        for j, pt in enumerate(mapped, 1):
            f.write(
                f"GRID    {j:8d}        " + "".join(f"{real(v):>8}" for v in pt) + "\n"
            )
        for i, row in enumerate(conn + 1, 1):
            line = "".join(f"{v:8d}" for v in row)
            f.write(
                f"CHEXA   {i:8d}{1:8d}" + line[:48] + "\n        " + line[48:] + "\n"
            )
        f.write("PSOLID         1       1\n")
        f.write(
            f"MAT1*   {1:16d}{spec['young_mpa']:16.8E}                {spec['poisson']:16.8E}\n*       {density * 1.0e-12:16.8E}\n"
        )
        for j, panel in enumerate(panels, 1):
            line = f"RBE2    {len(conn) + j:8d}{len(xyz) + j:8d}     123"
            for node in panel:
                if len(line) == 72:
                    f.write(line + "\n")
                    line = "        "
                line += f"{node:8d}"
            f.write(line + "\n")
        if fixed:
            for node in data["fixed"] + 1:
                f.write(f"SPC1           1     123{node:8d}\n")
        f.write("ENDDATA\n")
    return {
        k: dict(
            node=len(xyz) + j,
            position=mapped[len(xyz) + j - 1].tolist(),
            count=len(panels[j - 1]),
        )
        for j, k in enumerate(keys, 1)
    }
