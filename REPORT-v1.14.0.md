# v1.14.0 电路图引擎重写 · S1 完成 / S2 校正 / S3 未开始

> 任务书：`D:\DSHwork\_archive\任务-v1.14.0-电路图引擎重写.md`
> 工作树：`D:\DSHwork\v1140-work`，分支 `feat/v1140`，起点 `e678b33`（tag `v1.13.0`）。
> **整体状态：未完成**（S1 完成；S2 按 Lead 裁定校正；S3 的 I12/I2/I3 未做）。
> 冻结判据：`D:\DSHwork\_archive\probe_ink.py`
> **sha256 `9a4211f24836c86ede4aa1eb94044db171907235c30196f27dcf01b967c1265c`**
> （与 `probe_ink_lead.py` 同 sha；只调用，不再修改）。
> 本检查点提交：`2a47afa`（I13 弧墨迹归零；报告随其后一次 docs 提交登记）。

## 1. 基线（新 probe，当前 HEAD）

复现：

```powershell
$env:PYTHONPATH="D:\DSHwork\v1140-work\.pylibs;D:\DSHwork\v1140-work\scripts;D:\DSHwork\v1140-work\tools;D:\DSHwork\v1140-work\test\cases"
$env:TECTONIC_CACHE_DIR="D:\DSHwork\v1140-work\tools\tex-cache"
$PY="C:\Users\GGY10\.dsh\cache\dsh-vision-toolkit\python\0eaa22a0d1d0dd6d-0074ead2ac203430-py313-win32-x64\Scripts\python.exe"

& $PY tools\sch_render_golden.py --all --gate          # 42/42 + 42/42
& $PY test\cases\ink_invariants_cases.py --baseline
& $PY test\cases\ink_invariants_cases.py --mutations
& $PY test\cases\band_place_cases.py                   # REPORT-ONLY
```

| 判据 | 红 | 名单 |
|---|---|---|
| I2 body | 12 | G1 G12 G13 G14 G16 G17 G19 G2 G24 G25 G3 G7 |
| I3 tree | 19 | G11 G13 G14 G16 G18 G19 G2 G20 G21 G22 G23 G24 G25 G26 G4 G5 G6 G8 G9 |
| I4 complete | 3 | F3 G18 L4 |
| I5 short | **0** | — |
| I5 cross>2 | 4 | G2 G17 G19 G24 |
| I6 frame | 3 | F1 F2 L3 |
| I9 parity | 13 | F1 F2 F3 G17 G19 G2 G23 G24 L1 L2 L3 L4 L5 |
| I10 degen | 2 | F1 F2 |
| I12 buried | **5** | G1 G3 G7 G13 G17 |
| I13 arc | **0** | — |
| 全绿图 | 2 / 34 | — |

与 Lead 的 42 张独立复算逐项一致（I2 13 / I3 19 / I4 3 / I5 0+4 / I6 3 / I9 13 /
I10 2 / I12 5）。旧表（I2 23、I10 20）作废。

## 2. Lead 本轮修正（已接受，写入判据）

1. `_inside_span` 的矩形转置已由 Lead 修复（I2 23→11 的根因）。上一轮
   "I2 23 对上了"是双方共用坏尺子，作废。
2. I5 收紧：任一端点在另一段内部、或两端都是端点 → `t` 短路。实测 **0 处**；
   4 张是 >2 处无点穿越（cross），不是短路。
3. 新增 I12 buried-pin：引脚落在**别人**本体盒内。G1 点名
   `Q1.C (96.5,110.0)` 落在 `C1` 盒 `[85.7,106.2,107.4,113.8]` 内 —— 集电极列
   与 C1 轴中线重合。这是摆位根因，不是布线。

## 3. S1 变异（新 probe 下 9/9 真红）

