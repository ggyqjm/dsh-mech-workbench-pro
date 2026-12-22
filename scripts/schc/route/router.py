#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Schematic Compiler v3 — 页感知正交布线器主流程。

``route.solve(design, placement_or_pages, symbols, config) -> RoutedIR``

流程：页/坐标空间归一化 → 逐页几何建模 → 引脚逃离点 → Hanan/可见性图 →
差分/总线平行束 → 逐网 Steiner 布线 → 完整 rip-up & reroute（多网同时拆线）
→ 全局重排重试 → 清理（去死端/合并/junction）→ RoutedIR。

页语义（v3 契约 §3）：输入 ``pages`` 列表时每页是独立坐标空间；输出每根
导线/结点/开点都带 ``page``，``routed["pages"]`` 保留每页的 poses/ports/
wires/junctions，跨页网由 :mod:`schc.pages` 的 PagePort 连接，不再记 open。
"""
from __future__ import annotations

import bisect
import copy
import hashlib
import math
import random
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

from .. import ir
from ..geometry import EPS, Point, Rect, bbox_of_points, polyline_length, \
    segment_rect_intersects
from ..symbols.canonical import GATE_KINDS
from .bundle import Bundle, BundleRegistry, bundle_report, detect_bundles
from .cleanup import CleanResult, cleanup_net, junctions_from_wires, segments_from_wires
from .conflicts import RouteStore, classify_orthogonal
from .config import RouteConfig
from .hanan import HananGrid
from .model import (
    NetSpec, SheetModel, SymbolRegistry, build_sheet_model, normalize_design,
)
from .parallel import plan_parallel_bundle
from .steiner import NetRouteResult, Terminal, route_net

_CLASS_RANK = {
    "power": 0,
    "ground": 1,
    "clock": 2,
    "differential": 3,
    "bus": 4,
    "analog": 5,
    "digital": 6,
    "nc": 9,
}


def _prune_wire_foliage(model: SheetModel,
                        wires: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """去除同网导线中的冗余环路与悬空支路，并合并共线顶点。

    路由器多段拼接/改写后偶尔留下 "出门又折返" 的小环或支线；它们不
    连接任何引脚或端口，却会产生 DRC-008（假结点）、多余顶点和交叉。
    这里按网络建图：保留引脚/端口为终端，先破环成生成树，再自叶向内
    剪掉非终端支路，最后把度 2 的中间点合并成折线。
    """
    from ..geometry import Point as _P, Rect as _R
    if not wires:
        return list(wires)
    try:
        _w = float(getattr(model, "page_width", 0.0) or model.bounds.width)
        _h = float(getattr(model, "page_height", 0.0) or model.bounds.height)
        _m = float(getattr(model, "page_margin", 0.30))
        _slots = _port_slots(model.ports, _w, _h, margin=_m)
    except Exception:
        _slots = []
    term_by_net: dict[str, list[tuple[float, float]]] = {}
    for net in model.nets:
        term_by_net[net.name] = [(float(pp.point.x), float(pp.point.y))
                                 for pp in net.pins]
    for slot in _slots:
        term_by_net.setdefault(str(slot.get("net") or ""), []).append(
            (float(slot["x"]), float(slot["y"])))
    q = lambda p: (round(float(p[0]), 6), round(float(p[1]), 6))
    near = lambda p, arr: any(abs(p[0]-a) <= 5e-3 and abs(p[1]-b) <= 5e-3
                              for a, b in arr)
    by_net_wires: dict[str, list[dict[str, Any]]] = {}
    for w in wires:
        by_net_wires.setdefault(str(w.get("net") or ""), []).append(w)
    out: list[dict[str, Any]] = []
    for net_name, nws in by_net_wires.items():
        terminals = term_by_net.get(net_name, [])
        adj: dict[tuple[float, float], set[tuple[float, float]]] = {}
        all_pts: set[tuple[float, float]] = set()
        segs_raw: list[tuple[tuple[float, float], tuple[float, float]]] = []
        for w in nws:
            pts = [q(pt) for pt in (w.get("points") or [])]
            all_pts.update(pts)
            segs_raw.extend((a, b) for a, b in zip(pts, pts[1:]) if a != b)
        def _on_seg(a: tuple[float, float], b: tuple[float, float],
                    p: tuple[float, float]) -> bool:
            tol = 2e-3
            if abs(a[0]-b[0]) <= 1e-6:
                return (abs(p[0]-a[0]) <= tol
                        and min(a[1], b[1]) + tol < p[1] < max(a[1], b[1]) - tol)
            if abs(a[1]-b[1]) <= 1e-6:
                return (abs(p[1]-a[1]) <= tol
                        and min(a[0], b[0]) + tol < p[0] < max(a[0], b[0]) - tol)
            return False
        for a, b in segs_raw:
            mids = [pt for pt in all_pts
                    if pt != a and pt != b and _on_seg(a, b, pt)]
            seq = [a] + sorted(mids, key=lambda pt: abs(pt[0]-a[0]) + abs(pt[1]-a[1])) + [b]
            for u, v in zip(seq, seq[1:]):
                if u == v:
                    continue
                adj.setdefault(u, set()).add(v)
                adj.setdefault(v, set()).add(u)
        # 1) 逐环拆除：优先去掉两端都是度 2 非终端的边（通常是绕行小环），
        #    这样破环后余下的两截悬空支路会被下一步叶剪枝清掉；其次去最长边。
        def _find_cycle() -> list[tuple[tuple[float, float], tuple[float, float]]] | None:
            state: dict[tuple[float, float], int] = {}
            parent: dict[tuple[float, float], tuple[float, float] | None] = {}
            for root in list(adj):
                if state.get(root):
                    continue
                stack: list[tuple[tuple[float, float], list[tuple[float, float]],
                                  int]] = [(root, sorted(adj.get(root, ())), 0)]
                state[root] = 1
                parent[root] = None
                while stack:
                    node, nbs, idx = stack[-1]
                    if idx >= len(nbs):
                        state[node] = 2
                        stack.pop()
                        continue
                    stack[-1] = (node, nbs, idx + 1)
                    nb = nbs[idx]
                    if nb == parent.get(node):
                        continue
                    if state.get(nb) == 1:
                        # 回溯 cycle: node -> ... -> nb
                        cyc = [(node, nb)]
                        cur = node
                        while cur is not None and cur != nb:
                            par = parent.get(cur)
                            if par is None:
                                break
                            cyc.append((cur, par))
                            cur = par
                        if cur == nb:
                            return cyc
                    elif not state.get(nb):
                        state[nb] = 1
                        parent[nb] = node
                        stack.append((nb, sorted(adj.get(nb, ())), 0))
            return None
        def _elen(e: tuple[tuple[float, float], tuple[float, float]]) -> float:
            return abs(e[0][0]-e[1][0]) + abs(e[0][1]-e[1][1])
        guard = 0
        while adj and guard < 200:
            guard += 1
            cyc = _find_cycle()
            if not cyc:
                break
            best_e = cyc[0]
            best_key = None
            for a, b in cyc:
                da, db = len(adj.get(a, ())), len(adj.get(b, ()))
                score_e = ((1 if da == 2 and not near(a, terminals) else 0)
                           + (1 if db == 2 and not near(b, terminals) else 0),
                           round(_elen((a, b)), 6))
                if best_key is None or score_e > best_key:
                    best_key, best_e = score_e, (a, b)
            a, b = best_e
            adj.get(a, set()).discard(b)
            adj.get(b, set()).discard(a)
        # 2) 剪掉不含终端的叶支路
        changed = True
        while changed:
            changed = False
            for node in list(adj):
                if len(adj.get(node, ())) == 1 and not near(node, terminals):
                    nb = next(iter(adj[node]))
                    adj[nb].discard(node)
                    adj.pop(node, None)
                    changed = True
        # 3) 沿链重建折线（保留端点、度数 != 2、以及方向转折处）
        used: set[tuple[tuple[float, float], tuple[float, float]]] = set()
        nodes_all = list(adj)
        key_nodes = [n for n in nodes_all if len(adj.get(n, ())) != 2]
        def walk(start: tuple[float, float], first: tuple[float, float]) -> list[tuple[float, float]]:
            path = [start, first]
            used.add((min(start, first), max(start, first)))
            prev, cur = start, first
            while len(adj.get(cur, ())) == 2:
                nxts = [x for x in adj[cur] if x != prev]
                if not nxts:
                    break
                nxt = nxts[0]
                ek = (min(cur, nxt), max(cur, nxt))
                if ek in used:
                    break
                used.add(ek)
                # 共线则继续延伸，非共线保留拐点作为新链起点
                dx1, dy1 = cur[0]-prev[0], cur[1]-prev[1]
                dx2, dy2 = nxt[0]-cur[0], nxt[1]-cur[1]
                if abs(dx1 * dy2 - dy1 * dx2) > 1e-9:
                    path.append(cur)
                    path.append(nxt)
                else:
                    path.append(nxt)
                prev, cur = cur, nxt
            return path
        for n in key_nodes:
            for nb in list(adj.get(n, ())):
                ek = (min(n, nb), max(n, nb))
                if ek in used:
                    continue
                path = walk(n, nb)
                # 去掉中间共线点（方向不变的）
                simp = [path[0]]
                for pt in path[1:]:
                    while len(simp) >= 2:
                        a, b = simp[-2], simp[-1]
                        if abs((b[0]-a[0])*(pt[1]-b[1]) - (b[1]-a[1])*(pt[0]-b[0])) <= 1e-9:
                            simp.pop()
                        else:
                            break
                    simp.append(pt)
                if len(simp) >= 2:
                    tmpl = dict(nws[0])
                    tmpl["points"] = [[float(x), float(y)] for x, y in simp]
                    out.append(tmpl)
        # 全为度 2 的孤立环（无终端）直接丢弃
    return out


@dataclass
class SheetRoute:
    """One routed page/sheet result (page-local coordinates)."""

    wires: list[dict[str, Any]]
    junctions: list[dict[str, Any]]
    opens: list[dict[str, Any]]
    length: float = 0.0
    crossings: int = 0
    dangling: int = 0
    shorts: int = 0
    stitched: list[str] = field(default_factory=list)
    bundle_stats: list[dict[str, Any]] = field(default_factory=list)
    attempts: int = 1
    order: list[str] = field(default_factory=list)


@dataclass
class _Prepared:
    """Order-independent routing preparation shared by every global attempt."""

    model: SheetModel
    obstacles: list[Rect]
    obstacle_by_ref: dict[str, Rect]
    terminals_by_net: dict[str, list[Terminal]]
    escape_points: list[Point]
    grid: HananGrid
    bundles: list[Bundle]
    registry: BundleRegistry
    port_nets: set[str] = field(default_factory=set)
    port_by_net: dict[str, dict[str, Any]] = field(default_factory=dict)
    escape_options: dict[tuple[str, str], list[tuple[Point,
                                                    tuple[tuple[Point, Point], ...] | None]]] = field(default_factory=dict)


def _parallel_order_worker(router_obj, model, prep, order, conn) -> None:
    """Forked worker used by ``Router._route_sheet_core`` for one ordering."""
    try:
        result = router_obj._route_ordered(model, prep, order)
        conn.send(("ok", result))
    except BaseException:
        import traceback
        conn.send(("error", traceback.format_exc()))
    finally:
        try:
            conn.close()
        except Exception:
            pass


_SPAWN_EXECUTOR = None
_SPAWN_EXECUTOR_WORKERS = 0
_SPAWN_EXECUTOR_BROKEN = False
_SPAWN_EXECUTOR_ATEXIT = False


def _parallel_order_pool_worker(router_obj, model, prep, order):
    """Spawn-pool worker for one ordering (Windows has no ``fork``)."""
    return router_obj._route_ordered(model, prep, order)


def _drop_spawn_executor(wait: bool = False) -> None:
    global _SPAWN_EXECUTOR, _SPAWN_EXECUTOR_WORKERS
    executor = _SPAWN_EXECUTOR
    _SPAWN_EXECUTOR = None
    _SPAWN_EXECUTOR_WORKERS = 0
    if executor is not None:
        try:
            executor.shutdown(wait=wait, cancel_futures=True)
        except Exception:
            pass


def _shutdown_spawn_executor() -> None:
    _drop_spawn_executor(wait=True)


def _spawn_executor_failed() -> None:
    global _SPAWN_EXECUTOR_BROKEN
    _SPAWN_EXECUTOR_BROKEN = True
    _drop_spawn_executor(wait=False)


def _get_spawn_executor(max_workers: int):
    """Return a reusable spawn pool, creating it lazily on first need.

    Windows/macOS have no ``os.fork``; spawning a fresh process per ordering
    costs more than the routing itself for small pages.  A persistent pool
    amortizes interpreter start-up across orderings and across schematic tool
    calls handled by the same resident Python worker.  Any failure disables
    the pool for this process and callers fall back to the sequential path.
    """
    global _SPAWN_EXECUTOR, _SPAWN_EXECUTOR_WORKERS, _SPAWN_EXECUTOR_ATEXIT
    if _SPAWN_EXECUTOR_BROKEN:
        return None
    if _SPAWN_EXECUTOR is not None:
        if _SPAWN_EXECUTOR_WORKERS >= max_workers:
            return _SPAWN_EXECUTOR
        _drop_spawn_executor(wait=False)
    try:
        import atexit
        import multiprocessing as _mp
        from concurrent.futures import ProcessPoolExecutor
        import os as _os2
        # Spawned children start with a fresh interpreter.  Make the bundled
        # scripts directory importable even if the parent only added it at
        # runtime (python_worker.py does exactly that).
        scripts_dir = _os2.path.dirname(_os2.path.dirname(
            _os2.path.dirname(_os2.path.abspath(__file__))))
        parts = [p for p in _os2.environ.get("PYTHONPATH", "").split(
            _os2.pathsep) if p]
        if scripts_dir not in parts:
            _os2.environ["PYTHONPATH"] = _os2.pathsep.join(
                [scripts_dir] + parts)
        executor = ProcessPoolExecutor(
            max_workers=max_workers,
            mp_context=_mp.get_context("spawn"))
        _SPAWN_EXECUTOR = executor
        _SPAWN_EXECUTOR_WORKERS = max_workers
        if not _SPAWN_EXECUTOR_ATEXIT:
            atexit.register(_shutdown_spawn_executor)
            _SPAWN_EXECUTOR_ATEXIT = True
        return executor
    except Exception:
        _spawn_executor_failed()
        return None


class Router:
    """Stateful orthogonal router for one design."""

    def __init__(self, design: ir.Design | Mapping[str, Any], placement: Any,
                 symbols: Any, config: RouteConfig | Mapping[str, Any] | None = None) -> None:
        self.design = normalize_design(design)
        self.placement = placement
        self.config = RouteConfig.from_mapping(config)
        self.symbols = SymbolRegistry(symbols)

    # -- label reservations ------------------------------------------------
    def _reserved_label_rects(self, placement: Mapping[str, Any]
                              ) -> dict[str, list[Rect]]:
        """Predict component label boxes before routing.

        The label solver otherwise only sees wires that already occupy the
        immediate faces around every symbol and is forced to push labels far
        away behind long leader lines.  Solving labels once on the empty
        placement gives the natural textbook slots; reserving those boxes as
        routing keep-outs makes the wires route around the text instead.
        Failures are non-fatal: routing still works without reservations.
        """
        try:
            from ..label import solve as label_solve
            from ..label.metrics import TextStyle, text_size
        except Exception:
            return {}
        try:
            labeled = label_solve(
                self.design, dict(placement), self.symbols,
                {"margin": self.config.margin})
        except Exception:
            return {}
        raw_style = labeled.get("label_style") or {}
        try:
            style = TextStyle(family=str(raw_style.get("family", "serif")),
                              size_pt=float(raw_style.get("size_pt", 10.0)),
                              cell_cm=float(raw_style.get("cell_cm", 1.0)))
        except Exception:
            style = TextStyle()
        pages = list(placement.get("pages") or [])
        page_ids = [str(page.get("id") or page.get("sheet") or "")
                    for page in pages if isinstance(page, Mapping)]
        default_page = page_ids[0] if len(page_ids) == 1 else ""
        out: dict[str, list[Rect]] = {}
        for item in labeled.get("labels") or []:
            if not isinstance(item, Mapping):
                continue
            kind = str(item.get("kind") or "")
            if kind not in ("designator", "value", ""):
                continue
            try:
                width, height = text_size(str(item.get("text", "")), style)
                x = float(item.get("x", 0.0))
                y = float(item.get("y", 0.0))
            except Exception:
                continue
            pad = 0.07
            rect = Rect(x - width / 2.0 - pad, y - height / 2.0 - pad,
                        x + width / 2.0 + pad, y + height / 2.0 + pad)
            page_id = str(item.get("page") or default_page or "")
            out.setdefault(page_id, []).append(rect)
        return out

    # -- public ------------------------------------------------------------
    def solve(self) -> dict[str, Any]:
        placement_dict = self._placement_dict()
        routed: dict[str, Any] = copy.deepcopy(placement_dict)
        pages_raw = list(placement_dict.get("pages") or [])
        # Pages that disable label reservations (textbook single-stage analog
        # templates) do not need the speculative label solve at all; running
        # it and then discarding every rectangle only burns CPU.
        wants_reserved = (self.config.reserve_labels
                          and (not pages_raw
                               or any(self._page_field(page,
                                                       "route_reserve_labels",
                                                       True) is not False
                                      for page in pages_raw
                                      if isinstance(page, Mapping))))
        reserved = (self._reserved_label_rects(placement_dict)
                    if wants_reserved else {})
        if self.config.page_aware and pages_raw:
            page_rows = self._route_page_list(pages_raw, placement_dict,
                                              reserved)
        else:
            page_rows = self._route_sheet_pages(placement_dict, reserved)

        all_wires: list[dict[str, Any]] = []
        all_junctions: list[dict[str, Any]] = []
        all_opens: list[dict[str, Any]] = []
        total_length = 0.0
        total_crossings = 0
        multi = len(page_rows) > 1
        for row in page_rows:
            page_id = str(row.get("id"))
            for wire in row.get("wires") or []:
                pts = [Point(float(p[0]), float(p[1]))
                       for p in wire.get("points") or []]
                clean: list[Point] = []
                for pt in pts:
                    if not clean or abs(pt.x - clean[-1].x) > 1e-9 \
                            or abs(pt.y - clean[-1].y) > 1e-9:
                        clean.append(pt)
                if len(clean) < 2:
                    continue
                wire["points"] = [[round(p.x, 9), round(p.y, 9)]
                                  for p in clean]
                wire["page"] = page_id
                if multi:
                    wire.setdefault("sheet", row.get("sheet", ""))
                all_wires.append(wire)
            for junction in row.get("junctions") or []:
                junction["page"] = page_id
                if multi:
                    junction.setdefault("sheet", row.get("sheet", ""))
                all_junctions.append(junction)
            for opening in row.get("opens") or []:
                opening["page"] = page_id
                if multi:
                    opening.setdefault("sheet", row.get("sheet", ""))
                all_opens.append(opening)
            total_length += sum(polyline_length([Point(float(p[0]), float(p[1]))
                                                for p in wire["points"]])
                                for wire in row.get("wires") or [])
            total_crossings += _count_crossings(row.get("wires") or [])
        # Deduplicate junction points (different pages keep separate contexts).
        unique: dict[tuple[str, float, float], dict[str, Any]] = {}
        for junction in all_junctions:
            key = (str(junction.get("page") or ""), round(float(junction["x"]), 6),
                   round(float(junction["y"]), 6))
            unique[key] = junction
        routed["pages"] = page_rows
        page_of = dict(routed.get("page_of") or {})
        sizes_out = dict(routed.get("sheet_sizes") or {})
        for row in page_rows:
            page_id = str(row.get("id"))
            for ref in row.get("refs") or []:
                page_of.setdefault(str(ref), page_id)
            sizes_out.setdefault(page_id, {"w": float(row.get("w", 10.0)),
                                           "h": float(row.get("h", 14.0))})
        routed["page_of"] = page_of
        routed["sheet_sizes"] = sizes_out
        routed["wires"] = sorted(all_wires, key=lambda item: (item["net"],
                                                              item["points"]))
        routed["junctions"] = [unique[key] for key in sorted(unique)]
        routed["opens"] = sorted(all_opens, key=lambda item: (
            str(item.get("page") or ""), str(item.get("net") or ""),
            float(item.get("y", 0.0)), float(item.get("x", 0.0))))
        cost = dict(routed.get("cost") or {})
        cost["wirelength"] = round(total_length, 6)
        cost["crossings"] = int(total_crossings)
        routed["cost"] = cost
        # Aggregate bundle quality for downstream gates / probes.
        bundles_out: list[dict[str, Any]] = []
        for row in page_rows:
            for stats in row.get("bundle_stats") or []:
                item = dict(stats)
                item["page"] = row.get("id")
                bundles_out.append(item)
        routed["bundles"] = bundles_out
        local_all: list[dict[str, Any]] = []
        for row in page_rows:
            for item in row.get("local_grounds") or []:
                entry = dict(item)
                entry["page"] = str(row.get("id"))
                entry["sheet"] = str(row.get("sheet") or row.get("id"))
                local_all.append(entry)
        if local_all:
            routed["local_grounds"] = local_all
        return routed

    # -- supply sources with a local ground glyph ----------------------------
    def _localize_supply_grounds(self, model: SheetModel,
                                 result: Any) -> list[dict[str, Any]]:
        """Detach a DC supply source's ground pin from the shared ground bus.

        Textbook schematics draw the VCC battery with a local ground glyph at
        its negative terminal instead of looping a wire around the input
        terminal.  Routing that pin to the shared ground bus forces the wire
        to cross the input port line that enters from the left edge, so the
        long return is replaced by a short stub ending in a ground ladder.
        """
        out: list[dict[str, Any]] = []
        wires = getattr(result, "wires", None) or []
        if not wires:
            return out
        nets = {str(net.name): net for net in model.nets}
        power_names = {str(net.name) for net in model.nets
                       if str(net.klass) == "power"}
        pin_net = {str(p.key): str(net.name) for net in model.nets
                   for p in net.pins}
        port_nets = {str(p.get("net") or "") for p in (getattr(model, "ports", None) or [])}
        for gname, net in nets.items():
            if str(net.klass) != "ground" or gname in port_nets:
                continue
            has_source = False
            for pin in net.pins:
                comp = model.components.get(str(pin.ref))
                if comp is None or str(comp.kind).upper() not in ("V", "VAC", "I", "VREF"):
                    continue
                others = [p for p in comp.pins
                          if str(pin_net.get(str(p.key), "")) != gname]
                if len(others) != 1:
                    continue
                other_net = pin_net.get(str(others[0].key), "")
                if other_net not in ("", gname):
                    has_source = True
                    break
            if not has_source:
                continue
            # 该地网含独立电压源：全地网统一改用本地 GND 符号，删除长地排
            # 与分支导线，避免与从左进入的信号线交叉。
            wires[:] = [w for w in wires if str(w.get("net")) != gname]
            for pin in net.pins:
                direction = pin.direction
                P = (round(float(pin.point.x), 6), round(float(pin.point.y), 6))
                ex = round(float(pin.point.x) + float(direction.x) * 0.55, 6)
                ey = round(float(pin.point.y) + float(direction.y) * 0.55, 6)
                wires.append({"net": gname, "points": [[P[0], P[1]], [ex, ey]]})
                out.append({"net": gname, "x": ex, "y": ey,
                            "ref": str(pin.ref)})
        if out and getattr(result, "junctions", None):
            kept = []
            for j in result.junctions:
                jx = round(float(j.get("x", 0.0)), 6)
                jy = round(float(j.get("y", 0.0)), 6)
                branches = 0
                for wire in wires:
                    pts = [(float(a), float(b)) for a, b in (wire.get("points") or [])]
                    for a, b in zip(pts, pts[1:]):
                        if abs(a[0] - b[0]) <= 1e-6 and abs(jx - a[0]) <= 1e-6:
                            if min(a[1], b[1]) - 1e-6 <= jy <= max(a[1], b[1]) + 1e-6:
                                branches += 1
                        elif abs(a[1] - b[1]) <= 1e-6 and abs(jy - a[1]) <= 1e-6:
                            if min(a[0], b[0]) - 1e-6 <= jx <= max(a[0], b[0]) + 1e-6:
                                branches += 1
                if branches >= 3:
                    kept.append(j)
            result.junctions[:] = kept
        return out

    # -- placement normalisation -------------------------------------------
    def _placement_dict(self) -> dict[str, Any]:
        if isinstance(self.placement, (list, tuple)):
            return {"pages": list(self.placement), "poses": {},
                    "sheet_sizes": {}}
        if isinstance(self.placement, Mapping):
            return dict(self.placement)
        if hasattr(self.placement, "as_dict"):
            return dict(self.placement.as_dict())
        raise TypeError("placement must be a mapping/list, got %r"
                        % type(self.placement))

    @staticmethod
    def _page_field(page: Any, name: str, default: Any = None) -> Any:
        if isinstance(page, Mapping):
            return page.get(name, default)
        return getattr(page, name, default)

    def _page_refs(self, page: Any, poses: Mapping[str, Any]) -> list[str]:
        raw = None
        if isinstance(page, Mapping):
            raw = page.get("refs")
        else:
            refs_fn = getattr(page, "refs", None)
            if callable(refs_fn):
                try:
                    raw = refs_fn()
                except TypeError:
                    raw = None
            if raw is None:
                raw = getattr(page, "component_refs", None)
                if callable(raw):
                    raw = raw()
        if not raw:
            raw = list(poses) or [str(getattr(comp, "ref", ""))
                                  for comp in
                                  (self._page_field(page, "components") or [])]
        return [str(ref) for ref in raw if str(ref)]

    def _page_ports(self, page: Any) -> list[dict[str, Any]]:
        raw = self._page_field(page, "ports") or []
        out: list[dict[str, Any]] = []
        for item in raw:
            if isinstance(item, Mapping):
                out.append(dict(item))
            elif hasattr(item, "as_dict"):
                out.append(dict(item.as_dict()))
        return out

    def _route_page_list(self, pages: Sequence[Any],
                         placement_dict: Mapping[str, Any],
                         reserved: Mapping[str, list[Rect]] | None = None
                         ) -> list[dict[str, Any]]:
        """Route each page independently using page-local poses (v3 PageIR)."""
        global_poses = dict(placement_dict.get("poses") or {})
        sizes = dict(placement_dict.get("sheet_sizes") or {})
        sheet_by_id = {str(sheet.id): sheet for sheet in self.design.sheets}
        page_refs: list[set[str]] = [
            set(self._page_refs(page, dict(self._page_field(page, "poses") or {})))
            for page in pages
        ]
        net_pages: dict[str, list[int]] = {}
        for index, page in enumerate(pages):
            sheet_id = str(self._page_field(page, "sheet") or "")
            sheet = sheet_by_id.get(sheet_id) or (
                self.design.sheets[0] if self.design.sheets else ir.Sheet())
            for net in sheet.nets:
                if any(str(pin.component) in page_refs[index]
                       for pin in net.pins):
                    net_pages.setdefault(net.name, [])
                    if index not in net_pages[net.name]:
                        net_pages[net.name].append(index)
        rows: list[dict[str, Any]] = []
        for index, page in enumerate(pages):
            poses = dict(self._page_field(page, "poses") or {})
            refs = self._page_refs(page, poses)
            if not poses:
                poses = {ref: global_poses[ref] for ref in refs
                         if ref in global_poses}
            sheet_id = str(self._page_field(page, "sheet") or "")
            sheet = sheet_by_id.get(sheet_id)
            if sheet is None:
                sheet = self.design.sheets[0] if self.design.sheets else ir.Sheet()
                sheet_id = str(sheet.id)
            page_id = str(self._page_field(page, "id") or
                          ("%s:p%d" % (sheet_id, index + 1)))
            w, h = self._page_size(page, placement_dict, page_id, sheet_id, sizes)
            ref_set = set(refs)
            components = [comp for comp in sheet.components if comp.ref in ref_set]
            nets: list[ir.Net] = []
            page_ports = self._page_ports(page)
            for port in list(getattr(sheet, "ports", []) or []):
                if any(net.name == str(getattr(port, "net", "")) for net in nets):
                    continue  # nets is still being built below
            for net in sheet.nets:
                local_pins = [pin for pin in net.pins
                              if str(pin.component) in ref_set]
                if not local_pins:
                    continue
                nets.append(ir.Net(name=net.name, pins=local_pins,
                                   klass=net.klass,
                                   constraints=dict(net.constraints)))
            for port in list(getattr(sheet, "ports", []) or []):
                if not any(net.name == str(getattr(port, "net", ""))
                           for net in nets):
                    continue
                if any(str(item.get("name") or "") == str(getattr(port, "name", ""))
                       and str(item.get("net") or "") == str(getattr(port, "net", ""))
                       for item in page_ports):
                    continue
                pdirection = str(getattr(port, "direction", "passive"))
                if pdirection in ("", "passive"):
                    target_net = next((item for item in nets
                                       if item.name == str(getattr(port, "net", ""))),
                                      None)
                    if target_net is not None:
                        pnames = {str(getattr(pin, "pin", getattr(pin, "name", ""))).lower()
                                  for pin in target_net.pins}
                        if any(nm == "out" or nm.startswith("out")
                               or nm in ("q", "y", "z", "f", "co", "cout", "sum")
                               for nm in pnames):
                            pdirection = "out"
                        elif pnames and all(
                                nm.startswith("in") or nm in
                                ("a", "b", "c", "d", "en", "clk", "ce", "rst",
                                 "reset", "set", "j", "k", "t")
                                for nm in pnames):
                            pdirection = "in"
                page_ports.append({
                    "name": str(getattr(port, "name", "")),
                    "net": str(getattr(port, "net", "")),
                    "direction": pdirection,
                    "side": str(getattr(port, "side", "") or ""),
                    "page": page_id, "sheet": sheet_id,
                    "kind": "external", "peers": [],
                })
            for net in nets:
                pages_of_net = net_pages.get(net.name, [])
                if len(pages_of_net) < 2:
                    continue
                if any(str(port.get("net") or "") == net.name
                       for port in page_ports):
                    continue
                position = pages_of_net.index(index) if index in pages_of_net else 0
                side = "right" if position < len(pages_of_net) - 1 else "left"
                page_ports.append({
                    "name": net.name, "net": net.name,
                    "direction": "bidir", "side": side,
                    "page": page_id, "sheet": sheet_id,
                    "kind": "interpage",
                    "peers": [str(self._page_field(pages[pid], "id") or
                                  ("%s:p%d" % (sheet_id, pid + 1)))
                              for pid in pages_of_net if pid != index],
                })
            digital_page = bool(nets) and all(
                net.klass in ("digital", "power", "ground", "nc") for net in nets) and \
                sum(1 for comp in components if comp.kind in GATE_KINDS) >= 4
            # Analog sheets with three or more external outputs read better
            # with their ports on the top border above each driver column
            # than with several long horizontal buses chased to the right
            # frame.  Digital sheets keep their per-side bus logic.
            out_ports = [item for item in page_ports
                         if str(item.get("direction") or "").lower() == "out"
                         and not str(item.get("side") or "")]
            analog_kinds = {"R", "C", "L", "D", "Q", "M", "U", "V", "I",
                            "J", "T", "SW", "LED", "ZENER", "POT", "FUSE",
                            "XTAL", "RTD", "THERM", "PHOTO"}
            analog_sheet = (
                bool(nets) and bool(components) and not digital_page
                and all(net.klass not in ("digital", "clock", "bus")
                        for net in nets)
                and all(str(comp.kind) in analog_kinds for comp in components))
            if analog_sheet and len(out_ports) >= 3:
                for item in out_ports:
                    item["side"] = "top"
            # Every page port is a real electrical terminal, regardless of
            # whether the page is a pure gate-level digital sheet.  The old
            # ``port_page = digital_page`` filter silently dropped ports from
            # analog, DFF/counter/mux/adder and mixed-signal pages.
            page_port_objs = [
                ir.Port(name=str(item.get("name") or ""),
                        net=str(item.get("net") or ""),
                        direction=str(item.get("direction") or "passive"),
                        side=str(item.get("side") or "") or None)
                for item in page_ports
                if str(item.get("name") or "") and str(item.get("net") or "")
            ]
            page_sheet = ir.Sheet(
                id=page_id, components=components, nets=nets,
                ports=page_port_objs,
                constraints=list(getattr(sheet, "constraints", []) or []))
            raw_margin = self._page_field(page, "margin", None)
            try:
                page_margin = (float(raw_margin) if raw_margin is not None
                               else 0.30)
            except (TypeError, ValueError):
                page_margin = 0.30
            page_placement = {
                "poses": {ref: poses[ref] for ref in refs if ref in poses},
                "sheet_sizes": {page_id: {"w": w, "h": h}},
                "pages": [{"id": page_id, "sheet": sheet_id,
                           "w": w, "h": h,
                           **({"margin": page_margin}
                              if raw_margin is not None else {})}],
                "cost": dict(placement_dict.get("cost") or {}),
            }
            model = build_sheet_model(page_sheet, page_placement, self.symbols,
                                      margin=self.config.margin)
            page_blocks = [str(b) for b in (self._page_field(page, "blocks", []) or [])]
            if any(b.startswith("textbook_seq_") for b in page_blocks):
                # Horizontal strips (single row / two rows) release Q outputs
                # to the top or bottom border directly above/below their
                # stage; a vertical parallel register keeps Q on the right.
                xs = [float(v.get("x", 0.0)) for v in poses.values()]
                ys = [float(v.get("y", 0.0)) for v in poses.values()]
                horizontal_strip = (max(xs) - min(xs)) >= (max(ys) - min(ys)) * 0.9
                if horizontal_strip:
                    stage_ys = [float(c.pose.y) for c in model.components.values()
                                if str(c.kind).upper().startswith("DFF")]
                    logic_ys = [float(c.pose.y) for c in model.components.values()
                                if not str(c.kind).upper().startswith("DFF")]
                    all_logic_above = bool(stage_ys and logic_ys
                                           and min(logic_ys) > max(stage_ys) + 0.5)
                    mid_y = (model.bounds.y0 + model.bounds.y1) / 2.0
                    for entry in model.ports:
                        if (str(entry.get("direction") or "").lower() in ("out", "output")
                                and not str(entry.get("side") or "")):
                            if all_logic_above:
                                # Feedback gates sit above the register row: the
                                # top edge gives every Q output a short direct run
                                # instead of threading the CLK trunk underneath.
                                entry["side"] = "top"
                                continue
                            py = float(entry.get("preferred_y") or mid_y)
                            entry["side"] = "top" if py >= mid_y else "bottom"
                            if abs(py - mid_y) < 1e-6:
                                entry["side"] = "top"
            keepouts = list((reserved or {}).get(page_id) or [])
            if not keepouts and "" in (reserved or {}):
                keepouts = list((reserved or {}).get("") or [])
            if self._page_field(page, "route_reserve_labels", True) is False:
                keepouts = []
            result = self._route_sheet(model, keepouts)
            pref_by_key = {(str(item.get("name") or ""), str(item.get("net") or "")): item
                           for item in model.ports}
            for port in page_ports:
                if isinstance(port, dict):
                    match = pref_by_key.get((str(port.get("name") or ""),
                                             str(port.get("net") or "")))
                    if match:
                        if match.get("side") and not port.get("side"):
                            port["side"] = match["side"]
                        if match.get("preferred_y") is not None:
                            port["preferred_y"] = match["preferred_y"]
                        if match.get("preferred_x") is not None:
                            port["preferred_x"] = match["preferred_x"]
            row = self._page_row(page, page_id, sheet_id, w, h, refs, poses)
            row["ports"] = [dict(port) for port in page_ports
                            if isinstance(port, Mapping) and port.get("name")]
            row["wires"] = result.wires
            row["junctions"] = result.junctions
            row["opens"] = result.opens
            row["bundle_stats"] = result.bundle_stats
            row["net_names"] = [net.name for net in nets]
            row["routing"] = {"attempts": result.attempts,
                              "order": result.order,
                              "dangling": result.dangling,
                              "length": round(result.length, 6),
                              "crossings": result.crossings}
            row["local_grounds"] = self._localize_supply_grounds(model, result)
            rows.append(row)
        self._link_page_ports(rows)
        return rows

    def _page_row(self, page: Any, page_id: str, sheet_id: str, w: float,
                  h: float, refs: Sequence[str],
                  poses: Mapping[str, Any]) -> dict[str, Any]:
        if isinstance(page, Mapping):
            row = dict(page)
        elif hasattr(page, "as_dict"):
            row = dict(page.as_dict())
        else:
            row = {}
        row.update({
            "id": page_id,
            "sheet": sheet_id,
            "w": float(w),
            "h": float(h),
            "margin": float(self._page_field(page, "margin", 0.30)
                            or 0.30),
            "refs": list(refs),
            "poses": {ref: dict(pose) for ref, pose in poses.items()},
            "wires": [],
            "junctions": [],
            "opens": [],
            "ports": self._page_ports(page),
        })
        row.setdefault("frame", str(self._page_field(page, "frame", "box")))
        row.setdefault("title_block",
                       dict(self._page_field(page, "title_block", {}) or {}))
        return row

    def _page_size(self, page: Any, placement: Mapping[str, Any], page_id: str,
                   sheet_id: str, sizes: Mapping[str, Any]) -> tuple[float, float]:
        w = float(self._page_field(page, "w", 0.0) or 0.0)
        h = float(self._page_field(page, "h", 0.0) or 0.0)
        if w <= 0 or h <= 0:
            for key in (page_id, sheet_id):
                item = sizes.get(key)
                if isinstance(item, Mapping):
                    w = w or float(item.get("w", 0.0) or 0.0)
                    h = h or float(item.get("h", 0.0) or 0.0)
        if w <= 0 or h <= 0:
            w, h = 10.0, 14.0
        return w, h

    def _link_page_ports(self, rows: list[dict[str, Any]]) -> None:
        """Ensure every cross-page net has a PagePort on every page it visits."""
        net_pages: dict[str, list[str]] = {}
        for row in rows:
            page_id = str(row["id"])
            for net in row.get("net_names") or []:
                net_pages.setdefault(str(net), []).append(page_id)
        if not net_pages:
            # Derive from wires when no net_names was recorded.
            for row in rows:
                page_id = str(row["id"])
                seen: set[str] = set()
                for wire in row.get("wires") or []:
                    seen.add(str(wire.get("net") or ""))
                for net in seen:
                    if net:
                        net_pages.setdefault(net, []).append(page_id)
        for net_name, page_ids in sorted(net_pages.items()):
            if len(page_ids) < 2:
                continue
            peers = sorted(set(page_ids))
            for position, page_id in enumerate(peers):
                row = next((item for item in rows if str(item["id"]) == page_id),
                           None)
                if row is None:
                    continue
                ports = row.setdefault("ports", [])
                existing = [port for port in ports
                            if str(port.get("net") or "") == net_name]
                side = "right" if position < len(peers) - 1 else "left"
                if existing:
                    for port in existing:
                        port.setdefault("page", page_id)
                        port.setdefault("kind", "interpage")
                        port["peers"] = [pid for pid in peers if pid != page_id]
                    continue
                ports.append({"name": net_name, "net": net_name,
                              "direction": "bidir", "side": side,
                              "page": page_id, "sheet": str(row.get("sheet") or ""),
                              "kind": "interpage",
                              "peers": [pid for pid in peers if pid != page_id]})

    def _route_sheet_pages(self, placement_dict: Mapping[str, Any],
                           reserved: Mapping[str, list[Rect]] | None = None
                           ) -> list[dict[str, Any]]:
        """Route full sheets (no ``pages`` input): each sheet becomes one page."""
        sheets = [s for s in self.design.sheets
                  if self.config.sheet_id is None or s.id == self.config.sheet_id]
        if not sheets:
            raise KeyError("sheet %r not found" % (self.config.sheet_id,))
        poses = dict(placement_dict.get("poses") or {})
        sizes = dict(placement_dict.get("sheet_sizes") or {})
        rows: list[dict[str, Any]] = []
        for sheet in sheets:
            refs = [comp.ref for comp in sheet.components]
            page_poses = {ref: poses[ref] for ref in refs if ref in poses}
            size = sizes.get(sheet.id)
            if isinstance(size, Mapping):
                w = float(size.get("w", 10.0) or 10.0)
                h = float(size.get("h", 14.0) or 14.0)
            else:
                w, h = 10.0, 14.0
            model = build_sheet_model(sheet, placement_dict, self.symbols,
                                      margin=self.config.margin)
            keepouts = list((reserved or {}).get(str(sheet.id)) or [])
            if not keepouts and "" in (reserved or {}):
                keepouts = list((reserved or {}).get("") or [])
            result = self._route_sheet(model, keepouts)
            local_grounds = self._localize_supply_grounds(model, result)
            row = {
                "id": str(sheet.id), "sheet": str(sheet.id),
                "local_grounds": local_grounds,
                "w": float(w), "h": float(h),
                "margin": 0.30, "frame": "box",
                "title_block": {}, "number": len(rows) + 1,
                "total": len(sheets), "refs": refs, "poses": page_poses,
                "ports": [dict(port) for port in model.ports], "wires": result.wires,
                "junctions": result.junctions, "opens": result.opens,
                "bundle_stats": result.bundle_stats,
                "routing": {"attempts": result.attempts,
                            "order": result.order,
                            "dangling": result.dangling,
                            "length": round(result.length, 6),
                            "crossings": result.crossings},
            }
            rows.append(row)
        return rows

    # -- per-sheet routing --------------------------------------------------
    @staticmethod
    def _wire_hits_rects(wires: Sequence[Mapping[str, Any]],
                         rects: Sequence[Rect],
                         shrink: float = 0.0) -> list[Rect]:
        if not rects:
            return []
        hit: list[Rect] = []
        for rect in rects:
            if shrink > 0.0:
                rect = Rect(rect.x0 + shrink, rect.y0 + shrink,
                            rect.x1 - shrink, rect.y1 - shrink)
                if rect.width <= 0.0 or rect.height <= 0.0:
                    continue
            for wire in wires:
                pts = [Point(float(p[0]), float(p[1]))
                       for p in wire.get("points") or []]
                if any(segment_rect_intersects(a, b, rect)
                       for a, b in zip(pts, pts[1:])):
                    hit.append(rect)
                    break
        return hit

    @staticmethod
    def _inverter_keepouts(model: SheetModel,
                           keepouts: Sequence[Rect]) -> list[Rect]:
        if not getattr(model, "digital", False):
            return list(keepouts)
        inv_bodies = [comp.body_rect for comp in model.components.values()
                      if str(comp.kind).upper() in ('NOT', 'BUFFER', 'TRI',
                                                    'SCHMITT')
                      or str(comp.kind).upper().startswith('INV')]
        if not inv_bodies:
            return []
        def near_inverter(rect: Rect) -> bool:
            return any(
                rect.x0 <= body.x1 + 0.9 and rect.x1 >= body.x0 - 0.9
                and rect.y0 <= body.y1 + 1.1 and rect.y1 >= body.y0 - 1.1
                for body in inv_bodies)
        return [rect for rect in keepouts if near_inverter(rect)]

    def _route_sheet(self, model: SheetModel,
                     keepouts: Sequence[Rect] = ()) -> SheetRoute:
        keepouts = list(keepouts)
        if (getattr(model, "digital", False) and keepouts
                and len(model.components) <= 8):
            base_keepouts = list(keepouts)
        else:
            base_keepouts = self._inverter_keepouts(model, keepouts)
        result = self._route_sheet_core(model, base_keepouts)
        if base_keepouts and (result.opens or result.shorts):
            # A predicted label box must never cause an open circuit.  Keep
            # reservations when they route cleanly; otherwise fall back to
            # the solver's normal wire placement and let labels adapt.
            fallback = self._route_sheet_core(model, ())
            if (len(fallback.opens), fallback.shorts) < (len(result.opens),
                                                          result.shorts):
                result = fallback
                base_keepouts = []
        # Adaptive label protection: start with the inverter labels that sit in
        # dense gate columns, then add only those natural label boxes the
        # actual wires crossed and reroute.  This keeps labels attached to
        # their own gate without reserving every text box up front (which
        # over-constrains large counter/decoder pages).
        if (getattr(model, "digital", False) and keepouts
                and not result.opens and not result.shorts):
            active = list(base_keepouts)
            for _iteration in range(2):
                hits = [rect for rect in self._wire_hits_rects(
                            result.wires, keepouts, shrink=0.045)
                        if rect not in active]
                if not hits or len(hits) > 2:
                    break
                candidate_keepouts = active + hits
                alternative = self._route_sheet_core(model, candidate_keepouts)
                if alternative.opens or alternative.shorts:
                    break
                remaining = self._wire_hits_rects(alternative.wires, keepouts,
                                                  shrink=0.045)
                old_hits = self._wire_hits_rects(result.wires, keepouts,
                                                 shrink=0.045)
                if len(remaining) < len(old_hits):
                    result = alternative
                    active = candidate_keepouts
                else:
                    break
        pruned = _prune_wire_foliage(model, result.wires)
        if pruned:
            result.wires = pruned
            # 丢弃剪枝后不再有三岔的旧结点标记（避免 DRC-008 假结点）
            def _branch_dirs(pt: tuple[float, float],
                             net_name: str) -> set[tuple[int, int]]:
                dirs: set[tuple[int, int]] = set()
                for w in pruned:
                    if str(w.get("net") or "") != net_name:
                        continue
                    pts = [(float(p[0]), float(p[1]))
                           for p in w.get("points") or []]
                    for a, b in zip(pts, pts[1:]):
                        for end, other in ((a, b), (b, a)):
                            if abs(end[0]-pt[0]) > 2e-4 or abs(end[1]-pt[1]) > 2e-4:
                                continue
                            dx, dy = other[0]-pt[0], other[1]-pt[1]
                            if abs(dx) >= abs(dy) and abs(dx) > 1e-9:
                                dirs.add((1 if dx > 0 else -1, 0))
                            elif abs(dy) > 1e-9:
                                dirs.add((0, 1 if dy > 0 else -1))
                        # 端点落在另一条导线中段的情形
                        dx, dy = b[0]-a[0], b[1]-a[1]
                        if abs(dx) > 1e-9 and abs(dy) <= 1e-9:
                            if abs(pt[1]-a[1]) <= 2e-4 and min(a[0], b[0]) + 2e-4 < pt[0] < max(a[0], b[0]) - 2e-4:
                                dirs.add((1, 0)); dirs.add((-1, 0))
                        elif abs(dy) > 1e-9 and abs(dx) <= 1e-9:
                            if abs(pt[0]-a[0]) <= 2e-4 and min(a[1], b[1]) + 2e-4 < pt[1] < max(a[1], b[1]) - 2e-4:
                                dirs.add((0, 1)); dirs.add((0, -1))
                return dirs
            kept_j = []
            for junc in result.junctions or []:
                pt = (float(junc.get("x", 0.0)), float(junc.get("y", 0.0)))
                jnet = str(junc.get("net") or "")
                candidates = [jnet] if jnet else [str(w.get("net") or "") for w in pruned]
                if any(len(_branch_dirs(pt, nm)) >= 3 for nm in set(candidates)):
                    kept_j.append(junc)
            result.junctions = kept_j
            try:
                result.length = round(sum(
                    polyline_length([Point(float(p[0]), float(p[1]))
                                     for p in w.get("points") or []])
                    for w in pruned), 6)
            except Exception:
                pass
        return result

    def _route_sheet_core(self, model: SheetModel,
                          keepouts: Sequence[Rect] = ()) -> SheetRoute:
        prep = self._prepare(model, keepouts)
        orders = self._candidate_orders(model, prep.registry)
        best: SheetRoute | None = None
        best_score: tuple[Any, ...] | None = None
        attempt_cap = self.config.max_order_restarts
        if len(model.nets) <= 4:
            attempt_cap = max(attempt_cap, 24)
        # Multi-start only paid for hard nets before.  A clean route from the
        # first ordering can still contain long feedback detours, so compare a
        # few deterministic orderings on geometric cost instead of stopping at
        # the first conflict-free result.
        attempt_cap = max(attempt_cap, 6 if len(model.nets) <= 20 else 4)
        clean_seen = 0
        import os as _os
        import sys as _sys
        try:
            _cpu_count = len(_os.sched_getaffinity(0))
        except Exception:
            _cpu_count = _os.cpu_count() or 1
        _parallel_orders = _os.environ.get("DSH_MECH_PARALLEL_ORDERS", "1")
        _parallel_backend = ""
        if (_cpu_count >= 2
                and _parallel_orders != "0"
                and (len(model.nets) >= 5
                     or getattr(prep.grid, "node_count", 0) >= 2500)):
            if _sys.platform.startswith("linux"):
                _parallel_backend = "fork"
            elif _sys.platform == "win32" or _parallel_orders == "spawn":
                # Windows uses a persistent spawn pool; ``spawn`` is also
                # accepted on POSIX so tests can exercise the Windows path.
                _parallel_backend = "spawn"

        def _consider(result: "SheetRoute", order: Sequence[NetSpec],
                      attempt_index: int) -> bool:
            nonlocal best, best_score, clean_seen
            result.attempts = attempt_index + 1
            result.order = [net.name for net in order]
            soft_hits = 0.0
            soft = getattr(prep.grid, "soft_rects", None)
            if soft:
                for wire in result.wires:
                    pts = [Point(float(pt[0]), float(pt[1]))
                           for pt in wire.get("points") or []]
                    for pa, pb in zip(pts, pts[1:]):
                        if any(segment_rect_intersects(pa, pb, rect)
                               for rect in soft):
                            soft_hits += abs(pa.x - pb.x) + abs(pa.y - pb.y)
            weighted = round(result.length + 6.0 * result.crossings
                             + 4.0 * soft_hits, 6)
            if getattr(model, "digital", False):
                score = (len(result.opens), result.shorts,
                         len(result.stitched), weighted, result.dangling,
                         round(result.length, 6), result.crossings, soft_hits)
            else:
                score = (len(result.opens), result.shorts,
                         len(result.stitched), result.dangling, weighted,
                         round(result.length, 6), result.crossings, soft_hits)
            if best is None or score < best_score:  # type: ignore[operator]
                best = result
                best_score = score
            if not result.opens and not result.shorts:
                clean_seen += 1
                if clean_seen >= min(2, attempt_cap):
                    return True
            return False

        attempt_orders = list(orders[:attempt_cap])
        if _parallel_backend and len(attempt_orders) > 1:
            # More cores can speculatively evaluate more orderings at once.
            # Consumption stays strictly in original order, so the selected
            # route/score/stopping condition is identical regardless of count.
            if _parallel_backend == "spawn":
                spawn_max = min(3, len(attempt_orders), max(2, _cpu_count))
                executor = _get_spawn_executor(spawn_max)
                pending_f: dict[int, tuple[Sequence[NetSpec], Any]] = {}
                next_launch = 0
                next_consume = 0
                pool_ok = executor is not None

                def _submit_one() -> bool:
                    nonlocal next_launch, pool_ok
                    if not pool_ok:
                        return False
                    attempt_index = next_launch
                    order = attempt_orders[attempt_index]
                    try:
                        fut = executor.submit(
                            _parallel_order_pool_worker,
                            self, model, prep, order)
                    except Exception:
                        pool_ok = False
                        _spawn_executor_failed()
                        return False
                    pending_f[attempt_index] = (order, fut)
                    next_launch += 1
                    return True

                if pool_ok:
                    for _ in range(min(2, spawn_max)):
                        if not _submit_one():
                            break
                try:
                    while next_consume < len(attempt_orders):
                        if not pool_ok:
                            for idx in range(next_consume, len(attempt_orders)):
                                order = attempt_orders[idx]
                                result = self._route_ordered(model, prep, order)
                                if _consider(result, order, idx):
                                    next_consume = idx + 1
                                    break
                            else:
                                next_consume = len(attempt_orders)
                            break
                        order, fut = pending_f.pop(next_consume)
                        try:
                            result = fut.result()
                        except Exception:
                            pool_ok = False
                            _spawn_executor_failed()
                            result = self._route_ordered(model, prep, order)
                        if _consider(result, order, next_consume):
                            next_consume += 1
                            break
                        next_consume += 1
                        while (pool_ok and len(pending_f) < spawn_max
                               and next_launch < len(attempt_orders)):
                            if not _submit_one():
                                break
                finally:
                    if not pool_ok:
                        _drop_spawn_executor(wait=False)
                    for _o, fut in pending_f.values():
                        try:
                            fut.cancel()
                        except Exception:
                            pass
            else:
                import multiprocessing as _mp
                ctx = _mp.get_context("fork")
                max_parallel = min(4, len(attempt_orders), max(2, _cpu_count))
                pending: dict[int, tuple[Sequence[NetSpec], Any, Any]] = {}
                next_launch = 0
                next_consume = 0
                stopped = False

                def _launch_one() -> None:
                    nonlocal next_launch
                    attempt_index = next_launch
                    order = attempt_orders[attempt_index]
                    parent_conn, child_conn = ctx.Pipe(duplex=False)
                    proc = ctx.Process(
                        target=_parallel_order_worker,
                        args=(self, model, prep, order, child_conn))
                    proc.daemon = True
                    proc.start()
                    child_conn.close()
                    pending[attempt_index] = (order, proc, parent_conn)
                    next_launch += 1

                for _ in range(min(2, max_parallel)):
                    _launch_one()
                try:
                    while next_consume < len(attempt_orders):
                        order, proc, parent_conn = pending.pop(next_consume)
                        try:
                            payload = parent_conn.recv()
                        except EOFError:
                            payload = ("error", "worker exited without a result")
                        finally:
                            parent_conn.close()
                        proc.join()
                        if payload[0] == "ok":
                            result = payload[1]
                        else:
                            result = self._route_ordered(model, prep, order)
                        if _consider(result, order, next_consume):
                            stopped = True
                            next_consume += 1
                            break
                        next_consume += 1
                        while (len(pending) < max_parallel
                               and next_launch < len(attempt_orders)):
                            _launch_one()
                finally:
                    for _order, proc, parent_conn in list(pending.values()):
                        try:
                            parent_conn.close()
                        except Exception:
                            pass
                        if proc.is_alive():
                            proc.terminate()
                        proc.join()
        else:
            for attempt_index, order in enumerate(attempt_orders):
                result = self._route_ordered(model, prep, order)
                if _consider(result, order, attempt_index):
                    break
        assert best is not None
        # Complete-rip-up retries: every still-open net is promoted to the
        # front of the queue (together with nets promoted in earlier rounds)
        # so it can claim corridors before its blockers.  Repeat until no
        # progress; this is the "rip everything that stands in the way" pass.
        promoted: list[str] = []
        for _round in range(3):
            if not best.opens and not best.shorts:
                break
            failed: list[str] = []
            for opening in best.opens:
                name = str(opening.get("net") or "")
                if name and name not in failed:
                    failed.append(name)
            for name in best.stitched:
                if name not in failed:
                    failed.append(name)
            new = [name for name in failed if name not in promoted]
            if not new and promoted:
                break
            promoted.extend(new)
            rest = [net for net in self._order_nets(model.nets, prep.registry)
                    if net.name not in promoted]
            prioritized = [_net_by_name(model.nets, name) for name in promoted] + rest
            candidate = self._route_ordered(model, prep, prioritized)
            candidate.attempts = len(orders[:self.config.max_order_restarts]) + _round + 1
            candidate.order = [net.name for net in prioritized]
            score = (len(candidate.opens), candidate.shorts,
                     len(candidate.stitched), candidate.dangling,
                     round(candidate.length, 6), candidate.crossings)
            if score < best_score:  # type: ignore[operator]
                best = candidate
                best_score = score
            else:
                break
        best.bundle_stats = self._bundle_quality(model, prep, best)
        return best

    def _prepare(self, model: SheetModel,
                 keepouts: Sequence[Rect] = ()) -> _Prepared:
        config = self.config
        body_obstacles = [rect.expand(config.body_margin)
                          for rect in model.bodies]
        obstacle_by_ref = {ref: body_obstacles[index]
                           for index, ref in enumerate(model.components)}
        obstacles = list(body_obstacles)
        soft_keepouts: list[Rect] = []
        for rect in keepouts:
            expanded = rect.expand(0.03)
            # Never let a predicted label box swallow a pin or symbol body:
            # keep only the part of the reservation in open space.
            if any(expanded.x0 <= pin.point.x <= expanded.x1
                   and expanded.y0 <= pin.point.y <= expanded.y1
                   for comp in model.components.values()
                   for pin in comp.pins):
                continue
            soft_keepouts.append(expanded)

        terminals_by_net: dict[str, list[Terminal]] = {}
        escape_points: list[Point] = []
        chosen: list[tuple[str, Point]] = []
        all_escape_options: dict[tuple[str, str], list[tuple[Point,
                                                             tuple[tuple[Point, Point], ...] | None]]] = {}
        pin_points_by_net = {net.name: [pin.point for pin in net.pins]
                             for net in model.nets}
        # Optional deterministic alpha port-order variant.  Mutating the
        # model's preferred coordinates (instead of the returned slot list)
        # keeps every consumer -- router, pruning and label annotations -- on
        # the same geometry.
        _perm = getattr(self.config, "port_order_perm", None)
        if _perm is not None:
            import itertools as _it
            _pgroups: dict[str, list[dict[str, Any]]] = {}
            for entry in model.ports:
                if not isinstance(entry, dict):
                    continue
                direction = str(entry.get("direction") or "passive").lower()
                side_a = str(entry.get("side") or "").lower()
                if side_a not in ("left", "right", "top", "bottom"):
                    side_a = "left" if direction in ("in", "input") else "right"
                if side_a == "left":
                    _pgroups.setdefault(side_a, []).append(entry)
            for side_a, group in _pgroups.items():
                k = len(group)
                if k < 2 or k > 4:
                    continue
                ordered = sorted(group, key=lambda x: str(x.get("name") or ""))
                key_c = "preferred_x" if side_a in ("top", "bottom") else "preferred_y"
                vals = sorted(float(x.get(key_c) or 0.0) for x in group)
                perms = list(_it.permutations(range(k)))
                _chosen_perm = perms[int(_perm) % len(perms)]
                for i, ent in enumerate(ordered):
                    ent[key_c] = vals[_chosen_perm[i]]
        elif getattr(self.config, "port_order_alpha", False):
            alpha_groups: dict[str, list[dict[str, Any]]] = {}
            for entry in model.ports:
                if not isinstance(entry, dict):
                    continue
                direction = str(entry.get("direction") or "passive").lower()
                side_a = str(entry.get("side") or "").lower()
                if side_a not in ("left", "right", "top", "bottom"):
                    side_a = "left" if direction in ("in", "input") else "right"
                alpha_groups.setdefault(side_a, []).append(entry)
            for side_a, group in alpha_groups.items():
                if len(group) < 2:
                    continue
                ordered = sorted(group, key=lambda x: str(x.get("name") or ""))
                if side_a in ("left", "right"):
                    vals = sorted((float(x.get("preferred_y") or 0.0) for x in group), reverse=True)
                    for ent, val in zip(ordered, vals):
                        ent["preferred_y"] = val
                else:
                    vals = sorted(float(x.get("preferred_x") or 0.0) for x in group)
                    for ent, val in zip(ordered, vals):
                        ent["preferred_x"] = val
        port_slots = _port_slots(
            model.ports,
            float(getattr(model, "page_width", 0.0) or model.bounds.width),
            float(getattr(model, "page_height", 0.0) or model.bounds.height),
            margin=float(getattr(model, "page_margin", 0.30)))
        # Keep wires off the fixed port-name text drawn inside the frame.
        for slot in port_slots:
            side = str(slot.get("side") or "left")
            x, y = float(slot["x"]), float(slot["y"])
            name = str(slot.get("name") or "")
            width = max(0.42, 0.24 * len(name) + 0.12)
            height = 0.46
            if side == "left":
                tx = x + 0.18
                rect = Rect(tx - 0.04, y + 0.28 - height / 2.0,
                            tx + width + 0.04, y + 0.28 + height / 2.0)
            elif side == "right":
                tx = x - 0.18
                rect = Rect(tx - width - 0.04, y + 0.28 - height / 2.0,
                            tx + 0.04, y + 0.28 + height / 2.0)
            else:
                rect = Rect(x - width / 2.0 - 0.04,
                            y - height / 2.0 - 0.04,
                            x + width / 2.0 + 0.04,
                            y + height / 2.0 + 0.04)
            obstacles.append(rect)
        port_by_net: dict[str, dict[str, Any]] = {}
        port_terminal_by_net: dict[str, Terminal] = {}
        all_port_points: list[Point] = []
        for slot in port_slots:
            net_name = str(slot["net"])
            port_by_net.setdefault(net_name, slot)
            port_point = Point(float(slot["x"]), float(slot["y"]))
            escape_points.append(port_point)
            side = str(slot.get("side") or "left")
            if side == "left":
                inward = Point(1.0, 0.0)
            elif side == "right":
                inward = Point(-1.0, 0.0)
            elif side == "top":
                inward = Point(0.0, -1.0)
            else:
                inward = Point(0.0, 1.0)
            interior = Point(port_point.x + inward.x * 0.35,
                             port_point.y + inward.y * 0.35)
            for stub_len in (0.35, 0.28, 0.22, 0.16, 0.12, 0.08):
                candidate = Point(port_point.x + inward.x * stub_len,
                                  port_point.y + inward.y * stub_len)
                blocked_stub = any(
                    segment_rect_intersects(port_point, candidate, rect)
                    for rect in obstacles)
                if not blocked_stub:
                    interior = candidate
                    break
            escape_points.append(interior)
            all_port_points.extend([port_point, interior])
            if net_name not in port_terminal_by_net:
                port_terminal_by_net[net_name] = Terminal(
                    pin_point=port_point, route_point=interior,
                    stub=((port_point, interior),))
        for net in model.nets:
            terminals: list[Terminal] = []
            escape_options: dict[tuple[str, str], list[tuple[Point,
                                                            tuple[tuple[Point, Point], ...] | None]]] = {}
            has_port = net.name in port_by_net and net.klass != "nc"
            routable = net.klass != "nc" and (
                len(net.pins) > 1 or len(net.pins) == 1)
            if routable:
                reserved = [point for name, points in pin_points_by_net.items()
                            if name != net.name for point in points]
                reserved.extend(all_port_points)
                soft = [(name, point) for name, point in chosen]
                for pin in net.pins:
                    options = self._escape_candidates(
                        pin, model, obstacles, obstacle_by_ref, reserved, soft,
                        net.name, limit=3)
                    if options:
                        escape_point, stub = options[0]
                    else:
                        escape_point, stub = pin.point, None
                        options = [(pin.point, None)]
                    terminals.append(Terminal(pin_point=pin.point,
                                              route_point=escape_point,
                                              stub=stub))
                    for candidate_escape, _candidate_stub in options:
                        escape_points.append(candidate_escape)
                    chosen.append((net.name, escape_point))
                    escape_options[(net.name, pin.key)] = options
                if has_port:
                    terminals.append(port_terminal_by_net[net.name])
            terminals_by_net[net.name] = terminals
            all_escape_options.update(escape_options)

        grid = self._build_grid(model, escape_points, obstacles, soft_keepouts)
        # Soft label zones: strongly discouraged in A* via a per-length
        # penalty, but never allowed to turn into an open circuit.
        # Digital gate arrays already have tidy label rows and dense local
        # channels; reserving every gate label there forces long detours.
        grid.soft_rects = list(soft_keepouts)
        grid.soft_penalty = 40.0
        constraints: list[dict[str, Any]] = list(model.constraints or [])
        for net in model.nets:
            raw = net.constraints.get("route")
            if isinstance(raw, list):
                constraints.extend(item for item in raw if isinstance(item, dict))
        bundles = detect_bundles(model.nets, config, constraints)
        port_nets = {str(slot["net"]) for slot in port_slots
                     if any(net.name == str(slot["net"])
                            for net in model.nets)}
        return _Prepared(model=model, obstacles=obstacles,
                         obstacle_by_ref=obstacle_by_ref,
                         terminals_by_net=terminals_by_net,
                         escape_points=escape_points, grid=grid,
                         bundles=bundles, registry=BundleRegistry(bundles),
                         port_nets=port_nets, port_by_net=port_by_net,
                         escape_options=all_escape_options)

    def _opamp_network_rail_page(self, model: SheetModel) -> bool:
        """True when the whole sheet is one placed multi-opamp textbook block.

        Multi-opamp analog blocks (instrumentation amplifier, state-variable
        filter) are laid out around long shared feedback/ground buses where a
        deterministic perimeter rail reads best.  Simple single-device and
        gate pages keep the ordinary A* rail routing, which is shorter there.
        """
        raw = self.placement
        blocks = (raw.get("blocks") if isinstance(raw, Mapping)
                  else getattr(raw, "blocks", None))
        if not blocks or not model.components:
            return False
        refs = {str(ref) for ref in model.components}
        for block in blocks:
            if not isinstance(block, Mapping):
                continue
            if str(block.get("kind") or "") != "opamp_network":
                continue
            brefs = {str(ref) for ref in (block.get("refs") or [])}
            if refs and refs.issubset(brefs):
                return True
        return False

    def _route_ordered(self, model: SheetModel, prep: _Prepared,
                       order: Sequence[NetSpec]) -> SheetRoute:
        config = self.config
        rail_bus_page = self._opamp_network_rail_page(model)
        store = RouteStore()
        for net in model.nets:
            terminals = prep.terminals_by_net.get(net.name, [])
            reserved_points = [pin.point for pin in net.pins] + [
                terminal.route_point for terminal in terminals
                if terminal.stub is None]
            port_slot = prep.port_by_net.get(net.name)
            if port_slot is not None:
                px, py = float(port_slot["x"]), float(port_slot["y"])
                for terminal in terminals:
                    if (abs(terminal.pin_point.x - px) < 1e-6
                            and abs(terminal.pin_point.y - py) < 1e-6):
                        reserved_points.append(terminal.pin_point)
                        reserved_points.append(terminal.route_point)
            store.set_pin_points(net.name, reserved_points)

        routed: dict[str, CleanResult] = {}
        opens: list[dict[str, Any]] = []
        pending: list[NetSpec] = list(order)
        given_up: set[str] = set()
        stitched: list[str] = []
        bundle_done: set[str] = set()
        bundle_failed: set[str] = set()
        bundle_stats: dict[str, dict[str, Any]] = {}
        ripups = 0
        rounds = 0
        # Every round pops exactly one pending net, and a rip-up puts at most
        # ``ripup_batch`` victims back into the queue.  Bound the total
        # iterations by the actual work budget rather than a fixed small
        # constant, otherwise a busy queue is cut off mid-flight and the
        # popped-but-not-yet-rerouted victims silently lose their wires.
        round_limit = max(int(config.max_rounds),
                          len(model.nets) + int(config.max_ripup) + 8)

        while pending and rounds < round_limit:
            rounds += 1
            net = pending.pop(0)
            name = net.name
            if name in routed or name in given_up:
                continue
            terminals = prep.terminals_by_net.get(name, [])
            if len(terminals) <= 1:
                # A single-pin, port-less net is an intentional open terminal
                # (e.g. an unused supply rail / NC pin).  Drawing a pin-escape
                # stub into empty space creates a real dangling wire that DRC
                # and the exam gate both flag; the net-label solver attaches
                # the rail/ground symbol to the pin directly instead.
                routed[name] = CleanResult(wires=[], junctions=[],
                                           segment_count=0)
                continue
            bundle = prep.registry.bundle_of(name)
            if (bundle is not None and config.bundle_parallel
                    and prep.registry.is_leader(name)
                    and bundle.name not in bundle_done
                    and bundle.name not in bundle_failed):
                plan = plan_parallel_bundle(
                    bundle, {item.name: item for item in model.nets},
                    prep.terminals_by_net, prep.grid, store, config,
                    prep.obstacles, model.bounds)
                bundle_done.add(bundle.name)
                if plan is not None:
                    for member, clean in plan.routed.items():
                        routed[member] = clean
                        store.add_net(member, segments_from_wires(clean.wires))
                    bundle_stats[bundle.name] = plan.stats
                    continue
                bundle_failed.add(bundle.name)

            active_terminals = self._active_terminals(net, prep, store)
            # Power / ground rails use a deterministic straight bus on the
            # outside of the component field.  Letting A* connect several
            # ground pins by minimum length often snakes a horizontal trunk
            # through the middle of the drawing (hugging a component row);
            # a perimeter bus is both textbook-standard and predictable.
            if (rail_bus_page
                    and net.klass in ("ground", "power")
                    and len(active_terminals) >= 3
                    and not any(terminal.stub is None
                                for terminal in active_terminals)):
                bus = self._route_rail_bus(net, active_terminals, prep, store)
                if bus is not None and self._pins_covered(bus, active_terminals):
                    routed[name] = bus
                    store.add_net(name, segments_from_wires(bus.wires))
                    continue
            # On digital pages a multi-pin port net gets the deterministic
            # comb first: A* tends to loop around the outside of the frame
            # because the port arrow sits on every border lane.
            if (getattr(model, "digital", False)
                    and name in prep.port_by_net and len(net.pins) > 1):
                tree = self._route_digital_port_tree(
                    net, active_terminals, prep, store)
                if tree is not None and self._pins_covered(
                        tree, active_terminals):
                    routed[name] = tree
                    store.add_net(name, segments_from_wires(tree.wires))
                    continue
            result = route_net(net, active_terminals, prep.grid, store, config,
                               prep.registry)
            clean = (cleanup_net(result.segments,
                                 [terminal.pin_point
                                  for terminal in active_terminals])
                     if result.segments else None)
            valid = (result.ok and clean is not None
                     and self._pins_covered(clean, active_terminals)
                     and self._segments_safe(result.segments, name, model,
                                             prep, store))
            if valid and clean is not None:
                routed[name] = clean
                store.add_net(name, segments_from_wires(clean.wires))
                continue
            if not valid and name in prep.port_nets:
                port_clean = self._route_port_net(net, active_terminals,
                                                  prep, store)
                if port_clean is not None and self._pins_covered(
                        port_clean, active_terminals):
                    routed[name] = port_clean
                    store.add_net(name, segments_from_wires(port_clean.wires))
                    continue
                if (getattr(model, "digital", False)
                        and name in prep.port_by_net and len(net.pins) > 1):
                    tree = self._route_digital_port_tree(
                        net, active_terminals, prep, store)
                    if tree is not None and self._pins_covered(
                            tree, active_terminals):
                        routed[name] = tree
                        store.add_net(name, segments_from_wires(tree.wires))
                        continue

            # ---- failure: complete rip-up -----------------------------------
            blockers = self._find_blockers(result, terminals, prep.grid, store)
            victims: list[str] = []
            for blocker in blockers:
                if blocker == name or blocker not in routed:
                    continue
                if blocker in given_up:
                    continue
                victims.append(blocker)
            # Never rip a power / ground / clock trunk if a signal net can be
            # rerouted instead: rails fan out to many pins and losing one of
            # them costs far more than rerouting a local signal.
            preferred = [
                victim for victim in victims
                if (_net_by_name(model.nets, victim).klass
                    not in ("power", "ground", "clock"))
            ]
            if preferred:
                victims = preferred
            victims = victims[:max(1, config.ripup_batch)]
            if victims and ripups + len(victims) <= config.max_ripup:
                for victim in victims:
                    routed.pop(victim, None)
                    store.remove_net(victim)
                retry = [net]
                retry.extend(_net_by_name(model.nets, victim)
                             for victim in victims)
                pending = retry + pending
                ripups += len(victims)
                continue

            # Never fabricate stitches / duplicate wires to hide a failed
            # connection: drop the partial geometry and report every
            # uncovered terminal as an explicit open so the outer retry
            # loop and the DRC / exam gates see the real failure.
            routed[name] = CleanResult(wires=[], junctions=[],
                                       segment_count=0)
            for terminal in active_terminals:
                opens.append({"net": name,
                              "x": round(float(terminal.pin_point.x), 6),
                              "y": round(float(terminal.pin_point.y), 6)})
            given_up.add(name)

        # Guard against an early loop exit: every routable net must either be
        # routed or explicitly reported open; never drop it silently.
        for leftover in pending:
            if leftover.name in routed or leftover.name in given_up:
                continue
            if leftover.klass == "nc":
                continue
            routed[leftover.name] = CleanResult(wires=[], junctions=[],
                                                segment_count=0)
            for terminal in prep.terminals_by_net.get(leftover.name, []):
                opens.append({"net": leftover.name,
                              "x": round(float(terminal.pin_point.x), 6),
                              "y": round(float(terminal.pin_point.y), 6)})
            given_up.add(leftover.name)
        for net in model.nets:
            if net.klass == "nc" or net.name in routed:
                continue
            routed[net.name] = CleanResult(wires=[], junctions=[],
                                           segment_count=0)
            for terminal in prep.terminals_by_net.get(net.name, []):
                opens.append({"net": net.name,
                              "x": round(float(terminal.pin_point.x), 6),
                              "y": round(float(terminal.pin_point.y), 6)})

        wires: list[dict[str, Any]] = []
        junctions: list[dict[str, float]] = []
        for net in model.nets:
            clean = routed.get(net.name)
            if clean is None:
                continue
            for polyline in clean.wires:
                if len(polyline) < 2:
                    continue
                points = [[round(p.x, 6), round(p.y, 6)] for p in polyline]
                wires.append({"net": net.name, "points": points})
            for junction in clean.junctions:
                junctions.append({"x": round(junction.x, 6),
                                  "y": round(junction.y, 6)})
        wires.sort(key=lambda item: (item["net"], item["points"]))
        opens.sort(key=lambda item: (item["net"], item["y"], item["x"]))
        length = sum(polyline_length([Point(float(p[0]), float(p[1]))
                                      for p in wire["points"]])
                     for wire in wires)
        return SheetRoute(wires=wires, junctions=junctions, opens=opens,
                          length=length, crossings=_count_crossings(wires),
                          dangling=_dangling_count(model, wires),
                          shorts=_short_count(wires),
                          stitched=sorted(set(stitched)),
                          bundle_stats=list(bundle_stats.values()))

    # -- result checks ------------------------------------------------------
    def _active_terminals(self, net: NetSpec, prep: _Prepared,
                          store: RouteStore) -> list[Terminal]:
        """Swap a pin's primary escape for a safe fallback when it is blocked."""
        terminals = list(prep.terminals_by_net.get(net.name, []))
        active: list[Terminal] = []
        for index, pin in enumerate(net.pins):
            if index >= len(terminals):
                break
            terminal = terminals[index]
            if terminal.stub is None:
                active.append(terminal)
                continue
            options = prep.escape_options.get((net.name, pin.key)) or [
                (terminal.route_point, terminal.stub)]
            chosen = terminal
            for escape, stub in options:
                if stub is None:
                    continue
                if self._stub_safe(net.name, stub, store):
                    chosen = Terminal(pin_point=terminal.pin_point,
                                      route_point=escape, stub=stub)
                    break
            active.append(chosen)
        active.extend(terminals[len(net.pins):])
        return active

    def _stub_safe(self, net: str, stub: Sequence[tuple[Point, Point]],
                   store: RouteStore) -> bool:
        for a, b in stub or ():
            blocked, _extra, _cross = store.check_edge(
                net, a, b, self.config.cross_cost, self.config.allow_crossings,
                self.config.wire_clearance,
                getattr(self.config, "pin_clearance", 0.0))
            if blocked:
                return False
        return True

    @staticmethod
    def _pins_covered(clean: CleanResult, terminals: Sequence[Terminal],
                      allow_partial: bool = False) -> bool:
        from ..geometry import on_segment
        missing = 0
        for terminal in terminals:
            covered = any(on_segment(a, b, terminal.pin_point)
                          for wire in clean.wires
                          for a, b in zip(wire, wire[1:]))
            if not covered:
                missing += 1
        if allow_partial:
            return missing < len(terminals)
        return missing == 0

    def _segments_safe(self, segments: Sequence[tuple[Point, Point]], net: str,
                       model: SheetModel, prep: _Prepared,
                       store: RouteStore) -> bool:
        if not segments:
            return False
        inner_bodies = []
        for rect in model.bodies:
            inner = rect.expand(-0.001)
            if inner.width > 0 and inner.height > 0:
                inner_bodies.append(inner)
        for a, b in segments:
            if abs(a.x - b.x) > EPS and abs(a.y - b.y) > EPS:
                return False
            if not (model.bounds.x0 - EPS <= a.x <= model.bounds.x1 + EPS
                    and model.bounds.y0 - EPS <= a.y <= model.bounds.y1 + EPS
                    and model.bounds.x0 - EPS <= b.x <= model.bounds.x1 + EPS
                    and model.bounds.y0 - EPS <= b.y <= model.bounds.y1 + EPS):
                return False
            if any(segment_rect_intersects(a, b, body) for body in inner_bodies):
                return False
            blocked, _extra, _cross = store.check_edge(
                net, a, b, self.config.cross_cost, self.config.allow_crossings,
                self.config.wire_clearance,
                getattr(self.config, "pin_clearance", 0.0),
                allow_node_crossings=True)
            if blocked:
                return False
        return True

    def _bundle_quality(self, model: SheetModel, prep: _Prepared,
                        result: SheetRoute) -> list[dict[str, Any]]:
        wires_by_net: dict[str, list[list[Point]]] = {}
        for wire in result.wires:
            wires_by_net.setdefault(str(wire["net"]), []).append(
                [Point(float(p[0]), float(p[1])) for p in wire["points"]])
        stats: list[dict[str, Any]] = []
        for bundle in prep.bundles:
            if any(wires_by_net.get(name) for name in bundle.nets):
                stats.append(bundle_report(
                    bundle, wires_by_net,
                    tolerance=self.config.bundle_length_tolerance,
                    min_parallel=self.config.bundle_min_parallel,
                    require_equal_length=(bundle.kind == "differential")))
        return stats

    # -- escape points ------------------------------------------------------
    def _escape_candidates(self, pin: Any, model: SheetModel,
                           obstacles: Sequence[Rect],
                           obstacle_by_ref: Mapping[str, Rect],
                           reserved: Sequence[Point] = (),
                           soft_reserved: Sequence[tuple[str, Point]] = (),
                           net_name: str = "", limit: int = 1
                           ) -> list[tuple[Point, tuple[tuple[Point, Point], ...] | None]]:
        """Return up to ``limit`` valid escape points, best first.

        The first is the primary stub; the others are fallbacks used when the
        primary is later blocked by an already-routed net.  All candidates are
        added to the routing grid so a fallback is immediately routable.
        """
        config = self.config
        component = model.components.get(pin.ref)
        own_body: Rect | None = component.body_rect if component is not None else None
        own_obstacle = obstacle_by_ref.get(pin.ref)
        direction = self._outward_direction(pin, own_body)
        perpendicular = Point(-direction.y, direction.x)
        min_separation = max(config.grid * 0.4, 0.15)

        required = 0.0
        if own_body is not None and _rect_contains_point(own_body, pin.point):
            if direction.x > 0:
                required = own_body.x1 - pin.point.x + config.body_margin
            elif direction.x < 0:
                required = pin.point.x - own_body.x0 + config.body_margin
            elif direction.y > 0:
                required = own_body.y1 - pin.point.y + config.body_margin
            elif direction.y < 0:
                required = pin.point.y - own_body.y0 + config.body_margin
        base = max(config.escape, required + config.grid * 0.5)
        distances = [base, base + config.grid, base + 2 * config.grid,
                     0.25, 0.4, 0.6, base + 4 * config.grid,
                     base + 6 * config.grid]
        # 引脚贴着图框时（如 IC/运放最右侧输出脚距 bounds 仅 0.2 格），上面
        # 的固定逃逸距离全部越界 → 没有候选 → 端子留在本体障碍内 → A* 无法
        # 起步 → 整个网络被丢弃并报开路。这里按“到图框的实际余量”补几档
        # 自适应逃逸距离（仍必须越过本体膨胀区），只在常规候选全部越界时
        # 才会被用到，不影响已能正常逃逸的引脚。
        if direction.x > 0:
            room = model.bounds.x1 - pin.point.x
        elif direction.x < 0:
            room = pin.point.x - model.bounds.x0
        elif direction.y > 0:
            room = model.bounds.y1 - pin.point.y
        else:
            room = pin.point.y - model.bounds.y0
        tight: list[float] = []
        if room < base + min_separation:
            for fraction in (0.9, 0.75, 0.6):
                distance = room * fraction
                if (distance > required + config.wire_clearance
                        and all(abs(distance - d) > 1e-6 for d in distances)):
                    tight.append(distance)
        distances = distances + tight
        offsets = [0.0, config.grid, -config.grid, 2 * config.grid,
                   -2 * config.grid, 3 * config.grid, -3 * config.grid]
        candidates: list[tuple[str, float, float]] = []
        for distance in distances:
            candidates.append(("straight", distance, 0.0))
        for distance in distances:
            for offset in offsets[1:]:
                candidates.append(("out_then_side", distance, offset))
        for distance in distances[:5]:
            for offset in offsets[1:]:
                candidates.append(("side_then_out", distance, offset))

        results: list[tuple[Point, tuple[tuple[Point, Point], ...] | None]] = []
        for boundary_ok in (False, True):
            for relax in (False, True):
                for shape, distance, offset in candidates:
                    if shape == "straight":
                        points = [pin.point,
                                  Point(pin.point.x + direction.x * distance,
                                        pin.point.y + direction.y * distance)]
                    elif shape == "out_then_side":
                        bend = Point(pin.point.x + direction.x * distance,
                                     pin.point.y + direction.y * distance)
                        points = [pin.point, bend,
                                  Point(bend.x + perpendicular.x * offset,
                                        bend.y + perpendicular.y * offset)]
                    else:
                        side = Point(pin.point.x + perpendicular.x * offset,
                                     pin.point.y + perpendicular.y * offset)
                        points = [pin.point, side,
                                  Point(side.x + direction.x * distance,
                                        side.y + direction.y * distance)]
                    escape = points[-1]
                    if not all(_inside_bounds(point, model.bounds) for point in points):
                        continue
                    if not boundary_ok and (
                            escape.x <= model.bounds.x0 + min_separation * 0.5
                            or escape.x >= model.bounds.x1 - min_separation * 0.5
                            or escape.y <= model.bounds.y0 + min_separation * 0.5
                            or escape.y >= model.bounds.y1 - min_separation * 0.5):
                        continue
                    if any(_point_blocked(point, obstacles, own_obstacle)
                           for point in points[1:]):
                        continue
                    if _polyline_hits_obstacle(points, obstacles, own_obstacle):
                        continue
                    if any(escape.distance_to(point) < min_separation - EPS
                           for point in reserved):
                        continue
                    foreign_soft = [point for name, point in soft_reserved
                                    if name != net_name]
                    own_soft = [point for name, point in soft_reserved
                                if name == net_name]
                    if any(escape.distance_to(point) < min_separation - EPS
                           for point in foreign_soft):
                        continue
                    from ..geometry import on_segment
                    if any(on_segment(a, b, point)
                           for a, b in zip(points, points[1:])
                           for point in list(reserved) + foreign_soft):
                        continue
                    if not relax and any(escape.distance_to(point) < min_separation - EPS
                                         for point in own_soft):
                        continue
                    stub = tuple((points[i], points[i + 1])
                                 for i in range(len(points) - 1))
                    if any(_points_equal(escape, existing)
                           for existing, _stub in results):
                        continue
                    results.append((escape, stub))
                    if len(results) >= limit:
                        return results
        return results

    def _escape_point(self, pin: Any, model: SheetModel,
                      obstacles: Sequence[Rect],
                      obstacle_by_ref: Mapping[str, Rect],
                      reserved: Sequence[Point] = (),
                      soft_reserved: Sequence[tuple[str, Point]] = (),
                      net_name: str = ""
                      ) -> tuple[Point, tuple[tuple[Point, Point], ...] | None]:
        options = self._escape_candidates(pin, model, obstacles, obstacle_by_ref,
                                          reserved, soft_reserved, net_name)
        if options:
            return options[0]
        return pin.point, None

    @staticmethod
    def _outward_direction(pin: Any, body: Rect | None) -> Point:
        direction = pin.direction
        if body is not None:
            center = body.center
            radial = Point(pin.point.x - center.x, pin.point.y - center.y)
            if radial.x * direction.x + radial.y * direction.y < -1e-6:
                return Point(-direction.x, -direction.y)
        return direction

    # -- grid ---------------------------------------------------------------
    def _build_grid(self, model: SheetModel, escape_points: Sequence[Point],
                    obstacles: Sequence[Rect],
                    soft_rects: Sequence[Rect] = ()) -> HananGrid:
        config = self.config
        xs: list[float] = []
        ys: list[float] = []
        bounds = model.bounds

        def uniform(lo: float, hi: float) -> list[float]:
            width = max(hi - lo, config.grid)
            count = int(math.floor(width / config.grid))
            step = config.grid if count <= 400 else width / 400.0
            return [lo + index * step
                    for index in range(int(math.floor(width / step)) + 1)]

        xs.extend(uniform(bounds.x0, bounds.x1))
        ys.extend(uniform(bounds.y0, bounds.y1))
        xs.extend([bounds.x0, bounds.x1])
        ys.extend([bounds.y0, bounds.y1])
        for component in model.components.values():
            for pin in component.pins:
                xs.append(pin.point.x)
                ys.append(pin.point.y)
        for point in escape_points:
            xs.append(point.x)
            ys.append(point.y)

        def within_x(value: float) -> float:
            return min(max(value, bounds.x0), bounds.x1)

        def within_y(value: float) -> float:
            return min(max(value, bounds.y0), bounds.y1)

        for rect in obstacles:
            xs.extend([within_x(rect.x0), within_x(rect.x1),
                       within_x(rect.x0 - config.grid),
                       within_x(rect.x1 + config.grid)])
            ys.extend([within_y(rect.y0), within_y(rect.y1),
                       within_y(rect.y0 - config.grid),
                       within_y(rect.y1 + config.grid)])
        # Label keep-outs are soft (never block passability), but their edges
        # must still be Hanan coordinates; otherwise a coarse uniform grid has
        # no lane just outside a text box and A* is forced straight through it.
        for rect in soft_rects:
            lane = max(0.06, config.wire_clearance + 0.02)
            xs.extend([within_x(rect.x0 - lane), within_x(rect.x1 + lane)])
            ys.extend([within_y(rect.y0 - lane), within_y(rect.y1 + lane)])
        grid = HananGrid(xs, ys, obstacles)
        soft_edges: set[tuple[int, int]] = set()
        if soft_rects:
            # Grid edges are axis-aligned and every node coordinate is already
            # in the Hanan arrays; mark intersecting open edges directly by
            # index ranges instead of running Liang-Barsky on every edge.
            gxs, gys = grid.xs, grid.ys
            gnx, gny = grid.nx, grid.ny
            h_open, v_open = grid.h_open, grid.v_open
            for rect in soft_rects:
                rx0, ry0 = rect.x0 - EPS, rect.y0 - EPS
                rx1, ry1 = rect.x1 + EPS, rect.y1 + EPS
                # Horizontal edges: y in [ry0,ry1] and span overlaps [rx0,rx1].
                i0 = max(0, bisect.bisect_left(gxs, rx0) - 1)
                i1 = min(gnx - 2, bisect.bisect_right(gxs, rx1) - 1)
                if i0 <= i1:
                    j0 = bisect.bisect_left(gys, ry0)
                    j1 = bisect.bisect_right(gys, ry1)
                    for j in range(j0, j1):
                        base = j * gnx
                        row = h_open
                        for i in range(i0, i1 + 1):
                            if row[i][j]:
                                node = base + i
                                soft_edges.add((node, node + 1))
                # Vertical edges: x in [rx0,rx1] and span overlaps [ry0,ry1].
                j0 = max(0, bisect.bisect_left(gys, ry0) - 1)
                j1 = min(gny - 2, bisect.bisect_right(gys, ry1) - 1)
                if j0 <= j1:
                    i0 = bisect.bisect_left(gxs, rx0)
                    i1 = bisect.bisect_right(gxs, rx1)
                    for i in range(i0, i1):
                        for j in range(j0, j1 + 1):
                            if v_open[i][j]:
                                node = j * gnx + i
                                soft_edges.add((node, node + gnx))
        grid.soft_edges = soft_edges
        return grid

    # -- ordering / rip-up --------------------------------------------------
    def _order_nets(self, nets: Sequence[NetSpec],
                    registry: BundleRegistry | None = None,
                    port_names: set[str] | None = None) -> list[NetSpec]:
        config = self.config
        bundles = registry or BundleRegistry([])
        port_names = port_names or set()

        def bbox_area(net: NetSpec) -> float:
            if not net.pins:
                return 0.0
            rect = bbox_of_points([pin.point for pin in net.pins])
            return rect.width * rect.height

        def key(net: NetSpec) -> tuple[Any, ...]:
            priority = -float(net.constraints.get("priority", 0.0) or 0.0)
            bundle_rank = bundles.sort_key(net.name)
            class_rank = _CLASS_RANK.get(net.klass, 7)
            return (priority, bundle_rank,
                    0 if net.name in port_names else 1,
                    class_rank, -len(net.pins),
                    bbox_area(net), net.name)

        if config.net_order:
            explicit = {name: index for index, name in enumerate(config.net_order)}
            return sorted(nets, key=lambda net: (explicit.get(net.name, 10_000),
                                                 key(net)))
        return sorted(nets, key=key)

    def _candidate_orders(self, model: SheetModel,
                          registry: BundleRegistry) -> list[list[NetSpec]]:
        """Deterministic multi-start orders: heuristic + rail-first + restarts."""
        base = self._order_nets(model.nets, registry)
        port_names = {str(port.get('name')) for port in model.ports}
        port_first = self._order_nets(model.nets, registry, port_names)
        by_name = {net.name: net for net in model.nets}
        rails = [net for net in base if net.klass in ("power", "ground", "clock")]
        others = [net for net in base if net not in rails]

        def bbox_span(net: NetSpec) -> float:
            if not net.pins:
                return 0.0
            rect = bbox_of_points([pin.point for pin in net.pins])
            return rect.width + rect.height

        def pin_count(net: NetSpec) -> int:
            return len(net.pins)

        candidates: list[list[NetSpec]] = [list(base)]
        if getattr(model, "digital", False):
            if any(net.name in port_names for net in model.nets):
                candidates.append(list(port_first))
            if rails:
                candidates.append(list(rails) + list(reversed(others)))
            else:
                candidates.append(list(reversed(base)))
        # Rails first but ground last: signal escape corridors often need the
        # space next to a ground trunk; this ordering solves the mirror/ladder
        # fixtures in a single attempt instead of a 24-permutation search.
        power_rails = [net for net in rails if net.klass != "ground"]
        candidate_ground_last = (
            list(power_rails)
            + sorted(others, key=lambda n: (bbox_span(n), pin_count(n), n.name))
            + [net for net in rails if net.klass == "ground"])
        candidates.append(candidate_ground_last)
        candidates.append(list(rails) + sorted(others, key=lambda n: (
            bbox_span(n), pin_count(n), n.name)))
        candidates.append(list(rails) + sorted(others, key=lambda n: (
            -bbox_span(n), -pin_count(n), n.name)))
        candidates.append(sorted(base, key=lambda n: (
            _CLASS_RANK.get(n.klass, 7), bbox_span(n), n.name)))
        candidates.append(sorted(base, key=lambda n: (
            _CLASS_RANK.get(n.klass, 7), pin_count(n), n.name)))
        seed = int(hashlib.sha1("|".join(sorted(by_name)).encode("utf-8"))
                   .hexdigest()[:12], 16)
        for round_index in range(max(4, self.config.max_order_restarts - 2)):
            rng = random.Random(seed + round_index)
            shuffled = list(others)
            rng.shuffle(shuffled)
            candidates.append(list(rails) + shuffled)
        unique: list[list[NetSpec]] = []
        seen: set[tuple[str, ...]] = set()
        for candidate in candidates:
            key = tuple(net.name for net in candidate)
            if key in seen:
                continue
            seen.add(key)
            unique.append(candidate)
        if len(model.nets) <= 4:
            import itertools
            for permutation in itertools.permutations(model.nets):
                key = tuple(net.name for net in permutation)
                if key in seen:
                    continue
                seen.add(key)
                unique.append(list(permutation))
        return unique

    # -- port nets ---------------------------------------------------------
    def _soft_route_penalty(self, segments: Sequence[tuple[Point, Point]],
                            prep: _Prepared) -> float:
        soft = getattr(prep.grid, "soft_rects", None)
        if not soft:
            return 0.0
        penalty = float(getattr(prep.grid, "soft_penalty", 12.0))
        total = 0.0
        for a, b in segments:
            length = abs(a.x - b.x) + abs(a.y - b.y)
            if any(segment_rect_intersects(a, b, rect) for rect in soft):
                total += penalty * length
            total += length
        return total

    def _route_rail_bus(self, net: NetSpec,
                        terminals: Sequence[Terminal], prep: _Prepared,
                        store: RouteStore) -> CleanResult | None:
        """Straight perimeter bus for a multi-pin power / ground rail.

        Every pin drops from its escape point onto one horizontal trunk placed
        outside the component bodies.  The bus is only accepted when every
        segment passes the same body / clearance checks as ordinary routing;
        otherwise the caller falls back to A*.
        """
        model = prep.model
        bounds = model.bounds
        bodies = [rect for rect in model.bodies]
        if len(terminals) < 3 or not bodies:
            return None
        grid = max(float(self.config.grid or 0.5), 0.25)
        bottom = (net.klass == "ground")
        routes = [term.route_point for term in terminals]
        if bottom:
            low = min([rect.y0 for rect in bodies] + [p.y for p in routes])
            edge = low - 0.5
            limit = bounds.y0 + 0.55
            step = 1.0
        else:
            high = max([rect.y1 for rect in bodies] + [p.y for p in routes])
            edge = high + 0.5
            limit = bounds.y1 - 0.55
            step = -1.0
        candidates: list[float] = [round(edge, 6)]
        value = edge
        for _ in range(4):
            value = round(value + step * grid, 6)
            if (bottom and value >= limit - 1e-9) or (
                    not bottom and value <= limit + 1e-9):
                candidates.append(value)
        for trunk_y in candidates:
            wires: list[list[Point]] = []
            segments: list[tuple[Point, Point]] = []
            stub_segments: list[tuple[Point, Point]] = []
            route_by_x: dict[float, list[tuple[Point, Point]]] = {}
            for term in terminals:
                pin, route = term.pin_point, term.route_point
                if abs(pin.x - route.x) > EPS and abs(pin.y - route.y) > EPS:
                    continue
                if abs(pin.x - route.x) > EPS or abs(pin.y - route.y) > EPS:
                    stub = (pin, route)
                    stub_segments.append(stub)
                    segments.append(stub)
                key = round(route.x, 6)
                route_by_x.setdefault(key, []).append((route, pin))
            if not route_by_x:
                continue
            # One vertical drop per distinct x column; multiple pins on the
            # same column share it (a single clean line to the trunk).
            for key, entries in sorted(route_by_x.items()):
                x = key
                ys = [point.y for point, _ in entries] + [trunk_y]
                y0, y1 = min(ys), max(ys)
                if y1 - y0 <= EPS:
                    continue
                drop = (Point(x, y0), Point(x, y1))
                wires.append([drop[0], drop[1]])
                segments.append(drop)
            xs = sorted(route_by_x)
            if len(xs) < 2 or xs[-1] - xs[0] <= EPS:
                continue
            trunk = (Point(xs[0], trunk_y), Point(xs[-1], trunk_y))
            wires.append([trunk[0], trunk[1]])
            segments.append(trunk)
            # Add pin-to-escape stubs as separate wires so connection points
            # remain explicit and DRC sees every pin covered.
            for a, b in stub_segments:
                wires.append([a, b])
            if not segments:
                continue
            if not all(self._segments_safe([segment], net.name, model, prep, store)
                       for segment in segments):
                continue
            return CleanResult(
                wires=wires,
                junctions=junctions_from_wires(wires),
                segment_count=len(segments))
        return None

    def _route_digital_port_tree(self, net: NetSpec,
                                 terminals: Sequence[Terminal],
                                 prep: _Prepared, store: RouteStore
                                 ) -> CleanResult | None:
        """Deterministic comb route for a multi-pin digital port net.

        Ordinary A* cannot get from a page-border arrow, across the port band,
        to several gate pins: the arrows themselves sit on every left/right
        lane.  Build one trunk in the free channel beside the pins and drop a
        short branch on each pin; validate every segment with the same rules as
        the normal router.
        """
        if len(terminals) < 3:
            return None
        model = prep.model
        port = terminals[-1].pin_point
        pins = [term.pin_point for term in terminals[:-1]]
        lead_ys = [port.y]
        span_x0 = min([port.x] + [pin.x for pin in pins])
        span_x1 = max([port.x] + [pin.x for pin in pins])
        for body in model.bodies:
            if body.x1 <= span_x0 or body.x0 >= span_x1:
                continue
            if body.y0 - 0.05 <= port.y <= body.y1 + 0.05:
                lead_ys.extend([body.y1 + 0.10, body.y0 - 0.10])
        lead_ys = sorted(set(round(value, 6) for value in lead_ys),
                         key=lambda value: (abs(value - port.y), value))
        left_side = port.x <= min(pin.x for pin in pins)
        # Candidate trunks are spread on the routing grid across the free
        # channel, not stacked 0.05-0.10 cells from the pins: adjacent input
        # buses must remain visibly separate parallel lines.
        grid = max(float(self.config.grid or 0.5), 0.5)
        edge = float(getattr(model, "page_margin", 0.30) or 0.30)
        if left_side:
            limit = min(pin.x for pin in pins) - 0.22
            lo = model.bounds.x0 + edge * 0.5 + 0.12
            candidates: list[float] = []
            value = limit
            while value >= lo - 1e-9:
                candidates.append(round(value, 6))
                value -= grid
            if not candidates:
                candidates = [round(limit, 6)]
        else:
            limit = max(pin.x for pin in pins) + 0.22
            hi = model.bounds.x1 - edge * 0.5 - 0.12
            candidates = []
            value = limit
            while value <= hi + 1e-9:
                candidates.append(round(value, 6))
                value += grid
            if not candidates:
                candidates = [round(limit, 6)]
        best_tree: tuple[float, CleanResult] | None = None
        for trunk_x in candidates:
            if (trunk_x < model.bounds.x0 + 0.05
                    or trunk_x > model.bounds.x1 - 0.05):
                continue
            for lead_y in lead_ys:
                ys = [pin.y for pin in pins] + [lead_y]
                wires = [[Point(port.x, port.y), Point(port.x, lead_y),
                          Point(trunk_x, lead_y)],
                         [Point(trunk_x, min(ys)), Point(trunk_x, max(ys))]]
                for pin in pins:
                    wires.append([Point(trunk_x, pin.y), pin])
                segments: list[tuple[Point, Point]] = []
                bad = False
                for polyline in wires:
                    for start, end in zip(polyline, polyline[1:]):
                        if abs(start.x - end.x) > EPS and abs(start.y - end.y) > EPS:
                            bad = True
                            break
                        if abs(start.x - end.x) < EPS and abs(start.y - end.y) < EPS:
                            continue
                        segments.append((start, end))
                    if bad:
                        break
                if bad or not segments:
                    continue
                if not all(self._segments_safe([segment], net.name, model, prep, store)
                           for segment in segments):
                    continue
                score = self._soft_route_penalty(segments, prep)
                if best_tree is None or score < best_tree[0] - 1e-9:
                    best_tree = (score, CleanResult(
                        wires=wires,
                        junctions=junctions_from_wires(wires),
                        segment_count=len(segments)))
        return best_tree[1] if best_tree is not None else None

    def _route_port_net(self, net: NetSpec, terminals: Sequence[Terminal],
                        prep: _Prepared, store: RouteStore
                        ) -> CleanResult | None:
        """Deterministic lane route for a single-pin net that ends at a Port.

        A port net has no second component pin, so its lead must run from the
        pin to the page-border port arrow.  Ordinary A* often cannot find a
        corridor in dense gate figures; this router lays the lead on one of a
        few dedicated border lanes and validates it against the same body /
        wire / pin rules as every other net.
        """
        slot = prep.port_by_net.get(net.name)
        if slot is None or len(terminals) != 2 or len(net.pins) != 1:
            return None
        pin_term, port_term = terminals[0], terminals[1]
        pin = pin_term.pin_point
        escape = pin_term.route_point
        port = port_term.pin_point
        model = prep.model
        pin_geom = net.pins[0]
        component = model.components.get(pin_geom.ref)
        body = component.body_rect if component is not None else None
        margin = float(getattr(model, "page_margin", 0.30) or 0.30)
        side = str(slot.get("side") or "left")
        bounds = model.bounds
        candidates: list[list[Point]] = []
        lanes: list[float] = []
        if side in ("left", "right"):
            base = margin if side == "left" else bounds.x1 - margin
            direction = 1.0 if side == "left" else -1.0
            for step in (0.0, 0.09, 0.18):
                lane = base + direction * step
                if body is not None:
                    if side == "left" and lane >= body.x0 - 1e-6:
                        continue
                    if side == "right" and lane <= body.x1 + 1e-6:
                        continue
                lanes.append(lane)
            if not lanes:
                lanes = [base]
            if body is not None:
                y_bottom = max(margin, body.y0 - 0.10)
                y_top = min(bounds.y1 - margin, body.y1 + 0.10)
            else:
                y_bottom, y_top = margin, bounds.y1 - margin
            for lane in lanes:
                for y_detour in (None, y_bottom, y_top):
                    points = [pin, escape]
                    if y_detour is not None:
                        points.append(Point(escape.x, y_detour))
                        points.append(Point(lane, y_detour))
                    else:
                        points.append(Point(lane, escape.y))
                    points.append(Point(lane, port.y))
                    points.append(Point(port.x, port.y))
                    candidates.append(points)
        else:
            base = margin if side == "bottom" else bounds.y1 - margin
            direction = 1.0 if side == "bottom" else -1.0
            for step in (0.0, 0.09, 0.18):
                lane = base + direction * step
                if body is not None:
                    if side == "bottom" and lane >= body.y0 - 1e-6:
                        continue
                    if side == "top" and lane <= body.y1 + 1e-6:
                        continue
                lanes.append(lane)
            if not lanes:
                lanes = [base]
            if body is not None:
                x_left = max(margin, body.x0 - 0.10)
                x_right = min(bounds.x1 - margin, body.x1 + 0.10)
            else:
                x_left, x_right = margin, bounds.x1 - margin
            for lane in lanes:
                for x_detour in (None, x_left, x_right):
                    points = [pin, escape]
                    if x_detour is not None:
                        points.append(Point(x_detour, escape.y))
                        points.append(Point(x_detour, lane))
                    else:
                        points.append(Point(escape.x, lane))
                    points.append(Point(port.x, lane))
                    points.append(Point(port.x, port.y))
                    candidates.append(points)
        best_wire: tuple[float, CleanResult] | None = None
        for points in candidates:
            wire = _dedupe_points(points)
            if len(wire) < 2:
                continue
            if any(abs(a.x - b.x) > EPS and abs(a.y - b.y) > EPS
                   for a, b in zip(wire, wire[1:])):
                continue
            if not all(bounds.x0 - 1e-6 <= p.x <= bounds.x1 + 1e-6
                       and bounds.y0 - 1e-6 <= p.y <= bounds.y1 + 1e-6
                       for p in wire):
                continue
            segments = list(zip(wire, wire[1:]))
            if not self._segments_safe(
                    segments, net.name, model, prep, store):
                continue
            if not all(_point_on_wires(pin, wire) for pin in
                       [pin_term.pin_point, port_term.pin_point]):
                continue
            score = self._soft_route_penalty(segments, prep)
            if best_wire is None or score < best_wire[0] - 1e-9:
                best_wire = (score, CleanResult(
                    wires=[wire],
                    junctions=junctions_from_wires([wire]),
                    segment_count=len(wire) - 1))
        return best_wire[1] if best_wire is not None else None

    # -- open-pin stitch ---------------------------------------------------
    def _stitch_net(self, net: NetSpec, terminals: Sequence[Terminal],
                    prep: _Prepared, store: RouteStore) -> CleanResult:
        """Draw short outward stubs for pins that could not be connected."""
        wires: list[list[Point]] = []
        for pin, terminal in zip(net.pins, terminals):
            stub = terminal.stub
            if stub is None:
                continue
            if not self._stub_safe(net.name, stub, store):
                options = prep.escape_options.get((net.name, pin.key)) or []
                for _escape, candidate in options:
                    if candidate is not None and self._stub_safe(
                            net.name, candidate, store):
                        stub = candidate
                        break
            points = [stub[0][0]]
            points.extend(segment[1] for segment in stub)
            points = _dedupe_points(points)
            if len(points) < 2:
                continue
            wires.append(points)
        return CleanResult(wires=wires,
                           junctions=junctions_from_wires(wires),
                           segment_count=sum(max(0, len(w) - 1) for w in wires))

    def _find_blockers(self, result: NetRouteResult,
                       terminals: Sequence[Terminal], grid: HananGrid,
                       store: RouteStore) -> list[str]:
        if not result.failed_pins:
            return []
        bbox = bbox_of_points(list(result.failed_pins)).expand(
            self.config.grid * 6.0)
        found: list[tuple[float, str]] = []
        for name in store.nets_near(bbox):
            length = sum(segment.length
                         for segment in store.segments_of(name)
                         if segment.bbox().intersects(bbox))
            found.append((-length, name))
        found.sort()
        return [name for _length, name in found]

    def _choose_victim(self, blockers: Sequence[str], model: SheetModel,
                       routed: Mapping[str, CleanResult]) -> str | None:
        # Retained for API compatibility; complete rip-up uses all blockers.
        candidates: list[tuple[float, str]] = []
        for name in blockers:
            clean = routed.get(name)
            if clean is None:
                continue
            candidates.append((-sum(polyline_length(polyline)
                                    for polyline in clean.wires), name))
        if not candidates:
            return None
        candidates.sort()
        return candidates[0][1]


