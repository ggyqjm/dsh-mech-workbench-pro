#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Schematic Compiler v3 — 布局约束 schema 与硬约束投影。

契约见 ``docs/architecture/v3-contracts.md`` §5。``Sheet.constraints`` 可以是：

* 完整的约束对象 ``{"place": [...], "route": [...]}``；
* 只含 place 约束的列表 ``[{"type": "align", ...}, ...]``；
* 单条 place 约束对象 ``{"type": "keepout", ...}``。

place 约束类型（全部是**硬约束**，无法满足时抛可读的 :class:`EmbedError`）：

``align``
    ``{"type": "align", "refs": ["R1", "R2"], "axis": "y"}``
    ``axis="y"``：所有器件的 bbox 中心 y 相同；``axis="x"``：中心 x 相同。

``symmetry``
    ``{"type": "symmetry", "refs": ["Q1", "Q2"], "axis": "x"}``
    ``axis="x"``：关于一条**竖直**轴（x = c）镜像——中心 y 相等、中心 x 关于轴
    对称；``axis="y"``：关于水平轴（y = c）镜像。轴位置取该约束首次投影时的
    平均中心，之后固定（这样“对称”才有可验证的外部基准）。

``keepout``
    ``{"type": "keepout", "rect": [x0, y0, x1, y1]}``
    矩形是**最终页坐标**（相对页左下角）中的禁布区，任何器件 bbox 不得与它
    有正面积相交；可选 ``"page": 2`` 把禁布区限制到某一页。

``proximity``
    ``{"type": "proximity", "refs": ["C1", "U1"], "max": 2.0}``
    两器件 bbox 中心的欧氏距离 ≤ ``max``（格）。

``page``
    ``{"type": "page", "refs": ["R1", "R2"], "page": 1}``
    把 refs 固定到同一个页组（整数 1 起或字符串标签）；分页阶段按页组独立
    排版，每页坐标空间互不影响。

本模块只依赖标准库与 schc 相对模块；供 ``place.solve`` / ``paginate`` /
``anneal`` 共用，不 import render/route。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from typing import Any, Iterable, Mapping, Sequence

from ..geometry import Point, Rect
from .graph import DesignGraph
from .legalize import content_bbox, resolve_overlaps, world_box

PLACE_TYPES = ("align", "symmetry", "keepout", "proximity", "page")
ROUTE_TYPES = frozenset({"differential", "bus", "equal_length", "length_match",
                         "impedance", "shield", "twist", "pair"})
_AXES = {"x": "x", "y": "y", "vertical": "x", "horizontal": "y"}

_EPS = 1e-9


class EmbedError(ValueError):
    """可读的布局嵌入错误（对应 v3 契约的 EmbedError）。"""


@dataclass(frozen=True)
class PlaceConstraint:
    """一条已解析的 place 约束。"""

    type: str
    refs: tuple[str, ...] = ()
    axis: str = ""
    rect: tuple[float, float, float, float] | None = None
    max_distance: float | None = None
    page: Any = None
    page_scope: Any = None
    index: int = -1

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"type": self.type}
        if self.refs:
            out["refs"] = list(self.refs)
        if self.axis:
            out["axis"] = self.axis
        if self.rect is not None:
            out["rect"] = [round(float(value), 6) for value in self.rect]
        if self.max_distance is not None:
            out["max"] = float(self.max_distance)
        if self.page is not None:
            out["page"] = self.page
        if self.page_scope is not None:
            out["page_scope"] = self.page_scope
        return out


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return list(value)
    return [value]


def extract_place_constraints(raw: Any, where: str = "") -> list[PlaceConstraint]:
    """从 ``Sheet.constraints`` 原始值解析出 place 约束（route 条目忽略）。"""
    prefix = ("%s: " % where) if where else ""
    if raw is None:
        return []
    if isinstance(raw, Mapping):
        if "place" in raw:
            entries = _as_list(raw.get("place"))
        elif "type" in raw:
            entries = [raw]
        elif "route" in raw:
            return []
        else:
            raise EmbedError("%sconstraints mapping must contain 'place' or 'type'"
                             % prefix)
    elif isinstance(raw, (list, tuple)):
        entries = list(raw)
    else:
        raise EmbedError("%sconstraints must be a mapping or list, got %r"
                         % (prefix, type(raw).__name__))
    out: list[PlaceConstraint] = []
    for position, entry in enumerate(entries):
        if not isinstance(entry, Mapping):
            raise EmbedError("%sconstraint #%d is not an object: %r"
                             % (prefix, position, entry))
        ctype = str(entry.get("type") or "").strip().lower()
        if ctype in ROUTE_TYPES:
            continue
        if ctype not in PLACE_TYPES:
            raise EmbedError(
                "%sunknown place constraint type %r at #%d (supported: %s)"
                % (prefix, ctype, position, ", ".join(PLACE_TYPES)))
        out.append(_parse_one(ctype, entry, position, prefix))
    return out


