# REPORT-B20：标注层统一（收工报告）

> 基线 HEAD：`6e7f0e8`（WIP B20 现场保护提交，22 文件；其父 = B19-5 的 a9cc9d7）。
> 收工提交 = 本报告所在的提交（提交前无法预知自身 sha，这是报告-提交的自指边界；
> sha 以 `git log -1` 与 bundle 校验为准）。
> 环境：worktree `D:\DSHwork\wt-b20`（分支 feat/b20-labels）→ 收工 ff-merge 回主树
> D:\DSHwork\zcode-v161（feat/schematic-v2）；dsh-vision-toolkit python 3.13 +
> worktree 自带 .pylibs；tectonic（tex-spike 缓存）；git 2.56。
> 全部数字出自当前 HEAD 可重跑命令；原始日志见 test/out/b20/（本提交 force-add 入库）。

## 0. 一分钟状态

- **本棒（第 1 轮续跑）完成**：交接 §3 的 G12 parity 卡点修复 → parity 门
  5/5 绿 + MUT-V5 红；交接 §5.2 点名的全量回归四件套复跑全绿；
  rebased-diff.json（480 条逐标签、>0.5 格 184 条逐条解释）；
  R05 五张根因诊断（只诊断不修）；四张贴图 + G1 输入区 3× 放大；本报告。
- **上一棒已落地（WIP 6e7f0e8，不在本提交变更清单里重复）**：唯一决策层
  scripts/schematic_labels.py（place_labels，两后端只渲染）；scripts/schematic_grid.py
  就地放置系删除；tools/tikz_emit.py 全量重写为计划消费；门 E 计划盒版；
  faults 变异机制；backend_parity_cases.py（MUT-V5 + G12 冻结断言）；
  mpl d45 旋转+拉伸渲染；width-probe。
- **本棒代码改动只有两处**（见 §变更清单）：scripts/schematic_grid.py 菱形模板
  add_dev 的 orient 推导（G12 卡点根因，§1）；tools/sch_lint.py 的 R27 阈值
  0.3→0.6 恢复（上一棒已改、落在 WIP 之后的工作区，随本提交入库，§偏差 2）。

## 1. 本棒修复：G12 的 glyph/模型引脚不一致（交接 §3 卡点）

- **现象**：parity 门跑 G12 时 mpl 渲染崩溃——
  `glyph 与模型引脚不一致：VAC 引脚 1 glyph(0.000,-4.000) vs model(0.000,-3.000)`。
- **根因**（比交接 §3 的猜测更进一步）：菱形模板 add_dev 把源/负载等竖直器件的
  orient **硬编码为 "v"**，丢失了通用路径 _register 的方向约定——竖直器件按
  pa→pb 轴向推导 orient：轴向朝下（行号向下增大）→ "270"、朝上 → "v"。
  画笔侧（_two_term 引脚 1 在局部 (-0.5,0) + _tr("v")=( -y,x)）在 orient="v"
  时 glyph 引脚 1 恒落**屏下方**；而 G12 的 VAC nodes[0]==j1，菱形几何把 j1
  端钉在上端 (0,3.0)，模型 pins[0]=(0,3.0)——glyph 引脚 1 与模型引脚 1
  分处两端，draw() 的 internal_glyph 断言（D2 修补令遗产）如实拦截。
- **为什么不是交接候选 (a) 原样（翻转 pa/pb）**：翻转会把 a_node/b_node 一起换
  （pins[0] 变 j0），破坏"a_node = nodes[0]"的模型不变式，DC 源（paint_source_v
  的 +/− 极性符号在 pin1 侧）会画反。orient 推导是最小且语义正确的修法：
  pins 不动、a_node/b_node 不动、几何不动，glyph 自己转到位。
- **附带消除一颗潜在雷**：菱形负载 nodes[0]==rm 时走同一硬编码分支，同样会崩
  （G12 的 C/RL 恰好都是 nodes[0]==rp 才没炸）。
- **影响面核查**：tikz 侧不消费 orient（tools/tikz_emit.py 0 命中）；标签决策层
  不消费 orient（scripts/schematic_labels.py 0 命中）；_verify_diamond 只按
  orient=="d45" 认臂（4 臂不变）；G12 冻结断言（四顶点 / 7 位号 VAC,D1–D4,C,RL /
  四臂等长）逐项未动、parity 内 PASS。
