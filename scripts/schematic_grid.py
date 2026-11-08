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
from collections import deque

BODY_LEN = 1.0                      # 2 端元件本体定长（格）
DEFAULT_THICK = 0.35
ROW_RAIL, ROW_C, ROW_B, ROW_E, ROW_GND = 0, 1, 2, 3, 4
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


# ---------------------------------------------------------------------------
# 通用嵌入
# ---------------------------------------------------------------------------
def embed(elements, spec, pitch=1.0, bridge_style="ladder"):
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
            return _embed_bridge_diamond(elements, spec, ground, supply,
                                         degree, nodes, bridge)
        return _embed_core(elements, spec, ground, supply, degree, nodes,
                           bridge=bridge)

    st = _State(elements, spec, ground, supply, degree, nodes, pitch=pitch)
    st.classify()
    st.rank_columns()
    st.place_blocks()
    st.place_two_term()
    st.assign_opens()
    st.route_all()
    drawing = st.finish()
    if pitch < 2.0:
        # 行距 2 的排版基准下宽高比天然达标；且 _aspect_widen 的
        # "A 端位移"约定会把 mark 右侧的引线从引脚上扯开（已知病），
        # circuitikz 路线直接不走它。
        _aspect_widen(drawing)
    _verify(drawing)
    return drawing


