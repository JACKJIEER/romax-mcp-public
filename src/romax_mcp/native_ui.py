"""Private worker for one dedicated, newly created Chinese Romax DT process."""

import ctypes as ct
import json
import sys
import time
from pathlib import Path

import win32api as api
import win32con as C
import win32gui as g
import win32process as wp
from comtypes import COMError
from comtypes.client import CreateObject, GetModule

from . import core as c


def wait(fn, seconds=12):
    deadline = time.monotonic() + seconds
    while True:
        try:
            return fn()
        except StopIteration:
            if time.monotonic() >= deadline:
                raise TimeoutError("Expected control or dialog missing") from None
            time.sleep(0.15)


def guard(h):
    if not g.IsWindowVisible(h) or wp.GetWindowThreadProcessId(h)[1] != pid:
        raise RuntimeError("Control not owned by native job")
    return h


def dialog(label):
    return wait(
        lambda: next(
            h for h in windows() if name(h).startswith(label) and g.IsWindowEnabled(h)
        )
    )


def windows(root=None):
    ls = []

    def cb(h, _):
        if wp.GetWindowThreadProcessId(h)[1] == pid and g.IsWindowVisible(h):
            ls.append(h)

    if root:
        g.EnumChildWindows(root, cb, None)
    else:
        g.EnumWindows(cb, None)
    return ls


def name(h):
    return g.GetWindowText(h)


def cls(h):
    try:
        return g.GetClassName(h)
    except g.error as exc:
        # Startup and tooltip windows can disappear between EnumWindows and this read.
        if exc.winerror == 1400:
            return ""
        raise


def show(h):
    print(
        h,
        cls(h),
        g.GetDlgCtrlID(h),
        name(h)[:75],
        g.GetWindowRect(h),
        g.IsWindowEnabled(h),
    )


def post(h, msg, w=0, l=0):
    assert wp.GetWindowThreadProcessId(h)[1] == pid and g.IsWindowVisible(h)
    g.PostMessage(h, msg, w, l)


def items(h, scope=2):
    assert wp.GetWindowThreadProcessId(h)[1] == pid
    b = u.ElementFromHandle(h).FindAll(scope, u.CreateTrueCondition())
    return [b.GetElement(i) for i in range(min(b.Length, 120))]


def click(h, x, y, right=False, dbl=False):
    for msg, w in [
        (512, 0),
        (516 if right else 513, 2 if right else 1),
        (517 if right else 514, 0),
    ] + ([(515, 1), (514, 0)] if dbl else []):
        post(h, msg, w, api.MAKELONG(x, y))
    time.sleep(0.35)


def val(h):
    try:
        return (
            u.ElementFromHandle(h)
            .GetCurrentPattern(10002)
            .QueryInterface(a.IUIAutomationValuePattern)
            .CurrentValue
        )
    except (OSError, ValueError, AttributeError, COMError):
        return name(h)


def ctrl(h):
    return g.GetDlgCtrlID(h)


def check(h):
    return g.SendMessage(guard(h), C.BM_GETCHECK)


def tops():
    for h in windows():
        if cls(h) != "Internet Explorer_Hidden":
            show(h)


def find(root, k=None, n=None, id=None):
    arr = [
        q
        for q in windows(root)
        if (not k or cls(q) == k)
        and (n == None or name(q).startswith(n))
        and (id == None or ctrl(q) == id)
    ]
    assert len(arr) == 1, (k, n, id, arr)
    return arr[0]


def labels(h, scope=2):
    return [e.CurrentName or "" for e in items(h, scope)]


def btn(h, delay=0.42):
    assert g.IsWindowEnabled(h) and cls(h) == "Button"
    post(h, C.BM_CLICK)
    time.sleep(delay)


