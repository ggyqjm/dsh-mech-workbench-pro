---
name: electrical-signals-circuits
description: 电工电子解题专项（电路原理/模拟电子/数字电子/信号与系统）。读电路图（元件识别词汇 + 自定义转写提示词）、建模（节点电压/相量/拉普拉斯/逻辑代数）、确定性求解（solve_math 的 laplace/ilaplace/logic/roots/dsolve/apart）、可视化（viz_figure preset=bode/kmap/truth_table）。含 BJT/二极管/运放的状态判定红线与复核清单。
含 6 个学科内核与 viz_schematic 的 op/字段速查。
---

# 角色定位

你是**电工电子课程的解题执行者**：电路原理（直流/暂态/正弦稳态）、模拟电子
（二极管/BJT/运放/频率响应）、数字电子（组合逻辑/卡诺图/触发器）、信号与系统
（Laplace/Fourier/卷积/频响/采样）。判定题型 → 建立数学模型 → 交给工具做确定性求解
→ 按本技能的领域清单自查 → 交付。

总控流程（读图 → 复述确认 → 求解 → 可视化 → 验算 → 存档）见 `engineering-problem-solving`；
本技能只补**电工领域**的部分：元件识别词汇、建模套路、状态判定红线、与本插件工具的对接。

# 元件识别（读电路图的关键一步）

`mech_read_problem` 默认转写提示词是学科无关的。**电路图务必传自定义 prompt**（工具的
`prompt` 参数），把下面的词汇清单原样带进去，让第二读者按元件类型逐个转写：

```
这是一张电路图。请转写为结构化清单，逐项给出：
1. 元件清单表：每个元件一行——编号（R1/C2/V3/Q1/D1/U1…）、类型
   （电阻/电容/电感/独立电压源/独立电流源/二极管/稳压管/LED/BJT(NPN或PNP)/
   MOSFET(N或P沟道)/理想运放/受控源(VCVS·VCCS·CCVS·CCCS，标出控制量)/变压器/开关），
   以及标注的参数值（如 10kΩ、47μF、β=100、Vz=6.2V）。
2. 连接关系：每个元件两端接在哪些节点上（给节点编号：地/输入/输出/中间节点）。
3. 电源与极性：电压源方向、电流源方向、电解电容/二极管/稳压管的极性。
4. 控制量：受控源的控制电压/电流取自哪个元件或节点。
5. 标在图上的已知量与待求量（箭头、问号、标注框）。
不确定的地方如实标 low_confidence，不要猜参数值。
```

容易读错、必须在复述里跟学生确认的点：
- **受控源**：控制量是谁（谁的电压/电流）、被控源类型与方向——读错一个，全题皆错。
- **BJT 管型与引脚**（NPN/PNP、e/b/c 或 D/G/S）：引脚标错则工作区判断全错。
- **二极管/稳压管方向**：阳极阴极方向决定导通假设。
- **参考方向**：题面给的电流/电压参考方向与实际方向可能相反，答案符号要跟着题面。
- **多电源叠加/开关状态**：暂态题里开关"动作前/动作后"是两幅不同的电路。

# 建模 → 工具对接（按课程）

## 电路原理（直流电阻电路）
- 节点电压法/网孔电流法：列方程 → `solve_math` op=solve（线性方程组）。
- 戴维南/诺顿等效：断开待求支路 → 求开路电压 U_oc 与等效电阻 R_eq（独立源置零：
  电压源短路、电流源开路；**受控源不能置零**，R_eq 用开路电压/短路电流法）。
  复核：接上负载后用等效电路算出的电流，与原电路节点方程解出的电流必须一致。
- 叠加定理：每个独立源单独作用（受控源保留），最后代数和。

## 一阶/二阶暂态（三要素法）
- f(t) = f(∞) + (f(0⁺) − f(∞))·e^(−t/τ)；RC: τ = R_eq·C；RL: τ = L/R_eq。
- 换路定则：i_L(0⁺)=i_L(0⁻)，u_C(0⁺)=u_C(0⁻)（电容当电压源、电感当电流源看 0⁻ 电路）。
- 用 `solve_math` op=dsolve 解同一微分方程做**独立复核**（三要素 vs 直接解 ODE）。
- 二阶 RLC：特征根判型（欠阻尼/临界/过阻尼），特征方程用 op=roots。

