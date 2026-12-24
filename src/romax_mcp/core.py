from __future__ import annotations

import csv
import json
import os
import re
import shutil
import subprocess
import time
import uuid
from collections import Counter
from contextlib import contextmanager
from math import isclose, isfinite
from pathlib import Path

from lxml import etree as ET


def workspace():
    path = Path(os.environ.get("ROMAX_WORKSPACE", Path.home() / "RomaxMCP")).resolve()
    path.mkdir(parents=True, exist_ok=True)
    return path


def install():
    if "ROMAX_INSTALL" in os.environ:
        return Path(os.environ["ROMAX_INSTALL"]).resolve()
    path = (
        Path(os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)"))
        / "RomaxSoftware"
        / "Romax DT 2022.1"
    )
    if os.name == "nt" and not path.exists():
        import winreg

        for view in (winreg.KEY_WOW64_32KEY, winreg.KEY_WOW64_64KEY):
            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
                0,
                winreg.KEY_READ | view,
            ) as reg:
                for i in range(winreg.QueryInfoKey(reg)[0]):
                    try:
                        with winreg.OpenKey(reg, winreg.EnumKey(reg, i)) as sub:
                            if (
                                winreg.QueryValueEx(sub, "DisplayName")[0]
                                == "Romax DT 2022.1"
                            ):
                                found = Path(
                                    winreg.QueryValueEx(sub, "InstallLocation")[0]
                                )
                                if (found / "RomaxDT.exe").is_file():
                                    return found
                    except OSError:
                        continue
    return path


def native_environment():
    """WPF FontCache expands %windir% even when the MCP client sends only SYSTEMROOT."""
    env = os.environ.copy()
    if os.name == "nt" and "WINDIR" not in env:
        root = env.get("SYSTEMROOT")
        if not root or not (Path(root) / "Fonts").is_dir():
            raise RuntimeError(
                "Missing Windows system directory. Pass SYSTEMROOT to the MCP server."
            )
        env["WINDIR"] = root
    return env


def exe():
    p = install() / "RomaxDT.exe"
    if not p.is_file():
        raise FileNotFoundError("Set ROMAX_INSTALL to your licensed Romax DT directory")
    return p


def source(name, *suffixes):
    root = workspace()
    if (
        not name
        or ":" in name
        or name.startswith(("/", "\\"))
        or ".." in re.split(r"[/\\]", name)
    ):
        raise ValueError("Use a relative path under ROMAX_WORKSPACE")
    p = (root / name).resolve(strict=True)
    if (
        not p.is_relative_to(root)
        or not p.is_file()
        or p.suffix.lower() not in suffixes
    ):
        raise ValueError(f"Expected workspace file with extension {suffixes}")
    return p


def relative(path):
    return path.relative_to(workspace()).as_posix()


def job(label):
    parent = (workspace() / "runs").resolve()
    if not parent.is_relative_to(workspace()):
        raise ValueError("Invalid runs path")
    p = parent / (
        time.strftime("%Y%m%d-%H%M%S") + "-" + label + "-" + uuid.uuid4().hex[:8]
    )
    p.mkdir(parents=True)
    return p


def save(path, obj):
    path.write_text(
        json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf8"
    )


def read_xml(path):
    if path.stat().st_size > 32 * 1024**2:
        raise ValueError("XML exceeds 32 MiB")
    parser = ET.XMLParser(
        resolve_entities=False,
        no_network=True,
        load_dtd=False,
        remove_comments=True,
        remove_pis=True,
    )
    root = ET.parse(str(path), parser).getroot()
    if any(isinstance(el, ET._Entity) for el in root.iter()):
        raise ValueError("Entity references forbidden")
    return root


def write_xml(p, root):
    p.write_bytes(
        ET.tostring(root, encoding="UTF-8", xml_declaration=True, pretty_print=True)
    )


@contextmanager
def lock():
    import msvcrt

    with (workspace() / ".romax.lock").open("a+b") as f:
        if f.tell() == 0:
            f.write(b"1")
            f.flush()
        f.seek(0)
        try:
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as e:
            raise RuntimeError("Another Romax job is running in this workspace") from e
        try:
            yield
        finally:
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)


ACTIONS = {"runStaticAnalysis", "runStaticAnalysisNotify", "resultsAndExceptionsClear"}


