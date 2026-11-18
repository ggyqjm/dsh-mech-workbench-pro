# v176 ERC 规则表（本地查表 ERC）

- 日期：2026-11-14
- 数据源：v1.7.6 的 KiCad/SKiDL 符号审计评估稿（2026-11-14，全部结论为该稿实测；原稿随历史分支存档，见 git history）
- 适用仓库：`dsh-mech-workbench`（电路教学插图插件；工作副本路径不入库）

---

## 1. 摘要（采纳范围）

**采纳**：只借 KiCad 的 etype（引脚电气类型）语义，在我们自己的符号注册表上建立**本地查表 ERC**——每符号每引脚绑 etype（`scripts/schematic_symbols.py` 的 `_PIN_DEFS`，六值之内，导入期校验），对网表 spec 做网级规则匹配（`scripts/netlist_erc.py`，纯查表、无新依赖）。etype 语义本身不依赖 KiCad：官方 `.kicad_sym` 纯 Python 即可解析（评估稿 Q3 已证），自有符号直接自标。

**不采纳**（三条红线，理由见评估稿 Q2/Q5 实测）：

1. **不引入 SKiDL 运行时**（skidl 3.0.0 + schematizer 0.2.0）：G1 共射放大器实测默认参数 `RoutingFailure`，加 `retries=10, auto_stub=True` 后 3.7s 成功但 C1 与 R2 **完全重叠（0.00 mm）**、全图只有 2 段真实导线（其余靠 6 个 global_label），且 skidl 自带 ERC 对上述一切**零告警**——布局质量与电气检查完全脱节。
2. **不引入 kicad-cli 渲染链**：`.kicad_sch → KiCad 官方样式 PDF/PNG` 必须装 KiCad；`kicad-10.0.8-x86_64.exe` 安装包 **969.1 MB**（清华镜像 HEAD 实测 Content-Length 969,079,176 B），官方磁盘需求 up to 10 GB，GUI 画布要求 OpenGL 2.1+。教学机房分发面不可接受。
3. **不采用 .kicad_sch 交付格式**：本项目定位是**"教材插图生成"，不是 EDA 工程交付**；插图经我们自己的 spec→parse→embed→emit（mpl/tikz 双通道）出图，网表 spec json 是唯一的电气事实源，ERC 直接查它。

## 2. etype 六值集与 KiCad 实测值集的对应关系

我们采纳的六值（`schematic_symbols.ETYPE_VALUES`）：
`input / output / bidirectional / power_in / passive / no_connect`
引脚 flags 两值：`clk / invert`（不改 etype，只加端子标记：时钟三角 / 反相小圆）。

KiCad 实测三层值集（评估稿 Q3）：

- **Device.kicad_sym（9.0.4）实测 5 值**：`passive(2065) / input(99) / power_in(6) / power_out(2) / output(6)`，共 2,178 个 pin、533 个顶层符号；
- **6 库并集实测 11 值**（Device/power/Connector_Generic/Amplifier_Operational/74xx/Simulation_SPICE，均 9.0.4）：`bidirectional, free, input, no_connect, open_collector, open_emitter, output, passive, power_in, power_out, tri_state`；
- **KiCad 官方全集 14 种**；6 库中未出现的是 `open_drain / open_source / unspecified`（分布在 Analog/Comparator/Interface 等库）。

对应关系表（我们六值全部落在实测 11 值之内）：

| 我们的 etype | KiCad 同名 token | Device(9.0.4) 实测 | 6 库并集实测（计数） | 我们的用法 |
|---|---|---|---|---|
| `input` | input | 99 | 在（74xx 1513、Amplifier_Operational 494） | 门/触发器/数字块输入、运放 ± 端、晶闸管/IGBT 门极 |
| `output` | output | 6 | 在（74xx 585、Amplifier_Operational 225） | 门/触发器/数字块输出、运放输出 |
| `bidirectional` | bidirectional | 0（Device 未出现） | 在（74xx 120、Simulation_SPICE 3） | Bus 两端、port 端口、TG 主端 |
| `power_in` | power_in | 6 | 在（power 库 100、74xx 342、Amplifier_Operational 263） | ground/Rail/IC gnd、U 的 vcc/vee（字形内） |
| `passive` | passive | 2065 | 在（Connector_Generic 15506） | 二端无源件、BJT/MOS/JFET 主端、独立源两端（KiCad Battery/SPICE 源实测同为 passive） |
| `no_connect` | no_connect | 0（Device 未出现） | 在（Amplifier_Operational 118、74xx 6） | NC 标记专用（kind=NC） |

