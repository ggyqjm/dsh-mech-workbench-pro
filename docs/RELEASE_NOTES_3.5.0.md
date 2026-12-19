# 3.5.0 发布说明（2026-12-19）

本版本在 v3.4.0 常驻 worker / 结果缓存 / 紧凑 schema 架构之上做一次**架构贴合升级**：
不改 16 个工具的参数契约，不改任何算子的数值结果、校核项或错误文案，重点补齐缺失 op、消除内核与表达式求值瓶颈、
让缓存与读题链路真正复用。

## 关键指标（相对 v3.4.0 `f4874f5`）

| 指标 | v3.4.0 | v3.5.0 | 变化 |
|---|---:|---:|---:|
| 官方示例覆盖的内核 op | 308 / 318 | **318 / 318** | **+10，补齐全部缺失示例** |
| golden 基准条目 | 545 | **564** | +19，0 diff |
| 308 个共同 op 禁用缓存总耗时（含 worker 往返） | 4,287.9 ms | **1,420.2 ms** | **−66.9%（3.02×）** |
| 全部 318 op 同口径总耗时 | — | **1,469.2 ms** | — |
| 超过 50 ms 的 op 数 | 8 | **2** | −6 |
| `ee:convolution_continuous` | 1,693.3 ms | **12.9 ms** | **131×** |
| `signal:sysresp` | 67.3 ms | **5.1 ms** | **13×** |
| `semi:fermi_dirac / fermi_temperature / fd` | 58.7–63.2 ms | **3.3–4.9 ms** | **12×–19×** |
| `ee:rectifier` | 114.9 ms | **80.0 ms** | 1.4× |
| `signal:fourier_series`（worker 内） | 30.9 ms（新 worker 首次还会冷加载 sympy ~0.95 s） | **8.1 ms**（不加载 sympy） | 3.8× + 消除冷启动 |
| 16 工具常驻 schema | 13,876 B | **13,876 B** | 不增加上下文 |
| 同图换名/复制 OCR/视觉缓存 | 不命中 | **命中** | 路径无关内容寻址 |
| 读题同图同参数第二次 | 重跑 preprocess | **跳过 preprocess** | 预处理产物缓存 |

> 单次 profile 的完整数据、测量口径、剩余瓶颈与代价评估见
> [`docs/reports/REPORT-PERF-V3.5.md`](reports/REPORT-PERF-V3.5.md)；架构细节见
> [`docs/architecture-runtime-v3.5.md`](architecture-runtime-v3.5.md)。

## 主要改动

### 1. 无 sympy 表达式求值层
- 新增 `scripts/exprsafe.py`：从 `symbolic.py` 抽出的受限 AST 数值求值器，纯标准库 + NumPy，保留全部防代码注入与 DoS 校验、报错文案逐字不变。
- `symbolic.py` 复用 `exprsafe`（`SpecError` 同一类）；`signal.py` 的 `fourier_series / fourier_transform / sysresp` 等表达式求值优先走 `exprsafe`，模块缺失时回退旧路径。

### 2. 内核快路径
- `ee:convolution_continuous`：常数 / 单项式 / 指数及乘积组合走解析积分（采样也无需 sympy），其他组合自动回退 sympy 原积分。
- `ee:rectifier`：时域求解仅保留末两个纹波周期波形，保留 `total_points` 精确回报；导通判定内联。
- `signal:sysresp`：1–2 阶系统标量 RK4 展开，n≥3 保留 NumPy 路径。
- `semi` 费米半积分：NumPy 向量化 8192 段 Simpson 等价实现、阈值与 `f_half` 缓存。

### 3. 补齐 10 个缺失示例 op
`digital:gate_cost / kmap_minimize / logic_verify / truth_table`、`ee:ac_sweep / tran`、`symbolic:decompose / dist / markov / rk4`。
每项均验证 `ok=true`、checks 通过，并纳入 golden（564 条，其中 9 条为新增 `symbolic` op 的枚举分支种子）。

### 4. 运行时与读题链路
- `lib/python_worker.py` / `lib/worker_pool.js`：自适应轮询（热窗口 1–2 ms，空闲 4–8 ms）。
- `lib/python.js`：`resolvePython` 按「解释器 × 模块」增量缓存并单飞；`vision.py` / `ocr_whitelist.py` 的缓存键改为路径无关内容令牌（`@content:N` + 字节数:SHA-256），同图复制/改名/重读命中、改图失配。
- `index.js`：`mech_read_problem` 并行执行视觉第二读者与 OCR；新增预处理产物顺序重读缓存（LRU 16，校验输出文件存在）。

### 5. 文档与回归
- 新增 `docs/architecture-runtime-v3.5.md`、`docs/reports/REPORT-PERF-V3.5.md`、本发布说明。
- 6 个随包技能补充「运行时调用建议（v3.5.0）」；`docs/tool-reference.md`、`README.md`、`CHANGELOG.md`、`package.json` 版本同步到 3.5.0。
- `test/runtime_cases.mjs` 扩充至 8 项（路径无关缓存、读题预处理缓存）。

## 验证
- `node test/runtime_cases.mjs`：**8/8 通过**。
- `node test/selftest.mjs`：**38/38 通过**；`tool_list`、`windows_fix_cases` 6/6、`audit_no_python` 4/4 通过。
- `python3 tools/golden_check.py`：**564 条 0 diff**；`gen_branch_seeds --check` 仍缺 0；`b1_cases` 57/57、`tran_cases` 11/11 通过。
- 全量 318 个 op：worker vs 一次性子进程 **318/318 一致、0 diff**；禁用缓存 profile 全部 `ok=true`。
- 回退开关验证：`DSH_MECH_WORKER=0` / `DSH_MECH_CACHE=0` / `DSH_MECH_SCHEMA=full` 均保留可用。

## 已知取舍与未覆盖项
- 剩余瓶颈：`symbolic:laplace` ~111 ms、`ee:rectifier` ~80 ms、`signal:fourier_transform` ~50 ms，属算法/符号库本身成本。
- 本地缺 `tectonic` / TeX cache / pymupdf，`test/run_all.py` 相关图形基线需带可选依赖的 CI 覆盖；与 v3.4.0 基线一致。
- 尚未在真实弱模型上定量评估常驻说明变短后的「首次猜 op」行为成本。