# REPORT-COST —— dsh-mech-workbench v3.0.1 调用成本优化

- 基线：`D:\DSHwork\v117-work` @ `8c153d2`（tag `v3.0.1`）
- 优化：`D:\DSHwork\v31-cost` 分支 `feat/cost-opt`（3 个 commit，未 push、未打 tag；复审修正见 §7）
- 复现工具：`test/cost_probe.mjs`（离线、mock ctx、不依赖宿主）

```powershell
$node = 'C:\Users\GGY10\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\node\bin\node.exe'
$env:PYTHONIOENCODING = 'utf-8'
$env:DSH_VIZ_PYTHON = 'C:\Users\GGY10\.dsh\cache\dsh-vision-toolkit\python\0eaa22a0d1d0dd6d-0074ead2ac203430-py313-win32-x64\Scripts\python.exe'

# 基线（v3.0.1 原样）
& $node D:\DSHwork\v31-cost\test\cost_probe.mjs --root D:/DSHwork/v117-work
# 优化后
& $node D:\DSHwork\v31-cost\test\cost_probe.mjs
# 机器可读
& $node D:\DSHwork\v31-cost\test\cost_probe.mjs --root D:/DSHwork/v117-work --json
```

## 0. 计量口径

| 指标 | 定义 |
| --- | --- |
| `schema B` | `JSON.stringify({name, description, parameters})` 的 UTF-8 字节数。宿主每轮请求都下发整份，属常驻成本 |
| `tok` | `bytes / 3.46`。除数由任务书基线（36,708 B ≈ 10.6k tokens）标定，全报告统一，只用于前后对比 |
| `out B` | `JSON.stringify(工具返回值)` 的 UTF-8 字节数（结构化载荷） |
| `render B` | `output.render(args, value)` 中所有 text 块文本的 UTF-8 字节数（模型实际读到的文字） |
| 图片 | 只记张数与附件字节，**不折算 token**：本轮不动任何出图内容，图片成本前后一致 |

> 说明：本探针测得基线 schema 合计 **36,393 B**，任务书给的 36,708 B 相差 0.9%（序列化细节差异）。
> 前后对比始终用同一探针、同一口径，因此下降比例不受影响；按 36,708 口径换算，优化后为 19,828 B，仍 ≤ 20 KB。

## 1. 常驻 schema：逐工具前后对比

| 工具 | 基线 B | 基线 tok | 优化 B | 优化 tok | Δ |
| --- | ---: | ---: | ---: | ---: | ---: |
| mech_read_problem | 1,958 | 566 | 1,333 | 385 | −31.9% |
| mech_verify_reading | 1,098 | 317 | 897 | 259 | −18.3% |
| mech_analyze | 2,416 | 698 | 1,663 | 481 | −31.2% |
| mech_diagram | 1,961 | 567 | 1,220 | 353 | −37.8% |
| mech_card | 961 | 278 | 810 | 234 | −15.7% |
| viz_figure | 4,337 | 1,253 | 2,611 | 755 | −39.8% |
| viz_check | 938 | 271 | 735 | 212 | −21.6% |
| viz_annotate | 1,830 | 529 | 1,121 | 324 | −38.7% |
| viz_schematic | 3,020 | 873 | 1,993 | 576 | −34.0% |
| ee_analyze | 2,509 | 725 | 1,091 | 315 | −56.5% |
| semi_analyze | 3,216 | 929 | 1,159 | 335 | −64.0% |
| signal_analyze | 2,990 | 864 | 918 | 265 | −69.3% |
| rf_analyze | 3,127 | 904 | 917 | 265 | −70.7% |
| comm_analyze | 1,519 | 439 | 701 | 203 | −53.9% |
| mcu_analyze | 1,989 | 575 | 720 | 208 | −63.8% |
| solve_math | 2,524 | 729 | 1,769 | 511 | −29.9% |
| **合计（16 个工具）** | **36,393** | **10,518** | **19,658** | **5,682** | **−46.0%** |

