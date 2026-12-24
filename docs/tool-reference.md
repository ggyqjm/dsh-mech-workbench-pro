# 工具字段参考（完整版）

> 常驻工具 schema 采用“渐进披露”：模型每轮只看到触发条件与关键约束；下面是从 v3.3.7 详细版保留的完整字段/示例手册。
> 随包技能里也有面向解题流程的精简速查（`problem-image-reading`、`engineering-mechanics`、`engineering-visualization`、
> `electrical-signals-circuits`、`engineering-problem-solving`、`concept-reasoning`）。
>
> 排障或做兼容性对照时可设 `DSH_MECH_SCHEMA=full` 还原详细 schema；常驻轻量版见 `lib/tool_schema.js`。
>
> 运行时开关：`DSH_MECH_WORKER=0` 关闭常驻 Python worker（退回一次性子进程）；`DSH_MECH_CACHE=0` 关闭结果缓存；
> `DSH_MECH_WORKERS=1..8` 设置每个解释器的并发 worker 上限（默认 3）；`DSH_MECH_PROBE=full` 将依赖探测从快速
> `find_spec` 切回逐模块真实 import；`DSH_MECH_PREWARM=0` 关闭 250 ms 空闲后的 matplotlib/sympy 后台预热。
>
> v3.7.0 运行时约定：15 个计算域共 **318** 个 op 全部提供示例（`scripts/op_examples.json`），`--list-ops` 的 `example_spec` 可直接作为最小可运行 spec；
> `signal` 表达式类 op 的数值求值不加载 sympy；`vision.py` / `ocr_whitelist.py` 的结果缓存按图片内容寻址（同图改名/复制命中，改图重算）；
> `mech_read_problem` 对同原图 + 同 `out_dir` + 同预处理参数复用已落盘产物，并在同一次调用中并行执行视觉第二读者与 OCR。
> 重复调用请尽量保持相同 spec（键序无关）与相同图片内容，以命中确定性缓存；完整字段示例见 `scripts/op_examples.json`。

## `mech_read_problem`

读题图片（任意学科，手写/印刷）：预处理（转正/去倾斜/增强/放大/分栏）后可选调独立视觉模型；second_reader="audit" 时弱模型只做审计（不产出 given），再用确定性规则生成 must_confirm 与 bbox 证据图；第二读者默认开启（true，等同 transcribe，保持旧行为）。收到图片先调本工具；数值看不清用 ops.zoom 放大，读法存疑用 mech_verify_reading 核对。

| 参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `image` | string | 是 | 题目图片绝对路径 |
| `workspace` | string | 否 | 工作区根目录（缺省会话目录） |
| `out_dir` | string | 否 | 预处理输出目录；缺省 <workspace>/mech-images |
| `ops` | object/array/string（JSON） | 否 | 预处理操作数组，缺省 auto_orient+autocontrast。op：auto_orient、autocontrast(cutoff)、upscale(factor)、zoom(box:[l,t,r,b] 为 0–1 归一化, factor)、deskew、perspective(corners:[[x,y]×4])、enhance_text、binarize。rotate 的参数名是 angle（度，正=逆时针），不是 degrees。 |
| `split` | object/array/string（JSON） | 否 | 一页多题分栏：{"count":3,"axis":"y","overlap":0.05} 或 {"mode":"auto"} |
| `second_reader` | object/array/string（JSON） | 否 | 弱模型角色：true（默认，等同 "transcribe"：原第二读者转写）/ false（等同 "off"：不调用）/ "transcribe"（完整转写）/ "audit"（只审计、只报 flags，并产出 must_confirm 与证据图）；未知字符串回落到 "transcribe"（并在 summary 里明确告知）。 |
| `audit_provider` | string | 否 | 审计用的视觉引擎（siliconflow-qwen / zhipu-glm / deepseek / sensenova / gemini），仅 audit 模式 |
| `ocr` | string | 否 | OCR 数值白名单：off（默认，不调用）/ auto（有 tesseract 才跑）/ on；缺 tesseract 自动跳过，不阻断 |
| `annotation` | boolean | 否 | 是否生成 bbox 证据图（annotation_path）；缺省：audit 模式 true、transcribe 模式 false |
| `questions` | object/array/string（JSON） | 否 | 自定义审计问题清单（字符串数组），仅 second_reader=audit 时生效 |
| `prompt` | string | 否 | 自定义转写提示词（仅 second_reader=transcribe 时生效） |

