# v3.5.0 性能与完备性报告（2026-12-19）

本报告对比基线 **v3.4.0**（`f4874f5`，已合并 PR #5）与候选 **v3.5.0**。目标：在不改变任何算子数值结果、
校核项、错误文案与 16 个工具参数契约的前提下，贴合 v3.4.0 的常驻 worker / 结果缓存 / 紧凑 schema，进一步降低延迟、
补齐缺失 op，并让缓存与读题链路真正复用。

测量环境：Linux 4 核云主机、Node v22.23.4、Python 3.12.11（含 numpy/PIL/matplotlib）、tesseract 可用；无 tectonic/TeX cache。
基线在独立 `git worktree`（`HEAD=f4874f5`）中运行，两棵树均使用同一个 profiling 脚本；
全部测量设置 `DSH_MECH_CACHE=0`、`DSH_MECH_WORKER=1`，每个脚本先用第一个示例预热模块导入后再逐 op 计时（单次，非多次中位数；
sympy 内部缓存会让单个 symbolic op 的先后测量有 ±10–20 ms 波动）。

## 1. 全量 op 示例性能

| 指标 | v3.4.0 基线（308 个已有示例） | v3.5.0（同 308 个共同 op） | 变化 |
|---|---:|---:|---:|
| 逐 op `runScript` 总耗时（含 Node→worker 往返） | 4,287.9 ms | 1,420.2 ms | **−66.9%（3.02×）** |
| 318 个 op（含补齐的 10 个）总耗时 | —（缺 10 个示例） | 1,469.2 ms | — |
| 超过 50 ms 的 op 数 | 8 个 | **2 个** | −6 |
| 失败 op 数 | 0 | 0 | 无变化 |

### 1.1 主要提速 op（同一示例、同一解释器、禁用缓存）

| op | v3.4.0 | v3.5.0 | 提速 | 优化手段 |
|---|---:|---:|---:|---|
| `ee:convolution_continuous` | 1,693.3 ms | 12.9 ms | **131.3×** | 初等 AST 解析积分快路径，不支持组合回退 sympy |
| `semi:fermi_dirac` | 63.2 ms | 3.3 ms | **19.2×** | NumPy 向量化 8192 段 Simpson + η 缓存 |
| `semi:fermi_temperature` | 57.6 ms | 3.3 ms | **17.2×** | 同上 |
| `signal:sysresp` | 67.3 ms | 5.1 ms | **13.2×** | 1–2 阶标量 RK4 展开 |
| `semi:fd` | 58.7 ms | 4.9 ms | **12.1×** | 费米半积分向量化 |
| `signal:fourier_series` | 30.9 ms | 8.1 ms | **3.8×** | 无 sympy 的 `exprsafe` 数值求值（冷调用另计，见 §1.2） |
| `ee:rectifier` | 114.9 ms | 80.0 ms | 1.4× | 末两周期波形裁剪 + 导通判定内联 |

其余轻量 op 的 2–10 ms 差异主要来自循环内 Node/worker 轮询自适应后波动，不再单独列项。
`sympy` 重型 op 仍是剩余大头：`symbolic:laplace` 110.8 ms、`symbolic:integral` 38.6 ms、`symbolic:dsolve` 37.4 ms；
`symbolic:integral` 在两次单发测量间由 13–40 ms 波动，属于 sympy 缓存热状态变化而非回归。

### 1.2 表达式 op 的冷启动

v3.4.0 中 `signal.py` 的表达式 op 首次调用会经 `_get_sym()` 导入 `symbolic`，进而导入 sympy（实测约 0.95 s）。
v3.5.0 抽出 `scripts/exprsafe.py`（纯标准库 + NumPy）后：

- 新解释器直接运行 `signal.py --spec-json '{"op":"fourier_series",...}'`：**约 158 ms 进程总耗时**（含 Python 启动 + NumPy 导入），返回 `ok=true`；
- 常驻 worker 内 `fourier_series` 示例：**8.1 ms**；
- 只有真正需要符号精确解的 `symbolic.py` / `solve_math` 才承担 sympy 导入（约 1.1–1.5 s 冷启动，与旧版一致）。

### 1.3 完备性补齐

`scripts/op_examples.json` 原缺 10 个 op（15 个域共 318 op，旧文件只有 308 条示例）。已补齐并实测：

`digital:gate_cost`、`digital:kmap_minimize`、`digital:logic_verify`、`digital:truth_table`、`ee:ac_sweep`、`ee:tran`、
`symbolic:decompose`、`symbolic:dist`、`symbolic:markov`、`symbolic:rk4`。

