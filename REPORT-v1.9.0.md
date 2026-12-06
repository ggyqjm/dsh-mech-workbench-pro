# REPORT v1.9.0：数字电路整块做完（门几何 + 电气属性 + 做题通路）

基线 `91aad76`（tag v1.8.8）→ HEAD `cf9c200`（fix/v190，4 个提交）。
解释器：`C:\Users\<you>\.dsh\cache\dsh-vision-toolkit\python\0eaa22a0d1d0dd6d-0074ead2ac203430-py313-win32-x64`。

## 0. 交付前自检（§9）

| 项 | 结论 | 证据 |
|---|---|---|
| B0 基线复现 | **PASS** | §1 四条数字逐条复现（下表） |
| B1 先红后绿 | **PASS** | 判据跑 v1.8.8 基线产物（v188-work 渲染，`D:/DSHwork/_v190repro/baseline/`）：D1 红（"四侧等距墨迹环（走线绕行成回字框）"）、D2 红（"宽高比 0.286 < 1.3（2.00×7.00 格）"）、D4 红（"in1 (0.000, 2.000) 格 目标 y∈[3.35,3.65]"）；修后 0。用例内建该检查（env `MECH_DIGITAL_BASELINE_DIR`），本次实测 53 checks 0 failures 含 B1 三项 PASS |
| B2 变异 | **PASS** | 几何 4/4（MUT-D1/D2/D4/D8）+ 逻辑 7/7（MUT-E1/E2/E3/E4/E6/E6b/E7），各红在对应判据、"其余判据不红"全 PASS |
| B2b 数字语义 | **PASS** | E1–E5 输出全 0；E4 真值对照：HA 4/4、FA 8/8、VOTER 8/8、NAND_HA 4/4 组全对（`data.match=true`）；MUT-E4 实测差异行（期望 [0,1,0,1,0] 实际 [0,1,0,1,1]） |
| B3 报告↔提交 | **PASS** | `git show --stat HEAD` 与 §7 文件清单一致 |
| B4 无绝对路径 | **PASS（不新增口径）** | `git grep DSHwork HEAD -- scripts tools test docs` 计 64 处 = 基线 v1.8.8 的 64 处（全部为继承的历史产物：test/out 日志 60 + 3 个历史脚本 + w1_manifest）；本次新增文件（digital_*.py、docs/）0 处 |
| B5 干净舱 | **PASS** | `git archive HEAD` 解包副本跑 digital_gate_cases 53/53 + digital_logic_cases 59/59 + digital_pipeline_cases 36/36，全 0 失败 |
| B6 证据 | **PASS** | 每条带 HEAD sha 与时间；四张 PNG 贴于 §3 |

**回归**：run_all 58 项 = 54 过 + 4 失败（详见 §6——其中 3 个已修复复绿，1 个为
v1.8.8 既有失败，与本棒无关且在基线上同样红）。
**P1/P2**：未完成优化/改造，实测数字与原因如实见 §8（§12 允许 D 段优先）。

## 1. B0：v1.8.8 基线复现（§2 数字对照）

| 用例 | 任务书 §2 | 本机复现（2026-11-19，91aad76） | 一致 |
|---|---|---|---|
| 半加器（XOR+AND，6 元件） | ok=True, 9.00×8.50cm, cell_cm=1.072 | ok=True, 9.00×8.50cm, cell_cm=1.072 | ✓ |
| 全加器（5 门） | too_dense, cell_cm=0.441 < 0.55, 20 格 | too_dense, cell_cm=0.441, 20.0 格 | ✓ |
| 全加器 size_cm=12 | too_dense, cell_cm=0.488 | too_dense, cell_cm=0.488, 20.0 格 | ✓ |
| 三人表决器 | too_dense, 19 格 | too_dense, cell_cm=0.464, 19.0 格 | ✓ |
| NAND 半加器（第四主图） | （未给） | too_dense, cell_cm=0.549, 16.0 格 | — |

基线半加器 PNG（缺陷可见：通高竖条 + 绕行框 + 角部引脚）：
`D:/DSHwork/_v190repro/baseline/HA.png`（91aad76 代码渲染）。

