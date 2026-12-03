#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""schc v2 TikZ 出版渲染探测/验收工具。

覆盖 t6 的三条验收：

1. **最小网表可编译**：R / C / V / GND 四元件 + 正交导线的 LabeledIR →
   ``render.tikz.render(..., out.png)`` → PDF / PNG / SVG 全部落盘。
2. **body prims 全 op 覆盖**：一个含 line / polyline / polygon / rect /
   circle / arc / text 的 SymbolSpec 经同一渲染管线编译，逐 op 断言发射。
3. **输出确定性**：同一 LabeledIR 两次 build 的 TikZ 源逐字节相同；两次
   独立编译（禁用 PDF 缓存）的 tex/png/svg/pdf 哈希一致。

用法::

    python tools/schc_tikz_probe.py [--out DIR] [--no-compile] [--json PATH]

默认输出到 ``test/out/schc-tikz/``，JSON 摘要同时打印到 stdout。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import traceback
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
for _p in (os.path.join(ROOT, "scripts"), os.path.join(ROOT, "tools")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from schc.render import tikz as tikz_mod  # noqa: E402
from schc.symbols.spec import SymbolSpec, load_library  # noqa: E402

OUT_DIR = os.path.join(ROOT, "test", "out", "schc-tikz")


# ---------------------------------------------------------------------------
# 最小符号库（仅 probe 用；生产符号来自 schc/symbols/*.json）
# ---------------------------------------------------------------------------
def _spec(kind: str, pins: list[dict], body: list[dict],
          bbox: list[float], klass: str = "passive") -> SymbolSpec:
    return SymbolSpec(kind=kind, klass=klass, pins=pins, body=body, bbox=bbox)


def _two_pin(up_y: float, down_y: float) -> list[dict]:
    return [
        {"name": "1", "number": "1", "etype": "passive", "at": [0.0, up_y], "dir": "up"},
        {"name": "2", "number": "2", "etype": "passive", "at": [0.0, down_y], "dir": "down"},
    ]


def minimal_symbols() -> dict[str, SymbolSpec]:
    """R / C / V / GND 四个最小 SymbolSpec（几何只属于 probe，不进产品库）。"""
    r = _spec("R", _two_pin(0.5, -0.5), [
        {"op": "line", "pts": [[0.0, 0.5], [0.0, 0.3]]},
        {"op": "rect", "rect": [-0.2, -0.3, 0.2, 0.3]},
        {"op": "line", "pts": [[0.0, -0.3], [0.0, -0.5]]},
    ], [-0.25, -0.5, 0.25, 0.5])
    c = _spec("C", _two_pin(0.35, -0.35), [
        {"op": "line", "pts": [[0.0, 0.35], [0.0, 0.12]]},
        {"op": "line", "pts": [[-0.25, 0.12], [0.25, 0.12]], "width": 1.6},
        {"op": "line", "pts": [[-0.25, -0.12], [0.25, -0.12]], "width": 1.6},
        {"op": "line", "pts": [[0.0, -0.12], [0.0, -0.35]]},
    ], [-0.3, -0.35, 0.3, 0.35])
    v = _spec("V", _two_pin(0.55, -0.55), [
        {"op": "line", "pts": [[0.0, 0.55], [0.0, 0.28]]},
        {"op": "circle", "c": [0.0, 0.0], "r": 0.28},
        {"op": "line", "pts": [[0.0, -0.28], [0.0, -0.55]]},
        {"op": "text", "at": [0.0, 0.0], "text": "+", "size": 0.8},
    ], [-0.3, -0.55, 0.3, 0.55], klass="source")
    gnd = _spec("GND", [
        {"name": "1", "number": "1", "etype": "passive", "at": [0.0, 0.3], "dir": "up"},
    ], [
        {"op": "line", "pts": [[0.0, 0.3], [0.0, 0.1]]},
        {"op": "line", "pts": [[-0.25, 0.1], [0.25, 0.1]]},
        {"op": "line", "pts": [[-0.15, 0.0], [0.15, 0.0]]},
        {"op": "line", "pts": [[-0.05, -0.1], [0.05, -0.1]]},
    ], [-0.3, -0.15, 0.3, 0.3], klass="power")
    return {"R": r, "C": c, "V": v, "GND": gnd}


def primitive_symbol() -> SymbolSpec:
    """覆盖 SymbolSpec 全部 7 种 body op 的测试符号。"""
    return _spec("ALLPRIMS", [
        {"name": "1", "number": "1", "etype": "passive", "at": [-0.8, 0.0], "dir": "left"},
        {"name": "2", "number": "2", "etype": "passive", "at": [0.8, 0.0], "dir": "right"},
    ], [
        {"op": "line", "pts": [[-0.8, 0.0], [-0.6, 0.0]]},
        {"op": "polyline", "pts": [[-0.6, -0.2], [-0.4, 0.2], [-0.2, -0.2]]},
        {"op": "polygon", "pts": [[0.0, -0.25], [0.2, 0.25], [0.4, -0.25]], "fill": True},
        {"op": "rect", "rect": [0.45, -0.2, 0.65, 0.2]},
        {"op": "circle", "c": [-0.75, 0.3], "r": 0.08},
        {"op": "arc", "c": [0.0, 0.35], "r": 0.2, "start": 0.0, "end": 180.0},
        {"op": "text", "at": [0.0, 0.62], "text": "ALL", "size": 0.7},
    ], [-0.8, -0.3, 0.8, 0.75])


def _flip_labeled_y(labeled: dict[str, Any]) -> dict[str, Any]:
    """把同一份 LabeledIR 从 y-up 改写成 y-down（y' = h - y）。"""
    import copy

    data = copy.deepcopy(labeled)
    height = float(data["page"]["h"])

    def flip(value: Any, key: str = "") -> Any:
        if isinstance(value, dict):
            out = {}
            for k, v in value.items():
                if k == "y" and isinstance(v, (int, float)):
                    out[k] = round(height - float(v), 6)
                elif k == "points" and isinstance(v, list):
                    out[k] = [[float(p[0]), round(height - float(p[1]), 6)] for p in v]
                elif k == "leader" and v:
                    out[k] = [[float(p[0]), round(height - float(p[1]), 6)] for p in v]
                else:
                    out[k] = flip(v, k)
            return out
        if isinstance(value, list):
            return [flip(item, key) for item in value]
        return value

    for comp in data["components"]:
        comp["pose"]["y"] = round(height - float(comp["pose"]["y"]), 6)
    for key in ("wires", "junctions", "labels", "net_labels"):
        data[key] = flip(data[key])
    data["page_y_axis"] = "down"
    return data


# ---------------------------------------------------------------------------
# 最小 LabeledIR（与 label.solve 的输出同形）
# ---------------------------------------------------------------------------
def minimal_labeled() -> dict[str, Any]:
    symbols = minimal_symbols()
    return {
        "sheet_id": "main",
        "page": {"w": 8.0, "h": 6.0, "margin": 0.30, "unit": "cell"},
        "page_y_axis": "up",
        "styles": {"theme": "exam", "font_family": "serif", "font_size_pt": 10.0,
                   "cell_cm": 0.9},
        "label_style": {"family": "serif", "size_pt": 10.0, "cell_cm": 0.9},
        "components": [
            {"ref": "R1", "kind": "R", "pose": {"x": 2.0, "y": 3.0, "rot": 0, "mirror": 0},
             "params": {"value": "10k"}},
            {"ref": "C1", "kind": "C", "pose": {"x": 5.0, "y": 3.0, "rot": 0, "mirror": 0},
             "params": {"value": "100nF"}},
            {"ref": "V1", "kind": "V", "pose": {"x": 3.5, "y": 1.0, "rot": 0, "mirror": 0},
             "params": {"value": "5V"}},
            {"ref": "GND1", "kind": "GND", "pose": {"x": 5.0, "y": 0.65, "rot": 0, "mirror": 0},
             "params": {}},
        ],
        "symbols": {kind: spec.as_dict() for kind, spec in symbols.items()},
        "wires": [
            {"net": "N1", "points": [[2.0, 3.5], [2.0, 4.5], [5.0, 4.5], [5.0, 3.35]]},
            {"net": "N2", "points": [[2.0, 2.5], [2.0, 1.55], [3.5, 1.55]]},
            {"net": "GND", "points": [[5.0, 2.65], [5.0, 0.95]]},
            {"net": "GND", "points": [[3.5, 0.45], [3.5, 0.15], [5.0, 0.15], [5.0, 0.95]]},
        ],
        "junctions": [{"x": 5.0, "y": 0.95}],
        "opens": [],
        "labels": [
            {"owner": "R1", "kind": "designator", "text": "R1", "x": 1.45, "y": 3.25,
             "anchor": "center", "leader": None},
            {"owner": "R1", "kind": "value", "text": "10k", "x": 1.45, "y": 2.75,
             "anchor": "center", "leader": None},
            {"owner": "C1", "kind": "designator", "text": "C1", "x": 5.55, "y": 3.25,
             "anchor": "center", "leader": None},
            {"owner": "C1", "kind": "value", "text": "100nF", "x": 5.55, "y": 2.75,
             "anchor": "center", "leader": None},
            {"owner": "V1", "kind": "designator", "text": "V1", "x": 2.95, "y": 1.15,
             "anchor": "center", "leader": None},
            {"owner": "V1", "kind": "value", "text": "5V", "x": 2.95, "y": 0.75,
             "anchor": "center", "leader": None},
        ],
        "net_labels": [
            {"net": "N1", "text": "N1", "x": 3.5, "y": 4.75},
            {"net": "GND", "text": "GND", "x": 5.55, "y": 0.95},
        ],
    }


def prim_labeled() -> dict[str, Any]:
    spec = primitive_symbol()
    return {
        "sheet_id": "main",
        "page": {"w": 5.0, "h": 3.2, "margin": 0.30, "unit": "cell"},
        "page_y_axis": "up",
        "styles": {"font_family": "serif", "font_size_pt": 10.0, "cell_cm": 0.9},
        "label_style": {"family": "serif", "size_pt": 10.0, "cell_cm": 0.9},
        "components": [
            {"ref": "X1", "kind": "ALLPRIMS", "pose": {"x": 2.5, "y": 1.6, "rot": 0, "mirror": 0},
             "params": {}},
        ],
        "symbols": {"ALLPRIMS": spec.as_dict()},
        "wires": [], "junctions": [], "opens": [],
        "labels": [{"owner": "X1", "kind": "designator", "text": "X1",
                    "x": 2.5, "y": 0.7, "anchor": "center", "leader": None}],
        "net_labels": [],
    }


# ---------------------------------------------------------------------------
# 断言
# ---------------------------------------------------------------------------
class Checks:
    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []

    def add(self, name: str, ok: bool, detail: str = "") -> bool:
        self.rows.append({"check": name, "ok": bool(ok), "detail": detail})
        return bool(ok)

    @property
    def ok(self) -> bool:
        return all(row["ok"] for row in self.rows)


def _artifact_row(result: dict[str, Any]) -> dict[str, Any]:
    return {key: result.get(key) for key in
            ("pdf", "png", "svg", "tex", "page_cm", "cell_cm", "scale", "png_w", "png_h")}


def _check_files(checks: Checks, prefix: str, result: dict[str, Any],
                 min_bytes: dict[str, int]) -> None:
    for ext, floor in min_bytes.items():
        path = result.get(ext)
        exists = bool(path) and os.path.isfile(path)
        size = os.path.getsize(path) if exists else 0
        checks.add("%s: %s 落盘" % (prefix, ext), exists and size >= floor,
                   "%s (%d bytes)" % (path, size))
    page = result.get("page_cm") or {}
    checks.add("%s: 页面尺寸有效" % prefix,
               float(page.get("w", 0)) > 0 and float(page.get("h", 0)) > 0,
               "%s x %s cm" % (page.get("w"), page.get("h")))


def run(out_dir: str, compile_files: bool = True) -> dict[str, Any]:
    checks = Checks()
    summary: dict[str, Any] = {"out_dir": out_dir, "checks": checks.rows}

    # ---- 1) body prims 全 op 覆盖（纯构建，不编译）-----------------------
    spec = primitive_symbol()
    expected_markers = {
        "line": "\\draw[line width=",
        "polyline": " -- ",
        "polygon": "\\filldraw[",
        "rect": " rectangle ",
        "circle": " circle[radius=",
        "arc": "arc[start angle=",
        "text": "\\node[anchor=",
    }
    missing = []
    for prim in spec.body:
        code = tikz_mod.render_primitive(prim)
        if not code:
            missing.append(str(prim.get("op")))
            continue
        marker = expected_markers.get(str(prim.get("op")), "")
        if marker and marker not in code:
            missing.append("%s(marker)" % prim.get("op"))
    checks.add("body prims 7/7 op 发射", not missing,
               "missing=%r" % missing if missing else "line/polyline/polygon/rect/circle/arc/text")

    # ---- 1b) 真实符号库全量兼容（存在即检查，不依赖库是否就绪）---------
    library_dir = os.path.join(ROOT, "symbols")
    if os.path.isdir(library_dir):
        real = load_library(library_dir)
        failures: list[str] = []
        ops: set[str] = set()
        for kind, symbol in sorted(real.items()):
            for prim in list(symbol.body) + list(symbol.texts):
                ops.add(str(prim.get("op", "")))
                try:
                    tikz_mod.render_primitive(prim)
                except Exception as exc:  # noqa: BLE001 - collect per-symbol failures
                    failures.append("%s:%s:%s" % (kind, prim.get("op"), exc))
        checks.add("真实符号库全量图元可发射", bool(real) and not failures,
                   "%d symbols, ops=%s%s" % (len(real), sorted(ops),
                                             (" failures=%r" % failures[:3]) if failures else ""))

    # ---- 2) 最小网表 R/C/V/GND ------------------------------------------
    labeled = minimal_labeled()
    final1 = tikz_mod.build_tikz(labeled)
    final2 = tikz_mod.build_tikz(json.loads(json.dumps(labeled)))
    checks.add("TikZ 源确定性（两次 build 哈希一致）",
               final1["stats"]["tex_sha256"] == final2["stats"]["tex_sha256"],
               final1["stats"]["tex_sha256"][:16])
    final_down = tikz_mod.build_tikz(_flip_labeled_y(labeled))
    checks.add("y-down / y-up 等价（翻转输入得到同一 TikZ）",
               final_down["tex"] == final1["tex"],
               "hash=%s" % final_down["stats"]["tex_sha256"][:16])
    shuffled = json.loads(json.dumps(labeled))
    for key in ("components", "wires", "junctions", "labels", "net_labels"):
        shuffled[key].reverse()
    final_shuffled = tikz_mod.build_tikz(shuffled)
    checks.add("输入列表顺序无关（排序后同一 TikZ）",
               final_shuffled["tex"] == final1["tex"],
               "hash=%s" % final_shuffled["stats"]["tex_sha256"][:16])
    checks.add("最小网表：4 元件全部发射", final1["stats"]["components"] == 4,
               "components=%d" % final1["stats"]["components"])
    checks.add("最小网表：junction 圆点", final1["stats"]["junctions"] == 1,
               "junctions=%d" % final1["stats"]["junctions"])
    checks.add("最小网表：标签完整", final1["stats"]["labels"] == 6 and
               final1["stats"]["net_labels"] == 2,
               "labels=%d net_labels=%d" % (final1["stats"]["labels"],
                                            final1["stats"]["net_labels"]))
    checks.add("最小网表：导线全正交", final1["stats"]["non_orthogonal_wires"] == 0,
               "non_orthogonal=%d" % final1["stats"]["non_orthogonal_wires"])
    summary["minimal_final"] = {key: final1[key] for key in
                                ("page_cells", "page_y_axis", "cell_cm",
                                 "font_size_pt", "stats")}

    # ---- 3) 编译落盘 -----------------------------------------------------
    if compile_files:
        os.makedirs(out_dir, exist_ok=True)
        os.environ["MECH_PDF_CACHE"] = "0"   # 确定性检查必须真编译
        result = tikz_mod.write(labeled, os.path.join(out_dir, "minimal.png"))
        summary["minimal"] = _artifact_row(result)
        _check_files(checks, "最小网表", result,
                     {"pdf": 1000, "png": 2000, "svg": 1000, "tex": 500})
        page = result.get("page_cm") or {}
        want_w = final1["page_cells"]["w"] * final1["cell_cm"] + 0.4
        checks.add("页面 = bbox + margin（±0.25cm）",
                   abs(float(page.get("w", 0)) - want_w) <= 0.25,
                   "page_w=%s expected≈%.2f" % (page.get("w"), want_w))

        # 第二次独立编译（不同目录、缓存关闭）
        result2 = tikz_mod.write(labeled, os.path.join(out_dir, "minimal_repeat.png"))
        summary["minimal_repeat"] = _artifact_row(result2)
        hashes1 = result.get("hashes") or {}
        hashes2 = result2.get("hashes") or {}
        for ext in ("tex", "pdf", "png", "svg"):
            checks.add("确定性: %s 两次编译哈希一致" % ext,
                       bool(hashes1.get(ext)) and hashes1.get(ext) == hashes2.get(ext),
                       "%s vs %s" % (str(hashes1.get(ext))[:12],
                                     str(hashes2.get(ext))[:12]))

        # prim 覆盖符号也真编译一次
        result3 = tikz_mod.write(prim_labeled(), os.path.join(out_dir, "prims.png"))
        summary["prims"] = _artifact_row(result3)
        _check_files(checks, "prims 全 op", result3,
                     {"pdf": 1000, "png": 2000, "svg": 1000, "tex": 500})

    summary["ok"] = checks.ok
    summary["checks"] = checks.rows
    return summary


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="schc v2 TikZ render probe")
    parser.add_argument("--out", default=OUT_DIR)
    parser.add_argument("--no-compile", action="store_true")
    parser.add_argument("--json", default="")
    args = parser.parse_args(argv)
    try:
        summary = run(args.out, compile_files=not args.no_compile)
    except Exception as exc:  # noqa: BLE001 - probe must emit machine-readable JSON
        summary = {"ok": False, "error": "%s: %s" % (type(exc).__name__, exc),
                   "trace": traceback.format_exc()[-2000:]}
    text = json.dumps(summary, ensure_ascii=False, indent=2)
    if args.json:
        os.makedirs(os.path.dirname(os.path.abspath(args.json)) or ".", exist_ok=True)
        with open(args.json, "w", encoding="utf-8") as handle:
            handle.write(text)
    print(text)
    return 0 if summary.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