**目标 1 达成**：19,658 B ≤ 20 KB，下降 46.0% ≥ 45%。16 个工具一个不少，参数名 / 类型 / 必填性 / 默认行为全部不变
（唯一新增的是两个可选参数 `detail`，见 §3）。

压缩手法（按任务书允许范围）：

- 保留：参数名、类型、必填、枚举值、单位、关键示例结构、op 全名清单（路由必须）。
- 删除：重复解释、修辞、"核心亮点"式宣传语、逐 op 的完整 JSON 示例（改为 `op(参数名…)` 紧凑记法 + 指向
  `scripts/<kernel>.py` 的 `OP_PARAMS`）、每轮重复的静态说明。
- 低频内核（semi / signal / rf / comm / mcu）**没有**改成按需加载：宿主仍会下发完整 schema，
  只加 `deferLoading` 标志不会省 token，所以走的是文本压缩。

## 2. 六个代表性调用：输出字节与耗时

| 调用 | 基线 out B | 优化 out B | 基线 render B | 优化 render B | 基线 ms | 优化 ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| mech_read_problem（读题，第二读者关闭） | 1,524 | 1,524 | 600 | 600 | 709.1 | 707.7 |
| mech_analyze（简支梁满跨均布，21 点×3 图） | 13,477 | **4,545** | 6,941 | **687** | 672.4 | 669.6 |
| viz_figure（折线 + 图例） | 553 | 553 | 184 | 184 | 2,011.3 | 2,166.3 |
| ee_analyze（bjt 分压偏置） | 1,543 | 1,543 | 645 | 645 | 669.5 | 609.8 |
| solve_math（欧姆定律方程组） | 1,446 | **961** | 808 | **364** | 2,133.9 | 1,871.1 |
| signal_analyze（4 点 DFT） | 1,316 | 1,316 | 550 | 550 | 937.1 | 1,019.4 |

- **目标 2 达成**：mech_analyze 默认返回 4,545 B ≤ 5 KB；完整曲线用 `detail:"full"` 取回（13,477 B，与 v3.0.1 逐字节相同）。
- 耗时差异在 ±8% 内，属进程启动抖动；本轮没有任何计算路径改动。
- 出图调用（`viz_figure` / `mech_read_problem`）的 PNG 字节与张数未变，图片 token 成本不变。

### 典型链路（读题 → 分析 → 出图）

| 口径 | 基线 | 优化 | Δ |
| --- | ---: | ---: | ---: |
| 链路 3 次调用 `out B` 合计 | 15,554 | 6,622 | **−57.4%** |
| 链路 3 次调用 `render B` 合计 | 7,725 | 1,471 | −81.0% |
| 单轮总成本（1 份常驻 schema + 链路 render） | 44,118 | 21,129 | **−52.1%** |

**目标 3 达成**：链路 token 下降 57.4%（out 口径）/ 81.0%（render 口径），均 ≥ 40%。

## 3. 兼容性说明

| 项 | 状态 |
| --- | --- |
| 16 个工具名 | 全部不变（`test/cases/tool_list.mjs` PASS） |
| 已有参数名 / 类型 / 必填 / 默认行为 | 全部不变 |
| 新增参数 | `mech_analyze.detail`、`solve_math.detail`（可选，缺省 `compact`） |
| 旧调用方式 | 继续可用：所有旧参数照常生效，`detail` 缺省即 compact |
| 数值结果 | compact 与 full 的 `reactions / extrema / stresses / section / deformation / checks / warnings` 逐字段相同（selftest 断言） |
| `detail:"full"` | 与 v3.0.1 **逐字节相同**（mech_analyze 13,477 B、solve_math 1,446 B，实测 `JSON.stringify` 全等） |
| 图形输出 | `viz_figure` / `mech_diagram` / `viz_schematic` / `viz_annotate` 的 spec、渲染、排版一字未改，PNG 不变 |
| Python 内核 | `scripts/*.py` 零改动；计算完全在原路径完成 |
| 电路图渲染代码 | 未触碰（`schematic_*` / `tikz_*` / `schc_*` 全部零 diff） |

