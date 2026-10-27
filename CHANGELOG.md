# Changelog

本文件记录 dsh-mech-workbench 的版本变更。格式遵循 Keep a Changelog，
版本号遵循语义化版本（SemVer）。

## [0.3.5] - 2026-10-27

### 修复

- **`numeric` 字段把小量级数值舍成 0**：`_numeric` 用 `round(x, digits)`（小数位数）而不是有效数字，
  于是 `4.298e-5`（43 nm 耗尽层）在 `digits=3` 时变成 `0.0`，`1.602e-19`（元电荷）同样归零。
  半导体物理/工艺题的常见量级正是 1e-5~1e-19，`exact` 又是对的、复核照样 PASS——**静默错误里最难发现的一种**。
  现改为 `%.{digits}g` 有效数字舍入。

### 文档

- 新增 `docs/课程覆盖与强化路线.md`：11 门微电子课程的实测能力地图、缺口诊断（缺领域层而非算法）、
  三阶段强化路线（常数库/量级哨兵 → 器件与工艺 op → 信号/DSP/高频/电磁 op）、每个 op 的输入输出与复核规格、
  验收标准与明确的"不要做的事"。

### 测试

- `regression_cases.py` 增加第 7 项：小量级数值不许被舍成 0（相对误差 1e-2 内）。

## [0.3.4] - 2026-10-27

### 修复

- **`ee_analyze` 的 BJT 饱和区 IB 不再沿用放大区公式**：放大区的
  `IB = (V_TH − V_BE)/(R_TH + (1+β)R_E)` 建立在 `IE = (1+β)·IB` 之上，饱和时该关系已失效，
  但旧代码仍用它算 IB、只用输出回路重算 IC，导致基极回路 KVL 残差可达 1.3 V（自检会 FAIL）。
  现在改由基极回路 + 输出回路两段 KVL 联立解出 IB 与 IC（`IE = IC + IB` 恒成立）。
  固定偏置 RB=470 kΩ / RC=4.7 kΩ / RE=1 kΩ / β=200 的算例：IB 由 1.684e-5 A 修正为 1.960e-5 A，
  IC 由 3.368e-3 A 修正为 2.067e-3 A，基极 KVL 残差 1.3 V → 0。
- **微分方程写成函数调用形式时给可读报错**：`v(t)`、`diff(v(t), t)` 这类写法以前会抛出
  `can't multiply sequence by non-int of type 'Mul'` / `list index out of range`，
  与"写法不对"毫无关系，容易被误判成"不支持这道题"。现在直接提示撇号写法 `v'' + 4*v = 0`。
- **多未知量的解不再显示成 `[object Object]`**：`solve` 的解是字典，`exact` 里直接放字典会让
  上层拼字符串时打印成 `[object Object]`。`_exact` 现在把字典拍平成 `x = 2, y = 3`，
  `index.js` 另加 `describeValue` 处理复数 `{re, im}` 等对象。

### 测试

- `test/cases/regression_cases.py` 增加 3 项：BJT 饱和 IB 重解（基极 KVL 自洽）、
  ODE 函数调用写法的报错文本、多未知量 `exact` 不再是字典。

## [0.3.3] - 2026-10-27

### 修复
- `mech_read_problem` 在带 alpha 通道的 PNG 上直接失败（`OSError: not supported for mode RGBA`）。
  根因：PIL 的 `ImageOps.autocontrast` 走 `_lut`，只支持 `L`/`RGB`。matplotlib 出图、大量截图、
  手机相册转出的 PNG 都带 alpha，于是"读题"第一步就挂。现在**读入即归一模式**（透明区合成到
  白底转 RGB），`op_autocontrast` 自身也加了兜底。
- `viz_figure` 的多子图预设（如 `preset=bode`）在显式给 `title` 时标题画两遍——一次整幅图标题、
  一次第一个子图的轴标题，画面重叠。现在多子图轴标题里与主标题重复的段落会被剥掉，只留后缀。
- `viz_annotate` 的 `arrow` 只给 `to` 时只报"坐标必须是 [x,y] 或 {x,y}"，没说清缺的是 `from`。
- `solve_math op=laplace` 收到复频域表达式（没有 t、却有 s）时不提示，只让自检 FAIL，
  用户看不出是自己用错了 op。现在直接说明"laplace 输入应是 f(t)，逆变换用 ilaplace"。
- `resolvePython` 的依赖要求现在把加号也当分隔符（`numpy+matplotlib` 原先被当成一个模块名），
  失败信息里补上可用别名清单。

### 测试
- 新增 `test/cases/regression_cases.py`：RGBA 读图、多子图预设标题去重、注释缺参提示。

