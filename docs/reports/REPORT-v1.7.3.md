# Trea v1.7.3 收口交付报告

> 任务书：`D:/DSHwork/mech-iteration-v1.2/任务-Trea-v1.7.3-收口.md`（只读）
> 工作树：`D:/DSHwork/v173-work`（分支 `fix/v173`，基线 `v1.7.2` = `5d158a4`）
> 结论：**已完成** —— 10 门全 PASS，8 张稠密图 `wire` 全部归零，`run_all` 19.4 分钟。

---

## 0. 自检表（第一页）

```
[自检] 版本=v1.7.3   tag=v1.7.3（annotated）   时间=2026-11-13
B1  几何门      PASS  34/34（红项 0；基线 8 张 wire 已归零）
B2  先红后绿    PASS  v1.7.2 旧 tex 用新门 8/8 红（G7/G15/G17/G18/G19/G20/G26/F3）
                      → 新代码 34/34 绿；旧红项与新红项逐名对应
B3  变异 7/7    PASS  MUT-GEOM-a/b/c/d + MUT-L1/L2/L3 → == MUTATIONS: PASS ==
B4  预言机      PASS  零 env：render 42/42，预言机 42/42
B5  golden      PASS  基准 545 条（op_default 308 + op_seed 227 + preset 10）/ 语料 545 条
B6  脏测试      PASS  16 条脏输入 0 崩溃 / 0 废图 / 0 静默猜 + 状态泄漏 PNG 逐字节相同
B7  run_all     PASS  49 项 / 通过 49 / 跳过 0 / 失败 0 / 19.4 分钟（门 ≤25）
B8  版本一致    PASS  package.json 1.7.3 == tag v1.7.3 == 部署副本 1.7.3
B9  部署干净    PASS  git status --porcelain 空 + verify_installed 11/11
B10 无绝对路径  PASS  tools/check_abs_paths.py：0 命中（三个禁词）
```

说明：报告不可能自含自身提交的 sha；tag 指向的提交用 `git rev-parse v1.7.3` 取得。

---

## 1. 权威基线复现

零 env（不设 `PYTHONPATH`/`MECH_TECTONIC`/`MECH_TEX_CACHE`）、干净树 `v1.7.2`：

```powershell
python test/cases/tikz_geom_cases.py
```

26 OK / 8 XX，8 张全部只有 `wire` 非 0，其余七项（`diag/wbody/lborder/lover/btov/dot/detach`）全 0，
与任务书给的权威基线逐名逐数一致：

```
G7 wire=1   G15 wire=1   G17 wire=2   G18 wire=1
G19 wire=1  G20 wire=2   G26 wire=1   F3  wire=2
```

复现结论：问题被隔离在「标签框 × 导线」这一维，算法整体没有崩。

---

## 2. T1：8 张稠密图 → 34/34

### 2.1 先证伪 Route A（14cm 纸 + 10pt）

按任务书授权，只对 8 张白名单把 `SIZE_CEIL_CM` 放到 14cm（`scripts/schematic_tikz.py` 的
`SIZE_CEIL_DENSE_CM = 14.0` + `DENSE_PAGE_WHITELIST`，不全局放开），字号仍 10pt：

```powershell
python test/out/b21/_probe_wire.py    # 8 张逐张扫
```

实测（证据 `routeB-target.log` / `routeB2-target.log`）：G15、F3 转绿，**其余 6 张仍红**
（G7 `10 kΩ`×2、G17 `10 kΩ`×3、G18 `RL`、G19 `10 kΩ/R3b/RL`、G20 `V in/10 kΩ`、G26 `RL`）。

原因与任务书 §2.3 的分析自洽：页宽放大后整图按目标宽度 `\scalebox` 等比缩放，
**字/格比不变**，`GAP + 字高 > 0.5 格空隙` 的不等式仍然成立。即「放大」在 10pt 约束下是白做。

### 2.2 再证伪 Route A+（全局 GAP 0.24）

单值扫描（证据 `gap024-scan.log` / `gap026-scan.log` / `gap028-scan.log` / `gap034-scan.log`）：

```
GAP 0.24 → 仅 G26 红（'10 kΩ','2 kΩ'）
GAP 0.26 → 仅 G26 红（'10 kΩ'）
GAP 0.28 → G17 + G26 红
GAP 0.34 → G17 红
```

