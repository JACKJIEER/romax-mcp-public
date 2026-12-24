"""Bonded voxel screening model in N, mm, MPa. No imported solver keywords."""

import hashlib
import json
import sys
from pathlib import Path

import numpy as np
from scipy import ndimage
from vtkmodules.util.numpy_support import vtk_to_numpy
from vtkmodules.vtkImagingStencil import (
    vtkImageStencilToImage,
    vtkPolyDataToImageStencil,
)
from vtkmodules.vtkIOGeometry import vtkSTLReader


def grid(path, origin, shape, h):
    reader = vtkSTLReader()
    reader.SetFileName(str(path))
    reader.Update()
    poly = reader.GetOutput()
    if not poly.GetNumberOfPolys():
        raise ValueError("No STL triangles")
    coords = vtk_to_numpy(poly.GetPoints().GetData())
    base = coords.copy()
    hits = np.zeros(tuple(shape), np.uint8)
    for perm in ((0, 1, 2), (1, 2, 0), (2, 0, 1)):
        order = list(perm)
        coords[:] = base[:, order]
        poly.GetPoints().Modified()
        poly.Modified()
        img = vtkPolyDataToImageStencil()
        img.SetInputData(poly)
        img.SetOutputOrigin(*(origin[order] + h * 0.5))
        img.SetOutputSpacing(h, h, h)
        dims = shape[order]
        img.SetOutputWholeExtent(
            0, int(dims[0] - 1), 0, int(dims[1] - 1), 0, int(dims[2] - 1)
        )
        conv = vtkImageStencilToImage()
        conv.SetInputConnection(img.GetOutputPort())
        conv.SetInsideValue(1)
        conv.SetOutsideValue(0)
        conv.SetOutputScalarTypeToUnsignedChar()
        conv.Update()
        hits += (
            vtk_to_numpy(conv.GetOutput().GetPointData().GetScalars())
            .reshape(tuple(dims), order="F")
            .transpose(np.argsort(order))
        )
    return hits >= 2, int(np.sum((hits > 0) & (hits < 3)))


def surface(xyz, skin, axis, centre, span, d, h):
    a, b = span
    r = np.delete(xyz, axis, axis=1) - centre
    radii = np.linalg.norm(r, axis=1)
    idx = np.flatnonzero(
        skin
        & (abs(radii - d / 2) < 0.82 * h)
        & (xyz[:, axis] >= a)
        & (xyz[:, axis] <= b)
    )
    if len(idx) < 10 or np.any(radii[idx] < 1.0e-6):
        raise ValueError("Missing or undersampled bore")
    normals = r[idx] / radii[idx, None]
    if np.linalg.norm(normals.mean(0)) > 0.27:
        raise ValueError("Unbalanced bore coverage")
    return idx, normals


def distribute(xyz, seat, force, h):
    # Loaded half of the journal + near-shoulder axial band.
    p = xyz - np.array(seat["centre_mm"])
    radial = force[[0, 2]]
    radius = seat["diameter_mm"] / 2
    cosine = (p[:, [0, 2]] @ radial) / max(np.linalg.norm(radial) * radius, 1.0e-9)
    w = np.maximum(cosine, 0.0)
    band = (
        p[:, 1] * np.sign(force[1])
        >= max(0, (seat["span_mm"][1] - seat["span_mm"][0]) / 2 - 1.6 * h)
    ).astype(float)
    result = np.zeros_like(xyz)
    if np.any(radial):
        result[:, [0, 2]] = np.outer(w / w.sum(), radial)
    if force[1]:
        if band.sum() < 4:
            raise ValueError("Insufficient axial nodes")
        result[:, 1] = band * force[1] / band.sum()
    # Remove the small discretization couple on each seat with a minimum-norm correction.
    active = np.any(result != 0, axis=1)
    if not active.any():
        return result, 0.0
    q = p[active] - p[active].mean(0)
    m = np.cross(p, result).sum(0)
    inertia = (q * q).sum() * np.eye(3) - q.T @ q
    correction = np.cross(np.linalg.solve(inertia, -m), q)
    ratio = float(np.linalg.norm(correction) / np.linalg.norm(result))
    result[active] += correction
    if (
        not np.allclose(result.sum(0), force, atol=1.0e-6)
        or np.linalg.norm(np.cross(p, result).sum(0)) > 1.0e-5
        or ratio > 0.25
    ):
        raise ValueError("Unbalanced patch")
    return result, ratio


def write_set(f, kind, label, ids):
    f.write(f"*{kind}, {kind}={label}\n")
    for start in range(0, len(ids), 16):
        f.write(",".join(map(str, ids[start : start + 16])) + "\n")