- 新增 `tools/doctor.mjs`：一条命令自检版本/文件同步/四档解释器/依赖版本/出图冒烟/视觉引擎（九项）。
- 新增 `docs/使用手册.md` 与 `docs/解题模板.md`（面向微电子与嵌入式硬件方向）。
## [0.3.2] - 2026-10-27

### 修复

- **解释器自动发现路径过时（P0）**：`lib/python.js` 只拼 `resources/office-runtime/...`，
  而现役 DSH 只有 `resources/runtime/...`，一个候选都命中不了 —— 线上能用全靠手工设的
  `DSH_MECH_PYTHON`，DSH 升级换了运行时目录或重建插件缓存就整插件失效。现在按
  `runtime` / `office-runtime` 两种布局、`~/.dsh/dsh-runtimes/<代次>`、
  `~/.dsh/cache/<插件>/python/*/Scripts/` 逐个发现，每个候选都要过依赖探测
  （numpy / PIL / matplotlib / sympy）才采用。
- **测试自欺（P1）**：`test/run_all.py` 不再写死 `D:\deepseek\DSH Desktop\...`，自动寻找
  「有 numpy+Pillow、无 matplotlib」的解释器；找不到时打印 `[SKIP]` **并计入总数**，
  不再静默少跑读图预处理与 Pillow 降级用例。
- `test/cases/verify_cases.py` 的版式自检改为**按模式发现产物**（roundtrip-/render-/orient-/
  perspective-/zoom-/pieces 等），不再对着 0.2.0 的旧文件名空转；零覆盖时退出码 2（SKIP），
  run_all 不会再把「什么都没查」算成通过。亮度检查也修了找不到暗图原图的路径。
- `test/ee_analyze_cases.py` 去掉写死的本机绝对路径（`HERE`/`PY` 改为相对路径与当前解释器，
  可用 `MECH_EE_PYTHON` 覆盖），并把 osc555 的说明文字改成与断言同源计算
  （原来写死 ≈13.7Hz / ≈0.596，实际是 13.87Hz / 0.5481）。
- **`ee.py` 缺参不再漏裸 Python 异常（P2）**：新增 `_fnum()`，缺失 / 非数字 / 非有限 / 非正数
  都换成可读中文 `SpecError`（`ee_analyze({"op":"buck"})` 现在报「缺少必需参数 'vin'；
  本 op 需要：…」而不是 `TypeError: float() argument must be…`），并去掉 `op_osc555` 里
  重复 `Result("osc555")` 的写法。
- 打包与文档（P3）：版本号统一到 0.3.2（源码与安装副本一致），清除安装副本里误带的裸 `test`
  文件与 `__pycache__`，HANDOFF.md 顶部加现状横幅（旧正文保留并标注为历史）。

## [0.3.1] - 2026-10-27


### 新增

- **图例排版可配置**（`viz_figure` / `mech_diagram` 都走同一套 `figure.py`）：
  面板支持 `legend_ncol`（列数）、`legend_size`（字号）、`legend_loc`、`legend_framealpha`，
  也支持对象写法 `legend: {"ncol": 2, "size": 9, "loc": "upper left"}`。
  原来字号写死 8、列数写死 1，六个系列就排成竖着一长条盖住曲线，
  而且这些字段传进来会被**静默忽略**（不报错、也不生效）。
- **`inset` 局部放大窗系列**：`{"kind": "inset", "box": [x0,x1,y0,y1], "at": [l,b,w,h], "series": [...]}`。
  父图用虚线框标出放大的区域，另开一小块坐标系画同源系列；
  原来只能靠 `grid 1x2` 拼两个不同 `xlim` 的子图，代价是整个版式被占掉一半。
- **Pillow 后端有图例了**：原来一条都不画，多系列图只能靠猜颜色，`unsupported` 里也不提。
  现在按 `legend_ncol` 排两列，位置由 `legend_loc` 决定（九宫格映射）。
- **数学排版（mathtext）写进工具说明**：所有文字（标题、轴名、图例、文字标注、表格）
  都支持 `$...$` 公式，例如 `$\frac{\sin x}{x}$`、`$\sigma_1$`、`$\sum_{n=1}^{\infty}a_nx^n$`；
  中文写在公式外面。引擎一直支持，但工具描述里一个字都没提，模型自然想不到用。
- **`math_fontset`**：`dejavusans`（默认）/ `dejavuserif` / `cm` / `stix` / `stixsans`，
  `cm` 与 `stix` 是论文里常见的衬线数学字形。
