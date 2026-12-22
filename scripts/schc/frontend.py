#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Schematic Compiler v3 — spec/netlist → DesignIR（纯前端）。

v3 增补（v2 调用方式不变）：

* **Marker 进 IR**：``Rail/TP/Probe/NC`` 是单节点标记，不再被前端丢弃，落进
  ``Sheet.markers``（v3 契约 §2）；标记的网络若没有其它引脚也会补一个空 net。
* **Net.klass 必须推导**：power/ground/analog/digital/clock/differential/bus/nc
  由网表结构 + 命名 + 可选 ``net_classes``/``net_names``/``net_name_pins`` 推导，
  不再全默认 analog（v3 契约 §2）。
* **多 sheet**：``spec["sheets"] = [{id, netlist, ...}, ...]``；顶层配置（ground/
  port_names/styles…）作为默认值被各 sheet 继承。单 sheet 仍是 ``sheets=[main]``。
* **固定页**：``spec["page"] = {w,h,margin,frame,title_block}`` → ``Sheet.page``；
  未给则由 ``schc.pages`` 按容量自动分页。
* **Port.side**：端口方位（left/right/top/bottom）与 direction 一并进入 IR。
* ``Design.styles`` 保持 v2 的键集（size_cm/page/theme/font_family/label_pt/
  clock/active_low），仅当 spec 显式提供 v3 样式键时才补充，避免改变既有
  label/render 的字体口径；v3 归一由 ``ir.StyleSpec.from_mapping`` 完成。
