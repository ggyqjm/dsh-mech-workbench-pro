#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Schematic Compiler v2 — 模拟块识别。

在 DesignGraph 上识别可整体布图的“块”（block），每个器件恰好属于一个块：
  * inverter_chain  反相器/单入单出逻辑门串联链；
  * bridge          四臂电桥（惠斯通/桥式整流式的四边形，非斜置菱形）；
  * diff_pair       差分对（两管发射极/源极共尾，含集电极负载与尾件）；
  * current_mirror  电流镜（共享控制端 + 二极管接法参考管）；
  * matched_pair    其余共享控制端的成对管；
  * opamp_stage     运放 + 相邻反馈/输入件；
  * amp_stage       单管放大级（管 + 集电极负载 + 发射极腿）；
  * bjt_ce_amp      完整单管共射放大级（偏置、耦合、旁路与负载一体）；
  * rail_chain      两轨之间的竖排串（分压器、RC 分压等）；
  * shunt_chain     信号源→地 的 L 型串（RC 低通：串联件横放 + 对地件竖放）；
  * series_chain    两端都是信号端的横排串；
  * supply          跨轨电源件（孤立的 V/I），可并入相关块；
  * cluster         其余器件按连通性聚成的通用块。

识别细则：
  * 电源件（V/VAC/I/…）若与其它件构成闭环，先拆成独立的 supply 块，再把
    它并入共享同样两个网络的宿主结构块（分压器旁挂电源列）；
  * 分压中点接基极/栅极/门输入时算“抽头”，链在该节点继续（分压偏置）；
  * 多路节点若恰有一个分支直接落到轨/端口，沿该分支续链，其余作支路；
  * 单端地/端口符号不参与链识别，最后吸附到共享该网络的宿主块。

识别全部按名字排序 + 固定优先级，结果确定；不修改输入图。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

from .flow import FlowInfo
from .graph import (DesignGraph, ROLE_GATE, ROLE_OPAMP, ROLE_TERMINAL,
                    ROLE_TRANSISTOR, ROLE_TWO_TERMINAL)

# 桥式/差分对等可吸收“跨轨电源件”的块
_RAIL_BLOCKS = ("rail_chain", "shunt_chain", "bridge", "diff_pair",
                "current_mirror", "matched_pair", "amp_stage", "opamp_stage")


@dataclass
class Block:
    bid: str
    kind: str
    refs: list[str]
    roles: dict[str, str] = field(default_factory=dict)
    info: dict[str, Any] = field(default_factory=dict)
    rank: int = 0

    def __post_init__(self) -> None:
        if not self.refs:
            raise ValueError("block %s has no refs" % self.bid)

    def with_rank(self, rank: int) -> "Block":
        self.rank = int(rank)
        return self


def block_nets(graph: DesignGraph, refs: Iterable[str]) -> dict[str, list[tuple[str, str]]]:
    """块内所有网络 → 块内引脚列表。"""
    wanted = set(refs)
    out: dict[str, list[tuple[str, str]]] = {}
    for net, members in sorted(graph.net_pins.items()):
        inside = [(ref, pin) for ref, pin in members if ref in wanted]
        if inside:
            out[net] = sorted(inside)
    return out


def external_nets(graph: DesignGraph, refs: Iterable[str]) -> set[str]:
    wanted = set(refs)
    out: set[str] = set()
    for net, members in graph.net_pins.items():
        inside = [1 for ref, _ in members if ref in wanted]
        outside = len(members) - len(inside)
        if inside and outside:
            out.add(net)
    return out


def _pin_by_role(graph: DesignGraph, ref: str, targets: Iterable[str]) -> str | None:
    pins = graph.pins.get(ref, {})
    for name in sorted(pins):
        if name in set(targets):
            return name
    return None


def _drain_net(graph: DesignGraph, ref: str) -> str | None:
    pin = _pin_by_role(graph, ref, ("C", "D"))
    return graph.pins[ref][pin] if pin else None


def _control_net(graph: DesignGraph, ref: str) -> str | None:
    pin = _pin_by_role(graph, ref, ("B", "G"))
    return graph.pins[ref][pin] if pin else None


def _emitter_net(graph: DesignGraph, ref: str) -> str | None:
    pin = _pin_by_role(graph, ref, ("E", "S"))
    return graph.pins[ref][pin] if pin else None


def _other_net(graph: DesignGraph, ref: str, entry: str) -> str | None:
    nets = sorted({net for _, net in graph.pins.get(ref, {}).items()})
    if entry in nets:
        rest = [net for net in nets if net != entry]
        return rest[0] if len(rest) == 1 else None
    return None


# ---------------------------------------------------------------------------
# 1) 逻辑门链
# ---------------------------------------------------------------------------
def _gate_pin_nets(graph: DesignGraph, ref: str) -> tuple[str | None, str | None]:
    """单入单出逻辑门的 (输入网, 输出网)；不符合返回 (None, None)。"""
    pins = graph.pins.get(ref, {})
    ins = [p for p in sorted(pins) if p.startswith("in")]
    outs = [p for p in sorted(pins) if p == "out" or p.startswith("out")]
    if len(ins) != 1 or len(outs) != 1:
        return None, None
    return pins[ins[0]], pins[outs[0]]


