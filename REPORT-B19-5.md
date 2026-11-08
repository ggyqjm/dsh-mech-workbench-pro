# REPORT-B19-5：三端器件位号 + 端口名 + 提交一致性门

> 任务书：`提示词-B19-5-三端位号与提交一致性.md`（仓库外交接件，207 行）。
> 基线 HEAD：`02ca241`（fix(b19-4) 恢复实现代码）。
> 收工提交 = 本报告所在的提交（提交前无法预知自身 sha，这是报告-提交的
> 自指边界；用 `git cat-file -e HEAD:REPORT-B19-5.md` 证明本报告就在 HEAD 里，
> sha 以 `git log -1` 与 bundle 校验为准）。
> 环境：Python 3.13.15（dsh-vision-toolkit）+ `PYTHONPATH=<repo>/.pylibs` +
> tectonic（tex-spike 缓存）；git 2.56。全部数字出自当前 HEAD 可重跑命令。

---

## 0. 结论

| 任务书要求 | 结果 |
|---|---|
| A2 三端器件位号发射（复用候选面打分） | ✅ G1/G17 的 Q1..Q3 全部可见、水平、不压本体/线/字 |
| A3 gate E 改逐元件核（比 A2 更重要） | ✅ 先红（G1 缺 Q1、G17 缺 Q1/Q2/Q3，已落盘）后绿（9/7/21 逐个核过） |
| B G1/G17 端口名 Vin/Vout（数据侧） | ✅ 走 `port_names`（不进 netlist，布局零扰动）；摆位改评分选面（见 §4） |
| C 提交-报告一致性门 | ✅ `tools/check_report_commit.py` 三查 + `--selftest`；`401bb0c` 反例红（5 项） |
| D 变异三连复跑 | ✅ 当前提交复验：pre-A2 三连红 + post-A2 四连红（新增 MUT-V4），各中各的 code |
| G12 几何冻结 | ✅ 与 `02ca241` 发射器逐字节一致（tex/png/svg 三件全等，见 §6.3） |
| mpl 42 张不碰 | ✅ `sch_lint --all` 计数与 B19-4 记录完全一致（23/30/3/0），R26 分布 15 张、R27 分布 18 张不变 |

出口标准逐条勾选见 §7。

---

## 1. 先红后绿：红基线（§2A3 的核心证据）

### 第一步：在 `02ca241` 上复现基线（未改任何代码）

```
== G1 ==  页面 7.89x9.00cm  E 标注: 绿（16 个标签） => PASS
== G12 == 页面 9.00x5.88cm  E 标注: 绿（10 个标签） => PASS
== G17 == 页面 9.95x5.58cm  E 标注: 绿（36 个标签） => PASS
== TOTAL: PASS ==
```

与任务书 §1 实测基线一致（G1 宽度 7.89 与任务书的 7.90 是同一测量值
7.895 的两种舍入，见 §8 偏差 2）。日志：`test/out/b19-5/baseline-02ca241.log`。

### 第二步：只换尺子（gate E 改逐元件核），发射端保持 `02ca241` 原样 → 必须红

```
G1  E2 位号: 期望 9 个，红 缺 ['Q1'] / 渲染缺 ['Q1']            => FAIL
G12 E2 位号: 期望 7 个，绿（逐个核过）                          => PASS
G17 E2 位号: 期望 21 个，红 缺 ['Q1', 'Q2', 'Q3'] / 渲染缺同    => FAIL
== TOTAL: FAIL ==
```

这就是任务书预言的红：旧发射只给两端件发 `l=`，三个三极管只有
`\node[npn] (Q1)` 内部节点名——纸上看不见。旧门的"16/10/36"数的是标签条数
（两端件 ×2），自洽却漏人。红基线已落盘：
`test/out/b19-5/red-baseline-gateE-02ca241.log` + 同名 `.json`。

### 第三步：修 A2（发射位号）→ 全绿

```
G1  E2 位号: 期望 9 个，绿（逐个核过）   标签 16 → 19（+Q1、+Vin、+Vout）
G12 E2 位号: 期望 7 个，绿（逐个核过）   标签 10 不变（无三端件、无端口）
G17 E2 位号: 期望 21 个，绿（逐个核过）  标签 36 → 41（+Q1..Q3、+Vin、+Vout）
== TOTAL: PASS ==
```

