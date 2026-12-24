# Romax MCP

**v0.10.0** · Windows · Romax DT 2022.1 · 40 MCP tools

The examples use synthetic inputs. Supply your own models, catalogue selections and operating limits. No vendor software, licensed data or analysis results are bundled.

示例仅用于说明接口。请在本机核对目录型号、几何、工况和验收条件，切勿将真实工程文件放入代码仓库。

[v0.10.0 · 多工况强度与共箱全场校核](SWEEP.md) · [v0.9.0 · 单侧校核与双电机共箱](TWIN.md) · [v0.8.0 · 轴系校核、轴承载荷谱、齿面修形与中文报告](REVIEW.md) · [v0.7.0 · 柔性箱体与静态变形](HOUSING.md) · [v0.6.0 · 详细齿轮、ISO 评级与对置轴承](DETAIL.md) · [原生材料赋值、轴承替换与加载求解](CONFIGURE.md) · [约束选型与材料候选](SELECTION.md) · [原生装配与已知问题](NATIVE.md)

Local stdio tools for **Romax DT 2022.1 on Windows**. An agent can generate a parallel-shaft REXS model, use an interactive desktop to save an RNX copy, inspect the saved assembly, and run numerical studies on an analysis-ready model. This independent project has no affiliation with Hexagon.

