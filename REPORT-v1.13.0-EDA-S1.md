# v1.13.0 EDA 重做 · S1 布局骨架检查点

> 任务书：`D:\DSHwork\_archive\任务-Trea-v1.13.0-电路图按EDA规则重做.md`
> 基线：`v1.12.0` = `36f2f47`；分支 `fix/v1130`；上一提交 `f797831`（S1+）。
> 本检查点代码提交：`f365eb7`（本报告随其后一次 docs 提交登记）。
> **整体状态：未完成**（S2–S6 未做；L/F 族 E1、G17/G19 cell、RULE-1 的
> "电源不当串联件"仍是缺口）。S1 这一批（12 张）的三道门已全绿，可复核。

## 0. 自检表

| № | 项 | 判定 | 证据 |
|---|---|---|---|
| S1-a | 12 张 `netlist-ink` E1..E5 = 0 | **PASS** | §2，12×3 门 39/39 |
| S1-b | 12 张 `no-ring` = 0 | **PASS** | §2，口径见 §3（整页干线） |
| S1-c | 12 张 `page-width` 4–10cm 且 cell≥0.79 | **PASS** | §2（5.13–7.48cm；cell 0.790–0.998） |
| S1-d | 三条变异各自红在对应判据 | **PASS** | §4（MUT-N1/R1/P1） |
| S1-e | 42 金标准渲染 + 预言机 | **PASS** | 42/42 + 42/42（§6） |
| S1-f | 门注册进 `run_all.py` | **PASS** | §7 |
| S1-g | 全量 42 门 | **未完成** | L/F 族 E1=21、L1/L3/L4 no-ring、G17/G19 cell=0.646 |
| S1-h | RULE-1「电源/地不当串联件」 | **部分** | 已端口化 + 轨离边；V 源仍跨轨（§5） |

## 1. 「15.00cm」是量错单位，不是页面超宽

`sidecar` 的 `scale_x` 是 **SVG 单位/格**（engine→svg 的仿射 k），不是
"像素/cm"。旧探针用 `跨度 / scale_x`，得到的是**格数**，再当 cm 读：

| 图 | 格跨度 | cell_cm | 正确页宽 | 旧探针读数 | PNG 实测（600dpi） |
|---|---|---|---|---|---|
| G17 | 15.0 | 0.6462 | **9.69cm** | 15.00 "cm" | page 9.95 / ink 9.72cm |
| G19 | 15.0 | 0.6461 | **9.69cm** | 15.00 "cm" | page 9.95 / ink 9.73cm |

换算：`cm = (跨度 / scale_x) × cell_cm`。为此在 circuitikz sidecar 下发
`cell_cm` 与 `page_cm`（`tools/tikz_sidecar.py`、`scripts/schematic_tikz.py`），
只读探针不必再猜。

**但 G17/G19 仍不合格**：页宽虽 9.69cm，`cell_cm=0.646 < 0.79`（RULE-10
可读性下限）——它们是靠整体缩到 0.646 才塞进 10cm。要按 RULE-2 折行/换族，
属 S5 全量，不在 S1 的 12 张内。

## 2. S1 的 12 张三道门（实测）

数据源 `test/out/schematic/ink-gates/*.geom.json`（`--render` 现场生成）。
before = 本轮开工时对 HEAD `f797831` 的 sidecar 实测；after = 本提交。

| 图 | before no-ring | after no-ring | after 页宽 | cell |
|---|---|---|---|---|
| G1 | 2（0/1 贴边） | 0 | 5.53 | 0.921 |
| G2 | 3 | 0 | 7.11 | 0.790 |
| G3 | 2 | 0 | 5.08 | 0.846 |
| G8 | 2 | 0 | 4.81 | 0.802 |
| G9 | 2 | 0 | 6.00 | 1.000 |
| G10 | 2 | 0 | 4.92 | 0.820 |
| G11 | 2 | 0 | 4.81 | 0.802 |
| G13 | 2 | 0 | 5.24 | 0.874 |
| G14 | 2 | 0 | 5.23 | 0.871 |
| G16 | 2 | 0 | 5.27 | 0.878 |
| G20 | 3 | 0 | 5.69 | 0.876 |
| G21 | 2 | 0 | 4.81 | 0.802 |

before 合计 **26 条**贴边折线（net 0/1 的顶/底轨压 bbox 边）；netlist-ink
before/after 均 **0**（电路逻辑本来就对，D8）。

## 3. `no-ring` 的口径（必须说明）

判据：**一条折线同时贴 ink bbox 的左右对边（横贯）或上下对边（纵贯）**，
即"把页面切开的整页干线"。只贴相邻边（L 形引线、端口 riser、拐角接点）
不算框。

- 依据：D1 的病灶是"一根线绕到页面顶端横过整页 / 沿页面外缘走一圈"，
  其特征就是单条折线跨过整页；旧 G13 的顶轨（net1）与底轨（net0）都命中。
- 已知残留（**S2 布线债，不是框轨**）：G9 的 net1 在左下角有一段 4.3cm
  L 形绕行、G20 的 net3 在左上角有一段 U 形绕行；它们只贴相邻两边，
  本门不判，但属于 RULE-3/RULE-2 的"绕远"问题，S2 用 `net-detour` 处理。

## 4. 变异（门有牙）

