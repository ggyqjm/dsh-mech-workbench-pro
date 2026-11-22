# REPORT v1.11.0（生图机制升级 · S1–S11）

> 任务书：`_archive/任务-Trea-v1.11.0-生图机制升级.md`（M1–M10）。
> 分支：`fix/v1110`（仅本地提交；tag 等总验收后打）。
> S1 检查点报告保留在 `REPORT-v1.11.0-S1.md`；本文是版本终稿。

## 0. 结论

- S2–S10 主体已由用户逐张验图签署；S11 修完用户新发现的两条（NOT 尺寸、NAND_HA 台阶）后进入终验。
- 全量离线回归：**70/70 通过、0 跳过、0 失败**（详见 §7）。
- 两条存量债务（M1 半格量化、M9 坐标类 hint）本轮**按任务书"先登记、不删"冻结**，并在此写清"未完成 + 计划"（§8）。

## 1. 交付内容（按阶段）

| 阶段 | 内容 | 关键判据/变异 |
|---|---|---|
| S1 | M2 车道制（异网干道 ≥0.5 格） | `wire-parallel-foreign` / MUT-G10 |
| S2 | M5 标签规则（位号离框、电源标签贴符号、压导线） | `des-on-body` / `label-port-distance` / MUT-G13/G14 |
| S2b | 数电皮肤默认 ANSI（IEC 保留）+ 线宽/锚点/后弧/间距 | `stroke-width-uniform` / `lead-anchor-on-outline` / `xor-lead-on-rear-arc` / `gate-pitch-fixed` / MUT-A1..A4 |
| S3 | M3 教材三列 + barycenter 行序 | `gate-col-misaligned` / `gate-row-uneven` / MUT-G11 |
| S4 | M4 去 dogleg（Hanan 最短正交保守替换） | `net-detour` / MUT-G12 |
| S5 | M6 页面按物理尺寸判 | `span_cm` / `page-too-wide` / `page-too-narrow` |
| S6 | `wire-near-body`（导线离门体 ≥0.5 格）+ U 桥/标签带避让 | MUT-G19 |
| S7b | cell 0.90（教材比例尺）+ 页宽单一口径 + `gate-parity` | MUT-G20 |
| S8 | M7b 模板坐标通道 `build_drawing` + inverting_amp 教材摆法 | 预言机/电气/几何 + IR 纯净 |
| S9 | M1 半格量化存量 + M8 ELK 他证 + M9 hint 预算/layout_mode | MUT-G9 / MUT-G18 / ELK 18/18 |
| S10 | 全量回归 + 总览图 | 70/70 |
| S11 | NOT 纳入 band/parity、页宽下限 3.3；`wire-step` 判据与清零；M1/M9 gap 落档 | MUT-G11b / MUT-G20 / MUT-G9 |

## 2. S11①：NOT 尺寸（用户复核后的修法）

问题：NOT 内容只有 3.66 格，被 4.0cm 页宽下限放大到 cell 1.091（超出 0.80–1.00 band），且不在 parity 批次里，门比 NAND_HA 大 1.37 倍。

修法（按用户指定）：
- 页宽下限 **4.0 → 3.3cm**（`DIGITAL_PAGE_MIN_CM` 与 `page_findings` 同步）。
- **全部 5 张图（含 NOT）**进 `cell_cm band` 与 `gate-parity`；parity 的锚点改为 **cell_cm**（cm/格）——NOT 符号只有 0.5 格宽，拿外接框宽跟 AND 的 1.0 格比是符号族差异，不是尺寸差异。
- 页宽 <3.3cm 时**不再缩放门体**，改为加白边补到 3.3cm（`compile_tex(..., border_pt=...)`）。
- 数字图统一 **750dpi** 导出：3.3cm 页宽 → ~975px，守住"PNG≥900px"硬门，同时不让 cell 被抬。

实测（S11 门体尺表）：

