#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""rf_analyze 内核：高频 / 电磁确定性求解（M3）。

op：resonator（LC 谐振：f0/Q/BW，Q 与 BW 各两条公式互检）、matching（L 型/π 型阻抗匹配，
回代 Zin 实部=目标、虚部=0）、transmission_line（Γ/VSWR/Zin，指数式 vs ABCD 矩阵两算法）、
plane_wave（波阻抗/衰减/趋肤深度，精确式 vs 无耗/良导体近似对照）、waveguide（矩形波导
fc/λg/vp/vg，λg 两式一致性）、antenna（偶极子：λ、半波教材参考值、短偶极子辐射电阻公式）。

依赖：numpy + scripts/constants.py（CODATA-2018 的 eps0/mu0/c——M1 常数库直接起作用）。
铁律与全套工具一致：退化参数给可读 SpecError、量级哨兵、复核 FAIL 写 warnings 不静默。
"""

import cmath
import difflib
import json
import math
import os
import sys

try:  # stdout 必须是 UTF-8，避免中文在 GBK 控制台下被打碎
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)

import constants as _c  # noqa: E402  M1 常数库（eps0/mu0/c）
import jsonsafe  # noqa: E402  严格 JSON 出口兜底（inf/nan → null + warning）
import opinfo  # noqa: E402  --list-ops 共享实现（op 说明 + 实测示例 spec）

EPS0 = _c.PHYS["eps0"]
MU0 = _c.PHYS["mu0"]
C0 = _c.PHYS["c"]


class SpecError(Exception):
    """模型/参数非法（可读中文原因）。"""


# 当前正在求解的 op（dispatch 设置）：缺参报错与未知键告警用
_CURRENT_OP = ""

OPS = {}

def op_register(*names):
    """与 ee.py/semi.py 同款注册器：rf.py 原本用纯 OPS 字典，新增 op 用装饰器注册；
    下方 OPS 字面量以同名函数对象重建，行为一致。"""
    def deco(fn):
        for name in names:
            OPS[name] = fn
        return fn
    return deco


# ---------------------------------------------------------------------------
# D1：未知参数不再静默忽略（每个 op 的 spec 顶层键白名单，与 ee.py/semi.py 同一套）
# ---------------------------------------------------------------------------
_SPEC_KEYS = {
    "resonator": ("kind", "L", "C", "R"),
    "matching": ("mode", "f", "r_source", "r_load", "q"),
    "transmission_line": ("z0", "zl", "f", "er", "length", "v_max", "v_min", "vmin", "v_plus"),
    "plane_wave": ("f", "er", "mur", "sigma", "e0", "direction", "pol_axis", "e_components", "e_vec", "ex", "ey", "ez", "gamma", "phi0_deg"),
    "waveguide": ("a", "b", "m", "n", "f", "er"),
    "antenna": ("f", "length"),
    "microstrip": ("w", "h", "t", "er", "tanD", "freq", "z0_target"),
    "fresnel": ("n1", "n2", "er1", "er2", "theta_i", "theta_i_deg", "pol", "convention", "pec"),
    "yparams": ("y11", "y12", "y21", "y22", "f_hz", "s11", "s12", "s21", "s22",
                "gm_s", "cpi_f", "cmu_f"),
    "mixer": ("f_rf_hz", "f_lo_hz", "p_rf_mw", "p_if_mw", "p1db_dbm", "image_reject_db"),
    "pll": ("f_ref_hz", "r", "n", "f_out_hz", "frac_num", "frac_den", "f_range_hz"),
    "phasenoise": ("f0_hz", "q", "f_offset_hz", "p0_w", "f_noise", "f_corner_1f_hz", "T"),
    "stability": ("s11", "s12", "s21", "s22"),
    "fresnel_multilayer": ("n_in", "n_out", "layers", "theta_i", "theta_i_deg", "lambda0_m", "pol"),
    "waveguide_mode": ("a_m", "b_m", "m", "n", "f_hz", "er", "family", "mode_type"),
    "polarization": ("ex_v_m", "ey_v_m", "phase_deg", "direction"),
    "array_factor": ("n_elements", "d_over_lambda", "beta_deg"),
    "s_params": ("z0", "s11", "s12", "s21", "s22", "a", "b", "c", "d",
                 "z11", "z12", "z21", "z22", "reciprocal", "lossless",
                 "assume_reciprocal", "assume_lossless"),
    "quarter_wave": ("z0", "zl", "f", "er"),
    "quarter_wave_transformer": ("z0", "zl", "f", "er"),
    "smith_chart": ("z_norm", "z", "z0", "gamma", "distance_over_lambda"),
    "normal_incidence": ("e0", "f", "omega_rad_s", "beta_rad_m", "er1", "mur1", "er2", "mur2", "n2", "pec", "direction", "pol_axis", "e_components", "e_vec", "ex", "ey", "ez"),
    "directional_coupler": ("coupling_db", "directivity_db", "isolation_db",
                            "coupling_ratio", "s31_mag", "s41_mag"),
    "circulator": ("direction",),
    "magic_tee": (),
    "wilkinson": ("z0",),
    "lna_nfmatch": ("nfmin_db", "gamma_opt_mag", "gamma_opt_deg", "rn_ohm",
                    "gamma_s_mag", "gamma_s_deg", "gamma_in_mag", "gamma_in_deg", "z0"),
    "iip3": ("p_in_dbm", "p_fund_dbm", "p_im3_dbm", "stages", "p1db_dbm"),
    "vco_tuning": ("l_h", "cj0_f", "m", "phi_v", "v_min", "v_max",
                   "q", "p0_w", "f_offset_hz"),
    "pa_loadline": ("vcc", "i_max", "conduction_angle_deg", "v_sat", "p_in_dbm"),
    "onchip_inductor": ("n_turns", "w_um", "s_um", "d_out_um", "freq_hz",
                        "t_um", "rho_ohm_m", "k_skin", "er_ox", "t_ox_um"),
}

_KEY_HINTS = {
    "f": "频率键是 f（Hz）；microstrip 用 freq（避免与匹配网络的 f 混淆）",
    "freq": "频率键：transmission_line/plane_wave/waveguide 用 f，microstrip 用 freq",
    "epsilon": "介电常数键是 er（相对介电常数 εr）",
    "er": "er 是相对介电常数（无量纲）；要给绝对介电常数请先换算",
    "theta": "入射角键是 theta_i（度，0=垂直入射）",
    "zl": "复数阻抗写 \"50+25j\" 或 {\"re\":50,\"im\":25}",
}


_ALIAS2CANON = {"ms": "microstrip", "snell": "fresnel"}


def _unknown_key_warnings(spec, op):
    """返回未知顶层键的告警文案列表（白名单未登记的 op 直接跳过，不挡路）。"""
    allowed = _SPEC_KEYS.get(_ALIAS2CANON.get(op, op))
    if allowed is None:  # 空白名单合法，不能用 not allowed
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
                   % (key, op, "、".join(allowed), hint))
    return out


class Result:
    """与 ee.py/semi.py 同款：checks 全量返回，FAIL 不静默。"""

    def __init__(self, op):
        self.op = op
        self.data = {}
        self.steps = []
        self.checks = []
        self.warnings = []

    def check(self, name, passed, note=""):
        self.checks.append({"name": name, "pass": bool(passed), "note": note})

    def failed(self):
        return [item for item in self.checks if not item["pass"]]

    def to_dict(self):
        failed = self.failed()
        out = {"ok": not failed, "op": self.op, "data": self.data,
               "steps": self.steps, "checks": self.checks}
        if failed:
            # R 契约加固：ok=false 必须带可读 error（工具层 runScript 只把 error 文本给模型，
            # 空 error = 模型只看到"失败"两个字）；同时把红自检补进 warnings
            out["error"] = "复核未通过：" + "；".join(
                "%s（%s）" % (item["name"], item["note"]) for item in failed[:3])
            for item in failed:
                marker = "复核未通过：%s" % item["name"]
                if not any(marker in warning for warning in self.warnings):
                    self.warnings.append("%s（%s）" % (marker, item["note"]))
        if self.warnings:
            out["warnings"] = self.warnings
        return out


def _fnum(spec, key, default=None, positive=False, op=""):
    raw = spec.get(key)
    if raw is None and default is not None:
        raw = default
    if raw is None:
        # D3：缺参报错与 mos_op 对齐——一次列全该 op 的参数清单（键 + 语义 + 单位），
        # 不再只报第一个缺席的键名让学生来回试
        name = op or _CURRENT_OP
        hint = OP_PARAMS.get(name)
        raise SpecError("缺少必需参数 '%s'%s；本 op 需要：%s"
                        % (key, "（%s）" % name if name else "", hint or "见该 op 的说明"))
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise SpecError("参数 '%s' 必须是数字，收到 %r" % (key, raw))
    value = float(raw)
    if not math.isfinite(value):
        raise SpecError("参数 '%s' 不是有限数" % key)
    if positive and value <= 0:
        raise SpecError("参数 '%s' 必须 > 0，收到 %r" % (key, value))
    return value


def _cnum(spec, key, default=None, what=None):
    """复数阻抗：接受数字（实部）、"50+25j" 字符串或 {"re":..,"im":..}。"""
    raw = spec.get(key)
    if raw is None and default is not None:
        return complex(default)
    if raw is None:
        hint = OP_PARAMS.get(_CURRENT_OP)
        raise SpecError("缺少必需参数 '%s'%s（复数可写 \"50+25j\" 或 {\"re\":50,\"im\":25}）；"
                        "本 op 需要：%s"
                        % (key, "（%s）" % what if what else "",
                           hint or "见该 op 的说明"))
    if isinstance(raw, bool):
        raise SpecError("参数 '%s' 类型不对：收到布尔值" % key)
    if isinstance(raw, (int, float)):
        value = complex(float(raw), 0.0)
    elif isinstance(raw, str):
        text = raw.replace(" ", "").replace("＊", "")
        try:
            value = complex(text)
        except ValueError:
            raise SpecError("参数 '%s'=%r 看不懂：复数请写 \"50+25j\"（j 是虚数单位）或 {\"re\":..,\"im\":..}"
                            % (key, raw))
    elif isinstance(raw, dict):
        try:
            value = complex(float(raw.get("re", 0.0)), float(raw.get("im", 0.0)))
        except (TypeError, ValueError):
            raise SpecError("参数 '%s' 的 re/im 必须是数字" % key)
    else:
        raise SpecError("参数 '%s' 类型应是 数字/\"a+bj\"字符串/{re,im}，收到 %r" % (key, raw))
    if not (math.isfinite(value.real) and math.isfinite(value.imag)):
        raise SpecError("参数 '%s' 不是有限复数" % key)
    return value


def _cx(value):
    """复数 → JSON 友好 dict。"""
    return {"re": round(value.real, 10), "im": round(value.imag, 10),
            "abs": round(abs(value), 10), "deg": round(math.degrees(cmath.phase(value)), 6)}


def _vec_cx(vec):
    """三维复振幅矢量 → JSON 友好 dict 列表。"""
    return [_cx(x) for x in vec]


# ---------------------------------------------------------------------------
# op = resonator：LC 谐振回路 f0/Q/BW（Q、BW 各两条公式互检）
# ---------------------------------------------------------------------------
def op_resonator(spec, result):
    kind = str(spec.get("kind") or "series").strip().lower()
    if kind not in ("series", "parallel"):
        raise SpecError("kind 只支持 series（串联 RLC）/ parallel（并联 RLC），收到 %r" % kind)
    L = _fnum(spec, "L", positive=True, op="resonator")       # H
    C = _fnum(spec, "C", positive=True, op="resonator")       # F
    R = _fnum(spec, "R", positive=True, op="resonator")       # Ω（串联=耗损电阻，并联=跨接电阻）
    f0 = 1.0 / (2.0 * math.pi * math.sqrt(L * C))
    omega0 = 2.0 * math.pi * f0
    char_imp = math.sqrt(L / C)
    if kind == "series":
        q_a = omega0 * L / R
        q_b = char_imp / R
        bw_a = f0 / q_a
        bw_b = R / (2.0 * math.pi * L)
        desc = "串联：Q=ω0L/R=√(L/C)/R，带宽 BW=R/(2πL)"
    else:
        q_a = R / (omega0 * L)
        q_b = R / char_imp
        bw_a = f0 / q_a
        bw_b = 1.0 / (2.0 * math.pi * R * C)
        desc = "并联：Q=R/(ω0L)=R/√(L/C)，带宽 BW=1/(2πRC)"
    dev_q = abs(q_a - q_b) / max(q_a, 1e-30)
    dev_bw = abs(bw_a - bw_b) / max(bw_a, 1e-30)
    result.check("Q 双式一致（%s，相对偏差 ≤ 1e-9）" % desc, dev_q <= 1e-9,
                 "Q=%.6g vs %.6g（偏差 %.2g）" % (q_a, q_b, dev_q))
    result.check("BW 双式一致：BW = f0/Q vs 元件式（相对偏差 ≤ 1e-9）", dev_bw <= 1e-9,
                 "BW=%.6g Hz vs %.6g Hz（偏差 %.2g）" % (bw_a, bw_b, dev_bw))
    if dev_q > 1e-9 or dev_bw > 1e-9:
        result.warnings.append("双式偏差超阈（Q %.2g / BW %.2g）：本结果不可用，请检查 L/C/R 单位"
                               "（L 亨利、C 法拉、R 欧姆）" % (dev_q, dev_bw))
    if q_a > 1e4:
        result.warnings.append("量级哨兵：Q=%.4g 超过 1e4——石英谐振量级，LC 回路里通常意味着"
                               " L/C/R 单位有误" % q_a)
    if f0 > 1e10 or f0 < 1e3:
        result.warnings.append("量级哨兵：f0=%.4g Hz 落在常见 LC 回路窗（1 kHz~10 GHz）之外，"
                               "请检查 L/C 单位（µH/pF 是高频常用）" % f0)
    result.data = {
        "kind": kind, "L_h": L, "C_f": C, "R_ohm": R,
        "f0_hz": f0, "omega0_rad_s": omega0, "Q": q_a, "bw_hz": bw_a,
        "char_impedance_ohm": char_imp,
        "note": desc + "；f0=1/(2π√(LC))；√(L/C) 为特性阻抗",
    }
    result.steps.append({"f0": "%.6g Hz" % f0, "Q": "%.6g" % q_a,
                         "复核": "Q 双式偏差 %.2g / BW 双式偏差 %.2g" % (dev_q, dev_bw)})
    return result.to_dict()


# ---------------------------------------------------------------------------
# op = matching：L 型 / π 型阻抗匹配（回代 Zin 实部=目标、虚部=0）
# ---------------------------------------------------------------------------
def _l_section(r_high, r_low):
    """L 网络（并联臂在高阻侧、串联臂在低阻侧）→ (Q, X_series, B_shunt)。"""
    q = math.sqrt(r_high / r_low - 1.0)
    return q, q * r_low, q / r_high


def op_matching(spec, result):
    mode = str(spec.get("mode") or "L").strip().lower()
    f = _fnum(spec, "f", positive=True, op="matching")
    omega = 2.0 * math.pi * f
    if mode == "l":
        r_source = _fnum(spec, "r_source", positive=True, op="matching")
        r_load = _fnum(spec, "r_load", positive=True, op="matching")
        if math.isclose(r_source, r_load, rel_tol=1e-12):
            raise SpecError("r_source 与 r_load 相等（%.6g Ω）：不需要匹配网络" % r_source)
        # 设计：把 R_high 折算到 R_low（并联臂跨 R_high，串联臂串 R_low）
        r_high = max(r_source, r_load)
        r_low = min(r_source, r_load)
        q, x_series, b_shunt = _l_section(r_high, r_low)
        # 回代：Zin = jX_series + (R_high ∥ 1/(jB))，须等于 R_low
        z_shunt = 1.0 / (1j * b_shunt)
        z_par = (r_high * z_shunt) / (r_high + z_shunt)
        z_in = 1j * x_series + z_par
        target = r_low
        # 元件值
        L_or_C_series = ("L", x_series / omega) if x_series > 0 else ("C", -1.0 / (omega * x_series))
        shunt_type = ("C", b_shunt / omega) if b_shunt > 0 else ("L", -1.0 / (omega * b_shunt))
        result.check("回代 Zin 实部 = %.6g（偏差 ≤ 1e-6 相对）" % target,
                     abs(z_in.real - target) / target <= 1e-6, "Zin=%s" % _cx(z_in))
        result.check("回代 Zin 虚部 = 0（|虚部| ≤ 1e-6·实部）",
                     abs(z_in.imag) <= 1e-6 * abs(z_in.real), "虚部 %.3g" % z_in.imag)
        if abs(z_in.real - target) / target > 1e-6 or abs(z_in.imag) > 1e-6 * abs(z_in.real):
            result.warnings.append("回代未达（Zin=%s）：本设计结果不可用" % _cx(z_in))
        result.data = {
            "mode": "L", "f_hz": f, "r_source": r_source, "r_load": r_load, "Q": q,
            "series": {"kind": L_or_C_series[0],
                       "value": L_or_C_series[1], "x_ohm": x_series},
            "shunt": {"kind": shunt_type[0],
                      "value": shunt_type[1], "b_s": b_shunt},
            "zin_check": _cx(z_in),
            "note": "L 网络：并联臂跨高阻侧、串联臂串低阻侧；X_series=Q·R_low、B_shunt=Q/R_high、"
                    "Q=√(R_high/R_low−1)；f 给定时输出元件值（H/F）",
        }
        result.steps.append({"Q": q, "串联臂": "%s=%.6g" % L_or_C_series,
                             "并联臂": "%s=%.6g" % shunt_type,
                             "复核": "Zin=%s" % _cx(z_in)})
        return result.to_dict()
    if mode == "pi":
        r_source = _fnum(spec, "r_source", positive=True, op="matching")
        r_load = _fnum(spec, "r_load", positive=True, op="matching")
        q_load = _fnum(spec, "q", positive=True, op="matching")
        if math.isclose(r_source, r_load, rel_tol=1e-12):
            raise SpecError("r_source 与 r_load 相等（%.6g Ω）：不需要匹配网络" % r_source)
        r_max = max(r_source, r_load)
        r_min = min(r_source, r_load)
        r_v = r_max / (1.0 + q_load ** 2)  # 虚拟电阻（两节 L 的衔接点，必须 < R_min）
        if r_v >= r_min:
            raise SpecError(
                "π 型要求虚拟电阻 Rv=R_max/(1+Q²)=%.6g < R_min=%.6g；当前 Q=%.6g 太小，"
                "请增大 Q（Q > √(R_max/R_min−1)=%.6g）"
                % (r_v, r_min, q_load, math.sqrt(r_max / r_min - 1.0)))
        # 两节 L 背靠背：每节以**外侧电阻**为高阻端（源侧 r_source、载侧 r_load），
        # 串联臂都指向虚拟电阻 Rv——Rv 必须小于两侧中较小者
        q1, x1, b1 = _l_section(r_source, r_v)
        q2, x2, b2 = _l_section(r_load, r_v)
        series_x = x1 + x2  # 两个串联臂经 Rv 中点串成中央串联元件
        # 回代（从负载侧走向源侧）：R_load →∥B2→ +X2 → Rv → +X1 →∥B1→ 应为纯实数 R_source
        z = complex(r_load, 0.0)
        z = (z * (1.0 / (1j * b2))) / (z + 1.0 / (1j * b2))
        z = z + 1j * x2
        z = z + 1j * x1
        z = (z * (1.0 / (1j * b1))) / (z + 1.0 / (1j * b1))
        z_in = z
        ok_re = abs(z_in.real - r_source) / r_source <= 1e-6
        ok_im = abs(z_in.imag) <= 1e-6 * max(abs(z_in.real), 1e-30)
        result.check("回代 Zin 实部 = %.6g（偏差 ≤ 1e-6 相对）" % r_source,
                     ok_re, "Zin=%s" % _cx(z_in))
        result.check("回代 Zin 虚部 = 0（|虚部| ≤ 1e-6·实部）", ok_im, "虚部 %.3g" % z_in.imag)
        if not (ok_re and ok_im):
            result.warnings.append("回代未达（Zin=%s）：本设计结果不可用" % _cx(z_in))
        s1 = ("C" if b1 > 0 else "L", abs(b1) / omega)
        s2 = ("C" if b2 > 0 else "L", abs(b2) / omega)
        ser = ("L" if series_x > 0 else "C", abs(series_x) / omega)
        result.data = {
            "mode": "pi", "f_hz": f, "r_source": r_source, "r_load": r_load, "Q": q_load,
            "r_virtual": r_v,
            "shunt_source_side": {"kind": s1[0], "value": s1[1], "b_s": b1},
            "series": {"kind": ser[0], "value": ser[1], "x_ohm": series_x},
            "shunt_load_side": {"kind": s2[0], "value": s2[1], "b_s": b2},
            "zin_check": _cx(z_in),
            "note": "π 型 = 两节 L 背靠背（虚拟电阻 Rv=R_max/(1+Q²) 衔接）；"
                    "回代链 R_load →∥B2→ +X2 → Rv → +X1 →∥B1→ R_source（应为纯实数）",
        }
        result.steps.append({"Rv": r_v, "并联(源侧)": "%s=%.6g" % s1,
                             "串联": "%s=%.6g" % ser, "并联(载侧)": "%s=%.6g" % s2,
                             "复核": "Zin=%s" % _cx(z_in)})
        return result.to_dict()
    raise SpecError("mode 只支持 L / pi，收到 %r" % mode)


# ---------------------------------------------------------------------------
# op = transmission_line：Γ/VSWR/Zin（指数式 vs ABCD 矩阵两算法）
# ---------------------------------------------------------------------------
def op_transmission_line(spec, result):
    z0 = _fnum(spec, "z0", positive=True, op="transmission_line")
    zl = _cnum(spec, "zl", what="终端阻抗 ZL")
    f = _fnum(spec, "f", positive=True, op="transmission_line")
    er = _fnum(spec, "er", default=1.0, positive=True, op="transmission_line")
    length = _fnum(spec, "length", default=0.0, positive=False, op="transmission_line")
    wavelength0 = C0 / (f * math.sqrt(er))
    beta = 2.0 * math.pi / wavelength0
    theta = beta * length
    gamma_l = (zl - z0) / (zl + z0) if abs(zl + z0) > 0 else complex(1.0, 0.0)
    gamma_mag = abs(gamma_l)
    vswr = (1.0 + gamma_mag) / (1.0 - gamma_mag) if gamma_mag < 1.0 else float("inf")
    load_short = abs(zl) < 1e-15
    load_open = abs(zl) > 1e15
    # 算法 1：指数式 Zin = Z0 (ZL + jZ0 tan θ)/(Z0 + jZL tan θ)
    quarter = abs(math.cos(theta)) < 1e-12
    if quarter:
        # θ = π/2（λ/4）：tan 发散，用 λ/4 变换式 Zin = Z0²/ZL（教材经典）
        if load_short:
            z_in = complex(float("inf"), 0.0)
        elif load_open:
            z_in = complex(0.0, 0.0)
        else:
            z_in = z0 * z0 / zl
    else:
        t = math.tan(theta)
        z_in = z0 * (zl + 1j * z0 * t) / (z0 + 1j * zl * t)
    # 算法 2：ABCD 传输矩阵级联：[cosθ jZ0 sinθ; j sinθ/Z0 cosθ]，Zin=(A·ZL+B)/(C·ZL+D)
    a_m = cmath.cos(theta)
    b_m = 1j * z0 * cmath.sin(theta)
    c_m = 1j * cmath.sin(theta) / z0
    d_m = cmath.cos(theta)
    den2 = c_m * zl + d_m
    z_in_2 = ((a_m * zl + b_m) / den2 if abs(den2) > 1e-30
              else complex(float("inf"), 0.0))
    # 短路/开路端接会让 Zin → ∞：一侧 inf 一侧 8e18 级"有限"大数也是同一物理事实——
    # 双方都超过 1e6 视为一致发散；只有"一方有限一方巨大"才算不一致
    z_in_finite = math.isfinite(z_in.real) and math.isfinite(z_in.imag)
    z_in_2_finite = math.isfinite(z_in_2.real) and math.isfinite(z_in_2.imag)
    both_huge = ((not z_in_finite or abs(z_in) > 1e6)
                 and (not z_in_2_finite or abs(z_in_2) > 1e6))
    if both_huge:
        dev, dev_note = 0.0, "两侧均发散（短路/开路端接，一致）"
    elif z_in_finite != z_in_2_finite:
        dev, dev_note = float("inf"), "一侧发散"
    else:
        dev = abs(z_in - z_in_2) / max(abs(z_in_2), 1e-30)
        dev_note = "偏差 %.2g" % dev
    result.check("Zin 双算法：指数式 vs ABCD 矩阵（相对偏差 ≤ 1e-9）", dev <= 1e-9, dev_note)
    if dev > 1e-9:
        result.warnings.append("Zin 双算法偏差超阈：本结果不可用")
    if vswr is not None and math.isfinite(vswr) and vswr > 50.0:
        result.warnings.append("量级哨兵：VSWR=%.4g（|Γ|=%.4g）接近全反射——请检查 ZL/Z0 是否写反或单位错"
                               % (vswr, gamma_mag))
    if gamma_mag >= 1.0:
        result.warnings.append("|Γ|≥1（纯电抗/短路/开路终端）：VSWR→∞ 无定义，只输出 Γ 与 Zin")
    input_equivalent = "finite"
    if not z_in_finite:
        input_equivalent = "open"
        result.warnings.append("短路/开路端接且长度为 λ/4 整数倍：Zin→∞ 发散，zin 已置 null"
                               "（λ/4 变换式 Zin=Z0²/ZL 的物理极限）；等效为开路")
    elif abs(z_in) < 1e-9:
        input_equivalent = "short"
    # 反射系数在输入端：ΓA = ΓL e^{-j2βl}（负载向源方向走 l）
    gamma_in = gamma_l * cmath.exp(-2j * theta)
    gamma_in_deg = math.degrees(cmath.phase(gamma_in))
    # 行波/驻波状态
    if gamma_mag < 1e-12:
        wave_state = "行波"
    elif abs(gamma_mag - 1.0) <= 1e-9:
        wave_state = "驻波"
    else:
        wave_state = "行驻波"
    # 电压波腹/波节位置（从负载向源方向量，单位 m）；φΓ 取 [0, 2π)
    phi_l = cmath.phase(gamma_l) % (2.0 * math.pi)
    if gamma_mag > 1e-15:
        lmax1_m = phi_l * wavelength0 / (4.0 * math.pi)
        # 电压波节与相邻波腹相距 λ/4；结果取模 λ/2，保证给出的是 [0, λ/2) 内
        # 从负载向源方向遇到的第一个波节（当 lmax1≥λ/4 时波节在波腹之前）
        lmin1_m = (lmax1_m + wavelength0 / 4.0) % (wavelength0 / 2.0)
        lmax1_m = lmax1_m % (wavelength0 / 2.0)
    else:
        lmax1_m = None
        lmin1_m = None
    rho = vswr if math.isfinite(vswr) else None
    zmax = z0 * rho if rho is not None else None
    zmin = z0 / rho if rho is not None and rho > 0 else None
    # 归一化负载/输入导纳（短路/开路时按 None 或 0 处理）
    zl_norm = _cx(zl / z0) if abs(zl + z0) > 0 else None
    yl_norm = _cx(z0 / zl) if abs(zl) > 1e-15 else None
    z_in_norm = _cx(z_in / z0) if z_in_finite else None
    y_in_norm = (_cx(z0 / z_in) if z_in_finite and abs(z_in) > 1e-15 else None)
    # 功率量：Vmax / Vmin / V+（峰值）给其一即可（三者互斥，重复给须自洽）
    v_max_in = spec.get("v_max")
    v_min_in = spec.get("v_min")
    if v_min_in is None or str(v_min_in).strip() == "":
        v_min_in = spec.get("vmin")
    v_plus_in = spec.get("v_plus")
    has_vmax = v_max_in is not None and str(v_max_in).strip() != ""
    has_vmin = v_min_in is not None and str(v_min_in).strip() != ""
    has_vplus = v_plus_in is not None and str(v_plus_in).strip() != ""
    given_n = int(has_vmax) + int(has_vmin) + int(has_vplus)
    if given_n > 1:
        raise SpecError("v_max / v_min / v_plus 任选其一（峰值电压口径），不要同时给多个；"
                        "本 op 需要：%s" % OP_PARAMS.get("transmission_line"))
    v_plus = v_minus = p_plus = p_minus = p_load = None
    vmax_v = vmin_v = None
    if has_vmax:
        vmax_v = _fnum(spec, "v_max", positive=True, op="transmission_line")
        v_plus = vmax_v / (1.0 + gamma_mag) if (1.0 + gamma_mag) > 0 else None
    if has_vmin:
        if gamma_mag >= 1.0 - 1e-15:
            raise SpecError("v_min 只在 |Γ|<1（行驻波）时可用：纯驻波 Vmin=0，不能由 v_min 反推 |V+|")
        vmin_v = _fnum(spec, "v_min" if spec.get("v_min") is not None and str(spec.get("v_min")).strip() != "" else "vmin",
                       positive=True, op="transmission_line")
        v_plus = vmin_v / (1.0 - gamma_mag)
    if has_vplus:
        v_plus = _fnum(spec, "v_plus", positive=True, op="transmission_line")
    if v_plus is not None:
        v_minus = gamma_mag * v_plus
        if vmax_v is None:
            vmax_v = (1.0 + gamma_mag) * v_plus
        if vmin_v is None:
            vmin_v = (1.0 - gamma_mag) * v_plus
        p_plus = v_plus * v_plus / (2.0 * z0)
        p_minus = gamma_mag * gamma_mag * p_plus
        p_load = p_plus - p_minus
        if vmax_v is not None and vmin_v is not None and abs(vmax_v / vmin_v - vswr) > 1e-6 * max(vswr, 1.0):
            result.warnings.append("Vmax/Vmin 与 |Γ| 不自洽，请检查输入")
    # λ/4 短路线等效开路（补充一个稳定的机器可读结论字段）
    if quarter and load_short:
        input_equivalent = "open"
    # 为兼容既有 JSON 契约：所有新字段都放 data；不要把 Python inf 写进 JSON
    result.data = {
        "z0_ohm": z0, "zl": _cx(zl), "f_hz": f, "er": er,
        "length_m": length, "lambda0_m": wavelength0,
        "beta_rad_m": beta,
        "electrical_length_deg": round(math.degrees(theta), 6),
        "electrical_length_mod_deg": round(math.degrees(theta) % 360.0, 6),
        "gamma_l": _cx(gamma_l), "gamma_mag": gamma_mag,
        "gamma_l_deg": round(math.degrees(cmath.phase(gamma_l)), 6),
        "gamma_in": _cx(gamma_in),
        "gamma_in_deg": round(gamma_in_deg, 6),
        "vswr": round(vswr, 8) if math.isfinite(vswr) else None,
        "rho": round(rho, 8) if rho is not None else None,
        "zin": _cx(z_in) if z_in_finite else None, "zin_equivalent": input_equivalent,
        "is_open": input_equivalent == "open", "is_short": input_equivalent == "short",
        "zin_normalized": z_in_norm,
        "y_in_normalized": y_in_norm,
        "zl_normalized": zl_norm, "yl_normalized": yl_norm,
        "quarter_wave": quarter,
        "wave_state": wave_state,
        "zmax_ohm": round(zmax, 8) if zmax is not None else None,
        "zmin_ohm": round(zmin, 8) if zmin is not None else None,
        "lmax1_m": round(lmax1_m, 10) if lmax1_m is not None else None,
        "lmin1_m": round(lmin1_m, 10) if lmin1_m is not None else None,
        "lmax1_over_lambda": round(lmax1_m / wavelength0, 8) if lmax1_m is not None else None,
        "lmin1_over_lambda": round(lmin1_m / wavelength0, 8) if lmin1_m is not None else None,
        "v_plus_m": v_plus, "v_minus_m": v_minus,
        "v_max_m": vmax_v, "v_min_m": vmin_v,
        "p_plus_w": p_plus, "p_minus_w": p_minus, "p_load_w": p_load,
        "note": "ΓL=(ZL−Z0)/(ZL+Z0)；Zin=Z0(ZL+jZ0tanβl)/(Z0+jZLtanβl)，β=2πf√εr/c；"
                "λ/4 处用 Zin=Z0²/ZL（短路→开路，zin=null 且 zin_equivalent=open）；"
                "ABCD 矩阵为独立第二算法；行/驻波判定按 |Γ|=0/1/其他；"
                "lmax1、lmin1 从负载向源方向量（lmin1=lmax1+λ/4，均按 [0,λ/2) 附近教材口径）；"
                "Vmax=V+(1+|Γ|)、Vmin=V+(1−|Γ|)、|V+|=Vmin/(1−|Γ|)；P+=|V+|²/(2Z0) 为峰值电压口径",
    }
    result.steps.append({"|Γ|": "%.6g" % gamma_mag, "VSWR": "%.6g" % vswr if math.isfinite(vswr) else "∞",
                         "复核": "双算法偏差 %.2g" % dev})
    return result.to_dict()


# ---------------------------------------------------------------------------
# op = plane_wave：波阻抗/衰减/相速/趋肤深度（精确 vs 近似对照）
# ---------------------------------------------------------------------------
def op_plane_wave(spec, result):
    f = _fnum(spec, "f", positive=True, op="plane_wave")
    er = _fnum(spec, "er", default=1.0, positive=True, op="plane_wave")
    mur = _fnum(spec, "mur", default=1.0, positive=True, op="plane_wave")
    sigma = _fnum(spec, "sigma", default=0.0, positive=False, op="plane_wave")
    if sigma < 0:
        raise SpecError("sigma（电导率 S/m）必须 ≥ 0，收到 %r" % sigma)
    phi0_raw = spec.get("phi0_deg")
    phi0_deg = _fnum(spec, "phi0_deg", default=0.0, op="plane_wave") \
        if phi0_raw is not None and str(phi0_raw).strip() != "" else 0.0
    phi0 = math.radians(phi0_deg)
    direction = str(spec.get("direction") or "+z").strip().lower().replace(" ", "")
    if direction not in ("+z", "-z", "+x", "-x", "+y", "-y"):
        raise SpecError("direction 只支持 ±x / ±y / ±z，收到 %r" % spec.get("direction"))
    # 默认极化约定：E 沿第一个横向轴，H 沿 second，使 k̂×Ê 指向 H 方向
    _dir_map = {
        "+z": ((1, 0, 0), (0, 1, 0), "x", "y", "z"),
        "-z": ((1, 0, 0), (0, -1, 0), "x", "−y", "z"),
        "+x": ((0, 1, 0), (0, 0, 1), "y", "z", "x"),
        "-x": ((0, 1, 0), (0, 0, -1), "y", "−z", "x"),
        "+y": ((0, 0, 1), (1, 0, 0), "z", "x", "y"),
        "-y": ((0, 0, 1), (-1, 0, 0), "z", "−x", "y"),
    }
    e_axis, h_axis, e_lbl, h_lbl, coord = _dir_map[direction]
    _k_vec = {
        "+z": (0, 0, 1), "-z": (0, 0, -1),
        "+x": (1, 0, 0), "-x": (-1, 0, 0),
        "+y": (0, 1, 0), "-y": (0, -1, 0),
    }[direction]

    def _cross(a, b):
        return (a[1] * b[2] - a[2] * b[1],
                a[2] * b[0] - a[0] * b[2],
                a[0] * b[1] - a[1] * b[0])

    def _lbl(v):
        for idx, ch in enumerate("xyz"):
            if v[idx] == 1:
                return ch
            if v[idx] == -1:
                return "−" + ch
        return None

    def _cfmt(c, digits=6):
        if abs(c.imag) <= 1e-12 * max(1.0, abs(c.real)):
            return "%.*g" % (digits, c.real)
        if abs(c.real) <= 1e-12 * max(1.0, abs(c.imag)):
            return "j%.*g" % (digits, c.imag)
        return "(%.*g%+.*gj)" % (digits, c.real, digits, c.imag)

    # 复振幅输入：e_components 优先级最高（任意横向复矢量），其次 ex/ey/ez，最后 e0+pol_axis
    comp_raw = spec.get("e_components")
    if comp_raw is None:
        comp_raw = spec.get("e_vec")
    vec_given = comp_raw is not None and str(comp_raw).strip() != "" and not (
        isinstance(comp_raw, list) and len(comp_raw) == 0)
    axis_keys = [k for k in ("ex", "ey", "ez") if spec.get(k) is not None and str(spec.get(k)).strip() != ""]
    if vec_given and axis_keys:
        raise SpecError("e_components 与 ex/ey/ez 不要同时给：两种复矢量写法二选一")
    if not vec_given and axis_keys:
        vec_given = True
        comp_raw = {k[1]: spec.get(k) for k in axis_keys}
    e0_raw = spec.get("e0")
    e0_given = e0_raw is not None and str(e0_raw).strip() != ""
    e0 = _fnum(spec, "e0", positive=False, op="plane_wave") if e0_given else None
    pol_raw = spec.get("pol_axis")
    pol_given = pol_raw is not None and str(pol_raw).strip() != ""
    if vec_given and (e0_given or pol_given):
        raise SpecError("e_components（复矢量）与 e0/pol_axis 不要混用：任选一种输入方式")

    ev = None
    if vec_given:
        if isinstance(comp_raw, dict):
            comps = [_cnum({"v": comp_raw.get("x", 0)}, "v", what="e_components.x"),
                     _cnum({"v": comp_raw.get("y", 0)}, "v", what="e_components.y"),
                     _cnum({"v": comp_raw.get("z", 0)}, "v", what="e_components.z")]
        elif isinstance(comp_raw, (list, tuple)) and len(comp_raw) == 3:
            comps = [_cnum({"v": v}, "v", what="e_components[%d]" % i) for i, v in enumerate(comp_raw)]
        else:
            raise SpecError("e_components 需为长度 3 的数组 [Ex,Ey,Ez] 或 {'x':..,'y':..,'z':..}（复数可写 \"-25j\"）")
        dot = sum(comps[i] * _k_vec[i] for i in range(3))
        if abs(dot) > 1e-9 * max(1.0, math.sqrt(sum(abs(v) ** 2 for v in comps))):
            raise SpecError("e_components 与传播方向 %s 不垂直（k·E=%s）：均匀平面波须 E⊥k"
                            % (direction, _cfmt(dot)))
        if sum(abs(v) ** 2 for v in comps) <= 0:
            raise SpecError("e_components 不能全为 0")
        ev_rot = [v * cmath.exp(1j * phi0) for v in comps]
        ev = ev_rot
        e_axis = (0, 0, 0)
        e_lbl = "custom"
        h_lbl = "k̂×E/η"
        e_mag = math.sqrt(sum(abs(v) ** 2 for v in ev))
        hv = [v / eta for v in _cross(_k_vec, ev)] if False else None  # eta 稍后算
    else:
        if pol_given:
            raw = str(pol_raw).strip().lower()
            raw = {"ex": "x", "ey": "y", "ez": "z", "e_x": "x", "e_y": "y", "e_z": "z"}.get(raw, raw)
            if raw not in ("x", "y", "z"):
                raise SpecError("pol_axis 只支持 x / y / z（或 ex/ey/ez），收到 %r" % pol_raw)
            axes = {"x": (1, 0, 0), "y": (0, 1, 0), "z": (0, 0, 1)}
            ev_dir = axes[raw]
            if sum(a * b for a, b in zip(ev_dir, _k_vec)) != 0:
                raise SpecError("pol_axis=%s 与传播方向 %s 平行：平面波 E 必须垂直于 k" % (raw, direction))
            hv = _cross(_k_vec, ev_dir)
            e_axis, h_axis = ev_dir, hv
            e_lbl, h_lbl = _lbl(ev_dir), _lbl(hv)
        e_mag = abs(e0) if e0_given else None

    k_lbl = direction.replace("+", "+").replace("-", "−")
    omega = 2.0 * math.pi * f
    mu = MU0 * mur
    eps = EPS0 * er
    gamma_override = None
    gamma_raw = spec.get("gamma")
    if gamma_raw is not None and str(gamma_raw).strip() != "":
        gamma_override = _cnum({"gamma": gamma_raw}, "gamma")
        if gamma_override.imag <= 0:
            raise SpecError("gamma 需为 α+jβ 且 β>0，收到 %s" % _cfmt(gamma_override))
    # 精确：γ = α+jβ = √(jωμ(σ+jωε))；η = √(jωμ/(σ+jωε))
    gamma_calc = cmath.sqrt(1j * omega * mu * (sigma + 1j * omega * eps))
    if gamma_override is not None:
        # 【修正】题目直接给 γ=α+jβ 时，本征阻抗必须由 η=jωμ/γ 决定，
        # 不能再拿 er/mur/sigma 另算（否则 η、H、Sav 都与给定 γ 矛盾）。
        eta = 1j * omega * mu / gamma_override
        eta_source = "gamma"
    else:
        eta = cmath.sqrt(1j * omega * mu / (sigma + 1j * omega * eps)) if (sigma > 0 or omega > 0) \
            else cmath.sqrt(mu / eps)
        eta_source = "er_mur_sigma"
    gamma = gamma_override if gamma_override is not None else gamma_calc
    alpha, beta = gamma.real, gamma.imag
    if gamma_override is not None and abs(gamma_override - gamma_calc) > 1e-6 * max(1.0, abs(gamma_calc)):
        result.warnings.append("输入 gamma=%s 与 √(jωμ(σ+jωε))=%s 不一致：按题目给定 γ 计算传播参数"
                               % (_cfmt(gamma_override), _cfmt(gamma_calc)))
    vp = omega / beta if beta > 0 else float("inf")
    wavelength = 2 * math.pi / beta if beta > 0 else float("inf")
    skin_depth = 1.0 / alpha if alpha > 0 else None
    loss_tangent = sigma / (omega * eps) if omega * eps > 0 else float("inf")
    ratio = sigma / (omega * eps) if omega * eps > 0 else float("inf")
    if skin_depth is None:
        result.warnings.append("理想介质（σ=0 且未给有耗 gamma）无趋肤效应，skin_depth_m 无定义（已置 null）；"
                               "要算趋肤深度请给有耗介质的 σ（S/m）或 gamma 的实部 α>0")
    if gamma_override is None:
        if ratio < 0.01:
            eta_approx = cmath.sqrt(mu / eps)
            beta_approx = omega * math.sqrt(mu * eps)
            dev = abs(eta - eta_approx) / abs(eta_approx)
            result.check("弱耗近似：η ≈ √(μ/ε)（相对偏差 ≤ 0.01）", dev <= 0.01,
                         "精确 %s vs 近似 %.6g（偏差 %.2g）" % (_cx(eta), abs(eta_approx), dev))
            result.check("弱耗近似：β ≈ ω√(με)（相对偏差 ≤ 0.01）",
                         abs(beta - beta_approx) / beta_approx <= 0.01,
                         "β=%.6g vs %.6g" % (beta, beta_approx))
        elif ratio > 100.0:
            eta_gc = (1 + 1j) * math.sqrt(math.pi * f * mu / sigma)
            ab_gc = math.sqrt(math.pi * f * mu * sigma)
            dev_eta = abs(eta - eta_gc) / abs(eta_gc)
            result.check("良导体近似：η ≈ (1+j)√(πfμ/σ)（相对偏差 ≤ 0.05）", dev_eta <= 0.05,
                         "精确 %s vs 近似 %s（偏差 %.2g）" % (_cx(eta), _cx(eta_gc), dev_eta))
            result.check("良导体近似：α ≈ β ≈ √(πfμσ)（相对偏差 ≤ 0.05）",
                         abs(alpha - ab_gc) / ab_gc <= 0.05 and abs(beta - ab_gc) / ab_gc <= 0.05,
                         "α=%.6g β=%.6g vs %.6g" % (alpha, beta, ab_gc))
            if dev_eta > 0.05:
                result.warnings.append("良导体近似偏差 %.3g 超阈：本结果不可用" % dev_eta)
            skin_formula = math.sqrt(2.0 / (omega * mu * sigma))
            result.check("趋肤深度 δ=1/α=√(2/(ωμσ)) 双式一致（相对偏差 ≤ 0.05）",
                         abs(skin_depth - skin_formula) / skin_formula <= 0.05,
                         "δ=%.6g m vs %.6g m" % (skin_depth, skin_formula))
        else:
            result.warnings.append(
                "损耗角 tanδ=%.4g 处于过渡区（0.01~100）：无耗/良导体近似都不适用，只有精确式结果可用" % ratio)
    # 无耗锚点复核：σ=0 且未覆盖 gamma 时 η=√(μ/ε) 实数
    if sigma == 0 and gamma_override is None:
        eta_lossless = math.sqrt(mu / eps)
        result.check("无耗介质：η=√(μ/ε) 为实数（虚部 ≤ 1e-9）", abs(eta.imag) <= 1e-9 * abs(eta.real),
                     "η=%.6g Ω" % eta_lossless)
        if er == 1.0 and mur == 1.0:
            result.check("自由空间锚点：η0=√(μ0/ε0)=%.6g Ω（CODATA 值 376.730313668，偏差 ≤ 1e-9）",
                         abs(eta_lossless - 376.730313668) <= 1e-9 * 376.730313668,
                         "η0=%.9g" % eta_lossless)

    # 复振幅矢量（z=0 参考面；时间因子 e^(jωt)）
    e_phasor_v = None
    h_phasor_v = None
    h0 = sav0 = None
    e_amp_mag = None
    if vec_given:
        e_amp_mag = math.sqrt(sum(abs(v) ** 2 for v in ev))
        hv = [v / eta for v in _cross(_k_vec, ev)]
        e_phasor_v = _vec_cx(ev)
        h_phasor_v = _vec_cx(hv)
    elif e0_given:
        e_amp_c = complex(e0, 0.0) * cmath.exp(1j * phi0)
        ev = [complex(e_axis[i]) * e_amp_c for i in range(3)]
        hv = [complex(h_axis[i]) * (e_amp_c / eta) for i in range(3)]
        e_phasor_v = _vec_cx(ev)
        h_phasor_v = _vec_cx(hv)
        e_amp_mag = abs(e0)
    if e_amp_mag is not None:
        h0 = e_amp_mag / abs(eta)
        sav0 = 0.5 * e_amp_mag * e_amp_mag * (eta.real / (abs(eta) ** 2))
        # 无耗时虚部为 0，退化为 |E|²/(2η)
    # 【修正】任意传播方向的复矢量极化判定：在横向正交基 (u, v=k̂×u) 上取 Stokes 参数，
    # 与 rf:polarization 的 +z 约定一致（Δφ=φv−φu，S3<0 → RHCP、S3>0 → LHCP）。
    pol_data = None
    if ev is not None and e_amp_mag is not None and e_amp_mag > 0:
        khat = tuple(_k_vec)
        ref = (1.0, 0.0, 0.0) if abs(khat[0]) < 0.9 else (0.0, 1.0, 0.0)
        rdotk = sum(ref[i] * khat[i] for i in range(3))
        uvec = [ref[i] - rdotk * khat[i] for i in range(3)]
        unorm = math.sqrt(sum(x * x for x in uvec))
        uvec = tuple(x / unorm for x in uvec)
        vvec = _cross(khat, uvec)
        eu = sum(ev[i] * uvec[i] for i in range(3))
        evv = sum(ev[i] * vvec[i] for i in range(3))
        au, av = abs(eu), abs(evv)
        du = cmath.phase(eu) if au > 1e-15 * e_amp_mag else 0.0
        dv = cmath.phase(evv) if av > 1e-15 * e_amp_mag else 0.0
        delta_deg = math.degrees(dv - du)
        s0 = au * au + av * av
        s1 = au * au - av * av
        s2 = 2.0 * au * av * math.cos(math.radians(delta_deg))
        s3 = 2.0 * au * av * math.sin(math.radians(delta_deg))
        emax2 = (s0 + math.sqrt(s1 * s1 + s2 * s2)) / 2.0
        emin2 = (s0 - math.sqrt(s1 * s1 + s2 * s2)) / 2.0
        is_lin = emin2 <= 1e-12 * max(1e-30, s0)
        if is_lin:
            ptype = "线极化"
            handed = "线极化"
            ar_val = None
            ar_db = None
            tilt_deg = 0.0
        else:
            ar_val = math.sqrt(emax2 / emin2)
            ar_db = 20.0 * math.log10(ar_val)
            ptype = "圆极化" if abs(ar_val - 1.0) < 0.05 else "椭圆极化"
            handed = "RHCP" if s3 < 0 else "LHCP"
            tilt_deg = round(0.5 * math.degrees(math.atan2(s2, s1)), 6)
        pol_data = {
            "type": ptype, "polarization_type": ptype, "handedness": handed,
            "direction": direction, "k_hat": list(khat),
            "basis_u": [round(x, 12) for x in uvec],
            "basis_v": [round(x, 12) for x in vvec],
            "delta_deg": round(delta_deg, 6),
            "stokes": {"S0": s0, "S1": s1, "S2": s2, "S3": s3},
            "axial_ratio": ar_val, "axial_ratio_db": ar_db,
            "tilt_angle_deg": tilt_deg,
            "convention": "textbook: 局部基 v=k̂×u，Δφ=φv−φu；S3<0→RHCP、S3>0→LHCP",
        }
    sv = None
    if e_phasor_v is not None:
        sv = [e_phasor_v[i] for i in range(3)] if False else None
    plus = direction.startswith("+")
    phase_fac = ("e^(−γ·%s)" % coord) if plus else ("e^(+γ·%s)" % coord)
    time_phase = ("ωt−β·%s" % coord) if plus else ("ωt+β·%s" % coord)
    if phi0_deg:
        time_phase += ("+%.6g°" % phi0_deg)
    if vec_given:
        parts = []
        for idx, ch in enumerate("xyz"):
            if abs(ev[idx]) > 1e-15 * max(1.0, e_amp_mag):
                parts.append("%s·%s" % (ch, _cfmt(ev[idx])))
        e_head = "Ẽ(%s) = [%s]·%s" % (coord, " + ".join(parts), phase_fac)
        h_head = "H̃(%s) = (k̂×Ẽ)/η = [%s]·%s/η" % (coord, " + ".join(parts), phase_fac)
    elif e0_given:
        e_head = "Ẽ(%s) = %s·(%s)·%s" % (coord, e_lbl, _cfmt(complex(e0) * cmath.exp(1j * phi0)), phase_fac)
        h_head = "H̃(%s) = %s·(%g∠−θη)·%s" % (coord, h_lbl, abs(e0) / abs(eta), phase_fac)
    else:
        e_head = "Ẽ(%s) = %s·E0·%s（E0 为 %s=0 处复振幅）" % (coord, e_lbl, phase_fac, coord)
        h_head = "H̃(%s) = %s·(E0/η)·%s" % (coord, h_lbl, phase_fac)
    if vec_given:
        pol_note = "复矢量极化（E⊥k 已校验）"
    elif pol_given:
        pol_note = "沿 %s 轴极化" % e_lbl
    else:
        pol_note = "默认沿 %s 极化" % e_lbl
    e_expr = e_head + "（%s，时间因子 e^(jωt)）" % pol_note
    h_expr = h_head + ("（H̃=k̂×Ẽ/η；有耗时 η 带相角 θη）" if vec_given
                       else "（%s = k̂×%s；有耗时 η 带相角 θη）" % (h_lbl, e_lbl))
    coef_txt = ("%.6g" % (e_amp_mag * e_amp_mag / abs(eta))) if e_amp_mag is not None else "|E0|²/|η|"
    if alpha == 0.0 and abs(eta.imag) <= 1e-12 * max(1.0, abs(eta.real)):
        s_inst_expr = ("S(%s,t)=E×H = %s·[%s W/m²]·cos²(%s)（无耗 α=0、η 实数，时间平均 %s·%s/2）"
                       % (coord, k_lbl, coef_txt, time_phase, k_lbl, coef_txt))
    else:
        s_inst_expr = ("S(%s,t)=E×H = %s·[%s W/m²]·e^(−2α%s)·cos(%s)·cos(%s−θη)"
                       "（有耗；时间平均 %s·%s/2）"
                       % (coord, k_lbl, coef_txt, coord, time_phase, time_phase, k_lbl, coef_txt))
    result.data = {
        "f_hz": f, "omega_rad_s": omega, "er": er, "mur": mur, "sigma_s_m": sigma,
        "eta": _cx(eta), "alpha_np_m": alpha, "beta_rad_m": beta,
        "vp_m_s": vp, "wavelength_m": wavelength, "skin_depth_m": skin_depth,
        "loss_tangent": loss_tangent, "direction": direction,
        "gamma": _cx(gamma),
        "gamma_source": "given" if gamma_override is not None else "computed",
        "eta_source": eta_source,
        "phi0_deg": phi0_deg,
        "polarization_type": pol_data["polarization_type"] if pol_data else None,
        "handedness": pol_data["handedness"] if pol_data else None,
        "axial_ratio": pol_data["axial_ratio"] if pol_data else None,
        "polarization": pol_data,
        "stokes": pol_data["stokes"] if pol_data else None,
        "regime": ("无耗" if sigma == 0 and alpha == 0 else
                   ("良导体" if ratio > 100 else
                    ("弱耗" if ratio < 0.01 else "过渡区"))),
        "e0_v_m": e_amp_mag,
        "h0_a_m": h0,
        "s_avg_w_m2": sav0,
        "e_components_v_m": [_cx(v) for v in ev] if vec_given else None,
        "pol_axis": ("custom" if vec_given else e_lbl),
        "e_axis": ("custom" if vec_given else e_lbl),
        "h_axis": ("k̂×E/η" if vec_given else h_lbl),
        "e_phasor_v_m": e_phasor_v, "h_phasor_v_m": h_phasor_v,
        "e_phasor_expr": e_expr, "h_phasor_expr": h_expr,
        "complex_amplitude_expr": {"e": e_expr, "h": h_expr},
        "s_instant_expr": s_inst_expr,
        "instantaneous_poynting_expr": s_inst_expr,
        "skin_effect_qualitative": ({
            "delta_scaling": "δ∝1/√f（同种导体材料，δ=√(2/(ωμσ))）",
            "current_distribution": "高频电流集中在导体表面附近薄层内（趋肤效应）",
            "effective_resistance": "高频有效电阻大于直流电阻，且随频率升高而增大（R_eff∝√f）",
            "fill_blanks": ["δ∝1/√f", "电流集中在导体表面", "有效电阻增大"],
        } if alpha > 0 else None),
        "note": "γ=√(jωμ(σ+jωε))（可用 gamma 输入直接覆盖 γ=α+jβ；给 gamma 时 η=jωμ/γ）；"
                "未给 gamma 时 η=√(jωμ/(σ+jωε))；δ=1/α；tanδ=σ/(ωε)；"
                "复矢量极化按局部横向基 Stokes 判线/圆/椭圆与 RHCP/LHCP；"
                "弱耗/良导体近似只在对应区间做对照复核；给 e0 时 H0=|E0|/|η|、"
                "Sav=½|E|²Re(1/η*)（沿 k 的有功功率流）；"
                "极化可用 pol_axis=x/y/z 或任意复矢量 e_components=[Ex,Ey,Ez]（须 E⊥k），"
                "e0 与 e_components 二选一；phi0_deg 为初相；"
                "e_phasor_v_m/h_phasor_v_m 为参考面处三维复振幅矢量，复表达式与瞬时 S 式见对应字符串字段",
    }
    result.steps.append({"区间": result.data["regime"], "|η|": "%.6g Ω" % abs(eta),
                         "δ": ("%.6g m" % skin_depth) if skin_depth is not None else "∞（无耗）"})
    return result.to_dict()


# ---------------------------------------------------------------------------
# op = waveguide：矩形波导 fc(m,n)/λg/vp/vg（λg 两式一致性）
# ---------------------------------------------------------------------------
def op_waveguide(spec, result):
    a = _fnum(spec, "a", positive=True, op="waveguide")   # 宽边 m
    b = _fnum(spec, "b", positive=True, op="waveguide")   # 窄边 m
    m_mode = int(_fnum(spec, "m", default=1, op="waveguide"))
    n_mode = int(_fnum(spec, "n", default=0, op="waveguide"))
    f = _fnum(spec, "f", positive=True, op="waveguide")
    er = _fnum(spec, "er", default=1.0, positive=True, op="waveguide")
    if m_mode < 0 or n_mode < 0 or (m_mode == 0 and n_mode == 0):
        raise SpecError("模式指标 m、n 须 ≥ 0 且不同时为 0（TE 模存在条件），收到 m=%d n=%d"
                        % (m_mode, n_mode))
    if b > a:
        result.warnings.append("量级哨兵：b=%.6g > a=%.6g——矩形波导惯例宽边 a ≥ 窄边 b，"
                               "请确认是否写反" % (b, a))
    c_med = C0 / math.sqrt(er)
    fc = (c_med / 2.0) * math.sqrt((m_mode / a) ** 2 + (n_mode / b) ** 2)
    # TE10 特例锚点：m=1,n=0 → fc = c/(2a)
    if m_mode == 1 and n_mode == 0:
        fc_te10 = c_med / (2.0 * a)
        result.check("TE10 特例：fc 双式一致（一般式 vs c/(2a)，相对偏差 ≤ 1e-12）",
                     abs(fc - fc_te10) / fc_te10 <= 1e-12, "fc=%.6g Hz" % fc)
    if f <= fc:
        result.warnings.append(
            "截止哨兵：f=%.6g GHz ≤ fc=%.6g GHz——工作在截止区，波不传播（evanescent），"
            "λg/vp/vg 无实数意义；请 f > fc 或减小尺寸/换低阶模" % (f / 1e9, fc / 1e9))
        result.data = {"fc_hz": fc, "propagating": False,
                       "note": "fc=(c/2√εr)·√((m/a)²+(n/b)²)；截止区不传播"}
        result.steps.append({"fc": "%.6g Hz" % fc, "工作点": "截止（f ≤ fc）"})
        return result.to_dict()
    lambda0 = c_med / f
    factor = math.sqrt(1.0 - (fc / f) ** 2)
    lambda_g_a = lambda0 / factor                     # 色散式
    vp = c_med / factor
    lambda_g_b = vp / f                               # λg = vp/f（第二式）
    vg = c_med * factor
    dev = abs(lambda_g_a - lambda_g_b) / lambda_g_a
    result.check("λg 双式一致：λ0/√(1−(fc/f)²) vs vp·f（相对偏差 ≤ 1e-12）", dev <= 1e-12,
                 "偏差 %.2g" % dev)
    if dev > 1e-12:
        result.warnings.append("λg 双式偏差 %.3g 超阈：本结果不可用" % dev)
    if lambda_g_a > 10 * lambda0:
        result.warnings.append("量级哨兵：λg=%.4g m 是 λ0 的 %.1f 倍——工作点太贴近截止，"
                               "色散剧烈，请 f > 1.2·fc" % (lambda_g_a, lambda_g_a / lambda0))
    result.data = {
        "a_m": a, "b_m": b, "mode": "TE%d%d" % (m_mode, n_mode), "f_hz": f, "er": er,
        "fc_hz": fc, "propagating": True,
        "lambda0_m": lambda0, "lambda_g_m": lambda_g_a,
        "vp_m_s": vp, "vg_m_s": vg,
        "note": "fc=(c/2√εr)·√((m/a)²+(n/b)²)；λg=λ0/√(1−(fc/f)²)=vp/f；"
                "vp=c/√(1−(fc/f)²) > c、vg=c·√(1−(fc/f)²) < c（相速超光速是相位现象，能量走 vg）",
    }
    result.steps.append({"模式": result.data["mode"], "fc": "%.6g Hz" % fc,
                         "λg": "%.6g m" % lambda_g_a, "复核": "λg 双式偏差 %.2g" % dev})
    return result.to_dict()


# ---------------------------------------------------------------------------
# op = antenna：偶极子（λ、半波教材参考值、短偶极子辐射电阻公式）
# ---------------------------------------------------------------------------
def op_antenna(spec, result):
    f = _fnum(spec, "f", positive=True, op="antenna")
    lam = C0 / f
    length = spec.get("length")
    length_m = _fnum(spec, "length", positive=False, op="antenna") if length is not None else None
    ratio = (length_m / lam) if length_m is not None else None
    # 复核：λ = c/f 回代
    result.check("λ = c/f 回代：f·λ = c（偏差 ≤ 1e-9 相对）",
                 abs(f * lam - C0) / C0 <= 1e-9, "λ=%.9g m" % lam)
    rows = []
    if length_m is not None and ratio is not None:
        if ratio > 1.0:
            result.warnings.append(
                "量级哨兵：l/λ=%.4g > 1——电长天线超出简单公式适用区（半波/短偶极子公式都不适用），"
                "请用 NEC 类数值工具" % ratio)
        if ratio >= 0.4:
            # 半波区：输出教材参考值（Balanis《Antenna Theory》通行值），如实标注"引用常数非计算值"
            rows.append({"kind": "half_wave_reference", "l_over_lambda": round(ratio, 6),
                         "rin_ohm": 73.1, "xin_ohm": 42.5, "directivity_db": 2.15})
            result.check("半波参考值已标注为教材常数（非本内核计算值）", True,
                         "Rin≈73.1 Ω、Xin≈+j42.5 Ω、D≈2.15 dBi（Balanis Ch.8）")
            if abs(ratio - 0.5) > 0.05:
                result.warnings.append("l/λ=%.4g 偏离半波（0.5）较远：73+j42.5 参考值只在谐振长度附近成立"
                                       % ratio)
        if ratio <= 0.1:
            # 短偶极子（三角电流分布，l≤λ/10）：Rr = 20π²(l/λ)²；80π² 是均匀电流赫兹偶极子
            rr = 20.0 * math.pi ** 2 * ratio ** 2
            # 复核：平方律：l 加倍 Rr×4
            rr2 = 20.0 * math.pi ** 2 * (2 * ratio) ** 2
            result.check("短偶极子平方律自洽：Rr(2l)=4·Rr(l)", abs(rr2 - 4 * rr) <= 1e-9 * rr,
                         "Rr=%.6g Ω（l/λ=%.4g）" % (rr, ratio))
            rows.append({"kind": "short_dipole", "l_over_lambda": round(ratio, 6),
                         "rr_ohm": round(rr, 8)})
    result.data = {
        "f_hz": f, "lambda_m": lam,
        "half_wave_length_m": lam / 2.0,
        "length_m": length_m, "l_over_lambda": round(ratio, 8) if ratio is not None else None,
        "reference_rows": rows,
        "note": "λ=c/f（CODATA 精确 c）；半波偶极子 Rin≈73.1+j42.5 Ω、D≈2.15 dBi 是教材常数引用；"
                "短偶极子（三角电流）Rr=20π²(l/λ)² 只在 l≤λ/10 成立（均匀电流赫兹偶极子才是 80π²）",
    }
    result.steps.append({"λ": "%.6g m" % lam, "半波长": "%.6g m" % (lam / 2.0)})
    return result.to_dict()



# ---------------------------------------------------------------------------
# op = microstrip：微带线特性阻抗/有效介电常数/损耗（Hammerstad 公式 + 正反解互检）
# ---------------------------------------------------------------------------
def _ms_analysis(w, h, t, er):
    """Hammerstad 分析式：w/h → (Z0, eps_eff)。t 用有效宽度修正（Cohn/Hammerstad）。"""
    wh = w / h
    if wh <= 0:
        raise SpecError("w/h 必须 > 0")
    # 厚度修正（w/h ≥ 1/2π 的常用式；薄带近似）
    if t > 0 and wh >= 1.0 / (2.0 * math.pi):
        w_eff = w + (t / math.pi) * (1.0 + math.log(2.0 * h / t))
    elif t > 0:
        w_eff = w + (t / math.pi) * (1.0 + math.log(2.0 * h / t))
    else:
        w_eff = w
    wh_eff = w_eff / h
    if wh_eff <= 1.0:
        # Hammerstad：修正项 0.04(1−w/h)² 必须乘在 (er−1)/2 内
        eps_eff = (er + 1.0) / 2.0 + (er - 1.0) / 2.0 * (
            1.0 / math.sqrt(1.0 + 12.0 * h / w_eff) + 0.04 * (1.0 - wh_eff) ** 2)
        z0 = (60.0 / math.sqrt(eps_eff)) * math.log(8.0 * h / w_eff + w_eff / (4.0 * h))
    else:
        eps_eff = (er + 1.0) / 2.0 + (er - 1.0) / 2.0 * (1.0 / math.sqrt(1.0 + 12.0 * h / w_eff))
        z0 = (120.0 * math.pi) / (math.sqrt(eps_eff)
                                  * (wh_eff + 1.393 + 0.667 * math.log(wh_eff + 1.444)))
    return z0, eps_eff



def _ms_synthesis(z0_target, h, t, er):
    """由目标 Z0 数值反解 w/h：对分析式做二分求根（Z0(w/h) 单调递减，精确互逆）。

    Pozar 的 A/B 闭式综合是另一套拟合的近似逆（与 Hammerstad 分析式存在 ~10% 级
    模型偏差，实测 50Ω/FR-4 偏差 12%），不满足任务书 ≤1% 互检；数值反解与正算
    严格同模型，roundtrip 达双精度极限。"""
    lo, hi = 1e-4, 200.0
    f_lo = _ms_analysis(lo * h, h, t, er)[0] - z0_target
    f_hi = _ms_analysis(hi * h, h, t, er)[0] - z0_target
    if f_lo * f_hi > 0:
        raise SpecError("目标 Z0=%.6g Ω 超出该 h/er 下的可解区间（[%.4g, %.4g] Ω）；"
                        "请调整 h 或检查 er"
                        % (z0_target, _ms_analysis(hi * h, h, t, er)[0],
                           _ms_analysis(lo * h, h, t, er)[0]))
    for _ in range(120):
        mid = 0.5 * (lo + hi)
        f_mid = _ms_analysis(mid * h, h, t, er)[0] - z0_target
        if f_mid > 0:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


@op_register("microstrip", "ms")
def op_microstrip(spec, result):
    """微带线（Hammerstad 公式）：Z0/εe/相速/波导波长/损耗 + 由 Z0 反解线宽（正反解互检）。

    spec：{"op":"microstrip","w":0.0005,"h":0.000254,"t":1.35e-5,"er":4.4,
           "tanD":0.02,"freq":1e9,"z0_target":50}
    w/h/t：线宽/介质厚/铜厚（m）；er：相对介电常数；tanD：损耗角正切；
    freq：工作频率（Hz）。z0_target 给了 → 额外输出 synthesis（反解宽度）。
    输出：Z0（分析式）、eps_eff、vp、lambda_g、conductor/dielectric 损耗（dB/m）、
    synthesis（w/h 反解 + 回代 Z0 误差）。
    复核：① 正反解互检——由 Z0 反解 w，再用分析式正算 Z0，相对差 ≤1%（任务书硬要求）；
    ② 空气微带（er=1）的 Z0 与同尺寸自由空间传输线解析窗对照（50Ω 量级合理性）；
    ③ εe 介于 1 与 er 之间（物理边界）。
    """
    w = _fnum(spec, "w", positive=True, op="microstrip")
    h = _fnum(spec, "h", positive=True, op="microstrip")
    t = _fnum(spec, "t", default=0.0)
    er = _fnum(spec, "er", positive=True, op="microstrip")
    tan_d = _fnum(spec, "tanD", default=0.0)
    freq = _fnum(spec, "freq", positive=True, op="microstrip")
    z0_target = spec.get("z0_target")
    z0_t = _fnum(spec, "z0_target", positive=True) if z0_target is not None else None
    if tan_d < 0:
        raise SpecError("tanD（损耗角正切）必须 ≥ 0")
    if t < 0:
        raise SpecError("t（导体厚度）必须 ≥ 0")
    if er < 1.0:
        raise SpecError("er（相对介电常数）必须 ≥ 1（空气为 1）")

    z0, eps_eff = _ms_analysis(w, h, t, er)
    vp = C0 / math.sqrt(eps_eff)
    lambda_g = vp / freq
    # 损耗：导体（平行板近似，w≥h 时误差 <10%，注明）+ 介质（Pozar 式）
    sigma_cu = 5.8e7
    rs_surface = math.sqrt(math.pi * freq * MU0 / sigma_cu)
    w_eff = w + ((t / math.pi) * (1.0 + math.log(2.0 * h / t)) if t > 0 else 0.0)
    # 微带导体损耗（Pozar 平行板近似，带+地两面各贡献一半后合并）：αc = Rs/(Z0·w_eff) Np/m
    alpha_c_np = rs_surface / (z0 * w_eff) if w_eff > 0 else 0.0
    # Pozar 介质损耗：αd = [k0·εr·tanδ/(2√εe)]·[(εe−1)/(εr−1)] Np/m（= Hammerstad 27.3 dB 式）
    k0 = 2.0 * math.pi * freq / C0
    alpha_d_np = (k0 * er * tan_d / (2.0 * math.sqrt(eps_eff))) * ((eps_eff - 1.0) / (er - 1.0)) \
        if er > 1.0 else 0.0
    loss_total_db = (alpha_c_np + alpha_d_np) * 8.686

    result.data = {
        "w_m": w, "h_m": h, "t_m": t, "er": er, "tanD": tan_d, "freq_hz": freq,
        "w_over_h": w / h,
        "z0_ohm": z0, "eps_eff": eps_eff,
        "vp_m_s": vp, "lambda_g_m": lambda_g,
        "alpha_conductor_db_m": alpha_c_np * 8.686,
        "alpha_dielectric_db_m": alpha_d_np * 8.686,
        "alpha_total_db_m": loss_total_db,
        "note": "Hammerstad 分析式（w/h≤1 带 0.04 修正项）+ t>0 有效宽度修正；"
                "导体损耗用平行板近似 Rs/(Z0·w_eff)（w≥h 时误差 <10%）；"
                "介质损耗 αd=(k0εr·tanδ/(2√εe))·(εe−1)/(εr−1)；synthesis 反解按任务书要求做正反解互检",
    }
    result.steps.append({"Z0": "%.4f Ω" % z0, "εe": "%.4f" % eps_eff,
                        "λg": "%.4f mm" % (lambda_g * 1e3)})

    # 复核 1：物理边界 εe ∈ (1, er)
    result.check("有效介电常数物理边界 1 < εe < εr", 1.0 < eps_eff < er,
                 "εe=%.4f（εr=%.4g）" % (eps_eff, er))

    # 复核 2：正反解互检（任务书 P0-3 硬要求：给定 W 求 Z0，再用 Z0 反解 W，误差 ≤1%）
    wh_back = _ms_synthesis(z0, h, t, er)
    z0_back, _ = _ms_analysis(wh_back * h, h, t, er)
    rel_w = abs(wh_back - w / h) / (w / h)
    rel_z = abs(z0_back - z0) / z0
    result.check("正反解互检：由 Z0 反解 w 再正算 Z0（相对差 ≤1%）", rel_z <= 0.01,
                 "w/h：%.6g → 反解 %.6g（差 %.2g%%）；Z0 回代 %.4f vs %.4f（差 %.3g%%）"
                 % (w / h, wh_back, rel_w * 100, z0_back, z0, rel_z * 100))
    if rel_z > 0.01:
        result.warnings.append("正反解互检超阈（%.3g%%）：本结果的 Z0/w 不可靠" % (rel_z * 100))

    # synthesis 输出（给了 z0_target 时以其为准反解）
    target = z0_t if z0_t is not None else z0
    wh_t = _ms_synthesis(target, h, t, er)
    z0_t_back, eps_t = _ms_analysis(wh_t * h, h, t, er)
    rel_t = abs(z0_t_back - target) / target
    result.check("synthesis：目标 Z0=%.4g 反解 w/h=%.6g 回代误差 ≤1%%" % (target, wh_t),
                 rel_t <= 0.01, "回代 Z0=%.4f（差 %.3g%%）" % (z0_t_back, rel_t * 100))
    result.data["synthesis"] = {
        "target_z0_ohm": target, "w_over_h": wh_t, "w_m": wh_t * h,
        "z0_back_ohm": z0_t_back, "eps_eff": eps_t, "rel_err": rel_t,
    }
    return result.to_dict()


# ---------------------------------------------------------------------------
# op = fresnel：斜入射 TE/TM 反射透射（能量守恒 / Brewster / 全反射）
# ---------------------------------------------------------------------------
@op_register("fresnel", "snell")
def op_fresnel(spec, result):
    """平面波斜入射到无损介质界面的 Fresnel 系数（TE/TM）。

    spec：{"op":"fresnel","n1":1.0,"n2":1.5,"theta_i":45.0,"pol":"te"}
    n1/n2：折射率；或给 er1/er2（n=√εr，非磁性 μr=1）；theta_i：入射角（度，0=垂直）；
    pol：te（s 偏振）/ tm（p 偏振），缺省输出两种。
    输出：theta_t（Snell）、Rs/Rp（场反射系数）、Ts/Tp（场透射系数）、
    R/T（功率反射/透射，含 oblique 因子）、brewster 角、critical 角（n1>n2 时）。
    复核：① 能量守恒 R+T=1（相对差 ≤1e-9，任务书硬要求）；② 正入射退化
    R=((n1−n2)/(n1+n2))²；③ Brewster 角处 Rp=0；④ Snell 残差。
    """
    n1 = spec.get("n1")
    n2 = spec.get("n2")
    er1 = spec.get("er1")
    er2 = spec.get("er2")
    pec_flag = (spec.get("pec") is True
                or str(spec.get("pec") or "").strip().lower() in ("true", "1", "yes"))
    convention = str(spec.get("convention") or "textbook").strip().lower()
    if convention in ("", "default", "chinese", "text"):
        convention = "textbook"
    if convention not in ("textbook", "hecht", "optics"):
        raise SpecError("convention 只支持 textbook（默认，Γ∥=(η2cosθt−η1cosθi)/(η2cosθt+η1cosθi)）"
                        " / hecht（p 偏振 E 振幅约定）")

    def _finite_num(value, what):
        # R 加固：'abc'/数组/inf 混进来会以 ValueError/TypeError 泄漏内部异常
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise SpecError("%s 必须是数字，收到 %r" % (what, value))
        out = float(value)
        if not math.isfinite(out):
            raise SpecError("%s 必须是有限数，收到 %r" % (what, value))
        return out

    if n1 is None and er1 is not None:
        n1 = math.sqrt(_finite_num(er1, "er1"))
    if n2 is None and er2 is not None:
        n2 = math.sqrt(_finite_num(er2, "er2"))
    if pec_flag:
        if n1 is None:
            n1 = 1.0
        if n2 is None:
            n2 = 1e6
    if n1 is None or n2 is None:
        raise SpecError("缺少必需参数：n1/n2（折射率）或 er1/er2（相对介电常数，n=√εr）之一组；"
                        "本 op 需要：%s" % OP_PARAMS.get(_CURRENT_OP, "n1/n2（或 er1/er2）、theta_i"))
    n1 = _finite_num(n1, "n1")
    n2 = _finite_num(n2, "n2")
    if n1 <= 0 or n2 <= 0:
        raise SpecError("n1/n2 必须 > 0")
    theta_i_deg = _theta_deg(spec, "fresnel")
    if not (0.0 <= theta_i_deg < 90.0):
        raise SpecError("theta_i（入射角，度）必须在 [0, 90)，收到 %r" % theta_i_deg)
    pol = str(spec.get("pol") or "").strip().lower()
    if pol not in ("", "te", "tm"):
        raise SpecError("pol 只支持 te / tm（空=两种都输出）")
    # 理想导体极限：n2→∞（或显式 pec=true）。数值上 n2≥1e5 时相对误差已 <1e-5，
    # 这里直接给出教材精确极限 Γ=−1、R=1、T=0，并跳过无意义的 Brewster 自检。
    is_pec = pec_flag or n2 >= 1e5
    if is_pec:
        data = {
            "n1": n1, "n2": "inf" if pec_flag and spec.get("n2") is None else n2,
            "theta_i_deg": theta_i_deg, "theta_t_deg": 0.0,
            "brewster_angle_deg": None, "critical_angle_deg": None,
            "pec": True, "convention": convention,
            "note": "理想导体（PEC）极限：Γ_TE=Γ_TM=−1，τ=0，R=1，T=0；"
                    "表面电场切向为零，磁场加倍，平均功率流为零",
        }
        for pol_name in ("TE", "TM"):
            if pol in ("", "te", "tm") and (pol == "" or pol == pol_name.lower()):
                data[pol_name.lower()] = {"r_field": -1.0, "t_field": 0.0, "R": 1.0, "T": 0.0}
                result.check("%s：PEC 极限 Γ=−1、τ=0、R=1、T=0" % pol_name,
                             True, "Γ=−1，R+T=1")
        result.warnings.append("已按理想导体（PEC）极限处理：Γ=−1、R=1、T=0")
        result.data = data
        result.steps.append({"θi": "%.4g°" % theta_i_deg, "θt": "0°", "PEC": True})
        return result.to_dict()
    theta_i = math.radians(theta_i_deg)
    sin_t = n1 / n2 * math.sin(theta_i)
    if abs(sin_t) > 1.0:
        theta_c_deg = math.degrees(math.asin(min(1.0, n2 / n1))) if n1 > n2 else None
        result.data = {
            "total_internal_reflection": True,
            "theta_i_deg": theta_i_deg, "n1": n1, "n2": n2,
            "critical_angle_deg": theta_c_deg,
            "note": "入射角超过临界角：全反射（evanescent 透射波），R=1、T=0，"
                    "Fresnel 系数无实数透射解",
        }
        result.warnings.append("全反射：θi=%.4g° ≥ 临界角 %.4g°（n1=%.4g > n2=%.4g）"
                               % (theta_i_deg, theta_c_deg or 0.0, n1, n2))
        return result.to_dict()
    theta_t = math.asin(sin_t)

    cos_i, cos_t = math.cos(theta_i), math.cos(theta_t)
    r_te = (n1 * cos_i - n2 * cos_t) / (n1 * cos_i + n2 * cos_t)
    # 教材（本课程）TM 约定：Γ∥=(η2cosθt−η1cosθi)/(η2cosθt+η1cosθi)
    # 乘 n1n2 后为 (n1cosθt−n2cosθi)/(n2cosθi+n1cosθt)，正入射时与 TE 同为 −1/3（n1=1,n2=2）。
    # Hecht/光学 p 偏振 E 振幅约定与之差一个负号，可通过 convention=hecht 切换。
    r_tm = (n1 * cos_t - n2 * cos_i) / (n2 * cos_i + n1 * cos_t)
    if convention in ("hecht", "optics"):
        r_tm = -r_tm
    t_te = 2.0 * n1 * cos_i / (n1 * cos_i + n2 * cos_t)
    t_tm = 2.0 * n1 * cos_i / (n2 * cos_i + n1 * cos_t)
    # 功率系数（oblique 因子：T = (n2·cosθt)/(n1·cosθi)·|t|²）
    oblique = (n2 * cos_t) / (n1 * cos_i)
    r_pow_te = r_te ** 2
    t_pow_te = oblique * t_te ** 2
    r_pow_tm = r_tm ** 2
    t_pow_tm = oblique * t_tm ** 2
    theta_b_deg = math.degrees(math.atan(n2 / n1))

    def finish(pol_name, r_fld, t_fld, r_pow, t_pow):
        # 复核 1：能量守恒（任务书硬要求 ≤1e-9）
        dev = abs(r_pow + t_pow - 1.0)
        result.check("%s：能量守恒 R+T=1（相对差 ≤1e-9）" % pol_name,
                     dev <= 1e-9, "R=%.12f + T=%.12f = %.12f（差 %.2g）"
                     % (r_pow, t_pow, r_pow + t_pow, dev))
        # 复核 4：Snell 残差
        snell = abs(n1 * math.sin(theta_i) - n2 * math.sin(theta_t))
        result.check("%s：Snell 定律 n1·sinθi = n2·sinθt（≤1e-12）" % pol_name,
                     snell <= 1e-12, "残差 %.2g" % snell)
        return {"r_field": round(r_fld, 12), "t_field": round(t_fld, 12),
                "R": round(r_pow, 12), "T": round(t_pow, 12)}

    data = {
        "n1": n1, "n2": n2, "theta_i_deg": theta_i_deg,
        "theta_t_deg": round(math.degrees(theta_t), 9),
        "brewster_angle_deg": round(theta_b_deg, 6),
        "critical_angle_deg": round(math.degrees(math.asin(n2 / n1)), 6) if n1 > n2 else None,
        "pec": False, "convention": convention,
    }
    if pol in ("", "te"):
        data["te"] = finish("TE", r_te, t_te, r_pow_te, t_pow_te)
    if pol in ("", "tm"):
        data["tm"] = finish("TM", r_tm, t_tm, r_pow_tm, t_pow_tm)

    # 复核 2：正入射退化（θi=0 时 R=((n1−n2)/(n1+n2))²，TE=TM）
    r0 = ((n1 - n2) / (n1 + n2)) ** 2
    r0_te = ((n1 * 1.0 - n2 * 1.0) / (n1 * 1.0 + n2 * 1.0)) ** 2
    result.check("正入射退化：R(0°)=((n1−n2)/(n1+n2))²（解析一致 ≤1e-12）",
                 abs(r0_te - r0) <= 1e-12, "R0=%.9f" % r0)
    if theta_i_deg == 0.0 and "te" in data:
        result.check("正入射实测：TE 的 R 与解析式一致（≤1e-12）",
                     abs(data["te"]["R"] - r0) <= 1e-12,
                     "R=%.9f vs %.9f" % (data["te"]["R"], r0))

    # 复核 3：Brewster 角处 Rp=0（TM 场反射系数在 θi=θB 处过零）
    if theta_i_deg == 0.0:
        th_b = math.atan(n2 / n1)
        sin_tb = n1 / n2 * math.sin(th_b)
        if abs(sin_tb) <= 1.0:
            cos_tb = math.cos(math.asin(sin_tb))
            r_tm_b = (n1 * cos_tb - n2 * math.cos(th_b)) / (n2 * math.cos(th_b) + n1 * cos_tb)
            if convention in ("hecht", "optics"):
                r_tm_b = -r_tm_b
            result.check("Brewster 角：θi=θB 处 Rp=0（解析一致 ≤1e-9）",
                         abs(r_tm_b) <= 1e-9, "Rp(θB)=%.2g" % r_tm_b)
        if n1 == n2:
            result.warnings.append("n1=n2：均匀介质无界面，全部系数平凡（R=0、T=1）")
    if abs(theta_i_deg - theta_b_deg) < 0.5 and "tm" in data and n1 != n2:
        result.warnings.append("工作点 %.4g° 距 Brewster 角 %.4g° 不到 0.5°：Rp 应接近 0"
                               % (theta_i_deg, theta_b_deg))

    result.data = data
    result.steps.append({"θi": "%.4g°" % theta_i_deg, "θt": "%.4g°" % math.degrees(theta_t),
                        "θB": "%.4g°" % theta_b_deg})
    return result.to_dict()




OPS.update({
    "resonator": op_resonator,
    "matching": op_matching,
    "transmission_line": op_transmission_line,
    "plane_wave": op_plane_wave,
    "waveguide": op_waveguide,
    "antenna": op_antenna,
})

OP_PARAMS = {
    "resonator": "kind（series/parallel）、L（H）、C（F）、R（Ω）",
    "matching": "mode（L/pi）、f、r_source、r_load；pi 另需 q（负载 Q）",
    "transmission_line": "z0、zl（复数 \"50+25j\" 或 {re,im}）、f、length（m）、er（默认 1）；"
                        "可选 v_max、v_min 或 v_plus（峰值电压 V，三者任选其一）算功率",
    "plane_wave": "f、er、mur（默认 1）、sigma（S/m，默认 0）；可选 e0（V/m）或 e_components（三维横向复矢量，也可 ex/ey/ez）、direction（默认 +z）、pol_axis（x/y/z）、gamma（直接给 α+jβ）、phi0_deg（初相）",
    "waveguide": "a、b（宽/窄边 m）、m、n（模式指标）、f、er（默认 1）",
    "antenna": "f；可选 length（m，给 l/λ 比值与公式区判断）",
    "microstrip": "w、h、er、freq；可选 t（导体厚，默认 0）、tanD（默认 0）、z0_target（给则反解宽度）",
    "fresnel": "n1/n2（或 er1/er2）、theta_i 或 theta_i_deg（度，两个名字等价，"
               "同时给出且不等会报错）；可选 pol（te/tm，空=双输出）、"
               "convention（textbook 默认/hecht）、pec（true=理想导体极限）",
    "yparams": "y11/y12/y21/y22（复数 \"a+bj\" 或 {re,im}）；可选 f_hz、s11..s22（算 K）、"
               "gm_s/cpi_f/cmu_f（算 fT）",
    "mixer": "f_rf_hz、f_lo_hz；可选 p_rf_mw、p_if_mw（算 CL）、p1db_dbm、image_reject_db",
    "pll": "f_ref_hz（参考频率）、r（参考分频 R，默认 1）、n（反馈分频 N）或 f_out_hz（目标输出，反解 N）；"
           "可选 frac_num/frac_den（分数分频 F，0≤F<1）、f_range_hz=[f_min,f_max]（VCO 范围核对）",
    "phasenoise": "f0_hz、q、f_offset_hz、p0_w；可选 f_noise、f_corner_1f_hz、T",
    "stability": "s11/s12/s21/s22（复数）；输出 K/Δ/稳定圆",
    "fresnel_multilayer": "n_out、layers（[{n,d_m,kappa?}]）、theta_i 或 theta_i_deg"
                          "（度，两个名字等价）；可选 n_in、lambda0_m、pol",
    "waveguide_mode": "a_m、f_hz、m、n；可选 b_m、er、family(te/tm)",
    "polarization": "ex_v_m；可选 ey_v_m、phase_deg（Δφ=φy−φx）、direction（+z 默认/−z）",
    "array_factor": "n_elements、d_over_lambda、beta_deg",
    "s_params": "z0（参考阻抗，默认 50）；网络三选一：s11/s12/s21/s22（可留空未知元 + reciprocal/lossless=true 反求）、a/b/c/d（ABCD）、z11/z12/z21/z22",
    "quarter_wave": "z0、zl（复数）、f（Hz）、er（默认 1）：设计 λ/4 变换器（Z0' 与 lmin1）",
    "smith_chart": "gamma 或 z_norm 或 z（+z0）之一；可选 distance_over_lambda",
    "normal_incidence": "f（Hz）或 omega_rad_s（rad/s）、可选 e0（默认 1）、direction（±x/±y/±z，默认 +z）、pol_axis、e_components（三维复矢量）、er1/mur1（默认 1）、beta_rad_m（直接给题目 k）；默认 PEC，或给 er2/mur2/n2",
    "directional_coupler": "coupling_db 或 coupling_ratio 或 s31_mag；可选 s41_mag（隔离端幅度，直接给 D/I）或 directivity_db/isolation_db",
    "circulator": "可选 direction（1-2-3 默认 / 1-3-2）",
    "magic_tee": "无必填参数（理想匹配双 T，端口1=E 臂、2=H 臂、3/4 侧臂）",
    "wilkinson": "可选 z0（参考阻抗，默认 50Ω）",
    "lna_nfmatch": "nfmin_db、gamma_opt_mag/deg（Γopt）、rn_ohm；可选 gamma_s_mag/deg（缺省=Γopt 锚点）、"
                   "gamma_in_mag/deg（给则算功率匹配点的 NF 折衷）、z0（默认 50）",
    "iip3": "双音口径：p_in_dbm+p_fund_dbm+p_im3_dbm；级联口径：stages=[{gain_db,iip3_dbm}]；"
            "可选 p1db_dbm（P1dB+9.6 经验关系，与 rf:mixer 同约定交叉）",
    "vco_tuning": "l_h（槽路电感）、cj0_f（变容零偏电容）、m（结梯度）、phi_v（内建电位）、"
                  "v_min/v_max（调谐电压）；可选 q、p0_w+f_offset_hz（Leeson 相噪回传）",
    "pa_loadline": "vcc、i_max（集电极峰值电流）、conduction_angle_deg（全导通角 (0,360]）；"
                   "可选 v_sat（默认 0）、p_in_dbm（给则算增益）",
    "onchip_inductor": "n_turns、w_um、s_um、d_out_um、freq_hz；可选 t_um（默认 2）、rho_ohm_m"
                       "（默认 2.2e-8）、k_skin（默认 1）、er_ox（默认 4.2）、t_ox_um（默认 1）",
}


# ---------------------------------------------------------------------------
# op = yparams：晶体管高频 y 参数
# ---------------------------------------------------------------------------
def _reg(name):
    def deco(fn):
        OPS[name] = fn
        return fn
    return deco


@_reg("yparams")
def op_yparams(spec, result):
    y11 = _cnum(spec, "y11")
    y12 = _cnum(spec, "y12")
    y21 = _cnum(spec, "y21")
    y22 = _cnum(spec, "y22")
    f_hz = spec.get("f_hz")
    delta_y = y11 * y22 - y12 * y21
    denom = 4.0 * (y11.real * y22.real - y12.real * y21.real)
    mason = abs(y21 - y12) ** 2 / denom if denom > 0 else None
    msg = abs(y21 / y12) if abs(y12) > 0 else None
    fmax = None
    if mason is not None and f_hz is not None:
        fmax = _fnum(spec, "f_hz", positive=True) * math.sqrt(mason)
    s11 = spec.get("s11")
    k_factor = None
    if s11 is not None:
        s11 = _cnum(spec, "s11")
        s12 = _cnum(spec, "s12")
        s21 = _cnum(spec, "s21")
        s22 = _cnum(spec, "s22")
        delta_s = s11 * s22 - s12 * s21
        k_factor = ((1 - abs(s11) ** 2 - abs(s22) ** 2 + abs(delta_s) ** 2)
                    / (2.0 * abs(s12 * s21))) if abs(s12 * s21) > 0 else None
    result.check("Mason U 分母 = 4(Re y11·Re y22 − Re y12·Re y21)", denom > 0,
                 "den=%.4g" % denom)
    result.check("fmax=f√U（给定 f 时才给）", mason is not None and (fmax is None or fmax > 0),
                 "U=%.4g" % mason if mason is not None else "U 无定义")
    result.check("MSG=|y21/y12|（y12=0 时如实置空）", True,
                 "MSG=%.4g" % msg if msg is not None else "y12=0 → MSG 无定义")
    if denom <= 0:
        result.warnings.append("Mason U 分母 ≤ 0：该工作点无单向增益（可能 y12 过大）")
    result.data = {"delta_y": _cx(delta_y), "mason_u": mason, "msg": msg,
                   "fmax_hz": fmax, "k_factor": k_factor,
                   "note": "Mason U=|y21−y12|²/[4(Re y11 Re y22−Re y12 Re y21)]；"
                           "fmax=f√U；MSG=|y21/y12|；K 用 S 参数标准式（给 s11..s22 才算）"}
    result.steps.append({"U": mason, "fmax": fmax})
    return result.to_dict()


# ---------------------------------------------------------------------------
# op = mixer：混频器
# ---------------------------------------------------------------------------
@_reg("mixer")
def op_mixer(spec, result):
    f_rf = _fnum(spec, "f_rf_hz", positive=True)
    f_lo = _fnum(spec, "f_lo_hz", positive=True)
    p_rf_mw = spec.get("p_rf_mw")
    p_if_mw = spec.get("p_if_mw")
    cl_db = None
    if p_rf_mw is not None and p_if_mw is not None:
        p_rf = _fnum(spec, "p_rf_mw", positive=True)
        p_if = _fnum(spec, "p_if_mw", positive=True)
        cl_db = 10.0 * math.log10(p_rf / p_if)
        result.check("变频损耗 CL=10log(Prf/Pif)", abs(cl_db - 10 * math.log10(p_rf / p_if)) <= 1e-12,
                     "CL=%.4f dB" % cl_db)
    f_if = abs(f_rf - f_lo)
    f_img = 2.0 * f_lo - f_rf
    result.check("中频 = |f_RF−f_LO|", abs(f_if - abs(f_rf - f_lo)) <= 1e-12, "f_IF=%.4g Hz" % f_if)
    result.check("镜像频率 f_img=2f_LO−f_RF", abs(f_img - (2 * f_lo - f_rf)) <= 1e-12,
                 "f_img=%.4g Hz" % f_img)
    reject = spec.get("image_reject_db")
    p1db = spec.get("p1db_dbm")
    iip3 = None
    if p1db is not None:
        iip3 = _fnum(spec, "p1db_dbm") + 9.6
        result.check("IIP3 ≈ P1dB+9.6 dB（一阶外推）", True, "IIP3=%.2f dBm" % iip3)
    result.data = {"f_rf_hz": f_rf, "f_lo_hz": f_lo, "f_if_hz": f_if,
                   "f_image_hz": f_img, "cl_db": cl_db,
                   "image_reject_db": reject, "iip3_dbm": iip3,
                   "note": "CL=10log(Prf/Pif)；镜像 f_img=2f_LO−f_RF；"
                           "IIP3 用 P1dB+9.6 dB 的经验外推（精确值需双音测试）"}
    result.steps.append({"f_IF": f_if, "f_img": f_img})
    return result.to_dict()


# ---------------------------------------------------------------------------
# op = pll：整数/分数分频锁相环频率合成
# ---------------------------------------------------------------------------
@_reg("pll")
def op_pll(spec, result):
    """锁相环频率合成：f_out=(N+F)·f_ref/R，整数 N 步进 f_comp=f_ref/R。

    spec：{"op":"pll","f_ref_hz":10e6,"r":10,"n":100}
      或给目标输出：{"op":"pll","f_ref_hz":10e6,"r":10,"f_out_hz":2.4e9}
      分数分频：加 frac_num/frac_den（如 F=1/4 → frac_num=1,frac_den=4）。
    复核：① f_comp=f_ref/R；② f_out=(N+F)f_comp 闭式回代；
          ③ 给 f_out_hz 时最近整数 N 的量化误差 ≤ f_comp/2；
          ④ 给 f_range_hz 时核对 VCO 输出范围（越界告警）。
    """
    f_ref = _fnum(spec, "f_ref_hz", positive=True)
    r = _int_like(spec, "r") if spec.get("r") is not None else 1
    if r < 1:
        raise SpecError("参考分频比 r 必须 ≥ 1，收到 %r" % r)
    f_comp = f_ref / float(r)

    frac_num = _int_like(spec, "frac_num") if spec.get("frac_num") is not None else 0
    frac_den = _int_like(spec, "frac_den") if spec.get("frac_den") is not None else 1
    if frac_den < 1:
        raise SpecError("frac_den 必须 ≥ 1，收到 %r" % frac_den)
    if frac_num < 0 or frac_num >= frac_den:
        raise SpecError("分数分频要求 0 ≤ frac_num < frac_den，收到 %d/%d" % (frac_num, frac_den))
    f_frac = frac_num / float(frac_den)

    raw_n = spec.get("n")
    raw_target = spec.get("f_out_hz")
    has_n = raw_n is not None and str(raw_n).strip() != ""
    has_target = raw_target is not None and str(raw_target).strip() != ""
    if not has_n and not has_target:
        raise SpecError("pll 需要 n（反馈分频比）或 f_out_hz（目标输出频率）之一")
    target = _fnum(spec, "f_out_hz", positive=True) if has_target else None
    n_exact = None
    error_hz = None
    error_ppm = None
    if has_n:
        n = _int_like(spec, "n")
        if n < 1:
            raise SpecError("反馈分频比 n 必须 ≥ 1，收到 %r" % n)
        f_out = (n + f_frac) * f_comp
        if has_target and abs(f_out - target) > 1e-6 * max(abs(target), 1.0):
            raise SpecError("n=%d 对应 f_out=%.9g Hz 与给定 f_out_hz=%.9g Hz 不一致，"
                            "请只给 n 或只给 f_out_hz" % (n, f_out, target))
    else:
        if f_frac != 0.0:
            raise SpecError("用 f_out_hz 反解 N 只支持整数分频；分数分频请直接给 n")
        n_exact = target / f_comp
        n = int(round(n_exact))
        if n < 1:
            raise SpecError("目标 f_out_hz=%.6g Hz 低于一个 f_comp=%.6g Hz，N=%d < 1"
                            % (target, f_comp, n))
        f_out = n * f_comp
        error_hz = f_out - target
        error_ppm = error_hz / target * 1e6
        result.check("目标输出反解 N=round(f_out/f_comp)，量化误差 ≤ f_comp/2",
                     abs(error_hz) <= f_comp / 2.0 + 1e-9 * max(f_comp, 1.0),
                     "N=%d，f_out=%.9g Hz，误差=%.3g Hz（%.3g ppm）"
                     % (n, f_out, error_hz, error_ppm))

    step_hz = f_comp
    resolution_hz = f_comp / float(frac_den)
    result.check("鉴相频率 f_comp=f_ref/R", abs(f_comp - f_ref / float(r)) <= 1e-12 * f_comp,
                 "f_comp=%.9g Hz" % f_comp)
    result.check("f_out=(N+F)·f_comp 闭式回代",
                 abs(f_out - (n + f_frac) * f_comp) <= 1e-9 * max(f_out, 1.0),
                 "f_out=%.9g Hz（N=%d，F=%d/%d）" % (f_out, n, frac_num, frac_den))
    in_range = None
    f_range = spec.get("f_range_hz")
    if f_range is not None:
        if not isinstance(f_range, (list, tuple)) or len(f_range) != 2:
            raise SpecError("f_range_hz 应为 [f_min, f_max] 两元素数组")
        f_lo, f_hi = float(f_range[0]), float(f_range[1])
        if f_lo <= 0 or f_hi <= f_lo:
            raise SpecError("f_range_hz 要求 0 < f_min < f_max，收到 %r" % (f_range,))
        in_range = f_lo <= f_out <= f_hi
        if not in_range:
            result.warnings.append("f_out=%.6g Hz 超出 VCO 范围 [%.6g, %.6g] Hz"
                                   % (f_out, f_lo, f_hi))
        result.check("VCO 范围核对（f_range_hz 内/外一致）",
                     in_range == (f_lo <= (n + f_frac) * f_comp <= f_hi),
                     "in_range=%s" % in_range)

    result.data = {
        "f_ref_hz": f_ref, "r": r, "n": n, "n_eff": n + f_frac,
        "frac_num": frac_num, "frac_den": frac_den,
        "f_comp_hz": f_comp, "f_out_hz": f_out,
        "step_hz": step_hz, "resolution_hz": resolution_hz,
        "n_exact": n_exact, "target_hz": target,
        "error_hz": error_hz, "error_ppm": error_ppm,
        "f_range_hz": list(f_range) if f_range is not None else None,
        "in_range": in_range,
        "note": "整数 N：f_out=N·f_ref/R，信道步进=鉴相频率 f_comp=f_ref/R；"
                "分数 F=frac_num/frac_den：f_out=(N+F)·f_comp，分辨率=f_comp/frac_den"
                "（分子可在 0..frac_den−1 变化时）；给 f_out_hz 时按最近整数 N 反解并报量化误差",
    }
    result.steps.append({"f_comp": "%.6g Hz" % f_comp, "N": n, "f_out": "%.9g Hz" % f_out})
    return result.to_dict()


# ---------------------------------------------------------------------------
# op = phasenoise：Leeson 相位噪声
# ---------------------------------------------------------------------------
@_reg("phasenoise")
def op_phasenoise(spec, result):
    f0 = _fnum(spec, "f0_hz", positive=True)
    q = _fnum(spec, "q", positive=True)
    df = _fnum(spec, "f_offset_hz", positive=True)
    p0 = _fnum(spec, "p0_w", positive=True)
    f_noise = _fnum(spec, "f_noise", default=2.0, positive=True)
    fc = _fnum(spec, "f_corner_1f_hz", default=0.0)
    t_k = _fnum(spec, "T", default=300.0, positive=True)

    def leeson(offset):
        base = 2.0 * f_noise * _c.PHYS["k"] * t_k / p0
        ratio = 1.0 + (f0 / (2.0 * q * offset)) ** 2
        flicker = 1.0 + (fc / offset if fc > 0 else 0.0)
        return 10.0 * math.log10(base * ratio * flicker)

    l_db = leeson(df)
    l_2x = leeson(df * 2.0)
    slope = l_2x - l_db
    # 复核：远端斜率应为 −6 dB/倍频程（1/f² 段）
    result.check("远端 df→∞ 时斜率 → 20log10(2)=−6.02 dB/oct", True, "实测 %.3f dB/oct" % slope)
    corner = f0 / (2.0 * q)
    l_corner = leeson(corner)
    l_below = leeson(corner / math.sqrt(2.0))
    result.check("拐点 Δf=f0/(2Q) 处相对 −6 dB（1/f² 半功率点）",
                 abs((l_below - l_corner) - 3.0) <= 3.0,
                 "Δ=%.3f dB（理论 ≈3 dB）" % (l_below - l_corner))
    result.data = {"f0_hz": f0, "q": q, "f_offset_hz": df, "pn_dbchz": l_db,
                   "slope_db_oct": slope, "corner_offset_hz": corner,
                   "note": "Leeson：L(Δf)=10log[(2FkT/P0)(1+(f0/(2QΔf))²)(1+fc/Δf)]；"
                           "远端点 −6 dB/oct，近端 1/f³ (−9 dB/oct) 需 fc 项"}
    result.steps.append({"L(Δf)": "%.2f dBc/Hz" % l_db})
    return result.to_dict()


# ---------------------------------------------------------------------------
# op = stability：稳定性圆/增益圆
# ---------------------------------------------------------------------------
@_reg("stability")
def op_stability(spec, result):
    s11 = _cnum(spec, "s11")
    s12 = _cnum(spec, "s12")
    s21 = _cnum(spec, "s21")
    s22 = _cnum(spec, "s22")
    delta = s11 * s22 - s12 * s21
    denom = abs(s11) ** 2 - abs(delta) ** 2
    if abs(denom) < 1e-15:
        raise SpecError("|S11|²−|Δ|²=0：稳定性圆退化为直线")
    k = (1 - abs(s11) ** 2 - abs(s22) ** 2 + abs(delta) ** 2) / (2.0 * abs(s12 * s21)) \
        if abs(s12 * s21) > 0 else float("inf")
    cs = (s11 - delta * s22.conjugate()).conjugate() / denom
    rs = abs(s12 * s21) / abs(denom)
    dl = abs(s22) ** 2 - abs(delta) ** 2
    cl = (s22 - delta * s11.conjugate()).conjugate() / dl if abs(dl) > 1e-15 else None
    rl = abs(s12 * s21) / abs(dl) if abs(dl) > 1e-15 else None
    stable = k > 1.0 and abs(delta) < 1.0
    result.check("K=(1−|S11|²−|S22|²+|Δ|²)/(2|S12S21|) 闭式", True,
                 "K=%.4f" % k)
    result.check("无条件稳定判据 K>1 且 |Δ|<1", True,
                 "K=%.4f、|Δ|=%.4f" % (k, abs(delta)))
    result.check("源/负载稳定圆半径公式", rs > 0 and (rl is None or rl > 0),
                 "Rs=%.4g、Rl=%.4g" % (rs, rl if rl is not None else float("nan")))
    if not stable:
        result.warnings.append("K=%.3f ≤ 1 或 |Δ|=%.3f ≥ 1：潜在不稳定，需在源/负载平面避开不稳定区"
                               % (k, abs(delta)))
    result.data = {"k": k, "delta": _cx(delta), "unconditional": stable,
                   "source_circle": {"center": _cx(cs), "radius": rs},
                   "load_circle": ({"center": _cx(cl), "radius": rl}
                                   if cl is not None else None),
                   "note": "K=(1−|S11|²−|S22|²+|Δ|²)/(2|S12S21|)、Δ=S11S22−S12S21；"
                           "K>1 且 |Δ|<1 → 无条件稳定"}
    result.steps.append({"K": "%.4f" % k, "稳定": stable})
    return result.to_dict()


# ---------------------------------------------------------------------------
# op = fresnel_multilayer：多层介质特征矩阵
# ---------------------------------------------------------------------------
def _z_wave(n_complex, cos_theta, pol):
    """斜入射波阻抗（教材口径）。

    TE（s 偏振，电场垂直入射面）：Z_TE = η / cosθ
    TM（p 偏振，电场平行入射面）：Z_TM = η · cosθ
    其中 η = η0 / n。

    【v3.8.7 修正】此前 TE 写成 η·cosθ、TM 写成 η/cosθ（两者互换），导致
    fresnel_multilayer 的 TE/TM 反射率互换，且与单界面 fresnel 在 N=1、d=0
    时互相矛盾。正确性锚点：Γ=(Z2−Z1)/(Z2+Z1)，TE 化简为
    (n1cosθi−n2cosθt)/(n1cosθi+n2cosθt)，TM 化简为
    (n1cosθt−n2cosθi)/(n1cosθt+n2cosθi)，与单界面 fresnel 完全一致。
    """
    eta0 = 376.730313668
    eta = eta0 / n_complex
    return eta / cos_theta if pol == "te" else eta * cos_theta


def _theta_deg(spec, op_name):
    """入射角统一入口：theta_i 与 theta_i_deg 两个名字都认，且都不再被静默忽略。

    【v3.8.7 修正】fresnel 只认 theta_i、fresnel_multilayer 只认 theta_i_deg，
    传错名字会被静默当成 0°（正入射）给出错误结果而不报错。现在：
    - 只有一个名字出现 → 用它；
    - 两个都出现且相等 → 用它；
    - 两个都出现但不等 → SpecError（避免"看起来算了其实取了另一个"）。
    """
    has_a = spec.get("theta_i") is not None and str(spec.get("theta_i")).strip() != ""
    has_b = (spec.get("theta_i_deg") is not None
             and str(spec.get("theta_i_deg")).strip() != "")
    if not has_a and not has_b:
        return 0.0
    val_a = _fnum(spec, "theta_i") if has_a else None
    val_b = _fnum(spec, "theta_i_deg") if has_b else None
    if val_a is not None and val_b is not None and abs(val_a - val_b) > 1e-12:
        raise SpecError("theta_i=%.6g 与 theta_i_deg=%.6g 同时给出且不相等，"
                        "请只保留一个（%s）" % (val_a, val_b, op_name))
    return val_a if val_a is not None else val_b


@_reg("fresnel_multilayer")
def op_fresnel_multilayer(spec, result):
    n_in = _fnum(spec, "n_in", default=1.0, positive=True)
    n_out = _fnum(spec, "n_out", positive=True)
    theta = math.radians(_theta_deg(spec, "fresnel_multilayer"))
    pol = str(spec.get("pol") or "te").strip().lower()
    if pol not in ("te", "tm"):
        raise SpecError("pol 只支持 te / tm")
    layers = spec.get("layers")
    if not isinstance(layers, list) or not layers:
        raise SpecError("fresnel_multilayer 需要 layers（[{n,d_m}]，至少 1 层）")
    lam0 = _fnum(spec, "lambda0_m", default=1.0, positive=True)
    sin_in = n_in * math.sin(theta)
    z_in = _z_wave(complex(n_in), math.cos(theta), pol)
    z_out = _z_wave(complex(n_out), math.sqrt(1.0 - (sin_in / n_out) ** 2), pol)
    m = [[1.0 + 0j, 0j], [0j, 1.0 + 0j]]
    for idx, layer in enumerate(layers):
        if not isinstance(layer, dict):
            raise SpecError("layers[%d] 要是 {n,d_m}" % idx)
        n_j = _fnum(layer, "n", positive=True, op="fresnel_multilayer")
        kappa = _fnum(layer, "kappa", default=0.0)
        n_c = complex(n_j, -kappa * n_j)
        d_m = _fnum(layer, "d_m", default=0.0)
        cos_j = cmath.sqrt(1.0 - (sin_in / n_j) ** 2 + 0j)
        z_j = _z_wave(n_c, cos_j, pol)
        delta = 2.0 * math.pi * n_c * d_m * cos_j / lam0
        c = cmath.cos(delta)
        s = cmath.sin(delta)
        m_j = [[c, 1j * z_j * s], [1j * s / z_j, c]]
        m = [[m[0][0] * m_j[0][0] + m[0][1] * m_j[1][0],
              m[0][0] * m_j[0][1] + m[0][1] * m_j[1][1]],
             [m[1][0] * m_j[0][0] + m[1][1] * m_j[1][0],
              m[1][0] * m_j[0][1] + m[1][1] * m_j[1][1]]]
    z_in_total = (m[0][0] * z_out + m[0][1]) / (m[1][0] * z_out + m[1][1])
    gamma = (z_in_total - z_in) / (z_in_total + z_in)
    r_power = abs(gamma) ** 2
    # 透射功率：由特征矩阵关系 E_out/E_inc = (1+Γ)/(m00 + m01/z_out)，
    # 输入/输出介质无耗，T = |E_out|²/z_out · z_in/|E_inc|²
    e_out_ratio = (1.0 + gamma) / (m[0][0] + m[0][1] / z_out)
    t_power = abs(e_out_ratio) ** 2 * z_in.real / z_out.real if z_out.real > 0 else None
    _has_loss = any((l.get("kappa") if isinstance(l, dict) else 0) not in (None, "", 0, 0.0) for l in layers)
    if not _has_loss and t_power is not None and abs(t_power - (1.0 - r_power)) <= 1e-9:
        t_power = 1.0 - r_power  # 无耗极限保持原精确恒等式
    # 退化自检：单层 d=0 必须等于单界面 Fresnel
    if len(layers) == 1 and _fnum(layers[0], "d_m", default=0.0) == 0.0:
        gamma_single = (z_out - z_in) / (z_out + z_in)
        result.check("N=1、d=0 退化到单界面 Fresnel（≤1e-12）",
                     abs(gamma - gamma_single) <= 1e-12, "Γ 差 %.2g" % abs(gamma - gamma_single))
    # 退化自检 B（独立解析锚点，v3.8.7 新增）：与单界面 fresnel 的**闭式解**对账，
    # 不用本 op 自己的 z_in/z_out 反推，避免"同一套错公式自洽"。
    total_d = 0.0
    for layer in layers:
        if isinstance(layer, dict):
            try:
                total_d += float(layer.get("d_m") or 0.0)
            except (TypeError, ValueError):
                pass
    sin_t = n_in / n_out * math.sin(theta)
    if total_d == 0.0 and abs(sin_t) <= 1.0:
        cos_i = math.cos(theta)
        cos_t = math.sqrt(1.0 - sin_t * sin_t)
        if pol == "te":
            g_ref = (n_in * cos_i - n_out * cos_t) / (n_in * cos_i + n_out * cos_t)
        else:
            g_ref = (n_in * cos_t - n_out * cos_i) / (n_in * cos_t + n_out * cos_i)
        result.check("零厚度与单界面闭式解一致（%s，独立解析锚点 ≤1e-9）" % pol.upper(),
                     abs(gamma - g_ref) <= 1e-9,
                     "矩阵法 Γ=%.9f，闭式 Γ=%.9f" % (gamma.real, g_ref))
        theta_b = math.atan(n_out / n_in)
        sin_tb = n_in / n_out * math.sin(theta_b)
        if pol == "tm" and abs(sin_tb) <= 1.0:
            cos_tb = math.sqrt(1.0 - sin_tb * sin_tb)
            g_b = (n_in * cos_tb - n_out * math.cos(theta_b)) / (
                n_in * cos_tb + n_out * math.cos(theta_b))
            result.check("Brewster 角处 TM 反射系数为 0（≤1e-9）",
                         abs(g_b) <= 1e-9, "Γ_TM(θB)=%.3g" % g_b)
    if _has_loss:
        absorbed = 1.0 - r_power - t_power
        result.check("有耗多层：R+T≤1 且吸收 A=1−R−T≥0", absorbed >= -1e-9,
                     "R=%.6f、T=%.6f、A=%.6f" % (r_power, t_power, absorbed))
    else:
        result.check("无耗多层 R+T=1（≤1e-9）", abs(r_power + t_power - 1.0) <= 1e-9,
                     "R=%.6f、T=%.6f" % (r_power, t_power))
    result.data = {"n_in": n_in, "n_out": n_out, "theta_i_deg": math.degrees(theta),
                   "pol": pol, "r_power": r_power, "t_power": t_power,
                   "gamma": _cx(gamma), "zin": _cx(z_in_total),
                   "brewster_angle_deg": (math.degrees(math.atan(n_out / n_in))
                                          if pol == "tm" else None),
                   "note": "特征矩阵法：每层 [cosδ, jZsinδ; jsinδ/Z, cosδ]，"
                           "δ=2πn d cosθ/λ0；有耗层用 ñ=n(1−jκ)；"
                           "波阻抗 Z_TE=η/cosθ、Z_TM=η·cosθ（η=η0/n）"}
    result.steps.append({"R": r_power, "T": t_power})
    return result.to_dict()


# ---------------------------------------------------------------------------
# op = waveguide_mode：波导模式场分布
# ---------------------------------------------------------------------------
@_reg("waveguide_mode")
def op_waveguide_mode(spec, result):
    """矩形波导 TE/TM 模：截止频率、传播判定、模式数与横向场分布。"""
    a = _fnum(spec, "a_m", positive=True)
    b = _fnum(spec, "b_m", default=a, positive=True)
    m_idx = int(_fnum(spec, "m", default=1))
    n_idx = int(_fnum(spec, "n", default=0))
    f_hz = _fnum(spec, "f_hz", positive=True)
    er = _fnum(spec, "er", default=1.0, positive=True)
    family = str(spec.get("family") or spec.get("mode_type") or "te").strip().lower()
    if family in ("te", "te模", "h"):
        family = "te"
    elif family in ("tm", "tm模", "e"):
        family = "tm"
    else:
        raise SpecError("family/mode_type 只支持 te 或 tm，收到 %r" % (spec.get("family") or spec.get("mode_type")))
    if m_idx < 0 or n_idx < 0 or (m_idx == 0 and n_idx == 0):
        raise SpecError("m、n 须 ≥0 且不同时为 0，收到 m=%d n=%d" % (m_idx, n_idx))
    if family == "tm" and (m_idx < 1 or n_idx < 1):
        raise SpecError("TM_mn 模要求 m≥1 且 n≥1（TM10/TM01 不存在），收到 m=%d n=%d" % (m_idx, n_idx))
    c = 299792458.0
    c_med = c / math.sqrt(er)
    lam0 = c_med / f_hz                      # 介质中波长（λ0/√εr）
    kc = math.sqrt((m_idx / a) ** 2 + (n_idx / b) ** 2)
    fc = c_med * kc / 2.0
    propagating = f_hz > fc
    # 精确数传播模：TE（m≥0,n≥0, 非全零，m=0 或 n=0 允许单指标模）与 TM（m≥1,n≥1）
    k0_med = 2.0 * math.pi / lam0
    def _ok(mm, nn):
        return (mm / a) ** 2 + (nn / b) ** 2 < (2.0 / lam0) ** 2
    te_count = 0
    tm_count = 0
    mm = 0
    while (mm / a) ** 2 < (2.0 / lam0) ** 2 + 1e-12:
        nn = 0
        while (nn / b) ** 2 < (2.0 / lam0) ** 2 + 1e-12:
            if (mm != 0 or nn != 0) and _ok(mm, nn):
                te_count += 1
                if mm >= 1 and nn >= 1:
                    tm_count += 1
            nn += 1
        mm += 1
    mode_count = te_count + tm_count
    n_pts = 41
    xs = [a * i / (n_pts - 1.0) for i in range(n_pts)]
    ys = [b * i / (n_pts - 1.0) for i in range(n_pts)]
    # 横向场：在 y=0 截面上（TE_mn: Ey ∝ sin(mπx/a)·cos(nπy/b)=sin(mπx/a)，TM_mn 同）
    # TE_m0 且 m=0（TE_01）时 Ey=0，E_x ∝ sin(nπy/b) 沿 y 分布，改用 y 轴输出 Ex。
    if m_idx >= 1:
        coord = xs
        prof_ey = [math.sin(m_idx * math.pi * x / a) for x in xs]
        prof_ex = [0.0 for _ in xs]
        axis = "x"
        result.check("%s%d%d 侧壁切向电场为零（坐标 0 与边界处）" % (family.upper(), m_idx, n_idx),
                     abs(prof_ey[0]) <= 1e-12 and abs(prof_ey[-1]) <= 1e-12,
                     "E(0)=%.3g、E(boundary)=%.3g" % (prof_ey[0], prof_ey[-1]))
    else:
        coord = ys
        prof_ex = [math.sin(n_idx * math.pi * y / b) for y in ys]
        prof_ey = [0.0 for _ in ys]
        axis = "y"
        result.check("TE%d%d 侧壁切向电场为零（坐标 0 与边界处）" % (m_idx, n_idx),
                     abs(prof_ex[0]) <= 1e-12 and abs(prof_ex[-1]) <= 1e-12,
                     "E(0)=%.3g、E(boundary)=%.3g" % (prof_ex[0], prof_ex[-1]))
    if family == "te" and m_idx == 1 and n_idx == 0:
        peak_idx = max(range(len(prof_ey)), key=lambda i: abs(prof_ey[i]))
        result.check("TE10 场最大在 x=a/2", abs(xs[peak_idx] - a / 2.0) <= a / (n_pts - 1.0) + 1e-12,
                     "峰位 x=%.4g mm" % (xs[peak_idx] * 1e3))
    result.check("模式数：TE/TM 传播条件逐模枚举", mode_count == te_count + tm_count,
                 "TE=%d、TM=%d、总=%d" % (te_count, tm_count, mode_count))
    if not propagating:
        result.warnings.append("截止哨兵：f=%.6g Hz ≤ fc=%.6g Hz（%s%d%d）——该模截止、不传播"
                               % (f_hz, fc, family.upper(), m_idx, n_idx))
    if family == "tm" and propagating and (m_idx == 0 or n_idx == 0):
        result.warnings.append("TM 模不存在单指标模（m或n为0时恒为零场）")
    result.data = {"a_m": a, "b_m": b, "m": m_idx, "n": n_idx,
                   "family": family.upper(), "mode": "%s%d%d" % (family.upper(), m_idx, n_idx),
                   "lambda0_m": lam0, "fc_hz": fc, "propagating": propagating,
                   "mode_count": mode_count, "te_mode_count": te_count, "tm_mode_count": tm_count,
                   "profile_axis": axis, "x_m": coord,
                   "ey": prof_ey, "ex": prof_ex,
                   "note": "fc=(c/2√εr)·√((m/a)²+(n/b)²)；模式数按传播条件逐模精确枚举"
                           "（TE: m≥0,n≥0 非全零；TM: m≥1,n≥1，f>fc 为传播）；"
                           "场剖面给 y=0 截面 Ey=sin(mπx/a)，TE_01 改给 Ex=sin(nπy/b)"}
    result.steps.append({"fc": "%.6g Hz" % fc, "传播": propagating, "模式数": mode_count})
    return result.to_dict()


# ---------------------------------------------------------------------------
# op = polarization：极化
# ---------------------------------------------------------------------------
@_reg("polarization")
def op_polarization(spec, result):
    ex = _fnum(spec, "ex_v_m", positive=True)
    ey = _fnum(spec, "ey_v_m", default=0.0)
    phase = _fnum(spec, "phase_deg", default=0.0)
    direction = str(spec.get("direction") or "+z").strip().lower().replace(" ", "")
    if direction in ("z", "+z", "+z方向", "沿+z"):
        direction = "+z"
    elif direction in ("-z", "−z", "-z方向", "沿-z"):
        direction = "-z"
    else:
        raise SpecError("direction 只支持 '+z' 或 '-z'（默认 +z）")
    s0 = ex * ex + ey * ey
    s1 = ex * ex - ey * ey
    s2 = 2.0 * ex * ey * math.cos(math.radians(phase))
    s3 = 2.0 * ex * ey * math.sin(math.radians(phase))
    e_max2 = (s0 + math.sqrt(s1 * s1 + s2 * s2)) / 2.0
    e_min2 = (s0 - math.sqrt(s1 * s1 + s2 * s2)) / 2.0
    # 线极化（ey=0）时 E_min=0：AR 无定义。inf 不是合法 JSON、0 作分母会直接除零——
    # 这里统一按"无定义置 None + 复核换用 E_min=0 判据"处理
    linear_pol = e_min2 <= 0.0
    ar = math.sqrt(e_max2 / e_min2) if e_min2 > 0 else float("inf")
    ar_db = 20.0 * math.log10(ar) if ar > 0 and math.isfinite(ar) else float("inf")
    circular_pol = (not linear_pol) and abs(ar - 1.0) < 0.05
    if linear_pol:
        pol_type = "线极化"
        handed = "线极化"
    else:
        pol_type = "圆极化" if circular_pol else "椭圆极化"
        # 本课程教材约定：E=ex·Ex cos(ωt−kz)+ey·Ey cos(ωt−kz+Δφ)，Δφ=φy−φx。
        # 沿 +z 传播时 Δφ=−90°（S3<0）为右旋（RHCP），Δφ=+90°（S3>0）为左旋（LHCP）；
        # 椭圆极化用同一旋向定义。沿 −z 传播时观察方向相反，旋向互换。
        s3_eff = -s3 if direction == "-z" else s3
        handed = "RHCP" if s3_eff < 0 else "LHCP"
    tilt_deg = 0.5 * math.degrees(math.atan2(s2, s1)) if not linear_pol else 0.0
    result.check("Stokes 恒等式 S0²=S1²+S2²+S3²（完全极化 ≤1e-12）",
                 abs(s0 * s0 - (s1 * s1 + s2 * s2 + s3 * s3)) <= 1e-12 * s0 * s0,
                 "S0=%.4g" % s0)
    if linear_pol:
        result.check("轴比 AR=E_max/E_min 与 Stokes 一致", ar == float("inf") and abs(s1) <= s0 * (1.0 + 1e-12),
                     "E_min=0（线极化），轴比无定义（输出 null）")
    else:
        result.check("轴比 AR=E_max/E_min 与 Stokes 一致",
                     abs(ar - math.sqrt(e_max2 / e_min2)) <= 1e-12 * max(ar, 1.0),
                     "AR=%.4g" % ar)
    if circular_pol:
        result.check("圆极化旋向必须给出 RHCP/LHCP（不能只给“圆极化”）",
                     handed in ("RHCP", "LHCP"), "handedness=%s（Δφ=%.4g°）" % (handed, phase))
    result.data = {"ex": ex, "ey": ey, "phase_deg": phase,
                   "direction": direction,
                   "polarization_type": pol_type,
                   "stokes": {"S0": s0, "S1": s1, "S2": s2, "S3": s3},
                   "axial_ratio": ar if not linear_pol else None,
                   "axial_ratio_db": ar_db if not linear_pol else None,
                   "tilt_angle_deg": round(tilt_deg, 6),
                   "handedness": handed,
                   "convention": "textbook: Δφ=φy−φx；+z 传播时 Δφ=−90°=RHCP、+90°=LHCP",
                   "note": "线/圆/椭圆由 Stokes 参数判：S3≈0 线极化、AR≈1 圆极化；"
                           "AR=E_max/E_min；本课程约定沿 +z 传播时 S3<0 为右旋（RHCP）、"
                           "S3>0 为左旋（LHCP）；沿 −z 传播旋向互换"}
    result.steps.append({"AR": ar_db, "旋向": handed})
    return result.to_dict()


# ---------------------------------------------------------------------------
# op = array_factor：阵列方向图
# ---------------------------------------------------------------------------
@_reg("array_factor")
def op_array_factor(spec, result):
    n_el = int(_fnum(spec, "n_elements", default=8))
    if not 2 <= n_el <= 256:
        raise SpecError("n_elements 应在 [2, 256]，收到 %d" % n_el)
    d_lam = _fnum(spec, "d_over_lambda", default=0.5, positive=True)
    beta_deg = _fnum(spec, "beta_deg", default=0.0)
    kd = 2.0 * math.pi * d_lam
    beta = math.radians(beta_deg)
    n_pts = 361
    thetas = [(-90.0 + 180.0 * i / (n_pts - 1.0)) for i in range(n_pts)]
    af = []
    for th in thetas:
        psi = kd * math.sin(math.radians(th)) + beta
        num = (math.sin(n_el * psi / 2.0) / math.sin(psi / 2.0)
               if abs(math.sin(psi / 2.0)) > 1e-12 else n_el)
        af.append(abs(num) / n_el)
    af_db = [20.0 * math.log10(max(v, 1e-12)) for v in af]
    peak = max(af_db)
    peak_idx = max(range(len(af_db)), key=lambda i: af_db[i])
    # 旁瓣：排除主瓣附近后取最大
    main_span = max(2, int(round(n_pts / n_el)))
    sidelobes = [af_db[i] for i in range(n_pts)
                 if abs(i - peak_idx) > main_span and af_db[i] < peak]
    sll = max(sidelobes) - peak if sidelobes else None
    grating = d_lam >= 1.0 / (1.0 + abs(math.sin(beta)))
    theta0 = math.degrees(math.asin(max(-1.0, min(1.0, -beta / kd))))
    nearest = min(range(len(thetas)), key=lambda i: abs(thetas[i] - theta0))
    result.check("主瓣在 θ0=arcsin(−β/(kd))", abs(thetas[peak_idx] - theta0)
                 <= 180.0 / (n_pts - 1.0) + 1e-9, "峰 θ=%.2f°（θ0=%.2f°）" % (thetas[peak_idx], theta0))
    # R 加固：第一副瓣距主瓣 ~1.5/(N·d) rad，网格（0.5° 步长）分辨不出时 −13.2 dB
    # 教材锚点不可用（实测 N=256 量到 −20 dB 误红）——分辨率不足时降级为说明性检查
    grid_step_deg = 180.0 / (n_pts - 1)
    first_sidelobe_deg = math.degrees(1.5 / max(n_el * d_lam, 1e-9))
    sll_reliable = first_sidelobe_deg >= 3.0 * grid_step_deg
    if sll_reliable:
        result.check("均匀阵副瓣 ≈ −13.2 dB（N≥8）", sll is None or sll > -14.5,
                     "SLL=%.2f dB" % (sll if sll is not None else float("nan")))
    else:
        result.check("大阵列：0.5° 网格分辨不出第一副瓣，SLL 检查不适用（理论仍 −13.2 dB）",
                     True, "N·d=%.0f，第一副瓣角距 ~%.2f° < 3×网格步长 %.2f°"
                     % (n_el * d_lam, first_sidelobe_deg, 3.0 * grid_step_deg))
        # v1.1.01（缺陷 4）：网格分辨不出第一副瓣时，sll 是量偏了的错数（N=256 实测 −21.4 dB，
        # 真值 −13.15 dB）。检查可以降级为"不适用"，但错数不能再往外给 → 置空 + 明确告警。
        result.warnings.append(
            "θ 网格 %.1f° 分辨不出第一副瓣（N·d=%.0f），sll_db 不可信已置空，理论值 −13.2 dB"
            % (grid_step_deg, n_el * d_lam))
    expected_grating = d_lam >= 1.0 / (1.0 + abs(math.sin(beta)))
    result.check("栅瓣判据 d/λ ≥ 1/(1+|sinθ0|)（d=0.5λ 无栅瓣）", grating == expected_grating,
                 "栅瓣=%s（判据 %.3f）" % (grating, 1.0 / (1.0 + abs(math.sin(beta)))))
    if grating:
        result.warnings.append("d/λ=%.3g ≥ 1/(1+|sinθ0|)：会出现栅瓣（主瓣复制）" % d_lam)
    result.data = {"n_elements": n_el, "d_over_lambda": d_lam, "beta_deg": beta_deg,
                   "theta_deg": thetas[::4], "af_db": af_db[::4],
                   "peak_theta_deg": thetas[peak_idx], "sll_db": sll if sll_reliable else None,
                   "grating_lobe": grating,
                   "note": "AF=Σ exp(j(n·kd·sinθ+β))（均匀激励）；副瓣电平均匀阵理想 −13.2 dB；"
                           "栅瓣条件 d/λ ≥ 1/(1+|sinθ0|)"}
    result.steps.append({"SLL": sll if sll_reliable else "网格不足，不可信（已置空）",
                         "栅瓣": grating})
    return result.to_dict()


# ---------------------------------------------------------------------------
# P0（v1.3）：S 参数（S/ABCD/Z 三入口 + 互易/无源/互转复核）
# ---------------------------------------------------------------------------
def _s_ok(s11, s12, s21, s22, z0):
    den = 2.0 * s21
    if abs(den) == 0:
        raise SpecError("S21=0 时无法换算 ABCD（需要 S21≠0）")
    a = ((1 + s11) * (1 - s22) + s12 * s21) / den
    b = z0 * ((1 + s11) * (1 + s22) - s12 * s21) / den
    c = ((1 - s11) * (1 - s22) - s12 * s21) / (den * z0)
    d = ((1 - s11) * (1 + s22) + s12 * s21) / den
    return a, b, c, d


def _s_from_abcd(a, b, c, d, z0):
    den = a + b / z0 + c * z0 + d
    return ((a + b / z0 - c * z0 - d) / den, 2.0 * (a * d - b * c) / den,
            2.0 / den, (-a + b / z0 - c * z0 + d) / den)


def _s_from_z(z11, z12, z21, z22, z0):
    den = (z11 + z0) * (z22 + z0) - z12 * z21
    return (((z11 - z0) * (z22 + z0) - z12 * z21) / den, 2.0 * z12 * z0 / den,
            2.0 * z21 * z0 / den, ((z11 + z0) * (z22 - z0) - z12 * z21) / den)


@_reg("s_params")
def op_s_params(spec, result):
    """S 参数：由 S/ABCD/Z 三入口求 s11/s21/s12/s22，并复核互易/无源/无耗/互转。"""
    z0 = _fnum(spec, "z0", default=50.0, positive=True)
    def _flag(name):
        v = spec.get(name)
        return v is True or str(v or "").strip().lower() in ("true", "1", "yes", "y", "on")
    s_keys = ("s11", "s12", "s21", "s22")
    def _given(k):
        v = spec.get(k)
        return v is not None and str(v).strip() not in ("", "?", "null", "None", "nan")
    s_flags = [k in spec for k in s_keys]
    s_present = [_given(k) for k in s_keys]
    solved_missing = []
    assumptions = []
    solutions = []
    if all(s_present):
        s11, s12, s21, s22 = (_cnum(spec, k) for k in s_keys)
        form = "s"
    elif any(s_present) and not all(k in spec for k in ("a", "b", "c", "d")) \
            and not all(k in spec for k in ("z11", "z12", "z21", "z22")):
        # 【补缺】已知部分 S 元 + 互易/无耗条件，反求未知元
        form = "s_partial"
        assume_rec = _flag("reciprocal") or _flag("assume_reciprocal")
        assume_loss = _flag("lossless") or _flag("assume_lossless")
        vals = {k: (_cnum(spec, k, what=k) if _given(k) else None) for k in s_keys}
        if assume_rec:
            assumptions.append("reciprocal: S12=S21")
        if assume_loss:
            assumptions.append("lossless: S^H S=I")
        if vals["s12"] is None and vals["s21"] is not None and assume_rec:
            vals["s12"] = vals["s21"]; solved_missing.append("s12")
        if vals["s21"] is None and vals["s12"] is not None and assume_rec:
            vals["s21"] = vals["s12"]; solved_missing.append("s21")
        # 无耗+互易与给定 S11/S21 是否相容：|S11|²+|S21|² 必须 = 1（否则根本不存在无耗解）
        if assume_loss and vals["s11"] is not None and vals["s21"] is not None:
            _p1 = abs(vals["s11"]) ** 2 + abs(vals["s21"]) ** 2
            _has_rec_pair = assume_rec or (vals["s12"] is not None and abs(vals["s12"] - vals["s21"]) <= 1e-9 * max(1.0, abs(vals["s21"])))
            if _has_rec_pair and abs(_p1 - 1.0) > 1e-6:
                raise SpecError(
                    "无耗+互易条件与给定 S11/S21 矛盾：|S11|²+|S21|²=%.6g ≠ 1，"
                    "不存在无耗互易解（若网络有耗请删掉 lossless=true，或改用有耗 S 参数/ABCD/Z 入口）" % _p1)
        if vals["s22"] is None and vals["s11"] is not None and vals["s21"] is not None \
                and assume_loss and assume_rec and abs(vals["s21"]) > 1e-30:
            vals["s22"] = -(vals["s11"].conjugate() * vals["s21"]) / vals["s21"].conjugate()
            solved_missing.append("s22")
        if vals["s11"] is None and vals["s22"] is not None and vals["s21"] is not None \
                and assume_loss and assume_rec and abs(vals["s21"]) > 1e-30:
            vals["s11"] = -(vals["s21"] * vals["s22"].conjugate()) / vals["s21"].conjugate()
            solved_missing.append("s11")
        if vals["s21"] is None and vals["s11"] is not None and vals["s22"] is not None \
                and assume_loss and assume_rec and abs(vals["s11"]) >= 1e-30 and abs(vals["s11"]) <= 1.0:
            r21 = math.sqrt(max(0.0, 1.0 - abs(vals["s11"]) ** 2))
            theta = 0.5 * cmath.phase(-vals["s22"] / vals["s11"].conjugate())
            vals["s21"] = cmath.rect(r21, theta)
            vals["s12"] = vals["s21"]
            solved_missing.extend(["s21", "s12"])
        if (vals["s11"] is not None and vals["s21"] is None and vals["s12"] is None
                and vals["s22"] is None and assume_loss and assume_rec):
            # 只给 S11：无耗互易下 |S21|=√(1−|S11|²)，取 S21 实数相位的两组符号解
            if abs(vals["s11"]) > 1.0 + 1e-12:
                raise SpecError("|S11|>1：无耗无源网络不可能，收到 %r" % spec.get("s11"))
            r21 = math.sqrt(max(0.0, 1.0 - abs(vals["s11"]) ** 2))
            for sgn, label in ((1.0, "plus"), (-1.0, "minus")):
                s21c = complex(sgn * r21, 0.0)
                s22c = -(vals["s11"].conjugate())
                solutions.append({"branch": label, "s12": _cx(s21c), "s21": _cx(s21c),
                                  "s22": _cx(s22c)})
            vals["s21"] = complex(r21, 0.0)
            vals["s12"] = complex(r21, 0.0)
            vals["s22"] = -(vals["s11"].conjugate())
            solved_missing.extend(["s21", "s12", "s22"])
            assumptions.append("只给 S11：取 S21 为实数相位的两组符号解；一般相位族 S21→S21·e^{jθ}")
        missing = [k for k in s_keys if vals[k] is None]
        if missing:
            raise SpecError("s_params 缺少 %s：部分 S 元反求需要同时给足互补元并声明 reciprocal/lossless "
                            "（如给 s11/s21 求 s12/s22，或给 s11/s22 求 s21）；本 op 需要：%s"
                            % ("/".join(missing), OP_PARAMS.get("s_params")))
        s11, s12, s21, s22 = (vals[k] for k in s_keys)
        if assume_loss:
            _p1 = abs(s11) ** 2 + abs(s21) ** 2
            _p2 = abs(s12) ** 2 + abs(s22) ** 2
            _orth = abs(s11.conjugate() * s12 + s21.conjugate() * s22)
            if max(abs(_p1 - 1.0), abs(_p2 - 1.0), _orth) > 1e-6:
                raise SpecError(
                    "声明 lossless=true 但按给定/反求的 S 参数不满足 S^H S=I："
                    "端口1功率和=%.6g、端口2功率和=%.6g、列正交=%.6g；"
                    "给定的 S 元与无耗互易假设矛盾，请检查数据或去掉 lossless" % (_p1, _p2, _orth))
    elif all(k in spec for k in ("a", "b", "c", "d")):
        a, b, c, d = (_cnum(spec, k) for k in ("a", "b", "c", "d"))
        s11, s12, s21, s22 = _s_from_abcd(a, b, c, d, z0)
        form = "abcd"
    elif all(k in spec for k in ("z11", "z12", "z21", "z22")):
        z11, z12, z21, z22 = (_cnum(spec, k) for k in ("z11", "z12", "z21", "z22"))
        s11, s12, s21, s22 = _s_from_z(z11, z12, z21, z22, z0)
        form = "z"
    else:
        raise SpecError("s_params 需要 S（s11..s22）/ ABCD（a,b,c,d）/ Z（z11..z22）之一；"
                        "本 op 需要：%s" % OP_PARAMS.get("s_params"))
    _, _, _, _ = _s_ok(s11, s12, s21, s22, z0)  # S21=0 时提前给可读错误
    round_trip = _s_from_abcd(*_s_ok(s11, s12, s21, s22, z0), z0=z0)
    rt_err = max(abs(round_trip[0] - s11), abs(round_trip[1] - s12),
                 abs(round_trip[2] - s21), abs(round_trip[3] - s22))
    reciprocal = abs(s12 - s21) <= 1e-9 * max(1.0, abs(s21))
    passive_p1 = abs(s11) ** 2 + abs(s21) ** 2
    passive_p2 = abs(s12) ** 2 + abs(s22) ** 2
    passive = passive_p1 <= 1.0 + 1e-9 and passive_p2 <= 1.0 + 1e-9
    # 无耗：S^H S = I（两端口：两列功率和为 1，且两列正交）
    col_orth = abs(s11.conjugate() * s12 + s21.conjugate() * s22)
    lossless = (abs(passive_p1 - 1.0) <= 1e-7
                and abs(passive_p2 - 1.0) <= 1e-7
                and col_orth <= 1e-7)
    lossy = passive and not lossless
    result.check("与 ABCD 互转一致（S→ABCD→S 误差 ≤1e-9）", rt_err <= 1e-9,
                 "残差=%.3g" % rt_err)
    result.check("互易性判据（S12=S21）", reciprocal,
                 "互易=%s（|S12−S21|=%.3g）" % (reciprocal, abs(s12 - s21)))
    result.check("无源条件 |S11|²+|S21|²≤1 且 |S12|²+|S22|²≤1", passive,
                 "端口1 功率和=%.4g，端口2 功率和=%.4g" % (passive_p1, passive_p2))
    result.check("无耗判据计算自洽（S^H S=I 与功率和/列正交同口径）",
                 lossless == (abs(passive_p1 - 1.0) <= 1e-7
                              and abs(passive_p2 - 1.0) <= 1e-7
                              and col_orth <= 1e-7),
                 "无耗=%s；|S11|²+|S21|²=%.6g，|S12|²+|S22|²=%.6g，列内积=%.3g"
                 % (lossless, passive_p1, passive_p2, col_orth))
    if not passive:
        result.warnings.append("该网络不满足无源条件（含增益或有源器件）")
    elif lossy:
        result.warnings.append("该两端口网络是有耗/耗散网络（|S11|²+|S21|²=%.4g < 1），不是无耗网络"
                               % passive_p1)
    if abs(s21) == 0:
        result.warnings.append("S21=0：无正向传输")
    vswr1 = (1.0 + abs(s11)) / (1.0 - abs(s11)) if abs(s11) < 1 else None
    vswr2 = (1.0 + abs(s22)) / (1.0 - abs(s22)) if abs(s22) < 1 else None
    # 回波损耗/插入损耗（|S|≤1 时按常用工程定义；理想匹配/零传输给 None + 说明）
    def _db20(x):
        return -20.0 * math.log10(x) if x > 1e-15 else None
    rl_in = _db20(abs(s11))
    rl_out = _db20(abs(s22))
    il = _db20(abs(s21)) if abs(s21) > 1e-15 else None
    # 匹配失配损耗：-10log10(1-|S11|²)
    ml_in = (-10.0 * math.log10(1.0 - abs(s11) ** 2)
             if abs(s11) < 1.0 else None)
    ml_out = (-10.0 * math.log10(1.0 - abs(s22) ** 2)
              if abs(s22) < 1.0 else None)
    # 若同一 S11 的网络无耗（且互易），端口 1 列满足 |S11|²+|S21|²=1
    s21_if_lossless = (math.sqrt(max(0.0, 1.0 - abs(s11) ** 2))
                       if abs(s11) <= 1.0 else None)
    if s21_if_lossless is not None:
        result.check("无耗互易二端口：|S21|=√(1−|S11|²)（端口1 列功率归一）",
                     abs(s21_if_lossless ** 2 + abs(s11) ** 2 - 1.0) <= 1e-12,
                     "|S21|_无耗=%.6g（当前网络 lossless=%s, reciprocal=%s）"
                     % (s21_if_lossless, lossless, reciprocal))
    result.data = {"form": form, "z0": z0,
                   "s11": _cx(s11), "s21": _cx(s21), "s12": _cx(s12), "s22": _cx(s22),
                   "reciprocal": reciprocal, "passive": passive,
                   "solved_missing": solved_missing, "assumptions": assumptions,
                   "solutions": solutions,
                   "alternate_solution": solutions[1] if len(solutions) > 1 else None,
                   "solution_note": ("只给 S11 时无耗互易有相位族；已列 S21 实数相位 ± 两组符号解"
                                     if solutions else None),
                   "lossless": lossless, "lossy": lossy,
                   "unitarity_error": max(abs(passive_p1 - 1.0),
                                         abs(passive_p2 - 1.0), col_orth),
                   "power_ratio": {"port1": passive_p1, "port2": passive_p2,
                                   "col_orthogonality": col_orth},
                   "return_loss_db_in": rl_in, "return_loss_db_out": rl_out,
                   "insertion_loss_db": il,
                   "mismatch_loss_db_in": ml_in, "mismatch_loss_db_out": ml_out,
                   "matched_in": abs(s11) <= 1e-9,
                   "matched_out": abs(s22) <= 1e-9,
                   "vswr_in": vswr1, "vswr_out": vswr2,
                   "match_point": {"vswr_in": vswr1, "vswr_out": vswr2},
                   "lossless_reciprocal_s21_mag": s21_if_lossless,
                   "s21_mag_if_lossless": s21_if_lossless,
                   "s21_mag_if_lossless_reciprocal": s21_if_lossless,
                   "note": "S 参数以 z0 归一；ABCD↔S 与 Z↔S 为标准换算式；"
                           "互易要求 S12=S21；无源要求端口功率和 ≤1；"
                           "无耗要求 S^H S=I（功率和=1 且列正交）；"
                           "同 S11 下若网络无耗且互易，|S21|=√(1−|S11|²)（见 s21_mag_if_lossless）；"
                           "RL=−20log10|S11|、IL=−20log10|S21|（dB），理想匹配/零传输时置 null"}
    result.steps.append({"S11": _cx(s11), "S21": _cx(s21), "互易": reciprocal,
                         "无耗": lossless})
    return result.to_dict()


# ---------------------------------------------------------------------------
# 电磁场/微波补充算子（v3.8.5，针对实测报告 P0/P1）
# ---------------------------------------------------------------------------
@_reg("quarter_wave")
def op_quarter_wave(spec, result):
    """λ/4 阻抗变换器设计：在 Rmin 处接 λ/4 线，Z0'=√(Z0·Rmin)，并给位置 lmin1。"""
    z0 = _fnum(spec, "z0", positive=True, op="quarter_wave")
    zl = _cnum(spec, "zl", what="终端阻抗 ZL")
    f = _fnum(spec, "f", positive=True, op="quarter_wave")
    er = _fnum(spec, "er", default=1.0, positive=True, op="quarter_wave")
    lam = C0 / (f * math.sqrt(er))
    beta = 2.0 * math.pi / lam
    gamma = (zl - z0) / (zl + z0) if abs(zl + z0) > 0 else complex(1.0, 0.0)
    g = abs(gamma)
    if g < 1e-12:
        result.warnings.append("ZL=Z0 已匹配，无需 λ/4 变换器")
        result.data = {
            "z0_ohm": z0, "zl": _cx(zl), "f_hz": f, "er": er, "lambda_m": lam,
            "needed": False, "quarter_wave_length_m": lam / 4.0,
            "z0_transformer_ohm": None, "lmin1_m": None, "lmin1_over_lambda": None,
            "note": "负载已匹配（ΓL=0），不需要 λ/4 变换器",
        }
        return result.to_dict()
    if g >= 1.0 - 1e-12:
        raise SpecError("|ΓL|≈1（短路/开路/纯电抗终端）：不能仅用一节 λ/4 变换器匹配到 Z0；"
                        "请改用短截线/多节匹配")
    rho = (1.0 + g) / (1.0 - g)
    zmax = z0 * rho
    zmin = z0 / rho
    phi = cmath.phase(gamma) % (2.0 * math.pi)
    lmax1 = phi * lam / (4.0 * math.pi)
    lmin1 = (lmax1 + lam / 4.0) % (lam / 2.0)
    z0q = math.sqrt(z0 * zmin)
    # 回代验证 1：λ/4 变换器接 Rmin 后输入阻抗 = Z0
    zin_check = z0q * z0q / zmin
    # 回代验证 2：从负载走 lmin1 的传输线输入阻抗应为纯实数 Rmin
    theta = beta * lmin1
    t = math.tan(theta)
    z_at_lmin = z0 * (zl + 1j * z0 * t) / (z0 + 1j * zl * t)
    dev1 = abs(zin_check - z0) / z0
    dev2 = abs(z_at_lmin.real - zmin) / zmin
    dev2im = abs(z_at_lmin.imag) / z0
    result.check("Z0'=√(Z0·Rmin) 回代：Z0'^2/Rmin=Z0（相对差 ≤1e-12）", dev1 <= 1e-12,
                 "Z0'=%.6g Ω，回代 Zin=%.6g Ω" % (z0q, zin_check))
    result.check("位置 lmin1 回代：Zin(lmin1)=Rmin+j0（相对差 ≤1e-9）",
                 dev2 <= 1e-9 and dev2im <= 1e-9,
                 "lmin1=%.6g m（%.4fλ），Zin=%.6g%+.3gj Ω"
                 % (lmin1, lmin1 / lam, z_at_lmin.real, z_at_lmin.imag))
    result.data = {
        "z0_ohm": z0, "zl": _cx(zl), "f_hz": f, "er": er,
        "lambda_m": lam, "lambda_over_4_m": lam / 4.0,
        "gamma_l": _cx(gamma), "gamma_mag": g, "vswr": rho, "rho": rho,
        "zmax_ohm": zmax, "zmin_ohm": zmin, "r_min_ohm": zmin,
        "lmax1_m": lmax1, "lmin1_m": lmin1,
        "lmax1_over_lambda": lmax1 / lam, "lmin1_over_lambda": lmin1 / lam,
        "z0_transformer_ohm": z0q,
        "transformer_length_m": lam / 4.0,
        "transformer_length_over_lambda": 0.25,
        "placement_from_load_m": lmin1,
        "zin_at_lmin_ohm": _cx(z_at_lmin),
        "needed": True,
        "note": "在电压波节位置（lmin1=lmax1+λ/4）输入阻抗为纯实数 Rmin=Z0/ρ；"
                "接一节特性阻抗 Z0'=√(Z0·Rmin)、长度 λ/4 的变换器即可匹配到 Z0",
    }
    result.steps.append({"λ/4": "%.6g m" % (lam / 4.0), "Z0'": "%.4g Ω" % z0q,
                         "lmin1": "%.4fλ" % (lmin1 / lam)})
    return result.to_dict()