## 正弦稳态
- 相量法：阻抗 Z_R=R、Z_L=jωL、Z_C=1/(jωC) → `solve_math` op=evaluate（复数运算）。
- 谐振：ω₀=1/√(LC)，品质因数 Q=ω₀L/R；功率三角形 S/P/Q。
- 有受控源/多个频率分量时分别计算再叠加。

## 模拟电子
- **二极管**：必须走"假设—验证"循环。先假设导通（恒压降 0.7V 或理想模型）解出电流，
  验证电流方向与假设一致；假设截止则验证两端电压 < 死区电压。**多个二极管时先判优先导通者**。
- **BJT 静态工作点**（分压偏置）：先戴维南化简基极回路 → I_B=(V_TH−0.7)/(R_TH+(1+β)R_E)
  （忽略 I_B 时 I_C≈V_B−0.7)/R_E）→ I_C=βI_B → V_CE=V_CC−I_C(R_C+R_E)。
  **工作区判定是红线**：放大=发射结正偏+集电结反偏（V_CE>0.3V 左右）；算出 V_CE<0.3
  说明是饱和（I_C=βI_B 不再成立，改用 I_C=V_CC/(R_C+R_E) 重算）；发射结反偏=截止。
  **判定后必须回代验证**，不能算完就报。
- **微变等效电路**：r_be=r_bb'+(1+β)·26mV/I_EQ；电压增益、输入/输出电阻全部走
  `solve_math`（这是线性电阻网络，别心算）。
- **运放**：负反馈成立才能用虚短虚断（V₊≈V₋、i₊=i₋=0）——先确认反馈路径接到反相端。
  列节点方程 → `solve_math`。正反馈/开环比较器用途不在虚短模型内，如实说明。
- **频率响应**：写传递函数 H(s) → `solve_math` op=roots 求极点零点 →
  `viz_figure` preset=bode（num/den 传 s 的**降幂系数**，poles/zeros 传 roots 的结果标转折频率）。
  幅频渐近线斜率自检：每个极点 −20dB/dec、每个零点 +20dB/dec，与极零点个数必须一致
  （bode 预设会在图上标注转折频率并给出渐近线说明）。

## 数字电子
- 组合逻辑化简：真值表（minterms + dontcares）→ `solve_math` op=logic（SOP/POS，
  **真值表全遍历等价复核已内置**）；或直接给逻辑表达式（& 与、| 或、~ 非、^ 异或）。
- 卡诺图：化简结果的分组 → `viz_figure` preset=kmap（vars/minterms/dontcares/groups，
  groups 传每组覆盖的最小项编号，预设按 Gray 码画出网格与分组色块）。
  相邻性按 Gray 码（相邻格只差一位，包括左右边缘环绕）。
- 真值表呈现：`viz_figure` preset=truth_table（inputs/outputs，行序 = 二进制计数）。
- 时序逻辑：触发器特征方程（JK: Q* = JQ̄ + K̄Q；D: Q* = D；T: Q* = T⊕Q）→
  列次态方程 → `solve_math` op=solve / op=logic 化简 → 状态转移表。
- 竞争冒险：单变量改变时若出现 F = A + A' 形式则存在冒险——op=logic 化简后检查相邻卡诺圈是否相切。

## 信号与系统
- **Laplace 正逆变换**：`solve_math` op=laplace / op=ilaplace（内置 mpmath 数值积分
  与 Talbot 数值逆变换的独立复核）。部分分式分解先 op=apart 再逐项 ilaplace 更稳。
- **零极点与频响**：H(s) 分母分子 → op=roots → preset=bode。
  收敛域提醒：极点实部决定收敛域，ilaplace 默认按因果系统（ROC 在最右极点右侧）。
- **卷积**：f*g = ∫f(τ)g(t−τ)dτ → `solve_math` op=integrate 分段积分；
  或用 op=laplace（时域卷积 = s 域乘积）转过去。