| 皮肤 | 图 | 内容格数 | cell_cm | 门体宽cm | 页宽cm |
|---|---|---:|---:|---:|---:|
| ansi | HA | 4.51 | 0.900 | 0.900 | 4.06 |
| ansi | FA | 11.86 | 0.844 | 0.844 | 10.01 |
| ansi | VOTER | 9.93 | 0.900 | 0.900 | 8.94 |
| ansi | NAND_HA | 12.62 | 0.794 | 0.794 | 10.02 |
| ansi | **NOT** | 3.69 | **0.900** | 0.540 | 3.32 |
| iec | HA | 4.58 | 0.900 | 0.900 | 4.12 |
| iec | FA | 12.02 | 0.833 | 0.833 | 10.01 |
| iec | VOTER | 10.09 | 0.900 | 0.900 | 9.08 |
| iec | NAND_HA | 12.70 | 0.789 | 0.789 | 10.02 |
| iec | **NOT** | 3.67 | **0.900** | 0.450 | 3.30 |

- `gate-parity`（cell_cm max/min）：ansi **1.134**、iec **1.141**，均 ≤1.15。
- MUT-G20：单图强改 1.4 → 比值 1.763，真红。

## 3. S11②：`wire-step`（0.1 格以内横向错位台阶）

判据（`layout_rule_cases.wire_steps`）：同一网络里，长度 `0<L<0.1` 格的一段，其两端各接同向长段、且存在 `0<横向偏移<0.1` 格 → blocker。
- 共线切分（x 或 y 恒定、无横向偏移）**不算**——VOTER 的 6 处短段属此类。
- 实测 FA 的 1.14pt 短段是垂直干线在 T 形分叉处被切分，没有横向偏移；S11 的**共线合并**把它消除，不是当台阶处理。

清零实现（terminal-first）：
1. **引脚行净距**（放在干道需求之前）：门体高 0.7 + 输入偏移 0.175 + 障碍外扩 0.5 = 1.025；当相邻列门中心距为 1.0 时，下方门输入行只有 0.475 格净距，Hanan 网格会在"障碍边界行"和"引脚行"之间补 0.025 格台阶。把受影响的门整体平移 ≤0.05 格（NAND_HA 的 G3 下移 0.025），使引脚行恰好落在 ≥0.5 净距上。
2. **同网共线碎段合并**：只在"度为 2 的共享端点"合并；门端子/器件引脚点、T 形/十字分叉点一律保留端点，避免预言机连通性（共享端点）与结点黑点被破坏。
3. E3 健壮性：`fork_point` 原先只取"第一个 ≥3 端点"，合并后可能先撞到门输出脚（按 S5 不画点）。改为取分量内**全部非门端子分叉点**，每个都必须在墨迹里有结点黑点。

实测：HA/FA/VOTER/NAND_HA × ansi/iec **wire-step=0**；MUT-G11b（注入 0.05 格台阶）真红。

附带修复（由本轮判据暴露）：
- `ansi_skin_cases.pitch_errors`：terminal-first 的 ≤0.05 格整门平移会改变同列行距。**不放松阈值**：drawing 的 block 下发 `row_shift` 记录补偿量，行距判据改为 `2.0 + Δrow_shift`，容差仍 **0.005 格**；未登记的行移/拉伸照红（新增 **MUT-G21**：单门 y+0.05 未登记 → 2.05≠2.0 红）。MUT-A4 横移 2 格仍红。
- `digital_electrical` E3：`fork_point` 只取第一个 ≥3 端点，合并后可能先撞到门输出脚（S5 不画点）；改为取分量内**全部非门端子分叉点**逐个查点。
- 符号校样：非 `digital_gates` 布局的 IEC 矩形门补输出反相泡（否则 AND/NAND 字节同形）；门类缩略图按实际门体 bbox 裁 40pt pad（原 12pt 切掉泡）。
- MUT-G20 改为**端到端实测**：渲染时临时把 `DIGITAL_CELL_CM=1.4`，用该次渲染的 `ink_cell_cm`（实测 1.400）回填批次再判 parity（1.763），不再硬编码 1.4。

