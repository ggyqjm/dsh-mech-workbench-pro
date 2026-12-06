# REPORT · v1.15.0 · 图族分家与侧车契约

- 分支：`feat/v1140`（不 push、不打 tag）
- 起点：`v1.14.1` = `3a89aaa`；回滚点 `v1.14.0` = `29b70fc`
- 冻结判据：`D:\DSHwork\_archive\probe_ink_lead.py`
  - A1 单张闸尺：`623ebe0dda6d7d2c1e8512f5655a85e22cc4bd5a98aaa627c1216d15c83f6a5e`
- 自渲目录：`test/out/v1150-golden/render-report.json`（42 PNG + sidecar 同目录；
  不覆盖历史基线）
- 基线：`git archive v1.14.1` 解出 `D:\DSHwork\v1150-base`，渲染到
  `D:\DSHwork\v1150-base-render`（非当前工作树产物）

## 1. 落点表

| 项 | 落点 | 命令/证据 |
|---|---|---|
| A1 seq 族 | `scripts/schematic_grid.py::_seq_split/_embed_seq_gates` | `python tools/sch_render_golden.py L3` |
| A1 折行拆除 | `scripts/schematic_grid.py::_net_fold_postprocess`（跳过 `digital_seq`） | `net_fold.count=0` |
| A1 族别侧车 | `tools/tikz_sidecar.py`、`scripts/schematic_v2.py`（`layout_kind`） | L3 sidecar |
| A1 I31/I35/回路门 | `test/cases/schematic_ink_gates.py`、`tools/schematic_ink_audit.py` | `--render --mutations` |
| A2 mpl 电源端口 | `scripts/schematic_v2.py`（`power_ports[_expected]`） | `test/out/v1150-golden/*.geom.json` |
| A2 VCC 落墨 | `scripts/schematic_grid.py::draw`（直绘，不新增注册表符号） | G1 mpl 自渲 |
| A2 期望表 | `test/cases/power_port_expected.json`、`tools/power_port_expected.py` | `--regen`；每条 `derived_from` |
| A3 kind 归一 | `scripts/schematic_v2.py`、`tools/tikz_sidecar.py`（序列化最后一步） | `labels[].kind ∈ des/val/name/sign/glyph` |
| A3 parity | `test/cases/schematic_ink_gates.py::check_label_parity` | F1/F3/L4 |
| A3 allowlist | `test/cases/label_parity_allowlist.json` | L4/CTR 一条 |
| B1 bodies 三类 | `tools/tikz_sidecar.py`、`scripts/schematic_v2.py` | 见 §3.2（port 偏差） |
| B2 同源端口盒 | `power_ports` / `port_glyph_boxes` 同一次 `power_port_boxes` | `|Δ|≤1pt` |
| B3 I7/I8 | `tools/schematic_ink_audit.py::label_on_glyph/label_over_wire` + MUT-I7/I8 | 产品自查 |
| D1 基线字段 | `tools/geom_diff.py`（`baseline_commit`/`probe_sha`/`--validate`） | `test/out/geom-diff-v1150.json` |
| D1 全新目录 | `test/cases/schematic_ink_gates.py::_ensure_render`（`mkdtemp` 并打印） | 门输出 `render dir = ...` |

## 2. 覆盖范围 + 已知未覆盖项

**覆盖**
- L3 不再借 `_State`：`layout_kind=digital_seq`、`net_fold.count=0`；四脚
  `pinname`；单一回路 y（水平段只有一个 y）；位号在块下方且不在回路包围盒；
  页顶留白 0.316cm；块 2.00×2.00（aspect 1.00）、`q→NOT.in=0.5` 格。
- 42 张：`render 42/42`、`oracle 42/42`；冻结尺 **34/34**。
- `run_all`：**78/78 ×2**（10.2 / 10.3 分钟）。本单基线为 77 项；第 78 项
  `verify_workspace_patch.mjs` 由并行提交引入，不属 v1.15.0 改动。
