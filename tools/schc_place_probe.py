#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Schematic Compiler v2 — 布局引擎探针（place probe）。

验收口径（t2）：
  * 分压 / RC / 差分对 / 电桥 / 反相器链 —— 五个电路都产出
    无重叠（bbox 两两不相交）、无越界（bbox 全在页内）的布局；
  * 纯 Python：place 包只 import 标准库与 schc 相对模块；
  * 确定性：同一输入两次求解结果完全一致；
  * 只读：求解前后 Design.as_dict() 不变。

用法：
    python tools/schc_place_probe.py                 # 跑全部用例（人读文本）
    python tools/schc_place_probe.py --json out.json # 同时落 JSON 报告
    python tools/schc_place_probe.py --symbols auto|none|DIR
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
from schc.ir import Component, Design, Net, PinRef, Port, Sheet, Pose  # noqa: E402
from schc.place import normalize_config, solve  # noqa: E402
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
# 确定性 / 只读 / 纯 Python
# ---------------------------------------------------------------------------
def _jsonable(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)


def check_determinism(design: Design, symbols: dict[str, Any]) -> list[str]:
    first = solve(design, symbols, None)
    second = solve(design, symbols, None)
    problems = []
    if _jsonable(first) != _jsonable(second):
        problems.append("solve() is not deterministic")
    return problems


def check_readonly(design: Design, symbols: dict[str, Any]) -> list[str]:
    before = _jsonable(design.as_dict())
    solve(design, symbols, None)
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
             stress: bool = False) -> dict[str, Any]:
    placement = solve(design, symbols, None)
    report = validate_layout(design, placement, symbols)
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
    }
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
    report["determinism_problems"] = check_determinism(design, symbols)
    report["readonly_problems"] = check_readonly(design, symbols)
    if report["determinism_problems"] or report["readonly_problems"]:
        report["ok"] = False
    return report


def main(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(description="place engine probe")
    parser.add_argument("--json", default="")
    parser.add_argument("--symbols", default="auto",
                        help="auto | none | <dir>")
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
        "symbols_source": source,
        "symbols_kinds": len(symbols),
        "pure_python": not pure_problems,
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