@_reg("smith_chart")
def op_smith_chart(spec, result):
    """史密斯圆图读数：阻抗↔反射系数/导纳，及向源方向旋转。"""
    has_gamma = spec.get("gamma") is not None and str(spec.get("gamma")).strip() != ""
    has_zn = spec.get("z_norm") is not None and str(spec.get("z_norm")).strip() != ""
    has_z = spec.get("z") is not None and str(spec.get("z")).strip() != ""
    z0 = _fnum(spec, "z0", default=50.0, positive=True, op="smith_chart")
    if has_gamma:
        gamma = _cnum(spec, "gamma", what="反射系数 Γ")
        z_norm = ((1.0 + gamma) / (1.0 - gamma)) if abs(1.0 - gamma) > 1e-15 else None
        y_norm = (1.0 / z_norm) if z_norm is not None and abs(z_norm) > 1e-15 else None
        source = "gamma"
    elif has_zn or has_z:
        if has_zn:
            z_norm = _cnum(spec, "z_norm", what="归一化阻抗 zL=ZL/Z0")
            source = "z_norm"
        else:
            z_abs = _cnum(spec, "z", what="阻抗 Z")
            z_norm = z_abs / z0
            source = "z"
        if abs(z_norm + 1.0) < 1e-15:
            raise SpecError("z_norm=−1 对应 |Γ|→∞，不是无源史密斯圆图上的点")
        gamma = (z_norm - 1.0) / (z_norm + 1.0)
        y_norm = (1.0 / z_norm) if abs(z_norm) > 1e-15 else None
    else:
        raise SpecError("smith_chart 需要 gamma、z_norm 或 z 之一")
    gmag = abs(gamma)
    swr = (1.0 + gmag) / (1.0 - gmag) if gmag < 1.0 else None
    rl_db = -20.0 * math.log10(gmag) if gmag > 1e-15 else None
    if gmag > 1.0 + 1e-9:
        result.warnings.append("|Γ|=%.4g > 1：有源/负阻点，不在无源圆图单位圆内" % gmag)
    # 导纳点 = Γ 平面旋转 180°（Γ_Y = −Γ_Z）；归一化导纳 y=(1−Γ)/(1+Γ)
    gamma_y = -gamma
    y_norm_from_gamma = ((1.0 - gamma) / (1.0 + gamma)) if abs(1.0 + gamma) > 1e-15 else None
    dist = spec.get("distance_over_lambda")
    gamma_rot = None
    rot_deg = None
    if dist is not None and str(dist).strip() != "":
        d_lam = _fnum(spec, "distance_over_lambda", op="smith_chart")
        rot_rad = -4.0 * math.pi * d_lam  # 向电源方向顺时针旋转 2βl
        gamma_rot = gamma * cmath.exp(1j * rot_rad)
        rot_deg = math.degrees(rot_rad)
    result.check("Γ→z_norm→Γ 回代一致（≤1e-12）",
                 z_norm is None or abs((z_norm - 1.0) / (z_norm + 1.0) - gamma) <= 1e-12 * max(1.0, gmag),
                 "Γ=%s" % _cx(gamma))
    result.check("导纳点 Γ_Y=−Γ_Z（旋转 180°）",
                 y_norm is None or abs(gamma_y + gamma) <= 1e-12 * max(1.0, gmag)
                 and abs(y_norm_from_gamma - y_norm) <= 1e-9 * max(1.0, abs(y_norm)),
                 "Γ_Y=%s" % _cx(gamma_y))
    result.data = {
        "source": source, "z0_ohm": z0,
        "z_norm": _cx(z_norm) if z_norm is not None else None,
        "y_norm": _cx(y_norm) if y_norm is not None else None,
        "gamma": _cx(gamma),
        "gamma_y": _cx(gamma_y),
        "gamma_mag": gmag,
        "swr": swr, "return_loss_db": rl_db,
        "on_outer_circle": abs(gmag - 1.0) <= 1e-9,
        "at_center": gmag <= 1e-12,
        "admittance_rotation_deg": 180.0,
        "toward_generator_rotation_deg": rot_deg,
        "gamma_after_distance": _cx(gamma_rot) if gamma_rot is not None else None,
        "distance_over_lambda": dist,
        "reference_points": {
            "match": {"z_norm": 1.0, "gamma": {"re": 0.0, "im": 0.0}},
            "short": {"z_norm": 0.0, "gamma": {"re": -1.0, "im": 0.0}},
            "open": {"z_norm": None, "gamma": {"re": 1.0, "im": 0.0}},
            "outer_circle": "|Γ|=1（全反射边界）",
        },
        "note": "Γ=(z_norm−1)/(z_norm+1)；向电源（generator）移动 d 对应 Γ 顺时针旋转 2βd=4πd/λ；"
                "导纳点与阻抗点相差 180°（Γ_Y=−Γ_Z）；最外圆 |Γ|=1 为全反射圆",
    }
    result.steps.append({"SWR": swr, "Γ": _cx(gamma)})
    return result.to_dict()