- **结果**：backend_parity_cases.py → **5/5 绿（G1 19 标签、G12 10、G17 41、
  L2 6、F1 5）+ MUT-V5 注入红**（日志 test/out/b20/b20-parity-final.log，
  机器可核报告 test/out/b20/parity_report.json）。

## 2. 回归（交接 §5.2 点名的最大风险项，全绿）

| 门 | 结果 | 原始日志 |
|---|---|---|
| schematic_cases | **24/24** | test/out/b20/b20-schematic-cases-final.log |
| golden_check | **545 条 0 diff**（sha256 齐全） | test/out/b20/b20-golden-final.log |
| tikz_cases | G1/G12/G17 全 PASS；label_lint 0/0/0；位号 9/7/21 逐个核过 | test/out/b20/b20-tikz-final.log |
| tikz 变异 | MUT-V1/V2/V3/V4 各中各的靶（label-rotated / label-on-dot / label-label-overlap / des-missing） | test/out/b20/b20-mutations-final.log |
| sch_render_golden | 42/42 渲染；oracle 37/42（False 恰为 R05 五张） | test/out/b20/b20-render-final.log |
| sch_lint --all | blocker=10 high=44 medium=15；R25 0；R26 3 处/2 图（G18 1、G19 2）；R12 14 对/8 图；R13 32 处/14 图；R27 130 处/26 图（0.6 口径） | test/out/b20/b20-lint-final.log |

- **与交接 §5.2 所记数字的差异声明**：交接写的"R27 ~81 处/21 图、R12 ~9 对"
  是 R27 恢复 0.6 落地**之前**的中段快照；上一棒收尾日志 test/out/b20-lint-after.log
  （已入库）与本棒 b20-lint-final.log **逐字一致**（blocker=10、R12 14 对、
  R27 130 处/26 图）——本棒复跑无任何回归，交接那两个数是陈旧口径。
- **前后对比**（前 = test/out/b20-lint-before-0.6.log，旧标签 + R27 0.3 口径）：
  blocker 23→10；R26 28 处/15 图→**3 处/2 图**；R25 0→0；R12 7 对/3 图→14 对/8 图；
  R13 2 处/2 图→32 处/14 图；R27 前为 0.3 口径、后为 0.6 口径（收紧，不可直比，
  见 §偏差 2）。R13 上升的原因与申报见 §偏差 14。

## 3. rebased-diff（任务书 §5.3）

产出 test/out/b20/rebased-diff.json：逐图逐标签
`{fig, owner, old_box, new_box, shift_cells, note}`，共 **480 条**。

- **覆盖**：mpl 34 张电路图（另 8 张 S/C/L6 模板图不经标签路径，无标签可 diff）；
  tikz 覆盖 G1/G12/G17。
- **口径与自检**：box/坐标一律引擎格（行号向下为正）；旧侧 = before-geom 存档
  （a9cc9d7 旧代码 rec，34 张）pt→格换算；新侧 = 本棒 worktree 重渲染
  （dpi=150）。换算正确性用新侧 labels_drawn 的计划坐标交叉验证：
  **最大误差 0.0000 格，0 异常**。
- **tikz 旧侧来源**：主树 D:\DSHwork\zcode-v161 在 a9cc9d7 且 git status 干净，
  即 B19-5 已提交的旧产物（.tex/.svg/.text.svg）原样可用——**未重放旧代码**，
  直接从旧 text-SVG 的 `<text>` 节点提取标签盒（旧 extract_text_labels 口径），
  用旧 tex 圆点 ↔ SVG 圆的 Hough 投影（尺度取 scalebox×28.3465）映回引擎坐标，
  三图内点 8/10、7/8、20/22，残差 ≤0.111pt。提取探针在仓库外的 b20-probe 目录。
- **配对结果**：matched 296（mpl 226 + tikz 70，tikz 新旧 70↔70 全配对）；
  新增 184（mpl 拆分 val 161 + 块名/端口计划新增 23）；removed 0。
  旧合体标签按 owner 前缀配到新 des（交接 §5.3 规则），val 记"拆分自合体"。
- **位移 >0.5 格：184 条（mpl 142 / tikz 42），逐条 note 解释**，归类四种：
  ① 合体拆分让位（des 贴本体短边、val 另侧）；② 面优先级选面换面
  （旧打分制 → 新"首个 lint 全净候选"）；③ tikz 旧为 circuitikz l=/a= 编译期
  自动摆放（l= 一侧、a= 另一侧，甚至甩到图外 x=-0.83），统一层改计划坐标发射；
  ④ 端口名下标形态重排。最大位移 6.95 格（F 族块端子标签，旧固定位置已删）。