def _recognize_single_gates(graph: DesignGraph,
                            consumed: set[str]) -> list[Block]:
    """Two-input (or wider) gates are single blocks, not op-amp stages.

    ``_recognize_gate_chains`` deliberately only chains single-input gates
    (inverters/buffers).  A multi-input AND/XOR/OR has one output and several
    inputs, so it cannot be a chain link but is still a first-class gate block.
    Without this pass ``_recognize_clusters`` swallowed the whole gate network
    as one cluster and the digital column layout never saw individual gates.
    """
    blocks: list[Block] = []
    for ref in sorted(graph.components):
        if ref in consumed or graph.roles.get(ref) != ROLE_GATE:
            continue
        consumed.add(ref)
        blocks.append(Block(bid="gate_%s" % ref, kind="gate", refs=[ref],
                            roles={ref: "gate"}, info={"order": [ref]}))
    return blocks


def _recognize_gate_chains(graph: DesignGraph,
                           consumed: set[str]) -> list[Block]:
    gate_refs = [ref for ref in sorted(graph.components)
                 if graph.roles.get(ref) == ROLE_GATE]
    producers: dict[str, list[str]] = {}
    consumers: dict[str, list[str]] = {}
    for ref in gate_refs:
        in_net, out_net = _gate_pin_nets(graph, ref)
        if in_net is None or out_net is None:
            continue
        producers.setdefault(out_net, []).append(ref)
        consumers.setdefault(in_net, []).append(ref)
    blocks: list[Block] = []
    visited: set[str] = set()
    for ref in gate_refs:
        if ref in visited:
            continue
        in_net, _ = _gate_pin_nets(graph, ref)
        if in_net is None:
            continue
        # 向输入方向回溯到链头（环上则就地断开）
        head = ref
        guard = 0
        while guard < 128:
            guard += 1
            head_in, _ = _gate_pin_nets(graph, head)
            feeders = [r for r in sorted(producers.get(head_in or "", []))
                       if r != head and r != ref]
            if len(feeders) != 1 or feeders[0] in visited:
                break
            head = feeders[0]
        chain: list[str] = []
        cursor: str | None = head
        guard = 0
        while cursor is not None and cursor not in visited and guard < 256:
            guard += 1
            chain.append(cursor)
            visited.add(cursor)
            _, out_net = _gate_pin_nets(graph, cursor)
            followers = [r for r in sorted(consumers.get(out_net or "", []))
                         if r not in visited]
            cursor = followers[0] if len(followers) == 1 else None
        if not chain:
            continue
        consumed.update(chain)
        kind = "inverter_chain" if len(chain) > 1 else "gate"
        blocks.append(Block(bid="gate_%s" % chain[0], kind=kind, refs=chain,
                            roles={r: "gate" for r in chain},
                            info={"order": list(chain)}))
    return blocks


# ---------------------------------------------------------------------------
# 2) 四臂电桥
# ---------------------------------------------------------------------------
def _four_cycles(edges: list[tuple[str, str, str]]) -> list[tuple[str, ...]]:
    adj: dict[str, list[tuple[str, str]]] = {}
    for ref, a, b in edges:
        adj.setdefault(a, []).append((ref, b))
        adj.setdefault(b, []).append((ref, a))
    found: dict[tuple[str, ...], tuple[str, ...]] = {}
    for ref, a, b in sorted(edges):
        for ref2, n2 in sorted(adj.get(b, [])):
            if ref2 == ref:
                continue
            for ref3, n3 in sorted(adj.get(n2, [])):
                if ref3 in (ref, ref2):
                    continue
                for ref4, n4 in sorted(adj.get(n3, [])):
                    if ref4 in (ref, ref2, ref3):
                        continue
                    if n4 == a:
                        key = tuple(sorted((ref, ref2, ref3, ref4)))
                        found.setdefault(key, (ref, ref2, ref3, ref4))
    return [found[key] for key in sorted(found)]


def _recognize_bridges(graph: DesignGraph, two_refs: Iterable[str],
                       consumed: set[str]) -> list[Block]:
    edges = []
    for ref in sorted(two_refs):
        nets = sorted({net for _, net in graph.pins.get(ref, {}).items()})
        if len(nets) == 2:
            edges.append((ref, nets[0], nets[1]))
    blocks: list[Block] = []
    for cycle in _four_cycles(edges):
        if any(ref in consumed for ref in cycle):
            continue
        nets: set[str] = set()
        for ref in cycle:
            nets.update(net for _, net in graph.pins[ref].items())
        if len(nets) != 4:
            continue
        power = sorted(net for net in nets if graph.is_power(net))
        ground = sorted(net for net in nets if graph.is_ground(net))
        if len(power) != 1 or len(ground) != 1:
            continue
        taps = sorted(nets - set(power) - set(ground))
        if len(taps) != 2:
            continue
        top, bottom = power[0], ground[0]
        left, right = taps
        corners = {top: "top", bottom: "bottom", left: "left", right: "right"}

        def edge_role(ref: str) -> str | None:
            nets_of = set(net for _, net in graph.pins[ref].items())
            for a, b in ((top, left), (top, right), (left, bottom), (right, bottom)):
                if nets_of == {a, b}:
                    return "top_left" if (a, b) == (top, left) else \
                        "top_right" if (a, b) == (top, right) else \
                        "bottom_left" if (a, b) == (left, bottom) else "bottom_right"
            return None

        roles = {ref: edge_role(ref) for ref in cycle}
        if any(role is None for role in roles.values()):
            continue
        consumed.update(cycle)
        blocks.append(Block(bid="bridge_%s" % cycle[0], kind="bridge",
                            refs=list(cycle), roles=roles,
                            info={"top": top, "bottom": bottom,
                                  "left": left, "right": right,
                                  "corners": corners}))
    return blocks


