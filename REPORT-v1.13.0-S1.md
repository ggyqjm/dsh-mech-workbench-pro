# v1.13.0 S1 检查点报告（能力 A，含返工 S1+）

> 任务书：_archive 下的《任务-Trea-v1.13.0-能力补齐.md》§S1。
> 第一版（5cdbd6b）被判**未通过**：判据量的是计划坐标，G2/G6/G16 的
> 墨迹斜线、G18 QP 的纵贯线、G24 运放引线穿三角都没被抓住。
> 本轮按**墨迹**返工（S1+），S1 的四类病全部归零后停；**S2 未开始**。

## 0. 自检表

| № | 项 | 判定 | 证据 |
|---|---|---|---|
| B0 | 端子 = 字形引脚（M/J 用实测锚点；Q 保持注册表 ±1 供 mpl 复用） | **PASS** | 13 张三端管图 `ink=0`；`lead=0`、`tpin=0`（§4） |
| B1 | 三条判据接入几何门：`lead-orthogonal` / `terminal-pin-coincident` / `glyph-ink-lead` | **PASS** | 34 张全 0（G11 存量 detach 除外） |
| B2 | 42 金标准渲染 + 预言机 | **PASS** | render 42/42、oracle 42/42（§6） |
| B3 | 几何门 34 张 | **PASS（1 存量）** | 33 OK / G11 `detach=1`（基线与本期一致）/ 8 N/A |
| B4 | 报告 ↔ 提交一致 | **PASS** | `tools/check_report_commit.py`（§8） |
| B5 | 变异 MUT-A1/A2/A3/A4 + MUT-L11 | **PASS** | 五条全红并点名（§5） |
| B6 | 锚点探针门（真编译读锚点） | **PASS** | 18 项、容差 0.01pt（§2） |
| B7 | tex 快速门：斜段 / 翻转反侧 | **PASS** | 34 张各 0 条；MUT 各自命中（§3、§5） |
| B8 | S2 | **未进入** | 按检查点停，等方向 |

## 1. 四类病与修法（能力级，无逐图特例）

| 病 | 旧实现 | 修法 |
|---|---|---|
| 半格平移 | `stop=(bc[0], -bc[1]±0.5573)` 直接拼 tikz 坐标，漏 `to_tikz` 的 `x0/y0` | 删数值停点，统一 `\draw (tpos) -- (M1.D);` |
| D/S 符号反 | `dy_tikz = -0.5573 if D else +0.5573` | 锚点式引线，符号由锚点决定 |
| 常数错 | `0.5573` 是 npn 常数；MOS/JFET 实测 `0.7701` | 锚点表 `TIKZ_ANCHORS`（探针实测） |
| 翻转镜像 | `flip` 就无条件 `yscale=-1` | `mirror = flip != NATIVE_C_DOWN[shape]`；M/J 端子 orient 同表 |

`NATIVE_C_DOWN = {npn:False, pnp:True, nmos:False, pmos:True,
njfet:False, pjfet:True}` 是唯一真源，被 `tools/tikz_emit.py` 与
`scripts/schematic_grid.py` 两处消费；Q 的注册表引脚仍按 npn 口径（`mpl`
复用），布局翻转按 `e_up`，字形镜像按原生朝向——两者都对着同一张表校验。

## 2. 锚点表（真编译 `\pgfpointanchor` 实测）

`tools/anchor_probe.tex` + `test/cases/tikz_anchor_cases.py`：6 型 × 3 脚 +
2 个 `yscale=-1` 翻转 = 18 项，容差 **0.01pt**，全 PASS。实测值（cm）：

| 形状 | G / B | C / D | E / S |
|---|---|---|---|
| npn | (−0.8399, 0) | (0, +0.7701) | (0, −0.7701) |
| pnp | (−0.8399, 0) | (0, **−0.7701**) | (0, **+0.7701**) |
| nmos | (−0.9800, 0) | (0, +0.7701) | (0, −0.7701) |
| pmos | (−0.9800, 0) | (0, **−0.7701**) | (0, **+0.7701**) |
| njfet | (−0.9800, **−0.2695**) | (0, +0.7701) | (0, −0.7701) |
| pjfet | (−0.9800, **+0.2695**) | (0, **−0.7701**) | (0, **+0.7701**) |

p 型字形原生上下镜像——这是 MUT-A4 与 G18 QP 的直接依据。

## 3. 墨迹级判据 `glyph-ink-lead`

`check_glyph_ink_lead` 直接吃最终 SVG 墨迹（不再信任计划坐标）：

