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

# v1.7.1 B：matplotlib 延迟 import——只有 render()（mpl backend）才需要，
# circuitikz 通道（emit_tikz → compile_tikz）不走这个函数，
# 随包 3.12（无 matplotlib）必须能 import 此模块。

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
    # v1.7.6：FUSE/LAMP 此前映射到小写 "fuse"/"lamp"——注册表无此键，
    # grid 符号查询直接 KeyError；改绑注册表真实键名。
    "FUSE": "FUSE", "LAMP": "LAMP", "BRIDGE": "bridge",
    # v1.7.6 §3.5：TRANSFORMER 挪出 TWO_TERM（4 节点走块通道，见 DIGITAL 钩子）
    "L_VAR": "L_var", "D_VAR": "D_var", "D_PHOTO": "D_photo", "D_TVS": "D_tvs",
    "DIAC": "DIAC", "XTAL": "XTAL", "CRYSTAL": "XTAL",
    "RES_LC": "RES_LC", "JUMP": "JUMP", "SAW": "SAW", "VREF": "VREF",
    "FILTER": "FILTER", "TG": "TG",
}
THREE_TERM = {"Q", "M", "J"}
# v1.7.6 §3.5：多引脚块通道钩子。grid.classify() 在运行时读 v2.DIGITAL 决定
# "谁进块通道"（schematic_grid.py 本轮冻结），新块类统一并入本集合。
DIGITAL = {
    "AND", "OR", "NOT", "NAND", "NOR", "XOR", "XNOR", "BUFFER", "TRI", "SCHMITT",
    "DFF", "JKFF", "MUX", "COUNTER", "MEM",
    "H", "TRANSFORMER", "TRANSFORMER_RF", "R_ARRAY", "MIXER_RING", "HEADER",
    "DLATCH", "TFF", "RS", "DEC", "ENC", "HA", "FA", "SRG", "RAM",
}
PARTS = {"Block", "Sum", "IC", "Port", "Bus", "G", "E", "F"}
PARTS_BY_UPPER = {name.upper(): name for name in PARTS}
# v1.7.6 §3.5：半导体族复用 Q/M/U 的三端几何（grid 已验证的正交端子布局），
# 只换字形墨迹——kind 保留真实身份，emit 按 kind 画。
# 网表 type(大写) → (元素 type[grid 分发用], kind[注册表/emit 用])
_SEMI_FAMILY = {
    "SCR": ("Q", "SCR"), "TRIAC": ("Q", "TRIAC"), "IGBT": ("Q", "IGBT"),
    "Q_PHOTO": ("Q", "Q_photo"), "PHOTO_TRANSISTOR": ("Q", "Q_photo"),
    "M_NMOS_D": ("M", "M_nmos_d"), "M_PMOS_D": ("M", "M_pmos_d"),
    "DIFF": ("U", "Diff"), "CMP": ("U", "CMP"), "MULT": ("U", "MULT"),
}
_THREE_NODE_KINDS = {"Q_npn", "Q_pnp", "M_nmos", "M_pmos", "J_njfet", "J_pjfet",
                     "U", "SCR", "TRIAC", "IGBT", "Q_photo",
                     "M_nmos_d", "M_pmos_d", "Diff", "CMP", "MULT"}
# v1.7.6 §3.5：单节点标记类（电源轨/测试点/探针/NC）——v2 提取为 marker，
# 不进 grid；emit / mpl render 按 drawing["nodes"] 坐标落墨。
MARKER_KINDS = ("Rail", "TP", "Probe", "NC")
_MARKER_BY_UPPER = {k.upper(): k for k in MARKER_KINDS}
_TWO_TERM_BY_UPPER = {k.upper(): v for k, v in TWO_TERM.items()}
# v1.8.6：4/5 脚固定引脚块符号的输入侧→输出侧（只用于列排序与信号流）。
GLYPH_BLOCK_FLOW = {
    "OPTO": (("A", "K"), ("C", "E")),
    "OTA": (("inp", "inn", "iabc"), ("out",)),
    "HALL": (("vcc", "gnd"), ("out+", "out-")),
    "RELAY": (("coil+", "coil-"), ("com", "no", "nc")),
    "STEPPER": (("a", "a'"), ("b", "b'")),
}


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
    if etype in _TWO_TERM_BY_UPPER:
        # v1.7.6 大小写修复：解析层把 type 全大写（"R_POT"），而词表键是
        # 混合大小写（"R_pot"）——此前 R_pot/C_pol/L_core/D_schottky 等全部
        # 落 unsupported（探针实测）。大写键二次查表兜住。
        return _TWO_TERM_BY_UPPER[etype]
    if etype in _SEMI_FAMILY:
        return _SEMI_FAMILY[etype][1]
    if etype == "Q":
        return "Q_pnp" if _polarity(item) == "pnp" else "Q_npn"
    if etype == "M":
        return "M_pmos" if _polarity(item) == "pmos" else "M_nmos"
    if etype == "J":
        return "J_pjfet" if _polarity(item) == "pjfet" else "J_njfet"
    if etype in ("U", "OPAMP"):
        return "U"
    if etype in DIGITAL:
        return {"R_ARRAY": "R_array", "DLATCH": "DLatch", "TFF": "TFF"}.get(etype, etype)
    if etype in PARTS_BY_UPPER:
        return PARTS_BY_UPPER[etype]
    if etype in _MARKER_BY_UPPER:
        return _MARKER_BY_UPPER[etype]
    if etype in sym.P1_SLOTS:
        raise V2Error("unsupported_symbol: %s 在 P1 插槽（%s）" % (etype, sym.P1_SLOTS[etype]),
                      code="unsupported_symbol", patch={"hint": sym.P1_SLOTS[etype]})
    if etype in sym.REGISTRY:
        return etype
    if etype.title() in sym.REGISTRY or etype.capitalize() in sym.REGISTRY:
        # 注册表混合大小写键兜底（Block/Sum/Bus 等以任意大小写书写都能解析）
        return etype.title() if etype.title() in sym.REGISTRY else etype.capitalize()
    raise V2Error("unsupported_symbol: 未知元件类型 %r" % item.get("type"),
                  code="unsupported_symbol",
                  patch={"hint": "可选类型见 scripts/schematic_symbols.py 注册表"})


