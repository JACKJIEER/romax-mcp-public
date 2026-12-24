"""Private, PID-guarded DT 2022.1 worksheet operations."""

import re
import time
from pathlib import Path

from . import core as c
from . import detail


def confirm(u, fragment):
    d = u.dialog("请确认")
    if not any(fragment in u.name(h) for h in u.windows(d) if u.cls(h) == "Static"):
        raise ValueError("Unexpected confirmation")
    u.click(u.find(d, "Button", "是", id=6), 25, 10)
    time.sleep(0.8)


def convert(u, i, stage):
    d = u.stage(i)
    u.gearread(i)
    u.btn(u.find(d, "Button", "齿轮", id=105))
    confirm(u, "转换所选齿轮副进行详细设计和承载能力计算")
    d = u.dialog(f"齿轮设计工具  Stage{i}")
    time.sleep(0.6)
    tab = u.find(d, "SysTabControl32", id=113)
    assert u.check(u.find(d, "Button", "齿轮1指定的"))
    u.focusfill(u.find(d, "Edit", id=119), stage["pinion_shift"])
    u.row(tab, "附加几何尺寸")
    u.row(tab, "渐开线几何")
    assert (
        abs(float(u.val(u.find(d, "Edit", id=119))) - stage["pinion_shift"]) <= 0.000051
    )
    u.btn(u.find(d, "Button", "确定"), 1.5)
    assert u.g.IsWindowEnabled(u.main)


def tooth(u, i, j, gear, apply):
    label = f"齿轮 {i}_{j}"
    u.expand()
    u.row(u.getlist(), u.branch(i + j - 1) + ";" + label, True)
    d = u.dialog("几何尺寸为" + label)
    time.sleep(0.6)
    tab = u.find(d, "SysTabControl32", id=107)
    assert u.check(u.find(d, "Button", "变位系数"))
    u.row(tab, "粗加工刀具")
    combo = u.find(d, "ComboBox", id=101)
    assert u.val(combo) == "齿顶圆直径"
    h = next(
        q
        for q in u.windows(d)
        if u.cls(q) == "Edit"
        and u.ctrl(q) == 102
        and u.g.GetParent(q) == u.g.GetParent(combo)
    )
    if apply:
        u.focusfill(h, gear["tip_mm"])
    else:
        assert abs(float(u.val(h)) - gear["tip_mm"]) < 0.00055
    u.row(tab, "轮辐")
    simple = u.find(d, "Button", "简单支撑")
    changed = apply and not u.check(simple)
    if changed:
        u.click(simple, 8, 9)
    assert u.check(simple)
    bore = float(u.val(u.find(d, "Edit", id=109)))
    if not bore > 0:
        raise ValueError("Missing gear hub bore")
    u.btn(u.find(d, "Button", "确定" if apply else "取消"), 0.8)
    if changed:
        confirm(u, "是否改变安装细节为与轴固连")
    assert u.g.IsWindowEnabled(u.main)
    print("tooth", label, gear["tip_mm"], bore, apply, flush=True)
    return bore


def ribbon(u, title):
    u.btn(u.find(u.main, "Button", title, id=102), 0.45)


def worksheet(u, i):
    u.expand()
    u.row(u.getlist(), f"装配根目录;{u.box};Stage{i}", True)
    time.sleep(1)
    combo = u.find(u.main, "ComboBox", id=105)
    assert u.val(combo) == f"齿轮 {i}_1 -> 齿轮 {i}_2"
    return u.find(u.main, "SysListView32", id=101)


def flank(u, i, j, f, apply):
    label = f"齿轮 {i}_{j}"
    combo = u.find(u.main, "ComboBox", id=104)
    if u.val(combo) != label:
        u.select(combo, label)
    assert u.val(combo) == label
    side = {"left": "左", "right": "右"}[f["side"]]
    u.row(u.find(u.main, "SysListView32", id=106), side + "齿面目标齿形", True)
    d = u.dialog("齿侧修正")
    assert u.val(u.find(d, "ComboBox", id=101)) == label + f" - 默认齿 ({side} 齿面)"
    read = {"gear": label, "side": f["side"]}
    for button, title, key in (
        ("齿向", "齿轮齿向修正", "lead"),
        ("渐开线齿形", "齿轮渐开线修正", "profile"),
    ):
        u.btn(u.find(d, "Button", button))
        form = u.dialog(title)
        assert u.val(u.find(form, "ComboBox", id=119)) == "um"
        if key == "profile":
            assert u.check(u.find(form, "Button", "评估极限"))
        for idx, suffix in ((101, "_crown_um"), (102, "_slope_um")):
            k = key + suffix
            h = u.find(form, "Edit", id=idx)
            if apply:
                u.focusfill(h, f[k])
            else:
                read[k] = float(u.val(h))
                if not abs(read[k] - f[k]) <= 0.0051:
                    raise ValueError(f"Flank mismatch {k} {read}")
        if apply:
            u.btn(u.find(form, "Button", "更新图表"))
        u.btn(u.find(form, "Button", "确定" if apply else "取消"))
    u.btn(u.find(d, "Button", "确定" if apply else "取消"), 0.9)
    print("flank", apply, read, flush=True)
    return read


