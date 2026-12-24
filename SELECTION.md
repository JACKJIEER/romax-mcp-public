# v0.6.0 · 从约束生成装配候选

适用于 Windows 上的中文 Romax DT 2022.1。使用安装目录内只读的轴承与材料目录。设计输入为已确认尺寸的三根平行轴、两级外啮合圆柱齿轮、每轴两个滚动轴承座。采用现有 Train JSON，不带 ports。每个座给出中心 x、宽度 width、bore_mm、od_mm、manufacturer、designation 和 axial。输出总是单独的工作区副本。

## 1. 了解安装位有哪些选项

调用 `romax_bearing_options`，例如

```json
{"seat":{"bore_mm":35,"od_mm":72,"width_mm":17,"kind":"angular_contact"},"limit":10}
```

- kind 可用 all、radial_ball、angular_contact、cylindrical、tapered、spherical 或 needle。all 包含其他目录类别。返回实际类别计数和截取的候选，尺寸精度为 0.00001 mm。
- manufacturers 是允许的品牌及优先顺序，空列表查询所有。designation 按型号全名筛选。min_dynamic_n 指目录基本额定动载荷下限，单位 N。先按厂商优先级，再按动载荷从大到小排列。不能用跨类别的动载荷排序推断寿命。
- native_candidate 只标记单列向心球类。configure_role 为 either 的可配置到两端，floating 限浮动端的单列 NU，opposed_pair_DB_or_DF 用于成对配置单列角接触球或圆锥滚子，空值仅供查询。unreadable 列出读取失败的目录，缺项时应先补查。

## 2. 用设计目标选择

调用 `romax_select`，传入工作区相对路径 recipe 或 train 对象。例子中的文件名需换成实际配方。policy 取空对象时，保留原齿形、品牌、型号及定位方向。

```json
{
  "recipe": "inputs/train.json",
  "policy": {
    "gear_goal": "avoid_gear_thrust",
    "bearing_goal": "highest_dynamic",
    "mounting": "nearest_mesh",
    "gear_material": {"name_contains": "steel"},
    "shaft_material": {"name_contains": "Steel (Medium)"}
  }
}
```

- gear_goal 的 preserve 保留原角度。avoid_gear_thrust 选择直齿以消除理想平行轴直齿啮合的轴向分力。helical 可按 helix_deg 指定新的角度绝对值并沿用旋向。若原来有直齿级，改用 stage_angles 逐级明确有符号角度，例如 [-20, 0]。正为右旋，负为左旋。角度改变时维持中心距 a 和齿数不变，按 2a cos β / (z1 + z2) 重算法向模数。非标模数、刀具、干涉、重合度、变位与齿根尺寸需要另行校核。
- bearing_goal 的 keep_designation 保留型号，highest_dynamic 在精确尺寸相同的单列向心球类中按目录动载荷优先，按品牌顺序、容量、名称排序。默认保持每个座原品牌。仅在用户允许替代时传 manufacturer_order 指定有序品牌白名单。可指定 min_dynamic_n。轴承后缀可能意味着不同密封、挡圈或内部设计，须核对速度限制、游隙、配合及寿命。不得把无结果静默改为其他品牌或刚度支承。
- mounting 的 preserve 保留轴向定位方式。fixed_low / fixed_high 把轴向坐标较小 / 较大的轴承设为固定端。nearest_mesh 将定位端选在距最远啮合平面较近的一侧，等距离时取坐标较小端。另一端外圈轴向滑动，两端均径向固定。这是几何规则，未模拟热膨胀或轴向力。输出顺序为定位端、浮动端，实际中心不变。
- gear_material、shaft_material 为可选筛选条件。可按 name_contains、material_type、min_modulus_gpa 和齿轮的 surface_treatment 限制。priority 默认 unique，也可选 low_density 或 high_modulus。匹配不唯一或最优并列时，返回候选并停止生成配方。结果只保存在 selection.json，assigned=false。空白建模使用 Romax 默认材料。不得据此报告材料已写入或强度通过。

## 3. 复查与创建

1. 查看 ok、issues、notes、unreadable 和每个轴承位置。input.json、policy.json、selection.json 保留来源与决策。仅在 ok 为真时生成 recipe.json。用 `romax_native_plan` 复查其中心距、安装位置和几何警告。
2. 使用 `romax_native_build` 并传返回的 recipe。需要启用 ROMAX_ENABLE_DESKTOP=1，安装 desktop 依赖且会话未锁定。使用新的进程，避免触碰该窗口。桌面自动化通常耗时数分钟，客户端超时应覆盖建模与回读。
3. `romax_native_verify` 默认通过官方批处理接口在模型副本中核对结构和 10 处轴向偏置。desktop=true 时先打开独立 RNX 副本，核对角度、旋向、轴段、轴承位置和约束。仅传入本机可信的原生模型。若原生构建已保存 assembly.rnx、后续步骤失败，可用此选项单独复查。请保留失败记录。
4. 将通过核对的无载工程和原始配方传给 [romax_native_configure](CONFIGURE.md)。通过 setup 显式指定材料、轴承替换及工况。自动筛选不核定强度、寿命和工程适用性。
