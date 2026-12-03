#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""v2 → v1 TikZ 兼容适配器（过渡期）。

只允许本文件 import 旧 `schematic_tikz`。v2 原生渲染器成熟后删除。
"""
from __future__ import annotations

import os
import sys
from typing import Any

_SCRIPTS = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_ROOT = os.path.dirname(_SCRIPTS)
for _p in (_SCRIPTS, os.path.join(_ROOT, "tools")):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def render_tikz_compat(spec: dict[str, Any]) -> dict[str, Any]:
    import schematic_tikz

    return schematic_tikz.render(spec)


__all__ = ["render_tikz_compat"]