1. 字形外圆（r=0.5 格）之外的引线笔迹必须轴对齐；
2. 引线不得与字形自带笔画交叉、不得穿入字形内部；
3. **贯通**：中点落在中心 0.35 格内、长度 ≥0.9 格 → 红（不设 r 上限）。
   旧版 `max(r1,r2) <= 0.82` 是手填的：G18 的 cell=1.093cm 时端子半径
   0.915 格 > 0.82，纵贯线会漏检；本轮删掉上界，改为"长度 + 穿心"：

    for seg, r1, r2 in glyph_segs:
        lens = math.hypot(seg["p2"][0] - seg["p1"][0],
                          seg["p2"][1] - seg["p1"][1])
        mx = (seg["p1"][0] + seg["p2"][0]) / 2.0
        my = (seg["p1"][1] + seg["p2"][1]) / 2.0
        rmid = math.hypot(mx - cc[0], my - cc[1]) / cell
        if lens >= 0.9 * cell and rmid <= 0.35:
            bad.append({"designator": blk["name"], "why": "through", ...})

MUT-A3（锚点表 D 取负）与 MUT-A4（pnp 原生朝向改错）的 `why` 都是
`through`，不是靠 `cross` 蒙到（§5 原样贴出）。

## 4. 每图 before → after

before = v1.12.0 的计划坐标实测 + 按旧渲染器统计的墨迹违例
（Q 族 lead/tpin 来自旧报告；ink 按"数值停点/镜像反侧"逐图数）。
after = 本次实测（`tikz_geom_cases.py` 的 `lead/tpin/ink` 三列）。

| 图 | 三端管 | before lead | before tpin | before ink | after lead | after tpin | after ink |
|---|---|---|---|---|---|---|---|
| G1 | Q1 | 2 | 2 | 0 | 0 | 0 | 0 |
| G2 | M1 | 0 | 3 | 2 | 0 | 0 | 0 |
| G3 | Q1 | 2 | 2 | 0 | 0 | 0 | 0 |
| G4 | Q1,Q2 | 4 | 4 | 0 | 0 | 0 | 0 |
| G5 | Q1,Q2 | 4 | 4 | 0 | 0 | 0 | 0 |
| G6 | M1,M2 | 0 | 6 | 4 | 0 | 0 | 0 |
| G7 | Q1,Q2 | 4 | 4 | 0 | 0 | 0 | 0 |
| G13 | Q1 | 2 | 2 | 0 | 0 | 0 | 0 |
| G15 | Q1 | 2 | 2 | 0 | 0 | 0 | 0 |
| G16 | J1 | 0 | 3 | 2 | 0 | 0 | 0 |
| G17 | Q1,Q2,Q3 | 6 | 6 | 0 | 0 | 0 | 0 |
| G18 | QP,QN | 4 | 4 | 2 | 0 | 0 | 0 |
| G24 | 无（对照） | 0 | 0 | 0 | 0 | 0 | 0 |
| **合计** | | **30** | **42** | **10** | **0** | **0** | **0** |

before ink 明细：G2 两条数值停点（dx=−0.5）、G6 四条（两只 MOS）、
G16 两条、G18 QP 两条镜像反侧（1.54 格纵贯）。

## 5. 变异（门有牙）

```
MUT-A1 端子斜挪半格        → lead_orthogonal  点名「Δ=(0.500, 0.500) 格」
MUT-A2 端子纵移 1 格       → terminal_pin     点名「差 0.000, 1.000 格」
MUT-A3 锚点表 D 取负        → glyph_ink through 点名 M1
        detail: 引线纵贯字形（两端 r=0.77/0.55 格，中点 r≈0.0，长 1.32 格）
MUT-A4 pnp 原生朝向改错     → glyph_ink through 点名 QP（干净态 ink=0）
        detail: 引线纵贯字形（两端 r=1.00/0.55 格，中点 r=0.22，长 1.55 格）
MUT-L11 PAIR_GAP_PT=0      → P3 label_overlap 转红（8 对 des|val）
== MUTATIONS: PASS ==
```

`MUT-A3/A4` 的 `why` 均为 `through`：判据自己抓的，不是 `cross` 顺带蒙到。

## 6. G24：不是"块框"，是运放引线

SVG 里 `<rect>` 计数 **0**；所谓"套住三角的框"其实是 `tikz_emit` 对无
`exact_anchors` 的 op amp 发的 L 形引线：`(2,2)→(3,2)→(3,4)`、
`(2,6)→(3,6)→(3,4)`，竖直段 x=bc 纵贯三角；out 又反向穿回。

改法：引线改由布局器作为**声明导线**下发（`schematic_grid` 的
`_anchor_leads`）：沿本体左边界竖直落到实测 `-`/`+` 锚点行，再 0.19 格
短头接到锚点；out 直接向右接 `out` 锚点。效果：G24 裁图三角内无纵线，
SVG 中心列纵贯段消失；G8/G9/G19/G20/G24 几何门全绿、42 金标准全过。

