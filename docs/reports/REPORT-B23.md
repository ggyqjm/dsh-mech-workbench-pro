# B23 · 标注贴线与画布边界

> 分支 `figure-fix-b23`（基线 `v1.7-dev` @ `a125466`）。
> 本棒只做体检的两个盲区（文字×线、文字×画布）和一处构图收紧；B22 六项与既有阈值未回退。
> 所有新判据先写死阈值再量：N1 相交 3% / 净距 2px、N2 1%、N3 0.78。

## 0 结论

| 判据 | 修前 | 修后（实测） |
|---|---|---|
| N1 `n_on_line`（文字压线） | axial / beam_qm 段值标注 ratio≈0.25，mohr O′ 0.033 | 35 case 全部 `n_on_line=0` |
| N1 `n_touch_line`（净距<2px） | spectrum 竖线顶端 gap=0 | 35 case 全部 `n_touch_line=0` |
| N2 `n_clipped`（伸出画布） | 判据不存在（"被裁"看不见） | 35 case 全部 `n_clipped=0` |
| N2 画布边距（axial） | `ml=0.006 mr=0.003` | `ml=0.025 mr=0.022` |
| N2 画布边距（beam_qm） | `ml=0.006 mr=0.006` | `ml=0.025 mr=0.025` |
| N3 smith 占用 | `span_w=0.697 span_h=0.709 cx=0.559` | `span_w=0.834 span_h=0.787 cx=0.542` |

门禁：`figures=35 clean=34 with_issues=1`（唯一 issue 仍是负例 `viz:bad_kind`）· `13/13` · 变异 `5/5` · `golden 545 条 0 diff` · `schematic 24/24`。

---

## 1 N1 · 文字压线 / 贴线（新判据 `label-on-line`）

`tools/figure_audit.py` 收集当前 figure 的所有 `Line2D` 与 `Patch` 边界，按各自 transform 投到像素坐标、按 ≤1px 步长采样，与每个文字 bbox 求交：

- `n_on_line`：文字 bbox 与线相交面积 > 小块 3%；
- `n_touch_line`：不相交但净距 < 2px。

只对**作者为数据放的标注**门禁（`role=label`）；刻度、轴名、标题、图例、脚注、axes 分数坐标说明和 3D 投影刻度属于 chrome，`○/●/×` 等单字符标记字形属于 marker，均不计入。JSON 另存 `n_on_line_all / n_touch_line_all` 供核对。

修前实测（HUD 判据首次接入时）：

| case | 命中 | 命中对象 |
|---|---|---|
| `diagram:diagram_axial` | `n_on_line=1` | `20 kN（AB 段）` 压在 y=20 水平段，ratio≈0.25 |
| `diagram:diagram_beam_qm` | `n_on_line=2` | Q 图 `5 kN` / M 图 `Mmax` 贴曲线 |
| `preset:spectrum` | `n_touch_line=4` | 竖线顶端数值标签 gap=0 |
| `preset:stress` | `n_touch_line=1` | `中性轴 σ=0` 底边压虚线 |
| `preset:mohr` | `n_on_line=1` | `O′(15, 0)` 压 τ 轴/直径虚线，ratio=0.033 |
| `preset:smith` | `n_touch_line=1` | `r=5` 压等电抗弧，gap=0.89px |

修法（生成侧）：
- 段值标注改 `annotate` + `xytext=[0, ±5]` + `arrow:False`，与线留出净距；
- 曲线端值按走势反侧放；极值/标记/合并标注统一走 `_choose_callout`（四象限候选 + 画布安全区打分）；
- spectrum 数值、stress 中性轴、smith `r=` 分别给 4pt/4pt/8pt 偏移；
- mohr `O′` 由 `[-14,-30]` 让到 `[-28,-46]`（避开 τ 轴竖线与 AB 虚线）。

修后：35 个 case `n_on_line=0 n_touch_line=0`。

![diagram_axial 修前](../docs/b22-assets/D1-axial-after.png)
![diagram_axial 修后](../docs/b23-assets/D1-axial-after.png)

![diagram_beam_qm 修前](../docs/b22-assets/D1-beam-after.png)
![diagram_beam_qm 修后](../docs/b23-assets/D1-beam-after.png)

---

## 2 N2 · 文字顶到画布边（新判据 `text-clipped`）

### 2.1 先纠正一个量尺事实

任务书 §1 读到的 `axial ml=0.006 mr=0.003` 不是"长标注顶到右边缘"：`figure.savefig` 用 `bbox_inches="tight"`，默认 `pad_inches=0.1 inch`（≈输出宽的 **0.78%**），再经 `measure_image` 320px 缩样取整，正好变成 0.003/0.006。实测那条 `Nmax = 20 kN（AB 段→BC 段：20 → -10）` 在 2825px 宽输出里右端仍有 **774px（27.4%）** 余量。逐图如此，若按"输出画布边距 <1%"字面判，35/35 全红——红的是 tight pad，不是文字。

### 2.2 本棒的 `n_clipped` 口径

