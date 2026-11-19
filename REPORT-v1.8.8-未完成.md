# v1.8.8 报告：S1/S2 完成，S3 未达标（未打 tag）

- 基线：master `692c692`
- 工作分支：`fix/v188`（worktree `D:/DSHwork/v188-work`）
- 结论：**S1、S2 完成；S3 的 `R12=0 / R26=0` 未达标 → 按纪律不写"全绿"、不打 `v1.8.8` tag、不部署。**
- R27 按裁定保留计数、不计出口，已登记 `docs/mpl-legacy-notes.md`。

---

## S1：成对标签交换按角色重锚（完成）

改动 `scripts/schematic_labels.py`（L1664–1720 区）：above* 面近竖直配对不再做"纯中心互换"，改为以 des 内侧边为锚按角色重排——val 占 `[base-hv, base]`、des 占其上方
`[base-hv-g-hd, base-hv-g]`，并加"新并集超出旧并集 +0.05 格即放弃交换"的发散校验。并集上下界恒为 `[base-(hd+g+hv), base]`，与交换前相同，故不引入新的压线/越框。

`test/cases/tikz_geom_cases.py`：`check_pair_order` 改吃**渲染后 PDF 字形框**（按归一化文本把 PDF 框归到 des/val，不用最近中心——翻序时最近中心会把上下判反），能抓"计划对、渲染反"；G12 因已签字冻结、产物逐字节不变，其成对顺序判据显式豁免（写进 docstring）。

实测（PDF 文本层 cy，y 向下）：
- G1 `R_C`：des cy=9.33 < val cy=19.90 → 位号在上、值在下 ✅
- G17 `RC_3`：des cy=6.55 < 3.3 kΩ val → 位号在上、值在下 ✅
- `MUT-L9`（把 R2b des/val 的 y 互换）：`pair_order=['R2b(val_above)','mixed_order']` → **红**，判据未失效 ✅
- G4/G11 `label_detached`：改前 1 / 改后 1（**未增加**，符合"不增"口径；清零归后续）
- G12：`pair_order_freeze=True` 使交换循环整段不执行，`place_labels` 输出不变 → 产物逐字节不变

## S2：mpl 遇 JFET 返回 `unsupported_in_backend`（完成）

改动 `scripts/schematic.py`：新增 `BackendUnsupported`；`_render_mpl` 进入分发前预检 `J`；`main` 的 `backend=="mpl"` 分支结构化输出，不让解析器异常/traceback 外泄。

G16 + `backend=mpl` 实测返回（RC=1）：

```json
{"ok": false,
 "error": {"code": "unsupported_in_backend",
           "message": "元件 J（JFET）在 mpl 兼容通道未实现，已拒绝渲染",
           "hint": "请使用默认通道 backend=circuitikz（JFET 在 mpl 兼容通道未实现）"},
 "backend": "mpl",
 "backend_note": "legacy-mpl: 该元件在 mpl 兼容通道未实现（unsupported_in_backend），请改用 backend=circuitikz"}
```

auto 通道不受影响：`sch_render_golden --all --gate` 42/42 含 G16 全绿（见回归表）。

## S3：mpl 通道收口（**未达标**）

改动：`schematic_grid.draw` 为每个标签记录渲染后字形墨迹框（matplotlib `Text.get_window_extent`），`schematic_v2` 写入 `geom.label.ink_rect`；`tools/sch_lint.py` 的 R12/R26 改吃墨迹框、R26 门槛 2.0pt，并新增 `--mutations` 双向自证。

| 判据 | 裁定要求 | 实测 | 状态 |
|---|---|---|---|
| R13（压本体） | =0 | **0** | ✅ |
| R12（互压>50%） | =0 | G18 仍有 **2 对**（VCC×Rref，重叠 54% / 54%） | ❌ |
| R26（墨迹净距 ≥2.0pt） | 0 红 | **9 处 / 3 张** | ❌ |
| R27（归属歧义） | 保留、不计出口 | 125 处 / 22 张（登记进 docs） | — |
| 变异 MUT-R26a | 必红且点名 | 红，`clearance=0.0`，点名 Rtest | ✅ |
| 变异 MUT-R26b | 净距~3pt 必须不红 | 不红，`clearance=3.0` | ✅ |

R26 改前/改后（旧口径"名义盒 +0.12 格"→ 新口径"墨迹净距"）：

- 改前：36 处 / 18 张（旧 lint 实测；任务书口径记 35）
- 改后：**9 处 / 3 张**，逐处净距：
  - G4：`Vin2 0.0pt`（真穿字）
  - G17：`C2 0.75`、`C3 0.75`、`R21 1.69`、`R31 1.69`、`R12 1.78`
  - G19：`R1b 1.17`、`R1a 0.0`（真穿字）、`R3a 1.17`

**为什么没清零（根因）**：这些标签在 `place_labels` 里的候选面全落在轨旁，`place_labels` 的字宽模型（稠密 8pt `_DENSE_CHAR_W=0.15` 格）比实测墨迹窄 30%~50%，构造侧看不到真实贴线。尝试把 `_DENSE_CHAR_W` 校准到 0.19 格后，G19 的真穿字 R1a 消失，但 G20 的 `10 kΩ` 被推进竖轨，触发 **circuitikz 几何门 G20 `label-on-wire` 红**——违反"不许改 tikz 侧判据/几何"，已**回退**。在"不改 `place_labels` 共享几何、不动 tikz、又不破坏 backend parity"的三重约束下，mpl 侧无法单独把这些标签推离导线（mpl 单侧挪动会破坏 parity 5/5）。根治需要 v1.9 把两后端并到同一墨迹感知标注层（裁定 §七亦如此归属）。

## 回归门（本次改动后实测）

| 门 | 结果 |
|---|---|
| `tikz_geom_cases` 34 张 | 仅 G4/G11 `detach=1`（与基线相同，未增加）；G1/G12/G17 及其余全 OK |
| `golden_check`（545） | 545/545，**0 diff** |
| `sch_render_golden --all --gate` | **render 42/42、oracle 42/42，GATE PASS** |
| `schematic_cases` | **24 项，0 失败** |
| `symbol_spec_cases` | **142 项，0 失败** |
| `backend_parity_cases` | **5/5 有效图绿 + MUT-V5 红** |
| `sch_lint --mutations` | MUT-R26a 红 / MUT-R26b 不红，PASS |

## 交付状态

- 已提交 `fix/v188`（S1+S2+墨迹判据+变异+`docs/mpl-legacy-notes.md`）。
- **未打 `v1.8.8` tag、未部署、未推 GitHub**：S3 的 R12/R26 未达裁定出口，按"做不到就写未完成并停、不许换 tag"的纪律执行。
- 下一棒（v1.9）：两后端合并墨迹感知标注层，统一字宽模型，清零 R12/R26/R27；届时再打 `v1.8.8`（或并入 v1.9 tag）。
