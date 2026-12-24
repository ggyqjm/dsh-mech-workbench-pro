#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""v3.8.11 独立解析对账门：rf:plane_wave 极化轴入参与趋肤效应定性结论。"""
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
SCRIPTS = os.path.join(ROOT, "scripts")
CHECKS = 0
FAILURES = []


def check(name, ok, note=""):
    global CHECKS
    CHECKS += 1
    if not ok:
        FAILURES.append(name)
    print("%-4s %-62s %s" % ("PASS" if ok else "FAIL", name, str(note)[:90]))


def run(spec):
    proc = subprocess.run(
        [sys.executable, os.path.join(SCRIPTS, "rf.py"), "--spec-json",
         json.dumps(spec, ensure_ascii=False)],
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    lines = [ln for ln in (proc.stdout or "").strip().splitlines() if ln.strip()]
    return json.loads(lines[-1])


def vec(v):
    return [c["re"] + 1j * c["im"] for c in v]


print("== v3.8.11：rf:plane_wave 极化轴与趋肤效应定性结论 ==")

# 1) +z 传播、E 沿 y、真空：E=(0,5,0)，H=k×E/eta=(-5/eta0,0,0)
r = run({"op": "plane_wave", "f": 1e9, "e0": 5, "pol_axis": "y"})
x = r["data"]
check("E 沿 y：ok=true 且 pol_axis/e_axis=y、h_axis=−x", r["ok"] and x["pol_axis"] == "y"
      and x["e_axis"] == "y" and x["h_axis"] == "−x", "%s/%s" % (x["e_axis"], x["h_axis"]))
e = vec(x["e_phasor_v_m"])
h = vec(x["h_phasor_v_m"])
eta0 = 376.730313668
check("E 复振幅=(0,5,0)", abs(e[0]) < 1e-12 and abs(e[1] - 5) < 1e-12 and abs(e[2]) < 1e-12,
      "E=%s" % e)
check("H 复振幅=(−5/η0,0,0)", abs(h[0] + 5 / eta0) < 1e-9 and abs(h[1]) < 1e-12
      and abs(h[2]) < 1e-12, "Hx=%.9g" % h[0].real)
check("表达式轴名为 y / −x",
      "y·" in x["e_phasor_expr"] and "沿 y 轴极化" in x["e_phasor_expr"]
      and "−x·" in x["h_phasor_expr"] and "k̂×y" in x["h_phasor_expr"],
      x["e_phasor_expr"])
check("S 瞬时表达式方向仍为 +z", "= +z" in x["s_instant_expr"], x["s_instant_expr"][:48])

# 2) 默认极化不回退：+z 缺省仍为 x，H 沿 y
r0 = run({"op": "plane_wave", "f": 1e9, "e0": 5})
x0 = r0["data"]
e0 = vec(x0["e_phasor_v_m"])
check("默认极化仍为 x / y 且 E=(5,0,0)",
      x0["pol_axis"] == "x" and x0["h_axis"] == "y" and abs(e0[0] - 5) < 1e-12
      and abs(e0[1]) < 1e-12, "%s/%s" % (x0["pol_axis"], x0["h_axis"]))

# 3) 斜向传播 +x、E 沿 z：H=k×E/eta=+x×z / η=−y / η
r2 = run({"op": "plane_wave", "f": 1e9, "e0": 3, "direction": "+x", "pol_axis": "z"})
x2 = r2["data"]
e2 = vec(x2["e_phasor_v_m"])
h2 = vec(x2["h_phasor_v_m"])
check("+x 传播、E 沿 z → E=(0,0,3)、H 沿 −y",
      r2["ok"] and x2["e_axis"] == "z" and x2["h_axis"] == "−y"
      and abs(e2[2] - 3) < 1e-12 and abs(h2[1] + 3 / eta0) < 1e-9,
      "%s/%s" % (x2["e_axis"], x2["h_axis"]))

# 4) 非法：极化轴与传播方向平行，必须报错
rp = run({"op": "plane_wave", "f": 1e9, "direction": "+z", "pol_axis": "z"})
check("pol_axis 平行于 k 给可读错误", (not rp["ok"]) and "垂直" in (rp.get("error") or ""),
      rp.get("error"))
rx = run({"op": "plane_wave", "f": 1e9, "pol_axis": "q"})
check("pol_axis 非法值给可读错误", (not rx["ok"]) and "pol_axis" in (rx.get("error") or ""),
      rx.get("error"))

# 5) 趋肤效应定性三空（有耗导体）
r3 = run({"op": "plane_wave", "f": 1e7, "sigma": 5.8e7})
q3 = r3["data"].get("skin_effect_qualitative") or {}
check("有耗导体输出趋肤效应定性三空",
      q3.get("fill_blanks") == ["δ∝1/√f", "电流集中在导体表面", "有效电阻增大"]
      and "表面" in q3.get("current_distribution", "")
      and "√f" in q3.get("effective_resistance", ""), str(q3.get("fill_blanks")))
r4 = run({"op": "plane_wave", "f": 1e9})
check("理想介质（σ=0）不虚报趋肤结论", r4["ok"] and r4["data"].get("skin_effect_qualitative") is None,
      str(r4["data"].get("skin_effect_qualitative")))

print("\n%d checks, %d failures" % (CHECKS, len(FAILURES)))
if FAILURES:
    print("FAILED:", "; ".join(FAILURES))
    sys.exit(1)