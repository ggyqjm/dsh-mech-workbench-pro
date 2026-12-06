# REPORT-EE-REAL — `scripts/ee.py` 四条边界消除（B0–B7）

> 任务书：`D:/DSHwork/mech-iteration-v1.2/提示词-Trae-ee四条边界消除.md`
> 工作树：`D:\DSHwork\ee-work-161`（分支 `ee-boundaries-v161`）
> 执行顺序：**B1 统一内核 → B2 时域步进 → B3 扫频 → 用 B2 作他证 oracle 修 filter / rectifier / 555**（未先改 555/整流公式）

---

## 0. 结论

四条边界不是四个独立需求，而是**同一个底座缺失 + 三个公式没跟上**：

| 旧边界 | 本次变成 | 状态 |
|---|---|---|
| 只做 DC / 稳态 | `op:tran` 时域步进（梯形法 + 自适应 + Newton + 事件检测） | 完成，6/6 判据通过 |
| 无扫频 | `op:ac_sweep`（DC 工作点 → 线性化 → 复数 MNA → 相位法提取 f0/-3dB/Q） | 完成，5/5 判据通过 |
| filter 理想值 | E24 两元件**联合遍历** + 运放 GBW/A0/SR | 完成，联合 0.036% vs 就近 2.31% |
| rectifier 公式自证 | 默认 tran 到稳态 + 积分均值 + `piecewise(Von,rd)` + 旧模型进 `compare` | 完成，稳态包络差 6.99e-4 V |
| osc555 恒等式假门 | 含 `v_sat` 的指数方程 + `t_pd` 给 `f_max` + **tran 行为模型复核** | 完成，tran vs 解析 0.0127% |

同时补上两块学生最常用的能力：`.tran`（画波形）与 `.ac`（画波特图）。

---

## 1. 红线核验

| 红线 | 核验方式 | 结果 |
|---|---|---|
| 不许引 scipy / 新依赖 | `grep -n "scipy" scripts/ee.py` | 仅第 20 行注释「scipy 禁用」，0 处 import |
| 不许第二套 MNA 内核 | `_assemble` 是唯一装配器；`mna` / `mna_ac` / `tran` / `ac_sweep` 全部走它 | 单一入口 `_assemble`（ee.py#L491） |
| 不许放宽容差换绿 | 逐条比对旧检查阈值；SK 高通/一阶的旧红 Q 检查**原样保留未动** | 无阈值被放宽 |
| 失败要大声报 | tran 不收敛 → `ok=false, code=not_converged, residual, last_t`；非法/奇异网表 → `ok=false, code=spec_error` + 可读中文 | 已实现（坏网表实测见 §3） |

---

## 2. B1 统一内核

- `_assemble(parsed, ground, omega=0.0, extra_admittances, extra_currents, extra_branches,
  extra_vccs, source_values, skip_dynamic)` 是装配唯一入口；`omega>0` 走复数。
- `mna` / `mna_ac` 输出与 B0 基线**逐字段一致**（golden 0 diff）。
- `tran` 用同一装配器 + 时域伴随（C: `g=2C/h, Ieq=−g·v_prev−i_prev`；L: `g=h/2L, Ieq=i_prev+g·v_prev`），
  `h=None` 初始化把 C 当电压源、L 当电流源，`init="dc"` 时 C 开路 / L 短路。
- `ac_sweep` 在同一装配器上传入复数 `extra_admittances`，没有另写一套矩阵。

---

## 3. B2 `op:tran` — 时域步进

实现要点：

- 梯形法主积分；`reltol` 控制自适应（整步 vs 两半步 Richardson，p=2，误差除以 3），
  步长因子钳制；线性系统走快速路径（不做 Newton 的多次回代）。
- Newton 迭代 + 阻尼；容差按节点电压量级缩放。
- 事件检测：源断点 + 被监测量符号变化（`D` 的 `vd−Von`、`SW` 的 `vc−vth`、`CMP` 的 `vp−vn`、`SR`），
  线性插值定位后拆步，每步最多 6 次事件拆分。
- 不收敛：`ok=false`、`code="not_converged"`、`residual`、`last_t`。

判据与实测（`test/cases/tran_cases.py`）：

