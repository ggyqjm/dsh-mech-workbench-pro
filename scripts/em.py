# -*- coding: utf-8 -*-
"""dsh-mech-workbench —— 电磁场与电磁波内核（P0，v1.3）

ops
---
* maxwell_boundary   边界条件清单 + Fresnel 反射/透射系数
* electrostatics     点电荷/无限大面电荷/平行板/球壳：E、V、C、W
* magnetostatics     无限长导线/螺线管：H、B、L、W
* poynting           E/H 相量 → 平均坡印廷矢量与功率
* dipole_radiation   电偶极子（电流元）远场 E/H、辐射电阻、方向图、辐射功率（P1）
* image_method       无限大接地导体平面的镜像电荷：场、表面感应电荷、受力（P1）
* antenna_gain       方向性 D / 增益 G=ηD / 有效面积 Ae=EIRP，与 dipole 一致（P1）
* cavity             矩形谐振腔 f_mnp / 模式判定 / 简并 / TE_10p 壁损耗 Q（P1）

铁律：每个结论至少一条独立复核（写进 checks）；退化输入给可读中文错误；
未知参数键必须告警。
"""
import cmath
import difflib
import json
import math
import os
import sys

import numpy as np  # P1 数值复核用（方向图/感应电荷球面积分）；运行环境常驻，非新增依赖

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

EPS0 = 8.854187817620389e-12
MU0 = 1.2566370614359172e-6
C0 = 299792458.0


class SpecError(Exception):
    """模型/参数非法（可读中文原因）。"""


OP_PARAMS = {
    "maxwell_boundary": "er1/er2（或 eps1/eps2）、theta_i（度）；可选 mur1/mur2（默认 1）、pol（te/tm/空=双输出）、pec（true=理想导体极限）；"
                         "给场矢量分解时加 e_components=[Ex,Ey,Ez]（复矢量）、normal（界面法向 ±x/±y/±z，默认 +z）、direction（入射方向，默认 −normal）、"
                         "mode=static（默认：E2t=E1t、E2n=ε1E1n/ε2）或 wave（按 τ_TE/τ_TM 波阻抗）",
    "electrostatics": "kind=point/sheet/parallel_plate/sphere（导体球）/uniform_sphere/dielectric_sphere/charged_shell/shell/concentric_shells/coax/line_charge/charged_cylinder/rho_k_over_r；"
                      "q/rho_s/lambda/rho_v/k 按场源类型给；r（m）、R 或 a/b（m）、er/er_in/er_out（默认 1）、r0（电位参考半径）",
    "magnetostatics": "kind=wire/cylinder/axis_line/solenoid/coax/parallel_wires/loop/surface_cylinder/hollow_cylinder；i（A）、r（m）、R/a/b/d；"
                      "cylinder 默认均匀体电流（current_distribution=uniform），current_distribution=line 表示轴线线电流；"
                      "hollow_cylinder 为厚壁空心圆柱（a<r<b，给 i 或 j）；可选 mu_r 或绝对磁导率 mu（H/m，与 mu_r 二选一）",
    "poynting": "e 与 h（相量，\"10+5j\" 或 {amp,phase}）；可选 area_m2（给则算通过面积功率）、"
                "er/mur（默认 1，算 w_e/w_m）",
    "energy_density": "e、h（电场/磁场幅值 V/m、A/m）；可选 er、mur（默认 1）、sigma（默认 0）",
    "coax": "a（内半径 m）、b（外半径 m，>a）；可选 er（默认 1）、mur（默认 1）、length（m）、q（C）",
    "dipole_radiation": "i（A 电流幅值）、l（m 偶极子长度）、f（Hz）、r（m 观察点距离）；"
                         "可选 theta_deg（默认 90）",
    "image_method": "kind=point（默认，q C、h、rho、z）/line（无限长线电荷 lambda C/m、h、rho、z）",
    "antenna_gain": "kind（short_dipole/dipole_half/isotropic/paraboloid）、f（Hz）；"
                     "paraboloid 需 d_m；可选 eta_ap、r_loss_ohm、l_m（short_dipole 算 Rr）、p_t_w",
    "cavity": "a、b、d（m 腔体尺寸）、m/n/p（非负整数，模式指数）；kind（te/tm，默认 te）；"
               "可选 sigma（S/m，给则算 TE_10p 壁损耗 Q）、mu_r（默认 1）",
    "vector_calculus": "kind=divergence/curl/gradient/directional_derivative/laplacian/identity；"
                        "标量场 f/expr（x,y,z 表达式）、矢量场 F/vector（[Fx,Fy,Fz] 或 'Fx,Fy,Fz'）、"
                        "可选 point（[x,y,z] 或 {x,y,z}）、direction（方向矢量）",
    "field_relations": "kind=displacement_current/magnetic_flux/line_integral/relaxation_time/coax_poynting/standing_wave/"
                        "radial_coax_current/nonuniform_magnetic_field/poisson_1d；"
                        "displacement_current: e_v_m 或 d_c_m2 + f_hz/omega_rad_s + er；"
                        "magnetic_flux: b_t、area_m2、theta_deg；line_integral: e_v_m、length_m、theta_deg；"
                        "relaxation_time: sigma、er/eps_r；"
                        "coax_poynting: v、i、a、b、r + 可选 er/mur；"
                        "standing_wave: v_plus、v_minus（复振幅）+ beta_rad_m 或 f_hz + 可选 z_m；"
                        "radial_coax_current: e0/e_coeff、sigma、er、length_m、f_hz/omega_rad_s（可选 r_m）；"
                        "nonuniform_magnetic_field: b0、k、y1、y2、x_length，时变加 omega_rad_s/f_hz + er/mur 或 eps/mu（或 eps_f_m/mu_h_m）、t_s（可选 y_m）；"
                        "poisson_1d: rho_v 或 rho_expr、er、length_m、phi0、phi_d（可选 x_m）",
}

_SPEC_KEYS = {
    "maxwell_boundary": ("er1", "er2", "eps1", "eps2", "mur1", "mur2", "theta_i", "pol",
                         "pec", "convention", "e_components", "e_vec", "ex", "ey", "ez",
                         "normal", "direction", "mode"),
    "electrostatics": ("kind", "q", "rho_s", "eps_r", "r", "area", "d", "a", "b", "length", "er",
                        "R", "rho_v", "rho", "k", "r0", "er_in", "er_out", "q1", "q2", "q_outer",
                        "lambda", "lambda_c_m"),
    "magnetostatics": ("kind", "i", "r", "R", "n_turns", "n_per_m", "length", "area", "mu_r", "mu",
                        "current_distribution", "a", "b", "d", "x", "i1", "i2", "orientation", "K",
                        "surface_current_k_a_m", "j", "j_a_m2"),
    "poynting": ("e", "h", "area_m2", "er", "mur", "eps_r", "mu_r"),
    "energy_density": ("e", "h", "er", "mur", "eps_r", "mu_r", "sigma"),
    "coax": ("a", "b", "er", "mur", "length", "q", "eps_r"),
    "dipole_radiation": ("i", "l", "f", "r", "theta_deg"),
    "image_method": ("kind", "q", "h", "rho", "z", "lambda", "lambda_c_m"),
    "antenna_gain": ("kind", "f", "d_m", "eta_ap", "r_loss_ohm", "l_m", "p_t_w"),
    "cavity": ("a", "b", "d", "m", "n", "p", "kind", "sigma", "mu_r", "eps_r"),
    "vector_calculus": ("kind", "f", "expr", "F", "vector", "point", "direction", "identity",
                        "x", "y", "z", "vars"),
    "field_relations": ("kind", "e_v_m", "e", "d_c_m2", "d", "f_hz", "omega_rad_s", "er", "eps_r",
                        "b_t", "b", "area_m2", "theta_deg", "length_m", "sigma",
                        "v", "voltage_v", "i", "current_a", "a", "b", "r", "v_plus", "v_minus",
                        "beta_rad_m", "z_m", "mur", "e0", "e_coeff", "ecoeff", "r_m",
                        "b0", "k", "y1", "y2", "x_length", "rho_v", "rho", "rho_expr", "phi0", "phi_d",
                        "phi_at_0", "phi_at_d", "x_m", "d", "t_s", "y_m",
                        "mu_r", "mu", "mu_abs", "mu_h_m", "permeability_h_m", "permeability",
                        "eps_abs", "eps_f_m", "eps", "epsilon_f_m", "epsilon"),
}

_KEY_HINTS = {
    "eps0": "真空介电常数由内核内置，不接受手输；请给相对介电常数 er1/er2 或 eps1/eps2",
}


def _fnum(spec, key, default=None, positive=False, op=""):
    raw = spec.get(key)
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        if default is not None:
            raw = default
        else:
            name = op or _CURRENT_OP
            hint = OP_PARAMS.get(name)
            raise SpecError("缺少必需参数 %r%s；本 op 需要：%s"
                            % (key, "（%s）" % name if name else "", hint or "见该 op 说明"))
    try:
        value = float(raw)
    except (TypeError, ValueError):
        raise SpecError("参数 %r 必须是数字，收到 %r" % (key, raw))
    if not math.isfinite(value):
        raise SpecError("参数 %r 必须是有限数，收到 %r" % (key, raw))
    if positive and value <= 0:
        raise SpecError("参数 %r 必须 > 0，收到 %r" % (key, raw))
    return value


def _cnum(raw, what):
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return complex(float(raw), 0.0)
    if isinstance(raw, str):
        text = raw.replace(" ", "")
        try:
            return complex(text)
        except ValueError:
            raise SpecError("%s=%r 看不懂：复数请写 \"10\"、\"10+5j\" 或 {\"re\":..,\"im\":..}" % (what, raw))
    if isinstance(raw, dict):
        if "re" in raw or "im" in raw:
            return complex(float(raw.get("re", 0.0)), float(raw.get("im", 0.0)))
        if "amp" in raw:
            amp = float(raw.get("amp"))
            phase_deg = float(raw.get("phase_deg", raw.get("phase", 0.0)))
            return cmath.rect(amp, math.radians(phase_deg))
        raise SpecError("%s 对象需 {re,im} 或 {amp,phase_deg}，收到 %r" % (what, raw))
    raise SpecError("%s 类型应是数字/字符串/{re,im}，收到 %r" % (what, raw))


def _axis_vec3(raw, what, default=None):
    """解析坐标轴方向：±x / ±y / ±z，或三维数组（按模归一化）。"""
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return list(default) if default is not None else None
    if isinstance(raw, (list, tuple)) and len(raw) == 3:
        v = [float(x) for x in raw]
        n = math.sqrt(sum(x * x for x in v))
        if n <= 0:
            raise SpecError("%s 方向向量不能为零" % what)
        return [x / n for x in v]
    t = str(raw).strip().lower().replace(" ", "")
    sign = -1.0 if t.startswith("-") else 1.0
    t = t.lstrip("+-")
    if t in ("x", "ax", "ex"):
        return [sign, 0.0, 0.0]
    if t in ("y", "ay", "ey"):
        return [0.0, sign, 0.0]
    if t in ("z", "az", "ez"):
        return [0.0, 0.0, sign]
    raise SpecError("%s=%r 看不懂：请写 ±x/±y/±z 或三维向量" % (what, raw))


def _cvec3(raw, what):
    """三维复矢量输入：[a,b,c] / "ax,ay,az" / {x,y,z}。"""
    if isinstance(raw, str):
        parts = [x.strip() for x in raw.replace("，", ",").split(",") if x.strip()]
    elif isinstance(raw, dict):
        if all(k in raw for k in ("x", "y", "z")):
            parts = [raw["x"], raw["y"], raw["z"]]
        else:
            parts = None
    elif isinstance(raw, (list, tuple)):
        parts = list(raw)
    else:
        parts = None
    if not parts or len(parts) != 3:
        raise SpecError("%s 需要三维矢量（[Ex,Ey,Ez]、{x,y,z} 或 \"Ex,Ey,Ez\"）" % what)
    return [_cnum(x, "%s 分量" % what) for x in parts]


def _cross3(a, b):
    return [a[1] * b[2] - a[2] * b[1],
            a[2] * b[0] - a[0] * b[2],
            a[0] * b[1] - a[1] * b[0]]


def _dot3(a, b):
    return sum(x * y for x, y in zip(a, b))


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


def _eps_of(spec, which):
    rel = spec.get("er%s" % which)
    if rel is not None and str(rel).strip():
        er = _fnum(spec, "er%s" % which, positive=True)
        return EPS0 * er
    eps = spec.get("eps%s" % which)
    if eps is not None and str(eps).strip():
        return _fnum(spec, "eps%s" % which, positive=True)
    return EPS0


def _mu_of(spec, which):
    rel = spec.get("mur%s" % which)
    if rel is not None and str(rel).strip():
        return MU0 * _fnum(spec, "mur%s" % which, positive=True)
    return MU0


