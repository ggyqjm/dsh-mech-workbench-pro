#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""M1 用例：常数库 / 材料表 / 单位哨兵 / evaluate 真复核。

同一个文件在两种模式下都要能跑（与 symbolic_cases 的约定一致）：
  * 默认（sympy 精确路径）；
  * SYMBOLIC_NO_SYMPY=1（numpy 降级路径）——常数库与单位哨兵在降级路径下同样必须可用。
说明文字与断言同源：凡是具体数值锚点，要么从 constants 模块的同一张表现算，
要么只断言量级窗口（验收口径：ni_Si(300) 为 1e10 量级）。
"""
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(HERE)
SCRIPTS = os.path.join(ROOT, "scripts")
sys.path.insert(0, SCRIPTS)

import symbolic  # noqa: E402
import constants as domain_constants  # noqa: E402

SYMPY_ON = symbolic.sympy is not None

failures = []
checks = 0


def check(name, ok, note=""):
    global checks
    checks += 1
    print("%-64s %s%s" % (name, "PASS" if ok else "FAIL", ("  " + note) if note else ""))
    if not ok:
        failures.append(name)


def run_eval(spec):
    """跑一次 evaluate：成功返回结果 dict，失败返回 {"ok": False, "error": ...}。"""
    try:
        return symbolic.dispatch(dict(spec, op="evaluate"))
    except symbolic.SpecError as exc:
        return {"ok": False, "error": str(exc)}
    except Exception as exc:  # pragma: no cover - 防御
        return {"ok": False, "error": "非 SpecError 异常 %s: %s" % (type(exc).__name__, exc)}


def find_check(result, keyword):
    return [item for item in result.get("checks", []) if keyword in item["name"]]


def steps_texts(result):
    out = []
    for item in result.get("steps", []):
        out.append(json.dumps(item, ensure_ascii=False))
    return "\n".join(out)


def main():
    # ------------------------------------------------------------------
    # 1) 验收锚点（路线书原文）：ni_Si(300) → 1e10 量级，且带公式/常数来源说明
    # ------------------------------------------------------------------
    result = run_eval({"expr": "ni_Si(300)"})
    ni_val = (result.get("numeric") or [None])[0] if result.get("ok") else None
    ok = result.get("ok") and ni_val is not None and 1e9 <= ni_val <= 3e10
    check("ni_Si(300) 为 1e10 量级（验收锚点）", ok,
          "ni=%r" % ni_val if ni_val is not None else (result.get("error") or "")[:90])
    provenance = steps_texts(result)
    ok = result.get("ok") and ("Varshni" in provenance) and ("刘恩科" in provenance or "Sze" in provenance)
    check("ni_Si(300) 带公式与常数来源说明", ok,
          "" if ok else provenance[:120])

    # 独立复核 1：与"由本征电阻率反推"的路径对照（×3 阈值，教材口径差）
    ni_formula = domain_constants._ni_T(domain_constants.MATERIALS["Si"], 300.0)
    ni_rho = domain_constants.ni_from_rho(domain_constants.MATERIALS["Si"])
    ratio = max(ni_formula, ni_rho) / min(ni_formula, ni_rho)
    check("Si 的 ni 双路径一致（公式 vs ρ 反推，×3 内）", ratio <= 3.0,
          "公式 %.4g vs ρ法 %.4g，比值 %.2f" % (ni_formula, ni_rho, ratio))

    # 独立复核 2：kT(300 K) 精确锚点（与 PHYS 同源计算，不写死孤立数字）
    result = run_eval({"expr": "kTf(300)", "constants": {}, "digits": 12})
    kt = (result.get("numeric") or [None])[0] if result.get("ok") else None
    kt_expected = domain_constants.kT_volt(300.0)
    ok = kt is not None and abs(kt - kt_expected) <= 1e-11 * kt_expected
    check("kTf(300) = k/q·300（≈0.025852 V）", ok, "kT=%r 期望=%.12g" % (kt, kt_expected))

    # 独立复核 3：ε0·μ0·c² = 1（三个独立测得常数的单位自洽）
    result = run_eval({"expr": "eps0*mu0*c**2", "constants": {}})
    product = (result.get("numeric") or [None])[0] if result.get("ok") else None
    ok = product is not None and abs(product - 1.0) <= 1e-9
    check("eps0·mu0·c² = 1（单位自洽，≤1e-9）", ok, "product=%r" % product)
    ok = bool(find_check(result, "常数自洽"))
    check("ε0μ0c² 自检已写进 checks", ok)

    # ------------------------------------------------------------------
    # 2) constants 字段：材料 + 温度
    # ------------------------------------------------------------------
    result = run_eval({"expr": "ni*2", "constants": {"material": "Si", "T": 300}, "digits": 12})
    doubled = (result.get("numeric") or [None])[0] if result.get("ok") else None
    ok = doubled is not None and abs(doubled - 2.0 * ni_formula) <= 1e-6 * ni_formula
    check("constants{Si,300}：裸名 ni 与 ni_Si(300) 同源", ok,
          "ni*2=%r" % doubled if doubled is not None else (result.get("error") or "")[:90])
    ok = bool(find_check(result, "ni 双路径")) and all(
        item["pass"] for item in find_check(result, "ni 双路径"))
    check("constants{Si,300}：ni 双路径自检进 checks 且通过", ok)
    ok = "Varshni" in steps_texts(result)
    check("constants{Si,300}：来源说明进 steps", ok)

    # 温度缩放 sanity：Nc(400)/Nc(300) = (400/300)^1.5（与表同源现算）
    expected_scale = (400.0 / 300.0) ** 1.5
    result = run_eval({"expr": "Nc_Si(400)/Nc_Si(300)", "digits": 12})
    scale = (result.get("numeric") or [None])[0] if result.get("ok") else None
    ok = scale is not None and abs(scale - expected_scale) <= 1e-9 * expected_scale
    check("Nc(T) 按 (T/300)^1.5 缩放", ok, "比值=%r 期望=%.6g" % (scale, expected_scale))

    # Eg(T) Varshni：Si Eg(400) < Eg(300)（禁带随温度变窄的物理常识）
    result = run_eval({"expr": "Eg_Si(400)/Eg_Si(300)", "digits": 12})
    eg_ratio = (result.get("numeric") or [None])[0] if result.get("ok") else None
    check("Eg(400) < Eg(300)（Varshni 方向正确）",
          eg_ratio is not None and 0.9 < eg_ratio < 1.0, "比值=%r" % eg_ratio)

    # ------------------------------------------------------------------
    # 3) 退化边界：必须给可读 SpecError，不许抛 TypeError/ZeroDivisionError
    # ------------------------------------------------------------------
    result = run_eval({"expr": "ni_Si(300)", "constants": {"material": "XX"}})
    ok = (not result.get("ok")) and ("Si" in result.get("error", "")) and ("不认识" in result.get("error", ""))
    check("未知材料给可读错误（列出可用材料）", ok, result.get("error", "")[:90])

    result = run_eval({"expr": "ni_Si(300)", "constants": {"material": "Si", "T": 0}})
    ok = (not result.get("ok")) and ("T" in result.get("error", ""))
    check("T=0 给可读错误（不是 ZeroDivisionError）", ok, result.get("error", "")[:90])

    result = run_eval({"expr": "ni_Si(300)", "constants": {"material": "Si", "T": 9999}})
    ok = (not result.get("ok")) and ("T" in result.get("error", ""))
    check("T 超上限给可读错误", ok, result.get("error", "")[:90])

    result = run_eval({"expr": "ni_Si", })
    ok = (not result.get("ok")) and ("ni_Si(300" in result.get("error", ""))
    check("裸写函数名给可读错误（提示带括号）", ok, result.get("error", "")[:90])

    result = run_eval({"expr": "ni_SiO2(300)"})
    ok = (not result.get("ok")) and ("绝缘" in result.get("error", "") or "没有" in result.get("error", ""))
    check("绝缘体没有 ni 定义（可读错误）", ok, result.get("error", "")[:90])

    result = run_eval({"expr": "epsr_SiO2"})
    ok = result.get("ok") and abs((result.get("numeric") or [0])[0] - 3.9) <= 1e-12
    check("epsr_SiO2 = 3.9（标量裸写合法）", ok, "epsr=%r" % (result.get("numeric") or [None])[0])

    # ------------------------------------------------------------------
    # 4) 既有行为不受影响（不注 constants 字段时，q 仍是自由符号——力学分布载荷）
    # ------------------------------------------------------------------
    result = run_eval({"expr": "q + 1", "subs": {"q": 5}})
    ok = result.get("ok") and abs((result.get("numeric") or [0])[0] - 6.0) <= 1e-12
    check("未给 constants 时 q 仍是普通变量（不被元电荷抢占）", ok,
          "q+1=%r" % ((result.get("numeric") or [None])[0],))

    # ------------------------------------------------------------------
    # 5) M1-B 单位换算 + 量级哨兵
    # ------------------------------------------------------------------
    result = run_eval({"expr": "43", "unit_in": "nm", "unit_out": "m", "digits": 12})
    out = (result.get("numeric") or [None])[0] if result.get("ok") else None
    ok = out is not None and abs(out - 4.3e-8) <= 1e-9 * 4.3e-8
    check("43 nm → 4.3e-08 m（换算进 numeric）", ok, "out=%r" % out)
    ok = "单位换算" in steps_texts(result)
    check("单位换算过程写入 steps", ok)
    ok = result.get("ok") and not result.get("warnings")
    check("正常量级不触发哨兵", ok, "；".join(result.get("warnings", []))[:80])

    result = run_eval({"expr": "43", "unit_in": "m", "unit_out": "nm", "digits": 12})
    out = (result.get("numeric") or [None])[0] if result.get("ok") else None
    warns = result.get("warnings", [])
    ok = out is not None and abs(out - 4.3e10) <= 1e-9 * 4.3e10
    check("43 m → 4.3e+10 nm（换算正确）", ok, "out=%r" % out)
    ok = any("量级哨兵" in item for item in warns)
    check("43 m 触发量级哨兵告警（不是失败）", ok, "；".join(warns)[:90])

    result = run_eval({"expr": "5", "unit_in": "m"})
    ok = result.get("ok") and not result.get("warnings")
    check("5 m 在哨兵容差内（窗口×1000）不告警", ok, "；".join(result.get("warnings", []))[:80])

    result = run_eval({"expr": "43", "unit_in": "nm", "unit_out": "eV"})
    ok = (not result.get("ok")) and ("维度" in result.get("error", ""))
    check("维度不匹配给可读错误", ok, result.get("error", "")[:90])

    result = run_eval({"expr": "1", "unit_in": "parsec"})
    ok = (not result.get("ok")) and ("单位" in result.get("error", ""))
    check("未知单位给可读错误（列出可用单位）", ok, result.get("error", "")[:90])

    result = run_eval({"expr": "ni_Si(300)", "unit_in": "cm-3", "unit_out": "m-3", "digits": 12})
    out = (result.get("numeric") or [None])[0] if result.get("ok") else None
    ni_si = domain_constants._ni_T(domain_constants.MATERIALS["Si"], 300.0)
    ok = out is not None and abs(out - ni_si * 1e6) <= 1e-6 * (ni_si * 1e6)
    check("ni_Si(300) cm^-3 → m^-3（浓度换算 ×1e6）", ok, "out=%r" % out)

    # ------------------------------------------------------------------
    # 6) M1-C evaluate 真复核：mpmath 高精度 + 区间稳健性
    # ------------------------------------------------------------------
    result = run_eval({"expr": "exp(2.5) + log(7.3)", "digits": 12})
    mpm = [item for item in result.get("checks", []) if "mpmath" in item["name"]]
    ok = result.get("ok") and bool(mpm) and mpm[0]["pass"]
    check("mpmath 高精度独立重算存在且通过", ok,
          mpm[0]["note"][:80] if mpm else (result.get("error") or "")[:80])

    result = run_eval({"expr": "sqrt(x) * 2", "subs": {"x": 2.25}, "digits": 12})
    mpm = [item for item in result.get("checks", []) if "mpmath" in item["name"]]
    itv = [item for item in result.get("checks", []) if "区间稳健性" in item["name"]]
    ok = result.get("ok") and bool(mpm) and mpm[0]["pass"] and bool(itv) and itv[0]["pass"]
    check("含 sqrt 的表达式：mpmath + 区间稳健性两条复核都在且通过", ok,
          (itv[0]["note"][:70] if itv else (result.get("error") or "")[:70]))

    expected_tiny = 3 * 1.602e-19
    result = run_eval({"expr": "1.602e-19 * 3", "digits": 12})
    tiny = (result.get("numeric") or [None])[0] if result.get("ok") else None
    mpm = [item for item in result.get("checks", []) if "mpmath" in item["name"]]
    ok = (tiny is not None and abs(tiny - expected_tiny) <= 1e-9 * expected_tiny
          and bool(mpm) and mpm[0]["pass"])
    check("小量级结果（1e-19 量级）不归零且 mpmath 复核通过", ok, "value=%r" % tiny)

    result = run_eval({"expr": "sqrt(x)", "subs": {"x": 0}, "digits": 12})
    itv = [item for item in result.get("checks", []) if "区间稳健性" in item["name"]]
    ok = result.get("ok") and bool(itv) and itv[0]["pass"]
    check("x=0 的 sqrt：单侧采样不误报", ok, itv[0]["note"][:80] if itv else "")

    print("\n%d 项检查，%d 项失败（sympy=%s）" % (checks, len(failures), "精确路径" if SYMPY_ON else "降级路径"))
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