- mpl 电源端口：F3 `[]/0` 合法；G1 mpl 实测 `expected=7 / len=7`。
- A3：F1/F3 两后端三键集合相等；L4 差异 1 条（CTR）在 allowlist 内。
- B2：`port_glyph_boxes` 与 `power_ports` 逐项 ≤1pt。
- D1：几何 json 含 `baseline_commit=3a89aaa` + `probe_sha=623ebe0d…`；
  `--validate` OK；`MUT-BASELINE` 改错即红。

**未覆盖 / 偏差**
- **B1 `bodies.port`（circuitikz）暂缓**：冻结尺 I2 把 `bodies` 全量当器件
  本体，直接并入会令 G7/G17/G22/G25 的 VCC/GND 旁真导线误红（4 张）。
  因此 circuitikz 的 port 条目只落在 `port_glyph_boxes`（B2 同源）；mpl 的
  `bodies.port` 已落。待 Lead 在 I2 排除 `kind=="port"` 后一行并入即可。
- **F3 跨后端 parity 不在本轮范围**：F3 为 mpl-only 图族，circuitikz 不可渲染；
  门输出显式打印 `F3: backend_unavailable`，未静默跳过。
- C1/C2（QN 空心圆、页上下留白不均）按裁定归 v1.16 C 组，本轮未动。
- I7/I8 的验收尺归 Lead；本地同名检查只作产品自查，不进通过线。
- I7/I8 之外的字压形态（斜穿、角部压线）仍不覆盖。

## 3. 跨后端差异登记表（A3）

| 图号 | owner | kind | text | 哪侧缺失 | 处置 |
|---|---|---|---|---|---|
| L4 | G1 | name | CTR | mpl 无块内 CTR 字形 | `label_parity_allowlist.json`（reason/expires 1.16.0）|
| F3 | — | — | — | circuitikz 不可用 | 本轮范围外，门输出打印 `F3: backend_unavailable` |

## 4. 几何变化清单

脚本：`python tools/geom_diff.py --old D:\DSHwork\v1150-base-render --new test/out/v1150-golden --baseline-commit 3a89aaa --out test/out/geom-diff-v1150.json`

| 图 | 变化 | page_cm | PNG sha |
|---|---|---|---|
| L3 | png,page | 8.683×3.111 → 6.397×3.283 | `b0b3141f85d2` → `ba2796734b25` |

`baseline_commit=3a89aaa`、`probe_sha=623ebe0d…`；34 图无其他变化。

## 5. 变异清单

| 变异 | 点名对象 | 证据 |
|---|---|---|
| MUT-FAMILY | L3 | 打回 `_State` 后 `net_fold.count=1`（span 6.75 > limit 4.05）、`layout_kind=null` |
| MUT-I31BAND | `MUT-I31BAND` | 贴边双车道 `HT 0.88` 必红 |
| MUT-I35 | `G1.clk` | `pre=[] → post=['G1.clk']` |
| MUT-I7 | C1 | 压异体 body_ink，覆盖 1.00 必红 |
| MUT-I8 | C1 | 压导线，label 内导线 9.49pt 必红 |
| MUT-LABELPAR | `Xi` | 删 mpl 一条 name → 差异集点名 |
| MUT-BASELINE | `baseline_commit` | 改 `deadbee` → “与旧树 HEAD=3a89aaa 不符” |
| MUT-I34a/b | C1 / Vin | 沿用冻结尺 |

## 6. 未完成项

- C1、C2（v1.16 C 组，裁定 §八 明确不阻塞）。
- circuitikz `bodies.port` 并入（受冻结 I2 口径阻塞，见 §2）。
- F3 跨后端 parity（mpl-only）。

```verify
geom_cases: PASS
schematic_cases: 28/28
golden_check: 0
page: G1 6.35 x 9.00
page: G12 9.00 x 6.91
page: G17 9.95 x 6.42
designators: G1 9
designators: G12 7
designators: G17 21
label_lint: G1 0
label_lint: G12 0
label_lint: G17 3
oracle_mutations: MUT-O1 red; MUT-O2 red
```