def _port_object(port: Mapping[str, Any]) -> Any:
    """Lightweight Port stand-in that also carries ``kind`` for routing."""
    from types import SimpleNamespace
    return SimpleNamespace(
        name=str(port.get("name") or ""),
        net=str(port.get("net") or ""),
        direction=str(port.get("direction") or "passive"),
        side=str(port.get("side") or "") or None,
        kind=str(port.get("kind") or "external"),
    )


def _points_equal(a: Point, b: Point, tol: float = 1e-6) -> bool:
    return abs(a.x - b.x) <= tol and abs(a.y - b.y) <= tol


def _dedupe_points(points: Sequence[Point]) -> list[Point]:
    out: list[Point] = []
    for point in points:
        if not out or out[-1].distance_to(point) > 1e-9:
            out.append(Point(point.x, point.y))
    return out


def _port_slots(ports: Sequence[Mapping[str, Any]], w: float, h: float,
                margin: float = 0.30) -> list[dict[str, Any]]:
    """Port arrow anchors at page borders (shared with label annotations)."""
    from ..port_layout import port_slots as _shared_slots
    return _shared_slots(ports, w, h, margin)

def _net_by_name(nets: Sequence[NetSpec], name: str,
                 required: bool = True) -> NetSpec | None:
    for net in nets:
        if net.name == name:
            return net
    if required:
        raise KeyError("net %r not found" % (name,))
    return None