def _parse_one(ctype: str, entry: Mapping[str, Any], position: int,
               prefix: str) -> PlaceConstraint:
    refs = tuple(str(ref) for ref in _as_list(entry.get("refs")))
    if ctype in ("align", "symmetry", "proximity", "page"):
        if not refs:
            raise EmbedError("%sconstraint #%d (%s) requires non-empty refs"
                             % (prefix, position, ctype))
    axis = ""
    rect = None
    max_distance = None
    page = entry.get("page")
    page_scope = entry.get("page_scope")
    if ctype in ("align", "symmetry"):
        raw_axis = str(entry.get("axis") or "").strip().lower()
        axis = _AXES.get(raw_axis, "")
        if not axis:
            raise EmbedError("%sconstraint #%d (%s) requires axis 'x' or 'y', got %r"
                             % (prefix, position, ctype, entry.get("axis")))
    if ctype == "keepout":
        raw_rect = entry.get("rect")
        if not isinstance(raw_rect, (list, tuple)) or len(raw_rect) != 4:
            raise EmbedError("%sconstraint #%d (keepout) requires rect [x0,y0,x1,y1]"
                             % (prefix, position))
        try:
            rect = tuple(float(value) for value in raw_rect)  # type: ignore[assignment]
        except (TypeError, ValueError):
            raise EmbedError("%sconstraint #%d (keepout) rect must be numeric"
                             % (prefix, position)) from None
        page_scope = entry.get("page", entry.get("page_scope"))
        page = None
    if ctype == "proximity":
        raw_max = entry.get("max", entry.get("max_distance"))
        if raw_max is None:
            raise EmbedError("%sconstraint #%d (proximity) requires max"
                             % (prefix, position))
        try:
            max_distance = float(raw_max)
        except (TypeError, ValueError):
            raise EmbedError("%sconstraint #%d (proximity) max must be numeric"
                             % (prefix, position)) from None
    return PlaceConstraint(type=ctype, refs=refs, axis=axis, rect=rect,
                           max_distance=max_distance, page=page,
                           page_scope=page_scope, index=position)


def normalize_page_token(value: Any) -> str:
    """把 page 约束的 page 值规范化成稳定 token（``p1`` / ``p2`` / ``p_foo``）。"""
    if isinstance(value, bool):
        raise EmbedError("page constraint value must be int or str, got bool")
    if isinstance(value, int):
        if value < 1:
            raise EmbedError("page constraint index must be >= 1, got %r" % (value,))
        return "p%d" % value
    text = str(value or "").strip()
    if not text:
        raise EmbedError("page constraint value must not be empty")
    if ":" in text:
        text = text.rsplit(":", 1)[1]
    lowered = text.lower()
    if re.fullmatch(r"p\d+", lowered):
        return lowered
    if text.isdigit():
        return "p%d" % int(text)
    slug = re.sub(r"[^0-9a-zA-Z]+", "_", text).strip("_") or "page"
    return "p_" + slug


def validate_constraints(constraints: Sequence[PlaceConstraint],
                         refs: Iterable[str], where: str = "") -> None:
    """校验约束引用的器件与参数；未知引用/非法参数抛 EmbedError。"""
    prefix = ("%s: " % where) if where else ""
    known = set(str(ref) for ref in refs)
    for constraint in constraints:
        if constraint.type in ("align", "symmetry", "proximity", "page"):
            if len(set(constraint.refs)) != len(constraint.refs):
                raise EmbedError("%sconstraint %r has duplicate refs"
                                 % (prefix, constraint.as_dict()))
            missing = sorted(set(constraint.refs) - known)
            if missing:
                raise EmbedError("%sconstraint %r references unknown component(s): %s"
                                 % (prefix, constraint.as_dict(), ", ".join(missing)))
        if constraint.type == "align" and len(constraint.refs) < 2:
            raise EmbedError("%salign constraint needs at least 2 refs, got %r"
                             % (prefix, list(constraint.refs)))
        if constraint.type == "symmetry":
            if len(constraint.refs) < 2 or len(constraint.refs) % 2:
                raise EmbedError("%ssymmetry constraint needs an even number (>=2) "
                                 "of refs, got %r"
                                 % (prefix, list(constraint.refs)))
        if constraint.type == "keepout":
            x0, y0, x1, y1 = constraint.rect or (0, 0, 0, 0)
            if not (x1 > x0 + _EPS and y1 > y0 + _EPS):
                raise EmbedError("%skeepout rect must have positive area, got %r"
                                 % (prefix, list(constraint.rect or ())))
        if constraint.type == "proximity":
            if len(constraint.refs) != 2:
                raise EmbedError("%sproximity constraint needs exactly 2 refs, got %r"
                                 % (prefix, list(constraint.refs)))
            if constraint.max_distance is None or constraint.max_distance <= 0:
                raise EmbedError("%sproximity max must be > 0, got %r"
                                 % (prefix, constraint.max_distance))
        if constraint.type == "page":
            normalize_page_token(constraint.page)


