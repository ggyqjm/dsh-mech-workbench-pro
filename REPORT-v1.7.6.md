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
B5 etype 六值          PASS  _PIN_DEFS 全 96 键覆盖；导入期校验 raise（S0 自证：清空必红；§7.3 修复自证 finally 的投毒）
B6 变异 4/4 真红       PASS  MUT-S1(isource 顶替)/S2(american diode 实心)/S3(ieeestd 回潮)/S4(dcisource 冒充 V)
                             各红在对应 S1 判据（specgate.log；MUT-S3 原为假变异，§7.4 修复后真咬合）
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

## 7. 门第二轮自证（2026-11-15）：门自己也是被审对象

全量形状门首跑 25 分钟未收口 + 离线评估遗留 1 红的根因，本轮全部归因修复并
重写取数口径。**方法**：每条判据先在探针里对真实渲染 SVG/PNG 求证，再动门；
四条变异重放验证真红。最终 run4：**107 项检查 0 失败**（S0 / S1 全 88 类 /
S2×7 / S3×4 真红），日志 gate_v176_run4.log。改动只在 test/cases/
symbol_spec_cases.py（门内），产品代码零改动。

### 7.1 解析器（parse_ink）六修
1. **M 后续坐标对 = 隐式 L**（SVG 规范）：`M x y x2 y2 …` 的后续对被当成新
   M——箭头/菱形等多点图元被撕成单点碎 poly：Q_npn 发射极箭头、E/F/G/H 菱形
   斜边、M_pmos 沟道 chevron 全灭。比首跑 29 红更深的一层。
2. **fill 缺省 = 黑**：pymupdf 对黑填充省略 fill 属性，旧代码当 "none"——
   stealth 箭羽/实心三角/发射极箭头全部隐形（I 箭羽恒 0、MUT-S2 咬不住的根因）；
   只描边路径 pymupdf 恒显式 fill="none"，不受影响。
3. **按 M 拆子路径**：旧实现把一条 path 的多个 M 段串成一个 poly，子路径间
   造出虚假连线（实测 I 格 12 处、V 格 14 处），符号开档被"焊死"。
4. **破缺圆合并**：dcisource 的圆在箭杆两侧开口，pymupdf 发 2 段半弧（单段
   外接框 w/h≈2.4 不是圆）——两段弧心距 ~1r 时并成虚拟圆；**加邻近约束**防
   不同符号的弧配成 r≈22pt 幻影巨圆（MUT-S4 曾靠幻影圆漏红）。
5. **<use> 解析**：引用 defs 中非 font_* 的 path 按复合矩阵展开；font_*（文字
   字形）继续排除，曲线/短段计数不被标签污染。注：pymupdf 的 stealth 箭头本体
   是**内联 path**，不走 marker——"箭头在 defs+use"的首轮判断经实证不成立。
6. **K = 28.35×scalebox 实测**：校样页有校准（0.61~1.49），28.35 硬编码使全部
   K 相对阈值系统性偏 1.62 倍。

### 7.2 判据层
- **目标圆**：校样格 = 宿主 V₁ + 被测 X1 串联。旧 _largest_circle 恒取最大 =
  宿主白圆——被测符号根本没被测（I 箭羽假红的根因之一）。改为剔除与白底圆
  同位近径的圆（宏本体 r≈0.83×白圆也在剔除带内）+ 圆点不参选 + 回退最大。
- **I**：圆内黑填充箭羽 ≥1（dcisource 箭杆 1.32r < 1.4r，旧弦判据不适用的实测）。
- **V**：目标圆有穿心弦**且**圆内箭羽 = 0。
- **F/G/H**：菱形/斜边/控制端短段 + **特征箭头**（F 菱形内竖直箭头 + 控制端
  箭头、G to[cisource] 轴向箭头、H 控制端箭头；E 只画 +/− 无箭头，1.7.5 口径）。
- **Q_npn/Q_pnp/M_*/J_*/IGBT/Q_photo**：发射极/沟道/栅极箭头 = 黑填充小 poly
  ≥1（替换"按渲染目检"托词；栅极黑点是 50 点圆，不进 4–6 点窗）。
