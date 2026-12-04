#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Schematic Compiler v3 — 布局引擎探针（place probe）。

验收口径（t3）：
  * 五个基础电路 + 14 个扩展用例无重叠（bbox 两两不相交）、无越界；
  * **v3 约束**：align / symmetry / keepout / proximity / page 逐项实测生效，
    不可满足的约束必须抛可读的 ``EmbedError``（不许静默忽略）；
  * **复杂黄金图**：42 个黄金 spec 中所有含网表的图跑 frontend→place，
    0 重叠 / 0 越界 / 0 页溢出；
  * **多页每页独立**：页 id/refs 互斥、每页 poses 是页内坐标且全部落在该页
    bounds 内、page_of 与页 refs 一致；
  * 模拟退火/局部搜索不劣于初始排布（确定性种子）；
  * 纯 Python：place 包只 import 标准库与 schc 相对模块；
  * 确定性：同一输入两次求解结果完全一致；
  * 只读：求解前后 Design.as_dict() 不变。

用法：
    python tools/schc_place_probe.py                 # 跑全部用例（人读文本）
    python tools/schc_place_probe.py --json out.json # 同时落 JSON 报告
    python tools/schc_place_probe.py --symbols auto|none|DIR
    python tools/schc_place_probe.py --skip-golden    # 跳过 42 黄金图回归
    python tools/schc_place_probe.py --stress 40     # 附加随机梯形语料压力测试
    python tools/schc_place_probe.py --fuzz 60       # 附加全符号库随机网表测试
    python tools/schc_place_probe.py --corpus test/corpus/synthetic
                                                     # 附加 frontend→place 语料检查

