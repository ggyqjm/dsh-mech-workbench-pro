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
                "current_mirror", "matched_pair", "amp_stage", "opamp_stage",
                "bjt_ce_amp_chain", "opamp_network")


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
                 if graph.roles.get(ref) == ROLE_GATE and ref not in consumed]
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



def _recognize_opamp_network(graph: DesignGraph, consumed: set[str],
                             config: Mapping[str, Any]) -> list[Block]:
    """Recognise a multi-opamp R/C network (>=3 opamps) as one rigid block.

    Three-opamp circuits (state-variable filter, instrumentation amplifier)
    used to be split greedily into overlapping ``opamp_stage`` blocks and then
    stacked vertically by the shelf packer, which scattered shared feedback
    resistors across unrelated rows.  The network recognizer keeps all opamps
    in one block and records which R/C belong to each opamp (inverting inputs,
    non-inverting network, local feedback, output load) so the template can
    place them around a textbook horizontal opamp row.
    """
    opamps = [ref for ref in sorted(graph.components)
              if graph.roles.get(ref) == ROLE_OPAMP and ref not in consumed]
    if len(opamps) < 3:
        return []
    source_kinds = tuple(config.get("source_kinds") or ())
    passives: list[str] = []
    for ref in sorted(graph.components):
        if ref in consumed or ref in opamps:
            continue
        role = graph.roles.get(ref)
        kind = graph.components[ref].kind
        if kind in source_kinds or role == ROLE_TERMINAL:
            continue
        if role in (ROLE_TRANSISTOR, ROLE_GATE):
            return []
        if role != ROLE_TWO_TERMINAL or not kind.startswith(("R", "C")):
            return []
        passives.append(ref)
    # Every R/C must be attached to this opamp network; unrelated standalone
    # passives elsewhere on the sheet make the global layout ambiguous.
    for ref in opamps:
        pins = graph.pins.get(ref, {})
        if not {"in1", "in2", "out"} <= set(pins):
            return []
    nets_of = {ref: {net for _, net in graph.pins.get(ref, {}).items()}
               for ref in opamps + passives}
    if any(len(nets_of[r]) != 2 for r in passives):
        return []
    by_net: dict[str, list[str]] = {}
    for ref in passives:
        for net in nets_of[ref]:
            by_net.setdefault(net, []).append(ref)
    # Only consider networks whose passives are mostly confined to opamp nets
    # (avoid stealing a mixed analog sheet with diodes/transformers/etc.).
    opamp_nets = {net for ref in opamps for net in nets_of[ref]
                  if not graph.is_rail(net)}
    for ref in passives:
        if len(nets_of[ref] & opamp_nets) < 1:
            return []

    in1 = {ref: graph.pins[ref]["in1"] for ref in opamps}
    in2 = {ref: graph.pins[ref]["in2"] for ref in opamps}
    out = {ref: graph.pins[ref]["out"] for ref in opamps}
    order0 = sorted(opamps)

    def pick_owner(candidates: list[str], nets: set[str],
                   role_key: str) -> tuple[str, str]:
        for u in order0:
            if role_key == "feedback" and nets == {in1[u], out[u]}:
                return u, "feedback"
            if role_key == "in1" and in1[u] in nets and out[u] != in1[u]:
                return u, "input"
            if role_key == "in2" and in2[u] in nets and out[u] != in2[u]:
                return u, "noninv"
        return "", ""

    buckets: dict[str, dict[str, list[str]]] = {
        u: {"feedback": [], "input": [], "noninv": [], "load": [], "extra": [],
            "shared": []}
        for u in opamps
    }
    for ref in passives:
        nets = nets_of[ref]
        # 1) local feedback out -> in1
        owner = next((u for u in order0 if nets == {in1[u], out[u]}), "")
        if owner:
            buckets[owner]["feedback"].append(ref)
            continue
        # 2a) shared element between two inverting inputs (gain resistor
        #     between instrumentation-amp input buffers)
        in1_owners = [u for u in order0 if in1[u] in nets]
        if len(in1_owners) >= 2:
            buckets[in1_owners[0]]["shared"].append(ref)
            continue
        # 2b) element touching an inverting input (input/summing/feedback-to-other)
        owner = in1_owners[0] if in1_owners else ""
        if owner:
            buckets[owner]["input"].append(ref)
            continue
        # 3) output load to a rail/ground (must precede noninv, because
        #    grounded non-inverting inputs share the GND net with loads)
        owner = next((u for u in order0 if out[u] in nets
                      and any(graph.is_ground(n) or graph.is_rail(n)
                              for n in nets - {out[u]})), "")
        if owner:
            buckets[owner]["load"].append(ref)
            continue
        # 4) element touching a real (non-ground) non-inverting input
        owner = next((u for u in order0 if in2[u] in nets
                      and not graph.is_ground(in2[u])
                      and not graph.is_rail(in2[u])), "")
        if owner:
            buckets[owner]["noninv"].append(ref)
            continue
        buckets[order0[0]]["extra"].append(ref)

    # Determine left-to-right opamp order: external-input-seeded roots first,
    # then follow signal flow through input/noninv elements.
    external_nets: set[str] = set()
    for net, ports in graph.ports.items():
        if graph.is_rail(net):
            continue
        if any(getattr(p, "direction", "") in ("in", "input", "bidir")
               for p in ports):
            external_nets.add(net)
    for ref in sorted(graph.components):
        if graph.components[ref].kind in source_kinds:
            for net in {n for _, n in graph.pins.get(ref, {}).items()}:
                if not graph.is_ground(net) and not graph.is_rail(net):
                    external_nets.add(net)
    # Also treat a series input element's far net that is a port/source net.
    seeds: set[str] = set()
    for u in opamps:
        for net in (in1[u], in2[u]):
            if net in external_nets:
                seeds.add(u)
        for group in ("input", "noninv"):
            for ref in buckets[u][group]:
                other = (nets_of[ref] - {in1[u], in2[u]})
                if other and any(n in external_nets for n in other):
                    seeds.add(u)
    succ: dict[str, list[str]] = {u: [] for u in opamps}
    for j in opamps:
        for group, pin_map in (("input", in1), ("noninv", in2)):
            for ref in buckets[j][group]:
                others = nets_of[ref] - {pin_map[j]}
                for i in opamps:
                    if i != j and out[i] in others and i not in succ[j]:
                        succ[j].append(i)
    order: list[str] = []
    queue: list[str] = [u for u in order0 if u in seeds] or order0[:1]
    seen: set[str] = set()
    while queue:
        u = queue.pop(0)
        if u in seen:
            continue
        seen.add(u)
        order.append(u)
        for v in sorted(succ[u]):
            if v not in seen:
                queue.append(v)
    for u in order0:
        if u not in seen:
            order.append(u)
    if len(order) != len(opamps):
        return []
    pos_of = {u: i for i, u in enumerate(order)}
    # Sort parallel input elements: external one first, then by source opamp
    # row (so a summing amp's R3/R4/R5 stack top-to-bottom follows the stages).
    for u in opamps:
        inputs = buckets[u]["input"]
        def input_key(ref: str) -> tuple[int, int, str]:
            others = nets_of[ref] - {in1[u]}
            ext = 0 if any(n in external_nets for n in others) else 1
            src_pos = len(opamps)
            for i in opamps:
                if i != u and out[i] in others:
                    src_pos = min(src_pos, pos_of[i])
            return (ext, src_pos, ref)
        buckets[u]["input"] = sorted(inputs, key=input_key)
        buckets[u]["feedback"] = sorted(buckets[u]["feedback"])
        buckets[u]["noninv"] = sorted(buckets[u]["noninv"])
        buckets[u]["load"] = sorted(buckets[u]["load"])

    matched = set(opamps) | set(passives)
    consumed.update(matched)
    stages = []
    roles: dict[str, str] = {}
    shared_info: list[dict[str, Any]] = []
    shared_idx = 0
    for pos, u in enumerate(order):
        roles[u] = "opamp_%d" % pos
        st = {"opamp": u, "feedback": [], "input": [], "noninv": [],
              "load": [], "extra": []}
        for key in ("feedback", "input", "noninv", "load", "extra"):
            for idx, ref in enumerate(buckets[u][key]):
                st[key].append(ref)
                roles[ref] = "%s_%d_%d" % (key, pos, idx)
        for ref in buckets[u]["shared"]:
            nets = nets_of[ref]
            owners = [v for v in order if in1[v] in nets]
            shared_info.append({"ref": ref, "opamps": owners})
            roles[ref] = "shared_%d" % shared_idx
            shared_idx += 1
        stages.append(st)
    return [Block(bid="opamp_network_%s" % order[0], kind="opamp_network",
                  refs=sorted(matched), roles=roles,
                  info={"opamp_order": order, "stages": stages,
                        "shared": shared_info})]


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



