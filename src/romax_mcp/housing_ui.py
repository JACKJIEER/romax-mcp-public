"""Private Chinese DT 2022.1 housing import, reduction and static recovery."""

import re
import time

from . import core as c
from . import housing


def active(u, titles, seconds=60):
    def get():
        for h in u.windows():
            if u.g.IsWindowEnabled(h) and any(u.name(h).startswith(x) for x in titles):
                return h
        raise StopIteration

    return u.wait(get, seconds)


def ribbon(u, text):
    u.btn(
        next(
            h for h in u.windows(u.main) if u.cls(h) == "Button" and text in u.name(h)
        ),
        0.6,
    )


def press(u, d, text, delay=0.7):
    u.btn(u.find(d, "Button", text), delay)


def decline(u, d, fragment):
    msg = " ".join(u.name(q) for q in u.windows(d) if u.cls(q) == "Static")
    print("prompt", msg)
    if fragment not in msg:
        raise ValueError("Unexpected dialog: " + msg)
    u.click(u.find(d, "Button", "否", id=7), 25, 10)


def message(u, step, keyword):
    d = active(u, ["消息"], 145)
    time.sleep(0.5)
    lines = u.labels(d, 4)
    print(step, lines[:26])
    c.save(u.v / (step + ".json"), lines)
    if (
        "错误: 0" not in lines
        or "警告: 0" not in lines
        or not any(keyword in x for x in lines)
    ):
        raise ValueError(f"{step} not clean: {lines[:16]}")
    press(u, d, "关闭", 1)
    return lines


def align(u, offsets):
    applied = {}
    for key, offset in sorted(offsets.items()):
        u.expand()
        i = (int(key[1]) + 1) // 2
        (path,) = [
            s
            for s in u.labels(u.getlist())
            if s.startswith(u.branch(i) + ";" + key + "_")
        ]
        u.row(u.getlist(), path, True)
        d = u.mnt()
        u.tabmount("内圈安装")
        assert u.find(d, "Static", f"Shaft{i}")
        field = u.find(d, "Edit", id=102)
        original = float(u.val(field))
        u.focusfill(field, offset)
        u.tabmount("总体")
        u.tabmount("内圈安装")
        actual = float(u.val(u.find(d, "Edit", id=102)))
        assert abs(actual - offset) < 0.00051
        applied[key] = dict(original_mm=original, read_mm=actual)
        print("offset", key, original, actual)
        press(u, d, "确定", 1.35)
    return applied


def create(u):
    u.expand()
    nodes = u.labels(u.getlist())
    if any(";箱体" in s for s in nodes):
        raise ValueError("Source already has a housing")
    print("source", nodes)
    u.row(u.getlist(), "装配根目录;" + u.box)
    ribbon(u, "建模")
    u.tool("动力总成", True)
    u.row(u.find(u.dialog("Popout"), "SysListView32"), "箱体")
    decline(u, u.dialog("请确认"), "目录")
    d = u.dialog("创建刚度数据")
    u.focusfill(u.find(d, "Edit", id=105), "Housing07")
    names = []
    count = len(housing.read(u.v / "map.json"))
    if count not in (6, 12):
        raise ValueError("Expected 6 or 12 seats")
    for _ in range(count):
        table = u.find(d, "SysListView32", id=106)
        options = u.labels(table, 4)
        print("supports", options[:18])
        label = next(x for x in options if re.match(r"B([1-9]|1[012])_", x))
        names.append(label)
        u.row(table, label)
        press(u, d, ">>", 0.45)
    if {x.split("_")[0] for x in names} != {f"B{i}" for i in range(1, count + 1)}:
        raise ValueError("Unexpected bearing set")
    u.row(u.find(d, "SysTabControl32"), "细节")
    time.sleep(0.65)
    details = u.labels(d, 4)
    if count == 12:
        from .review_ui import tables

        rows = u.wait(
            lambda: next(t for t in tables(u, d) if any("节点 12" in row for row in t))
        )
        if len(rows) != count + 1 or any(
            row[0] != f"节点 {i}" for i, row in enumerate(rows[1:], 1)
        ):
            raise ValueError("Unexpected support table")
        c.save(u.v / "support_rows.json", rows)
        details = [value for row in rows for value in row]
    c.save(u.v / "supports.json", details)
    press(u, d, "确定", 1.2)
    return names


