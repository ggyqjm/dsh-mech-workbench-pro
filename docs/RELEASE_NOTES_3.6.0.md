# 3.6.0 发布说明（2026-12-19）

主题：**原理图编译器 v3 全类型打通、教材级单级共射模板、路由性能再优化与插件端到端适配**

## 亮点

- **全类型逻辑/DRC 复查通过**：76 个模电/数电/混合电路全部原生编译成功；`drc_errors=0`、
  `exam_hard=0`、`label leader/overlap/on_wire=0`、连接审计 `open_pins/unconnected_ports/
  duplicate_wires=0`；网表元件/网络/端口与 SVG 符号、位号、数值、导线、端口逐项对应。
- **单级 NPN 共射电压放大电路教材模板**：固定偏置与分压偏置自动排成教材版式，居中晶体管、
  上方集电极负载、左侧偏置、下方射随/旁路、右侧耦合/负载，无标签引线与导线交叉；
  `score=95`、`crossings=0`、`drc=0`。
- **性能优化（输出逐字节等价）**：
  - 固定偏置共射核心管线 **326.4 ms → 122.3 ms（2.67×）**；分压偏置 **436.1 ms → 161.5 ms（2.70×）**；
  - 76 例 bughunt 总耗时 **98.89 s → 89.96 s**；优化阶段 89/89 张 SVG SHA-256 等价（随后正确性收口改动少量布局）；
  - 做法：Hanan 网格按行/列预筛障碍 + 按索引窗口标记阻挡；`route_reserve_labels=false` 页面跳过无用的标签预留求解。
- **插件全局适配**：
  - `viz_schematic` 的 `engine="schc"` 现在对模电/数电全类型生效（不再把多门数字页强制转投 v1）；
  - 新增 `render_backend="svg"`：无 TeX 环境直接生成 SVG，并用 PyMuPDF 栅格化为 300dpi PNG，
    返回真实尺寸/字节数与 `report`（ERC/DRC/可读性自检）；
  - 工具描述、紧凑 schema、随包技能与 `docs/tool-reference.md` 同步更新；
  - `scripts/schc` 新增共享端口槽位模块 `port_layout.py`，路由、标签与 DRC 共享同一端口坐标真源。

## 升级与兼容

- 旧通道保持可用：不传 `engine` 时仍走原 `viz_schematic` 行为（单环矩形布局 / `nodes` 坐标 /
  `backend` 三值路由 / MNA 红色标注）。`engine="schc-compat"` 为显式 v1 回退。
- 新增产品路径回归 `test/cases/schc_bjt_ce_amp_cases.py`（26 checks）并接入 `test/run_all.py`。

## 验证

- 76 例 bughunt：76/76（ERC/DRC/硬伤/分页/连接/视觉审计全 0）；`schc_bjt_ce_amp_cases.py` 26/26；
  `schc_v3_pages_cases.py` 70/70；`schc_template_cases.py` 69/69；`selftest.mjs` 38/38；
  `windows_fix_cases.mjs` 6/6；`runtime_cases.mjs` 8/8；`schc_anchor_gate.py` / `schc_symbols_gate.py` /
  `schc_place_probe.py`（34/34）/ `schc_route_probe.py`（8/8）通过。
- 详细数据与边界见 `docs/reports/REPORT-V3.6-SCHC.md`。