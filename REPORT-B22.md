# REPORT-B22 · 出图外观修复

- 分支：`figure-fix-v17`（基线 `v1.7-dev` @ `62b4de3 feat(tools): 出图外观体检 figure_audit…`）
- worktree：`D:\DSHwork\figure-work`（`git -C zcode-release worktree add ../figure-work -b figure-fix-v17 v1.7-dev`）
- 解释器：`C:\Users\<you>\.dsh\cache\dsh-vision-toolkit\python\0eaa22a0d1d0dd6d-0074ead2ac203430-py313-win32-x64\Scripts\python.exe`，`PYTHONPATH=figure-work\.pylibs`
- 修前图在独立基线 worktree 上重跑 `figure_audit` 取得（`D:\DSHwork\figure-baseline`，detached @ 62b4de3），保证"修前"不是猜的
- 图床目录：`docs/b22-assets/`（14 张，全部 ≥900px 宽）

---

## 0 总览

| 指标 | 修前（基线 62b4de3） | 修后（figure-fix-v17 HEAD） |
|---|---|---|
| `figure_audit` 汇总 | `figures=35 clean=32 with_issues=3` + 3 个构图缺陷（共 6 个真实缺陷） | `figures=35 clean=34 with_issues=1`，唯一 issue = `viz:bad_kind`（设计的负例，必须继续失败） |
| 压字 | 3 处（axial / beam_qm / viz:function） | 0 |
| 贴死 | 0 | 0 |
| 构图缺陷 | truth_table 纵向 18%、kmap cx=0.761、smith cx=0.707 | 全部进带；见 §3 |

修前的 6 个真实缺陷：D1×2（axial、beam_qm）、D2×1（viz:function）、D3×3（truth_table、kmap、smith）。第 7 个 `viz:bad_kind` 是负例，修后仍红。

---

## 1 D1 · 同锚标注去重（信息静默丢失）

根因：`scripts/presets.py` 跳变标注与极值标记共用 `_callout_offset()`，同一 `(x, value)` 上两条 annotate 落在同一锚点，下面那条永不显示。

修法：跳变循环改为收集 `jump_annos`（含 `bare` 文本、`previous/current`），在 marks 循环里做 twin 检测（`xy` 与 `value` 均同锚，容差 `1e-9`）→ 命中则把跳变文本并入极值标注：

```
Nmax = 20 kN（AB 段→BC 段：20 → -10）
```

极值语义保留（`Nmax = …` 在前），跳变信息不丢（括号内 `20 → -10`），**只画一条**。没有靠"再挪 28pt"躲开。

| 图 | 修前 | 修后 |
|---|---|---|
| `diagram_axial` | 压字 `'20 → -10 kN'` × `'Nmax = 20 kN'`，ratio=**1.00** | 0 压字；单条合并标注（见下图） |
| `diagram_beam_qm` | 压字 `'10 kN·m'` × `'Mmax = 10 kN·m'`，ratio=**0.97** | 0 压字；剪力 panel `5 → -5 kN` 跳变 + 弯矩 panel `Mmax = 10 kN·m` 极值同时可见 |

修前 / 修后：

![diagram_axial 修前](docs/b22-assets/D1-axial-before.png)
![diagram_axial 修后](docs/b22-assets/D1-axial-after.png)

![diagram_beam_qm 修前](docs/b22-assets/D1-beam-before.png)
![diagram_beam_qm 修后](docs/b22-assets/D1-beam-after.png)

眼检结论（修后）：axial 图上只出现一条虚线标注 `Nmax = 20 kN（AB 段→BC 段：20 → -10）`，指向 20 → -10 的跳变点；beam_qm 剪力 panel 是 `5 → -5 kN`，弯矩 panel 是 `Mmax = 10 kN·m`，无叠压（门禁 `n_overlaps=0`）。

---

## 2 D2 · 副标题位置由标题包围盒算出

根因：`scripts/figure.py` 副标题 y 写死 `0.945`，标题字号变大时（或副标题两行时）直接贴死。

