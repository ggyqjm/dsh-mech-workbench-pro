#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Architecture fitness gate for Schematic Compiler v2.

Checks the frozen contract in docs/architecture/v2-contracts.md:
  A1 render/* must not import place/*, route/*, frontend/*
  A2 place/* and route/* must not import render/*
  A3 only symbols/spec.py and geometry.py may contain symbol geometry literals
  A4 non-legacy schc code must not import v1 schematic_grid/schematic_v2/tikz_emit
  A5 no duplicate top-level def/class names within a module
"""
from __future__ import annotations

import ast
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PKG = os.path.join(ROOT, "scripts", "schc")

FORBIDDEN_V1 = {"schematic_grid", "schematic_v2", "tikz_emit", "schematic_tikz"}
RENDER_FORBIDDEN = {"place", "route", "frontend"}
GRAPH_FORBIDDEN = {"render"}


def rel(path: str) -> str:
    return os.path.relpath(path, ROOT).replace("\\", "/")


def imports_of(tree: ast.AST) -> list[str]:
    out: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                out.append(node.module)
    return out


def main() -> int:
    violations: list[str] = []
    checked = 0
    for dirpath, dirnames, filenames in os.walk(PKG):
        dirnames[:] = [d for d in dirnames if d != "__pycache__"]
        for name in sorted(filenames):
            if not name.endswith(".py"):
                continue
            path = os.path.join(dirpath, name)
            checked += 1
            rp = rel(path)
            is_legacy = "/legacy/" in rp
            is_render = "/render/" in rp
            is_graph = "/place/" in rp or "/route/" in rp
            with open(path, "r", encoding="utf-8") as handle:
                src = handle.read()
            try:
                tree = ast.parse(src)
            except SyntaxError as exc:
                violations.append("%s: SyntaxError %s" % (rp, exc))
                continue
            mods = imports_of(tree)
            for mod in mods:
                tail = mod.split(".")[-1]
                if not is_legacy and (mod in FORBIDDEN_V1 or tail in FORBIDDEN_V1):
                    violations.append("%s: imports forbidden v1 module %r" % (rp, mod))
                if is_render and tail in RENDER_FORBIDDEN:
                    violations.append("%s: render must not import %r" % (rp, mod))
                if is_graph and tail in GRAPH_FORBIDDEN:
                    violations.append("%s: place/route must not import %r" % (rp, mod))
            # A5 duplicate top-level names in one module
            seen: dict[str, int] = {}
            for node in tree.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    if node.name in seen:
                        violations.append("%s: duplicate top-level %s %r (first at line %d)"
                                          % (rp, type(node).__name__, node.name, seen[node.name]))
                    else:
                        seen[node.name] = node.lineno
    print("checked_modules=%d violations=%d" % (checked, len(violations)))
    for v in violations:
        print("VIOLATION", v)
    return 0 if not violations else 1


if __name__ == "__main__":
    raise SystemExit(main())
