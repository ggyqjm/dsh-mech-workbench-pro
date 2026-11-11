#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""v1.7.1 C 项：port_names 指路文案门（钉死报错文本，写反要直接点出来）。

三例（全走 schematic_tikz.render 产品路径，不走 shortcut）：
  1. 合法 {"5": "Vin"}（5 是网表节点）        → 真渲染 ok 且 PNG 落盘；
  2. 键 "Vin" 不是网表节点                    → 报错含 "port_names 的键必须是网表节点"；
  3. 写反 {"Vin": "5"}（键不在节点集、值在）  → 报错含 "疑似键值写反"。
"""
import os
import sys

if sys.stdout is not None:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, os.pardir, os.pardir))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import schematic_specs as specs  # noqa: E402
import schematic_tikz  # noqa: E402
from schematic_v2 import V2Error  # noqa: E402

OUT_DIR = os.path.join(ROOT, "test", "out", "readback")


def _spec(out_name, port_names):
    """G1 底座 + 指定 port_names（out 指到 test/out/readback/ 下）。"""
    spec = specs.with_out(specs.GOLDEN["G1"], os.path.join(OUT_DIR, out_name))
    spec["backend"] = "circuitikz"
    spec["port_names"] = port_names
    return spec


def _expect_error(port_names, needle, label, failures):
    """断言 render 抛 V2Error 且文案含 needle。"""
    try:
        schematic_tikz.render(_spec("portname_%s.png" % label, port_names))
    except V2Error as exc:
        msg = str(exc)
        ok = needle in msg
        print(("PASS " if ok else "FAIL ") + "%s：报错%s含 %r（msg=%s）"
              % (label, "" if ok else "不", needle, msg))
        if not ok:
            failures.append(label)
        return
    print("FAIL %s：未报错（期望文案含 %r）" % (label, needle))
    failures.append(label)


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    failures = []
    # 1) 合法：键是网表节点 → 渲染 ok（真编译，不是只验 parse）
    try:
        summary = schematic_tikz.render(_spec("portname_ok.png", {"5": "Vin"}))
        ok = bool(summary.get("ok")) and os.path.isfile(summary.get("out") or "")
        print(("PASS " if ok else "FAIL ")
              + "合法 port_names {'5': 'Vin'}：渲染 ok 且 PNG 落盘")
        if not ok:
            failures.append("合法渲染")
    except Exception as exc:  # noqa: BLE001
        print("FAIL 合法 port_names {'5': 'Vin'}：意外报错 %s" % exc)
        failures.append("合法渲染")
    # 2) 键不是网表节点（值也随便，不触发写反提示）
    _expect_error({"Vin": "in"}, "port_names 的键必须是网表节点", "key_not_node", failures)
    # 3) 键值写反：键不在节点集、值在
    _expect_error({"Vin": "5"}, "疑似键值写反", "reversed", failures)

    if failures:
        print("FAIL %d 项：%s" % (len(failures), "、".join(failures)))
        return 1
    print("== PORTNAMES: PASS ==")
    return 0


if __name__ == "__main__":
    sys.exit(main())