M1 存量随共线合并下降（同判据口径）：

| 图 | 改前（ansi/iec） | 改后（ansi/iec） |
|---|---:|---:|
| HA | 18 / 14 | 18 / 14 |
| FA | 64 / 45 | **35 / 27** |
| VOTER | 107 / 83 | **43 / 39** |
| NAND_HA | 59 / 55 | **31 / 31** |
| 8 图合计 | 445 | **238（-47%）** |

## 4. M8 ELK 他证（六图）

`tools/elk_layout.mjs` + vendored `tools/vendor/elk.bundled.cjs`（elkjs 0.9.3；无 npm，随仓库带，仅测试用，不进运行时）。反馈环先断回边（L3 断 `U2→U1`）。

| 图 | 层(我/ELK) | 交叉(我/ELK) | 门-门总长比 |
|---|---|---|---|
| HA | 1/1 | 0/0 | 1.000 |
| FA | 3/3 | 0/0 | 0.551 |
| VOTER | 3/3 | 0/0 | 0.630 |
| NAND_HA | 3/3 | 0/0 | 0.448 |
| L3 | 2/2 | 0/0 | 1.000 |
| L5 | 1/1 | 0/0 | 1.000 |

缺 Node/ELK 时显式打印 `SKIP：未做 ELK 他证`，不冒充绿。

## 5. M9 IR 审计

- `layout_mode`：tikz `grid` / `template:<id>`；mpl `auto` / `manual`（`spec.nodes`）。mpl 的 `data.layout` 仍是坐标表（旧契约），标记放在新增 `data.layout_mode`，不破坏现有调用。
- `layout-hint-budget`：>2 warning、>4 blocker；`MUT-G18`（给 HA 塞 3 个 hint）真红。
- 模板命中图坐标类 hint = 0。

## 6. 模板坐标通道（S8）

- `schematic_templates.build_drawing(id, params) -> drawing`（与 `grid.embed` 同构）；`spec` 里只有 `template`+`params`，坐标是模板注册表内部资产。
- `inverting_amp`：Vin 左侧进、R1 水平接反相端、Rf 上方反馈、同相端经 R2 接地、输出在右；端子落在 circuitikz 运放真实锚点上（`exact_anchors`），引线水平/竖直。
- `template_cases`：29→31 项（+R1/Rf/R2/输出/IR 纯净、layout_mode），预言机 A/B、电气全绿。

## 7. 门禁（S11 后）

| 用例 | 结果 |
|---|---|
| `layout_rule_cases` | **75/0**（M1 存量 + MUT-G9、wire-step + MUT-G11b、M9 + MUT-G18、layout_mode） |
| `digital_gate_cases` | **211/0**（含 NOT band/parity、MUT-G15/G20 端到端） |
| `digital_logic_cases` | **103/0**（E3 fork_points 修后） |
| `digital_pipeline_cases` | 36/0 |
| `layout_oracle_cases` | 18/0 |
| `template_cases` | 31/0 |
| `label_rule_cases` | 21/0 |
| `schematic_cases` | 28/0 |
| `ansi_skin_cases` | **37/0**（row_shift 记录值判行距 + MUT-G21） |
| `symbol_spec_cases` | 142/0（S11 修 IEC 校样矩形门缺反相泡 + 门类缩略图裁切） |
| `sch_render_golden --all --gate` | render 42/42、oracle 42/42 |
| 全量 `run_all.py` | **70/70，0 跳过，0 失败，7.9 分钟** |

## 8. 未完成 + 计划（M1 / M9 / 非阻塞改进）

### 8.1 M1 半格量化存量（未完成，已冻结）