默认超时：300000 ms

## `mech_verify_reading`

读题自检（任意学科）：把你的转写渲染成图，与原图并排回传，逐项核对文字、数值、单位、符号、支座/连接/元件、坐标轴。数值有疑问先做这一步再解题。

| 参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `original` | string | 是 | 原图路径（通常用 mech_read_problem 的 main） |
| `transcription` | string | 是 | 转写文本，公式用 $...$；可分块写 已知/求/图中要素/存疑 |
| `out` | string | 否 | 对照图路径；缺省 <workspace>/mech-images/compare-<ts>.png |
| `workspace` | string | 否 | 工作区根目录（缺省会话目录） |
| `crop_original` | object/array/string（JSON） | 否 | 原图裁切 [l,t,r,b]（0–1 归一化） |
| `font_size` | number | 否 | 转写面板字号，缺省 22 |

默认超时：180000 ms

## `mech_analyze`

力学数值内核：求支座反力与 N/Q/M/T 分布、极值、截面几何性质、最大应力，并做独立校核（ΣF=0、ΣM=0、dM/dx=Q、简支端 M=0、∫σdA=N、∫yσdA=M、量级）。静定才给结果，静不定明确拒绝。绘图把结果交 mech_diagram。概念题：spec 给 {"op":"claim_split"|"claim_judge"|"short_rubric",...} 路由 concept 内核（判据来自 assets/knowledge）。学科内核：op 写成 "em:<op>"/"dsp:<op>"/"analog:<op>"/"process:<op>"/"digital:<op>"/"ic:<op>"/"hf:<op>" 路由 scripts/<前缀>.py。

| 参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `spec` | object/array/string（JSON） | 是 | 模型：{kind:"bar\|beam\|shaft", length, units, supports:[{x,type}], section:{shape,params,E}, stations?, segments?:[{x0,x1,E,I}], loads:[{type:"point_force",x,value,dir}\|{type:"distributed",x0,x1,q0,q1,dir}\|{type:"point_moment",x,value}\|{type:"point_torque",x,value}]}；桁架/刚架：{kind:"truss\|frame", nodes:[{name,x,y}], members:[{name,a,b,section\|EA,EI}], supports:[{node,type}], loads:[{node,Fx,Fy,Mz}], member_udl?:[{member,q}]}；超静定走力法（determinate:false, solved_by:"force_method"）；deformation 需 section.E；符号约定见技能 engineering-mechanics。概念题：{op:"claim_split",text}\|{op:"claim_judge",claim,course}\|{op:"short_rubric",question,max_score}；学科内核例 {op:"em:electrostatics",kind:"parallel_plate",q:1e-9,area:0.01,d:1e-3}。 |
| `detail` | string | 否 | compact（缺省）极值+每图≤9 关键点（端点/极值/间断点保留），不内嵌原始 JSON；画图或需要精确曲线时用 full（全量点+完整原始 JSON，旧行为）。 |

默认超时：180000 ms

## `mech_diagram`

画工程力学图并回传图片：轴力/剪力/弯矩/扭矩/应力分布/莫尔圆/挠曲线。preset（旧写法 kind 等价）取 axial|shear|moment|torque|stress|mohr|deflection；panels 可把 N/Q/M 共享 x 轴纵向并列（最下图显示 x 刻度）。分段常值用 segments，曲线用 points，应力分布用 dist，平面应力用 sigma_x/sigma_y/tau_xy。只呈现你给的数据：反力与极值先用 mech_analyze 算。用 mech_analyze 的曲线画图时先传 detail:"full" 取全量点——compact 每图仅 9 点（端点/极值/间断点保留），折线会偏粗。