# ---------------------------------------------------------------------------
# 3) 差分对 / 电流镜 / 匹配对 / 单管级
# ---------------------------------------------------------------------------
def _load_of(graph: DesignGraph, net: str | None, consumed: set[str],
             rail_power: set[str]) -> str | None:
    if net is None:
        return None
    candidates = []
    for ref in sorted(graph.components):
        if ref in consumed or graph.roles.get(ref) != ROLE_TWO_TERMINAL:
            continue
        nets = {n for _, n in graph.pins[ref].items()}
        if net in nets and (nets - {net}) & rail_power:
            candidates.append(ref)
    return candidates[0] if len(candidates) == 1 else None


def _tail_of(graph: DesignGraph, net: str | None, consumed: set[str],
             ground: set[str]) -> str | None:
    if net is None:
        return None
    candidates = []
    for ref in sorted(graph.components):
        if ref in consumed or graph.roles.get(ref) != ROLE_TWO_TERMINAL:
            continue
        nets = {n for _, n in graph.pins[ref].items()}
        if net in nets and (nets - {net}) & ground:
            candidates.append(ref)
    return candidates[0] if len(candidates) == 1 else None


def _recognize_bjt_ce_amp(graph: DesignGraph, consumed: set[str],
                          config: Mapping[str, Any]) -> list[Block]:
    """Recognise a complete, single-stage NPN common-emitter amplifier.

    Textbook common-emitter figures are more than a transistor + Rc + Re: the
textbook layout also owns the base bias divider (or fixed base resistor),
the input/output coupling capacitors, the optional emitter bypass capacitor
and the output load resistor.  Splitting those pieces into independent
chains is what makes a simple CE stage collapse into a scattering of blocks.

    The match is deliberately strict: one NPN transistor, only R/C two-terminal
    parts, no independent sources sharing the sheet, and every component must
    be accounted for by the topology.  That keeps multi-stage amplifiers,
    emitter followers and common-base stages on the existing generic path.
    """
    transistors = [ref for ref in sorted(graph.components)
                   if graph.roles.get(ref) == ROLE_TRANSISTOR
                   and ref not in consumed]
    if len(transistors) != 1:
        return []
    q = transistors[0]
    # Only the default upright NPN symbol has the expected B/C/E orientation.
    if graph.components[q].kind not in ("Q_npn", "Q"):
        return []
    source_kinds = tuple(config.get("source_kinds") or ())
    if any(graph.components[ref].kind in source_kinds
           for ref in graph.components):
        return []
    terminals = {ref for ref in graph.components
                 if graph.roles.get(ref) == ROLE_TERMINAL}
    refs = [ref for ref in sorted(graph.components) if ref not in terminals]
    if len(refs) < 6:
        return []
    for ref in refs:
        if ref == q:
            continue
        if graph.roles.get(ref) != ROLE_TWO_TERMINAL:
            return []
        if not graph.components[ref].kind.startswith(("R", "C")):
            return []

    pins = graph.pins.get(q, {})
    if not {"B", "C", "E"} <= set(pins):
        return []
    net_b, net_c, net_e = pins["B"], pins["C"], pins["E"]

    def comp_nets(ref: str) -> set[str]:
        return {net for _, net in graph.pins.get(ref, {}).items()}

    def is_r(ref: str) -> bool:
        return graph.components[ref].kind.startswith("R")

    def is_c(ref: str) -> bool:
        return graph.components[ref].kind.startswith("C")

    # Collector load to a power rail, emitter leg to ground.
    rc_candidates = [ref for ref in refs if ref != q and is_r(ref)
                     and net_c in comp_nets(ref)
                     and any(graph.is_power(n) for n in comp_nets(ref) - {net_c})]
    if len(rc_candidates) != 1:
        return []
    rc = rc_candidates[0]
    net_power = next(iter(comp_nets(rc) - {net_c}))
    if not graph.is_power(net_power):
        return []

    re_candidates = [ref for ref in refs if ref != q and is_r(ref)
                     and net_e in comp_nets(ref)
                     and any(graph.is_ground(n) for n in comp_nets(ref) - {net_e})]
    if len(re_candidates) != 1:
        return []
    re = re_candidates[0]
    net_ground = next(iter(comp_nets(re) - {net_e}))
    if not graph.is_ground(net_ground):
        return []

    bypass = [ref for ref in refs if ref not in (rc, re) and is_c(ref)
              and comp_nets(ref) == {net_e, net_ground}]
    if len(bypass) > 1:
        return []
    ce = bypass[0] if bypass else None

    # Bias network: upper resistor to power (always), lower resistor to
    # ground (voltage-divider bias only).
    upper = [ref for ref in refs if ref not in (q, rc, re, ce) and is_r(ref)
             and comp_nets(ref) == {net_power, net_b}]
    lower = [ref for ref in refs if ref not in (q, rc, re, ce) and is_r(ref)
             and comp_nets(ref) == {net_b, net_ground}]
    if len(upper) != 1 or len(lower) > 1:
        return []
    r_upper = upper[0]
    r_lower = lower[0] if lower else None

    # Input coupling capacitor: base -> otherwise-unused input net.
    known = {net_b, net_c, net_e, net_power, net_ground}
    input_caps = []
    for ref in refs:
        if ref in (q, rc, re, ce, r_upper, r_lower) or not is_c(ref):
            continue
        nets = comp_nets(ref)
        if net_b in nets and len(nets) == 2:
            other = next(iter(nets - {net_b}))
            if other not in known:
                input_caps.append((ref, other))
    if len(input_caps) != 1:
        return []
    c_in, net_in = input_caps[0]
    if any(ref != c_in for ref, _ in graph.net_pins.get(net_in, []) if ref in refs):
        return []

    # Output coupling capacitor: collector -> output net with a ground load.
    output_caps = []
    for ref in refs:
        if ref in (q, rc, re, ce, r_upper, r_lower, c_in) or not is_c(ref):
            continue
        nets = comp_nets(ref)
        if net_c in nets and len(nets) == 2:
            other = next(iter(nets - {net_c}))
            if other not in known:
                output_caps.append((ref, other))
    if len(output_caps) != 1:
        return []
    c_out, net_out = output_caps[0]
    if net_out in (net_b, net_e, net_in):
        return []

    loads = [ref for ref in refs
             if ref not in (q, rc, re, ce, r_upper, r_lower, c_in, c_out)
             and is_r(ref) and comp_nets(ref) == {net_out, net_ground}]
    if len(loads) != 1:
        return []
    r_load = loads[0]
    for ref, _pin in graph.net_pins.get(net_out, []):
        if ref in refs and ref not in (c_out, r_load):
            return []

    # Exact accounting: a partial match would strand unrelated parts in
    # fragmented blocks and is worse than the existing generic path.
    matched = {q, rc, re, r_upper, c_in, c_out, r_load}
    if ce is not None:
        matched.add(ce)
    if r_lower is not None:
        matched.add(r_lower)
    if matched != set(refs):
        return []

    roles: dict[str, str] = {
        q: "active", rc: "collector_load", re: "emitter_leg",
        r_upper: "upper_bias", c_in: "input_cap",
        c_out: "output_cap", r_load: "load",
    }
    if r_lower is not None:
        roles[r_lower] = "lower_bias"
    if ce is not None:
        roles[ce] = "emitter_bypass"
    consumed.update(matched)
    info = {
        "power": net_power, "ground": net_ground,
        "base": net_b, "collector": net_c, "emitter": net_e,
        "input": net_in, "output": net_out,
        "has_lower_bias": r_lower is not None,
        "has_emitter_bypass": ce is not None,
    }
    return [Block(bid="bjt_amp_%s" % q, kind="bjt_ce_amp",
                  refs=sorted(matched), roles=roles, info=info)]


