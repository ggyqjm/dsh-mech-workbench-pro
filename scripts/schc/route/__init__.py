#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Schematic Compiler v3 — 页感知正交布线器。

公共接口：

    route.solve(design, placement_or_pages, symbols, config) -> RoutedIR

``placement_or_pages`` 可以是 Placement dict（v2 兼容）、PageIR dict 列表或
``{"pages": [...]}``。输出 RoutedIR 同时提供顶层 ``wires/junctions/opens``
（向后兼容）与 ``pages``（每页独立 poses/ports/wires/junctions）。

实现栈：
    * 页/坐标空间归一化（``pages``、page-local poses）
    * Hanan/可见性图（``hanan``）
    * 方向+折弯代价 A*（``astar``）
    * 多端子 Steiner（``steiner``）
    * 真差分对/总线平行几何（``parallel``/``bundle``）
    * 完整 rip-up & reroute + 全局重排（``router``）
    * junction / 死端清理（``cleanup``）
"""
from __future__ import annotations

from .bundle import Bundle, BundleRegistry, bundle_report, detect_bundles, \
    spacing_report
from .config import RouteConfig
from .parallel import BundleRoute, plan_parallel_bundle
from .router import Router, SheetRoute, solve
from .validate import validate_routed

__all__ = ["RouteConfig", "Router", "SheetRoute", "solve", "validate_routed",
           "Bundle", "BundleRegistry", "BundleRoute", "detect_bundles",
           "plan_parallel_bundle", "bundle_report", "spacing_report"]