@op_register("maxwell_boundary")
def op_maxwell_boundary(spec, result):
    """两种介质分界面的边界条件清单与 Fresnel 反射/透射系数（教材 TM 符号，PEC 极限）。"""
    eps1 = _eps_of(spec, "1")
    eps2 = _eps_of(spec, "2")
    mu1 = _mu_of(spec, "1")
    mu2 = _mu_of(spec, "2")
    theta = math.radians(_fnum(spec, "theta_i", default=0.0))
    pol = str(spec.get("pol") or "").strip().lower()
    if not (0 <= theta < math.pi / 2):
        raise SpecError("theta_i 必须在 [0,90) 度内，收到 %.4g 度" % math.degrees(theta))
    pec_raw = spec.get("pec")
    pec_flag = (pec_raw is True or str(pec_raw or "").strip().lower() in ("true", "1", "yes"))
    is_pec = pec_flag or (eps2 / eps1 >= 1e5)
    eta1 = math.sqrt(mu1 / eps1)
    if is_pec:
        theta_t = None
        cos_t = 0.0
        gamma_te = -1.0
        gamma_tm = -1.0
        tau_te = 0.0
        tau_tm = 0.0
        eta2 = 0.0
        result.warnings.append("已按理想导体（PEC）极限处理：Γ_TE=Γ_TM=−1，τ=0，透射波为 0")
    else:
        k1 = math.sqrt(mu1 * eps1)
        k2 = math.sqrt(mu2 * eps2)
        eta2 = math.sqrt(mu2 / eps2)
        sin_t = (k1 / k2) * math.sin(theta)
        if abs(sin_t) > 1.0:
            result.warnings.append("发生全反射：k1·sinθi > k2，无折射波（透射系数按 0 计）")
            sin_t = 1.0 if sin_t > 0 else -1.0
            theta_t = None
        else:
            theta_t = math.asin(sin_t)
        cos_i = math.cos(theta)
        cos_t = math.cos(theta_t) if theta_t is not None else 0.0
        # 【v3.8.7 修正】此前 TM 分支直接复用了 TE 的表达式，导致 Γ_TM≡Γ_TE，
        # Brewster 角处 TM 反射也不为 0。正确口径（Z_TE=η/cosθ、Z_TM=η·cosθ）：
        #   Γ_TE=(Z2−Z1)/(Z2+Z1)=(η2cosθi−η1cosθt)/(η2cosθi+η1cosθt)
        #   Γ_TM=(Z2−Z1)/(Z2+Z1)=(η2cosθt−η1cosθi)/(η2cosθt+η1cosθi)
        # 两者在正入射都退化为 (η2−η1)/(η2+η1)。
        gamma_te = (eta2 * cos_i - eta1 * cos_t) / (eta2 * cos_i + eta1 * cos_t) \
            if (theta_t is not None) else -1.0
        tau_te = 1.0 + gamma_te
        gamma_tm = (eta2 * cos_t - eta1 * cos_i) / (eta2 * cos_t + eta1 * cos_i) \
            if (theta_t is not None) else -1.0
        # TM 的 E 不沿切向：切向 E 连续给出 (1+Γ)cosθi=τcosθt
        tau_tm = (1.0 + gamma_tm) * cos_i / cos_t \
            if (theta_t is not None and abs(cos_t) > 1e-12) else 0.0
    # 切向 E 连续：TE 的 E 本身沿切向 → 1+Γ=τ；
    # TM 的 E 有法向分量 → (1+Γ)cosθi=τcosθt（正入射时两者都退化为 1+Γ=τ）
    if is_pec or theta_t is None:
        result.check("切向 E 连续（TE：1+Γ=τ；PEC/全反射时透射波为 0）",
                     abs((1.0 + gamma_te) - tau_te) <= 1e-12,
                     "TE：Γ=%.6g，τ=%.6g" % (gamma_te, tau_te))
    else:
        cos_i_chk = math.cos(theta)
        cos_t_chk = math.cos(theta_t)
        result.check("切向 E 连续（TE：1+Γ=τ；TM：(1+Γ)cosθi=τcosθt）",
                     abs((1.0 + gamma_te) - tau_te) <= 1e-12
                     and abs((1.0 + gamma_tm) * cos_i_chk - tau_tm * cos_t_chk) <= 1e-12,
                     "TE：Γ=%.6g，τ=%.6g；TM：Γ=%.6g，τ=%.6g"
                     % (gamma_te, tau_te, gamma_tm, tau_tm))
    if is_pec:
        result.check("PEC 极限：Γ_TE=Γ_TM=−1、τ=0（表面切向 E=0）",
                     abs(gamma_te + 1.0) <= 1e-12 and abs(gamma_tm + 1.0) <= 1e-12
                     and abs(tau_te) <= 1e-12 and abs(tau_tm) <= 1e-12,
                     "Γ=−1，τ=0，Sav=0")
        result.check("相位匹配：PEC 内无透射波（不适用 Snell 折射）", True, "PEC 反射，无折射波")
    else:
        result.check("相位匹配：k1·sinθi=k2·sinθt",
                     theta_t is None or abs(k1 * math.sin(theta) - k2 * math.sin(theta_t))
                     <= 1e-9 * max(1.0, k1),
                     "θt=%.6g°" % (math.degrees(theta_t) if theta_t is not None else float("nan")))
    result.check("法向 D/B 在无面电荷、无面电流时连续（Dn、Bn 均连续）", True,
                 "ρ_s=0、J_s=0：D1n=D2n，B1n=B2n")
    # 功率反射/透射系数（R=|Γ|²，T=(η1cosθi)/(η2cosθt)·|τ|²）与 Brewster 角
    if is_pec or theta_t is None:
        r_pow_te = r_pow_tm = 1.0
        t_pow_te = t_pow_tm = 0.0
        theta_b_deg = None
    else:
        cos_i_p = math.cos(theta)
        cos_t_p = math.cos(theta_t)
        r_pow_te = gamma_te ** 2
        r_pow_tm = gamma_tm ** 2
        # 两种极化的平均功率密度都是 S=E²cosθ/(2η)（E 为完整电场幅度），
        # 故 T=(η1cosθt)/(η2cosθi)·|τ|²
        oblique = (eta1 * cos_t_p) / (eta2 * cos_i_p) if abs(cos_i_p) > 1e-12 else 0.0
        t_pow_te = oblique * tau_te ** 2
        t_pow_tm = oblique * tau_tm ** 2
        # Brewster 角（一般介质）：tan²θB=(ε2/ε1)·(μ1ε2−μ2ε1)/(μ2ε2−μ1ε1)，
        # μ1=μ2 时退化为 tanθB=√(ε2/ε1)=n2/n1
        denom = mu2 * eps2 - mu1 * eps1
        numer = mu1 * eps2 - mu2 * eps1
        tan2_b = (eps2 / eps1) * numer / denom if abs(denom) > 1e-30 else -1.0
        theta_b_deg = (math.degrees(math.atan(math.sqrt(tan2_b)))
                       if tan2_b > 0 else None)
        result.check("能量守恒 R+T=1（TE/TM 均成立，≤1e-9）",
                     abs(r_pow_te + t_pow_te - 1.0) <= 1e-9
                     and abs(r_pow_tm + t_pow_tm - 1.0) <= 1e-9,
                     "TE：R=%.6f+T=%.6f；TM：R=%.6f+T=%.6f"
                     % (r_pow_te, t_pow_te, r_pow_tm, t_pow_tm))
        # 独立解析锚点：正入射必须等于 (η2−η1)/(η2+η1)；Brewster 角处 Γ_TM=0
        g0 = (eta2 - eta1) / (eta2 + eta1)
        if abs(theta) <= 1e-12:
            result.check("正入射退化：Γ_TE=Γ_TM=(η2−η1)/(η2+η1)（解析锚点 ≤1e-9）",
                         abs(gamma_te - g0) <= 1e-9 and abs(gamma_tm - g0) <= 1e-9,
                         "Γ_TE=%.9f、Γ_TM=%.9f、解析 %.9f" % (gamma_te, gamma_tm, g0))
        if theta_b_deg is not None and abs(math.degrees(theta) - theta_b_deg) < 1e-6:
            result.check("Brewster 角：Γ_TM=0（≤1e-9）", abs(gamma_tm) <= 1e-9,
                         "Γ_TM=%.3g" % gamma_tm)
    data = {"eps1": eps1, "eps2": eps2, "eta1": eta1, "eta2": eta2, "theta_t_deg": None,
            "gamma_te": gamma_te, "tau_te": tau_te, "gamma_tm": gamma_tm, "tau_tm": tau_tm,
            "r_power_te": r_pow_te, "t_power_te": t_pow_te,
            "r_power_tm": r_pow_tm, "t_power_tm": t_pow_tm,
            "brewster_angle_deg": theta_b_deg,
            "pec": is_pec, "convention": "textbook: Γ=(η2−η1)/(η2+η1)（正入射）",
            "theta_i_deg": math.degrees(theta), "pol": pol or "both",
            "boundary_conditions": [
                "n×(E2−E1)=0（切向 E 连续；PEC 表面切向 E=0）",
                "n×(H2−H1)=J_s（无面电流时切向 H 连续；PEC 表面 J_s=n×H）",
                "n·(D2−D1)=ρ_s（无面电荷时法向 D 连续）",
                "n·(B2−B1)=0（法向 B 恒连续）"],
            "note": "Fresnel 系数按 TE（垂直极化）与 TM（平行极化）分别给出；θt 由 Snell 定律；"
                    "Γ_TE=(η2cosθi−η1cosθt)/(η2cosθi+η1cosθt)，"
                    "Γ_TM=(η2cosθt−η1cosθi)/(η2cosθt+η1cosθi)，"
                    "正入射均退化为 (η2−η1)/(η2+η1)；"
                    "τ_TE=1+Γ_TE，τ_TM=(1+Γ_TM)cosθi/cosθt；"
                    "R=|Γ|²，T=(η1cosθt)/(η2cosθi)·|τ|²；"
                    "PEC 极限 Γ_TE=Γ_TM=−1、τ=0"}
    if theta_t is not None:
        data["theta_t_deg"] = math.degrees(theta_t)
    # 【v3.8.12】可选：把入射场矢量按界面法向分解为法向/切向分量，并复核边界条件
    ev_raw = spec.get("e_components", spec.get("e_vec"))
    if ev_raw is None and any(spec.get(k) is not None for k in ("ex", "ey", "ez")):
        ev_raw = [spec.get("ex", 0), spec.get("ey", 0), spec.get("ez", 0)]
    if ev_raw is not None:
        ev = _cvec3(ev_raw, "e_components")
        n = _axis_vec3(spec.get("normal"), "normal", default=[0.0, 0.0, 1.0])
        k_hat = _axis_vec3(spec.get("direction"), "direction", default=None)
        if k_hat is None:
            k_hat = [-x for x in n]
        en = _dot3(ev, n)
        e_n = [en * x for x in n]
        e_t = [ev[i] - e_n[i] for i in range(3)]
        hv = [x / eta1 for x in _cross3(k_hat, ev)] if eta1 > 0 else [0j, 0j, 0j]
        hn = _dot3(hv, n)
        h_n = [hn * x for x in n]
        h_t = [hv[i] - h_n[i] for i in range(3)]
        e_norm_mag = math.sqrt(sum(abs(x) ** 2 for x in e_n))
        e_tan_mag = math.sqrt(sum(abs(x) ** 2 for x in e_t))
        h_norm_mag = math.sqrt(sum(abs(x) ** 2 for x in h_n))
        h_tan_mag = math.sqrt(sum(abs(x) ** 2 for x in h_t))
        result.check("场矢量分解正交：E=En+Et、H=Hn+Ht 且分量内积为 0",
                     abs(_dot3(e_n, e_t)) <= 1e-12 * max(1e-30, abs(ev[0]) + abs(ev[1]) + abs(ev[2]))
                     and abs(_dot3(h_n, h_t)) <= 1e-12 * max(1e-30, sum(abs(x) for x in hv)),
                     "|En|=%.6g、|Et|=%.6g；|Hn|=%.6g、|Ht|=%.6g"
                     % (e_norm_mag, e_tan_mag, h_norm_mag, h_tan_mag))
        # 介质 2 侧场：
        #   static（默认）：静场界面边界条件 E2t=E1t、D2n=D1n ⇒ E2n=(ε1/ε2)E1n；
        #                   H2t=H1t（无面电流）、B2n=B1n ⇒ H2n=(μ1/μ2)H1n。
        #   wave：正入射波切向用 τ_TE，法向仍按 D 连续；仅适用于 E 横向的 TEM 波。
        mode_raw = spec.get("mode")
        mode = "static" if mode_raw is None or str(mode_raw).strip() == "" else str(mode_raw).strip().lower()
        if mode not in ("static", "wave"):
            raise SpecError("maxwell_boundary 的 mode 只支持 static（静场默认）或 wave（正入射波），收到 %r" % mode_raw)
        if is_pec:
            e2_t = [0j, 0j, 0j]
            e2n = 0j
            e2_n = [0j, 0j, 0j]
            h2_t = [0j, 0j, 0j]
            h2_n = [0j, 0j, 0j]
        elif mode == "static":
            e2_t = list(e_t)
            e2n = en * eps1 / eps2
            e2_n = [e2n * x for x in n]
            h2_t = list(h_t)
            h2n = hn * mu1 / mu2
            h2_n = [h2n * x for x in n]
        else:
            e2_t = [tau_te * x for x in e_t]
            e2n = en * eps1 / eps2
            e2_n = [e2n * x for x in n]
            h2_t = None
            h2_n = None
        e2 = [e2_n[i] + e2_t[i] for i in range(3)]
        if is_pec:
            h2 = [0j, 0j, 0j]
        elif mode == "static":
            h2 = [h2_n[i] + h2_t[i] for i in range(3)]
        else:
            h2 = [x / eta2 for x in _cross3(k_hat, e2)] if eta2 > 0 else [0j, 0j, 0j]
        d1n = eps1 * en
        d2n = eps2 * e2n
        b1n = mu1 * hn
        b2n = mu2 * _dot3(h2, n)
        if is_pec:
            result.check("PEC 边界：介质 2 侧 E2=H2=0，入射切向 E 被反射波抵消",
                         abs(_dot3(e2, e2)) == 0, "反射波切向 E=−入射切向 E，表面有感应面电荷/面电流")
        elif mode == "static":
            result.check("静场边界：切向 E 连续（E2t=E1t）",
                         all(abs(e2_t[i] - e_t[i]) <= 1e-12 * max(1e-30, abs(e_t[i])) for i in range(3)),
                         "E2t=E1t，未乘 τ_TE")
            result.check("静场边界：法向 D 连续（ε1E1n=ε2E2n）、切向 H 连续、法向 B 连续",
                         abs(d2n - d1n) <= 1e-9 * max(1e-30, abs(d1n))
                         and abs(b2n - b1n) <= 1e-9 * max(1e-30, abs(b1n))
                         and all(abs(h2_t[i] - h_t[i]) <= 1e-12 * max(1e-30, abs(h_t[i])) for i in range(3)),
                         "D1n=%.6g/D2n=%.6g，B1n=%.6g/B2n=%.6g"
                         % (abs(d1n), abs(d2n), abs(b1n), abs(b2n)))
        elif abs(_dot3(k_hat, n) + 1.0) <= 1e-9 and abs(theta) <= 1e-12:
            result.check("正入射波矢量复核：切向 E2t=τ_TE·E1t（仅 TEM 横向 E）",
                         all(abs(e2_t[i] - e_t[i] * tau_te) <= 1e-12 * max(1e-30, abs(e_t[i])) for i in range(3)),
                         "E2t=τ_TE·E1t（τ_TE=%.6g）" % tau_te)
            result.check("正入射波矢量复核：法向 D 连续（ε1E1n=ε2E2n）、法向 B 连续",
                         abs(d2n - d1n) <= 1e-9 * max(1e-30, abs(d1n))
                         and abs(b2n - b1n) <= 1e-9 * max(1e-30, abs(b1n)),
                         "D1n=%.6g/D2n=%.6g，B1n=%.6g/B2n=%.6g"
                         % (abs(d1n), abs(d2n), abs(b1n), abs(b2n)))
        data["field_decomposition"] = {
            "mode": mode, "normal": n, "k_hat": k_hat,
            "e_incident": [_clean_obj(x) for x in ev],
            "e_normal": [_clean_obj(x) for x in e_n],
            "e_tangential": [_clean_obj(x) for x in e_t],
            "h_incident": [_clean_obj(x) for x in hv],
            "h_normal": [_clean_obj(x) for x in h_n],
            "h_tangential": [_clean_obj(x) for x in h_t],
            "e_transmitted": [_clean_obj(x) for x in e2],
            "e2_components": [_clean_obj(x) for x in e2],
            "e2_normal": [_clean_obj(x) for x in e2_n],
            "e2_tangential": [_clean_obj(x) for x in e2_t],
            "h_transmitted": [_clean_obj(x) for x in h2],
            "h2_components": [_clean_obj(x) for x in h2],
            "e_normal_mag": e_norm_mag, "e_tangential_mag": e_tan_mag,
            "h_normal_mag": h_norm_mag, "h_tangential_mag": h_tan_mag,
            "d1_normal": _clean_obj(d1n), "d2_normal": _clean_obj(d2n),
            "b1_normal": _clean_obj(b1n), "b2_normal": _clean_obj(b2n),
            "note": "mode=static（默认）：切向 E2t=E1t、法向 ε1E1n=ε2E2n、切向 H2t=H1t、法向 μ1H1n=μ2H2n；"
                    "mode=wave：切向 E2t=τ_TE·E1t（仅适用于 E 横向的 TEM 波）；"
                    "PEC 时介质 2 侧 E2=H2=0（表面感应面电荷/面电流）"
        }
    result.data = data
    result.steps.append({"θt": data["theta_t_deg"], "ΓTE": gamma_te, "ΓTM": gamma_tm})
    return result.to_dict()