def page_groups(constraints: Sequence[PlaceConstraint]
                ) -> dict[str, tuple[str, ...]]:
    """page 约束 → {token: refs}；同一 ref 不能出现在两个页组。"""
    groups: dict[str, list[str]] = {}
    owner: dict[str, str] = {}
    for constraint in constraints:
        if constraint.type != "page":
            continue
        token = normalize_page_token(constraint.page)
        for ref in constraint.refs:
            if ref in owner and owner[ref] != token:
                raise EmbedError("component %r pinned to two pages (%r and %r)"
                                 % (ref, owner[ref], token))
            owner[ref] = token
            groups.setdefault(token, []).append(ref)
    return {token: tuple(sorted(refs)) for token, refs in groups.items()}


def page_tokens_in_order(constraints: Sequence[PlaceConstraint]) -> list[str]:
    """页组 token 排序：p1,p2,... 优先，其余按字典序。"""
    tokens = list(page_groups(constraints))

    def key(token: str) -> tuple[int, Any]:
        match = re.fullmatch(r"p(\d+)", token)
        return (0, int(match.group(1))) if match else (1, token)

    return sorted(tokens, key=key)


def _center(graph: DesignGraph, poses: Mapping[str, Mapping[str, Any]],
            ref: str, mirror_axis: str) -> Point:
    return world_box(graph, ref, poses[ref], mirror_axis).center


def _shift_pose(poses: dict[str, dict[str, Any]], ref: str,
                dx: float, dy: float) -> None:
    pose = poses[ref]
    poses[ref] = {"x": round(float(pose["x"]) + dx, 6),
                  "y": round(float(pose["y"]) + dy, 6),
                  "rot": int(pose["rot"]), "mirror": int(pose["mirror"])}


def _copy_poses(poses: Mapping[str, Mapping[str, Any]]
                ) -> dict[str, dict[str, Any]]:
    return {ref: {"x": float(pose["x"]), "y": float(pose["y"]),
                  "rot": int(pose["rot"]), "mirror": int(pose["mirror"])}
            for ref, pose in poses.items()}


def symmetry_axes(constraints: Sequence[PlaceConstraint],
                  poses: Mapping[str, Mapping[str, Any]],
                  graph: DesignGraph, mirror_axis: str = "x"
                  ) -> dict[str, float]:
    """按当前排布冻结每条 symmetry 约束的镜像轴坐标。"""
    axes: dict[str, float] = {}
    for constraint in constraints:
        if constraint.type != "symmetry":
            continue
        values: list[float] = []
        for ref in constraint.refs:
            center = _center(graph, poses, ref, mirror_axis)
            values.append(center.x if constraint.axis == "x" else center.y)
        axes["sym:%d" % constraint.index] = round(
            sum(values) / len(values), 6)
    return axes


