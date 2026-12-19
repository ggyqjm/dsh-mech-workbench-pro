# v3.5.0 架构贴合升级：内核快路径、无 sympy 表达式层与路径无关缓存

v3.5.0 不改变 16 个工具的参数契约、318 个内核 op 的数值结果与错误文案，重点解决 v3.4.0 常驻运行时之上仍然存在的四类浪费：

1. 少数内核 op 仍是算法级瓶颈（`convolution_continuous`、`rectifier`、`sysresp`、费米积分）；
2. `signal.py` 的表达式 op 只因求一个数值表达式就冷加载 sympy（~0.95 s）；
3. worker / Node 轮询的固定间隔对短任务偏慢，解释器探测重复执行，图片缓存被临时文件名绑死；
4. 读题链路视觉与 OCR 串行，同图同参数重复预处理无法复用产物；
5. 318 个声明 op 中有 10 个缺少示例与 golden 覆盖。

## 1. 内核层

### 1.1 公共受限表达式求值层 `scripts/exprsafe.py`

- 从 `symbolic.py` 抽出 `SpecError`、`_guard`、`_strip_equals`、`_NUM_ENV`、`_validate_numeric_ast`、`_numeric_func`，只依赖标准库 `math` 与 NumPy，**不导入 sympy**。
- 保留全部既有安全边界：黑名单片段、AST 白名单（禁止属性/下标/列表/非数值常量）、12 位整数上限、指数塔与超大指数拒绝、报错文案逐字一致。
- `symbolic.py` 改为复用同一实现（`SpecError = exprsafe.SpecError`），消除两份安全逻辑漂移风险。
- `signal.py` 的 `_expr_func` / `h(t)` / `ans(τ)` 求值优先走 `exprsafe._numeric_func`；模块缺失时回退旧 `_get_sym()` 路径。
- 效果：`fourier_series`、`fourier_transform` 等只做数值求值的 op 首次调用不再承担 sympy 导入；同一新 worker 中其他表达式 op 也不再被拖慢。

```
signal.py ──(表达式 op)──► exprsafe._numeric_func  (纯 NumPy，~0.2ms/表达式)
                              ▲
symbolic.py ──(共享)─────────┘   （symbolic 仍保留精确 sympy 路径）
```

### 1.2 算子快路径

| op | 优化方式 | 回退/等价保障 |
|---|---|---|
| `ee:convolution_continuous` | 受限 AST 初等解析快路径：常数、单项多项式、指数及乘积组合 `exp*const / mono*mono / exp*exp / exp*mono`（`t_min == 0`）直接解析积分，采样也无需 sympy | 其他组合、含一般函数表达式或解析失败自动 `fast_done=False` 后惰性导入 sympy 走原积分 |
| `ee:rectifier` | 时域只保留末两个纹波周期波形，省掉前面大量步的 `list.append` 与数组转换；导通判定内联；`sin/exp` 局部绑定、`twopi_f` 预计算 | `total_points` 仍按总步数精确回报；golden 校核 `v_avg/points/ripple` 不变 |
| `signal:sysresp` | 1–2 阶状态方程标量展开 RK4 快路径，去掉每步 NumPy 小数组开销 | n≥3 保留原 NumPy 路径；数值校验与 golden 一致 |
| `semi:fermi_dirac / fermi_temperature / fd` | 费米半积分用 NumPy 向量化 8192 段 Simpson 等价实现；Boltzmann 阈值进程内缓存；`f_half` 按 η 局部缓存 | 与旧实现差 <1e-13，golden 0 diff |

### 1.3 完备性：318/318 op 全示例

补齐的 10 个 op：`digital: gate_cost, kmap_minimize, logic_verify, truth_table`；`ee: ac_sweep, tran`；`symbolic: decompose, dist, markov, rk4`。
每条都实测 `ok=true` 且 checks 通过后追加到 `scripts/op_examples.json`；并为有枚举分支的新增 `symbolic` op 补 9 条 `branch_seeds`（`gen_branch_seeds --check` 缺失 0），合并进 golden（564 条）。

## 2. 运行时层（在 v3.4.0 基础上）

### 2.1 自适应轮询

