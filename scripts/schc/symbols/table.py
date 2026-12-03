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


def write_table(specs: Iterable[SymbolSpec], path: str) -> str:
    text = build_table(specs)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    return text


__all__ = ["TABLE_COLUMNS", "build_index", "build_table", "build_json_index",
           "build_sheet_tex", "build_sheet_svg", "write_table"]