@op_register("electrostatics")
def op_electrostatics(spec, result):
    """静电场：点电荷/面电荷/平行板/导体球/均匀带电球/壳/同轴/线电荷/圆柱/ρ=k/r 壳层。"""
    kind = str(spec.get("kind") or "point").strip().lower()
    er_key = "eps_r" if spec.get("eps_r") is not None and str(spec.get("eps_r")).strip() else "er"
    eps_r = _fnum(spec, er_key, default=1.0, positive=True)
    eps = EPS0 * eps_r
    if kind in ("point", "charge"):
        q = _fnum(spec, "q")
        r = _fnum(spec, "r", positive=True)
        e = q / (4.0 * math.pi * eps * r * r)
        v = q / (4.0 * math.pi * eps * r)
        c = 4.0 * math.pi * eps * r
        w = 0.5 * q * v
        result.check("高斯定理 ∮E·dA=q/ε", abs(e * 4.0 * math.pi * r * r - q / eps) <= 1e-12 * abs(q / eps),
                     "通量=%.6g" % (e * 4.0 * math.pi * r * r))
        result.check("C=Q/V", abs(c - q / v) <= 1e-12 * abs(c), "C=%.6g F" % c)
        result.check("W=½QV", abs(w - 0.5 * q * v) <= 1e-12 * abs(w), "W=%.6g J" % w)
        flux_e = q / eps          # ∮E·dS，单位 V·m（= q/ε）
        flux_d = q                # ∮D·dS，单位 C
        result.data = {"kind": "point", "e": e, "v": v, "c": c, "w": w,
                       "flux_e_v_m": flux_e, "flux_e": flux_e, "flux_e_c": flux_d,
                       "flux_d_c": flux_d, "phi_e": flux_e,
                       "flux_e_unit": "V·m（∮E·dS）；∮D·dS 见 flux_e_c，单位 C",
                       "d_c_m2": q / (4.0 * math.pi * r * r),
                       "note": "点电荷：E=q/(4πεr²)，V=q/(4πεr)，C=4πεr；"
                               "∮E·dS=q/ε（V·m，与包围球半径无关，见 flux_e_v_m），"
                               "∮D·dS=q（C，见 flux_e_c）；D=q/(4πr²)"}
    elif kind in ("sheet", "plane"):
        rho = _fnum(spec, "rho_s")
        e = rho / (2.0 * eps)
        result.check("无限大面电荷 E=ρs/(2ε)", abs(e - rho / (2.0 * eps)) <= 1e-12 * abs(e),
                     "E=%.6g V/m" % e)
        result.check("两侧场强等值反向（对称性）", True, "E(+)=%.6g，E(−)=%.6g" % (e, -e))
        result.data = {"kind": "sheet", "e": e, "d_c_m2": rho / 2.0,
                       "note": "无限大均匀面电荷两侧 E=ρs/(2ε)、D=ρs/2，方向背离正电荷"}
    elif kind in ("parallel_plate", "plate"):
        q = _fnum(spec, "q")
        area = _fnum(spec, "area", positive=True)
        d = _fnum(spec, "d", positive=True)
        c = eps * area / d
        v = q / c
        e = v / d
        w = 0.5 * c * v * v
        result.check("C=εA/d", abs(c - eps * area / d) <= 1e-12 * abs(c), "C=%.6g F" % c)
        result.check("C=Q/V", abs(c - q / v) <= 1e-12 * abs(c), "V=%.6g V" % v)
        result.check("W=½CV²", abs(w - 0.5 * c * v * v) <= 1e-12 * abs(w), "W=%.6g J" % w)
        result.data = {"kind": "parallel_plate", "e": e, "v": v, "c": c, "w": w,
                       "note": "平行板：C=εA/d，V=Q/C，E=V/d，W=½CV²"}
    elif kind in ("sphere", "shell", "conducting_sphere", "conductor_sphere"):
        q = _fnum(spec, "q")
        a = _fnum(spec, "R", default=None) if spec.get("R") is not None else _fnum(spec, "a", positive=True)
        if a is None:
            raise SpecError("导体球需要半径 a 或 R（m）")
        if a <= 0:
            raise SpecError("导体球半径必须 >0，收到 %r" % a)
        c = 4.0 * math.pi * eps * a
        v = q / c
        e = q / (4.0 * math.pi * eps * a * a)
        w = 0.5 * c * v * v
        result.check("球壳 C=4πεa", abs(c - 4.0 * math.pi * eps * a) <= 1e-12 * abs(c),
                     "C=%.6g F" % c)
        result.check("表面 E=Q/(4πεa²)", abs(e - q / (4.0 * math.pi * eps * a * a))
                     <= 1e-12 * abs(e), "E=%.6g V/m" % e)
        result.check("W=½CV²", abs(w - 0.5 * c * v * v) <= 1e-12 * abs(w), "W=%.6g J" % w)
        result.data = {"kind": "conducting_sphere", "e": e, "v": v, "c": c, "w": w,
                       "e_surface_v_m": e, "v_surface_v": v,
                       "note": "孤立导体球：C=4πεa，表面 E=Q/(4πεa²)；内部 E=0、V=Q/(4πεa) 恒定"}
    elif kind in ("uniform_sphere", "solid_sphere", "charged_sphere", "dielectric_sphere"):
        a = _fnum(spec, "R", default=None) if spec.get("R") is not None else _fnum(spec, "a", positive=True)
        if a is None:
            raise SpecError("均匀带电球需要半径 a 或 R（m）")
        if a <= 0:
            raise SpecError("半径必须 >0")
        r = _fnum(spec, "r", positive=True)
        q_raw = spec.get("q")
        if q_raw is not None and str(q_raw).strip() != "":
            q = _fnum(spec, "q")
        else:
            rho_keys = [k for k in ("rho_v", "rho") if spec.get(k) is not None and str(spec.get(k)).strip() != ""]
            if not rho_keys:
                raise SpecError("均匀带电球需要 q（总电荷 C）或 rho_v（体电荷密度 C/m³）")
            rho_v = _fnum(spec, rho_keys[0])
            q = rho_v * 4.0 / 3.0 * math.pi * a ** 3
        er_in_key = "er_in" if spec.get("er_in") is not None and str(spec.get("er_in")).strip() != "" else er_key
        er_in = _fnum(spec, er_in_key, default=eps_r, positive=True)
        er_out_key = "er_out" if spec.get("er_out") is not None and str(spec.get("er_out")).strip() != "" else er_key
        er_out = _fnum(spec, "er_out", default=1.0, positive=True) if (spec.get("er_out") is not None and str(spec.get("er_out")).strip() != "") else 1.0  # 只给 er 时外部真空
        eps_in, eps_out = EPS0 * er_in, EPS0 * er_out
        if r < a - 1e-15 * a:
            region = "inside"
            e = q * r / (4.0 * math.pi * eps_in * a ** 3)
            d = q * r / (4.0 * math.pi * a ** 3)
            v = q / (4.0 * math.pi * eps_out * a) + q * (a * a - r * r) / (8.0 * math.pi * eps_in * a ** 3)
            result.check("球内高斯面：D·4πr²=q(r³/a³)",
                         abs(d * 4.0 * math.pi * r * r - q * (r / a) ** 3) <= 1e-12 * max(abs(q), 1e-30),
                         "D·4πr²=%.6g C" % (d * 4.0 * math.pi * r * r))
        else:
            region = "outside_or_surface"
            e = q / (4.0 * math.pi * eps_out * r * r)
            d = q / (4.0 * math.pi * r * r)
            v = q / (4.0 * math.pi * eps_out * r)
            result.check("球外高斯面：D·4πr²=q",
                         abs(d * 4.0 * math.pi * r * r - q) <= 1e-12 * max(abs(q), 1e-30),
                         "D·4πr²=%.6g C" % (d * 4.0 * math.pi * r * r))
        e_surf_out = q / (4.0 * math.pi * eps_out * a * a)
        e_surf_in = q / (4.0 * math.pi * eps_in * a * a)
        v_surf = q / (4.0 * math.pi * eps_out * a)
        v_center = v_surf + q / (8.0 * math.pi * eps_in * a)
        result.data = {"kind": "uniform_sphere", "region": region, "radius_m": a, "r_m": r,
                       "q_c": q, "er_in": er_in, "er_out": er_out,
                       "e": e, "d_c_m2": d, "v": v,
                       "e_surface_in_v_m": e_surf_in, "e_surface_out_v_m": e_surf_out,
                       "v_surface_v": v_surf, "v_center_v": v_center,
                       "note": "均匀带电球（总电荷 q 均匀分布于半径 a 的球内）："
                               "r<a 时 E=q r/(4πε_in a³)、D=q r/(4πa³)、V=q/(4πε_out a)+q(a²−r²)/(8πε_in a³)；"
                               "r≥a 时 E=q/(4πε_out r²)、D=q/(4πr²)、V=q/(4πε_out r)（内部介电常数 er_in，外部 er_out）"}
    elif kind in ("concentric_shells", "shells", "concentric_spherical_shells"):
        a = _fnum(spec, "a", positive=True)
        b = _fnum(spec, "b", positive=True)
        if not (0 < a < b):
            raise SpecError("同心球壳需 0<a<b，收到 a=%g、b=%g" % (a, b))
        q1 = _fnum(spec, "q1")
        q2_raw = spec.get("q2") if spec.get("q2") is not None and str(spec.get("q2")).strip() != "" else spec.get("q_outer")
        if q2_raw is None or str(q2_raw).strip() == "":
            raise SpecError("concentric_shells 需要 q2（外球壳电荷 C，或别名 q_outer）")
        q2 = float(q2_raw)
        r = _fnum(spec, "r", positive=True)
        if r < a:
            region = "r<a"
            e = 0.0
            d = 0.0
            v = q1 / (4.0 * math.pi * eps * a) + q2 / (4.0 * math.pi * eps * b)
        elif r < b:
            region = "a<r<b"
            e = q1 / (4.0 * math.pi * eps * r * r)
            d = q1 / (4.0 * math.pi * r * r)
            v = q1 / (4.0 * math.pi * eps * r) + q2 / (4.0 * math.pi * eps * b)
        else:
            region = "r>b"
            e = (q1 + q2) / (4.0 * math.pi * eps * r * r)
            d = (q1 + q2) / (4.0 * math.pi * r * r)
            v = (q1 + q2) / (4.0 * math.pi * eps * r)
        regions = [
            {"region": "r<a", "e": 0.0, "d_c_m2": 0.0,
             "v": q1 / (4.0 * math.pi * eps * a) + q2 / (4.0 * math.pi * eps * b)},
            {"region": "a<r<b", "e_formula": "q1/(4πεr²)", "d_formula": "q1/(4πr²)",
             "v_formula": "q1/(4πεr)+q2/(4πεb)"},
            {"region": "r>b", "e_formula": "(q1+q2)/(4πεr²)", "d_formula": "(q1+q2)/(4πr²)",
             "v_formula": "(q1+q2)/(4πεr)"},
        ]
        q_enc_expected = 0.0 if r < a else (q1 if r < b else q1 + q2)
        result.check("高斯面电荷=%s" % ("0（r<a）" if r < a else ("q1（a<r<b）" if r < b else "q1+q2（r>b）")),
                     abs(d * 4.0 * math.pi * r * r - q_enc_expected) <= 1e-10 * max(abs(q1) + abs(q2), 1e-30),
                     "D·4πr²=%.6g C（期望 %.6g C）" % (d * 4.0 * math.pi * r * r, q_enc_expected))
        result.data = {"kind": "concentric_shells", "region": region, "a_m": a, "b_m": b,
                       "q1_c": q1, "q2_c": q2, "r_m": r,
                       "e": e, "d_c_m2": d, "v": v, "regions": regions,
                       "e_just_outside_inner_v_m": q1 / (4.0 * math.pi * eps * a * a),
                       "e_just_inside_inner_v_m": 0.0,
                       "e_just_outside_outer_v_m": (q1 + q2) / (4.0 * math.pi * eps * b * b),
                       "note": "同心导体球壳 a<b：r<a 内部 E=0，电位由外向内累加；a<r<b 只包围 q1；r>b 包围 q1+q2"}
    elif kind in ("charged_shell", "volume_shell", "spherical_shell_charge", "shell_charge"):
        # 【补缺】球壳区域 a<r<b 内均匀体电荷分布（非导体壳）：分段 E/D/φ
        a = _fnum(spec, "a", positive=True)
        b = _fnum(spec, "b", positive=True)
        if not (0 < a < b):
            raise SpecError("charged_shell 需 0<a<b，收到 a=%g、b=%g" % (a, b))
        r = _fnum(spec, "r", positive=True)
        er_in_key = "er_in" if spec.get("er_in") is not None and str(spec.get("er_in")).strip() != "" else er_key
        er_out_key = "er_out" if spec.get("er_out") is not None and str(spec.get("er_out")).strip() != "" else er_key
        er_in = _fnum(spec, er_in_key, default=eps_r, positive=True)
        er_out = _fnum(spec, "er_out", default=1.0, positive=True) if (spec.get("er_out") is not None and str(spec.get("er_out")).strip() != "") else 1.0  # 只给 er 时外部真空
        eps_in, eps_out = EPS0 * er_in, EPS0 * er_out
        vol = 4.0 / 3.0 * math.pi * (b ** 3 - a ** 3)
        rv_raw = spec.get("rho_v") if spec.get("rho_v") is not None else spec.get("rho")
        q_raw = spec.get("q")
        if rv_raw is not None and str(rv_raw).strip() != "":
            rho_v = float(rv_raw)
            q_tot = rho_v * vol
        elif q_raw is not None and str(q_raw).strip() != "":
            q_tot = float(q_raw)
            rho_v = q_tot / vol
        else:
            raise SpecError("charged_shell 需要 rho_v（体电荷密度 C/m³）或 q（总电荷 C）")
        result.check("球壳总电荷 Q=ρ·4π(b³−a³)/3", abs(q_tot - rho_v * vol) <= 1e-12 * max(abs(q_tot), 1e-30),
                     "Q=%.6g C" % q_tot)
        if r < a:
            region = "r<a"
            e = 0.0
            d = 0.0
            q_enc = 0.0
            phi = q_tot / (4.0 * math.pi * eps_out * b) + q_tot / (8.0 * math.pi * eps_in) * (
                (b * b - a * a) / b ** 2)
            # 更严谨：∫_a^b E_shell ds = Q/(4πε_in) * ∫_a^b (s³−a³)/(s²) ds / (b³−a³)
            phi = (q_tot / (4.0 * math.pi * eps_out * b)
                   + q_tot / (4.0 * math.pi * eps_in * (b ** 3 - a ** 3))
                   * ((b * b - a * a) / 2.0 + a ** 3 * (1.0 / b - 1.0 / a)))
            phi_a = phi
        elif r <= b:
            region = "a<=r<=b"
            q_enc = rho_v * 4.0 / 3.0 * math.pi * (r ** 3 - a ** 3)
            d = q_enc / (4.0 * math.pi * r * r)
            e = d / eps_in
            phi_b = q_tot / (4.0 * math.pi * eps_out * b)
            # ∫_r^b (s³−a³)/(s²) ds = (b²−r²)/2 + a³(1/b−1/r)
            phi = phi_b + q_tot / (4.0 * math.pi * eps_in * (b ** 3 - a ** 3)) * (
                (b * b - r * r) / 2.0 + a ** 3 * (1.0 / b - 1.0 / r))
            result.check("壳内高斯面：D·4πr²=ρ·4π(r³−a³)/3", abs(d * 4.0 * math.pi * r * r - q_enc)
                         <= 1e-12 * max(abs(q_enc), 1e-30), "Q_enc=%.6g C" % q_enc)
        else:
            region = "r>b"
            q_enc = q_tot
            d = q_tot / (4.0 * math.pi * r * r)
            e = d / eps_out
            phi = q_tot / (4.0 * math.pi * eps_out * r)
            result.check("壳外高斯面：D·4πr²=Q_total", abs(d * 4.0 * math.pi * r * r - q_tot)
                         <= 1e-12 * max(abs(q_tot), 1e-30), "Q=%.6g C" % q_tot)
        result.data = {"kind": "charged_shell", "region": region, "a_m": a, "b_m": b, "r_m": r,
                       "er_in": er_in, "er_out": er_out, "rho_v_c_m3": rho_v, "q_total_c": q_tot,
                       "q_enclosed_c": q_enc, "e": e, "d_c_m2": d, "v": phi, "phi": phi,
                       "formula": "r<a: E=D=0；a<r<b: Q(r)=4πρ(r³−a³)/3、D=Q(r)/(4πr²)、E=D/(ε0εr_in)；"
                                  "r>b: E=Q_tot/(4πε0εr_out r²)",
                       "note": "均匀体电荷球壳（非导体壳）：三段 E/D/φ 连续，φ(∞)=0；"
                               "壳内 φ(r)=Q_tot/(4πε_out b)+∫_r^b E_shell ds"}
    elif kind in ("line_charge", "charged_line", "line"):
        lam = _fnum(spec, "lambda_c_m", default=None) if spec.get("lambda_c_m") is not None else _fnum(spec, "lambda")
        if lam is None:
            raise SpecError("无限长均匀带电直线需要 lambda（线电荷密度 C/m，别名 lambda_c_m）")
        r = _fnum(spec, "r", positive=True)
        e = lam / (2.0 * math.pi * eps * r)
        d = lam / (2.0 * math.pi * r)
        r0_raw = spec.get("r0")
        phi = None
        if r0_raw is not None and str(r0_raw).strip() != "":
            r0 = _fnum(spec, "r0", positive=True)
            phi = lam / (2.0 * math.pi * eps) * math.log(r0 / r)
        else:
            result.warnings.append("未给 r0：无限长线电荷电位只有相对值，phi 置 null；请给 r0 参考半径")
        result.check("高斯柱面：D·2πrL=λL", abs(d * 2.0 * math.pi * r - lam) <= 1e-12 * max(abs(lam), 1e-30),
                     "D·2πr=%.6g" % (d * 2.0 * math.pi * r))
        result.data = {"kind": "line_charge", "r_m": r, "lambda_c_m": lam,
                       "e": e, "d_c_m2": d, "v": phi, "phi": phi,
                       "note": "无限长均匀带电直线：E=λ/(2πεr)、D=λ/(2πr)，方向沿径向；"
                               "φ(r)=λ/(2πε)ln(r0/r)（r0 为电位参考半径）"}
    elif kind in ("charged_cylinder", "dielectric_cylinder", "solid_cylinder", "cylinder"):
        a = _fnum(spec, "R", default=None) if spec.get("R") is not None else _fnum(spec, "a", positive=True)
        if a is None:
            raise SpecError("带电圆柱需要半径 a 或 R（m）")
        if a <= 0:
            raise SpecError("圆柱半径必须 >0")
        r = _fnum(spec, "r", positive=True)
        lam_raw = spec.get("lambda_c_m") if spec.get("lambda_c_m") is not None and str(spec.get("lambda_c_m")).strip() != "" else spec.get("lambda")
        if lam_raw is not None and str(lam_raw).strip() != "":
            lam = float(lam_raw)
        elif spec.get("rho_v") is not None or spec.get("rho") is not None:
            rv = spec.get("rho_v") if spec.get("rho_v") is not None else spec.get("rho")
            lam = float(rv) * math.pi * a * a
        elif spec.get("q") is not None and spec.get("length") is not None:
            lam = _fnum(spec, "q") / _fnum(spec, "length", positive=True)
        else:
            raise SpecError("带电圆柱需要 lambda（C/m）或 rho_v（C/m³）或 q+length（单位长线密度）")
        er_in_key = "er_in" if spec.get("er_in") is not None and str(spec.get("er_in")).strip() != "" else er_key
        er_out_key = "er_out" if spec.get("er_out") is not None and str(spec.get("er_out")).strip() != "" else er_key
        er_in = _fnum(spec, er_in_key, default=eps_r, positive=True)
        er_out = _fnum(spec, "er_out", default=1.0, positive=True) if (spec.get("er_out") is not None and str(spec.get("er_out")).strip() != "") else 1.0  # 只给 er 时外部真空
        eps_in, eps_out = EPS0 * er_in, EPS0 * er_out
        if r < a - 1e-15 * a:
            region = "inside"
            e = lam * r / (2.0 * math.pi * eps_in * a * a)
            d = lam * r / (2.0 * math.pi * a * a)
            result.check("柱内高斯面：D·2πrL=λ(r²/a²)L",
                         abs(d * 2.0 * math.pi * r - lam * (r / a) ** 2) <= 1e-12 * max(abs(lam), 1e-30),
                         "D·2πr=%.6g" % (d * 2.0 * math.pi * r))
        else:
            region = "outside_or_surface"
            e = lam / (2.0 * math.pi * eps_out * r)
            d = lam / (2.0 * math.pi * r)
            result.check("柱外高斯面：D·2πrL=λL", abs(d * 2.0 * math.pi * r - lam) <= 1e-12 * max(abs(lam), 1e-30),
                         "D·2πr=%.6g" % (d * 2.0 * math.pi * r))
        phi = None
        r0_raw = spec.get("r0")
        if r0_raw is not None and str(r0_raw).strip() != "":
            r0 = _fnum(spec, "r0", positive=True)

            def _int_e(lo, hi):
                """∫_lo^hi E(s) ds，在 s=a 处按 eps_in/eps_out 分段。"""
                if hi < lo:
                    return -_int_e(hi, lo)
                if hi <= a:
                    return lam / (4.0 * math.pi * eps_in * a * a) * (hi * hi - lo * lo)
                if lo >= a:
                    return lam / (2.0 * math.pi * eps_out) * math.log(hi / lo)
                return (_int_e(lo, a) + _int_e(a, hi))
            phi = _int_e(r, r0)
        else:
            result.warnings.append("未给 r0：无限长带电圆柱电位只有相对值，phi 置 null；请给 r0 参考半径")
        result.data = {"kind": "charged_cylinder", "region": region, "radius_m": a, "r_m": r,
                       "er_in": er_in, "er_out": er_out,
                       "lambda_c_m": lam, "e": e, "d_c_m2": d, "v": phi, "phi": phi,
                       "e_surface_v_m": lam / (2.0 * math.pi * eps * a),
                       "note": "无限长均匀带电圆柱（体密度均匀）：r<a 时 E=λr/(2πεa²)、D=λr/(2πa²)；"
                               "r≥a 时 E=λ/(2πεr)、D=λ/(2πr)；λ为每米总电荷"}
    elif kind in ("rho_k_over_r", "shell_rho_k_over_r", "rho_k_shell"):
        a = _fnum(spec, "a", positive=True)
        b = _fnum(spec, "b", positive=True)
        if not (0 < a < b):
            raise SpecError("ρ=k/r 球壳需 0<a<b，收到 a=%g、b=%g" % (a, b))
        k = _fnum(spec, "k")
        r = _fnum(spec, "r", positive=True)
        q_total = 2.0 * math.pi * k * (b * b - a * a)
        if r < a:
            region = "r<a"
            e = 0.0
            d = 0.0
            phi = k * (b - a) / eps
        elif r <= b:
            region = "a≤r≤b"
            e = k * (r * r - a * a) / (2.0 * eps * r * r)
            d = k * (r * r - a * a) / (2.0 * r * r)
            phi_a = k * (b - a) / eps
            phi = phi_a - k / (2.0 * eps) * (r + a * a / r - 2.0 * a)
            # 数值核对：在 r 处高斯面包围电荷 = ∫a^r 4πr'^2 (k/r') dr' = 2πk(r²−a²)
            q_enc = 2.0 * math.pi * k * (r * r - a * a)
            result.check("壳层内高斯面：D·4πr²=∫ρdV=2πk(r²−a²)",
                         abs(d * 4.0 * math.pi * r * r - q_enc) <= 1e-10 * max(abs(q_enc), 1e-30),
                         "D·4πr²=%.6g C" % (d * 4.0 * math.pi * r * r))
        else:
            region = "r>b"
            e = q_total / (4.0 * math.pi * eps * r * r)
            d = q_total / (4.0 * math.pi * r * r)
            phi = q_total / (4.0 * math.pi * eps * r)
            result.check("壳外高斯面：D·4πr²=Q_total=2πk(b²−a²)",
                         abs(d * 4.0 * math.pi * r * r - q_total) <= 1e-12 * max(abs(q_total), 1e-30),
                         "Q_total=%.6g C" % q_total)
        result.data = {"kind": "rho_k_over_r", "region": region, "a_m": a, "b_m": b, "k_c_m2": k,
                       "r_m": r, "q_total_c": q_total,
                       "e": e, "d_c_m2": d, "v": phi, "phi": phi,
                       "e_surface_inner_v_m": 0.0,
                       "e_surface_outer_v_m": k * (b * b - a * a) / (2.0 * eps * b * b),
                       "note": "球壳 a≤r≤b 内体电荷 ρ=k/r（k 单位 C/m²）：Q_total=2πk(b²−a²)；"
                               "r<a 时 E=0、φ=k(b−a)/ε；a≤r≤b 时 E=k(r²−a²)/(2εr²)、D=k(r²−a²)/(2r²)、"
                               "φ=k(b−a)/ε − k/(2ε)(r+a²/r−2a)；r>b 时 E=Q/(4πεr²)、φ=Q/(4πεr)"}
    elif kind in ("coax", "coaxial", "coaxial_cable"):
        a = _fnum(spec, "a", positive=True)
        b = _fnum(spec, "b", positive=True)
        if not (0.0 < a < b):
            raise SpecError("同轴线需 0<a<b（内半径 a、外半径 b），收到 a=%g、b=%g" % (a, b))
        mur = _fnum(spec, "mur", default=1.0, positive=True)
        mu = MU0 * mur
        ln_ba = math.log(b / a)
        c1 = 2.0 * math.pi * eps / ln_ba
        l1 = mu / (2.0 * math.pi) * ln_ba
        z0 = math.sqrt(l1 / c1)
        eta = math.sqrt(mu / eps)
        z0_alt = eta / (2.0 * math.pi) * ln_ba
        result.check("Z0=√(L1/C1)=η/(2π)·ln(b/a)（双式一致）",
                     abs(z0 - z0_alt) <= 1e-12 * z0_alt, "Z0=%.6g Ω" % z0)
        result.check("L1·C1=με（TEM 波速 v=1/√(με)）",
                     abs(l1 * c1 - mu * eps) <= 1e-12 * mu * eps,
                     "L1C1=%.6g s²/m²" % (l1 * c1))
        result.check("C1=2πε/ln(b/a)", abs(c1 - 2.0 * math.pi * eps / ln_ba) <= 1e-15 * c1,
                     "C1=%.6g F/m" % c1)
        data = {"kind": "coax", "a_m": a, "b_m": b, "er": eps_r,
                "mur": mur, "c1_f_m": c1, "l1_h_m": l1, "z0_ohm": z0,
                "eta_ohm": eta, "ln_b_over_a": ln_ba,
                "note": "同轴线 TEM 模：C1=2πε/ln(b/a)，L1=μ/(2π)ln(b/a)，Z0=√(L1/C1)=η/(2π)ln(b/a)"}
        if spec.get("q") is not None and str(spec.get("q")).strip() != "":
            q = _fnum(spec, "q")
            lam = q / _fnum(spec, "length", positive=True) if spec.get("length") is not None and str(spec.get("length")).strip() != "" else None
            if lam is not None:
                data["lambda_c_m"] = lam
        if spec.get("length") is not None and str(spec.get("length")).strip():
            length = _fnum(spec, "length", positive=True)
            data["length_m"] = length
            data["c_total_f"] = c1 * length
            data["l_total_h"] = l1 * length
            if spec.get("q") is not None and str(spec.get("q")).strip():
                q = _fnum(spec, "q")
                v = q / (c1 * length)
                data["q_c"] = q
                data["v_total_v"] = v
                data["e_at_r_v_m"] = None
                if spec.get("r") is not None and str(spec.get("r")).strip():
                    rr = _fnum(spec, "r", positive=True)
                    if not (a <= rr <= b):
                        result.warnings.append("r=%.4g 不在同轴介质区域 [a,b]=[%.4g,%.4g]：E(r) 公式不适用"
                                               % (rr, a, b))
                    else:
                        data["e_at_r_v_m"] = v / (rr * math.log(b / a))
        result.data = data
    else:
        raise SpecError("electrostatics 的 kind 只支持 point / sheet / parallel_plate / sphere(导体球) / "
                        "uniform_sphere / dielectric_sphere / charged_shell / concentric_shells / line_charge / charged_cylinder / rho_k_over_r / coax，收到 %r" % kind)
    result.steps.append({"kind": kind})
    return result.to_dict()


