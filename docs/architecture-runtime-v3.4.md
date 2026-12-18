# v3.4.0 运行时架构：常驻 worker、结果缓存与渐进披露 schema

v3.4.0 的目标是压低插件在**模型上下文、工具延迟、重复调用/视觉 API 费用**三个维度上的调用成本，
同时不改变任何算子的数值结果、错误文案和对外工具契约。

本次没有修改 `scripts/` 下的学科内核和算子实现；全部改动集中在 Node 运行时层、schema 投影层与文档。

## 1. 三层结构

```
模型上下文
  └─ index.js 注册工具 → lib/tool_schema.js 投影紧凑 schema（常驻 ~13.9 KB）
         │                         └─ 完整字段手册：docs/tool-reference.md + 6 个随包技能
         ▼
工具调用 → lib/python.js（缓存 / 并发合并 / 统计 / 回退开关）
         ├─ lib/worker_pool.js ── 文件通道 ── lib/python_worker.py（常驻解释器 + 模块缓存）
         └─ 旧一次性子进程路径（DSH_MECH_WORKER=0 或 worker 启动失败时兜底）
```

### 1.1 常驻 Python worker（`lib/python_worker.py` + `lib/worker_pool.js`）

- **为什么不用管道 stdio**：受限沙箱里 `spawn` 带 pipe 会 `EPERM`，历史一次性路径也是把 stdout/stderr 落到文件。
  worker 沿用文件通道：每个 worker 一个临时目录，Node 原子写 `req.json`，Python 写 `resp.json`；
  启动完成写 `ready.json`；空闲 300 秒或父进程退出时退出，临时目录由 Node 清理。
- **模块复用**：`ScriptHost` 对每个脚本只 `exec_module` 一次，numpy/PIL/matplotlib/sympy 等重依赖在进程内保持热状态。
  导入名冲突时（如 `signal.py`）使用私有模块名，脚本目录仍排在 `sys.path` 首位，兄弟模块 `import symbolic / constants` 正常共享。
- **CLI 语义复刻**：worker 仍以 `[script_path, "--spec", specPath]` 形式调用 `main`，`analyze.py` 传完整 argv；
  `ee/semi/comm/mcu/concept/symbolic` 由 worker 复刻各自的 `_clean_obj` / `jsonsafe.apply_to` / `json.dumps` 包装与换行；
  执行期间用 `os.dup2` 把 fd 1/2 重定向到文件再恢复，stdout/stderr/退出码与一次性进程逐字节一致。
- **进程池**：每个 Python 解释器路径一个池，默认最多 3 个 worker（`DSH_MECH_WORKERS=1..8`）。
  串行调用始终复用同一个进程；只有并发调用才懒启动额外 worker。超时的 worker 整棵进程树被杀掉并在下一次调用自动重建。
- **兜底**：worker 启动失败（`spawnFailure`）自动退回旧的一次性子进程路径，不会让工具整体不可用。

### 1.2 确定性结果缓存与并发合并（`lib/python.js`）

- **纯计算缓存**：全部 17 个无文件副作用的算子/审计脚本——`analog, analyze, audit, comm, concept, digital, dsp, ee, em, hf, ic, mcu, process, rf, semi, signal, symbolic`（均以 `.py` 结尾）。
  键 = `python 解释器路径 + 脚本名 + 脚本文件修订(size:mtime) + 键序规范化后的 spec JSON`；
  因此换解释器、改脚本、改参数都会失效，仅调整对象键顺序仍命中。
- **内容寻址缓存**：`vision.py`、`ocr_whitelist.py` 额外对 `images/src/image/path` 文件做 SHA-256，
  键包含绝对路径、字节长度与摘要；同一张图重复读题/OCR 直接复用结果，图片内容一变即失效。
  文件缺失或不可读不生成缓存键，交给脚本报原始错误。
- **只缓存成功结果**：`ok === false` 或 JSON 序列化失败不写入缓存；单条上限 2 MB，LRU 上限 256 条。
- **同键并发合并**：同一键的并发请求只运行一次 worker，等待者获得从 JSON 克隆的独立对象，避免可变引用共享。
- **首次返回**：首个请求返回原始解析对象；并发合并的等待者返回独立副本。

### 1.3 渐进披露 schema（`lib/tool_schema.js` + 技能速查）

- `index.js` 注册每个工具前经 `applyCompactSchema(definition)` 投影，只改 `description` / 参数 `description`，
  **不改**参数名、类型、必填、enum、默认值和执行逻辑。
- 常驻文案只保留：这个工具何时用、必填参数、关键约束、典型 op 提示、完整参考去向。
  原先展开的 op 全表、字段方向/单位/示例迁到：
  - `docs/tool-reference.md`（完整字段手册，由 v3.3.7 详细 schema 生成）
  - 6 个随包技能的「工具字段速查」章节（只在模型按需加载对应技能时进入上下文）
- 排障/兼容时设 `DSH_MECH_SCHEMA=full` 可使用旧详细 schema（输出体积回到约 22.6 KB）。

### 1.4 环境变量

| 变量 | 默认 | 作用 |
|---|---|---|
| `DSH_MECH_WORKER` | 启用 | `0` 关闭常驻 worker，全部退回一次性子进程（对照/排障） |
| `DSH_MECH_WORKERS` | `3` | 每个解释器的 worker 池上限，合法范围 1–8 |
| `DSH_MECH_CACHE` | 启用 | `0` 关闭结果缓存与并发合并 |
| `DSH_MECH_SCHEMA` | 紧凑 | `full` 恢复 v3.3.7 详细工具 schema |

## 2. 行为与风险边界

- **数值与错误文案**：runtime 回归 9/9 个代表性脚本/错误路径 worker 与一次性进程逐字节一致；
  后台 308 个 op 示例全量对照（worker/cache 开 vs 关）全部一致。
- **动态外部数据**：`vision.py`、`ocr_whitelist.py` 只按输入图片内容缓存，不缓存随时间变化的服务端状态；
  缓存只在单次 Node 进程生命周期内存在（进程退出即销毁），不落盘、不跨会话共享。
- **脚本文件热更新**：纯计算缓存键含脚本 size+mtime，脚本更新后旧缓存自然失效；worker 若已加载旧模块，
  重启宿主后才会重新导入（与 Node ESM 模块缓存一致）。
- **超时恢复**：worker 超时会杀掉整棵进程树并清理临时目录；下一次调用自动新建 worker。
- **首次冷启动**：worker 首次调用仍需启动 Python 并导入重依赖，耗时与一次性进程基本持平；
  收益从第二次调用起体现（典型 6–11 ms，sympy 类可达 10–100×）。
- **长时任务**：单个请求阻塞 worker 期间，池内其他 worker 可并行处理；池满时 Node 排队等待空闲 worker。

## 3. 回归入口

```bash
node test/selftest.mjs         # 38/38，覆盖 16 工具主链路
node test/runtime_cases.mjs    # 6 项：等价性 / 缓存 / 并发合并 / 超时恢复 / 内容寻址 / schema
node test/cost_probe.mjs       # 上下文成本与代表性调用耗时
python test/run_all.py         # 需要独立 Python/pytest 环境的完整回归
```