compact 到底裁了什么（**只裁展示层，不改计算**）：

1. `summary` 不再内嵌一份完整的原始 JSON 副本（原本把整个返回值又序列化了一遍）。
2. `diagrams` 每通道裁到 ≤ 9 个关键点：两端点 → 最大值点 → 最小值点 → 间断点（相邻两点 x 相同）→ 均匀补足。
   **只挑下标、复用原 `{x, value}` 对象**，不重算、不改写任何数值；compact 的每个点都是 full 的子集（selftest 断言）。
3. 去掉每次调用一字不差的静态说明字段：`conventions`、`deformation.sign_convention`、`deformation.method`、`section.units`
   （全文在技能 `engineering-mechanics` 里）。
4. `summary` 的逐条校核行改为计数摘要 `校核：8/8 PASS（明细见 checks）`，明细仍在结构化 `checks` 里。

`mech_analyze` 内部的 P0 学科内核路由（`em:`/`dsp:`/`analog:`/`process:`/`digital:`/`ic:`/`hf:`）与概念题路由
（`claim_split`/`claim_judge`/`short_rubric`）同样只在 compact 档去掉 summary 里的原始 JSON 副本。

## 4. 测试结果

| 套件 | 基线（v3.0.1） | 优化后 |
| --- | --- | --- |
| `node test/selftest.mjs` | 34/34 通过 | **36/36 通过**（新增 2 项 detail 档位断言） |
| `python test/run_all.py` | 83 项：通过 83、跳过 0、失败 0（16.7 分钟） | **83 项：通过 83、跳过 0、失败 0**（13.0 分钟） |
| `node test/cases/tool_list.mjs` | PASS（16 个工具） | PASS（16 个工具，claim_judge 路由已声明） |

> 任务书写的是「selftest 25 项 / run_all 11 项」，实测为 34 项 / 83 项；此处按实测如实记录。

selftest 新增的两条断言：

- `mech_analyze detail 档位：compact 数值与 full 逐字段相同、曲线 ≤9 点、返回 ≤5KB`
  → compact 4,545 B / full 13,477 B；点数 N:9/21 Q:9/21 M:9/21；数值一致=true
- `solve_math detail 档位：compact 结构化字段与 full 相同、仅去掉 summary 里的原始 JSON`
  → compact 961 B / full 1,446 B

`test/w1_smoke.mjs` 的 `mech_analyze` 调用改为显式 `detail:"full"`：它的第 ④ 步要拿全量曲线画图，
默认 compact 只有 9 个点。这是保持该测试原语义（端到端全曲线）的适配，不是放宽判据。

## 5. diff 清单

```
 index.js            | 577 +++++++++++++++++++++++-----------------------------
 test/cost_probe.mjs | 375 ++++++++++++++++++++++++++++++++++
 test/selftest.mjs   |  53 +++++
 test/w1_smoke.mjs   |   3 +-
 4 files changed, 689 insertions(+), 319 deletions(-)
```

| 文件 | 变更 | 回滚方式 |
| --- | --- | --- |
| `index.js` | 16 个工具的 description / 参数 description 重写；新增 `wantsFull` / `compactSeries` / `compactAnalysis` / `checksDigest`；`mech_analyze` 三条返回路径与 `solve_math` 接 `detail` | `git revert 1383245 c68dfe1` |
| `test/cost_probe.mjs` | 新增（离线成本探针） | `git rm test/cost_probe.mjs` |
| `test/selftest.mjs` | 新增 2 条 detail 档位断言 | `git revert 1383245` |
| `test/w1_smoke.mjs` | `mech_analyze` 调用加 `detail:"full"`（1 行） | `git revert 1383245` |

按文件回滚：`git checkout 8c153d2 -- <文件>`。

commit：

- `c68dfe1` perf(cost): compress 16 tool schemas 36393B -> 19658B (-46.0%)
- `1383245` perf(cost): add detail compact|full tier to mech_analyze and solve_math

## 7. 复审修正（v3.1.1，2026-12-05）

复审发现并修复了 3 处“能用但不显式”的问题；不改任何计算路径。