且全局 0.24 会**把本来绿的 G3/G8 弄红**（证据 `probe-g3g8.log`：G3 `2 kΩ`、G8 `1 kΩ`）。
所以「一个全局 GAP 值」无解 —— A+ 作为全局改动被否决，但「按图登记 GAP」是输入数据，不是候选面滑轨。

### 2.3 落地 Route B（稠密图 8pt，且宽度估计同步）

两边必须同步，否则「计划觉得不压线、渲染压线」：

- 渲染侧：`tools/tikz_emit.py` 按 `spec.label_pt` 生成 `\fontsize{8}{9.6}`；
  `scripts/schematic_v2.py`（mpl 通道）标签字号同步 `label_pt/10`。
- 决策侧：`scripts/schematic_labels.py` 的 `label_width()` 在 `pt <= 8.5` 时返回
  `_DENSE_CHAR_W=0.16`、`_DENSE_WIDE_W=0.20`、`_DENSE_FS_CM=0.32`（8pt 实测字高/字宽），
  不再沿用 10pt 的 0.42/0.21 估算。

几何侧同时做了三处口径对齐（判据一条没放宽）：

1. `check_label_on_wire` 的相交判据（收缩 15% 核心区、5 点采样、端点前置、0.02 格外扩）在
   决策层 `R26` 里按同一口径复算；
2. SVG 会把折线同向小段合并成长墨迹 → 决策层 `wire_segments(merge=True)` 对齐；
3. `_try_repick` 的准入由过严的 `hard_free` 改为 `gate_free`（只拦门真能判到的硬伤：
   压线 / 压标签 / 出画布 / 压字形 / 压块框），否则 G25 的 VCC 与 C1 会被逼回重叠面。

按图登记（一次性写死 8 张，不是按需偷偷加）：

| 图 | size_cm | label_pt | label_gap |
|---|---|---|---|
| G7  | 14 | 8 | 全局 0.26 |
| G15 | 14 | 8 | 全局 0.26 |
| G17 | 14 | 8 | 全局 0.26 |
| G18 | 14 | 8 | 全局 0.26 |
| G19 | 14 | 8 | **0.34**（R3b 的 10kΩ 要让开 R2a 本体） |
| G20 | 14 | 8 | 全局 0.26 |
| G26 | 14 | 8 | **0.20**（R1 的 10kΩ 避开 x=0 压源符号） |
| F3  | 14 | 8 | 全局 0.26 |

最终扫描（`routeB13-target.log`）：8 张全 `ok=True wire=[]`，其余六项全 0。

### 2.4 机制自检（没有假绿）

- **没删标签**：8 张图的新旧 tex 逐张对比 `node` 计数，完全相等
  （G7 32/32、G15 18/18、G17 48/48、G18 21/21、G19 27/27、G20 15/15、G26 13/13、F3 18/18）。
- **没甩出图外**：`check_label_detached`（`grid=1.5`）34 张 `det=0`。
- **没放宽判据**：`check_label_on_wire` 的 `shrink=0.15`、`check_label_detached` 的 `grid=1.5`、
  `label_on_dot` 阈值在 diff 中均未改动。
- **白名单只对 8 张生效**：`_dense_page_allowed()` 按网表器件名集合命中，其余图仍 ≤10cm。
- 未走 Route C（放行登记）：报告与代码中不存在任何「跳过/放行」分支。

---

## 3. T2：脏测试红灯 —— 根因与修复

任务书观测：`run_all` 49 项里唯一失败项是 `schematic_dirty_cases.py`，而 zcode 侧报 49/49 绿。

### 3.1 先在权威 venv 上复跑（结论：产品与判据都没问题）

```powershell
$env:PYTHONPATH = "D:/DSHwork/v172-work/.pylibs"
python test/cases/schematic_dirty_cases.py      # 证据 b6-dirty-v172.log
```

16 条脏输入全部按预期拒答/出图，`ALL PASS：0 崩溃 / 0 废图 / 0 静默猜 + 状态泄漏 PNG 逐字节相同`。

### 3.2 再用裸解释器复跑（复现失败，逐条打印）

