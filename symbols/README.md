# SymbolSpec 符号库（v2 单一真源）

本目录是 Schematic Compiler v2 的**唯一符号真源**：每个 `<kind>.json` 一个
`SymbolSpec`，由 `scripts/schc/symbols/spec.py` 定义、`scripts/schc/symbols/`
编译器消费。渲染器、布局器、布线器都只读这里，不得再写第二套符号几何。

## 文件

| 路径 | 内容 |
| --- | --- |
| `<kind>.json` | 104 类符号规格（一类一文件，文件名 = kind） |
| `anchors/manifest.json` | 锚点校准清单：每类引脚坐标、墨迹 bbox、规格 SHA-256 |
| `SYMBOL_TABLE.md` | 自动生成的中文符号表（kind/class/pins/依据） |

## 生成 / 校验

```bash
# 从旧 scripts/schematic_symbols.REGISTRY 重生成（capture → calibrate → save）
cd scripts && python -m schc.symbols.generate        # 默认写回 ../symbols/
# 只检查磁盘库是否与旧 REGISTRY 可复现（不写盘）
cd scripts && python -m schc.symbols.generate --check

# 完整门禁（覆盖 104 / validate 0 错 / 不变量 0 错 / TikZ+SVG 编译 / 锚点 /
# 可复现 / 符号表；--sheet 可落盘 TikZ 符号表，--compile 用 tectonic 编译）
python tools/schc_symbols_gate.py
python tools/schc_symbols_gate.py --sheet out/symbols.tex --compile
```

## Schema（契约 §2）

```json
{
  "kind": "Q_npn",
  "class": "transistor",
  "pins": [
    {"name": "B", "number": "1", "etype": "passive", "at": [-1.0, 0.0], "dir": "left"}
  ],
  "body": [
    {"op": "polyline", "pts": [[-1.0, 0.0], [-0.25, 0.0]], "width": 1.4},
    {"op": "text", "at": [0.0, 0.0], "text": "Q", "size": 0.8}
  ],
  "native": {"anchor": "center", "c_down": false},
  "bbox": [-1.0, -1.0, 1.0, 1.0],
  "texts": [],
  "variants": {},
  "capability": "both",
  "description": "三极管 npn｜GB/T 4728.5（npn 三极管）"
}
```

* `pins[].at` 是**引脚外端连接点**，`dir` 是外法线；每条本体引线必须终止在
  引脚或其它墨迹上（`inscribe` 不变量，见 `invariants.py`）。
* `body` 支持 `line / polyline / polygon / rect / circle / arc / text`；
  `width`、`size` 单位是 pt，`r/ry` 与坐标单位是格（1 格 = 1cm）。
* `bbox` 必须包含全部引脚与全部墨迹（含文字锚点）。

## 锚点校准

`calibrate.py` 对旧画笔捕获结果做三件事：引脚吸附到本体边界（±0.08 格内）、
给悬空引脚补正交引线、把 bbox 收紧成“引脚 ∪ 墨迹”。`anchors/manifest.json`
保存每类结果与规格校验和；改动任何 JSON 后必须重新生成，否则门禁红。
