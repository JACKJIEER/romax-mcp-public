"""Verified Chinese DT 2022.1 controls on an isolated new import only."""

import time
from math import isclose

from pydantic import Field, PositiveFloat

from .rexs import Spec


class Load(Spec):
    name: str = Field(pattern=r"^[a-zA-Z][a-zA-Z0-9_-]{0,30}$")
    speed_rpm: PositiveFloat
    torque_nm: PositiveFloat
    duration_h: PositiveFloat
    temperature_c: float = Field(gt=-273.15)


def configure(ctx, gearbox, case, *, left=None):
    g, C, api, u, a = map(ctx.get, ("g", "C", "api", "u", "a"))
    main, wait, windows, top, field, post, guard, cls, title, log = map(
        ctx.get,
        (
            "main",
            "wait",
            "windows",
            "top",
            "field",
            "post",
            "guard",
            "cls",
            "title",
            "log",
        ),
    )

    def elements(h, depth=2):
        data = u.ElementFromHandle(guard(h)).FindAll(depth, u.CreateTrueCondition())
        return [data.GetElement(i) for i in range(data.Length)]

    def names(h, depth=2):
        return [el.CurrentName or "" for el in elements(h, depth)]

    def ui(h):
        return (
            u.ElementFromHandle(guard(h))
            .GetCurrentPattern(10002)
            .QueryInterface(a.IUIAutomationValuePattern)
            .CurrentValue
        )

    def handle(parent, kind, key):
        return wait(lambda: field(guard(parent), kind, key), 6)

    def button(parent, key, caption):
        h = handle(parent, "Button", key)
        if not title(h).startswith(caption) or not g.IsWindowEnabled(h):
            raise ValueError("Unexpected or disabled button " + caption)
        post(h, C.BM_CLICK)
        time.sleep(0.4)

    def edit(parent, key, value):
        h = handle(parent, "Edit", key)
        if not g.IsWindowEnabled(h):
            raise RuntimeError("Input disabled")
        text = str(value)
        g.SendMessage(guard(h), C.WM_SETTEXT, 0, text)
        if ui(h) != text:
            raise RuntimeError("Input echo mismatch")

    def row(h, label, double=False):
        matches = [e for e in elements(h, 4) if e.CurrentName == label]
        if len(matches) != 1:
            raise ValueError("Expected one entry: " + label)
        b = matches[0].CurrentBoundingRectangle
        x, y = g.ScreenToClient(h, ((b.left + b.right) // 2, (b.top + b.bottom) // 2))
        _, _, w, height = g.GetClientRect(h)
        if not 0 < x < w or not 0 < y < height:
            raise RuntimeError("Row is off screen")
        seq = [(512, 0), (513, 1), (514, 0)]
        if double:
            seq.extend([(515, 1), (514, 0)])
        for msg, k in seq:
            post(h, msg, k, api.MAKELONG(x, y))
        time.sleep(0.55)

    def dialog(kind, caption):
        return wait(
            lambda: top(kind, lambda h: title(h) == caption and g.IsWindowEnabled(h)),
            10,
        )

    def ensure_unit(parent, key, unit):
        if ui(handle(parent, "ComboBox", key)).strip() != unit:
            raise RuntimeError("Expected display units " + unit)

    log("case requested", gearbox, case.model_dump())
    tree = wait(
        lambda: next(
            (
                h
                for h in windows(main)
                if cls(h) == "ListBox" and "装配根目录;" + gearbox in names(h)
            ),
            None,
        ),
        10,
    )
    row(tree, "装配根目录;" + gearbox, True)
    e = wait(
        lambda: next(
            (
                h
                for h in windows(main)
                if cls(h) == "Button"
                and title(h).startswith("编辑载荷谱")
                and g.IsWindowEnabled(h)
            ),
            None,
        ),
        8,
    )
    post(e, C.BM_CLICK)
    duty = dialog("OUIWBConceptDialogTopPane", "载荷谱编辑器")
    cycles = names(handle(duty, "SysListView32", 101))
    if (
        len(cycles) != 2
        or not cycles[1]
        or len(names(handle(duty, "SysListView32", 112))) != 1
    ):
        raise RuntimeError("Require exactly one empty duty cycle")
    cycle = cycles[1]
    button(duty, 117, "添加工况")
    form = dialog("OUIWBDialogTopPane", "编辑功率流条件")
    ensure_unit(form, 124, "hrs")
    ensure_unit(form, 126, "C")
    edit(form, 102, case.name)
    edit(form, 105, case.duration_h)
    edit(form, 106, case.temperature_c)
    table = handle(form, "SysListView32", 109)
    labels = names(table, 4)
    if labels.count("Driven") != 1 or labels.count("Driver") != 1:
        raise RuntimeError("Power ports missing")
    ports = [("Driver", case)]
    if left is not None:
        if labels.count("DrivenL") != 1 or labels.count("DriverL") != 1:
            raise RuntimeError("Missing left branch ports")
        ports.append(("DriverL", left))
    echoes = []
    for driver, point in ports:
        row(table, driver)
        button(form, 110, "编辑")
        power = dialog("#32770", "功率输入或脱离")
        ensure_unit(power, 123, "rpm")
        ensure_unit(power, 124, "Nm")
        for key in [102, 103, 104]:
            if g.SendMessage(guard(handle(power, "Button", key)), C.BM_GETCHECK):
                raise RuntimeError("Power input already defined")
        button(power, 102, "定义扭矩")
        button(power, 104, "定义轴速")
        edit(power, 105, point.speed_rpm)
        edit(power, 107, point.torque_nm)
        button(power, 118, "确定")
        wait(lambda: not g.IsWindow(power))
        values = names(table, 4)
        pos = values.index(driver)
        actual = values[pos + 1 : pos + 4]
        log("driver displayed", actual, cycle)
        if (
            len(actual) != 3
            or not isclose(float(actual[0]), point.speed_rpm, abs_tol=0.50001)
            or not isclose(float(actual[1]), point.torque_nm, abs_tol=5.1e-7)
        ):
            raise RuntimeError("Driver echo mismatch")
        if float(actual[0]) <= 0 or float(actual[1]) <= 0:
            raise RuntimeError("Display resolution insufficient")
        echoes.append(actual)
    for key, expected in [(105, case.duration_h), (106, case.temperature_c)]:
        if not isclose(float(ui(handle(form, "Edit", key))), expected):
            raise RuntimeError("Duration or temperature changed")
    button(form, 119, "确定")
    wait(lambda: not g.IsWindow(form))
    if case.name not in names(handle(duty, "SysListView32", 112)):
        raise RuntimeError("New load case absent")
    button(duty, 128, "关闭")
    wait(lambda: not g.IsWindow(duty) and g.IsWindowEnabled(main))
    return {
        "cycle": cycle,
        "case": case.model_dump(),
        "driver_display_rpm_nm_kw": echoes[0],
        **(
            {"left": left.model_dump(), "left_display_rpm_nm_kw": echoes[1]}
            if left
            else {}
        ),
    }