def project(poses: Mapping[str, Mapping[str, Any]], graph: DesignGraph,
            constraints: Sequence[PlaceConstraint], config: Mapping[str, Any],
            anchors: Mapping[str, float] | None = None,
            max_rounds: int = 32) -> tuple[dict[str, dict[str, Any]], dict[str, float]]:
    """把 align/symmetry 约束投影到当前排布（逐件移动，迭代收敛）。

    返回新的 poses 与冻结的对称轴表。若两族约束互相矛盾（投影不收敛），
    抛 :class:`EmbedError`。
    """
    mirror_axis = str(config.get("mirror_axis", "x"))
    result = _copy_poses(poses)
    frozen = dict(anchors or {})
    for constraint in constraints:
        if constraint.type == "symmetry":
            key = "sym:%d" % constraint.index
            if key not in frozen:
                values = []
                for ref in constraint.refs:
                    center = _center(graph, result, ref, mirror_axis)
                    values.append(center.x if constraint.axis == "x" else center.y)
                frozen[key] = round(sum(values) / len(values), 6)
    tol = 1e-8
    for _round in range(max_rounds):
        largest = 0.0
        for constraint in constraints:
            if constraint.type == "symmetry":
                axis_value = frozen["sym:%d" % constraint.index]
                for pair in range(0, len(constraint.refs), 2):
                    left, right = constraint.refs[pair], constraint.refs[pair + 1]
                    ca = _center(graph, result, left, mirror_axis)
                    cb = _center(graph, result, right, mirror_axis)
                    if constraint.axis == "x":
                        # 竖直轴：x 关于轴镜像（整体平移保间距），y 各自对齐到均值
                        dx = axis_value - (ca.x + cb.x) / 2.0
                        dy_left = (ca.y + cb.y) / 2.0 - ca.y
                        dy_right = (ca.y + cb.y) / 2.0 - cb.y
                        if abs(dx) > tol:
                            _shift_pose(result, left, dx, 0.0)
                            _shift_pose(result, right, dx, 0.0)
                        if abs(dy_left) > tol:
                            _shift_pose(result, left, 0.0, dy_left)
                        if abs(dy_right) > tol:
                            _shift_pose(result, right, 0.0, dy_right)
                        largest = max(largest, abs(dx), abs(dy_left), abs(dy_right))
                    else:
                        # 水平轴：y 关于轴镜像（整体平移保间距），x 各自对齐到均值
                        dy = axis_value - (ca.y + cb.y) / 2.0
                        dx_left = (ca.x + cb.x) / 2.0 - ca.x
                        dx_right = (ca.x + cb.x) / 2.0 - cb.x
                        if abs(dy) > tol:
                            _shift_pose(result, left, 0.0, dy)
                            _shift_pose(result, right, 0.0, dy)
                        if abs(dx_left) > tol:
                            _shift_pose(result, left, dx_left, 0.0)
                        if abs(dx_right) > tol:
                            _shift_pose(result, right, dx_right, 0.0)
                        largest = max(largest, abs(dy), abs(dx_left), abs(dx_right))
            elif constraint.type == "align":
                anchor = _center(graph, result, constraint.refs[0], mirror_axis)
                for ref in constraint.refs[1:]:
                    center = _center(graph, result, ref, mirror_axis)
                    if constraint.axis == "x":
                        delta = anchor.x - center.x
                        if abs(delta) > tol:
                            _shift_pose(result, ref, delta, 0.0)
                    else:
                        delta = anchor.y - center.y
                        if abs(delta) > tol:
                            _shift_pose(result, ref, 0.0, delta)
                    largest = max(largest, abs(delta))
        if largest <= tol:
            break
    else:
        raise EmbedError(
            "place constraints are inconsistent: align/symmetry projection did "
            "not converge (residual %.6f); check refs %r"
            % (largest, [c.as_dict() for c in constraints
                         if c.type in ("align", "symmetry")]))
    return result, frozen


def keepout_rect_for_page(constraint: PlaceConstraint, dx: float,
                          dy: float) -> Rect:
    """页坐标禁布区 → 页内局部坐标（poses + dx/dy 之前的坐标系）。"""
    x0, y0, x1, y1 = constraint.rect or (0.0, 0.0, 0.0, 0.0)
    return Rect(x0 - dx, y0 - dy, x1 - dx, y1 - dy)


def shifted_constraints(constraints: Sequence[PlaceConstraint],
                        dx: float, dy: float) -> list[PlaceConstraint]:
    """把 keepout 从页坐标平移到局部坐标；其它约束原样返回。"""
    out: list[PlaceConstraint] = []
    for constraint in constraints:
        if constraint.type == "keepout":
            rect = keepout_rect_for_page(constraint, dx, dy)
            out.append(replace(constraint, rect=rect.as_tuple()))
        else:
            out.append(constraint)
    return out


def _intersection_area(box: Rect, rect: Rect) -> tuple[float, float]:
    ox = min(box.x1, rect.x1) - max(box.x0, rect.x0)
    oy = min(box.y1, rect.y1) - max(box.y0, rect.y0)
    return ox, oy


