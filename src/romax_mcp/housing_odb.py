"""Run using Abaqus Python in the private job directory after successful completion."""

import json
import os

import numpy as np
from odbAccess import openOdb


def field(frame, key, count, cols):
    values = np.zeros((count, cols), dtype=np.float64)
    seen = np.zeros(count, dtype=np.int32)
    v = frame.fieldOutputs[key]
    if key == "S" and list(v.componentLabels) != [
        "S11",
        "S22",
        "S33",
        "S12",
        "S13",
        "S23",
    ]:
        raise ValueError(str(v.componentLabels))
    for block in v.bulkDataBlocks:
        ids = np.asarray(block.elementLabels if key == "S" else block.nodeLabels) - 1
        if ids.min() < 0 or ids.max() >= count:
            raise ValueError("Invalid ODB labels")
        np.add.at(seen, ids, 1)
        np.add.at(values, ids, np.array(block.data, copy=True))
    if not np.all(seen == 1) or not np.isfinite(values).all():
        raise ValueError(
            "Incomplete or duplicate "
            + key
            + " output: "
            + str((seen.min(), seen.max()))
        )
    return values


def extract():
    info = json.load(open("mesh.json", encoding="utf8"))
    data = np.load("mesh.npz")
    xyz, conn, regions, fixed = [data[k] for k in ("xyz", "conn", "regions", "fixed")]
    centres = xyz[conn].mean(1)
    odb = openOdb(os.path.abspath("Housing.odb"), readOnly=True)
    if set(odb.steps.keys()) != set(info["cases"]):
        raise ValueError("Unexpected steps")
    results = {}
    for n, (name, load) in enumerate(info["cases"].items()):
        frame = odb.steps[name].frames[-1]
        u = field(frame, "U", len(xyz), 3)
        rf = field(frame, "RF", len(xyz), 3)[fixed]
        s = field(frame, "S", len(conn), 6)
        sx, sy, sz, txy, txz, tyz = s.T
        vm = np.sqrt(
            0.5 * ((sx - sy) ** 2 + (sy - sz) ** 2 + (sx - sz) ** 2)
            + 3 * (txy**2 + txz**2 + tyz**2)
        )
        mag = np.linalg.norm(u, axis=1)
        if mag.max() <= 0 or vm.max() <= 0:
            raise ValueError("Unloaded model")
        force = rf.sum(0)
        moment = np.cross(xyz[fixed], rf).sum(0)
        ferr = float(np.linalg.norm(force + load["force_n"]))
        merr = float(np.linalg.norm(moment + load["moment_nmm"]))
        if ferr > max(0.1, 1.0e-4 * np.linalg.norm(load["force_n"])) or merr > max(
            10.0, 1.0e-4 * np.linalg.norm(load["moment_nmm"])
        ):
            raise ValueError("Reaction imbalance " + str((name, ferr, merr)))
        patches = {}
        for j, k in enumerate(info["seats"]):
            avg = u[data["seat" + str(j)]].mean(0)
            patches[k] = {
                "mean_u_mm": avg.tolist(),
                "magnitude_mm": float(np.linalg.norm(avg)),
            }
        imax = int(vm.argmax())
        record = {
            "peak_mpa": float(vm.max()),
            "peak_element": imax + 1,
            "peak_xyz_mm": centres[imax].tolist(),
            "p99_mpa": float(np.percentile(vm, 99)),
            "p999_mpa": float(np.percentile(vm, 99.9)),
            "u_max_mm": float(mag.max()),
            "u_xyz_mm": xyz[mag.argmax()].tolist(),
            "force_residual_n": ferr,
            "moment_residual_nmm": merr,
            "reaction_n": force.tolist(),
            "reaction_nmm": moment.tolist(),
            "seats": patches,
            "bodies": {},
        }
        for j, k in enumerate(info["volume"], 1):
            a = vm[regions == j]
            record["bodies"][k] = {
                "peak_mpa": float(a.max()),
                "p99_mpa": float(np.percentile(a, 99)),
                "p999_mpa": float(np.percentile(a, 99.9)),
            }
        results[name] = record
        np.savez(
            "fields%d.npz" % n, vm=vm.astype("f"), u=u.astype("f"), rf=rf.astype("f")
        )
        print(name, vm.max(), record["p99_mpa"], mag.max(), ferr, merr)
    odb.close()
    with open("results.json", "w", encoding="utf8") as f:
        json.dump(results, f, indent=2, allow_nan=False)


if __name__ == "__main__":
    extract()
