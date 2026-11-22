# v1.13.0 S1 检查点报告（能力 A：三端管端子 = 字形引脚）

> 任务书：_archive 下的《任务-Trea-v1.13.0-能力补齐.md》§S1。
> 本检查点只做 **S1**（能力 A + N1 映射 + 两条新判据 + MUT-A1/A2 + 标签间距物理契约），
> 做到"门禁全绿 + 贴图贴数"即停。**S2 未开始。**

## 0. 自检表 B0–B6

| № | 项 | 判定 | 证据 |
|---|---|---|---|
| B0 | 三端管端子 = `SymbolSpec.pins`（删 ce_col 角点推断） | **PASS** | 12 张图 lead 30→0、tpin 42→0（§2）；G24 无三端管对照组不变 |
| B1 | 判据 `lead-orthogonal` / `terminal-pin-coincident` 接入几何门 | **PASS** | 13 张三端管图两项计数全 0（§2） |
| B2 | 42 金标准渲染 + 预言机 | **PASS** | render 42/42、oracle 42/42（§6） |
| B3 | 几何门 34 张（全部旧判据） | **PASS（1 存量）** | 33 OK / G11 `detach=1`（基线同样 XX）/ 8 N/A |
| B4 | 报告 ↔ 提交一致 | **PASS** | `tools/check_report_commit.py`（§7） |
| B5 | 变异 MUT-A1 / MUT-A2 / MUT-L11 | **PASS** | 三条全红并点名（§5） |
| B6 | 标签对内间距物理契约（本轮追加） | **PASS** | `PAIR_GAP_PT=0.28×字号`；P3 转绿；`label-pair-split` 改 pt 常量（§3） |
| B7 | S2 | **未进入** | 按检查点停，等方向 |

## 1. 变更清单

| 文件 | 改动 |
|---|---|
| `scripts/schematic_symbols.py` | `PIN_NODE_ORDER` / `node_pin_names()`（网表节点序唯一真源）、`terminal_pins()`（端子 = `pins()` 落点 + etype + 朝向）、`GLYPH_BLOCK_KINDS`（名单移入注册表） |
| `scripts/schematic_grid.py` | 三端管端子 `terminal_pins()` 直取；字形画在 `glyph_center`（= C/E 引脚列）；字形块不设矩形周界禁区；端子沿法向预留半格出线格；C/E 网表节点仍落 `ROW_C/ROW_E`（引脚在内侧 1 格，1 格轴向引线）；`glyph_center` 随平移/加宽同步搬移；运放走线禁区改三角真实 bbox |
| `scripts/schematic_labels.py` | 对内间距改物理契约 `PAIR_GAP_PT=0.28×字号(pt)`，按 cell 换算成格（电源符号 V/VAC/I 保留 0.03 格旧间距，因其"贴符号 ≤1.2 格"预算按旧间距标定） |
| `scripts/netlist_erc.py` | `_pin_records` 按 `node_pin_names()` 配节点（N1）；未登记的回退注册表位置序 |
| `tools/tikz_emit.py` | M/J 自绘分支按 `D/S` 取中轴；SCR/TRIAC/IGBT/Q_photo 按 `node_pin_names()` 取上/控/下引脚名 |
| `test/cases/tikz_geom_cases.py` | 新增两条判据 + MUT-A1/A2 + MUT-L11；`check_label_pair_split` 的 `max_dist` 改 pt 常量；MUT-L7/L1 的注入锚点改为从 drawing 取（判据口径未动） |
| `test/run_all.py` | 补注册 `tikz_geom_cases.py --mutations` |

## 2. 判据数值（每张图 before → after）

before = v1.12.0 实测（字形中心 = 块框中心，即基线渲染器真实落墨位置）；
after = 本次代码实测。`tpin` 含"端子名在注册表里找不到"的计数（M/J 的 B/C/E vs G/D/S）。

