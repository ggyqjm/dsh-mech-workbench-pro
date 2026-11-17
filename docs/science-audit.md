# 科学正确性审计（v1.8.0 A 任务）—— 24 条三路对账

> 方法与判定规则见 `test/cases/science_oracle_cases.py` 文件头（R1 内核 / R2 独立 / R3 约束）。
> 红证据：`_verify/v180/oracle_RED_on_v179.log`（v1.7.9 = ef8382e 内核上跑，行 12 红）。
> 绿证据：修复后同文件全量跑（本文下方"修复记录"）；每行偏差均可在日志按 `== ROW n` 定位。
> 表里标"如有"的 op 先 grep 确认；不存在写 N/A（无此 op），不为凑表新写 op。

## 24 行总表

| # | op | R2 独立路子（教材公式） | 实测偏差 | 判定 | 若 FAIL 建议修法 |
|---|---|---|---|---|---|
| 1 | comm:cascade_nf | Friis：F=F1+(F2−1)/G1+… | — | **N/A（无此 op）** | 全库 grep 无多级级联噪声 op；最近的是 rf:lna_nfmatch（单级）。补做 1b 行 |
| 1b | rf:lna_nfmatch（补充） | Gonzalez：F=Fmin+(4Rn/Z0)\|Γs−Γopt\|²/((1−\|Γs\|²)\|1+Γopt\|²) | 0%（门 2%） | PASS | — |
| 2 | comm:shannon | C=B·log2(1+S/N)，S/N 线性比 | 0%（门 0.1%） | PASS | — |
| 3 | comm:ber_bpsk（digital_mod） | ½erfc(√(Eb/N0))=Q(√(2Eb/N0)) | 0%（门 2%） | PASS | — |
| 4 | rf:vswr/return_loss（transmission_line） | Γ=(ZL−Z0)/(ZL+Z0)、VSWR=(1+\|Γ\|)/(1−\|Γ\|)、RL=−20log\|Γ\| | 1.5e-14%（门 0.1%） | PASS | — |
| 5 | rf:smith_*（viz 预设） | Γ=(z−1)/(z+1)，scatter 坐标逐点 | 0（门 1e-9） | PASS | — |
| 6 | signal:dft | 纯复数循环 Σx·e^(−j2πkn/N)（无 numpy） | 2e-16（门 1e-9） | PASS | — |
| 7 | signal:window_*（window_analysis/hann） | w[n]=0.5−0.5cos(2πn/(N−1))；Σw=(N−1)/2 解析 | CG 5.6e-5%、ENBW 1.8e-5%（门 0.1%） | PASS | — |
| 8 | signal:sampling | 折叠 min\|f−k·fs\|；f=fs/2 边界不混叠、501→499 必混叠 | 0 Hz（门 1e-9） | PASS | — |
| 9 | ee:ac_power（ac_power_complex） | S=V·I*；感性 Q>0、容性 Q<0；P≤\|S\| | P/Q 0%（门 0.5%） | PASS | — |
| 10 | ee:thevenin | 分压+并联手算；接 RL 端口电压=等效模型预测（V-I 重合） | Vth/Rth/Isc 0%（门 0.5%） | PASS | — |
| 11 | ee:three_phase | P=√3·U_L·I_L·cosφ；同负载同线电压 P_Δ=3P_Y | 0%（门 0.5%） | PASS | — |
| 12 | semi:mos_op | gm=∂Id/∂Vgs=knWL·Vov(1+λVds)=2Id/Vov（Razavi Ch.2） | **红 5.66%（门 1%）→ 修后 0%** | 修复后 PASS | **已修（F1，见下）** |
| 13 | semi:bjt_bias（ee:bjt divider） | 节点法解 VB（独立于内核戴维南路径）；精确≤近似、差随 β↓ 增大 | β=100 1.5e-14%、β=50 0%（门 1%） | PASS | — |
| 14 | semi:early（early_voltage） | VA=(I1V2−I2V1)/(I2−I1)；Av=VA/VT 恒等；25℃ VT=25.693mV | 0%（门 1%） | PASS | — |
| 15 | semi:temperature（tempco） | VT=kT/q（CODATA 精确常数）；理论 tc=−VT·ln2/10≈−1.79；Is 每 10℃ 翻倍 | 0%（门 1%） | PASS | — |
| 16 | analog:feedback（feedback_type） | Af=A/(1+βA)、Rif、Rof；GBW 恒等（单极点代数） | Af/Rif/Rof 0%（门 0.5%） | PASS | — |
| 17 | ic:slew_rate | SR=I_tail/Cc；Vlin=SR/(2π·GBW·β) → fp(Vlin)=GBW·β 两条路同数 | 0%（门 1%） | PASS | — |
| 18 | digital:kmap（solve_math op=logic + viz 预设） | 穷举 2⁴ 真值表逐行对拍内核 SOP；手算最简式 ~B；预设分组非法必判非法 | 不一致行 0（门 0） | PASS | — |
| 19 | digital:twos_complement | 补码位运算定式 | — | **N/A（无此 op）** | digital.py 仅 adc_dac/memory_size/level_interface/encoder_decoder |
| 20 | mat:beam | EIv''=M 两次积分：v(L/2)=−5qL⁴/384EI、θA=−qL³/24EI、M=qL²/8；M(0)=M(L)=0、V(0)=qL/2 | v 0%、θ 2.2e-14%、M 8.9e-14%（门 0.5%） | PASS | — |
| 21 | mat:stiffness（plane_truss） | 直接刚度法 3×3 高斯手解（梯度向量组装）+ Maxwell 互易 | uy 2.2e-14%、N 0%（门 0.5%） | PASS | — |
| 22 | mat:combined（拉弯） | σ=\|N\|/A+\|M\|/W（轴向力加在 x=2，跨中危险点） | 0.231%（门 0.5%） | PASS | 主应力子项（σ1,2=σ/2±√((σ/2)²+τ²)）全库无同点输出 σ 与 τ 的 op → 该子项 N/A（无此 op 输出） |
| 23 | em:dipole（dipole_radiation） | Rr=80π²(l/λ)²（精确 c0）；Eθ=60π·I·(l/λ)/r·sinθ；l 翻倍 Rr×4 | Rr/Eθ 0.069%（门 1%） | PASS | 效率单调性按 Rr∝(l/λ)² 成立（内核无损耗模型，已如实声明） |
| 24 | mcu:ubrr（uart_baud） | UBRR=round(fosc/(16·baud))−1；误差>2% 必须告警（1MHz@9600 → −7%） | UBRR 相等、误差 0%（门 0.1%） | PASS | — |