def _rect_contains_point(rect: Rect, point: Point) -> bool:
    return (rect.x0 - EPS <= point.x <= rect.x1 + EPS
            and rect.y0 - EPS <= point.y <= rect.y1 + EPS)


def _inside_bounds(point: Point, bounds: Rect) -> bool:
    return (bounds.x0 - EPS <= point.x <= bounds.x1 + EPS
            and bounds.y0 - EPS <= point.y <= bounds.y1 + EPS)


def _point_blocked(point: Point, obstacles: Sequence[Rect],
                   allow_rect: Rect | None) -> bool:
    for rect in obstacles:
        if allow_rect is not None and rect is allow_rect:
            continue
        if (rect.x0 + EPS < point.x < rect.x1 - EPS
                and rect.y0 + EPS < point.y < rect.y1 - EPS):
            return True
    return False


def _polyline_hits_obstacle(points: Sequence[Point], obstacles: Sequence[Rect],
                            allow_rect: Rect | None) -> bool:
    """Check a stub polyline; ``allow_rect`` may only be crossed by the first leg."""
    inner_obstacles = []
    for rect in obstacles:
        inner = Rect(rect.x0 + EPS, rect.y0 + EPS, rect.x1 - EPS, rect.y1 - EPS)
        if inner.width > 0 and inner.height > 0:
            inner_obstacles.append((rect, inner))
    for index, (start, end) in enumerate(zip(points, points[1:])):
        for original, inner in inner_obstacles:
            if index == 0 and allow_rect is not None and original is allow_rect:
                continue
            if segment_rect_intersects(start, end, inner):
                return True
    return False