def control(root, overrides=None):
    """Reconstruct only the supported subset. Never forward external paths or arbitrary actions."""
    if root.tag != "ParametricModification" or not len(root):
        raise ValueError("Expected a Romax batch control")
    out = ET.Element("ParametricModification", forceReload="true", candidateID="1")
    variables = []
    overrides = overrides or {}
    for owner in root:
        if (
            owner.tag not in {"Part", "Case", "Connection"}
            or not owner.get("name")
            or not len(owner)
        ):
            raise ValueError("Invalid or empty batch target")
        dest = ET.SubElement(out, owner.tag, name=owner.get("name").removeprefix(".\\"))
        for el in owner:
            key = el.get("name", "")
            if len(el) or not key or el.tag not in {"Variable", "Action", "Result"}:
                raise ValueError(
                    "Only simple variables, actions and results are supported"
                )
            if el.tag == "Action":
                if key not in ACTIONS:
                    raise ValueError(f"Unsupported action: {key}")
                ET.SubElement(
                    dest, "Action", name=key, priority=str(int(el.get("priority", "1")))
                )
                continue
            attrs = {
                k: v for k, v in el.attrib.items() if k in {"name", "nameUser", "unit"}
            }
            if el.tag == "Result":
                ET.SubElement(dest, "Result", **attrs, value="nil")
                continue
            if el.get("type", "float") not in {"float", "integer", "int"}:
                raise ValueError("Only numerical inputs allowed")
            i = str(len(variables))
            v = float(overrides.get(i, el.get("value")))
            if not isfinite(v):
                raise ValueError("Non-finite variable")
            kind = el.get("type", "float")
            if kind != "float" and not v.is_integer():
                raise ValueError("Expected integer")
            variables.append(dict(id=i, owner=dest.get("name"), **attrs, value=v))
            ET.SubElement(
                dest,
                "Variable",
                **attrs,
                type=kind,
                value=str(v if kind == "float" else int(v)),
            )
    if set(overrides) - {x["id"] for x in variables}:
        raise ValueError("Unknown variable id")
    if not out.findall(".//Result"):
        raise ValueError("At least one Result is required")
    return out, variables


def summarize(req, reply):
    if reply.tag != "ParametricModification":
        raise ValueError("Unexpected response type")

    def keys(node, kind):
        return Counter(
            (o.tag, o.get("name"), item.get("name"))
            for o in node
            for item in o.findall(kind)
        )

    errors = []
    for kind in ("Result", "Variable", "Action"):
        if keys(req, kind) != keys(reply, kind):
            errors.append(f"{kind} list mismatch")

    def values(node):
        return {
            (o.tag, o.get("name"), el.get("name")): float(el.get("value", "nan"))
            for o in node
            for el in o.findall("Variable")
        }

    try:
        returned = values(reply)
        if any(
            not isclose(v, returned.get(k, float("nan")), rel_tol=1e-7)
            for k, v in values(req).items()
        ):
            errors.append("Variable echo mismatch")
    except ValueError:
        errors.append("Invalid variable echo")
    if req.get("file") and reply.get("file") != req.get("file"):
        errors.append("Model mismatch")
    exceptions = [
        {"attributes": dict(x.attrib), "text": " ".join(x.itertext()).strip()}
        for x in reply.iter("Exception")
    ]
    if any(
        x["attributes"].get("Severity", "").lower()
        not in {"info", "information", "warning", "信息", "警告"}
        for x in exceptions
    ):
        errors.append("Romax exception")
    rows = []
    for owner in reply:
        for item in owner.findall("Result"):
            value = item.get("value", "").strip()
            if item.get("name") != "parts":
                try:
                    if not isfinite(float(value)):
                        errors.append("Non-finite result")
                except ValueError:
                    errors.append("Non-numeric result")
            if value.lower() in {
                "",
                "nil",
                "null",
                "nan",
                "inf",
                "+inf",
                "-inf",
                "infinity",
                "-infinity",
            }:
                errors.append("Missing or invalid result")
            rows.append(
                {
                    "owner": owner.get("name"),
                    "name": item.get("name"),
                    "unit": item.get("unit", ""),
                    "value": value,
                }
            )
    return {
        "ok": not errors,
        "errors": sorted(set(errors)),
        "exceptions": exceptions,
        "results": rows,
    }


def batch(model, request, directory, timeout=180):
    directory.mkdir(parents=True, exist_ok=True)
    copied = directory / ("model" + model.suffix.lower())
    shutil.copyfile(model, copied)
    request.set("file", str(copied))
    inp = directory / "input.xml"
    out = directory / "output.xml"
    log = directory / "batch.log"
    write_xml(inp, request)
    info = {"folder": relative(directory), "ok": False}
    try:
        with lock():
            proc = subprocess.run(
                check=False,
                args=[str(exe()), "-batchRun", str(inp), str(out), str(log)],
                cwd=directory,
                env=native_environment(),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW,
                timeout=timeout,
            )
        info["exit_code"] = proc.returncode
        if not out.is_file():
            raise RuntimeError("No output.xml produced, inspect batch.log")
        info.update(summarize(request, read_xml(out)))
        if proc.returncode:
            info["ok"] = False
            info["errors"].append("Nonzero process exit")
    except (
        OSError,
        RuntimeError,
        ValueError,
        subprocess.SubprocessError,
        ET.XMLSyntaxError,
    ) as e:
        info.update(ok=False, errors=[str(e)])
    save(directory / "summary.json", info)
    return info


def export_csv(path, cases):
    def safe(v):
        s = str(v)
        if s.lstrip().startswith(("=", "+", "-", "@")):
            try:
                float(s)
            except ValueError:
                return "'" + s
        return s

    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(
            [
                "case",
                "ok",
                "variables_json",
                "owner",
                "name",
                "unit_category",
                "raw_value",
                "errors",
            ]
        )
        for i, case in enumerate(cases):
            for row in case.get("results") or [{}]:
                writer.writerow(
                    [
                        i,
                        case["ok"],
                        json.dumps(case.get("inputs", {})),
                        *[
                            safe(row.get(k, ""))
                            for k in ("owner", "name", "unit", "value")
                        ],
                        safe(" | ".join(case.get("errors", []))),
                    ]
                )
