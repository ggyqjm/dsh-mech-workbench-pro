#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""``python -m schc.verify <gate>`` — v3 verification gates.

Subcommands (all accept ``--json PATH`` for a machine-readable artifact):

    page         page-aware DRC/ERC (PDRC-*/PERC-*) over the native corpus
    native       native golden gate: 42+7, 0 hard defects, 0 allowlist
    visual       PNG/SSIM visual regression (``--update`` refreshes baseline)
    determinism  TikZ/SVG/sidecar byte determinism (``--full`` for all)
    perf         50-component geometry <2s, corpus geometry <60s
    random       1000-spec deterministic random corpus gate
    all          native + visual + determinism + perf + random in one process

Exit codes: 0 all gates passed, 1 a gate failed, 2 usage/environment error.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from typing import Any, Callable, Iterable, Mapping

from . import corpus, exam_gate, native_golden, page_gate


def _say(message: str) -> None:
    print(message, flush=True)


def _write_json(path: str | None, payload: Mapping[str, Any]) -> None:
    if not path:
        return
    native_golden.write_json(payload, path)
    _say("json → %s" % path)


def _entries(root: str, only: Iterable[str] | None
             ) -> list[corpus.CorpusEntry]:
    entries = [entry for entry in corpus.load_corpus(root) if entry.is_schematic]
    wanted = set(str(x) for x in (only or ()))
    if wanted:
        entries = [entry for entry in entries if entry.id in wanted]
    return entries


def _symbols(root: str, explicit: str | None) -> dict[str, Any]:
    return native_golden._load_symbols(root, explicit=explicit)


# ---------------------------------------------------------------------------
# page gate
# ---------------------------------------------------------------------------
def cmd_page(args: argparse.Namespace) -> int:
    root = native_golden.repo_root()
    if getattr(args, "selftest", False):
        result = page_gate.selftest()
        _say("[%s] page gate selftest: expected %s, found %s%s"
             % ("PASS" if result["ok"] else "FAIL", result["expected"],
                result["found"], "" if result["ok"] else
                " — " + "; ".join(result["problems"])))
        exam = exam_gate.selftest()
        _say("[%s] exam gate selftest: expected %s, hard=%r%s"
             % ("PASS" if exam["ok"] else "FAIL", exam["expected"],
                exam["hard"], "" if exam["ok"] else
                " — " + "; ".join(exam["problems"])))
        if not result["ok"] or not exam["ok"]:
            return 1
    symbols = _symbols(root, args.symbols)
    rows: list[dict[str, Any]] = []
    for entry in _entries(root, args.only):
        row: dict[str, Any] = {"id": entry.id}
        try:
            compiled = native_golden.compile_native(entry.spec, symbols)
            result = page_gate.run(compiled["design"],
                                   placement=compiled["placement"],
                                   routed=compiled["routed"],
                                   labeled=compiled["labeled"],
                                   symbols=symbols, config={})
            row.update({
                "status": result["status"],
                "errors": len(result["errors"]),
                "warnings": len(result["warnings"]),
                "pages": len(result["pages"]),
                "page_map": result["page_map"],
                "rules": sorted({f["rule"] for f in result["errors"]}),
                "findings": [{"rule": f["rule"], "message": f["message"]}
                             for f in result["errors"] + result["warnings"]],
            })
        except Exception as exc:  # noqa: BLE001
            row.update({"status": "error",
                        "error": "%s: %s" % (type(exc).__name__, exc)})
        rows.append(row)
        mark = {"pass": "PASS", "partial": "WARN", "fail": "FAIL",
                "error": "ERR"}.get(str(row.get("status")), "?")
        _say("[%-4s] %-6s %d page(s) %d error(s) %d warning(s) %s"
             % (mark, entry.id, row.get("pages", 0), row.get("errors", 0),
                row.get("warnings", 0),
                "; ".join(row.get("rules") or []) or row.get("error", "")))
    bad = [row for row in rows if row.get("status") in ("fail", "error")]
    payload = {"ok": not bad, "checked": len(rows), "failed": len(bad),
               "rows": rows}
    _say("\npage gate: %s (%d figures, %d failed)"
         % ("PASS" if payload["ok"] else "FAIL", len(rows), len(bad)))
    _write_json(args.json, payload)
    return 0 if payload["ok"] else 1


# ---------------------------------------------------------------------------
# native golden
# ---------------------------------------------------------------------------
def cmd_native(args: argparse.Namespace) -> int:
    root = native_golden.repo_root()
    payload = native_golden.run(root=root, only=args.only, logger=_say)
    _say("\n" + native_golden.summary_text(payload))
    _write_json(args.json, payload)
    return 0 if payload.get("ok") else 1


# ---------------------------------------------------------------------------
# visual
# ---------------------------------------------------------------------------
def cmd_visual(args: argparse.Namespace) -> int:
    from . import visual

    payload = visual.run(root=native_golden.repo_root(), update=args.update,
                         only=args.only, width=args.width, logger=_say)
    _say("\n" + visual.summary_text(payload))
    _write_json(args.json, payload)
    return 0 if payload.get("ok") else 1


# ---------------------------------------------------------------------------
# determinism
# ---------------------------------------------------------------------------
def cmd_determinism(args: argparse.Namespace) -> int:
    from . import determinism

    payload = determinism.run(root=native_golden.repo_root(),
                              full=args.full, only=args.only, logger=_say)
    _say("\n" + determinism.summary_text(payload))
    _write_json(args.json, payload)
    return 0 if payload.get("ok") else 1


