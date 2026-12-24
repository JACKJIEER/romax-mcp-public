# v0.6.0 · 原生工程材料、轴承及静力工况

下例的材料和轴承名称为占位符，须按本地目录替换。

本机工具 `romax_native_configure` 面向中文 Romax DT 2022.1、已解锁的 Windows 交互桌面和有效许可。打开 desktop 依赖和 ROMAX_ENABLE_DESKTOP=1。所有文件路径相对于 ROMAX_WORKSPACE。

## 使用方法

1. 先用 `romax_native_build` 创建无箱体、三轴两级、六个向心球轴承的无载工程，保留相应的 recipe。也可直接使用这一流程已生成的可信 RNX。不得传入已加载的工程。
2. 通过 `romax_material` 或 `romax_select` 查询本机材料。用 `romax_bearing_options` 核对外形尺寸、品牌、类别和型号。传入原始 model、recipe，另用 setup 表达改动。若只更改材料或轴承，省略 load 和 port_offsets_mm，并保持 solve 为 false。
3. 以下为调用参数示例。文件名、材料与工况应按实际需求替换。仅在明确接受挡边算法限制的试验中将 allow_legacy_flange 设为 true。

```json
{
  "model": "runs/example/assembly.rnx",
  "recipe": "inputs/train.json",
  "setup": {
    "gear_material": "DemoGearMaterial",
    "shaft_material": "DemoShaftMaterial",
    "replacements": [
      {"shaft": 1, "end": "floating", "manufacturer": "Koyo", "designation": "NU204", "kind": "cylindrical"}
    ],
    "load": {"name": "DemoLoad", "speed_rpm": 1000, "torque_nm": 1, "duration_h": 1, "temperature_c": 70},
    "allow_legacy_flange": false
  },
  "solve": true
}
```

## 读回与边界

- 首先在副本中读取原模型的部件路径和偏置，与配方核对。按原模型复制出 source.rnx，在独立 PID 内编辑，另存 assembly.rnx，再重开核对。该流程不用模型导入。运行前后应核实软件版本、桌面权限、工作区路径及源工程身份。工具超时应覆盖数分钟的 GUI 流程与批处理。
- 齿轮材料为 Standard 目录精确名称，应用于两组内全部齿轮。轴材料应用于全部轴段。保持轴表面处理不变。读回来自重开后的材料页和轴段表。材料赋值不构成热处理、疲劳数据、详细齿轮设计或强度校核。
- end 按原始配方的 fixed 或 floating 识别，轴号从 1 开始。kind 为 radial_ball 或 cylindrical，后者限单列 NU 数字系列和可选 R 后缀，且只用于浮动端。NU 在轴承内部允许轴向位移，外圈轴向固定。向心球浮动端采用外圈滑动。仅接受同内外径、同宽、目录唯一匹配项。型号相同仍需核实密封、游隙、配合、极限转速和润滑。单列角接触球和圆锥滚子请改用 [bearing_pairs](DETAIL.md)，同一轴上的两个轴承必须成对指定。
- 遇到挡边尺寸未定义、采用旧版挡边接触算法的单一警告时，默认停止。该项显式允许时仍记录 warnings，其他目录警告和错误会阻止继续。NU 型试算中 isoTS16281ReferenceLifeSec 返回不可用，当前静力模板将该项列入 omitted_results，不计入返回值。不可将其他寿命字段当成该结果。
- load 使用 rpm、N·m、h 和 °C。可选 port_offsets_mm 为输入轴和输出轴各自起点算起的局部偏置，省略时取两轴末端。Driver 设定转速和扭矩，Driven 为从动端。带工况时核对 12 处偏置。求解在另一副本上运行官方静力分析，输出 template、summary、csv、errors 和 exceptions。速度原始值按转每秒处理，乘 60 为 rpm。工况与结果必须结合单位、材料数据和模型适用范围判读。
- 使用 `romax_native_verify` 复查配置后的模型时传原始 recipe 和相同 setup，desktop=true 时额外检查界面内容。该检查不验证载荷数值。多点计算用 `romax_study`，传配置后的 model、template 和 operating_points。每次操作均使用独立工作目录。