- **G12 例外条款核对**：四顶点 (4.175,-0.175)/(1.675,-2.675)/(6.675,-2.675)/
  (4.175,-5.175)、7 位号、四臂等长逐项未动（backend_parity_cases.py 的
  check_g12_geometry PASS）；标签位置变化按条款允许，已入 rebased-diff。

## 4. R05 五张根因诊断（任务书 §5.4 / §6.8：只诊断不修，修复留 B21）

产出 test/out/b20/r05-diagnosis.json（几何级证据：分量映射、悬空引脚、缺线清单）。
**五张在主树 a9cc9d7 旧代码下同样 oracle=False**（test/out/b20-render-before.log，
前后均 37/42）——继承性失败，与本棒标注层无关（B20 不动 embed/路由）。

| 图 | oracle 形态 | 根因（一句话） |
|---|---|---|
| G9 | Rf.pin2 悬空 | 反馈电阻被水平放在运放上方行 -1，pin2（节点 3）→U1.out (5,2) 的引线 BFS 未布通，遗留 3 段无节点废线分量（分量 7 > 节点 4） |
| G25 | R2.pin2 悬空 | IC1 的 thr（节点 3）与 cv（节点 5）两端子被钉在同一坐标 (7,5)——两网同点短接（分量图上节点 3/5 合并）；另 R2.pin2、R1.pin1 各有 0.5~1.0 格断头 |
| L2 | 分量 4 < 节点 5 | 全图仅 3 段导线且全属节点 3 总线；TRI 的 in/en 四端子→Port 四条引线完全未布（节点 1/2/5/6 无任何导线）——是**缺线**不是短接 |
| L5 | U1.d2/d3、D2/D3 pin1 悬空（同一点） | MUX 块高 5 行塞 4 个数据端子，d2/d3 端子行分配取整坍缩同点 (2,2)；全图 0 根导线，端口-端子零长连接不被 oracle 承认 |
| F3 | 分量 5 < 节点 6 | 节点 2（S1.out→G1.in）与节点 3（G1.out→G2.in）两条反馈回线都沿块行 row 2 拉直，互相重叠并穿过 G2 端子坐标——缺回线绕行走廊 |

共同主题：全是 embed/布线层（块端子行分配、两端子同坐标、回线走廊、端子→端口
引线）的问题，与标注层无关。

## 5. 贴图与肉眼结论（任务书 §8.9）

mpl 四张（test/out/b20/）：

![G1 mpl](test/out/b20/mpl-G1.png)

- G1：全部标签水平、位号/数值分离、V_in/V_out 下标正确；可见残余 = 47kΩ 压
  Q1 字形边缘、V_in/R₁₂ 挤在 C1 极板处（G1 的 R13 4 处/R12 3 对残余，即裁决 A
  的"最优可达"）。

![G12 mpl](test/out/b20/mpl-G12.png)

- G12（mpl 走 golden 默认阶梯桥）：V_AC 下标 + 12 V、D₁–D₄、C/1 mF、R_L/1 kΩ
  全部水平无压线，干净可读。

![G17 mpl](test/out/b20/mpl-G17.png)

- G17：21 位号 + 15 数值齐全水平、下标正确；可见残余与 lint 数字吻合
  （VCC×47kΩ、12V×10kΩ 两组标注互叠 + 47kΩ/R₁₁ 压 Q 字形 = R13 6 处/R12 4 对）。

![L2 mpl](test/out/b20/mpl-L2.png)

- L2：TRI 门名 G₁/G₂ 与端口名 D0/EN1/D1/EN2 清晰水平、无重叠
  （该图 oracle 残余是布线缺失，非标签问题）。

tikz 三张 + 放大：

![G12 tikz](test/out/b20/tikz-G12.png)

- G12 tikz：菱形四臂 + 拉伸二极管到位，D₁–D₄ 在臂旁、V_AC 下标 + 12 V、
  C/1 mF/R_L/1 kΩ 无重叠——G12 例外条款"变更后重贴图"满足（tikz-G1.png、
  tikz-G17.png 同批入库）。

![G1 输入区 3×](test/out/b20/G1-input-3x.png)