def keepout_violations(poses: Mapping[str, Mapping[str, Any]],
                       graph: DesignGraph,
                       constraints: Sequence[PlaceConstraint],
                       config: Mapping[str, Any]) -> list[dict[str, Any]]:
    mirror_axis = str(config.get("mirror_axis", "x"))
    out: list[dict[str, Any]] = []
    for constraint in constraints:
        if constraint.type != "keepout" or constraint.rect is None:
            continue
        rect = Rect(*constraint.rect)
        for ref in sorted(poses):
            box = world_box(graph, ref, poses[ref], mirror_axis)
            ox, oy = _intersection_area(box, rect)
            if ox > _EPS and oy > _EPS:
                out.append({"ref": ref, "rect": list(constraint.rect),
                            "bbox": list(box.as_tuple())})
    return out


def _grid_shift(value: float, grid: float, direction: int) -> float:
    """把平移量向外取整到 grid 倍数（direction=+1/-1）。"""
    if grid <= 0:
        return value
    amount = abs(value)
    steps = int(amount / grid - 1e-9)
    if steps * grid < amount - 1e-9:
        steps += 1
    return round(direction * max(steps, 1) * grid, 6)


def repair_keepout(poses: dict[str, dict[str, Any]], graph: DesignGraph,
                   constraints: Sequence[PlaceConstraint],
                   config: Mapping[str, Any],
                   bounds: Rect | None = None) -> int:
    """把落在禁布区里的器件沿最小穿透方向推出去；返回移动次数。"""
    grid = float(config.get("grid", 0.0) or 0.0)
    mirror_axis = str(config.get("mirror_axis", "x"))
    moves = 0
    for _round in range(int(config.get("constraint_max_rounds", 40))):
        violations = keepout_violations(poses, graph, constraints, config)
        if not violations:
            break
        changed = 0
        for item in violations:
            ref = str(item["ref"])
            rect = Rect(*item["rect"])
            box = world_box(graph, ref, poses[ref], mirror_axis)
            candidates = [
                (_grid_shift(box.x1 - rect.x0, grid, -1), 0.0),
                (_grid_shift(rect.x1 - box.x0, grid, 1), 0.0),
                (0.0, _grid_shift(box.y1 - rect.y0, grid, -1)),
                (0.0, _grid_shift(rect.y1 - box.y0, grid, 1)),
            ]
            allowed = []
            for dx, dy in candidates:
                shifted = Rect(box.x0 + dx, box.y0 + dy,
                               box.x1 + dx, box.y1 + dy)
                if bounds is None or (
                        shifted.x0 >= bounds.x0 - _EPS
                        and shifted.x1 <= bounds.x1 + _EPS
                        and shifted.y0 >= bounds.y0 - _EPS
                        and shifted.y1 <= bounds.y1 + _EPS):
                    allowed.append((abs(dx) + abs(dy), dx, dy))
            if not allowed:
                allowed = [(abs(dx) + abs(dy), dx, dy) for dx, dy in candidates]
            _, dx, dy = min(allowed)
            _shift_pose(poses, ref, dx, dy)
            moves += 1
            changed += 1
        if not changed:
            break
    return moves


def repair_align_spacing(poses: dict[str, dict[str, Any]], graph: DesignGraph,
                         constraints: Sequence[PlaceConstraint],
                         config: Mapping[str, Any]) -> int:
    """align 只固定一个轴：在另一个轴上把同组器件按 gap 拉开，避免投影后重叠。"""
    grid = float(config.get("grid", 0.0) or 0.0)
    gap = float(config.get("gap", 1.0))
    mirror_axis = str(config.get("mirror_axis", "x"))
    moves = 0
    for constraint in constraints:
        if constraint.type != "align" or len(constraint.refs) < 2:
            continue
        ordered = sorted(
            constraint.refs,
            key=lambda ref: ((world_box(graph, ref, poses[ref], mirror_axis).center.x
                              if constraint.axis == "y"
                              else world_box(graph, ref, poses[ref], mirror_axis).center.y),
                             ref))
        for previous, ref in zip(ordered, ordered[1:]):
            box_prev = world_box(graph, previous, poses[previous], mirror_axis)
            box = world_box(graph, ref, poses[ref], mirror_axis)
            if constraint.axis == "y":
                need = gap - (box.x0 - box_prev.x1)
                if need <= _EPS:
                    continue
                amount = _grid_shift(need, grid, 1)
                _shift_pose(poses, ref, amount, 0.0)
            else:
                need = gap - (box.y0 - box_prev.y1)
                if need <= _EPS:
                    continue
                amount = _grid_shift(need, grid, 1)
                _shift_pose(poses, ref, 0.0, amount)
            moves += 1
    return moves


