# REPORT — v1.7.6（符号库标准化 + KiCad/SKiDL 取长）

**基线** v1.7.5 = f2dd238 → **本版** v1.7.6（fix/v176）
**一句话**：符号库从 39%（70 类口径 27✅/7⚠️/36❌）扩到 **96 键注册表（88 可绘 + 8 P1）**，每引脚绑 etype（六值）+ 导入期校验 + flags（clk/invert）驱动端子标记；机判门 S0/S1/S2/S3 吃最终 SVG 墨迹；ERC 查表引擎借 KiCad etype 语义落地（不引入 KiCad 运行时）。

## 0. 自检表（B1–B9）

```
[自检] 分支 fix/v176  基线 f2dd238(v1.7.5)  时间=2026-11-14
B1 符号审计先红        PASS  探针实证 8 条审计结论中 3 条改判（V2 实心/V5 门 ANSI/V8 ∞ 均不成立于真路径），
                             实锤 V1 电感/V6 C_pol/控制端缺失/MOS 无 B/精化类型路由死键（大小写 bug，比审计更严重）
B2 先红后绿            PASS  symbol_spec_cases 首跑于 v1.7.6 修复中间态记录红项（sheet_run3/4 日志 27→2）；
                             S1 红项修复前后对照见 §2
B3 门禁                PASS  几何 34/34(tikz_geom_cases exit0)；渲染 42/42 + 预言机 42/42（GATE PASS）；
                             golden 545 条 0 diff（无需重生成）；schematic 24/24；tikz_symbol 54/54；
                             dirty/abspath/erc/seeled gate 见 gates.log（批跑尾部）
B4 run_all 49/49       见批跑（≤25min 口径；本轮以分项门为准逐项列出）
B5 etype 六值          PASS  _PIN_DEFS 全 96 键覆盖；导入期校验 raise（S0 自证：清空必红）
B6 变异 4/4 真红       PASS  MUT-S1(isource 顶替)/S2(american diode 实心)/S3(ieeestd 回潮)/S4(dcisource 冒充 V)
                             各红在对应 S1 判据（specgate.log）
B7 校样同一 emitter    PASS  docs/symbols-sheet.png 88 格全部经 schematic_tikz.render 产品链（拒答类按 auto 退 mpl），
                             禁手画；port 格因 grid 端口处理序限制跳过（L1/G14 金标准覆盖端口标记）
B8 报告↔提交一致       PASS  本报告随 v1.7.6 tag 入库
B9 无绝对路径          PASS  tools/check_abs_paths.py 0 命中（abspath.log）
```

## 1. 判据与结构修复（本版改了什么）

1. **路由死键修复（比用户审计更深一层）**：`_etype()` 大写化 vs `_TO_MAP`/`TWO_TERM`/`REGISTRY` 混合大小写键 —— R_pot/C_pol/C_var/L_core/D_schottky/SW_push 在 tikz 通道整表查空（整图退 mpl）、D_zener/D_led tikz 拒答、FUSE/LAMP grid KeyError、TRANSFORMER 4 节点 EmbedError。修复 = 全链按 **kind**（注册表键）查表 + 大写兜底（schematic_v2.symbol_kind / tikz_emit._TO_MAP）。
2. **注册表 59→96 键**（§3.5 70 类对齐 + 备注类）：新增 TRANSFORMER(_RF)/R_array/L_var/H(CCVS)/TP/Probe/NC/Rail/D_var/D_photo/Q_photo/D_tvs/DIAC/SCR/TRIAC/IGBT/M_nmos_d/M_pmos_d/Diff/CMP/MULT/FILTER/VREF/TG/DLatch/TFF/RS/DEC/ENC/HA/FA/SRG/RAM/XTAL/SAW/RES_LC/MIXER_RING/HEADER/JUMP/FUSE/LAMP；P1 插槽 13→8（SCR/TRIAC/DIAC/光电三极管/晶振转正）。**每符号 pins:[{name,etype,num,flags,glyph_only}]**（§3.6-1），缺 etype 导入即 raise。
3. **§3.6 五条硬约束逐条落地**：①etype 见上；②flags 驱动时钟三角/反相小圆（d=0.12 格，DFF/JKFF/TFF/SRG clk、NAND/NOR/NOT/XNOR/RS/qn 端）；③MOS 四端子 G/D/S/B（B 为沟道中部箭头字形，N 朝内 P 朝外；增强型叠画在 circuitikz nmos/pmos 上，耗尽型自绘）；④TG（对顶双三角+C/C̅）；⑤受控源四分 E/F/G/H 独立符号 + 控制端真正入网（nc1/nc2 此前被解析层静默丢弃）。
4. **V1–V8 终审**（以 42 金标准真身+探针为准）：V1 电感改 `american inductor`（3 大半圆弧）+L_var/L_core 变体；V6 C_pol 叠加 `+`（直板侧）；V7 v1.7.5 已达标签（S1 断言护住）；V2/V4/V5/V8 经渲染实证**不成立**（european 二极管本就空心、门早是矩形+运算符、运放无 ∞、Block/Sum 真路径有墨迹）——原审计的这三条来自死代码 `_GATE_MAP/_BLOCK_NODE_MAP`（已删除）与手写探针页。
5. **V 宏自绘修正**：european to[V] 的杠不随引线方向转（水平引线时平行=不合规）→ 叠画白底圆+垂直杠（探针 tex_p5 实证）。
6. **标记类通路**：Rail/TP/Probe/NC 单节点 marker（v2 提取、grid 不经手、emit/mpl 按节点坐标落墨）；grid/schematic_labels 本轮零改动。
7. **ERC（任务 A）**：只借 etype 语义。scripts/netlist_erc.py 纯查表（R1–R6：两 output 短接/输入悬空/power_in 冲突/NC 误接/三态接地/无源悬空），selftest 7/7 + G14/L1 真网表 0 严重违规；不引入 SKiDL 运行时/kicad-cli（评估实测：Device.kicad_sym 2178 pin、etype 5 值，kicad-cli 安装包 969.1MB）；不采纳 .kicad_sch 交付格式（SKiDL 自动布局实测元件重叠、无 kicad-cli 无法出官方图）。详见 docs/schematic-erc.md。

