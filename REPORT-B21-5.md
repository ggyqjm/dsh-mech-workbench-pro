# REPORT-B21-5：IC 块修复 + 34 张视觉门（收工报告）

> 基线 HEAD：`eb322eb`（B21-4 第二笔：L 族标定链路修复 + oracle 变严 + 门 A/B）。
> 环境：`D:\DSHwork\tikz-work`（分支 feat/tikz-34）；dsh-vision-toolkit python 3.13；
> worktree 自带 .pylibs；tectonic（tex-spike 缓存）；git 2.56。
> 全部数字出自当前 HEAD 可重跑命令；原始日志见 test/out/b21/。

## 0. 一分钟状态

- **A8 IC 块修复完成**：G22(7805)/G25(555) 弃用 dipchip，改用自绘 `\node[rectangle, draw]`
  矩形 + 型号文本（`{7805}`/`{555}`）+ 按端子所在边手放脚名（IN/OUT/GND、
  VCC/DIS/RST/TRG/THR/CV）。桥式模板仅 G12（无 IC），G22/G25 走 ladder 保留块。
- **A4 几何门铺到 34 张**：三条机判（diagonal-wire / label-on-border /
  wire-through-body）全绿——26 张原理图全部 diag=0 / lborder=0 / wbody=0，
  8 张特殊图（C1–C3 曲线、L6 波形、S1–S4 剖面）不参与几何门。
- **tikz_cases 扩到 9 张全绿**：G1/G12/G14/G17/G22/G25/L2/L5/F1，含 IC 类（G22/G25）
  与块类（L2/L5/F1）。
- **变异门双红**：MUT-GEOM-a（G22 注入斜线 → diag=1）+ MUT-GEOM-b（G25 框上注入
  BORDERLABEL → lborder 命中）。
- **门 A 双红**：MUT-W21-a（删线 → floating）+ MUT-W21-b（端口回端子 → short）。
- **回归全绿**：tikz_symbol 54/54；schematic_cases 24/24；golden_check 545 条 0 diff；
  backend_parity 5/5 + MUT-V5 红；figure_cases 48/48。

## 1. A8 IC 块修复（G22/G25）

### 根因
旧 IC 渲染走 circuitikz `dipchip`，引脚锚点按编号钉死在左右两侧（1/2/3 左、
4/5/6 右）。spec 按功能排端子（7805: IN 左/OUT 右/GND 下；555: 8 脚按功能分四边），
跨侧端子被拉成斜线穿本体。

### 修法（tools/tikz_emit.py）
- IC 分支弃用 dipchip，改用 `\node[rectangle, draw, minimum width=Xcm, minimum height=Ycm]
  (IC1) at (cx,cy) {7805}` 自绘矩形。
- 脚名按端子所在矩形边定锚点（west/east/north/south），沿"中心→端子"方向向内推
  0.22cm，避免压边框。
- 块内必须有型号：7805 / 555。
- 修闭包变量遮蔽 bug：IC 分支内 `x0,y0=rect` 覆盖 `to_tikz` 闭包帧原点 → 改名
  `rx0,ry0`。
- 修 bridge_style bug：`_embed_bridge_diamond` 只处理 2 端负载，blocks=[] → G22 的
  7805 被丢弃。改为仅 G12 用 diamond，其余用 None（ladder）。

### tikz_symbol_cases 断言更新
- G22：断言 `rectangle + {7805}` + 脚名 IN/OUT/GND。
- G25：断言 `rectangle + {555}` + 脚名 VCC/DIS/RST/TRG/OUT/THR/CV/GND。
- 54/54 通过。

## 2. A4 几何扫描器（tikz_geom_cases.py）

三条机判（新文件 test/cases/tikz_geom_cases.py）：
- `SLOPE_TOL = 1e-6`：导线段 dx/dy 都 > tol → diagonal-wire。
- `BORDER_BAND = 0.4 px`：标签盒与块描边重叠 → label-on-border。
- `INTERIOR_EPS = 0.6 px`：线段两端都在块外、中间穿入 → wire-through-body。

过滤修正：label-on-border 和 wire-through-body 只查**矩形块**（IC/BLOCK/门/DFF/TRI/
MUX/COUNTER），排除非矩形块（Q/M/J 晶体管、U/OPAMP 运放、SUM 求和圆）——它们的
block_rect 是含引脚的 bbox 不是可见边框。

### 34×3 机判表（全绿）

