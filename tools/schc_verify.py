#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""schc_verify.py — Schematic Compiler v2 验证门 CLI.

用法：
  python tools/schc_verify.py                       # 42+7 语料 → 每张出报告 + 汇总
  python tools/schc_verify.py --json out.json --out DIR
  python tools/schc_verify.py --stage placement     # 跑 place 后做 DRC
  python tools/schc_verify.py --stage routed        # 跑 place+route 后做 DRC
  python tools/schc_verify.py --stage labeled       # 全链（label 后测 readability）
  python tools/schc_verify.py --random 200          # 生成并校验 200 个合法 spec
  python tools/schc_verify.py --mutation            # ERC/DRC/readability 正反例 + mutation 自证
  python tools/schc_verify.py --golden              # 与 test/corpus/golden 基线逐字段比对
  python tools/schc_verify.py --update-golden       # 重建 golden 基线（评审后单独 commit）
  python tools/schc_verify.py --spec foo.json [--placement p.json --routed r.json --labeled l.json]
  python tools/schc_verify.py --selftest            # mutation + random 双重自证

退出码：0 = 全绿；1 = 有报告/比对失败；2 = 输入或环境错误。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import traceback
from typing import Any, Mapping

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
for _p in (os.path.join(ROOT, "scripts"), HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from schc import frontend, ir  # noqa: E402
from schc.symbols.spec import SymbolSpec, load_library  # noqa: E402
from schc.verify import (corpus, erc as verify_erc, golden, mutation,
                         random_specs, report)  # noqa: E402


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def _utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def _load_symbols(root: str, explicit: str | None = None, disabled: bool = False
                  ) -> dict[str, SymbolSpec]:
    if disabled:
        return {}
    directory = explicit or os.path.join(root, "symbols")
    if not os.path.isdir(directory):
        return {}
    return load_library(directory)


def _skip_report(reason: str, kind: str = "template") -> dict[str, Any]:
    """Report-shaped record for a non-electrical template spec."""
    return {
        "version": 2,
        "erc": {"errors": [], "warnings": [], "status": "skipped",
                "checked": {}, "rules": []},
        "drc": {"errors": [], "warnings": [], "status": "skipped",
                "checked": {}, "rules": []},
        "readability": {"score": 100, "label_overlap": 0, "label_on_wire": 0,
                        "crossings": 0, "wire_length": 0.0},
        "exam_score": None,
        "cost_breakdown": {"status": "not_applicable", "kind": kind,
                           "reason": reason},
    }


def _pipeline(spec: Mapping[str, Any], stage: str,
              symbols: Mapping[str, SymbolSpec]) -> tuple[ir.Design, Any, Any, Any]:
    """Run the requested compiler stage and return (design, placement, routed, labeled)."""
    design = frontend.elaborate(dict(spec))
    if spec.get("open_ports"):
        # DesignIR.styles is free-form; carry the declared open terminals so
        # ERC can apply the v1 open_ports exemption without importing frontend.
        design.styles["open_ports"] = True
    placement = routed = labeled = None
    if stage in ("placement", "routed", "labeled"):
        from schc.place import solve as solve_placement
        placement = solve_placement(design, symbols, {})
    if stage in ("routed", "labeled"):
        from schc.route import solve as solve_route
        routed = solve_route(design, placement, symbols, {})
    if stage == "labeled":
        from schc.label import solve as solve_labels
        labeled = solve_labels(design, routed, symbols, {})
    return design, placement, routed, labeled


def _verify_entry(entry: corpus.CorpusEntry, stage: str,
                  symbols: Mapping[str, SymbolSpec]) -> dict[str, Any]:
    if not entry.is_schematic:
        return _skip_report("spec has no netlist (waveform/struct/curve template)",
                            kind=entry.kind)
    design, placement, routed, labeled = _pipeline(entry.spec, stage, symbols)
    return report.build(design, routed=routed, labeled=labeled, symbols=symbols,
                        placement=placement)


def _summary_row(entry: corpus.CorpusEntry, rep: Mapping[str, Any]) -> dict[str, Any]:
    s = report.summary(rep)
    return {"id": entry.id, "source": entry.source, "kind": entry.kind,
            "components": (rep.get("erc", {}).get("checked") or {}).get("components"),
            **s}


# ---------------------------------------------------------------------------
# corpus run
# ---------------------------------------------------------------------------
def run_corpus(args: argparse.Namespace) -> int:
    symbols = _load_symbols(ROOT, args.symbols, args.no_symbols)
    entries = corpus.load_corpus(ROOT, args.corpus_dir)
    counts = corpus.counts(entries)
    print("schc verify — corpus: %d/%d loaded (%d golden + %d synthetic); "
          "%d electrical + %d template; symbols=%d"
          % (counts["total"], counts["total"], counts["golden"], counts["synthetic"],
             counts["schematic"], counts["template"], len(symbols)))
    rows: list[dict[str, Any]] = []
    failures = 0
    for entry in entries:
        try:
            rep = _verify_entry(entry, args.stage, symbols)
        except Exception as exc:  # noqa: BLE001 - report every load failure
            failures += 1
            print("[FAIL] %-5s %-8s load/report error: %s: %s"
                  % (entry.id, entry.kind, type(exc).__name__, exc))
            if args.verbose:
                traceback.print_exc()
            continue
        row = _summary_row(entry, rep)
        rows.append({"entry": entry, "report": rep, "row": row})
        print("[%-4s] %-5s %-8s ERC %de/%dw  DRC %-7s read %3s  exam %4s"
              % ("PASS" if not (rep["erc"]["errors"] or rep["drc"]["errors"]) else "FAIL",
                 entry.id, entry.kind, row["erc_errors"], row["erc_warnings"],
                 row["drc_status"], row["readability_score"], row["exam_score"]))
    electrical = [r for r in rows if r["entry"].is_schematic]
    bad = [r for r in electrical
           if r["report"]["erc"]["errors"] or r["report"]["drc"]["errors"]]
    print("\n== summary: loaded %d/%d, reports %d, electrical %d, "
          "error-bearing %d, template-skipped %d =="
          % (len(rows), len(entries), len(rows), len(electrical), len(bad),
             len(rows) - len(electrical)))
    if args.out:
        os.makedirs(args.out, exist_ok=True)
        for item in rows:
            path = os.path.join(args.out, "%s.report.json" % item["entry"].id)
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(item["report"], handle, ensure_ascii=False, indent=1)
        print("per-spec reports → %s" % args.out)
    if args.json:
        os.makedirs(os.path.dirname(os.path.abspath(args.json)), exist_ok=True)
        payload = {
            "corpus": counts, "stage": args.stage,
            "symbols": len(symbols),
            "rows": [{**item["row"], "report": item["report"]} for item in rows],
        }
        with open(args.json, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
        print("full report → %s" % args.json)
    return 0 if not failures and not bad else 1


# ---------------------------------------------------------------------------
# golden
# ---------------------------------------------------------------------------
def _golden_entries(args: argparse.Namespace, symbols: Mapping[str, SymbolSpec]
                    ) -> list[dict[str, Any]]:
    entries = corpus.load_corpus(ROOT, args.corpus_dir)
    out: list[dict[str, Any]] = []
    for entry in entries:
        if not entry.is_schematic:
            out.append(golden.entry_for(entry.id, entry.kind, None, spec=entry.spec))
            continue
        design, placement, routed, labeled = _pipeline(entry.spec, args.stage, symbols)
        rep = report.build(design, routed=routed, labeled=labeled,
                           symbols=symbols, placement=placement)
        out.append(golden.entry_for(entry.id, entry.kind, rep, design=design))
    return out


def run_golden(args: argparse.Namespace) -> int:
    symbols = _load_symbols(ROOT, args.symbols, args.no_symbols)
    path = args.golden_file or os.path.join(ROOT, "test", "corpus", "golden",
                                            "report_baseline.json")
    if args.update_golden:
        entries = _golden_entries(args, symbols)
        meta = {"stage": args.stage, "symbols": len(symbols),
                "generator": "tools/schc_verify.py --update-golden"}
        baseline = golden.build_baseline(entries, meta=meta)
        golden.save_baseline(path, baseline)
        print("golden baseline written: %s (%d entries, stage=%s, symbols=%d)"
              % (path, baseline["count"], args.stage, len(symbols)))
        return 0
    if not os.path.isfile(path):
        print("golden baseline missing: %s\nrun --update-golden first" % path)
        return 2
    baseline = golden.load_baseline(path)
    entries = _golden_entries(args, symbols)
    result = golden.compare(baseline, entries)
    if result["ok"]:
        print("golden compare: 0 diff — %d entries match (%s)"
              % (result["checked"], path))
        return 0
    print("golden compare: %d problem(s) across %d entries"
          % (len(result["problems"]), result["checked"]))
    for problem in result["problems"]:
        print("- %s [%s]" % (problem["id"], problem["kind"]))
        for line in problem["diffs"]:
            print("    %s" % line)
    return 1


# ---------------------------------------------------------------------------
# random corpus
# ---------------------------------------------------------------------------
def run_random(args: argparse.Namespace) -> int:
    specs = random_specs.generate(args.random, seed=args.seed)
    problems = random_specs.check(specs)
    symbols = _load_symbols(ROOT, args.symbols, args.no_symbols)
    # full pipeline load check: frontend + validate_design (+ ERC when symbols
    # are available, proving the generated corpus is electrically clean too).
    load_errors: list[str] = []
    for spec in specs:
        try:
            design = frontend.elaborate(dict(spec))
            if spec.get("open_ports"):
                design.styles["open_ports"] = True
            errors = ir.validate_design(design)
            for error in errors:
                load_errors.append("%s: %s" % (spec.get("id"), error))
            if symbols:
                for finding in verify_erc.run(design, symbols=symbols)["errors"]:
                    load_errors.append("%s: %s %s"
                                       % (spec.get("id"), finding["rule"],
                                          finding["message"]))
        except Exception as exc:  # noqa: BLE001
            load_errors.append("%s: %s: %s" % (spec.get("id"), type(exc).__name__, exc))
    valid = len(specs) - len({p.split(":")[0] for p in problems + load_errors})
    out_dir = args.random_out or os.path.join(ROOT, "test", "out", "schc-verify",
                                              "random-corpus")
    os.makedirs(out_dir, exist_ok=True)
    for spec in specs:
        path = os.path.join(out_dir, "%s.json" % spec["id"])
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(spec, handle, ensure_ascii=False, indent=1)
    all_problems = problems + load_errors
    bad_ids = {str(p).split(":", 1)[0] for p in all_problems}
    valid = len(specs) - len(bad_ids)
    print("random corpus: %d generated, %d legal, %d problem(s) → %s"
          % (len(specs), valid, len(all_problems), out_dir))
    for problem in all_problems[:20]:
        print("  [FAIL] %s" % problem)
    return 0 if not all_problems else 1


# ---------------------------------------------------------------------------
# mutation
# ---------------------------------------------------------------------------
def run_mutation(args: argparse.Namespace) -> int:
    result = mutation.run_dir(ROOT)
    fixtures = result["fixtures"]
    muts = result["mutations"]
    print("mutation fixtures: %d/%d passed" % (fixtures["passed"], fixtures["total"]))
    for row in fixtures["results"]:
        print("  [%s] %-32s %s" % ("PASS" if row["ok"] else "FAIL", row["id"],
                                   "; ".join(row["problems"]) or "as expected"))
    if muts["total"]:
        print("mutation self-proof: %d/%d killed (%.1f%%)"
              % (muts["killed"], muts["total"],
                 100.0 * muts["killed"] / max(1, muts["total"])))
        for row in muts["results"]:
            print("  [%s] %-32s %s" % ("KILL" if row["ok"] else "SURVIVE", row["id"],
                                       "; ".join(row["problems"]) or
                                       "expected %s" % row["expected"].get("rules")))
    return 0 if result["ok"] else 1


# ---------------------------------------------------------------------------
# single spec
# ---------------------------------------------------------------------------
def _read_json(path: str) -> Any:
    with open(path, "r", encoding="utf-8-sig") as handle:
        return json.load(handle)


def run_single(args: argparse.Namespace) -> int:
    symbols = _load_symbols(ROOT, args.symbols, args.no_symbols)
    spec = _read_json(args.spec)
    design = None
    placement = routed = labeled = None
    if args.stage != "design" and isinstance(spec, Mapping) and "netlist" in spec:
        design, placement, routed, labeled = _pipeline(spec, args.stage, symbols)
    if isinstance(spec, Mapping) and "sheets" in spec:
        design = spec
    elif design is None:
        design = frontend.elaborate(dict(spec))
        if isinstance(spec, Mapping) and spec.get("open_ports"):
            design.styles["open_ports"] = True
    if args.routed:
        routed = _read_json(args.routed)
    if args.labeled:
        labeled = _read_json(args.labeled)
    if args.placement:
        placement = _read_json(args.placement)
    rep = report.build(design, routed=routed, labeled=labeled,
                       symbols=symbols, placement=placement)
    print(json.dumps(rep, ensure_ascii=False, indent=2))
    ok = not rep["erc"]["errors"] and not rep["drc"]["errors"]
    return 0 if ok else 1


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Schematic Compiler v2 verification gate")
    parser.add_argument("--corpus-dir", default=None,
                        help="synthetic corpus directory override")
    parser.add_argument("--symbols", default=None,
                        help="v2 symbol library directory (default: <root>/symbols)")
    parser.add_argument("--no-symbols", action="store_true",
                        help="run ERC structural rules only (no etype checks)")
    parser.add_argument("--stage", default="design",
                        choices=("design", "placement", "routed", "labeled"))
    parser.add_argument("--out", default=None, help="write per-spec report JSON here")
    parser.add_argument("--json", default=None, help="write the full run report here")
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument("--random", type=int, default=0,
                        help="generate N random legal specs")
    parser.add_argument("--seed", type=int, default=20261203)
    parser.add_argument("--random-out", default=None)
    parser.add_argument("--mutation", action="store_true",
                        help="run ERC/DRC/readability fixtures + mutation self-proof")
    parser.add_argument("--golden", action="store_true",
                        help="compare against the golden report baseline")
    parser.add_argument("--update-golden", action="store_true",
                        help="rebuild the golden report baseline")
    parser.add_argument("--golden-file", default=None)
    parser.add_argument("--spec", default=None, help="verify one spec file")
    parser.add_argument("--placement", default=None)
    parser.add_argument("--routed", default=None)
    parser.add_argument("--labeled", default=None)
    parser.add_argument("--selftest", action="store_true",
                        help="mutation + random self-proof")
    return parser


def main(argv: list[str] | None = None) -> int:
    _utf8_stdio()
    args = build_parser().parse_args(argv)
    try:
        if args.selftest:
            mutation_code = run_mutation(args)
            random_code = run_random(argparse.Namespace(
                random=args.random or 200, seed=args.seed,
                random_out=args.random_out, symbols=args.symbols,
                no_symbols=args.no_symbols))
            return 0 if mutation_code == 0 and random_code == 0 else 1
        if args.mutation:
            return run_mutation(args)
        if args.golden or args.update_golden:
            return run_golden(args)
        if args.random:
            return run_random(args)
        if args.spec:
            return run_single(args)
        return run_corpus(args)
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001 - CLI always emits actionable text
        print("schc_verify error: %s: %s" % (type(exc).__name__, exc),
              file=sys.stderr)
        if getattr(args, "verbose", False):
            traceback.print_exc()
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