- `lib/python_worker.py`：请求落地后 250 ms 热窗口内 1 ms 轮询，之后回落 `POLL_SECONDS=0.004`；空闲 TTL 在 sleep 后检查。
- `lib/worker_pool.js`：worker 就绪等待前 500 ms 用 2 ms 间隔、之后 8 ms；响应轮询前 300 ms 用 1 ms、之后 4 ms。
- 目的：短 op 的快路径真正反映为端到端 1–5 ms，而不是被固定 4–8 ms 轮询间隔吃掉。

### 2.2 解释器探测缓存与单飞（`lib/python.js`）

- `resolvePython` 内部新增 `candidateModuleCache`：以「候选解释器 × 模块名」缓存探测结果；先查 `numpy` 再查 `numpy+PIL` 时只补测增量模块。
- `resolving` Map 对同一 requirement 的并发探测单飞；spawn 错误/超时等瞬态失败不写缓存。
- 实测：resolve numpy 冷 ~137 ms，之后 PIL 增量 ~70 ms、matplotlib 增量 ~262 ms；`runScript('ee.py', bjt)` 热调用约 2.7–3.7 ms。

### 2.3 内容寻址缓存改为路径无关

- 旧键（v3.4.0）：`vision.py` / `ocr_whitelist.py` 的键包含输入图片绝对路径、字节数与 SHA-256；读题预处理每次生成带时间戳的新路径，导致同图重读永不命中。
- v3.5 键：把 `images/src/image/path` 路径字段替换为 `@content:N` 令牌，摘要列表只保留 `字节数:SHA-256`，其余 spec 字段（`task`、`provider`、`lang` 等）原样保留。
- 同图复制/改名/重读命中，同路径改图因摘要变化必失配；缺文件/不可读不生成缓存键，交给脚本报原始错误。

### 2.4 读题链路并行与预处理缓存（`index.js`）

- `mech_read_problem`：视觉第二读者（audit 或 transcribe）与 `ocr_whitelist.py` 都只依赖预处理后的 `main`，改为 `Promise.all` 并行；审计/转写错误仍分别落入 `auditError` / `visionError`，OCR 失败仍降级为 `{ok:false,skipped:true}`，不阻断主流程。
- 预处理产物缓存：`preprocessCacheKey` = `src 绝对路径 + size + mtime(ms) + outDir + ops/max_side/split`；命中时校验 `pre.main` 与全部 `pre.outputs[].path` 仍存在，缺任一文件即删除缓存并重跑；LRU 上限 16。
- 缓存返回的是旧一轮实际落盘的预处理产物路径（仍在同一 `outDir`），不共享可变对象；`outDir` 不同则键不同。

## 3. 等价性与边界

- **算子结果**：564 条 golden 0 diff；全量 318 op worker vs legacy 逐字节一致（0 diff）；`b1_cases` 57/57、`tran_cases` 11/11。
- **错误文案**：`exprsafe` 复制原实现的全部报错模板与安全校验，符号化路径仍抛同一 `SpecError` 类（`symbolic.SpecError is exprsafe.SpecError`）。
- **缓存安全**：纯计算缓存仍含解释器路径 + 脚本修订（size:mtime）；图片缓存只缓存 `ok !== false` 的成功结果，LRU 256 / 单条 2 MB 不变；读题预处理缓存校验所有输出文件存在。
- **运行方式**：默认仍走常驻 worker + 缓存；`DSH_MECH_WORKER=0`、`DSH_MECH_CACHE=0`、`DSH_MECH_SCHEMA=full` 可逐项回退。
- **内存/延迟代价**：新增 `exprsafe` 仅模块级 NumPy 引用与一个小 AST 节点集合；预处理缓存最多 16 条路径记录；`symbolic` 的 sympy 导入仍只在真正需要符号运算时发生。

## 4. 测试与回归

见 [`docs/reports/REPORT-PERF-V3.5.md`](reports/REPORT-PERF-V3.5.md)。关键入口：

```bash
node test/runtime_cases.mjs      # 8/8
node test/selftest.mjs           # 38/38
python3 tools/golden_check.py    # 564 条 0 diff
python3 test/cases/b1_cases.py   # 57/57
python3 test/cases/tran_cases.py # 11/11
```