# v1.8.1 收口报告（文档诚信 + mpl legacy 收口 + G19 量化 + 收尾卫生 + 盲区登记）

[自检] HEAD=80ea1496606fb334502151f7e53091deba8fc098 时间=2026-11-18 12:20（本报告单独提交在其后）

| # | 自检项 | 结果 | 说明 |
|---|---|---|---|
| B1 | 干净舱 run_all | **PASS** | 53/53 通过、0 跳过、0 失败；工作树 5.8 分钟 / 干净舱 6.3 分钟 |
| B2 | 先红后绿 | **PASS** | v1.8.0 台账 45 吻合/4 GAP → 48 吻合/0 GAP；4 个变异逐个精确变红 |
| B3 | 变异对应表 | **PASS** | 4 条新断言 ↔ 4 个变异（见 §1.3） |
| B4 | 报告↔提交一致 | **PASS** | check_report_commit（文件覆盖 / 改动属实 / 数字可复现） |
| B5 | 无绝对路径 | **PASS** | check_abs_paths：0 命中（三个禁词） |
| B6 | 证据齐全 | **PASS** | 日志目录 test/out/v181-logs/（运行产物，未入库） |

门禁：run_all **53/53**；golden **545 条 0 diff**；science_oracle **23 PASS / 0 FAIL / 2 N/A**；
w1_smoke **48 吻合 / 0 不符 / 0 GAP**；六类专项 **14/14**；stiffness **13/13**；
渲染+预言机 **42/42 + 42/42**；几何门 **32 OK / 2 XX / 8 N/A**（与 v1.8.0 逐张同值，零回退，见 §4）。

---

## 0. 先说三件“数字不对”的事

本轮最重要的产出不是改了哪些文件，而是把**三处对外数字**核对到可复现：

1. **“4 项能力缺口”是假的**：4 条里有 3 条是真实可算的量，第 4 条（阶梯轴两段几何）根本不是数量。
   更正后台账是 **48 项数值吻合 / 0 GAP**，不是任务书写的 49。
   49 = 45 + 4 个 gap 的算术，但其中 1 个 gap 不是数值断言（详见 §1.1）。
2. **“几何门 33 OK / 1 XX”不成立**：在 tag v1.8.0 的干净副本上复跑 34 张，实测
   **32 OK / 2 XX**（G19 + G25）。本轮未改生成/判据代码，v1.8.1 与 v1.8.0 逐张同值，
   属**零回退**，陈旧的是文档数字（新缺陷 D4）。
3. **“读题 40/40”有适用边界**：只覆盖 5 张自造图、40 个关键量；真实教材扫描件、
   真手写从未验证；而且原始转写未入库，当前仓库无法离线复算（新缺口 D5，见 §6）。

---

## 1. T1：十真题台账对齐（P0）

### 1.1 做了什么

- real-03：spec 补 `G`（80 GPa，按 units.stress=MPa 传 80000）与 `stations`，
  并用 `segments[].section` 按段给出 d₁=40mm / d₂=20mm；新增断言
  `deformation.at.2.phi = 9.947184e-3 rad`。
- real-04：spec 补 `section.E`（200 GPa，按 MPa 传 200000）；新增断言
  `deformation.v_min` 取绝对值 = 0.012 m。
- real-08：新增断言 `data.char_impedance_ohm = 100 Ω`。
- 原来的 4 条 `gaps`：3 条转为数值断言；“阶梯轴几何”改为 `note`，
  因为它是建模说明而不是一个可对账的数。**所有 hand 手算值一字未改。**

### 1.2 先红后绿（日志 test/out/v181-logs/T1-mutations.log、T1-baseline-v180.log、T1-green.log）

- 红：用 v1.8.0 的 manifest 在当前内核上跑 → `45 吻合并 4 GAP`，53 行。
- 绿：改后的 manifest → `48 吻合 / 0 不符 / 0 GAP`，52 行。
- 缺少 `section.E` 时变形层如实返回 `available=false`，断言读到 `undefined` → ✗（不是静默 0）。

### 1.3 变异对应表（每条新断言配一个能红它的变异）

| 变异 | 改法 | 结果 |
|---|---|---|
| MUT-T1-a | real-04 删 `section.E` | 仅 `v_自由端=—✗`，其余 4 项全绿 |
| MUT-T1-b | real-04 手算 0.012 → 0.018 | 仅 `v_自由端` ✗ |
| MUT-T1-c | real-03 手算 9.947184e-3 → 0.011 | 仅 `φ_C/A` ✗ |
| MUT-T1-d | real-08 手算 100 → 120 | 仅 `Z₀` ✗ |

