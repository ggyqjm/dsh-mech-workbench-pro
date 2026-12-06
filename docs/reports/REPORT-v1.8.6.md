# REPORT-v1.8.6 —— 八类 P1 符号正画（104 键）

- 代码提交：`4783b6887ef5c9b9152294ea8b9697b67960f454`
- 基线：`a88ca59`（v1.8.5）
- 工作树：`D:/DSHwork/v186-work`（分支 `fix/v186`）
- 日期：2026-11-19

## 0. 自检表（任一 FAIL 标题必须写「未完成」）

| 项 | 判据 | 结果 | 证据 |
|---|---|---|---|
| B1 干净舱 | 基线 v1.8.5 上原门禁全绿后再改 | PASS | 基线 `symbol_spec_cases` 108 项 0 失败（日志 `test/out/_base_symbol.log`） |
| B2 先红后绿 | 每条新断言都有能红它的变异，且红在对应断言 | PASS | 23 条变异全 RED（日志 `_s1_final.log`）；见 §3 |
| B3 变异 | 变异走渲染产物（SVG），不只看内存字典 | PASS | 变异改 painter/发射后重渲 → `parse_ink` 断言；见 §3 |
| B4 报告↔提交 | 报告与代码同一提交链 | PASS | 本报告随 `release: 1.8.6` 提交；代码提交 sha 见页首 |
| B5 绝对路径 | 代码与 docs 绝对路径命中 0 | PASS | `tools/check_abs_paths.py`：0 命中（`test/out/_abs.log`） |
| B6 证据带 HEAD sha | 每条门禁证据带 HEAD sha | PASS | 全部门禁在 `4783b68` 上复跑；见 §2 |

**标题：已完成。**

## 1. 做了什么

### 1.1 八类 P1 转正（单符号键，一次画完整图形）

| 键 | 中文 | 依据 | 形状要点 | 引脚（etype） |
|---|---|---|---|---|
| `OPTO` | 光耦合器 | GB/T 4728.5 | 左 LED + 双竖隔离线 + 右光敏三极管 + 2 实心耦合箭头 | A/K/C/E（passive），groups=[[A,K],[C,E]] |
| `OTA` | 跨导运放 | GB/T 4728.13 | 三角 + 输入 ± + 输出电流源箭头 + g_m | inp/inn/iabc=input，out=output |
| `HALL` | 霍尔元件 | GB/T 4728.6 | 1.2×0.7 矩形薄片 + 内部 H；四脚两两分居两侧 | vcc/gnd=power_in，out±=output |
| `RELAY` | 继电器 | GB/T 4728.7 | 竖长线圈矩形 + 机械虚线 + COM/NO/NC 闸刀 | coil±/com/no/nc（passive） |
| `RESONATOR` | 陶瓷谐振器 | GB/T 4728.4 | 两极板 + **横放**中间压电片 | 1/2（passive） |
| `MOTOR` | 直流电动机 | GB/T 4728.6 | 圆 r=0.42 + 圆内 M + 极性短线段 | +/-（power_in） |
| `STEPPER` | 步进电动机 | GB/T 4728.6 | 圆 + M + 三级阶梯 + 四端 | a/a'/b/b'（passive） |
| `THERMISTOR` | 热敏电阻 | GB/T 4728.4 | 电阻框 + 斜穿线 + −t°/+t° | 1/2（passive） |

### 1.2 注册表补足 104 键（按项目主管裁定）

v1.8.5 的 `REGISTRY=96` 里含 8 个不可画的 P1 占位 stub（可绘实为 88，
`docs/symbols-sheet.json` 也只有 88 格）。按「补足到 104 个真符号」的裁定，
除 8 类 P1 外再补 8 类常用符号（均有 GB/T 4728 分部依据与形状断言）：

`BATTERY`（4728.3）、`SPEAKER`/`MIC`/`DELAY_LINE`/`ATTENUATOR`（4728.10）、
`PHOTORESISTOR`（4728.5）、`THERMOCOUPLE`（4728.6）、`SPARK_GAP`（4728.7）。

最终：`REGISTRY = 104`、`P1_SLOTS = {}`、规范表 104 行、校样 104 格（0 格报错）。

