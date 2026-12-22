#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""viz_schematic 渲染内核：结构化网表 → 教材级电路原理图（M2.5）。

渲染引擎：schemdraw 0.23（纯 Python，BSD-3，vendored 于 .pylibs，wheel SHA-256
b6af33cf175fb7692ed3f71b5d2702c400e009ae26efe76c6fa4f85d34e0fac5），matplotlib 后端，
PNG（高分辨率位图）+ SVG（矢量）双格式落盘。字体/配色复用 figure.py 的字体链解析
（resolve_math_options），与 viz_figure 视觉一致。

spec：
  {"netlist":[{"type":"R","name":"R1","nodes":["n1","n2"],"value":1000}, ...],
   "ground":"0",                    // 可选；缺省自动认 0/gnd/ground/地，认不出就不画地符号（只提示）
   "annotate":{"voltages":{"n2":4.0},"currents":{"R1":0.008}},   // 可选，红色标注
   "ee_result":{...},               // 可选：ee_analyze op=mna 的完整返回，自动抽 data.voltages
                                    // 与 data.elements[].current（与 annotate 叠加，annotate 优先）
   "nodes":{"n1":[0,0],...},        // 可选：显式节点坐标（格，1 格 ≈ 一个元件长度）
   "wires":[{"from":[x,y],"to":[x,y]}],  // 可选：附加导线（地轨/母线；与节点坐标同单位）
   "open_ports":false,              // true 时允许悬空节点（默认按防呆规则拒绝）
   "backend":"auto",                // auto（缺省 = 主通道 circuitikz；引擎/缓存缺失或表达不了 → ok=false + 机器可读码，不静默降级）| mpl（兼容通道，显式才走）| circuitikz
   "out":"path.png", "title"?, "font_family"?}

网表约定（与 ee_analyze op=mna 对齐的部分保持一致）：
  V/VAC：正极在 nodes[0]；I：电流从 nodes[0] 流向 nodes[1]；D：nodes[0]=阳极。
  Q（三极管）nodes=[集电极, 基极, 发射极]；polarity/pnp 决定 NPN/PNP。
  M（MOS）nodes=[漏极, 栅极, 源极]；polarity 决定 N/P。
  U（理想运放）nodes=[in1, in2, out]；in1=反相端（−，符号上端）、in2=同相端（+，符号下端）
  （与 schemdraw 锚点语义一致；反相放大器：信号→in1、地→in2）。
  type 大小写不敏感；value 支持数字或带 SI 词头的字符串（"1k"、"4.7u"、"10mV"）。
  元件级可选键：Q/M/U 的 "at":[x,y]（符号摆放位，缺省自动挑端子质心外侧空位）；
  2 端口的 "via":[x,y]（L 形走线的拐点，本体画在 via→终点段；缺省先横后竖）。

自动布局两级（v1 边界，明确不装的）：
  ① 单环网表（所有节点度=2 的 2 端口回路，最常见的分压/串联回路）→ 矩形环：
     电源侧在左、负载在顶/右、底部是地轨（教科书画法）；
  ② 其余拓扑 → **必须给 nodes 显式坐标**（读图联动时模型看得到原图布局，给坐标很自然；
     多支路正交布线器不在 v1 范围，硬自动画必然重叠——明确拒绝并指路，不硬画）。
  同节点对并联自动垂直偏移成并列支路。