def _recognize_bjt_ce_amp_chain(graph: DesignGraph, consumed: set[str],
                                config: Mapping[str, Any]) -> list[Block]:
    """Recognise a multi-stage RC-coupled common-emitter / common-source chain.

    A textbook two/four-stage CE amplifier is one signal chain with shared
    VCC/GND rails, interstage coupling capacitors and one output load.  The
    single-stage recognizer intentionally refuses more than one transistor,
    which used to scatter the bias dividers into a fake bridge and each stage
    into a separate ``amp_stage`` block.  Keeping the whole chain in one rigid
    textbook block lets all base nodes share y=0 and all rail pins share
    y=+/-rail, so the router draws straight buses instead of staircase wires.
    """
    qs = [ref for ref in sorted(graph.components)
          if graph.roles.get(ref) == ROLE_TRANSISTOR
          and graph.components[ref].kind in ("Q_npn", "Q", "M_nmos")
          and ref not in consumed]
    if len(qs) < 2:
        return []
    # All R/C/Q components on this sheet must belong to the chain; source
    # symbols (VCC/Vin) stay as separate supply blocks and are merged later.
    source_kinds = tuple(config.get("source_kinds") or ())
    chain_refs = [ref for ref in sorted(graph.components)
                  if (graph.roles.get(ref) == ROLE_TWO_TERMINAL
                      or graph.roles.get(ref) == ROLE_TRANSISTOR)
                  and graph.components[ref].kind not in source_kinds]
    for ref in chain_refs:
        if ref in consumed:
            return []
        if ref in qs:
            continue
        if graph.roles.get(ref) != ROLE_TWO_TERMINAL:
            return []
        kind = graph.components[ref].kind
        if not kind.startswith(("R", "C")):
            return []

    def nets_of(ref: str) -> set[str]:
        return {net for _, net in graph.pins.get(ref, {}).items()}

    def is_r(ref: str) -> bool:
        return graph.components[ref].kind.startswith("R")

    def is_c(ref: str) -> bool:
        return graph.components[ref].kind.startswith("C")

    stages: list[dict[str, Any]] = []
    power_nets: set[str] = set()
    ground_nets: set[str] = set()
    known_all: set[str] = set()
    for q in qs:
        pins = graph.pins.get(q, {})
        if graph.components[q].kind == "M_nmos":
            if not {"G", "D", "S"} <= set(pins):
                return []
            nb, nc, ne = pins["G"], pins["D"], pins["S"]
        else:
            if not {"B", "C", "E"} <= set(pins):
                return []
            nb, nc, ne = pins["B"], pins["C"], pins["E"]
        if len({nb, nc, ne}) < 3:
            return []
        candidates = [r for r in chain_refs if r != q and r not in qs]
        rc = [r for r in candidates if is_r(r)
              and nc in nets_of(r)
              and any(graph.is_power(n) for n in nets_of(r) - {nc})]
        re = [r for r in candidates if is_r(r)
              and ne in nets_of(r)
              and any(graph.is_ground(n) for n in nets_of(r) - {ne})]
        if len(rc) != 1 or len(re) != 1:
            return []
        npow = next(iter(nets_of(rc[0]) - {nc}))
        ngnd = next(iter(nets_of(re[0]) - {ne}))
        if not graph.is_power(npow) or not graph.is_ground(ngnd):
            return []
        power_nets.add(npow)
        ground_nets.add(ngnd)
        upper = [r for r in candidates if r not in (rc[0], re[0]) and is_r(r)
                 and nets_of(r) == {npow, nb}]
        lower = [r for r in candidates if r not in (rc[0], re[0]) and is_r(r)
                 and nets_of(r) == {nb, ngnd}]
        bypass = [r for r in candidates if r not in (rc[0], re[0]) and is_c(r)
                  and nets_of(r) == {ne, ngnd}]
        if len(upper) != 1 or len(lower) > 1 or len(bypass) > 1:
            return []
        st = {"q": q, "b": nb, "c": nc, "e": ne,
              "rc": rc[0], "re": re[0], "upper": upper[0],
              "lower": lower[0] if lower else None,
              "bypass": bypass[0] if bypass else None}
        stages.append(st)
        known_all.update({nb, nc, ne, npow, ngnd})
    if len(power_nets) != 1 or len(ground_nets) != 1:
        return []
    npow, ngnd = next(iter(power_nets)), next(iter(ground_nets))
    if npow == ngnd:
        return []
    base_by_net = {st["b"]: idx for idx, st in enumerate(stages)}
    coll_by_net = {st["c"]: idx for idx, st in enumerate(stages)}
    used = {ref for st in stages for ref in
            [st["q"], st["rc"], st["re"], st["upper"],
             st["lower"], st["bypass"]] if ref}
    caps = [r for r in chain_refs if r not in qs and is_c(r) and r not in used]
    in_caps: dict[int, list[tuple[str, str]]] = {}
    out_caps: dict[int, list[tuple[str, str]]] = {}
    couplings: list[tuple[str, int, int]] = []
    for cap in caps:
        ns = list(nets_of(cap))
        if len(ns) != 2:
            return []
        a, b = ns
        # interstage coupling: collector of stage i -> base of stage j
        hit = None
        if a in coll_by_net and b in base_by_net:
            hit = (cap, coll_by_net[a], base_by_net[b])
        elif b in coll_by_net and a in base_by_net:
            hit = (cap, coll_by_net[b], base_by_net[a])
        if hit is not None:
            if hit[1] == hit[2]:
                return []
            couplings.append(hit)
            continue
        if a in base_by_net:
            other = b; idx = base_by_net[a]
        elif b in base_by_net:
            other = a; idx = base_by_net[b]
        else:
            other = None; idx = -1
        if other is not None and other not in known_all:
            in_caps.setdefault(idx, []).append((cap, other))
            continue
        if a in coll_by_net:
            other = b; idx = coll_by_net[a]
        elif b in coll_by_net:
            other = a; idx = coll_by_net[b]
        else:
            other = None; idx = -1
        if other is not None and other not in known_all:
            out_caps.setdefault(idx, []).append((cap, other))
            continue
        return []
    # Build a single linear chain covering every stage exactly once.
    preds = {idx: [] for idx in range(len(stages))}
    succs = {idx: [] for idx in range(len(stages))}
    for cap, src, dst in couplings:
        preds[dst].append((src, cap))
        succs[src].append((dst, cap))
    starts = [idx for idx in range(len(stages))
              if not preds[idx] and len(in_caps.get(idx, [])) == 1]
    ends = [idx for idx in range(len(stages))
            if not succs[idx] and len(out_caps.get(idx, [])) == 1]
    if len(starts) != 1 or len(ends) != 1:
        return []
    order = []
    cur = starts[0]
    seen: set[int] = set()
    while True:
        if cur in seen:
            return []
        seen.add(cur)
        order.append(cur)
        if len(succs[cur]) > 1 or len(preds[cur]) > 1:
            return []
        if not succs[cur]:
            break
        cur = succs[cur][0][0]
    if len(seen) != len(stages) or order[-1] != ends[0]:
        return []
    # No dangling/unaccounted coupling caps.
    if len(couplings) != len(stages) - 1:
        return []
    out_cap, out_net = out_caps[ends[0]][0]
    loads = [r for r in chain_refs if is_r(r) and r not in used
             and r != out_cap and nets_of(r) == {out_net, ngnd}]
    if len(loads) != 1:
        return []
    load = loads[0]
    in_cap, in_net = in_caps[starts[0]][0]
    if in_net in known_all:
        return []
    if any(ref not in (in_cap, load) for ref, _ in graph.net_pins.get(in_net, [])
           if ref in chain_refs):
        return []
    if any(ref not in (out_cap, load) for ref, _ in graph.net_pins.get(out_net, [])
           if ref in chain_refs):
        return []
    coupling_cap = {(src, dst): cap for cap, src, dst in couplings}
    matched = set(used) | {in_cap, out_cap, load} | {c for c, _, _ in couplings}
    if matched != set(chain_refs):
        return []
    roles: dict[str, str] = {}
    ordered_stages: list[dict[str, Any]] = []
    for pos, idx in enumerate(order):
        st = stages[idx]
        roles[st["q"]] = "active_%d" % pos
        roles[st["rc"]] = "collector_load_%d" % pos
        roles[st["re"]] = "emitter_leg_%d" % pos
        roles[st["upper"]] = "upper_bias_%d" % pos
        if st["lower"]:
            roles[st["lower"]] = "lower_bias_%d" % pos
        if st["bypass"]:
            roles[st["bypass"]] = "emitter_bypass_%d" % pos
        ost = dict(st)
        if pos == 0:
            ost["input_cap"] = in_cap
            roles[in_cap] = "input_cap"
        else:
            prev_idx = order[pos - 1]
            cap = coupling_cap[(prev_idx, idx)]
            ost["coupling_cap"] = cap
            roles[cap] = "coupling_cap_%d" % pos
        if pos == len(order) - 1:
            ost["output_cap"] = out_cap
            roles[out_cap] = "output_cap"
        ordered_stages.append(ost)
    roles[load] = "load"
    consumed.update(matched)
    info = {
        "power": npow, "ground": ngnd,
        "input": in_net, "output": out_net,
        "stage_count": len(ordered_stages),
        "stages": ordered_stages,
    }
    return [Block(bid="ce_amp_chain_%s" % qs[0], kind="bjt_ce_amp_chain",
                  refs=sorted(matched), roles=roles, info=info)]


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


