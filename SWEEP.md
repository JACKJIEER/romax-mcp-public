# Romax MCP v0.10.0 多工况校核

适用于 Windows 中文 Romax DT 2022.1 的独立桌面进程。安装 `pip install -e ".[desktop,housing,report]"`，设置 `ROMAX_ENABLE_DESKTOP=1`。所有路径均相对 `ROMAX_WORKSPACE`。求解需要对应的 DT 许可。每次 1 至 12 点，按顺序在副本中运行，每点可能需要数分钟。首次使用先检查 `romax_status` 和工具清单。

左右结构、材料、安装、旋向和载荷映射满足对称性时，可用一条详细支路分别校核各支路。每次只施加该电机的转矩。共用箱体要同时考虑两台电机，允许左右不等载。不同模型的支承、刚度和评级结果须分开追溯。

## 1. 详细支路

调用 `romax_branch_sweep`。沿用 [详细齿轮](DETAIL.md) 生成的三轴、两级、单工况 RNX，输入端为 Driver。示例中的模型路径、工况名、载荷及限值仅演示格式。

```json
{
  "model": "models/branch.rnx",
  "request": {
    "assembly": "DemoDrive",
    "case_name": "DemoLoad",
    "points": [
      {"name":"PointA","speed_rpm":1500,"torque_nm":8,"temperature_c":60,"duration_h":1},
      {"name":"PointB","speed_rpm":3000,"torque_nm":3,"temperature_c":60,"duration_h":1}
    ],
    "min_bending": 1.0,
    "min_contact": 1.0,
    "confirmed": false,
    "limits": [{}, {}, {
      "material":{"name":"示例材料","yield_mpa":400,"ultimate_mpa":650,"endurance_mpa":200,"kf_bending":1.2,"kt_bending":1.5,"kt_axial":1.2,"kt_torsion":1.1},
      "min_static":1.5,"min_fatigue":1.5,"max_deflection_um":25
    }]
  }
}
```

- limits 顺序为输入轴、中间轴、输出轴，示例只提供第三根轴的材料和限值。参数定义见 [轴系校核](REVIEW.md)。缺参数保留待确认。工况名忽略大小写后必须唯一，支路要求非零转速、非零转矩。
- 工具在当前工况内编辑载荷，另存 `point_XX/loaded.rnx`，重开检查转速、转矩、时长和温度。功率列可能尚未刷新，不能作为载荷依据。读取两级 ISO 6336:2019 评级的实际温度、寿命、首级输入及中间轴传递量。若评级仍沿用原温度或寿命且与请求不同，会拒绝该点。请先在 DT 中核实评级设置。
- `gears.csv` 给出每个齿轮的齿根、接触应力和安全系数。`shafts.csv` 的位置对应最大名义应力，疲劳最小值可能发生在其他节点。各点的 `nodes.csv` 分左右截面记录应力、相对支承连线的挠度和安全系数。
- 疲劳为旋转弯曲全反复、轴向和扭转载荷稳定时的修正 Goodman 估算。Se 是计入尺寸、表面等修正后且尚未计入 Kf 的弯曲疲劳极限。独立稳态点不构成变幅累积损伤谱。静止冲击、轴承寿命与齿面载荷分布另行校核。

## 2. 双电机共箱

调用 `romax_housing_sweep`。使用 [双支路](TWIN.md) 的 `romax_twin_housing` 成功返回的 folder。要求两个驱动端 Driver、DriverL，12 个连接座和已缩聚的箱体。替换示例作业路径。

```json
{
  "housing_job": "runs/20250101-120000-housing-solve-12345678",
  "request": {
    "points": [
      {"name":"PointC","right_rpm":1500,"left_rpm":1500,"right_nm":8,"left_nm":0,"temperature_c":70,"duration_h":1},
      {"name":"PointD","right_rpm":1500,"left_rpm":1500,"right_nm":-8,"left_nm":-8,"temperature_c":70,"duration_h":1}
    ]
  }
}
```

两侧均要求正转速，允许一侧零转矩，表示该侧仍在旋转。可选 `max_displacement_um` 和 `max_centroid_mpa` 仅用于筛查。逐点运行静态变形，核对坐标、节点、安装约束和求解记录。输出 `fields.csv`、`seats.csv` 和每点独立的原生位移、质心应力表。等效应力由位移按线弹性八节点六面体中心应变恢复，与 DT 图例的峰值定义不同。实际安装边界、接触、预紧、疲劳和网格收敛另行复核。

## 3. 续算与报告

- `romax_sweep_resume` 传入未完成作业的 `folder`。新目录中复核源模型、载荷回读和成功点原始数据，仅重跑缺失或失败点。原作业保留。修改输入或更换模型应新开扫描。部分成功不发布全组控制点，也不能出完整报告。
- `romax_sweep_report` 传入已完成的 `branch`、`fields` 作业目录之一或两者，可选 `title`。重新读取并核对数据，在新作业中输出 `review.pdf`、`data.json` 和 CSV。每个模型保留自己的来源和判定。服务的 ok 表示作业完成，工程判定见 decision 或 decisions。
- `branch/margins.csv` 在提供材料和目标疲劳系数时，按截面给出裕量及固定应力下反求的 Se。分母非正时所需 Se 留空。未舍入数值参与判定。
- `fields/lines.csv` 以 DT 全局 Z 递增方向，按两座中心横向位移差除以跨度计算倾斜分量。`fields/pairs.csv` 记录各级两轴倾斜向量之差的模。它只反映壳体变形对支承中心连线的影响，不能直接用作齿向修形量。云图按 CAD Z 投影到 XY 平面，每列取最大值，同一物理量在全部工况共用色标。
