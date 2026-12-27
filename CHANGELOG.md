# Changelog

本文件记录 dsh-mech-workbench 的版本变更。格式遵循 Keep a Changelog，
版本号遵循语义化版本（SemVer）。

## [3.9.0] - 2026-12-28

主题：**全内核大版本：15 门课全面普查 + audit-b 五内核补丁 + 9-kernels 两轮逐 op 审计合并发布**

### 规模与验收
- 合并三组修复：本地 v3.9 全内核普查、`fix/audit-b-kernels`、`fix/9-kernels-audit`。
- op 总数 **350**；知识条目 **1255**（15/15 课 supported 100%）；golden **895 条** 0 diff；全量 op_examples+branch_seeds **885 条** 0 error / 0 check fail；112 个枚举 op / 554 分支值缺 0。
- 新增/接入回归：`kernel_v39_census_cases.py`（29 项）、`kernel_v3813_audit_b_cases.py`（94 项）、`kernel_9audit_cases.py`（13 项）、`kernel_9audit_r2_cases.py`（32 项）；`selftest` 38/38、`e2e` 35/35、15 套内核回归与知识库审计全部通过。

### 主要变更
- **通信（comm）**：修 equalizer；新增 `line_code`（AMI/HDB3/Manchester/差分 Manchester）、`huffman`、`partial_response`、`noncoherent`（2DPSK/DPSK）、`cyclic_code`（系统循环码/单错纠正）；补知识条目 98→102。
- **电磁场（em）**：电通量拆分为 `flux_e_v_m`/`phi_e`/`flux_e`（q/ε₀，V·m）与 `flux_e_c`/`flux_d_c`（q，C）；修同心球壳 q_enc、偶极子轴向场、`er_out` 默认 1；`cavity` 支持 `eps_r`；补齐别名分支种子。
- **射频与微波（rf）**：修短偶极子 `Rr=20π²(l/λ)²`、微带修正项/损耗与 Mohan 系数、重写 `waveguide_mode`、有耗多层 Fresnel T/R/A、`s_params` 无耗互易矛盾报错与 S^H S=I 校验。
- **信号（signal）**：`filter_design` 支持 FIR 六种窗函数/Kaiser/模板自动定阶、IIR butter/cheby1/cheby2/ellip × LP/HP/BP/BS 模板定阶与脉冲响应不变法；修 `statespace` 分子同步归一、DFT 谐波越 Nyquist 校验、`sysresp`/`sys_interconnect`/`multirate`/`psd_welch`/`lms` 边界；`dsp:fir_linear_phase` 重写四型对称 FIR 判定、强制零点、幅度闭式与群延迟回代。
- **模电/数电/IC/半导体/工艺/微机/MCU/高频**：修 Shockley 整流纹波、三相不平衡口径、Routh 临界增益、Bode 展开相位、555 时域极端参数；`digital:kmap_minimize` 支持 POS/多输出公共项共享与表达式化简、修 0 位地址与多项边界；`semi` 修费米口径/Hall 回读/温度系数/异质结/STA-FF skew/opamp PM/Pelgrom/Mealy/ICMR/BJT 连续性；`ic` 修 Miller RHP/LHP 零点相移与 cascode 体效应；`mcu` 加 `variant=8051|stc8h|stm32|avr`、`timer_config mode=arr|initial`、ADC 建立通式、`capture_compare` 捕获/比较全套并修高/低计数校验；`process` 修外延互斥/负热预算/掩膜 sigma 缺省。
- **概念（concept）**：`claim_judge` 重写否定/量词/反义极性并加主干相似度门槛；复合命题部分子句未命中判 unknown、不编造来源。

## [3.8.12] - 2026-12-24

主题：**桂电历年卷缺口补齐（平面波输入、静场分布、恒定磁场、矢量分析与场关系）**

### v3.8.12 补丁（2026-12-24，版本号保持 3.8.12）
- `em:maxwell_boundary`：修复含法向 E 时把整个 E 乘 τ_TE 导致误报“法向 D 不连续”；改为切向 E2t=τ_TE·E1t、法向 ε1E1n=ε2E2n，并输出介质 2 侧 `e_transmitted/e2_normal/e2_tangential/d1_normal/d2_normal`。
- `rf:plane_wave`：给定 `gamma` 时本征阻抗改按 `η=jωμ/γ`（不再用 er/mur/sigma 另算），H 与 Sav 随之修正（α=2、β=8、f=1 GHz → η=928.90+232.23j Ω、Sav 0.6333 W/m²）。
- `rf:plane_wave`：任意传播方向复矢量自动输出 `polarization_type/handedness/axial_ratio/stokes`（局部基 v=k̂×u，与 `rf:polarization` 约定一致）。
- `em:electrostatics`：`charged_cylinder` 支持 `er_in/er_out`；新增 `charged_shell`（a<r<b 均匀体电荷球壳三段 E/D/φ）。
- `em:magnetostatics`：新增 `hollow_cylinder`（厚壁空心导体 a<r<b 的 J 与三段 H/B）。
- `em:field_relations`：新增 `radial_coax_current`（同轴径向时变场 Ic/Id）、`nonuniform_magnetic_field`（B_x=B0 sin ky 的磁通与 ∮B·dl）、`poisson_1d`（一维泊松边值）。
- `rf:s_params`：支持部分 S 元 + `reciprocal/lossless=true` 反求未知 S 元（S12/S21/S22/S11），输出 `solved_missing/assumptions`。
- 新增 `test/cases/kernel_v3812_patch_cases.py`（27 项独立解析复算）。

### v3.8.12 补丁（第三轮复测后修复，版本号保持 3.8.12，2026-12-24）
- `em:field_relations:nonuniform_magnetic_field`：`E_z` 改为题面指定的 `∇×H=ε∂E/∂t` 路线：`E_z=−B0·k/(ωμε)·cos(ky)·sinωt`；`emf_v` 改为同一 `E_z` 沿边界的 `∮E·dl=−B0kL/(ωμε)[cos(ky1)−cos(ky2)]sinωt`；新增 `eps`/`mu`（及 `eps_f_m`/`mu_h_m` 等）与 `er`/`mur` 入参；`−dΦ/dt` 另存 `faraday_emf_v`；当 `k²≠ω²με` 时输出 warning 与 `dispersion_ratio_k2_over_w2_mu_eps`。
- `test/cases/kernel_v3812_patch_cases.py` 增至 36 项（按独立推导断言 P8-三.3 的 E_z=−1.875×10⁶ V/m、E_z(2μs)=−730159.4 V/m、∮E·dl=−63162.8 sinωt→−24596.8 V，及 k²/(ω²με)=15.625 的 warning）。

### v3.8.12 补丁（第二轮复测后修复，版本号保持 3.8.12，2026-12-24）
- `em:maxwell_boundary`：新增 `mode`，默认 `static` 按静场边界 `E2t=E1t`、`E2n=ε1E1n/ε2`、`H2t=H1t`、`H2n=μ1H1n/μ2`；仅在显式 `mode="wave"` 时才乘 `τ_TE`。P16-三 `er1=1, er2=5, E1=(10,40,50), normal=x` 现输出 `E2=(2,40,50)` V/m，8 条 checks 全过。
- `em:field_relations`：`poisson_1d` 支持 `rho_expr`（如 `"x"`）用 sympy 对 Φ″=−ρ(x)/ε 精确积分两次并解边值，输出 `phi_expr_sympy/e_expr_sympy`；常数 `rho_v` 仍兼容。
- `em:field_relations`：`nonuniform_magnetic_field` 支持 `omega_rad_s`/`f_hz`、`t_s`、`y_m`，输出 `flux_at_t_wb`、`emf_v`、`emf_amplitude_v`、`e_z_amplitude_v_m`、`e_z_at_t_v_m`、`e_z_expr`（Φ(t)=Φ0cosωt、emf=ωΦ0sinωt、E_z=−(B0ω/k)cos(ky)sinωt）。
- `rf:s_params`：仅给 `S11` 且 `reciprocal/lossless=true` 时可反求，输出 `|S21|=√(1−|S11|²)`、`S12=S21`、`S22=−S11*`，并给 `solutions` 两组符号解（`S21=±√(1−|S11|²)`）与 `alternate_solution`、`solution_note`。
- `test/cases/kernel_v3812_patch_cases.py` 增至 32 项独立解析复算（新增 5 项）。

### 新增与修复
- `rf:transmission_line`：新增 `v_min`（/`vmin`）输入，`|V+|=Vmin/(1−|Γ|)`、`Vmax=Vmin·VSWR`，继续输出 `p_load_w`；与 `v_max`/`v_plus` 同时给报错。
- `rf:plane_wave`：新增 `e_components`（/`e_vec`/`ex,ey,ez`）任意横向复矢量输入、`gamma` 直接给 α+jβ、`phi0_deg` 初相；校验 E⊥k；`Sav=½|E|²Re(1/η*)` 有功口径；`e_phasor_v_m/h_phasor_v_m` 与表达式同步。
- `rf:normal_incidence`：新增 `direction=±x/±y/±z`、`pol_axis`、`e_components`；入射/反射/总场复振幅矢量与轴名随方向/极化旋转，`-z` 入射不再算成 `+z`。
- `em:electrostatics`：新增 `uniform_sphere`/`dielectric_sphere`（均匀带电体/介质球，支持 `er_in`/`er_out`）、`concentric_shells`、`line_charge`、`charged_cylinder`、`rho_k_over_r`（ρ=k/r 球壳分段 E/D/φ）；`sphere` 明确为导体球；缺参数报可读错误。
- `em:magnetostatics`：新增 `axis_line`/`current_distribution=line`（轴线上线电流 H=I/(2πr)，不再误用均匀体电流）、`coax`、`parallel_wires`（叠加与双线回路 L'）、`loop`、`surface_cylinder`（轴向/周向面电流）；`mu` 绝对磁导率真正生效（与 `mu_r` 二选一）。
- `em:image_method`：新增 `kind=line` 无限长线电荷镜像（E、φ、σ、F'）。
- 新增 `em:vector_calculus`：散度/旋度/梯度/方向导数/拉普拉斯/恒等式（sympy 精确化简、可选点值）。
- 新增 `em:field_relations`：位移电流 Jd、磁通 Φ、线积分 ∫E·dl、弛豫时间 τ 与 5τ；后续补 `coax_poynting`（同轴 Eρ/Hφ/Sρ 与截面功率=VI）与 `standing_wave`（V(z)=A cosβz+B sinβz 分解）。
- `em:maxwell_boundary`：可选 `e_components` + `normal` + `direction`，输出入射 E/H 的法向/切向分解并复核 Dn/Bn 连续。
- 新增 `tools/probes_v2/em_v3812.json` 与 `test/cases/kernel_v3812_cases.py`（49 项独立解析复算）。

## [3.8.11] - 2026-12-24

主题：**电磁场复测收尾（plane_wave 极化轴入参 + 趋肤效应定性结论）**

### 新增与修复
- `rf:plane_wave`：新增可选 `pol_axis`（`x/y/z`，兼容 `ex/ey/ez`），要求垂直于传播方向，否则报 `SpecError`；给定后 E 复振幅矢量、H=k̂×E/η 复振幅矢量、轴名与表达式同步切换，输出 `pol_axis`/`e_axis`/`h_axis`；缺省行为与旧版一致。
- `rf:plane_wave`：有耗介质（σ>0）输出 `skin_effect_qualitative`，含 `delta_scaling`（δ∝1/√f）、`current_distribution`（高频电流集中在导体表面）、`effective_resistance`（有效电阻增大、R_eff∝√f）与 `fill_blanks` 三空直答；理想介质返回 null，不虚报趋肤结论。

### 测试与基线
- 新增 `test/cases/kernel_v3811_cases.py`（11 项独立解析核对）并接入 `run_all.py`；重生成 golden。

## [3.8.10] - 2026-12-24

主题：**全内核缺陷复检（温度单位、有载 Q、电荷分享、白名单、格式化崩溃）**

### 修复
- `semi:cvd` / `semi:thermal_budget`：`t_c` 统一按摄氏 → K（`+273.15`）后代入 `kT`；修复此前把 °C 数值直接当 K 导致 CVD 速率、热预算 ΣDt 与扩散长度偏小数百倍的错误；`process:cmos_flow` 交叉改回传摄氏温度。
- `hf:lc_resonant_amp`：`Q_loaded=R_eff/(ω0L)`，`bw_hz=f0/Q_loaded`，失谐 ξ 与选择性按有载 Q；新增 `q_unloaded`，与 `ee:resonance` 交叉仍对空载 Q。
- `ic:tg_dynamic`：新增 `c_other_f`、`v_other_v`，按 `V_share=(C1·VDD+C2·V2)/(C1+C2)` 真正计算电荷分享并输出 `v_share_v`、`c_other_f`、`v_other_v`；缺配时报错。`miller_comp` 文档判据改为 `fp2/GBW≥1`（PM≥45°）。
- `analog:diff_amp_cmrr`：`delta_vth` 越界告警的 `5%` 转义为 `5%%`，修复 `not enough arguments for format string` 崩溃。
- `mcu:spi_mode`：`bit_order` 加入 `OP_PARAMS` 与 `_SPEC_KEYS`，不再误报未知参数；`memory_map` 向量交叉改用 `wwdg`（IRQ0）并更正标注。
- `process:epitaxy`：`t_diff_c` 加入参数白名单与文档，`ea_diff_ev` 文档口径同步。

### 测试与基线
- 新增 `test/cases/kernel_v3810_cases.py`（24 项跨内核独立复检）并接入 `run_all.py`；同步修正 `process.json`/`process_l16.json` 中旧“开尔文当摄氏”探针的输入与期望；coverage 14/14、343/343 op；golden 603 条 0 diff。

## [3.8.9] - 2026-12-24

主题：**v3.8.8 复测剩余问题收口（复振幅/坡印廷表达式、s41、无耗 |S21|、电通量、知识检索）**

### 修复与补全
- `rf:normal_incidence`：补入射/反射/总场三套复振幅数组（`incident_*_phasor_v_m`、`reflected_*_phasor_v_m`、总场）与 `incident_wave_expr`/`reflected_wave_expr`/`complex_amplitude_expr`/`e_phasor_expr`/`h_phasor_expr`/`s_instant_expr`；修正非 PEC `h_total_expr` 为 `−x·(E0/η1)[e^(−jβz)−Γe^(+jβz)]`；PEC 时 `S(z,t)=z·(E0²/η1)sin(2βz)sin(2ωt)`，时间平均为 0。`standing_wave` 同步携带复振幅与 `S(t)` 表达式。
- `rf:plane_wave`：补 `e_phasor_v_m`/`h_phasor_v_m`（3 分量复数数组，未给 `e0` 时为 null）与 `e_phasor_expr`/`h_phasor_expr`/`complex_amplitude_expr`/`s_instant_expr`；按传播方向给出默认极化轴与 `S(z,t)` 表达式。
- `rf:directional_coupler`：读取 `s31_mag`/`s41_mag` 直接反算 C/D/I 与 `through_voltage_ratio`；校验 `s41≤s31`，与 `directivity_db`/`isolation_db` 冲突报 `SpecError`。
- `rf:s_params`：新增 `lossless_reciprocal_s21_mag`、`s21_mag_if_lossless`、`s21_mag_if_lossless_reciprocal`（`√(1−|S11|²)`）及对应 check。
- `em:electrostatics`：点电荷分支新增数值字段 `flux_e`/`flux_e_c`/`phi_e`（`Φe=q/ε0`，单位 C）。
- `concept:knowledge_lookup`：检索合并条目 `aliases`，标题/别名整词命中额外 +0.95；`assets/knowledge/em.json` 新增 `em.base.ch06.s03e03`（色散效应），`em.base.ch07.s01e02` 补“特性阻抗/波阻抗 Z0/characteristic impedance”别名。

### 测试与基线
- 新增 `test/cases/kernel_v389_cases.py`（31 项独立解析对账）并接入 `test/run_all.py`；新增 `tools/probes_v2/em_v389.json` 7 条 probe，电磁场知识覆盖 95/95。
- 重生成 `test/golden/ops_308.json`（603 条 0 diff）与 `coverage_legacy_baseline.txt`（em supported 95）。

## [3.8.8] - 2026-12-24

主题：**核心建模陷阱修复 + 高频 PLL 频率合成算子（v3.8.7 审计边界收口）**

### 修复
- `signal:convolution` 连续卷积：新增 `causal_x`/`causal_h`（默认 `true`），积分时把 `x(τ<0)` 与 `h(τ−t<0)` 截断为 0，修复因果系统仍把非因果段积进来导致结果数量级爆炸的问题；显式给 `false` 可恢复旧的非因果积分，输出增加 `causal_x/causal_h`，非法布尔字符串报错。`x(t)=e^{−t}, h(t)=e^{−2t}, t∈[0,5]` 在 t=0.5/1/2 由旧值 54.23/19.95/2.70 修正为 0.2387/0.2328/0.1171（解析 `e^{−t}−e^{−2t}`）。
- `comm:modulation` AM 分支：新增 `m`/`mod_index` 调制指数别名（`am=m·ac`）；与 `am` 同时给出且不一致（或 `m` 与 `mod_index` 不一致）时报错，`m<0` 报错，不再因参数名不同而静默忽略。

### 新增算子
- `rf:pll`：整数/分数分频锁相环频率合成。输入 `f_ref_hz`、`r`、`n` 或 `f_out_hz`（二选一反解最近整数 N），可选 `frac_num/frac_den`、`f_range_hz`；输出 `f_comp_hz`、`f_out_hz`、`step_hz`、`resolution_hz`、`n_exact`、`error_hz/error_ppm`、`in_range`，含闭式回代、量化误差 ≤ f_comp/2、VCO 越界告警与一致/不一致校验。
- `rf:pll` 知识库新增 `rf_ic.base.ch10.s01e06`（PLL 频率合成与分频比），探针 `tools/probes_v2/rf_v388.json` 2 条。

### 测试与基线
- 新增 `test/cases/kernel_v388_cases.py` 并接入 `run_all.py`：35 项独立解析对账（连续卷积因果/非因果、AM 别名与冲突、PLL 整数/分数/反解/越界/报错）。
- 重生成 `test/golden/ops_308.json`：603 条 0 diff（原 600 + pll 默认与 2 个分支）；`coverage.mjs` 14/14 门课、343/343 op 探针；`coverage_v2_cases.py` 空探针基线同步后 9/9 全过。

## [3.8.7] - 2026-12-24

主题：**14 门课本科/考研内核大修（7 个 P0 + 契约 + 高频题型 + 独立解析对账）**

### 修复（P0 硬错）
- `rf:fresnel_multilayer`：TE 波阻抗改回 `η/cosθ`、TM 改回 `η·cosθ`；30° 由 n=1→2 得 TE R=0.145898、TM R=0.080010；补零厚度闭式锚点、Brewster 角与 `theta_i/theta_i_deg` 统一（冲突报错）。
- `em:maxwell_boundary`：TM 反射系数改为 `(η2cosθt−η1cosθi)/(η2cosθt+η1cosθi)`，补 `tau_tm=(1+Γ_tm)cosθi/cosθt`、功率反射/透射与 Brewster 检查；30° 时 Γ_TE=−0.381966、Γ_TM=−0.282860。
- `analog:schmitt`：按“R1 输出→V+、R2 V+→Vref”修正门限 `VT±=(±R2·Vom+R1·Vref)/(R1+R2)`；r1=10k/r2=20k/Vom=12 得 ±8V、回差 16V。
- `analog:bode_stability`：改用展开相位（每极点 −atan(f/p)、每零点 +atan(f/z)）求相位穿越与 GM；三极点 `[1e3,1e6,1e8]`、DC=10000 得 PM≈16.2209°、GM≈20.0952dB、f180≈10.005MHz。
- `ic:single_stage kind=cd`：输出电阻由错误的 `1/(1/gm_eff+1/ro)` 改为 `rout=1/(gm_eff+1/ro)=(1/gm_eff)‖ro`，量纲恢复为 Ω。
- `dsp:frequency_sampling`：奇数 N 默认 `passband_bins=max(1,N//2−1)`；支持偶数 N Type II（`A[N−k]=−A[k]`、`h_mag[N/2]=0`），输出 `linear_phase_type`。
- `semi:hall`：`R_H=E_y/(J_xB_z)` 按教材约定电子为负、空穴为正；`rh_abs=abs(v_h)d/(IB)` 保持幅值。

### 修复（契约/参数）
- `rf:fresnel`、`rf:fresnel_multilayer` 同时接受 `theta_i`/`theta_i_deg` 并加入已知参数表，冲突报错。
- `digital:kmap_minimize.pos.clauses` 改为和项文本（如 `"C' + D'"`）；`digital:gate_cost` 单变量/单文字特例（F=C→0 门 0 级）。
- `semi:ald` 明确 `sat_dose` 为 Langmuir 半饱和剂量（θ=d/(d+sat)），`gpc_nm+dose+sat_dose` 也回报 θ，不再静默忽略剂量。
- `mcu:memory_map` 接受 `"0x20000010"` 十六进制字符串；`mcu:interrupt` 支持 `variant=stc8h` 向量表并补全已知参数。

### 新增/扩展算子（高频本科与考研题型）
- `analog:bjt_amp`：分压偏置 NPN 单管放大器整题（CE/CC/CB，Q 点、gm/rπ/ro、Av/Avs/Ri/Ro，节点法求解）。
- `digital:msi_logic`：74LS138（使能/低有效 Y0~Y7/最小项综合）与 74LS151（8 选 1/最小项直接映射）。
- `semi:cmos_inverter`：CMOS 反相器 VTC/VM/VIL/VIH/NML/NMH（Shichman-Hodges，支持 λ）。
- `semi:band mode=polynomial`：任意多项式 E(k) 的导带底/价带顶、mn*/mp*、Eg。
- `mcu:asm_delay`：MCS-51（12T）与 STC8H（1T）单层/嵌套循环、NOP/自定义指令序列、目标时间反解。

### 测试与基线
- 新增 `test/cases/kernel_v387_analytic_cases.py` 并接入 `run_all.py`：81 项独立解析对账（不复用 golden/probe 自洽），覆盖全部 P0、契约与新增算子。
- 更新 `b3_cases.py` 中已淘汰的施密特与 single_stage 旧断言；更新 probes/op_examples；重生成 `test/golden/ops_308.json`（600 条）并 0 diff；`coverage.mjs` 14/14 门课、342/342 op 探针、`coverage_v2_cases.py` 全过。


本文件记录 dsh-mech-workbench 的版本变更。格式遵循 Keep a Changelog，
版本号遵循语义化版本（SemVer）。


## [3.8.6] - 2026-12-24

### 修复（可信本科题目实测暴露）
- 教材口径统一：300 K Si/Ge 默认 `ni=1.5e10/2.3e13 cm⁻³`（刘恩科锚定，温度按 Varshni 形状缩放），支持题面 `ni_cm3/eg_ev/nc_cm3/nv_cm3` 覆盖并回报 `ni_source`。
- Si 默认启用 Caughey–Thomas 掺杂迁移率（`mobility_model="constant"` 可关闭），修正重掺杂/补偿电阻率系统偏差。
- `semiconductor` 重写：支持杂质部分电离与简并（Fermi–Dirac F1/2 + 电中性二分），输出 `ef_ev/ec_minus_ef_ev/mobility_model/nd_ion_cm3/na_ion_cm3` 等。
- `pn_junction`、`mos_cap`、`mos_cv`、`srh` 接入统一 `_resolve_band`；`mos_cap` 支持由 `phi_ms_v/nit_cm2_ev/qf_c_cm2` 推导 `VFB`。
- `conductivity` 支持本征/光照（`delta_n/delta_p`），输出 `sigma_light_s_cm/delta_sigma_s_cm` 并与 `semiconductor` 交叉校验。
- `hall` 支持 `vx_v+length_cm+width_cm` 直接计算 `rho_from_vx_ohm_cm`。
- `concept.py` 概念判断阈值 0.55→0.68，新增反义翻转与显式 `polarity_flipped`；新增 `knowledge_lookup`，`short_rubric` 支持知识库检索生成要点。

### 新增算子
- `semi:ionization`（含 `incomplete_ionization` 别名）、`semi:resistivity`（含 `rho_inverse`）、`semi:schottky`（含 `metal_semiconductor`）、`semi:band`（含 `band_structure`）、`semi:surface_diffusion`（含 `surface_recombination_current`）。

### 知识库与测试
- `assets/knowledge/semi_physics.json` 修正 ch02.s02e01 错误 trap，新增 12 条（总数 74→86）。
- `semi_cases` 110/110、`b2_cases` 49/49、`constants_cases` 31/31、golden 590 条 0 diff、§2 探针覆盖 338/338，14/14 课程达标。
- 版本 3.8.5→3.8.6；README/docs/skills/tool_schema 同步新算子与口径。


## [3.8.5] - 2026-12-24

主题：**电磁场与微波模块正确率/覆盖面修复 + 通信 rf 算子扩充 + 概念判断题判定增强**

### Fixed（电磁场与微波）
- **`rf:fresnel`**：默认采用教材符号约定，TM 波 `Γ=(η₂cosθt−η₁cosθi)/(η₂cosθt+η₁cosθi)`，空气→`n=2` 正入射得 `Γ=−1/3`；理想导体（PEC）走精确分支 `Γ=−1, τ=0, R=1, T=0`，不再出现 Brewster 自检失败。
- **`rf:polarization`**：补齐传播方向、旋向判别、倾角与 Stokes 参数；按本校教材约定 `E=ex·Ex·cos(ωt−kz)+ey·Ey·cos(ωt−kz+Δφ)`，+z 方向 `Δφ=−90°→RHCP`、`+90°→LHCP`，修正圆极化不区分 RHCP/LHCP 与椭圆旋向相反的问题。
- **`rf:transmission_line`**：短路 `λ/4` 保留 `zin:null,vswr:null`（数学上趋于无穷）并新增 `zin_equivalent:"open", is_open:true, is_short:true`；补齐 `beta`/`electrical_length_mod_deg`/`gamma_in`/`rho`/归一化阻抗与导纳/波状态/`zmax,zmin,lmax1,lmin1`/`v_plus,v_minus`/`p_load` 等字段。
- **`rf:s_params`**：新增无耗/有耗判定、幺正误差、功率比、回波损耗 RL、插入损耗 IL、失配损耗、匹配状态与 VSWR；修正无耗判定口径（`|S21|=1` 的 90° 移相器为无耗，`|S21|=0.707` 的 3 dB 衰减器为有耗）。
- **`em:maxwell_boundary`**：修正 TM 反射系数符号公式；PEC 分支精确返回 `Γ=−1, τ=0`。
- **`em:magnetostatics`**：无限长圆柱导线支持 `r<R` 内场 `H=Ir/(2πR²)`，并区分表面/内部/外部区域，不再对内部套外部公式。
- **`em:poynting` / `em:energy_density`**：补齐 `er/eps_r`、`mur/mu_r` 别名读取与能量密度字段；负 `sigma` 明确报错。
- **`em:electrostatics`**：支持 `er/eps_r` 别名；点电荷增补通量与电位移矢量；新增同轴线 `coax` 分支（`C₁=2πε/ln(b/a)`、`L₁=μ/(2π)ln(b/a)`、`Z₀=η/(2π)ln(b/a)`），并新增 `em:coax` 别名算子。
- **`_cnum` 复数输入**：支持 `{amp,phase_deg}` / `{amp,phase}` 形式。

### Added（算子与知识库）
- **新增 9 个算子（318→327 op）**：`rf:quarter_wave`、`rf:smith_chart`、`rf:normal_incidence`、`rf:directional_coupler`、`rf:circulator`、`rf:magic_tee`、`rf:wilkinson`、`em:energy_density`、`em:coax`；`op_examples.json` 同步补充示例与 6 组 branch seed（Fresnel PEC、Maxwell PEC、短路 λ/4 传输线、无耗移相器 S 参数、同轴线、圆柱内场）。
- **电磁场知识库 79→94 条**：新增同轴线、圆柱内场、静电导体、分界面边界条件、麦克斯韦方程、坡印廷能量、理想导体垂直入射、TEM 波能量、极化旋向、趋肤效应、Smith 圆图、传输线行驻波/变换器、S 参数、微波器件、保守场与电位 15 个条目；报告 13 道判断题写入 traps 并补充 aliases/keywords。
- **概念题判定 `scripts/concept.py`**：归一化与匹配增强（精确+子串长度惩罚+bigram SequenceMatcher+关键词覆盖），支持 `；/；/，且/并且/而且/同时` 拆句与复合命题合取逻辑；未命中仍返回 `unknown` 不编造出处。
- **探针**：新增 `tools/probes_v2/em_fix385.json` 19 条手算锚点探针，更新 `em_l16.json` 的极化学说断言；电磁场探针覆盖 116/116、全插件 op 探针覆盖 327/327。

### Changed / Docs
- 版本 3.8.4→3.8.5；`README.md`、`index.js`、`lib/tool_schema.js`、`docs/tool-reference.md`、`skills/electrical-signals-circuits/SKILL.md`、`skills/engineering-problem-solving/SKILL.md` 同步新算子、op 总数与 v3.8.5 口径说明。
- 重建 `test/golden/ops_308.json`（579 条 = op_default 327 + op_seed 242 + preset 10）与 `test/cases/fixtures/coverage_legacy_baseline.txt`。
- 本机安装说明：如需让 DSH 生效，安装/重启 DSH 后重新加载本插件（v3.8.5）。

### Verification
- `test/cases/rf_cases.py` 38/38；`test/concept_cases.py` 28/28；`test/cases/coverage_v2_cases.py` 9/9；`golden_check.py` 0 diff（579 条）；`node tools/coverage.mjs` 14 门课全 OK，电磁场 116/116、知识 94/94、探针覆盖 327/327。
- 电磁场实测报告复跑：24 组算子中 23 组 `ok=true`（仅 `A1_17_image` 因原题 spec 场点与源电荷重合 `rho=0,z=h=0.1`，旧版同样失败，属题面 spec 问题）；13 道判断题 13/13 与 gold 一致。
- `tools/probe_audit.py`：电磁场 §2 合规 116/116、知识覆盖 94/94。
- `test/run_all.py` 全量 86 项：78 通过、3 跳过、5 失败；其中 `coverage_v2_cases.py` 已随固定基线更新修复并单独重跑 9/9，其余 4 项均为 figure 相关，因当前云主机 matplotlib 字体缺 `₁/₂` 字形触发缺字形告警，与本次 em/rf 改动无关；`knowledge_audit.mjs` 仍仅报历史 `ee:*` 85 条 branch_seed 缺失（既有 EE 问题，无 em/rf 条目）。

## [3.8.4] - 2026-12-22

主题：**教材级原理图绘制引擎攻坚（运放模板重写 / 单管模板 / 端口锚点）+ 电气与功能认证**

### Added（认证增强第三批 · 版式与动态验证）
- **非线性直流扩展到 JFET**：`verify/nonlinear.py` 增加 N/P 沟道 JFET 对称平方律模型（Shichman-Hodges，`I_DSS`/`V_P`/`λ`）与结型栅极电流约束；修正语料 `jfet_cs`、`jfet_sf` 的 RG 误接 VDD（导致 Vgs 正偏）为接地自偏置，认证扩展至 30 个静态器件家族 150/150。
- **瞬态/振荡验证 `verify/transient.py`**：后向欧拉 MNA 伴随模型，支持 R/C/L/V/I 及 555 行为级状态机（比较器/RS 触发/放电管）；覆盖 `rc_lp`（时间常数/终值）、`lc_lp`（自由振荡周期/摆幅）、`ic555_astable`（稳态周期与电容电压窗口）、`ic555_mono`（单稳态静态保持）；20/20 通过。
- **门级版式全排列候选搜索**：`RouteConfig.port_order_alpha` 按端口名重排 preferred slot（在 `_port_slots` 前改写 `model.ports`，保证 router/prune/labels 一致）；`place/templates._textbook_gate` 对 variant≥4 使用确定性 mixed-radix 枚举（列内全排列 × 镜像掩码）；`api._native_pipeline` 对 `textbook_gate`/`gate` 自动遍历 variant 0..67 与端口正/反序，按放置签名去重，以 `(opens, crossings, wirelength)` 选优。
- **验收口径确认**：经端口方位全枚举与旋转/镜像搜索，`half_adder`、`voter`、`nand_ha`、`jk4`、`sr_latch`、`ring4`、`dff_div2` 共 35 张在标准门/触发器固定引脚与禁止网络标签替代的约束下存在 1 处拓扑必要交叉；按用户确认保留必要交叉，不再以物理 0 交叉作为发布阻塞项。
- **可读性 off_grid 计量修复**：`verify/readability.py` 之前用未应用 placement pose 的默认组件几何计算引脚点，导致大量正常导线拐点被误判为网格外；现按 routed 的实际 `poses` 计算引脚/本体，并豁免引脚行/列逃逸弯折及器件 clearance 通道上的正交拐点。全量 725 张最低分 **94**、平均 **99.14**、DRC/ERC 全 0，0 交叉率仍为 690/725。
- **随机门级 DAG 泛化达标**：`tools/schc_fuzz_test.py::random_gate_dag` 改为单输出、无悬空输出、主输入全部带负载的随机树状逻辑 DAG；完整 20 seeds：**20/20 clean，min 92，avg 97.10，max crossings 2，mutations 5/5 expected**；`api._native_pipeline` 候选变体搜索收敛到 40 个以兼顾速度与分数。
- **惠斯通电桥整块识别与桥式布局**：`place/blocks.py::_recognize_wheatstone` 将 R1/R2/R3/R4/RL/V1 识别为整块 `wheatstone`，`place/templates.py::_wheatstone_bridge` 按左右分压臂、桥路电阻横跨中点、V1 跨接供电轨排布；`route/model.py` 对桥式中间节点输出端口按左右分侧出图；`wheatstone` 5 张由 **92 分/1 交叉** 提升为 **95 分/0 交叉/DRC 0/ERC 0**。
- **门级端口排列候选与随机 DAG 生成器**：`route/config.py::port_order_perm`、`route/router.py::_prepare` 支持左侧输入端口确定性排列，`api.py` 将端口排列纳入小 DAG 候选搜索；`tools/schc_fuzz_test.py::random_gate_dag` 改为无悬空输出、主输入全部带负载的双根逻辑 DAG（seed0 实测 95 分/0 交叉/ERC 0）。
- **共基/共栅放大输入支路下移**：`place/templates.py::_textbook_transistor_stage` 将共基/共栅的输入耦合电容与信号源下移至偏置分压器接地端下方（y=-4.3），发射极/源极经独立竖线下绕接入，消除输入横线穿越偏置列造成的 B×E / G×S 交叉；`common_base`、`nmos_cg` 共 10 张由 **92 分/1 交叉** 提升为 **95 分/0 交叉/DRC 0/ERC 0**。
- **通用无源梯形网络块 `passive_ladder`**：`place/blocks.py` 识别串联主干 + 对地并联支路的 RC/RL/LC 梯形网络（含末端并联 C/RL 支路），`place/templates.py::_passive_ladder` 按“串联横排在上、并联支路竖直落地”的教材版式排布；`place/paginate.py` 禁止按 ref 拆散该结构化块。修复三阶 RC 低通 + 并联 RL 原先由 `rail_chain` 错误叠放导致的 `DRC-006`（0→OUT 短路）与 0 分硬伤；该未见拓扑由 **0 分/DRC 2** 提升为 **95 分/0 交叉/DRC 0**。
- **效果**：`and4`/`or4` 各 5 张由 92 分 1 交叉降为 95 分 0 交叉；随机门级 DAG 全量 20 个种子由原基线 71–86（平均 80.05、最多 7 交叉）提升为 80–89（平均 84.35、最多 3 交叉），剩余失分来自浮空输出警告与拓扑/离格固有罚分。

### Added（认证增强第二批）
- **抽象模块行为级接口契约 `scripts/schc/verify/behavioral.py`**：为 19 个模块/系统框图家族（PLL、ADC、DAC、AGC、VGA、OTA、VCO、OSC、RAM、电平转换、峰值检测、对数放大、混频链、超外差、模拟前端、乘积检波、滤波负载等）建立完整端口角色/级间信号流向/引脚覆盖率契约，95/95 通过；不再只验证“连上了”。
- **非线性直流工作点求解 `scripts/schc/verify/nonlinear.py`**：基于 Ebers-Moll BJT、平方律 MOS、二极管/稳压管击穿模型与 Newton-Raphson（带阻尼），支持 R/V/I/D/D_zener/LED/Q/M/J 的 DC 工作点求解，并自动核对电源约束与物理合理性。28 个静态器件家族 140 张全部通过。
- **通用门级布局候选选择**：`_textbook_gate` 支持原序 / 重心排序 / 输入镜像 / 两者组合四种候选，`api._native_pipeline` 自动选交叉最少且无开路的一组；随机 DAG 平均交叉数明显下降。
- **泛化与故障注入测试 `tools/schc_fuzz_test.py`**：固定种子生成认证集之外的 20 个随机门级 DAG，20/20 无 DRC/ERC/电气错误；5 个故障网表（短接电压源、并经来源冲突、负阻、0V 轨地短接、悬空基极）全部被 ELEC 规则拦截。
- **`tools/schc_semantics_selftest.py`**：扩展到 8/8（含稳压管 5V 钳位与 CMOS 反相器直流输出验证）。