def _recognize_textbook_555(graph: DesignGraph, consumed: set[str],
                            config: Mapping[str, Any]) -> list[Block]:
    """Recognise a complete 555 timer application sheet as one rigid block."""
    remaining = [ref for ref in sorted(graph.components)
                 if ref not in consumed
                 and graph.roles.get(ref) != ROLE_TERMINAL]
    ics = []
    for ref in remaining:
        if str(graph.components[ref].kind).upper() != "IC":
            continue
        pins = graph.pins.get(ref, {})
        if {"trg", "thr", "dis", "out", "vcc", "gnd"} <= set(pins):
            ics.append(ref)
    if len(ics) != 1:
        return []
    ic = ics[0]
    parts = []
    for ref in remaining:
        if ref == ic:
            continue
        if graph.roles.get(ref) == ROLE_TWO_TERMINAL:
            if not str(graph.components[ref].kind).upper().startswith(("R", "C", "V", "I", "L")):
                return []
            parts.append(ref)
        elif str(graph.components[ref].kind).upper() in ("V", "VCC", "VAC", "I"):
            parts.append(ref)
        else:
            return []
    roles = {ic: "ic"}
    roles.update({ref: "part" for ref in parts})
    consumed.update(roles)
    return [Block(bid="textbook_555_%s" % ic, kind="textbook_555",
                  refs=sorted(roles), roles=roles, info={"ic": ic})]