> 汇总：24+1 行 = **PASS 22 / N/A 2 / 修复后 PASS 1**（行 12 先红后绿）；不存在为凑表新增的 op。

## 修复记录（发现→修复，三件套）

### F1 semi:mos_op —— gm 漏乘 (1+λVds)

- **红用例**：`test/cases/science_oracle_cases.py` 行 12（`--rows 12`）。
  v1.7.9 内核：Id=5.3e-4 A（含 λ）但 gm=knWL·Vov=1.0e-3（λ=0 闭式）；
  R2=knWL·Vov(1+λVds)=1.06e-3 → 偏差 5.66% > 门 1% → FAIL。
  本征增益 gm·ro=94.34，偏离教材恒等式 2/(λVov)=100 达 5.66%。
- **判定依据（谁错了）**：内核自己的 Id=½knWL·Vov²(1+λVds) 已含沟长调制，
  按 gm≡∂Id/∂Vgs 的链式法则必须乘同一因子 (1+λVds)；Razavi《模拟 CMOS 集成电路设计》
  Ch.2 同式。修后 gm·ro=2/(λVov) 精确回到教材本征增益（实测 100.0000）。
  λ=0 时新旧式相等（基线不受影响）。
- **能红它的变异**：把修复后的 gm 改回 `kn*wl*vov`（= MUT-S12，见变异运行器
  `_verify/v180/mut_sci_oracle.py` —— 证据侧工具；因安全扫描器禁止测试代码写源文件，
  变异通过 `git apply` stdin 内存补丁实现，全程零文件写入、不用 checkout/reset）。