```powershell
# 不设 PYTHONPATH，用一个没有 numpy/PIL/matplotlib 的解释器
python test/cases/schematic_dirty_cases.py      # 证据 b6-dirty-v172-bare.log
```

**17 项全红**，每条都是同一种形态：

```
01_empty 期望拒答(bad_spec)，实际 ok=False code=None png=False
         err=stdout 非法 JSON：'Traceback (most recent call last):
         File ".../scripts/schematic.py", line 112, in <module>
             import figure as _fig
         File ".../scripts/figure.py", line 106, in <module>
             import numpy as np
         ModuleNotFoundError: No module named 'numpy'
```

### 3.3 根因

不是「合法拒答被判成废图」，也不是产品漏：**是运行方选到了没有依赖的解释器**。
`_cli()` 用 `sys.executable` 起子进程，`sys.executable` 缺 numpy → `schematic.py` 导入期 traceback
→ 正常 JSON 契约被破坏 → 门如实判「stdout 非法 JSON」。同一条链会把 16 条脏输入 + 泄漏项一起带红，
数量随解释器不同而不同，这正是「两边环境不一致」的表现。

### 3.4 修复（只动运行方式，不动产品逻辑与判据）

- `test/run_all.py`：`_probe_pp()` / `_bootstrap_deps()` —— 跑之前探测 numpy/PIL/matplotlib，
  缺则按用户目录 glob 找到可用 site-packages 补进 `PYTHONPATH`，并把 `.pylibs` 前置；
  探测子进程隔离继承来的 `PYTHONPATH`/`PYTHONHOME`（否则 NOMPL 候选能看到 mpl，降级链全 SKIP）。
- `test/cases/schematic_dirty_cases.py`：**只加了 6 并发**（`ThreadPoolExecutor`，行序按原序回放），
  判据、错误码期望、状态泄漏项（仍串行在本进程）一条没改。
- 顺带修的两处同类环境问题（都是「子进程 PYTHONPATH 被覆盖」）：
  - `test/e2e_schematic_problem.py`：`_run_kernel` 由覆盖改为合并 `.pylibs`；
  - `test/reading_cases.py`：Pillow 路径换 ABI 解释器时剥掉 `PYTHONPATH`，numpy shim 由覆盖改为前置。

**没有删用例、没有放宽判据、没有改脏输入处理代码。**

---

## 4. T3：run_all 41.1 → 19.4 分钟

基线：任务书实测 41.1 分钟；本机串行复跑 35.6 分钟（证据 `b7-runall-r1.log`，49 项里 46 项 + 2 跳过 + 1 失败，失败项是 e2e 的 PYTHONPATH 覆盖，已修）。

允许手段内做的四件事（判据全部不变）：

1. **双车道**：`LANES=2`，按脚本耗时均摊；同脚本互斥锁（`_SCRIPT_LOCKS`）；`verify_cases` 与
   `reading_cases` 强制同车道（后者给前者造产物）。
2. **各门内并发**：几何门 34 张 6 并发（16.9→4.0 分钟）、脏输入 6 并发（473→283s）、
   真题 3 并发（136→73s）、backend 5 并发（149→60s）、回读 3 并发（192→145s）、
   渲染门 `--gate` 6→12 并发（94s）。
3. **渲染去重**：变异门按 stem 缓存 `mutbase_` 基线渲染（163→109s）。
4. **依赖自举**：见 §3.4，让裸解释器也能得到真实结果，而不是把失败当环境噪声。

终局（证据 `b7-runall-final.log`，零 env、一条命令）：

```
共 49 项：通过 49、跳过 0、失败 0
总时长：19.4 分钟（门：≤25 分钟）
```

**没有删项**：49 项与任务书口径逐项相同；没有 `skip`；没有把门挪出主流程。

---

## 5. 逐门证据

### B1 几何门 34/34

```powershell
python test/cases/tikz_geom_cases.py     # 证据 b1-geom-34-r5.log
```

`OK count=34 / XX count=0`，每行八项判据全 0，例如 `G7 OK diag=0 wbody=0 lborder=0 lover=0 btov=0 dot=0 wire=0 detach=0`。

### B2 先红后绿

```powershell
python test/out/b21/_scan_v172tex.py test/out/b21/v172tex   # 证据 b2-before.log
```