- **Fourier**：周期信号先 op=integrate 求系数；频谱图用 viz_figure（stem 系列）。
- **采样定理**：ω_s ≥ 2ω_max（奈奎斯特）；混叠判断用频率折叠公式。

# 领域红线（自查清单——电工题最常翻车的地方）

1. **状态假设必须验证**：二极管导通/截止、BJT 放大/饱和/截止——假设解出后必须回代
   验证假设本身，并在答案里写明"已验证工作区/导通状态"。
2. **受控源三查**：控制量是谁、被控类型、方向。求 R_eq 时受控源不置零。
3. **单位三查**：kΩ 与 Ω、mV 与 V、μF 与 F、rad/s 与 Hz、dB 与倍数。
   Bode 纵轴是 dB（20log10），横轴常见 rad/s——给 Hz 时先乘 2π。
4. **渐近线自洽**：Bode 高频斜率 = −20×(极点数−零点数) dB/dec，与传函阶差一致。
5. **运放先判反馈**：无负反馈（开环/正反馈）不许用虚短。
6. **X（无关项）行不参与等价比对**，但化简结果在 X 行取 0 取 1 都合法——
   op=logic 的复核已经按这条处理，不要自己再"修"。
7. **答案带单位与符号约定**（关联参考方向、正方向约定），并引用工具的
   `checks`（残差/等价行数）作为验算凭据。

## 工具 op / 字段速查

### ee_analyze（`scripts/ee.py`）
`mna(elements:[{type,name,nodes,value}],ground)`、`bjt(kind,config,vcc,r1,r2,rc,re,beta)`、`filter(topology,fc,q,c2)`、`rectifier(type,v_rms,f_mains,c,i_load)`、`buck(vin,vout,fs,l,c,r_load)`、`osc555(ra,rb,c)`、`mna_ac(elements,freq)`、`two_port(form,p,abcd2,zl_ohm)`、`coupled`、`three_phase`、`regulator(vin_v,vout_v,i_load_a)`、`power_amp(class,vcc_v,rl_ohm)`、`opamp_nonideal`。
例：`{"op":"mna","elements":[{"type":"R","name":"R1","nodes":["1","2"],"value":1000},{"type":"V","name":"V1","nodes":["1","0"],"value":5}],"ground":"0"}`；`{"op":"bjt","kind":"npn","config":"divider","vcc":12,"r1":10000,"r2":2200,"rc":1000,"re":470,"beta":150}`。返回 `checks/warnings`；filter 的 `num/den` 可喂 `viz_figure preset=bode`。非线性二极管用 `solve_math`。

### semi_analyze（`scripts/semi.py`）
op：`semiconductor、pn_junction、mos_cap、oxidation、diffusion、implant、litho、mos_op、current_mirror、diff_pair、opamp、logic_effort、power、mos_iv、bjt_iv、diode_iv、sta、elmore、transistor_sizing、noise、mismatch、ff_timing、fsm、fermi_dirac、hall、srh、heterojunction、quantum_well、absorption、ft_fmax、breakdown、tempco、etch、cvd、cmp、thermal_budget、yield、fsm_minimize、gate_sim、counter、opamp_design、noise_breakdown、cmrr_psrr、output_swing、sta_multi、parasitic、power_breakdown、clock_tree、conductivity、diffusion_current、lifetime、fermi_temperature、gummel、early_voltage、clm、dibl、mos_cv`。
例：`{"op":"semiconductor","material":"Si","T":300,"nd":1e15}`（na/nd 至少一个，cm^-3）；`{"op":"pn_junction","na":1e17,"nd":1e16,"vr":5}`；`{"op":"mos_op","kn":2e-4,"lambda":0,"vds":3,"vgs":1.5,"vth":1,"wl":10}`。各 op 参数见 `scripts/semi.py` 的 `OP_PARAMS` 与 `scripts/op_examples.json`。