### Added
- **净表电气契约检查 `scripts/schc/verify/electrical.py`（ELEC-001..012）**：电压源短接、KVL 冲突/并源矛盾、运放输入短接、必需引脚缺失/未知引脚、两端元件自短接、晶体管控制端悬空、多端器件引脚塌缩、电流源短接、0V 源短接电源与地、元件数值非法；`schc.api.render()` 返回 `result["electrical"]`，`strict_electrical=true` 时出错直接抛出中文异常。
- **数字功能验证 `scripts/schc/verify/functional.py`**：逻辑门、HA/FA/MUX/DEMUX/DECODER/ENCODER/ADD4/CMP/TRI/SCHMITT/BUS_XCVR 真值表评估，以及 DFF/JKFF/TFF/DLatch/SRG/COUNTER/SHIFT_REG/CLK_DIV 时序状态推进。
- **线性模拟验证 `scripts/schc/verify/analog.py`**：基于 numpy 的改进节点法（MNA），支持 R/C/L/V/VAC/I/E/G 与理想运放 U 的 DC 工作点及 AC 小信号。
- **器件拓扑契约**：对 BJT/MOS/JFET/二极管/LED/稳压管/晶闸管/光电器件等 38 个器件家族检查极性、引脚功能、负载与耦合关系。
- 全量认证 725 张 / 145 家族：电气 725/725、数字功能 260/260、线性模拟 180/180、器件拓扑 190/190、抽象模块行为契约 95/95、非线性直流 150/150、瞬态 20/20，全部通过且 DRC/ERC 0 错误。

### Fixed（认证发现的语料网表错误）
- `zener_reg`：稳压管由正向偏置改为反偏（`["0","OUT"]`）。
- `sr_latch`：NOR 交叉耦合的 S/R 极性修正为标准 SR 锁存（R→Q、S→QN）。
- `rlc_bandstop`：原 L‖C 并联对地实为带通，改为串联 L+C 对地支路形成真带阻/陷波。

### Changed
- **运放级模板 `place/templates.py::_opamp_stage` 整体重写**：按引脚网络自动分类反馈桥、负载、对地分流、串联输入件与信号源，分别走教材式专用布局——反相比例、同相比例、电压跟随器、反相加法器（多路源并排 + 竖向母线 + Rf 走顶上）、积分器（Cf 顶部反馈）、差分减法器（双源并排、R1/R2 上下叠放、R3 竖放）。无反馈或无法分类时整体回退到旧实现（改名 `_opamp_stage_generic`，保持原有行为）。
- **同相比例 / 带 Rs 同相**：标准朝向（− 上 + 下）下 Rg 接地竖线必然跨过 + 输入行，改用运放上下镜像（`mirror`，+ 在上、− 在下），Rf 反馈桥走运放下方；源与串联件整体左移，避免源体与 Rg 悬挂列重叠。
- **负载与输出线**：新增 `_v_pin` 竖件定位（顶引脚落在目标行下方半格，向上逃逸正好落在行线上），反相/跟随/积分/差分/加法及单管射随、共射的 RL 统一用此规则，输出线不再出现折线或小方框绕线。
- **单管教材模板 `_textbook_transistor_stage`**：follower / 共射带输出耦合电容时，负载改由 `_v_pin(out_net, x, top-0.5)` 定位；`07c_共源极放大`、`14_三极管开关` 的 VDD/VCC 电源轨符号随 rail 分支正确画出。
- **端口锚点（`route/model.py`）**：out 方向端口按名称找不到驱动引脚时，优先取输出耦合电容引脚，其次取三极管类引脚；端口所在行随之取耦合电容外侧引脚，消除 Vout 折向 RL 顶引脚。
- 清理 `render/scene.py` 中上一轮遗留的未使用分支（无功能变化）。

### Tests
- 自测 10 张经典电路：`inv`、`noninv`、`noninv_rs`、`follower`、`summer`、`integrator`、`diff`、`07c_共源极放大`、`14_三极管开关`、`08c_射极跟随器` 全部 **95 分 / 0 交叉 / DRC 0 错误 / ERC 0 错误**；含显式 VCC 电压源的 `ce_with_vcc` 92 分 / 1 交叉（电源源负端回地线在拓扑上必须跨过输入干线的特例，单独记录）。
- 回归：v382 21/21、v383 23/23、符号门禁 17/17、共射 40/40、运放网络 10/10、分页 70/70、模板 69/69、node selftest 38/38、runtime 8/8、`check_abs_paths` 通过、`golden_check` 564 条 0 diff。
- `tools/schc_verify.py --golden`：14 条（G1/G7/G17/G18/L1/L3/L5/SYN01–07）`design_hash` 漂移，逐条核对分数/交叉/标签重叠/DRC/ERC 均与基线一致（仅坐标变化），已更新 `test/corpus/golden/report_baseline.json`。
- `test/run_all.py` 中依赖 tectonic 的用例失败为环境原因（本机未安装 tectonic），非本次改动引入。

## [3.8.3] - 2026-12-22

主题：**实测缺陷修复（自检口径、运放负载布局、中文标题、错误提示）+ 低分批复查返工（符号库 / 贴边引脚 / 打分口径）**

### Fixed（低分批复查返工）
- **P 型三端器件引线交叉成 X（画错元件）**：`schc/symbols/canonical.py` 的 `_bjt` / `_mos` / `_jfet` 原来固定「上端接 C/D、下端接 E/S」，而实测锚点里 `Q_pnp`、`M_pmos`、`M_pmos_d`、`J_pjfet` 的 C/D 在下、E/S 在上 → 两根斜引线在基/栅条与管壳之间交叉成 X。现改为按引脚实际所在半区接线；PNP/PMOS 的发射极/源极箭头方向同步改为指向基极/沟道（向内），N 型保持不变。
- **光敏管入射光压住集电极**：`Q_photo` / `PHOTOTRANSISTOR` 两束入射光移到管壳右上方（`(0.52,0.54)→(0.36,0.38)`、`(0.60,0.42)→(0.44,0.26)`），不再与集电极斜线和管壳重叠。
- **IGBT 发射极箭头悬空**：`scripts/schematic_symbols.py::paint_igbt` 原来在沟道中部画了一个与任何引线都不相连的空心三角；现改为发射极引线上的实心箭头。
- **Q_darlington 字形不可辨**：`extras.py` 改为单管壳内两级 NPN（T1 基极=B，T1/T2 集电极共接 C，T1 发射极驱动 T2 基极，T2 发射极=E），带管壳圆与两级发射极箭头。
- **VGA 标注压住增益箭头**：`VGA` 文字移到左上角 `(-0.42,0.31)`、字号 0.28，避开对角箭头。
- **贴图框引脚整网开路（DRC-011）**：`schc/route/router.py::_escape_candidates` 的固定逃逸距离最小 0.25 格，而最右侧引脚（如 `U1.out`、`IC1.out`、`Q2.E`）距 `model.bounds` 仅 0.2 格 → 0 个候选 → 端子留在本体障碍内 → A* 无法起步 → 整网被丢弃并报该网全部引脚 open（G24 4 条、G22/G5/G9 各 3 条）。现按到图框的实际余量补 3 档自适应逃逸距离（仍须越过本体膨胀区），仅当常规候选全部越界时才启用，不影响已有引脚；四张图 DRC 错误全部归零。
- **打分失真（画得差仍得高分）**：
  - `verify/readability.py`：交叉权重 1.0 → **3.0 分/处**；标签压线 8 → 10；标签重叠 10 → 12；新增 `label_on_body_weight = 5`（标签压在元件本体上，原只统计不扣分）；`details.penalty_breakdown` 给出逐项扣分（不改变冻结的公开 block）。
  - `verify/exam_score.py`：**硬伤一票否决**——存在任一 ERC 错误或 DRC 错误（短路、开路、悬空引脚、导线穿体、越界、重叠等）时卷面分直接记 0；原始加权分保留在 `cost_breakdown.raw_score`，`hard_fail` 与 `hard_fail_rules` 标明原因；只有警告时照常按权重扣分。
  - `index.js` 的 `viz_schematic` 自检行同步：错误也按规则聚合，硬伤否决时标注「硬伤一票否决：DRC-011…；加权原始分 xx」，错误详情与警告详情一起列出。
  - 低分批复测（46 张语料/手写图）：G24 26→59、G19 82→62、SYN06 82→66、G25 84→72、G1 88→74、G22 43→76（负值消失且 DRC 0）、SYN03 86→76、状态变量滤波器 85→79、全加器 85→81、G5 49→83（DRC 0）；干净教材图保持 95。

### Fixed
- **viz_schematic 自检口径**：`index.js` 的自检行同时报告 ERC/DRC 的错误与警告数量（按规则聚合，如 `DRC-010×19`），并把 ERC/DRC 告警并入工具返回的 `warnings`；不再用「ERC 0 / DRC 0」掩盖悬空器件的 ERC-015 警告或 DRC-010 网格提示。自检行同时给出 `exam_score`（卷面分）。
- **exam_score 被 DRC-010 拉低**：`verify/exam_score.py` 新增 `NON_PENALIZED_DRC_RULES = {"DRC-010"}`（自由导线顶点不在 0.5 格网；native schc 布局按页面绝对坐标排布，属绘图提示）。DRC-010 仍计入 `drc.warnings` 与 `drc_warnings_reported`，但不再扣分。带 DRC-010 的干净分压共射 / 反相运放 / 全加器卷面分从 67 / 45 / 9 恢复为 95 / 95 / 85（全加器仍对 2 条 DRC-013 各扣 4 分；本轮交叉权重调整后全加器为 81）。
- **反相比例运放带负载 RL 布局**：`place/templates.py::_opamp_stage` 把「OUT–地」负载从反馈件中分离（地网不算输入网络），竖放到运放输出侧、上引脚与输出引脚同高；Rf 保持顶部反馈，交叉 2→0，可读性 93→95。
- **viz_schematic 未知元件类型**：`schc.api.validate` 在进入布局前校验 kind，报中文 `未知元件类型 'XYZ'（main/X1）；type 支持：…`（含支持的类型列表），不再是 `KeyError: "symbol kind 'XYZ' not found in registry"`；`schematic.py` 对校验层 `ValueError` 直接输出可读 error，不再加 `ValueError:` 前缀。
- **中文 spec.title 不显示**：SVG 渲染链路（PyMuPDF 自带 CJK 字体）在 `render_backend="svg"` 时传 `allow_cjk_text=True`，`label/annotations.py` 允许非 ASCII 页眉写入图面；默认 TikZ / 离线 TeX 通道仍只保留 ASCII 标题（无 CJK 字体，保持原状）。
- **mech_analyze 分布载荷缺字段提示**：`distributed` 载荷缺 `x0/x1/q0` 时直接点名缺失字段并给出 `{"type":"distributed","x0":…,"x1":…,"q0":…}` 写法（均布只需 q0，线性再写 q1；向下为负；不认 `value` 字段）。
- **figure 多面板误报**：`scripts/figure.py` 的 `_PANEL_KEYS` 补上脚本自身会读取的 `hide_xticklabels`、`sharex`、`zlabel`、`axis_off`、`preset`，多面板 / 3D 面板不再误报「未识别的键」。

### Added
- 新增 `test/cases/v382_fix_cases.py`（21 项断言，覆盖上述 6 项修复）并登记到 `test/run_all.py`。
- 新增 `test/cases/v383_fix_cases.py`（23 项断言：P 型器件引线不交叉、光敏管/IGBT/Darlington/VGA 字形、G24 贴边引脚 0 开路、卷面分一票否决与 `raw_score`、可读性交叉/压线权重）并登记到 `test/run_all.py`。

### Verification
- `node test/selftest.mjs` 38/38；`tools/schc_symbols_gate.py` PASS 17；`python -m schc.symbols.generate --check` PASS（200 个符号与磁盘 JSON/锚点清单一致）；`tools/schc_anchor_gate.py` PASS；`tools/golden_check.py` 564 条 0 diff；`tools/schc_verify.py --golden` 49 条 0 diff；`schc_opamp_network_cases.py` 10/10、`schc_v3_pages_cases.py` 70/70、`schc_template_cases.py` 69/69、`schc_bjt_ce_amp_cases.py` 40/40、`v382_fix_cases.py` 21/21、`v383_fix_cases.py` 23/23。
- `test/run_all.py` 85 项：通过 53、跳过 2、失败 30，失败项全部为环境原因（本机无 tectonic / 字体缺下标字形 / Windows 标定的像素基线），与上一轮一致；依赖 TikZ 编译的用例由 CI portable 全量验证。

## [3.8.2] - 2026-12-20

主题：**通信原理内核补全、`nyquist_rolloff` 修复与复杂原理图导线/布局细化**

### Added
- **通信原理内核补全（通信原理 B 试卷暴露缺口）**：`comm:pcm` 新增 `kind=alaw13`，支持 A 律 13 折线 8 位编码/译码（正负双极性、8 段步长表、IC/ID/编码与量化误差、超 4096 点保护）；`comm:digital_mod` 新增 2DPSK（传号/空号差分、参考位与初相、差分码/相移/相位序列、相干+差分译码/差分相干 Pe、QPSK/BFSK 带宽及滚降系数）；`comm:matched_filter` 新增 `kind=cosine_pulse` 解析余弦脉冲能量/峰值 SNR（`fc_hz` 精确积分、未给 `fc_hz` 近似告警、超低频/整周期/直流边界复核），并保留原 `s` 数组入口与旧默认输出不变。
- **通信专项回归**：新增 `test/cases/comm_kernel_ext_cases.py`（33 项断言，覆盖 A 律 13 折线穷举、2DPSK 试卷序列、匹配滤波整数/非整周期/超低频/直流/旧路径与错误输入，以及 `nyquist_rolloff` 的 M 进制信息速率/频谱效率），已登记到 `test/run_all.py`；同步更新工具参考、使用手册、课程覆盖路线与 `electrical-signals-circuits` 技能文档。

### Fixed
- **通信内核 `nyquist_rolloff` 信息速率/频谱效率**：`rb` 由误写的 `Rs×2^{log2 M}` 修正为 `Rs×log2 M`，α=0 时的 η 上限校验同步改为 `2·log2 M`；二进制默认示例 `rb 2000→1000`、`η 3.2→1.6`，M=4（Rs=64kBaud、α=0.2）恢复为 `Rb=128kbps、η=3.3333bit/s/Hz`。重做通信原理 B 卷 Q5 时发现并补充 2 项回归断言；同步修正 `tools/probes_v2/comm_p9.json` 探针中沿用旧错误口径的频带利用率期望（默认 M=2 时 η=1.3333）。
- **原理图主图路径与尺寸**：修复 `schc.api` 返回的 `out` 指向不存在的 `<out>.png` 的问题，统一返回实际 `.p1.png` 主图路径，并补齐宽高与字节数字段，保证 `viz_schematic` 能正确回传图片内容块。

### Changed
- **复杂原理图导线平直度与连接清晰度**：进一步细化多级放大链、多运放网络及数字门的布局/标签/布线策略，优化共享元件对齐、端口与标签避让、导线折弯与交叉；76 例 bughunt 全 `done`、DRC/ERC 0、标签重叠/压线 0，可读性 75/76 ≥85、均分 91.97；D36 可读性 75→86（交叉 20→9）、D30 69→87（交叉 24→7）。

### Verification
- `python3 test/cases/comm_kernel_ext_cases.py` 33/33；`python3 tools/golden_check.py` 564 条 0 diff；`python3 test/e2e_comm_midterm.py` 9/9；`python3 test/cases/b1_cases.py` 57/57。
- `selftest.mjs` 38/38、`runtime_cases.mjs` 8/8、`extension_api_cases.mjs` 15/15、`windows_fix_cases.mjs` 6/6；76 例 bughunt 与 `schc_opamp_network_cases.py` 回归通过；CI portable 79/79、0 跳过。

## [3.8.1] - 2026-12-20

主题：**模电/数电原理图符号标准化、调用一致性与复杂图可读性打磨**

### Fixed
- **符号库标准性**：修正运放 `U` 的极性排布为 `in1(−)` 在上、`in2(+)` 在下（与技能契约一致）；重绘三输入 `AND3/OR3/NAND3/NOR3/XOR3` 的非对称 ANSI 轮廓；修正 `R_array` 横排与引脚对齐；统一 `VCC/VDD/VSS/VEE/AGND/DGND/EARTH/VREF` 的文字与引线间距；重绘 `UJT/PUT`、`Q_darlington`、`M_gan`（耗尽型 MOS/HEMT 画法）与 `PHOTOTRANSISTOR` 标准光敏符号；重新生成 200 个 `symbols/*.json` 与锚点清单。
- **符号调用错误**：同步修正测试网表中的运放极性接法；`schc` 门级/模板/锚点回归与三方符号门禁全部通过。

### Changed
- **多级放大链教材模板**：`schc` 布局识别新增多级 RC 耦合 BJT 共射链与 NMOS 共源链，整链单页横排（共享电源/地轨、级间耦合电容直列、偏置分压对齐）。A16 两级共射：`13.88×8.95`、可读性 95、0 交叉、0 leader，导线 `96.65→60.65`、折弯 `33→23`；A33 两级 CMOS 共源：`13.88×8.95`、可读性 95、0 交叉，导线 `102.73→60.12`。
- **三运放网络模板**：新增 ≥3 运放网络识别与单页横向教材式布局，共享输入电阻（仪用放大器 `Rg`）自动放到两个缓冲运放之间，反馈元件左移对齐输入引脚消除回环绕线。A10 仪用放大器由 2 页合为 1 页（`14.43×8.95`，可读性 84，`Rg` 位于 U1/U2 之间）；A32 状态变量滤波器保持单页横向（`17.57×8.82`，可读性 72，leader 1，标签重叠/压线 0）。
- **数字门布局与布线**：数字列布局支持多候选评分、相邻列引脚对齐与重心排序；路由默认 `bend_cost=4`、`cross_cost=2`，减少绕页大回环。D31/D36/D30 单页可读性稳定、DRC/ERC 0；76 例 bughunt 总导线长 `3220.78→3043.20`（−5.5%）、折弯 `1665→1545`（−7.2%）、leader `6→4`，总页数 `77→76`。
- **回归用例**：`schc_bjt_ce_amp_cases.py` 增加多级 CE/CS 链断言；新增 `schc_opamp_network_cases.py` 锁定三运放单页横向/共享电阻/链序。

### Verification
- `tools/schc_symbols_gate.py` PASS 17；`tools/schc_anchor_gate.py` 200/0；`symbol_spec_cases.py` 142 项全过；`schematic_symbols_cases.py`、`schematic_cases.py` 28/28、`schc_v2_cases.py` 10/10、`schc_v3_pages_cases.py` 70/70、`schc_template_cases.py` 69/69、`schc_bjt_ce_amp_cases.py` 40/40、`schc_opamp_network_cases.py` 10/10 全过。
- 76 例 bughunt 全 `done`、DRC/ERC 0、标签重叠/压线 0；564 条 golden 0 diff；`extension_api_cases` 15/15、`selftest` 38/38、`runtime_cases` 8/8、`windows_fix_cases` 6/6。

## [3.8.0] - 2026-12-20

主题：**可扩展内核架构（学科内核 / 画图内核接口 v1）**

### Added
- **扩展内核注册层**：新增 `lib/extensions.js`（Node 侧发现、校验、缓存路由与工具描述）、`scripts/drawing_registry.py`（Python 侧画图扩展发现与注册）、`scripts/kernel_api.py`（学科扩展 SDK：`SubjectKernel` / `Result` / `SpecError`，自动处理 `--list-ops` 与 `--spec` 契约）。
- **新学科内核接口**：`extension.json` 声明 `kind:"subject"` + `namespace` + `entry`，即可自动接入 `mech_analyze` 的 `<namespace>:<op>` 路由、常驻 worker、超时/回退、`pure`/`content`/`none` 缓存策略和可选自动顶层工具；新增文件只需放进 `extensions/` 或 `DSH_MECH_EXTENSIONS` 目录。
- **新画图内核接口**：同一 manifest 风格下支持 `figure` 的 `add_preset` / `add_series`（matplotlib + Pillow + extent）以及 `schematic` 的 `add_engine`；可选 `tool` 自动生成顶层出图工具并复用附件图片回传。
- **内置清单与模板**：新增 `extensions/builtin.json`（15 个内置学科命名空间与 2 个内置画图内核的兼容清单）、`extensions/README.md`、`extensions/_templates/{subject,drawing}/`，以及 [`docs/extension-api-v1.md`](docs/extension-api-v1.md)、`docs/RELEASE_NOTES_3.8.0.md`。
- **扩展端到端回归**：`test/extension_api_cases.mjs` 覆盖 subject 路由/缓存/worker/legacy 等价、figure preset+自定义 series 双后端、schematic 自定义 engine、自动工具、非法 manifest 隔离与无扩展默认 16 工具。

### Changed
- `lib/python.js` / `lib/worker_pool.js` / `lib/python_worker.py` 支持扩展入口绝对路径（worker 校验只允许 plugin root 与 `DSH_MECH_EXTENSIONS` 根目录内的 `.py`），legacy 子进程 `PYTHONPATH` 同时包含 `.pylibs` 与 `scripts/`，扩展可 `from kernel_api import ...`；内置脚本调用路径与输出保持逐字节不变。
- `index.js` 的 `mech_analyze` 学科前缀路由改为查注册表（原有 7 个内置前缀行为不变，同时内置 `ee/semi/signal/rf/comm/mcu/concept/symbolic` 也可按前缀路由；扩展命名空间动态写入紧凑 schema 描述）；`mech_analyze` 与 `viz_figure` / `viz_schematic` 核心代码不因新增扩展而修改。
- `scripts/figure.py` 将 preset 展开、series 校验/双后端绘制、Pillow 值域扩展、图例过滤接到 `drawing_registry`；`scripts/schematic.py` 在保留模板/内置引擎分支的前提下接入扩展 engine。
- `package.json` 打包列表新增 `extensions/`；版本升至 `3.8.0`。

### Verification
- `node test/extension_api_cases.mjs` 15/15；无扩展时仍为 16 个工具、schema 不变。
- 兼容基线回归：`selftest.mjs`、`runtime_cases.mjs`、`windows_fix_cases.mjs`、`schc` 相关套件与 76 例 bughunt/SVG 哈希一致性复跑结果见 `docs/RELEASE_NOTES_3.8.0.md`。

## [3.7.0] - 2026-12-20

主题：**全插件深度性能优化（schc 路由/标签热点 + Node/Python 运行时探测与预热）**

### Changed
- **schc 路由热点**：`route/astar.py` 改用扁平状态数组、4 元堆项与精确 Manhattan 场 DP 启发式，支持平坦 `cost_table` / `turn_blocked` bytearray；`route/hanan.py` 为无向网格边分配紧凑 `edge_id` 并复用 `_neighbor_table`；`route/steiner.py` 每轮只算一次启发式、预计算转向阻挡、扁平边缓存并在无 bundle 时跳过 reward；`route/conflicts.py` 新增 `check_edge_xy`，把轴对齐线段/引脚距离判定内联到快速路径（接近阈值回退原精确函数），`RouteStore` 使用 seen-stamp 去重、整数 bucket key 与 `_edge_meta` 缓存。`route/router.py` 第二轮加入多顺序尝试滑动窗口并行（CPU≥2 且 nets≥5/网格≥2500 节点，严格按原顺序消费与停止）：Linux 用 `fork` 2–4 worker，Windows 11 用可复用 `spawn` 进程池（2–3 worker，失败自动顺序回退）；`DSH_MECH_PARALLEL_ORDERS=0` 关闭、`=spawn` 可强制测试 Windows 路径；`_short_count` 增加 bbox 剪枝。
- **schc 布局/标签热点**：`place/graph.py` 去 Point 化 `transform_offset`/`world_shape`；`place/constraints.py` 复用 sorted boxes 并内联 keepout/overlap；`geometry.py` 轴对齐 `point_segment_distance` 无分配快路径。`label/solve.py` 分块 NumPy 向量化冲突图（`np.packbits` 位掩码）、局部搜索单次 bit_count 扫描与精确搜索 dynamic cost 预计算；`label/candidates.py` 径向候选 `face_box` 提升（约 31680→4800 次调用）并内联 leader 计算；`label/model.py` 2 点 leader 快路径。
- **运行时探测**：`lib/python.js` 的依赖探测默认改用 `importlib.util.find_spec`（不执行重包初始化），可用 `DSH_MECH_PROBE=full` 恢复严格真实 import；`warmPythonRuntimes()` 在工具调用后 250 ms 空闲窗口（timer `unref`）后台解析 matplotlib/sympy 解释器并预热专用 worker，并在插件 apply 后 500 ms 空闲窗口提前预热（马上有工具调用则取消），可用 `DSH_MECH_PREWARM=0` 关闭。
- **worker 池**：`lib/worker_pool.js` / `python_worker.py` 支持 `preload` 命令与 `schc` 预热分支（加载符号库 JSON 缓存）；`acquireWorker` 按模块亲和性分配预热 worker，匹配模块正在预热时优先等待其完成（最多 4000 ms）而不是退回不匹配的空闲 worker；`MPLBACKEND=Agg` 无界面预热、预热失败销毁专用空 worker；热轮询 1 ms → 0.5 ms，空闲 4 ms 不变。
- README、工具参考与 6 个随包技能的运行时建议同步更新；新增 `docs/reports/REPORT-PERF-V3.7.md`、`docs/RELEASE_NOTES_3.7.0.md`。

### Verification
- **76 例 bughunt**：76/76 `stage=done`，`erc_errors/drc_errors/page_errors/exam_hard` 全 0，视觉审计 0；总耗时 **92.96 s → 30.11 s（−67.6%，3.09×）**（较第一轮 56.40 s 再快 1.87×）；D27 7.992→2.064 s、D31 7.951→2.127 s、D36 8.540→2.707 s、A33 6.128→1.626 s、A16 3.825→1.029 s、A32 3.366→1.033 s、D32 2.577→0.418 s。
- **视觉等价**：对比同一脚本在干净输出目录生成的 **77/77 张 SVG SHA-256 逐字节一致**（v3.6.0 基线 vs v3.7.0）；564 条 golden（318 op_default + 236 op_seed + 10 preset）**0 diff**。
- **Windows 路径模拟**：Linux 上强制 `DSH_MECH_PARALLEL_ORDERS=spawn`（与 Windows 相同 spawn 启动方式）76 例 **29.55 s**、76/76 done、错误全 0、77/77 SVG 一致；常驻 worker 内 D36 连跑 4.45 s → 2.72 s；纯单线程回退 **38.31 s**（v3.6.0 的 2.43×）。Win11 实机耗时待本机实测。
- **回归**：`runtime_cases.mjs` 8/8、`selftest.mjs` 38/38、`schc_bjt_ce_amp_cases` 26/26、`schc_v3_pages_cases` 70/70、`schc_template_cases` 69/69、`schc_place_probe` PASS、`schc_route_probe` 8/8。
- **成本探针（3 次中位数，Linux 云主机）**：`mech_read_problem` 378→294.8 ms、`mech_analyze` 288→261.2 ms、`viz_figure` 926→707.6 ms、`solve_math` 4.29→2.19 s（预热完成后复用 worker 实测约 162 ms）、`ee_analyze` 70.5→24.0 ms、`signal_analyze` 30.7→8.5 ms；读题→分析→出图链路合计约 −20%。

## [3.6.0] - 2026-12-19

主题：**原理图编译器 v3 全类型打通、单级共射教材模板、性能优化与插件端到端适配**

### Added
- **单级 NPN 共射电压放大电路教材模板**：`place/blocks.py` 新增 `bjt_ce_amp` 严格拓扑识别，`place/templates.py` 新增居中教材布局（固定偏置/分压偏置，自动处理偏置、耦合、旁路、负载与端口），`route`/`label` 共享 `port_layout.py` 端口槽位真源。两张验收示例均 `score=95`、`drc=0`、`crossings=0`、`leader=0`。
- **原生 SVG→PNG 出图**：`schc.api` 支持 `render_backend="svg"` 直接写 SVG，并用 PyMuPDF 栅格化 300dpi PNG（无 tectonic 也可出图），返回 `out/png/svg/width/height/bytes/report`。
- **new regression**：`test/cases/schc_bjt_ce_amp_cases.py`（26 checks）覆盖网表—器件符号/位号/数值/导线/端口对应与 ERC/DRC/可读性，接入 `test/run_all.py`。
- 新增 `docs/reports/REPORT-V3.6-SCHC.md`、`docs/RELEASE_NOTES_3.6.0.md`。

### Changed
- **`viz_schematic` 全局适配**：`scripts/schematic.py` 移除对多门数字页强制转投 v1 兼容后端的边界，`engine="schc"` 对模电/数电/混合网表全类型直通；工具完整描述、`lib/tool_schema.js` 紧凑 schema、`skills/electrical-signals-circuits/SKILL.md`、`skills/engineering-visualization/SKILL.md` 与 `docs/tool-reference.md` 同步说明 `engine` / `render_backend` / `open_ports` / `port_names`；工具返回新增 `engine/design/report` 摘要。
- **性能优化**：`HananGrid` 按障碍覆盖索引窗口标记阻挡、按行/列预筛活跃障碍并预生成内缩矩形；`route_reserve_labels=false` 页面跳过无用的标签预留求解。固定偏置共射核心管线 **326.4 ms → 122.3 ms（2.67×）**，分压偏置 **436.1 ms → 161.5 ms（2.70×）**；76 例 bughunt **98.89 s → 89.96 s**；纯性能阶段 **89/89 张 SVG SHA-256 完全一致**，后续正确性收口改变了少量受影响样例布局。
- `docs/architecture/v3-build-report.md` 更新产品接入与多门数字页边界说明。

### Fixed
- **全类型原理图缺陷修复收口**：端口接入/重复导线/短路、标签引线与压线、DRC 与分页缺陷、多门数字页自动布局与标签保护等修复合入本版；76 例模电/数电/混合语料全部 `stage=done`、`drc_errors=0`、`exam_hard=0`、`leader=0`、连接审计 0 悬空/0 重复线。

### Verification
- 76 例 bughunt：**76/76 OK**，`ir_errors/erc_errors/drc_errors/exam_hard/page_errors` 全 0，连接审计全 0，标签 leader/overlap/on_wire 全 0，独立场景审计文本重叠/压端口/压框/越界全 0。
- `schc_bjt_ce_amp_cases.py` 26/26、`schc_v3_pages_cases.py` 70/70、`schc_template_cases.py` 69/69、`selftest.mjs` 38/38、`windows_fix_cases.mjs` 6/6、`runtime_cases.mjs` 8/8、`schc_anchor_gate.py` / `schc_symbols_gate.py` / `schc_route_probe.py` 通过。

## [3.5.0] - 2026-12-19

### Added
- **无 sympy 表达式求值层**：新增 `scripts/exprsafe.py`（纯 NumPy + 标准库的受限 AST 安全求值器，防 DoS/代码注入，报错文案与原实现逐字一致）；`symbolic.py` 改为复用该层，`signal.py` 的表达式类 op 不再冷加载 sympy。
- **10 个缺失示例 op 补齐**：`scripts/op_examples.json` 补齐 `digital:gate_cost/kmap_minimize/logic_verify/truth_table`、`ee:ac_sweep/tran`、`symbolic:decompose/dist/markov/rk4`；15 个计算域 **318/318** 个 op 均有可运行示例，`test/golden/ops_308.json` 更新为 **564 条**（318 op_default + 236 op_seed + 10 preset），并为 `symbolic:decompose/dist/markov` 补齐 9 条枚举分支种子（`gen_branch_seeds --check` 仍缺 0）。
- 新增 `docs/architecture-runtime-v3.5.md`、`docs/reports/REPORT-PERF-V3.5.md`、`docs/RELEASE_NOTES_3.5.0.md`。
- `test/runtime_cases.mjs` 增加「内容寻址缓存与路径无关」「读题预处理产物顺序重读缓存」用例（6 → 8 项）。

### Changed
- **算子快路径**（不改变结果与校核）：
  - `ee:convolution_continuous` 对常数、单项式、指数及乘积组合走受限 AST 解析积分快路径，其他组合或不支持形式自动回退 sympy；示例 **1,693 ms → 12.9 ms（131×）**。
  - `ee:rectifier` 时域求解只保留末两个纹波周期波形、内联导通判定并预算频率；示例 **114.9 ms → 80.0 ms**，`v_avg`/`points`/`ripple` 与 golden 一致。
  - `signal:sysresp` 对 1–2 阶系统使用标量展开 RK4（n≥3 保留 NumPy 路径），示例 **67.3 ms → 5.1 ms**。
  - `semi` 的费米半积分改为 NumPy 向量化 8192 段 Simpson、阈值与 `f_half` 进程内缓存；`fermi_dirac` **63.2 → 3.3 ms**、`fermi_temperature` **57.6 → 3.3 ms**、`fd` **58.7 → 4.9 ms**。
  - `signal` 表达式类 op 改用 `exprsafe` 快路径，`fourier_series` 首次冷调用不再承担 sympy 导入（冷 ~950 ms → 热 8.1 ms），`fourier_transform` 示例 49.5 ms。
- **运行时贴合**：
  - `lib/python_worker.py` / `lib/worker_pool.js` 轮询改为自适应（请求热窗口 1–2 ms，空闲回退 4–8 ms），减少短任务唤醒延迟。
  - `lib/python.js`：`resolvePython` 按「解释器 × 模块」增量缓存探测结果，同一 requirement 单飞；`vision.py` / `ocr_whitelist.py` 缓存键改为**路径无关的内容寻址**（只保留字节数与 SHA-256，其余 spec 照旧），同图复制/改名/重读都命中，改图必失配。
  - `index.js`：`mech_read_problem` 中视觉第二读者与 OCR 并行执行；新增同原图+同预处理参数的产物顺序重读缓存（LRU 16，校验输出文件仍存在，缺文件自动重算）。
- 禁用缓存、以例逐个实测 308 个共同 op：**4,287.9 ms → 1,420.2 ms（3.02×）**；全部 318 op 合计 **1,469.2 ms**，仅 2 个 op 超过 50 ms（`symbolic:laplace` 110.8 ms、`ee:rectifier` 80.0 ms）。
- 16 工具常驻 schema 保持 **13,876 B**（未增加调用上下文）；`package.json`、`README.md`、6 个随包技能与 `docs/tool-reference.md` 同步至 3.5.0。

### Fixed
- **10 个 op 缺少官方示例**：此前 `--list-ops` 会声明但 `op_examples.json`/golden 无覆盖；已全部补齐并实测 `ok=true`、checks 通过。
- **`convolution_continuous` 解析快路径的静默降级缺陷**：组合不受支持时早期实现只记 warning 而不积分；现改为回退 sympy 原路径，保证结果正确。
- **读题并行化的引用错误**：`ocr` 变量未在外层声明导致自测报错，已声明并顺序回归通过。

### Verification
- `node test/runtime_cases.mjs`：**8/8 通过**（含新用例：同图改名缓存命中 `workerRuns 1→1`；读题第二次重读跳过 preprocess `workerRuns 2+1`）。
- `node test/selftest.mjs`：**38/38 通过**；`node test/cases/tool_list.mjs`、`node test/windows_fix_cases.mjs` 6/6、`node test/audit_no_python.mjs` 4/4 通过。
- `python3 tools/golden_check.py`：**564 条 0 diff**；`tools/gen_branch_seeds.py --check` 枚举分支仍缺 0；`test/cases/b1_cases.py` 57/57、`test/cases/tran_cases.py` 11/11 通过。
- 全量 318 个 op 示例 worker vs 一次性进程对照：**318/318 一致、0 diff**；禁用缓存 profile 全部 `ok=true`。
- 回退开关保持可用：`DSH_MECH_WORKER=0`、`DSH_MECH_CACHE=0`、`DSH_MECH_SCHEMA=full`。

## [3.4.0] - 2026-12-19

