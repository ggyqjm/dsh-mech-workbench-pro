#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Schematic Compiler v2 — 布局引擎配置（place 层唯一配置入口）。

单位一律是“格”（cell），与 DesignIR / SymbolSpec 一致。本文件只描述**布局策略**
（栅格、间距、页容量、代价权重）与**缺失符号的兜底策略**；任何具体符号的
bbox / 引脚坐标都必须来自 symbols 注册表（SymbolSpec），不得在这里出现。

`normalize_config` 返回全新 dict，绝不修改调用方传入的对象（契约 §6.5）。
"""
from __future__ import annotations

import copy
from typing import Any, Mapping

# 默认配置。数值口径来自 v1 grid 引擎的出版通道（ROW 0/2/4/6/8、列距 2 格），
# 在 v2 里参数化，便于不同页面密度复用。
DEFAULTS: dict[str, Any] = {
    # ---- 栅格与间距 -----------------------------------------------------
    "grid": 0.5,              # 最终落位对齐步长（格）；0 表示不对齐（styles.grid 同值）
    "pitch": 2.0,             # 器件中心间距基准（格）：器件 bbox ~1 格 + 1 格走线
    "gap": 1.0,               # 任意两个器件 bbox 之间的最小净空（格）
    "margin": 0.5,            # 页内容到页边的留白（格）
    "rail_band": 0.75,        # 页顶/页底预留给电源轨与端口的带宽（格）
    # ---- 页面 -----------------------------------------------------------
    "page": {"w": 10.0, "h": 14.0},     # 单页容量（格）——超出即分页
    "min_sheet": {"w": 3.0, "h": 2.0},  # 内容极小时的画布下限（格）
    "pagination": "auto",     # auto | off：off 表示只出单页、画布随内容增长
    "max_pages": 8,
    "pagination_min_blocks": 4,   # 块数少于此值不拆页（小图拆页破坏读图）
    "page_tolerance": 0.5,        # 单页判定允许的超出量（格）
    # ---- 求解 -----------------------------------------------------------
    "variants": 2,            # 候选排布数（1 = 只出按流向的 shelf 排布）
    "max_legalize_rounds": 200,
    "strict": False,          # True：仍有重叠/越界时直接抛错
    # ---- 语义取向 -------------------------------------------------------
    "mirror_axis": "x",       # 契约 §1：x 轴镜像（y 取反）
    "power_names": ("VCC", "VDD", "VBAT", "V+", "AVDD", "DVDD"),
    "ground_names": ("GND", "AGND", "DGND", "VSS", "0"),
    "source_kinds": ("V", "VAC", "I", "VREF", "BATTERY"),
    "ground_kinds": ("ground",),
    "port_kinds": ("port",),
    # ---- 缺失符号兜底（与 kind 无关的通用尺寸策略，仅用于库未提供该 kind 时）----
    "fallback_size": [1.0, 1.0],   # 通用占位外接矩形（宽, 高）
    "derive_missing": True,        # False：缺失符号直接报错（严格模式）
    # ---- 代价权重 -------------------------------------------------------
    "cost_weights": {"wirelength": 1.0, "crossings": 2.0, "area": 0.01},
}

# 子 dict 需要深合并的键
_NESTED = ("page", "min_sheet", "cost_weights")


def normalize_config(config: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """合并默认配置并校验，返回全新的 dict（深拷贝）。"""
    cfg: dict[str, Any] = copy.deepcopy(DEFAULTS)
    if config:
        for key, value in dict(config).items():
            if key in _NESTED and isinstance(value, Mapping):
                merged = dict(cfg.get(key) or {})
                merged.update(dict(value))
                cfg[key] = merged
            else:
                cfg[key] = copy.deepcopy(value)
    _validate(cfg)
    return cfg


def _validate(cfg: dict[str, Any]) -> None:
    grid = float(cfg["grid"])
    if grid < 0:
        raise ValueError("config.grid must be >= 0, got %r" % (grid,))
    for key in ("pitch", "gap", "margin", "rail_band"):
        if float(cfg[key]) < 0:
            raise ValueError("config.%s must be >= 0, got %r" % (key, cfg[key]))
    if float(cfg["pitch"]) <= 0:
        raise ValueError("config.pitch must be > 0")
    for key in ("page", "min_sheet"):
        box = cfg[key]
        if float(box.get("w", 0)) <= 0 or float(box.get("h", 0)) <= 0:
            raise ValueError("config.%s must have positive w/h, got %r" % (key, box))
    if str(cfg["pagination"]) not in ("auto", "off"):
        raise ValueError("config.pagination must be 'auto' or 'off'")
    if int(cfg["max_pages"]) < 1:
        raise ValueError("config.max_pages must be >= 1")
    if int(cfg["pagination_min_blocks"]) < 1:
        raise ValueError("config.pagination_min_blocks must be >= 1")
    if float(cfg["page_tolerance"]) < 0:
        raise ValueError("config.page_tolerance must be >= 0")
    if str(cfg["mirror_axis"]) not in ("x", "y"):
        raise ValueError("config.mirror_axis must be 'x' or 'y'")
    size = cfg["fallback_size"]
    if len(size) != 2 or float(size[0]) <= 0 or float(size[1]) <= 0:
        raise ValueError("config.fallback_size must be [w, h] > 0, got %r"
                         % (size,))
    weights = cfg["cost_weights"]
    for key in ("wirelength", "crossings", "area"):
        if float(weights.get(key, 0.0)) < 0:
            raise ValueError("config.cost_weights.%s must be >= 0" % key)


__all__ = ["DEFAULTS", "normalize_config"]