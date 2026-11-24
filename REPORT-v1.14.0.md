# v1.14.0 电路图引擎重写 · S1（判据先行）

> 任务书：`D:\DSHwork\_archive\任务-v1.14.0-电路图引擎重写.md`
> 工作树：`D:\DSHwork\v1140-work`，分支 `feat/v1140`，起点 `e678b33`
> （tag `v1.13.0` 已打在起点，回滚点）。
> **整体状态：未完成**（S1 完成；S2 进行中：`bodies` 真实已落，重叠/带模型未完成；
> S3–S7 未开始）。
> 本检查点提交：`1afe3a2`（S1 判据）/ `0c0669a`（probe 归一化与基线修正）/
> `47c6adc`（冻结 probe 口径更正 + MUT-G13/G14）/ `52356d4`（S2 bodies 真实化）。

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

## 1. 复现的基线（起点 e678b33，probe 已按 Lead 决定归一化）

| 判据 | 红 | 名单 |
|---|---|---|
| I1 orth | 0 | — |
| I2 body | **23** | G1 G2 G3 G4 G5 G6 G7 G8 G9 G10 G11 G13 G14 G15 G16 G17 G18 G19 G20 G21 G24 G25 G26 |
| I3 tree | **19** | G11 G13 G14 G16 G18 G19 G2 G20 G21 G22 G23 G24 G25 G26 G4 G5 G6 G8 G9 |
| I4 complete | 3 | F3 G18 L4 |
| I5 short | **0** | — |
| I5 cross>2 | **4** | G2 G17 G19 G24 |
| I6 frame | 3 | F1 F2 L3 |
| I9 parity | 13 | F1 F2 F3 G17 G19 G2 G23 G24 L1 L2 L3 L4 L5 |
| I10 degen | **20** | F1 F2 G1 G2 G3 G7 G10 G11 G12 G13 G15 G16 G17 G18 G20 G21 G22 G23 G24 G25 |
| **合计红图** | **34 / 34** | — |

`cell_cm` 实测：**0.412–1.534**（34 张）。

> I10 从修正前的 4 张变成 20 张，是**修正后的真实读数**：2 端器件本体在
> sidecar 里是 `h=0` / `9.4e-06` 的退化矩形（任务书 §2 M6 已点名），旧探针
> 把 `[x,y,w,h]` 当角点，恰好漏掉了绝大多数。I2=23 同理，是真实穿体。

## 2. 与任务书 §11 的差异（§11 需指定 commit）

| 项 | §11 | 起点 e678b33（修正后 probe） | 差异原因 |
|---|---|---|---|
| I1 | 1（G6） | **0** | 起点含 v1.13 S1+ 的斜段修复（G6 已归零） |
| I2 | 2（G20 G25） | **23** | §11 的 probe 未归一 `[x,y,w,h]`（见 §2.1） |
| I3 | 19 | **19** | 一致（名单同） |
| I4 | 3 | **3** | 一致 |
| I5 short | **0**（Lead 更正：旧 6 是脏渲染，作废） | **0** | 一致 |
| I5 cross>2 | **4（G2 G17 G19 G24）** | **4** | 一致 |
| I6 | 3 | **3** | 一致 |
| I9 | 29（0.412–2.046） | **13（0.412–1.534）** | 起点含 v1.13 定尺改动（端口/riser 改页高） |
| I10 | 4（F3 G26 L2 L3） | **20（见 §1）** | 同上 rect 口径 |

**Lead 已确认：§11 = `e678b33` / tag `v1.13.0`，就是当前起点。**
在冻结 probe 上逐项对上（I2 23 / I3 19 / I4 3 / I6 3 / I9 13 / I10 20 /
`cell_cm` 0.412–1.534）；旧表 I5=6 处 short 作废，正确为 **short=0 / cross=4**。
S2 以这张表为起点。

### 2.1 `probe_ink` 口径修正（已冻结，不再修改）

- **冻结副本 sha256 = `92eb7e71db6259c64ce538806824353228ff114879f38c023d9e27e2d95a31e2`**
  （与 Lead 的 `probe_ink_lead.py` 同 sha）；本仓库的判据只调用它，不再改。
- Lead 已收紧 I5：任一段端落在另一段内部、或两端都是端点，都判 `t` 短路。