- **先红后绿日志**：`_verify/v180/oracle_RED_on_v179.log`（红，HEAD=ef8382e 内核）
  → 修复 commit → `_verify/v180/oracle_GREEN.log`（行 12 PASS）。
- **波及面（同一科学错误的两处同源）**：
  - `ic:single_stage` 与 mos_op 做"同工作点 gm/ro 交叉（≤1e-9）"，同样用 λ=0 闭式
    → 一并改为 gm=knWL·Vov(1+λVDS)，其 CS 增益闭式自检同步改为 2/(λ·Vov)
    （旧闭式 2/(λVov(1+λVDS)) 是 λ=0 gm 与 λ=0 ro 混搭的产物）。
  - `analog:diff_amp_cmrr`（半电路）与 `semi:diff_pair` 的 gm=knWL·Vov 是各自
    "尾电流反演 Vov"的自洽模型（Id 不含 λVds 项、不与 mos_op 交叉），**不属于本
    发现范围，未改动**。
- **golden 重生成**：`golden_check` 先 19 条差异（逐条见 `_verify/v180/golden_diff_f1.log`），
  均为 F1 预期传播：`semi:mos_op`（gm_s、检查名改名）、`ic:single_stage`（gm_s/av_vv/
  rout_ohm、交叉核对名、CS 闭式检查名）。`golden_gen` 重生成后 **0 diff**（545 条）。
  逐键旧值/新值/为什么 = golden_diff_f1.log 的"旧 / 新"两列 + 本节说明。

### F2 run_all.py —— verify_cases 车道依赖永不生效

- **红现象**：干净 worktree（test/out/reading 无历史产物）跑 run_all →
  verify_cases **零覆盖 SKIP**（exit=2，"亮度检查未运行：找不到 autocontrast 产物"）。
  基线日志：`_verify/v180/baseline_run_all.log`（50 项：49 通过 / 1 跳过）。
- **判定依据（谁错了）**：`test/run_all.py` 车道分配 `"reading_cases" in _lane_of`
  把**标题前缀**当**完整键**查（键实为 "reading_cases.py（读图预处理全算子）"），
  条件恒 False → verify_cases 从不与 reading_cases 同车道；历史上靠脏工作树里的
  陈旧产物"碰巧"有覆盖。run_all.py 自带注释（0.3.1 白绿教训）恰说明该门的设计意图。
- **修复**：车道查找改为按标题前缀扫描（`title.startswith("reading_cases")`）。
- **能红它的变异**：MUT-SF2（文本级回退，运行器同上），行为级红=基线日志、
  行为级绿=修复后全量 run_all。
- **先红后绿**：修复后重跑 run_all，verify_cases 与 reading_cases 同车道、
  有覆盖 → PASS（`_verify/v180/verify_f2_green.log`）。

## N/A 两行的存量证据

- 行 1（comm:cascade_nf）：`grep -n '级联|cascade|噪声系数' scripts/*.py` →
  comm.py:713 nf_db 标量（link_budget）、rf.py:1386 lna_nfmatch（单级噪声参数法）；
  无 F1+(F2−1)/G1 多级级联式。补充审计了 rf:lna_nfmatch（1b 行 PASS）。
- 行 19（digital:twos_complement）：digital.py 注册 op 仅 adc_dac / memory_size /
  level_interface / encoder_decoder；全库 grep '补码|twos_complement' 无 op。