| 图 | 三端管 | before lead | before tpin | after lead | after tpin |
|---|---|---|---|---|---|
| G1 | Q1 | 2 | 2 | 0 | 0 |
| G2 | M1 | 0 | 3 | 0 | 0 |
| G3 | Q1 | 2 | 2 | 0 | 0 |
| G4 | Q1,Q2 | 4 | 4 | 0 | 0 |
| G5 | Q1,Q2 | 4 | 4 | 0 | 0 |
| G6 | M1,M2 | 0 | 6 | 0 | 0 |
| G7 | Q1,Q2 | 4 | 4 | 0 | 0 |
| G13 | Q1 | 2 | 2 | 0 | 0 |
| G15 | Q1 | 2 | 2 | 0 | 0 |
| G16 | J1 | 0 | 3 | 0 | 0 |
| G17 | Q1,Q2,Q3 | 6 | 6 | 0 | 0 |
| G18 | QP,QN | 4 | 4 | 0 | 0 |
| G24 | 无（对照） | 0 | 0 | 0 | 0 |
| **合计** | | **30** | **42** | **0** | **0** |

- before 明细：Q 族 C/E 各偏 `(1,∓1)`；M/J 为"字形无同名引脚"（B/C/E vs G/D/S）。
- G24 无三端管，lead/tpin 天然 0；其 before/after 差异来自 §4 的运放禁区（98785 B → 108323 B）。

## 3. 标签对内间距：格常量 → 物理契约

**现象**：P3_two_stage_ce 的 3 对 des|val（Cin / C12 / Cout）相压。

**根因**：`_PAIR_GAP = 0.03 格` 在 cell 0.826 的图上 = 0.25mm，在 P3 的 cell 0.79 上只剩 0.24mm，
而 10pt 字高 3.5mm —— 估计盒相邻、渲染盒必然擦边。

**改法**（不再调格数）：

- `schematic_labels.PAIR_GAP_PT = 0.28`：间距 = 0.28 × 字号(pt)，按 cell_pt 换成格。
  TikZ 通道 1 格 = 1cm（最终 `\scalebox` 对文字与几何同倍缩放，比值不变），故 cell_pt = 28.35；
  10pt → 0.0988 格 ≈ 2.8pt。
- `check_label_pair_split`：`max_dist` 由"0.55 格 × cell_pt"改为**常量 pt** `max_dist_pt=17.6`
  （= 0.55 格 @1.0cm 的 15.6pt + 新间距比旧 0.03 格多出的 1.95pt）。密度变化不再改判据口径。
- 电源符号（V/VAC/I）保留 0.03 格：它的"贴符号 ≤1.2 格"预算（`label_rule_cases`）就是按 0.03 标定的，
  物理契约会把外侧 val 再外推 ~0.07 格（实测 ce_divider_bias VCC.val 1.213 越界）。

**效果**：P3 `label_overlap` 3 → 0；`pair` 判据 34 张全 0（含 G14 的 0.56 格临界形态）。

## 4. G24：反馈线穿运放三角

根因：运放走线禁区旧口径 `_pad(rect,-0.5)` 只到 x=bx+1.5，三角顶点在 x=bx+2；反馈线（net 4, Rf）
沿 x=3.5 下来再横走 (3.5,4)→(4,4) 从顶点内侧穿进三角。
改法：禁区取 `sym.bbox("U")`（罩到顶点），标签/器件避让盒仍用 v1.11.0 的 ±0.92。
验证（三角多边形内部采样逐段求交）：before 2 段落入三角，after 0 段，net 4 改走 (4.5,1.0)→(4.5,4.0)→(4.0,4.0)。

## 5. 变异（门有牙）

```
MUT-A1  端子斜挪半格      → ok=true  lead_orthogonal 点名「端子→引脚段斜穿（Δ=(0.500, 0.500) 格）」
MUT-A2  端子纵移 1 格     → ok=true  terminal_pin   点名「端子坐标 != 同名字形引脚坐标（差 0.000, 1.000 格）」
MUT-L11 PAIR_GAP_PT=0    → ok=true  P3 label_overlap 转红（RC1|3kΩ、RC2|3kΩ …）
== MUTATIONS: PASS ==（含既有 MUT-GEOM-a..e / L1..L10 / Z5）
```