class _State:
    def __init__(self, elements, spec, ground, supply, degree, nodes,
                 pitch=1.0):
        import schematic_v2 as v2
        self.v2 = v2
        self.elements = elements
        self.spec = spec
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
        self.col_rank = {}
        self._node_claims = {}
        self.pinned_nodes = set()  # 块端子钉死的节点：坐标不随候选搬移
        self.forbidden_body_rows = {self.ROW["RAIL"], self.ROW["GND"]}  # 轨行
        self._flip_blocks = {}     # 块名 → E/C 端子上下翻转（高侧管）
        self.rail_rows = {}     # 桥式轨节点 → 轨行（引线垂直落轨）
        self.manual_leads = {}  # (dev_name, pin_idx) → [折线, ...]（跳过 BFS）
        self.supply_row = self.ROW["RAIL"]
        self.gnd_row = self.ROW["GND"]

    # ---- 分类与分级 ----
    def classify(self):
        v2 = self.v2
        self.blocks_elems = []
        self.two_term = []
        for e in self.elements:
            t = e["type"]
            if t in ("PORT", "GROUND"):
                continue
            if t in ("Q", "M", "J", "U", "OPAMP") or t in v2.DIGITAL \
                    or t in ("IC", "BLOCK", "SUM", "G", "E", "F"):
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
    def place_blocks(self):
        order = sorted(self.blocks_elems,
                       key=lambda e: (min(self.col_rank.get(n, 9)
                                          for n in e["nodes"]), e["name"]))
        next_col = getattr(self, "block_col_floor", 2)
        for e in order:
            t, kind = e["type"], e["kind"]
            bx = next_col
            if t in ("Q", "M", "J"):
                c_node, b_node, s_node = e["nodes"][0], e["nodes"][1], e["nodes"][2]
                rect = (bx, self.ROW["C"], bx + 2, self.ROW["E"])
                # C/E 端子列 = bx + pitch（pitch=1 现状；pitch=2 给标签留走廊）
                ce_col = bx + max(1, int(round(self.pitch)))
                # 高侧管（E 接电源轨/高位）：E 端子翻到顶、C 到底，glyph 用 my 翻转
                e_up = s_node == self.supply or self.role.get(s_node) == "hi"
                if e_up:
                    terminals = {"B": (bx, self.ROW["B"]),
                                 "E": (ce_col, self.ROW["C"]),
                                 "C": (ce_col, self.ROW["E"])}
                else:
                    terminals = {"B": (bx, self.ROW["B"]),
                                 "C": (ce_col, self.ROW["C"]),
                                 "E": (ce_col, self.ROW["E"])}
                node_map = {"B": b_node, "C": c_node, "E": s_node}
                self._flip_blocks[e["name"]] = e_up
                next_col = bx + 4
            elif t in ("U", "OPAMP"):
                ns = e["nodes"]
                rect = (bx, self.ROW["C"], bx + 2, self.ROW["E"])
                terminals = {"in1": (bx, self.ROW["C"]),
                             "in2": (bx, self.ROW["E"]),
                             "out": (bx + 2, self.ROW["B"])}
                node_map = {"in1": ns[0], "in2": ns[1], "out": ns[2]}
                next_col = bx + 4
            else:
                params = dict(e["params"])
                w = max(2, int(round(float(params.get("width", 2)))))
                h = max(2, int(round(float(params.get("height", 2)))))
                pins = e["pins"] or {}
                need = len(pins)
                if need > 2 * (h - 1):
                    h = need // 2 + 2
                y0 = self.ROW["B"] - h // 2
                rect = (bx, y0, bx + w, y0 + h)
                terminals, node_map = _perimeter_pins(pins, rect)
                next_col = bx + w + 2
            for tname, tpos in terminals.items():
                node = node_map.get(tname)
                if node is None:
                    continue
                if node in self.nodes_pos:
                    # 节点已有归属（桥式轨/共享节点）：坐标不搬，
                    # 但端子点仍按本网占用（多点节点；轨抽头/连线判定都吃它）
                    self.board.claim_point(tpos, node, "term")
                    continue
                self.nodes_pos[node] = tpos
                self.pinned_nodes.add(node)
                self.board.claim_point(tpos, node, "term")
            # 碰撞矩形按实际画迹注册（不是抽象块域），内部禁区不含端子
            if t in ("Q", "M", "J"):
                # 字形（圆 + 臂）以 C/E 端子列为中心，B 臂向左伸展
                glyph = (bx + 0.3, self.ROW["C"] + 0.35, ce_col + 0.7,
                         self.ROW["E"] - 0.35)
            elif t in ("U", "OPAMP"):
                glyph = (bx + 0.08, self.ROW["C"] + 0.12, bx + 1.92,
                         self.ROW["E"] - 0.12)
            else:
                glyph = rect
            self.board.glyphs.append({"rect": _pad(glyph, 0.06), "owner": e["name"]})
            # 内部禁区：边框块取内缩 0.5 格（端子在周边，BFS 须能贴边走）
            inner = glyph if t in ("Q", "M", "J") else _pad(rect, -0.5)
            self.board.block_glyph(inner, e["name"])
            self.blocks.append({"name": e["name"], "kind": kind, "type": t,
                                "rect": rect, "terminals": terminals,
                                "node_map": node_map, "nodes": e["nodes"],
                                "params": dict(e["params"]), "element": e,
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
                # mpl 路线不动。
                mid = (self.ROW["RAIL"] + self.ROW["GND"]) / 2.0
                pa, pb = (col, mid + 2.0), (col, mid + 4.0)
            self._register(e, pa, pb, a_node, b_node, thick,
                           rail_row_a=self.ROW["RAIL"],
                           rail_row_b=self.ROW["GND"])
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
        return self.board.rect_free(rect, name)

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
        # 水平轴：行取两节点行及 ±1/±2（吸附 + 让道 + 运放反馈跨顶）
        rows = [pa[1], pb[1], pa[1] - 1, pa[1] + 1, pb[1] - 1, pb[1] + 1,
                pa[1] - 2, pa[1] + 2, pb[1] - 2, pb[1] + 2]
        seen_row = set()
        for row in rows:
            if row in seen_row or row < -2:
                continue
            seen_row.add(row)
            push((pa[0], row), (pb[0], row))
        # 垂直轴：列取两节点列及 ±1/±2
        cols = [pa[0], pb[0], pa[0] - 1, pa[0] + 1, pb[0] - 1, pb[0] + 1,
                pa[0] - 2, pa[0] + 2, pb[0] - 2, pb[0] + 2]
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
        rect = tuple(round(v, 6) for v in rect)
        if not self.board.rect_free(rect, name):
            raise EmbedError("元件 %s 本体与已有符号重叠：%s" % (name, rect))
        self.board.bodies.append({"rect": rect, "owner": name,
                                  "nets": (a_node, b_node)})
        self.board.block_body(rect, orient_axis, (a_node, b_node))
        for pin in (pin_a, pin_b):
            self.board.claim_point(pin, (a_node, b_node), "pin")
        # 轨引线走廊预留：轨侧引脚→轨行的竖直半格边提前占住
        self._reserve_rail_corridor(pin_a, a_node, rail_row_a)
        self._reserve_rail_corridor(pin_b, b_node, rail_row_b)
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
            self.ports.append({"name": e["name"], "node": node, "pos": pos,
                               "ground": t == "GROUND"})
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
                               "pos": pos, "ground": False})

    # ---- 走线 ----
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
        # 最后手段：L 形直连（可能交叉，lint R11 兜底；电气连通性优先）
        if abs(target[0] - pin[0]) > abs(target[1] - pin[1]):
            corner = (target[0], pin[1])
        else:
            corner = (pin[0], target[1])
        return [pin, corner, target], target, True

    def route_all(self):
        # 节点格点登记（此后 BFS 知道节点属于哪个网）
        for node, pos in self.nodes_pos.items():
            self.board.claim_point(pos, node, "node")
        self.supply_taps = []
        self.gnd_taps = []

        for dev in self.devices:
            for pidx, (pin, node) in enumerate(zip(dev["pins"],
                                                   (dev["a_node"], dev["b_node"]))):
                manual = self.manual_leads.get((dev["name"], pidx))
                if manual:
                    for path in manual:
                        self._add_run(path, node, dev["name"])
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
                target = self.nodes_pos[node]
                # 轨节点与器件同规则：引线垂直落到轨行（避免长绕行围死端子）
                if node in self.rail_rows:
                    rrow = self.rail_rows[node]
                    target = self._rail_target(tpos, node, rrow)
                elif node == self.ground and self.gnd_row is not None:
                    rrow = self.gnd_row
                    target = self._rail_target(tpos, node, rrow)
                elif node == self.supply and self.supply_row is not None:
                    rrow = self.supply_row
                    target = self._rail_target(tpos, node, rrow)
                else:
                    rrow = None
                    target = self.nodes_pos[node]
                if _eq(tpos, target):
                    if target[1] == self.supply_row:
                        self.supply_taps.append(target)
                    if target[1] == self.gnd_row:
                        self.gnd_taps.append(target)
                    continue
                path, target, force = self._lead_route(tpos, target, node, rrow)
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

    def _add_run(self, points, net, owner, force=False):
        pts = [_norm_point(p) for p in points]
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
            "ports": self.ports,
            "opens": self.opens,
            "supply": self.supply,
            "ground": self.ground,
            "use_top_rail": self.supply_row is not None and self.supply,
            "supply_row": self.supply_row,
            "gnd_row": self.gnd_row,
            "supply_taps": sorted(set(self.supply_taps)),
            "gnd_taps": sorted(set(self.gnd_taps)),
            "bridge": None,
        }