---

## 2. 必修 A2：三端器件位号发射

**改法**（`tools/tikz_emit.py`）：

1. 新增嵌套函数 `_three_term_label(name, bc, rect, ctrl, value2)`：
   - 候选几何**直接复用** `_tier3_candidates`（同一 0.15cm 内缘、同一估宽）；
   - 评分**直接复用** `ctx.score`（同一 `boxes` 障碍集合、同一权重
     1.0×导线距 + 2.0×结点距 + 1.5×已置标签距、同一 0.12cm 保守边距），
     **没有另立一套权重**；
   - 候选面按器件朝向四选一：控制极（B/G/in1）在符号中心左 →
     左>上>下>右；在右 → 右>上>下>左；竖直 → 右>左>上>下。
     评分按 `(硬伤, -分, 朝向优先级)` 取最小——朝向优先级做同分破平，
     评分决定面（与两端件 tier-3 的 `(h2, -sc, cname)` 同构）。
2. 发射与斜置两端件同一模式：`\node[anchor=center] at (x,y) {$Q_{1}$};`
   位号写法统一走 `_tex_escape`（`Q1`→`$Q_{1}$`，`M2`→`$M_{2}$`）。
3. 位号先定并写回 `ctx`，数值第二行（MOS 的 W/L，仅当 spec 给了参数才印，
   `_si_tex` 转换）避开位号再选——与两端件 tier-3 的顺序放置同构。
4. 覆盖两条路径：blocks 循环的 Q/M/J/U 分支（G1/G17 的三极管在这条）+
   devices 循环的 `_NODE_MAP` 分支（三端件出现在 devices 里的画法）。
5. `legacy={"Q1": "nodes"}` 可关断位号发射——这是 MUT-V4 的注入开关。

**实测选面行为（如实声明）**：G1/G17 的三极管 B 朝左，按任务书优先级表
"左"排第一，但左面是基极引线、上面是集极走线，`ctx.score` 给这两面
记硬伤/低分，位号实际落在**右面**（净空最大、四象限里唯一不压任何
图元的一面）。三张图肉眼检查：`Q_1/Q_2/Q_3` 水平、不压本体、不压线、
不压别的字（§6 贴图）。也就是说：朝向表在本实现里定候选集与破平序，
最终位置由与两端件完全相同的评分决定——"权重不许另立一套"是硬约束，
优先级表不是。

---

## 3. 必修 A3：gate E-2 逐元件核（本棒真正的尺子）

`test/cases/tikz_cases.py` 的 `run_case` 在三条 lint 之后新增：

- 期望集合 = drawing 里**每一个**元件的名字（devices + blocks，含三端块），
  经 `_tex_escape`/`_strip_tex`（与发射端同一把尺）归一成可见串；
- 发射集合 = 从最终 .tex 的数学模式 `$...$` 抽全部标签归一；
- 渲染集合 = 从 text-SVG 的实际文本节点归一（抓"发了但纸上没有"）；
- `des_missing` / `des_missing_svg` 任一非空 → 红，且逐个打印名字。

红基线（§1 第二步）证明它抓住了旧发射的漏发；MUT-V4（§5）证明它
持续在线。**期望数不是数出来的，是从 drawing 数据推出来的**：
G1 = 9（VCC/R1/RC/R2/RE/RL/C1/C2/Q1）、G12 = 7、G17 = 21
（18 个两端件 + Q1/Q2/Q3）。

**与任务书的数字偏差（必须说清）**：任务书 §2A3/§8 写 G12 期望
"8 个（VAC/D1/D2/D3/D4/C/RL）"——括号里的名单只有 **7** 个名字，spec
数据推出的期望也是 **7**（G12 没有三端件，桥式整流就是 4×D + VAC +
C + RL）。按"解释不出来的数字，删掉"：本报告写 7，且 E2 门按数据
推导，不认任务书里的硬编码数。

---

## 4. 必修 B：端口名 Vin/Vout（数据侧 + 一处被实测逼出来的摆位修复）

### 4.1 数据：`port_names`，不进 netlist

