# v0.8.0 传动校核与齿面修形

四个工具围绕同一个三轴两级 RNX 工作。轴与齿面读取模型中唯一的已命名工况，轴承逐段另跑稳态批处理。报告中的“合格”只针对已列明的基准模型检查项目，不能代替台架试验、整机验证或修形后的重新评级。

## 准备

1. 从仓库根目录执行 `python -m pip install -e ".[desktop,report]"`。沿用 [README](README.md) 的安装目录、工作区和桌面开关。使用中文 DT 2022.1、允许解锁的交互桌面、相应求解许可及微软雅黑或黑体。新建 stdio 连接，先查 `romax_status`，版本应为 0.10.0，依赖 reportlab 应为 true。
2. 使用 [原生详细齿轮](DETAIL.md) 生成的三轴、两个外啮合级、每根轴两处支承的模型，给定装配名、唯一工况和与该模型匹配的批处理 XML。所有文件名都是相对于 ROMAX_WORKSPACE 的路径。DT 在独立副本上运行，保留原始作业目录。客户端要给多次原生求解留足时间。
3. 以下 JSON 为工具参数示例。替换实际文件、作业目录和工况名。数值仅用于演示。先检查材料和齿轮参数、转矩转速曲线、各段持续时间、工作温度、可靠度及验收限值。确认前保持 confirmed 为 false。

## 1　romax_shaft_check

```json
{
  "model": "runs/base/assembly.rnx",
  "request": {
    "assembly": "DemoDrive", "case_name": "DemoLoad",
    "limits": [
      {"material": {"name":"示例钢","yield_mpa":400,"ultimate_mpa":650,"endurance_mpa":200,"kf_bending":1.2,"kt_bending":1.5,"kt_axial":1.2,"kt_torsion":1.1},"min_static":1.5,"min_fatigue":1.5,"max_deflection_um":25},
      {}, {}
    ], "confirmed": false
  }
}
```

limits 按轴 1、2、3 排列。材料缺失可传 `[{}, {}, {}]`，只取名义应力和位移。DT 求解同一联接静力工况，逐节点取左右截面弯曲、轴向、扭转应力并保留三向位移。相对挠度按两支承中心位移连线计算，涵盖悬伸段。输出 nodes.csv、三张原始表和 summary.json。

- 名义等效应力为 √[(|σb| + |σa|)² + 3τ²]。局部静强度按各分量乘相应 Kt 后的等效应力与屈服强度比较。
- 旋转弯曲视为全反复，轴向和扭矩视为稳态。修正 Goodman 估算采用 1/n = Kf·|σb|/Se + √[(Kta·σa)² + 3(Ktt·τ)²]/Su。Se 为已考虑尺寸、表面、可靠度等修正且尚未计入 Kf 的弯曲疲劳极限。每根轴共用一组系数。该估算未覆盖各台阶的独立缺口、反转、冲击、变幅寿命或 DIN 743。

## 2　romax_bearing_spectrum

先以 `{"template":"runs/control/control.xml"}` 调用 `romax_template`，核对装配与工况。模板按序包含 torque、speed、time、temperature 四个输入和一次 runStaticAnalysisNotify。XML 的单位为 N·m、转每秒、秒和 K，工具输入采用下列工程单位，自动换算。

```json
{
  "model":"runs/base/assembly.rnx", "template":"runs/control/control.xml",
  "request":{
    "points":[
      {"name":"A","speed_rpm":1000,"torque_nm":1,"duration_h":1,"temperature_c":60},
      {"name":"B","speed_rpm":1500,"torque_nm":2,"duration_h":0.5,"temperature_c":60},
      {"name":"C","speed_rpm":2000,"torque_nm":4,"duration_h":0.25,"temperature_c":70}
    ],
    "target_h":2000,"min_static_sf":1.5,"basis":"referenceLifeSec",
    "meshes":[{"pinion_teeth":20,"wheel_teeth":60,"centre_mm":80},{"pinion_teeth":24,"wheel_teeth":48,"centre_mm":72}],
    "confirmed":false
  }
}
```