防呆铁律：悬空节点、网表不连通、未知元件、重名、值非法 → 可读 SpecError；
标注引用不存在的节点/元件 → warnings（绝不静默、绝不编造）。
"""

import json
import math
import os
import re
import sys

try:  # stdout 必须是 UTF-8，避免中文在 GBK 控制台下被打碎
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
PLUGIN_ROOT = os.path.dirname(SCRIPTS_DIR)
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)

from schematic_fmt import fmt_si  # noqa: E402  （B2：唯一实现，禁止本地再写一份）


def _prepare_path():
    """把随包依赖目录插到 sys.path 前面（.pylibs 里放了 schemdraw）。"""
    extra = os.environ.get("SCHEMATIC_PYLIB")
    candidates = [item for item in extra.split(os.pathsep) if item] if extra else []
    candidates.append(os.path.join(PLUGIN_ROOT, ".pylibs"))
    for path in candidates:
        if path and os.path.isdir(path) and path not in sys.path:
            sys.path.insert(0, path)
    # Z1-B：circuitikz 通道要 import tools/ 下的 tikz_emit / tikz_toolchain
    tools_dir = os.path.join(PLUGIN_ROOT, "tools")
    if os.path.isdir(tools_dir) and tools_dir not in sys.path:
        sys.path.insert(0, tools_dir)


_prepare_path()

# v1.7.1 B：matplotlib 延迟 import——schematic.py 是 viz_schematic（mpl backend）
# 专用命令行，但模块本身可能被别的模块 import（比如 schematic_v2 之前走
# 这里 parse_value）。让它能被 import 不炸，真正需要 mpl 时再 import。
_MPL_HAS = None
_MPL_ERR = None


def _ensure_mpl():
    """mpl backend 真需要 matplotlib 时才 import；circuitikz 通道不会走到这里。"""
    global _MPL_HAS, _MPL_ERR
    if _MPL_HAS is True:
        return True
    if _MPL_HAS is False:
        return False
    try:
        import matplotlib  # noqa: F401
        _MPL_HAS = True
        return True
    except Exception as exc:  # pragma: no cover - 只在降级解释器发生
        _MPL_HAS = False
        _MPL_ERR = exc
        return False


def _mpl_must(backend_hint="auto"):
    """调用点：mpl backend 渲染必须有 matplotlib。"""
    if not _ensure_mpl():
        raise SpecError(
            "viz_schematic 需要 matplotlib 渲染后端，该解释器没有 matplotlib（%s）。"
            "电路图没有 Pillow 降级路径（符号绘制无法降级成像素画），"
            "请用带 matplotlib 的解释器（backend=%s 时触发）"
            % (_MPL_ERR, backend_hint))

import figure as _fig  # noqa: E402  字体链/配色与 viz_figure 同源（复用，不另立一套）

# v1.10.0 T2（D6）：schemdraw 只在 mpl 兼容通道用，顶层 import 要 0.74s。
# circuitikz 主通道（auto 的默认路径）改为延迟加载——冷启动少 0.7s。
schemdraw = None
elm = None


def _ensure_schemdraw():
    global schemdraw, elm
    if schemdraw is None:
        import schemdraw as _sd
        import schemdraw.elements as _elm
        schemdraw, elm = _sd, _elm
    return schemdraw

RED = "#d93025"          # MNA 标注用醒目红
INK = "#1a1a1a"          # 元件/导线主色（与 viz_figure 深灰墨色一致）
CELL = 3.0               # 一个布局格 = schemdraw 默认 unit（元件本体 1 格、引线各 1 格）

# 元件注册表：type -> schemdraw 类名（2 端口）；3 端口在 TERMINAL_NAMES
TWO_TERM = {"R": "Resistor", "C": "Capacitor", "L": "Inductor2", "D": "Diode",
            "V": "SourceV", "VAC": "SourceSin", "I": "SourceI"}
TERMINAL_NAMES = {
    "Q": ["collector", "base", "emitter"],
    "M": ["drain", "gate", "source"],
    "U": ["in1", "in2", "out"],
}
TYPE_NAMES = {"R": "电阻", "C": "电容", "L": "电感", "D": "二极管", "V": "直流电压源",
              "VAC": "交流电压源", "I": "电流源", "Q": "三极管", "M": "MOS 管", "U": "理想运放"}
VALUE_UNITS = {"R": "Ω", "C": "F", "L": "H", "V": "V", "VAC": "V", "I": "A"}
GROUND_NAMES = {"0", "gnd", "ground", "地"}


class SpecError(Exception):
    """spec/网表非法（可读中文原因）。"""


class BackendUnsupported(Exception):
    """元件在指定后端未实现（v1.8.8 S2）：返回机器可读码 + 指路，不抛解析器异常。"""

    def __init__(self, code, message, hint):
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint


# ---------------------------------------------------------------------------
# 值解析与显示（SI 词头）
# ---------------------------------------------------------------------------
_PREFIX = {"T": 1e12, "G": 1e9, "M": 1e6, "k": 1e3, "K": 1e3, "m": 1e-3,
           "u": 1e-6, "μ": 1e-6, "n": 1e-9, "p": 1e-12, "f": 1e-15}
_VALUE_RE = re.compile(
    r"^\s*(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*([TGMkKmuμnpf])?"
    r"\s*(Ω|ohm|欧|V|伏|A|安|F|法|H|亨|s|S)?\s*$")


def parse_value(raw, what):
    """数字或 "1k"/"4.7uF"/"10mV" 形式的字符串 → float。非法给可读错误。"""
    if raw is None:
        raise SpecError("%s 缺少 value（数值或 \"1k\"/\"4.7u\" 这类带词头字符串）" % what)
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        value = float(raw)
    elif isinstance(raw, str):
        matched = _VALUE_RE.match(raw)
        if not matched:
            raise SpecError("%s 的 value=%r 看不懂：请给数字或 数字+SI词头(+单位) "
                            "（如 1000、\"1k\"、\"4.7u\"、\"10mV\"；注意 m=毫、M=兆）" % (what, raw))
        value = float(matched.group(1)) * _PREFIX.get(matched.group(2) or "", 1.0)
    else:
        raise SpecError("%s 的 value 类型应是数字或字符串，收到 %r" % (what, raw))
    if not math.isfinite(value):
        raise SpecError("%s 的 value 不是有限数" % what)
    return value


def _xy(raw, what):
    """[x, y] 数字对 → (float, float)。非法给可读错误。"""
    if (not isinstance(raw, (list, tuple)) or len(raw) != 2
            or not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in raw)):
        raise SpecError("%s 要是 [x, y] 数字对，收到 %r" % (what, raw))
    return (float(raw[0]) * CELL, float(raw[1]) * CELL)


# ---------------------------------------------------------------------------
# 结果容器（与 ee.py/semi.py 同款：checks 全量返回，FAIL 不静默）
# ---------------------------------------------------------------------------
class Result:
    def __init__(self, op):
        self.op = op
        self.data = {}
        self.steps = []
        self.checks = []
        self.warnings = []

    def check(self, name, passed, note=""):
        self.checks.append({"name": name, "pass": bool(passed), "note": note})

    def failed(self):
        return [item for item in self.checks if not item["pass"]]

    def to_dict(self):
        out = {"ok": not self.failed(), "op": self.op, "data": self.data,
               "steps": self.steps, "checks": self.checks}
        if self.warnings:
            out["warnings"] = self.warnings
        return out


# ---------------------------------------------------------------------------
# 网表解析与防呆
# ---------------------------------------------------------------------------
def resolve_ground(spec, elements):
    """显式 ground 优先；否则自动认 0/gnd/ground/地；认不出返回 None（只提示，不猜）。"""
    explicit = spec.get("ground")
    all_nodes = {node for element in elements for node in element["nodes"]}
    if explicit is not None:
        ground = str(explicit)
        if ground not in all_nodes:
            raise SpecError("ground=%r 不在网表节点里（现有：%s）"
                            % (ground, "、".join(sorted(all_nodes))))
        return ground
    for node in sorted(all_nodes):
        if node.strip().lower() in GROUND_NAMES:
            return node
    return None


def parse_netlist(spec, result):
    raw = spec.get("netlist")
    if not isinstance(raw, list) or not raw:
        raise SpecError("netlist 需要 元件数组（每项含 type/name/nodes/value，"
                        "例：{\"type\":\"R\",\"name\":\"R1\",\"nodes\":[\"1\",\"2\"],\"value\":1000}）")
    elements = []
    seen_names = set()
    for idx, item in enumerate(raw):
        if not isinstance(item, dict):
            raise SpecError("netlist[%d] 必须是对象（含 type/name/nodes/value）" % idx)
        etype = str(item.get("type") or "").strip().upper()
        if etype not in TYPE_NAMES:
            raise SpecError("netlist[%d] 未知元件类型 %r；支持：%s"
                            % (idx, item.get("type"), "、".join(sorted(TYPE_NAMES))))
        nterm = 2 if etype in TWO_TERM else 3
        nodes = [str(node) for node in (item.get("nodes") or [])]
        if len(nodes) != nterm:
            raise SpecError("netlist[%d]（%s %s）需要 %d 个节点，收到 %d 个 %r"
                            % (idx, etype, item.get("name"), nterm, len(nodes), item.get("nodes")))
        if nterm == 2 and nodes[0] == nodes[1]:
            raise SpecError("netlist[%d]（%s）的两个节点不能相同" % (idx, item.get("name") or etype))
        name = str(item.get("name") or ("%s%d" % (etype, idx + 1)))
        if name in seen_names:
            raise SpecError("元件名重复：%s（names 必须唯一，标注/复核都靠它对号）" % name)
        seen_names.add(name)
        value = None
        if etype in VALUE_UNITS:
            value = parse_value(item.get("value"), "netlist[%d]（%s %s）" % (idx, etype, name))
            if etype == "R" and value <= 0:
                raise SpecError("%s 的电阻值必须 > 0，收到 %r" % (name, value))
            if etype in ("C", "L") and value < 0:
                raise SpecError("%s 的 %s 值必须 ≥ 0，收到 %r" % (name, TYPE_NAMES[etype], value))
            if etype in ("V", "VAC") and abs(value) > 1000.0:
                result.warnings.append(
                    "量级哨兵：%s 电压 |%s V| 超过 1000 V，常见作业窗在 mV~百 V——"
                    "请检查单位/词头（m=毫 与 M=兆 别混）" % (name, fmt_si(value, "V")))
            if etype == "I" and abs(value) > 100.0:
                result.warnings.append(
                    "量级哨兵：%s 电流 |%s A| 超过 100 A，请检查单位/词头（mA 与 MA）"
                    % (name, fmt_si(value, "A")))
        parsed = {"type": etype, "name": name, "nodes": nodes, "value": value,
                  "polarity": str(item.get("polarity") or "").strip().lower()}
        if etype == "Q" and (item.get("pnp") or "pnp" in parsed["polarity"] or "pnp" in name.lower()):
            parsed["polarity"] = "pnp"
        if etype == "M" and (item.get("pmos") or "pmos" in parsed["polarity"] or "pmos" in name.lower()):
            parsed["polarity"] = "pmos"
        if item.get("at") is not None:
            parsed["at"] = _xy(item["at"], "netlist[%d]（%s）的 at" % (idx, name))
        if item.get("via") is not None:
            parsed["via"] = _xy(item["via"], "netlist[%d]（%s）的 via" % (idx, name))
        elements.append(parsed)

    # 连通性：并查集。不连通 = "节点不闭合"，给可读错误并列出孤岛。
    parent = {}

    def find(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for element in elements:
        first = find(element["nodes"][0])
        for node in element["nodes"][1:]:
            parent[find(node)] = first
    islands = {}
    for node in sorted(parent):
        islands.setdefault(find(node), []).append(node)
    if len(islands) > 1:
        groups = ["{" + "、".join(members) + "}" for members in islands.values()]
        raise SpecError("网表不连通（%d 个孤岛）：%s —— 孤岛之间没有元件相连，"
                        "请补线或检查节点名拼写（大小写/空格都算不同节点）"
                        % (len(islands), " 与 ".join(groups)))

    # 悬空检测：度=1 的非地节点（地是参考点，度 1 合法）
    degree = {}
    for element in elements:
        for node in element["nodes"]:
            degree[node] = degree.get(node, 0) + 1
    ground = resolve_ground(spec, elements)
    dangling = sorted(node for node, deg in degree.items() if deg == 1 and node != ground)
    if dangling:
        if spec.get("open_ports"):
            result.warnings.append("open_ports=true：这些节点是开路端（只连一个元件）：%s"
                                   % "、".join(dangling))
        else:
            node = dangling[0]
            owner = next(element for element in elements if node in element["nodes"])
            raise SpecError(
                "节点 %r 只连了 %s 一个元件（悬空/开路）。请补上负载或连线；"
                "若它确实是开路端口（如放大器输出空接），给 spec 加 \"open_ports\": true 放行"
                "（会以警告而非错误记录）" % (node, owner["name"]))
    return elements, ground


# ---------------------------------------------------------------------------
# 布局：① 单环→矩形（教科书画法）② 显式坐标（非单环必须给）
# ---------------------------------------------------------------------------
def _cycle_order(elements, ground):
    """所有节点度=2 的 2 端口回路 → 从地（或任一节点）出发的环序；非环返回 None。"""
    degree = {}
    for element in elements:
        for node in element["nodes"]:
            degree[node] = degree.get(node, 0) + 1
    if any(degree[node] != 2 for node in degree):
        return None
    if ground is None:
        ground = elements[0]["nodes"][0]
    touching = [element for element in elements if ground in element["nodes"]]
    if not touching:
        return None
    order = []
    used = set()
    current = ground
    while len(order) < len(elements):
        nxt = next((element for element in touching if id(element) not in used), None) \
            if not order else \
            next((element for element in elements
                  if current in element["nodes"] and id(element) not in used), None)
        if nxt is None:
            return None
        used.add(id(nxt))
        order.append(nxt)
        current = nxt["nodes"][1] if nxt["nodes"][0] == current else nxt["nodes"][0]
        touching = []
    return order if current == ground else None


def _plan_cycle(order, ground):
    """环序元件摆矩形：左侧竖放、顶部横放、右侧竖放、末位元件收口到底部地轨。
    返回 (node_xy, route_override, extra_wires)。"""
    k = len(order)
    side = max(1, round((k - 1) / 3.0))
    left = min(side, max(1, (k - 1) // 2))
    right = min(max(1, (k - 1) - 2 * left), k - 2) if k >= 3 else 0
    right = min(right, left)  # 右侧下行不能越过地平面（y≥0）
    top = (k - 1) - left - right
    if top < 1:  # 顶部至少 1 个：右侧让位
        right = max(0, (k - 1) - left - 1)
        top = (k - 1) - left - right
    x_right = CELL * top
    y_top = CELL * left
    node_xy = {}
    node_xy[ground] = (0.0, 0.0)
    current = ground
    # 左侧竖放（向上）
    for i in range(left):
        nxt = order[i]["nodes"][1] if order[i]["nodes"][0] == current else order[i]["nodes"][0]
        node_xy.setdefault(nxt, (0.0, CELL * (i + 1)))
        current = nxt
    # 顶部横放（向右）
    for j in range(top):
        element = order[left + j]
        nxt = element["nodes"][1] if element["nodes"][0] == current else element["nodes"][0]
        node_xy.setdefault(nxt, (CELL * (j + 1), y_top))
        current = nxt
    # 右侧竖放（向下）
    for m in range(right):
        element = order[left + top + m]
        nxt = element["nodes"][1] if element["nodes"][0] == current else element["nodes"][0]
        node_xy.setdefault(nxt, (x_right, y_top - CELL * (m + 1)))
        current = nxt
    # 末位元件收口：从当前节点垂落到 (x_right, 0)，再沿地轨回到地
    last = order[-1]
    rail_pt = (x_right, 0.0)
    node_xy.setdefault(current, rail_pt)
    extra_wires = []
    if current != ground and node_xy[current] != (0.0, 0.0):
        extra_wires.append((rail_pt, (0.0, 0.0)))
    route_override = {last["name"]: (node_xy[current] if node_xy[current] != rail_pt else rail_pt,
                                     (0.0, 0.0) if node_xy[current] == rail_pt else rail_pt)}
    return node_xy, route_override, extra_wires


def _badge_position(term_pts, all_pts, taken):
    """器件符号位置（没给 at 时）：端子质心向"背离全图质心"方向推出，螺旋避让。"""
    center_all = (sum(p[0] for p in all_pts) / len(all_pts),
                  sum(p[1] for p in all_pts) / len(all_pts))
    cx = sum(p[0] for p in term_pts) / len(term_pts)
    cy = sum(p[1] for p in term_pts) / len(term_pts)
    dx, dy = cx - center_all[0], cy - center_all[1]
    norm = math.hypot(dx, dy)
    if norm < 1e-9:
        dx, dy, norm = 1.0, 0.0, 1.0
    ux, uy = dx / norm, dy / norm
    directions = [(ux, uy),
                  (ux * 0.5 - uy * 0.866, uy * 0.5 + ux * 0.866),
                  (ux * 0.5 + uy * 0.866, uy * 0.5 - ux * 0.866),
                  (-ux, -uy), (-uy, ux), (uy, -ux)]
    best, best_clear = None, -1.0
    for radius in (2.2, 3.2, 4.2):
        for sx, sy in directions:
            candidate = (cx + sx * radius * CELL, cy + sy * radius * CELL)
            clear = min((math.hypot(candidate[0] - p[0], candidate[1] - p[1])
                         for p in taken), default=99.0)
            if clear >= 2.0 * CELL:
                return candidate
            if clear > best_clear:
                best, best_clear = candidate, clear
    return best


def plan_layout(elements, ground, spec, result):
    """返回 (node_xy, device_plans, route_override, extra_wires, element_offsets)。"""
    # 同节点对并联（两个 2 端口元件两端完全相同）：符号会叠在一起 → 自动垂直偏移
    # 画成并列支路（第 1 条原位、第 2 条一侧、第 3 条另一侧交替）。
    pair_count = {}
    element_offsets = {}
    for element in elements:
        if element["type"] in TWO_TERM:
            key = frozenset(element["nodes"])
            if pair_count.get(key, 0) > 0:
                element_offsets[element["name"]] = pair_count[key]
            pair_count[key] = pair_count.get(key, 0) + 1

    hint = spec.get("nodes")
    if hint is not None:
        if not isinstance(hint, dict):
            raise SpecError("nodes 要是 {节点名: [x, y]} 的对象")
        all_nodes = sorted({node for element in elements for node in element["nodes"]})
        missing = [node for node in all_nodes if str(node) not in hint]
        if missing:
            raise SpecError("nodes 显式坐标缺这些节点：%s（每个网表节点都要有坐标；"
                            "坐标单位是格，1 格 ≈ 一个元件长度）" % "、".join(missing))
        node_xy = {}
        for node in all_nodes:
            node_xy[node] = _xy(hint[str(node)], "节点 %r 的坐标" % node)
        dupes = sorted({node for node, xy in node_xy.items()
                        if list(node_xy.values()).count(xy) > 1})
        if dupes:
            raise SpecError("这些节点的坐标重合：%s（重叠的节点画不出来）" % "、".join(dupes))
        device_plans = []
        taken = list(node_xy.values())
        for element in [item for item in elements if item["type"] in TERMINAL_NAMES]:
            if element.get("at") is not None:
                pos = element["at"]
            else:
                pos = _badge_position([node_xy[node] for node in element["nodes"]],
                                      list(node_xy.values()), taken)
            taken.append(pos)
            device_plans.append((element, pos))
        wires = []
        for idx, wire in enumerate(spec.get("wires") or []):
            if not isinstance(wire, dict) or "from" not in wire or "to" not in wire:
                raise SpecError("wires[%d] 要是 {\"from\":[x,y],\"to\":[x,y]}" % idx)
            wires.append((_xy(wire["from"], "wires[%d].from" % idx),
                          _xy(wire["to"], "wires[%d].to" % idx)))
        return node_xy, device_plans, {}, wires, element_offsets

    # ① 单环 → 矩形（教科书画法；只含 2 端口）
    if all(element["type"] in TWO_TERM for element in elements):
        cycle = _cycle_order(elements, ground)
        if cycle:
            node_xy, route_override, extra_wires = _plan_cycle(cycle, ground)
            return node_xy, [], route_override, extra_wires, element_offsets

    # ② 非单环又没给坐标：v1 不内置多支路正交布线器，硬自动画必然重叠——明确拒绝并指路
    raise SpecError(
        "该网表不是单环结构（存在度≠2 的节点），自动布局只对单环回路（分压/串联回路）生效；"
        "多支路电路请给 spec.nodes 显式坐标（{\"节点名\": [x, y]}，1 格 ≈ 一个元件长度，"
        "三端器件可另给元件级 \"at\":[x,y] 摆符号位、2 端口可给 \"via\":[x,y] 定走线拐点、"
        "spec.wires 画地轨）——照着原图布局给坐标即可，教材级效果由坐标保证")


# ---------------------------------------------------------------------------
# 绘制
# ---------------------------------------------------------------------------
def build_element(item, p_from, p_to):
    """两端口元件：按极性约定选绘制方向，返回 (element, label_text)。

    源类（V/VAC/I，schemdraw 的 Source 默认 theta=90）不能用 .at().to()：
    方向非竖直时 .to() 会被默认 theta 吞掉、画到错误位置——必须 at + theta + length
    显式定方向与长度（实测踩过：CE 图的 VCC 横跨地轨时被画成竖直漂移）。
    """
    cls = getattr(elm, TWO_TERM[item["type"]])
    label = item["name"]
    if item["value"] is not None:
        label = "%s\n%s" % (item["name"], fmt_si(item["value"], VALUE_UNITS.get(item["type"], "")))
    element = cls()
    if item["type"] in ("V", "VAC", "I"):
        if item["type"] in ("V", "VAC"):
            # schemdraw 的源 + 号在绘制方向末端；ee 约定正极在 nodes[0]（p_from 侧）
            # → 从 p_to 画向 p_from，+ 落在 p_from
            start, end = p_to, p_from
        else:
            # 电流源箭头指向绘制末端 = nodes[1]
            start, end = p_from, p_to
        dx, dy = end[0] - start[0], end[1] - start[1]
        element = element.at(start).theta(math.degrees(math.atan2(dy, dx))).length(math.hypot(dx, dy))
    else:
        element = element.at(p_from).to(p_to)
    return element, label


def _two_term_segments(item, p_from, p_to, element_offsets):
    """二端口元件的走线规划：返回 (导线段列表, 本体起点, 本体终点)。

    供渲染（draw_two_term）与几何 lint（D4）共用——lint 看到的必须就是画出来的，
    两套各写一遍必然漂移。
    """
    segments = []
    via = item.get("via")
    if via is not None:
        if via == p_from or via == p_to:
            raise SpecError("元件 %s 的 via 与端点重合" % item["name"])
        segments.append((p_from, via))
        body_from, body_to = via, p_to
        if body_from[0] != body_to[0] and body_from[1] != body_to[1]:
            raise SpecError("元件 %s 的 via=%r 到终点 %r 不在水平/垂直线上："
                            "本体段必须对齐（把 via 放在终点正上/正左方）"
                            % (item["name"], via, p_to))
        return segments, body_from, body_to
    offset_n = element_offsets.get(item["name"], 0)
    if offset_n:
        dx, dy = p_to[0] - p_from[0], p_to[1] - p_from[1]
        length = math.hypot(dx, dy) or 1.0
        sign = 1.0 if offset_n % 2 else -1.0
        magnitude = (offset_n + 1) // 2
        shift = sign * magnitude * 0.9 * CELL
        a2 = (p_from[0] + shift * (-dy / length), p_from[1] + shift * (dx / length))
        b2 = (p_to[0] + shift * (-dy / length), p_to[1] + shift * (dx / length))
        segments.append((p_from, a2))
        segments.append((b2, p_to))
        p_from, p_to = a2, b2
    if p_from[0] == p_to[0] or p_from[1] == p_to[1]:
        return segments, p_from, p_to
    mid = (p_to[0], p_from[1])
    segments.append((p_from, mid))
    return segments, mid, p_to


def _seg_cross(p1, p2, p3, p4):
    """严格线段相交（共点/共线不算，避免把正常接点当交叉）。"""

    def orient(a, b, c):
        return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])

    d1 = orient(p3, p4, p1)
    d2 = orient(p3, p4, p2)
    d3 = orient(p1, p2, p3)
    d4 = orient(p1, p2, p4)
    return ((d1 > 0) != (d2 > 0)) and ((d3 > 0) != (d4 > 0))


def _pt_seg_dist(pt, a, b):
    """点到线段最近距离（欧氏）。"""
    ax, ay = a
    bx, by = b
    px, py = pt
    dx, dy = bx - ax, by - ay
    len_sq = dx * dx + dy * dy
    if len_sq <= 0:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / len_sq))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def layout_lint(node_xy, elements, device_plans, route_override, extra_wires,
                element_offsets, voltages, currents, result):
    """D4：布局几何 lint——引脚悬空 / 元件重叠 / 标注压线，至少 warning。

    只报问题，不改变 ok（几何上「交叉」可能是合法的跳线，lint 判不了意图），
    但把每一条写进 warnings（带「严重」前缀）与 data.layout_lint，让调用方看得见。
    阈值单位是 schemdraw 坐标（1 格 = CELL = 3.0）；0.10 格 ≈ 十几个像素量级。
    """
    findings = []
    # 收集所有将画出的几何：二端口导线段 + 本体段、三端器件引脚线（节点→符号锚点）、
    # 附加导线、地符号位。器件符号本体用 badge 为中心的近似圆（半径 0.75 格）。
    seg_owner = []          # (p1, p2, 属主说明, is_body)
    for item in [element for element in elements if element["type"] in TWO_TERM]:
        p_from = node_xy[item["nodes"][0]]
        p_to = node_xy[item["nodes"][1]]
        override = route_override.get(item["name"])
        if override:
            p_from, p_to = override
        try:
            segments, body_from, body_to = _two_term_segments(item, p_from, p_to, element_offsets)
        except SpecError:
            continue  # 走线非法由绘制阶段报错，lint 不抢
        for seg in segments:
            seg_owner.append((seg[0], seg[1], "%s（引线）" % item["name"], False))
        seg_owner.append((body_from, body_to, "%s（本体）" % item["name"], True))
    for idx, (wire_from, wire_to) in enumerate(extra_wires):
        seg_owner.append((wire_from, wire_to, "附加导线[%d]" % idx, False))

    # 1) 重合/交叉：本体段 vs 其它段严格相交 → 走线压在元件上（D4 实测的 RB 压集电极走线）
    for i in range(len(seg_owner)):
        p1, p2, owner1, is_body1 = seg_owner[i]
        for j in range(i + 1, len(seg_owner)):
            p3, p4, owner2, is_body2 = seg_owner[j]
            if owner1.split("（")[0] == owner2.split("（")[0]:
                continue  # 同一元件的引线与本体相交是正常的
            if _seg_cross(p1, p2, p3, p4):
                level = "严重" if (is_body1 or is_body2) else "提示"
                findings.append(
                    "%s：走线交叉——%s 与 %s 相交（若两线本应相连请给同名节点；"
                    "不相连请错开坐标或用 via 绕行）" % (level, owner1, owner2))

    # 2) 元件本体/走线穿过器件符号（badge 近似圆，半径 0.75 格）
    for element, badge_xy in device_plans:
        radius = 0.75 * CELL
        for p1, p2, owner, _is_body in seg_owner:
            if owner.startswith(element["name"] + "（"):
                continue
            # 圆与线段相交的粗判：最近距离 < 半径且垂足在线段内
            if _pt_seg_dist(badge_xy, p1, p2) < radius:
                findings.append(
                    "严重：走线穿过器件符号——%s 距 %s 符号位过近（< %.1f 格），"
                    "请挪动该器件的 at 或调整 nodes 坐标" % (owner, element["name"], radius / CELL))
                break

    # 3) 标注压线：节点电压标注在 node 上方 0.35 格处（渲染代码的 ofst），
    #    文字盒高 ~0.35 格、宽 ~0.22×字数；与任何非自身节点的段距离 < 0.10 格 → 压线
    for node in sorted(voltages):
        base = node_xy.get(node)
        if base is None:
            continue
        text = "%s = %s V" % (node, fmt_si(voltages[node], ""))
        anchor = (base[0], base[1] + 0.35)
        half_w = max(0.3, 0.11 * len(text))
        box = [(anchor[0] - half_w, anchor[1] - 0.14), (anchor[0] + half_w, anchor[1] + 0.21)]
        for p1, p2, owner, _body in seg_owner:
            for corner in box:
                if _pt_seg_dist(corner, p1, p2) < 0.10:
                    findings.append(
                        "提示：标注压线——节点 %r 的电压标注与 %s 距离 < 0.10 格，"
                        "文字可能压在走线上（给该节点挪坐标或加高标注）" % (node, owner))
                    break
            else:
                continue
            break

    # 4) 引脚悬空：三端器件的引脚线终点若既不是节点、也不是其它段的端点 → 悬空
    #    （渲染时引脚线一定画到锚点，这里检查的是锚点附近的连通性）
    node_set = list(node_xy.values())
    endpoints = set()
    for p1, p2, _o, _b in seg_owner:
        endpoints.add((round(p1[0], 6), round(p1[1], 6)))
        endpoints.add((round(p2[0], 6), round(p2[1], 6)))
    for element, _badge in device_plans:
        for node_name in element["nodes"]:
            pt = node_xy.get(node_name)
            if pt is None:
                continue
            key = (round(pt[0], 6), round(pt[1], 6))
            if key not in endpoints:
                findings.append(
                    "严重：节点 %r 没有任何走线端点落在它上面（引脚悬空）——"
                    "请检查该节点坐标是否与连线端点一致" % node_name)

    if findings:
        result.warnings.extend(["布局 lint：%s" % item for item in findings[:12]])
        if len(findings) > 12:
            result.warnings.append("布局 lint：还有 %d 条几何问题未逐条列出" % (len(findings) - 12))
    # 注意：不在这里写 result.data —— render 末尾会整体替换 data，统计量由调用方合并
    return findings


def render(spec):
    if not isinstance(spec, dict):
        raise SpecError("spec 必须是 JSON 对象")
    result = Result("schematic")
    out = spec.get("out")
    if not out or not isinstance(out, str):
        raise SpecError("spec 缺少 out（输出 .png 路径）")
    if os.path.splitext(out)[1].lower() != ".png":
        raise SpecError("out 必须是 .png（同名 .svg 会自动一并生成）")

    elements, ground = parse_netlist(spec, result)
    node_xy, device_plans, route_override, extra_wires, element_offsets = \
        plan_layout(elements, ground, spec, result)

    # ---- 标注解析（annotate 直给 + ee_result 抽取；都不编造）----
    voltages = {}
    currents = {}
    ee = spec.get("ee_result")
    if ee is not None:
        if not isinstance(ee, dict):
            raise SpecError("ee_result 要是 ee_analyze 的完整返回 JSON")
        data = ee.get("data") or {}
        ee_volts = data.get("voltages")
        ee_elems = data.get("elements")
        if isinstance(ee_volts, dict):
            for node, value in ee_volts.items():
                try:
                    voltages[str(node)] = float(value)
                except (TypeError, ValueError):
                    result.warnings.append("ee_result 的节点电压 %r=%r 不是数，已跳过" % (node, value))
        if isinstance(ee_elems, list):
            for branch in ee_elems:
                if isinstance(branch, dict) and branch.get("name") is not None \
                        and isinstance(branch.get("current"), (int, float)):
                    currents[str(branch["name"])] = float(branch["current"])
        if ee_volts is None and ee_elems is None:
            result.warnings.append("ee_result 里没找到 data.voltages / data.elements ——"
                                   "确认给的是 ee_analyze op=mna 的完整返回（原样传入即可）")
    annotate = spec.get("annotate")
    if annotate is not None:
        if not isinstance(annotate, dict):
            raise SpecError("annotate 要是 {\"voltages\":{...},\"currents\":{...}} 或直接 {节点: 电压}")
        direct_v = annotate.get("voltages")
        direct_i = annotate.get("currents")
        if direct_v is None and direct_i is None and \
                all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in annotate.values()):
            direct_v = annotate  # 宽限：{节点: 电压} 直给
        if isinstance(direct_v, dict):
            for node, value in direct_v.items():
                try:
                    voltages[str(node)] = float(value)
                except (TypeError, ValueError):
                    result.warnings.append("annotate 的电压 %r=%r 不是数，已跳过" % (node, value))
        if isinstance(direct_i, dict):
            for name, value in direct_i.items():
                try:
                    currents[str(name)] = float(value)
                except (TypeError, ValueError):
                    result.warnings.append("annotate 的电流 %r=%r 不是数，已跳过" % (name, value))

    known_nodes = set(node_xy)
    for node in sorted(set(voltages) - known_nodes):
        result.warnings.append("标注引用了网表里不存在的节点 %r —— 已忽略（不编造）" % node)
        voltages.pop(node, None)
    known_names = {element["name"] for element in elements}
    for name in sorted(set(currents) - known_names):
        result.warnings.append("标注引用了网表里不存在的元件 %r —— 已忽略（不编造）" % name)
        currents.pop(name, None)

    # D4：布局几何 lint（引脚悬空 / 走线交叉 / 元件重叠 / 标注压线 → 至少 warning）
    lint_findings = layout_lint(node_xy, elements, device_plans, route_override, extra_wires,
                                element_offsets, voltages, currents, result)

    # ---- 画布与风格（复用 viz_figure 字体链）----
    # v1.7.1 B：mpl 只在这里用——延迟 import，让 circuitikz 通道（3.12 无 mpl）能 import 此模块
    _mpl_must("mpl-grid")  # noqa: F821 —— 模块级定义在上面
    import matplotlib  # noqa: E402
    matplotlib.use("Agg")
    from matplotlib import rcParams  # noqa: E402
    _fontset, family, usetex, font_notes = _fig.resolve_math_options(spec, matplotlib)
    rcParams["font.family"] = family
    rcParams["font.sans-serif"] = family
    rcParams["axes.unicode_minus"] = False
    if font_notes:
        result.warnings.extend(font_notes)
    if usetex:
        result.warnings.append("schematic 不走 LaTeX 排版（latex 设置被忽略），文字用直排/mathtext")
    schemdraw.config(font=family[0] if family else "sans-serif",
                     fontsize=11, lw=1.6, color=INK)

    drawing = schemdraw.Drawing()
    try:  # B2 白底：显式设 figure 背景色（schemdraw.save 不接受 facecolor 参数）
        drawing.fig.patch.set_facecolor("white")
        if getattr(drawing, "ax", None) is not None:
            drawing.ax.set_facecolor("white")
    except Exception:
        pass
    drawn = []

    # 三端器件：符号放在 at（或自动挑选的空位），端子节点与符号锚点之间用引线相连
    for element, badge_xy in device_plans:
        term_names = TERMINAL_NAMES[element["type"]]
        if element["type"] == "Q":
            cls_name = "BjtPnp" if element["polarity"] == "pnp" else "BjtNpn"
        elif element["type"] == "M":
            cls_name = "PMos" if element["polarity"] == "pmos" else "NMos"
        else:
            cls_name = "Opamp"
        symbol = getattr(elm, cls_name)().at(badge_xy).anchor("center")
        symbol = symbol.label(element["name"], fontsize=11)
        placed = drawing.add(symbol)
        anchors = placed.absanchors
        for idx, term in enumerate(term_names):
            point = anchors.get(term)
            if point is None:
                raise SpecError("schemdraw %s 没有锚点 %r（版本不兼容？）" % (cls_name, term))
            term_xy = (float(point[0]), float(point[1]))
            node_pt = node_xy[element["nodes"][idx]]
            if term_xy != node_pt:
                drawing.add(elm.Line().at(node_pt).to(term_xy))
        drawn.append(element["type"])

    # 二端口元件（对齐直画；否则 L 形走线；并联支路垂直偏移；via 可自定义拐点）
    def draw_two_term(item, p_from, p_to):
        if p_from == p_to:
            raise SpecError("元件 %s 的两个端点坐标重合 %r ——请调整 nodes 坐标"
                            % (item["name"], p_from))
        segments, body_from, body_to = _two_term_segments(item, p_from, p_to, element_offsets)
        for seg_from, seg_to in segments:
            if seg_from != seg_to:
                drawing.add(elm.Line().at(seg_from).to(seg_to))
        element_obj, label = build_element(item, body_from, body_to)
        element_obj = element_obj.label(label, loc="top", fontsize=10)
        current = currents.get(item["name"])
        if current is not None:
            element_obj = element_obj.label("%s %s" % (item["name"], fmt_si(current, "A")),
                                            loc="bottom", color=RED, fontsize=10)
        drawing.add(element_obj)
        drawn.append(item["type"])

    for item in [element for element in elements if element["type"] in TWO_TERM]:
        p_from = node_xy[item["nodes"][0]]
        p_to = node_xy[item["nodes"][1]]
        override = route_override.get(item["name"])
        if override:
            p_from, p_to = override
        draw_two_term(item, p_from, p_to)
    for wire_from, wire_to in extra_wires:
        if wire_from != wire_to:
            drawing.add(elm.Line().at(wire_from).to(wire_to))

    # 地符号
    if ground is not None:
        drawing.add(elm.Ground().at(node_xy[ground]))

    # 节点圆点：只画度 ≥3 的真实接点（B2 几何规则：2 度拐点一律不画；
    # 被标注节点也不再补点——标注不等于多一条支路）
    degree = {}
    for element in elements:
        for node in element["nodes"]:
            degree[node] = degree.get(node, 0) + 1
    junctions = {node for node, deg in degree.items() if deg >= 3}
    for node in sorted(junctions):
        drawing.add(elm.Dot().at(node_xy[node]))

    # 红色节点电压标注
    for node in sorted(voltages):
        drawing.add(elm.Label().at(node_xy[node]).label(
            "%s = %s" % (node, fmt_si(voltages[node], "V")),
            loc="top", ofst=(0, 0.35), color=RED, fontsize=11))

    # 标题
    title = spec.get("title")
    if title:
        xs = [xy[0] for xy in node_xy.values()]
        ys = [xy[1] for xy in node_xy.values()]
        drawing.add(elm.Label().at((sum(xs) / len(xs), max(ys) + 1.6)).label(
            str(title), fontsize=13, color=INK))

    # ---- 落盘：PNG（高分辨率）+ SVG（矢量）----
    out_dir = os.path.dirname(os.path.abspath(out))
    if out_dir and not os.path.isdir(out_dir):
        os.makedirs(out_dir, exist_ok=True)
    dpi = 110.0 * float(spec.get("dpi_scale") or 2.0)
    svg_path = os.path.splitext(out)[0] + ".svg"
    try:
        # 白底导出：transparent=False + figure 白底（见上）
        drawing.save(out, dpi=dpi, transparent=False)
        drawing.save(svg_path, transparent=False)
    except Exception as exc:
        raise SpecError("渲染失败（%s: %s）——常见原因是 schemdraw 与 matplotlib 版本不兼容，"
                        "请跑 node tools/doctor.mjs 看环境" % (type(exc).__name__, exc))

    if not os.path.exists(out) or os.path.getsize(out) == 0:
        raise SpecError("渲染未生成有效文件：%s" % out)
    from PIL import Image
    with Image.open(out) as image:
        width_px, height_px = image.size

    result.check("网表连通（单连通分量）", True, "%d 个节点" % len(node_xy))
    result.check("元件全部绘出（绘制数 = 解析数）", len(drawn) == len(elements),
                 "解析 %d、绘制 %d" % (len(elements), len(drawn)))
    result.check("输出文件有效（PNG 非空且可回读尺寸）", width_px > 0 and height_px > 0,
                 "%dx%d px" % (width_px, height_px))
    if voltages or currents:
        result.check("MNA 标注全部对号（节点/元件都存在）", True,
                     "节点电压 %d 处、元件电流 %d 处" % (len(voltages), len(currents)))

    layout = "explicit" if spec.get("nodes") else "cycle-rectangle"
    result.data = {
        "elements": len(elements), "types": sorted(set(drawn)), "ground": ground,
        "annotated_voltages": len(voltages), "annotated_currents": len(currents),
        "layout": layout,
        "layout_lint": {"findings": len(lint_findings)},
        "note": "schemdraw 0.23（vendored）+ matplotlib 后端；网表约定 V 正极在 nodes[0]、"
                "Q=[c,b,e]、M=[d,g,s]、U=[in1(−反相),in2(+同相),out]；单环自动走矩形布局，多支路需 nodes "
                "显式坐标（配合元件级 at/via 与 spec.wires）；同节点对并联自动偏移成并列支路；"
                "布局 lint 会在 warnings 里报告悬空/交叉/压线（D4）",
        "note": "schemdraw 0.23（vendored）+ matplotlib 后端；网表约定 V 正极在 nodes[0]、"
                "Q=[c,b,e]、M=[d,g,s]、U=[in1(−反相),in2(+同相),out]；单环自动走矩形布局，多支路需 nodes "
                "显式坐标（配合元件级 at/via 与 spec.wires）；同节点对并联自动偏移成并列支路",
    }
    result.steps.append({"布局": layout, "元件数": len(elements), "地节点": ground or "（无）"})
    summary = result.to_dict()
    summary["backend"] = "schemdraw-matplotlib"
    summary["out"] = out
    summary["svg"] = svg_path
    summary["width"] = width_px
    summary["height"] = height_px
    summary["bytes"] = os.path.getsize(out)
    summary["kinds"] = sorted(set(drawn))
    return summary


def _needs_v2(spec):
    """v2 路由：新符号类型 / 显式 v2 能力 / 多支路无坐标自动布局。"""
    if spec.get("engine") == "v2":
        return True
    for key in ("variant", "struct", "curve", "waveform", "size_cm", "bus", "spec_version"):
        if key in spec:
            return True
    netlist = spec.get("netlist")
    if not isinstance(netlist, list) or not netlist:
        return False
    old_types = set(TYPE_NAMES.keys())
    try:
        import schematic_symbols as symbols
        known_new = set(symbols.REGISTRY.keys()) | set(symbols.P1_SLOTS.keys())
    except Exception:
        known_new = set()
    for item in netlist:
        etype = str((item or {}).get("type", "")).upper()
        if etype in old_types:
            continue
        if etype in known_new:
            return True
        if etype in ("G", "E", "F", "IC", "PORT", "BUS", "SUM", "BLOCK"):
            return True
        return False
    if not spec.get("nodes"):
        degree = {}
        all_two = True
        for item in netlist:
            etype = str((item or {}).get("type", "")).upper()
            all_two = all_two and etype in TWO_TERM
            for node in (item or {}).get("nodes") or []:
                degree[str(node)] = degree.get(str(node), 0) + 1
        if not (all_two and all(deg == 2 for deg in degree.values())):
            return True
    return False


# ---------------------------------------------------------------------------
# Z1-B：backend 路由（auto 默认 / mpl 现行为 / circuitikz 强制 TikZ 不降级）
# ---------------------------------------------------------------------------
def _requested_backend(spec):
    backend = str(spec.get("backend") or "auto").strip().lower()
    if backend not in ("auto", "mpl", "circuitikz"):
        raise SpecError("backend 只能是 auto / mpl / circuitikz，收到 %r" % backend)
    return backend


def _normalize_mpl_summary(result, spec):
    """v2 路由返回体补齐契约字段——此前缺 backend/out/bytes/kinds，
    index.js 拿到的是 undefined（Z1-B 一并修复，不许"一律写 schemdraw"）。"""
    result.setdefault("backend", "mpl-grid")
    result["out"] = spec["out"]
    try:
        result["bytes"] = os.path.getsize(spec["out"])
    except OSError:
        result["bytes"] = None
    netlist = spec.get("netlist") or []
    result.setdefault("kinds", sorted({str((item or {}).get("type", "")).upper()
                                       for item in netlist if isinstance(item, dict)}))
    return result


# v1.8.8 S2：mpl 兼容通道未实现的元件 → 明确拒绝（unsupported_in_backend），
# 不许落到 v1 parse_netlist 抛"未知元件类型"的解析器异常。
_MPL_UNSUPPORTED = {"J": "JFET"}


def _mpl_precheck(spec):
    for item in spec.get("netlist") or []:
        if not isinstance(item, dict):
            continue
        etype = str(item.get("type") or "").strip().upper()
        if etype in _MPL_UNSUPPORTED:
            raise BackendUnsupported(
                "unsupported_in_backend",
                "元件 %s（%s）在 mpl 兼容通道未实现，已拒绝渲染"
                % (etype, _MPL_UNSUPPORTED[etype]),
                "请使用默认通道 backend=circuitikz（JFET 在 mpl 兼容通道未实现）")


def _render_mpl(spec):
    """mpl 通道：v2 网格引擎优先（_needs_v2 决定），单环小图走 schemdraw v1。

    v1.8.0 D1 裁决：mpl 降级为"仅兼容、不进任何门"——只有显式 backend="mpl"
    才走到这里，且输出必须带兼容声明（质量低于主通道 circuitikz）。
    """
    _mpl_precheck(spec)
    _ensure_schemdraw()
    result = None
    if _needs_v2(spec):
        import schematic_v2
        result = _normalize_mpl_summary(schematic_v2.render(spec), spec)
    else:
        result = render(spec)
    result.setdefault("warnings", []).append(
        "兼容通道（mpl）：本图由降级渲染器输出，质量低于主通道 circuitikz "
        "（v1.8.0 D1 裁决：mpl 仅兼容、不进任何门；需要主通道质量请移除 "
        "backend=\"mpl\" 并确认 tectonic/tex-cache 在位）")
    return result


def _render_tikz_with_fallback(spec):
    """auto 路由（v1.8.0 F4/D1 裁决后）：auto = 主通道 circuitikz，失败大声报错。

    v1.7.9 行为是"任何走不通都退 mpl + warning"，实测就是删掉 tectonic 仍
    ok=true 出 mpl-grid 图（C4.3 失败大声 L1 红）。任务书 §4.3 明令"不许静默
    降级出图"，D1 裁决 mpl 降级为"仅兼容、不进任何门"——所以 auto 不再退 mpl：
      * 引擎缺失 → ToolchainError(tex_engine_missing)，ok=false + 修复提示；
      * 缓存缺失 → ToolchainError(tex_cache_missing)；
      * 表达性/编译失败 → 原样上抛（main 把 SpecError/V2Error/ToolchainError
        都转成 ok=false + 机器可读码），并在错误文案里提示显式 backend="mpl"
        可得兼容渲染。
    显式 backend="mpl" 是唯一的兼容通道入口（见 _render_mpl 的兼容声明）。
    """
    import schematic_tikz
    from tikz_toolchain import toolchain_status, ToolchainError

    status = toolchain_status()
    if not status["engine"]["path"]:
        # v1.12.0 §8.3：误设 $MECH_TECTONIC 时点明变量与修法（fail-loud 不变）。
        _hint = ""
        if status["engine"].get("source") == "env":
            _hint = ("（$MECH_TECTONIC 指向的文件不存在——unset 或修正路径即可"
                     "回退到 repo 内置引擎）")
        raise ToolchainError(
            "tex_engine_missing",
            "TikZ 引擎缺失：找不到 tectonic。%s请运行 tools/fetch_tectonic.py 安装，"
            "或显式传 backend=\"mpl\"（兼容通道，质量低于主通道）" % _hint,
            missing=["tectonic"])
    if not status["cache"]["has_bundles"]:
        raise ToolchainError(
            "tex_cache_missing",
            "TikZ 缓存缺失：tex-cache/bundles 不全。请运行 tools/fetch_tectonic.py 补齐，"
            "或显式传 backend=\"mpl\"（兼容通道，质量低于主通道）",
            missing=["tex-cache/bundles"])
    # 表达性问题 / 编译失败：原样上抛（不许静默降级出图）——
    # SpecError/V2Error/ToolchainError 由 main 统一转成 ok=false + 机器可读码
    return schematic_tikz.render(spec), None


def _is_multigate_digital(spec: dict) -> bool:
    """Kept for backwards diagnostics; native digital routing now handles them."""
    try:
        from schc.symbols.canonical import GATE_KINDS
    except Exception:  # noqa: BLE001
        return False
    netlist = spec.get("netlist")
    if not isinstance(netlist, list) or not netlist:
        return False
    kinds = [str(item.get("type") or "") for item in netlist
             if isinstance(item, dict)]
    gates = sum(1 for kind in kinds if kind in GATE_KINDS)
    return (gates >= 4
            and all(kind in GATE_KINDS or kind.lower() == "port"
                    for kind in kinds))


def main(argv):
    spec = None
    i = 0
    while i < len(argv):
        if argv[i] == "--spec" and i + 1 < len(argv):
            with open(argv[i + 1], "r", encoding="utf-8") as handle:
                spec = json.load(handle)
            i += 2
        elif argv[i] == "--spec-json" and i + 1 < len(argv):
            spec = json.loads(argv[i + 1])
            i += 2
        else:
            i += 1
    if spec is None:
        sys.stdout.write(json.dumps({"ok": False, "error": "缺少 --spec 或 --spec-json"},
                                    ensure_ascii=False))
        return 1
    try:
        # v1.11.0 M7：模板展开必须在路由之前——`_needs_v2` 要看到 netlist，
        # 且渲染层（circuitikz/mpl）都从 spec["netlist"] 起步。
        if spec.get("template") and not spec.get("_template_info"):
            import schematic_templates
            spec = schematic_templates.expand(spec)
        backend = _requested_backend(spec)
        _engine = str(spec.get("engine") or "").strip().lower()
        special = (isinstance(spec.get("struct"), dict)
                   or isinstance(spec.get("curve"), dict)
                   or isinstance(spec.get("waveform"), dict))
        _ext_engine = None
        if _engine:
            try:
                import drawing_registry
                _ext_engine = drawing_registry.get_registry().get_engine(_engine)
            except Exception:
                _ext_engine = None
        if special:
            # Z1-B：struct/curve/waveform 是无网表的模板图，必须**先于**
            # engine/backend 路由命中专用渲染器。否则 engine="schc" 会把它们
            # 送进 schc.api.render（需要 netlist）并以"网表为空"失败。
            # 专用渲染器不受 backend 影响；请求过非 auto backend 就明说。
            if isinstance(spec.get("struct"), dict):
                import schematic_struct
                result = schematic_struct.render_struct(spec)
            elif isinstance(spec.get("curve"), dict):
                import schematic_curve
                result = schematic_curve.render_curve(spec)
            else:
                import schematic_wave
                result = schematic_wave.render_wave(spec)
            result["backend"] = "figure"
            if backend != "auto":
                result.setdefault("warnings", []).append(
                    "struct/curve/waveform 走专用渲染器，backend=%r 被忽略" % backend)
        elif _ext_engine is not None:
            result = _ext_engine["renderer"](spec)
            if not isinstance(result, dict):
                raise ValueError("扩展画图引擎 %s 的 renderer 必须返回结果对象" % _ext_engine["id"])
            result.setdefault("engine", _ext_engine["id"])
        elif _engine in ("schc", "v3", "schc-native", "v2-schc",
                         "schc-compat", "schc-v1", "compat"):
            # Schematic Compiler v3.  "schc" is the native compiler for every
            # electrical/digital netlist; "schc-compat" keeps the v1 emitter
            # explicitly available as a fallback.
            import schc.api
            result = schc.api.render(spec, engine=_engine)
            if "kinds" not in result:
                result["kinds"] = sorted({
                    str((item or {}).get("type", "")).upper()
                    for item in (spec.get("netlist") or [])
                    if isinstance(item, dict) and item.get("type")})
        elif backend == "circuitikz":
            import schematic_tikz
            result = schematic_tikz.render(spec)  # 强制 TikZ：不降级，错误原样上抛
        elif backend == "mpl":
            try:
                result = _render_mpl(spec)
            except BackendUnsupported as exc:
                sys.stdout.write(json.dumps({
                    "ok": False,
                    "error": {"code": exc.code, "message": exc.message,
                              "hint": exc.hint},
                    "backend": "mpl",
                    "backend_note": ("legacy-mpl: 该元件在 mpl 兼容通道未实现"
                                     "（unsupported_in_backend），请改用 "
                                     "backend=circuitikz"),
                }, ensure_ascii=False))
                return 1
        else:  # auto
            result, fallback = _render_tikz_with_fallback(spec)
            if fallback:
                fallback["actual"] = result.get("backend")
                result["backend_fallback"] = fallback
    except SpecError as exc:
        sys.stdout.write(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1
    except ValueError as exc:
        # schc 原生前端/校验产出的可读中文错误（未知元件类型、netlist 为空…）
        # 直接作为 error 文案，不再套一层 "ValueError: " 前缀。
        sys.stdout.write(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1
    except Exception as exc:  # 渲染期异常也要给可读原因
        try:
            from schematic_templates import TemplateError
            if isinstance(exc, TemplateError):
                sys.stdout.write(json.dumps(
                    {"ok": False, "error": exc.message, "error_code": exc.code,
                     "patch": exc.patch}, ensure_ascii=False))
                return 1
        except Exception:
            pass
        try:
            import schematic_v2
            if isinstance(exc, schematic_v2.V2Error):
                sys.stdout.write(json.dumps({"ok": False, "error": exc.message,
                                             "error_code": exc.code,
                                             "patch": exc.patch}, ensure_ascii=False))
                return 1
        except Exception:
            pass
        try:  # Z1-B：工具链错误带机器可读码（tex_engine_missing 等）
            from tikz_toolchain import ToolchainError
            if isinstance(exc, ToolchainError):
                payload = {"ok": False, "error": exc.message, "error_code": exc.code}
                if exc.detail:
                    payload["error_detail"] = exc.detail
                if exc.missing:
                    payload["missing"] = exc.missing
                sys.stdout.write(json.dumps(payload, ensure_ascii=False))
                return 1
        except Exception:
            pass
        sys.stdout.write(json.dumps({"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)},
                                    ensure_ascii=False))
        return 1
    # v1.10.0 D1：电气规则检测结果（恒存在；默认不阻断出图）
    try:
        import netlist_erc
        elec = netlist_erc.electrical_field(spec)
    except Exception as exc:  # 检测本身出问题也不许拖累出图
        elec = {"ok": True, "checked": 0, "rules": [], "findings": [],
                "skipped": "%s: %s" % (type(exc).__name__, exc)}
    if result.get("electrical") is None:
        result["electrical"] = elec
    # v1.10.0 T1-A：数字判据（E1–E7）并入同一 electrical.findings。
    # 只在这里裁决 ok / 计数——渲染层不自行改 ok（单一出口）。
    _dfindings = result.get("digital_findings") or []
    elec = result["electrical"]
    if result.get("digital"):
        # 数字图：把实际跑过的判据登记进 rules（E4 需要真值表，产品路径不跑）
        _rules = list(elec.get("rules") or [])
        for _rid in ("E1", "E2", "E3", "E5", "E6", "E7"):
            if _rid not in _rules:
                _rules.append(_rid)
        elec["rules"] = _rules
    if _dfindings:
        import digital_electrical
        _level_sev = {"blocker": "blocker", "high": "error", "info": "info"}
        _rules = list(elec.get("rules") or [])
        for _f in _dfindings:
            _sev = _level_sev.get(str(_f.get("level")), "error")
            _gate = str(_f.get("gate") or "")
            elec.setdefault("findings", []).append({
                "id": _f.get("id"),
                "severity": _sev,
                "scope": "digital",
                # E 判据与皮肤无关；skin 只给形状类 gate-* 判据
                "skin": None,
                "nodes": [] if _gate in ("", "-") else [_gate],
                "detail": str(_f.get("note") or ""),
                "hint": digital_electrical.E_HINTS.get(str(_f.get("id")), ""),
            })
            if _f.get("id") not in _rules:
                _rules.append(_f.get("id"))
        elec["rules"] = _rules
    # v1.10.0 T9：解题层规则（bias-state/answer-consistency/unit-magnitude/
    # undetermined/cross-method），scope=reasoning；默认不阻断出图。
    try:
        import electrical_reasoning
        _rfind = electrical_reasoning.check(spec)
    except Exception:      # 规则自身异常不许拖累出图
        _rfind = []
    if _rfind:
        _rules = list(elec.get("rules") or [])
        for _f in _rfind:
            elec.setdefault("findings", []).append(_f)
            if _f.get("id") not in _rules:
                _rules.append(_f.get("id"))
        elec["rules"] = _rules
    _findings = elec.get("findings") or []
    _errs = [f for f in _findings
             if f.get("severity") in ("blocker", "error")]
    _warns = [f for f in _findings if f.get("severity") == "warning"]
    elec["ok"] = not _errs
    elec["error_count"] = len(_errs)
    elec["warning_count"] = len(_warns)
    if _errs:
        result.setdefault("warnings", []).append(
            "电气检测发现 %d 条 error（%s）；详情见 electrical.findings"
            % (len(_errs), "、".join(sorted({str(f["id"]) for f in _errs}))))
        if spec.get("strict_electrical"):
            result["ok"] = False
            result["error"] = {"code": "electrical_error",
                               "message": "电气检测发现 %d 条 error" % len(_errs),
                               "hint": "修好 electrical.findings 里的 error，或去掉 strict_electrical"}

    # v1.8.3 R2（4A）：mpl/降级通道给机器可读定性；主通道 circuitikz 不带（null）。
    _bk = str(result.get("backend") or "")
    if (result.get("backend_fallback") or _bk.startswith("mpl")
            or _bk in ("mpl-grid", "schemdraw-matplotlib")):
        result["backend_note"] = (
            "legacy-mpl: 只保证拓扑与符号，不保证排版（R12=blocker；R13/R26/R27 为 info）")
    else:
        result["backend_note"] = None
    sys.stdout.write(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
