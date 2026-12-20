---
name: engineering-mechanics
description: 工程力学专项规范。材料力学（拉压/剪切/扭转/弯曲、应力状态与强度理论、组合变形）、理论力学（静力平衡、受力分析）、弹性力学（平面应力/应变、主应力、莫尔圆）、结构静力（反力、内力）的符号约定、答题骨架与必做校核。学生发来轴力图/剪力图/弯矩图/扭矩图、支座反力、应力强度校核类题目时使用。
含 mech_analyze/mech_diagram 完整字段速查。
---

# 工程力学题解规范

面向中文教材体系。**确定性计算与画图交给工具，物理判断和建模由你负责。**
不要用记忆里的数字冒充计算。

## 工具链

| 步骤 | 工具 | 关键点 |
|---|---|---|
| 读题 | `mech_read_problem` | 发图后先调用；尺寸小就 `zoom` 放大再看 |
| 读题自检 | `mech_verify_reading` / `viz_annotate` | 对照图核对数值、单位、支座、载荷方向 |
| 符号推导 | `solve_math` | 平衡方程求解、挠曲线微分方程（`dsolve`）、应力变换、矩阵特征值 |
| 反力与内力 | `mech_analyze` | 静定：反力、N/Q/M/T 分布与极值、截面几何、应力、8 项校核 |
| 出图 | `mech_diagram` | 力学预设；梁类题**必须**出剪力图 + 弯矩图 |
| 通用图/标注 | `viz_figure` / `viz_annotate` | 非力学图型、原图讲解 |
| 存档 | `mech_card` | 多轮追问、错题复习 |

## 符号约定（与 `mech_analyze`、`mech_diagram` 完全一致，不得自行改动）

- 轴力 **N：拉为正**（`N = -Σ Fx(左段)`）；剪力 **Q：使微段顺时针转为正**（`Q = +Σ Fy(左段)`）；
  弯矩 **M：下侧受拉为正**（`M = +Σ[(x-a)·Fy - Mz](左段)`）；扭矩 **T：右手螺旋沿 +x 为正**（`T = -Σ Mx(左段)`）。
- 外载荷：横向集中力**向上为正**；轴向力**沿 +x 为正**；分布集度 **q 向上为正**（可线性 `q0→q1`）；
  集中力偶**逆时针为正**；集中扭矩**右手螺旋 +x 为正**。
- 默认单位 `m / kN / kN·m / MPa`。**N·mm 与 kN·m 混用是这类题最大的错误来源**：
  改单位就在 spec 的 `units` 里改，并在答案里显式写出单位。

## 答题骨架（中文，可直接交给学生）

1. **读题与单位**：复述已知（数值 + 单位）、所求、几何与约束；低置信字段先向学生确认。
2. **受力图与反力**：说明支座类型（固定/铰/辊轴）→ `mech_analyze` 求反力，并写出平衡方程。
3. **分段与内力方程**：以集中力/力偶/分布载荷端点为分段点，写出每段 N、Q、M 表达式
   （可用 `solve_math` 验证表达式的极值与零点）。
4. **内力图**：`mech_diagram`；梁类题用 `panels` 把 Q、M 共享 x 轴纵向并列。
5. **应力/变形**：σ = N/A ± M/W、τ = 系数·Q/A、τ_torsion = T/Wp；挠度用积分/`dsolve` 或叠加法。
6. **强度/刚度校核**：与 [σ]、[τ] 或许用挠度比较，明确结论（安全 / 不安全 / 富余多少）。
7. **校核与结论**：引用 `mech_analyze` 的 `checks`（ΣF=0、ΣM=0、dM/dx=Q、简支端 M=0、∫σdA=N、∫yσdA=M），最后一行给结论。

## 必出图规则

- 拉压杆 / 变截面杆 → **轴力图**（分段常值）。
- 梁（任何横向载荷）→ **剪力图 + 弯矩图**（共享 x 轴）；有轴力时再加轴力图。
- 传动轴 → **扭矩图**。
- 弯曲正应力分布 → 应力分布图 `dist:[{y,sigma}]`；平面应力状态 → **莫尔圆**。
- 图里必须标出：极值点数值与位置、零线、断点跳变、单位；必要时用 `marks` / `footnotes` 补充。
- 图返回的 `extrema` 是画图前的**计算值**，答案里的极值直接引用它，不要另估。

## 常用 spec 速查

```json
// mech_analyze：简支梁 + 跨中集中力 + 局部均布
{"kind":"beam","length":4,
 "supports":[{"x":0,"type":"pin"},{"x":4,"type":"roller"}],
 "loads":[{"type":"point_force","x":2,"value":-10,"dir":"transverse"},
          {"type":"distributed","x0":0,"x1":2,"q0":-5,"q1":-5,"dir":"transverse"}],
 "section":{"shape":"rect","params":{"b":0.1,"h":0.2},"E":200e9},
 "units":{"length":"m","force":"kN"}}

// mech_diagram：分段常值（轴力/剪力/扭矩）
{"preset":"axial","unit":"kN",
 "segments":[{"x0":0,"x1":1,"value":20},{"x0":1,"x1":2,"value":-10}],
 "marks":[{"x":1,"value":0,"text":"突变 30 kN"}],"footnotes":["拉为正"]}

// mech_diagram：梁的 Q/M 共享 x 轴
{"panels":[{"preset":"shear","unit":"kN","segments":[...]},
           {"preset":"moment","unit":"kN*m","points":[{"x":0,"value":0},{"x":2,"value":10},{"x":4,"value":0}]}],
 "title":"剪力图与弯矩图"}

// mech_diagram：莫尔圆
{"preset":"mohr","sigma_x":50,"sigma_y":-10,"tau_xy":20,"unit":"MPa"}
```