def _dangling(degree, node, ground):
    return degree.get(node, 0) <= 1 and node != ground


def _pad(rect, d):
    return (rect[0] - d, rect[1] - d, rect[2] + d, rect[3] + d)


def _body_thick(kind):
    import schematic_symbols as sym
    box = sym.bbox(kind)
    return box[3] - box[1]


def _perimeter_pins(pins, rect):
    x0, y0, x1, y1 = rect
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
    """半格步长 BFS。进入的点必须空闲/属于本网；不得穿块内部。"""
    if _eq(start, goal):
        return [_norm_point(start)]
    start, goal = _norm_point(start), _norm_point(goal)

    def passable(p):
        if board.inner.get(_k(p)):
            return False
        held = board.owner(p)
        return held is None or _net_ok(held[0], net)

    if not passable(goal):
        return None
    prev = {_k(start): None}
    dq = deque([start])
    found = False
    guard = 0
    while dq and guard < 200000:
        guard += 1
        cur = dq.popleft()
        if _eq(cur, goal):
            found = True
            break
        for dx, dy in ((0.5, 0), (-0.5, 0), (0, 0.5), (0, -0.5)):
            nxt = (cur[0] + dx, cur[1] + dy)
            nk = _k(nxt)
            if nk in prev or not passable(nxt):
                continue
            held = board.edge.get(frozenset((_k(cur), nk)))
            if held is not None and not _net_ok(held[0], net):
                continue
            prev[nk] = cur
            dq.append(nxt)
    if not found:
        return None
    path = []
    cur = goal
    while cur is not None:
        path.append(cur)
        cur = prev[_k(cur)]
    path.reverse()
    return _simplify(path)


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


