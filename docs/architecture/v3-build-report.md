# Schematic Compiler v3 — Build Report

> 分支：`feat/v3-schc`（worktree `<you>/v3-schc`），基线 `feat/v117@eaa7060`。
> 状态：**v3 终态门全绿；`engine="schc"` 已是 native 编译器，`engine="schc-compat"` 仅作 v1 回退。**

## 1. 终态实现

### 1.1 canonical 符号（200 类）

- `symbols/`：**200 类** `SymbolSpec` JSON（旧 104 类 + 96 新增）；`generate --check` 可复现。
- Q/M/J/U 的 pins 使用 `scripts/symbols_anchors.json` 实测锚点（npn B=-0.60、C/E=±0.55；nmos G=-0.70、D/S=±0.55；op amp in1/in2=(-0.85,±0.35)/out=(0.85,0)）。
- 门类（AND/NAND/OR/NOR/XOR/XNOR/NOT/BUFFER/TRI/SCHMITT）带 ANSI 默认 + IEC 完整 `variants`。
- `IC/Block/HEADER/R_array/MIXER_RING` 支持 `dynamic_pins`；frontend/place/label/route/verify 全链路展开。
- `tools/schc_anchor_gate.py`：200/200，0 problems；TikZ/SVG bbox parity worst ≤0.0001。

### 1.2 PageIR / 多页 / 层次

- `scripts/schc/pages.py`：PageIR、PagePort（external/interpage/inter-sheet/rail，peers）、自动分页、pages_from_placement、marker/port 索引、PageIR 校验。
- `frontend` 保留 `Rail/TP/Probe/NC` marker；`Sheet.markers`、`Sheet.page`、`Design.pages`。
- `label.solve` 对 `routed["pages"] > 1` 逐页求解，标签带 `page` id；G17 两页 33+6 标签、page gate 0 error。
- 30 链 5 页、48 件 2 页、多 sheet 端口 peers 互指；所有页坐标独立。

### 1.3 布局 / 布线 / 标注

- `place`：约束 schema（align/symmetry/keepout/proximity/page）硬约束、确定性退火+局部搜索、`edge_clearance=0.2`、严格分页（F3 10.3cm 问题消除，G17 cell 0.693→0.966）；纯门级多门页按 rank 列布局（全加器 X1/A1 → X2/A2 → O1）。
- `route`：页感知、方向 A* + Steiner + 完整 rip-up/多起点、真差分对平行/等长、总线 trunk、失败引脚 stitch、`wire_clearance=0.12`。
- `label`：真实 TikZ `fontprobe` 度量缓存、每页全局求解、leader line、designator 必保、net/value 不可放时降级而不是 solver=none。

### 1.4 渲染 / 风格

- `render.tikz` 与 `render.svg` 从同一 `render.scene` 生成；TikZ 失败直接抛错，不再静默降级。
- `StyleSpec`：exam/textbook/datasheet；页框、标题栏、页眉/页脚带、端口箭头、页码。
- Sidecar 升级 `schc.sidecar.v3`，每页一条；TikZ/SVG/sidecar 同页 `scene_hash` 一致。

### 1.5 验证

- `scripts/schc/verify/`：ERC、DRC（page-aware）、readability、exam_gate（D1–D9）、golden、visual（SSIM）、determinism、perf、random1000、native_golden。
- `native_golden`：49 账目 = **42 黄金语料（34 电气 native + 8 模板 v1 路径）+ 7 合成图**；native 门 **41/41 pass（34 电气 + 7 合成）**，8 模板显式 skip，**0 allowlist 双断言**（口径见 §4）。

## 2. 终态证据

| 门 | 结果 |
|---|---|
| `tools/schc_gate.py`（18 stages） | **PASS** |
| canonical anchor gate | **PASS**（200 类） |
| symbols gate | **PASS**（17 checks，TikZ/SVG parity） |
| place probe | **PASS**（34/34 黄金图、约束 8/8、多页） |
| route probe | **PASS**（8/8，含差分/总线/多页） |
| render probe | **PASS**（3/3 scenes + 8/8 v3 checks） |
| page gate | **PASS 41/41，0 error** |
| native golden | **PASS 41/41（34 电气 + 7 合成），+8 template skip，0 hard，0 allowlist** |
| visual regression | **PASS 41/41，SSIM 1.0000** |
| determinism | **PASS 41/41**（TikZ/SVG/sidecar 字节一致） |
| perf | **PASS**：50 元件 geometry 0.18s / 全链 2.8s；41 图 41.4s（<60s） |
| random1000 | **PASS** 1000/1000 legal/frontend/ERC + 25/25 native sample |
| verify mutation | **PASS** fixtures 8/8 + mutation 19/19 killed |
| golden report | **0 diff**（49 entries = 42 金样 + 7 合成） |