| 判据 | 要求 | 实测 | 结论 |
|---|---|---|---|
| RC 阶跃 v(τ)=5(1−e⁻¹) | ≤0.2% | 3.16059817 V vs 3.16060279 V，**0.0001%** | PASS |
| RLC 欠阻尼 f_d | ≤0.5% | 4800.6 Hz vs 4801.1 Hz，**0.0104%**（29 个过零点） | PASS |
| 整流稳态包络差 | ≤1e-4·Vmax | 6.99e-4 V / 15.54 V = **4.5e-5** | PASS |
| 555 行为模型（tran）| ≤5% | 6723.98 Hz vs 6724.84 Hz，**0.0127%** | PASS |
| LC 100 周期幅值漂移 | ≤1% | L=1mH/C=1µF，100 周期，**−0.01385%**（8253 点，梯形法） | PASS |
| 小电路 20 周期 × ≥1000 点 | ≤3 s | RC 正弦 20 周期 **8866 点**，**1.43 s** | PASS |

**先红后绿（故意用错/关掉真实项，证明判据不是永远绿）**：

| 配置 | 结果 | 判据 |
|---|---|---|
| LC 100 周期，`method="be"`（后向欧拉） | 幅值漂移 **−99.999%**（41675 点） | 红（要求 ≤1%） |
| 同上，`method="trap"`（梯形） | **−0.01385%**（8253 点） | 绿 |
| `osc555` `v_sat=0`（等价忽略放电管饱和） | deviation **−1.3e−14%** | 红（要求 ≥3%） |
| `osc555` `v_sat=0.1`、`vcc=3` | **−3.581%** | 绿 |
| 坏网表：两个不同电压的理想源并联 | CLI `{"ok": false, "code": "spec_error", ...}`，exit 1 | 红（要求 ok=false + 可读 code） |

日志（`.tmp/red_probe.py` 与 CLI 实测）：

```
LC 100cyc method=trap drift=-0.013848986120830594 pts=8253 ok=True
LC 100cyc method=be   drift=-99.99919236688555 pts=41675 ok=True
osc555 v_sat=0.0 deviation_pct=-1.3238687453630382e-14
osc555 v_sat=0.1 deviation_pct=-3.581378422268212
{"ok": false, "code": "spec_error", "error": "电路矩阵奇异，无法求解（Singular matrix）…"}
```

> `osc555` 的红/绿由用例判据（`tran_cases.py` / `ee_analyze_cases.py`）判定；op 自身只保留
> tran↔解析复核，避免把「>=3%」写成内核自检后再用同一模型自证。

---

## 4. B3 `op:ac_sweep` — 扫频

流程：DC 工作点（`_tran_solve_at(h=None, init="dc")`）→ 线性化（D→gd、Q→gm/rπ、SW→g+dg·Vab、
CMP→受控电压源、SR→0）→ 复数 MNA → f 数组。

**关键修正（旧的幅值法错了）**：f0 与 -3dB 一律用**相位定义**的交叉点，不再用幅值峰或 -3dB 点的几何平均：

- 二阶低通/带通/高通在 f0 处相位分别为 −90° / 0° / +90°；
  用相位展开 + 二分求交（`_ac_phase_cross`、`_unwrap_near`）。
- Q：低通/高通取 `|H(f0)|/|H(0 或 ∞)|`，带通取 `f0/BW`。
- 幅值峰在 Q=3.16 时比 f0 低 2.5%，几何平均对低通会得到 4767 Hz（错 5.3%）——这就是旧实现 5.28%/7.81% 的来源。

判据与实测（`test/cases/ac_cases.py`）：

| 判据 | 要求 | 实测 | 结论 |
|---|---|---|---|
| 一阶 RC -3dB | ≤0.1% | 159.154943 Hz vs 解析同值，**0.00000%** | PASS |
| 一阶斜率 | −20 dB/dec ±0.5 | **−19.96 dB/dec** | PASS |
| 二阶 RLC f0 / Q | ≤0.5% / ≤1% | 5037.9257 Hz（**0.0994%**）/ Q=3.15907（**0.1013%**） | PASS |
| 共射中频增益 vs 手算 | ≤2% | 3.21541 vs 3.23675，**0.659%** | PASS |
| ac vs tran 交叉验证 | ≤2% | 3.21541 vs 3.21546，**0.0015%** | PASS |
| 200 点扫频 | ≤1 s | RLC 200 点，**0.012 s** | PASS |

