# v1.10.0 交付报告（fix/v1100）

> 口径：先自检、后叙述。**自检表里没有 FAIL 行**；有意不做的事项单列在 §6
> （打 tag / 部署 / push —— 按用户指示不做，不是失败）。
> 复现环境与命令见 §5。

## 0. 自检表

| № | 项 | 判定 | 证据（本轮实测） |
|---|---|---|---|
| 1 | 全量门 `test/run_all.py` | **PASS** | **65/65 通过、0 跳过、0 失败、8.4 min**（门 ≤10 min） |
| 2 | `golden_check`（数值快照） | **PASS** | 基准 545 条 / 语料 545 条，**0 diff**，非法哈希 0 |
| 3 | `sch_render_golden --gate` | **PASS** | 渲染 42/42、预言机 42/42，GATE PASS |
| 4 | 十真题 W1 对账 | **PASS** | **✓ 吻合 48 / 模型差异 4 / ✗ 不符 0**（`test/out/w1b/report.md`） |
| 5 | 数字门几何 `digital_gate_cases` | **PASS** | 167 checks / 0 failures（含 D10 与双皮肤） |
| 6 | 数字逻辑 `digital_logic_cases` | **PASS** | 103 checks / 0 failures（E1–E7 + 变异 7） |
| 7 | 数字通路 `digital_pipeline_cases` | **PASS** | 36 checks / 0 failures |
| 8 | `electrical_cases`（模拟+数字+契约） | **PASS** | 金标准 0 违规、反例全检出、总线/框图不误报 |
| 9 | `netlist_erc_cases` / `electrical_schema_cases` | **PASS** | 均 exit=0（已在 run_all 注册，D5 关闭） |
| 10 | T9 解题层规则 | **PASS** | 5 类规则；8 类注入**全抓**、0 误报（`reasoning_cases`） |
| 11 | T6 五内核整题流水线 | **PASS** | `kernel_exams_cases` **29 checks / 0 failures** |
| 12 | T7 退化读题 36 张 | **PASS** | 三栏：读对 0 / 拒读 36 / **读错 0**（离线路径） |
| 13 | D9 mpl 真穿字 | **PASS** | G4 `Vin2`、G19 `R1a` R26 0.0pt → 无 <2pt 命中；R12/R13 无新增 |
| 14 | D10 跨图 cell | **PASS** | 2 门 vs 5 门墨迹 cell **1.400 vs 1.400/1.400/1.400（比 1.00）** |
| 15 | D11 docs 绝对路径 | **PASS** | `docs/scripts/test/tools` 内 `D:\DSHwork` 计数 **0** |
| 16 | T2 性能 | **PASS** | 冷/热单图 **0.67 / 0.67 s**；run_all 8.4 min |
| 17 | T3 调用成本 | **PASS** | 36 行：default 16935 B → brief 13342 B（**-21.2%**），data 逐字段相等 |
| 18 | `package.json` / CHANGELOG | **PASS** | 版本 1.10.0；CHANGELOG 增 [1.10.0] 段 |

## 1. 十三项缺陷 → 十五项（D1–D15）

| № | 缺陷 | 处置 | 状态 |
|---|---|---|---|
| D1 | 模拟 ERC 未接产品 | 两通道统一 `electrical` 出口（T1-A 起同一条链） | ✅ |
| D2 | 42 张误报 11/34 | 开放端口/总线/框图豁免；金标准 error=0 warning=0 | ✅ |
| D3 | ERC 无 severity | error/warning/info 分级 + 契约字段 | ✅ |
| D4 | 数字 E1–E7 只在测试层 | `schematic_tikz.render()` 产出 `digital_findings`，`main()` 并入 | ✅ |
| D5 | `netlist_erc_cases` 未注册 | 已注册（run_all 65 项含它） | ✅ |
| D6 | 性能未达标 | 冷/热 0.67/0.67 s，run_all 8.4 min | ✅ |
| D7 | 调用成本未做 | brief 模式 + cost_report 6×5 对账 | ✅ |
| D8 | 脏测试 `02_single` | 判为"符号本体误判短接"，加 oracle 守卫；42/42 + MUT-O2 无回归 | ✅ |
| D9 | mpl 2 处真穿字 | 墨迹后置推离 + mpl 专用稠密字宽 0.19；R26 清零 | ✅ |
| D10 | 跨图字号差 3 倍 | 数字图墨迹定尺 1.4cm/格；2 门 vs 5 门比 **1.00** | ✅ |
| D11 | docs 绝对路径 64 处 | 计数 **0** | ✅ |
| **D12** | 五内核无整题流水线 | `kernel_exams_cases.py`（29 项） | ✅ |
| **D13** | 读题语料只有自造图 | 36 张退化语料 + GT + 三栏计分 | ✅ |
| **D14** | IEC 矩形门 + 两通道 electrical 未统一 | ANSI 异形门 + `gate_style="iec"` 双皮肤；schema 统一 | ✅ |
| **D15** | 规则只查"连得对" | 五类解题层规则，8 类注入全抓 | ✅ |