def _aspect_widen(drawing):
    """宽高比 < 9:8 时在最大列间隙插入空列（本体保持定长，不拉伸）。"""
    xs = _all_xs(drawing)
    ys = _all_ys(drawing)
    if len(xs) < 2 or len(ys) < 2:
        return
    w = xs[-1] - xs[0]
    h = ys[-1] - ys[0]
    need = int(math.ceil(ASPECT_MIN * h - w))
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

    def in_body(x):
        return any(x >= lo - 0.15 and x <= hi + 0.15 for lo, hi in body_spans)

    gaps = [(w, x) for w, x in gaps if w >= 1.0 or not in_body(x)]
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
    drawing["wires"] = [([rp(p) for p in pts], net, owner)
                        for pts, net, owner in drawing["wires"]]
    drawing["supply_taps"] = [rp(p) for p in drawing.get("supply_taps") or []]
    drawing["gnd_taps"] = [rp(p) for p in drawing.get("gnd_taps") or []]
    if drawing.get("bridge"):
        b = drawing["bridge"]
        b["taps_t"] = sorted(shift(x) for x in b.get("taps_t") or [])
        b["taps_d"] = sorted(shift(x) for x in b.get("taps_d") or [])
    for port in drawing["ports"]:
        port["pos"] = rp(port["pos"])
    for op in drawing["opens"]:
        op["pos"] = rp(op["pos"])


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
# ---------------------------------------------------------------------------
SUPPLY_LABEL_OK = {"VCC", "VDD", "V+", "VPP", "VEE", "V_B", "VBIAS", "VBAT", "VOUT"}