| 参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `spec` | object/array/string（JSON） | 是 | {preset（或 kind）:"axial\|shear\|moment\|torque\|stress\|mohr\|deflection", unit, title, x_label, xlim, ylim, segments:[{x0,x1,value,label}], points:[{x,value}], dist:[{y,sigma}], sigma_x, sigma_y, tau_xy, neutral_axis, type:"linear\|parabolic", marks:[{x,value,text}], footnotes:[], panels:[...同结构], width, height, dpi_scale, backend}。例 {"preset":"moment","unit":"kN·m","points":[{"x":0,"value":0},{"x":2,"value":10},{"x":4,"value":0}]}。 |
| `out` | string | 否 | PNG 路径；缺省 <workspace>/mech-diagrams/<preset>-<ts>.png |
| `workspace` | string | 否 | 工作区根目录（缺省会话目录） |

默认超时：240000 ms

## `mech_card`

题目卡片持久化：把图片路径、转写、假设、步骤、答案、校核、存疑存成 JSON，之后按 id 取回（图片被上下文压缩后仍可取）。

| 参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `action` | string | 是 | save \| get \| list \| append |
| `workspace` | string | 否 | 工作区根目录（缺省会话目录） |
| `id` | string | 否 | 卡片 id（save 可省，按 title 生成） |
| `card` | object/array/string（JSON） | 否 | save 的字段：{id,title,source_images,transcription,given,find,assumptions,answers,doubts} |
| `field` | string | 否 | append 的数组字段名：steps / doubts / checks / answers |
| `items` | object/array/string（JSON） | 否 | append 追加的条目（单个对象或数组） |

默认超时：30000 ms

## `viz_figure`

通用出图（学科无关）：声明式 spec → PNG，引擎负责排版。坐标系 cartesian/logx/logy/loglog/polar；系列 line/step/scatter/area/bar/errorbar/quiver/contour/heatmap/surface3d/function/parametric；图元 polygon/circle/ellipse/arrow/vline/hline/text/annotate/inset（局部放大镜）；grid 多子图。文字支持 mathtext（$...$），中文写在公式外；缺字形进 warnings。图例多时 legend:{ncol:2,size:9}。matplotlib 优先，缺则退 Pillow 并如实列 unsupported。轴类型：axes[].type=cartesian|logx|logy|loglog|polar，也可写 axes[].yscale/xscale:"log"；顶层 xscale/yscale 会作用到所有 axes（axes 里显式写的优先）。未识别的键会在 warnings 里点名。也可给 preset 展开学科外观：力学 axial|shear|moment|torque|stress|mohr|deflection；电工 bode（num/den 为 s 降幂系数，poles/zeros）|kmap（vars+minterms+groups）|truth_table（inputs+outputs）；信号 spectrum（freqs+mags→dB）|polezero（poles/zeros+单位圆）|smith（points 归一化阻抗→Γ）|timing（signals+regions）。check=true 出图后自动视觉评审。

| 参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `spec` | object/array/string（JSON） | 是 | {out?,title?,subtitle?,note?:[],width?,height?,dpi_scale?,backend?:"auto\|matplotlib\|pillow",grid?:{rows,cols},axes:[{slot?:[r,c],type?,xlim?,ylim?,xlabel?,ylabel?,title?,grid?,legend?,legend_ncol?,legend_size?,legend_loc?,legend_framealpha?,aspect?:"equal",xticks?,yticks?,unit?,series:[...]}]}。series:{kind,label?,color?,alpha?,style?}——line/step/scatter/area 用 x,y；bar 加 bar_width；errorbar 加 yerr；quiver 用 x,y,u,v；contour/heatmap/surface3d 用 x,y,z（contour 加 levels,cmap,filled；surface3d 加 view）；function 用 expr,xrange；parametric 用 fx,fy,trange；polygon 用 xy；circle/ellipse 用 center+r 或 width,height；arrow 用 xy,xytext；annotate 用 xy,text,xytext；vline/hline 用 x 或 y；inset 用 box=[x0,x1,y0,y1],series[]。style:"-"/"--" 或 {linestyle,color,marker}。字体 math_fontset?:dejavusans\|dejavuserif\|cm\|stix\|stixsans，font_family?，font_fallback?:false，latex?:true\|false\|"auto"。 |
| `out` | string | 否 | 输出路径；缺省 <workspace>/figures/figure-<ts>.png（.svg/.pdf 仅 matplotlib） |
| `backend` | string | 否 | auto \| matplotlib \| pillow（缺省 auto） |
| `python` | string | 否 | 显式解释器路径（缺省自动探测） |
| `check` | boolean | 否 | 出图后自动调视觉模型质检，结论一并返回 |
| `qa_provider` | string | 否 | 质检引擎：zhipu-glm/deepseek/siliconflow/sensenova/gemini（缺省故障转移） |
| `workspace` | string | 否 | 工作区根目录（缺省会话目录） |