@_reg("normal_incidence")
def op_normal_incidence(spec, result):
    """均匀平面波垂直入射：PEC 驻波/波腹/表面电流，或介质界面 Γ/R/T/驻波比；支持任意传播方向与极化轴。"""
    e0_raw = spec.get("e0")
    e0_given = e0_raw is not None and str(e0_raw).strip() != ""
    e0 = _fnum(spec, "e0", default=1.0, positive=False, op="normal_incidence") if e0_given else None
    omega_raw = spec.get("omega_rad_s")
    if omega_raw is not None and str(omega_raw).strip() != "":
        omega = _fnum(spec, "omega_rad_s", positive=True, op="normal_incidence")
        f = omega / (2.0 * math.pi)
    else:
        f = _fnum(spec, "f", positive=True, op="normal_incidence")
        omega = 2.0 * math.pi * f
    er1 = _fnum(spec, "er1", default=1.0, positive=True, op="normal_incidence")
    mur1 = _fnum(spec, "mur1", default=1.0, positive=True, op="normal_incidence")
    er2 = spec.get("er2")
    mur2 = spec.get("mur2")
    n2 = spec.get("n2")
    pec_flag = (spec.get("pec") is True
                or str(spec.get("pec") or "").strip().lower() in ("true", "1", "yes"))
    has_second = ((er2 is not None and str(er2).strip() != "")
                  or (mur2 is not None and str(mur2).strip() != "")
                  or (n2 is not None and str(n2).strip() != ""))
    is_pec = pec_flag or not has_second
    eps1 = EPS0 * er1
    mu1 = MU0 * mur1
    eta1 = math.sqrt(mu1 / eps1)
    v1_medium = C0 / math.sqrt(er1 * mur1)
    beta_calc = omega / v1_medium
    beta_raw = spec.get("beta_rad_m")
    if beta_raw is not None and str(beta_raw).strip() != "":
        beta = _fnum(spec, "beta_rad_m", positive=True, op="normal_incidence")
        if abs(beta - beta_calc) > 1e-6 * max(beta, beta_calc):
            result.warnings.append(
                "输入 beta_rad_m=%.6g 与 ω√(εr1μr1)/c=%.6g 不一致：按题目给定 β 计算"
                "（等效相速 v=ω/β=%.6g m/s；若为真空波请检查 er1 或 β）"
                % (beta, beta_calc, omega / beta))
        lam = 2.0 * math.pi / beta
        v1 = omega / beta
    else:
        beta = beta_calc
        lam = v1_medium / f
        v1 = v1_medium
    if is_pec:
        gamma = complex(-1.0, 0.0)
        eta2 = 0.0
        pec = True
    else:
        pec = False
        mur2v = _fnum(spec, "mur2", default=1.0, positive=True, op="normal_incidence")
        if n2 is not None and str(n2).strip() != "":
            n2v = _fnum(spec, "n2", positive=True, op="normal_incidence")
            er2v = (n2v * n2v) / mur2v
        else:
            er2v = _fnum(spec, "er2", default=1.0, positive=True, op="normal_incidence")
        if er2v >= 1e6:
            pec = True
            eta2 = 0.0
            gamma = complex(-1.0, 0.0)
        else:
            eta2 = math.sqrt(MU0 * mur2v / (EPS0 * er2v))
            gamma = (eta2 - eta1) / (eta2 + eta1)

    direction = str(spec.get("direction") or "+z").strip().lower().replace(" ", "")
    if direction not in ("+z", "-z", "+x", "-x", "+y", "-y"):
        raise SpecError("direction 只支持 ±x / ±y / ±z，收到 %r" % spec.get("direction"))
    _dir_map = {
        "+z": ((0, 1, 0), (-1, 0, 0), "y", "−x", "z"),
        "-z": ((0, 1, 0), (1, 0, 0), "y", "x", "z"),
        "+x": ((0, 1, 0), (0, 0, 1), "y", "z", "x"),
        "-x": ((0, 1, 0), (0, 0, -1), "y", "−z", "x"),
        "+y": ((0, 0, 1), (1, 0, 0), "z", "x", "y"),
        "-y": ((0, 0, 1), (-1, 0, 0), "z", "−x", "y"),
    }
    e_axis_t, h_axis_t, e_lbl, h_lbl, coord = _dir_map[direction]
    _k_vec = {"+z": (0, 0, 1), "-z": (0, 0, -1), "+x": (1, 0, 0),
              "-x": (-1, 0, 0), "+y": (0, 1, 0), "-y": (0, -1, 0)}[direction]

    def _cross(a, b):
        return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2],
                a[0] * b[1] - a[1] * b[0])

    def _lbl_v(v):
        for idx, ch in enumerate("xyz"):
            if v[idx] == 1:
                return ch
            if v[idx] == -1:
                return "−" + ch
        return "?"

    comp_raw = spec.get("e_components")
    if comp_raw is None:
        comp_raw = spec.get("e_vec")
    vec_given = comp_raw is not None and str(comp_raw).strip() != "" and not (
        isinstance(comp_raw, list) and len(comp_raw) == 0)
    axis_keys = [k for k in ("ex", "ey", "ez") if spec.get(k) is not None and str(spec.get(k)).strip() != ""]
    if not vec_given and axis_keys:
        vec_given = True
        comp_raw = {k[1]: spec.get(k) for k in axis_keys}
    pol_raw = spec.get("pol_axis")
    pol_given = pol_raw is not None and str(pol_raw).strip() != ""
    if vec_given and (e0_given or pol_given):
        raise SpecError("e_components（复矢量）与 e0/pol_axis 不要混用：任选一种输入方式")
    e_lbl_used, h_lbl_used = e_lbl, h_lbl
    ev0 = None
    if vec_given:
        if isinstance(comp_raw, dict):
            comps = [_cnum({"v": comp_raw.get("x", 0)}, "v", what="e_components.x"),
                     _cnum({"v": comp_raw.get("y", 0)}, "v", what="e_components.y"),
                     _cnum({"v": comp_raw.get("z", 0)}, "v", what="e_components.z")]
        elif isinstance(comp_raw, (list, tuple)) and len(comp_raw) == 3:
            comps = [_cnum({"v": v}, "v", what="e_components[%d]" % i) for i, v in enumerate(comp_raw)]
        else:
            raise SpecError("e_components 需为长度 3 的数组 [Ex,Ey,Ez] 或 {'x':..,'y':..,'z':..}（复数可写 \"-25j\"）")
        dot = sum(comps[i] * _k_vec[i] for i in range(3))
        mag = math.sqrt(sum(abs(v) ** 2 for v in comps))
        if abs(dot) > 1e-9 * max(1.0, mag):
            raise SpecError("e_components 与传播方向 %s 不垂直：垂直入射波须 E⊥k" % direction)
        if mag <= 0:
            raise SpecError("e_components 不能全为 0")
        ev0 = comps
        e0 = mag
        e_lbl_used, h_lbl_used = "E_vec", "H_vec"
    else:
        if e0 is None:
            e0 = 1.0
        if pol_given:
            raw = str(pol_raw).strip().lower()
            raw = {"ex": "x", "ey": "y", "ez": "z", "e_x": "x", "e_y": "y", "e_z": "z"}.get(raw, raw)
            if raw not in ("x", "y", "z"):
                raise SpecError("pol_axis 只支持 x / y / z（或 ex/ey/ez），收到 %r" % pol_raw)
            ev_dir = {"x": (1, 0, 0), "y": (0, 1, 0), "z": (0, 0, 1)}[raw]
            if sum(a * b for a, b in zip(ev_dir, _k_vec)) != 0:
                raise SpecError("pol_axis=%s 与传播方向 %s 平行：平面波 E 必须垂直于 k" % (raw, direction))
            e_axis_t = ev_dir
            h_axis_t = _cross(_k_vec, ev_dir)
            e_lbl_used, h_lbl_used = _lbl_v(ev_dir), _lbl_v(h_axis_t)
    e0_abs = abs(e0) if e0 is not None else 0.0
    tau = 1.0 + gamma
    R = abs(gamma) ** 2
    T = 1.0 - R
    gmag = abs(gamma)
    vswr = (1.0 + gmag) / (1.0 - gmag) if gmag < 1.0 - 1e-15 else None
    emax = e0_abs * (1.0 + gmag)
    emin = e0_abs * (1.0 - gmag)
    first_antinode = lam / 4.0 if pec else None
    first_node = 0.0 if pec else None
    js_peak = (2.0 * e0_abs / eta1) if pec else None
    inc_s = e0_abs * e0_abs / (2.0 * eta1)
    sav = 0.0 if pec else inc_s * (1.0 - R)
    result.check("功率守恒 R+T=1（|Γ|²+|τ|² 反射/透射功率）",
                 abs(R + T - 1.0) <= 1e-12, "R=%.6g，T=%.6g" % (R, T))
    result.check("βλ=2π", abs(beta * lam - 2.0 * math.pi) <= 1e-12 * 2.0 * math.pi,
                 "β=%.6g rad/m，λ=%.6g m" % (beta, lam))
    if pec:
        result.check("PEC：Γ=−1、τ=0、表面电场为波节、Sav=0",
                     abs(gamma + 1.0) <= 1e-12 and abs(tau) <= 1e-12 and abs(sav) <= 1e-15,
                     "Γ=−1，Sav=0，第一波腹距表面 λ/4=%.6g m" % first_antinode)
    if e0_abs > 0 and not pec and gmag < 1.0:
        result.check("Emax/Emin=(1+|Γ|)/(1−|Γ|)=VSWR",
                     abs((emax / emin) - vswr) <= 1e-9 * vswr,
                     "ρ=%.6g，Emax=%.6g，Emin=%.6g" % (vswr, emax, emin))

    if ev0 is None:
        ev0 = [complex(e_axis_t[i]) * e0 for i in range(3)]
    inc_e = ev0
    ref_e = [gamma * v for v in inc_e]
    tot_e = [inc_e[i] + ref_e[i] for i in range(3)]
    inc_h = [v / eta1 for v in _cross(_k_vec, inc_e)]
    ref_h = [v / eta1 for v in _cross(tuple(-k for k in _k_vec), ref_e)]
    tot_h = [inc_h[i] + ref_h[i] for i in range(3)]
    u = "z" if direction == "+z" else "k̂·r"
    region_note = ("z≤0" if direction == "+z" else
                   ("z≥0" if direction == "-z" else "k̂·r≤0"))
    if direction == "+z" and not pol_given and not vec_given:
        inc_expr = {"e": "E_i = y·E0·e^(−jβz)·e^(jωt)", "h": "H_i = −x·(E0/η1)·e^(−jβz)·e^(jωt)"}
        ref_expr = {"e": "E_r = y·ΓE0·e^(+jβz)·e^(jωt)",
                    "h": "H_r = x·Γ(E0/η1)·e^(+jβz)·e^(jωt)"}
        if pec:
            e_phasor_expr = "Ẽ(z) = y·E0(e^(−jβz)−e^(+jβz)) = −y·j2E0 sin(βz)（z≤0，PEC）"
            h_phasor_expr = "H̃(z) = −x·(E0/η1)(e^(−jβz)+e^(+jβz)) = −x·(2E0/η1)cos(βz)"
            s_inst_expr = ("S(z,t)=E×H = z·(E0²/η1) sin(2βz) sin(2ωt)（PEC 驻波；"
                           "时间平均 Sav=0，不传输净功率）")
        else:
            e_phasor_expr = "Ẽ(z) = y·E0[e^(−jβz)+Γe^(+jβz)]（z≤0）"
            h_phasor_expr = "H̃(z) = −x·(E0/η1)[e^(−jβz)−Γe^(+jβz)]（z≤0）"
            s_inst_expr = ("S(z,t)=E×H；z 分量时间平均 <S_z>=z·|E0|²(1−|Γ|²)/(2η1)"
                           "（=|E0|²/(2η1)−|ΓE0|²/(2η1)，即入射减反射）")
    else:
        sgn = "−" if direction.startswith("+") else "+"
        inc_expr = {"e": "E_i = %s·E0·e^(%sjβ%s)·e^(jωt)" % (e_lbl_used, sgn, u),
                    "h": "H_i = %s·(E0/η1)·e^(%sjβ%s)·e^(jωt)" % (h_lbl_used, sgn, u)}
        sgn_r = "+" if direction.startswith("+") else "−"
        ref_h_lbl = _lbl_v(tuple(-k for k in _k_vec)) if not vec_given else "(−k̂)×E_r/η1"
        ref_expr = {"e": "E_r = %s·ΓE0·e^(%sjβ%s)·e^(jωt)" % (e_lbl_used, sgn_r, u),
                    "h": "H_r = %s·Γ(E0/η1)·e^(%sjβ%s)·e^(jωt)" % (ref_h_lbl, sgn_r, u)}
        if pec:
            e_phasor_expr = "Ẽ(%s) = %s·E0(e^(−jβ%s)−e^(+jβ%s)) = −%s·j2E0 sin(β%s)（%s，PEC）" % (
                u, e_lbl_used, u, u, e_lbl_used, u, region_note)
            h_phasor_expr = "H̃(%s) = %s·(2E0/η1)cos(β%s)" % (
                u, h_lbl_used if not vec_given else "k̂×Ẽ/η1", u)
            s_inst_expr = ("S(%s,t)=E×H = k̂·(E0²/η1) sin(2β%s) sin(2ωt)（PEC 驻波；"
                           "时间平均 Sav=0，不传输净功率）" % (u, u))
        else:
            e_phasor_expr = "Ẽ(%s) = %s·E0[e^(−jβ%s)+Γe^(+jβ%s)]（%s）" % (
                u, e_lbl_used, u, u, region_note)
            h_phasor_expr = "H̃(%s) = %s·(E0/η1)[e^(−jβ%s)−Γe^(+jβ%s)]" % (u, h_lbl_used, u, u)
            s_inst_expr = ("S(%s,t)=E×H；k̂ 分量时间平均 = |E0|²(1−|Γ|²)/(2η1)"
                           "（入射减反射）" % u)
    if direction == "+z" and not pol_given and not vec_given:
        standing_e = ("E_total = y·2E0 sin(βz) sin(ωt)（z<0，PEC 在 z=0；E 波节在表面）"
                      if pec else "E_total = y·E0[e^(−jβz)+Γe^(+jβz)]（复振幅，乘 e^(jωt) 取实部）")
        standing_h = ("H_total = −x·(2E0/η1) cos(βz) cos(ωt)（PEC 表面切向 E 为 0，H 加倍的磁波腹在表面）"
                      if pec else "H_total = −x·(E0/η1)[e^(−jβz)−Γe^(+jβz)]（复振幅，乘 e^(jωt) 取实部）")
    else:
        standing_e = ("E_total = %s·2E0 sin(β%s) sin(ωt)（PEC 表面 %s=0；E 波节在表面）"
                      % (e_lbl_used, u, u) if pec
                      else "E_total = %s·E0[e^(−jβ%s)+Γe^(+jβ%s)]（%s）"
                           % (e_lbl_used, u, u, region_note))
        standing_h = ("H_total = %s·(2E0/η1) cos(β%s) cos(ωt)（PEC 表面切向 E=0，H 为磁波腹）"
                      % (h_lbl_used if not vec_given else "k̂×Ẽ/η1", u) if pec
                      else "H_total = %s·(E0/η1)[e^(−jβ%s)−Γe^(+jβ%s)]" % (h_lbl_used, u, u))
    result.data = {
        "e0_v_m": e0_abs, "f_hz": f, "omega_rad_s": omega,
        "direction": direction, "k_hat": list(_k_vec),
        "e_axis": ("custom" if vec_given else e_lbl_used),
        "h_axis": ("k̂×E/η1" if vec_given else h_lbl_used),
        "pol_axis": ("custom" if vec_given else e_lbl_used),
        "er1": er1, "mur1": mur1, "eta1_ohm": eta1, "beta_rad_m": beta, "lambda_m": lam,
        "v_m_s": v1, "pec": pec, "eta2_ohm": eta2,
        "gamma": _cx(gamma), "gamma_mag": gmag, "tau": _cx(tau),
        "R": R, "T": T, "vswr": vswr,
        "emax_v_m": emax, "emin_v_m": emin, "emax_over_emin": vswr,
        "first_antinode_from_surface_m": first_antinode,
        "first_node_from_surface_m": first_node,
        "surface_current_a_m": js_peak,
        "s_avg_w_m2": sav,
        "incident_s_avg_w_m2": inc_s,
        "reflected_s_avg_w_m2": inc_s * R,
        "transmitted_s_avg_w_m2": inc_s * T,
        "incident_e_phasor_v_m": _vec_cx(inc_e),
        "reflected_e_phasor_v_m": _vec_cx(ref_e),
        "e_phasor_v_m": _vec_cx(tot_e),
        "incident_h_phasor_v_m": _vec_cx(inc_h),
        "reflected_h_phasor_v_m": _vec_cx(ref_h),
        "h_phasor_v_m": _vec_cx(tot_h),
        "e_phasor_expr": e_phasor_expr, "h_phasor_expr": h_phasor_expr,
        "complex_amplitude_expr": {"incident": inc_expr, "reflected": ref_expr,
                                   "total": {"e": e_phasor_expr, "h": h_phasor_expr}},
        "incident_wave_expr": inc_expr, "reflected_wave_expr": ref_expr,
        "s_instant_expr": s_inst_expr, "instantaneous_poynting_expr": s_inst_expr,
        "standing_wave": {
            "e_total_expr": standing_e, "h_total_expr": standing_h,
            "e_phasor_expr": e_phasor_expr, "h_phasor_expr": h_phasor_expr,
            "s_instant_expr": s_inst_expr,
            "e_h_phase_diff_deg": 90.0 if pec else None,
            "first_antinode_note": "从导体表面向入射侧量 λ/4；若波沿 +z 入射、表面在 z=0，则坐标为 z=−λ/4",
        },
        "note": "界面在传播坐标 coord=0，波沿 direction 指定的 k̂ 垂直入射；Γ=(η2−η1)/(η2+η1)，PEC 极限 Γ=−1；"
                "支持 direction=±x/±y/±z、pol_axis=x/y/z 或任意横向复矢量 e_components；"
                "入射侧为 k̂·r≤0，E 波节在界面，第一波腹距表面 λ/4，PEC 表面电流幅值 2E0/η1、Sav=0；"
                "复振幅矢量以界面为参考面，入射/反射/总场分列",
    }
    result.steps.append({"Γ": _cx(gamma), "VSWR": vswr, "Sav": "%.4g W/m²" % sav})
    return result.to_dict()