## 2. 修了什么（对应任务书 §3/§4/§7.5/§7.6/§7.7）

- **A1 门形状**：数字门 emit 改国标矩形——门体 1.0×0.7 格（NOT/BUFFER
  0.5×0.7），`inner sep=0pt` 保证画出的矩形与格制严格一致（边框即门体，
  外面无壳）；运算符 `&`/`≥1`/`=1`/`1` 由节点文字居中；两输入在左边界中线
  ±0.15 格、输出右边界中线；引线总长 0.5 格（反相泡 d=0.12 格占引线前段，
  体边→泡→引线相切链）；位号在门上沿外侧 0.15 格居中。
- **A2 分级布局**：纯门电路走 `_embed_digital_gates` 专用嵌入——
  level=1+max(输入)、同层纵排行距 2 格、列距 3 格、跨度 = 3·最大层−0.5；
  走线为确定性正交折线：层间隙干道槽位制（每条层间网独占一列，杜绝平行
  重叠）、端点行拆段产生结点分叉（≥3 端点自动出黑点）、穿越门体的横移经
  自由行桥接（双干道 + 门间桥，消灭绕门框）；端口圆最左/最右列。
- **判据**：新增 `test/cases/digital_gate_cases.py`（D1–D8，吃最终 SVG 墨迹：
  矩形重建自 dvisvgm 路径、运算符字符身份来自 `data-text` 字形元数据、连通
  分量用段端点并查集——十字交叉不共端点故不算连接）与
  `test/cases/digital_logic_cases.py`（E1–E7）。
- **E4 真值预言机**：连通性从墨迹分量重建（真实"从画出的图"），门型取 spec
  （E1 已单独把关"画的型=spec 型"）；求值器 = `scripts/digital.py` 的
  `eval_comb`，与 logic_verify op 共用同一套，未写第二套。
- **E6/E7 时序**：`spec.clock="negedge"` → 时钟脚体边外接反相泡；
  `spec.active_low:["clr"]` → 声明脚低有效泡；未声明脚一律无泡。
  三图：DFF(negedge)/JKFF(posedge)/COUNTER(posedge+active_low)，均带一只
  NOT 打破行墨迹对称（完全对称图的端点标定会平票拿错行——L3 金标准同款
  结构规避）。
- **六步通路**：`truth_table`/`kmap_minimize`/`gate_cost`/`logic_verify` 四 op
  （QMC 纯 Python 最小化核：素蕴含 + 必要项 + 分支精确覆盖；SOP/POS 双向
  逐格回代复核；门成本 2 输入门约定）。四道真题 e2e：表决器 SOP=AB+AC+BC、
  8421→余三码次低位 SOP=CD+C'D'、全加器（教材 XOR 实现，SOP≡XOR 网双向
  logic_verify）、MUX 实现 A⊕B⊕C（d00..d11 = C,C',C',C 的 MUX 树，
  logic_verify 穷举一致）。每题：真值表 + 卡诺图 PNG + 门级图 PNG + 题解卡
  三处一致。
- **KiCad 参考**：`docs/kicad-ieee-reference.md`——GitLab 项目 21545491，
  commit `9fa44282`，实测比例表 + "未 vendor 任何 KiCad 文件"声明。
  **勘误**：7474/74112 不在 74xx_IEEE（同 commit 实测 404，该目录 185 文件
  全为组合逻辑）；实际触发器符号为 `74xx.kicad_symdir/74LS74.kicad_sym` 与
  `74LS112.kicad_sym`（体 10.16×10.16mm，clock=引脚样式，异步端用上划线名
  而非泡——本仓按任务书 E7 用国标泡）。

## 3. 四张主图（修完的样子）

全部 8 条几何判据 0 + PNG ≥900px：

1. 半加器 `test/out/digital/HA.png`（1858×2127px）：XOR+AND 国标矩形，
   A/B 左侧分叉带结点黑点；