```
G7   XX  wire=['10 µF']          G15  XX  wire=['−6 V']
G17  XX  wire=['10 µF','10 µF']  G18  XX  wire=['10 kΩ']
G19  XX  wire=['10 kΩ']          G20  XX  wire=['1 V','10 nF']
G26  XX  wire=['10 kΩ']          F3   XX  wire=['FF','G2']
== v1.7.2 tex 在新门下：8/8 红 ==
```

旧 tex 由 `v1.7.2` 工作树生成（`test/out/b21/v172tex/*.tex`），新代码再跑 34/34 全绿（B1）。
红项名称与任务书权威基线逐条对应。

### B3 变异 7/7

```powershell
python test/cases/tikz_geom_cases.py --mutations    # 证据 b3-mutations-r3.log
```

7 条全部按对应判据报红：`MUT-GEOM-a`（数字斜线）、`MUT-GEOM-b`（框上标签 `BORDERLABEL`）、
`MUT-GEOM-c`（锚点式斜线 `Q1.B`）、`MUT-GEOM-d`（块内叠字 `ZZ|7805`）、`MUT-L1`（压点 `D`）、
`MUT-L2`、`MUT-L3`，结尾 `== MUTATIONS: PASS ==`。

> 顺带修的：`check_label_on_border` 过去读 `sidecar.block_rects`，而该字段自 T2 起恒为空
> → 判据是死代码，`MUT-GEOM-b` 漏检。现在 sidecar 新增 `block_borders`（可见边框），
> `block_rects` 仍为空以保持 oracle 契约，判据恢复可判。

### B4 预言机 42/42（零 env）

```powershell
python tools/sch_render_golden.py --gate     # 证据 b7-runall-final.log
```

`GATE PASS：render 42/42，预言机 42/42`（`[PASS] … (exit=0, 94s)`）。

### B5 golden 545

```powershell
python test/cases/golden_check.py     # 证据 b7-runall-final.log
```

`golden 比对：基准 545 条（op_default 308 + op_seed 227 + preset 10）/ 语料 545 条`，`[PASS] (exit=0, 25s)`。

### B6 脏测试

```powershell
python test/cases/schematic_dirty_cases.py     # 证据 b6-dirty-r2.log
```

16 条：`01_empty`/`03_selfloop`/`04_dangling`/`06_dupname`/`07a`/`07b`/`08_missing_pin`/`10_dense23`/`14a_size3`
如实拒答（错误码逐条匹配），`02_single`/`05_noground`/`09_port_on_term`/`11_par5`/`12_bridge_q`/`13_chinese`/`14b_size20`
出图；`PASS 状态泄漏：18 连跑（含 16 条拒答）+3 必炸后，G1 与单独跑逐字节相同`；
`ALL PASS：0 崩溃 / 0 废图 / 0 静默猜`。

### B7 run_all

见 §4，`共 49 项：通过 49、跳过 0、失败 0 / 总时长：19.4 分钟`。

### B8 版本一致

```
package.json      : 1.7.3
git tag           : v1.7.3
部署副本 package.json : 1.7.3
```

### B9 部署干净

```powershell
git -C C:\Users\<you>\.dsh\bundles-src\dsh-mech-workbench status --porcelain   # 空
node test/verify_installed.mjs                                                 # 11/11
```

### B10 无绝对路径

```powershell
python tools/check_abs_paths.py
B5 绝对路径检查：0 命中（三个禁词）—— 通过
```

扫描范围：`scripts/`、`tools/`、`lib/`、`index.js`（`.py/.js/.mjs/.cjs/.ts`）。

---

## 6. 版本与部署

发版流程按仓库 `RELEASING.md`，部署按任务书 §5（只许 `git fetch` tag + `reset --hard`，禁止 `robocopy`）：

```powershell
# 1) tag（annotated，只打一次）
git -C D:/DSHwork/v173-work tag -a v1.7.3 -m "1.7.3"

# 2) bundle（含全部历史与 tag）
git -C D:/DSHwork/zcode-v161 bundle create D:/DSHwork/zcode-v161-v173.bundle --all

# 3) 部署副本：fetch tag → reset --hard → 必须干净
git -C <部署副本> fetch D:/DSHwork/zcode-v161-v173.bundle refs/tags/v1.7.3:refs/tags/v1.7.3 --force
git -C <部署副本> reset --hard v1.7.3
git -C <部署副本> status --porcelain          # 空

# 4) 安装产物端到端验证
node test/verify_installed.mjs <部署副本>     # 11/11
```