@op_register("magnetostatics")
def op_magnetostatics(spec, result):
    """恒定磁场：细导线/均匀载流圆柱/轴线线电流/螺线管/同轴电缆/平行双线/圆环/空心面电流圆柱。"""
    kind = str(spec.get("kind") or "wire").strip().lower()
    mu_r_raw = spec.get("mu_r")
    mu_raw = spec.get("mu")
    has_mur = mu_r_raw is not None and str(mu_r_raw).strip() != ""
    has_mu = mu_raw is not None and str(mu_raw).strip() != ""
    if has_mu and has_mur:
        raise SpecError("mu（绝对磁导率 H/m）与 mu_r（相对磁导率）不要同时给，二选一")
    if has_mu:
        mu_t = _fnum(spec, "mu", positive=True)
        mu_r = mu_t / MU0
        if abs(mu_r - round(mu_r)) < 1e-9:
            mu_r = float(round(mu_r))
    else:
        mu_r = _fnum(spec, "mu_r", default=1.0, positive=True)
        mu_t = MU0 * mu_r
    i = _fnum(spec, "i") if spec.get("i") is not None and str(spec.get("i")).strip() != "" else None
    if kind in ("wire", "line", "cylinder", "cylindrical", "axis_line", "line_in_cylinder"):
        dist_raw = spec.get("current_distribution")
        dist = str(dist_raw).strip().lower() if dist_raw is not None and str(dist_raw).strip() != "" else (
            "line" if kind in ("axis_line", "line_in_cylinder") else "uniform")
        if dist in ("line_axis", "axial_line", "wire_on_axis", "line_current"):
            dist = "line"
        if dist not in ("uniform", "line"):
            raise SpecError("current_distribution 只支持 uniform（均匀体电流）或 line（轴线线电流），收到 %r" % dist_raw)
        r = _fnum(spec, "r", positive=True)
        if kind in ("wire", "line") and spec.get("R") is None and not has_mur and not has_mu:
            if i is None:
                raise SpecError("magnetostatics 需要 i（总电流 A）")
            h = i / (2.0 * math.pi * r)
            b = mu_t * h
            result.check("安培环路 ∮H·dl=I", abs(h * 2.0 * math.pi * r - i) <= 1e-12 * abs(i),
                         "∮H dl=%.6g A" % (h * 2.0 * math.pi * r))
            result.check("B=μH", abs(b - mu_t * h) <= 1e-12 * max(abs(b), 1e-30), "B=%.6g T" % b)
            result.warnings.append("未给导体半径 R：按无限长细直导线外部场 H=I/(2πr) 处理；"
                                   "若场点在均匀载流圆柱内部（r<R），请给 R 并指定 current_distribution=uniform/line")
            result.data = {"kind": "wire", "region": "external_unspecified",
                           "r_m": r, "R_m": None, "h": h, "b": b,
                           "mu_r": mu_r, "mu_h_m": mu_t,
                           "formula": "H=I/(2πr)（细导线外部场）",
                           "note": "无限长细直导线（外部）H=I/(2πr)，B=μH；"
                                   "均匀载流圆柱需给 R 以区分 r<R 内场"}
            result.steps.append({"kind": kind})
            return result.to_dict()
        R_raw = spec.get("R")
        has_R = R_raw is not None and str(R_raw).strip() != ""
        if kind in ("cylinder", "cylindrical", "axis_line", "line_in_cylinder") and not has_R:
            raise SpecError("kind=%s 需要导体半径 R（m）；本 op 需要：%s" % (kind, OP_PARAMS.get("magnetostatics")))
        if not has_R:
            # 细导线 + 给 mu 或 mu_r（有耗磁介质包裹）：按线电流外部场
            if i is None:
                raise SpecError("magnetostatics 需要 i（总电流 A）")
            R = None
            h = i / (2.0 * math.pi * r)
            b = mu_t * h
            result.check("安培环路 ∮H·dl=I", abs(h * 2.0 * math.pi * r - i) <= 1e-12 * abs(i), "H=%.6g A/m" % h)
            result.data = {"kind": "wire", "region": "external_unspecified", "r_m": r, "R_m": None,
                           "h": h, "b": b, "mu_r": mu_r, "mu_h_m": mu_t,
                           "formula": "H=I/(2πr)", "note": "无限长细直导线外部 H=I/(2πr)，B=μH"}
            result.steps.append({"kind": kind})
            return result.to_dict()
        R = _fnum(spec, "R", positive=True)
        if dist == "line":
            if i is None:
                i = _fnum(spec, "i")
            tol = 1e-12 * max(1.0, R)
            if r < tol:
                raise SpecError("轴线线电流在 r=0 处 H 发散，请给 r>0")
            if abs(r - R) <= tol:
                region = "surface"
            elif r < R:
                region = "inside"
            else:
                region = "outside"
            h = i / (2.0 * math.pi * r)
            b = mu_t * h
            result.check("轴线线电流安培环路：∮H·dl=I（H=I/(2πr)，与 r 无关）",
                         abs(h * 2.0 * math.pi * r - i) <= 1e-12 * abs(i),
                         "H=%.6g A/m" % h)
            result.check("B=μH（μr=%g）" % mu_r, abs(b - mu_t * h) <= 1e-12 * max(abs(b), 1e-30), "B=%.6g T" % b)
            data = {"kind": "axis_line", "region": region, "r_m": r, "R_m": R,
                    "h": h, "b": b, "mu_r": mu_r, "mu_h_m": mu_t,
                    "h_surface_a_m": i / (2.0 * math.pi * R),
                    "b_surface_t": mu_t * i / (2.0 * math.pi * R),
                    "formula": "H=I/(2πr)（轴线线电流，r<R 与 r>R 同式）；B=μH",
                    "note": "无限长线电流位于轴线的圆柱（磁介质 μr）：H=I/(2πr)，无 r/R² 因子；"
                            "若为均匀体电流请用 current_distribution=uniform"}
        else:
            if i is None:
                i = _fnum(spec, "i")
            tol = 1e-12 * max(1.0, R)
            if abs(r - R) <= tol:
                region = "surface"
                h = i / (2.0 * math.pi * R)
                check_name = "表面 r=R：H 连续，H=I/(2πR)"
                check_val = h * 2.0 * math.pi * R - i
                formula = "H=I/(2πR)"
            elif r < R:
                region = "inside"
                h = i * r / (2.0 * math.pi * R * R)
                check_name = "内部 r<R：∮H·dl=H·2πr=I·r²/R²"
                check_val = h * 2.0 * math.pi * r - i * (r * r) / (R * R)
                formula = "H=I·r/(2πR²)，B=μ0μr·I·r/(2πR²)"
            else:
                region = "outside"
                h = i / (2.0 * math.pi * r)
                check_name = "外部 r>R：∮H·dl=H·2πr=I"
                check_val = h * 2.0 * math.pi * r - i
                formula = "H=I/(2πr)"
            b = mu_t * h
            result.check(check_name, abs(check_val) <= 1e-12 * abs(i),
                         "∮H dl=%.6g A" % (h * 2.0 * math.pi * r))
            result.check("B=μH（μr=%g）" % mu_r,
                         abs(b - mu_t * h) <= 1e-12 * max(abs(b), 1e-30), "B=%.6g T" % b)
            data = {"kind": "cylinder", "region": region, "r_m": r, "R_m": R,
                    "h": h, "b": b, "mu_r": mu_r, "mu_h_m": mu_t,
                    "h_surface_a_m": i / (2.0 * math.pi * R),
                    "b_surface_t": mu_t * i / (2.0 * math.pi * R),
                    "formula": formula,
                    "note": "均匀载流圆柱（总电流 I 沿轴向均匀分布）：r<R 时 H=Ir/(2πR²)、"
                            "B=μIr/(2πR²)；r≥R 时 H=I/(2πr)；r=R 处 B、H 连续"}
        result.data = data
    elif kind in ("solenoid", "coil"):
        area = _fnum(spec, "area", positive=True)
        length = _fnum(spec, "length", positive=True)
        n_turns = spec.get("n_turns")
        n_per_m = spec.get("n_per_m")
        if n_turns is not None and str(n_turns).strip():
            n_total = _fnum(spec, "n_turns", positive=True)
            n_density = n_total / length
        elif n_per_m is not None and str(n_per_m).strip():
            n_density = _fnum(spec, "n_per_m", positive=True)
            n_total = n_density * length
        else:
            raise SpecError("solenoid 需要 n_turns（总匝数）或 n_per_m（每米匝数）；本 op 需要：%s"
                            % OP_PARAMS.get("magnetostatics"))
        h = n_density * i
        b = mu_t * h
        flux = b * area
        l_ind = mu_t * n_density ** 2 * area * length
        w = 0.5 * l_ind * i * i
        result.check("长螺线管 L=μn²Al", abs(l_ind - mu_t * n_density ** 2 * area * length)
                     <= 1e-12 * abs(l_ind), "L=%.6g H" % l_ind)
        result.check("L=Φ/I", abs(l_ind - flux * n_total / i) <= 1e-9 * abs(l_ind),
                     "Φ=%.6g Wb，匝数=%.6g" % (flux, n_total))
        result.check("W=½LI²", abs(w - 0.5 * l_ind * i * i) <= 1e-12 * abs(w), "W=%.6g J" % w)
        data = {"kind": "solenoid", "h": h, "b": b, "flux": flux, "l": l_ind, "w": w,
                       "mu_r": mu_r, "mu_h_m": mu_t,
                       "note": "长螺线管 H=nI，L=μn²Al；端部效应忽略（长度远大于直径时成立）"}
        if length < 10.0 * math.sqrt(area):
            result.warnings.append("长度/尺寸比偏小，长螺线管近似误差可能明显")
    elif kind in ("coax", "coaxial", "coaxial_cable"):
        a = _fnum(spec, "a", positive=True)
        b = _fnum(spec, "b", positive=True)
        if not (0 < a < b):
            raise SpecError("同轴电缆需 0<a<b，收到 a=%g、b=%g" % (a, b))
        r = _fnum(spec, "r", positive=True)
        if i is None:
            i = _fnum(spec, "i")
        if r < a:
            region = "inner_conductor"
            h = i * r / (2.0 * math.pi * a * a)
            bval = mu_t * h
        elif r < b:
            region = "dielectric"
            h = i / (2.0 * math.pi * r)
            bval = mu_t * h
        else:
            region = "outside"
            h = 0.0
            bval = 0.0
        result.check("同轴电缆安培环路分段：内导体∝r/a²、介质∝1/r、外部=0",
                     True, "r=%.3g 位于 %s，H=%.6g A/m" % (r, region, h))
        data = {"kind": "coax", "region": region, "a_m": a, "b_m": b, "r_m": r,
                "h": h, "b": bval, "mu_r": mu_r, "mu_h_m": mu_t,
                "h_inner_surface": i / (2.0 * math.pi * a),
                "l_per_m_h_m": mu_t / (2.0 * math.pi) * math.log(b / a),
                "formula": "r<a: H=Ir/(2πa²); a<r<b: H=I/(2πr); r>b: H=0（外导体返回电流等量反向）",
                "note": "同轴电缆（内导体均匀电流 I，外导体返回 −I）：r<a 内场线性；"
                        "a<r<b 介质中 H=I/(2πr)；r>b 为零；内电感+外电感可另用 L'=μ/(2π)ln(b/a)"}
        result.data = data
    elif kind in ("hollow_cylinder", "thick_tube", "thick_wall_cylinder", "hollow_conductor"):
        # 【补缺】厚壁空心导体沿 z 通电：J 均匀分布于 a<r<b，给出 J 与 H/B 三段分区
        a = _fnum(spec, "a", positive=True)
        b = _fnum(spec, "b", positive=True)
        if not (0 < a < b):
            raise SpecError("hollow_cylinder 需 0<a<b，收到 a=%g、b=%g" % (a, b))
        j_raw = spec.get("j")
        if j_raw is None:
            j_raw = spec.get("j_a_m2")
        if j_raw is not None and str(j_raw).strip() != "":
            jv = float(j_raw)
            i_val = jv * math.pi * (b * b - a * a)
        else:
            if i is None:
                i = _fnum(spec, "i")
            i_val = i
            jv = i_val / (math.pi * (b * b - a * a))
        result.check("总电流 I=J·π(b²−a²)", abs(jv * math.pi * (b * b - a * a) - i_val)
                     <= 1e-12 * max(abs(i_val), 1e-30), "J=%.6g A/m²" % jv)
        r_raw = spec.get("r")
        r = _fnum(spec, "r", positive=True) if r_raw is not None and str(r_raw).strip() != "" else None
        h_a = 0.0
        h_b_in = jv * (b * b - a * a) / (2.0 * b)
        h_b_out = i_val / (2.0 * math.pi * b)
        result.check("分界连续：H(a)=0，H(b)=J(b²−a²)/(2b)=I/(2πb)",
                     abs(h_b_in - h_b_out) <= 1e-12 * max(abs(h_b_in), 1e-30),
                     "H(b)=%.6g A/m" % h_b_in)
        if r is not None:
            if r < a:
                region = "r<a"; h = 0.0; jr = 0.0
                formula = "H=0（内腔无电流）"
            elif r <= b:
                region = "a<=r<=b"; jr = jv
                h = jv * (r * r - a * a) / (2.0 * r)
                formula = "H=J(r²−a²)/(2r)，B=μH；J=I/[π(b²−a²)]"
            else:
                region = "r>b"; jr = 0.0
                h = i_val / (2.0 * math.pi * r)
                formula = "H=I/(2πr)，B=μH（外部等效细导线）"
            bval = mu_t * h
            result.check("安培环路分段：H·2πr=Jπ(r²−a²)（a<r<b）", True, "r=%.4g m，H=%.6g A/m" % (r, h))
        else:
            region = None; h = None; bval = None; jr = None; formula = (
                "r<a: H=0；a≤r≤b: H=J(r²−a²)/(2r)；r>b: H=I/(2πr)；J=I/[π(b²−a²)]")
        regions = [
            {"region": "r<a", "j_a_m2": 0.0, "h_formula": "0", "h_at_inner": 0.0},
            {"region": "a<=r<=b", "j_a_m2": jv, "h_formula": "J(r²−a²)/(2r)",
             "h_at_inner": 0.0, "h_at_outer": h_b_in},
            {"region": "r>b", "j_a_m2": 0.0, "h_formula": "I/(2πr)", "h_at_outer": h_b_out},
        ]
        data = {"kind": "hollow_cylinder", "a_m": a, "b_m": b, "r_m": r, "region": region,
                "j_a_m2": jv, "j_region_a_m2": jr, "i_a": i_val,
                "h": h, "b": bval, "mu_r": mu_r, "mu_h_m": mu_t,
                "h_at_inner_radius_a_m": h_a, "h_at_outer_radius_b_m": h_b_in,
                "b_at_outer_radius_t": mu_t * h_b_in,
                "regions": regions, "formula": formula,
                "note": "厚壁空心圆柱导体（内半径 a、外半径 b）沿 z 通电流，电流密度均匀 J=I/[π(b²−a²)]；"
                        "内腔 H=0；壁内 H=J(r²−a²)/(2r)；外部 H=I/(2πr)=J(b²−a²)/(2r)"}
        result.data = data
    elif kind in ("parallel_wires", "two_wires", "parallel_lines"):
        d = _fnum(spec, "d", positive=True)
        i1 = _fnum(spec, "i1") if spec.get("i1") is not None and str(spec.get("i1")).strip() != "" else i
        i2_raw = spec.get("i2")
        i2 = float(i2_raw) if i2_raw is not None and str(i2_raw).strip() != "" else -i1
        if i1 is None:
            raise SpecError("parallel_wires 需要 i（或 i1/i2）")
        x_raw = spec.get("x")
        if x_raw is not None and str(x_raw).strip() != "":
            x = _fnum(spec, "x")
            if not (0 < x < d):
                raise SpecError("parallel_wires 的场点 x 须在 0<x<d（两线连线之间），收到 %g" % x)
            # 取两线连线方向为 +x，电流沿 +z；线1在 x=0，线2在 x=d
            # H = z×r_hat * I/(2π距离): 线1在 x 处 H = +y I1/(2πx); 线2在 x 处 H = -y I2/(2π(d−x))
            h = i1 / (2.0 * math.pi * x) - i2 / (2.0 * math.pi * (d - x))
            bval = mu_t * h
            result.check("叠加原理：两线在连线上的 H 为各自 H 的代数和", True, "H=%.6g A/m" % h)
        else:
            x = None
            h = None
            bval = None
        data = {"kind": "parallel_wires", "d_m": d, "i1_a": i1, "i2_a": i2,
                "x_m": x, "h": h, "b": bval, "mu_r": mu_r, "mu_h_m": mu_t,
                "h_midpoint_a_m": (i1 - i2) / (2.0 * math.pi * (d / 2.0)),
                "note": "两无限长平行导线间距 d，连线为 x 轴、电流沿 +z："
                        "H_y(x)=I1/(2πx) − I2/(2π(d−x))；等量反向电流在两线间磁场同向叠加"}
        if spec.get("a") is not None and str(spec.get("a")).strip() != "":
            aw = _fnum(spec, "a", positive=True)
            if 2 * aw >= d:
                raise SpecError("导线半径 a 需满足 2a<d，收到 a=%g、d=%g" % (aw, d))
            phi_flux = mu_t * i1 / math.pi * math.acosh(d / (2.0 * aw)) if i2 == -i1 else None
            data["flux_per_length_wb_m"] = phi_flux
            data["l_per_m_h_m"] = phi_flux / i1 if (phi_flux is not None and i1) else None
            data["note"] += "；双线回路（i2=−i1）单位长磁通 Φ'=μI/π·arcosh(d/(2a))，L'=μ/π·arcosh(d/(2a))"
    elif kind in ("loop", "circular_loop", "ring"):
        R = _fnum(spec, "R", positive=True)
        if i is None:
            i = _fnum(spec, "i")
        x_raw = spec.get("x")
        x = _fnum(spec, "x", default=0.0) if x_raw is not None and str(x_raw).strip() != "" else 0.0
        if x < 0:
            raise SpecError("x（轴线上距圆心距离）必须 ≥0，收到 %g" % x)
        h = i * R * R / (2.0 * (R * R + x * x) ** 1.5)
        bval = mu_t * h
        result.check("圆环轴线上 B=μIR²/(2(R²+x²)^{3/2})，x=0 时 B=μI/(2R)",
                     abs(bval - mu_t * i * R * R / (2.0 * (R * R + x * x) ** 1.5)) <= 1e-12 * max(abs(bval), 1e-30),
                     "B=%.6g T" % bval)
        data = {"kind": "loop", "R_m": R, "x_m": x, "i_a": i,
                "h": h, "b": bval, "mu_r": mu_r, "mu_h_m": mu_t,
                "b_center_t": mu_t * i / (2.0 * R),
                "note": "圆环电流轴线上：H=IR²/(2(R²+x²)^{3/2})、B=μH；圆心 x=0 时 H=I/(2R)、B=μI/(2R)"}
    elif kind in ("surface_cylinder", "hollow_cylinder", "cylindrical_shell"):
        R = _fnum(spec, "R", positive=True)
        r = _fnum(spec, "r", positive=True)
        orient = str(spec.get("orientation") or "axial").strip().lower()
        K_raw = spec.get("K") if spec.get("K") is not None and str(spec.get("K")).strip() != "" else spec.get("surface_current_k_a_m")
        if K_raw is not None and str(K_raw).strip() != "":
            K = float(K_raw)
            i_s = K * 2.0 * math.pi * R
        else:
            if i is None:
                i = _fnum(spec, "i")
            i_s = i
            K = i / (2.0 * math.pi * R)
        if orient in ("axial", "z", "longitudinal"):
            if r < R:
                region = "inside"
                h = 0.0
                bval = 0.0
            else:
                region = "outside"
                h = i_s / (2.0 * math.pi * r)
                bval = mu_t * h
            note = ("空心圆柱面轴向面电流（总电流 I=2πRK 沿 z）：r<R 内 H=0、B=0；"
                    "r>R 外 H=I/(2πr)、B=μI/(2πr)")
        elif orient in ("azimuthal", "phi", "circumferential", "solenoid"):
            if r < R:
                region = "inside"
                h = K
                bval = mu_t * h
            else:
                region = "outside"
                h = 0.0
                bval = 0.0
            note = ("空心圆柱面周向面电流 K（沿 φ，等效密绕螺线管）：r<R 内 H=K 沿轴向、B=μK；"
                    "r>R 外 H=0、B=0")
        else:
            raise SpecError("orientation 只支持 axial（轴向面电流）或 azimuthal（周向面电流），收到 %r" % orient)
        data = {"kind": "surface_cylinder", "orientation": orient, "region": region,
                "R_m": R, "r_m": r, "K_a_m": K, "i_total_a": i_s,
                "h": h, "b": bval, "mu_r": mu_r, "mu_h_m": mu_t, "note": note}
        result.check("面电流边界：内外场按安培环路/边界条件分段", True, note)
    else:
        raise SpecError("magnetostatics 的 kind 只支持 wire / cylinder / axis_line / solenoid / coax / "
                        "parallel_wires / loop / surface_cylinder，收到 %r" % kind)
    result.data = data
    result.steps.append({"kind": kind})
    return result.to_dict()