**KiCad 有而我们未采纳的 8 值及归并口径**：`power_out`（并到"网内无源"判据，见 ERC-03）、`tri_state`（归并到 output；三态性由 kind=TRI 承载，见 ERC-05）、`open_collector / open_emitter / open_drain / open_source`（归并到 output；OC 缺上拉在评估稿中属"半可判"，本期不实现）、`free / unspecified`（不使用）。

## 3. ERC 规则表

规则引擎 = 对每个网络收集引脚 etype 集合后套查表规则（KiCad ERC 同思路）。etype 查表入口：`kind → pin_defs(kind)`（`scripts/schematic_symbols.py`）；IC/Block 动态引脚用 `_etype_for_pin()` 推断（与导入期校验同口径）。

| 规则 ID | 名称 | 判据（网级查表） | etype/kind 依据 | 严重级 |
|---|---|---|---|---|
| ERC-01 | 两 output 短接 | 同一网 ≥2 个 etype=`output` 引脚（门/运放/触发器输出并联） | output×output 不可并联；六值集无 OC/三态豁免口径（tri_state 已归并 output，见 §2），确需并联须人工豁免 | 错误 |
| ERC-02 | 输入悬空 | etype=`input` 引脚所在网只有它自己 1 个引脚（无任何其他引脚/标记挂网） | input 独网=未接入驱动；flags（clk/invert）不改变判定 | 警告 |
| ERC-03 | power_in 缺驱动（网内无源） | 网内含 etype=`power_in` 引脚，且网内除 `power_in`/`no_connect` 外无任何其他 etype 引脚（无 passive/output/bidirectional 脚挂网） | KiCad 用 power:PWR_FLAG（实测 etype=`power_out`，6 库唯一 1 例）标记电源网已驱动；我们无 power_out 值，以"网内无任何源/器件脚"近似"缺驱动" | 警告 |
| ERC-04 | no_connect 误接 | etype=`no_connect` 引脚所在网引脚数 ≥2，或 NC 标记（kind=NC）节点上有器件/走线连接 | KiCad no_connect 语义：NC 脚必须保持孤立 | 错误 |
| ERC-05 | 三态与地直连 | kind=TRI 的 out 引脚（etype=`output`）所在网同时含 ground/Rail（etype=`power_in`）引脚 | 三态性六值集表达不了，由 kind=TRI 承载；三态输出与电源轨直连必为接线错误 | 错误 |
| ERC-06 | 无源脚悬空 | etype=`passive` 引脚所在网只有它自己 1 个引脚 | passive 独网=器件只接一脚（电阻/电容/三极管单脚悬空）；按评估稿"可判(弱警告)"落提示级 | 提示 |

评估稿中"⚠️ 半可判"的 **OC/OD 总线缺上拉**（能看见网上有无 passive，但上拉阻值/方向不知）本期不实现，列为 backlog。

### 3.1 "判不了"清单（明确超出 etype 能力，靠预言机与人审兜底）

以下错误类别 etype **判不了**（评估稿 Q4 总规则表实测结论），由渲染级预言机与人审兜底，不进入 `netlist_erc.py` 规则集：

| 判不了的错误 | 原因（etype 视角） |
|---|---|
| RC/任何**取值错误** | etype 无值域信息 |
| 电解电容/二极管/LED/电池**极性反接** | 两脚同为 passive，+/− 在图形层不在 etype |
| BJT **C/E 互换**、MOS/JFET **D/S 互换** | C/E、D/S 同为 passive，对称 |
| 运放 **IN+/IN− 互换**、门对称输入互换 | 两脚同为 input，对称 |
| **拓扑接反**（分压 R 上下互换、Cin/Cout 互换、反馈接错点） | 连通性正确、etype 正确，语义在拓扑层 |
| 电压/电流源**方向或数值错** | 独立源符号引脚全是 passive（Simulation_SPICE 实测） |
| 电平/阈值/时序/驱动能力 | 非静态连接域 |