| ID | ok | diag | wbody | lborder |
|---|---|---|---|---|
| G1 | ok | 0 | 0 | 0 |
| G2 | ok | 0 | 0 | 0 |
| G3 | ok | 0 | 0 | 0 |
| G4 | ok | 0 | 0 | 0 |
| G5 | ok | 0 | 0 | 0 |
| G6 | ok | 0 | 0 | 0 |
| G7 | ok | 0 | 0 | 0 |
| G8 | ok | 0 | 0 | 0 |
| G9 | ok | 0 | 0 | 0 |
| G10 | ok | 0 | 0 | 0 |
| G11 | ok | 0 | 0 | 0 |
| G12 | ok | 0 | 0 | 0 |
| G13 | ok | 0 | 0 | 0 |
| G14 | ok | 0 | 0 | 0 |
| G15 | ok | 0 | 0 | 0 |
| G16 | ok | 0 | 0 | 0 |
| G17 | ok | 0 | 0 | 0 |
| G18 | ok | 0 | 0 | 0 |
| G19 | ok | 0 | 0 | 0 |
| G20 | ok | 0 | 0 | 0 |
| G21 | ok | 0 | 0 | 0 |
| G22 | ok | 0 | 0 | 0 |
| G23 | ok | 0 | 0 | 0 |
| G24 | ok | 0 | 0 | 0 |
| G25 | ok | 0 | 0 | 0 |
| G26 | ok | 0 | 0 | 0 |
| L1 | ok | 0 | 0 | 0 |
| L2 | ok | 0 | 0 | 0 |
| L3 | ok | 0 | 0 | 0 |
| L4 | ok | 0 | 0 | 0 |
| L5 | ok | 0 | 0 | 0 |
| F1 | ok | 0 | 0 | 0 |
| F2 | ok | 0 | 0 | 0 |
| F3 | ok | 0 | 0 | 0 |
| L6 | N/A | — | — | — |
| S1 | N/A | — | — | — |
| S2 | N/A | — | — | — |
| S3 | N/A | — | — | — |
| S4 | N/A | — | — | — |
| C1 | N/A | — | — | — |
| C2 | N/A | — | — | — |
| C3 | N/A | — | — | — |

原始 JSON：test/out/b21/geom-scan.json。

### 变异必红（门自证）
- MUT-GEOM-a：G22 注入斜线 `\draw (0.5,-0.5) -- (2.5,-2.5)` → diag=1，红。
- MUT-GEOM-b：G25 在块边框注入 `\node at (4.5,-3.0) {BORDERLABEL}` → lborder 命中，红。

## 3. tikz_cases 扩到 9 张全绿

CASES = ["G1","G12","G14","G17","G22","G25","L2","L5","F1"]（从 3 张扩到 9 张）。

| ID | page_cm | 关键阶段 | 结果 |
|---|---|---|---|
| G1 | 7.92×9.00 | C1/C2/C3/E/E2/oracle 全绿 | PASS |
| G12 | 9.00×5.88 | 同上 | PASS |
| G14 | 7.27×9.00 | 同上 | PASS |
| G17 | 9.95×5.69 | 同上 | PASS |
| G22 | 9.00×5.10 | 同上 | PASS |
| G25 | 9.00×8.19 | 同上 | PASS |
| L2 | 9.00×8.20 | 同上 | PASS |
| L5 | 5.94×9.00 | 同上 | PASS |
| F1 | 9.00×6.18 | 同上 | PASS |

原始报告：test/out/schematic-tikz/tikz_cases_report.json。

### 修复细节

#### C3 列距（G14/G25）
- **问题**：G25 的 R1/IC1@4.0 与 C2@5.0 列距 1.0 < 2.0（C3 红）；G14 类似。
- **修法**：`_align_candidates` 保留 ±1 候选（IC 脚直落器件需要），C3 列距移到
  `_axis_ok._vertical_column_ok` 强制——竖直薄器件（宽 ≤0.6）的列中心须距已有
  块中心/竖直薄器件中心 ≥ 2 格（同列 ≤0.25 允许堆叠）。列候选扩到 ±1/±2/±3/±4，
  让运放输入电容（G20 C2）能绕过相邻块找到合法列。

#### D 短边（L2/F1）
- **问题**：L2 横向 2 个 TRI（3.91cm 高）、F1 横向 3 个块（2.71cm 高），短边 < 5cm。
- **修法**：少脚块（TRI/Block/Sum，左右脚合计 ≤ 4）拉高到至少 7 行；多脚块
  （MUX 等）和 IC 维持原高。L2→8.20cm、F1→6.18cm、L5→9.00cm 均过。

## 4. 34 张实际观察（逐图）

- **G1**：7.92×9.00cm；Q1 列@5.0，R1/R3@0.0、R2/R4/RB/RE/RC@6.0 列距 2.0；
  19 标签全离框；oracle 绿。