def _recognize_textbook_bjt_amp(graph: DesignGraph, consumed: set[str],
                                config: Mapping[str, Any]) -> list[Block]:
    """Whole-stage textbook NPN amplifiers:
    * single-NPN common-base / common-emitter style stage with divider bias,
      one collector load, emitter leg, input/output coupling and load;
    * two-NPN Darlington emitter follower (shared collector rail, Q1 E -> Q2 B).
    """
    remaining = [ref for ref in sorted(graph.components)
                 if ref not in consumed
                 and graph.roles.get(ref) != ROLE_TERMINAL]
    if not remaining:
        return []
    qs = [ref for ref in remaining
          if graph.roles.get(ref) == ROLE_TRANSISTOR
          and str(graph.components[ref].kind).upper() in ("Q_NPN", "Q")]
    if len(qs) not in (1, 2):
        return []
    srcs = [ref for ref in remaining
            if str(graph.components[ref].kind).upper() in ("V", "VCC", "I")]
    others = [ref for ref in remaining if ref not in qs and ref not in srcs]
    if len(srcs) != 2:
        return []
    if any(graph.roles.get(ref) != ROLE_TWO_TERMINAL for ref in others):
        return []
    if any(not str(graph.components[ref].kind).upper().startswith(("R", "C"))
           for ref in others):
        return []

    def nets_of(ref: str) -> set[str]:
        return {net for _, net in graph.pins.get(ref, {}).items()}

    def is_r(ref: str) -> bool:
        return str(graph.components[ref].kind).upper().startswith("R")

    def is_c(ref: str) -> bool:
        return str(graph.components[ref].kind).upper().startswith("C")

    def between(kind: str, a: str, b: str, pool=None) -> list[str]:
        return [ref for ref in (others if pool is None else pool)
                if ((kind == "R" and is_r(ref)) or (kind == "C" and is_c(ref)))
                and nets_of(ref) == {a, b}]

    ns0 = nets_of(srcs[0])
    ns1 = nets_of(srcs[1])
    shared = ns0 & ns1
    if len(shared) != 1:
        return []
    ground = next(iter(shared))
    hot0 = next(iter(ns0 - shared))
    hot1 = next(iter(ns1 - shared))
    if not graph.is_ground(ground):
        return []

    if len(qs) == 1:
        q = qs[0]
        pins = graph.pins.get(q, {})
        if not {"B", "C", "E"} <= set(pins):
            return []
        nb, nc, ne = pins["B"], pins["C"], pins["E"]
        for pwr, inn in ((hot0, hot1), (hot1, hot0)):
            # collector load and emitter leg
            rc = between("R", pwr, nc)
            re = between("R", ne, ground)
            if len(rc) != 1 or len(re) != 1:
                continue
            # Divider bias on base
            r1 = between("R", pwr, nb)
            r2 = between("R", nb, ground)
            if len(r1) != 1 or len(r2) != 1:
                continue
            # Input coupling: emitter for common-base, base for common-emitter
            for mode, node in (("cb", ne), ("ce", nb)):
                cin = between("C", inn, node)
                if len(cin) != 1:
                    continue
                cin = cin[0]
                # Output coupling from collector to OUT with load to ground
                outs = []
                for ref in others:
                    if not is_c(ref) or ref == cin:
                        continue
                    if nc in nets_of(ref):
                        outn = next(iter(nets_of(ref) - {nc}))
                        if outn not in (pwr, ground, inn, nb, ne, nc):
                            outs.append((ref, outn))
                if len(outs) != 1:
                    continue
                cout, outn = outs[0]
                rl = between("R", outn, ground)
                if len(rl) != 1:
                    continue
                matched = {q, srcs[0], srcs[1], rc[0], re[0], r1[0], r2[0],
                           cin, cout, rl[0]}
                if matched != set(remaining):
                    continue
                consumed.update(matched)
                roles = {q: "active", rc[0]: "collector_load", re[0]: "emitter_leg",
                         r1[0]: "upper_bias", r2[0]: "lower_bias",
                         cin: "input_cap", cout: "output_cap", rl[0]: "load",
                         srcs[0]: "supply", srcs[1]: "supply"}
                info = {"power": pwr, "ground": ground, "input_net": inn,
                        "output_net": outn, "mode": mode,
                        "vcc_source": srcs[0] if pwr in ns0 else srcs[1],
                        "in_source": srcs[1] if pwr in ns0 else srcs[0]}
                return [Block(bid="textbook_bjt_%s" % q, kind="textbook_bjt_amp",
                              refs=sorted(matched), roles=roles, info=info)]
        return []

    # Darlington emitter follower
    if len(others) != 6:
        return []
    qa, qb = qs[0], qs[1]
    for first, second in ((qa, qb), (qb, qa)):
        p1, p2 = graph.pins.get(first, {}), graph.pins.get(second, {})
        if not ({"B", "C", "E"} <= set(p1) and {"B", "C", "E"} <= set(p2)):
            continue
        if p1["E"] != p2["B"]:
            continue
        e2, b1 = p2["E"], p1["B"]
        for pwr, inn in ((hot0, hot1), (hot1, hot0)):
            if p1["C"] != pwr or p2["C"] != pwr:
                continue
            r1 = between("R", pwr, b1)
            r2 = between("R", b1, ground)
            re = between("R", e2, ground)
            cin = between("C", inn, b1)
            if not (len(r1) == len(r2) == len(re) == len(cin) == 1):
                continue
            cin = cin[0]
            outs = []
            for ref in others:
                if not is_c(ref) or ref == cin:
                    continue
                if e2 in nets_of(ref):
                    outn = next(iter(nets_of(ref) - {e2}))
                    if outn not in (pwr, ground, inn, b1, e2):
                        outs.append((ref, outn))
            if len(outs) != 1:
                continue
            cout, outn = outs[0]
            rl = between("R", outn, ground)
            if len(rl) != 1:
                continue
            matched = {qa, qb, srcs[0], srcs[1], r1[0], r2[0], re[0],
                       cin, cout, rl[0]}
            if matched != set(remaining):
                continue
            consumed.update(matched)
            roles = {first: "q1", second: "q2", r1[0]: "upper_bias",
                     r2[0]: "lower_bias", re[0]: "emitter_leg",
                     cin: "input_cap", cout: "output_cap", rl[0]: "load",
                     srcs[0]: "supply", srcs[1]: "supply"}
            info = {"power": pwr, "ground": ground, "input_net": inn,
                    "output_net": outn, "mode": "darlington",
                    "q1": first, "q2": second,
                    "vcc_source": srcs[0] if pwr in ns0 else srcs[1],
                    "in_source": srcs[1] if pwr in ns0 else srcs[0]}
            return [Block(bid="textbook_darlington_%s" % first,
                          kind="textbook_darlington", refs=sorted(matched),
                          roles=roles, info=info)]
    return []