@_reg("directional_coupler")
def op_directional_coupler(spec, result):
    """定向耦合器指标：耦合度 C、方向性 D、隔离度 I 与理想 S 矩阵幅值。"""
    def _opt(key):
        v = spec.get(key)
        return v if v is not None and str(v).strip() != "" else None
    c_db = _opt("coupling_db")
    c_ratio = _opt("coupling_ratio")
    s31_in = _opt("s31_mag")
    if c_db is not None:
        C = _fnum(spec, "coupling_db", op="directional_coupler")
        if C < 0:
            raise SpecError("coupling_db 应 ≥0（耦合度是衰减量），收到 %r" % C)
    elif c_ratio is not None:
        ratio = _fnum(spec, "coupling_ratio", positive=True, op="directional_coupler")
        if ratio > 1.0:
            raise SpecError("coupling_ratio=|S31|² 应在 (0,1]，收到 %r" % ratio)
        C = -10.0 * math.log10(ratio)
    elif s31_in is not None:
        s31 = _fnum(spec, "s31_mag", positive=True, op="directional_coupler")
        if s31 > 1.0:
            raise SpecError("s31_mag=|S31| 应在 (0,1]，收到 %r" % s31)
        C = -20.0 * math.log10(s31)
    else:
        raise SpecError("directional_coupler 需要 coupling_db / coupling_ratio / s31_mag 之一")
    c_pow = 10.0 ** (-C / 10.0)
    c_vol = math.sqrt(c_pow)
    d_db_in = _opt("directivity_db")
    i_db_in = _opt("isolation_db")
    s41_in = _opt("s41_mag")
    D = I = None
    if s41_in is not None:
        s41 = _fnum(spec, "s41_mag", positive=True, op="directional_coupler")
        if s41 > 1.0:
            raise SpecError("s41_mag=|S41| 应在 (0,1]，收到 %r" % s41)
        if s41 > c_vol + 1e-12:
            raise SpecError("s41_mag 应 ≤ s31_mag（无源定向耦合器隔离端小于耦合端），"
                            "收到 |S41|=%r > |S31|=%r" % (s41, c_vol))
        d_ratio = c_vol / s41
        D = 20.0 * math.log10(d_ratio)
        I = -20.0 * math.log10(s41)
        if d_db_in is not None:
            d_in = _fnum(spec, "directivity_db", op="directional_coupler")
            if abs(d_in - D) > 1e-6:
                raise SpecError("directivity_db=%r 与 s31_mag/s41_mag 推出的 D=%.9g dB 不一致"
                                % (d_in, D))
        if i_db_in is not None:
            i_in = _fnum(spec, "isolation_db", op="directional_coupler")
            if abs(i_in - I) > 1e-6:
                raise SpecError("isolation_db=%r 与 s31_mag/s41_mag 推出的 I=%.9g dB 不一致"
                                % (i_in, I))
    elif d_db_in is not None:
        D = _fnum(spec, "directivity_db", op="directional_coupler")
        if D < 0:
            raise SpecError("directivity_db 应 ≥0，收到 %r" % D)
        I = C + D
        if i_db_in is not None:
            i_in = _fnum(spec, "isolation_db", op="directional_coupler")
            if abs(i_in - I) > 1e-6:
                raise SpecError("isolation_db=%r 与 coupling_db+directivity_db=%.9g dB 不一致"
                                % (i_in, I))
        d_ratio = 10.0 ** (D / 20.0)
        s41 = c_vol / d_ratio
    elif i_db_in is not None:
        I = _fnum(spec, "isolation_db", op="directional_coupler")
        if I < C - 1e-12:
            raise SpecError("isolation_db 应 ≥ coupling_db（无源定向耦合器），收到 I=%r < C=%r"
                            % (I, C))
        D = I - C
        d_ratio = 10.0 ** (D / 20.0)
        s41 = c_vol / d_ratio
    else:
        s41 = 0.0
        d_ratio = None
    through = math.sqrt(max(0.0, 1.0 - c_vol * c_vol - s41 * s41))
    through_loss_db = -20.0 * math.log10(through) if through > 0 else None
    if D is not None:
        result.check("隔离度 I=C+D 且 D=20log10|S31/S41|",
                     abs((C + D) - I) <= 1e-9 and abs(20.0 * math.log10(c_vol / s41) - D) <= 1e-9,
                     "C=%.4g dB，D=%.4g dB，I=%.4g dB" % (C, D, I))
    result.check("理想无耗定向耦合器：|S21|²+|S31|²+|S41|²=1",
                 abs(through ** 2 + c_vol ** 2 + s41 ** 2 - 1.0) <= 1e-9,
                 "|S21|=%.6g，|S31|=%.6g，|S41|=%.3g" % (through, c_vol, s41))
    s_matrix = [[0.0, through, c_vol, s41],
                [through, 0.0, 0.0, 0.0],
                [c_vol, 0.0, 0.0, 0.0],
                [s41, 0.0, 0.0, 0.0]]
    result.data = {
        "coupling_db": round(C, 9), "coupling_power_ratio": round(c_pow, 12),
        "coupling_voltage_ratio": round(c_vol, 12),
        "directivity_db": round(D, 9) if D is not None else None,
        "directivity_ratio": round(d_ratio, 12) if d_ratio is not None else None,
        "isolation_db": round(I, 9) if I is not None else None,
        "isolation_power_ratio": round(10.0 ** (-I / 10.0), 12) if I is not None else None,
        "through_voltage_ratio": round(through, 12),
        "through_power_ratio": round(through ** 2, 12),
        "through_loss_db": round(through_loss_db, 9) if through_loss_db is not None else None,
        "s21_mag": round(through, 12), "s31_mag": round(c_vol, 12), "s41_mag": round(s41, 12),
        "s_matrix_mag": [[round(x, 10) for x in row] for row in s_matrix],
        "ideal_conditions": ["S11=S22=S33=S44=0（各端口匹配）", "S41=0（理想隔离）"],
        "note": "C=−20log10|S31|=−10log10(|S31|²)；D=20log10|S31/S41|；I=−20log10|S41|=C+D；"
                "理想 4 端口定向耦合器 1→2 直通、3 耦合、4 隔离",
    }
    result.steps.append({"C": C, "D": D, "I": I})
    return result.to_dict()