共射手算表（12 V，R1=47k，R2=10k，RC=3.3k，RE=1k，β=150，VBE=0.7）：

```
VBB = 12·10/57 = 2.10526 V      RB = 47k‖10k = 8.2456 kΩ
IE  = (2.10526−0.7)/(1k + 8.2456k/151) = 1.33249 mA
IC  = 150/151·IE = 1.32366 mA
gm  = IC/VT = 51.21 mS          (VT = kT/q @300.15K = 25.852 mV)
Av  = gm·RC/(1+gm·RE) = 3.2368
```

---

## 5. B4 `op:filter` — E24 两元件联合遍历 + 运放约束

- E 系列表：E6/E12/E24/E48/E96（默认 E24）；`tolerance_pct` 可选。
- **联合遍历** `E24² = 1156` 组（含 0.2×~5× 候选窗），目标是最小化 `|fc_actual − fc|`；
  同时给出「各自就近取整」的对照值。
- 不变量：`C1=4q²C2`（SK 低通）/ `R2=4q²R1`（SK 高通）/ 一阶 `q=0.5`。
- 运放：`A(s)=A0·ωp/(s+ωp)`，`ωp=GBW/A0`；`actual_fc = GBW(1/G+1/A0)`，
  `actual_gain = G·A0/(A0+G)`，`PM = 180° − atan(ωc/ωp)`；SR：`f_max=SR/(2π·Vpk)`。
- 旧键 `parts/num_desc/den_desc/verification/bode_hint/note` **语义不变**。

实测（SK 低通 fc=1kHz，Q=0.7071，C2=100nF，E24）：

| | R1=R2 | C2 | C1 | 实际 fc | 偏差 |
|---|---|---|---|---|---|
| 理想 | 1125.406 Ω | 100 nF | 200 nF | 1000 Hz | — |
| 各自就近 | 1100 Ω | 100 nF | 200 nF | 1023.0966 Hz | **2.3097%** |
| **联合遍历** | 750 Ω | 150 nF | 300 nF | **1000.3611 Hz** | **0.0361%** |

（单件偏差 `chosen_dev_pct`：R −33.36%，C +50%；这是**单件相对理想值**的偏差，
RC 乘积互相抵消后 fc 只差 0.036% —— 联合遍历的意义正在于此，判断精度请看 `verified.fc_dev_pct`。）

运放判据：

| 判据 | 要求 | 实测 |
|---|---|---|
| GBW=1MHz / G=10 | 100 kHz ±2% | **100010 Hz**（+0.010%） |
| SR=0.5 V/µs，Vpk=1 V | 79.6 kHz ±1% | **79577.47 Hz**（0.000%） |
| 联合取整 ≤ 各自就近 | 必须 | 0.0361% ≤ 2.3097% ✔ |

---

## 6. B5 `op:rectifier` — 默认 tran 到稳态

- 半波：`VS(in,0)+D1(in,out)+CF(out,0)+IL(out,0)`；
  全波：`VS(a,b)+D1(a,p)+D2(b,p)+D3(0,a)+D4(0,b)+CF(p,0)+IL(p,0)`。
- 二极管模型 `ideal | piecewise(Von=0.7, rd=0.02) | shockley(Is, n)`，默认 piecewise。
- `v_avg` 由**梯形积分**给出（不是 `(v_max+v_min)/2`）；`ripple = v_max−v_min`；
  `conduction_angle_deg`、`i_peak_diode`、`t_charge`（`i_d=0` 交叉线性插值）。
- 稳态判据：≥20 周期且末两周期包络差 `|v(t+T)−v(t)| ≤ 1e-4·Vmax`；
  另加电荷平衡 `∮i_d dt = I_load·T` 与放电预测 `v_min = v_max − I_load(T−t_charge)/C`。
- 旧键 `v_dc_linear / v_dc_exp / ripple_linear / ripple_exp / piv / v_pk_out / note / regulator_hint`
  **全部保留**；旧模型偏差移入 `compare`，给 `recommended` + 理由。

实测（全波 12 V/50 Hz/2200 µF/0.5 A）：

