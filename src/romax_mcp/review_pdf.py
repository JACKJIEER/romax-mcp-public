"""Print-ready Chinese review, rendered from a fixed local job in a worker."""

import itertools
import json
import os
from pathlib import Path

from reportlab.lib.colors import Color, HexColor
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

W, H = A4
navy = "#102B42"
teal = "#006F70"
muted = "#486274"
line = "#D7E1E6"
light = "#F1F6F8"
amber = "#A14413"


def fmt(n, d=3):
    if n is None:
        return "—"
    return (
        f"{n:.{d}f}"
        if abs(n) < 100000 and (not n or abs(n) >= 10 ** (-d))
        else f"{n:.3g}"
    )


def batches(rows, n):
    for k in range(0, len(rows), n):
        yield rows[k : k + n]


def font():
    root = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Fonts"
    for path in [
        root / "msyh.ttc",
        root / "simhei.ttf",
        Path("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc"),
    ]:
        if path.is_file():
            pdfmetrics.registerFont(TTFont("CN", str(path)))
            bold = path.with_name("msyhbd.ttc")
            pdfmetrics.registerFont(
                TTFont("Bold", str(bold if bold.is_file() else path))
            )
            return
    raise RuntimeError("Microsoft YaHei, SimHei or WenQuanYi Zen Hei required")