def repair_symmetry_spacing(poses: dict[str, dict[str, Any]],
                            graph: DesignGraph,
                            constraints: Sequence[PlaceConstraint],
                            config: Mapping[str, Any]) -> int:
    """symmetry 对若投影后重叠：沿镜像轴两侧对称推开（保持中轴不动）。"""
    grid = float(config.get("grid", 0.0) or 0.0)
    gap = float(config.get("gap", 1.0))
    mirror_axis = str(config.get("mirror_axis", "x"))
    moves = 0
    for constraint in constraints:
        if constraint.type != "symmetry":
            continue
        for pair in range(0, len(constraint.refs), 2):
            left, right = constraint.refs[pair], constraint.refs[pair + 1]
            box_a = world_box(graph, left, poses[left], mirror_axis)
            box_b = world_box(graph, right, poses[right], mirror_axis)
            ox = min(box_a.x1, box_b.x1) - max(box_a.x0, box_b.x0)
            oy = min(box_a.y1, box_b.y1) - max(box_a.y0, box_b.y0)
            if ox <= _EPS or oy <= _EPS:
                continue
            if constraint.axis == "x":
                if box_a.center.x > box_b.center.x:
                    left, right = right, left
                    box_a, box_b = box_b, box_a
                need = gap - (box_b.x0 - box_a.x1)
                amount = _grid_shift(max(need / 2.0, 0.0), grid, 1)
                _shift_pose(poses, left, -amount, 0.0)
                _shift_pose(poses, right, amount, 0.0)
            else:
                if box_a.center.y > box_b.center.y:
                    left, right = right, left
                    box_a, box_b = box_b, box_a
                need = gap - (box_b.y0 - box_a.y1)
                amount = _grid_shift(max(need / 2.0, 0.0), grid, 1)
                _shift_pose(poses, left, 0.0, -amount)
                _shift_pose(poses, right, 0.0, amount)
            moves += 1
    return moves


def proximity_distance(poses: Mapping[str, Mapping[str, Any]],
                       graph: DesignGraph, refs: Sequence[str],
                       config: Mapping[str, Any]) -> float:
    mirror_axis = str(config.get("mirror_axis", "x"))
    a = _center(graph, poses, refs[0], mirror_axis)
    b = _center(graph, poses, refs[1], mirror_axis)
    return round(a.distance_to(b), 6)


def repair_proximity(poses: dict[str, dict[str, Any]], graph: DesignGraph,
                     constraints: Sequence[PlaceConstraint],
                     config: Mapping[str, Any]) -> int:
    """把超出 max 的两件沿连线相互拉近到 max；返回移动次数。"""
    grid = float(config.get("grid", 0.0) or 0.0)
    mirror_axis = str(config.get("mirror_axis", "x"))
    moves = 0
    for constraint in constraints:
        if constraint.type != "proximity" or constraint.max_distance is None:
            continue
        a, b = constraint.refs
        ca = _center(graph, poses, a, mirror_axis)
        cb = _center(graph, poses, b, mirror_axis)
        distance = ca.distance_to(cb)
        if distance <= constraint.max_distance + _EPS:
            continue
        excess = distance - constraint.max_distance
        if distance < _EPS:
            continue
        ux = (cb.x - ca.x) / distance
        uy = (cb.y - ca.y) / distance
        step = excess / 2.0
        dx = round(step * ux, 6)
        dy = round(step * uy, 6)
        if grid > 0:
            dx = round(dx / grid) * grid
            dy = round(dy / grid) * grid
        _shift_pose(poses, a, dx, dy)
        _shift_pose(poses, b, -dx, -dy)
        moves += 1
    return moves