def _recognize_textbook_rectifier(graph: DesignGraph, consumed: set[str],
                                 config: Mapping[str, Any]) -> list[Block]:
    """Whole-page bridge rectifier + filter + regulator/load textbook block.

    Topology: AC source between two opposite bridge corners, four diodes in
    two vertical legs, a smoothing capacitor across the DC rails, a series
    resistor from the positive rail to OUT and >=2 shunt branches (Zener /
    LED / load) from OUT back to the negative rail.
    """
    remaining = set(graph.components) - consumed
    sources = [ref for ref in sorted(remaining)
               if str(graph.components[ref].kind).upper() == "VAC"]
    if len(sources) != 1:
        return []
    src = sources[0]
    src_nets = {net for _, net in graph.pins.get(src, {}).items()}
    if len(src_nets) != 2:
        return []

    def nets_of(ref: str) -> set[str]:
        return {net for _, net in graph.pins.get(ref, {}).items()}

    diodes = [ref for ref in sorted(remaining)
              if str(graph.components[ref].kind).upper() == "D"]
    if len(diodes) != 4:
        return []
    di_adj: dict[str, list[str]] = {}
    for d in diodes:
        ns = nets_of(d)
        if len(ns) != 2:
            return []
        for n in ns:
            di_adj.setdefault(n, []).append(d)
    corner = {n for n, ds in di_adj.items() if len(ds) == 2}
    if len(corner) != 4 or not src_nets <= corner:
        return []
    dc = sorted(corner - src_nets)
    if len(dc) != 2:
        return []
    others = [ref for ref in sorted(remaining)
              if ref != src and ref not in diodes
              and graph.roles.get(ref) == ROLE_TWO_TERMINAL]
    if any(ref not in others for ref in remaining
           if graph.roles.get(ref) == ROLE_TWO_TERMINAL
           and ref not in diodes and ref != src):
        return []
    # cap between the two DC nodes
    caps = [ref for ref in others if nets_of(ref) == set(dc)]
    if len(caps) != 1:
        return []
    cap = caps[0]
    # choose N as the DC node with >=2 parallel branches to a common OUT node
    chosen = None
    for neg in dc:
        pos = dc[0] if dc[1] == neg else dc[1]
        out_nets = []
        for ref in others:
            ns = nets_of(ref)
            if neg in ns and len(ns) == 2:
                other = next(iter(ns - {neg}))
                if other not in set(dc) | src_nets:
                    out_nets.append(other)
        for out in sorted(set(out_nets)):
            shunt = [ref for ref in others
                     if nets_of(ref) == {neg, out}]
            series = [ref for ref in others
                      if nets_of(ref) == {pos, out}]
            if len(shunt) >= 2 and len(series) == 1:
                matched = set(sources) | set(diodes) | {cap} | set(shunt) | set(series)
                all_refs = {ref for ref in remaining
                            if graph.roles.get(ref) == ROLE_TWO_TERMINAL}
                if matched == all_refs:
                    chosen = (pos, neg, out, shunt, series[0])
                    break
        if chosen:
            break
    if chosen is None:
        return []
    pos, neg, out, shunt, series = chosen
    real_out = out
    # source hot / return corners
    ground = next((n for n in src_nets if graph.is_ground(n)), None)
    hot = next((n for n in src_nets if n != ground), None)
    if ground is None or hot is None:
        return []
    roles: dict[str, str] = {src: "ac_source"}
    left, right = hot, ground
    for d in diodes:
        ns = nets_of(d)
        if ns == {left, pos}:
            roles[d] = "diode_lt"
        elif ns == {left, neg}:
            roles[d] = "diode_lb"
        elif ns == {right, pos}:
            roles[d] = "diode_rt"
        elif ns == {right, neg}:
            roles[d] = "diode_rb"
        else:
            return []
    roles[cap] = "filter_cap"
    roles[series] = "series_r"
    for ref in shunt:
        roles[ref] = "shunt"
    consumed.update(roles)
    info = {"top": pos, "bottom": neg, "left": left, "right": right,
            "output": real_out, "ground": ground,
            "shunt": sorted(shunt), "series": series, "cap": cap, "source": src}
    return [Block(bid="textbook_rectifier_%s" % src, kind="textbook_rectifier",
                  refs=sorted(roles), roles=roles, info=info)]