def _recognize_transistor_blocks(graph: DesignGraph, consumed: set[str],
                                 power: set[str], ground: set[str]) -> list[Block]:
    transistors = [ref for ref in sorted(graph.components)
                   if graph.roles.get(ref) == ROLE_TRANSISTOR and ref not in consumed]
    blocks: list[Block] = []
    used: set[str] = set()

    def free(ref: str) -> bool:
        return ref not in used

    # 3a) 共享控制端 → 电流镜 / 匹配对（先于差分对，避免把镜像对当差分对）
    for index, a in enumerate(transistors):
        if not free(a):
            continue
        control_a = _control_net(graph, a)
        partner = None
        for b in transistors[index + 1:]:
            if free(b) and control_a is not None and _control_net(graph, b) == control_a:
                partner = b
                break
        if partner is None:
            continue
        b = partner
        if _drain_net(graph, a) == control_a or _drain_net(graph, b) == control_a:
            block = _mirror_block(graph, a, b, consumed, used, power, ground)
        else:
            block = _matched_pair_block(graph, a, b, consumed, used)
        blocks.append(block)

    # 3b) 共享发射极/源极 → 差分对
    for index, a in enumerate(transistors):
        if not free(a):
            continue
        emit_a = _emitter_net(graph, a)
        if emit_a is None:
            continue
        partner = None
        for b in transistors[index + 1:]:
            if free(b) and _emitter_net(graph, b) == emit_a:
                partner = b
                break
        if partner is None:
            continue
        b = partner
        control_a, control_b = _control_net(graph, a), _control_net(graph, b)
        if control_a is not None and control_b is not None and control_a != control_b:
            blocks.append(_diff_pair_block(graph, a, b, consumed, used, power, ground))
        else:
            blocks.append(_matched_pair_block(graph, a, b, consumed, used))

    # 3c) 单管放大级
    for a in transistors:
        if not free(a):
            continue
        block = _amp_stage_block(graph, a, consumed, used, power, ground)
        if block is not None:
            blocks.append(block)
    return blocks