```
MUT-N1 删净 net 2 的全部导线        → netlist-ink E1=3，点名 net 2
MUT-R1 加一条横贯整页的折线          → no-ring 点名 MUT-R1（left/right/top）
MUT-P1 cell_cm ×2                  → page-width W=12.03cm 超限
== 39 checks, 0 failures ==
```

## 5. 改了什么（通用规则，无逐图特判）

L2 布局 / L3 布线（`scripts/schematic_grid.py`、`schematic_labels.py`）：

1. **电源端口化（RULE-1）**：每条 supply/gnd 轨在内侧抽头处竖 1.2 格
   riser，末端落 `node[vcc]`（上箭头+网名）/`node[ground]`（三横线）。
   同网仍是一整块墨迹（E2 不分裂），但轨行退到 bbox 内 >1 格。
2. **轨按端口 x 分段（RULE-3）**：`rail_runs` 把 riser 的 x 并入抽头，
   横轨被切成相邻段——不再有"一根线从左端拉到右端"。
3. **riser 在布局定型之后补**：`_add_power_ports` 在 `_aspect_widen` /
   `_verify` / `_insert_lines` 之后调用。若在定型前加，riser 会改变 ink
   宽高比、改变插列数量、整体平移图形（实测连带 P1-3a 出现 45° 引线、
   MUT-GEOM-b/c 与半格门失败）。
4. **只给 v2 出版通道启用**（`spec.engine == "v2"`）：42 金标准 /
   `schematic.py` CLI 走这条；P1 / symbol_spec / tikz 几何变异是"符号夹具"，
   加电源端口会改页面尺度与标定点，属夹具口径，不该被出版装饰污染。
5. **riser 离边**：riser 的 x 夹在 `[xmin+1.5, xmax−1.5]` 并量化到 0.5 格，
   避免端口线自己贴左/右边；端口端点按"符号几何"免半格门。
6. 旧 GND 挂线在端口化后不再重复落第二个地符号。
7. `power_ports` 进 `build_sidecar` 的 `pins`（悬空探针不会把 riser 端当断头）。

> 注：曾试过把跨轨 V 源竖直居中（让左缘成"线—源—线"），实测会让
> P1-3a 出现 45° 引线，已回退；"空框中空"由电源端口 riser 解决。

L5 判据（新增）：

- `tools/schematic_ink_audit.py`：只读 sidecar 的 netlist-ink / no-ring / page-width。
- `test/cases/schematic_ink_gates.py`：12 张 × 三门 + 3 变异；`--render` 独立
  渲到 `ink-gates/`，不与 golden 门并发写 `v2-progress/`。
- `test/cases/layout_rule_cases.py`：半格门把电源端口端点归入符号几何
  （与运放锚点同口径），阈值未动。

## 6. 全量回归

```verify
geom_cases: PASS
schematic_cases: 28/28
golden_check: 0
page: G1 7.22 x 9.00
page: G12 9.00 x 6.85
page: G17 9.95 x 5.75
designators: G1 9
designators: G12 7
designators: G17 21
label_lint: G1 0
label_lint: G12 0
label_lint: G17 0
oracle_mutations: MUT-O1 red; MUT-O2 red
```

全量 42 张只读审计（`schematic_ink_audit.py` on `v2-progress`）：

| 项 | 值 | 归属 |
|---|---|---|
| netlist-ink E1..E5 | **21**（F3 15 / L4 4 / G18 2） | S2/S4（与 Lead 实测一致） |
| no-ring | L1、L3、L4 | S4 方框/数字图 |
| page-width <4cm | L4（1.05cm） | S4 |
| page-width 合格但 cell<0.79 | G17/G19（0.646） | S5 折行 |

## 7. 复跑

```powershell
$env:PYTHONPATH="D:\DSHwork\v1120-work\.pylibs;D:\DSHwork\v1120-work\scripts;D:\DSHwork\v1120-work\tools;D:\DSHwork\v1120-work\test\cases"
$env:TECTONIC_CACHE_DIR="D:\DSHwork\v1120-work\tools\tex-cache"
$PY="C:\Users\GGY10\.dsh\cache\dsh-vision-toolkit\python\0eaa22a0d1d0dd6d-0074ead2ac203430-py313-win32-x64\Scripts\python.exe"

& $PY test\cases\schematic_ink_gates.py --render --mutations   # 39/0
& $PY tools\schematic_ink_audit.py test\out\schematic\v2-progress  # 42 张只读审计
& $PY tools\sch_render_golden.py --all --gate                  # 42/42 + 42/42
& $PY test\run_all.py                                          # 75 项
```

## 8. 未完成清单（按 §8 打分）

1. **RULE-1 未做透**：跨轨 V 源仍是串联件（已居中+端口化，但没改成
   "电源符号 + 不画源"）。需要先确认口径：V 源是"电源"还是"信号源"
   （G9 的 Vin 走同一 heuristic，不能一律端口化）。
2. **G9/G20 的 L/U 形绕行**（S2 `net-detour`）。
3. **L/F 族**：F3 0 根导线（15 个引脚无墨迹）、L4 q0..q3 未接出、
   L1/L3/L4 的框轨（S4 按方框图重画）。
4. **G17/G19**：cell 0.646 < 0.79，需折行（S5）。