修法：新增 `_place_subtitle(fig, text)`——先 `fig.canvas.draw()`，取 `fig._suptitle.get_window_extent(renderer)` 的下沿 `box.y0`，减 **6 pt**（`6 * dpi / 72`）换算成 figure 分数坐标；`title_size` 由 spec 读入并乘 `sqrt(scale)`。没有标题时退回 0.945 兜底。

| 项 | 修前 | 修后 |
|---|---|---|
| `viz:function` 标题↔副标题 | 压字 `'函数曲线'` × `'数学分析常用'`，ratio=**0.23** | 0 压字，实测间隙 **6.0 pt** |
| 六组合（title_size 12/16/22 × 副标题单/双行） | 未定义（写死 y） | 六组合间隙全部 **6.0 pt**，`overlaps=False` |

六组合实测（`figure_audit_cases.py` 进程内 spy 量 `get_window_extent`）：

| title_size | 副标题 | 间隙 | 相交 |
|---|---|---|---|
| 12 | 单行 | 6.0 pt | 否 |
| 12 | 双行 | 6.0 pt | 否 |
| 16 | 单行 | 6.0 pt | 否 |
| 16 | 双行 | 6.0 pt | 否 |
| 22 | 单行 | 6.0 pt | 否 |
| 22 | 双行 | 6.0 pt | 否 |

修前 / 修后（`viz:function`）：

![viz:function 修前](docs/b22-assets/D2-function-before.png)
![viz:function 修后](docs/b22-assets/D2-function-after.png)

大字号（title_size=22 + 双行副标题）修前 / 修后：

![大字号标题 修前](docs/b22-assets/D2-title22-before.png)
![大字号标题 修后](docs/b22-assets/D2-title22-after.png)

---

## 3 D3 · truth_table / kmap / smith 构图

根因：三个预设都用"默认窗口 + equal aspect"，在横向画布上要么表格被压成一条、要么方形图形被挤到一侧或被右缘切掉。裁剪机理（探针仪器化确认）：`bbox_inches="tight"` 的裁框左缘被底部 notes 文本钉在画布左缘，而 `aspect="equal"` 的方块居中于画布 → 在裁框坐标系里系统性右偏 ≈+0.05~0.10。

修法：
1. `truth_table`：`xlim/ylim` 缺省仍为 `[0,1]`，但按窗口宽高算 `fill_w=0.92*min(1,span_x)`、`fill_h=0.88*min(1,span_y)`，表格 `bbox=[0.5-fill_w/2, 0.5-fill_h/2, fill_w, fill_h]`（axes 分数；给了 bbox 就不再 `table.scale`）。`ylim` 绑定也是 MUT-F3 的杠杆。
2. `kmap`：窗口改为**对称于网格中心**（`xlim=[grid_cx-half_x, grid_cx+half_x]`、`ylim=[-(rows*cell_h)-0.5, 1.2]`），行码/行标签收近网格，并给出画布尺寸意图 `width=1250 height=1150`（方形图配方画布）。
3. `smith`：补 `Re`/`Im` 轴名（`series kind:"text"`，`Re` 贴右端 ha=right、`Im` 置顶 ha=center），实/虚轴线覆盖 `[-1.02, 1.06]`，窗口取 `xlim=[-1.22, 1.50]`、`ylim=[-1.36, 1.36]`。左右不对称是物理原因：等电阻圆与等电抗弧全部相切于 Γ=+1，墨点重心天然偏右约 0.28 个数据单位；实测对称窗口 cx=0.61 超门（基线 0.71）。`aspect equal` 与 `axis_off` 均未改。

| 预设 | 修前 | 修后 | 门 |
|---|---|---|---|
| `truth_table` | span_h=**0.175** | span_h=**0.767**（span_w 0.912, cx 0.498, fill 0.922） | span_h ≥ 0.55 ✓ |
| `kmap` | cx=**0.761**, margin_l=0.334, margin_r=**0.050** | cx=**0.554**, margin_l=**0.147**, margin_r=**0.241**, span 0.613×0.683 | cx∈[0.42,0.58] ✓ 左右 ≥0.05 ✓ |
| `smith` | cx=**0.707**, margin_l=0.294, margin_r=**0.034** | cx=**0.559**, margin_l=**0.156**, margin_r=**0.147**, span 0.697×0.709，含 `Re`/`Im` | cx∈[0.42,0.58] ✓ 左右 ≥0.05 ✓ |

