# v0.7.0 柔性箱体与静态变形

本版在已有传动系上增加柔性箱体。几何来自用户提供的扁平 STEP 装配，支持保留在位的多个箱体实体。建模和求解均不需要 Abaqus。原生路径实测环境为中文 Romax DT 2022.1 build 39、交互式 Windows 桌面、已授权的 Romax FE 求解器和 Python 3.12。

## 安装和调用

在仓库根目录安装 `python -m pip install ".[desktop,housing]"`。按 README 设置 ROMAX_WORKSPACE、ROMAX_INSTALL 和 ROMAX_ENABLE_DESKTOP=1，重启 stdio 服务。用 `romax_status` 检查版本和依赖。所有输入均用工作区相对路径，仅使用可信 RNX 和 STEP 副本。大型装配需预留几分钟的客户端超时。

1. 先用 STEP 检查工具确认产品名。每个顶层零件必须有一个实体，名称唯一。轴线沿 CAD Y，安装孔沿 CAD X。所有坐标单位均为 mm。
2. 调用 `romax_housing`。下例给出参数结构，名称和孔位要替换为真实数模值。parts 选定壳体，bearings 指定需要识别的轴承，interfaces 选取其中一部分做刚性连接。只为实际参与耦合的座面设置刚性连接，避免无载连接人为提高刚度。
3. 检查返回的 seats、mesh、mapping 和输出 STEP。单一轴承须对应唯一的内孔，轴承和孔径、同心位置须在 0.01 mm 内，轴向覆盖超过轴承宽度一半。安装孔需与实体中的圆柱孔匹配。网格步长须足以表达孔、筋和薄壁。
4. 将返回的 folder 填到 `romax_housing_solve` 的 prepared 字段。传入已有载荷且只有一个工况的三轴两级 RNX，使用原生工具生成的 Shaft1..3、B1_..B6_ 命名，不能已有箱体。传动轴系应和 CAD 对齐。可选 offsets_mm 为各轴承内圈的轴向安装坐标，单位 mm，相对所属轴原点，非增量。修改只应用于作业副本。
5. 查看 summary.json 与原生消息。作业保留缩聚后的 assembly.rnx，重开求解，导出结果到独立 CSV。重开后在建模页双击箱体，再从分析页的 FE 菜单进入有限元模型静态变形。选择轴承偏移及唯一工况求解。不要假定 RNX 自动持久化了全部结果场。

### 参数示意

```json
{
  "step": "input/reducer.step",
  "design": {
    "parts": ["DemoBody", "DemoLid"],
    "bearings": ["A", "B", "C", "D", "E", "F"],
    "interfaces": ["A", "B", "C", "D", "E", "F"],
    "mounts": [
      {"centre_yz_mm":[50,30], "x_span_mm":[0,20], "diameter_mm":12},
      {"centre_yz_mm":[50,-30], "x_span_mm":[0,20], "diameter_mm":12},
      {"centre_yz_mm":[-50,30], "x_span_mm":[0,20], "diameter_mm":12},
      {"centre_yz_mm":[-50,-30], "x_span_mm":[0,20], "diameter_mm":12}
    ],
    "mesh_mm": 2, "young_mpa": 200000, "poisson": 0.30, "density_kg_m3": 7800
  }
}
```

```json
{
  "prepared": "runs/20250101-120000-housing-12345678",
  "assembly": "Drive",
  "model": "input/loaded.rnx",
  "offsets_mm": {"B1":15,"B2":95}
}
```

## 数据与边界

- 几何用 OCP 导出 housing.step，重新导入核对实体、面数、体积和包围盒。各实体表面沿三方向投票生成等距体素六面体，检查重叠、连通性、分件体积差和支承采样。上限 1800 万候选格、70 万实体单元。检查通过仍需人工复核局部特征。
- DT 全局坐标为 (−X, Z, Y)。单位方案选择 MPA (mm, N, tonne, K)。各壳体共享节点，均质线弹性。刚性 RBE2 分配座面位移，SPC1 固定孔壁三向平移。固定节点必须回读为零位移。求解只接受六处接口，DT 连接点与 STEP 对应轴承的中心和外径必须核对通过。
- `displacement.csv` 为 DT 原始节点位置、三向位移和转角。最大位移取实体网格节点，排除参考点。默认应力量表上限记录在 ui.stress_scale，切换图例后的 DT CSV 仍是位移。
- `centroid.csv` 由位移、等距八节点单元中心形函数导数和各向同性材料恢复等效应力，单位 MPa，坐标在原 CAD 系。它与 DT 显示的应力量表口径不同。要与其他求解器比较，应先统一网格、边界、材料和结果位置。
- 没有从零参数化生成箱体、自动生成第二传动支路、螺栓预紧、接触、局部圆角收敛和疲劳判定。支承偏置修改后仍需复核装配间隙、挡肩、轴承型号及配合。

## 独立对照

`housing_mesh` 还可在人工审核的本地验证目录生成 Abaqus 输入。此路径由开发者离线使用，要求 analysis.json 包含每工况每个座面的三向载荷。求解结束后可在该目录用 Abaqus Python 运行 housing_odb.py 核查 ODB、静力平衡和单元质心应力。两个 MCP 工具均不会启动 Abaqus。
