#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""netlist_erc.py — 本地查表 ERC 引擎（docs/schematic-erc.md §3 "ERC 规则表" 的实现）。

对网表 spec（schematic_v2.parse_netlist 的输入口径）逐网收集引脚 etype 后套查表规则，
纯查表 + 纯 Python 标准库，零新依赖；不 import KiCad/skidl。

规则表（rule 字段取值；判据全为网级）：
  R1      两 output 短接   同一网 >=2 个 etype=output 引脚                 （严重，doc ERC-01）
  R2      输入悬空         网含 input 脚但无任何驱动源                      （严重，doc ERC-02 的超集：
                           （output/power_in/passive/bidirectional 均无）    doc 的"input 单脚网"是其子集）
  R3      电源冲突         同网 >=2 个 power_in 且无 passive 隔离          （严重，主线任务书 R3，
                                                                            如 VCC 网直碰 VSS 网）
  ERC-03  power_in 缺驱动  网含 power_in 且除 power_in/no_connect 外无脚   （警告，doc ERC-03）
  R4      no_connect 误接  no_connect 脚所在网引脚数 >=2（NC 必须孤立）    （严重，doc ERC-04）
  R5      三态与电源轨直连 TRI/TG 类引脚接到仅含 power_in 的网             （提示，doc ERC-05 退化口径：
                                                                            etype 无 tri_state，由 kind 承载）
  R6      无源脚悬空       passive 脚所在网只有它自己 1 个引脚             （提示，doc ERC-06）

单源红线（docs/schematic-erc.md §4）：本脚本不复制 etype 表——引脚电气类型一律经
schematic_symbols.pin_defs(kind) 查表（导入期 _validate_registry 保证每引脚必绑）；
IC/Block 动态引脚用 schematic_symbols._etype_for_pin() 推断（与导入期校验同口径）；
元件 kind 由 schematic_v2.symbol_kind(item) 解析（大小写不敏感）；独立源（V/I/VAC）
两端为 passive，挂网即视为有源（doc ERC-03 注）。

用法：
  python scripts/netlist_erc.py --spec <spec.json> [-o violations.json]
  python scripts/netlist_erc.py <spec.json>            （docs §4 位置参数口径，等价）
  python scripts/netlist_erc.py --selftest

