"""Edit only the selected native case on a private DT working copy."""

import time
from math import isclose

from . import core as c
from . import detail_ui, housing_ui, review_ui


def verify(value, target, tolerance, label):
    if not isclose(float(value), target, abs_tol=tolerance, rel_tol=0):
        raise ValueError(f"{label} expected {target}, read {value}")


def duty(u, write):
    pt = u.spec["point"]
    case = u.spec["case"]
    drivers = {"Driver": (pt["right_rpm"], pt["right_nm"])}
    if u.spec["twin"]:
        drivers["DriverL"] = (pt["left_rpm"], pt["left_nm"])
    u.row(u.getlist(), "装配根目录;" + u.box, True)
    time.sleep(0.9)
    button = u.wait(
        lambda: next(
            q
            for q in u.windows(u.main)
            if u.cls(q) == "Button"
            and u.name(q).startswith("编辑载荷谱")
            and u.g.IsWindowEnabled(q)
        )
    )
    u.btn(button, 1)
    d = u.dialog("载荷谱编辑器")
    cases = u.find(d, "SysListView32", id=112)
    if len(u.labels(cases)) != 2 or case not in u.labels(cases):
        raise ValueError("Require one matching native case")
    u.row(cases, case)
    u.button(d, 118, 0.8)
    f = u.dialog("编辑功率流条件")
    if u.val(u.find(f, "Edit", id=102)) != case or [
        u.val(u.find(f, "ComboBox", id=i)) for i in (124, 126)
    ] != ["hrs", "C"]:
        raise ValueError("Wrong duty or units")
    table = u.find(f, "SysListView32", id=109)
    if write:
        for label, (rpm, torque) in drivers.items():
            u.row(table, label)
            u.button(f, 110, 0.8)
            power = u.dialog("功率输入或脱离")
            if [u.check(u.find(power, "Button", id=i)) for i in (102, 103, 104)] != [
                1,
                0,
                1,
            ] or [u.val(u.find(power, "ComboBox", id=i)) for i in (123, 124)] != [
                "rpm",
                "Nm",
            ]:
                raise ValueError("Expected torque and speed controlled drive")
            u.edit(power, 105, rpm)
            u.edit(power, 107, torque)
            u.button(power, 118, 0.65)
        u.edit(f, 105, pt["duration_h"])
        u.edit(f, 106, pt["temperature_c"])
    echo = {}
    for k, (rpm, torque) in drivers.items():
        labels = u.labels(table, 4)
        if labels.count(k) != 1:
            raise ValueError("Driver identity mismatch")
        idx = labels.index(k)
        speed, moment = labels[idx + 1 : idx + 3]
        verify(speed, rpm, 0.500001, k + " rpm")
        verify(moment, torque, 0.00000051, k + " Nm")
        echo[k] = [speed, moment]
    for i, key, tol in [(105, "duration_h", 0.000051), (106, "temperature_c", 0.00051)]:
        raw = u.val(u.find(f, "Edit", id=i))
        verify(raw, pt[key], tol, key)
        echo[key] = raw
    u.button(f, 119 if write else 120, 0.75)
    u.button(u.dialog("载荷谱编辑器"), 128, 0.95)
    if not u.g.IsWindowEnabled(u.main):
        raise ValueError("Unexpected loadcase confirmation")
    return echo


def run(u):
    duty(u, True)
    time.sleep(1.0)
    try:
        u.saveas("loaded.rnx")
    except RuntimeError as exc:
        if (
            str(exc) != "Could not confirm Save As"
            or (u.v / "loaded.rnx").exists()
            or not u.g.IsWindowEnabled(u.main)
            or "source.rnx" not in u.name(u.main)
        ):
            raise
        time.sleep(1)
        u.saveas("loaded.rnx")
    time.sleep(1.2)
    u.open_model("loaded.rnx")
    c.save(u.v / "echo.json", duty(u, False))
    if u.spec["twin"]:
        c.save(u.v / "fe.json", housing_ui.solve(u))
    else:
        review_ui.shafts(u)
        reports = []
        for i in (1, 2):
            detail_ui.worksheet(u, i)
            reports.append(detail_ui.rate(u, i, u.spec["case"]))
        c.save(u.v / "ratings.json", reports)