def _validate_port_names(spec, elements):
    """port_names 防呆（v1.7.1 C）：键必须是网表节点，疑似键值写反直接点出来。

    port_names 是 {节点: 端口名} 映射（如 {'5': 'Vin'}）；常错是把方向写反
    （{'Vin': '5'}）——此前只会落成"节点 Vin 无坐标"，用户没法对号；
    这里在进布局前就把可读指路给全。
    """
    port_names = spec.get("port_names")
    if port_names is None:
        return
    if not isinstance(port_names, dict):
        raise V2Error(
            "port_names 必须是 {节点: 端口名} 映射（如 {'5': 'Vin'}），收到 %r"
            % (port_names,), code="bad_port_names")
    nodes = node_set(elements)
    parts = []
    for key, value in port_names.items():
        if str(key) in nodes:
            continue
        message = "收到键 %r" % str(key)
        if str(value) in nodes:
            message += "（疑似键值写反？%r 是网表节点，应作为键）" % str(value)
        parts.append(message)
    if parts:
        raise V2Error(
            "port_names 的键必须是网表节点（如 {'5': 'Vin'}），%s" % "；".join(parts),
            code="bad_port_names")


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
            raise V2Error("元件名重复：%s（name 必须唯一，标注与复核都靠它对号）" % name,
                          code="duplicate_name")
        names.add(name)
        etype = item.get("type")
        if not etype:
            raise V2Error("netlist[%d]（%s）缺少 type" % (idx, name))
        kind = symbol_kind(item)
        pins = {str(k): str(v) for k, v in (item.get("pins") or {}).items()}
        nodes = [str(v) for v in (item.get("nodes") or [])]
        if pins and not nodes:
            nodes = list(pins.values())
        is_marker = kind in MARKER_KINDS
        if is_marker:
            # v1.7.6 §3.5 #17/#18：Rail/TP/Probe/NC 是单节点标记（挂在网表
            # 节点上），不是两端件——解析期就按 1 节点校验。
            if len(nodes) != 1:
                raise V2Error(
                    "标记类元件 %s（%s）必须恰好 1 个节点（挂到网表节点上），收到 %r"
                    % (name, kind, nodes), code="bad_marker")
        elif len(nodes) < 2 and _etype(item) not in ("PORT", "GROUND"):
            raise V2Error("元件 %s 的 nodes 至少 2 个，收到 %r" % (name, nodes))
        # Z1.5 脏测试边界修复（v1 一直有、v2 漏了的两条防呆）：
        if len(nodes) == 2 and nodes[0] == nodes[1]:
            raise V2Error("元件 %s 的两个节点相同（自环 %s-%s，画不出来）——"
                          "请检查节点名拼写" % (name, nodes[0], nodes[1]),
                          code="self_loop")
        if kind in _THREE_NODE_KINDS and len(nodes) != 3:
            raise V2Error(
                "三端器件 %s（%s）需要 3 个节点，收到 %d 个 %r——"
                "Q/M/U=[上端子,控制端,下端子]（如 Q=[集电极,基极,发射极]、"
                "SCR=[阳极,门极,阴极]）"
                % (name, kind, len(nodes), nodes),
                code="missing_pin")
        # v1.7.6 §3.6-5：受控源四分——E/F/H 的控制端 nc1/nc2 从此真正进布局
        # （此前解析层静默丢弃，G14 的控制端从未画出来）。规范成块 pins：
        # 输出侧 out/dout（右），控制侧 in1/in2（左），节点序 [out+,out−,nc1,nc2]。
        if kind in ("E", "F", "H"):
            nc1 = str(item.get("nc1") or item.get("params", {}).get("nc1") or "").strip()
            nc2 = str(item.get("nc2") or item.get("params", {}).get("nc2") or "").strip()
            if nc1 and nc2 and not pins:
                if len(nodes) != 2:
                    raise V2Error(
                        "受控源 %s（%s）应为 2 个输出节点 + nc1/nc2 控制节点，收到 %r"
                        % (name, kind, nodes), code="missing_pin")
                pins = {"out": nodes[0], "dout": nodes[1], "in1": nc1, "in2": nc2}
                nodes = [nodes[0], nodes[1], nc1, nc2]
        if kind in ("TRANSFORMER", "TRANSFORMER_RF") and not pins:
            # 位置节点序 [p1, p2, s1, s2] → 通道侧别名（左=原边，右=副边）
            if len(nodes) != 4:
                raise V2Error("变压器 %s 需要 4 个节点（原边 2 + 副边 2），收到 %r"
                              % (name, nodes), code="missing_pin")
            pins = {"in1": nodes[0], "in2": nodes[1], "q": nodes[2], "qn": nodes[3]}
        if kind == "R_array" and not pins:
            # 位置节点序 [a1, b1, a2, b2, a3, b3, a4, b4]（每只电阻两端）→
            # 通道侧别名 d0..d3（左）× q0..q3（右），两侧各 4 端对称
            if len(nodes) != 8:
                raise V2Error("排阻 %s 需要 8 个节点（4 只电阻×两端），收到 %r"
                              % (name, nodes), code="missing_pin")
            pins = {"d0": nodes[0], "q0": nodes[1], "d1": nodes[2],
                    "q1": nodes[3], "d2": nodes[4], "q2": nodes[5],
                    "d3": nodes[6], "q3": nodes[7]}
        if kind == "MIXER_RING" and not pins:
            if len(nodes) != 3:
                raise V2Error("环形混频器 %s 需要 3 个节点（rf/lo/if），收到 %r"
                              % (name, nodes), code="missing_pin")
            pins = {"in1": nodes[0], "in2": nodes[1], "out": nodes[2]}
        if kind == "HEADER" and not pins:
            pins = {"p%d" % (i + 1): nodes[i] for i in range(len(nodes))}
            if len(nodes) < 2:
                raise V2Error("排针 %s 至少 2 个引脚节点" % name, code="missing_pin")
        value = item.get("value")
        if value is not None and _etype(item) in ("R", "C", "L", "V", "VAC", "I"):
            value = float(_parse_value(value, name))
            if _etype(item) == "R" and value <= 0:
                raise V2Error("R1 的电阻值必须 > 0，收到 %s" % float(value))
        # 半导体族：元素 type 重写为 Q/M/U（grid 的三端几何分支），kind 保真
        etype_upper = _etype(item)
        elem_type = etype_upper
        if etype_upper in _SEMI_FAMILY:
            elem_type = _SEMI_FAMILY[etype_upper][0]
        elements.append({
            "type": elem_type, "kind": kind, "name": name, "nodes": nodes,
            "pins": pins, "value": value, "params": dict(item.get("params") or {}),
            "item": item, "marker": is_marker,
        })
        if not is_marker and kind == "G":
            # G（VCCS，两端件）的控制节点随元素带给 emit 画开路控制端
            elements[-1]["nc1"] = str(item.get("nc1") or item.get("params", {}).get("nc1") or "")
            elements[-1]["nc2"] = str(item.get("nc2") or item.get("params", {}).get("nc2") or "")
    _validate_port_names(spec, elements)
    check_topology(elements, spec)
    return elements