def connect(u, mapping):
    u.tool("FE", True)
    u.invoke("导入和定位")
    d = u.dialog("导入FE数据")
    time.sleep(0.65)
    u.edit(d, 1148, u.v / "Housing.dat")
    u.button(d, 1)
    d = active(u, ["为有限元文件设置单位", "消息", "设置有限元文件单位", "有限元文件"])
    if "单位" not in u.name(d):
        raise ValueError("Unit selection missing: " + u.name(d))
    unit = u.find(d, "ComboBox", id=102)
    u.select(unit, "MPA (mm, N, tonne, K)")
    assert u.val(unit) == "MPA (mm, N, tonne, K)"
    press(u, d, "确定")
    message(u, "import", "Checking Material")
    decline(u, u.dialog("刚度数据名称"), "Housing07")
    d = u.dialog("定位FE数据")
    # DT ignores imported SPC sets until selected. Validate zero motion again in CSV.
    constraints = u.find(d, "ListBox", id=110)
    assert u.g.SendMessage(u.guard(constraints), u.C.LB_GETCOUNT) == 1
    u.click(constraints, 6, 6)
    press(u, d, "确定")
    d = u.dialog("节点连接")
    table = u.find(d, "SysListView32")
    node = u.find(d, "ComboBox", id=102)
    details = u.labels(d, 4)
    print("connections", details[:65])
    c.save(u.v / "connections.json", details)
    coords = [s for s in u.labels(table, 4) if s.startswith("(")]
    assert len(coords) == len(mapping) and len(mapping) in (6, 12)
    geometry = housing.read(u.v / "housing.json")
    supports = housing.read(u.v / "supports.json")
    connected = {}
    for i, xyz in enumerate(coords, 1):
        u.row(table, str(i))
        ref = int(u.val(node))
        (key,) = [k for k, m in mapping.items() if m["node"] == ref]
        pos = [float(z) for z in xyz.strip("()").split(",")]
        if (
            len(pos) != 3
            or max(abs(a - b) for a, b in zip(pos, mapping[key]["position"])) > 0.0006
        ):
            raise ValueError("Bearing misaligned: " + key)
        block = supports[
            supports.index(f"节点 {i}") : supports.index(f"节点 {i + 1}")
            if i < len(coords)
            else None
        ]
        j = block.index(xyz)
        values = [
            float(s) for s in block[j + 1 : j + 8] if re.fullmatch(r"\d+\.\d+", s)
        ]
        diameter = values[0]
        if abs(diameter - geometry["seats"][key]["diameter_mm"]) > 0.01:
            raise ValueError(f"Seat diameter mismatch at {key}")
        if u.spec.get("twin"):
            label = u.spec["seat_names"][key]
            expected = next(b for b in u.spec["bearings"] if b[-1] == label)
            if len(values) != 2 or abs(values[1] - expected[2][2]) > 0.01:
                raise ValueError(f"Bearing width mismatch at {key}")
        connected[key] = dict(
            romax_node=i, fe_node=ref, xyz_dt_mm=pos, diameter_mm=diameter
        )
    if len(connected) != len(mapping):
        raise ValueError("Duplicate interface")
    press(u, d, "确定", 1.5)
    u.tool("FE", True)
    u.invoke("缩聚有限元模型")
    lines = message(u, "condensation", "缩聚分析完成")
    assert f"缩聚节点数目 : {len(mapping)}" in lines and "静态缩聚" in lines
    return connected


def scale(u, d, group, kind):
    u.row(u.find(d, "ListBox", id=101), group)
    u.row(u.find(d, "SysListView32", id=102), kind)
    press(u, d, "编辑量表")
    q = u.dialog("结果设置")
    assert u.check(u.find(q, "Button", id=110))
    unit = u.name(u.find(q, "Static", id=111))
    val = float(u.val(u.find(q, "Edit", id=104)))
    assert val > 0 and unit in (("um", "mm") if group == "位移" else ("MPa",))
    press(u, q, "取消")
    return dict(field=kind, display_max=val, unit=unit)


def solve(u):
    target = f"装配根目录;{u.box};箱体 [Housing07]"
    ribbon(u, "建模")
    u.row(u.getlist(), target, True)
    time.sleep(1.2)
    ribbon(u, "分析")
    u.tool("FE", True)
    u.invoke("有限元模型静态变形")
    d = active(u, ["静态偏移分析"], 40)
    assert u.check(u.find(d, "Button", id=113))
    assert u.g.SendMessage(u.guard(u.find(d, "ListBox", id=115)), u.C.LB_GETCOUNT) == 1
    press(u, d, "选择全部")
    press(u, d, "求解")
    lines = message(u, "solve", "静态挠度分析")
    case = u.val(u.find(d, "ComboBox", id=106))
    assert case and any(
        "静态挠度分析" in x and case in x and "完整" in x for x in lines
    )
    stress = scale(u, d, "应力", "冯米塞斯")
    disp = scale(u, d, "位移", "位移幅度")
    press(u, d, "导出为CSV")
    save = u.dialog("Export")
    time.sleep(0.55)
    dest = u.v / "displacement.csv"
    assert not dest.exists()
    u.edit(save, 1001, dest)
    u.button(save, 1, 1.5)
    active(u, ["静态偏移分析"])
    # The dialog can return before DT finishes writing large displacement files.
    deadline = time.monotonic() + 30
    last = 0
    while time.monotonic() < deadline:
        size = dest.stat().st_size if dest.is_file() else 0
        if size and size == last:
            break
        last = size
        time.sleep(0.5)
    else:
        raise TimeoutError("DT displacement CSV did not finish exporting")
    press(u, d, "关闭")
    if u.spec.get("twin") and case != u.spec["case"]:
        raise ValueError(f"Expected {u.spec['case']}, got {case}")
    return dict(case=case, stress_scale=stress, displacement_scale=disp)


def run(u):
    mapping = housing.read(u.v / "map.json")
    u.open_model("source.rnx")
    applied = align(u, u.spec.get("offsets_mm", {}))
    supports = create(u)
    links = connect(u, mapping)
    ribbon(u, "文件")
    u.saveas("assembly.rnx")
    time.sleep(1.8)
    ribbon(u, "文件")
    u.open_model("assembly.rnx")
    result = solve(u)
    c.save(
        u.v / "ui.json",
        dict(
            reopened=True,
            offsets=applied,
            supports=supports,
            connections=links,
            **result,
        ),
    )
    u.close_private()