def make(folder, spec):
    data = json.loads((folder / "housing.json").read_text("utf8"))
    h = spec["mesh_mm"]
    bodies = data["bodies"]
    seats = data["seats"]
    boxes = np.array([v["bounds"] for v in bodies.values()])
    origin = (np.floor(boxes[:, :3].min(0) / h) - 2) * h
    dims = np.ceil((boxes[:, 3:].max(0) - origin) / h).astype(int) + 2
    if np.prod(dims.astype(float)) > 18000000 or min(dims) < 2:
        raise ValueError("Grid size out of range")
    labels = np.zeros(tuple(dims), np.uint8)
    volume = {}
    overlap = 0
    for i, (key, item) in enumerate(bodies.items(), 1):
        path = folder / f"body{i}.stl"
        with path.open("rb") as stream:
            if (
                path.resolve().parent != folder.resolve()
                or hashlib.file_digest(stream, "sha256").hexdigest() != item["sha256"]
            ):
                raise ValueError("Unverified surface")
        cells, ambiguous = grid(path, origin, dims, h)
        vol = float(cells.sum() * h**3)
        err = vol / item["volume_mm3"] - 1
        print(key, vol, err, ambiguous, flush=True)
        if abs(err) > 0.10 or ambiguous > cells.sum() * 0.01:
            raise ValueError("Voxelisation mismatch")
        volume[key] = dict(
            volume_mm3=vol, relative_error=err, ambiguous_voxels=ambiguous
        )
        overlap += int(np.sum(cells & (labels > 0)))
        labels[cells] = i
    blobs, count = ndimage.label(labels > 0)
    sizes = np.bincount(blobs.ravel())
    sizes[0] = 0
    removed = int(sizes.sum() - max(sizes))
    if removed > sizes.sum() * 0.002 or overlap > sizes.sum() * 0.003:
        raise ValueError("Disconnected or overlapping housing")
    labels[blobs != np.argmax(sizes)] = 0
    del blobs
    cells = np.argwhere(labels > 0)
    if len(cells) > 700000:
        raise ValueError("Too many cells")
    regions = labels[tuple(cells.T)]
    order = np.array(
        [
            [0, 0, 0],
            [1, 0, 0],
            [1, 1, 0],
            [0, 1, 0],
            [0, 0, 1],
            [1, 0, 1],
            [1, 1, 1],
            [0, 1, 1],
        ]
    )
    ids = np.zeros(tuple(dims + 1), np.int32)
    for corner in order:
        ids[tuple((cells + corner).T)] += 1
    used = np.argwhere(ids > 0)
    skin = ids[tuple(used.T)] < 8
    ids[tuple(used.T)] = np.arange(len(used))
    conn = np.array([ids[tuple((cells + corner).T)] for corner in order]).T
    xyz = origin + h * used
    print("nodes elements", len(xyz), len(conn), flush=True)
    info = dict(
        mesh_mm=h,
        volume=volume,
        overlap_voxels=overlap,
        dropped_voxels=removed,
        nodes=len(xyz),
        elements=len(conn),
        mounts=[],
        seats={},
        cases={},
    )
    supports = []
    for m in spec["mounts"]:
        idx, _ = surface(
            xyz, skin, 0, m["centre_yz_mm"], m["x_span_mm"], m["diameter_mm"], h
        )
        supports.append(idx)
        info["mounts"].append(len(idx))
    fixed = np.unique(np.concatenate(supports))
    if len(fixed) != sum(map(len, supports)):
        raise ValueError("Overlapping mount patches")
    patches = {}
    for key, b in seats.items():
        centre = np.array(b["centre_mm"])[[0, 2]]
        idx, _ = surface(xyz, skin, 1, centre, b["span_mm"], b["diameter_mm"], h)
        if len(np.intersect1d(fixed, idx)):
            raise ValueError("Mount and seat overlap")
        patches[key] = idx
        info["seats"][key] = len(idx)
    np.savez(
        "mesh.npz",
        xyz=xyz,
        conn=conn,
        regions=regions,
        fixed=fixed,
        **{f"seat{i}": idx for i, idx in enumerate(patches.values())},
    )
    if not spec.get("cases"):
        Path("mesh.json").write_text(json.dumps(info, indent=2), "utf8")
        return
    with open("Housing.inp", "w", encoding="ascii") as f:
        f.write("*Heading\nBonded housing - linear screening, N mm MPa\n*Node\n")
        np.savetxt(
            f,
            np.column_stack((np.arange(1, len(xyz) + 1), xyz)),
            fmt="%d,%.8f,%.8f,%.8f",
        )
        f.write("*Element,type=C3D8,elset=BOX\n")
        np.savetxt(
            f,
            np.column_stack((np.arange(1, len(conn) + 1), conn + 1)),
            fmt="%d",
            delimiter=",",
        )
        for i in range(1, len(bodies) + 1):
            write_set(f, "Elset", f"BODY{i}", np.flatnonzero(regions == i) + 1)
        write_set(f, "Nset", "MOUNTS", fixed + 1)
        for i, idx in enumerate(patches.values(), 1):
            write_set(f, "Nset", f"SEAT{i}", idx + 1)
        f.write(
            f"*Material,name=CASEMAT\n*Elastic\n{spec['young_mpa']:.8f},{spec['poisson']:.8f}\n*Solid section,elset=BOX,material=CASEMAT\n,\n*Boundary\nMOUNTS,1,3\n"
        )
        for case in spec["cases"]:
            name = case["name"]
            if (
                not isinstance(name, str)
                or not 1 <= len(name) <= 64
                or not name.isascii()
                or not name.replace("_", "").isalnum()
                or name in info["cases"]
            ):
                raise ValueError("Invalid or duplicate case name")
            loads = np.zeros_like(xyz)
            corrections = {}
            for key, idx in patches.items():
                forces, corrections[key] = distribute(
                    xyz[idx], seats[key], np.array(case["forces_n"][key], float), h
                )
                loads[idx] += forces
            info["cases"][name] = dict(
                force_n=loads.sum(0).tolist(),
                moment_nmm=np.cross(xyz, loads).sum(0).tolist(),
                correction_fraction=corrections,
            )
            f.write(f"*Step,name={name},perturbation\n*Static\n*Cload\n")
            for j, k in zip(*np.where(abs(loads) > 1.0e-10)):
                f.write(f"{j + 1},{k + 1},{loads[j, k]:.12g}\n")
            f.write(
                "*Output,field\n*Node Output\nU,RF\n*Element Output,position=centroidal\nS\n*End Step\n"
            )
    Path("mesh.json").write_text(json.dumps(info, indent=2), "utf8")


if __name__ == "__main__":
    make(Path(sys.argv[1]), json.loads(Path("analysis.json").read_text("utf8")))