## 7. 门禁复跑

| 门 | 结果 |
|---|---|
| `test/run_all.py` | **共 74 项：通过 74、失败 0** |
| `tools/sch_render_golden.py --gate` | **render 42/42，预言机 42/42** |
| `test/cases/tikz_geom_cases.py`（34 张） | 33 OK / 1 XX（G11 存量）/ 8 N/A |
| `test/cases/tikz_geom_cases.py --mutations` | PASS（含 A1/A2/A3/A4/L11） |
| `test/cases/tikz_anchor_cases.py` | PASS（18 项，0.01pt） |
| `test/cases/tikz_tex_diag_cases.py` | PASS（34 张 0 条；MUT 1 条） |
| `test/cases/tikz_tex_flip_cases.py` | PASS（34 张 0 条；MUT QP 2 条） |
| `test/cases/layout_rule_cases.py` | 75 checks, 0 failures |
| `test/cases/label_rule_cases.py` | 21 checks, 0 failures |
| `test/cases/schematic_real_problems.py` | P1–P3 ALL PASS |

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

## 8. 证据与复跑

- before/after 图（同一条 `sch_render_golden` 管线，13 张）：
  `test/out/schematic/v2-progress/s1/before/`
  `test/out/schematic/v2-progress/s1/after/`
- 本轮 G18/G13/G24 放大复核：
  `test/out/schematic/v2-progress/s1/after/G18.png`、
  `test/out/schematic/v2-progress/s1/after/G13.png`、
  `test/out/schematic/v2-progress/s1/after/G24.png`
  （QP 箭头在发射极、指基极；三角内无纵线；三角外无框）。
- 复跑命令：

```powershell
$env:PYTHONPATH="D:\DSHwork\v1120-work\.pylibs;D:\DSHwork\v1120-work\scripts;D:\DSHwork\v1120-work\tools;D:\DSHwork\v1120-work\test\cases"
$env:TECTONIC_CACHE_DIR="D:\DSHwork\v1120-work\tools\tex-cache"
$PY = "C:\Users\<you>\.dsh\cache\dsh-vision-toolkit\python\0eaa22a0d1d0dd6d-0074ead2ac203430-py313-win32-x64\Scripts\python.exe"

& $PY tools\sch_render_golden.py --gate                 # 42/42 + 42/42
& $PY test\cases\tikz_geom_cases.py                       # 33 OK + G11 存量
& $PY test\cases\tikz_geom_cases.py --mutations           # 含 A1/A2/A3/A4
& $PY test\cases\tikz_anchor_cases.py                     # 锚点表 18 项
& $PY test\cases\tikz_tex_diag_cases.py                   # 斜段 0 + MUT
& $PY test\cases\tikz_tex_flip_cases.py                   # 反侧 0 + MUT QP
& $PY test\run_all.py                                     # 74/74
```

## 9. 变更清单（本提交）

| 文件 | 改动 |
|---|---|
| `scripts/schematic_symbols.py` | 新增 `TIKZ_ANCHORS` / `OPAMP_ANCHORS` / `NATIVE_C_DOWN` / `glyph_pins()`；三端管端子改读实测锚点 |
| `scripts/schematic_grid.py` | 侧脚节点保留锚点 x；M/J 端子 orient 走 `NATIVE_C_DOWN` 同表；运放锚点引线作为声明导线下发 |
| `tools/tikz_emit.py` | 删 M/J 数值停点；Q/M/J 节点位置取 `glyph_center`；镜像开关改 `flip != NATIVE_C_DOWN`；运放引线移出（避免双墨迹） |
| `test/cases/tikz_geom_cases.py` | 判据改 `glyph_pins`；新增 `glyph-ink-lead`（含贯通分支）；MUT-A3/A4 |
| `test/cases/tikz_anchor_cases.py` | 新增：真编译探针 vs 锚点表（18 项，0.01pt） |
| `test/cases/tikz_tex_diag_cases.py` | 新增：tex 层斜段快速门 + MUT |
| `test/cases/tikz_tex_flip_cases.py` | 新增：tex 层翻转反侧快速门 + MUT QP |
| `test/cases/layout_rule_cases.py` | 半格量化存量登记补 M/J 实测锚点/运放锚点引线（判据阈值未动） |
| `tools/anchor_probe.tex` | 新增：锚点测量探针（\pgfpointanchor） |
| `test/run_all.py` | 注册三条新门 |
| `REPORT-v1.13.0-S1.md` | 本报告 |

## 10. 未进入

- **S2（能力 E：障碍）**、B 形状、C 框图族、N2 全量：均未开始。
