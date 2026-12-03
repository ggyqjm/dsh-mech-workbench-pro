#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Schematic Compiler v2 — 正交布线器。

公共接口：

    route.solve(design, placement, symbols, config) -> RoutedIR

RoutedIR = Placement + ``wires`` / ``junctions`` / ``opens``（见
``docs/architecture/v2-contracts.md`` §4）。

实现栈：
    * Hanan/可见性图（``hanan``）
    * 方向+折弯代价 A*（``astar``）
    * 多端子 Steiner（``steiner``）
    * rip-up & reroute（``router``）
    * junction / 死端清理（``cleanup``）
    * bus / 差分软成束（``bundle``）
"""
from __future__ import annotations

from .config import RouteConfig
from .router import Router, solve
from .validate import validate_routed

__all__ = ["RouteConfig", "Router", "solve", "validate_routed"]