def check_topology(elements, spec):
    """防呆铁律（与 v1 同口径，B16 重构后曾丢失）：网表必须连通、不许有未声明的开路端。

    画得再漂亮，网表是断的就是废图——宁可可读报错，也不出半成品。
    v1 的 `plan_layout` 里有同一套判定；v2 走的是 parse_netlist → grid.embed，
    因此在这里补回，两条路径行为一致。
    """
    all_nodes = node_set(elements)
    if len(all_nodes) < 2:
        return
    # 允许显式声明的端口/地/标记（Rail/TP/Probe/NC）元件自成节点，不参与
    # 连通性判定（标记只落在已有网表节点上，本身不提供连接）
    port_nodes = set()
    for element in elements:
        if element["type"] in ("PORT", "GROUND") or element.get("marker"):
            port_nodes.update(element["nodes"])

    # 1) 连通性：并查集
    parent = {node: node for node in all_nodes}

    def find(node):
        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    for element in elements:
        nodes = [node for node in element["nodes"]]
        for node in nodes[1:]:
            ra, rb = find(nodes[0]), find(node)
            if ra != rb:
                parent[ra] = rb
    islands = {}
    for node in all_nodes:
        if node in port_nodes:
            continue
        islands.setdefault(find(node), []).append(node)
    if len(islands) > 1:
        groups = ["{%s}" % "、".join(nodes) for nodes in islands.values()]
        raise V2Error(
            "网表不连通（%d 个孤岛）：%s —— 孤岛之间没有任何元件相连，"
            "多半是节点名写错（同一个点写了两个名字）。请把两端改成同一个节点名。"
            % (len(islands), " ".join(groups)),
            code="disconnected")

    # 2) 悬空：度=1 的非地节点（地是参考点，度 1 合法）
    ground = spec.get("ground")
    if ground is not None and str(ground) not in all_nodes:
        # ground 写错由下游统一报"ground=… 不在网表节点里"，这里不抢跑
        # （否则会先报成"悬空"，掩盖真正的原因）。
        return
    degree = {}
    for element in elements:
        for node in element["nodes"]:
            degree[node] = degree.get(node, 0) + 1
    dangling = [node for node in all_nodes
                if degree.get(node, 0) == 1 and node != ground and node not in port_nodes]
    if dangling:
        if spec.get("open_ports"):
            return
        raise V2Error(
            "节点 %s 只连了一个元件（悬空/开路）。请补上负载或连线；"
            "若它确实是开路端口（如放大器输出空接），给 spec 加 \"open_ports\": true 放行。"
            % "、".join(repr(node) for node in dangling),
            code="floating_node", patch={"open_ports": True})


def _parse_value(raw, what):
    # v1.7.1 B：直接调 schematic_fmt.parse_value（纯 Python 反向解析），
    # 不再 import schematic——后者顶层硬 import matplotlib，circuitikz 通道
    # 需要跑在无 matplotlib 的 3.12 上。
    import schematic_fmt as _fmt
    try:
        return _fmt.parse_value(raw, what)
    except ValueError as exc:
        # v1.7.2 T2：恢复 code=bad_spec 契约——v1.7.1 B 的委托把 ValueError
        # 裸抛（code=None），脏输入门 07a 的"可读拒答 code=bad_spec"失效。
        raise V2Error(str(exc), code="bad_spec")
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
        elif element.get("kind") in GLYPH_BLOCK_FLOW:
            # v1.8.6：4/5 脚固定引脚块符号，按输入侧→输出侧连边供列排序。
            pins = element["pins"]
            ins, outs = GLYPH_BLOCK_FLOW[element["kind"]]
            for idx, src in enumerate(ins):
                dst = outs[idx % len(outs)]
                if pins.get(src) and pins.get(dst):
                    edges.append((pins[src], pins[dst], element))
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


