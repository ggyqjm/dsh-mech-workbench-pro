# 做题链路审计（v1.8.0 B 任务）—— 十真题回归 + 六类缺陷专项

> 十真题：`test/w1_manifest.json`（v2，real-01..10 逐字抄自协调员《W1-十道真题与独立手算基准.md》）
> 运行：`node test/w1_smoke.mjs` → 报告 `test/out/w1b/report.md`；日志 `_verify/v180/w1_ten_problems.log`。
> 六类专项：`python test/cases/problem_six_categories.py`（14 例，全部带独立手算锚点）；
> 日志 `_verify/v180/six_categories.log`。

## 1. 十道真题回归（40/40 通过，25 跳过）

| 题 | 学科 | 工具 | 求解 | 出图 | 题解卡 | 备注 |
|---|---|---|---|---|---|---|
| real-01 简支梁跨中集中 | 材力 | mech_analyze | ✓ 全项=手算 | ✓ 图=解 | ✓ | σmax=15 MPa |
| real-02 悬臂端部集中 | 材力 | mech_analyze | ✓ | ✓ | ✓ | M_固端=40、σ=60 |
| real-03 阶梯轴扭转 | 材力 | mech_analyze | ✓ | ✓ | ✓ | τ=15.915494 MPa（变截面 ✓） |
| real-04 悬臂均布 | 材力 | mech_analyze | ✓ | ✓ | ✓ | σ=120 MPa |
| real-05 两端固定杆（静不定） | 材力 | mech_analyze | **能力缺口** | ✓(viz) | ✓(手算数字) | 见 §2 GAP 登记 |
| real-06 BJT 分压偏置 | 电路 | ee_analyze | ✓（模型差异已声明） | ✓ | ✓ | I_C 差 7.5% = 内核精确解 vs 手算近似解（精确≤近似，方向正确；见 science-audit 行 13） |
| real-07 反相运放 | 电路 | ee_analyze | ✓ | ✓ | ✓ | Av=−10 |
| real-08 RLC 谐振 | 电路/射频 | rf_analyze | ✓ | ✓ | ✓ | f₀=15915.494 Hz |
| real-09 四点 DFT | 信号 | signal_analyze | ✓ | ✓ | ✓ | X[1]=−2+2j |
| real-10 NMOS 饱和 | 半导体 | semi_analyze | ✓ | ✓ | ✓ | Id=250µA、gm=1mA/V（F1 修复后仍对：该用例 λ 无关项不涉 gm 或 λ=0 口径） |

读题/核对两环节 21 项 SKIP 属既定离线边界（无题图 / 离线不调视觉模型，manifest 已声明），
不计入通过率分母。

## 2. 8-GAP 消长登记（任务书 §3.1 要求如实登记）

v1.7.9 补刚度层后，B1 归并的 8 个 GAP 里点名三类：

| GAP | 状态 | 证据 |
|---|---|---|
| 不算挠度/转角 | **已消**（梁类） | `stiffness_cases` 13/13：v=−5qL⁴/384EI、θ_A=−qL³/24EI 精确；science_oracle 行 20 双路对账 0% |
| 不收变截面 | **已消** | real-03 阶梯轴 ✓；变形层 EI 分段（`deformation.EI[]` 逐段）+ `stiffness_cases` case7 阶梯轴 τ/φ |
| 拒超静定 | **梁/桁架/刚架已消；bar 类残留** | 超静定梁 case4/5/6 ✓、刚架 case9 ✓；**real-05（两端固定杆，kind:bar）仍 `determinate=false` 拒解** |

**real-05 残留缺口的边界与等价通路（已数值验证）**：同一道题用 `kind:plane_frame`
（共线杆系 + 中间节点）可精确解出 N=+20/−10 kN、反力 20/10 kN —— 与手算逐项相等
（命令与输出见 `_verify/v180/real05_frame_workaround.log`）。缺的不是求解能力，
是 `kind:bar` 静不定入口未接刚度层。v1.8.0 不改 bar 语义（产品口径问题，涉金标
与既有用例），**登记为已知边界**，建议 v1.9 立项把 bar 静不定路由到刚度层。

## 3. 六类做题缺陷专项（14/14 通过，含 1 个修复）

| 类 | 用例 | 结果 |
|---|---|---|
| 单位混乱 | 1a 正确单位链 σ=15 MPa；1b mm 当 m（b=100）识别；1c m 当 mm（b=0.0001）识别 | **1b/1c 原为红（静默出荒谬数）→ F3 修复后绿** |
| 多问一层 | 2a n=[σ]/σmax=11.3333；2b t=100MB/C=80.26s | 第二问均可从第一问输出精确推出 |
| 图表读题 | 3a crop_box 数字区尺寸精确裁出；3b upscale ×2 精确翻倍 | 离线代理=预处理无损；在线查数需视觉模型（边界如实声明） |
| 符号约定 | 4a 悬臂 M_min=−40/Q≡+10/约定=M下侧受拉为正；4b 滞后 Q>0 φ>0、超前 Q<0 φ<0 | 与教材约定一致 |
| 缺条件 | 5a 缺 section 拒答；5b 缺 vth 拒答；5c 缺 baud 拒答 | 全部可读中文报错并点名缺什么，零默认值编造 |
| 题解卡一致性 | 6a 图↔解（diagrams 采样极值=extrema）；6b 卡↔解（w1_smoke 13 题卡片覆盖 10/10、对账 0 ✗） | 三处相等（annotate 渲染源=diagrams=extrema 同源 + w1_smoke PNG 级 ④ 已验） |

## 4. F3：截面单位量级哨兵（发现→修复三件套）

- **红用例**：`problem_six_categories.py` 1b/1c。v1.7.9 行为：mm 当 m 给截面
  （b=100,h=200）静默输出 σmax=1.5e-8 MPa，无任何告警 → 违反"写错单位要能识别
  或明确报错"。
- **修法**：`analyze.build_section` 加量级哨兵（线尺寸 >5 m 疑似 mm/cm 当 m；
  <1 mm 疑似 m 当 mm），以可读中文 warning 输出（不拦题——正确性由用户确认单位后重算）。
- **变异**：MUT-SF3（阈值改 5e9/1e-12 永不触发）→ 1b/1c 复红；还原 → 14/14 绿。
- **先红后绿日志**：`_verify/v180/six_categories.log`（绿 14/14）；红态由 MUT-SF3
  变异复现（`_verify/v180/mutations.log`），另见修复前探针记录（本节红态描述）。
- **波及面**：golden 0 diff（哨兵只加 warning，金标语料无荒谬尺寸）；run_all 全绿。