- `--list-ops` 复查：**318/318** 个 op 均带 `example_spec`；
- 新增 `symbolic:decompose/dist/markov` 的 9 条枚举分支种子，golden 合并为 **564 条**（318 op_default + 236 op_seed + 10 preset），`golden_check.py` **0 diff**；`gen_branch_seeds --check` 仍缺 0。

## 2. 运行时与读题链路

| 项目 | v3.4.0 | v3.5.0 | 说明 |
|---|---:|---:|---|
| `resolvePython` 增量探测 | 每个 requirement 重新 spawn 探测 | numpy 缓存后 PIL 增量 ~70 ms、matplotlib 增量 ~262 ms | 模块级缓存 + 并发单飞 |
| `runScript('ee.py', bjt)` worker 热调用 | ~5–6 ms | **2.7–3.7 ms** | 热窗口自适应轮询 |
| 同图换路径/改名的 OCR/视觉缓存 | 因路径不同不命中 | **命中**（`workerRuns 1→1`） | 内容令牌替代原始路径 |
| 读题：同图同参数第二次 | 重新运行 preprocess | **跳过 preprocess**（实测总 workerRuns 2+1） | 预处理产物 LRU 16，校验文件存在 |
| 读题：视觉第二读者 + OCR | 串行相加 | **并行**（`Promise.all`） | 外部视觉 API 与本地 OCR 不互相阻塞 |
| 16 工具常驻 schema | 13,876 B | 13,876 B | 不增加模型上下文 |

`test/cost_probe.mjs` 本轮实测（单次代表调用，非严格基准）：读题 308.2 ms、简支梁 242.2 ms、`viz_figure` 827.7 ms、
`ee_analyze` 11.9 ms、`signal_analyze` 6.1 ms、`solve_math`（首次 sympy 冷启动）1,618.1 ms；
单轮总上下文仍为 15,333 B ≈ 4,432 tok。

## 3. 是否有牺牲 / 代价

| 维度 | 结论 |
|---|---|
| 算子数值、校核项、错误文案 | **无牺牲**：564 条 golden 0 diff；318/318 op worker 与一次性子进程逐字节一致（0 diff）；`b1_cases` 57/57、`tran_cases` 11/11 |
| 工具参数名/类型/必填/enum/默认值 | **无变化**：常驻 schema 仍 13,876 B |
| 缓存正确性 | 图片缓存改为路径无关后，键仍包含完整内容摘要（字节数 + SHA-256）与其余 spec 字段，改图必失配；仅缓存成功结果（`ok !== false`）；缺文件不缓存 |
| 读题预处理缓存 | 键含 `src` 路径 + size + mtime(ms) + `outDir` + ops/max_side/split；命中前校验 main 与全部 outputs 存在，被清理即重算；返回旧产物路径在同一 `outDir`，语义不变 |
| 内存 | 常驻 worker 与 v3.4 相同上限（每解释器 ≤3 进程）；新增 `exprsafe` 极小模块、预处理缓存 ≤16 条、内容键摘要列表仅调用期存在 |
| 首次调用延迟 | 不差于旧版；表达式类 op 首次不再冷加载 sympy（显著下降）；sympy 精确 op 仍需冷导入（与旧版持平） |
| 回退 | `DSH_MECH_WORKER=0`、`DSH_MECH_CACHE=0`、`DSH_MECH_SCHEMA=full` 全部保留 |

**未消除的剩余瓶颈（如实说明）**：
- `ee:rectifier` 仍约 80 ms、`symbolic:laplace` 约 110 ms，属于算法/符号库本身成本；
- `signal:fourier_transform` 约 50 ms（FFT 插值路径，已比 v3.3.6 的 684 ms 快一个量级）；
- 本地环境缺少 `tectonic` / TeX cache / pymupdf，`test/run_all.py` 中相关图形基线无法在本机全量验证，需由带可选依赖的 CI 覆盖（与 v3.4.0 基线一致，非本轮引入）。

## 4. 回归清单

| 测试 | 结果 |
|---|---|
| `node test/runtime_cases.mjs` | **8/8 通过**（新增路径无关缓存、读题预处理缓存） |
| `node test/selftest.mjs` | **38/38 通过** |
| `python3 tools/golden_check.py` | **564 条 / 564 条，0 diff** |
| `python3 test/cases/b1_cases.py` | **57/57，失败 0** |
| `python3 test/cases/tran_cases.py` | **11/11 通过** |
| `node test/cases/tool_list.mjs` | 16 工具，PASS |
| `node test/windows_fix_cases.mjs` | 6/6 通过 |
| `node test/audit_no_python.mjs` | 4/4 通过 |
| 318 op worker vs legacy | **318/318 一致，0 diff** |
| 318 op 禁用缓存 profile | 全部 `ok=true`，合计 1,469.2 ms |