def micro(u, i, stage, apply):
    entries = [
        (j, f) for j, k in enumerate(("pinion", "wheel"), 1) for f in stage[k]["flanks"]
    ]
    if not entries:
        return []
    worksheet(u, i)
    ribbon(u, "建模")
    u.tool("微观几何尺寸")
    time.sleep(1)
    mesh = f"齿轮 {i}_1 -> 齿轮 {i}_2"
    choices = [
        h for h in u.windows(u.main) if u.cls(h) == "ComboBox" and mesh in u.combos(h)
    ]
    (combo,) = choices
    if u.val(combo) != mesh:
        u.select(combo, mesh)
    assert u.val(combo) == mesh
    return [flank(u, i, j, f, apply) for j, f in entries]


def page(u, i, label, file):
    h = u.find(u.main, "SysListView32", id=101)
    u.row(h, label)
    time.sleep(0.65)
    # Only local, generated worksheet files linked from this job's visible browser.
    temp = (c.install() / "TEMP").resolve()
    for q in u.windows(u.main):
        if not u.cls(q).startswith("Web"):
            continue
        for url in u.labels(q, 4)[:5]:
            if not url.startswith("file://"):
                continue
            path = Path(url[7:]).resolve()
            if not path.is_relative_to(temp) or not re.fullmatch(
                r"RxD[\da-fA-F]+\.htm", path.name
            ):
                continue
            if path.stat().st_size > 8 * 1024 * 1024:
                raise ValueError("Oversized worksheet")
            rows = detail.table(path.read_bytes())
            if not rows:
                continue
            c.save(u.v / f"stage{i}-{file}.json", rows)
            return rows
    raise ValueError("Missing local worksheet: " + label)


def rate(u, i, case):
    cycle = u.val(u.find(u.main, "ComboBox", id=101))
    control = u.find(u.main, "ComboBox", id=103)
    if u.val(control) != case or not cycle:
        raise ValueError("Wrong rating case or duty")
    (run,) = [
        h
        for h in u.windows(u.main)
        if u.cls(h) == "Button" and u.ctrl(h) == 104 and u.name(h).strip() == "运行"
    ]
    u.btn(run, 0.75)
    rerun = False
    for _ in range(600):
        if u.g.IsWindowEnabled(u.main):
            break
        for w in u.windows():
            if u.g.IsWindowEnabled(w) and u.name(w) in (
                "错误日志",
                "警告日志",
                "信息",
                "请确认",
            ):
                if (
                    u.name(w) == "请确认"
                    and not rerun
                    and any(
                        u.name(h).splitlines() == ["当前工况已运行", "重新运行？"]
                        for h in u.windows(w)
                        if u.cls(h) == "Static"
                    )
                ):
                    confirm(u, "当前工况已运行")
                    rerun = True
                    break
                raise ValueError("Rating stopped: " + str(u.labels(w, 4)[:45]))
        time.sleep(0.2)
    else:
        raise TimeoutError("Gear rating did not finish")
    data = page(u, i, "校核工况", "case")
    lines = [" ".join(" ".join(r).split()) for r in data]
    if f"工况名称: {case}" not in lines or "标准: ISO 6336:2019" not in lines:
        raise ValueError("Wrong rating case or standard")
    (torque,) = [s for s in lines if s.startswith("扭矩: Nm")]
    if "未定义" in torque:
        raise ValueError("Rating torque missing")
    rows = page(u, i, "    结果", "rating")
    values, warnings = detail.parse_rating(rows, cycle, case, i)
    return {"rows": values, "rating_messages": warnings, "conditions": lines}


def run(u):
    plan = u.spec["detail"]
    stages = plan["stages"]
    if not u.spec.get("existing_detail"):
        u.open_model("source.rnx")
        u.expand()
        for i, s in enumerate(stages, 1):
            convert(u, i, s)
            for j, k in enumerate(("pinion", "wheel"), 1):
                tooth(u, i, j, s[k], True)
        for i, s in enumerate(stages, 1):
            micro(u, i, s, True)
        ribbon(u, "文件")
        u.saveas("assembly.rnx")
        time.sleep(1.8)
        ribbon(u, "文件")
    u.open_model("assembly.rnx")
    reports = []
    for i, s in enumerate(stages, 1):
        bores = [
            tooth(u, i, j, s[k], False) for j, k in enumerate(("pinion", "wheel"), 1)
        ]
        mods = micro(u, i, s, False)
        worksheet(u, i)
        raw = page(u, i, "齿轮几何尺寸", "geometry")
        read = detail.geometry(raw, s, u.params["pairs"][i - 1], i)
        reports.append(
            {"stage": i, "geometry": read, "bores_mm": bores, "flanks": mods}
        )
    if u.spec["rate"]:
        for i, report in enumerate(reports, 1):
            worksheet(u, i)
            report.update(rate(u, i, plan["case_name"]))
    c.save(u.v / "ui.json", {"stages": reports})
    u.close_private()