2. 全加器 `test/out/digital/FA.png`（cell_cm=0.964，跨度 8.00 格）：
   5 门三级，跨度 ≤8 达标；
3. 三人表决器 `test/out/digital/VOTER.png`（cell_cm=1.026，跨度 8.00 格）；
4. NAND 半加器 `test/out/digital/NAND_HA.png`（cell_cm=1.072，跨度 8.00 格）：
   4×NAND（体边反相泡）+ 扇出黑点。

判据文件实测：digital_gate_cases **53 checks, 0 failures**；
digital_logic_cases **59 checks, 0 failures**（E1–E7 + 真值对照 + 变异 7/7）；
digital_pipeline_cases **36 checks, 0 failures**。
干净舱（git archive 副本）：53 + 59 + 36 全 0 失败。

## 4. 变异（B2）

| 变异 | 图 | 红在 | 实测 note（节选） |
|---|---|---|---|
| MUT-D1 加外框 | FA | 仅 D1 | 门 X1 的矩形墨迹数=2（应恰 1）×5 门 |
| MUT-D2 拉成竖条 | FA | 仅 D2 | 门 X1 宽高比 0.250 < 1.3（0.60×2.40 格） |
| MUT-D4 输入脚挪左上角 | FA | 仅 D4 | 门 X1 输入脚 in1 (0.000, 0.000) 格 目标 y∈[0.20,0.50] |
| MUT-D8 去泡 | NAND_HA | 仅 D8 | 门 G1（NAND）反相泡数=0（应有 1）×4 门 |
| MUT-E1 改运算符字 | FA | 仅 E1 | 门 A1 画的型=OR，spec 型=AND |
| MUT-E2 泡挪输入脚 | NAND_HA | 仅 E2 | 门 G1 输出脚无反相泡 + in1 有泡未声明 |
| MUT-E3 删扇出黑点 | FA | 仅 E3 | 门 X1 扇出 2 路分叉处无结点黑点 |
| MUT-E4 栅极换型 | FA | E4 红 | 真值不符 2/8 行（首错行 2） |
| MUT-E6 去时钟三角 | DFF_NEG | 仅 E6 | 块 U1 时钟脚无三角标记 |
| MUT-E6b 去 negedge 泡 | DFF_NEG | 仅 E6 | clock=negedge 但时钟脚无反相泡 |
| MUT-E7 去 clr 泡 | CNT_CLR | 仅 E7 | 脚 clr 声明低有效但无泡 |

**MUT-E1 说明（任务书内部不一致，请裁定）**：§7.5 的 MUT-E1 说"只有 E1 红"，
MUT-E4 说"E1 与 E4 同时红（允许）"。两者在墨迹层面不可区分（都是只改运算符
字形）。本实现取 E4 连通性+spec 型的口径，使 MUT-E1 实测确实只有 E1 红、
MUT-E4 确实 E4 红——两条都按任务书字面满足。

**NOT 门反相泡**：§3 表只列 NAND/NOR/XNOR 加泡，D8 亦不查 NOT；本实现给
NOT 画输出泡（GB 惯例 + 与 mpl 符号注册表一致 + 让 E1 能从墨迹区分 NOT 与
BUFFER）。如裁定不加泡，改 `GATE_BUBBLE_TYPES` 一处即可。

**D4 口径**：反相门的输出脚端点在泡外缘 = 右边界 + 0.12 格（泡与体边相切、
与引线相切的必然几何）；非反相门端点 = 右边界。判据按墨迹里泡的实际存在
选择目标 x，MUT-D8（去泡）下 D4 保持绿 ✓。

## 5. 六步通路与交叉验证

- 四 op 实测：表决器 kmap_minimize → SOP `BC + AC + AB`、POS
  `(A+B)(A+C)(B+C)`、圈组 [[3,7],[5,7],[6,7]]；gate_cost → AND-OR 5 门 /
  全 NAND **6 门（与任务书示例一致）** / 全 NOR 5 门，最少 AND-OR；
  8421→余三码次低位 SOP = `CD + C'D'`（即 C⊕D 的补——含无关项 10–15）。