- 现状（S11 后）：数电 8 图 14–43 点/图（合计 238）；42 张金标准仅 `L1=16`，其余自由点 0；模板 `inverting_amp=4`（运放 ±0.35 格锚点行）、`ce_divider_bias=0`。
- 未完成原因：剩余点由 ANSI 门输入行（±0.175 格）与 0.5 格车道相位决定；量化到 0.5 会推翻已签的 AN​SI 皮肤几何（S2b/D4），不能在版本末动。
- 计划：**责任=布局通道维护者；版本=v1.12.0；判据=42 张 + 8 张数电的自由折点/端口 `off-halfgrid=0`，或按"符号锚点产生的例外"逐图登记（每条例外写来源）；`MUT-G9` 仍必红；存量只减不增。**

### 8.2 M9 坐标类 hint（v1.12.0 已达成目标态：8 → 2，G12 例外 + G19 warning）

v1.12.0 探针结论：**G20 的 `label_gap: 0.04` 已删除**。它是 v1.7.4 逐字符
宽度表下的遗留（当时 R1 左面距 Vin 竖轨 3.8px），现行标签算法（tier-2
径向外移 + 三梯队滑位）下去掉后 15 项几何标量全 0；Vin/C1/R1 归位，
页宽 7.428→7.409cm，oracle/电气全绿。**但 U1 位号从输出线旁移到了 R1
上方（距运放三角 1.538 格，距 R2 体 0.063 格），造成 U1 与 R2 的
10kΩ 视觉错配**——这是 M9 判据没覆盖的新类别，已进 §8.5 基线，不在
本张返工；G20 仍按净收益保留。存量 **8 → 7**。

**F3 的 `label_gap: 0.30` 也已删除**（mpl 框图通道）。它是 v1.7.4 给
H/G2 位号跨环路竖轨留的救场档；des-anchor 约束落地后位号已贴本体，
默认 gap（8pt 稠密 0.26）即可。删除前后 F3 渲染逐像素对比：仅标签行
整体平移 0.04 格（`diff_bbox=(30,353)-(2116,490)`，6648/2355144 px≈0.28%，
无碰撞、无压线）；render/oracle 绿、`figure_audit` 13/13、
`layout_rule_cases` 75/0、几何门 F3 OK（anchor=0）。存量 **7 → 6**。

**G25 的 `label_gap: 0.20` 也已删除**。它是 v1.8.2 旧标签算法下的扫描档
（R1 的 10kΩ 曾被 VCC 立线穿过、R2 值与位号挤叠）；现行算法下默认档
即净。删除前后逐像素对比（`diff_bbox=(183,228)-(2043,1666)`，
40850/4445300 px≈0.92%，标签整体外移 0.08 格）；render/oracle 绿、
`figure_audit` 13/13、`layout_rule_cases` 75/0、几何门 G25 OK（全部
12 项 0、anchor=0）、des-anchor 探针 6 位号 0 flagged。存量 **6 → 5**。

**G26 / G3 / G15 的 `label_gap`（0.20 / 0.54 / 0.46）一并删除**。三者均为
v1.7.4/v1.8.2 旧标签算法下的档位（"R1 的 10kΩ 避开折线"/"RE 的 2kΩ 避开
自身引线"/"VEE 的 −6V 避开 RE 与地轨"）。现行算法（三梯队滑位 + tier-2
径向外移 + des-anchor）默认档即净：
- G26：diff 0.78%，几何门全 0、anchor=0，探针 5 位号 0 flagged；
- G3：页面由 1645→1557 px 宽（位号/数值贴本体后外边距收窄），几何门全 0、
  anchor=0，探针 7 位号 0 flagged；
- G15：diff 1.15%，几何门全 0、anchor=0，探针 6 位号 0 flagged。
三者 render/oracle 绿、`figure_audit` 13/13、`layout_rule_cases` 75/0。
存量 **5 → 2**。

**保留 2 图（达成 M9 目标态 ≤2）**：
- **G12**（`des_faces`，1 键）：删掉后渲染右侧 RL/VAC 位号移动（12346 px
  差异），违反"四顶点 + 7 位号一个都不许动"的已签字冻结 → 作为 1 个例外保留。