def _absorb(graph: DesignGraph, ref: str, roles: dict[str, str], role: str,
            used: set[str], consumed: set[str]) -> None:
    roles[ref] = role
    used.add(ref)
    consumed.add(ref)


def _diff_pair_block(graph: DesignGraph, a: str, b: str, consumed: set[str],
                     used: set[str], power: set[str],
                     ground: set[str]) -> Block | None:
    roles: dict[str, str] = {a: "pair_left", b: "pair_right"}
    used.update((a, b))
    consumed.update((a, b))
    loads = []
    for ref in (a, b):
        load = _load_of(graph, _drain_net(graph, ref), consumed | used, power)
        if load is not None:
            roles[load] = "load_left" if ref == a else "load_right"
            used.add(load)
            consumed.add(load)
            loads.append(load)
    tail = _tail_of(graph, _emitter_net(graph, a), consumed | used, ground)
    if tail is not None:
        roles[tail] = "tail"
        used.add(tail)
        consumed.add(tail)
    kind = "diff_pair"
    info = {"tail_net": _emitter_net(graph, a),
            "left_control": _control_net(graph, a),
            "right_control": _control_net(graph, b),
            "left_output": _drain_net(graph, a),
            "right_output": _drain_net(graph, b),
            "loads": loads, "has_tail": tail is not None}
    return Block(bid="diff_%s_%s" % (a, b), kind=kind,
                 refs=sorted(roles), roles=roles, info=info)


def _mirror_block(graph: DesignGraph, a: str, b: str, consumed: set[str],
                  used: set[str], power: set[str],
                  ground: set[str]) -> Block | None:
    roles = {a: "mirror_left", b: "mirror_right"}
    used.update((a, b))
    consumed.update((a, b))
    return Block(bid="mirror_%s_%s" % (a, b), kind="current_mirror",
                 refs=sorted(roles), roles=roles,
                 info={"control_net": _control_net(graph, a)})


def _matched_pair_block(graph: DesignGraph, a: str, b: str, consumed: set[str],
                        used: set[str]) -> Block | None:
    roles = {a: "pair_left", b: "pair_right"}
    used.update((a, b))
    consumed.update((a, b))
    return Block(bid="matched_%s_%s" % (a, b), kind="matched_pair",
                 refs=sorted(roles), roles=roles, info={})


def _amp_stage_block(graph: DesignGraph, ref: str, consumed: set[str],
                     used: set[str], power: set[str],
                     ground: set[str]) -> Block | None:
    if ref in used:
        return None
    roles = {ref: "active"}
    used.add(ref)
    consumed.add(ref)
    load = _load_of(graph, _drain_net(graph, ref), consumed | used, power)
    if load is not None:
        roles[load] = "load"
        used.add(load)
        consumed.add(load)
    leg = _tail_of(graph, _emitter_net(graph, ref), consumed | used, ground)
    if leg is not None:
        roles[leg] = "leg"
        used.add(leg)
        consumed.add(leg)
    return Block(bid="stage_%s" % ref, kind="amp_stage",
                 refs=sorted(roles), roles=roles,
                 info={"control_net": _control_net(graph, ref),
                       "output_net": _drain_net(graph, ref)})


# ---------------------------------------------------------------------------
# 4) 两终端串联链
# ---------------------------------------------------------------------------
@dataclass
class _Chain:
    refs: list[str]
    nets: list[str]  # 端点、内部节点交替：refs[i] 连接 nets[i] 与 nets[i+1]

    @property
    def start(self) -> str:
        return self.nets[0]

    @property
    def end(self) -> str:
        return self.nets[-1]


def _walk_chains(graph: DesignGraph, remaining: set[str],
                 anchor: set[str]) -> tuple[list[_Chain], set[str]]:
    """把剩余两端器件分解为极大串联路径；返回 (链, 纯环上未覆盖件)。"""
    def parts_at(net: str) -> list[str]:
        return [ref for ref in sorted(remaining)
                if net in {n for _, n in graph.pins[ref].items()}]

    seen: set[str] = set()
    chains: list[_Chain] = []
    for ref in sorted(remaining):
        if ref in seen:
            continue
        nets = sorted({n for _, n in graph.pins[ref].items()})
        if len(nets) != 2:
            continue
        start_nets = [n for n in nets if n in anchor]
        if not start_nets:
            continue
        # 选锚点端作为链头；从另一端向外走
        entry = start_nets[0]
        chain_refs: list[str] = []
        chain_nets: list[str] = [entry]
        cursor_ref, cursor_entry = ref, entry
        guard = 0
        while guard < 512:
            guard += 1
            if cursor_ref in seen:
                break
            seen.add(cursor_ref)
            chain_refs.append(cursor_ref)
            other = _other_net(graph, cursor_ref, cursor_entry)
            if other is None:
                break
            chain_nets.append(other)
            if other in anchor or other == entry:
                break
            neighbours = [r for r in parts_at(other) if r != cursor_ref]
            if len(neighbours) != 1:
                # 多路节点（分压中点接旁路电容/偏置支路）：若恰有一个分支
                # 直接落到锚点（轨/端口），它就是链的延续，其余算支路。
                anchor_like = [r for r in neighbours
                               if r not in seen
                               and _other_net(graph, r, other) in anchor]
                if len(anchor_like) != 1:
                    break
                neighbours = anchor_like
            cursor_ref, cursor_entry = neighbours[0], other
        chains.append(_Chain(refs=chain_refs, nets=chain_nets))
    leftover = {ref for ref in remaining - seen
                if len({n for _, n in graph.pins[ref].items()}) == 2}
    return chains, leftover