def evaluate(poses: Mapping[str, Mapping[str, Any]], graph: DesignGraph,
             constraints: Sequence[PlaceConstraint], config: Mapping[str, Any],
             bounds: Rect | None = None,
             anchors: Mapping[str, float] | None = None,
             min_clearance: float = 0.0) -> dict[str, Any]:
    """独立评估全部硬约束，返回逐项违规（空列表 = 满足）。

    ``min_clearance`` > 0 时把“两个器件 bbox 至少留这么多净空”也作为硬约束
    （布局 gap 语义；DRC 本体间距只要求 0.02，但布线需要更大通道）。
    """
    mirror_axis = str(config.get("mirror_axis", "x"))
    tol = float(config.get("constraint_tolerance", 1e-6))
    out: dict[str, Any] = {"align": [], "symmetry": [], "keepout": [],
                           "proximity": [], "overlaps": [], "clearance": [],
                           "out_of_bounds": [], "ok": True}
    refs = sorted(poses)
    boxes = {ref: world_box(graph, ref, poses[ref], mirror_axis)
             for ref in refs}
    for constraint in constraints:
        if constraint.type == "align":
            values = []
            for ref in constraint.refs:
                center = boxes[ref].center
                values.append(center.x if constraint.axis == "x" else center.y)
            spread = max(values) - min(values)
            if spread > tol:
                out["align"].append({"refs": list(constraint.refs),
                                     "axis": constraint.axis,
                                     "spread": round(spread, 6)})
        elif constraint.type == "symmetry":
            axis_value = (anchors or {}).get("sym:%d" % constraint.index)
            if axis_value is None:
                axis_value = sum(
                    (boxes[ref].center.x if constraint.axis == "x"
                     else boxes[ref].center.y) for ref in constraint.refs
                ) / len(constraint.refs)
            for pair in range(0, len(constraint.refs), 2):
                left, right = constraint.refs[pair], constraint.refs[pair + 1]
                ca, cb = boxes[left].center, boxes[right].center
                if constraint.axis == "x":
                    mid = (ca.x + cb.x) / 2.0
                    orth = abs(ca.y - cb.y)
                    error = max(abs(mid - axis_value), orth)
                else:
                    mid = (ca.y + cb.y) / 2.0
                    orth = abs(ca.x - cb.x)
                    error = max(abs(mid - axis_value), orth)
                if error > tol:
                    out["symmetry"].append(
                        {"refs": [left, right], "axis": constraint.axis,
                         "axis_value": round(axis_value, 6),
                         "error": round(error, 6)})
        elif constraint.type == "proximity":
            distance = proximity_distance(poses, graph, constraint.refs, config)
            if distance > float(constraint.max_distance or 0.0) + tol:
                out["proximity"].append(
                    {"refs": list(constraint.refs), "distance": distance,
                     "max": float(constraint.max_distance or 0.0)})
    keepout_out = out["keepout"]
    for constraint in constraints:
        if constraint.type != "keepout" or constraint.rect is None:
            continue
        rx0, ry0, rx1, ry1 = constraint.rect
        for ref in refs:
            box = boxes[ref]
            ox = min(box.x1, rx1) - max(box.x0, rx0)
            if ox <= _EPS:
                continue
            oy = min(box.y1, ry1) - max(box.y0, ry0)
            if oy > _EPS:
                keepout_out.append({"ref": ref, "rect": list(constraint.rect),
                                    "bbox": list(box.as_tuple())})
    for index, a in enumerate(refs):
        box_a = boxes[a]
        ax0 = box_a.x0
        ay0 = box_a.y0
        ax1 = box_a.x1
        ay1 = box_a.y1
        for b in refs[index + 1:]:
            box_b = boxes[b]
            ox = (box_b.x1 if box_b.x1 < ax1 else ax1) - (
                box_b.x0 if box_b.x0 > ax0 else ax0)
            oy = (box_b.y1 if box_b.y1 < ay1 else ay1) - (
                box_b.y0 if box_b.y0 > ay0 else ay0)
            if ox > _EPS and oy > _EPS:
                out["overlaps"].append({"a": a, "b": b})
            elif min_clearance > 0:
                gap_x = max(box_a.x0 - box_b.x1, box_b.x0 - box_a.x1)
                gap_y = max(box_a.y0 - box_b.y1, box_b.y0 - box_a.y1)
                if gap_x < min_clearance - tol and gap_y < min_clearance - tol:
                    out["clearance"].append(
                        {"a": a, "b": b,
                         "gap": round(max(gap_x, gap_y), 6),
                         "required": float(min_clearance)})
    if bounds is not None:
        for ref in refs:
            box = boxes[ref]
            if (box.x0 < bounds.x0 - tol or box.x1 > bounds.x1 + tol
                    or box.y0 < bounds.y0 - tol or box.y1 > bounds.y1 + tol):
                out["out_of_bounds"].append(
                    {"ref": ref, "bbox": list(box.as_tuple()),
                     "bounds": list(bounds.as_tuple())})
    out["ok"] = not any(out[key] for key in
                        ("align", "symmetry", "keepout", "proximity",
                         "overlaps", "clearance", "out_of_bounds"))
    return out


def violation_messages(result: Mapping[str, Any], limit: int = 6) -> list[str]:
    messages: list[str] = []
    for key in ("overlaps", "clearance", "out_of_bounds", "align", "symmetry",
                "keepout", "proximity"):
        for item in list(result.get(key) or [])[:limit]:
            messages.append("%s: %r" % (key, dict(item)))
    return messages