def recognize(graph: DesignGraph, flow: FlowInfo,
              config: Mapping[str, Any]) -> list[Block]:
    """识别全部块；保证返回的块集合恰好覆盖所有器件一次。"""
    consumed: set[str] = set()
    power = set(flow.power_nets)
    ground = set(flow.ground_nets)
    terminal_refs, terminal_blocks = _recognize_terminals(graph)
    consumed.update(terminal_refs)   # 单端符号不参与链/簇识别，稍后吸附
    blocks: list[Block] = []
    blocks.extend(_recognize_textbook_digital(graph, consumed))
    blocks.extend(_recognize_gate_chains(graph, consumed))
    blocks.extend(_recognize_single_gates(graph, consumed))
    two_refs = [ref for ref in sorted(graph.components)
                if graph.roles.get(ref) == ROLE_TWO_TERMINAL]
    blocks.extend(_recognize_bjt_ce_amp_chain(graph, consumed, config))
    blocks.extend(_recognize_opamp_network(graph, consumed, config))
    blocks.extend(_recognize_textbook_bjt_amp(graph, consumed, config))
    blocks.extend(_recognize_textbook_rectifier(graph, consumed, config))
    blocks.extend(_recognize_textbook_555(graph, consumed, config))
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

# ---------------------------------------------------------------------------
# 教材式整图识别（数字阵列 / 组合 DAG）
# ---------------------------------------------------------------------------
_GATE_KINDS = {"AND", "NAND", "OR", "NOR", "XOR", "XNOR", "NOT",
               "BUFFER", "TRI", "SCHMITT"}
