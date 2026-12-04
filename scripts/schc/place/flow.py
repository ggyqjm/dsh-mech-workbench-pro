#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Schematic Compiler v2 — 流向分析（flow）。

输入 DesignGraph，输出：
  * 电源/地轨网络（placement 的上下轨与约束来源）；
  * 每个器件的**流向层号**（从输入/源出发，沿非轨网络做最长路分层）；
  * 连通阶段分组（沿非轨网络），用于块的左右顺序；
  * 页面流向轴（有 in/out 端口 → 左→右；纯两端分压类 → 仍按左→右打包）。

只读：不修改 DesignGraph / DesignIR。所有遍历按名字排序，结果确定。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Mapping

from .graph import DesignGraph, ROLE_GATE, ROLE_TRANSISTOR

SOURCE_ROLE_KINDS = ("V", "VAC", "I", "VREF", "BATTERY")


@dataclass(frozen=True)
class FlowInfo:
    power_nets: tuple[str, ...]
    ground_nets: tuple[str, ...]
    source_nets: tuple[str, ...]
    sink_nets: tuple[str, ...]
    ranks: dict[str, int]
    groups: dict[str, int]
    group_order: tuple[int, ...]
    axis: str  # "lr" | "tb"

    def rank(self, ref: str) -> int:
        return int(self.ranks.get(ref, 0))


def source_component_refs(graph: DesignGraph) -> list[str]:
    out: list[str] = []
    for ref in sorted(graph.components):
        kind = graph.components[ref].kind
        if kind in SOURCE_ROLE_KINDS:
            out.append(ref)
    return out


def _seed_nets(graph: DesignGraph, sources: Iterable[str]) -> set[str]:
    seeds: set[str] = set()
    for net, ports in graph.ports.items():
        if graph.is_rail(net):
            continue
        if any(p.direction in ("in", "bidir") for p in ports):
            seeds.add(net)
    for ref in sources:
        for pin, net in graph.pins.get(ref, {}).items():
            if not graph.is_rail(net):
                seeds.add(net)
    # 只有一个器件引脚、又不是轨的网 → 外部端子，也是源。输出端口不是
    # 源：把 S/COUT 当成第 0 层会让后面的 XOR/OR 全部退回输入列。
    for net, members in graph.net_pins.items():
        if graph.is_rail(net) or net in seeds:
            continue
        if any(p.direction in ("out", "bidir")
               for p in graph.ports.get(net, [])):
            continue
        if len(members) == 1:
            seeds.add(net)
    return seeds


def _sink_nets(graph: DesignGraph) -> set[str]:
    sinks: set[str] = set()
    for net, ports in graph.ports.items():
        if any(p.direction in ("out", "bidir") for p in ports):
            sinks.add(net)
    return sinks


