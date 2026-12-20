# 3.7.0 发布说明（2026-12-20）

本版本在 **v3.6.0** 已完整打通的模电/数电原理图编译器与全插件运行时上，继续做一次全插件深度的**等价性能优化**：不改变任何功能、网表、ERC/DRC/视觉结果，只缩短热点路径。本版包含两轮连续优化，最终把 76 例 bughunt 从 **92.96 s 降到 30.11 s（3.09×）**。

## 主要改进

### 1. schc 路由热点（Python）

- **A\*（`route/astar.py`）**：改为扁平状态数组、4 元堆项（减少 tuple 比较开销），使用精确 Manhattan 场 DP 启发式；`edge_cost` 支持平坦 `cost_table`，新增 `turn_blocked` bytearray 直接判定转向阻挡，避免每条边回调 `turn_allowed`。
- **Hanan 网格（`route/hanan.py`）**：给所有无向网格边分配紧凑 `edge_id`，邻居元组直接携带 `(neighbor, direction, length, edge_id)`；复用 `grid._neighbor_table`。
- **Steiner 树（`route/steiner.py`）**：按 `edge_id` 使用扁平缓存；每轮 Prim 只计算一次 `_manhattan_field`；预计算 `turn_blocked`、提前 hoist 配置与节点坐标；无 bundle 时跳过 reward 分支；经 `RouteStore.check_edge_xy` 避免每边构造 Point。
- **冲突检测（`route/conflicts.py`）**：新增 `check_edge_xy` 快速路径，内联轴对齐正交关系与点—线段距离（接近阈值才回退原精确几何函数），引脚 `on_segment` 内联判定；`RouteStore` 使用 seen-stamp 去重、整数打包 bucket key、缓存 `_edge_meta` 与 `check_edge_grid` 元数据，并延迟分配引脚检查集合。
- **多顺序并行（`route/router.py`）**：CPU≥2 且 nets≥5 或网格≥2500 节点时按滑动窗口预取候选布线顺序，结果严格按原顺序消费、打分和判断停止条件（2 个 clean）；Linux 用 `fork` 2–4 worker，**Windows 11 用可复用的 `spawn` 进程池（2–3 worker，跨同一常驻 Python worker 的多次出图复用）**，进程池创建/提交/结果异常自动回退顺序执行；`DSH_MECH_PARALLEL_ORDERS=0` 可关闭，POSIX 上用 `=spawn` 可强制测试 Windows 路径。`_short_count` 增加 bbox + 0.03 剪枝。

### 2. schc 布局、几何与标签热点（Python）

- **布局（`place/graph.py`、`place/constraints.py`）**：`transform_offset`/`world_shape` 去 Point 化（分支计算旋转/镜像后 bbox/pins，2000 组变换 fuzz 一致）；`evaluate` 复用 sorted refs/boxes 并内联 keepout/overlap 计算。
- **几何（`geometry.py`）**：`point_segment_distance` 对严格水平/垂直线段走无 Point 分配的等价算术。
- **标签冲突图（`label/solve.py`）**：可用 NumPy 时按 512 行分块向量化计算候选对冲突关系，使用 `np.packbits(bitorder='little')` 生成 Python int 位掩码；线段—矩形相交与线段—线段相交均走轴对齐向量化；不可用 numpy、多段 leader 等特殊候选保持原纯 Python 回退路径。局部搜索一次扫描完成冲突计数，精确搜索预先缓存 dynamic cost。
- **候选构造（`label/candidates.py`、`label/model.py`）**：移除 `dataclass.replace` 热调用；径向候选每个 gap 只调用一次 `face_box`（约 31680→4800 次），内联 leader/face_anchor；2 点 leader 直接 hypot。

### 3. 插件运行时探测与空闲预热（Node / Python）

- **依赖探测加速（`lib/python.js`）**：默认探测从真实 `import` 改为 `importlib.util.find_spec`（只定位模块，不执行 matplotlib/sympy 初始化）。保留 `DSH_MECH_PROBE=full` 恢复严格真实 import 探测。
- **后台预热（`index.js`、`lib/python.js`）**：每次工具调用结束后等待 250 ms 静默窗口（timer `unref`，不阻止宿主退出），并在插件 apply 后 500 ms 空闲窗口提前触发（马上有工具调用则取消）；后台解析 matplotlib / numpy,sympy 解释器并预热专用 worker。`DSH_MECH_PREWARM=0` 可关闭。
- **worker 池预热（`lib/worker_pool.js`、`lib/python_worker.py`）**：新增 `preload` 命令与 `schc` 预热分支（导入 schc 核心模块并加载符号库 JSON 缓存）；`acquireWorker` 按脚本所需模块优先复用已预热的空闲 worker，若匹配模块的 worker 正在预热则最多等待 4000 ms 后回退，不再直接拿不匹配的空闲 worker 导致重复冷导入；预热使用 `MPLBACKEND=Agg`，preload 失败会销毁该专用 worker；热轮询从 1 ms 降到 0.5 ms，空闲仍回退 4 ms。

## 实测结果（2 vCPU Linux 云主机，Node 22.23.4 / Python 3.12.11）

