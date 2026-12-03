#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Schematic Compiler v2 — spec/netlist → DesignIR。

纯前端，不依赖旧布局引擎。支持教材网表的常用 type 与显式 pins 形式。
"""
from __future__ import annotations

from typing import Any

from .ir import Component, Design, Net, PinRef, Port, Pose, Sheet

# type(大写) → symbol kind
KIND_MAP: dict[str, str] = {
    "R": "R", "R_POT": "R_pot", "C": "C", "C_POL": "C_pol", "L": "L",
    "L_CORE": "L_core", "D": "D", "D_ZENER": "D_zener", "D_LED": "D_led",
    "D_SCHOTTKY": "D_schottky", "V": "V", "VAC": "VAC", "I": "I",
    "SW": "SW", "SW_PUSH": "SW_push", "FUSE": "FUSE", "LAMP": "LAMP",
    "BRIDGE": "bridge", "L_VAR": "L_var", "D_VAR": "D_var",
    "D_PHOTO": "D_photo", "D_TVS": "D_tvs", "DIAC": "DIAC", "XTAL": "XTAL",
    "CRYSTAL": "XTAL", "RES_LC": "RES_LC", "JUMP": "JUMP", "SAW": "SAW",
    "VREF": "VREF", "FILTER": "FILTER", "TG": "TG",
    "Q": "Q_npn", "M": "M_nmos", "J": "J_njfet",
    "U": "U", "OPAMP": "U",
    "SCR": "SCR", "TRIAC": "TRIAC", "IGBT": "IGBT", "Q_PHOTO": "Q_photo",
    "PHOTO_TRANSISTOR": "Q_photo", "M_NMOS_D": "M_nmos_d", "M_PMOS_D": "M_pmos_d",
    "DIFF": "Diff", "CMP": "CMP", "MULT": "MULT",
    "AND": "AND", "OR": "OR", "NOT": "NOT", "NAND": "NAND", "NOR": "NOR",
    "XOR": "XOR", "XNOR": "XNOR", "BUFFER": "BUFFER", "TRI": "TRI",
    "SCHMITT": "SCHMITT", "DFF": "DFF", "JKFF": "JKFF", "MUX": "MUX",
    "COUNTER": "COUNTER", "MEM": "MEM", "DLATCH": "DLatch", "TFF": "TFF",
    "RS": "RS", "DEC": "DEC", "ENC": "ENC", "HA": "HA", "FA": "FA",
    "SRG": "SRG", "RAM": "RAM", "H": "H", "TRANSFORMER": "TRANSFORMER",
    "TRANSFORMER_RF": "TRANSFORMER_RF", "R_ARRAY": "R_array",
    "MIXER_RING": "MIXER_RING", "HEADER": "HEADER", "BLOCK": "Block",
    "SUM": "Sum", "IC": "IC", "PORT": "Port", "BUS": "Bus", "G": "G",
    "E": "E", "F": "F", "RAIL": "Rail", "TP": "TP", "PROBE": "Probe", "NC": "NC",
}

# 网表 nodes 序 → 引脚名；未列出的两端件用 ("1","2")。
NODE_ORDER: dict[str, tuple[str, ...]] = {
    "Q_npn": ("C", "B", "E"), "Q_pnp": ("C", "B", "E"),
    "Q_photo": ("C", "B", "E"), "IGBT": ("C", "G", "E"),
    "M_nmos": ("D", "G", "S"), "M_pmos": ("D", "G", "S"),
    "M_nmos_d": ("D", "G", "S"), "M_pmos_d": ("D", "G", "S"),
    "J_njfet": ("D", "G", "S"), "J_pjfet": ("D", "G", "S"),
    "U": ("in1", "in2", "out"), "Diff": ("in1", "in2", "out"),
    "CMP": ("in1", "in2", "out"), "MULT": ("in1", "in2", "out"),
    "SCR": ("A", "G", "K"), "TRIAC": ("MT1", "G", "MT2"),
    "TRANSFORMER": ("p1", "p2", "s1", "s2"),
    "TRANSFORMER_RF": ("p1", "p2", "s1", "s2"),
    # 网表约定 8 节点 [a1,b1,a2,b2,a3,b3,a4,b4]（每只电阻两端交替）
    "R_array": ("a1", "b1", "a2", "b2", "a3", "b3", "a4", "b4"),
    "MIXER_RING": ("rf", "lo", "if"),
}

MARKERS = {"Rail", "TP", "Probe", "NC"}
GROUND_NAMES = {"0", "gnd", "ground", "地", "vss", "vee"}
POWER_PREFIXES = ("VCC", "VDD", "VEE", "VSS", "V+", "V-", "+", "-")


def _etype(item: dict[str, Any]) -> str:
    return str(item.get("type") or "").strip().upper()


def _polarity(item: dict[str, Any]) -> str:
    value = item.get("polarity")
    if value is None:
        value = (item.get("params") or {}).get("polarity")
        if value is None:
            value = (item.get("params") or {}).get("type")
    return str(value or "").lower()


def kind_for(item: dict[str, Any]) -> str:
    etype = _etype(item)
    if etype in ("Q",):
        return "Q_pnp" if _polarity(item) == "pnp" else "Q_npn"
    if etype in ("M",):
        return "M_pmos" if _polarity(item) == "pmos" else "M_nmos"
    if etype in ("J",):
        return "J_pjfet" if _polarity(item) == "pjfet" else "J_njfet"
    if etype in KIND_MAP:
        return KIND_MAP[etype]
    # 注册表里的混合大小写 kind 直接透传（AND、DFF、Rail...）
    return str(item.get("type") or "")


def pin_nodes(item: dict[str, Any], kind: str) -> list[tuple[str, str]]:
    """Return [(pin_name, node_name)] in canonical order."""
    explicit = item.get("pins")
    if isinstance(explicit, dict) and explicit:
        return [(str(pin), str(node)) for pin, node in explicit.items()]
    nodes = [str(n) for n in (item.get("nodes") or [])]
    order = NODE_ORDER.get(kind)
    if order:
        return [(name, nodes[i]) for i, name in enumerate(order) if i < len(nodes)]
    if len(nodes) == 2:
        return [("1", nodes[0]), ("2", nodes[1])]
    return [("p%d" % (i + 1), node) for i, node in enumerate(nodes)]


def _net_class(node: str, ground: str | None) -> str:
    if ground is not None and node == ground:
        return "ground"
    low = node.strip().lower()
    if low in GROUND_NAMES:
        return "ground"
    if any(low.startswith(prefix.lower()) for prefix in POWER_PREFIXES):
        return "power"
    return "analog"


def elaborate(spec: dict[str, Any]) -> Design:
    """Build DesignIR from a viz_schematic spec. Raises ValueError on bad input."""
    netlist = spec.get("netlist")
    if not isinstance(netlist, list) or not netlist:
        raise ValueError("netlist 为空或不是数组")
    components: list[Component] = []
    pin_map: dict[str, list[PinRef]] = {}
    ports: list[Port] = []
    seen: set[str] = set()
    ground = str(spec.get("ground")) if spec.get("ground") is not None else None

    for item in netlist:
        if not isinstance(item, dict):
            raise ValueError("netlist item 不是对象")
        name = str(item.get("name") or "")
        if not name:
            raise ValueError("netlist item 缺少 name")
        if name in seen:
            raise ValueError("元件名重复：%s" % name)
        seen.add(name)
        kind = kind_for(item)
        if kind in MARKERS:
            # 单节点标记暂不进入 DesignIR 的 component 表；保留为 constraints 注记。
            continue
        if _etype(item) in ("PORT", "GROUND"):
            nodes = [str(n) for n in (item.get("nodes") or [])]
            if nodes:
                ports.append(Port(name=name, net=nodes[0],
                                  direction="passive" if _etype(item) == "PORT" else "power"))
            continue
        pose_data = item.get("at") or [0.0, 0.0]
        pose = Pose(x=float(pose_data[0]), y=float(pose_data[1]),
                    rot=int(item.get("rot") or 0), mirror=int(item.get("mirror") or 0))
        params = dict(item.get("params") or {})
        if item.get("value") is not None:
            params["value"] = item["value"]
        components.append(Component(ref=name, kind=kind, pose=pose, params=params))
        for pin, node in pin_nodes(item, kind):
            pin_map.setdefault(node, []).append(PinRef(name, pin))

    # port_names: {node: label}
    for node, label in (spec.get("port_names") or {}).items():
        node = str(node)
        if node in pin_map:
            ports.append(Port(name=str(label), net=node, direction="passive"))

    nets: list[Net] = []
    for node, pins in pin_map.items():
        nets.append(Net(name=node, pins=pins,
                        klass=_net_class(node, ground)))
    # 显式 PORT 元件已转成 port；如果 port 的 net 没有 pins（纯标注端口），补空网
    known = {n.name for n in nets}
    for port in ports:
        if port.net not in known:
            nets.append(Net(name=port.net, pins=[], klass=_net_class(port.net, ground)))
            known.add(port.net)

    sheet = Sheet(id="main", components=components, nets=nets, ports=ports,
                  constraints=list(spec.get("constraints") or []))
    styles = {k: spec[k] for k in ("size_cm", "page", "theme", "font_family",
                                   "label_pt", "clock", "active_low") if k in spec}
    return Design(sheets=[sheet], styles=styles)


__all__ = ["KIND_MAP", "NODE_ORDER", "kind_for", "pin_nodes", "elaborate"]
