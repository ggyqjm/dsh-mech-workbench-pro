#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Schematic Compiler v3 acceptance gate (composes the stage gates).

Stages are intentionally independent commands so a failure names the layer.
Exit 0 only when every required stage passes.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PY = sys.executable


def _run(name: str, args: list[str]) -> bool:
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([
        os.path.join(ROOT, "scripts"),
        os.path.join(ROOT, "test", "cases"),
        env.get("PYTHONPATH", ""),
    ]).strip(os.pathsep)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    print("\n" + "=" * 78)
    print("## %s" % name)
    print("=" * 78, flush=True)
    proc = subprocess.run([PY] + args, cwd=ROOT, env=env, text=True,
                          encoding="utf-8", errors="replace")
    print("-> %s" % ("PASS" if proc.returncode == 0 else "FAIL"))
    return proc.returncode == 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-native", action="store_true")
    ap.add_argument("--skip-random", action="store_true")
    ap.add_argument("--skip-visual", action="store_true")
    args = ap.parse_args()
    stages = [
        ("compileall", ["-m", "compileall", "-q", os.path.join(ROOT, "scripts", "schc")]),
        ("architecture", [os.path.join(HERE, "arch_gate.py")]),
        ("canonical-anchors", [os.path.join(HERE, "schc_anchor_gate.py")]),
        ("symbols", [os.path.join(HERE, "schc_symbols_gate.py")]),
        ("placement", [os.path.join(HERE, "schc_place_probe.py")]),
        ("routing", [os.path.join(HERE, "schc_route_probe.py")]),
        ("rendering", [os.path.join(HERE, "schc_render_probe.py")]),
        ("verify-mutation", [os.path.join(HERE, "schc_verify.py"), "--mutation"]),
        ("verify-golden", [os.path.join(HERE, "schc_verify.py"), "--golden"]),
        ("verify-design", [os.path.join(HERE, "schc_verify.py")]),
    ]
    if not args.skip_random:
        stages.append(("verify-random", [os.path.join(HERE, "schc_verify.py"),
                                         "--random", "200"]))
    if not args.skip_native:
        stages.append(("native-quality", [os.path.join(HERE, "schc_native_quality.py"),
                                          "--json", os.path.join(ROOT, "test", "out",
                                                                 "schc-native-quality.json")]))
    if not args.skip_visual:
        visual = os.path.join(HERE, "schc_visual_gate.py")
        if os.path.isfile(visual):
            stages.append(("visual-regression", [visual]))
    failed = []
    for name, cmd in stages:
        if not _run(name, cmd):
            failed.append(name)
    print("\n" + "=" * 78)
    print("SCHC V3 GATE: %s" % ("PASS" if not failed else "FAIL"))
    if failed:
        print("failed stages:", ", ".join(failed))
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())