```
PASS I1   加一条斜段
PASS I2   导线穿非退化本体
PASS I3   给某网加回边成环
PASS I4   删净某网导线
PASS I5   异网端点落进另一网导线段内部（T）
PASS I5   异网两端点重合（都是端点）              <= MUT-G14
PASS I6   同网三条独立折线各贴一条边（并集口径）        <= MUT-G13
PASS I9   cell_cm 改 1.4
PASS I10  造零宽本体
SKIP G7/G8  sidecar 无 labels（S5）
SKIP G11    probe_ink 无 I11（S4）
SKIP G12    锚点门在 tikz_anchor_cases.py（已绿）
```

## 3.1 I13（弧墨迹）已归零

Lead 判定：圆/椭圆的 arc 墨迹没进几何，`bodies` 的三端盒只有 0.84 格宽。
两处修正：

1. `tools/schematic_oracle.py:parse_svg`：近圆路径不再只认 `w<=8pt` 的
   marker，直径 ≤20pt、宽高差 ≤15% 的 C 段路径也收进 `circles`（BJT 圆
   ≈14pt）。上限 20pt 防箭头/波形被误当圆。
2. `tools/tikz_sidecar.py`：Q/M/U/OPAMP 的 `bodies` 字形盒改用
   **SymbolSpec 本体矩形**（±0.5 格），不再用"含自身引线"的实测盒
   （旧盒 Q1 高 1.63~2.86 格，会让 oracle 把引线当符号笔画剔除）。
   J（JFET）不是圆，保留实测盒——±0.5 会漏栅条，实测 G16 oracle short。

实测：**I13 10 张 → 0**；oracle 仍 **42/42**；I2 13→12（G22 的假阳性消失，
不是把盒放大掩盖；圆内穿线仍由 I2 判）。

## 4. S2（按 Lead 裁定校正）

### 4.1 通过项：`bodies` 真实化（M6）

圆弧类符号（源/表头/电机）在 SVG 里只有弧、没有直线段，实测盒退化成 `h=0`；
`tools/tikz_sidecar.py` 在实测盒任一边 `<0.05 格` 时**回退到器件本体矩形**。
冻结 probe：I10 **20→2**（只剩 F1/F2 SUM 块，S4）；42 渲染/预言机 **42/42**。

### 4.2 `band_place` 门：Lead 判"量错对象"，已改 REPORT-ONLY

- 旧版拿 `bodies`（含引线的字形盒）判重叠：Q1 盒 1.63 格高（圆本体只有 1 格），
  "本体紧贴本符号引线顶端"是正常摆法，7 张 G 全是假阳性。
- 已新增 sidecar 字段 **`body_ink`**（与 `bodies` 逐项对齐、去引脚引线）：
  2 端器件取本体矩形；3 端/运放取"字形中心 ±0.5 格"窗口内的墨迹包围盒。
- `test/cases/band_place_cases.py` 改为**只打印清单、退出码恒 0**，不再驱动重放置。
  当前清单（去重后）：G12 6 处 body_ink 重叠；F1/F2 各 1 个退化 SUM 块；F3 旧 sidecar。

### 4.3 已回退的尝试（记录，避免重犯）

在 `_register` 里加"I12 本体不得压他人引脚"的硬拒绝后：I12 5→0，但换轴候选把
引线拉断/短接（G16/G17 oracle short，I4 3→10，I5 short 6）。属"挪一点试试"，
**已回退**；`_register` 只留注释。I12 必须由 §4 带+gutter 摆位从构造上保证。

## 5. S3（I13 已完成；I12/I2/I3 未做）

- **I13 = 0**：已完成（§3.1）。
- **I12 = 0**：引脚不得落在别人本体盒内（现 5 张：G1 G3 G7 G13 G17）。
- **I2 = 0**：导线不得进入器件盒（除自己引脚 0.35 格内；现 12 张）。
- **I3 = 0**：每网是树、环数 0（现 19 张带环）。

按 §4 通道行 + 干道 + gutter 模型重做放置/布线，不用放大碰撞盒。S4–S7 未开始。

## 6. 边界

- 只动原理图/方框图/门级图三族；8 个专用渲染器未触碰。
- `tex-cache/**/*.lock` 已停止跟踪（`.gitignore` 第 44 行覆盖），不再脏树。
- 中间产物在系统 temp / `D:\DSHwork\_archive\`，worktree 不留探针。
