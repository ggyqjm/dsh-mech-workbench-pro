# dsh-mech-workbench-pro

[![CI](https://github.com/ggyqjm/dsh-mech-workbench-pro/actions/workflows/selftest.yml/badge.svg)](https://github.com/ggyqjm/dsh-mech-workbench-pro/actions/workflows/selftest.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python 3.12](https://img.shields.io/badge/python-3.12-blue.svg)](https://www.python.org/)
[![Node 20+](https://img.shields.io/badge/node-20%2B-brightgreen.svg)](https://nodejs.org/)

**通用工科题解工作台 Pro** —— DeepSeek Harness 插件。

把「读题图 → 回读自检 → 求解 → 可视化 → 出图后自检」这条链路变成模型手里的**确定性工具**，学科由**数据驱动**而不是写死在代码里：

- **读** 任意学科的题目照片 / 图表 / 表格（力学、结构、电工、数学、物理、流程图…）
- **解** 任意学科的方程与代数问题（符号精确解优先，缺 sympy 时数值降级**并如实声明**）
- **画** 任意学科的图（一个通用引擎 + 19 种通用系列类型），力学标准图只是数据化预设
- **验** 每一步都有独立复核，复核不过就 `pass:false` 并给出 warning，**绝不静默给错答案**

> 版本 **3.9.0**
>
> **3.9.0 全内核大版本（2026-12-28）**：三组内核修复合并发布——15 门课全面普查（禁止抽样）、audit-b 五内核补丁、9-kernels 两轮逐 op 审计；当前 op 总数 **350**、知识条目 **1255**（15/15 课 supported 100%）、golden **895 条** 0 diff、全量 op_examples+branch_seeds **885 条** 0 error / 0 check fail、112 个枚举 op / 554 分支值缺 0。
>
> - **通信/电磁/射频/信号**：`comm` 修 equalizer 并新增 `line_code`/`huffman`/`partial_response`/`noncoherent`/`cyclic_code`；`em` 拆分电通量（V·m 与 C 口径）、修同心球壳包围电荷/偶极子轴向场/介质腔体 `eps_r`；`rf` 修短偶极子 `Rr=20π²(l/λ)²`、微带修正与损耗、Mohan 系数、有耗多层 Fresnel T/R/A、`s_params` 无耗互易校验；`signal:filter_design` 补齐 FIR 六窗/Kaiser/模板自动定阶与 IIR butter/cheby1/cheby2/ellip × LP/HP/BP/BS、脉冲响应不变法，修 `statespace` 分子归一、DFT 越 Nyquist 校验及 sysresp/multirate/psd/lms 边界。
> - **模电/数电/IC/半导体/工艺/微机/MCU/高频**：修 Shockley 软导通整流纹波、三相不平衡 Y/Δ 口径、Routh 临界增益/Bode 展开相位、555 极端参数；`digital:kmap_minimize` 支持 POS/多输出公共项共享与表达式化简、修 `memory_size` 0 位地址与 9 项边界；`semi` 修费米口径/Hall 回读/温度系数/异质结/STA-FF skew/opamp PM/Pelgrom/Mealy/ICMR/BJT 连续性；`ic` Miller RHP/LHP 零点相移与 cascode 体效应；`mcu` 新增 8051/STC8H/STM32/AVR `variant`、`timer_config mode=arr/initial`、ADC 建立通式与 `capture_compare` 输入捕获/输出比较全套；`process` 修外延互斥/负热预算/掩膜 sigma 缺省。
> - **DSP/概念/知识库**：`dsp:fir_linear_phase` 重写四型对称 FIR 判定、强制零点、幅度闭式与群延迟回代，补多个边界校验；`concept:claim_judge` 重写否定/量词/反义极性并加主干相似度门槛，复合命题部分子句未命中判 unknown、不编造来源。
> - **回归门**：新增 `kernel_v39_census_cases.py`（29 项）、`kernel_v3813_audit_b_cases.py`（94 项）、`kernel_9audit_cases.py`（13 项）、`kernel_9audit_r2_cases.py`（32 项）；`selftest` 38/38、e2e 35/35、内核 15 套回归与知识库审计全部通过。
>
> **3.8.12 历年卷缺口大补（2026-12-24）**：`rf:transmission_line` 新增 `v_min` 反推 `|V+|`/`PL`；`rf:plane_wave` 支持任意双分量复矢量 `e_components`、给定 `gamma=α+jβ`、初相 `phi0_deg`；`rf:normal_incidence` 支持 `direction`、`pol_axis`、`e_components`；`em:electrostatics` 新增均匀/介质带电球、同心球壳、线电荷、带电圆柱、`ρ=k/r` 球壳与线电荷镜像；`em:magnetostatics` 新增轴线线电流、同轴/平行双线/圆环/空心面电流圆柱，`mu` 绝对磁导率生效；新增 `em:vector_calculus`（散度/旋度/梯度/方向导数/拉普拉斯/恒等式）与 `em:field_relations`（位移电流/磁通/线积分/弛豫时间/同轴能流/驻波 sin-cos 分解）；`em:maxwell_boundary` 支持场矢量法向/切向分解；新增 `kernel_v3812_cases.py`（53 项）；同日补丁（仍为 3.8.12）修复 `maxwell_boundary` 法向 E 误报、`plane_wave` 给 `gamma` 时 η/H/Sav、复矢量极化判定，并补 `charged_shell`、`hollow_cylinder`、`radial_coax_current`、`nonuniform_magnetic_field`、`poisson_1d`、部分 S 元反求与 `charged_cylinder` 双介质（`kernel_v3812_patch_cases.py` 27 项）；第二轮补丁（仍为 3.8.12）修 `maxwell_boundary` 默认静场 `E2t=E1t/E2n=ε1E1n/ε2`（`mode="wave"` 才走 τ_TE）、`poisson_1d` 支持 `rho_expr="x"`、`nonuniform_magnetic_field` 输出时变 `flux_at_t/emf/E_z`、`s_params` 仅给 `S11` 给出 ± 两组符号解（测试增至 32 项）；第三轮补丁（仍为 3.8.12）修正 `nonuniform_magnetic_field` 的 `E_z/emf` 为 `∇×H=ε∂E/∂t` 路线并支持 `eps/mu`（或 `er/mur`），`−dΦ/dt` 另存 `faraday_emf_v` 且 `k²≠ω²με` 时给 warning（测试增至 36 项）。 当前 op 总数 **345**、golden **603 条** 0 diff、§2 探针覆盖 **345/345**、14/14 课覆盖达标。
>
> **3.8.11 电磁场复测收尾（2026-12-24）**：`rf:plane_wave` 新增 `pol_axis`（`x/y/z`，须垂直于传播方向，缺省保留默认横向轴），轴名/复振幅矢量/表达式/H=k̂×E 随极化轴自动切换，输出 `pol_axis/e_axis/h_axis`；有耗介质新增 `skin_effect_qualitative`（`δ∝1/√f`、电流集中在表面、有效电阻增大三空直答）；新增 `kernel_v3811_cases.py`（11 项）。
>
> **3.8.10 全内核缺陷复检（2026-12-24）**：修复 `semi:cvd`/`semi:thermal_budget` 把 `t_c`（°C）当 K 直接代入 Arrhenius 的单位错误（CVD 速率与热预算扩散系数偏小数百倍，旧探针曾用“t_c=973”绕过）；`hf:lc_resonant_amp` 外接负载后 `Q_loaded/BW/选择性` 仍用空载 Q；`ic:tg_dynamic` 补真正的电荷分享计算（`c_other_f+v_other_v`）；`analog:diff_amp_cmrr` 的越界告警 `%` 格式化崩溃；`mcu:spi_mode` 将已支持的 `bit_order` 纳入白名单并修正 `memory_map` 的 IRQ0(WWDG) 标注；`process:epitaxy` 补齐 `t_diff_c` 参数白名单；同步修正 `miller_comp` 文档判据。新增 `kernel_v3810_cases.py`（24 项跨内核独立复检），重生成 golden 603 条。
> **3.8.9 复测剩余问题收口（2026-12-24）**：`normal_incidence`/`plane_wave` 补入射/反射/总场复振幅矢量与瞬时坡印廷矢量表达式，修正非 PEC `H_total` 的 `−Γ` 符号；`directional_coupler` 支持 `s41_mag` 直接反算 C/D/I；`s_params` 新增无耗互易 `|S21|=√(1−|S11|²)` 派生字段；`electrostatics` 点电荷补 `flux_e/phi_e` 数值；`knowledge_lookup` 支持 aliases 与整词加权，新增“色散效应”条目并补“特性阻抗”别名；新增 `kernel_v389_cases.py`（31 项）、`probes_v2/em_v389.json`（7 条）；op 总数 **343**、coverage 14/14 达标、golden **603 条** 0 diff。
>
> **3.8.7 14 门课内核大修（2026-12-24）**：修复 7 个已确认 P0 硬错（rf:fresnel_multilayer TE/TM、em:maxwell_boundary TM、analog:schmitt、analog:bode_stability 展开相位、ic:single_stage cd 输出电阻、dsp:frequency_sampling 奇偶 N、semi:hall 符号）；修补 6 项契约（rf theta_i/theta_i_deg 别名、digital:kmap_minimize POS 和项、gate_cost 单变量、semi:ald 半饱和语义、mcu:memory_map 十六进制、mcu:interrupt STC8H 向量）；新增/扩展 5 个高频算子 `analog:bjt_amp`（CE/CC/CB 整题）、`digital:msi_logic`（74LS138/74LS151）、`semi:cmos_inverter`（VTC/噪声容限）、`semi:band mode=polynomial`（任意 E(k) 有效质量）、`mcu:asm_delay`（MCS-51/STC8H 循环延时）；新增独立解析对账门 `kernel_v387_analytic_cases.py`（81 项）；op 总数 342、coverage 14/14 达标、golden 600 条 0 diff。
>
> **3.8.6 半导体物理能力补全（2026-12-24）**：新增 5 个算子 `semi:ionization`（不完全电离/反查 ND/反解温度）、`semi:resistivity`（ρ→净掺杂/ni）、`semi:schottky`（金半接触 φB/Ws/qVD/Xd/J）、`semi:band`（双能谷/余弦能带/布洛赫动力学）、`semi:surface_diffusion`（表面扩散 Δp(x)/Lp/Jp(0)）；教材口径默认 Si/Ge ni=1.5e10/2.3e13 cm⁻³，Si 默认 Caughey–Thomas 掺杂迁移率，`semiconductor/pn_junction/mos_cap/mos_cv/srh/conductivity` 支持题面 ni/eg/Nc/Nv 覆盖与 `mobility_model="constant"`；`mos_cap` 无 `vfb` 时按 φms/Nit/Qf 推导平带电压；`hall` 支持由 Vx 直接算 ρ；`concept.py` 判断反义翻转（阈值 0.68）、新增 `knowledge_lookup` 与 `short_rubric` 检索；知识库 semi 74→86 条，op 总数 338、golden 590 条、§2 探针覆盖 338/338。
>
> **3.8.5 电磁场与微波能力补全（2026-12-24）**：针对 v3.8.2 实测报告修复 `rf:fresnel` TM 约定/PEC 极限、`rf:polarization` 旋向 RHCP/LHCP、`rf:transmission_line` 短路 λ/4 等效开路与 lmin1/lmax1/zmax/zmin、`rf:s_params` 无耗/回波损耗/插入损耗、`em:maxwell_boundary` TM 符号与 PEC、`em:magnetostatics` 圆柱内部场、`em:electrostatics`/`em:coax` 同轴线、`em:poynting`/`em:energy_density` 能量密度；新增 `rf:quarter_wave/smith_chart/normal_incidence/directional_coupler/circulator/magic_tee/wilkinson`；知识库 em 由 79 扩至 94 条、判断题 13/13 命中并支持复合命题拆分；op 总数 327、golden 579 条、§2 探针覆盖 327/327。（电磁场/微波能力补全：判断/数值/概念全覆盖 + 新算子与口径修正）
>
> **3.8.4 认证增强（2026-12-22）**：新增抽象模块行为级接口契约 `verify/behavioral.py`（19 家族/95 张全过）、非线性直流工作点求解器 `verify/nonlinear.py`（30 个静态器件家族/150 张全过，含 JFET 自偏置/源极跟随器）、瞬态/振荡求解器 `verify/transient.py`（RC/LC 时间常数与周期、555 无稳态/单稳态 20 张全过）、端口全排列及确定性多候选门级布局选优、通用 RC/RL/LC 无源梯形网络专用版式（修复三阶 RC+并联 RL 的 DRC-006 短路）、共基/共栅输入支路下移消除 B×E / G×S 交叉（`common_base`/`nmos_cg` 10 张 92→95）；`api._native_pipeline` 对 gate 块自动选择交叉最少、无开路、线长最短的端口/镜像/列内排列组合，`and4`/`or4` 10 张消除唯一交叉（92→95），新增惠斯通电桥整块识别与教材式桥式布局（`wheatstone` 5 张 92→95/0 交叉，输出端左右分侧出图），新增 `verify/readability.py` 按 routed 实际 pose 计算引脚/本体几何（修复此前用默认 pose 导致全部导线拐点被误判 off_grid 的计量缺陷），并豁免引脚逃逸/器件安全间距通道上的合法正交拐点；`tools/schc_fuzz_test.py` 覆盖 20 个随机 DAG（min 92、avg 97.10、20/20 clean、最大 2 交叉）与 5 类故障注入；全量认证口径：电气 725、数字功能 260、线性模拟 180、器件拓扑 190、行为契约 95、非线性 DC 150、瞬态 20，DRC/ERC 全 0；全量 725 张最低 94、平均 99.14（100:480，99:60，98:105，97:15，96:30，95:25，94:10），DRC/ERC/标签问题全 0，仅余 35 张各 1 处交叉，均为固定引脚标准门符号下的拓扑必要交叉，已按用户确认的验收口径保留。
> **3.8.4 电气与功能认证（2026-12-22）**：新增 `verify/electrical.py`（ELEC-001..012 净表级电气契约，已接入 `schc.api.render()` 返回 `electrical` 字段，`strict_electrical` 可强拦截）、`verify/functional.py`（组合逻辑真值表 + 时序状态机）、`verify/analog.py`（numpy MNA 直流/交流求解），并建立 145 家族 / 725 张全量认证：电气 725/725、数字 255/255、线性模拟 180/180、器件拓扑 190/190、抽象模块 95/95，修正 `zener_reg` 稳压管反偏、`sr_latch` S/R 极性、`rlc_bandstop` 真带阻三处网表。
> **3.8.4 教材级原理图引擎攻坚（2026-12-22）**：运放级模板 `_opamp_stage` 重写（反相/同相/跟随/反相加法/积分/差分专用布局，无法分类时回退旧实现；同相比例采用镜像运放），负载与竖件统一 `_v_pin` 定位使输出线笔直；单管模板的射随/共射输出耦合电容 + RL 走线修正，`07c`/`14` 画出 VDD/VCC 电源轨；out 端口锚点优先取输出耦合电容/三极管引脚。自测 10 张经典电路 95 分/0 交叉/DRC 0 错误，`ce_with_vcc`（显式 VCC 源）92 分/1 交叉；核心回归套件全部通过，golden 14 条仅坐标漂移已更新基线。
> **3.8.3 实测缺陷修复（2026-12-22）**：`viz_schematic` 自检行同时报 ERC/DRC 错误与警告数（按规则聚合）与卷面分；`exam_score` 对 DRC-010 网格提示只记录不扣分（干净分压共射/反相运放/全加器 67/45/9 → 95/95/85）；反相运放带 RL 竖放输出侧（交叉 2→0、可读性 93→95）；未知元件类型报中文错误并列出支持类型；`render_backend="svg"` 时中文 `spec.title` 写进图面；`distributed` 缺 q0 直接给 q0/q1 写法；`figure` 多面板键 `hide_xticklabels/sharex/zlabel/axis_off/preset` 不再误报。新增 21 项回归。
> **3.8.3 低分批复查返工（2026-12-22）**：修复 P 型三端器件（`Q_pnp`/`M_pmos`/`M_pmos_d`/`J_pjfet`）引线交叉成 X、光敏管光线压集电极、IGBT 箭头悬空、`Q_darlington` 字形、VGA 标注压箭头；修复贴图框引脚（距 bounds 0.2 格）无逃逸候选导致整网开路（G24/G22/G5/G9 的 DRC-011 全部归零）；打分口径改为「交叉 3 分/处、压线 10、重叠 12、压体 5；有 ERC/DRC 错误卷面分一票否决为 0（原始加权分记入 raw_score）」——低分批 G24 26→59、G19 82→62、SYN06 82→66、G25 84→72、G1 88→74、G22 43→76、G5 49→83、全加器 85→81。新增 23 项回归。
>
> **3.8.2 通信与原理图更新（2026-12-20）**：`comm:pcm` 新增 A 律 13 折线，`comm:digital_mod` 新增 2DPSK/带宽/差分相干 Pe，`comm:matched_filter` 新增解析余弦脉冲；修复 `nyquist_rolloff` 的 M 进制信息速率/频谱效率；新增 33 项通信专项回归。复杂原理图进一步优化导线平直度、共享元件布局与标签/端口避让，76 例 bughunt 全 `done`、DRC/ERC 0，可读性均分 91.97。
>
> 版本 **3.8.1**（模电/数电原理图符号标准化 + 多级放大链/三运放网络教材式布局 + 路由折弯优化）
>
> **3.8.1 原理图画质更新（2026-12-20）**：运放 `U` 极性、三输入门、达林顿/GaN/UJT/光敏管/电源地符号标准化重绘；新增两级共射/共源放大链、三运放仪用放大器/状态变量滤波器单页横向教材模板；数字门多候选列布局 + 引脚对齐 + 路由折弯优化；76 例 bughunt 导线总长 −5.5%、折弯 −7.2%、总页数 77→76，DRC/ERC 全 0。
>
> 版本 **3.8.0**（可扩展内核架构：学科内核与画图内核接口 v1，新增学科/画图内核不再改核心路由）
>
> **3.8.0 扩展内核接口（2026-12-20）**：新增 `extensions/` 自动发现 + `DSH_MECH_EXTENSIONS` 外部目录；学科内核只要提供
> `extension.json`（`kind:"subject"` + `namespace` + `entry`）与 `kernel_api.SubjectKernel` 入口，即可接入 `mech_analyze` 的
> `<namespace>:<op>` 路由、常驻 worker、缓存回退与可选自动顶层工具；画图内核（`kind:"drawing"`）可注册 `viz_figure` 的
> preset / 新 series（matplotlib + Pillow）或 `viz_schematic` 的自定义 engine，也可自动生成独立出图工具。
> 无扩展时仍为 16 个工具、行为与 schema 不变；内置清单见 `extensions/builtin.json`，模板在 `extensions/_templates/`，
> 完整契约见 [`docs/extension-api-v1.md`](docs/extension-api-v1.md)、[`docs/RELEASE_NOTES_3.8.0.md`](docs/RELEASE_NOTES_3.8.0.md)。
> **v3.8.0 回归**：扩展接口 `extension_api_cases.mjs` 15/15；`selftest` 38/38、`runtime_cases` 8/8、`windows_fix_cases` 6/6、`tool_list` 16 工具契约 PASS；564 条 golden 0 diff；76 例 bughunt 全 done、ERC/DRC/page/exam_hard 全 0，77/77 SVG 与 v3.7 参考 SHA-256 一致。
>
> 版本 **3.7.0**（全插件深度性能优化：schc 路由/布局/标签热点 + 路由多顺序并行 + 运行时探测/预热）
>
> **3.7.0 全插件性能更新（2026-12-20）**：在 v3.6.0 功能与视觉完全不变的前提下，schc 路由/布局/标签热点、路由多顺序并行与 Node/Python 运行时链路再优化：
> 76 例模电/数电/混合 bughunt **92.96 s → 30.11 s（−67.6%，3.09×）**；较 3.7.0 第一轮 56.40 s 再快 **1.87×**；全部 76/76 `drc_errors=0`、`exam_hard=0`、视觉审计 0 问题，
> 77 张实际生成 SVG 与 v3.6.0 基线**逐字节 SHA-256 完全一致**；564 条 golden 0 diff；
> 工具调用侧 `mech_read_problem` 典型 378→295 ms、`viz_figure` 926→708 ms、`solve_math` 4.29→2.19 s（预热完成后复用 worker 约 162 ms）、
> `ee_analyze` 70.5→24.0 ms、`signal_analyze` 30.7→8.5 ms；插件加载/调用空闲后后台预热 matplotlib+schc 与 sympy worker，
> 预热中的匹配 worker 会被优先等待复用，不抢连续调用 CPU。详见 [`docs/reports/REPORT-PERF-V3.7.md`](docs/reports/REPORT-PERF-V3.7.md)、
> [`docs/RELEASE_NOTES_3.7.0.md`](docs/RELEASE_NOTES_3.7.0.md)。
>
> **3.6.0 原理图与性能更新（2026-12-19）**：模电/数电/混合 **76 例全量回归 76/76**，
> `drc_errors=0`、`exam_hard=0`、标签 `leader/overlap/on_wire=0`、连接审计 0 悬空/0 重复线；
> 新增单级 NPN 共射固定/分压偏置教材模板（`score=95`、`crossings=0`）；
> `HananGrid`、标签预留与排布优化使固定/分压偏置核心生成 **326 ms / 436 ms → 122 ms / 162 ms（约 2.7×）**，
> 76 例总耗时 98.9 s → 90.0 s；性能阶段曾验证 89/89 张 SVG 逐字节一致，随后正确性收口保持 76/76 全零缺陷；
> `viz_schematic` 的 `engine="schc"` 全类型直通，新增 `render_backend="svg"` 无 TeX 出 SVG + 300dpi PNG
> 并回传 ERC/DRC/可读性自检。详见 [`docs/reports/REPORT-V3.6-SCHC.md`](docs/reports/REPORT-V3.6-SCHC.md)、
> [`docs/RELEASE_NOTES_3.6.0.md`](docs/RELEASE_NOTES_3.6.0.md)。
>
> **3.5.0 性能与完备性更新（2026-12-19）**：15 个计算域 **318/318** 个 op 均有可运行示例（补齐原先缺失的
> `digital:gate_cost/kmap_minimize/logic_verify/truth_table`、`ee:ac_sweep/tran`、`symbolic:decompose/dist/markov/rk4`）；
> 禁用缓存、以例逐个实测 308 个共同 op：**4,288 ms → 1,420 ms（3.02×）**，全部 318 op 合计 **1,469 ms**、仅 2 个 op 超过 50 ms；
> `ee:convolution_continuous` **1,693 ms → 12.9 ms（131×）**、`signal:sysresp` **67 ms → 5 ms**、
> `semi:fermi_dirac/fermi_temperature/fd` 提速 **12×–19×**；新抽出的无 sympy 表达式求值层 `scripts/exprsafe.py`
> 让 `signal` 表达式类 op 首次调用不再冷加载 sympy（`fourier_series` 冷 950 ms → 热 8 ms）；
> 视觉第二读者与 OCR 并行、预处理产物顺序重读缓存、`vision/ocr` 结果缓存改为路径无关内容寻址；
> 16 工具常驻 schema 保持 **13,876 B**，算子结果与错误文案逐字节不变。
> 详见 [`docs/architecture-runtime-v3.5.md`](docs/architecture-runtime-v3.5.md)、
> [`docs/reports/REPORT-PERF-V3.5.md`](docs/reports/REPORT-PERF-V3.5.md)、[`docs/RELEASE_NOTES_3.5.0.md`](docs/RELEASE_NOTES_3.5.0.md)。
>
> **3.4.0 运行时架构（v3.5.0 继续沿用）**：16 个工具常驻 schema **22,624 B → 13,876 B（−38.7%）**，
> 单轮总上下文 **24,080 B → 15,333 B（−36.3%，约 6,960 → 4,432 tok）**；
> 常驻 Python worker（典型内核热调用 6 ms 级，sympy 类约 100×），确定性结果缓存与并发同键合并。
> 详见 [`docs/architecture-runtime-v3.4.md`](docs/architecture-runtime-v3.4.md)、
> [`docs/reports/REPORT-COST-V3.4.md`](docs/reports/REPORT-COST-V3.4.md)、[`docs/tool-reference.md`](docs/tool-reference.md)。
> 子版本 **3.3.7** 的性能与精度优化继续保留（`ee:rectifier` 约 65–75×、`ee:osc555`/`timer555` 事件驱动复核、
> `signal:fourier_transform` 零填充 FFT，308 示例回放 16.45 s → 2.52 s）。
>
> **3.3.7 性能更新（2026-12-19）**：`ee:rectifier` 专用标量时域求解（默认样例约 65–75×，110 ms 级）、
> `ee:osc555`/`ee:timer555` 事件驱动复核（约 0.2 ms，时域误差 1.48% → 0.0114%）、
> `signal:fourier_transform` 零填充 FFT + 三次 Hermite 插值（约 16×，重建误差 8.0e-3 → 7.8e-6），
> 含合并后边界审计修复；308 示例回放 16.45 s → 2.52 s。独立 Python 调用方式与回退说明见
> [`docs/standalone-kernel.md`](docs/standalone-kernel.md)。

## 发版流程（强制顺序）

```
改代码 → git push → 等 CI 绿 → python tools/preflight_release.py --tag vX.Y.Z → 打 tag/Release
```

`tools/preflight_release.py` 会查询 HEAD 的最近一次 CI 结论：不是 `success` 就拒绝。
v3.3.0 曾出现"tag 打了、Release 发了、CI 是红的"（Release 比 CI 结论早 15 分钟）。

## 扩展内核接口（v3.8.0）

- **学科内核扩展**：新增 `extensions/<id>/extension.json`（`kind: "subject"`、`namespace`、`entry`、`requirements`、
  `timeoutMs`、`cache`）与 Python 入口，调用 `mech_analyze` 时用 `{"op":"<namespace>:<op>",...}` 即可路由；
  可选 `tool` 自动注册独立工具。扩展入口走与内置脚本相同的常驻 worker、结果缓存与超时回退。
- **画图内核扩展**：`kind: "drawing"` 入口实现 `register(api)`：
  - `api.add_preset(name, expand_fn, consumed_keys=())` 增加 `viz_figure` preset；
  - `api.add_series(kind, matplotlib=..., pillow=..., extent=...)` 增加自定义 series（matplotlib/Pillow 双后端可选）；
  - `api.add_engine(engine_id, renderer, aliases=())` 增加 `viz_schematic` 的 `spec.engine`；
  - 可选 `tool` 自动注册顶层出图工具并把 PNG 通过附件服务回传。
- **发现与隔离**：随包 `extensions/` 与 `DSH_MECH_EXTENSIONS`（Windows 用 `;` 分隔）都会被扫描；内置优先，
  id/namespace/tool 冲突或非法 manifest 只跳过并写诊断，不影响内置工具；不修改核心文件即可上线新内核。
- 模板：`extensions/_templates/{subject,drawing}/`；端到端示例与回归：`test/extension_api_cases.mjs`；
  完整字段与上下文 API：见 [`docs/extension-api-v1.md`](docs/extension-api-v1.md)。

## 架构贴合升级（v3.5.0）

v3.5.0 沿用 v3.4.0 的常驻 worker、结果缓存与紧凑 schema，并把优化推进到内核与读题链路：

- **算子快路径**：`ee:convolution_continuous` 对常数/单项式/指数组合走受限 AST 解析积分（其余仍回退 sympy）；
  `ee:rectifier` 只保留末两个纹波周期波形；`signal:sysresp` 的 1–2 阶系统用标量 RK4 展开；
  `semi` 费米积分用 NumPy 向量化 Simpson 并缓存阈值。
- **无 sympy 表达式层**：新增 `scripts/exprsafe.py`（纯 NumPy 的受限 AST 安全求值器），
  `signal.py` 的表达式类 op（`fourier_series`、`fourier_transform` 等）不再为一个表达式冷加载 sympy。
- **运行时自适应**：worker / Node 侧轮询从固定间隔改为热窗口 1–2 ms、空闲回退 4–8 ms；
  `resolvePython` 按「解释器 × 模块」增量缓存并单飞并发探测；缓存键对 `vision/ocr` 只保留内容摘要，同图换路径/改名仍命中。
- **读题链路**：视觉第二读者与 OCR 并行；`mech_read_problem` 对同原图+同参数的预处理产物做顺序重读缓存；
  预处理改图后自动失配。
- **完备性**：补齐 10 个缺失示例 op，318/318 内核 op 均有示例与 golden 基准（564 条）；新增 op 同时补齐 9 条枚举分支种子。

性能数据、未覆盖项与回退方式见 [`docs/reports/REPORT-PERF-V3.5.md`](docs/reports/REPORT-PERF-V3.5.md)。

## 调用成本优化（v3.4.0 架构）

v3.4.0 在不改算子、不改参数契约的前提下，从三个层面压缩调用成本：

- **常驻 schema 更短**：工具描述只保留触发条件与关键约束，完整 op/字段手册放在
  [`docs/tool-reference.md`](docs/tool-reference.md) 与 6 个随包技能的「工具字段速查」中，按需加载。
  排障时可设 `DSH_MECH_SCHEMA=full` 还原 v3.3.7 详细描述。
- **常驻 Python worker**：同一宿主内复用解释器与已导入模块（numpy/PIL/matplotlib/sympy），
  典型内核热调用 5–7 ms（旧版一次性子进程约 110–260 ms），对称多进程并发调用按需扩容。
- **确定性结果缓存 + 并发合并**：纯计算脚本按「解释器 + 脚本修订 + 规范化 spec」缓存（LRU 256 条）；
  `vision.py` / `ocr_whitelist.py` 按图片内容 SHA-256 寻址，同图重复读题/OCR 命中缓存、改图自动重算；
  同键并发只执行一次。缓存只在内存，不落盘、不跨进程。

| 环境变量 | 默认 | 作用 |
|---|---|---|
| `DSH_MECH_WORKER` | 启用 | `0` 退回一次性子进程（对照/排障） |
| `DSH_MECH_WORKERS` | `3` | 每个解释器 worker 数上限（1–8） |
| `DSH_MECH_CACHE` | 启用 | `0` 关闭结果缓存与并发合并 |
| `DSH_MECH_SCHEMA` | 紧凑 | `full` 还原详细 schema |
| `DSH_MECH_PROBE` | 快速 | `full` 用真实 import 做严格依赖探测（快速模式用 `find_spec`） |
| `DSH_MECH_PREWARM` | 启用 | `0` 关闭后台解释器/worker 预热 |
| `DSH_MECH_PARALLEL_ORDERS` | 自动 | `0` 关闭布线多顺序并行；Linux 默认 `fork`、Windows 11 默认持久 `spawn` 进程池（失败自动顺序回退），POSIX 上 `spawn` 可强制测试 Windows 路径 |

架构与协议细节见 [`docs/architecture-runtime-v3.4.md`](docs/architecture-runtime-v3.4.md)；
实测数据与代价评估见 [`docs/reports/REPORT-COST-V3.4.md`](docs/reports/REPORT-COST-V3.4.md)。

## 一眼看效果

| 电路原理图（`viz_schematic`） | 内力图（`mech_diagram`） | 原图标注讲解（`viz_annotate`） |
|---|---|---|
| ![电路原理图](assets/examples/schematic-divider.png) | ![弯矩图](assets/examples/bending-moment.png) | ![原图标注](assets/examples/annotate-on-problem.png) |
| JSON 网表 → 教材级原理图；叠加 MNA 节点电压/支路电流 | 简支梁弯矩图，含极值标注（`mech_analyze` 结论） | 在学生题目照片上圈重点、画箭头、加尺寸线 |
> 16 个工具 · 343 个学科内核 op · 6 个随包技能 · 完整离线依赖（.pylibs + TikZ 缓存）

---

## 一、快速安装（推荐）

### 前置

- **DeepSeek Harness 0.2.2 或更高**（本包使用 `detail` 枚举等 0.2.2 特性）
- **Windows 已充分测试**；macOS / Linux 可运行，但 TikZ 引擎需 `fetch_tectonic.py` 拉取对应平台二进制（或系统自装 `tectonic`）。平台支持见本文前置说明
- 仓库本体约 **78 MB**（其中 `.pylibs` 约 50 MB，sympy 占 44 MB）；首次使用时按需下载可选组件（tectonic ≈26 MB、pymupdf ≈115 MB、TeX 缓存 ≈59 MB）

### 方式 A：git clone + plugin_manager（最稳）

```powershell
# 1. 克隆到任意目录（路径不要有空格更稳妥）
git clone https://github.com/ggyqjm/dsh-mech-workbench-pro.git
```

若 HTTPS 被拦，改用 SSH：

```powershell
git clone git@github.com:ggyqjm/dsh-mech-workbench-pro.git
```

**2. 在 DSH 里安装**

1. 新建一个会话，Agent 预设选 **「创造」/ `cordis` 预设**
   （设置 → Agent 预设 → 创造入口；只有该预设启用 `plugin_manager` 与 `cordis_inspect_query`）
2. 对会话说：
   > 用 plugin_manager 安装 bundle，target 指向 `<你克隆的目录绝对路径>`

   等价调用：`plugin_manager` `action: install_bundle`，`target: "D:\\path\\to\\dsh-mech-workbench-pro"`
3. 会弹一次授权，同意即可
4. 用 `cordis_inspect_query` 确认插件行已注册
5. **重启 DSH**（bundle 变更只在启动时加载）

### 方式 B：命令行安装（如果你习惯终端）

```powershell
dsh plugin --profile desktop add "link:<克隆目录绝对路径>"
```

然后重启 DSH。

### 安装成功的标志

重启后进入「插件」页，应看到：

- 名称：**dsh-mech-workbench-pro**
- 版本：**3.9.0**
- 状态：**运行中**（绿点）

对话里 `mech_read_problem`、`mech_analyze`、`viz_figure` 等 16 个工具可直接调用。

---

## 二、安装后自检（可选，但建议）

```powershell
cd <克隆目录>

# 契约自测：38 项，不联网
node test/selftest.mjs

# 校验已安装产物（模拟 DSH 实际加载的那份代码）
node test/verify_installed.mjs
```

期望：`38/38 通过`。

完整回归（约 12 分钟，需要 matplotlib 解释器）：

```powershell
python test/run_all.py
```

---

## 三、十六个工具

| 工具 | 作用 |
|---|---|
| `mech_read_problem` | 题目照片预处理（转正/去斜/透视/二值化/一页多题分栏，共 17 种算子）+ 独立视觉模型第二读者转写 / **audit 审计模式**（`must_confirm` + bbox 证据图 + 可选 OCR 数字白名单） |
| `mech_verify_reading` | 把转写渲染成图与原图并排，做**读题自检**（发图前必做） |
| `mech_analyze` | 静定+超静定反力、N/Q/M/T 分布与极值、截面几何、应力、挠度/转角、桁架/刚架、8 项独立校核 |
| `mech_diagram` | 力学标准图（轴力/剪力/弯矩/扭矩/应力分布/莫尔圆/挠曲线），支持多图共享 x 轴 |
| `viz_figure` | 通用出图引擎：折线/阶梯/散点/柱/填充/误差棒/向量场/等高线/热力图/三维曲面/函数曲线 + 图元层 + 多子图 |
| `viz_check` | 独立视觉模型评审图面（文字重叠/裁切/自洽性） |
| `viz_annotate` | 在**学生原图**上标注讲解（网格定位、圈重点、箭头、尺寸线、局部放大） |
| `viz_schematic` | 电路原理图渲染（JSON 网表 → 教材级原理图，可带 MNA 红色标注） |
| `solve_math` | 通用符号/数值求解：方程、微积分、ODE、Laplace、矩阵、拟合、组合逻辑化简 |
| `mech_card` | 题目卡片持久化（图片路径+转写+步骤+答案+存疑，按 id 取回） |
| `ee_analyze` | 电工电子：DC 电路 MNA、BJT 工作点、滤波器、整流稳压、Buck、555、功放、二端口 |
| `semi_analyze` | 微电子器件与工艺：半导体物理、PN 结、MOS、氧化/扩散/注入/光刻、模拟 IC、STA、噪声 |
| `signal_analyze` | 信号与系统/DSP：傅里叶级数/变换、z 变换、卷积、采样、DFT、FIR/IIR 设计 |
| `rf_analyze` | 高频/电磁：谐振、阻抗匹配、传输线、平面波、波导、天线、微带、Fresnel |
| `comm_analyze` | 通信原理：模拟/数字调制、PCM、信道编码、匹配滤波、信道模型、链路预算 |
| `mcu_analyze` | 单片机：UART/定时器/ADC/PWM/I²C/SPI/GPIO 电流/功耗预算/中断/看门狗/低功耗 |

### `mech_read_problem` 读图链路（`second_reader=audit`）

`second_reader` 兼容旧布尔值，也支持三态字符串：

| 取值 | 含义 |
|---|---|
| `true`（默认） | 等同 `"transcribe"`：原第二读者完整转写，summary 与旧版一致（零变化） |
| `false` | 等同 `"off"`：不调用弱视觉模型 |
| `"transcribe"` | 完整转写（旧行为） |
| `"audit"` | 弱模型只做审计（只报 `flags`，**不产出 `given`**），再用纯 Python 规则做确定性审计 |

新增参数（`second_reader` 之外，均向后兼容）：

- `audit_provider`（string）：指定审计引擎（`siliconflow-qwen` / `zhipu-glm` / `deepseek` / `sensenova` / `gemini`）。
- `ocr`：`"off"`（默认，不调用）/ `"auto"`（有 tesseract 才跑）/ `"on"`；缺 tesseract 时 `skipped:true`，不阻断主流程。
- `annotation`（boolean）：是否生成 bbox 证据图；缺省 audit 模式 `true`、transcribe 模式 `false`。
- `questions`（string[]）：自定义审计问题清单（覆盖内置问题），仅 audit 模式生效。

返回追加字段（**始终存在**，空值也给 `null` / `[]`）：

- `schema_version: 2`
- `audit`：审计结果（`flags`、`unreadable`、`degraded` 等；未启用时为 `skipped:true`）。
- `rules`：确定性规则审计结果（`must_confirm`、`flags`、`skipped`、`counts`）；脚本失败时为 `null`（主流程照常）。
- `ocr`：OCR 数字白名单（`items` / `skipped` / `engine`）；`ocr=off` 时 `reason:"ocr=off"`。
- `must_confirm[]`：必须逐项核对的清单，每条含 `field` / `question` / `evidence` / `severity`（high / warn / info）。
- `annotation_path`：bbox 证据图路径；未生成时为 `null`。颜色语义：绿=高置信、黄=角度/低置信、橙=无箭头、红=规则报可疑。
- `extraImages`：证据图会**同时内联成图片块**（与方向候选图并列），无需再手动 `read_image`。
- `transform`：预处理坐标元数据（源图/主图尺寸、scale、rotate、perspective）；老版本脚本没有该字段时为 `null`。

**使用约定**：先看 `must_confirm` 与 `annotation_path` 指向的证据图，逐项确认后再引用 `quantities`；`must_confirm` 非空时不得直接引用任何 `quantities`。summary 仅 audit 模式首行为「必须核对（N 项）：」+ 逐条，transcribe 模式与旧版一致。

> **位置坐标（v3.2.2）**：`transcribe` 的 `given` 可选 `at:[x0,y0,x1,y1]`（0-1 归一化）。
> 有坐标且同值落在**同一位置**时，`duplicate_value` 直接报 `high`（0.4.0 的经典失效）；
> 无坐标时降级为「同值 + 词根不同 + 单位相同」的 `warn`，并在 `rules.skipped` 里注明，不静默失效。

> **audit 模式的规则边界**：audit 不产 `given`，因此数值类确定性规则
> （duplicate_value / no_unit / no_evidence / angle_ambiguity / overconfident）只在
> `transcribe` 模式生效；audit 模式靠弱模型 flags（duplicate_value / symbol_only /
> missing_arrow / angle_ambiguity）转成确认项。OCR 差集在转写为空时自动跳过，不再把每个数字报成“漏读”。

### `detail` 档位（v3.1.1 新增）

`mech_analyze` 与 `solve_math` 支持 `detail` 参数：

- `"compact"`（默认）：`mech_analyze` 每图 ≤9 关键点（端点/极值/间断点保留），summary 不内嵌原始 JSON —— **省 token**
- `"full"`：全量曲线点 + 完整原始 JSON —— **画图或需要精确曲线时用**

> ⚠️ 用 `mech_analyze` 的曲线喂给 `mech_diagram` 画图时，**必须传 `detail:"full"`**，否则折线会偏粗。

---

## 四、六个随包技能

装好后这些技能自动可用（不需要单独安装）：

- `engineering-problem-solving` —— 工科解题总控（编排流水线）
- `problem-image-reading` —— 读题与核对规范
- `engineering-visualization` —— 可视化规范（该不该画、画哪种）
- `engineering-mechanics` —— 材料力学/理论力学专项（符号约定、答题骨架、必做校核）
- `electrical-signals-circuits` —— 电工电子专项（电路图识别、建模、求解、可视化）
- `concept-reasoning` —— 概念题判定与简答评分（先查知识库易错点再下结论，库内没有的标 unknown，不编出处）

---

## 五、环境与可选依赖

### 必需（已随包，纯 Python，离线可用）

- `.pylibs/` —— sympy 1.14、mpmath、schemdraw（无需 pip）
- Python 解释器由 DSH 自动探测（DSH 自带 python 即可）

### 可选（按需下载，均带 sha256 校验）

| 能力 | 需要 | 缺了会怎样 |
|---|---|---|
| TikZ 高保真电路图 | `tools/bin/tectonic` + `tools/tex-cache` | 明确提示 `tex_engine_missing`，传 `backend:"mpl"` 走兼容通道 |
| PDF 光栅化校验 / TikZ 出 PNG·SVG | `.pylibs/pymupdf`（**AGPL-3.0**） | 该条校验**跳过并如实报告**；TikZ 的 PNG/SVG 导出不可用。不静默给错结论 |
| 视觉二次转写 | 任意视觉模型 API key | 降级为仅主模型读图，如实说明 |

补齐（首次运行，或损坏时；三平台自动分派 URL）：

```powershell
python tools/fetch_tectonic.py --engine    # tectonic（约 26 MB）
python tools/fetch_tectonic.py --pymupdf   # pymupdf（约 115 MB，AGPL-3.0）
python tools/fetch_tectonic.py --cache     # TeX 包缓存（约 59 MB）
```

---

## 六、目录结构

```
dsh-mech-workbench-pro/
├── index.js              插件入口（16 个工具注册 + 技能 provider）
├── cordis.patch.yml      bundle 声明
├── lib/                  Node 侧辅助（卡片、图片、Python 调用、扩展注册层）
├── extensions/           扩展内核清单、模板（内置兼容清单 builtin.json）
├── scripts/              Python 学科内核（47 个）+ kernel_api / drawing_registry
├── tools/                TikZ 引擎、探针、校验工具
├── skills/               6 个随包技能
├── .pylibs/              离线 Python 依赖
├── symbols/              200 类 canonical 电路符号
├── assets/               知识库、模板
├── locale/               界面文案
├── test/                 自测（38 项 + 完整回归 83 项）
└── docs/                 设计文档、架构契约
```

---

## 七、常见问题

**Q：装完插件页显示「异常」怎么办？**
A：先确认 DSH ≥ 0.2.2。若是 `link:` 安装，检查 `package.json` 里有 `peerDependencies: {"@deepseek-ai/dsh-tools": "*"}`（本包已包含）。

**Q：工具调用报 `tex_engine_missing`？**
A：TikZ 引擎缺失，跑 `python tools/fetch_tectonic.py` 补齐，或调用时传 `backend:"mpl"`。

**Q：和 `dsh-mech-workbench` 冲突吗？**
A：**不冲突**。本包包名是 `dsh-mech-workbench-pro`，provider 名同步，可以共存。

**Q：怎么升级？**
A：`cd` 到克隆目录 → `git pull` → 重启 DSH。

**Q：占多少磁盘？**
A：仓库本体约 **78 MB**（源码 + 纯 Python 依赖 sympy/mpmath/schemdraw，其中 sympy 44 MB）。可选组件按需下载：tectonic ≈26 MB、pymupdf ≈115 MB、TeX 包缓存 ≈59 MB，全部拉齐后约 **280 MB**。只要核心功能（求解 / matplotlib·Pillow 出图）的话**一个都不用下**。

---

## 八、许可

本项目**源码**以 MIT 发布（见 `LICENSE`）。

随包/按需下载的第三方组件**各自遵循其原许可**，与 MIT 相互独立，详见 [`THIRD-PARTY-NOTICES.md`](THIRD-PARTY-NOTICES.md)：

- 随包：sympy / mpmath（BSD-3-Clause）、schemdraw（MIT）
- 按需下载：**pymupdf（AGPL-3.0 或 Artifex 商业许可）**、tectonic（MIT）

> pymupdf 为 AGPL-3.0，不能与 MIT 包一起分发，因此**不随仓库提供**，由
> `python tools/fetch_tectonic.py --pymupdf` 按需下载；下载后仍受 AGPL-3.0 约束。

---

**作者**：ggyqjm · **版本**：3.9.0 · **DSH 要求**：≥ 0.2.2
