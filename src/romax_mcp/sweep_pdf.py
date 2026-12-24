"""Chinese multi-case output. Each section carries its own model digest."""

from pathlib import Path

from . import core as c
from . import housing, review
from .review_pdf import H, Report, amber, batches, fmt, light, muted, navy, teal


def projection(path, coords, values, upper):
    """Orthographic maximum along CAD Z. Preserve empty pixels and original extrema."""
    import numpy as np
    from PIL import Image

    axes, indices = [], []
    for col in (0, 1):
        a, idx = np.unique(coords[:, col], return_inverse=True)
        axes.append(a)
        indices.append(idx)
    w, h = map(len, axes)
    if (
        w * h > 4000000
        or not np.isfinite(values).all()
        or min(values) < 0
        or upper <= 0
    ):
        raise ValueError("Invalid contour")
    field = np.full((h, w), -1.0)
    np.maximum.at(field, (h - 1 - indices[1], indices[0]), values)
    palette = np.array(
        [
            [27, 53, 108],
            [22, 116, 166],
            [17, 172, 166],
            [147, 210, 126],
            [255, 204, 77],
            [231, 93, 50],
            [161, 22, 55],
        ]
    )
    norm = field / upper
    rgb = np.stack(
        [np.interp(norm, np.linspace(0, 1, len(palette)), col) for col in palette.T],
        axis=-1,
    ).astype("uint8")
    rgb[field < 0] = 255
    Image.fromarray(rgb).resize((w * 5, h * 5), Image.Resampling.NEAREST).save(path)
    return w / h, palette


