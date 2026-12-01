#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""V-CHK 门自测（门有牙）：用合成 sidecar 验 V1/V2 与白名单行为。
跑法: python test/cases/vchk_cases.py   （退出码 0=全过）
"""
import os
import sys
import json
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(PLUGIN, "tools"))
import vchk  # noqa: E402

CHECKS = 0
FAILS = []


def check(n, ok, note=""):
    global CHECKS
    CHECKS += 1
    print("%-4s %-48s %s" % ("PASS" if ok else "FAIL", n, str(note)[:100]))
    if not ok:
        FAILS.append(n)


def _write(d):
    fd, p = tempfile.mkstemp(suffix=".geom.json")
    os.close(fd)
    json.dump(d, open(p, "w", encoding="utf-8"))
    return p


# 1) 干净图：单分量、无网标 → 无违规
clean = {"labels": [], "wire_polys": [[[0, 0], [10, 0]], [[10, 0], [10, 10]]],
         "wire_nets": ["1", "1"]}
p = _write(clean)
f = vchk.check_fig(p, set())
check("干净图 V1/V2 无违规", not f, f)
os.remove(p)

# 2) 信号网网标断线：两分量 + NET:3 → V1+V2 红
bad = {"labels": [{"kind": "netname", "owner": "NET:3", "rect": [0, 0, 1, 1]}],
       "wire_polys": [[[0, 0], [5, 0]], [[20, 0], [25, 0]]], "wire_nets": ["3", "3"]}
p = _write(bad)
f = vchk.check_fig(p, set())
codes = {c for c, _, _ in f}
check("信号网断线 → V1+V2 判红", ("V1" in codes and "V2" in codes), f)
os.remove(p)

# 3) 白名单(clock)允许标签桥接 → 无违规
p = _write(bad)
f = vchk.check_fig(p, {"3"})
check("白名单网允许标签桥接（不误红）", not f, f)
os.remove(p)

# 4) 信号网出现网标但单分量 → 仅 V2 红
only2 = {"labels": [{"kind": "netname", "owner": "NET:9", "rect": [0, 0, 1, 1]}],
         "wire_polys": [[[0, 0], [10, 0]]], "wire_nets": ["9"]}
p = _write(only2)
f = vchk.check_fig(p, set())
codes = {c for c, _, _ in f}
check("信号网有网标(单分量) → 仅 V2 红", codes == {"V2"}, f)
os.remove(p)

# 5) 无网标、多分量但不是因网标（纯导线断开，非本门职责）→ 无 V1/V2
nobreak = {"labels": [], "wire_polys": [[[0, 0], [5, 0]], [[20, 0], [25, 0]]],
           "wire_nets": ["3", "3"]}
p = _write(nobreak)
f = vchk.check_fig(p, set())
check("无网标 → 本门不报（不越界）", not f, f)
os.remove(p)

print("\n%d checks, %d failures" % (CHECKS, len(FAILS)))
sys.exit(0 if not FAILS else 1)