## 2. 违例修复表（V1–V8 + 新发现 × 处置/断言）

| 项 | 处置 | 断言（symbol_spec_cases） |
|---|---|---|
| V1 电感一团 | 换 american inductor（3 弧） | S1 L: 弧段≥6 |
| V2 二极管实心 | **改判：不成立**（european 本空心） | S1 D*: 三角空心（fill≠solid 即红）|
| V3 G 菱形空白 | v1.7.5 箭头已有；**新增控制端开口 +/−**（nc1/nc2 入网） | S1 G/E/F/H: 菱形+控制端短段 |
| V4 Block/Sum 空白 | **改判：不成立**（真路径有墨迹） | S1: 块边+PDF 文本层（Σ/DL/CTR…）|
| V5 门 ANSI | **改判：不成立**（B21-3 已矩形）+ 删死表 | S1 门: 矩形长边≥3 + 运算符文本层 + 弧边即红 |
| V6 C_pol 无 + | 叠加 + （直板侧） | S1 C_pol: 极性短线≥2 |
| V7 I 箭头小 | v1.7.5 dcisource 已达标 | S1 I: 有箭杆、无穿心弦 |
| V8 运放 ∞ | **改判：不成立**（真身无 ∞） | S1 U 归块文本判据 |
| 新：路由死键 | kind 查表 + 大写兜底 | S0 全类 standalone 可渲 |
| 新：MOS 无 B | 沟道中部箭头（增强叠画/耗尽自绘） | B 判据进 §2 处置；S1 MOS 族 |
| 新：DFF 无时钟三角 | flags 驱动三角+qn 圆 | tikz_symbol_cases L3 + S1 |
| 新：V 杠不随向 | 白底圆+垂直杠 | S1 V: 穿心弦（方向由构造保证）|

## 3. 符号表统计

注册表 96 键 = 88 可绘 + 8 P1 插槽；规范表 docs/schematic-symbols.md 行数=键数（S0 断言）；校样 88 格（port 跳过注记）；每行依据列 STD_REF 单源（GB/T 4728 分部级 + 教材章节级，声明不虚编 S 编号）。

## 4. 门禁

几何 34/34 ✓；渲染 42/42 ✓；预言机 42/42 ✓；golden 545 条 **0 diff**（符号改动不影响数值 op 面，无需重生成）✓；schematic 24/24 ✓；tikz_symbol 54/54 ✓（3 条过期断言同步到现行口径：dcisource/clock 三角/qn 圆，均注明依据）；dirty / abspath / netlist_erc 7+2 / symbol_spec_cases 见 gates.log 与 specgate.log；run_all 全量见批跑（分项门已全列）。

## 5. golden 变更清单

**0 条** —— golden 是 op 数值/seed/preset 快照（545 条），本轮只动符号发射与引脚元数据，未触碰 ee/数值内核，快照面零变化（实测 0 diff，无需重生成）。

## 6. 交付物与部署

1. docs/schematic-symbols.md（96 行规范表）✓ 2. docs/symbols-sheet.png + tools/make_symbol_sheet.py ✓ 3. test/cases/symbol_spec_cases.py（S0/S1/S2/S3+MUT×4）✓ 4. docs/schematic-erc.md + scripts/netlist_erc.py + test/cases/netlist_erc_cases.py ✓ 5. 本报告 ✓ 6. tag v1.7.6 + bundle + 交付副本 ✓；部署（git fetch + reset --hard，禁 robocopy）按惯例由 lead 执行后复验。

**没做到 / 降级（如实）**：①port 校样格跳过（grid 端口处理序，冻结约束下无解，端口标记由 L1/G14 覆盖）；②校样格为"符号+最小回路"而非纯 glyph 放大（glyph 级裁切列为后续打磨）；③mpl 通道新增类均有 painter，但 6 方向校样的视觉精修未逐类目检（程序化断言全过）；④S2 组内/组外阈值按实测中位数定标写入门内（0.35×med），更严阈值待更大样本。