"""
from __future__ import annotations

import re
from typing import Any, Mapping

from .ir import (Component, Design, Marker, Net, PageSpec, PinRef, Port, Pose,
                 Sheet, StyleSpec)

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
GROUND_NAMES = {"0", "gnd", "ground", "地", "vss", "vee", "agnd", "dgnd"}
POWER_PREFIXES = ("VCC", "VDD", "VEE", "VSS", "VBAT", "V+", "V-", "AVDD",
                   "DVDD", "+", "-")
# 触到这些器件引脚的网 → digital（结构性证据，不靠名字猜）
DIGITAL_KINDS = {"AND", "OR", "NOT", "NAND", "NOR", "XOR", "XNOR", "BUFFER",
                 "TRI", "SCHMITT", "DFF", "JKFF", "TFF", "DLatch", "MUX",
                 "COUNTER", "MEM", "RS", "DEC", "ENC", "HA", "FA", "SRG", "RAM",
                 "H", "Sum"}
NC_NAMES = {"NC", "N/C", "N.C.", "NO CONNECT", "NOCONNECT", "DNC", "NC_"}
_BUS_GROUP = re.compile(r"^([A-Za-z_]+)(\d+)$")
# 只有这些前缀的数字网才按总线处理（N1/N2… 可能是链内节点，不算总线）
_BUS_PREFIXES = {"D", "Q", "A", "ADDR", "DATA", "DB", "DQ", "AD", "DIN",
                 "DOUT", "BUS", "IO", "P", "PA", "BA", "DQ"}
_NC_VERSION_KEYS = ("net_classes", "net_class")


# ---------------------------------------------------------------------------
# 基础判定
# ---------------------------------------------------------------------------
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


def _lower_name(name: str) -> str:
    return str(name).strip().lower()


def _is_ground_name(name: str, ground: str | None) -> bool:
    if ground is not None and str(name) == str(ground):
        return True
    return _lower_name(name) in GROUND_NAMES


def _is_power_name(name: str) -> bool:
    upper = str(name).strip().upper()
    if upper in ("VSS", "VEE", "GND", "AGND", "DGND", "0"):
        return False
    low = str(name).strip().lower()
    return any(low.startswith(prefix.lower()) for prefix in POWER_PREFIXES)


def _is_clock_name(name: str) -> bool:
    upper = str(name).strip().upper()
    if upper in {"CK", "CLK", "CLOCK", "OSC", "XTAL", "SYSCLK",
                 "MCLK", "SCLK", "HCLK", "PCLK"}:
        return True
    if "CLK" in upper or "CLOCK" in upper:
        return True
    return upper.startswith("OSC") or upper.startswith("XTAL")


def _is_nc_name(name: str) -> bool:
    return str(name).strip().upper().replace(" ", "") in {
        item.replace(" ", "") for item in NC_NAMES}


def _numeric_bus_groups(names: list[str], minimum: int = 3) -> set[str]:
    groups: dict[str, list[str]] = {}
    for name in names:
        match = _BUS_GROUP.match(str(name))
        if not match:
            continue
        prefix = match.group(1).upper()
        if prefix not in _BUS_PREFIXES:
            continue
        groups.setdefault(prefix, []).append(str(name))
    out: set[str] = set()
    for _prefix, members in groups.items():
        if len(members) >= minimum:
            out.update(members)
    for name in names:
        if "[" in str(name) or "BUS" in str(name).upper():
            out.add(str(name))
    return out


def _differential_pairs(names: list[str]) -> set[str]:
    lookup = {str(name).upper() for name in names}
    out: set[str] = set()
    suffixes = (("+", "-"), ("-", "+"), ("_P", "_N"), ("_N", "_P"),
                ("_POS", "_NEG"), ("_NEG", "_POS"),
                ("_+", "_-"), ("_-", "_+"))
    for name in names:
        upper = str(name).upper()
        for suffix, partner_suffix in suffixes:
            if not upper.endswith(suffix) or len(upper) <= len(suffix):
                continue
            base = upper[:-len(suffix)]
            if base + partner_suffix in lookup:
                out.add(str(name))
                break
    return out


def net_class(node: str, ground: str | None = None, *,
              label: str | None = None, hint: str | None = None,
              digital: bool = False, differential: bool = False,
              bus: bool = False) -> str:
    """v3 网络类别推导（frontend 唯一实现；优先级见 v3 契约 §2）。"""
    if hint is not None:
        if hint not in ("power", "ground", "analog", "digital", "clock",
                        "differential", "bus", "nc"):
            raise ValueError("net class hint %r 非法" % (hint,))
        return str(hint)
    candidates = [str(node)]
    if label and str(label) != str(node):
        candidates.append(str(label))
    for candidate in candidates:
        if _is_nc_name(candidate):
            return "nc"
    if _is_ground_name(node, ground):
        return "ground"
    for candidate in candidates:
        if _is_ground_name(candidate, ground):
            return "ground"
    if _is_power_name(node):
        return "power"
    for candidate in candidates[1:]:
        if _is_power_name(candidate):
            return "power"
    for candidate in candidates:
        if _is_clock_name(candidate):
            return "clock"
    if differential:
        return "differential"
    if bus:
        return "bus"
    if digital:
        return "digital"
    return "analog"


# 兼容旧名（v2 内部函数曾被直接调用）
_net_class = net_class


# ---------------------------------------------------------------------------
# 样式
# ---------------------------------------------------------------------------
_STYLE_KEYS = ("size_cm", "page", "theme", "font_family", "label_pt", "clock",
               "active_low", "grid", "font_size_pt", "wire_width_pt",
               "symbol_width_pt", "cell_cm", "font_metrics", "frame", "margin",
               "title_block", "open_ports")


def _styles_for(spec: Mapping[str, Any]) -> dict[str, Any]:
    styles = {key: spec[key] for key in _STYLE_KEYS if key in spec}
    title_block = dict(spec.get("title_block") or {})
    if spec.get("title") is not None and "title" not in title_block:
        title_block["title"] = str(spec["title"])
    if title_block:
        styles["title_block"] = title_block
    if spec.get("page") is not None and isinstance(spec.get("page"), Mapping):
        # 固定页的容量信息保留在 styles.page 供 render 侧识别 custom。
        styles.setdefault("page", dict(spec["page"]))
    return styles


# ---------------------------------------------------------------------------
# 单 sheet 展开
# ---------------------------------------------------------------------------
def _marker_of(item: Mapping[str, Any], name: str, kind: str) -> Marker:
    nodes = [str(n) for n in (item.get("nodes") or [])]
    if len(nodes) != 1:
        raise ValueError("标记类元件 %s（%s）必须恰好 1 个节点（挂到网表节点上），"
                         "收到 %r" % (name, kind, nodes))
    at = item.get("at")
    at_tuple: tuple[float, float] | None = None
    if at is not None:
        if not isinstance(at, (list, tuple)) or len(at) != 2:
            raise ValueError("标记 %s 的 at 必须是 [x, y]，收到 %r" % (name, at))
        at_tuple = (float(at[0]), float(at[1]))
    params = dict(item.get("params") or {})
    if item.get("value") is not None:
        params.setdefault("value", item["value"])
    return Marker(name=name, kind=kind, net=nodes[0], at=at_tuple, params=params)


def _side_value(item: Mapping[str, Any]) -> str | None:
    raw = item.get("side")
    if raw is None:
        params = item.get("params") or {}
        raw = params.get("side") or params.get("port_side")
    if raw is None:
        return None
    side = str(raw).strip().lower()
    if side not in ("left", "right", "top", "bottom"):
        raise ValueError("端口 %s 的 side 非法：%r" % (item.get("name"), raw))
    return side


def _direction_value(item: Mapping[str, Any], default: str = "passive") -> str:
    raw = item.get("direction")
    if raw is None:
        raw = (item.get("params") or {}).get("direction")
    if raw is None:
        return default
    direction = str(raw).strip().lower()
    if direction not in ("in", "out", "bidir", "passive", "power"):
        raise ValueError("端口 %s 的 direction 非法：%r" % (item.get("name"), raw))
    return direction


def _canonical_pins(data: Mapping[str, Any], components: set[str],
                    terminals: set[str] | None = None
                    ) -> dict[str, list[PinRef]]:
    raw = data.get("net_name_pins")
    if not isinstance(raw, Mapping) or not raw:
        return {}
    terminals = set(terminals or ())
    overlay: dict[str, list[PinRef]] = {}
    owner: dict[PinRef, str] = {}
    for net_key, entries in raw.items():
        net_name = str(net_key)
        if not isinstance(entries, (list, tuple)):
            raise ValueError("net_name_pins[%s] 必须是引脚数组" % net_name)
        pins: list[PinRef] = []
        for pair in entries:
            if not isinstance(pair, (list, tuple)) or len(pair) != 2:
                raise ValueError("net_name_pins[%s] 条目必须是 [ref, pin]，收到 %r"
                                 % (net_name, pair))
            ref, pin = str(pair[0]), str(pair[1])
            if ref in terminals and ref not in components:
                # 端子（Port/Ground/标记）不是器件 pin；连接由 Sheet.ports 表达。
                continue
            if ref not in components:
                raise ValueError("net_name_pins[%s] 指向不存在的元件 %s"
                                 % (net_name, ref))
            pin_ref = PinRef(ref, pin)
            if pin_ref in owner:
                raise ValueError("net_name_pins: 引脚 %s 同时属于 %s 与 %s"
                                 % (pin_ref, owner[pin_ref], net_name))
            owner[pin_ref] = net_name
            if pin_ref not in pins:
                pins.append(pin_ref)
        overlay[net_name] = pins
    return overlay


def _apply_canonical(pin_map: dict[str, list[PinRef]],
                     overlay: Mapping[str, list[PinRef]]) -> None:
    if not overlay:
        return
    overlay_pins = {pin for pins in overlay.values() for pin in pins}
    for net_name in list(pin_map):
        pin_map[net_name] = [pin for pin in pin_map[net_name]
                             if pin not in overlay_pins]
        if not pin_map[net_name]:
            del pin_map[net_name]
    for net_name, pins in overlay.items():
        existing = pin_map.setdefault(net_name, [])
        for pin in pins:
            if pin not in existing:
                existing.append(pin)


# ---------------------------------------------------------------------------
# 隐式端口方向推断
# ---------------------------------------------------------------------------
_PORT_INFER_SOURCES = {"V", "VAC", "I", "VREF"}
_PORT_INFER_OPAMP_KINDS = {"U", "CMP", "OTA", "Diff", "MULT", "INA"}
_PORT_INFER_GATE_KINDS = {
    "AND", "NAND", "OR", "NOR", "XOR", "XNOR", "NOT", "BUFFER", "TRI",
    "SCHMITT", "DFF", "DFF_EN", "JKFF", "TFF", "DLatch", "HA", "FA", "MUX",
}
_PORT_INFER_GATE_OUT_PINS = {"out", "y", "q", "qn", "qbar", "co", "cout",
                             "sum", "s", "dout", "do"}
_PORT_INFER_PASSIVES = {"R", "R_pot", "C", "C_pol", "L", "L_core", "D",
                        "D_zener", "D_led", "D_schottky", "D_tvs", "D_var",
                        "FUSE", "LAMP", "SW", "SW_push", "XTAL", "FILTER"}
_PORT_INFER_TRANSISTOR_OUT = {"C", "D", "E", "S"}


def _infer_passive_port_directions(components: Sequence[Component],
                                   nets: Sequence[Net],
                                   ports: list[Port]) -> None:
    """无方向的 port（port_names / open_ports 写法）按连通关系推断 in/out。

    旧写法把所有端口都标成 passive，于是输入/输出箭头都朝内、流向分层把
    OUT 当源头、串联链方向反转（电阻被转 180° 后走线绕体）。这里只改
    passive 端口：沿两端无源件做 BFS，先碰到电压源热端 → in；先碰到有源
    输出端（运放/门输出、三极管 C/D/E/S）→ out。遇到地/电源轨即止。
    """
    if not any(port.direction == "passive" for port in ports):
        return
    comp_kind = {comp.ref: str(comp.kind) for comp in components}
    net_pins: dict[str, list[tuple[str, str]]] = {
        str(net.name): [(p.component, p.pin) for p in net.pins] for net in nets
    }
    net_klass = {str(net.name): str(net.klass) for net in nets}
    other_net: dict[tuple[str, str], list[str]] = {}
    pins_of: dict[str, list[tuple[str, str]]] = {}
    for net_name, pins in net_pins.items():
        for ref, pin in pins:
            pins_of.setdefault(ref, []).append((pin, net_name))
    for ref, entries in pins_of.items():
        for pin, net_name in entries:
            other_net.setdefault((ref, pin), []).extend(
                other for other_pin, other in entries if other_pin != pin)

    def classify(start: str) -> str | None:
        if net_klass.get(start) in ("ground", "power"):
            return None
        seen: set[str] = {start}
        frontier: list[str] = [start]
        passed_passive = False
        source_via_passive = False
        for _depth in range(6):
            hits: set[str] = set()
            nxt: list[str] = []
            for net in frontier:
                for ref, pin in net_pins.get(net, []):
                    kind = comp_kind.get(ref, "")
                    low = pin.lower()
                    if kind in _PORT_INFER_SOURCES:
                        # 引脚 1/+ 为热端；2/- 接地或回流，不算方向证据
                        if low in ("1", "+", "p", "pos", "hot", "+1"):
                            if _depth == 0:
                                hits.add("in")
                            else:
                                source_via_passive = True
                        continue
                    if kind in _PORT_INFER_OPAMP_KINDS:
                        if low == "out":
                            hits.add("out")
                        continue
                    if kind in _PORT_INFER_GATE_KINDS:
                        if pin in _PORT_INFER_GATE_OUT_PINS:
                            hits.add("out")
                        continue
                    if pin in _PORT_INFER_TRANSISTOR_OUT and (
                            graph_kind_is_transistor(kind)):
                        hits.add("out")
                        continue
                    if kind in _PORT_INFER_PASSIVES:
                        passed_passive = True
                        for other in other_net.get((ref, pin), []):
                            if other == net or other in seen:
                                continue
                            if net_klass.get(other) in ("ground", "power"):
                                continue
                            seen.add(other)
                            nxt.append(other)
            if "out" in hits:
                return "out"
            if "in" in hits:
                return "in"
            frontier = nxt
            if not frontier:
                break
        # 纯无源网络里，不直接接源、但经串联无源件能追到源的那一端是输出
        # （例如 RC 低通：R 的另一端）；直接接源的 IN 已在上面判成 in。
        if source_via_passive:
            return "out"
        return None

    for port in ports:
        if port.direction != "passive":
            continue
        direction = classify(str(port.net))
        if direction in ("in", "out"):
            port.direction = direction


def graph_kind_is_transistor(kind: str) -> bool:
    return (kind.startswith("Q_") or kind.startswith("M_")
            or kind in ("J_npn", "J_pnj", "J_njfet", "J_pjfet", "IGBT"))


def _elaborate_sheet(data: Mapping[str, Any], sheet_id: str,
                     styles: Mapping[str, Any]) -> Sheet:
    netlist = data.get("netlist")
    if not isinstance(netlist, list) or not netlist:
        raise ValueError("netlist 为空或不是数组")
    components: list[Component] = []
    pin_map: dict[str, list[PinRef]] = {}
    ports: list[Port] = []
    markers: list[Marker] = []
    seen: set[str] = set()
    # PORT/GROUND/标记是单节点“端子”，不是器件；net_name_pins 里出现它们时
    # 只表示端子连接，不应被当成 pin（v1 语义）。
    terminals: set[str] = set()
    ground = str(data.get("ground")) if data.get("ground") is not None else None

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
            terminals.add(name)
            markers.append(_marker_of(item, name, kind))
            continue
        if _etype(item) in ("PORT", "GROUND"):
            terminals.add(name)
            nodes = [str(n) for n in (item.get("nodes") or [])]
            if nodes:
                default = "passive" if _etype(item) == "PORT" else "power"
                ports.append(Port(name=name, net=nodes[0],
                                  direction=_direction_value(item, default),
                                  side=_side_value(item)))
            continue
        pose_data = item.get("at") or [0.0, 0.0]
        pose = Pose(x=float(pose_data[0]), y=float(pose_data[1]),
                    rot=int(item.get("rot") or 0), mirror=int(item.get("mirror") or 0))
        params = dict(item.get("params") or {})
        if item.get("value") is not None:
            params["value"] = item["value"]
        explicit_pins = item.get("pins")
        if isinstance(explicit_pins, dict) and explicit_pins:
            # Dynamic-pin symbols (IC/Block/Header/...) need the real pin
            # names/sides, not the static default pins.
            params["pins"] = _dynamic_pin_specs(explicit_pins)
        components.append(Component(ref=name, kind=kind, pose=pose, params=params))
        for pin, node in pin_nodes(item, kind):
            pin_map.setdefault(node, []).append(PinRef(name, pin))

    # net_name_pins 是 v1 的权威引脚归属表；有则覆盖网表结构的推导。
    component_names = {comp.ref for comp in components}
    _apply_canonical(pin_map,
                     _canonical_pins(data, component_names, terminals))

    # port_names: {node: label}
    for node, label in (data.get("port_names") or {}).items():
        node = str(node)
        if node in pin_map:
            ports.append(Port(name=str(label), net=node, direction="passive"))

    # 显式 ports 列表（v3）：[{name, net, direction, side}]
    for item in data.get("ports") or []:
        if not isinstance(item, Mapping) or not item.get("net"):
            continue
        name = str(item.get("name") or item["net"])
        net_name = str(item["net"])
        if any(port.name == name and port.net == net_name for port in ports):
            continue
        ports.append(Port(name=name, net=net_name,
                          direction=_direction_value(item),
                          side=_side_value(item)))

    # ---- 网络类别推导 ----------------------------------------------------
    net_names = list(pin_map)
    labels = {str(key): str(value)
              for key, value in dict(data.get("net_names") or {}).items()}
    explicit_classes: dict[str, str] = {}
    for key in _NC_VERSION_KEYS:
        raw = data.get(key)
        if isinstance(raw, Mapping):
            for net_key, klass in raw.items():
                klass_name = str(klass)
                if klass_name not in ("power", "ground", "analog", "digital",
                                      "clock", "differential", "bus", "nc"):
                    raise ValueError("net_classes[%s] 非法类别 %r"
                                     % (net_key, klass))
                explicit_classes[str(net_key)] = klass_name
    ref_kind = {comp.ref: comp.kind for comp in components}
    ref_nets: dict[str, set[str]] = {}
    for net_name, pins in pin_map.items():
        for pin in pins:
            ref_nets.setdefault(pin.component, set()).add(net_name)
    digital_nets: set[str] = set()
    for ref, kind in ref_kind.items():
        if kind in DIGITAL_KINDS:
            digital_nets.update(ref_nets.get(ref, set()))
    all_names = sorted(set(net_names)
                       | {str(marker.net) for marker in markers}
                       | {str(port.net) for port in ports})
    differential_nets = _differential_pairs(all_names)
    bus_nets = _numeric_bus_groups(all_names)

    nets: list[Net] = []
    for node, pins in pin_map.items():
        label = labels.get(str(node))
        klass = net_class(node, ground, label=label,
                          hint=explicit_classes.get(str(node)),
                          digital=str(node) in digital_nets,
                          differential=str(node) in differential_nets,
                          bus=str(node) in bus_nets)
        nets.append(Net(name=str(node), pins=pins, klass=klass))
    known = {str(net.name) for net in nets}
    # 标记/端口网络没有器件引脚时补空 net，保证 Marker/Port 可校验、可追踪。
    for marker in markers:
        if marker.net and marker.net not in known:
            klass = ("nc" if marker.kind == "NC" else
                     net_class(marker.net, ground,
                               label=labels.get(marker.net),
                               hint=explicit_classes.get(marker.net)))
            nets.append(Net(name=str(marker.net), pins=[], klass=klass))
            known.add(str(marker.net))
    for port in ports:
        if port.net not in known:
            klass = net_class(port.net, ground, label=labels.get(port.net),
                              hint=explicit_classes.get(port.net))
            nets.append(Net(name=str(port.net), pins=[], klass=klass))
            known.add(str(port.net))

    # ---- 固定页 ----------------------------------------------------------
    page: PageSpec | None = None
    raw_page = data.get("page")
    if isinstance(raw_page, Mapping):
        style_spec = StyleSpec.from_mapping(styles)
        page = PageSpec.from_mapping(raw_page, sheet=sheet_id,
                                     page_id=sheet_id,
                                     cell_cm=style_spec.cell_cm)
    constraints = list(data.get("constraints") or [])
    _infer_passive_port_directions(components, nets, ports)
    return Sheet(id=sheet_id, components=components, nets=nets, ports=ports,
                 constraints=constraints, markers=markers, page=page)


# ---------------------------------------------------------------------------
# 动态引脚参数（IC/Block/Header 等）
# ---------------------------------------------------------------------------
_POWER_TOP = {"vcc", "vdd", "v+", "avdd", "dvdd", "vbias"}
_POWER_BOTTOM = {"gnd", "vss", "vee", "v-", "agnd", "dgnd", "0"}
_OUTPUT_HINTS = ("out", "y", "q", "dout", "do", "sda", "scl")


def _dynamic_pin_specs(pins: dict[str, Any]) -> list[list[Any]]:
    """Map an explicit pin dict {name: net} to dynamic template triples.

    Side/offset are deterministic: power pins top/bottom, outputs right,
    everything else left.  Offsets are evenly spread over [-0.7, 0.7].
    """
    groups: dict[str, list[str]] = {"left": [], "right": [], "top": [], "bottom": []}
    for raw_name in pins:
        name = str(raw_name)
        low = name.lower()
        if low in _POWER_TOP or low.startswith("vcc") or low.startswith("vdd"):
            side = "top"
        elif low in _POWER_BOTTOM or low.startswith("gnd") or low.startswith("vss"):
            side = "bottom"
        elif any(low == hint or low.startswith(hint) for hint in _OUTPUT_HINTS):
            side = "right"
        else:
            side = "left"
        groups[side].append(name)
    out: list[list[Any]] = []
    for side in ("left", "right", "top", "bottom"):
        names = groups[side]
        count = len(names)
        for index, name in enumerate(names):
            offset = 0.0 if count == 1 else -0.7 + 1.4 * index / (count - 1)
            out.append([name, side, round(offset, 6)])
    return out


# ---------------------------------------------------------------------------
# 公共入口
# ---------------------------------------------------------------------------
def elaborate(spec: dict[str, Any]) -> Design:
    """Build DesignIR v3 from a viz_schematic spec. Raises ValueError on bad input."""
    if not isinstance(spec, Mapping):
        raise ValueError("spec 必须是对象")
    styles = _styles_for(spec)
    raw_sheets = spec.get("sheets")
    if raw_sheets is not None and not isinstance(raw_sheets, list):
        raise ValueError("spec.sheets 必须是数组")
    sheets: list[Sheet] = []
    if raw_sheets:
        base = {key: value for key, value in spec.items()
                if key not in ("sheets", "netlist")}
        total = len(raw_sheets)
        for index, entry in enumerate(raw_sheets):
            if not isinstance(entry, Mapping):
                raise ValueError("spec.sheets[%d] 不是对象" % index)
            data = dict(base)
            data.update(entry)
            sheet_id = str(entry.get("id") or entry.get("sheet")
                           or ("main" if total == 1 else "s%d" % (index + 1)))
            sheets.append(_elaborate_sheet(data, sheet_id, styles))
    else:
        sheet_id = str(spec.get("id") or spec.get("sheet") or "main")
        sheets.append(_elaborate_sheet(dict(spec), sheet_id, styles))
    ids = [sheet.id for sheet in sheets]
    if len(ids) != len(set(ids)):
        raise ValueError("sheet id 重复：%r" % (ids,))
    return Design(sheets=sheets, styles=styles, version=3)


__all__ = ["KIND_MAP", "NODE_ORDER", "MARKERS", "DIGITAL_KINDS", "GROUND_NAMES",
           "POWER_PREFIXES", "kind_for", "pin_nodes", "net_class", "elaborate"]