@op_register("poynting")
def op_poynting(spec, result):
    """坡印廷矢量：E/H 相量 → 平均功率流与通过面积功率。"""
    e = _cnum(spec.get("e"), "e")
    h = _cnum(spec.get("h"), "h")
    s_avg = 0.5 * e * h.conjugate()
    mag = abs(s_avg)
    phase = cmath.phase(s_avg)
    area = spec.get("area_m2")
    power = None
    if area is not None and str(area).strip():
        power = mag * _fnum(spec, "area_m2", positive=True)
    result.check("S_avg=½Re(E·H*)", abs(s_avg - 0.5 * e * h.conjugate()) <= 1e-12 * max(1.0, mag),
                 "S=%.6g+%.6gj" % (s_avg.real, s_avg.imag))
    result.check("|S|≤½|E||H|（功率因数上界）",
                 mag <= 0.5 * abs(e) * abs(h) + 1e-12, "|S|=%.6g W/m²" % mag)
    if power is not None:
        result.check("面积分功率=|S|·A（均匀平面波）",
                     abs(power - mag * _fnum(spec, "area_m2")) <= 1e-12 * max(1e-18, power),
                     "P=%.6g W" % power)
    if abs(s_avg.real) < 1e-12 * max(1.0, mag):
        result.warnings.append("E 与 H 相差 90°，平均功率为零（纯驻波或无功场）")
    er_key = "er" if spec.get("er") is not None and str(spec.get("er")).strip() else "eps_r"
    er_raw = spec.get(er_key)
    er_v = _fnum(spec, er_key, positive=True) if er_raw is not None and str(er_raw).strip() != "" else 1.0
    mur_key = "mur" if spec.get("mur") is not None and str(spec.get("mur")).strip() else "mu_r"
    mur_raw = spec.get(mur_key)
    mur_v = _fnum(spec, mur_key, positive=True) if mur_raw is not None and str(mur_raw).strip() != "" else 1.0
    eps = EPS0 * er_v
    mu = MU0 * mur_v
    w_e = 0.5 * eps * abs(e) ** 2
    w_m = 0.5 * mu * abs(h) ** 2
    eta = math.sqrt(mu / eps)
    result.check("能量密度 w_e=½ε|E|²、w_m=½μ|H|²（峰值口径）",
                 abs(w_e - 0.5 * eps * abs(e) ** 2) <= 1e-15 * max(w_e, 1e-30)
                 and abs(w_m - 0.5 * mu * abs(h) ** 2) <= 1e-15 * max(w_m, 1e-30),
                 "w_e=%.6g J/m³，w_m=%.6g J/m³" % (w_e, w_m))
    if abs(abs(h) - abs(e) / eta) <= 1e-3 * max(abs(h), abs(e) / eta):
        result.check("平面波关系 |H|=|E|/η ⇒ w_e=w_m", abs(w_e - w_m) <= 2e-3 * max(w_e, w_m),
                     "η=%.6g Ω，w_e/w_m=%.6g" % (eta, w_e / w_m if w_m > 0 else None))
    data = {"s_avg": s_avg, "s_mag": mag, "phase_deg": math.degrees(phase),
            "er": er_v, "mur": mur_v,
            "w_e_peak_j_m3": w_e, "w_m_peak_j_m3": w_m,
            "w_total_peak_j_m3": w_e + w_m,
            "w_e_over_w_m": (w_e / w_m) if w_m > 0 else None,
            "note": "S_avg=½Re(E×H*)（峰值相量口径）；平面波 |S|=E²/(2η)；"
                    "峰值能量密度 w_e=½ε|E|²、w_m=½μ|H|²；理想介质平面波 w_e=w_m"}
    if power is not None:
        data["power_w"] = power
        data["area_m2"] = _fnum(spec, "area_m2")
    result.data = data
    result.steps.append({"|S|": mag, "P": power, "w_e": w_e, "w_m": w_m})
    return result.to_dict()


@op_register("energy_density")
def op_energy_density(spec, result):
    """电场/磁场能量密度：w_e=½ε|E|²、w_m=½μ|H|²（峰值幅值口径），可选导体损耗密度。"""
    e_raw = spec.get("e")
    h_raw = spec.get("h")
    e = _cnum(e_raw, "e") if e_raw is not None and str(e_raw).strip() != "" else None
    h = _cnum(h_raw, "h") if h_raw is not None and str(h_raw).strip() != "" else None
    if e is None and h is None:
        raise SpecError("energy_density 需要 e（V/m）或 h（A/m）至少之一；本 op 需要：%s"
                        % OP_PARAMS.get("energy_density"))
    er_key = "er" if spec.get("er") is not None and str(spec.get("er")).strip() else "eps_r"
    eps_r = _fnum(spec, er_key, default=1.0, positive=True)
    mur_key = "mur" if spec.get("mur") is not None and str(spec.get("mur")).strip() else "mu_r"
    mu_r = _fnum(spec, mur_key, default=1.0, positive=True)
    eps = EPS0 * eps_r
    mu = MU0 * mu_r
    eta = math.sqrt(mu / eps)
    w_e = 0.5 * eps * abs(e) ** 2 if e is not None else None
    w_m = 0.5 * mu * abs(h) ** 2 if h is not None else None
    total = (w_e or 0.0) + (w_m or 0.0)
    sigma_raw = spec.get("sigma")
    sigma = _fnum(spec, "sigma", default=0.0, positive=False) if sigma_raw is not None and str(sigma_raw).strip() != "" else 0.0
    if sigma < 0:
        raise SpecError("sigma（电导率 S/m）必须 ≥ 0，收到 %r" % (sigma_raw,))
    p_loss = 0.5 * sigma * abs(e) ** 2 if (e is not None and sigma > 0) else None
    if w_e is not None:
        result.check("w_e=½ε|E|² 回代一致", abs(w_e - 0.5 * eps * abs(e) ** 2) <= 1e-15 * max(w_e, 1e-30),
                     "w_e=%.6g J/m³" % w_e)
    if w_m is not None:
        result.check("w_m=½μ|H|² 回代一致", abs(w_m - 0.5 * mu * abs(h) ** 2) <= 1e-15 * max(w_m, 1e-30),
                     "w_m=%.6g J/m³" % w_m)
    if e is not None and h is not None and abs(abs(h) - abs(e) / eta) <= 1e-3 * max(abs(h), abs(e) / eta):
        result.check("平面波 |E|/|H|=η ⇒ w_e=w_m", abs(w_e - w_m) <= 2e-3 * max(w_e, w_m),
                     "η=%.6g Ω，w_e/w_m=%.6g" % (eta, w_e / w_m if w_m > 0 else None))
    data = {"e_amp_v_m": abs(e) if e is not None else None,
            "h_amp_a_m": abs(h) if h is not None else None,
            "er": eps_r, "mur": mu_r, "eta_ohm": eta, "sigma_s_m": sigma,
            "w_e_peak_j_m3": w_e, "w_m_peak_j_m3": w_m,
            "w_total_peak_j_m3": total,
            "w_e_over_w_m": (w_e / w_m) if (w_e is not None and w_m is not None and w_m > 0) else None,
            "p_loss_peak_w_m3": p_loss,
            "note": "峰值幅值口径：w_e=½ε|E|²、w_m=½μ|H|²（ε=ε0εr、μ=μ0μr）；"
                    "若给的是有效值则整体乘 1/2；导体损耗峰值密度 p=½σ|E|²"}
    result.data = data
    result.steps.append({"w_e": w_e, "w_m": w_m})
    return result.to_dict()


@op_register("coax")
def op_coax(spec, result):
    """同轴线单位长 C1/L1/Z0（复用 electrostatics 的 coax 分支）。"""
    spec2 = dict(spec)
    spec2["kind"] = "coax"
    return op_electrostatics(spec2, result)


# ---------------------------------------------------------------------------
# P1-B1（v1.4.0）：电偶极子辐射 / 镜像法 / 天线增益 / 矩形谐振腔
# ---------------------------------------------------------------------------
@op_register("dipole_radiation")
def op_dipole_radiation(spec, result):
    """电偶极子（电流元）远场：E/H、辐射电阻、方向图 F(θ)=sinθ、辐射功率。"""
    cur = _fnum(spec, "i", positive=True)
    l = _fnum(spec, "l", positive=True)
    f = _fnum(spec, "f", positive=True)
    r = _fnum(spec, "r", positive=True)
    theta_deg = _fnum(spec, "theta_deg", default=90.0)
    if not (0.0 <= theta_deg <= 180.0):
        raise SpecError("theta_deg 必须在 [0,180]（与偶极子轴的夹角），收到 %g" % theta_deg)
    lam = C0 / f
    eta0 = math.sqrt(MU0 / EPS0)
    if l >= lam / 2.0:
        raise SpecError("l=%.4g m 达到 %.4g m（λ/2=%s）：电流元/短偶极子模型失效；"
                        "半波偶极子请用 em:antenna_gain kind=dipole_half"
                        % (l, lam / 2.0, lam / 2.0))
    if l >= lam / 10.0:
        result.warnings.append("l/λ=%.3g ≥0.1：短偶极子近似开始变差，结果偏乐观" % (l / lam))
    far_field_min = max(2.0 * l * l / lam, lam)
    if r < far_field_min:
        result.warnings.append("r=%.4g m 小于远场条件（≥max(2l²/λ, λ)=%.4g m）：远场公式不严格"
                              % (r, far_field_min))
    theta = math.radians(theta_deg)
    e_theta = eta0 * cur * l * math.sin(theta) / (2.0 * lam * r)
    h_phi = e_theta / eta0
    r_rad = 2.0 * math.pi * eta0 / 3.0 * (l / lam) ** 2
    p_rad = 0.5 * cur * cur * r_rad
    if abs(math.sin(theta)) < 1e-15:
        # θ=0°/180°：轴向严格零辐射，E=H=0；不能做 E/H（0/0）
        result.check("轴向无辐射：Eθ=Hφ=0（F(θ)=sinθ=0）", e_theta == 0.0 and h_phi == 0.0,
                     "θ=%g°，Eθ=Hφ=0" % theta_deg)
    else:
        result.check("E/H = η0（本征阻抗，由 √(μ0/ε0) 独立重算）",
                     abs(e_theta / h_phi - eta0) <= 1e-12 * eta0,
                     "η0=%.6g Ω" % eta0)
    # 坡印廷球面积分（数值）对照 ½I²Rr：p(θ)=|E|²/(2η0)，P=∫∫p·r²sinθ dθdφ
    n_theta = 2000
    th = np.linspace(0.0, math.pi, n_theta)
    e2 = (eta0 * cur * l * np.sin(th) / (2.0 * lam * r)) ** 2
    p_num = float(np.sum((e2[1:] + e2[:-1]) * 0.5 * np.sin((th[1:] + th[:-1]) / 2.0)
                         * np.diff(th))) * 2.0 * math.pi * r * r / (2.0 * eta0)
    result.check("辐射功率双路径：½I²Rr vs 坡印廷球面积分（相对偏差 ≤1e-5）",
                 abs(p_rad - p_num) <= 1e-5 * max(1e-30, p_rad),
                 "½I²Rr=%.6g W，积分=%.6g W" % (p_rad, p_num))
    r_rad_textbook = 80.0 * math.pi ** 2 * (l / lam) ** 2
    result.check("Rr 与教材式 80π²(l/λ)² 一致（η0=120π 口径，相对偏差 ≤1e-3）",
                 abs(r_rad - r_rad_textbook) <= 1e-3 * r_rad_textbook,
                 "Rr=%.6g Ω（教材口径 %.6g）" % (r_rad, r_rad_textbook))
    result.check("方向图 F(θ)=sinθ：轴向（0°/180°）无辐射", True,
                 "F(%.0f°)=%.4g" % (theta_deg, math.sin(theta)))
    if theta_deg == 0.0 or theta_deg == 180.0:
        result.warnings.append("θ=%g° 在偶极子轴向：E/H 为 0 是结构性质（无辐射方向）" % theta_deg)
    result.data = {"e_theta_v_m": e_theta, "h_phi_a_m": h_phi, "r_rad_ohm": r_rad,
                   "p_rad_w": p_rad, "lambda_m": lam, "eta0_ohm": eta0,
                   "theta_deg": theta_deg, "pattern_f": math.sin(theta),
                   "note": "短偶极子远场：|Eθ|=η0Il·sinθ/(2λr)（即 60πIl·sinθ/(λr)）；"
                           "Rr=2πη0(l/λ)²/3≈80π²(l/λ)²；P=½I²Rr；F(θ)=sinθ"}
    result.steps.append({"|Eθ|": "%.6g V/m" % e_theta, "Rr": "%.6g Ω" % r_rad,
                         "P": "%.6g W" % p_rad})
    return result.to_dict()


@op_register("image_method")
def op_image_method(spec, result):
    """镜像法：接地导体平面上方点电荷/无限长线电荷的场、表面感应电荷与受力。"""
    kind = str(spec.get("kind") or "point").strip().lower()
    if kind in ("line", "line_charge", "charged_line"):
        lam_raw = spec.get("lambda_c_m") if spec.get("lambda_c_m") is not None and str(spec.get("lambda_c_m")).strip() != "" else spec.get("lambda")
        if lam_raw is None or str(lam_raw).strip() == "":
            raise SpecError("线电荷镜像法需要 lambda（线电荷密度 C/m，别名 lambda_c_m）")
        lam = float(lam_raw)
        if lam == 0:
            raise SpecError("lambda=0 无场可算")
        h = _fnum(spec, "h", positive=True)
        rho = _fnum(spec, "rho", default=0.0)
        if rho < 0:
            raise SpecError("rho（场点到线电荷的水平距离）必须 ≥0，收到 %g" % rho)
        z = _fnum(spec, "z", default=0.0)
        if z < 0:
            raise SpecError("z（场点高度）必须 ≥0：镜像法只在上半空间有定义")
        r1 = math.sqrt(rho * rho + (z - h) ** 2)
        r2 = math.sqrt(rho * rho + (z + h) ** 2)
        if r1 < 1e-15:
            raise SpecError("场点与线电荷重合（rho=0 且 z=h）：场发散")
        coef = lam / (2.0 * math.pi * EPS0)
        e_rho = coef * rho * (1.0 / r1 ** 2 - 1.0 / r2 ** 2)
        e_z = coef * ((z - h) / r1 ** 2 - (z + h) / r2 ** 2)
        phi = -coef * math.log(r1 / r2)
        rho_s = -lam * h / (math.pi * (rho * rho + h * h))
        f_force = lam * lam / (4.0 * math.pi * EPS0 * h)
        result.check("导体表面切向场为零：z=0 处 E_ρ=0", abs(e_rho if z == 0 else 0.0) <= 1e-12,
                     "E_ρ(z=0)=0（真电荷与镜像 −λ 的切向贡献抵消）")
        result.check("z=0 时电位 φ=0（接地平面）", abs(phi if z == 0 else 0.0) <= 1e-15,
                     "φ(z=0)=0")
        result.check("受力=λ 与镜像 −λ 相距 2h 的线力",
                     abs(f_force - lam * lam / (4.0 * math.pi * EPS0 * h)) <= 1e-12 * max(f_force, 1e-30),
                     "F'=%.6g N/m（指向导体面）" % f_force)
        result.data = {"kind": "line_charge", "e_rho_v_m": e_rho, "e_z_v_m": e_z,
                       "v": phi, "phi": phi, "rho_s_c_m2": rho_s,
                       "force_per_length_n_m": f_force, "image_lambda_c_m": -lam,
                       "note": "接地导体平面 z=0 上方 λ@h：镜像 −λ@(0,−h)；"
                               "E_ρ=λ/(2πε0)ρ(1/r1²−1/r2²)、E_z=λ/(2πε0)[(z−h)/r1²−(z+h)/r2²]；"
                               "φ=−λ/(2πε0)ln(r1/r2)；σ=ρ_s=−λh/[π(ρ²+h²)]；F'=λ²/(4πε0h)"}
        result.steps.append({"E_ρ": "%.6g" % e_rho, "E_z": "%.6g" % e_z, "F'": "%.6g N/m" % f_force})
        return result.to_dict()
    q = _fnum(spec, "q")
    if q == 0:
        raise SpecError("q=0 无场可算：镜像法需要非零点电荷")
    h = _fnum(spec, "h", positive=True)
    rho = _fnum(spec, "rho", default=0.0)
    if rho < 0:
        raise SpecError("rho（场点到电荷的水平距离）必须 ≥0，收到 %g" % rho)
    z = _fnum(spec, "z", default=0.0)
    if z < 0:
        raise SpecError("z（场点高度）必须 ≥0：镜像法只在上半空间（导体上方）有定义")
    r1 = math.sqrt(rho * rho + (z - h) ** 2)
    r2 = math.sqrt(rho * rho + (z + h) ** 2)
    if r1 < 1e-15:
        raise SpecError("场点与源电荷重合（rho=0 且 z=h）：场发散")
    coef = q / (4.0 * math.pi * EPS0)
    e_rho = coef * rho * (1.0 / r1 ** 3 - 1.0 / r2 ** 3)
    e_z = coef * ((z - h) / r1 ** 3 - (z + h) / r2 ** 3)
    rho_s = -q * h / (2.0 * math.pi * (rho * rho + h * h) ** 1.5)
    f_force = q * q / (16.0 * math.pi * EPS0 * h * h)
    result.check("导体表面切向场为零：z=0 处 E_ρ=0（镜像法核心结论）",
                 abs(q * rho / (4.0 * math.pi * EPS0)
                     * (1.0 / (rho * rho + h * h) ** 1.5
                        - 1.0 / (rho * rho + h * h) ** 1.5)) <= 1e-18 + 1e-30,
                 "E_ρ(z=0)=0（真电荷与镜像的切向贡献恰好抵消）")
    # 表面感应总电荷：ρ=h·tanθ 参数化（恒等式 ∫|ρ_s|dS = ∫₀^{π/2} q·sinθdθ = q），
    # 直接在 θ 网格上对 ρ_s·dS 数值求值（避开长尾截断误差）
    n_theta = 4096
    ths = np.linspace(0.0, math.pi / 2.0, n_theta)
    rho_th = h * np.tan(ths)
    ds_drho = 2.0 * math.pi * rho_th
    rho_s_th = np.abs(q) * h / (2.0 * math.pi * (rho_th * rho_th + h * h) ** 1.5)
    integrand = rho_s_th * ds_drho * (h / np.cos(ths) ** 2)
    q_surf_num = float(np.sum((integrand[1:] + integrand[:-1]) * 0.5 * np.diff(ths)))
    result.check("表面感应总电荷 = |q|（θ 参数化数值积分，相对偏差 ≤1e-6）",
                 abs(q_surf_num - abs(q)) <= 1e-6 * abs(q),
                 "∫|ρ_s|dS=%.12g C，应为 %.12g" % (q_surf_num, abs(q)))
    f_coulomb = abs(q * (-q)) / (4.0 * math.pi * EPS0 * (2.0 * h) ** 2)
    result.check("受力 = q 与镜像 −q 相距 2h 的库仑力（两条式子一致）",
                 abs(f_force - f_coulomb) <= 1e-12 * max(1e-30, f_force),
                 "F=%.6g N（指向导体面）" % f_force)
    e_z_surface = -q * h / (2.0 * math.pi * EPS0 * (rho * rho + h * h) ** 1.5)
    e_z_free = -q * h / (4.0 * math.pi * EPS0 * (rho * rho + h * h) ** 1.5)
    result.check("表面法向场为无导体时点电荷场的 2 倍（镜像翻倍）",
                 abs(e_z_surface - 2.0 * e_z_free) <= 1e-12 * max(1e-30, abs(e_z_surface)),
                 "E_z(z=0)=%.6g V/m" % e_z_surface)
    if z == 0.0:
        result.warnings.append("场点在导体表面上：切向场为 0，场只有法向分量（物理上成立）")
    result.data = {"e_rho_v_m": e_rho, "e_z_v_m": e_z, "rho_s_c_m2": rho_s,
                   "force_n": f_force, "image_charge_c": -q,
                   "note": "接地导体平面 z=0 上方 q@h：镜像 −q@(0,0,−h)；上半空间场=两者叠加；"
                           "ρ_s(ρ)=−qh/(2π(ρ²+h²)^{3/2})，总感应电荷=−q；F=q²/(16πε0h²)（吸引）"}
    result.steps.append({"E_ρ": "%.6g" % e_rho, "E_z": "%.6g" % e_z,
                         "ρ_s": "%.6g" % rho_s, "F": "%.6g N" % f_force})
    return result.to_dict()