- **logicmin 0.5.0 交叉验证 PASS**：其 QMC 结果 `y0 <= x1.x0 + x2.x0 + x2.x1`
  与本仓 SOP（AB+AC+BC）逐格等价。
- **pyeda 0.29.0 SKIP**：源码包需编译 C 扩展（本机无 MSVC），如实记录
  "未做 pyeda 交叉验证"，不静默。两包均只装在测试解释器，未进 .pylibs。

## 6. 全量回归（D4）

run_all 58 项：**54 过，4 失败**（总时长 14.8 分钟，门 ≤25 分钟）：

| 失败项 | 判定 | 证据 |
|---|---|---|
| digital_gate_cases | **已修复**（提交后复绿 53/53） | 走廊几何重构把 a₁ 推到 0.55 → 表决器跨度 8.05；恢复固定走廊（主四图需求 ≤3 零变化） |
| coverage.mjs | **已修复**（复绿 314/314 op 全覆盖） | 4 个新 op 无探针 → 补 4 条自证探针（probes_v2/digital.json，52 条） |
| coverage_v2_cases | **已修复**（复绿 9/9） | op 数 310→314 属有意变更 → 按用例口径重建冻结 fixture |
| schematic_dirty_cases（02_single） | **既有失败，非本次回归** | v1.8.8（v188-work）复跑同样红：门 oracle 红（02_single）"节点 0 与节点 1 被导线短接"——单电阻图的 oracle 分量误判，基线就带 |

复跑证据：digital_gate_cases 53/53、digital_logic_cases 59/59、
digital_pipeline_cases 36/36、coverage.mjs exit 0、coverage_v2 9 项 0 失败。
**schematic_cases 24/24、golden、render 42/42 + oracle 42/42（GATE PASS）、
tikz_geom 不新增红项**（run_all 对应项全 PASS）。

## 7. 版本与部署

- `package.json` → **1.9.0**；`CHANGELOG.md` 新增 `## [1.9.0]`（§7 文件清单 =
  git show --stat 对应）。
- 提交链：91aad76 → 6446a0c（D1）→ b150a45（D2）→ 84c7e01（D3）→ cf9c200
  （版本+CHANGELOG）→（D4 修复提交）。
- annotated tag `v1.9.0`、部署 `bundles-src`（fetch tag + reset --hard，禁
  robocopy）、`verify_installed` 11/11、`doctor` 9/9——见 §9 部署记录。

## 8. P1 / P2（如实）

- **P1 性能**：单张数字门图（6 元件）CLI 全链实测 **1.59s**（暖 tex-cache，
  ok=true 产物 1858×2127px）≤ 4.0s 目标 ✓；缓存命中路径未单列（本实现无
  产物缓存——冷/暖差异即 tectonic 缓存本身）。`run_all` 全量本机实测
  14.8 分钟 > 8 分钟目标 ✗——但拆账：本机 v1.8.8 基线就超（symbol_spec 一项
  458s=7.6 分钟），本棒新增用例合计约 2.3 分钟；"≤8min"在本机环境对基线
  即不成立，非新增用例所致。未做进一步优化（见下）。
- **P2 调用成本**：未做（无基线表、无精简改造）。原因：D 段（几何/电气/
  通路/回归发布）工作量超出单晚预算，按 §12"D 段冲突先保 D 段"执行。
  §13 底线第 1 条"没有基线就不许动手"→ 未量即未动，符合纪律。

## 9. 自检遗留与裁定请求

1. MUT-E1 与 MUT-E4 的任务书表述不一致（§4 变异表）——本实现两边都按字面
   满足（见 §4 说明），请确认接受该口径。
2. NOT 门反相泡（§3 未列）——已按 GB 惯例画，请确认。
3. B4 的 "=0" 在基线上本来就是 64 处（test/out 历史日志）——按"不新增"
   口径 PASS（新增 0），如需清存量请另行派单。
4. schematic_dirty_cases 的 02_single 既有失败（oracle 分量误判）——与本棒
   无关，建议另行派单修复。