class Multi(Report):
    def branch(self, study):
        req = study["request"]
        pts = study["points"]
        for part in batches(pts, 6):
            self.start(
                "01   /   支路",
                "单侧传动件  ·  工况对照",
                "读取各点独立 RNX 副本。齿轮按 ISO 6336:2019 评级，轴采用三维静力结果和修正 Goodman 估算。",
            )
            self.rect(39, 130, 517, 65, light)
            self.text(52, 154, "所列支路项目", 10, muted)
            self.text(
                52,
                181,
                study["decision"],
                15,
                amber if study["decision"] != "合格" else teal,
                True,
            )
            self.text(
                210, 155, "各工况分别评级，安全系数按未舍入值判定。", 10, navy, True
            )
            self.text(210, 178, "工况时长不能代替整机变幅疲劳谱。", 9, muted)
            self.heading(232, "输入与两级评级回读")
            self.grid(
                248,
                ["工况", "r/min", "N·m", "时长 h", "温度 °C", "二级小轮 N·m"],
                [
                    [
                        p["inputs"]["name"],
                        fmt(p["inputs"]["speed_rpm"], 1),
                        fmt(p["inputs"]["torque_nm"], 5),
                        fmt(p["inputs"]["duration_h"]),
                        fmt(p["inputs"]["temperature_c"], 1),
                        fmt(p["conditions"][1]["torque_nm"][0], 4),
                    ]
                    for p in part
                ],
                [1.4, 1, 1, 1, 1, 1.4],
                23,
            )
            self.heading(452, "各工况最小安全系数与最大挠度")
            self.grid(
                468,
                ["工况", "齿根 SF", "齿面 SH", "轴静强度", "轴疲劳", "挠度 μm"],
                [
                    [
                        p["inputs"]["name"],
                        fmt(min(g["bending_safety"] for g in p["gears"]), 4),
                        fmt(min(g["contact_safety"] for g in p["gears"]), 4),
                        *[
                            fmt(
                                min(
                                    (s[k] for s in p["shafts"] if s[k] is not None),
                                    default=None,
                                ),
                                5,
                            )
                            for k in ("static_sf", "fatigue_sf")
                        ],
                        fmt(max(s["deflection_um"] for s in p["shafts"])),
                    ]
                    for p in part
                ],
                [1.5, 1, 1, 1.1, 1.1, 1],
                23,
            )
            self.note(
                678,
                [
                    f"齿轮判据    SF ≥ {fmt(req['min_bending'])}，SH ≥ {fmt(req['min_contact'])}。横线表示参数缺失。",
                    "表中二级扭矩按小轮坐标保留符号。负值可能来自外啮合反向，不能单独据此判断再生制动。",
                    "确认旋向、支承和材料一致后，单支路可用于映射不同支路。单根输入轴只取对应电机的转矩。",
                    "轴和齿轮结果只属于本节模型。双电机箱体工况另列，不能共用安全系数。",
                ],
            )
        for group in batches(pts, 4):
            self.start(
                "02   /   齿轮",
                "齿根弯曲与齿面接触",
                "应力单位为 MPa。第一列表示独立求解工况，齿轮编号为级号和轮序号。",
            )
            self.grid(
                140,
                ["工况", "齿轮", "弯曲", "SF", "判定", "接触", "SH", "判定"],
                [
                    [
                        p["inputs"]["name"],
                        g["gear"].split()[-1],
                        fmt(g["bending_mpa"], 2),
                        fmt(g["bending_safety"], 4),
                        g["sf_check"],
                        fmt(g["contact_mpa"], 2),
                        fmt(g["contact_safety"], 4),
                        g["sh_check"],
                    ]
                    for p in group
                    for g in p["gears"]
                ],
                [1.55, 1, 1, 1, 1, 1, 1, 1],
                24,
            )
            self.heading(594, "全部工况中，各齿轮的控制点")
            self.grid(
                612,
                ["齿轮", "最低 SF 工况", "最低 SF", "最低 SH 工况", "最低 SH"],
                [
                    [
                        g["gear"],
                        a["point"],
                        fmt(a["value"], 4),
                        b["point"],
                        fmt(b["value"], 4),
                    ]
                    for g in pts[0]["gears"]
                    for key in [study["governing"]["gear_" + g["gear"]]]
                    for a, b in [(key["bending_safety"], key["contact_safety"])]
                ],
                [1.1, 1.5, 1, 1.5, 1],
                23,
            )
            self.note(
                759,
                [
                    "齿轮强度由原生评级表读取。校核前必须确认寿命要求、精度、润滑和载荷系数。"
                ],
            )
            self.start(
                "03   /   轴系",
                "三轴应力、挠度与疲劳",
                "名义等效应力与最小疲劳系数分别取极值。位置为各自轴原点起算的疲劳控制截面坐标。",
            )
            self.grid(
                135,
                [
                    "工况",
                    "轴",
                    "应力 MPa",
                    "挠度 μm",
                    "静系数",
                    "疲劳系数",
                    "位置 mm",
                    "疲劳判定",
                ],
                [
                    [
                        p["inputs"]["name"],
                        s["shaft"],
                        fmt(s["peak"]["vm_mpa"]),
                        fmt(s["deflection_um"]),
                        fmt(s["static_sf"], 4),
                        fmt(s["fatigue_sf"], 5),
                        fmt(s["fatigue_station_mm"], 2),
                        s["checks"]["fatigue"],
                    ]
                    for p in group
                    for s in p["shafts"]
                ],
                [1.6, 0.5, 1.1, 1, 1.05, 1.2, 1, 1.1],
                23,
            )
            self.heading(475, "材料与阈值")
            for i, r in enumerate(req["limits"], 1):
                m = r["material"]
                y = 501 + 56 * (i - 1)
                desc = (
                    f"{m['name']}   Sy / Su / Se = {m['yield_mpa']:g} / {m['ultimate_mpa']:g} / {m['endurance_mpa']:g} MPa   Kf / Ktb / Kta / Ktt = {m['kf_bending']:g} / {m['kt_bending']:g} / {m['kt_axial']:g} / {m['kt_torsion']:g}"
                    if m
                    else "未提供材料"
                )
                self.text(39, y, f"轴 {i}    " + desc, 9, navy, True, width=515)
                self.text(
                    39,
                    y + 19,
                    f"静系数 ≥ {fmt(r['min_static'])}      疲劳系数 ≥ {fmt(r['min_fatigue'])}      挠度 ≤ {fmt(r['max_deflection_um'])} μm",
                    9,
                    muted,
                )
            self.note(
                692,
                [
                    "名义等效应力按弯曲与轴向应力绝对值之和及扭剪应力计算，挠度相对于两支承位移连线。",
                    "假定旋转弯曲全反复、扭转和轴向载荷稳定。材料、缺口、压配及实际循环仍需复核。",
                    "本表不覆盖静止载荷、冲击和载荷顺序效应。缺少材料时安全系数留空。",
                ],
            )
            controlling = []
            for point in group:
                for shaft in (1, 2, 3):
                    m = min(
                        (m for m in point["margins"] if m["shaft"] == shaft),
                        key=lambda m: m["margin_pct"],
                        default=None,
                    )
                    if m:
                        controlling.append((point["inputs"]["name"], m))
            if controlling:
                self.start(
                    "03   /   轴系",
                    "疲劳裕量与控制截面",
                    "每根轴列出本工况裕量最小的截面。L 和 R 对应节点左、右侧。应力和修正疲劳极限 Se 的单位为 MPa。",
                )
                self.grid(
                    136,
                    [
                        "工况",
                        "轴",
                        "位置 mm",
                        "疲劳系数",
                        "目标",
                        "裕量 %",
                        "Se",
                        "所需 Se",
                    ],
                    [
                        [
                            name,
                            m["shaft"],
                            fmt(m["z_mm"], 2) + " " + m["side"],
                            fmt(m["fatigue_sf"], 5),
                            fmt(m["minimum"], 2),
                            fmt(m["margin_pct"], 3),
                            fmt(m["se_mpa"], 1),
                            fmt(m["required_se_mpa"], 3),
                        ]
                        for name, m in controlling
                    ],
                    [1.5, 0.5, 1.2, 1.2, 0.8, 1.1, 0.8, 1.1],
                    24,
                )
                name, m = min(controlling, key=lambda x: x[1]["margin_pct"])
                self.heading(488, "本页最小裕量的手算对照")
                self.note(
                    517,
                    [
                        f"{name}    轴 {m['shaft']}，节点 {m['node']} {m['side']}，轴向位置 {m['z_mm']:.3f} mm。裕量按实际系数除以目标再减 1 计算。",
                        f"交变应力 σa = Kf × |弯曲应力| = {m['alternating_mpa']:.4f} MPa。",
                        f"等效平均应力 σm 由轴向正应力与扭转剪应力合成，为 {m['mean_mpa']:.4f} MPa。",
                        f"Goodman 系数 n = 1 / (σa / Se + σm / Su) = {m['fatigue_sf']:.5f}，裕量为 {m['margin_pct']:.3f}%。",
                    ],
                )
                self.heading(630, "如何使用所需 Se")
                self.note(
                    658,
                    [
                        "固定名义应力、抗拉强度和缺口系数，反求 Se = σa / (1 / 目标系数 − σm / Su)。",
                        "分母非正时留空。该列用于评估参数敏感性，不能代替材料试验或直接作为选材依据。",
                        "表内仅列出有材料、目标值和有效结果的轴。各节点两侧的明细见 branch/margins.csv。",
                        "应结合轴肩圆角、配合、公差、热处理与载荷谱复核裕量较小的截面。",
                    ],
                )
        notices = {}
        for p in pts:
            for w in p["warnings"]:
                # DT also exports UI button captions in some bearing status rows.
                if not w.endswith(" 确定 确定 警告 确定"):
                    notices.setdefault(w, []).append(p["inputs"]["name"])
        lines = []
        for msg, cases in notices.items():
            lines.append("、".join(cases))
            lines.extend(msg[k : k + 52] for k in range(0, len(msg), 52))
            lines.append("")
        for group in batches(lines or ["未记录到警告。"], 30):
            self.start(
                "04   /   追溯",
                "原生警告与数据来源",
                "相同提示按工况合并。保留原生记录中的工程工况名，行首列出本次试算编号。",
            )
            self.note(147, group)
            self.heading(714, "工作区作业")
            self.note(
                739,
                [
                    study["folder"],
                    "各 point 目录含 loaded.rnx、节点表、两级评级与校核条件，模型指纹见 data.json。",
                ],
            )

    def fields(self, study):
        import numpy as np

        pts = study["points"]
        req = study["request"]
        dmax = max(p["max_um"] for p in pts)
        vmax = max(p["centroid"]["max_mpa"] for p in pts)
        base = pts[0]["folder"]
        mat = review.read(c.source(base + "/analysis.json", ".json"))
        for group in batches(pts, 8):
            self.start(
                "05   /   共箱",
                "双电机共箱  ·  静态变形",
                "各点使用同一柔性箱体的独立副本，左右电机分别定义转速与扭矩。负扭矩表示与正转方向相反。",
            )
            self.heading(146, "两侧输入与全场峰值")
            self.grid(
                166,
                [
                    "工况",
                    "右 / 左 r/min",
                    "右 / 左 N·m",
                    "温度 °C",
                    "位移 μm",
                    "质心 MPa",
                ],
                [
                    [
                        p["inputs"]["name"],
                        f"{i['right_rpm']:g} / {i['left_rpm']:g}",
                        f"{i['right_nm']:g} / {i['left_nm']:g}",
                        fmt(i["temperature_c"], 1),
                        fmt(p["max_um"]),
                        fmt(p["centroid"]["max_mpa"]),
                    ]
                    for p in group
                    for i in [p["inputs"]]
                ],
                [1.3, 1.65, 1.85, 1, 1, 1.1],
                25,
            )
            self.heading(435, "控制工况与筛查限值")
            self.grid(
                453,
                ["项目", "控制工况", "全组最大", "限值", "对照"],
                [
                    [
                        name,
                        a["point"],
                        fmt(a["value"]),
                        fmt(limit),
                        review.judge(a["value"], limit, False),
                    ]
                    for k, name, limit in [
                        ("max_um", "位移 μm", req["max_displacement_um"]),
                        ("max_mpa", "质心应力 MPa", req["max_centroid_mpa"]),
                    ]
                    for a in [study["governing"][k]]
                ],
                [1.4, 1.4, 1, 1, 1],
                25,
            )
            self.heading(582, "计算边界")
            self.note(
                609,
                [
                    f"网格边长 {mat['mesh_mm']:g} mm，弹性模量 {mat['young_mpa'] / 1000:g} GPa，泊松比 {mat['poisson']:g}。壳体共节点，轴承座刚性连接。",
                    f"共 {len(mat['mounts'])} 个安装孔固定平移。未模拟真实支架、接触和螺栓预紧，局部峰值未做网格收敛验证。",
                    "由 DT 导出的位移计算八节点单元质心等效应力。原生图例和质心应力统计口径不同。",
                    "本节按已有箱体模型单独计算。没有通过本节工况重新评价单支路的齿轮或轴承寿命。",
                    "缺少限值或安装边界时保留待确认。最大值只覆盖本次提供的工况。",
                    study["folder"],
                ],
            )
        for group in batches(pts, 6):
            self.start(
                "05   /   共箱",
                "六轴支承中心连线倾斜",
                "以 DT 全局 Z 正向为统一方向，按每根轴两个轴承座中心的相对横向位移计算小角度倾斜，单位 mrad。",
            )
            self.heading(145, "支承中心连线倾斜量")
            self.grid(
                162,
                ["工况", "右输入", "右中间", "右输出", "左输入", "左中间", "左输出"],
                [
                    [
                        p["inputs"]["name"],
                        *[fmt(r["slope_mrad"], 5) for r in p["lines"]],
                    ]
                    for p in group
                ],
                [1.55, 1, 1, 1, 1, 1, 1],
                24,
            )
            self.heading(380, "各级两根轴的相对倾斜量")
            self.grid(
                398,
                ["工况", "右一级", "右二级", "左一级", "左二级"],
                [
                    [
                        p["inputs"]["name"],
                        *[fmt(r["relative_mrad"], 5) for r in p["pairs"]],
                    ]
                    for p in group
                ],
                [1.5, 1, 1, 1, 1],
                24,
            )
            worst = max(
                (row for p in pts for row in p["pairs"]),
                key=lambda r: r["relative_mrad"],
            )
            side = "右" if worst["side"] == "R" else "左"
            self.heading(613, "全部工况中，相对倾斜量最大的支承组合")
            self.note(
                639,
                [
                    f"{worst['point']}   {side}侧第 {worst['stage']} 级，轴 {worst['shaft_a']} 与轴 {worst['shaft_b']}，相对倾斜 {worst['relative_mrad']:.5f} mrad。",
                    "各轴倾斜分量按两座 X、Y 位移之差除以原始跨距计算。相对倾斜取两轴倾斜向量之差的模。",
                    "两轴相同的刚体转动在相减后抵消。结果只反映箱体支承中心运动，未计入轴弯曲和轴承内部变形。",
                    "校核齿向载荷仍需结合实际啮合平面与齿面接触分析，不能直接据此给出修形量。",
                    "明细见 fields/lines.csv 和 fields/pairs.csv。负轴向位移差表示两座间距缩短。",
                ],
            )
        for j, p in enumerate(pts):
            i = p["inputs"]
            self.start(
                "06   /   云图",
                i["name"] + "  ·  位移与应力分布",
                f"右 / 左扭矩 {i['right_nm']:g} / {i['left_nm']:g} N·m。投影沿 CAD Z 取每列最大值。各点同一物理量使用统一色标。",
            )

            def file(n, ext, folder=p["folder"]):
                return c.source(folder + "/" + n, ext)

            with np.load(file("mesh.npz", ".npz"), allow_pickle=False) as mesh:
                xyz = mesh["xyz"]
                fixed = mesh["fixed"]
                conn = mesh["conn"]
                centres = xyz[conn].mean(axis=1)
            mapping = review.read(file("map.json", ".json"))
            if (
                housing.displacement(file("displacement.csv", ".csv").parent, mapping)
                != p["displacement"]
            ):
                raise ValueError("Displacement or seat movement changed")
            raw = np.loadtxt(
                file("displacement.csv", ".csv"),
                delimiter=",",
                skiprows=2,
                encoding="utf-8-sig",
            )
            if (
                len(raw) != len(xyz) + 12
                or not np.allclose(
                    raw[: len(xyz), 1:4],
                    xyz[:, [0, 2, 1]] * [-1, 1, 1],
                    atol=0.0006,
                    rtol=1e-6,
                )
                or np.max(abs(raw[fixed, 4:7])) > 1e-10
            ):
                raise ValueError("Field coordinate or constraint mismatch")
            disp = np.linalg.norm(raw[: len(xyz), 4:7], axis=1) * 1000
            stress = review.read(file("recovered.json", ".json"))
            s = np.loadtxt(file("centroid.csv", ".csv"), delimiter=",", skiprows=1)
            vm = housing.centroid_vm(
                raw[: len(xyz), [4, 6, 5]] * [-1, 1, 1],
                conn,
                mat["mesh_mm"],
                mat["young_mpa"],
                mat["poisson"],
            )
            if (
                not np.allclose(s[:, -1], vm, rtol=1e-8, atol=1e-10)
                or not np.allclose(s[:, 1:4], centres, atol=1e-6)
                or not np.array_equal(s[:, 0], np.arange(1, len(centres) + 1))
                or not np.isclose(np.percentile(s[:, -1], 99), stress["p99_mpa"])
                or not np.isclose(s[stress["element"] - 1, -1], stress["max_mpa"])
                or not np.isclose(s[:, -1].max(), stress["max_mpa"])
                or not np.isclose(disp.max(), p["max_um"])
            ):
                raise ValueError("Field maximum or mesh mismatch")
            for k, (coords, values, lim, title, unit) in enumerate(
                [
                    (xyz, disp, dmax, "节点位移幅值", "μm"),
                    (centres, s[:, -1], vmax, "单元质心等效应力", "MPa"),
                ]
            ):
                y = 145 + 310 * k
                idx = int(values.argmax())
                pos = ", ".join(f"{x:g}" for x in coords[idx])
                label = "节点" if k == 0 else "单元"
                self.heading(
                    y,
                    f"{title}    {values[idx]:.3f} {unit}     {label} {idx + 1}    CAD ({pos}) mm",
                )
                path = f"field_{j:02}_{k}.png"
                ratio, palette = projection(path, coords, values, lim)
                width = min(450, 205 * ratio)
                self.c.drawImage(
                    path, (595 - width) / 2, H - y - 222, width, width / ratio
                )
                for z in range(200):
                    rgb = [
                        np.interp(z / 199, np.linspace(0, 1, len(palette)), ch)
                        for ch in palette.T
                    ]
                    self.rect(
                        112 + z * 1.8,
                        y + 238,
                        1.9,
                        8,
                        "#" + "".join(f"{int(value):02x}" for value in rgb),
                    )
                for z in range(5):
                    self.text(
                        112 + z * 90,
                        y + 262,
                        f"{lim * z / 4:.2f}",
                        8,
                        muted,
                        center=True,
                    )
                self.text(491, y + 246, unit, 9, muted)
            self.note(
                757,
                [
                    "横向为 CAD X，纵向为 CAD Y，向上为正。图示采用未变形坐标，空白表示没有数据。"
                ],
            )

    def render(self):
        for study in self.d["studies"]:
            is_fe = study["kind"] == "fields"
            self.d.update(
                release="0.10",
                assembly="双支路共箱" if is_fe else study["request"]["assembly"],
                case=study["kind"],
                sha256=study["sha256"],
            )
            (self.fields if is_fe else self.branch)(study)
        self.c.save()


if __name__ == "__main__":
    Multi(review.read(Path("data.json"))).render()