输出（stdout，单行 JSON）：{"ok": bool, "violations": [{"rule","nodes","detail"}...], "checked": <网数>}
退出码：0 = 无违规；1 = 存在违规；2 = spec 非法（缺失/坏 JSON/结构不符/未知符号）。
元数据：显示名取 schematic_symbols.BRIEF_ZH（缺则 STD_REF，再缺用 kind 原文）。
"""

import json
import os
import sys
from collections import namedtuple

SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)

from schematic_symbols import (  # noqa: E402
    BRIEF_ZH, STD_REF, _etype_for_pin, node_pin_names, pin_defs,
)
from schematic_v2 import (  # noqa: E402
    MARKER_KINDS, V2Error, _THREE_NODE_KINDS, symbol_kind,
)


class SpecError(Exception):
    """spec 非法（格式/结构错）——对应退出码 2。"""


# R2 的"驱动源"集：output（门/运放输出）、power_in（电源轨）、passive（无源件/
# 独立源两端）、bidirectional（Bus/TG 主端）。六值之内除 input/no_connect 外全是。
DRIVER_ETYPES = ("output", "power_in", "passive", "bidirectional")
# R5 退化口径：etype 六值无 tri_state，三态性由 kind 承载（doc §2 归并说明）。
TRI_TG_KINDS = ("TRI", "TG")
# 总线驱动类：多个这类输出共享同一根网 = 合法总线（v1.10.0 D2）
BUS_DRIVER_KINDS = ("TRI", "OC", "OD", "TG")
# 框图/功能块：其 out 脚不参与"输出并联冲突"判定（v1.10.0 D2）
BLOCK_KINDS = ("Block", "Sum", "IC")
# 严重度分级（v1.10.0 D3）：error 才影响 ok，warning 只提示
# 每条规则的一句话处置建议（返回体 hint 字段）
ERC_HINTS = {
    "R1": "两个输出直连会互相驱动，改为经电阻/缓冲隔离；确需并联请改用三态/开漏",
    "R2": "输入脚没有驱动源，接到电源、输出或上/下拉电阻",
    "R3": "同一根网接了两个电源，只能保留一个或经开关/二极管隔离",
    "ERC-03": "电源网冲突，同上",
    "R4": "标了 NC 的脚被接线了，二选一：去掉 NC 或断开该连线",
    "R5": "三态/门控输出直接接地会短路，改接负载或去掉接地",
    "R6": "该脚悬空（无源脚所在网只有它自己），接上或声明 open_ports",
}

SEVERITY = {"R1": "error", "R3": "error", "ERC-03": "error",
            "R4": "error", "R5": "error", "R2": "error", "R6": "warning"}

# 引脚记录：ename=元件名 kind=元件类 pin=引脚名 node=网名 etype/flags=查表元数据
PinRec = namedtuple("PinRec", "ename kind pin node etype flags")


# ---------------------------------------------------------------------------
# spec 解析（schematic_v2.parse_netlist 的结构口径，但不做连通性/悬空防呆——
# 那两类正是 ERC 的判定对象，不能在门口拒掉）
# ---------------------------------------------------------------------------
def _etype_upper(item):
    return str(item.get("type") or "").upper()


def parse_spec(spec):
    """spec dict → 元素列表（type/kind/name/nodes/pins/marker/nc1/nc2）。

    结构不符（缺 name/type、nodes 数错、自环、标记多节点、未知符号）→ SpecError。
    """
    if not isinstance(spec, dict):
        raise SpecError("spec 不是 JSON 对象")
    netlist = spec.get("netlist")
    if not isinstance(netlist, list) or not netlist:
        raise SpecError("netlist 为空或不是数组（参考 test/cases/schematic_specs.py）")
    elements, names = [], set()
    for idx, item in enumerate(netlist):
        if not isinstance(item, dict):
            raise SpecError("netlist[%d] 不是对象" % idx)
        name = str(item.get("name") or "")
        if not name:
            raise SpecError("netlist[%d] 缺少 name" % idx)
        if name in names:
            raise SpecError("元件名重复：%s（name 必须唯一）" % name)
        names.add(name)
        if not item.get("type"):
            raise SpecError("netlist[%d]（%s）缺少 type" % (idx, name))
        try:
            kind = symbol_kind(item)  # 大小写不敏感（schematic_v2 单源）
        except V2Error as exc:
            raise SpecError(str(exc))
        pins_raw = item.get("pins")
        if pins_raw is not None and not isinstance(pins_raw, dict):
            raise SpecError("元件 %s 的 pins 不是对象" % name)
        pins = {str(k): str(v) for k, v in (pins_raw or {}).items()}
        nodes_raw = item.get("nodes")
        if nodes_raw is not None and not isinstance(nodes_raw, (list, tuple)):
            raise SpecError("元件 %s 的 nodes 不是数组" % name)
        nodes = [str(v) for v in (nodes_raw or [])]
        if pins and not nodes:
            nodes = list(pins.values())
        is_marker = kind in MARKER_KINDS
        if is_marker and len(nodes) != 1:
            raise SpecError("标记类元件 %s（%s）必须恰好 1 个节点（挂到网表节点上），收到 %r"
                            % (name, kind, nodes))
        elif not is_marker and len(nodes) < 2 and _etype_upper(item) not in ("PORT", "GROUND"):
            raise SpecError("元件 %s 的 nodes 至少 2 个，收到 %r" % (name, nodes))
        if len(nodes) == 2 and nodes[0] == nodes[1]:
            raise SpecError("元件 %s 的两个节点相同（自环 %s-%s）——请检查节点名拼写"
                            % (name, nodes[0], nodes[1]))
        if kind in _THREE_NODE_KINDS and len(nodes) != 3:
            raise SpecError("三端器件 %s（%s）需要 3 个节点，收到 %d 个 %r"
                            % (name, kind, len(nodes), nodes))
        # ——以下与 schematic_v2.parse_netlist 的引脚规范化逐条同口径——
        if kind in ("E", "F", "H"):
            params = item.get("params") or {}
            nc1 = str(item.get("nc1") or params.get("nc1") or "").strip()
            nc2 = str(item.get("nc2") or params.get("nc2") or "").strip()
            if nc1 and nc2 and not pins:
                if len(nodes) != 2:
                    raise SpecError("受控源 %s（%s）应为 2 个输出节点 + nc1/nc2 控制节点，收到 %r"
                                    % (name, kind, nodes))
                pins = {"out": nodes[0], "dout": nodes[1], "in1": nc1, "in2": nc2}
                nodes = [nodes[0], nodes[1], nc1, nc2]
        if kind in ("TRANSFORMER", "TRANSFORMER_RF") and not pins:
            if len(nodes) != 4:
                raise SpecError("变压器 %s 需要 4 个节点（原边 2 + 副边 2），收到 %r" % (name, nodes))
            pins = {"in1": nodes[0], "in2": nodes[1], "q": nodes[2], "qn": nodes[3]}
        if kind == "R_array" and not pins:
            if len(nodes) != 8:
                raise SpecError("排阻 %s 需要 8 个节点（4 只电阻×两端），收到 %r" % (name, nodes))
            pins = {"d0": nodes[0], "q0": nodes[1], "d1": nodes[2],
                    "q1": nodes[3], "d2": nodes[4], "q2": nodes[5],
                    "d3": nodes[6], "q3": nodes[7]}
        if kind == "MIXER_RING" and not pins:
            if len(nodes) != 3:
                raise SpecError("环形混频器 %s 需要 3 个节点（rf/lo/if），收到 %r" % (name, nodes))
            pins = {"in1": nodes[0], "in2": nodes[1], "out": nodes[2]}
        if kind == "HEADER" and not pins:
            if len(nodes) < 2:
                raise SpecError("排针 %s 至少 2 个引脚节点" % name)
            pins = {"p%d" % (i + 1): nodes[i] for i in range(len(nodes))}
        elements.append({"type": _etype_upper(item), "kind": kind, "name": name,
                         "nodes": nodes, "pins": pins, "marker": is_marker,
                         "nc1": str(item.get("nc1") or ""), "nc2": str(item.get("nc2") or "")})
    return elements


# ---------------------------------------------------------------------------
# 引脚 → 网归并（etype 全部查表，不复制表）
# ---------------------------------------------------------------------------
def _def_by_name(defs, pname):
    for d in defs or ():
        if d["name"] == pname:
            return d
    return None


def _pin_records(element):
    """元素 → [PinRec]；etype 来源 = pin_defs(kind) 查表，动态引脚 _etype_for_pin。"""
    kind, name = element["kind"], element["name"]
    nodes, pins = element["nodes"], element["pins"]
    if element["marker"]:
        # 单节点标记（Rail/TP/Probe/NC）：引脚电气属性以注册表为准
        # （Rail=power_in 驱动、NC=no_connect、TP/Probe=passive），挂其节点参与判定。
        defs = [d for d in pin_defs(kind) if not d["glyph_only"]]
        d = defs[0]
        return [PinRec(name, kind, d["name"], nodes[0], d["etype"], d["flags"])]
    try:
        defs = pin_defs(kind)
    except KeyError:
        defs = None
    recs = []
    if pins:
        for pname, node in pins.items():
            d = _def_by_name(defs, pname)
            if d is not None:
                recs.append(PinRec(name, kind, pname, node, d["etype"], d["flags"]))
            else:
                # IC/Block 的动态/参数引脚：与前缀推断同口径（doc §4 对照表末行）
                recs.append(PinRec(name, kind, pname, node,
                                   _etype_for_pin(kind, pname), ()))
    else:
        body = [d for d in (defs or ()) if not d["glyph_only"]]
        order = node_pin_names(kind)
        if defs and order and len(order) == len(nodes):
            # v1.13.0 S1（N1）：节点序由 KIND_PIN_ORDER 决定，不再按注册表位置序。
            # 旧实现把 Q 的 nodes[0] 当 B（实为 C）、M/J 的 nodes[0] 当 G（实为 D），
            # 与 schematic_tikz / schematic_grid 的契约相反 → ERC 查错引脚。
            by_name = {d["name"]: d for d in body}
            for pname, node in zip(order, nodes):
                d = by_name.get(pname)
                if d is not None:
                    recs.append(PinRec(name, kind, pname, node, d["etype"], d["flags"]))
                else:
                    recs.append(PinRec(name, kind, pname, node,
                                       _etype_for_pin(kind, pname), ()))
        elif defs and len(body) == len(nodes):
            for d, node in zip(body, nodes):  # 未登记节点序的 kind：保留注册表位置序
                recs.append(PinRec(name, kind, d["name"], node, d["etype"], d["flags"]))
        else:
            # 无注册表（Port 等）或引脚数对不上：退 passive（端子/焊盘语义）
            for node in nodes:
                recs.append(PinRec(name, kind, "", node, "passive", ()))
    if kind == "G" and not element["marker"]:
        # G（VCCS）控制端：与 schematic_v2 元素契约同口径，nc1/nc2 随元素、etype 查表
        for fld in ("nc1", "nc2"):
            node = str(element.get(fld) or "").strip()
            if not node:
                continue
            d = _def_by_name(defs, fld)
            etype = d["etype"] if d is not None else _etype_for_pin(kind, fld)
            recs.append(PinRec(name, kind, fld, node, etype, ()))
    return recs


def collect_nets(elements):
    """网名 → [PinRec]（dict 保序：按节点首次出现序）。"""
    nets = {}
    for element in elements:
        for rec in _pin_records(element):
            nets.setdefault(rec.node, []).append(rec)
    return nets


# ---------------------------------------------------------------------------
# 查表规则（docs/schematic-erc.md §3 + 主线任务书 R1-R6 的并集；见文件头对照）
# ---------------------------------------------------------------------------
def _kind_label(kind):
    """kind → 中文显示名：BRIEF_ZH 优先，STD_REF 兜底，再缺用 kind 原文。"""
    return BRIEF_ZH.get(kind) or STD_REF.get(kind) or kind


def _pl(rec):
    """引脚标号：G1.out；无名引脚（Port 等）只给元件名。"""
    return "%s.%s" % (rec.ename, rec.pin) if rec.pin else rec.ename


def _pshort(rec):
    return "%s（%s）" % (_pl(rec), _kind_label(rec.kind))


def _r1(node, pins):
    """R1 两 output 短接（严重；doc ERC-01）：同网 >=2 个 output。"""
    outs = [p for p in pins if p.etype == "output"]
    if len(outs) < 2:
        return None
    detail = "网 %r：%d 个 output 直连（%s）——输出并联冲突，确需并联须人工豁免" % (
        node, len(outs), "、".join(_pshort(p) for p in outs))
    return {"rule": "R1", "nodes": [node], "detail": detail}


def _r2(node, pins):
    """R2 输入悬空（严重）：网含 input 且无任何驱动源。

    doc ERC-02 只判"input 单脚网"；本实现取任务书口径（无 output/power_in/
    passive/bidirectional 源即判），单脚网是其子集，两口径在单脚网上同判。
    """
    if not any(p.etype == "input" for p in pins):
        return None
    if any(p.etype in DRIVER_ETYPES for p in pins):
        return None
    ins = [p for p in pins if p.etype == "input"]
    detail = "网 %r：input 脚（%s）无任何驱动源（output/power_in/passive/bidirectional 均无）——输入悬空" % (
        node, "、".join(_pl(p) for p in ins))
    return {"rule": "R2", "nodes": [node], "detail": detail}


def _r3(node, pins):
    """R3 电源冲突（严重；主线任务书 R3，doc 规则表未含）：>=2 power_in 且无 passive 隔离。"""
    pw = [p for p in pins if p.etype == "power_in"]
    if len(pw) < 2 or any(p.etype == "passive" for p in pins):
        return None
    detail = "网 %r：%d 个 power_in 直碰且无 passive 隔离（%s）——电源冲突（如 VCC 网直碰 VSS 网）" % (
        node, len(pw), "、".join(_pl(p) for p in pw))
    return {"rule": "R3", "nodes": [node], "detail": detail}


def _erc03(node, pins):
    """ERC-03 power_in 缺驱动（警告；doc ERC-03）：网内除 power_in/no_connect 外无任何脚。

    KiCad 以 power:PWR_FLAG（etype=power_out）标记电源网已驱动；六值集无 power_out，
    以"网内无任何源/器件脚"近似"缺驱动"（独立源两端 passive，挂网即视为有源）。
    """
    if not any(p.etype == "power_in" for p in pins):
        return None
    if not all(p.etype in ("power_in", "no_connect") for p in pins):
        return None
    pw = [p for p in pins if p.etype == "power_in"]
    detail = "网 %r：power_in 脚（%s）挂网但网内除 power_in/no_connect 外无任何引脚——电源网疑似缺驱动" % (
        node, "、".join(_pl(p) for p in pw))
    return {"rule": "ERC-03", "nodes": [node], "detail": detail}


def _r4(node, pins):
    """R4 no_connect 误接（严重；doc ERC-04）：NC 脚所在网引脚数 >=2（NC 必须孤立）。"""
    ncs = [p for p in pins if p.etype == "no_connect"]
    if not ncs or len(pins) < 2:
        return None
    others = [_pshort(p) for p in pins if p.etype != "no_connect"]
    detail = "网 %r：no_connect 脚（%s）挂在非空网（同网还有 %s）——NC 引脚必须保持孤立" % (
        node, "、".join(_pl(p) for p in ncs), "、".join(others))
    return {"rule": "R4", "nodes": [node], "detail": detail}


def _r5(node, pins):
    """R5 三态与电源轨直连（提示；doc ERC-05 退化口径）：TRI/TG 类脚接到仅含 power_in 的网。

    etype 六值无 tri_state，三态性由 kind=TRI 承载（TG 门控端同理）；判据用任务书
    退化口径"仅含 power_in"——三态总线加上拉电阻（passive 挂网）不误报。
    """
    tri = [p for p in pins if p.kind in TRI_TG_KINDS]
    if not tri or not any(p.etype == "power_in" for p in pins):
        return None
    rest = [p for p in pins if p.kind not in TRI_TG_KINDS]
    if not all(p.etype == "power_in" for p in rest):
        return None
    detail = "网 %r：三态/门控类（%s）脚 %s 接到仅含 power_in 的网（%s）——三态输出与电源轨直连" % (
        node, "/".join(TRI_TG_KINDS), "、".join(_pshort(p) for p in tri),
        "、".join(_pl(p) for p in rest))
    return {"rule": "R5", "nodes": [node], "detail": detail}


def _r6(node, pins):
    """R6 无源脚悬空（提示；doc ERC-06）：passive 脚所在网只有它自己 1 个引脚。"""
    if len(pins) != 1 or pins[0].etype != "passive":
        return None
    detail = "网 %r：唯一引脚是无源脚 %s——无源脚悬空（悬空焊盘）" % (node, _pshort(pins[0]))
    return {"rule": "R6", "nodes": [node], "detail": detail}


# 规则表：表驱动入口（规则 ID → 判定函数），输出按此表序、网按首现序
RULES = (
    ("R1", _r1), ("R2", _r2), ("R3", _r3), ("ERC-03", _erc03),
    ("R4", _r4), ("R5", _r5), ("R6", _r6),
)


def electrical_field(spec):
    """产品返回体的 `electrical` 段（v1.10.0 D1）：恒存在、永不抛异常。

    默认不阻断出图；调用方可用 spec["strict_electrical"]=true 要求 error 级阻断。
    """
    try:
        report = run_erc(spec)
    except Exception as exc:  # spec 结构问题不该让出图失败
        return {"ok": True, "checked": 0, "rules": [rid for rid, _ in RULES],
                "findings": [], "error_count": 0, "warning_count": 0,
                "skipped": "%s: %s" % (type(exc).__name__, exc)}
    findings = []
    for violation in report["violations"]:
        detail = str(violation.get("detail") or "")
        findings.append({
            "id": violation.get("rule"),
            "severity": violation.get("severity", "error"),
            # v1.10.0 T8：模拟/数字共用同一 schema，用 scope 区分来源；
            # skin 只对形状类判据有意义，模拟侧恒为 null。
            "scope": "analog", "skin": None,
            "nodes": list(violation.get("nodes") or []),
            "detail": detail,
            "hint": ERC_HINTS.get(violation.get("rule"), ""),
        })
    return {"ok": bool(report["ok"]), "checked": report["checked"],
            "rules": [rid for rid, _ in RULES], "findings": findings,
            "error_count": report["error_count"],
            "warning_count": report["warning_count"]}


def _declared_open_nodes(elements, spec):
    """声明过的开口端口节点：Port 元件所在节点 + port_names 的键（v1.10.0 D2）。"""
    nodes = {str(k) for k in (spec.get("port_names") or {})}
    for element in elements:
        if str(element.get("type")) == "PORT":
            nodes.update(str(n) for n in element["nodes"])
    return nodes


def _exempt(violation, node, pins, open_ports, declared):
    """规则豁免（v1.10.0 D2）：认 open_ports、认三态总线、认框图。

    返回 True 表示该条不算违规。
    """
    rule = violation.get("rule")
    # 声明过的开口端口：网里只有 1 个 passive 脚是**设计意图**，不是悬空焊盘
    if rule in ("R6", "R2") and open_ports and node in declared:
        return True
    # open_ports=True 的图允许出现开口端（未命名端口），度=1 的网不再判 R6；
    # 未声明 open_ports 的 spec 照旧判（真悬空焊盘仍会报）
    if rule == "R6" and open_ports:
        return True
    # 三态/开集/开漏输出共享一根网 = 合法总线；框图 out 不做输出并联判定
    if rule == "R1":
        outs = [p for p in pins if p.etype == "output"]
        if outs and all(p.kind in BUS_DRIVER_KINDS + BLOCK_KINDS for p in outs):
            return True
    return False


def run_erc(spec):
    """spec dict → {"ok","violations","checked","error_count","warning_count"}。

    - `ok` 只受 severity=error 的违规影响；warning 只作提示。
    - 结构不符抛 SpecError。
    """
    elements = parse_spec(spec)
    nets = collect_nets(elements)
    open_ports = bool(spec.get("open_ports"))
    declared = _declared_open_nodes(elements, spec)
    violations = []
    for rid, check in RULES:
        for node in nets:
            violation = check(node, nets[node])
            if violation is None:
                continue
            if _exempt(violation, node, nets[node], open_ports, declared):
                continue
            violation = dict(violation)
            violation.setdefault("severity", SEVERITY.get(rid, "error"))
            violations.append(violation)
    errors = [v for v in violations if v.get("severity") == "error"]
    return {"ok": not errors, "violations": violations, "checked": len(nets),
            "error_count": len(errors),
            "warning_count": len(violations) - len(errors)}


# ---------------------------------------------------------------------------
# 内嵌自测：6 个最小 spec（任务书）+ R6 悬空焊盘补 1 例（覆盖全规则表）
# ---------------------------------------------------------------------------
def _g(etype, name, **pins):
    return {"type": etype, "name": name,
            "pins": {k: str(v) for k, v in pins.items()}}


def _port(name, node):
    return {"type": "Port", "name": name, "nodes": [str(node)]}


def selftest_cases():
    """[(用例名, spec, 期望 {(rule, node)}, 期望 ok, 期望 checked)]。"""
    return [
        ("R1-两output短接",
         {"netlist": [_g("NAND", "G1", in1=1, in2=2, out=9),
                      _g("NAND", "G2", in1=3, in2=4, out=9),
                      _port("A", 1), _port("B", 2), _port("C", 3), _port("D", 4)]},
         {("R1", "9")}, False, 5),
        ("R2-输入悬空",
         {"netlist": [_g("NAND", "G1", in1=1, in2=2, out=3),
                      _port("B", 2), _port("Y", 3)]},
         {("R2", "1")}, False, 3),
        ("R3-电源冲突",
         {"netlist": [{"type": "Rail", "name": "VCC5", "nodes": ["P"]},
                      {"type": "Rail", "name": "VCC12", "nodes": ["P"]}]},
         {("R3", "P"), ("ERC-03", "P")}, False, 1),
        ("R4-NC误接",
         {"netlist": [_g("NAND", "G1", in1=1, in2=2, out=9),
                      {"type": "NC", "name": "NC1", "nodes": ["9"]},
                      _port("A", 1), _port("B", 2)]},
         {("R4", "9")}, False, 3),
        ("R5-三态接地",
         {"netlist": [_g("TRI", "G1", **{"in": 1, "out": 2, "en": 3}),
                      _port("A", 1), _port("E", 3),
                      {"type": "Rail", "name": "GND", "nodes": ["2"]}]},
         {("R5", "2")}, False, 3),
        ("R6-无源脚悬空",
         {"netlist": [{"type": "R", "name": "R1", "nodes": ["1", "2"]}]},
         {("R6", "1"), ("R6", "2")}, True, 2),
        ("全干净-V分压",
         {"netlist": [{"type": "V", "name": "V1", "nodes": ["1", "0"], "value": 5},
                      {"type": "R", "name": "R1", "nodes": ["1", "0"], "value": "1k"}]},
         set(), True, 2),
    ]


def selftest(out=sys.stdout):
    """跑内嵌自测，逐例打印 PASS/FAIL；全过返回 0，否则 1。"""
    failures = 0
    for name, spec, expected, exp_ok, exp_checked in selftest_cases():
        try:
            report = run_erc(spec)
        except SpecError as exc:
            print("FAIL %s | spec 被拒：%s" % (name, exc), file=out)
            failures += 1
            continue
        got = {(v["rule"], v["nodes"][0]) for v in report["violations"]}
        problems = []
        if got != expected:
            problems.append("期望规则 %s 实得 %s" % (sorted(expected), sorted(got)))
        if report["ok"] != exp_ok:
            problems.append("ok 期望 %s 实得 %s" % (exp_ok, report["ok"]))
        if report["checked"] != exp_checked:
            problems.append("checked 期望 %d 实得 %d" % (exp_checked, report["checked"]))
        if problems:
            failures += 1
            print("FAIL %s | %s" % (name, "；".join(problems)), file=out)
        else:
            print("PASS %s（%d 违规 / %d 网）" % (name, len(report["violations"]),
                                                 report["checked"]), file=out)
    total = len(selftest_cases())
    if failures:
        print("FAIL netlist_erc 自测 %d/%d 例未过" % (total - failures, total), file=out)
        return 1
    print("PASS netlist_erc 自测 %d/%d 例全过（R1-R6 + ERC-03 规则表全覆盖）" % (total, total),
          file=out)
    return 0


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _emit(obj, out=sys.stdout):
    out.write(json.dumps(obj, ensure_ascii=False) + "\n")
    out.flush()


def _utf8_stdio():
    """Windows 控制台/管道下强制 UTF-8，避免中文 detail 触发编码错。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


