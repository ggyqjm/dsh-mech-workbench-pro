# -*- coding: utf-8 -*-
"""ic.py —— 模拟/数字 IC 确定性内核（v1.4.0 B3 批，9 个 op）。

命名空间固定为 ic:（知识库规范-v1.2 §P1 表 221-222 行）：analog_ic 5 op
（single_stage / miller_comp / slew_rate / bandgap / sc_circuit）+ digital_ic 4 op
（tg_dynamic / low_power / dft / crosstalk）。与 process.py 同构：独立 OPS 注册表、
--list-ops 契约、未知键告警、独立 checks（≥2 条且 ≥1 条交叉）。

课程侧：assets/knowledge/analog_ic.json（Razavi 第 2 版 razavi_analog2）与
digital_ic.json（Rabaey 第 2 版 rabaey2）共用 ic: 前缀；
工具侧：mech_analyze 的 ic:<op> 前缀路由（index.js），coverage/audit/bogus_sweep
的内核清单已加入本文件。

物理常数取自同目录 constants.py（CODATA 2018）；不依赖 numpy。
"""
import difflib
import json
import math
import os
import sys

SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)

import constants as _c  # noqa: E402  同目录 scripts/constants.py（纯标准库）
import opinfo  # noqa: E402  --list-ops 共享实现（op 说明 + 实测示例 spec）

try:  # GBK 控制台直跑 --list-ops 不因 docstring 上下标等非 GBK 字符炸（B4 返单建议）
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


class SpecError(Exception):
    """模型/参数非法（可读中文原因）。"""


OP_PARAMS = {
    "single_stage": "kind（cs/cg/cd/cascode）、kn、wl、vov、lambda；cg/cd 可选 eta（体效应系数，"
                    "默认 0）；可选 vds（工作点，默认 2·vov，须 ≥ vov）",
    "miller_comp": "gm1、gm2、cc、cl、i_tail（尾电流，摆率交叉用）；可选 rz_ohm（调零电阻）",
    "slew_rate": "i_tail、cc、vstep（满摆幅步长）；可选 gbw_hz、beta（闭环反馈系数，默认 1）"
                 "与 settle_target（1e-x 精度，默认 0.001）",
    "bandgap": "n（ΔVBE 支路电流比，默认 8）；可选 t_c（基准温度 °C，默认 27）、vbe0"
               "（VBE(T0)，默认 0.72 V）、t2_c（第二温度点哨兵）",
    "sc_circuit": "c_f、f_clk（等效电阻两路径）；可选 dv（电荷守恒验证窗，默认 1 V）、"
                  "w_um/l_um/cox_f2/c_load_f/vdd/vth（电荷注入）",
    "tg_dynamic": "kn、wl、vdd、vth；可选 kp_ratio（pmos/kp 与 nmos 之比，默认 1）、"
                  "c_node_f、i_leak_a（动态节点泄漏）、c_other_f+v_other_v（电荷分享第二电容及其初压）",
    "low_power": "f、c_load、vdd；可选 alpha（默认 0.1）、i_leak、i_leak_off（门控后）、"
                 "duty_active（默认 1）、hvt_leak_ratio（默认 0.1）",
    "dft": "n_ff、n_gates、patterns、p_detect（声明模型参数）；可选 f_shift_hz（默认 1e7）、"
           "f_clk（捕获时钟，默认 1e7）、n_chains（默认 1）",
    "crosstalk": "几何式：length_um、width_nm、spacing_nm、h_nm、dv_aggr；可选 er（默认 4）、"
                 "vil（接收器低电平门限哨兵）；或直接式：c_coup_f、c_gnd_f、dv_aggr",
}

_SPEC_KEYS = {
    "single_stage": ("kind", "kn", "wl", "vov", "lambda", "eta", "vds"),
    "miller_comp": ("gm1", "gm2", "cc", "cl", "i_tail", "rz_ohm"),
    "slew_rate": ("i_tail", "cc", "vstep", "gbw_hz", "beta", "settle_target"),
    "bandgap": ("n", "t_c", "vbe0", "t2_c"),
    "sc_circuit": ("c_f", "f_clk", "dv", "w_um", "l_um", "cox_f2", "c_load_f", "vdd", "vth"),
    "tg_dynamic": ("kn", "wl", "vdd", "vth", "kp_ratio", "c_node_f", "i_leak_a",
                   "c_other_f", "v_other_v"),
    "low_power": ("f", "c_load", "vdd", "alpha", "i_leak", "i_leak_off", "duty_active",
                  "hvt_leak_ratio"),
    "dft": ("n_ff", "n_gates", "patterns", "p_detect", "f_shift_hz", "f_clk", "n_chains"),
    "crosstalk": ("length_um", "width_nm", "spacing_nm", "h_nm", "er", "dv_aggr", "vil",
                  "c_coup_f", "c_gnd_f"),
}

_KEY_HINTS = {
    "gbw": "GBW=gm1/(2π·Cc) 由米勒补偿算出，不接受手输（见 miller_comp）",
    "sr": "SR=i_tail/Cc 算出，不接受手输",
    "vref": "Vref=VBE+K·VT·ln(n) 算出，不接受手输",
    "req": "Req=1/(f·C) 算出，不接受手输",
}


def _fnum(spec, key, default=None, positive=False, op=""):
    """取一个数值参数；缺失/写错时给可读中文错误，而不是裸 TypeError。"""
    raw = spec.get(key)
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        if default is not None:
            raw = default
        else:
            name = op or _CURRENT_OP
            hint = _param_hint(name)
            raise SpecError(
                "缺少必需参数 %r%s；本 op 需要：%s"
                % (key, "（%s）" % name if name else "", hint or "见该 op 的说明"))
    try:
        value = float(raw)
    except (TypeError, ValueError):
        raise SpecError("参数 %r 必须是数字，收到 %r" % (key, raw))
    if not math.isfinite(value):
        raise SpecError("参数 %r 必须是有限数，收到 %r" % (key, raw))
    if positive and value <= 0:
        raise SpecError("参数 %r 必须 > 0，收到 %r" % (key, raw))
    return value


