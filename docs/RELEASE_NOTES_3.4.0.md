# 3.4.0 发布说明（2026-12-19）

本版本是一次**运行时架构级调用成本优化**：不修改任何学科内核算子、不改工具参数契约、不改返回值与错误文案，
把成本集中到三个可独立回退的层：常驻 Python worker、确定性结果缓存/并发合并、渐进披露 schema。

## 关键指标（相对 v3.3.7 `60d76b0`）

| 指标 | v3.3.7 | v3.4.0 | 变化 |
|---|---:|---:|---:|
| 16 工具常驻 schema | 22,624 B / ≈6,539 tok | 13,876 B / ≈4,010 tok | **−38.7%** |
| 单轮总上下文（常驻 schema + 典型链路 render） | 24,080 B / ≈6,960 tok | 15,333 B / ≈4,432 tok | **−36.3%** |
| 对历史 v3.0.1 常驻 schema（36,393 B） | — | 13,876 B | **−61.9%** |
| `selftest.mjs` 38 项耗时（3 次中位数） | 11,871 ms | 6,607 ms | **−44.3%（1.80×）** |
| 典型热调用：`ee/semi/signal/rf/comm/mcu` | 108–256 ms/次 | 5.4–6.5 ms/次 | **19×–47×** |
| `symbolic.py`（sympy）热调用 | 1,174 ms/次 | 11.1 ms/次 | **106×** |
| 相同 spec / 同图缓存命中 | 无 | 0.1–0.7 ms | — |

首次冷调用的耗时与旧版基本持平；加速从同一宿主的第二次调用开始。完整数据、代价评估与测量方式见
[`docs/reports/REPORT-COST-V3.4.md`](reports/REPORT-COST-V3.4.md)。

## 架构改动

### 1. 常驻 Python 执行层
- 新增 `lib/python_worker.py`：只依赖标准库的常驻执行器，通过文件通道（`req.json` / `resp.json` / `ready.json`）通信，
  适配受限沙箱无法使用 pipe stdio 的环境；模块级缓存脚本模块与重依赖导入。
- 新增 `lib/worker_pool.js`：每个 Python 解释器一个进程池（默认上限 3，`DSH_MECH_WORKERS=1..8`），
  串行复用、并发懒扩容、超时杀进程树并在下次调用自动重建、父进程退出清理临时目录。
- `lib/python.js`：`runScript` 默认走 worker，`DSH_MECH_WORKER=0` 退回旧一次性子进程；
  worker 启动失败（spawn 失败）自动回退旧路径。
- 逐字节复刻脚本 CLI 语义：`analyze.py` 完整 argv；`ee/semi/digital/hf/ic/process`、`comm/concept/mcu/analog/dsp/em`、
  `symbolic` 分别复刻 `_clean_obj` / `jsonsafe.apply_to` / 纯 JSON 输出、换行、退出码与未捕获异常 JSON 包装。

### 2. 确定性结果缓存 + 并发合并 + 内容寻址
- `lib/python.js` 内存 LRU 缓存（256 条，单条 ≤2 MB）：
  - 纯计算脚本（全部 17 个无文件副作用的算子/审计脚本：`analog/analyze/audit/comm/concept/digital/dsp/ee/em/hf/ic/mcu/process/rf/semi/signal/symbolic`）的键为
    `解释器路径 + 脚本名 + 脚本修订(size:mtime) + 键序规范化 spec`；
  - `vision.py` / `ocr_whitelist.py` 为内容寻址：键包含输入图片的绝对路径、字节长度与 SHA-256，
    同图重复调用直接复用结果，改图自动失效重算；不缓存缺文件/不可读/失败结果。
- 同键并发请求合并：只执行一次 worker，等待者拿到独立 JSON 副本；首个调用返回原始解析对象。
- `DSH_MECH_CACHE=0` 可关闭缓存与并发合并。

### 3. 渐进披露 schema
- 新增 `lib/tool_schema.js`：只投影工具 `description` 与参数 `description`，不改参数名/类型/必填/enum/默认值。
- `index.js` 注册前套用紧凑 schema；`DSH_MECH_SCHEMA=full` 可还原 v3.3.7 详细版。
- 完整字段手册落到新增的 [`docs/tool-reference.md`](tool-reference.md)；6 个随包技能追加「工具字段速查」章节，
  仅在模型按需加载技能时进入上下文；同时修正 `electrical-signals-circuits` 中 `porn` → `polarity:"pnp"` 错字。

### 4. 文档与回归
- 新增 `docs/architecture-runtime-v3.4.md`（协议、缓存键、环境变量、风险边界）、
  `docs/reports/REPORT-COST-V3.4.md`、本发布说明与 `test/runtime_cases.mjs`。
- CI：`selftest` 作业新增 `node test/runtime_cases.mjs`；Python 语法门覆盖 `lib/`。
- 版本号升至 `3.4.0`。

## 缺陷修复
- **worker 缺少 dict 返回内核的 CLI 序列化**：初版 worker 只包装了 6 个内核，导致 `dsp/em/analog/process/digital/ic/hf`
  在 worker 路径 stdout 为空；现已补齐全部 13 个 `main()->dict` 内核的 cleaner、换行、退出码及未捕获异常包装。
- **缓存键跨解释器冲突**：纯计算/内容寻址缓存键未包含 Python 解释器路径，多解释器场景可能复用另一解释器的结果；
  现已把解释器路径纳入键前缀。
- **改图测试断言偏弱**：`runtime_cases.mjs` 现在严格断言改图后 `cacheHits` 不增长且 `workerRuns` 恰好 +1。

## 验证
- `node test/runtime_cases.mjs`：**6/6 通过**（11 个脚本/错误路径逐字节一致、缓存键序无关/独立对象、并发合并 1 次执行、
  1 ms 超时后自动恢复、同图命中/改图重算、紧凑 schema 16 工具 13,876 B）。
- `node test/selftest.mjs`：**38/38 通过**（3 次均约 6.6 s）。
- 全量 308 个 op 示例 worker vs legacy 对照：**308/308 一致、0 diff**（覆盖全部 15 个命名空间；含 dsp/em/analog 等本轮修复的 dict 返回内核）
- `python test/run_all.py`：本机原始轮 **48 PASS / 30 FAIL**（10 分钟超时中止重试）；30 项失败均为环境/平台基线差异：缺 `tools/bin/tectonic`、`tools/tex-cache`、CJK 下标字形，以及 Linux 上本就标定不同的图布局用例（已用干净基线 `60d76b0` 对照确认 `figure_cases`、`figure_audit_cases`、`reasoning_cases` 同样失败）。带可选依赖的便携子集由 PR CI 验证。
- 回退开关验证：`DSH_MECH_WORKER=0` / `DSH_MECH_CACHE=0` / `DSH_MECH_SCHEMA=full` 均可独立切换。

## 已知取舍
- 常驻说明变短后，模型首次使用不熟悉的 op 可能需要查随包技能或 `docs/tool-reference.md`；未知 op 的报错仍列出全部可用 op。
- 常驻 worker 与内存缓存会占用少量常驻内存（每解释器最多 3 个进程，LRU ≤256 条），退出进程即释放。
- 尚未在真实弱模型上定量评估“首次猜 op”的行为成本；这是文档层面已提示、后续可做行为基准的剩余项。