def row(h, label, dbl=False, right=False):
    if (
        cls(h) == "ListBox"
        and label.startswith("装配根目录;")
        and label not in labels(h)
    ):
        tool("展开所有")
        time.sleep(0.5)
        if label not in labels(h):
            raise RuntimeError(f"Missing {label} after expansion: {labels(h)}")
    e = wait(lambda: next(e for e in items(h, 4) if e.CurrentName == label))
    z = e.CurrentBoundingRectangle
    x, y = g.ScreenToClient(h, ((z.left + z.right) // 2, (z.top + z.bottom) // 2))
    if cls(h) == "ListBox" and not (
        0 <= x < g.GetClientRect(h)[2] and 0 <= y < g.GetClientRect(h)[3]
    ):
        index = [
            item.CurrentName for item in items(h) if item.CurrentControlType == 50007
        ].index(label)
        g.SendMessage(guard(h), C.LB_SETTOPINDEX, max(0, index - 3), 0)
        time.sleep(0.3)
        e = next(e for e in items(h, 4) if e.CurrentName == label)
        z = e.CurrentBoundingRectangle
        x, y = g.ScreenToClient(h, ((z.left + z.right) // 2, (z.top + z.bottom) // 2))
    assert min(x, y) >= 0, (label, x, y)
    click(h, x, y, right=right, dbl=dbl)


def setv(h, value):
    assert (
        wp.GetWindowThreadProcessId(h)[1] == pid
        and g.IsWindowEnabled(h)
        and cls(h) == "Edit"
    )
    g.SendMessage(guard(h), C.WM_SETTEXT, 0, str(value))
    assert val(h) == str(value), (h, val(h), value)


def edit(h, key, value):
    setv(find(h, "Edit", id=key), value)


def button(h, key, dt=0.42):
    btn(find(h, "Button", id=key), dt)


def combos(h):
    assert wp.GetWindowThreadProcessId(h)[1] == pid
    result = []
    for j in range(min(150, g.SendMessage(guard(h), 0x146, 0, 0))):
        size = g.SendMessage(guard(h), 0x149, j, 0)
        if not 0 <= size <= 1024:
            break
        buf = ct.create_unicode_buffer(size + 2)
        ct.windll.user32.SendMessageW(h, 0x148, j, ct.byref(buf))
        result.append(buf.value)
    return result


def select(h, label):
    j = combos(h).index(label)
    g.SendMessage(guard(h), 0x14E, j, 0)
    post(g.GetParent(h), 273, api.MAKELONG(ctrl(h), 1), h)
    time.sleep(0.24)


def invoke(prefix):
    q = wait(
        lambda: next(
            it
            for h in windows()
            if cls(h) == "#32768"
            for it in items(h)
            if it.CurrentName.strip().startswith(prefix) and it.CurrentIsEnabled
        )
    )
    q.GetCurrentPattern(10000).QueryInterface(a.IUIAutomationInvokePattern).Invoke()
    time.sleep(0.55)


def tool(label, arrow=False):
    for h in windows(main):
        if cls(h) != "ToolbarWindow32":
            continue
        for e in items(h):
            if e.CurrentName.strip() == label and e.CurrentIsEnabled:
                b = e.CurrentBoundingRectangle
                click(
                    h,
                    *g.ScreenToClient(
                        h,
                        (
                            b.right - 6 if arrow else b.left + 10,
                            (b.top + b.bottom) // 2,
                        ),
                    ),
                )
                return
    raise RuntimeError(label)


def shaft(i):
    d = dialog("定义齿轮箱中的轴")
    sh = params["shafts"][i - 1]
    assert val(find(d, "ComboBox", id=126)) == "mm"
    for k, val0 in zip(
        [102, 104, 106, 116, 118, 120],
        [
            f"Shaft{i}",
            sum(x[0] for x in sh["sections"]),
            sh["sections"][0][1],
            *spec["origins_mm"][i - 1],
        ],
    ):
        edit(d, k, val0)
    button(d, 123)


def spin(h, s):
    click(h, 15, 10)
    for ch in str(s):
        post(h, C.WM_CHAR, ord(ch))
    time.sleep(0.22)


def makegear(i):
    d = dialog("定义齿轮箱中的齿轮组")
    p = params["pairs"][i - 1]
    helical = find(d, "Button", "斜齿轮")
    if bool(check(helical)) != bool(p["beta_deg"]):
        if p["beta_deg"]:
            btn(helical)
        else:
            spur = next(
                (
                    q
                    for q in windows(d)
                    if cls(q) == "Button" and name(q).startswith("直齿")
                ),
                helical,
            )
            btn(spur)
    assert bool(check(helical)) == bool(p["beta_deg"])
    if p["beta_deg"]:
        btn(find(d, "Button", "左" if p["beta_deg"] < 0 else "右"))
    for k, y in [
        (104, abs(p["beta_deg"])),
        (108, p["mn"]),
        (110, p["alpha_n_deg"]),
        (124, f"Stage{i}"),
    ]:
        if k != 104 or p["beta_deg"]:
            edit(d, k, y)
    start = spec.get("mesh_starts", {}).get(str(i), i)
    for j in [0, 1]:
        sel = find(d, "ComboBox", id=112 + 6 * j)
        if val(sel) != f"Shaft{start + j}":
            select(sel, f"Shaft{start + j}")
        edit(
            d,
            111 + 6 * j,
            round(p["x"] - params["shafts"][start + j - 1]["origin"][0], 6),
        )
        edit(d, 116 + 6 * j, round(p["widths"][j], 6))
        spin(find(d, "CPSub", id=114 + 6 * j), p["teeth"][j])


def saveas(file):
    dest = v / file
    if dest.exists():
        raise FileExistsError(dest)
    tool("保存", True)
    invoke("另存为...")
    d = dialog("另存为")
    ed = find(d, "Edit", id=1001)
    time.sleep(0.75)
    setv(ed, dest)
    time.sleep(0.65)
    assert val(ed) == str(dest)
    button(d, 1)
    for _ in range(90):
        time.sleep(0.2)
        if (
            dest.is_file()
            and dest.stat().st_size
            and g.IsWindowEnabled(main)
            and file in name(main)
        ):
            print("saved", file, dest.stat().st_size)
            return
        for h in windows():
            if cls(h) != "#32770" or not g.IsWindowEnabled(h):
                continue
            if name(h) == "设计信息":
                button(h, 105)
            elif name(h) == "设计修订历史":
                button(h, 7 if any(ctrl(q) == 7 for q in windows(h)) else 104)
    raise RuntimeError("Could not confirm Save As")


def getlist():
    return find(main, "ListBox", id=103)


def branch(i, child=False):
    base = f"装配根目录;{box};Shaft{i} 装配 [Shaft{i}]"
    return base + (f";Shaft{i}" if child else "")


def opensections(i):
    if branch(i, True) not in labels(getlist()):
        expand()
    row(getlist(), branch(i, True), True)
    return dialog(f"/{box}/Shaft{i} 装配/Shaft{i}")


def secdata(d):
    t = labels(find(d, "SysListView32", id=102), 4)
    print(name(find(d, "Static", id=107)), t[10:])
    return t[10:]


def shoulder(d, off):
    btn(find(d, "Button", "添加轴肩"))
    e = dialog("添加轴肩")
    assert check(find(e, "Button", id=102))
    edit(e, 101, off)
    button(e, 110)


def diameter(d, j, num):
    row(find(d, "SysListView32", id=102), str(j))
    btn(find(d, "Button", "编辑轴段"))
    e = dialog("修改轴段" + str(j))
    edit(e, 107, num)
    button(e, 115)


def part(i):
    h = getlist()
    row(h, branch(i))
    row(h, branch(i), right=True)
    invoke("新部件")
    d = dialog("新零件")
    if not check(find(d, "Button", id=108)):
        button(d, 108)
    return d


def newpiece(d, i, label="滚动轴承"):
    q = next(e for e in items(find(d, "SysListView32")) if e.CurrentName == label)
    q.GetCurrentPattern(10010).QueryInterface(
        a.IUIAutomationSelectionItemPattern
    ).Select()
    time.sleep(0.25)
    sel = find(d, "ComboBox", id=103)
    select(sel, f"Shaft{i} 装配")
    assert val(sel) == f"Shaft{i} 装配"
    button(d, 104, 0.75)


TYPES = {
    "radial_ball": "向心球",
    "cylindrical": "圆柱滚子",
    "angular_contact": "角接触球轴承",
    "tapered": "圆锥滚子轴承",
}


def direction(j, apply=False):
    target = setup.get("directions", {}).get(str(j))
    if not target:
        return None
    d = mnt()
    # Rolling Bearing Arrangement > Orientation, DT 2022.1. 1@1 is left, 2@1 right.
    left, right = [find(d, "Button", n, id=k) for n, k in (("1@1", 101), ("2@1", 102))]
    assert g.GetWindowRect(left)[0] < g.GetWindowRect(right)[0]
    h = right if target == "positive" else left
    if apply and not check(h):
        click(h, 10, 9)
    if (check(left), check(right)) != ((0, 1) if target == "positive" else (1, 0)):
        raise ValueError("Axial support direction mismatch")
    return target


def cat(code, dim, manufacturer, kind="radial_ball", reset=False):
    d = dialog("选择滚动轴承")
    if reset:
        button(d, 127, 0.8)
        if not check(find(d, "Button", id=102)):
            button(d, 102)
    h = find(d, "Edit", id=103)
    click(h, 15, 9)
    setv(h, code)
    row(find(d, "ListBox", id=101), manufacturer)
    l = find(d, "SysListView32", id=130)
    time.sleep(1.1)
    for _ in range(40):
        count = g.SendMessage(guard(l), 0x1004)
        if 0 < count < 30 and code in labels(l, 4):
            break
        time.sleep(0.2)
    print(count)
    assert 0 < count < 30
    t = labels(l, 4)
    j = t.index(code)
    print(t[j - 1 : j + 7])
    assert (
        t.count(code) == 1
        and t[j - 1] == manufacturer
        and t[j + 1] == TYPES[kind]
        and t[j + 2] == "1"
        and list(map(float, t[j + 3 : j + 6])) == dim
    )
    row(l, code)
    button(d, 138, 1.2)
    if any(name(h) == "警告日志" and g.IsWindowEnabled(h) for h in windows()):
        e = dialog("警告日志")
        msgs = labels(find(e, "SysListView32"), 4)
        print("catalogue warning", msgs)
        if not (
            kind == "cylindrical"
            and setup.get("allow_legacy_flange")
            and name(find(e, "Static", "错误:")) == "错误: 0"
            and name(find(e, "Static", "警告:")) == "警告: 1"
            and "挡边详细尺寸未定义" in msgs[-1]
            and "旧版" in msgs[-1]
        ):
            raise ValueError(
                "Unexpected or unacknowledged catalogue warning: " + str(msgs)
            )
        warnings.append(msgs[-1])
        button(e, 102, 1.2)
    if any(name(h) == "消息" and g.IsWindowEnabled(h) for h in windows()):
        e = dialog("消息")
        print(labels(find(e, "SysListView32"), 4))
        assert find(e, "Static", "错误: 0") and find(e, "Static", "警告: 0")
        button(e, 102, 1.0)


def mnt():
    return dialog("滚动轴承安装设置")


def tabmount(label):
    row(find(mnt(), "SysTabControl32"), label)


def focusfill(h, txt):
    click(h, 12, 8)
    setv(h, txt)


def install(j):
    i, _code, _dim, off, _manufacturer, bn = bdata[j - 1]
    d = mnt()

    tabmount("总体")

    focusfill(find(d, "Edit", id=101), bn)
    tabmount("内圈安装")
    assert find(d, "Static", f"Shaft{i}")
    direction(j, True)
    h = find(d, "Edit", id=102)
    focusfill(h, off)
    click(find(d, "Button", id=109), 8, 9)
    assert abs(float(val(h)) - off) < 0.00051
    tabmount("外圈预紧")
    target = find(
        d,
        "Button",
        "固定(&F)"
        if j % 2 or roller(j) or str(j) in setup.get("directions", {})
        else "滑动(&S)",
    )
    if not check(target):
        click(target, 8, 9)
    assert check(target) and check(find(d, "Button", id=112))
    tabmount("总体")
    assert val(find(d, "Edit", id=101)) == bn
    tabmount("内圈安装")
    assert abs(float(val(find(d, "Edit", id=102))) - off) < 0.00051
    print(bn, i, off, flush=True)
    click(find(d, "Button", "确定"), 25, 11)
    time.sleep(1.6)
    tops()
    linkshaft(j)


def bearing(j):
    i, code, dim, _off, manufacturer, _bn = bdata[j - 1]
    newpiece(part(i), i)
    cat(
        code,
        dim,
        manufacturer,
        "cylindrical" if roller(j) else "radial_ball",
        reset=bool(spec.get("twin")),
    )
    install(j)


def linkshaft(j):
    i, _code, _dim, off, _manufacturer, _bn = bdata[j - 1]
    connect(i, off)


def connect(i, off):
    if g.IsWindowEnabled(main):
        print("direct", i, off)
        return
    d = dialog("请确认")
    assert find(d, "Static", f"安装部件到轴Shaft{i} @")
    button(d, 6, 0.65)
    e = dialog("轴安装细节性能")
    assert val(find(e, "ComboBox", id=102)).startswith(f"Shaft{i} @")
    assert val(find(e, "ComboBox", id=114)) == "mm"
    assert val(find(e, "ComboBox", id=110)) == "固定"
    focusfill(find(e, "Edit", id=104), off)
    button(e, 111, 0.8)
    assert g.IsWindowEnabled(main)
    print("connected", i, off, flush=True)


def stage(i):
    row(getlist(), f"装配根目录;{box};Stage{i}", True)
    time.sleep(1.05)
    return dialog("齿轮组")


def gearread(i, fix=False):
    d = dialog("齿轮组")
    row(find(d, "SysTabControl32", id=108), "加载设计")

    def numeric(id):
        return next(
            h
            for h in windows(d)
            if cls(h) == "Edit" and ctrl(h) == id and val(h).replace(".", "").isdigit()
        )

    assert any(val(h) == f"Stage{i}" for h in windows(d) if cls(h) == "Edit")
    p = params["pairs"][i - 1]
    alpha = numeric(101)
    beta = numeric(102)
    print(
        i,
        val(alpha),
        val(beta),
        check(find(d, "Button", "左")) if p["beta_deg"] else "spur",
    )
    assert abs(float(val(beta)) - abs(p["beta_deg"])) < 0.001 and (
        not p["beta_deg"] or bool(check(find(d, "Button", "左"))) == (p["beta_deg"] < 0)
    )
    if fix and abs(float(val(alpha)) - p["alpha_n_deg"]) > 0.00051:
        focusfill(alpha, p["alpha_n_deg"])
        row(find(d, "SysTabControl32", id=108), "概念设计")
        return gearread(i, False)
    print("actual alpha:", val(alpha))
    assert abs(float(val(alpha)) - p["alpha_n_deg"]) < 0.00051
    return {
        "stage": i,
        "alpha_deg": float(val(alpha)),
        "helix_deg": float(val(beta)),
        "left": bool(check(find(d, "Button", "左"))) if p["beta_deg"] else None,
    }


def checkmount(j):
    if not any(bdata[j - 1][-1] in item for item in labels(getlist())):
        expand()
    i, code, _dim, off, _manufacturer, bn = bdata[j - 1]
    row(
        getlist(),
        next(
            x
            for x in labels(getlist())
            if x.startswith(branch(i) + ";" + bn + " ") and code in x
        ),
        True,
    )
    time.sleep(1.5)
    d = mnt()
    tabmount("总体")
    expected = TYPES[
        setup.get("changes", {}).get(
            str(j), "cylindrical" if roller(j) else "radial_ball"
        )
    ]
    for _ in range(12):
        details = labels(d, 4)
        if all(value in details for value in (expected, code, _manufacturer)):
            break
        time.sleep(0.2)
    else:
        raise ValueError(f"Catalogue echo mismatch: {details[15:30]}")
    tabmount("内圈安装")
    supported = direction(j)
    z = float(val(find(d, "Edit", id=102)))
    assert find(d, "Static", f"Shaft{i}")
    tabmount("外圈预紧")
    axial = (
        "固定(&F)"
        if j % 2 or roller(j) or str(j) in setup.get("directions", {})
        else "滑动(&S)"
    )
    assert (
        check(find(d, "Button", axial))
        and check(find(d, "Button", id=112))
        and abs(z - off) < 0.00051
    )
    print(j, i, code, z, axial, "OK", flush=True)
    verified.append(
        [j, i, expected, _manufacturer, code, z, axial]
        + ([supported] if supported else [])
    )
    btn(find(d, "Button", "取消"), 0.8)


def active():
    return wait(
        lambda: next(
            h
            for h in windows()
            if h != main
            and cls(h) in ("#32770", "OUIWBDialogTopPane")
            and g.IsWindowEnabled(h)
        )
    )


def advance(h, labels):
    q = next(
        q
        for q in windows(h)
        if cls(q) == "Button" and g.IsWindowEnabled(q) and name(q).startswith(labels)
    )
    btn(q, 0.9)


def wizard():
    tool("新建")
    d = dialog("新设计")
    edit(d, 101, box)
    if check(find(d, "Button", id=107)):
        button(d, 107)
    assert not check(find(d, "Button", id=107))
    button(d, 111, 1.2)
    row(getlist(), "装配根目录", right=True)
    invoke("新部件")
    d = dialog("新零件")
    row(find(d, "SysListView32"), "齿轮箱装配件")
    button(d, 104)
    d = dialog("创建齿轮箱装配件")
    button(d, 103)
    button(d, 106)
    d = dialog("新齿轮箱")
    edit(d, 102, box)
    axes = range(1, len(params["shafts"]) + 1)
    spin(find(d, "CPSub", id=106), len(axes))
    spin(find(d, "CPSub", id=108), len(params["pairs"]))
    button(d, 111, 1)
    d = dialog("新轴")
    time.sleep(0.65)
    table = find(d, "SysListView32")
    for i in axes:
        row(table, "轴 " + str(i))
        button(d, 102, 0.9)
        shaft(i)
    assert all(f"Shaft{i}" in labels(table, 4) for i in axes)
    button(d, 105, 1)
    d = active()
    table = find(d, "SysListView32")
    for i in range(1, len(params["pairs"]) + 1):
        row(table, "齿轮组 " + str(i))
        advance(d, ("定义", "编辑齿轮"))
        makegear(i)
        button(dialog("定义齿轮箱中的齿轮组"), 126, 1)
        if not g.IsWindowEnabled(d):
            raise RuntimeError("Gear wizard warning or centre mismatch")
    advance(d, ("下一个", "下一步"))
    d = active()
    if not any(
        "齿轮箱" in t or "齿轮组" in t
        for t in [name(d), *[name(q) for q in windows(d) if cls(q) == "Static"]]
    ):
        raise RuntimeError("Unexpected wizard completion page")
    advance(d, ("完成", "结束", "确定"))
    time.sleep(1)
    assert any(t == "装配根目录;" + box for t in labels(getlist()))
    saveas("base.rnx")


def sections(i, create=False):
    d = opensections(i)
    sh = params["shafts"][i - 1]
    if create:
        offset = 0
        for length, _ in sh["sections"][:-1]:
            offset += length
            shoulder(d, round(offset, 6))
        for j, (_, diam) in enumerate(sh["sections"], 1):
            if j > 1 and abs(float(secdata(d)[10 * (j - 1) + 4]) - diam) > 0.00051:
                diameter(d, j, diam)
    values = secdata(d)
    assert len(values) == len(sh["sections"]) * 10
    for j, (length, diam) in enumerate(sh["sections"]):
        for k, target in [(3, length), (4, diam), (5, diam)]:
            assert abs(float(values[j * 10 + k]) - target) < 0.00051
    import re

    text = name(find(d, "Static", id=107))
    found = re.search(r"\(([-\d.]+),\s*([-\d.]+),\s*([-\d.]+)\)", text)
    assert found and all(
        abs(float(a) - b) < 0.00051
        for a, b in zip(found.groups(), spec["origins_mm"][i - 1])
    )
    btn(find(d, "Button", "关闭"), 0.8)
    return values


def expand():
    for _ in range(3):
        if all(branch(i, True) in labels(getlist()) for i in range(1, 4)):
            return
        tool("展开所有")
    assert all(branch(i, True) in labels(getlist()) for i in range(1, 4)), labels(
        getlist()
    )


def run():
    print("Creating", box)
    wizard()
    expand()
    for i in range(1, len(params["shafts"]) + 1):
        sections(i, True)
    saveas("shafts.rnx")
    for i in range(1, len(params["pairs"]) + 1):
        d = stage(i)
        gearread(i, True)
        btn(find(d, "Button", "确定"), 1.3)
    for j in range(1, len(bdata) + 1):
        print("Bearing", j)
        bearing(j)
    if spec.get("twin"):
        for i, label, z in spec["ports"]:
            add_port(i, label, z)
        saveas("ports.rnx")
        c.save(v / "duty.json", create_duty())
    else:
        row(getlist(), "装配根目录;" + box, True)
    time.sleep(1)
    saveas("assembly.rnx")
    inspect_saved()


def open_model(filename):
    # Reopen the exact job path. Never select a truncated recent-files entry.
    # After a Save As the title and the active ribbon may refresh asynchronously.
    for _ in range(30):
        if g.IsWindowEnabled(main) and any(
            e.CurrentName.strip() == "打开" and e.CurrentIsEnabled
            for h in windows(main)
            if cls(h) == "ToolbarWindow32"
            for e in items(h)
        ):
            break
        time.sleep(0.35)
    tool("打开")
    invoke("打开...")
    d = dialog("打开一个Romax模型文件")
    ed = find(d, "Edit", id=1148)
    time.sleep(0.75)
    setv(ed, v / filename)
    time.sleep(0.65)
    assert val(ed) == str(v / filename)
    button(d, 1, 2.0)
    for _ in range(100):
        if g.IsWindowEnabled(main) and filename in name(main):
            break
        time.sleep(0.2)
    else:
        raise RuntimeError("File did not reopen: " + name(main))
    time.sleep(1)


def inspect_saved():
    open_model("assembly.rnx")
    expand()
    tree_rows = labels(getlist())
    stages = range(1, len(params["pairs"]) + 1)
    for i in stages:
        start = spec.get("mesh_starts", {}).get(str(i), i)
        for j in (1, 2):
            assert branch(start + j - 1) + f";齿轮 {i}_{j}" in tree_rows
    angles = []
    for i in stages:
        d = stage(i)
        angles.append(gearread(i))
        btn(find(d, "Button", "取消"), 1.0)
    for j in range(1, len(bdata) + 1):
        checkmount(j)
    read = [sections(i) for i in range(1, len(params["shafts"]) + 1)]
    if setup.get("gear_material"):
        for i in (1, 2):
            select_material(i, setup["gear_material"], False)
    if setup.get("shaft_material"):
        for values in read:
            assert all(m == setup["shaft_material"] for m in values[8::10])
    c.save(
        v / "ui.json",
        {
            "tree": tree_rows,
            "angles": angles,
            "sections": read,
            "mounts_checked": len(bdata),
            "bearings": verified,
            "gear_material": setup.get("gear_material"),
            "shaft_material": setup.get("shaft_material"),
            "warnings": warnings,
        },
    )
    close_private()


def close_private():
    time.sleep(1)
    post(main, C.WM_CLOSE)
    for _ in range(40):
        time.sleep(0.2)
        if not g.IsWindow(main):
            return
        for h in windows():
            if cls(h) != "#32770" or not g.IsWindowEnabled(h):
                continue
            msg = " ".join(name(q) for q in windows(h) if cls(q) == "Static")
            print("Exit dialog", name(h), msg)
            # All data has already been saved and reloaded into a private process.
            if "保存" in msg and ("更改" in msg or "修改" in msg or "设计" in msg):
                no = find(h, "Button", "否", id=7)
                btn(no)
                return
            if name(h) != "请稍候":
                raise RuntimeError("Unexpected exit dialog")


def select_material(i, target, apply):
    d = stage(i)
    btn(find(d, "Button", "材料"), 0.75)
    form = dialog("选择齿轮材料")
    if not check(find(form, "Button", id=103)):
        if not apply:
            raise ValueError("Gear materials not linked")
        button(form, 103)
    if apply:
        button(form, 102, 0.8)
        pick = dialog("选择齿轮材料:")
        table = find(pick, "SysListView32", id=101)
        (entry,) = [e for e in items(table) if e.CurrentName == target]
        pattern = entry.GetCurrentPattern(10010).QueryInterface(
            a.IUIAutomationSelectionItemPattern
        )
        pattern.Select()
        time.sleep(0.5)
        assert pattern.CurrentIsSelected
        btn(find(pick, "Button", "选择(", id=108), 0.8)
    for _ in range(16):
        if target in labels(form, 4):
            break
        time.sleep(0.25)
    else:
        raise ValueError(f"Gearset {i} material mismatch: {labels(form, 4)[15:24]}")
    print("gear material", i, target)
    button(form, 106 if apply else 107, 0.6)
    btn(find(d, "Button", "确定" if apply else "取消"), 1.0)


def shaft_material(i, target):
    expand()
    d = opensections(i)
    for j in range(1, len(params["shafts"][i - 1]["sections"]) + 1):
        row(find(d, "SysListView32", id=102), str(j))
        btn(find(d, "Button", "编辑轴段"))
        e = dialog("修改轴段" + str(j))
        select(find(e, "ComboBox", id=102), "Standard:" + target)
        button(e, 115, 0.55)
        assert secdata(d)[10 * (j - 1) + 8] == target
    btn(find(d, "Button", "关闭"), 0.8)


def replace_support(j, kind):
    expand()
    original = setup["original"][j - 1]
    i, code, dim, _off, manufacturer, _bn = bdata[j - 1]
    row(
        getlist(),
        next(
            x
            for x in labels(getlist())
            if x.startswith(branch(i) + ";" + original[-1] + " ")
        ),
        True,
    )
    time.sleep(1.1)
    d = mnt()
    btn(find(d, "Button", "选择...", id=104), 1)
    cat(code, dim, manufacturer, kind, reset=True)
    install(j)


def add_port(i, label, offset):
    expand()
    newpiece(part(i), i, "功率载荷")
    d = dialog("功率载荷")
    assert val(find(d, "ComboBox", id=107)) == "mm"
    focusfill(find(d, "Edit", id=102), label)
    focusfill(find(d, "Edit", id=101), offset)
    button(d, 112, 1.2)
    connect(i, offset)


def create_duty():
    from .duty import Load, configure

    def until(fn, limit=15):
        for _ in range(limit * 10):
            result = fn()
            if result:
                return result
            time.sleep(0.1)
        raise TimeoutError("Duty-cycle control did not appear")

    context = dict(
        globals(),
        title=name,
        log=print,
        wait=until,
        top=lambda k, p: next((h for h in windows() if cls(h) == k and p(h)), None),
        field=lambda d, k, i: next(
            (h for h in windows(d) if cls(h) == k and ctrl(h) == i), None
        ),
    )
    return configure(
        context,
        box,
        Load.model_validate(setup["load"]),
        left=Load.model_validate(setup["left"]) if setup.get("left") else None,
    )


def configure_copy():
    open_model("source.rnx")
    expand()
    nodes = labels(getlist())
    if any(x.endswith((";Driver", ";Driven")) for x in nodes):
        raise ValueError("Configuration source must be unloaded, without ports")
    for i, code, _, _, _, bn in setup["original"]:
        if not any(
            x.startswith(branch(i) + ";" + bn + " ") and code in x for x in nodes
        ):
            raise ValueError(f"Source bearing mismatch: {bn}")
    for i in (1, 2):
        if setup["gear_material"]:
            select_material(i, setup["gear_material"], True)
    for i in (1, 2, 3):
        if setup["shaft_material"]:
            shaft_material(i, setup["shaft_material"])
    for j, kind in setup["changes"].items():
        replace_support(int(j), kind)
    if setup["load"]:
        first, last = setup["port_offsets_mm"]
        add_port(1, "Driver", first)
        add_port(3, "Driven", last)
        duty = create_duty()
        c.save(v / "duty.json", duty)
    saveas("assembly.rnx")
    inspect_saved()


def roller(j):
    return (
        setup.get("changes", {}).get(str(j)) == "cylindrical"
        or bdata[j - 1][1].startswith("NU")
        and bdata[j - 1][1][2:3].isdigit()
    )


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Optimized Python disables UI guards")
    pid = int(sys.argv[1])
    v = Path(sys.argv[2]).resolve()
    params = json.loads((v / "recipe.json").read_text("utf8"))
    spec = json.loads((v / "plan.json").read_text("utf8"))
    setup = spec.get("setup", {})
    warnings = []
    verified = []
    box = spec["name"]
    bdata = spec["bearings"]
    a = GetModule("UIAutomationCore.dll")
    u = CreateObject(a.CUIAutomation, interface=a.IUIAutomation)
    try:
        main = wait(
            lambda: next(
                h
                for h in windows()
                if cls(h) == "TopPane"
                and "Romax DT" in name(h)
                and g.IsWindowEnabled(h)
            ),
            70,
        )
        time.sleep(1.5)
        if spec.get("review"):
            from . import review_ui

            review_ui.run(sys.modules[__name__])
        elif spec.get("housing"):
            from . import housing_ui

            housing_ui.run(sys.modules[__name__])
        elif spec.get("detail"):
            from . import detail_ui

            detail_ui.run(sys.modules[__name__])
        elif sys.argv[3] == "configure":
            configure_copy()
        elif sys.argv[3] == "inspect":
            inspect_saved()
        else:
            run()
    except Exception as error:
        c.save(
            v / "failure.json",
            {"type": type(error).__name__, "reason": str(error)[:1800]},
        )
        tops()
        for h in windows():
            if cls(h) in (
                "#32770",
                "OUIWBDialogTopPane",
                "OUIWBConceptDialogTopPane",
            ) and g.IsWindowEnabled(h):
                for q in windows(h):
                    if cls(q) in ("Button", "Static", "SysListView32", "Edit"):
                        show(q)
                        if cls(q) == "SysListView32" and g.SendMessage(q, 0x1004) < 20:
                            print(labels(q, 4)[:40])
        raise
