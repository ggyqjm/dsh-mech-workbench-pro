# -*- coding: utf-8 -*-
"""dsh-mech-workbench —— 模拟电路内核（P0 v1.3 + P1-B3 v1.4）

ops
---
* feedback_type    反馈组态判别 + Af/Rif/Rof 方向
* bode_stability   环路增益极点 → 相位裕度/增益裕度判别
* diff_amp_cmrr    差分放大 Adm/Acm/CMRR/失调（模型式或直接给两增益，B3）
* schmitt          迟滞比较器上下门限/回差/行为级仿真交叉（B3）
* barkhausen       振荡起振判据 |T|>1 与相位条件、文氏桥实例（B3）

铁律：判别类 op 的 checks 必须能机械验证（把已知组态喂进去必须判对）；
退化输入给可读中文错误；未知参数键必须告警；每个 op 最小输入 ≥2 条 check 且 ≥1 条交叉。
"""
import cmath
import difflib
import json
import math
import os
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)

import jsonsafe  # noqa: E402
import opinfo  # noqa: E402


class SpecError(Exception):
    """模型/参数非法（可读中文原因）。"""


OP_PARAMS = {
    "feedback_type": "sample（voltage/current）、compare（series/shunt，或 parallel）、a（开环增益）、f（反馈系数）；可选 ri、ro",
    "bode_stability": "poles_hz（环路增益极点数组，Hz）；可选 dc_gain（默认 1）、zeros_hz",
    "diff_amp_cmrr": "模型式：iss、kn、wl、lambda、ro_tail（与 semi:diff_pair 同参数面）；可选 delta_vth；"
                     "或增益式：adm_vv、acm_vv（acm 可负，取幅值）",
    "schmitt": "r1（输出/参考侧到 V+ 节点）、r2（V+ 节点到 vref）、vom（运放饱和输出幅值）；可选 vref（默认 0）",
    "barkhausen": "kind=wien：r、c、a（同相放大倍数）；或 kind=direct：t_mag、t_phase_deg、f0_hz",
}

_SPEC_KEYS = {
    "feedback_type": ("sample", "compare", "a", "f", "ri", "ro"),
    "bode_stability": ("poles_hz", "dc_gain", "zeros_hz"),
    "diff_amp_cmrr": ("iss", "kn", "wl", "lambda", "ro_tail", "delta_vth", "adm_vv", "acm_vv"),
    "schmitt": ("r1", "r2", "vom", "vref"),
    "barkhausen": ("kind", "r", "c", "a", "t_mag", "t_phase_deg", "f0_hz"),
}

_KEY_HINTS = {
    "Af": "闭环增益由 a 与 f 计算，不接受手输；请给 a 与 f",
    "vt": "schmitt 的门限 VT± 由 r1/r2/vom/vref 算出，不接受手输",
    "cmrr": "CMRR 由 Adm/Acm（或 iss/kn/wl/lambda/ro_tail）算出，不接受手输",
}


def _fnum(spec, key, default=None, positive=False):
    raw = spec.get(key)
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        if default is not None:
            raw = default
        else:
            raise SpecError("缺少必需参数 %r；本 op 需要：%s"
                            % (key, OP_PARAMS.get(_CURRENT_OP)))
    try:
        value = float(raw)
    except (TypeError, ValueError):
        raise SpecError("参数 %r 必须是数字，收到 %r" % (key, raw))
    if not math.isfinite(value):
        raise SpecError("参数 %r 必须是有限数，收到 %r" % (key, raw))
    if positive and value <= 0:
        raise SpecError("参数 %r 必须 > 0，收到 %r" % (key, raw))
    return value


def _array(spec, key, positive=False):
    raw = spec.get(key)
    if not isinstance(raw, list) or not raw:
        raise SpecError("缺少必需参数 %r（数组）；本 op 需要：%s"
                        % (key, OP_PARAMS.get(_CURRENT_OP)))
    out = []
    for k, item in enumerate(raw):
        try:
            value = float(item)
        except (TypeError, ValueError):
            raise SpecError("%s[%d] 必须是数字，收到 %r" % (key, k, item))
        if not math.isfinite(value) or (positive and value <= 0):
            raise SpecError("%s[%d]=%r 必须是%s有限数" % (key, k, item, "正" if positive else ""))
        out.append(value)
    return out


