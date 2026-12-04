# Schematic Compiler v3 — 终态契约（冻结）

> v3 目标：一条生产路径走 canonical SymbolSpec + PageIR + native passes；v1/v2 只做回退与 oracle。
> 本文件是 v3 的唯一契约；`scripts/schc/` 所有模块按此实现。

## 0. 不可妥协的规则

1. 符号几何只在 `SymbolSpec`（`symbols/*.json`）里；任何 renderer 不得内置符号几何。
2. Q/M/J/U 的引脚一律用 `scripts/symbols_anchors.json` 的实测锚点，不再使用旧块 ±1.0。
3. 所有图都按 `PageIR` 编译；单页是 `pages=[one]` 的特例，不是另一条路径。
4. TikZ 和 SVG 必须从同一个 `LabeledIR` 生成；失败必须抛错，不得静默降级。
5. native 黄金图 0 allowlist；G3/G19 由布局/分页正面解决。

## 1. SymbolSpec v3

```json
{
  "kind": "Q_npn",
  "class": "transistor",
  "anchor_frame": "circuitikz",
  "pins": [
    {"name": "B", "number": "1", "etype": "passive", "at": [-0.60, 0.0], "dir": "left"},
    {"name": "C", "number": "2", "etype": "passive", "at": [0.0, 0.55], "dir": "up"},
    {"name": "E", "number": "3", "etype": "passive", "at": [0.0, -0.55], "dir": "down"}
  ],
  "body": [{"op": "circle", "c": [0.135, 0.0], "r": 0.378}],
  "bbox": [-0.60, -0.55, 0.60, 0.55],
  "native": {"c_down": false},
  "variants": {
    "ansi": {"body": [...], "pins": [...]},
    "iec":  {"body": [...], "pins": [...]}
  },
  "dynamic_pins": {"template": "ic", "names_from": "params.pins"},
  "texts": [],
  "capability": "both"
}
```

- `anchor_frame` ∈ `circuitikz | block`；Q/M/J/U 必须 `circuitikz`，门必须 `circuitikz`。
- `pins[].at` 是**连接点**（外端），与实测锚点表逐项一致（容差 0.01 格）。
- `variants` 至少支持 `ansi`/`iec`；没有变体的类别可省略。
- `dynamic_pins` 允许 `IC/Block/Header/R_array/MIXER_RING` 从网表/params 生成引脚；静态 `pins` 只作默认。
- `bbox` 必须包含 pins ∪ body 墨迹；不允许旧 ±1.0 块框混入 canonical 类。

## 2. DesignIR v3

```python
Design {
  version: 3,
  sheets: [Sheet {
    id, components, nets, ports, markers, constraints,
    page: PageSpec | None
  }],
  styles: StyleSpec
}
```

- `Marker`：`{name, kind: Rail|TP|Probe|NC, net, at?}`；必须进 IR，不许前端丢弃。
- `Port`：`{name, net, direction, side?}`；跨页/跨 sheet 端口是同一对象。
- `Component.params` 保留动态引脚来源；`Component.pose` 可含 `page`。
- `Net.klass` ∈ `power/ground/analog/digital/clock/differential/bus/nc`；frontend 必须从网表/`net_name_pins` 推导，不许全默认 analog。

## 3. PageIR / StyleSpec

```python
PageSpec {id, sheet, w, h, margin, frame: "none|box|exam", title_block: {...}}
StyleSpec {
  theme: "exam|textbook|datasheet",
  page: "A4|A3|letter|custom",
  grid: 0.5, font_family: "serif",
  font_size_pt: 10, wire_width_pt, symbol_width_pt,
  title_block: {...}
}
```

- `place.solve()` 负责把 DesignIR 拆成 `PageIR[]`；每页 `poses` 坐标相对页左下角。
- `route.solve()`、`label.solve()`、`render.*` 都接收/返回 `pages` 列表；单页只是 `pages` 长度 1。
- `PageIR` 必须含：`id/sheet/w/h/margin/frame/title_block/poses/wires/junctions/labels/net_labels/ports/components/symbols`。

## 4. Sidecar v3

```json
{
  "schema": "schc.sidecar.v3",
  "version": 3,
  "design_hash": "...",
  "pages": [{
    "id": "main:p1",
    "sheet": "main",
    "page": {"w": 10.0, "h": 14.0, "margin": 0.3, "unit": "cell"},
    "coordinate_space": {"unit": "cell", "y_axis": "up", "origin": "bottom-left", "cell_cm": 0.9},
    "symbols": [], "pins": [], "wires": [], "junctions": [],
    "labels": [], "net_labels": [], "ports": [],
    "scene_hash": "...", "elements": []
  }]
}
```

- 每页独立 `scene_hash`；SVG/TikZ/sidecar 必须同页同 hash。
- 端口、页框、标题栏进入 sidecar 与 renderer。

## 5. Constraints schema（最小）

```json
{
  "place": [
    {"type": "align", "refs": ["R1", "R2"], "axis": "y"},
    {"type": "symmetry", "refs": ["Q1", "Q2"], "axis": "x"},
    {"type": "keepout", "rect": [x0, y0, x1, y1]},
    {"type": "proximity", "refs": ["C1", "U1"], "max": 2.0}
  ],
  "route": [
    {"type": "differential", "nets": ["D+", "D-"], "spacing": 0.5},
    {"type": "bus", "nets": ["D0", "D1", "D2"], "spacing": 0.5}
  ]
}
```

- place 必须硬约束求解；无法满足时 `EmbedError` 可读报错，不许静默忽略。
- route 的 differential/bus 必须产生平行几何、等长/间距检查。

## 6. 验证（v3 门）

**账目口径（与 build report §4 一致）**：黄金语料 **42 = 34 电气 + 8 模板**；`schc_native_quality` 只判 34 张电气图（**34 pass / 0 fail / 8 skip**），8 张模板（`C1`/`C2`/`C3`/`L6`/`S1`–`S4`，无 netlist，v1 专用渲染器）显式 skip。`native_golden` 判 **41 张 native 图（34 电气 + 7 合成 `SYN01`–`SYN07`）**，8 模板单列 skip；native 视觉基线同为 **41 = 34 电气 + 7 合成**。`backend="mpl"` 与 `engine="schc-compat"` 属 v1 兼容面，不进 native 质量门。

- `symbol_anchor_parity`：pins vs `symbols_anchors.json`，≤0.01。
- `symbol_render_parity`：TikZ vs SVG 的 pins/bbox/ink。
- `page_ir_gate`：每页 bbox/端口/页码/跨页。
- `native_golden_gate`：41 张 native 图（34 电气 + 7 合成）0 DRC / 0 exam 硬伤（8 模板 skip），**0 allowlist**。
- `visual_regression`：41 条 native 视觉基线（34 电气 + 7 合成）PNG SSIM/像素。
- `determinism_gate`：同 spec 两次 TikZ/SVG/sidecar 字节一致。
- `perf_gate`：50 元件几何 <2s，42 图全量 <60s。
- `arch_gate` 扩展：非 legacy 不得 import v1；render 不得 import place/route；符号几何只在 SymbolSpec。