"""Read only the active private Chinese DT worksheets for one review job."""

import re
import time
from pathlib import Path

from . import core as c
from . import detail, detail_ui


def tables(u, root):
    temp = (c.install() / "TEMP").resolve()
    for h in u.windows(root):
        if not u.cls(h).startswith("Web"):
            continue
        for s in u.labels(h, 4)[:6]:
            if not s.startswith("file://"):
                continue
            path = Path(s[7:]).resolve()
            if (
                path.is_relative_to(temp)
                and re.fullmatch(r"RxD[\da-fA-F]+\.htm", path.name)
                and path.stat().st_size < 16 * 1024**2
            ):
                yield detail.table(path.read_bytes())


def wait_for(u, fn, seconds=55):
    start = time.monotonic()
    while time.monotonic() - start < seconds:
        for d in u.windows():
            if not u.g.IsWindowEnabled(d) or d == u.main:
                continue
            if u.name(d) == "请确认":
                if any(
                    u.name(h).splitlines()
                    == ["对已连接的工况进行静态分析:", u.spec["case"]]
                    for h in u.windows(d)
                    if u.cls(h) == "Static"
                ):
                    u.click(u.find(d, "Button", id=6), 22, 10)
                    time.sleep(0.7)
                    continue
                if not any(
                    u.name(h).splitlines() == ["当前工况已运行", "重新运行？"]
                    for h in u.windows(d)
                    if u.cls(h) == "Static"
                ):
                    raise RuntimeError(
                        "Unexpected confirmation: " + str(u.labels(d, 4)[:7])
                    )
                # The first calculation must be fresh. Later shafts reuse that same solution.
                idx = 7 if u.spec.get("reuse_static") else 6
                u.click(u.find(d, "Button", id=idx), 22, 10)
                time.sleep(0.55)
            elif "错误和警告" in u.name(d) or u.name(d) == "消息":
                lines = u.labels(d, 4)
                print(lines[:29])
                u.warnings.append(lines)
                c.save(u.v / "messages.json", u.warnings)
                if "错误: 0" not in lines:
                    raise ValueError("DT solver errors")
                u.btn(u.find(d, "Button", "关闭"), 0.8)
        if u.g.IsWindowEnabled(u.main):
            try:
                val = fn()
                if val:
                    return val
            except StopIteration:
                pass
        time.sleep(0.25)
    raise TimeoutError("Missing result window")


def run_button(u):
    case = u.spec["case"]
    combo = u.find(u.main, "ComboBox", id=103)
    if u.val(combo) != case or u.combos(combo) != [case]:
        raise ValueError("Expected one named native duty case")
    u.btn(u.find(u.main, "Button", "   运行"), 1.0)


def shafts(u):
    for i in range(1, 4):
        u.expand()
        u.row(u.getlist(), u.branch(i), True)
        time.sleep(1.25)
        u.spec["reuse_static"] = i > 1
        run_button(u)
        button = wait_for(
            u,
            lambda: next(
                h
                for h in u.windows(u.main)
                if u.cls(h) == "Button" and u.name(h).startswith("静态结果...")
            ),
        )
        u.btn(button, 0.8)
        d = u.dialog(f"Shaft{i} [{u.spec['case']}]")
        rows = u.wait(
            lambda d=d, i=i: next(
                t
                for t in tables(u, d)
                if t and t[0] == ["工况名称:", f"Shaft{i} ({u.spec['case']})"]
            )
        )
        c.save(u.v / f"shaft{i}.json", rows)
        print("shaft", i, len(rows))
        u.btn(u.find(d, "Button", "关闭"), 0.8)


def open_micro(u, i):
    detail_ui.worksheet(u, i)
    detail_ui.ribbon(u, "建模")
    u.tool("微观几何尺寸")
    time.sleep(1.1)
    target = f"齿轮 {i}_1 -> 齿轮 {i}_2"
    if not any(
        u.cls(h) == "ComboBox" and u.val(h) == target for h in u.windows(u.main)
    ):
        raise ValueError("Wrong gear mesh")


def ltca(u):
    i = u.spec["stage"]
    j = u.spec["gear"]
    f = u.spec.get("flank")
    open_micro(u, i)
    if f:
        detail_ui.flank(u, i, j, f, True)
        detail_ui.ribbon(u, "文件")
        u.saveas("candidate.rnx")
        time.sleep(1.8)
        detail_ui.ribbon(u, "文件")
        u.open_model("candidate.rnx")
        open_micro(u, i)
        read = detail_ui.flank(u, i, j, f, False)
        c.save(u.v / "flank.json", read)
    run_button(u)

    def pane(text):
        return next(
            h
            for h in u.windows(u.main)
            if u.cls(h) == "SysTabControl32" and text in u.labels(h)
        )

    u.row(wait_for(u, lambda: pane("报告")), "报告")
    time.sleep(0.6)
    u.row(pane("3D"), "3D")
    time.sleep(0.8)
    qty = u.find(u.main, "ComboBox", id=104)
    u.select(qty, "单位长度的法向载荷")
    time.sleep(0.9)
    if (
        u.val(qty) != "单位长度的法向载荷"
        or u.val(u.find(u.main, "ComboBox", id=101)) != u.spec["case"]
        or u.val(u.find(u.main, "ComboBox", id=102)) != f"齿轮 {i}_1"
        or u.val(u.find(u.main, "ComboBox", id=105)) != "滚动角"
    ):
        raise ValueError("Unexpected LTCA chart selection")
    data = u.wait(
        lambda: next(
            r for r in tables(u, u.main) if len(r) > 9 and "单位长度载荷 (N/mm)" in r[3]
        )
    )
    print("LTCA", data[:6])
    c.save(u.v / "contact.json", data)


def run(u):
    u.open_model("source.rnx")
    if u.spec["review"] == "sweep":
        from . import sweep_ui

        sweep_ui.run(u)
    elif u.spec["review"] == "shaft":
        shafts(u)
    else:
        ltca(u)
    u.close_private()
