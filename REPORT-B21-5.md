# REPORT-B21-5（修补轮）：IC 块外观 + 34 张 SVG 墨迹视觉门

> 基线：`feat/tikz-34` @ `391ba0c`（B21-5 首笔）；本轮修补未提交前 HEAD 不变。
> 环境：`D:\DSHwork\tikz-work`；Python 3.13（dsh-vision-toolkit）；`.pylibs`；tectonic。
> 所有数字均由本文件末尾命令在当前工作区重跑得到，原始日志在 `test/out/b21/`。

## 0. 一分钟状态

| 项 | 结果 | 证据 |
|---|---|---|
| A8：G22（7805）块内 `IN/7805/OUT` 分离 | 绿 | `G22/G22.png` 目视 + `block-text-overlap=0` |
| A8：`IC₁` 不再骑 `OUT` 引脚线 | 绿 | `IC₁` 置于块正上方（`_IC_ORDER` 首位 `above`），与引脚线净距 ≥2px |
| A8：G22 右下 `100 μF / 100 Ω` 不再叠成乱码 | 绿 | `G22/G22.png` 目视 |
| A8：块宽按内容自适应（非端子数） | 绿 | `schematic_grid.py` IC 分支 `need = 2×0.36 + 0.16·w_l + 0.20·max(len(model),3) + 0.16·w_r + 0.24`；G22 的 7805 块 2cm→3cm |
| A4：34 张 × 5 条机判全 0 | 绿 | `geom_scan_final.log` / `geom-scan.json` |
| A4：导线段改吃最终 SVG 墨迹 | 绿 | `_wire_segments(svg_data, sidecar)`；锚点式 `(M1.B)` 也进判据 |
| 变异门 4/4 必红 | 绿 | `mut_final.log`：a/b/c/d 全 `ok:true` |
| tikz_cases 9/9 | 绿 | `tikz_cases_final.log`：`== TOTAL: PASS ==` |
| tikz_symbol_cases 54/54 | 绿 | `symbol_final.log`：`54 项检查，0 项失败` |
| run_all 全量 | 绿 | `run_all_final.log`：`共 35 项：通过 35、跳过 0、失败 0` |

## 1. A8：G22 的 7805 块

### 1.1 块宽按内容自适应

旧逻辑块宽 `w` 只与端子数有关（`max(...)` 后固定 2cm）。把 10pt 型号 `7805`
（≈0.20cm/字）+ `\tiny` 脚名 `IN`/`OUT`（≈0.16cm/字）+ 左右净距塞进 2cm 后，
三串文字在同一行挤成 `IN7805OUT`（目视读作 `7805UT`）。

`schematic_grid.py` 的 `IC` 分支新增内容宽度估算（见上表公式），G22 的块
2cm→3cm（tex x 8.5..11.5，中心 10.0）。块为整数格宽，无法取 2.5cm。

### 1.2 `IC₁` 位号上移

G22 的块左右面正中是引脚引出线，位号按 `above-right` 会骑在 `OUT` 引出线上，
且探出画面右边界（旧页面 2.03:1 超宽，门 D 短边 4.43cm < 5 失败）。

`schematic_labels.py` 的 `_IC_ORDER` 改为 `("above", "above-right", "below-right",
"below", "above-left", "below-left", "right", "left")`——正上方同时避开引出线与
右边界。配合 `schematic_specs.py` 的 G22 `size_cm: 10`，页面 9.95×5.05cm，门 D
短边 5.05cm 通过。

### 1.3 G3：数值 `2 kΩ` 不再压在 C₂ 符号上

G3 的 `R_E` 位号先占 `left` 面，其数值 `2 kΩ` 只剩 `above-right` 可用，正好落进
C₂ 的 body（PNG 上表现为 `2 kΩ` 印在电容两片极板之间）。

`schematic_labels.py` 新增"位号让面给数值"：
- 若数值除位号所占面外已无**全净**面（`acceptable` 口径），让位号重选到另一面；
- 让位守卫用新增的 `hard_free()`——只判硬伤（压线 R26 / 距本体 R25 / 压导线 R12 /
  压器件 R13 / 出画布 / 压三端字形 / 压块框），**不含** R27 边际软伤（密集布局里
  不可免，`pick` 兜底字典序本就把它排最后）。
- 效果：`R_E` 位号退到 `above-left`（仅 R27），`2 kΩ` 占 `left`（全净），
  PNG 目视两者均离 C₂ 本体 ≥0.3cm。

## 2. A4：几何门（5 条机判，全部改吃 SVG 墨迹）

`test/cases/tikz_geom_cases.py`：

1. `diagonal-wire`：导线段斜率既非 0 也非无穷 → 红。
2. `label-on-border`：标签盒与矩形块可见边线相交 → 红。
3. `wire-through-body`：导线段两端在块外、中间穿入透明矩形块 → 红。
4. `label-label-overlap`：两标签盒横纵交叠均 ≥2px（真叠字）→ 红。
5. `block-text-overlap`：第 4 条发生在矩形块内部（型号与脚名挤成一团）→ 红。

导线段**不再**来自 tex 的数字坐标正则，而是 `_wire_segments(svg_data, sidecar)`
从最终 SVG 墨迹取段：排除完全落在二端器件符号区（引脚 bbox ±0.5 格）的符号笔画、
排除长度 <0.3 格的短段。锚点式 `\draw (x,y) -- (M1.B)` 由此也能被抓。

