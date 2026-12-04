#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""符号表生成：Markdown 表、JSON 索引、TikZ/SVG 符号表。

`build_table` / `build_index` 是纯数据视图；`build_sheet_tex` 复用
`tikz.compile_sheet`，保证符号表与渲染器同源（不另写画法）。
"""
from __future__ import annotations

import json
from typing import Any, Iterable, Sequence

from .spec import SymbolSpec

TABLE_COLUMNS = ("kind", "class", "pins", "capability", "description")


def _pin_summary(spec: SymbolSpec) -> str:
    return ", ".join("%s(%s)" % (p.get("name"), p.get("dir")) for p in spec.pins)


def build_index(specs: Iterable[SymbolSpec]) -> dict[str, Any]:
    items = sorted(specs, key=lambda s: (s.klass, s.kind))
    return {
        "version": 2,
        "count": len(items),
        "symbols": [{
            "kind": spec.kind,
            "class": spec.klass,
            "capability": spec.capability,
            "pins": [str(p.get("name")) for p in spec.pins],
            "pin_count": len(spec.pins),
            "bbox": [round(float(v), 6) for v in spec.bbox],
            "description": spec.description,
        } for spec in items],
    }


def build_table(specs: Iterable[SymbolSpec]) -> str:
    """Markdown 符号表（按 class 分组），返回整表文本。"""
    items = sorted(specs, key=lambda s: (s.klass, s.kind))
    lines = ["| kind | class | pins | capability | description |",
             "| --- | --- | --- | --- | --- |"]
    for spec in items:
        lines.append("| %s | %s | %s | %s | %s |" % (
            spec.kind, spec.klass, _pin_summary(spec), spec.capability,
            spec.description.replace("|", "\\|")))
    return "\n".join(lines) + "\n"


def build_json_index(specs: Iterable[SymbolSpec]) -> str:
    return json.dumps(build_index(specs), ensure_ascii=False, indent=2) + "\n"


def build_sheet_tex(specs: Sequence[SymbolSpec], *, columns: int = 8) -> str:
    from .tikz import compile_sheet
    return compile_sheet(specs, columns=columns)


def build_sheet_svg(specs: Sequence[SymbolSpec], *, columns: int = 8) -> str:
    from .svg import compile_sheet
    return compile_sheet(specs, columns=columns)


def build_catalog(specs: Iterable[SymbolSpec]) -> str:
    """v3 符号库目录（分类统计 + 全量清单 + 变体/动态标记）。"""
    items = sorted(specs, key=lambda s: (s.klass, s.kind))
    class_counts: dict[str, int] = {}
    for spec in items:
        class_counts[spec.klass] = class_counts.get(spec.klass, 0) + 1
    lines = ["# schc v3 SymbolSpec 符号库目录", "",
             "- 生成器：`scripts/schc/symbols/generate.py`（canonical 单一真源）",
             "- 库文件：`symbols/<kind>.json`",
             "- 类数：**%d**" % len(items), "",
             "## class 分布", "",
             "| class | 数量 |", "| --- | --- |"]
    for klass in sorted(class_counts):
        lines.append("| %s | %d |" % (klass, class_counts[klass]))
    lines += ["", "## canonical 锚点类（anchor_frame=circuitikz）", "",
              "| kind | pins |", "| --- | --- |"]
    for spec in items:
        if spec.anchor_frame == "circuitikz":
            pins = ", ".join("%s(%s)" % (p.get("name"), p.get("dir"))
                             for p in spec.pins)
            lines.append("| %s | %s |" % (spec.kind, pins))
    lines += ["", "> 说明：Q/M/U 的 pins 来自 `scripts/symbols_anchors.json` 实测锚点；",
              "> J_njfet/J_pjfet 是 v1.17 国标自绘字形（G=(-0.70, 0)），",
              "> circuitikz `njfet/pjfet` 默认字形的 G 偏移（±0.1925）不采用。", ""]
    lines += ["", "## 门皮肤变体", "",
              "| kind | variants |", "| --- | --- |"]
    for spec in items:
        if spec.variants:
            lines.append("| %s | %s |" % (spec.kind, ", ".join(spec.variant_names())))
    lines += ["", "## 动态引脚", "",
              "| kind | template | names_from |", "| --- | --- | --- |"]
    for spec in items:
        if spec.dynamic_pins:
            lines.append("| %s | %s | %s |" % (
                spec.kind, spec.dynamic_pins.get("template", ""),
                spec.dynamic_pins.get("names_from", "")))
    lines += ["", "## 全量清单", "",
              "| kind | class | pins | variants | dynamic | description |",
              "| --- | --- | --- | --- | --- | --- |"]
    for spec in items:
        pins = ", ".join("%s(%s)" % (p.get("name"), p.get("dir"))
                         for p in spec.pins)
        variants = ", ".join(spec.variant_names()) or "-"
        dynamic = str(spec.dynamic_pins.get("template") or "-")
        lines.append("| %s | %s | %s | %s | %s | %s |" % (
            spec.kind, spec.klass, pins, variants, dynamic,
            spec.description.replace("|", "\\|")))
    return "\n".join(lines) + "\n"


def write_table(specs: Iterable[SymbolSpec], path: str) -> str:
    text = build_table(specs)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    return text


def write_catalog(specs: Iterable[SymbolSpec], path: str) -> str:
    text = build_catalog(specs)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    return text


__all__ = ["TABLE_COLUMNS", "build_index", "build_table", "build_json_index",
           "build_catalog", "build_sheet_tex", "build_sheet_svg",
           "write_table", "write_catalog"]