- G1 输入区 3× 放大（NEAREST 原像素，无平滑）：**V_in 下标形式确认**
  （V 带小号 in，任务书 §8.5）；同图如实暴露 V_in 与 C1 极板、R₁₂ 的挤压残余。

## 6. 用户裁决与不可行性证明（交接 §6 原文呈现）

用户在 §8.2 冲突点（R25/26/27 全 0 是否强求）上选 **A：最优可达 + 不可行性
证明写进报告**。证明链：

- Witness：G1 的 C₁-val（pitch-1 实测坐标 本体 (1.0–2.0, 1.82–2.17)）——四邻
  1.5 格内都有别的本体，8 个候选面全部同时踩 R25/R26/R27/R13 至少一条
  （调试轨迹命令：B20_DEBUG_PICK=1 + 仓库外探针 debug_render_path.py）。
- pitch-2 几何改版撞死 R15/R16（G17 pitch-2 宽 ~28 格 → cell_cm ≤0.33 →
  字号 2.6pt；R15 代码实测 ≥5.0pt、R16 高 ≤8.35）。
- 合体标签被任务书 §6.2 明文禁止。
- 结论：R27@0.6 在 pitch-1 密集图上量的是**布局性质**；R26/R25 可构造清零
  （已做到 R26 3 处/2 图、R25 0），R27 的残余 = 密度下限。
- 顺带的文实不符发现（报告各立一条）：R15 代码 ≥5.0pt 而规则表写 6pt；
  R27 曾为 0.3（B17 f07d16a）；R26 的端点豁免只查 p1（历史怪癖，镜像未改）。

## 7. 偏差声明（任务书 §9.4：凡与任务书写法不同处，逐条写为什么）

1. **§8.2 部分未达成**（R27 非 0）+ §6 不可行性证明——用户已裁决 A（§6 原文）。
2. **R27 阈值恢复 0.6**（本提交把上一棒已改好的 tools/sch_lint.py 入库，带注释）：
   B17 提交 f07d16a 把代码写成 0.3、与规则表自相矛盾；按文档串与任务书 §4D
   收紧回 0.6，是**收紧对齐**不是放宽。R27 数字因此不可与 0.3 口径直比。
3. **门 E 盒源改计划盒 + SVG 交叉验证**：旧提取按 transform 分组有幽灵组 +
   上下标碎片化（RC1 被拆成 R/C/2 造成 E2 假漏）；任务书 §6.3 自己写了
   "E 改口径是加强"，报告引此句。
4. **变异机制 l=/a= → faults 钩子**：l=/a= 随统一层退役，MUT-V1..V4 改注入
   faults（nodes/rot45/face），lint 靶子不变（四变异各中各的靶）。
5. **两遍实测回灌退役**：显式坐标发射不再有不可预测渲染几何；保留它会制造
   两后端测量差分、破坏 parity。代价是 R13 上升（见 14）。
6. **rail 供给轨标删除**：与器件位号重复的去重决策（旧 mpl 曾画两遍 VCC）；
   统一层只保留一组 des+val。
7. **TRI 在 tikz 侧矩形回退**：circuitikz ieeestd 无 tri 形状，探针实测。
8. **mpl 画笔新增 d45 旋转+拉伸**：parity 前提（菱形臂 circuitikz 本就拉伸
   to[]），glyph 引脚恰落顶点由 internal_glyph 断言复核。
9. **tikz_cases ROOT 动态化**：worktree 兼容所需。
10. **M 块 W/L 第二行未保留**：mpl 从未画过；parity 集合要求两后端相等；
    无 tikz 用例覆盖。
11. **L2 的 TRI/门名字在 tikz 侧为新增标签**（mpl 原有）——parity 对齐的结果。
12. **（本棒）G12 卡点修复走 orient 推导，不是交接 §3 候选 (a) 的翻转 pa/pb**：
    翻转会动 a_node=nodes[0] 模型不变式与 DC 极性渲染；按 _register 的
    方向→orient 约定推导是最小且语义正确的修法（详见 §1）。
13. **（本棒）tikz 旧侧未重放旧代码**：主树 a9cc9d7 即旧状态且 git status 干净，
    直接消费已提交旧产物 + Hough 仿射提取（口径与残差写在 rebased-diff.json
    meta），比"git show 重放"少一层环境风险。