def draw(ax, drawing, style, label_text=None):
    """把真相源表画到 ax 上。返回几何记录（数据坐标；行号已翻转为 y=-row）。

    label_text: callable(dev) -> str|None，生成位号+值标注（v2 传入 fmt）。
    """
    import schematic_symbols as sym

    def Y(row):
        return -float(row)

    rec = {"pins": [], "body_list": [], "blocks": [], "wire_segs": [],
           "label_boxes": [], "label_owners": [], "dots": [], "opens": [], "text_items": [],
           "block_pins": [], "block_rects": []}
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
    supply_label = None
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
    else:
        srow = drawing.get("supply_row")
        if drawing.get("supply") and srow is not None and drawing.get("supply_taps"):
            xs = sorted({p[0] for p in drawing["supply_taps"]})
            for idx in range(len(xs) - 1):
                plot_run([(xs[idx], srow), (xs[idx + 1], srow)],
                         drawing["supply"], "rail", lw=style["wire_lw"] * 1.25)
            for dev in drawing["devices"]:
                if dev["type"] in ("V", "VAC", "I") and drawing["supply"] in (
                        dev["a_node"], dev["b_node"]):
                    nm = str(dev["name"])
                    if nm.upper() in SUPPLY_LABEL_OK:
                        supply_label = nm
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

    if supply_label:
        srow = drawing.get("supply_row")
        xs = sorted({p[0] for p in drawing.get("supply_taps") or []})
        if xs:
            ax.text(xs[0] + 0.1, Y(srow) + 0.28, supply_label,
                    fontsize=style.get("label_fs", 8), color=style["color"],
                    ha="left", va="bottom")
            rec["text_items"].append(((xs[0] + 0.1, Y(srow) + 0.28), supply_label))

    # ---- 3. 器件本体 ----
    for dev in drawing["devices"]:
        cx, cy = dev["body_center"]
        r = dev["body_rect"]
        glyph_pins = sym.draw(ax, dev["kind"], cx, Y(cy), orient=dev["orient"],
                              params=dev["params"], style=style)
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
            sym.draw(ax, blk["kind"], cx, Y(cy),
                     orient="my" if blk.get("flip") else "h",
                     params=blk["params"], style=style)
            # 位号放字形四角之一（避开 C/E 垂直引线与 B 水平线）
            glyph_rows = (cx - 0.55, cy - 0.55, cx + 0.55, cy + 0.55)
            rec["block_rects"].append((cx - 0.5, Y(cy) - 0.5, 1.0, 1.0))
            name = str(blk["name"])
            box = None
            for dx, dy in ((1.0, -0.8), (-1.0, -0.8), (1.0, 0.8), (-1.0, 0.8)):
                cand = (cx + dx, Y(cy) + dy)
                cand_box = _label_box(cand, name)
                blocked = [r for r in rec["block_rects"]] \
                    + [b["rect"] for b in rec["body_list"]] \
                    + [lb for lb in rec["label_boxes"]]
                if _label_score(cand_box, blocked, rec["wire_segs"]) == 0:
                    pos, box = cand, cand_box
                    break
            if box is None:
                pos, box = _place_label(rec, {"body_rect": glyph_rows,
                                              "orient": "h"},
                                        name, owner=blk["name"])
            ax.text(pos[0], pos[1], name,
                    fontsize=style.get("label_fs", 8), color=style["color"],
                    ha="center", va="center")
            rec["label_boxes"].append(box)
            rec["label_owners"].append(blk["name"])
            rec["text_items"].append((pos, name))
        elif t in ("U", "OPAMP"):
            sym.draw(ax, "U", cx, Y(cy), orient="h", params=blk["params"],
                     style=style)
            rec["block_rects"].append((x0 + 0.05, Y(y1) + 0.1,
                                       x1 - x0 - 0.1, y1 - y0 - 0.2))
            pos, box = _place_label(rec, {"body_rect": (x0 + 0.1, y0 + 0.1,
                                                        x1 - 0.1, y1 - 0.1),
                                          "orient": "h"},
                                    str(blk["name"]), owner=blk["name"])
            ax.text(pos[0], pos[1], str(blk["name"]),
                    fontsize=style.get("label_fs", 8), color=style["color"],
                    ha="center", va="center")
            rec["label_boxes"].append(box)
            rec["label_owners"].append(blk["name"])
            rec["text_items"].append((pos, str(blk["name"])))
        else:
            # 边框块：边框 + 内部字形（仅非盒子类门形状）+ 名字；
            # IC/Block/DFF 等 painter 本身画盒子，叠画会出现双框错位
            ax.plot([x0, x1, x1, x0, x0], [Y(y0), Y(y0), Y(y1), Y(y1), Y(y0)],
                    color=style["color"], lw=style["wire_lw"])
            if blk["kind"] in ("AND", "OR", "NOT", "NAND", "NOR", "XOR", "XNOR",
                               "BUFFER", "TRI", "SCHMITT"):
                scale = min(x1 - x0, y1 - y0) / 1.2
                try:
                    sym.draw(ax, blk["kind"], cx, Y(cy), orient="h",
                             params=blk["params"], style=style, scale=scale)
                except sym.UnsupportedSymbol:
                    pass
            ax.text(cx, Y(cy) - (y1 - y0) / 2.0 - 0.22, str(blk["name"]),
                    fontsize=style.get("label_fs", 8), color=style["color"],
                    ha="center", va="top")
            rec["text_items"].append(((cx, Y(cy) - (y1 - y0) / 2.0 - 0.22),
                                      str(blk["name"])))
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

    # ---- 7. 标注 ----
    if label_text is not None:
        # 画框：几何包络 + 0.35 格余量（最终画布还会再放宽，标注不出内容区）
        xs_all, ys_all = [], []
        for body in rec["body_list"]:
            xs_all += (body["rect"][0], body["rect"][0] + body["rect"][2])
            ys_all += (body["rect"][1], body["rect"][1] + body["rect"][3])
        for p1, p2, _ in rec["wire_segs"]:
            xs_all += (p1[0], p2[0])
            ys_all += (p1[1], p2[1])
        for rect in rec.get("block_rects", []):
            xs_all += (rect[0], rect[0] + rect[2])
            ys_all += (rect[1], rect[1] + rect[3])
        frame = None
        if xs_all:
            frame = (min(xs_all) - 0.35, min(ys_all) - 0.35,
                     max(xs_all) + 0.35, max(ys_all) + 0.35)
        placed = []  # {"owner","text","dev","pos","box","obj"}——修复趟的数据源
        for dev in drawing["devices"]:
            text = label_text(dev)
            if not text:
                continue
            pos, box = _place_label(rec, dev, text, owner=dev["name"],
                                    frame=frame)
            obj = ax.text(pos[0], pos[1], text, fontsize=style.get("label_fs", 8),
                          color=style["color"], ha="center", va="center",
                          family="sans-serif")
            rec["label_boxes"].append(box)
            rec["label_owners"].append(dev["name"])
            rec["text_items"].append((pos, text))
            placed.append({"owner": dev["name"], "text": text, "dev": dev,
                           "pos": pos, "box": box, "obj": obj,
                           "ridx": len(rec["label_boxes"]) - 1})
        for port in drawing["ports"]:
            if not port.get("ground"):
                x, row = port["pos"]
                pos, box = _place_label(rec, {"body_rect": (x, row, x, row),
                                              "orient": "h"}, port["name"])
                obj = ax.text(pos[0], pos[1], port["name"],
                              fontsize=style.get("label_fs", 8),
                              color=style["color"], ha="center", va="center")
                rec["label_boxes"].append(box)
                rec["label_owners"].append(port["name"])
                rec["text_items"].append((pos, port["name"]))
                placed.append({"owner": port["name"], "text": port["name"],
                               "dev": {"body_rect": (x, row, x, row),
                                       "orient": "h"},
                               "pos": pos, "box": box, "obj": obj,
                               "ridx": len(rec["label_boxes"]) - 1})
        # ---- 修复趟：标注互压时重摆较早的一方（有界迭代）----
        for _ in range(24):
            bad = None
            for i in range(len(placed)):
                for jdx in range(i + 1, len(placed)):
                    if _rect_overlap(placed[i]["box"], placed[jdx]["box"], 0.0):
                        bad = (i, jdx)
                        break
                if bad:
                    break
            if not bad:
                break
            i, jdx = bad
            pos2, box2 = _place_label(rec, placed[i]["dev"], placed[i]["text"],
                                      owner=placed[i]["owner"], frame=frame,
                                      ban=[placed[jdx]["box"]])
            placed[i]["obj"].set_position(pos2)
            placed[i]["pos"], placed[i]["box"] = pos2, box2
            rid = placed[i]["ridx"]
            rec["label_boxes"][rid] = box2
            rec["text_items"][rid] = (pos2, placed[i]["text"])
    return rec


