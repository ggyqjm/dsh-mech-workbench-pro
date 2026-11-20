#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""v1.10.0 T3（D7）：调用成本报告 —— 6 题 × 5 内核，default vs brief。

口径：
  * default = 内核原样返回（含 steps/checks/summary/notes）；
  * brief   = 只留答案层（ok / data / error / error_code / code），与
              index.js `lib/python.js` 的 brief 裁剪**同一口径**；
  * 每题断言 brief.data == default.data（逐字段相等，脚本比，不靠人眼）；
  * 字节数用 UTF-8 JSON（ensure_ascii=False），字段数 = 叶子字段数，
    重复字段数 = 同一键名在整棵树里重复出现的次数（>1 的部分累加）。

跑法：python tools/cost_report.py [--json]
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
for _p in (os.path.join(ROOT, "scripts"), os.path.join(ROOT, ".pylibs")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

KERNELS = ("ee", "rf", "mcu", "signal", "comm", "em")

# 6 题（每题一个可跑 spec；不相干内核会返回 ok=false，这也是一行真实成本）
PROBLEMS = [
    ("MNA 分压", {"op": "mna", "elements": [
        {"type": "V", "name": "V1", "nodes": ["1", "0"], "value": 12},
        {"type": "R", "name": "R1", "nodes": ["1", "2"], "value": 1000},
        {"type": "R", "name": "R2", "nodes": ["2", "0"], "value": 2000}],
        "ground": "0"}),
    ("微带线", {"op": "microstrip", "w": 0.000381, "h": 0.000254,
                "t": 35e-6, "er": 4.5, "freq": 1e9}),
    ("UART 波特率", {"op": "uart_baud", "f_osc_hz": 16000000, "baud": 9600}),
    ("4 点 DFT", {"op": "dft", "x": [1, 2, 3, 4]}),
    ("BPSK 容量", {"op": "shannon", "b_hz": 2000, "snr_db": 12}),
    ("短偶极子", {"op": "dipole_radiation", "i": 1.0, "l": 0.1,
                  "f": 3e8, "r": 100.0}),
]

BRIEF_KEYS = ("ok", "data", "error", "error_code", "code")


def brief(payload):
    out = {k: payload[k] for k in BRIEF_KEYS if k in payload}
    out["brief"] = True
    return out


def _bytes(obj):
    return len(json.dumps(obj, ensure_ascii=False).encode("utf-8"))


def _leaves(obj, acc):
    if isinstance(obj, dict):
        if not obj:
            acc.append(1)
        for v in obj.values():
            _leaves(v, acc)
    elif isinstance(obj, list):
        if not obj:
            acc.append(1)
        for v in obj:
            _leaves(v, acc)
    else:
        acc.append(1)
    return len(acc)


def _keys(obj, acc):
    if isinstance(obj, dict):
        for k, v in obj.items():
            acc.append(k)
            _keys(v, acc)
    elif isinstance(obj, list):
        for v in obj:
            _keys(v, acc)
    return acc


def _dup_fields(obj):
    keys = _keys(obj, [])
    seen = {}
    dup = 0
    for k in keys:
        seen[k] = seen.get(k, 0) + 1
        if seen[k] > 1:
            dup += 1
    return dup


def _load_kernel(module_name):
    """按文件路径加载内核：`signal` 与标准库同名，import 会拿到 stdlib。"""
    import importlib.util
    path = os.path.join(ROOT, "scripts", module_name + ".py")
    spec = importlib.util.spec_from_file_location(
        "kernel_" + module_name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def run_one(module_name, spec):
    try:
        mod = _load_kernel(module_name)
        payload = mod.dispatch(dict(spec))
    except Exception as exc:
        payload = {"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)}
    return payload


def main(argv):
    as_json = "--json" in argv
    rows = []
    ok = True
    for pname, spec in PROBLEMS:
        for mod_name in KERNELS:
            default = run_one(mod_name, spec)
            cheap = brief(default)
            same = default.get("data") == cheap.get("data")
            ok &= same
            rows.append({
                "problem": pname, "kernel": mod_name,
                "ok": bool(default.get("ok")),
                "default_bytes": _bytes(default),
                "brief_bytes": _bytes(cheap),
                "saved_pct": round(100.0 * (1 - _bytes(cheap) / max(1, _bytes(default))), 1),
                "default_fields": _leaves(default, []),
                "brief_fields": _leaves(cheap, []),
                "dup_fields": _dup_fields(default),
                "data_equal": same,
            })

    if as_json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
    else:
        print("%-12s %-7s %5s %7s %7s %7s %7s %6s %s"
              % ("题目", "内核", "ok", "默认B", "briefB", "省%", "字段", "重复", "data 相等"))
        for r in rows:
            print("%-12s %-7s %5s %7d %7d %7.1f %7d %6d %s"
                  % (r["problem"], r["kernel"], r["ok"], r["default_bytes"],
                     r["brief_bytes"], r["saved_pct"], r["default_fields"],
                     r["dup_fields"], "YES" if r["data_equal"] else "NO"))
        totals = {
            "rows": len(rows),
            "default_bytes": sum(r["default_bytes"] for r in rows),
            "brief_bytes": sum(r["brief_bytes"] for r in rows),
        }
        print("\n合计 %d 行：default %d B → brief %d B（省 %.1f%%）"
              % (totals["rows"], totals["default_bytes"],
                 totals["brief_bytes"],
                 100.0 * (1 - totals["brief_bytes"] / totals["default_bytes"])))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
