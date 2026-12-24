# v0.6.0 · 详细齿轮、ISO 6336 评级与对置轴承

适用中文 Romax DT 2022.1 build 39、已解锁的交互桌面、可用的建模与评级许可。安装 desktop 依赖并设置 ROMAX_ENABLE_DESKTOP=1。沿用 [原生装配](NATIVE.md) 三轴两级无箱体模型、标准中心距、原始命名和 mm、deg、µm 单位。仅在可信副本中运行，预留数分钟时间，不要同时操作工具启动的窗口。

## 成对配置轴承

在 [romax_native_configure](CONFIGURE.md) 的 setup 内增加 bearing_pairs。示例中的目录项为占位符，使用前请替换为本机的实际条目。两端按轴向坐标由小到大指定，和原配方 fixed、floating 顺序无关。右箭头表示承受轴的局部 +Z 载荷，左箭头表示 −Z，见本机帮助 Rolling Bearing Arrangement 的 Orientation。DB 背对背时低坐标端支持正向、高坐标端支持负向，压力中心向外。DF 面对面时相反。两端外圈均轴向固定，按目录单列轴承对置，不添加预紧。

```json
{
  "bearing_pairs": [
    {
      "shaft": 1, "kind": "tapered", "arrangement": "DB",
      "low": {"manufacturer": "Sample", "designation": "TaperedDemo"},
      "high": {"manufacturer": "Sample", "designation": "TaperedDemo"},
      "allow_envelope_change": true
    },
    {
      "shaft": 2, "kind": "angular_contact", "arrangement": "DF",
      "low": {"manufacturer": "Sample", "designation": "AngularDemo"},
      "high": {"manufacturer": "Sample", "designation": "AngularDemo"}
    }
  ]
}
```

- 用 romax_bearing 和 romax_bearing_options 确认型号、品牌、单列和类型。每根轴最多指定一对，同轴不可再指定 replacements。禁止改变内径。默认要求外径和宽度不变，显式开启 allow_envelope_change 后仍检查名义轴段、宽度和干涉。轴承中心位置不变。工具不会调整箱体孔、台肩、挡圈、垫片或配合，也不会校核锥轴承内外圈实际定位基准、游隙或预紧量。
- 原配方用于配置和 romax_native_verify（带同一 setup）。配置后的 recipe 记录实际选型和 positive/negative 支承方向，交给 romax_native_detail。ui.bearings 后一列记录对置端方向。原生空白创建、自动选型和 REXS 路径的适用范围不变。
- 某些圆锥滚子轴承的 isoTS16281ReferenceLifeSec 可能不可用。默认仍请求，缺项会使求解结果标记失败。核实后可显式设 setup.omit_tapered_reference_life=true，省略项目列入 omitted_results。保留其他轴承的该字段，不补值。目录警告仍会阻断，旧版挡边许可只适用于原 NU 流程。

## 详细建模与评级

调用 romax_native_detail，model 和 recipe 均来自同一次原生配置。以下为两个模数 2 mm 的假设示例。rate 默认为 true。无载建模需省略 case_name 并设 rate=false。非默认功率端偏置须同步传 design.port_offsets_mm。

```json
{
  "model": "runs/example/assembly.rnx",
  "recipe": "runs/example/recipe.json",
  "design": {
    "mounting": "simple_fixed",
    "case_name": "DemoLoad",
    "stages": [
      {
        "profile": "involute",
        "pinion_shift": 0.15,
        "pinion": {"addendum_mm": 2.3, "flanks": [
          {"side":"left","lead_crown_um":3,"lead_slope_um":0,"profile_crown_um":1,"profile_slope_um":0}
        ]},
        "wheel": {"addendum_mm": 1.7}
      },
      {
        "pinion_shift": 0.0,
        "pinion": {"addendum_mm": 2.0},
        "wheel": {"addendum_mm": 2.0, "flanks": [
          {"side":"right","lead_crown_um":3,"lead_slope_um":0,"profile_crown_um":1,"profile_slope_um":0}
        ]}
      }
    ]
  },
  "rate": true
}
```

1. 两级均为标准中心距的外啮合渐开线。齿数、模数、压力角、齿宽及螺旋角来自原模型和配方。pinion 是该级第一只齿轮，wheel 是第二只。输入第一轮无量纲变位系数，第二轮由 DT 解算并核对 x₂ ≈ −x₁。齿顶高是相对分度圆的实际径向长度，已含变位影响。工具按 dₐ = z mₙ / cos β + 2 hₐ 写入齿顶圆直径。齿根与刀具参数保留转换值。simple_fixed 表示简单支撑（无辐板）并与轴固连，适用于单独齿轮。整轴齿、非标准中心距、任意样条齿形和自定义刀具另需建模。
2. flanks 可指定默认齿的 left、right 或两面，各面分别传齿向鼓形、齿向斜度、齿廓鼓形、齿廓斜度，单位 µm。渐开线按评估极限。未列的齿面沿用现值。重开副本后检查齿形数据、简单支撑、指定修形及批处理部件和偏置。顶隙非正或成形直径至有效工作齿廓起点 SAP 的间距为负会停止。间距为正也需另查公差、齿厚、根切和实际干涉。
3. 评级以工程当前单工况和材料为准。调用 DT 齿轮工作表的运行命令，按级留存几何、工况和评级表。核对 ISO 6336:2019、工况、轮名、应力单位、汇总与明细。查看 ui.stages 中的 conditions 和 rating_messages，尤其检查温度、转矩、寿命、质量等级、应用系数、润滑剂和齿面载荷系数。默认 KHβ 不代表进行了加载齿面接触分析。当前流程没有把修形效果通过 LTCA 反馈到评级。
4. 只在 ok 和 rated 同时为 true 时使用 rating.rows。bending_mpa、contact_mpa 为实际齿根弯曲和接触应力，bending_safety、contact_safety 为无量纲 SF、SH。返回两项最小值，保留 Romax 的警告和判词。ratings.csv 可用 romax_gear_rating 回读，单位选 MPa。保存的 assembly.rnx 是评级前的详细模型，计算证据在同目录 JSON、CSV 中。仅计算成功不能认定满足设计要求。
5. 对同一详细模型传 existing_detail=true 和同一设计即可核对并复算。比较新变位、齿顶高或修形时从同一带载概念模型再次运行，每次在独立目录保留输入输出。不要把静力模板中的新载荷误认为已写回 RNX。检查 failure、log 和 stage*-geometry.json 诊断失败，unverified_model 不能作为已验证结果。
