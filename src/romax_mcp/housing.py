"""Build a bonded housing from a flat STEP and couple it to a native drive."""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, model_validator

from . import core as c

Name = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[^\x00-\x1f]+$")]
Distance = Annotated[float, Field(ge=-10000, le=10000)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Mount(Input):
    centre_yz_mm: tuple[Distance, Distance]
    x_span_mm: tuple[Distance, Distance]
    diameter_mm: float = Field(gt=0, le=500)


class Design(Input):
    parts: list[Name] = Field(min_length=1, max_length=12)
    bearings: list[Name] = Field(min_length=1, max_length=48)
    interfaces: list[Name] = Field(min_length=1, max_length=24)
    mounts: list[Mount] = Field(min_length=1, max_length=32)
    mesh_mm: float = Field(ge=0.25, le=10)
    young_mpa: float = Field(ge=100, le=500000)
    poisson: float = Field(gt=0, lt=0.499)
    density_kg_m3: float = Field(ge=100, le=30000)

    @model_validator(mode="after")
    def validate_selection(self):
        names = self.parts + self.bearings
        if (
            len(set(names)) != len(names)
            or len(set(self.interfaces)) != len(self.interfaces)
            or not set(self.interfaces) <= set(self.bearings)
        ):
            raise ValueError(
                "Use distinct STEP names and an ordered subset of bearing names"
            )
        if len(set(m.model_dump_json() for m in self.mounts)) != len(self.mounts):
            raise ValueError("Repeated mount")
        for m in self.mounts:
            if m.x_span_mm[0] >= m.x_span_mm[1] or m.diameter_mm < 3 * self.mesh_mm:
                raise ValueError(
                    "Resolve each axial bore with at least three cells across its diameter"
                )
        return self


SCOPE = "Bonded voxel screening only. Fixed X bores, CAD Y shafts, DT=(-X,Z,Y), rigid seat spiders. Confirm mounting, material, bearing identity and mesh convergence."


def read(p):
    return json.loads(p.read_text("utf8"))


def digest(p):
    with p.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def check_mounts(geometry, spec):
    holes = [
        q for b in geometry["bodies"].values() for q in b["bores"] if q["axis"] == "X"
    ]
    for m in spec.mounts:
        expected = (*m.centre_yz_mm, *m.x_span_mm, m.diameter_mm)
        if not any(
            all(
                abs(x - y) < 0.01
                for x, y in zip(expected, (*q["centre"], *q["span"], q["diameter"]))
            )
            for q in holes
        ):
            raise ValueError(f"No matching X bore in housing: {m}")


def numerical(folder, action):
    # Load native extensions outside the stdio event loop. Never import from job cwd.
    with (folder / "numerical.log").open("a", encoding="utf8") as log:
        subprocess.run(
            [sys.executable, "-P", "-m", "romax_mcp.housing", action],
            cwd=folder,
            env={**os.environ, "PYTHONUTF8": "1", "OPENBLAS_NUM_THREADS": "1"},
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=log,
            check=True,
            timeout=150,
        )
    return read(folder / ("map.json" if action == "bulk" else "field.json"))


def prepare(step, design):
    src = c.source(step, ".step", ".stp")
    folder = c.job("housing")
    c.save(
        folder / "selection.json", dict(parts=design.parts, bearings=design.bearings)
    )
    c.save(folder / "analysis.json", design.model_dump())
    out = dict(
        ok=False,
        folder=c.relative(folder),
        scope=SCOPE,
        log=c.relative(folder / "worker.log"),
    )
    try:
        with (folder / "worker.log").open("w", encoding="utf8") as log:
            for module, arg in (("housing_cad", src), ("housing_mesh", folder)):
                subprocess.run(
                    [sys.executable, "-P", "-m", "romax_mcp." + module, str(arg)],
                    cwd=folder,
                    env={**os.environ, "PYTHONUTF8": "1"},
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=log,
                    check=True,
                    timeout=900,
                )
                if module == "housing_cad":
                    geo = read(folder / "housing.json")
                    check_mounts(geo, design)
        mapping = numerical(folder, "bulk")
        out.update(
            ok=True,
            model_step=c.relative(folder / "housing.step"),
            bulk=c.relative(folder / "Housing.dat"),
            mapping=mapping,
            mesh=read(folder / "mesh.json"),
            seats=geo["seats"],
            sha256={
                f: digest(folder / f)
                for f in (
                    "analysis.json",
                    "housing.json",
                    "mesh.json",
                    "mesh.npz",
                    "Housing.dat",
                    "map.json",
                )
            },
        )
    except (
        ValueError,
        RuntimeError,
        KeyError,
        OSError,
        subprocess.SubprocessError,
    ) as e:
        out.update(error=str(e))
    c.save(folder / "summary.json", out)
    return out


def copy_mesh(prepared, folder, *, count=6):
    if not re.fullmatch(r"runs/\d{8}-\d{6}-housing-[0-9a-f]{8}", prepared):
        raise ValueError("Expected a romax_housing job folder")
    report = read(c.source(prepared + "/summary.json", ".json"))
    if not report.get("ok") or report.get("folder") != prepared:
        raise ValueError("Unsuccessful preparation")
    for f in ("analysis.json", "housing.json", "mesh.json", "mesh.npz"):
        shutil.copyfile(c.source(prepared + "/" + f, Path(f).suffix), folder / f)
        if digest(folder / f) != report["sha256"][f]:
            raise ValueError("Modified " + f)
    spec = Design.model_validate(read(folder / "analysis.json"))
    if len(spec.interfaces) != count:
        raise ValueError(f"Native solve requires {count} interfaces")
    check_mounts(read(folder / "housing.json"), spec)
    mapping = numerical(folder, "bulk")
    if digest(folder / "Housing.dat") != report["sha256"]["Housing.dat"]:
        raise ValueError("Mesh regeneration mismatch")
    return mapping


Offsets = dict[
    Annotated[str, Field(pattern=r"^B[1-6]$")],
    Annotated[float, Field(ge=0, le=10000, allow_inf_nan=False)],
]


def solve(prepared, model, assembly, offsets_mm=None):
    from . import native

    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,47}", assembly):
        raise ValueError("Invalid assembly name")
    spec = dict(
        name=assembly,
        bearings=[],
        housing=prepared,
        offsets_mm=offsets_mm or {},
        scope=SCOPE,
        notes=[SCOPE],
    )
    return native.build(None, None, configure_model=model, spec=spec)