| 问题 | 处理 | 代价 |
| --- | --- | --- |
| `detail` 只有文字说明、没有 `enum` | 两处都加 `enum: ["compact","full"]`，非法值由 schema 拒绝 | schema +约 20 B/处 |
| `mech_diagram` 未提示全量曲线 | description 加一句“先传 detail:\"full\" 取全量点；compact 每图 9 点折线偏粗” | +约 120 B |
| 低频内核（semi/rf/signal/comm/mcu）压缩后缺参数示例 | 每个内核补 1 个完整示例 + `scripts/<kernel>.py` 的 `OP_PARAMS` / `scripts/op_examples.json` 入口 | +约 0.5 KB |

**宿主下发口径实测（回答风险 1）**：用宿主自身的 `renderToolsSdk()` 生成 PTC 模式的 SDK 声明文本——

| 口径 | v3.0.1 | v3.1.0 | v3.1.1（复审后） | v3.1.1 Δ |
| --- | ---: | ---: | ---: | ---: |
| PTC SDK 声明（含固定说明 + 16 工具） | 36,903 B | 20,771 B | **21,756 B** | **−41.0%** |
| 工具描述部分（同口径） | 18,065 B | 7,552 B | 8,444 B | −53.3% |
| 原生 JSON schema（对照） | 36,393 B | 19,658 B | **20,687 B** | **−43.1%** |

结论：无论宿主走 PTC（SDK 文本）还是 native（JSON schema），插件侧常驻成本都下降 **≥41%**，“风险 1”不再悬空。

> 复审修正让 schema 从 19,658 B 增至 20,687 B（+1,029 B ≈ +300 tokens），换来三项可用性保证；若仍要死守 ≤20 KB，可只保留 5 个内核的 `OP_PARAMS` 入口（约 −800 B），但会失去已写入的示例，建议保持现状。


## 6. 风险与未决

1. **宿主是否同时下发结构化返回值与 render 文本，未验证。** 本轮对两条通道都做了裁剪，
   因此无论宿主只发 render、只发结构化、还是两者都发，收益都成立；但如果宿主把结构化返回值
   再序列化进 prompt，`out B` 才是真实成本，此时链路下降为 −57.4%（仍然 ≥ 40%）。
   验证方式：在真实 DSH 会话里开 `--verbose`/请求日志，比对一次 `mech_analyze` 调用前后的 prompt 字节。
2. **compact 档的 `diagrams` 只有 ≤ 9 点。** 若模型把 compact 的点直接喂给 `mech_diagram` 画曲线，
   折线会比 full 粗（极值点、端点、间断点都保留了，形状不会反）。需要精确曲线时模型必须显式传
   `detail:"full"`——这条已写进 `detail` 的参数说明，但模型是否照做未做行为验证。
3. **低频内核的逐 op 参数名不再逐条示例。** `semi / signal / rf / comm / mcu / ee` 只保留 op 全名清单
   与 1–2 个完整示例，其余指向 `scripts/<kernel>.py` 的 `OP_PARAMS`。模型对生僻 op 可能需要先读源码
   或试错一次；`bogus_sweep.py`（全部 op 假键扫描）仍全绿，说明内核侧报错路径未受影响。
4. **未做按需加载（deferLoading）。** 已确认宿主仍会下发完整 schema，只加标志不省 token，
   因此没有采用，也没有在代码里留任何 `deferLoading` 字段。
5. **技能元数据未压缩。** 6 个随包技能的 `name + description` 合计 2,444 B（`concept-reasoning` 未在
   `SKILL_NAMES` 里注册，不下发）。技能描述是否同样每轮常驻未验证，本轮未动。
6. **未在本机真实 DSH 会话里做端到端 token 计费对比。** 所有数字来自离线探针 + 固定除数 3.46 的估算；
   绝对 token 数会随分词器不同而偏移，下降比例在同口径下成立。
7. **`out B` 与耗时存在运行抖动**（±8%）。报告中的基线与优化数字各取一次完整探针运行，
   任何人可用 §0 的命令复现。
