#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""schc route probe — 正交布线器验收探针。

两种用法：

1. 内置语料自检（默认 ``--selftest``）::

       python tools/schc_route_probe.py

   覆盖：二端/三端器件、多端子 net、级联电阻阵列、差分对、bus。
   每条用例都跑 ``route.solve`` + ``route.validate_routed``，验收
   **布通率 100%、无悬空、无穿体、junction 正确、全正交**。

2. 外部工程::

       python tools/schc_route_probe.py --design d.json --placement p.json \
           --symbols symbols --out routed.json

退出码：0 全绿；1 有失败；2 输入/参数错误。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any, Mapping, Sequence

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

from schc import ir  # noqa: E402
from schc.route import RouteConfig, solve, validate_routed  # noqa: E402
from schc.symbols.spec import load_library  # noqa: E402


# ---------------------------------------------------------------------------
# 内置符号（仅探针自检用；正式符号库在 symbols/*.json，由符号编译器生成）
# ---------------------------------------------------------------------------
BUILTIN_SYMBOLS: dict[str, dict[str, Any]] = {
    "R": {
        "kind": "R", "class": "passive",
        "pins": [{"name": "1", "at": [-0.8, 0.0], "dir": "left"},
                 {"name": "2", "at": [0.8, 0.0], "dir": "right"}],
        "body": [{"op": "line", "pts": [[-0.8, 0.0], [-0.5, 0.0]]},
                 {"op": "rect", "rect": [-0.5, -0.25, 0.5, 0.25]},
                 {"op": "line", "pts": [[0.5, 0.0], [0.8, 0.0]]}],
        "bbox": [-0.8, -0.3, 0.8, 0.3],
    },
    "C": {
        "kind": "C", "class": "passive",
        "pins": [{"name": "1", "at": [-0.8, 0.0], "dir": "left"},
                 {"name": "2", "at": [0.8, 0.0], "dir": "right"}],
        "body": [{"op": "line", "pts": [[-0.8, 0.0], [-0.15, 0.0]]},
                 {"op": "line", "pts": [[-0.15, -0.3], [-0.15, 0.3]]},
                 {"op": "line", "pts": [[0.15, -0.3], [0.15, 0.3]]},
                 {"op": "line", "pts": [[0.15, 0.0], [0.8, 0.0]]}],
        "bbox": [-0.8, -0.3, 0.8, 0.3],
    },
    "V": {
        "kind": "V", "class": "source",
        "pins": [{"name": "1", "at": [0.0, 0.8], "dir": "up"},
                 {"name": "2", "at": [0.0, -0.8], "dir": "down"}],
        "body": [{"op": "line", "pts": [[0.0, 0.8], [0.0, 0.45]]},
                 {"op": "circle", "c": [0.0, 0.0], "r": 0.45},
                 {"op": "line", "pts": [[0.0, -0.45], [0.0, -0.8]]}],
        "bbox": [-0.45, -0.8, 0.45, 0.8],
    },
    "GND": {
        "kind": "GND", "class": "power",
        "pins": [{"name": "1", "at": [0.0, 0.5], "dir": "up"}],
        "body": [{"op": "line", "pts": [[0.0, 0.5], [0.0, 0.0]]},
                 {"op": "line", "pts": [[-0.3, 0.0], [0.3, 0.0]]},
                 {"op": "line", "pts": [[-0.18, -0.15], [0.18, -0.15]]},
                 {"op": "line", "pts": [[-0.08, -0.3], [0.08, -0.3]]}],
        "bbox": [-0.3, -0.3, 0.3, 0.5],
    },
    "Q": {
        "kind": "Q", "class": "transistor",
        "pins": [{"name": "B", "at": [-0.6, 0.0], "dir": "left"},
                 {"name": "C", "at": [0.2, 0.55], "dir": "up"},
                 {"name": "E", "at": [0.2, -0.55], "dir": "down"}],
        "body": [{"op": "line", "pts": [[-0.6, 0.0], [-0.2, 0.0]]},
                 {"op": "line", "pts": [[-0.2, -0.2], [-0.2, 0.2]]},
                 {"op": "line", "pts": [[-0.2, 0.12], [0.02, 0.3], [0.2, 0.55]]},
                 {"op": "line", "pts": [[-0.2, -0.12], [0.02, -0.3], [0.2, -0.55]]},
                 {"op": "circle", "c": [0.1, 0.0], "r": 0.3}],
        "bbox": [-0.6, -0.55, 0.5, 0.55],
    },
}