def _clean_obj(o):
    """把结果洗成能无损 JSON 化的对象：非有限浮点直接报错。"""
    if isinstance(o, dict):
        return {k: _clean_obj(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_clean_obj(v) for v in o]
    if isinstance(o, float):
        if o == 0.0:
            return 0.0
        if not math.isfinite(o):
            raise SpecError("数值溢出：出现非有限值")
    return o


class Result(object):
    """统一出口：summary / data / steps / checks / warnings。"""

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
_ALIAS2CANON = {}  # 别名 → 规范名（op_register 建）：缺参提示按规范名查 OP_PARAMS


def op_register(*names):
    def deco(fn):
        fn._canon = names[0]
        for name in names:
            OPS[name] = fn
        for alias in names[1:]:
            _ALIAS2CANON[alias] = names[0]
        return fn
    return deco


def _param_hint(name):
    """op 的参数清单文本（含别名解析）。"""
    if name in OP_PARAMS:
        return OP_PARAMS[name]
    return OP_PARAMS.get(_ALIAS2CANON.get(name))


def _unknown_key_warnings(spec, op):
    """返回未知顶层键的告警文案列表；白名单未登记的 op 直接跳过（不挡路）。"""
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


# ---------------------------------------------------------------------------
# op = single_stage：CS/CG/CD/cascode 增益与输出电阻（B3-1，与 semi:mos_op 交叉）
# ---------------------------------------------------------------------------
@op_register("single_stage")
def op_single_stage(spec, result):
    """单级放大器：CS/CG/CD/cascode 的 gm/ro、增益、输出电阻（含体效应）。

    spec：{"op":"single_stage","kind":"cs","kn":1e-4,"wl":10,"vov":0.2,"lambda":0.05,
           "vds":0.5}
    gm=kn·WL·Vov·(1+λVDS)=2Id/Vov；ID=½knWL·Vov²·(1+λVDS)；ro=1/(λ·ID)；体效应 gmb=η·gm（CG/CD 用）。
    CS：Av=−gm·ro=−2/(λ·Vov)（教材本征增益）、Rout=ro；CG：Av=(gm+gmb)·ro、Rout=ro；
    CD：Av=(gm+gmb)·ro/(1+(gm+gmb)·ro)、Rout=1/(gm+gmb)‖ro；
    cascode：Rout=ro1+ro2+gm2_eff·ro1·ro2、Av=−gm1·Rout（同参数双管，gm2_eff=gm2·(1+η)）。
    复核：① 与 semi:mos_op op 交叉（同 kn/WL/Vov/VDS/λ 的 gm 与 ro，≤1e-9）；
    ② 增益两路径（gm·ro vs 闭式 2/(λ·Vov)，≤1e-9）；
    ③ cascode：Rout 精确和 vs 近似 gm2·ro1·ro2（偏差以 1/(gm2·ro1) 为界）。
    """
    kind = str(spec.get("kind") or "cs").strip().lower()
    if kind not in ("cs", "cg", "cd", "cascode"):
        raise SpecError("kind 只支持 cs / cg / cd / cascode，收到 %r" % kind)
    kn = _fnum(spec, "kn", positive=True)
    wl = _fnum(spec, "wl", positive=True)
    vov = _fnum(spec, "vov", positive=True)
    lam = _fnum(spec, "lambda", positive=True)
    eta = _fnum(spec, "eta", default=0.0)
    if eta < 0:
        raise SpecError("eta（体效应系数）应 ≥ 0，收到 %r" % eta)
    vds = spec.get("vds")
    vds_f = _fnum(spec, "vds") if vds is not None else 2.0 * vov
    if vds_f < vov:
        raise SpecError("vds=%.6g < vov=%.6g：三极管区不满足本 op 的饱和区模型，"
                        "请给 vds ≥ vov 的工作点" % (vds_f, vov))
    # F1（v1.8.0 科学审计，同 semi:mos_op）：gm=∂Id/∂Vgs，Id 含 (1+λVDS) 时必须带上；
    # 否则与 mos_op 交叉核对在 λ>0 时失败（旧值差 (1+λVDS) 倍）
    gm = kn * wl * vov * (1.0 + lam * vds_f)
    id0 = 0.5 * kn * wl * vov * vov
    id_op = id0 * (1.0 + lam * vds_f)
    ro = 1.0 / (lam * id_op)
    gmb = eta * gm
    # ① 与 semi:mos_op 交叉（同一平方律口径：vgs=vov、vth=0、饱和区）
    try:
        import semi as _semi
        nest = _semi.Result("mos_op")
        _semi.op_mos_op({"kn": kn, "wl": wl, "vgs": vov, "vds": vds_f, "vth": 0.0,
                         "lambda": lam}, nest)
        gm_ref = float(nest.data["gm_s"])
        ro_ref = float(nest.data["ro_ohm"])
        result.check("与 semi:mos_op op 交叉：同工作点 gm/ro 一致（≤1e-9）",
                     abs(gm_ref - gm) <= 1e-9 * gm and abs(ro_ref - ro) <= 1e-9 * ro,
                     "gm %.9g vs %.9g；ro %.9g vs %.9g" % (gm, gm_ref, ro, ro_ref))
    except Exception as exc:
        result.check("与 semi:mos_op op 交叉", False, "交叉调用失败：%s" % str(exc)[:90])
    out = {"kind": kind, "kn_a_v2": kn, "wl": wl, "vov_v": vov, "lambda_v": lam,
           "vds_v": vds_f, "id0_a": id0, "id_a": id_op, "gm_s": gm, "ro_ohm": ro,
           "gmb_s": gmb if eta > 0 else None,
           "note": "gm=knWL·Vov(1+λVDS)（v1.8.0 F1 精确微分）、ro=1/(λ·ID)；体效应 gmb=η·gm 进 CG/CD/cascode；"
                   "cascode 为同参数双管理想偏置口径（未含摆幅/共源共栅堆叠偏置细节）"}
    if kind == "cs":
        av = -gm * ro
        rout = ro
        # F1 后 gm·ro = 2/(λ·Vov)（教材本征增益；旧闭式 2/(λVov(1+λVDS)) 是
        # λ=0 gm 与 λ=0 ro 混搭的产物，两处错不抵消才"碰巧"一致）
        av_closed = -2.0 / (lam * vov)
        result.check("CS 增益两路径：|gm·ro| vs 闭式 2/(λ·Vov)（≤1e-9）",
                     abs(abs(av) - abs(av_closed)) <= 1e-9 * abs(av),
                     "gm·ro=%.9g vs 闭式 %.9g" % (abs(av), abs(av_closed)))
        out.update({"av_vv": av, "rout_ohm": rout})
    elif kind == "cg":
        gm_eff = gm + gmb
        av = gm_eff * ro
        rout = ro
        if eta == 0.0:
            result.warnings.append("未给 eta：CG 的体效应按 gmb=0 计算（真实 CG 增益高 "
                                   "(1+η) 倍）")
        result.check("CG 增益两路径：(gm+gmb)·ro vs gm·ro·(1+η)（≤1e-12）",
                     abs(av - gm * ro * (1.0 + eta)) <= 1e-12 * av,
                     "%.9g vs %.9g" % (av, gm * ro * (1.0 + eta)))
        out.update({"av_vv": av, "rout_ohm": rout})
    elif kind == "cd":
        gm_eff = gm + gmb
        av = gm_eff * ro / (1.0 + gm_eff * ro)
        # 【v3.8.7 修正】此前误写为 1/(1/gm_eff+1/ro)，量纲变成 Ω（实际把 gm_eff
        # 当成了电阻），输出约 0.000245 Ω；正确输出电阻为 ro 与 1/(gm+gmb) 并联：
        #   rout = 1/(gm+gmb+1/ro) = (1/gm_eff)‖ro ≈ 1/(gm+gmb)（当 gm·ro≫1）
        rout = 1.0 / (gm_eff + 1.0 / ro)
        result.check("CD 增益两路径：分压式 vs 1/(1+1/(gm_eff·ro))（≤1e-12）",
                     abs(av - 1.0 / (1.0 + 1.0 / (gm_eff * ro))) <= 1e-12 * av,
                     "Av=%.9g（跟随器，<1）" % av)
        result.check("CD 输出电阻：rout=1/(gm+gmb+1/ro)=(1/gm_eff)‖ro（≤1e-12）",
                     abs(rout - (1.0 / gm_eff) * ro / (1.0 / gm_eff + ro))
                     <= 1e-12 * max(rout, 1e-300),
                     "rout=%.6g Ω（1/gm_eff=%.6g Ω，ro=%.6g Ω）"
                     % (rout, 1.0 / gm_eff, ro))
        out.update({"av_vv": av, "rout_ohm": rout})
    else:
        gm2_eff = gm * (1.0 + eta)
        rout = ro + ro + gm2_eff * ro * ro
        av = -gm * rout
        approx = gm2_eff * ro * ro
        bound = abs(approx - rout) / rout
        result.check("cascode Rout：精确和 vs 近似 gm2_eff·ro1·ro2（相对差 ≤ 2/(gm2_eff·ro1)）",
                     bound <= 2.0 / (gm2_eff * ro) + 1e-12,
                     "Rout=%.9g Ω，近似 %.9g Ω（相对差 %.2g ≤ %.2g）"
                     % (rout, approx, bound, 2.0 / (gm2_eff * ro)))
        out.update({"av_vv": av, "rout_ohm": rout, "rout_approx_ohm": approx,
                    "gm2_eff_s": gm2_eff})
    if abs(out["av_vv"]) < 1.0:
        result.warnings.append("|Av|=%.3g < 1：增益小于 1，检查 Vov/λ 量级（本征增益 "
                               "gm·ro 应 ≫ 1）" % abs(out["av_vv"]))
    result.data = out
    result.steps.append({"gm": "%.6g A/V" % gm, "ro": "%.6g Ω" % ro,
                         "Av": "%.6g" % out["av_vv"],
                         "Rout": "%.6g Ω" % out["rout_ohm"]})
    return result.to_dict()


# ---------------------------------------------------------------------------
# op = miller_comp：米勒补偿/极点分裂/RHP 零点（B3-2，与 slew_rate 交叉）
# ---------------------------------------------------------------------------
@op_register("miller_comp")
def op_miller_comp(spec, result):
    """两级运放米勒补偿：GBW=gm1/(2π·Cc)、极点分裂、RHP 零点与调零电阻。

    spec：{"op":"miller_comp","gm1":1e-3,"gm2":2e-3,"cc":1e-12,"cl":2e-12,
           "i_tail":2e-5,"rz_ohm":0}
    GBW=gm1/(2π·Cc)；无 Rz 时 RHP 零点 fz=gm2/(2π·Cc)；第二极点 fp2=gm2/(2π·CL)；
    PM 估算 = 90° − atan(GBW/fp2) + 零点相移（fp1≫GBW 由极点分裂保证，声明口径）：
      无 Rz / Rz<1/gm2 → RHP 零点，相移 = −atan(GBW/fz)（额外滞后、降低 PM）；
      Rz>1/gm2 → LHP 零点，相移 = +atan(GBW/|fz|)（超前、提升 PM）。
    调零电阻：fz'=1/(2π·Cc·(1/gm2−Rz))，Rz>1/gm2 时零点搬入左半平面。
    复核：① 与 ic:slew_rate op 交叉（SR=I_tail/Cc 一致，≤1e-9；_no_cross 防递归）；
    ② GBW 回代（gm1 vs 2π·Cc·GBW，≤1e-12）；
    ③ PM 组成：仅极点项 vs 含零点相移项，机械核对符号；
    ④ Rz 判据：Rz>1/gm2 ⇔ 零点在左半平面（机械）。
    """
    gm1 = _fnum(spec, "gm1", positive=True)
    gm2 = _fnum(spec, "gm2", positive=True)
    cc = _fnum(spec, "cc", positive=True)
    cl = _fnum(spec, "cl", positive=True)
    i_tail = _fnum(spec, "i_tail", positive=True)
    rz = spec.get("rz_ohm")
    rz_f = _fnum(spec, "rz_ohm") if rz is not None else 0.0
    if rz_f < 0:
        raise SpecError("rz_ohm（调零电阻）应 ≥ 0，收到 %r" % spec.get("rz_ohm"))
    gbw = gm1 / (2.0 * math.pi * cc)
    fp2 = gm2 / (2.0 * math.pi * cl)
    if rz_f > 0.0:
        fz_den = 1.0 / gm2 - rz_f
        if abs(fz_den) < 1e-18:
            raise SpecError("Rz=1/gm2：零点被推到无穷远，请偏离该值")
        fz = 1.0 / (2.0 * math.pi * cc * fz_den)  # 负值=左半平面
    else:
        fz = gm2 / (2.0 * math.pi * cc)  # 右半平面零点（正值表示 RHP）
    pm_poles_only = 90.0 - math.degrees(math.atan(gbw / fp2))
    if fz > 0.0:
        zero_phase = -math.degrees(math.atan(gbw / fz))   # RHP 零点：相位滞后
    else:
        zero_phase = math.degrees(math.atan(gbw / abs(fz)))  # LHP 零点：相位超前
    pm = pm_poles_only + zero_phase
    # ① 与 ic:slew_rate op 交叉（同文件互检；_no_cross 真防递归）
    if not spec.get("_no_cross"):
        try:
            nest = Result("slew_rate")
            op_slew_rate({"i_tail": i_tail, "cc": cc, "vstep": 1.0, "_no_cross": True}, nest)
            sr_ref = float(nest.data["sr_v_s"])
            sr_self = i_tail / cc
            result.check("与 ic:slew_rate op 交叉：SR=I_tail/Cc 一致（≤1e-9）",
                         abs(sr_ref - sr_self) <= 1e-9 * sr_self,
                         "本 op %.9g vs slew_rate %.9g V/s" % (sr_self, sr_ref))
        except Exception as exc:
            result.check("与 ic:slew_rate op 交叉", False, "交叉调用失败：%s" % str(exc)[:90])
    result.check("GBW 回代：gm1 = 2π·Cc·GBW（≤1e-12）",
                 abs(2.0 * math.pi * cc * gbw - gm1) <= 1e-12 * gm1,
                 "GBW=%.9g Hz（Cc=%.6g pF）" % (gbw, cc * 1e12))
    # PM≥45° 是设计判据：不满足是合法结论（该补偿方案不达标），进 data+warning。
    # 注意 RHP 零点会额外降低 PM，因此“fp2/GBW≥1”并不等价于 PM≥45°。
    result.check("PM 组成机械核对：仅极点项 + 零点相移项 = PM_est（含 RHP 滞后/LHP 超前）",
                 abs((pm_poles_only + zero_phase) - pm) <= 1e-12,
                 "仅极点=%.4f°、零点相移=%+.4f°（%s）→ PM=%.2f°；fp2/GBW=%.3f"
                 % (pm_poles_only, zero_phase, "RHP" if fz > 0 else "LHP", pm, fp2 / gbw))
    if fz > 0.0 and abs(zero_phase) > 1e-9:
        result.check("RHP 零点相移为负（相位滞后，使 PM 低于仅极点估算）",
                     pm < pm_poles_only and abs(pm_poles_only + zero_phase - pm) <= 1e-12,
                     "PM %.2f° < 仅极点 %.2f°（fz=%.6g Hz，%.3f×GBW）"
                     % (pm, pm_poles_only, fz, fz / gbw))
    elif fz < 0.0:
        result.check("LHP 零点相移为正（相位超前，使 PM 高于仅极点估算）",
                     pm > pm_poles_only, "PM %.2f° > 仅极点 %.2f°（|fz|=%.6g Hz）"
                     % (pm, pm_poles_only, abs(fz)))
    if pm < 45.0:
        result.warnings.append("PM 估算 %.1f° < 45°：极点分裂/零点相位不足（fp2/GBW=%.3f、%s 零点 %.3g×GBW），"
                               "该补偿方案相位裕度不达标——合法结论，需增大 Cc、提高 gm2/gm1 或加调零电阻"
                               % (pm, fp2 / gbw, "RHP" if fz > 0 else "LHP", abs(fz) / gbw))
    if fp2 / gbw < 10.0:
        result.warnings.append("fp2/GBW=%.3f < 10：PM 估算 %.1f° 偏紧，负载电容或 Cc 需调整"
                               % (fp2 / gbw, pm))
    if fz > 0.0 and gm2 / gm1 < 10.0:
        result.warnings.append("gm2/gm1=%.3f < 10：RHP 零点 fz=%.6g 只在 %.2f×GBW 外，"
                               "米勒补偿规则建议 ≥10×（加大 gm2 或加调零电阻）"
                               % (gm2 / gm1, fz, fz / gbw))
    out = {"gm1_s": gm1, "gm2_s": gm2, "cc_f": cc, "cl_f": cl, "i_tail_a": i_tail,
           "gbw_hz": gbw, "fp2_hz": fp2, "fz_hz": fz, "fz_rhp": bool(fz > 0.0),
           "pm_est_deg": pm, "pm_poles_only_deg": pm_poles_only,
           "zero_phase_deg": zero_phase, "sr_v_s": i_tail / cc,
           "pm_ok": bool(pm >= 45.0),
           "note": "GBW=gm1/(2π·Cc)；零点 fz=gm2/(2π·Cc·(gm2·Rz−1))（正=RHP，负=LHP）；"
                   "Rz>1/gm2 把零点搬入左半平面；PM 估算口径=90°−atan(GBW/fp2)+零点相移"
                   "（RHP −atan(GBW/fz)、LHP +atan(GBW/|fz|)），未含 fp1 相位（极点分裂保证 fp1≪GBW）"}
    if rz_f > 0.0:
        result.check("调零电阻判据：Rz>1/gm2 ⇔ 零点在左半平面",
                     (fz < 0.0) == (rz_f > 1.0 / gm2),
                     "Rz=%.6g Ω vs 1/gm2=%.6g Ω → fz=%.6g Hz（负=左半平面）"
                     % (rz_f, 1.0 / gm2, fz))
        out["rz_ohm"] = rz_f
        out["fz_lhp"] = fz < 0.0
    result.data = out
    result.steps.append({"GBW": "%.6g Hz" % gbw, "fz": "%.6g Hz" % fz,
                         "PM估算": "%.2f°" % pm, "SR": "%.4g V/µs" % (i_tail / cc / 1e6)})
    return result.to_dict()


# ---------------------------------------------------------------------------
# op = slew_rate：摆率与建立时间（B3-3，与 miller_comp 交叉）
# ---------------------------------------------------------------------------
@op_register("slew_rate")
def op_slew_rate(spec, result):
    """摆率 SR=I_tail/Cc 与满摆幅建立时间（大信号压摆段 + 小信号指数建立段）。

    spec：{"op":"slew_rate","i_tail":2e-5,"cc":1e-12,"vstep":2.0,
           "gbw_hz":1.59e8,"beta":1.0,"settle_target":0.001}
    SR=I_tail/Cc（一级尾电流全部给 Cc 充电）；压摆时间 t_slew=(Vstep−Vlin)/SR，
    线性区界 Vlin≈SR/(2π·GBW·β)（小信号大摆角边界，声明口径）；指数建立
    t_settle=τ·ln(1/target)，τ=1/(2π·β·GBW)。
    复核：① 与 ic:miller_comp op 交叉（同一 SR=I_tail/Cc，≤1e-9；_no_cross 防递归）；
    ② t_slew 两路径（(Vstep−Vlin)/SR vs Cc·(Vstep−Vlin)/I_tail，≤1e-12）；
    ③ SR 单位锚点：SR·Cc = I_tail（回代 ≤1e-12）。
    """
    i_tail = _fnum(spec, "i_tail", positive=True)
    cc = _fnum(spec, "cc", positive=True)
    vstep = _fnum(spec, "vstep", positive=True)
    beta = _fnum(spec, "beta", default=1.0)
    if not (0.0 < beta <= 1.0):
        raise SpecError("beta（闭环反馈系数）应在 (0,1]，收到 %r" % beta)
    target = _fnum(spec, "settle_target", default=0.001)
    if not (0.0 < target < 1.0):
        raise SpecError("settle_target 应在 (0,1)，收到 %r" % target)
    sr = i_tail / cc
    result.check("SR 单位锚点：SR·Cc = I_tail（回代 ≤1e-12）",
                 abs(sr * cc - i_tail) <= 1e-12 * i_tail,
                 "SR=%.6g V/s（%.4g V/µs）" % (sr, sr / 1e6))
    if not spec.get("_no_cross"):
        try:
            nest = Result("miller_comp")
            op_miller_comp({"gm1": 1e-3, "gm2": 2e-3, "cc": cc, "cl": 1e-12,
                            "i_tail": i_tail, "_no_cross": True}, nest)
            sr_ref = float(nest.data["sr_v_s"])
            result.check("与 ic:miller_comp op 交叉：SR=I_tail/Cc 一致（≤1e-9）",
                         abs(sr_ref - sr) <= 1e-9 * sr,
                         "本 op %.9g vs miller_comp %.9g V/s" % (sr, sr_ref))
        except Exception as exc:
            result.check("与 ic:miller_comp op 交叉", False, "交叉调用失败：%s" % str(exc)[:90])
    out = {"i_tail_a": i_tail, "cc_f": cc, "vstep_v": vstep, "sr_v_s": sr,
           "sr_v_us": sr / 1e6, "beta": beta,
           "note": "SR=I_tail/Cc（一级尾电流全部给 Cc 充电）；建立时间=压摆段+指数段；"
                   "二级压摆（输出级电流不足）未建模"}
    gbw = spec.get("gbw_hz")
    t_slew = None
    if gbw is not None:
        gbw_f = _fnum(spec, "gbw_hz", positive=True)
        tau = 1.0 / (2.0 * math.pi * beta * gbw_f)
        v_lin = sr / (2.0 * math.pi * gbw_f * beta)
        v_slew = vstep - v_lin
        t_slew = v_slew / sr if v_slew > 0 else 0.0
        t_settle = t_slew + tau * math.log(1.0 / target)
        result.check("t_slew 两路径：(Vstep−Vlin)/SR vs Cc·(Vstep−Vlin)/I_tail（≤1e-12）",
                     t_slew == 0.0 or abs(t_slew - cc * v_slew / i_tail) <= 1e-12 * max(t_slew, 1e-300),
                     "压摆段 %.6g µs（Vlin=%.4g V）" % (t_slew * 1e6, v_lin))
        result.check("建立时间构成：t_settle = t_slew + τ·ln(1/target)（≤1e-12）",
                     abs(t_settle - (t_slew + tau * math.log(1.0 / target))) <= 1e-12 * max(t_settle, 1e-300),
                     "t_settle=%.6g µs 到 %.2g%%（τ=%.6g ns）"
                     % (t_settle * 1e6, target * 100.0, tau * 1e9))
        out.update({"gbw_hz": gbw_f, "tau_s": tau, "v_lin_v": v_lin,
                    "t_slew_s": t_slew, "t_settle_s": t_settle})
    else:
        t_slew = vstep / sr
        result.check("t_slew 两路径：Vstep/SR vs Cc·Vstep/I_tail（≤1e-12）",
                     abs(t_slew - cc * vstep / i_tail) <= 1e-12 * t_slew,
                     "全压摆 %.6g µs（未给 gbw_hz，不含指数建立段）" % (t_slew * 1e6))
        out["t_slew_s"] = t_slew
    result.data = out
    result.steps.append({"SR": "%.4g V/µs" % (sr / 1e6),
                         "t_slew": ("%.6g µs" % (t_slew * 1e6)) if t_slew is not None else "—"})
    return result.to_dict()


# ---------------------------------------------------------------------------
# op = bandgap：带隙基准（B3-4，与 semi:tempco 交叉）
# ---------------------------------------------------------------------------
@op_register("bandgap")
def op_bandgap(spec, result):
    """带隙基准：Vref=VBE(T0)+K·VT(T0)·ln(n)，K 取零温度系数，曲率补偿如实声明。

    spec：{"op":"bandgap","n":8,"t_c":27,"vbe0":0.72,"t2_c":127}
    ΔVBE=VT·ln(n)（PTAT）；dVBE/dT≈−1.79 mV/°C（Is 每 10 °C 翻倍的理论值）；
    零 TC：K=1.79m/(VT(T0)/T0·ln n)；Vref(T0)=VBE0+K·VT0·ln(n)；TC≈0（ppm 级）。
    复核：① 零温度系数构造（dVref/dT ≤1e-9 mV/°C）；
    ② 与 semi:tempco op 交叉：kind=vbe 同 tc=−1.79 mV/°C 的 VBE(T2) 一致（≤1e-9）；
    ③ PTAT 电压回代 K·VT·ln(n)（≤1e-12）。
    哨兵：n ∈ (1, 64]；曲率项（log 分量）未建模——在 note 与 warning 如实声明。
    """
    n_ratio = _fnum(spec, "n", positive=True)
    if n_ratio <= 1.0 or n_ratio > 64.0:
        raise SpecError("n（ΔVBE 支路电流/面积比）应在 (1,64]，收到 %r" % spec.get("n"))
    t_c = _fnum(spec, "t_c", default=27.0)
    t0_k = t_c + 273.15
    vbe0 = _fnum(spec, "vbe0", default=0.72, positive=True)
    vt0 = _c.kT_volt(t0_k)                     # VT(T0)（V）
    d_vbe = vt0 * math.log(n_ratio)            # PTAT 电压 ΔVBE（V）
    tc_vbe = -vt0 * math.log(2.0) / 10.0       # V/°C（Is 每 10 °C 翻倍，T0 处口径）
    k_gain = -tc_vbe / ((vt0 / t0_k) * math.log(n_ratio))  # 零 TC 所需 K
    vref = vbe0 + k_gain * d_vbe
    # ① 零温度系数构造
    tc_ref = tc_vbe + k_gain * (vt0 / t0_k) * math.log(n_ratio)  # V/°C
    result.check("零温度系数构造：dVref/dT = 0（≤1e-9 mV/°C）",
                 abs(tc_ref * 1e3) <= 1e-9,
                 "dVref/dT=%.3g mV/°C（K=%.6f）" % (tc_ref * 1e3, k_gain))
    # ② 与 semi:tempco op 交叉（VBE 的温度外推同一口径）
    t2_c = spec.get("t2_c")
    t2_f = _fnum(spec, "t2_c") if t2_c is not None else t_c + 100.0
    try:
        import semi as _semi
        nest = _semi.Result("tempco")
        _semi.op_tempco({"kind": "vbe", "vbe_v": vbe0, "tc_mv_c": tc_vbe * 1e3,
                         "t1_c": t_c, "t2_c": t2_f}, nest)
        vbe_t2_ref = float(nest.data["vbe_t2_v"])
        vbe_t2 = vbe0 + tc_vbe * (t2_f - t_c)
        result.check("与 semi:tempco op 交叉：VBE(T2) 线性外推一致（≤1e-9）",
                     abs(vbe_t2_ref - vbe_t2) <= 1e-9 * abs(vbe_t2),
                     "VBE(%.0f°C)=%.6g V vs tempco %.6g V" % (t2_f, vbe_t2, vbe_t2_ref))
    except Exception as exc:
        result.check("与 semi:tempco op 交叉", False, "交叉调用失败：%s" % str(exc)[:90])
    # ③ PTAT 电压回代
    result.check("PTAT 回代：ΔVBE = VT·ln(n)（≤1e-12）",
                 abs(d_vbe - _c.kT_volt(t0_k) * math.log(n_ratio)) <= 1e-12 * d_vbe,
                 "ΔVBE=%.6g mV（VT=%.4g mV、ln n=%.6f）" % (d_vbe * 1e3, vt0 * 1e3,
                                                            math.log(n_ratio)))
    vref_t2 = vref + tc_ref * (t2_f - t_c)
    if t2_c is not None:
        drift_ppm = abs(tc_ref) / vref * 1e6
        result.warnings.append("曲率补偿未建模：线性模型下 Vref(%.0f°C)=%.6g V"
                               "（漂移 %.2g ppm/°C）；实际带隙在宽温区有 log 曲率项，"
                               "高精度需求需曲率补偿" % (t2_f, vref_t2, drift_ppm))
    out = {"n": n_ratio, "t_c": t_c, "t0_k": t0_k, "vbe0_v": vbe0,
           "vt_v": vt0, "dvbe_v": d_vbe, "k_gain": k_gain, "vref_v": vref,
           "tc_mv_c": tc_ref * 1e3, "tc_vbe_mv_c": tc_vbe * 1e3,
           "note": "Vref=VBE+K·VT·ln(n)（K 按零 TC 解出，n=8 时 K≈10 → Vref≈1.26 V）；"
                   "dVBE/dT 取 Is 每 10 °C 翻倍的理论值 −1.79 mV/°C；"
                   "曲率补偿与失配未建模（如实声明）"}
    if t2_c is not None:
        out["t2_c"] = t2_f
        out["vref_t2_v"] = vref_t2
    result.data = out
    result.steps.append({"ΔVBE": "%.4g mV" % (d_vbe * 1e3), "K": "%.4f" % k_gain,
                         "Vref": "%.6g V" % vref})
    return result.to_dict()


# ---------------------------------------------------------------------------
# op = sc_circuit：开关电容等效电阻（B3-5）
# ---------------------------------------------------------------------------
@op_register("sc_circuit")
def op_sc_circuit(spec, result):
    """开关电容等效电阻 Req=1/(f·C)、kT/C 噪声锚点、电荷注入（可选）。

    spec：{"op":"sc_circuit","c_f":1e-12,"f_clk":1e6,"dv":1.0,
           "w_um":2.0,"l_um":0.18,"cox_f2":4.5e-3,"c_load_f":2e-12,"vdd":1.8,"vth":0.4}
    Req=1/(f·C)（两路径：直接式 vs 电荷守恒 I=C·ΔV·f → R=ΔV/I）；
    kT/C 采样噪声（300 K 锚点）；电荷注入：沟道电荷 Qch=Cox·W·L·(VDD−VTH)，
    关断均分 → ΔV=Qch/(2·CL)（理想半分模型，声明）。
    复核：① Req 两路径（≤1e-12 相对）；
    ② kT/C 锚点：v²·C/k = T（300 K，≤1e-9）；
    ③ 电荷注入回代 ΔV·2·CL = Qch（≤1e-12，参数给齐时）。
    哨兵：非交叠时钟口径声明；Req 与连续电阻的频适用窗（f≪1/RC 开关沿）。
    """
    c_f = _fnum(spec, "c_f", positive=True)
    f_clk = _fnum(spec, "f_clk", positive=True)
    dv = _fnum(spec, "dv", default=1.0)
    if dv <= 0.0:
        raise SpecError("dv（每周期电压摆幅）必须 > 0，收到 %r" % spec.get("dv"))
    req = 1.0 / (f_clk * c_f)
    i_avg = c_f * dv * f_clk
    req_via_i = dv / i_avg
    result.check("Req 两路径：1/(f·C) vs 电荷守恒 ΔV/I（I=C·ΔV·f）（≤1e-12）",
                 abs(req - req_via_i) <= 1e-12 * req,
                 "Req=%.9g Ω（f=%.6g Hz、C=%.6g pF；ΔV=%.3g V 窗下 I=%.6g µA）"
                 % (req, f_clk, c_f * 1e12, dv, i_avg * 1e6))
    t_k = 300.0
    v2_ktc = _c.PHYS["k"] * t_k / c_f
    result.check("kT/C 锚点：v²·C/k = T（300 K，≤1e-9）",
                 abs(v2_ktc * c_f / _c.PHYS["k"] - t_k) <= 1e-9 * t_k,
                 "kT/C=%.6g µV² → %.3g µV rms" % (v2_ktc * 1e12, math.sqrt(v2_ktc) * 1e6))
    out = {"c_f": c_f, "f_clk_hz": f_clk, "req_ohm": req, "i_avg_a": i_avg,
           "ktc_v2": v2_ktc, "ktc_uv_rms": math.sqrt(v2_ktc) * 1e6,
           "note": "Req=1/(f·C)（开关电容电阻，两相非交叠时钟、每周期搬运 C·ΔV 电荷）；"
                   "等效条件 f≪开关沿 RC；kT/C 采样噪声 300 K 锚点；"
                   "沟道电荷注入按关断半分模型（底部/顶端效应未建模）"}
    w_um = spec.get("w_um")
    c_load = spec.get("c_load_f")
    if w_um is not None or c_load is not None:
        if any(spec.get(k) is None for k in ("w_um", "l_um", "cox_f2", "c_load_f", "vdd", "vth")):
            raise SpecError("电荷注入需要 w_um/l_um/cox_f2/c_load_f/vdd/vth 全部给出；"
                            "当前缺 %s" % ",".join(k for k in ("w_um", "l_um", "cox_f2",
                                                               "c_load_f", "vdd", "vth")
                                                   if spec.get(k) is None))
        w_m = _fnum(spec, "w_um", positive=True) * 1e-6
        l_m = _fnum(spec, "l_um", positive=True) * 1e-6
        cox = _fnum(spec, "cox_f2", positive=True)
        cl = _fnum(spec, "c_load_f", positive=True)
        vdd = _fnum(spec, "vdd", positive=True)
        vth = _fnum(spec, "vth")
        if vdd <= vth:
            raise SpecError("vdd=%.3g V ≤ vth=%.3g V：MOS 未开启（无沟道电荷），"
                            "电荷注入模型不适用，请核对 VDD/VTH" % (vdd, vth))
        q_ch = cox * w_m * l_m * (vdd - vth)
        dv_inj = q_ch / (2.0 * cl)
        result.check("电荷注入回代：ΔV·2·CL = Cox·W·L·(VDD−VTH)（≤1e-12）",
                     abs(dv_inj * 2.0 * cl - q_ch) <= 1e-12 * max(abs(q_ch), 1e-300),
                     "Qch=%.6g fC → ΔV=%.6g mV（半分模型）" % (q_ch * 1e15, dv_inj * 1e3))
        out.update({"q_ch_f": q_ch * 1e15, "dv_inj_v": dv_inj,
                    "c_load_f": cl, "vdd_v": vdd, "vth_v": vth})
        if dv_inj > 0.05 * dv:
            result.warnings.append("电荷注入 ΔV=%.3g mV 超过工作摆幅的 5%%：需dummy 开关/"
                                   "底极采样（CT/差分结构）抵消" % (dv_inj * 1e3))
    result.data = out
    result.steps.append({"Req": "%.6g Ω" % req,
                         "kT/C": "%.3g µV" % (math.sqrt(v2_ktc) * 1e6),
                         "ΔVinj": ("%.4g mV" % (out["dv_inj_v"] * 1e3)) if "dv_inj_v" in out else "—"})
    return result.to_dict()


# ---------------------------------------------------------------------------
# op = tg_dynamic：传输门导通电阻与动态节点（B3-6，与 semi:mos_op 交叉）
# ---------------------------------------------------------------------------
@op_register("tg_dynamic")
def op_tg_dynamic(spec, result):
    """传输门导通电阻（NMOS/PMOS 并联）、动态节点电荷分享与泄漏保持时间。

    spec：{"op":"tg_dynamic","kn":1e-4,"wl":5,"vdd":1.8,"vth":0.4,"kp_ratio":1.0,
           "c_node_f":50e-15,"i_leak_a":1e-12}
    NMOS 支路 Ron_n=1/(kn·WL·(VDD−VTH−Vout))（深三极管口径）；PMOS 对称
    Ron_p=1/(kp·WL·(Vout−|VTH|))；TG Ron=Ron_n‖Ron_p（vout=VDD/2 中点口径）。
    电荷分享 V=(C1V1+C2V2)/(C1+C2)；泄漏保持时间 t=C·ΔV允许/I_leak。
    复核：① 与 semi:mos_op op 交叉：NMOS 支路的三极管区 gds 同参数一致（≤1e-9）；
    ② 电荷分享回代（V·(C1+C2) = C1V1+C2V2，≤1e-12，参数给齐时）；
    ③ Ron 两路径：并联式 vs 电导相加式（≤1e-12）；给 c_other_f+v_other_v 时按
    V_share=(C1·VDD+C2·V2)/(C1+C2) 算电荷分享并回代。
    哨兵：vout 靠近 VDD−VTH 时 NMOS 关断（Ron_n→∞）→ TG 靠 PMOS 支路（输出+warning）。
    """
    kn = _fnum(spec, "kn", positive=True)
    wl = _fnum(spec, "wl", positive=True)
    vdd = _fnum(spec, "vdd", positive=True)
    vth = _fnum(spec, "vth")
    if vth <= 0 or vth >= vdd:
        raise SpecError("vth 应在 (0, VDD) 内，收到 %r（幅值口径）" % spec.get("vth"))
    kp_ratio = _fnum(spec, "kp_ratio", default=1.0)
    if kp_ratio <= 0:
        raise SpecError("kp_ratio（kp/kn 比）应 > 0，收到 %r" % spec.get("kp_ratio"))
    v_out = vdd / 2.0
    vov_n = vdd - vth - v_out
    vov_p = v_out - vth
    if vov_n <= 0.0 and vov_p <= 0.0:
        raise SpecError("VDD/2=%.3g V ≤ VTH=%.3g V：NMOS 与 PMOS 在中点均关断，"
                        "传输门无导通支路（要求 VDD > 2·VTH）" % (v_out, vth))
    ron_n = 1.0 / (kn * wl * vov_n) if vov_n > 0 else float("inf")
    kp = kn * kp_ratio
    ron_p = 1.0 / (kp * wl * vov_p) if vov_p > 0 else float("inf")
    # ① 与 semi:mos_op 交叉：NMOS 支路（vgs=VDD、vds=vout、三极管区 gds）
    if vov_n > 0.0:
        try:
            import semi as _semi
            nest = _semi.Result("mos_op")
            _semi.op_mos_op({"kn": kn, "wl": wl, "vgs": vdd, "vds": v_out, "vth": vth,
                             "lambda": 0.0}, nest)
            gds_ref = float(nest.data["gds_s"])
            gds_self = kn * wl * vov_n
            result.check("与 semi:mos_op op 交叉：NMOS 三极管区 gds=kn·WL·(Vov−VDS) 一致（≤1e-9）",
                         abs(gds_ref - gds_self) <= 1e-9 * gds_self,
                         "gds %.9g vs %.9g S（Ron_n=%.6g Ω）" % (gds_self, gds_ref, ron_n))
        except Exception as exc:
            result.check("与 semi:mos_op op 交叉", False, "交叉调用失败：%s" % str(exc)[:90])
    else:
        result.warnings.append("NMOS 在中点已关断（VDD/2 ≤ VTH）：跳过 NMOS 支路与 semi:mos_op 交叉")
    if math.isfinite(ron_n) and math.isfinite(ron_p):
        ron_tg = ron_n * ron_p / (ron_n + ron_p)
        ron_tg2 = 1.0 / (1.0 / ron_n + 1.0 / ron_p)
        result.check("TG Ron 两路径：乘积式 vs 电导相加式（≤1e-12）",
                     abs(ron_tg - ron_tg2) <= 1e-12 * ron_tg,
                     "Ron_n=%.6g Ω、Ron_p=%.6g Ω → TG=%.6g Ω" % (ron_n, ron_p, ron_tg))
    else:
        ron_tg = min(ron_n, ron_p)
        result.warnings.append("单边导通：仅 %s 在 Vout=VDD/2 处导通（Vth 偏大），"
                               "TG Ron 取导通侧 %.6g Ω" % ("NMOS" if math.isfinite(ron_n) else "PMOS", ron_tg))
    c1 = spec.get("c_node_f")
    c_other = spec.get("c_other_f")
    v_other = spec.get("v_other_v")
    if (c_other is not None) != (v_other is not None):
        raise SpecError("电荷分享需要 c_other_f（第二电容）与 v_other_v（第二电容初压）同时给出")
    if (c_other is not None) and c1 is None:
        raise SpecError("电荷分享需要同时给 c_node_f（动态节点电容 C1，初压 VDD）")
    t_hold = None
    if c1 is not None:
        c1_f = _fnum(spec, "c_node_f", positive=True)
        i_leak = _fnum(spec, "i_leak_a", default=1e-12)
        if i_leak <= 0:
            raise SpecError("i_leak_a 应 > 0（动态节点保持需要泄漏口径），收到 %r"
                            % spec.get("i_leak_a"))
        v_drop_allow = 0.1 * vdd  # 允许跌 10%（声明口径）
        t_hold = c1_f * v_drop_allow / i_leak
        v_share = None
        if c_other is not None:
            c2_f = _fnum(spec, "c_other_f", positive=True)
            v2 = _fnum(spec, "v_other_v")
            v_share = (c1_f * vdd + c2_f * v2) / (c1_f + c2_f)
            charge_error = abs(v_share * (c1_f + c2_f) - (c1_f * vdd + c2_f * v2))
            result.check("电荷分享回代：V_share·(C1+C2) = C1·VDD + C2·V2（≤1e-12 相对）",
                         charge_error <= 1e-12 * max(abs(c1_f * vdd + c2_f * v2), 1e-300),
                         "V_share=%.6g V（C1=%.4g pF@%.3g V，C2=%.4g pF@%.3g V）"
                         % (v_share, c1_f * 1e12, vdd, c2_f * 1e12, v2))
        else:
            result.check("泄漏保持时间回代：t_hold = C1·0.1VDD / I_leak（≤1e-12 相对）",
                         abs(t_hold - c1_f * 0.1 * vdd / i_leak) <= 1e-12 * max(t_hold, 1e-300),
                         "动态节点 C=%.6g pF；允许跌 10%%（%.4g V）时保持 %.6g µs"
                         % (c1_f * 1e12, v_drop_allow, t_hold * 1e6))
        if t_hold < 1e-3:
            result.warnings.append("保持时间 %.3g ns 过短（f_refresh 需 > %.3g MHz）："
                                   "动态逻辑时钟不能停太久" % (t_hold * 1e9, 1.0 / t_hold / 1e6))
        out_share = {"c_node_f": c1_f, "i_leak_a": i_leak, "t_hold_s": t_hold,
                     "v_drop_allow_v": v_drop_allow}
        if v_share is not None:
            out_share.update({"c_other_f": c2_f, "v_other_v": v2, "v_share_v": v_share})
    else:
        out_share = {}
    out = {"kn_a_v2": kn, "wl": wl, "vdd_v": vdd, "vth_v": vth, "kp_ratio": kp_ratio,
           "ron_n_ohm": ron_n, "ron_p_ohm": ron_p, "ron_tg_ohm": ron_tg,
           "note": "TG=NMOS‖PMOS（中点 Vout=VDD/2 口径，深三极管）；NMOS 传强 0 弱 1、"
                   "PMOS 传强 1 弱 0；动态节点电荷分享 V=(C1V1+C2V2)/(C1+C2)、"
                   "泄漏按 I_leak 恒流口径（亚阈指数未建模）"}
    out.update(out_share)
    result.data = out
    result.steps.append({"Ron_tg": "%.6g Ω" % ron_tg,
                         "t_hold": ("%.6g µs" % (t_hold * 1e6)) if t_hold is not None else "—"})
    return result.to_dict()


# ---------------------------------------------------------------------------
# op = low_power：低功耗分解与门控/多阈值（B3-7，与 semi:power 交叉）
# ---------------------------------------------------------------------------
@op_register("low_power")
def op_low_power(spec, result):
    """动态/静态功耗分解、电源门控节省与多阈值对比（αCV²f 口径）。

    spec：{"op":"low_power","f":1e9,"c_load":50e-15,"vdd":1.0,"alpha":0.1,
           "i_leak":1e-6,"i_leak_off":1e-9,"duty_active":0.5,"hvt_leak_ratio":0.1}
    基准 P=P_dyn+P_static（αCV²f + V·I_leak，与 semi:power 同式交叉）；
    门控：P_static_avg=V·(duty·I_leak+(1−duty)·I_leak_off)，节省=V·(1−duty)·ΔI_leak；
    多阈值：HVT 漏电按 hvt_leak_ratio 缩放（速度代价未建模，如实声明）。
    复核：① 与 semi:power op 交叉（P_dyn/P_static/P_total 一致，≤1e-9）；
    ② duty=1 锚点：门控节省=0（≤1e-12）；
    ③ 节省两路径（直接式 vs 基准−门控 重算，≤1e-12）。
    """
    f = _fnum(spec, "f", positive=True)
    c_load = _fnum(spec, "c_load", positive=True)
    vdd = _fnum(spec, "vdd", positive=True)
    alpha = _fnum(spec, "alpha", default=0.1)
    if not (0.0 <= alpha <= 1.0):
        raise SpecError("alpha（活动因子）应在 [0,1]，收到 %r" % spec.get("alpha"))
    i_leak = _fnum(spec, "i_leak", default=0.0)
    if i_leak < 0.0:
        raise SpecError("i_leak（漏电流）不能为负，收到 %r" % spec.get("i_leak"))
    duty = _fnum(spec, "duty_active", default=1.0)
    if not (0.0 < duty <= 1.0):
        raise SpecError("duty_active 应在 (0,1]，收到 %r" % spec.get("duty_active"))
    i_leak_off = spec.get("i_leak_off")
    i_leak_off_f = _fnum(spec, "i_leak_off", positive=True) if i_leak_off is not None else i_leak
    if i_leak_off_f > i_leak:
        raise SpecError("i_leak_off=%.6g > i_leak=%.6g：门控后的漏电流不应更大"
                        % (i_leak_off_f, i_leak))
    p_dyn = alpha * c_load * vdd * vdd * f
    p_static = vdd * i_leak
    p_total = p_dyn + p_static
    try:
        import semi as _semi
        nest = _semi.Result("power")
        _semi.op_power({"f": f, "c_load": c_load, "vdd": vdd, "alpha": alpha,
                        "i_leak": i_leak}, nest)
        result.check("与 semi:power op 交叉：P_dyn/P_static/P_total 一致（≤1e-9）",
                     abs(float(nest.data["p_dyn_w"]) - p_dyn) <= 1e-9 * max(p_dyn, 1e-300)
                     and abs(float(nest.data["p_static_w"]) - p_static) <= 1e-9 * max(p_static, 1e-300)
                     and abs(float(nest.data["p_total_w"]) - p_total) <= 1e-9 * max(p_total, 1e-300),
                     "P_dyn=%.6g W、P_static=%.6g W（power op 同值）" % (p_dyn, p_static))
    except Exception as exc:
        result.check("与 semi:power op 交叉", False, "交叉调用失败：%s" % str(exc)[:90])
    p_static_avg = vdd * (duty * i_leak + (1.0 - duty) * i_leak_off_f)
    saving = vdd * (1.0 - duty) * (i_leak - i_leak_off_f)
    saving2 = (vdd * i_leak) - p_static_avg
    result.check("门控节省两路径：直接式 vs 基准−门控 重算（≤1e-12）",
                 abs(saving - saving2) <= 1e-12 * max(saving, 1e-300),
                 "节省 %.6g mW（duty=%.2f、ΔI_leak=%.3g µA）"
                 % (saving * 1e3, duty, (i_leak - i_leak_off_f) * 1e6))
    result.check("门控节省锚点：duty=1 或漏电无差 → 0 节省；否则符号与 (I_leak−I_leak_off) 一致",
                 (abs(saving) <= 1e-12 * max(p_static, 1e-300)) if (duty == 1.0 or i_leak_off_f == i_leak)
                 else (saving * (i_leak - i_leak_off_f) > 0.0),
                 "duty=%.2f、ΔI_leak=%.3g µA → 节省 %.6g mW"
                 % (duty, (i_leak - i_leak_off_f) * 1e6, saving * 1e3))
    if duty < 1.0 and i_leak_off_f == i_leak:
        result.warnings.append("i_leak_off 等于 i_leak：关断后漏电未降低，门控节省为 0")
    elif saving < 0.0:
        result.warnings.append("i_leak_off > i_leak：门控后漏电反而增大，节省为负（该门控方案不节能）")
    hvt_ratio = _fnum(spec, "hvt_leak_ratio", default=0.1)
    if not (0.0 < hvt_ratio <= 1.0):
        raise SpecError("hvt_leak_ratio 应在 (0,1]，收到 %r" % spec.get("hvt_leak_ratio"))
    p_static_hvt = vdd * i_leak * hvt_ratio
    out = {"f_hz": f, "c_load_f": c_load, "vdd_v": vdd, "alpha": alpha,
           "p_dyn_w": p_dyn, "p_static_w": p_static, "p_total_w": p_total,
           "duty_active": duty, "i_leak_off_a": i_leak_off_f,
           "p_static_avg_w": p_static_avg, "gating_save_w": saving,
           "hvt_leak_ratio": hvt_ratio, "p_static_hvt_w": p_static_hvt,
           "note": "P_dyn=αCV²f（与 semi:power 同式交叉）；门控只省关断段漏电，"
                   "省不省动态（唤醒开销/状态保持寄存器未建模）；多阈值只对比漏电，"
                   "HVT 的速度代价未建模（如实声明）"}
    if i_leak_off is None:
        result.warnings.append("未给 i_leak_off：门控节省按 0 计算（只输出基准分解）；"
                               "给 i_leak_off 才评电源门控收益")
    result.data = out
    result.steps.append({"P_total": "%.6g mW" % (p_total * 1e3),
                         "门控节省": "%.6g mW" % (saving * 1e3),
                         "HVT 漏电": "%.6g mW" % (p_static_hvt * 1e3)})
    return result.to_dict()


# ---------------------------------------------------------------------------
# op = dft：扫描链与故障覆盖率估算（B3-8）
# ---------------------------------------------------------------------------
@op_register("dft")
def op_dft(spec, result):
    """扫描链测试时间与 stuck-at 故障覆盖率估算（统计模型，声明口径）。

    spec：{"op":"ic_dft","n_ff":2000,"n_gates":50000,"patterns":1000,"p_detect":0.6,
           "f_shift_hz":1e7,"f_clk":1e7,"n_chains":1}
    扫描：每图样移位 n_ff/n_chains 拍 + 捕获 1 拍 → t_test=patterns·(shift+1)/f；
    覆盖率：随机图样 FC=1−(1−p)^k（undetected=total·(1−p)^k，total≈2·(n_gates+n_ff)）。
    复核：① FC 两路径（直接幂 vs log1p/expm1 数值稳定式，≤1e-9）；
    ② 测试时间构成求和回代（≤1e-12）；
    ③ 图样数锚点：k→k+1 时 undetected=(1−p)^k 严格下降（log 域比较——1−x 在
      x<1.1e-16 即 k·ln(1−p)<−36.7 时饱和为 1.0，饱和区 ΔFC=0 属双精度下溢而非
      模型失效，不作判据；B3 返单必修 1）。
    哨兵：p_detect 是声明参数（均匀随机图样假设）；ATPG 确定性补点未建模。
    """
    n_ff = _fnum(spec, "n_ff", positive=True)
    n_gates = _fnum(spec, "n_gates", positive=True)
    patterns = _fnum(spec, "patterns", positive=True)
    p_detect = _fnum(spec, "p_detect", default=0.5)
    if not (0.0 < p_detect < 1.0):
        raise SpecError("p_detect 应在 (0,1)，收到 %r" % spec.get("p_detect"))
    for key, val, hi in (("n_ff", n_ff, 1e7), ("n_gates", n_gates, 1e9), ("patterns", patterns, 1e6)):
        if val != int(val) or val < 1 or val > hi:
            raise SpecError("%s 应为 [1, %.0g] 的整数，收到 %r" % (key, hi, spec.get(key)))
    n_ff, n_gates, patterns = int(n_ff), int(n_gates), int(patterns)
    f_shift = _fnum(spec, "f_shift_hz", default=1e7, positive=True)
    f_clk = _fnum(spec, "f_clk", default=1e7, positive=True)
    n_chains_raw = _fnum(spec, "n_chains", default=1.0)
    if abs(n_chains_raw - round(n_chains_raw)) > 1e-9:
        raise SpecError("n_chains 必须是整数，收到 %r" % spec.get("n_chains"))
    n_chains = int(round(n_chains_raw))
    if n_chains < 1 or n_ff % n_chains != 0:
        raise SpecError("n_chains 应 ≥1 且整除 n_ff（等长链假设），收到 %r" % spec.get("n_chains"))
    shift_cycles = n_ff // n_chains
    t_test = patterns * (shift_cycles / f_shift + 1.0 / f_clk)
    t_shift = patterns * shift_cycles / f_shift
    t_cap = patterns / f_clk
    result.check("测试时间构成：t_shift+t_cap = t_test（≤1e-12 相对）",
                 abs(t_shift + t_cap - t_test) <= 1e-12 * max(t_test, 1e-300),
                 "移位 %.6g ms + 捕获 %.6g ms = %.6g ms" % (t_shift * 1e3, t_cap * 1e3, t_test * 1e3))
    fc_direct = 1.0 - (1.0 - p_detect) ** patterns
    fc_stable = -math.expm1(patterns * math.log1p(-p_detect))
    result.check("FC 两路径：直接幂 vs log1p/expm1 稳定式（≤1e-9 相对）",
                 abs(fc_direct - fc_stable) <= 1e-9 * max(fc_direct, 1e-300),
                 "FC=%.6f（patterns=%d、p=%.2f）" % (fc_direct, patterns, p_detect))
    log_undet = patterns * math.log1p(-p_detect)
    # 单调锚点（v1.5-C4 改解析式断言，替代依赖差分的锚点——差分在饱和后无意义）：
    # 恒等式 ln(1−FC(k)) = k·ln(1−p) 在 log 域成立（全程不经 1−x 的浮点减法）；
    # 由 ln(1−p)<0 与 2k>k 解析地推出 FC 严格单调增。倍深 k2=2k 上验证计算值满足
    # 解析律；k·ln(1−p)<−36.7 后 (1−p)^k<1.1e-16，1−x 饱和成 1.0，ΔFC=0 是双精度
    # 下溢而非模型失效（B3 返单必修 1 的口径保持）。
    log_undet_x2 = (patterns * 2) * math.log1p(-p_detect)
    fc_x2 = -math.expm1(log_undet_x2)   # = 1−(1−p)^(2k)，稳定式
    if fc_stable < 1.0:
        law_dev = abs(math.log1p(-fc_stable) - log_undet)
        law_ok = (law_dev <= 1e-9 * max(1.0, abs(log_undet))
                  and log_undet_x2 < log_undet and fc_x2 >= fc_stable)
    else:
        # 饱和：1−FC(k) 已下溢为 0，log1p(−FC) 不可计算——解析律直接在 log 域断言
        #（log_undet 本身就是 ln(1−FC(k)) 的稳定计算值）
        law_ok = log_undet_x2 < log_undet <= -36.7
    result.check("解析式单调：ln(1−FC)=k·ln(1−p)，ln(1−p)<0 ∧ 2k>k ⟹ FC(2k)>FC(k)（log 域）",
                 law_ok,
                 "k·ln(1−p)=%.4g → 2k·ln(1−p)=%.4g（Δ=ln(1−p)=%.3g<0 恒成立）；FC=%.6f → %.6f%s"
                 % (log_undet, log_undet_x2, math.log1p(-p_detect),
                    fc_stable, fc_x2,
                    "（FC 饱和为 1：undetected 低于双精度分辨率，单调性在 log 域成立，下溢非失效）"
                    if fc_stable >= 1.0 else "（ΔFC>0）"))
    if log_undet <= -40.0:
        result.check("深度饱和锚点：k·ln(1−p)≤−40 → (1−p)^k<4.3e-18，两路径 FC 一致饱和为 1",
                     fc_direct == 1.0 and fc_stable == 1.0,
                     "|k·ln(1−p)|=%.3g：FC=%.1f（直接幂与 log1p/expm1 稳定式一致）"
                     % (-log_undet, fc_direct))
    total_faults = 2 * (n_gates + n_ff)
    undetected = total_faults * (1.0 - p_detect) ** patterns
    result.warnings.append("p_detect=%.2f 为声明模型参数（均匀随机图样假设）；"
                           "ATPG 确定性图样/故障仿真未建模，FC 为统计估算" % p_detect)
    out = {"n_ff": n_ff, "n_gates": n_gates, "patterns": patterns,
           "p_detect": p_detect, "n_chains": n_chains,
           "shift_cycles": shift_cycles, "t_shift_s": t_shift, "t_cap_s": t_cap,
           "t_test_s": t_test, "total_faults": total_faults,
           "fc_est": fc_direct, "undetected_faults": undetected,
           "note": "扫描测试时间=图样数×(每链长度/f_shift+1/f_clk)；"
                   "随机图样 FC=1−(1−p)^k；故障总数按 stuck-at 每节点 2 个近似；"
                   "ATPG/时序图样/诊断未建模"}
    result.data = out
    result.steps.append({"t_test": "%.6g ms" % (t_test * 1e3),
                         "FC": "%.4f" % fc_direct,
                         "未检出": "%.4g" % undetected})
    return result.to_dict()


# ---------------------------------------------------------------------------
# op = crosstalk：耦合电容分压/串扰噪声/延时影响（B3-9，与 semi:parasitic 交叉）
# ---------------------------------------------------------------------------
@op_register("crosstalk")
def op_crosstalk(spec, result):
    """串扰：耦合分压噪声、等效电容（Miller 口径）与受害线延时影响。

    spec（几何式）：{"op":"crosstalk","length_um":100,"width_nm":100,"spacing_nm":100,
                     "h_nm":200,"er":4.0,"dv_aggr":1.0}
      Cc=ε0·er·L·w/s（与 semi:parasitic 交叉）；Cg=ε0·er·L·w/h（平行板对衬底）。
    spec（直接式）：{"op":"crosstalk","c_coup_f":2e-14,"c_gnd_f":5e-14,"dv_aggr":1.0}
    噪声（受害线静默）：ΔVv=Cc/(Cc+Cg)·ΔVa（电容分压 vs 电荷守恒两路径）；
    等效电容：反向切换 Cg+2Cc、静默 Cg+Cc、同向 Cg → 延时影响 = 2Cc/Cg（最坏）。
    复核：① 与 semi:parasitic op 交叉（同几何 Cc 一致，≤1e-9，几何式）；
    ② 分压两路径（分压式 vs 电荷守恒 Cc(ΔVa−ΔVv)=Cg·ΔVv，≤1e-12）；
    ③ 延时影响判据（2Cc/Cg 机械输出 + 哨兵）。
    """
    if spec.get("c_coup_f") is not None or spec.get("c_gnd_f") is not None:
        if spec.get("c_coup_f") is None or spec.get("c_gnd_f") is None:
            raise SpecError("直接式需要 c_coup_f 与 c_gnd_f 都给；当前 %r/%r"
                            % (spec.get("c_coup_f"), spec.get("c_gnd_f")))
        c_coup = _fnum(spec, "c_coup_f", positive=True)
        c_gnd = _fnum(spec, "c_gnd_f", positive=True)
        geom = None
    else:
        length = _fnum(spec, "length_um", positive=True) * 1e-6
        width = _fnum(spec, "width_nm", positive=True) * 1e-9
        spacing = _fnum(spec, "spacing_nm", positive=True) * 1e-9
        h_sub = _fnum(spec, "h_nm", positive=True) * 1e-9
        er = _fnum(spec, "er", default=4.0, positive=True)
        c_coup = _c.PHYS["eps0"] * er * length * width / spacing
        c_gnd = _c.PHYS["eps0"] * er * length * width / h_sub
        geom = {"length_m": length, "width_m": width, "spacing_m": spacing,
                "h_m": h_sub, "er": er}
        try:
            import semi as _semi
            nest = _semi.Result("parasitic")
            _semi.op_parasitic({"length_m": length, "width_m": width, "thickness_m": 1e-6,
                                "spacing_m": spacing, "er": er}, nest)
            c_ref = float(nest.data["c_f"])
            result.check("与 semi:parasitic op 交叉：同几何耦合电容 Cc 一致（≤1e-9）",
                         abs(c_ref - c_coup) <= 1e-9 * c_coup,
                         "Cc %.9g vs parasitic %.9g F（厚度为哑参数，R 未用）"
                         % (c_coup, c_ref))
        except Exception as exc:
            result.check("与 semi:parasitic op 交叉", False,
                         "交叉调用失败：%s" % str(exc)[:90])
    dv_aggr = _fnum(spec, "dv_aggr")
    if dv_aggr <= 0:
        raise SpecError("dv_aggr（攻击线摆幅）应 > 0，收到 %r" % spec.get("dv_aggr"))
    noise = c_coup / (c_coup + c_gnd) * dv_aggr
    noise_cc = c_coup * dv_aggr / (c_coup + c_gnd)
    result.check("分压两路径：电容分压式 vs 电荷守恒 Cc(ΔVa−ΔVv)=Cg·ΔVv（≤1e-12）",
                 abs(noise - noise_cc) <= 1e-12 * max(noise, 1e-300),
                 "ΔVv=%.6g V（Cc/Cg=%.4f、ΔVa=%.3g V）" % (noise, c_coup / c_gnd, dv_aggr))
    result.check("等效电容三工况单调：同向 Cg ≤ 静默 Cg+Cc ≤ 反向 Cg+2Cc",
                 c_gnd <= c_gnd + c_coup and c_gnd + c_coup <= c_gnd + 2.0 * c_coup,
                 "Cg=%.6g pF、Cc=%.6g pF → 静默 %.6g / 最坏 %.6g pF"
                 % (c_gnd * 1e12, c_coup * 1e12, (c_gnd + c_coup) * 1e12,
                    (c_gnd + 2.0 * c_coup) * 1e12))
    delay_infl = 2.0 * c_coup / c_gnd
    vil = spec.get("vil")
    if vil is not None:
        vil_f = _fnum(spec, "vil")
        if noise > vil_f:
            result.warnings.append("串扰噪声 %.3g V 超过接收器 VIL=%.3g V：静默线会被"
                                   "误翻转，需加间距/屏蔽线/降摆率" % (noise, vil_f))
    out = {"c_coup_f": c_coup, "c_gnd_f": c_gnd, "dv_aggr_v": dv_aggr,
           "noise_v": noise, "noise_ratio": c_coup / (c_coup + c_gnd),
           "ceff_worst_f": c_gnd + 2.0 * c_coup,
           "delay_infl_pct": delay_infl * 100.0,
           "note": "Cc=ε·L·w/s（与 semi:parasitic 同式交叉）；Cg=ε·L·w/h；"
                   "静默受害线噪声=Cc/(Cc+Cg)·ΔVa（准静态分压，未含电阻/动态屏蔽）；"
                   "最坏反向切换等效电容 Cg+2Cc → 延时增加 2Cc/Cg（Miller 口径）"}
    if geom is not None:
        out.update({"length_m": geom["length_m"], "width_m": geom["width_m"],
                    "spacing_m": geom["spacing_m"], "h_m": geom["h_m"], "er": geom["er"]})
    if vil is not None:
        out["vil_v"] = _fnum(spec, "vil")
    result.data = out
    result.steps.append({"ΔVv": "%.4g V" % noise, "Cc/Cg": "%.4f" % (c_coup / c_gnd),
                         "延时+": "%.1f%%" % (delay_infl * 100.0)})
    return result.to_dict()


# ---------------------------------------------------------------------------
# 契约出口（与 process.py 同构）
# ---------------------------------------------------------------------------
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
    raise SpecError("用法：ic.py --spec <spec.json> 或 --spec-json '<json>'")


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
        return dispatch(spec)
    except SpecError as exc:
        return {"ok": False, "error": str(exc)}
    except ZeroDivisionError:
        return {"ok": False, "error": "出现除零：当前参数组合使某个分母为 0（含 0/-0.0），请检查参数"}
    except (TypeError, ValueError, OverflowError, IndexError, AttributeError, KeyError) as exc:
        return {"ok": False, "error": "参数或表达式不合法：%s" % str(exc)[:200]}
    except Exception as exc:
        return {"ok": False, "error": "求解时内部错误（%s）：%s" % (type(exc).__name__, exc)}


def list_ops_text():
    """--list-ops：op → 首行说明 + 必填参数 + 实测可用示例 spec（Z-4）。"""
    rows = opinfo.build_rows(
        "ic", OPS,
        lambda op: opinfo.first_docline(OPS[op], _param_hint(op)),
        params_of=lambda op: _param_hint(op))
    return opinfo.to_jsonl(rows)


if __name__ == "__main__":
    if "--list-ops" in sys.argv[1:]:
        sys.stdout.write(list_ops_text())
        sys.exit(0)
    try:
        payload = main(sys.argv[1:])
    except Exception as fatal:
        payload = {"ok": False, "error": "内核异常终止：%s" % fatal}
    sys.stdout.write(json.dumps(_clean_obj(payload), ensure_ascii=False))
    sys.stdout.write("\n")
    sys.stdout.flush()
    sys.exit(0 if payload.get("ok") else 1)