- **G19**（4 键，warning）：删掉 `label_gap`/`des_faces(Vin2)` 后 Vin2 换面、
  渲染成「−10 mV 在上、Vin2 在下」（违反位号在上规范）→ 保留；插入行列
  是拓扑必需。下一轮单独攻坚（把 Vin2 配对顺序纳入门侧判据后再拆）。

| 图 | hint 明细 | 计数 |
|---|---|---:|
| G12 | `des_faces: {VAC: right, C: above-right, RL: above-left}` | 1（例外） |
| **G19** | `column_inserts: [0.75, 9.5]`、`row_inserts: [7.5]`、`label_gap: 0.2`、`des_faces: {Vin2: below-left}` | **4（warning）** |

- **目标态已达成**：坐标类 hint 图 8 → **2**（G12 例外 + G19 warning），
  无新增；42 张金标准 render/oracle 42/42、几何门 1 XX（G11 detach 存量）。
- 计划：**责任=布局/IR 维护者；版本=v1.12.0；判据=42 张里用坐标类 hint 的图 ≤2（保留 G19 + 1 例外），每个删除 hint 的图必须 render/oracle/electrical/几何判据全绿、diff 逐条解释；模板命中图 0 hint；存量只减不增。**
- 清理顺序（已执行）：~~F3~~、~~G25~~、~~G26~~、~~G3~~、~~G15~~（label_gap）→ G12（试验保留）→ G19（试验保留）；每删一张先跑金标准并记录 diff。

### 8.3 `MECH_TECTONIC` 失效路径（非阻塞改进；v1.12.0 已缓解）

- 现状：`MECH_TECTONIC` 指向不存在路径时 `find_tectonic()` 直接返回空路径，
  `ToolchainError` 把约 20 个渲染用例一起打挂（用户实测误设 msys 路径触发）。
- **已执行（v1.12.0）**：维持既有 **fail-loud 契约**（错误码 `tex_engine_missing`
  不变，不出图、不静默降级——这是 v1.8.0 的签字行为，L1/D3/D4 强制），
  但把错误文案升级为**可执行诊断**：只要坏在 `$MECH_TECTONIC`（来源 env 且
  文件不存在），文案直接点变量名 + 给出"unset 或修正路径即可回退到 repo
  内置引擎"。改动落在 `tikz_toolchain.ensure_engine` 与
  `schematic._render_tikz` 两处。
- **未做**：不启用"自动回退 repo 引擎"。原因——那会推翻 v1.8.0 的
  fail-loud 契约（`fail_loud_cases.L1`、`schematic_backend_cases.D3/D4`
  明确要求坏 env → ok=false + 无图），且掩盖环境误配。若后续确需自动回退，
  须整体改契约并重写这三条门，不在本轮范围。
- 验证：`fail_loud_cases` 3/3（L1 文案已含新诊断、仍 `tex_engine_missing`）、
  `schematic_backend_cases` D1–D7 全绿。

### 8.4 数电单门位号前缀（v1.12.0 已统一为 G）

- 现状：NOT 的位号曾是 `U₂`（集成电路约定，从模电沿用），DFF/COUNTER/MUX
  也曾用 `U₁`；其它数电图为 `G₁/X₁/A₁`。
- **已执行**：L3（DFF→G1、NOT→G2）、L4（COUNTER→G1）、L5（MUX→G1）
  统一为 `G\d+`，L1/L2 本就是 G1/G2；不混用 U/G。grep 把
  `tikz_symbol_cases.py` 里 L5 的 `U1` 断言同步改为 `G1`。
- 验证：L3/L4/L5 render/oracle 绿、几何门全 0、图内位号确为 `G₁/G₂`；
  像素差异仅限位号字区（L4 2149px、L5 2615px、L3 页宽 +5px）。
  `layout_oracle_cases` 18/18、`digital_pipeline_cases` 36/36、
  `digital_logic_cases` 103/103、`digital_gate_cases` 211/211 全绿。