G1/G17 的 spec 条目新增：

```python
"port_names": {"5": "Vin", "6": "Vout"},     # G1：输入=C1 左端悬空节点，输出=C2/RL 相接节点
"port_names": {"5": "Vin", "12": "Vout"},    # G17：同构
```

**为什么不用 netlist 里加 `PORT` 元件**（留档红证据：
`test/out/b19-5/probe-netlist-port-reshuffle.log`）：PORT 元件会参与
布局器的信号源排序，G17 实测被重排——列 8/9/10 挤到 1 格间距，
C3 列距红 + 9 处 label-label-overlap。这与"只做标注层、不动几何"的
范围直接冲突。`port_names` 走 `schematic_grid.assign_opens` 在布局
**之后**注入端口标注：布局零扰动（G17 页面仍是 9.95 × 5.58 cm、
cell 0.691，与基线逐项相同），且对不含该键的 40 张 spec 完全惰性。

名字仍只来自 spec 显式数据，`_tex_escape` 白名单格式化（`Vin`/`Vout`
原样印），自动生成的节点名永远进不来——任务书"不许按最左=输入猜名字"
保持成立。

### 4.2 摆位：一处与任务书不同的如实声明

任务书 §3 说"L795-803 的代码是对的，是数据没给"。实测：输入端口在
左缘，`anchor=east` 向左延伸——正确；但 G1/G17 的**输出**节点在图右缘
（C2-RL / C4-RL 的相接点），`anchor=east` 会把 `Vout` 向左压进图内，
正好压在耦合电容的走线上（几何上必然，不是猜的）。因此把摆位从
写死偏移改成**同一套候选面评分**（`_tier3_candidates` + `ctx.score`，
伪本体 = 端口点）：Vin 落在输入端子外侧、Vout 落在输出端子上/外侧，
三条 lint 全绿。名字逻辑一字未动，改的只是"字放在哪"。

---

## 5. 必修 C + D：一致性门与变异复跑

### 5.1 `tools/check_report_commit.py`（新增）

三查任一不满足 exit 1：

1. **文件覆盖**：报告反引号里的仓库相对路径逐个 `git cat-file -e <rev>:<path>`
   （带防误报：lint 代码名 R25/R26/R27、标签 kind l/a 这类含斜杠的词不算路径）；
2. **改动属实**："已修/新增/删除 <路径>"句式（否定句豁免）+ 变更清单小节里
   的路径，必须在 `<rev>` 的 `diff-tree --name-only` 清单里；