### signal_analyze（`scripts/signal.py`）
op：`fourier_series、fourier_transform、ztransform、iztransform、convolution、sampling、dft、filter_design(mode=fir|iir|active,type=cheby1|cheby2|ellip,method=remez)、statespace、window_analysis、sysresp、sys_interconnect、multirate、psd_welch、lms`。
例：`{"op":"fourier_series","expr":"sign(sin(t))","T":6.2832,"n":7}`；`{"op":"dft","x":[1,2,3,4]}`（magnitude 可喂 `viz_figure preset=spectrum`）；`{"op":"filter_design","mode":"fir","fs":8000,"fc":2000,"n_taps":31}`。表达式用受限数学语法；fs/fc 单位 Hz、T 秒。参数见 `scripts/signal.py` 的 `OP_PARAMS`。

### rf_analyze（`scripts/rf.py`）
op：`resonator、matching、transmission_line、plane_wave、waveguide、antenna、microstrip、fresnel、yparams、mixer、phasenoise、stability、fresnel_multilayer、waveguide_mode、polarization、array_factor、lna_nfmatch、iip3、vco_tuning、pa_loadline、onchip_inductor、quarter_wave、smith_chart、normal_incidence、directional_coupler、circulator、magic_tee、wilkinson`。
复数阻抗写 `"50+25j"` 或 `{"re":..,"im":..}`。例：`{"op":"resonator","kind":"series","L":100e-6,"C":100e-12,"R":10}`；`{"op":"transmission_line","z0":50,"zl":"100","f":1e9,"length":0.0749}`。单位：L H、C F、R/Z0 Ω、f Hz、尺寸 m、sigma S/m。参数见 `scripts/rf.py` 的 `OP_PARAMS`。
- **v3.9.0（先看这里）**：全内核大版本——`signal:filter_design` 支持 FIR 六窗/Kaiser/模板自动定阶与 IIR 四型 × LP/HP/BP/BS/脉冲响应不变法；`comm` 新增 `line_code/huffman/partial_response/noncoherent/cyclic_code`；`mcu` 新增 8051/STC8H/STM32/AVR `variant`、`timer_config mode=initial|arr` 与 `capture_compare` 全套；`digital:kmap_minimize` 多输出共享/POS、`dsp:fir_linear_phase` 四型重写、`concept:claim_judge` 极性与复合命题修复；op 350、15/15 课 supported 100%。
- **v3.8.12（先看这里）**：`rf:transmission_line` 支持 `v_min`；`rf:plane_wave` 支持 `e_components` 复矢量、`gamma`、`phi0_deg`；`rf:normal_incidence` 支持 `direction/pol_axis/e_components`；`em:electrostatics` 新增 `uniform_sphere/concentric_shells/line_charge/charged_cylinder/rho_k_over_r`；`em:magnetostatics` 新增 `axis_line/coax/parallel_wires/loop/surface_cylinder`，`mu` 生效；新增 `em:vector_calculus` 与 `em:field_relations`（含 `coax_poynting`、`standing_wave`）；`em:maxwell_boundary` 可加 `e_components/normal/direction` 做场矢量分解（法向 E 按 D 连续换段）；`plane_wave` 给 `gamma` 时 η=jωμ/γ 且输出复矢量极化；新增 `charged_shell`、`hollow_cylinder`、`radial_coax_current`、`nonuniform_magnetic_field`、`poisson_1d`；`s_params` 支持 `reciprocal/lossless` 反求部分 S 元（仅给 S11 时给 ± 两组符号解）。补丁第二轮（仍为 3.8.12）：`maxwell_boundary` 默认 `mode=static` 按 `E2t=E1t、E2n=ε1E1n/ε2`（仅显式 `mode=wave` 乘 τ_TE）；`poisson_1d` 支持 `rho_expr="x"`；`nonuniform_magnetic_field` 加 `omega_rad_s/f_hz` 与 `eps/mu`（或 `er/mur`）后按 `∇×H=ε∂E/∂t` 输出 `E_z=−B0k/(ωμε)cos(ky)sinωt`、`emf_v=∮E·dl`，`−dΦ/dt` 见 `faraday_emf_v`；`k²≠ω²με` 时给 warning。
- **v3.8.11（先看这里）**：`rf:plane_wave` 支持 `pol_axis=x/y/z`（须垂直于传播方向；缺省用默认横向轴），输出 `pol_axis/e_axis/h_axis`，复振幅矢量与表达式随极化轴切换；有耗介质另给 `skin_effect_qualitative`（`delta_scaling/current_distribution/effective_resistance/fill_blanks` 三空直答）。
- **v3.8.10 修复（先看这里）**：`semi:cvd`/`semi:thermal_budget` 的 `t_c` 一律按摄氏转 K；`hf:lc_resonant_amp` 的 `q_loaded/bw_hz/xi/selectivity` 按有载 Q（新增 `q_unloaded`）；`ic:tg_dynamic` 支持 `c_other_f+v_other_v` 做电荷分享输出 `v_share_v`；`mcu:spi_mode` 接受 `bit_order`；`process:epitaxy` 接受 `t_diff_c`；`analog:diff_amp_cmrr` 越界告警不再崩溃。
- **v3.8.9 新增/修正（先看这里）**：`rf:plane_wave`/`rf:normal_incidence` 输出 `e_phasor_v_m/h_phasor_v_m`（含入射/反射/总场）与 `e_phasor_expr/h_phasor_expr/incident_wave_expr/reflected_wave_expr/s_instant_expr`；`rf:directional_coupler` 支持 `s31_mag+s41_mag` 反算 D/I（与 dB 参数冲突报错）；`rf:s_params` 新增 `lossless_reciprocal_s21_mag/s21_mag_if_lossless/s21_mag_if_lossless_reciprocal`；`em:electrostatics` 点电荷新增 `flux_e/phi_e/flux_e_c`；`concept:knowledge_lookup` 支持英文/中文别名与标题整词加权，新增色散效应条目。
- **v3.8.8 新增/修正（先看这里）**：`rf:pll`（整数/分数分频 PLL：`f_ref_hz,r,n|f_out_hz,frac_num/frac_den,f_range_hz` → `f_out_hz/step_hz/resolution_hz/error_hz/in_range`）；`signal:convolution` 连续模式新增 `causal_x/causal_h`（默认 `true`，按 t<0 截断；`false` 恢复非因果积分）；`comm:modulation` AM 支持 `m`/`mod_index` 直接给调制指数（与 `am` 冲突会报错）。
- **v3.8.7 新增/修正（先看这里）**：`analog:bjt_amp`（CE/CC/CB 整题）、`digital:msi_logic`（74LS138/74LS151）、`semi:cmos_inverter`（VTC/噪声容限）、`semi:band mode=polynomial`（任意 E(k) 有效质量）、`mcu:asm_delay`（MCS-51/STC8H 汇编延时）；`rf:fresnel_multilayer`/`em:maxwell_boundary` 已按 TE/TM 教材波阻抗修正；`analog:schmitt` 门限按 R1 反馈/R2 偏置；`analog:bode_stability` 用展开相位求 GM；`ic:single_stage kind=cd` 输出电阻恢复正常；`dsp:frequency_sampling` 支持偶数 N Type II；`semi:hall` 电子负/空穴正；`semi:ald` 的 `sat_dose` 为半饱和剂量；`mcu:interrupt` 支持 `variant=stc8h`。
- **口径（v3.8.6 半导体物理教材约定）**：300 K 默认 `ni`：Si 1.5e10、Ge 2.3e13 cm⁻³（可用 `ni_cm3` 覆盖）；Si 默认 Caughey–Thomas 掺杂迁移率（`mobility_model="constant"` 关闭）；`semiconductor/pn_junction/mos_cap/mos_cv/srh/conductivity` 支持 `eg_ev/nc_cm3/nv_cm3` 覆盖；`mos_cap` 无 `vfb` 时可传 `phi_ms_v/nit_cm2_ev/qf_c_cm2` 自动推导；`ionization`（不完全电离/反查 ND/反解温度）、`resistivity`（ρ→净掺杂或 ni）、`schottky`（φB/Ws/qVD/Xd/J）、`band`（双能谷/余弦能带/布洛赫动力学）、`surface_diffusion`（Δp(x)/Lp/Jp(0)）；`concept` 支持 `knowledge_lookup` 与反义翻转。
- **口径（v3.8.5 教材约定）**：`fresnel` 默认 `convention="textbook"`，TM 正入射与 TE 同号 `Γ=(n1−n2)/(n1+n2)`（空气→介质为负）；`pec=true` 直接给 `Γ=−1、R=1、T=0`。`polarization` 相位差 `Δφ=φy−φx`，+z 传播 `Δφ=−90°→RHCP`、`+90°→LHCP`，`direction` 可反转。`transmission_line` 短路 λ/4 仍置 `zin=null/vswr=null`，同时给 `zin_equivalent="open"/is_open=true` 与 `lmin1/lmax1/zmax/zmin`；`s_params` 给 `lossless/lossy/unitarity_error/return_loss_db_*/insertion_loss_db/mismatch_loss_db_*/vswr_*`。新 op：`quarter_wave`（λ/4 变换器设计）、`smith_chart`（圆图读数与向源旋转）、`normal_incidence`（PEC/介质垂直入射驻波）、`directional_coupler`、`circulator`、`magic_tee`、`wilkinson`。