修前 / 修后：

![truth_table 修前](docs/b22-assets/D3-truth_table-before.png)
![truth_table 修后](docs/b22-assets/D3-truth_table-after.png)

![kmap 修前](docs/b22-assets/D3-kmap-before.png)
![kmap 修后](docs/b22-assets/D3-kmap-after.png)

![smith 修前](docs/b22-assets/D3-smith-before.png)
![smith 修后](docs/b22-assets/D3-smith-after.png)

眼检结论（修后）：真值表撑满画布且行列居中；卡诺图 2×2 网格居中，左侧变量标签不贴边；Smith 圆图右侧不再被切，`Re`/`Im` 轴名齐全，|Γ|=1 外圆四边留白明显（左 0.156 / 右 0.147）。

---

## 4 D4 · 图例公式与引擎告警

- `test/viz_cases.py:45`：label `3e^{-x^2/8}` → **`$3e^{-x^2/8}$`**，`viz:function` 图例现在是排版后的上标公式。
- 引擎（`scripts/figure.py` `render()`）：遍历 axes 的 series label，`"^{" in label or "_{" in label` 且 `"$" not in label` → 追加 warning：
  `label 'v^{2}' 含 ^{/_{ 却没包 $...$，图例会原样显示花括号；公式请写成 $...$`
  **不自动包**（避免把普通 `a_b` 误判成公式）。
- 全仓自查：渲染 label 命中仅 `viz_cases.py:45` 一处需改；其余命中在文档/知识库/golden/.pylibs，不是渲染 label（或属禁碰车道）。

| 项 | 结果 |
|---|---|
| 裸 `v^{2}` | 触发 warning（见上文本） |
| `$3e^{-x^2/8}$` | 不触发该 warning |
| `viz:function` 图例 | 排版后的 `3e^{-x²/8}`，非源码花括号 |

![viz:function 修后（图例）](docs/b22-assets/D2-function-after.png)

---

## 5 回归门与变异门

### 5.1 门禁终值

| 门 | 结果 |
|---|---|
| `tools/figure_audit.py` | `figures=35 clean=34 with_issues=1`；唯一 issue `viz:bad_kind`（`SpecError: 未知系列 kind='spiral'`，负例必须继续失败） |
| `test/cases/figure_audit_cases.py` | **10/10 passed** |
| `... --mutations` | **3/3 红，且各自红在对应判据**（明细见 5.2） |
| `tools/golden_check.py` | 基准 545 条 / 语料 545 条，**0 diff** |
| `test/cases/schematic_cases.py` | **24 项检查，0 项失败** |
| `test/cases/tikz_cases.py` | **本 worktree 不存在该文件**（它属于 zcode 的 `feat/schematic-v2` 车道，B22 明文禁止触碰），如实记"不适用"；不伪造结果 |
| `test/run_all.py` | **38 项：通过 38、跳过 0、失败 0**（单实例复跑，完整日志 `test/out/run_all_b22_latest.log` 17363 字节）；之前的 37/1 是并发写同一输出目录所致，四项细节见 5.3 |

### 5.2 变异表（先红后绿）

`figure_audit_cases.py --mutations` 三条变异，注入后必须报红，且红在对应判据：

| 变异 | 注入方式 | 期望判据 | 实测 |
|---|---|---|---|
| MUT-F1 | 在 `diagram_axial` 的系列层追加一条与合并后跳变标注**同 `xy`/同 `xytext`** 的 annotate（= 修复前几何状态，因为修复后规格层已无法表达"同锚两条"） | 报压字 | `n_overlaps=1`，`'Nmax = 20 kN（AB 段→BC 段：20 → -10）' ↔ 'MUT 同锚标注'` ratio=**0.94** |
| MUT-F2 | 猴补丁把 `figure._place_subtitle` 换成修复前实现（`fig.text(0.5, 0.945, …)`） | 报压字/贴死 | `n_overlaps=1`，`'函数曲线' ↔ '数学分析常用曲线'` |
| MUT-F3 | `truth_table` 的 `ylim` 压成 `[0.4, 0.6]` | 报纵向只占 | `span_h=**0.165**`（< 0.40） |