3. **数字可复现**（rev 为 HEAD 时）：脚本自己重跑 `tikz_cases` /
   `tikz_cases --mutations` / `schematic_cases` / `golden_check`，
   对报告 ```verify 区块与正文散落的尺寸、位号数、lint 计数逐项对账。

反例用例（先红证据，`--selftest` 常驻）：`REPORT-B19-4.md × 401bb0c`
→ **5 项红**（日志：`test/out/b19-5/report-gate-counterexample-401bb0c.log`）——
其中正是"变更清单写了 `tools/tikz_emit.py`、`test/cases/tikz_cases.py`、
`scripts/schematic_grid.py`，而 401bb0c 的改动清单里只有 2 个文件"。
selftest 输出：`反例 → 红（预期）` + `SELFTEST PASS`。

### 5.2 变异注入（当前提交复验，日志落盘）

pre-A2（发射端还是 `02ca241`，任务书 §5 的"先红"侧）：

```
MUT-V1 (G12 D1=l):    预期 label-rotated       → 实报 ['label-rotated']       ✅
MUT-V2 (G12 C=cur):   预期 label-on-dot        → 实报 ['label-on-dot']        ✅
MUT-V3 (G17 R21=cur): 预期 label-label-overlap → 实报 ['label-label-overlap'] ✅
== MUTATIONS: PASS ==
```

B19-4 报告声称的"变异三连全红"在当前提交上**复验成立**（其时实现一度
丢失无法确认版本，现补上可追溯证据）。
日志：`test/out/b19-5/variant-mutations.pre-a2.log`。

post-A2（修完后必须仍然全红 + 正常三张全绿）：

```
MUT-V1 → ['label-rotated']        ✅   MUT-V2 → ['label-on-dot']       ✅
MUT-V3 → ['label-label-overlap']  ✅   MUT-V4 → 缺位号 ['Q1']          ✅
== MUTATIONS: PASS ==
```

**新增 MUT-V4**（G1 的 Q1 位号关断 → E2 des-missing 红）：任务书 §7
要求"新增位号缺失为红的用例"，这就是那条常驻注入——以后谁把三端位号
发射改丢，`--mutations` 直接红。日志：`test/out/b19-5/variant-mutations.post-a2.log`
+ `test/out/b19-5/tikz_mutations_report.json`。没有改任何既有变异——
三条老变异原样复跑、原样红。

---

## 6. 全量回归

### 6.1 门与套件

| 命令 | 结果 | 日志 |
|---|---|---|
| `python test/cases/tikz_cases.py` | **TOTAL: PASS**（G1/G12/G17 全门绿） | `test/out/b19-5/after-a2-b-ports.log` |
| `python test/cases/tikz_cases.py --mutations` | PASS（4 变异各红） | `test/out/b19-5/variant-mutations.post-a2.log` |
| `python test/cases/schematic_cases.py` | **24 项检查，0 项失败** | `test/out/b19-5/regress-schematic-cases.log` |
| `python tools/golden_check.py` | **基准 545 条 / 语料 545 条，0 diff** | `test/out/b19-5/regress-golden-check.log` |
| `python tools/sch_lint.py --all` | blocker=23 high=30 medium=3 low=0（与 B19-4 记录一致） | `test/out/b19-5/regress-sch-lint-all.log` |

mpl 存量明细：R26 出现在 15 张、R27 出现在 18 张——与任务书摘要的
计数同口径且完全一致，`port_names` 的两个标注没有给 mpl 添新伤
（mpl 侧 `_place_label` 自带避让）。R26/R27 的存量本体仍是 B20 的事。

### 6.2 三张图尺寸与标签（重跑口径）

| 图 | 页面（cm） | cell_cm | 空白 | 标签数 | 位号（E2） |
|---|---|---|---|---|---|
| G1 页面 7.89 × 9.00 cm | 7.895 × 9.002 | 1.234 | 2.1%/1.1% | 19 | 期望 9 个位号，缺 0 |
| G12 页面 9.00 × 5.88 cm | 9.000 × 5.883 | 0.957 | 1.6%/1.2% | 10 | 期望 7 个位号，缺 0 |
| G17 页面 9.95 × 5.58 cm | 9.951 × 5.575 | 0.691 | 1.3%/1.6% | 41 | 期望 21 个位号，缺 0 |

### 6.3 G12 几何冻结的实证（出口标准那条 diff 的等价替换）

`test/out/**` 被 .gitignore 排除且从未入库（`02ca241` 的树里没有任何
test/out 文件），所以 `git diff 02ca241 -- test/out/schematic-tikz/G12/G12.tex`
**空洞地**为空——两边都没有这个文件。改用等价实证：从 `02ca241` 取出
`tools/tikz_emit.py` 的原始 blob，monkeypatch 进 runner 重跑 G12，与
当前代码产物逐字节比：

```
G12.tex  old==new: True  (2034 bytes)
G12.png  old==new: True  (64777 bytes)
G12.svg  old==new: True  (35599 bytes)
```

三件全等——G12 的几何在本次改动前后逐字节一致。本次入库同时把
`test/out/schematic-tikz/G12/G12.tex` 等三份 .tex 首次纳入版本库
（force-add，理由见 §8 偏差 7），此后这条 diff 才有实义。

---

## 7. 出口标准逐条勾选

- [x] `git show --stat HEAD` 的文件清单与本报告变更清单**完全一致**——
      由一致性门第 2 查自动核（变更清单小节的每个路径都必须在改动清单里）
- [x] gate E-2：G1 期望 9 个位号、G12 期望 7 个位号、G17 期望 21 个位号，
      逐个名字核过（`des_missing`/`des_missing_svg` 双集合都为空，不是数总数）
- [x] gate E-2 在 `02ca241` 上是红的（`test/out/b19-5/red-baseline-gateE-02ca241.log`），
      在当前 HEAD 上是绿的
- [x] 三张图肉眼：`Q_1/Q_2/Q_3` 在图上看得见、水平、不压本体/不压线/不压
      别的字（§下方贴图，600dpi，宽 1865/2126/2351 px，全部 ≥900px）
- [x] G1/G17 端口有 `Vin`/`Vout` 名字（贴图可见；G12 无端口，不含在内）
- [x] `python tools/check_report_commit.py REPORT-B19-5.md HEAD` → exit 0
      （日志 `test/out/b19-5/report-gate-head.log`）；拿 `401bb0c` 跑 → exit 1
      （日志 `test/out/b19-5/report-gate-counterexample-401bb0c.log`）
- [x] 变异四连在当前 HEAD 上全红、各中各的 code，日志落盘
- [x] `test/cases/tikz_cases.py` → PASS；`test/cases/schematic_cases.py` → 24/24；
      `tools/golden_check.py` → 545 条 0 diff
- [x] G12 几何与 `02ca241` 逐字节相同——以 blob 重放对比证实（§6.3；
      任务书原式因产物从未入库而是空洞为空，已用等价实证替换）
- [x] bundle 从收工 commit 重打（命令见 §9）；`D:\DSHwork\zcode-v161-b19-4.bundle`
      作废声明：该 bundle 只含 401bb0c 的 2 文件提交树，不含实现代码，
      不得再用它交接（`02ca241` 已从孤儿提交恢复实现，本棒 bundle 才是完整的）

---

## 贴图（600dpi，点击看原尺寸）

### G1（位号 9/9；Q_1 在三极管右侧；Vin/Vout 就位）

![G1](test/out/b19-5/G1.png)

### G12（未动——几何与 `02ca241` 逐字节一致，签字状态保持）

![G12](test/out/b19-5/G12.png)

### G17（位号 21/21；Q_1/Q_2/Q_3 全部可见；Vin/Vout 就位）

![G17](test/out/b19-5/G17.png)

---

## 8. 变更清单（与 `git show --stat HEAD` 逐项对应，由一致性门自动核）

| 文件 | 变更 |
|---|---|
| `tools/tikz_emit.py` | 修改：`_three_term_label`（三端位号，复用 `_tier3_candidates` + `ctx.score`）；两条三端发射路径接入；端口标注摆位改评分选面；`_si_tex`；legacy "nodes" 关断开关 |
| `test/cases/tikz_cases.py` | 修改：门 E-2 位号逐元件核（发射集合 + 渲染集合双核对，缺一即红）；`run_mutations` 增 MUT-V4 |
| `test/cases/schematic_specs.py` | 修改：G1/G17 增 `port_names`（Vin/Vout，不进 netlist） |
| `scripts/schematic_grid.py` | 修改：`assign_opens` 吃 `spec["port_names"]`——布局后注入，零扰动，对无该键的 spec 惰性 |
| `tools/check_report_commit.py` | 新增：提交-报告一致性门（三查）+ `--selftest` 反例 |
| `test/out/schematic-tikz/G1/G1.tex` | 新增：G1 发射源码入库（位号/端口证据 + 未来 diff 锚点） |
| `test/out/schematic-tikz/G12/G12.tex` | 新增：同上（与 `02ca241` 产物逐字节一致） |
| `test/out/schematic-tikz/G17/G17.tex` | 新增：同上 |
| `test/out/b19-5/**` | 新增：全部证据（红基线 log+json、变异 pre/post 日志+json、反例日志、重排探针日志、回归三件、三张 PNG） |
| `REPORT-B19-5.md` | 新增：本报告 |

---

## 9. 复跑命令（每个数字当场可核）

```bash
python test/cases/tikz_cases.py                    # TOTAL: PASS
python test/cases/tikz_cases.py --mutations        # 4 变异各红, PASS
python test/cases/schematic_cases.py               # 24 项检查，0 项失败
python tools/golden_check.py                       # 545 条 0 diff
python tools/sch_lint.py --all                     # 23/30/3/0（存量对照）
python tools/check_report_commit.py REPORT-B19-5.md HEAD      # exit 0
python tools/check_report_commit.py REPORT-B19-4.md 401bb0c   # exit 1（反例）
python tools/check_report_commit.py --selftest                # 反例常驻
git bundle create D:/DSHwork/zcode-v161-b19-5.bundle feat/schematic-v2
git bundle verify D:/DSHwork/zcode-v161-b19-5.bundle
```

verify 机器可核区（一致性门第 3 查的解析对象）：

```verify
tikz_cases: PASS
schematic_cases: 24/24
golden_check: 0
page: G1 7.89 x 9.00
page: G12 9.00 x 5.88
page: G17 9.95 x 5.58
designators: G1 9
designators: G12 7
designators: G17 21
label_lint: G1 0
label_lint: G12 0
label_lint: G17 0
mutations: MUT-V1 red; MUT-V2 red; MUT-V3 red; MUT-V4 red
```

---

## 10. 自述：本棒哪条没做到 / 与任务书的全部偏差

1. **G12 的位号期望是 7，不是任务书写的 8。** 任务书自带的名单
   （VAC/D1/D2/D3/D4/C/RL）就只有 7 个名字，spec 数据推导也是 7；
   E2 门按数据推期望。8 这个数无法在当前 HEAD 上复现，按"解释不出来
   的数字删掉"处理。
2. **G1 页面宽 7.89，任务书 §1 写 7.90。** 实测 7.895（`page_cm[0]`，
   两次独立运行一致），`%.2f` 打印为 7.89，四舍五入到两位即 7.90——
   同一测量值的两种舍入。报告统一用日志可见的 7.89。
3. **端口名走 `port_names` 而非 netlist `PORT` 元件。** 探针实测 PORT
   元件参与信号源排序、把 G17 列距重排成红（留档日志）——那不是
   "补名字"，是改几何。`port_names` 是 spec 的一个新键（布局后注入、
   对其余 40 张惰性）；任务书说"在金标准 spec 的 G1/G17 条目给端口
   补名字"，本实现满足这句话，只是选了不扰动布局的注入点。
4. **端口标注的摆位修了，名字逻辑没动。** 任务书判断"L795-803 代码
   是对的"对输入端口成立，对右缘输出端口不成立（`anchor=east` 必然
   把 Vout 压上耦合电容走线）。摆位改为同一套候选面评分；"不许按
   最左=输入猜名字"原样保持——名字仍然只来自 spec。
5. **Q1 位号实际落在朝向优先级的"右"面。** 优先级表（左>上>下>右）
   在本实现里定候选集与同分破平序，最终由与两端件同口径的评分决定；
   三极管左面有基极引线、上面有集极走线，评分把位号送到唯一干净的
   右面。若要求"严格按优先级强行落左面"，与"不压线"的肉眼标准冲突，
   未采纳。
6. **G12 冻结的验证方式换了。** 任务书的 `git diff 02ca241 -- …G12.tex`
   因产物从未入库而空洞为空；改用 02ca241 blob 重放 + 三件逐字节对比
   （§6.3）。本轮起 .tex 入库，该标准从下一棒起有实义。
7. **证据文件是 force-add 入库的。** `test/out/**` 与 `*.log` 在
   .gitignore 里；不入库则 bundle 不携带证据、一致性门第 1 查也无法
   通过。只 force-add 了本报告引用到的文件（b19-5 证据目录 + 三份 .tex）。
8. **新增了 MUT-V4**（任务书 §7 授权的"位号缺失为红的用例"）；三条
   既有变异一字未动、原样复跑原样红。
9. **工作区纪律**：未用 `git reset --hard`；未碰 `scripts/ee.py`、
   `scripts/symbolic.py`、`scripts/op_examples.json`、`tools/probes_v2/**`、
   `test/golden/**`、`test/cases/probe_cases.py`。工作区里存在两个
   非本棒的不入库文件 `test/golden/*.pre-ee.json`（trea/lead 车道），
   原样保留、未 add 未删。
10. **做不到的一条**：任务书 §8 对 G12 位号数的"8"字面值（见偏差 1）
    与"Q1 严格落左面"（见偏差 5）没有照单全收——前者是数据错误，
    后者与不压线的验收标准冲突。除此之外的出口标准全部满足并有
    落盘证据。