部署副本 `C:\Users\<you>\.dsh\bundles-src\dsh-mech-workbench` 与 live profile 是 junction
（`profiles/desktop/node_modules/dsh-mech-workbench` → 该目录），`reset --hard v1.7.3` 后 DSH 加载的就是本版。

交付副本（只许 `git archive`）：

```powershell
python D:/DSHwork/mech-iteration-v1.2/build-delivery.py v1.7.3 D:/DSHwork/zcode-v173
python D:/DSHwork/mech-iteration-v1.2/compare-dirs.py ...   # 与 git archive 逐文件一致
```

---

## 7. 改动清单（19 个文件）

| 文件 | 作用 |
|---|---|
| `scripts/schematic_labels.py` | 8pt 稠密度量、R26 与门同口径、merge 长墨迹、`gate_free`、按图 `label_gap`、R27 软旗 |
| `scripts/schematic_tikz.py` | `SIZE_CEIL_DENSE_CM=14` + 8 张白名单（只对命中生效） |
| `scripts/schematic_v2.py` | mpl 通道标签字号随 `label_pt` |
| `tools/tikz_emit.py` | 按 `spec.label_pt` 生成 `\fontsize{8}{9.6}` |
| `tools/tikz_sidecar.py` | 新增 `block_borders`（`block_rects` 仍空，oracle 契约不变） |
| `test/cases/schematic_specs.py` | 8 张白名单登记 `size_cm:14` + `label_pt:8`（G19/G26 另登 `label_gap`） |
| `test/cases/tikz_cases.py` | 白名单页上限判据（白名单 ≤14cm，其余 ≤10cm；短边仍 ≥5cm） |
| `test/cases/tikz_geom_cases.py` | 6 并发 + `block_borders` 判据 |
| `test/cases/tikz_oracle_mutation_cases.py` | 基线渲染去重 |
| `test/cases/schematic_dirty_cases.py` | 6 并发（判据/行序/泄漏项不变） |
| `test/cases/schematic_backend_cases.py` | D1 单独、D2-D6 5 并发 |
| `test/cases/schematic_real_problems.py` | 3 并发 |
| `test/cases/readback_cases.py` | 3 并发 + 输出缓冲按原序回放 |
| `test/reading_cases.py` | Pillow 路径剥 PYTHONPATH；numpy shim 前置；缺产物防 traceback |
| `test/e2e_schematic_problem.py` | 子进程 PYTHONPATH 改为合并 |
| `test/run_all.py` | 依赖自举、双车道、同脚本互斥、探测隔离 |
| `tools/sch_render_golden.py` | `--gate` 并发 6→12 |
| `package.json` | 1.7.2 → 1.7.3 |
| `CHANGELOG.md` | `## [1.7.3] - 2026-11-13` |

---

## 8. 已知限制（如实登记）

1. 8 张稠密图页宽 14cm（A4 正文约 16cm，可容纳）；其余图仍 ≤10cm。
2. 8pt 只对这 8 张生效，`label_width()` 按 `label_pt` 分档（≤8.5pt 用稠密度量），其余图仍 10pt。
3. G19/G26 的 `label_gap` 是按图登记的数据（0.34 / 0.20），不是新的候选面自由度；新增稠密图若压线，
   需要按同样方式登记，不能靠全局 GAP 扫。
4. `run_all` 的依赖自举依赖本机存在可用的 site-packages；找不到时按原样降级并如实 SKIP，
   不会把缺依赖伪装成通过（`--require-python` 仍 exit 2）。

---

## 附录：证据文件

`b1-geom-34-r5.log`、`b2-before.log`、`b3-mutations-r3.log`、`b6-dirty-r2.log`、
`b6-dirty-v172.log`、`b6-dirty-v172-bare.log`、`b7-runall-r1.log`、`b7-runall-final.log`、
`routeB-target.log`、`gap024-scan.log`、`gap026-scan.log`、`gap028-scan.log`、`gap034-scan.log`、
`probe-g3g8.log`、`routeB13-target.log`（均在工作树根目录，未纳入提交）。