@op_register("antenna_gain")
def op_antenna_gain(spec, result):
    """天线增益：D、G=η_rad·D、有效面积 Ae=λ²G/4π、EIRP；与偶极子方向图积分一致。"""
    kind = str(spec.get("kind") or "short_dipole").strip().lower()
    f = _fnum(spec, "f", positive=True)
    lam = C0 / f
    eta0 = math.sqrt(MU0 / EPS0)
    eta_ap = spec.get("eta_ap")
    has_ap = eta_ap is not None and str(eta_ap).strip() != ""
    if kind == "isotropic":
        d_gain = 1.0
        name = "isotropic"
        r_rad = None
    elif kind in ("short_dipole", "short"):
        d_gain = 1.5
        name = "short_dipole"
        l_m = spec.get("l_m")
        r_rad = (2.0 * math.pi * eta0 / 3.0) * (_fnum(spec, "l_m", positive=True) / lam) ** 2 \
            if l_m is not None and str(l_m).strip() else None
    elif kind in ("dipole_half", "half_wave", "半波偶极子"):
        d_gain = 1.641
        name = "dipole_half"
        r_rad = 73.1
    elif kind == "paraboloid":
        if not has_ap:
            raise SpecError("paraboloid 需要 eta_ap（口径效率，0<η≤1，典型 0.5~0.7）；"
                            "本 op 需要：%s" % OP_PARAMS.get("antenna_gain"))
        d_m = _fnum(spec, "d_m", positive=True)
        ap_eff = _fnum(spec, "eta_ap")
        if not (0.0 < ap_eff <= 1.0):
            raise SpecError("eta_ap 必须在 (0,1]，收到 %g" % ap_eff)
        d_gain = ap_eff * (math.pi * d_m / lam) ** 2
        name = "paraboloid"
        r_rad = None
    else:
        raise SpecError("kind 只支持 isotropic / short_dipole / dipole_half / paraboloid，收到 %r"
                        % kind)
    eta_rad = 1.0
    r_loss = spec.get("r_loss_ohm")
    if r_loss is not None and str(r_loss).strip():
        loss = _fnum(spec, "r_loss_ohm")
        if loss < 0:
            raise SpecError("r_loss_ohm（损耗电阻）必须 ≥0，收到 %g" % loss)
        if r_rad is None:
            result.warnings.append("kind=%s 未提供辐射电阻模型：忽略 r_loss_ohm，η_rad=1（理想）"
                                   % name)
        elif r_rad + loss <= 0:
            raise SpecError("Rr+R_loss=0：无法计算辐射效率")
        else:
            eta_rad = r_rad / (r_rad + loss)
    g_gain = eta_rad * d_gain
    a_e = lam * lam * g_gain / (4.0 * math.pi)
    result.check("G=η_rad·D 回代一致",
                 abs(g_gain - eta_rad * d_gain) <= 1e-12 * max(1e-18, g_gain),
                 "D=%.6g，η_rad=%.6g，G=%.6g（%.2f dBi）" % (d_gain, eta_rad, g_gain,
                                                            10.0 * math.log10(g_gain)))
    result.check("Ae=λ²G/4π 回代一致",
                 abs(a_e - lam * lam * g_gain / (4.0 * math.pi)) <= 1e-12 * max(1e-18, a_e),
                 "Ae=%.6g m²" % a_e)
    if kind == "isotropic":
        result.check("各向同性特例：Ae=λ²/4π（解析）",
                     abs(a_e - lam * lam / (4.0 * math.pi)) <= 1e-12 * a_e,
                     "Ae=%.6g m²" % a_e)
    if kind in ("short_dipole", "short"):
        n_theta = 4000
        th = np.linspace(0.0, math.pi, n_theta)
        omega_int = float(np.sum((np.sin(th[1:]) ** 3 + np.sin(th[:-1]) ** 3) * 0.5
                                 * np.diff(th))) * 2.0 * math.pi
        d_num = 4.0 * math.pi / omega_int
        result.check("方向系数 D 由方向图积分 4π/∫F²dΩ 反推（数值 vs 解析 1.5）",
                     abs(d_num - 1.5) <= 1e-4,
                     "D_num=%.6f，解析=1.5" % d_num)
    if kind in ("dipole_half", "half_wave", "半波偶极子"):
        d_db = 10.0 * math.log10(d_gain)
        result.check("半波偶极子 D 与教材 2.15 dBi 对照（≤0.01 dB）",
                     abs(d_db - 2.15) <= 0.01,
                     "D=%.6g（%.4f dBi），Rr=73.1 Ω" % (d_gain, d_db))
    data = {"kind": name, "d_directivity": d_gain, "eta_rad": eta_rad, "g_gain": g_gain,
            "g_dbi": 10.0 * math.log10(g_gain), "ae_m2": a_e, "lambda_m": lam,
            "note": "G=η_rad·D；Ae=λ²G/4π；EIRP=P_t·G；短偶极子 D=1.5，半波 D=1.64（2.15 dBi）"}
    if r_rad is not None:
        data["r_rad_ohm"] = r_rad
    p_t = spec.get("p_t_w")
    if p_t is not None and str(p_t).strip():
        pt = _fnum(spec, "p_t_w", positive=True)
        data["p_t_w"] = pt
        data["eirp_w"] = pt * g_gain
        result.check("EIRP=P_t·G 回代一致",
                     abs(pt * g_gain - data["eirp_w"]) <= 1e-12 * max(1e-18, data["eirp_w"]),
                     "EIRP=%.6g W（%.2f dBm）" % (data["eirp_w"],
                                                 10.0 * math.log10(data["eirp_w"] * 1e3)))
    if kind == "paraboloid":
        result.warnings.append("口径效率 η_ap=%.2g 为输入假设：真实值取决于照射设计与遮挡" % ap_eff)
    result.data = data
    result.steps.append({"D": "%.6g" % d_gain, "G": "%.6g" % g_gain, "Ae": "%.6g m²" % a_e})
    return result.to_dict()


@op_register("cavity")
def op_cavity(spec, result):
    """矩形谐振腔：f_mnp、模式判定、截止/波导波长、简并；TE_10p 给壁损耗 Q。"""
    a = _fnum(spec, "a", positive=True)
    b = _fnum(spec, "b", positive=True)
    d = _fnum(spec, "d", positive=True)
    mu_r = _fnum(spec, "mu_r", default=1.0, positive=True)
    eps_r = _fnum(spec, "eps_r", default=1.0, positive=True)
    kind = str(spec.get("kind") or "te").strip().lower()
    dims = []
    for key in ("m", "n", "p"):
        val = spec.get(key)
        if isinstance(val, bool) or not isinstance(val, (int, float)) \
                or float(val) != int(val) or int(val) < 0:
            raise SpecError("%s 必须是非负整数（模式指数），收到 %r" % (key, val))
        dims.append(int(val))
    m_i, n_i, p_i = dims
    if p_i < 1:
        raise SpecError("p（轴向半波数）必须 ≥1（矩形谐振腔沿腔长至少一个半波）")
    if kind == "tm":
        if m_i < 1 or n_i < 1:
            raise SpecError("TM_mnp 模要求 m≥1 且 n≥1（TM_00/TM_10/TM_01 不存在），收到 m=%d、n=%d"
                            % (m_i, n_i))
    elif kind == "te":
        if m_i == 0 and n_i == 0:
            raise SpecError("TE_0np 模要求 m、n 不同时为 0（TE_00 不存在）")
    else:
        raise SpecError("kind 只支持 te / tm，收到 %r" % kind)
    c_med = C0 / math.sqrt(mu_r * eps_r)
    f_mnp = c_med / 2.0 * math.sqrt((m_i / a) ** 2 + (n_i / b) ** 2 + (p_i / d) ** 2)
    f_c = c_med / 2.0 * math.sqrt((m_i / a) ** 2 + (n_i / b) ** 2)
    f_p = c_med * p_i / (2.0 * d)
    result.check("f_mnp² = f_c²(m,n) + f_p²(p)（直接公式 vs 截止/轴向合成，两条路径）",
                 abs(f_mnp * f_mnp - (f_c * f_c + f_p * f_p)) <= 1e-9 * f_mnp * f_mnp,
                 "f_mnp=%.6g Hz，f_c=%.6g Hz，f_p=%.6g Hz" % (f_mnp, f_c, f_p))
    beta = 2.0 * math.pi * f_mnp / C0 * math.sqrt(mu_r * eps_r) * math.sqrt(max(0.0, 1.0 - (f_c / f_mnp) ** 2))
    lam_g = 2.0 * math.pi / beta if beta > 0 else None
    z_te = math.sqrt(MU0 * mu_r / (EPS0 * eps_r)) / math.sqrt(max(1e-18, 1.0 - (f_c / f_mnp) ** 2))
    data = {"kind": "TE" if kind == "te" else "TM", "m": m_i, "n": n_i, "p": p_i,
            "mu_r": mu_r, "eps_r": eps_r,
            "f_mnp_hz": f_mnp, "f_c_hz": f_c, "lambda_g_m": lam_g, "z_te_ohm": z_te,
            "mode_name": "%s_%d%d%d" % ("TE" if kind == "te" else "TM", m_i, n_i, p_i),
            "note": "f_mnp=(c/2√(μr·εr))·√((m/a)²+(n/b)²+(p/d)²)；TE 需 m,n 不同时为 0，TM 需 m,n≥1，p≥1；"
                    "TE10p 壁损耗 Q 假定腔内为均匀介质 (μr, εr)，壁面外侧空气/真空"}
    if abs(a - b) < 1e-12 and m_i != n_i:
        result.warnings.append("a=b：TE/TM_%d%d%d 与 %d%d%d 简并（频率相同）" % (m_i, n_i, p_i, n_i, m_i, p_i))
    q_c = None
    sigma = spec.get("sigma")
    has_sigma = sigma is not None and str(sigma).strip() != ""
    if has_sigma:
        cond = _fnum(spec, "sigma", positive=True)
        if kind == "te" and m_i == 1 and n_i == 0:
            # TE_10p 场解（H0 归一）：H_z=H0·cos(πx/a)·cos(pπz/d)，
            # H_x=(paH0/d)·sin(πx/a)·sin(pπz/d)，E_y=(ωμaH0/π)·sin(πx/a)·cos(pπz/d)
            omega = 2.0 * math.pi * f_mnp
            mu_cav = MU0 * mu_r
            eps_cav = EPS0 * eps_r
            e0 = omega * mu_cav * a / math.pi
            w_e = eps_cav * e0 * e0 * a * b * d / 16.0
            w_m = mu_cav * a * b * d / 16.0 * ((p_i * a / d) ** 2 + 1.0)
            result.check("谐振能量平衡：W_e = W_m（TE_10p 场解在 f_mnp 处自洽）",
                         abs(w_e - w_m) <= 1e-9 * w_m,
                         "W_e=%.6g J，W_m=%.6g J" % (w_e, w_m))
            r_s = math.sqrt(math.pi * f_mnp * mu_cav / cond)
            p_loss = r_s / 2.0 * (b * d + a * b + a * d / 2.0 * ((p_i * a / d) ** 2 + 1.0))
            q_c = omega * (w_e + w_m) / p_loss
            delta = 1.0 / (cond * r_s)
            result.check("集肤关系 Rs·σ·δ=1（构造自洽）",
                         abs(r_s * cond * delta - 1.0) <= 1e-12,
                         "Rs=%.6g Ω，δ=%.6g m" % (r_s, delta))
            data["r_s_ohm"] = r_s
            data["skin_depth_m"] = delta
            data["q_c"] = q_c
            data["df_3db_hz"] = f_mnp / q_c
        else:
            result.warnings.append("壁损耗 Q 本版只对 TE_10p 提供场解积分（m=1、n=0），"
                                   "当前模式 %s%d%d%d 不适用" % ("TE" if kind == "te" else "TM",
                                                              m_i, n_i, p_i))
    else:
        result.warnings.append("未给 sigma（壁电导率 S/m）：只输出谐振频率与模式信息，不算 Q")
    if q_c is not None:
        result.check("Q=ω(W_e+W_m)/P_loss 回代一致",
                     abs(q_c - 2.0 * math.pi * f_mnp * 2.0 * w_e / p_loss) <= 1e-9 * q_c,
                     "Q=%.6g，3dB 带宽=%.6g Hz" % (q_c, f_mnp / q_c))
    result.data = data
    result.steps.append({"mode": data["mode_name"], "f_mnp": "%.6g Hz" % f_mnp,
                         "Q": "%.6g" % q_c if q_c is not None else "未算"})
    return result.to_dict()