默认超时：300000 ms

## `viz_check`

独立视觉评审：把图交给视觉模型，按固定清单返回 verdict(PASS/FAIL)、文字是否完整无乱码、有无压图/重叠/越界/裁切、图形是否自洽、最影响可读性的问题。用于出图自检，也可给 prompt 读题图。

| 参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `image` | string | 是 | 待检查图片路径（相对工作区或绝对） |
| `prompt` | string | 否 | 自定义提问（需自行要求只输出 JSON）；缺省用内置清单 |
| `provider` | string | 否 | 视觉引擎：zhipu-glm/deepseek/siliconflow/sensenova/gemini |
| `workspace` | string | 否 | 工作区根目录（缺省会话目录） |

默认超时：300000 ms

## `viz_annotate`

在原图上做讲解标注并回传图片：0–1 归一化坐标（左上原点，x 右 y 下；px:true 用像素）的 box/highlight/circle/ellipse/arrow/line/dimension/text，以及 zoom 局部放大与 grid 坐标网格；另有 crop/invert/grayscale。只画不做物理判断；可先出 grid 图定位再精确标注。底图长边超过 max_side（默认 6000）会等比缩小并在 warnings 里说明；要保留原分辨率请显式提高 max_side。

| 参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `src` | string | 是 | 原图路径（绝对，或相对 workspace） |
| `ops` | object/array/string（JSON） | 否 | 标注操作数组，按顺序作用在当前底图上。op：crop、box(box,label)、highlight、circle、ellipse、arrow(from,to,label)、line、dimension(from,to,text,offset)、text、zoom(box,factor,at)、grid(cols,rows)、invert、grayscale。crop 之后坐标相对新底图；zoom 的 at 用 tl/tr/bl/br 或 [x,y]。 |
| `out` | string | 否 | 输出 PNG；缺省 <workspace>/mech-images/annotated-<ts>.png |
| `note` | object/array/string（JSON） | 否 | 底部说明文字数组（最多 4 行） |
| `workspace` | string | 否 | 工作区根目录（缺省会话目录） |

默认超时：180000 ms

## `viz_schematic`

画电路原理图（教材级符号，PNG + SVG）：结构化 JSON 网表（与 ee_analyze op=mna 的 elements 同一套写法）→ 标准原理图。元件 R/C/L/D/V/VAC/I/Q/M/U。自动布局/布线/标签：spec.engine="schc"（推荐；模电/数电全类型无需 nodes，单级 NPN 共射固定/分压偏置自动套教材模板）；默认 TikZ 出版通道，无 TeX 或快速出图传 render_backend="svg"（SVG + 300dpi PNG，返回 report 含 ERC/DRC/可读性自检）。传统通道：不传 engine 时单环自动矩形布局，多支路给 nodes；backend："auto"（缺省，circuitikz 主通道，不可用直接报错）、"mpl"（legacy：只保证拓扑与符号，支持红色标注）、"circuitikz"（强制）。计算联动 ee_result/annotate 的节点电压与支路电流红色标注在对应节点/元件旁（需 backend:"mpl"）。engine:"schc-compat" 为旧回退。悬空/不连通/未知元件/重名/值非法给可读中文错误。

