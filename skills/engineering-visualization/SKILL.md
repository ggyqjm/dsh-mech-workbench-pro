---
name: engineering-visualization
description: 通用可视化规范。任何需要图形化表达的内容（内力图/受力图/函数图像/数据趋势/占比对比/分布/拟合曲线/流程图/架构图/节点连线图/表格/基于原图的讲解标注）都使用。由本技能决定"该不该画、画哪种、用哪个工具、spec 怎么写"，不依赖预设模板。
含 viz_figure/viz_check/viz_annotate 完整字段速查。
---

# 0 总原则

- 图必须**明显优于文字**才画：关系、趋势、分布、结构、位置、过程。
- **先算数据、后画图**：图里每个数字都要能回溯到计算或题面。示例数据必须标"示例"。
- 画不了 / 画不准 → 降级为表格或文字，并说明为什么。**禁止错误图形，也禁止留空。**

# 1 该不该画（按顺序命中即停）

1. 图明显优于文字？否 → 直接文字/表格。
2. 核心是**精确数值的趋势/占比/比较/分布** → 统计图：`bar`/`barh`/`stacked_bar`/`pie`/`line`/`step`/`scatter`/`errorbar`/`hist`/`box`/`stem`。
3. 核心是**函数/曲线/参数变化** → `function` / `parametric` / `line`，标注极值、交点、渐近线。
4. 核心是**受力/几何/矢量/物理模型** → 坐标系 + `polygon`/`arrow`/`circle`/`dimension`；
   工程力学专属图（N/Q/M/T、应力分布、莫尔圆、挠曲线）用 `mech_diagram` 的 preset。
5. 核心是**流程/机制/架构/时间线** → `graph`（节点 + 连线，支持 `directed`）。
6. 需要**基于学生原图讲解** → `viz_annotate`（在原图上标注，不改变原图）。
7. 核心是**数据恢复/拟合/插值** → `solve_math` 的 `fit` / `table` 出数据，再交给引擎画。
8. 结构或事实不足 → 文字回答，说明不画图的原因。

# 2 用哪个工具

| 场景 | 工具 |
|---|---|
| 轴力/剪力/弯矩/扭矩图、应力分布、莫尔圆、挠曲线 | `mech_diagram`（力学预设，已含正负配色、零线、极值引线标注带） |
| 其他一切学科无关的图 | `viz_figure`（单一声明式引擎） |
| 在学生原图上圈画讲解 | `viz_annotate` |
| 出图后自查图面质量 | `viz_check`（独立视觉模型，返回 PASS/FAIL 与具体问题） |

**`viz_figure` 是唯一通用引擎，不要为某个学科新开画图脚本。** 缺图元就在 spec 里用已有图元组合；
组合不了再考虑给引擎加图元（`SERIES_KINDS`），而不是写一次性代码。

# 3 spec 写法要点（`viz_figure`）

- 顶层：`title`、`subtitle`、`note`（底部注）、`width`/`height`、`dpi_scale`、`grid:{rows,cols,sharex}`、`axes:[...]`。
- 每个 axes：`type`（`cartesian`/`logx`/`logy`/`loglog`/`polar`）、`xlim`/`ylim`、`xlabel`/`ylabel`、
  `unit`、`title`、`legend`、`aspect:"equal"`、`grid`、`series:[...]`。
- 常用 series：`line`/`step`/`scatter`/`area`/`bar`/`barh`/`stacked_bar`/`pie`/`hist`/`box`/`stem`/
  `errorbar`/`quiver`/`contour`/`heatmap`/`surface3d`/`function`/`parametric`/
  `polygon`/`circle`/`ellipse`/`arrow`/`vline`/`hline`/`text`/`annotate`/`table`/`graph`。
- 多图共享 x 轴（例如 Q、M 上下对照）：用 `grid` + 每个 axes 的 `slot:[row,col]`。
- 关键数值直接标在图上：分段值、极值点、突变点、交点 → 用 `annotate`（带引线）或 `marks`。
- **正方向/符号约定必须显式写在图上或 `note` 里**（例如"剪力使微段顺时针为正，向上绘制"）。

# 4 绘制规范（所有图通用）

- 坐标轴、单位、图例、刻度齐全；轴名与单位不能被刻度或数据压住。
- 颜色只作辅助，不能是唯一信息通道（同时用线型/标记/直接标注）。
- 标注不许压住数据点、曲线、轴名；宁可挪到图外也不能叠。
- 数值位数与题面一致；单位写全，不要只写数字。
- 中文字体：引擎在 matplotlib 下用微软雅黑/黑体，Pillow 兜底也用系统字体；缺字会进 `warnings`。

# 5 出图后必须自查

1. 调用 `viz_figure` 时把 `check:true` 打开（或出图后单独调 `viz_check`）拿独立评审结论。
2. 评审报 FAIL 或列出 overlap/clipping 时，**改 spec 重画**，不要把有问题的图交付。
3. 你现在自己能看图：对照评审结论**亲眼确认**一遍再交付。
4. 交付时说明产物路径；图与答案的数值必须一致（极值直接引用工具返回的 `extrema`，不要另估）。