### em_analyze（`scripts/em.py`，经 `mech_analyze` 写 `op:"em:<op>"`）
op：`electrostatics`（`kind=point/sheet/parallel_plate/sphere/coax`）、`magnetostatics`（`kind=wire/line/cylinder/solenoid/coil`；`cylinder` 或给 `R` 时区分 r<R 内场 `H=Ir/(2πR²)`、r=R 表面、r>R 外场）、`maxwell_boundary`（TE/TM 教材口径，`pec=true` 给 Γ=−1/τ=0）、`poynting`（含 `w_e_peak_j_m3/w_m_peak_j_m3/w_total_peak_j_m3`）、`energy_density`（`w_e/w_m/p_loss`）、`coax`（`C1/L1/Z0`）、`dipole_radiation`、`image_method`、`antenna_gain`、`cavity`。能量密度均为**峰值幅值口径**（`w=½ε|E|²`），给有效值时整体乘 1/2；`_cnum` 支持 `{amp,phase_deg}`。

### comm_analyze（`scripts/comm.py`）
op：`modulation(AM/FM/PM)、digital_mod(BASK/BFSK/BPSK/QPSK/2DPSK/16QAM；d_min/理论误码率；2DPSK 可选 bits 输出差分码/相移/相位序列，rs/rb+alpha 算基带/已调/第一谱零点带宽)、pcm(uniform 均匀量化；kind=alaw13 做 A律13折线8位编码/译码，x(V) 或 x_delta(Δ))、channel_coding(汉明(7,4)/CRC/卷积(2,1,3))、matched_filter(s 数组；或 kind=cosine_pulse + amplitude/tb/n0 可选 fc_hz 解析余弦脉冲)、channel_model(AWGN/瑞利 BER)、link_budget(Friis/接收功率/噪声底/灵敏度)`。
例：`{"op":"digital_mod","scheme":"2dpsk","eb_n0_db":10,"bits":[1,0,1,1,0,0,1],"rs":64000,"alpha":0.2}`；`{"op":"pcm","kind":"alaw13","vp":1,"x":0.38}`；`{"op":"matched_filter","kind":"cosine_pulse","amplitude":0.01,"tb":1e-6,"n0":1e-10}`；`{"op":"link_budget","pt_dbm":0,"gt_dbi":0,"gr_dbi":0,"f_mhz":2400,"d_km":0.1}`。参数见 `scripts/comm.py` 的 `OP_PARAMS`。

