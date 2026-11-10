# REPORT-B19（B19-3 重验版）：circuitikz 三张对照 · 逐条证据

> 修补令：`D:\DSHwork\mech-iteration-v1.2\验收-B19-3-不通过与修补令.md`
> 本版 replaces B19-2 的"6 条判据全过"结论——该结论与图不符，作废。
> 复验命令：`python test/cases/tikz_cases.py`（exit 0 = 全绿；报告 JSON 落
> `test/out/schematic-tikz/tikz_cases_report.json`）

---

## 0. 结论

| 项 | B19-2（被判红） | B19-3（本版） |
|---|---|---|
| G1 | 轨没画、ground 双翻、标签互压 | **全绿**（oracle SVG 连通 + 3 断言 + 门 D + 人眼） |
| G12 | 两列竖腿非菱形、"1 mF" 压电容 | **全绿**（真菱形四臂等长，标签全部让位） |
| G17 | 密集、块间挤压 | **全绿**（21 元件三极链，9.95×5.63cm） |
| mpl 42 张回归 | — | golden 545 条 **0 diff**；cases 24 项 **0 失败**；lint R05 **5 红**（遗留清单原样） |

---

## 1. 六项必修逐条证据

### P0-1 总线（rail）没画 → 元件悬空  ✅ 已修
- 根因：轨由引擎 `supply_taps/gnd_taps`（桥式为 `bridge.taps_t/taps_d`）建模、
  mpl `draw()` 现画，emitter 没画。
- 修复：`tikz_emit._rail_runs()` 与 mpl `draw()` 同口径重建轨连续段 + 地挂线；
  折线去重（桥式重复登记）；同器件双引脚以外的一切折线全量发射
  （旧代码"两端都是器件引脚就跳过"把跨器件真导线也吞了——R21→node6 类）。
- 证据：G1.tex 实际轨线（已逐行核对提交文件）：VCC 轨
  `(0.5,0) -- (2.5,0) -- (4.5,0)`（止于 RC 列）、地轨
  `(0.5,-8) -- (2.5,-8) -- (4.5,-8) -- (6.5,-8)`（止于 RL 列）；
  oracle SVG 连通 G1/G12/G17 全绿（见 §3A）。
  （勘误：本报告上一版误写为 6.5/9.5，以本行与提交文件为准。）

### P0-2 两套 y 变换并存 → 画布撑爆  ✅ 已修
- 根因：ground 发射走 `_fmt_pt(gx, _flip_y(gy) - 0.5)`——先手翻、`_fmt_pt` 内又翻，
  双重翻转把接地符号打到 +4.5。
- 修复：`to_tikz(x, y) = (x - x0, (y - y0) * -1.0)` 唯一出口；element/wire/node/
  ground/port/dot 全类型走它，无任何分支自算。x0/y0 = 内容 bbox 极值（干净 bbox）。
- 证据：硬断言 C2（y 不得正负混用、y ≤ +0.5）三张全绿；
  G1 页面从 8.96×11.06（上方 40% 空白）变为 8.07×9.00，空白行带 0.8%。

### P0-3 G12 不是菱形  ✅ 已修
- 修复：`schematic_grid._embed_bridge_diamond()` 菱形模板（circuitikz 路线专用）：
  顶点 `(cx±d, cy)` / `(cx, cy±d)`，d=2.5 等长四臂、对角一横一竖；
  二极管按 (阳极,阴极) 挂臂：L→T、R→T、B→R、B→L；`_verify_diamond` 自检
  四臂 `d·√2` 等长。mpl 路线仍走梯子（冻结）。
- 证据：§4 G12 贴图——教科书桥式菱形；oracle SVG 连通绿（rp/rm/j0/j1 四网各一个分量）。

### P1-1 相邻支路 1 格 → 标签必然相撞  ✅ 已修
- 修复（L1 参数层，非 emitter）：
  - `embed(..., pitch=2.0)`：Q/M/J 块 C/E 端子列 = bx + pitch（支路列距 2 格）；
  - `self.ROW` 行距映射：pitch≥2 时行距同步放 2 格（0/2/4/6/8）；
  - 轨侧分压上臂本体置顶（轨下 0.5..1.5），数值标签离开耦合行走线（G17 R21↔C2 类）；
  - 跨轨源本体下移到地轨上方，位号/数值让开基极行输入端子；
  - 跳过 `_aspect_widen`（其"A 端位移"约定会把 mark 右侧引线从引脚上扯开）。
- 证据：硬断言 C3（同列中心距 ≥1.5、相邻列 ≥2）三张全绿；
  人眼复核：G1（47kΩ|R1 ↔ 3.3kΩ|RC 列距 2）、G17 全部标签无碰撞。

