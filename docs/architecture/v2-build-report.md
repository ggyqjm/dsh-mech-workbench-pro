# Schematic Compiler v2 — Build Report

> 分支：`feat/v2-schc`（worktree `D:/DSHwork/v2-schc`），基线 `77baf62`。
> 最终提交：`6fa90a2`（已 fast-forward 合入 `feat/v117`）。
> 状态：**架构与核心编译器已落地；native 引擎可跑通简单/合成语料；42+7 黄金图由 `engine="schc"` 兼容后端保持现有质量。**
> 规模：`scripts/schc` 13,672 行 Python；205 files / 37,673 insertions。

## 1. 已交付

### 1.1 五个冻结契约

- `docs/architecture/v2-contracts.md`：DesignIR / SymbolSpec / Geometry / Placement-Routed-Labeled IR / Sidecar / Report。
- `scripts/schc/ir.py`、`geometry.py`、`symbols/spec.py` 是三个基础数据模型；所有 pass 只读写这些结构。

### 1.2 符号单一真源

- `symbols/`：**104 类** `SymbolSpec` JSON（从旧 `schematic_symbols.REGISTRY` 捕获、校准、逐类校验）。
- `symbols/anchors/manifest.json`、`SYMBOL_TABLE.md`：锚点与符号表；`generate --check` 可复现。
- `scripts/schc/symbols/`：`spec` 校验、`transform` 位姿、`tikz`/`svg` 编译器、`capture`/`calibrate`/`generate`/`invariants`/`table`。
- **任何符号几何只在 `SymbolSpec` 中存在**；TikZ/SVG 两个编译器不再各写一份。

### 1.3 编译器流水线

| pass | 实现 | 状态 |
|---|---|---|
| frontend | `scripts/schc/frontend.py`：spec/netlist → DesignIR | 已用 42 黄金 spec 解析通过（34 有网表） |
| place | `scripts/schc/place/`：flow → 块识别 → 模板 → 求解 → 合法化 → 分页 | 14 个探针用例通过；含 48 器件三页分页 |
| route | `scripts/schc/route/`：Hanan/可见性图 + 方向 A* + Steiner + rip-up/reroute + cleanup | 6 个探针用例 100% 布通、0 悬空、0 穿体 |
| label | `scripts/schc/label/`：候选面 + 冲突图 + 全局求解 + local search + leader line | 3 个探针用例 0 overlap / 0 on-wire |
| render | `scripts/schc/render/`：`tikz.py`、`publish.py`、`svg.py`、`sidecar.py`、`scene.py`、`symbols.py` | TikZ/PDF/PNG/SVG + 唯一 `schc.sidecar.v2` |
| verify | `scripts/schc/verify/`：ERC 18 条、DRC 14 条、readability、exam_score、golden、random、mutation | 19/19 mutation killed；49/49 语料可报告 |

### 1.4 产品接入

- `scripts/schematic.py` 增加 `engine` 路由：
  - `engine="schc"`：v1 TikZ 兼容后端（42+7 黄金图质量不变）。
  - `engine="schc-native"`：v2 原生 place/route/label/TikZ。
- `scripts/schc/api.py` 是唯一公共入口；`scripts/schc/cli.py` 提供 `--spec/--engine`。

### 1.5 测试与门禁

- `tools/schc_gate.py`：一条命令跑 compileall、架构门、符号门、place/route/render 探针、verify mutation/golden/design/random、黄金兼容渲染。
- `test/cases/schc_v2_cases.py`：产品冒烟（104 符号 + native 分压器全链 10 项）。
- `test/run_all.py` 已注册该冒烟项。

## 2. 当前验证结果

已验证：

- `tools/schc_gate.py` → **PASS**（全部阶段，含 `golden-compat` 34/34 渲染）。
- `tools/schc_symbols_gate.py` → 13/13 PASS。
- `tools/arch_gate.py` → 66 modules，0 violations。
- `tools/schc_place_probe.py` → 14/14 PASS。
- `tools/schc_route_probe.py` → 6/6 PASS。
- `tools/schc_render_probe.py` → 3/3 PASS。
- `tools/schc_verify.py --mutation` → fixtures 8/8，mutation 19/19 killed。
- `tools/schc_verify.py --random 50` → 50/50 legal。
- `tools/schc_verify.py --golden` → 0 diff（49 entries）。
- `engine="schc"` 黄金兼容 → 34/34 渲染成功（8 个模板 spec 无 netlist，按设计跳过）。

## 3. 已知边界（下一步）

1. **native 引擎的黄金图质量尚未达到 v1 门禁**：`schc_verify --stage labeled` 在 41 张电气黄金图上仍有 18 张 DRC 残留（主要 DRC-005/011）；当前产品黄金图走 `engine="schc"` 兼容后端，不能用 `schc-native` 直接替换。
2. **多页 label/render**：place 已能分页；label/render 目前按单页坐标空间运行，多页需要按 page 分组后再求解/渲染（sc-render 已登记边界）。
3. **模板类图**（C1-C3/L6/S1-S4）没有 netlist；由 v1 专用渲染器继续负责，v2 的 `schc` 兼容路径只覆盖电气 netlist 图。
4. **mpl 后端**：v2 明确不维护 mpl 画笔；`backend="mpl"` 继续由 v1 兼容层提供。

## 4. 结论

v2 的**架构、符号真源、编译器骨架、验证体系**已经落地并可运行；v1 的 42+7 黄金质量通过兼容后端保持。下一步是把 native 的黄金图 DRC 从 18 张压到 0，再把 `engine` 默认切到 native；在此之前不应宣称“v2 已完全替代 v1”。