### 2.1 G19 的 `V_{in1}` 下标误报（已修）

`_runs_overlap` 旧阈值 `ov <= 1.0px` 把 `Vin` 与下标 `1` 的 1.26px 侧边距
（side bearing）判成叠字。改为 `ov <= max(1.0, 0.30*fs)`：真叠字（MUT-GEOM-d 的
`ZZ` 压 `7805`）交叠 5.53px，仍红；正常下标不误报。

### 2.2 34×5 机判表（全 0）

| ID | diag | wbody | lborder | lover | btov |
|---|---|---|---|---|---|
| G1–G11 | 0 | 0 | 0 | 0 | 0 |
| G12 | 0 | 0 | 0 | 0 | 0 |
| G13–G26 | 0 | 0 | 0 | 0 | 0 |
| L1–L5 | 0 | 0 | 0 | 0 | 0 |
| F1–F3 | 0 | 0 | 0 | 0 | 0 |

不参与（8 张非原理图：曲线/波形/剖面）：`L6`、`S1–S4`、`C1–C3`。

原始 JSON：`test/out/b21/geom-scan.json`。

## 3. 变异门 4/4（门自证不放水）

| 变异 | 注入 | 期望 | 实测 |
|---|---|---|---|
| MUT-GEOM-a | G22 数字坐标斜线 | diagonal 红 | `diagonal: 1` |
| MUT-GEOM-b | G25 块边框上 `BORDERLABEL` | label-on-border 红 | `["BORDERLABEL"]` |
| MUT-GEOM-c | G1 **锚点式**斜线 `-- (Q1.B)` | diagonal 红 | `diagonal: 1, anchor: Q1.B` |
| MUT-GEOM-d | G22 块内 `\tiny ZZ` 压型号 | block-text-overlap 红 | `["ZZ|7805"]` |

## 4. tikz_cases 9/9

`CASES = ["G1","G12","G14","G17","G22","G25","L2","L5","F1"]`。
本轮 G22 页面 9.95×5.05cm（`size_cm: 10`），门 D 通过；其余各项（C1/C2/C3 端点、
E/E2 标注、oracle）逐个核过。`tikz_cases_report.json` → `== TOTAL: PASS ==`。

## 5. 回归

| 门 | 结果 | 日志 |
|---|---|---|
| tikz_geom_cases（42 项 / 34 张） | 34 OK + 8 N/A，5 条全 0 | `geom_scan_final.log` |
| tikz_geom_cases --mutations | 4/4 红 | `mut_final.log` |
| tikz_cases | 9/9 PASS | `tikz_cases_final.log` |
| tikz_symbol_cases | 54/54 | `symbol_final.log` |
| run_all.py（35 项） | 35 通过 / 0 失败 | `run_all_final.log` |

## 6. PNG 目视（本轮实看）

- `test/out/schematic-tikz/G22/G22.png`：块内 `IN` / `7805` / `OUT` 三串分离，
  `GND` 在块内下方；`IC₁` 在块正上方、不碰引脚线；`100 μF`/`100 Ω`/`R_L` 无叠字。
- `test/out/schematic-tikz/G25/G25.png`：555 块内 8 脚名沿四边、型号居中；
  `IC₁` 在块右上方、不骑线；`10 kΩ`/`1 kΩ`/`10 nF`/`10 μF` 均离本体。
- `test/out/schematic-tikz/gscan_G3/gscan_G3.png`：`2 kΩ` 位于 `R_E` 左侧净区，
  不再压 C₂ 极板。

## 7. 已知边界（不粉饰）

- `wire-through-body` 按既有设计只查**透明矩形块**（IC/BLOCK/门/DFF/TRI/MUX/
  COUNTER）；Q/M/J/U/OPAMP/SUM 的 `block_rect` 是含引脚的 bbox，不查。
  两终端器件（R/C）本体之间的跨体走线属 B21 之前的路由层，本笔未改动——
  G25 的 `R2` 与 VCC 立线即为该形态（立线从电阻本体中间穿过，无连接点）。
- G12 走菱形桥式模板（`bridge_style="diamond"`），几何扫描与 tikz_cases 同口径。

## 8. 变更清单（本轮）

```
 M scripts/schematic_grid.py     IC 块宽按内容长度自适应
 M scripts/schematic_labels.py   _IC_ORDER above 优先；位号让面给数值 + hard_free()
 M test/cases/schematic_specs.py G22 size_cm: 10
 M test/cases/tikz_cases.py      与几何门同口径（G12 菱形 / 其余 ladder）
 M test/cases/tikz_geom_cases.py 5 条机判改吃 SVG 墨迹；G19 下标阈值；变异 c/d
 M tools/tikz_emit.py            l/a 标签压字退回计划面；Q/M/J 消灭锚点式导线
 M test/out/schematic-tikz/G1/G1.tex、G17/G17.tex   （证据产物随发射器重生成）
```

## 9. 复跑命令

```powershell
$env:PYTHONPATH='D:\DSHwork\tikz-work\.pylibs'
$py='C:\Users\GGY10\.dsh\cache\dsh-vision-toolkit\python\0eaa22a0d1d0dd6d-0074ead2ac203430-py313-win32-x64\Scripts\python.exe'
& $py test\cases\tikz_geom_cases.py
& $py test\cases\tikz_geom_cases.py --mutations
& $py test\cases\tikz_cases.py
& $py test\cases\tikz_symbol_cases.py
& $py test\run_all.py
```
