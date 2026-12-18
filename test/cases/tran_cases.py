# -*- coding: utf-8 -*-
"""B2 时域步进（op=tran）数值验收：RC τ / RLC f_d / 整流稳态 / 555 行为模型。

每个用例都给出「与谁对照」和「误差」：
  * RC：v(τ)=V(1−e⁻¹)，对照解析解，要求 ≤0.2%；
  * RLC：相邻同向过零点间隔 → f_d，对照 sqrt(1/LC−(R/2L)²)/(2π)，要求 ≤0.5%；
  * 整流：末两周期包络差 + 电荷平衡 + 最低点放电预测（全部由时域解自身闭合）；
  * 555：解析指数式 vs 同一个 tran 内核搭的行为模型，要求 ≤5%。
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


def interp(t, y, tt):
    for i in range(len(t) - 1):
        if t[i] <= tt <= t[i + 1]:
            h = t[i + 1] - t[i]
            return y[i] if h == 0 else y[i] + (tt - t[i]) / h * (y[i + 1] - y[i])
    return None


def crossings(t, y, target):
    out = []
    for i in range(len(t) - 1):
        a = y[i] - target
        b = y[i + 1] - target
        if a == 0:
            out.append(t[i])
        elif a * b < 0:
            out.append(t[i] + (t[i + 1] - t[i]) * a / (a - b))
    return out


# ---- 1) RC 阶跃：τ = RC = 1ms，v(τ) = 5(1−e⁻¹) ----
v = run({"op": "tran", "tstop": 5e-3, "dt_max": 5e-6, "reltol": 1e-6,
         "elements": [
             {"type": "V", "name": "V1", "nodes": ["in", "0"], "value": 5},
             {"type": "R", "name": "R1", "nodes": ["in", "out"], "value": 1000},
             {"type": "C", "name": "C1", "nodes": ["out", "0"], "value": 1e-6, "v0": 0}],
         "probe": ["out"]})
t = data_of(v, "t", [])
node = (data_of(v, "nodes", {}) or {}).get("out", [])
got = interp(t, node, 1e-3) if t and node else None
want = 5.0 * (1.0 - math.exp(-1.0))
err_rc = abs(got - want) / want * 100 if got is not None else float("inf")
record("tran：RC 阶跃在 t=τ 处 v=5(1−e⁻¹)（≤0.2%）",
       v.get("ok") and checks_ok(v) and err_rc <= 0.2,
       "v(τ)=%.9g V，解析 %.9g V，误差 %.4f%%（%d 点）" % (got or 0, want, err_rc, len(t)))

# ---- 2) RLC 欠阻尼：R=18.97366596Ω，L=1mH，C=1μF ----
R, L, C = 18.97366596, 1e-3, 1e-6
v = run({"op": "tran", "tstop": 3e-3, "dt_max": 5e-7, "reltol": 1e-7,
         "elements": [
             {"type": "V", "name": "V1", "nodes": ["in", "0"], "value": 5},
             {"type": "R", "name": "R1", "nodes": ["in", "mid"], "value": R},
             {"type": "L", "name": "L1", "nodes": ["mid", "out"], "value": L, "ic": 0},
             {"type": "C", "name": "C1", "nodes": ["out", "0"], "value": C, "v0": 0}],
         "probe": ["out"]})
t = data_of(v, "t", [])
node = (data_of(v, "nodes", {}) or {}).get("out", [])
zc = [x for x in crossings(t, node, 5.0) if x > 1e-5] if node else []
periods = [zc[i + 2] - zc[i] for i in range(len(zc) - 2)]
got_fd = 1.0 / (sum(periods) / len(periods)) if periods else float("nan")
want_fd = math.sqrt(1.0 / (L * C) - (R / (2.0 * L)) ** 2) / (2.0 * math.pi)
err_fd = abs(got_fd - want_fd) / want_fd * 100 if periods else float("inf")
record("tran：RLC 阻尼振荡 f_d（≤0.5%）",
       v.get("ok") and checks_ok(v) and err_fd <= 0.5,
       "f_d=%.6g Hz，解析 %.6g Hz，误差 %.4f%%（%d 个过零点）"
       % (got_fd, want_fd, err_fd, len(zc)))

# ---- 3) 整流稳态：全波 12V/50Hz/2200μF/0.5A（默认 piecewise 二极管） ----
v = run({"op": "rectifier", "type": "full", "v_rms": 12.0, "f_mains": 50.0,
         "c": 2200e-6, "i_load": 0.5})
d = v.get("data") or {}
vmax, vmin = d.get("v_max"), d.get("v_min")
ss_err = d.get("steady_state_err")
ss_ok = (ss_err is not None and vmax is not None and vmin is not None
         and ss_err <= 1e-4 * max(abs(vmax), abs(vmin), 1e-12))
cmp_ = d.get("compare") or {}
record("rectifier：tran 稳态自洽（末两周期包络差 ≤1e-4·Vmax）",
       v.get("ok") and checks_ok(v) and ss_ok,
       "Δ=%.3g V，Vmax=%.4g V，周期 %s" % (ss_err if ss_err is not None else float("nan"),
                                      vmax or 0, d.get("cycles")))
record("rectifier：真实均值由积分给出且旧模型偏差已量化",
       d.get("v_avg") is not None and vmin is not None and vmax is not None
       and vmin < d.get("v_avg") < vmax
       and cmp_.get("linear_vs_tran_pct") is not None
       and cmp_.get("exp_vs_tran_pct") is not None
       and d.get("recommended") in ("linear", "exp"),
       "Vavg=%.4g V（%.2f%% / %.2f%%），推荐 %s"
       % (d.get("v_avg") or 0, cmp_.get("linear_vs_tran_pct", float("nan")),
          cmp_.get("exp_vs_tran_pct", float("nan")), d.get("recommended")))

# ---- 3b) 整流：ideal 模型可用；小 C + 小 rd 窄脉冲峰值需按 rd*C 加密 ----
v = run({"op": "rectifier", "type": "full", "v_rms": 12.0, "f_mains": 50.0,
         "c": 2200e-6, "i_load": 0.5, "diode_model": "ideal"})
d = v.get("data") or {}
record("rectifier：diode_model=ideal 可运行（不再被 _parse_tran 拒绝）",
       v.get("ok") and checks_ok(v) and d.get("v_avg", 0) > 14.6
       and d.get("i_peak_diode", 0) > 0
       and abs((d.get("rd") or 0.0) - 0.002) <= 1e-15,
       "Vavg=%.5g V，Ipk=%.4g A，rd=%.3g Ω，%s 点"
       % (d.get("v_avg") or 0, d.get("i_peak_diode") or 0, d.get("rd") or 0, d.get("points")))

# 合并后审计：ideal 没有物理二极管压降，piv 与 v_pk 可以相等，不能被严格 > 误判为红
v = run({"op": "rectifier", "type": "half", "v_rms": 12.0, "f_mains": 50.0,
         "c": 2200e-6, "i_load": 0.5, "diode_model": "ideal"})
d = v.get("data") or {}
record("rectifier：ideal 半波 PIV 复核通过（piv≥v_pk，不被 > 误判）",
       v.get("ok") and checks_ok(v) and abs((d.get("piv") or 0.0) - (d.get("v_pk_out") or 0.0)) <= 1e-12,
       "PIV=%.6g V，V_pk=%.6g V，%s"
       % (d.get("piv") or 0, d.get("v_pk_out") or 0, checks_ok(v)))

v = run({"op": "rectifier", "type": "half", "v_rms": 5.0, "f_mains": 60.0,
         "c": 100e-6, "i_load": 0.01})
d = v.get("data") or {}
ipk = d.get("i_peak_diode")
# 独立标量加密对照（102400 点/周期）：Ipk≈0.1724 A；1600 点/周期会高估约 35%。
record("rectifier：小 C+小 rd 窄脉冲峰值按 rd*C 加密（误差 ≤1%）",
       v.get("ok") and checks_ok(v) and ipk is not None
       and 0.170 <= ipk <= 0.175,
       "Ipk=%.5g A（对照 0.1724 A），%s 点"
       % (ipk or 0, d.get("points")))

# ---- 4) 555 无稳态：同一个 tran 内核搭行为模型，实测频率 vs 解析式 ----
v = run({"op": "osc555", "ra": 1000.0, "rb": 10000.0, "c": 10e-9})
err_555 = data_of(v, "tran_vs_formula_pct")
record("osc555：时域行为模型实测频率 vs 解析指数式（≤5%）",
       v.get("ok") and checks_ok(v) and err_555 is not None and err_555 <= 5.0,
       "tran=%.6g Hz，解析=%.6g Hz，差 %.4f%%"
       % (data_of(v, "tran_freq_hz", 0), data_of(v, "freq_hz", 0), err_555 or 0))
record("osc555：专用事件驱动复核与解析式差 ≤0.2%（高精度）",
       v.get("ok") and checks_ok(v) and err_555 is not None and err_555 <= 0.2,
       "差 %.4f%%（旧通用 MNA 固定步长约 1.5%%）" % (err_555 or 0))
record("osc555：v_sat 项已生效（f 低于理想 ln2 式）",
       v.get("ok") and data_of(v, "deviation_pct") is not None
       and data_of(v, "deviation_pct") < 0.0,
       "deviation=%.3f%%（vcc=%.3g, v_sat=%.3g）"
       % (data_of(v, "deviation_pct", 0), data_of(v, "vcc", 0), data_of(v, "v_sat", 0)))
# 合并后审计：反相输出电平会让事件驱动假设失真；必须明确拒绝，不能给正常频率假结果
v = run({"op": "osc555", "ra": 1000, "rb": 1000, "c": 1e-6, "v_oh": 1.0, "v_ol": 4.0})
record("osc555：v_oh ≤ v_ol 明确拒绝（不产出假振荡结果）",
       not v.get("ok") and "v_oh > v_ol" in (v.get("error") or ""),
       "ok=%s，error=%s" % (v.get("ok"), v.get("error")))

passed = sum(1 for _, ok, _ in RESULTS if ok)
print("")
print("%d/%d passed" % (passed, len(RESULTS)))
sys.exit(0 if passed == len(RESULTS) else 1)