改用**名义画布** `fig.bbox`（tight 裁剪前的绘制画布）作基准，判"文字伸出名义画布 > 1% 画宽/画高"：

```python
over = max(0, canvas.x0 - box.x0) / W   # 左
     … right / bottom / top
hit if max(over) > CLIP_MARGIN (=0.01)
```

这样只抓"真被裁/真溢出"的文字，不把 tight pad 误判为裁切。`n_clipped_all` 同时记录全部文字口径，JSON 可见。

### 2.3 修法（在生成侧，不在量尺侧）

`_choose_callout` 对候选位置打分：四象限候选逐个算文字估算 bbox，**越过画布安全区（四边各 2%）即硬淘汰**；四个候选全越界时，`_shorten_callout` 把 `（AB 段→BC 段：20 → -10）` 缩成 `（20 → -10）` 再试；**不缩字号、不把标注甩到图外**。

另给阶梯内力图声明 `pad_inches=0.34 inch`（≈2.5% 输出留白，抵住缩样取整），只作用于 axial/beam_qm/shear 等阶梯类，不动其他图的字号与构图。

修后：`n_clipped=0`；axial `ml=0.025 mr=0.022`，beam_qm `ml=0.025 mr=0.025`。

![axial 修前（右边距 0.003）](../docs/b22-assets/D1-axial-after.png)
![axial 修后（右边距 0.022）](../docs/b23-assets/D1-axial-after.png)

---

## 3 N3 · smith 画布收紧

手段限 `figsize` / 窗口，`aspect="equal"` 未关、`r=` 标注未裁：

| 指标 | 修前 | 修后 |
|---|---|---|
| `span_w` | 0.697 | **0.834** |
| `span_h` | 0.709 | **0.787** |
| `cx` | 0.559 | **0.542** |
| `margin_l` / `margin_r` | 0.156 / 0.147 | 0.056 / 0.109 |

窗口从 2.72 收到 2.43（左缘让到 -1.10，抬高左侧墨点留白），画布 1250×1150 → 1120×1140；`Re / Im` 轴名与 `r=0.2…5` 全部保留。

![smith 修前](../docs/b22-assets/D3-smith-after.png)
![smith 修后](../docs/b23-assets/D3-smith-after.png)

---

## 4 判据接入与变异门

`test/cases/figure_audit_cases.py` 由 10 项扩到 **13 项**（新增 N1/N2/N3 三条），`--mutations` 由 3 条扩到 **5 条**，实测输出：

```
PASS MUT-F4 标注强行压在阶梯线上
     期望: 体检报贴线（n_on_line>=1 且涉及注入标注）
     实测: n_on_line=1 on_line=[{'text': 'MUT-F4 压线标注', 'target': 'line:_child2', 'ratio': 0.237}]
PASS MUT-F5 标注被推到画布外
     期望: 体检报伸出画布（n_clipped>=1 且涉及注入标注）
     实测: n_clipped=1 clipped=[{'text': 'MUT-F5 画布外标注', 'side': 'right', 'overhang': 0.1738}]
变异命中 5/5
```

`figure_audit_cases.py` 默认模式：

```
PASS 体检 case 总数 == 35
PASS 除 viz:bad_kind 外 34 个 case 全 OK
PASS B23-N1 全量 35 case 标注不压线/不贴线
PASS B23-N2 全量 case 不伸出画布且 axial/beam 左右边距 ≥0.02
PASS B23-N3 preset:smith span_w/span_h ≥0.78 且 |cx-0.5|≤0.05
13/13 passed
```

---

## 5 门禁终值与红线

| 门 | 结果 |
|---|---|
| `figure_audit` | `figures=35 clean=34 with_issues=1`（唯一 `viz:bad_kind` 负例） |
| `figure_audit_cases.py` | `13/13 passed` |
| `figure_audit_cases.py --mutations` | `变异命中 5/5` |
| `golden_check.py` | 基准 545 条 / 语料 545 条，**0 diff** |
| `schematic_cases.py` | **24 项检查，0 项失败** |
| `figure_cases.py` | 通过（默认后端） |
| `viz_cases.py` | `passed: 10, total: 10` |

- B22 六项无回退：`truth_table span_h=0.767`、`kmap cx=0.554`、`smith cx=0.542`、smith 文本含 `Re/Im`、副标题六组合 6.0pt、`viz:function` 图例为排版公式。
- 阈值未改：`OVERLAP_RATIO=0.15` / `TOUCH_GAP_PX=1.5` / `span<0.40` / `|cx-0.5|>0.13` 原样。
- 未动 `scripts/schematic*`、`scripts/ee.py`、`scripts/symbolic.py`、`op_examples.json`、`probes_v2/**`、`tools/tikz_emit.py`（本树无此文件）。
- `test/golden/ops_308.json` 仅 mohr `O′` 的 `xytext` 两字段随 N1 让位更新（`-14/-30 → -28/-46`）并单独一个 commit 说明，属预期表现层变化；数值类 golden 未动。

`git show --stat` 见下一条消息原文。
