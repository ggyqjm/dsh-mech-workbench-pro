#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""rf_analyze 离线自测（M3）：高频 / 电磁全 op。

验收（任务书 §四）：每个 op 3 个真题级用例（教材数字）+ 1 个退化边界（可读 SpecError）
+ 1 条量级哨兵；独立复核（不同公式/不同算法）FAIL 必须进 warnings。

跑法：python test/cases/rf_cases.py
"""

import json
import math
import os
import subprocess
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(os.path.dirname(os.path.dirname(HERE)), "scripts", "rf.py")

CHECKS = 0
FAILURES = []


def check(name, ok, note=""):
    global CHECKS
    CHECKS += 1
    if not ok:
        FAILURES.append(name)
    print("%-4s %-58s %s" % ("PASS" if ok else "FAIL", name, str(note)[:110]))


def run(spec):
    payload = json.dumps(spec, ensure_ascii=False)
    proc = subprocess.run([sys.executable, SCRIPT, "--spec-json", payload],
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    lines = [line for line in (proc.stdout or "").strip().splitlines() if line.strip()]
    if len(lines) != 1:
        return {"ok": False, "error": "stdout 不是单个 JSON（%d 行）" % len(lines)}
    try:
        value = json.loads(lines[0])
    except Exception as exc:
        return {"ok": False, "error": "stdout 不是合法 JSON（%s）" % exc}
    try:
        # 严格 JSON 回转：Infinity/NaN 字面量能被 Python json.loads 读回来，但 node 的
        # JSON.parse 会炸——必须用 allow_nan=False 把这类输出拦在测试层（Z-1 回归防线）
        json.dumps(value, allow_nan=False)
    except ValueError as exc:
        return {"ok": False, "error": "stdout 含非严格 JSON 值（%s）" % exc}
    return value


def run_ok(name, spec, verify=None, note=""):
    value = run(spec)
    if not value.get("ok"):
        check(name, False, "内核报错：%s" % str(value.get("error"))[:110])
        return value
    failed = [item for item in value.get("checks", []) if not item.get("pass")]
    if failed:
        check(name, False, "复核未过：%s" % json.dumps(failed, ensure_ascii=False)[:110])
        return value
    if verify is not None:
        try:
            verdict = verify(value.get("data") or {})
        except Exception as exc:
            check(name, False, "校验抛异常：%s" % exc)
            return value
        if isinstance(verdict, tuple):
            good, vnote = verdict
        else:
            good, vnote = bool(verdict), ""
        if not good:
            check(name, False, vnote)
            return value
        note = vnote or note
    check(name, True, note)
    return value


def run_err(name, spec, expect):
    value = run(spec)
    error = str(value.get("error"))
    check(name, value.get("ok") is False and expect in error and "\n" not in error, error[:110])


def has_warning(value, key):
    return any(key in item for item in value.get("warnings", []))


# ---------------------------------------------------------------- resonator
run_ok("resonator 串联：L=100µH C=100pF R=10Ω → f0=1.5915MHz、Q=100（教材好数）",
       {"op": "resonator", "kind": "series", "L": 100e-6, "C": 100e-12, "R": 10},
       lambda d: abs(d["f0_hz"] - 1.5915494309189535e6) < 1e2 and abs(d["Q"] - 100) < 1e-6
       and abs(d["bw_hz"] - 15915.494309) < 1,
       "Q=√(L/C)/R=100、BW=f0/Q=15.915kHz")

run_ok("resonator 并联：R=100kΩ 同回路 → Q=R/√(L/C)=100（双式一致）",
       {"op": "resonator", "kind": "parallel", "L": 100e-6, "C": 100e-12, "R": 100e3},
       lambda d: abs(d["Q"] - 100) < 1e-6 and abs(d["f0_hz"] - 1.5915494309189535e6) < 1e2,
       "Q=R√(C/L)=100")

run_ok("resonator 特性阻抗：√(L/C)=1000Ω（Q=1000/R 的来源）",
       {"op": "resonator", "kind": "series", "L": 100e-6, "C": 100e-12, "R": 50},
       lambda d: abs(d["char_impedance_ohm"] - 1000.0) < 1e-9 and abs(d["Q"] - 20) < 1e-9,
       "√(1e-4·1e-10)=1e3")

run_err("resonator：L ≤ 0 给可读错误",
        {"op": "resonator", "kind": "series", "L": 0, "C": 100e-12, "R": 10}, "L")

run_err("resonator：kind 非法给可读错误",
        {"op": "resonator", "kind": "loop", "L": 1e-6, "C": 1e-12, "R": 10}, "kind")

value = run({"op": "resonator", "kind": "series", "L": 1e-6, "C": 1e-12, "R": 0.001})
check("resonator：Q=1e6 → 石英量级哨兵（单位出错提示）",
      value.get("ok") is True and has_warning(value, "哨兵"), str(value.get("warnings"))[:110])

# ---------------------------------------------------------------- matching
run_ok("matching L：50↔100 → Q=1、X=50Ω、B=0.02S，回代 Zin=50（实部对、虚部 0）",
       {"op": "matching", "mode": "L", "f": 1e6, "r_source": 50, "r_load": 100},
       lambda d: (abs(d["Q"] - 1.0) < 1e-9 and abs(d["series"]["x_ohm"] - 50) < 1e-9
                  and abs(d["shunt"]["b_s"] - 0.01) < 1e-12
                  and abs(d["zin_check"]["re"] - 50) < 1e-6 and abs(d["zin_check"]["im"]) < 1e-6,
                  "B=Q/R_high=0.01S；f=1MHz → L=%.6g µH、C=%.6g nF" % (d["series"]["value"] * 1e6,
                                                                       d["shunt"]["value"] * 1e9)))

run_ok("matching L（反向）：100↔50 同一网络（L 型只看高低阻）",
       {"op": "matching", "mode": "L", "f": 1e6, "r_source": 100, "r_load": 50},
       lambda d: abs(d["zin_check"]["re"] - 50) < 1e-6 and abs(d["zin_check"]["im"]) < 1e-6,
       "对称")

run_ok("matching π：50↔100 @Q=2 → 三元件，回代 Zin=50（两节 L 经 Rv=20 衔接）",
       {"op": "matching", "mode": "pi", "f": 1e6, "r_source": 50, "r_load": 100, "q": 2},
       lambda d: abs(d["r_virtual"] - 20) < 1e-9
       and abs(d["zin_check"]["re"] - 50) < 1e-6 and abs(d["zin_check"]["im"]) < 1e-6,
       "Rv=R_max/(1+Q²)=20")

run_err("matching：源载相等给可读错误",
        {"op": "matching", "mode": "L", "f": 1e6, "r_source": 50, "r_load": 50}, "相等")

run_err("matching π：Q 太小（Rv ≥ R_min）给可读错误",
        {"op": "matching", "mode": "pi", "f": 1e6, "r_source": 50, "r_load": 100, "q": 1},
        "Rv")

run_err("matching：f ≤ 0 给可读错误",
        {"op": "matching", "mode": "L", "f": 0, "r_source": 50, "r_load": 100}, "f")

# ---------------------------------------------------------------- transmission_line
run_ok("transmission_line：λ/4 变换 ZL=100Ω → Zin=Z0²/ZL=25Ω（教材经典）",
       {"op": "transmission_line", "z0": 50, "zl": 100, "f": 1e9, "length": 0.299792458 / 4},
       lambda d: d["quarter_wave"] and abs(d["zin"]["re"] - 25) < 1e-3
       and abs(d["zin"]["im"]) < 1e-6, "双算法（指数式 vs ABCD）偏差 ≤1e-9")

run_ok("transmission_line：匹配端接 ZL=Z0 → Γ=0、VSWR=1、Zin=Z0（教材）",
       {"op": "transmission_line", "z0": 50, "zl": 50, "f": 1e9, "length": 0.1},
       lambda d: abs(d["gamma_mag"]) < 1e-12 and abs(d["vswr"] - 1.0) < 1e-9
       and abs(d["zin"]["re"] - 50) < 1e-9, "全匹配")

run_ok("transmission_line：复数负载 ZL=50+50j、l=0 → Zin=ZL（零长线）",
       {"op": "transmission_line", "z0": 50, "zl": "50+50j", "f": 1e9, "length": 0},
       lambda d: abs(d["zin"]["re"] - 50) < 1e-9 and abs(d["zin"]["im"] - 50) < 1e-9
       and abs(d["gamma_mag"] - 1 / math.sqrt(5)) < 1e-9,
       "|Γ|=|(j50)/(100+50j)|=50/√12500=1/√5=%.4f" % (1 / math.sqrt(5)))

value = run({"op": "transmission_line", "z0": 50, "zl": 0, "f": 1e9, "length": 0.0749481145})
check("transmission_line：短路线 λ/4 → Zin→∞，VSWR 无定义如实置 None+警告",
      value.get("ok") is True and value["data"]["vswr"] is None
      and has_warning(value, "|Γ|≥1"), str(value.get("warnings"))[:110])

value = run({"op": "transmission_line", "z0": 50, "zl": 10000, "f": 1e9, "length": 0.01})
check("transmission_line：VSWR≈200 → 全反射哨兵",
      value.get("ok") is True and has_warning(value, "哨兵"), str(value.get("warnings"))[:110])

run_err("transmission_line：z0 ≤ 0 给可读错误",
        {"op": "transmission_line", "z0": 0, "zl": 100, "f": 1e9}, "z0")

run_err("transmission_line：zl 字符串看不懂给可读错误",
        {"op": "transmission_line", "z0": 50, "zl": "五十欧", "f": 1e9}, "看不懂")

# ---------------------------------------------------------------- plane_wave
run_ok("plane_wave：自由空间 f=1GHz → η0=376.730313668Ω（CODATA 精确锚点）",
       {"op": "plane_wave", "f": 1e9},
       lambda d: abs(d["eta"]["re"] - 376.730313668) < 1e-6 and abs(d["eta"]["im"]) < 1e-9
       and d["regime"] == "无耗", "η0=√(μ0/ε0)")

run_ok("plane_wave：铜 @1GHz → δ≈2.09µm（教材经典值），良导体近似对照过",
       {"op": "plane_wave", "f": 1e9, "sigma": 5.8e7},
       lambda d: abs(d["skin_depth_m"] - 2.0896e-6) < 0.02e-6 and d["regime"] == "良导体",
       "δ=√(2/(ωμσ))；α=β=√(πfμσ)")

run_ok("plane_wave：海水 @1GHz（σ=4，εr=81）→ 过渡区如实声明只有精确式",
       {"op": "plane_wave", "f": 1e9, "er": 81.0, "sigma": 4.0},
       lambda d: d["regime"] == "过渡区", "tanδ=σ/(ωε)≈0.888")

run_err("plane_wave：f ≤ 0 给可读错误", {"op": "plane_wave", "f": 0}, "f")

run_err("plane_wave：σ < 0 给可读错误", {"op": "plane_wave", "f": 1e9, "sigma": -1}, "sigma")

value = run({"op": "plane_wave", "f": 1e10})
check("plane_wave：真空/理想介质（σ 缺省=0）→ ok=true、skin_depth_m=null、无趋肤警告（Z-1 回归）",
      value.get("ok") is True and value.get("data", {}).get("skin_depth_m") is None
      and has_warning(value, "无趋肤效应"),
      "δ=1/α 在 α=0 时无定义；v1.0.2 在这里输出 Infinity（非法 JSON）")

value = run({"op": "polarization", "ex_v_m": 1.0})
check("polarization：线极化（ey=0）→ ok=true、axial_ratio=null、判为线极化（除零回归）",
      value.get("ok") is True and value.get("data", {}).get("axial_ratio") is None
      and value.get("data", {}).get("handedness") == "线极化",
      str(value.get("error") or "E_min=0，轴比无定义")[:110])

value = run({"op": "transmission_line", "z0": 50, "zl": 0, "f": 1e9, "length": 0.0749481145})
check("transmission_line：短路线 λ/4 → Zin→∞ 置 null、VSWR None、输出仍是严格 JSON",
      value.get("ok") is True and value["data"]["vswr"] is None
      and value["data"]["zin"] is None
      and has_warning(value, "|Γ|≥1"), str(value.get("warnings"))[:110])

# ---------------------------------------------------------------- waveguide
run_ok("waveguide：WR-90 TE10 → fc=c/(2a)=6.557GHz（教材标准值）",
       {"op": "waveguide", "a": 0.02286, "b": 0.01016, "m": 1, "n": 0, "f": 10e9},
       lambda d: abs(d["fc_hz"] - 6.5571e9) < 1e5 and d["propagating"],
       "a=22.86mm")

run_ok("waveguide：WR-90 @10GHz → λg≈3.9707cm（λ0=3cm、fc/f=0.656），λg 两式一致",
       {"op": "waveguide", "a": 0.02286, "b": 0.01016, "m": 1, "n": 0, "f": 10e9},
       lambda d: abs(d["lambda_g_m"] - 0.0397075) < 2e-5,
       "λg=λ0/√(1−(fc/f)²)=vp/f")

run_ok("waveguide：TE20 双式（m=2 用一般式；fc20=c/a=2·fc10）",
       {"op": "waveguide", "a": 0.02286, "b": 0.01016, "m": 2, "n": 0, "f": 14e9},
       lambda d: abs(d["fc_hz"] - 2.99792458e8 / 0.02286) < 1e3 and d["propagating"],
       "fc20=c/a=1.31142e10 Hz")

value = run({"op": "waveguide", "a": 0.02286, "b": 0.01016, "m": 1, "n": 0, "f": 5e9})
check("waveguide：f=5GHz < fc → 截止哨兵（不传播，如实警告）",
      value.get("ok") is True and has_warning(value, "截止"), str(value.get("warnings"))[:110])

run_err("waveguide：m=n=0 给可读错误",
        {"op": "waveguide", "a": 0.02286, "b": 0.01016, "m": 0, "n": 0, "f": 10e9}, "m")

value = run({"op": "waveguide", "a": 0.01016, "b": 0.02286, "m": 1, "n": 0, "f": 10e9})
check("waveguide：b > a → 宽窄边写反哨兵",
      value.get("ok") is True and has_warning(value, "写反"), str(value.get("warnings"))[:110])

# ---------------------------------------------------------------- antenna
run_ok("antenna：f=100MHz → λ=2.998m、半波长 1.499m（CODATA 精确 c）",
       {"op": "antenna", "f": 100e6},
       lambda d: abs(d["lambda_m"] - 2.99792458) < 1e-6
       and abs(d["half_wave_length_m"] - 1.49896229) < 1e-6, "λ=c/f")

run_ok("antenna：l=1.5m@100MHz ≈ λ/2 → 教材参考值 73.1+j42.5Ω、2.15dBi（标注引用）",
       {"op": "antenna", "f": 100e6, "length": 1.5},
       lambda d: any(r["kind"] == "half_wave_reference" and r["rin_ohm"] == 73.1
                     for r in d["reference_rows"]),
       "Balanis Ch.8 常数，如实标注非计算值")

run_ok("antenna：短偶极子 l=0.15m → Rr=20π²(l/λ)²≈0.494Ω（三角电流；80π²为均匀电流）",
       {"op": "antenna", "f": 100e6, "length": 0.15},
       lambda d: abs(d["reference_rows"][0]["rr_ohm"]
                     - 20 * math.pi ** 2 * (0.15 / 2.99792458) ** 2) < 1e-6,
       "l/λ=0.05 ≤ 0.1 适用（三角电流短振子）")

value = run({"op": "antenna", "f": 100e6, "length": 5.0})
check("antenna：l/λ=1.67 > 1 → 电长天线哨兵（超出简单公式适用区）",
      value.get("ok") is True and has_warning(value, "电长"), str(value.get("warnings"))[:110])

run_err("antenna：f ≤ 0 给可读错误", {"op": "antenna", "f": -1e6}, "f")

# ---------------------------------------------------------------- 汇总
print("\n%d 项检查，%d 项失败" % (CHECKS, len(FAILURES)))
if FAILURES:
    print("失败项：")
    for name in FAILURES:
        print("  - %s" % name)
sys.exit(1 if FAILURES else 0)