- **门体禁弧/禁斜**（MUT-S3 咬合面）：`_diagonal_body_segs`（len≥0.3K 且双轴
  ≥0.15×len）+ `_curved_body`（≥6 连续单调同向短段；小圆按**几何** ≤0.4K
  排除）。旧 long_ax≥3 被导线喂饱恒盲；ieeestd 弧的两种粗化形态（短段链 /
  15.1pt 斜段恰卡 0.5K 阈值下）两条路径都要堵。**教训**：_circles_of 的 bbox
  方形判据（w≈h 不限尺寸）会把 32.4×33.7pt 的盾形轮廓当"圆"，id 级排除
  因此把被测弧边也排掉了（run3 的 8 条门类假红与漏红同根）。

### 7.3 S0 投毒（本轮最重发现）
run_s0 自证"导入期校验有牙"时 `sym._PIN_DEFS.clear()` 后，finally 用
`setdefault(kind, [])` "恢复"——_validate_registry 只读不回填，**全注册表变
空引脚表**：S1 起 pin-flags 端子标记（NAND/NOR/XNOR/NOT 反相泡、DFF/SRG/
TFF/COUNTER clk 三角、qn 反相圆）静默消失。后果：S1"缺反相小圆"判据被端口
圆假满足（恒 vacuous）；S2 出现 AND≡NAND **字节级同图**（泡根本没画）。
修复 = 快照 → 清空 → 校验（期待 raise）→ 按快照还原。

### 7.4 MUT-S3 假变异
旧实现 patch `tikz_emit.emit_tikz`——schematic_tikz 以 `from tikz_emit import
emit_tikz` 持有自己的引用，**补丁从未生效**；替换串又吞掉 `draw`，体根本不画。
run3 的"MUT-S3 真红"是端口圆假阳性的巧合。修复：patch 产品引用
`schematic_tikz.emit_tikz` + 替换保留 draw（american and port，实测盾形弧被
pymupdf 展成 25 段 2.4~4.4pt 采样短段链，被 _curved_body 咬合）。MUT-S1/S2/S4
走 `_TO_MAP` 字典改写（emit_tikz 调用时查模块全局），不受此坑影响。

### 7.5 S2 口径修订（实测定标）
- 缩略图改**符号级裁剪**：geom bodies 剔除含宿主（V1/R1/R2/RL 引脚质心）的
  body 后取被测 body；块类走 block_borders[0].rect（含端子边沿，泡在边上）；
  marker/ground 回退整页墨迹 bbox。旧实现整页直压 96×96 且裁剪被 `if False`
  禁用——六组全部假红（0.03 是两张几乎全白的纸）。
- 判据改**绝对下限 S2_FLOOR=0.015**：0=字节同图（I≡V 假宿主事故实测 0.0000）；
  最小合法差异 E/H=0.03（GB/T 菱形受控源本体确实仅差控制端箭头与极性数），
  AND/NAND 仅差反相泡 0.062，MOS n/p 仅箭头方向 0.11，下限取 0.015 居中。
  原"组内不得高于组外中位数"对合法相似族**不可达**，§6④ 的 0.35×med 定标作废。
- 声明同形豁免：_BLOCK_MARK_TEX 的 MEM/RAM 同发 "RAM"（§3.5 表设计口径），
  全局同图断言跳过该对。

### 7.6 耗时
文本类判据 88 次独立 compile_tex（每次 1–2 回合校准编译 ≈ 176 次 tectonic）
改为 **15 文本类一次批量编译**（GATEKIND-<kind> 哨兵切分，语义不变：仍走
产品链发射 → tectonic → PDF 文本层；编译失败必须抛，不许静默空文本）。全量
门 88 类渲染 + 批量文本 ≈ 12 min——旧口径 25 min 未收口的两大主因即此与
每类 2 次编译。

### 7.7 复核记录
- run2（首轮全量）：S0+S1 全绿；S2×6 假红 + MUT-S3/S4 未致红 → 全部归因。
- run3：S1 门类 8 假红（_curved_body 误咬端口圆描边副本）→ 几何口径修复；
  同轮暴露 MUT-S3 假变异与 _circles_of 方形判据误伤盾形。
- run4（最终）：**107/107，0 失败**。四条变异真红均为真咬合（MUT-S3 修复后
  盾形 27 点短段链被咬；MUT-S4 幻影巨圆消失后目标圆正确选中被测 dcisource）。