class Report:
    def __init__(self, data):
        font()
        self.c = Canvas("review.pdf", pagesize=A4, pageCompression=1)
        self.d = data
        self.c.setTitle(data["title"])
        self.c.setAuthor("Romax MCP")
        self.n = 0

    def text(self, x, y, s, size=10, color=navy, bold=False, width=None, center=False):
        s = str(s).replace("\n", " ").replace("\r", " ")
        f = "Bold" if bold else "CN"
        if width:
            size = min(size, width * size / max(1, pdfmetrics.stringWidth(s, f, size)))
        self.c.setFont(f, size)
        self.c.setFillColor(HexColor(color))
        (self.c.drawCentredString if center else self.c.drawString)(x, H - y, s)

    def rect(self, x, y, w, h, color):
        self.c.setFillColor(HexColor(color) if isinstance(color, str) else color)
        self.c.rect(x, H - y - h, w, h, stroke=0, fill=1)

    def start(self, section, title, sub):
        if self.n:
            self.c.showPage()
        self.n += 1
        self.rect(0, 0, W, 6, teal)
        self.text(
            39,
            36,
            "ROMAX   /   MCP   "
            + self.d.get("release", "0.8")
            + "      •      "
            + section,
            9,
            teal,
            True,
        )
        self.text(304, 36, self.d["title"], 9, muted, width=250)
        self.text(39, 80, title, 22, navy, True, width=512)
        self.text(39, 105, sub, 10, muted, width=518)
        self.rect(39, 795, 517, 1, line)
        self.text(
            39,
            815,
            f"{self.d['assembly']}    /    {self.d['case']}      ·      RNX    {self.d['sha256'][:16]}",
            8,
            muted,
            width=420,
        )
        self.text(518, 815, f"{self.n:02d}", 10, teal, True)

    def heading(self, y, s):
        self.rect(39, y - 10, 3, 12, teal)
        self.text(49, y, s, 12, navy, True, width=500)

    def note(self, y, lines):
        for i, s in enumerate(lines):
            self.text(39, y + i * 18, s, 9.3, muted, width=516)

    def grid(self, y, headers, rows, weights=None, height=26):
        weights = weights or [1] * len(headers)
        for j, row in enumerate([headers, *rows]):
            x = 39
            yy = y + j * height
            self.rect(
                x, yy, 517, height, navy if not j else light if j % 2 else "#FFFFFF"
            )
            for value, w in zip(row, weights):
                ww = w * 517 / sum(weights)
                color = (
                    "#FFFFFF"
                    if not j
                    else amber
                    if value in ("不满足", "待确认", "试算未达标", "不合格")
                    else navy
                )
                self.text(
                    x + ww / 2,
                    yy + height / 2 + 3,
                    value,
                    9.1,
                    color,
                    not j,
                    ww - 7,
                    True,
                )
                x += ww
        end = y + (1 + len(rows)) * height
        self.rect(39, end, 517, 0.7, line)
        return end

    def summary(self):
        d = self.d
        sh = d["shafts"]
        sp = d["spectrum"]
        pts = sp["request"]["points"]
        var = [x["value"] for x in sp["variables"]]
        self.start(
            "01   /   范围",
            d["title"],
            "三轴两级传动   /   原生静力分析、轴承载荷谱、详细齿轮评级与齿面接触分析",
        )
        self.rect(39, 129, 517, 84, light)
        self.text(52, 154, "所选项目综合判定", 10, muted)
        self.text(
            52, 190, d["decision"], 21, amber if d["decision"] != "合格" else teal, True
        )
        self.text(
            208,
            159,
            "参数与限值已声明确认"
            if d["confirmed"]
            else "含未确认的工况、材料或限值，仅作试算",
            11,
            navy,
            True,
        )
        self.text(
            208,
            185,
            f"记录 {len(d['warnings'])} 条警告或提示。综合判定仅针对原始输入模型。",
            9,
            muted,
        )
        self.heading(244, "计算范围与结果")
        self.grid(
            258,
            ["项目", "覆盖范围", "判定或依据"],
            [
                [
                    "轴系",
                    f"3 根轴，{sum(a['nodes'] for a in sh['shafts'])} 个节点，逐侧应力",
                    sh["decision"],
                ],
                [
                    "轴承",
                    f"{len(sp['bearings'])} 处支承，{len(pts)} 个稳态载荷段",
                    sp["decision"],
                ],
                [
                    "齿轮强度",
                    f"{len(d['gears'])} 个齿轮，原模型单一工况",
                    "ISO 6336:2019" if d["gears"] else "待确认",
                ],
                [
                    "齿面接触",
                    f"{len(d['leads'])} 级，{sum(len(x['trials']) for x in d['leads'])} 次接触分析",
                    "单工况 LTCA" if d["leads"] else "待确认",
                ],
                [
                    "圆周力",
                    f"{len(sp['hand'])} 个理想力矩对照点",
                    "独立公式复核" if sp["hand"] else "待确认",
                ],
            ],
            [1, 2.4, 1.35],
        )
        self.heading(451, "原始控制模板与工况边界")
        self.note(
            476,
            [
                f"模板设定为 {var[1] * 60:.3f} r/min，{var[0]:.4g} N·m，{var[2] / 3600:.3f} h，{var[3] - 273.15:.1f} °C。",
                f"轴和齿轮读取 RNX 内的 {d['case']} 工况。轴承谱另行覆盖转速、扭矩、时长与温度。",
                "修形方案按单一工况比较。表中的齿轮安全系数取自基准模型，不能移用于新修形方案。",
            ],
        )
        self.heading(566, "使用限制")
        self.note(
            592,
            [
                "轴按旋转弯曲与稳态扭矩处理。台阶、键槽、压配及表面状态需通过截面参数另行核定。",
                "载荷谱采用独立稳态段的时间加权损伤，未覆盖瞬态冲击、停机压痕或载荷顺序效应。",
                "未提供必要限值、材料未确认或存在待处理警告时，不给出无条件合格结论。",
                "整机结论还需核实两侧实际载荷、安装支承、温度与寿命要求。本报告不代替实物试验。",
            ],
        )
        self.rect(39, 718, 517, 46, light)
        self.text(
            50,
            737,
            "数据来源    Romax DT 2022.1  ·  工作副本与计算记录见随附 data.json",
            9,
            teal,
            True,
        )
        self.text(50, 754, "源模型 SHA-256    " + d["sha256"], 8, muted, width=493)

    def shafts(self):
        sh = self.d["shafts"]
        self.start(
            "02   /   轴系",
            "轴的应力、挠度与疲劳",
            "同一节点分别计算左右截面，表中各指标独立取最不利值。位移单位为 μm。",
        )
        rows = []
        for a in sh["shafts"]:
            p = a["peak"]
            rows.append(
                [
                    a["shaft"],
                    f"{p['z_mm']:.2f} {p['side']}",
                    fmt(p["vm_mpa"]),
                    fmt(a["radial_um"]),
                    fmt(a["deflection_um"]),
                    fmt(a["static_sf"], 2),
                    fmt(a["fatigue_sf"], 2),
                ]
            )
        self.grid(
            130,
            [
                "轴号",
                "峰值处 mm",
                "等效 MPa",
                "径向位移",
                "相对挠度",
                "静安全系数",
                "疲劳系数",
            ],
            rows,
            [0.6, 1.25, 1.2, 1, 1, 1.25, 1],
        )
        self.heading(266, "沿轴位置的节点结果")
        for col, (name, key, unit) in enumerate(
            [
                ("名义等效应力", "vm_mpa", "MPa"),
                ("相对支承连线的挠度", "deflection_um", "μm"),
            ]
        ):
            x = 42 + col * 264
            self.text(x, 294, f"{name}  /  {unit}", 9.6, teal, True)
            for i in range(1, 4):
                values = [
                    (float(t["z_mm"]), float(t[key]))
                    for t in self.d["nodes"]
                    if int(t["shaft"]) == i
                ]
                self.plot(x, 310 + (i - 1) * 67, 244, 46, values, i)
        self.heading(534, "材料、应力集中系数与判据")
        for i, (a, limit) in enumerate(zip(sh["shafts"], sh["request"]["limits"])):
            m = limit["material"]
            y = 557 + i * 41
            desc = (
                "材料未给定，仅输出名义应力"
                if not m
                else f"{m['name']}    Sy / Su / Se = {m['yield_mpa']:g} / {m['ultimate_mpa']:g} / {m['endurance_mpa']:g} MPa    Kf / Ktb / Kta / Ktt = "
                + " / ".join(
                    f"{m[k]:g}"
                    for k in ["kf_bending", "kt_bending", "kt_axial", "kt_torsion"]
                )
            )
            self.text(39, y, f"轴 {i + 1}    " + desc, 9, navy, True, width=515)
            self.text(
                39,
                y + 16,
                f"静强度 ≥ {fmt(limit['min_static'], 2)}   {a['checks']['static']}      疲劳 ≥ {fmt(limit['min_fatigue'], 2)}   {a['checks']['fatigue']}      挠度 ≤ {fmt(limit['max_deflection_um'], 2)} μm   {a['checks']['deflection']}",
                9,
                muted,
                width=515,
            )
        self.note(
            698,
            [
                "名义等效应力 = √[(|弯曲| + |轴向|)² + 3 × 扭转²]。静系数用屈服强度除以计入各 Kt 的局部等效应力。",
                "修正 Goodman 法按交变弯曲与稳定轴向、扭转载荷估算。Se 为修正后的截面耐久极限，Su 为抗拉强度。",
                "1 / n = Kf |σb| / Se + √[(Kta σa)² + 3 (Ktt τ)²] / Su。未进行 DIN 743 或变幅循环寿命评定。",
                "每条曲线独立缩放，横轴为轴向坐标，含悬伸段。曲线连接离散节点，不表示节点间精确峰值。",
            ],
        )

    def plot(self, x, y, w, h, values, i):
        lo = min(a for a, b in values)
        hi = max(a for a, b in values)
        top = max(b for a, b in values)
        self.rect(x, y, w, h, light)
        self.text(x + 3, y + 13, f"轴 {i}", 8, muted)
        self.text(x + 3, y + 31, fmt(top), 8, navy, True, width=43)
        points = [
            (
                x + 51 + (w - 57) * (a - lo) / max(hi - lo, 1e-12),
                H - y - h + 6 + (h - 14) * b / max(top, 1e-12),
            )
            for a, b in values
        ]
        self.c.setStrokeColor(HexColor(teal))
        self.c.setLineWidth(1.25)
        for a, b in itertools.pairwise(points):
            self.c.line(*a, *b)
        self.text(x + 51, y + h + 10, f"{lo:.1f}", 7, muted)
        self.text(x + w - 47, y + h + 10, f"{hi:.1f} mm", 7, muted, width=46)

    def bearings(self):
        sp = self.d["spectrum"]
        cfg = sp["request"]
        data = sp["bearings"]
        for page in batches(data, 9):
            self.start(
                "03   /   轴承",
                "轴承寿命与累计损伤",
                f"计算字段  {cfg['basis']}    /    每个谱块 {sp['block_h']:.4g} h    /    目标 {cfg['target_h']:.4g} h",
            )
            rows = [
                [
                    b["bearing"].split("_")[0],
                    fmt(b["max_radial_n"], 2),
                    fmt(b["min_static_sf"], 2),
                    fmt(b["equivalent_h"], 1),
                    fmt(b["target_damage"], 5),
                    b["worst_point"] or "—",
                    b["checks"]["life"] + " / " + b["checks"]["static"],
                ]
                for b in page
            ]
            self.grid(
                132,
                [
                    "轴承",
                    "径向峰值 N",
                    "最小静系数",
                    "等效寿命 h",
                    "目标损伤",
                    "主损伤段",
                    "寿命 / 静安全",
                ],
                rows,
                [0.7, 1.2, 1.1, 1.3, 1.2, 1.25, 1.4],
            )
            self.heading(428, "轴承标识与寿命口径")
            self.grid(
                441,
                ["模型轴承名", "参考寿命 h", "16281 参考 h", "16281 修正 h"],
                [
                    [b["bearing"]]
                    + [
                        fmt(b["bases"].get(k, {}).get("equivalent_h"), 1)
                        for k in (
                            "referenceLifeSec",
                            "isoTS16281ReferenceLifeSec",
                            "isoTS16281ModifiedLifeSec",
                        )
                    ]
                    for b in page
                ],
                [2.45, 1, 1.15, 1.16],
                21,
            )
            self.note(
                687,
                [
                    "单谱块损伤 D = Σ(tᵢ / Lᵢ)，等效寿命 = Σtᵢ / D，目标损伤 = 目标小时数 / 等效寿命。各寿命口径分别累计。",
                    f"目标损伤 ≤ 1，最小静安全系数 ≥ {fmt(cfg['min_static_sf'], 2)}。主损伤段取对所选口径损伤贡献最大的工况。",
                    "横线表示未请求或不可用。缺少任一段时，相应寿命口径不汇总，不以其他寿命字段代替。",
                    "小载荷下的高寿命值对载荷和润滑假设非常敏感，需先核实最小载荷和具体轴承的使用条件。",
                ],
            )

    def duty(self):
        sp = self.d["spectrum"]
        req = sp["request"]
        for pts in batches(req["points"], 6):
            self.start(
                "04   /   载荷谱",
                "载荷段与圆周力手算",
                "各段的小时数是一个重复谱块中的实际持续时间。手算按输入力矩绝对值和无损传动比逐级传递。",
            )
            self.grid(
                135,
                ["工况", "转速 r/min", "扭矩 N·m", "温度 °C", "时长 h", "占比 %"],
                [
                    [
                        p["name"],
                        fmt(p["speed_rpm"], 1),
                        fmt(p["torque_nm"]),
                        fmt(p["temperature_c"], 1),
                        fmt(p["duration_h"], 3),
                        fmt(100 * p["duration_h"] / sp["block_h"], 2),
                    ]
                    for p in pts
                ],
                [1.6, 1, 1, 1, 1, 1],
                23,
            )
            self.heading(325, "工作节圆上的切向力")
            hand = [x for x in sp["hand"] if x["point"] in {p["name"] for p in pts}]
            if not hand:
                self.text(39, 366, "未输入齿数与中心距，手算待补充。")
                continue
            lim = self.d["criteria"]["max_hand_relative"]
            self.grid(
                342,
                [
                    "工况 / 级",
                    "节径 mm",
                    "理想 N·m",
                    "手算 N",
                    "软件 N",
                    "差异 %",
                    "判定",
                ],
                [
                    [
                        x["point"] + " / " + str(x["stage"]),
                        fmt(x["dw_mm"]),
                        fmt(x["ideal_nm"]),
                        fmt(x["hand_n"]),
                        fmt(x["romax_n"]),
                        fmt(x["relative"] * 100, 6),
                        ("满足" if x["relative"] <= lim else "不满足")
                        if lim
                        else "待确认",
                    ]
                    for x in hand
                ],
                [1.6, 1, 1, 1, 1, 1.25, 1],
                22,
            )
            self.note(
                670,
                [
                    f"第 {i} 级    小轮 {m['pinion_teeth']} 齿，大轮 {m['wheel_teeth']} 齿，中心距 {m['centre_mm']:.5f} mm。"
                    for i, m in enumerate(req["meshes"], 1)
                ]
                + [
                    "工作节圆直径 dw = 2a z1 / (z1 + z2)，Ft = 2000 |T| / dw。扭矩单位 N·m，节径单位 mm。",
                    "差异按 |软件值 − 手算值| / 手算值计算。该项只验证力矩换算，无法证明载荷谱符合整机需求。",
                    "允许相对差异    " + (fmt(100 * lim, 4) + "%" if lim else "未给定"),
                ],
            )

    def gears(self):
        d = self.d
        self.start(
            "05   /   齿轮",
            "齿根弯曲与齿面接触",
            "ISO 6336:2019   /   原始详细齿轮模型，单一工况。修形候选的寿命及评级需另行复算。",
        )
        self.heading(147, "原生评级结果")
        rows = [
            [
                g["gear"],
                fmt(g["bending_mpa"]),
                fmt(g["bending_safety"]),
                g["sf_check"],
                fmt(g["contact_mpa"]),
                fmt(g["contact_safety"]),
                g["sh_check"],
            ]
            for g in d["gears"]
        ]
        if rows:
            self.grid(
                165, ["齿轮", "弯曲 MPa", "SF", "弯曲", "接触 MPa", "SH", "接触"], rows
            )
        else:
            self.text(39, 190, "未提供同一源模型的详细评级。")
        criteria = d["criteria"]
        self.note(
            321,
            [
                f"本报告采用的阈值    SF ≥ {fmt(criteria['min_bending'], 2)}，SH ≥ {fmt(criteria['min_contact'], 2)}。缺少阈值时保留待确认。",
                "载荷分布系数来自单独的微观几何分析，未写回本页 ISO 评级。",
            ],
        )
        self.heading(395, "修形对照摘要")
        if d["leads"]:
            data = []
            for lead in d["leads"]:
                a = lead["trials"][0]
                b = lead["trials"][lead["best_index"]]
                data.append(
                    [
                        lead["request"]["stage"],
                        b["index"],
                        fmt(a["khbeta"]),
                        fmt(b["khbeta"]),
                        fmt(a["peak_n_mm"]),
                        fmt(b["peak_n_mm"]),
                        fmt(b["edge_n_mm"]),
                    ]
                )
            self.grid(
                414,
                [
                    "级",
                    "优选序号",
                    "原 KHβ",
                    "新 KHβ",
                    "原峰值",
                    "新峰值",
                    "新边缘峰值",
                ],
                data,
            )
        else:
            self.text(39, 440, "未提供 LTCA 数据。")
        self.note(
            534,
            [
                "峰值均为单位齿宽法向载荷，单位 N/mm。边缘取两侧各 10% 的有效齿宽。序号 0 为原始模型。",
                "筛选先要求实际总重合度不低于原值，同时 KHβ、峰值与边缘峰值均不升高。",
                "再取三项相对原值比的等权平均最小者。改善不足 0.1% 时保留原模型。",
                "各级分别在原模型副本上计算。单级优选结果未合并，不能直接视作联合优化后的传动系统。",
            ],
        )
        self.heading(656, "判定边界")
        self.note(
            683,
            [
                "单项“满足”仅描述与表内阈值的数值关系。基准工况的齿根、接触及轴安全系数不覆盖其他载荷段。",
                "正式采用修形前，需复核连续与峰值扭矩、反向承载齿面、加工公差、润滑和振动表现。",
            ],
        )

    def color(self, x):
        stops = [
            (24, 49, 90),
            (36, 105, 157),
            (25, 165, 171),
            (155, 209, 151),
            (252, 208, 90),
            (226, 96, 50),
            (153, 31, 62),
        ]
        if x <= 0:
            return Color(0.94, 0.96, 0.97)
        k = min(1.0, x) * (len(stops) - 1)
        j = min(int(k), len(stops) - 2)
        return Color(
            *[(a + (k - j) * (b - a)) / 255 for a, b in zip(stops[j], stops[j + 1])]
        )

    def heat(self, t, x, y, w, h, top):
        grid = t["data"]
        face = grid["face_mm"]
        roll = grid["roll_deg"]

        def edges(vals):
            m = [vals[0], *[(a + b) / 2 for a, b in itertools.pairwise(vals)], vals[-1]]
            return [(z - m[0]) / (m[-1] - m[0]) for z in m]

        u = edges(face)
        v = edges(roll)
        for i, row in enumerate(grid["load_n_mm"]):
            for j, q in enumerate(row):
                self.rect(
                    x + w * u[j],
                    y + h * (1 - v[i + 1]),
                    (u[j + 1] - u[j]) * w + 0.1,
                    (v[i + 1] - v[i]) * h + 0.1,
                    self.color(q / top),
                )
        for f in (0, 0.5, 1):
            self.text(
                x + f * w,
                y + h + 13,
                fmt(face[0] + f * (face[-1] - face[0]), 1),
                7.5,
                muted,
                center=True,
            )
            self.text(
                x - 26,
                y + h * (1 - f) + 3,
                fmt(roll[0] + f * (roll[-1] - roll[0]), 1),
                7.5,
                muted,
            )
        self.text(x + w / 2, y + h + 32, "齿宽位置  /  mm", 8.5, muted, center=True)

    def contact(self, s):
        req = s["request"]
        trials = s["trials"]
        winner = trials[s["best_index"]]
        base = trials[0]
        self.start(
            "06   /   齿面",
            "第 " + str(req["stage"]) + " 级   ·   齿向载荷分布",
            "小轮坐标显示   /   纵轴为滚动角 (°)，横轴沿齿宽。灰色为零载荷。两个图使用相同色标。",
        )
        other = (
            winner
            if winner["index"]
            else min(trials[1:] or [base], key=lambda t: t["peak_n_mm"])
        )
        top = max(base["peak_n_mm"], other["peak_n_mm"])
        for x, t, label in [
            (70, base, "基准方案"),
            (
                337,
                other,
                ("优选方案" if winner["index"] else "对照方案") + f"  {other['index']}",
            ),
        ]:
            self.text(x, 141, f"{label}     KHβ  {t['khbeta']:.3f}", 10, navy, True)
            self.heat(t, x, 158, 209, 156, top)
        for j in range(160):
            self.rect(99 + 2.4 * j, 369, 2.55, 8, self.color((j + 0.5) / 160))
        self.text(81, 377, "0", 8, muted)
        self.text(492, 377, f"{top:.3f} N/mm", 8, muted)
        self.heading(414, f"方案对照    /    选中序号 {winner['index']}")
        data = []
        for t in trials:
            f = t["flank"]
            desc = (
                "原始齿面"
                if not f
                else ("左" if f["side"] == "left" else "右")
                + "  "
                + " / ".join(
                    f"{f[k]:g}"
                    for k in (
                        "lead_crown_um",
                        "lead_slope_um",
                        "profile_crown_um",
                        "profile_slope_um",
                    )
                )
            )
            data.append(
                [
                    t["index"],
                    desc,
                    fmt(t["contact_ratio"], 4),
                    fmt(t["khbeta"]),
                    fmt(t["peak_n_mm"]),
                    fmt(t["edge_n_mm"]),
                ]
            )
        self.grid(
            429,
            [
                "序号",
                "齿面及修形量 μm",
                "实际总重合度",
                "KHβ",
                "峰值 N/mm",
                "边缘 N/mm",
            ],
            data,
            [0.58, 2.3, 1.3, 0.9, 1.1, 1.15],
            21,
        )
        self.note(
            713,
            [
                f"调节对象为本级齿轮 {req['gear']}。四项依次为齿向鼓形、齿向斜率、齿廓鼓形、齿廓斜率。",
                f"序号 {winner['index']} 相对基准的峰值变化 {100 * (winner['peak_n_mm'] / base['peak_n_mm'] - 1):+.2f}%，KHβ 变化 {100 * (winner['khbeta'] / base['khbeta'] - 1):+.2f}%。",
                f"基准验收上限    KHβ ≤ {fmt(req['max_khbeta'])}，线载荷峰值 ≤ {fmt(req['max_line_load_n_mm'])} N/mm。未给定时只作对照。",
            ],
        )

    def notices(self):
        notes = []
        for s in self.d["warnings"]:
            line = ""
            for ch in s.replace("\n", " "):
                if pdfmetrics.stringWidth(line + ch, "CN", 9.3) > 493:
                    notes.append(line)
                    line = ""
                line += ch
            notes.extend([line, ""])
        for lines in batches(notes or ["没有记录到警告。"], 26):
            self.start(
                "07   /   追溯",
                "原始警告与数据索引",
                "记录软件警告及数据缺口。轴承行的四项依次为静载比、动载比、最小载荷和转速检查。",
            )
            self.note(144, lines)
            self.heading(645, "本机工作区内的作业编号")
            d = self.d
            labels = [
                "轴节点    " + d["shafts"]["folder"],
                "轴承谱    " + d["spectrum"]["folder"],
            ] + [
                f"第 {s['request']['stage']} 级接触分析    {s['folder']}"
                for s in d["leads"]
            ]
            self.note(
                670,
                labels
                + [
                    "节点、载荷谱与已提供的对照数据见 data.json。逐段损伤另见轴承谱目录的 bearings.csv。"
                ],
            )

    def render(self):
        self.summary()
        self.shafts()
        self.bearings()
        self.duty()
        self.gears()
        for s in self.d["leads"]:
            self.contact(s)
        self.notices()
        self.c.save()


if __name__ == "__main__":
    Report(json.loads(Path("data.json").read_text("utf8"))).render()