def centroid_vm(u, conn, h, young, nu):
    """Von Mises from the small-strain displacement gradient at a voxel centre."""
    import numpy as np

    # Node ordering is shared with housing_mesh. Derivatives use CAD axes.
    deriv = np.array(
        [
            [-1, -1, -1],
            [1, -1, -1],
            [1, 1, -1],
            [-1, 1, -1],
            [-1, -1, 1],
            [1, -1, 1],
            [1, 1, 1],
            [-1, 1, 1],
        ]
    ) / (4 * h)
    gradient = u[conn].transpose(0, 2, 1) @ deriv
    strain = (gradient + gradient.transpose(0, 2, 1)) * 0.5
    dev = strain - np.trace(strain, axis1=1, axis2=2)[:, None, None] * np.eye(3) / 3
    return young / (1 + nu) * np.sqrt(1.5 * (dev**2).sum((1, 2)))


def recover(folder):
    import numpy as np

    spec = Design.model_validate(read(folder / "analysis.json"))
    with np.load(folder / "mesh.npz", allow_pickle=False) as data:
        xyz, conn = data["xyz"], data["conn"]
    u = np.loadtxt(
        folder / "displacement.csv",
        delimiter=",",
        skiprows=2,
        encoding="utf-8-sig",
        usecols=(4, 6, 5),
        max_rows=len(xyz),
    ) * [-1, 1, 1]
    vm = centroid_vm(u, conn, spec.mesh_mm, spec.young_mpa, spec.poisson)
    if not np.isfinite(vm).all():
        raise ValueError("Non-finite recovered stress")
    centres = xyz[conn].mean(1)
    imax = int(vm.argmax())
    np.savetxt(
        folder / "centroid.csv",
        np.column_stack((np.arange(1, len(conn) + 1), centres, vm)),
        fmt="%d,%.6f,%.6f,%.6f,%.10g",
        header="element,cad_x_mm,cad_y_mm,cad_z_mm,recovered_vm_mpa",
        comments="",
    )
    return dict(
        method="Linear isotropic CHEXA centre from exported DT displacement",
        max_mpa=float(vm[imax]),
        p99_mpa=float(np.percentile(vm, 99)),
        element=imax + 1,
        cad_xyz_mm=centres[imax].tolist(),
    )


def displacement(folder, mapping):
    import numpy as np

    with np.load(folder / "mesh.npz", allow_pickle=False) as data:
        x = data["xyz"][:, [0, 2, 1]] * [-1, 1, 1]
        fixed = data["fixed"]
    a = np.loadtxt(
        folder / "displacement.csv", delimiter=",", skiprows=2, encoding="utf-8-sig"
    )
    ref = np.vstack([x, [m["position"] for m in mapping.values()]])
    if (
        a.shape != (len(ref), 10)
        or not np.isfinite(a).all()
        or not np.array_equal(a[:, 0], np.arange(1, len(ref) + 1))
        or not np.allclose(a[:, 1:4], ref, atol=0.0006, rtol=1e-6)
    ):
        raise ValueError("Unexpected DT result coordinates or node IDs")
    if not len(fixed) or np.max(abs(a[fixed, 4:7])) > 1.0e-10:
        raise ValueError("Mount displacement is not zero")
    mag = np.linalg.norm(a[: len(x), 4:7], axis=1)
    if not mag.max() > 0:
        raise ValueError("No displacement")
    peak = int(mag.argmax())
    return dict(
        nodes=len(a),
        fixed_nodes=len(fixed),
        max_mm=float(mag[peak]),
        node=peak + 1,
        xyz_dt_mm=x[peak].tolist(),
        seat_u_mm={k: a[m["node"] - 1, 4:7].tolist() for k, m in mapping.items()},
    )


if __name__ == "__main__":
    here = Path.cwd()
    if sys.argv[1] == "bulk":
        from .housing_nastran import write

        design = Design.model_validate(read(here / "analysis.json"))
        c.save(
            here / "map.json",
            write(
                here,
                here,
                design.interfaces,
                design.density_kg_m3,
                here / "Housing.dat",
            ),
        )
    elif sys.argv[1] == "field":
        data = displacement(here, read(here / "map.json"))
        c.save(here / "recovered.json", recover(here))
        c.save(here / "field.json", data)