## 2. 出口门禁（HEAD=4783b68）

| 门 | 结果 | 日志 |
|---|---|---|
| `symbol_spec_cases.py` | **142 项 0 失败**（S0 8 + S1 104 + S2 7 + S3 23） | `test/out/_s1_final.log` |
| `p1_symbols_cases.py` | **39 项 0 失败**（P1-1..P1-6，9 张图） | `test/out/_p1.log` |
| `tikz_geom_cases.py` | **34/34**（porder=0 ptex=0） | `test/out/_geom.log` |
| `tikz_geom_cases.py --mutations` | **15/15 PASS** | `test/out/_geom_mut.log` |
| `golden_check.py` | **545 条 0 diff** | `test/out/_golden_check.log` |
| `sch_render_golden.py --all --gate` | **渲染 42/42、预言机 42/42** | `test/out/_golden_gate.log` |
| `schematic_cases.py` | **24/24** | `test/out/_sch_cases.log` |
| `check_abs_paths.py` | **0 命中** | `test/out/_abs.log` |
| `tools/make_symbol_sheet.py` | **104 类 104 格，失败 0** | `test/out/_sheet.log` |

## 3. 变异（23 条全 RED，红在对应断言）

P1 十条：MUT-P1 OPTO→LED+三极管并排；P2 MOTOR 去 M；P3 STEPPER 套 MOTOR；
P4 RESONATOR→C；P5 THERMISTOR→R；P6 RELAY 线圈改圆弧；P7 HALL→IC_block；
P8 OPTO 跨隔离线短接；P9 RESONATOR→XTAL；P10 MOTOR→独立电压源圆。

常用符号八条：X1 BATTERY→C；X2 SPEAKER 去声波弧；X3 MIC 去声波弧；
X4 PHOTORESISTOR 去入射箭头；X5 THERMOCOUPLE 去热端结点；X6 SPARK_GAP→开关；
X7 DELAY_LINE 去阶跃；X8 ATTENUATOR 去衰减箭头。

既有五条：MUT-S1..S5 保持真红。日志逐条打印 `RED ... 真红`。

## 4. 集成用例（9 张 PNG）

| 用例 | 电路 | 额外断言 |
|---|---|---|
| P1-1 | Vin—R—OPTO(A,K)；VCC—RL—OPTO(C,E)—GND2 | 两组无同网 + 隔离线无横向跨线 |
| P1-2 | V1—R1—Q1 驱动 RELAY 线圈；触点侧 V2+RL | 线圈/触点两组无同网 |
| P1-3a | MOTOR + 驱动管 | 圆+M、无穿心弦/箭头 |
| P1-3b | STEPPER 四端 | 圆内阶梯 ≥2 |
| P1-4 | HALL 四端 + 运放 | 矩形内 H 文本 |
| P1-5a/b | THERMISTOR NTC/PTC + 分压 + 运放缓冲 | 斜穿线 + 温度文本 |
| P1-6a/b | RESONATOR vs XTAL 对照 | 中间压电片朝向相反 |

PNG：`test/out/p1/P1-1.png` … `P1-6b.png`；校样：`docs/symbols-sheet.png`。

## 5. 与任务书不同之处（如实）

1. **键数口径**：任务书写「96 → 104、校样 104 格（含 8 新格）」，但 v1.8.5
   实测 `REGISTRY=96` 含 8 个 P1 占位 stub、可绘仅 88 格。按项目主管裁定
   「补足到 104 个真符号」执行：8 类 P1 + 8 类常用符号，最终恰为 104 个真键。
2. **通道**：8 类 P1 中的 4/5 脚符号（OPTO/OTA/HALL/RELAY/STEPPER）只有 mpl
   字形；circuitikz 通道发 `UNSUPPORTED` 并由产品路由退 mpl（不画方块冒充）。
3. **oracle 剔除规则**：为使同网两引脚的真实连线不被当符号笔画剔除，细化了
   `schematic_oracle._drop`（同网两引脚保留、跨网贯穿线/字形内部笔画剔除）；
   42 张金标准复跑 42/42 未退。