# ---------------------------------------------------------------------------
# perf
# ---------------------------------------------------------------------------
def cmd_perf(args: argparse.Namespace) -> int:
    from . import perf

    payload = perf.run(root=native_golden.repo_root(),
                       geometry_budget=args.component_budget,
                       corpus_budget=args.corpus_budget,
                       only=args.only, logger=_say)
    _say("\n" + perf.summary_text(payload))
    _write_json(args.json, payload)
    return 0 if payload.get("ok") else 1


# ---------------------------------------------------------------------------
# random 1000
# ---------------------------------------------------------------------------
def cmd_random(args: argparse.Namespace) -> int:
    from . import random1000

    payload = random1000.run(root=native_golden.repo_root(),
                             update_manifest=args.update_manifest,
                             materialize=args.materialize,
                             native_sample=args.native_sample,
                             seed=args.seed, count=args.count, logger=_say)
    _say("\n" + random1000.summary_text(payload))
    _write_json(args.json, payload)
    return 0 if payload.get("ok") else 1


# ---------------------------------------------------------------------------
# all
# ---------------------------------------------------------------------------
def cmd_all(args: argparse.Namespace) -> int:
    started = time.perf_counter()
    stages: list[tuple[str, Callable[[argparse.Namespace], int]]] = [
        ("native", cmd_native),
        ("visual", cmd_visual),
        ("determinism", cmd_determinism),
        ("perf", cmd_perf),
        ("random", cmd_random),
    ]
    failed: list[str] = []
    _say("=" * 78)
    _say("## page gate")
    _say("=" * 78)
    if cmd_page(args) != 0:
        failed.append("page")
    for name, func in stages:
        _say("\n" + "=" * 78)
        _say("## %s" % name)
        _say("=" * 78)
        if func(args) != 0:
            failed.append(name)
    _say("\n" + "=" * 78)
    _say("VERIFY ALL: %s (%.1fs)" % ("PASS" if not failed else "FAIL",
                                     time.perf_counter() - started))
    if failed:
        _say("failed gates: %s" % ", ".join(failed))
    return 0 if not failed else 1


def _add_common(sub: argparse.ArgumentParser) -> None:
    """Allow ``--json/--only`` after the subcommand without clobbering root."""
    sub.add_argument("--json", default=argparse.SUPPRESS,
                     help="write the gate payload here")
    sub.add_argument("--only", nargs="*", default=argparse.SUPPRESS,
                     help="restrict to these corpus ids")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m schc.verify",
                                     description="Schematic Compiler v3 verification gates")
    parser.add_argument("--json", default="", help="write the gate payload here")
    parser.add_argument("--only", nargs="*", default=None,
                        help="restrict to these corpus ids")
    sub = parser.add_subparsers(dest="gate")

    page = sub.add_parser("page", help="page-aware DRC/ERC")
    page.add_argument("--symbols", default="")
    page.add_argument("--selftest", action="store_true",
                      help="prove the gate is not vacuous on a known-bad 2-page case")
    _add_common(page)
    page.set_defaults(func=cmd_page)

    native = sub.add_parser("native", help="native golden gate (42+7, 0 allowlist)")
    _add_common(native)
    native.set_defaults(func=cmd_native)

    visual = sub.add_parser("visual", help="PNG/SSIM visual regression")
    visual.add_argument("--update", action="store_true",
                        help="refresh the PNG baseline (review before commit)")
    visual.add_argument("--width", type=int, default=320)
    _add_common(visual)
    visual.set_defaults(func=cmd_visual)

    det = sub.add_parser("determinism", help="byte determinism of TikZ/SVG/sidecar")
    det.add_argument("--full", action="store_true",
                     help="check every electrical corpus entry (slow)")
    _add_common(det)
    det.set_defaults(func=cmd_determinism)

    perf = sub.add_parser("perf", help="performance budgets")
    perf.add_argument("--component-budget", type=float, default=2.0)
    perf.add_argument("--corpus-budget", type=float, default=60.0)
    _add_common(perf)
    perf.set_defaults(func=cmd_perf)

    rand = sub.add_parser("random", help="1000-spec random corpus gate")
    rand.add_argument("--count", type=int, default=1000)
    rand.add_argument("--seed", type=int, default=20261203)
    rand.add_argument("--native-sample", type=int, default=25)
    rand.add_argument("--update-manifest", action="store_true")
    rand.add_argument("--materialize", default="")
    _add_common(rand)
    rand.set_defaults(func=cmd_random)

    all_gate = sub.add_parser("all", help="every gate in one process")
    all_gate.add_argument("--symbols", default="")
    all_gate.add_argument("--selftest", action="store_true")
    all_gate.add_argument("--update", action="store_true")
    all_gate.add_argument("--width", type=int, default=320)
    all_gate.add_argument("--full", action="store_true")
    all_gate.add_argument("--component-budget", type=float, default=2.0)
    all_gate.add_argument("--corpus-budget", type=float, default=60.0)
    all_gate.add_argument("--count", type=int, default=1000)
    all_gate.add_argument("--seed", type=int, default=20261203)
    all_gate.add_argument("--native-sample", type=int, default=25)
    all_gate.add_argument("--update-manifest", action="store_true")
    all_gate.add_argument("--materialize", default="")
    all_gate.set_defaults(func=cmd_all)
    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "gate", None):
        parser.print_help()
        return 2
    try:
        return int(args.func(args))
    except Exception as exc:  # noqa: BLE001 - environment error, not a gate fail
        import traceback
        traceback.print_exc()
        print("gate aborted: %s: %s" % (type(exc).__name__, exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())