四个变异各自只打红目标项，说明断言是“活”的，不是靠 `accept_mismatch` 放过的。

### 1.4 为什么不是 49

任务书把 4 条 gap 当成 4 个数值项。实际第 2 条是“阶梯轴两段几何本身”，
没有可对账的标量；把它硬凑成一条断言只能复制已有数值。按“指标跟随数据”，
本报告只认 **48**。这是任务书口径问题（D6），不是少做。

---

## 2. T2：文档更正（P0）

- README 已知问题第 3 条：删掉“4 项未输出”的错误叙述，改为 48/0/0，并写明这些能力
  自 v1.7.9（Z1 刚度层）起已具备、v1.8.0 登记属文档未更新；同时解释 48 的构成。
- README 已知问题第 1 条：mpl 明确为 legacy（只保证拓扑/符号，不保证排版）。
- CHANGELOG：新增 [1.8.1] 段，明确写“**没有任何内核算法改动，属文档/台账缺陷修复，不是新功能**”。
- 验收 grep：“4 项未输出”“能力缺口”在 README 中 0 命中。

---

## 3. T3：mpl 兼容通道收口（P1，选方案 B）

### 3.1 落地内容

- tools/sch_lint.py：`R12` 由 `high` 降为 `info`；`R13/R26/R27` 早已是 `info`。
  **只动这四条排版判据，其它判据的阈值与严重度未动。**
- test/cases/tikz_geom_cases.py：在 `scan_all` 文档串里写明口径边界——
  本门量的是 circuitikz 主通道（lover/lborder/lwire/lglyph/lpair，阈值不变）；
  `sch_lint` 的 R12/R13/R26/R27 是 **mpl 通道**的旧排版存量。
- README 已写清 mpl 只保证拓扑/符号。

### 3.2 实测（日志 test/out/v181-logs/T3-mpl-lint.log）

用 `backend="mpl"` 渲染 42 张（34 原理图 + 8 模板）后逐张 lint：

| 判据 | 失败图数 | 最终严重度 |
|---|---|---|
| R12 标注重叠 | 2（G13 2 对、G18 3 对） | info |
| R13 标注压本体 | 0 | info |
| R26 标注压导线 | 18 | info |
| R27 标注归属歧义 | 23 | info |

blocker/high 不因这四条增加。另有 42 张 circuitikz 主通道零回退（§4）。

### 3.3 顺带修的真缺陷 D3

`sch_lint` 对当前产物整批崩溃：`bodies` 是 rect 数组与 dict 混排，旧代码对数组调 `.get`
→ `AttributeError`（G1 起就死）。现按形状归一（数组补唯一合成 owner，dict 原样），
判据阈值未动。修复后能跑完 42 张；但注意该工具量的是 **mpl v2 几何**，
对 circuitikz 稀疏几何跑出来的 H1 计数不代表可读性——T3 的证据一律用 mpl 渲染。

---

## 4. T4：G19 长宽比 1.623（P2，量化后维持例外）

- 实测页面 **9.951 cm × 6.131 cm**，比例 **1.6228**（PNG 2351×1449，probe 1.6225）。
- 达标缺口：高 +0.088 cm（+1.44%）或宽 −0.141 cm（−1.42%）。
- 折叠输入级（x=0~2 两格 ≈1.398 cm）预估落点 **1.25~1.39**，是过校正；
  需动共用布局内核 + 42 张重渲染 + 8 张白名单基线重定，工作量 2–3 天，收益 1.4% 视觉差。
- 加纵向留白可把数字压到 1.60，但图元仍是 22×7 的横向条带，属“用留白骗比例”，不采用。
- **1.6 门槛一个字未改，也未加白名单。** 详细量化见 docs/g19-aspect.md。
- 同时更正：1.6 不是自动门，门 D 实际只查长边 ≤10/14 cm、短边 ≥5 cm、空白带 ≤15%。

### 4.1 几何门口径更正（新缺陷 D4）

tag v1.8.0 干净副本复跑 34 张：**32 OK / 2 XX**（G19：lover=1、glyph=4；
G25：R1 的 `10 kΩ` 压在 x=5.5 的 VCC 立线上）。v1.8.1 同环境逐张同值 → 零回退。
文档旧写的 33/1 不成立，已登记进本报告本节与 docs/g19-aspect.md §4。
（本轮不修 G25：属标注引擎排版，改动面 42 张，不在“只做剩下缺陷”的授权内。）