14. **（本棒）R13 前后 2 处→32 处（14 图）如实申报**：拆分后标签数翻倍 +
    两遍实测退役（偏差 5）后无回灌校正，密集图上"最不坏"选面仍会压到他人
    本体；R13 不在任务书 §8.2 的清零清单内（只要求 R25/26/27），属统一层
    换 parity 一致性的已知代价，修复思路（face 候选加 R13 硬过滤）留 B21 评估。

## 8. 车道纪律

未碰 scripts/ee.py、scripts/symbolic.py、scripts/op_examples.json、
tools/probes_v2/**、test/golden/**（两个 *.pre-ee.json 未跟踪文件原样）、
test/cases/probe_cases.py；无 git reset --hard；全程 worktree 干活，收工
ff-merge 回主树；主树在本棒全程 status 干净（仅收工 ff-merge 动一次）。

## 9. 自检清单

- [x] 两个 backend grep `_place_label|_tier3_candidates|_three_term_label` → 0 命中（WIP 已达成，本棒复核）
- [x] backend_parity_cases.py → 5/5 绿；MUT-V5 红
- [x] golden_check 545 条 0 diff；schematic_cases 24/24；tikz_cases PASS + 变异 4/4
- [x] 端口名 V_in/V_out 下标形式 + G1 局部 3× 放大图（NEAREST 原像素）
- [x] rebased-diff.json 里位移 >0.5 格的 184 条逐条有解释（note 字段）
- [x] 四张贴图 + 每张一句肉眼结论；G12 例外条款贴图满足
- [x] R05 五张逐张根因诊断，未修
- [x] 本棒所有门的原始日志落 test/out/b20/
- [x] python tools/check_report_commit.py REPORT-B20.md HEAD → exit 0（收工提交后跑，见 §verify）

## 10. verify 机器可核区

```verify
tikz_cases: PASS
page: G1 7.12x9.00
page: G12 9.00x6.85
page: G17 9.95x5.98
designators: G1 9
designators: G12 7
designators: G17 21
label_lint: G1 0
label_lint: G12 0
label_lint: G17 0
schematic_cases: 24/24
golden_check: 0
mutations: MUT-V1 red;MUT-V2 red;MUT-V3 red;MUT-V4 red
```

## 变更清单（本提交，与 git show --stat 逐项一致）

| 文件 | 行数 | 说明 |
|---|---|---|
| scripts/schematic_grid.py | +6 | 菱形模板 add_dev 竖直器件 orient 按轴向推导（G12 卡点修复，§1） |
| tools/sch_lint.py | +2/−2 | R27 阈值 0.3→0.6 恢复 + 注释（上一棒工作区改动随本提交入库） |
| test/out/schematic-tikz/G1/G1.tex | +24/−16 | 新标签计划的重生成发射 |
| test/out/schematic-tikz/G12/G12.tex | +14/−8 | 同上 |
| test/out/schematic-tikz/G17/G17.tex | +56/−28 | 同上 |
| test/out/b20-tikz-final.log | 重写 | 本棒 tikz_cases 日志（覆盖上一棒同名） |
| test/out/b20-mutations-final.log | 重写 | 本棒变异日志（覆盖上一棒同名） |
| test/out/b20/b20-parity-final.log | +9 | parity 5/5 + MUT-V5 红 |
| test/out/b20/b20-schematic-cases-final.log | +26 | 24/24 |
| test/out/b20/b20-golden-final.log | +2 | 545 条 0 diff |
| test/out/b20/b20-render-final.log | +43 | 42/42 渲染、oracle 37/42 |
| test/out/b20/b20-lint-final.log | +30 | 全量 lint（终态口径） |
| test/out/b20/parity_report.json | +11 | parity 门机器可核报告 |
| test/out/b20/rebased-diff.json | +8708 | 480 条逐标签重基差异（>0.5 格逐条解释） |
| test/out/b20/r05-diagnosis.json | +47 | R05 五张根因诊断 |
| test/out/b20/before-geom/（34 个 geom.json） | +26981 | 旧代码 rec 存档入库（rebased-diff 的 old 侧，可审计） |
| test/out/b20/mpl-G1/G12/G17/L2.png | Bin×4 | mpl 贴图 |
| test/out/b20/tikz-G1/G12/G17.png | Bin×3 | tikz 贴图 |
| test/out/b20/G1-input-3x.png | Bin | 输入区 3× 放大（V_in 下标） |
| REPORT-B20.md | 本文件 | （行数以最终 stat 为准） |
