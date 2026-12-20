# v3.7.0 全插件性能优化报告（2026-12-20）

## 目标与约束

在 v3.6.0（功能/视觉/网表/DRC/ERC 全部打通）基础上，对**整个插件**继续做大幅性能优化；约束是功能、视觉、网表与 DRC 任何一项变差就取消改动、不提交。本版只改执行路径、并行调度与运行时预热，不改求解语义、布局规则或渲染结果。

本报告包含两轮连续优化：第一轮把 76 例 bughunt 从 **92.96 s 压到 56.40 s**；第二轮继续针对 schc 路由/布局/标签热点与 Node/Python 运行时 worker 池深挖，把同一套 76 例进一步压到 **约 30 s（29.4–30.9 s，最终验证 30.11 s）**，同时保持 **77/77 张 SVG 逐字节一致**。

## 优化内容

### 1. schc 路由

- `route/astar.py`：扁平状态数组、4 元堆项、精确 Manhattan 场 DP 启发式、浅层 `cost_table`/`cost_unset`、5 参数 `edge_cost`、可选 `turn_blocked` bytearray 直接判定；复用网格 `_neighbor_table`。
- `route/hanan.py`：网格无向边分配紧凑 `edge_id`，邻居表携带 `(neighbor, direction, length, edge_id)`。
- `route/steiner.py`：每轮 Prim 只算一次 `_manhattan_field`；预计算 `turn_blocked`；按 `edge_id` 扁平原语缓存；hoist 节点坐标/配置；无 bundle 跳过 reward；用 `RouteStore.check_edge_xy` 避免每条边构造两个 Point。
- `route/conflicts.py`：`RouteStore` 增加 seen-stamp 去重；新增 `check_edge_xy`，内联轴对齐正交与点—线段距离判定（临界阈值回退原精确函数）；第二轮进一步把 bucket key 改为整数打包、缓存 `_edge_meta` 与 `check_edge_grid` 元数据、局部化 `EPS`/几何函数别名、引脚检查集合延迟分配。
- `route/router.py`：适配四元邻居元组；`_short_count` 增加 bbox + 0.03 必要剪枝。第二轮新增**多顺序尝试并行**：CPU≥2 且 nets≥5 或网格≥2500 节点时按滑动窗口预取候选布线顺序，结果仍严格按原顺序消费与打分，停止条件（2 个 clean）不变；Linux 用 `fork` 2–4 worker；**Windows 11 用可复用 `spawn` 进程池（2–3 worker，复用跨同一常驻 worker 的多次出图）**，创建/提交/结果异常自动回退顺序执行；`DSH_MECH_PARALLEL_ORDERS=0` 关闭，POSIX 上 `=spawn` 强制测试 Windows 路径。

### 2. schc 布局与几何

- `place/graph.py`：`transform_offset` 用分支替代旋转循环，`world_shape` 直接在旋转/镜像分支计算 bbox 与 pins，避免 4 个 bbox 角点与中间 Point 分配（2000 组随机变换 fuzz 与旧实现一致）。
- `place/constraints.py`：`evaluate` 只构造一次 sorted refs/boxes，keepout 违规用 boxes 内联判断，overlap 面积计算内联。
- `geometry.py`：`point_segment_distance` 对严格水平/垂直线段走无 Point 分配的等价算术，结果逐位一致。

### 3. schc 标签求解

- `label/solve.py`：冲突图构建使用分块 NumPy 向量化路径（`np.packbits(bitorder='little')` 生成 Python int 位掩码）；不可用 numpy 或多段 leader 时保留原纯 Python 回退；`_candidates_for`/`_filter_unary` 走显式循环；局部搜索把冲突计数合并为一次 bit_count 扫描；精确搜索先缓存每个候选的 dynamic cost 再排序。
- `label/candidates.py`：移除 `dataclasses.replace` 热调用；径向候选每个 gap 只调用一次 `face_box`（调用数约 31680→4800），内联 leader/face_anchor 计算，leader 固定 2 点直接 hypot。
- `label/model.py`：`LabelCandidate.__post_init__` 增加 len==2 leader 快路径。
- `label/conflicts.py`：bbox 快速拒绝、冲突组数组化等低风险减少临时对象。

### 4. 插件运行时与 worker 池

- `lib/python.js`：依赖探测默认用 `importlib.util.find_spec` 检查 matplotlib / numpy,sympy，不真实导入重包；`DSH_MECH_PROBE=full` 恢复严格探测。
- `lib/python_worker.py`：新增 `cmd:"preload"` 预导入 matplotlib(use Agg+pyplot)/sympy；第二轮增加 `schc` 预加载分支（导入 schc api/place/route/label/render 并加载符号库 JSON 缓存）。
- `lib/worker_pool.js`：worker 记录 `preloaded/preloadTargets/preloadPromise`；`prewarmWorker` 支持专用模块预热；第二轮修复 `acquireWorker` 的分配优先级：当同需求模块的 worker 正在预热时，先等它（最多 4000 ms），不再立刻拿一个不匹配的空闲 worker 导致重复冷导入；`schematic.py` 预热模块扩展为 `['matplotlib','schc']`。
- `index.js` / `lib/python.js`：工具调用结束后 250 ms 空闲窗口触发 `warmPythonRuntimes()`；第二轮新增**插件 apply 后 500 ms 空闲预热窗口**（若马上有工具调用则由 `beginToolCall` 取消，不抢连续调用 CPU），让模型推理/用户输入期间提前备好 matplotlib+schc 与 sympy worker。
- 实测：预热完成后的 `solve_math` 复用 sympy worker 由 2125 ms 降到约 162 ms（约 13×）；`viz_schematic` 复用 matplotlib+schc worker，调用期间不新增 worker（spawns 保持 2）。