## 4. `scripts/netlist_erc.py` 用法与规则-代码对照

脚本由主线任务实现，接口约定如下（纯查表、无新依赖：只 import 标准库 + `scripts.schematic_symbols`，不装 skidl/kicad）：

```text
用法：python scripts/netlist_erc.py <spec.json> [-o violations.json]

输入 = 我们的网表 spec json（schematic_v2 解析口径：netlist 元素
       type/name/nodes|pins/value/params + ground 等）；
输出 = 违规清单 json（ violations 数组 + summary 摘要，字段以实现为准）
退出码：0 = 无违规；1 = 存在"错误"级违规；2 = 仅有"警告/提示"级违规
```

规则-代码对照表（数据全部来自 `scripts/schematic_symbols.py` 的查表结构）：

| 规则 | 查表键 | 代码入口 |
|---|---|---|
| ERC-01 双 output 短接 | `etype == "output"` 计数 ≥2 / 网 | `pin_defs(kind)`（`_PIN_DEFS`，导入期 `_validate_registry` 保证每引脚必绑） |
| ERC-02 输入悬空 | `etype == "input"` 且单脚网 | 同上；网归并按 spec 的 nodes/pins |
| ERC-03 power_in 缺驱动 | 网内含 `power_in` 且无 `passive/output/bidirectional` | `ETYPE_VALUES` 六值集；独立源（V/I/VAC）两端为 `passive`，挂网即视为有源 |
| ERC-04 no_connect 误接 | `etype == "no_connect"` 有邻 | kind=NC 的 `pin_defs`；NC 引脚网度 ≥2 |
| ERC-05 三态与地直连 | kind=TRI 的 out 网 ∩ {ground, Rail} | `REGISTRY` kind + `MARKER_KINDS`（Rail/TP/Probe/NC 为单节点 marker） |
| ERC-06 无源脚悬空 | `etype == "passive"` 且单脚网 | `pin_defs(kind)` |
| 动态引脚 etype | IC/Block 的 params 引脚 | `_etype_for_pin()`（out/q/vcc/clk/d… 前缀推断，与校验共用口径） |

实现红线：不在脚本里复制 etype 表——一律经 `schematic_symbols.pin_defs()` 查表，保证注册表、校验、ERC 三处单源。

## 5. 引用（评估稿与关键实测数字）

- 评估稿：`eval-kicad-skidl.md`（v1.7.6 符号审计存档，见 git history；2026-11-14，实验环境 Windows 10 x64，Python 3.13.15，全程无 KiCad、无 kicad-cli）
- Device.kicad_sym（KiCad 9.0.4 tag）：2,217,691 B，533 个顶层符号，**2,178 个 pin**，etype 5 值 {passive 2065 / input 99 / power_in 6 / power_out 2 / output 6}；8.0.9 对照（2436 pin / 595 符号）值集一致
- 6 库并集 11 值 = {bidirectional, free, input, no_connect, open_collector, open_emitter, output, passive, power_in, power_out, tri_state}；KiCad 官方全集 14 种，6 库未出现 open_drain / open_source / unspecified
- kicad-10.0.8-x86_64.exe = **969.1 MB**（清华镜像 HEAD：Content-Length 969,079,176）；arm64 944.5 MB；9.0 系列页面 1.1 GB（9.0.9 详列 918.7 MB）；官方磁盘需求 up to 10 GB；GUI 画布需 OpenGL 2.1+
- skidl 3.0.0 + schematizer 0.2.0：无 KiCad 可出 .kicad_sch（14,958 B 最小例）/ .net / .svg；G1（11 元件）默认 RoutingFailure，`retries=10, auto_stub=True` 3.7s 成功后 C1/R2 完全重叠（最小间距 0.00 mm）、仅 2 段导线 + 6 个 global_label，skidl ERC "No errors or warnings" 零告警
- `generate_pcb` 依赖 pcbnew（随 KiCad 安装），实测失败："Could not find KiCad installation to import pcbnew module."
- power:PWR_FLAG 引脚 etype=power_out（power 库 6 库中唯一 1 例）——KiCad 电源网驱动模型，对应本表 ERC-03 的归并说明