退出码：0 = 全部通过；1 = 有失败项。
"""
from __future__ import annotations

import argparse
import ast
import glob
import json
import os
import random
import sys
from typing import Any, Iterable, Sequence

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SCRIPTS = os.path.join(ROOT, "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

from schc.geometry import Rect, rects_overlap  # noqa: E402
from schc.ir import (Component, Design, Net, PageSpec, PinRef, Port,  # noqa: E402
                     Sheet, Pose)
from schc.place import normalize_config, solve, solve_pages  # noqa: E402
from schc.place.constraints import EmbedError  # noqa: E402
from schc.place.graph import build_graph, world_shape  # noqa: E402

DEFAULT_SYMBOLS = os.path.join(ROOT, "symbols")


# ---------------------------------------------------------------------------
# 迷你构造器
# ---------------------------------------------------------------------------
def comp(ref: str, kind: str, **params: Any) -> Component:
    return Component(ref=ref, kind=kind, pose=Pose(), params=dict(params))


def net(name: str, klass: str, pins: Sequence[str]) -> Net:
    return Net(name=name, klass=klass,
               pins=[PinRef.parse(text) for text in pins])


def port(name: str, direction: str, net_name: str) -> Port:
    return Port(name=name, direction=direction, net=net_name)


def make_design(sheets: Sequence[Sheet],
                styles: dict[str, Any] | None = None) -> Design:
    return Design(sheets=list(sheets),
                  styles=dict(styles or {"theme": "exam", "page": "A4",
                                         "grid": 0.5, "font_family": "serif"}))


# ---------------------------------------------------------------------------
# 符号库加载（优先真实 SymbolSpec；库还没生成时退回通用推导）
# ---------------------------------------------------------------------------
class _FallbackSpec:
    """仅在 symbols/*.json 缺失时给探针用的最小 spec（鸭子类型）。"""

    def __init__(self, data: dict[str, Any]) -> None:
        self.kind = str(data["kind"])
        self.klass = str(data.get("class") or data.get("klass") or "passive")
        self.pins = [dict(p) for p in data.get("pins", [])]
        self.bbox = [float(v) for v in data.get("bbox", [-0.5, -0.5, 0.5, 0.5])]


def load_symbols(mode: str = "auto") -> tuple[dict[str, Any], str]:
    if mode == "none":
        return {}, "none (derived shapes)"
    directory = DEFAULT_SYMBOLS if mode == "auto" else mode
    names = sorted(name for name in os.listdir(directory)
                   if name.endswith(".json")) if os.path.isdir(directory) else []
    if not names:
        return {}, "empty %s (derived shapes)" % directory
    try:
        from schc.symbols.spec import load_library
        library = load_library(directory)
        return library, "symbols/%s (%d kinds)" % (
            ",".join(names[:3]) + ("..." if len(names) > 3 else ""), len(library))
    except Exception as exc:  # 符号包半成品时不让探针挂掉
        library: dict[str, Any] = {}
        for name in names:
            try:
                with open(os.path.join(directory, name), "r",
                          encoding="utf-8") as handle:
                    data = json.load(handle)
            except Exception:
                continue
            items = data.get("symbols") if isinstance(data, dict) else data
            if not isinstance(items, list):
                items = [data]
            for item in items:
                if isinstance(item, dict) and "kind" in item:
                    library[str(item["kind"])] = _FallbackSpec(item)
        return library, "fallback json (%d kinds; import error: %s)" % (
            len(library), type(exc).__name__)


# ---------------------------------------------------------------------------
# 独立校验（不依赖 place 自报的 diagnostics）
# ---------------------------------------------------------------------------
def validate_layout(design: Design, placement: dict[str, Any],
                    symbols: dict[str, Any],
                    config: dict[str, Any] | None = None) -> dict[str, Any]:
    cfg = normalize_config(config)
    poses = placement["poses"]
    page_of = placement.get("page_of") or {}
    sheet_sizes = placement["sheet_sizes"]
    pages = {page["id"]: page for page in placement.get("pages", [])}
    problems: list[str] = []
    refs: set[str] = set()
    graphs = {}
    for sheet in design.sheets:
        graph = build_graph(sheet, symbols, cfg)
        graphs[sheet.id] = graph
        refs.update(sheet_component_refs(sheet))
    if set(poses) != refs:
        problems.append("poses keys mismatch: missing=%r extra=%r"
                        % (sorted(refs - set(poses))[:8],
                           sorted(set(poses) - refs)[:8]))
    if not sheet_sizes:
        problems.append("sheet_sizes empty")
    for page_id, size in sheet_sizes.items():
        if float(size["w"]) <= 0 or float(size["h"]) <= 0:
            problems.append("sheet %s has non-positive size %r" % (page_id, size))
    # 页面归属与边界/重叠
    by_page: dict[str, list[str]] = {}
    for ref, pose in poses.items():
        page_id = page_of.get(ref)
        if page_id is None:
            problems.append("ref %s has no page_of entry" % ref)
            continue
        if page_id not in sheet_sizes:
            problems.append("ref %s references unknown page %r" % (ref, page_id))
            continue
        by_page.setdefault(page_id, []).append(ref)
        rot = int(pose["rot"])
        mirror = int(pose["mirror"])
        if rot not in (0, 90, 180, 270) or mirror not in (0, 1):
            problems.append("ref %s has bad pose %r" % (ref, pose))
    for page_id, refs_in_page in sorted(by_page.items()):
        size = sheet_sizes[page_id]
        page = pages.get(page_id) or {}
        bounds_raw = page.get("bounds")
        if bounds_raw:
            page_rect = Rect(*[float(v) for v in bounds_raw])
        else:
            margin = float(cfg["margin"])
            page_rect = Rect(margin, margin, float(size["w"]) - margin,
                             float(size["h"]) - margin)
        boxes: dict[str, Rect] = {}
        for ref in sorted(refs_in_page):
            sheet_id = page.get("sheet")
            graph = graphs.get(sheet_id) or build_graph(
                find_sheet(design, ref), symbols, cfg)
            pose = poses[ref]
            shape = graph.shape(ref)
            world = world_shape(shape, float(pose["x"]), float(pose["y"]),
                               int(pose["rot"]), int(pose["mirror"]),
                               str(cfg["mirror_axis"]))
            boxes[ref] = world.bbox
            box = world.bbox
            if (box.x0 < page_rect.x0 - 1e-6 or box.x1 > page_rect.x1 + 1e-6
                    or box.y0 < page_rect.y0 - 1e-6
                    or box.y1 > page_rect.y1 + 1e-6):
                problems.append("page %s: %s out of bounds %r vs %r"
                                % (page_id, ref, box.as_tuple(),
                                   page_rect.as_tuple()))
        names = sorted(boxes)
        for i, a in enumerate(names):
            for b in names[i + 1:]:
                if rects_overlap(boxes[a], boxes[b], 0.0) and \
                        _strict_overlap(boxes[a], boxes[b]):
                    problems.append("page %s: %s overlaps %s"
                                    % (page_id, a, b))
    grid = float(cfg["grid"])
    if grid > 0:
        for block in placement.get("blocks", []):
            if block.get("page") not in sheet_sizes:
                continue
            rect = block["rect"]
            for value in rect[:2]:
                if abs(float(value) / grid - round(float(value) / grid)) > 1e-6:
                    problems.append("block %s origin %r not on grid %r"
                                    % (block["id"], value, grid))
    diag = placement.get("diagnostics") or {}
    if diag.get("overlaps"):
        problems.append("diagnostics report %d overlap(s)" % len(diag["overlaps"]))
    if diag.get("out_of_bounds"):
        problems.append("diagnostics report %d out-of-bounds"
                        % len(diag["out_of_bounds"]))
    return {"ok": not problems, "problems": problems,
            "page_count": len(sheet_sizes),
            "ref_count": len(poses)}


def _strict_overlap(a: Rect, b: Rect) -> bool:
    """严格内部相交（相切不算重叠）——与 legalize 口径一致。"""
    sx = max(a.x0 - b.x1, b.x0 - a.x1)
    sy = max(a.y0 - b.y1, b.y0 - a.y1)
    return sx < -1e-9 and sy < -1e-9


def sheet_component_refs(sheet: Sheet) -> set[str]:
    return {comp.ref for comp in sheet.components}


def find_sheet(design: Design, ref: str) -> Sheet:
    for sheet in design.sheets:
        if any(comp.ref == ref for comp in sheet.components):
            return sheet
    raise KeyError(ref)


# ---------------------------------------------------------------------------
# 五个验收电路
# ---------------------------------------------------------------------------
def circuit_divider(V: str = "V", R: str = "R", C: str = "C") -> Design:
    comps = [comp("V1", V, value="12V"), comp("R1", R, value="10k"),
             comp("R2", R, value="10k")]
    nets = [net("VIN", "analog", ["V1.1", "R1.1"]),
            net("MID", "analog", ["R1.2", "R2.1"]),
            net("GND", "ground", ["V1.2", "R2.2"])]
    ports = [port("VIN", "in", "VIN"), port("OUT", "out", "MID")]
    return make_design([Sheet(id="main", components=comps, nets=nets,
                              ports=ports)])


def circuit_rc(V: str = "V", R: str = "R", C: str = "C") -> Design:
    comps = [comp("V1", V, value="5V"), comp("R1", R, value="1k"),
             comp("C1", C, value="100n")]
    nets = [net("VIN", "analog", ["V1.1", "R1.1"]),
            net("OUT", "analog", ["R1.2", "C1.1"]),
            net("GND", "ground", ["V1.2", "C1.2"])]
    ports = [port("IN", "in", "VIN"), port("OUT", "out", "OUT")]
    return make_design([Sheet(id="main", components=comps, nets=nets,
                              ports=ports)])


def circuit_diff_pair(Q: str = "Q_npn", R: str = "R", V: str = "V") -> Design:
    comps = [comp("Q1", Q, value="2N3904"), comp("Q2", Q, value="2N3904"),
             comp("RC1", R, value="4.7k"), comp("RC2", R, value="4.7k"),
             comp("RE", R, value="4.7k"), comp("V1", V, value="12V")]
    nets = [net("VCC", "power", ["V1.1", "RC1.1", "RC2.1"]),
            net("GND", "ground", ["V1.2", "RE.2"]),
            net("INP", "analog", ["Q1.B"]),
            net("INN", "analog", ["Q2.B"]),
            net("TAIL", "analog", ["Q1.E", "Q2.E", "RE.1"]),
            net("OUTP", "analog", ["Q1.C", "RC1.2"]),
            net("OUTN", "analog", ["Q2.C", "RC2.2"])]
    ports = [port("INP", "in", "INP"), port("INN", "in", "INN"),
             port("OUTP", "out", "OUTP"), port("OUTN", "out", "OUTN")]
    return make_design([Sheet(id="main", components=comps, nets=nets,
                              ports=ports)])


def circuit_bridge(R: str = "R", V: str = "V") -> Design:
    comps = [comp("R1", R, value="1k"), comp("R2", R, value="1k"),
             comp("R3", R, value="1k"), comp("R4", R, value="1k"),
             comp("V1", V, value="5V")]
    nets = [net("VCC", "power", ["V1.1", "R1.1", "R2.1"]),
            net("GND", "ground", ["V1.2", "R3.2", "R4.2"]),
            net("LEFT", "analog", ["R1.2", "R3.1"]),
            net("RIGHT", "analog", ["R2.2", "R4.1"])]
    ports = [port("DETP", "out", "LEFT"), port("DETN", "out", "RIGHT")]
    return make_design([Sheet(id="main", components=comps, nets=nets,
                              ports=ports)])


def circuit_inverter_chain(n: int = 3, NOT: str = "NOT") -> Design:
    comps = [comp("G%d" % (i + 1), NOT) for i in range(n)]
    nets = [net("N_IN", "digital", ["G1.in"])]
    for i in range(n - 1):
        nets.append(net("N%d" % (i + 1), "digital",
                        ["G%d.out" % (i + 1), "G%d.in" % (i + 2)]))
    nets.append(net("N_OUT", "digital", ["G%d.out" % n]))
    ports = [port("IN", "in", "N_IN"), port("OUT", "out", "N_OUT")]
    return make_design([Sheet(id="main", components=comps, nets=nets,
                              ports=ports)])


def circuit_rc_parallel_bank(R: str = "R", C: str = "C", V: str = "V") -> Design:
    """额外：多支路并联的电源旁路库（检验通用簇/多块排布）。"""
    comps = [comp("V1", V, value="5V")]
    nets = [net("VCC", "power", ["V1.1"]), net("GND", "ground", ["V1.2"])]
    for i in range(1, 5):
        comps.append(comp("C%d" % i, C, value="100n"))
        nets[0].pins.append(PinRef.parse("C%d.1" % i))
        nets[1].pins.append(PinRef.parse("C%d.2" % i))
    comps.append(comp("R1", R, value="10k"))
    nets[0].pins.append(PinRef.parse("R1.1"))
    nets[1].pins.append(PinRef.parse("R1.2"))
    return make_design([Sheet(id="main", components=comps, nets=nets,
                              ports=[port("VCC", "in", "VCC")])])


def circuit_paged_divider(count: int = 16, R: str = "R", V: str = "V") -> Design:
    """多页用例：每组分压器各自独立轨，内容必然超过一页。"""
    comps: list[Component] = []
    nets: list[Net] = []
    ports: list[Port] = []
    for i in range(count):
        suffix = str(i + 1)
        comps.extend([comp("R%s_A" % suffix, R, value="10k"),
                      comp("R%s_B" % suffix, R, value="10k"),
                      comp("V%s" % suffix, V, value="12V")])
        nets.extend([
            net("IN%s" % suffix, "analog", ["V%s.1" % suffix, "R%s_A.1" % suffix]),
            net("MID%s" % suffix, "analog", ["R%s_A.2" % suffix,
                                             "R%s_B.1" % suffix]),
            net("GND%s" % suffix, "ground", ["V%s.2" % suffix,
                                             "R%s_B.2" % suffix]),
        ])
        ports.append(port("IN%s" % suffix, "in", "IN%s" % suffix))
    return make_design([Sheet(id="main", components=comps, nets=nets,
                              ports=ports)])


def circuit_mixed_ic(R: str = "R", C: str = "C") -> Design:
    """额外：IC 块 + 去耦 + 分压（检验通用簇与多引脚块）。"""
    comps = [comp("U1", "IC", value="LM358"),
             comp("R1", R, value="10k"), comp("R2", R, value="10k"),
             comp("C1", C, value="100n")]
    nets = [net("VCC", "power", ["C1.1", "R1.1"]),
            net("GND", "ground", ["C1.2", "R2.2", "U1.gnd"]),
            net("MID", "analog", ["R1.2", "R2.1", "U1.in"]),
            net("OUT", "analog", ["U1.out"])]
    ports = [port("IN", "in", "MID"), port("OUT", "out", "OUT")]
    return make_design([Sheet(id="main", components=comps, nets=nets,
                              ports=ports)])


def circuit_current_mirror(Q: str = "Q_npn", R: str = "R", V: str = "V") -> Design:
    comps = [comp("Q1", Q), comp("Q2", Q), comp("R1", R, value="1k"),
             comp("RL", R, value="2k"), comp("V1", V, value="12V")]
    nets = [net("VCC", "power", ["V1.1", "R1.1"]),
            net("GND", "ground", ["V1.2"]),
            net("IREF", "analog", ["R1.2", "Q1.B", "Q1.C"]),
            net("OUT", "analog", ["Q2.C", "RL.1"]),
            net("GND2", "ground", ["Q2.E"]),
            net("GND1", "ground", ["Q1.E"])]
    return make_design([Sheet(id="main", components=comps, nets=nets,
                              ports=[port("OUT", "out", "OUT")])])


def circuit_multi_sheet(R: str = "R", C: str = "C", V: str = "V") -> Design:
    """多 sheet（不同 sheet id）用例：验证每 sheet 独立成页、poses 键不冲突。"""
    sheet_a = Sheet(
        id="power", components=[comp("R1", R), comp("R2", R), comp("V1", V)],
        nets=[net("VIN", "analog", ["V1.1", "R1.1"]),
              net("MID", "analog", ["R1.2", "R2.1"]),
              net("GND", "ground", ["V1.2", "R2.2"])],
        ports=[port("VIN", "in", "VIN"), port("OUT", "out", "MID")])
    sheet_b = Sheet(
        id="filter", components=[comp("R3", R), comp("C1", C), comp("V2", V)],
        nets=[net("IN2", "analog", ["V2.1", "R3.1"]),
              net("OUT2", "analog", ["R3.2", "C1.1"]),
              net("GND2", "ground", ["V2.2", "C1.2"])],
        ports=[port("IN", "in", "IN2"), port("OUT", "out", "OUT2")])
    return make_design([sheet_a, sheet_b])


def circuit_empty() -> Design:
    """空图：布局引擎必须返回合法的空 Placement。"""
    return make_design([Sheet(id="main", components=[], nets=[], ports=[])])


def circuit_derived_kind(R: str = "R") -> Design:
    """注册表里没有的 kind：走通用形状推导（只影响测量，不产生几何字面量）。"""
    comps = [comp("X1", "MYSTERY_BLOCK"), comp("R1", R),
             comp("X2", "MYSTERY_2PIN")]
    nets = [net("VCC", "power", ["X1.p", "R1.1"]),
            net("MID", "analog", ["X1.q", "X2.1", "R1.2"]),
            net("GND", "ground", ["X1.r", "X2.2"])]
    return make_design([Sheet(id="main", components=comps, nets=nets,
                              ports=[port("OUT", "out", "MID")])])


def circuit_amp_opamp(Q: str = "Q_npn", R: str = "R", V: str = "V",
                      U: str = "U") -> Design:
    """额外：单管放大级 + 运放反相级（检验 amp_stage/opamp_stage/供电并入）。"""
    comps = [comp("Q1", Q), comp("RC", R), comp("RE", R), comp("V1", V),
             comp("U1", U), comp("RIN", R), comp("RF", R)]
    nets = [net("VCC", "power", ["V1.1", "RC.1"]),
            net("GND", "ground", ["V1.2", "RE.2"]),
            net("IN", "analog", ["Q1.B"]),
            net("C1", "analog", ["Q1.C", "RC.2"]),
            net("E1", "analog", ["Q1.E", "RE.1"]),
            net("UIN", "analog", ["U1.in1", "RIN.1"]),
            net("UOUT", "analog", ["U1.out", "RF.1"]),
            net("FB", "analog", ["U1.in2", "RF.2", "RIN.2"])]
    ports = [port("IN", "in", "IN"), port("OUT", "out", "UOUT")]
    return make_design([Sheet(id="main", components=comps, nets=nets,
                              ports=ports)])


def circuit_diode_ground(D: str = "D", R: str = "R", V: str = "V") -> Design:
    """额外：极性件 + 单端地符号（检验取向与地符号吸附）。"""
    comps = [comp("V1", V), comp("D1", D), comp("R1", R),
             comp("GND1", "ground")]
    nets = [net("VIN", "analog", ["V1.1", "D1.1"]),
            net("MID", "analog", ["D1.2", "R1.1"]),
            net("GND", "ground", ["R1.2", "V1.2", "GND1.1"])]
    ports = [port("IN", "in", "VIN")]
    return make_design([Sheet(id="main", components=comps, nets=nets,
                              ports=ports)])


CASES = [
    ("divider", circuit_divider),
    ("rc_lowpass", circuit_rc),
    ("diff_pair", circuit_diff_pair),
    ("wheatstone_bridge", circuit_bridge),
    ("inverter_chain", circuit_inverter_chain),
    ("rc_bank", circuit_rc_parallel_bank),
    ("paged_divider", circuit_paged_divider),
    ("mixed_ic", circuit_mixed_ic),
    ("current_mirror", circuit_current_mirror),
    ("amp_opamp", circuit_amp_opamp),
    ("diode_ground", circuit_diode_ground),
    ("multi_sheet", circuit_multi_sheet),
    ("empty", circuit_empty),
    ("derived_kind", circuit_derived_kind),
]


# ---------------------------------------------------------------------------
# v3 约束用例（align / symmetry / keepout / proximity / page / 不可满足）
# ---------------------------------------------------------------------------
def with_place_constraints(design: Design,
                           constraints: Sequence[dict[str, Any]]) -> Design:
    design.sheets[0].constraints = [dict(item) for item in constraints]
    return design


def circuit_constraint_align() -> Design:
    return with_place_constraints(circuit_rc_parallel_bank(), [
        {"type": "align", "refs": ["C1", "C2", "C3", "C4"], "axis": "y"},
    ])


def circuit_constraint_symmetry() -> Design:
    return with_place_constraints(circuit_diff_pair(), [
        {"type": "symmetry", "refs": ["Q1", "Q2"], "axis": "x"},
    ])


def circuit_constraint_proximity() -> Design:
    return with_place_constraints(circuit_rc_parallel_bank(), [
        {"type": "proximity", "refs": ["C1", "C4"], "max": 4.0},
    ])


def circuit_constraint_page() -> Design:
    comps = [comp("R1", "R"), comp("R2", "R"), comp("V1", "V"),
             comp("R3", "R"), comp("R4", "R"), comp("V2", "V")]
    nets = [net("A", "analog", ["V1.1", "R1.1"]),
            net("B", "analog", ["R1.2", "R2.1"]),
            net("G1", "ground", ["V1.2", "R2.2"]),
            net("C", "analog", ["V2.1", "R3.1"]),
            net("D", "analog", ["R3.2", "R4.1"]),
            net("G2", "ground", ["V2.2", "R4.2"])]
    design = make_design([Sheet(id="main", components=comps, nets=nets,
                                ports=[])])
    return with_place_constraints(design, [
        {"type": "page", "refs": ["R1", "R2", "V1"], "page": 1},
        {"type": "page", "refs": ["R3", "R4", "V2"], "page": 2},
    ])


def circuit_constraint_page_split() -> Design:
    """page 约束落在同一个链块内部：必须按页拆块、每页独立。"""
    design = circuit_divider()
    return with_place_constraints(design, [
        {"type": "page", "refs": ["R1"], "page": 1},
        {"type": "page", "refs": ["R2", "V1"], "page": 2},
    ])


def circuit_constraint_pagespec() -> Design:
    """固定 PageSpec：页尺寸/页框/标题栏必须原样进入 PageIR。"""
    design = circuit_divider()
    design.sheets[0].page = PageSpec(id="main", sheet="main", w=12.0, h=14.0,
                                     margin=0.5, frame="exam",
                                     title_block={"title": "约束页"})
    return design


def _center_of(graph: Any, poses: dict[str, Any], ref: str,
               config: dict[str, Any]) -> Any:
    pose = poses[ref]
    return world_shape(graph.shape(ref), float(pose["x"]), float(pose["y"]),
                       int(pose["rot"]), int(pose["mirror"]),
                       str(config["mirror_axis"])).bbox.center


def _box_of(graph: Any, poses: dict[str, Any], ref: str,
            config: dict[str, Any]) -> Rect:
    pose = poses[ref]
    return world_shape(graph.shape(ref), float(pose["x"]), float(pose["y"]),
                       int(pose["rot"]), int(pose["mirror"]),
                       str(config["mirror_axis"])).bbox


def check_constraint_effects(design: Design, placement: dict[str, Any],
                             symbols: dict[str, Any],
                             config: dict[str, Any] | None = None) -> list[str]:
    """独立复测每条 place 约束（不用 place 的 constraint_report 结论）。"""
    cfg = normalize_config(config)
    problems: list[str] = []
    poses = placement["poses"]
    page_of = placement.get("page_of") or {}
    for sheet in design.sheets:
        raw = getattr(sheet, "constraints", None)
        if isinstance(raw, dict):
            entries = list(raw.get("place") or [])
        elif isinstance(raw, (list, tuple)):
            entries = list(raw)
        else:
            entries = []
        if not entries:
            continue
        graph = build_graph(sheet, symbols, cfg)
        for entry in entries:
            ctype = str(entry.get("type") or "")
            refs = [str(ref) for ref in entry.get("refs") or []]
            if ctype == "align":
                values = [_center_of(graph, poses, ref, cfg) for ref in refs]
                coords = [point.x if entry.get("axis") == "x" else point.y
                          for point in values]
                if max(coords) - min(coords) > 1e-6:
                    problems.append("align %r violated: %r"
                                    % (refs, [round(v, 6) for v in coords]))
            elif ctype == "symmetry":
                report = None
                for page in placement.get("pages", []):
                    for row in page.get("constraint_report") or []:
                        if row.get("type") == "symmetry" and \
                                list(row.get("refs") or []) == refs:
                            report = row
                axis = (report or {}).get("axis_value")
                for index in range(0, len(refs), 2):
                    left, right = refs[index], refs[index + 1]
                    ca = _center_of(graph, poses, left, cfg)
                    cb = _center_of(graph, poses, right, cfg)
                    if entry.get("axis") == "x":
                        mid = (ca.x + cb.x) / 2.0
                        orth = abs(ca.y - cb.y)
                    else:
                        mid = (ca.y + cb.y) / 2.0
                        orth = abs(ca.x - cb.x)
                    if axis is None or abs(mid - float(axis)) > 1e-6 or orth > 1e-6:
                        problems.append(
                            "symmetry %r violated: mid=%r axis=%r orth=%r"
                            % ([left, right], round(mid, 6), axis, round(orth, 6)))
            elif ctype == "proximity":
                ca = _center_of(graph, poses, refs[0], cfg)
                cb = _center_of(graph, poses, refs[1], cfg)
                distance = ca.distance_to(cb)
                if distance > float(entry.get("max", 0)) + 1e-6:
                    problems.append("proximity %r violated: %.6f > %r"
                                    % (refs, distance, entry.get("max")))
            elif ctype == "keepout":
                rect = Rect(*[float(v) for v in entry.get("rect") or []])
                for page in placement.get("pages", []):
                    page_refs = [ref for ref in refs if ref] or \
                        list(page.get("refs") or [])
                    for ref in page_refs:
                        if ref not in poses:
                            continue
                        box = _box_of(graph, poses, ref, cfg)
                        ox = min(box.x1, rect.x1) - max(box.x0, rect.x0)
                        oy = min(box.y1, rect.y1) - max(box.y0, rect.y0)
                        if ox > 1e-9 and oy > 1e-9:
                            problems.append("keepout %r hit by %s on page %s"
                                            % (list(rect.as_tuple()), ref,
                                               page.get("id")))
            elif ctype == "page":
                pages = sorted({page_of.get(ref, "?") for ref in refs})
                if len(pages) != 1 or pages[0] == "?":
                    problems.append("page constraint %r violated: pages=%r"
                                    % (refs, pages))
    diagnostics = placement.get("diagnostics") or {}
    for row in diagnostics.get("constraint_violations") or []:
        problems.append("place self-report constraint violation: %r" % (row,))
    return problems


def validate_page_independence(design: Design, placement: dict[str, Any],
                               symbols: dict[str, Any],
                               config: dict[str, Any] | None = None) -> list[str]:
    """多页每页独立：refs 互斥覆盖、poses 页内、bounds 内、page_of 一致。"""
    cfg = normalize_config(config)
    problems: list[str] = []
    pages = list(placement.get("pages") or [])
    if not pages:
        return ["placement has no pages"]
    seen: dict[str, str] = {}
    page_ids = set()
    all_refs = {component.ref for sheet in design.sheets
                for component in sheet.components}
    for page in pages:
        page_id = str(page.get("id"))
        if page_id in page_ids:
            problems.append("duplicate page id %r" % page_id)
        page_ids.add(page_id)
        refs = [str(ref) for ref in page.get("refs") or []]
        page_poses = page.get("poses") or {}
        if set(page_poses) != set(refs):
            problems.append("page %s: poses keys mismatch refs" % page_id)
        for ref in refs:
            if ref in seen:
                problems.append("ref %s appears on pages %s and %s"
                                % (ref, seen[ref], page_id))
            seen[ref] = page_id
            if placement["page_of"].get(ref) != page_id:
                problems.append("page_of mismatch for %s (%r != %r)"
                                % (ref, placement["page_of"].get(ref), page_id))
        if float(page.get("w", 0)) <= 0 or float(page.get("h", 0)) <= 0:
            problems.append("page %s has non-positive size" % page_id)
        bounds_raw = page.get("bounds")
        if not bounds_raw:
            problems.append("page %s has no bounds" % page_id)
            continue
        bounds = Rect(*[float(value) for value in bounds_raw])
        sheet = next((item for item in design.sheets
                      if item.id == page.get("sheet")), None)
        if sheet is None:
            problems.append("page %s references unknown sheet" % page_id)
            continue
        graph = build_graph(sheet, symbols, cfg)
        for ref in refs:
            if ref not in page_poses:
                continue
            box = _box_of(graph, page_poses, ref, cfg)
            if (box.x0 < bounds.x0 - 1e-6 or box.x1 > bounds.x1 + 1e-6
                    or box.y0 < bounds.y0 - 1e-6 or box.y1 > bounds.y1 + 1e-6):
                problems.append("page %s: %s outside page bounds" % (page_id, ref))
    if set(seen) != all_refs:
        problems.append("pages do not cover all components: missing=%r extra=%r"
                        % (sorted(all_refs - set(seen))[:6],
                           sorted(set(seen) - all_refs)[:6]))
    # 每页的 sheet 尺寸与 placement.sheet_sizes 一致
    for page in pages:
        size = (placement.get("sheet_sizes") or {}).get(str(page.get("id")))
        if size is None:
            problems.append("sheet_sizes missing page %r" % page.get("id"))
        elif (abs(float(size["w"]) - float(page["w"])) > 1e-6
              or abs(float(size["h"]) - float(page["h"])) > 1e-6):
            problems.append("sheet_sizes mismatch for page %r" % page.get("id"))
    return problems


def check_anneal_improvement(design: Design, symbols: dict[str, Any],
                             config: dict[str, Any] | None = None) -> list[str]:
    """退火/局部搜索不得让代价变差（同输入、确定性种子）。"""
    from schc.place.anneal import optimise
    from schc.place.cost import page_cost, score

    cfg = normalize_config(config)
    plain = solve(design, symbols, dict(cfg, anneal_steps=0,
                                       local_search_passes=0))
    graph = build_graph(design.sheets[0], symbols, cfg)
    poses = {ref: dict(pose) for ref, pose in plain["poses"].items()}
    before = dict(page_cost(poses, graph, cfg))
    before["area"] = plain["cost"]["area"]
    before_score = score(before, cfg)
    result = optimise(poses, graph, [], cfg)
    after = dict(page_cost(result["poses"], graph, cfg))
    after["area"] = plain["cost"]["area"]
    after_score = score(after, cfg)
    if after_score > before_score + 1e-6:
        return ["anneal worsened cost: %.6f -> %.6f" % (before_score, after_score)]
    return []


def run_constraint_cases(symbols: dict[str, Any]) -> list[dict[str, Any]]:
    """v3 约束用例：逐条实测 + 不可满足约束的可读报错。"""
    reports: list[dict[str, Any]] = []
    builders = [
        ("constraint_align", circuit_constraint_align),
        ("constraint_symmetry", circuit_constraint_symmetry),
        ("constraint_proximity", circuit_constraint_proximity),
        ("constraint_page", circuit_constraint_page),
        ("constraint_page_split", circuit_constraint_page_split),
        ("constraint_pagespec", circuit_constraint_pagespec),
    ]
    for name, builder in builders:
        design = builder()
        try:
            placement = solve(design, symbols, None)
            problems = check_constraint_effects(design, placement, symbols)
            problems.extend(validate_page_independence(design, placement,
                                                       symbols))
            problems.extend(check_determinism(design, symbols))
            if name in ("constraint_page", "constraint_page_split"):
                problems.extend(validate_solve_pages(design, symbols))
            if name == "constraint_page":
                pages = placement["pages"]
                if len(pages) != 2:
                    problems.append("expected 2 pages, got %d" % len(pages))
                if {ref for page in pages for ref in page["refs"]} != \
                        {component.ref for component in design.sheets[0].components}:
                    problems.append("page refs do not cover all components")
            if name == "constraint_page_split":
                if len(placement["pages"]) != 2:
                    problems.append("page split expected 2 pages, got %d"
                                    % len(placement["pages"]))
                if any(len(block["refs"]) == len(design.sheets[0].components)
                       for block in placement["blocks"]):
                    problems.append("page constraint did not split the chain block")
            if name == "constraint_pagespec":
                page = placement["pages"][0]
                if (abs(page["w"] - 12.0) > 1e-6
                        or abs(page["h"] - 14.0) > 1e-6):
                    problems.append("fixed PageSpec size not honored: %rx%r"
                                    % (page["w"], page["h"]))
                if page["frame"] != "exam":
                    problems.append("PageSpec frame not carried: %r"
                                    % page.get("frame"))
                if page.get("title_block", {}).get("title") != "约束页":
                    problems.append("PageSpec title_block not carried")
            reports.append({"case": name, "ok": not problems,
                            "problems": problems, "constraint": True,
                            "pages": [page["id"] for page in placement["pages"]]})
        except Exception as exc:  # noqa: BLE001
            reports.append({"case": name, "ok": False,
                            "problems": ["exception: %s: %s"
                                         % (type(exc).__name__, exc)],
                            "constraint": True})
    # keepout 用基线布局里的真实位置构造，确保它本来会压到器件
    try:
        fixed = {"page_mode": "fixed",
                 "page_spec": {"w": 10.0, "h": 14.0, "margin": 0.5}}
        base_design = circuit_divider()
        base = solve(base_design, symbols, fixed)
        graph = build_graph(base_design.sheets[0], symbols,
                            normalize_config())
        box = _box_of(graph, base["poses"], "R1", normalize_config())
        rect = [round(box.x0 + 0.1, 3), round(box.y0 + 0.1, 3),
                round(box.x1 - 0.1, 3), round(box.y1 - 0.1, 3)]
        design = with_place_constraints(circuit_divider(), [
            {"type": "keepout", "rect": rect},
        ])
        placement = solve(design, symbols, fixed)
        problems = check_constraint_effects(design, placement, symbols, fixed)
        moved = placement["poses"]["R1"] != base["poses"]["R1"]
        if not moved:
            problems.append("keepout did not move R1 (constraint ineffective)")
        reports.append({"case": "constraint_keepout", "ok": not problems,
                        "problems": problems, "constraint": True,
                        "keepout": rect})
    except Exception as exc:  # noqa: BLE001
        reports.append({"case": "constraint_keepout", "ok": False,
                        "problems": ["exception: %s: %s"
                                     % (type(exc).__name__, exc)],
                        "constraint": True})
    # 不可满足：引用不存在的器件必须抛可读 EmbedError（不许静默忽略）
    try:
        design = with_place_constraints(circuit_divider(), [
            {"type": "align", "refs": ["R1", "R404"], "axis": "y"},
        ])
        solve(design, symbols, None)
        reports.append({"case": "constraint_unsatisfiable", "ok": False,
                        "problems": ["missing component constraint was not "
                                     "rejected"], "constraint": True})
    except EmbedError as exc:
        ok = "R404" in str(exc) or "unknown" in str(exc)
        reports.append({"case": "constraint_unsatisfiable", "ok": ok,
                        "problems": [] if ok else ["EmbedError message not "
                                                   "readable: %s" % exc],
                        "constraint": True, "error": str(exc)})
    except Exception as exc:  # noqa: BLE001
        reports.append({"case": "constraint_unsatisfiable", "ok": False,
                        "problems": ["expected EmbedError, got %s: %s"
                                     % (type(exc).__name__, exc)],
                        "constraint": True})
    return reports


def validate_solve_pages(design: Design, symbols: dict[str, Any]) -> list[str]:
    """solve_pages 的 PageIR 字段/页号/每页 poses 必须与 placement 一致。"""
    problems: list[str] = []
    result = solve_pages(design, symbols, None)
    pages = result.get("pages") or []
    if not pages:
        return ["solve_pages returned no pages"]
    by_sheet: dict[str, list[dict[str, Any]]] = {}
    for entry in pages:
        by_sheet.setdefault(str(entry.get("sheet")), []).append(entry)
    for index, page in enumerate(pages):
        for key in ("id", "sheet", "w", "h", "margin", "frame",
                    "title_block", "poses", "wires", "junctions", "labels",
                    "net_labels", "ports", "components", "symbols"):
            if key not in page:
                problems.append("PageIR missing %r on page %s"
                                % (key, page.get("id")))
        seq = by_sheet.get(str(page.get("sheet")), [])
        expected = seq.index(page) + 1 if page in seq else index + 1
        if int(page.get("number", 0)) != expected:
            problems.append("PageIR number mismatch on page %s" % page.get("id"))
        if int(page.get("total", 0)) != len(seq):
            problems.append("PageIR total mismatch on page %s" % page.get("id"))
        refs = {str(item.get("ref")) for item in page.get("components") or []}
        if refs != set(page.get("poses") or {}):
            problems.append("PageIR components/poses mismatch on page %s"
                            % page.get("id"))
        if page.get("wires") or page.get("labels") or page.get("net_labels"):
            problems.append("place-stage PageIR must keep wires/labels empty")
    return problems


# ---------------------------------------------------------------------------
# 复杂黄金图（42 spec 中所有含网表的图）
# ---------------------------------------------------------------------------
def run_golden_cases(symbols: dict[str, Any],
                     reports: list[dict[str, Any]]) -> dict[str, int]:
    """42 黄金 spec → frontend.elaborate → place，统计 0 重叠/0 越界。"""
    try:
        cases_dir = os.path.join(ROOT, "test", "cases")
        if cases_dir not in sys.path:
            sys.path.insert(0, cases_dir)
        import schematic_specs  # noqa: E402
        from schc import frontend  # noqa: E402
    except Exception as exc:  # noqa: BLE001
        reports.append({"case": "golden", "ok": False,
                        "problems": ["golden corpus unavailable: %s: %s"
                                     % (type(exc).__name__, exc)]})
        return {"total": 0, "passed": 0, "failed": 1, "overlaps": 0,
                "out_of_bounds": 0, "page_overflow": 0}
    total = passed = failed = 0
    overlaps = out_of_bounds = page_overflow = 0
    for name in sorted(schematic_specs.GOLDEN):
        spec = dict(schematic_specs.GOLDEN[name])
        netlist = spec.get("netlist")
        if not isinstance(netlist, list) or not netlist:
            continue
        total += 1
        try:
            design = frontend.elaborate(spec)
            placement = solve(design, symbols, None)
            report = validate_layout(design, placement, symbols)
            problems = list(report.get("problems") or [])
            problems.extend(validate_page_independence(design, placement,
                                                       symbols))
            diagnostics = placement.get("diagnostics") or {}
            overlap_count = len(diagnostics.get("overlaps") or [])
            out_count = len(diagnostics.get("out_of_bounds") or [])
            overflow_count = len(diagnostics.get("page_overflow") or [])
            overlaps += overlap_count
            out_of_bounds += out_count
            page_overflow += overflow_count
            if overlap_count:
                problems.append("%d overlap(s)" % overlap_count)
            if out_count:
                problems.append("%d out-of-bounds" % out_count)
            if overflow_count:
                problems.append("%d page overflow(s)" % overflow_count)
            if problems:
                failed += 1
                reports.append({"case": "golden_" + name, "ok": False,
                                "problems": problems[:8]})
            else:
                passed += 1
        except Exception as exc:  # noqa: BLE001
            failed += 1
            reports.append({"case": "golden_" + name, "ok": False,
                            "problems": ["exception: %s: %s"
                                         % (type(exc).__name__, exc)]})
    return {"total": total, "passed": passed, "failed": failed,
            "overlaps": overlaps, "out_of_bounds": out_of_bounds,
            "page_overflow": page_overflow}


# ---------------------------------------------------------------------------
# 确定性 / 只读 / 纯 Python
# ---------------------------------------------------------------------------
def _jsonable(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)


def check_determinism(design: Design, symbols: dict[str, Any],
                      config: dict[str, Any] | None = None) -> list[str]:
    first = solve(design, symbols, config)
    second = solve(design, symbols, config)
    problems = []
    if _jsonable(first) != _jsonable(second):
        problems.append("solve() is not deterministic")
    return problems


def check_readonly(design: Design, symbols: dict[str, Any],
                   config: dict[str, Any] | None = None) -> list[str]:
    before = _jsonable(design.as_dict())
    solve(design, symbols, config)
    after = _jsonable(design.as_dict())
    return [] if before == after else ["solve() mutated DesignIR"]


def check_pure_python() -> list[str]:
    """静态扫描 place 包：只允许标准库与 schc 相对导入。"""
    allowed = set(sys.stdlib_module_names) | {"schc", "__future__"}
    problems: list[str] = []
    directory = os.path.join(SCRIPTS, "schc", "place")
    for name in sorted(os.listdir(directory)):
        if not name.endswith(".py"):
            continue
        path = os.path.join(directory, name)
        with open(path, "r", encoding="utf-8") as handle:
            tree = ast.parse(handle.read(), filename=path)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root = alias.name.split(".")[0]
                    if root not in allowed:
                        problems.append("%s imports %r" % (name, alias.name))
            elif isinstance(node, ast.ImportFrom):
                if node.level and node.level > 0:
                    continue
                root = (node.module or "").split(".")[0]
                if root not in allowed:
                    problems.append("%s imports %r" % (name, node.module))
    return problems


# ---------------------------------------------------------------------------
# 随机压力（确定性种子）
# ---------------------------------------------------------------------------
def random_circuit(rng: random.Random, tag: str) -> Design:
    comps: list[Component] = []
    nets: list[Net] = []
    ports: list[Port] = []
    index = 0
    n_blocks = rng.randint(1, 5)
    for block in range(n_blocks):
        kind = rng.choice(["ladder", "parallel", "gate", "rc"])
        prefix = "%s%d" % (tag, block)
        if kind == "ladder":
            count = rng.randint(2, 5)
            nets.extend([net("%s_TOP" % prefix, rng.choice(["power", "analog"]),
                             []), net("%s_BOT" % prefix, "ground", [])])
            previous = "%s_TOP" % prefix
            for i in range(count):
                ref = "%s_%d" % (prefix, i)
                comps.append(comp(ref, rng.choice(["R", "R", "C", "L"])))
                nets.append(net("%s_N%d" % (prefix, i), "analog",
                                ["%s.1" % ref]))
                # 串接：上一节点 → 本件脚 1；本件脚 2 → 下一节点
                for candidate in nets:
                    if candidate.name == previous and \
                            "%s.1" % ref not in [str(p) for p in candidate.pins]:
                        candidate.pins.append(PinRef.parse("%s.1" % ref))
                if i == count - 1:
                    for candidate in nets:
                        if candidate.name == "%s_BOT" % prefix:
                            candidate.pins.append(PinRef.parse("%s.2" % ref))
                else:
                    previous = "%s_N%d" % (prefix, i)
                    # 下一轮把脚 2 接到 previous
                    nets[[n.name for n in nets].index(previous)].pins.append(
                        PinRef.parse("%s.2" % ref))
            ports.append(port("%s_IN" % prefix, "in", "%s_TOP" % prefix))
        elif kind == "parallel":
            count = rng.randint(2, 4)
            nets.extend([net("%s_TOP" % prefix, "power", []),
                         net("%s_BOT" % prefix, "ground", [])])
            for i in range(count):
                ref = "%s_%d" % (prefix, i)
                comps.append(comp(ref, rng.choice(["R", "C"])))
                for candidate in nets:
                    if candidate.name == "%s_TOP" % prefix:
                        candidate.pins.append(PinRef.parse("%s.1" % ref))
                    if candidate.name == "%s_BOT" % prefix:
                        candidate.pins.append(PinRef.parse("%s.2" % ref))
        elif kind == "gate":
            count = rng.randint(2, 4)
            gate_kind = rng.choice(["NOT", "BUFFER"])
            previous = "%s_IN" % prefix
            nets.append(net(previous, "digital", []))
            for i in range(count):
                ref = "%s_G%d" % (prefix, i)
                comps.append(comp(ref, gate_kind))
                nets.append(net("%s_N%d" % (prefix, i), "digital",
                                ["%s.out" % ref]))
                for candidate in nets:
                    if candidate.name == previous:
                        candidate.pins.append(PinRef.parse("%s.in" % ref))
                previous = "%s_N%d" % (prefix, i)
            ports.append(port("%s_IN" % prefix, "in", "%s_IN" % prefix))
            ports.append(port("%s_OUT" % prefix, "out", previous))
        else:
            ref = "%s_R" % prefix
            refc = "%s_C" % prefix
            comps.extend([comp(ref, "R"), comp(refc, "C")])
            nets.extend([net("%s_IN" % prefix, "analog", ["%s.1" % ref]),
                         net("%s_OUT" % prefix, "analog",
                             ["%s.2" % ref, "%s.1" % refc]),
                         net("%s_GND" % prefix, "ground", ["%s.2" % refc])])
            ports.append(port("%s_IN" % prefix, "in", "%s_IN" % prefix))
            ports.append(port("%s_OUT" % prefix, "out", "%s_OUT" % prefix))
    sheet = Sheet(id="main", components=comps, nets=nets, ports=ports)
    return make_design([sheet])


def random_netlist(rng: random.Random, trial: int,
                   symbols: dict[str, Any]) -> Design:
    """从符号库随机取件、随机分网的语料（覆盖全部 kind 与引脚数组合）。"""
    kinds = sorted(symbols) if symbols else ["R", "C", "Q_npn", "NOT", "U", "IC"]
    sheets: list[Sheet] = []
    ref_index = 0
    for s in range(rng.randint(1, 2)):
        comps: list[Component] = []
        pins: list[tuple[str, str]] = []
        for _ in range(rng.randint(1, 12)):
            kind = rng.choice(kinds)
            ref = "F%d_%d" % (trial, ref_index)
            ref_index += 1
            comps.append(comp(ref, kind))
            spec = symbols.get(kind)
            names = ([str(p.get("name")) for p in getattr(spec, "pins", None) or []]
                     if spec is not None else ["1", "2"])
            for name in names or ["1"]:
                pins.append((ref, name))
        rng.shuffle(pins)
        nets: list[Net] = []
        index = 0
        net_index = 0
        while index < len(pins):
            size = rng.randint(1, 4)
            chunk = pins[index:index + size]
            index += size
            nets.append(net("F%d_%d_%d" % (trial, s, net_index),
                            rng.choice(["analog", "analog", "digital",
                                        "power", "ground", "nc"]),
                            ["%s.%s" % pin for pin in chunk]))
            net_index += 1
        ports = [port("FP%d_%d" % (s, j), rng.choice(["in", "out", "passive"]),
                      nets[j].name)
                 for j in range(min(3, len(nets)))]
        sheets.append(Sheet(id="S%d" % s, components=comps, nets=nets,
                            ports=ports))
    return make_design(sheets)


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------
def run_case(name: str, design: Design, symbols: dict[str, Any],
             stress: bool = False, config: dict[str, Any] | None = None,
             quick: bool = False) -> dict[str, Any]:
    placement = solve(design, symbols, config)
    report = validate_layout(design, placement, symbols, config)
    report["case"] = name
    report["blocks"] = [{"kind": b["kind"], "refs": b["refs"]}
                        for b in placement["blocks"]]
    report["cost"] = placement["cost"]
    report["sheet_sizes"] = placement["sheet_sizes"]
    report["pages"] = [{"id": p["id"], "refs": len(p["refs"]),
                        "w": p["w"], "h": p["h"],
                        "overflow": p["overflow"]}
                       for p in placement["pages"]]
    report["diagnostics"] = {
        "overlaps": placement["diagnostics"]["overlaps"],
        "out_of_bounds": placement["diagnostics"]["out_of_bounds"],
        "page_overflow": placement["diagnostics"]["page_overflow"],
        "warnings": placement["diagnostics"]["warnings"][:6],
        "constraint_violations": placement["diagnostics"].get(
            "constraint_violations", []),
    }
    constraint_problems = check_constraint_effects(design, placement, symbols,
                                                   config)
    if constraint_problems:
        report["problems"].extend(constraint_problems)
        report["ok"] = False
    page_problems = validate_page_independence(design, placement, symbols,
                                               config)
    if page_problems:
        report["problems"].extend(page_problems)
        report["ok"] = False
    if not quick and len(placement["pages"]) > 1:
        page_ir_problems = validate_solve_pages(design, symbols)
        if page_ir_problems:
            report["problems"].extend(page_ir_problems)
            report["ok"] = False
    if not report["ok"]:
        return report
    # 结构一致性：每个块恰好覆盖一次、rank 单调
    covered: list[str] = [ref for block in placement["blocks"]
                          for ref in block["refs"]]
    all_refs = [comp.ref for sheet in design.sheets for comp in sheet.components]
    if sorted(covered) != sorted(all_refs):
        report["problems"].append("blocks do not partition components")
        report["ok"] = False
    for page in placement["pages"]:
        for ref in page["refs"]:
            if placement["page_of"].get(ref) != page["id"]:
                report["problems"].append("page_of mismatch for %s" % ref)
                report["ok"] = False
    if quick:
        return report
    report["determinism_problems"] = check_determinism(design, symbols, config)
    report["readonly_problems"] = check_readonly(design, symbols, config)
    if report["determinism_problems"] or report["readonly_problems"]:
        report["ok"] = False
    return report


def main(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(description="place engine probe")
    parser.add_argument("--json", default="")
    parser.add_argument("--symbols", default="auto",
                        help="auto | none | <dir>")
    parser.add_argument("--skip-golden", action="store_true",
                        help="跳过 42 黄金图回归")
    parser.add_argument("--stress", type=int, default=0)
    parser.add_argument("--fuzz", type=int, default=0)
    parser.add_argument("--corpus", default="",
                        help="目录：frontend.elaborate 后跑布局（如 test/corpus/synthetic）")
    args = parser.parse_args(list(argv))

    symbols, source = load_symbols(args.symbols)
    reports = []
    failures = 0
    print("place probe - symbols: %s" % source)
    print("=" * 78)
    for name, builder in CASES:
        design = builder()
        try:
            report = run_case(name, design, symbols)
        except Exception as exc:  # 用例崩溃也要有报告
            import traceback
            report = {"case": name, "ok": False,
                      "problems": ["exception: %s: %s" % (type(exc).__name__, exc)],
                      "traceback": traceback.format_exc()}
        reports.append(report)
        status = "PASS" if report.get("ok") else "FAIL"
        if not report.get("ok"):
            failures += 1
        print("%-18s %s  refs=%-3s pages=%-2s blocks=%-2s "
              "wl=%-8s cross=%-3s size=%s"
              % (name, status, report.get("ref_count", "?"),
                 report.get("page_count", "?"), len(report.get("blocks", [])),
                 (report.get("cost") or {}).get("wirelength", "?"),
                 (report.get("cost") or {}).get("crossings", "?"),
                 _sizes(report.get("sheet_sizes"))))
        for problem in (report.get("problems") or [])[:8]:
            print("    - %s" % problem)

    print("-" * 78)
    print("v3 place constraints:")
    constraint_reports = run_constraint_cases(symbols)
    for report in constraint_reports:
        status = "PASS" if report.get("ok") else "FAIL"
        if not report.get("ok"):
            failures += 1
        print("%-24s %s%s" % (report.get("case"), status,
                              "" if report.get("ok") else
                              "  " + str((report.get("problems") or ["?"])[0])))
        for problem in (report.get("problems") or [])[1:6]:
            print("    - %s" % problem)
    reports.extend(constraint_reports)

    anneal_problems = check_anneal_improvement(circuit_rc_parallel_bank(),
                                               symbols)
    print("anneal non-regression: %s"
          % ("PASS" if not anneal_problems else "FAIL"))
    for problem in anneal_problems:
        print("    - %s" % problem)
    failures += 1 if anneal_problems else 0
    reports.append({"case": "anneal_non_regression",
                    "ok": not anneal_problems,
                    "problems": anneal_problems})

    golden: dict[str, int] | None = None
    if not args.skip_golden:
        print("-" * 78)
        golden = run_golden_cases(symbols, reports)
        print("golden: %d/%d passed  overlaps=%d out_of_bounds=%d "
              "page_overflow=%d"
              % (golden["passed"], golden["total"], golden["overlaps"],
                 golden["out_of_bounds"], golden["page_overflow"]))
        failures += golden["failed"]

    pure_problems = check_pure_python()
    print("-" * 78)
    print("pure-python check: %s" % ("PASS" if not pure_problems else "FAIL"))
    for problem in pure_problems[:10]:
        print("    - %s" % problem)
    failures += 1 if pure_problems else 0

    if args.corpus:
        print("-" * 78)
        corpus_files = sorted(glob.glob(os.path.join(args.corpus, "*.json")))
        corpus_fail = 0
        try:
            from schc import frontend  # 前端由队友模块提供；缺失时只跳过
        except Exception as exc:
            print("corpus skipped: frontend unavailable (%s)" % type(exc).__name__)
            corpus_files = []
        for path in corpus_files:
            case_name = "corpus_" + os.path.splitext(os.path.basename(path))[0]
            try:
                with open(path, "r", encoding="utf-8") as handle:
                    spec = json.load(handle)
                design = frontend.elaborate(dict(spec))
                report = run_case(case_name, design, symbols)
            except Exception as exc:
                import traceback
                report = {"case": case_name, "ok": False,
                          "problems": ["exception: %s: %s"
                                       % (type(exc).__name__, exc)],
                          "traceback": traceback.format_exc()}
            if not report.get("ok"):
                corpus_fail += 1
                failures += 1
                print("%s FAIL: %s" % (case_name,
                                       (report.get("problems") or ["?"])[0]))
                for problem in (report.get("problems") or [])[:5]:
                    print("    - %s" % problem)
            reports.append(report)
        if corpus_files:
            print("corpus: %d/%d passed" % (len(corpus_files) - corpus_fail,
                                            len(corpus_files)))

    for kind, count, label in (("stress", args.stress, "stress"),
                               ("fuzz", args.fuzz, "fuzz")):
        if not count:
            continue
        print("-" * 78)
        rng = random.Random(2026_12_03)
        failed = 0
        parts = 0
        for index in range(count):
            if kind == "stress":
                design = random_circuit(rng, "S%d_" % index)
                case_name = "stress_%d" % index
            else:
                design = random_netlist(rng, index, symbols)
                case_name = "fuzz_%d" % index
            parts += sum(len(sheet.components) for sheet in design.sheets)
            try:
                report = run_case(case_name, design, symbols)
            except Exception as exc:
                import traceback
                report = {"case": case_name, "ok": False,
                          "problems": ["exception: %s: %s"
                                       % (type(exc).__name__, exc)],
                          "traceback": traceback.format_exc()}
            if not report.get("ok"):
                failed += 1
                failures += 1
                print("%s FAIL: %s" % (case_name,
                                       (report.get("problems") or ["?"])[0]))
                for problem in (report.get("problems") or [])[:5]:
                    print("    - %s" % problem)
            reports.append(report)
        print("%s: %d/%d passed (%d parts)"
              % (label, count - failed, count, parts))

    report_doc = {
        "ok": failures == 0,
        "place_version": 3,
        "symbols_source": source,
        "symbols_kinds": len(symbols),
        "pure_python": not pure_problems,
        "golden": golden,
        "cases": reports,
    }
    if args.json:
        with open(args.json, "w", encoding="utf-8") as handle:
            json.dump(report_doc, handle, ensure_ascii=False, indent=2,
                      default=str)
        print("report written to %s" % args.json)
    print("=" * 78)
    print("RESULT: %s (%d case(s) failed)" % (
        "PASS" if failures == 0 else "FAIL", failures))
    return 0 if failures == 0 else 1


def _sizes(sheet_sizes: dict[str, Any] | None) -> str:
    if not sheet_sizes:
        return "-"
    return ",".join("%s:%.1fx%.1f" % (key, box["w"], box["h"])
                    for key, box in sorted(sheet_sizes.items()))[:60]


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))