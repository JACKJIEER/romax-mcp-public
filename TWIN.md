# Romax MCP v0.9.0　单支路强度与双电机共箱

## 工程范围

若两条功率路径的齿轮、轴、材料、轴承布置与支承条件可视为镜像，可用一个详细模型覆盖两边传动件。应把左右电机正反转、驱动与回馈、峰值、持续工况及各自谱块映射到该模型。比较两侧危险截面、工作齿面和轴向定位，按部件分别选最不利结果。寿命按各侧自己的谱累计，不能把同时工作的两台电机扭矩相加后施加给单个小轮。若支承刚度、预紧、旋向、润滑或载荷差异显著，分别复算。轴承动寿命和静止极限工况应分开。

共用壳体同时承受两条路径的力和力矩。需要双侧同载、不等载、单侧输入、反向或制动组合。轴向合力接近零时，两端座孔仍会局部变形。单边模型适用于传动件详细评级，双侧模型用于比较支承反力、整箱变形和边界影响。两类模型分别出具结果。

## 运行方式

在中文 DT 2022.1 build 39、可交互 Windows 桌面和有效许可下，按 [README](README.md) 配置本地环境。安装 `python -m pip install -e ".[desktop,housing]"`。新开 stdio 服务确认 romax_status 版本 0.10.0。文件路径相对 ROMAX_WORKSPACE。以下四个工具共享 right 和 inputs 参数。

- right 采用 [原生三轴两级](NATIVE.md) Train 结构。命名为最终共箱装配名，ports 为空，每根轴按固定、游动顺序提供两只目录轴承。轴向坐标是 DT 全局 Z，每根右轴的起始坐标须大于零。左右同轴对置，镜像面为 Z=0。左轴的轴段顺序倒置，齿轮和轴承的轴向中心取负，螺旋角反号。左右输入均沿同一全局正转方向。非镜像结构、不同齿数及相反全局电机转速需要另建模型。
- inputs 示例仅用于试算。右侧给出工况名、时间和温度，两侧共用这三个量。按每台电机分别输入转速和转矩。

```json
{
  "right":{"name":"DemoLoad","speed_rpm":1500,"torque_nm":8,"duration_h":1,"temperature_c":70},
  "left_speed_rpm":1500,"left_torque_nm":8
}
```

1. `romax_twin_plan(right, inputs)` 验证两边轴段、支承、齿轮跨距。核对返回的 variables，依次为右转矩、右转速、左转矩、左转速、时长、温度。原生单位为 N·m、转每秒、秒、K。核对 B1 至 B6 对应右侧，B7 至 B12 对应左侧。Stage1、2 属右侧，Stage3、4 属左侧。
2. `romax_twin_build(right, inputs)` 在单一工程内创建六轴、四对外啮合、十二轴承、四功率端口和一个命名工况。限定概念齿轮和 DT 默认材料。重新打开并检查几何和安装。桌面操作通常需要数分钟。保留目录中的 plan、recipe、duty、worker.log 和 RNX。详细齿轮微观修形和 ISO 评级继续在独立单支路进行，见 [校核工具](REVIEW.md)。
3. 按 [箱体工具](HOUSING.md) 运行 romax_housing，将全部 12 个座位列入 interfaces。调用 `romax_twin_housing(prepared, model, right, inputs)`，prepared 为网格作业目录，model 为未装箱体的双电机 RNX。回读位置，核对 12 处中心和外径，导入、连接、缩聚、另存、重开并求解。该工具计算 RNX 内保存的唯一工况，inputs 用于识别原工况，不能靠改 JSON 覆盖已存载荷。保留原始位移、安装孔约束核对、连接清单和质心恢复应力。DT 应力图例上限与质心应力计算位置不同。
4. `romax_twin_study(model, right, inputs, points)` 在同一个带箱或不带箱模型的独立副本上逐点求解，检查两个一级小轮的转速和反力矩。points 支持 1 至 40 个不重名的旋转稳态点，每个点都使用一组右、左输入。可指定一侧零转矩并保持旋转，能否求解以 DT 返回为准。静止、冲击、停机压痕需另行校核。示例如下。

```json
[
  {"name":"PointA","right_rpm":1500,"left_rpm":1500,"right_nm":8,"left_nm":8,"duration_h":1,"temperature_c":70},
  {"name":"PointB","right_rpm":1500,"left_rpm":1500,"right_nm":8,"left_nm":3,"duration_h":1,"temperature_c":70}
]
```

- summary.json 分点保留输入、回读、异常和求解状态。pairs.csv 仅列已完成点的六组径向载荷对照，相对差取绝对差除以两者较大值。较大径向载荷不直接代表较短寿命。全部成功时输出 stages.csv 和 bearings.csv。批处理没有导出各点箱体场，不能沿用原工况云图。
- 评估结果时需单独核实承载侧、轴向定位、端盖、螺栓、安装孔约束、材料和实际谱。体素网格与刚性连接适合初筛，局部峰值需要贴体网格和收敛验证。
