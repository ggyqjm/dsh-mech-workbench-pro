#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Schematic Compiler v3 — 符号库（SymbolSpec 单一真源）。

公共入口：
    load_library(dir)              -> {kind: SymbolSpec}
    validate_symbol(spec)          -> [str]
    check_symbol / check_library   -> [Issue] / {kind: [Issue]}
    build_canonical_library()      -> {kind: SymbolSpec}（v3 canonical 200 类）
    expand_dynamic(spec, params)   -> SymbolSpec（IC/Block/Header/R_array/MIXER_RING）
    spec.variant_spec("ansi"|"iec")-> SymbolSpec（门皮肤）
    compile_symbol / compile_sheet (TikZ)
    compile_symbol / compile_sheet (SVG)  —— 从 .tikz / .svg 子模块导入
"""
from __future__ import annotations

import os

from .canonical import (anchor_expectations, build_canonical_library,
                        canonical_gates, canonical_overrides,
                        canonical_transistors, load_measured_anchors)
from .compile import compile_library, compile_sheet, compile_symbol
from .dynamic import check_dynamic, expand_dynamic, expand_library
from .invariants import Issue, check_library, check_symbol, format_report, issue_count
from .spec import (ANCHOR_FRAMES, DYNAMIC_TEMPLATES, PRIM_OPS, SymbolSpec,
                   load_library, load_symbol_file, save_library, validate_symbol)
from .table import build_catalog, build_index, build_json_index, build_table
from .tikz import compile_library as compile_tikz_library
from .tikz import compile_sheet as compile_tikz_sheet
from .tikz import compile_symbol as compile_tikz
from .svg import compile_library as compile_svg_library
from .svg import compile_sheet as compile_svg_sheet
from .svg import compile_symbol as compile_svg
from .transform import pin_pose, transform_point, transform_spec

_HERE = os.path.dirname(os.path.abspath(__file__))
LIBRARY_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(_HERE))), "symbols")

__all__ = ["PRIM_OPS", "ANCHOR_FRAMES", "DYNAMIC_TEMPLATES", "SymbolSpec",
           "load_library", "load_symbol_file", "save_library", "validate_symbol",
           "Issue", "check_symbol", "check_library", "issue_count",
           "format_report", "build_index", "build_json_index", "build_table",
           "build_catalog",
           "pin_pose", "transform_point", "transform_spec", "LIBRARY_DIR",
           "compile_symbol", "compile_sheet", "compile_library", "compile_tikz",
           "compile_tikz_sheet", "compile_tikz_library", "compile_svg",
           "compile_svg_sheet", "compile_svg_library",
           "build_canonical_library", "canonical_transistors", "canonical_gates",
           "canonical_overrides", "anchor_expectations", "load_measured_anchors",
           "expand_dynamic", "expand_library", "check_dynamic"]
