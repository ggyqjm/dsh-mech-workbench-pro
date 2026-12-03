#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""SymbolSpec 编译门面：按目标后端（tikz / svg）分派。

    compile_symbol(spec, target="tikz") -> str
    compile_library(specs, target="svg") -> {kind: str}
    compile_sheet(specs, target="tikz", columns=8) -> str
"""
from __future__ import annotations

from typing import Any, Iterable, Sequence

from .spec import SymbolSpec
from . import svg as _svg
from . import tikz as _tikz

TARGETS = ("tikz", "svg")


def _backend(target: str) -> Any:
    key = str(target or "tikz").lower()
    if key == "tikz":
        return _tikz
    if key == "svg":
        return _svg
    raise ValueError("unknown compile target %r (allowed: %s)" % (target, TARGETS))


def compile_symbol(spec: SymbolSpec, target: str = "tikz", *,
                   pose: dict[str, Any] | None = None,
                   style: dict[str, Any] | None = None) -> str:
    return _backend(target).compile_symbol(spec, pose=pose, style=style)


def compile_library(specs: Iterable[SymbolSpec], target: str = "tikz",
                    *, pose: dict[str, Any] | None = None,
                    style: dict[str, Any] | None = None) -> dict[str, str]:
    backend = _backend(target)
    return {spec.kind: backend.compile_symbol(spec, pose=pose, style=style)
            for spec in specs}


def compile_sheet(specs: Sequence[SymbolSpec], target: str = "tikz", *,
                  columns: int = 8, style: dict[str, Any] | None = None) -> str:
    return _backend(target).compile_sheet(specs, columns=columns, style=style)


__all__ = ["TARGETS", "compile_symbol", "compile_library", "compile_sheet"]