- **`font_family` / `font_fallback`**：可覆盖默认字体链；默认链末尾固定带 `DejaVu Sans` 兜底。
- **`latex`（真 LaTeX）**：`true` 需要本机装好 `latex` + `dvipng`，缺就明确报错而不是静默降级；
  `"auto"` 装了就用、没装则回退 mathtext 并在 warnings 里说明；
  `usetex` 排不了中文，所以 spec 里出现中文会被拒绝并提示改用 mathtext。

### 修复

- **缺字形（豆腐块）的真正根因**：原来只设 `rcParams["font.sans-serif"]`，而 `font.family`
  仍是 `["sans-serif"]`；matplotlib ≥3.6 的逐字形回退要求 `font.family` 给出一串具体字族，
  因此 `⇒`(U+21D2)、`σ₁`(U+2081) 这类字符在中文标题里会画成空心方框。
  现在 `font.family` 直接设成具体字体链，缺字逐字形回退到 `DejaVu Sans`，不必再改字。
- **缺字形不再静默**：字体里没有的字会被画成空心方框，而返回值的 `warnings` 原来是空的
  ——matplotlib 只把这件事写进 stderr。现在两个后端都会在 `warnings` 里报
  「字体缺字形：₁U+2081 …」，并提示改用 ASCII 或 mathtext。
- **去掉没有粗体的字族**（如 SimHei 与 Microsoft YaHei 同时命中时）：`fontweight="bold"`
  会触发 `findfont: Failed to find font weight bold` 并把字重悄悄退回常规体；现在只保留
  链里能顶上的字族，同时保留「链里只有它一个中文字族」时不动它的保护。
- **`style` 接受对象写法**：`{"style": {"linestyle": "--", "color": "#c62828"}}` 原来直接崩
  `ValueError: Unrecognized linestyle: {...}`；字符串写法行为不变。
- **`note` 上限两后端统一为 4 条**：原来 matplotlib 4、Pillow 3，同一份 spec 换后端会少一条说明；
  超出的部分现在会在 `warnings` 里如实说明。
- **脚注不再压刻度标签**：`note` 占的高度会从绘图区里让出来（约束布局的 `rect`），
  原来它钉在 `y=0.012`，最后一两行会和 x 轴刻度标签叠在一起。
- **矢量输出不再白写**：`out` 写成 `.svg` / `.pdf` 时文件已经生成，却因为用 PIL 回读尺寸
  抛 `UnidentifiedImageError` 判整次调用失败；现在只对位图回读像素尺寸。
- **Pillow 后端写矢量格式给出人话错误**：原来抛 `ValueError: unknown file extension: .svg`，
  现在是「Pillow 后端只能输出位图…矢量输出需要 matplotlib」。
- **Pillow 后端**：数学排版相关设置被忽略时如实说明，不再无声无息。

## [0.2.1] - 2026-10-23

### 修复

- **Python 解释器改为从进程位置推断**，不再写死某台机器上的安装路径。
  桌面版的 `<安装目录>/DSH Desktop.exe` 与 `<安装目录>/resources/` 结构固定，
  因此换盘符、换安装目录、或他人安装到默认位置都能自动找到随 DSH 附带的解释器；
  找不到时仍按环境变量、系统 `py` / `python3` / `python` 依次降级。
- 这一项决定插件能否在别人机器上直接跑起来，是上架插件市场前的必要修复。

### 新增

- `assets/icon.png`（512×512）与 `assets/icon-180.png`（180×180）：
  由 `icon.svg` 还原的位图图标，供插件市场卡片使用（市场只接受位图）。

## [0.2.0] - 2026-10-21

### 初始开源版本

- 9 个工具：
  - `mech_read_problem`（题图预处理 17 种算子 + 可选独立视觉二次转写）
  - `mech_verify_reading`（转写渲染成图与原图并排，做读题自检）
  - `mech_analyze`（静定反力、N/Q/M/T、截面几何、应力、8 项独立校核）
  - `mech_diagram`（力学标准图，`panels` 多图共享 x 轴）
  - `solve_math`（通用求解：solve/evaluate/diff/integrate/dsolve/matrix/optimize/fit/table…）
  - `viz_figure`（通用出图引擎，19 种系列 + 直角/对数/极坐标/三维 + 多子图）
  - `viz_check`（独立视觉评审：乱码/压图/越界/裁切/自洽性）
  - `viz_annotate`（原图讲解式标注）
  - `mech_card`（题目卡片 save/get/list/append）
- 4 个随包技能：`engineering-problem-solving`、`problem-image-reading`、
  `engineering-visualization`、`engineering-mechanics`
- 随包 Python 依赖：sympy 1.14.0 + mpmath 1.4.1（`.pylibs`，无 npm 依赖、无构建步骤）
- 安装方式：DSH 创造模式会话内 `plugin_manager` `action: install_bundle`，指向本包目录