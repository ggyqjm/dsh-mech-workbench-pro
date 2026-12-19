# Schematic Compiler v3 布线 / 标签性能优化报告（2026-12-19）

目标：在不改变原理图生成结果的前提下，降低模拟/数字原理图自动布线与标签求解的 CPU 成本。
基线：`main` @ `1d7970e`（v3.5.0）。优化分支：`exp/schc-routing-perf`。

测量环境：Linux 4 核云主机、Python 3.12.11；本地无 tectonic / TeX cache，因此 TikZ 编译耗时不计入。
`python3 -m schc.verify perf` 单次运行，前后输出 IR 逐字节一致（见 §2）。

## 1. 性能对比

| 指标 | 基线 `1d7970e` | 优化后 | 变化 |
|---|---:|---:|---:|
| 50 元件几何（frontend+place） | 0.260 s | 0.254 s | 持平（预算 2 s） |
| 50 元件验证栈（ERC/DRC/page/exam） | 0.177 s | 0.176 s | 持平（预算 2 s） |
| **50 元件全链路（含 route+label）** | **10.998 s** | **1.776 s** | **6.2×（−83.9%）** |
| **41 张图 compile+verify** | **35.623 s** | **9.048 s** | **3.9×（−74.6%）** |
| └ compile | 35.175 s | 8.587 s | 4.1× |
| 41 张图 route 合计（细分测量） | 30.03 s | 5.42 s | 5.5× |
| 41 张图 label 合计（细分测量） | 3.79 s | 2.22 s | 1.7× |
| PERF50 route | 1.575 s | 0.507 s | 3.1× |
| PERF50 label | 9.185 s | 0.970 s | 9.5× |
| 最慢单图 G17 | 5.74 s | 1.08 s | 5.3× |
| 最慢单图 SYN06 | 5.26 s | 0.75 s | 7.0× |

## 2. 正确性与等价性

在独立 `git worktree` 中分别运行基线与优化分支，对 41 张语料图 + PERF50 的
`design` / `placement` / `routed` / `labeled` 四个 IR 结构做排序 JSON 的 SHA-256 比较：

- **42/42 图、4 个阶段全部哈希一致（0 差异）**，即布线、标签位置、标签文本与图结构逐字节等价。
- `schc.verify perf`：PASS
- `schc.verify native`：PASS（41 native-checked，0 hard issues，0 compile errors，exam 分数不变）
- `schc.verify page`：PASS（41 图 0 error / 0 warning）
- `schc.verify determinism`：PASS（9 图）
- `schc.verify random`：PASS（1000/1000 legal/frontend/ERC clean，25/25 native sample，digest 不变）
- `test/cases/schc_v3_pages_cases.py`：70 checks，0 failure
- `test/cases/schc_template_cases.py`：69 checks，0 failure
- `tools/schc_anchor_gate.py`：PASS；`tools/schc_symbols_gate.py`：17 checks PASS；`tools/schc_route_probe.py`：8/8 selftest PASS

本地缺少 tectonic 的测试项（`schc_v2_cases`、`schematic_cases`、`schc_gate` 的
verify-visual/golden-compat、`schc_native_quality` 等）与基线一致，仅为环境依赖缺失。

## 3. 优化手段

### 3.1 自动布线（route）
- `RouteStore` 空间桶从「桶 → net → 全量线段列表」改为「桶 → 线段 id → 线段」，
  `check_edge` 只检查与查询包围盒同桶且相交的线段，避免每条候选边扫描附近网络的全部线段。
- `WireSegment` 在构造时缓存有序包围盒、水平/垂直标志与长度，避免热循环里反复 `bbox()`/`min`/`max` 分配对象。
- `check_edge` 去除候选 `WireSegment` 与 `Rect` 临时对象，单桶查询跳过去重集合，引线间距判定内联。
- `HananGrid` 预计算节点坐标对象、`node_x/node_y` 与邻接表；A* 状态键由 `(node, direction)` 元组改为整数，
  启发式距离按节点缓存，避免每次扩展重建 `Point` 与遍历目标点；同网 `route_net` 缓存无向边代价。

### 3.2 标签求解（label）
- `Obstacles` 为符号墨迹、导线、junction 建空间桶索引，候选单障碍检查只查询局部几何。
- `candidates_conflict` 对无引线候选走早退快路径，避免无意义的 `expand`/线段判定。
- `_local_search` 先把候选冲突图编译为整数位掩码：冲突计数、总冲突数与候选评估改为 `int.bit_count()`；
  布尔冲突结果按候选对缓存，保持原有贪心/局部搜索顺序与 tie-break，输出不变。