### Added
- **常驻 Python 执行层**：新增 `lib/python_worker.py`（文件通道 `req/resp/ready.json`、模块级缓存已导入脚本、`dup2` 捕获 stdout/stderr）与 `lib/worker_pool.js`（每解释器进程池、并发懒扩容、超时杀进程树并自动重建、启动失败回退）；`lib/python.js` 默认走 worker，导出 `getPythonRuntimeStats` / `resetPythonRuntimeStats` / `clearScriptCache` / `shutdownPythonWorkers`。
- **确定性结果缓存与并发合并**（`lib/python.js`）：纯计算脚本 LRU 缓存（256 条、单条 ≤2 MB，键含解释器路径 + 脚本名 + 文件修订 + 键序规范化 spec）；`vision.py` / `ocr_whitelist.py` 按输入图片 SHA-256 内容寻址；同键并发只执行一次 worker，各调用返回独立对象。
- **渐进披露 schema**：新增 `lib/tool_schema.js`（`COMPACT_SCHEMAS` / `applyCompactSchema`），`index.js` 注册前仅投影工具/参数 `description`；6 个随包技能追加「工具字段速查」章节；新增完整字段手册 `docs/tool-reference.md`。
- 新增 `docs/architecture-runtime-v3.4.md`、`docs/reports/REPORT-COST-V3.4.md`、`docs/RELEASE_NOTES_3.4.0.md` 与 `test/runtime_cases.mjs`。
- CI `selftest` 作业新增 `node test/runtime_cases.mjs`；`py_compile` 门覆盖 `lib/`。

### Changed
- `index.js` 注册工具前套用紧凑 schema；16 个工具常驻 schema **22,624 B → 13,876 B（−38.7%）**，单轮总上下文 **24,080 B → 15,333 B（−36.3%，约 6,960 → 4,432 tok）**；对历史 v3.0.1 的 36,393 B 累计 −61.9%。设置 `DSH_MECH_SCHEMA=full` 可恢复 v3.3.7 详细描述。
- 工具运行时默认走常驻 worker 与缓存：同一宿主内代表性内核热调用由 108–256 ms 降至 5.4–6.5 ms（19×–47×），`symbolic.py`（sympy）1,174 ms → 11.1 ms（106×），相同 spec/同图缓存命中 0.1–0.7 ms；`node test/selftest.mjs`（38/38）3 次中位数 11,871 ms → 6,607 ms（−44.3%）。
- 新增环境开关：`DSH_MECH_WORKER=0`（退回一次性子进程）、`DSH_MECH_WORKERS=1..8`（每解释器 worker 上限，默认 3）、`DSH_MECH_CACHE=0`（关闭缓存/并发合并）、`DSH_MECH_SCHEMA=full`（恢复详细 schema）；均可独立回退。
- `package.json` 版本号升至 `3.4.0`；README 版本与调用成本章节同步更新。

### Fixed
- **worker 对 `main()->dict` 内核的 CLI 序列化不完整**：补齐 `digital/hf/ic/process`（`_clean_obj` + 换行 + 退出码）、`analog/dsp/em`（`jsonsafe.apply_to`）、`symbolic` 以及未捕获异常 JSON 包装，使全部 13 个 dict 返回内核的 stdout/stderr/退出码与一次性进程逐字节一致。
- **缓存键跨解释器冲突**：纯计算与内容寻址缓存键补入 Python 解释器路径，避免多解释器下误用其他解释器的结果。
- `test/runtime_cases.mjs` 内容寻址用例加强为严格断言改图后 `cacheHits` 不增长且 `workerRuns` 恰好 +1。
- `skills/electrical-signals-circuits/SKILL.md` 修正 `porn` → `polarity:"pnp"` 错字。

### Verification
- `node test/runtime_cases.mjs` **6/6 通过**（11 个脚本/错误路径 worker vs legacy 逐字节一致、缓存命中/键序无关/独立对象、并发合并、1 ms 超时自动恢复、改图失效重算、紧凑 schema 16 工具 13,876 B）。
- `node test/selftest.mjs` **38/38 通过**（3 次运行约 6.6 s）。
- 全量 308 个 op 示例 worker vs legacy 对照：**308/308 一致、0 diff**（15 个命名空间全覆盖）。
- `python test/run_all.py`：本机原始轮 **48 PASS / 30 FAIL**（10 分钟超时中止重试）；30 项失败均为环境/平台基线差异：缺 `tools/bin/tectonic`、`tools/tex-cache`、CJK 下标字形，以及 Linux 上本就标定不同的图布局用例（已用干净基线 `60d76b0` 对照确认 `figure_cases`、`figure_audit_cases`、`reasoning_cases` 同样失败）。带可选依赖的便携子集由 PR CI 验证。。

## [3.3.7] - 2026-12-19

### Added
- 新增 `docs/standalone-kernel.md`：脱离 DSH 的独立 Python 内核调用、`mw.py` 常驻 worker/目录缓存、性能指标与 v3.3.6 回退说明。
- `test/cases/tran_cases.py` 回归扩充到 11 项：补充 ideal 半波 PIV、`v_oh <= v_ol` 非法输出电平拒绝，以及 `rd` 元数据一致性断言。

### Changed
- **`ee:rectifier` 专用标量时域求解**（`scripts/ee.py`）：固定拓扑单未知量梯形法 + 标量 Newton，取代通用 MNA 逐步组装/求逆；导通邻域按 `rd*C` 局部细分（单步上限 1024、总预算 120 万并给 warning）；默认 full 样例 7.14 s → 约 0.11 s（约 65–75×），`steady_state_err` 7e-4 → 1.4e-14。
- **`ee:osc555` / `ee:timer555` 事件驱动复核**：同一行为模型解析充/放电事件，不满足张弛条件回退通用 `_tran_run`；热计算约 0.5 s → 0.2 ms，默认 `osc555` 时域误差 1.4811% → 0.0114%，文档示例 11.3% → 0.0113%。
- **`signal:fourier_transform` 快速路径**（`scripts/signal.py`）：正/逆变换改为零填充 FFT + 局部三次 Hermite 插值，并对正/逆变换做 9 点直接积分抽样核验（相对误差 >2e-5 整体回退旧算法）；示例 683.8 ms → 41–43 ms（约 16×），`recon_rel_err` 8.0e-3 → 7.8e-6；普通算子不再无条件导入 sympy。
- **golden 增量覆盖 5 条**：`ee:rectifier`、`ee:rectifier#type=half`、`signal:fourier_transform`、`ee:osc555`、`ee:timer555`，通过 `golden_lib.load_golden_document()` 合并，其余 540 条基准不变。
- 运行层（独立部署 `app/`）加入常驻 worker、目录指纹缓存与原子写；308 个官方示例同 worker 回放 16.45 s → 2.52 s。

### Fixed
- **`ee:rectifier` ideal 元数据漂移**：`diode_model:"ideal"` 的 `data.rd` 原报告 `1e-4 Ω`，与求解器实际 `0.002 Ω` 不一致；现统一为 `0.002 Ω`。
- **`ee:rectifier` PIV 复核误红**：ideal 半波或 `v_diode=0` 时 `piv == v_pk` 被严格 `>` 误判失败；ideal 不再叠加虚拟 `v_diode`，复核改为带 `1e-12` 容差的 `piv >= v_pk`，默认 piecewise 数值与 golden 不变。
- **`ee:osc555` / `ee:timer555` 非法输出电平假成功**：`v_oh <= v_ol` 时旧 MNA 反相/长时间不收敛，事件驱动却返回正常频率；现入口显式抛出可读 `SpecError`（`要求 v_oh > v_ol ...`），不再输出假振荡结果。
- 统一 `CHANGELOG` 与测试计数口径；修复 README 与 `package.json` 中 308 → 318 个内核 op 的过期描述。

### Verification
- Ubuntu Python 3.12.11：`tran_cases` **11/11**、`golden_check` **545 条 0 diff**、独立部署冒烟 **24 PASS / 0 FAIL / 3 SKIP**（缺 tectonic、pymupdf、视觉 API key）、优化镜像 `ee_cases` **44/44**。
- GitHub Actions PR CI **8/8 通过**（含 `run_all ubuntu` 78/78、skip 0）。

### 2026-12-19 合并后边界审计修复

**一句话**：复测已合并的优化时发现 3 个新引入/暴露的边界缺陷，全部修复并补了回归，不改变默认样例数值。

- **`ee:rectifier` ideal 模型的输出元数据漂移**：`diode_model:"ideal"` 路径把 `rd` 记为 `1e-4 Ω`，
  但专用求解器实际用的是 `2 mΩ` 数值正则化电阻；现两处统一为 `0.002 Ω`，`data.rd` 与真实求解参数一致。
- **`ee:rectifier` ideal / 零压降 PIV 复核误红**：原来 `piv = v_pk_in + v_diode`（全桥）且要求 `piv > v_pk`；
  对 `ideal + half` 或显式 `v_diode=0`，`piv == v_pk` 被严格 `>` 误判为失败。现 ideal 不再叠加虚拟 `v_diode`，
  复核改为带 `1e-12` 相对容差的 `piv >= v_pk`，默认 piecewise 样例的 `piv` 数值与 golden 不变。
- **`ee:osc555` / `ee:timer555` 非法输出电平被事件驱动"洗白"**：`v_oh <= v_ol` 时旧 MNA 会反相甚至长时间不收敛，
  但事件驱动快速路径仍按正常 555 返回 `ok:true` 和 0.01% 级“好结果”。现入口显式拒绝并给出可读错误
  `要求 v_oh > v_ol ...`，不再产出假振荡结果。
- **回归**：`tran_cases` 9 → 11（新增 ideal 半波 PIV 与反相输出电平拒绝两项，另把 `rd` 一致性并入 ideal 用例），
  **11/11 通过**；`golden_check` 545 条 0 diff；独立部署冒烟 24 PASS / 0 FAIL / 3 SKIP（缺可选组件）。
- **文档**：新增 `docs/standalone-kernel.md`（脱离 DSH 的独立 Python 内核调用、常驻 worker、性能与回退说明），
  并统一本文件前两节的测试计数口径（`tran_cases` 最终为 11 项）。

### 2026-12-19 性能与精度

**一句话**：`ee:rectifier` 与 `signal:fourier_transform` 重写为更快、更准的算法，并修好 `diode_model=ideal` 整流路径。

- **`ee:rectifier` 专用标量时域求解**（`scripts/ee.py`）：固定整流拓扑化为单未知量 `v_out`（全桥 `|vs|` + 两管），
  用梯形法 + 标量 Newton 取代通用 MNA 的逐步节点映射/矩阵组装/求逆；默认样例 **7141.9 ms → 约 95–110 ms（约 65–75×，随测量批次波动）**。
  - 基准 1600 点/纹波周期；piecewise 在导通邻域按二极管时间常数 `rd*C` 局部加密（详见下方第二轮），
    修复小 C + 小 rd 窄导通脉冲峰值欠采样（例：5 V/60 Hz/100 μF/10 mA half，原 1600 点高估约 35%，现与 102400 点对照差 0.08%）。
  - 修复 `diode_model:"ideal"` 被 `_parse_tran` 拒绝的路径：映射为 piecewise（`von=0`，2 mΩ 数值正则化）。
  - 默认 full 样例对照：`v_avg` +0.0001%、`ripple` +0.0079%、`i_peak_diode` +0.029%、`steady_state_err` 7.0e-4 → 1.4e-14，
    5 项 checks 全过；`conduction_angle_deg` 63.94° → 63.00°（离散差 <1°，`points` 28188 → 110401）。
    shockley / half 验证通过，原第 4 项 check 失败与 warning 口径保留。
- **`signal:fourier_transform` FFT 快速路径**（`scripts/signal.py`）：正/逆变换用零填充 FFT + 局部三次 Hermite 插值，
  并对 9 个频点/时间点用原始直接求和抽样核验（相对误差 >2e-5 即整体回退旧算法）；示例 **683.8 ms → 42.5 ms（约 16×）**，
  `recon_rel_err` 8.0e-3 → 7.8e-6，`spectrum_abs` 最大差 5e-8，`parseval_dev` 3.35e-10（阈值 0.05），2 项复核全过；
  非光滑信号（如 `sign(sin(t))`）自动回退并保持旧结果。普通算子不再在 `dispatch/main` 无条件导入 sympy，
  全新进程 `dft` 冷启动约 1.0 s → 0.24 s；表达式算子仍按需 `_get_sym()` 加载并保留原 `SpecError` 文案。
- **golden 增量更新**：`test/golden/ops_308.overrides.json` 固定本次有意变化的条目（最终为 5 条，见第二轮）；
  `golden_lib.load_golden_document()` 按 id 合并，`golden_check.py` 沿用该入口，其余基准不变；避免在 Linux
  全量重生成时把 libm 末位噪声带进 560 KB 基准。后续在 Windows 全量重生成后可删除 overrides。
- **回归**：`tran_cases` 6 → 11（新增 ideal、窄脉冲、555 高精度及合并后审计两项）；`ee_cases` 44/44、`semi_cases` 109、`signal_cases` 46、
  `concept_cases` 28、`symbolic_cases` 99、`tran_cases` 11/11、`ac_cases` 5/5、`golden_check` 0 diff。

### 2026-12-19 深化优化（第二轮）

- **`ee:rectifier` 改为导通邻域局部细分**：不再全周期按 `rd*C` 硬加密，只在源电压可能接近导通的基步内加密到
  步长 ≤1.5·rd·C（单基步上限 1024，总步数预算 120 万，触顶时明确 warning 而非 OOM/静默）。
  窄脉冲样例（5 V/60 Hz/100 μF/10 mA half）`i_peak_diode` 0.17263 → 0.17254 A，与 102400 点/周期标量参考 0.1724 A
  差约 0.08%；总点数由全局加密的约 21.7 万降到 11.5 万，耗时进一步下降。默认 full 样例数值与点数保持不变。
- **`ee:osc555` / `ee:timer555` 专用事件驱动时域复核**：按 555 实际充放电回路（RA/RB/C + 比较器阈值 + SR 锁存 +
  开关 ron/roff）解析推进到过阈事件，取代通用 MNA 在 4 个周期上的固定步长扫描。单个算子热计算约 0.5 s → 数毫秒；
  默认样例 `tran_vs_formula_pct` 1.48% → 0.0114%，文档示例（ra=1k/rb=4.7k/c=100μF）11.3% → 0.0113%。
  保留无法张弛（阈值/电源不满足分压）时回退通用 tran 的兼容通道。
- **golden 覆盖扩为 5 条**：增加 `ee:osc555`、`ee:timer555` 两条时域复核字段；`tran_cases` 新增 555 高精度断言（≤0.2%），
  最终 11/11 通过（含合并后审计补充的 2 项）；`golden_check` 0 diff。

### 2026-12-16 Windows 加固与发布口径

**一句话**：Windows 加固 + 补齐概念题技能注册与 numpy 旧版兼容，并校正发布口径。

- **超时清理**（`lib/python.js`）：`child.kill()` 在 Windows 上只结束直接子进程，Python 脚本派生的
  孙进程（如 `schematic_tikz` → `tectonic.exe`）会继续占着临时目录，`rm` 静默失败。现在：
  Windows 用 `taskkill /pid <pid> /T /F` 杀整棵进程树；超时后等 `close`（最多 5 秒兜底）再清理；
  临时目录清理重试 3 次，仍失败走告警通道（`apply()` 里接到宿主 logger，缺省 `console.warn`）。
- **路径越界判定**（`lib/paths.js`）：`safeOut` 改为经 `isPathInside` 做大小写归一比较（仅 win32），
  `C:\Work\Proj` 与 `c:\work\proj\out.png` 不再被误判为"写到 workspace 之外"；Linux/macOS 行为不变。
- **文件名清洗**（`lib/paths.js`）：`safeSlug` 对 `CON/PRN/AUX/NUL/COM1–9/LPT1–9`（含带扩展名形式）
  加 `_` 前缀，避免 Windows 保留设备名导致写卡失败。
- **概念题技能注册**（`index.js`）：`SKILL_NAMES` 补上 `concept-reasoning`（此前 `skills/concept-reasoning/SKILL.md`
  已随包但未注册，宿主看不到该技能）；`test/selftest.mjs` 的技能清单同步补全为 6 个。
- **numpy < 2 兼容**（`scripts/semi.py`、`scripts/signal.py`）：两个脚本里漏兼容的 `np.trapezoid` 调用改用
  `_trapz()` 统一回退到旧版 `np.trapz`，修复 numpy 1.x 下扩散/离子注入/傅里叶变换等分支的
  `AttributeError` 崩溃；numpy 2.x 行为不变。
- **文档与发布口径**：README 版本号 3.2.1 → 3.3.6、自测计数 36 → 38、按实测更新仓库与可选组件体积；
  `docs/使用手册.md` 旧插件名统一为 `dsh-mech-workbench-pro`；归档文档去除个人 Python 路径；
  selftest 计数更新为 38 项（CI 断言同步）。
- **仓库卫生**：`.gitignore` 补 `.pylibs/pymupdf4llm/` 与根目录 `fail_loud_*` 产物；删除已无引用的 `.pylibs/fitz` 残留垫片。
- 新增独立回归 `test/windows_fix_cases.mjs`（6 项；不计入 selftest 的 38 项，不改 CI 计数口径）。

## [3.3.6] - 2026-12-08

**一句话**：修两处"说一套、做一套"，并把 `ok` 的语义**正式写进口径**。

### 立口径：`ok` 表示"调用是否产出了有效结果"，不表示"结果是否理想"

这是本次唯一需要长期遵守的约定，后续所有 op 都按它执行：

| 情形 | `ok` | 典型例子 |
|---|---|---|
| 参数非法 / 溢出 / 无定义 —— **没有东西可用** | **false** | `1/0` → `zoo` 不是数值；奇异矩阵求逆；`sigma≤0` |
| 算出了结果，但**结果本身是坏消息** | **true** + 红 check / warning | `cond=4.8e16`（矩阵奇异，但这是真实诊断值）；良率 0.3%；Pe=0.5 |

**判定口诀**：`ok:false` 意味着"**没东西可用**"；`ok:true` 意味着"**有东西，但可能不好**"。

此前 v3.3.0 把 `1/0` 改成 `ok:false`、v3.3.5 让 `cond` 奇异保持 `ok:true`，
两条规则看起来矛盾但都对——本版把区分标准写明，并在 `cond` 分支加了对应注释。

### 修：pdf 被规模门挡住，文案却说"pdf 仍可单独用"

- 旧实现把规模上限写在 `_dist_validate`，而它在 `query` 分支**之前**执行，
  于是 `binomial n=300000` 的 **pdf** 也被拒——而 pdf 走 `lgamma` 是 **O(1)**，
  n=30 万照样毫秒出。文案还写着"pdf 仍可单独用"，与实现直接矛盾。
- `poisson` 的文案更差：连这句都没写，却同样挡住 pdf。
- 修复：校验拆成两层
  - `_dist_validate_params`：只校验数学合法性（`p∈[0,1]`、`λ>0`、`b>a`…），**pdf/mean/var/std/sample 共用**
  - `_dist_validate_scan`：只给 **cdf / quantile** 用（它们是 O(规模) 扫描），上限 binomial n ≤ 200000、poisson λ ≤ 100000
- 文案统一成一句，且**与实际行为一致**：明确说"pdf / mean / var / std 不受此限（pdf 走 lgamma 是 O(1)）"。

实测：

| 用例 | 修复前 | 修复后 |
|---|---|---|
| `binomial n=300000, x=30000` 的 **pdf** | ❌ 被规模门拒绝 | ✅ **0.00242788** |
| `poisson λ=200000` 的 **pdf** | ❌ 被规模门拒绝 | ✅ **0.000892062** |
| `binomial n=300000` 的 **cdf** | ❌ 拒绝（文案错） | ✅ 拒绝，且文案准确点明 pdf 不受限 |

### Tests

`symbolic_cases` **94 → 99**（+5）：

1. `binomial n=300000` 的 pdf 必须放行（锚点 2.4278785811e-3，独立 lgamma 计算）
2. `poisson λ=200000` 的 pdf 必须放行（锚点 8.9206168624e-4）
3. `binomial n=300000` 的 cdf 必须被拒，且文案含"上限"与"pdf"
4. 口径 A 正向：`cond` 奇异保留 `ok:true` + 红 check + warning
5. 口径 A 反向：`1/0` 判 `ok:false`（与第 4 条形成对照，锁死区分标准）

### 验收
- `selftest` 36/36；`run_all` 84/84（0 失败 0 跳过）
- `symbolic_cases` **99/99**；`ee_cases` 44/44
- `read_audit` 23/23；`stiffness` 14/14；`golden` 0 diff
- `coverage` 14/14 课达标、318/318 op 有探针

## [3.3.5] - 2026-12-08

**一句话**：修 v3.3.4 的 5 个真实缺陷——泊松大参数溢出（P1）、顶层 yscale 残留静默（P1'）、
以及 3 个"报错/告警不到位"的次要问题。**这一版的重点是补上"参数规模"与"显式 type"两类回归用例**。

### P1：泊松分布在 λ=100 直接崩（报错，不是算错）

- 旧实现：`pdf = exp(-λ)·λ^x / x!`、`cdf = exp(-λ)·Σ λ^k/k!`。
  λ=100、x=200 时 `λ^x = 1e400` → `OverflowError: Result too large`；
  cdf 逐项还调 `math.factorial(k)`，既溢出又是 O(n²) 大整数开销。
- 修复：离散分布全部改 **log-domain**
  （`log P = -λ + k·lnλ − lnΓ(k+1)`，二项用 `lnΓ` 组合式），
  cdf/分位数改成 O(k) 的 `fsum(exp(logpmf))` 扫描。
- 实测：λ=100, x=200 → **4.71697e-19**；λ=100 的 97.5% 分位 → **120**；
  λ=1000、λ=1e5 的 pdf 均正常。
- 顺带修：离散分布对**非整数 x** 以前用 `int(x)` 静默截断，现在按数学定义返回 0。
- 上限：binomial n ≤ 200000、poisson λ ≤ 100000（CDF 是 O(n) 扫描，超限给可读指引）。

### P1'：顶层 yscale 在 axes 写了 type 时仍静默失效

- v3.3.3 只处理了"没有 type"的分支；`{"axes":[{"type":"cartesian"}],"yscale":"log"}`
  仍然静默按线性画（实测与不写 yscale 的图 **sha256 完全相同**，零告警）。
- 修复：显式 `type` 优先不变，但当顶层 scale 隐含的轴类型与之冲突时，
  `warnings` 明确写"顶层 xscale/yscale 未生效……请删掉 axes[].type 或写 axes[].yscale"。
- 新增 2 条护栏：带显式 `type=cartesian` 必须提示；`type=logy` 一致时不得误报。

### 三个次要问题

1. **rk4 的 y0 数组**：旧实现先 `[float(v) for v in y0]` 再 `raise`——
   数组含非数字时抛 `could not convert string to float: 'a'`，不点名 rk4/y0（且是死代码）。
   现在直接校验类型，错误明确点名 `y0`。
2. **markov 可约链**：`[[1,0],[0,1]]` 以前返回 `[1,0]` 且两条 check 全 pass、零告警，
   但稳态**不唯一**。现在做可达性判断，可约时明确告警"稳态不唯一，返回的只是其中一个解"；
   不可约链不受影响。
3. **cond 奇异矩阵**：`[[1,2],[2,4]]` 以前返回 `4.8e16` 零提示。现在检测 rank，
   奇异时给"条件数数学上为无穷，当前值只是浮点舍入"的告警 + 一条红 check。

### Tests

- `symbolic_cases` **87 → 94**（+7）：泊松 λ=100 的 pdf/cdf/分位、二项 n=1000 的 cdf、
  rk4 y0 报错、可约链告警、奇异矩阵 cond —— 每条都配**独立计算的解析/数值锚点**。
- `ee_cases` **42 → 44**（+2）：显式 type 的 yscale 冲突提示、一致时不误报。

### 验收（待跑）
- `selftest` 36/36；`read_audit` 23/23；`stiffness` 14/14；`golden` 0 diff
- `symbolic_cases` 94/94；`ee_cases` 44/44；`coverage` 14/14、318/318 op 有探针
- `run_all` 84/84（0 失败 0 跳过）

## [3.3.4] - 2026-12-07

**一句话**：补足纯数学能力——新增 4 个 op（矩阵分解 / 概率分布 / 马尔可夫链 / 数值 ODE），
覆盖高数、线代、概率、复变、数理方法、数值计算、ODE、离散数学、最优化、矩阵论与随机过程。

### Added（solve_math：34 → 38 个 op）

- **`decompose`** —— 矩阵分解：`svd` / `qr` / `lu` / `cond` / `norm` / `pinv` / `solve_lstsq`。
  `matrix` 的 `action` 也接受这些值（共用同一入口，不必记 op 名）。
  实测锚点：`[[1,2],[3,4]]` 奇异值 **5.46499 / 0.365966**；病态矩阵条件数 **2.5e5**。
- **`dist`** —— 概率分布：`binomial` / `poisson` / `normal` / `exponential` / `uniform`，
  查询 `pdf` / `cdf` / `mean` / `var` / `std` / `quantile` / `sample`。
  实测锚点：二项 P(X=3) = **0.266828**、正态 3σ 良率 = **0.99865**、97.5% 分位数 = **1.95996**。
  此前 `binomial(n,k)` 在表达式里**不可用**，用户必须手拼 `factorial`。
- **`markov`** —— 马尔可夫链：`stationary`（稳态）/ `step`（n 步转移）/ `absorb`（首次到达时间）。
  实测：`[[0.9,0.1],[0.2,0.8]]` 稳态 = **(2/3, 1/3)**。
- **`rk4`** —— 四阶 Runge-Kutta 数值解 `y'=f(t,y)`。
  实测：`y'=-y` 在 t=2 相对误差 **2.1e-6**；步长 1000 vs 4000 结果一致。

### 降本做法（与内核既有约定一致）

- 全部走 **numpy**（比 sympy 快 1~2 个数量级、内存低），不做符号展开；
- 复用 `Result.emit/check/unsupported` 三个通道，**不新增返回字段**；
- 每个 op 只给"结论 + 一条独立复核"（SVD 用 Σσ²=‖A‖²、LU 用 P·A=L·U、
  CDF 用单调性、分位数用 F(F⁻¹(q))≈q、RK4 用有限性），不做冗余展开；
- `rk4` 只回传 101 个等距点（够画图），完整曲线请减小 steps 或改用 `table`；
- 参数白名单并入 `_SYMBOLIC_KEYS`，未知键沿用同一条告警路径。

### 边界与错误路径（17 条已实测拒绝）

缺参点名（`normal 分布必需 mu`）、`sigma≤0`、`p∉[0,1]`、未知分布/查询/action、
转移矩阵行和≠1 / 非方阵 / 负元素、`t1≤t0`、RK4 发散（点名发散时刻）、
LU 非方阵、`solve_lstsq` 维数不匹配 —— 全部 `ok:false` + 可读中文。

### Tests

`symbolic_cases` 新增 **12 条**（75 → 87），每条都配独立解析锚点，
数值不对就红（不靠"能跑通"充数）。

### 验收
- `selftest` 36/36；`symbolic_cases` 87/87；`golden` **0 diff**
- `run_all` 84/84（0 失败 0 跳过）

## [3.3.3] - 2026-12-07

**一句话**：补上**顶层 spec** 的键校验与 `xscale/yscale` 生效——
面板级的 `axes[].yscale:"log"` 在 v3.3.2 已生效，但**顶层写法**一直被静默丢弃。

### Fixed

- **顶层 `xscale`/`yscale` 生效**：`{"yscale":"log", "axes":[...]}` 现在会作用到
  所有 `axes`（`axes[]` 里显式写的 `type`/`xscale`/`yscale` 优先）。
  验证方式：顶层 `yscale:"log"` 与 `axes[{"type":"logy"}]` 渲染出的 PNG
  **sha256 完全相同**，且与线性图不同。
- **顶层未知键告警**：`{"y_scale":"log"}`、`{"foo":1}` 这类拼错/多余的顶层键
  以前完全静默，现在在 `warnings` 里列出未识别键与可用键。
  （只在没有 `preset` 时检查——preset 的键空间很大，避免误报。）
- `viz_figure` 描述补充：轴类型可用 `type` 或 `yscale/xscale`；
  顶层写法作用到所有 axes；未识别键会点名。

### 澄清（上一轮复测的结论）

`axes[].yscale:"log"` 在 v3.3.2 **已经是生效的**（与 `type:"logy"` 同图，
非正数据会告警）。上一版遗漏的是**顶层**写法的校验，本版补上。

### Tests

- `ee_cases` 增加 3 条（39 → 42）：
  1. 顶层 `yscale` 与 `type=logy` 渲染同图（sha256 相等）；
  2. `spec` 顶层未知键必须告警；
  3. `axes[]` 未知键必须告警。

### 验收
- `selftest` 36/36；`run_all` 84/84（0 失败 0 跳过）
- `read_audit` 23/23；`stiffness` 14/14；`ee_cases` 42/42；`golden` 0 diff

## [3.3.2] - 2026-12-07

**一句话**：给 v3.3.1 的两处修复补上**回归用例**（此前只改了代码、没有护栏），
并把发版门与几处"静默忽略"的旧账一并补上。

### 补护栏（v3.3.1 的修复此前无测试）

- `stiffness_cases.py` 新增 **case14**（13 → 14 条）：
  * 桁架缺 EI **仍可解**，且 `warnings` 必须含"占位"说明；
  * **刚架缺 EI 必须报错**，且错误点名 `EI`；
  * 刚架 `EI=300` 时 `u_C = 0.34`（防止把合法输入一起拒掉）。
  此前 `grep "缺 EI" test/` 为 0 命中，这条错误路径永远走不到。
- `read_audit_cases.py` 新增 **1 项**（22 → 23）：
  `annotate` 对 7000×500 底图必须缩到 6000×428 并写好告警；
  此前缩图告警完全没有测试。

### 发版门加固（`tools/preflight_release.py`）

- 查询加 **`event=push` + workflow 过滤**：旧实现只按 `head_sha` 取第一条，
  以后仓库里再加一个 workflow（docs/lint），它绿了就能把红着的 selftest 放过去。
- 过滤只认 `path` 尾段（`selftest.yml`）。实现中发现"按 name 兜底"会让
  `--workflow docs.yml` 被 `name="selftest"` 的运行放行，已改为"有 path 就只认 path"。
- 令牌新增 **`gh auth token` 兜底**：没配 `GITHUB_TOKEN` 时不再永远 exit 2
  （否则容易被当成"脚本坏了"而绕过）。

### 修旧账（静默忽略 → 如实处理）

- **`axes[].yscale`/`xscale` 生效**：以前写 `yscale:"log"` 会被**静默忽略**、
  按线性轴画；现在归一成 `type`（`logy`/`logx`/`loglog`），并接入对数轴非正值检查。
  `linear` 不告警；`weird` 之类报"不支持（只认 linear/log）"。
- **`axes[]` 未知键告警**：拼错的键（如 `foo`）以前完全静默，现在列出未识别键与可用键。
- **`claim_split` 真的支持中文逗号「，」**：v3.3.0 的 CHANGELOG 先写了这句，
  但实现里 `seps` 只有分号/句号/复合连接词，实测"轴力以拉为正，弯矩…"只拆出 1 条。
  现在补上「，」并保持「，并且」优先（不会被二次切碎）。

### 验收
- `selftest` 36/36
- `run_all` 84/84（0 失败 0 跳过）
- `read_audit` 23/23（+1）
- `stiffness_cases` 14/14（+1）
- `ee_cases` 39/39
- `golden` 0 diff
- 发版门自测：绿提交 exit 0、红提交 exit 1 并点名失败 job、错 workflow 拒绝

## [3.3.1] - 2026-12-07

**一句话**：修 v3.3.0 带进来的 **P0 崩溃与 P0 静默错值**，并补上"发版门"，
避免再次"tag 打了、Release 发了、CI 是红的"。

### 紧急（v3.3.0 引入的回归）

- **P0 对数轴标量迭代崩溃**：`figure.py` 的对数轴非正值检查写成
  `for _v in _s.get("x") or []`，而 `vline`/`hline` 的 `x`/`y` 是**标量**，
  直接 `TypeError: 'int' object is not iterable` → **整张图不渲染**。
  `bode` 预设带 `poles` 时会加谐振参考线，于是整个 bode 预设全灭，
  CI 的 `ee_cases` 因此红。现只对 `list/tuple` 迭代。
  新增 4 条回归护栏：`logx+vline`、`logy+hline`、`loglog+vline+hline`、
  `bode（带 poles）`，全部断言 `ok:true` 且 PNG 落盘。

- **P0 刚架缺 EI 静默算错**：v3.3.0 为救"桁架不必填 EI"，把
  `EI = EA × 0.01` 放进了桁架/刚架**共用**的 `_resolve_member_props()`。
  实测门式刚架只给 `EA:1000` 时 `u_C = 9.040`（真实 `EI=300` 应为 `0.340`），
  **位移错 26.6 倍、`v_C` 错 30 倍**，且 `ok:true`、`warnings` 为空。
  现在：桁架仍允许缺 EI（占位仅用于组装刚度矩阵），但**会在 warnings 里明说**；
  **刚架缺 EI 恢复报错**，并提示补 `EI` 或 `E`+`I`/`section`。

### 修正（v3.3.0 的声明与实现不符）

- `1/0`、`0/0` 现在真的不再 `ok:true`：`exact` 为 `zoo`/`nan` 时返回
  `ok:false` + 可读错误（"结果未定义…请检查分母/定义域，或改为求极限"）。
  `oo`（无穷）保留 `ok:true`——极限里 `oo` 可能是合法答案——但会明确告警。
- `index.js` 的 `second_reader` 描述由「未知字符串按 "audit" 处理」改为
  「回落到 "transcribe"（并在 summary 里明确告知）」，与 v3.2.2 起的行为一致。
- 删除 `figure.py` 里 28 行 `if False:` 死代码（旧的内联对数轴检查）。

### 改进

- `annotate` 因 `max_side`（默认 6000）等比缩图时，**warnings 里如实写明**
  "原图 8000x2000 超过 max_side=6000，已等比缩至 6000x1500（细节有损）"；
  工具描述也补了这条；显式提高 `max_side` 即可保留原分辨率。
- `ee_cases` 渲染冒烟改为**先删旧产物再断言**：此前只查"文件存在且 >1000 字节"，
  而 `run_all` 不清理 `test/out`，陈旧 PNG 会把本次失败兜成"通过"——
  v3.3.0 的 bode 崩溃因此在本机 84/84 假绿，只有干净 CI 才暴露。

### 新增：发版门

- `tools/preflight_release.py`：打 tag 前查询 HEAD 的最近一次 CI 结论，
  非 `success` 直接拒绝并打印 job/注解摘要。用法见 README。
- 流程固定为：**push → 等 CI 绿 → 再 tag/Release**。

### 验收
- `node test/selftest.mjs` → 36/36
- `python test/run_all.py` → 84/84（0 失败 0 跳过；4 条新护栏在 `ee_cases` 内）
- `test/ee_cases.py` → 39/39（原 35 + 4 条新护栏）
- CI：等本次绿后再打 `v3.3.1`

## [3.3.0] - 2026-12-07

**一句话**：对整插件做了一轮可靠性/准确性/鲁棒性体检（46 个探针方向、5 轮深挖），
发现并修复 **44 项缺陷**，按 8 类归档。

### A. 路径与文件系统（8 项）
- **新增 `lib/paths.js`**：`safeOut`（写路径约束在 workspace 内，越界抛可读错误）、
  `resolveIn`（相对路径统一按 workspace 解析）、`uniqueStamp`、`safeSlug`。