# 6 失败降级链

复杂图 → 静态简化图 → 表格/结构化文字。
任何情况不得输出空白图或明知道画错的图；Pillow 后端不支持的部分会进 `unsupported`，要如实转达学生。

## 工具字段速查（viz_figure / viz_check / viz_annotate）

`viz_figure.spec`：
- 顶层：`{out?,title?,subtitle?,note?:[],width?,height?,dpi_scale?,backend?:"auto|matplotlib|pillow",grid?:{rows,cols},axes:[{slot?:[r,c],type?,xlim?,ylim?,xlabel?,ylabel?,title?,grid?,legend?,legend_ncol?,legend_size?,legend_loc?,legend_framealpha?,aspect?:"equal",xticks?,yticks?,unit?,series:[...]}]}`。
- `series` 公共键：`kind,label?,color?,alpha?,style?`；样式 `style:"-"|"--"` 或 `{linestyle,color,marker}`。
- 各类键：`line/step/scatter/area`: `x,y`；`bar`: 加 `bar_width`；`barh/stacked_bar/pie/hist/box/stem`: 相应一维/数组；`errorbar`: 加 `yerr`；`quiver`: `x,y,u,v`；`contour/heatmap/surface3d`: `x,y,z`（contour 可加 `levels,cmap,filled`，surface3d 加 `view`）；`function`: `expr,xrange`；`parametric`: `fx,fy,trange`；`polygon`: `xy`；`circle/ellipse`: `center+r` 或 `width,height`；`arrow`: `xy,xytext`；`annotate`: `xy,text,xytext`；`vline/hline`: `x` 或 `y`；`inset`: `box=[x0,x1,y0,y1],series[]`。
- 坐标系：`cartesian|logx|logy|loglog|polar`；可写 `axes[].type` 或 `axes[].yscale/xscale:"log"`；顶层 `xscale/yscale` 作用于全部 axes（axes 显式优先）。文字支持 mathtext `$...$`（中文写在公式外）；字体键 `math_fontset:dejavusans|dejavuserif|cm|stix|stixsans`、`font_family`、`font_fallback:false`、`latex:true|false|"auto"`。图例多时 `legend:{ncol:2,size:9}`；未识别键进 `warnings`。
- `preset`：力学 `axial|shear|moment|torque|stress|mohr|deflection`；电工 `bode`（num/den 为 s 降幂系数，poles/zeros）、`kmap`（vars+minterms+groups）、`truth_table`（inputs+outputs）；信号 `spectrum`（freqs+mags→dB）、`polezero`（poles/zeros+单位圆）、`smith`（points 归一化阻抗→Γ）、`timing`（signals+regions）。

`viz_check`：`image`、`prompt`（自定义时需要求只输出 JSON）、`provider`、`workspace`。返回 `verdict(PASS/FAIL)`、文字/重叠/越界/裁切/自洽性结论与主要问题。

`viz_annotate`：`src`、`ops`、`out`、`note`（≤4 行）、`workspace`。坐标为 0–1 归一化（左上原点，`px:true` 时用像素）。`ops` 支持 `crop、box(box,label)、highlight、circle、ellipse、arrow(from,to,label)、line、dimension(from,to,text,offset)、text、zoom(box,factor,at)、grid(cols,rows)、invert、grayscale`；`crop` 后坐标相对新底图；`zoom` 的 `at` 用 `tl/tr/bl/br` 或 `[x,y]`。底图长边超过 `max_side`（默认 6000）会等比缩小并写入 `warnings`。

## 运行时调用建议（v3.7.0）

- **复杂电路自动出图**：`viz_schematic` 传 `spec.engine:"schc"`（模电/数电全类型自动布局/布线/标签），
  无 TeX 或要快速 PNG+SVG 时再加 `render_backend:"svg"`（PyMuPDF 栅格化 300dpi PNG，并回传 ERC/DRC/可读性报告）；
  传统单环小图、带 `nodes` 坐标或 MNA 红色标注仍可不传 `engine` 并走 `backend:"mpl"`。
- `viz_figure` / `viz_schematic` / `viz_check` 走同一常驻 Python worker 与结果缓存：相同 spec（键序无关）重复调用直接复用结果；改了标题/数据/样式会正常重算。
- 出图脚本带文件副作用（PNG/SVG 落盘），不进入纯计算/内容寻址缓存；同一 `out` 路径重绘会覆盖旧图，需要保留对比图时用不同 `out` 文件名。
- 图数据直接取 `mech_analyze` / `signal_analyze` / `solve_math` 返回的 `data`（如 `extrema`、`table`、`spectrum`），不要手抄；这些上游结果在同宿主内可被缓存复用。
- `viz_check` 涉及外部视觉调用时同样按图片内容缓存，但只缓存成功结果；改图后自动失效。缺供应商密钥/服务时不要反复重试，按技能降级链改用本地规则复核。