## 2. 本棒新增/修复细节

### 2.1 T5-D10：数字图墨迹定尺（跨图一致）

- 根因：数字图一律 9cm 出图——2 门被放大、5 门被压密，墨迹 cell 相差 3.4×。
- 做法：`compile_tex(..., ink_scale=1.4)`——scalebox 直接锁 1.4cm/格，页面随
  内容伸缩，**不补 5cm 短边白边**（白边会把留白算成格，反而失真）；窄图
  （单门 NOT）按 900px 栅格下限抬 scale。
- 实测（ansi）：HA/FA/VOTER/NAND_HA 墨迹 cell 全 **1.400**；NOT 1.625（900px 下限）。
  2 门 vs 5 门比 **1.00**（原 3.4）；page 口径 cell 2.185/1.353/1.442/1.394 → 1.62。
- 产品返回体新增 `ink_cell_cm`（=1cm/格×scalebox）与 `size_cm_auto`；数字图忽略
  `size_cm`，warning 如实说明实际页面尺寸。
- 已知取舍：5 门图页长 12–14.4cm（内容宽度决定），模拟图 9/10/14cm 政策不动。

### 2.2 T5-D9：mpl 两处真穿字

- 根因：稠密 8pt 名义盒比渲染墨迹窄 19%–44%（G19 `R1a` 7.48→10.8pt）。
- 做法（**只在 `backend="mpl"` 生效**）：
  1. `place_labels(dense_char_w=0.19)` 校准稠密字宽；
  2. `schematic_grid.draw` 渲染后按墨迹框把离线 <2pt 的标签推开（不改 plan，
     `backend_parity` 5/5）。
- 结果：mpl 全 42 张 **R26=0**；R12 仅 G18 原有 2 对；R13=0。
  `tikz_geom_cases` 的 G20 保持绿（tikz 字宽仍 0.15，G4/G11 detach=1 与基线相同）。
- 回归：`schematic_cases` 28 项（原 24 + D9 4 项）全绿。

### 2.3 T6：五内核真题整题流水线

`test/cases/kernel_exams_cases.py`，每题"求解 → 手算对账 → 题解卡 → 图入参"：

| 题 | 内核 op | 内核值 | 手算 |
|---|---|---|---|
| 11 comm | entropy + shannon | 0.531004406 / 6.658211483 Mbit/s | 0.531004 / 6.6582 |
| 12 rf | microstrip + transmission_line | 53.979053 / 3.360245 / 0.298878 / 1.852570 / 10.4901 dB | 53.9791 / 3.3602 / 0.29888 / 1.8526 / 10.49 |
| 13 mcu | uart_baud + timer_config | 51 / 9615.384615 / +0.160256% / 999 | 51 / 9615.3846 / +0.16026% / 999 |
| 14 dsp | dft | Re[10,−2,−2,−2]、Im[0,2,0,−2]、Parseval 0 | 同 |
| 15 em | dipole_radiation | 0.0790115 Ω / 1.7609 dBi | 0.078957 Ω / 1.7609 dBi |

`docs/kernel-exam-gaps.md` §5 记录了参数复核：§2/§3 的两处 GAP 是早先对账
**参数抄错**（16 MHz vs 8 MHz；0.1λ vs 0.01λ），内核无错；新增 GAP-3（η0
常数口径差 6.9e-4，测试按 1e-3 相对容差）。原文与手算数字未改。

### 2.4 T7：退化读题语料

- `test/fixtures/reading_degraded/`：36 张（D1 扫描 / D2 拍照 / D3 手写 /
  D4 批注 × G1/G2/G3/G12/G17/G22/G25/L2/F3），生成器 `make_corpus.py`，
  GT 为 spec 原文 + 期望字段。**GT 先 commit（66d074b），读题产物后生成**，
  测试用 `git log --format=%ct` 断言无倒序。
- 判分：`reading_degraded_cases.py` 三栏（读对/拒读/读错）。本轮为**离线
  路径**（测试主动屏蔽视觉 key，保证确定性）：**读对 0 / 拒读 36 / 读错 0**，
  预处理 36/36 成功。真实转写能力仍由 `read_accuracy_cases.py`（需 key）覆盖。
- 如实说明：离线拒读是"拒绝作答"，不是"读对"；本报告不把它写成读对。

### 2.5 T9 / T1-A / T8（此前提交，本轮回归确认）