## 验证与数据

### 正确性/等价性

| 项目 | 结果 |
|---|---|
| 76 例 bughunt | 76/76 `stage=done`；ERC/DRC/page/exam_hard 全 0；视觉审计 0 |
| SVG 哈希 | 干净目录重跑：77/77 张 SHA-256 与 v3.6.0 基线逐字节一致（两轮优化后最终验证仍 0 diff） |
| golden | 564 条（318 op_default + 236 op_seed + 10 preset）0 diff |
| 运行时/自测 | runtime_cases 8/8、selftest 38/38、b4 47/47、b1 57/57、tran 11/11、netlist_erc 全过 |
| Windows spawn 路径模拟（Linux 强制 `spawn`） | 76/76 done；29.55 s；ERC/DRC/page/exam_hard 全 0；77/77 SVG SHA-256 一致；常驻 worker 内 D36 连跑 4.45 s → 2.72 s（复用进程池） |
| 纯单线程回退（`PARALLEL_ORDERS=0`） | 76/76 done；38.31 s（v3.6.0 的 2.43×）；SVG 一致 |
| 环境基线限制 | `sch_render_golden --all --gate` 仍因缺少 tectonic 只有 9/42（mpl 9/9 正常），与基线一致，非本次回归 |

### bughunt 性能（同脚本、同机、顺序执行，2 vCPU Linux 云主机）

| 样例 | v3.6.0 | v3.7.0（最终） | 加速 |
|---|---:|---:|---:|
| 总计 76 例 | 92.96 s | **30.11 s**（波动 29.4–30.9 s） | **3.09×** |
| D36 2 位幅值比较器 | 8.540 s | 2.707 s | 3.15× |
| D31 3-8 译码器 | 7.951 s | 2.127 s | 3.74× |
| D27 交通灯 FSM | 7.992 s | 2.064 s | 3.87× |
| A33 两级 CMOS 放大 | 6.128 s | 1.626 s | 3.77× |
| A16 两级共射 | 3.825 s | 1.029 s | 3.72× |
| A32 三运放状态变量滤波器 | 3.366 s | 1.033 s | 3.26× |
| D32 4 位寄存器 | 2.577 s | 0.418 s | 6.17× |

对比 v3.7.0 第一轮结果 56.40 s，第二轮再快 **1.87×（−46.6%）**；相对 v3.6.0 基线为 **3.09×（−67.6%）**。

### 运行时单次调用（`test/cost_probe.mjs`，3 次中位数）

| 场景 | v3.6.0 | v3.7.0（最终） | 变化 |
|---|---:|---:|---:|
| mech_read_problem | 378.2 ms | 294.8 ms | −22.1% |
| mech_analyze | 287.6 ms | 261.2 ms | −9.2% |
| viz_figure | 926.1 ms | 707.6 ms | −23.6% |
| solve_math | 4285.9 ms | 2189.9 ms | −48.9% |
| ee_analyze | 70.5 ms | 24.0 ms | −66.0% |
| signal_analyze | 30.7 ms | 8.5 ms | −72.3% |

说明：`cost_probe.mjs` 连续调用（无模型思考间隔），首次 `solve_math` 仍走冷导入；真实会话中插件加载/上一轮调用后的空闲窗口会完成预热，第二次调用可直接复用 sympy worker（实测 162 ms）。

## 风险与回退

- 低风险：所有改动保持原算法判定与回退路径；视觉输出哈希一致是最强的“未改变布局”证据。
- 路由并行：Linux 默认 `fork`；Windows 11 默认持久 `spawn` 进程池，任何启动/任务异常自动回退顺序执行；macOS 默认顺序回退。可用 `DSH_MECH_PARALLEL_ORDERS=0` 全部关闭；POSIX 上 `=spawn` 可强制测试 Windows 路径。当前无 Win11 实机，Windows 数值为相同 spawn 启动方式的模拟验证，部署后需本机实测一次。
- 运行时开关：`DSH_MECH_PROBE=full`、`DSH_MECH_PREWARM=0`、`DSH_MECH_PARALLEL_ORDERS=0`（以及既有 `DSH_MECH_WORKER=0`、`DSH_MECH_CACHE=0`、`DSH_MECH_SCHEMA=full`）。
- 若新路径出现异常，可回到 v3.6.0 tag。