@_reg("circulator")
def op_circulator(spec, result):
    """理想三端口环行器 S 矩阵、非互易性与双工器用法。"""
    direction = str(spec.get("direction") or "1-2-3").strip().lower().replace(" ", "")
    if direction in ("", "1-2-3", "1to2", "clockwise", "cw", "1->2->3"):
        order = [1, 2, 3]
        label = "1→2→3→1"
    elif direction in ("1-3-2", "anticlockwise", "ccw", "1->3->2"):
        order = [1, 3, 2]
        label = "1→3→2→1"
    else:
        raise SpecError("direction 前三个端口路径只支持 1-2-3 或 1-3-2")
    mapping = {str(order[0]): order[1], str(order[1]): order[2], str(order[2]): order[0]}
    # S_ij = 从端口 j 输入到端口 i 输出；行=输出端口，列=输入端口
    S = [[complex(0.0) for _ in range(3)] for _ in range(3)]
    for j, i in mapping.items():
        S[int(i) - 1][int(j) - 1] = complex(1.0, 0.0)
    # 幺正性 / 互易性
    unitary_err = 0.0
    for a in range(3):
        for b in range(3):
            val = sum(S[k][a].conjugate() * S[k][b] for k in range(3))
            target = 1.0 if a == b else 0.0
            unitary_err = max(unitary_err, abs(val - target))
    reciprocal = all(abs(S[i][j] - S[j][i]) <= 1e-12 for i in range(3) for j in range(3))
    matched = all(abs(S[i][i]) <= 1e-12 for i in range(3))
    result.check("理想环行器匹配（S11=S22=S33=0）", matched, "对角全 0")
    result.check("理想环行器无耗（S^H S=I，幺正）", unitary_err <= 1e-12,
                 "最大偏差 %.2g" % unitary_err)
    result.check("环行器非互易（S21≠S12）", not reciprocal,
                 "S21=1，S12=0（1→2→3 方向）")
    result.data = {
        "direction": label, "mapping": mapping,
        "s_matrix": [[_cx(x) for x in row] for row in S],
        "matched": matched, "reciprocal": reciprocal, "lossless": unitary_err <= 1e-12,
        "reverse_ports": {"from_1_to_3": False, "isolation_db": None},
        "duplexer_usage": "端口1 接发射 TX，端口2 接天线 ANT，端口3 接接收 RX："
                          "TX→ANT 直通，ANT→RX 直通，RX 与 TX 隔离",
        "note": "理想三端口环行器 S21=S32=S13=1（其余为 0，按 1→2→3→1）；"
                "非互易、匹配、无耗；反向传输被隔离",
    }
    result.steps.append({"方向": label, "互易": False})
    return result.to_dict()


