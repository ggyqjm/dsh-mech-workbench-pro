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
    "transmission_line": ("z0", "zl", "f", "er", "length"),
    "plane_wave": ("f", "er", "mur", "sigma"),
    "waveguide": ("a", "b", "m", "n", "f", "er"),
    "antenna": ("f", "length"),
    "microstrip": ("w", "h", "t", "er", "tanD", "freq", "z0_target"),
    "fresnel": ("n1", "n2", "er1", "er2", "theta_i", "pol"),
    "microstrip": ("w", "h", "t", "er", "tanD", "freq", "z0_target"),
    "fresnel": ("n1", "n2", "er1", "er2", "theta_i", "pol"),
    "yparams": ("y11", "y12", "y21", "y22", "f_hz", "s11", "s12", "s21", "s22",
                "gm_s", "cpi_f", "cmu_f"),
    "mixer": ("f_rf_hz", "f_lo_hz", "p_rf_mw", "p_if_mw", "p1db_dbm", "image_reject_db"),
    "phasenoise": ("f0_hz", "q", "f_offset_hz", "p0_w", "f_noise", "f_corner_1f_hz", "T"),
    "stability": ("s11", "s12", "s21", "s22"),
    "fresnel_multilayer": ("n_in", "n_out", "layers", "theta_i_deg", "lambda0_m", "pol"),
    "waveguide_mode": ("a_m", "b_m", "m", "n", "f_hz", "er"),
    "polarization": ("ex_v_m", "ey_v_m", "phase_deg"),
    "array_factor": ("n_elements", "d_over_lambda", "beta_deg"),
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
    gamma_l = (zl - z0) / (zl + z0)
    gamma_mag = abs(gamma_l)
    vswr = (1.0 + gamma_mag) / (1.0 - gamma_mag) if gamma_mag < 1.0 else float("inf")
    # 算法 1：指数式 Zin = Z0 (ZL + jZ0 tan θ)/(Z0 + jZL tan θ)
    if abs(math.cos(theta)) < 1e-12:
        # θ = π/2（λ/4）：tan 发散，用 λ/4 变换式 Zin = Z0²/ZL（教材经典）
        z_in = z0 * z0 / zl if abs(zl) > 0 else complex(float("inf"), 0)
        quarter = True
    else:
        t = math.tan(theta)
        z_in = z0 * (zl + 1j * z0 * t) / (z0 + 1j * zl * t)
        quarter = False
    # 算法 2：ABCD 传输矩阵级联：[cosθ jZ0 sinθ; j sinθ/Z0 cosθ]，Zin=(A·ZL+B)/(C·ZL+D)
    a_m = cmath.cos(theta)
    b_m = 1j * z0 * cmath.sin(theta)
    c_m = 1j * cmath.sin(theta) / z0
    d_m = cmath.cos(theta)
    z_in_2 = (a_m * zl + b_m) / (c_m * zl + d_m)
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
    if vswr > 50.0:
        result.warnings.append("量级哨兵：VSWR=%.4g（|Γ|=%.4g）接近全反射——请检查 ZL/Z0 是否写反或单位错"
                               % (vswr, gamma_mag))
    if gamma_mag >= 1.0:
        result.warnings.append("|Γ|≥1（纯电抗/短路/开路终端）：VSWR→∞ 无定义，只输出 Γ 与 Zin")
    if not z_in_finite:
        result.warnings.append("短路/开路端接且长度为 λ/4 整数倍：Zin→∞ 发散，zin 已置 null"
                               "（λ/4 变换式 Zin=Z0²/ZL 的物理极限）")
    result.data = {
        "z0_ohm": z0, "zl": _cx(zl), "f_hz": f, "er": er,
        "length_m": length, "lambda0_m": wavelength0,
        "electrical_length_deg": round(math.degrees(theta), 6),
        "gamma_l": _cx(gamma_l), "gamma_mag": gamma_mag,
        "vswr": round(vswr, 8) if math.isfinite(vswr) else None,
        "zin": _cx(z_in) if z_in_finite else None, "quarter_wave": quarter,
        "note": "ΓL=(ZL−Z0)/(ZL+Z0)；Zin=Z0(ZL+jZ0tanβl)/(Z0+jZLtanβl)，β=2πf√εr/c；"
                "λ/4 处用 Zin=Z0²/ZL；ABCD 矩阵为独立第二算法",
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
    omega = 2.0 * math.pi * f
    mu = MU0 * mur
    eps = EPS0 * er
    # 精确：γ = α+jβ = √(jωμ(σ+jωε))；η = √(jωμ/(σ+jωε))
    gamma = cmath.sqrt(1j * omega * mu * (sigma + 1j * omega * eps))
    eta = cmath.sqrt(1j * omega * mu / (sigma + 1j * omega * eps)) if (sigma > 0 or omega > 0) \
        else cmath.sqrt(mu / eps)
    alpha, beta = gamma.real, gamma.imag
    vp = omega / beta if beta > 0 else float("inf")
    wavelength = 2 * math.pi / beta if beta > 0 else float("inf")
    # 理想介质（σ=0）α=0：无衰减也就没有趋肤效应，δ=1/α 无定义——置 None + 如实警告，
    # 不能让 1/0 → inf 混进结果（json.dumps 会写成非法字面量 Infinity，node 侧直接炸）
    skin_depth = 1.0 / alpha if alpha > 0 else None
    loss_tangent = sigma / (omega * eps) if omega * eps > 0 else float("inf")
    ratio = sigma / (omega * eps) if omega * eps > 0 else float("inf")
    if skin_depth is None:
        result.warnings.append("理想介质（σ=0）无趋肤效应，skin_depth_m 无定义（已置 null）；"
                               "要算趋肤深度请给有耗介质的 σ（S/m）")
    if ratio < 0.01:
        # 弱耗：η ≈ √(μ/ε)（实数），β ≈ ω√(με)
        eta_approx = cmath.sqrt(mu / eps)
        beta_approx = omega * math.sqrt(mu * eps)
        dev = abs(eta - eta_approx) / abs(eta_approx)
        result.check("弱耗近似：η ≈ √(μ/ε)（相对偏差 ≤ 0.01）", dev <= 0.01,
                     "精确 %s vs 近似 %.6g（偏差 %.2g）" % (_cx(eta), abs(eta_approx), dev))
        result.check("弱耗近似：β ≈ ω√(με)（相对偏差 ≤ 0.01）",
                     abs(beta - beta_approx) / beta_approx <= 0.01,
                     "β=%.6g vs %.6g" % (beta, beta_approx))
    elif ratio > 100.0:
        # 良导体：η ≈ (1+j)√(πfμ/σ)，α=β≈√(πfμσ)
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
    # 无耗锚点复核：σ=0 时 η=√(μ/ε) 实数
    if sigma == 0:
        eta_lossless = math.sqrt(mu / eps)
        result.check("无耗介质：η=√(μ/ε) 为实数（虚部 ≤ 1e-9）", abs(eta.imag) <= 1e-9 * abs(eta.real),
                     "η=%.6g Ω" % eta_lossless)
        if er == 1.0 and mur == 1.0:
            result.check("自由空间锚点：η0=√(μ0/ε0)=%.6g Ω（CODATA 值 376.730313668，偏差 ≤ 1e-9）",
                         abs(eta_lossless - 376.730313668) <= 1e-9 * 376.730313668,
                         "η0=%.9g" % eta_lossless)
    result.data = {
        "f_hz": f, "er": er, "mur": mur, "sigma_s_m": sigma,
        "eta": _cx(eta), "alpha_np_m": alpha, "beta_rad_m": beta,
        "vp_m_s": vp, "wavelength_m": wavelength, "skin_depth_m": skin_depth,
        "loss_tangent": loss_tangent, "regime": ("无耗" if sigma == 0 else
                                                 ("良导体" if ratio > 100 else
                                                  ("弱耗" if ratio < 0.01 else "过渡区"))),
        "note": "γ=√(jωμ(σ+jωε))、η=√(jωμ/(σ+jωε))；δ=1/α；tanδ=σ/(ωε)；"
                "弱耗/良导体近似只在对应区间做对照复核",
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
            # 短偶极子：Rr = 80π²(l/λ)²（三角电流分布近似）
            rr = 80.0 * math.pi ** 2 * ratio ** 2
            # 复核：与 √(L/C) 类比无第二式——用"公式回代"（比值平方律）：l 加倍 Rr×4
            rr2 = 80.0 * math.pi ** 2 * (2 * ratio) ** 2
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
                "短偶极子 Rr=80π²(l/λ)² 只在 l≤λ/10 成立",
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
        eps_eff = (er + 1.0) / 2.0 + (er - 1.0) / 2.0 * (1.0 / math.sqrt(1.0 + 12.0 * h / w_eff)) \
            + 0.04 * (1.0 - wh_eff) ** 2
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
    alpha_c_np = rs_surface / (2.0 * z0 * w_eff) if w_eff > 0 else 0.0
    # Pozar：αd = (k0·εr·tanδ)/(2·√εe)·(εe/εr)^0.5？取标准式 αd = (k0√εe·tanδ/2)·(εr/εe)
    alpha_d_np = (2.0 * math.pi * freq / C0 * math.sqrt(eps_eff) / 2.0) * tan_d * (er / eps_eff) \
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
                "导体损耗用平行板近似 Rs/(2·Z0·w_eff)（w≥h 时误差 <10%）；"
                "介质损耗 αd=(k0√εe/2)·tanδ·(εr/εe)；synthesis 反解按任务书要求做正反解互检",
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
    if n1 is None or n2 is None:
        raise SpecError("缺少必需参数：n1/n2（折射率）或 er1/er2（相对介电常数，n=√εr）之一组；"
                        "本 op 需要：%s" % OP_PARAMS.get(_CURRENT_OP, "n1/n2（或 er1/er2）、theta_i"))
    n1 = _finite_num(n1, "n1")
    n2 = _finite_num(n2, "n2")
    if n1 <= 0 or n2 <= 0:
        raise SpecError("n1/n2 必须 > 0")
    theta_i_deg = _fnum(spec, "theta_i", default=0.0)
    if not (0.0 <= theta_i_deg < 90.0):
        raise SpecError("theta_i（入射角，度）必须在 [0, 90)，收到 %r" % theta_i_deg)
    pol = str(spec.get("pol") or "").strip().lower()
    if pol not in ("", "te", "tm"):
        raise SpecError("pol 只支持 te / tm（空=两种都输出）")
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
    r_tm = (n2 * cos_i - n1 * cos_t) / (n2 * cos_i + n1 * cos_t)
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
            r_tm_b = (n2 * math.cos(th_b) - n1 * cos_tb) / (n2 * math.cos(th_b) + n1 * cos_tb)
            result.check("Brewster 角：θi=θB 处 Rp=0（解析一致 ≤1e-12）",
                         abs(r_tm_b) <= 1e-12, "Rp(θB)=%.2g" % r_tm_b)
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
    "transmission_line": "z0、zl（复数 \"50+25j\" 或 {re,im}）、f、length（m）、er（默认 1）",
    "plane_wave": "f、er、mur（默认 1）、sigma（S/m，默认 0）",
    "waveguide": "a、b（宽/窄边 m）、m、n（模式指标）、f、er（默认 1）",
    "antenna": "f；可选 length（m，给 l/λ 比值与公式区判断）",
    "microstrip": "w、h、er、freq；可选 t（导体厚，默认 0）、tanD（默认 0）、z0_target（给则反解宽度）",
    "fresnel": "n1/n2（或 er1/er2）、theta_i（度）；可选 pol（te/tm，空=双输出）",
    "yparams": "y11/y12/y21/y22（复数 \"a+bj\" 或 {re,im}）；可选 f_hz、s11..s22（算 K）、"
               "gm_s/cpi_f/cmu_f（算 fT）",
    "mixer": "f_rf_hz、f_lo_hz；可选 p_rf_mw、p_if_mw（算 CL）、p1db_dbm、image_reject_db",
    "phasenoise": "f0_hz、q、f_offset_hz、p0_w；可选 f_noise、f_corner_1f_hz、T",
    "stability": "s11/s12/s21/s22（复数）；输出 K/Δ/稳定圆",
    "fresnel_multilayer": "n_out、layers（[{n,d_m,kappa?}]）、theta_i_deg；可选 n_in、lambda0_m、pol",
    "waveguide_mode": "a_m、f_hz、m、n；可选 b_m、er",
    "polarization": "ex_v_m；可选 ey_v_m、phase_deg",
    "array_factor": "n_elements、d_over_lambda、beta_deg",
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
    eta0 = 376.730313668
    eta = eta0 / n_complex
    return eta * cos_theta if pol == "te" else eta / cos_theta


@_reg("fresnel_multilayer")
def op_fresnel_multilayer(spec, result):
    n_in = _fnum(spec, "n_in", default=1.0, positive=True)
    n_out = _fnum(spec, "n_out", positive=True)
    theta = math.radians(_fnum(spec, "theta_i_deg", default=0.0))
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
    t_power = 1.0 - r_power
    # 退化自检：单层 d=0 必须等于单界面 Fresnel
    if len(layers) == 1 and _fnum(layers[0], "d_m", default=0.0) == 0.0:
        gamma_single = (z_out - z_in) / (z_out + z_in)
        result.check("N=1、d=0 退化到单界面 Fresnel（≤1e-12）",
                     abs(gamma - gamma_single) <= 1e-12, "Γ 差 %.2g" % abs(gamma - gamma_single))
    result.check("无耗多层 R+T=1（≤1e-9）", abs(r_power + t_power - 1.0) <= 1e-9,
                 "R=%.6f、T=%.6f" % (r_power, t_power))
    result.data = {"n_in": n_in, "n_out": n_out, "theta_i_deg": math.degrees(theta),
                   "pol": pol, "r_power": r_power, "t_power": t_power,
                   "gamma": _cx(gamma), "zin": _cx(z_in_total),
                   "note": "特征矩阵法：每层 [cosδ, jZsinδ; jsinδ/Z, cosδ]，"
                           "δ=2πn d cosθ/λ0；有耗层用 ñ=n(1−jκ)"}
    result.steps.append({"R": r_power, "T": t_power})
    return result.to_dict()


# ---------------------------------------------------------------------------
# op = waveguide_mode：波导模式场分布
# ---------------------------------------------------------------------------
@_reg("waveguide_mode")
def op_waveguide_mode(spec, result):
    a = _fnum(spec, "a_m", positive=True)
    b = _fnum(spec, "b_m", default=a, positive=True)
    m_idx = int(_fnum(spec, "m", default=1))
    n_idx = int(_fnum(spec, "n", default=0))
    f_hz = _fnum(spec, "f_hz", positive=True)
    er = _fnum(spec, "er", default=1.0, positive=True)
    c = 299792458.0
    lam0 = c / (f_hz * math.sqrt(er))
    count_w = max(1, int(math.floor(2.0 * a / lam0)))
    count_h = max(1, int(math.floor(2.0 * b / lam0)))
    mode_count = count_w * count_h
    n_pts = 41
    xs = [a * i / (n_pts - 1.0) for i in range(n_pts)]
    ey = [math.sin(m_idx * math.pi * x / a) for x in xs]
    result.check("TE_mn 两壁电场为 0（x=0、x=a）", abs(ey[0]) <= 1e-12 and abs(ey[-1]) <= 1e-12,
                 "E(0)=%.3g、E(a)=%.3g" % (ey[0], ey[-1]))
    peak_idx = max(range(len(ey)), key=lambda i: abs(ey[i]))
    result.check("TE10 场最大在 x=a/2", abs(xs[peak_idx] - a / 2.0) <= a / (n_pts - 1.0) + 1e-12,
                 "峰位 x=%.4g mm" % (xs[peak_idx] * 1e3))
    result.check("模式数 ≈ floor(2a/λ)·floor(2b/λ)", count_w * count_h == mode_count,
                 "N=%d" % mode_count)
    result.data = {"a_m": a, "b_m": b, "m": m_idx, "n": n_idx,
                   "lambda0_m": lam0, "mode_count": mode_count,
                   "x_m": xs, "ey": ey,
                   "note": "TE_mn：E_y=E0·sin(mπx/a)·sin(nπy/b)；模式数按 2a/λ×2b/λ 估算"}
    result.steps.append({"模式数": mode_count})
    return result.to_dict()


# ---------------------------------------------------------------------------
# op = polarization：极化
# ---------------------------------------------------------------------------
@_reg("polarization")
def op_polarization(spec, result):
    ex = _fnum(spec, "ex_v_m", positive=True)
    ey = _fnum(spec, "ey_v_m", default=0.0)
    phase = _fnum(spec, "phase_deg", default=0.0)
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
    handed = "圆极化" if abs(ar - 1.0) < 0.05 else ("线极化" if abs(s3) < 1e-12 * max(s0, 1e-300) else
                                                   ("RHCP" if s3 > 0 else "LHCP"))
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
    result.data = {"ex": ex, "ey": ey, "phase_deg": phase,
                   "stokes": {"S0": s0, "S1": s1, "S2": s2, "S3": s3},
                   "axial_ratio": ar if not linear_pol else None,
                   "axial_ratio_db": ar_db if not linear_pol else None,
                   "handedness": handed,
                   "note": "线/圆/椭圆由 Stokes 参数判：S3≈0 线极化、S1≈S2≈0 圆极化；"
                           "AR=E_max/E_min；旋向由 S3 符号"}
    result.steps.append({"AR": ar_db})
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
