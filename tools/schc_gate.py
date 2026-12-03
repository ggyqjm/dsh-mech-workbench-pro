#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Schematic Compiler v2 acceptance gate.

Runs the architecture, symbol, placement, routing, rendering, verification and
golden-compatibility suites in one command.  Exit code 0 means every required
stage passed; individual outputs are printed for triage.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PY = sys.executable


def _run(name: str, args: list[str], *, optional: bool = False) -> tuple[bool, str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([os.path.join(ROOT, "scripts"),
                                         os.path.join(ROOT, "test", "cases"),
                                         env.get("PYTHONPATH", "")]).strip(os.pathsep)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    print("\n" + "=" * 78)
    print("## %s" % name)
    print("=" * 78, flush=True)
    proc = subprocess.run([PY] + args, cwd=ROOT, env=env, text=True,
                          encoding="utf-8", errors="replace")
    ok = proc.returncode == 0
    if not ok and optional:
        print("(optional stage failed: %s)" % name)
        return True, "optional"
    print("-> %s" % ("PASS" if ok else "FAIL"))
    return ok, "pass" if ok else "fail"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--skip-golden", action="store_true")
    parser.add_argument("--skip-random", action="store_true")
    args = parser.parse_args()
    stages = [
        ("compileall", ["-m", "compileall", "-q", os.path.join(ROOT, "scripts", "schc")], False),
        ("architecture", [os.path.join(HERE, "arch_gate.py")], False),
        ("symbols", [os.path.join(HERE, "schc_symbols_gate.py")], False),
        ("placement", [os.path.join(HERE, "schc_place_probe.py")], False),
        ("routing", [os.path.join(HERE, "schc_route_probe.py")], False),
        ("rendering", [os.path.join(HERE, "schc_render_probe.py")], False),
        ("verify-mutation", [os.path.join(HERE, "schc_verify.py"), "--mutation"], False),
        ("verify-golden", [os.path.join(HERE, "schc_verify.py"), "--golden"], False),
        ("verify-design", [os.path.join(HERE, "schc_verify.py")], False),
    ]
    if not args.skip_random:
        stages.append(("verify-random", [os.path.join(HERE, "schc_verify.py"),
                                         "--random", "50"], False))
    if not args.skip_golden:
        stages.append(("golden-compat", [os.path.join(HERE, "schc_golden.py"),
                                         "--engine", "schc",
                                         "--out", os.path.join(ROOT, "test", "out",
                                                               "schc-golden")], False))
    failed = []
    for name, args_, optional in stages:
        ok, _ = _run(name, args_, optional=optional)
        if not ok:
            failed.append(name)
    print("\n" + "=" * 78)
    print("SCHC GATE: %s" % ("PASS" if not failed else "FAIL"))
    if failed:
        print("failed stages:", ", ".join(failed))
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