# ---------------------------------------------------------------------------
# 渲染（B16：全部几何由 schematic_grid 单一真相源决定；
# place_elements/_nudge_symbols/_route 已废除——本体由边决定、引脚由本体决定、
# 导线端点等于引脚，不存在第二次挪动）
# ---------------------------------------------------------------------------
def render(spec, drawing=None):
    import schematic_grid as grid

    # v1.11.0 M7：模板展开（CLI 路径已在 schematic.main 里展开；这里兜底直调）
    if spec.get("template") and not spec.get("_template_info"):
        import schematic_templates as _templates
        try:
            spec = _templates.expand(spec)
        except _templates.TemplateError as exc:
            raise V2Error(exc.message, code=exc.code, patch=exc.patch)

    elements = parse_netlist(spec)
    # v1.7.6：单节点标记不进 grid；mpl 通道对未实现字形诚实拒答（不画近似）
    markers = [dict(e, node=e["nodes"][0]) for e in elements if e.get("marker")]
    elements = [e for e in elements if not e.get("marker")]
    _unsup = sorted({e["kind"] for e in elements
                     if e["kind"] in sym.REGISTRY
                     and not sym.REGISTRY[e["kind"]].supported})
    if _unsup:
        raise V2Error(
            "这些元件类型 mpl 通道未实现字形（circuitikz 通道可画）：%s"
            "——请用 backend=\"circuitikz\"" % "、".join(_unsup),
            code="kind_unsupported", patch={"unsupported": _unsup})
    if drawing is None:
        try:
            drawing = grid.embed(elements, spec)
        except grid.EmbedError as exc:
            raise V2Error(exc.message, code=exc.code, patch=exc.patch)
    drawing["markers"] = markers

    # 画布范围（格；行号向下增大，数据坐标 y = -row）
    def _Y(row):
        return -float(row)

    xs, ys_data = [], []
    for pos in drawing["nodes"]:
        pass
    for pos in drawing["nodes"].values():
        xs.append(pos[0])
        ys_data.append(_Y(pos[1]))
    for dev in drawing["devices"]:
        r = dev["body_rect"]
        xs.extend((r[0], r[2]))
        ys_data.extend((_Y(r[1]), _Y(r[3])))
    for blk in drawing["blocks"]:
        r = blk["rect"]
        xs.extend((r[0], r[2]))
        ys_data.extend((_Y(r[1]), _Y(r[3])))
    for pts, _net, _owner in drawing["wires"]:
        for p in pts:
            xs.append(p[0])
            ys_data.append(_Y(p[1]))
    for item in drawing["ports"] + drawing["opens"]:
        xs.append(item["pos"][0])
        ys_data.append(_Y(item["pos"][1]))
    if not xs:
        raise V2Error("空网表抄写错误：无几何", code="bad_spec")
    # v1.14.0 S6：左右留白 1.0→0.5 格（页宽按内容走；1 格白边会把
    # 折行后的块图顶出 10cm 硬上限，且不属于"内容跨度"）。
    min_x, max_x = min(xs) - 0.5, max(xs) + 0.5
    min_y, max_y = min(ys_data) - 1.1, max(ys_data) + 0.85
    width_cell = max_x - min_x
    height_cell = max_y - min_y

    # §4.6 物理尺寸：cell 由 8cm 高度上限驱动；宽度不足 9cm 时对称扩白边补足
    target_w = float(spec.get("size_cm") or 9.0)
    target_w = min(10.0, max(9.0, target_w))
    cell_cm = min(1.0, 8.0 / max(height_cell, 1e-6))
    cell_cm = max(cell_cm, 1e-3)
    if width_cell * cell_cm < target_w - 0.05:
        pad = (target_w / cell_cm - width_cell) / 2.0
        min_x -= pad
        max_x += pad
        width_cell = max_x - min_x
    if width_cell * cell_cm > target_w + 0.3:
        cell_cm = (target_w + 0.3) / width_cell  # R16：宽 ≤ 目标 +0.3 cm
    font_pt = min(9.0, max(5.0, 0.0 + 0.28 * cell_cm * 28.35))

    fig_w = width_cell * cell_cm / 2.54
    fig_h = height_cell * cell_cm / 2.54
    # v1.7.1 B：mpl 只在这里用——延迟 import，让 circuitikz 通道（3.12 无 mpl）能跑
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(figsize=(fig_w, fig_h))
    matplotlib.rcParams["svg.fonttype"] = "none"  # SVG 保留 <text>（lint R22 可测）
    fig.patch.set_facecolor("white")
    ax.set_facecolor("white")
    ax.set_xlim(min_x, max_x)
    ax.set_ylim(min_y, max_y)
    ax.set_aspect("equal")
    ax.axis("off")
    plt.subplots_adjust(left=0, right=1, top=1, bottom=0)

    line_pt = min(1.2, max(0.7, 0.012 * cell_cm * 28.35))
    # v1.7.3 T1（Route B）：稠密图标签 8pt（与 circuitikz 通道同源）
    try:
        _pt_scale = float((spec or {}).get("label_pt") or 10.0) / 10.0
    except (TypeError, ValueError):
        _pt_scale = 1.0
    style = {"color": INK, "lw": line_pt, "wire_lw": max(0.7, line_pt * 0.8),
             "glyph_fs": max(5.5, font_pt * 0.75),
             "label_fs": max(5.5, font_pt * 0.78 * _pt_scale)}

    VALUE_UNITS = {"R": "Ω", "C": "F", "L": "H", "V": "V", "VAC": "V", "I": "A"}

    # B20：标签决策唯一层——位号/数值/端口名全部由 place_labels 决定，
    # 后端只渲染（旧的 label_text 合体串与 grid 内就地放置已废除）。
    import schematic_labels
    # v1.10.0 T5-D9：mpl 通道用实测校准的稠密字宽（0.19）；tikz 主通道保持
    # 0.15（其 42 张几何门不许因字宽模型变红）。只在显式 backend="mpl" 时生效。
    _dense_cw = None
    if str((spec or {}).get("backend") or "").strip().lower() == "mpl":
        _dense_cw = schematic_labels._MPL_DENSE_CHAR_W
    plan = schematic_labels.place_labels(drawing, spec, dense_char_w=_dense_cw)

    rec = grid.draw(ax, drawing, style, labels=plan)

    # v1.7.6：标记类落墨（grid.draw 本轮冻结，标记在 render 层补画）。
    # 偏移让标记引脚正好落在节点上：Rail 引脚下伸、TP/Probe/NC 引脚左伸。
    _mk_off = {"Rail": (0.0, 0.5), "TP": (0.5, 0.0), "Probe": (0.5, 0.0),
               "NC": (0.5, 0.0)}
    for mk in drawing.get("markers") or []:
        pos = (drawing.get("nodes") or {}).get(mk["node"])
        if not pos:
            raise V2Error("标记 %s 的节点 %r 不在网表里" % (mk["name"], mk["node"]),
                          code="bad_marker")
        ox, oy = _mk_off.get(mk["kind"], (0.0, 0.0))
        sym.draw(ax, mk["kind"], pos[0] + ox, _Y(pos[1]) + oy, orient="h",
                 style=style)

    title = spec.get("title")
    if title:
        ax.text((min_x + max_x) / 2.0, max_y - 0.12, str(title),
                fontsize=max(7, font_pt * 1.1), color=INK, ha="center", va="top")

    out = spec.get("out")
    if not out:
        raise V2Error("out 必填（.png；同名 .svg 自动生成）", code="missing_out")
    if not str(out).lower().endswith(".png"):
        raise V2Error("out 必须是 .png（同名 .svg 会自动一并生成）", code="bad_out")
    parent = os.path.dirname(os.path.abspath(out))
    if parent:
        os.makedirs(parent, exist_ok=True)
    dpi = 600.0 if spec.get("dpi") in (None, "600", 600) else float(spec["dpi"])
    fig.savefig(out, dpi=dpi, facecolor="white")
    svg_path = out[:-4] + ".svg"
    fig.savefig(svg_path, facecolor="white")
    plt.close(fig)
    from PIL import Image
    with Image.open(out) as image:
        width_px, height_px = image.size

    # 几何 sidecar（oracle 吃 pins/nodes/wires/bboxes；lint 吃 bodies/texts/blocks）
    # 坐标统一用 SVG pt（viewBox 空间），必须走 transData 得到真实落点
    fig_h_pt = fig_h * 72.0
    base_dpi = float(fig.dpi)

    def _to_pt(data_x, data_y):
        disp_x, disp_y = ax.transData.transform((data_x, data_y))
        return (disp_x * 72.0 / base_dpi, fig_h_pt - disp_y * 72.0 / base_dpi)

    scale_x = _to_pt(1.0, 0.0)[0] - _to_pt(0.0, 0.0)[0]
    scale_y = _to_pt(0.0, 0.0)[1] - _to_pt(0.0, 1.0)[1]
    geom_pins = []
    for p in rec["pins"]:
        px, py = _to_pt(p["x"], p["y"])
        geom_pins.append({"name": p["name"], "pin": p["pin"], "node": p["node"],
                          "x": px, "y": py})
    geom_bodies = []
    for body in rec["body_list"]:
        rx, ry, rw, rh = body["rect"]
        bx, by = _to_pt(rx, ry + rh)
        axis_pt = [_to_pt(*body["axis"][0]), _to_pt(*body["axis"][1])]
        pins_pt = [_to_pt(*p) for p in body["pins"]]
        geom_bodies.append({
            "owner": body["owner"], "kind": body["kind"], "orient": body["orient"],
            "rect": [bx, by, rw * scale_x, rh * scale_y],
            "axis": axis_pt, "pins": pins_pt, "nets": list(body["nets"])})
    geom_bboxes = []
    # F-1（lead）：块字形真源 glyph_rect + mpl bodies 非空（此前 F3 的
    # bodies 是 []，I7/块族判据对 mpl 全盲）。
    _block_glyph_map = {}
    for blk in drawing.get("blocks") or []:
        t = str(blk.get("type") or "").upper()
        if t == "SUM":
            _cx = (blk["rect"][0] + blk["rect"][2]) / 2.0
            _cy = (blk["rect"][1] + blk["rect"][3]) / 2.0
            _g = (_cx - 0.6, _cy - 0.6, _cx + 0.6, _cy + 0.6)
        elif t in ("Q", "M", "U", "OPAMP", "J") and blk.get("glyph_center"):
            _h = 0.7 if t == "J" else 0.5
            _gx, _gy = blk["glyph_center"]
            _g = (_gx - _h, _gy - _h, _gx + _h, _gy + _h)
        else:
            _g = tuple(blk["rect"])
        _c1 = _to_pt(_g[0], -_g[1])
        _c2 = _to_pt(_g[2], -_g[3])
        _gr = [min(_c1[0], _c2[0]), min(_c1[1], _c2[1]),
               abs(_c2[0] - _c1[0]), abs(_c2[1] - _c1[1])]
        _bn = str(blk.get("name"))
        _block_glyph_map[_bn] = _gr
        geom_bodies.append({"owner": _bn, "kind": "glyph", "orient": "h",
                            "rect": _gr, "axis": [], "pins": [],
                            "nets": [str(n) for n in blk.get("nodes") or []]})
    # v1.15.0 B1：bodies 增 block/gate 分类条目（owner 与 blocks 对齐）。
    _GATE_BODY_KINDS = frozenset((
        "AND", "NAND", "OR", "NOR", "XOR", "XNOR", "NOT", "BUFFER",
        "TRI", "DFF", "COUNTER", "MUX"))
    _BLOCK_BODY_KINDS = frozenset(("BLOCK", "SUM", "IC", "E", "F", "H", "G"))
    for _blk in drawing.get("blocks") or []:
        _bn = str(_blk.get("name"))
        _gr = _block_glyph_map.get(_bn)
        if not _gr:
            continue
        _bt = str(_blk.get("type") or "").upper()
        if _bt in _GATE_BODY_KINDS:
            _kind = "gate"
        elif _bt in _BLOCK_BODY_KINDS:
            _kind = "block"
        else:
            continue
        geom_bodies.append({
            "owner": _bn, "kind": _kind, "orient": "h",
            "rect": list(_gr), "axis": [], "pins": [],
            "nets": [str(n) for n in _blk.get("nodes") or []],
            "backend": "mpl"})
    geom_bboxes = [[b["rect"][0], b["rect"][1], b["rect"][2], b["rect"][3]]
                   for b in geom_bodies]
    bbox_owners = [b["owner"] for b in geom_bodies]
    geom_nodes = []
    for node, xy in drawing["nodes"].items():
        nx, ny = _to_pt(xy[0], _Y(xy[1]))
        geom_nodes.append({"node": str(node), "x": nx, "y": ny})
    geom_wires = []
    for p1, p2, owner in rec["wire_segs"]:
        q1 = _to_pt(*p1)
        q2 = _to_pt(*p2)
        geom_wires.append([q1, q2, owner])
    geom_labels = []
    _ink_px = rec.get("label_ink_px") or []
    _drawn = rec.get("labels_drawn") or []
    for idx, box in enumerate(rec["label_boxes"]):
        lx, ly = _to_pt(box[0] + box[2] / 2.0, box[1] + box[3] / 2.0)
        owner = rec["label_owners"][idx] if idx < len(rec["label_owners"]) else ""
        item = {"rect": [lx - box[2] * scale_x / 2.0,
                         ly - box[3] * scale_y / 2.0,
                         box[2] * scale_x, box[3] * scale_y],
                "owner": owner}
        # v1.8.8 S3：真实字形墨迹框（SVG pt，y 向下，格式 [x0,y0,w,h]）。
        # display px → pt：乘 72/dpi；y 轴由 up 翻成 down。
        _ip = _ink_px[idx] if idx < len(_ink_px) else None
        if _ip:
            _x0 = _ip[0] * 72.0 / base_dpi
            _x1 = _ip[2] * 72.0 / base_dpi
            _ytop = fig_h_pt - _ip[3] * 72.0 / base_dpi
            _ybot = fig_h_pt - _ip[1] * 72.0 / base_dpi
            item["ink_rect"] = [min(_x0, _x1), min(_ytop, _ybot),
                                abs(_x1 - _x0), abs(_ybot - _ytop)]
        # v1.14.0 S6（lead）：labels 表补 text/kind/side；rect 取渲染后墨迹框
        if idx < len(_drawn):
            _d = _drawn[idx]
            item["text"] = str(_d.get("text") or "")
            item["kind"] = str(_d.get("kind") or "")
            if item.get("ink_rect"):
                item["rect"] = list(item["ink_rect"])
            _anchor = str(_d.get("anchor") or "").lower()
            item["side"] = (0 if _anchor.startswith(("north", "above", "top"))
                            else 1 if _anchor.startswith(("east", "right"))
                            else 2 if _anchor.startswith(("south", "below",
                                                          "bottom"))
                            else 3 if _anchor.startswith(("west", "left"))
                            else 0)
        geom_labels.append(item)
    # F-2/F-4：块内字形（BLOCK 名 / Σ / ±）并入 labels（实测墨迹框）
    for g in rec.get("glyph_labels") or []:
        _gi = g.get("ink")
        if not _gi:
            continue
        _gx0 = _gi[0] * 72.0 / base_dpi
        _gx1 = _gi[2] * 72.0 / base_dpi
        _gytop = fig_h_pt - _gi[3] * 72.0 / base_dpi
        _gybot = fig_h_pt - _gi[1] * 72.0 / base_dpi
        geom_labels.append({
            "rect": [min(_gx0, _gx1), min(_gytop, _gybot),
                     abs(_gx1 - _gx0), abs(_gybot - _gytop)],
            "owner": str(g.get("owner") or ""),
            "kind": str(g.get("kind") or ""),
            "text": str(g.get("text") or ""),
            "side": 0,
        })
    geom_texts = []
    for pos, text in rec["text_items"]:
        tx, ty = _to_pt(*pos)
        geom_texts.append({"text": str(text), "x": tx, "y": ty})
    geom_block_pins = []
    for blk in rec["block_pins"]:
        px, py = _to_pt(blk["x"], blk["y"])
        geom_block_pins.append({"owner": blk["owner"], "term": blk["term"],
                                "x": px, "y": py})
    # F-1..F-4（lead）：块族侧车契约 blocks[{id,rect,aspect,ports,name_rect}]
    _name_rect = {lb["owner"]: lb["rect"] for lb in geom_labels
                  if lb.get("kind") == "name"}
    for _lb in geom_labels:
        if _lb.get("kind") == "sum":
            _name_rect.setdefault(_lb["owner"], _lb["rect"])
    _wire_polys_pt = [[_to_pt(px, _Y(py)) for px, py in _pts]
                      for _pts, _n, _o in drawing.get("wires") or []]
    geom_blocks = []
    for blk in drawing.get("blocks") or []:
        r = blk["rect"]
        rx0, ry0, rx1, ry1 = r[0], r[1], r[2], r[3]
        _c1 = _to_pt(rx0, -ry0)
        _c2 = _to_pt(rx1, -ry1)
        bx = min(_c1[0], _c2[0])
        by = min(_c1[1], _c2[1])
        _pw = abs(_c2[0] - _c1[0])
        _ph = abs(_c2[1] - _c1[1])
        _ports = []
        for _tn, _tp in (blk.get("terminals") or {}).items():
            _px, _py = _to_pt(_tp[0], _Y(_tp[1]))
            _dx = _tp[0] - (rx0 + rx1) / 2.0
            _dy = _tp[1] - (ry0 + ry1) / 2.0
            _side = (1 if _dx > 0 else 3) if abs(_dx) >= abs(_dy) \
                else (2 if _dy > 0 else 0)
            _ports.append({"name": str(_tn), "side": _side,
                           "x": _px, "y": _py})
        _gr = _block_glyph_map.get(str(blk.get("name")))
        _gap = 0.0
        if _gr:
            for _poly in _wire_polys_pt:
                for _p in _poly:
                    if (_gr[0] + 0.05 < _p[0] < _gr[0] + _gr[2] - 0.05
                            and _gr[1] + 0.05 < _p[1] < _gr[1] + _gr[3] - 0.05):
                        _gap = max(_gap, min(
                            _p[0] - _gr[0], _gr[0] + _gr[2] - _p[0],
                            _p[1] - _gr[1], _gr[1] + _gr[3] - _p[1]))
        geom_blocks.append({
            "id": str(blk.get("name")),
            "rect": [bx, by, _pw, _ph],
            "aspect": (round(_gr[2] / _gr[3], 3)
                       if _gr and _gr[3] > 1e-9 else None),
            "ports": _ports,
            "glyph_rect": _gr,
            "port_lead_gap": round(_gap / max(scale_x, 1e-9), 4),
            "name_rect": _name_rect.get(str(blk.get("name"))),
        })
    geom_block_rects = []
    for rect in rec["block_rects"]:
        rx, ry, rw, rh = rect
        bx, by = _to_pt(rx, ry + rh)
        geom_block_rects.append([bx, by, rw * scale_x, rh * scale_y])
    # v1.15.0 A2：mpl 通道电源/地端口（与 circuitikz 同契约，rect=[x,y,w,h]）。
    # expected 取 drawing 侧端口数（转换前），不由输出列表反算。
    _pp_eng = schematic_labels.power_port_boxes(drawing)
    geom_power_ports = []
    for _pp in _pp_eng:
        _qx, _qy = _to_pt(float(_pp["x"]), -float(_pp["y"]))
        _r = _pp["rect"]
        _c1 = _to_pt(float(_r[0]), -float(_r[1]))
        _c2 = _to_pt(float(_r[2]), -float(_r[3]))
        geom_power_ports.append({
            "net": str(_pp["net"]), "kind": str(_pp["kind"]),
            "x": _qx, "y": _qy,
            "rect": [min(_c1[0], _c2[0]), min(_c1[1], _c2[1]),
                     abs(_c2[0] - _c1[0]), abs(_c2[1] - _c1[1])],
            "backend": "mpl"})
    for _pp in geom_power_ports:
        geom_bodies.append({
            "owner": "PWR:%s" % _pp["net"], "kind": "port",
            "orient": "h", "rect": list(_pp["rect"]),
            "axis": [], "pins": [], "nets": [_pp["net"]],
            "backend": "mpl"})
    base_stem = out[:-4]
    geom_path = base_stem + ".geom.json"
    from pathlib import Path
    # S6：mpl 侧车补 wire_polys/wire_nets（与 circuitikz 侧车同契约）。
    # 旧侧车只有 wires（无网名），探针读不到"哪条线属于哪个网"→ F3 被判
    # 0 条导线、15 脚全悬空（实际 PNG 有 52 条线段）。
    geom_wire_polys = []
    geom_wire_nets = []
    for _pts, _net, _own in drawing.get("wires") or []:
        geom_wire_polys.append([_to_pt(px, _Y(py)) for px, py in _pts])
        geom_wire_nets.append(str(_net))
    # v1.14.0 S6（lead）：mpl 侧车补 body_ink（与 bodies 逐项对齐、去引脚）与
    # backend；I7 才能对 F3/L2-L5 这些 mpl 图生效。矩形块（BLOCK/SUM/IC/E/F）
    # 的框就是墨迹；Q/M/J 的小字形盒也是墨迹；U 的分配区不是（三角画在里面）。
    geom_body_ink = [[b["rect"][0], b["rect"][1], b["rect"][2], b["rect"][3]]
                     for b in geom_bodies]
    for rect, blk in zip(rec.get("block_rects") or [], drawing.get("blocks") or []):
        if str(blk.get("type") or "").upper() in ("U", "OPAMP"):
            continue
        rx, ry, rw, rh = rect
        bx, by = _to_pt(rx, ry + rh)
        geom_body_ink.append([bx, by, rw * scale_x, rh * scale_y])
    _ink_pts = []
    for p in geom_pins:
        _ink_pts.append((p["x"], p["y"]))
    for b in geom_body_ink:
        _ink_pts.extend([(b[0], b[1]), (b[0] + b[2], b[1] + b[3])])
    for lb in geom_labels:
        r = lb["rect"]
        _ink_pts.extend([(r[0], r[1]), (r[0] + r[2], r[1] + r[3])])
    for poly in geom_wire_polys:
        for p in poly:
            _ink_pts.append((p[0], p[1]))
    _ink_bbox = None
    if _ink_pts:
        _ix0 = min(p[0] for p in _ink_pts)
        _iy0 = min(p[1] for p in _ink_pts)
        _ix1 = max(p[0] for p in _ink_pts)
        _iy1 = max(p[1] for p in _ink_pts)
        _ink_bbox = [round(_ix0, 3), round(_iy0, 3),
                     round(_ix1 - _ix0, 3), round(_iy1 - _iy0, 3)]
    # 单位诚实：ink_bbox 原生是 pt（sidecar 统一坐标）；另给真 px 版本
    _ink_bbox_px = None
    if _ink_bbox:
        _sx = width_px / max(fig_w * 72.0, 1e-9)
        _sy = height_px / max(fig_h_pt, 1e-9)
        _ink_bbox_px = [round(_ink_bbox[0] * _sx, 2),
                        round(_ink_bbox[1] * _sy, 2),
                        round(_ink_bbox[2] * _sx, 2),
                        round(_ink_bbox[3] * _sy, 2)]
    # v1.15.0 A3/R2：kind 只在侧车序列化最后一步归一为五类
    # （内部 place_labels/name_rect 仍用 port/sum，不改判断）。
    _kind_map = {"port": "name", "sum": "glyph"}
    for _lb in geom_labels:
        _lb["kind"] = _kind_map.get(str(_lb.get("kind")), _lb.get("kind"))
    payload = {"pins": geom_pins, "bboxes": geom_bboxes,
               "bbox_owners": bbox_owners,
               "bodies": geom_bodies,
               "body_ink": geom_body_ink,
               # v1.14.1 S9：字段与 tikz 侧车对齐（mpl 不折行、无端口字形项）
               "net_fold": {"count": 0, "nets": []},
               "power_ports": geom_power_ports,
               "port_glyph_boxes": [{"owner": "PWR:%s" % _pp["net"],
                                     "rect": list(_pp["rect"])}
                                    for _pp in geom_power_ports],
               "power_ports_expected": len(drawing.get("power_ports") or []),
               "backend": "mpl",
               "layout_kind": drawing.get("layout_kind"),
               "ink_bbox_pt": _ink_bbox,
               "ink_bbox_px": _ink_bbox_px,
               "nodes": geom_nodes,
               "wires": geom_wires,
               "wire_polys": geom_wire_polys,
               "wire_nets": geom_wire_nets,
               "labels": geom_labels,
         "texts": geom_texts,
         "blocks": geom_blocks,
         "block_pins": geom_block_pins,
         "block_types": [str(b.get("type")) for b in
                         drawing.get("blocks") or []],
         "block_borders": [{"rect": b,
                            "type": str(blk.get("type")),
                            "name": str(blk.get("name"))}
                           for b, blk in zip(geom_block_rects,
                                             drawing.get("blocks") or [])],
         "block_rects": geom_block_rects,
               "dot_max_r": max(2.2, 0.12 * scale_x),
               "cell_cm": cell_cm, "width": fig_w * 72.0,
               "height": fig_h_pt,
               # S6（lead I27）：mpl 侧车同样下发页尺寸（cm）。
               "page_cm": {"w": round(fig_w * 2.54, 4),
                           "h": round(fig_h * 2.54, 4)},
               "scale_x": scale_x, "scale_y": scale_y,
               "origin": [ax.get_xlim()[0], ax.get_ylim()[1]]}
    Path(geom_path).write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                               encoding="utf-8")

    if spec.get("debug_layout"):
        dump_path = base_stem + ".layout.json"
        Path(dump_path).write_text(json.dumps(
            {"nodes": drawing["nodes"],
             "devices": [{k: v for k, v in d.items() if k != "element"}
                         for d in drawing["devices"]],
             "blocks": [{k: v for k, v in b.items() if k != "element"}
                        for b in drawing["blocks"]],
             "wires": drawing["wires"]},
            ensure_ascii=False, indent=2, default=list), encoding="utf-8")

    layout_view = {str(node): [_Y(p[1]), p[0]] for node, p in drawing["nodes"].items()}
    summary = {
        "ok": True, "width": width_px, "height": height_px,
        "data": {"layout": layout_view,
                 # v1.11.0 M9：mpl 通道沿用 data.layout=坐标表（兼容旧调用）；
                 # 坐标来源另给 layout_mode：manual=spec.nodes，其余=自动布局。
                 "layout_mode": ("manual" if spec.get("nodes") else "auto"),
                 "elements": len(elements), "wires": len(rec["wire_segs"]),
                 "warnings": [],
                 "layout_lint": {"ok": True, "findings": []},
                 "geometry": geom_path},
        "warnings": [], "svg": svg_path,
        "cell_cm": cell_cm, "size_cm": round(max(width_cell, height_cell) * cell_cm, 3),
        # B20：后端实际渲染的标签记录（parity 门的对账源）
        "labels_drawn": rec.get("labels_drawn", []),
    }
    if cell_cm < 0.35:
        raise V2Error(
            "too-dense：画布内放不下（cell_cm=%.2f < 0.35，W_cell=%.2f, H_cell=%.2f）"
            % (cell_cm, width_cell, height_cell),
            code="too_dense",
            patch={"W_cell": round(width_cell, 3), "H_cell": round(height_cell, 3),
                   "cell_cm": round(cell_cm, 3)})
    return summary