编号说明：任务书写"MUT-L9"，但 `MUT-L9` 已被 `pair_order` 占用，故新变异顺延为 **MUT-L11**。

## 6. 门禁复跑（零 env 外挂，PYTHONPATH/TECTONIC_CACHE_DIR 见 §8）

| 门 | 结果 |
|---|---|
| `test/run_all.py` | **共 71 项：通过 71、跳过 0、失败 0**（10.5 分钟） |
| `tools/sch_render_golden.py --gate` | **render 42/42，预言机 42/42** |
| `test/cases/tikz_geom_cases.py`（34 张） | 33 OK / 1 XX（G11 存量）/ 8 N/A |
| `test/cases/tikz_geom_cases.py --mutations` | PASS |
| `test/cases/layout_rule_cases.py` | 75 checks, 0 failures |
| `test/cases/label_rule_cases.py` | 21 checks, 0 failures |
| `test/cases/schematic_real_problems.py`（P1–P3） | ALL PASS |

```verify
tikz_cases: PASS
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

> v1.12.0 的 42/42 是**假绿**：预言机读模型引脚、看不见墨迹；45° 斜臂与"端子≠引脚"
> 在基线下始终 42/42。本期两条新判据补上了这段盲区。

## 7. 提交清单（B4 逐行对）

| 文件 | 本提交 |
|---|---|
| scripts/schematic_symbols.py | 修改（+53 行） |
| scripts/schematic_grid.py | 修改 |
| scripts/schematic_labels.py | 修改（间距物理契约） |
| scripts/netlist_erc.py | 修改（N1） |
| tools/tikz_emit.py | 修改（D/S 与角色引脚名） |
| test/cases/tikz_geom_cases.py | 修改（两条判据 + 3 个变异 + pt 阈值） |
| test/run_all.py | 修改（补注册几何变异门） |
| REPORT-v1.13.0-S1.md | 新增（本报告） |

`python tools/check_report_commit.py REPORT-v1.13.0-S1.md HEAD` → **PASS**
（文件覆盖 / 改动属实 / 数字可复现三项均为 0 problem，实测输出见交付回执）。

## 8. 证据与复跑

- before/after 图（同一条 sch_render_golden 管线渲染，13 张），绝对路径：
  D:\DSHwork\v1120-work\test\out\schematic\v2-progress\s1\before\
  D:\DSHwork\v1120-work\test\out\schematic\v2-progress\s1\after\
  文件名 G1 G2 G3 G4 G5 G6 G7 G13 G15 G16 G17 G18 G24.png
- 扫描/批跑日志：
  D:\DSHwork\v1120-work\test\out\geom-scan-v1130.log
  D:\DSHwork\v1120-work\test\out\run_all_v1130_s1_final.log
- 复跑命令：

```powershell
$env:PYTHONPATH="D:\DSHwork\v1120-work\.pylibs;D:\DSHwork\v1120-work\scripts;D:\DSHwork\v1120-work\tools;D:\DSHwork\v1120-work\test\cases"
$env:TECTONIC_CACHE_DIR="D:\DSHwork\v1120-work\tools\tex-cache"
$PY = "C:\Users\GGY10\.dsh\cache\dsh-vision-toolkit\python\0eaa22a0d1d0dd6d-0074ead2ac203430-py313-win32-x64\Scripts\python.exe"

& $PY tools\sch_render_golden.py --gate                 # 42/42 + 42/42
& $PY test\cases\tikz_geom_cases.py --mutations          # 含 MUT-A1/A2/L11
& $PY test\cases\tikz_geom_cases.py G1 G2 G3 G4 G5 G6 G7 G13 G15 G16 G17 G18 G24
& $PY test\cases\schematic_real_problems.py              # P1-P3 全绿
& $PY test\run_all.py                                    # 71/71
& $PY tools\check_report_commit.py REPORT-v1.13.0-S1.md HEAD
```

## 9. 未进入

- **S2（能力 E：障碍）**：三端管/运放字形未进 `bodies`、`diagonal=[]` 假绿的排查与修复——未开始。
- 其余期（B 形状 / C 框图族 / N2 全量）未开始。