def analyse_flow(graph: DesignGraph, config: Mapping[str, Any]) -> FlowInfo:
    """从源出发在“器件-网络”二部图上做 BFS 分层；轨网络不参与传播。"""
    power = tuple(sorted(n for n, kind in graph.net_kind.items() if kind == "power"))
    ground = tuple(sorted(n for n, kind in graph.net_kind.items() if kind == "ground"))
    sources = source_component_refs(graph)
    source_nets = _seed_nets(graph, sources)
    sink_nets = _sink_nets(graph)

    net_rank: dict[str, int] = {net: 0 for net in sorted(source_nets)}
    comp_rank: dict[str, int] = {}
    changed = True
    guard = 0
    while changed and guard < 4096:
        changed = False
        guard += 1
        for ref in sorted(graph.components):
            signal_nets = [net for _, net in sorted(graph.pins.get(ref, {}).items())
                           if not graph.is_rail(net)]
            role = graph.roles.get(ref)
            gate_kinds = tuple(config.get("gate_kinds") or ())
            if role == ROLE_GATE and graph.components[ref].kind in gate_kinds:
                # A logic gate belongs to the stage after its *latest input*;
                # ``min`` would pull an XOR fed by a first-stage gate and a
                # primary input back into the input column.  Never include the
                # gate's own output net in its stage calculation.
                in_nets = [net for pin, net in sorted(graph.pins.get(ref, {}).items())
                           if pin.startswith("in") and not graph.is_rail(net)]
                known = [net_rank[net] for net in in_nets if net in net_rank]
                if not known:
                    continue
                best = max(known) + 1
                gate_rank = best
                if comp_rank.get(ref) != gate_rank:
                    comp_rank[ref] = gate_rank
                    changed = True
                out_nets = [net for pin, net in sorted(graph.pins.get(ref, {}).items())
                            if pin == "out" or pin.startswith("out")]
                for net in out_nets:
                    old = net_rank.get(net)
                    if old is None or old != gate_rank:
                        net_rank[net] = gate_rank
                        changed = True
                continue
            known = [net_rank[net] for net in signal_nets if net in net_rank]
            if not known:
                continue
            best = min(known)
            if comp_rank.get(ref) != best:
                comp_rank[ref] = best
                changed = True
            for net in signal_nets:
                candidate = best + 1
                old = net_rank.get(net)
                if old is None or candidate < old:
                    net_rank[net] = candidate
                    changed = True
        # 只挂在轨上的器件（源/地符号/旁路件）：源器件排 0，其余排到已知层之后
    tail_rank = (max(comp_rank.values()) + 1) if comp_rank else 0
    for ref in sorted(graph.components):
        if ref in comp_rank:
            continue
        comp_rank[ref] = 0 if ref in sources else tail_rank

    _renumber(comp_rank)

    groups, group_order = _group_components(graph, comp_rank)
    axis = "lr" if (any(p.direction in ("in", "out", "bidir")
                        for plist in graph.ports.values() for p in plist)
                    or any(graph.net_pins.get(n) and len(graph.net_pins[n]) == 1
                           for n in graph.net_pins)) else "tb"
    return FlowInfo(power_nets=power, ground_nets=ground,
                    source_nets=tuple(sorted(source_nets)),
                    sink_nets=tuple(sorted(sink_nets)),
                    ranks=comp_rank, groups=groups,
                    group_order=group_order, axis=axis)


def _renumber(comp_rank: dict[str, int]) -> None:
    """把层号压成 0..k 连续整数，保证只用于排序（原地改的是本函数新建的 dict）。"""
    values = sorted(set(comp_rank.values()))
    mapping = {value: index for index, value in enumerate(values)}
    for ref in comp_rank:
        comp_rank[ref] = mapping[comp_rank[ref]]


def _group_components(graph: DesignGraph,
                      comp_rank: Mapping[str, int]) -> tuple[dict[str, int], tuple[int, ...]]:
    """沿非轨网络做并查集：同一阶段/网络的器件同组。"""
    parent: dict[str, str] = {ref: ref for ref in graph.components}

    def find(ref: str) -> str:
        while parent[ref] != ref:
            parent[ref] = parent[parent[ref]]
            ref = parent[ref]
        return ref

    def union(a: str, b: str) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    for net, members in sorted(graph.net_pins.items()):
        if graph.is_rail(net) or len(members) < 2:
            continue
        refs = sorted({ref for ref, _ in members})
        for other in refs[1:]:
            union(refs[0], other)
    roots = {ref: find(ref) for ref in sorted(graph.components)}
    ordered = sorted(set(roots.values()),
                     key=lambda root: (min(comp_rank.get(r, 0) for r in roots
                                           if roots[r] == root), root))
    group_id = {root: index for index, root in enumerate(ordered)}
    groups = {ref: group_id[roots[ref]] for ref in sorted(graph.components)}
    return groups, tuple(group_id[root] for root in ordered)


def device_flow_role(graph: DesignGraph, ref: str,
                     flow: FlowInfo) -> str:
    """器件在流向上的粗分类，供模板选择链/竖排方向。"""
    nets = [net for _, net in sorted(graph.pins.get(ref, {}).items())]
    if not nets:
        return "isolated"
    if all(graph.is_rail(net) for net in nets):
        if any(graph.is_power(net) for net in nets) and \
           any(graph.is_ground(net) for net in nets):
            return "rail_to_rail"
        return "rail_tied"
    if any(graph.is_ground(net) for net in nets):
        return "shunt_ground"
    if any(graph.is_power(net) for net in nets):
        return "supply_side"
    if graph.roles.get(ref) == ROLE_TRANSISTOR:
        return "active"
    return "series"


__all__ = ["FlowInfo", "analyse_flow", "source_component_refs", "device_flow_role"]