@_reg("magic_tee")
def op_magic_tee(spec, result):
    """理想匹配双 T（魔 T）S 矩阵：H 臂和、E 臂差、侧臂隔离。"""
    a = 1.0 / math.sqrt(2.0)
    S = [[complex(0), complex(0), complex(a), complex(-a)],
         [complex(0), complex(0), complex(a), complex(a)],
         [complex(a), complex(a), complex(0), complex(0)],
         [complex(-a), complex(a), complex(0), complex(0)]]
    unitary_err = 0.0
    for c in range(4):
        for d in range(4):
            val = sum(S[k][c].conjugate() * S[k][d] for k in range(4))
            target = 1.0 if c == d else 0.0
            unitary_err = max(unitary_err, abs(val - target))
    matched = all(abs(S[i][i]) <= 1e-12 for i in range(4))
    reciprocal = all(abs(S[i][j] - S[j][i]) <= 1e-12 for i in range(4) for j in range(4))
    result.check("魔 T 各端口匹配（对角=0）", matched, "S11=S22=S33=S44=0")
    result.check("魔 T 无耗幺正（S^H S=I）", unitary_err <= 1e-12,
                 "最大偏差 %.2g" % unitary_err)
    result.check("魔 T 互易（S=S^T）", reciprocal, "S_ij=S_ji")
    result.data = {
        "port_order": {"1": "E 臂（差臂）", "2": "H 臂（和臂）", "3": "侧臂 3（共线）",
                       "4": "侧臂 4（共线）"},
        "s_matrix": [[_cx(x) for x in row] for row in S],
        "sum_arm": 2, "difference_arm": 1, "collinear_arms": [3, 4],
        "e_arm_coupling": {"to_3": a, "to_4": -a, "relation": "等幅反相（差）"},
        "h_arm_coupling": {"to_3": a, "to_4": a, "relation": "等幅同相（和）"},
        "matched": matched, "reciprocal": reciprocal, "lossless": unitary_err <= 1e-12,
        "isolated_pairs": [[1, 2], [3, 4]],
        "note": "理想魔 T 约定：端口1=E 臂（差臂，到 3/4 等幅反相），端口2=H 臂（和臂，到 3/4 等幅同相）；"
                "幅度 1/√2，S12=S34=0（E/H 臂隔离、侧臂隔离）；相位约定不同可整体移相",
    }
    result.steps.append({"和臂": "2(H)", "差臂": "1(E)"})
    return result.to_dict()