def _chain_kind(graph: DesignGraph, chain: _Chain,
                source_kinds: tuple[str, ...] = ()) -> str:
    ends = {chain.start, chain.end}
    rails = {net for net in ends if graph.is_rail(net)}
    if len(chain.refs) == 1:
        kind = graph.components[chain.refs[0]].kind
        if kind in source_kinds:
            return "supply"        # 电源符号：独立供电列（是否跨轨都竖放）
        if graph.is_power(chain.start) and graph.is_ground(chain.end):
            return "rail_chain"
        if graph.is_power(chain.end) and graph.is_ground(chain.start):
            return "rail_chain"
        if any(graph.is_ground(net) for net in ends):
            return "shunt_chain"
        return "series_chain"
    if graph.is_power(chain.start) and graph.is_ground(chain.end) or \
            graph.is_power(chain.end) and graph.is_ground(chain.start):
        return "rail_chain"
    ground_end = [net for net in ends if graph.is_ground(net)]
    if ground_end:
        # 对地链：末端器件是阻性 → 教科书竖排分压；容/感 → L 型滤波
        ground_side = chain.refs[-1] if graph.is_ground(chain.end) else chain.refs[0]
        kind = graph.components[ground_side].kind
        if str(kind).startswith("R") or str(kind) in ("LAMP", "FUSE", "SW"):
            return "rail_chain" if len(rails) else "shunt_chain"
        return "shunt_chain"
    return "series_chain"


def _normalize_chain_direction(graph: DesignGraph, chain: _Chain) -> None:
    """把链统一成“电源/输入在上游、地在末端”的方向（原地调整本函数收到的链）。"""
    def port_dirs(net: str) -> set[str]:
        return {port.direction for port in graph.ports.get(net, [])}

    reverse = False
    if graph.is_ground(chain.start) and not graph.is_ground(chain.end):
        reverse = True
    elif graph.is_power(chain.end) and not graph.is_power(chain.start):
        reverse = True
    elif "in" in port_dirs(chain.end) and "in" not in port_dirs(chain.start):
        reverse = True
    elif "out" in port_dirs(chain.start) and "out" not in port_dirs(chain.end):
        reverse = True
    if reverse:
        chain.refs.reverse()
        chain.nets.reverse()


def _split_source_loop(graph: DesignGraph, chain: _Chain,
                       source_kinds: tuple[str, ...]) -> list[_Chain]:
    """闭合链上恰好有一个电源件时，把它拆出来做“侧边供电列”。

    典型情形：frontend 把 V1 与 R1/R2 都接成闭环（端口是 passive，链没有
    天然断点），拆开后 R1/R2 才是教科书中的竖排分压，V1 落到侧列。
    """
    if chain.start != chain.end or len(chain.refs) < 3:
        return [chain]
    sources = [index for index, ref in enumerate(chain.refs)
               if graph.components[ref].kind in source_kinds]
    if len(sources) != 1:
        return [chain]
    index = sources[0]
    main_refs = chain.refs[index + 1:] + chain.refs[:index]
    main_nets = chain.nets[index + 1:-1] + chain.nets[:index + 1]
    source_nets = [chain.nets[index], chain.nets[index + 1]]
    if source_nets[0] == source_nets[1]:
        return [chain]
    return [_Chain(refs=main_refs, nets=main_nets),
            _Chain(refs=[chain.refs[index]], nets=source_nets)]


def _is_control_tap(graph: DesignGraph, ref: str, pin: str) -> bool:
    """控制端（B/G、门/运放输入）在链中间只算“抽头”，不切断串联链。"""
    role = graph.roles.get(ref)
    if role == ROLE_TRANSISTOR:
        return pin in ("B", "G")
    if role in (ROLE_GATE, ROLE_OPAMP):
        return pin.startswith("in")
    return False


