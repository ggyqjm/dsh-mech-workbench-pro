# -*- coding: utf-8 -*-
"""B3 交流扫频（op=ac_sweep）数值验收：一阶 RC / 二阶 RLC / 共射放大器。

每个用例都给出「与谁对照」和「误差」：
  * 一阶 RC：-3dB 交点 vs 1/(2πRC) ≤0.1%，且 10fc→100fc 斜率 = −20 dB/dec ±0.5；
  * 二阶 RLC：相位定义 f0 vs 1/(2π√LC) ≤0.5%，Q vs √(L/C)/R ≤1%；
  * 共射：中频增益 vs 手算 gm·RC/(1+gm·RE) ≤2%，并与 tran 稳态正弦振幅交叉验证 ≤2%。
"""
import json
import math
import os
import subprocess
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(HERE)
SCRIPT = os.path.join(ROOT, "scripts", "ee.py")
PY = os.environ.get("MECH_EE_PYTHON") or sys.executable

RESULTS = []


def run(spec):
    payload = json.dumps(spec, ensure_ascii=False)
    proc = subprocess.run([PY, SCRIPT, "--spec-json", payload],
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    lines = [line for line in (proc.stdout or "").strip().splitlines() if line.strip()]
    if len(lines) != 1:
        return {"ok": False, "error": "stdout 不是单个 JSON：%r" % (proc.stdout or "")[:200]}
    return json.loads(lines[0])


def record(name, passed, detail=""):
    RESULTS.append((name, bool(passed), detail))
    print("%-4s %-58s %s" % ("PASS" if passed else "FAIL", name, detail))


def checks_ok(v):
    return all(c.get("pass") for c in v.get("checks", []))


def data_of(v, key, default=None):
    return (v.get("data") or {}).get(key, default)


# ---- 1) 一阶 RC 低通：fc = 1/(2πRC) = 159.1549 Hz ----
R1, C1 = 1000.0, 1e-6
v = run({"op": "ac_sweep", "f_start": 1, "f_stop": 1e5, "points": 201,
         "elements": [
             {"type": "V", "name": "V1", "nodes": ["in", "0"], "value": 1},
             {"type": "R", "name": "R1", "nodes": ["in", "out"], "value": R1},
             {"type": "C", "name": "C1", "nodes": ["out", "0"], "value": C1}],
         "input": {"source": "V1", "amp": 1}, "output": "out"})
fc = data_of(v, "fc_hz")
want_fc = 1.0 / (2.0 * math.pi * R1 * C1)
err_fc = abs(fc - want_fc) / want_fc * 100 if fc else float("inf")
slope = (data_of(v, "meas", {}) or {}).get("slope_db_dec")
record("ac_sweep：一阶 RC 的 -3dB 交点（≤0.1%）",
       v.get("ok") and checks_ok(v) and err_fc <= 0.1,
       "fc=%.9g Hz，解析 %.9g Hz，误差 %.5f%%" % (fc or 0, want_fc, err_fc))
record("ac_sweep：一阶滚降斜率 = −20 dB/dec ±0.5",
       slope is not None and abs(slope + 20.0) <= 0.5,
       "slope=%.4g dB/dec" % (slope if slope is not None else float("nan")))

# ---- 2) 二阶 RLC 带通：f0 = 1/(2π√LC)，Q = √(L/C)/R ----
R2, L2, C2 = 10.0, 1e-3, 1e-6
v = run({"op": "ac_sweep", "f_start": 100, "f_stop": 1e5, "points": 401,
         "elements": [
             {"type": "V", "name": "V1", "nodes": ["in", "0"], "value": 0},
             {"type": "R", "name": "R1", "nodes": ["in", "mid"], "value": R2},
             {"type": "L", "name": "L1", "nodes": ["mid", "out"], "value": L2},
             {"type": "C", "name": "C1", "nodes": ["out", "0"], "value": C2}],
         "input": {"source": "V1", "amp": 1}, "output": "out"})
f0 = data_of(v, "f0_hz")
q = data_of(v, "q")
want_f0 = 1.0 / (2.0 * math.pi * math.sqrt(L2 * C2))
want_q = math.sqrt(L2 / C2) / R2
err_f0 = abs(f0 - want_f0) / want_f0 * 100 if f0 else float("inf")
err_q = abs(q - want_q) / want_q * 100 if q else float("inf")
record("ac_sweep：二阶 RLC 的 f0（≤0.5%）与 Q（≤1%）",
       v.get("ok") and checks_ok(v) and err_f0 <= 0.5 and err_q <= 1.0,
       "f0=%.8g Hz（%.4f%%），Q=%.6g（%.4f%%）"
       % (f0 or 0, err_f0, q or 0, err_q))

# ---- 3) 共射放大器：中频增益 vs 手算，且与 tran 交叉验证 ----
VCC, RB1, RB2, RC, RE, BETA, VBE = 12.0, 47e3, 10e3, 3.3e3, 1e3, 150.0, 0.7
VT = 1.380649e-23 / 1.602176634e-19 * 300.15
vbb = VCC * RB2 / (RB1 + RB2)
rb = RB1 * RB2 / (RB1 + RB2)
ie = (vbb - VBE) / (RE + rb / (BETA + 1.0))
ic = BETA / (BETA + 1.0) * ie
gm = ic / VT
want_gain = gm * RC / (1.0 + gm * RE)

ce_elements = [
    {"type": "V", "name": "VCC", "nodes": ["vcc", "0"], "value": VCC},
    {"type": "V", "name": "VIN", "nodes": ["vin", "0"], "value": 0},
    {"type": "R", "name": "R1", "nodes": ["vcc", "base"], "value": RB1},
    {"type": "R", "name": "R2", "nodes": ["base", "0"], "value": RB2},
    {"type": "R", "name": "RC", "nodes": ["vcc", "coll"], "value": RC},
    {"type": "R", "name": "RE", "nodes": ["emit", "0"], "value": RE},
    {"type": "C", "name": "CIN", "nodes": ["vin", "base"], "value": 10e-6},
    {"type": "Q", "name": "Q1", "nodes": ["coll", "base", "emit"],
     "kind": "npn", "beta": BETA, "ic_ref": 1e-3, "vbe_on": VBE}]

v = run({"op": "ac_sweep", "f_start": 500, "f_stop": 5000, "points": 51,
         "elements": ce_elements, "input": {"source": "VIN", "amp": 1}, "output": "coll"})
freqs = data_of(v, "f", [])
gains = data_of(v, "gain", [])
mid = [g for f, g in zip(freqs, gains) if abs(f - 1000.0) <= 30.0]
ac_gain = mid[0] if mid else float("nan")
err_gain = abs(ac_gain - want_gain) / want_gain * 100 if mid else float("inf")
record("ac_sweep：共射中频增益 vs 手算 gm·RC/(1+gm·RE)（≤2%）",
       v.get("ok") and checks_ok(v) and err_gain <= 2.0,
       "ac=%.6g，手算 %.6g，误差 %.3f%%" % (ac_gain, want_gain, err_gain))

# tran 稳态正弦同一频点：振幅/输入振幅
amp_in = 1e-4
tr = run({"op": "tran", "tstop": 12e-3, "dt_max": 5e-6, "reltol": 1e-6, "init": "dc",
          "elements": ce_elements,
          "sources": [{"name": "VIN", "wave": "sin", "amp": amp_in, "freq": 1000.0}],
          "probe": ["coll", "base"]})
tt = data_of(tr, "t", [])
vcoll = (data_of(tr, "nodes", {}) or {}).get("coll", [])
tail = [y for x, y in zip(tt, vcoll) if x >= 9e-3] if tt else []
tran_gain = (max(tail) - min(tail)) / 2.0 / amp_in if tail else float("nan")
err_cross = abs(tran_gain - ac_gain) / ac_gain * 100 if tail and mid else float("inf")
record("交叉验证：共射 ac 增益 vs tran 稳态正弦振幅（≤2%）",
       tr.get("ok") and checks_ok(tr) and err_cross <= 2.0,
       "ac=%.6g，tran=%.6g，差 %.4f%%" % (ac_gain, tran_gain, err_cross))

passed = sum(1 for _, ok, _ in RESULTS if ok)
print("")
print("%d/%d passed" % (passed, len(RESULTS)))
sys.exit(0 if passed == len(RESULTS) else 1)