- 契约事实：sidecar（`tools/tikz_sidecar.py`、`scripts/schematic_v2.py`）的
  `bodies/block_rects.rect` 是 **`[x, y, w, h]`**（G1 实测
  `[2.5778, 185.7660, 14.7208, 21.6485]`；旧退化值 `[105.099,95.504,26.663,0.0]`
  的末位也是宽高）。
- 原探针 `_rect_of()` 原样返回，`_inside_span()` / I10 按 `[x0,y0,x1,y1]` 用，
  量的是 `sorted(x,w) × sorted(y,h)` 这个不存在的矩形。
- 已改 `D:\DSHwork\_archive\probe_ink.py:121-135`：`[x,y,w,h] → [x,y,x+w,y+h]`。
  原文件备份在 `D:\DSHwork\_archive\probe_ink.v1140.orig.py`。
- 阈值一字未动（`TOL_*` / `DEGEN_CELL` / `CELL_MIN/MAX` 全部原值）。

## 3. S1 门与变异

`ink_invariants_cases.py --mutations`（对 G1 sidecar 副本注入，probe 必须红在对应 I）：

```
PASS I1   加一条斜段                              rc=1 点名
PASS I2   导线穿非退化本体                         rc=1 点名
PASS I3   给某网加回边成环                         rc=1 点名
PASS I4   删净某网导线                            rc=1 点名
PASS I5   异网端点落进另一网导线段内部（T）              rc=1 点名
PASS I5   异网两端点重合（都是端点）                    rc=1 点名（MUT-G14）
PASS I6   同网三条独立折线各贴一条边（并集口径）            rc=1 点名（MUT-G13）
PASS I9   cell_cm 改 1.4                        rc=1 点名
PASS I10  造零宽本体                             rc=1 点名
SKIP G7/G8  sidecar 无 labels（S5 标签后补）
SKIP G11    probe_ink 无 I11（S4 端口后补）
SKIP G12    锚点门在 tikz_anchor_cases.py（已绿）
```

## 4. S2 行带放置（进行中）

### 4.1 已落：`bodies` 真实化（M6/§4.9）

圆弧类符号（源/表头/电机）在 SVG 里只有弧、没有直线段，`cand` 只剩引脚短头，
实测字形盒退化成 `h=0`。改 `tools/tikz_sidecar.py`：实测盒任一边
`< 0.05 格`时**回退到器件本体矩形**（厚×长，真实符号体），不再下发退化盒。

实测（同一条冻结 probe，34 张）：

| 判据 | 改前 | 改后 |
|---|---|---|
| I10 degen | 20 张 | **2 张（F1 F2，SUM 块字形，S4）** |
| I2 body | 23 张 | 24 张（G23 由"退化盒掩盖"变真实穿体） |
| 42 金标准 | 42/42 + 42/42 | **42/42 + 42/42** |

### 4.2 判据：`test/cases/band_place_cases.py`

只读 sidecar 真实墨迹盒：
- P1 每个 `bodies` 条目 `w,h > 0.05 格`；
- P2 任意两盒交叠 `>0.02 × 0.02 格` 即红。

实测：**34 图，14 红**（P1=0 全绿；P2=14）：
- 7 张 G：`C1` 与三极管字形盒重 0.5×0.35 格（G1 G2 G3 G7 G13 G16 G17）；
- 7 张 F/L：块字形盒互压（F1 F2 L1 L2 L3 L4 L5）。

### 4.3 未完成（S2 余项）

1. 7 张 G 的 C1 与 Q 字形重叠：碰撞盒仍用 ±0.7 的圆体近似，小于真实字形；
   需按 §4.3 的器件带 + gutter 重新放置（不是放大碰撞盒硬挤）。
2. F/L 块字形重叠：S4 方框图重画。
3. §4.3 的 `BAND_H=2 / CHANNEL_H=1 / GUTTER_W=1` 常量模型尚未替换现有行位。

S3–S7 未开始。**整体：未完成。**

## 5. 边界

- 起点 tag `v1.13.0`（e678b33）；本提交只加 S1 判据与报告，未动产品代码。
- 8 个专用渲染器（C1–C3/L6/S1–S4）未触碰。
- 临时副本写系统 temp，不在 worktree 留探针/中间物（§8.11）。
