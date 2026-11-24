# v1.14.0 电路图引擎重写 · S1（判据先行）

> 任务书：`D:\DSHwork\_archive\任务-v1.14.0-电路图引擎重写.md`
> 工作树：`D:\DSHwork\v1140-work`，分支 `feat/v1140`，起点 `e678b33`
> （tag `v1.13.0` 已打在起点，回滚点）。
> **整体状态：未完成**（S2–S7 未开始；S1 判据已落，基线红）。
> 本检查点代码提交：`1afe3a2`（报告随其后一次 docs 提交登记）。

## S1 交付

| 项 | 内容 |
|---|---|
| 判据入口 | `test/cases/ink_invariants_cases.py` |
| 唯一判据 | Lead 的 `D:\DSHwork\_archive\probe_ink.py`（子进程调用，不改判据） |
| 基线 | `--baseline`：34 张 sidecar → 33 红（见 §1） |
| 变异 | `--mutations`：8 条可机造全部真红；4 条依赖 S4/S5/G12（见 §3） |
| 注册 | **未注册**进 `run_all`（S1 基线红，按 §7「红着交付」） |

复现：

```powershell
$env:PYTHONPATH="D:\DSHwork\v1140-work\.pylibs;D:\DSHwork\v1140-work\scripts;D:\DSHwork\v1140-work\tools;D:\DSHwork\v1140-work\test\cases"
$env:TECTONIC_CACHE_DIR="D:\DSHwork\v1140-work\tools\tex-cache"
$PY="C:\Users\GGY10\.dsh\cache\dsh-vision-toolkit\python\0eaa22a0d1d0dd6d-0074ead2ac203430-py313-win32-x64\Scripts\python.exe"

& $PY tools\sch_render_golden.py --all          # render 42/42, oracle 42/42
& $PY D:\DSHwork\_archive\probe_ink.py --dir test\out\schematic\v2-progress
& $PY test\cases\ink_invariants_cases.py --baseline --mutations
```

## 1. 复现的基线（起点 e678b33，probe 退出码 1）

| 判据 | 红 | 名单 |
|---|---|---|
| I1 orth | 0 | — |
| I2 body | **19** | G1 G10 G11 G13 G15 G16 G17 G19 G2 G21 G23 G25 G26 G3 G4 G5 G6 G7 G8 |
| I3 tree | **19** | G11 G13 G14 G16 G18 G19 G2 G20 G21 G22 G23 G24 G25 G26 G4 G5 G6 G8 G9 |
| I4 complete | 3 | F3 G18 L4 |
| I5 short | **4** | G17 G19 G2 G24 |
| I5 cross>2 | 0 | — |
| I6 frame | 3 | F1 F2 L3 |
| I9 parity | 13 | F1 F2 F3 G17 G19 G2 G23 G24 L1 L2 L3 L4 L5 |
| I10 degen | 4 | F3 G14 L2 L3 |
| **合计红图** | **33 / 34** | 仅 G12 绿 |

`cell_cm` 实测：**0.412–1.534**（34 张）。

## 2. 与任务书 §11 的差异（必须先对齐，才能谈"先红后绿"）

| 项 | §11 | 本机起点 e678b33 | 差异原因（已定位） |
|---|---|---|---|
| I1 | 1（G6） | **0** | 起点含 v1.13 S1+ 的斜段修复（G6 已归零） |
| I2 | 2（G20 G25） | **19** | **`probe_ink` 的 bodies.rect 口径与 sidecar 不一致**（见 §2.1） |
| I3 | 19 | **19** | 一致（名单同） |
| I4 | 3 | **3** | 一致 |
| I5 short | 6（G2 G3 G17 G18 G20 G24） | **4（G2 G17 G19 G24）** | 起点几何不同（v1.13 端口/riser 改过引线落点） |
| I5 cross>2 | 2（G7 G17） | **0** | 同上 |
| I6 | 3 | **3** | 一致 |
| I9 | 29（0.412–2.046） | **13（0.412–1.534）** | 起点含 v1.13 定尺改动（端口/riser 改页高） |
| I10 | 4（F3 G26 L2 L3） | **4（F3 G14 L2 L3）** | 同 §2.1 的 rect 口径 |

**结论：§11 不是 `v1.13.0`（e678b33）的实测表。** 请确认 §11 对应的 commit；
在此之前，本报告以「起点 e678b33 的实测」作为 S1 基线，避免拿错靶子做"先红后绿"。

### 2.1 `probe_ink` 读 bodies.rect 的口径与仓库不一致（关键）

- sidecar（`tools/tikz_sidecar.py` 与 `scripts/schematic_v2.py`）的 `bodies[i].rect`
  是 **`[x, y, w, h]`**：实测 G1 第一条 `[2.5778, 185.7660, 14.7208, 21.6485]`
  （x,y 是左上角，后两个是宽高）；v1.13 之前的退化值 `[105.099,95.504,26.663,0.0]`
  也是宽高。
- `probe_ink.py` 的 `_rect_of()` 原样返回该数组，`_inside_span()` / I10 把它当
  **`[x0,y0,x1,y1]`** 的两角点用（`probe_ink.py:87-109/121-127/153-159`）。
- 后果：I2「穿体」与 I10「退化」量的是 `sorted(x, w) × sorted(y, h)` 这个
  **不存在的矩形**。I2=19 与 §11 的 2 主要是这个口径差，不是产品回归。

两种修法（需要 Lead 定，二选一，不能双方各改各的）：

1. **改探针**：`_rect_of` 把 `[x,y,w,h]` 归一成 `[x,y,x+w,y+h]`（一行；不影响
   wire_polys/pins 口径）。这与 §9.2「probe_geo 必须修掉 h>1px 过滤」同类。
2. **改 sidecar 契约**：`bodies.rect` 改发角点 `[x0,y0,x1,y1]`。但这会波及
   `schematic_oracle` 与既有 mpl 消费方，属跨模块契约变更，不建议在 S1 做。

在 Lead 确认前，本 S1 不擅自改 sidecar 的 `bodies` 格式（§8.6 禁止同一量两套单位）。

## 3. S1 门与变异

`ink_invariants_cases.py --mutations`（对 G1 sidecar 副本注入，probe 必须红在对应 I）：

```
PASS I1   加一条斜段                    rc=1 点名
PASS I2   导线穿非退化本体               rc=1 点名
PASS I3   给某网加回边成环               rc=1 点名
PASS I4   删净某网导线                  rc=1 点名
PASS I5   异网端点落进另一网导线段内部       rc=1 点名
PASS I6   三边折线围住整图（并集口径）        rc=1 点名
PASS I9   cell_cm 改 1.4              rc=1 点名
PASS I10  造零厚本体                   rc=1 点名
SKIP G7/G8  sidecar 无 labels（S5 标签后补）
SKIP G11    probe_ink 无 I11（S4 端口后补）
SKIP G12    锚点门在 tikz_anchor_cases.py（已绿）
```

## 4. 未完成（S2–S7）

S2 行带放置、S3 干道布线、S4 端口/网标（含 I12 早退分支）、S5 标签、S6 定尺+几何真源、
S7 全量收口：均未开始。S1 的 §11 基线对齐与 rect 口径二选一，需要 Lead 先定。

## 5. 边界

- 起点 tag `v1.13.0`（e678b33）；本提交只加 S1 判据与报告，未动产品代码。
- 8 个专用渲染器（C1–C3/L6/S1–S4）未触碰。
- 临时副本写系统 temp，不在 worktree 留探针/中间物（§8.11）。