## 3. 产品接入

- `scripts/schematic.py` 的 `engine` 路由：
  - `engine="schc"`：v3 native（默认 v3 路径，模电/数电所有网表类型均直通；不再对多门数字页强制回退）。
  - `engine="schc-native"` / `"v2-native"`：native 别名。
  - `engine="schc-compat"` / `"schc-v1"`：v1 TikZ 兼容后端（仅显式回退）。
- `viz_schematic` 的 spec 直接透传 `engine`、`render_backend`、`open_ports`、`port_names`；`engine="schc"` + `render_backend="svg"` 走无 TeX 的 SVG→PNG 栅格化链路（PyMuPDF，输出 300dpi PNG + SVG，并回传 ERC/DRC/可读性报告）。

## 4. 账目与边界（Accounting boundaries）

### 4.1 黄金语料 / native 质量门 / 视觉基线

| 账目 | 数量 | 组成与口径 |
|---|---|---|
| 黄金语料（golden corpus） | **42** | **34 电气**（有 netlist，native 编译）+ **8 模板**（`C1`、`C2`、`C3`、`L6`、`S1`、`S2`、`S3`、`S4`；无 netlist，仍由 v1 专用渲染器绘制） |
| native 质量门（34 张电气 golden） | **34 pass / 0 fail / 8 skip** | 只判 34 张有 netlist 的电气图；8 张模板在门内显式记为 template skip，**不计入 native 34，也不计入视觉 41** |
| native golden gate（42+7） | **41/41 pass（+8 template skip）** | 34 张电气 + 7 张合成 `SYN01`–`SYN07`；8 张模板单列 skip |
| native 视觉基线 | **41** | 34 张黄金电气图 + 7 张合成图 `SYN01`–`SYN07`；8 张模板不在其中 |

- 三套账互不混用：`42` 是黄金语料总量（34 电气 + 8 模板），`41` 是 native 图/视觉基线（34 电气 + 7 合成 `SYN01`–`SYN07`），`34` 是质量门实际判定的电气 golden 子集。`native_golden` 的 `49 entries` = 41 native + 8 模板 skip（= 42 金样 + 7 合成），与此口径一致。

### 4.2 兼容层边界（刻意保留，非回归）

- `backend="mpl"`：仍是 v1 兼容层；v3 **不维护 mpl 画笔**。这是刻意边界（intentional boundary），不是回归（regression）。
- `engine="schc-compat"`：依赖 v1 `schematic_tikz`，**仅作显式 fallback**，不属于 native 质量门；native 主路径不依赖它。
- 密集多门数字页（≥4 门）：v3.6 起全部走 native 数字列布局与自动布线（76 例 bughunt 数字用例 0 DRC / 0 exam 硬伤 / 0 leader）；不再由 `scripts/schematic.py` 强制转投 v1 兼容后端。

### 4.3 版本与发布状态

- 插件包版本已 bump 至 **3.0.0**（`package.json`），`CHANGELOG.md` 已新增
  `## [3.0.0] - 2026-12-04` 发布说明（Schematic Compiler v3 里程碑）。
- **marketplace 发布暂缓**，待用户明确确认后执行。
- 发布口径：以 `3.0.0` + `[3.0.0]` CHANGELOG entry 为准；native 41/41、
  visual 41/41、page 41/41、`run_all` 83/83。

### 4.4 native 轨道符号与端口版面（new）

- 电源网（`VCC`/`VDD`/`VEE`/`VSS`/…）画 **supply bar**；地网（`0`/`GND`/`AGND`/`DGND`/…）画 **ground ladder** 并统一标注 `GND`。该行为只作用于 native renderer。
- Ported sheets：页边距 **0.75 cell** + `port_labels_outside`，端口名落在页面边距内，不再压在门引脚上。

## 5. 结论

v3 已达到契约终态：**canonical 符号单源、PageIR 多页、约束布局、页感知布线、真实字体度量、TikZ/SVG 同源、page-aware 验证、native 黄金图 0 allowlist**。`engine="schc"` 已切 native，v1 只作为兼容回退。