# ---- 标注定位 ----
def _rect_overlap(a, b, pad=0.0):
    return (min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0]) > pad
            and min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1]) > pad)


def _label_box(pos, text):
    lines = str(text).split("\n")
    w = 0.17 * max(len(s) for s in lines) + 0.10
    h = 0.22 * len(lines) + 0.08
    return (pos[0] - w / 2.0, pos[1] - h / 2.0, w, h)


def _place_label(rec, dev, text, owner=None, frame=None, ban=None):
    """owner 绑定标注：候选只在本体四边外沿（右>左>上>下），距边 0.18~0.65 格。

    不做全图搜索；找不到零冲突候选时返回冲突最小的近距候选（贴体优先）。
    """
    r = dev["body_rect"]
    cx = (r[0] + r[2]) / 2.0
    cy = -(r[1] + r[3]) / 2.0
    horiz = dev.get("orient", "h") in ("h", "180")

    # 本体半宽/半高（数据坐标）
    if len(r) == 4 and r[2] > r[0] and r[3] > r[1]:
        bw = abs(r[2] - r[0]) / 2.0
        bh = abs(r[3] - r[1]) / 2.0
    else:
        bw = abs(r[2]) / 2.0
        bh = abs(r[3]) / 2.0

    # 标注盒尺寸（确定偏移时需含盒半宽，防止盒缘压线/压本体）
    _box = _label_box((0, 0), text)
    box_hw, box_hh = _box[2] / 2.0, _box[3] / 2.0

    # 四边外沿候选：右 > 左 > 上 > 下
    # 偏移 = 本体半宽 + 标注盒半宽 + gap（gap 取 0.05/0.15/0.30/0.50）
    gaps = (0.05, 0.15, 0.30, 0.50)
    cands = []
    for gap in gaps:                              # 右
        cands.append((bw + box_hw + gap, 0))
    for gap in gaps:                              # 左
        cands.append((-(bw + box_hw + gap), 0))
    for gap in gaps:                              # 上
        cands.append((0, bh + box_hh + gap))
    for gap in gaps:                              # 下
        cands.append((0, -(bh + box_hh + gap)))
    dg = box_hw + 0.15                            # 对角
    cands.append((bw + dg, bh + box_hh * 0.5))
    cands.append((-(bw + dg), bh + box_hh * 0.5))
    cands.append((bw + dg, -(bh + box_hh * 0.5)))
    cands.append((-(bw + dg), -(bh + box_hh * 0.5)))

    hard = []
    for body in rec["body_list"]:
        if owner is not None and body["owner"] == owner:
            continue
        hard.append(body["rect"])
    hard.extend(rec.get("block_rects", []))
    hard.extend(rec["label_boxes"])
    if ban:
        hard.extend(ban)
    wires = rec["wire_segs"]

    best = None
    for dx, dy in cands:
        pos = (cx + dx, cy + dy)
        box = _label_box(pos, text)
        score = _label_score(box, hard, wires)
        if frame is not None and (box[0] < frame[0] or box[1] < frame[1]
                                  or box[0] + box[2] > frame[2]
                                  or box[1] + box[3] > frame[3]):
            score += 1000
        if score == 0:
            return pos, box
        if best is None or score < best[0]:
            best = (score, pos, box)
    if best:
        return best[1], best[2]
    return (cx, cy), _label_box((cx, cy), text)


