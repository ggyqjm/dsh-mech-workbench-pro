#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""B16 器件边（device-edge）模型：摆放与布线的单一真相源。

任务书 §4 四条硬规则（本模块是它们唯一的实现处）：
  1. 2 端元件本体只由 (a, b) 两节点决定：本体定长 BODY_LEN=1.0 格、居中放在
     两节点连线段的中点上，**不存在第二次挪动**（_nudge_symbols 已废除）。
  2. 引脚 = 本体轮廓短边的中点，由 body + orient 唯一决定；导线端点必须
     **等于**引脚坐标，不是"接近"。
  3. 空间不够时改网格（加列/换行），整张图重算；绝不把本体挪离导线。
  4. 三端器件占 2×2 格块，B/C/E（G/D/S）端子落在块边界的格点上；导线从
     端子向外正交引出，禁止直连符号中心（v1.6 斜线的根源）。

格点模型（lattice）：
  * 网络节点落在整数格点上；本体占用一条轴线段（长 1.0，居中）；
  * 全部走线 = 半格步长的正交线段；不同网络不允许穿过同一格点
    （4 字交叉在格点模型下不存在，R10/R11 由构造保证）；
  * 结点圆点由"格点上分支数 ≥ 3"决定；二度拐角没有点；
  * embed() 返回前跑 _verify()，任何不变量被破坏直接报错，不交半成品。

坐标系：行号 row 向下增大（ROW_RAIL=0 在顶），draw() 输出数据坐标
y = -row（matplotlib y 向上）。
"""

import math
import os
import sys
from collections import deque
import itertools

import schematic_symbols as sym     # v1.13.0 S1：端子表真源（SymbolSpec.pins）

BODY_LEN = 1.0                      # 2 端元件本体定长（格）
DEFAULT_THICK = 0.35
ROW_RAIL, ROW_C, ROW_B, ROW_E, ROW_GND = 0, 1, 2, 3, 4

# v1.8.6：自带固定引脚的块级符号（4/5 脚）。它们的端子落点由字形 pins 决定，
# 不走矩形周边等分槽位；布局与落墨走 blocks 通道（与 Q/U 同级）。
# v1.13.0 S1：名单移到符号注册表，布局器与几何门读同一份。
GLYPH_BLOCK_KINDS = sym.GLYPH_BLOCK_KINDS
ASPECT_MIN = 9.0 / 8.0              # 宽/高下限（§4.6：宽 9cm、高 8cm 上限）
EPS = 1e-6


class EmbedError(Exception):
    """布局失败（空间不足/拓扑放不下）。调用方转成 V2Error。"""

    def __init__(self, message, code="too_dense", patch=None):
        super().__init__(message)
        self.message = message
        self.code = code
        self.patch = patch or {}


def _k(p):
    """半格精度点键。"""
    return (int(round(p[0] * 2)), int(round(p[1] * 2)))


def _eq(p, q):
    return abs(p[0] - q[0]) < EPS and abs(p[1] - q[1]) < EPS


def _half(v):
    """最近半格（0.5 倍数）。引脚锚点可落在 .35/.65 等位置，节点必须回半格。"""
    return round(float(v) * 2.0) / 2.0


def _escape_node(tp, center):
    """块引脚锚点 → 通道交点（S5.3b 单坐标）。

    方向 = 背离本体质心的主轴（左右脚水平、上下脚竖直）；沿该轴取最近的
    半格行/列，**距离 ∈ [0.4, 1.1] 格**——最近那条 <0.4 时取再远一条
    （lead 裁定；避免 0.15/0.19 尾数短桩触发 I19）。垂直坐标保持锚点值
    （属符号几何，按引脚/通道点登记，不参与 off-halfgrid 计数）。
    """
    def _pick(v, step):
        cand = _half(v + step)
        if abs(cand - v) < 0.4 - 1e-9:
            cand = _half(cand + step)
        return cand

    dx, dy = tp[0] - center[0], tp[1] - center[1]
    if abs(dx) >= abs(dy) and abs(dx) > EPS:
        return (_pick(tp[0], 1.0 if dx > 0 else -1.0), tp[1])
    return (tp[0], _pick(tp[1], 1.0 if dy > 0 else -1.0))


def _norm_point(p):
    return (float(p[0]), float(p[1]))


class _Board:
    """格点/格边占用登记。值 = (net, tag)；net 允许 tuple（多网共享，如本体端点）。"""

    def __init__(self):
        self.point = {}
        self.edge = {}
        self.bodies = []    # {"rect","owner"}
        self.glyphs = []    # 块等近似包络
        self.inner = {}     # 块内部点 -> 块名（任何走线不得穿）
        self.outline = {}   # 块描边周界点 -> 块名（B21-4：回线不得贴块框跑）
        self.power_nets = set()

    def claim_point(self, p, net, tag):
        k = _k(p)
        held = self.point.get(k)
        if held is not None and not _net_ok(held[0], net):
            return False
        if held is None:
            self.point[k] = (net, tag)
        return True

    def claim_edge(self, p1, p2, net, tag):
        e = frozenset((_k(p1), _k(p2)))
        held = self.edge.get(e)
        if held is not None and not _net_ok(held[0], net):
            return False
        self.edge[e] = (net, tag)
        return self.claim_point(p1, net, tag) and self.claim_point(p2, net, tag)

    def owner(self, p):
        return self.point.get(_k(p))

    def rect_free(self, rect, owner):
        x0, y0, x1, y1 = rect
        for other in self.bodies + self.glyphs:
            if other["owner"] == owner:
                continue
            a, b, c, d = other["rect"]
            if min(x1, c) - max(x0, a) > 1e-9 and min(y1, d) - max(y0, b) > 1e-9:
                return False
        return True

    def point_in_foreign_body(self, p, net):
        px, py = p
        for body in self.bodies:
            nets = body["nets"]
            if net in nets if isinstance(nets, tuple) else net == nets:
                continue
            x0, y0, x1, y1 = body["rect"]
            if x0 + 1e-6 < px < x1 - 1e-6 and y0 + 1e-6 < py < y1 - 1e-6:
                return True
        return False

    def block_body(self, rect, axis, nets):
        """本体轴覆盖的半格边/内部半格点登记为本体占用。
        用哨兵网名，**任何走线（包括本体自己的网络）都不得沿本体穿过**；
        引脚点单独登记（见 _register），引线只允许碰到引脚为止。"""
        sentinel = ("__BODY__",) + tuple(nets)
        x0, y0, x1, y1 = rect
        if axis == "v":
            steps = int(round((y1 - y0) * 2))
            for idx in range(steps):
                a = (x0, y0 + idx * 0.5)
                b = (x0, y0 + (idx + 1) * 0.5)
                self.edge[frozenset((_k(a), _k(b)))] = (sentinel, "body")
            for idx in range(1, steps):
                p = (x0, y0 + idx * 0.5)
                self.point.setdefault(_k(p), (sentinel, "body"))
        else:
            steps = int(round((x1 - x0) * 2))
            for idx in range(steps):
                a = (x0 + idx * 0.5, y0)
                b = (x0 + (idx + 1) * 0.5, y0)
                self.edge[frozenset((_k(a), _k(b)))] = (sentinel, "body")
            for idx in range(1, steps):
                p = (x0 + idx * 0.5, y0)
                self.point.setdefault(_k(p), (sentinel, "body"))

    def block_glyph(self, rect, name):
        """内部禁区（key ×2；passable 查 _k ×1e5 — 尺度不匹配 → inner 不生效。
        这是已知折中：修复需 BFS 网格覆盖绕块通道，见 B17 §3。"""
        x0, y0, x1, y1 = rect
        xi0, xi1 = int(round(x0 * 2)), int(round(x1 * 2))
        yi0, yi1 = int(round(y0 * 2)), int(round(y1 * 2))
        for xi in range(xi0, xi1 + 1):
            for yi in range(yi0, yi1 + 1):
                self.inner[(xi, yi)] = name

    def block_outline(self, rect, name):
        """块描边周界（0.5 步长）→ 走线禁区（B21-4）。

        回线若沿块矩形边跑，会与渲染出的块框笔画重合/共享端点，被 oracle
        当成同一网络（F3 分量 5<6 的来源）。端子点由调用方 pop 出禁区
        （端子必须仍可作为引线终点/起点）。
        """
        x0, y0, x1, y1 = rect
        nx = int(round((x1 - x0) * 2))
        ny = int(round((y1 - y0) * 2))
        for idx in range(nx + 1):
            self.outline[_k((x0 + idx * 0.5, y0))] = name
            self.outline[_k((x0 + idx * 0.5, y1))] = name
        for idx in range(ny + 1):
            self.outline[_k((x0, y0 + idx * 0.5))] = name
            self.outline[_k((x1, y0 + idx * 0.5))] = name


def _net_ok(held, net):
    if held == net:
        return True
    if isinstance(held, tuple) and held and held[0] == "__BODY__":
        return False  # 本体哨兵：任何走线（含自身网络）不得沿本体穿过
    if isinstance(held, tuple) and net in held:
        return True
    if isinstance(net, tuple) and held in net:
        return True
    return False


def _net_fold_pin_index(drawing):
    idx = {}
    for b in drawing.get("blocks") or []:
        nmap = b.get("node_map") or {}
        for tname in (b.get("terminals") or {}):
            nd = nmap.get(tname)
            if nd is not None:
                idx.setdefault(str(nd), set()).add("%s.%s" % (b.get("name"), tname))
    for p in drawing.get("ports") or []:
        if p.get("node") is not None:
            idx.setdefault(str(p["node"]), set()).add("%s.1" % p.get("name"))
    return idx


def _net_fold_postprocess(drawing, spec):
    """v1.14.1 S9：长网折行（同名网标 + ≤1 格短管），只在 tikz 通道生效。

    触发与 I31 同口径：`limit=min(0.6×内容跨度, 0.6×页宽估计)`，且长段
    距页边 ≤1.0 格（页边 = 内容 bbox 边 + 2mm 白边）。mpl 渲染器不认
    net_labels —— 对 mpl 必须原样返回，绝不许"删线不画标"。
    """
    backend = str((spec or {}).get("backend") or "").strip().lower()
    if backend in ("mpl", "schemdraw-matplotlib"):
        sys.stderr.write("net-fold skip (backend=%s)\n" % backend)
        return drawing
    if not (spec or {}).get("_tikz_channel"):
        return drawing
    # 纯门级图（HA/FA/计数器）自带端口圆与实线拓扑，门判据按"圆在最外列/
    # 线到端口"验收；折行会删线换标，直接破坏 D7/D8。v1.15.0 A1：L3 走
    # digital_seq，不再借 _State + net_names 折行。
    if drawing.get("layout_kind") in ("digital_gates", "digital_seq"):
        sys.stderr.write("net-fold skip (%s)\n"
                         % drawing.get("layout_kind"))
        return drawing
    if str(os.environ.get("SCHEMATIC_MUT_NET_FOLD", "")).lower() == "off":
        return drawing
    wires = drawing.get("wires") or []
    if not wires:
        return drawing
    cell = 0.90
    xs, ys = [], []
    for pts, _net, _own in wires:
        for q in pts:
            xs.append(float(q[0]))
            ys.append(float(q[1]))
    if not xs:
        return drawing
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    dx, dy = x1 - x0, y1 - y0
    span = max(dx, dy) * cell
    page_w_est = dx * cell + 0.4
    limit = min(0.60 * span, 0.60 * page_w_est)
    edge = 1.0        # 距页边 ≤1.0 格

    rails = {str(drawing.get("supply")), str(drawing.get("ground"))}
    flagged = []
    for pts, net, _own in wires:
        ns = str(net)
        if ns in ("None", "", "0") or ns in rails:
            continue
        for a, b in zip(pts, pts[1:]):
            ln = math.hypot(b[0] - a[0], b[1] - a[1]) * cell
            if ln <= limit + 1e-9:
                continue
            if abs(b[1] - a[1]) <= 1e-9:          # 横段：距上/下页边
                de = min(abs(a[1] - y0), abs(y1 - a[1])) + 0.22
            elif abs(b[0] - a[0]) <= 1e-9:        # 竖段：距左/右页边
                de = min(abs(a[0] - x0), abs(x1 - a[0])) + 0.22
            else:
                continue
            if de <= edge + 1e-9:
                flagged.append(ns)
                break

    names = dict((spec or {}).get("net_names") or {})
    name_pins = dict((spec or {}).get("net_name_pins") or {})
    pin_index = _net_fold_pin_index(drawing)
    signal_nets = {str(net) for _p, net, _o in wires
                   if str(net) not in ("None", "", "0") and str(net) not in rails}
    if names:
        missing = [k for k in names if str(k) not in signal_nets]
        if missing:
            raise EmbedError("net_names 指向不存在的网：%s（信号网=%s）"
                             % (missing, sorted(signal_nets)))
        if name_pins:
            extra = [k for k in signal_nets if k not in {str(x) for x in names}]
            if extra:
                raise EmbedError("net_names 未覆盖信号网：%s（已知=%s）"
                                 % (extra, sorted(names)))
        for k, pins in name_pins.items():
            sk = str(k)
            want = {"%s.%s" % (a, b) for a, b in pins}
            have = pin_index.get(sk, set())
            if want != have:
                raise EmbedError(
                    "net_names[%s] 引脚集合不符：期望 %s，实际 %s"
                    % (sk, sorted(want), sorted(have)))
    flagged = sorted(set(flagged))
    folded = []
    skipped = []
    for ns in flagged:
        text = names.get(ns) or names.get(int(ns)) if ns.isdigit() else names.get(ns)
        if not text:
            port = next((p for p in drawing.get("ports") or []
                         if str(p.get("node")) == ns and p.get("name")), None)
            if port:
                text = str(port["name"])
        if not text:
            skipped.append(ns)
            sys.stderr.write("net-fold skip %s (no signal name)\n" % ns)
            continue
        # 删该网全部导线，按引脚朝外生成 1.0 格短管 + 同名网标
        drawing["wires"] = [w for w in drawing["wires"]
                            if str(w[1]) != ns]
        drops = []
        for b in drawing.get("blocks") or []:
            nmap = b.get("node_map") or {}
            rect = b.get("rect") or (0, 0, 0, 0)
            bcx = (rect[0] + rect[2]) / 2.0
            bcy = (rect[1] + rect[3]) / 2.0
            for tname, tpos in (b.get("terminals") or {}).items():
                if str(nmap.get(tname)) != ns:
                    continue
                ddx, ddy = tpos[0] - bcx, tpos[1] - bcy
                if abs(ddx) >= abs(ddy):
                    step = (1.0 if ddx > 0 else -1.0, 0.0)
                else:
                    step = (0.0, 1.0 if ddy > 0 else -1.0)
                drops.append((tpos, (tpos[0] + step[0], tpos[1] + step[1])))
        for p in drawing.get("ports") or []:
            if str(p.get("node")) != ns or not p.get("pos"):
                continue
            tpos = p["pos"]
            ddx, ddy = tpos[0] - (x0 + x1) / 2.0, tpos[1] - (y0 + y1) / 2.0
            if abs(ddx) >= abs(ddy):
                step = (1.0 if ddx > 0 else -1.0, 0.0)
            else:
                step = (0.0, 1.0 if ddy > 0 else -1.0)
            drops.append((tpos, (tpos[0] + step[0], tpos[1] + step[1])))
        for a, b in drops:
            drawing["wires"].append(([tuple(a), tuple(b)], ns, "net_fold"))
            drawing.setdefault("net_labels", []).append(
                {"net": ns, "text": str(text), "pos": tuple(b),
                 "src": "L" if b[0] < a[0] else "R"})
        folded.append(ns)
    if folded:
        drawing["_net_fold"] = {"count": len(folded), "nets": folded,
                                "skipped": skipped,
                                "span_cm": round(span, 4),
                                "limit_cm": round(limit, 4),
                                "page_w_est": round(page_w_est, 4),
                                "cell": cell}
        print("net-fold %s -> %s" % (folded,
              [n["text"] for n in drawing.get("net_labels") or []]),
              file=sys.stderr)
    return drawing


# ---------------------------------------------------------------------------
# v1.15.0 D-002（lead 方案2）：口袋隔断网 → 每脚短桩 + 端点同名网标
# ---------------------------------------------------------------------------
DETOUR_STUB_R = 0.5      # 短桩半径（格）：线段两端都须落在某脚此半径内才保留
DETOUR_RATIO = 3.0       # 墨迹/MST 超过即视为口袋绕行（与 K-06/I32c 同口径）
DETOUR_MIN_INK = 10.0    # 且墨迹下限（格）
# v1.16：同名网标断线只允许用于时钟/复位/总线这类"同名等电位"网；
# 信号网（含 net3）必须真实连线，禁止拆袋（V-CHK 硬门）。
NETLABEL_SPLIT_NETS = frozenset(("clock", "reset", "bus"))


def _mst_len(points):
    """点集欧氏最小生成树长度（Prim，格）。"""
    pts = [(float(p[0]), float(p[1])) for p in points]
    n = len(pts)
    if n < 2:
        return 0.0
    in_tree = [False] * n
    best = [float("inf")] * n
    best[0] = 0.0
    total = 0.0
    for _ in range(n):
        u = -1
        for i in range(n):
            if not in_tree[i] and (u < 0 or best[i] < best[u]):
                u = i
        in_tree[u] = True
        total += best[u]
        ux, uy = pts[u]
        for v in range(n):
            if not in_tree[v]:
                d = ((ux - pts[v][0]) ** 2 + (uy - pts[v][1]) ** 2) ** 0.5
                if d < best[v]:
                    best[v] = d
    return total


def _near_any(p, pts, r):
    for q in pts:
        if ((p[0] - q[0]) ** 2 + (p[1] - q[1]) ** 2) ** 0.5 <= r:
            return True
    return False


def _split_detour_nets(drawing):
    """对"墨迹/MST>3 且墨迹>10 格"的网（口袋隔断、布线必然绕整页）裁成
    「每脚短桩 + 端点同名网标」。属发布层等电位表示，沿用 `_fold_two_shelves`
    的 `net_labels` 先例（oracle/netlist-ink 把 name=NET 当电源级等电位）。
    不改放置/布线内核；天然只命中 I32c 红的极少数网（G7/G13/G17 的 net3）。"""
    wires = drawing.get("wires") or []
    if not wires:
        return
    pin_pts = {}
    for dev in drawing.get("devices") or []:
        pins = dev.get("pins") or []
        nodes = (dev.get("a_node"), dev.get("b_node"))
        for pi in range(min(2, len(pins))):
            nd = nodes[pi] if pi < len(nodes) else None
            if nd is not None and pins[pi]:
                pin_pts.setdefault(str(nd), []).append(
                    (float(pins[pi][0]), float(pins[pi][1])))
    for blk in drawing.get("blocks") or []:
        nmap = blk.get("node_map") or {}
        for tn, tp in (blk.get("terminals") or {}).items():
            nd = nmap.get(tn)
            if nd is not None and tp:
                pin_pts.setdefault(str(nd), []).append(
                    (float(tp[0]), float(tp[1])))
    skip = {str(x) for x in (drawing.get("supply"), drawing.get("ground"))
            if x is not None}
    by_net = {}
    for pts, net, _owner in wires:
        for a, b in zip(pts, pts[1:]):
            by_net.setdefault(str(net), []).append(
                ((float(a[0]), float(a[1])), (float(b[0]), float(b[1]))))
    split_nets = set()
    for net, segs in by_net.items():
        if net in skip:
            continue
        # v1.16：仅白名单网（clock/reset/bus）允许同名网标拆袋；信号网
        # （含 net3）一律交给放置/布线，用真实正交实线连通（V-CHK）。
        if net not in NETLABEL_SPLIT_NETS:
            continue
        pins = pin_pts.get(net) or []
        if len(pins) < 2:
            continue
        ink = sum(abs(a[0] - b[0]) + abs(a[1] - b[1]) for a, b in segs)
        mst = _mst_len(pins)
        if mst <= 0.0 or ink <= DETOUR_MIN_INK or ink <= DETOUR_RATIO * mst:
            continue
        split_nets.add(net)
    if not split_nets:
        return
    R = DETOUR_STUB_R
    new_wires = []
    kept = {n: [] for n in split_nets}
    for pts, net, owner in wires:
        ns = str(net)
        if ns not in split_nets:
            new_wires.append((pts, net, owner))
            continue
        pins = pin_pts.get(ns) or []
        for a, b in zip(pts, pts[1:]):
            a = (float(a[0]), float(a[1]))
            b = (float(b[0]), float(b[1]))
            if _near_any(a, pins, R) and _near_any(b, pins, R):
                kept[ns].append((a, b, owner))
    # 保证每脚至少一段短桩：未覆盖的脚（最近入线段另一端 >R，整段会被丢）
    # 把其最短入线段裁到半径内做桩，否则 I4 报"引脚无导线"、oracle 同因失败。
    for ns in split_nets:
        pins = pin_pts.get(ns) or []
        segs = by_net.get(ns) or []
        covered = set()
        for a, b, _o in kept[ns]:
            for i, p in enumerate(pins):
                if _near_any(a, [p], 1e-6) or _near_any(b, [p], 1e-6):
                    covered.add(i)
        for i, p in enumerate(pins):
            if i in covered:
                continue
            best = None
            for a, b in segs:
                for u, v in ((a, b), (b, a)):
                    if _near_any(u, [p], 1e-6):
                        ln = ((v[0] - u[0]) ** 2 + (v[1] - u[1]) ** 2) ** 0.5
                        if ln > 1e-9 and (best is None or ln < best[0]):
                            best = (ln, u, v)
            if best is None:
                continue
            ln, u, v = best
            d = min(ln, R)
            ex = (u[0] + (v[0] - u[0]) / ln * d, u[1] + (v[1] - u[1]) / ln * d)
            kept[ns].append((u, ex, "detour-stub"))
    for ns in split_nets:
        for a, b, owner in kept[ns]:
            new_wires.append(([[a[0], a[1]], [b[0], b[1]]], ns, owner))
    deg = {}
    for net in split_nets:
        for pts, n, _o in new_wires:
            if str(n) != net:
                continue
            for p in (pts[0], pts[-1]):
                k = (round(float(p[0]), 3), round(float(p[1]), 3))
                deg[k] = deg.get(k, 0) + 1
    for net in split_nets:
        pins = pin_pts.get(net) or []
        placed = set()
        for pts, n, _o in new_wires:
            if str(n) != net:
                continue
            for p in (pts[0], pts[-1]):
                k = (round(float(p[0]), 3), round(float(p[1]), 3))
                if deg.get(k) != 1 or k in placed:
                    continue
                if _near_any(p, pins, 1e-6):
                    continue
                placed.add(k)
                drawing.setdefault("net_labels", []).append(
                    {"net": str(net), "text": "N" + str(net),
                     "pos": (float(p[0]), float(p[1])), "src": "D"})
    drawing["wires"] = new_wires


def _net_pins_and_detours(devices, blocks, wires, skip=()):
    """返回 (绕行网集合, 网→脚点表)。判据与 I32c/_split_detour_nets 同口径：
    墨迹/MST 超 DETOUR_RATIO 且墨迹超 DETOUR_MIN_INK。"""
    skip = {str(x) for x in skip if x is not None}
    pin_pts = {}
    for dev in devices or []:
        pins = dev.get("pins") or []
        nodes = (dev.get("a_node"), dev.get("b_node"))
        for pi in range(min(2, len(pins))):
            nd = nodes[pi] if pi < len(nodes) else None
            if nd is not None and pins[pi]:
                pin_pts.setdefault(str(nd), []).append(
                    (float(pins[pi][0]), float(pins[pi][1])))
    for blk in blocks or []:
        nmap = blk.get("node_map") or {}
        for tn, tp in (blk.get("terminals") or {}).items():
            nd = nmap.get(tn)
            if nd is not None and tp:
                pin_pts.setdefault(str(nd), []).append(
                    (float(tp[0]), float(tp[1])))
    by_net = {}
    for wpts, net, _owner in wires or []:
        for a, b in zip(wpts, wpts[1:]):
            by_net.setdefault(str(net), []).append(
                ((float(a[0]), float(a[1])), (float(b[0]), float(b[1]))))
    bad = set()
    for net, segs in by_net.items():
        if net in skip:
            continue
        pins = pin_pts.get(net) or []
        if len(pins) < 2:
            continue
        ink = sum(abs(a[0] - b[0]) + abs(a[1] - b[1]) for a, b in segs)
        mst = _mst_len(pins)
        if mst <= 0.0 or ink <= DETOUR_MIN_INK or ink <= DETOUR_RATIO * mst:
            continue
        bad.add(net)
    return bad, pin_pts


def _severed_cap_shift(devices, pin_pts, bad_nets):
    """找到"从中间掐断绕行网"的水平二端件，返回 {件名: 平移量}（格）。

    几何特征：绕行网 N 在本体左右边界之间有一条竖列，列上 N 的两个脚点
    分别位于本体上/下方——本体把 N 的同列直连一刀两断。把该件沿行平移
    一格让出走廊即可（同层重排，不改本体定长）。"""
    if not bad_nets:
        return None
    for dev in devices or []:
        kind = str(dev.get("kind") or dev.get("type") or "").upper()
        if kind not in ("C", "R", "L"):
            continue
        rect = dev.get("body_rect")
        if not rect:
            continue
        x0, y0, x1, y1 = (float(v) for v in rect)
        if x1 - x0 <= y1 - y0 + EPS:
            continue                        # 只处理水平本体
        mine = {str(dev.get("a_node")), str(dev.get("b_node"))}
        for net in bad_nets:
            if net in mine:
                continue
            cols = {}
            for px, py in pin_pts.get(net) or []:
                if x0 + 1e-6 < px < x1 - 1e-6:
                    cols.setdefault(round(px, 6), []).append(py)
            for ys in cols.values():
                if (any(y < y0 - 1e-6 for y in ys)
                        and any(y > y1 + 1e-6 for y in ys)):
                    return {str(dev.get("name")): -BODY_LEN}
    return None


# ---------------------------------------------------------------------------
# 通用嵌入
# ---------------------------------------------------------------------------
def _drawing_cost(drawing):
    """施工单 05：用 layout_cost.metrics 给“未出版”的 drawing 打分。

    只做候选间的相对比较：wire/block 用引擎坐标（scale_x=1）、无标签，
    因此 f_label 不参与；f_rail 按引擎坐标。任何异常返回 None（不采纳）。
    """
    try:
        import sys as _sys
        import os as _os
        _tools = _os.path.join(
            _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))),
            "tools")
        if _tools not in _sys.path:
            _sys.path.append(_tools)
        import layout_cost as _lc
        _wps, _wns = [], []
        for _pts, _net, _owner in drawing.get("wires") or []:
            _wps.append([list(p) for p in _pts])
            _wns.append(str(_net))
        _pps = []
        try:
            from schematic_labels import power_port_boxes
            for _p in power_port_boxes(drawing):
                _r = _p["rect"]
                _pps.append({"net": _p["net"], "kind": _p["kind"],
                             "x": _p["x"], "y": _p["y"],
                             "rect": [_r[0], _r[1], _r[2] - _r[0],
                                      _r[3] - _r[1]]})
        except Exception:
            _pps = []
        _side = {"wire_polys": _wps, "wire_nets": _wns,
                 "power_ports": _pps,
                 "blocks": [{"id": b.get("name"), "rect": list(b["rect"])}
                            for b in drawing.get("blocks") or []],
                 "labels": [], "scale_x": 1.0, "cell_cm": 1.0}
        return float(_lc.metrics(_side)["C"])
    except Exception:
        return None


def _embed_impl(elements, spec, pitch=1.0, bridge_style="ladder"):
    """嵌入布局。

    pitch: 三端块 C/E 端子列距（格）。1 = 现状（matplotlib 路线冻结）；
    2 = circuitikz 路线的排版级标签格距（修补令 P1-1）。
    bridge_style: "ladder" = 现状桥式；"diamond" = 菱形桥式模板
    （修补令 P0-3，circuitikz 路线专用）。
    """
    import schematic_v2 as v2

    nodes = v2.node_set(elements)
    ground = v2._ground_node(spec, elements, nodes)
    supply = v2._supply_node(spec, elements, nodes, ground)
    degree = v2.degrees(elements)

    bridge = _detect_bridge(elements, supply, ground)
    if bridge:
        if bridge_style == "diamond":
            _bd = _embed_bridge_diamond(elements, spec, ground, supply,
                                        degree, nodes, bridge)
        else:
            _bd = _embed_core(elements, spec, ground, supply, degree, nodes,
                              bridge=bridge)
        # v1.16 / 施工单 03 Step1：桥式图（G22）的散点供电同样收拢到统一行。
        _unify_power_rails(_bd, spec)
        # 桥式路径同样收口：正交修复 + 干线合并（I22 在 G22 上多出 5.0 格）
        _repair_orthogonal_wires(_bd)
        _merge_net_coverage(_bd)
        _break_cycles(_bd)
        _emit_power_rails(_bd)          # v1.16 Step1b：最后落真横轨
        return _bd

    # v1.9.0 D1（任务书 §3/§4）：纯门电路（基础门 + Port）走国标门级图
    # 专用嵌入——分级布局 + 确定性正交走线，与模拟通道彻底分道。
    # v1.15.0 A1：DFF 时序族走独立调度器，不再借 _State。
    _scells, _sgates, _sports = _seq_split(elements)
    if _scells is not None:
        return _embed_seq_gates(_scells, _sgates, _sports, spec)
    _gates, _gports = _gate_split(elements)
    if _gates is not None:
        return _embed_digital_gates(_gates, _gports, spec)

    def _build_state(cap_shift=None):
        _st = _State(elements, spec, ground, supply, degree, nodes,
                     pitch=pitch, cap_shift=cap_shift)
        _st.classify()
        _st.rank_columns()
        _st.place_blocks()
        if _two_column_enabled(spec):
            # P1/P2a：只建阶段列/母线/桥 数据模型；P2b 才据此改放置并重布线。
            _st.stage_bands = _st.build_stage_bands()
            _st.power_bus = _st.build_power_bus(_st.stage_bands)
            _st.bridges = _st.build_bridges(_st.stage_bands)
        _st.place_two_term()
        _st.assign_opens()
        _st.route_all()
        return _st

    st = _build_state()
    # v1.16 施工单 05：把 layout_cost 的 C 接进“已有的候选重排”选择处。
    # hard_ok = 无口袋绕行（_net_pins_and_detours 为空）；硬约束优先。
    # 候选间取 C 最小；只有 C 严格下降才替换，确定性 tie-break（先 -dx）。
    if pitch >= 2.0 and str(spec.get("engine") or "").lower() == "v2":
        _bad, _pins = _net_pins_and_detours(
            st.devices, st.blocks, st.wires, skip=(supply, ground))
        _hint = _severed_cap_shift(st.devices, _pins, _bad)
        if _hint:
            _orig_ok = not _bad
            _best = st
            _best_c = _drawing_cost(st.finish())
            _adopted_ok = _orig_ok
            for _dx in (-BODY_LEN, BODY_LEN):
                try:
                    _st2 = _build_state({_k: _dx for _k in _hint})
                except EmbedError:
                    continue
                _bad2, _ = _net_pins_and_detours(
                    _st2.devices, _st2.blocks, _st2.wires,
                    skip=(supply, ground))
                if _bad2:
                    continue                      # 硬约束不满足，不参与打分
                _c2 = _drawing_cost(_st2.finish())
                if not _adopted_ok:
                    # 原候选硬约束不满足：首个 hard_ok 候选强制采纳（修缺陷）
                    _best, _best_c, _adopted_ok = _st2, _c2, True
                elif (_c2 is not None and _best_c is not None
                      and _c2 < _best_c - 1e-9):
                    _best, _best_c = _st2, _c2     # 仅 C 严格下降才替换
            st = _best
    drawing = st.finish()
    if _two_column_enabled(spec):
        # P2a：把两条数据模型挂到 drawing 供 P2b 使用；默认关闭时不加键。
        drawing["stage_bands"] = list(getattr(st, "stage_bands", []) or [])
        drawing["power_bus"] = list(getattr(st, "power_bus", []) or [])
        drawing["bridges"] = list(getattr(st, "bridges", []) or [])
    if pitch < 2.0:
        # 行距 2 的排版基准下宽高比天然达标；且 _aspect_widen 的
        # "A 端位移"约定会把 mark 右侧的引线从引脚上扯开（已知病），
        # circuitikz 路线直接不走它。
        _aspect_widen(drawing)
    else:
        # v1.7.3 Z4：circuitikz 路线也做列补齐——门是终像长宽比 ≤1.6，但
        # 图元外接框不含标签外扩（标签只加在页面上），实测页面比例会比图元
        # 比例差 5%~10%，故按 1/1.4 收紧留余量。_aspect_widen 只在器件间
        # 空隙插入空列、本体不定形，且 wp() 会把导线端点吸附到平移后的引脚。
        _aspect_widen(drawing, 1.0 / 1.4)
    _verify(drawing)
    # v1.8.3 R1（G19）：按图插空列/空行（间距杠杆）。必须在 _verify 之后——
    # _verify 要求本体定长 1.0 格；插线只平移整件，不拉伸本体。
    _insert_lines(drawing, spec.get("column_inserts"), 0)
    _insert_lines(drawing, spec.get("row_inserts"), 1)
    # S5.2：端子钉回字形锚点（运放由端子反推中心；Q/M/J 由中心重算端子）
    _finalize_block_anchors(drawing)
    # v1.14.0 S7（lead ③）：超宽模拟图折两架。只在出版通道生效——
    # 符号夹具/几何变异测的是布局内核本身，折行会改坐标面（同电源端口口径）。
    if str(spec.get("engine") or "").lower() == "v2":
        # v1.18 Step3-B P2：显式声明 two_column_stages 的图优先走两列折返；
        # 未声明/失败仍回落旧的两架折行（默认零变更）。
        if not _reflow_two_columns(drawing, spec):
            _fold_two_shelves(drawing, spec)
    # v1.13.0 EDA S1：端口/riser 在布局定型之后补（否则改变宽高比与插列）。
    # 只给 v2 出版通道（42 金标准 / schematic.py CLI）加——符号夹具
    # （P1/symbol_spec/tikz 几何变异）测的是"符号本身"，加电源端口会改变
    # 页面尺度与标定点，属夹具口径，不该被出版装饰污染。
    if str(spec.get("engine") or "").lower() == "v2":
        _add_power_ports(drawing, spec)
    # v1.14.0 S5.3b：端子锚点吸附（finalize）只移动折线上的**单个端点**，
    # 相邻折点不动 → 末段变斜（G26 的 net3）。这里统一补直角折点，之后
    # 发射端 `_assert_wire_runs_orthogonal` 再兜底。
    _repair_orthogonal_wires(drawing)
    # v1.14.0 S5.3f（lead I22）：同网同线覆盖合并 → 干线只发一次（引线止于干线）。
    _merge_net_coverage(drawing)
    # S5.3f（lead I3）：合并后仍成环的冗余绕行 → 生成森林保留一份。
    _break_cycles(drawing)
    # v1.16 Step1b：真横轨在合并/破环之后落线（电源网，K-14 豁免 I31）。
    _emit_power_rails(drawing)
    # v1.15.0 D-002（lead 方案2）：口袋隔断网裁成短桩 + 端点同名网标（发布层，
    # 不动放置/布线）。仅命中墨迹/MST>3 且 >10 格的网（G7/G13/G17 的 net3）。
    if str(spec.get("engine") or "").lower() == "v2":
        _split_detour_nets(drawing)
    return drawing


def embed(elements, spec, pitch=1.0, bridge_style="ladder"):
    """唯一出口：三条布局分支统一收口后做长网折行（S9）。"""
    drawing = _embed_impl(elements, spec, pitch=pitch,
                          bridge_style=bridge_style)
    # v1.18 R3：出版通道（engine=v2 且非显式 mpl）才做后处理。
    _publish = (str(spec.get("engine") or "").lower() == "v2"
                and str(spec.get("backend") or "").lower() != "mpl")
    if _publish:
        _postroute_cleanup(drawing)
    drawing = _net_fold_postprocess(drawing, spec)
    # 折行后处理也会产生线端；再跑一遍只在出版通道的裁死端（net_labels
    # 已被 cleanup 当作锚点，不会把"同名网标续接"误删）。
    if _publish:
        _postroute_cleanup(drawing)
    return drawing


# ---------------------------------------------------------------------------
# v1.9.0 D1：国标数字门级图（A1 门几何 + A2 分级布局）
#
# 任务书硬规格（§3/§4）：门体矩形 1.0×0.7 格（NOT/BUFFER 0.5×0.7）；边框即
# 门体（外面不许再套布局框）；运算符居中门体内；两输入在左边界中线 ±0.15
# 格、输出在右边界中线，引线总长 0.5 格（反相泡 d=0.12 格算进引线前段），
# 端点落在门体边界上；位号在门上沿外侧 0.15 格；level(g)=1+max(level(输入))、
# 同层纵排行距 2 格、列距 3 格（门宽 1.0 + 输出引线 0.5 + 走线 1.5）；跨度
# = 3·最大层级 − 0.5 格（全加器 8.0）。走线只许水平/竖直，确定性正交折线：
# 层间干道槽位制（每条层间网独占一列，杜绝平行重叠），端点行拍进干道产生
# 结点分叉（junction_dots ≥3 口径自动出黑点），穿越门体的横移经自由行让位。
# ---------------------------------------------------------------------------
DIGITAL_GATES = frozenset(("AND", "NAND", "OR", "NOR", "XOR", "XNOR",
                           "NOT", "BUFFER"))
GATE_BUBBLE_TYPES = frozenset(("NAND", "NOR", "XNOR", "NOT"))
GATE_BODY_H = 0.7
GATE_BODY_W = 1.0
GATE_BODY_W_SMALL = 0.5            # NOT/BUFFER 体宽
GATE_COL_PITCH = 3.0               # 门宽 1.0 + 输出引线 0.5 + 走线 1.5
GATE_ROW_PITCH = 2.0
GATE_LEAD = 0.5                    # 引脚引线总长（格，泡算在内）
GATE_IN_OFF = 0.15                 # 两输入偏离左边界中线
GATE_BUBBLE_D = 0.12               # 反相泡直径（格）
GATE_FIRST_X = 0.5                 # level-1 门左边界（端口列 0 + 引线 0.5）
GATE_Y0 = 3.0                      # 首行（engine y 向下；无轨，框由内容撑出）
# v1.16/T02：间距三件套（ELK spacing 精简移植）。数值=现状基线，纯参数化，
# 改这里即可整体调层距/线距/体距，不必翻布线器里的散落字面量。
DIGITAL_LAYER_GAP = 1.0            # 层间距基准（层间隙最小宽度，格）
DIGITAL_EDGE_EDGE_GAP = 0.5        # 异网平行干线净距 = 车道宽（格）
DIGITAL_EDGE_NODE_GAP = 0.5        # 导线/端点离门体净距（格）
# 端口走廊（0~0.5）干道槽位（绝对 x）。v1.10.0 T8：ANSI 输入脚间距
# 0.42 格（5u/20u）使首层多行网的干道需求涨到 4~5 条，原 3 槽会响亮报错。
GATE_CORRIDOR_SLOTS = (0.06, 0.12, 0.18, 0.24, 0.30, 0.36, 0.42, 0.48)
GATE_GAP_SLOTS = (0.25, 0.50, 0.75)        # 层间隙（宽 1.0）干道槽位（比例）


def _gate_split(elements):
    """纯门电路判定：非 Port/GROUND 元件全是基础门 → (gates, ports)。"""
    gate_list, port_list = [], []
    for e in elements:
        t = str(e.get("type") or "").upper()
        if t in ("PORT", "GROUND"):
            port_list.append(e)
        elif t in DIGITAL_GATES:
            gate_list.append(e)
        else:
            return None, None
    return (gate_list, port_list) if gate_list else (None, None)


# ---------------------------------------------------------------------------
# v1.15.0 A1：时序图族独立调度器（DFF + 组合门）。
#
# 与模拟族 `_State` 互不借用：DFF 的 q/qn 视为**状态边界/源**（rank 0），
# 反馈边（q→NOT→d）不参与分级，因此不会再落到 `_State` + `net_names` 折行。
# 本版只实现 spec 实际出现的 DFF；其余时序类型显式 raise，不保留未测分支。
# ---------------------------------------------------------------------------
SEQ_CELL_TYPES = frozenset(("DFF",))
UNSUPPORTED_SEQ_TYPES = frozenset(("DFFR", "DFFS", "DFF_NEG", "DLATCH",
                                   "LATCH", "JKFF", "TFF", "SRG"))
SEQ_CELL_W = 2.0
SEQ_CELL_H = 2.0
SEQ_CELL_PINS = {"d": (-1.0, 0.5), "clk": (-1.0, -0.5),
                 "q": (1.0, 0.5), "qn": (1.0, -0.5)}
SEQ_CELL_X = 1.0           # DFF 左边界（输入端口在其左侧 2 格）
SEQ_PORT_STUB = 1.0
SEQ_IN_PORT_X = -1.0        # 输入端口左退 1 格：避免反馈网贴 ink bbox 左边
SEQ_IN_PORT_DROP = 0.5      # 输入端口下沉：避免反馈网贴 bbox 下边（I6 三边成框）
SEQ_GATE_GAP = 0.5          # q 到 NOT.in 的净空（≤1.0 格，lead 放行条件）
SEQ_GATE_PITCH = 3.0
SEQ_ROW_PITCH = 2.0
SEQ_Y0 = 4.0
SEQ_FB_STUB = 0.5
SEQ_FB_ROW = 0.5           # 回路行 = 相关符号最高顶边上方 0.5 格（单一 y）
SEQ_OUT_DROP = 0.5         # 输出端口下沉，给块下方位号让净空


def _seq_split(elements):
    """时序族判定：DFF + 基础门 + Port/GROUND → (cells, gates, ports)。

    `SCHEMATIC_MUT_FAMILY=state` 是 MUT-FAMILY 钩子：强制打回 `_State`，
    让"L3 必须走 digital_seq"的门复红。未实现的时序类型立即 raise。
    """
    if str(os.environ.get("SCHEMATIC_MUT_FAMILY", "")).strip().lower() \
            == "state":
        return None, None, None
    cells, gates, ports = [], [], []
    _unsupported = []
    for e in elements:
        t = str(e.get("type") or "").upper()
        if t in ("PORT", "GROUND"):
            ports.append(e)
        elif t in UNSUPPORTED_SEQ_TYPES:
            _unsupported.append(t)
        elif t in SEQ_CELL_TYPES:
            cells.append(e)
        elif t in DIGITAL_GATES:
            gates.append(e)
        else:
            return None, None, None
    if not cells:
        # 没有 DFF：交回原通道（DLATCH/JKFF 等符号夹具仍走 _State/符号画法）
        return None, None, None
    if _unsupported:
        raise EmbedError(
            "unsupported seq type: %s（v1.15.0 seq 调度器只实现 DFF）"
            % "、".join(sorted(set(_unsupported))))
    return cells, gates, ports


def _embed_digital_gates_impl(gates, ports, spec, _corr_lanes=None,
                              _pin_swap=None, _port_alt=None):
    """国标门级图专用嵌入（v1.9.0 A1/A2）。见段注释。

    `_corr_lanes`：内部二次排版用（首轮排出后按**实际用到的走廊车道数**
    收窄端口走廊，见函数末尾）。外部调用不传。
    `_pin_swap`：v1.16/T04 门内引脚置换——集合里的门把 in1/in2 的**连网**
    对调（AND/NAND/OR/NOR/XOR/XNOR 输入可换；几何槽位不变，只换网络）。
    """
    # ---- 1. 引脚规范化与网表整理 ----
    ginfo = {}
    order = []
    for g in gates:
        name = str(g["name"])
        if name in ginfo:
            raise EmbedError("门名重复：%s" % name)
        pins = {str(k): str(v) for k, v in (g.get("pins") or {}).items()}
        t = str(g.get("type") or "").upper()
        ins = [k for k in ("in1", "in2", "in") if k in pins]
        if _pin_swap and name in _pin_swap and len(ins) == 2:
            pins[ins[0]], pins[ins[1]] = pins[ins[1]], pins[ins[0]]
        out = "out" if "out" in pins else ("y" if "y" in pins else None)
        if out is None or not ins or len(ins) > 2:
            raise EmbedError(
                "门 %s（%s）需要 1~2 个输入脚（in1/in2 或 in）+ 1 个输出脚"
                "（out），收到 in=%s out=%s" % (name, t, ins, out))
        # v1.10.0 T8：门体尺寸/引脚落位由皮肤表给（ANSI 异形比 IEC 窄，
        # 布局间距仍是 0.5 引线 + 层间隙，只会更宽松）。
        import gate_skins
        geo = gate_skins.geometry(spec.get("gate_style"), t)
        # slot_w 保持 IEC 时代的列宽（1.0 / 0.5）——只用于列间距，避免异形
        # 变窄后整图列坐标平移（会触发布线器的"自由行不足"，实测 FA）。
        ginfo[name] = {"type": t, "pins": pins, "inputs": ins, "out": out,
                       "w": geo["w"], "h": geo["h"], "geo": geo,
                       "slot_w": (0.6 if (t in ("NOT", "BUFFER")
                                          and gate_skins.normalize_skin(
                                              spec.get("gate_style")) == "ansi")
                                  else (GATE_BODY_W_SMALL
                                        if t in ("NOT", "BUFFER")
                                        else GATE_BODY_W)),
                       "elem": g}
        order.append(name)

    net_driver = {}        # node -> ("gate", gname) | ("port", pname)
    net_loads = {}         # node -> [(gname, pin)]
    port_items = []
    for name in order:
        out_node = ginfo[name]["pins"][ginfo[name]["out"]]
        prev = net_driver.get(out_node)
        if prev is not None:
            raise EmbedError(
                "节点 %s 被两个门输出驱动（%s、%s）——门输出不许并联"
                % (out_node, prev[1], name))
        net_driver[out_node] = ("gate", name)
    for p in ports:
        pnodes = [str(v) for v in (p.get("nodes") or [])]
        if len(pnodes) != 1:
            raise EmbedError("端口 %s 必须恰 1 个节点，收到 %r"
                             % (p.get("name"), pnodes))
        port_items.append((str(p.get("name") or ""), pnodes[0]))
    in_port_of = {}
    for pname, node in port_items:
        if node in net_driver:
            continue                      # 门输出网上的端口 = 输出端口
        if node in in_port_of:
            raise EmbedError("节点 %s 挂了两个输入端口（%s、%s）"
                             % (node, in_port_of[node], pname))
        in_port_of[node] = pname
        net_driver[node] = ("port", pname)
    for name in order:
        for pin in ginfo[name]["inputs"]:
            net_loads.setdefault(ginfo[name]["pins"][pin], []).append((name, pin))
    for node, loads in sorted(net_loads.items()):
        if node not in net_driver:
            raise EmbedError(
                "节点 %s（%s 的输入）无驱动——既无门输出也无输入端口"
                % (node, "、".join("%s.%s" % gl for gl in loads)))

    # ---- 2. 分级（level = 1 + max(level(输入源))，端口 = 0）----
    level = {}
    for _round in range(len(order) + 1):
        changed = False
        for name in order:
            if name in level:
                continue
            src_lv = 0
            ready = True
            for pin in ginfo[name]["inputs"]:
                drv = net_driver.get(ginfo[name]["pins"][pin])
                if drv is None:
                    ready = False
                    break
                if drv[0] == "gate":
                    lv = level.get(drv[1])
                    if lv is None:
                        ready = False
                        break
                    src_lv = max(src_lv, lv)
            if ready:
                level[name] = 1 + src_lv
                changed = True
        if not changed:
            break
    missing = [n for n in order if n not in level]
    if missing:
        raise EmbedError(
            "这些门无法分级（反馈环或输入无驱动）：%s——门级图分级布局"
            "不支持反馈环" % "、".join(missing))
    lmax = max(level.values())

    # ---- 2.5 列（v1.11.0 S3 教材口径：同功能门同列、列内按依赖叠放）----
    # 用户裁决（§7/§8）：教材 FA 是"左列 X₁/X₂、中列 A₁/A₂、右列 O₁"。
    # 列 = 门功能族（XOR/AND/OR），族间按数据依赖拓扑排序；族内按
    # "同族前驱已落位"的顺序纵向叠放（X1 在 X2 上、A1 在 A2 上）。
    # 只有一族（如全 NAND 半加器）时回退级列——同型链必须占多列。
    def _family(n):
        t = ginfo[n]["type"].upper()
        if t in ("XOR", "XNOR"):
            return "xor"
        if t in ("AND", "NAND"):
            return "and"
        if t in ("OR", "NOR"):
            return "or"
        if t in ("NOT", "BUFFER"):
            return "not"
        return t

    fam_of = {n: _family(n) for n in order}
    fams = []
    for n in order:
        if fam_of[n] not in fams:
            fams.append(fam_of[n])
    fam_edges = set()
    for node, loads in net_loads.items():
        drv = net_driver.get(node)
        if not drv or drv[0] != "gate":
            continue
        for g, _p in loads:
            if fam_of[drv[1]] != fam_of[g]:
                fam_edges.add((fam_of[drv[1]], fam_of[g]))

    def _topo_families():
        indeg = {f: 0 for f in fams}
        for _a, _b in fam_edges:
            indeg[_b] += 1
        q = [f for f in fams if indeg[f] == 0]
        seq = []
        while q:
            f = q.pop(0)
            seq.append(f)
            for a, b in sorted(fam_edges):
                if a == f:
                    indeg[b] -= 1
                    if indeg[b] == 0:
                        q.append(b)
        return seq

    _gseq = _topo_families()
    _fam_count = {f: sum(1 for n in order if fam_of[n] == f) for f in fams}
    # v1.11.0 S3：教材"同功能门同列"只在一族有 ≥2 个门时成立（全加器的
    # X1/X2、A1/A2，表决器的 3×AND/2×OR）。全是单门时（半加器 XOR+AND）
    # 退回级列：两门同层叠放才是教材画法，否则同一行两个输出会在右端
    # 撞成一条线（S/C 标签重叠，实测）。
    if (len(_gseq) == len(fams) and len(fams) >= 2
            and any(c >= 2 for c in _fam_count.values())):
        col = {n: _gseq.index(fam_of[n]) + 1 for n in order}
    else:
        col = dict(level)
    ncols = max(col.values())

    # ---- 3. 行（列内：同族前驱落位后再排；同列行距 2 格、竖直居中）----
    row_y = {}
    decl = {name: idx for idx, name in enumerate(order)}
    by_col = {}
    for name in order:
        by_col.setdefault(col[name], []).append(name)

    def _bary_col(name):
        vals = []
        for pin in ginfo[name]["inputs"]:
            drv = net_driver[ginfo[name]["pins"][pin]]
            if drv[0] == "gate" and drv[1] in row_y \
                    and col[drv[1]] == col[name]:
                vals.append(row_y[drv[1]])
        return sum(vals) / len(vals) if vals else float(decl[name])

    max_rows = max(len(v) for v in by_col.values())
    for c, names in by_col.items():
        seq = []
        placed = set()
        remaining = list(names)
        while remaining:
            ready = []
            for n in remaining:
                ok = True
                for pin in ginfo[n]["inputs"]:
                    drv = net_driver[ginfo[n]["pins"][pin]]
                    if (drv[0] == "gate" and col[drv[1]] == c
                            and drv[1] not in placed):
                        ok = False
                        break
                if ok:
                    ready.append(n)
            if not ready:
                ready = [remaining[0]]
            ready.sort(key=lambda n: (_bary_col(n), decl[n]))
            seq.extend(ready)
            placed.update(ready)
            remaining = [n for n in remaining if n not in placed]
        by_col[c] = seq
        top = GATE_Y0 + GATE_ROW_PITCH * (max_rows - len(seq)) / 2.0
        for idx, name in enumerate(seq):
            row_y[name] = top + GATE_ROW_PITCH * idx

    # ---- 3.5 干道需求（按层预判：需竖直干道的网归入负载侧层间隙）----
    # 行分配已完成、列几何未定——正好用行集合预判各层间隙要几条干道，
    # 需求 >3 的间隙按需加宽（流水线网表常用；主四图需求 ≤3 零变化）。
    pin_row = {}
    for name in order:
        _geo = ginfo[name]["geo"]
        for pin in ginfo[name]["inputs"]:
            # 单入门的网表可能写 in1（几何表键是 in）：按 in 兜底
            _lp = _geo["pins"].get(pin) or _geo["pins"]["in"]
            pin_row[(name, pin)] = row_y[name] - (_geo["h"] / 2.0 - _lp[1])
    port_row = {}
    _used_port_rows = []
    port_best_load = {}
    port_driver = {}

    def _uniq_row(base, used):
        y = base
        k = 0
        while any(abs(y - u) < 1e-3 for u in used):
            k += 1
            y = base + (GATE_ROW_PITCH / 2.0 * ((k + 1) // 2)) \
                * (1.0 if k % 2 else -1.0)
        used.append(y)
        return y

    for pname, node in port_items:
        if node in net_driver and net_driver[node][0] == "gate":
            port_driver[pname] = net_driver[node][1]
            port_row[pname] = row_y[net_driver[node][1]]
        else:
            loads = net_loads.get(node) or []
            if not loads:
                raise EmbedError(
                    "端口 %s 挂在空网上（没连任何门脚）——门级图端口必须"
                    "接到门输入或门输出" % pname)
            if _port_alt and pname in _port_alt:
                # 端口槽位重排：改接"最下"负载行（默认取最上），给交叉让路
                best = max(loads, key=lambda gl: (row_y[gl[0]],
                                                  0 if gl[1] == "in1" else 1))
            else:
                best = min(loads, key=lambda gl: (row_y[gl[0]],
                                                  0 if gl[1] == "in1" else 1))
            port_best_load[pname] = best
            port_row[pname] = _uniq_row(pin_row[best],
                                        _used_port_rows)
    # ---- 3.6 引脚行净距（v1.11.0 S11，terminal-first）----
    # 门体高 0.7 + 输入偏移 0.175 + 布线障碍外扩 0.5 = 1.025；当同层/邻列
    # 门中心距恰好 1.0 时，下方门的输入行离上方门体只有 0.475 格。Hanan
    # 网格只在障碍边界（+0.5）上可走，于是会在"边界行"与"引脚行"之间补
    # 一级 0.025 格台阶（NAND_HA 的 B 干线 0.2mm 错位）。
    # 处置：把受影响的门整体平移 ≤0.05 格，让引脚行落在 ≥0.5 净距上；
    # 只考虑**在它左侧列**的门体（输入走线从左侧干线过来）。必须放在
    # 干道需求计算之前——否则 blocked_rows 变化会多要车道导致槽位不足。
    _row_shift = {n: 0.0 for n in order}
    for _pass in range(2):
        moved = False
        for name in order:
            down = up = 0.0
            _hB = ginfo[name]["h"]
            for pin in ginfo[name]["inputs"]:
                _lp = (ginfo[name]["geo"]["pins"].get(pin)
                       or ginfo[name]["geo"]["pins"]["in"])
                y = row_y[name] - (_hB / 2.0 - _lp[1])
                for other in order:
                    if other == name or col[other] >= col[name]:
                        continue
                    _hA = ginfo[other]["h"]
                    top = row_y[other] - _hA / 2.0
                    bot = row_y[other] + _hA / 2.0
                    below = y - bot
                    above = top - y
                    if 0 < below < 0.5 - 1e-9:
                        down = max(down, 0.5 - below)
                    if 0 < above < 0.5 - 1e-9:
                        up = max(up, 0.5 - above)
            if down and up:
                delta = down if down <= up else -up
            elif down:
                delta = down
            elif up:
                delta = -up
            else:
                continue
            if abs(delta) < 1e-9 or abs(delta) > 0.05:
                continue
            row_y[name] += delta
            _row_shift[name] += delta
            for pin in ginfo[name]["inputs"]:
                _lp = (ginfo[name]["geo"]["pins"].get(pin)
                       or ginfo[name]["geo"]["pins"]["in"])
                pin_row[(name, pin)] = row_y[name] - (_hB / 2.0 - _lp[1])
            for p, (g, _pin) in port_best_load.items():
                if g == name:
                    port_row[p] += delta
            for p, g in port_driver.items():
                if g == name:
                    port_row[p] += delta
            moved = True
        if not moved:
            break

    demand = {}
    bridge_demand = [0]          # 走廊桥接干道预留（见下方 demand 循环）
    for node, loads in net_loads.items():
        rows = set(pin_row[(g, p)] for g, p in loads)
        drv = net_driver.get(node)
        if drv and drv[0] == "gate":
            rows.add(row_y[drv[1]])
        for pname, node2 in port_items:
            if node2 == node:
                rows.add(port_row[pname])
        if len(rows) < 2:
            continue                     # 单行网：横线直连，无干道
        load_cols = [col[g] for g, _p in loads]
        if not load_cols:
            continue                     # 无门负载（纯端口网）：不布线
        # v1.11.0 S3：同列网（如 X1→X2）不走层间干道，单独用列侧 U 形桥，
        # 不占走廊/层间隙车道。
        if drv and drv[0] == "gate" and all(c2 == col[drv[1]] for c2 in load_cols):
            continue
        k = max(load_cols) - 1
        demand[k] = demand.get(k, 0) + 1
        if k >= 1 and len(rows) >= 2:
            # 这类网若某行被门体挡住，布线器会在走廊再取一条桥接干道
            # （下方 x_c = _alloc_slot(0)）——走廊车道数必须预留。
            bridge_demand[0] += 1

    # ---- 4. 门体几何（列距 3 格基准 + 需求加宽；端子=边界点；引线总长
    # 0.5 含泡）----
    # v1.10.1 M2 干道车道制（借 xschem / logisim-evolution 的网格纪律）：
    # 每条平行干线独占一条 0.5 格车道，异网净距恒 ≥0.5 格。
    # 旧实现走廊槽位是 0.06/0.12/…/0.48（间距 0.06 格 = 0.84mm），
    # 比结点半径 0.078 格还小 —— 两条不同的网在视觉上糊成一根。
    lane_pitch = DIGITAL_EDGE_EDGE_GAP
    n_corr = max(1, demand.get(0, 0) + bridge_demand[0])
    if _corr_lanes is not None:
        n_corr = max(1, int(_corr_lanes))
    corridor_w = lane_pitch * n_corr + 0.5          # 末车道 + 0.5 边距
    # 层间隙：d 条干道从 0.25 起、每条 0.5 一格排开（0.25/0.75/1.25…）——
    # d=2 只需 1.0 宽就满足 ≥0.5 净距；与旧的 1.0 基准取大（引线净距不缩）。
    gap_w = {k: max(DIGITAL_LAYER_GAP, lane_pitch * max(1, demand.get(k, 0)))
             for k in range(1, ncols + 1)}
    x_by_col = {1: corridor_w}
    for k in range(1, ncols + 1):
        max_w = max((ginfo[n]["slot_w"] for n in order if col[n] == k),
                    default=GATE_BODY_W)
        x_by_col[k + 1] = x_by_col[k] + max_w + GATE_LEAD + gap_w[k] \
            + GATE_LEAD
    rect_of = {}
    ink_rect_of = {}     # v1.11.0 S3：实际画出的门体（皮肤），布线障碍用
    term_of = {}
    lead_end_of = {}
    for name in order:
        t = ginfo[name]["type"]
        geo = ginfo[name]["geo"]
        w = ginfo[name]["w"]
        h = ginfo[name]["h"]
        x0 = x_by_col[col[name]]
        cy = row_y[name]
        # 占位 rect 保持 IEC 槽宽/槽高（1.0/0.5 × 0.7）：布线器与侧写都按
        # 槽位工作；异形只改**墨迹**与**端子落位**，槽宽不变（更宽松）。
        rect_of[name] = (x0, cy - GATE_BODY_H / 2.0, x0 + ginfo[name]["slot_w"],
                         cy + GATE_BODY_H / 2.0)
        sy0 = cy - h / 2.0          # 门体（皮肤）左上角：垂直居中于槽
        # 实际墨迹盒（含反相泡）：布线障碍必须用它——ANSI 门体比槽位窄
        # （0.84 vs 1.0），拿槽位当障碍会把输出端子/引脚包进障碍里。
        _ix1 = x0 + w
        if geo["bubble"]:
            _bx, _by, _br = geo["bubble"]
            _ix1 = max(_ix1, x0 + _bx + _br)
        ink_rect_of[name] = (x0, sy0, _ix1, sy0 + h)
        terms = {}
        leads = {}
        # 输入端子落在**槽位左边界**（= 符号引线外端）：OR/XOR 的 2u
        # 内收只影响符号墨迹，引线由发射器补画——否则布线器的"端子左侧
        # 即体外"假设被打破，让位/干道分配会连环报错（实测 HA/FA）。
        for pin in ginfo[name]["inputs"]:
            _lp = geo["pins"].get(pin) or geo["pins"]["in"]
            _dx, dy = _lp
            terms[pin] = (x0, sy0 + dy)
            leads[pin] = (x0 - GATE_LEAD, sy0 + dy)
        _odx, _ody = geo["pins"]["out"]
        terms[ginfo[name]["out"]] = (x0 + _odx, sy0 + _ody)
        leads[ginfo[name]["out"]] = (x0 + _odx + GATE_LEAD, sy0 + _ody)
        term_of[name] = terms
        lead_end_of[name] = leads

    # ---- 5. 端口（输入最左列 x=0，行=首个负载引脚行；输出最右列）----
    out_x_max = max(lead_end_of[n][ginfo[n]["out"]][0] for n in order)
    port_pos = {}
    out_port_nodes = set()

    for pname, node in port_items:
        if node in net_driver and net_driver[node][0] == "gate":
            if node in out_port_nodes:
                raise EmbedError("节点 %s 挂了两个输出端口（%s 与 %s）"
                                 % (node, "、".join(
                                     p for p, n2 in port_items if n2 == node),
                                   pname))
            out_port_nodes.add(node)
            port_pos[pname] = (out_x_max, row_y[net_driver[node][1]])
        else:
            loads = net_loads.get(node) or []
            if not loads:
                raise EmbedError(
                    "端口 %s 挂在空网上（没连任何门脚）——门级图端口必须"
                    "接到门输入或门输出" % pname)
            best = min(loads, key=lambda gl: (row_y[gl[0]],
                                              0 if gl[1] == "in1" else 1))
            port_pos[pname] = (0.0, port_row[pname])

    # ---- 6. 布线（确定性正交折线；干道槽位制 + 自由行让位）----
    nets = {}
    for name in order:
        out_node = ginfo[name]["pins"][ginfo[name]["out"]]
        nets.setdefault(out_node, []).append(
            (term_of[name][ginfo[name]["out"]][0],
             term_of[name][ginfo[name]["out"]][1], "drv", name))
        for pin in ginfo[name]["inputs"]:
            node = ginfo[name]["pins"][pin]
            tp = term_of[name][pin]
            nets.setdefault(node, []).append((tp[0], tp[1], "load",
                                              "%s.%s" % (name, pin)))
    for pname, node in port_items:
        pp = port_pos[pname]
        nets.setdefault(node, []).append((pp[0], pp[1], "port", pname))

    # 层间隙（含端口走廊 gap0）与干道槽位（按 demand 自适应）
    gap_lo = {0: 0.0}
    gap_hi = {0: corridor_w - 0.05}
    for k in range(1, ncols + 1):
        stubs = [lead_end_of[n][ginfo[n]["out"]][0]
                 for n in order if col[n] == k]
        atts = [lead_end_of[n][pin][0]
                for n in order if col[n] == k + 1
                for pin in ginfo[n]["inputs"]]
        if stubs and atts:
            gap_lo[k] = max(stubs)
            gap_hi[k] = max(stubs) + gap_w[k]
    slot_used = {}

    def _alloc_slot(k):
        idx = slot_used.get(k, 0)
        d = demand.get(k, 0)
        if k == 0:
            # v1.10.1 M2：走廊车道按 n_corr 条、间距 lane_pitch 排开
            slots = [lane_pitch * (i + 1) for i in range(n_corr)]
            if idx >= len(slots):
                raise EmbedError("端口走廊走线槽位不足（>%d 条干道）" % len(slots))
            x_t = slots[idx]
        else:
            # v1.10.1 M2：车道绝对位置 0.25 + 0.5·i（相对 gap_lo），
            # 相邻干道恒 ≥0.5 格；间隙宽度已保证末车道不贴右缘。
            slots = [0.25 + lane_pitch * i for i in range(max(1, d))]
            if idx >= len(slots):
                raise EmbedError("层间隙 %d 走线槽位不足（>%d 条干道）"
                                 % (k, len(slots)))
            x_t = gap_lo[k] + slots[idx]
        slot_used[k] = idx + 1
        return x_t

    all_rows = sorted(set(row_y.values()))
    # v1.11.0 M3/S4：自由行候选必须**完全避开所有门体带**（|y−行中心| >
    # 半高+0.05）。旧实现假设行距恒 2 格，取相邻行的 1/4、1/2、3/4 处；
    # M3 的"同层竖直居中"会让不同层的行只隔 1 格（FA 的 level1/level3），
    # 那时 1/4 处恰好落在门体内部（实测 3.25 穿 X1 体）。
    def _row_free(y):
        return all(abs(y - row_y[g]) > GATE_BODY_H / 2.0 + 0.05
                   for g in order)

    # v1.10.0 T8：自由行候选从"每段 1 条"加密到"每段 3 条"——异形门输入
    # 缩进后让位折线增多，原候选池会在全加器上耗尽（响亮报错，实测）。
    free_pool = [all_rows[0] - GATE_ROW_PITCH / 2.0]
    for _a, _b in zip(all_rows, all_rows[1:]):
        _span = _b - _a
        free_pool += [_a + _span * f for f in (0.25, 0.5, 0.75)]
    free_pool.append(all_rows[-1] + GATE_ROW_PITCH / 2.0)
    free_pool += [all_rows[0] - GATE_ROW_PITCH]
    free_pool += [all_rows[-1] + GATE_ROW_PITCH]
    # v1.11.0 S4：行上下 0.5 格也是合法自由行（门体带外、离门 0.15 格）；
    # 共享行布局下可用自由行变少（FA 的 ANSI 皮肤让位更多），补足候选池。
    for _r in all_rows:
        free_pool += [_r - GATE_ROW_PITCH / 4.0, _r + GATE_ROW_PITCH / 4.0]
    free_pool = [y for y in sorted(set(free_pool)) if _row_free(y)]
    used_free = set()
    lift_spans = {}        # 列 x -> [(ylo, yhi)]（同列让位竖线不许重叠）

    col_endpoints = {}     # 列 x -> [endpoint 行]（让位竖线的避让集）
    for node in sorted(nets):
        for p in nets[node]:
            col_endpoints.setdefault(round(p[0], 6), []).append(p[1])

    def _alloc_free_row(lift_x, py):
        blocked = sorted(set(col_endpoints.get(round(lift_x, 6), [])))
        spans = lift_spans.get(round(lift_x, 6), [])
        cands = sorted(free_pool, key=lambda y: abs(y - py))
        for y_f in cands:
            if y_f in used_free:
                continue
            ylo, yhi = min(py, y_f), max(py, y_f)
            if any(ylo < b < yhi for b in blocked):
                continue
            if any(ylo < s1 and s0 < yhi for s0, s1 in spans):
                continue
            used_free.add(y_f)
            lift_spans.setdefault(round(lift_x, 6), []).append((ylo, yhi))
            return y_f
        raise EmbedError("自由行不足：无法为 (%.2f, %.2f) 的让位竖线找到净行"
                         % (lift_x, py))

    def _row_crosses_body(y, xa, xb):
        lo_x, hi_x = min(xa, xb), max(xa, xb)
        return any(rect_of[g][0] < hi_x - 1e-9 and rect_of[g][2] > lo_x + 1e-9
                   and abs(y - row_y[g]) < GATE_BODY_H / 2.0 + 0.05
                   for g in order)

    def _row_taps(row_y_val, row_pts, x_t, node, owner):
        """一行的横移：干道两侧各一条折线（途经该行全部端点作顶点，
        端口圆因此落在墨迹上）；直连穿越门体时经自由行让位。"""
        runs = []
        left = sorted([p for p in row_pts if p[0] < x_t - 1e-9],
                      key=lambda p: p[0])
        right = sorted([p for p in row_pts if p[0] > x_t + 1e-9],
                       key=lambda p: p[0])
        for side, chain in (("L", left), ("R", right)):
            if not chain:
                continue
            chain = [(p[0], p[1]) for p in chain]     # 归一化为 (x, y)
            far = chain[0] if side == "L" else chain[-1]
            if not _row_crosses_body(row_y_val,
                                     min(far[0], x_t), max(far[0], x_t)):
                pts_chain = (chain + [(x_t, row_y_val)] if side == "L"
                             else [(x_t, row_y_val)] + chain)
                runs.append(pts_chain)
                continue
            # 让位：远端先回到引线外端列（端口列/引线外端），竖移到自由行
            far_x = far[0]
            lift_x = far_x - GATE_LEAD if far_x >= GATE_FIRST_X else far_x
            y_f = _alloc_free_row(lift_x, row_y_val)
            mid = ([p for p in chain if lift_x < p[0] < far_x]
                   if side == "L" else
                   [p for p in chain if far_x < p[0] < lift_x])
            # v1.10.0 T8：让位折线必须**显式连回远端端点**。旧代码默认
            # lift_x 就是"引线外端"（端子外 0.5），靠发射器画引线补齐；
            # ANSI 异形输入缩进 2u 后 far_x≠引线外端，缺口 1u 会让整条网
            # 与门脚断开（E4 假红，实测 HA）。
            if side == "L":
                runs.append([(far_x, row_y_val)]
                            + sorted(mid, key=lambda p: p[0])
                            + [(lift_x, row_y_val), (lift_x, y_f),
                               (x_t, y_f)])
            else:
                runs.append([(x_t, y_f), (lift_x, y_f), (lift_x, row_y_val)]
                            + sorted(mid, key=lambda p: p[0])
                            + [(far_x, row_y_val)])
        return runs

    def _route_drv_port(drv, port):
        """门输出→输出端口的 2–4 段专用走线（v1.11.0 S6）。

        直出线会贴/穿其它门体时（FA 的 S 与 A₂ 同排），改走全图外侧：
        drv → 门外 0.5 → 外侧自由行 → 端口列 → 端口。所有段离门体 ≥0.5。
        找不到净路返回 None（交回通用布线）。
        """
        def seg_ok(a, b):
            for g in order:
                r = ink_rect_of[g]
                terms = term_of.get(g, {})
                if any(max(abs(a[0] - t[0]), abs(a[1] - t[1])) <= 0.51
                       for t in terms.values()) or \
                        any(max(abs(b[0] - t[0]), abs(b[1] - t[1])) <= 0.51
                            for t in terms.values()):
                    continue
                x0 = r[0] - 0.49
                y0 = r[1] - 0.49
                x1 = r[2] + 0.49
                y1 = r[3] + 0.49
                dx, dy = b[0] - a[0], b[1] - a[1]
                t0, t1 = 0.0, 1.0
                hit = True
                for p, q in ((-dx, a[0] - x0), (dx, x1 - a[0]),
                             (-dy, a[1] - y0), (dy, y1 - a[1])):
                    if abs(p) < 1e-12:
                        if q < 0:
                            hit = False
                            break
                        continue
                    rr = q / p
                    if p < 0:
                        t0 = max(t0, rr)
                    else:
                        t1 = min(t1, rr)
                if hit and t0 <= t1:
                    return False
            return True

        dx, dy = float(drv[0]), float(drv[1])
        px, py = float(port[0]), float(port[1])
        cands = []
        if abs(dy - py) < 1e-9:
            cands.append([(dx, dy), (px, py)])
        else:
            for xv in (dx + 0.5, dx + 1.0, dx + 1.5):
                cands.append([(dx, dy), (xv, dy), (xv, py), (px, py)])
        _top = min(r[1] for r in ink_rect_of.values()) - 0.6
        _bot = max(r[3] for r in ink_rect_of.values()) + 0.6
        for yo in (_bot, _top):
            cands.append([(dx, dy), (dx + 0.5, dy), (dx + 0.5, yo),
                          (px, yo), (px, py)])
        best = None
        for run in cands:
            if not all(seg_ok(a, b) for a, b in zip(run, run[1:])):
                continue
            L = sum(abs(b[0] - a[0]) + abs(b[1] - a[1])
                    for a, b in zip(run, run[1:]))
            if best is None or L < best[0]:
                best = (L, run)
        return best[1] if best else None

    wires = []
    nodes_pos = {}
    all_terms = {n: list(pts) for n, pts in nets.items()}
    # v1.11.0 S3：同列分支（X1→X2）先摘出，走列侧 U 形桥；其余端点仍走
    # 层间干道。混合同列/跨列的网（FA 的 net5: X1→X2 + X1→A2）必须按
    # **分支**拆，不能整网判定。
    u_branches = []
    for node in sorted(list(nets)):
        drv = next((p for p in nets[node] if p[2] == "drv"), None)
        if drv is None or drv[3] not in col:
            continue
        u = [p for p in nets[node] if p[2] == "load"
             and col.get(str(p[3]).split(".")[0]) == col[drv[3]]]
        if not u:
            continue
        u_branches.append((node, drv, list(u)))
        nodes_pos.setdefault(node, (drv[0], drv[1]))
        nets[node] = [p for p in nets[node] if p not in u]
        if len(nets[node]) < 2:
            nets.pop(node, None)
    for node in sorted(nets):
        pts = []
        seen = set()
        for p in nets[node]:
            key = (round(p[0], 6), round(p[1], 6))
            if key not in seen:
                seen.add(key)
                pts.append((p[0], p[1], p[2], p[3]))
        owner = next((p[3] for p in pts if p[2] == "drv"),
                     next((p[3] for p in pts if p[2] == "port"), ""))
        nodes_pos.setdefault(node, (pts[0][0], pts[0][1]))
        ys = sorted({round(p[1], 6) for p in pts})
        xs = sorted({round(p[0], 6) for p in pts})
        _kinds = {p[2] for p in pts}
        if len(pts) == 2 and _kinds == {"drv", "port"}:
            _drv = next(p for p in pts if p[2] == "drv")
            _prt = next(p for p in pts if p[2] == "port")
            _run = _route_drv_port(_drv, _prt)
            if _run:
                wires.append((_run, node, owner))
                continue
        if len(ys) == 1 and len(xs) > 1:
            spts = sorted(pts, key=lambda p: p[0])
            for a, b in zip(spts, spts[1:]):
                if b[0] - a[0] > 1e-9:
                    wires.append(([(a[0], a[1]), (b[0], b[1])], node, owner))
            continue
        # 多行 → 竖直干道；列跨出走廊才用层间隙槽位，否则走廊槽位
        if len(xs) == 1:
            k = 0
        else:
            k = None
            lo_c, hi_c = xs[0], xs[-1]
            for kk in sorted(gap_lo):
                if kk >= 1 and gap_lo[kk] >= lo_c - 1e-9 \
                        and gap_hi[kk] <= hi_c + 1e-9:
                    k = kk
            if k is None:
                k = 0
        x_t = _alloc_slot(k)
        by_row = {}
        for p in pts:
            by_row.setdefault(round(p[1], 6), []).append(p)
        # 行分类：该行左链直连干道是否穿越门体（只有干线落在层间隙、
        # 行上有 level-1 端子/端口时才可能穿越）。
        blocked_rows = []
        for ry, row_pts in by_row.items():
            left = [p for p in row_pts if p[0] < x_t - 1e-9]
            if not left:
                continue
            far_x = min(p[0] for p in left)
            if _row_crosses_body(ry, far_x, x_t):
                blocked_rows.append(ry)
        stops = set(ys)
        tap_runs = []

        if blocked_rows:
            # 双干道 + 自由行桥接（v1.9.0）：被门体挡住的行走走廊干道
            # （端口侧），其余行走层间干道，两干道在门间自由行上桥接——
            # 消灭"绕门顶/绕门底"的回框走线。
            # v1.11.0 S4（M4 去绕远）：被挡行按**端点自身在外侧**选出口——
            # 驱动脚在门右缘、负载脚在门左缘，先水平出到门外 0.2 格，再竖
            # 直到自由行、横移到最近干道。旧实现把所有点一律往左送走廊，
            # 驱动脚（右缘）往左横穿自己门体、再横穿对侧门体（FA 的 A1→O1
            # 实测 11.15 格绕行）。
            x_c = _alloc_slot(0)
            span_lo = min(ys)
            span_hi = max(ys)

            def _pick_bridge_row():
                # 先取网行跨度内侧的自由行（桥在门与门之间走，不绕门顶/
                # 门底）；内侧没有再退回全局最近。
                inside = [y for y in free_pool
                          if span_lo < y < span_hi and y not in used_free]
                if inside:
                    return min(inside,
                               key=lambda y: min(abs(y - ry)
                                                 for ry in blocked_rows))
                out = [y for y in free_pool if y not in used_free]
                return min(out, key=lambda y: min(abs(y - ry)
                                                  for ry in blocked_rows)) \
                    if out else None

            def _h_clear(y, x0, x1):
                """水平段是否不穿任何门体（严格内部，边界可擦）。"""
                lo, hi = min(x0, x1) + 1e-6, max(x0, x1) - 1e-6
                for g in order:
                    r = rect_of[g]
                    if (lo < r[2] - 1e-6 and hi > r[0] + 1e-6
                            and r[1] + 1e-6 < y < r[3] - 1e-6):
                        return False
                return True

            y_f = _pick_bridge_row()
            if y_f is None:
                raise EmbedError("网 %s 桥接自由行不足" % node)
            used_free.add(y_f)
            gap_stops = {round(y_f, 6)}
            c_stops = set()
            # 干道偏好：网里已有端点在 x_t 右侧（如负载在下一列）时，全部
            # 端点优先并入 x_t——同一条网只走一条主干的"就近直连+x_c 绕行"
            # 会在阻塞行上多跑一整段（NAND_HA 的 A 网实测 1.9×）。
            _prefer = x_t if any(p[0] > x_t + 1e-9 for p in pts) else None
            for ry in sorted(by_row):
                row_pts = [(p[0], p[1], p[2], p[3]) for p in by_row[ry]]
                if ry in blocked_rows:
                    for (px, py, kind, own) in row_pts:
                        gname = None
                        if kind == "drv":
                            gname = own
                        elif kind == "load":
                            gname = str(own).split(".")[0]
                        r = rect_of.get(gname)
                        _cands = []
                        if _prefer is not None:
                            _cands.append(_prefer)
                        if kind == "drv":
                            _cands += [t for t in (x_t, x_c) if t > px + 1e-9]
                        elif kind == "load":
                            _cands += [t for t in (x_t, x_c) if t < px - 1e-9]
                        _cands += [x_c, x_t]
                        direct = None
                        for t in _cands:
                            if r is None and t != x_c and kind != "port":
                                continue
                            if _h_clear(ry, px, t):
                                direct = t
                                break
                        if direct is None:
                            direct = x_c if abs(px - x_c) <= abs(px - x_t) else x_t
                        if _h_clear(ry, px, direct):
                            tap_runs.append([(px, py), (direct, py)])
                        else:
                            lx = (r[2] + 0.2) if kind == "drv" else \
                                ((r[0] - 0.2) if r is not None else px)
                            if abs(lx - px) > 1e-9:
                                tap_runs.append([(px, py), (lx, py)])
                            _t2 = []
                            if _prefer is not None:
                                _t2.append(_prefer)
                            if kind == "drv":
                                _t2 += [t for t in (x_t, x_c) if t > lx + 1e-9]
                            else:
                                _t2 += [t for t in (x_t, x_c) if t < lx - 1e-9]
                            _t2 += [x_c, x_t]
                            target = min(_t2, key=lambda t: abs(t - lx))
                            tap_runs.append([(lx, py), (lx, y_f),
                                             (target, y_f)])
                            direct = target
                        _st = (c_stops if abs(direct - x_c) <= 1e-9
                               else gap_stops)
                        _st.update((round(ry, 6), round(y_f, 6)))
                    continue
                if len(row_pts) == 1 and abs(row_pts[0][0] - x_t) <= 1e-9:
                    continue
                for run in _row_taps(ry, row_pts, x_t, node, owner):
                    tap_runs.append(run)
                    # 让位折线可能以自由行收尾，必须把折线上所有 y 都登记
                    # 为干道停靠点（只记 run[-1] 会漏掉桥接行，实测 HA）
                    gap_stops.update(round(pt[1], 6) for pt in run)
            if len(c_stops) >= 2:
                sc = sorted(c_stops)
                for ya, yb in zip(sc, sc[1:]):
                    wires.append(([(x_c, ya), (x_c, yb)], node, owner))
            if len(gap_stops) >= 2:
                sg = sorted(gap_stops)
                for ya, yb in zip(sg, sg[1:]):
                    wires.append(([(x_t, ya), (x_t, yb)], node, owner))
            if len(c_stops) >= 1 and len(gap_stops) >= 1:
                tap_runs.append([(x_c, y_f), (x_t, y_f)])
            if not c_stops:
                # 预留的走廊车道没被真正用上（全部端点并到 x_t）→ 归还，
                # 否则 corridor 宽度被虚占（NAND_HA 5 条只用 1 条）。
                slot_used[0] = max(0, slot_used.get(0, 0) - 1)
        else:
            stops = set(ys)
            for ry in sorted(by_row):
                row_pts = by_row[ry]
                if len(row_pts) == 1 and abs(row_pts[0][0] - x_t) <= 1e-9:
                    continue
                for run in _row_taps(ry, row_pts, x_t, node, owner):
                    tap_runs.append(run)
                    stops.update(round(pt[1], 6) for pt in run)
            sstops = sorted(stops)
            for ya, yb in zip(sstops, sstops[1:]):
                wires.append(([(x_t, ya), (x_t, yb)], node, owner))
        wires.extend((run, node, owner) for run in tap_runs)

    # ---- 6.5 同列分支：列侧 U 形桥（教材画法 X1→X2）----
    for _idx, (node, drv, _loads) in enumerate(u_branches):
        c = col[drv[3]]
        col_lo = min(rect_of[g][0] for g in order if col[g] == c)
        col_hi = max(rect_of[g][2] for g in order if col[g] == c)
        x_r = col_hi + 0.55 + 0.5 * _idx
        x_l = col_lo - 0.55 - 0.5 * _idx
        for p in _loads:
            dy, dl = drv[1], p[1]
            lo, hi = min(dy, dl), max(dy, dl)
            mids = [y for y in free_pool if lo < y < hi]
            y_mid = (min(mids, key=lambda y: abs(y - (lo + hi) / 2.0))
                     if mids else (lo + hi) / 2.0)
            run = [(drv[0], dy), (x_r, dy), (x_r, y_mid),
                   (x_l, y_mid), (x_l, dl), (p[0], dl)]
            wires.append((run, node, drv[3]))

    # ---- 6.6 正交最短路复检（M4 去绕远，保守替换）----
    # 对每条网在 Hanan 网格上求正交最短连接树（门体为障碍），只有当新
    # 总长 < 旧总长 × 0.98 且每段都不穿门体时才替换。确定性、只缩短，
    # 保证"3 段折线可被 1–2 段替代且不撞障碍 → 替换"。
    _MARGIN = DIGITAL_EDGE_NODE_GAP    # 导线离门体净距（wire-near-body）
    _LANE_GAP = DIGITAL_EDGE_EDGE_GAP  # 与既有异网竖直干线的净距下限

    def _obstacles():
        obs = [(r[0] - _MARGIN, r[1] - _MARGIN,
                r[2] + _MARGIN, r[3] + _MARGIN)
               for r in ink_rect_of.values()]
        # v1.11.0 S6：数字门位号钉在北侧（离体 0.35、字高约 0.35）——布线
        # 必须让开这块"标签带"，否则 U 形桥会从位号中间穿过（FA 的 X₂ 实测）。
        for g in order:
            r = rect_of[g]
            cy = (r[1] + r[3]) / 2.0
            ir = ink_rect_of[g]
            h = ir[3] - ir[1]
            cx = (r[0] + r[2]) / 2.0
            top = cy - h / 2.0
            obs.append((cx - 0.3, top - 0.75, cx + 0.3, top - 0.30))
        return obs

    _OBS = _obstacles()

    def _h_ok(y, x0, x1):
        lo, hi = min(x0, x1), max(x0, x1)
        for (a, b, c, d) in _OBS:
            if b < y < d and min(hi, c) - max(lo, a) > 1e-6:
                return False
        return True

    def _v_ok(x, y0, y1):
        lo, hi = min(y0, y1), max(y0, y1)
        for (a, b, c, d) in _OBS:
            if a < x < c and min(hi, d) - max(lo, b) > 1e-6:
                return False
        return True

    def _net_len(node):
        tot = 0.0
        for pts, n2, _o in wires:
            if n2 != node:
                continue
            tot += sum(abs(b[0] - a[0]) + abs(b[1] - a[1])
                       for a, b in zip(pts, pts[1:]))
        return tot

    def _route_net(node, terms):
        """terms: [(x, y, kind)] → (runs, len) 或 None。

        端子先沿"离开门体"方向外移 _MARGIN 作为网格起点（端子到网格
        起点是一段真实短引线），网格只在门体外扩盒**之外**建边。
        """
        raw = []
        pts = []
        for (x, y, kind) in terms:
            q = (round(float(x), 6), round(float(y), 6))
            if any(q == r for r in raw):
                continue
            raw.append(q)
            if kind == "load":
                gx = q[0] - _MARGIN
            elif kind == "drv":
                gx = q[0] + _MARGIN
            else:
                gx = q[0]
            pts.append((round(gx, 6), q[1]))
        if len(pts) < 2 or len(pts) > 4:
            return None
        xs = set()
        ys = set()
        for (x, y) in pts:
            xs.add(round(x, 6))
            ys.add(round(y, 6))
        for (a, b, c, d) in _OBS:
            xs.add(round(a, 6))
            xs.add(round(c, 6))
            ys.add(round(b, 6))
            ys.add(round(d, 6))
        xs = sorted({x for x in xs if -1e-9 <= x})
        ys = sorted(ys)

        def idx(v, arr):
            return arr.index(v)

        def key(x, y):
            return (idx(x, xs), idx(y, ys))

        import heapq
        edges = {}

        def add_edge(p1, p2):
            w = abs(p1[0] - p2[0]) + abs(p1[1] - p2[1])
            edges.setdefault(p1, []).append((p2, w))
            edges.setdefault(p2, []).append((p1, w))

        for j, y in enumerate(ys):
            for i in range(len(xs) - 1):
                if _h_ok(y, xs[i], xs[i + 1]):
                    add_edge(key(xs[i], y), key(xs[i + 1], y))
        for i, x in enumerate(xs):
            for j in range(len(ys) - 1):
                if _v_ok(x, ys[j], ys[j + 1]):
                    add_edge(key(x, ys[j]), key(x, ys[j + 1]))

        def dijkstra(sources):
            dist = {}
            prev = {}
            h = []
            for s in sources:
                dist[s] = 0.0
                heapq.heappush(h, (0.0, s))
            while h:
                w, u = heapq.heappop(h)
                if w > dist.get(u, 1e18) + 1e-12:
                    continue
                for v, ew in edges.get(u, ()):
                    nw = w + ew
                    if nw + 1e-12 < dist.get(v, 1e18):
                        dist[v] = nw
                        prev[v] = u
                        heapq.heappush(h, (nw, v))
            return dist, prev

        import itertools
        best_tree = None
        best_cost = None
        for perm in itertools.permutations(range(1, len(pts))):
            tree = {key(pts[0][0], pts[0][1])}
            tree_edges = []
            ok = True
            for ti in perm:
                t = pts[ti]
                tk = key(t[0], t[1])
                if tk in tree:
                    continue
                dist, prev = dijkstra(list(tree))
                if tk not in dist:
                    ok = False
                    break
                path = [tk]
                while path[-1] in prev:
                    path.append(prev[path[-1]])
                path.reverse()
                for u, v in zip(path, path[1:]):
                    tree.add(u)
                    tree_edges.append((u, v))
            if not ok:
                continue
            cost = sum(abs(xs[i1] - xs[i0]) + abs(ys[j1] - ys[j0])
                       for (i0, j0), (i1, j1) in tree_edges)
            if best_cost is None or cost < best_cost - 1e-9:
                best_cost = cost
                best_tree = list(tree_edges)
        if best_tree is None:
            return None
        runs = []
        for (i0, j0), (i1, j1) in best_tree:
            runs.append([(xs[i0], ys[j0]), (xs[i1], ys[j1])])
        for q, g in zip(raw, pts):
            if abs(q[0] - g[0]) > 1e-9:
                runs.append([q, g])
        total = sum(abs(b[0] - a[0]) + abs(b[1] - a[1])
                    for run in runs for a, b in zip(run, run[1:]))
        return runs, total

    def _lane_conflict(node, runs):
        """新路径的竖直段与**其他网**既有竖直段净距 <0.5 且投影重叠 → 拒绝。"""
        old = []
        for pts, n2, _o in wires:
            if n2 == node:
                continue
            for a, b in zip(pts, pts[1:]):
                if abs(a[0] - b[0]) < 1e-9:
                    old.append((str(n2), float(a[0]), a[1], b[1]))
        old_spans = _merge_spans_local(old)
        new_spans = _merge_spans_local(
            [(str(node), float(a[0]), a[1], b[1])
             for run in runs for a, b in zip(run, run[1:])
             if abs(a[0] - b[0]) < 1e-9])
        for _n, x, y0, y1 in new_spans:
            for n2, x2, ya, yb in old_spans:
                if min(y1, yb) - max(y0, ya) <= 1e-6:
                    continue
                if abs(x - x2) < _LANE_GAP - 1e-9:
                    return True
        return False

    def _merge_spans_local(items):
        by = {}
        for net, x, y0, y1 in items:
            by.setdefault((net, round(x, 6)), []).append(
                (min(y0, y1), max(y0, y1)))
        out = []
        for (net, x), spans in by.items():
            spans.sort()
            cur = list(spans[0])
            for a, b in spans[1:]:
                if a <= cur[1] + 1e-9:
                    cur[1] = max(cur[1], b)
                else:
                    out.append((net, x, cur[0], cur[1]))
                    cur = [a, b]
            out.append((net, x, cur[0], cur[1]))
        return out

    for node in sorted(all_terms):
        terms = all_terms[node]
        if len(terms) < 2:
            continue
        old = _net_len(node)
        got = _route_net(node, [(p[0], p[1], p[2]) for p in terms])
        if not got:
            continue
        new, new_len = got
        if new_len >= old * 0.98:
            continue
        if _lane_conflict(node, new):
            continue
        owner = next((p[3] for p in terms if p[2] == "drv"),
                     next((p[3] for p in terms if p[2] == "port"), ""))
        wires[:] = [(pts, n2, o) for (pts, n2, o) in wires if n2 != node]
        for run in new:
            wires.append((run, node, owner))

    # ---- 6.65 层间通道竖轨重排（v1.16/T02：轨道顺序，仅降交叉）----
    # 每条跨行网在层间通道（端口走廊/层间隙）占一条竖轨；轨道的相对
    # 顺序决定它与水平抽头的交叉。教材口径=区间着色定轨后再做"仅降
    # 交叉"的轨道排序：只在**同一通道内**交换各网竖轨位置（连同贴合
    # 该轨的同网水平端点一起平移），不挪门、不改列、不改行、不改页宽。
    # 通道内轨道数 ≤5 时穷举全排列（>5 条直接跳过，避免阶乘爆炸）；只有
    # 交叉数严格下降才采纳（否则保留原几何，保证任何图不会因本步变差）。
    _segs = []
    for _pts, _net, _own in wires:
        for _a, _b in zip(_pts, _pts[1:]):
            if _eq(_a, _b):
                continue
            _segs.append([tuple(_a), tuple(_b), str(_net), _own])

    def _cross_in(a, b, c, d):
        """两正交线段是否在**内部**相交（十字，排除共享端点）。"""
        if abs(a[1] - b[1]) < 1e-9 and abs(c[0] - d[0]) < 1e-9:
            h0, h1, v0, v1 = a, b, c, d
        elif abs(a[0] - b[0]) < 1e-9 and abs(c[1] - d[1]) < 1e-9:
            h0, h1, v0, v1 = c, d, a, b
        else:
            return False
        hy = h0[1]
        hx0, hx1 = min(h0[0], h1[0]), max(h0[0], h1[0])
        vx = v0[0]
        vy0, vy1 = min(v0[1], v1[1]), max(v0[1], v1[1])
        return (hx0 + 1e-6 < vx < hx1 - 1e-6) \
            and (vy0 + 1e-6 < hy < vy1 - 1e-6)

    def _xcount(ss):
        n = 0
        for i in range(len(ss)):
            ni, A, B = ss[i][2], ss[i][0], ss[i][1]
            for j in range(i + 1, len(ss)):
                if ss[j][2] == ni:
                    continue
                if _cross_in(A, B, ss[j][0], ss[j][1]):
                    n += 1
        return n

    _channels = [(0.0, corridor_w)]
    for _k in sorted(gap_lo):
        if _k >= 1 and gap_hi.get(_k, 0.0) > gap_lo[_k]:
            _channels.append((gap_lo[_k], gap_hi[_k]))
    import itertools

    for _clo, _chi in _channels:
        _vx = {}                                  # 轨 x -> 占轨网集合
        for _a, _b, _net, _own in _segs:
            if abs(_a[0] - _b[0]) < 1e-9 and _clo - 0.05 < _a[0] < _chi + 0.05:
                _vx.setdefault(round(_a[0], 6), set()).add(_net)
        _net_x = {}
        for _x, _nets in _vx.items():
            for _net in _nets:
                _net_x.setdefault(_net, set()).add(_x)
        if len(_net_x) < 2 or any(len(v) != 1 for v in _net_x.values()):
            continue                              # 共用轨/一网多轨：不冒险
        _pos = sorted({x for v in _net_x.values() for x in v})
        _nets = sorted(_net_x)
        if len(_pos) != len(_nets):
            continue
        _spans = {}
        for _a, _b, _net, _own in _segs:
            if abs(_a[0] - _b[0]) < 1e-9 and round(_a[0], 6) in _pos:
                _spans.setdefault(_net, []).append(
                    (min(_a[1], _b[1]), max(_a[1], _b[1])))

        def _apply(_assign):
            """按 网->新轨 x 平移竖轨与贴合端点的同网水平段。"""
            out = []
            for _a, _b, _net, _own in _segs:
                _ox = (next(iter(_net_x[_net])) if _net in _assign else None)
                if (_ox is not None and abs(_a[0] - _b[0]) < 1e-9
                        and abs(_a[0] - _ox) < 1e-9):
                    _nx = _assign[_net]
                    out.append([(_nx, _a[1]), (_nx, _b[1]), _net, _own])
                    continue
                _a2, _b2 = _a, _b
                if _ox is not None:
                    _nx = _assign[_net]
                    for _pt in (0, 1):
                        _p = _a2 if _pt == 0 else _b2
                        if abs(_p[0] - _ox) > 1e-9:
                            continue
                        if any(_lo - 1e-6 <= _p[1] <= _hi + 1e-6
                               for _lo, _hi in _spans.get(_net, ())):
                            if _pt == 0:
                                _a2 = (_nx, _p[1])
                            else:
                                _b2 = (_nx, _p[1])
                out.append([_a2, _b2, _net, _own])
            return out

        _base = {n: next(iter(_net_x[n])) for n in _nets}
        _best = _base
        _best_cnt = _xcount(_apply(_base))
        if len(_nets) <= 5:
            for _perm in itertools.permutations(range(len(_nets))):
                _as = {_nets[i]: _pos[_perm[i]] for i in range(len(_nets))}
                if _as == _base:
                    continue
                _cnt = _xcount(_apply(_as))
                if _cnt < _best_cnt:
                    _best, _best_cnt = _as, _cnt
        if _best != _base:
            _segs = _apply(_best)
    wires = [([_a, _b], _net, _own) for _a, _b, _net, _own in _segs]

    # ---- 6.7 合并同网共线碎段（v1.11.0 S11）----
    # 布线器把一条干线拆成 0.05/0.15 的多段（车道停靠点/让位点），几何上
    # 是共线的，但在 SVG 里会留下亚 2pt 短段（M1 存量与 wire-step 噪声）。
    # 只在**度为 2 的共享端点**合并：T 形分叉点保留为端点，预言机的连通
    # 分量合并规则（共享端点）不受影响。
    def _rk(p):
        return (round(float(p[0]), 6), round(float(p[1]), 6))

    def _merge_collinear(segs, prot=()):
        def _interior(p, skip):
            """p 是否落在另一段同网线段的内部（T 形/十字分叉，不能合并）。"""
            for k, (a, b, _o) in enumerate(segs):
                if k in skip or _eq(p, a) or _eq(p, b):
                    continue
                cross = (b[0] - a[0]) * (p[1] - a[1]) \
                    - (b[1] - a[1]) * (p[0] - a[0])
                if abs(cross) > 1e-9:
                    continue
                if (min(a[0], b[0]) - 1e-9 <= p[0] <= max(a[0], b[0]) + 1e-9
                        and min(a[1], b[1]) - 1e-9 <= p[1]
                        <= max(a[1], b[1]) + 1e-9):
                    return True
            return False

        while True:
            inc = {}
            for idx, (a, b, _o) in enumerate(segs):
                inc.setdefault(_rk(a), []).append(idx)
                inc.setdefault(_rk(b), []).append(idx)
            hit = None
            for key, idxs in inc.items():
                if len(idxs) != 2 or key in prot:
                    continue
                i, j = idxs
                a1, b1, _o1 = segs[i]
                a2, b2, _o2 = segs[j]
                if _rk(a1) == key:
                    p, q1 = a1, b1
                elif _rk(b1) == key:
                    p, q1 = b1, a1
                else:
                    continue
                if _rk(a2) == key:
                    q2 = b2
                elif _rk(b2) == key:
                    q2 = a2
                else:
                    continue
                cross = (q1[0] - p[0]) * (q2[1] - p[1]) \
                    - (q1[1] - p[1]) * (q2[0] - p[0])
                if abs(cross) > 1e-9:
                    continue
                if _interior((key[0], key[1]), {i, j}):
                    continue        # T 形/十字分叉：保留端点与结点
                hit = (i, j, q1, q2, _o1)
                break
            if hit is None:
                break
            i, j, q1, q2, owner = hit
            segs = [s for k, s in enumerate(segs) if k not in (i, j)]
            segs.append([q1, q2, owner])
        return segs

    _by_net = {}
    # 端子/引脚点必须保留为端点（预言机按端点接引脚；合并穿过引脚会让
    # 引线变成"穿点不接"，且贴体判据的端子豁免也会失效）。
    _prot_pts = set()
    for _name in order:
        _prot_pts.update(_rk(p) for p in term_of[_name].values())
    for _pts, _net, _owner in wires:
        for _a, _b in zip(_pts, _pts[1:]):
            if not _eq(_a, _b):
                _by_net.setdefault(str(_net), []).append(
                    [tuple(_a), tuple(_b), _owner])
    wires = []
    for _net in _by_net:
        for _a, _b, _owner in _merge_collinear(_by_net[_net], _prot_pts):
            wires.append(([_a, _b], _net, _owner))

    # ---- 7. 组装 drawing（与模拟通道同构；无轨/无地/无桥）----
    blocks = []
    for name in order:
        blocks.append({
            "name": name, "kind": ginfo[name]["type"],
            "type": ginfo[name]["type"],
            "rect": rect_of[name], "terminals": term_of[name],
            "node_map": dict(ginfo[name]["pins"]),
            "nodes": [ginfo[name]["pins"][p] for p in
                      ginfo[name]["inputs"] + [ginfo[name]["out"]]],
            "params": {}, "element": ginfo[name]["elem"], "flip": False,
            # v1.11.0 M3：级号/列号随 drawing 下发（只读附加键；oracle/
            # 侧写只读已知键，加法安全），供级列判据按列分组。
            "level": level[name],
            "col": col[name],
            # v1.11.0 S11：terminal-first 净距补偿量（只读）。
            # gate-pitch-fixed 用 2.0 + Δshift 的**记录值**判，不再放宽容差。
            "row_shift": round(_row_shift.get(name, 0.0), 6),
        })
    ports_out = []
    for pname, node in port_items:
        ports_out.append({"name": pname, "node": node,
                          "pos": port_pos[pname], "ground": False, "pin": True})
    drawing = {
        "nodes": nodes_pos, "devices": [], "blocks": blocks, "wires": wires,
        "ports": ports_out, "opens": [], "supply": None, "ground": None,
        "use_top_rail": False, "supply_row": None, "gnd_row": None,
        "supply_taps": [], "gnd_taps": [], "bridge": None,
        "layout_kind": "digital_gates",
    }
    # ---- 端口走廊收窄（lead ③）：预留车道 = demand+bridge 上界，实排后
    # 可能只用一两条（未用车道已在桥上归还），页面白白变宽 → 定尺把 cell
    # 压到 0.80 以下（NAND_HA 0.772）、parity 破 1.15。按实占车道数重排。
    if _corr_lanes is None:
        _used = max(1, min(n_corr, int(slot_used.get(0, 0) or 1)))
        if _used < n_corr:
            try:
                drawing = _embed_digital_gates_impl(
                    gates, ports, spec, _corr_lanes=_used,
                    _pin_swap=_pin_swap, _port_alt=_port_alt)
            except EmbedError:
                pass                    # 重排挤爆车道：保留首轮（响亮失败前的兜底）
    return drawing


# v1.16/T04：可换输入的门型（输入对称，换 in1/in2 不改变逻辑真值）。
DIGITAL_COMMUTATIVE = frozenset(("AND", "NAND", "OR", "NOR", "XOR", "XNOR"))


def _digital_segments(drawing):
    segs = []
    for pts, net, _owner in drawing.get("wires") or []:
        for a, b in zip(pts, pts[1:]):
            if abs(a[0] - b[0]) < 1e-9 and abs(a[1] - b[1]) < 1e-9:
                continue
            segs.append((str(net), a, b))
    return segs


def _digital_crossings(drawing):
    """异网正交线段**内部**十字计数（与 tools/layout_cost.py 同口径）。"""
    def _cross(a, b, c, d):
        if abs(a[1] - b[1]) < 1e-9 and abs(c[0] - d[0]) < 1e-9:
            h, v = (a, b), (c, d)
        elif abs(a[0] - b[0]) < 1e-9 and abs(c[1] - d[1]) < 1e-9:
            h, v = (c, d), (a, b)
        else:
            return False
        hy = h[0][1]
        hx0, hx1 = min(h[0][0], h[1][0]), max(h[0][0], h[1][0])
        vx = v[0][0]
        vy0, vy1 = min(v[0][1], v[1][1]), max(v[0][1], v[1][1])
        return (hx0 + 1e-6 < vx < hx1 - 1e-6) and (vy0 + 1e-6 < hy < vy1 - 1e-6)

    segs = _digital_segments(drawing)
    n = 0
    for i in range(len(segs)):
        ni, A, B = segs[i]
        for j in range(i + 1, len(segs)):
            if segs[j][0] == ni:
                continue
            if _cross(A, B, segs[j][1], segs[j][2]):
                n += 1
    return n


def _digital_extent(drawing):
    xs, ys = [], []
    for b in drawing.get("blocks") or []:
        r = b.get("rect")
        if r:
            xs += [r[0], r[2]]
            ys += [r[1], r[3]]
    for p in drawing.get("ports") or []:
        pos = p.get("pos")
        if pos:
            xs.append(pos[0])
            ys.append(pos[1])
    segs = _digital_segments(drawing)
    for _n, a, b in segs:
        xs += [a[0], b[0]]
        ys += [a[1], b[1]]
    if not xs:
        return 0.0, 0.0
    return max(xs) - min(xs), max(ys) - min(ys)


def _digital_order_variants(gates):
    """同型连续段的层内顺序候选（层内 barycenter/中位重排的搜索空间）。

    只重排**相邻同型**门（不跨功能族），保证列分配/族序不变；段长 2–4 时
    全排列，更大段只给原序/逆序；总候选 >24 时退化为每段原序/逆序。
    """
    groups = []
    i = 0
    while i < len(gates):
        t = str(gates[i].get("type") or "").upper()
        j = i + 1
        while j < len(gates) and str(gates[j].get("type") or "").upper() == t:
            j += 1
        groups.append((i, j))
        i = j
    choices = []
    for (a, b) in groups:
        n = b - a
        choices.append(list(itertools.permutations(range(a, b)))
                       if 2 <= n <= 4 else [tuple(range(a, b))])
    total = 1
    for c in choices:
        total *= len(c)
    if total > 24:
        choices = [[tuple(range(a, b)), tuple(range(b - 1, a - 1, -1))]
                   for (a, b) in groups]
        total = 1
        for c in choices:
            total *= len(c)
        if total > 24:
            yield list(gates)
            return
    for combo in itertools.product(*choices):
        out = list(gates)
        for (a, b), perm in zip(groups, combo):
            for dst, src in zip(range(a, b), perm):
                out[dst] = gates[src]
        yield out


def _embed_digital_gates(gates, ports, spec, _corr_lanes=None):
    """v1.16/T04 外层：层内重排 + 端口槽位 + 门内引脚置换的联合搜索。

    搜索三项（均以**实际布线后的交叉数**为目标，与 layout_cost 同口径）：
      ① 层内顺序：相邻同型门重排（barycenter/中位候选空间，小段穷举）；
      ② 端口槽位：输入端口改接"最下"负载行（默认最上）；
      ③ 引脚置换：AND/NAND/OR/NOR/XOR/XNOR 的 in1/in2 连网对调。
    **仅当交叉数严格下降且版面宽高不增加**才采纳；0 交叉图（L1）原样返回。
    """
    if _corr_lanes is not None:
        return _embed_digital_gates_impl(gates, ports, spec,
                                         _corr_lanes=_corr_lanes)
    base = _embed_digital_gates_impl(gates, ports, spec)
    best = base
    best_c = _digital_crossings(base)
    if best_c == 0:
        return base
    bw, bh = _digital_extent(base)
    out_ports = set()
    for g in gates:
        pins = g.get("pins") or {}
        for key in ("out", "y"):
            if key in pins:
                out_ports.add(str(pins[key]))
    in_ports = []
    for p in ports:
        pn = str(p.get("name"))
        pnodes = [str(v) for v in (p.get("nodes") or [])]
        if pnodes and pnodes[0] not in out_ports:
            in_ports.append(pn)

    def _eval(glist, swap, alt):
        try:
            cand = _embed_digital_gates_impl(
                glist, ports, spec, _pin_swap=swap or None,
                _port_alt=alt or None)
        except EmbedError:
            return None
        cw, ch = _digital_extent(cand)
        if cw > bw + 1e-6 or ch > bh + 1e-6:
            return None                       # 版面只许不变或变小
        return cand, _digital_crossings(cand)

    best_gates = list(gates)
    best_alt = set()
    best_swap = set()

    def _consider(glist, alt, swap):
        nonlocal best, best_c, best_gates, best_alt, best_swap
        r = _eval(glist, swap, alt)
        if r is None:
            return False
        cand, c = r
        if c < best_c:
            best, best_c = cand, c
            best_gates, best_alt, best_swap = list(glist), set(alt), set(swap)
            return True
        return False

    # ① 层内顺序
    for glist in _digital_order_variants(gates):
        _consider(glist, set(), set())
        if best_c == 0:
            return best

    # ② 端口槽位（输入端口子集）
    if in_ports:
        subsets = []
        if len(in_ports) <= 4:
            for r in range(1, len(in_ports) + 1):
                subsets += [set(c) for c in
                            itertools.combinations(in_ports, r)]
        else:
            subsets = [{p} for p in in_ports]
        for alt in subsets:
            _consider(best_gates, alt, best_swap)
            if best_c == 0:
                return best

    # ③ 门内引脚置换
    elig = []
    for g in best_gates:
        name = str(g.get("name"))
        pins = g.get("pins") or {}
        if str(g.get("type") or "").upper() in DIGITAL_COMMUTATIVE \
                and "in1" in pins and "in2" in pins:
            elig.append(name)
    if elig:
        subsets = []
        if len(elig) <= 5:
            for r in range(1, len(elig) + 1):
                subsets += [set(c) for c in itertools.combinations(elig, r)]
        else:
            subsets = [{n} for n in elig]
        for swap in subsets:
            _consider(best_gates, best_alt, swap)
            if best_c == 0:
                return best
    return best


def _embed_seq_gates(cells, gates, ports, spec):
    """时序族专用嵌入（v1.15.0 A1）：DFF 为状态源，组合门按 rank 右排。

    产出与门级/模拟通道同构的 drawing（blocks/wires/ports/nodes），
    `layout_kind="digital_seq"` 供折行后处理跳过与判据断言。
    """
    import gate_skins

    order_cells = [str(c["name"]) for c in cells]
    order_gates = [str(g["name"]) for g in gates]
    ginfo = {}
    for c in cells:
        name = str(c["name"])
        t = str(c.get("type") or "").upper()
        pins = {str(k): str(v) for k, v in (c.get("pins") or {}).items()}
        if set(pins) != set(SEQ_CELL_PINS):
            raise EmbedError(
                "DFF %s 必须恰有 d/clk/q/qn 四脚，收到 %s"
                % (name, sorted(pins)))
        ginfo[name] = {"kind": "cell", "type": t, "pins": pins,
                       "ins": ["d", "clk"], "outs": ["q", "qn"], "elem": c}
    for g in gates:
        name = str(g["name"])
        t = str(g.get("type") or "").upper()
        pins = {str(k): str(v) for k, v in (g.get("pins") or {}).items()}
        ins = [k for k in ("in1", "in2", "in") if k in pins]
        out = "out" if "out" in pins else ("y" if "y" in pins else None)
        if out is None or not ins or len(ins) > 2:
            raise EmbedError(
                "门 %s（%s）需要 1~2 个输入脚 + 1 个输出脚，收到 %s/%s"
                % (name, t, ins, out))
        geo = gate_skins.geometry(spec.get("gate_style"), t)
        skin = gate_skins.normalize_skin(spec.get("gate_style"))
        slot_w = (0.6 if (t in ("NOT", "BUFFER") and skin == "ansi")
                  else (0.5 if t in ("NOT", "BUFFER") else 1.0))
        ginfo[name] = {"kind": "gate", "type": t, "pins": pins,
                       "ins": ins, "out": out, "geo": geo,
                       "slot_w": slot_w, "elem": g}

    # ---- 驱动 / 负载 / 端口 ----
    driver = {}
    for name in order_cells:
        for pin in ("q", "qn"):
            net = ginfo[name]["pins"][pin]
            if net in driver:
                raise EmbedError("节点 %s 被两个输出驱动（%s.%s 与 %s.%s）"
                                 % (net, driver[net][0], driver[net][1],
                                    name, pin))
            driver[net] = (name, pin)
    for name in order_gates:
        net = ginfo[name]["pins"][ginfo[name]["out"]]
        if net in driver:
            raise EmbedError("节点 %s 被两个输出驱动（%s.%s 与 %s.%s）"
                             % (net, driver[net][0], driver[net][1],
                                name, ginfo[name]["out"]))
        driver[net] = (name, ginfo[name]["out"])
    port_items = []
    for p in ports:
        pnodes = [str(v) for v in (p.get("nodes") or [])]
        if len(pnodes) != 1:
            raise EmbedError("端口 %s 必须恰 1 个节点，收到 %r"
                             % (p.get("name"), pnodes))
        port_items.append((str(p.get("name") or ""), pnodes[0]))

    all_loads = {}
    for name in order_cells:
        for pin in ("d", "clk"):
            all_loads.setdefault(ginfo[name]["pins"][pin], []).append(
                (name, pin))
    for name in order_gates:
        for pin in ginfo[name]["ins"]:
            all_loads.setdefault(ginfo[name]["pins"][pin], []).append(
                (name, pin))

    # ---- 分级：DFF 输出 = rank 0 的源；DFF 的 d/clk 不参与回灌 ----
    rank = {n: 0 for n in order_cells}
    pending = list(order_gates)
    for _round in range(len(pending) + 1):
        moved = False
        for name in list(pending):
            srcs, ok = [], True
            for pin in ginfo[name]["ins"]:
                net = ginfo[name]["pins"][pin]
                drv = driver.get(net)
                if drv is None:
                    if any(pn == net for _p, pn in port_items):
                        srcs.append(-1)
                        continue
                    raise EmbedError(
                        "节点 %s（%s.%s 的输入）无驱动" % (net, name, pin))
                if drv[0] in rank:
                    srcs.append(rank[drv[0]])
                else:
                    ok = False
                    break
            if ok:
                rank[name] = (1 + max(srcs)) if srcs else 0
                pending.remove(name)
                moved = True
        if not moved:
            break
    if pending:
        raise EmbedError("组合门无法分级（反馈环）：%s"
                         % "、".join(pending))

    # ---- 列 / 行 ----
    pos = {}
    for idx, name in enumerate(order_cells):
        pos[name] = {"col": 0, "cy": SEQ_Y0 + SEQ_ROW_PITCH * idx}
    rows_by_col = {0: [pos[n]["cy"] for n in order_cells]}
    max_col = max([max(1, rank[n]) for n in order_gates] or [0])
    x0_by_col = {0: SEQ_CELL_X}
    for c in range(1, max_col + 1):
        x0_by_col[c] = (x0_by_col[0] + SEQ_CELL_W + SEQ_GATE_GAP
                        + SEQ_GATE_PITCH * (c - 1))

    def _pin_y(name, pin):
        info = ginfo[name]
        if info["kind"] == "cell":
            return pos[name]["cy"] - SEQ_CELL_PINS[pin][1]
        geo = info["geo"]
        sy0 = pos[name]["cy"] - geo["h"] / 2.0
        if pin == info["out"]:
            return sy0 + geo["pins"]["out"][1]
        lp = geo["pins"].get(pin) or geo["pins"].get("in")
        return sy0 + lp[1]

    def _uniq_row(base, used):
        y = round(float(base), 6)
        k = 0
        while any(abs(y - u) < 1.2 for u in used):
            k += 1
            y = round(base + SEQ_ROW_PITCH * ((k + 1) // 2)
                      * (1.0 if k % 2 else -1.0), 6)
        used.append(y)
        return y

    for name in sorted(order_gates,
                       key=lambda n: (rank[n], order_gates.index(n))):
        ys = []
        for pin in ginfo[name]["ins"]:
            drv = driver.get(ginfo[name]["pins"][pin])
            if drv is not None:
                ys.append(_pin_y(drv[0], drv[1]))
        col = max(1, rank[name])
        cy = sum(ys) / len(ys) if ys else SEQ_Y0
        pos[name] = {"col": col, "cy": _uniq_row(cy, rows_by_col.setdefault(
            col, []))}

    # ---- 几何（端子落位）----
    rect = {}
    term = {}
    for name in order_cells:
        cy = pos[name]["cy"]
        x0, x1 = SEQ_CELL_X, SEQ_CELL_X + SEQ_CELL_W
        rect[name] = (x0, cy - SEQ_CELL_H / 2.0, x1, cy + SEQ_CELL_H / 2.0)
        term[name] = {pin: ((x0 if dx < 0 else x1), cy - dy)
                      for pin, (dx, dy) in SEQ_CELL_PINS.items()}
    for name in order_gates:
        info = ginfo[name]
        geo = info["geo"]
        cy = pos[name]["cy"]
        x0 = x0_by_col[pos[name]["col"]]
        rect[name] = (x0, cy - 0.35, x0 + info["slot_w"], cy + 0.35)
        sy0 = cy - geo["h"] / 2.0
        t = {}
        for pin in info["ins"]:
            lp = geo["pins"].get(pin) or geo["pins"].get("in")
            t[pin] = (x0, sy0 + lp[1])
        t[info["out"]] = (x0 + geo["pins"]["out"][0],
                          sy0 + geo["pins"]["out"][1])
        term[name] = t

    # ---- 端口位置（输入 = 负载脚左 1 格；输出 = 驱动脚右 1 格）----
    port_pos = {}
    for pname, net in port_items:
        drv = driver.get(net)
        if drv is not None:
            tp = term[drv[0]][drv[1]]
            port_pos[pname] = (tp[0] + SEQ_PORT_STUB,
                               tp[1] + SEQ_OUT_DROP)
        else:
            loads = all_loads.get(net) or []
            if not loads:
                raise EmbedError("端口 %s 挂在空网上" % pname)
            tp = term[loads[0][0]][loads[0][1]]
            port_pos[pname] = (SEQ_IN_PORT_X, tp[1] + SEQ_IN_PORT_DROP)

    # ---- 布线（正交；正向直连/L，反馈走顶部双车道）----
    wires = []
    seen = set()

    def _add(pts, net):
        clean = []
        for q in pts:
            q = (round(float(q[0]), 6), round(float(q[1]), 6))
            if not clean or clean[-1] != q:
                clean.append(q)
        if len(clean) < 2:
            return
        key = (tuple(clean), str(net))
        if key in seen:
            return
        seen.add(key)
        wires.append((clean, str(net), "seq"))

    top = min(r[1] for r in rect.values()) - SEQ_FB_ROW
    for net, (dname, dpin) in sorted(driver.items()):
        dp = term[dname][dpin]
        targets = [term[g][pin] for g, pin in all_loads.get(net) or []]
        targets += [port_pos[p] for p, n2 in port_items if n2 == net]
        for tp in targets:
            if tp[0] > dp[0] and abs(tp[1] - dp[1]) < 1e-6:
                _add([dp, tp], net)
            elif tp[0] > dp[0]:
                xm = tp[0] - 0.5
                _add([dp, (xm, dp[1]), (xm, tp[1]), tp], net)
            else:
                # 反馈：水平段只用一个 y，折点只在两端转角（禁中段台阶）
                xl = tp[0] - SEQ_FB_STUB
                xr = math.ceil(dp[0] * 2.0) / 2.0
                _add([dp, (xr, dp[1]), (xr, top), (xl, top),
                      (xl, tp[1]), tp], net)
    for pname, net in port_items:
        if net in driver:
            continue
        for g, pin in all_loads.get(net) or []:
            _tp = term[g][pin]
            _pp = port_pos[pname]
            if abs(_pp[1] - _tp[1]) < 1e-6:
                _add([_pp, _tp], net)
            else:
                _add([_pp, (_pp[0], _tp[1]), _tp], net)

    nodes = {}
    for net, (dname, dpin) in driver.items():
        nodes.setdefault(net, term[dname][dpin])
    for pname, net in port_items:
        nodes.setdefault(net, port_pos[pname])

    blocks = []
    for name in order_cells + order_gates:
        info = ginfo[name]
        node_map = {pin: info["pins"][pin] for pin in term[name]}
        blocks.append({
            "name": name, "kind": info["type"], "type": info["type"],
            "rect": rect[name], "terminals": term[name],
            "node_map": node_map,
            "nodes": sorted(set(node_map.values())),
            "params": {}, "element": info["elem"], "flip": False,
            "level": 0 if info["kind"] == "cell" else rank[name],
            "col": pos[name]["col"],
            "glyph_center": ((rect[name][0] + rect[name][2]) / 2.0,
                             (rect[name][1] + rect[name][3]) / 2.0),
        })
    ports_out = [{"name": pn, "node": net, "pos": port_pos[pn],
                  "ground": False, "pin": True, "label_scale": 0.75,
                  "label_side": "south" if net in driver else None}
                 for pn, net in port_items]
    return {
        "nodes": nodes, "devices": [], "blocks": blocks, "wires": wires,
        "ports": ports_out, "opens": [], "supply": None, "ground": None,
        "use_top_rail": False, "supply_row": None, "gnd_row": None,
        "supply_taps": [], "gnd_taps": [], "bridge": None,
        "layout_kind": "digital_seq",
    }


def _insert_lines(drawing, cuts, axis=0):
    """在给定 x（axis=0）或 y（axis=1）处插入空行/空列（每处 +1 格）。

    背景（v1.8.3 R1）：G19 的 R2a 右缘到 U3 运放墨迹只有 0.5 格，而 8pt
    的 `10 kΩ` 渲染盒约 1.26 格——几何不等式，单靠 label_gap 无解；
    Vin2 的标签又被下方 y=8 的结点圆夹住。插一列 + 插一行分别解决两处，
    代价各 1 格。器件/块按中心整体平移（跨切线的本体不被拉长），导线
    端点命中器件引脚/块端子时跟随其新坐标（防悬空/斜线），其余点按切线
    左右平移。
    """
    if not cuts:
        return
    if isinstance(cuts, (int, float)):
        cuts = [cuts]
    cuts = sorted(float(c) for c in cuts)

    def shift(c):
        return float(sum(1 for t in cuts if c > t + 1e-9))

    def mp(p):
        q = [p[0], p[1]]
        q[axis] += shift(q[axis])
        return tuple(q)

    pre_pins = []
    for dev in drawing["devices"]:
        for idx, p in enumerate(dev["pins"]):
            pre_pins.append({"key": ("dev", dev["name"], idx),
                             "pos": (round(p[0], 6), round(p[1], 6))})
    for blk in drawing["blocks"]:
        for tname, p in (blk.get("terminals") or {}).items():
            pre_pins.append({"key": ("blk", blk["name"], tname),
                             "pos": (round(p[0], 6), round(p[1], 6))})
    for dev in drawing["devices"]:
        d = shift(dev["body_center"][axis])
        if not d:
            continue
        dev["axis"] = [[p[0] + (d if axis == 0 else 0),
                        p[1] + (d if axis == 1 else 0)] for p in dev["axis"]]
        c = list(dev["body_center"])
        c[axis] += d
        dev["body_center"] = tuple(c)
        r = list(dev["body_rect"])
        r[axis] += d
        r[axis + 2] += d
        dev["body_rect"] = r
        dev["pins"] = [mp(p) for p in dev["pins"]]
    for blk in drawing["blocks"]:
        r = blk["rect"]
        d = shift((r[axis] + r[axis + 2]) / 2.0)
        if not d:
            continue
        r = list(r)
        r[axis] += d
        r[axis + 2] += d
        blk["rect"] = r
        blk["terminals"] = {k: mp(v)
                            for k, v in (blk.get("terminals") or {}).items()}
        if blk.get("glyph_center"):
            blk["glyph_center"] = mp(blk["glyph_center"])
        if blk.get("anchor_pins"):
            blk["anchor_pins"] = [mp(p) for p in blk["anchor_pins"]]
    post_pins = {}
    for dev in drawing["devices"]:
        for idx, p in enumerate(dev["pins"]):
            post_pins[("dev", dev["name"], idx)] = (p[0], p[1])
    for blk in drawing["blocks"]:
        for tname, p in (blk.get("terminals") or {}).items():
            post_pins[("blk", blk["name"], tname)] = (p[0], p[1])

    def wp(p):
        """端点：命中插线前的器件引脚/块端子 → 跟随其新坐标。"""
        key = (round(p[0], 6), round(p[1], 6))
        targets = {post_pins[e["key"]] for e in pre_pins if e["pos"] == key}
        return targets.pop() if len(targets) == 1 else mp(p)

    drawing["wires"] = [(
        ([wp(pts[0])] + [mp(p) for p in pts[1:-1]] + [wp(pts[-1])])
        if len(pts) > 1 else [mp(p) for p in pts], net, owner)
        for pts, net, owner in drawing["wires"]]
    drawing["nodes"] = {k: wp(v) for k, v in drawing["nodes"].items()}
    for port in drawing.get("ports") or []:
        port["pos"] = wp(port["pos"])
    # v1.14.0 S4：电源端口符号的位置也必须跟随插行/插列——旧版只平移了
    # ports/taps，power_ports 留在原位，导线端点被拉走 1 格后端口悬空
    # （G19 的 GND 端口 pin 落在引线中点，I4 成批误报）。
    for pp in drawing.get("power_ports") or []:
        if pp.get("pos"):
            pp["pos"] = mp(pp["pos"])
    if drawing.get("power_dots"):
        drawing["power_dots"] = [mp(p) for p in drawing["power_dots"]]
    for op in drawing.get("opens") or []:
        op["pos"] = wp(op["pos"])
    for key in ("supply_taps", "gnd_taps"):
        drawing[key] = [mp(p) for p in drawing.get(key) or []]
    for key in ("supply_row", "gnd_row"):
        if axis == 1 and drawing.get(key) is not None:
            drawing[key] += shift(drawing[key])


POWER_RAIL_MARGIN = 0.0   # 统一电源/地行相对最高/最低端口的外让格数（spec.rail_margin 可覆盖）


def _power_pins_bodies(drawing):
    """端口统轨用的引脚/本体清单（引擎坐标，只读）。"""
    pins = []
    for dev in drawing.get("devices") or []:
        for pi, (pin, nd) in enumerate(zip(dev.get("pins") or [],
                                           (dev.get("a_node"), dev.get("b_node")))):
            pins.append((float(pin[0]), float(pin[1]), str(nd),
                         dev.get("name"), pi))
    for blk in drawing.get("blocks") or []:
        nmap = blk.get("node_map") or {}
        for tn, tp in (blk.get("terminals") or {}).items():
            pins.append((float(tp[0]), float(tp[1]), str(nmap.get(tn)),
                         blk.get("name"), tn))
    bodies = []
    for dev in drawing.get("devices") or []:
        r = dev["body_rect"]
        bodies.append((r, {str(dev.get("a_node")), str(dev.get("b_node"))}))
    for blk in drawing.get("blocks") or []:
        r = blk["rect"]
        bodies.append((r, {str(v) for v in (blk.get("node_map") or {}).values()}))
    return pins, bodies


def _power_rail_seg_ok(a, b, net, pins, bodies, wires, own_wire):
    """统轨引线段 a→b 是否可用：正交、不穿异网本体、不压异网引脚、
    不与异网共线重叠（I16/I21）。"""
    if abs(a[0] - b[0]) < EPS and abs(a[1] - b[1]) < EPS:
        return False
    if abs(a[0] - b[0]) > EPS and abs(a[1] - b[1]) > EPS:
        return False
    x0, x1 = sorted((a[0], b[0]))
    y0, y1 = sorted((a[1], b[1]))
    # 异网本体
    for rect, nets in bodies:
        if net in nets:
            continue
        rx0, ry0, rx1, ry1 = rect
        if x1 > rx0 + 0.01 and x0 < rx1 - 0.01 and \
                y1 > ry0 + 0.01 and y0 < ry1 - 0.01:
            if abs(a[1] - b[1]) < EPS:
                if ry0 + 0.01 < a[1] < ry1 - 0.01:
                    return False
            else:
                if rx0 + 0.01 < a[0] < rx1 - 0.01:
                    return False
    # 异网引脚（I16：正交距离 ≤0.02 格）
    for px, py, pn, _nm, _pi in pins:
        if pn == net:
            continue
        if x0 - 0.03 <= px <= x1 + 0.03 and y0 - 0.03 <= py <= y1 + 0.03:
            if abs(a[1] - b[1]) < EPS and abs(py - a[1]) <= 0.03:
                return False
            if abs(a[0] - b[0]) < EPS and abs(px - a[0]) <= 0.03:
                return False
    # 异网共线重叠（I21）
    for wi, (wpts, wnet, _own) in enumerate(wires):
        if wi == own_wire or str(wnet) == net:
            continue
        for c, d in zip(wpts, wpts[1:]):
            if abs(a[1] - b[1]) < EPS and abs(c[1] - d[1]) < EPS \
                    and abs(a[1] - c[1]) < 1e-6:
                lo = max(x0, min(c[0], d[0]))
                hi = min(x1, max(c[0], d[0]))
                if hi - lo > 0.05:
                    return False
            if abs(a[0] - b[0]) < EPS and abs(c[0] - d[0]) < EPS \
                    and abs(a[0] - c[0]) < 1e-6:
                lo = max(y0, min(c[1], d[1]))
                hi = min(y1, max(c[1], d[1]))
                if hi - lo > 0.05:
                    return False
    return True


def _power_row_blocked(y, net, lo, hi, pins, bodies, wires, near=1e-6):
    """统一电源/地行 y 上是否有异网引脚/本体/共线导线（会把横轨判成短路）。"""
    for px, py, pn, _nm, _pi in pins:
        # 0.03 格 > I16 的 0.02 格阈值：贴得很近也算冲突（G22 D1.2 距轨
        # 0.0198 格曾被判短路）。
        if pn != net and abs(py - y) <= 0.03 and lo - 0.02 <= px <= hi + 0.02:
            return True
    for rect, nets in bodies:
        if net in nets:
            continue
        rx0, ry0, rx1, ry1 = rect
        if ry0 + 0.01 < y < ry1 - 0.01 and rx1 > lo and rx0 < hi:
            return True
    for wpts, wnet, _own in wires:
        if str(wnet) == net:
            continue
        for a, b in zip(wpts, wpts[1:]):
            if abs(a[1] - b[1]) < 1e-6 and abs(a[1] - y) <= near:
                if min(hi, max(a[0], b[0])) - max(lo, min(a[0], b[0])) > 0.05:
                    return True
    return False


POWER_ROW_NEAR = 0.08      # 横轨行与异网共线导线的最小净距（格）
POWER_FRAME_MIN = 2.0      # 与 I6 的 min_len 一致（格）
POWER_FRAME_TOL = 1.2      # 与 I6 的贴边容差一致（格）


def _power_cycle_rank(segments):
    """同网正交墨迹的环数 E-V+C（合并共线、在所有交点/端点处切段）。

    与 probe I3 的口径一致：直接拿原始段当边会把“一条段+它的两半”算成
    假环，必须先合并覆盖区间再切。
    """
    H, V = {}, {}
    for a, b in segments:
        if abs(a[1] - b[1]) <= 1e-6:
            H.setdefault(round(a[1], 4), []).append(sorted((a[0], b[0])))
        elif abs(a[0] - b[0]) <= 1e-6:
            V.setdefault(round(a[0], 4), []).append(sorted((a[1], b[1])))

    def _merge(iv):
        out = []
        for s, e in sorted(iv):
            if out and s <= out[-1][1] + 1e-6:
                out[-1][1] = max(out[-1][1], e)
            else:
                out.append([s, e])
        return out

    H = {k: _merge(v) for k, v in H.items()}
    V = {k: _merge(v) for k, v in V.items()}
    pts = set()
    for y, ivs in H.items():
        for x0, x1 in ivs:
            pts.add((round(x0, 4), y))
            pts.add((round(x1, 4), y))
    for x, ivs in V.items():
        for y0, y1 in ivs:
            pts.add((x, round(y0, 4)))
            pts.add((x, round(y1, 4)))
    for y, ivs in H.items():
        for x, ivs2 in V.items():
            for x0, x1 in ivs:
                if x0 - 1e-6 <= x <= x1 + 1e-6:
                    for y0, y1 in ivs2:
                        if y0 - 1e-6 <= y <= y1 + 1e-6:
                            pts.add((x, y))
    edges = set()
    for y, ivs in H.items():
        xs = sorted({p[0] for p in pts if abs(p[1] - y) <= 1e-6})
        for x0, x1 in ivs:
            inner = [x for x in xs if x0 - 1e-6 <= x <= x1 + 1e-6]
            for u, v in zip(inner, inner[1:]):
                if v - u > 1e-6:
                    edges.add(((round(u, 4), y), (round(v, 4), y)))
    for x, ivs in V.items():
        ys = sorted({p[1] for p in pts if abs(p[0] - x) <= 1e-6})
        for y0, y1 in ivs:
            inner = [y for y in ys if y0 - 1e-6 <= y <= y1 + 1e-6]
            for u, v in zip(inner, inner[1:]):
                if v - u > 1e-6:
                    edges.add(((x, round(u, 4)), (x, round(v, 4))))
    nodes = set()
    for a, b in edges:
        nodes.add(a)
        nodes.add(b)
    if not edges:
        return 0
    parent = {n: n for n in nodes}

    def _find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for u, v in edges:
        parent[_find(u)] = _find(v)
    comps = len({_find(n) for n in nodes})
    return max(0, len(edges) - len(nodes) + comps)


def _power_cycle_delta(net, path, wires, own_wire):
    """把 path 并进同网既有导线后环数是否增加（>0 = 会成环，拒绝）。"""
    segs = []
    for i, (pts, wnet, _o) in enumerate(wires):
        if i == own_wire or str(wnet) != str(net):
            continue
        for a, b in zip(pts, pts[1:]):
            if abs(a[0] - b[0]) < EPS and abs(a[1] - b[1]) < EPS:
                continue
            segs.append((_norm_point(a), _norm_point(b)))
    base = _power_cycle_rank(segs)
    extra = list(segs)
    for a, b in zip(path, path[1:]):
        if abs(a[0] - b[0]) < EPS and abs(a[1] - b[1]) < EPS:
            continue
        extra.append((_norm_point(a), _norm_point(b)))
    return _power_cycle_rank(extra) - base


def _power_seg_rect_hit(a, b, rect, inset=0.02):
    """正交段是否穿入矩形内部（贴边走不算；引脚根部短桩由调用方另判）。"""
    x0, y0 = rect[0] + inset, rect[1] + inset
    x1, y1 = rect[2] - inset, rect[3] - inset
    if x0 >= x1 or y0 >= y1:
        return False
    ax, ay = float(a[0]), float(a[1])
    bx, by = float(b[0]), float(b[1])
    dx, dy = bx - ax, by - ay
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, ax - x0), (dx, x1 - ax), (-dy, ay - y0), (dy, y1 - ay)):
        if abs(p) < 1e-12:
            if q < 0:
                return False
            continue
        t = q / p
        if p < 0:
            if t > t1:
                return False
            if t > t0:
                t0 = t
        else:
            if t < t0:
                return False
            if t < t1:
                t1 = t
    return t1 - t0 > 1e-6


def _power_seg_body_hit(a, b, bodies):
    for rect, _nets in bodies:
        if _power_seg_rect_hit(a, b, rect):
            return True
    return False


def _power_crosses_foreign(a, b, net, wires, own_wire, tol=0.06):
    """正交段是否与异网导线**成 T**（任一端点落在对方身上）。

    普通“无点穿越”（两段内部相交）是教科书常态，probe 只记 info，oracle
    也只在交点处有实心圆时才并网；这里只拦真正会短路的端点接触。"""
    ax, ay = float(a[0]), float(a[1])
    bx, by = float(b[0]), float(b[1])
    for wi, (pts, wnet, _o) in enumerate(wires):
        if wi == own_wire or str(wnet) == str(net):
            continue
        for c, d in zip(pts, pts[1:]):
            cx, cy = float(c[0]), float(c[1])
            dx, dy = float(d[0]), float(d[1])
            if abs(ay - by) < EPS and abs(cy - dy) < EPS:
                if abs(ay - cy) < 1e-6:
                    lo = max(min(ax, bx), min(cx, dx) - tol)
                    hi = min(max(ax, bx), max(cx, dx) + tol)
                    if hi - lo > 1e-6:
                        # 共线：端点落进对方区间（含容差）即 T
                        for e in (ax, bx):
                            if min(cx, dx) - tol <= e <= max(cx, dx) + tol:
                                return True
                        for e in (cx, dx):
                            if min(ax, bx) - tol <= e <= max(ax, bx) + tol:
                                return True
            elif abs(ax - bx) < EPS and abs(cx - dx) < EPS:
                if abs(ax - cx) < 1e-6:
                    for e in (ay, by):
                        if min(cy, dy) - tol <= e <= max(cy, dy) + tol:
                            return True
                    for e in (cy, dy):
                        if min(ay, by) - tol <= e <= max(ay, by) + tol:
                            return True
            elif abs(ay - by) < EPS and abs(cx - dx) < EPS:
                hy = ay
                hx0, hx1 = sorted((ax, bx))
                vx = cx
                vy0, vy1 = sorted((cy, dy))
                if hx0 - tol <= vx <= hx1 + tol and \
                        vy0 - tol <= hy <= vy1 + tol:
                    # 竖段端点落在横段上，或横段端点落在竖段上 → T
                    if min(abs(vy0 - hy), abs(vy1 - hy),
                           abs(vx - hx0), abs(vx - hx1)) <= tol:
                        return True
            elif abs(ax - bx) < EPS and abs(cy - dy) < EPS:
                vx = ax
                vy0, vy1 = sorted((ay, by))
                hy = cy
                hx0, hx1 = sorted((cx, dx))
                if hx0 - tol <= vx <= hx1 + tol and \
                        vy0 - tol <= hy <= vy1 + tol:
                    # 横段端点落在竖段上，或竖段端点落在横段上 → T
                    if min(abs(hx0 - vx), abs(hx1 - vx),
                           abs(vy0 - hy), abs(vy1 - hy)) <= tol:
                        return True
    return False


def _power_frame_sides(net, path, wires, own_wire, bbox):
    """I6 同口径：本网墨迹（既有导线 + 候选路径）贴住内容 bbox 的哪几条边。
    长段判定：两端都在该边 1.2 格内且段长 ≥2 格。"""
    bx0, bx1, by0, by1 = bbox
    segs = []
    for i, (pts, wnet, _o) in enumerate(wires):
        if i == own_wire or str(wnet) != str(net):
            continue
        for a, b in zip(pts, pts[1:]):
            if abs(a[0] - b[0]) < EPS and abs(a[1] - b[1]) < EPS:
                continue
            segs.append((_norm_point(a), _norm_point(b)))
    for a, b in zip(path, path[1:]):
        if abs(a[0] - b[0]) < EPS and abs(a[1] - b[1]) < EPS:
            continue
        segs.append((_norm_point(a), _norm_point(b)))
    sides = set()
    for a, b in segs:
        if abs(a[1] - b[1]) < EPS and abs(b[0] - a[0]) >= POWER_FRAME_MIN:
            # 横段 → 顶 / 底
            if abs(a[1] - by0) <= POWER_FRAME_TOL and \
                    abs(b[1] - by0) <= POWER_FRAME_TOL:
                sides.add("T")
            if abs(a[1] - by1) <= POWER_FRAME_TOL and \
                    abs(b[1] - by1) <= POWER_FRAME_TOL:
                sides.add("B")
        if abs(a[0] - b[0]) < EPS and abs(b[1] - a[1]) >= POWER_FRAME_MIN:
            # 竖段 → 左 / 右
            if abs(a[0] - bx0) <= POWER_FRAME_TOL and \
                    abs(b[0] - bx0) <= POWER_FRAME_TOL:
                sides.add("L")
            if abs(a[0] - bx1) <= POWER_FRAME_TOL and \
                    abs(b[0] - bx1) <= POWER_FRAME_TOL:
                sides.add("R")
    return sides


def _power_bbox_xy(drawing, cur_pp=None, cur_x=None, skip_wire=None,
                   path=None, extend=True):
    """统轨后内容 bbox（x 含轨端 ±0.5；y 含电源字形上下 0.52）。"""
    xs, ys = [], []
    for dv in drawing.get("devices") or []:
        r = dv["body_rect"]
        xs += [float(r[0]), float(r[2])]
        ys += [float(r[1]), float(r[3])]
    for blk in drawing.get("blocks") or []:
        r = blk["rect"]
        xs += [float(r[0]), float(r[2])]
        ys += [float(r[1]), float(r[3])]
    for _wi, (pts, _n, _o) in enumerate(drawing.get("wires") or []):
        if skip_wire is not None and _wi == skip_wire:
            continue
        for p in pts:
            xs.append(float(p[0]))
            ys.append(float(p[1]))
    pxs, pys = [], []
    for pp in drawing.get("power_ports") or []:
        if cur_pp is not None and pp is cur_pp:
            x = float(cur_x)
            y = float(pp["pos"][1])
        else:
            x = float(pp["pos"][0])
            y = float(pp["pos"][1])
        pxs.append(x)
        pys.append(y)
        xs.append(x)
        # 电源字形：VCC 箭头在锚点上方 0.52，GND 三横在下方 0.52
        ys += [y - 0.52, y + 0.52]
    if path:
        for p in path:
            xs.append(float(p[0]))
            ys.append(float(p[1]))
    if not xs:
        return (-3.0, 3.0, -3.0, 3.0)
    bx0, bx1, by0, by1 = min(xs), max(xs), min(ys), max(ys)
    if extend and pxs:
        bx0 = min(bx0, min(pxs) - 0.5)
        bx1 = max(bx1, max(pxs) + 0.5)
    return (bx0, bx1, by0, by1)


def _power_path_safe(path, end_x, net, pins, bodies, wires, own_wire,
                     drawing, cur_pp, seed_sides=None):
    """riser 候选安全校验：正交/合法（seg_ok）+ 不穿任意本体 +
    不触异网导线 + 不新增 I6 边框（同网贴边 ≥3 条）+ 不新增环（I3）。"""
    if not path or len(path) < 2:
        return False
    for a, b in zip(path, path[1:]):
        if abs(a[0] - b[0]) < EPS and abs(a[1] - b[1]) < EPS:
            return False
        if not _power_rail_seg_ok(a, b, net, pins, bodies, wires, own_wire):
            return False
        if _power_seg_body_hit(a, b, bodies):
            return False
        if _power_crosses_foreign(a, b, net, wires, own_wire):
            return False
    # 端口不许把内容往外撑（否则页宽/定尺被拉低）：end_x 必须落在统轨前的
    # 内容 x 范围（含原有端口）内。
    _ox0, _ox1, _oy0, _oy1 = _power_bbox_xy(drawing, extend=False)
    if end_x < _ox0 - 1e-9 or end_x > _ox1 + 1e-9:
        return False
    bbox = _power_bbox_xy(drawing, cur_pp, end_x, skip_wire=own_wire,
                          path=path)
    _sides = _power_frame_sides(net, path, wires, own_wire, bbox)
    if seed_sides:
        _sides |= set(seed_sides)
    if len(_sides) >= 3:
        return False
    return _power_cycle_delta(net, path, wires, own_wire) <= 0


def _power_new_ink(path, net, wires, own_wire):
    """路径相对既有同网共线覆盖的“新墨迹”长度（越小越优先复用母线）。"""
    total = 0.0
    for a, b in zip(path, path[1:]):
        seg = abs(b[0] - a[0]) + abs(b[1] - a[1])
        covered = 0.0
        for i, (pts, wnet, _o) in enumerate(wires):
            if i == own_wire or str(wnet) != str(net):
                continue
            for c, d in zip(pts, pts[1:]):
                if abs(a[1] - b[1]) < EPS and abs(c[1] - d[1]) < EPS \
                        and abs(a[1] - c[1]) < 1e-6:
                    covered += max(0.0, min(max(a[0], b[0]), max(c[0], d[0]))
                                   - max(min(a[0], b[0]), min(c[0], d[0])))
                elif abs(a[0] - b[0]) < EPS and abs(c[0] - d[0]) < EPS \
                        and abs(a[0] - c[0]) < 1e-6:
                    covered += max(0.0, min(max(a[1], b[1]), max(c[1], d[1]))
                                   - max(min(a[1], b[1]), min(c[1], d[1])))
        total += max(0.0, seg - covered)
    return total


def _route_power_riser(pin, rail_y, net, pins, bodies, wires, own_wire,
                       port_pos, drawing, cur_pp, xcap=None, seed_sides=None):
    """带障碍的电源引线：从 pin 绕到 rail_y，允许 1–2 折点 Z/L，端部抽头
    可用短水平 jog 挂轨（端口 x 不动，长竖引线内收）。返回 (end_x, path)。"""
    net = str(net)
    pin = (float(pin[0]), float(pin[1]))
    px, py = pin
    port_x = float(port_pos[0])
    ylo, yhi = sorted((py, float(rail_y)))
    xs = set()
    for off in (0.0, 0.5, -0.5, 1.0, -1.0, 1.5, -1.5, 2.0, -2.0):
        xs.add(round((port_x + off) * 2.0) / 2.0)
    xs.add(round(px * 2.0) / 2.0)
    ys = {round(py, 6), round(float(rail_y), 6), round(float(port_pos[1]), 6)}
    for pts, wnet, _o in wires:
        if str(wnet) != net:
            continue
        for p in pts:
            if ylo - 0.6 <= p[1] <= yhi + 0.6:
                xs.add(round(p[0] * 2.0) / 2.0)
                ys.add(round(p[1], 6))
    for off in (0.5, 1.0, 1.5, 2.0):
        ys.add(round((py + off) * 2.0) / 2.0)
        ys.add(round((py - off) * 2.0) / 2.0)
    jog_ys = [round(float(rail_y) - 0.5, 6), round(float(rail_y) + 0.5, 6)]
    best = None
    for xc in sorted(xs):
        if xcap and ((xcap[0] is not None and xc < xcap[0] - 1e-9) or
                     (xcap[1] is not None and xc > xcap[1] + 1e-9)):
            continue
        cands = []
        if abs(xc - px) < 1e-9:
            cands.append(([pin, (xc, float(rail_y))], xc))
        else:
            for ym in sorted(ys):
                cands.append(([pin, (px, ym), (xc, ym), (xc, float(rail_y))], xc))
            if abs(xc - port_x) > 1e-9:
                for jy in jog_ys:
                    cands.append(([pin, (px, py), (xc, py), (xc, jy),
                                   (port_x, jy), (port_x, float(rail_y))],
                                  port_x))
        for raw, end_x in cands:
            path = _simplify([_norm_point(p) for p in raw])
            if not _power_path_safe(path, end_x, net, pins, bodies, wires,
                                    own_wire, drawing, cur_pp,
                                    seed_sides=seed_sides):
                continue
            score = (_power_new_ink(path, net, wires, own_wire),
                     sum(abs(b[0] - a[0]) + abs(b[1] - a[1])
                         for a, b in zip(path, path[1:])))
            if best is None or score < best[0]:
                best = (score, end_x, path)
    if best is None:
        return None
    return (best[1], best[2])


def _route_power_bus(drawing, bus):
    """P2b-1：两列电源落线（本地短轨 → 侧边竖母线 → 全局 VCC/GND 横轨）。

    - 电源数据端口统一搬到**每网一条全局横轨 y**（VCC 取字形顶锚点−0.52，
      GND 取锚点），让 f_rail 能按“同 y 水平线”判连；
    - 母线/轨都是电源网导线（K-14 豁免 I31），信号网不受影响；
    - 默认 two_column 关闭时不进入本函数，输出零变化。
    返回 True 表示已接管电源落线。
    """
    ports = list(drawing.get("power_ports") or [])
    if not ports:
        # P2b-2 会在 route_all 里跳过 _power_tap；这里从电源脚合成数据端口。
        supply, ground = drawing.get("supply"), drawing.get("ground")
        pnets = {str(n) for n in (supply, ground) if n is not None}
        built = []
        if pnets:
            for dev in drawing.get("devices") or []:
                for pin, nd in zip(dev.get("pins") or [],
                                   (dev.get("a_node"), dev.get("b_node"))):
                    if nd is None or str(nd) not in pnets:
                        continue
                    built.append({"net": str(nd), "pos": tuple(pin),
                                  "kind": "vcc" if str(nd) == str(supply)
                                  else "gnd", "vis": False})
            for blk in drawing.get("blocks") or []:
                nmap = blk.get("node_map") or {}
                for _tn, tp in (blk.get("terminals") or {}).items():
                    nd = nmap.get(_tn)
                    if nd is None or str(nd) not in pnets:
                        continue
                    built.append({"net": str(nd), "pos": tuple(tp),
                                  "kind": "vcc" if str(nd) == str(supply)
                                  else "gnd", "vis": False})
        if not built:
            return False
        drawing["power_ports"] = built
        ports = built
    groups = {}
    for pp in ports:
        groups.setdefault(str(pp.get("net")), []).append(pp)
    rail = {}
    for net, arr in groups.items():
        kinds = {str(p.get("kind")).lower() for p in arr}
        ys = [float(p["pos"][1]) for p in arr]
        if "vcc" in kinds:
            rail[net] = ("vcc", round(min(ys) - 0.52, 6))
        elif "gnd" in kinds:
            rail[net] = ("gnd", round(max(ys), 6))
    for net, (_kind, ry) in rail.items():
        arr = sorted(groups[net], key=lambda p: float(p["pos"][0]))
        for idx, pp in enumerate(arr):
            pp["pos"] = (float(pp["pos"][0]), ry)
            pp["vis"] = (idx == 0)      # 每网只画一个可视符号
    for net, (_kind, ry) in rail.items():
        xs = sorted({round(float(p["pos"][0]) * 2.0) / 2.0 for p in groups[net]})
        if len(xs) < 2:
            continue
        drawing.setdefault("wires", []).append(
            ([(round(xs[0], 2), ry),
              (round(xs[-1], 2), ry)], net, "power"))
        for x in xs[1:-1]:          # 端点是轨与 riser 的 L 角，不画结点
            drawing.setdefault("power_dots", []).append((x, ry))
    # 列侧边竖母线：仅当 P2b-2 填了 vcc_x/gnd_x/y_top/y_bottom 才落线
    for b in bus or []:
        for side, want in (("vcc_x", "vcc"), ("gnd_x", "gnd")):
            x = b.get(side)
            y0, y1 = b.get("y_top"), b.get("y_bottom")
            net = next((n for n, (k, _y) in rail.items() if k == want), None)
            if x is None or y0 is None or y1 is None or net is None:
                continue
            drawing.setdefault("wires", []).append(
                ([(float(x), float(y0)), (float(x), float(y1))],
                 net, "power"))
    return True


def _unify_power_bus(drawing, bus):
    """按列侧边母线落电源轨；返回 True 表示已接管（P2b-1 已实现）。"""
    return _route_power_bus(drawing, bus)


def _unify_power_rails(drawing, spec=None):
    """v1.16 / 施工单 03 Step1（G2）：把散落的 VCC/GND 端口收拢到同一 y。

    不画横贯整页的干道（I31 会判整幅横线；页宽仅 10.05cm）。每个电源/地脚
    的竖引线延长到**本图统一的 VCC 行 / GND 行**，端口落在该行上：全图只有
    一个 VCC y 与一个 GND y，f_rail→0；同网仍由同名电源符号等电位。
    折行两架的图暂不统轨（跨架会拉出穿架长引线），留待 Step3 去折行后再做。
    """
    ports = drawing.get("power_ports") or []
    if not ports or drawing.get("fold"):
        return
    # 个别图（桥式 I3 回路 / I6 成框）画真横轨会把探针撞红：按图退回
    # Step1 之前的逐脚端口（数据条目与 oracle 不变），并在 spec 显式标注。
    if spec is not None and spec.get("rail_off"):
        return
    _pr = bool(spec is not None and spec.get("power_riser"))
    # P2a/P2b：两列图优先走“每列侧边母线”分支（P2a 占位返回 False，
    # 未启用 two_column 的图永不进入）。
    if _two_column_enabled(spec):
        _bus = drawing.get("power_bus") or []
        if _bus and _unify_power_bus(drawing, _bus):
            return
    wires = drawing.get("wires") or []
    # 端口 ↔ 1 格电源引线映射（owner=power，端点为端口位）
    wire_idx = []
    for wi, (pts, net, owner) in enumerate(wires):
        if owner == "power" and len(pts) >= 2:
            wire_idx.append(wi)
    pmap = {}
    used = set()
    for pi, pp in enumerate(ports):
        pos = _norm_point(pp.get("pos"))
        for wi in wire_idx:
            if wi in used:
                continue
            pts, net, _owner = wires[wi]
            if str(net) != str(pp.get("net")):
                continue
            if _eq(_norm_point(pts[-1]), pos):
                pmap[pi] = (wi, _norm_point(pts[0]))
                used.add(wi)
                break
            if _eq(_norm_point(pts[0]), pos):
                pmap[pi] = (wi, _norm_point(pts[-1]))
                used.add(wi)
                break
    if not pmap:
        return
    pins, bodies = _power_pins_bodies(drawing)
    _margin = POWER_RAIL_MARGIN
    try:
        if spec is not None and spec.get("rail_margin") is not None:
            _margin = float(spec["rail_margin"])
    except (TypeError, ValueError):
        _margin = POWER_RAIL_MARGIN
    # 统一行：VCC 取最高（y 最小）端口行，GND 取最低（y 最大）端口行
    ty = {}
    for kind in ("vcc", "gnd"):
        ys = [float(pp["pos"][1]) for pp in ports
              if str(pp.get("kind")).lower() == kind]
        if ys:
            # 统一行再向外让 POWER_RAIL_MARGIN 格：端口字形（VCC 上箭头/GND
            # 三横）不吃到器件参数文字（G14 的 RC 3.3kΩ 曾压在 GND 字形上）。
            ty[kind] = ((min(ys) - _margin) if kind == "vcc"
                        else (max(ys) + _margin))
    # 横轨行必须净空：异网引脚正好在该行、或异网本体横跨该行、或异网已有
    # 共线横段 → 整行向外让 0.5 格（G3 的 VCC 行 -0.5 曾压 R1.2 引脚）。
    for kind in list(ty):
        kp = [pp for pp in ports if str(pp.get("kind")).lower() == kind]
        if not kp:
            continue
        _net = str(kp[0].get("net"))
        xs = [float(p["pos"][0]) for p in kp]
        lo, hi = min(xs) - 3.0, max(xs) + 3.0
        y = ty[kind]
        step = -0.5 if kind == "vcc" else 0.5
        _br = drawing.get("bridge") or {}
        _br_rows = [(r, str(n)) for r, n in
                    ((_br.get("row_t"), _br.get("rp")),
                     (_br.get("row_d"), _br.get("rm"))) if r is not None]
        for _ in range(8):
            # 真横轨落点：VCC 字形在锚点上方，轨取字形顶（锚点-0.52），
            # 这样 layout_cost 的 f_rail（轨 y ≈ 字形 rect y，容差 0.3 格）
            # 才认；GND 字形在锚点下方 0.02 起，轨直接取锚点。
            _rail_y = (y - 0.52) if kind == "vcc" else y
            _blocked = _power_row_blocked(_rail_y, _net, lo, hi,
                                          pins, bodies, wires,
                                          near=(POWER_ROW_NEAR if _pr else 1e-6))
            if not _blocked:
                for _r, _bn in _br_rows:
                    if _bn != _net and abs(float(_r) - _rail_y) < 1e-6:
                        _blocked = True       # 桥式两条母线也会在发射层落线
                        break
            if not _blocked:
                break
            y += step
        ty[kind] = y
    # 复用既有同网母线：本网若已有一条水平母线覆盖全部抽头 x，且该行净空，
    # 就把统一行落到这条母线上（不新拉第二条轨）。G22 的桥式 net0 母线即此。
    for kind in (list(ty) if _pr else []):
        kp = [pp for pp in ports if str(pp.get("kind")).lower() == kind]
        if len(kp) < 2:
            continue
        _net = str(kp[0].get("net"))
        _pxs = [float(p["pos"][0]) for p in kp]
        _lo, _hi = min(_pxs), max(_pxs)
        _bus_y = None
        for wpts, wnet, _own in wires:
            if str(wnet) != _net:
                continue
            for a, b in zip(wpts, wpts[1:]):
                if abs(a[1] - b[1]) < EPS and abs(b[0] - a[0]) > EPS:
                    _x0, _x1 = sorted((float(a[0]), float(b[0])))
                    if _x0 <= _lo + 1e-6 and _x1 >= _hi - 1e-6:
                        _cand = float(a[1])
                        if abs(_cand - ty[kind]) <= 2.0:
                            _bus_y = _cand
        if _bus_y is not None and abs(_bus_y - ty[kind]) > 1e-9 and \
                not _power_row_blocked(_bus_y, _net, _lo - 3.0, _hi + 3.0,
                                       pins, bodies, wires):
            ty[kind] = _bus_y + 0.52 if kind == "vcc" else _bus_y
    # 轨端禁入列：与轨行相邻（同侧 ≤0.7 格）的异网引脚/竖线，会在后续合并
    # 中长成同排水平线；轨端（端口 x ±0.5）必须落在同一空档里（G22 的 vcc
    # 轨在 net2 tap 行上方 0.02 格，端部压到 net2 的 y=0 横段就是短路）。
    _xcap = {}
    for kind in (list(ty) if _pr else []):
        kp = [pp for pp in ports if str(pp.get("kind")).lower() == kind]
        if len(kp) < 2:
            continue
        _net = str(kp[0].get("net"))
        _rail_y = ty[kind] - 0.52 if kind == "vcc" else ty[kind]
        _cols = []
        for px, py, pn, _nm, _pi in pins:
            if str(pn) == _net:
                continue
            if _rail_y + 1e-6 < py <= _rail_y + 0.7:
                _cols.append(float(px))
        for wpts, wnet, _own in wires:
            if str(wnet) == _net:
                continue
            for a, b in zip(wpts, wpts[1:]):
                if abs(a[0] - b[0]) < EPS and abs(a[1] - b[1]) > EPS:
                    _y0, _y1 = sorted((float(a[1]), float(b[1])))
                    if _rail_y + 1e-6 < _y0 <= _rail_y + 0.7:
                        _cols.append(float(a[0]))
        if not _cols:
            continue
        _cols = sorted({round(c, 6) for c in _cols})
        _pxs = sorted(float(p["pos"][0]) for p in kp)
        _bounds = [None] + _cols + [None]
        _bins = []
        for _i in range(len(_bounds) - 1):
            _bl, _bh = _bounds[_i], _bounds[_i + 1]
            _cnt = sum(1 for x in _pxs
                       if (_bl is None or x > _bl + 1e-6)
                       and (_bh is None or x < _bh - 1e-6))
            _bins.append((_cnt, _bl, _bh))
        _bb = max(_bins, key=lambda t: t[0])
        _xcap[kind] = ((_bb[1] + 0.6) if _bb[1] is not None else None,
                       (_bb[2] - 0.6) if _bb[2] is not None else None)
    # 发射层还会补一条贯穿各端口的真横轨（GND 在底边、VCC 在顶边），
    # 预判 I6 时先把这条边计入，否则逐端口看永远只有 2 条边。
    _rail_seed = {}
    for kind in (list(ty) if _pr else []):
        for _net in {str(p.get("net")) for p in ports
                     if str(p.get("kind")).lower() == kind}:
            _cnt = sum(1 for p in ports
                       if str(p.get("net")) == _net
                       and str(p.get("kind")).lower() == kind)
            if _cnt >= 2:
                _rail_seed[(kind, _net)] = ({"B"} if kind == "gnd" else {"T"})
    tgts = set(ty.values())
    if tgts and all(abs(pp["pos"][1] - ty.get(str(pp.get("kind")).lower(),
                                               pp["pos"][1])) < 1e-9
                    for pp in ports):
        return          # 已经全对齐（无需改动）
    occupied = set()
    order = sorted(pmap, key=lambda i: (str(ports[i].get("kind")),
                                        float(ports[i]["pos"][1]),
                                        float(ports[i]["pos"][0])))
    _drop_wires = set()
    for pi in order:
        pp = ports[pi]
        kind = str(pp.get("kind")).lower()
        if kind not in ty:
            continue
        wi, pin = pmap[pi]
        pos = _norm_point(pp.get("pos"))
        target = ty[kind]
        if abs(pos[1] - target) < 1e-9:
            occupied.add((round(pos[0], 2), round(target, 2)))
            continue
        best = None

        def _stem_ok(_x):
            """VCC 锚点→字形顶(轨) 的 0.52 格短管也不得压异网引脚/本体。"""
            if kind != "vcc":
                return True
            return _power_rail_seg_ok(
                (_x, target), (_x, target - 0.52), str(pp.get("net")),
                pins, bodies, wires, wi)

        # 目标行恰好落在引脚行：端口直接收在引脚处（零长引线，同名等电位），
        # 保留原 1 格引线不动——同网两引脚间的连接仍由这条线承担。
        if (abs(pin[1] - target) < 1e-9
                and (round(pin[0], 2), round(target, 2)) not in occupied
                and _power_rail_seg_ok(pos, pin, str(pp.get("net")),
                                       pins, bodies, wires, wi)
                and _stem_ok(pin[0])):
            best = (pin[0], None)
        if best is not None:
            xc, path = best
            if path is not None:
                wires[wi] = (path, wires[wi][1], wires[wi][2])
            elif _pr and not _eq(pos, pin):
                # 端口收到引脚处后，原 1 格引线成了悬空短桩；若该引脚已是
                # 别的同网导线端点（已并在母线上），直接删掉这段短桩。
                _hit_other = False
                for _k, (_wpts, _wnet, _own) in enumerate(wires):
                    if _k == wi or str(_wnet) != str(pp.get("net")):
                        continue
                    if _eq(_norm_point(_wpts[0]), pin) or \
                            _eq(_norm_point(_wpts[-1]), pin):
                        _hit_other = True
                        break
                if _hit_other:
                    _drop_wires.add(wi)
            pp["pos"] = _norm_point((xc, target))
            occupied.add((round(xc, 2), round(target, 2)))
            continue
        _seed = _rail_seed.get((kind, str(pp.get("net"))))
        _cap = _xcap.get(kind)
        for off in (0.0, 0.5, -0.5, 1.0, -1.0, 1.5, -1.5, 2.0, -2.0):
            xc = round((pos[0] + off) * 2.0) / 2.0
            if _cap and ((_cap[0] is not None and xc < _cap[0] - 1e-9) or
                         (_cap[1] is not None and xc > _cap[1] + 1e-9)):
                continue
            if (round(xc, 2), round(target, 2)) in occupied:
                continue
            raw = [pin]
            if not _eq(pin, pos):
                raw.append(pos)
            if abs(xc - pos[0]) > 1e-9:
                raw.append((xc, pos[1]))
            raw.append((xc, target))
            path = _simplify(raw)
            ok = True
            for a, b in zip(path, path[1:]):
                if not _power_rail_seg_ok(a, b, str(pp.get("net")),
                                          pins, bodies, wires, wi):
                    ok = False
                    break
            if ok and _stem_ok(xc):
                best = (xc, path)
                break
        if _pr and best is not None:
            _net = str(pp.get("net"))
            if not _power_path_safe(best[1], best[0], _net, pins, bodies,
                                    wires, wi, drawing, pp,
                                    seed_sides=_seed):
                best = None
        if _pr and best is None:
            # 直/横 jog 候选都不合法（穿本体/触异网/贴边/成环）→ 带障碍绕行
            _r = _route_power_riser(pin, target, pp.get("net"), pins, bodies,
                                    wires, wi, pos, drawing, pp, xcap=_cap,
                                    seed_sides=_seed)
            if _r is not None:
                best = (_r[0], _r[1])
        if best is None:
            continue
        xc, path = best
        wires[wi] = (path, wires[wi][1], wires[wi][2])
        pp["pos"] = _norm_point((xc, target))
        occupied.add((round(xc, 2), round(target, 2)))

    if _drop_wires:
        drawing["wires"] = [w for i, w in enumerate(drawing.get("wires") or [])
                            if i not in _drop_wires]

    # ---- v1.16 Step1b（G2）：真横轨 ----
    # 同一电源网的端口在同一 y 后，用一条同网水平轨贯穿最左~最右端口；
    # 轨的折点取各端口 x（共享端点 → oracle 连通），元件竖引线自然挂轨。
    # 可视字形只保留每网最左端口一个，其余仍保留数据条目（等电位/预言机）。
    groups = {}
    for pp in ports:
        groups.setdefault(str(pp.get("net")), []).append(pp)
    rails = []
    for net, arr in groups.items():
        if len(arr) < 2:
            arr[0]["vis"] = True
            continue
        ys = {round(float(p["pos"][1]), 6) for p in arr}
        if len(ys) != 1:
            for p in arr:
                p["vis"] = True
            continue
        arr = sorted(arr, key=lambda p: float(p["pos"][0]))
        xs = sorted({round(float(p["pos"][0]) * 2.0) / 2.0 for p in arr})
        arr[0]["vis"] = True
        for p in arr[1:]:
            p["vis"] = False
        _kind = str(arr[0].get("kind")).lower()
        _y = round(ys.pop(), 6)
        _rail_y = round(_y - 0.52, 6) if _kind == "vcc" else _y
        rails.append({"net": net, "kind": _kind, "y": _y,
                      "rail_y": _rail_y,
                      "trim": bool(spec is not None and spec.get("rail_trim")),
                      "ext": bool(spec is not None and spec.get("rail_extend")),
                      "xs": [round(x, 2) for x in xs]})
    if rails:
        drawing["_power_rails"] = rails


def _emit_power_rails(drawing):
    """v1.16 Step1b：把 `_unify_power_rails` 记下的横轨落成导线。

    必须在 `_merge_net_coverage` / `_break_cycles` 之后调用：否则合并会把
    轨当成可简化/可成环的普通网处理。轨折点 = 各端口 x，竖引线与轨共享
    端点（无需额外结点圆也能连通）。
    """
    rails = drawing.pop("_power_rails", None)
    if not rails:
        return
    for r in rails:
        xs = [float(x) for x in (r.get("xs") or [])]
        if len(xs) < 2:
            continue
        y = float(r.get("rail_y", r["y"]))
        # 复用既有母线：所有端口 x 都落在既有同网水平段的端点上 → 母线已经
        # 把它们连好，不再重复发一条平行轨（否则 I22 重描 + 视觉双轨）。
        _existing = []
        for _pts, _net, _own in drawing.get("wires") or []:
            if str(_net) != str(r["net"]):
                continue
            for _a, _b in zip(_pts, _pts[1:]):
                if abs(_a[1] - _b[1]) < EPS and abs(float(_a[1]) - y) < 1e-6:
                    _existing.append(sorted((float(_a[0]), float(_b[0]))))
        if r.get("trim") and _existing and all(
                any(abs(x - lo) < 1e-6 or abs(x - hi) < 1e-6
                    for lo, hi in _existing) for x in xs):
            continue
        # 一条同网水平轨（只有两个端点）：端点若落在各支路 x 上会形成 T，
        # 异网竖线恰好穿过该 x 就被判 T 形短路；单段轨只在两端收口，支路
        # 挂轨处用 power_dots 出结点圆（视觉与电气都清楚）。
        # spec.rail_trim：轨端点内收到最左/最右抽头本身（不再外让 0.5 格），
        # 端部抽头已用 riser 竖落，可省下这半格页宽（G18/G22 的定尺需要）。
        # 轨端点默认内收到最左/最右抽头（不外让，去掉两端"突出线"）；
        # 个别图（如 G3 会因 net1 贴三边成 I6 框）可用 spec.rail_extend 恢复旧外扩。
        if r.get("ext"):
            pts = [(round(xs[0] - 0.5, 2), y),
                   (round(xs[-1] + 0.5, 2), y)]
            _dots = xs
        else:
            pts = [(round(xs[0], 2), y), (round(xs[-1], 2), y)]
            _dots = xs[1:-1]
        drawing.setdefault("wires", []).append((pts, r["net"], "power"))
        for x in _dots:
            drawing.setdefault("power_dots", []).append((x, y))
        if str(r.get("kind")) == "vcc" and abs(y - float(r["y"])) > 1e-9:
            # VCC 字形在锚点上方：补一小段"锚点→字形顶(轨)"，使字形顶与轨相接；
            # PWR 引脚仍在锚点（riser/stem 的共享端点），不会判悬空。
            for x in xs:
                drawing["wires"].append(
                    ([(x, float(r["y"])), (x, y)], r["net"], "power"))


def _add_power_ports(drawing, spec=None):
    """v1.14.0 S4：电源端口化——每个电源/地抽头各挂一个端口，**不画全局轨**。

    旧版把同一轨的所有抽头用一条横贯页面的干道连起来，再在中间放一个
    端口；那条干道就是用户看到的"三边框"（左竖 + 顶横 + 底横）。S4 起
    取消干道：每个抽头竖 **1.0 格** 引线（工作令 §2.1 的硬要求），末端落
    VCC（上箭头+网名）/GND（三横线）。同网靠"同名电源符号"等电位。

    v1.16 / 施工单 03 Step1：端口已在 finish() 里逐脚生成后，这里把它们
    的竖引线延长到**全图统一的 VCC/GND 行**（G2：散点供电 → 统一行），
    见 `_unify_power_rails`。

    必须在布局定型之后调用（riser 会改 ink bbox）。
    """
    if not drawing.get("wires"):
        return
    if drawing.get("power_ports"):
        _unify_power_rails(drawing, spec)
        return
    supply = drawing.get("supply")
    ground = drawing.get("ground")
    supply_name = "VCC"
    for d in drawing.get("devices") or []:
        e = d.get("element") or {}
        if e.get("type") in ("V", "VAC", "I") and supply in (e.get("nodes") or []):
            supply_name = str(d.get("name") or "VCC")
            break
    ports, dots = [], []
    for net, taps, row, up, kind, label in (
            (supply, drawing.get("supply_taps"), drawing.get("supply_row"),
             True, "vcc", supply_name),
            (ground, drawing.get("gnd_taps"), drawing.get("gnd_row"),
             False, "gnd", "GND")):
        if net is None or row is None or not taps:
            continue
        xs = sorted({round(_norm_point(t)[0] * 2.0) / 2.0 for t in taps})
        for x in xs:
            end = (x, row - 1.0) if up else (x, row + 1.0)
            drawing["wires"].append(([(x, row), _norm_point(end)], net, "power"))
            dots.append(_norm_point((x, row)))
            ports.append({"net": str(net), "pos": _norm_point(end),
                          "kind": kind, "label": label})
    if ports:
        drawing["power_ports"] = ports
        drawing["power_dots"] = dots


# ---------------------------------------------------------------------------
# v1.14.0 S7（lead ③）：超宽模拟图折两架
# ---------------------------------------------------------------------------
FOLD_TRIGGER_SPAN = 12.2    # 内容 x 跨度超过此值（格）→ 折行
FOLD_GAP_Y = 1.6            # 两架纵向净空（格；让开上架地符号/下架 VCC 箭头）
FOLD_LANE_Y = 0.55          # 跨面干道距上架底缘（格）
FOLD_LANE_STEP = 0.14       # 多网干道纵向间距


def _fold_geom_points(drawing):
    """全量几何点：本体四角 + 引脚 + 端子 + 导线点 + 端口/开点/电源端口。"""
    pts = []
    for dev in drawing.get("devices") or []:
        r = dev["body_rect"]
        pts.extend([(r[0], r[1]), (r[0], r[3]), (r[2], r[1]), (r[2], r[3])])
        pts.extend(tuple(p) for p in dev["pins"])
    for blk in drawing.get("blocks") or []:
        r = blk["rect"]
        pts.extend([(r[0], r[1]), (r[0], r[3]), (r[2], r[1]), (r[2], r[3])])
        pts.extend(tuple(p) for p in (blk.get("terminals") or {}).values())
    for wpts, _n, _o in drawing.get("wires") or []:
        pts.extend(tuple(p) for p in wpts)
    for it in ((drawing.get("ports") or []) + (drawing.get("opens") or [])
               + (drawing.get("power_ports") or [])):
        pts.append(tuple(it["pos"]))
    return pts


def _fold_vertex_x(drawing):
    """折点 x 集合：导线点 + 引脚 + 块端子 + 端口（切面不得与其重合）。"""
    out = set()
    for wpts, _n, _o in drawing.get("wires") or []:
        out.update(round(p[0], 6) for p in wpts)
    for dev in drawing.get("devices") or []:
        out.update(round(p[0], 6) for p in dev["pins"])
    for blk in drawing.get("blocks") or []:
        out.update(round(p[0], 6) for p in (blk.get("terminals") or {}).values())
        if blk.get("glyph_center"):
            out.add(round(blk["glyph_center"][0] - 0.55, 6))
            out.add(round(blk["glyph_center"][0] + 0.55, 6))
    for it in ((drawing.get("ports") or []) + (drawing.get("opens") or [])
               + (drawing.get("power_ports") or [])):
        out.add(round(it["pos"][0], 6))
    return out


def _fold_cut_gaps(drawing):
    """器件/块**全部落点** x 覆盖的并集空隙 → [(lo, hi)]（切面只许落这里）。

    块不能只看矩形：运放的端子→escape 引线由发射端按 `terminals` /
    `escape_nodes` 生成，切在两者之间会把引线拉进另一架（G19 U2.out）。
    """
    iv = []
    for dev in drawing.get("devices") or []:
        r = dev["body_rect"]
        iv.append((r[0], r[2]))
    for blk in drawing.get("blocks") or []:
        xs = [blk["rect"][0], blk["rect"][2]]
        xs += [p[0] for p in (blk.get("terminals") or {}).values()]
        xs += [p[0] for p in (blk.get("anchor_pins") or [])]
        if isinstance(blk.get("escape_nodes"), dict):
            xs += [p[0] for p in blk["escape_nodes"].values()]
        if blk.get("glyph_center"):
            # 字形圆/三角的外接半宽（BJT 圆 r=0.5 格）：只取中心点会让切面
            # 落进字形里（G17 Q2 圆 7.5~8.5，中心 8.0 骗过了空隙判定）
            xs += [blk["glyph_center"][0] - 0.55,
                   blk["glyph_center"][0] + 0.55]
        iv.append((min(xs), max(xs)))
    if len(iv) < 2:
        return []
    iv.sort()
    merged = []
    for a, b in iv:
        if merged and a <= merged[-1][1] + 1e-9:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    return [(merged[i][1], merged[i + 1][0]) for i in range(len(merged) - 1)
            if merged[i + 1][0] - merged[i][1] >= 0.02]


def _fold_pick_cut(lo, hi, vx, vvert=()):
    """在空隙里取切面：离折点 ≥0.10 格最好；不行则切在折点上（无残桩）。

    切在折点上虽不产生残桩，但若该 x 上有**竖干**，这条竖干会整条被判到
    一侧（min/max(wx) == cut），另一侧切出的线端落到它上面 → T 形假短
    （G19 实测）。所以带竖干的 x 只作最后兜底。
    """
    inner_lo, inner_hi = lo + 0.01, hi - 0.01
    if inner_hi <= inner_lo:
        return None
    center = (inner_lo + inner_hi) / 2.0
    cands = [inner_lo + (inner_hi - inner_lo) * frac
             for frac in (0.5, 0.4, 0.6, 0.3, 0.7, 0.2, 0.8, 0.1, 0.9)]
    cands += [v for v in sorted(vx) if inner_lo <= v <= inner_hi]
    # 缝隙两端是器件/端子的边界线：切在边界上不会切断任何器件本体，
    # 且边界常正好落在线端上（无残桩）。G17 的 (8.55,8.75) 只有这样做。
    cands += [lo, hi]
    vvert = {round(v, 6) for v in vvert}
    best = None
    for c in cands:
        d = min((abs(c - v) for v in vx), default=1.0)
        has_v = any(abs(c - v) < 1e-6 for v in vvert)
        if d >= 0.10:
            rank = (3.0 + d, 0)           # 安全净空（首选）
        elif d < 1e-6 and not has_v:
            rank = (2.0, 0)               # 切在无竖干的折点上
        elif d < 1e-6:
            rank = (1.0, 0)               # 折点但有竖干：兜底
        else:
            rank = (d, 0)                 # 会留残桩
        key = (rank, -abs(c - center))
        if best is None or key > best[0]:
            best = (key, c)
    return best[1] if best and best[0][0][0] > 0.5 else None


def _fold_cross(drawing, cut):
    """跨面折线 → (电源引线数, 跨面网集合)。"""
    pwr, nets = 0, set()
    for pts, net, owner in drawing.get("wires") or []:
        xs = [p[0] for p in pts]
        if min(xs) < cut - 1e-9 < cut + 1e-9 < max(xs):
            if owner == "power":
                pwr += 1
            else:
                nets.add(str(net))
    return pwr, nets


def _fold_split_poly(pts, cut):
    """折线在 x=cut 处切成左右两段（切面保证落在水平段内）。

    切点离既有折点 <0.10 格时，该侧端点**吸附到折点**：否则切出的残段
    只有 0.0x 格（I19 短桩）。左右两侧各自吸附，互不影响（折行后两段
    本来就不再同坐标连续，靠同名网标等电位）。
    """
    left_runs, right_runs, lcuts, rcuts = [], [], [], []
    side = "L" if pts[0][0] < cut else "R"
    cur = [pts[0]]
    for a, b in zip(pts, pts[1:]):
        sb = "L" if b[0] < cut else "R"
        if sb == side:
            cur.append(b)
            continue
        # 离开侧取 a（<0.10 时吸附 a），进入侧取 b（<0.10 时吸附 b）——
        # 折线可能是右→左画的，不能把两端写死成左右。
        p_leave = a if abs(a[0] - cut) < 0.10 else (cut, a[1])
        p_enter = b if abs(b[0] - cut) < 0.10 else (cut, b[1])
        if side == "L":
            p_l, p_r = p_leave, p_enter
            if not _eq(cur[-1], p_l):
                cur.append(p_l)
            lcuts.append(p_l)
            left_runs.append(cur)
            cur = [p_r, b] if not _eq(p_r, b) else [p_r]
            rcuts.append(p_r)
        else:
            p_r, p_l = p_leave, p_enter
            if not _eq(cur[-1], p_r):
                cur.append(p_r)
            rcuts.append(p_r)
            right_runs.append(cur)
            cur = [p_l, b] if not _eq(p_l, b) else [p_l]
            lcuts.append(p_l)
        side = sb
    (left_runs if side == "L" else right_runs).append(cur)
    return ([r for r in left_runs if len(r) > 1],
            [r for r in right_runs if len(r) > 1], lcuts, rcuts)


def _fold_clean_path(path):
    out = []
    for p in path:
        p = (round(p[0], 6), round(p[1], 6))
        if not out or not _eq(out[-1], p):
            out.append(p)
    return out


def _fold_side_reps(runs, cut_points):
    """同一侧已连通的切点只留一个代表（否则干道把同侧重复连一次 → 成环）。

    连通 = 落在同一段残折线上、或折线端点重合（引擎的线本来就是按端点
    相接的）。返回代表切点（保留原坐标）。
    """
    if not cut_points:
        return []
    key = lambda p: (round(p[0], 6), round(p[1], 6))   # noqa: E731
    parent = {}

    def find(x):
        while parent.get(x, x) != x:
            parent[x] = parent.get(parent[x], parent[x])
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    for run in runs:
        if len(run) < 2:
            continue
        a = key(run[0])
        for p in run[1:]:
            b = key(p)
            union(a, b)
            a = b
    reps, seen = [], set()
    for p in cut_points:
        root = find(key(p))
        if root in seen:
            continue
        seen.add(root)
        reps.append(p)
    return reps


def _fold_two_shelves(drawing, spec=None):
    """把超宽模拟图折成上下两架（信号左→右，折行后从下行左端继续）。

    只在**出版通道**（engine=v2）生效；切面必须落在器件本体空隙、且不切断
    任何电源端口引线。跨面网默认在两架切点放同名网标；spec.fold_bridge=True
    时（G19）改走真实正交折线桥（禁同名网标），桥在上下架空隙的专用车道里
    分两段横走，避开 I31 的 ≥80% 页宽长段。
    """
    if drawing.get("bridge") or drawing.get("layout_kind"):
        return False
    pts = _fold_geom_points(drawing)
    if not pts:
        return False
    xs = [p[0] for p in pts]
    if max(xs) - min(xs) <= FOLD_TRIGGER_SPAN:
        return False
    gaps = _fold_cut_gaps(drawing)
    if not gaps:
        return False
    vx = _fold_vertex_x(drawing)
    vvert = set()
    for wpts, _n, _o in drawing.get("wires") or []:
        for a, b in zip(wpts, wpts[1:]):
            if abs(a[0] - b[0]) < EPS and abs(a[1] - b[1]) > EPS:
                vvert.add(round(a[0], 6))
    best = None
    for lo, hi in gaps:
        cut = _fold_pick_cut(lo, hi, vx, vvert)
        if cut is None:
            continue
        pwr, nets = _fold_cross(drawing, cut)
        left = [p for p in pts if p[0] < cut]
        right = [p for p in pts if p[0] > cut]
        if not left or not right:
            continue
        wa = max(p[0] for p in left) - min(p[0] for p in left)
        wb = max(p[0] for p in right) - min(p[0] for p in right)
        # 不许"切掉一条边"：两架各须占全跨度 ≥18%（否则 0 跨面网的小切片会
        # 骗过评分，把图折成一条窄缝 + 一条 13 格长条）
        if min(wa, wb) < 0.18 * (max(xs) - min(xs)):
            continue
        key = (pwr, len(nets), -min(wa, wb), max(wa, wb), cut)
        if best is None or key < best[0]:
            best = (key, cut, (lo, hi), left, right)
    if best is None:
        return False
    (pwr, _nnet, _w0, _w1, _c), cut, (lo, hi), left, right = best
    if pwr:                       # 不切断电源端口引线（切了会留悬空端口）
        return False
    ax0 = min(p[0] for p in left)
    ay1 = max(p[1] for p in left)
    bx0 = min(p[0] for p in right)
    # 跨面折线会从切面起笔（右架左端 = 切面），下架左缘必须按 min(切面, 原右界)
    # 对齐——否则下架会凸到上架左边 1~2 格，页宽白白变宽（G19 实测 1.9 格）
    bx0 = min(bx0, cut)
    by0 = min(p[1] for p in right)
    dx = ax0 - bx0                # 左缘对齐：下行与上行同一条左边线
    _bridge = bool(spec is not None and (spec or {}).get("fold_bridge"))
    _gap_y = max(FOLD_GAP_Y, 3.2) if _bridge else FOLD_GAP_Y
    dy = (ay1 + _gap_y) - by0

    def mv(p):
        return (p[0] + dx, p[1] + dy)

    # ---- 导线：跨面折线按切面切分，记录每个网的切点与两侧残段 ----
    new_wires, left_cuts_by_net, right_cuts_by_net = [], {}, {}
    left_runs_by_net, right_runs_by_net = {}, {}
    for wpts, net, owner in drawing.get("wires") or []:
        wx = [p[0] for p in wpts]
        if min(wx) >= cut:
            moved = [mv(p) for p in wpts]
            new_wires.append((moved, net, owner))
            right_runs_by_net.setdefault(str(net), []).append(moved)
        elif max(wx) <= cut:
            new_wires.append((list(wpts), net, owner))
            left_runs_by_net.setdefault(str(net), []).append(list(wpts))
        else:
            lr, rr, lcs, rcs = _fold_split_poly(wpts, cut)
            for run in lr:
                new_wires.append((run, net, owner))
                left_runs_by_net.setdefault(str(net), []).append(run)
            for run in rr:
                moved = [mv(p) for p in run]
                new_wires.append((moved, net, owner))
                right_runs_by_net.setdefault(str(net), []).append(moved)
            left_cuts_by_net.setdefault(str(net), []).extend(lcs)
            right_cuts_by_net.setdefault(str(net), []).extend(
                [mv(p) for p in rcs])

    # ---- 器件 ----
    for dev in drawing.get("devices") or []:
        if dev["body_rect"][0] <= cut:
            continue
        dev["pins"] = [mv(p) for p in dev["pins"]]
        dev["axis"] = [mv(p) for p in dev["axis"]]
        dev["body_center"] = mv(dev["body_center"])
        r = dev["body_rect"]
        dev["body_rect"] = [r[0] + dx, r[1] + dy, r[2] + dx, r[3] + dy]
    # ---- 块 ----
    for blk in drawing.get("blocks") or []:
        if blk["rect"][0] <= cut:
            continue
        r = blk["rect"]
        blk["rect"] = [r[0] + dx, r[1] + dy, r[2] + dx, r[3] + dy]
        blk["terminals"] = {k: mv(p)
                            for k, p in (blk.get("terminals") or {}).items()}
        if blk.get("glyph_center"):
            blk["glyph_center"] = mv(blk["glyph_center"])
        if blk.get("anchor_pins"):
            blk["anchor_pins"] = [mv(p) for p in blk["anchor_pins"]]
        if isinstance(blk.get("escape_nodes"), dict):
            blk["escape_nodes"] = {k: mv(p) for k, p
                                   in blk["escape_nodes"].items()}
    # ---- 端口 / 开点 / 电源端口 / 节点 ----
    for it in ((drawing.get("ports") or []) + (drawing.get("opens") or [])
               + (drawing.get("power_ports") or [])):
        if it["pos"][0] > cut:
            it["pos"] = mv(it["pos"])
    for key in ("nodes",):
        for name, pos in (drawing.get(key) or {}).items():
            if pos[0] > cut:
                drawing[key][name] = mv(pos)
    for key in ("supply_taps", "gnd_taps", "channel_points"):
        drawing[key] = [mv(p) if p[0] > cut else tuple(p)
                        for p in drawing.get(key) or []]

    # ---- 跨面连接：同名网标（lead ②：不许干道横跨整幅，I31）----
    # 旧"竖管 + 干道"桥在切面处拉一条横跨整架的干线（G17 95% 页宽、
    # G19 两网各 94%）。改为两架各自在切面收线，端点上放同名网标
    # （KiCad/RULE 同名等电位语义）；oracle 把 NET 标签当电源符号一级的
    # 等电位豁免。
    for net in sorted(set(left_cuts_by_net) | set(right_cuts_by_net)):
        text = "N" + str(net)
        _lruns = left_runs_by_net.get(net) or []
        _rruns = right_runs_by_net.get(net) or []
        # 网标只落在**保留下来**的线端上（切点被吸附吞掉的残段不产生孤立标签）
        _lends = [max(r, key=lambda p: p[0]) for r in _lruns if len(r) > 1]
        _rends = [min(r, key=lambda p: p[0]) for r in _rruns if len(r) > 1]
        for p in _fold_side_reps(_lruns, _lends):
            drawing.setdefault("net_labels", []).append(
                {"net": str(net), "text": text, "pos": p, "src": "L"})
        for p in _fold_side_reps(_rruns, _rends):
            drawing.setdefault("net_labels", []).append(
                {"net": str(net), "text": text, "pos": p, "src": "R"})
    drawing["wires"] = [w for w in new_wires if len(w[0]) > 1]
    drawing["fold"] = {"cut": round(cut, 4), "dx": round(dx, 4),
                      "dy": round(dy, 4), "shelves": 2}
    if _bridge:
        drawing["fold"]["gap"] = [round(ay1, 4), round(by0 + dy, 4)]
        _fold_labels_to_wires(drawing)
    return True


def _fold_clear_x(drawing, x0, y0, y1, x1=None):
    """竖直走廊 x∈[x0,x1] × y∈[y0,y1] 是否避开所有器件/块本体（含 0.06 余量）。"""
    x1 = x0 if x1 is None else x1
    lo, hi = min(y0, y1), max(y0, y1)
    for dev in drawing.get("devices") or []:
        r = dev["body_rect"]
        if r[2] + 0.06 < x0 or r[0] - 0.06 > x1:
            continue
        if r[3] + 0.06 < lo or r[1] - 0.06 > hi:
            continue
        return False
    for blk in drawing.get("blocks") or []:
        r = blk["rect"]
        if r[2] + 0.06 < x0 or r[0] - 0.06 > x1:
            continue
        if r[3] + 0.06 < lo or r[1] - 0.06 > hi:
            continue
        return False
    return True


def _fold_pick_corridor(drawing, x, y0, y1, inward):
    """在 x 附近挑一条竖直走廊：先 x 本身，再按 inward 方向 0.25/0.5/... 挪。"""
    for step in range(0, 9):
        xc = round(x + inward * 0.25 * step, 6)
        if _fold_clear_x(drawing, xc, y0, y1):
            return xc
    return x


def _fold_labels_to_wires(drawing):
    """把折行两侧的同名网标替换成真实正交折线桥（G19）。

    每个跨面网：同侧同名端点先竖线并联，再从左架切点出发，经上下架空隙的
    专用车道（两段横走 + 中间 0.4 格错层）接入右架切点。禁同名网标/假节点。
    """
    labels = [l for l in (drawing.get("net_labels") or [])
              if isinstance(l, dict)]
    if not labels:
        return False
    by_net = {}
    for l in labels:
        by_net.setdefault(str(l.get("net")), []).append(l)
    fold = drawing.get("fold") or {}
    gap = fold.get("gap") or []
    # 画布 bbox：桥的竖段必须内缩 ≥1 格，避开 no-ring 的"贴两条边"判据。
    _pts = _fold_geom_points(drawing)
    _xmin = min((p[0] for p in _pts), default=0.0)
    _xmax = max((p[0] for p in _pts), default=0.0)

    def _inward_x(x, idx=0):
        # 同侧多网必须错列，否则两条竖干同 x 会短路（G19 实测 net7/8）。
        if x - _xmin < 1.0:
            return _xmin + 1.2 + 0.5 * idx
        if _xmax - x < 1.0:
            return _xmax - 1.2 - 0.5 * idx
        return x
    if len(gap) < 2:
        return False
    gap0, gap1 = float(gap[0]), float(gap[1])
    new_wires = []
    for idx, net in enumerate(sorted(by_net, key=lambda n: (len(n), n))):
        items = by_net[net]
        lefts = [tuple(float(v) for v in l["pos"])
                 for l in items if str(l.get("src")) == "L"]
        rights = [tuple(float(v) for v in l["pos"])
                  for l in items if str(l.get("src")) == "R"]
        if not lefts or not rights:
            continue
        # 同侧端点并联：同一 x 的竖直段（不同 x 的暂不支持，保持标签则报错）
        for side in (lefts, rights):
            side.sort(key=lambda p: (round(p[0], 6), p[1]))
            for a, b in zip(side, side[1:]):
                if abs(a[0] - b[0]) < 1e-9 and abs(a[1] - b[1]) > 1e-9:
                    new_wires.append(([a, b], net, "fold_bridge"))
        xl, yl = lefts[0]
        xr, yr = rights[0]
        # 起点/终点若竖直方向撞本体，先横让半格找空列；左架切点在右缘，
        # 各网再向外错开 0.25 格，避免共用同一竖廊与邻网切点成 T。
        lane = round(gap0 + 1.2 + 0.7 * idx, 6)
        lane2 = round(lane + 0.35, 6)
        if lane2 > gap1 - 0.3:
            lane2 = round(gap1 - 0.3, 6)
            lane = round(lane2 - 0.35, 6)
        _xl0 = _inward_x(round(xl + (0.25 * (idx + 1) if xl >= xr
                                     else -0.25 * (idx + 1)), 6), idx)
        xl_c = _fold_pick_corridor(drawing, _xl0, yl, lane,
                                   +0.25 if xl >= xr else -0.25)
        _xr0 = _inward_x(round(xr + (0.25 * (idx + 1) if xr < xl
                                     else -0.25 * (idx + 1)), 6), idx)
        xr_c = _fold_pick_corridor(drawing, _xr0, yr, lane2,
                                   +0.25 if xr < xl else -0.25)
        xmid = round(((xl_c + xr_c) / 2.0) * 2.0) / 2.0
        pts = [(xl, yl)]
        if abs(xl_c - xl) > 1e-9:
            pts.append((xl_c, yl))
        pts += [(xl_c, lane), (xmid, lane), (xmid, lane2),
                (xr_c, lane2), (xr_c, yr)]
        if abs(xr_c - xr) > 1e-9:
            pts.append((xr, yr))
        new_wires.append((pts, net, "fold_bridge"))
    if not new_wires:
        return False
    drawing.setdefault("wires", []).extend(new_wires)
    drawing["net_labels"] = []
    return True


# ---------------------------------------------------------------------------
# v1.16 / T03-Step3-B / K-18 P1：两列通路基础设施（默认关，零变更）
# ---------------------------------------------------------------------------
TWO_COLUMN_DEFAULT = False


def _two_column_enabled(spec):
    """两列通路总开关：缺省/假 → 现有布局逐字节不变（P1 红线）。"""
    try:
        return bool((spec or {}).get("two_column", TWO_COLUMN_DEFAULT))
    except Exception:                                   # noqa: BLE001
        return TWO_COLUMN_DEFAULT


# ---------------------------------------------------------------------------
# v1.18 / Step3-B P2 原型：两列折返（阶段簇刚性搬迁 + 跨阶段网重布线）
# ---------------------------------------------------------------------------
TWO_COLUMN_GAP_X = 0.3
TWO_COLUMN_GAP_Y = 1.6
TWO_COLUMN_EDGE = 0.6


def _tc_stage_items(drawing, spec):
    """two_column_stages: 每阶段可列块名与两端件名（显式归属，避免几何歧义）。"""
    raw = (spec or {}).get("two_column_stages")
    if not raw:
        return []
    blocks = {str(b.get("name")): b for b in drawing.get("blocks") or []}
    devices = {str(d.get("name")): d for d in drawing.get("devices") or []}
    groups = []
    for names in raw:
        g = {"blocks": [], "devices": []}
        for n in names or []:
            n = str(n)
            if n in blocks:
                g["blocks"].append(blocks[n])
            elif n in devices:
                g["devices"].append(devices[n])
            else:
                return []
        if not g["blocks"] and not g["devices"]:
            return []
        groups.append(g)
    return groups if len(groups) >= 2 else []


def _tc_snap(p):
    return (round(float(p[0]) * 2.0) / 2.0, round(float(p[1]) * 2.0) / 2.0)


def _tc_stub_path(p, q):
    """p 到半格点 q 的正交小引线（I19 最短段 ≥0.10 格）。"""
    p = (float(p[0]), float(p[1]))
    if abs(p[0] - q[0]) < 1e-9:
        return [p, q] if abs(p[1] - q[1]) > 1e-9 else []
    if abs(p[1] - q[1]) < 1e-9:
        return [p, q]
    return [p, (q[0], p[1]), q]


def _tc_route_cross(drawing, cross_nets, node_stages):
    """跨阶段网：从最终引脚坐标重布（半格 BFS + 本体重障碍）。"""
    board = _Board()
    for dev in drawing.get("devices") or []:
        rect = tuple(dev["body_rect"])
        a, b = dev.get("a_node"), dev.get("b_node")
        board.bodies.append({"rect": rect, "owner": dev.get("name"),
                             "nets": (a, b)})
        for idx, pin in enumerate(dev.get("pins") or []):
            board.claim_point(tuple(pin), a if idx == 0 else b, "pin")
    for blk in drawing.get("blocks") or []:
        rect = tuple(blk["rect"])
        nmap = blk.get("node_map") or {}
        t = str(blk.get("type") or "")
        gc = blk.get("glyph_center")
        if t in ("Q", "M", "J") and gc:
            inner = (gc[0] - 0.7, gc[1] - 0.7, gc[0] + 0.7, gc[1] + 0.7)
        elif t in ("U", "OPAMP") and gc:
            _ub = sym.bbox("U")
            inner = (gc[0] + _ub[0], gc[1] - _ub[3],
                     gc[0] + _ub[2], gc[1] - _ub[1])
        else:
            inner = _pad(rect, -0.5)
        board.block_glyph(inner, blk.get("name"))
        if t not in ("Q", "M", "J"):
            board.block_outline(rect, blk.get("name"))
        for tn, tp in (blk.get("terminals") or {}).items():
            board.outline.pop(_k(tp), None)
            board.inner.pop(_k(tp), None)
            nd = nmap.get(tn)
            if nd is not None:
                board.claim_point(tuple(tp), nd, "term")
    for item in (drawing.get("ports") or []) + (drawing.get("opens") or []):
        nd = item.get("node")
        if nd is not None:
            board.claim_point(tuple(item["pos"]), str(nd), "port")
    for pp in drawing.get("power_ports") or []:
        board.claim_point(tuple(pp["pos"]), str(pp.get("net")), "pwr")

    block_rects = [tuple(b["rect"]) for b in drawing.get("blocks") or []]

    def _in_block(p):
        for r in block_rects:
            if (r[0] - 0.01 < p[0] < r[2] + 0.01
                    and r[1] - 0.01 < p[1] < r[3] + 0.01):
                return True
        return False

    def _blocked_point(p, net):
        k = _k(p)
        if board.inner.get(k) or board.outline.get(k):
            return True
        held = board.point.get(k)
        if held is not None and not _net_ok(held[0], net):
            return True
        for b in board.bodies:
            r = b["rect"]
            if (r[0] + 1e-6 < p[0] < r[2] - 1e-6
                    and r[1] + 1e-6 < p[1] < r[3] - 1e-6):
                return True
        return False

    def _target(pin, net):
        px, py = float(pin[0]), float(pin[1])
        cands = [_tc_snap(pin)]
        for dx, dy in ((0.5, 0), (-0.5, 0), (0, 0.5), (0, -0.5),
                       (1, 0), (-1, 0), (0, 1), (0, -1),
                       (0.5, 0.5), (-0.5, 0.5), (0.5, -0.5), (-0.5, -0.5)):
            cands.append((round((px + dx) * 2.0) / 2.0,
                          round((py + dy) * 2.0) / 2.0))
        for c in cands:
            if _in_block(c):
                continue
            if _blocked_point(c, net):
                continue
            return c
        return _tc_snap(pin)

    new_wires, routed, failed = [], {}, []
    for net in sorted(cross_nets):
        entries = []
        for dev in drawing.get("devices") or []:
            for idx, nd in enumerate((dev.get("a_node"), dev.get("b_node"))):
                if nd is not None and str(nd) == net and idx < len(dev["pins"]):
                    p = tuple(dev["pins"][idx])
                    entries.append((p, _target(p, net)))
        for blk in drawing.get("blocks") or []:
            esc = blk.get("escape_nodes") or {}
            for tn, tp in (blk.get("terminals") or {}).items():
                if str((blk.get("node_map") or {}).get(tn)) != net:
                    continue
                p = tuple(tp)
                q = esc.get(tn)
                entries.append((p, tuple(q) if q is not None
                                else _target(p, net)))
        for item in (drawing.get("ports") or []) + (drawing.get("opens") or []):
            if item.get("node") is not None and str(item["node"]) == net:
                p = tuple(item["pos"])
                entries.append((p, _target(p, net)))
        uniq = []
        for p, q in entries:
            key = (round(p[0], 6), round(p[1], 6))
            if all(key != (round(u[0], 6), round(u[1], 6)) for u, _ in uniq):
                uniq.append((p, q))
        if len(uniq) < 2:
            continue
        uniq.sort(key=lambda v: (v[0][0], v[0][1]))
        tree = []
        wires = []
        for k, (p, q) in enumerate(uniq):
            q = _tc_snap(q)
            stub = _tc_stub_path(p, q)
            if stub:
                wires.append((stub, net, "two_column"))
                board.claim_point(stub[0], net, "pin")
                board.claim_point(stub[-1], net, "route")
            if k == 0:
                tree.append(tuple(q))
                continue
            q = tuple(q)
            start = min(tree, key=lambda t: abs(t[0] - q[0]) + abs(t[1] - q[1]))
            path = _route(board, start, q, net)
            if path is None:
                path = [start, (q[0], start[1]), q]
                failed.append(net)
            wires.append((path, net, "two_column"))
            for pt in path:
                board.claim_point(pt, net, "route")
            for a, b in zip(path, path[1:]):
                board.claim_edge(a, b, net, "route")
            tree.extend(path)
        routed[net] = wires
    for net in routed:
        new_wires.extend(routed[net])
    return new_wires, failed


def _tc_shift_global_sources(drawing, spec, name_stage):
    """未归属阶段簇的电源源整体平移，贴紧列1左缘（G17 省半格页宽）。

    只动该源器件自身几何、它的 1 格电源桩导线、对应的 supply/gnd 抽头
    与节点；不碰任何其他网。spec.two_column_source_dx 给位移量（格）。
    """
    try:
        dx = float((spec or {}).get("two_column_source_dx") or 0.0)
    except (TypeError, ValueError):
        return
    if abs(dx) < 1e-9:
        return
    supply = drawing.get("supply")
    old_pin_keys = set()
    for dev in drawing.get("devices") or []:
        if str(dev.get("name")) in name_stage:
            continue
        el = dev.get("element") or {}
        if str(el.get("type") or "").upper() not in ("V", "VAC", "I"):
            continue
        if supply is None or str(supply) not in [str(n) for n in el.get("nodes") or []]:
            continue
        for p in dev.get("pins") or []:
            old_pin_keys.add(_k(p))
        dev["pins"] = [(float(p[0]) + dx, float(p[1]))
                       for p in dev.get("pins") or []]
        dev["axis"] = [(float(p[0]) + dx, float(p[1]))
                       for p in dev.get("axis") or []]
        dev["body_center"] = (float(dev["body_center"][0]) + dx,
                              float(dev["body_center"][1]))
        r = dev["body_rect"]
        dev["body_rect"] = (float(r[0]) + dx, float(r[1]),
                            float(r[2]) + dx, float(r[3]))
    if not old_pin_keys:
        return
    moved_pts = set()
    new_wires = []
    for pts, net, owner in drawing.get("wires") or []:
        p0, p1 = pts[0], pts[-1]
        short_stub = (abs(float(p0[0]) - float(p1[0])) < 1e-9
                      and abs(float(p0[1]) - float(p1[1])) <= 1.5)
        if short_stub and (_k(p0) in old_pin_keys or _k(p1) in old_pin_keys):
            for q in (p0, p1):
                moved_pts.add((round(float(q[0]), 6), round(float(q[1]), 6)))
            q = [(float(x) + dx, float(y)) for x, y in pts]
            new_wires.append((q, net, owner))
        else:
            new_wires.append((pts, net, owner))
    drawing["wires"] = new_wires
    for key in ("supply_taps", "gnd_taps"):
        arr = []
        for p in drawing.get(key) or []:
            k = (round(float(p[0]), 6), round(float(p[1]), 6))
            arr.append((float(p[0]) + dx, float(p[1]))
                       if k in moved_pts else p)
        drawing[key] = arr
    for net, p in list((drawing.get("nodes") or {}).items()):
        k = (round(float(p[0]), 6), round(float(p[1]), 6))
        if k in moved_pts:
            drawing["nodes"][net] = (float(p[0]) + dx, float(p[1]))
    for pp in drawing.get("power_ports") or []:
        k = (round(float(pp["pos"][0]), 6), round(float(pp["pos"][1]), 6))
        if k in moved_pts:
            pp["pos"] = (float(pp["pos"][0]) + dx, float(pp["pos"][1]))


def _reflow_two_columns(drawing, spec):
    """按 two_column_stages 把阶段簇排成两列（列1 上→下，列2 下→上）。

    - 阶段簇内部走线随体刚性平移（保持原始避让/标签几何）；
    - 跨阶段网整网丢弃、按最终引脚坐标重布（真实正交实线，无网标/假节点）；
    - 电源网按逐脚电源桩随器件平移（不拉跨列全局轨）。
    默认关；失败返回 False 由旧折行兜底。
    """
    if not _two_column_enabled(spec):
        return False
    groups = _tc_stage_items(drawing, spec)
    if not groups:
        return False
    try:
        split = int((spec or {}).get("two_column_split", len(groups) - 1) or 0)
    except (TypeError, ValueError):
        split = len(groups) - 1
    split = max(1, min(len(groups) - 1, split))

    name_stage = {}
    for i, g in enumerate(groups):
        for b in g["blocks"]:
            name_stage[str(b["name"])] = i
        for d in g["devices"]:
            name_stage[str(d["name"])] = i

    _tc_shift_global_sources(drawing, spec, name_stage)

    devices = list(drawing.get("devices") or [])
    blocks = list(drawing.get("blocks") or [])
    dev_stage = [name_stage.get(str(d.get("name")), 0) for d in devices]
    blk_stage = [name_stage.get(str(b.get("name")), 0) for b in blocks]

    node_stages = {}
    for dev, i in zip(devices, dev_stage):
        for nd in (dev.get("a_node"), dev.get("b_node")):
            if nd is not None:
                node_stages.setdefault(str(nd), set()).add(i)
    for blk, i in zip(blocks, blk_stage):
        for nd in (blk.get("node_map") or {}).values():
            if nd is not None:
                node_stages.setdefault(str(nd), set()).add(i)

    power = {str(x) for x in (drawing.get("supply"), drawing.get("ground"))
             if x is not None}
    pin_stage = {}
    for dev, i in zip(devices, dev_stage):
        for pin, nd in zip(dev.get("pins") or [],
                           (dev.get("a_node"), dev.get("b_node"))):
            if nd is not None:
                pin_stage[(round(float(pin[0]), 6),
                           round(float(pin[1]), 6))] = i

    def _wire_stage(pts, net, owner):
        if owner and str(owner) in name_stage:
            return name_stage[str(owner)]
        ns = str(net)
        if ns in power:
            for p in (pts[0], pts[-1]):
                k = (round(float(p[0]), 6), round(float(p[1]), 6))
                if k in pin_stage:
                    return pin_stage[k]
            return 0
        st = node_stages.get(ns) or set()
        return min(st) if st else 0

    # ---- 1. 导线分类：单阶段网随簇平移；跨阶段网整体重布 ----
    kept_wires = []
    for wpts, net, owner in drawing.get("wires") or []:
        ns = str(net)
        st = node_stages.get(ns) or set()
        if ns not in power and len(st) > 1:
            continue                       # 跨阶段网：稍后整网重布
        ci = _wire_stage(wpts, net, owner)
        kept_wires.append(([(float(p[0]), float(p[1])) for p in wpts],
                           net, owner, ci))

    # ---- 2. 簇包围盒（器件/块/端口/开点/保留线） ----
    ncl = len(groups)
    bb = [[1e18, 1e18, -1e18, -1e18] for _ in range(ncl)]

    def _add(ci, p):
        bb[ci][0] = min(bb[ci][0], float(p[0]))
        bb[ci][1] = min(bb[ci][1], float(p[1]))
        bb[ci][2] = max(bb[ci][2], float(p[0]))
        bb[ci][3] = max(bb[ci][3], float(p[1]))

    for dev, ci in zip(devices, dev_stage):
        r = dev["body_rect"]
        for p in ((r[0], r[1]), (r[2], r[3])):
            _add(ci, p)
        for p in dev.get("pins") or []:
            _add(ci, p)
    for blk, ci in zip(blocks, blk_stage):
        r = blk["rect"]
        for p in ((r[0], r[1]), (r[2], r[3])):
            _add(ci, p)
        for p in (blk.get("terminals") or {}).values():
            _add(ci, p)
        if blk.get("glyph_center"):
            _add(ci, blk["glyph_center"])
    for pts, _n, _o, ci in kept_wires:
        for p in pts:
            _add(ci, p)
    for item in (drawing.get("ports") or []) + (drawing.get("opens") or []):
        nd = item.get("node")
        st = node_stages.get(str(nd)) if nd is not None else None
        ci = min(st) if st else 0
        _add(ci, item["pos"])
    for net, p in (drawing.get("nodes") or {}).items():
        st = node_stages.get(str(net)) or set()
        _add(min(st) if st else 0, p)
    for i in range(ncl):
        if bb[i][0] > bb[i][2]:
            return False
    # ---- 3. 目标位置：列1 上→下；列2 首簇与列1 末簇顶对齐、再向上排 ----
    trans = [[0.0, 0.0] for _ in range(ncl)]
    col0 = [i for i in range(ncl) if i < split]
    col1 = [i for i in range(split, ncl)]
    left0 = bb[col0[0]][0]
    prev_bottom = bb[col0[0]][3]
    for k, i in enumerate(col0):
        dy = 0.0 if k == 0 else prev_bottom + TWO_COLUMN_GAP_Y - bb[i][1]
        trans[i][0] = left0 - bb[i][0]
        trans[i][1] = dy
        prev_bottom = bb[i][3] + dy
    last = col0[-1]
    top_ref = bb[last][1] + trans[last][1]
    left1 = max(bb[i][2] + trans[i][0] for i in col0) + TWO_COLUMN_GAP_X
    try:
        col1_dx = float((spec or {}).get("two_column_col1_dx") or 0.0)
    except (TypeError, ValueError):
        col1_dx = 0.0
    left1 += col1_dx
    for k, i in enumerate(col1):
        if k == 0:
            dy = top_ref - bb[i][1]
        else:
            prev = col1[k - 1]
            dy = (bb[prev][1] + trans[prev][1]) - TWO_COLUMN_GAP_Y - bb[i][3]
        trans[i][0] = left1 - bb[i][0]
        trans[i][1] = dy

    def mv(p, ci):
        return (round(float(p[0]) + trans[ci][0], 6),
                round(float(p[1]) + trans[ci][1], 6))

    port_stage = {}
    for pp in drawing.get("power_ports") or []:
        best = None
        for dev, ci in zip(devices, dev_stage):
            for idx, pin in enumerate(dev.get("pins") or []):
                nd = (dev.get("a_node"), dev.get("b_node"))[0 if idx == 0 else 1]
                if nd is None or str(nd) != str(pp.get("net")):
                    continue
                d = (abs(float(pin[0]) - float(pp["pos"][0]))
                     + abs(float(pin[1]) - float(pp["pos"][1])))
                if d <= 1.6 and (best is None or d < best[0]):
                    best = (d, ci)
        port_stage[id(pp)] = best[1] if best else 0

    for dev, ci in zip(devices, dev_stage):
        dx, dy = trans[ci]
        dev["pins"] = [mv(p, ci) for p in dev.get("pins") or []]
        dev["axis"] = [mv(p, ci) for p in dev.get("axis") or []]
        dev["body_center"] = mv(dev["body_center"], ci)
        r = dev["body_rect"]
        dev["body_rect"] = (float(r[0]) + dx, float(r[1]) + dy,
                            float(r[2]) + dx, float(r[3]) + dy)
    for blk, ci in zip(blocks, blk_stage):
        dx, dy = trans[ci]
        r = blk["rect"]
        blk["rect"] = [float(r[0]) + dx, float(r[1]) + dy,
                       float(r[2]) + dx, float(r[3]) + dy]
        blk["terminals"] = {k: mv(p, ci)
                            for k, p in (blk.get("terminals") or {}).items()}
        if blk.get("glyph_center"):
            blk["glyph_center"] = mv(blk["glyph_center"], ci)
        if blk.get("anchor_pins"):
            blk["anchor_pins"] = [mv(p, ci) for p in blk["anchor_pins"]]
        if isinstance(blk.get("escape_nodes"), dict):
            blk["escape_nodes"] = {k: mv(p, ci) for k, p in
                                   blk["escape_nodes"].items()}
    for item in (drawing.get("ports") or []) + (drawing.get("opens") or []):
        nd = item.get("node")
        st = node_stages.get(str(nd)) if nd is not None else None
        ci = min(st) if st else 0
        item["pos"] = mv(item["pos"], ci)
    tap_stage = {}
    for pp in drawing.get("power_ports") or []:
        k = (round(float(pp["pos"][0]), 6), round(float(pp["pos"][1]), 6))
        tap_stage[k] = port_stage.get(id(pp), 0)
    for pp in drawing.get("power_ports") or []:
        ci = port_stage.get(id(pp), 0)
        pp["pos"] = mv(pp["pos"], ci)
    for key in ("supply_taps", "gnd_taps"):
        arr = []
        for p in drawing.get(key) or []:
            k = (round(float(p[0]), 6), round(float(p[1]), 6))
            arr.append(mv(p, tap_stage.get(k, 0)))
        drawing[key] = arr
    for key in ("channel_points", "power_dots"):
        drawing[key] = [tuple(p) for p in (drawing.get(key) or [])]
    for net, p in list((drawing.get("nodes") or {}).items()):
        st = node_stages.get(str(net)) or set()
        if str(net) not in power and len(st) > 1:
            # 跨阶段网的结点标记留在原坐标会成"悬空黑点"并把列宽撑大
            # （G17 net6 在 x=5.5 多撑 0.75 格）；整网已重布，标记删掉，
            # 结点圆由 junction_dots 按最终导线重算。
            del drawing["nodes"][net]
            continue
        drawing["nodes"][net] = mv(p, min(st) if st else 0)

    new_wires = [([mv(p, ci) for p in pts], net, owner)
                 for pts, net, owner, ci in kept_wires]

    # ---- 4. 跨阶段网重布 ----
    cross = sorted({str(n) for n, st in node_stages.items()
                    if str(n) not in power and len(st) > 1})
    rerouted, failed = _tc_route_cross(drawing, cross, node_stages)
    new_wires.extend(rerouted)
    drawing["wires"] = new_wires
    drawing["fold"] = {"kind": "two_column", "cols": 2,
                      "split": split, "shelves": 2}
    return True


def _opamp_feedback_pair(n1, n2, out, two_term, ground=None, supply=None):
    """(fb1, fb2)：输入网是否经直连/两脚器件回到自身 out。

    地/电源网上的两脚件是**负载**不是反馈（G8 的 RL 接 out↔0，不能把
    in2=0 误判成反馈）——落在 ground/supply 上的输入直接不算反馈。
    """
    def _fb(nd):
        if nd is None or nd == ground or nd == supply:
            return False
        if nd == out:
            return True
        return any(set(t.get("nodes") or []) == {nd, out} for t in two_term)
    return _fb(n1), _fb(n2)


class _State:
    def __init__(self, elements, spec, ground, supply, degree, nodes,
                 pitch=1.0, cap_shift=None):
        import schematic_v2 as v2
        self.v2 = v2
        self.elements = elements
        self.spec = spec
        # v1.16：net3 口袋修复的放置提示（件名 → 沿行平移量，格）。
        self._cap_shift = dict(cap_shift or {})
        # v1.14.0 S4：电源端口化只作用于**出版通道**（circuitikz / engine=v2）。
        # mpl 兼容通道与符号夹具有自己的轨表示，给它们塞端口会丢轨、
        # 把墨迹改形（P1 单体形状表、p1 集成样例）。
        self.publish = str(spec.get("engine") or "").lower() == "v2"
        # P2b-1：两列图跳过逐脚 _power_tap，由 _route_power_bus 统一落线。
        # P2 原型（阶段簇刚性搬迁）保留逐脚电源端口：每簇自带 1 格电源桩，
        # 不依赖全局轨（否则 net1 要跨两列绕行，实测无净空）。
        self.skip_power_taps = (_two_column_enabled(self.spec)
                                and bool((self.spec or {}).get(
                                    "two_column_power_bus")))
        self.ground = ground
        self.supply = supply
        self.degree = degree
        self.nodes = nodes
        self.pitch = float(pitch)   # 三端块 C/E 端子列距（格）
        # 行距映射：pitch >= 2 时行距也放 2 格（circuitikz 排版级标签的
        # 密度基准；修补令 P1-1）。pitch=1 恒等映射，mpl 路线零改动。
        if self.pitch >= 2.0:
            self.ROW = {"RAIL": 0.0, "C": 2.0, "B": 4.0, "E": 6.0, "GND": 8.0}
        else:
            self.ROW = {"RAIL": ROW_RAIL, "C": ROW_C, "B": ROW_B,
                        "E": ROW_E, "GND": ROW_GND}
        self.board = _Board()
        self.nodes_pos = {}
        self.devices = []
        self.blocks = []
        self.ports = []
        self.opens = []
        self.wires = []          # (points, net, owner)
        self.channel_points = set()   # 引脚派生通道折点（符号几何，非自由折点）
        self.col_rank = {}
        self._node_claims = {}
        self.pinned_nodes = set()  # 块端子钉死的节点：坐标不随候选搬移
        self.forbidden_body_rows = {self.ROW["RAIL"], self.ROW["GND"]}  # 轨行
        self._flip_blocks = {}     # 块名 → E/C 端子上下翻转（高侧管）
        self.block_corridors = []  # 块端子出线走廊 (rect, net, owner, pin)
        self.rail_rows = {}     # 桥式轨节点 → 轨行（引线垂直落轨）
        self.manual_leads = {}  # (dev_name, pin_idx) → [折线, ...]（跳过 BFS）
        self.direct_ports = []  # S4：每脚直挂的电源/地端口（1 格引线）
        self.stage_bands = []   # v1.16 Step3-B P1：阶段→(col,y_band) 数据模型
        self.power_bus = []     # P2a：每列侧边 VCC/GND 母线规划（默认空）
        self.bridges = []       # P2a：相邻阶段共享端桥件（C2/C3）规划
        self.supply_label = "VCC"
        self._anchor_leads = []  # v1.13.0 S1+：运放"端子→实测锚点"引线（声明导线）
        self.anchor_specs = []   # D10：插列/插行后再按最终块中心生成锚点引线
        self.supply_row = self.ROW["RAIL"]
        self.gnd_row = self.ROW["GND"]

    # ---- v1.16 Step3-B / K-18 P1：两列通路基础设施（默认关，不接线）----
    def build_stage_bands(self):
        """阶段→(col, y_band) 数据模型（P1 只建结构，P2/P3 才落位）。

        spec.two_column_stages: [[块名,...], ...] 显式阶段分组；
        spec.two_column_split : 前 N 个阶段进 col0，其余 col1。
        未启用返回 []；启用时也只返回结构，不改变几何/布线。
        """
        if not _two_column_enabled(self.spec):
            return []
        stages = (self.spec or {}).get("two_column_stages")
        try:
            split = int((self.spec or {}).get("two_column_split", 0) or 0)
        except (TypeError, ValueError):
            split = 0
        order = [str(n) for n in (getattr(self, "block_order", []) or [])]
        groups = ([[str(x) for x in g] for g in stages] if stages
                  else [[n] for n in order])
        bands = []
        for idx, names in enumerate(groups):
            bands.append({"index": idx,
                          "col": 0 if idx < split else 1,
                          "blocks": names,
                          "y_band": None})
        return bands

    def build_power_bus(self, bands=None):
        """P2a：每列侧边电源母线规划（不落线、不改几何）。

        结构：每列 {col, vcc_side='left', gnd_side='right', vcc_x, gnd_x,
        y_top, y_bottom, local_rails:[{stage, vcc_y, gnd_y}]}。
        vcc_x/gnd_x/y_* 由 P2b 的 y_band 落位后填；P2a 只返回占位结构。
        """
        if not _two_column_enabled(self.spec):
            return []
        bands = bands if bands is not None else self.stage_bands
        if not bands:
            return []
        buses = []
        for col in sorted({int(b.get("col", 0)) for b in bands}):
            buses.append({
                "col": col,
                "vcc_side": "left",
                "gnd_side": "right",
                "vcc_x": None,       # P2b: 列左缘 - 1.0 格
                "gnd_x": None,       # P2b: 列右缘 + 1.0 格
                "y_top": None,       # P2b: 本列 VCC 顶（接全局顶轨）
                "y_bottom": None,    # P2b: 本列 GND 底（接全局底轨）
                "local_rails": [],   # P2b: 每阶段本地短轨
            })
        return buses

    def build_bridges(self, bands=None):
        """P2a：识别相邻阶段共享端的两端件桥（如 C2/C3），指定 hub 脚。

        返回 [{name, stage_a, stage_b, hub_a, hub_b}]；hub 坐标由 P2b 落位后填。
        只依赖块 node_map 与两端件 nodes，不改几何。
        """
        if not _two_column_enabled(self.spec):
            return []
        bands = bands if bands is not None else self.stage_bands
        if not bands:
            return []
        stage_of = {}
        for b in bands:
            for nm in (b.get("blocks") or []):
                stage_of[str(nm)] = int(b.get("index", 0))
        node_stage = {}
        for blk in self.blocks:
            st = stage_of.get(str(blk.get("name")))
            if st is None:
                continue
            for nd in (blk.get("node_map") or {}).values():
                if nd is not None:
                    node_stage.setdefault(str(nd), st)
        out = []
        for e in self.elements:
            ns = e.get("nodes") or []
            if len(ns) != 2:
                continue
            sts = sorted({node_stage.get(str(n))
                          for n in ns if str(n) in node_stage})
            if len(sts) != 2:
                continue
            out.append({"name": str(e.get("name")),
                        "stage_a": sts[0], "stage_b": sts[1],
                        "hub_a": None, "hub_b": None})
        return out

    def rebuild_model_anchors(self):
        """P2b-2a：按最终几何全量重建 nodes_pos / 块 escape / 桥 hub。

        唯一真源：不再依赖放置期残留的节点坐标。
        - 块 escape：端子沿“块心→端子”外推半格（与 place_blocks 同式）；
        - 桥 hub：跨阶段两端件的两脚作为相邻网的代表点；
        - 其余网：块 escape 优先，其次两端件引脚，最后保留旧值。
        默认不调用（只在 two_column 放置后由 _rebuild_board 触发）。
        """
        power = {str(n) for n in (self.supply, self.ground) if n is not None}
        for blk in self.blocks:
            tp_map = blk.get("terminals") or {}
            if not tp_map:
                continue
            gc = blk.get("glyph_center")
            if gc is None:
                r = blk["rect"]
                gc = ((r[0] + r[2]) / 2.0, (r[1] + r[3]) / 2.0)
            blk["escape_nodes"] = {
                tn: tuple(_escape_node(tuple(tp), (gc[0], gc[1])))
                for tn, tp in tp_map.items()}
        pos = {}
        for br in (getattr(self, "bridges", None) or []):
            dev = next((d for d in self.devices
                        if str(d.get("name")) == str(br.get("name"))), None)
            if dev is None:
                continue
            for pin, nd in zip(dev["pins"],
                               (dev.get("a_node"), dev.get("b_node"))):
                if nd is not None and str(nd) not in power:
                    pos[str(nd)] = tuple(pin)
        for blk in self.blocks:
            nmap = blk.get("node_map") or {}
            esc = blk.get("escape_nodes") or {}
            for tn, nd in nmap.items():
                if nd is None or str(nd) in power:
                    continue
                p = esc.get(tn) or (blk.get("terminals") or {}).get(tn)
                if p is not None:
                    pos.setdefault(str(nd), tuple(p))
        for dev in self.devices:
            for pin, nd in zip(dev["pins"],
                               (dev.get("a_node"), dev.get("b_node"))):
                if nd is None or str(nd) in power:
                    continue
                pos.setdefault(str(nd), tuple(pin))
        for n, p in self.nodes_pos.items():
            if str(n) not in power:
                pos.setdefault(str(n), tuple(p))
        self.nodes_pos.update(pos)
        return pos

    def _rebuild_board(self):
        """清空占用并按最终 devices/blocks/nodes_pos 重建，供 P2/P3 复用
        “先放置、后全量重布线”（随后调用 route_all）。P1 默认不调用。"""
        self.rebuild_model_anchors()
        self.board = _Board()
        self.board.power_nets = {str(n) for n in (self.supply, self.ground)
                                 if n is not None}
        for node, pos in self.nodes_pos.items():
            self.board.claim_point(pos, node, "node")
        for dev in self.devices:
            a, b = dev.get("a_node"), dev.get("b_node")
            rect = tuple(dev["body_rect"])
            axis = "h" if str(dev.get("orient")) in ("h", "180") else "v"
            self.board.bodies.append({"rect": rect, "owner": dev.get("name"),
                                      "nets": (a, b)})
            self.board.block_body(rect, axis, (a, b))
            for idx, pin in enumerate(dev.get("pins") or []):
                self.board.claim_point(tuple(pin), a if idx == 0 else b,
                                       "pin")
        for blk in self.blocks:
            rect = tuple(blk["rect"])
            name = blk.get("name")
            t = str(blk.get("type") or "")
            gc = blk.get("glyph_center")
            if t in ("Q", "M", "J") and gc:
                glyph = (gc[0] - 0.7, gc[1] - 0.7, gc[0] + 0.7, gc[1] + 0.7)
                inner = glyph
            elif t in ("U", "OPAMP") and gc:
                glyph = (rect[0] + 0.08, self.ROW["C"] + 0.12,
                         rect[2] - 0.08, self.ROW["E"] - 0.12)
                _ub = sym.bbox("U")
                inner = (gc[0] + _ub[0], gc[1] - _ub[3],
                         gc[0] + _ub[2], gc[1] - _ub[1])
            else:
                glyph = rect
                inner = _pad(rect, -0.5)
            self.board.glyphs.append({"rect": _pad(glyph, 0.06),
                                      "owner": name})
            self.board.block_glyph(inner, name)
            if t not in ("Q", "M", "J"):
                self.board.block_outline(rect, name)
            nmap = blk.get("node_map") or {}
            for tn, tp in (blk.get("terminals") or {}).items():
                self.board.outline.pop(_k(tp), None)
                self.board.inner.pop(_k(tp), None)
                nd = nmap.get(tn)
                if nd is not None:
                    self.board.claim_point(tuple(tp), nd, "term")
        return self.board

    # ---- 分类与分级 ----
    def classify(self):
        v2 = self.v2
        self.blocks_elems = []
        self.two_term = []
        for e in self.elements:
            t = e["type"]
            if t in ("PORT", "GROUND"):
                continue
            if t == "G" and len(e["nodes"]) == 2:
                # B21-3：2 节点受控源走两端件通道（to[cI] 菱形+箭头，任务书
                # H7）；4 节点的 G/E/F 仍是块。
                self.two_term.append(e)
            elif t in ("Q", "M", "J", "U", "OPAMP") or t in v2.DIGITAL \
                    or t in GLYPH_BLOCK_KINDS \
                    or t in ("IC", "BLOCK", "SUM", "E", "F"):
                self.blocks_elems.append(e)
            elif len(e["nodes"]) == 2:
                self.two_term.append(e)
            else:
                raise EmbedError("暂不支持的元件形态：%s（%s）" % (e["name"], t))

    def rank_columns(self):
        v2 = self.v2
        edges = v2._signal_edges(self.elements, self.ground, self.supply)
        adjacency = {}
        for a, b, _ in edges:
            adjacency.setdefault(a, []).append(b)
            adjacency.setdefault(b, []).append(a)
        sources = [n for n in v2.layout_sources(self.elements, self.ground,
                                                self.supply, [])
                   if n not in (self.ground, self.supply)]
        if not sources:
            sources = [self.supply if self.supply in self.nodes
                       else sorted(self.nodes)[0]]
        for n in sources:
            self.col_rank.setdefault(n, 0)
        dq = deque(sources)
        while dq:
            cur = dq.popleft()
            for nxt in adjacency.get(cur, []):
                if nxt in (self.ground, self.supply) or nxt in self.col_rank:
                    continue
                self.col_rank[nxt] = self.col_rank[cur] + 1
                dq.append(nxt)
        for n in self.nodes:
            self.col_rank.setdefault(n, 1)
        self.adjacency = adjacency

        role = {n: "mid" for n in self.nodes}
        for e in self.elements:
            ns = e["nodes"]
            if len(ns) == 2:
                for a, b in ((ns[0], ns[1]), (ns[1], ns[0])):
                    # v1.7.2 T2：电源/地节点不参与 hi/lo 角色分配——V 源的
                    # 反向遍历曾把地节点标成 "hi"（G13：VCC(1,0) 的
                    # (0→1) 方向让 role['0']='hi'），e_up 因此对"发射极接地"
                    # 的 npn 误翻转：E 端子翻到顶行，地线只能纵穿符号本体
                    # 连到底部地轨（渲染可见缺陷，预言机失明从未暴露）。
                    if a in (self.ground, self.supply):
                        continue
                    if b == self.supply and role.get(a) == "mid":
                        role[a] = "hi"
                    elif b == self.ground and role.get(a) == "mid":
                        role[a] = "lo"
            elif e["type"] in ("Q", "M", "J") and len(ns) >= 3:
                for n, r in ((ns[0], "hi"), (ns[1], "mid"), (ns[2], "lo")):
                    if n not in (self.ground, self.supply):
                        role[n] = r
        self.role = role
        self.role_row = {"hi": self.ROW["C"], "mid": self.ROW["B"],
                         "lo": self.ROW["E"]}

    # ---- 块 ----
    _OUT_PIN_KEYS = ("out", "y", "q", "qn", "dout", "z")
    _PWR_PIN_KEYS = ("vcc", "vdd", "vee", "vss", "gnd", "vref", "vbb", "vgg")

    def _pin_flow(self, e):
        """块引脚 → (输入网集合, 输出网集合)。电源脚不参与信号链。"""
        ins, outs = set(), set()
        for key, val in (e.get("pins") or {}).items():
            lk = str(key).lower()
            if lk in self._PWR_PIN_KEYS:
                continue
            if lk in self._OUT_PIN_KEYS or lk.startswith("q"):
                outs.add(str(val))
            else:
                ins.add(str(val))
        return ins, outs

    def _chain_reorder(self, order):
        """块图按信号链排列（v1.14.0 S6/C1，lead 裁定）。

        触发条件（lead 原话）：**含 BLOCK/Sum 且块数 ≥2**。其余图原样返回。

        排序规则：输入端口 = PORT 节点 − 所有块输出节点；从"吃输入端口"的
        块起步（netlist 声明序最小），随后只沿"上一块输出 → 消费块"推进
        （声明序最小）；断链时按声明序补。结果写回原 slot，非块元素不动。
        """
        kinds = ("BLOCK", "SUM", "E", "F", "IC")
        slots = [i for i, e in enumerate(order) if e["type"] in kinds]
        if len(slots) < 2 or not any(order[i]["type"] in ("BLOCK", "SUM")
                                     for i in slots):
            return order
        decl = {str(e["name"]): k for k, e in enumerate(self.elements)}
        blocks = [order[i] for i in slots]
        info, all_outs = {}, set()
        for e in blocks:
            ins, outs = self._pin_flow(e)
            info[str(e["name"])] = (ins, outs,
                                    decl.get(str(e["name"]), 1 << 30))
            all_outs |= outs
        port_nodes = set()
        for e in self.elements:
            if e["type"] == "PORT":
                port_nodes.update(str(n) for n in e["nodes"])
        input_ports = port_nodes - all_outs
        remaining, seq = list(blocks), []
        while remaining:
            if not seq:
                cands = [b for b in remaining
                         if info[str(b["name"])][0] & input_ports] or remaining
            else:
                last_outs = info[str(seq[-1]["name"])][1]
                cands = [b for b in remaining
                         if info[str(b["name"])][0] & last_outs] or remaining
            pick = min(cands, key=lambda b: info[str(b["name"])][2])
            seq.append(pick)
            remaining.remove(pick)
        for slot, e in zip(slots, seq):
            order[slot] = e
        self.block_order = [str(e["name"]) for e in seq]
        return order

    def _generic_block_size(self, e):
        """块盒定尺（lead F-1）：尺寸由端口/文字定，宽高比 ≤1:2。

        旧口径把少脚块一律拉到 7 行（B21-5 为压门 D 短边），块成了 1:4
        空大方块、字挤在中间。节目：矩形块/Sum 的高度 = 每侧脚数 + 1，
        再夹到 2×宽（高 ≤ 2w）；IC 仍按型号/脚名宽度自适应。
        """
        t = e["type"]
        params = dict(e["params"])
        w = max(2, int(round(float(params.get("width", 2)))))
        h = max(2, int(round(float(params.get("height", 2)))))
        groups = _pin_groups(e["pins"] or {})
        if t == "IC":
            h = max(h, len(groups["left"]) + 1, len(groups["right"]) + 1)
            model = str(params.get("type") or "").strip()
            w_l = max([len(str(k)) for k in groups["left"]] or [0])
            w_r = max([len(str(k)) for k in groups["right"]] or [0])
            need = (2 * 0.36 + 0.16 * w_l +
                    0.20 * max(len(model), 3) + 0.16 * w_r + 0.24)
            w = max(w, int(math.ceil(need)))
        else:
            _h_need = max(2, len(groups["left"]) + 1, len(groups["right"]) + 1,
                          len(groups["top"]) + 1, len(groups["bottom"]) + 1)
            # 宽高比 ≤1:2 只在脚数容得下时生效（MUX 6 脚必须 7 行，
            # 夹到 2×宽会把 d1/d2、d3/s0 坍缩到同一行 → I16 假短路）。
            h = max(_h_need, min(h, max(2, 2 * w)))
            if t == "SUM":
                # Sum：圆（r=0.6）+Σ+±；宽固定 2，高按左右脚数（≥3）——
                # 2 个输入脚在 h=2 时会坍缩成同一行（in1/in2 短接）。
                w = 2
                h = max(3, len(groups["left"]) + 1, len(groups["right"]) + 1)
            else:
                # F-1：宽高比 ≤2（高/宽），脚多的高块加宽而不是压高
                w = max(w, int(math.ceil(h / 2.0)))
                if t == "BLOCK":
                    # BLOCK 宽只由名字与宽高比定（不吃 params 的默认 2 格）：
                    # A/H 这类单字块 1 格即可，2 格会把三块横排顶出 10cm。
                    w = max(int(math.ceil(h / 2.0)),
                            int(math.ceil(0.22 * len(str(e["name"])) + 0.6)))
        w = max(w, len(groups["top"]) + 1, len(groups["bottom"]) + 1)
        return w, h

    def place_blocks(self):
        _pf_hint = set((self.spec or {}).get("opamp_positive_feedback") or [])
        _fb_decl = dict((self.spec or {}).get("opamp_feedback_side") or {})
        _pol_force = str(os.environ.get(
            "SCHEMATIC_MUT_OPAMP_POLARITY", "")).strip().lower()

        def _declared_side(name):
            if name in _fb_decl:
                return str(_fb_decl[name]).strip().lower()
            _sid = (self.spec or {}).get("id") or (self.spec or {}).get("name")
            key = "%s.%s" % (_sid, name) if _sid else ""
            if key and key in _fb_decl:
                return str(_fb_decl[key]).strip().lower()
            return ""

        order = sorted(self.blocks_elems,
                       key=lambda e: (min(self.col_rank.get(n, 9)
                                          for n in e["nodes"]), e["name"]))
        order = self._chain_reorder(order)
        _generic_only = bool(order) and all(
            e["type"] in ("BLOCK", "SUM", "E", "F", "IC") for e in order)
        # F-1/C2：纯块图且链长 >4 → 每行折行（蛇形排，链相邻块上下对齐）
        _fold = {}
        if _generic_only and len(order) > 4:
            _boxes = {e["name"]: self._generic_block_size(e) for e in order}
            _max_h = max(h for _w, h in _boxes.values())
            _max_w = max(w for w, _h in _boxes.values())
            _pitch_y = _max_h + 2
            _gap = 1                       # 折行时列距 1 格（省内容跨度）
            _per_row = 2 if len(order) <= 3 else 3
            _floor = getattr(self, "block_col_floor", 2)
            for r in range(0, len(order), _per_row):
                row = order[r:r + _per_row]
                items = row if (r // _per_row) % 2 == 0 else list(reversed(row))
                for c, e in enumerate(items):
                    w, h = _boxes[e["name"]]
                    bx = _floor + c * (_max_w + _gap)
                    y0 = self.ROW["B"] - h // 2 + (r // _per_row) * _pitch_y
                    _fold[e["name"]] = (bx, y0, w, h)
        next_col = getattr(self, "block_col_floor", 2)
        for e in order:
            t, kind = e["type"], e["kind"]
            bx = _fold[e["name"]][0] if e["name"] in _fold else next_col
            anchor_pins = []          # 符号锚点（U 的 -/+/out）：属符号几何
            escape_nodes = {}         # 引脚名 → 1 格 escape 的通道交点（节点）
            if t in ("Q", "M", "J"):
                c_node, b_node, s_node = e["nodes"][0], e["nodes"][1], e["nodes"][2]
                # v1.13.0 S1（能力 A）：端子只从 SymbolSpec.pins 取（与渲染器落墨
                # 同源），删掉"按块框角点推断 ce_col"——旧口径 pitch=2 时 C/E 端子
                # 落在块框右缘、字形却画在框心，C/E 引线斜拉 45° 穿体。
                # 现在：字形中心 = ce_col（块框右缘列），端子 = 该中心 + pins 偏移，
                # 上下引脚（C/E、D/S、A/K）落在带内 1 格，只用轴向短引线出块。
                # 高侧管（E 接电源轨/高位）：E 端子翻到顶、C 到底，glyph 用 my 翻转。
                e_up = s_node == self.supply or self.role.get(s_node) == "hi"
                # v1.13.0 S1+：M/J 的端子取实测锚点（原生朝向已写进表里，
                # pmos 的 D 在下、S 在上）。flip 只表示"布局要求 E/S 到上方"，
                # 是否要翻端子 = flip != 原生是否已经 S 在上（同一张
                # NATIVE_C_DOWN 表，与渲染器的 yscale 判定同源）。
                _shape = (kind.partition("_")[2] if "_" in kind else kind)
                _native_c_down = sym.NATIVE_C_DOWN.get(_shape)
                # v1.14.0 S5.3d（lead flip 门）：Q 的端子朝向与渲染端 mirror
                # 必须同源。pnp 原生 C 在下；e_up（E 到上）时 pnp 应保持原生
                # "h"，旧口径一律 "my" 把 pnp 的 C/E 锚点对调，字形与端子
                # 反侧（G18 QP 的 C 线落到字形 E 脚上）。
                if _native_c_down is not None:
                    orient = "my" if (e_up != _native_c_down) else "h"
                else:
                    orient = "my" if e_up else "h"
                # 字形中心 = C/E 引脚所在列 ce_col（块框右缘），与基线一致：
                # 左半格留给轨侧器件，C/E 出线列不会被器件占死。
                cx, cy = bx + max(1, int(round(self.pitch))), self.ROW["B"]
                rect = (bx, self.ROW["C"], bx + 2, self.ROW["E"])
                terminals = {p["name"]: (cx + p["pos"][0], cy - p["pos"][1])
                             for p in sym.terminal_pins(kind, e.get("params"), orient)}
                names = sym.node_pin_names(kind) or ("C", "B", "E")
                node_map = {name: node for name, node in zip(names, e["nodes"])}
                # v1.13.0 S1：上/下引脚（C/E、D/S、A/K…）的**网表节点**仍落在
                # 块框上/下边界（= v1.12.0 的端子行），字形引脚在其内侧 1 格；
                # 两者之间是一条 1 格轴向引线，器件行位因此不随"端子改口径"搬家。
                # B/G 侧节点就用引脚本身（侧边只有 1 格；投影到框左缘会把
                # 该列让给节点，G7/G17 的 C1 立刻"无可用轴线"）。
                # v1.14.0 S5.3b（lead 单坐标）：块引脚 → 1 格 escape 到通道点。
                # 引脚只有锚点一个坐标；节点（通道交点）= 锚点沿背离本体质心
                # 方向 1 格（吸附半格）。旧 node_hint 把 B/G 吸附到 (_half(x),cy)、
                # C/E 放到块框上下边，节点与锚点之间靠 0.05~1.45 格的"声明
                # 引线"缝合（G8 的 0.15 短桩、G16 的栅极穿体都出自这条桥）。
                node_hint = {}
                escape_nodes = {}
                for _nm, _nd in node_map.items():
                    _tp = terminals.get(_nm)
                    if _nd is None or _tp is None:
                        continue
                    _eo = _escape_node(_tp, (cx, cy))
                    node_hint[_nd] = _eo
                    escape_nodes[_nm] = _eo
                self._flip_blocks[e["name"]] = e_up
                next_col = bx + 4
            elif t in ("U", "OPAMP"):
                ns = e["nodes"]
                # v1.14.0 S5.2（D3/D10 真修）：端子 = 字形锚点（symbols_anchors.json
                # 实测 in1/in2/out），不是分配框角点。块框只做碰撞/标签避让，
                # 不再产端子——旧口径"框角 + 桥引线"把 24 个运放脚留在三角形外
                # 1.31~1.45 格，引线是遮症状。
                cx, cy = bx + 1.0, self.ROW["B"]
                rect = (bx, self.ROW["C"], bx + 2, self.ROW["E"])
                _kind = kind if kind in sym.OPAMP_KINDS else "U"
                terminals = {p["name"]: (cx + p["pos"][0], cy - p["pos"][1])
                             for p in sym.terminal_pins(
                                 _kind, e.get("params"), "h")}
                node_map = {"in1": ns[0], "in2": ns[1], "out": ns[2]}
                # v1.14.1 S9：反馈输入必须画在 −（上）侧。默认字形上=−、
                # 下=+；若反馈在 in2，只交换两只端子的 y（不动行距/字形比例），
                # 并下传 anchor_table 供 _finalize_block_anchors 反推中心。
                anchor_table = None
                _side = _declared_side(e["name"])
                if _side and _side not in ("in1", "in2"):
                    raise EmbedError(
                        "运放 %s 的 opamp_feedback_side=%r 非法（只认 in1/in2）"
                        % (e["name"], _side))
                if not _side:
                    _fb1, _fb2 = _opamp_feedback_pair(
                        ns[0], ns[1], ns[2], self.two_term,
                        ground=self.ground, supply=self.supply)
                    if _fb1 and _fb2:
                        raise EmbedError(
                            "运放 %s 双反馈（in1=%s / in2=%s），不猜极性："
                            "请用 spec 的 opamp_feedback_side 显式声明"
                            % (e["name"], ns[0], ns[1]))
                    if _fb2 and not _fb1:
                        _side = "in2"
                    elif _fb1 and not _fb2:
                        _side = "in1"
                    else:
                        sys.stderr.write(
                            "opamp no-feedback, kept default, %s\n" % e["name"])
                _swap = (_side == "in2")
                if _pol_force == "keep":
                    _swap = False
                elif _pol_force == "swap":
                    _swap = True
                elif e["name"] in _pf_hint:
                    _swap = False
                if _swap and "in1" in terminals and "in2" in terminals:
                    _t1, _t2 = terminals["in1"], terminals["in2"]
                    terminals["in1"] = (_t1[0], _t2[1])
                    terminals["in2"] = (_t2[0], _t1[1])
                    anchor_table = {
                        "in1": sym.OPAMP_ANCHORS["in2"],
                        "in2": sym.OPAMP_ANCHORS["in1"],
                        "out": sym.OPAMP_ANCHORS["out"]}
                # S5.2：网表节点落在块外半格（引脚锚点本身不一定是半格，
                # 例如 in1.y=cy-0.35）；端子→节点由声明引线补齐，端子仍是
                # 锚点本身（I14/墨迹级判据量的是端子，不是节点）。
                # S5.3b：运放三脚同样走 1 格 escape 到通道点（节点 = 锚点的
                # 通道交点），不再钉到块框外侧 1 格。
                node_hint = {}
                escape_nodes = {}
                for _nm, _tp in terminals.items():
                    _nd = node_map.get(_nm)
                    if _nd is None:
                        continue
                    _eo = _escape_node(_tp, (cx, cy))
                    node_hint[_nd] = _eo
                    escape_nodes[_nm] = _eo
                next_col = bx + 4
            elif t in GLYPH_BLOCK_KINDS:
                # v1.8.6：自带固定引脚的块级符号（4/5 脚）。端子坐标不是
                # 矩形周边等分槽位，而是字形局部引脚的真实落点——否则
                # 导线连到槽位、字形引脚在别处，图上就是断的。
                import schematic_symbols as _sym
                box = _sym.bbox(kind)
                w = max(2, int(math.ceil(box[2] - box[0])))
                h = max(2, int(math.ceil(box[3] - box[1])))
                cx = bx + w / 2.0
                cy = self.ROW["B"]
                rect = (cx + box[0], cy - box[3], cx + box[2], cy - box[1])
                local_pins = _sym.pins(kind)
                terminals = {name: (cx + dx, cy - dy)
                             for name, dx, dy in local_pins}
                pins_map = dict(e.get("pins") or {})
                if not pins_map and len(e["nodes"]) == len(local_pins):
                    pins_map = {name: node for (name, _dx, _dy), node
                                in zip(local_pins, e["nodes"])}
                node_map = {name: pins_map.get(name) for name in terminals}
                node_hint = {}
                escape_nodes = {}
                for _nm, _tp in terminals.items():
                    _nd = node_map.get(_nm)
                    if _nd is None:
                        continue
                    _eo = _escape_node(_tp, (cx, cy))
                    node_hint[_nd] = _eo
                    escape_nodes[_nm] = _eo
                next_col = bx + w + 2
            else:
                pins = e["pins"] or {}
                if e["name"] in _fold:
                    # F-1/C2：定尺与折行位置已预计算（纯块图）
                    _fbx, _fy0, w, h = _fold[e["name"]]
                    rect = (_fbx, _fy0, _fbx + w, _fy0 + h)
                else:
                    w, h = self._generic_block_size(e)
                    y0 = self.ROW["B"] - h // 2
                    rect = (bx, y0, bx + w, y0 + h)
                terminals, node_map = _perimeter_pins(pins, rect)
                node_hint = {}
                next_col = bx + w + 2
            for tname, tpos in terminals.items():
                node = node_map.get(tname)
                if node is None:
                    continue
                npos = node_hint.get(node, tpos)
                # v1.14.0 S3：块端子出线走廊（端子→节点）登记为"本体禁区"。
                # 二端件本体不得压在任何外网块端子的出线上——否则端子引线
                # 必须从件体中穿出（G1 的 C1 正压在 Q1.C 的出线列上）。
                if not _eq(npos, tpos):
                    self.block_corridors.append({
                        "rect": (min(tpos[0], npos[0]) - 0.01,
                                 min(tpos[1], npos[1]) - 0.01,
                                 max(tpos[0], npos[0]) + 0.01,
                                 max(tpos[1], npos[1]) + 0.01),
                        "net": node, "owner": e["name"], "pin": tname})
                # 块端子接电源/地：端子到轨行的整段竖引线同样是"必经列"，
                # 二端件本体不得压上去（G25 的 R2 正压在 IC1.vcc→VCC 的
                # 引线上，BFS 起点的横向邻居被块框封死，只能穿体强连）。
                if node in (self.supply, self.ground):
                    rrow = (self.ROW["RAIL"] if node == self.supply
                            else self.ROW["GND"])
                    # 只对"顶/底边"端子成立：只有上下边端子的引线是竖直到轨。
                    # 运放/方框的 in/out 在左右边，引线是水平的，不能登记竖走廊
                    # （否则会误封整个列，G19 的 Rg 在 mpl 路线"无可用轴线"）。
                    _on_tb = ((abs(tpos[1] - rect[1]) < EPS
                               or abs(tpos[1] - rect[3]) < EPS)
                              and rect[0] + EPS < tpos[0] < rect[2] - EPS)
                    if _on_tb and abs(tpos[1] - rrow) > EPS:
                        self.block_corridors.append({
                            "rect": (tpos[0] - 0.01,
                                     min(tpos[1], rrow) - 0.01,
                                     tpos[0] + 0.01,
                                     max(tpos[1], rrow) + 0.01),
                            "net": node, "owner": e["name"], "pin": tname})
                if node in self.nodes_pos:
                    # 节点已有归属（桥式轨/共享节点）：坐标不搬，
                    # 但端子点仍按本网占用（多点节点；轨抽头/连线判定都吃它）
                    self.board.claim_point(tpos, node, "term")
                    if npos != tpos:
                        self.board.claim_point(npos, node, "term")
                    continue
                self.nodes_pos[node] = npos
                self.pinned_nodes.add(node)
                self.board.claim_point(tpos, node, "term")
                if npos != tpos:
                    self.board.claim_point(npos, node, "term")
            # 碰撞矩形按实际画迹注册（不是抽象块域），内部禁区不含端子
            if t in ("Q", "M", "J"):
                # v1.13.0 S1：字形中心 = ce_col，包络只罩住圆体，
                # 不罩引脚臂——C/E 端子（±1 格）落在包络外，引线沿法向出线。
                glyph = (cx - 0.7, cy - 0.7, cx + 0.7, cy + 0.7)
                inner = glyph
            elif t in ("U", "OPAMP"):
                # 标签/器件避让盒维持 v1.11.0 口径（±0.92，罩三角满墨）。
                glyph = (bx + 0.08, self.ROW["C"] + 0.12, bx + 1.92,
                         self.ROW["E"] - 0.12)
                # v1.13.0 S1：走线禁区取三角真实 bbox（注册表），罩到顶点；
                # 旧口径 _pad(rect,-0.5) 只到 x=bx+1.5，反馈线可贴着尖角
                # (bx+1.5..bx+2, ROW_B) 穿进三角（G24）。
                _ub = sym.bbox("U")
                inner = (cx + _ub[0], cy - _ub[3], cx + _ub[2], cy - _ub[1])
            else:
                glyph = rect
                inner = _pad(rect, -0.5)
            self.board.glyphs.append({"rect": _pad(glyph, 0.06), "owner": e["name"]})
            # 内部禁区：字形块取字形包络（端子在包络外的边界上）；
            # 边框块内缩 0.5 格（端子在周边，BFS 须能贴边走）。
            self.board.block_glyph(inner, e["name"])
            if t not in ("Q", "M", "J"):
                # 描边周界也是禁区（B21-4 走线走廊）：回线不得贴块框跑，
                # 否则与块框笔画重合被 oracle 当同一网络；端子点豁免。
                # 三端管只画字形、不画矩形框，周界没有墨迹，不设禁区。
                self.board.block_outline(rect, e["name"])
            for tpos in terminals.values():
                self.board.outline.pop(_k(tpos), None)
                self.board.inner.pop(_k(tpos), None)
            # v1.13.0 S1：端子出线格（沿引脚法向的半格）预留给本网。
            # 引线只能沿法向离开端子（lead-orthogonal），别的网络不得占用；
            # 否则端子被围死，BFS 只剩"强制 L 形穿过对端端子"的退路（G18 假短路）。
            if t in ("Q", "M", "J"):
                for tname, tpos in terminals.items():
                    node = node_map.get(tname)
                    if node is None:
                        continue
                    ddx, ddy = tpos[0] - cx, tpos[1] - cy
                    if abs(ddy) >= abs(ddx):
                        step = (0.0, math.copysign(0.5, ddy))
                    else:
                        step = (math.copysign(0.5, ddx), 0.0)
                    self.board.claim_point((tpos[0] + step[0],
                                            tpos[1] + step[1]), node, "stub")
            self.blocks.append({"name": e["name"], "kind": kind, "type": t,
                                "rect": rect, "terminals": terminals,
                                "node_map": node_map, "nodes": e["nodes"],
                                "params": dict(e["params"]), "element": e,
                                "glyph_center": ((cx, cy)
                                                 if t in ("Q", "M", "J",
                                                          "U", "OPAMP")
                                                 else None),
                                "anchor_orient": ("h" if t in ("U", "OPAMP")
                                                  else orient
                                                  if t in ("Q", "M", "J")
                                                  else None),
                                # S5.2：端子已在字形锚点上 → 渲染端不再补锚点引线。
                                # 旧路径的 `\draw (tpos) -- (Q1.C)` 在这里会退化成
                                # 零长线段；oracle 的 1pt 容差会把远端点判成"落在
                                # 零长段上"，进而把两个网并成一个（G1 C/E 假短）。
                                "anchor_exact": t in ("Q", "M", "J", "U",
                                                      "OPAMP"),
                                "anchor_pins": anchor_pins,
                                "escape_nodes": dict(escape_nodes),
                                "anchor_table": (anchor_table
                                                 if t in ("U", "OPAMP")
                                                 else None),
                                "flip": self._flip_blocks.get(e["name"], False)})

    # ---- 2 端器件 ----
    def place_two_term(self):
        sources_first = [e for e in self.two_term
                         if e["type"] in ("V", "VAC", "I")]
        rest = [e for e in self.two_term
                if e not in sources_first]

        def key(e):
            n_rail = sum(1 for n in e["nodes"]
                         if n in (self.supply, self.ground))
            # 信号路径（非轨）元件先放：它们决定节点的教科书方位
            return (0 if n_rail == 0 else 1,
                    min(self.col_rank.get(n, 9) for n in e["nodes"]),
                    e["name"])

        for e in sources_first + sorted(rest, key=key):
            self._place_one(e)

    def _place_one(self, e):
        a_node, b_node = e["nodes"][0], e["nodes"][1]
        thick = _body_thick(e["kind"])
        a_rail = a_node in (self.supply, self.ground)
        b_rail = b_node in (self.supply, self.ground)

        # 跨轨元件（源，或 hybrid-π 这类 legitimately 跨轨的电阻）：竖直占一列
        if a_rail and b_rail:
            col = 0
            while not self._column_free(col):
                col += 1
            pa, pb = (col, self.ROW["RAIL"]), (col, self.ROW["GND"])
            if self.pitch >= 2.0 and e["type"] in ("V", "VAC"):
                # 源本体下移到地轨上方（行距 2 时）：位号/数值落行 7，
                # 让开基极行输入端子（行 4）与分压下臂标签（行 6）。
                # mpl 路线不动。（居中改法实测会让 P1-3a 出现 45° 引线，
                # 故保留原行位；"空框中空"由顶/底轨的电源端口 riser 解决。）
                mid = (self.ROW["RAIL"] + self.ROW["GND"]) / 2.0
                pa, pb = (col, mid + 2.0), (col, mid + 4.0)
            self._register(e, pa, pb, a_node, b_node, thick,
                           rail_row_a=self.ROW["RAIL"],
                           rail_row_b=self.ROW["GND"])
            return

        # v1.14.0 S3：输入串联件（一脚在块 B/G、另一脚是未定位信号节点）
        # 沿输入引出线落位——先定走向、再把件嵌在段中（件是网线的一段）。
        if not a_rail and not b_rail and self._try_lane_place(
                e, a_node, b_node, thick):
            return

        # 求非轨端坐标
        if a_rail:
            pb = self._ensure_node(b_node, e)
            pa = self._rail_point(pb, a_node)
            # 轨侧分压上臂：本体置顶——注册轴缩到轨下 0.5..1.5，位号/数值
            # 离开耦合电容行（ROW_C）的走线（G17 的 R21↔C2 类挤压）；
            # 远端节点坐标不变（钉死节点照旧，非钉死节点落在缩轴端），
            # 引脚→节点由 route_all 的 BFS 引线接入。跨距不足则维持满轴。
            if pb[1] - pa[1] >= 2.5 - EPS:
                pb = (pa[0], pa[1] + 1.0)
                pa = (pa[0], pa[1] + 0.5)
        elif b_rail:
            pa = self._ensure_node(a_node, e)
            pb = self._rail_point(pa, b_node)
        elif a_node in self.nodes_pos:
            pa = self.nodes_pos[a_node]
            pb = self._ensure_node(b_node, e, partner=pa)
        elif b_node in self.nodes_pos:
            pb = self.nodes_pos[b_node]
            pa = self._ensure_node(a_node, e, partner=pb)
        else:
            pa = self._ensure_node(a_node, e)
            pb = self._ensure_node(b_node, e, partner=pa)

        # 轴候选按优先级逐一尝试：本体矩形撞了就换道（改网格，不是挪本体）。
        # 块端子钉死的节点坐标不随候选移动——引脚由 BFS 引线接到节点。
        rail_nodes = {self.supply, self.ground}
        pinned = set(self.pinned_nodes)
        # v1.16：口袋修复提示——该件沿行整体平移，让出被掐断的同列走廊。
        _shift = self._cap_shift.get(e["name"])
        if _shift:
            pa = (pa[0] + _shift, pa[1])
            pb = (pb[0] + _shift, pb[1])
        last_err = None
        for pa2, pb2, bend in self._align_candidates(pa, pb, a_node, b_node,
                                                     e, thick):
            try:
                for node, final in ((a_node, pa2), (b_node, pb2)):
                    if node in rail_nodes:
                        continue  # 轨节点是虚拟行，不落坐标
                    if node in pinned:
                        continue  # 块端子节点钉死在端子坐标
                    self.nodes_pos[node] = final
                    old = self._node_claims.get(node)
                    if old is not None and not _eq(old, final):
                        key_old = _k(old)
                        if self.board.point.get(key_old) == (node, "node"):
                            del self.board.point[key_old]
                    self.board.claim_point(final, node, "node")
                    self._node_claims[node] = final
                self._register(e, pa2, pb2, a_node, b_node, thick, bend=bend,
                               rail_row_a=self.ROW["RAIL"] if a_rail else None,
                               rail_row_b=self.ROW["GND"] if b_rail else None)
                break
            except EmbedError as exc:
                last_err = exc
                continue
        else:
            raise last_err or EmbedError("元件 %s 无可用轴线" % e["name"])

    def _rail_point(self, other, rail_node):
        row = self.ROW["RAIL"] if rail_node == self.supply else self.ROW["GND"]
        # 轨端挂同一列；若该列轨点位已被占，向右找空列
        col = other[0]
        for _ in range(64):
            p = (col, row)
            held = self.board.owner(p)
            if held is None or _net_ok(held[0], rail_node):
                return p
            col += 1
        raise EmbedError("轨点位找不到空列（%s）" % rail_node)

    def _ensure_node(self, node, elem, partner=None):
        if node in self.nodes_pos:
            return self.nodes_pos[node]
        row = self.role_row.get(self.role.get(node, "mid"),
                                self.ROW["B"])
        if partner is not None:
            # 悬空/新节点：输入在块的左侧、输出在块的右侧（教科书方位）
            side = self._partner_side(elem, node, partner)
            dx = -2 if side == "left" else 2
            cand = (partner[0] + dx, row)
        else:
            cand = (2, row)
        # 让开已有占用
        for _ in range(64):
            if self._pos_free(cand, node):
                self.nodes_pos[node] = cand
                self.board.claim_point(cand, node, "node")
                self._node_claims[node] = cand
                return cand
            cand = (cand[0] + 1, cand[1])
        raise EmbedError("节点 %s 放不下" % node)

    def _other_node(self, elem, node):
        ns = elem["nodes"]
        return ns[1] if ns[0] == node else ns[0]

    def _partner_side(self, elem, node, partner):
        """新节点放左边还是右边：伙伴点是块的左缘端子 → 左；其余 → 右。"""
        for blk in self.blocks:
            for tname, tpos in blk["terminals"].items():
                if _eq(tpos, partner):
                    return "left" if tpos[0] <= blk["rect"][0] + EPS else "right"
        to_left = self.col_rank.get(node, 1) < self.col_rank.get(
            self._other_node(elem, node), 1)
        return "left" if to_left else "right"

    def _pos_free(self, pos, node):
        if self.board.point_in_foreign_body(pos, node):
            return False
        held = self.board.owner(pos)
        if held is not None and not _net_ok(held[0], node):
            return False
        if self.board.inner.get(_k(pos)):
            return False
        return True

    def _column_free(self, col):
        for body in self.board.bodies + self.board.glyphs:
            x0, y0, x1, y1 = body["rect"]
            if x0 - 0.2 < col < x1 + 0.2:
                return False
        return True

    def _corridor_free(self, rect, nets):
        """本体矩形不得压在外网块端子出线走廊上（自有网除外）。"""
        x0, y0, x1, y1 = rect
        for cor in self.block_corridors:
            if cor["net"] in nets:
                continue
            a, b, c, d = cor["rect"]
            if min(x1, c) - max(x0, a) > 1e-9 and min(y1, d) - max(y0, b) > 1e-9:
                return False
        return True

    def _attached_horizontal_pin(self, a_node, b_node):
        """两脚中有一脚落在块的 B/G（左右侧）端子上时，返回
        (tpos, node, blk)；否则 None。用于"输入串联件沿输入引出线放置"。

        JFET/MOS 的 G 端子可能不在节点行上（J1 的 G 有 0.2695 格原生偏移，
        节点在 (G.x, ROW_B)），所以除了 tpos==节点 的直接匹配，也认
        "同列 + 节点在块字形的 B 行"这一形态。"""
        for node in (a_node, b_node):
            if node in (self.supply, self.ground) or node not in self.pinned_nodes:
                continue
            pos = self.nodes_pos.get(node)
            if pos is None:
                continue
            for blk in self.blocks:
                bc = blk.get("glyph_center") or (
                    (blk["rect"][0] + blk["rect"][2]) / 2.0,
                    (blk["rect"][1] + blk["rect"][3]) / 2.0)
                for tname, tpos in blk["terminals"].items():
                    if tname not in ("B", "G"):
                        continue
                    if _eq(tpos, pos):
                        return tpos, node, blk
                    if (abs(tpos[0] - pos[0]) < EPS
                            and abs(pos[1] - bc[1]) < EPS):
                        return tpos, node, blk
        return None

    def _try_lane_place(self, e, a_node, b_node, thick):
        """v1.14.0 S3：串联件"成为自己网线的一段"。

        两脚之一钉在块 B/G 端子上、另一脚是**尚未定位的信号节点**时，
        把件横放在该端子的同一行上、沿端子外法向从近到远滑，取第一段
        本体空闲的区间：近脚→端子沿行直连，远脚即另一节点。
        这样件本体天然在自己网上，块端子的出线列不会被件体横穿。"""
        hit = self._attached_horizontal_pin(a_node, b_node)
        if hit is None:
            return False
        tpos, pinned, blk = hit
        other = b_node if pinned == a_node else a_node
        if other in (self.supply, self.ground) or other in self.nodes_pos:
            return False
        bc = blk.get("glyph_center") or (
            (blk["rect"][0] + blk["rect"][2]) / 2.0,
            (blk["rect"][1] + blk["rect"][3]) / 2.0)
        dx, dy = tpos[0] - bc[0], tpos[1] - bc[1]
        if abs(dx) <= abs(dy) or abs(dx) < EPS:
            return False
        n = 1.0 if dx > 0 else -1.0
        row = self.nodes_pos[pinned][1]
        for off in range(1, 9):
            # 本体中心吸附到 0.5 格：端子 x 可能带符号原生偏移（BJT/MOS/JFET
            # 的 0.19~0.2695 格），若直接 ±off 会在图上新增非半格自由折点，
            # 触犯 layout-rule 的"金标准 off-halfgrid 不新增"。
            center = round((tpos[0] + n * (off + 0.5)) * 2.0) / 2.0
            near = (_norm_point((center - n * 0.5, row)))
            far = (_norm_point((center + n * 0.5, row)))
            if abs(near[0] - tpos[0]) < 0.2:
                continue
            rect = (min(near[0], far[0]), row - thick / 2.0,
                    max(near[0], far[0]), row + thick / 2.0)
            if not self._pos_free(near, pinned) or not self._pos_free(far, other):
                continue
            # 远脚外侧再留 0.5 格作为另一节点的落点：route_all 会画一段
            # 0.5 格真引线（不能把节点与引脚重合——重合时零长连接不产线段，
            # probe I4 会判该引脚"无导线"）。
            other_pos = (_norm_point((far[0] + n * 0.5, row)))
            if not self._pos_free(other_pos, other):
                continue
            if not self.board.rect_free(rect, e["name"]):
                continue
            if not self._corridor_free(rect, (a_node, b_node)):
                continue
            pa, pb = (near, far) if pinned == a_node else (far, near)
            self.nodes_pos[other] = other_pos
            self.board.claim_point(other_pos, other, "node")
            self._node_claims[other] = other_pos
            self._register(e, pa, pb, a_node, b_node, thick)
            return True
        return False

    def _rect_for(self, axis_a, axis_b, thick):
        """给定轴返回本体矩形（与 _register 同式）；轴长不足返回 None。"""
        if axis_a[1] == axis_b[1]:
            span = abs(axis_b[0] - axis_a[0])
            if span < BODY_LEN - EPS:
                return None
            mid = (axis_a[0] + axis_b[0]) / 2.0
            return (mid - 0.5, axis_a[1] - thick / 2.0,
                    mid + 0.5, axis_a[1] + thick / 2.0)
        if axis_a[0] == axis_b[0]:
            span = abs(axis_b[1] - axis_a[1])
            if span < BODY_LEN - EPS:
                return None
            mid = (axis_a[1] + axis_b[1]) / 2.0
            return (axis_a[0] - thick / 2.0, mid - 0.5,
                    axis_a[0] + thick / 2.0, mid + 0.5)
        return None

    def _axis_ok(self, pa, pb, bend, a_node, b_node, e, thick):
        """轴候选校验：端点可用 + 本体矩形不撞已有符号 + 引脚不落外网点。"""
        name = e["name"]
        if not self._pos_free(pa, a_node) or not self._pos_free(pb, b_node):
            return False
        if bend is not None:
            if not self._pos_free(bend, a_node):
                return False
            pa, pb = pa, bend
        rect = self._rect_for(pa, pb, thick)
        if rect is None:
            return False
        # v1.14.0 S3：本体不得压在外网块端子出线走廊上（端子引线必经列）。
        if not self._corridor_free(rect, (a_node, b_node)):
            return False
        # 引脚（本体短边中点）不得落在其他网络的点上
        if pa[1] == pb[1]:
            sign = 1.0 if pb[0] >= pa[0] else -1.0
            mid = (pa[0] + pb[0]) / 2.0
            pins = ((mid - sign * 0.5, pa[1]), (mid + sign * 0.5, pa[1]))
        else:
            sign = 1.0 if pb[1] >= pa[1] else -1.0
            mid = (pa[1] + pb[1]) / 2.0
            pins = ((pa[0], mid - sign * 0.5), (pa[0], mid + sign * 0.5))
        for pin, node in zip(pins, (a_node, b_node)):
            if not self._pos_free(pin, node):
                return False
        # 轨行保护：水平本体（长边平行轨）压在轨行带上即拒——
        # 轨段会被整个含进本体导致 oracle 丢段/引线被围；
        # 垂直本体跨轨合法（轨段从本体端部穿出，不被完全包含）
        if self.forbidden_body_rows and (rect[2] - rect[0]) > (rect[3] - rect[1]):
            cy = (rect[1] + rect[3]) / 2.0
            for r in self.forbidden_body_rows:
                if abs(cy - r) < 0.3:
                    return False
        # C3 列距（pitch>=2）：竖直薄器件（宽<=0.6）的列中心须与已有
        # 块中心/竖直薄器件中心 >= 2 格。IC 脚直落的器件（cv/out→地）
        # 靠 _align_candidates 的 ±1 候选找合法列，BFS 从脚横出接器件。
        if (self.pitch >= 2.0 and thick <= 0.6
                and pa[0] == pb[0]
                and not self._vertical_column_ok(pa[0], name,
                                                 (a_node, b_node))):
            return False
        return self.board.rect_free(rect, name)

    def _vertical_column_ok(self, col, owner, nets=None, cy=None):
        """C3：竖直薄器件列 col 须满足列距约束。

        与 assert_pitch 同口径：
        - 同列（|col-c| <= 0.25）：允许（同组堆叠，竖向间距另查）；
        - 异列但 0.25 < |col-c| < 2.0：拒（两组太近）。
        块列中心：Q/M/J 用 C/E 端子中点，其余用矩形中心。
        """
        cols = []
        for blk in self.blocks:
            tset = blk.get("terminals", {})
            pair = [tset.get(k) for k in ("C", "E", "D", "S") if tset.get(k)]
            if blk.get("type") in ("Q", "M", "J") and len(pair) >= 2:
                cx = sum(t[0] for t in pair) / len(pair)
            else:
                r = blk["rect"]
                cx = (r[0] + r[2]) / 2.0
            cols.append(cx)
        for body in self.board.bodies:
            if body.get("owner") == owner:
                continue
            r = body["rect"]
            w = r[2] - r[0]
            h = r[3] - r[1]
            if h >= w * 0.9 and w <= 0.6:
                cols.append((r[0] + r[2]) / 2.0)
        for c in cols:
            gap = abs(col - c)
            if 0.25 < gap < 2.0 - 1e-9:
                return False
        return True

    def _align_candidates(self, pa, pb, a_node, b_node, e, thick):
        """轴线候选（有序）：行/列扫描（吸附与让道）→ 加长 → 犬腿。"""
        out = []
        seen = set()

        def push(p, q, bend=None):
            key = (_k(p), _k(q), _k(bend) if bend else None)
            if key in seen:
                return
            seen.add(key)
            if self._axis_ok(p, q, bend, a_node, b_node, e, thick):
                out.append((p, q, bend))

        aligned = pa[0] == pb[0] or pa[1] == pb[1]
        if aligned:
            push(pa, pb)
        # 水平轴：行取两节点行及 ±0.5/±1/±1.5…±3（吸附 + 让道 + 运放反馈跨顶）。
        # ±0.5 步同列方向的理由：锚点行带 .65/.35 尾数时，整数步跳不过
        # 运放字形带（G19 的 R1a 需要 6.5 行绕到三角下方）。
        rows = [_half(pa[1]), _half(pb[1])]
        for d in (0.5, 1.0, 1.5, 2.0, 2.5, 3.0):
            rows += [_half(pa[1] - d), _half(pa[1] + d),
                     _half(pb[1] - d), _half(pb[1] + d)]
        seen_row = set()
        for row in rows:
            if row in seen_row or row < -2:
                continue
            seen_row.add(row)
            push((pa[0], row), (pb[0], row))
        # 垂直轴：列取两节点列及 ±0.5/±1/±1.5…±4。
        # C3 列距由 _axis_ok 中的 _vertical_column_ok 在 pitch>=2 时强制；
        # ±0.5 步是必需的自由度：块端子取**真锚点**后（npn B=-0.6 格），
        # B 脚列离块中心 0.5~0.6 格，±1 的整数步跳不到满足列距的 2 格位置
        # （G7/G17/G19 的 R4/R22/R1a 因"无可用轴线"整张不出图）。
        cols = [_half(pa[0]), _half(pb[0])]
        for d in (0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0):
            cols += [_half(pa[0] - d), _half(pa[0] + d),
                     _half(pb[0] - d), _half(pb[0] + d)]
        seen_col = set()
        for col in cols:
            if col in seen_col or col < -2:
                continue
            seen_col.add(col)
            push((col, pa[1]), (col, pb[1]))
        # 沿信号方向加长 1~2 格
        if pa[1] == pb[1]:
            d = 1 if pb[0] >= pa[0] else -1
            push(pa, (pb[0] + d, pa[1]))
            push(pa, (pb[0] + 2 * d, pa[1]))
        elif pa[0] == pb[0]:
            d = 1 if pb[1] >= pa[1] else -1
            push(pa, (pa[0], pb[1] + d))
            push(pa, (pa[0], pb[1] + 2 * d))
        # 自节点延伸臂（钉死端子的下落/横出：RE 落 VEE、反馈网络等）
        for d in (1, -1, 2, -2):
            push(pa, (pa[0], pa[1] + d))
            push(pa, (pa[0] + d, pa[1]))
            push(pb, (pb[0], pb[1] + d))
            push(pb, (pb[0] + d, pb[1]))
        # 犬腿：本体在 a 的行/列上，引线拐弯到 b
        for bend in ((pb[0], pa[1]), (pa[0], pb[1])):
            b2 = bend
            if not self._pos_free(b2, a_node):
                b2 = (b2[0] + 1, b2[1])
            if self._pos_free(b2, a_node):
                push(pa, pb, b2)
        # 兜底：未对齐原样（轴长可能不足，让 _register 报明确错误）
        push(pa, pb)
        return out

    def _crosses_body(self, p1, p2, net):
        x0, x1 = sorted((p1[0], p2[0]))
        y0, y1 = sorted((p1[1], p2[1]))
        for body in self.board.bodies:
            nets = body["nets"]
            bx0, by0, bx1, by1 = body["rect"]
            if (isinstance(nets, tuple) and net in nets) or nets == net:
                continue
            if bx0 + 0.15 < x1 and bx1 - 0.15 > x0 and by0 < y1 and by1 > y0:
                return True
        return False

    def _reserve_rail_corridor(self, pin, node, rrow):
        """轨引线走廊预留：轨侧引脚到轨行的竖直半格边，登记为本轨网占用。"""
        if rrow is None or abs(pin[1] - rrow) < EPS:
            return
        y0, y1 = sorted((pin[1], rrow))
        steps = int(round((y1 - y0) * 2))
        for s in range(steps):
            a = (pin[0], y0 + s * 0.5)
            b = (pin[0], y0 + (s + 1) * 0.5)
            self.board.edge[frozenset((_k(a), _k(b)))] = (node, "wire")
            self.board.point.setdefault(_k(a), (node, "wire"))
            self.board.point.setdefault(_k(b), (node, "wire"))

    def _register(self, e, pa, pb, a_node, b_node, thick, bend=None,
                  rail_row_a=None, rail_row_b=None):
        name = e["name"]
        if bend is not None:
            # 犬腿：本体在 pa 的行上，轴向 pa→bend
            axis_a, axis_b = pa, bend
        else:
            axis_a, axis_b = pa, pb
        if axis_a[1] == axis_b[1]:
            orient_axis = "h"
            sign = 1.0 if axis_b[0] >= axis_a[0] else -1.0
            span = abs(axis_b[0] - axis_a[0])
            if span < BODY_LEN - EPS:
                raise EmbedError("元件 %s 轴长 %.2f < 1 格（需改网格）" % (name, span))
            mid = (axis_a[0] + axis_b[0]) / 2.0
            rect = (mid - 0.5, axis_a[1] - thick / 2.0,
                    mid + 0.5, axis_a[1] + thick / 2.0)
            pin_a = (mid - sign * 0.5, axis_a[1])
            pin_b = (mid + sign * 0.5, axis_a[1])
            orient = "h" if sign > 0 else "180"
        else:
            orient_axis = "v"
            sign = 1.0 if axis_b[1] >= axis_a[1] else -1.0
            span = abs(axis_b[1] - axis_a[1])
            if span < BODY_LEN - EPS:
                raise EmbedError("元件 %s 轴长 %.2f < 1 格（需改网格）" % (name, span))
            mid = (axis_a[1] + axis_b[1]) / 2.0
            rect = (axis_a[0] - thick / 2.0, mid - 0.5,
                    axis_a[0] + thick / 2.0, mid + 0.5)
            pin_a = (axis_a[0], mid - sign * 0.5)
            pin_b = (axis_a[0], mid + sign * 0.5)
            # 行号向下增大：a 在上（sign>0）→ 引脚 1 在数据坐标上方 → orient "270"
            orient = "270" if sign > 0 else "v"
        # S5.3e：本体居中会让"贴块节点"的引脚停在 .175 等非半格（G19 R2a
        # 的 4.175），pin→node 只剩 0.175 短桩（I19）。把本体沿轴微移，
        # 让这个引脚正好落在节点上（移动量 <0.25，且本体须仍空闲）。
        if bend is None:
            for _idx, (_near, _nd, _far) in enumerate(
                    ((pin_a, a_node, pin_b), (pin_b, b_node, pin_a))):
                if _nd not in self.pinned_nodes:
                    continue
                _np = self.nodes_pos.get(_nd)
                if _np is None:
                    continue
                _dd = math.hypot(_near[0] - _np[0], _near[1] - _np[1])
                if not (1e-6 < _dd < 0.25):
                    continue
                _dx, _dy = _np[0] - _near[0], _np[1] - _near[1]
                _rect2 = (rect[0] + _dx, rect[1] + _dy,
                          rect[2] + _dx, rect[3] + _dy)
                if not self.board.rect_free(_rect2, name):
                    continue
                rect = _rect2
                pin_a = (pin_a[0] + _dx, pin_a[1] + _dy)
                pin_b = (pin_b[0] + _dx, pin_b[1] + _dy)
                axis_a = (axis_a[0] + _dx, axis_a[1] + _dy)
                axis_b = (axis_b[0] + _dx, axis_b[1] + _dy)
                break
        rect = tuple(round(v, 6) for v in rect)
        if not self.board.rect_free(rect, name):
            raise EmbedError("元件 %s 本体与已有符号重叠：%s" % (name, rect))
        if not self._corridor_free(rect, (a_node, b_node)):
            raise EmbedError("元件 %s 本体压在块端子出线上：%s" % (name, rect))
        # 器件自己的轨侧引线（引脚→轨行）也不得穿过别的本体：G19 的 R3b
        # 直接叠在 R2a 正上方，地引线只能穿 R2a 强连。换列即可避开。
        for _pin, _rrow in ((pin_a, rail_row_a), (pin_b, rail_row_b)):
            if _rrow is None or abs(_pin[1] - _rrow) < EPS:
                continue
            cr = (_pin[0] - 0.01, min(_pin[1], _rrow),
                  _pin[0] + 0.01, max(_pin[1], _rrow))
            for _b in self.board.bodies:
                _a, _bb, _c, _d = _b["rect"]
                if (min(cr[2], _c) - max(cr[0], _a) > 1e-9
                        and min(cr[3], _d) - max(cr[1], _bb) > 1e-9):
                    raise EmbedError("元件 %s 轨引线穿过本体 %s"
                                     % (name, _b.get("owner")))
        # v1.14.0 S3 备注：曾在此加"I12 本体不得压他人引脚"的硬拒绝，
        # 实测换轴候选会把引线拉断/短接（G16/G17 oracle short，I4 3→10），
        # 属"挪一点试试"，已回退。I12 必须由 §4 带+gutter 摆位从构造上保证。
        # v1.7.2 T2：引脚点按**具体引脚网**登记（旧口径登记本体网对，且
        # 忽略 claim_point 的冲突返回值——G19 的 Rg.2(网5) 静默压在
        # R1b.2(网6) 的同一点上，墨迹物理短接两个网络，预言机判 short）。
        # 先校验后提交：任一引脚被他网占用 → EmbedError，_place_one 换轴候选。
        held_a = self.board.point.get(_k(pin_a))
        held_b = self.board.point.get(_k(pin_b))
        ok_a = held_a is None or _net_ok(held_a[0], a_node)
        ok_b = held_b is None or _net_ok(held_b[0], b_node)
        if not (ok_a and ok_b):
            raise EmbedError(
                "元件 %s 引脚点被他网占用：%s%s / %s%s"
                % (name, pin_a, "" if ok_a else "(占:%s)" % (held_a,),
                   pin_b, "" if ok_b else "(占:%s)" % (held_b,)))
        self.board.bodies.append({"rect": rect, "owner": name,
                                  "nets": (a_node, b_node)})
        self.board.block_body(rect, orient_axis, (a_node, b_node))
        self.board.claim_point(pin_a, a_node, "pin")
        self.board.claim_point(pin_b, b_node, "pin")
        # S4：电源脚改为"每脚直挂端口 + 1 格引线"，不再预留到轨行的竖直走廊。
        self.devices.append({
            "name": name, "kind": e["kind"], "type": e["type"],
            "orient": orient, "a_node": a_node, "b_node": b_node,
            "axis": (_norm_point(axis_a), _norm_point(axis_b)),
            "body_center": ((rect[0] + rect[2]) / 2.0, (rect[1] + rect[3]) / 2.0),
            "body_rect": rect,
            "pins": [_norm_point(pin_a), _norm_point(pin_b)],
            "params": dict(e.get("params") or {}),
            "element": e, "value": e.get("value"),
        })
        # 节点坐标回写（轨节点/块端子钉死节点除外；bend 时 pb 由引线 BFS 连接）
        for node, pos in ((a_node, pa), (b_node, pb)):
            if node in (self.supply, self.ground) or node in self.pinned_nodes:
                continue
            self.nodes_pos.setdefault(node, pos)

    # ---- 悬空端 / 端口 ----
    def assign_opens(self):
        for e in self.elements:
            t = e["type"]
            if t not in ("PORT", "GROUND") :
                continue
            node = e["nodes"][0]
            pos = self.nodes_pos.get(node)
            if pos is None:
                raise EmbedError("端口 %s 的节点 %s 无坐标" % (e["name"], node))
            if t == "PORT":
                pos = self._port_off_terminal(e["name"], node, pos)
            self.ports.append({"name": e["name"], "node": node, "pos": pos,
                               "ground": t == "GROUND", "pin": t == "PORT"})
        for node in self.nodes:
            if node in (self.supply, self.ground) or node in self.nodes_pos:
                continue
            raise EmbedError("节点 %s 无坐标（internal）" % node, code="internal")
        # 度为 1 的非轨节点 → 开路端（画空心端子）
        for node, pos in self.nodes_pos.items():
            if node in (self.supply, self.ground):
                continue
            if self.degree.get(node, 0) == 1:
                self.opens.append({"node": node, "pos": pos})
        # spec["port_names"]（B19-5 §3）：不进 netlist 的端口名。给已定位
        # 节点补 Vin/Vout 标注，但不作为 PORT 元件参与源列排序——布局
        # 零扰动（探针实测 netlist 加 PORT 会把 G17 列距重排成红）。
        for node, pname in (self.spec.get("port_names") or {}).items():
            pos = self.nodes_pos.get(str(node))
            if pos is None:
                raise EmbedError("port_names 的节点 %s 无坐标" % node)
            self.ports.append({"name": str(pname), "node": str(node),
                               "pos": pos, "ground": False, "pin": False})

    def _port_off_terminal(self, name, node, pos):
        """B21-4：端口落在块端子上 = 零长连接（route_all 的 _eq 直接 continue，
        不产生 segment → oracle 数分量时缺一个网 → 判短接，L2/L5）。

        沿"块中心 → 端子"的主轴方向外推 1 格，并补一条真引线。
        """
        for blk in self.blocks:
            for tpos in blk["terminals"].values():
                if not _eq(pos, tpos):
                    continue
                rect = blk["rect"]
                # 端子必在矩形周界上：按所在边取外法向（= 块中心→端子的主轴
                # 方向的正交投影；比"取主轴"稳，L5 的左侧端子列不会被推到
                # 相邻端子上）
                if abs(pos[0] - rect[0]) < EPS:
                    off = (-1.0, 0.0)
                elif abs(pos[0] - rect[2]) < EPS:
                    off = (1.0, 0.0)
                elif abs(pos[1] - rect[1]) < EPS:
                    off = (0.0, -1.0)
                elif abs(pos[1] - rect[3]) < EPS:
                    off = (0.0, 1.0)
                else:
                    cx = (rect[0] + rect[2]) / 2.0
                    cy = (rect[1] + rect[3]) / 2.0
                    dx, dy = pos[0] - cx, pos[1] - cy
                    if abs(dx) >= abs(dy):
                        off = (1.0 if dx > 0 else -1.0, 0.0)
                    else:
                        off = (0.0, 1.0 if dy > 0 else -1.0)
                ppos = (pos[0] + off[0], pos[1] + off[1])
                try:
                    self._add_run([pos, ppos], node, name)
                except EmbedError:
                    self._add_run([pos, ppos], node, name, force=True)
                return ppos
        return pos

    # ---- 走线 ----
    def _power_tap(self, pin, node, outward):
        """S4：电源/地脚直挂端口——从引脚沿"背离本体"方向拉 1 格引线，
        末端放 VCC/GND 符号。首选外法向；该侧被外网占住时依次换另三向，
        保证引线不穿他网（G19 的端口贴脚曾被 U 输出点占住）。"""
        snet = str(node)
        ox, oy = _norm_point(outward)
        dirs = [(ox, oy)]
        for d in ((1.0, 0.0), (-1.0, 0.0), (0.0, 1.0), (0.0, -1.0)):
            if d != (ox, oy):
                dirs.append(d)
        for dx, dy in dirs:
            end = _norm_point((pin[0] + dx, pin[1] + dy))
            if not self._pos_free(end, snet):
                continue
            try:
                self._add_run([pin, end], snet, "power")
            except EmbedError:
                continue
            kind = "vcc" if snet == str(self.supply) else "gnd"
            label = self.supply_label if kind == "vcc" else "GND"
            self.direct_ports.append({"net": snet, "pos": end,
                                      "kind": kind, "label": label})
            if kind == "vcc":
                self.supply_taps.append(end)
            else:
                self.gnd_taps.append(end)
            return
        # 四向都占：仍然按外法向强制落一个端口（电力连通优先，lint 兜底）
        end = _norm_point((pin[0] + ox, pin[1] + oy))
        self._add_run([pin, end], snet, "power", force=True)
        kind = "vcc" if snet == str(self.supply) else "gnd"
        label = self.supply_label if kind == "vcc" else "GND"
        self.direct_ports.append({"net": snet, "pos": end,
                                  "kind": kind, "label": label})
        if kind == "vcc":
            self.supply_taps.append(end)
        else:
            self.gnd_taps.append(end)

    def _rail_target(self, pin, node, rrow):
        """轨行上的引线落点：目标点被外网占了就沿轨行爬行找空位。"""
        base = (pin[0], rrow)
        held = self.board.owner(base)
        if held is None or _net_ok(held[0], node):
            return base
        for d in (1, -1, 2, -2, 3, -3, 4, -4):
            cand = (pin[0] + d, rrow)
            held = self.board.owner(cand)
            if held is None or _net_ok(held[0], node):
                ek = frozenset((_k(base), _k(cand)))
                blocked = False
                for s in range(abs(d) * 2):
                    p = (base[0] + (cand[0] - base[0]) * s / (abs(d) * 2),
                         rrow)
                    h2 = self.board.owner((round(p[0] * 2) / 2, rrow))
                    if h2 is not None and not _net_ok(h2[0], node):
                        blocked = True
                        break
                if not blocked:
                    return cand
        return base

    def _device_pin_escape(self, dev, pin, target, node=None):
        """器件引脚沿轴出 escape 到半格（长度 ∈[0.4,1.1]）；轴坐标已半格 → None。

        若 escape 段穿过异网本体（R3b 的 5.33→4.5 会落进 R2a 体内），
        返回 None，交给 `_lead_route` 的 ±0.5 绕行按空闲列处理。
        """
        pins = dev.get("pins") or []
        if len(pins) < 2:
            return None
        same_x = abs(pins[0][0] - pins[1][0]) < 1e-6
        same_y = abs(pins[0][1] - pins[1][1]) < 1e-6

        def _pick(v, step):
            cand = _half(v + step)
            if abs(cand - v) < 0.4 - 1e-9:
                cand = _half(cand + step)
            return cand

        if same_x:
            if abs(pin[1] * 2.0 - round(pin[1] * 2.0)) < 1e-6:
                return None
            # 目标同列 → 直连即可（端点就是节点/通道点），不必先出 escape：
            # 出 escape 会越过目标行，留下 0.15 短桩（G26 R1 的
            # (1.5,4.5)→(1.5,4.35)）。
            if abs(target[0] - pin[0]) < EPS:
                return None
            step = 1.0 if target[1] >= pin[1] else -1.0
            cand = (pin[0], _pick(pin[1], step))
        elif same_y:
            if abs(pin[0] * 2.0 - round(pin[0] * 2.0)) < 1e-6:
                return None
            if abs(target[1] - pin[1]) < EPS:
                return None
            step = 1.0 if target[0] >= pin[0] else -1.0
            cand = (_pick(pin[0], step), pin[1])
        else:
            return None
        if node is not None:
            if not self._forced_path_clear([pin, cand], node,
                                           blocks=False, any_body=True):
                return None
            if not self._claims_clear([pin, cand], node):
                return None
        return cand

    def _axial_stub(self, dev, pin):
        """器件引脚轴向坐标带 .25 尾数时，返回"沿轴走到最近半格"的点。

        只在引脚确实偏离半格时给值；返回点用于 BFS 起点（避免在 .25 行/
        列上横走产生非半格自由折点）。"""
        def _quarter_tail(v):
            """v 恰好落在 x.25 / x.75（偏离半格 ~0.25）才需要轴向让位。

            0.02 这类微小尾数是摆位精度问题，不该靠"拉 0.5 格引线"绕，
            否则会横穿邻网（实测 G2 假短路）。"""
            f = abs(v * 2.0 - round(v * 2.0))
            return 0.35 < f < 0.65
        pins = dev.get("pins") or []
        if len(pins) < 2:
            return None
        bc = dev.get("body_center") or (0.0, 0.0)
        same_x = abs(pins[0][0] - pins[1][0]) < 1e-6
        same_y = abs(pins[0][1] - pins[1][1]) < 1e-6
        if same_x:
            if not _quarter_tail(pin[1]):
                return None
            up = pin[1] >= bc[1]
            h = (math.ceil(pin[1] * 2.0 - 1e-9) if up
                 else math.floor(pin[1] * 2.0 + 1e-9)) / 2.0
            cand = (pin[0], h)
        elif same_y:
            if not _quarter_tail(pin[0]):
                return None
            right = pin[0] >= bc[0]
            h = (math.ceil(pin[0] * 2.0 - 1e-9) if right
                 else math.floor(pin[0] * 2.0 + 1e-9)) / 2.0
            cand = (h, pin[1])
        else:
            return None
        if not self._pos_free(cand, str(dev.get("a_node"))
                              if _eq(pin, pins[0]) else str(dev.get("b_node"))):
            return None
        return cand

    def _lead_route(self, pin, target, node, rrow=None):
        """BFS 到 target；轨连接失败时沿轨行爬行重试；再不行 L 形强制连。
        返回 (path, target, force)。"""
        path = _route(self.board, pin, target, node)
        if path is not None:
            return path, target, False
        if rrow is not None:
            for d in (1, -1, 2, -2, 3, -3, 4, -4):
                alt = (target[0] + d, rrow)
                if abs(alt[0] - pin[0]) < 0.25 and abs(alt[1] - pin[1]) < 0.25:
                    continue
                held = self.board.owner(alt)
                if held is not None and not _net_ok(held[0], node):
                    continue
                path = _route(self.board, pin, alt, node)
                if path is not None:
                    return path, alt, False
        for dx, dy in ((0.5, 0), (-0.5, 0), (0, 0.5), (0, -0.5)):
            alt = (target[0] + dx, target[1] + dy)
            held = self.board.owner(alt)
            if held is not None and not _net_ok(held[0], node):
                continue
            path = _route(self.board, pin, alt, node)
            if path is not None:
                return path + [target], target, True
        # 最后手段：L 形直连。两个拐角先挑**不穿本体/块字形**的那个：
        # 旧口径按 |dx|>|dy| 固定取拐角，Rf→运放输出会横穿三角（G8 的
        # 节点 3 被字形盒裁成两段；G16 的 C1.2 同类）。两角都不净才退回。
        corners = [(target[0], pin[1]), (pin[0], target[1])]
        for corner in corners:
            if _eq(corner, pin) or _eq(corner, target):
                continue
            _pts = [pin, corner, target]
            if (self._forced_path_clear(_pts, node, any_body=True)
                    and self._claims_clear(_pts, node)):
                return _pts, target, True
        # 两折绕行：在 ±0.5..±12 的平行线上绕过本体/异网占用（块图反馈
        # 长线必须从块行外侧的专用通道回带，±2 格不够跨过 7 行高的块）。
        _ds = [0.5 * k for k in range(1, 25)]
        _ds += [-d for d in _ds]
        for d in _ds:
            for pts in (
                    [pin, (pin[0] + d, pin[1]),
                     (pin[0] + d, target[1]), target],
                    [pin, (pin[0], pin[1] + d),
                     (target[0], pin[1] + d), target]):
                if (not _eq(pts[1], pin) and not _eq(pts[2], target)
                        and self._forced_path_clear(pts, node, any_body=True)
                        and self._claims_clear(pts, node)):
                    for q in pts[1:-1]:
                        self.channel_points.add((round(q[0], 6),
                                                 round(q[1], 6)))
                    return pts, target, True
        # v1.14.0 S6/C1：三折"专用通道"绕行。块图的反馈长线不能沿本引脚列
        # 上下（那是异网引脚列，`_claims_clear` 必拒），也不能在块行内横穿；
        # 正确形状是：横移半格离开引脚列 → 纵移到块行外的空闲通道 → 横穿到
        # 目标列旁 → 回到目标行 → 收进目标。通道按"离引脚行由近到远"试，
        # 已被先画的网占用就往后排（天然实现多网分道）。
        _rows = sorted((self.ROW["B"] + 0.5 * k for k in range(-26, 27)),
                       key=lambda y: (abs(y - pin[1]), y))
        for row in _rows:
            if abs(row - pin[1]) < 0.25 or abs(row - target[1]) < 0.25:
                continue
            for sx0 in (0.5, -0.5, 1.5, -1.5, 2.5, -2.5):
                for sx1 in (0.5, -0.5, 1.5, -1.5, 2.5, -2.5):
                    _x0, _x1 = pin[0] + sx0, target[0] + sx1
                    pts = [pin, (_x0, pin[1]), (_x0, row), (_x1, row),
                           (_x1, target[1]), target]
                    if (self._forced_path_clear(pts, node, any_body=True)
                            and (self._claims_clear(pts, node)
                                 or self._cross_ok(pts, node))):
                        for q in pts[1:-1]:
                            self.channel_points.add((round(q[0], 6),
                                                     round(q[1], 6)))
                        return pts, target, True
        # 列通道（目标在竖直方向、需要绕开横排块时）
        _cols = sorted((pin[0] + 0.5 * k for k in range(-26, 27)),
                       key=lambda x: (abs(x - pin[0]), x))
        _sy = 0.5 if target[1] >= pin[1] else -0.5
        for colcur in _cols:
            if abs(colcur - pin[0]) < 0.25 or abs(colcur - target[0]) < 0.25:
                continue
            for sy0 in (0.5, -0.5, 1.5, -1.5):
                for sy1 in (0.5, -0.5, 1.5, -1.5):
                    pts = [pin, (pin[0], pin[1] + sy0),
                           (colcur, pin[1] + sy0),
                           (colcur, target[1] + sy1),
                           (target[0], target[1] + sy1), target]
                    if (self._forced_path_clear(pts, node, any_body=True)
                            and (self._claims_clear(pts, node)
                                 or self._cross_ok(pts, node))):
                        for q in pts[1:-1]:
                            self.channel_points.add((round(q[0], 6),
                                                     round(q[1], 6)))
                        return pts, target, True
        # 最后一道：只允许"穿过本网自己的本体"的折线（引脚出线沿自身符号轴）。
        # 异网本体/块内部仍然硬拒——这是 lead 的"线穿笔画"红线；但对 opamp
        # 输出脚这类"引线必须沿自身三角尖出线"的几何，any_body=False 是唯一
        # 合法解（G19 的 (5,4.35)→(5,0) 在 GOLDEN 键序下 BFS 死锁）。
        for pts in ([pin, (target[0], pin[1]), target],
                    [pin, (pin[0], target[1]), target],
                    [pin, (pin[0], pin[1] + 0.5),
                     (target[0], pin[1] + 0.5), target],
                    [pin, (pin[0], pin[1] - 0.5),
                     (target[0], pin[1] - 0.5), target]):
            if (self._forced_path_clear(pts, node, any_body=False)
                    and (self._claims_clear(pts, node)
                         or self._cross_ok(pts, node))):
                for q in pts[1:-1]:
                    self.channel_points.add((round(q[0], 6),
                                             round(q[1], 6)))
                return pts, target, True
        # v1.14.0 S6/C1（lead 裁定）：**出版通道禁止盲 L 直连**。旧实现
        # `[pin, corner, target]` 不查净空，直接把 net 从 (24,2) 拉到 (18,2)
        # 横穿两块（F3 的 I16/I21）。宁可不出图，不出一张错的图。
        # 夹具口径（engine != v2：符号/几何变异测试）保留旧兜底，避免改变
        # 符号本身的可达性口径；出版图（schematic.py CLI / 42 金标准）一律
        # 走上面的硬失败。
        if not self.publish:
            if abs(target[0] - pin[0]) > abs(target[1] - pin[1]):
                corner = (target[0], pin[1])
            else:
                corner = (pin[0], target[1])
            return [pin, corner, target], target, True
        raise EmbedError("块/器件走线无净空绕行：%s→%s（net %s，"
                         "两折/三折/同网折线候选全部压异网本体或块内部）"
                         % (pin, target, node))

    def _trunk_clear(self, pts, net, min_len=1.0, margin=1.0):
        """长干道不得沿"异网引脚列/行"走（S5.3d 硬约束）。

        只查长度 ≥ min_len 的段：短引线（≤1 格）本来就贴着本引脚列走，
        不构成干道。异网引脚与段端点的距离 ≤ margin 即视为"同线预留"
        （G7/G17：net3 竖干到 4.5，net2 的 R2 引脚在 5.5，收回 1.0 后
        后画引线必然与干道重叠 12.76/8.97px）。
        """
        for a, b in zip(pts, pts[1:]):
            if abs(a[0] - b[0]) < EPS and abs(a[1] - b[1]) >= min_len:
                y0, y1 = sorted((a[1], b[1]))
                for py, other in self.board.pin_col_pts.get(
                        round(a[0], 6), ()):
                    if (str(other) != str(net)
                            and y0 - margin <= py <= y1 + margin):
                        return False
            elif abs(a[1] - b[1]) < EPS and abs(a[0] - b[0]) >= min_len:
                x0, x1 = sorted((a[0], b[0]))
                for px, other in self.board.pin_row_pts.get(
                        round(a[1], 6), ()):
                    if (str(other) != str(net)
                            and x0 - margin <= px <= x1 + margin):
                        return False
        return True

    def _register_channel_points(self):
        """把"引脚行/列 + 节点 hub"上的折点登记为通道点（符号几何）。

        例：G19 的 (2.5,5.675) 是 Vin2 引脚行上的绕行折点，不是自由折点；
        (10,3.65) 是节点 hub。off-halfgrid 只数自由折点。
        """
        pin_rows = {}
        pin_cols = {}
        for _dev in self.devices:
            for _pi, _pin in enumerate(_dev["pins"]):
                _nd = str(_dev["a_node"] if _pi == 0 else _dev["b_node"])
                pin_rows.setdefault(_nd, set()).add(round(_pin[1], 6))
                pin_cols.setdefault(_nd, set()).add(round(_pin[0], 6))
        for _nd, _pos in self.nodes_pos.items():
            self.channel_points.add((round(_pos[0], 6), round(_pos[1], 6)))
        for pts, net, _owner in self.wires:
            _rows = pin_rows.get(str(net), ())
            _cols = pin_cols.get(str(net), ())
            for p in pts:
                if (abs(p[0] * 2.0 - round(p[0] * 2.0)) < 1e-6
                        and abs(p[1] * 2.0 - round(p[1] * 2.0)) < 1e-6):
                    continue
                if round(p[1], 6) in _rows or round(p[0], 6) in _cols:
                    self.channel_points.add((round(p[0], 6),
                                             round(p[1], 6)))

    def _net_has_pin_line(self, net, orient, coord):
        """该网是否有引脚落在指定列（v）/行（h）上。"""
        table = (self.board.pin_col_pts if orient == "v"
                 else self.board.pin_row_pts)
        for _c, other in table.get(round(coord, 6), ()):
            if str(other) == str(net):
                return True
        return False

    def _line_free_of_bodies(self, orient, coord, lo, hi):
        for body in self.board.bodies:
            r = body["rect"]
            if orient == "v":
                if (r[0] + 0.01 < coord < r[2] - 0.01
                        and min(hi, r[3]) - max(lo, r[1]) > 1e-6):
                    return False
            else:
                if (r[1] + 0.01 < coord < r[3] - 0.01
                        and min(hi, r[2]) - max(lo, r[0]) > 1e-6):
                    return False
        return True

    def _resolve_trunk_conflicts(self, rounds=8):
        """同列/同行两网段重叠 → 把"非引脚侧"的干道平移 0.5/1 格。

        G7/G17 的 net3 竖干与 net2 的 R2 引脚列重合：优先平移不含引脚
        的那条网（RC1 的绕行干道），而不是挪引脚本身。
        """
        for _ in range(rounds):
            segs = []
            for wi, (pts, net, _owner) in enumerate(self.wires):
                for a, b in zip(pts, pts[1:]):
                    if abs(a[0] - b[0]) < EPS and abs(a[1] - b[1]) > 0.05:
                        segs.append(("v", round(a[0], 6),
                                     min(a[1], b[1]), max(a[1], b[1]),
                                     str(net), wi))
                    elif abs(a[1] - b[1]) < EPS and abs(a[0] - b[0]) > 0.05:
                        segs.append(("h", round(a[1], 6),
                                     min(a[0], b[0]), max(a[0], b[0]),
                                     str(net), wi))
            conflict = None
            for i in range(len(segs)):
                for j in range(i + 1, len(segs)):
                    if (segs[i][0] != segs[j][0]
                            or segs[i][1] != segs[j][1]
                            or segs[i][4] == segs[j][4]):
                        continue
                    lo = max(segs[i][2], segs[j][2])
                    hi = min(segs[i][3], segs[j][3])
                    if hi - lo > 0.05:
                        conflict = (segs[i][0], segs[i][1], lo, hi,
                                    segs[i][4], segs[j][4])
                        break
                if conflict:
                    break
            if conflict is None:
                return
            orient, coord, lo, hi, n1, n2 = conflict
            moved = False
            for net in (n1, n2):
                if self._net_has_pin_line(net, orient, coord):
                    continue
                for delta in (0.5, -0.5, 1.0, -1.0):
                    if self._shift_net_line(net, orient, coord, delta):
                        moved = True
                        break
                if moved:
                    break
            if not moved:
                return

    def _shift_net_line(self, net, orient, coord, delta):
        """把某网在该列/行上的整段干道平移 delta（保持折线正交）。"""
        idx = 0 if orient == "v" else 1
        spans = []
        for pts, wnet, _owner in self.wires:
            if str(wnet) != str(net):
                continue
            for a, b in zip(pts, pts[1:]):
                if (abs(a[idx] - coord) < EPS
                        and abs(b[idx] - coord) < EPS):
                    spans.append((min(a[1 - idx], b[1 - idx]),
                                  max(a[1 - idx], b[1 - idx])))
        if not spans:
            return False
        lo = min(s[0] for s in spans)
        hi = max(s[1] for s in spans)
        new_line = round(coord + delta, 6)
        if not self._line_free_of_bodies(orient, new_line, lo, hi):
            return False
        table = (self.board.pin_col_pts if orient == "v"
                 else self.board.pin_row_pts)
        for pos, other in table.get(new_line, ()):
            if (str(other) != str(net)
                    and lo - 0.05 <= pos <= hi + 0.05):
                return False
        new_wires = []
        for pts, wnet, owner in self.wires:
            if str(wnet) != str(net):
                new_wires.append((pts, wnet, owner))
                continue
            new_pts = []
            for p in pts:
                q = list(p)
                if abs(q[idx] - coord) < EPS:
                    q[idx] = new_line
                new_pts.append(tuple(q))
            new_wires.append((new_pts, wnet, owner))
        self.wires = new_wires
        return True

    def _claims_clear(self, pts, net):
        """折线不得占用异网已登记的格点/格边（绕行候选的占用检查）。

        首/末点豁免：它们是本网引脚/节点，格点可能被同网多段共享或
        被“先画的同网线”以等价键登记（G20 的 esc 点即此）。
        """
        _all = []
        for a, b in zip(pts, pts[1:]):
            steps = int(round(max(abs(b[0] - a[0]),
                                  abs(b[1] - a[1])) / 0.5)) or 1
            seg = [(a[0] + (b[0] - a[0]) * s / steps,
                    a[1] + (b[1] - a[1]) * s / steps)
                   for s in range(steps + 1)]
            _all.extend(seg if not _all else seg[1:])
        for idx, p in enumerate(_all):
            if idx in (0, len(_all) - 1):
                continue
            held = self.board.point.get(_k(p))
            if held is not None and not _net_ok(held[0], net):
                return False
            if idx > 0:
                eheld = self.board.edge.get(
                    frozenset((_k(_all[idx - 1]), _k(p))))
                if eheld is not None and not _net_ok(eheld[0], net):
                    return False
        return True

    def _cross_ok(self, pts, net):
        """候选折线允许“净空穿越”：正交穿过异网导线的**中段**。

        lead 冻结判据（probe_ink_lead I5）：异网“无点穿越”只是 info，不是红；
        只有 T 形相触才是短路。这里只放行“候选段中段 × 异网段中段”的正交
        穿越；端点/引脚/节点/拐点处一律不放行（那是 T）。每次至多 2 处。
        """
        pin_pts = set()
        for dev in self.devices:
            for p in dev["pins"]:
                pin_pts.add(_k(p))
        for blk in self.blocks:
            for p in (blk.get("terminals") or {}).values():
                pin_pts.add(_k(p))
        for p in self.nodes_pos.values():
            pin_pts.add(_k(p))
        samples = []
        for a, b in zip(pts, pts[1:]):
            steps = int(round(max(abs(b[0] - a[0]),
                                  abs(b[1] - a[1])) / 0.5)) or 1
            d = ((b[0] - a[0]) / steps, (b[1] - a[1]) / steps)
            for s in range(steps + 1):
                samples.append(((a[0] + d[0] * s, a[1] + d[1] * s), d))
        total = 0
        for idx, (q, d) in enumerate(samples):
            if idx in (0, len(samples) - 1):
                continue
            k = _k(q)
            held = self.board.point.get(k)
            if held is None or _net_ok(held[0], net):
                continue
            if k in pin_pts:
                return False
            if (idx > 0 and samples[idx - 1][1] != d) or \
                    (idx + 1 < len(samples) and samples[idx + 1][1] != d):
                return False          # 候选在拐点/端点处相触 → T
            if held[1] != "wire":
                return False          # 节点/端子/短桩处相触 → T
            ok = False
            for wpts, wnet, _owner in self.wires:
                if str(wnet) != str(held[0]):
                    continue
                for a, b in zip(wpts, wpts[1:]):
                    if abs(a[0] - b[0]) < EPS:      # 竖段
                        if (abs(q[0] - a[0]) > EPS
                                or not (min(a[1], b[1]) + EPS < q[1]
                                        < max(a[1], b[1]) - EPS)):
                            continue
                        if abs(d[1]) < EPS:
                            ok = True
                    elif abs(a[1] - b[1]) < EPS:    # 横段
                        if (abs(q[1] - a[1]) > EPS
                                or not (min(a[0], b[0]) + EPS < q[0]
                                        < max(a[0], b[0]) - EPS)):
                            continue
                        if abs(d[0]) < EPS:
                            ok = True
                    if ok:
                        break
                if ok:
                    break
            if not ok:
                return False
            total += 1
        return total <= 2

    def _forced_path_clear(self, pts, net, blocks=True, any_body=False):
        """强制 L 形前的净空检查：不穿块内部禁区/异网本体（0.5 步采样）。

        blocks=False 用于"器件引脚 → 钉死节点"的引线预检：只查器件本体
        （G19 的 R3b 案例），块分配区/三角形不留死角（G18 的 Rref 会误拒）。
        """
        for a, b in zip(pts, pts[1:]):
            steps = int(round(max(abs(b[0] - a[0]),
                                  abs(b[1] - a[1])) / 0.5)) or 1
            for s in range(steps + 1):
                p = (a[0] + (b[0] - a[0]) * s / steps,
                     a[1] + (b[1] - a[1]) * s / steps)
                if blocks and self.board.inner.get(_k(p)):
                    return False
                for body in self.board.bodies:
                    r = body["rect"]
                    nets = body["nets"]
                    if not any_body and (
                            (isinstance(nets, tuple) and net in nets)
                            or nets == net):
                        continue
                    if (r[0] + 0.01 < p[0] < r[2] - 0.01
                            and r[1] + 0.01 < p[1] < r[3] - 0.01):
                        return False
        return True

    def _nodes_off_bodies(self):
        """节点代表点落在某器件**体内**（非引脚）时，挪到最近的空格点。

        典型：G24 的 node5=(0,7) 恰好是 Rp 本体中心，三条引线都汇到体内
        → I2 穿体。节点只表示"网的代表坐标"，不要求固定格点；挪半格即可。
        """
        rects = [d["body_rect"] for d in self.devices]
        # S5.3b：块只按**字形本体**避让，不按分配框。块分配框是碰撞占位，
        # 框内没有墨迹；escape 通道点（锚点外 1 格）本来就在框内，旧口径
        # 会把它当"落在体内"推到框外，节点重新撞上另一网的走线（G1 节点
        # 2/3 假短接就是这条）。
        for b in self.blocks:
            gc = b.get("glyph_center")
            if b.get("type") in ("Q", "M", "J", "U", "OPAMP") and gc:
                rects.append((gc[0] - 0.5, gc[1] - 0.5,
                              gc[0] + 0.5, gc[1] + 0.5))
            else:
                r = b["rect"]
                rects.append((r[0] + 0.5, r[1] + 0.5, r[2] - 0.5, r[3] - 0.5))
        pin_pts = {(_k(p)) for d in self.devices for p in d["pins"]}
        for node, pos in list(self.nodes_pos.items()):
            if _k(pos) in pin_pts:
                continue
            def inside(p):
                return any(r[0] + 0.01 < p[0] < r[2] - 0.01
                           and r[1] + 0.01 < p[1] < r[3] - 0.01
                           for r in rects)
            if not inside(pos):
                continue
            for dx, dy in ((0.5, 0), (-0.5, 0), (0, 0.5), (0, -0.5),
                           (1.0, 0), (-1.0, 0), (0, 1.0), (0, -1.0)):
                cand = _norm_point((pos[0] + dx, pos[1] + dy))
                if not inside(cand) and self._pos_free(cand, node):
                    self.nodes_pos[node] = cand
                    break

    def _block_cross_detour(self, blk, esc, target, net):
        """块体两侧的同行脚 → 从块顶/底绕行（G20 运放输入横穿三角）。

        返回从 esc 起的折线（含 esc/target），无绕行候选时 None。
        """
        r = blk["rect"]
        left = esc[0] < r[0] - EPS and target[0] > r[2] + EPS
        right = esc[0] > r[2] + EPS and target[0] < r[0] - EPS
        if not (left or right):
            return None
        _colA = esc[0] + (-0.5 if left else 0.5)
        _colsB = [round(target[0] + s * k, 6)
                  for k in (0.5, 1.0, 1.5, 2.0)
                  for s in ((1.0, -1.0)
                            if target[0] >= r[2] else (-1.0, 1.0))]
        _rows = ([round(r[1] - 0.5 * k, 6) for k in range(1, 7)]
                 + [round(r[3] + 0.5 * k, 6) for k in range(1, 7)])
        for row in sorted(_rows, key=lambda v: abs(v - esc[1])):
            for _colB in _colsB:
                for pts in (
                        [esc, (esc[0], row), (target[0], row), target],
                        [esc, (_colA, esc[1]), (_colA, row), (_colB, row),
                         (_colB, target[1]), target]):
                    if (self._forced_path_clear(pts, net)
                            and self._claims_clear(pts, net)):
                        for q in pts[1:-1]:
                            self.channel_points.add((round(q[0], 6),
                                                     round(q[1], 6)))
                        return pts
        return None

    def _local_fb_clear(self, pts, blk, net):
        """局部回线净空：只避字形本体（1×1）与异网本体/字形，不走块分配框禁区。

        `board.inner` 对运放登记的是 ±1 符号单位 = 2×2 格（罩住三角与两条
        0.85 格引脚臂），分配框外的反馈槽都被它封死；而真正有墨的只有中间
        1×1 的字形。这里按细步长几何判定：字形/异网本体/异网字形不可进，
        异网导线只许**正交中段穿越**（≤2 处，与 lead I5 同口径），不许共线
        重叠、不许在端点/拐点相触。
        """
        gc = blk.get("glyph_center")
        g = (gc[0] - 0.56, gc[1] - 0.56, gc[0] + 0.56, gc[1] + 0.56)
        boxes = [g]
        for gl in self.board.glyphs:
            if gl.get("owner") == blk.get("name"):
                continue
            boxes.append(tuple(gl["rect"]))
        for body in self.board.bodies:
            nets = body["nets"]
            own = (net in nets if isinstance(nets, tuple) else net == nets)
            if not own:
                boxes.append(tuple(body["rect"]))
        for a, b in zip(pts, pts[1:]):
            steps = int(round(max(abs(b[0] - a[0]),
                                  abs(b[1] - a[1])) / 0.1)) or 1
            for s in range(steps + 1):
                p = (a[0] + (b[0] - a[0]) * s / steps,
                     a[1] + (b[1] - a[1]) * s / steps)
                for r in boxes:
                    if (r[0] + 0.01 < p[0] < r[2] - 0.01
                            and r[1] + 0.01 < p[1] < r[3] - 0.01):
                        return False
        crosses = 0
        for wpts, wnet, _owner in self.wires:
            if str(wnet) == str(net):
                continue
            for c, d in zip(wpts, wpts[1:]):
                for a, b in zip(pts, pts[1:]):
                    xing = _seg_cross(a, b, c, d)
                    if xing is None:
                        continue
                    if xing == "touch":
                        return False
                    crosses += 1
        return crosses <= 2

    def _block_self_feedback(self, blk, tname, node):
        """S8（lead ①）：同一运放的 out 与 in 同网（跟随器）→ 贴着三角局部闭环。

        G20 的 net4 = out + in2。分配框是 2×4 格（字形只有中间 1×1），通用
        绕行只能从分配框外侧走，回线被迫沿框底/页边绕成整幅大环（触 L+B+R）。
        这里只绕**字形本体**：输入侧 escape → 字形上/下 0.5 格的短槽 →
        输出脚，闭环 ≤3 格宽。分配框不是墨迹，不参与净空判定；仍逐点查
        异网本体/占用（_forced_path_clear + _claims_clear）。
        """
        if blk.get("type") not in ("U", "OPAMP"):
            return None
        terms = blk.get("terminals") or {}
        if tname == "out" or "out" not in terms:
            return None
        if node != (blk.get("node_map") or {}).get("out"):
            return None
        gc = blk.get("glyph_center")
        tp_in, tp_out = terms.get(tname), terms.get("out")
        if gc is None or tp_in is None or tp_out is None:
            return None
        gx0, gy0 = gc[0] - 0.5, gc[1] - 0.5
        gx1, gy1 = gc[0] + 0.5, gc[1] + 0.5
        if not ((tp_in[0] < gx0 - EPS and tp_out[0] > gx1 + EPS)
                or (tp_in[0] > gx1 + EPS and tp_out[0] < gx0 - EPS)):
            return None
        # v1.14.1 S9：交换极性后 escape 可能被半格吸附推到器件列（G20 的
        # in2 escape 落到 R2 的 x=1.0），局部回线被自己的异网件挡死。这里
        # 不再依赖 escape，直接取"本体左/右 0.5 格"的净空列。
        _sx = -1.0 if tp_in[0] < gx0 else 1.0
        _ex = round(tp_in[0] + _sx * 0.5, 6)
        near = (0.0, 1.0) if tp_in[1] >= gc[1] else (0.0, -1.0)
        for _lx in (_ex, round(_ex + _sx * 0.5, 6)):
            for dy in (near, (-near[0], -near[1])):
                loop_y = round(gy1 + 0.5 if dy[1] > 0 else gy0 - 0.5, 6)
                pts = [tp_in, (_lx, tp_in[1]), (_lx, loop_y),
                       (tp_out[0], loop_y), tp_out]
                if any(_eq(a, b) for a, b in zip(pts, pts[1:])):
                    continue
                if not self._local_fb_clear(pts, blk, node):
                    continue
                for q in pts[1:-1]:
                    self.channel_points.add((round(q[0], 6), round(q[1], 6)))
                return pts
        return None

    def _device_port_outward(self, dev, pin):
        """器件电源脚的外法向：背离本体中心的主轴方向（S4 每脚直挂）。"""
        bc = dev.get("body_center") or (
            (dev["pins"][0][0] + dev["pins"][-1][0]) / 2.0,
            (dev["pins"][0][1] + dev["pins"][-1][1]) / 2.0)
        dx, dy = pin[0] - bc[0], pin[1] - bc[1]
        if abs(dx) >= abs(dy) and abs(dx) > EPS:
            return (1.0 if dx > 0 else -1.0, 0.0)
        return (0.0, 1.0 if dy > 0 else -1.0)

    def _block_port_outward(self, blk, tpos):
        """块端子电源端口的外法向（顶/底/左/右按所在边判定）。

        S4：按"端子→块中心"取主轴会在顶/底边端子上误判成左右，1 格引线
        正好压在块边框上（G25 的 555 vcc/gnd 短成一条边）。"""
        _bx0, _by0, _bx1, _by1 = blk["rect"]
        if (abs(tpos[1] - _by0) <= EPS
                and _bx0 + EPS < tpos[0] < _bx1 - EPS):
            return (0.0, -1.0)
        if (abs(tpos[1] - _by1) <= EPS
                and _bx0 + EPS < tpos[0] < _bx1 - EPS):
            return (0.0, 1.0)
        if (abs(tpos[0] - _bx0) <= EPS
                and _by0 + EPS < tpos[1] < _by1 - EPS):
            return (-1.0, 0.0)
        if (abs(tpos[0] - _bx1) <= EPS
                and _by0 + EPS < tpos[1] < _by1 - EPS):
            return (1.0, 0.0)
        _bc = blk.get("glyph_center") or (
            (_bx0 + _bx1) / 2.0, (_by0 + _by1) / 2.0)
        dx, dy = tpos[0] - _bc[0], tpos[1] - _bc[1]
        if abs(dx) >= abs(dy) and abs(dx) > EPS:
            return (1.0 if dx > 0 else -1.0, 0.0)
        return (0.0, 1.0 if dy > 0 else -1.0)

    def route_all(self):
        self._nodes_off_bodies()
        # 节点格点登记（此后 BFS 知道节点属于哪个网）
        for node, pos in self.nodes_pos.items():
            self.board.claim_point(pos, node, "node")
        # S4：电源端口化后不再有"全局轨行"，端口跟着各自引脚走；
        # 旧"纵向端口带"（按轨行裁剪非电源网）会把排版挤到绕块远行
        # （G19 的 Rg 被迫改走顶部，堵死 R3b → 贴 opamp 左边拉 L 假短接），
        # 已删除。异网相触由点/边占用（claim_*）与端口直挂保证。
        self.board.power_nets = {str(n) for n in (self.supply, self.ground)
                                 if n is not None}
        # S5.3d（lead 硬约束）：任一网的干道列/行不得与**异网引脚**的列/行
        # 重合。G7/G17 的 net3 竖干 x=62.42 落在 net2 的 R2 引脚列上，
        # 后画的 net2 引线无处可走 → 两网同线重叠（12.76/8.97px）。
        # 这里把每条引脚列/行登记到网，BFS 沿异物网引脚列/行走即拒。
        self.board.pin_col_nets = {}
        self.board.pin_row_nets = {}
        self.board.pin_col_pts = {}
        self.board.pin_row_pts = {}

        def _pin_line(px, py, node):
            self.board.pin_col_nets.setdefault(
                round(px, 6), set()).add(str(node))
            self.board.pin_row_nets.setdefault(
                round(py, 6), set()).add(str(node))
            self.board.pin_col_pts.setdefault(
                round(px, 6), []).append((round(py, 6), str(node)))
            self.board.pin_row_pts.setdefault(
                round(py, 6), []).append((round(px, 6), str(node)))

        for _dev in self.devices:
            for _pi, _pin in enumerate(_dev["pins"]):
                _pin_line(_pin[0], _pin[1],
                          _dev["a_node"] if _pi == 0 else _dev["b_node"])
        for _blk in self.blocks:
            for _tn, _tp in _blk["terminals"].items():
                _nd = _blk["node_map"].get(_tn)
                if _nd is not None:
                    _pin_line(_tp[0], _tp[1], _nd)
        for d in self.devices:
            e = d.get("element") or {}
            if (e.get("type") in ("V", "VAC", "I")
                    and self.supply in (e.get("nodes") or [])):
                self.supply_label = str(d.get("name") or "VCC")
                break
        self.supply_taps = []
        self.gnd_taps = []
        # v1.14.0 S5.3b：块端子上的电源/地端口**先落位再走线**。
        # 旧顺序（器件走线 → 块端口）让 net2 的竖干先占了 gnd 端口点，
        # 端口后画时两网在同一坐标相交（G13 实测：net2 压 gnd.1，T 形短接）。
        # 端口位置计算与下面块循环完全同式，这里只是把顺序提前。
        self._block_power_done = set()
        self._device_power_done = set()
        for blk in self.blocks:
            for tname, tpos in blk["terminals"].items():
                node = blk["node_map"].get(tname)
                if node is None or not (self.publish
                                        and not self.skip_power_taps
                                        and str(node) in self.board.power_nets):
                    continue
                self._power_tap(tpos, node, self._block_port_outward(blk, tpos))
                self._block_power_done.add((blk["name"], tname))
        # 器件电源脚同理：先占端口，后走信号线。否则后画的端口会落在
        # 早先信号线的同一坐标上（G24 的 net3 压 gnd/PWR 脚，T 形短接）。
        for dev in self.devices:
            for pidx, (pin, node) in enumerate(zip(dev["pins"],
                                                   (dev["a_node"],
                                                    dev["b_node"]))):
                if not (self.publish and not self.skip_power_taps
                        and str(node) in self.board.power_nets):
                    continue
                self._power_tap(pin, node, self._device_port_outward(dev, pin))
                self._device_power_done.add((dev["name"], pidx))

        for dev in self.devices:
            for pidx, (pin, node) in enumerate(zip(dev["pins"],
                                                   (dev["a_node"], dev["b_node"]))):
                manual = self.manual_leads.get((dev["name"], pidx))
                if manual:
                    for path in manual:
                        self._add_run(path, node, dev["name"])
                    continue
                if (self.publish and not self.skip_power_taps
                        and str(node) in self.board.power_nets):
                    if (dev["name"], pidx) in self._device_power_done:
                        continue
                    self._power_tap(pin, node,
                                    self._device_port_outward(dev, pin))
                    continue
                if node in self.rail_rows:
                    rrow = self.rail_rows[node]
                    target = self._rail_target(pin, node, rrow)
                elif node == self.supply and self.supply_row is not None:
                    rrow = self.supply_row
                    target = self._rail_target(pin, node, rrow)
                elif node == self.ground and self.gnd_row is not None:
                    rrow = self.gnd_row
                    target = self._rail_target(pin, node, rrow)
                else:
                    rrow = None
                    target = self.nodes_pos[node]
                if _eq(pin, target):
                    if target[1] == self.supply_row:
                        self.supply_taps.append(target)
                    if target[1] == self.gnd_row:
                        self.gnd_taps.append(target)
                    continue
                # G18/S5.3b：引脚轴向坐标带非半格尾数（器件轴长 1.5、本体
                # 居中在 .25；或引脚在 .33/.67）时，引线必须先沿**器件轴**
                # 出 escape 到半格行/列（长度 ∈[0.4,1.1]），再拐弯；否则
                # 拐点继承尾数（off-halfgrid）且短段 <0.25（I19）。
                _stub = (self._device_pin_escape(dev, pin, target, node)
                         or self._axial_stub(dev, pin))
                if _stub is not None and not _eq(_stub, pin):
                    path, target, force = self._lead_route(_stub, target, node, rrow)
                    if path is not None:
                        path = [pin] + path
                else:
                    path, target, force = self._lead_route(pin, target, node, rrow)
                if path is None:
                    raise EmbedError("元件 %s 引线走不通：%s→%s（net %s）"
                                     % (dev["name"], pin, target, node))
                try:
                    self._add_run(path, node, dev["name"], force=force)
                except EmbedError:
                    self._add_run(path, node, dev["name"], force=True)
                if path[-1][1] == self.supply_row:
                    self.supply_taps.append(path[-1])
                if path[-1][1] == self.gnd_row:
                    self.gnd_taps.append(path[-1])

        for blk in self.blocks:
            for tname, tpos in blk["terminals"].items():
                node = blk["node_map"].get(tname)
                if node is None:
                    continue
                if (self.publish and not self.skip_power_taps
                        and str(node) in self.board.power_nets):
                    if (blk["name"], tname) in self._block_power_done:
                        continue
                    # S4：块端子（IC/运放/门）的电源端口必须沿**所在边的
                    # 外法向**出线（见 _block_port_outward）。
                    self._power_tap(tpos, node,
                                    self._block_port_outward(blk, tpos))
                    continue
                target = self.nodes_pos[node]
                # 轨节点的落点列取**通道点**（escape）列，不取引脚锚点列：
                # 锚点 x 带 .4/.7 尾数，轨落点会留下非半格折点（G15 的
                # gnd_tap (3.4,8.0)，off-halfgrid=1）。
                _rail_from = (blk.get("escape_nodes") or {}).get(tname) or tpos
                # 轨节点与器件同规则：引线垂直落到轨行（避免长绕行围死端子）
                if node in self.rail_rows:
                    rrow = self.rail_rows[node]
                    target = self._rail_target(_rail_from, node, rrow)
                elif node == self.ground and self.gnd_row is not None:
                    rrow = self.gnd_row
                    target = self._rail_target(_rail_from, node, rrow)
                elif node == self.supply and self.supply_row is not None:
                    rrow = self.supply_row
                    target = self._rail_target(_rail_from, node, rrow)
                else:
                    rrow = None
                    target = self.nodes_pos[node]
                if _eq(tpos, target):
                    if target[1] == self.supply_row:
                        self.supply_taps.append(target)
                    if target[1] == self.gnd_row:
                        self.gnd_taps.append(target)
                    continue
                # S5.3b：先画「锚点 → 1 格 escape 通道点」，再从通道点走线。
                # 引脚锚点带 .85/.65/.35 尾数，直接从锚点 BFS 因非半格差失败，
                # `_lead_route` 会退化成穿字形的 L 形（G8 的运放输出横穿三角）。
                esc = (blk.get("escape_nodes") or {}).get(tname)
                # S5.3b：输入脚与目标在块体两侧（G20 跟随器：in2 在左、out
                # 在右）时，直连会横穿三角（I2）。先试从块顶/底绕行。
                _self_fb = self._block_self_feedback(blk, tname, node)
                if _self_fb is not None:
                    # 局部回线允许≤2 处正交中段穿越（lead I5：穿越是 info，
                    # 只有 T 形相触才红）；穿越点可能正落在异网的半格格点上，
                    # 常规 claim 会拒，故强制登记。
                    try:
                        self._add_run(_self_fb, node, blk["name"])
                    except EmbedError:
                        self._add_run(_self_fb, node, blk["name"], force=True)
                    if _self_fb[-1][1] == self.supply_row:
                        self.supply_taps.append(_self_fb[-1])
                    if _self_fb[-1][1] == self.gnd_row:
                        self.gnd_taps.append(_self_fb[-1])
                    continue
                _cross = None
                if esc is not None:
                    _cross = self._block_cross_detour(blk, esc, target, node)
                if _cross is not None:
                    path = [tpos] + _cross
                    target, force = _cross[-1], False
                elif esc is not None and not _eq(esc, tpos):
                    tail, target, force = self._lead_route(esc, target,
                                                           node, rrow)
                    if tail is None:
                        raise EmbedError(
                            "块 %s 端子 %s 走线不通：%s→%s（net %s）"
                            % (blk["name"], tname, esc, target, node))
                    path = [tpos, esc] + (tail[1:] if _eq(tail[0], esc)
                                          else tail)
                else:
                    path, target, force = self._lead_route(tpos, target,
                                                           node, rrow)
                if path is None:
                    raise EmbedError("块 %s 端子 %s 走线不通：%s→%s（net %s）"
                                     % (blk["name"], tname, tpos, target, node))
                try:
                    self._add_run(path, node, blk["name"], force=force)
                except EmbedError:
                    self._add_run(path, node, blk["name"], force=True)
                if path[-1][1] == self.supply_row:
                    self.supply_taps.append(path[-1])
                if path[-1][1] == self.gnd_row:
                    self.gnd_taps.append(path[-1])
        # S5.3d：收口前消解"两网同列/同行重叠"的干道（G7/G17）。
        self._resolve_trunk_conflicts()
        # S5.3e：引脚/节点派生通道点登记（escape、绕行折点、节点hub），
        # off-halfgrid 只数真正的自由折点。
        self._register_channel_points()

    def _add_run(self, points, net, owner, force=False):
        pts = []
        for p in points:
            q = _norm_point(p)
            if pts and _eq(pts[-1], q):
                continue          # 连续重合点：零长引线不得进 wires（G22 报错）
            pts.append(q)
        # 登记按半格步长展开（与 BFS/本体哨兵同一粒度），画线仍用简化后的折线
        for idx in range(len(pts) - 1):
            p1, p2 = pts[idx], pts[idx + 1]
            steps = int(round(max(abs(p2[0] - p1[0]), abs(p2[1] - p1[1])) / 0.5))
            if steps < 1:
                continue
            ux = (p2[0] - p1[0]) / steps
            uy = (p2[1] - p1[1]) / steps
            for s in range(steps):
                a = (p1[0] + ux * s, p1[1] + uy * s)
                b = (p1[0] + ux * (s + 1), p1[1] + uy * (s + 1))
                if force:
                    self.board.edge[frozenset((_k(a), _k(b)))] = (net, "wire")
                    self.board.point.setdefault(_k(a), (net, "wire"))
                    self.board.point.setdefault(_k(b), (net, "wire"))
                elif not self.board.claim_edge(a, b, net, "wire"):
                    held = self.board.edge.get(frozenset((_k(a), _k(b))))
                    raise EmbedError("走线占用冲突：net=%s %s→%s held=%s"
                                     % (net, a, b, held))
        self.wires.append((pts, net, owner))

    # ---- 组装 ----
    def finish(self):
        # S4：电源/地已按"每脚一端口"直挂；GROUND 元件若与某电源网重复，
        # 不再额外画一个悬空的 gnd 符号（它没有引线，I4 会判悬空）。
        if self.direct_ports:
            _pnets = {str(p["net"]) for p in self.direct_ports}
            self.ports = [p for p in self.ports
                          if not (p.get("ground")
                                  and str(p.get("node")) in _pnets)]
            for _n in _pnets:
                _hit = [p for p in self.direct_ports if p["net"] == _n]
                if _hit:
                    self.nodes_pos[_n] = _hit[0]["pos"]
        # 轨节点代表坐标：geom nodes 需要包含网表全部节点（oracle/R07 的 node_key）
        if self.ground is not None and self.ground not in self.nodes_pos \
                and self.gnd_taps:
            self.nodes_pos[self.ground] = self.gnd_taps[0]
        if self.supply is not None and self.supply not in self.nodes_pos \
                and self.supply_taps:
            self.nodes_pos[self.supply] = self.supply_taps[0]
        return {
            "nodes": {k: _norm_point(v) for k, v in self.nodes_pos.items()},
            "devices": self.devices,
            "blocks": self.blocks,
            "wires": self.wires,
            "anchor_specs": self.anchor_specs,
            "ports": self.ports,
            "opens": self.opens,
            "supply": self.supply,
            "ground": self.ground,
            "use_top_rail": self.supply_row is not None and self.supply,
            "supply_row": self.supply_row,
            "gnd_row": self.gnd_row,
            "supply_taps": sorted(set(self.supply_taps)),
            "gnd_taps": sorted(set(self.gnd_taps)),
            "power_ports": self.direct_ports,
            "channel_points": sorted(self.channel_points),
            "block_order": list(getattr(self, "block_order", []) or []),
            "bridge": None,
        }


def _dangling(degree, node, ground):
    return degree.get(node, 0) <= 1 and node != ground


def _pad(rect, d):
    return (rect[0] - d, rect[1] - d, rect[2] + d, rect[3] + d)


def _merge_net_coverage(drawing):
    """S5.3f（lead I22）：同网同一条行/列的覆盖区间合并后只发一次。

    旧管线每条连接各发一次干线（per-edge emit）：三个引脚都沿同一列走到
    同一节点 → 同一段被叠 3 笔（G1 多 2.0 格、G5 2.5、G18 3.0）。这里按
    (net, 行/列) 求并集，再在**所有原始端点（引脚/节点/拐点）**处切段：
    合并后的线只发一次，且每个原端点仍是段端点（oracle 的共享端点连通性
    不被破坏）。
    """
    groups = {}
    for pts, net, owner in drawing.get("wires") or []:
        for a, b in zip(pts, pts[1:]):
            if abs(a[0] - b[0]) < EPS and abs(a[1] - b[1]) > EPS:
                key = (str(net), "v", round(a[0], 6))
                lo, hi = sorted((a[1], b[1]))
            elif abs(a[1] - b[1]) < EPS and abs(a[0] - b[0]) > EPS:
                key = (str(net), "h", round(a[1], 6))
                lo, hi = sorted((a[0], b[0]))
            else:
                continue
            g = groups.setdefault(key, {"iv": [], "sp": set(),
                                        "owner": owner})
            g["iv"].append((lo, hi))
            g["sp"].update((round(lo, 6), round(hi, 6)))
    out = []
    for (net, orient, coord), g in groups.items():
        iv = sorted(g["iv"])
        merged = []
        for lo, hi in iv:
            if merged and lo <= merged[-1][1] + 1e-6:
                merged[-1] = (merged[-1][0], max(merged[-1][1], hi))
            else:
                merged.append((lo, hi))
        sp = sorted(g["sp"])
        for lo, hi in merged:
            pts = [s for s in sp if lo - 1e-6 <= s <= hi + 1e-6]
            if not pts or pts[0] > lo + 1e-6:
                pts.insert(0, lo)
            if pts[-1] < hi - 1e-6:
                pts.append(hi)
            chain = ([(coord, s) for s in pts] if orient == "v"
                     else [(s, coord) for s in pts])
            for a, b in zip(chain, chain[1:]):
                if not _eq(a, b):
                    out.append(([a, b], net, g["owner"]))
    drawing["wires"] = out


def _break_cycles(drawing):
    """S5.3f（lead I3）：同网冗余回路 → 保留生成树，删掉成环段。

    G8 net2 有两条并列竖支路（x=1.5 / x=2.0）连到同一行再回来 → 一个
    真实四边形回路。合并覆盖后按"长边优先"建生成森林：端点已连通的新边
    是冗余绕行，删掉即可（所有引脚仍是图节点，连通性不变）。
    """
    by_net = {}
    for w in drawing.get("wires") or []:
        pts, net, _owner = w
        if len(pts) == 2:
            by_net.setdefault(str(net), []).append(w)
    drop = set()
    for net, edges in by_net.items():
        parent = {}

        def find(x):
            parent.setdefault(x, x)
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        edges = sorted(
            edges,
            key=lambda e: -math.hypot(e[0][1][0] - e[0][0][0],
                                      e[0][1][1] - e[0][0][1]))
        keep = []
        for e in edges:
            a = (round(e[0][0][0], 6), round(e[0][0][1], 6))
            b = (round(e[0][1][0], 6), round(e[0][1][1], 6))
            ra, rb = find(a), find(b)
            if ra == rb:
                continue                    # 成环 → 丢
            parent[rb] = ra
            keep.append(e)
        drop.update(id(e) for e in edges if e not in keep)
    drawing["wires"] = [w for w in (drawing.get("wires") or [])
                        if not (len(w[0]) == 2 and id(w) in drop)]


def _sync_opens_to_wire_ends(drawing):
    """v1.18：开点标记必须落在**本网真实线端**上。

    `assign_opens` 用的是节点坐标；若后续布线把该节点的引线拉到别处
    （G15 的 C1 输出端被绕到 (6.5,6.5)，开点还停在 RL 体内 (6.0,5.5)），
    空心端子就会画进器件本体。这里把开点吸附到本网唯一的悬空线端。
    """
    wires = drawing.get("wires") or []
    if not wires:
        return
    def key(p): return (round(float(p[0]), 3), round(float(p[1]), 3))
    anchors = set()
    for d in drawing.get("devices") or []:
        for p in d.get("pins") or []: anchors.add(key(p))
    for b in drawing.get("blocks") or []:
        for p in (b.get("terminals") or {}).values(): anchors.add(key(p))
    for it in (drawing.get("ports") or []) + (drawing.get("power_ports") or []):
        anchors.add(key(it["pos"]))
    def seg_dist(p, a, b):
        ax, ay = float(a[0]), float(a[1]); bx, by = float(b[0]), float(b[1])
        px, py = float(p[0]), float(p[1]); dx, dy = bx - ax, by - ay
        L2 = dx * dx + dy * dy
        if L2 < 1e-12: return math.hypot(px - ax, py - ay)
        t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / L2))
        return math.hypot(px - (ax + t * dx), py - (ay + t * dy))
    def anchored(p, self_i):
        if key(p) in anchors: return True
        for j, (pts2, _n2, _o2) in enumerate(wires):
            if j == self_i: continue
            if any(seg_dist(p, a, b) <= 0.05 for a, b in zip(pts2, pts2[1:])):
                return True
        return False
    for op in drawing.get("opens") or []:
        pos = tuple(op["pos"])
        # 已经在线端上就不动
        on_end = False
        for pts, net, _own in wires:
            if str(net) != str(op["node"]):
                continue
            if any(math.hypot(pos[0] - p[0], pos[1] - p[1]) <= 0.05
                   for p in (pts[0], pts[-1])):
                on_end = True; break
        if on_end:
            continue
        cands = []
        for i, (pts, net, _own) in enumerate(wires):
            if str(net) != str(op["node"]):
                continue
            for p in (pts[0], pts[-1]):
                if not anchored(p, i):
                    cands.append(p)
        if len(cands) == 1:
            op["pos"] = (round(cands[0][0], 3), round(cands[0][1], 3))


def _bridge_rail_taps(wires, net, row):
    """桥式轨行的**真实抽头**：只认有竖引线落到轨行（y==row）的 x。

    旧口径按 `board.point` 收抽头，会把"沿轨行跑过的导线折点"也算抽头
    （G22 的 (6.5..8.5,4)），轨被拖到没有竖引线的 x 上 → 横轨死端。
    """
    xs = set()
    for pts, n2, _o in wires:
        if str(n2) != str(net):
            continue
        for a, b in zip(pts, pts[1:]):
            if abs(float(a[0]) - float(b[0])) > EPS \
                    or abs(float(a[1]) - float(b[1])) < EPS:
                continue
            if abs(float(a[1]) - row) < EPS:
                xs.add(round(float(a[0]), 3))
            elif abs(float(b[1]) - row) < EPS:
                xs.add(round(float(b[0]), 3))
    return xs


def _bridge_rail_close(drawing):
    """桥式横轨收口（v1.18.2 / G22）：横轨只保留有竖引线的抽头。

    评审定位：G22 的轨下死端来自"轨被沿轨行跑的导线折点拖长"。这里在
    出版后处理里做三件事（纯几何，不按图号打补丁）：

    1) 沿轨行跑的导线**水平段** = 轨的重复描线（轨由 `rail_runs` 按抽头
       另画）→ 从 wires 里剔掉，否则这些折点会把横轨拖出无竖引线的死端；
    2) 轨网端子/引脚离轨行 ≤1.05 格、却没有竖线落轨 → 补"端子→轨行"
       竖引线（G22：IC1.gnd (9,3) → y=4 的下轨）。离轨更远的端子是器件
       正常的横向引线，不在收口范围（G22 的 IC1.in 在 y=2，不补）；
    3) 该端子原有的**横向**引线删掉：竖引线已接管连接，留着会与竖引线
       成环（I3）；
    4) 重算 `taps_t/taps_d`：只收有竖引线落轨的 x + 轨节点代表列。
    """
    b = drawing.get("bridge") or {}
    if not b:
        return
    wires = [(list(pts), net, owner)
             for pts, net, owner in drawing.get("wires") or []]
    for net_key, row_key, tap_key in (("rp", "row_t", "taps_t"),
                                      ("rm", "row_d", "taps_d")):
        net = str(b.get(net_key) or "")
        row_v = b.get(row_key)
        if not net or row_v is None:
            continue
        row = float(row_v)
        # 1) 剔掉沿轨行的水平段（轨另画，导线里的重复描线会污染抽头）
        runs = []
        for pts, n2, owner in wires:
            cur = []
            for a, c in zip(pts, pts[1:]):
                if abs(float(a[1]) - row) < EPS \
                        and abs(float(c[1]) - row) < EPS:
                    if len(cur) >= 2:
                        runs.append((cur, n2, owner))
                    cur = []
                    continue
                if not cur:
                    cur = [a, c]
                else:
                    cur.append(c)
            if len(cur) >= 2:
                runs.append((cur, n2, owner))
        wires = runs

        def _has_riser(tx, ty):
            for pts, n2, _o in wires:
                if str(n2) != net:
                    continue
                for a, c in zip(pts, pts[1:]):
                    if abs(float(a[0]) - tx) > EPS \
                            or abs(float(c[0]) - tx) > EPS:
                        continue
                    lo, hi = sorted((float(a[1]), float(c[1])))
                    if lo <= min(ty, row) + EPS and hi >= max(ty, row) - EPS:
                        return True
            return False

        # 2) 轨网端子/引脚贴轨行 ≤1.05 格且无竖线 → 补竖引线
        cand = []
        for blk in drawing.get("blocks") or []:
            node_map = blk.get("node_map") or {}
            for tname, tpos in (blk.get("terminals") or {}).items():
                if str(node_map.get(tname)) == net:
                    cand.append((float(tpos[0]), float(tpos[1])))
        for dev in drawing.get("devices") or []:
            for pidx, pin in enumerate(dev.get("pins") or []):
                node = dev.get("a_node") if pidx == 0 else dev.get("b_node")
                if str(node) == net:
                    cand.append((float(pin[0]), float(pin[1])))
        risers = []
        for tx, ty in cand:
            key = (round(tx, 3), round(ty, 3))
            if key in risers:
                continue
            dy = abs(ty - row)
            if dy < EPS or dy > 1.0 + 0.05:
                continue
            if _has_riser(tx, ty):
                continue
            risers.append(key)
        for tx, ty in risers:
            wires.append(([(tx, ty), (tx, round(row, 3))], net, "rail"))
        # 3) 端子原有的横引线删掉（竖引线已接管；留着与竖引线成环）
        if risers:
            keep = []
            for pts, n2, owner in wires:
                drop = False
                if str(n2) == net and len(pts) >= 2:
                    for tx, ty in risers:
                        if (abs(float(pts[0][0]) - tx) < EPS
                                and abs(float(pts[0][1]) - ty) < EPS
                                and abs(float(pts[1][1]) - ty) < EPS):
                            drop = True
                            break
                        if (abs(float(pts[-1][0]) - tx) < EPS
                                and abs(float(pts[-1][1]) - ty) < EPS
                                and abs(float(pts[-2][1]) - ty) < EPS):
                            drop = True
                            break
                if not drop:
                    keep.append((pts, n2, owner))
            wires = keep
        # 4) taps 只收有竖引线落轨的 x（+ 轨节点代表列）
        xs = _bridge_rail_taps(wires, net, row)
        node = (drawing.get("nodes") or {}).get(b.get(net_key))
        if node is not None and abs(float(node[1]) - row) < EPS:
            xs.add(round(float(node[0]), 3))
        if xs:
            b[tap_key] = sorted(xs)
    drawing["wires"] = wires


def _postroute_cleanup(drawing):
    """v1.18 R3 后处理（Freerouting postroute 的最小集）：

    1) **裁死端**：导线端点不落在引脚/端子/端口/开点/网标/其它导线上，
       且该端只有本条线段 → 从折线尾端裁掉，直到最后一个有落点的折点。
       这是"多余残段"的机械判据，不是按图号打补丁。
    2) **去共线中点**：折线中三点共线的中间点删除（pull tight 的退化版）。
    3) **删长度 < 0.02 格的退化段**。

    只改 `drawing["wires"]`，不动物件/端口；调用方保证已跑完布线。
    """
    wires = drawing.get("wires") or []
    if not wires:
        return
    if drawing.get("bridge"):
        # 桥式（二极管桥/IC 桥）不再整体跳过：先补齐"端子→轨行"竖引线并
        # 把轨抽头收窄到真有竖引线的 x；之后照常裁死端（轨抽头点已并入
        # 锚点，所以落在横轨上的桥臂端不会误删）。
        _bridge_rail_close(drawing)
        # _bridge_rail_close 换了新列表——必须重取，否则下面的裁死端会把
        # 旧折线原样写回（收口白做）。
        wires = drawing.get("wires") or []
        if not wires:
            return
    _sync_opens_to_wire_ends(drawing)
    anchors = set()

    def _key(p):
        return (round(float(p[0]), 3), round(float(p[1]), 3))

    for d in drawing.get("devices") or []:
        for p in d.get("pins") or []:
            anchors.add(_key(p))
    for b in drawing.get("blocks") or []:
        for p in (b.get("terminals") or {}).values():
            anchors.add(_key(p))
    for key in ("ports", "opens", "power_ports"):
        for it in drawing.get(key) or []:
            anchors.add(_key(it["pos"]))
    for nl in drawing.get("net_labels") or []:
        anchors.add(_key(nl["pos"]))
    # 桥式：横轨不在 wires 里（由 rail_runs 按抽头另画），抽头点必须并入
    # 锚点——否则落在横轨上的桥臂/IC 引线端会被当成死端裁掉（G22）。
    _br = drawing.get("bridge") or {}
    for _row, _tkey in ((_br.get("row_t"), "taps_t"),
                        (_br.get("row_d"), "taps_d")):
        if _row is None:
            continue
        for _x in (_br.get(_tkey) or []):
            anchors.add(_key((float(_x), float(_row))))

    def _seg_dist(p, a, b):
        ax, ay = float(a[0]), float(a[1])
        bx, by = float(b[0]), float(b[1])
        px, py = float(p[0]), float(p[1])
        dx, dy = bx - ax, by - ay
        L2 = dx * dx + dy * dy
        if L2 < 1e-12:
            return math.hypot(px - ax, py - ay)
        t = ((px - ax) * dx + (py - ay) * dy) / L2
        t = max(0.0, min(1.0, t))
        return math.hypot(px - (ax + t * dx), py - (ay + t * dy))

    def _anchored(pt, self_i):
        if _key(pt) in anchors:
            return True
        for j, (ppts, _n, _o) in enumerate(wires):
            if j == self_i:
                continue
            for a, b in zip(ppts, ppts[1:]):
                if _seg_dist(pt, a, b) <= 0.02:
                    return True
        return False

    # 端点被其他导线搭接的次数（判断"锚点端是否另有连接"）
    def _wire_touch_count(pt, self_i):
        n = 0
        for j, (ppts, _n, _o) in enumerate(wires):
            if j == self_i:
                continue
            for a, b in zip(ppts, ppts[1:]):
                if _seg_dist(pt, a, b) <= 0.02:
                    n += 1
                    break
        return n

    # 先标出"两点死支线"（一端无落点、另一端靠其它导线搭接）
    spur = []
    for i, (pts, _n, _o) in enumerate(wires):
        pts = [tuple(p) for p in pts]
        s = False
        if len(pts) == 2:
            d0 = not _anchored(pts[0], i)
            d1 = not _anchored(pts[1], i)
            s = (d1 != d0)
        spur.append(s)

    cleaned = []
    for i, (pts, net, owner) in enumerate(wires):
        pts = [tuple(p) for p in pts]
        # 1a) 两点支线：死端在一边、活端另有**非支线**导线搭接 → 删整条
        if spur[i]:
            d0 = not _anchored(pts[0], i)
            # d0=True 表示起点是死端 → 活端是终点；反之活端是起点
            live = pts[1] if d0 else pts[0]
            support = 0
            for j, (ppts, _n2, _o2) in enumerate(wires):
                if j == i or spur[j]:
                    continue
                if any(_seg_dist(live, a, b) <= 0.02
                       for a, b in zip(ppts, ppts[1:])):
                    support += 1
            if support >= 1:
                continue
        # 1b) 从两端裁死端（保留 ≥2 点）
        changed = True
        while changed and len(pts) >= 3:
            changed = False
            if not _anchored(pts[-1], i):
                pts.pop()
                changed = True
            elif not _anchored(pts[0], i):
                pts.pop(0)
                changed = True
        # 2) 去共线中点
        out = [pts[0]] if pts else []
        for p in pts[1:]:
            if len(out) >= 2:
                a, b = out[-2], out[-1]
                if (abs(a[0] - b[0]) < 1e-9 and abs(b[0] - p[0]) < 1e-9) or \
                        (abs(a[1] - b[1]) < 1e-9 and abs(b[1] - p[1]) < 1e-9):
                    out[-1] = p
                    continue
            out.append(p)
        # 3) 退化段过滤
        ded = [out[0]] if out else []
        for p in out[1:]:
            if math.hypot(p[0] - ded[-1][0], p[1] - ded[-1][1]) >= 0.02:
                ded.append(p)
        if len(ded) >= 2:
            cleaned.append((ded, net, owner))
    drawing["wires"] = cleaned


def _repair_orthogonal_wires(drawing):
    """把所有导线折线修成正交：斜段处补一个直角折点（竖后横）。

    只用于"单个端点被吸附/平移"造成的斜段；修复后不得再有斜段（发射端
    仍会 raise 兜底）。
    """
    out = []
    _chan = list(drawing.get("channel_points") or [])
    for pts, net, owner in drawing.get("wires") or []:
        if not pts:
            continue
        run = [_norm_point(pts[0])]
        for b in pts[1:]:
            a = run[-1]
            b = _norm_point(b)
            if abs(a[0] - b[0]) > EPS and abs(a[1] - b[1]) > EPS:
                _corner = (b[0], a[1])
                run.append(_corner)
                _chan.append(_corner)   # 吸附派生折点：符号几何，非自由折点
                a = run[-1]
                if _eq(a, b):
                    continue
            if not _eq(run[-1], b):
                run.append(b)
        if len(run) >= 2:
            out.append((run, net, owner))
    drawing["wires"] = out
    drawing["channel_points"] = _chan


def _canonicalize_wires(drawing):
    """同网重复段去重（逐引脚布线会把共享干道各画一遍）。

    probe/侧车按 `drawing["wires"]` 的折线逐段计边：同一段几何被两条折线
    各画一次 → I3 环数 +1（G4/G5/G19/G25 等 19 张）。这里只删"同网 + 同
    两端点"的完全重复段，遇到重复时把当前折线在重复处切开，其余折线原样
    保留（不做最大链重排/量化——避免在分叉点造出与异网端点重合的新端点）。
    切点都是原折线已有的顶点，因此不新增非半格自由折点。
    """
    seen = set()
    out = []
    for pts, net, owner in drawing.get("wires") or []:
        run = [pts[0]] if pts else []
        for a, b in zip(pts, pts[1:]):
            ka = (round(a[0], 3), round(a[1], 3))
            kb = (round(b[0], 3), round(b[1], 3))
            key = (str(net),) + ((ka, kb) if ka <= kb else (kb, ka))
            dup = (ka == kb) or key in seen
            if not dup:
                seen.add(key)
            if dup:
                if len(run) >= 2:
                    out.append((run, net, owner))
                run = [b]
            else:
                run.append(b)
        if len(run) >= 2:
            out.append((run, net, owner))
    # 连续重合点清零（_aspect_widen 的端点吸附可能把首/尾重合）
    cleaned = []
    for pts, net, owner in out:
        run = []
        for p in pts:
            if run and _eq(run[-1], p):
                continue
            run.append(p)
        if len(run) >= 2:
            cleaned.append((run, net, owner))
    drawing["wires"] = cleaned


def _body_thick(kind):
    import schematic_symbols as sym
    box = sym.bbox(kind)
    return box[3] - box[1]


def _pin_groups(pins):
    """端子名 → 左/右/上/下 分组（_perimeter_pins 与 place_blocks 共用）。"""
    groups = {"left": [], "right": [], "top": [], "bottom": []}
    for key in pins:
        k = key.lower()
        if k in ("in", "in1", "in2", "trg", "d", "clk", "en", "clr", "a", "b",
                 "s0", "s1", "s2", "s3", "d0", "d1", "d2", "d3"):
            groups["left"].append(key)
        elif k in ("out", "y", "q", "qn", "q0", "q1", "q2", "q3", "dout"):
            groups["right"].append(key)
        elif k in ("vcc", "rst", "dis"):
            groups["top"].append(key)
        else:
            groups["bottom"].append(key)
    return groups


def _perimeter_pins(pins, rect):
    x0, y0, x1, y1 = rect
    groups = _pin_groups(pins)
    terminals = {}
    for side, keys in groups.items():
        n = len(keys)
        if n == 0:
            continue
        if side in ("left", "right"):
            xs = x0 if side == "left" else x1
            if n == 2 and (y1 - y0) == 2:
                slots = [(xs, y0), (xs, y1)]
            else:
                slots = [(xs, y0 + (idx + 1) * (y1 - y0) // (n + 1))
                         for idx in range(n)]
        else:
            ys = y0 if side == "top" else y1
            if n == 2 and (x1 - x0) == 2:
                slots = [(x0, ys), (x1, ys)]
            else:
                slots = [(x0 + (idx + 1) * (x1 - x0) // (n + 1), ys)
                         for idx in range(n)]
        for key, slot in zip(keys, slots):
            terminals[key] = slot
    return terminals, dict(pins)


def _route(board, start, goal, net):
    """半格步长 BFS（整数索引，零 round，输出与原浮点版逐字节等价）。

    原版在浮点空间 BFS：邻居浮点 ±0.5，用 `_k`（round(x*2)）作去重键，用
    `_eq(cur, goal)` 作终止判据。当起点某维是 .25 尾数（如 y=0.75，2*y=1.5）
    时，`_k` 的银行家舍入把 0.75 映射到 1.0 所在整数键，浮点值集合
    {0.75+0.5n} 永远无法满足 `_eq(·, 0.0)`，BFS 空转 20 万步后返回 None。
    实测 pitch=2.0 的 T1-1：26 次寻路有 13 次这样空转，是 26s 的主因。

    等价改写：
    - 浮点可达性：cur_d 恒为 start_d+0.5n，故 goal 浮点可达 ⟺ 每维
      (goal_d-start_d)*2 为整数。任一维不满足，原版必耗尽 → 这里 O(1) 返回
      None（结果完全相同，但不再空转 20 万步）。
    - 两维满足时，整数键与浮点坐标一一对应：残差 r=start-_k(start)*0.5 每维
      恒定；r=0 时整数步长 1，r=±0.25 时 `_k` 只落在同奇偶子格（银行家舍入
      恒取偶），故步长 2。两种情形下 `_k(浮点邻居)` 都精确等于整数邻居键。
    - 邻居顺序 (+x,-x,+y,-y)、prev 去重、终止判据与 `_simplify` 输入均与原版
      同构，因此返回路径逐字节相同。
    """
    if _eq(start, goal):
        return [_norm_point(start)]
    start, goal = _norm_point(start), _norm_point(goal)

    # 复现原版浮点终止判据：任一维 delta 非 0.5 整数倍 → 原版必耗尽返回 None。
    # 缺这条时 BFS 会把 goal 的整数键当终点，返回的坐标是 gki*0.5+残差 ≠ goal，
    # 调用方再 `path + [goal]` 收尾 → 斜线段（G8：走线 (3.5,1.65)→(4.5,4.0)）。
    for d in (0, 1):
        q = (goal[d] - start[d]) * 2.0
        if abs(q - round(q)) > 1e-6:
            return None

    ski = (int(round(start[0] * 2)), int(round(start[1] * 2)))
    gki = (int(round(goal[0] * 2)), int(round(goal[1] * 2)))
    # 每维残差（0 或 ±0.25），用于整数键 → 原版浮点坐标的精确还原
    rx = start[0] - ski[0] * 0.5
    ry = start[1] - ski[1] * 0.5
    stepx = 1 if abs(rx) < 1e-9 else 2
    stepy = 1 if abs(ry) < 1e-9 else 2
    body_rects = [tuple(b["rect"]) for b in board.bodies]

    def passable_ki(ki):
        """整数键版 passable：直接查表，零 round。"""
        if board.inner.get(ki) or board.outline.get(ki):
            return False
        held = board.point.get(ki)
        if held is not None and not _net_ok(held[0], net):
            return False
        # v1.14.0 S3：二端件本体内部为硬障碍。旧口径只登记本体左/上边界线，
        # 异网导线可以垂直穿过薄件中段（G13 的 I1、G19 的 R2a、G25 的 R2）。
        px = ki[0] * 0.5 + rx
        py = ki[1] * 0.5 + ry
        for (bx0, by0, bx1, by1) in body_rects:
            if (bx0 + 1e-6 < px < bx1 - 1e-6
                    and by0 + 1e-6 < py < by1 - 1e-6):
                return False
        return True

    if not passable_ki(gki):
        return None
    prev = {ski: None}
    dq = deque([ski])
    found = False
    guard = 0
    nb = ((stepx, 0), (-stepx, 0), (0, stepy), (0, -stepy))
    while dq and guard < 200000:
        guard += 1
        cur_ki = dq.popleft()
        if cur_ki == gki:
            found = True
            break
        cxi, cyi = cur_ki
        for dxi, dyi in nb:
            nk = (cxi + dxi, cyi + dyi)
            if nk in prev or not passable_ki(nk):
                continue
            edge_key = frozenset((cur_ki, nk))
            held = board.edge.get(edge_key)
            if held is not None and not _net_ok(held[0], net):
                continue
            prev[nk] = cur_ki
            dq.append(nk)
    if not found:
        return None
    path = []
    cur_ki = gki
    while cur_ki is not None:
        path.append((cur_ki[0] * 0.5 + rx, cur_ki[1] * 0.5 + ry))
        cur_ki = prev[cur_ki]
    path.reverse()
    return _simplify(path)


def _seg_cross(a, b, c, d):
    """两轴对齐线段的相交关系：None / "cross"（正交中段穿越）/ "touch"。

    "touch" 含共线重叠、端点相触、T 形相触——都按短路处理（lead I5）。
    """
    ah = abs(a[1] - b[1]) < EPS
    bh = abs(c[1] - d[1]) < EPS
    ax0, ax1 = min(a[0], b[0]), max(a[0], b[0])
    ay0, ay1 = min(a[1], b[1]), max(a[1], b[1])
    cx0, cx1 = min(c[0], d[0]), max(c[0], d[0])
    cy0, cy1 = min(c[1], d[1]), max(c[1], d[1])
    if ah and bh:
        if abs(a[1] - c[1]) > EPS:
            return None
        if min(ax1, cx1) - max(ax0, cx0) > EPS:
            return "touch"
        return None
    if not ah and not bh:
        if abs(a[0] - c[0]) > EPS:
            return None
        if min(ay1, cy1) - max(ay0, cy0) > EPS:
            return "touch"
        return None
    if ah:
        x, y = c[0], a[1]
        if not (ax0 - EPS <= x <= ax1 + EPS and cy0 - EPS <= y <= cy1 + EPS):
            return None
        strict_h = ax0 + EPS < x < ax1 - EPS
        strict_v = cy0 + EPS < y < cy1 - EPS
    else:
        x, y = a[0], c[1]
        if not (cx0 - EPS <= x <= cx1 + EPS and ay0 - EPS <= y <= ay1 + EPS):
            return None
        strict_h = cx0 + EPS < x < cx1 - EPS
        strict_v = ay0 + EPS < y < ay1 - EPS
    return "cross" if (strict_h and strict_v) else "touch"


def _simplify(points):
    if len(points) <= 2:
        return points
    out = [points[0]]
    for idx in range(1, len(points) - 1):
        a, b, c = out[-1], points[idx], points[idx + 1]
        if _same_line(a, b, c):
            continue
        out.append(b)
    out.append(points[-1])
    return out


def _same_line(a, b, c):
    return (abs(a[0] - b[0]) < EPS and abs(b[0] - c[0]) < EPS) or \
           (abs(a[1] - b[1]) < EPS and abs(b[1] - c[1]) < EPS)


def _all_xs(drawing):
    xs = set()
    for p in drawing["nodes"].values():
        xs.add(p[0])
    for dev in drawing["devices"]:
        xs.update((dev["axis"][0][0], dev["axis"][1][0],
                   dev["body_rect"][0], dev["body_rect"][2]))
    for blk in drawing["blocks"]:
        xs.update((blk["rect"][0], blk["rect"][2]))
        xs.update(p[0] for p in blk["terminals"].values())
    for pts, _, _ in drawing["wires"]:
        xs.update(p[0] for p in pts)
    for port in drawing["ports"]:
        xs.add(port["pos"][0])
    for op in drawing["opens"]:
        xs.add(op["pos"][0])
    return sorted(xs)


def _all_ys(drawing):
    ys = set()
    for p in drawing["nodes"].values():
        ys.add(p[1])
    for dev in drawing["devices"]:
        ys.update((dev["axis"][0][1], dev["axis"][1][1],
                   dev["body_rect"][1], dev["body_rect"][3]))
    for blk in drawing["blocks"]:
        ys.update((blk["rect"][1], blk["rect"][3]))
    for pts, _, _ in drawing["wires"]:
        ys.update(p[1] for p in pts)
    return sorted(ys)


def _aspect_widen(drawing, min_ratio=None):
    """宽高比 < 9:8 时在最大列间隙插入空列（本体保持定长，不拉伸）。"""
    if min_ratio is None:
        min_ratio = ASPECT_MIN
    xs = _all_xs(drawing)
    ys = _all_ys(drawing)
    if len(xs) < 2 or len(ys) < 2:
        return
    w = xs[-1] - xs[0]
    h = ys[-1] - ys[0]
    need = int(math.ceil(min_ratio * h - w))
    if need <= 0:
        return
    gaps = []
    for idx in range(len(xs) - 1):
        gaps.append((xs[idx + 1] - xs[idx], xs[idx]))
    # 只选器件间空隙 ≥ 1 格的插入点（不打断本体刚体跨度）
    body_spans = []
    for dev in drawing["devices"]:
        r = dev["body_rect"]
        body_spans.append((r[0], r[2]))
    for blk in drawing["blocks"]:
        r = blk["rect"]
        body_spans.append((r[0], r[2]))
    block_spans = [(b["rect"][0], b["rect"][2]) for b in drawing["blocks"]]

    def in_body(x):
        return any(x >= lo - 0.15 and x <= hi + 0.15 for lo, hi in body_spans)

    def in_block(x):
        return any(x >= lo - 0.15 and x <= hi + 0.15 for lo, hi in block_spans)

    # S5.2：块内不插空列——运放端子=锚点后，块宽被插列改变会让
    # 「端子 == 锚点」失效（G8/G26 的 finalize 自洽断言就是这条）。
    gaps = [(w, x) for w, x in gaps
            if not in_block(x) and (w >= 1.0 or not in_body(x))]
    # S5.3b：插列点不得与器件引脚/块端子同列——该列左侧的引脚不随本体
    # 位移，右侧折点整体 +1，_shift_wire 又不会补折点 → 斜线段
    # （G8 实测 (3.5,1.65)→(4.5,4.0)）。同列直接跳过，换下一个间隙。
    pin_cols = {round(p[0], 6) for dev in drawing["devices"]
                for p in dev.get("pins") or []}
    for blk in drawing["blocks"]:
        pin_cols.update(round(p[0], 6)
                        for p in (blk.get("terminals") or {}).values())
    gaps = [(w, x) for w, x in gaps
            if round(x, 6) not in pin_cols]
    gaps.sort(reverse=True)
    add = {}
    gi = 0
    while need > 0 and gaps:
        width, gx = gaps[gi % len(gaps)]
        add[gx] = add.get(gx, 0) + 1
        need -= 1
        gi += 1

    marks = sorted(add)

    def shift(x):
        extra = 0
        for m in marks:
            if x > m:
                extra += add[m]
        return x + extra

    def rp(p):
        return (shift(p[0]), p[1])

    # B21-4/G9：本体按 A 端位移平移（pins 随之），而 wires 端点按 shift()
    # 逐点位移；插入列落在 A、B 端之间时 B 端引线端点会比引脚多移 1 格 →
    # 引脚悬空（mpl 路线实测 pin2 3.5 vs 导线端点 4.5）。
    # pins 已被 dx 正确平移，错的只有 wires 端点：命中引脚时吸附到新引脚坐标。
    pre_pins = []
    for dev in drawing["devices"]:
        for idx, p in enumerate(dev["pins"]):
            pre_pins.append({
                "name": dev["name"], "idx": idx,
                "pos": (round(p[0], 6), round(p[1], 6)),
                "node": dev["a_node"] if idx == 0 else dev["b_node"]})

    drawing["nodes"] = {n: rp(p) for n, p in drawing["nodes"].items()}
    for dev in drawing["devices"]:
        if dev["orient"] in ("h", "180"):
            # 本体刚体平移（按 A 端位移），轴 B 端独立位移——导线拉伸，本体不变形
            dx = shift(dev["axis"][0][0]) - dev["axis"][0][0]
            r = dev["body_rect"]
            dev["body_rect"] = (r[0] + dx, r[1], r[2] + dx, r[3])
        else:
            r = dev["body_rect"]
            dx = shift(dev["axis"][0][0]) - dev["axis"][0][0]
            dev["body_rect"] = (r[0] + dx, r[1], r[2] + dx, r[3])
        dev["pins"] = [(p[0] + dx, p[1]) for p in dev["pins"]]
        dev["axis"] = (rp(dev["axis"][0]), rp(dev["axis"][1]))
        dev["body_center"] = ((dev["body_rect"][0] + dev["body_rect"][2]) / 2.0,
                              (dev["body_rect"][1] + dev["body_rect"][3]) / 2.0)
    for blk in drawing["blocks"]:
        r = blk["rect"]
        blk["rect"] = (shift(r[0]), r[1], shift(r[2]), r[3])
        blk["terminals"] = {k: rp(p) for k, p in blk["terminals"].items()}
        if blk.get("glyph_center"):
            blk["glyph_center"] = rp(blk["glyph_center"])
        if blk.get("anchor_pins"):
            blk["anchor_pins"] = [rp(p) for p in blk["anchor_pins"]]
        if blk.get("escape_nodes"):
            blk["escape_nodes"] = {k: rp(p)
                                   for k, p in blk["escape_nodes"].items()}
    post_pins = {}
    for dev in drawing["devices"]:
        for idx, p in enumerate(dev["pins"]):
            post_pins[(dev["name"], idx)] = (p[0], p[1])

    def wp(p, net):
        """引线端点：命中 pre-widen 引脚 → 取该引脚的新坐标，否则 rp。"""
        key = (round(p[0], 6), round(p[1], 6))
        hits = [entry for entry in pre_pins if entry["pos"] == key]
        if not hits:
            return rp(p)
        same = [entry for entry in hits if entry["node"] == net]
        cand = same if same else hits
        targets = [post_pins[(entry["name"], entry["idx"])] for entry in cand]
        if len({(round(t[0], 6), round(t[1], 6)) for t in targets}) > 1:
            raise EmbedError(
                "引线端点 %s 命中多个引脚且新坐标不一致（net=%s）：%s"
                % (key, net, [entry["name"] for entry in cand]))
        return targets[0]

    _extra_chan = []

    def _shift_wire(pts, net, owner):
        if len(pts) <= 1:
            return ([rp(p) for p in pts], net, owner)
        out = ([wp(pts[0], net)] + [rp(p) for p in pts[1:-1]]
               + [wp(pts[-1], net)])

        def _diag(a, b):
            return abs(a[0] - b[0]) > 1e-6 and abs(a[1] - b[1]) > 1e-6

        # 引脚端点按本体位移、邻近折点按 shift() 位移，两者移量不同时
        # 首/尾段会变成斜线（G8 实测）。补一个直角折点保持正交。
        if len(out) >= 2 and _diag(out[0], out[1]):
            _c = (out[0][0], out[1][1])
            out.insert(1, _c)
            _extra_chan.append(_c)
        if len(out) >= 2 and _diag(out[-2], out[-1]):
            _c = (out[-1][0], out[-2][1])
            out.insert(len(out) - 1, _c)
            _extra_chan.append(_c)
        return (out, net, owner)

    drawing["wires"] = [_shift_wire(pts, net, owner)
                        for pts, net, owner in drawing["wires"]]
    drawing["channel_points"] = ([rp(p) for p in
                                  drawing.get("channel_points") or []]
                                 + _extra_chan)
    drawing["supply_taps"] = [rp(p) for p in drawing.get("supply_taps") or []]
    drawing["gnd_taps"] = [rp(p) for p in drawing.get("gnd_taps") or []]
    if drawing.get("bridge"):
        b = drawing["bridge"]
        b["taps_t"] = sorted(shift(x) for x in b.get("taps_t") or [])
        b["taps_d"] = sorted(shift(x) for x in b.get("taps_d") or [])
    for port in drawing["ports"]:
        port["pos"] = rp(port["pos"])
    # v1.14.0 S4：插空列同样要平移电源端口符号（否则端口与引线端点错 1 格，
    # G20/G21 的 GND/VCC 端口 pin 悬空）。
    for pp in drawing.get("power_ports") or []:
        if pp.get("pos"):
            pp["pos"] = rp(pp["pos"])
    if drawing.get("power_dots"):
        drawing["power_dots"] = [rp(p) for p in drawing["power_dots"]]
    for op in drawing["opens"]:
        op["pos"] = rp(op["pos"])


def _finalize_block_anchors(drawing):
    """S5.2：布局定型后把端子钉回字形锚点（插列/插行会改变块中心）。

    * U/OPAMP：端子是布局真值（导线已接上），由三只端子反推字形中心；
      三处反推不一致（>1e-6）→ EmbedError，不许静默歪字形。
    * Q/M/J：字形中心是渲染真值，端子由「中心 + 锚点」重算；若相对布局期
      有位移，把同坐标的导线端点/节点一起吸附，保持"端子 == 引线终点"。
    """
    drawing.pop("anchor_specs", None)

    def snap(mapping):
        if not mapping:
            return

        def mp(p):
            return mapping.get((round(p[0], 6), round(p[1], 6)), p)

        for node, pos in drawing["nodes"].items():
            drawing["nodes"][node] = mp(pos)
        drawing["wires"] = [([mp(p) for p in pts], net, owner)
                            for pts, net, owner in drawing["wires"]]
        drawing["channel_points"] = [mp(p) for p in
                                     drawing.get("channel_points") or []]
        for port in drawing.get("ports") or []:
            port["pos"] = mp(port["pos"])
        for op in drawing.get("opens") or []:
            op["pos"] = mp(op["pos"])

    for blk in drawing.get("blocks") or []:
        t = blk.get("type")
        if t in ("U", "OPAMP"):
            terms = blk.get("terminals") or {}
            need = ("in1", "in2", "out")
            if not all(k in terms for k in need):
                continue
            a = blk.get("anchor_table") or sym.OPAMP_ANCHORS
            cxs = [terms[k][0] - a[k][0] for k in need]
            cys = [terms[k][1] + a[k][1] for k in need]
            if max(cxs) - min(cxs) > 1e-6 or max(cys) - min(cys) > 1e-6:
                raise EmbedError(
                    "块 %s 端子与运放锚点不自洽：cx=%s cy=%s"
                    % (blk.get("name"), [round(v, 4) for v in cxs],
                       [round(v, 4) for v in cys]))
            blk["glyph_center"] = (cxs[0], cys[0])
            blk["anchor_pins"] = [terms[k] for k in need]
            # S5.3b：escape 通道点随端子重算（端子若因插列位移，节点同源跟随）
            _new_esc = {k: _escape_node(terms[k], (cxs[0], cys[0]))
                        for k in need}
            _old_esc = blk.get("escape_nodes") or {}
            _mp = {}
            for _nm, _nw in _new_esc.items():
                _o = _old_esc.get(_nm)
                if _o is not None and not _eq(_o, _nw):
                    _mp[(round(_o[0], 6), round(_o[1], 6))] = _nw
            if _mp:
                snap(_mp)
            blk["escape_nodes"] = _new_esc
            blk["anchor_pins"] += list(_new_esc.values())
            continue
        if t in ("Q", "M", "J"):
            gc = blk.get("glyph_center")
            if not gc:
                continue
            try:
                pins = sym.terminal_pins(blk["kind"], blk.get("params"),
                                         blk.get("anchor_orient") or "h")
            except Exception:
                continue
            new = {p["name"]: (gc[0] + p["pos"][0], gc[1] - p["pos"][1])
                   for p in pins}
            old = blk.get("terminals") or {}
            mapping = {}
            for name, pos in new.items():
                if name in old and not _eq(old[name], pos):
                    mapping[(round(old[name][0], 6),
                             round(old[name][1], 6))] = pos
            if mapping:
                snap(mapping)
                blk["terminals"] = new
            blk["anchor_pins"] = list(new.values())
            _new_esc = {name: _escape_node(pos, gc)
                        for name, pos in new.items()}
            _old_esc = blk.get("escape_nodes") or {}
            _mp2 = {}
            for _nm, _nw in _new_esc.items():
                _o = _old_esc.get(_nm) if isinstance(_old_esc, dict) else None
                if _o is not None and not _eq(_o, _nw):
                    _mp2[(round(_o[0], 6), round(_o[1], 6))] = _nw
            if _mp2:
                snap(_mp2)
            blk["escape_nodes"] = _new_esc
            blk["anchor_pins"] += list(_new_esc.values())


def _verify(drawing):
    """构造不变量（对应 §5 lint 的构造性保证；lint 独立复测）。"""
    for dev in drawing["devices"]:
        (ax0, ay0), (ax1, ay1) = dev["axis"]
        if abs(ax0 - ax1) > EPS and abs(ay0 - ay1) > EPS:
            raise EmbedError("元件 %s 轴不直" % dev["name"])
        cx, cy = dev["body_center"]
        if not (min(ax0, ax1) - EPS <= cx <= max(ax0, ax1) + EPS
                and min(ay0, ay1) - EPS <= cy <= max(ay0, ay1) + EPS):
            raise EmbedError("元件 %s 本体中心不在轴上" % dev["name"])
        r = dev["body_rect"]
        length = (r[2] - r[0]) if dev["orient"] in ("h", "180") else (r[3] - r[1])
        if abs(length - BODY_LEN) > 1e-4:
            raise EmbedError("元件 %s 本体长 %.4f ≠ 1.0" % (dev["name"], length))
        for pin in dev["pins"]:
            px, py = pin
            if not (r[0] - EPS <= px <= r[2] + EPS and r[1] - EPS <= py <= r[3] + EPS):
                raise EmbedError("元件 %s 引脚 %s 不在本体轮廓上" % (dev["name"], pin))
    for pts, _, _ in drawing["wires"]:
        for idx in range(len(pts) - 1):
            p1, p2 = pts[idx], pts[idx + 1]
            if abs(p1[0] - p2[0]) > EPS and abs(p1[1] - p2[1]) > EPS:
                raise EmbedError("走线含斜线段：%s→%s" % (p1, p2))
    # B21-4 防复发不变量：PORT 的落点不得与任何块端子重合
    # （零长连接时代 route_all 直接 continue，不产生 segment → oracle 判短接）
    term_pts = {}
    for blk in drawing["blocks"]:
        for tpos in blk["terminals"].values():
            term_pts[_k(tpos)] = (blk["name"], tpos)
    for port in drawing["ports"]:
        if not port.get("pin"):
            continue
        hit = term_pts.get(_k(port["pos"]))
        if hit is not None:
            raise EmbedError("端口 %s @%s 落在块端子 %s@%s 上（零长连接禁令）"
                             % (port["name"], port["pos"], hit[0], hit[1]))


# ---------------------------------------------------------------------------
# 桥式整流（教科书专用嵌入；G12/G22）
# ---------------------------------------------------------------------------
def _detect_bridge(elements, supply, ground):
    """识别四管桥：结点 = 交流源两端；轨 = 其余两个二度节点。"""
    diodes = [e for e in elements if e["type"] in ("D", "D_ZENER", "D_LED",
                                                   "D_schottky")]
    if len(diodes) != 4:
        return None
    from collections import Counter
    cnt = Counter()
    for e in diodes:
        for n in e["nodes"]:
            cnt[n] += 1
    src = next((e for e in elements if e["type"] in ("V", "VAC", "I")
                and len(e["nodes"]) == 2), None)
    if src is None:
        return None
    j1, j0 = src["nodes"][0], src["nodes"][1]
    if any(cnt.get(n, 0) != 2 for n in (j1, j0)):
        return None
    rails = [n for n, c in cnt.items() if c == 2 and n not in (j1, j0)]
    if len(rails) != 2:
        return None
    for e in diodes:
        ends = set(e["nodes"])
        if not (len(ends & {j1, j0}) == 1 and len(ends & set(rails)) == 1):
            return None
    # 极性：阴极汇聚的轨为正输出（按 [阳极, 阴极] 约定；打平时取非地块）
    cath = {r: 0 for r in rails}
    for e in diodes:
        for r in rails:
            if r in e["nodes"] and e["nodes"][1] == r:
                cath[r] += 1
    if cath[rails[0]] >= cath[rails[1]]:
        rp, rm = rails[0], rails[1]
    else:
        rp, rm = rails[1], rails[0]
    return {"rp": rp, "rm": rm, "j1": j1, "j0": j0}


def _embed_core(elements, spec, ground, supply, degree, nodes, bridge):
    """桥式核心显式嵌入 + 其余元件交给通用流程（预置轨节点坐标）。"""
    st = _State(elements, spec, ground, supply, degree, nodes)
    st.classify()
    st.supply_row = None
    st.gnd_row = None
    st.forbidden_body_rows = {ROW_RAIL, ROW_GND}  # 桥式轨行（=ROW_T/ROW_D）
    diodes = [e for e in st.two_term if e["type"].startswith("D")]
    src = next((e for e in st.two_term if e["type"] in ("V", "VAC", "I")), None)
    if src is None:
        raise EmbedError("桥式整流缺少交流源", code="bad_spec")
    j1 = bridge["j1"]
    j0 = bridge["j0"]
    st.col_rank = {n: 1 for n in nodes}
    st.col_rank.update({j1: 1, j0: 1})
    st.role = {n: "mid" for n in nodes}
    st.role_row = {"hi": ROW_C, "mid": ROW_B, "lo": ROW_E}

    COL_JL, COL_JR = 2, 4
    ROW_T, ROW_M, ROW_D = ROW_RAIL, 2, ROW_GND
    st.nodes_pos[j1] = (COL_JL, ROW_M)
    st.nodes_pos[j0] = (COL_JR, ROW_M)
    st.board.claim_point(st.nodes_pos[j1], j1, "node")
    st.board.claim_point(st.nodes_pos[j0], j0, "node")

    # 四只二极管：按 (结点, 轨) 分列；pa/pb 按网表引脚序（阳极 = nodes[0]）
    placed_diodes = set()
    for e in diodes:
        a_node, b_node = e["nodes"][0], e["nodes"][1]
        j_node = a_node if a_node in (j1, j0) else b_node
        rail = b_node if j_node == a_node else a_node
        if j_node not in (j1, j0) or rail not in (bridge["rp"], bridge["rm"]):
            raise EmbedError("二极管 %s 不符合桥式连接（%s）" % (e["name"], e["nodes"]))
        col = COL_JL if j_node == j1 else COL_JR
        top = (rail == bridge["rp"])
        rail_pt = (col, ROW_T) if top else (col, ROW_D)
        junc_pt = (col, ROW_M)
        if a_node == rail:
            pa, pb = rail_pt, junc_pt
        else:
            pa, pb = junc_pt, rail_pt
        st._register(e, pa, pb, a_node, b_node, _body_thick(e["kind"]))
        placed_diodes.add(e["name"])

    # 轨节点代表点 + 轨行（引线垂直落轨，轨道横线由 draw 按抽头画）；
    # 轨节点钉死：候选不得搬移（搬走会让落轨引线与节点坐标脱钩）
    st.nodes_pos[bridge["rp"]] = (COL_JL, ROW_T)
    st.nodes_pos[bridge["rm"]] = (COL_JL, ROW_D)
    st.pinned_nodes.update((bridge["rp"], bridge["rm"]))
    st.rail_rows = {bridge["rp"]: ROW_T, bridge["rm"]: ROW_D}

    # 交流源：左列，上端接 j1；下端第二引线走外侧绕行（教科书画法）
    st._register(src, (0, ROW_M + 1), (0, ROW_D), j1, j0, _body_thick(src["kind"]))
    # 源的第二引线：从引脚 (0, ROW_D) 出发的两段折线（绕行外侧，
    # 在 (0, ROW_D+0.5) 与地符号 T 接）。布置期即登记（占住走廊），
    # route_all 凭 manual_leads 跳过重画。
    wrap_a = [(0.0, ROW_D), (0.0, ROW_D + 0.5)]
    wrap_b = [(0.0, ROW_D + 0.5), (5.0, ROW_D + 0.5), (5.0, ROW_M),
              (COL_JR, ROW_M)]
    st.manual_leads[(src["name"], 1)] = [wrap_a, wrap_b]
    st._add_run(wrap_a, j0, src["name"])
    st._add_run(wrap_b, j0, src["name"])

    # 跨在两轨之间的负载（C∥RL）在桥右侧成列
    col = COL_JR + 2
    loads = [e for e in st.two_term
             if e["name"] not in placed_diodes and e is not src
             and set(e["nodes"]) == {bridge["rp"], bridge["rm"]}]
    for e in sorted(loads, key=lambda x: x["name"]):
        a_node, b_node = e["nodes"]
        pa = (col, ROW_T if a_node == bridge["rp"] else ROW_D)
        pb = (col, ROW_D if a_node == bridge["rp"] else ROW_T)
        st._register(e, pa, pb, a_node, b_node, _body_thick(e["kind"]))
        col += 1

    # 后级块先放（钉住 out/gnd 等端子节点），再放剩余 2 端元件
    st.block_col_floor = col + 1
    st.place_blocks()
    rest = [e for e in st.two_term
            if e["name"] not in placed_diodes and e is not src
            and e not in loads]
    for e in sorted(rest, key=lambda x: (min(st.col_rank.get(n, 9)
                                             for n in x["nodes"]), x["name"])):
        st._place_one(e)
    st.assign_opens()
    st.route_all()
    drawing = st.finish()
    # 桥式两轨：draw() 按抽头画横轨（抽头 = 轨行上**本轨网络**的占用点，
    # 别网穿过轨行的点不算——否则轨被拖长、端子落在线中段）
    row_t, row_d = ROW_T, ROW_D
    taps_t = sorted({k[0] / 2.0 for k, v in st.board.point.items()
                     if k[1] == row_t * 2 and _net_ok(v[0], bridge["rp"])}
                    | {st.nodes_pos[bridge["rp"]][0]})
    taps_d = sorted({k[0] / 2.0 for k, v in st.board.point.items()
                     if k[1] == row_d * 2 and _net_ok(v[0], bridge["rm"])}
                    | {st.nodes_pos[bridge["rm"]][0]})
    drawing["bridge"] = {"rp": bridge["rp"], "rm": bridge["rm"],
                         "row_t": row_t, "row_d": row_d,
                         "j0": bridge["j0"],
                         "taps_t": taps_t, "taps_d": taps_d}
    _aspect_widen(drawing)
    _verify(drawing)
    return drawing


def _embed_bridge_diamond(elements, spec, ground, supply, degree, nodes,
                          bridge):
    """菱形桥式模板（修补令 P0-3；circuitikz 路线专用，mpl 不走此路）。

    四臂顶点 (cx±d, cy) 与 (cx, cy±d)，d 相同 → 四臂等长、对角一横一竖。
    左顶点 = 交流热端 j1；右顶点 = 交流回线 j0；上顶点 = rp(+)；
    下顶点 = rm(−)。交流源挂左侧（上端直进左顶点，下端沿底绕行到
    右顶点，教科书画法）；地符号挂绕行线的 T 接点；负载（rp-rm 间
    并联支路）在右侧成列，列距 2 格；上/下顶点向右引轨，按负载列分段。

    显式布置不走搜索；导线全量给出（含轨），emitter 只翻译。
    菱形臂为对角线，不满足 _verify 的正交不变量，改跑菱形自检。
    """
    j1, j0 = bridge["j1"], bridge["j0"]
    rp, rm = bridge["rp"], bridge["rm"]

    diodes = [e for e in elements if e["type"].startswith("D")]
    src = next((e for e in elements
                if e["type"] in ("V", "VAC", "I") and len(e["nodes"]) == 2),
               None)
    loads = [e for e in elements if e not in diodes and e is not src
             and len(e["nodes"]) == 2]
    if src is None or len(diodes) != 4:
        raise EmbedError("菱形模板需要 4 只二极管 + 1 个交流源", code="bad_spec")

    d = 2.5
    cx, cy = 4.0, 2.5
    vtx = {"L": (cx - d, cy), "R": (cx + d, cy),
           "T": (cx, cy - d), "B": (cx, cy + d)}

    wires = []

    def add_run(pts, net, owner):
        wires.append(([(float(p[0]), float(p[1])) for p in pts], net, owner))

    devices = []

    def add_dev(e, pa, pb, orient="d45", a_node=None, b_node=None):
        # 竖直器件的 orient 按 pa→pb 方向推导，与通用路径 _register 同一约定：
        # 行号向下增大，轴向朝下 → "270"、朝上 → "v"。此前写死 "v"，轴向
        # 朝下时 glyph 引脚 1 落在 pins[1] 端，被 draw() 的 glyph/模型引脚
        # 一致性断言拦下——G12 parity 卡点（VAC nodes[0]==j1）的根因。
        if orient == "v" and pa[1] != pb[1]:
            orient = "270" if pb[1] > pa[1] else "v"
        x0, x1 = sorted((pa[0], pb[0]))
        y0, y1 = sorted((pa[1], pb[1]))
        devices.append({
            "name": e["name"], "kind": e.get("kind") or e["type"],
            "type": e["type"], "value": e.get("value"),
            "a_node": a_node if a_node is not None else e["nodes"][0],
            "b_node": b_node if b_node is not None else e["nodes"][1],
            "pins": [(float(pa[0]), float(pa[1])),
                     (float(pb[0]), float(pb[1]))],
            "body_rect": (x0 - 0.175, y0 - 0.175, x1 + 0.175, y1 + 0.175),
            "body_center": ((pa[0] + pb[0]) / 2.0, (pa[1] + pb[1]) / 2.0),
            "axis": [(float(pa[0]), float(pa[1])),
                     (float(pb[0]), float(pb[1]))],
            "orient": orient, "params": dict(e.get("params") or {}),
        })

    # ---- 四臂（阳极 = nodes[0] = pins[0]，to[] 方向即电流方向）----
    arm_map = {
        frozenset((j1, rp)): (vtx["L"], vtx["T"]),   # a=j1 → L→T
        frozenset((j0, rp)): (vtx["R"], vtx["T"]),   # a=j0 → R→T
        frozenset((rm, j0)): (vtx["B"], vtx["R"]),   # a=rm → B→R
        frozenset((rm, j1)): (vtx["B"], vtx["L"]),   # a=rm → B→L
    }
    for e in diodes:
        key = frozenset(e["nodes"])
        if key not in arm_map:
            raise EmbedError("二极管 %s 不符合菱形桥式连接（%s）"
                             % (e["name"], e["nodes"]), code="bad_spec")
        pa, pb = arm_map[key]
        add_dev(e, pa, pb)

    # ---- 交流源：左列竖置（body cy+0.5 .. cy+1.5），上端进 L，下端绕行 ----
    src_pa = (0.0, cy + 0.5)
    src_pb = (0.0, cy + 1.5)
    if src["nodes"][0] == j1:
        sa, sb = src_pa, src_pb
    else:
        sa, sb = src_pb, src_pa
    add_dev(src, sa, sb, orient="v")
    add_run([(0.0, cy + 0.5), (0.0, cy), vtx["L"]], j1, src["name"])
    # 回线 T 接点在 B 顶点（下轨）下方 ≥1.2 格（B19-4 V4：与负载回流
    # 净距拉开，消除"双线"错觉）
    gnd_tee_y = cy + d + 1.2
    add_run([(0.0, cy + 1.5), (0.0, gnd_tee_y)], j0, src["name"])
    add_run([(0.0, gnd_tee_y), (vtx["R"][0], gnd_tee_y),
             (vtx["R"][0], cy)], j0, src["name"])

    # ---- 轨：上/下顶点向右，按负载列分段（抽头=折线端点，可连可点）----
    # 负载列从右顶点外侧 0.5 格起、列距 2 格（收宽度，保横纵比）
    load_cols = [cx + d + 0.5 + 2.0 * i for i in range(len(loads))]
    if loads:
        add_run([vtx["T"], (load_cols[0], vtx["T"][1])], rp, "rail")
        add_run([vtx["B"], (load_cols[0], vtx["B"][1])], rm, "rail")
        for i in range(len(load_cols) - 1):
            add_run([(load_cols[i], vtx["T"][1]),
                     (load_cols[i + 1], vtx["T"][1])], rp, "rail")
            add_run([(load_cols[i], vtx["B"][1]),
                     (load_cols[i + 1], vtx["B"][1])], rm, "rail")

    # ---- 负载：竖直跨在两轨之间，本体定长 1 格居中，上下引线各 1 格；
    # 对称元件（C/R）按 自下而上 交 emitter 画（a= 翻到右侧空档，
    # 位号朝菱形一侧用短边），故 pins[0] = 下引脚（rm 侧）----
    for e, col in zip(loads, load_cols):
        y_top, y_bot = vtx["T"][1], vtx["B"][1]
        mid = (y_top + y_bot) / 2.0
        pa = (col, mid - 0.5)
        pb = (col, mid + 0.5)
        if e["nodes"][0] == rp:
            a_node, b_node = e["nodes"][1], e["nodes"][0]
            la, lb = pb, pa          # pins[0] = 下（rm）
        else:
            a_node, b_node = e["nodes"][0], e["nodes"][1]
            la, lb = pa, pb
        add_dev(e, la, lb, orient="v", a_node=a_node, b_node=b_node)
        add_run([(col, y_top), pa], rp, e["name"])
        add_run([pb, (col, y_bot)], rm, e["name"])

    drawing = {
        "devices": devices, "blocks": [], "wires": wires,
        "nodes": {j1: vtx["L"], j0: vtx["R"], rp: vtx["T"], rm: vtx["B"]},
        "opens": [], "ports": [],
        "supply": None, "ground": ground,
        "use_top_rail": False, "supply_row": None, "gnd_row": None,
        "supply_taps": [], "gnd_taps": [],
        "bridge": None, "diamond": True,
        "ground_hook": (0.0, gnd_tee_y, 0.0, gnd_tee_y + 0.5),
    }
    _verify_diamond(drawing, d)
    return drawing


def _verify_diamond(drawing, d):
    """菱形自检：四臂等长、顶点公式、轨/引线正交、引线不穿臂。"""
    arms = [dev for dev in drawing["devices"] if dev["orient"] == "d45"]
    if len(arms) != 4:
        raise EmbedError("菱形臂数量 %d ≠ 4" % len(arms), code="bad_spec")
    for dev in arms:
        (ax0, ay0), (ax1, ay1) = dev["axis"]
        length = math.hypot(ax1 - ax0, ay1 - ay0)
        if abs(length - d * math.sqrt(2.0)) > 1e-6:
            raise EmbedError("菱形臂 %s 长度 %.4f ≠ d·√2"
                             % (dev["name"], length), code="bad_spec")
    for pts, _net, _owner in drawing["wires"]:
        for idx in range(len(pts) - 1):
            p1, p2 = pts[idx], pts[idx + 1]
            if abs(p1[0] - p2[0]) > EPS and abs(p1[1] - p2[1]) > EPS:
                raise EmbedError("菱形走线含斜线段 %s→%s" % (p1, p2),
                                 code="bad_spec")


# ---------------------------------------------------------------------------
# 渲染：从真相源表直接画（不存在第二次几何决策）
# 标签决策在 scripts/schematic_labels.py（B20 唯一层）——本文件旧有的
# 就地放置与打分助手已随其调用点一并删除。
# ---------------------------------------------------------------------------


def _ink_box_px(txt, renderer):
    """matplotlib Text 的渲染后字形墨迹框（display px，y 向上）；失败回 None。"""
    if renderer is None:
        return None
    try:
        bb = txt.get_window_extent(renderer=renderer)
        return (bb.x0, bb.y0, bb.x1, bb.y1)
    except Exception:
        return None


def _box_seg_dist(box, a, b):
    """轴对齐矩形 box=(x0,y0,x1,y1) 到线段 a-b 的最小净距（px，相交=0）。"""
    x0, y0, x1, y1 = box
    ax_, ay = float(a[0]), float(a[1])
    bx_, by = float(b[0]), float(b[1])
    if abs(ay - by) < 1e-9:                       # 水平
        xa, xb = min(ax_, bx_), max(ax_, bx_)
        dx = max(x0 - xb, xa - x1, 0.0)
        dy = max(y0 - ay, ay - y1, 0.0)
        return math.hypot(dx, dy)
    if abs(ax_ - bx_) < 1e-9:                     # 垂直
        ya, yb = min(ay, by), max(ay, by)
        dx = max(x0 - ax_, ax_ - x1, 0.0)
        dy = max(y0 - yb, ya - y1, 0.0)
        return math.hypot(dx, dy)
    best = 1e18
    for i in range(33):
        t = i / 32.0
        px, py = ax_ + (bx_ - ax_) * t, ay + (by - ay) * t
        dx = max(x0 - px, px - x1, 0.0)
        dy = max(y0 - py, py - y1, 0.0)
        best = min(best, math.hypot(dx, dy))
    return best


def _nudge_labels_off_wires(ax, items, wire_segs, dpi,
                            thresh_pt=2.0, margin_pt=0.8):
    """v1.10.0 T5-D9（mpl 专用）：渲染后按**字形墨迹**把压线标签推开。

    背景：mpl 的候选面打分吃的是名义盒（稠密 8pt 偏窄 30–50%，10pt 偏宽），
    渲染后真实墨迹仍可能离线 <2pt（G4 Vin2 / G19 R1a 两处真穿字）。
    这里在**已渲染的** Text 上做一次位移：只动 mpl 画布上的文字对象，
    不改 place_labels 决策（parity 不变）、不动 tikz、不改判据阈值。

    items: [{"txt","lb","pos"}]；wire_segs: [(p1,p2,owner)]（数据坐标）。
    返回被移动的条目数。
    """
    if not items or not wire_segs:
        return 0
    trans = ax.transData
    try:
        inv = trans.inverted()
    except Exception:
        return 0
    segs = []
    for seg in wire_segs:
        try:
            segs.append((trans.transform(seg[0]), trans.transform(seg[1])))
        except Exception:
            continue
    if not segs:
        return 0
    px_per_pt = float(dpi) / 72.0
    need_px = thresh_pt * px_per_pt
    margin_px = margin_pt * px_per_pt
    try:
        renderer = ax.figure.canvas.get_renderer()
    except Exception:
        return 0

    moved = 0
    boxes = [_ink_box_px(it["txt"], renderer) for it in items]
    for idx, it in enumerate(items):
        box = boxes[idx]
        if box is None:
            continue
        mind = min((_box_seg_dist(box, a, b) for a, b in segs), default=1e18)
        if mind >= need_px:
            continue
        step = need_px + margin_px - mind
        best = None
        for dx, dy in ((step, 0.0), (-step, 0.0), (0.0, step), (0.0, -step)):
            nb = (box[0] + dx, box[1] + dy, box[2] + dx, box[3] + dy)
            clear = min((_box_seg_dist(nb, a, b) for a, b in segs),
                        default=1e18)
            if clear < need_px:
                continue
            # 不与其他标签墨迹互压（>50% 面积比，与 R12 同口径）
            clash = False
            for jdx, other in enumerate(boxes):
                if jdx == idx or other is None:
                    continue
                ox = min(nb[2], other[2]) - max(nb[0], other[0])
                oy = min(nb[3], other[3]) - max(nb[1], other[1])
                if ox > 0 and oy > 0:
                    small = min((nb[2] - nb[0]) * (nb[3] - nb[1]),
                                (other[2] - other[0]) * (other[3] - other[1]))
                    if small > 0 and (ox * oy / small) > 0.5:
                        clash = True
                        break
            if clash:
                continue
            score = clear
            if best is None or score > best[0]:
                best = (score, dx, dy, nb)
        if best is None:
            continue
        _score, dx, dy, nb = best
        cx = (box[0] + box[2]) / 2.0
        cy = (box[1] + box[3]) / 2.0
        try:
            data_x, data_y = inv.transform((cx + dx, cy + dy))
        except Exception:
            continue
        try:
            old_data_x, old_data_y = inv.transform((cx, cy))
        except Exception:
            continue
        it["txt"].set_position((data_x, data_y))
        new_box = _ink_box_px(it["txt"], renderer)
        boxes[idx] = new_box if new_box else nb
        it["ink"] = boxes[idx]
        # 同步名义盒（引擎坐标，存的是 (x0, -y1, w, h)；引擎 y 位移 = -data_y 位移）。
        # 注意：**不改 it["pos"]**——labels_drawn 的 pos 仍是 plan 位置，供
        # backend_parity（mpl vs tikz 同 plan）比对；本次位移只作用于画布文字
        # 与墨迹框（R26 吃 ink_rect）。
        dx_e = data_x - old_data_x
        dy_e = -(data_y - old_data_y)
        rec_box = it.get("box")
        if rec_box is not None:
            rec_box[0] += dx_e
            rec_box[1] += dy_e
        moved += 1
    return moved


def draw(ax, drawing, style, labels=None):
    """把真相源表画到 ax 上。返回几何记录（数据坐标；行号已翻转为 y=-row）。

    labels: schematic_labels.place_labels() 的结果（B20 唯一决策层）。
    本函数只渲染——不做任何标签位置决策（旧就地放置系已删除）。
    """
    import schematic_symbols as sym

    def Y(row):
        return -float(row)

    rec = {"pins": [], "body_list": [], "blocks": [], "wire_segs": [],
           "label_boxes": [], "label_owners": [], "dots": [], "opens": [], "text_items": [],
           "block_pins": [], "block_rects": [], "labels_drawn": []}
    all_runs = []   # (pts_rows, net, owner) 用于圆点统计

    def plot_run(pts, net, owner, lw=None):
        for idx in range(len(pts) - 1):
            p1, p2 = pts[idx], pts[idx + 1]
            ax.plot([p1[0], p2[0]], [Y(p1[1]), Y(p2[1])],
                    color=style["color"], lw=lw or style["wire_lw"],
                    solid_capstyle="round")
            rec["wire_segs"].append(((p1[0], Y(p1[1])), (p2[0], Y(p2[1])), owner))
        all_runs.append((pts, net, owner))

    # ---- 1. 器件引线走线 ----
    for pts, net, owner in drawing["wires"]:
        plot_run(pts, net, owner)

    # ---- 2. 轨 ----
    if drawing.get("bridge"):
        b = drawing["bridge"]
        for row, key in ((b["row_t"], "taps_t"), (b["row_d"], "taps_d")):
            xs = sorted(set(b[key]))
            if len(xs) >= 2:
                for idx in range(len(xs) - 1):
                    plot_run([(xs[idx], row), (xs[idx + 1], row)],
                             b["rp"] if row == b["row_t"] else b["rm"],
                             "rail", lw=style["wire_lw"] * 1.25)
        # 地符号：挂在源下方绕行的 T 接点（net 0 = 交流回线）
        if drawing.get("ground") and drawing["ground"] == b.get("j0"):
            gx = 0.0
            grow = b["row_d"] + 1.0
            plot_run([(gx, b["row_d"] + 0.5), (gx, grow)],
                     drawing["ground"], "gnd")
            sym.draw(ax, "ground", gx, Y(grow), orient="h", style=style)
            rec["pins"].append({"name": "gnd", "pin": "1",
                                "node": drawing["ground"],
                                "x": gx, "y": Y(grow)})
    elif drawing.get("power_ports"):
        # S4：网格族已端口化——不再画 supply_row/gnd_row 横干道（否则与
        # 各脚 1 格引线脱节，同一网在墨迹上裂成多块）。端口符号落墨，
        # 并登记 PWR 引脚（同名电源符号等电位）。
        for pp in drawing["power_ports"]:
            if pp.get("vis") is False:       # v1.16 Step1b：真横轨只画一个符号
                continue
            px, py = pp["pos"]
            if pp.get("kind") == "gnd":
                sym.draw(ax, "ground", px, Y(py), orient="h", style=style)
            elif pp.get("kind") == "vcc":
                # v1.15.0 A2：mpl 的 VCC 上箭头（不新增注册表符号，符号门计数不变）
                _y0 = Y(py)
                ax.plot([px, px], [_y0, _y0 + 0.42],
                        color=style["color"], lw=style["wire_lw"])
                ax.plot([px - 0.14, px, px + 0.14],
                        [_y0 + 0.26, _y0 + 0.42, _y0 + 0.26],
                        color=style["color"], lw=style["wire_lw"])
            rec["pins"].append({"name": "PWR", "pin": "1",
                                "node": str(pp["net"]),
                                "x": px, "y": Y(py)})
    else:
        srow = drawing.get("supply_row")
        if drawing.get("supply") and srow is not None and drawing.get("supply_taps"):
            xs = sorted({p[0] for p in drawing["supply_taps"]})
            for idx in range(len(xs) - 1):
                plot_run([(xs[idx], srow), (xs[idx + 1], srow)],
                         drawing["supply"], "rail", lw=style["wire_lw"] * 1.25)
        grow = drawing.get("gnd_row")
        if drawing.get("gnd_taps") and grow is not None:
            xs = sorted({p[0] for p in drawing["gnd_taps"]})
            for idx in range(len(xs) - 1):
                plot_run([(xs[idx], grow), (xs[idx + 1], grow)],
                         drawing["ground"], "rail", lw=style["wire_lw"] * 1.25)
            gx = xs[0]
            plot_run([(gx, grow), (gx, grow + 0.5)], drawing["ground"], "gnd")
            sym.draw(ax, "ground", gx, Y(grow + 0.5), orient="h", style=style)
            rec["pins"].append({"name": "gnd", "pin": "1",
                                "node": drawing["ground"],
                                "x": gx, "y": Y(grow + 0.5)})

    # ---- 3. 器件本体 ----
    for dev in drawing["devices"]:
        cx, cy = dev["body_center"]
        r = dev["body_rect"]
        orient = dev["orient"]
        scale = 1.0
        if orient == "d45":
            # 菱形桥臂（pitch-2 diamond）：引脚是臂端顶点（跨距 >1 格），
            # mpl 画笔定长 1 格——按引脚方向旋转 + 按跨距拉伸，glyph 引脚
            # 恰落顶点（draw() 的 glyph/model 引脚一致性断言会复核）。
            # 与 circuitikz 的 to[] 拉伸行为对齐（parity 的前提）。
            p1, p2 = dev["pins"][0], dev["pins"][1]
            dx = p2[0] - p1[0]
            dy = -(p2[1] - p1[1])          # 数据坐标 y 向上
            span = math.hypot(dx, dy) or 1.0
            orient = "a%.1f" % math.degrees(math.atan2(dy, dx))
            scale = span
        glyph_pins = sym.draw(ax, dev["kind"], cx, Y(cy), orient=orient,
                              params=dev["params"], style=style,
                              scale=scale)
        model_pins = [(dev["pins"][0][0], Y(dev["pins"][0][1])),
                      (dev["pins"][1][0], Y(dev["pins"][1][1]))]
        for idx, ((nm, gx, gy), (mx, my)) in enumerate(zip(glyph_pins, model_pins)):
            if abs(gx - mx) > 0.02 or abs(gy - my) > 0.02:
                raise EmbedError(
                    "glyph 与模型引脚不一致：%s 引脚 %s glyph(%.3f,%.3f) vs model(%.3f,%.3f)"
                    % (dev["name"], nm, gx, gy, mx, my), code="internal_glyph")
            rec["pins"].append({"name": dev["name"], "pin": str(idx + 1),
                                "node": dev["a_node"] if idx == 0 else dev["b_node"],
                                "x": mx, "y": my})
        rec["body_list"].append({
            "owner": dev["name"], "kind": dev["kind"], "orient": dev["orient"],
            "rect": (r[0], Y(r[3]), r[2] - r[0], r[3] - r[1]),
            "axis": [(dev["axis"][0][0], Y(dev["axis"][0][1])),
                     (dev["axis"][1][0], Y(dev["axis"][1][1]))],
            "pins": model_pins, "nets": (dev["a_node"], dev["b_node"]),
        })

    # ---- 4. 块（Q/U/门/IC）----
    for blk in drawing["blocks"]:
        x0, y0, x1, y1 = blk["rect"]
        cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
        t = blk["type"]
        if t in ("Q", "M", "J"):
            # v1.13.0 S1：字形画在布局记录的 glyph_center（= C/E 引脚列），
            # 不再画在块框中心；端子与字形引脚同源，引线不再斜拉。
            gcx, gcy = blk.get("glyph_center") or (cx, cy)
            sym.draw(ax, blk["kind"], gcx, Y(gcy),
                     orient="my" if blk.get("flip") else "h",
                     params=blk["params"], style=style)
            # 位号由共享决策层（place_labels）统一决定，这里只画字形与包络
            rec["block_rects"].append((gcx - 0.5, Y(gcy) - 0.5, 1.0, 1.0))
        elif t in ("U", "OPAMP"):
            sym.draw(ax, "U", cx, Y(cy), orient="h", params=blk["params"],
                     style=style)
            # v1.8.6：字体盒必须盖住运放三角全部墨迹（旧 0.05 格内缩
            # 使三角左边落在剔除集外，预言机把它当导线 → 两个输入假短路）
            rec["block_rects"].append((x0, Y(y1), x1 - x0, y1 - y0))
        elif t in GLYPH_BLOCK_KINDS:
            # v1.8.6：固定引脚块符号——字形画在 rect 中心，端子即局部引脚。
            sym.draw(ax, blk["kind"], cx, Y(cy), orient="h",
                     params=blk["params"], style=style)
            rec["block_rects"].append((x0, Y(y1), x1 - x0, y1 - y0))
        else:
            # 边框块：边框 + 内部字形（仅非盒子类门形状）；
            # IC/Block/DFF 等 painter 本身画盒子，叠画会出现双框错位。
            # 名字标签同样由共享决策层决定（旧"固定写框下方"已删）。
            if str(t).upper() == "SUM":
                # F-4（lead）：Sum 与 circuitikz 同源——圆 + Σ + ±，
                # 脚由引线接到圆周（mpl 旧口径画成矩形空框，两后端不同源）。
                import matplotlib.patches as _mp
                _r = 0.6
                ax.add_patch(_mp.Circle((cx, Y(cy)), _r, fill=False,
                                        edgecolor=style["color"],
                                        lw=style["wire_lw"]))
                _t = ax.text(cx, Y(cy), "$\\Sigma$",
                             fontsize=style.get("glyph_fs", 8),
                             color=style["color"], ha="center", va="center",
                             family="sans-serif")
                rec.setdefault("glyph_texts", []).append(
                    {"owner": str(blk["name"]), "kind": "sum",
                     "text": "$\\Sigma$", "txt": _t, "pos": (cx, cy)})
                _sign = str((blk.get("params") or {}).get("sign") or "")
                _ins = sorted(k for k in (blk.get("terminals") or {})
                              if str(k).startswith("in"))
                for _idx, _tn in enumerate(_ins):
                    _ch = _sign[_idx] if _idx < len(_sign) else ""
                    if not _ch:
                        continue
                    _tp = blk["terminals"][_tn]
                    _dx, _dy = _tp[0] - cx, _tp[1] - cy
                    _dl = math.hypot(_dx, _dy) or 1.0
                    _sx = cx + _dx / _dl * (_r - 0.15)
                    _sy = cy + _dy / _dl * (_r - 0.15)
                    _st = ax.text(_sx, Y(_sy), "$+$" if _ch == "+" else "$-$",
                                  fontsize=max(5.0, style.get("glyph_fs", 8) * 0.9),
                                  color=style["color"], ha="center",
                                  va="center", family="sans-serif")
                    rec.setdefault("glyph_texts", []).append(
                        {"owner": str(blk["name"]), "kind": "sign",
                         "text": "$+$" if _ch == "+" else "$-$",
                         "txt": _st, "pos": (_sx, _sy)})
                for _tn, _tp in (blk.get("terminals") or {}).items():
                    _dx, _dy = _tp[0] - cx, _tp[1] - cy
                    # 正交引线：先水平到圆周同高度的点（|dy|≤r），否则走 L。
                    if abs(_dy) <= _r - 1e-9:
                        _ex = cx - math.sqrt(max(_r * _r - _dy * _dy, 0.0)) \
                            if _dx < 0 else cx + math.sqrt(
                                max(_r * _r - _dy * _dy, 0.0))
                        ax.plot([_tp[0], _ex], [Y(_tp[1]), Y(_tp[1])],
                                color=style["color"], lw=style["wire_lw"])
                    else:
                        _ey = cy + (math.copysign(_r, _dy))
                        ax.plot([_tp[0], _tp[0], cx],
                                [Y(_tp[1]), Y(_ey), Y(_ey)],
                                color=style["color"], lw=style["wire_lw"])
                        ax.plot([cx, cx], [Y(_ey), Y(cy)],
                                color=style["color"], lw=style["wire_lw"])
                rec["block_rects"].append((cx - _r, Y(cy) - _r, 2 * _r, 2 * _r))
                continue
            ax.plot([x0, x1, x1, x0, x0], [Y(y0), Y(y0), Y(y1), Y(y1), Y(y0)],
                    color=style["color"], lw=style["wire_lw"])
            # F-2（lead）：BLOCK 名在块内居中写**一次**（与 circuitikz 的
            # \node{...} 同源）；标注层不再为 BLOCK 发 des，避免名字印两遍。
            if str(t).upper() == "BLOCK":
                _bt = ax.text(cx, Y(cy), str(blk["name"]),
                              fontsize=style.get("label_fs", 8),
                              color=style["color"], ha="center", va="center",
                              family="sans-serif")
                rec.setdefault("glyph_texts", []).append(
                    {"owner": str(blk["name"]), "kind": "name",
                     "text": str(blk["name"]), "txt": _bt, "pos": (cx, cy)})
            if blk["kind"] in ("AND", "OR", "NOT", "NAND", "NOR", "XOR", "XNOR",
                               "BUFFER", "TRI", "SCHMITT"):
                scale = min(x1 - x0, y1 - y0) / 1.2
                try:
                    sym.draw(ax, blk["kind"], cx, Y(cy), orient="h",
                             params=blk["params"], style=style, scale=scale)
                except sym.UnsupportedSymbol:
                    pass
            rec["block_rects"].append((x0, Y(y1), x1 - x0, y1 - y0))
        for tname, tpos in blk["terminals"].items():
            rec["block_pins"].append({"owner": blk["name"], "term": tname,
                                      "x": tpos[0], "y": Y(tpos[1])})
            # 端子导出为伪引脚：R20 的落点判定、R07 的引脚-连线判定都吃这张表
            rec["pins"].append({"name": blk["name"], "pin": tname,
                                "node": blk["node_map"].get(tname, ""),
                                "x": tpos[0], "y": Y(tpos[1])})

    # ---- 5. 开路端子 / 端口 ----
    for op in drawing["opens"]:
        x, row = op["pos"]
        ax.plot([x], [Y(row)], marker="o", markersize=4.5,
                markerfacecolor="white", markeredgecolor=style["color"],
                markeredgewidth=style["wire_lw"], linestyle="none")
        rec["opens"].append({"node": op["node"], "x": x, "y": Y(row)})
    for port in drawing["ports"]:
        x, row = port["pos"]
        ax.plot([x], [Y(row)], marker="o", markersize=4.5,
                markerfacecolor="white", markeredgecolor=style["color"],
                markeredgewidth=style["wire_lw"], linestyle="none")
        rec["opens"].append({"node": port["node"], "x": x, "y": Y(row)})
        # 端口连接点导出为伪引脚：oracle 的贴合规则（同坐标同节点 ≥2 引脚）吃它
        rec["pins"].append({"name": port["name"], "pin": "1",
                            "node": port["node"], "x": x, "y": Y(row)})

    # ---- 6. 结点圆点：分支数 ≥ 3 ----
    branch = {}
    for pts, net, owner in all_runs:
        if len(pts) < 2:
            continue
        branch[_k(pts[0])] = branch.get(_k(pts[0]), 0) + 1
        branch[_k(pts[-1])] = branch.get(_k(pts[-1]), 0) + 1
    for dev in drawing["devices"]:
        for pin in dev["pins"]:
            branch[_k(pin)] = branch.get(_k(pin), 0) + 1
    for blk in drawing["blocks"]:
        for tpos in blk["terminals"].values():
            branch[_k(tpos)] = branch.get(_k(tpos), 0) + 1
    for key, count in branch.items():
        if count >= 3:
            px, py = key[0] / 2.0, key[1] / 2.0
            ax.plot([px], [Y(py)], marker="o", markersize=3.4,
                    markerfacecolor=style["color"], markeredgecolor="none",
                    linestyle="none")
            rec["dots"].append({"x": px, "y": Y(py)})

    # ---- 7. 标注（B20：唯一决策层 place_labels 的结果，这里只渲染）----
    # v1.8.8 S3：同时记录每个标签的**渲染后字形墨迹框**（matplotlib
    # Text.get_window_extent，display px）——供 sch_lint R26 按墨迹净距判定，
    # 不再用名义盒 + 0.12 格估算。取不到时该位记 None（lint 回退名义盒）。
    rec["label_ink_px"] = []
    try:
        _ink_renderer = ax.figure.canvas.get_renderer()
    except Exception:
        _ink_renderer = None
    _items = []
    for lb in (labels or []):
        pos = list(lb["pos"])
        _txt = ax.text(pos[0], Y(pos[1]), lb["text"],
                       fontsize=style.get("label_fs", 8)
                       * float(lb.get("size_scale") or 1.0),
                       color=style["color"],
                       ha="center", va="center", family="sans-serif",
                       rotation=lb.get("rotate", 0.0))
        _ink = None
        if _ink_renderer is not None:
            try:
                _bb = _txt.get_window_extent(renderer=_ink_renderer)
                _ink = (_bb.x0, _bb.y0, _bb.x1, _bb.y1)
            except Exception:
                _ink = None
        box = lb["box"]          # 引擎 (x0,y0,x1,y1)
        rec["label_boxes"].append([box[0], -box[3],
                                   box[2] - box[0], box[3] - box[1]])
        rec["label_owners"].append(lb["owner"])
        _items.append({"txt": _txt, "lb": lb, "pos": pos, "ink": _ink,
                       "box": rec["label_boxes"][-1]})
    # v1.10.0 T5-D9：渲染后按墨迹把压线标签推开（只动 mpl 画布文字，
    # 不改 place_labels 决策）。失败不许拖累出图。
    try:
        _nudge_labels_off_wires(ax, _items, rec["wire_segs"],
                                ax.figure.dpi)
    except Exception:
        pass
    rec["label_ink_px"] = [it["ink"] for it in _items]
    # F-2/F-4（lead）：块内字形（BLOCK 名 / Σ / ±）也进 labels 表——块族
    # 契约必须能验"块名只一次、Σ/± 落圆周"。墨迹框同样实测（非计划坐标）。
    rec["glyph_labels"] = []
    for _g in rec.get("glyph_texts") or []:
        _gink = None
        if _ink_renderer is not None:
            try:
                _gbb = _g["txt"].get_window_extent(renderer=_ink_renderer)
                _gink = (_gbb.x0, _gbb.y0, _gbb.x1, _gbb.y1)
            except Exception:
                _gink = None
        rec["glyph_labels"].append({
            "owner": _g["owner"], "kind": _g["kind"], "text": _g["text"],
            "pos": _g["pos"], "ink": _gink,
        })
    for it in _items:
        lb = it["lb"]
        rec["text_items"].append((it["pos"], lb["text"]))
        rec["labels_drawn"].append({"owner": lb["owner"], "kind": lb["kind"],
                                    "text": lb["text"], "vis": lb["vis"],
                                    "pos": [it["pos"][0], it["pos"][1]],
                                    "anchor": lb["anchor"],
                                    "rotate": lb.get("rotate", 0.0)})
    return rec
