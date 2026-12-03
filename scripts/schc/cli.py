#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Schematic Compiler v2 CLI.

    python scripts/schc/cli.py --spec-json '{...}'
    python scripts/schc/cli.py --spec design.json
    python scripts/schc/cli.py --spec design.json --engine schc-native
"""
from __future__ import annotations

import json
import sys

from .api import render


def main(argv: list[str]) -> int:
    spec = None
    engine = None
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg == "--spec" and i + 1 < len(argv):
            with open(argv[i + 1], "r", encoding="utf-8") as handle:
                spec = json.load(handle)
            i += 2
        elif arg == "--spec-json" and i + 1 < len(argv):
            spec = json.loads(argv[i + 1])
            i += 2
        elif arg == "--engine" and i + 1 < len(argv):
            engine = argv[i + 1]
            i += 2
        else:
            print(json.dumps({"ok": False, "error": "unknown argument %r" % arg},
                             ensure_ascii=False))
            return 2
    if spec is None:
        print(json.dumps({"ok": False, "error": "missing --spec/--spec-json"},
                         ensure_ascii=False))
        return 2
    try:
        result = render(spec, engine=engine)
        result.setdefault("ok", True)
        print(json.dumps(result, ensure_ascii=False, default=str))
        return 0
    except Exception as exc:  # noqa: BLE001 - CLI must always emit machine-readable JSON
        print(json.dumps({"ok": False, "error": str(exc),
                          "error_type": type(exc).__name__}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