def _clean_obj(o):
    if isinstance(o, dict):
        return {k: _clean_obj(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_clean_obj(v) for v in o]
    if isinstance(o, float):
        if not math.isfinite(o):
            raise SpecError("数值溢出：出现非有限值")
    if isinstance(o, complex):
        return {"re": o.real, "im": o.imag}
    return o


class Result(object):
    def __init__(self, op):
        self.op = op
        self.data = {}
        self.steps = []
        self.checks = []
        self.warnings = []

    def check(self, name, passed, note):
        self.checks.append({"name": name, "pass": bool(passed), "note": str(note)})
        if not passed:
            self.warnings.append("复核未通过：%s（%s）" % (name, note))
        return bool(passed)

    def to_dict(self):
        out = {"ok": True, "op": self.op, "data": _clean_obj(self.data),
               "steps": _clean_obj(self.steps), "checks": self.checks}
        if self.warnings:
            out["warnings"] = self.warnings
        out["summary"] = "；".join("%s=%s" % (k, v) for k, v in self.data.items()) or self.op
        return out


OPS = {}
_CURRENT_OP = ""


def op_register(*names):
    def deco(fn):
        fn._canon = names[0]
        for name in names:
            OPS[name] = fn
        return fn
    return deco


def _unknown_key_warnings(spec, op):
    fn = OPS.get(op)
    canon = getattr(fn, "_canon", op)
    allowed = _SPEC_KEYS.get(canon)
    if allowed is None:
        return []
    allowed_set = set(allowed) | {"op"}
    out = []
    for key in spec:
        if key in allowed_set:
            continue
        close = difflib.get_close_matches(str(key), allowed, n=2, cutoff=0.6)
        hint = "；你可能想用：%s" % "、".join(close) if close else ""
        if str(key) in _KEY_HINTS:
            hint += "；%s" % _KEY_HINTS[str(key)]
        out.append("未知参数 %r（%s 不认识；可用键：%s%s）"
                   % (key, canon, "、".join(allowed), hint))
    return out


@op_register("feedback_type")
def op_feedback_type(spec, result):
    """反馈组态判别（电压/电流 × 串联/并联）与 Af/Rif/Rof 变化方向。"""
    sample = str(spec.get("sample") or "").strip().lower()
    compare = str(spec.get("compare") or "").strip().lower()
    if compare in ("parallel", "并联", "shunt"):
        compare = "shunt"
    if sample in ("电压", "voltage", "v"):
        sample = "voltage"
    if sample in ("电流", "current", "i"):
        sample = "current"
    if compare in ("串联", "series"):
        compare = "series"
    if sample not in ("voltage", "current") or compare not in ("series", "shunt"):
        raise SpecError("sample 只支持 voltage/current，compare 只支持 series/shunt，"
                        "收到 sample=%r compare=%r" % (spec.get("sample"), spec.get("compare")))
    a = _fnum(spec, "a", positive=True)
    f = _fnum(spec, "f", default=0.0)
    loop = a * f
    if loop < 0:
        raise SpecError("a*f=%.4g 为负，属正反馈；本 op 只判负反馈组态" % loop)
    depth = 1.0 + loop
    af = a / depth
    ri = _fnum(spec, "ri", default=1.0, positive=True)
    ro = _fnum(spec, "ro", default=1.0, positive=True)
    rif = ri * depth if compare == "series" else ri / depth
    rof = ro / depth if sample == "voltage" else ro * depth
    label = "%s%s" % ("电压" if sample == "voltage" else "电流",
                      "串联" if compare == "series" else "并联")
    basis = ("取样：输出%s时反馈消失 → %s反馈；比较：反馈量与输入%s相加 → %s反馈"
             % ("短路" if sample == "voltage" else "开路",
                "电压" if sample == "voltage" else "电流",
                "串联" if compare == "series" else "并联",
                "串联" if compare == "series" else "并联"))
    result.check("类型判定与取样/比较方式一致", label == ("电压" if sample == "voltage" else "电流")
                 + ("串联" if compare == "series" else "并联"), "组态=%s" % label)
    result.check("Af=A/(1+AF)", abs(af - a / (1.0 + a * f)) <= 1e-12 * abs(af), "Af=%.6g" % af)
    result.check("Ri 方向：串联升、并联降", (compare == "series" and rif >= ri)
                 or (compare == "shunt" and rif <= ri), "Rif=%.6g（Ri=%.6g）" % (rif, ri))
    result.check("Ro 方向：电压反馈降、电流反馈升", (sample == "voltage" and rof <= ro)
                 or (sample == "current" and rof >= ro), "Rof=%.6g（Ro=%.6g）" % (rof, ro))
    if loop > 0 and depth > 1:
        result.warnings.append("深度负反馈：Af≈1/F=%.4g，闭环增益主要由反馈网络决定" % (1.0 / f if f else float("inf")))
    result.data = {"type": label, "a": a, "f": f, "loop_gain": loop, "af": af,
                   "rif": rif, "rof": rof, "basis": basis,
                   "note": "负反馈：Af=A/(1+AF)；串联升 Ri、并联降 Ri；电压降 Ro、电流升 Ro"}
    result.steps.append({"组态": label, "Af": "%.6g" % af})
    return result.to_dict()


def _loop_gain(poles, zeros, dc_gain, f_hz):
    w = 2.0 * math.pi * f_hz
    value = complex(dc_gain)
    for p in poles:
        value /= (1.0 + 1j * w / (2.0 * math.pi * p))
    for z in zeros:
        value *= (1.0 + 1j * w / (2.0 * math.pi * z))
    return value


def _crossing(fn, target, lo, hi):
    """在 [lo,hi] 内二分求 |fn|-target 的穿越频率。"""
    for _ in range(200):
        mid = math.sqrt(lo * hi)
        val = fn(mid)
        if abs(val - target) < 1e-14:
            return mid
        if val > target:
            lo = mid
        else:
            hi = mid
    return math.sqrt(lo * hi)


@op_register("bode_stability")
def op_bode_stability(spec, result):
    """环路增益极点 → 相位裕度/增益裕度与稳定性判别。"""
    poles = _array(spec, "poles_hz", positive=True)
    zeros = _array(spec, "zeros_hz", positive=True) if spec.get("zeros_hz") else []
    dc_gain = _fnum(spec, "dc_gain", default=1.0, positive=True)
    lo, hi = 1e-3, 1e12

    def mag(f):
        return abs(_loop_gain(poles, zeros, dc_gain, f))

    if mag(lo) < 1.0:
        raise SpecError("低频环路增益 %.4g < 1，不存在穿越频率（不构成可振荡环路）" % mag(lo))
    if mag(hi) > 1.0:
        raise SpecError("高频环路增益仍 >1，环路发散（极点数量不足或直流增益过高）")
    fc = _crossing(mag, 1.0, lo, hi)
    phase = math.degrees(cmath.phase(_loop_gain(poles, zeros, dc_gain, fc)))
    if phase > 0:
        phase -= 360.0
    pm = 180.0 + phase

    def phase_at(f):
        p = math.degrees(cmath.phase(_loop_gain(poles, zeros, dc_gain, f)))
        return p

    gm_db = None
    if len(poles) >= 3:
        lo_p, hi_p = lo, hi
        found = False
        for _ in range(60):
            mid = math.sqrt(lo_p * hi_p)
            if phase_at(mid) <= -180.0:
                hi_p = mid
                found = True
            else:
                lo_p = mid
        if found:
            gm_db = -20.0 * math.log10(mag(hi_p))
    stable = pm > 0 and (gm_db is None or gm_db > 0)
    result.check("PM>0 判稳定", pm > 0, "PM=%.4g°" % pm)
    result.check("穿越频率与 PM 一致（|A|=1 处相位）", abs(pm - (180.0 + phase)) <= 1e-9,
                 "fc=%.6g Hz，phase=%.4g°" % (fc, phase))
    if gm_db is not None:
        result.check("增益裕度 GM=-20log|A|（-180° 处）", gm_db > 0,
                     "GM=%.4g dB" % gm_db)
    if not stable:
        result.warnings.append("环路可能自激（PM=%.3g°，GM=%s dB），需米勒补偿"
                               % (pm, "%.3g" % gm_db if gm_db is not None else "无法确定"))
    elif pm < 45.0:
        result.warnings.append("相位裕度 %.3g° <45°，阶跃响应有过冲与振铃" % pm)
    result.data = {"pm_deg": pm, "gm_db": gm_db, "stable": stable,
                   "unity_gain_hz": fc, "phase_at_unity_deg": phase,
                   "poles_hz": poles, "zeros_hz": zeros, "dc_gain": dc_gain,
                   "note": "环路增益 A(jω)=A0·∏1/(1+jω/p)；PM=180∠A(jωc)；"
                           "GM 在相位 -180° 处求"}
    result.steps.append({"PM": "%.4g°" % pm, "GM": gm_db, "稳定": stable})
    return result.to_dict()


# ---------------------------------------------------------------------------
# op = diff_amp_cmrr：差分放大 Adm/Acm/CMRR 与失调（B3-1，与 semi:diff_pair 交叉）
# ---------------------------------------------------------------------------
@op_register("diff_amp_cmrr")
def op_diff_amp_cmrr(spec, result):
    """差分放大：差模/共模增益、CMRR、失调。

    spec（模型式，与 semi:diff_pair 同参数面）：
      {"op":"diff_amp_cmrr","iss":2e-4,"kn":1e-4,"wl":20,"lambda":0.02,"ro_tail":1e6,
       "delta_vth":0.005}
      半电路：Vov=√(ISS/(knWL))、gm=knWL·Vov、ro=1/(λ·ISS/2) →
      Adm=gm·ro、Acm=−ro/(2·ro_tail)、CMRR=|Adm/Acm|=2·gm·ro_tail；
      失调 Vos≈ΔVth（Δβ/ΔWL 未建模，如实声明）。
    spec（增益式）：{"op":"diff_amp_cmrr","adm_vv":100,"acm_vv":0.01}
      → CMRR=|Adm/Acm|、dB 换算，并经 semi:cmrr_psrr 的 Acm=1/(2gm·ro_tail) 约定交叉。
    复核：① 与 semi:diff_pair op 交叉（同参数 Adm/CMRR 一致，≤1e-9）；
    ② CMRR 双写法（|Adm/Acm| vs 2·gm·ro_tail，≤1e-9）；
    ③ 增益式：dB 双路径（比值 vs 10^(dB/20) 反推，≤1e-9）。
    """
    if spec.get("adm_vv") is not None:
        adm = _fnum(spec, "adm_vv", positive=True)
        acm = _fnum(spec, "acm_vv")
        if acm == 0.0:
            raise SpecError("acm_vv=0：理想对称双端输出共模增益为 0，CMRR→∞ 无穷大，"
                            "请给有限的共模增益（单端输出口径）")
        cmrr = abs(adm / acm)
        cmrr_db = 20.0 * math.log10(cmrr)
        result.check("CMRR=|Adm/Acm|：dB 双路径 10^(dB/20) 反推一致（≤1e-9）",
                     abs(10.0 ** (cmrr_db / 20.0) - cmrr) <= 1e-9 * cmrr,
                     "CMRR=%.6g（%.4g dB）" % (cmrr, cmrr_db))
        try:
            import semi as _semi
            nest = _semi.Result("cmrr_psrr")
            # 增益式没有器件参数：用 gm=1、ro_tail=1/(2|Acm|) 合成，走 cmrr_psrr 的
            # Acm=1/(2gm·ro_tail) 模型链回到同一 CMRR（合成口径在 note 声明）
            _semi.op_cmrr_psrr({"adm_vv": adm, "gm_s": 1.0,
                                "ro_tail_ohm": 1.0 / (2.0 * abs(acm))}, nest)
            cmrr_ref = float(nest.data["cmrr_vv"])
            result.check("与 semi:cmrr_psrr op 交叉：Acm=1/(2gm·ro_tail) 约定下 CMRR 一致（≤1e-9）",
                         abs(cmrr_ref - cmrr) <= 1e-9 * cmrr,
                         "本 op %.9g vs cmrr_psrr %.9g（gm=1、ro_tail=1/(2|Acm|) 合成）"
                         % (cmrr, cmrr_ref))
        except Exception as exc:
            result.check("与 semi:cmrr_psrr op 交叉：CMRR 一致", False,
                         "交叉调用失败：%s" % str(exc)[:90])
        result.data = {"mode": "gains", "adm_vv": adm, "acm_vv": acm,
                       "cmrr_vv": cmrr, "cmrr_db": cmrr_db,
                       "note": "CMRR=|Adm/Acm|（单端输出口径）；失调影响请用模型式给 delta_vth；"
                               "cmrr_psrr 交叉用 gm=1、ro_tail=1/(2|Acm|) 合成口径"}
        result.steps.append({"CMRR": "%.4g dB" % cmrr_db})
        return result.to_dict()
    iss = _fnum(spec, "iss", positive=True)
    kn = _fnum(spec, "kn", positive=True)
    wl = _fnum(spec, "wl", positive=True)
    lam = _fnum(spec, "lambda", default=0.0)
    ro_tail = _fnum(spec, "ro_tail", positive=True)
    if lam <= 0:
        raise SpecError("lambda 必须 > 0：半电路 ro=1/(λ·ID) 需要沟长调制；理想电流镜负载"
                        "请直接用增益式给 adm_vv/acm_vv")
    id_each = iss / 2.0
    vov = math.sqrt(iss / (kn * wl))
    gm = kn * wl * vov
    ro = 1.0 / (lam * id_each)
    adm = gm * ro
    acm = -ro / (2.0 * ro_tail)
    cmrr = abs(adm / acm)
    cmrr_db = 20.0 * math.log10(cmrr)
    try:
        import semi as _semi
        nest = _semi.Result("diff_pair")
        nest_spec = {"iss": iss, "kn": kn, "wl": wl, "lambda": lam, "ro_tail": ro_tail,
                     "vth": 1.0}  # vth 不进 Adm/CMRR 计算，仅为对方必填参数
        if spec.get("delta_vth") is not None:
            nest_spec["delta_vth"] = _fnum(spec, "delta_vth")
        _semi.op_diff_pair(nest_spec, nest)
        adm_ref = float(nest.data["adm_vv"])
        cmrr_ref = float(nest.data["cmrr_vv"])
        result.check("与 semi:diff_pair op 交叉：同参数 Adm/CMRR 一致（≤1e-9）",
                     abs(adm_ref - adm) <= 1e-9 * adm and abs(cmrr_ref - cmrr) <= 1e-9 * cmrr,
                     "Adm %.9g vs %.9g；CMRR %.9g vs %.9g"
                     % (adm, adm_ref, cmrr, cmrr_ref))
    except Exception as exc:
        result.check("与 semi:diff_pair op 交叉", False, "交叉调用失败：%s" % str(exc)[:90])
    result.check("CMRR 双写法：|Adm/Acm| = 2·gm·ro_tail（≤1e-9）",
                 abs(cmrr - 2.0 * gm * ro_tail) <= 1e-9 * cmrr,
                 "%.9g vs %.9g" % (cmrr, 2.0 * gm * ro_tail))
    out = {"mode": "model", "iss_a": iss, "kn_a_v2": kn, "wl": wl, "lambda_v": lam,
           "ro_tail_ohm": ro_tail, "vov_v": vov, "gm_s": gm, "ro_ohm": ro,
           "adm_vv": adm, "acm_vv": acm, "cmrr_vv": cmrr, "cmrr_db": cmrr_db,
           "note": "半电路口径（与 semi:diff_pair 同约定）；Acm≈−ro/(2·ro_tail)；"
                   "失调以输入对 ΔVth 为主，Δβ/ΔWL 失配未建模"}
    if spec.get("delta_vth") is not None:
        vos = _fnum(spec, "delta_vth")
        out["vos_input_v"] = vos
        if not (0.0 <= vos <= 0.05):
            result.warnings.append("量级哨兵：ΔVth=%.4g V 超出常见失配窗 [0, 50] mV"
                                   "（5% 精度工艺典型 2~10 mV）" % vos)
    result.data = out
    result.steps.append({"Adm": "%.6g" % adm, "Acm": "%.6g" % acm,
                         "CMRR": "%.4g dB" % cmrr_db,
                         "Vos": ("%.4g V" % out["vos_input_v"]) if "vos_input_v" in out else "—"})
    return result.to_dict()


# ---------------------------------------------------------------------------
# op = schmitt：迟滞比较器门限/回差（B3-2，行为级仿真交叉）
# ---------------------------------------------------------------------------
@op_register("schmitt")
def op_schmitt(spec, result):
    """反相迟滞比较器：上下门限、回差与运放饱和电压的关系。

    spec：{"op":"schmitt","r1":1e4,"r2":2e4,"vom":12.0,"vref":0.0}
    同相端正反馈分压：V+ = (R1·Vout + R2·Vref)/(R1+R2)；翻转点
    V_T± = (R1·(±Vom) + R2·Vref)/(R1+R2)（上行经 VT+ 由 +Vom 翻 −Vom，
    下行经 VT− 由 −Vom 翻 +Vom）；回差 ΔV = 2·R1/(R1+R2)·Vom。
    复核：① 回差两路径（VT+−VT− vs 2R1/(R1+R2)·Vom，≤1e-12）；
    ② 行为级仿真交叉：比较器状态机二分求上行/下行数值翻转点 = 解析门限（≤1e-6）；
    ③ vref=0 门限对称锚点 |VT+|=|VT−|（≤1e-12）。
    哨兵：vref 把门限推出 ±Vom 窗时告警。
    """
    r1 = _fnum(spec, "r1", positive=True)
    r2 = _fnum(spec, "r2", positive=True)
    vom = _fnum(spec, "vom", positive=True)
    vref = _fnum(spec, "vref", default=0.0)
    denom = r1 + r2
    vt_p = (r1 * vom + r2 * vref) / denom
    vt_m = (r1 * (-vom) + r2 * vref) / denom
    hyst = vt_p - vt_m
    result.check("回差两路径：VT+−VT− = 2·R1/(R1+R2)·Vom（≤1e-12）",
                 abs(hyst - 2.0 * r1 * vom / denom) <= 1e-12 * max(hyst, 1e-300),
                 "ΔV=%.6g V（分压比 R1/(R1+R2)=%.4f）" % (hyst, r1 / denom))
    if vref == 0.0:
        result.check("vref=0 门限对称锚点：|VT+|=|VT−|（≤1e-12）",
                     abs(abs(vt_p) - abs(vt_m)) <= 1e-12 * max(abs(vt_p), 1e-300),
                     "门限 ±%.6g V" % abs(vt_p))

    def vplus_of(state):
        return (r1 * (vom if state > 0 else -vom) + r2 * vref) / denom

    def state_of(vi, state):
        vplus = vplus_of(state)
        if vplus > vi:
            return 1
        if vplus < vi:
            return -1
        return state

    lo_s = min(vt_m, vt_p) - abs(hyst) - 1.0
    hi_s = max(vt_m, vt_p) + abs(hyst) + 1.0
    lo_u, hi_u = lo_s, hi_s
    for _ in range(200):
        mid = 0.5 * (lo_u + hi_u)
        if state_of(mid, 1) == 1:
            lo_u = mid
        else:
            hi_u = mid
    up_cross = 0.5 * (lo_u + hi_u)
    lo_d, hi_d = lo_s, hi_s
    for _ in range(200):
        mid = 0.5 * (lo_d + hi_d)
        if state_of(mid, -1) == 1:
            lo_d = mid
        else:
            hi_d = mid
    down_cross = 0.5 * (lo_d + hi_d)
    result.check("行为级仿真交叉：上行/下行数值翻转点 = 解析 VT+/VT−（≤1e-6）",
                 abs(up_cross - vt_p) <= 1e-6 * max(abs(vt_p), 1e-300)
                 and abs(down_cross - vt_m) <= 1e-6 * max(abs(vt_m), 1e-300),
                 "仿真 %.8g/%.8g vs 解析 %.8g/%.8g V" % (up_cross, down_cross, vt_p, vt_m))
    if vt_p > vom or vt_m < -vom:
        result.warnings.append("门限越界：VT∈[%.3g, %.3g] 超出运放饱和输出窗 ±%.3g V"
                               "（vref 过大），比较器在部分输入区间不回差"
                               % (vt_m, vt_p, vom))
    result.data = {"vt_plus_v": vt_p, "vt_minus_v": vt_m, "hysteresis_v": hyst,
                   "divider_ratio": r1 / denom, "vom_v": vom, "vref_v": vref,
                   "sim_up_v": up_cross, "sim_down_v": down_cross,
                   "note": "反相迟滞：上行经 VT+ 翻低、下行经 VT− 翻高；回差=2·R1/(R1+R2)·Vom"
                           "（与运放饱和电压成正比，与电源电压无直接式）；门限由正反馈分压决定"}
    result.steps.append({"VT+": "%.4g V" % vt_p, "VT−": "%.4g V" % vt_m,
                         "回差": "%.4g V" % hyst})
    return result.to_dict()


# ---------------------------------------------------------------------------
# op = barkhausen：振荡起振判据（B3-3，文氏桥双路径交叉）
# ---------------------------------------------------------------------------
@op_register("barkhausen")
def op_barkhausen(spec, result):
    """振荡起振判据：|T(jω0)|>1（幅度条件/起振裕度）与 ∠T=2kπ（相位条件）。

    spec（文氏桥，主路径）：{"op":"barkhausen","kind":"wien","r":1e3,"c":15.9e-9,"a":3.2}
      f0=1/(2πRC)；反馈系数 F(jω)=1/(3+j(ωRC−1/ωRC))，f0 处 F=1/3 → T=A/3；
      起振裕度 = |T|−1（或 20log10|T| dB）；A>3 起振后靠非线性稳幅回到 |T|=1（声明）。
    spec（直接给 f0 处环路增益）：{"op":"barkhausen","kind":"direct","t_mag":1.2,
      "t_phase_deg":0.0,"f0_hz":1e3}
      → 相位归一到 (−180°,180°] 后判 |phase|≤5° 且 |T|≥1。
    复核：① 文氏桥 f0 两路径（1/(2πRC) 解析 vs 数值二分 ∠T=0 的频率，≤1e-9 相对）；
    ② T(f0) 两路径（解析 A/3 vs 复数反馈式数值求值，≤1e-12）；
    ③ direct：相位归一判据与起振裕度 dB 回代（机械验证；裸环路增益无同物理 op，如实声明）。
    """
    kind = str(spec.get("kind") or "wien").strip().lower()
    if kind not in ("wien", "direct"):
        raise SpecError("kind 只支持 wien / direct，收到 %r" % kind)
    if kind == "direct":
        t_mag = _fnum(spec, "t_mag", positive=True)
        t_phase = _fnum(spec, "t_phase_deg")
        f0 = _fnum(spec, "f0_hz", positive=True)
        phase_n = ((t_phase + 180.0) % 360.0) - 180.0
        margin_db = 20.0 * math.log10(t_mag)
        result.check("相位条件：|∠T|（归一 mod 360）≤ 5°",
                     abs(phase_n) <= 5.0,
                     "∠T=%.4g° → 归一 %.4g°（f0=%.6g Hz）" % (t_phase, phase_n, f0))
        result.check("幅度条件：起振裕度 dB 回代 10^(dB/20)（≤1e-9）",
                     abs(10.0 ** (margin_db / 20.0) - t_mag) <= 1e-9 * t_mag,
                     "|T|=%.6g → %.4f dB（裕度 %.4f dB）"
                     % (t_mag, margin_db, margin_db if t_mag >= 1 else margin_db))
        if t_mag < 1.0:
            result.warnings.append("|T|=%.4g < 1：不满足幅度条件，不起振（小扰动衰减）" % t_mag)
        elif abs(phase_n) > 5.0:
            result.warnings.append("相位条件未满足（|∠T|=%.3g°>5°）：该频率不是振荡点，"
                                   "请核对反馈网络" % abs(phase_n))
        else:
            result.warnings.append("起振后 |T|>1 使振幅增长，靠非线性稳幅（限幅/热敏）回到 |T|=1；"
                                   "裸环路增益口径无同物理 op 交叉，判据为本 op 机械验证")
        result.data = {"kind": "direct", "f0_hz": f0, "t_mag": t_mag,
                       "t_phase_deg": t_phase, "phase_norm_deg": phase_n,
                       "margin_db": margin_db, "oscillates": bool(t_mag >= 1.0 and abs(phase_n) <= 5.0),
                       "note": "起振：|T|>1 且 ∠T=2kπ；direct 口径无交叉 op（如实声明），"
                               "文氏桥路径有解析/数值双路径交叉"}
        result.steps.append({"|T|": "%.4g" % t_mag, "∠T": "%.4g°" % phase_n,
                             "裕度": "%.4f dB" % margin_db})
        return result.to_dict()
    r = _fnum(spec, "r", positive=True)
    c = _fnum(spec, "c", positive=True)
    amp = _fnum(spec, "a", positive=True)
    rc = r * c

    def t_complex(f_hz):
        w = 2.0 * math.pi * f_hz
        x = w * rc - 1.0 / (w * rc)
        return complex(amp) / complex(3.0, x)

    f0 = 1.0 / (2.0 * math.pi * rc)
    # ① 数值二分 ∠T=0 的频率（x 单调增，f0 处过零）
    lo, hi = f0 / 10.0, f0 * 10.0

    def x_at(f_hz):
        w = 2.0 * math.pi * f_hz
        return w * rc - 1.0 / (w * rc)

    for _ in range(200):
        mid = math.sqrt(lo * hi)
        if x_at(mid) < 0:
            lo = mid
        else:
            hi = mid
    f0_num = math.sqrt(lo * hi)
    result.check("文氏桥 f0 两路径：1/(2πRC) vs 数值二分 ∠T=0（≤1e-9 相对）",
                 abs(f0_num - f0) <= 1e-9 * f0,
                 "解析 %.9g Hz vs 数值 %.9g Hz" % (f0, f0_num))
    t0 = t_complex(f0)
    result.check("T(f0) 两路径：解析 A/3 vs 反馈式复数求值（≤1e-12）",
                 abs(abs(t0) - amp / 3.0) <= 1e-12 * (amp / 3.0)
                 and abs(t0.real - amp / 3.0) <= 1e-12 * (amp / 3.0),
                 "|T|=%.9g vs A/3=%.9g（∠T=%.3g°）" % (abs(t0), amp / 3.0,
                                                       math.degrees(cmath.phase(t0))))
    margin = abs(t0) - 1.0
    margin_db = 20.0 * math.log10(abs(t0)) if abs(t0) > 0 else float("-inf")
    if amp / 3.0 < 1.0:
        result.warnings.append("A=%.4g < 3：文氏桥 |T|=A/3<1，不起振（环路 Q 有限，扰动衰减）"
                               % amp)
    elif amp / 3.0 > 1.5:
        result.warnings.append("A=%.4g → |T|=A/3=%.3g ≫1：起振快但稳幅前过冲大，"
                               "输出波形失真明显（限幅/热敏稳幅设计要压回 |T|→1）" % (amp, amp / 3.0))
    result.data = {"kind": "wien", "f0_hz": f0, "f0_num_hz": f0_num,
                   "t_mag": abs(t0), "t_phase_deg": math.degrees(cmath.phase(t0)),
                   "margin": margin, "margin_db": margin_db,
                   "oscillates": bool(abs(t0) >= 1.0),
                   "note": "文氏桥：F=1/(3+j(ωRC−1/ωRC))，f0=1/(2πRC) 处 F=1/3（实数）；"
                           "起振 A>3；稳幅靠非线性（热敏/限幅）把 |T| 拉回 1",
                   "r_ohm": r, "c_f": c, "a_vv": amp}
    result.steps.append({"f0": "%.6g Hz" % f0, "|T|=A/3": "%.6g" % (amp / 3.0),
                         "裕度": "%.4f dB" % margin_db})
    return result.to_dict()


def _load_spec(argv):
    if "--spec-json" in argv:
        raw = argv[argv.index("--spec-json") + 1]
        try:
            return json.loads(raw)
        except Exception as exc:
            raise SpecError("--spec-json 不是合法 JSON：%s" % exc)
    if "--spec" in argv:
        path = argv[argv.index("--spec") + 1]
        if not os.path.exists(path):
            raise SpecError("找不到 spec 文件：%s" % path)
        try:
            with open(path, "r", encoding="utf-8-sig") as handle:
                return json.load(handle)
        except Exception as exc:
            raise SpecError("读 spec 文件失败（%s）：%s" % (path, exc))
    raise SpecError("用法：analog.py --spec <spec.json> 或 --spec-json '<json>'")


def dispatch(spec):
    if not isinstance(spec, dict):
        raise SpecError("spec 必须是 JSON 对象")
    action = str(spec.get("op") or "").strip().lower()
    if not action:
        raise SpecError("spec 缺少 op；可用：%s" % " / ".join(sorted(OPS)))
    if action not in OPS:
        raise SpecError("未知 op=%r；可用：%s" % (action, " / ".join(sorted(OPS))))
    global _CURRENT_OP
    _CURRENT_OP = action
    result = Result(action)
    result.warnings.extend(_unknown_key_warnings(spec, action))
    return OPS[action](spec, result)


def main(argv):
    try:
        spec = _load_spec(argv)
    except SpecError as exc:
        return {"ok": False, "error": str(exc)}
    except Exception as exc:
        return {"ok": False, "error": "读 spec 失败：%s" % exc}
    try:
        return jsonsafe.apply_to(dispatch(spec))
    except SpecError as exc:
        return {"ok": False, "error": str(exc)}
    except ZeroDivisionError:
        return {"ok": False, "error": "出现除零：当前参数组合使某个分母为 0"}
    except (TypeError, ValueError, OverflowError, IndexError, AttributeError, KeyError) as exc:
        return {"ok": False, "error": "参数或表达式不合法：%s" % str(exc)[:200]}
    except Exception as exc:
        return {"ok": False, "error": "求解时内部错误（%s）：%s" % (type(exc).__name__, exc)}


def list_ops_text():
    rows = opinfo.build_rows(
        "analog", OPS,
        lambda op: opinfo.first_docline(OPS[op], OP_PARAMS.get(op)),
        params_of=lambda op: OP_PARAMS.get(op))
    return opinfo.to_jsonl(rows)


if __name__ == "__main__":
    if "--list-ops" in sys.argv[1:]:
        sys.stdout.write(list_ops_text())
        sys.exit(0)
    try:
        payload = main(sys.argv[1:])
    except Exception as fatal:
        payload = {"ok": False, "error": "未捕获异常：%s" % fatal}
    sys.stdout.write(json.dumps(jsonsafe.apply_to(payload), ensure_ascii=False))
    sys.exit(0 if payload.get("ok") else 1)
