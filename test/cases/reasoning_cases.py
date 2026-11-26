#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""v1.10.0 T9（D15）：解题层规则验收 —— 只看"能不能发现算错"。

验收设计（任务书 §3 T9）：
  1. 10 道电学真题的正确题解 → 规则层 0 误报；
  2. 往题解里注入 8 类典型错误，规则层必须至少抓住 5 类，且 hint 能指出
     "哪一项、差多少、该按什么算"；
  3. 抓不住的必须如实登记（本文件末尾 MISSES，不许从清单里删）；
  4. undetermined 永远是 blocker，不许降级；
  5. 产品路径：spec.reasoning → electrical.findings（scope=reasoning）。

跑法：python test/cases/reasoning_cases.py
"""
import copy
import json
import os
import sys
import tempfile

# Windows 控制台默认 GBK：题面里有 '−'(U+2212) 等字符，print 会直接
# UnicodeEncodeError（0 秒稳定失败，不是 flaky）。统一 UTF-8。
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
SCRIPTS = os.path.join(ROOT, "scripts")
for _p in (SCRIPTS, HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import electrical_reasoning as R   # noqa: E402

FAILS = []
MISSES = []


def check(name, cond, detail=""):
    if cond:
        print("PASS %s%s" % (name, (" | " + detail) if detail else ""))
    else:
        print("FAIL %s%s" % (name, (" | " + detail) if detail else ""))
        FAILS.append(name)
    return cond


def A(value, unit, quantity, ref=None):
    d = {"value": value, "unit": unit, "quantity": quantity}
    if ref:
        d["ref"] = ref
    return d


# ---------------------------------------------------------------------------
# 10 道电学真题的正确题解（每题都带 ee_result = 求解层的数字）
# ---------------------------------------------------------------------------
def fixture(name, answers, ee_result, region=None, kernel=None, methods=None,
            determinate=True, formulas=None, missing=None, unknowns=None,
            equations=None):
    r = {"answers": answers, "ee_result": ee_result,
         "determinate": determinate}
    if region:
        r["region"] = region
    if kernel:
        r["kernel"] = kernel
    if methods:
        r["methods"] = methods
    if formulas:
        r["formulas"] = formulas
    if missing:
        r["missing"] = missing
    if unknowns is not None:
        r["unknowns"] = unknowns
    if equations is not None:
        r["equations"] = equations
    return {"name": name, "reasoning": r}


FIXTURES = [
    # 1 分压偏置共射（P1）
    fixture("P1-分压偏置共射",
            {"VB": A(2.1053, "V", "voltage", "VB"),
             "ICQ": A(1.4053, "mA", "current", "ICQ"),
             "VCEQ": A(5.9574, "V", "voltage", "VCEQ")},
            {"nodes": {"VB": 2.1053, "VCEQ": 5.9574},
             "branches": {"ICQ": 1.4053e-3}},
            region={"Q1": "active"},
            kernel={"Q1": {"region": "active", "vce": 5.957, "vce_sat": 0.3}},
            formulas={"VB": "VB = VCC·R2/(R1+R2)",
                      "ICQ": "ICQ ≈ (VB−VBE)/RE"}),
    # 2 桥式整流 + 电容滤波（P2）
    fixture("P2-桥式整流滤波",
            {"Uo": A(24.0, "V", "voltage", "Uo"),
             "Idc": A(0.24, "A", "current", "Idc")},
            {"nodes": {"Uo": 24.0}, "branches": {"Idc": 0.24}},
            formulas={"Uo": "Uo ≈ 1.2·U2（电容滤波经验式）"}),
    # 3 两级阻容耦合（P3）
    fixture("P3-两级阻容耦合",
            {"Av1": A(-100.0, "倍", "gain", "Av1"),
             "Av2": A(-80.0, "倍", "gain", "Av2"),
             "Av": A(8000.0, "倍", "gain", "Av")},
            {"nodes": {"Av": 8000.0, "Av1": -100.0, "Av2": -80.0}},
            formulas={"Av": "Av = Av1·Av2（两级相乘，别只算一级）"}),
    # 4 real-06 分压偏置（W1）
    fixture("real-06-BJT分压偏置",
            {"VB": A(2.0, "V", "voltage", "VB"),
             "ICQ": A(1.3, "mA", "current", "ICQ")},
            {"nodes": {"VB": 2.0}, "branches": {"ICQ": 1.3e-3}},
            region={"Q1": "active"},
            kernel={"Q1": {"vce": 4.4, "vce_sat": 0.3}},
            formulas={"ICQ": "ICQ = β·IBQ"}),
    # 5 real-07 反相运放
    fixture("real-07-反相运放",
            {"Av": A(-10.0, "倍", "gain", "Av")},
            {"nodes": {"Av": -10.0}},
            methods=[{"name": "虚短虚断", "values": {"Av": -10.0}},
                     {"name": "节点法", "values": {"Av": -10.0}}],
            formulas={"Av": "Av = −Rf/Rin"}),
    # 6 real-08 RLC 谐振
    fixture("real-08-RLC谐振",
            {"f0": A(1591.5494309189535, "Hz", "frequency", "f0"),
             "Q": A(10.0, "倍", "gain", "Q")},
            {"nodes": {"f0": 1591.5494309189535, "Q": 10.0}},
            formulas={"f0": "f0 = 1/(2π√(LC))"}),
    # 7 real-09 4 点 DFT
    fixture("real-09-4点DFT",
            {"X0": A(10.0, "", "gain", "X0"),
             "X2": A(-2.0, "", "gain", "X2")},
            {"nodes": {"X0": 10.0, "X2": -2.0}},
            formulas={"X0": "X0 = Σx[n]"}),
    # 8 real-10 NMOS 饱和
    fixture("real-10-NMOS饱和",
            {"ID": A(0.5, "mA", "current", "ID"),
             "VDS": A(3.0, "V", "voltage", "VDS")},
            {"nodes": {"VDS": 3.0}, "branches": {"ID": 5e-4}},
            region={"M1": "saturation"},
            kernel={"M1": {"vds": 3.0, "vov": 1.0}},
            formulas={"ID": "ID = ½·μnCox·(W/L)·Vov²·(1+λVDS)"}),
    # 9 共射 + λ（输出电阻）
    fixture("CE-含λ输出电阻",
            {"ro": A(50.0, "kΩ", "resistance", "ro"),
             "Av": A(-120.0, "倍", "gain", "Av"),
             "sigma": A(1.5e-2, "MPa", "stress", "sigma")},
            {"nodes": {"Av": -120.0, "ro": 50000.0, "sigma": 1.5e4}},
            formulas={"ro": "ro = 1/(λ·ICQ)", "Av": "Av = −gm·(RC∥RL∥ro)"}),
    # 10 漏耦合电容（两级）
    fixture("两级-耦合电容",
            {"Av": A(-200.0, "倍", "gain", "Av"),
             "fL": A(15.915, "Hz", "frequency", "fL")},
            {"nodes": {"Av": -200.0, "fL": 15.915}},
            formulas={"fL": "fL = 1/(2πRC)"}),
]

# ---------------------------------------------------------------------------
# 8 类注入错误
# ---------------------------------------------------------------------------
def _inj(idx, mutate):
    f = copy.deepcopy(FIXTURES[idx])
    mutate(f["reasoning"])
    return f


def inj_sign_flip():
    def m(r):
        r["answers"]["Av"]["value"] = -8000.0       # 正确是 +8000（两级负×负）
    return _inj(2, m)


def inj_missing_beta():
    def m(r):
        v = r["answers"]["ICQ"]["value"]
        r["answers"]["ICQ"]["value"] = v / 100.0    # 漏乘 β
    return _inj(0, m)


def inj_ignore_lambda():
    def m(r):
        r["answers"]["ro"]["value"] = 5.0e6         # 忽略 λ → ro 大 100 倍
    return _inj(8, m)


def inj_region_wrong():
    def m(r):
        r["region"]["Q1"] = "saturation"            # 内核判 active
    return _inj(0, m)


def inj_unit_error():
    def m(r):
        r["answers"]["sigma"]["value"] = 1.5e-8     # MPa 当 m² 用 → 0.015 Pa
    return _inj(8, m)


def inj_stage_count():
    def m(r):
        r["answers"]["Av"]["value"] = -100.0        # 两级当一级
    return _inj(2, m)


def inj_missing_coupling():
    def m(r):
        r["answers"]["Av"]["value"] = -2000.0       # 漏耦合电容影响
    return _inj(9, m)


def inj_extra_stage():
    def m(r):
        r["answers"]["Av"]["value"] = 800000.0      # 多算一级
    return _inj(2, m)


INJECTIONS = [
    ("① 符号反", inj_sign_flip, "answer-consistency"),
    ("② 漏乘 β", inj_missing_beta, "answer-consistency"),
    ("③ 忽略 λ", inj_ignore_lambda, "answer-consistency"),
    ("④ 饱和判错", inj_region_wrong, "bias-state"),
    ("⑤ 单位错（MPa 当 m²）", inj_unit_error, "unit-magnitude"),
    ("⑥ 级数错（两级当一级）", inj_stage_count, "answer-consistency"),
    ("⑦ 漏耦合电容", inj_missing_coupling, "answer-consistency"),
    ("⑧ 多算一级", inj_extra_stage, "answer-consistency"),
]


def main():
    print("== 10 道真题正确题解：规则层 0 误报 ==")
    for f in FIXTURES:
        got = R.check({"reasoning": f["reasoning"]})
        check("%s 0 findings" % f["name"], not got,
              json.dumps(got[:2], ensure_ascii=False)[:110])

    print("== 8 类注入：至少 5 类被抓住，hint 说清哪一项/差多少/怎么算 ==")
    caught = 0
    for label, fn, expect in INJECTIONS:
        spec = {"reasoning": fn()["reasoning"]}
        got = R.check(spec)
        hit = [g for g in got if g["id"] == expect]
        ok = bool(hit)
        caught += 1 if ok else 0
        if not ok:
            MISSES.append((label, expect,
                           "未检出（规则 %s 对该注入不敏感）" % expect))
        detail = (hit[0]["detail"] if hit else "")
        hint = (hit[0]["hint"] if hit else "")
        has_evidence = bool(hit) and ("相对差" in detail or "超" in detail
                                      or "声明" in detail)
        check("%s → %s 被抓" % (label, expect), ok, detail[:110])
        check("%s hint 可照做（含重算/判据）" % label,
              bool(hint) and ("重算" in hint or "判据" in hint or "检查" in hint),
              hint[:110])
        check("%s 证据含期望值/差值" % label, has_evidence, detail[:110])
    check("注入错误抓住类数 ≥5（实得 %d/8）" % caught, caught >= 5,
          "抓不住：%s" % [m[0] for m in MISSES])

    print("== undetermined 不许降级 ==")
    ud = copy.deepcopy(FIXTURES[0])
    ud["reasoning"]["determinate"] = False
    ud["reasoning"]["missing"] = ["Ib（基极电流）"]
    got = R.check({"reasoning": ud["reasoning"]})
    hit = [g for g in got if g["id"] == "undetermined"]
    check("determinate=false 且给数 → undetermined/blocker",
          bool(hit) and hit[0]["severity"] == "blocker",
          json.dumps(hit[:1], ensure_ascii=False)[:110])
    check("undetermined hint 点名缺的条件", bool(hit) and "Ib" in hit[0]["hint"],
          hit[0]["hint"][:90] if hit else "未检出")

    print("== cross-method：两路不一致 → warning 且报两路数值 ==")
    cm = copy.deepcopy(FIXTURES[4])
    cm["reasoning"]["methods"][1]["values"]["Av"] = -9.5
    got = R.check({"reasoning": cm["reasoning"]})
    hit = [g for g in got if g["id"] == "cross-method"]
    check("两路差 5% → cross-method/warning",
          bool(hit) and hit[0]["severity"] == "warning",
          hit[0]["detail"] if hit else "未检出")
    check("cross-method 报出两路数值", bool(hit)
          and "-10" in hit[0]["detail"] and "-9.5" in hit[0]["detail"],
          hit[0]["detail"] if hit else "")

    print("== 产品路径：reasoning findings 进 electrical（scope=reasoning）==")
    import schematic
    import schematic_specs as S
    import io
    import contextlib
    bad = copy.deepcopy(FIXTURES[2]["reasoning"])
    bad["answers"]["Av"]["value"] = -8000.0          # 符号反
    spec = dict(S.GOLDEN["G1"], size_cm=9, reasoning=bad)
    spec["out"] = os.path.join(tempfile.mkdtemp(), "r.png")
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        schematic.main(["--spec-json", json.dumps(spec, ensure_ascii=False)])
    payload = json.loads(buf.getvalue().strip().splitlines()[-1])
    elec = payload.get("electrical") or {}
    rf = [f for f in elec.get("findings") or [] if f.get("scope") == "reasoning"]
    check("产品 electrical 含 scope=reasoning 的 finding", bool(rf),
          json.dumps(rf[:1], ensure_ascii=False)[:110])
    check("reasoning 规则登记进 electrical.rules",
          "answer-consistency" in (elec.get("rules") or []),
          str(elec.get("rules")))

    if MISSES:
        print("\n-- 如实登记：抓不住的注入（不许从清单删除）--")
        for label, rule, why in MISSES:
            print("   MISS %s（期望 %s）：%s" % (label, rule, why))
    print("\n抓取 %d/8 类" % caught)
    if FAILS:
        print("FAIL 共 %d 项：%s" % (len(FAILS), FAILS))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