`mech_diagram` 的旧写法 `"kind":"axial"` 与 `"preset":"axial"` 等价（`kind` 仍兼容）。

## 常见陷阱（先查这些再下结论）

1. **单位**：截面用 mm 时 I、W 要换算成 m⁴、m³（或整套改成 N·mm/MPa）。
2. **静不定**：`mech_analyze` 只解静定，返回 `determinate:false` 时**不要硬算**——
   说明需要变形协调/刚度法，并给出解法路径（可用 `solve_math` 解协调方程）。
3. **中间铰**：工具不自动令铰处 M=0，需按铰拆成两段分别建模。
4. **方向**：载荷方向搞反会让 M 图整体镜像；出错先回头核对受力图。
5. **应力集中 / 压杆稳定 / 塑性 / 大变形**：超出工具范围，按公式与查表给出并说明依据。
6. **莫尔圆**：σ 轴与 τ 轴比例必须一致（工具已保证）；σ₁,₂ = (σx+σy)/2 ± R，R = √(((σx−σy)/2)² + τxy²)，
   可用 `solve_math` 复核特征值。
7. **挠曲线**：EI·v'' = M(x)，用 `solve_math` 的 `dsolve` + 边界条件求积分常数，比自己手推更不容易错。

## 诚实原则

- 超出覆盖范围（静不定、变截面、稳定、塑性、大变形）要**明确说明**，不给无依据的数字。
- 图或转写有不确定处，复述给学生确认后再继续。
- 引用工具返回的 `checks`、`warnings`、`extrema` 作为证据；不要写"我算过了"。

## 工具字段速查（mech_analyze / mech_diagram）

`mech_analyze.spec`：
- 杆/梁/轴：`{kind:"bar|beam|shaft", length, units, supports:[{x,type}], section:{shape,params,E}, stations?, segments?:[{x0,x1,E,I}], loads:[{type:"point_force",x,value,dir}|{type:"distributed",x0,x1,q0,q1,dir}|{type:"point_moment",x,value}|{type:"point_torque",x,value}]}`。
- 桁架/刚架：`{kind:"truss|frame", nodes:[{name,x,y}], members:[{name,a,b,section|EA,EI}], supports:[{node,type}], loads:[{node,Fx,Fy,Mz}], member_udl?:[{member,q}]}`。
- `deformation` 需 `section.E`；静不定自动走力法：`determinate:false, solved_by:"force_method"`；符号约定见本技能。
- 概念题路由：`{op:"claim_split",text}` / `{op:"claim_judge",claim,course}` / `{op:"short_rubric",question,max_score}`（判据来自 assets/knowledge，走 concept 内核）。
- 学科内核路由：`op` 写成 `em:<op>` / `dsp:<op>` / `analog:<op>` / `process:<op>` / `digital:<op>` / `ic:<op>` / `hf:<op>`，转到 `scripts/<前缀>.py`；例 `{op:"em:electrostatics",kind:"parallel_plate",q:1e-9,area:0.01,d:1e-3}`。
- `detail`：`compact`（缺省）极值+每图≤9 关键点，不内嵌原始 JSON；`full` 全量点+完整原始 JSON；画图或需精确曲线用 `full`。

`mech_diagram.spec`：`{preset（旧 kind 等价）:"axial|shear|moment|torque|stress|mohr|deflection", unit, title, x_label, xlim, ylim, segments:[{x0,x1,value,label}], points:[{x,value}], dist:[{y,sigma}], sigma_x, sigma_y, tau_xy, neutral_axis, type:"linear|parabolic", marks:[{x,value,text}], footnotes:[], panels:[...同结构], width, height, dpi_scale, backend}`。例 `{"preset":"moment","unit":"kN·m","points":[{"x":0,"value":0},{"x":2,"value":10},{"x":4,"value":0}]}`。

## 运行时调用建议（v3.7.0）

- `mech_analyze` / `mech_diagram` 的数值链路默认走常驻 Python worker；同一宿主内重复调用同一模型（同 spec，键序无关）直接命中结果缓存，适合多轮核对或用 `full` 重取曲线时对比。
- 静力/内力求解本身较重的 `analyze.py` 耗时主要在计算；不要为了“省启动”把多个独立构件硬塞进一个 spec（接口不支持且会丢失各自校核），保持一构件一调用即可。
- 同一题多轮微调参数时复用相同 `workspace`，输出图沿用 `figures/` 目录，后续 `viz_check` / `mech_card` 直接引用同一产物路径。
- 结果里的 `checks` / `warnings` / `extrema` 始终原样转达，缓存不会改变这些字段。
