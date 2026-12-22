#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Schematic Compiler v3 — 布线器配置。

``route.solve`` 的 ``config`` 既可以是 :class:`RouteConfig`，也可以是普通 dict
（便于从 JSON 工程文件直接传入）。未知键被忽略，保证向前兼容。
"""
from __future__ import annotations

from dataclasses import dataclass, fields
from typing import Any, Mapping


@dataclass(frozen=True)
class RouteConfig:
    """布线器可调参数（单位均为格）。

    Attributes:
        grid: 均匀网格间距；Hanan 候选坐标会与此网格对齐。
        margin: 图纸边界外扩量。
        body_margin: 器件本体（body ink）外的硬间距。
        escape: 引脚出线长度（沿引脚外法线）。
        bend_cost: 每次折弯的代价（以长度为单位）。
        cross_cost: 与异网导线正交交叉一次的代价。
        length_cost: 单位长度代价。
        wire_clearance: 异网平行线最小间距（0 表示只禁止重叠）。
        max_ripup: 最多拆线次数。
        max_rounds: 布线主循环最大轮数。
        allow_crossings: 是否允许异网正交交叉。
        bus_spacing: bus 成员线间距。
        differential_spacing: 差分对线间距。
        bundle_discount: 成束吸引力折扣（0..0.9，避免负代价）。
        net_order: 显式网名顺序；None 表示自动排序。
        sheet_id: 只布某一张 sheet；None 表示全部。
        optimize: 是否在布通后做一轮交叉优化。
        max_expansions: 单次 A* 最大展开节点数。
        page_aware: 是否按 ``pages`` 列表逐页独立布线（单页是 ``pages`` 长度 1）。
        ripup_batch: 一次失败最多同时拆掉的阻挡网数（完整 rip-up）。
        max_order_restarts: 布通失败时尝试的全局重排次数（含首次）。
        bundle_parallel: 是否为差分对/总线生成真正的平行几何。
        bundle_equal_length: 是否要求同束成员等长（超出容差时补蛇形）。
        bundle_length_tolerance: 等长/间距检查容差（格）。
        bundle_min_parallel: 平行覆盖率下限（0..1）。
    """

    grid: float = 0.5
    margin: float = 1.0
    body_margin: float = 0.08
    escape: float = 0.5
    bend_cost: float = 4.0
    cross_cost: float = 15.0
    length_cost: float = 1.0
    wire_clearance: float = 0.04
    pin_clearance: float = 0.0
    max_ripup: int = 3
    max_rounds: int = 40
    allow_crossings: bool = True
    bus_spacing: float = 0.5
    differential_spacing: float = 0.5
    bundle_discount: float = 0.55
    net_order: tuple[str, ...] | None = None
    port_order_alpha: bool = False
    port_order_perm: int | None = None
    sheet_id: str | None = None
    optimize: bool = True
    max_expansions: int = 60_000
    page_aware: bool = True
    ripup_batch: int = 4
    max_order_restarts: int = 2
    bundle_parallel: bool = True
    bundle_equal_length: bool = True
    bundle_length_tolerance: float = 0.12
    bundle_min_parallel: float = 0.6
    reserve_labels: bool = True

    def __post_init__(self) -> None:
        if self.grid <= 0:
            raise ValueError("RouteConfig.grid must be > 0")
        if not (0.0 <= self.bundle_discount < 1.0):
            raise ValueError("RouteConfig.bundle_discount must be in [0, 1)")
        if self.max_ripup < 0:
            raise ValueError("RouteConfig.max_ripup must be >= 0")
        if self.ripup_batch < 1:
            raise ValueError("RouteConfig.ripup_batch must be >= 1")
        if self.max_order_restarts < 1:
            raise ValueError("RouteConfig.max_order_restarts must be >= 1")

    @classmethod
    def from_mapping(cls, config: "RouteConfig | Mapping[str, Any] | None") -> "RouteConfig":
        """Normalize a RouteConfig / mapping / None into a RouteConfig."""
        if config is None:
            return cls()
        if isinstance(config, RouteConfig):
            return config
        if not isinstance(config, Mapping):
            raise TypeError("config must be RouteConfig, mapping or None, got %r" % type(config))
        known = {f.name for f in fields(cls)}
        kwargs: dict[str, Any] = {}
        for raw_key, value in config.items():
            key = str(raw_key).replace("-", "_")
            if key not in known or value is None:
                continue
            if key == "net_order":
                kwargs[key] = tuple(str(v) for v in value)  # type: ignore[arg-type]
            else:
                kwargs[key] = value
        if "grid" in kwargs:
            kwargs["grid"] = float(kwargs["grid"])
        return cls(**kwargs)


__all__ = ["RouteConfig"]