def _recognize_chains(graph: DesignGraph, remaining: set[str],
                      consumed: set[str], anchor: set[str],
                      config: Mapping[str, Any]) -> list[Block]:
    chains, leftover = _walk_chains(graph, remaining, anchor)
    source_kinds = tuple(config.get("source_kinds") or ())
    expanded: list[_Chain] = []
    for chain in chains:
        expanded.extend(_split_source_loop(graph, chain, source_kinds))
    blocks: list[Block] = []
    for chain in expanded:
        if not chain.refs:
            continue
        _normalize_chain_direction(graph, chain)
        kind = _chain_kind(graph, chain, source_kinds)
        consumed.update(chain.refs)
        roles = {ref: "series" for ref in chain.refs}
        if kind == "supply":
            roles = {ref: "supply" for ref in chain.refs}
        elif kind in ("rail_chain", "shunt_chain") and graph.is_ground(chain.end):
            roles[chain.refs[-1]] = "shunt"
        elif kind in ("rail_chain", "shunt_chain") and graph.is_ground(chain.start):
            roles[chain.refs[0]] = "shunt"
        blocks.append(Block(bid="chain_%s" % chain.refs[0], kind=kind,
                            refs=list(chain.refs), roles=roles,
                            info={"start": chain.start, "end": chain.end,
                                  "nodes": list(chain.nets),
                                  "order": list(chain.refs)}))
    if leftover:
        blocks.append(Block(bid="loop_%s" % min(leftover), kind="cluster",
                            refs=sorted(leftover),
                            roles={ref: "loop" for ref in sorted(leftover)},
                            info={"loop": True}))
        consumed.update(leftover)
    return blocks


# ---------------------------------------------------------------------------
# 5) 运放 / 单块 / 兜底簇
# ---------------------------------------------------------------------------
def _recognize_opamp_stages(graph: DesignGraph, consumed: set[str]) -> list[Block]:
    blocks: list[Block] = []
    for ref in sorted(graph.components):
        if ref in consumed or graph.roles.get(ref) != ROLE_OPAMP:
            continue
        refs = [ref]
        roles = {ref: "opamp"}
        nets_of = {net for _, net in graph.pins[ref].items()}
        for other in sorted(graph.components):
            if other in consumed or other in refs:
                continue
            if graph.roles.get(other) != ROLE_TWO_TERMINAL:
                continue
            if graph.components[other].kind not in ("R", "C", "L", "R_pot", "C_pol"):
                continue
            onets = {net for _, net in graph.pins[other].items()}
            if onets & nets_of:
                refs.append(other)
                roles[other] = "feedback"
                consumed.add(other)
        consumed.add(ref)
        blocks.append(Block(bid="opamp_%s" % ref, kind="opamp_stage",
                            refs=sorted(refs), roles=roles, info={}))
    return blocks


def _recognize_clusters(graph: DesignGraph, consumed: set[str]) -> list[Block]:
    remaining = [ref for ref in sorted(graph.components) if ref not in consumed]
    blocks: list[Block] = []
    # 先按非轨网络连通性分组
    parent = {ref: ref for ref in remaining}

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
        if graph.is_rail(net):
            continue
        refs = sorted({ref for ref, _ in members if ref in parent})
        for other in refs[1:]:
            union(refs[0], other)
    groups: dict[str, list[str]] = {}
    for ref in remaining:
        groups.setdefault(find(ref), []).append(ref)
    for root in sorted(groups):
        refs = sorted(groups[root])
        if len(refs) == 1 and graph.roles.get(refs[0]) == ROLE_TWO_TERMINAL:
            nets = sorted({n for _, n in graph.pins[refs[0]].items()})
            kind = "supply" if (len(nets) == 2 and graph.is_power(nets[0])
                                and graph.is_ground(nets[1])) else "rail_chain"
        else:
            kind = "cluster"
        blocks.append(Block(bid="cluster_%s" % refs[0], kind=kind, refs=refs,
                            roles={ref: "member" for ref in refs},
                            info={"single": len(refs) == 1}))
        consumed.update(refs)
    return blocks


# ---------------------------------------------------------------------------
# 6) 跨轨电源件并入相关块
# ---------------------------------------------------------------------------
def _merge_supplies(graph: DesignGraph, blocks: list[Block]) -> None:
    """把孤立的电源符号并入宿块（宿主网络包含电源件的两个网络，且是结构块）。

    只有“有内容”的块才接收电源件：两件以上的梯/串、电桥、差分对、单管级、
    运放级；单个旁路件（如一颗去耦电容）不接收，避免出现 C1+V1 这种假块。
    宿主不要求电源端是 power 轨：前端常把 VIN 标成 analog，信号源仍应并入。
    """
    multi_ref_kinds = ("rail_chain", "shunt_chain", "series_chain")
    hosts: list[Block] = []
    for block in blocks:
        if block.kind not in _RAIL_BLOCKS:
            continue
        if block.kind in multi_ref_kinds and len(block.refs) < 2:
            continue
        hosts.append(block)
    if not hosts:
        return
    keep: list[Block] = []
    for block in blocks:
        if block.kind != "supply" or len(block.refs) != 1:
            keep.append(block)
            continue
        ref = block.refs[0]
        nets = frozenset(sorted({net for _, net in graph.pins[ref].items()}))
        targets = [host for host in hosts
                   if block is not host
                   and nets <= frozenset(block_nets(graph, host.refs))]
        if not targets:
            keep.append(block)
            continue
        host = sorted(targets, key=lambda b: (-len(b.refs), b.bid))[0]
        if ref not in host.refs:
            host.refs = sorted(host.refs + [ref])
            host.roles[ref] = "supply"
            host.info.setdefault("supplies", []).append(ref)
    blocks[:] = keep