三条红在不同判据（压字 / 压字-副标题 / 纵向占比），没有"三个都报同一个"。

单跑原文（`test/cases/figure_audit_cases.py --mutations`，日志 `test/out/b22_mutations.log`）：

```
变异门（每条必须红在对应判据）：
PASS MUT-F1 跳变标注与标记同锚（修复前几何）
     期望: 体检报压字（n_overlaps>=1 且涉及注入标注）
     实测: n_overlaps=1 pairs=["'Nmax = 20 kN（AB 段→BC 段：20 → -10）'↔'MUT 同锚标注' r=0.94"]
PASS MUT-F2 副标题 y 写死 0.945（修复前行为）
     期望: 体检报压字或贴死（涉及副标题）
     实测: n_overlaps=1 n_touching=0 涉及副标题=["'函数曲线'↔'数学分析常用曲线'"]
PASS MUT-F3 truth_table ylim=[0.4,0.6] 压扁表格
     期望: 体检报纵向只占中间一条（span_h<0.40）
     实测: span_h=0.165
变异命中 3/3
```

复跑命令：

```bash
"$PY" tools/figure_audit.py
"$PY" test/cases/figure_audit_cases.py
"$PY" test/cases/figure_audit_cases.py --mutations
```

### 5.3 run_all（含一次并发失败，按用户要求写到可判断的粒度）

**先给结论：那次失败与 B22 无关，是我在同一 worktree 里重复启动 `run_all` 造成的输出目录竞态，不是"重跑就绿"可以盖过去的瞬态。** 证据与复现见下。

**(1) 哪条门**

`run_all` 第 37/38 项：`figure_cases.py（无 matplotlib 的解释器 → Pillow 降级）`
调用形态（`test/run_all.py:154-156`，未改）：

```
PY_NOMPL test/figure_cases.py --expect-backend pillow --out test/out/presets_nompl
```

用的是一个"有 numpy+Pillow、无 matplotlib"的降级解释器（本机自动探测到 `C:\Users\<you>\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe`）。

**(2) 那次运行的原始汇总行（原文）**

```
共 38 项：通过 37、跳过 0、失败 1
失败项：
  - figure_cases.py（无 matplotlib 的解释器 → Pillow 降级）
```

说明：`run_all` 对失败项只打印"名称 + (exit=?)"与这条汇总行，**逐 case 的 `why` 没有落盘**（那条运行的完整 stdout 只留在终端，未写文件）。所以我不拿"大概是权限问题"当原文，而是做了受控复现拿到同类真实报错（见第 4 点）。

**(3) 当时有没有第二个进程**

有，而且不止一个。时间线（本机、同一 worktree `D:\DSHwork\figure-work`）：

| 时间 | 事件 |
|---|---|
| 21:05:48 | 第 1 次 `run_all`（前台，2 分钟超时 → 被转后台继续跑） |
| 21:09:28 | 第 2 次 `run_all`（前台，`*>` 重定向） |
| 21:09:49 | 观察到的两个 python 子进程（属上述实例的子测试） |
| ~21:20 | 第 3 次（前台管道 `Select-Object -Last 40`，10 分钟超时转后台）→ 就是报 37/38 的那一次 |
| 21:40:27 | 第 4 次（PID 43160，单实例复跑） |

第 1、2 次相隔不到 4 分钟，且第 1 次并未结束（被转后台）就起了第 2 次 → **两个实例同时写 `test/out/presets_nompl` 与 `test/tmp`**。这与你的 `zcode-release` 无关（那是另一个目录，互不抢），撞的是"同一 worktree 里两套 `run_all`"。

**(4) 受控复现：机制是文件级竞态，不是环境缺依赖**

在同一 worktree 起两个进程、跑同一条门、写同一个人为共享的目录 `test/out/presets_nompl_race`，两个 job 同时结束：

- job2：`48/48`，exit=0
- job1：`45/48`，exit=1，失败 3 例，原文：

