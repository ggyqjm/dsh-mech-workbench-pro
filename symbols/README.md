# SymbolSpec 符号库（v3 单一真源）

本目录是 Schematic Compiler v3 的**唯一符号真源**：每个 `<kind>.json` 一个
`SymbolSpec`，由 `scripts/schc/symbols/spec.py` 定义、`scripts/schc/symbols/`
编译器消费。渲染器、布局器、布线器都只读这里，不得再写第二套符号几何。

## 文件

| 路径 | 内容 |
| --- | --- |
| `<kind>.json` | **200** 类符号规格（一类一文件，文件名 = kind） |
| `anchors/manifest.json` | 锚点校准清单：每类引脚坐标、墨迹 bbox、规格 SHA-256 |
| `SYMBOL_TABLE.md` | 自动生成的中文符号表（kind/class/pins/依据） |
| `SYMBOL_CATALOG.md` | 自动生成的 v3 目录（class 分布 / canonical / 变体 / 动态引脚 / 全量清单） |

## 生成 / 校验

```bash
# 从 canonical 构建链重生成（旧 104 类 capture → calibrate；Q/M/J/U 与门
# 由 canonical.py 按实测锚点/gate_skins 重画；extras.py 补 96 类）
cd scripts && python -m schc.symbols.generate        # 默认写回 ../symbols/
# 只检查磁盘库是否可复现（不写盘）
cd scripts && python -m schc.symbols.generate --check

# 完整门禁（>=200 类 / validate 0 错 / 不变量 0 错 / TikZ+SVG 编译 /
# 锚点 parity / TikZ-SVG bbox parity / 变体 / 动态引脚 / 符号表；
# --sheet 可落盘 TikZ 符号表，--compile 用 tectonic 编译）
python tools/schc_symbols_gate.py
python tools/schc_symbols_gate.py --sheet out/symbols.tex --compile

# v3 专项硬验收（Q/M/J/U 实测锚点、10 门 ansi/iec、5 类 dynamic_pins、200 类）
python tools/schc_anchor_gate.py
```

## Schema（v3 契约 §1）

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
  "native": {"anchor": "center", "c_down": false},
  "bbox": [-0.60, -0.55, 0.60, 0.55],
  "texts": [],
  "variants": {},
  "capability": "both",
  "description": "三极管 npn"
}
```

* `anchor_frame` ∈ `block | circuitikz`；Q/M/J/U 与 10 个门为 `circuitikz`。
* `pins[].at` 是**引脚外端连接点**，`dir` 是外法线；每条本体引线必须终止在
  引脚或其它墨迹上（`inscribe` 不变量，见 `invariants.py`）。
* Q/M/U 的 pins 来自 `scripts/symbols_anchors.json` 实测锚点；JFET 采用
  v1.17 国标自绘字形（`J_njfet.J_pjfet` G=(-0.70, 0)），不使用 circuitikz
  `njfet/pjfet` 默认字形的 G 偏移（±0.1925）。
* 门类 `variants` 提供 `ansi`（默认）与 `iec` 两套完整几何：
  `{"ansi": {"body": [...], "pins": [...], "bbox": [...]}, "iec": {...}}`。
* `dynamic_pins` 允许 `IC/Block/HEADER/R_array/MIXER_RING` 从 params 生成
  引脚；静态 `pins` 只作默认，`dynamic.check_dynamic` 校验默认展开一致。
* `body` 支持 `line / polyline / polygon / rect / circle / arc / text`；
  `width`、`size` 单位是 pt，`r/ry` 与坐标单位是格（1 格 = 1cm）。
* `bbox` 必须包含全部引脚与全部墨迹（含文字锚点）。

## 锚点校准

`calibrate.py` 对旧画笔捕获结果做三件事：引脚吸附到本体边界（±0.08 格内）、
给悬空引脚补正交引线、把 bbox 收紧成“引脚 ∪ 墨迹”。`anchors/manifest.json`
保存每类结果与规格校验和；改动任何 JSON 后必须重新生成，否则门禁红。