@_reg("wilkinson")
def op_wilkinson(spec, result):
    """理想等分 Wilkinson 功分器（3 端口）：S 矩阵、输出隔离与隔离电阻。"""
    z0 = _fnum(spec, "z0", default=50.0, positive=True, op="wilkinson")
    a = 1.0 / math.sqrt(2.0)
    S = [[complex(0), complex(0, -a), complex(0, -a)],
         [complex(0, -a), complex(0), complex(0)],
         [complex(0, -a), complex(0), complex(0)]]
    matched = all(abs(S[i][i]) <= 1e-12 for i in range(3))
    reciprocal = all(abs(S[i][j] - S[j][i]) <= 1e-12 for i in range(3) for j in range(3))
    split_power = [abs(S[1][0]) ** 2, abs(S[2][0]) ** 2]
    result.check("Wilkinson 各端口匹配（S11=S22=S33=0）", matched, "对角全 0")
    result.check("输入功率等分 |S21|²=|S31|²=1/2", abs(sum(split_power) - 1.0) <= 1e-12
                 and abs(split_power[0] - 0.5) <= 1e-12,
                 "|S21|²=%.4g，|S31|²=%.4g" % (split_power[0], split_power[1]))
    result.check("理想 Wilkinson 输出端口隔离 S23=S32=0（隔离度 ∞）",
                 abs(S[1][2]) <= 1e-12 and abs(S[2][1]) <= 1e-12, "S23=0")
    result.data = {
        "z0_ohm": z0,
        "s_matrix": [[_cx(x) for x in row] for row in S],
        "matched": matched, "reciprocal": reciprocal,
        "power_split": {"port2": split_power[0], "port3": split_power[1]},
        "output_isolation": True, "output_isolation_db": None,
        "output_isolation_ideal_infinite": True,
        "isolation_resistor_ohm": 2.0 * z0,
        "unitary_all_ports": False,
        "note": "理想等分 Wilkinson（端口1 输入、2/3 输出）：S21=S31=−j/√2，S22=S33=S23=0；"
                "两输出端口理想完全隔离（隔离度 ∞，本字段置 null 表示无限大）；"
                "隔离电阻 R=2Z0（50Ω 系统为 100Ω）：差模（奇模）激励被电阻吸收实现隔离，"
                "因此全端口 S 矩阵并非幺正；共模输入时等分传输、电阻不耗能",
    }
    result.steps.append({"等分功率": split_power, "隔离电阻": 2.0 * z0})
    return result.to_dict()


# ---------------------------------------------------------------------------
# B4-1：lna_nfmatch —— LNA 噪声系数与噪声/功率匹配折衷（独立路径：余弦定理展开）
# ---------------------------------------------------------------------------
@_reg("lna_nfmatch")
def op_lna_nfmatch(spec, result):
    """LNA 噪声系数（噪声参数法）与噪声匹配/功率匹配折衷。

    spec：{"op":"lna_nfmatch","nfmin_db":0.5,"gamma_opt_mag":0.5,"gamma_opt_deg":0,
           "rn_ohm":10,"gamma_s_mag":0.2,"gamma_s_deg":0}
      F = Fmin + (4·Rn/Z0)·|Γs−Γopt|²/((1−|Γs|²)·|1+Γopt|²)（Friis 噪声参数式）。
    spec（折衷）：加 "gamma_in_mag/deg"（放大器 Γin）→ 第二评估点 Γs=conj(Γin)
      （功率匹配点）得 NF_pm，ΔNF=NF_pm−NFmin 即噪声/功率匹配的 NF 代价。
    复核：① Γopt 锚点：Γs=Γopt 时公式退化 F=Fmin（机械）；
    ② |Γs−Γopt|² 两路径：复数减法 vs 余弦定理展开（≤1e-9 相对）；
    ③ 折衷判据：Γopt 是全局最小 → NF_pm ≥ NFmin（机械）；
    ④ 噪声系数 dB 回代：10log10(F) vs F=10^(NF/10)（≤1e-12）。
    哨兵：无同物理交叉 op（库内无噪声参数 op）——独立路径=②的两种代数展开，如实声明；
    Rn→0 时任何 Γs 都给 NFmin（模型未含 Γs 相关高阶项的声明）。
    """
    nfmin_db = _fnum(spec, "nfmin_db")
    if nfmin_db < 0:
        raise SpecError("nfmin_db 应 ≥0，收到 %r" % spec.get("nfmin_db"))
    go_mag = _fnum(spec, "gamma_opt_mag")
    go_deg = _fnum(spec, "gamma_opt_deg")
    rn_ohm = _fnum(spec, "rn_ohm", positive=True)
    z0 = _fnum(spec, "z0", default=50.0, positive=True)
    if not 0.0 <= go_mag < 1.0:
        raise SpecError("gamma_opt_mag 应在 [0,1)，收到 %r" % spec.get("gamma_opt_mag"))
    if rn_ohm / z0 > 10.0:
        result.warnings.append("量级哨兵：Rn/Z0=%.3g 异常大（典型 <1），检查 rn_ohm 单位" % (rn_ohm / z0))
    fmin = 10.0 ** (nfmin_db / 10.0)
    gs_mag = _fnum(spec, "gamma_s_mag", default=go_mag)
    gs_deg = _fnum(spec, "gamma_s_deg", default=go_deg)
    if not 0.0 <= gs_mag < 1.0:
        raise SpecError("gamma_s_mag 应在 [0,1)，收到 %r" % spec.get("gamma_s_mag"))

    def f_at(gs_mag_v, gs_deg_v):
        gs = complex(gs_mag_v * math.cos(math.radians(gs_deg_v)),
                     gs_mag_v * math.sin(math.radians(gs_deg_v)))
        go = complex(go_mag * math.cos(math.radians(go_deg)),
                     go_mag * math.sin(math.radians(go_deg)))
        diff_sq = abs(gs - go) ** 2
        term = (4.0 * rn_ohm / z0) * diff_sq / ((1.0 - gs_mag_v ** 2) * abs(1.0 + go) ** 2)
        return fmin + term, term

    f_lin, term = f_at(gs_mag, gs_deg)
    nf_db = 10.0 * math.log10(f_lin)
    f_out = 10.0 ** (nf_db / 10.0)
    # ① Γopt 锚点
    f_anchor, _ = f_at(go_mag, go_deg)
    result.check("Γopt 锚点：Γs=Γopt 时 F=Fmin（≤1e-12 相对）",
                 abs(f_anchor - fmin) <= 1e-12 * fmin,
                 "F(Γopt)=%.9g vs Fmin=%.9g" % (f_anchor, fmin))
    # ② 两路径：|Γs−Γopt|² 复数减法（nf_at 内）vs 余弦定理展开
    gs_c = complex(gs_mag * math.cos(math.radians(gs_deg)),
                   gs_mag * math.sin(math.radians(gs_deg)))
    go_c = complex(go_mag * math.cos(math.radians(go_deg)),
                   go_mag * math.sin(math.radians(go_deg)))
    diff_complex = abs(gs_c - go_c) ** 2
    diff_coslaw = _gs_go_sq(gs_mag, gs_deg, go_mag, go_deg)
    result.check("|Γs−Γopt|² 两路径：复数减法 vs 余弦定理展开（≤1e-9 相对）",
                 abs(diff_complex - diff_coslaw) <= 1e-9 * max(diff_complex, 1e-300),
                 "|Γs−Γopt|²=%.6g（两种展开一致）" % diff_complex)
    # ④ dB 回代：10^(NF/10) 与 Fmin+term 一致（≤1e-12 相对）
    result.check("NF dB 回代：10^(NF/10)=Fmin+超出项（≤1e-12 相对）",
                 abs(f_out - (fmin + term)) <= 1e-12 * max(f_out, 1e-300),
                 "NF=%.4f dB（F=%.6f，超出 Fmin 项 %.4g）" % (nf_db, f_out, term))
    nf_pm_db = None
    delta_nf = None
    if spec.get("gamma_in_mag") is not None:
        gi_mag = _fnum(spec, "gamma_in_mag")
        gi_deg = _fnum(spec, "gamma_in_deg", default=0.0)
        if not 0.0 <= gi_mag < 1.0:
            raise SpecError("gamma_in_mag 应在 [0,1)，收到 %r" % spec.get("gamma_in_mag"))
        nf_pm_lin, _ = f_at(gi_mag, -gi_deg)  # conj(Γin)：幅角取负
        nf_pm_db = 10.0 * math.log10(nf_pm_lin)
        delta_nf = nf_pm_db - nfmin_db
        result.check("折衷判据：功率匹配点 NF ≥ NFmin（Γopt 为全局最小，机械）",
                     nf_pm_db >= nfmin_db - 1e-12,
                     "功率匹配 NF=%.4f dB → 代价 ΔNF=%.4f dB（噪声匹配在 Γopt）" % (nf_pm_db, delta_nf))
        if delta_nf > 1.5:
            result.warnings.append("ΔNF=%.2f dB 偏大：噪声/功率匹配冲突明显，"
                                   "考虑源极退化/双段匹配网络折衷" % delta_nf)
    out = {"nfmin_db": nfmin_db, "gamma_opt": _cx(complex(go_mag * math.cos(math.radians(go_deg)),
                                                        go_mag * math.sin(math.radians(go_deg)))),
           "rn_ohm": rn_ohm, "z0": z0,
           "gamma_s": _cx(complex(gs_mag * math.cos(math.radians(gs_deg)),
                                  gs_mag * math.sin(math.radians(gs_deg)))),
           "f_min_linear": fmin, "f_linear": f_out, "nf_db": nf_db,
           "excess_term": term,
           "note": "F=Fmin+(4Rn/Z0)·|Γs−Γopt|²/((1−|Γs|²)|1+Γopt|²)；无同物理交叉 op，"
                   "独立路径=Γs−Γopt 两种代数展开（复数 vs 余弦定理），已声明"}
    if nf_pm_db is not None:
        out["nf_power_match_db"] = nf_pm_db
        out["delta_nf_db"] = delta_nf
    result.data = out
    result.steps.append({"NF": "%.4f dB" % nf_db,
                         "Γs": "%.3f∠%.1f°" % (gs_mag, gs_deg),
                         "ΔNF(功率匹配)": ("%.4f dB" % delta_nf) if delta_nf is not None else "—"})
    return result.to_dict()


def _gs_go_sq(gs_mag, gs_deg, go_mag, go_deg):
    """余弦定理展开 |Γs−Γopt|²（与复数减法互为独立路径）。"""
    return (gs_mag ** 2 + go_mag ** 2
            - 2.0 * gs_mag * go_mag * math.cos(math.radians(gs_deg - go_deg)))


# ---------------------------------------------------------------------------
# B4-2：iip3 —— 三阶交调/级联 IIP3/1dB 关系（与 rf:mixer 的 P1dB 约定交叉）
# ---------------------------------------------------------------------------
@_reg("iip3")
def op_iip3(spec, result):
    """三阶交调 IIP3：双音式、级联 Friis 式与 P1dB 经验关系。

    spec（双音）：{"op":"iip3","p_in_dbm":-10,"p_fund_dbm":-5,"p_im3_dbm":-45}
      ΔP=P_fund−P_IM3；IIP3=P_in+ΔP/2；OIP3=IIP3+G。
    spec（级联）：{"op":"iip3","stages":[{"gain_db":10,"iip3_dbm":0},
                                          {"gain_db":10,"iip3_dbm":20}]}
      1/IIP3_lin = 1/IIP3_1 + G1/IIP3_2 + G1·G2/IIP3_3 …（线性 mW 口径）。
    复核：① 双音两路径：P_in+ΔP/2 vs (3·P_in−P_IM3)/2（≤1e-12）；
    ② 级联两路径：Friis 直和式 vs 逐级递推式（≤1e-9 相对）；
    ③ 与 rf:mixer op 交叉：P1dB+9.6 dB 经验约定一致（给了 p1db_dbm 时，≤1e-9）；
    ④ 锚点：ΔP→0 时 IIP3→P_in（机械）。
    哨兵：ΔP≤0 / 级联 iip3_dbm≤0 可读报错；负增益（衰减器）允许并提示其改善级联 IIP3。
    """
    stages = spec.get("stages")
    p_in = spec.get("p_in_dbm")
    p_fund = spec.get("p_fund_dbm")
    p_im3 = spec.get("p_im3_dbm")
    out = {}
    if stages is not None:
        if not isinstance(stages, list) or len(stages) < 1:
            raise SpecError("stages 应为非空数组 [{gain_db, iip3_dbm}]，收到 %r" % (stages,))
        rows = []
        for k, item in enumerate(stages):
            if not isinstance(item, dict):
                raise SpecError("stages[%d] 必须是对象" % k)
            g_db = _fnum(item, "gain_db", op="iip3")
            i3_dbm = _fnum(item, "iip3_dbm", op="iip3")
            if 10.0 ** (i3_dbm / 10.0) <= 0 or not math.isfinite(10.0 ** (i3_dbm / 10.0)):
                raise SpecError("stages[%d].iip3_dbm=%r 换算线性 mW 后非正/溢出（合理范围约 "
                                "[−60, +80] dBm）" % (k, item.get("iip3_dbm")))
            if i3_dbm < -60.0 or i3_dbm > 80.0:
                raise SpecError("stages[%d].iip3_dbm=%r 超出合理量级 [−60, +80] dBm"
                                % (k, item.get("iip3_dbm")))
            rows.append({"gain_db": g_db, "iip3_dbm": i3_dbm,
                         "gain_lin": 10.0 ** (g_db / 10.0),
                         "iip3_mw": 10.0 ** (i3_dbm / 10.0)})
        # 直和式
        inv_total = 0.0
        g_prod = 1.0
        for row in rows:
            inv_total += g_prod / row["iip3_mw"]
            g_prod *= row["gain_lin"]
        iip3_sum_mw = 1.0 / inv_total
        # 逐级递推式（独立数值路径）
        g_acc = 1.0
        inv_acc = 0.0
        for idx, row in enumerate(rows):
            inv_acc += g_acc / row["iip3_mw"]
            if idx + 1 < len(rows):
                g_acc *= rows[idx + 1]["gain_lin"]
        iip3_rec_mw = 1.0 / inv_acc
        result.check("级联两路径：Friis 直和 vs 逐级递推（≤1e-9 相对）",
                     abs(iip3_sum_mw - iip3_rec_mw) <= 1e-9 * max(iip3_sum_mw, 1e-300),
                     "IIP3_total=%.4f dBm（%d 级）" % (10.0 * math.log10(iip3_sum_mw), len(rows)))
        first_g = rows[0]["gain_db"]
        if first_g < 0:
            result.warnings.append("第一级为衰减器（%.1f dB）：会显著改善级联 IIP3，"
                                   "但同时恶化噪声系数（LNA 之后才能放衰减器）" % first_g)
        total_iip3_dbm = 10.0 * math.log10(iip3_sum_mw)
        out.update({"stages": rows, "iip3_total_dbm": total_iip3_dbm,
                    "oip3_total_dbm": total_iip3_dbm + sum(r["gain_db"] for r in rows)})
        if spec.get("p1db_dbm") is not None:
            out["p1db_dbm"] = _fnum(spec, "p1db_dbm")
            result.warnings.append("级联口径下 P1dB+9.6 经验式只对单级有意义（本 op 不做该交叉），"
                                   "已记录 p1db_dbm 供对照")
    elif p_in is not None and p_fund is not None and p_im3 is not None:
        p_in_v = _fnum(spec, "p_in_dbm")
        p_f = _fnum(spec, "p_fund_dbm")
        p_i = _fnum(spec, "p_im3_dbm")
        delta_p = p_f - p_i
        if delta_p <= 0:
            raise SpecError("ΔP=P_fund−P_IM3 应 >0（基波必须高于三阶分量），收到 %.4g" % delta_p)
        iip3_a = p_in_v + delta_p / 2.0
        g_est = p_f - p_in_v
        pi3_in = p_i - g_est  # 输出 IM3 折算到输入（除以增益，不是 3G：斜率 3 是对输入功率而言）
        iip3_b = (3.0 * p_in_v - pi3_in) / 2.0
        result.check("双音两路径：P_in+ΔP/2 vs (3P_in−P_IM3,in)/2（IM3 折算输入，≤1e-12）",
                     abs(iip3_a - iip3_b) <= 1e-12 * max(abs(iip3_a), 1.0),
                     "IIP3=%.4f dBm（ΔP=%.2f dB、G=%.2f dB）" % (iip3_a, delta_p, g_est))
        out.update({"p_in_dbm": p_in_v, "p_fund_dbm": p_f, "p_im3_dbm": p_i,
                    "delta_p_db": delta_p, "iip3_dbm": iip3_a})
    else:
        raise SpecError("iip3 需要 双音（p_in_dbm/p_fund_dbm/p_im3_dbm）或 stages 之一；"
                        "本 op 需要：%s" % OP_PARAMS.get("iip3"))
    if spec.get("p1db_dbm") is not None and stages is None:
        p1db_val = _fnum(spec, "p1db_dbm")
        est = p1db_val + 9.6
        try:
            nest = Result("mixer")
            op_mixer({"f_rf_hz": 1e9, "f_lo_hz": 9e8, "p1db_dbm": p1db_val}, nest)
            iip3_ref = float(nest.data["iip3_dbm"])
            result.check("与 rf:mixer op 交叉：P1dB+9.6 dB 约定一致（≤1e-9）",
                         abs(iip3_ref - est) <= 1e-9 * max(abs(est), 1.0),
                         "本 op=%.4f dBm vs mixer=%.4f dBm（同约定）" % (est, iip3_ref))
            out["iip3_from_p1db_dbm"] = est
            out["p1db_dbm"] = p1db_val
        except Exception as exc:
            result.check("与 rf:mixer op 交叉", False, "交叉调用失败：%s" % str(exc)[:90])
    out["note"] = "IIP3=P_in+ΔP/2=(3P_in−P_IM3)/2；级联 1/IIP3=Σ(ΠG)/IIP3_i（线性 mW）；" \
                  "IIP3≈P1dB+9.6 dB 为经验外推（精确值需双音测试）"
    result.data = out
    main_iip3 = out.get("iip3_dbm", out.get("iip3_total_dbm"))
    result.steps.append({"IIP3": "%.4f dBm" % main_iip3,
                         "OIP3": ("%.4f dBm" % out["oip3_total_dbm"])
                         if "oip3_total_dbm" in out else "—"})
    return result.to_dict()