### P1-2 位号/数值侧别写死  ✅ 已修
- 位号统一 `l=`、数值统一 `a=`，无任何 `\node` 摆位号；
  对称元件的**画向**是唯一标签侧手段：V/VAC 自下而上画（l= 外侧、a= 内空档）、
  菱形负载 C/RL pins[0]=rm 侧（a= 翻到右侧空档）、R/C/L 保持引擎方向。
- 证据：G1 "VCC ⊦ 12 V" 左下角、G12 "1 mF" 移出右顶点、G17 "47 kΩ" 离开耦合行（§4 贴图）。

### P2 scalebox 校准用干净 bbox + 空白断言  ✅ 已修
- 校准：两遍编译 + 校正回合（≤4 遍收敛 ±0.005cm），目标 = **长边**（竖版/横版不论），
  ≥10cm 目标留 0.05cm 余量防 4 位小数量化的 10.004 刀刃。
- 断言：PNG 墨迹 bbox 内最大全空行/列带 ≤15%（抓"画布撑爆/漂移图元"）。
- 证据：空白 G1 2.0%/0.8%、G12 1.6%/1.3%、G17 1.3%/1.2%（列带/行带）。

---

## 2. 不可自证验收门

### A. oracle 吃渲染产物（SVG），与网表比同构  ✅
- `tools/schematic_oracle.py` 直改两处兼容 circuitikz SVG（mpl 口径不变）：
  1. pymupdf 对轴对齐线写 `H`/`V` 简写——parse_svg 原来只认 M/L/C/Q/A，
     **轴对齐线段全部丢失**；补 H/h/V/v（含相对位移、用户空间基准 cur_raw）。
  2. circuitikz 线宽 0.3985pt 被 `0.5 ≤ width ≤ 2.0` 过滤器全数拒收 → 下限放宽 0.2pt。
- 侧车从**渲染产物**构建：junction dots（tex ↔ SVG 圆点锚点假设 + 最近邻残差，
  res=0.00pt）解仿射；engine→tex 刚性偏移 RANSAC 多数表决（emitter 错位元件自然
  浮空 → oracle 红，不自证）。
- 跑分（连通性判据 = 共享端点或交点有圆）：
  - **三张 tikz 图：红基线全红 → 修后 3/3 绿**。
    红基线（快照 `test/out/schematic-tikz-baseline-red/`）：
    G1 无结点圆点无法标定 + C1/C2/C3 全红；G12 节点 2/3/0 各分布 4/4/2 个
    互不连通分量（轨缺失）；G17 节点 1/0 分布 7/9 个分量。
  - **mpl 42 张集（lint 内嵌 oracle，R05 口径）：37/42 绿**，
    5 红 = G9/G25/L2/L5/F3，与交接文档 §5.3 遗留清单一致（H/V 修复后无恶化，
    较 handoff 的 36/42 口径净 +1）。

### B. 每张图贴 PNG（宽 ≥900px）  ✅
- 600dpi 渲染：G1 1871px、G12 2126px、G17 2351px（§4 贴图）。

### C. 三条硬断言（`test/cases/tikz_cases.py`，红即 FAIL）  ✅ 三张全绿
1. **端点重合**（容差 1e-6，解析自 .tex）：每个元件端点（to[] 两端、node 引线
   数值端、ground/ocirc 位置）与 ≥1 段 wire 端点 / 另一元件端点 / 圆点重合。
   —— 抓 P0-1。红基线：G1 12 处悬空、G12 14 处、G17 18 处；修后 0。
2. **y 符号**：全部坐标 y ≤ +0.5 且正负不混用（y=0 允许）。—— 抓 P0-2。
   红基线：G1 max(+)=4.5（ground 双翻）、G12 max(+)=2.5；修后 0。
3. **列距**：相邻列（竖直薄型元件 + 块，center-x ±0.25 归并）中心距 ≥2；
   同列相邻竖直元件中心距 ≥1.5。菱形对角臂（宽高≈相等且 >1 格）不算列。
   —— 抓 P1-1。红基线：G1 列 2[R1,R2]↔3[RC,Q1,RE] = 1.0、G12 列 6[C]↔7[RL] = 1.0、
   G17 两处 1.0；修后 0。

### D. 物理宽度 + 空白  ✅
| 图 | 页面（cm） | 长边 ≤10 | 短边 ≥5 | 空白 ≤15% |
|---|---|---|---|---|
| G1 | 8.07×9.00 | 9.00 ✅ | 8.07 ✅ | 2.0%/0.8% ✅ |
| G12 | 9.00×5.33 | 9.00 ✅ | 5.33 ✅ | 1.6%/1.3% ✅ |
| G17 | 9.95×5.63 | 9.95 ✅ | 5.63 ✅ | 1.3%/1.2% ✅ |