_SEQ_KINDS = {"DFF", "DFF_EN"}


def _natural_key(value: str) -> tuple:
    import re
    return tuple(int(part) if part.isdigit() else part.lower()
                 for part in re.split(r"(\d+)", str(value)))


def _seq_order(graph: DesignGraph, refs: Sequence[str]) -> list[str]:
    """Return a chain order for pure register arrays, else natural output order."""
    q_of = {}
    d_of = {}
    for ref in refs:
        pins = graph.pins.get(ref, {})
        q_of[ref] = pins.get("q")
        d_of[ref] = pins.get("d")
    starts = [ref for ref in refs if d_of[ref] not in set(q_of.values())]
    for start in sorted(starts, key=_natural_key):
        order = [start]
        seen = {start}
        cur = start
        while True:
            qnet = q_of.get(cur)
            nxt = [ref for ref in refs if ref not in seen and d_of.get(ref) == qnet
                   and qnet is not None]
            if len(nxt) != 1:
                break
            cur = nxt[0]
            order.append(cur)
            seen.add(cur)
        if len(order) == len(refs):
            return order
    def out_key(ref: str) -> tuple:
        q = q_of.get(ref) or ""
        ports = graph.ports.get(q, [])
        name = ports[0].name if ports else q
        return (_natural_key(name), _natural_key(ref))
    return sorted(refs, key=out_key)