| 参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `spec` | object/array/string（JSON） | 是 | {"netlist":[...], "ground"?, "annotate"?/ee_result?, "nodes"?, "wires"?, "title"?, "font_family"?, "open_ports"?, "port_names"?, "engine"?:"schc"|"schc-compat", "render_backend"?:"svg"}。netlist 每项：{"type":"R","name":"R1","nodes":["n1","n2"],"value":1000}；value 可写数字或 "1k"/"4.7u"。方向：V 正极 nodes[0]；I nodes[0]→nodes[1]；D nodes[0]=阳极；Q nodes=[C,B,E]（polarity:"pnp" 或 name 含 pnp）；M nodes=[D,G,S]（polarity:"pmos"）；U nodes=[in1(−),in2(+),out]。engine:"schc" 自动排版并支持 open_ports/port_names；传统单环自动矩形布局，其余需给 nodes:{节点:[x,y]}（1 格≈一个元件长度）；Q/M/U 可给 "at":[x,y]，2 端口可给 "via":[x,y] 定 L 形拐点，wires:[{from,to}] 画地轨/母线。open_ports:true 放行开路端口；电压>1000V 或电流>100A 触发量级哨兵。 |
| `out` | string | 否 | 输出路径；缺省 <workspace>/figures/schematic-<ts>.png（同名 .svg 一并生成） |
| `python` | string | 否 | 显式解释器路径（缺省自动探测；无 Pillow 降级路径） |
| `workspace` | string | 否 | 工作区根目录（缺省会话目录） |

默认超时：300000 ms

## `ee_analyze`

电工电子确定性求解内核（公式引擎+独立复核）。op 及参数名：mna(elements:[{type,name,nodes,value}],ground)、bjt(kind,config,vcc,r1,r2,rc,re,beta)、filter(topology,fc,q,c2)、rectifier(type,v_rms,f_mains,c,i_load)、buck(vin,vout,fs,l,c,r_load)、osc555(ra,rb,c)、mna_ac(elements,freq)、two_port(form,p,abcd2,zl_ohm)、coupled、three_phase、regulator(vin_v,vout_v,i_load_a)、power_amp(class,vcc_v,rl_ohm)、opamp_nonideal。返回 checks 与 warnings；二极管等非线性元件用 solve_math 处理。

| 参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `spec` | object/array/string（JSON） | 是 | {"op":"<op>",…}。例：{"op":"mna","elements":[{"type":"R","name":"R1","nodes":["1","2"],"value":1000},{"type":"V","name":"V1","nodes":["1","0"],"value":5}],"ground":"0"}；{"op":"bjt","kind":"npn","config":"divider","vcc":12,"r1":10000,"r2":2200,"rc":1000,"re":470,"beta":150}。其余 op 参数名见 description；filter 的 num/den 可直接喂 viz_figure preset=bode。 |

默认超时：120000 ms

## `semi_analyze`

微电子器件与工艺确定性求解内核（材料常数内置）。op：semiconductor、pn_junction、mos_cap、oxidation、diffusion、implant、litho、mos_op、current_mirror、diff_pair、opamp、logic_effort、power、mos_iv、bjt_iv、diode_iv、sta、elmore、transistor_sizing、noise、mismatch、ff_timing、fsm、fermi_dirac、hall、srh、heterojunction、quantum_well、absorption、ft_fmax、breakdown、tempco、etch、cvd、cmp、thermal_budget、yield、fsm_minimize、gate_sim、counter、opamp_design、noise_breakdown、cmrr_psrr、output_swing、sta_multi、parasitic、power_breakdown、clock_tree、conductivity、diffusion_current、lifetime、fermi_temperature、gummel、early_voltage、clm、dibl、mos_cv、ionization、resistivity、schottky、band、surface_diffusion、knowledge_lookup。例 {op:"mos_op",kn:2e-4,lambda:0,vds:3,vgs:1.5,vth:1,wl:10}；其余 op 参数名见 scripts/semi.py 的 OP_PARAMS，完整示例见 scripts/op_examples.json。返回 checks 与 warnings。

| 参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `spec` | object/array/string（JSON） | 是 | {"op":"<op>",…}。例：{"op":"semiconductor","material":"Si","T":300,"nd":1e15}（na/nd 至少一个，cm^-3）；{"op":"pn_junction","na":1e17,"nd":1e16,"vr":5}。各 op 参数见 scripts/semi.py 的 OP_PARAMS；缺参/错值给可读中文错误。 |