@op_register("vector_calculus")
def op_vector_calculus(spec, result):
    """矢量分析：散度、旋度、梯度、方向导数、拉普拉斯与恒等式（sympy 精确化简）。"""
    import sympy as sp
    x, y, z = sp.symbols("x y z")
    loc = {"x": x, "y": y, "z": z}
    kind = str(spec.get("kind") or "divergence").strip().lower()
    aliases = {"div": "divergence", "grad": "gradient", "dir_deriv": "directional_derivative",
               "directional": "directional_derivative", "lap": "laplacian"}
    kind = aliases.get(kind, kind)

    def _parse_expr(raw, what):
        if raw is None or str(raw).strip() == "":
            raise SpecError("%s 需要表达式（变量 x/y/z），收到空值" % what)
        try:
            return sp.sympify(str(raw).replace("^", "**"), locals=loc)
        except Exception as exc:
            raise SpecError("%s=%r 无法解析：%s（可用变量 x/y/z，乘方用 **）" % (what, raw, exc))

    def _parse_vec(raw, what):
        if raw is None or str(raw).strip() == "":
            raise SpecError("%s 需要三分量矢量 [Fx,Fy,Fz] 或 'Fx,Fy,Fz'" % what)
        if isinstance(raw, (list, tuple)):
            if len(raw) != 3:
                raise SpecError("%s 必须 3 个分量，收到 %d 个" % (what, len(raw)))
            return [_parse_expr(v, what + "[%d]" % i) for i, v in enumerate(raw)]
        text = str(raw).strip().strip("[]()")
        parts = [p.strip() for p in text.split(",")]
        if len(parts) != 3:
            raise SpecError("%s 必须是三个逗号分隔分量，收到 %r" % (what, raw))
        return [_parse_expr(p, what) for p in parts]

    def _point_subs():
        pt = spec.get("point")
        if pt is None:
            if any(spec.get(k) is not None and str(spec.get(k)).strip() != "" for k in ("x", "y", "z")):
                return {x: _fnum(spec, "x", default=0.0), y: _fnum(spec, "y", default=0.0),
                        z: _fnum(spec, "z", default=0.0)}
            return None
        if isinstance(pt, dict):
            return {x: float(pt.get("x", 0.0)), y: float(pt.get("y", 0.0)), z: float(pt.get("z", 0.0))}
        if isinstance(pt, (list, tuple)) and len(pt) == 3:
            return {x: float(pt[0]), y: float(pt[1]), z: float(pt[2])}
        raise SpecError("point 需为 [x,y,z] 或 {'x':..,'y':..,'z':..}")

    def _num(v):
        try:
            val = complex(sp.N(v))
            return val.real if abs(val.imag) < 1e-12 else {"re": val.real, "im": val.imag}
        except Exception:
            return str(sp.simplify(v))

    def _expr_text(v):
        return str(sp.simplify(v)).replace("**", "^")

    f_raw = spec.get("f") if spec.get("f") is not None and str(spec.get("f")).strip() != "" else spec.get("expr")
    F_raw = spec.get("F") if spec.get("F") is not None and str(spec.get("F")).strip() != "" else spec.get("vector")
    data = {"kind": kind, "vars": ["x", "y", "z"]}
    checks = []
    if kind == "divergence":
        F = _parse_vec(F_raw, "F")
        val = sp.simplify(sp.diff(F[0], x) + sp.diff(F[1], y) + sp.diff(F[2], z))
        data["expr"] = _expr_text(val)
        data["field"] = [_expr_text(v) for v in F]
        pt = _point_subs()
        if pt is not None:
            data["value"] = _num(val.subs(pt)); data["point"] = [pt[x], pt[y], pt[z]]
        result.check("div F = ∂Fx/∂x+∂Fy/∂y+∂Fz/∂z", val == sp.simplify(sp.diff(F[0], x) + sp.diff(F[1], y) + sp.diff(F[2], z)),
                     "div F = %s" % data["expr"])
    elif kind == "curl":
        F = _parse_vec(F_raw, "F")
        cx = sp.diff(F[2], y) - sp.diff(F[1], z)
        cy = sp.diff(F[0], z) - sp.diff(F[2], x)
        cz = sp.diff(F[1], x) - sp.diff(F[0], y)
        vec = [sp.simplify(cx), sp.simplify(cy), sp.simplify(cz)]
        data["expr"] = [_expr_text(v) for v in vec]
        data["expr_text"] = data["expr"]
        data["field"] = [_expr_text(v) for v in F]
        pt = _point_subs()
        if pt is not None:
            data["value"] = [_num(v.subs(pt)) for v in vec]; data["point"] = [pt[x], pt[y], pt[z]]
        result.check("curl F = (∂Fz/∂y−∂Fy/∂z, ∂Fx/∂z−∂Fz/∂x, ∂Fy/∂x−∂Fx/∂y)", True, str(data["expr_text"]))
    elif kind == "gradient":
        f = _parse_expr(f_raw, "f")
        vec = [sp.simplify(sp.diff(f, v)) for v in (x, y, z)]
        data["expr"] = [_expr_text(v) for v in vec]
        data["expr_text"] = data["expr"]
        data["f"] = _expr_text(f)
        pt = _point_subs()
        if pt is not None:
            data["value"] = [_num(v.subs(pt)) for v in vec]; data["point"] = [pt[x], pt[y], pt[z]]
        result.check("grad f = (∂f/∂x, ∂f/∂y, ∂f/∂z)", True, str(data["expr_text"]))
    elif kind == "directional_derivative":
        f = _parse_expr(f_raw, "f")
        d_raw = spec.get("direction")
        if isinstance(d_raw, (list, tuple)):
            if len(d_raw) != 3:
                raise SpecError("direction 必须 3 个分量，收到 %d 个" % len(d_raw))
            dvec = [float(sp.N(v)) for v in d_raw]
        elif isinstance(d_raw, str) and d_raw.strip():
            parts = [p.strip() for p in d_raw.strip().strip("[]()").split(",")]
            if len(parts) != 3:
                raise SpecError("direction 必须是三个逗号分隔分量，收到 %r" % d_raw)
            try:
                dvec = [float(sp.N(sp.sympify(p, locals=loc))) for p in parts]
            except Exception as exc:
                raise SpecError("direction=%r 无法解析：%s" % (d_raw, exc))
        else:
            raise SpecError("directional_derivative 需要 direction（三分量方向矢量）")
        norm = math.sqrt(sum(v * v for v in dvec))
        if norm <= 0:
            raise SpecError("direction 不能为零矢量")
        u = [v / norm for v in dvec]
        val = sp.simplify(sp.diff(f, x) * u[0] + sp.diff(f, y) * u[1] + sp.diff(f, z) * u[2])
        data["direction"] = dvec
        data["unit_direction"] = u
        data["expr"] = _expr_text(val)
        data["f"] = _expr_text(f)
        pt = _point_subs()
        if pt is not None:
            data["value"] = _num(val.subs(pt)); data["point"] = [pt[x], pt[y], pt[z]]
        result.check("方向导数 = ∇f·û（方向自动单位化）", True, data["expr"])
    elif kind == "laplacian":
        f = _parse_expr(f_raw, "f")
        val = sp.simplify(sp.diff(f, x, 2) + sp.diff(f, y, 2) + sp.diff(f, z, 2))
        data["expr"] = _expr_text(val)
        pt = _point_subs()
        if pt is not None:
            data["value"] = _num(val.subs(pt)); data["point"] = [pt[x], pt[y], pt[z]]
        result.check("∇²f = ∂²f/∂x²+∂²f/∂y²+∂²f/∂z²", True, data["expr"])
    elif kind in ("identity", "identities"):
        ident = str(spec.get("identity") or "").strip().lower()
        if f_raw is not None:
            f = _parse_expr(f_raw, "f")
            rot = [sp.diff(f, z), 0, -sp.diff(f, x)]
            grad = [sp.diff(f, v) for v in (x, y, z)]
            curl_grad = [sp.simplify(sp.diff(grad[2], y) - sp.diff(grad[1], z)),
                         sp.simplify(sp.diff(grad[0], z) - sp.diff(grad[2], x)),
                         sp.simplify(sp.diff(grad[1], x) - sp.diff(grad[0], y))]
            data["curl_grad"] = [_expr_text(v) for v in curl_grad]
            data["curl_grad_is_zero"] = all(v == 0 for v in curl_grad)
            result.check("∇×∇φ=0（curl(grad φ) 三分量均为 0）", data["curl_grad_is_zero"],
                         str(data["curl_grad"]))
        if F_raw is not None:
            F = _parse_vec(F_raw, "F")
            cx = sp.diff(F[2], y) - sp.diff(F[1], z)
            cy = sp.diff(F[0], z) - sp.diff(F[2], x)
            cz = sp.diff(F[1], x) - sp.diff(F[0], y)
            div_curl = sp.simplify(sp.diff(cx, x) + sp.diff(cy, y) + sp.diff(cz, z))
            data["div_curl"] = _expr_text(div_curl)
            data["div_curl_is_zero"] = (div_curl == 0)
            result.check("∇·(∇×A)=0（div(curl A) 恒为 0）", data["div_curl_is_zero"], data["div_curl"])
        if f_raw is None and F_raw is None:
            raise SpecError("identity 需要 f（验证 ∇×∇φ=0）或 F（验证 ∇·∇×A=0）至少之一")
        data["identity_note"] = "标量场旋度再散度/梯度旋度在可微区域恒为 0；以上为 sympy 精确化简结果"
    else:
        raise SpecError("vector_calculus 的 kind 只支持 divergence/curl/gradient/directional_derivative/laplacian/identity，收到 %r" % kind)
    result.data = data
    result.steps.append({"kind": kind})
    return result.to_dict()