[中文使用说明](#中文使用说明) · [Example train](examples/single-stage.json) · [Smoke test](examples/verify.py)

## Scope

| Workflow | Inputs | Evidence returned |
| --- | --- | --- |
| Multi-point checks | Detailed branch RNX or solved twin housing, 1–12 named points per study | Independent DT solves, governing cases, restart, support slopes and Chinese PDF with comparable FE maps. See [sweeps](SWEEP.md). |
| Twin drive | Symmetric three-shaft recipe, two independent motor inputs and twelve housing seats | Six shafts, four meshes, coupled housing deflection, stage forces and paired support loads. See [dual drive](TWIN.md). |
| Transmission checks | Native three-shaft model, matched control XML and optional detailed gear rating | Shaft stresses, support-relative deflections, Goodman screening, bearing damage, LTCA grids and Chinese PDF. See [review](REVIEW.md). |
| Housing | Named STEP parts, bearing seats and X mounts, then a preloaded three-shaft RNX | Housing STEP, CHEXA, six checked interfaces, reopened RNX, DT nodal displacement and recovered centroid stress. See [housing](HOUSING.md) for the optional dependencies. |
| Geometry | Flat STEP assembly with one root | Product names, transforms, solid bounds and Y-parallel cylinder measurements |
| Assembly | Explicit train JSON or REXS 1.4 | New REXS, import messages, RNX and assembly readback for generated trains |
| Native assembly | Three parallel shafts and two cylindrical stages, Chinese UI | New unloaded RNX, optional materials, floating NU bearings, power ports, static solve and readback on copies |
| Static analysis | A configured RNX and corresponding Romax batch XML | Request and response XML, native log, exceptions, JSON and long-form CSV |

These workflows have different prerequisites. A STEP file alone does not establish tooth design, stiffness, material or duty cycle. Use `romax_pipeline` for an unloaded concept assembly or `romax_loadcase` for a fresh assembly with one operating case, bearing loads, speeds and gear displacements. The latter requires the Chinese UI and active desktop. A configured project with its own control XML can also run directly with `romax_run`. The included live study uses the industrial example from your installation. It never applies example loads to your design.

## Quick start

Use a trusted Windows checkout, Python 3.12 and a local licensed Romax DT installation. The CLI and desktop importer were tested with the Chinese UI, DT 2022.1.0 build 39. Other versions and UI languages are unverified. Run from the repository root in PowerShell.

```powershell
python -m venv .venv
$python = (Resolve-Path .\.venv\Scripts\python.exe).Path
& $python -m pip install ".[desktop,housing,report]"
$env:ROMAX_INSTALL = 'C:\Program Files (x86)\RomaxSoftware\Romax DT 2022.1'
$env:ROMAX_WORKSPACE = Join-Path $HOME 'RomaxMCP'
$env:PYTHONUTF8 = '1'
& $python examples\verify.py design
```

Adjust `ROMAX_INSTALL` to the directory containing `RomaxDT.exe`. Use a workspace outside the checkout. The base package includes the MCP server, batch runner and REXS generation. The `desktop` and `cad` extras add Windows controls and OpenCASCADE respectively. The design check works without Romax, skipping the vendor XSD when unavailable. The training sample uses illustrative stiffness values.

### Register with Codex

```powershell
$env:ROMAX_ENABLE_DESKTOP = '1'
$launcher = (Resolve-Path .\run_server.py).Path
codex mcp add romax --env "ROMAX_INSTALL=$env:ROMAX_INSTALL" --env "ROMAX_WORKSPACE=$env:ROMAX_WORKSPACE" --env "ROMAX_ENABLE_DESKTOP=$env:ROMAX_ENABLE_DESKTOP" --env "PYTHONUTF8=1" -- "$python" "$launcher"
codex mcp get romax
```

Set `startup_timeout_sec = 45` and `tool_timeout_sec = 1800` under `[mcp_servers.romax]` in the active Codex configuration. Open a new chat and request `romax_status`. The server uses stdio and opens no MCP network port. Other clients can use the same Python executable, absolute launcher path and environment. A regular wheel installation also provides the `romax-mcp` console command. To disconnect from Codex run `codex mcp remove romax`.

### Test paths

```powershell
& $python -m unittest discover -s tests -v
& $python examples\verify.py assembly
& $python examples\verify.py study
```

Unit tests run without Romax. The last two commands start real jobs and may use a license seat. Assembly needs an unlocked interactive Windows session. It opens a dedicated application instance and can briefly take focus. Keep that window free of manual input. The native `-batchRun` solver works independently of the importer. `ROMAX_ENABLE_DESKTOP` defaults to off. Disable it for batch-only use.

### Loaded teaching model in 0.2.0

Run `& $python examples\verify.py loadcase` with desktop access enabled. The script looks up Koyo 6204 and 6206 in the local catalogue, sets bearing seats and power ports on a teaching pair, creates a duty cycle entry, saves an isolated RNX and requests a static solve. Its loads are synthetic. It stops when a catalogue entry or required control is unavailable.

The 40 tools include read-only bearing and material searches. DT 2022.1 ignores material references on REXS import. Use romax_native_detail on a native two-stage model to convert and run ISO 6336:2019. The separate CSV reader only parses exported values. A successful static solve establishes numerical output for the model and assumptions supplied. Check rating data, warnings and applicability independently.

## 中文使用说明

先调用 `romax_status` 看安装路径、工作区和依赖。所有文件参数使用工作区相对路径，输出保存在 `runs/` 下的独立目录。首次操作建议按以下顺序验证。

1. 将 `examples/single-stage.json` 复制到工作区，用 `romax_pipeline(recipe="single-stage.json")` 验证新建装配。也可直接提供 `train` 对象，两个参数二选一。返回的 `import.model` 是新工程，`report` 指向核对报告。
2. 调用 `romax_prepare_example(with_power=true)` 得到本机算例副本及控制文件。运行 `romax_template` 确认变量 0 对应输入功率，再对同一对文件调用 `romax_study`，使用 `[{"0":1000},{"0":2000}]`。数值采用原始接口单位。英文版可尝试传入 `input_assembly="Input Shaft Assembly"`。
3. 实际工程先在 Romax 中完成材料、轴承、连接和载荷定义，并从该工程导出 Batch Running XML。模型和模板放入工作区，先跑一个基准工况，确认结果后再扫参。请保留标准版本、单位设置和设计依据。

| 工具 | 用途 |
| --- | --- |
| `romax_status` / `romax_files` / `romax_read` | 检查环境、列出最近 100 个文件、分段查看工作区 JSON、CSV 或日志 |
| `romax_step` | 用 OCP 读取单根、平铺 STEP，输出 JSON。圆柱面统计不能直接确定齿数和齿形 |
| `romax_design` / `romax_rexs` | 按参数生成 REXS 1.4，检查引用及可用的本机 XSD |
| `romax_import` | 导入自包含的 REXS 1.4 并另存新 RNX。默认遇警告中止。只有明确接受警告时才传 `allow_warnings=true` |
| `romax_parts` | 从 RNX 副本读取 `parts`。先查 `.`，后续路径使用反斜杠并保留名称里的空格 |
| `romax_pipeline` | 串联设计、导入、保存、两轮回读，检查本工具生成的轴、齿轮和刚度支承的名称、类型与数量 |
| `romax_prepare_example` / `romax_template` | 复制本机工业齿轮箱示例，检查模板中数字变量的序号、名称、单位类别及结果字段 |
| `romax_run` / `romax_study` | 运行单次静力分析或 1–30 组工况。每组使用独立副本，遇到首个失败即停 |
| `romax_bearing` | 按型号和可选目录名查本地轴承库，以 mm 返回内径、外径和宽度 |
| `romax_material` | 按 `gear` 或 `shaft` 和名称片段查材料库，返回原始属性，`assigned=false` 表示没有写入工程 |
| `romax_validate` | 检查目录匹配、轴承座、双向轴向约束、同轴零件轴向重叠、中心距及功率接口 |
| `romax_loadcase` | 新建设有一个工况的 RNX，回读对象并生成控制 XML。设 `solve=true` 进行静力分析 |
| `romax_results` | 读取单次 `summary.json` 或批量 `study.json`，按 `next_offset` 分页，保留失败工况及缺失字段 |
| romax_branch_sweep / romax_housing_sweep | 详细支路逐点校核齿轮与轴，双电机共箱逐点导出位移与恢复应力 |
| romax_sweep_resume / romax_sweep_report | 复查已完成点并续算失败点，生成中文报告、疲劳裕量和支承倾斜表 |
| `romax_native_detail` | 在原生副本中生成详细渐开线、设置变位、齿顶高和左右齿面修形，重开回读并按已有工况执行 ISO 6336:2019，可单独复算 |
| `romax_gear_rating` | 解析已有齿轮评级 CSV，返回应力及安全系数，不启动评级计算 |
| `romax_bearing_options` / `romax_select` | 按尺寸、轴承类型和设计约束筛选，记录材料候选 |
| `romax_native_plan` / `romax_native_build` | 规划、从空白工程建立无载三轴两级模型 |
| `romax_native_configure` | 在无载原生 RNX 副本上配置齿轮和轴材料、轴承、功率端、工况，可选静力求解 |
| `romax_native_verify` | 按配方和可选 setup 核对部件、偏置，可选重开检查界面 |

### 原生建模与带载分析

无需导入时，按 [选型](SELECTION.md)、[空白建模](NATIVE.md)、[配置与求解](CONFIGURE.md) 的顺序操作。对已加载的模型使用配套的控制文件和 `romax_study` 扫描工况。只有无载原生模型可作为配置输入。配置后的模型应保存原始配方、setup、警告和结果缺项记录。

### REXS 导入与带载分析

1. 调用 `romax_bearing(designation="6204", manufacturer="Koyo")`。此导入流程支持径向深沟球轴承。按目录原样填写 `manufacturer` 和 `designation`。把座位处的轴段直径和长度与目录尺寸核对。在轴的 `supports` 中，每个目录轴承使用下列格式，替代该位置的刚度值。轴向安装方向取 `both_directions`、`no_direction`、`positive` 或 `negative`。这些安装条件需要有设计依据。

```json
{"x":12,"width":14,"manufacturer":"Koyo","designation":"6204","bore_mm":20,"od_mm":47,"axial":"both_directions"}
```

2. 在传动参数顶层提供 `ports`，例如 `{"input_x":0,"output_x":110}`。两值是第一根轴输入点和最后一根轴输出点的全局 X 坐标。用 `romax_validate` 检查 `ready_for_loadcase`。直径与间隙之比超过 100 时会提示复核，这是工具的筛查阈值。它不能代替 Romax 的网格或几何检查。
3. 以下是 `romax_loadcase` 的完整调用参数示例。先将自己的带接口配方存为工作区内的 `inputs/demo.json`，或用 `train` 对象替换 `recipe`。若要直接运行自带教学流程，使用上方的 `examples/verify.py loadcase`。

```json
{
  "recipe": "inputs/demo.json",
  "load": {"name":"PointA","speed_rpm":1000,"torque_nm":1,"duration_h":1,"temperature_c":70},
  "solve": true
}
```

4. 工具只在新导入模型的空载荷谱上添加一个工况，要求界面单位为 rpm、Nm、hrs、C，输入转速和扭矩均取正值。REXS 只创建功率接口，载荷值由本地脚本写入。导入警告、目录轴承降级或回读对象不匹配会阻止后续计算。检查 `import`、`assembly_report`、`ok` 和 `solved`。RNX 是求解前的副本，数值结果在独立计算目录。
5. 用 `romax_template` 检查返回的 `template`。把同一组 `model`、`template` 传给 `romax_study`，另传 `operating_points` 数组，每项采用上面的 `load` 格式并使用不同名称。按工况复制模型，名称用于标识 JSON 行，原工况名保持不变。程序按照本版模板使用 N·m、转每秒、秒和 K。其他模板可继续使用 `cases` 和原始变量序号，两种参数互斥。
6. `romax_results` 保留原始字段，对 `speedRotation` 下的 `speed` 另给 rpm，对支持的秒制寿命另给小时。默认提取 ISO 281 基本额定寿命和 ISO/TS 16281 基本参考寿命。开启 `modified_life` 后，若修正寿命不可用，整次请求标为失败，仍可查看有效数值。轴承静安全系数、齿轮安装位置位移和啮合力都不能代替齿轮强度校核。

### 读取已有齿轮评级

`romax_gear_rating` 接受 UTF-8 逗号分隔表，参数为工作区文件 `file`、来源报告的 `pressure_unit`（`Pa` 或 `MPa`）以及注明版本的 `standard`。所需字段来自本机 Gear Rating Results 数据集。实际报表若使用翻译列名或其他格式，先核对字段与单位。

```text
Dutycycle_name,Loadcase_name,Gear_name,GearMesh_name,GearRatingResults_actualBendingStress,GearRatingResults_actualContactStress,GearRatingResults_safetyFactorInBending,GearRatingResults_safetyFactorInContact
```

本工具保留用户提供的标准名称，将应力统一换算为 MPa。用 `romax_native_detail` 运行评级，返回的 CSV 可传给这个工具再读，单位选 MPa。

### 建模与计算边界

- 参数格式见 [single-stage.json](examples/single-stage.json)。轴线平行全局 +X，`origin` 为轴起点，`sections` 逐段给出长度和外径。各支承与啮合中心的 `x` 均为全局坐标。长度用 mm，角度用度，刚度用 N/m。每级连接相邻两根轴，齿轮螺旋角相反。支持 2–12 根实心台阶轴和外啮合概念齿轮。`Ground` 只用于连接支承外侧，不含箱体有限元。
- `delta_mm` 是实际中心距与参考中心距的差值，需要结合变位和实际设计审查。回读仅查装配对象。几何干涉、接触、材料、工作齿形、承载能力均需单独验证。
- 模板限数字变量、无参数的 `resultsAndExceptionsClear`、`runStaticAnalysis`、`runStaticAnalysisNotify` 和简单结果。模板中的模型路径会替换成副本路径。优先使用自包含 RNX，SSD 兼容性未验证。外部依赖不会自动复制。
- `overrides` 和 `cases` 按当前模板从 0 起的字符串序号给值。更换模板后重新读取序号。CSV 保留原始单位类别和数值。齿根应力、安全系数、寿命和变形取决于模板、分析类型和许可，未验证的输出不能据此判定合格。
- 只使用可信本地文件。工作区约束不能隔离厂商软件自身在打开模型时可能读取的外部资源。模型名、路径和运行信息可能进入日志。不要把运行目录、许可证、数据库或厂商示例放入公开仓库。

### 故障定位

`ok=false` 时查看对应任务目录的 `desktop.log`、`batch.log`、`summary.json`、`output.xml`。缺值、字段不匹配、失败异常或进程异常退出都会标记为失败。文件对话框会检查路径是否稳定，导入不成功时检查是否有新模态提示。若 WPF 字体初始化失败，检查 `SYSTEMROOT` 和 `WINDIR`。MCP 子进程在缺少 `WINDIR` 时会尝试从 `SYSTEMROOT` 补齐。长批次应根据客户端超时拆分。禁止把 REXS 直接作为 `-batchRun` 的模型参数。

在 DT 2022.1.0 build 39 中文环境中，保存后关闭独立窗口时，Windows 应用程序日志多次记录了辅助进程 `RomaxXF.exe` 的 `System.ObjectDisposedException`（`IServiceProvider`）。延迟关闭未消除此问题。导入返回的 `exit_code` 只反映主进程 `RomaxDT.exe`，`import_errors` 和 `import_warnings` 只反映 REXS 导入对话框。使用 `romax_pipeline` 核对实际保存的装配，检查 `ok`、`missing`、`unexpected` 和 Windows 事件日志。独立回读成功无法证明辅助进程退出正常。

## References

- Installed Romax DT Help, *Batch Running*, *Batch Running Configuration* and *Import REXS file*.
- [REXS 1.4 specification](https://spec.rexs.info/1.4/en/root-basic-concept.html)
- [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk)

Vendor software, schemas, examples and private engineering data are excluded. No license to redistribute third-party assets is granted.