### 全量 76 例 bughunt（模电/数电/混合）

| 指标 | v3.6.0 基线 | v3.7.0（最终） | 变化 |
|---|---:|---:|---:|
| 76 例总耗时 | 92.96 s | **30.11 s**（波动 29.4–30.9 s） | **−67.6%（3.09×）** |
| 慢例 D36（2 位幅值比较器） | 8.540 s | 2.707 s | −68.3%（3.15×） |
| 慢例 D31（3-8 译码器） | 7.951 s | 2.127 s | −73.2%（3.74×） |
| 慢例 D27（交通灯 FSM） | 7.992 s | 2.064 s | −74.2%（3.87×） |
| A33（两级 CMOS 放大） | 6.128 s | 1.626 s | −73.5%（3.77×） |
| A16（两级共射） | 3.825 s | 1.029 s | −73.1%（3.72×） |
| A32（三运放状态变量滤波器） | 3.366 s | 1.033 s | −69.3%（3.26×） |
| D32（4 位寄存器） | 2.577 s | 0.418 s | −83.8%（6.17×） |

对比第一轮 56.40 s，第二轮再快 **1.87×（−46.6%）**。`erc_errors / drc_errors / page_errors / exam_hard` 全 0，视觉审计（文本重叠、压端口、压框、越界）0。
- **Windows 路径验证**：当前环境为 Linux，无法直接跑 Win11；改用 `DSH_MECH_PARALLEL_ORDERS=spawn` 在 Linux 上强制走与 Windows 相同的 `spawn` 启动方式：76 例 **29.55 s**、76/76 done、错误全 0、77/77 SVG SHA-256 一致；常驻 worker 内 D36 连跑两次为 4.45 s（含冷启动）→ 2.72 s（进程池复用）。`DSH_MECH_PARALLEL_ORDERS=0` 的纯单线程回退为 **38.31 s**，仍比 v3.6.0 基线快 2.43×。Win11 实机耗时仍需部署后本机实测。
- **视觉等价硬证**：基线 worktree 与当前 worktree 都在干净输出目录重跑同一脚本，**77/77 张实际生成 SVG 的 SHA-256 逐字节一致**，0 diff。
- **golden**：564 条（318 op_default + 236 op_seed + 10 preset）**0 diff**。

### 运行时单次调用（`test/cost_probe.mjs`，3 次中位数）

| 场景 | v3.6.0 | v3.7.0 | 变化 |
|---|---:|---:|---:|
| `mech_read_problem` | 378.2 ms | 294.8 ms | −22.1% |
| `mech_analyze` | 287.6 ms | 261.2 ms | −9.2% |
| `viz_figure` | 926.1 ms | 707.6 ms | −23.6% |
| `solve_math` | 4285.9 ms | 2189.9 ms | −48.9%（1.96×） |
| `ee_analyze` | 70.5 ms | 24.0 ms | −66.0%（2.94×） |
| `signal_analyze` | 30.7 ms | 8.5 ms | −72.3%（3.61×） |

读题→分析→出图典型链路约 −20%。共享云主机上绝对毫秒会有波动（sympy 冷路径尤其明显），但方向一致。`cost_probe.mjs` 是连续调用、无模型思考间隔；真实会话中预热点完成后，复用的 `solve_math` 实测由 2125 ms 降到约 162 ms（约 13×），`viz_schematic` 首次调用复用 matplotlib+schc worker，不再额外 spawn。

### 回归套件

- `test/runtime_cases.mjs` **8/8**
- `test/selftest.mjs` **38/38**
- `tools/golden_check.py` **564 条 0 diff**
- `schc_bughunt` **76/76**、**77/77 SVG SHA-256 一致**
- `test/cases/schc_bjt_ce_amp_cases.py` 26/26、`schc_v3_pages_cases.py` 70/70、`schc_template_cases.py` 69/69、`schc_place_probe` PASS、`schc_route_probe` 8/8
- 附加对照：`b1_cases.py` 57/57、`b4_cases.py` 47/47、`tran_cases.py` 11/11、`netlist_erc_cases.py` 全过；`sch_render_golden --all --gate` 因环境缺 tectonic 只有 9/42（mpl 9/9 正常），与 v3.6.0 基线一致。

## 回退与边界

- 运行时开关：`DSH_MECH_WORKER=0`、`DSH_MECH_CACHE=0`、`DSH_MECH_SCHEMA=full`、`DSH_MECH_PROBE=full`、`DSH_MECH_PREWARM=0`、`DSH_MECH_PARALLEL_ORDERS=0`。
- 路由并行：Linux 默认 `fork`，Windows 11 默认持久 `spawn` 进程池（不可用或异常时自动顺序回退），macOS 默认顺序回退；`DSH_MECH_PARALLEL_ORDERS=0` 一律关闭，`=spawn` 可在 POSIX 强制走 spawn 测试路径。
- 快速探测只判断模块可定位；若模块结构损坏，真正调用时会按原错误路径报错，不会静默产出错误结果。
- 标签向量化路径有纯 Python 回退；路由优化不改变导线/标签选择规则（由 77 张 SVG 哈希一致佐证）。