```
preset_deflection    | exit=0 | why=文件过小（0 字节 < 1500）
preset_mohr          | exit=0 | why=文件过小（0 字节 < 1500）
preset_stress_linear | exit=1 | why=ok 不是 true；UnidentifiedImageError:
    cannot identify image file '...\presets_nompl_race\preset_stress_linear.png'；
    退出码 1；后端是 None，期望 pillow；presets 里没有 stress（实际 []）
```

机理：一个进程验收时另一个进程刚把同名 PNG 截断/写到一半，于是 `stat` 读到 0 字节（<1500 门槛）或 Pillow 打不开半截文件。**同一目录两套并发 → 必然可能红，与 B22 改动无关。**

**(5) 单跑次数与结果**

| # | 条件 | 结果 |
|---|---|---|
| 1 | 单进程，`--expect-backend pillow --out test/out/presets_nompl` | 48/48，exit=0 |
| 2 | 同上（复跑） | 48/48，exit=0 |
| 3 | 受控并发中的 job2（同门同目录，另一进程也在写） | 48/48，exit=0 |
| 4 | 受控并发中的 job1（同上） | 45/48，exit=1（3 例见上） |

单实例下 3 次全绿，并发下 1 次红——这就是要加隔离的理由。

**(6) 我做了什么、没做什么**

- 没改 `test/run_all.py` 的目录策略（按你的要求，这一棒只单跑、记录、如实写；`run_all.py` 里只追加了 B22 的 2 条登记，位于登记区末尾、汇总打印之前）。
- 没有把 `figure_audit_cases.py` 的任何断言依赖到共享目录；它自己用 `tempfile.mkdtemp()` 建独立目录。
- 第 4 次单实例 `run_all` 的终值：**38 项全过（通过 38 / 跳过 0 / 失败 0）**，完整输出落盘 `test/out/run_all_b22_latest.log`（17363 字节），见 §8。日志尾部原文：

```
[PASS] figure_audit_cases.py --mutations（B22 变异门：MUT-F1/F2/F3 必须全红在对应判据）   (exit=0)
         期望: 体检报纵向只占中间一条（span_h<0.40）
         实测: span_h=0.165
    变异命中 3/3
====================================================================================
共 38 项：通过 38、跳过 0、失败 0
```

---

## 6 改动清单（`git log --oneline --stat v1.7-dev..HEAD` 原文）

`git show --stat --format='commit %h%n%s' ccc1095 78bfe3e e016d0c 42c7146 2ace66a 9e0ef61` 原文：

```
commit ccc1095
fix(presets): B22-D1 同锚标注去重，跳变与极值合并为一条

 scripts/presets.py | 43 ++++++++++++++++++++++++++++++++++---------
 1 file changed, 34 insertions(+), 9 deletions(-)
commit 78bfe3e
fix(figure): B22-D2 副标题位置由标题渲染包围盒算出，支持 title_size

 scripts/figure.py | 29 ++++++++++++++++++++++++++---
 1 file changed, 26 insertions(+), 3 deletions(-)
commit e016d0c
fix(presets): B22-D3 truth_table/kmap/smith 构图尺寸意图与居中，smith 补 Re/Im 轴名

 scripts/figure.py  | 20 +++++++++++++++++---
 scripts/presets.py | 52 +++++++++++++++++++++++++++++++++++++++++-----------
 2 files changed, 58 insertions(+), 14 deletions(-)
commit 42c7146
fix(viz): B22-D4 function 示例 label 包 \$...\$，引擎对未包 \$ 的 ^{/_\{ label 告警

 scripts/figure.py | 9 +++++++++
 test/viz_cases.py | 2 +-
 2 files changed, 10 insertions(+), 1 deletion(-)
commit 2ace66a
test(figure): B22 出图外观回归门 + 变异门；体检计数口径补渲染失败

 test/cases/figure_audit_cases.py | 290 +++++++++++++++++++++++++++++++++++++++
 test/run_all.py                  |   6 +
 tools/figure_audit.py            |   5 +-
 3 files changed, 300 insertions(+), 1 deletion(-)
commit 9e0ef61
chore(golden): B22-D3 kmap 快照更新——对称窗口 xlim[-1.0,5.0]/ylim[-N-0.5,1.2] + 画布尺寸意图 1250x1150，仅 a1 三用例 18 字段，属预期变化

 test/golden/ops_308.json | 42 ++++++++++++++++++++++++------------------
 1 file changed, 24 insertions(+), 18 deletions(-)
```