默认超时：120000 ms

## `signal_analyze`

信号与系统 / DSP 确定性求解内核（公式引擎+独立复核）。op：fourier_series、fourier_transform、ztransform、iztransform、convolution、sampling、dft、filter_design（mode=fir|iir|active，type=cheby1|cheby2|ellip，method=remez）、statespace、window_analysis、sysresp、sys_interconnect、multirate、psd_welch、lms。dft 的 magnitude 可直接喂 viz_figure preset=spectrum。例 {op:"dft",x:[1,2,3,4]}；其余 op 参数名见 scripts/signal.py 的 OP_PARAMS，完整示例见 scripts/op_examples.json。返回 checks 与 warnings。

| 参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `spec` | object/array/string（JSON） | 是 | {"op":"<op>",…}。例：{"op":"fourier_series","expr":"sign(sin(t))","T":6.2832,"n":7}；{"op":"dft","x":[1,2,3,4]}；{"op":"filter_design","mode":"fir","fs":8000,"fc":2000,"n_taps":31}。表达式用受限数学语法（sin/cos/exp/abs/sign/pi…）；fs/fc/T 单位 Hz/秒；各 op 参数见 scripts/signal.py 的 OP_PARAMS。 |

默认超时：120000 ms

## `rf_analyze`

高频电子线路 / 电磁场确定性求解内核（公式引擎+独立复核，常数用 CODATA-2018 库）。op：resonator、matching、transmission_line、plane_wave、waveguide、antenna、microstrip、fresnel、yparams、mixer、phasenoise、stability、fresnel_multilayer、waveguide_mode、polarization、array_factor、lna_nfmatch、iip3、vco_tuning、pa_loadline、onchip_inductor、quarter_wave、smith_chart、normal_incidence、directional_coupler、circulator、magic_tee、wilkinson。复数阻抗写 "50+25j" 或 {"re":..,"im":..}。例 {op:"resonator",kind:"series",L:1e-6,C:1e-12,R:1}；其余 op 参数名见 scripts/rf.py 的 OP_PARAMS，完整示例见 scripts/op_examples.json。返回 checks 与 warnings。

| 参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `spec` | object/array/string（JSON） | 是 | {"op":"<op>",…}。例：{"op":"resonator","kind":"series","L":100e-6,"C":100e-12,"R":10}；{"op":"transmission_line","z0":50,"zl":"100","f":1e9,"length":0.0749}。单位：L 亨利、C 法拉、R/Z0 欧姆、f Hz、length/尺寸 米、sigma S/m。各 op 参数见 scripts/rf.py 的 OP_PARAMS。 |

默认超时：120000 ms

## `comm_analyze`

通信原理确定性求解内核。op：modulation（AM/FM/PM）、digital_mod（BASK/BFSK/BPSK/QPSK/2DPSK/16QAM 星座点、d_min、理论误码率；2DPSK 支持差分编码/相位序列及带 alpha 的基带/已调/第一谱零点带宽）、pcm（均匀量化，或 kind=alaw13 做 A律13折线8位编解码）、channel_coding（汉明(7,4)/CRC/卷积(2,1,3)）、matched_filter（采样数组 s，或 kind=cosine_pulse 解析余弦脉冲）、channel_model（AWGN/瑞利 BER）、link_budget（Friis、接收功率、噪声底、灵敏度）。例 {op:"digital_mod",scheme:"bpsk",eb_n0_db:10}、{op:"pcm",kind:"alaw13",vp:1,x:0.38}、{op:"matched_filter",kind:"cosine_pulse",amplitude:0.01,tb:1e-6,n0:1e-10}；其余 op 参数名见 scripts/comm.py 的 OP_PARAMS，完整示例见 scripts/op_examples.json。返回 checks 与 warnings。