# ---------------------------------------------------------------------------
# 6) 单端符号（地/端口）吸附
# ---------------------------------------------------------------------------
def _recognize_terminals(graph: DesignGraph) -> tuple[set[str], list[Block]]:
    """单独收集单引脚符号（地/端口），它们不参与链识别，稍后吸附到宿主块。"""
    refs: set[str] = set()
    blocks: list[Block] = []
    for ref in sorted(graph.components):
        if graph.roles.get(ref) != ROLE_TERMINAL:
            continue
        pins = graph.pins.get(ref, {})
        if len(pins) != 1:
            continue
        refs.add(ref)
        blocks.append(Block(bid="terminal_%s" % ref, kind="terminal",
                            refs=[ref],
                            roles={ref: "ground_symbol"
                                   if graph.components[ref].kind in
                                   ("ground", "GND") else "port_symbol"}))
    return refs, blocks


def _attach_terminals(graph: DesignGraph, blocks: list[Block],
                      terminal_refs: set[str]) -> None:
    """把单端符号并入共享该网络的宿主块；孤立时自成 terminal 块。"""
    hosts = [block for block in blocks if block.kind != "terminal"]
    remaining: list[Block] = []
    for block in blocks:
        if block.kind != "terminal":
            remaining.append(block)
            continue
        ref = block.refs[0]
        net = next(iter(graph.pins[ref].values()))
        candidates = [host for host in hosts
                      if any(net in {n for _, n in graph.pins[r].items()}
                             for r in host.refs)]
        if not candidates:
            remaining.append(block)
            continue
        host = sorted(candidates, key=lambda b: (-len(b.refs), b.bid))[0]
        if ref not in host.refs:
            host.refs = sorted(host.refs + [ref])
            host.roles[ref] = ("ground_symbol"
                               if graph.components[ref].kind in ("ground", "GND")
                               else "port_symbol")
    blocks[:] = remaining
    _ = terminal_refs


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------
def recognize(graph: DesignGraph, flow: FlowInfo,
              config: Mapping[str, Any]) -> list[Block]:
    """识别全部块；保证返回的块集合恰好覆盖所有器件一次。"""
    consumed: set[str] = set()
    power = set(flow.power_nets)
    ground = set(flow.ground_nets)
    terminal_refs, terminal_blocks = _recognize_terminals(graph)
    consumed.update(terminal_refs)   # 单端符号不参与链/簇识别，稍后吸附
    blocks: list[Block] = []
    blocks.extend(_recognize_gate_chains(graph, consumed))
    blocks.extend(_recognize_single_gates(graph, consumed))
    two_refs = [ref for ref in sorted(graph.components)
                if graph.roles.get(ref) == ROLE_TWO_TERMINAL]
    blocks.extend(_recognize_bridges(graph, two_refs, consumed))
    blocks.extend(_recognize_bjt_ce_amp(graph, consumed, config))
    blocks.extend(_recognize_transistor_blocks(graph, consumed, power, ground))
    blocks.extend(_recognize_opamp_stages(graph, consumed))

    remaining = {ref for ref in two_refs if ref not in consumed}
    anchor: set[str] = set()
    for net in graph.net_pins:
        if graph.is_rail(net):
            anchor.add(net)
            continue
        port_dirs = {port.direction for port in graph.ports.get(net, [])}
        members = graph.net_pins.get(net, [])
        inside = [ref for ref, _ in members if ref in remaining]
        outside = [(ref, pin) for ref, pin in members if ref not in remaining]
        if outside and all(_is_control_tap(graph, ref, pin)
                           for ref, pin in outside):
            continue          # 分压偏置的中点抽去基极/栅极：链在这里不断
        if len(inside) != len(members):
            anchor.add(net)   # 连到已识别块/有源件/外部
        elif len(inside) == 1:
            anchor.add(net)   # 外部悬空端
        elif "in" in port_dirs:
            anchor.add(net)   # 输入端口是链的合法起点
    for ref in remaining:
        nets = {n for _, n in graph.pins[ref].items()}
        if len(nets) != 2:
            anchor.update(nets)
    blocks.extend(_recognize_chains(graph, remaining, consumed, anchor, config))
    blocks.extend(_recognize_opamp_stages(graph, consumed))
    blocks.extend(_recognize_clusters(graph, consumed))
    _merge_supplies(graph, blocks)
    blocks.extend(terminal_blocks)
    _attach_terminals(graph, blocks, terminal_refs)

    # 校验覆盖 + 赋 rank
    covered: list[str] = [ref for block in blocks for ref in block.refs]
    if sorted(covered) != sorted(graph.components):
        missing = sorted(set(graph.components) - set(covered))
        extra = sorted({ref for ref in covered if covered.count(ref) > 1})
        raise AssertionError("block cover broken: missing=%r duplicated=%r"
                             % (missing, extra))
    for block in blocks:
        block.rank = min(flow.rank(ref) for ref in block.refs)
    blocks.sort(key=lambda b: (b.rank, b.bid))
    return blocks


__all__ = ["Block", "block_nets", "external_nets", "recognize"]