分支相对基线总改动（`git diff v1.7-dev...HEAD --stat`）：

```
 scripts/figure.py                |  58 +++++++-
 scripts/presets.py               |  95 +++++++++++---
 test/cases/figure_audit_cases.py | 290 +++++++++++++++++++++++++++++++++++++++
 test/golden/ops_308.json         |  42 +++---
 test/run_all.py                  |   6 +
 test/viz_cases.py                |   2 +-
 tools/figure_audit.py            |   5 +-
 7 files changed, 452 insertions(+), 46 deletions(-)
```

（再追加本次报告与图集提交后，会多出 `REPORT-B22.md` 与 `docs/b22-assets/*.png`。）

车道文件零命中：`scripts/schematic*`、`scripts/schematic_grid.py`、`tools/tikz_emit.py`、`tools/sch_lint.py`、`test/cases/tikz_cases.py`、`test/cases/schematic_*`、`op_examples.json`、`probes_v2/**`、`scripts/ee.py`、`scripts/symbolic.py` 全部未出现在上述清单中。

---

## 7 必须说明的三件事（不隐瞒）

1. **`tools/figure_audit.py` 改了 1 行计数口径，阈值一个没动。** 原 `bad = [… n_overlaps or n_touching]` 把渲染失败（`ok=False`）漏在 with_issues 之外 → `viz:bad_kind` 这类负例不体现在 `with_issues` 里，出口标准 `clean=34 with_issues=1` 无法达成。改为 `… or not r.get("ok", True)`，与打印行早已标注的 BAD 口径对齐。overlap 15% / touch 1.5px / span 40% / 重心 0.13 四个阈值未改。
2. **commit `42c7146` 的 message 里有 PowerShell 转义残留**（`\$...\$` 字面量进了标题）。提交内容本身正确；按"不 amend、只新增 commit"的规矩保留原样，在此说明。
3. **`tikz_cases.py` 在本 worktree 不存在**（属于 zcode 车道，B22 禁止触碰），因此该项无法执行；不伪造"全绿"。用户侧合并后在 `zcode-v161`/`v1.7-dev` 上跑即可。

---

## 8 附录：run_all 单实例终值

命令：

```bash
"$PY" test/run_all.py
```

条件：单实例（复跑前确认没有第二个 `run_all` 或 `figure_audit` 在写 `test/out`）。

结果：**共 38 项：通过 38、跳过 0、失败 0**（exit=0）。完整日志 `test/out/run_all_b22_latest.log`（17363 字节）。

与 B22 直接相关的项：

```
[PASS] figure_cases.py（当前解释器的默认后端）   (exit=0)
[PASS] figure_cases.py（强制 Pillow 后端）   (exit=0)
[PASS] viz_cases.py（当前解释器）   (exit=0)
[PASS] schematic_cases.py（M2.5 电路原理图：网表→schemdraw + MNA 红色标注）   (exit=0)
[PASS] figure_cases.py（无 matplotlib 的解释器 → Pillow 降级）   (exit=0)
[PASS] golden_check.py（数值快照比对：op_default 308 + op_seed + preset，0 diff 才过）   (exit=0)
[PASS] figure_audit_cases.py（B22 出图外观回归门：34/1 + 构图门 + D2/D4 进程内判据）   (exit=0)
[PASS] figure_audit_cases.py --mutations（B22 变异门：MUT-F1/F2/F3 必须全红在对应判据）   (exit=0)
```

对照说明：同一条 `figure_cases.py（无 matplotlib 的解释器 → Pillow 降级）`，单实例跑 4 次全绿（3 次手工 + 1 次 run_all），两进程并发写同一目录时 45/48 红。这正是 §5.3 记录的竞态证据。
