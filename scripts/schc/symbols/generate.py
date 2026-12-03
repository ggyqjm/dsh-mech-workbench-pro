#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""从旧 `schematic_symbols.REGISTRY` 自动生成 `symbols/*.json`。

用法:
    python -m schc.symbols.generate --out symbols          # 生成/覆盖
    python -m schc.symbols.generate --check                # 只校验可复现
    python -m schc.symbols.generate --out symbols --table  # 同时写 SYMBOL_TABLE.md

生成链：capture（旧画笔 → 声明式图元）→ calibrate（引脚吸附 + 补引线 +
bbox 收紧）→ validate → save（每类一个 JSON）+ anchors/manifest.json。
"""
from __future__ import annotations

import argparse
import json
import os
import sys

from .calibrate import write_manifest
from .capture import capture_library
from .spec import SymbolSpec, load_library, save_library, validate_symbol
from .table import write_table

_HERE = os.path.dirname(os.path.abspath(__file__))
_SCRIPTS = os.path.dirname(os.path.dirname(_HERE))
_ROOT = os.path.dirname(_SCRIPTS)


def default_out_dir() -> str:
    return os.path.join(_ROOT, "symbols")


def generate_library() -> dict[str, SymbolSpec]:
    """捕获 + 校准整库；任何 validate 错误都直接抛出。"""
    from .calibrate import calibrate_library
    raw = capture_library()
    specs = {spec.kind: spec for spec in calibrate_library(raw.values())}
    problems = []
    for kind in sorted(specs):
        for message in validate_symbol(specs[kind]):
            problems.append("%s: %s" % (kind, message))
    if problems:
        raise RuntimeError("generated symbols failed validate_symbol:\n  "
                           + "\n  ".join(problems))
    return specs


def write_library(out_dir: str | None = None, *, table: bool = True) -> dict[str, SymbolSpec]:
    out = os.path.abspath(out_dir or default_out_dir())
    specs = generate_library()
    save_library(out, [specs[k] for k in sorted(specs)])
    write_manifest([specs[k] for k in sorted(specs)],
                   os.path.join(out, "anchors", "manifest.json"))
    if table:
        write_table([specs[k] for k in sorted(specs)],
                    os.path.join(out, "SYMBOL_TABLE.md"))
    return specs


def check_library(out_dir: str | None = None) -> list[str]:
    """重生成到临时目录并与现有库逐符号比对；返回差异列表。"""
    out = os.path.abspath(out_dir or default_out_dir())
    expected = generate_library()
    actual = load_library(out)
    errors: list[str] = []
    if set(expected) != set(actual):
        missing = sorted(set(expected) - set(actual))
        extra = sorted(set(actual) - set(expected))
        if missing:
            errors.append("missing symbols: %s" % ", ".join(missing))
        if extra:
            errors.append("extra symbols: %s" % ", ".join(extra))
    for kind in sorted(set(expected) & set(actual)):
        want = json.loads(json.dumps(expected[kind].as_dict(), sort_keys=True))
        got = json.loads(json.dumps(actual[kind].as_dict(), sort_keys=True))
        if want != got:
            errors.append("symbol %s differs from generated spec" % kind)
    manifest = os.path.join(out, "anchors", "manifest.json")
    if not os.path.isfile(manifest):
        errors.append("missing anchors/manifest.json")
    else:
        from .calibrate import verify_manifest
        errors.extend(verify_manifest([actual[k] for k in sorted(actual)], manifest))
    table = os.path.join(out, "SYMBOL_TABLE.md")
    if not os.path.isfile(table):
        errors.append("missing SYMBOL_TABLE.md")
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate SymbolSpec library from v1 REGISTRY")
    parser.add_argument("--out", default=None, help="output directory (default: symbols/)")
    parser.add_argument("--check", action="store_true", help="verify library is reproducible")
    parser.add_argument("--no-table", action="store_true", help="skip SYMBOL_TABLE.md")
    args = parser.parse_args(argv)
    if args.check:
        errors = check_library(args.out)
        if errors:
            print("GENERATE CHECK: FAIL")
            for err in errors:
                print("  - " + err)
            return 1
        print("GENERATE CHECK: PASS")
        return 0
    specs = write_library(args.out, table=not args.no_table)
    print("wrote %d symbols to %s" % (len(specs), os.path.abspath(args.out or default_out_dir())))
    return 0


if __name__ == "__main__":
    sys.exit(main())