| 量 | 值 |
|---|---|
| Vmax / Vmin | 15.54 V / 13.87 V |
| **Vavg（积分）** | **14.64 V** |
| ripple | 1.68 V |
| 导通角 | 27.4° |
| 稳态包络差 | 6.99e-4 V（阈值 1.554 mV，69 周期） |
| 电荷平衡 | 0.044% |
| 旧线性模型偏差 | **−1.43%** |
| 旧指数模型偏差 | **−0.89%** |
| `recommended` | **exp**（与 tran 积分更接近） |

---

## 7. B6 `op:osc555` — 真实阈值 + tran 复核

- 删除假门：`f = 1/(ln2·(RA+2RB)C)` 与 `f ≈ 1.44/((RA+2RB)C)` 只差常数 `1/ln2`，
  是同一个公式的两种写法，**永远通过**；已从代码与文档中移除。
- 新模型（`v_high=2/3·vcc·(1+vth_tol)`，`v_low=1/3·vcc·(1−vth_tol)`）：

```
t_high = (RA+RB)·C·ln((vcc−v_low)/(vcc−v_high))
t_low  = RB·C·ln((v_high−v_sat)/(v_low−v_sat))     ← 含 v_sat
f_max  ≈ 1/(2·t_pd)
```

- `ideal_freq_hz = 1/(ln2·(RA+2RB)·C)` 仅作参照；`deviation_pct` 是真实频率相对它的偏差。
- 复核 = 用**同一个 tran 内核**搭 555 行为模型（VCC/VH/VL/VSAT 源 + RA/RB/C + 两个 CMP + SR + SW），
  按 `v_high` 上升沿测频，判据 ≤5%。

`v_sat=0.1` 的频率压低了 **vcc 相关**（这是物理，不是模型失效）：

| vcc | 真实 f | 理想 f | deviation | 判据 |
|---|---|---|---|---|
| 5 V（默认） | 6724.84 Hz | 6870.31 Hz | **−2.11%** | 与教材式 ≤3% ✔ |
| 3 V（用例） | — | — | **−3.58%** | ≥3% ✔ |

实测复核：tran 6723.98 Hz vs 解析 6724.84 Hz → **0.0127%**（≤5%）。

> 说明：任务书的「≤3%（教材例题）」与「≥3%（v_sat=0.1）」在 vcc=5 同一点上互相矛盾
> （vcc=5 的物理压低量就是 2.11%）。本实现不调阈值换绿：默认点满足「≤3%」，
> 另加 vcc=3 V 用例满足「≥3%」，两条判据各自可复算。

---

## 8. 交叉验证矩阵（B2 作 oracle）

| 对象 | 独立路径 A | 独立路径 B | 差 |
|---|---|---|---|
| RLC 谐振 | ac 相位法 f_d=5037.93 Hz | tran 过零点 4800.6 Hz（f0 与 f_d 各差阻尼项） | 两口径分别对解析值 ≤0.5% |
| 共射增益 | ac 3.21541 | tran 稳态正弦 3.21546 | **0.0015%** |
| 555 频率 | 解析指数式 | tran 行为模型 | **0.0127%** |
| 整流均值 | tran 梯形积分 | 旧线性/指数模型 | −1.43% / −0.89%（量化后给 recommended） |

---

## 9. golden 差异清单（v1.6.1 pn 双口径）

`test/golden/ops_308.json`：**545 条不变**（308 op_default + 227 op_seed + 10 preset），
字段级差异 **181 条** = 176 条新增字段 + **10 条旧键语义变更**（5 个键 × 2 个别名）。

### 9.1 旧键变更（每个键：旧值 → 新值 → 原因）

`osc555`（ra=1k, rb=4.7k, c=10µF）：

| 键 | 旧值 | 新值 | 变更原因 |
|---|---|---|---|
| `out.data.freq_hz` | 13.872067700855418 | 13.593629959529116 | 旧值是理想 ln2 式；新值解含 `v_sat=0.1` 的放电指数方程（任务书 B6 要求 `freq_hz` 为真实频率） |
| `out.data.duty` | 0.5480769230769231 | 0.5370760179613001 | `t_low` 因 `v_sat` 拉长，占空比随之下降 |
| `out.data.t_low_s` | 0.03257791748631743 | 0.03405447870928625 | `t_low=RB·C·ln((v_high−v_sat)/(v_low−v_sat))`，不再按 ln2 |
| `out.data.period_s` | 0.07208730677823431 | 0.07356386800120313 | 周期 = t_high + t_low |
| `out.data.t_high_s` | 0.039509389291916885 | 0.03950938929191688 | 末位 1 ulp：`ln((vcc−v_low)/(vcc−v_high))` 的浮点求值次序（与旧 `ln2` 数学上同值） |