- 说明：`tikz_symbol_cases.py`（未注册进 run_all 的旧单测）仍有 3 条
  L1「矩形含 &」断言失败——那是 v1.11 默认 ANSI 皮肤（无 `&` 字符）后的
  存量陈旧断言，与本改动无关，未在本次扩围。

### 8.5 `des-anchor` 扫描基线与约束（v1.12.0）

判据（用户 2026-11-22 定）：位号墨迹到**所属符号本体** ≤1.2 格，且不得
落在其它符号的 des/val 配对带内。扫描 34 张可出图金标准（8 张曲线/波形
不参与），**13 条 flagged / 11 张**；无一条落入其它符号的配对带，全部是
"离自己本体太远"。运放本体用**画出的三角形墨迹 bbox**（对角线段）量，
不用 3×4 分配区——首版用分配区时 G20 U1 被误判 0.948 格（假绿）。

| 图 | 位号 | 距本体(格) | 最近其它本体(格) | 备注 |
|---|---|---:|---:|---|
| G3 | Q1 | 2.090 | R2 0.522 | 晶体管 |
| G15 | Q1 | 2.024 | RC 2.456 | 晶体管 |
| G4 | Q1 | 1.830 | Vin1 1.308 | 晶体管 |
| G4 | Q2 | 1.830 | Q1 1.145 | 晶体管 |
| G5 | Q2 | 1.750 | Q1 1.225 | 晶体管 |
| G16 | J1 | 1.637 | RG 0.154 | JFET |
| G8 | U1 | 1.555 | Rf 0.189 | 运放 |
| G9 | U1 | 1.555 | Rf 0.189 | 运放 |
| G20 | U1 | 1.538 | R2 0.063 | 运放（U1/10kΩ 错配） |
| G19 | U3 | 1.478 | R1a 1.257 | 运放 |
| G26 | U1 | 1.478 | Rin 2.071 | 运放 |
| G15 | VCC | 1.453 | RE 0.778 | 电源标签 |
| G14 | Vbe | 1.335 | rbe 0.296 | 晶体管 |

- 分布：>0.8 格 22 条、>1.0 格 13 条、>1.5 格 9 条、>2.0 格 2 条。
- 结论：这不是 G20 单张问题——**5 张运放的 U 位号都在 1.48–1.56 格、
  且常贴近 Rf/R1a/R2（0.06–1.26 格）**，属标签层的"位号自由漂移"。
  v1.12 应先给标签层加 `des-anchor` 约束（位号必须贴所属符号本体，
  并避开他符号配对带），再逐张清 M9 的 label_gap；否则每清一张 hint
  都可能搬出一个同类漂移。
- 晶体管/JFET 的 1.3–2.1 格需单独看是否属教材惯例（位号在器件斜上方），
  不在本轮直接按 1.2 砍；先登记，v1.12 标签约束落地后复核。
- 明细：`test/out/des_anchor_baseline.json`（34 张，含全部位号的 gap）。

#### 8.5b 约束落地（v1.12.0，already-green）

- 构造侧（`scripts/schematic_labels.py`）：位号候选面/锚点以**画出本体**
  为基准——运放 U = 三角形估计盒 `_u_glyph_rect`（±0.85/±0.70），
  Q/M/J = C/E(D/S) 轴中点 `_q_body_rect`（±0.56），两端件 = body_rect；
  `pick`/`_pick_pair` 的 `ok` 与兜底字典序都插入 `_anchor_bad`
  （位号墨迹到自身本体 >1.2 格即判不可接受）。**电源/网络标签
  （VCC/VEE/Vbe/Vin…）由 `_is_designator` 豁免**，它们不按"必须贴本体"判。
  Q/M/J 的**障碍盒**仍用 `_glyph_rect`（含 B→C/E 基极引线，与门侧实测
  同口径）——只有**位号锚点/选面**换成 `_q_body_rect`，避免把他人标签
  放进真墨迹（回退实测：G18 C1 的 10µF 曾因障碍盒缩小被推进 QP 墨迹 14%）。