- T9：bias-state / answer-consistency / unit-magnitude / undetermined /
  cross-method；8 类注入（符号反、漏乘 β、忽略 λ、饱和判错、单位错、级数错、
  漏耦合电容、多算一级）全抓，`hint` 含期望值/实际值/差值。
- T1-A/T8：数字 E1–E7 接入产品；ANSI 异形门 + IEC 双皮肤；两通道
  `electrical` 统一 schema。

## 3. 回归门（本轮实测）

| 门 | 结果 |
|---|---|
| run_all | 65/65，0 跳过，0 失败，8.4 min |
| golden_check | 545/545，0 diff |
| sch_render_golden --gate | render 42/42 + oracle 42/42 |
| ten problems（W1） | 48 吻合 / 4 模型差异 / 0 ✗ |
| digital_gate / logic / pipeline | 167 / 103 / 36 checks，全 0 失败 |
| kernel_exams | 29 checks，0 失败 |
| reading_degraded | 7 checks，0 失败（读错 0） |
| schematic_cases | 28 checks，0 失败 |
| backend_parity | 5/5 有效图 + MUT-V5 红 |
| docs 绝对路径 | 0 |

## 4. 已知取舍与边界（没有藏）

1. **T7 离线口径**：本机有视觉 key 时，测试仍主动屏蔽 key 走拒读路径（确定性）；
   这是"拒读覆盖"，不是识别率。识别率需要 key + 网络，由 read_accuracy 覆盖。
2. **D10 页长**：5 门数字图页长随内容到 12–14.4cm（比原 9cm 大），换来全图族
   墨迹同尺；模拟图的 9/10/14cm 政策未动。NOT 因 900px 栅格下限墨迹 1.625
   （仍 ≤1.8 判定线）。
3. **D9 通道差异**：稠密字宽校准只属于 mpl；tikz 主通道仍 0.15（否则 G20 红）。
   `backend_parity` 比对的是同一 spec 下的 plan，不受影响（5/5）。
4. **em η0**：内核用 √(μ0/ε0)=376.730，教材 120π=376.991，Rr 差 6.9e-4；
   登记为 GAP-3（口径差），不当作错误。
5. **G18 R12 2 对 / R25/R27 存量**：属于 mpl 排版历史存量（info 级），本棒
   未新增、未删除、未放宽；D9 只清两处 blocker 级真穿字。

## 5. 复现

```powershell
$py="C:\Users\GGY10\.dsh\cache\dsh-vision-toolkit\python\0eaa22a0d1d0dd6d-0074ead2ac203430-py313-win32-x64\Scripts\python.exe"
$env:PYTHONPATH="D:\DSHwork\v1100-work\.pylibs;D:\DSHwork\v1100-work\scripts;D:\DSHwork\v1100-work\tools"
$env:PYTHONIOENCODING="utf-8"
& $py D:\DSHwork\v1100-work\test\run_all.py                 # 65/65
& $py D:\DSHwork\v1100-work\test\cases\kernel_exams_cases.py   # T6
& $py D:\DSHwork\v1100-work\test\cases\reading_degraded_cases.py  # T7
node D:\DSHwork\v1100-work\test\w1_smoke.mjs                # 48/4/0
```

## 6. 有意不做（按用户指示，不是 FAIL）

- **不打 tag `v1.10.0`**、**不部署 `bundles-src`**、**不 push 远端**；
- 只提交到本地分支 `fix/v1100`。

## 7. 提交清单（fix/v1100）

```
be2d892 wip(v1.10.0): 模拟 ERC 接进产品（D1/D2/D3/D5）+ 数字规则上移 scripts（D4 半成品）
4fc6720 wip(v1.10.0): T1-A 数字判据接产品 + T8 ANSI 异形门/双皮肤/统一 electrical schema
91bb242 wip(v1.10.0): T9 解题层规则（5 类，8/8 注入全抓）+ T4 电气用例进门禁 + 文档
94462f2 wip(v1.10.0): T3 调用成本（brief 模式 + cost_report 6x5 对账）
dff0d34 wip(v1.10.0): T5-D8 单器件图短接误判修复
cfc5890 wip(v1.10.0): T2 冷/热 0.67/0.67s + T6 数值对账与 2 处 GAP 登记
42288b7 wip(v1.10.0): T5-D10 数字图墨迹定尺 + compile_tex ink_scale 模式
e6031a8 wip(v1.10.0): T5-D9 mpl 两处真穿字清零
3779f31 wip(v1.10.0): T6 五内核真题整题流水线 + GAP 参数复核
66d074b test(fixtures): T7 退化读题语料 36 张 + GT（先于读题）
f7d580b wip(v1.10.0): T7 退化读题计分 + 进门禁
<本次>   wip(v1.10.0): 版本 1.10.0 + CHANGELOG + 交付报告
```