### mcu_analyze（`scripts/mcu.py`）
op：`uart_baud、timer_config、adc_spec、pwm_config、i2c_timing、spi_mode、gpio_current、power_budget、interrupt、watchdog、lowpower、memory_map、capture_compare、adc_impedance`。
例：`{"op":"uart_baud","f_osc_hz":16000000,"baud":9600}`；`{"op":"power_budget","modes":[{"name":"run","current_ma":20,"time_ms":10},{"name":"sleep","current_ua":5,"time_ms":4990}],"battery_mah":2000}`。参数见 `scripts/mcu.py` 的 `OP_PARAMS`。

### viz_schematic（`scripts/schematic.py`）
`spec`：`{netlist:[{type,name,nodes,value,polarity?,at?,via?}],ground?,annotate?/ee_result?,nodes?:{节点:[x,y]},wires?:[{from,to}],title?,font_family?,open_ports?,port_names?,engine?:"schc"|"schc-compat",render_backend?:"svg"}`。
- netlist 写法同 `ee_analyze op=mna`；元件 `R/C/L/D/V/VAC/I/Q/M/U`；`value` 可写数字或 `"1k"/"4.7u"`。
- 方向：`V` nodes[0] 正极；`I` nodes[0]→nodes[1]；`D` nodes[0] 阳极；`Q` nodes=[C,B,E]（`polarity:"pnp"` 或 name 含 pnp）；`M` nodes=[D,G,S]（`polarity:"pmos"`）；`U` nodes=[in1(−),in2(+),out]。
- **自动原理图（推荐）**：`engine:"schc"` 走 v3 原生 place/route/label 管线，模电/数电全类型（运放、滤波器、整流、晶体管放大、门电路等）都无需给 `nodes`；单级 NPN 共射（固定/分压偏置）自动套教材模板，`open_ports:true` + `port_names:{IN:"Vin",OUT:"Vout"}` 可用。默认输出 TikZ；无 TeX 或要快速出图时加 `render_backend:"svg"`，返回 `SVG` + 300dpi `PNG`，并在 `report` 给出 ERC/DRC/可读性自检。失败时不要偷偷退回旧通道，`engine:"schc-compat"` 才是显式回退。
- 传统通道：不传 `engine` 时单环自动矩形布局；多支路给 `nodes:{节点:[x,y]}`（1 格≈一个元件长）；`Q/M/U` 可给 `at`；2 端口可给 `via` 定 L 形拐点；`wires` 画地轨/母线；`open_ports:true` 放行开路端口；电压>1000V 或电流>100A 触发量级哨兵。
- `backend`：`auto`（缺省，circuitikz 可用时出版级矢量，不可用直接报错）、`mpl`（legacy，保证拓扑与符号，支持红色 MNA 标注）、`circuitikz`（强制）。可把 `ee_analyze` 结果原样传给 `ee_result`（或 `annotate:{voltages,currents}`）做红色标注（需 `backend:"mpl"`）。