def _dangling_count(model: SheetModel, wires: Sequence[Mapping[str, Any]]) -> int:
    """Count polyline endpoints not anchored to a pin / same-net wire / junction."""
    from ..geometry import on_segment
    by_net: dict[str, list[tuple[Point, Point]]] = {}
    for wire in wires:
        points = [Point(float(p[0]), float(p[1])) for p in wire["points"]]
        for a, b in zip(points, points[1:]):
            by_net.setdefault(str(wire["net"]), []).append((a, b))
    pins = [pin.point for net in model.nets for pin in net.pins]

    def is_pin(point: Point) -> bool:
        return any(point.distance_to(pin) <= 1e-6 for pin in pins)

    count = 0
    for wire in wires:
        points = [Point(float(p[0]), float(p[1])) for p in wire["points"]]
        for endpoint in (points[0], points[-1]):
            if is_pin(endpoint):
                continue
            anchored = False
            for seg_a, seg_b in by_net.get(str(wire["net"]), []):
                if (seg_a.distance_to(endpoint) > 1e-6
                        and seg_b.distance_to(endpoint) > 1e-6
                        and on_segment(seg_a, seg_b, endpoint)):
                    anchored = True
                    break
            if not anchored:
                count += 1
    return count


def _short_count(wires: Sequence[Mapping[str, Any]]) -> int:
    """Count near-touch / overlap pairs the v2 DRC would call DRC-006."""
    from ..geometry import point_segment_distance
    segs: list[tuple[str, Point, Point]] = []
    for wire in wires:
        points = [Point(float(p[0]), float(p[1])) for p in wire["points"]]
        for a, b in zip(points, points[1:]):
            segs.append((str(wire["net"]), a, b))
    boxes = []
    for _net, a, b in segs:
        boxes.append((a.x if a.x <= b.x else b.x,
                      a.x if a.x >= b.x else b.x,
                      a.y if a.y <= b.y else b.y,
                      a.y if a.y >= b.y else b.y))
    count = 0
    for i in range(len(segs)):
        net_a, a, b = segs[i]
        ax0, ax1, ay0, ay1 = boxes[i]
        for j in range(i + 1, len(segs)):
            net_b, c, d = segs[j]
            if net_a == net_b:
                continue
            cx0, cx1, cy0, cy1 = boxes[j]
            if (ax1 + 0.03 < cx0 or cx1 + 0.03 < ax0
                    or ay1 + 0.03 < cy0 or cy1 + 0.03 < ay0):
                continue
            relation = classify_orthogonal(a, b, c, d)
            if relation in ("overlap", "touch"):
                count += 1
                continue
            if relation == "cross":
                continue
            # endpoint within DRC tolerance of the other segment
            if (point_segment_distance(a, c, d) <= 0.03
                    or point_segment_distance(b, c, d) <= 0.03
                    or point_segment_distance(c, a, b) <= 0.03
                    or point_segment_distance(d, a, b) <= 0.03):
                count += 1
    return count


def _point_on_wires(point: Point, wire: Sequence[Point]) -> bool:
    from ..geometry import on_segment
    return any(on_segment(a, b, point) for a, b in zip(wire, wire[1:]))


def _count_crossings(wires: Sequence[Mapping[str, Any]]) -> int:
    segments: list[tuple[str, Point, Point]] = []
    for wire in wires:
        points = [Point(float(p[0]), float(p[1])) for p in wire["points"]]
        for a, b in zip(points, points[1:]):
            segments.append((str(wire["net"]), a, b))
    count = 0
    for i in range(len(segments)):
        net_a, a, b = segments[i]
        for j in range(i + 1, len(segments)):
            net_b, c, d = segments[j]
            if net_a == net_b:
                continue
            if classify_orthogonal(a, b, c, d) == "cross":
                count += 1
    return count


def solve(design: ir.Design | Mapping[str, Any], placement: Any, symbols: Any,
          config: RouteConfig | Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Route a placed design (Placement dict / PageIR list) and return RoutedIR."""
    return Router(design, placement, symbols, config).solve()


__all__ = ["Router", "solve", "SheetRoute"]