# ---------------------------------------------------------------------------
# 设计构造辅助
# ---------------------------------------------------------------------------
def _comp(ref: str, kind: str, x: float, y: float, rot: int = 0,
          mirror: int = 0) -> ir.Component:
    return ir.Component(ref=ref, kind=kind,
                        pose=ir.Pose(x=x, y=y, rot=rot, mirror=mirror))


def _net(name: str, pins: Sequence[str], klass: str = "analog",
         constraints: Mapping[str, Any] | None = None) -> ir.Net:
    return ir.Net(name=name, pins=[ir.PinRef.parse(p) for p in pins],
                  klass=klass, constraints=dict(constraints or {}))


def _design(components: Sequence[ir.Component], nets: Sequence[ir.Net],
            constraints: Sequence[Mapping[str, Any]] | None = None) -> ir.Design:
    return ir.Design(sheets=[ir.Sheet(id="main", components=list(components),
                                     nets=list(nets),
                                     constraints=[dict(item) for item in
                                                  (constraints or [])])],
                     styles={"theme": "exam", "grid": 0.5})


def _placement_from_design(design: ir.Design, width: float = 16.0,
                           height: float = 12.0) -> dict[str, Any]:
    poses = {component.ref: component.pose.as_dict()
             for component in design.sheets[0].components}
    return {"poses": poses, "sheet_sizes": {"main": {"w": width, "h": height}},
            "cost": {"wirelength": 0.0, "crossings": 0, "area": width * height}}


