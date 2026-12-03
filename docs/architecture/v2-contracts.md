# Schematic Compiler v2 — 五个契约（冻结草案）

> 状态：**FROZEN for build**。所有 `scripts/schc/` 模块必须针对本文件实现。
> 版本：2.0.0。修改契约必须先改本文件并升 minor。

## 0. 分层

```
spec/netlist
  → frontend.elaborate()        DesignIR
  → recognize.classify()        DesignIR + BlockHints
  → place.solve()               Placement
  → route.solve()               RoutedIR
  → label.solve()               LabeledIR
  → render.{tikz,svg}.render()  FinalIR / files
  → verify.*                    Report
```

依赖方向只能是：`api → frontend → ir`、`api → place/route/label/render/verify → ir/geometry`。
`ir.py` 与 `geometry.py` 不得 import 任何其他 `schc` 子模块；`render/*` 不得 import `place/*` 或 `route/*`。

## 1. DesignIR

`scripts/schc/ir.py` 的 dataclass 是唯一实现；JSON 形态如下：

```json
{
  "version": 2,
  "sheets": [{
    "id": "main",
    "components": [
      {"ref": "R1", "kind": "R", "pose": {"x": 0, "y": 0, "rot": 0, "mirror": 0},
       "params": {"value": "10k"}}
    ],
    "nets": [
      {"name": "N1", "class": "analog", "pins": ["R1.1", "C1.2"], "constraints": {}}
    ],
    "ports": [{"name": "IN", "direction": "in", "net": "N1"}],
    "constraints": []
  }],
  "styles": {"theme": "exam", "page": "A4", "grid": 0.5, "font_family": "serif"}
}
```

规则：

- `Component.ref` 在 sheet 内唯一；`kind` 必须在 SymbolSpec registry 中存在。
- `Net.pins` 用 `"<ref>.<pin-name>"`；每个 pin 最多属于一个 net（NC 除外，显式 `class="nc"`）。
- `Net.class` ∈ `power, ground, analog, digital, clock, differential, bus, nc`。
- `Pose.rot` ∈ {0, 90, 180, 270}；`mirror` ∈ {0, 1}（x 轴镜像）。
- 坐标单位：格（cell），未缩放；1 格 = 渲染时的 `cell_cm`。

## 2. SymbolSpec

`scripts/schc/symbols/spec.py`。库文件为 `symbols/*.json`（不引入 PyYAML 依赖），每个文件一个或多个：

```json
{
  "kind": "Q_npn",
  "class": "transistor",
  "pins": [
    {"name": "B", "number": "1", "etype": "passive", "at": [-0.60, 0.0], "dir": "left"},
    {"name": "C", "number": "2", "etype": "passive", "at": [0.0, 0.55], "dir": "up"},
    {"name": "E", "number": "3", "etype": "passive", "at": [0.0, -0.55], "dir": "down"}
  ],
  "body": [
    {"op": "circle", "c": [0.135, 0.0], "r": 0.378},
    {"op": "polyline", "pts": [[-0.42, -0.27], [-0.42, 0.27]], "width": 1.4}
  ],
  "native": {"c_down": false},
  "bbox": [-0.60, -0.55, 0.60, 0.55],
  "texts": [],
  "variants": {},
  "capability": "both"
}
```

支持 `op`：`line`, `polyline`, `polygon`, `rect`, `circle`, `arc`, `text`。
- `pins[].at` 是**引脚外端**（连接点）；`dir` 是外法线方向。
- `body` 的每条引线必须终止在某个 pin 的 `at` 上（`inscribe` 不变量）。
- `bbox` 必须包含所有 pins 与 body 的墨迹。
- `capability` ∈ `both, tikz-only, svg-only`；v2 不承诺 mpl。

## 3. Geometry

`scripts/schc/geometry.py` 是唯一几何库：`Point`, `Rect`, `Segment` 及谓词。
所有模块不得再写第二套 `seg_cross` / `box_overlap` / `point_seg_dist`。

## 4. Placement / Routing / Labeling IR

`place.solve(design, symbols, config) -> Placement`：

```python
Placement = {
  "poses": {"R1": {"x": 1.0, "y": 2.0, "rot": 0, "mirror": 0}},
  "sheet_sizes": {"main": {"w": 10.0, "h": 14.0}},
  "cost": {"wirelength": 0.0, "crossings": 0, "area": 0.0}
}
```

`route.solve(design, placement, symbols, config) -> RoutedIR`：在 Placement 上增加

```python
{
  "wires": [{"net": "N1", "points": [[x0,y0],[x1,y1],...]}],
  "junctions": [{"x": 1.0, "y": 2.0}],
  "opens": [{"net": "N2", "x": 1.0, "y": 2.0}]
}
```

`label.solve(design, routed, symbols, config) -> LabeledIR`：增加

```python
{
  "labels": [{"owner": "R1", "kind": "designator", "text": "R1",
              "x": 1.0, "y": 2.0, "anchor": "center", "leader": null}],
  "net_labels": [{"net": "N1", "text": "N1", "x": 1.0, "y": 2.0}]
}
```

`render.sidecar.build(labeled, page, coordinate_space) -> dict`：唯一 sidecar 构建器，输出 schema v2。

## 5. Report

`verify.report.build(...) -> dict`：

```json
{
  "version": 2,
  "erc": {"errors": [], "warnings": []},
  "drc": {"errors": [], "warnings": []},
  "readability": {"score": 100, "label_overlap": 0, "label_on_wire": 0,
                   "crossings": 0, "wire_length": 0.0},
  "exam_score": 100,
  "cost_breakdown": {}
}
```

## 6. 架构不变量（架构门检查）

1. `render/*` 不得 import `place/*`、`route/*`、`frontend/*`。
2. `place/*` 与 `route/*` 不得 import `render/*`。
3. 除 `schc/symbols/spec.py` 与 `schc/geometry.py` 外，不得出现符号几何字面量。
4. 任何模块不得 import 旧 `schematic_grid` / `schematic_v2` / `tikz_emit`（`schc/legacy/` 适配器除外）。
5. `schc` 内所有公共函数带 type hints；所有 pass 返回新的 dict/dataclass，不原地改输入。