| 参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `spec` | object/array/string（JSON） | 是 | {"op":"<op>",…}。例：{"op":"digital_mod","scheme":"bpsk","eb_n0_db":10}；{"op":"link_budget","pt_dbm":0,"gt_dbi":0,"gr_dbi":0,"f_mhz":2400,"d_km":0.1}。各 op 参数见 scripts/comm.py 的 OP_PARAMS。 |

默认超时：120000 ms

## `mcu_analyze`

单片机/嵌入式确定性求解内核（ATmega328P/STM32/8051 通用口径）。op：uart_baud、timer_config、adc_spec、pwm_config、i2c_timing、spi_mode、gpio_current、power_budget、interrupt、watchdog、lowpower、memory_map、capture_compare、adc_impedance。例 {op:"uart_baud",f_osc_hz:16000000,baud:9600}；其余 op 参数名见 scripts/mcu.py 的 OP_PARAMS，完整示例见 scripts/op_examples.json。返回 checks 与 warnings。

| 参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `spec` | object/array/string（JSON） | 是 | {"op":"<op>",…}。例：{"op":"uart_baud","f_osc_hz":16000000,"baud":9600}；{"op":"power_budget","modes":[{"name":"run","current_ma":20,"time_ms":10},{"name":"sleep","current_ua":5,"time_ms":4990}],"battery_mah":2000}。各 op 参数见 scripts/mcu.py 的 OP_PARAMS。 |

默认超时：120000 ms

## `solve_math`

通用求解内核（学科无关）：方程、表达式、微分方程、矩阵的确定性求解与独立验算。op：solve、simplify、expand、factor、together、apart、laplace、ilaplace、logic（数电组合逻辑：minterms/expr → 最简 SOP/POS）、diff、integrate、limit、series、dsolve、matrix（det/inverse/eigen/rank/rref/transpose/solve/power）、evaluate、roots、optimize、fit、table（数值表，可直接喂 viz_figure）、probe；v3.3.4 纯数补足：decompose（svd/qr/lu/cond/norm/pinv/solve_lstsq）、dist（binomial/poisson/normal/exponential/uniform × pdf/cdf/mean/var/std/quantile/sample）、markov（stationary/step/absorb）、rk4（数值 ODE）。返回精确解、LaTeX、数值近似与独立复核残差。有 sympy 走精确符号路径；无则 numpy 降级并把做不到的 op 列入 unsupported。

| 参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `spec` | object/array/string（JSON） | 是 | {"op":"...",...}。例：{"op":"solve","equations":["x^2-3*x+2=0"],"unknowns":["x"]}；{"op":"integrate","expr":"x^2*exp(x)","var":"x","limits":[0,1]}；{"op":"dsolve","ode":"y''+2*y'+y=0","func":"y","ics":{"y(0)":1,"y'(0)":0}}；{"op":"matrix","a":[[2,1],[1,3]],"op":"eigen"}；{"op":"fit","x":[0,1,2,3],"y":[1.1,2.9,5.2,6.8],"degree":1}。纯数四件套：{"op":"decompose","a":[[1,2],[3,4]],"action":"svd"}；{"op":"dist","dist":"normal","mu":0,"sigma":1,"x":1.96,"query":"cdf"}；{"op":"markov","p":[[0.9,0.1],[0.2,0.8]],"action":"stationary"}；{"op":"rk4","f":"-1000*y","t0":0,"t1":0.005,"y0":1,"steps":1000}。可选 digits。evaluate/solve 支持 constants：{"material":"Si","T":300} 注入 ni/Eg/Nc/Nv/mun/mup/kT/T 与 q/k/h/eps0/mu0/c/m0；{"constants":{}} 只注入物理常数；带材料后缀名始终可用（ni_Si(300)、Eg_GaAs(400)、epsr_SiO2、rho_Cu）；材料 Si/Ge/GaAs/SiO2/Si3N4/Al/Cu/Au；solve 的 constants 仅 sympy 路径生效，unknowns 不得撞名。evaluate 另支持 unit_in/unit_out。通信题用 comm_analyze，单片机时序/寄存器/功耗用 mcu_analyze。 |
| `detail` | string | 否 | compact（缺省）不内嵌原始 JSON；full 内嵌完整原始 JSON（旧行为）。 |

默认超时：300000 ms
