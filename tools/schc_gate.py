#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Schematic Compiler v3 acceptance gate — one command, every gate.

v2 stages (kept): compileall, architecture, symbols, placement, routing,
rendering, verify mutation/golden/design/random, golden compatibility render.

v3 stages (this task): page-aware DRC/ERC, native golden gate (42+7, 0 hard
defects, 0 allowlist), PNG/SSIM visual regression, byte determinism, performance
budgets, 1000-spec random corpus.  Heavy stages (visual/determinism/perf/
random1000) are on by default; ``--fast`` skips them for the inner loop, while
keeping every gate that protects correctness.

Exit code 0 means every required stage passed; artifacts land in
``test/out/schc-v3-gate/``.  There is no allowlist switch: a failing figure is
a defect to fix.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PY = sys.executable
OUT = os.path.join(ROOT, "test", "out", "schc-v3-gate")


def _env() -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([
        os.path.join(ROOT, "scripts"),
        os.path.join(ROOT, "test", "cases"),
        env.get("PYTHONPATH", ""),
    ]).strip(os.pathsep)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    return env


def _run(name: str, args: list[str], *, optional: bool = False) -> tuple[bool, str]:
    print("\n" + "=" * 78)
    print("## %s" % name)
    print("=" * 78, flush=True)
    proc = subprocess.run([PY] + args, cwd=ROOT, env=_env(), text=True,
                          encoding="utf-8", errors="replace")
    ok = proc.returncode == 0
    if not ok and optional:
        print("(optional stage failed: %s)" % name)
        return True, "optional"
    print("-> %s" % ("PASS" if ok else "FAIL"))
    return ok, "pass" if ok else "fail"


def _json(name: str) -> str:
    os.makedirs(OUT, exist_ok=True)
    return os.path.join(OUT, name + ".json")


def _module(*args: str) -> list[str]:
    return ["-m", "schc.verify"] + list(args)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skip-golden", action="store_true",
                        help="skip the v1 golden-compat render")
    parser.add_argument("--skip-random", action="store_true",
                        help="skip the legacy random-50 stage")
    parser.add_argument("--skip-page", action="store_true")
    parser.add_argument("--skip-native", action="store_true")
    parser.add_argument("--skip-visual", action="store_true")
    parser.add_argument("--skip-determinism", action="store_true")
    parser.add_argument("--skip-perf", action="store_true")
    parser.add_argument("--skip-random1000", action="store_true")
    parser.add_argument("--fast", action="store_true",
                        help="skip heavy stages (visual/determinism/perf/random1000)")
    parser.add_argument("--update-visual", action="store_true",
                        help="refresh the PNG visual baseline (review before commit)")
    parser.add_argument("--update-random1000", action="store_true",
                        help="refresh the 1000-spec corpus manifest")
    parser.add_argument("--full-determinism", action="store_true",
                        help="check every figure for byte determinism (slow)")
    parser.add_argument("--component-budget", type=float, default=2.0)
    parser.add_argument("--corpus-budget", type=float, default=60.0)
    parser.add_argument("--only", nargs="*", default=None,
                        help="restrict the v3 gates to these corpus ids")
    args = parser.parse_args()
    heavy = not args.fast
    only = list(args.only or [])

    stages: list[tuple[str, list[str], bool]] = [
        ("compileall", ["-m", "compileall", "-q",
                        os.path.join(ROOT, "scripts", "schc")], False),
        ("architecture", [os.path.join(HERE, "arch_gate.py")], False),
        ("symbols", [os.path.join(HERE, "schc_symbols_gate.py")], False),
        ("placement", [os.path.join(HERE, "schc_place_probe.py")], False),
        ("routing", [os.path.join(HERE, "schc_route_probe.py")], False),
        ("rendering", [os.path.join(HERE, "schc_render_probe.py")], False),
        ("verify-mutation", [os.path.join(HERE, "schc_verify.py"), "--mutation"], False),
        ("verify-golden", [os.path.join(HERE, "schc_verify.py"), "--golden"], False),
        ("verify-design", [os.path.join(HERE, "schc_verify.py")], False),
    ]
    anchor = os.path.join(HERE, "schc_anchor_gate.py")
    if os.path.isfile(anchor):
        stages.insert(2, ("canonical-anchors", [anchor], False))
    if not args.skip_random:
        stages.append(("verify-random", [os.path.join(HERE, "schc_verify.py"),
                                         "--random", "50"], False))
    if not args.skip_page:
        page_args = _module("page", "--selftest", "--json", _json("page")) + (
            ["--only"] + only if only else [])
        stages.append(("verify-page", page_args, False))
    if not args.skip_native:
        native_args = _module("native", "--json", _json("native")) + (
            ["--only"] + only if only else [])
        stages.append(("verify-native", native_args, False))
    if heavy and not args.skip_random1000:
        rand_args = _module("random", "--json", _json("random1000"))
        manifest = os.path.join(ROOT, "test", "corpus", "golden", "random1000.json")
        if args.update_random1000 or not os.path.isfile(manifest):
            rand_args.append("--update-manifest")
            print("[bootstrap] random1000 manifest missing; generating it first")
        stages.append(("verify-random1000", rand_args, False))
    if heavy and not args.skip_visual:
        visual_args = _module("visual", "--json", _json("visual")) + (
            ["--only"] + only if only else [])
        manifest = os.path.join(ROOT, "test", "corpus", "golden",
                                "native_visual.json")
        if args.update_visual or not os.path.isfile(manifest):
            visual_args.append("--update")
            print("[bootstrap] native visual baseline missing; generating it first")
        stages.append(("verify-visual", visual_args, False))
    if heavy and not args.skip_determinism:
        det_args = _module("determinism", "--json", _json("determinism")) + (
            ["--only"] + only if only else [])
        if args.full_determinism:
            det_args.append("--full")
        stages.append(("verify-determinism", det_args, False))
    if heavy and not args.skip_perf:
        perf_args = _module("perf", "--json", _json("perf"),
                            "--component-budget", str(args.component_budget),
                            "--corpus-budget", str(args.corpus_budget))
        if only:
            perf_args += ["--only"] + only
        stages.append(("verify-perf", perf_args, False))
    if not args.skip_golden:
        stages.append(("golden-compat", [os.path.join(HERE, "schc_golden.py"),
                                         "--engine", "schc-compat",
                                         "--out", os.path.join(ROOT, "test", "out",
                                                               "schc-golden")], False))

    failed = []
    optional_failed = []
    for name, cmd, optional in stages:
        ok, _ = _run(name, cmd, optional=optional)
        if not ok:
            failed.append(name)
    print("\n" + "=" * 78)
    print("SCHC V3 GATE: %s" % ("PASS" if not failed else "FAIL"))
    print("stages: %d; artifacts: %s" % (len(stages), OUT))
    if failed:
        print("failed stages:", ", ".join(failed))
    print("=" * 78)
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())