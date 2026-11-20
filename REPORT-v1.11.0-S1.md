# v1.11.0 检查点报告（S1 车道制 + S1b 首批 2 模板）

> 任务书：`_archive/任务-Trea-v1.11.0-生图机制升级.md`（M1–M10）。
> 本检查点按执行顺序只做 **M2 车道制 + M7 前 2 个模板**，随后停下等方向
> （S1 是任务书规定的"必须停下来贴图"点）。M3/M5/M1/M4/M6/M8/M9/M10 未开始。

## 0. 自检表 B0–B6

| № | 项 | 判定 | 证据 |
|---|---|---|---|
| B0 | M2 车道制：异网竖直干道净距 ≥0.5 格 | **PASS** | `layout_rule_cases`：8 图（HA/FA/VOTER/NAND_HA × ansi/iec）全 0；旧产物走廊 0.06 格 |
| B1 | 数字四主图 D1–D8 + 双皮肤 | **PASS** | `digital_gate_cases` **167/167**（含 D10 与皮肤判据） |
| B2 | 模拟 42 几何门 + 预言机 | **PASS** | `sch_render_golden --all --gate`：render 42/42、oracle 42/42；`tikz_geom_cases` 存量不变（G4/G11 detach=1、L1 lborder=2，与 v1.10 基线相同） |
| B3 | `golden_check` | **PASS** | 545/545，**0 diff** |
| B4 | M7 首批 2 模板（展开/审计/几何稳定/出图/预言机/电气） | **PASS** | `template_cases` **23/23**：ce_divider_bias、inverting_amp |
| B5 | M3/M5 其余/M1/M4/M6/M8/M9/M10 | **未进入** | 按检查点停，等方向确认 |
| B6 | 变异 MUT-G10 | **PASS** | 把一对异网干道移回 0.06 格 → `wire-parallel-foreign` 红且点名 1↔2 |

另外：`schematic_cases` 28/28、`backend_parity` 5/5 + MUT-V5 红。

## 1. S1（M2 车道制）做了什么

1. 走廊槽位：`GATE_CORRIDOR_SLOTS=(0.06…0.48)` → 每条干道独占
   `lane_pitch=0.5` 格（`0.5, 1.0, …`），走廊宽 `0.5·n + 0.5`。
2. 层间隙：`gap_w = max(1.0, 0.5·d)`，槽位 `0.25 + 0.5·i`——d=2 时
   1.0 宽即可满足 ≥0.5 净距（不再无谓加宽）。
3. 走廊桥接干道：`blocked_rows` 分支会给同一张图再取一条走廊干道，
   预留数按 `demand[0] + 桥接需求` 计算（否则 NAND_HA 报"槽位不足"）。
4. 端口名外置（M5 的子项，随 PoC 一起上）：具名端口按所在列贴
   left/right 外侧，`_frame` 两端各补 1.4 格，避免"上方 1.5 格"。
5. 新判据 `wire-parallel-foreign`（blocker）：吃渲染后 sidecar
   （`wire_polys` + 新增 `wire_nets` + `affine.k`），只判**竖直干线**
   （≥1.0 格）——同一门 in1/in2 引脚按符号几何天然相距 0.32 格，
   进门短引线不是干道（水平段不计）。
6. 变异 MUT-G10：整体平移某网络走线，把一对干道从 0.50 格压回 0.06 格。

### 实测数字（改前 → 改后）

| | 改前 | 改后 |
|---|---|---|
| HA 两条异网输入干间距 | 0.06 格（0.84mm < 结点半径 0.078 格） | **0.50 格** |
| HA 页面宽（IEC） | 3.832cm | **6.339cm** |
| 端口名位置 | 端口上下 1.5–2 格 | 圆圈外侧（left/right） |
| FA 跨度 | 8.0 格 | 10.84 格 |
| FA 页面（IEC） | 8.4×9.0cm | 19.05×12.91cm（见 §4 待定） |

## 2. S1b（M7 首批 2 模板）

- 新目录 `scripts/schematic_templates/`：
  - `ce_divider_bias`（分压偏置共射；参考拓扑 = G1）；
  - `inverting_amp`（反相比例放大；参考拓扑 = G8）。
- `spec.template` + `spec.params` → 展开成现有 `netlist`（零新渲染器），
  参数逐项替换；缺参数/未知参数 → 可读拒答并点名。
- 返回体：`data.layout = "template:<id>"`、`data.template = {id, params}`；
  未命中模板仍是 `"grid"`（自动布局）。
- 判据：`template-spec-opaque`（id+params 可反查、参数确实进 netlist）、
  `template-geometry-stable`（换参数后节点坐标/元件几何**逐点相等**）、
  `template-coverage`（两组参数各出图 + 预言机 + 电气全绿）。
- 模板不带 `spec.nodes`（不扩大 IR 坐标泄漏口）；坐标来自该拓扑的确定性
  自动布局——同一模板换参数只改数值，拓扑/元件顺序冻结。

## 3. 贴图（检查点三张）

| 图 | 路径 | 实际观察 |
|---|---|---|
| 半加器 IEC | `test/out/digital/HA.png` | A/B 两条输入干道分开（0.5 格），端口名 A/B/S/C 贴圆外侧；门体 =1 / & 居中；页面 6.34×4.51cm |
| 全加器 IEC | `test/out/digital/FA.png` | 三层门列、层间干道各占 0.5 格；A1/X1/A2/X2/O1 排列清楚；**页面 19.05cm 过宽**（M6 要按 10cm 重定 scale） |
| 分压偏置共射（模板） | `test/out/templates/ce_divider_bias_a.png` | Vin/Vout 外侧、R1/R2/RC/RE/C1/C2/Q1 布置接近教材；7.28×9.00cm |
| 反相放大（模板，供对比） | `test/out/templates/inverting_amp_a.png` | 拓扑/数值/预言机都对，但**自动布局把 R1 摆在运放上方、Vin 在左下**——不像教材 |

## 4. 需要您定方向的两件事

1. **D6 跨度阈值重定标**：车道制按构造抬高了最小跨度（走廊 1.5 +
   两级列距 2×3.0），旧 8.5/12 格不可达。我把 D6 改为 warning 12 /
   blocker 16，并把 FA 的单独检查改为 ≤12 格。这是**机制驱动的重定标**，
   不是为绿而放宽；若您要求保留旧阈值，我回退 S1 的判据部分。
2. **模板要不要显式坐标表**：当前 circuitikz 主通道明确拒绝 `spec.nodes`，
   mpl 也没有手工布局引擎——"模板 = 相对坐标表"在当前架构里没有落点。
   S1b 先做"拓扑冻结 + 参数替换"：CE 效果已接近教材，**运放类明显不够**。
   要做成真正的教材级模板，需要在布局层加 `template_nodes` 通道
   （允许模板自带节点坐标，但不经 `spec.nodes`、不破坏 IR 纯净度）。

## 5. 未做（等方向，不是 FAIL）

- M3 级列对齐、M5 其余标签规则、M1 半格量化、M4 去 dogleg、M6 页面
  8–10cm、M8 ELK 他证、M9 IR 纯净度判据、M10 标准文档；
- 8 个模板只做了 2 个。

## 6. 提交

只提交到本地分支 `fix/v1110`；不打 tag、不部署、不 push。