def _page_placement(pages: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    return {"pages": [dict(page) for page in pages], "poses": {},
            "sheet_sizes": {str(page["id"]): {"w": page["w"], "h": page["h"]}
                            for page in pages},
            "cost": {"wirelength": 0.0, "crossings": 0, "area": 0.0}}


# ---------------------------------------------------------------------------
# 内置用例
# ---------------------------------------------------------------------------
def case_divider() -> tuple[ir.Design, dict[str, Any]]:
    components = [
        _comp("V1", "V", 1.5, 4.5),
        _comp("R1", "R", 4.5, 6.0),
        _comp("R2", "R", 4.5, 3.0, rot=90),
        _comp("C1", "C", 7.5, 2.0),
        _comp("GND1", "GND", 1.5, 2.0),
    ]
    nets = [
        _net("VIN", ["V1.1", "R1.1"], klass="power"),
        _net("MID", ["R1.2", "R2.2", "C1.1"]),
        _net("GND", ["V1.2", "R2.1", "C1.2", "GND1.1"], klass="ground"),
    ]
    design = _design(components, nets)
    return design, _placement_from_design(design)


def case_ladder() -> tuple[ir.Design, dict[str, Any]]:
    components = [
        _comp("R1", "R", 2.0, 8.0),
        _comp("R2", "R", 2.0, 6.0, rot=90),
        _comp("R3", "R", 5.0, 8.0),
        _comp("R4", "R", 5.0, 6.0, rot=90),
        _comp("R5", "R", 8.0, 8.0),
        _comp("R6", "R", 8.0, 6.0, rot=90),
    ]
    nets = [
        _net("N1", ["R1.1", "R2.1"]),
        _net("N2", ["R1.2", "R3.1"]),
        _net("N3", ["R2.2", "R4.1"]),
        _net("N4", ["R3.2", "R4.2", "R5.1"]),
        _net("N5", ["R5.2", "R6.1"]),
        _net("N6", ["R6.2"]),
    ]
    design = _design(components, nets)
    return design, _placement_from_design(design)


def case_multiterm() -> tuple[ir.Design, dict[str, Any]]:
    components = [
        _comp("R1", "R", 2.0, 8.0),
        _comp("R2", "R", 6.0, 8.0),
        _comp("R3", "R", 2.0, 4.0),
        _comp("R4", "R", 6.0, 4.0),
        _comp("Q1", "Q", 4.0, 6.0),
    ]
    nets = [
        _net("STAR", ["R1.2", "R2.1", "R3.2", "R4.1", "Q1.B"]),
        _net("NC1", ["R1.1"], klass="nc"),
        _net("NC2", ["R2.2"], klass="nc"),
        _net("NC3", ["R3.1"], klass="nc"),
        _net("NC4", ["R4.2"], klass="nc"),
        _net("NC5", ["Q1.C"], klass="nc"),
        _net("NC6", ["Q1.E"], klass="nc"),
    ]
    design = _design(components, nets)
    return design, _placement_from_design(design)


def case_differential() -> tuple[ir.Design, dict[str, Any]]:
    components = [
        _comp("R1", "R", 2.0, 8.0),
        _comp("R2", "R", 2.0, 6.0),
        _comp("R3", "R", 6.0, 8.0),
        _comp("R4", "R", 6.0, 6.0),
    ]
    nets = [
        _net("USB_P", ["R1.1", "R3.1"], klass="differential",
             constraints={"pair": "USB"}),
        _net("USB_N", ["R2.1", "R4.1"], klass="differential",
             constraints={"pair": "USB"}),
        _net("MIDP", ["R1.2", "R3.2"]),
        _net("MIDN", ["R2.2", "R4.2"]),
    ]
    design = _design(components, nets)
    return design, _placement_from_design(design)


def case_bus() -> tuple[ir.Design, dict[str, Any]]:
    components = [
        _comp("R1", "R", 2.0, 8.0),
        _comp("R2", "R", 2.0, 7.5),
        _comp("R3", "R", 2.0, 7.0),
        _comp("R4", "R", 7.0, 8.0),
        _comp("R5", "R", 7.0, 7.5),
        _comp("R6", "R", 7.0, 7.0),
    ]
    nets = [
        _net("DATA[0]", ["R1.1", "R4.1"], klass="bus",
             constraints={"bus_group": "DATA"}),
        _net("DATA[1]", ["R2.1", "R5.1"], klass="bus",
             constraints={"bus_group": "DATA"}),
        _net("DATA[2]", ["R3.1", "R6.1"], klass="bus",
             constraints={"bus_group": "DATA"}),
    ]
    design = _design(components, nets)
    return design, _placement_from_design(design)


def case_diff_bundle() -> tuple[ir.Design, dict[str, Any]]:
    """真差分对：显式 spacing=0.5，两网引脚位移严格一致。"""
    components = [
        _comp("R1", "R", 2.0, 8.0),
        _comp("R2", "R", 2.0, 7.5),
        _comp("R3", "R", 6.0, 6.5),
        _comp("R4", "R", 6.0, 6.0),
    ]
    nets = [
        _net("USB_P", ["R1.2", "R3.1"], klass="differential"),
        _net("USB_N", ["R2.2", "R4.1"], klass="differential"),
    ]
    constraints = [{"type": "differential", "nets": ["USB_P", "USB_N"],
                    "spacing": 0.5}]
    design = _design(components, nets, constraints)
    return design, _placement_from_design(design, width=9.0, height=9.5)


def case_bus_bundle() -> tuple[ir.Design, dict[str, Any]]:
    """真总线：三网严格 0.5 间距、同弯折、等长。"""
    components = [
        _comp("R1", "R", 2.0, 8.0),
        _comp("R2", "R", 2.0, 7.5),
        _comp("R3", "R", 2.0, 7.0),
        _comp("R4", "R", 7.0, 6.5),
        _comp("R5", "R", 7.0, 6.0),
        _comp("R6", "R", 7.0, 5.5),
    ]
    nets = [
        _net("DATA[0]", ["R1.2", "R4.1"], klass="bus",
             constraints={"bus_group": "DATA"}),
        _net("DATA[1]", ["R2.2", "R5.1"], klass="bus",
             constraints={"bus_group": "DATA"}),
        _net("DATA[2]", ["R3.2", "R6.1"], klass="bus",
             constraints={"bus_group": "DATA"}),
    ]
    constraints = [{"type": "bus", "nets": ["DATA[0]", "DATA[1]", "DATA[2]"],
                    "spacing": 0.5}]
    design = _design(components, nets, constraints)
    return design, _placement_from_design(design, width=9.0, height=9.5)


def case_multipage() -> tuple[ir.Design, dict[str, Any]]:
    """两页独立坐标空间 + 跨页网端口（MID/GND 必须进 ports）。"""
    components = [
        _comp("V1", "V", 1.5, 4.5),
        _comp("R1", "R", 4.0, 5.5),
        _comp("R2", "R", 4.0, 3.0),
        _comp("GND1", "GND", 1.5, 1.5),
        _comp("R3", "R", 2.0, 3.0),
        _comp("RL", "R", 4.5, 1.5),
    ]
    nets = [
        _net("VIN", ["V1.1", "R1.1"], klass="power"),
        _net("MID", ["R1.2", "R2.1", "R3.1"]),
        _net("GND", ["V1.2", "R2.2", "GND1.1", "RL.2"], klass="ground"),
        _net("OUT", ["R3.2", "RL.1"]),
    ]
    design = _design(components, nets)
    pages = [
        {"id": "main:p1", "sheet": "main", "w": 8.0, "h": 7.0,
         "refs": ["V1", "R1", "R2", "GND1"],
         "poses": {"V1": {"x": 1.5, "y": 4.5, "rot": 0, "mirror": 0},
                   "R1": {"x": 4.0, "y": 5.5, "rot": 0, "mirror": 0},
                   "R2": {"x": 4.0, "y": 3.0, "rot": 90, "mirror": 0},
                   "GND1": {"x": 1.5, "y": 1.5, "rot": 0, "mirror": 0}}},
        {"id": "main:p2", "sheet": "main", "w": 6.0, "h": 5.0,
         "refs": ["R3", "RL"],
         "poses": {"R3": {"x": 2.0, "y": 3.0, "rot": 0, "mirror": 0},
                   "RL": {"x": 4.5, "y": 1.5, "rot": 90, "mirror": 0}}},
    ]
    return design, _page_placement(pages)


def case_dense() -> tuple[ir.Design, dict[str, Any]]:
    components = []
    nets = []
    for row in range(4):
        y = 8.0 - row * 2.0
        components.append(_comp("L%d" % (row + 1), "R", 2.0, y))
        components.append(_comp("M%d" % (row + 1), "R", 4.5, y))
        components.append(_comp("R%d" % (row + 1), "R", 7.0, y))
        nets.append(_net("A%d" % (row + 1),
                         ["L%d.2" % (row + 1), "M%d.1" % (row + 1)]))
        nets.append(_net("B%d" % (row + 1),
                         ["M%d.2" % (row + 1), "R%d.1" % (row + 1)]))
    nets.append(_net("VLEFT", ["L%d.1" % (row + 1) for row in range(4)],
                     klass="power"))
    nets.append(_net("VRIGHT", ["R%d.2" % (row + 1) for row in range(4)],
                     klass="ground"))
    design = _design(components, nets)
    return design, _placement_from_design(design, width=12.0, height=11.0)


BUILTIN_CASES = {
    "divider": case_divider,
    "ladder": case_ladder,
    "multiterm": case_multiterm,
    "differential": case_differential,
    "dense": case_dense,
    "diff_bundle": case_diff_bundle,
    "bus_bundle": case_bus_bundle,
    "multipage": case_multipage,
}


# ---------------------------------------------------------------------------
# 运行
# ---------------------------------------------------------------------------
def run_case(name: str, design: ir.Design, placement: Mapping[str, Any],
             symbols: Mapping[str, Any] | None = None,
             config: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Run one case through solve + validate; return a report dict."""
    symbol_source = symbols if symbols is not None else BUILTIN_SYMBOLS
    route_config = dict(config or {})
    route_config.setdefault("grid", 0.5)
    route_config.setdefault("margin", 1.0)
    routed = solve(design, placement, symbol_source, route_config)
    report = validate_routed(design, routed, symbol_source, route_config)
    report["case"] = name
    report["routed"] = routed
    return report


def _geometry_checks(name: str, report: Mapping[str, Any]) -> list[str]:
    """Case-specific geometry assertions (bundle spacing/equal length; pages)."""
    errors: list[str] = []
    routed = report["routed"]
    bundles = list(routed.get("bundles") or [])
    if name in ("diff_bundle", "bus_bundle"):
        kind = "differential" if name == "diff_bundle" else "bus"
        found = [item for item in bundles if item.get("kind") == kind]
        if not found:
            errors.append("bundle geometry: no %s bundle report" % kind)
        for bundle in found:
            if not bundle.get("ok"):
                errors.append("bundle %s not ok: %r" % (bundle.get("name"), bundle))
            skew = float(bundle.get("length_skew", 1.0))
            if kind == "differential" and skew > 0.05:
                errors.append("bundle %s length skew %.3f > 0.05"
                              % (bundle.get("name"), skew))
            if not bundle.get("spacing_consistent", False):
                errors.append("bundle %s spacing not consistent"
                              % (bundle.get("name"),))
            spacing = bundle.get("measured_spacing")
            if spacing is None or abs(float(spacing) - 0.5) > 0.05:
                errors.append("bundle %s measured spacing %r != 0.5"
                              % (bundle.get("name"), spacing))
            if float(bundle.get("parallel_ratio", 0.0)) < 0.6:
                errors.append("bundle %s parallel ratio %.3f < 0.60"
                              % (bundle.get("name"),
                                 float(bundle.get("parallel_ratio", 0.0))))
    if name == "multipage":
        pages = list(routed.get("pages") or [])
        if len(pages) != 2:
            errors.append("multipage: expected 2 pages, got %d" % len(pages))
        port_nets = set()
        for page in pages:
            pid = page.get("id")
            for port in page.get("ports") or []:
                port_nets.add(str(port.get("net") or ""))
            for wire in page.get("wires") or []:
                for point in wire.get("points") or []:
                    x, y = float(point[0]), float(point[1])
                    if not (-1e-6 <= x <= float(page["w"]) + 1e-6
                            and -1e-6 <= y <= float(page["h"]) + 1e-6):
                        errors.append(
                            "multipage: wire %r point (%.3f,%.3f) outside page %r"
                            % (wire.get("net"), x, y, pid))
        for expected in ("MID", "GND"):
            if expected not in port_nets:
                errors.append("multipage: cross-page net %r missing PagePort"
                              % expected)
    return errors


def _print_case(report: Mapping[str, Any], verbose: bool = False) -> None:
    stats = report["stats"]
    status = "PASS" if report["ok"] else "FAIL"
    extra = ""
    bundles = report["routed"].get("bundles") or []
    if bundles:
        extra = " bundles=" + ",".join(
            "%s:%s" % (item.get("name"), "ok" if item.get("ok") else "BAD")
            for item in bundles)
    print("[%s] %-12s routability=%5.1f%% wires=%d junctions=%d "
          "dangling=%d body_hits=%d crossings=%d opens=%d pages=%d%s"
          % (status, report["case"], 100.0 * report["routability"],
             stats["wires"], stats["junctions"], stats["dangling"],
             stats["body_hits"], stats["crossings"], stats["opens"],
             len(report["routed"].get("pages") or []), extra))
    if not report["ok"] or verbose:
        for error in report["errors"][:40]:
            print("    - %s" % error)
        if len(report["errors"]) > 40:
            print("    ... %d more" % (len(report["errors"]) - 40))


def run_selftest(verbose: bool = False) -> int:
    failures = 0
    for name, factory in BUILTIN_CASES.items():
        try:
            design, placement = factory()
            report = run_case(name, design, placement)
        except Exception as exc:  # noqa: BLE001 - probe reports, does not crash
            print("[FAIL] %-12s exception: %s: %s"
                  % (name, type(exc).__name__, exc))
            if verbose:
                import traceback
                traceback.print_exc()
            failures += 1
            continue
        _print_case(report, verbose=verbose)
        geometry_errors = _geometry_checks(name, report)
        for error in geometry_errors[:20]:
            print("    - %s" % error)
        if not report["ok"] or geometry_errors:
            failures += 1
    print("selftest: %d case(s), %d failure(s)" % (len(BUILTIN_CASES), failures))
    return 0 if failures == 0 else 1


def _load_json(path: str) -> Any:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="schc orthogonal route probe")
    parser.add_argument("--selftest", action="store_true",
                        help="run the built-in fixture suite (default)")
    parser.add_argument("--design", help="DesignIR JSON path")
    parser.add_argument("--placement", help="Placement JSON path")
    parser.add_argument("--symbols", help="symbol library directory (.json files)")
    parser.add_argument("--out", help="write RoutedIR JSON to this path")
    parser.add_argument("--config", help="route config JSON path")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args(argv)

    if args.design:
        if not args.placement:
            parser.error("--design requires --placement")
        try:
            design_data = _load_json(args.design)
            placement = _load_json(args.placement)
            symbols = load_library(args.symbols) if args.symbols else BUILTIN_SYMBOLS
            config = _load_json(args.config) if args.config else None
        except (OSError, ValueError) as exc:
            print("input error: %s" % exc, file=sys.stderr)
            return 2
        try:
            report = run_case(os.path.basename(args.design), design_data,
                              placement, symbols, config)
        except Exception as exc:  # noqa: BLE001
            print("route error: %s: %s" % (type(exc).__name__, exc), file=sys.stderr)
            if args.verbose:
                import traceback
                traceback.print_exc()
            return 1
        _print_case(report, verbose=args.verbose)
        if args.out:
            with open(args.out, "w", encoding="utf-8") as handle:
                json.dump(report["routed"], handle, ensure_ascii=False, indent=2)
            print("wrote %s" % args.out)
        return 0 if report["ok"] else 1

    return run_selftest(verbose=args.verbose)


if __name__ == "__main__":
    raise SystemExit(main())
