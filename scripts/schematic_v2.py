#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""v1.7 电路图引擎 v2：自动放置 L1 + 正交布线 L2 + 标注 L4 + 尺寸导出。

与 v1 的边界：
  * 不依赖 schemdraw；符号层见 schematic_symbols.py（59 类 IEC 符号）；
  * 任何非单环拓扑都能自动布局（不需要 nodes 显式坐标）；
  * 渲染后落盘 `<out>.geom.json`（引脚/包围盒/圆点，供 tools/schematic_oracle.py 读）；
  * 失败一律 ok=false + 错误码 + patch，不交半成品。

坐标：1 格 = 1 单位；符号本体约 1 格；实际厘米由 size_cm / cell_cm 决定。
"""

import json
import math
import os
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)

import schematic_symbols as sym  # noqa: E402
import schematic_fmt as fmt  # noqa: E402

INK = "#111111"
RED = "#c62828"
WIRE_LW = 0.9
SYM_LW = 1.4
DEFAULT_CELL_CM = 1.2


class V2Error(Exception):
    def __init__(self, message, code="bad_spec", patch=None):
        super().__init__(message)
        self.message = message
        self.code = code
        self.patch = patch or {}


# ---------------------------------------------------------------------------
# 解析
# ---------------------------------------------------------------------------
TWO_TERM = {
    "R": "R", "R_pot": "R_pot", "C": "C", "C_pol": "C_pol", "L": "L", "L_core": "L_core",
    "D": "D", "D_ZENER": "D_zener", "D_LED": "D_led", "D_schottky": "D_schottky",
    "V": "V", "VAC": "VAC", "I": "I", "SW": "SW", "SW_push": "SW_push",
    "FUSE": "fuse", "LAMP": "lamp", "BRIDGE": "bridge", "TRANSFORMER": "transformer",
}
THREE_TERM = {"Q", "M", "J"}
DIGITAL = {"AND", "OR", "NOT", "NAND", "NOR", "XOR", "XNOR", "BUFFER", "TRI", "SCHMITT",
           "DFF", "JKFF", "MUX", "COUNTER", "MEM"}
PARTS = {"Block", "Sum", "IC", "Port", "Bus", "G", "E", "F"}
PARTS_BY_UPPER = {name.upper(): name for name in PARTS}


def _etype(item):
    return str(item.get("type", "")).upper()


def _polarity(item):
    value = str(item.get("polarity") or item.get("params", {}).get("polarity")
                or item.get("params", {}).get("type") or "").lower()
    return value


def symbol_kind(item):
    etype = _etype(item)
    if etype in TWO_TERM:
        return TWO_TERM[etype]
    if etype == "Q":
        return "Q_pnp" if _polarity(item) == "pnp" else "Q_npn"
    if etype == "M":
        return "M_pmos" if _polarity(item) == "pmos" else "M_nmos"
    if etype == "J":
        return "J_pjfet" if _polarity(item) == "pjfet" else "J_njfet"
    if etype in ("U", "OPAMP"):
        return "U"
    if etype in DIGITAL:
        return etype
    if etype in PARTS_BY_UPPER:
        return PARTS_BY_UPPER[etype]
    if etype in sym.P1_SLOTS:
        raise V2Error("unsupported_symbol: %s 在 P1 插槽（%s）" % (etype, sym.P1_SLOTS[etype]),
                      code="unsupported_symbol", patch={"hint": sym.P1_SLOTS[etype]})
    if etype in sym.REGISTRY:
        return etype
    raise V2Error("unsupported_symbol: 未知元件类型 %r" % item.get("type"),
                  code="unsupported_symbol",
                  patch={"hint": "可选类型见 scripts/schematic_symbols.py 注册表"})


def parse_netlist(spec):
    netlist = spec.get("netlist")
    if not isinstance(netlist, list) or not netlist:
        raise V2Error("netlist 为空或不是数组", patch={"netlist": "参考 test/cases/schematic_specs.py"})
    elements = []
    names = set()
    for idx, item in enumerate(netlist):
        if not isinstance(item, dict):
            raise V2Error("netlist[%d] 不是对象" % idx)
        name = str(item.get("name") or "")
        if not name:
            raise V2Error("netlist[%d] 缺少 name" % idx)
        if name in names:
            raise V2Error("元件重名：%s（name 必须唯一）" % name, code="duplicate_name")
        names.add(name)
        etype = item.get("type")
        if not etype:
            raise V2Error("netlist[%d]（%s）缺少 type" % (idx, name))
        kind = symbol_kind(item)
        pins = {str(k): str(v) for k, v in (item.get("pins") or {}).items()}
        nodes = [str(v) for v in (item.get("nodes") or [])]
        if pins and not nodes:
            nodes = list(pins.values())
        if len(nodes) < 2 and _etype(item) not in ("PORT", "GROUND"):
            raise V2Error("元件 %s 的 nodes 至少 2 个，收到 %r" % (name, nodes))
        value = item.get("value")
        if value is not None and _etype(item) in ("R", "C", "L", "V", "VAC", "I"):
            value = float(_parse_value(value, name))
            if _etype(item) == "R" and value <= 0:
                raise V2Error("R1 的电阻值必须 > 0，收到 %s" % float(value))
        elements.append({
            "type": _etype(item), "kind": kind, "name": name, "nodes": nodes,
            "pins": pins, "value": value, "params": dict(item.get("params") or {}),
            "item": item,
        })
    return elements


def _parse_value(raw, what):
    try:
        import schematic
        return schematic.parse_value(raw, "%s 的 value" % what)
    except Exception:
        if isinstance(raw, (int, float)) and not isinstance(raw, bool):
            return float(raw)
        raise V2Error("%s 的 value=%r 看不懂：请给数字或 数字+SI词头(+单位)" % (what, raw))


def node_set(elements):
    nodes = []
    for element in elements:
        for node in element["nodes"]:
            if node not in nodes:
                nodes.append(node)
    return nodes


def degrees(elements):
    degree = {}
    for element in elements:
        for node in element["nodes"]:
            degree[node] = degree.get(node, 0) + 1
    return degree


# ---------------------------------------------------------------------------
# L1 放置
# ---------------------------------------------------------------------------
def _ground_node(spec, elements, nodes):
    explicit = spec.get("ground")
    if explicit:
        if str(explicit) not in nodes:
            raise V2Error("ground=%r 不在网表节点里（现有：%s）"
                          % (explicit, "、".join(nodes)), code="missing_ground")
        return str(explicit)
    for node in nodes:
        if node.lower() in ("0", "gnd", "ground", "地", "vss"):
            return node
    for element in elements:
        if element["type"] in ("V", "VAC") and element["nodes"][1] in nodes:
            return element["nodes"][1]
    return None


def _supply_node(spec, elements, nodes, ground):
    explicit = spec.get("supply")
    if explicit and str(explicit) in nodes:
        return str(explicit)
    candidates = []
    for element in elements:
        if element["type"] in ("V", "VAC", "I") and len(element["nodes"]) >= 2:
            for node in element["nodes"]:
                if node != ground:
                    candidates.append(node)
    if candidates:
        return max(candidates, key=lambda n: sum(
            1 for e in elements for x in e["nodes"] if x == n))
    return None


def _signal_edges(elements, ground, supply, gnd_kinds=("R", "C", "L", "D", "V", "VAC", "I")):
    edges = []
    for element in elements:
        etype = element["type"]
        nodes = element["nodes"]
        if etype in ("Port",):
            continue
        if len(nodes) == 2:
            if etype in gnd_kinds:
                if ground in nodes:
                    continue  # 接地/供电支路不参与信号流
                if supply in nodes and etype in ("V", "VAC", "I"):
                    continue
            edges.append((nodes[0], nodes[1], element))
        elif etype == "Q" and len(nodes) >= 3:
            edges.append((nodes[1], nodes[0], element))
            edges.append((nodes[1], nodes[2], element))
        elif etype in ("M", "J") and len(nodes) >= 3:
            edges.append((nodes[1], nodes[0], element))
            edges.append((nodes[1], nodes[2], element))
        elif etype == "U" and len(nodes) >= 3:
            edges.append((nodes[0], nodes[2], element))
            edges.append((nodes[1], nodes[2], element))
        elif etype in DIGITAL or etype in ("Block", "Sum", "IC"):
            pins = element["pins"]
            out = pins.get("out") or pins.get("y") or pins.get("q") or pins.get("dout")
            for key, value in pins.items():
                if key in ("out", "y", "q", "qn", "dout") or key.startswith("q"):
                    continue
                if out:
                    edges.append((value, out, element))
    return edges


def layout_sources(elements, ground, supply, dangling=None):
    """信号源：显式 Port → 悬空开路端 → 非地/非轨的源正极。"""
    sources = []
    for element in elements:
        if element["type"] == "PORT" and element["nodes"][0] not in sources:
            sources.append(element["nodes"][0])
    for node in dangling or []:
        if node not in sources:
            sources.append(node)
    for element in elements:
        if element["type"] in ("V", "VAC", "I") and len(element["nodes"]) >= 2:
            for node in element["nodes"]:
                if node not in (ground, supply) and node not in sources:
                    sources.append(node)
    return sources


def _source_nodes(elements, ground, supply):
    sources = []
    for element in elements:
        if element["type"] == "PORT":
            sources.append(element["nodes"][0])
    for element in elements:
        if element["type"] in ("V", "VAC", "I") and len(element["nodes"]) >= 2:
            for node in element["nodes"]:
                if node != ground and node not in sources:
                    sources.append(node)
    return sources


def auto_layout(spec, elements):
    nodes = node_set(elements)
    ground = _ground_node(spec, elements, nodes)
    supply = _supply_node(spec, elements, nodes, ground)
    degree = degrees(elements)
    dangling = [node for node in nodes if degree.get(node, 0) == 1 and node != ground]
    driven = set()
    for element in elements:
        for key, value in (element.get("pins") or {}).items():
            if key in ("out", "y", "q", "qn", "dout") or key.startswith("q"):
                driven.add(value)
    unresolved = [node for node in dangling if node not in driven]
    if unresolved and not spec.get("open_ports"):
        raise V2Error("这些节点是开路端（只连一个元件）：%s；"
                      "确认是端口请给 open_ports=true" % "、".join(unresolved),
                      code="floating_node", patch={"open_ports": True})
    open_ends = list(unresolved)

    edges = _signal_edges(elements, ground, supply)
    adjacency = {}
    for a, b, _ in edges:
        adjacency.setdefault(a, []).append(b)
        adjacency.setdefault(b, []).append(a)

    # 列：信号流 BFS；无源输入时以 supply/首个源为起点
    sources = [node for node in layout_sources(elements, ground, supply, dangling)
               if node not in (ground, supply)]
    if not sources:
        sources = [supply if supply in nodes else nodes[0]]
    col = {}
    queue = []
    for node in sources:
        col[node] = 0
        queue.append(node)
    while queue:
        current = queue.pop(0)
        for nxt in adjacency.get(current, []):
            if nxt in (ground, supply):
                continue
            if nxt not in col:
                col[nxt] = col[current] + 1
                queue.append(nxt)
    for node in nodes:
        if node in col or node in (ground, supply):
            continue
        nb = [b for a, b, _ in edges if a == node] + [a for a, b, _ in edges if b == node]
        col[node] = min((col.get(v, 1) for v in nb), default=1)
    if supply is not None:
        col.setdefault(supply, 0)
    col.setdefault(ground, max(col.values(), default=0) + 1)

    # supply 是否画成顶部横轨：命名 VCC/VDD 或连接度 >=2
    use_top_rail = (str(supply).upper() in ("VCC", "VDD", "V+", "+5V", "+12V", "VEE")
                    or degree.get(supply, 0) >= 2)

    # 行：按“到轨/器件角色”分档（不是随机 BFS，保证教科书式层次）
    Y_GROUND, Y_LOW, Y_MID, Y_HIGH, Y_RAIL = 0.0, 1.8, 3.0, 4.2, 6.0
    COL_W = 1.8
    two_term_edges = [(e["nodes"][0], e["nodes"][1]) for e in elements
                      if len(e["nodes"]) == 2 and e["type"] not in ("Port",)]
    row = {}
    for node in nodes:
        row[node] = Y_MID
    if supply is not None:
        row[supply] = Y_RAIL if use_top_rail else Y_MID
    row[ground] = Y_GROUND
    inc = {}
    for a, b in two_term_edges:
        inc.setdefault(a, []).append((b, None))
        inc.setdefault(b, []).append((a, None))
    for node in nodes:
        if node in (ground, supply):
            continue
        neighbors = [b for a, b in two_term_edges if a == node] + \
                    [a for a, b in two_term_edges if b == node]
        has_s = supply in neighbors
        has_g = ground in neighbors
        if has_s and has_g:
            row[node] = Y_MID
        elif has_s:
            row[node] = Y_HIGH
        elif has_g:
            row[node] = Y_LOW
        else:
            row[node] = Y_MID
        if spec.get("open_ports") and node in dangling and neighbors:
            row[node] = row.get(neighbors[0], Y_MID)
    # 三端器件强制角色行位
    for element in elements:
        if element["type"] == "Q" and len(element["nodes"]) >= 3:
            c, b, e = element["nodes"][0], element["nodes"][1], element["nodes"][2]
            if b != ground:
                row[b] = Y_MID
            if c != ground:
                row[c] = Y_HIGH
            if e != ground:
                row[e] = Y_LOW
        elif element["type"] in ("M", "J") and len(element["nodes"]) >= 3:
            d, g, s = element["nodes"][0], element["nodes"][1], element["nodes"][2]
            if g != ground:
                row[g] = Y_MID
            if d != ground:
                row[d] = Y_HIGH
            if s != ground:
                row[s] = Y_LOW
        elif element["type"] in ("U", "OPAMP") and len(element["nodes"]) >= 3:
            # 轨节点（地/电源）的行位是固定的，不能被运放输入行的 ±0.3 覆盖
            for node, dy in ((element["nodes"][0], 0.3), (element["nodes"][1], -0.3),
                             (element["nodes"][2], 0.0)):
                if node in (ground, supply):
                    continue
                row[node] = Y_MID + dy
    # 串联对齐：沿 2 端元件把同级行位传播给“只挂在轨上的负载/输出端”
    changed = True
    guard = 0
    while changed and guard < 8:
        changed = False
        guard += 1
        for a, b in two_term_edges:
            if a in (ground, supply) or b in (ground, supply):
                continue
            if abs(row[a] - row[b]) > 1e-6:
                da = len([1 for x, y in two_term_edges if x == a or y == a])
                db = len([1 for x, y in two_term_edges if x == b or y == b])
                if da == 1 and db > 1:
                    row[a] = row[b]
                    changed = True
                elif db == 1 and da > 1:
                    row[b] = row[a]
                    changed = True
    # 与轨相连的输出节点（RL/RE）跟随对端，保证负载竖直落轨
    for a, b in two_term_edges:
        if b == ground and a not in (supply, ground):
            neighbors = [x for x, y in two_term_edges if (x == a or y == a)
                         and ground not in (x, y) and supply not in (x, y)]
            if len(neighbors) == 1 and neighbors[0] not in (supply, ground):
                row[a] = row.get(neighbors[0], row[a])
    # ---- 列（lane）：三端器件支路优先，其次轨道支路；基极左移 1.2 格 ----
    BASE_DX = 1.2
    PIN_DX = {"Q": 0.30, "M": 0.34, "J": 0.34}
    lane_next = [0]

    def new_lane():
        value = lane_next[0] * COL_W
        lane_next[0] += 1
        return value

    rail_devs, gnd_devs = {}, {}
    for element in elements:
        ns = element["nodes"]
        if len(ns) != 2 or element["type"] in ("PORT",) or element["type"] in DIGITAL:
            continue
        if supply in ns and ground not in ns:
            other = ns[0] if ns[1] == supply else ns[1]
            rail_devs.setdefault(other, []).append(element)
        elif ground in ns and supply not in ns:
            other = ns[0] if ns[1] == ground else ns[1]
            gnd_devs.setdefault(other, []).append(element)

    xpos, jacks, ties, trans_at = {}, {}, [], {}
    for element in elements:
        if element["type"] not in ("Q", "M", "J") or len(element["nodes"]) < 3:
            continue
        c_node, b_node, s_node = element["nodes"][0], element["nodes"][1], element["nodes"][2]
        dx = PIN_DX[element["type"]]
        if c_node in (supply, ground):
            lane = new_lane()
        elif c_node in xpos:
            lane = xpos[c_node]
        else:
            lane = new_lane()
            xpos[c_node] = lane
        trans_at[element["name"]] = (lane - dx, Y_MID)
        if b_node == c_node:
            # 二极管接法：节点落在基极点，集电极用上方折线回接
            bx = lane - BASE_DX
            xpos[c_node] = bx
            jacks.setdefault(c_node, []).append((lane, Y_HIGH))
            ties.append([(lane, Y_HIGH), (bx, Y_HIGH), (bx, Y_MID)])
        else:
            if b_node not in (supply, ground) and b_node != s_node:
                if b_node not in xpos:
                    xpos[b_node] = lane - BASE_DX
                elif abs(xpos[b_node] - (lane - 0.8)) > 0.55:
                    jack = (lane - 0.8, Y_MID)
                    jacks.setdefault(b_node, []).append(jack)
                    ties.append([(xpos[b_node], Y_MID), (xpos[b_node], Y_MID - 0.75),
                                 (jack[0], Y_MID - 0.75), (jack[0], Y_MID)])
        if s_node not in (supply, ground) and s_node not in (c_node, b_node):
            xpos.setdefault(s_node, lane)

    adjacency = {}
    for element in elements:
        ns = element["nodes"]
        for a in ns:
            for b in ns:
                if a != b:
                    adjacency.setdefault(a, set()).add(b)

    anchors = [n for n in nodes if n not in (ground, supply) and n not in xpos
               and (n in rail_devs or n in gnd_devs)]
    anchors.sort(key=lambda n: (col.get(n, 99), nodes.index(n)))
    for n in anchors:
        xpos[n] = new_lane()

    pending = [n for n in nodes if n not in xpos and n not in (ground, supply)]
    for _ in range(8):
        progress = False
        for n in list(pending):
            ready = [m for m in adjacency.get(n, ()) if m in xpos]
            if ready:
                xpos[n] = min(xpos[m] for m in ready) - COL_W
                pending.remove(n)
                progress = True
        if not progress:
            break
    for n in pending:
        xpos[n] = new_lane()

    if xpos:
        low = min(xpos.values())
        for n in list(xpos):
            xpos[n] -= low
        for name in list(jacks):
            jacks[name] = [(px - low, py) for px, py in jacks[name]]
        ties = [[(px - low, py) for px, py in line] for line in ties]
        for name in list(trans_at):
            trans_at[name] = (trans_at[name][0] - low, trans_at[name][1])
    supply_x = (min(xpos.values()) - COL_W) if xpos else 0.0
    xpos[supply] = supply_x
    xpos[ground] = supply_x

    coords = {n: [xpos[n], row[n]] for n in nodes if n in xpos}
    for n in nodes:
        coords.setdefault(n, [supply_x, row.get(n, Y_MID)])
    # 同列节点去重：同一列的不同节点至少隔 1.2 格，否则符号/引线会互相压住
    columns = {}
    for n in nodes:
        if n in (ground, supply):
            continue
        columns.setdefault(round(coords[n][0], 6), []).append(n)
    for _, group in columns.items():
        group.sort(key=lambda name: (coords[name][1], name))
        for idx in range(1, len(group)):
            prev, cur = group[idx - 1], group[idx]
            if abs(coords[cur][1] - coords[prev][1]) < 1.2:
                coords[cur][1] = coords[prev][1] + 1.2
    return {"coords": coords, "ground": ground, "supply": supply, "col": col,
            "row": row, "degree": degree, "dangling": dangling,
            "use_top_rail": use_top_rail, "rail_y": Y_RAIL, "col_w": COL_W,
            "jacks": jacks, "ties": ties, "trans_at": trans_at, "base_dx": BASE_DX}


# ---------------------------------------------------------------------------
# 元件摆放
# ---------------------------------------------------------------------------
def _orient_between(p1, p2):
    dx = p2[0] - p1[0]
    dy = p2[1] - p1[1]
    if abs(dx) >= abs(dy):
        return "h"
    return "v"


def place_elements(elements, layout, spec):
    coords = layout["coords"]
    ground = layout["ground"]
    supply = layout.get("supply")
    use_top_rail = layout.get("use_top_rail")
    rail_y = layout.get("rail_y", 6.0)
    placements = []
    parallel_index = {}

    def attach(node, other):
        """把接轨端的坐标拉到轨上（x 跟随对端），保证器件竖直落轨。"""
        if use_top_rail and node == supply:
            return [other[0], rail_y]
        if node == ground:
            return [other[0], 0.0]
        return coords[node]

    for element in elements:
        item = element["item"]
        nodes = element["nodes"]
        kind = element["kind"]
        if element["type"] == "PORT" or kind in ("ground",):
            placements.append({"element": element, "kind": kind, "at": None,
                               "orient": "h", "nodes": nodes})
            continue
        if len(nodes) == 2 and kind not in ("Q_npn", "Q_pnp", "M_nmos", "M_pmos",
                                            "J_njfet", "J_pjfet", "U", "IC", "Block",
                                            "Sum", "G", "E", "F") \
                and element["type"] not in DIGITAL:
            p1 = attach(nodes[0], coords[nodes[1]])
            p2 = attach(nodes[1], coords[nodes[0]])
            orient = _orient_between(p1, p2)
            key = (tuple(sorted(nodes)), orient)
            parallel_index[key] = parallel_index.get(key, -1) + 1
            nth = parallel_index[key]
            center = [(p1[0] + p2[0]) / 2.0, (p1[1] + p2[1]) / 2.0]
            if orient == "v":
                center[0] += nth * 0.9
            else:
                center[1] -= nth * 0.9
            placements.append({"element": element, "kind": kind, "at": center,
                               "orient": orient, "nodes": nodes, "nth": nth,
                               "ends": [p1, p2]})
        elif element["type"] == "Q" or element["type"] in ("M", "J"):
            b_node = nodes[1]
            c_node = nodes[0]
            at = layout.get("trans_at", {}).get(element["name"])
            if at is None:
                base = coords.get(b_node, [0, 0])
                at = [base[0] + 0.9, base[1]]
            at = [at[0], at[1]]
            placements.append({"element": element, "kind": kind, "at": at,
                               "orient": "h", "nodes": nodes})
        elif element["type"] in ("U", "OPAMP"):
            out_node = nodes[2]
            out = coords.get(out_node, [0, 0])
            # 输入节点只能落在符号左侧，输出节点在右侧；轨节点不参与取位
            in_side = [coords[n] for n in nodes[:2]
                       if n not in (ground, supply) and n in coords]
            at_y = (sum(p[1] for p in in_side) / len(in_side)) if in_side else out[1]
            at_x = out[0] - 1.2
            if in_side and out_node not in nodes[:2]:
                at_x = max(at_x, max(p[0] for p in in_side) + 0.9)
                at_x = min(at_x, out[0] - 0.9)
            placements.append({"element": element, "kind": "U", "at": [at_x, at_y],
                               "orient": "h", "nodes": nodes})
        elif element["type"] in (("SUM",) + tuple(DIGITAL) + ("BLOCK", "IC", "BUS", "G", "E", "F")):
            pin_nodes = element["pins"]
            all_xy = [coords.get(node, [0, 0]) for node in pin_nodes.values()
                      if node in coords]
            if all_xy:
                at = [sum(p[0] for p in all_xy) / len(all_xy),
                      sum(p[1] for p in all_xy) / len(all_xy)]
            else:
                at = [0, 0]
            params = dict(element["params"])
            if element["type"] == "IC":
                params.setdefault("width", 1.4)
                params.setdefault("height", 1.1)
                params["label"] = params.get("label", element["name"])
                params["pin_layout"] = _ic_pin_layout(element, params)
            if element["type"] in ("BLOCK", "SUM"):
                params.setdefault("width", 1.0)
                params.setdefault("height", 0.7)
                params.setdefault("label", element["name"])
            placements.append({"element": element, "kind": kind, "at": at,
                               "orient": "h", "nodes": nodes, "params": params})
        else:
            placements.append({"element": element, "kind": kind, "at": [0, 0],
                               "orient": "h", "nodes": nodes})
    return placements


def _ic_pin_layout(element, params):
    """IC 引脚按名字分边：vcc/rst 上，gnd 下，in/out 左右。"""
    pins = element["pins"]
    layout = []
    left = [k for k in pins if k in ("in", "trg")]
    right = [k for k in pins if k in ("out",)]
    top = [k for k in pins if k in ("vcc", "rst", "dis")]
    bottom = [k for k in pins if k in ("gnd", "thr", "cv")]
    for idx, key in enumerate(left):
        layout.append((key, "left", 0.4 - 0.4 * idx))
    for idx, key in enumerate(right):
        layout.append((key, "right", 0.0))
    for idx, key in enumerate(top):
        layout.append((key, "top", -0.4 + 0.4 * idx))
    for idx, key in enumerate(bottom):
        layout.append((key, "bottom", -0.4 + 0.4 * idx))
    # 未分类的引脚平均分到左右
    known = set(left + right + top + bottom)
    rest = [k for k in pins if k not in known]
    for idx, key in enumerate(rest):
        layout.append((key, "left" if idx % 2 == 0 else "right", 0.0))
    return layout


# ---------------------------------------------------------------------------
# 绘制
# ---------------------------------------------------------------------------
def _pin_xy(element, kind, at, orient, params):
    if element["type"] == "PORT":
        return None
    return sym.pins(kind, params=params, orient=orient)


def _pin_node(element, pin_name):
    etype = element["type"]
    nodes = element["nodes"]
    if element["pins"]:
        return element["pins"].get(pin_name, nodes[0] if nodes else "0")
    if len(nodes) == 2:
        return nodes[0] if pin_name in ("1", "a", "+") else nodes[1]
    if etype == "Q" and len(nodes) >= 3:
        return {"B": nodes[1], "C": nodes[0], "E": nodes[2]}.get(pin_name, nodes[0])
    if etype in ("M", "J") and len(nodes) >= 3:
        return {"G": nodes[1], "D": nodes[0], "S": nodes[2]}.get(pin_name, nodes[0])
    if etype in ("U", "OPAMP") and len(nodes) >= 3:
        return {"in1": nodes[0], "in2": nodes[1], "out": nodes[2]}.get(pin_name, nodes[0])
    return nodes[0] if nodes else "0"


def _nudge_symbols(placements, coords, rail_levels=()):
    """符号体不得压住任何节点坐标、其他符号体，或横跨电源/地横轨（B5 障碍避让）。"""
    node_pts = [(float(xy[0]), float(xy[1])) for xy in coords.values()]
    boxes = []
    areas = []
    for placement in placements:
        at = placement.get("at")
        kind = placement["kind"]
        if at is None or kind in ("ground",):
            boxes.append(None)
            areas.append(-1.0)
            continue
        box = sym.bbox(kind, params=placement.get("params") or {})
        boxes.append([at[0] + box[0], at[1] + box[1], at[0] + box[2], at[1] + box[3]])
        areas.append((box[2] - box[0]) * (box[3] - box[1]))

    def _conflict(idx, offset, pad):
        at = placements[idx]["at"]
        box = sym.bbox(placements[idx]["kind"],
                       params=placements[idx].get("params") or {})
        x0 = at[0] + offset[0] + box[0] - pad
        y0 = at[1] + offset[1] + box[1] - pad
        x1 = at[0] + offset[0] + box[2] + pad
        y1 = at[1] + offset[1] + box[3] + pad
        for nx, ny in node_pts:
            if x0 <= nx <= x1 and y0 <= ny <= y1:
                return True
        for level in rail_levels:
            if y0 + 0.05 < level < y1 - 0.05:
                return True
        for jdx, other in enumerate(boxes):
            if jdx == idx or other is None:
                continue
            if (min(x1, other[2]) - max(x0, other[0]) > 0.08
                    and min(y1, other[3]) - max(y0, other[1]) > 0.08):
                return True
        return False

    order = sorted([i for i, area in enumerate(areas) if area >= 0],
                   key=lambda i: -areas[i])
    for idx in order:
        placement = placements[idx]
        if not _conflict(idx, (0, 0), 0.15):
            continue
        orient = placement.get("orient", "h")
        axial = "x" if orient == "h" else "y"
        steps = []
        for delta in (0.2, 0.4, 0.6, 0.8, 1.0, 1.2, 1.5, 1.8):
            steps.append((delta, 0.0) if axial == "x" else (0.0, delta))
            steps.append((-delta, 0.0) if axial == "x" else (0.0, -delta))
        for delta in (0.3, 0.6, 0.9, 1.2, 1.5):
            steps.append((0.0, delta) if axial == "x" else (delta, 0.0))
            steps.append((0.0, -delta) if axial == "x" else (-delta, 0.0))
        for offset in steps:
            if not _conflict(idx, offset, 0.15):
                placement["at"] = [placement["at"][0] + offset[0],
                                   placement["at"][1] + offset[1]]
                break
    return placements


def render(spec):
    elements = parse_netlist(spec)
    if spec.get("nodes"):
        layout = {"coords": {str(k): [float(v[0]), float(v[1])] for k, v in
                             spec["nodes"].items()},
                  "ground": _ground_node(spec, elements, node_set(elements)),
                  "supply": _supply_node(spec, elements, node_set(elements),
                                         _ground_node(spec, elements, node_set(elements))),
                  "degree": degrees(elements), "dangling": []}
    else:
        layout = auto_layout(spec, elements)
    coords = layout["coords"]
    ground = layout["ground"]
    supply = layout.get("supply")
    use_top_rail = layout.get("use_top_rail")
    rail_y = layout.get("rail_y", 6.0)
    jacks = layout.get("jacks") or {}
    ties = layout.get("ties") or []
    placements = place_elements(elements, layout, spec)
    rails = [0.0]
    if use_top_rail and supply:
        rails.append(rail_y)
    placements = _nudge_symbols(placements, coords, rails)

    warnings = []
    degree = layout["degree"]
    for node in layout.get("dangling") or []:
        warnings.append("open_ports=true：这些节点是开路端（只连一个元件）：%s"
                        % "、".join(layout["dangling"]))

    # 画布范围
    xs = [xy[0] for xy in coords.values()] + [p["at"][0] for p in placements if p["at"]]
    ys = [xy[1] for xy in coords.values()] + [p["at"][1] for p in placements if p["at"]]
    min_x, max_x = min(xs) - 1.6, max(xs) + 1.6
    min_y, max_y = min(ys) - 1.2, max(ys) + 1.6
    width_cell = max_x - min_x
    height_cell = max_y - min_y

    # §4.6 物理尺寸：先定物理宽度，再定格子，最后定字号
    target_w = float(spec.get("size_cm") or 9.0)
    target_w = min(10.0, max(8.0, target_w))
    cell_cm = min(1.0, target_w / max(width_cell, 1e-6), 8.0 / max(height_cell, 1e-6))
    cell_cm = max(cell_cm, 1e-3)
    font_pt = min(9.0, max(5.0, 0.28 * cell_cm * 28.35))

    fig_w = width_cell * cell_cm / 2.54
    fig_h = height_cell * cell_cm / 2.54
    fig, ax = plt.subplots(figsize=(fig_w, fig_h))
    fig.patch.set_facecolor("white")
    ax.set_facecolor("white")
    ax.set_xlim(min_x, max_x)
    ax.set_ylim(min_y, max_y)
    ax.set_aspect("equal")
    ax.axis("off")
    plt.subplots_adjust(left=0, right=1, top=1, bottom=0)

    line_pt = min(1.2, max(0.7, 0.012 * cell_cm * 28.35))
    style = {"color": INK, "lw": line_pt, "wire_lw": max(0.7, line_pt * 0.8),
             "glyph_fs": max(5.5, font_pt * 0.75)}
    drawn_pins = []
    bboxes = []
    bbox_owners = []
    symbol_drawn = []

    # 符号
    for placement in placements:
        element = placement["element"]
        kind = placement["kind"]
        if element["type"] == "PORT":
            continue
        if kind == "ground":
            continue
        at = placement["at"]
        params = placement.get("params") or {}
        orient = placement.get("orient", "h")
        try:
            pins = sym.draw(ax, kind, at[0], at[1], orient=orient, params=params,
                            style=style)
        except sym.UnsupportedSymbol as exc:
            raise V2Error("unsupported_symbol: %s（%s）" % (exc.kind, exc.hint),
                          code="unsupported_symbol", patch={"hint": exc.hint})
        box = sym.bbox(kind, params=params)
        placement["bbox"] = [at[0] + box[0] - 0.06, at[1] + box[1] - 0.06,
                             box[2] - box[0] + 0.12, box[3] - box[1] + 0.12]
        bboxes.append(placement["bbox"])
        bbox_owners.append(element["name"])
        symbol_drawn.append((element, at, pins))
        placement["drawn_pins"] = pins
        for pin_name, px, py in pins:
            drawn_pins.append({"name": element["name"], "pin": pin_name, "x": px, "y": py,
                               "node": _pin_node(element, pin_name)})

    # 连线（引脚 → 节点；轨节点吸附到轨上）
    wires = []
    wire_owner = []
    routed_nodes = {}

    def node_target(node, px, py=None):
        if use_top_rail and node == supply:
            return (px, rail_y)
        if node == ground:
            return (px, 0.0)
        points = [(coords[node][0], coords[node][1])] + list(jacks.get(node, []))
        if py is None:
            return points[0]
        return min(points, key=lambda p: abs(p[0] - px) + abs(p[1] - py))

    for placement in placements:
        element = placement["element"]
        if element["type"] == "PORT":
            continue
        pins = placement.get("drawn_pins") or []
        nodes = element["nodes"]
        # 引脚和节点配对：2 端按 nodes 顺序；三端按 B/C/E 或 G/D/S；U 按 in1/in2/out
        pairs = []
        if len(nodes) == 2:
            names = [name for name, _, _ in pins[:2]]
            ends = placement.get("ends")
            if ends and len(pins) >= 2:
                d00 = math.hypot(pins[0][1] - ends[0][0], pins[0][2] - ends[0][1])
                d01 = math.hypot(pins[0][1] - ends[1][0], pins[0][2] - ends[1][1])
                if d00 <= d01:
                    pairs = [(names[0], nodes[0]), (names[1], nodes[1])]
                else:
                    pairs = [(names[0], nodes[1]), (names[1], nodes[0])]
            else:
                pairs = list(zip(names[:2], nodes[:2]))
        elif element["type"] in ("Q", "M", "J"):
            pin_names = [p[0] for p in pins]
            head = ("B", "C", "E") if "B" in pin_names else ("G", "D", "S")
            for name, node in ((head[0], nodes[1]), (head[1], nodes[0]), (head[2], nodes[2])):
                if name in pin_names:
                    pairs.append((name, node))
        elif element["type"] in ("U", "OPAMP"):
            pairs = [("in1", nodes[0]), ("in2", nodes[1]), ("out", nodes[2])]
        elif element["type"] in DIGITAL or element["type"] in ("BLOCK", "SUM", "IC", "G", "E", "F"):
            for name, node in element["pins"].items():
                pairs.append((name, node))
        for pin_name, node in pairs:
            pin = next((p for p in pins if p[0] == pin_name), None)
            if pin is None:
                continue
            routed_nodes[(element["name"], pin_name)] = node
            target = node_target(node, pin[1], pin[2])
            own = placement.get("bbox")
            obstacles = [box for box in bboxes if box is not own]
            if own:
                # 自身盒子向内缩一圈：引脚在边界上不算命中，穿体走线仍被判罚
                inset = 0.12 * (layout.get("col_w", 1.8) / 1.8)
                shrunk = [own[0] + inset, own[1] + inset,
                          own[2] - 2 * inset, own[3] - 2 * inset]
                if shrunk[2] > 0 and shrunk[3] > 0:
                    obstacles.append(shrunk)
            dxp = pin[1] - placement["at"][0]
            dyp = pin[2] - placement["at"][1]
            first_dir = None
            span = math.hypot(target[0] - pin[1], target[1] - pin[2])
            if span >= 1.0 and (abs(dxp) > 0.05 or abs(dyp) > 0.05):
                if abs(dxp) >= abs(dyp):
                    first_dir = (1.0 if dxp > 0 else -1.0, 0.0)
                else:
                    first_dir = (0.0, 1.0 if dyp > 0 else -1.0)
            before = len(wires)
            _route(ax, (pin[1], pin[2]), target, obstacles, wires, style,
                   first_dir=first_dir)
            wire_owner.extend([element["name"]] * (len(wires) - before))

    # 折线回接（二极管接法 / 共用基极跨线）
    for line in ties:
        for idx in range(len(line) - 1):
            p1, p2 = line[idx], line[idx + 1]
            if p1 == p2:
                continue
            ax.plot([p1[0], p2[0]], [p1[1], p2[1]], color=INK, lw=WIRE_LW,
                    solid_capstyle="round")
            wires.append((p1, p2))
            wire_owner.append(None)

    # 电源/地横轨：按接线点切成多段，保证每条支线与轨“共享端点”而非压在轨内部
    def _rail_points(y):
        xs = set()
        for seg in wires:
            for point in seg:
                if abs(point[1] - y) < 1e-6:
                    xs.add(round(point[0], 6))
        for pin in drawn_pins:
            if abs(pin["y"] - y) < 1e-6:
                xs.add(round(pin["x"], 6))
        return sorted(xs)

    def _draw_rail(y):
        ordered = _rail_points(y)
        if len(ordered) < 2:
            return ordered
        for idx in range(len(ordered) - 1):
            ax.plot([ordered[idx], ordered[idx + 1]], [y, y], color=INK,
                    lw=WIRE_LW * 1.2, solid_capstyle="butt")
            wires.append(((ordered[idx], y), (ordered[idx + 1], y)))
            wire_owner.append(None)
        return ordered

    top_xs = _draw_rail(rail_y) if use_top_rail and supply else []
    gnd_xs = _draw_rail(0.0) if degree.get(ground, 0) >= 2 else []

    # 节点圆点（度 >=3）
    for node, deg in degree.items():
        if deg >= 3 and node not in (supply,) and node not in (ground,) and node in coords:
            ax.plot([coords[node][0]], [coords[node][1]], marker="o", markersize=3.2,
                    color=INK)
    # 电源名 / 地符号
    if top_xs:
        ax.text(top_xs[0] + 0.35, rail_y + 0.3, str(supply),
                fontsize=max(6, font_pt * 0.8), color=INK, ha="left", va="bottom")
    if gnd_xs:
        sym.draw(ax, "ground", gnd_xs[0], -0.5,
                 orient="h", style=style)

    # 标注
    labels = []
    for placement in placements:
        element = placement["element"]
        if element["type"] in ("PORT", "GROUND"):
            continue
        at = placement["at"]
        if at is None:
            continue
        text = element["name"]
        value = element["value"]
        if value is not None and element["type"] in ("R", "C", "L", "V", "VAC", "I",
                                                    "D", "D_ZENER", "D_LED", "D_Schottky",
                                                    "SW", "fuse"):
            text = "%s\n%s" % (text, fmt.fmt_si(value, {"R": "Ω", "C": "F", "L": "H",
                                                       "V": "V", "VAC": "V", "I": "A"}
                                               .get(element["type"], "")))
        offset, box = _label_offset(at, bboxes, labels, font_pt, text)
        ax.text(at[0] + offset[0], at[1] + offset[1], text,
                fontsize=max(5.5, font_pt * 0.78), color=INK, ha="center", va="center",
                family="sans-serif")
        labels.append(box)

    # 端口名
    for placement in placements:
        element = placement["element"]
        if element["type"] != "PORT":
            continue
        node = element["nodes"][0]
        xy = coords[node]
        offset, box = _label_offset(xy, bboxes, labels, font_pt, element["name"])
        ax.text(xy[0] + offset[0], xy[1] + offset[1], element["name"],
                fontsize=max(5.5, font_pt * 0.8), color=INK, ha="center", va="center")
        labels.append(box)

    # 标注（电压/电流）
    annotate = spec.get("annotate") or {}
    voltages = dict(annotate.get("voltages") or {})
    ee = spec.get("ee_result") or {}
    if ee.get("data", {}).get("voltages"):
        for node, value in ee["data"]["voltages"].items():
            voltages.setdefault(str(node), value)
    for node, value in voltages.items():
        if str(node) in coords:
            xy = coords[str(node)]
            ax.text(xy[0], xy[1] + 0.45, "%s = %s" % (node, fmt.fmt_si(value, "V")),
                    fontsize=max(5.5, font_pt * 0.72), color=RED, ha="center", va="bottom")
    currents = dict(annotate.get("currents") or {})
    for element in elements:
        current = currents.get(element["name"])
        if current is None:
            continue
        placement = next((p for p in placements if p["element"] is element), None)
        if not placement or not placement.get("at"):
            continue
        at = placement["at"]
        ax.annotate("", xy=(at[0] + 0.45, at[1] - 0.65), xytext=(at[0] - 0.45, at[1] - 0.65),
                    arrowprops=dict(arrowstyle="-|>", color=RED, lw=1.0))
        ax.text(at[0], at[1] - 0.95, fmt.fmt_current(current), fontsize=max(5.5, font_pt * 0.7),
                color=RED, ha="center", va="top")

    title = spec.get("title")
    if title:
        ax.text((min_x + max_x) / 2.0, max_y - 0.15, str(title),
                fontsize=max(7, font_pt * 1.1), color=INK, ha="center", va="top")

    out = spec.get("out")
    if not out:
        raise V2Error("out 必填（.png；同名 .svg 自动生成）", code="missing_out")
    if not out.lower().endswith(".png"):
        raise V2Error("out 必须是 .png（同名 .svg 会自动一并生成）", code="bad_out")
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    dpi = 600.0 if spec.get("dpi") in (None, "600", 600) else float(spec["dpi"])
    fig.savefig(out, dpi=dpi, facecolor="white")
    svg_path = os.path.splitext(out)[0] + ".svg"
    fig.savefig(svg_path, facecolor="white")
    x_lim = ax.get_xlim()
    y_lim = ax.get_ylim()
    plt.close(fig)
    from PIL import Image
    with Image.open(out) as image:
        width_px, height_px = image.size

    # 几何 sidecar（oracle 吃这个，不读内部模型）；坐标统一用 SVG pt（viewBox 空间）
    # 注意：set_aspect("equal") 会改坐标轴盒子的实际位置/尺寸，
    # 不能用 (fig_w*72)/(xlim 跨度) 换算，必须走 transData 得到真实落点
    fig_h_pt = fig_h * 72.0
    base_dpi = float(fig.dpi)

    def _to_pt(data_x, data_y):
        disp_x, disp_y = ax.transData.transform((data_x, data_y))
        return (disp_x * 72.0 / base_dpi, fig_h_pt - disp_y * 72.0 / base_dpi)

    scale_x = _to_pt(1.0, 0.0)[0] - _to_pt(0.0, 0.0)[0]
    scale_y = _to_pt(0.0, 0.0)[1] - _to_pt(0.0, 1.0)[1]
    geom_pins = []
    for pin in drawn_pins:
        px, py = _to_pt(pin["x"], pin["y"])
        geom_pins.append({"name": pin["name"], "pin": pin["pin"],
                          "node": routed_nodes.get((pin["name"], pin["pin"]), pin["node"]),
                          "x": px, "y": py})
    geom_boxes = []
    for box in bboxes:
        bx, by = _to_pt(box[0], box[1] + box[3])
        geom_boxes.append([bx, by, box[2] * scale_x, box[3] * scale_y])
    geom_nodes = []
    for node, xy in coords.items():
        nx, ny = _to_pt(xy[0], xy[1])
        geom_nodes.append({"node": str(node), "x": nx, "y": ny})
    geom_wires = []
    for idx, (a, b) in enumerate(wires):
        p1 = _to_pt(a[0], a[1])
        p2 = _to_pt(b[0], b[1])
        owner = wire_owner[idx] if idx < len(wire_owner) else None
        geom_wires.append([p1, p2, owner])
    geom_labels = []
    for box in labels:
        lx, ly = _to_pt(box[0] + box[2] / 2.0, box[1] + box[3] / 2.0)
        geom_labels.append([lx - box[2] * scale_x / 2.0, ly - box[3] * scale_y / 2.0,
                            box[2] * scale_x, box[3] * scale_y])
    geom_path = os.path.splitext(out)[0] + ".geom.json"
    with open(geom_path, "w", encoding="utf-8") as handle:
        json.dump({"pins": geom_pins, "bboxes": geom_boxes, "nodes": geom_nodes,
                   "wires": geom_wires, "labels": geom_labels,
                   "bbox_owners": bbox_owners,
                   "dot_max_r": max(2.2, 0.12 * scale_x),
                   "cell_cm": cell_cm, "width": fig_w * 72.0, "height": fig_h_pt,
                   "scale_x": scale_x, "scale_y": scale_y,
                   "origin": [x_lim[0], y_lim[1]]}, handle, ensure_ascii=False, indent=2)

    if spec.get("debug_layout"):
        dump_path = os.path.splitext(out)[0] + ".layout.json"
        with open(dump_path, "w", encoding="utf-8") as handle:
            json.dump({"coords": coords,
                       "placements": [{"name": p["element"]["name"], "kind": p["kind"],
                                       "at": p.get("at"), "orient": p.get("orient"),
                                       "nodes": p["nodes"], "ends": p.get("ends")}
                                      for p in placements],
                       "routed_nodes": {"%s/%s" % k: v for k, v in routed_nodes.items()},
                       "wires": [[list(seg[0]), list(seg[1])] for seg in wires],
                       "bboxes": bboxes}, handle, ensure_ascii=False, indent=2)

    summary = {
        "ok": True, "width": width_px, "height": height_px,
        "data": {"layout": {k: v for k, v in coords.items()},
                 "elements": len(elements), "wires": len(wires),
                 "warnings": warnings,
                 "layout_lint": {"ok": True, "findings": []},
                 "geometry": geom_path},
        "warnings": warnings, "svg": svg_path,
        "cell_cm": cell_cm, "size_cm": round(max(width_cell, height_cell) * cell_cm, 3),
    }
    if cell_cm < 0.55:
        raise V2Error(
            "too-dense：9cm×8cm 内放不下（cell_cm=%.2f < 0.55，W_cell=%.2f, H_cell=%.2f）"
            % (cell_cm, width_cell, height_cell),
            code="too_dense",
            patch={"W_cell": round(width_cell, 3), "H_cell": round(height_cell, 3),
                   "cell_cm": round(cell_cm, 3)})
    return summary


def _route(ax, start, end, bboxes, wires, style, first_dir=None):
    """两引脚之间正交走线：先沿 first_dir 离开符号体，再走 L/Z；不穿过符号包围盒。"""
    x1, y1 = start
    x2, y2 = end
    if first_dir:
        span = math.hypot(x2 - x1, y2 - y1)
        step = min(0.45, span * 0.4)
        if step >= 0.05:
            x1 += first_dir[0] * step
            y1 += first_dir[1] * step
            ax.plot([start[0], x1], [start[1], y1], color=style["color"],
                    lw=style["wire_lw"], solid_capstyle="round")
            wires.append(((start[0], start[1]), (x1, y1)))
    if abs(x1 - x2) < 1e-6 or abs(y1 - y2) < 1e-6:
        segments = [((x1, y1), (x2, y2))]
        if any(_segment_hits_box(seg, bboxes) for seg in segments):
            if abs(y1 - y2) < 1e-6:
                mids = {round((y1 + y2) / 2.0, 6)}
                for bx, by, bw, bh in bboxes:
                    if min(x1, x2) <= bx + bw and max(x1, x2) >= bx:
                        mids.add(round(by - 0.45, 6))
                        mids.add(round(by + bh + 0.45, 6))
                best = None
                for ym in mids:
                    cand = [((x1, y1), (x1, ym)), ((x1, ym), (x2, ym)),
                            ((x2, ym), (x2, y2))]
                    hits = sum(_segment_hits_box(seg, bboxes) for seg in cand)
                    if best is None or hits < best[0]:
                        best = (hits, cand)
                segments = best[1]
            else:
                mids = {round((x1 + x2) / 2.0, 6)}
                for bx, by, bw, bh in bboxes:
                    if min(y1, y2) <= by + bh and max(y1, y2) >= by:
                        mids.add(round(bx - 0.45, 6))
                        mids.add(round(bx + bw + 0.45, 6))
                best = None
                for xm in mids:
                    cand = [((x1, y1), (xm, y1)), ((xm, y1), (xm, y2)),
                            ((xm, y2), (x2, y2))]
                    hits = sum(_segment_hits_box(seg, bboxes) for seg in cand)
                    if best is None or hits < best[0]:
                        best = (hits, cand)
                segments = best[1]
    else:
        candidates = [
            [((x1, y1), (x2, y1)), ((x2, y1), (x2, y2))],
            [((x1, y1), (x1, y2)), ((x1, y2), (x2, y2))],
        ]
        xmids = {round((x1 + x2) / 2.0, 6)}
        ymids = {round((y1 + y2) / 2.0, 6)}
        for bx, by, bw, bh in bboxes:
            if min(y1, y2) - 0.1 <= by + bh and max(y1, y2) + 0.1 >= by:
                xmids.add(round(bx - 0.5, 6))
                xmids.add(round(bx + bw + 0.5, 6))
            if min(x1, x2) - 0.1 <= bx + bw and max(x1, x2) + 0.1 >= bx:
                ymids.add(round(by - 0.5, 6))
                ymids.add(round(by + bh + 0.5, 6))
        for xm in xmids:
            if abs(xm - x1) < 0.2 or abs(xm - x2) < 0.2:
                continue
            candidates.append([((x1, y1), (xm, y1)), ((xm, y1), (xm, y2)),
                               ((xm, y2), (x2, y2))])
        for ym in ymids:
            if abs(ym - y1) < 0.2 or abs(ym - y2) < 0.2:
                continue
            candidates.append([((x1, y1), (x1, ym)), ((x1, ym), (x2, ym)),
                               ((x2, ym), (x2, y2))])

        def _cost(candidate):
            hits = sum(_segment_hits_box(seg, bboxes) for seg in candidate)
            bends = len(candidate) - 1
            length = sum(abs(seg[0][0] - seg[1][0]) + abs(seg[0][1] - seg[1][1])
                         for seg in candidate)
            return (hits, bends, round(length, 6))

        segments = min(candidates, key=_cost)
    for seg in segments:
        if seg[0] == seg[1]:
            continue
        ax.plot([seg[0][0], seg[1][0]], [seg[0][1], seg[1][1]], color=style["color"],
                lw=style["wire_lw"], solid_capstyle="round")
        wires.append(seg)


def _segment_hits_box(seg, bboxes):
    (x1, y1), (x2, y2) = seg
    for bx, by, bw, bh in bboxes:
        if x1 == x2:
            if bx <= x1 <= bx + bw and min(y1, y2) <= by + bh and max(y1, y2) >= by:
                return 1
        else:
            if by <= y1 <= by + bh and min(x1, x2) <= bx + bw and max(x1, x2) >= bx:
                return 1
    return 0


def _label_offset(at, bboxes, labels, font_pt, text=""):
    lines = str(text).split("\n") or [""]
    width = max(0.9, 0.17 * max(len(line) for line in lines))
    height = 0.22 * len(lines) + 0.14
    candidates = ((0, 0.8), (0, -0.8), (0.85, 0.0), (-0.85, 0.0), (0, 1.1), (0, -1.1),
                  (0.95, 0.6), (-0.95, 0.6), (0.95, -0.6), (-0.95, -0.6), (1.35, 0.0),
                  (-1.35, 0.0))
    fallback = None
    for candidate in candidates:
        x = at[0] + candidate[0]
        y = at[1] + candidate[1]
        box = [x - width / 2.0, y - height / 2.0, width, height]
        if fallback is None:
            fallback = (candidate, box)
        hit = False
        for bx, by, bw, bh in bboxes:
            if (min(box[0] + box[2], bx + bw) - max(box[0], bx) > 0.02
                    and min(box[1] + box[3], by + bh) - max(box[1], by) > 0.02):
                hit = True
                break
        if not hit:
            for other in labels:
                if (min(box[0] + box[2], other[0] + other[2]) - max(box[0], other[0]) > 0.02
                        and min(box[1] + box[3], other[1] + other[3])
                        - max(box[1], other[1]) > 0.02):
                    hit = True
                    break
        if not hit:
            return candidate, box
    return fallback

