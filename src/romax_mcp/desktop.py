"""Opt-in Windows adapter for Romax DT 2022.1. Control only a freshly spawned PID."""

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from .core import exe, job, lock, native_environment, read_xml, relative, save, source


def convert(path, allow_warnings=False, load=None):
    if os.getenv("ROMAX_ENABLE_DESKTOP") != "1":
        raise RuntimeError("Desktop import disabled. Set ROMAX_ENABLE_DESKTOP=1")
    src = source(path, ".rexs")
    root = read_xml(src)
    if (
        root.tag != "model"
        or root.get("version") != "1.4"
        or root.getroottree().docinfo.doctype
    ):
        raise ValueError("Expected REXS XML 1.4 with no DTD")
    if any(
        "external_source" in el.get("type", "")
        or el.get("id", "").startswith("data_source")
        for el in root.iter()
    ):
        raise ValueError("Use a self-contained REXS file")
    from .rexs import describe

    describe(root)
    folder = job("import")
    shutil.copyfile(src, folder / "source.rexs")
    result = {"ok": False, "folder": relative(folder)}
    if load:
        save(folder / "load.json", load.model_dump())
    with lock(), (folder / "desktop.log").open("w", encoding="utf8") as log:
        proc = subprocess.Popen(
            [str(exe())],
            cwd=folder,
            env=native_environment(),
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=log,
        )
        result["pid"] = proc.pid
        try:
            worker = subprocess.run(
                check=False,
                args=[
                    sys.executable,
                    "-m",
                    "romax_mcp.desktop",
                    str(proc.pid),
                    str(folder),
                    str(int(allow_warnings)),
                ],
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=log,
                timeout=180,
            )
            if (folder / "import.json").exists():
                result.update(json.loads((folder / "import.json").read_text("utf8")))
            if load and (folder / "duty.json").is_file():
                result["duty"] = json.loads((folder / "duty.json").read_text("utf8"))
            if worker.returncode or (load and "duty" not in result):
                raise RuntimeError(
                    "Import stopped. See desktop.log for the dialog or control error"
                )
            target = folder / "assembly.rnx"
            if not target.is_file() or not target.stat().st_size:
                raise RuntimeError("RNX missing")
            result["exit_code"] = proc.wait(timeout=15)
            if result["exit_code"] != 0:
                raise RuntimeError(
                    f"RomaxDT exited with code {result['exit_code']} after save"
                )
            result.update(ok=True, model=relative(target))
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
            result["error"] = str(exc)
            result["log"] = relative(folder / "desktop.log")
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=10)
    save(folder / "summary.json", result)
    return result