USAGE = ("用法：python scripts/netlist_erc.py --spec <spec.json> [-o violations.json]\n"
         "      python scripts/netlist_erc.py <spec.json> [-o violations.json]\n"
         "      python scripts/netlist_erc.py --selftest\n"
         "输出：单行 JSON {\"ok\",\"violations\":[{\"rule\",\"nodes\",\"detail\"}],\"checked\"}\n"
         "退出码：0=无违规；1=有违规；2=spec 非法")


def main(argv=None):
    _utf8_stdio()
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--selftest" in argv:
        return selftest()
    if "-h" in argv or "--help" in argv:
        print(USAGE)
        return 0
    spec_path, out_path, positional = None, None, []
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg == "--spec":
            i += 1
            if i >= len(argv):
                _emit({"ok": False, "violations": [], "checked": 0,
                       "error": "--spec 缺少文件路径参数"})
                return 2
            spec_path = argv[i]
        elif arg.startswith("--spec="):
            spec_path = arg[len("--spec="):]
        elif arg in ("-o", "--out"):
            i += 1
            if i >= len(argv):
                _emit({"ok": False, "violations": [], "checked": 0,
                       "error": "%s 缺少文件路径参数" % arg})
                return 2
            out_path = argv[i]
        elif arg.startswith("-o") and len(arg) > 2:
            out_path = arg[2:]
        elif arg.startswith("-") and arg not in ("-",):
            _emit({"ok": False, "violations": [], "checked": 0,
                   "error": "未知参数 %r\n%s" % (arg, USAGE)})
            return 2
        else:
            positional.append(arg)
        i += 1
    spec_path = spec_path or (positional[0] if positional else None)
    if not spec_path:
        _emit({"ok": False, "violations": [], "checked": 0,
               "error": "缺少 --spec <spec.json>"})
        return 2
    try:
        with open(spec_path, "r", encoding="utf-8-sig") as fh:
            spec = json.load(fh)
    except OSError as exc:
        _emit({"ok": False, "violations": [], "checked": 0,
               "error": "spec 读取失败：%s" % exc})
        return 2
    except ValueError as exc:
        _emit({"ok": False, "violations": [], "checked": 0,
               "error": "spec 不是合法 JSON：%s" % exc})
        return 2
    try:
        report = run_erc(spec)
    except SpecError as exc:
        _emit({"ok": False, "violations": [], "checked": 0, "error": str(exc)})
        return 2
    if out_path:
        try:
            with open(out_path, "w", encoding="utf-8") as fh:
                json.dump(report, fh, ensure_ascii=False, indent=2)
                fh.write("\n")
        except OSError as exc:
            _emit({"ok": False, "violations": [], "checked": 0,
                   "error": "-o 写盘失败：%s" % exc})
            return 2
    _emit(report)
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())