- 门侧（`test/cases/tikz_geom_cases.py`）：新增 `check_des_anchor`
  （des→自身本体 ≤1.2 格；不进入他人 des/val 并集带）并计入 `scan_tex`
  的 `ok`，打印 `anchor=%d`；运放本体改为「**块矩形**内斜线 + 顶点对称
  重建的三角形墨迹 bbox」（搜索域必须用块矩形，`sidecar` 实测盒只量到
  竖边、会把斜边顶点裁掉 → G24 假绿）。新增 `MUT-GEOM-e`（合成近/远
  U1 标签；远者必红）。
- 结果：**34 张 0 条违规**（全部 ≤1.0 格，无一条落入他人配对带；
  探针 `_v112_des_anchor.py` 与门侧同口径）。13 条 baseline 全部清零：
  运放 U 1.48–1.56 → ≤1.0；Q/J 1.6–2.1 → ≤1.0；VCC/Vbe 作为电源/网络
  标签按口径豁免（不冒充位号）。
- 几何门：33 OK / 1 XX（G11 detach=1，已知存量，与基线持平；G4 由 XX→OK）。

## 9. 提交与发布

- 代码基线：`85ff85b`（S11 收口）；发布提交 `aefd08f` 在其上只加
  `package.json` 1.11.0、CHANGELOG 与本文 §8.2 的 M9 明细，运行时代码不变。
- **tag v1.11.0**（annotated）→ `aefd08f`：用户 2026-11-21 复核
  `NAND_HA`（台阶）与 `NOT`（尺寸）后放行。
- 部署：`C:/Users/GGY10/.dsh/bundles-src/dsh-mech-workbench`
  `fetch refs/tags/v1.11.0` + `reset --hard v1.11.0`（禁 robocopy）；
  部署后 **0 dirty**、`package.json` 1.11.0。
- 部署自检：
  - `node test/verify_installed.mjs <安装副本>` → **11/11 通过**
    （16 个工具；mech_diagram 完整/部分引用、竖排图对照均无损 JSON）。
  - `node tools/doctor.mjs` → **9 项全部通过**（版本一致、47 文件哈希一致、
    四档解释器、依赖版本、出图冒烟、视觉引擎）。
- 回滚点：`git -C bundles-src reset --hard v1.10.0`（= `00d3997`）。

### 9.1 v1.12.0 发布回执（2026-11-22）

- 分支 `fix/v1120`；代码提交 `c3666be`（des-anchor）、`3921416`（F3）、
  `af54d33`（G25）、`7e10696`（G26/G3/G15 + G12/G19 登记）、`e213345`
  （数电 G 前缀）、`140c3b6`（MECH_TECTONIC 诊断）。发布提交只加
  `package.json` 1.12.0、CHANGELOG 1.12.0 与本回执，运行时代码不再动。
- **tag v1.12.0**（annotated）→ 发布提交。
- 部署：`C:/Users/GGY10/.dsh/bundles-src/dsh-mech-workbench`
  `fetch <worktree> refs/tags/v1.12.0` + `reset --hard v1.12.0`（禁 robocopy）；
  部署后 0 dirty、`package.json` 1.12.0。
- 部署自检：`node test/verify_installed.mjs` → **11/11 通过**；
  `node tools/doctor.mjs` → **9 项全部通过**（版本一致、47 文件哈希一致、
  四档解释器、依赖版本、出图冒烟、视觉引擎）。
- 本地全量门：`run_all.py` **70/70、0 跳过、0 失败（6.9 分钟）**；
  金标准 render/oracle **42/42**；几何门 33 OK / 1 XX（G11 detach 存量）。
- 回滚点：`git -C bundles-src reset --hard v1.11.0`（= `aefd08f`）。