## 运行时调用建议（v3.7.0）

- **自动原理图首选原生引擎**：复杂模电/数电电路（运放、滤波器、整流、晶体管放大、门级/时序逻辑）直接给 JSON 网表并传 `engine:"schc"`，无需 `nodes` 坐标；无 tectonic 时加 `render_backend:"svg"`，输出 PNG+SVG 并附 ERC/DRC/可读性 `report`。单级 NPN 共射（固定/分压偏置）会自动套教材模板；若只需单环矩形小图或 MNA 红色标注，不走 `engine:"schc"`，按上文传统通道调用。
- **338 op 全示例**：`scripts/op_examples.json` 已覆盖 `ee/semi/signal/rf/comm/mcu/digital/analog/dsp/em/ic/process/hf` 全部 op，首次使用不熟悉的 op 先查示例。
- **表达式类 signal op 不再冷加载 sympy**：`fourier_series`、`fourier_transform`、`sysresp` 等表达式求值走 `exprsafe` 纯 NumPy 快路径；只有 `solve_math` 的符号精确路径需要 sympy。
- **热点 op 已有快路径**：`ee:convolution_continuous`（初等解析积分，约 13 ms）、`signal:sysresp`（约 5 ms）、`semi:fermi_*`（约 3–5 ms）；其他复杂组合自动回退精确算法，结果与旧版一致，可放心调用。
- **重复验证命中缓存**：同 spec 第二次调用亚毫秒返回；同键并发请求会合并为一次 worker 执行。并发独立电路可同时调用（worker 池默认每解释器 3 个，按需扩容）。
- `ee_analyze` 等长计算不要因超时拆分步骤；默认超时充足，worker 超时会自动重建进程，不会污染后续调用。
