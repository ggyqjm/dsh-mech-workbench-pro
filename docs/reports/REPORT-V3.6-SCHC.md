# v3.6.0 原理图编译器（schc）正确性、性能与全局适配报告

日期：2026-12-19　基线：`v3.5.0`（`1d7970e`）　分支：`exp/schc-routing-perf`

本版本把 Schematic Compiler v3 的原生链路（frontend → place → route → label → render → verify）
收口为可交付状态：模电/数电全类型网表逐例复查，网表—器件—图像逐项对应，修复在多个回合中发现的
布局、布线、标签与端口缺陷；随后做保持输出等价的性能优化，并把原生引擎完整接进插件工具层。

## 1. 正确性与网表对应

### 1.1 76 例模电/数电/混合回归

`test/out/schc_bughunt/run_bughunt.py` 覆盖 37 个模电/晶体管/电源/滤波电路、36 个数电门级/时序/
接口电路与 3 个混合系统，全部走原生 `elaborate → place → route → label → SVG → report`：

| 检查项 | 结果 |
|---|---:|
| 成功编译 | **76 / 76** |
| `ir_errors` / `erc_errors` / `drc_errors` | **0** |
| `exam_hard` 硬伤 | **0** |
| `page_errors` / `page_warnings` | **0** |
| 标签 `leader` / `overlap` / `on_wire` / `out_of_page` | **0 / 0 / 0 / 0** |
| `connectivity.open_pins` / `unconnected_ports` / `duplicate_wires` | **0 / 0 / 0** |
| 文本重叠 / 标签压端口 / 压框 / 越界（独立场景审计） | **0** |
| 未知元件类型 | **0** |

说明：部分用例仍有 ERC warning（悬空未用引脚、显式单端网络），属于原始网表语义提示，不是连接/DRC 错误。
每张图的 `components/nets/ports` 账目与网表一致，导线按 net 标注并与引脚落点连通，位号/数值/端口文字
与符号本体同源渲染；SVG 中 `sym:<ref>:body`、`label:<ref>:designator/value`、`wire:<net>:*`、
`port:arrow:<name>` 均可在图像中逐项核对。

### 1.2 单级 NPN 共射教材模板

新增 `bjt_ce_amp` 块识别与教材式模板，只严格匹配单个 NPN + 纯 R/C 无独立源的完整共射放大器
（固定偏置 / 分压偏置 + 可选旁路电容 / 负载），其余电路保持通用管线：

- 固定偏置（RB 300k / RC 3k / RE 1k / RL 5.1k）：`score=95`、`drc=0`、`crossings=0`、`leader=0`。
- 分压偏置（R1 47k / R2 10k / RC 3.3k / RE 1k / CE 47u / RL 10k）：`score=95`、`drc=0`、`crossings=0`、`leader=0`。
- 新增产品路径回归 `test/cases/schc_bjt_ce_amp_cases.py`：**26 checks / 0 failure**，同时校验
  PNG 头/尺寸、SVG 全部器件符号、位号/数值、每条 net 的导线与端口箭头/文字。

## 2. 性能优化（保持输出逐字节等价）

第二轮优化定位到两个纯浪费点：

1. **`HananGrid` 构建**：`_build_passability` 原先对每个网格点扫描全部障碍；`_build_edges` 对每条
   候选边重新构造内缩矩形并扫描全部障碍（6960 节点小图会触发 13 万+ 次线段-矩形检测）。改为
   按障碍覆盖的索引窗口标记阻挡、按行/列预筛活跃障碍并预生成内缩矩形，再对候选执行原精确判定。
2. **标签预留**：`Router.solve()` 原先即使页面设置了 `route_reserve_labels=False`（教材模板页），
   仍先完整求解一次标签再丢弃全部矩形。现改为只有当至少一个页面需要预留时才求解。

| 指标 | 优化前 | 优化后 | 变化 |
|---|---:|---:|---:|
| 固定偏置共射（核心管线） | 326.4 ms | **122.3 ms** | **2.67×** |
| 分压偏置共射（核心管线） | 436.1 ms | **161.5 ms** | **2.70×** |
| 固定偏置 `place` / `route` / `label` | 3.6 / 239.8 / 76.1 ms | **4.9 / 33.9 / 72.1 ms** | route 7.1× |
| 分压偏置 `place` / `route` / `label` | 4.0 / 321.0 / 100.6 ms | **5.6 / 44.0 / 93.5 ms** | route 7.3× |
| 76 例全量 elapsed 合计 | 98.89 s | **89.96 s** | 1.10× |

等价性说明：上述 Hanan 网格与标签预留优化刚落地时，76 例 `results.json` 全部非时间字段逐项相等、
**89/89 张 SVG 的 SHA-256 完全一致**，两张共射示例也与用户验收版逐字节一致。随后正确性收口为数字门列
增加页面内纵向压缩、为教材模板/混合页增加第三个排布候选，并处理端口标签避让、跨页端口校验与连接组
条件分页；这些修复会改变受影响样例的布局，最终性能以本表“最终优化后”为准（相较纯性能阶段多约 7–8 ms），
最终功能回归见第 4 节。本机无 tectonic，PNG 由 SVG 经 PyMuPDF 300dpi 栅格化（约 0.1–0.2s），不改变矢量输出。

## 3. 插件全局适配

- `scripts/schematic.py`：移除对 `engine="schc"` 的多门数字页强制转投 v1 兼容后端；模电/数电/混合
  网表现在全部走 native 管线（仍可显式用 `engine="schc-compat"` 回退）。
- `scripts/schc/api.py`：`render_backend="svg"` 时，若 `out` 为 `.png` 则自动用 PyMuPDF 将 SVG
  栅格化为 300dpi PNG，返回真实的 `out/png/svg/width/height/bytes` 与 `report`——无 TeX 环境也能
  走通 `viz_schematic → PNG/SVG` 全链。
- `viz_schematic`（`index.js` + `lib/tool_schema.js`）：描述与紧凑 schema 同步暴露
  `engine`、`render_backend`、`open_ports`、`port_names`；原生结果摘要展示元件/网络/端口数与
  ERC/DRC/可读性自检，并回传 `design/report` 字段。
- 随包技能 `electrical-signals-circuits` 与 `engineering-visualization`、`docs/tool-reference.md`、
  `README.md` 同步更新调用方式；`docs/architecture/v3-build-report.md` 更新多门数字页边界说明。

## 4. 发布验证摘要

- `python3 test/cases/schc_bjt_ce_amp_cases.py`：26/26
- `python3 test/cases/schc_v3_pages_cases.py`：70/70
- `python3 test/cases/schc_template_cases.py`：69/69
- `node test/selftest.mjs`：38/38；`windows_fix_cases.mjs` 6/6；`runtime_cases.mjs` 8/8
- `tools/schc_anchor_gate.py`、`tools/schc_symbols_gate.py`、`tools/schc_place_probe.py`（34/34）、
  `tools/schc_route_probe.py`（8/8）通过
- 76 例 bughunt：76/76，`ir/erc/drc/exam_hard/page/connectivity` 全 0，独立场景审计文本重叠/压端口/压框/越界全 0
- 无 tectonic 环境导致依赖它的 `schc_v2_cases.py` / `e2e_schematic_problem.py` 等与基线一致缺失，
  CI 由 `selftest.yml` 拉取 tectonic 后跑完整可移植子集；本机其余可运行回归全部通过