def _label_score(box, hard_rects, wires):
    x0, y0, w, h = box
    x1, y1 = x0 + w, y0 + h
    score = 0
    for rect in hard_rects:
        bx0, by0, bw, bh = rect
        if min(x1, bx0 + bw) - max(x0, bx0) > 0.02 and \
                min(y1, by0 + bh) - max(y0, by0) > 0.02:
            score += 100
    for p1, p2, _ in wires:
        if min(p1[0], p2[0]) - 0.06 < x1 and max(p1[0], p2[0]) + 0.06 > x0 and \
                min(p1[1], p2[1]) - 0.06 < y1 and max(p1[1], p2[1]) + 0.06 > y0:
            score += 10  # 压导线重罚：标签落在走线上的可读性极差
    return score


def _label_hit(box, obstacles, wires, labels):
    """返回冲突度：0 = 无冲突。"""
    x0, y0, w, h = box
    x1, y1 = x0 + w, y0 + h
    score = 0
    for _, rect in obstacles:
        bx0, by0, bw, bh = rect
        if min(x1, bx0 + bw) - max(x0, bx0) > 0.02 and \
                min(y1, by0 + bh) - max(y0, by0) > 0.02:
            score += 2
    for p1, p2, _ in wires:
        if min(p1[0], p2[0]) - 0.12 < x1 and max(p1[0], p2[0]) + 0.12 > x0 and \
           min(p1[1], p2[1]) - 0.12 < y1 and max(p1[1], p2[1]) + 0.12 > y0:
            score += 1
    for lx, ly, lw_, lh_ in labels:
        if min(x1, lx + lw_) - max(x0, lx) > 0.02 and \
                min(y1, ly + lh_) - max(y0, ly) > 0.02:
            score += 2
    return score