- **G2**：无块无 IC；纯分立件，列距合规；标签无压框。
- **G3**：Q1+Q2 双管；列距 2.0；标签盒不碰边框。
- **G4**：运放 U1 三角形非矩形，lborder/wbody 豁免；其余干净。
- **G5**：同 G4 类。
- **G6**：无块；列距合规。
- **G7**：无块；列距合规。
- **G8**：无块；列距合规。
- **G9**：块图；矩形块列距 2.0；无斜线穿体。
- **G10**：无块；列距合规。
- **G11**：无块；列距合规。
- **G12**：菱形桥式；D1–D4 四臂等长；VAC/C/RL 位号齐；无斜线。
- **G13**：无块；列距合规。
- **G14**：运放 U1@3.5；C1/C2 同列@0.0 堆叠；R1/R2/R3@6.0；列距 2.0。
- **G15**：无块；列距合规。
- **G16**：无块；列距合规。
- **G17**：9.95×5.69cm；21 位号逐个核过；41 标签全离框；无斜线。
- **G18**：无块；列距合规。
- **G19**：无块；列距合规。
- **G20**：运放 U1@3.5；C2 放 @-1.0（C3 修正后绕过 R2@1.0）；R1/RL@1.0。
- **G21**：无块；列距合规。
- **G22**：9.00×5.10cm；7805 矩形块@右；IN/OUT/GND 脚名沿边；C1/C2 列距合规；
  RL 竖直；无斜线穿体。
- **G23**：无块；列距合规。
- **G24**：无块；列距合规。
- **G25**：9.00×8.19cm；555 矩形块@4.0；8 脚名沿四边；R1@4.5（横）、C1@2.0、
  C2@6.0、RL@8.0 列距 2.0；无斜线。
- **G26**：无块；列距合规。
- **L1**：块图；矩形块列距 2.0；无斜线。
- **L2**：9.00×8.20cm；G1/G2 两个 TRI 拉高到 7 行；D0/D1/D2/D3 端口外推 1 格；
  无零长连接。
- **L3**：块图；矩形块列距 2.0；无斜线。
- **L4**：块图；矩形块列距 2.0；无斜线。
- **L5**：5.94×9.00cm；MUX 8 脚多脚块维持原高；d0–d3/c0/c1/out/en 脚名沿边。
- **F1**：9.00×6.18cm；A/H/S1 三个块拉高到 7 行；in/out/ref 端口外推；无斜线。
- **F2**：块图；矩形块列距 2.0；无斜线。
- **F3**：块图；反馈回线走 BFS 走廊不重叠；无斜线穿体。

## 5. 回归测试

| 门 | 结果 | 原始日志 |
|---|---|---|
| tikz_cases | 9/9 PASS | test/out/b21/tikz_cases7.out |
| tikz_geom_cases（34 张） | 26 OK + 8 N/A | test/out/b21/geom_scan2.out |
| tikz_geom_cases --mutations | MUT-GEOM-a/b 双红 | test/out/b21/mut.out |
| tikz_symbol_cases | 54/54 | test/out/b21/sym.out |
| schematic_cases | 24/24 | test/out/b21/sch.out |
| tikz_oracle_mutation_cases（门 A） | MUT-W21-a/b 双红 | test/out/b21/mutA.out |
| backend_parity_cases（门 B） | 5/5 绿 + MUT-V5 红 | test/out/b21/parity.out |
| golden_check | 545 条 0 diff | test/out/b21/golden.out |
| figure_cases | 48/48 | test/out/b21/figure.out |

## 6. G22/G25 PNG

- G22（7805 稳压器）：`test/out/schematic-tikz/G22/G22.png`
- G25（555 定时器）：`test/out/schematic-tikz/G25/G25.png`

## 7. 变更清单

```
 M scripts/schematic_grid.py   (C3 列距 _vertical_column_ok + 列候选扩 ±1..±4 +
                                少脚块拉高 7 行 + IC 维持原高)
 M scripts/schematic_labels.py (GAP 0.15→0.28, _FS_CM 0.35→0.42)
 M test/cases/tikz_cases.py    (CASES 扩 9 张 + bridge_style 仅 G12 + block_types)
 M test/cases/tikz_symbol_cases.py (G22/G25 IC 断言)
 M test/out/schematic-tikz/G1/G1.tex
 M test/out/schematic-tikz/G17/G17.tex
 M tools/tikz_emit.py          (IC 自绘矩形 + 闭包变量改名 rx0/ry0)
?? test/cases/tikz_geom_cases.py (新几何扫描器)
```