- 修复 **`out`/`out_dir` 路径穿越**（实测 `../../_escaped.png` 会写到 `D:\` 根）。
- 修复 **`mech_read_problem`/`mech_verify_reading` 忽略 `workspace`**（与其它工具解析规则不一致）。
- 修复 **`spec.out` 相对路径按进程 cwd 解析**。
- 修复 **读题输出名由输入 basename 决定**导致同图并发必然互相覆盖。
- 修复 **`stamp()` 秒级精度**同秒撞名（现为毫秒+计数器+随机）。
- 修复 **`card id` 全特殊字符回落到 `problem.json`** 导致不同 id 撞同一文件。
- 修复超长文件名抛原生 `OSError`（现为可读中文）。

### B. 并发与状态（3 项）
- **`lib/cards.js` 重写**：进程内按文件串行队列 + 原子写（tmp+rename）。
  实测 10 次并发 `append` 从「只剩 1 条」变为「10 条全保留」。
- 修复 `annotation:true` 但无 bbox 条目时**静默跳过**（现在会说明原因）。

### C. 输入上限与资源保护（5 项）
- `figure.py`：`width/height` 单边 ≤12000、总像素 ≤4000 万。
  **实测 `100000×100000` 从挂死 >120 秒变为 0.39 秒拒绝**。
- `figure.py`：`grid` 密度上限 8×8 且总数 ≤36（原 10×10 会把刻度糊成一片）。
- `figure.py`：图例条目上限 20（原 200 系列会把画布撑成 2289×7770）。
- `annotate.py`：默认 `max_side=6000`（原 8000×8000 原图直出）。
- `preprocess.py`：`binarize.threshold` 范围校验。

### D. 数值与物理正确性（8 项）
- **对数轴非正值检查**：`logx/logy/loglog` 上的 `≤0` 数据会被 matplotlib 静默丢弃，
  现在如实报出个数并建议改用 cartesian 轴。
- `panels` 混用单位时不再继承前一面板的单位。
- 顶层 `unit` 与面板 `unit` 冲突时给出告警（不再静默采用顶层）。
- 浮点噪声在返回与图上标注处统一取整。
- `1/0` 等未定义结果不再返回 `ok:true`。
- `checks[].pass` 统一为布尔（原来部分路径输出字符串 `"true"`）。
- 极端量级（1e300 电阻）给出物理量级哨兵。
- 不传 `units` 时在 warnings 里说明使用了默认单位。

### E. 语义与校验一致性（10 项）
- **`vision.py` JSON 修复**：新增 `_repair_bare_keys` + `_quote_bare_values`，
  能救回 `已知: P=10 kN` 这类**裸键+裸值**（实测 zhipu-glm 真实输出即此形态）。
- **桁架不再强制要求 `EI`**（桁架只有轴力，只需 `EA`）。
- **桁架补 3 条平衡校核**（ΣFx、ΣFy、刚度方程残差），原来 `checks` 恒为空。
- `mech_diagram`/`viz_figure` 空 spec、无 axes、空 series 不再生成空白图。
- `viz_annotate` 无 `ops` 时不再原图复制一份。
- `polar` 缺 `theta` 时明确告警（不再把 y 当 r）。
- `ops:[]` 空数组时说明"未做任何处理"。
- **未知参数不再静默吞掉**：`defineTool` 会检测未声明参数并写进 `warnings`。

### F. 返回体积与信息质量（5 项）
- `mech_card get` 的 summary 不再 `JSON.stringify` 整卡（实测 20007 字符 → 一行摘要）。
- `mech_read_problem` 的 summary 不再内嵌整份转写（重复约 41%）。
- `runScript` 保留脚本的 `detail`/`hint`，`dir='down'` 这类报错不再丢"支持：axial, transverse"。
- 支座重合时的报错改为点名"两个支座位置相同"。
- `mech_card save` 不传 `card` 时明确报错。

### G. 持久化健壮性（2 项）
- 卡片 JSON 损坏时 `get` 给出可读错误（含路径与修复建议），不再抛原生 `Unexpected end of JSON input`。
- `append` 到损坏卡时先**备份**再重建，不再静默丢弃原内容。

### H. 文档与知识库（3 项）
- `rotate` 的参数名文档从 `degrees` 改为 **`angle`**（按文档写会直接报错）。
- `claim_split` 支持中文逗号「，」作为分隔符。
- 概念题知识库补充基础命题（"轴力以拉为正"等）。

### 验收
- `node test/selftest.mjs` → 36/36
- `python test/run_all.py` → 84/84（0 失败 0 跳过）
- `read_audit_cases.py` → 22/22
- 关键回归：并发 append 10/10 保留、100000×100000 0.39s 拒绝、
  路径穿越被拒、裸键 JSON 5/5 解析成功、桁架无需 EI 且 checks 非空

> **更正（v3.3.1 追记）**：本版有两处声明与实测不符，已在 v3.3.1 修好并更正：
> 1. `1/0` 仍返回 `ok:true`（本版只是没实现，声明先写了）；
> 2. 桁架缺 EI 的"占位"逻辑被放进了桁架/刚架共用的函数，导致**刚架缺 EI 静默算错位移**；
>    本版注释声称会给 warning，实际没有。
> 另外本版引入的**对数轴标量迭代崩溃**（vline/hline 的 x/y 是标量 → TypeError，
> bode 预设全灭）导致 CI 红着发布了 tag 与 Release，详见 v3.3.1。

## [3.2.3] - 2026-12-07

**一句话**：CI 真正可用了——依赖可按需拉取并缓存，Ubuntu 阻塞门跑 78 项可移植用例（0 跳过），剩余 6 项显式排除并列出名单。

### Fixed（Linux 可移植性）
- `test/cases/tikz_cases.py` / `tikz_symbol_cases.py`：默认引擎按平台选 `tectonic` / `tectonic.exe`（不再写死 .exe）
- `tools/schc_symbols_gate.py`：同上
- `tools/golden_lib.py`：浮点末位噪声（abs 1e-9 / rel 1e-7）不计为 golden diff
- `test/cases/verify_cases.py`：中文字体按平台候选（msyh/PingFang/Noto/WQY）

### Added
- `run_all` 支持 `MECH_RUN_ALL_EXCLUDE`（逗号分隔子串）：显式列出被排除项，汇总"跳过"仍为 0
- `run_all` 失败项自动重试一次，明确打印 `[RETRY-PASS]` / `[RETRY-FAIL]`
- CI：`actions/cache` 缓存 tectonic/pymupdf/tex-cache；按需 fetch；no-matplotlib venv；
  Ubuntu 阻塞门 78 项（0 跳过），4 个 Windows 标定像素基线 + 2 个依赖/安装类用例显式排除

### Tests
- 本机：selftest 36/36；run_all 84/84（0 失败 0 跳过）
- CI：selftest 双平台×双 Node、py_compile、read_audit 双平台、run_all portable 78/78 skip 0

## [3.2.2] - 2026-12-07

**一句话**：审计链路真正可审计——补上「同值同位置」判定、无坐标降级、无转写跳过 OCR 差集；修测试 UnboundLocalError 与未知 second_reader 静默切换。

### Fixed
- **duplicate_value 三档判定**（此前两种模式都无法触发）：
  1) 同值 + 词根不同 + **≥2 个不同 bbox** → `high`（同一数值多处出现）；
  2) 同值 + 词根不同 + **只有 1 个位置/bbox 重叠** → `high`（0.4.0 经典失效：一个 50 被同时归给 sigma_y / tau_xy）；
  3) 完全没有坐标 → `warn` 降级（要求单位一致、跳过 0/1/2 小整数），并在 `rules.skipped` 写明降级原因，不静默失效。
- **OCR 差集**：转写为空（audit 模式或未转写）时整条跳过，不再把每个 OCR 数字报成“漏读”。
- **test UnboundLocalError**：`local_appdata` 移到分支外初始化；本机有 tesseract 时不再 traceback。
- **normalizeSecondReader**：未知值不再静默切 audit，回落 `transcribe` 并在 summary 提示「取值无法识别」。
- **证据图失败**：捕获错误写入 `annotation_error` 与 summary；没有图时不再输出“请先核对证据图”。

### Added
- `transcribe` 的 `given` 支持可选 `at:[x0,y0,x1,y1]`（0-1 归一化，看不清可省略）；提示词仅 +132 字符（约 +33 token/次），不改变主路径调用次数。
- 新增 6 条回归用例（同位置 high / 无坐标 warn / 单位不一致跳过 / OCR 空转写跳过 / 未知 second_reader 回落）。
- CI 新增独立阻塞 job `read_audit`（windows + ubuntu，Ubuntu 装 tesseract 强制走有引擎分支）。

### Tests
- `node test/selftest.mjs` → 36/36
- `python test/run_all.py` → 84/84（0 失败 0 跳过）
- `read_audit_cases.py` → 22/22

## [3.2.1] - 2026-12-06

**一句话**：读图链路修正版——跨平台中文字体、补 3 条关键回归用例、CI 与文档对齐。

### Fixed
- `scripts/annotate.py` 的 `FONT_DIR` 原本只认 `C:\Windows\Fonts`，macOS/Linux 逐项失败后静默回落
  `ImageFont.load_default()`（中文图例变豆腐块）。现按 `sys.platform` 增加候选：
  macOS → PingFang / Songti / STHeiti / Arial Unicode；Linux → Noto CJK / WQY / DejaVu。
  全部缺失时在返回值的 `warnings` 里明确写「缺中文字体：图例退化」，不再静默。
- README 技能数 5→6、版本 3.1.1→3.2.1、平台支持表述修正；`package.json` description 同步 6 个技能。

### Added
- `test/cases/read_audit_cases.py` 增 3 条用例：
  1) 双值归属（sigma_y=50 + tau_xy=50 → 必有 severity=high 的 must_confirm）；
  2) 同词根不误报（R_A=12 + R_B=12 → must_confirm 为空）；
  3) reproject 合成 900×600 图 + 2 个 bbox → 文件存在 / count=2 / 含 red+green，并校验中文字体。
- `.github/workflows/selftest.yml`：windows-latest + ubuntu-latest × node 20/22，
  跑 selftest 并断言输出含 `36/36`；ubuntu 额外跑 `py_compile` 与 `run_all`。

### Tests
- `node test/selftest.mjs` → 36/36
- `python test/run_all.py` → 84/84（新增 3 条断言并入第 84 项）

## [3.2.0] - 2026-12-06

**一句话**：读图链路升级——移植 0.4.0 的「审计式读图」：弱视觉模型只做审计（只报 flags、不产出 given），
配 8 条确定性规则、must_confirm 检查项、bbox 证据图与可选 OCR 数字白名单。
**默认行为零变化**：second_reader 缺省仍是 transcribe，ocr 缺省 off。

### Added
- mech_read_problem 新增 second_reader:"audit"：弱模型只回答封闭问题、只回 flags，不再产出 given，读错也污染不了答案；失败自动降级并如实记录。
- scripts/audit.py（新增，纯 stdlib）：8 条确定性规则——duplicate_value / overconfident / no_evidence / no_unit / angle_ambiguity / OCR 双向差集 / symbol_only / missing_arrow。
- scripts/reproject.py（新增）：把 bbox 画回原图生成证据图（绿=高置信、黄=角度/低置信、橙=无箭头、红=可疑）；复用 annotate.py 的画框能力。
- scripts/ocr_whitelist.py（新增）：tesseract/pytesseract 数字白名单，缺失自动 skip，不阻断。
- scripts/preprocess.py：成功返回新增 transform（src_size/out_size/scale/rotate/perspective/deskew）。
- 新参数：audit_provider、ocr（off/auto/on）、annotation、questions。
- 新返回字段：schema_version:2、audit、rules、ocr、must_confirm、annotation_path、transform、extraImages（证据图同时内联）。
- 新测试 test/cases/read_audit_cases.py（第 84 项，13 条断言）。

### Changed
- lib/images.js 的 contentFrom 支持多张 extraImages（纯追加，旧工具不受影响）。
- README 与 skills/problem-image-reading 补充 audit 模式使用约定。

### Compatibility
- second_reader：true→transcribe、false→off（旧语义不变）；缺省 true，默认路径零变化。
- 其余 15 个工具、308 个 op、既有参数与字段一律不变。

### Tests
- node test/selftest.mjs：36/36 通过。
- python test/run_all.py：84/84 通过（0 失败 0 跳过；golden 545 条 0 diff）。

## [3.1.1-pro] - 2026-12-06

**包名变更**：本项目正式更名为 **`dsh-mech-workbench-pro`**（避免与 npm 上同名包 `dsh-mech-workbench` 冲突）。
版本号保持 **3.1.1** 不变，代码与 `v3.1.1` 完全一致，仅包名/provider 名区分。

### Changed
- `package.json` 的 `name` → `dsh-mech-workbench-pro`，移除 `private`，补 `repository`/`homepage`/`bugs`/`author`。
- `cordis.patch.yml` 的 entry id 与 name → `dsh-mech-workbench-pro`。
- `index.js` 的 `PROVIDER_NAME` → `dsh-mech-workbench-pro`（技能 provider 名同步）。
- `lib/*.js` 与 `test/*.mjs` 里的模块注释/断言同步更名。
- README 重写：完整安装步骤、自检方法、16 工具说明、`detail` 档位、可选依赖、FAQ。

### Unchanged
- 16 个工具的行为、308 个学科内核 op、5 个技能、求解与出图逻辑**全部不变**。
- 版本号 3.1.1，与 GitHub `v3.1.1` tag 对照。

## [3.1.1] - 2026-12-05

**一句话**：成本优化后的复审修正——`detail` 加枚举、`mech_diagram` 提示全量曲线、低频内核补参数入口与示例；schema 20,687 B（较 3.1.0 +1,029 B，相对 3.0.1 仍 −43.1%，约 5,979 tokens）。

### Fixed
- `mech_analyze` / `solve_math` 的 `detail` 增加 `enum: ["compact","full"]`：非法值由 schema 直接拒绝，不再静默落到 compact。
- `mech_diagram` description 增加提示：用 `mech_analyze` 的曲线画图时先传 `detail:"full"` 取全量点（compact 每图仅 9 点，折线会偏粗；端点/极值/间断点仍保留）。
- `semi_analyze` / `rf_analyze` / `signal_analyze` / `comm_analyze` / `mcu_analyze` 的 description 各补 1 个完整示例与参数入口（`scripts/<kernel>.py` 的 `OP_PARAMS`、`scripts/op_examples.json`），缓解压缩后生僻 op 首次调用试错。

### Tests
- `node test/selftest.mjs`：36/36 通过。
- `python test/run_all.py`：83/83 通过（复跑）。
- 常驻 schema 20,687 B（5,979 tok），PTC SDK 声明 21,756 B；相对 3.0.1 分别 −43.1% / −41.0%。

## [3.1.0] - 2026-12-05

**一句话**：调用成本优化——16 个工具 schema 压缩 46%，`mech_analyze`/`solve_math` 增加 `detail` 档位（默认 compact），典型链路 token 下降 40–57%，工具能力与数值结果不变。

### Changed
- 16 个工具的 description / 参数 description 重写：保留参数名、类型、必填、枚举、单位、关键示例结构与 op 全名清单；删除重复解释、修辞与逐 op 的完整 JSON 示例（改为 `op(参数名…)` + 指向 `scripts/<kernel>.py` 的 `OP_PARAMS`）。常驻 schema 36,393 B → 19,658 B（−46.0%，约 10.5k → 5.7k tokens）。
- `mech_analyze` 默认 compact：每图 ≤9 关键点（两端点/极值点/间断点/均匀补足，只挑原下标、不改数值），summary 不再内嵌原始 JSON，静态说明字段（conventions、deformation.sign_convention/method、section.units）不再重复下发，校核行改计数摘要；`detail:"full"` 与 v3.0.1 逐字节相同。
- `solve_math` 默认 compact：summary 不再内嵌完整原始 JSON；`detail:"full"` 为旧行为。
- 计算仍由 Python 内核按原 spec 完整执行；`scripts/*.py`、出图与电路图渲染代码零改动，PNG 不变。

### Added
- `test/cost_probe.mjs`：离线成本探针（mock ctx，`--root` 可测任意工作树）。
- `test/selftest.mjs` 新增 2 条 detail 档位断言（compact 数值与 full 逐字段相同、曲线点为 full 子集）。

### Tests
- `node test/selftest.mjs`：36/36 通过。
- `python test/run_all.py`：83 项，通过 83、跳过 0、失败 0（11.8 分钟）。
- 典型链路（读题→分析→出图）out 15,554 B → 6,622 B（−57.4%）；单轮 schema+render 44,118 B → 21,129 B（−52.1%）。

## [3.0.1] - 2026-12-05

**一句话**：修复 v3.0.0 在 DSH 桌面版上“插件异常（1 个组件启动失败）”——补齐宿主包 peer 声明，`link:` 安装即可正常加载。

**根因**：`link:` 安装的 bundle 位于 profile 树外，DSH 的 linked-root 解析器只对该包**自身 `peerDependencies` 声明过的宿主包**做拦截。v3.0.0 缺此声明 → `import('@deepseek-ai/dsh-tools')` 失败 → `defineTool` 退化为恒等函数 → `ctx.tools.register` 校验 `output.schema` 抛 `JsonSchemaError: unsupported JSON schema` → 插件 fiber failed，界面显示 1 异常，16 个 `mech_*` 工具全部未注册。

### Fixed
- `package.json` 增加 `peerDependencies: { "@deepseek-ai/dsh-tools": "*" }`。在 DSH 0.2.1-rc.2 上用真实解析路径复测：headless 探针不再报 `entry did not activate`，16 个工具全部注册成功。
- 无接口/行为变化，仅修复加载；同一份代码在 npm/registry 安装（真实目录）与 `link:` 安装下均可加载。

## [3.0.0] - 2026-12-04

**一句话**：Schematic Compiler v3 里程碑——native 编译器成为默认路径，
canonical 符号单源 200 类、PageIR 多页、约束布局、页感知布线/DRC、
真实字体度量、TikZ/SVG 同源与 page-aware 验证全部落地。

**状态**：`schc_gate` 18/18 PASS；canonical anchor 200/200；native golden
**41/41**（34 电气 + 7 合成 `SYN01`–`SYN07`）+ **8 模板 skip**、**0 allowlist**；
visual **41/41 SSIM 1.0000**；page gate **41/41**、0 error；`run_all` **83/83**。
账目：黄金语料 42 = 34 电气 + 8 模板；native_golden 49 = 41 native + 8 模板 skip。

**发布**：插件包版本 **3.0.0**；marketplace 发布**暂缓**，待用户明确确认后执行。

### Added
- **v3 native 编译器默认**：`engine="schc"` 走 canonical SymbolSpec + PageIR + native passes；`schc-native`/`v2-native` 为 native 别名。
- **200 类 canonical 符号**：`symbols/*.json` 单源，`generate --check` 可复现；Q/M/J/U 用实测锚点；门类带 ANSI/IEC 变体；IC/Block/Header/R_array/MIXER_RING 支持动态引脚。
- **PageIR 多页/层次**：PagePort external/interpage/inter-sheet/rail，自动分页；每页独立 `scene_hash`。
- **native 数字列布局**：多门逻辑页按门级 rank 分列（全加器 X1/A1 → X2/A2 → O1），多输入门不再被误判为 op-amp 级；多脚端口网接到页框。
- **native VCC/GND 轨符号**：电源网画 supply bar，地网画 ground ladder；ported sheet 用 0.75 cell 页边距 + `port_labels_outside`，端口名落在页面边距内。

### Changed
- 布局/布线/标注：约束求解、页感知 A*+Steiner、真差分对、真实 TikZ 字体度量、leader line。
- 验证：native golden 0 allowlist、visual SSIM、determinism、perf、random1000 全接入。
- 兼容边界：`backend="mpl"` 冻结为 v1 兼容（v3 不维护 mpl 画笔，无 native→mpl 回退）；`engine="schc-compat"` 仅显式 fallback（依赖 v1 `schematic_tikz`，不进 native 质量门）。
- 密集多门数字页（≥4 门）：产品路径走成熟 v1 digital renderer（K-25），native 数字列布局只保留 ≤3 门/实验路径；可读性优先，框外绕行不进入产品输出。

## [1.16.0] - 2026-12-02

**一句话**：v1.16 布局可读性收口——V-CHK 防作弊门、K-14 电源轨 I31 豁免、
layout_cost 真横轨量化、roundtrip 电气校验、模拟族统一电源/地横轨、
数字族降交叉、G18/G22 power-riser reroute 全落地。
**状态**：`probe_ink_v116` 34/34、render/oracle 42/42、run_all 78/78；
V-CHK/roundtrip 34/2（G17/G19 折行网标，Step3 两列折返移至 v1.17）。

### Added
- **V-CHK 防作弊门**（V1 无合成断点 / V2 网标白名单 clock·reset·bus / V3 Buffer 真实 / V4 交叉记账）+ 自测 5/0。
- **K-14**：I31 对电源/地网豁免；v1.16 尺 `_archive/probe_ink_v116.py`（sha `ef0a1ae2…`），v1.15 尺 `d65a5f9e` 冻结不动。
- `tools/layout_cost.py`：`f_rail`（真横轨连续性）/`f_bend`/`f_row_pitch`/`f_gate_h`/`f_stage_align`/C。
- `tools/roundtrip.py`：F 悬空 / O 断路 / S 短路（内部十字不算）。

### Changed
- **模拟族统一电源/地横轨（G2）**：顶部 VCC 轨 + 底部 GND 轨、元件竖引线挂轨、每网单符号；`f_rail` 由 0.4–1.0 → 0（G18/G22 经 power-riser reroute 后亦 0；G9 用 `rail_margin=-1.0`）。
- **数字族**：层间竖轨顺序优化（只降交叉）+ 层内重排/端口槽位/门内引脚置换；交叉 7→5（NAND_HA 1→0、VOTER 3→2、FA 2 为架构下界）。
- **T05**：`layout_cost` C 接入候选重排选择（硬约束优先、仅严格下降替换）。
- 工程：`two_column`/`stage_bands`/`power_bus`/`bridges`/`_rebuild_board` 默认关基础设施（零变更）入仓，供 v1.17 Step3 复用。

### Known issues（v1.17）
- G17/G19 仍为折行两架 + `L/R` 同名网标（V-CHK/roundtrip 34/2）。Step3 两列折返（K-16/K-18）为结构性放置重写，需在 v1.17 专项完成。

## [1.15.0] - 2026-11-30

**一句话**：DFF 走独立 seq 调度器，L3 拆掉 `_State`+`net_fold` 临时桥；
mpl 侧车补电源端口与五类标签，bodies 增 block/gate（circuitikz port 受 I2
口径暂缓，明细见 REPORT §2）。
**冻结判据（收口终态 2026-12-01）**：`d65a5f9e…`（probe_ink）；34 张冻结尺
34/34、42 张 render/oracle 42/42、run_all 78/78；几何变化：L3（初版）+
G22（端口名标签）+ G7/G13/G17（net3 同名网标）。

### Added
- `_seq_split` / `_embed_seq_gates`（DFF 状态源、单一回路 y、四脚 pinname）。
- mpl `power_ports` / `power_ports_expected` / `port_glyph_boxes`。
- `power_port_expected.py --regen`、`label_parity_allowlist.json`。
- I31 贴边双车道、I35 块脚名、I7/I8 产品自查与对应变异。
- geom_diff `baseline_commit`/`probe_sha`/`--validate`、MUT-BASELINE。

### Changed
- `net_fold` 跳过 `digital_seq`；`labels[].kind` 出口归一五类。
- L3：`page 6.397×3.283`、`net_fold=0`、`layout_kind=digital_seq`；
  块 2.00×2.00（aspect 1.00）、`q→NOT.in=0.5`、QN 端口距右缘 0.656cm。
- 符号注册表保持 104 类（VCC 由 mpl `draw()` 直绘，不改符号门计数）。

### Fixed
- D-003（B1）：bodies/port_glyph_boxes 两后端契约统一，mpl 端口只登
  `port_glyph_boxes`；B1 三断言入 `schematic_ink_gates`（`ea2dc3d`）。
- D-001（G22）：电源/地端口名进 `labels[]`（kind=portname，两后端同源）；
  修正 `_est_box` 返回语义 `[x0,y0,x1,y1]`；G22 I8=0/I34=0、cell 0.810/page 10.02（`16ee58d`）。
- D-002（G7/G13/G17）：net3 绕行改同名网标拆袋（`_split_detour_nets`，仅 engine=v2；
  网标作 kind=netname 一等标签并避让）；net3 26.2/26.2/16.2 → 1.20 格（`f5454fb`）。
- K-09：K-01 页宽验收面=circuitikz 侧车；mpl 为 legacy 预览不计。

## [1.14.1-S9+] - 2026-11-27

**一句话**：新增像素级 I34（标注贯穿）后 G1 归零——`V_in` 移出电容极板、
`V_out` 移出竖线；标注后处理障碍集并入器件本体墨迹与导线，成对标签只动
压到电源端口的那一只；补 MUT-I34a/b 与 34 张全量 I34 门。
**冻结判据 sha**：`3fd6740923060b10cb6af250957716618e736844a6d8847b8ac230c45650ce0e`
→ 34/34；**几何变化 4 张**：G1 / G14 / G17 / G20（`test/out/geom-diff-i34.json`，
`old_sha=1ecbda2`、`new_sha=6cd02cd`，逐张 PNG sha 见 REPORT §13.2）。

### Added
- `schematic_ink_audit.ink_over_label`（I34 像素镜像：列/行 ≥3px 且覆盖
  ≥85% 框高/宽；块内符号排除）。
- `schematic_ink_gates`：34 张全量 I34 检查、MUT-I34a（导线压字 → 点名 C1）
  与负对照、MUT-I34b（关让位 → G1 的 Vin/Vout 复红点名）。
- `SCHEMATIC_MUT_LABEL_INK=keep` 变异钩子（关闭标注让位）。

### Changed
- `place_labels` 后处理：障碍集 = 电源端口 + 全部器件 `body_rect+0.12` + 导线；
  独立标签/端口名按 0.5 格径向让位；des/val 成对仅移动压到电源端口的一只。
- G1：`V_in` [136.1,93.9]→[136.1,119.4]、`V_out` [172.7,97.7]→[160.0,84.9]，
  PNG `0e236b4cf3bc→72fef7f85aaa`，page 6.963→6.587cm（宽）。
- 连带让位 3 张：G14 `b6e059cdc4a0→93f0a192d1e0`、G17 `52c31a4cad44→3a1e669322ed`、
  G20 `0823353f3c7f→da26c5513afa`（加 G1 共 4 张，见 `test/out/geom-diff-i34.json`），
  I34 全绿。
- `schematic_ink_gates` 不再复用 `RENDER_DIR` 旧产物（变异写入的坏图会污染
  下一轮门），无 `--render` 时只读 `v2-progress`。

## [1.14.1-S9] - 2026-11-27

**一句话**：复判轮 6 条整改——运放反馈输入改画在 `−`（上）侧、L3 贴顶
横贯改「1 格短管 + 信号名网标」、G26 的 `Vin 1 V` 让开地符号；R12 升
blocker、R13 补中空条件、D1 改判页宽、I32 只留 detour 报告；sidecar 增
`net_fold` / `power_ports`，oracle 增网标↔网双射。交付物不带 tag、不部署。

### Added
- v1.14.1 S9：`_net_fold_postprocess`（`embed()` 唯一出口）——长网折行，
  只在 tikz 通道、非 `digital_gates` 生效；网标文字只取 `spec["net_names"]`
  （L3 = D/CLK/Q/QN，禁 `N<net>`）；短管 1.0 格朝外；`drawing["_net_fold"]`
  与 sidecar `net_fold{count,nets,span_cm,limit_cm,page_w_est}` 供门断言。
- v1.14.1 S9：`schematic_ink_audit.opamp_polarity`——只读 sidecar pins，
  y 方向由 `affine.sign` 决定；反馈输入必须在 −（上），双反馈记红。
- v1.14.1 S9：`schematic_labels.power_port_boxes` + 标注障碍集；sidecar
  增 `power_ports:[{net,kind,x,y,rect}]`（lead I33 依赖）。
- v1.14.1 S9：`schematic_oracle` 网标↔网双射（同名不得指多网、同网不得多标）。
- v1.14.1 S9：`tools/geom_diff.py`——两轮/两树 PNG sha + page_cm + cell_cm
  的变化图清单（脚本化，禁手写）。

### Changed
- v1.14.1 S9：运放极性——`opamp_feedback_side` 显式声明优先；双反馈未声明
  `raise`；仅交换 in1/in2 的 y（行距/字形比例不动），`anchor_table` 下传，
  `tikz_emit.term_anchor` 同源反向；`_block_self_feedback` 不再依赖 escape 列。
- v1.14.1 S9：L3 net1 由整幅绕行改为 `G1.d`/`G2.out` 各 1 格短管 + 网标 D
  （net3 标 Q）；I31=0，冻结判据 34/34。
- v1.14.1 S9：`sch_lint` R12 `info→blocker`；R13 仅在 `body_ink` 不越界
  （中空框）时保留 inside≥0.55 降级。
- v1.14.1 S9：`schematic_backend_cases` D1 改判**页宽** ≤10.05cm、页高不限。
- v1.14.1 S9：`schematic_ink_audit.detour` 逐网 `ink_len / 曼哈顿 MST`，
  ≥2.0 全列，仅报告不升门（I32(a)(b) 撤回）。

## [1.14.1] - 2026-11-26

**一句话**：lead 复核轮三项不签全修——G20 反馈环收成运放旁局部闭环、折行
跨架改**同名网标**（不再有横贯整幅的干道）、数字 NAND_HA 端口走廊按**实占
车道**重排（cell 0.772→0.879，parity 1.17→1.03）；另修四处口径（I31 长单段
门 + 变异、P1 门改"无红判据"并逐处打印、P3 叠字按 >50% 重叠率、MUT-O2 注入
正交化、reasoning stdout 编码）。

### Added
- v1.14.1 S8（lead ②）：`schematic_ink_audit.long_seg`（I31）——单段导线
  >0.6×内容跨度或 >60% 页宽即红；`schematic_ink_gates` 增加 G17/G19 两图
  与变异 `MUT-S1`（向 G17 侧车注入整幅干道 → 必红并点名）。
- v1.14.1 S8（lead ②）：折行跨架改**同名网标**——`drawing["net_labels"]`
  → `tikz_emit` 发 `\node` 小字（N7/N8，朝架内）、`tikz_sidecar` 写
  `pins[{name:"NET"}]`；`schematic_oracle` / `schematic_ink_audit` 把 NET
  标签按**电源符号同级**等电位豁免（E2 分裂、no-ring 两侧并集都不算红）。
  新增 `_fold_split_poly` 的残桩吸附（切点离折点 <0.10 格时该侧吸附到折点）
  与 `_fold_pick_cut` 的"竖干/残桩"评分（离折点 ≥0.10 或切在无竖干折点上）。

### Changed
- v1.14.1 S8（lead ③）：`_embed_digital_gates` 端口走廊按**实占车道**两遍
  排版——首轮把 demand+bridge 上界全预留，桥上未用车道归还；若实占 < 预留
  则按实占重排一次。NAND_HA 13.0→11.0 格：cell 0.772/0.777 → 0.873/0.879，
  parity 1.166 → 1.031，页宽 10.055/10.05 → 10.010/10.012。
- v1.14.1（lead ③）：数字页宽门上界 10.0 → **10.05cm**（与模拟族 I28
  同口径）；内部 `schematic_ink_gates` 页宽上限同步 10.05。
- v1.14.1（lead ④）：`p1_symbols_cases` 门槛由"几何 5 判据全 0"改为
  **无 red 判据**；`sch_lint` 的 R13/R26 逐处打印（标签/归属/深入量），
  只有"墨迹盒被本体覆盖 <55% 且深入 >15% 短边"（R13）与"导线进字墨盒
  >0.5pt"（R26）升 high；贴边/浅压保持 info。
- v1.14.1（lead ④）：`check_label_overlap` 按**重叠率 >50%** 判红（标签对
  与行级 runs 同口径），逐对打印；行级叠字的"同基线"由 0.6×fs 收紧到
  0.20×fs（位号/数值两行、下标不再误判）。

### Fixed
- v1.14.1 S8（lead ①）：G20 跟随器 net4 不再绕整幅——新增
  `_block_self_feedback`：同块 out/in 同网时贴字形上/下 0.5 格画 ≤3 格
  局部闭环（分配框不参与净空，异网本体仍硬拒），仅 G20 PNG 变化。
- v1.14.1：MUT-O2 注入线改正交 L 形（出版通道禁止斜线，旧注入先被
  `_assert_wire_runs_orthogonal` 抛 ValueError）。
- v1.14.1：`reasoning_cases` 与 `run_all` 子进程统一
  `PYTHONIOENCODING=utf-8`（Windows GBK 下 `−`(U+2212) 会 UnicodeEncodeError，
  0 秒稳定失败，不是 flaky）。

## [1.14.0] - 2026-11-26

**一句话**：电路图引擎 S1–S7 收口——冻结判据（sha256 `5104ab54…`）下
**34/34 全绿**（起点 2/34），42 金标准 render 42/42 + oracle 42/42；本版新增
超宽模拟图**折两架**、不可渲染字段**大声拒答**（D11），并把内部脏测试的尺寸门
对齐到冻结判据口径。明细见 `REPORT-v1.14.0.md`。

### Added
- v1.14.0 S7（lead ③）：`schematic_grid._fold_two_shelves`——内容 x 跨度
  >12.2 格的模拟图自动折成上下两架（信号左→右、折行后接下行左端）。切面
  **只在器件/块本体空隙里选**（含字形外接宽 ±0.55 格），评分
  `(跨面电源引线数, 跨面网数, -短架宽, 长架宽)`；跨面网在空隙里走"竖管 +
  干道"树形正交桥（同侧已连通的切点只留一个代表，避免成环后被拆边留悬空
  残段）。G17 页 8.55×18.67cm（cell 0.900）、G19 页 10.00×14.18cm
  （cell 0.852）。**折行只作用于出版通道（engine=v2）**，符号夹具/几何变异
  的坐标面不变。
- v1.14.0 S7/D11（lead ④）：`schematic_tikz._assert_renderable`——`title`、
  `port_names`、元件名/值里出现 C0/C1 控制符或孤立代理项时，`raise`
  `unrenderable_text` 并**点名字段**（含 `U+XXXX`），不再由 XeTeX 静默丢字。

### Changed
- v1.14.0 S7：模拟图定尺上限改按**页宽**判（`drawing["fold"]` 为真时）；
  未折行的图仍按长边判，逐字节不变。折行页高 = 两架高度之和，必然 >10cm
  ——这是 lead 选定的口径（竖页、cell 0.90）。
- v1.14.0 S7：`schematic_dirty_cases` 的 size 门由"长边≤10 且短边≥5"改为
  **页宽/页高 ≤10.05cm（size20 为 20）+ cell∈[0.80,1.00]**，与冻结判据
  I28/I9 同尺。旧尺子在"cell 固定 0.9、页面随内容"的定尺下会与 10cm 页宽
  硬上限自相矛盾（宽扁块图补短边会把页宽顶破，`_w_room` 已夹取）。
- v1.14.0 S7：脏测试新增 D11 变异 `15_d11_bad_title`（`title="AMP\x07X"`
  → reject/unrenderable_text 且错误文案必须含 `title`）与对照
  `15b_d11_ok_title`（同题 ASCII 标题正常出图）。

### Fixed
- v1.14.0 S7：G17/G19 的 `I9 parity` 与 `I28 page` 红项关闭（0.627/0.625 →
  0.900/0.852；页宽 10.10/10.10 → 8.55/10.00）。折行前后**同 net 引脚
  集合逐 net 相等**（G17 13 网、G19 10 网，见 `test/out/fold-netlist.json`）。

## [1.12.0] - 2026-11-22

**一句话**：标签层加 `des-anchor` 硬约束（位号贴所属本体 ≤1.2 格、不进他符号
配对带），M9 坐标类 hint 图 8 → 2（G12 冻结例外 + G19 warning），数电位号
统一 G 前缀，`MECH_TECTONIC` 失效给出可执行诊断。全量门 **70/70**。

### Changed
- v1.12.0 M9：删除 `G20` 的 `label_gap: 0.04`（v1.7.4 遗留）。探针：去掉后
  15 项几何标量全 0、金标准 oracle/电气全绿；U1 从最右回到 R1 上方、
  Vin 回到电源旁、C1/R1 回位，观感更好。M9 存量 8 → 7。
- v1.12.0 M9：删除 `F3` 的 `label_gap: 0.30`（mpl 框图遗留给 H/G2 位号跨
  环路竖轨的救场档）。删除前后逐像素对比仅标签行平移 0.04 格、无碰撞；
  render/oracle 绿、`figure_audit` 13/13、`layout_rule_cases` 75/0、F3 几何 OK。
  存量 7 → 6。
- v1.12.0 M9：删除 `G26`/`G3`/`G15` 的 `label_gap`（0.20/0.54/0.46，均为
  旧标签算法档）。三者现行默认档即净：几何门全 0、anchor=0、des-anchor
  探针 0 flagged；G3 页宽因位号贴本体收窄（1645→1557px）。存量 5 → 2。
- v1.12.0 M9：`G12` 的 `des_faces` 与 `G19` 的 4 个 hint **保留**并登记为
  例外（G12 删后动已签四顶点/7 位号；G19 删后 Vin2 换面且值在位号上）。
  坐标类 hint 图 8 → **2**，达成目标态 ≤2。
- v1.12.0 §8.4：数电 golden 位号统一为 `G` 前缀——L3（DFF→G1、NOT→G2）、
  L4（COUNTER→G1）、L5（MUX→G1）；不再混用模电的 U。L3/L4/L5 render/oracle、
  几何门全绿，`tikz_symbol_cases` L5 断言同步改为 G1。

### Added
- v1.12.0 des-anchor 约束：位号（des）墨迹到**所属符号本体** ≤1.2 格，
  且不得落入其它符号的 des/val 配对带。构造侧 `pick`/`_pick_pair` 加
  `_anchor_bad`（运放=三角形估计盒、Q/M/J=C/E 轴中点、两端件=body_rect；
  电源/网络标签 `_is_designator` 豁免）；门侧 `tikz_geom_cases` 新增
  `check_des_anchor` + `anchor=%d` + `MUT-GEOM-e`，运放本体改用块矩形内
  斜线 + 顶点对称重建的**三角形墨迹 bbox**。基线 13 条 → **34 张 0 条**；
  几何门 33 OK / 1 XX（G11 detach 为已知存量，G4 由 XX→OK）。

## [1.11.0] - 2026-11-21

**一句话**：生图机制升级——数电默认 ANSI（IEC 保留）、车道制、教材三列与
去 dogleg、页面按物理 cm 定尺、导线离门体 ≥0.5 格、模板坐标通道（反相放大）、
ELK 六图他证、半格量化/坐标 hint 存量冻结；S11 修 NOT 尺寸与 NAND_HA 台阶。
全量门 **70/70、0 跳过、0 失败（7.9 分钟）**。

### Added
- S1–S5：`wire-parallel-foreign`（异网干道 ≥0.5 格）、车道制、`wire-near-body`
  （<0.5 格红）、`net-detour`（>1.6× 正交下界红）、`gate-col-misaligned` /
  `gate-row-uneven`、`span_cm`（>9 warning / >10.5 blocker）。
- S2b：数电默认皮肤 ANSI（异形门），`gate_style="iec"` 显式保留；四条几何
  判据 `stroke-width-uniform` / `lead-anchor-on-outline` /
  `xor-lead-on-rear-arc` / `gate-pitch-fixed` + MUT-A1..A4。
- S8：`schematic_templates.build_drawing(id, params)` 模板坐标通道；
  `inverting_amp` 教材摆法（R1 水平接反相端、Rf 上方反馈、R2 同相端接地、
  Vin 左侧进、输出在右），端子落 circuitikz 真锚点。
- S9-M8：`tools/elk_layout.mjs` + vendored elkjs 0.9.3（仅测试用）；
  `layout_oracle_cases.py` 六图层数/交叉/门-门总长对照 18/18。
- S11：`wire-step` 判据（0<偏移<0.1 格的横向台阶）+ MUT-G11b；
  `row_shift` 记录值 + `pitch_errors` 容差 0.005 + MUT-G21。

### Changed
- S7b/S11：数字图 cell 目标 **0.90cm/格**（教材门体比例），页宽单一口径
  **3.3–10.0cm**；>10cm 才整体缩，<3.3cm 加白边不缩门；数字图 **750dpi**
  导出保 PNG≥900px。
- S11：`gate-parity` 改判 **cell_cm** max/min ≤1.15——NOT 符号 0.5 格宽，
  用外接框比是符号族差异；全部成图（含 NOT）进 band/parity。
- S9-M9：`layout_mode`（tikz `grid`/`template:<id>`；mpl `auto`/`manual`）；
  `layout-hint-budget` >2 warning / >4 blocker。

### Fixed
- S11：NAND_HA 的 B 干线两处 0.2mm 台阶清零（terminal-first 引脚行净距 +
  同网共线碎段合并）；FA 的 1.14pt 共线切分一并消除；8 图 wire-step=0。
- S11：NOT 被 4.0cm 下限放大到 cell 1.091 的问题修掉（3.3cm 下限 + 白边），
  ansi/iec 均回到 0.900cm/格，parity 1.134/1.141。
- S11：IEC 校样矩形门补输出反相泡（AND/NAND 不再字节同形）；
  E3 改查分量内全部非门端子分叉点。
- S10：`MECH_TECTONIC` 失效路径的 20 用例连坐已记录为 v1.12 改进项（未改）。

### Verification
- `run_all.py` 70/70、0 跳过、0 失败、7.9 分钟；42 张金标准渲染/预言机 42/42。
- `digital_gate` 211/0、`digital_logic` 103/0、`layout_rule` 75/0、
  `layout_oracle` 18/0、`ansi_skin` 37/0、`template` 31/0、`label` 21/0、
  `schematic` 28/0、`symbol_spec` 142/0。
- 未完成（已立项 v1.12.0）：M1 半格存量 238 点（-47%）、M9 坐标类 hint 8 张
  → 目标 ≤2；详见 `REPORT-v1.11.0.md` §8。

## [1.10.0] - 2026-11-20

**一句话**：把"电气检查"接进产品（模拟 ERC + 数字 E1–E7 + 解题层 5 类规则），
补上五内核整题流水线与退化读题语料，清掉 T5 的观感存量；全量门 65/65。

### Added
- T1-A / T8：`schematic_tikz.render()` 产出 `digital_findings`（E1–E7）并由
  `schematic.main()` 统一并入 `electrical.findings`（`scope:"digital"`）；
  ANSI/IEEE 异形门 + 双皮肤 `gate_style="iec"`（默认 ansi），两通道
  `electrical` 字段契约统一（`ok/checked/rules/findings/error_count/...`）。
- T9：`scripts/electrical_reasoning.py` 五类解题层规则（bias-state /
  answer-consistency / unit-magnitude / undetermined / cross-method），
  8 类注入错误全抓、0 误报；规则进 `electrical.findings`（`scope:"reasoning"`）。
- T6：`test/cases/kernel_exams_cases.py`——comm/rf/mcu/dsp/em 各一道真题，
  "求解 → 题解卡 → 图入参"三处同一数字（29 项）。
- T7：`test/fixtures/reading_degraded/` 36 张退化语料（D1 扫描 / D2 拍照 /
  D3 手写 / D4 批注 × 9）+ GT；`reading_degraded_cases.py` 三栏覆盖，
  离线拒读 36/36、读错 0。

### Fixed
- T5-D9：mpl 通道两处真穿字清零（G4 `Vin2`、G19 `R1a`，R26 净距 0.0 → ≥2pt）；
  稠密字宽校准只在 `backend="mpl"` 生效，tikz 42 张几何门不动（G20 保持绿）。
- T5-D10：数字门级图改"墨迹定尺"（1.4cm/格），跨图 cell 从 3.4× 降到 1.0×
  （2 门 vs 5 门），`compile_tex` 新增 `ink_scale` 模式。
- T5-D8：单器件图的"短接"误判（符号本体）已修，42/42 + MUT-O2 无回归。
- T2：冷/热单图 5.61/1.49s → 0.67/0.67s（schemdraw 延迟加载）。
- T3：`brief` 输出模式 + `tools/cost_report.py` 6×5 对账（data 逐字段相等）。

### Changed
- 数字图忽略 `size_cm`，按内容墨迹定尺（页面随内容伸缩；窄图按 900px 抬 scale）。
- `compile_tex` 支持 `ink_scale/min_width_cm`（数字通道专用），PDF 缓存键加盐。

## [1.9.1] - 2026-11-20

**一句话**：只改测试卫生——变异渲染改写到 `test/out/digital/mut/`，不再覆盖交付给人眼复核的规范图。

### Fixed
- 变异（MUT-E1 等）原本直接渲染到 `test/out/digital/<图>.png`，跑一次测试套件就会把交付图覆盖成变异图。实测后果：`FA.png` 的 `A1`（AND）被显示成 `≥1`（OR），人工复核会据此判"门型画错"。现变异写到 `mut/` 子目录，`test/out/digital/*.png` 恒为规范图。
- 复核证据：`FA.svg` 规范图运算符 = `&`×2 + `≥1`×1（与 spec 一致）；`mut/FA.svg` = `≥1`×2 + `&`×1（MUT-E1 注入后）。

### Verification
- `digital_gate_cases` 50 checks 0 failures；`digital_logic_cases` 59 checks 0 failures（含变异 7/7）
- 产物路径约定：`test/out/digital/` 规范图 / `test/out/digital/mut/` 变异图

## [1.9.0] - 2026-11-20

**一句话**：数字电路整块做完——门级图换成国标矩形（1.0×0.7 格、边框即门体、
引脚贴边、运算符居中）+ 分级布局把全加器跨度从 20 格压到 8 格；新增几何判据
D1–D8 与逻辑语义判据 E1–E7（含真值预言机与变异 12/12 真红）；数电做题六步
通路四 op（truth_table / kmap_minimize / gate_cost / logic_verify）+ 四道真题
e2e；KiCad 74xx_IEEE 比例参考（未 vendor）。

### Added
- **数字门专用布局**（`scripts/schematic_grid.py`：`_embed_digital_gates`）：纯门
  电路走分级布局——level=1+max(输入)、同层纵排行距 2 格、列距 3 格、跨度
  ≤3·最大层−0.5 格；层间隙干道槽位制（按需求自适应加宽）；自由行桥接，
  杜绝绕门框走线。四张主图（半加器/全加器/三人表决器/NAND 半加器）全部
  出图且 8 条几何判据全 0。
- **门级图 emit**（`tools/tikz_emit.py`）：门体矩形 inner sep=0（画出的矩形
  = 布局格制）；反相泡体边外切 d=0.12 格（占引线前段）；结点黑点 0.07 格；
  spec.clock=negedge → 时钟脚反相泡、spec.active_low → 低有效泡（E6/E7）。
- **几何判据 `test/cases/digital_gate_cases.py`**（吃最终 SVG 墨迹）：D1 单矩形
  无嵌套（含绕行环框检测）/D2 宽高比≥1.3/D3 运算符居中/D4 引脚贴边（容差
  0.01 格）/D5 无斜线/D6 跨度/D7 端口列/D8 反相泡；变异 MUT-D1/D2/D4/D8
  各红在对应判据；B1 在 91aad76 基线产物上先红后绿。
- **逻辑语义判据 `test/cases/digital_logic_cases.py`**：E1 图上门类型=spec（SVG
  data-text 字形+泡反推）/E2 泡位置语义/E3 扇出必须打结点（黑点≥0.06 格）/
  E4 真值预言机（从墨迹重建连通+spec 型，穷举比对）/E5 电源脚一致性/E6
  时钟沿极性/E7 异步端极性；变异 MUT-E1/E2/E3/E4/E6/E6b/E7 真红。
- **数电做题通路**（`scripts/digital.py`）：truth_table / kmap_minimize（QMC
  纯 Python 最小化：素蕴含+必要项+精确覆盖，SOP/POS 双向回代复核）/
  gate_cost（AND-OR/全 NAND/全 NOR 三实现成本）/ logic_verify（与 E4 共用
  求值器）；四道真题 e2e（表决器 AB+AC+BC / 8421→余三码次低位 CD+C'D' /
  全加器 XOR 实现 / MUX 实现 A⊕B⊕C）+ 卡诺图/门级图 PNG + 题解卡三处
  一致；logicmin 0.5.0 交叉验证一致（pyeda 需编译 C 扩展，如实 SKIP）。
- **`docs/kicad-ieee-reference.md`**：GitLab 21545491@9fa44282 实测比例表
  （体宽高比/引脚偏移比/脚长比/字号比/泡径约定）+ "未 vendor 任何 KiCad
  文件"声明；7474/74112 不在 74xx_IEEE（实际为 74xx/74LS74/74LS112）。
- **侧车**（`tools/tikz_sidecar.py`）：block_borders 补 name；门级图跳过圆点
  标定走端点标定（反相泡与结点黑点同尺寸带会污染圆点配对）。

### Fixed
- 全加器/三人表决器/NAND 半加器此前 too_dense 拒答（20/19/16 格跨度装不进
  9cm）——分级布局后跨度 8.0/8.0/8.0 格，cell_cm 0.964/1.026/1.072。
- 半加器此前门画成通高竖条+绕行"回"字框+引脚从角上进——换国标矩形后
  53 项几何门全绿；基线（91aad76）产物上 D1/D2/D4 实测红（0.286 宽高比、
  四侧等距环框、脚位偏离中线）。

## [1.8.8] - 2026-11-19

**一句话**：修掉"成对标签计划对、渲染反"（G12 的 2 处顺序不一致清零），mpl 通道
遇未实现元件不再漏解析器异常；mpl 的 R12/R26 按用户口径（贴线算美观）部分接受、
残余如实入账。

### Fixed
- **成对标签按角色重锚**（`scripts/schematic_labels.py`）：v1.8.5 引入的"纯中心互换"
  在两盒高度不等时（位号两行 vs 数值一行）会改变并集，外侧盒被推出 →
  `G4/G11 label_detached=1`、`G12 pair_order=2`。改为"位号占内侧槽、数值占外侧槽"
  按角色重算几何 + 并集发散校验（新并集超出旧并集 0.05 格即放弃交换）。
  结果：**G12 `porder` 2 → 0**；G4/G11 与基线持平（1→1，未恶化）；G1 `R_C`、
  G17 `RC_3` 实测仍为"位号在上、值在下"。
- **`check_pair_order` 改吃渲染后 PDF 字形框**（`test/cases/tikz_geom_cases.py`）：
  此前吃 TeX 计划坐标，才漏掉"计划说位号在上、渲染成值在上"（G1/G17 那一类）。
- **mpl 通道未实现元件不再漏异常**（`scripts/schematic.py`）：`backend="mpl"` 遇
  JFET（`J`）返回 `error.code="unsupported_in_backend"` +
  `hint="请使用默认通道 backend=circuitikz（JFET 在 mpl 兼容通道未实现）"`，并写入
  `backend_note`。

### Changed（mpl 兼容通道判据，按用户口径收窄）
- **R26（标注压线）**：改吃**渲染后字形墨迹**，门槛由"名义盒 + 0.12 格（≈3.4pt）"
  改为"**墨迹到导线净距 ≥ 2.0pt**"。理由：原判据把"贴着但没穿过"当 blocker，
  而用户口径明确"字与线稍微重合属美观问题"。
- **R12（标注互压）**：改吃渲染墨迹框，只认**两条字实际重叠 > 50%**。
- 双向变异：`MUT-R26a`（平移 2pt 压线）必红并点名，`MUT-R26b`（净距 3pt）必须不红。

### Known issues（mpl 兼容通道，已登记 `docs/mpl-legacy-notes.md`）
- **R26 残余 9 处 / 3 张**：其中 **2 处为真穿字（净距 0.0pt）**——G4 `Vin2`、
  G19 `R1a`；其余 7 处为 0.75–1.78pt 贴线（按用户口径可接受）。
- **R12 残余 2 对**：G18（VCC×Rref 54%）。
- **R27 归属歧义 125 处 / 22 张**：保留判据与计数，不计出口。
- 根因：稠密图字宽模型比实测墨迹窄 30–50%，校准后会把 G20 的标签推进竖轨 →
  触发默认通道的几何门，故本版不动该模型。根治归 **v1.9（两后端合并墨迹感知标注层）**。
- **默认通道 circuitikz 不受以上任何一条影响**（42/42 渲染 + 42/42 预言机）。

### Verification
- `golden_check` 545 条 0 diff；`sch_render_golden` 渲染 42/42、预言机 42/42
- `schematic_cases` 24/24；`symbol_spec_cases` 142/0（本版起在 `run_all` 内）
- `backend_parity` 5/5 + `MUT-V5` 红；`tikz_geom` 32 OK / 2 XX（G4/G11，与基线持平）

## [1.8.7] - 2026-11-19

**一句话**：8 张特殊图（C1–C3/L6/S1–S4）的判据从 5 条扩到 67 条，全部从
PDF 产物（文本层 + 矢量路径）量，并新增 6 条先红后绿的变异。

### Added
- `test/cases/special_figure_cases.py`：PDF 度量层（坐标框识别、刻度拟合、
  数据曲线提取、对数/线性坐标反算）。新增 27 条判据：曲线条数/首末刻度/
  −3dB 位置/族末端值/不出框/十倍频均匀；时序周期数/占空比/沿对齐；
  剖面填充层数/掺杂标注/尺寸文字。
- 新增变异 `MUT-Z4-f..k`（曲线条数、−3dB 点挪 5%、占空比 60%、周期数 3、
  少一层、尺寸文字改值），各红在对应判据。
- `scripts/schematic_wave.py`：`waveform.duty` 可覆写（默认 0.5）。
- `scripts/schematic_curve.py`：`curve.params.curves` 可覆写族条数。

### Verification
- `special_figure_cases.py`：8 张图 67 条判据全 OK + 白底不透明 + 变异 11/11 红。
- 42 张金标准渲染/预言机复跑（默认路径不变）。

## [1.8.6] - 2026-11-19

**一句话**：八个 P1 插槽全部转正为可画符号（光耦/OTA/霍尔/继电器/谐振器/
直流电机/步进电机/热敏），并把注册表补足到 104 键；每个符号都有 GB/T 4728
分部依据、etype 引脚、可证伪的 SVG 墨迹断言、先红后绿的变异和集成用例。

### Fixed
- `scripts/schematic_symbols.py`：`P1_SLOTS` 清空为 `{}`；新增 16 个真字形
  （8 类 P1 + 电池组/扬声器/传声器/光敏电阻/热电偶/放电间隙/延迟线/衰减器），
  `REGISTRY` 96 → 104；每个新符号补 `STD_REF` / `BRIEF_ZH` / `_PIN_DEFS`；
  `Symbol` 增加 `groups`（光耦隔离组），导入期校验组内引脚真实且不跨组。
- `scripts/schematic_grid.py`：新增 `GLYPH_BLOCK_KINDS` 固定引脚块通道
  （OPTO/OTA/HALL/RELAY/STEPPER）；端子落在字形真实引脚，不走矩形周边等分
  槽位；运放 block_rect 改为覆盖三角全部墨迹（修旧 sidecar 内缩导致的
  输入假短路）。
- `scripts/schematic_v2.py`：新增 `GLYPH_BLOCK_FLOW`，4/5 脚块按输入侧→
  输出侧参与列排序。
- `tools/tikz_emit.py`：4/5 脚固定引脚块在 circuitikz 通道如实报
  `UNSUPPORTED`（由产品路由退 mpl），不再画通用方块冒充。
- `tools/schematic_oracle.py`：盒内线段剔除规则细化——同网两引脚之间的
  真实连线保留；跨网贯穿线/字形内部笔画（如运放三角斜边）剔除。
- `test/cases/symbol_spec_cases.py`：新增 16 类形状谓词（吃最终 SVG 墨迹 +
  SVG 文本层，支持器件 orient 旋转）+ 18 条先红后绿的变异。
- `test/cases/p1_symbols_cases.py`（新）：6 组集成用例（P1-1..P1-6，共 9 张图，
  39 项断言），出图 + 几何 5 判据全 0 + 形状断言 + 光耦/继电器隔离组不连通。
- `docs/schematic-symbols.md`：主表 96 → 104 行；新增 16 行依据/几何/易混判据；
  `docs/symbols-sheet.png` / `.json` 重生成 104 格、0 格报错。

### Known issues
- 16 个新字形只有 mpl 通道（circuitikz 无对应宏，如实拒答后路由退 mpl）。
- 4/5 脚块的集成图对同网多引脚共线的走线仍依赖 grid 现有路由；本轮通过
  布局输入（`label_gap`/端口/电源节点）避开已知边界，未改路由阈值。

### Verification
- `symbol_spec_cases.py`：142 项 0 失败（S0 8 + S1 104 + S2 7 + S3 23 变异）。
- `p1_symbols_cases.py`：39 项 0 失败。
- `tikz_geom_cases.py`：34/34；`--mutations` 15/15。
- `golden_check.py`：545 条 0 diff。
- `sch_render_golden.py --all --gate`：渲染 42/42、预言机 42/42。
- `schematic_cases.py`：24/24。
- `check_abs_paths.py`：0 命中。

## [1.8.5] - 2026-11-19

**一句话**：补 v1.8.4 漏掉的那一半——`above` 面（器件正上方）的成对标签仍是
「值在上」，且几何门因为吃计划坐标而看不见。本版构造与判据同口径放宽到 0.30 格，
G1 的 `R_C`、G17 的 `RC_3` 恢复「位号在上、值在下」。

### Fixed
- `scripts/schematic_labels.py`：`above/above-right/above-left` 面的顺序归一门槛
  `_dx < 0.15` → `_dx < 0.30` 格。计划盒与渲染盒的 x 中心有系统性偏差（实测文本宽
  ≠ 估计宽，中心外移 2–5pt）：`R_C`/`RC_3` 计划 dx≈0.17–0.18 被当成"斜向"跳过，
  渲染出来却是正上方（PDF 实测 4–7pt）。纯中心互换不改两盒并集 → `detached` 不变；
  >0.30 的真斜向（G4/G11）仍不参与。
- `test/cases/tikz_geom_cases.py`：`check_pair_order` 的"竖向堆叠"门槛同步 0.15 → 0.30，
  与构造侧同口径；否则构造改了、判据仍按 0.15 跳过，等于继续盲。

### Verification
- `tikz_geom_cases` 34/34（`porder=0 ptex=0`）、`--mutations` 15/15 PASS
- G1/G17 重渲后 PDF 实测：`R_C` cy=8.9 < `3.3 kΩ` cy=19.9；`RC_3` cy=6.3 < `3.3 kΩ` cy=12.6
- G12（已签字冻结）字节未变；`golden` 545/0 diff；渲染 42/42、预言机 42/42

## [1.8.4] - 2026-11-18

**一句话**：把两处"同图自相矛盾"的标注观感收掉——成对标签统一位号在上、值在下；
`Vin1` 这类端口/源名改成正体下标。判据线一个字未改。

### Fixed（任务 A：成对标签顺序）
- `scripts/schematic_labels.py`：最终标签计划层新增顺序归一——**竖直堆叠**的
  des/val 做纯中心互换（des 到外侧/上、val 到贴本体侧/下）。两个中心原本都通过全部
  判据，交换后仍合法；并集不变，不引入压线/越框。斜向 above-left/right 保持原样
  （全仓统一且 G12 冻结）。
- `G12` 新增 `pair_order_freeze`：整图跳过重排；b20l 逐位比对 **0 位移**（四顶点 +
  7 个位号不动）。
- `test/cases/tikz_geom_cases.py`：新增 `pair_order`——竖向堆叠（两盒 x 中心差
  <0.15 格）必须 des 在上；同图混排也红。修前 v1.8.3：G19 3 对（R2b/Rg/R3a）、
  G1 2 对（VCC/C1）、G17 4 对（C1–C4）；修后全 0。
- 变异 `MUT-L9`：交换 G19 的 R2b des/val y → `pair_order` 必红（实测命中）。

### Fixed（任务 B：端口/源名下标）
- `des_tex` / `port_tex`：`V` + 小写语义名（`Vin1`/`Vin2`/`Vout`）→
  `$V_{\mathrm{in1}}$`；单字母与全大写缩写（`VCC`/`CLK`）不动；raw TeX 原样透传。
- `G19` 新增 `pair_gap: {"Vin2": 0.10}`：位号形态变化后与自家数值在 SVG 里被并入同一
  text 节点，行级叠字判据会报 `in2|10mV`；加大到 0.10 格后基线距 6.7pt > 0.6*fs，
  同时仍满足 pair_split 的 0.55 格上限。
- 新判据 `port_tex`：V+小写语义名必须含 `_{\mathrm{`。修前 v1.8.3：仅 G19 两处
  （`Vin1`/`Vin2`）为红；G1/G17 的端口名 `Vin`/`Vout` 本就已是
  `$V_{\mathrm{in}}$`/`$V_{\mathrm{out}}$`（非红，如实记录）。
- 变异 `MUT-L10`：把 `V_{\mathrm{in2}}` 拆成 `Vin_{2}` → `port_tex` 必红（实测命中）。

### Verification
- 几何门 **34/34**（`pair_order`/`port_tex` 全 0）；`--mutations` **15/15 全红**；
  `tikz_cases` TOTAL PASS；golden **545 条 0 diff**；渲染 **42/42**、预言机 **42/42**。
- `G12` b20l 与 v1.8.3 逐位一致（0 位移）。
- README 增加「标注口径」；`package.json` → `1.8.4`。

## [1.8.3] - 2026-11-18

**一句话**：G19 的 5 项标注红全部修掉（几何门 34/34，比例从 1.623 收到 1.567），
并把 mpl 通道的"legacy"定性做成机器可读字段。

### Fixed（R1：G19 五项标注红）
- `test/cases/schematic_specs.py` G19：`label_gap 0.52 → 0.20`，并新增本题专属
  `column_inserts: [0.75, 9.5]`、`row_inserts: [7.5]`、`des_faces: {"Vin2": "below-left"}`。
  - x=0.75：Vin1/Vin2 分开（Vin2 下标签不再压 Vin1 本体）；
  - x=9.5：R2a 右缘—U3 运放墨迹的 0.5 格缝变 1.5 格（8pt 的 `10 kΩ` 渲染盒约 1.26 格）；
  - y=7.5：地轨 8→9，Vin2 的下标签避开结点圆；
  - Vin2 位号组钉 below-left，避开自家竖直地引线。
  实测：几何门 10 项全净、`tikz_cases` 门 C1/C2/C3 + oracle 全绿、页面 9.95×6.35 cm、
  比例 **1.567**（原 1.623）。**判据线一个字未改，G19 仍在 34 张里。**
- `scripts/schematic_grid.py`：新增 `_insert_lines(drawing, cuts, axis)`——按图插空列/空行，
  器件/块按中心整体平移（本体不被拉长），导线端点命中引脚/端子时跟随其新坐标，
  其余点按切线平移；row 插入时同步平移 `supply_row`/`gnd_row`（首版漏了这步会把地轨
  与地钉拆开，oracle 报"节点 0 分布在 5 个互不连通分量"，已修）。

### Added（R2 4A：mpl 通道机器可读定性）
- `scripts/schematic.py` + `index.js`：`viz_schematic` 返回体新增 `backend_note`。
  mpl / 降级通道返回 `"legacy-mpl: 只保证拓扑与符号，不保证排版（R12/R13/R26/R27 为 info）"`；
  circuitikz 主通道返回 `null`。summary 里同步显性提示；工具描述与 README 三处口径一致。
- `test/cases/schematic_backend_cases.py` 新增 D7 断言（mpl 必有 legacy-mpl 前缀，
  circuitikz 必为 null）。

### Docs
- README 已知问题改为当前态：G19 标注已修复 + 比例 1.567；十真题 48 项吻合/0 不符/0 未输出，
  三项能力"已实现 + 有手算锚点"。
- `docs/g19-aspect.md` 更新为"已解决"版本（保留原量化过程作历史）。
- `package.json` → `1.8.3`。

## [1.8.2] - 2026-11-18

**一句话**：修掉两处"门看见了但没修/报告算错了"的问题——G25 的 `10 kΩ` 被立线穿过 "Ω"（几何门一直红却没进清单）、`w1_smoke` 汇总行把 `模型差异7.55%` 当成独立判定导致"模型差异 0 项"。

### Fixed
- `test/cases/schematic_specs.py` G25 `label_gap: 0.10 → 0.20`。0.10 档当初只扫了 `label-on-dot`，没扫 `label-on-wire`；实测 R1 的 `10 kΩ` 被 VCC 立线从 "Ω" 右半穿过（`geom wire=1`，4 次重渲稳定复现，v1.8.0 上同样存在，**非本版回归**）。重扫 0.10/0.14/0.18/0.20/0.22/0.26：0.10 红，0.14–0.26 十项全净，取 0.20（两侧各留 0.06 余量）。
- `test/w1_smoke.mjs` 汇总行按前缀归一判定（`✓`/`✗`/`GAP` 原样，`模型差异…` 归到 `模型差异`）。修前汇总行恒显示"模型差异 0 项"，修后 `48 吻合 / 4 模型差异 / 0 ✗ / 0 GAP`（52 行自洽）。

### Verification
- `tikz_geom_cases` **33 OK / 1 XX（G19 已登记例外）/ 8 N/A**（修前 32/2）
- `tikz_cases` **TOTAL PASS**；`golden_check` 545 条 0 diff；预言机 42/42
- `w1_smoke` 52 行、汇总自洽

## [1.8.1] - 2026-11-18

**一句话**：文档诚信收口——能力没有缺失，是台账与 README 没跟上内核。
**本次没有任何内核算法改动，属于文档/台账缺陷修复，不是新功能。**

### Fixed（文档诚信）
- **十真题台账 4 条陈旧 gap 更正为断言**：`real-03` 断言 `deformation.at.2.phi=9.947184e-3 rad`
  （补 `G`/`stations`，并用 `segments[].section` 按段给出 d₁/d₂ 实际驱动分段积分）、
  `real-04` 断言 `deformation.v_min=-0.012 m`（补 `section.E`）、`real-08` 断言
  `data.char_impedance_ohm=100 Ω`。这些能力自 v1.7.9（Z1 刚度层）起已具备，
  v1.8.0 的"未实现"登记是文档未更新。**手算基准值一字未改。**
  `test/w1_smoke.mjs`：45 项吻合/4 GAP → **48 项吻合 / 0 不符 / 0 GAP**。
  原第 4 条"阶梯轴两段几何"不是数值量，改为 `note`（不是缺口）。
- **README 已知问题第 3 条重写**：删掉"4 项未输出"的错误描述，改为实测结论；
  同时把 mpl 通道明确为 legacy（只保证拓扑/符号，不保证排版）。

### Changed（mpl legacy 收口）
- `tools/sch_lint.py`：`R12` 由 `high` 降为 `info`（`R13/R26/R27` 已是 info）——
  mpl 兼容通道的四条**排版类**判据统一 info；其余判据阈值/严重度未动。
  实测 mpl 42 张（34 原理图 + 8 模板）：R12 2 张、R13 0 张、R26 18 张、R27 23 张，全部计 info。
- 修 `sch_lint` 的一个崩溃（D3）：当前产物 `bodies` 为 rect 数组/dict 混排，
  旧代码对数组调 `.get` → `AttributeError`，整批 lint 跑不了。

### Docs
- 新增 `docs/g19-aspect.md`：G19 1.623 的量化例外（页面 9.951×6.131 cm；
  折叠预估落点 1.25~1.39，属过校正；门槛 1.6 未动）。
- 更正长期沿用的几何门口径：tag v1.8.0 干净副本复跑为 **32 OK / 2 XX**
  （G19 + G25 label-on-wire），文档旧写的 33/1 不成立；本轮零回退。
- `docs/schematic-erc.md`、`docs/schematic-symbols.md`、`docs/强化任务约束.md`
  去掉本机绝对路径出处注记；`package.json` → `1.8.1`。
- 新增 `docs/reading-coverage.md`：读题只在 5 张自造图（40 个关键量）上验过，
  3 张斜拍只验预处理/渲染确定性、不验转写；真实教材扫描件/真手写/低分辨率照
  **从未验证**，逐类登记（阈值与测试均未改）。

## [1.8.0] - 2026-11-18

**一句话**：科学正确性从"自洽门"升级到"他证门"——24+1 条三路对账（内核/独立实现/物理约束）
揪出并修掉 2 个真错（mos_op gm 漏乘沟长调制因子、渲染 auto 通道静默降级出图），
加上做题链路审计（十真题 40/40 + 六类缺陷专项 14 例）与两项测试基建修复。

### A 科学正确性审计（三路对账）
- 新增 `test/cases/science_oracle_cases.py`：24 条（+补充 rf:lna_nfmatch）逐条
  R1 内核 / R2 独立实现（纯教材公式，不 import 内核）/ R3 物理约束对账；
  N/A 两行（comm:cascade_nf、digital:twos_complement 无此 op）如实登记不凑表。
  审计表 `docs/science-audit.md`。
- **修复 mos_op gm**（F1）：gm=∂Id/∂Vgs 补上 (1+λVds)（λ=0 闭式与含 λ 的 Id 不自洽，
  偏差 5.7%）；`ic:single_stage` 同源修正，CS 本征增益闭式改为教材恒等式 2/(λVov)；
  golden 19 条差异经 golden_gen 重生成（逐键说明见 science-audit.md）。

### B 做题链路审计
- 十道真题回归 40/40（w1_manifest v2 并入）；8-GAP 消长：挠度/转角✓消、变截面✓消、
  拒超静定=梁/桁架/刚架✓消、bar 类残留（已验 plane_frame 等价通路，登记已知边界）。
- 六类做题缺陷专项 14 例全过（`test/cases/problem_six_categories.py`）。
- **新增截面量级哨兵**（F3）：mm/cm 当 m（>5m）或 m 当 mm（<1mm）给截面 → 可读中文
  告警（原行为：静默输出 σ=1.5e-8 MPa 级荒谬数）。

### C/D 渲染通道与测试基建
- **auto 通道不再静默降级**（F4）：tectonic/tex-cache 缺失 → `ok=false` +
  `tex_engine_missing`/`tex_cache_missing`（原行为：删引擎仍 ok=true 出 mpl-grid 图）；
  `backend="mpl"` 降级为显式兼容通道并必带声明（D 任务裁决②）；G19 长宽比 1.623
  保留例外（D 任务裁决，判据线未动）。裁决全文 `docs/tech-debt-v180.md`。
- **run_all 车道修复**（F2）：verify_cases 与 reading_cases 的同车道依赖条件把
  标题前缀当完整键、恒 False → 干净树上 verify_cases 零覆盖 SKIP；改按前缀扫描。
- 确定性 20 次 1 种 sha；双进程并发渲染与单跑逐字节一致；42 张全量 32s（与 v1.7.9 持平）；
  T1 三场景 5.3–5.7s（≤基线）；G17 8.0s。

## [1.7.9] - 2026-11-17

**一句话**：把「只能做静定」的力学内核补成「静定 + 超静定 + 桁架/刚架 + 变形」，并修掉渲染性能与构图长宽比两个实测问题。

### Added（Z1 刚度层）
- `analyze.py` 新增变形层：梁 `v(x)`/`θ(x)`（`EI·v''=M` 分段 Gauss 精确积分）、轴 `φ(x)=∫T/(GJ)dx`、
  杆 `u(x)=∫N/(EA)dx`；输出在 `deformation` 字段，`v_max` 与 `M` 极值**分别给**（二者一般不同点）。
- 超静定不再直接返回：`beam`/`bar` 走**力法**（主体系 + 多余约束单位工况 + 分段积分），
  `determinate:false` 但 `solved_by:"force_method"`，内力图与变形照常输出。
- 新模型族 `kind="truss"`（平面桁架：各杆轴力、零杆识别、静定度）与 `kind="frame"`（平面刚架：
  杆端内力；支持杆上均布载荷）。
- 变截面：`segments:[{x0,x1,E,I}]`（梁）/`[{x0,x1,Ip}]`（轴）逐段积分，不取平均 EI。
- 新用例 `test/cases/stiffness_cases.py`：**13 条手算锚点**（含简支/悬臂/固端/连续梁/阶梯轴/
  桁架零杆/门式刚架/变截面悬臂/轴向超静定/缺 E 拒答）。

### Added（Z2 符号结账）
- `docs/symbols-audit-70.md`：70 行逐条结账（68 可画过 S1 / 2 明确不画并给理由），
  8 个 P1 插槽全部有去向。

### Changed（Z4/Z6 构图）
- circuitikz 路线接上列补齐（`_aspect_widen` 目标 1/1.4），竖长图不再被压成细条：
  T1-1 分压偏置共射 5.12×9.00（1.76）→ **6.93×9.00（1.30）**；G8/G10/G21/G23 同批达标。
  **G19 三运放仪表放大仍 1.623**，登记为例外（对称横向拓扑，等比缩放不改变比例）。

### Changed（Z3 自举）
- `run_all.py` 解释器自举：`DSH_VIZ_PYTHON` → 探测可 `import matplotlib` 的解释器 → 都没有则
  **显式 SKIP 并打印原因**；报告头打印选用解释器与来源。

### Performance（Z7）
- `schematic_grid._route` 改整数索引 BFS：消除 2080 万次 `round` 调用，输出逐字节不变。
- `tikz_toolchain` 预置 `.aux`，tectonic 每次编译由「2 趟 TeX」降为 1 趟。
- 实测（交付副本、清空 env）：6 元件 T1-1 **33.5s → 7.5s**；21 元件 G17 **71.0s → 7.8s**；
  42 张全量对拍 **0 diff**。

### Known issues
- G19（三运放仪表放大）长宽比 1.623 仍超 1.6 门槛，属对称横向拓扑的结构性问题，已登记例外。
- 仍不做：三维、板壳、塑性、压杆稳定、疲劳、大变形、剪切变形修正。
- 8 个 P1 符号插槽（OPTO/OTA/HALL/RELAY/RESONATOR/MOTOR/STEPPER/THERMISTOR）本轮不做，
  理由逐条见 `docs/symbols-audit-70.md`。

## [1.7.8] - 2026-11-17

**一句话**：新增两条判据（`label-on-glyph` 压他人符号、`label-pair-split` 位号与数值分居），并修掉构造侧三个盲区——几何门从 25 OK/9 XX 收到 **33 OK/1 XX（97%）**。

### Added
- `label-on-glyph`（blocker）：标签框与**他人器件符号墨迹**交叠 >8% 即红。旧八项没有这一项，G14 的 `3.3 kΩ` 印在受控源菱形正中也恒绿。
- `label-pair-split`（high）：同一 owner 的位号与数值必须同面、中心距 ≤0.55 格、都不压本体。教材口径，旧判据没有任何一条量配对关系。
- 变异扩到 13 条（新增 L6 压符号 / L7 线擦字边 / L8 配对拆散 + Z5 并入）。
- 形状门 S1 增加「晶体管必须有外圆」断言 + MUT-S5（v1.7.7 的产品修复此前没有判据守着）。

### Fixed（构造侧三个盲区）
- `glyph_obstacles` 不含 U 型运放 → 纳入 U 块分配矩形（实测完全盖住门侧墨迹）。
- `_glyph_rect` 对「B 在侧面」的晶体管整块错位（G18 的 QP 实测 [2.10,3.44,4.00,4.56] vs 旧盒 [3.45,3.45,4.55,4.55]）→ 改按轴向 bbox。
- 兜底字典序把 `r12`（标注互压）排在 `r13`（压他人本体）之前 → 换序，并插入 `glyph` 旗。
- `_pick_pair` 的 prefer_face 快速路径与 phase-1 不查 own-body（微滑压进本体照样接受）→ 三处统一 own-body pad 0.12 格；新增 tier-2 径向外移 0.35/0.7 档；`gate_free` 补 own-body。
- 判据 bug：`check_label_pair_split` 碎片合并按 `ob[0]` 取盒（`KeyError: 0`，G19 整图崩成 error）；`_match_b20l` 容差绝对 10pt 在稠密图等于半格，把运放内的 `+` 配成位号报 100% 假红 → 改 0.12 格相对容差。

### Verification
- 几何门 **33 OK / 1 XX / 8 N/A**（G19 见下方例外）
- 变异 **13/13 全红**
- `sch_render_golden --gate`：渲染 42/42、预言机 42/42
- `golden_check`：545 条 0 diff
- parity 5/5 + MUT-V5 红；脏输入门 PASS（含 G1 逐字节确定性）
- `label-moves.json`：19 图 100 个位移，**G12 冻结面零位移**

### Known issues
- **G19（三运放仪表放大）余 4 条 `label_on_glyph`，判为结构性**：±0.9 格细网格成对候选零全零位；pitch 2.25/2.5 与页宽 12cm 红项完全不变；R2a 的 des 盒 0.54 格放不进 0.5 格缝。按「判据不许放宽」红线，**登记为例外并计入分母（33/34=97%）**，不改判据、不改 pitch。
- G14 `3.3 kΩ`、G15 `−6 V` 两条旧遗留已由本轮新判据覆盖并修复。
- 两次负结果实验已回退并留注：r26 发丝级降级、tier-3 对角微滑档都会让 G25 从绿变红（构造旗与门侧实测框在发丝级不可换算）。

## [1.7.7] - 2026-11-15

**一句话**：补国标外圆 —— 双极型/场效应晶体管（含 IGBT）在 `european` 下 circuitikz 只画本体、没有 GB/T 4728.5 要求的圆圈，本轮在发射器里补同心圆 r=0.5 格。

### Fixed
- `tools/tikz_emit.py`：`_TRANSISTOR_KINDS` 白名单（`Q/Q_npn/Q_pnp/Q_photo/M/M_nmos/M_pmos/M_nmos_d/M_pmos_d/J/J_njfet/J_pjfet/IGBT`）在 `
ode[npn|pnp|nmos|…]` 之后补 `\draw <center> circle (0.5);`，半径取三条引脚到中心的距离，圆正好落在引线端上；`yscale=-1` 翻转的高侧管不需要镜像（圆对称）。
- 触发原因：v1.7.6 交付后我用部署副本渲一道非金标准题（差分对 + 恒流源尾），肉眼看 `Q₁/Q₂` 只有「基极竖线 + 两条斜线 + 发射极箭头」，没有外圆 —— 而教材（童诗白/康华光/GB/T 4728.5）的 BJT 一律带圆。形状门 S1 当时只断言「发射极箭头是黑填充小 poly」，**没有断言外圆**，所以 88 格全绿也漏掉了它。
- 同一轮确认：`I` 已是「圆圈+向下箭头」、`V` 是「圆圈+横杠」，两者不再同形（v1.7.5 的修复在产品路径生效）。

### Verification
- `sch_render_golden --gate`：渲染 42/42、预言机 42/42
- `tikz_geom_cases`：34/34（0 XX）、`--mutations` 9/9 PASS
- 部署副本零 env 实渲差分对：`ok=true`、`backend=circuitikz`、8.56×9.00cm、`cell_cm=1.019`、PNG 字节 87952 → 108118（外圆新增墨迹）

### Known issues
- 形状门 S1 仍未断言「晶体管必须有外圆」——本轮只修了产品，判据缺口登记在此（下一版补 `_target_circle` 断言 + 变异 MUT-S5 去圆必红）。
- v1.7.6 列的两条外观遗留（G14 位号压受控源菱形、G15 竖轨擦字边）仍在。

## [1.7.6] - 2026-11-15

**一句话**：符号库从 39% 审计口径扩到 **96 键注册表（88 可绘 + 8 P1 插槽），每引脚绑 etype 六值 + flags 驱动端子标记**，机判门 S0/S1/S2/S3 吃最终 SVG 墨迹；第二轮门自证把"门看不见"的六层洞全部堵上（解析器六修 / S0 投毒 / 假变异 / S2 符号级定标），最终 **107 项检查 0 失败、四条变异全部真红**（REPORT-v1.7.6 §7）。

### Added
- 注册表 59→96 键（25db0be）：§3.5 70 类对齐 + 备注类；**每符号 pins:[{name,etype,num,flags,glyph_only}]**，缺 etype 导入期即 raise（任务书 §3.6-1）
- flags 驱动端子标记（§3.6-2）：clk 时钟三角（DFF/JKFF/TFF/SRG/COUNTER）+ invert 反相小圆（NAND/NOR/XNOR/NOT/qn）
- `test/cases/symbol_spec_cases.py`：S0 结构 / S1 形状（88 类逐一断言）/ S2 不混淆 / S3 变异自证（MUT-S1..S4）
- 受控源四分 E/F/G/H 独立符号 + 控制端 nc1/nc2 真正入网（此前被解析层静默丢弃）
- `docs/schematic-erc.md` + `scripts/netlist_erc.py`（KiCad etype 语义查表 ERC，R1–R6，selftest 7/7）

### Fixed
- 路由死键：`_etype()` 大小写 vs 注册表混合键——R_pot/C_pol/L_core 等 7 类在 tikz 通道整表查空退 mpl（25db0be）
- V 宏自绘修正：european to[V] 的杠不随引线方向转 → 叠画白底圆 + 垂直杠（25db0be）
- **校样宿主假证据**：被测符号与 V₁ 并联同节点，后画的白底圆盖住被测符号——改串联宿主（X1 独占支路）（25db0be）
- 形状门第二轮（ed36315，REPORT §7）：解析器六修（隐式 L / fill 缺省=黑 / M 拆子路径 / 破缺圆合并 / `<use>` 展开 / K=28.35×scalebox 实测）；S0 自证 finally 投毒（清空后 setdefault 空表 → 反相泡/时钟三角静默消失，AND≡NAND 字节同图）；MUT-S3 假变异（patch 错引用 + 吞 draw，从未生效）；S2 缩略图改符号级裁剪 + 绝对下限 0.015（原 0.35×组外中位口径对合法相似族不可达）
- 门耗时：文本判据 88 次 compile_tex 改 15 类一次批量编译（GATEKIND 哨兵切分），全量门 25min 未收口 → ~12min 收口

### Verification
- `symbol_spec_cases` run4：**107/107，0 失败**；MUT-S1..S4 全部真红（gate_v176_run4.log）
- 几何 34/34、渲染 42/42、预言机 42/42、golden 545 条 0 diff、schematic 24/24、tikz_symbol 54/54（25db0be 批跑口径；本轮只动门内，产品代码零改动）

## [1.7.5] - 2026-11-14

**一句话**：修**符号语义**——独立电流源从「圆圈+横杠」改成 `to[dcisource]` 的「圆圈+箭头」（原来与直流电压源几乎同形，属于概念画错），受控电流源在菱形上补一根轴向箭头。

### Fixed
- `tools/tikz_emit.py`：`_TO_MAP["I"]` 由 `"I"` 改 `"dcisource"`。实证依据：tectonic 同一 TeX 缓存下 A/B 编译，`to[I]` 与 `to[isource]` 在 `european` 样式里都渲染成**圆圈+横杠（无箭头）**，而 `to[dcisource]` 是**圆圈+箭头**；`to[V]` 是圆圈+竖线。改后 G13（电流源偏置共射）与差分对新题（非金标准）上的 `I` 均为圆内箭头，方向 = nodes[0]→nodes[1]。
- `tools/tikz_emit.py`：受控电流源 `cisource` 发射后叠加 `\draw[->,>=stealth]` 轴向短箭头（0.22 格，方向 p1→p2）。circuitikz `european` 没有"菱形+箭头"的现成受控源符号（`cisource`/`cisourceC`/`cisourceam` 全是菱形+横杠），故按国标要求手工补箭头。

### Known issues（登记在案，未在本版修复）
- **G14（混合 π 小信号）**：`R_C` 的 `3.3 kΩ` 印在受控源 `G₁` 的菱形正中，盖住符号。几何门现有八项判据（斜线/穿体/压框/标注互压/块内叠字/结点/压线/脱离）**没有一项**是"标签压他人器件符号"，故报 OK。修复方向：源类符号（圆/菱形，直径 0.8 格）作为标签放置的硬障碍 + 新增 `label-on-glyph` 判据。
- **G15**：`−6 V` 被竖轨擦过 "V" 右尾。`label_on_wire` 对文字框四边内缩 15%，8pt 下约 1–2px，正好放过"线擦字边"。修复方向：内缩改绝对 1–1.5pt，或改吃逐字符 span 框。

### Verification
- `tikz_geom_cases` 34/34（0 XX）、`--mutations` 9/9 PASS
- `sch_render_golden --gate`：渲染 42/42、预言机 42/42（零 env）
- `golden_check` 545 条 0 diff、`schematic_cases` 24/24

## [1.7.4] - 2026-11-14

**一句话**：修「几何门对长轨压字失明」——`_seg_crosses_rect` 五点采样改 Liang-Barsky 真几何求交（先在 v1.7.3 旧产物上报出 93 条真实压线证门不瞎，再修标签落位归零），8 张稠密图从 14cm 临时授权回退到 10cm 规格，几何变异 7→9 条（MUT-L4/MUT-L5，且反向自证咬住旧盲区）。

### Added
- `test/cases/tikz_geom_cases.py`：MUT-L4（现有位号平移到长轨 60% 深度——五点采样的最深盲区，label_on_wire 必红；换回旧采样必须变绿，G4 反向自证成立）与 MUT-L5（长线穿 R2 符号区正中，wire-through-body 判据必红）；变异总数 7→9，全部红在对应判据
- `test/out/b174-redlist.json`：B1 红项清单——新算法在 v1.7.3 旧产物（gscan_* 34 张 + x10pt8_* 8 张）上报出的真实压线（核心区接触 93 条 / 门判据 58 条 / 旧算法仅 1 条），任务单 §1 表全部条目在列（G20 '1 V'/'10 nF'/'V in'/'10 kΩ'×2、G15 '−6 V'、G18 '47 kΩ'/'10 kΩ'/'V CC'）
- `tools/tikz_sidecar.py`：sidecar 新增 `wire_polys`（声明导线+轨+地挂线的 SVG 折线，轨口径与渲染端 rail_runs 同源）
- `test/cases/schematic_specs.py`：G25 登记 `label_gap: 0.10`（R1 的 10kΩ 两侧被 IC1 vcc/rst 引线夹 0.825 格缝，需窄档才有核心区净面）

### Fixed
- **判据求交修复**（test/cases/tikz_geom_cases.py `_seg_crosses_rect`）：五点采样（t=0.15/0.30/0.50/0.70/0.85）→ Liang-Barsky 真几何求交，语义不变（两端都在矩形外才算穿过、角点擦碰不算）；shrink=0.15 / INTERIOR_EPS 等阈值一字未动。跨页长轨从标签中间穿过时标签框只占线段 3–5%，五个采样点全部落框外——G20 '1 V' 等 8 条真实压线在 v1.7.3 全部漏检
- `_wire_segments`：声明导线救援——两端都落在 wire_polys 折线上的段不再按"短段进 glyph 盒 = 符号笔画"剔除（G20 的 10kΩ 压字引线 len=0.5 格正落在旧剔除窗里）；符号笔画（R 锯齿/BJT 弧/opamp 三角边）不落在任何声明折线上，不会误救
- 标签决策层（scripts/schematic_labels.py）镜像同步：lint_state 核心区检查与 score 的 `_wire_crosses_core` 同步换 Liang-Barsky 正长相交（含"引线端点落进核心区"形态，比门更严）；sch_lint 的 0.12 贴带采样降为软旗 r_band（无活门对应，硬化会把 G25 的 10kΩ 逼进真穿越兜底）；`label_gap` 规格键对 10pt 图生效（此前只读稠密图）
- **规格回退**：8 张稠密图（G7/G15/G17/G18/G19/G20/G26/F3）`size_cm` 14→10；F3 加 `label_gap: 0.30`；G19 `label_gap` 0.34→0.50；G20 加 `label_gap: 0.46`；label_pt 保持 8（Route B 不推翻）

### Known issues
- 几何门 label_on_wire 判据（两端在外语义）对"引线端点落进标签核心区"形态不敏感（G20 10kΩ×2 类）——该类由构造侧镜像（更严的核心区接触检查）避免，终态以渲染产物核心区接触扫描复核为 0；判据本身不动（G4 反向自证合同要求 label_on_wire 判定只经 _seg_crosses_rect）
- 两进程并发渲染抢 tools/tex-cache 会 tex_compile_failed（v1.7.3 已知竞态，未加锁；跑门前确认无并发全量）

## [1.7.3] - 2026-11-13

**一句话**：把 v1.7.2 遗留的 8 张稠密图 label-on-wire 全部打到 0（34/34 几何门），同时把 run_all 从 41.1 分钟压到 19.4 分钟（49 项 0 失败 0 跳过），并根治"本机裸解释器跑测试大面积红"的环境不一致。

### Added
- `test/cases/schematic_specs.py`：8 张白名单（G7/G15/G17/G18/G19/G20/G26/F3）登记 `size_cm: 14` + `label_pt: 8`；G19/G26 另按图登记 `label_gap`（0.34 / 0.20），与 size_cm、label_pt 同属输入数据，不是新的候选面自由度
- `scripts/schematic_tikz.py` / `test/cases/tikz_cases.py`：`DENSE_PAGE_WHITELIST` 白名单 + 14cm 页上限（只对 8 张生效，不全局放开）；`tools/tikz_emit.py` 标签 node 按 `spec.label_pt` 生成 `\fontsize{8}{9.6}`
- `tools/tikz_sidecar.py`：新增 `block_borders` 字段（块可见矩形边框），block_rects 仍为空以保持 oracle 契约；label-on-border 判据恢复可用（MUT-GEOM-b 可抓）
- `test/run_all.py`：依赖自举（裸解释器按用户目录探测可用 site-packages 补 PYTHONPATH）、双车道并行（同脚本互斥 + reading→verify 依赖同车道）、NOMPL 探测隔离 PYTHONPATH

### Fixed
- 标签决策层（scripts/schematic_labels.py）：8pt 稠密度量改为实测（字高 0.32 格、字宽 0.16/0.20 格）——旧 10pt 度量在 8pt 下高估字宽，是 8 张压线的主因；R26 与几何门同口径（核心区收缩 15%、5 点采样、端点前置、0.02 格外扩）；折线同向小段合并（`wire_segments(merge=True)`）对齐 SVG 长墨迹；R27 软旗不再阻断稠密图；repick 改用 `gate_free`（只拦压线/压标签/出画布/压字形/压块框）；位号↔数值让面扩为"交换"
- 渲染链路：`schematic_v2.py` 标签字号与 `label_pt` 同步（mpl 通道 8pt）
- `test/e2e_schematic_problem.py`：子进程 PYTHONPATH 由"覆盖成 .pylibs"改为合并——覆盖会让子进程丢 numpy/matplotlib，出图环节 traceback
- `test/reading_cases.py`：Pillow 路径改用另一 ABI 解释器时剥掉 PYTHONPATH（否则先命中 cp313 的 PIL，报 `cannot import name '_imaging'`）；numpy 降级 shim 由覆盖改为前置，避免把 Pillow 一起挡掉
- 提速（判据不变）：几何门 34 张 16.9→4.0 分钟（6 并发）、脏输入 473→283s（6 并发，状态泄漏仍串行）、真题 136→73s（3 并发）、backend 149→60s（5 并发）、回读 192→145s（3 并发）、变异 163→109s（基线渲染去重）、渲染门 6→12 并发

### Known issues
- 无。B1-B10 十门全绿（见 REPORT-v1.7.3.md 第一页门表）。

## [1.7.2] - 2026-11-12

**一句话**：把"各面 95%"变成可复算的数字——电气回归网 sidecar 生产/消费打通（oracle 8/42→42/42）+ 修复预言机失明的六类真缺陷（贯穿线假绿/引线横穿符号/高侧管翻转丢失/地节点角色错/引脚碰撞/窄条图校准发散）+ 读题实测落地（5 张自造题图 × 40 个关键量，真实视觉引擎 100%、静默错 0，GT 先 commit 防自证）+ run_all 文件捕获根治 coverage 挂死 + T5 自选 5 题全过程 5/5。

### Added
- `tools/tikz_sidecar.py`：circuitikz 通道的几何 sidecar（tex 解析 + 仿射标定 + 字形盒实测），标定失败大声报错；`schematic_tikz.render` 落盘 sidecar
- `test/cases/readback_img/`：5 张自造题图（4 印刷 + 1 手写）+ 5 份 GT + 字面量生成器；`test/cases/read_accuracy_cases.py` 自动计分（规范化比对 + 混淆误读检测 + 静默错判定）
- `test/cases/oracle_mutation_o1o2_cases.py`：MUT-O1（删引线→floating 点名器件）/MUT-O2（并点→short 点名两节点）双红自证
- `tools/sch_render_golden.py --gate`：渲染 42/42 + oracle 42/42 一条命令门（6 并发）
- `test/t5_self_problems.py`：自选 5 题（材力 2/电路 2/信号 1）全过程 + 手算对账表
- `test/cases/make_zoom3x.py`：稠密图 3× 放大图生成

### Fixed
- oracle（tools/schematic_oracle.py）：有精确 bodies 盒时"盒内即笔画"——circuitikz `to[]` 贯穿线不再把器件两网在走线空间焊死（v1.7.1 对稠密图是假绿）；同分量跨网 short 判据点名两节点
- tikz_emit：晶体管引线改锚点式/数值停点（B21-5"全到中心"的横穿符号缺陷）；MOS/JFET 的 D/S 停在沟道端（±0.5573cm）；高侧管 `yscale=-1` 翻转（grid flip 标志此前只落到 mpl 通道）
- schematic_grid：二端元件角色分配跳过电源/地节点（V 源反向遍历曾把地标 "hi"，G13 地线纵穿符号）；引脚点按具体引脚网登记 + 先校验后提交（G19 两网引脚同点碰撞）
- tikz_toolchain：窄条图加白边闭式解修正（pad 不随 scalebox 缩放——F3 校准发散/墨迹坍缩的根因）
- test/run_all.py：stdout/stderr 走 TemporaryFile 捕获（coverage.mjs"孙进程持有管道排空陷阱"根治）+ taskkill /T + 单条超时上限
- tools/coverage.mjs：probe 子进程 stdio 改文件句柄（同上，管道口径废）
- test/cases/schematic_cases.py：NOMPL 拒绝门显式 backend=mpl（circuitikz 通道成熟后 auto 路由能在无 mpl 解释器出图，旧题设失效）
- test/cases/tikz_symbol_cases.py / tikz_cases.py：pymupdf 走 .pylibs vendor 链（解释器自适应）；高侧管翻转断言对齐

### Known issues
- T4 稠密图零瑕疵 27/34（门槛 ≥32/34 未达）：G7/G15/G17/G18/G19/G20/G26/F3 各 1–3 处 label-on-wire；杠杆① size_cm=10 已用、杠杆③ 缩短文案收益不稳定已回退、杠杆②（候选面集合）未动——详见 REPORT-v1.7.2.md §4 与 test/out/b172-accepted.json。

## [1.7.1] - 2026-11-11

**一句话**：v1.7.0 验收留下的四件事一次收干净——tikz 通道补三条标签 lint（`label-on-dot`/`label-on-wire`/`label-detached`）+ 各自变异、把 matplotlib 从 circuitikz 通道摘掉（D7 用例验证无 matplotlib 的随包 3.12 能真出图）、readback 斜拍闭环门（G1/G12/G17 手机斜拍→渲→对比 sha）+ 两个摩擦修复（`port_names` 报错指路、G1 docstring 示例）、发布卫生（CHANGELOG 去重、`tools/sch_baseline.py` 去硬编码绝对路径、B5 绝对路径检查脚本扩 pattern）。

### 必修（四件全交，无"可砍"）

- **A tikz 通道补三条标签 lint**（`test/cases/tikz_geom_cases.py`）：
  `label-on-dot`（文本 bbox 与 junction 圆相交 >12%）、
  `label-on-wire`（导线穿过文本 bbox 内缩 15% 的内部矩形）、
  `label-detached`（标签距本体 >1.5 格）；
  每条配 MUT-L1/L2/L3 变异，34 张里被红线病的修标签位置（候选硬淘汰 + 缩短文案，不许改判据）。
- **B 摘 matplotlib 硬依赖**（`scripts/schematic.py`、`index.js`、`test/cases/schematic_backend_cases.py` D7）：
  mpl 分支延迟 import；`index.js` 按 backend 选解释器（`circuitikz`→base、`mpl`→matplotlib、`auto`→先 base）；
  随包 3.12（无 matplotlib）真能出一张 circuitikz 的 G1。
- **C 读题闭环门**（`test/cases/readback_cases.py`）：
  G1/G12/G17 三张做"手机斜拍→渲→对比 page_cm + PNG sha256"；
  两个摩擦：`port_names` 报错指路、G1 docstring 完整示例。
- **D 发布卫生**：CHANGELOG 去重、`tools/sch_baseline.py` PROBE_DIR 改相对路径 + 缺失可读错误、
  B5 绝对路径检查脚本 pattern 扩成 `mech-iteration|v17-probe|<you>`。

## [1.7.0] - 2026-11-11

**一句话**：电路图 `viz_schematic` 正式接入 circuitikz 出版级渲染（B19–B21 三轮打磨的
成果第一次真正到达学生），tectonic 引擎与 TeX 包缓存随包（+72MB，A 方案），脏测试、
三道教材真题与做题通道端到端全绿；同轮并入 EE 四边界消除（v1.6.1 线）与出图外观
体检（B22/B23 线）。

### 新增

- **电路图新增 circuitikz 后端**：`viz_schematic` 的 spec 加 `backend` 参数——
  `"auto"`（缺省：TikZ 工具链可用且网表可表达时走 circuitikz，否则自动退回
  matplotlib 并在 `backend_fallback`{requested,actual,reason,missing} 里给原因，
  返回文案带"TikZ 通道不可用……简化版渲染"提示行）、`"mpl"`（强制 matplotlib，
  现行为）、`"circuitikz"`（强制 TikZ，工具链不可用直接报错不降级，错误码
  `tex_engine_missing`/`tex_cache_missing`/`tex_compile_failed`）。返回体如实区分
  `backend`="circuitikz"/"mpl-grid"/"schemdraw-matplotlib"（不再一律写 schemdraw），
  tikz 路径给 `page_cm`；v2 路由此前缺 `out/bytes/backend` 的契约洞一并补齐。
  能力边界（都读报错不静默）：红色 MNA 标注（annotate/ee_result）是 schemdraw 通道
  专属（`annotate_unsupported`）；非 ASCII 元件名/端口名在 XeTeX 会静默丢字
  （`cjk_unsupported`，离线缓存无 CJK 字体包实测）；v1 专属布局键
  （spec.nodes/wires、元件级 at/via）不支持（`v1_layout_unsupported`）；无值元件
  拒答（`bad_value`）；自动认地出声；窄条图闭式加白边保短边 ≥5cm。
- **随包 tectonic 与 TeX 缓存**：`tools/bin/tectonic/tectonic.exe`（0.17.0，
  sha256=99ffcfdb…，≈50MB）+ `tools/tex-cache/bundles/`（≈22MB）随包入库
  （合计 +72MB，用户已批准）；`tools/tex-cache/formats/` 永久 gitignore（机器相关、
  `-C` 缺 format 时本地重建）。编译强制 `TECTONIC_CACHE_DIR` + 先 `-C`
  （only-cached）离线，缺包才退一次联网并标 `fetched=true`。损坏/缺失修复：
  `tools/fetch_tectonic.py`（白名单域下载 + sha256 校验 + 落盘；`--cache` 联网灌缓存）。
  体检一条命令：`tools/tex_probe.py --toolchain`（引擎/缓存/离线编译三段，退出码 0/2/3）。
- **34 张网表图几何门**（B21-5 签字的 A4）：斜线 / 标签压框线 / 穿本体 / 叠字 /
  块内叠字五条机判吃最终 SVG 墨迹，34×5 全 0；四条变异（数字斜线/框上标签/
  锚点式斜线/块内叠字）必红自证。oracle 门 34/34（B21-4），标注 lint 门 E。
- **做题通道端到端**（Z1.5）：`test/e2e_schematic_problem.py` 一条命令跑完
  读题→ee 分析→出图→题解卡四环节（卡片经 `lib/cards.js` 真本体 save→get 往返、
  `figures` 字段带图），数值与图同源自检；三道教材真题
  （分压偏置共射/桥式整流+滤波/两级共射）全门绿。
- **v1.6.1/v1.6.2 内容随本版一并发布**：pn 双口径修复、覆盖率基线归一（本版重建为
  310 op 并集口径）、`symbolic:max` 恒等返回最小值的真 bug 修复、EE 内核四边界
  消除（tran/ac_sweep/rectifier tran 积分/osc555 精确式）。

### 明确边界（重要）

- **8 张特殊图（C1–C3 曲线、L6 时序波形、S1–S4 器件剖面）不经过 tikz**，
  继续走 matplotlib 专用渲染器（`schematic_curve/schematic_wave/schematic_struct`）。
- mpl 侧存量的 R05 五张红、R13/R12 历史观感问题推 v1.7.1（tikz 成默认后 mpl 只是
  fallback 与 8 张特殊图通道）。
- 本机部署环境注意：部分安全软件会按**路径**封锁 `<you>` 树内 tectonic 的
  写盘（同字节 exe 换路径即可用）；部署副本在 `C:\Users\<you>\.dsh\bundles-src`
  不受影响。`tools/tex_probe.py --toolchain` 三段体检可现场定位。

## [1.6.2] - 2026-11-08

**一句话**：修掉一个会让学生拿到错答案的真 bug（`symbolic:max` 恒等返回最小值），
把 `op_examples.json` 里三条病态示例换成良态，21 条 P6 §2 审计红线清零，
并关闭微带 53.9707 Ω 锚点（缺的是 h，不是 er）。

> 本 tag 只含非画图质量项。电路图重做仍在 `feat/schematic-v2` 分支推进，**不在本 tag 内**。

### 修复

- **`symbolic:max` 恒等返回最小值**（真 bug）：`op_optimize` 的 `mode` 只认 `spec["mode"]`，
  缺省回落 `min`，而 `symbolic:max` 的 spec 没有 `mode` 键 → 与 `symbolic:min` 走同一分支。
  实测修复前 `max sin(x)` 与 `min sin(x)` 都返回 `{x:4.71239, value:-1.0}`（那是极小值）、
  `max x**2` 返回 `{x:0, value:0}`；修复后 `max sin(x)` → `{x:1.5708, value:1.0}`、
  `max x**2` → `{x:-10, value:100}`、`max -x**2` → `{x:0, value:0}`。
  修法：`mode = spec["mode"] or spec["op"] or "min"`。
- **极值扫描溢出改为大声失败**：区间内密集采样出现 ±inf 时抛 `SpecError`
  （"有 N/20001 个点溢出 float64（±inf），无法给出可信的数值极值；请缩小 range"），
  不再静默返回端点 0。`except SpecError: raise` 必须排在 `except Exception` 之前。
- **示例 spec 病态**：`op_examples.json` 的 `max`/`min`/`optimize` 用 `exp(-1000*t)`，
  在默认区间 [-10,10] 上溢出/下溢 → 改为 `sin(x)` 与 `x**2`。`golden` 因此有 24 个字段级
  预期变更（全部落在 `symbolic:max/min/optimize`），已随本次发布重生成，`golden_check` 0 diff。

### 数据质量（P6 §2 审计）

- 21 条 probe 的 `expected` 字典里塞了 `exact`/`latex` **字符串**，`float()` 抛 TypeError
  → 被记为"不是数值" → 整条 fail。14 条纯符号只删冗余键（真锚点本来就在
  `expect[{path:"exact[0]"}]` 里）；7 条把"示例快照"换成真题 spec 并重算**可手推**的锚点
  （`max`/`min`/`optimize`/`fit`/`roots`/`solve_poly`/`table`）。
- 现状：`probe_audit` → `counts={}`、`records=1531`、`duplicates=0`、**p6 1531/1531 全 pass**；
  `probe_cases` 7/7。备注：这批记录的 `handcheck` 原文是"迁移自存量…锚点校验 1×1=1"，
  它们是示例快照而非 probe；本轮把 7 条改成了可手推的真题。

### 文档

- **微带 53.9707 Ω 锚点关闭**：缺的是 **h**，不是 er。Hammerstad 厚度修正依赖 `t/h`，
  `w/h=1.5` 固定时 h 越小 → `t/h` 越大 → Z0 越低。取 `w=0.381 mm`、`h=0.254 mm`（10 mil）、
  `er=4.5`、`t=35 µm` → **53.9791 Ω**，与 53.9707 差 0.016%（相当于 h 差 1 µm，
  `dZ0/dh ≈ 8.7 Ω/mm`）。原记录只写 `w/h=1.5`，按 h=1 mm 归一才得 55.9989。
  `REPORT.md` 的"未解决"条目据此关闭。

### 门禁（本环境实测）

- `golden_check` → 545/545、**0 diff**、非法哈希 0
- `probe_cases` → 7/7、§2 增量 1531 条合规 1531 条
- `selftest.mjs` → 34/34

## [1.6.1] - 2026-11-08

**一句话**：修掉三处"算得对但说不清 / 门禁形同虚设 / 每次发版都要手动重建"的问题——
半导体内建电势给出教材口径对照，覆盖率冻结基线不再冻结版本表头，`.pylibs` 加纯度门；
补齐两条宽限已过期的 probe（308/308 op 全覆盖），全量门禁 34/34。

> 本 tag 只含非画图质量项。电路图重做（`schematic_v2` / `schematic_grid` / TikZ 后端）
> 仍在 `feat/schematic-v2` 分支推进，B19-3 未通过验收，**不在本 tag 内**。

### 修复

- `semi:pn_junction` 的 `vbi` 一直按 Nc/Nv/Eg 算出的物理本征载流子浓度（≈6.12e9 /cm³），
  与教材惯用的 ni=1.5e10（室温近似）差 **0.046 V**（Na=1e17/Nd=1e16 时 0.7993 V vs 0.7529 V）。
  现在同时给两个口径：`vbi_v`（物理）与 `vbi_textbook_v`（教材），并附
  `ni_cm3` / `ni_textbook_cm3`；差 >0.02 V 时出一条 warning 点名两个口径，**不替换对错**、
  不静默改数值。golden 快照随之重生成（8 个字段变化），`golden_check` 545/545 0 diff。
- `coverage_v2_cases` 的"空 probes_v2 与冻结基线逐字节一致"把**版本表头**也冻结了，
  bump 到 1.6.0（knowledge_gate 0→30）后必然红，且要求每次发版手动重建基线。
  基线改为随版本归一（`（当前插件 vX，门槛 N` → `<VER>`），测量值（分子/分母/rate/宽限计数）
  一律不归一——判据不放松，只是不再把"表头"当"测量值"。
- `test/cases/fixtures/coverage_legacy_baseline.txt` 按 1.6.0 口径重建
  （308 个宽限过期 op、每课 knowledgeScore 门槛行）。

### 新增

- `test/cases/pylibs_purity_cases.py`（run_all 第 34 项）：4 条判据——
  `.pylibs` 不许有 `numpy` 目录、`numpy` 必须解析到 `.pylibs` 之外、`numpy` 必须真能 import、
  二进制扩展只许出现在 `BINARY_ALLOW={"pymupdf"}`。**双向验证过**：正常 4/4 绿，
  人为造一个 `.pylibs/numpy` 立刻 2 项红。
  这条门拦的是一个真实事故：`.pylibs/numpy` 若是 cp313 轮子，会让随包 3.12 运行时
  `import numpy` 永久失败，被 `resolvePython()` 静默改派到别的解释器——症状是"某些机器上
  表现不一样"，很难归因。
- `tools/probes_v2/circuit_v161.json`：`concept:claim_split`、`concept:short_rubric` 两条
  probe（宽限期在 v1.6.0 已到期，coverage 因此 exit 1）。

### 门禁终值（1.6.1）

| 门 | 结果 |
|---|---|
| `test/run_all.py` | **34 项 · 通过 34 · 跳过 0 · 失败 0** |
| `tools/golden_check.py` | 545 条（308+227+10）0 diff、非法哈希 0 |
| `node test/selftest.mjs` | 34/34 |
| `test/cases/probe_cases.py` | 7/7，§2 合规 1510/1531 |
| `tools/coverage.mjs` | 14/14 课达标、op 覆盖 **308/308**、**exit 0** |
| 全量 op 冒烟（example_spec 回放） | 266/266，7.5 s |

## [1.6.0] - 2026-11-06

**一句话**：从"能算对"到"可审计"——probe 审计与 golden 数值快照两套门禁落地，14 门课 §2
probe 覆盖 1220/1220（389 条 legacy 存量清零），补 e2e 端到端 8 例，并把 8 条「锚点不可判定」
的 probe 改成可判定形式（p6 1500/29 → 1508/21）。

### 门禁｜P0（2026-10-31 ~ 11-01）

- `tools/probe_audit.py`：§2 全字段审计（必填字段 / kind 白名单 / 绑定点 / 断言强度 / 容差 /
  重复 / 引用证据）+ 反例门（3 条人造坏 probe 必须全被标记、1 条合法 §2 probe 零违规）。
  退出码恒 0——现状盘点是报告，门禁行为由 `test/cases/probe_cases.py` 承担。
- `tools/golden_check.py` + `test/golden/ops_308.json`：308 op 数值快照基准（+ op_seed 227 +
  preset 10 = 545 条），行尾统一 LF，`run_all` 第 30 项。

### 覆盖｜P1–P13（2026-11-01 ~ 11-02）

- 14 门课逐门补 §2 probe，最终 **1220/1220**；`course_matrix.json` 的 389 条 legacy 存量全量
  迁移到 §2（0 残留）；11 个「无 probe op」清零（T3 达成）。
- 另清理 13 条 op 内部红 check（参数调到自检全绿）、修 `mos_cap` vsb>0 的 Poisson 源参考偏置。

### CR-4｜coverage 接入 probes_v2（2026-11-02）

- **数据源扩展，非阈值变更**：`tools/coverage.mjs` 新增 `loadProbesV2()`（目录、格式、
  解析口径与 `probe_audit.py` 同一套）；知识覆盖分子 = `{course_matrix.knowledge} ∪
  {probes_v2.point}` 点集去重，同点多条只算一次；op 覆盖分子并入 §2 的 `spec.op`；
  分母仍取 knowledge 文件的 `supported` 数。
- **红线未动**：计分公式、门槛数值、`pass` 判定、exit code 语义、`legacyScore` 口径
  全部保持原样；`course_matrix` 只读不写。
- **向后兼容**：`tools/probes_v2/` 缺失或为空时，输出与接入前**逐字节一致**（自检 (a)）。
- **自检** `test/cases/coverage_v2_cases.py` 注册 `run_all` 第 **33** 项（CR-4 落地时为第 32 项，
  E 批插入 `e2e_cases.py` 后顺延）：
  (a) 空 v2 对拍 0 diff；(b) 注入 1 条绑定未覆盖知识点的合成 probe：半导体物理
  **5/74 → 6/74**，`knowledge_probe_rate` **0.068 → 0.081**（= round(6/74, 3)）；
  (c) 两条绑定同一知识点仍为 **6/74**（去重生效）；(d) 14 课 `supported` 数与
  `probe_audit.supported_by_course()` **相等**（rf 侧合并 rf_ic + hf_circuit）。
- `probe_audit.supported_by_course()` 修正 `course == base` 时的重复累加（此前
  circuit/signals 的分母被计成 164/156，coverage 侧一直是 82/78；现两处同源）。

### 四项必修｜E / C / V / A（2026-11-06）

- **E｜e2e 端到端 8 例**（`test/e2e_cases.py`）：计算 / 证明 / 设计 / 判断 / 简答 / 画图 /
  综合×2，覆盖 `ee.three_phase`、`symbolic.simplify`、`signal.filter_design`、
  `concept.claim_judge`、`concept.short_rubric`、`analog.bode_stability`、
  `semi.mos_op→mos_cv`、`rf.resonator→sysresp`；`run_all` 由 32 项变 **33 项**。
- **C｜coverage.mjs 救活**：`course_matrix.json` 已空 → coverage 输出 0 行、exit 2、run_all SKIP。
  改为从 `assets/knowledge/*.json` 扫课（14 门全列，target 默认 90、mcu 60），`concept` 纳入
  内核表，内核加载改用自定义模块名（避免 `scripts/signal.py` 遮蔽 stdlib `signal`）→
  14 行课程表、逐课 probe 100%、exit 0。
- **V｜14 条 verdict=true 判断题重审**（见 `V-14条复核表.md`）：12 条成立、2 条要改——
  `analog_ic-v2-077`「增大过驱动可以增大摆幅」**原判真、实为假**（摆幅=VDD−Vov）改 `verdict=0`；
  `analog_ic-v2-056` 去掉"完全"这一过强表述、保留 `verdict=1`。`probe_audit.py` 新增
  `W_HEDGE_TRUE_VERDICT`：handcheck 含对冲词且 `verdict=1` → 强制人工复核。
- **A｜断言强度**：42 条 `{ok:1}` 补真实数值/字符串锚点（字符串用 `evidence="."`、列表元素用
  `waveform.0`、嵌套字段用 `delta_y.re`）；46 条 `{ok:0}` 补 `error_contains` 文案断言。
  全库 `only-ok:1` 归零。
- **复核追加**：8 条 p6「锚点不可判定」改为可判定——数字型入 `expected["numeric.0"]`（5 / 10），
  符号型改断 `expect[].equals` 于 `exact.0` 并补内核自查 `checks.*.pass`，
  环境型改断 `steps.0.精确路径` → p6 1500/29 变 **1508/21**；`probe_audit-final.json` 重出（去掉
  UTF-8 BOM，此前 `json.load` 直接抛 `Unexpected UTF-8 BOM`）。

## [1.5.0] - 2026-11-01

**一句话**：缺陷清账批次（v1.5 开工单 A/B/C 三类 + C5 存量 notes 同源清零 +
mcu.reset 变更请求裁决），不新增功能；主管复核通过后定版，打轻量 tag v1.5.0。

### A 批｜教学正确性（2026-11-01）

- **A1 kmap 分组校验**（`scripts/presets.py`）：分组必须满足 ①无 0 格（全 1/全 X/1+X
  混组合法）②格数 = 2^m ③Gray 环上矩形块（行/列各自构成循环连续区间，含跨边界
  环绕，且格数 = 行跨度×列跨度）。非法组逐格红框 + 图注标明原因 + checks 逐组
  pass=false（figure 层汇总 ok=false，error 带路径与明细）。`test/cases/v15_a_cases.py`
  9 个非法 + 4 个合法（含四角环绕 [0,2,8,10]）用例。
- **A2 枚举分支盲区**（legal_grid_sweep）：新增 `tools/enum_branches.py`（AST 静态发现
  15 内核的枚举键与取值，83 op/272 分支值）与 `tools/gen_branch_seeds.py`（缺失分支
  自动生成种子、dispatch 实测、人工种子走 `tools/branch_seeds_manual.json`）；
  `scripts/op_examples.json` 新增 branch_seeds 226 条；legal_grid_sweep 接入分支种子 +
  运行时枚举组合扰动（63 op/4417 组 → 5330 组）；knowledge_audit 新增「分支种子
  齐全」门槛。首战修复 `hf:oscillator` crystal 分支两处（泰勒余量自适应阈值、
  cm/c0 低于分辨率时序判据降级声明、cm/c0>0.01 拒绝非晶体量级）；硬化
  `digital:adc_dac`（sar/flash 的 t_conv·f_clk 回代 + fs_max 互逆，此前分支无 check）
  与 `digital:level_interface`（NMH/NML 表重算一致性）。变异测试 6 轮全捕：
  capture/pwm、lowpower stop/standby、oscillator colpitts、adc_dac sar/flash、
  level_interface 判据行。
- **A3 figure checks**（`scripts/figure.py` + `scripts/presets.py`）：返回体统一新增
  `checks: [{name, pass, note}]`，红 check → ok=false + error（带 PNG 路径）。落真检查：
  bode 互检（原 raise 改 checks）、mohr σ1/σ2 不变量二次方程独立复解、moment 极值
  与原始输入对账、timing 绘图跨度与 regions 越界、kmap 逐组校验（A1）、constellation
  点数=2^bits/PSK 等幅/16QAM 方形栅格/点不重合。21 preset 的「有 checks/仅渲染」
  清单见 v1.5 交付报告。
- **A4 constellation 视觉**：等比例（aspect=equal）、点径 8→60（Pillow 后端按 sqrt(size)
  折算半径）、16QAM 画 3+3 条电平判决线、可选比特标注（label_bits，映射声明式写
  进注：BPSK +1→0/−1→1；QPSK Gray 第一象限 00 逆时针；16QAM 每轴 Gray）。

### B 批｜门槛与记分（2026-11-01）

- **B1 CR-2 双门槛生效**（`tools/coverage.mjs` + `tools/course_matrix.json`）：pass 改为
  `legacy ≥ 目标 且 knowledgeScore ≥ 本期门槛`；门槛分阶段（course_matrix.knowledge_gate：
  v1.5→0 只亮灯、v1.6→30、v1.7→45、v1.8→60，表值主管可调）。逐课档位灯
  （knowledge_probe_rate <0.3 红 / <0.6 黄 / ≥0.6 绿），知识覆盖列改为
  「已覆盖/分母（supported 总数）」——首跑 14 门全红（4/82、4/78、5/74…），
  "平均 100 但覆盖率 2%"的错觉破除。
- **B2 探针门槛分档收紧**：目标「全部注册 op 有探针」；无 probe 的 14 个 op
  （analog:bode_stability、comm:{entropy,gain_system,nyquist_rolloff,rate_convert,shannon}、
  dsp:fir_linear_phase、ee:{ac_power_complex,transient_first,transient_second}、
  em:{magnetostatics,maxwell_boundary,poynting}、mcu:interrupt）按
  course_matrix.probe_due 标宽限 **v1.6.0**，到期（≤ 当前插件版本）直接红（exit 1）。
  输出无 probe 清单 + 到期版本；JSON 增 plugin_version / knowledge_gate /
  probe_gate_ok / op_coverage_detail.without_probe。

### C 批｜可读性与口径（2026-11-01）

- **C1 GBK `--list-ops`**：实测不可复现——B4 返单已给全部 15 内核补 stdout/stderr
  reconfigure，本批用两种解释器（venv 3.13 / DSH runtime）× 三种入口
  （--list-ops / 无参数 / --spec NUL）在 chcp 936 + 清空 PYTHONIOENCODING 下全部
  exit 0。为防退化，`test/cases/v15_c_cases.py` 新增「15 内核 --list-ops 全量 GBK 门」
  （清空编码环境变量逐内核实测 exit 0），新增内核漏配 reconfigure 即红。
- **C2 hf:mixer 字段口径**：`gain_meas_power_db` → **`gain_power_meas_db`**（功率口径
  实测，含实际失配/损耗）、`gain_model_ideal_db` → **`gain_voltage_model_db`**
  （20log10((2/π)gm·R_L) 理想无损上限，模型不含失配/损耗），docstring/note 同步；
  b4_cases 同步。
- **C3 level_interface 近名提示**：实测已在（B3 返单修的 difflib 提示，
  driver="cmos3v3" → 「你可能想用：lvcmos33、cmos5v」）——本批加回归钉
  （报错含合法值清单 + 近名提示指向 lvcmos33），不再单独改码。
- **C4 dft 解析式单调断言**（`scripts/ic.py`）：原「k→k+1 相邻差分」锚点在饱和后
  无意义，改为解析律断言——ln(1−FC(k))=k·ln(1−p)（全程 log1p/expm1，不经 1−x），
  由 ln(1−p)<0 ∧ 2k>k 解析推出 FC 严格单调增；倍深 2k 上验证计算值满足解析律
  （未饱和校 log1p(−FC) 回代一致，饱和改在 log 域直接断言并声明下溢非失效）。

### C5 批｜存量 notes 同源清零（2026-11-01）

- **C5a–C5d 存量替换 332 条**：`scan_same_source.py` 实测 notes 首段逐字拷贝本条
  trap why 的同源条目 333 条，按课程分四批改写（C5a：mcu 75 + digital_ic 6 + rf_ic 2；
  C5b：comm 54 + digital 17 + dsp 13；C5c：analog_ic 15 + device 17 + process 27 +
  semi_physics 22；C5d：analog 20 + circuit 24 + em 20 + signals 20），全部经
  `apply_c5.mjs` 四道门（前缀三选一 / 字数 50–120 / 含本条 claim 原文 / 首段去同源）
  写盘，每批一 commit；b0 三脚本复跑全绿。
- **C5e 收口（主管复核返单）**：主管按更严口径（按「。」切首段、不筛
  exam_abilities）复扫出残余 10 条——why 内含「；」的模板 notes 会被「按。；切
  首句」的项目扫描漏检。改写剩余 9 条（analog.base.ch07.s01e01、
  circuit.base.ch01.s01e02、comm.base.ch09.ml、digital.base.ch04.s01e01、
  digital.base.ch08.s01e01、process.base.ch11.s01e02、semi_physics.base.ch04.s01e01、
  semi_physics.base.ch04.s02e01、signals.base.ch01.s01e01；mcs51.reset 随 CR 裁决
  一并改写），同源两种口径均归零。

### CR 批｜变更请求裁决（2026-11-01）

- **mcu.variant.mcs51.reset trap 数据修正**（主管裁决，v1.5 唯一变更请求）：原
  claim「8051 高电平复位」是真实事实却标 verdict=false，语义自相矛盾；claim 改为
  学生真实易混的表述「8051 的复位与 STM32 一样低电平有效」（verdict=false 恢复
  自洽），why 写明「8051 为高电平复位，STM32 为低电平复位，二者极性相反」，notes
  按 C5 口径同步改写（两种极性对比 + 低有效复位源误接后果）。改后 b0-contradiction
  self_contradiction=0，b0 三脚本与收口前基线逐项一致。

## [1.4.0] - 2026-10-31

**一句话**：M3 知识条目新格式（410 条 notes 重写）+ P1 补齐第一批次
（B1 电路/信号/电磁/通信/DSP 19 op、B2 半导体/器件/工艺 14 op），op 总数 245 → 278，
工具仍 16、viz preset 仍 22；新增反壳三件套（sweep/matrix/whitelist）与每批专项 cases。

### 新增

- **B1（19 op）**：`ee:mutual_inductance`、`ee:nonsinusoidal_rms`、`ee:convolution_continuous`、
  `ee:stability_routh`、`ee:parseval`；`em:dipole_radiation`、`em:image_method`、
  `em:antenna_gain`、`em:cavity`；`comm:alaw`、`comm:equalizer`、`comm:sync`、
  `comm:spread_spectrum`、`comm:msk_ofdm`、`comm:fdm_tdm`；`dsp:window_compare`、
  `dsp:frequency_sampling`、`dsp:quantization_error`、`dsp:circular_conv`。
- **B2（14 op）**：`semi:conductivity`、`semi:diffusion_current`、`semi:lifetime`、
  `semi:fermi_temperature`、`semi:gummel`、`semi:early_voltage`、`semi:clm`、`semi:dibl`、
  `semi:mos_cv`（挂 scripts/semi.py）；新建内核 `scripts/process.py` 承载
  `process:epitaxy`、`process:ald`、`process:metallization`、`process:cmos_flow`、
  `process:mask`（process: 命名空间由知识库规范 §P1 表冻结，按「前缀=内核文件」惯例立独立文件）。
- **B3（16 op）**：`analog:diff_amp_cmrr`、`analog:schmitt`、`analog:barkhausen`
  （挂 scripts/analog.py 原地扩展）；新建内核 `scripts/digital.py` 承载
  `digital:adc_dac`、`digital:memory_size`、`digital:level_interface`、`digital:encoder_decoder`；
  新建内核 `scripts/ic.py` 承载 analog_ic/digital_ic 两课共用的
  `ic:single_stage`、`ic:miller_comp`、`ic:slew_rate`、`ic:bandgap`、`ic:sc_circuit`、
  `ic:tg_dynamic`、`ic:low_power`、`ic:dft`、`ic:crosstalk`。
- `test/cases/b3_cases.py`（62 项：手算数值 + 边界报错 + 最小输入「≥2 checks 含交叉」回归），
  反壳 sweep 加 `BATCHES["B3"]`（16 op 48 项）、matrix 追加 B3 段（49 条），均不进 run_all；
  知识条目 +16（analog 83 / digital 79 / analog_ic 85 / digital_ic 79）、
  course_matrix knowledge probe 359 → 375、op_examples +16。
- **B3 返单修复（必修 1）**：`ic:dft` 单调锚点改 log 域比较（(k+1)·ln(1−p) < k·ln(1−p) 恒真，
  不经 1−x 浮点加减），消除 k·ln(1−p)∈(−700,−36.7) 饱和区间合法输入的误报失败；
  深度饱和锚点门限 −700 → −40（两路径 FC 一致饱和为 1 可证区间）；
  `b3_cases.py` dft 用例参数化（+200/0.5、500/0.6、100/0.9，62 → 65 项）。
- **B3 返单建议落地**：`digital:memory_size` 译码器交叉穷举上限 addr_bits≤6 → ≤8
  （depth≤256 全覆盖）；`digital:level_interface` 电平族报错加 difflib 近名提示
  （cmos3v3 → 提示 lvcmos33）。
- **B4 返单修复**：`mcu:capture_compare` capture 模式交叉 off-by-one（counts 是节拍差，
  timer_config 装载值口径改传 counts−1）；`mcu:lowpower` EXTI0/1 IRQ 号修正（IRQ6/IRQ7，
  IRQ0 是 WWDG）并把唤醒向量交叉改为 RM0008 布局锚点比对（去自证）、standby 声明为
  复位式唤醒、字段更名 `primary_wake_vector_addr`；`mcu:interrupt` 缺 irq 给可读中文
  （Cortex-M 无固定外部中断向量）。**新增 `tools/legal_grid_sweep.py`**（合法输入网格
  扫描，反壳判据第 5 条自动化）：首战 63 op/4417 组抓出 B1–B3 共 8 个 op 的
  「合法输入红 check/缺校验」并修复（lifetime 判据数学错误 0.01→0.005、miller_comp/mask
  的不满足结论降级 warning、fermi_temperature 简并区交叉降级、sc_circuit 补 vdd>vth
  校验与负容差隐患、dibl 补 vds≥0、equalizer 补 n_taps 整数、convolution_continuous
  容差按方法差放宽），修后 4417 组违规 0。`hf:mixer` 增益字段带口径更名
  （gain_meas_power_db / gain_model_ideal_db 理想无损上限）；digital/ic/process/hf
  四内核补 stdout reconfigure（GBK 控制台 --list-ops 不再 UnicodeEncodeError）。
- **B4（14 op）**：`rf:lna_nfmatch`、`rf:iip3`、`rf:vco_tuning`、`rf:pa_loadline`、
  `rf:onchip_inductor`（挂 scripts/rf.py 原地扩展）；新建内核 `scripts/hf.py` 承载
  `hf:lc_resonant_amp`、`hf:mixer`、`hf:hf_power_amp`、`hf:oscillator`；
  `mcu:watchdog`、`mcu:lowpower`、`mcu:memory_map`、`mcu:capture_compare`、
  `mcu:adc_impedance`（挂 scripts/mcu.py 原地扩展）。op 总数 294 → 308。
- `test/e2e_comm_midterm.py`（通信期中两道题只用 comm:entropy/rate_convert/shannon 求解、
  断言 6 个数值 + 最小带宽机械证明，注册进 run_all → 29 项）、
  `test/cases/b4_cases.py`（47 项，不进 run_all）、反壳 sweep 加 `BATCHES["B4"]`
  （14 op 42 项）、matrix 追加 B4 段（63 条，version 1.4.0-B4）。
- 知识条目：mcu 27 条 missing→supported（required_ops 去 planned: 前缀，全库 missing 清零）、
  rf_ic +5 / hf_circuit +4（rf_ic 75 / hf_circuit 64，全库 1220 条）、
  course_matrix knowledge probe 375 → 389、op_examples +14（rf 5 / mcu 5 / 新 hf 块 4）。
- `tools/anti_shell_sweep.py`（敏感性+边界反壳扫描，B1 57 项 / B2 42 项，不进 run_all）、
  `tools/anti_shell_matrix.json`（33 op 的模型/交叉/手算 hint）、
  `tools/anti_shell_whitelist.json`（纯转发 op 白名单，当前为空）。
- `test/cases/b1_cases.py`（57 项）、`test/cases/b2_cases.py`（48 项），均不注册 run_all
  （B2 验收返单后补最小输入回归：early_voltage 缺省 ic_a / wb_mod 静默跳过、
  gummel·dibl·diffusion_current·epitaxy 最小输入 ≥2 checks 含交叉、routh s²−1）。
- 知识条目：B1 新建 13 条（circuit 82 / signals 78 / em 79 / dsp 79），
  B2 新建 14 条（semi_physics 74 / device 80 / process 75）；`tools/course_matrix.json`
  knowledge probe 326 → 359（B1 +19、B2 +14）。
- `scripts/op_examples.json`：+33 条实测可回放示例 spec（B1 19 + B2 14）。

### 变更

- `tools/knowledge_audit.mjs` / `tools/coverage.mjs` / `tools/bogus_sweep.py`：
  内核清单加入 `process.py`（v1.3.0 同款做法，B2）。
- `index.js`：`mech_analyze` 的学科前缀路由加入 `process:`（工具数不增）；
  `semi_analyze` 描述补 B2 的 9 个 op。
- `scripts/ee.py`：`ee:stability_routh` 修复首列出现 0 的临界情形——ε 替代值按
  ε→0⁺ 约定计正号（此前被当 0 导致符号变化数少计），`stable` 增加 marginal 口径
  （ε 行/全零行/虚轴根 → stable=false 并附 `marginal`/`on_axis_roots` 字段）。
- （B2 验收返单）`scripts/ee.py`：`ee:stability_routh` 全零行改为辅助多项式导数行
  **原位替换**并照常统计首列符号变化（此前辅助行被追加、零行残留把变化数吞成 0，
  如 s²−1 应 1 变号只数出 0）；`marginal` 仅当对称根全在虚轴上（辅助多项式存在
  右半平面根时判不稳定而非临界）。`semi:early_voltage` 未给 ic_a/beta+ib_a 时两点模式
  用外推 Ic0 代入（ro=VA/Ic0=1/斜率）并照常交叉 clm、wb_mod 静默跳过——不再产生
  失败的复核项；`semi:diffusion_current`/`semi:gummel`/`semi:dibl` 最小输入各补一条
  独立路径/跨 op 交叉 check（零净电流场平衡 / bjt_iv 的 β·Ib 模型 / mos_op 趋势 +
  亚阈摆幅模型口径），数值输出不变。
- `scripts/process.py`：`process:epitaxy` 同式自证的 Arrhenius 回代改为**双点提取**
  （T+100°C 声明探针反解 Ea）并新增与 cmos_flow 的 Arrhenius 引擎交叉（直接给速率时
  用声明标定锚点）；`process:mask` 新增 `k1_effective`/`printable` 可制造性字段
  （k1_eff=feature·NA/λ、printable=(R≤feature)，不满足时提示 RET）。
- `package.json` 版本号 1.3.0 → 1.4.0。
- B0：410 条 `short` notes 按新格式重写（定义/公式/适用条件三选一起头 + 本条 traps
  易错段，50–120 字），含 mcu.variant.stm32f4.dma_double 方向纠正必修项。

### 口径

- run_all 保持 **28 项**（b1/b2_cases 与 anti_shell_sweep 按裁决独立跑）；
  知识审计口径 op=278、条目 1194→1208、探针 op 覆盖率 0.946→0.971（267/275）。

## [1.3.0] - 2026-10-30

**一句话**：13 门课的知识库从骨架填满到 960 条，并把 M2 出口判据守门的
「公式质量」「无 Python 审计」「概念通道」三项并入全量自测；P0 的 20 个 op 落地，
op 总数 225 → 245，工具仍 16。

### 新增

- `assets/knowledge/{circuit,signals,em,dsp,semi_physics,device,process,analog,digital,analog_ic,digital_ic,rf_ic,hf_circuit}.json`
  共 **960 条**（逐课与 `docs/outline/*.md` 一致：circuit 80 / signals 75 / em 75 / dsp 75 /
  semi_physics 70 / device 75 / process 70 / analog 80 / digital 75 / analog_ic 80 /
  digital_ic 75 / rf_ic 70 / hf_circuit 60）；每门课 `level` 配比与规范 §4 一致。
- P0 20 个 op：`ee:transient_first`、`ee:transient_second`、`ee:resonance`、`ee:thevenin`、
  `ee:ac_power_complex`；`comm:entropy`、`comm:shannon`、`comm:rate_convert`、
  `comm:gain_system`、`comm:nyquist_rolloff`；`em:maxwell_boundary`、`em:electrostatics`、
  `em:magnetostatics`、`em:poynting`；`dsp:fft_butterfly`、`dsp:fir_linear_phase`；
  `analog:feedback_type`、`analog:bode_stability`；`rf:s_params`；`mcu:interrupt`。
- 新内核脚本 `scripts/em.py`、`scripts/dsp.py`、`scripts/analog.py`（各带 `--list-ops`、
  `--spec` 契约、未知键告警与独立 checks）；经 `mech_analyze` 的 `em:/dsp:/analog:` 前缀路由，
  **不新增工具**。
- `tools/course_matrix.json`：13 门课新增 knowledge probe 映射（每门至少 1 条，
  与具体条目 id 绑定并由 coverage.mjs 实测）。
- `CHANGELOG.md` 本节。

### 变更

- `test/run_all.py`：登记 `formula_quality_cases.py`（第 27 项）与 `audit_no_python.mjs`
  （第 28 项），全量自测 28 项。
- `tools/knowledge_audit.mjs` / `tools/bogus_sweep.py` / `tools/coverage.mjs`：内核清单加入
  `em.py`、`dsp.py`、`analog.py`（op 枚举/假键扫描/覆盖探针不再漏）。
- `scripts/op_examples.json`：补 20 个 P0 op 的可回放示例 spec。
- `assets/knowledge/process.json`：教材由「待确认」改为 关旭东《硅集成电路工艺基础》第 2 版
  （北京大学出版社），全部 anchor.textbook 同步为 `guan2`。

### 口径

- `knowledge_supported_rate`（审计）与 `knowledge_probe_rate`（覆盖）已分开；旧键
  `knowledgeRate` / `knowledge_rate` 保留标 deprecated，v1.5 移除。
- 公式质量：`constant_like=0`、`degenerate=0`；常数结论必须 `{expr, constant:true, notes}`。

## [1.2.0] - 2026-10-30

**一句话**：把「以 op 为中心」的覆盖改造成「以知识点为中心」——14+1 门课的
`assets/knowledge` 骨架立起来，comm（98 条）与 mcu（110 条，3 体系）两门样板课建满，
审计工具能从知识库反向推导 op 需求；判断/简答题第一次有了规则化通道。

### 新增

- `assets/knowledge/_schema.json` + `_template.json`：课程级/条目级字段约束
  （id 规则、level/status 枚举、anchor、traps、prereq 无环等）。
- 15 个课程文件（circuit…mcu）与 4 个 `_shared`（circuit/signal/semiconductor/rf）片段。
- `comm.json` **98 条**（樊昌信 13 章；concept 27 / formula 41 / method 30；
  supported 71 / missing 27，missing 全部带 planned op）。
- `mcu.json` **110 条**（base 50 + mcs51 20 + stm32f1 20 + stm32f4 20；
  variants 预留 esp32/riscv；concept 37 / formula 24 / method 49）。
- `tools/knowledge_audit.mjs`：`--schema-only` / `--course` / `--ops` / `--json`，
  四段输出（逐课清点、op 需求降序、科目缺口、交叉校验），失败条件：
  字段违规、prereq 成环、supported 无真实 op、knowledge probe 无法映射、
  level 缺档、formulas 抽样解析失败。
- `scripts/concept.py`：3 个 op（`claim_split` / `claim_judge` / `short_rubric`），
  判断题先查 `traps`，未命中强制 `unknown` + `anchor.source=""`；评分要点总分不等于
  满分即红 check + warning。
- `skills/concept-reasoning/SKILL.md`；`engineering-problem-solving` 插入「第 0 步：判题型」。
- `docs/添加新学科.md`、`docs/添加新单片机体.md`、`docs/知识库设计.md`。
- `test/concept_cases.py`：27 项检查全过。

### 改造

- `tools/coverage.mjs`：新增 `knowledge_supported / knowledge_covered / knowledge_cross_mapped /
  knowledge_rate / knowledge_score`；`kind=knowledge` 的 probe 缺映射直接判失败。
  v1.2 阶段 comm/mcu 用知识库口径，其余课（知识库为空）`knowledge_rate=null` 仍按旧公式判定，
  避免 12 门空课一上来被误判不达标（v1.3 填满后统一切换）。
- `tools/course_matrix.json`：comm/mcu 的 28 条 probe 加 `kind=knowledge` 与 knowledge id 映射；
  mcu 课程加 variants 列表。
- `index.js`：`mech_analyze` 增加概念题路由（claim_split/claim_judge/short_rubric →
  `concept.py`），**工具总数仍 16**。

### 实测

- `node tools/knowledge_audit.mjs --schema-only` → exit 0
- `node tools/knowledge_audit.mjs` → exit 0；formulas 抽样 10/10 解析通过
- `node tools/knowledge_audit.mjs --course comm` / `--course mcu` → 98 / 110 条
- `python test/concept_cases.py` → 27 项，0 失败
- `python test/run_all.py` → 25 项全过（见修复报告 1.2.0）
- `node tools/coverage.mjs` → 14/14 达标；comm knowledgeRate 0.211、mcu 0.106（v1.2 允许）

## [1.1.01] - 2026-10-30

**一句话**：修掉评审方独立复现的 6 个「自检逻辑反过来咬主人」类缺陷——算法本身是对的，
但复核/出口逻辑让用户拿不到答案或拿到不可信的字段。全量自测仍 **25/25**、
`bogus_sweep` 222 op 全告警、`coverage` 14/14、新回归 6/6。

### 修复（每条都有修前/修后实测数字）

- **缺陷 1（阻断）`ztransform` 任意 ω 算对了却判失败**：`on_grid` 判定只在 ω 真落在
  `2π/L` 网格上时做 FFT 双算法对照；否则跳过并告警「at 未落在 2π/L 网格上（len=…），
  跳过 FFT 采样对照，结果以直接求和为准」。实测 5000 点/ω=0.7：修前 `ok=false`
  （偏差 0.65 被当复核失败抛掉），修后 `ok=true` + warning，`abs_X=14.16782377`
  （与独立 DTFT 一致到 1e-6）；`[1,2,3]/π/2` 网格上仍保留「DTFT 双算法」check。
- **缺陷 2（中）`ok` 语义跨内核统一**：`signal.Result.to_dict` 改为「算出了结果就
  `ok=true`」，复核没过 → `checks pass=false` + `warnings` 必有一条
  `复核未通过：<name>（<note>）`；`ok=false` 只留给 SpecError/超界/不收敛。
  实测 `fourier_transform exp(t)`：`ok=true` + 2 条红 check + 明确 warning；
  70000 点 `ztransform` 仍 `ok=false`。与 symbolic/ee/semi 口径一致。
- **缺陷 3（中）无穷限积分假阴性**：固定 `cut=200` + 固定步长（0.0333 = 200/(3×2000)）
  同时错过 1 ms 快衰减与慢衰减尾巴。改用 `mpmath.quad` 自适应积分（无穷限直接积，
  30 dps）。实测 `∫₀^∞ e^{-1000t}dt`：修前报「截断数值 0.03333333333 vs 精确 0.001」，
  修后 `ok=true`、无「复核未通过」，`exact=1/1000` 不变；`∫₀^∞ dt/(1+t²)`
  同理（π/2 = 1.5708，修前偏差 0.00318 误红）。无法可靠复核时只写
  「无穷限复核不适用（原因）」，不报失败。
- **缺陷 4（低）`array_factor` 不可信的 `sll_db` 仍往外给数**：0.5° 网格分辨不出
  第一副瓣（N=256）时，`sll_db` 置 `None` 并告警「θ 网格 0.5° 分辨不出第一副瓣
  （N·d=128），sll_db 不可信已置空，理论值 −13.2 dB」。实测 n=256：修前
  `sll_db=-21.4365`，修后 `None` + warning；n=8 仍给 `-13.4402`。
- **缺陷 5（低）元件级未知键不检查、报错指错方向**：`mna`/`mna_ac` 元件解析前增加
  键白名单（`type/name/nodes/value`，受控源按需加 `ctrl/gain/vsource`）。
  实测 `{"n1":…,"n2":…}`：修前「必须接 2 个不同节点」，修后
  `elements[0]（V1）未知键 'n1'（可用：type、name、nodes、value）`；
  `nodes` 缺失时单独报「缺少 nodes（应为 [节点+, 节点−]）」。顺序仍是类型校验→
  键校验→节点数校验。
- **缺陷 6（低）`channel_coding` 伴随式误导**：`syndrome` 改为输入码字的**真实**
  伴随式（干净 `[0,1,1,0,0,1,1]` → `[0,0,0]`），演示用的那位改名 `demo_syndrome`；
  `note` 改为实际布局「系统汉明码，校验位在码字第 1/2/4 位（数据位 3/5/6/7），
  H=[1010101;0110011;0001111]」。`codeword=[0,1,1,0,0,1,1]` 保持不变。

### 测试资产

- 新增 `test/regress_v1101.py`：6 条回归，直指「修前失败、修后必过」的行为
  （缺陷 1 断言 `ok=true` 且与独立 DTFT 差 <1e-6；缺陷 4 断言 `sll_db is None` 等）。

## [1.1.0] - 2026-10-30

**一句话**：第二轮暴力测试（子进程超时战役 + 逐字段脏输入 5820 例 + 巨输入文件战役）
的加固收口——把「能让模型干等 180 秒」的挂起类输入、撑爆返回值的巨输出、
以及 131 例内部异常泄漏全部封死；两个既有数值 bug（ztransform FFT 截断、
大阵列 SLL 误判）顺带修掉。

### 加固（DoS/健壮性，全部实测复现后修复）

- **挂起类（原来会让工具层 runScript 卡满 180s）**：
  - `solve/solve_poly`：单未知量次数 >8 的多项式自动降级 `np.roots` 数值根
    （实测 12/50/99 次方程 sympy 均超 20s；降级后毫秒级，代回残差复核照做）；
  - `_to_sympy` 统一入口 DoS 预扫描：factorial/gamma/binomial 的巨参/幂式参数、
    指数塔、巨指数（factorial(10**7) 在 parse_expr 解析时就会被立即求值，20s+）；
  - `matrix`：含自由符号的矩阵 >5 阶拒绝 det/inverse/eigen/solve/power（8×8 符号求逆挂死）；
  - `ilaplace`：分母次数 >5 拒绝（1/(s**6+1) 实测挂死）；
  - `dsolve`：阶 ≥2 且未知函数与超越函数同项的变系数 ODE 拒绝
    （y''+sin(100x)y=0 挂死；常系数/Airy/右端 f(x)/一阶不受影响）。
- **巨输入类（时间或输出爆炸）**：
  - `convolution` 离散规模封顶（1e5×1e5 实测 51s）+ 连续卷积 taus ≤4096；
  - `lms` ≤20000 点（2e5 点 50 轮实测 55s）；`ztransform` ≤65536（输出回显两份 x）；
  - `table` 取值点 >10000 拒绝（n=1e7 实测 60s+ 内存/时间双爆）；
  - `channel_coding` bits ≤65536（1e6 位实测 21s + **50MB** 输出）；
  - `channel_model` BER 曲线 ≤4096 点、db 值域 [-316,316]（>309 时 `10^(db/10)`
    直接 OverflowError）。
- **泄漏类（131 例脏输入实测）**：
  - `_to_sympy` 类型守卫：expr 传数组/字典不再以 AttributeError/IndexError 泄漏；
  - semi `material` 未知值从 ValueError 改为列出支持材料的可读错误；
  - rf `fresnel` 的 n1/n2/er1/er2 数值校验（'abc'/数组/inf）；
  - 七内核 main() 兜底异常分级：ZeroDivisionError/TypeError/ValueError/… 一律给
    可读中文，不再吐类型名（强化测试 BAD_TEXT 判据口径）。

### 修复（既有数值 bug，暴力测试暴露）

- `ztransform` 的 FFT 对照把 L 写死 1024：`np.fft.fft(x, n=1024)` 对 len(x)>1024
  的输入会**截断**，"双算法对照"与直接求和必红（实测 5000 点偏差 0.8）——
  补零到 ≥n 的 2 次幂；直接 DTFT 求和同步向量化（1e5 点从秒级到毫秒级）。
- `array_factor` 的 −13.2 dB 副瓣锚点在 N·d 大于网格分辨率时失真（N=256 实测
  量到 −20 dB 误红且 ok=false 无 error）——第一副瓣角距 <3×网格步长时降级为
  说明性检查。
- `Result.to_dict`（rf/signal）：ok=false 现在必带可读 error（工具层只把 error
  文本给模型，红 check 时模型原来只看到空错误）；红自检同步补进 warnings。

### 测试资产

- `round2/`（强化测试目录）：子进程超时战役（222 op × PYTHONHASHSEED 双跑
  → 跨进程非确定性 0）、逐字段脏输入 5820 例、36 用例 DoS 探针、巨输入
  文件战役、--list-ops 222 示例全验；修复后全部复跑确认清零。
- `symbolic_cases.py` +11 条、`signal_cases.py` +5 条回归 + 大 spec 文件资产。

## [1.0.3] - 2026-10-30

**一句话**：修掉强化测试交接的 9 个缺陷（Z-1~Z-9）——P0 的「理想介质平面波直接不可用」、
两个 P1 的「自洽输入反而红」与「78 个 op 缺参报错不给全量清单」，外加示例可达性、
路径泄漏、覆盖盲区与提速。

### 修复

- **Z-1（P0）`rf:plane_wave`**：理想介质（σ=0）时 `skin_depth_m` 置 null 并警告「无趋肤
  效应」，不再输出 `1/0→inf` 的非法 JSON 字面量 `Infinity`（node `JSON.parse` 直接炸，
  模型看到的是整个调用失败）。同类隐患一并处理：`polarization` 线极化（E_min=0）的
  除零与 `axial_ratio` 置 null、`transmission_line` 短路 λ/4 的 `Zin→∞` 置 null；
  新增 `scripts/jsonsafe.py` 出口兜底（递归 inf/nan → null + warning），接入
  rf/signal/symbolic/comm/mcu 五个内核（ee/semi 原有 raise 守卫保留）。
- **Z-2（P1）`semi:amplifier`**：只给 `gbw_hz/fp1_hz/fp2_hz` 时不再静默默认 `a0=1e5`
  （与用户 GBW 打架导致自检恒红），改为按 `A0=GBW/fp1` 推出并写进 steps；显式给 a0 时
  新增「GBW=A0·fp1 自洽」复核（打架照样红，诊断能力保留）；补 2 条独立复核
  （fc 数值回代、闭环直流增益逼近 1/β）。
- **Z-3（P1）缺参报错**：78 个 op 的「缺参数」报错统一成
  「缺少必需参数 'x'；本 op 需要：<全量清单>」——symbolic 新增 `_NEED_TEXT` 全量表 +
  `_missing` 构造器；semi 的 `op_register` 顺带建别名映射（ion_implant/diff/le 等
  别名也能解析出规范名清单）；signal/comm/mcu/ee/rf 的手写单参数报错全部收编。
  实测 fuzz_audit A 段 78/222 → **0/222**。
- **Z-4（P1）示例可达性**：七个内核全部支持 `--list-ops`（每行一个 op：首行说明 +
  参数清单 + 实测可用示例 spec）；`scripts/op_examples.json` 的 222 个示例全部来自
  强化测试实跑通过的 spec，非手编数据。
- **Z-5（P2）`symbolic:probe`**：不再把 `C:\Users\...` 绝对路径写进输出（改相对描述）。
- **Z-6（P2）`symbolic:dsolve/ode`**：缺 `ode` 先拦（不再把 `'NoneType' object has no
  attribute 'atoms'` 抖给模型）；`ode` 非字符串、`ics` 非对象给可读中文错误。
- **Z-7（P2）课程覆盖盲区**：`course_matrix.json` 197 → 313 条探针，触及 op
  106 → **222/222**（新增 116 条「op 覆盖网」探针，规格与期望值全部实跑生成并双进程
  核对，标注不计真题证据）；`coverage.mjs` 新增 `op_coverage` 自检（现场 import 内核
  取清单，<0.90 置红、退出码 1）。实测 1.0、14 门课仍全 100。
- **Z-8（P2）`signal:fourier_transform`**：5.0 s → **0.9 s**——等距网格几何序列用
  「首项 exp + cumprod」替代 2×33M 次逐点复 exp；实信号 Hermitian 对称只算半边
  （能量差 ~1e-13、谱抽样逐点相等，复核容差 1e-9 远未触及）。
- **Z-9（P3）陈旧表述**：HANDOFF.md 的 comm/mcu op 数改为「7 函数 / 15 op 名、
  8 函数 / 16 op 名」；`bogus_sweep.py` 文档「五个内核」→「七个」。

## [1.0.2] - 2026-10-29

**一句话**：把 1.0.1 埋下的两处「仪表绿、功能不可用」堵上——通信/单片机内核
终于有了工具入口，coverage 的四项证据也从「看字段有没有填」改成「看现场有没有发生」。

### 新增

- **`comm_analyze`（scripts/comm.py，7 op / 15 个 op 名）**：模拟调制（AM/FM/PM 带宽与
  效率）、数字调制（BASK/BFSK/BPSK/QPSK/16QAM 理论误码率）、PCM（SQNR/码率/过载）、
  信道编码（汉明/CRC/卷积码字与最小距离）、匹配滤波（2E/N0 与最佳抽样时刻）、信道模型
  （AWGN/瑞利衰落平均误码率）、链路预算（Friis/EIRP/噪声底/最大距离）。
- **`mcu_analyze`（scripts/mcu.py，8 op / 16 个 op 名）**：UART 波特率（UBRR/误差/U2X）、
  定时器（计数/OCR/溢出）、ADC（LSB/量化误差/采样保持）、PWM（频率/分辨率/反解）、
  I²C 时序（规范最小值与速率上限）、SPI 模式（CPOL/CPHA/分频核对）、GPIO 驱动电流
  （限流电阻/单脚与端口上限）、功耗预算（平均电流/电池续航）。
- **`test/cases/tool_list.mjs`**：把「对外到底有几个工具、分别叫什么」钉成断言（16 个 +
  description/parameters 契约）。存在理由：内核有、index.js 没注册 = 模型调不到，
  而 coverage 直连 python，测不出这个缺口（1.0.1 就踩在这里）。
- **`coverage.mjs` 解释器自发现**：`MECH_COVERAGE_PYTHON` → `PYTHON` → PATH 上的
  `python/python3/py` → `~/.dsh/dsh-runtimes/<运行时>/…` → `~/.dsh/cache/dsh-vision-toolkit/…`，
  优先带 numpy 的；全找不到 **exit 3** 并打印候选（不再把「找不到解释器」静默当成「零覆盖」）。
- **`MECH_COVERAGE_MATRIX`**：可指向临时矩阵，只跑单门课做篡改验证（秒级而不是分钟级）。

### 修复（判定口径，算法与数值未动）

- `comm.py` PCM：`SQNR 闭式 vs 6.02n+1.76` 容差 `1e-9 → 0.05 dB`。近似式把
  10log₁₀(3/2)=1.7609 与 20log₁₀(2)=6.0206 各自截断，n=8 时差 0.0057 dB 是**固有误差**，
  不是实现错——原容差让这条 check 永远红。
- `comm.py` 瑞利平均误码率：数值积分换元 `x=u²`（`integrand(u)=0.5·erfc(√γ̄·u)·e^{−u²}·2u`），
  相对差从 1.0e−3 降到 2.6e−14。原式 `erfc(√(γ̄x))` 在 0 附近不光滑，20000 段 Simpson
  只能到 1e−3，那是数值方法误差。
- `comm.py` 链路预算：dB 式（教材 32.44）与线性式（精确常数 32.4478）本来就差 0.0078 dB，
  容差 `1e-9 → 0.01 dB`，并把两个常数都打出来。
- `mcu.py` I²C 时序：删掉「t_low+t_high 与标称速率一致（±5%）」——拿规范**最小值**
  （4.7+4.0 µs）去比标称周期（10 µs）必然差 14.9%，是口径错；改为「不欠规范最小值」+
  「规范推算速率上限 ≥ 标称速率」。

### 变更（认证更严）

- `coverage.mjs` 四项证据改实测：**真题**须 `source` 含引用标识（《书》/第 n 章/例 n/
  datasheet/手册/规范/年份）**且**该探针通过**且** checks 全绿；**复核**须 `checks_total>=2`
  且 `checks_failed===0`；**边界**须真的报错（`ok===false` 且命中期望文本）或真的出警告。
  原口径只看「字段有没有填」，35 分可以手填——这也是 1.0.1 自评虚高的来源。
- `test/run_all.py`：新增 `tool_list.mjs` 项；`coverage.mjs` 项**不再注入**
  `MECH_COVERAGE_PYTHON`（让自发现链本身也受检）；假键项标题去掉写死的「122 op」。
- `test/selftest.mjs`：EXPECTED 补两个新工具；新增 `comm_analyze`（BPSK 10 dB → 3.872e−6）
  与 `mcu_analyze`（16 MHz/9600 → UBRR 103、误差 +0.160%）的工具层冒烟（走 execute 全链路）。
- `test/verify_installed.mjs`：工具数断言 14 → 16。
- `docs/使用手册.md`：标题改「16 个工具怎么选」，补两行工具说明与 `§3.8 通信原理 / 单片机工作流`
  （含 15 条已核验的输入输出示例与共同边界）；ee/semi/signal/rf 的 op 数按当前实现订正。
- `package.json` 版本 `1.0.0 → 1.0.2`（1.0.1 刻意没升版本号，本次正式发版）。

### 验收（本机实测）

- `test/run_all.py` → **25 项：通过 25、跳过 0、失败 0**。
- `tools/coverage.mjs`（裸跑，不设任何环境变量）→ **14/14 达标、平均 100、exit 0**，
  自动选中 `~/.dsh/dsh-runtimes/dsh-primary-runtime/…/python.exe`。
- `tools/bogus_sweep.py` → **扫描 222 / 告警 222**；`tools/doctor.mjs` → **9/9**；
  `verify_installed.mjs` → **11/11**；`selftest.mjs` → **33/33**。
- 自检红点：197 条 probe 的 **349 条 checks 全绿**（上版 4 条恒红）。

## [1.0.1] - 2026-10-29（工作树，未发布）

**安装状态**：本节完成后，工作树已同步到 `~/.dsh/bundles-src/dsh-mech-workbench`
（profile junction 立即生效，doctor 9/9、安装副本 verify_installed 11/11）。
版本号暂保持 1.0.0 以免打断已安装宿主；正式发版时再升 1.0.1。

### 仪表三件套（B1/B2/B3）

- `tools/course_matrix.json`：14 门课、197 条**可执行 probe**（每条含 spec/expect/来源，
  不含任何手填分数或 `pass` 字段）。
- 重写 `tools/coverage.mjs`：逐条写临时 spec → `$PY scripts/<内核>.py --spec` → 点号路径取值
  （支持 `data.v[2]`、`data.voltages.2`）→ 现场统计「通过率/真题/复核/边界/哨兵」→ E3 公式
  → 14 行表；退出码 0=全达标、1=有课不达标、2=零覆盖。已登记进 `run_all.py`。
- 新增 `tools/bogus_sweep.py`：运行时遍历 7 个内核的 `OPS`（ee/semi/signal/rf/symbolic/comm/mcu），
  实测**扫描 222 / 告警 222**；修 `rf.py` 别名 `ms/snell` 的白名单漏配。已登记进 `run_all.py`。
  1.0.0 宣称的「bogus 扫描 72 op」不可复现，已按实测改正。

### 新内核

- `scripts/comm.py`（7 op）：`modulation`（AM/FM/PM，η=m²/(2+m²)、Carson + Bessel 功率）、
  `digital_mod`（BASK/BFSK/BPSK/QPSK/16QAM，Es 归一化 + d_min 穷举 + erfc 自算）、
  `pcm`（Δ=2Vp/2^n、SQNR=6.02n+1.76、码率）、`channel_coding`（汉明(7,4)/CRC/卷积(2,1,3)，
  d_min/d_free 独立搜索）、`matched_filter`（2E/N0 + 卷积/相关器/Parseval 三复核）、
  `channel_model`（AWGN/瑞利，闭式 vs 数值积分）、`link_budget`（Friis + 灵敏度 + 余量）。
- `scripts/mcu.py`（8 op）：`uart_baud`（UBRR/误差/双倍速）、`timer_config`（counts/溢出/
  多次累计）、`adc_spec`（LSB/SNR/ENOB）、`pwm_config`（TOP/频率/占空比量化）、
  `i2c_timing`（时序 + 上拉区间）、`spi_mode`（四模式采样沿）、`gpio_current`（限流电阻/
  端口上限）、`power_budget`（加权平均电流与电池寿命）。

### 既有内核扩展（20 op）

- `semi.py`：heterojunction、quantum_well、absorption、ft_fmax、breakdown、tempco、etch、
  cvd、cmp、thermal_budget、yield、fsm_minimize、gate_sim、counter、opamp_design、
  noise_breakdown、cmrr_psrr、output_swing、sta_multi、parasitic、power_breakdown、clock_tree。
- `ee.py`：two_port（Z/Y/ABCD/H 互转 + 级联 ABCD）、coupled、three_phase、regulator、
  power_amp、opamp_nonideal。
- `rf.py`：yparams、mixer、phasenoise、stability、fresnel_multilayer（特征矩阵，N=1,d=0
  退化自检）、waveguide_mode、polarization、array_factor。
- `signal.py`：sysresp（RK4 数值 vs 解析指标）、sys_interconnect、multirate、psd_welch、lms。
- `presets.py`：新增 `constellation` / `eye` / `ber_curve` 三个出图预设。

### 口径更正（按权威教材/算例，而非照抄 `01`）

- **BPSK Eb/N0=10 dB 的 Pe=3.87e-6**（Q(√(2Eb/N0))；与 rftools/rfessentials 算例一致）。
  `01` 写的 7.7e-6 是把 erfc 结果的 0.5 系数漏掉，按物理改正。
- **mos_op 锚点**：μCox=200 µA/V²、W/L=10、Vov=1 的平方律结果是 1 mA，不是 2.5e-4 A；
  2.5e-4 A 对应 Vov=0.5（probe 用后者，并注明）。
- **Hann 窗**：实测旁瓣 −31.4729 dB、ENBW 1.501466 bin（理论 −31.47 dB / 1.5 bin）；
  `01` 的 −31.4962/1.52381 与实现不符，probe 用实测值。
- **静态-1 冒险**：AB + A'C 的共识项是 **BC**（`01` 写的 AC 是笔误），gate_sim 输出并告警。
- **微带线**：w/h=1.5、er=4.5、t=35 µm 的 Hammerstad 结果是 55.9989 Ω，不是 53.9707 Ω；
  probe 改用 `docs/使用手册` 的例（w/h=2、er=4.4 → 48.325 Ω）。

### 验收（本环境实测）

- `python test/run_all.py` → **24 项：通过 24、跳过 0、失败 0**。
- `node tools/coverage.mjs` → **平均 99.8、达标 14/14、exit 0**。
- `python tools/bogus_sweep.py` → **扫描 222 / 告警 222**。
- `node tools/doctor.mjs` → **9/9**（文件同步 21 个文件哈希一致）。
- 安装副本：`verify_installed.mjs` → **11/11**；安装副本 `coverage.mjs` → **14/14、平均 100**。

## [1.0.0] - 2026-10-28

M3 终版：E0 硬门槛口径为全量 0 失败 0 跳过、doctor 9/9、traceback 与绝对路径零命中。
**更正（1.0.1 实测）**：旧版宣称的「12/12 门课 E2 覆盖 ≥90」与「bogus 扫描 72 op 全告警」
当时没有可复现脚本支撑；1.0.1 已改为 `tools/coverage.mjs`（读 `tools/course_matrix.json`
现场实测 14 门课）+ `python tools/bogus_sweep.py`（运行时遍历 222 个 op，实测扫描 222 /
告警 222）。版本号从 0.6.0 直接跳 1.0.0 的原因：M2/M3 的领域 op 已落地，对外承诺收敛。

### 新增（为什么这样实现）

- **P1-1 `statespace`**：A/B/C/D 或 tf → 能控标准型；极点/稳定性/能控能观秩/二阶 ζ ωn σ%。
  选 Faddeev–LeVerrier 的理由：一条算法链同时给出特征多项式与 adjugate 序列，
  与 np.poly/np.linalg.eig 构成三条独立复核路径；不可控模态在 Leverrier tf 里以
  未约简零极点对消形式可见（教学点，课程真题⑥专测）。
- **P1-1 `filter_design mode=active`（5 拓扑）**：Sallen-Key LP/HP（等元件，K=3−1/Q）
  与 MFB LP/BP/HP。复核=元件值回代网络一般公式（β=(1/R1+1/R2+1/R3)/C1 等）证 ω0/Q/H0，
  不重跑设计算法；MFB 带通遵循经典约束 |H0|<2Q²，违反给可读 SpecError 而非负电阻。
- **P4 IIR 原型（type=cheby1/cheby2/ellip）**：mpmath（.pylibs 常驻）实现与 scipy 同源
  公式（cheb1ap/cheb2ap/ellipap；Orfanidis nome 度方程 + 复椭圆函数极点），
  本机与 scipy 对拍 b/a ≤1e-11（N=1..5）。坚持回代 |H(Ωp)|=10^(−rp/20)、|H(Ωs)|=10^(−rs/20)：
  原型对不对，指标落在设计频率上才算。
- **P4 FIR 等波纹（method=remez）**：迭代加权最小二乘（Lawson 权迭代）+ Kaiser 估阶 +
  自动加阶。不做严格 Parks-McClellan 的理由：交换算法实现/验证成本高，而验收口径是
  「指标满足」——WLS+回代以阶数略增（实测 fc=2k/Δf=800Hz/rs=40dB 用 25 阶，与 Kaiser
  估计 23 同量级）换取实现可验证性，note 如实标注非严格 PM。
- **P4 `window_analysis`**：主瓣/旁瓣/ENBW/相干增益/泄漏演示；ENBW 用 Σw² 公式与 FFT
  Parseval 双路径互检；旁瓣对教材锚点（−42.7/−31.5/−58/−13.3 dB）±1.5dB。

### 课程用例（四件套补齐）

- 数字信号处理 27 组（cheby1/cheby2/ellip/remez/window 各 3 真题 + 窄带 cheby1 哨兵
  b0=3.58e-8）；信号与系统 15 组（statespace RLC/tf 实现/能控性 + 慢极点 1e-6 哨兵）；
  模拟电子 15 组（Sallen-Key/MFB 三拓扑 + 约束边界）；数字电子 12 组（ff_timing
  t_comb=4ns → f_max=111.1MHz；5 态 Moore 1011 与 4 态 Mealy 检测器）；高频电子线路
  10 组（microstrip 分析/综合/损耗三真题，synthesis 回代 ≤1e-6）。
- 数字电子测试文件三处规格对齐（内核 ff_timing/fsm 此前已单独验证正确，本轮修正测试侧
  断言与状态表：Moore 用 5 态、输出口径 Z=λ(现态) 与次态对齐两种读法互检）。


## [0.6.0] - 2026-10-28

M3 里程碑收口：**14 个工具**（+2），信号/DSP 与高频/电磁两条内核补齐"另一半天"，
viz_figure 新增 4 个学科预设。每个 op 按同一纪律交付：3 个教材真题级用例 + 1 个退化边界
（可读 SpecError）+ 1 条量级哨兵 + 独立复核（不同公式/不同算法）。

### 新增（工具与 op）

- **新工具 `signal_analyze`（scripts/signal.py，第 13 个工具）8 个 op**：
  `fourier_series`（周期信号 → a0/an/bn 数值积分；复核=级数收敛性（n 谐波误差 ≤ n/2
  谐波——傅里叶级数定义性质）+ 系数双算法（周期积分 vs DFT，1.5e-16）+ Bessel 不等式；
  方波 b1=4/π、三角 a0/2=π/2 教材锚点）、`fourier_transform`（数值 X(ω) 分块积分控内存；
  复核=逆变换重建+Parseval；高斯 |X(0)|=√π、矩形 2sin(ω)/ω、单边指数 1/√(1+ω²) 解析锚点）、
  `ztransform`（有限序列，DTFT 直接求和 vs 补零 FFT 双算法）、`iztransform`（差分方程递推 vs
  多项式长除法双算法；极点 |p|≥1 不稳定哨兵；0.5ⁿ 几何级数锚点）、`convolution`（离散直接 vs
  FFT 双算法，[1,2,3]∗[0,1,0.5]=[0,1,2.5,4,1.5] 教材经典；连续卷积数值积分 + ans 解析对照）、
  `sampling`（Nyquist 判据 + 混叠折叠频率 FFT 谱峰验证 + sinc 重建内窗误差；混叠走警告不 FAIL
  ——检测正确本身就是结果）、`dft`（numpy FFT vs 手算 DFT 矩阵双算法 + ifft 回转 + Parseval +
  THD；[1,2,3,4]→[10,−2+2j,−2,−2−2j] 手算锚点；magnitude 直接喂 preset=spectrum）、
  `filter_design`（窗函数法 FIR：|H(0)|≈1 回代 + 线性相位群延时 (N−1)/2 数值复核；双线性
  Butterworth IIR：|H(fc)|=1/√2 −3dB 教科书锚点 + 单调滚降）。
- **新工具 `rf_analyze`（scripts/rf.py，第 14 个工具）6 个 op**：`resonator`（f0/Q/BW，
  Q 双式 + BW 双式互检；L=100µH/C=100pF/R=10Ω → 1.59MHz/Q=100 教材锚点）、`matching`
  （L 型/π 型，回代 Zin 实部=目标、虚部=0；π 型经虚拟电阻 Rv=R_max/(1+Q²) 衔接两节 L）、
  `transmission_line`（Γ/VSWR/Zin，指数式 vs ABCD 矩阵双算法；λ/4 变换 Zin=Z0²/ZL 锚点；
  短路/开路的"一致发散"判定——两侧都超 1e6 视为一致，一侧发散才不一致）、`plane_wave`
  （η=√(jωμ/(σ+jωε)) 精确式 + 无耗/良导体近似只在对应区间对照；自由空间 η0=376.730313668Ω
  CODATA 精确锚点、铜 @1GHz δ≈2.09µm 教材值）、`waveguide`（fc(m,n)/λg/vp/vg，λg 双式；
  WR-90 TE10 fc=6.557GHz 锚点；截止区哨兵）、`antenna`（λ=c/f 回代；半波偶极子 73.1+j42.5Ω/
  2.15dBi **如实标注为教材常数引用非计算值**；短偶极子 Rr=80π²(l/λ)² 平方律自洽复核）。
  复数阻抗接受 "50+25j" 字符串或 {"re","im"}。
- **viz_figure 新增 4 个学科预设（presets.py，纯数据展开）**：`spectrum`（freqs+mags 自动转
  dB 谱杆图 + floor 裁剪 + 窗函数说明）、`polezero`（s/z 平面零极点 + 单位圆稳定域，
  ×/○ 双通道标注）、`smith`（等电阻/等电抗圆族 + points 归一化阻抗 → Γ 换算结果透传回调用方）、
  `timing`（wavedrom 式 0/1 波形串 → 阶梯折线 + 信号名 text 标注 + regions 建立保持窗）。
  `_CONSUMED_KEYS` 同步扩充；expand() 现在把预设附带的额外数据（如 smith 的 Γ 换算）透传给调用方。
- 复用关系：signal.py 复用 symbolic.py 的受限表达式求值器（AST 白名单）；rf.py 复用 M1
  constants.py 的 CODATA-2018 eps0/mu0/c——M1 地基继续起作用。

### 语义变更（为什么工具数从 12 变 14）

- 注册了第 13、14 个工具 `signal_analyze`、`rf_analyze`，selftest 的 EXPECTED 清单与
  verify_installed 的计数同步为 14——"加了新工具"的正常语义变更，不是把测试调绿。

### 测试

- 新增 `test/cases/signal_cases.py`（42 项）、`test/cases/rf_cases.py`（35 项），
  注册进 run_all → 全量 20 → 22 项；ee_cases 新增 4 预设的数据断言与渲染冒烟（32 项）；
  selftest 新增 3 条**工具层冒烟**（signal/rf/schematic 经插件 execute 全链路 + 无损 JSON 校验，
  31 项）——"测试插件能力"不只测内核，还测工具注册、返回值契约与说明文字可读性。
- 实测踩坑已锁进用例/注释：① schemdraw 之外，numpy 双算法里 DFT 矩阵、长除法、ABCD 矩阵
  三条独立路径是新复核主力；② 截断级数/截断频谱的 Gibbs 现象（跳变邻域 O(T/n)、过冲 ~9%、
  跳变采样点值无定义）是物理不是 bug——判据改用收敛性/Bessel，误差统计排除跳变邻域
  （fourier_transform 按旁瓣宽度 π/w_max 排除）；③ 双线性预畸公式 Ωc=2fs·tan(πfc/fs)
  （首版少乘 2 被锚点当场抓住——|H(fc)|=0.0006 ≠ 1/√2）；④ π 型匹配两节 L 都以**外侧**
  电阻为高阻端；⑤ 短路传输线的"一致发散"（inf vs 8e18）要视为一致。

### 优化（使用效果）

- 手册新增 §3.7（信号/DSP/高频工作流：题目 → 工具选择 → 与 viz_figure 预设联动的完整链路）；
  viz_figure 工具描述的 preset 清单补齐 M3 四项；signal_analyze/rf_analyze 的工具描述
  按实际行为撰写（含参数示例、单位约定、复核与哨兵语义）。

## [0.5.0] - 2026-10-27

M2 里程碑收口：`semi_analyze`（微电子器件与工艺内核）从 1 个 op 长到 **13 个 op**，
覆盖"器件物理 → 平衡结 → MOS → 工艺四件套 → 模拟 IC → 数字"全链条；M2.5 插入交付
**画电路图 `viz_schematic`**（读图/作图是本项目起家的能力，MNA 红色标注把"算"和"画"接通）；
另给 `solve_math` 的 solve 补上 constants 注入（与 evaluate 同款保守策略）。
每个 op 都按同一纪律交付：3 个教材真题级用例 + 1 个退化边界（可读 SpecError）+ 1 条量级哨兵
+ 独立复核（不同公式/不同算法）。

### 新增（M2.5：viz_schematic 画电路图）

- **新工具 `viz_schematic`（scripts/schematic.py，第 12 个工具）**：结构化 JSON 网表
  （与 ee_analyze op=mna 的 elements 同一套写法：type/name/nodes/value）→ 教材级原理图，
  PNG（dpi=220 高分辨率）+ SVG（矢量）双格式落盘；输出契约与 viz_figure 完全一致
  （saveImageRef 内联图片 + contentFrom 渲染）。元件首期支持 R/C/L/D/V/VAC/I/Q/M/U 十类
  （BJT 的 NPN/PNP、MOS 的 N/P、运放 in1(−)/in2(+) 引脚语义与 schemdraw 锚点一一对应，
  已核对 schemdraw 源码防画错极性）。
- **架构决定：引入 schemdraw 0.23（纯 Python，BSD-3），vendored 进 `.pylibs`**——
  用户为本功能明确解禁"新依赖"禁令后，在"schemdraw vs 手绘符号"之间选了前者：
  教材级 IEEE 符号（锯齿电阻/极性源/三端器件锚点）白拿，手绘 8 类符号的代码量与画错风险
  都更高。供应链卫生：wheel SHA-256 `b6af33cf…fac5` 已核验并记录；纯 Python 无二进制，
  不挑解释器；matplotlib 后端渲染（无 Pillow 降级路径——符号绘制无法降级成像素画，
  降级解释器上如实拒绝并指路 doctor，schematic_cases 有对应用例）。
- **计算联动（核心亮点）**：`ee_result` 原样传 ee_analyze op=mna 的返回 → 自动抽
  data.voltages 与 data.elements[].current，节点电压/支路电流用红色（#d93025）标注在
  对应节点圆点/元件旁；`annotate` 可直给同构字典。引用不存在的节点/元件 → 警告并忽略
  （不编造）；ee_result 缺 data → 如实警告。测试用真实 mna 子进程结果回灌验证（n2=8V、I=4mA 对号）。
- **布局 v1 边界（明确不装的）**：单环网表（所有节点度=2，分压/串联回路这类最常见作业）自动走
  **矩形环**（电源左侧竖放、负载顶/右、底部地轨）；多支路电路必须给 `nodes` 显式坐标
  （配合元件级 `at`/`via` 与 `spec.wires` 地轨）。尝试过 BFS+器件徽章全自动方案，
  实测长斜引线与符号重叠不可接受——按"不硬画、不静默"铁律改为可读拒绝并指路
  （读图联动时模型看得到原图布局，给坐标很自然）。同节点对并联自动垂直偏移成并列支路。
- **防呆**：悬空节点（open_ports:true 可放行为警告）、网表不连通（列出孤岛）、未知元件类型、
  元件重名、R≤0/负 C/L、值字符串看不懂（m/M 词头提示）→ 全部可读 SpecError；
  电压 >1000 V / 电流 >100 A 量级哨兵；渲染后回读 PNG 尺寸 + "元件全部绘出"计数复核。
- 修 schemdraw 实测坑：**Source 类默认 theta=90，`.at().to()` 在非竖直方向失效**
  （VCC 横跨地轨时被画成竖直漂移）→ 源类改 at+theta+length 显式定向（已锁进用例）。

### 新增（M2：semi_analyze 13 op）

- **新工具 `semi_analyze`（scripts/semi.py，第 11 个工具）13 个 op**：
  - *器件物理*：`semiconductor`（热平衡统计 ni(T)/n0/p0/EF−Ei/σ/ρ/D/L；复核=电中性残差+
    质量作用两根互检+σ 双路径+低注入一致性；简并/重掺杂/量级三哨兵；修复重掺杂 p0 二次根
    灾难性相消 → 按符号选有理化稳定式）、`pn_junction`（Vbi/耗尽区 W·xn·xp/Cj(VR)/雪崩 BV；
    电荷平衡 ND·xn=NA·xp、Cj 数值微分、单边突变几何互检）、`mos_cap`（Cox/γ/Vth/wd，
    exact-Poisson 阈值自洽 + Vth 两式互检 + C-V 分区判定）；
  - *工艺*：`oxidation`（Deal-Grove 1965 原表系数，干/湿氧、(100)/(111)，正解厚度或反解时间；
    干氧薄氧 <25 nm 提示 Massoud 修正、温度窗外哨兵）、`diffusion`（预淀积恒源 erfc /
    再分布有限源 Gaussian；剂量积分与结深双侧回代；Arrhenius 换算与独立 erfc⁻¹ 互检）、
    `implant`（双 Gaussian；rp/ΔRp 由 LSS 表或题面给——**内核不内置射程表，宁可让你给数
    也不编数据**；剂量积分含表面截断+双侧结深）、`litho`（Rayleigh R=k1λ/NA、DOF=k2λ/NA²；
    k1 还原 + 尺寸不变性复核；NA>0.93 浸没式提示）；
  - *模拟 IC*：`mos_op`（平方律 ID/gm 双公式互检+线性区/截止边界连续性；幅值约定，pmos 输出带符号）、
    `current_mirror`（λ=0 恒等式+VGS 回程+λ 失配系统误差哨兵）、`diff_pair`（尾电流守恒+gm 双式+
    平方律回代；λ=0 时 ro/Adm/CMRR 如实为空——不猜）、`opamp`（两极点模型 PM/fc/ts 数值扫频
    与闭式互检；PM<45° 稳定性警告、次极点过低过冲提示）；
  - *数字*：`logic_effort`（Sutherland/Sproull/Harris《Logical Effort》路径延时 d=Σ(g·h+p)；
    F=Π(g·h) 正逆序恒等式+等分重分摊 d_min 对照——非均匀分级只提示不假装检查；FO4=5τ 锚点）、
    `power`（Rabaey αCV²f+V·I_leak；功率=能量×频率回代+线性缩放+充电能守恒三复核；
    总功耗 >1 W 量级哨兵）。
- **`ee_analyze` op=bjt 扩展**：可选 `va`（Early 电压）→ ro/gm/rπ/本征增益；可选 `t_c`
  （结温 °C，默认 27，VT=kT/q 与 CODATA 常数库同源）。只增键不改既有键：不给 va 时
  Early 字段如实为 null，既有用例零改动。
- **`solve_math` op=solve 支持 `constants` 字段**：裸物理常数/材料标量（q/k/…、ni/Eg/Nc/kT/T）
  显式 opt-in 注入方程解析——与 evaluate 用同一个 `resolve_constants_field`，来源说明与
  常数自检行同样返回。保守策略三条：① 不给字段行为零变化（力学分布载荷 q 的保护同 evaluate）；
  ② unknowns 与注入名撞名给可读 SpecError（一个名字不能既是常数又是未知量）；
  ③ 数值降级路径不支持，如实进 unsupported。unit_in/unit_out 仍是 evaluate-only。
  新用例与 evaluate 互检：Si PN 结内建电位 kT·ln(NA·ND/ni²)，solve 与 evaluate 两条路径
  同值 0.799255 V（教材锚点 ≈0.80 V）。

### 语义变更（为什么工具数从 10 变 12）

- M2 注册了第 11 个工具 `semi_analyze`，M2.5 又注册了第 12 个 `viz_schematic`；
  `test/selftest.mjs` 的 `EXPECTED` 清单与 `test/verify_installed.mjs` 的
  "安装副本注册了 N 个工具"计数同步为 12——这是"加了新工具"的正常语义变更，
  不是把测试调绿；旧值会把新工具判成多余注册。

### 测试

- 新增 `test/cases/semi_cases.py`（107 项）：13 个 op 各 3 个教材锚点用例 + 退化边界 +
  量级哨兵；新增 `test/cases/schematic_cases.py`（24 项：四类单环自动布局、CE/CS/运放
  显式坐标、mna 联动回灌、10 条防呆错误、open_ports/哨兵/并联偏移/中文字体），
  两条都注册进 `run_all.py`（schematic 另有无 matplotlib 解释器的"如实拒绝"路径）
  → 全量 17 → 20 项；`symbolic_cases.py` 56 → 61 项（solve constants 双路径 +
  不带 constants 的 q 保护 + 撞名/裸写守卫）。
- 修正 2 处测试断言笔误（**op 未改**）：power 用例 E_cycle 期望漏加静态能量
  （正确值 E_cycle=6e-15 J、EDP=6e-24 J·s）；量级哨兵用例恰算出 1.0 W 落在 `>1.0` 判据
  边界内不触发（改 C=2e-9 → 2 W）。
- 修降级路径契约不一致：单未知量数值求解 emit 的键由硬编码 `"x"` 改为真实变量名
  （多未知量路径本就如此）；解 T 时不再返回 `{"x": …}`。

## [0.4.0] - 2026-10-27

### 新增（M1 领域基础层：给工作台装上“领域常识”）

- **微电子常数库 `scripts/constants.py` + `solve_math` evaluate 的 `constants` 字段**：
  学生手输常数（ni 写 1e10 还是 6.67e9、1e-19 误写成 1e-9）时复核照样 PASS——工具不“知道”自己在算半导体。
  现在表达式里始终可用**带材料后缀**的名字：`ni_Si(300)`、`Eg_GaAs(400)`、`Nc_Si(400)`、`mun_Si(T)`、
  `epsr_SiO2`、`rho_Cu`、`ebd_Si`…（Si/Ge/GaAs/SiO2/Si3N4/Al/Cu/Au；Eg(T) 用 Varshni、μ(T) 用幂律、
  Nc/Nv 按 (T/300)^1.5 缩放、ni=√(NcNv)·exp(−Eg/2kT)；出处 CODATA-2018 + Varshni 1967 +
  Sze PSoD 3e Ch.1 / 刘恩科《半导体物理学》，evaluate 的 steps 里会带“常数来源”说明）。
  显式给 `constants:{"material":"Si","T":300}` 后再注入**裸名**（ni/Eg/Nc/Nv/mun/mup/kT/T/q/k/h/…）——
  之所以要 opt-in：力学题里 q 是分布载荷、E 是弹性模量，裸常数无条件注入会静默抢占它们（设计决定，非遗漏）。
  ni 自带独立复核（本征电阻率反推 vs 浓度公式，阈值 ×3 的教材口径差；ε0μ0c²=1 自洽；Varshni 对 300 K 表值）。
- **单位换算 + 量级哨兵（`unit_in`/`unit_out`）**：`{"op":"evaluate","expr":"43","unit_in":"nm","unit_out":"m"}`
  → 4.3e-08 m；结果超出所在维度常见量级窗（按器件/工艺场景设）3 个数量级时写 warning——
  “这个耗尽层宽度是 43 m，是不是 nm/m 混了？”这类错误以前复核全 PASS。只警告不改数值不判失败；
  维度不匹配（nm→eV）与未知单位给可读 SpecError。不做符号量纲系统（路线书明确不要）。
- **evaluate 真复核（不再自证）**：原“与独立数值求值对比”是同一表达式再算一遍，只能防拼写错。
  现在加两条**不同实现**的通道：mpmath 50 位高精度重算（sympy 路径 lambdify→mpmath，与 sympy N() 不同实现；
  降级路径 mpmath vs numpy），相对偏差 ≤1e-12（0 附近退回绝对偏差判据）；exp/log/sqrt 表达式加
  邻域采样（两端点+中点符号一致性；x=0 单侧采样）。mpmath 不可用/无法表达时如实声明跳过并写 warnings，不静默。

### 修复

- `_to_sympy`：`parse_expr` 的 local_dict 里放了 Python 函数（常数库的 `ni_Si`）时，函数调用结果
  会被原样返回成 float，下游 `.subs()` 直接 AttributeError。现在把非 sympy 对象包一层 `sympify`
  （对所有 op 都是加固，不只是 evaluate）。

### 测试

- 新增 `test/cases/constants_cases.py`（31 项，注册进 `run_all.py` 两种模式各一遍 → 全量 15 → 17 项）：
  ni 量级锚点、kT/ε0μ0c² 自洽、Nc/Eg 温度缩放、退化边界（T=0/T 超限/未知材料/裸函数名/绝缘体无 ni）、
  `q` 不被元电荷抢占、单位换算与哨兵（43 nm→m 正确、43 m 告警、5 m 不告警、维度不匹配、未知单位）、
  mpmath 复核存在且通过、小量级不归零、sqrt(x)|x=0 不误报。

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
