# v1.8.0 性能基线与后续优化点（夜间剖析，供下轮参考）

> 数据源：`_verify/v180/run_all_lanes3_b.log`（3 车道、缓存开启、53/53 全绿、
> 墙钟 5.8min）。串行累计 865s ≈ 14.4 分钟（两车道并行摊薄到 5.8min）。

## 已落地的优化（本轮）

| 项 | 前 | 后 | 证据 |
|---|---|---|---|
| tectonic 编译产物缓存 | miss 4.50s/渲染 | **hit 0.12s（38×）** | PNG sha 逐字节一致（tikz_toolchain.py `_pdf_cache_*`） |
| run_all 默认车道 2→3 | 8.6min | **5.9 / 5.8min** | run_all_lanes3.log / lanes3_b.log（两连跑全绿） |
| 干净舱（缓存禁用最严条件） | 9.3~9.4min | **7.2min**（3 车道） | b1_cleanroom_run_all.log（=04974a5） |

## 剩余 Top 耗时（下一步候选，未动——夜里只做零回归风险的）

| 测试 | 串行耗时 | 瓶颈 | 候选方案 |
|---|---|---|---|
| symbolic_cases（精确路径） | 95s | 每条 op 子进程 ~1.1s 解释器启动（numpy/sympy 导入为主） | 进程内批量驱动（一次 import 跑全部 spec）——改测试架构，收益 ~60s |
| coverage.mjs | 89s | 14 门课 × 逐 probe 子进程 | 同上，node 侧批量驱动 |
| figure_cases | 61s | matplotlib 渲染 | 预设展开已缓存（PDF 缓存只覆盖 tikz 通道）；mpl 通道可加同款 png 缓存 |
| signal_cases | 51s | 子进程 + numpy | 批量驱动 |
| reading_cases | 47s | PIL 算子 CPU | 并行（test 内多进程） |
| probe_cases | 44s | 逐 probe 子进程 | 批量驱动 |

统一方向：**"op 子进程批量驱动"测试架构**（每模块一个常驻解释器进程、
stdin/stdout 协议化）——预估 run_all 可再降到 ~4min。属于测试基建重构，
影响面大（15+ 个 case 文件），留待下一轮带任务书立项，夜里不做。

## 单图渲染成本结构（缓存命中态）

| 阶段 | 耗时 |
|---|---|
| 解释器启动 + import（numpy 等） | ~0.9-1.1s |
| emit_tikz（布局+标签决策） | ~0.05s |
| tectonic 编译 | **0s（缓存命中）** |
| pymupdf 导出 PNG+SVG | ~0.03s |
| 合计（命中态） | **~0.12s**（实测） |

## 交付副本实测（缓存开启，零 env）

- T1-1 首跑（miss，含建缓存）10.79s → 重复 19 次 hit（T3 确定性 20 次 1 种 sha，
  命中与未命中产物**逐字节一致**——缓存正确性最强实证）。
- T1-2=6.18s、T1-3=5.85s（均为各自 spec 的首次 miss；重复调用走 hit 0.12s）。
- 使用者视角：同一题反复出图（改一个元件值重画）只有第一次贵。