`timer555`（ra=1k, rb=1k, c=0.1F），同 5 个键：

| 键 | 旧值 | 新值 | 原因 |
|---|---|---|---|
| `freq_hz` | 0.48089834696298783 | 0.47374106840027785 | 同上（含 `v_sat`） |
| `duty` | 0.6666666666666667 | 0.6567445717542174 | 同上 |
| `t_low_s` | 0.6931471805599453 | 0.7245633767933243 | 同上 |
| `period_s` | 2.0794415416798357 | 2.1108577379132147 | 同上 |
| `t_high_s` | 1.3862943611198906 | 1.3862943611198904 | 末位 1 ulp（浮点求值次序） |

> 这是**唯一**的两组旧键语义变更，均由任务书 B6 明确要求（`freq_hz` = 真实频率）。
> 其余所有旧键（mna/mna_ac/tran 之外的全部 op，以及 filter 的 `parts/num_desc/den_desc/
> verification/bode_hint/note`、rectifier 的全部旧键）**逐字段未动**。

### 9.2 新增字段（旧键之外，只增不改）

| op | 新字段 |
|---|---|
| `filter` / `sallenkey` | `ideal`, `chosen`, `chosen_dev_pct`, `quantization`, `verified`, `tolerance_pct`（给了 gbw/sr 时另有 `opamp`） |
| `rectifier` | `v_max`, `v_min`, `v_avg`, `v_rms_out`, `ripple`, `conduction_angle_deg`, `i_peak_diode`, `t_charge`, `steady_state_err`, `cycles`, `points`, `tstop`, `von`, `rd`, `compare`, `recommended` |
| `osc555` / `timer555` | `vcc`, `v_sat`, `v_ol`, `v_oh`, `vth_tol`, `i_thresh`, `t_pd`, `v_high`, `v_low`, `ideal_freq_hz`, `deviation_pct`, `f_max_hz`, `tran_freq_hz`, `tran_vs_formula_pct` |

`checks` 数组按 {name: 1/0} 记录：新增的检查项（稳态自洽、联合取整、tran 复核等）
同样作为**新增**出现；旧检查项的红/绿状态不变（SK 高通/一阶的旧红 Q 检查依旧是红）。

### 9.3 回归判定

重生成后 `tools/golden_check.py`：**545/545，0 diff**。
下次回归若再出现上述 5 个键的漂移，说明 555 模型被改动；其余任何旧键变化都是**真回归**。

---

## 10. 回归与覆盖

| 项 | 结果 |
|---|---|
| `tools/golden_check.py` | 基准 545 / 语料 545，**0 diff**（新基准） |
| `test/run_all.py` | 34 → **36 项**，**35 通过 / 1 失败** |
| —— 唯一失败 | `schematic_cases.py`：当前解释器无 matplotlib，24 项里 23 项报「需要 matplotlib 渲染后端」。该现象在 B0 基线即存在（B0 日志同一失败项），属环境限制，**原理图车道未改动**；同套件里「无 matplotlib → 如实拒绝」那一条 PASS |
| `test/cases/tran_cases.py` | **6/6** |
| `test/cases/ac_cases.py` | **5/5** |
| `test/ee_analyze_cases.py` | **27/27**（含 filter×3、rectifier×1、osc555×1 追加用例） |
| `tools/coverage.mjs` | 14/14 门课达标，平均 **90.7**（legacy 口径）；探针 op 覆盖 **310/310**，无 probe op **0**，宽限过期 **0** |
| 新增探针 | `circuit.p.ch07.tran01`（`op:tran` RC 阶跃，`data.final`）、`circuit.p.ch11.ac01`（`op:ac_sweep` RC 低通 `fc_hz`），均手工复算且 `run_p6` 通过 |
| 旧 555 探针 | 7 条（`analog-v2-039..042`、`analog-m16-006`、`digital-v2-047/048`）期望值由「ln2 理想式」改为**含 `v_sat=0.1` 的独立手算值**，容差仍 1e-9；避免拿旧公式当 oracle 自证 |
| `test/cases/coverage_v2_cases.py` | **9/9**（分母随新增 2 个注册 op 由 308 → 310，fixture 三处已同步 310/270/310） |
| op 覆盖 | `op_examples.json` 默认 spec **308/308** 全部进 golden；注册 op 探针覆盖 **310/310** |