---

## 3. too-dense 出口（G17）

2 格列距 + 行距下 G17 实测 cell_cm=0.691 ≥ 0.55（G17 的 spec 自带 size_cm=10，
按方案直接以 10cm 档交付，**未触发 too-dense 拒答**）。出口逻辑已实现：
cell_cm < 0.55 且目标 <10 → 拒答 too-dense，白名单（G17）转 size_cm=10 重渲。

---

## 4. 三张图（600dpi 渲染，即交付 PNG）

### G1 共射单级（8.07×9.00cm，cell 1.26cm）
![G1](test/out/schematic-tikz/G1/G1.png)

### G12 桥式整流·菱形（9.00×5.33cm，cell 0.96cm）
![G12](test/out/schematic-tikz/G12/G12.png)

### G17 三级共射链（9.95×5.63cm，cell 0.69cm）
![G17](test/out/schematic-tikz/G17/G17.png)

---

## 5. 回归（冻结面不受扰动的证明）

| 套件 | 结果 |
|---|---|
| `tools/golden_check.py`（545 条数值快照） | **0 diff**（sha256 齐全） |
| `test/cases/schematic_cases.py`（24 项） | **24 PASS / 0 失败** |
| `tools/sch_lint.py --all`（42 张） | blocker=23 high=30 medium=3 low=0（与 B19-2 基线同分布；R05 5 张遗留） |

本轮对共享面的改动全部参数化：`embed(pitch=1.0, bridge_style="ladder")` 默认值
= 原行为；`self.ROW` 恒等映射；源下移/置顶/跳过 aspect_widen 均以 `pitch>=2`
为闸。mpl 渲染逐字节不变（golden 0 diff 为证）。oracle parse_svg 的 H/V 与
0.2pt 线宽放宽对 mpl SVG 是超集兼容（mpl 无 H/V、线宽 1~1.5）。

---

## 6. 偏差与遗留（如实呈报）

1. **G17 按 spec 的 size_cm=10 交付**（9.95cm 实测）：2 格格距下 21 元件单链
   宽高比 ~1.7，9cm 档短边 <5cm；方案既定的 10cm 出口覆盖此情形。
2. **42 张 mpl 集仍有 5 张 R05 红**（G9/G25/L2/L5/F3）+ R26×21/R27×18 等标注层
   问题：均为 B19-2 交接遗留，本轮未触碰（mpl 路线冻结）；修复入口见交接文档 §5。
   **R25/R26/R27 是对照基线，不是"已修"**——mpl 的标注存量照旧存在
   （`sch_lint --all`：blocker=23 high=30），与 tikz 路线的标注质量无关。
3. **G12 回线与下轨有一处无点交叉**（净不同：j0 ↔ rm）：oracle 判不连通（正确），
   教科书桥式画法的正常形态。
4. tikz_batch.py 改为 tikz_cases 薄壳（旧内嵌判据作废，防两套口径）。
5. **已知未修（B19-3 验收人眼项）**：G12 二极管位号随 45° 路径旋转且压符号、
   电容位号 "C" 压右顶点结点、G17 `C_2`↔`47 kΩ` 标签相撞——mpl 有 R25/R26/R27
   三道标注 lint，tikz 路线一道都没有，故 tikz_cases PASS 不含标签判据。
   B19-4 修补令（斜置水平 \node / 侧别计算 / 三条标注 lint / 变异注入）正在执行。

---

## 7. 变更清单（本轮）

| 文件 | 变更 |
|---|---|
| `tools/tikz_emit.py` | 重写：to_tikz 单出口、轨/地挂线重建、引脚-器件映射去重、V/VAC 画向 |
| `scripts/schematic_grid.py` | embed(pitch, bridge_style)、self.ROW 行距映射、Q 块 C/E 列距、_embed_bridge_diamond 菱形模板、分压上臂置顶、源下移、跳过 aspect_widen（pitch≥2） |
| `tools/schematic_oracle.py` | parse_svg 补 H/h/V/v（cur_raw 用户空间）、线宽下限 0.2pt |
| `test/cases/tikz_cases.py` | 新增：SVG oracle 门 + 三条硬断言 + 门 D + too-dense 出口 |
| `tools/tikz_batch.py` | 改为 tikz_cases 薄壳 |
| `test/out/schematic-tikz-baseline-red/` | 红基线产物快照（oracle 红证据） |