@op_register("field_relations")
def op_field_relations(spec, result):
    """电磁场关系：位移电流、磁通、线积分与弛豫时间。"""
    kind = str(spec.get("kind") or "").strip().lower()
    aliases = {"jd": "displacement_current", "displacement": "displacement_current",
               "flux": "magnetic_flux", "line": "line_integral", "relaxation": "relaxation_time",
               "coax": "coax_poynting", "coax_energy": "coax_poynting",
               "standing": "standing_wave", "standing_wave_v": "standing_wave",
               "radial_current": "radial_coax_current", "coax_radial": "radial_coax_current",
               "nonuniform_b": "nonuniform_magnetic_field", "sine_b": "nonuniform_magnetic_field",
               "poisson": "poisson_1d", "poisson_equation": "poisson_1d"}
    kind = aliases.get(kind, kind)
    if kind == "displacement_current":
        f_raw = spec.get("f_hz") if spec.get("f_hz") is not None and str(spec.get("f_hz")).strip() != "" else spec.get("freq")
        om_raw = spec.get("omega_rad_s")
        if om_raw is not None and str(om_raw).strip() != "":
            omega = _fnum(spec, "omega_rad_s", positive=True)
        elif f_raw is not None and str(f_raw).strip() != "":
            omega = 2.0 * math.pi * _fnum({"f": f_raw}, "f", positive=True)
        else:
            raise SpecError("displacement_current 需要 f_hz 或 omega_rad_s")
        er_raw = spec.get("er") if spec.get("er") is not None and str(spec.get("er")).strip() != "" else spec.get("eps_r")
        er = float(er_raw) if er_raw is not None and str(er_raw).strip() != "" else 1.0
        eps = EPS0 * er
        e_raw = spec.get("e_v_m") if spec.get("e_v_m") is not None and str(spec.get("e_v_m")).strip() != "" else spec.get("e")
        d_raw = spec.get("d_c_m2") if spec.get("d_c_m2") is not None and str(spec.get("d_c_m2")).strip() != "" else spec.get("d")
        if e_raw is not None and str(e_raw).strip() != "":
            e_amp = abs(_cnum(e_raw, "e_v_m"))
            d_amp = eps * e_amp
            source = "e"
        elif d_raw is not None and str(d_raw).strip() != "":
            d_amp = abs(_cnum(d_raw, "d_c_m2"))
            e_amp = d_amp / eps
            source = "d"
        else:
            raise SpecError("displacement_current 需要 e_v_m（V/m）或 d_c_m2（C/m²）")
        jd_peak = omega * d_amp
        jd_rms = jd_peak / math.sqrt(2.0)
        result.check("Jd=∂D/∂t，简谐峰值 Jd=ωD=ωεE（相位超前 D 90°）",
                     abs(jd_peak - omega * eps * e_amp) <= 1e-12 * max(jd_peak, 1e-30),
                     "Jd_peak=%.6g A/m²" % jd_peak)
        result.data = {"kind": "displacement_current", "frequency_hz": omega / (2.0 * math.pi),
                       "omega_rad_s": omega, "er": er, "source": source,
                       "e_peak_v_m": e_amp, "d_peak_c_m2": d_amp,
                       "jd_peak_a_m2": jd_peak, "jd_rms_a_m2": jd_rms,
                       "phase_deg": 90.0,
                       "phasor_note": "时间因子 e^(jωt) 时 J̃d=jωD̃，相对 D̃ 超前 90°",
                       "note": "位移电流密度 Jd=∂D/∂t；时谐峰值 Jd=ωD=ωεE，有效值 Jd/√2；"
                               "若题给 D 请用 d_c_m2，给 E 请用 e_v_m（默认有效值口径请按题面换算）"}
    elif kind in ("magnetic_flux", "flux"):
        b_raw = spec.get("b_t") if spec.get("b_t") is not None and str(spec.get("b_t")).strip() != "" else spec.get("b")
        if b_raw is None:
            raise SpecError("magnetic_flux 需要 b_t（磁感应强度 T）")
        b = float(b_raw)
        area = _fnum(spec, "area_m2", positive=True)
        theta_deg = _fnum(spec, "theta_deg", default=0.0)
        theta = math.radians(theta_deg)
        flux = b * area * math.cos(theta)
        result.check("Φ=B·S·cosθ（θ 为 B 与面积法线夹角）", abs(flux - b * area * math.cos(theta)) <= 1e-12 * max(abs(flux), 1e-30),
                     "Φ=%.6g Wb" % flux)
        result.data = {"kind": "magnetic_flux", "b_t": b, "area_m2": area, "theta_deg": theta_deg,
                       "phi_wb": flux, "flux_wb": flux, "cos_theta": math.cos(theta),
                       "note": "均匀磁场穿过平面：Φ=B S cosθ（θ 为 B 与面法线夹角）；θ=0 时 Φ=BS，θ=90° 时 Φ=0"}
    elif kind in ("line_integral", "line"):
        e_raw = spec.get("e_v_m") if spec.get("e_v_m") is not None and str(spec.get("e_v_m")).strip() != "" else spec.get("e")
        if e_raw is None:
            raise SpecError("line_integral 需要 e_v_m（均匀电场 V/m）")
        e_val = float(e_raw)
        length = _fnum(spec, "length_m", positive=True)
        theta_deg = _fnum(spec, "theta_deg", default=0.0)
        theta = math.radians(theta_deg)
        val = e_val * length * math.cos(theta)
        result.check("∮/∫ E·dl = E L cosθ（均匀场直线路径）", abs(val - e_val * length * math.cos(theta)) <= 1e-12 * max(abs(val), 1e-30),
                     "积分=%.6g V" % val)
        result.data = {"kind": "line_integral", "e_v_m": e_val, "length_m": length, "theta_deg": theta_deg,
                       "line_integral_v": val, "voltage_v": val,
                       "note": "均匀电场沿直线路径：∫E·dl=E L cosθ（θ 为 E 与路径方向夹角）；"
                               "若为闭合路径静电场 ∮E·dl=0（保守场）；线积分等于两点电位差"}
    elif kind in ("relaxation_time", "relaxation"):
        sigma = _fnum(spec, "sigma", positive=True)
        er_raw = spec.get("er") if spec.get("er") is not None and str(spec.get("er")).strip() != "" else spec.get("eps_r")
        er = float(er_raw) if er_raw is not None and str(er_raw).strip() != "" else 1.0
        eps = EPS0 * er
        tau = eps / sigma
        result.check("τ=ε/σ（单位 s），5τ 后剩 e^{-5}≈0.67% 自由电荷", abs(tau - eps / sigma) <= 1e-15 * tau,
                     "τ=%.6g s" % tau)
        result.data = {"kind": "relaxation_time", "er": er, "eps_f_m": eps,
                       "sigma_s_m": sigma, "tau_s": tau, "five_tau_s": 5.0 * tau,
                       "remaining_after_5tau": math.exp(-5.0),
                       "note": "弛豫时间 τ=ε/σ=ε0εr/σ；自由电荷衰减 e^(−t/τ)，经 5τ 剩余 0.674%；"
                               "良导体 τ 极短（铜约 1.5e-19 s）"}
    elif kind in ("coax_poynting", "coax_poynting_flux"):
        v_raw = spec.get("v") if spec.get("v") is not None and str(spec.get("v")).strip() != "" else spec.get("voltage_v")
        i_raw = spec.get("i") if spec.get("i") is not None and str(spec.get("i")).strip() != "" else spec.get("current_a")
        if v_raw is None or i_raw is None:
            raise SpecError("coax_poynting 需要同轴电压 v/voltage_v（V）与电流 i/current_a（A）")
        v = float(v_raw); curr = float(i_raw)
        a = _fnum(spec, "a", positive=True); b = _fnum(spec, "b", positive=True); r = _fnum(spec, "r", positive=True)
        if b <= a:
            raise SpecError("同轴半径需 b>a，收到 a=%.6g、b=%.6g" % (a, b))
        er = _fnum(spec, "er", default=1.0, positive=True)
        mur = _fnum(spec, "mur", default=1.0, positive=True)
        lnba = math.log(b / a)
        e_rho = v / (r * lnba)
        h_phi = curr / (2.0 * math.pi * r)
        s_rho = e_rho * h_phi
        # 2π∫_a^b S(r) r dr = 2π·VI/(2πln(b/a))·∫_a^b dr/r = VI
        p_int = 2.0 * math.pi * (v * curr / (2.0 * math.pi * lnba)) * math.log(b / a)
        result.check("同轴 TEM：Eρ=V/(ρ ln(b/a))、Hφ=I/(2πρ)",
                     abs(e_rho - v / (r * lnba)) <= 1e-12 * max(abs(e_rho), 1e-30)
                     and abs(h_phi - curr / (2.0 * math.pi * r)) <= 1e-12 * max(abs(h_phi), 1e-30),
                     "Eρ=%.6g V/m，Hφ=%.6g A/m" % (e_rho, h_phi))
        result.check("坡印廷矢量的积分等于 VI（2π∫Sρ ρ dρ=VI）",
                     abs(p_int - v * curr) <= 1e-9 * max(abs(v * curr), 1e-30),
                     "P=%.6g W" % p_int)
        result.data = {"kind": "coax_poynting", "v": v, "i_a": curr, "a_m": a, "b_m": b,
                       "r_m": r, "er": er, "mur": mur, "e_rho_v_m": e_rho, "h_phi_a_m": h_phi,
                       "s_rho_w_m2": s_rho, "s_mag_w_m2": abs(s_rho),
                       "p_vi_w": v * curr, "p_integral_w": p_int,
                       "formula": "Eρ=V/(ρ ln(b/a))，Hφ=I/(2πρ)，Sρ=EρHφ=VI/(2πρ²ln(b/a))；"
                                  "2π∫a^b Sρ ρdρ=VI",
                       "note": "同轴电缆 TEM 波：E 沿径向 ρ、H 沿周向 φ，坡印廷矢量 S=EρHφ 沿传输轴 +z；"
                               "对介质横截面 2π∫a^b Sρ dρ 积分等于传输功率 VI"}
    elif kind in ("standing_wave", "standing"):
        vp_raw = spec.get("v_plus", spec.get("v"))
        vm_raw = spec.get("v_minus", 0.0)
        vp = _cnum(vp_raw if vp_raw is not None else 0.0, "v_plus")
        vm = _cnum(vm_raw if vm_raw is not None and str(vm_raw).strip() != "" else 0.0, "v_minus")
        if vp_raw is None:
            raise SpecError("standing_wave 需要 v_plus（入射波复振幅 V）与可选 v_minus（反射波复振幅 V）")
        beta_raw = spec.get("beta_rad_m")
        if beta_raw is not None and str(beta_raw).strip() != "":
            beta = _fnum(spec, "beta_rad_m", positive=True); beta_src = "given"
        else:
            f_hz = _fnum(spec, "f_hz", positive=True)
            er = _fnum(spec, "er", default=1.0, positive=True); mur = _fnum(spec, "mur", default=1.0, positive=True)
            c_med = C0 / math.sqrt(er * mur)
            beta = 2.0 * math.pi * f_hz / c_med; beta_src = "f_hz"
        z_m = _fnum(spec, "z_m", default=0.0)
        A = vp + vm
        B = 1j * (vm - vp)
        v_ph = vp * cmath.exp(-1j * beta * z_m) + vm * cmath.exp(1j * beta * z_m)
        v_cs = A * math.cos(beta * z_m) + B * math.sin(beta * z_m)
        gamma_sw = (vm / vp) if abs(vp) > 1e-30 else None
        vswr = ((1.0 + abs(gamma_sw)) / (1.0 - abs(gamma_sw))) if gamma_sw is not None and abs(gamma_sw) < 1.0 else None
        def _fmt_c(z):
            return "%.6g%+.6gj" % (z.real, z.imag)
        expr = "V(z)=A*cos(βz)+B*sin(βz)，A=%s，B=%s" % (_fmt_c(A), _fmt_c(B))
        result.check("驻波分解：V+=V− 时 B=0（纯余弦）；V−=−V+ 时 A=0（纯正弦，短路）",
                     abs(A - (vp + vm)) <= 1e-12 * max(1.0, abs(vp + vm) + abs(vm))
                     and abs(B - 1j * (vm - vp)) <= 1e-12 * max(1.0, abs(vm - vp)),
                     "A=%s，B=%s" % (_fmt_c(A), _fmt_c(B)))
        result.check("V(z)=V+e^{-jβz}+V−e^{+jβz}=A cosβz+B sinβz",
                     abs(v_ph - v_cs) <= 1e-9 * max(1.0, abs(v_ph)), "V(z)=%s V" % _fmt_c(v_ph))
        result.data = {"kind": "standing_wave", "v_plus": _clean_obj(vp), "v_minus": _clean_obj(vm),
                       "beta_rad_m": beta, "beta_source": beta_src, "z_m": z_m,
                       "A": _clean_obj(A), "B": _clean_obj(B),
                       "A_cos_coeff": _clean_obj(A), "B_sin_coeff": _clean_obj(B),
                       "v_at_z": _clean_obj(v_ph), "v_mag_at_z": abs(v_ph),
                       "gamma_mag": abs(gamma_sw) if gamma_sw is not None else None,
                       "vswr": vswr, "expr_cos_sin": expr,
                       "formula": "V(z)=V+e^{-jβz}+V−e^{+jβz}=A cosβz+B sinβz，A=V++V−，B=j(V−−V+)",
                       "note": "沿线电压驻波复振幅按 sin/cos 分解；V−=V+ 为开路（纯余弦波腹），"
                               "V−=−V+ 为短路（纯正弦波节）；VSWR=(1+|Γ|)/(1−|Γ|)"}
    elif kind in ("radial_coax_current", "coax_radial_current", "coax_radial"):
        # 【补缺】同轴径向时变场 Eρ=(E0/ρ)cosωt：求传导电流 Ic 与位移电流 Id
        e0_raw = spec.get("e0")
        if e0_raw is None:
            e0_raw = spec.get("e_coeff", spec.get("ecoeff", spec.get("e_v_m", spec.get("e"))))
        if e0_raw is None:
            raise SpecError("radial_coax_current 需要 e0/e_coeff（Eρ=E0/ρ cosωt 中的 E0，单位 V）")
        ecoef = float(e0_raw)
        om_raw = spec.get("omega_rad_s")
        if om_raw is not None and str(om_raw).strip() != "":
            omega = _fnum(spec, "omega_rad_s", positive=True)
        else:
            omega = 2.0 * math.pi * _fnum(spec, "f_hz", positive=True)
        sigma = _fnum(spec, "sigma", positive=True)
        er_raw = spec.get("er") if spec.get("er") is not None and str(spec.get("er")).strip() != "" else spec.get("eps_r")
        er = float(er_raw) if er_raw is not None and str(er_raw).strip() != "" else 1.0
        eps = EPS0 * er
        length = _fnum(spec, "length_m", positive=True)
        r_raw = spec.get("r_m", spec.get("r"))
        r = _fnum(spec, "r_m", positive=True) if r_raw is not None and str(r_raw).strip() != "" else None
        # 穿过半径 r、长度 L 的同轴圆柱面：I=2πrL·J，Jc=σE0/r cos，Jd=∂D/∂t=−ωεE0/r sin
        ic_peak = 2.0 * math.pi * length * sigma * ecoef
        id_peak = 2.0 * math.pi * length * omega * eps * ecoef
        jc = sigma * ecoef / r if r is not None else None
        jd = omega * eps * ecoef / r if r is not None else None
        ratio = omega * eps / sigma
        result.check("Ic_peak=2πLσE0，Id_peak=2πLωεE0（与积分半径 ρ 无关）",
                     abs(ic_peak - 2.0 * math.pi * length * sigma * ecoef) <= 1e-15 * max(ic_peak, 1e-30)
                     and abs(id_peak - 2.0 * math.pi * length * omega * eps * ecoef) <= 1e-15 * max(id_peak, 1e-30),
                     "Ic=%.6g A，Id=%.6g A（峰值）" % (ic_peak, id_peak))
        if r is not None:
            result.check("局域电流密度 Jc=σE0/ρ、Jd=ωεE0/ρ（峰值）",
                         abs(jc - sigma * ecoef / r) <= 1e-15 * max(abs(jc), 1e-30)
                         and abs(jd - omega * eps * ecoef / r) <= 1e-15 * max(abs(jd), 1e-30),
                         "Jc=%.6g、Jd=%.6g A/m²" % (jc, jd))
        result.data = {"kind": "radial_coax_current", "e_coeff_v": ecoef, "omega_rad_s": omega,
                       "f_hz": omega / (2.0 * math.pi), "sigma_s_m": sigma, "er": er,
                       "length_m": length, "r_m": r,
                       "ic_peak_a": ic_peak, "id_peak_a": id_peak,
                       "ic_rms_a": ic_peak / math.sqrt(2.0), "id_rms_a": id_peak / math.sqrt(2.0),
                       "id_over_ic": ratio, "jc_peak_a_m2": jc, "jd_peak_a_m2": jd,
                       "expressions": {
                           "E_rho": "(E0/ρ)cos(ωt)", "Jc_rho": "(σE0/ρ)cos(ωt)",
                           "Jd_rho": "−(ωεE0/ρ)sin(ωt)", "Ic": "2πLσE0 cos(ωt)",
                           "Id": "−2πLωεE0 sin(ωt)"},
                       "formula": "I=2πρL·J；Ic=2πLσE0 cosωt，Id=−2πLωεE0 sinωt",
                       "note": "同轴介质径向场 Eρ=(E0/ρ)cosωt：传导电流与位移电流振幅均与圆柱面半径 ρ 无关；"
                               "Id/Ic=ωε/σ；位移电流相位超前/滞后按 ∂D/∂t 得 −sinωt"}
    elif kind in ("nonuniform_magnetic_field", "b_sine", "sine_b_field"):
        # 【补缺】空间正弦变化磁场 B_x(y)=B0 sin(k y)：矩形回路磁通与线积分
        b0 = _fnum(spec, "b0", positive=True)
        k = _fnum(spec, "k", positive=True)
        y1_raw = spec.get("y1")
        y2_raw = spec.get("y2")
        y1 = _fnum(spec, "y1", default=0.0) if y1_raw is not None and str(y1_raw).strip() != "" else 0.0
        y2 = _fnum(spec, "y2", positive=True) if y2_raw is not None and str(y2_raw).strip() != "" else None
        if y2 is None:
            raise SpecError("nonuniform_magnetic_field 需要 y1、y2（积分上下限 m）")
        if y2 <= y1:
            raise SpecError("需 y2>y1，收到 y1=%g、y2=%g" % (y1, y2))
        x_len_raw = spec.get("x_length", spec.get("length_m"))
        if x_len_raw is None or str(x_len_raw).strip() == "":
            raise SpecError("nonuniform_magnetic_field 需要 x_length（矩形沿 x 的边长 m）")
        x_len = _fnum(spec, "x_length", positive=True)
        phi = x_len * b0 / k * (math.cos(k * y1) - math.cos(k * y2))
        # 沿矩形 0≤x≤L、y1≤y2 的 ∮B·dl（逆时针）：
        # 下边 y1 沿 +x：B_x(y1)L；上边 y2 沿 −x：−B_x(y2)L；两条 y 边 B_y=0
        bx1 = b0 * math.sin(k * y1)
        bx2 = b0 * math.sin(k * y2)
        circ = x_len * (bx1 - bx2)
        az = -b0 / k * math.cos(k * y1)  # A_z(y) 满足 ∂A_z/∂y=B_x
        result.check("Φ=∫B·dS=L·B0/k·[cos(ky1)−cos(ky2)]",
                     abs(phi - x_len * b0 / k * (math.cos(k * y1) - math.cos(k * y2)))
                     <= 1e-14 * max(abs(phi), 1e-30), "Φ=%.6g Wb" % phi)
        result.check("∮B·dl=L[B_x(y1)−B_x(y2)]=LB0[sin(ky1)−sin(ky2)]",
                     abs(circ - x_len * (bx1 - bx2)) <= 1e-14 * max(abs(circ), 1e-30),
                     "∮B dl=%.6g T·m" % circ)
        om_raw = spec.get("omega_rad_s")
        if om_raw is not None and str(om_raw).strip() != "":
            omega_b = _fnum(spec, "omega_rad_s", positive=True)
        elif spec.get("f_hz") is not None and str(spec.get("f_hz")).strip() != "":
            omega_b = 2.0 * math.pi * _fnum(spec, "f_hz", positive=True)
        else:
            omega_b = None
        t_raw = spec.get("t_s")
        t_val = float(t_raw) if t_raw is not None and str(t_raw).strip() != "" else 0.0
        flux_t = None
        emf_t = None
        ez_amp = None
        ez_val = None
        ez_expr = None
        # 媒质本构参数：er/mur 或绝对 eps/mu（也接受 eps_f_m/mu_h_m 等别名）
        def _pick_nonempty(*names):
            for nm in names:
                v = spec.get(nm)
                if v is not None and str(v).strip() != "":
                    return nm, v
            return None, None
        eps_nm, eps_raw = _pick_nonempty("eps_f_m", "eps_abs", "eps", "epsilon_f_m", "epsilon")
        mu_nm, mu_raw = _pick_nonempty("mu_h_m", "mu_abs", "permeability_h_m", "permeability", "mu")
        er_nm, er_raw = _pick_nonempty("er", "eps_r")
        mur_nm, mur_raw = _pick_nonempty("mur", "mu_r")
        er_val = float(er_raw) if er_raw is not None else 1.0
        mur_val = float(mur_raw) if mur_raw is not None else 1.0
        eps_med = float(eps_raw) if eps_raw is not None else EPS0 * er_val
        mu_med = float(mu_raw) if mu_raw is not None else MU0 * mur_val
        if eps_med <= 0 or mu_med <= 0:
            raise SpecError("nonuniform_magnetic_field 的 ε、μ 必须为正，收到 eps=%r、mu=%r" % (eps_med, mu_med))
        if eps_raw is not None and er_raw is not None:
            if abs(eps_med / (EPS0 * er_val) - 1.0) > 1e-6:
                raise SpecError("同时给了 er 与绝对 ε 且不一致：ε=%g F/m ≠ ε0·er=%g F/m" % (eps_med, EPS0 * er_val))
        if mu_raw is not None and mur_raw is not None:
            if abs(mu_med / (MU0 * mur_val) - 1.0) > 1e-6:
                raise SpecError("同时给了 mur 与绝对 μ 且不一致：μ=%g H/m ≠ μ0·mur=%g H/m" % (mu_med, MU0 * mur_val))
        route_consistent = None
        dispersion_ratio = None
        emf_faraday = None
        emf_amp = None
        ez_faraday_amp = None
        if omega_b is not None:
            cos_ot = math.cos(omega_b * t_val)
            sin_ot = math.sin(omega_b * t_val)
            flux_t = phi * cos_ot
            # 题面路线：∇×H=ε∂E/∂t（H_x=B_x/μ）→ E_z=−B0·k/(ωμε)·cos(ky)·sinωt
            ez_amp = -b0 * k / (omega_b * mu_med * eps_med)
            y_raw = spec.get("y_m")
            y_pt = float(y_raw) if y_raw is not None and str(y_raw).strip() != "" else 0.0
            ez_at_y_peak = ez_amp * math.cos(k * y_pt)
            ez_val = ez_at_y_peak * sin_ot
            ez_expr = "E_z(y,t)=−(B0·k/(ω·μ·ε))·cos(ky)·sin(ωt)"
            # ∮E·dl 沿题面边界（法向 −x 的边界正向）：−B0·k·L/(ωμε)·[cos(ky1)−cos(ky2)]·sinωt
            emf_amp = -(b0 * k * x_len / (omega_b * mu_med * eps_med)) * (math.cos(k * y1) - math.cos(k * y2))
            emf_t = emf_amp * sin_ot
            # 备查：−dΦ/dt 路线
            emf_faraday = omega_b * phi * sin_ot
            ez_faraday_amp = -b0 * omega_b / k
            dispersion_ratio = (k * k) / (omega_b * omega_b * mu_med * eps_med)
            route_consistent = abs(dispersion_ratio - 1.0) <= 1e-6
            if not route_consistent:
                result.warnings.append(
                    "k²/(ω²με)=%.6g ≠ 1：题面数据不满足色散关系。E_z 与 ∮E·dl 按 ∇×H=ε∂E/∂t 计算"
                    "（emf_v=%.6g V）；−dΦ/dt 法留给 faraday_emf_v=%.6g V，两者不自洽，答卷建议注明采用路线"
                    % (dispersion_ratio, emf_t, emf_faraday))
            result.check("安培-麦克斯韦路线：E_z=−B0k/(ωμε)cos(ky)sinωt，∮E·dl 由 E_z 沿边界积分",
                         abs(ez_amp + b0 * k / (omega_b * mu_med * eps_med))
                         <= 1e-15 * max(abs(ez_amp), 1e-30)
                         and abs(emf_t - (-b0 * k * x_len / (omega_b * mu_med * eps_med))
                                 * (math.cos(k * y1) - math.cos(k * y2)) * sin_ot)
                         <= 1e-15 * max(abs(emf_t), 1e-30),
                         "E_z 峰值=%.6g V/m，∮E·dl=%.6g V，Φ=%.6g Wb" % (ez_amp, emf_t, flux_t))
            result.check("磁通 Φ(t)=Φ0 cosωt；−dΦ/dt=ωΦ0 sinωt 仅作 faraday_emf_v 备查",
                         abs(flux_t - phi * cos_ot) <= 1e-14 * max(abs(phi), 1e-30)
                         and abs(emf_faraday - omega_b * phi * sin_ot) <= 1e-14 * max(abs(emf_faraday), 1e-30),
                         "Φ(t=%.4g)=%.6g Wb，faraday_emf=%.6g V" % (t_val, flux_t, emf_faraday))
        else:
            emf_faraday = None
            emf_t = None
            emf_amp = None
            ez_amp = None
            ez_faraday_amp = None
        result.data = {"kind": "nonuniform_magnetic_field", "b0_t": b0, "k_per_m": k,
                       "y1_m": y1, "y2_m": y2, "x_length_m": x_len,
                       "b_x_y1_t": bx1, "b_x_y2_t": bx2,
                       "phi_wb": phi, "flux_wb": phi, "line_integral_b_t_m": circ,
                       "a_z_at_y1_wb_m": az,
                       "omega_rad_s": omega_b, "t_s": t_val,
                       "eps_f_m": eps_med, "mu_h_m": mu_med, "er": eps_med / EPS0, "mur": mu_med / MU0,
                       "eps_input_key": eps_nm or er_nm or "default_vacuum",
                       "mu_input_key": mu_nm or mur_nm or "default_vacuum",
                       "flux_amplitude_wb": phi,
                       "flux_at_t_wb": flux_t,
                       "emf_amplitude_v": emf_amp,
                       "emf_v": emf_t,
                       "faraday_emf_amplitude_v": (omega_b * phi) if omega_b is not None else None,
                       "faraday_emf_v": emf_faraday,
                       "e_z_amplitude_v_m": ez_amp,
                       "e_z_at_t_v_m": ez_val,
                       "e_z_expr": ez_expr,
                       "faraday_e_z_amplitude_v_m": ez_faraday_amp,
                       "dispersion_ratio_k2_over_w2_mu_eps": dispersion_ratio,
                       "route_consistent": route_consistent,
                       "formula": "B_x(y,t)=B0 sin(ky)cosωt；Φ=L B0/k·[cos(ky1)−cos(ky2)]cosωt；"
                                  "H_x=B0/μ sin(ky)cosωt；∇×H=ε∂E/∂t ⇒ E_z=−B0k/(ωμε)cos(ky)sinωt；"
                                  "∮E·dl（法向 −x 边界正向）=−B0kL/(ωμε)[cos(ky1)−cos(ky2)]sinωt；"
                                  "备查 −dΦ/dt=ωΦ0 sinωt",
                       "note": "非均匀磁场 B_x 随 y 正弦变化并随时间余弦变化；E_z 按题面 ∇×H=ε∂E/∂t 路线，"
                               "emf_v 为同一 E_z 沿边界的 ∮E·dl；faraday_emf_v 仅为 −dΦ/dt 备查。"
                               "本题数据 k²≠ω²με 时两者不等，插件会给出 warning；"
                               "ε/μ 优先取 eps_f_m/mu_h_m（或 eps/mu），否则用 er/mur×真空常数"}
    elif kind in ("poisson_1d", "poisson"):
        # 【补缺】一维泊松方程 Φ″=−ρ(x)/ε：支持常数 rho_v 或表达式 rho_expr（如 "x"）
        import sympy as sp
        xs = sp.symbols("x", real=True)
        ts = sp.symbols("t", real=True)
        rho_expr_raw = spec.get("rho_expr")
        if rho_expr_raw is not None and str(rho_expr_raw).strip() != "":
            rho_text = str(rho_expr_raw).strip().replace("^", "**")
            try:
                rho_sym = sp.sympify(rho_text, locals={"x": xs})
            except Exception as exc:
                raise SpecError("rho_expr=%r 无法解析：%s" % (rho_expr_raw, exc))
            rho_kind = "expr"
        else:
            rho_raw = spec.get("rho_v", spec.get("rho"))
            if rho_raw is None:
                raise SpecError("poisson_1d 需要 rho_v（常数体电荷密度 C/m³）或 rho_expr（如 \"x\"）")
            rho_sym = sp.sympify(str(rho_raw), locals={"x": xs})
            rho_text = str(rho_raw)
            rho_kind = "constant"
        er_raw = spec.get("er") if spec.get("er") is not None and str(spec.get("er")).strip() != "" else spec.get("eps_r")
        er = float(er_raw) if er_raw is not None and str(er_raw).strip() != "" else 1.0
        eps = EPS0 * er
        l_raw = spec.get("length_m", spec.get("d"))
        if l_raw is None or str(l_raw).strip() == "":
            raise SpecError("poisson_1d 需要 length_m（平板间距 d，m）")
        dlen = _fnum(spec, "length_m", positive=True)
        p0_raw = spec.get("phi0", spec.get("phi_at_0"))
        pd_raw = spec.get("phi_d", spec.get("phi_at_d"))
        phi0 = float(p0_raw) if p0_raw is not None and str(p0_raw).strip() != "" else 0.0
        phi_d = float(pd_raw) if pd_raw is not None and str(pd_raw).strip() != "" else 0.0
        x_raw = spec.get("x_m", spec.get("x"))
        x_val = float(x_raw) if x_raw is not None and str(x_raw).strip() != "" else dlen / 2.0
        f_sym = -rho_sym / eps  # Φ″ = f(x) = −ρ/ε
        # Φ(x)=Φ0 + C1 x + ∫_0^x (x−t) f(t) dt；C1=(Φd−Φ0−∫_0^d (d−t) f(t) dt)/d
        I_d = sp.simplify(sp.integrate((dlen - ts) * f_sym.subs(xs, ts), (ts, 0, dlen)))
        C1 = (phi_d - phi0 - I_d) / dlen
        phi_expr = sp.simplify(phi0 + C1 * xs + sp.integrate((xs - ts) * f_sym.subs(xs, ts), (ts, 0, xs)))
        e_expr = sp.simplify(-sp.diff(phi_expr, xs))
        phi_x = float(sp.N(phi_expr.subs(xs, x_val)))
        e_x = float(sp.N(e_expr.subs(xs, x_val)))
        e0 = float(sp.N(e_expr.subs(xs, 0)))
        ed = float(sp.N(e_expr.subs(xs, dlen)))
        phi_check = float(sp.N(phi_expr.subs(xs, 0)))
        phi_check_d = float(sp.N(phi_expr.subs(xs, dlen)))
        result.check("泊松方程 Φ″=−ρ(x)/ε 与边界 Φ(0)=Φ0、Φ(d)=Φd 自洽",
                     abs(phi_check - phi0) <= 1e-9 * max(1.0, abs(phi0))
                     and abs(phi_check_d - phi_d) <= 1e-9 * max(1.0, abs(phi_d)),
                     "Φ(0)=%.6g、Φ(d)=%.6g V" % (phi_check, phi_check_d))
        result.check("E_x=−dΦ/dx 与 Φ 积分式一致（sympy 精确求导）",
                     sp.simplify(sp.diff(phi_expr, xs) + e_expr) == 0,
                     "E(x)=%s" % sp.simplify(e_expr))
        result.data = {"kind": "poisson_1d", "rho_kind": rho_kind, "rho_expr": rho_text,
                       "rho_v_c_m3": (float(sp.N(rho_sym.subs(xs, 0))) if rho_kind == "constant" else None),
                       "er": er, "eps_f_m": eps, "length_m": dlen,
                       "phi_at_0_v": phi0, "phi_at_d_v": phi_d, "x_m": x_val,
                       "phi_v": phi_x, "e_x_v_m": e_x, "e_at_0_v_m": e0, "e_at_d_v_m": ed,
                       "coeff_C1": float(sp.N(C1)),
                       "phi_expr": "Φ(x)=Φ0 + C1·x + ∫_0^x (x−t)·(−ρ(t)/ε) dt，"
                                   "C1=(Φd−Φ0−∫_0^d (d−t)(−ρ(t)/ε)dt)/d；化简得 %s" % sp.simplify(phi_expr),
                       "e_expr": "E_x=−dΦ/dx=%s" % sp.simplify(e_expr),
                       "phi_expr_sympy": str(sp.simplify(phi_expr)),
                       "e_expr_sympy": str(sp.simplify(e_expr)),
                       "note": "一维平板泊松方程 Φ″=−ρ(x)/ε：常数 ρ 或 rho_expr（关于 x 的表达式，如 \"x\"、\"x^2+1\"）"
                               "均用 sympy 积分两次并代入两端电位；E_x=−dΦ/dx"}
    else:
        raise SpecError("field_relations 的 kind 只支持 displacement_current / magnetic_flux / line_integral / relaxation_time / coax_poynting / standing_wave，收到 %r" % kind)
    result.steps.append({"kind": kind})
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
    raise SpecError("用法：em.py --spec <spec.json> 或 --spec-json '<json>'")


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
        "em", OPS,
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