---

## 5. T5：收尾卫生（P2）

- docs/schematic-erc.md、docs/schematic-symbols.md、docs/强化任务约束.md：
  本机绝对路径出处注记清零；验收 grep（docs/ + README）**0 命中**。
- package.json → 1.8.1；README 工具数实测 16，与 index.js 注册数一致；
  已知问题编号 1/2/3 与 CHANGELOG 对齐。
- git status 收工干净（只含受控改动；test/out、__pycache__ 未入库）。

---

## 6. T6：读题覆盖度（P3，只出报告）

docs/reading-coverage.md 如实登记：

- 已验证：5 张自造图（4 印刷 + 1 合成手写风格）× 40 个关键量，真实视觉引擎 40/40、静默错 0；
  退化链为透视 1–4%、旋转 ±1.5°、模糊 0.5–1.0、JPEG q=76。
- 另 3 张“斜拍”（G1/G12/G17）只验“JPEG 可回读 + 渲染确定性 sha 相同”，
  **不调用视觉模型、不计转写准确率**，不能算斜拍读题已验证。
- 未验证：真实教材扫描件、真手写、低分辨率手机照、复杂批注遮挡、不规则多栏、手写公式。
- 新缺口 D5：`--skip-run` 依赖的原始转写未入库，干净 clone 上无法离线复算 40/40，
  只能重新调一次视觉模型（已实测会 FileNotFoundError，日志 T6-accuracy.log）。
- 未改任何阈值或测试。

---

## 7. 门禁实测

| 门 | 结果 | 依据 |
|---|---|---|
| run_all（工作树） | 53 通过 / 0 跳过 / 0 失败，5.8 分钟 | gate-run_all.log |
| run_all（干净舱） | 53 通过 / 0 跳过 / 0 失败，6.3 分钟 | gate-clean-run_all.log |
| golden_check | 545 条，0 diff | gate-math.log |
| science_oracle | 23 PASS / 0 FAIL / 2 N/A | gate-science.log |
| w1_smoke | 48 吻合 / 0 不符 / 0 GAP（52 行） | T1-green.log |
| problem_six_categories | 14/14 | gate-six.log |
| stiffness_cases | 13/13 | gate-math.log |
| sch_render_golden --gate | 渲染 42/42、预言机 42/42 | gate-run_all.log |
| tikz_geom_cases | 32 OK / 2 XX / 8 N/A（v1.8.0 同值） | T3-geom-gate.log |
| check_abs_paths | 0 命中 | B5-abs-paths.log |

干净舱 = `git archive fix/v181` 解到 test/out/v181-clean 后独立跑 run_all，
不依赖工作树的 test/out。

---

## 8. 本轮登记的缺陷

| # | 缺陷 | 状态 |
|---|---|---|
| D3 | sch_lint 对 bodies 混排崩溃，整批 lint 跑不了 | **已修**（形状归一，判据未动） |
| D4 | 文档长期写“几何门 33 OK / 1 XX”，实际 32/2（G19 + G25） | 登记，未改判据/未加白名单 |
| D5 | 读题原始转写未入库，40/40 无法离线复算 | 登记在 docs/reading-coverage.md |
| D6 | 任务书把 4 条 gap 当 4 个数值项（49 不可达） | 登记，按 48 交付并说明 |

未动（按裁决保留）：G 项 run_all 4 分钟优化留给 v1.8.2；symbolic eval / vendor SSRF 安全债不动。

---

## 9. 交付

- 分支 fix/v181，按任务拆分提交：T1 → T2 → T3 → T4 → T5 → T6（各自独立 commit）。
- tag v1.8.1（annotated）。
- bundle：D:/DSHwork/zcode-v161-v181.bundle（git bundle create --all）。
- 部署副本的 fetch + reset 由 lead 执行，本棒未触碰。

---

```verify
geom_cases: PASS
schematic_cases: 24/24
golden_check: 0
page: G1 6.60 x 9.00
page: G12 9.00 x 6.85
page: G17 9.95 x 6.29
designators: G1 9
designators: G12 7
designators: G17 21
label_lint: G1 0
label_lint: G12 0
label_lint: G17 0
oracle_mutations: MUT-O1 red; MUT-O2 red
```