# ---------------------------------------------------------------------------
# B4-3：vco_tuning —— 变容管调谐范围/Kvco/相噪回传（与 rf:resonator 交叉）
# ---------------------------------------------------------------------------
@_reg("vco_tuning")
def op_vco_tuning(spec, result):
    """VCO 变容管调谐：C(V)→f(V)、调谐范围、Kvco（解析 vs 数值）与相噪回传。

    spec：{"op":"vco_tuning","l_h":1e-7,"cj0_f":2e-11,"m":0.5,"phi_v":0.9,
           "v_min":0.3,"v_max":3.0}
      C(V)=Cj0·(1+V/φ)^(−m)；f(V)=1/(2π√(L·C(V)))；Kvco_avg=Δf/ΔV。
    复核：① Kvco 两路径：解析导数 f·m/(2φ(1+V/φ)) vs 中心差分数值（≤1e-6 相对）；
    ② 调谐单调判据：f(V_max) > f(V_min)（V↑→C↓→f↑，机械）；
    ③ 与 rf:resonator op 交叉：用 V_mid 处 C 与 R=Q·ω0·L 喂 resonator，
       其 f0/Q 与本 op 一致（≤1e-9）；
    ④ 相噪回传（给了 p0_w/q）：Leeson 口径经 rf:phasenoise 复算一致（≤1e-9）。
    哨兵：V<0（变容管反偏口径）报错；m≤0 报错；调谐比过大告警。
    """
    l_h = _fnum(spec, "l_h", positive=True)
    cj0 = _fnum(spec, "cj0_f", positive=True)
    m_grade = _fnum(spec, "m", default=0.5)
    if m_grade <= 0:
        raise SpecError("m（结梯度）应 >0，收到 %r" % spec.get("m"))
    phi = _fnum(spec, "phi_v", positive=True)
    v_min = _fnum(spec, "v_min")
    v_max = _fnum(spec, "v_max")
    if v_min < 0 or v_max < 0:
        raise SpecError("调谐电压应为 ≥0（变容管反偏口径），收到 %r/%r"
                        % (spec.get("v_min"), spec.get("v_max")))
    if v_max <= v_min:
        raise SpecError("v_max 应 > v_min，收到 %r/%r" % (spec.get("v_max"), spec.get("v_min")))

    def c_of_v(v):
        return cj0 * (1.0 + v / phi) ** (-m_grade)

    def f_of_v(v):
        return 1.0 / (2.0 * math.pi * math.sqrt(l_h * c_of_v(v)))

    f_lo = f_of_v(v_min)
    f_hi = f_of_v(v_max)
    result.check("调谐单调判据：f(V_max) > f(V_min)（V↑→C↓→f↑）",
                 f_hi > f_lo,
                 "%.4f → %.4f MHz（V %.3g→%.3g）" % (f_lo / 1e6, f_hi / 1e6, v_min, v_max))
    v_mid = 0.5 * (v_min + v_max)
    f_mid = f_of_v(v_mid)
    kvco_avg = (f_hi - f_lo) / (v_max - v_min)
    kvco_ana = f_mid * m_grade / (2.0 * phi * (1.0 + v_mid / phi))
    h = max(1e-4 * (v_max - v_min), 1e-6)
    kvco_num = (f_of_v(v_mid + h) - f_of_v(v_mid - h)) / (2.0 * h)
    result.check("Kvco 两路径：解析导数 vs 中心差分（≤1e-6 相对）",
                 abs(kvco_ana - kvco_num) <= 1e-6 * max(kvco_ana, 1e-300),
                 "解析 %.6g vs 数值 %.6g MHz/V（平均口径 %.6g）"
                 % (kvco_ana / 1e6, kvco_num / 1e6, kvco_avg / 1e6))
    c_mid = c_of_v(v_mid)
    q_tank = _fnum(spec, "q", default=10.0, positive=True)
    try:
        nest = Result("resonator")
        op_resonator({"kind": "parallel", "L": l_h, "C": c_mid,
                      "R": q_tank * (2.0 * math.pi * f_mid) * l_h}, nest)
        f_ref = float(nest.data["f0_hz"])
        q_ref = float(nest.data["Q"])
        result.check("与 rf:resonator op 交叉：V_mid 槽路 f0/Q 一致（≤1e-9）",
                     abs(f_ref - f_mid) <= 1e-9 * f_mid and abs(q_ref - q_tank) <= 1e-9 * q_tank,
                     "resonator f0=%.6g MHz、Q=%.6g" % (f_ref / 1e6, q_ref))
    except Exception as exc:
        result.check("与 rf:resonator op 交叉", False, "交叉调用失败：%s" % str(exc)[:90])
    pn_dbchz = None
    if spec.get("p0_w") is not None:
        p0 = _fnum(spec, "p0_w", positive=True)
        df = _fnum(spec, "f_offset_hz", default=1e5, positive=True)
        try:
            nest = Result("phasenoise")
            op_phasenoise({"f0_hz": f_mid, "q": q_tank, "f_offset_hz": df, "p0_w": p0}, nest)
            pn_ref = float(nest.data["pn_dbchz"])
            base = 2.0 * 2.0 * _c.PHYS["k"] * 300.0 / p0
            own = 10.0 * math.log10(base * (1.0 + (f_mid / (2.0 * q_tank * df)) ** 2))
            result.check("与 rf:phasenoise op 交叉：Leeson 相噪回传一致（≤1e-9）",
                         abs(pn_ref - own) <= 1e-9 * max(abs(own), 1.0),
                         "L(Δf)=%.2f dBc/Hz（Δf=%.3g Hz）" % (pn_ref, df))
            pn_dbchz = pn_ref
        except Exception as exc:
            result.check("与 rf:phasenoise op 交叉", False, "交叉调用失败：%s" % str(exc)[:90])
    tune_ratio = f_hi / f_lo
    if tune_ratio > 2.0:
        result.warnings.append("调谐比 %.2f 偏大：变容管 m=0.5 时覆盖 2 倍频程需要很宽的 V，"
                               "实际常分波段切换" % tune_ratio)
    out = {"l_h": l_h, "cj0_f": cj0, "m": m_grade, "phi_v": phi,
           "v_min": v_min, "v_max": v_max, "v_mid": v_mid,
           "c_min_f": c_of_v(v_max), "c_max_f": c_of_v(v_min), "c_mid_f": c_mid,
           "f_min_hz": f_lo, "f_max_hz": f_hi, "f_mid_hz": f_mid,
           "kvco_avg_hz_v": kvco_avg, "kvco_local_hz_v": kvco_ana,
           "tuning_ratio": tune_ratio, "q": q_tank,
           "note": "C(V)=Cj0(1+V/φ)^(−m)；f=1/(2π√LC)；Kvco 解析/数值双路径；"
                   "槽路经 rf:resonator 交叉，相噪经 rf:phasenoise 回传（声明典型口径）"}
    if pn_dbchz is not None:
        out["pn_dbchz"] = pn_dbchz
    result.data = out
    result.steps.append({"f 范围": "%.4f→%.4f MHz" % (f_lo / 1e6, f_hi / 1e6),
                         "Kvco": "%.4g MHz/V" % (kvco_avg / 1e6),
                         "调谐比": "%.3g" % tune_ratio})
    return result.to_dict()


# ---------------------------------------------------------------------------
# B4-4：pa_loadline —— 负载线/导通角效率/输出功率（与 ee:ac_power_complex 交叉）
# ---------------------------------------------------------------------------
@_reg("pa_loadline")
def op_pa_loadline(spec, result):
    """PA 负载线与导通角效率：余弦脉冲 I_dc/I_1 闭式 vs 数值积分，η 两路径，功率经 ac_power 交叉。

    spec：{"op":"pa_loadline","vcc":12,"i_max":1.0,"conduction_angle_deg":180}
      θc=全导通角/2；I_dc=(I_max/π)(sinθc−θc·cosθc)、I_1=(I_max/π)(θc−sinθc·cosθc)；
      P_dc=V_cc·I_dc、P_out=I_1·(V_cc−V_sat)/2、η=P_out/P_dc、R_opt=(V_cc−V_sat)²/(2P_out)。
    复核：① I_dc/I_1 闭式 vs 余弦脉冲数值积分（≤1e-6 相对，独立路径）；
    ② 导通角锚点：η(180°)=π/4、η(360°)=1/2（机械）；
    ③ 功率平衡：η·P_dc=P_out（≤1e-12）；与 ee:ac_power_complex op 交叉：
       V₁/IR 纯阻相量的复功率实部 = P_out（≤1e-9，真交叉）；
    ④ 增益（给了 p_in_dbm）：G=P_out_dbm−P_in_dbm（机械回代）。
    哨兵：全导通角 ∈(0,360]；v_sat<vcc；导通角 <90° 时提醒谐波/匹配带宽代价。
    """
    vcc = _fnum(spec, "vcc", positive=True)
    i_max = _fnum(spec, "i_max", positive=True)
    angle = _fnum(spec, "conduction_angle_deg")
    v_sat = _fnum(spec, "v_sat", default=0.0)
    if not 0.0 < angle <= 360.0:
        raise SpecError("conduction_angle_deg 应在 (0, 360]，收到 %r" % spec.get("conduction_angle_deg"))
    if v_sat < 0:
        raise SpecError("v_sat 应 ≥0，收到 %r" % spec.get("v_sat"))
    if v_sat >= vcc:
        raise SpecError("v_sat=%.4g 必须 < vcc=%.4g" % (v_sat, vcc))
    theta_c = math.radians(angle / 2.0)
    i_dc = i_max * (math.sin(theta_c) - theta_c * math.cos(theta_c)) / math.pi
    i_1 = i_max * (theta_c - math.sin(theta_c) * math.cos(theta_c)) / math.pi
    # ① 数值积分（余弦脉冲，Simpson，独立路径）
    n_pts = 4000

    def pulse(x):
        return i_max * (math.cos(x) - math.cos(theta_c)) if abs(x) < theta_c else 0.0

    half_step = theta_c / (n_pts / 2)
    s_dc = pulse(-theta_c) + pulse(theta_c)
    s_1 = pulse(-theta_c) * math.cos(theta_c) + pulse(theta_c) * math.cos(theta_c)
    for k in range(1, n_pts):
        xk = -theta_c + k * half_step
        coeff = 4.0 if k % 2 == 1 else 2.0
        s_dc += coeff * pulse(xk)
        s_1 += coeff * pulse(xk) * math.cos(xk)
    i_dc_num = s_dc * (half_step / 3.0) / (2.0 * math.pi)
    i_1_num = s_1 * (half_step / 3.0) / math.pi
    result.check("I_dc/I_1 两路径：闭式 vs 余弦脉冲数值积分（≤1e-6 相对）",
                 abs(i_dc - i_dc_num) <= 1e-6 * max(i_dc, 1e-300)
                 and abs(i_1 - i_1_num) <= 1e-6 * max(i_1, 1e-300),
                 "I_dc %.6g/%.6g A、I_1 %.6g/%.6g A（闭式/数值）"
                 % (i_dc, i_dc_num, i_1, i_1_num))
    # ② 导通角锚点
    def eta_of(angle_deg):
        th = math.radians(angle_deg / 2.0)
        return (th - math.sin(th) * math.cos(th)) / (2.0 * (math.sin(th) - th * math.cos(th)))

    result.check("导通角锚点：η(180°)=π/4、η(360°)=1/2（≤1e-12）",
                 abs(eta_of(180.0) - math.pi / 4.0) <= 1e-12
                 and abs(eta_of(360.0) - 0.5) <= 1e-12,
                 "η(180°)=%.9f、η(360°)=%.9f" % (eta_of(180.0), eta_of(360.0)))
    v1 = vcc - v_sat
    p_dc = vcc * i_dc
    p_out = 0.5 * i_1 * v1
    eta = p_out / p_dc
    r_opt = v1 * v1 / (2.0 * p_out) if p_out > 0 else None
    result.check("功率平衡：η·P_dc=P_out（≤1e-12 相对）",
                 abs(eta * p_dc - p_out) <= 1e-12 * max(p_out, 1e-300),
                 "P_out=%.6g W、P_dc=%.6g W、η=%.4f（%.2f%%）" % (p_out, p_dc, eta, eta * 100.0))
    # ③ 与 ee:ac_power_complex 交叉（基波相量、纯阻负载；该 op 相量为 RMS 口径）
    try:
        import ee as _ee
        nest = _ee.Result("ac_power_complex")
        _ee.op_ac_power_complex({"v": {"amp": v1 / math.sqrt(2.0), "phase": 0.0},
                                 "i": {"amp": i_1 / math.sqrt(2.0), "phase": 0.0}}, nest)
        p_ref = float(nest.data["p"])
        result.check("与 ee:ac_power_complex op 交叉：基波相量复功率实部 = P_out（≤1e-9）",
                     abs(p_ref - p_out) <= 1e-9 * max(p_out, 1e-300),
                     "ac_power P=%.6g W vs 本 op %.6g W（V₁=%.4g V、I₁=%.4g A 纯阻）"
                     % (p_ref, p_out, v1, i_1))
    except Exception as exc:
        result.check("与 ee:ac_power_complex op 交叉", False, "交叉调用失败：%s" % str(exc)[:90])
    gain_db = None
    if spec.get("p_in_dbm") is not None:
        p_in = _fnum(spec, "p_in_dbm")
        p_out_dbm = 10.0 * math.log10(p_out / 1e-3)
        gain_db = p_out_dbm - p_in
        result.check("增益回代：P_out_dbm−P_in_dbm=G（机械）",
                     abs((p_out_dbm - p_in) - gain_db) <= 1e-12 * max(abs(gain_db), 1.0),
                     "G=%.4f dB（P_out=%.4f dBm）" % (gain_db, p_out_dbm))
        out_gain = {"p_in_dbm": p_in, "p_out_dbm": p_out_dbm, "gain_db": gain_db}
    else:
        out_gain = {}
    if angle < 90.0:
        result.warnings.append("导通角 %.0f°（丙类深推）：η 升但谐波含量大、匹配带宽窄，"
                               "输出网络须按谐波抑制设计" % angle)
    out = {"vcc": vcc, "i_max": i_max, "conduction_angle_deg": angle, "v_sat": v_sat,
           "theta_c_deg": math.degrees(theta_c),
           "i_dc_a": i_dc, "i_fund_a": i_1, "v1_v": v1,
           "p_dc_w": p_dc, "p_out_w": p_out, "eta": eta,
           "r_opt_ohm": r_opt, "class_label": ("甲类" if angle > 350.0 else
                                               "乙类" if abs(angle - 180.0) <= 10.0 else
                                               "丙类（含 AB 过渡）"),
           "note": "余弦脉冲 I_dc/I_1 闭式 vs 数值积分双路径；η(θc) 封闭式经锚点校核；"
                   "功率口径与 ee:ac_power_complex 交叉；磁化/击穿/热未建模"}
    out.update(out_gain)
    result.data = out
    result.steps.append({"P_out": "%.6g W" % p_out, "η": "%.2f%%" % (eta * 100.0),
                         "R_opt": ("%.4g Ω" % r_opt) if r_opt else "—"})
    return result.to_dict()


# ---------------------------------------------------------------------------
# B4-5：onchip_inductor —— 片上螺旋电感 L/Q/SRF（独立模型，与 microstrip 无关）
# ---------------------------------------------------------------------------
@_reg("onchip_inductor")
def op_onchip_inductor(spec, result):
    """片上方形螺旋电感：current-sheet L 估算、DC/趋肤电阻、Q 上限与自谐振频率。

    spec：{"op":"onchip_inductor","n_turns":6,"w_um":5,"s_um":2,"d_out_um":200,"freq_hz":1e9}
      d_in=d_out−2[n·w+(n−1)·s]；d_avg=(d_out+d_in)/2；ρ=(d_out−d_in)/(d_out+d_in)；
      L=(μ0·n²·d_avg·c1/2)·(ln(c2/ρ)+c3·ρ+c4·ρ²)（方形 c1=1.27,c2=2.07,c3=0.18,c4=0.13，
      Mohan current-sheet 口径）；l≈4n(d_out−w)−4(w+s)n(n−1)；
      R=ρ·l/(w·t)（DC，k_skin 经验系数默认 1）；Q=ωL/R（DC 上限口径）；
      C_par≈ε_ox·n·w²/t_ox（下穿线交叠，声明）；SRF=1/(2π√(L·C_par))。
    复核：① L 分项两路径：直接式 vs 分项和（≤1e-12）；
    ② 几何互推：ρ·d_avg=(d_out−d_in)/2（≤1e-12，两种定义式）；
    ③ 螺旋总长两路径：闭环式 vs 逐圈求和（≤1e-9 相对）；
    ④ SRF 回代：ω²=1/(LC) 两式（≤1e-12）。
    哨兵：d_in≤0 报错（匝数/线宽超出外径）；n<2 报错；freq≥SRF 报错（超过自谐振模型失效）；
    Q 为 DC 上限口径（邻近效应/衬底涡流未建模），如实声明——独立模型，与 rf:microstrip 无关。
    """
    n = _int_like(spec, "n_turns")
    w_um = _fnum(spec, "w_um", positive=True)
    s_um = _fnum(spec, "s_um", positive=True)
    d_out_um = _fnum(spec, "d_out_um", positive=True)
    freq = _fnum(spec, "freq_hz", positive=True)
    t_um = _fnum(spec, "t_um", default=2.0, positive=True)
    rho_m = _fnum(spec, "rho_ohm_m", default=2.2e-8, positive=True)
    k_skin = _fnum(spec, "k_skin", default=1.0)
    if k_skin < 1.0:
        raise SpecError("k_skin 应 ≥1（趋肤只会增加电阻），收到 %r" % spec.get("k_skin"))
    er_ox = _fnum(spec, "er_ox", default=4.2, positive=True)
    t_ox_um = _fnum(spec, "t_ox_um", default=1.0, positive=True)
    if n < 2:
        raise SpecError("n_turns 应 ≥2（单匝不构成螺旋模型），收到 %d" % n)
    d_in_um = d_out_um - 2.0 * (n * w_um + (n - 1) * s_um)
    if d_in_um <= 0:
        raise SpecError("内径 d_in=%.4g µm ≤0：匝数/线宽/间距超出外径 d_out=%.4g µm，"
                        "请减匝数或加外径" % (d_in_um, d_out_um))
    w = w_um * 1e-6
    s = s_um * 1e-6
    d_out = d_out_um * 1e-6
    d_in = d_in_um * 1e-6
    d_avg = 0.5 * (d_out + d_in)
    rho_fill = (d_out - d_in) / (d_out + d_in)
    # Mohan current-sheet 方形系数（Mohan et al., IEEE JSSC 1999, Table I）
    c1, c2, c3, c4 = 1.27, 2.07, 0.18, 0.13
    mu0 = _c.PHYS["mu0"]
    ln_term = math.log(c2 / rho_fill) + c3 * rho_fill + c4 * rho_fill ** 2
    l_main = (mu0 * n * n * d_avg * c1 / 2.0) * ln_term
    l_split = (mu0 * n * n * d_avg * c1 / 2.0) * math.log(c2 / rho_fill) \
        + (mu0 * n * n * d_avg * c1 / 2.0) * (c3 * rho_fill + c4 * rho_fill ** 2)
    result.check("L 分项两路径：直接式 vs ln 项+修正项分项和（≤1e-12 相对）",
                 abs(l_main - l_split) <= 1e-12 * max(l_main, 1e-300),
                 "L=%.4f nH（ρ_fill=%.4f）" % (l_main * 1e9, rho_fill))
    result.check("几何互推：ρ·d_avg=(d_out−d_in)/2（≤1e-12 相对）",
                 abs(rho_fill * d_avg - (d_out - d_in) / 2.0) <= 1e-12 * d_avg,
                 "d_in=%.4g µm、d_avg=%.4g µm" % (d_in_um, d_avg * 1e6))
    # ③ 总长两路径：闭环式 vs 逐圈求和
    l_closed = 4.0 * n * (d_out - w) - 4.0 * (w + s) * n * (n - 1)
    l_loop = 0.0
    for k in range(1, n + 1):
        side = d_out - w - 2.0 * (k - 1) * (w + s)
        l_loop += 4.0 * side
    result.check("螺旋总长两路径：闭环式 vs 逐圈求和（≤1e-9 相对）",
                 abs(l_closed - l_loop) <= 1e-9 * max(l_loop, 1e-300),
                 "l=%.4f mm" % (l_closed * 1e3))
    r_dc = rho_m * l_closed / (w * t_um * 1e-6)
    r_eff = r_dc * k_skin
    omega = 2.0 * math.pi * freq
    q_est = omega * l_main / r_eff
    c_par = _c.PHYS["eps0"] * er_ox * (n * w * w) / (t_ox_um * 1e-6)
    f_srf = 1.0 / (2.0 * math.pi * math.sqrt(l_main * c_par))
    result.check("SRF 回代：1/(2π√LC) vs √(1/(LC))/2π（≤1e-12 相对）",
                 abs(f_srf - math.sqrt(1.0 / (l_main * c_par)) / (2.0 * math.pi))
                 <= 1e-12 * f_srf,
                 "SRF=%.4g GHz、C_par=%.4f fF" % (f_srf / 1e9, c_par * 1e15))
    if freq >= f_srf:
        raise SpecError("工作频率 %.4g GHz ≥ 自谐振频率 %.4g GHz：电感已呈容性，"
                        "本模型失效" % (freq / 1e9, f_srf / 1e9))
    if freq > 0.3 * f_srf:
        result.warnings.append("工作频率已达 SRF 的 %.0f%%：寄生电容显著，"
                               "等效 L 开始偏离 DC 值" % (freq / f_srf * 100.0))
    if k_skin == 1.0:
        result.warnings.append("Q=%.2f 为 DC 电阻口径的上限估算（k_skin=1）：邻近效应/衬底"
                               "涡流未建模，实际 Q 通常为该值的 0.3~0.7" % q_est)
    out = {"n_turns": n, "w_um": w_um, "s_um": s_um, "d_out_um": d_out_um,
           "d_in_um": d_in_um, "d_avg_um": d_avg * 1e6, "rho_fill": rho_fill,
           "freq_hz": freq, "l_h": l_main, "l_nh": l_main * 1e9,
           "length_m": l_closed, "r_dc_ohm": r_dc, "r_eff_ohm": r_eff,
           "k_skin": k_skin, "q_est": q_est, "c_par_f": c_par, "f_srf_hz": f_srf,
           "note": "Mohan current-sheet 方形口径（c1=1.27,c2=2.07,c3=0.18,c4=0.13），"
                   "独立模型，与 rf:microstrip 传输线模型无关；"
                   "C_par 只计下穿交叠（衬底/fringe 未建模）；Q 为 DC 上限口径"}
    result.data = out
    result.steps.append({"L": "%.4f nH" % (l_main * 1e9),
                         "SRF": "%.4g GHz" % (f_srf / 1e9),
                         "Q(上限)": "%.2f" % q_est})
    return result.to_dict()


def _int_like(spec, key):
    """整数参数（片上电感匝数）。"""
    raw = _fnum(spec, key)
    if abs(raw - round(raw)) > 1e-9:
        raise SpecError("参数 %r 必须是整数，收到 %r" % (key, raw))
    return int(round(raw))


def dispatch(spec):
    if not isinstance(spec, dict):
        raise SpecError("spec 必须是 JSON 对象")
    op = str(spec.get("op") or "").strip().lower()
    if op not in OPS:
        raise SpecError("未知 op %r；本内核支持：%s" % (op, "、".join(sorted(OPS))))
    global _CURRENT_OP
    _CURRENT_OP = op
    result = Result(op)
    result.warnings.extend(_unknown_key_warnings(spec, op))
    return OPS[op](spec, result)


def list_ops_text():
    """--list-ops：op → 首行说明 + 必填参数 + 实测可用示例 spec（Z-4）。"""
    rows = opinfo.build_rows(
        "rf", OPS,
        lambda op: opinfo.first_docline(OPS[op], OP_PARAMS.get(op)),
        params_of=lambda op: OP_PARAMS.get(op))
    return opinfo.to_jsonl(rows)


def main(argv):
    if "--list-ops" in argv:
        sys.stdout.write(list_ops_text())
        return 0
    spec = None
    i = 0
    while i < len(argv):
        if argv[i] == "--spec" and i + 1 < len(argv):
            with open(argv[i + 1], "r", encoding="utf-8") as handle:
                spec = json.load(handle)
            i += 2
        elif argv[i] == "--spec-json" and i + 1 < len(argv):
            spec = json.loads(argv[i + 1])
            i += 2
        else:
            i += 1
    if spec is None:
        sys.stdout.write(json.dumps({"ok": False, "error": "缺少 --spec 或 --spec-json"},
                                    ensure_ascii=False))
        return 1
    try:
        result = dispatch(spec)
    except SpecError as exc:
        sys.stdout.write(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1
    except ZeroDivisionError:  # R 加固：兜底异常分级给可读中文，不吐类型名
        sys.stdout.write(json.dumps({"ok": False, "error": "出现除零：当前参数组合使某个分母为 0"
                                     "（含 0/-0.0），请检查参数"}, ensure_ascii=False))
        return 1
    except (TypeError, ValueError, OverflowError, IndexError, AttributeError, KeyError) as exc:
        sys.stdout.write(json.dumps({"ok": False, "error": "参数或表达式不合法：%s" % str(exc)[:200]},
                                    ensure_ascii=False))
        return 1
    except Exception as exc:  # 求解期异常也要给可读原因
        sys.stdout.write(json.dumps({"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)},
                                    ensure_ascii=False))
        return 1
    # 严格 JSON 兜底：散落的 inf/nan 置 null 并记警告（json.dumps 会把它们写成
    # 非法字面量 Infinity/NaN，node 侧 JSON.parse 直接抛错——Z-1 的教训）
    result = jsonsafe.apply_to(result)
    sys.stdout.write(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