每谱块 1 至 120 个不重名的稳态段，转速、扭矩均非零，时长为实际小时数。每段从同一源模型另起计算。未覆盖停机、空载、启停瞬态和冲击顺序。模板应为每个轴承输出 radialLoadMagnitude、dynamicEquivLoad、staticSafetyFactor 和所需寿命。任一段求解失败均不汇总残缺谱。

- 逐轴承分别累计 referenceLifeSec、isoTS16281ReferenceLifeSec、isoTS16281ModifiedLifeSec。basis 选择判据所用字段。缺段时该字段留空，禁止跨口径补值。D = Σ(tᵢ/Lᵢ)，等效寿命 = Σtᵢ/D，目标损伤 = target_h / 等效寿命。润滑、清洁度等修正条件须在模型中核实。
- meshes 可省略。提供时须同时输出两级 drivingForceTangential。按工作节径 dw = 2a·z₁/(z₁+z₂) 与 Ft = 2000|T|/dw 对照各级圆周力，忽略前级损失。dw 用 mm，T 用 N·m。查阅 bearings.csv、hand.csv、study.json 和各 case 目录的原始 XML。

## 3　romax_lead_optimize

```json
{
  "model":"runs/base/assembly.rnx",
  "request":{
    "assembly":"DemoDrive","case_name":"DemoLoad","stage":1,"gear":1,
    "candidates":[
      {"side":"right","lead_crown_um":1.0,"lead_slope_um":-1,"profile_crown_um":0,"profile_slope_um":0},
      {"side":"right","lead_crown_um":1.0,"lead_slope_um":1,"profile_crown_um":0,"profile_slope_um":0}
    ]
  }
}
```

每次指定一个级和一个轮，gear 取 1 为小轮、2 为大轮。基准编号 0，额外最多 10 个候选，须为同一 left 或 right 齿面。四项为齿向鼓形、齿向斜率、齿廓鼓形、齿廓斜率的目标值，单位 μm。空数组只计算原始模型。选填 max_khbeta 和 max_line_load_n_mm 作为上限。

DT 另存并重开候选 RNX，核对回读，运行联接静力和单啮合接触分析。按小轮坐标导出齿宽与滚动角网格 grid.csv、原始 contact.json、KHβ、法向线载荷峰值及两端各 10% 齿宽内的峰值。先排除实际总重合度降低或三项载荷指标变差的候选，再取三个比值等权平均最低者。改善不足 0.1% 保留基准。best_model 指向本级独立副本。工具 checks 针对优选结果，综合报告只判定基准。合并前应核对受载侧、反转及加工能力，合并后需重算载荷谱与评级。

## 4　romax_review_report

```json
{
  "shafts":"runs/shaft-job","spectrum":"runs/spectrum-job",
  "leads":["runs/stage1-job","runs/stage2-job"],
  "gear_detail":"runs/base/detail.json",
  "title":"传动校核试算",
  "criteria":{"min_bending":1,"min_contact":1,"max_hand_relative":0.01,"confirmed":false}
}
```

使用各工具返回的 folder，最多每级一组 LTCA。gear_detail 为同源 ISO 6336:2019 详细评级，须保留相邻模型、plan.json 和 ratings.csv。max_hand_relative 取小数，0.01 表示 1%。输出 review.pdf、data.json 和 summary.json。报告复核源模型 SHA-256、装配、工况、节点表、逐段寿命、评级和原始齿面网格。不同模型须分别出具报告。

- 任一项数值未达标时，已确认输入给出“不合格”，试算给出“试算未达标”。
- 所有项目满足并且轴、轴承、报告三处 confirmed 都为 true，无未处理警告、无缺项，才输出“合格”。其余为“待确认”。不提供齿轮评级、两级接触结果、手算或相应限值时仍可生成部分报告。
- 图表中的候选齿面与原始评级分列。报告对轴与齿轮只覆盖原工况。轴承按指定谱计算。ok 仅表示工具完成。