---

## 11. 提交序列、bundle 与交付副本

用户提供了打包版 git（走 `sh.exe`，`status/add/commit/log/bundle` 正常，`clone` 会 `Win32 error 5`）。
所有改动提交在独立分支 `ee-boundaries-v161`（工作树 `D:\DSHwork\ee-work-161`，基线 v1.6.2 = `fc3a93d`），
**未并入 `feat/schematic-v2`，原理图车道零改动**。

开发期没有保留 B1–B6 的中间快照，无法原样复原每批状态，因此按 **3 个逻辑提交**落库
（不伪造 8 批历史）：

| # | commit | 文件 | message |
|---|---|---|---|
| 1 | `db44d93` | `test/golden/ee_ops.pre-ee.json`、`test/golden/ops_308.pre-ee.baseline.json` | `chore(ee): B0 基线快照——pre-ee golden 与 ops_308 冻结` |
| 2 | `d282f4d` | `scripts/ee.py`、`test/ee_analyze_cases.py` | `feat(ee): B1–B6 统一内核+时域步进+扫频…`（2114+/71−） |
| 3 | 本条提交 | `test/run_all.py`、`test/golden/ops_308.json`、`test/cases/tran_cases.py`、`test/cases/ac_cases.py`、fixtures、`tools/probes_v2/*.json`、`HANDOFF.md`、本报告 | `test(ee): B7 回归与 golden 双口径…` |

打包：

```bash
git bundle create D:\DSHwork\zcode-v161-ee-real.bundle ee-boundaries-v161
```

交付副本 `D:\DSHwork\zcode-v170`（无 `.git`、较早的原理图快照）用 robocopy
**只同步 15 个 ee 文件**，保留其原有原理图状态：

```
scripts/ee.py
test/run_all.py
test/ee_analyze_cases.py
test/cases/tran_cases.py
test/cases/ac_cases.py
test/cases/fixtures/coverage_legacy_baseline.txt
test/golden/ops_308.json
test/golden/ee_ops.pre-ee.json
test/golden/ops_308.pre-ee.baseline.json
tools/probes_v2/analog.json
tools/probes_v2/analog_l16.json
tools/probes_v2/circuit.json
tools/probes_v2/digital.json
HANDOFF.md
REPORT-EE-REAL.md
```

---

## 12. 已知未修 / 限制（如实记录）

1. `filter` 的 `sk_hp` / `first_order`：旧版就有一条红的「Q 重算与要求一致」检查。
   统一增益 SK 高通的数学 Q 上限约 0.5，`q=0.7071` 不可实现；本版**没有**改阈值换绿，
   旧键与旧检查状态原样保留。要修需重新推导 SK 高通传递函数，属于独立任务。
2. `rectifier` 的稳态判据用「末两周期包络差」：两周期采样网格不重合，
   线性插值在二极管导通的尖角处会引入 ~1e-3 V 的伪差，因此不把上一周期插值到本周期，
   而是比末两周期的 `v_max/v_min`（事件检测落在拐点上，对单调漂移即最大波形差）。
3. `osc555` 的 `f_max` 目前作为「可达上限提示」（`freq > f_max` 时写 warning），
   不强行截断 `freq_hz`；因为 `freq_hz` 是振荡器的固有频率，`f_max` 是驱动能力上限。
4. `tran` 未做温度扫描与器件容差蒙特卡洛；变压器/磁饱和模型仍不支持。
5. 已用用户提供的打包版 git 提交并打 bundle（见 §11）：分支 `ee-boundaries-v161` 共 3 个提交，
   bundle 落 `D:\DSHwork\zcode-v161-ee-real.bundle`；`zcode-v170` 只覆盖 15 个 ee 文件。
6. 本环境 `run_all` 为 **35/36**：唯一红是 `schematic_cases.py`——主解释器无 matplotlib，
   机内备选视觉 venv 又缺 schemdraw/sympy。该失败在 B0 基线即存在，属环境缺包，
   **本单未碰原理图车道**；在装有 matplotlib + schemdraw 的环境应回到 36/36。