def enforce(poses: Mapping[str, Mapping[str, Any]], graph: DesignGraph,
            constraints: Sequence[PlaceConstraint], config: Mapping[str, Any],
            bounds: Rect | None = None,
            anchors: Mapping[str, float] | None = None
            ) -> tuple[dict[str, dict[str, Any]], dict[str, float]]:
    """投影 + 修复循环，直到全部硬约束满足；无法满足抛 EmbedError。"""
    if not constraints:
        return _copy_poses(poses), dict(anchors or {})
    result = _copy_poses(poses)
    frozen = dict(anchors or {})
    rounds = int(config.get("constraint_max_rounds", 40))
    report: dict[str, Any] = {}
    for _round in range(rounds):
        result, frozen = project(result, graph, constraints, config, frozen)
        moved = repair_align_spacing(result, graph, constraints, config)
        moved += repair_symmetry_spacing(result, graph, constraints, config)
        moved += repair_keepout(result, graph, constraints, config, bounds)
        moved += repair_proximity(result, graph, constraints, config)
        overlaps = resolve_overlaps(result, graph, config)
        report = evaluate(result, graph, constraints, config, bounds, frozen)
        if report["ok"] and not overlaps:
            return result, frozen
        if not moved and not overlaps:
            break
    raise EmbedError("place constraints cannot be satisfied: %s"
                     % "; ".join(violation_messages(report) or ["unknown"]))


def constraint_report(poses: Mapping[str, Mapping[str, Any]],
                      graph: DesignGraph,
                      constraints: Sequence[PlaceConstraint],
                      config: Mapping[str, Any],
                      anchors: Mapping[str, float] | None = None,
                      page_of: Mapping[str, str] | None = None
                      ) -> list[dict[str, Any]]:
    """给探针/诊断用的逐条实测报告。"""
    mirror_axis = str(config.get("mirror_axis", "x"))
    rows: list[dict[str, Any]] = []
    for constraint in constraints:
        row = constraint.as_dict()
        row["index"] = constraint.index
        if constraint.type == "align":
            values = []
            for ref in constraint.refs:
                center = world_box(graph, ref, poses[ref], mirror_axis).center
                values.append(round(center.x if constraint.axis == "x"
                                    else center.y, 6))
            row["values"] = values
            row["ok"] = (max(values) - min(values)) <= 1e-6
        elif constraint.type == "symmetry":
            axis_value = (anchors or {}).get("sym:%d" % constraint.index)
            pairs = []
            for pair in range(0, len(constraint.refs), 2):
                left, right = constraint.refs[pair], constraint.refs[pair + 1]
                ca = world_box(graph, left, poses[left], mirror_axis).center
                cb = world_box(graph, right, poses[right], mirror_axis).center
                if constraint.axis == "x":
                    pairs.append({"refs": [left, right],
                                  "mid": round((ca.x + cb.x) / 2.0, 6),
                                  "orth": round(abs(ca.y - cb.y), 6)})
                else:
                    pairs.append({"refs": [left, right],
                                  "mid": round((ca.y + cb.y) / 2.0, 6),
                                  "orth": round(abs(ca.x - cb.x), 6)})
            row["axis_value"] = round(float(axis_value), 6) if axis_value is not None else None
            row["pairs"] = pairs
            row["ok"] = all(abs(pair["mid"] - float(axis_value)) <= 1e-6
                            and pair["orth"] <= 1e-6
                            for pair in pairs) if axis_value is not None else False
        elif constraint.type == "keepout":
            hits = keepout_violations(poses, graph, [constraint], config)
            row["hits"] = hits
            row["ok"] = not hits
        elif constraint.type == "proximity":
            distance = proximity_distance(poses, graph, constraint.refs, config)
            row["distance"] = distance
            row["ok"] = distance <= float(constraint.max_distance or 0.0) + 1e-6
        elif constraint.type == "page":
            pages = sorted({(page_of or {}).get(ref, "?") for ref in constraint.refs})
            row["pages"] = pages
            row["ok"] = len(pages) == 1 and pages[0] != "?"
        rows.append(row)
    return rows


__all__ = ["PLACE_TYPES", "ROUTE_TYPES", "EmbedError", "PlaceConstraint",
           "extract_place_constraints", "normalize_page_token",
           "validate_constraints", "page_groups", "page_tokens_in_order",
           "symmetry_axes", "project", "shifted_constraints",
           "keepout_rect_for_page", "keepout_violations", "repair_keepout",
           "repair_align_spacing", "repair_symmetry_spacing",
           "proximity_distance", "repair_proximity", "evaluate",
           "violation_messages", "enforce", "constraint_report"]