def _recognize_textbook_digital(graph: DesignGraph, consumed: set[str]) -> list[Block]:
    remaining = sorted(set(graph.components) - consumed)
    if len(remaining) < 3:
        return []
    kinds = {ref: str(graph.components[ref].kind) for ref in remaining}
    seq_refs = [ref for ref in remaining if kinds[ref] in _SEQ_KINDS]
    gate_refs = [ref for ref in remaining if kinds[ref] in _GATE_KINDS]
    # 1) Register arrays, optionally with local combinational feedback logic
    #    (synchronous counter, LFSR, small FSM).  Keep the whole register +
    #    feedback loop in one textbook block so bits stay aligned in columns.
    if (seq_refs and len(seq_refs) + len(gate_refs) == len(remaining)
            and len(seq_refs) >= 2):
        order = _seq_order(graph, seq_refs)
        consumed.update(remaining)
        has_dff_en = all(kinds[r] == "DFF_EN" for r in order)
        return [Block(bid="textbook_seq_%s" % order[0], kind="textbook_seq",
                      refs=order + [ref for ref in gate_refs if ref not in order],
                      roles={ref: ("stage" if ref in order else "logic")
                             for ref in remaining},
                      info={"stages": order,
                            "logic": list(gate_refs),
                            "shift": all(
                                graph.pins[order[i]].get("d") ==
                                graph.pins[order[i - 1]].get("q")
                                for i in range(1, len(order))),
                            "parallel": all(
                                graph.pins[order[i]].get("d") !=
                                graph.pins[order[i - 1]].get("q")
                                for i in range(1, len(order))),
                            "dff_en": has_dff_en})]
    # 2) Pure combinational gate DAG (larger textbook networks).
    if (all(kind in _GATE_KINDS for kind in kinds.values())
            and len(remaining) >= 6):
        consumed.update(remaining)
        return [Block(bid="textbook_gate_%s" % remaining[0],
                      kind="textbook_gate",
                      refs=remaining,
                      roles={ref: "gate" for ref in remaining},
                      info={})]
    return []