def worker(pid, folder, warnings):
    import win32api as api
    import win32con as C
    import win32gui as g
    import win32process as wp
    from comtypes.client import CreateObject, GetModule

    a = GetModule("UIAutomationCore.dll")
    u = CreateObject(a.CUIAutomation, interface=a.IUIAutomation)

    def log(*args):
        print(*args, flush=True)

    def guard(h):
        if not g.IsWindow(h) or wp.GetWindowThreadProcessId(h)[1] != pid:
            raise RuntimeError("Lost isolated window")
        return h

    def windows(parent=None):
        out = []

        def cb(h, _):
            if wp.GetWindowThreadProcessId(h)[1] == pid and g.IsWindowVisible(h):
                out.append(h)

        if parent:
            g.EnumChildWindows(guard(parent), cb, None)
        else:
            g.EnumWindows(cb, None)
        return out

    title = g.GetWindowText
    cls = g.GetClassName

    def wait(fn, limit=15):
        end = time.monotonic() + limit
        while time.monotonic() < end:
            try:
                val = fn()
            except api.error as err:
                if err.winerror != 1400:
                    raise
                val = None
            if val:
                return val
            time.sleep(0.12)
        raise RuntimeError(
            f"Unexpected state for PID {pid}: {[(cls(h), title(h)) for h in windows()]}"
        )

    def top(k, filter=lambda h: True):
        return next((h for h in windows() if cls(h) == k and filter(h)), None)

    def field(d, k, id):
        return next(
            (h for h in windows(d) if cls(h) == k and g.GetDlgCtrlID(h) == id), None
        )

    def post(h, msg, w=0, l=0):
        g.PostMessage(guard(h), msg, w, l)

    def choose(labels, items):
        def find():
            for h in windows(main):
                if cls(h) != "ToolbarWindow32":
                    continue
                buttons = u.ElementFromHandle(h).FindAll(2, u.CreateTrueCondition())
                for i in range(buttons.Length):
                    b = buttons.GetElement(i)
                    if b.CurrentName.strip().lower() in labels and b.CurrentIsEnabled:
                        return h, b.CurrentBoundingRectangle

        h, rect = wait(find)
        x, y = g.ScreenToClient(h, (rect.right - 6, (rect.top + rect.bottom) // 2))
        if x < 0 or y < 0:
            raise RuntimeError("Unexpected toolbar bounds")
        for msg, v in [(C.WM_MOUSEMOVE, 0), (C.WM_LBUTTONDOWN, 1), (C.WM_LBUTTONUP, 0)]:
            post(h, msg, v, api.MAKELONG(x, y))
        menu = wait(lambda: top("#32768"), 5)
        entries = u.ElementFromHandle(guard(menu)).FindAll(2, u.CreateTrueCondition())
        for i in range(entries.Length):
            it = entries.GetElement(i)
            label = it.CurrentName.strip().lower().replace("&", "").replace("…", "...")
            if label.startswith(items):
                log("invoke", label)
                it.GetCurrentPattern(10000).QueryInterface(
                    a.IUIAutomationInvokePattern
                ).Invoke()
                return
        raise RuntimeError("Expected menu item missing")

    def file_dialog(names, path, id, labels, items):
        def ready():
            try:
                return find_file_dialog()
            except api.error as error:
                if error.winerror != 1400:
                    raise
                return None

        def find_file_dialog():
            for h in windows():
                if (
                    cls(h) != "#32770"
                    or not title(h).lower().startswith(names)
                    or not g.IsWindowEnabled(h)
                ):
                    continue
                edit = field(h, "Edit", id)
                ok = field(h, "Button", 1)
                if edit and ok and g.IsWindowEnabled(edit):
                    return h, edit, ok

        # A startup progress window can steal the very first menu invocation.
        # Re-open only when the same process has no file dialog, menu or modal.
        for attempt in range(3):
            if ready():
                break
            if attempt:
                if (
                    not g.IsWindowEnabled(guard(main))
                    or top("#32768")
                    or any(
                        cls(h) == "#32770"
                        and title(h).strip().lower() not in ("请稍候", "please wait")
                        for h in windows()
                    )
                ):
                    break
                log("Menu had no effect, repeating before any file submission", attempt)
            try:
                choose(labels, items)
            except TimeoutError:
                if attempt == 2:
                    raise
            until = time.monotonic() + 7
            while time.monotonic() < until:
                if ready():
                    break
                time.sleep(0.18)
        d, edit, ok = wait(ready, 15)
        log("file dialog", title(d), path.name)
        # The shell can reset FileNameControlHost after the first WM_SETTEXT.
        # Confirm the exact target twice before submitting any dialog.
        time.sleep(0.75)
        for attempt in range(4):
            if ready() != (d, edit, ok):
                raise RuntimeError("File dialog changed")
            g.SendMessage(guard(edit), C.WM_SETTEXT, 0, str(path))
            for delay in (0.2, 0.45):
                time.sleep(delay)
                value = (
                    u.ElementFromHandle(guard(edit))
                    .GetCurrentPattern(10002)
                    .QueryInterface(a.IUIAutomationValuePattern)
                    .CurrentValue
                )
                if value != str(path):
                    break
            else:
                if g.IsWindowEnabled(ok):
                    break
            log("filename not stable", attempt + 1)
        else:
            raise RuntimeError("Filename did not remain set")
        if id == 1148 and not path.is_file():
            raise FileNotFoundError(path)
        if id == 1001 and path.exists():
            raise FileExistsError(path)
        if ready() != (d, edit, ok):
            raise RuntimeError("File dialog changed before submit")
        post(guard(ok), C.BM_CLICK)

        def closed():
            if not g.IsWindow(d):
                return True
            for sub in windows():
                if (
                    sub != d
                    and cls(sub) == "#32770"
                    and g.GetWindow(sub, C.GW_OWNER) == d
                ):
                    msg = [
                        title(h)
                        for h in windows(sub)
                        if cls(h) == "Static" and title(h)
                    ]
                    if msg:
                        raise RuntimeError(f"File selection failed: {title(sub)} {msg}")
            return False

        wait(closed, 25)

    main = wait(
        lambda: top(
            "TopPane",
            lambda h: (
                title(h).strip().startswith("Romax DT 2022.1") and g.IsWindowEnabled(h)
            ),
        ),
        45,
    )
    # Romax can display an enabled toolbar while its XF companion is starting.
    time.sleep(3)
    file_dialog(
        ("import rexs", "导入rexs"),
        folder / "source.rexs",
        1148,
        ("导入/导出", "import/export", "import / export"),
        ("导入rexs", "import rexs"),
    )
    d = wait(
        lambda: top(
            "OUIWBDialogTopPane",
            lambda h: field(h, "Static", 106) and field(h, "Static", 108),
        ),
        30,
    )
    time.sleep(1.5)
    counts = {}
    for name, key in [("import_errors", 106), ("import_warnings", 108)]:
        label = title(field(d, "Static", key))
        log(label)
        counts[name] = int(label.replace("：", ":").split(":")[-1])
    save(folder / "import.json", counts)
    if counts["import_errors"] or (counts["import_warnings"] and not warnings):
        raise RuntimeError(
            "REXS warnings or errors. Refusing to save an incomplete assembly."
        )
    post(d, C.WM_CLOSE)
    wait(lambda: not g.IsWindow(d) and g.IsWindowEnabled(main))
    time.sleep(1.5)
    log("main", title(main))
    if (folder / "load.json").exists():
        from .duty import Load, configure

        case = Load.model_validate_json((folder / "load.json").read_text("utf8"))
        gearbox = (
            read_xml(folder / "source.rexs")
            .find("components/component[@type='gear_unit']")
            .get("name")
        )
        save(folder / "duty.json", configure(locals(), gearbox, case))
    target = folder / "assembly.rnx"
    if target.exists():
        raise FileExistsError(target)
    file_dialog(
        ("另存为", "save as"),
        target,
        1001,
        ("保存", "save"),
        ("另存为...", "save as..."),
    )
    seen = set()

    def finished():
        if (
            target.exists()
            and target.stat().st_size
            and g.IsWindowEnabled(main)
            and target.name.lower() in title(main).lower()
        ):
            return True
        d = top("#32770")
        if not d or d in seen:
            return
        time.sleep(0.2)
        if not g.IsWindow(d):
            return
        name = title(d).strip().lower()
        if name in ("设计信息", "design information"):
            key = 105
        elif name in ("设计修订历史", "design revision history", "revision history"):
            key = 7 if field(d, "Button", 7) else 104
        elif name in ("请确认", "please confirm", "confirm"):
            msg = " ".join(title(h) for h in windows(d) if cls(h) == "Static")
            if (
                str(target).lower() not in msg.lower()
                or target.exists()
                or not any(
                    v in msg.lower()
                    for v in ("保存为新版", "new version", "newer version")
                )
            ):
                raise RuntimeError("Unexpected confirmation, no action taken")
            key = 6
        elif name in ("请稍候", "please wait", target.name.lower()):
            return
        else:
            log(
                "unknown",
                name,
                [
                    (cls(h), g.GetDlgCtrlID(h), title(h))
                    for h in windows(d)
                    if cls(h) in ("Button", "Static")
                ],
            )
            raise RuntimeError(f"Unexpected save dialog {name}")
        b = field(d, "Button", key)
        if b:
            log("dialog", name, key)
            seen.add(d)
            post(b, C.BM_CLICK)

    wait(finished, 30)
    log("saved", target.name)
    # Allow background persistence and companion initialization to settle.
    size = target.stat().st_size
    time.sleep(5)
    if not size or target.stat().st_size != size or not g.IsWindowEnabled(guard(main)):
        raise RuntimeError("The new model or its window is not stable after saving")
    post(main, C.WM_CLOSE)


if __name__ == "__main__":
    worker(int(sys.argv[1]), Path(sys.argv[2]), bool(int(sys.argv[3])))
