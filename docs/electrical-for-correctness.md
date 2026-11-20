# 电学规则为"做对题"服务（v1.10.0 T9 / D15）

> 插件的目的只有一个：**把题做对**。图、标注、ERC、成本、性能都是辅助手段。
> 本文件说明五类**解题层**规则各防哪类"学生常见错误"，以及判定与证据口径。

## 0. 为什么还需要一层规则

| 已有规则 | 它能回答 | 它回答不了 |
|---|---|---|
| 模拟 ERC（R1–R6） | 网表**连得像不像**电路（输出并联/输入悬空/电源冲突/NC 被接） | 这个电路**算得对不对** |
| 数字门级（E1–E7） | 图画的是不是这个门（门型/泡/扇出点/真值/时钟沿） | 表达式化简、组合逻辑解法对不对 |
| **本层（reasoning）** | **这道题的答案算错了没有** | —— |

产物进同一个 `electrical.findings`，用 `scope:"reasoning"` 区分；默认不阻断出图，
`strict_electrical=true` 时 blocker/error 才把 `ok` 置 false。

## 1. 五类规则

### `bias-state`（severity: blocker）
- **防**：BJT/MOS 工作区判错——该放大算成饱和，后面 IC/ID 用错公式。
- **判**：题解声明的 `region` ↔ 内核（`semi:bjit_bias` / `mos_op`）输出的
  `region`。内核只给 VCE/VCE(sat) 或 VDS/Vov 时由规则按判据重算：
  BJT 放大区 `VCE > VCE(sat)`；MOS 饱和区 `VDS ≥ Vov = VGS − Vth`。
- **证据**：`Q1 声明 saturation，内核判 active（VCE=5.957 V vs VCE(sat)=0.300 V）`。

### `answer-consistency`（severity: blocker）
- **防**：图上数字 ≠ 题解卡数字 ≠ 求解数字（符号反、漏乘 β、忽略 λ、
  级数多算/少算、漏耦合电容，最终都表现为某一项数值对不上）。
- **判**：`reasoning.answers` 逐项与 `ee_result` 及 `ee_analyze op=mna`
  的节点电压/支路电流比对（相对 1e-9）；单位先折 SI 再比。
- **证据**：`ICQ：卡片=0.01405 mA，ee_result=0.0014053（相对差 0.9）`，
  并按 `reasoning.formulas` 给出该量的正确算法。

### `unit-magnitude`（severity: error）
- **防**：量纲/量级错（`σ=1.5e-8 MPa`、mm 当 m、mA 当 A）。
- **判**：12 类物理量（长度/力/应力/电压/电流/电阻/电容/电感/频率/时间/
  温度/增益）各有 SI 合理量程；单位表折算后越界即报，回问"单位给错了吧"。
- **证据**：`sigma = 1.5e-08 MPa（折合 0.015 Pa）超出应力合理量程 [1, 1e+13]`。

### `undetermined`（severity: blocker，**不许降级**）
- **防**：条件不足却给了"看起来对"的数（静不定、未知数>方程数、缺激励）。
- **判**：`determinate=false` 且仍给出数值答案 → 报；`unknowns > equations`
  也报；hint 必须点名缺哪个条件。
- **红线**：这条**永远 blocker**——给一个假数值比拒答更糟。

### `cross-method`（severity: warning）
- **防**：单路算错无法自证。
- **判**：每题至少两路独立解（解析式 + 数值/两种公式），同一量相对差
  超过 1e-9 就把**两路数值与差值**都报出来。

## 2. 验收证据（`test/cases/reasoning_cases.py`）

- 10 道电学真题的正确题解 → **0 误报**；
- 8 类注入错误（符号反 / 漏乘 β / 忽略 λ / 饱和判错 / 单位错 / 级数错 /
  漏耦合电容 / 多算一级）→ **实得 8/8 被抓住**，每类都断言了
  `id`、`severity`、证据含期望值与相对差、hint 可照做；
- `undetermined` 注入 → blocker（断言不是 warning）；
- `cross-method` 注入 → warning 且报两路数值；
- 产品路径：`spec.reasoning` → `electrical.findings`（`scope:"reasoning"`）
  且规则 ID 登记进 `electrical.rules`。

## 3. 红线

1. 不许为了让规则全绿去改题目的正确数值（腐化最容易从这里发生）；
2. `undetermined` 不许降级成 warning；
3. 规则判定必须写出行号级依据（哪个变量、期望多少、实际多少），
   不许只报"不一致"；
4. 任何规则改动后，十真题基线 `48 吻合 / 0 ✗` 不许掉（掉了就是回归）。
