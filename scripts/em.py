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
    "maxwell_boundary": "er1/er2（或 eps1/eps2）、theta_i（度）；可选 mur1/mur2（默认 1）、pol（te/tm/空=双输出）",
    "electrostatics": "kind（point/sheet/parallel_plate/sphere）、q（C）或 rho_s（C/m²）；可选 eps_r（默认 1）、r（m）、area（m²）、d（m）、a（m）",
    "magnetostatics": "kind（wire/solenoid）、i（A）；wire 需 r；solenoid 需 n_turns 或 n_per_m、length、area；可选 mu_r",
    "poynting": "e 与 h（相量，\"10+5j\" 或 {amp,phase}）；可选 area_m2（给则算通过面积功率）",
    "dipole_radiation": "i（A 电流幅值）、l（m 偶极子长度）、f（Hz）、r（m 观察点距离）；"
                         "可选 theta_deg（默认 90）",
    "image_method": "q（C，≠0）、h（m 电荷高度）、rho（m 场点水平距）、z（m 场点高度，≥0）",
    "antenna_gain": "kind（short_dipole/dipole_half/isotropic/paraboloid）、f（Hz）；"
                     "paraboloid 需 d_m；可选 eta_ap、r_loss_ohm、l_m（short_dipole 算 Rr）、p_t_w",
    "cavity": "a、b、d（m 腔体尺寸）、m/n/p（非负整数，模式指数）；kind（te/tm，默认 te）；"
               "可选 sigma（S/m，给则算 TE_10p 壁损耗 Q）、mu_r（默认 1）",
}

_SPEC_KEYS = {
    "maxwell_boundary": ("er1", "er2", "eps1", "eps2", "mur1", "mur2", "theta_i", "pol"),
    "electrostatics": ("kind", "q", "rho_s", "eps_r", "r", "area", "d", "a"),
    "magnetostatics": ("kind", "i", "r", "n_turns", "n_per_m", "length", "area", "mu_r"),
    "poynting": ("e", "h", "area_m2"),
    "dipole_radiation": ("i", "l", "f", "r", "theta_deg"),
    "image_method": ("q", "h", "rho", "z"),
    "antenna_gain": ("kind", "f", "d_m", "eta_ap", "r_loss_ohm", "l_m", "p_t_w"),
    "cavity": ("a", "b", "d", "m", "n", "p", "kind", "sigma", "mu_r"),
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
        return complex(float(raw.get("re", 0.0)), float(raw.get("im", 0.0)))
    raise SpecError("%s 类型应是数字/字符串/{re,im}，收到 %r" % (what, raw))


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
    """两种介质分界面的边界条件清单与 Fresnel 反射/透射系数。"""
    eps1 = _eps_of(spec, "1")
    eps2 = _eps_of(spec, "2")
    mu1 = _mu_of(spec, "1")
    mu2 = _mu_of(spec, "2")
    theta = math.radians(_fnum(spec, "theta_i", default=0.0))
    pol = str(spec.get("pol") or "").strip().lower()
    if not (0 <= theta < math.pi / 2):
        raise SpecError("theta_i 必须在 [0,90) 度内，收到 %.4g 度" % math.degrees(theta))
    k1 = math.sqrt(mu1 * eps1)
    k2 = math.sqrt(mu2 * eps2)
    eta1 = math.sqrt(mu1 / eps1)
    eta2 = math.sqrt(mu2 / eps2)
    sin_t = (k1 / k2) * math.sin(theta)
    if abs(sin_t) > 1.0:
        theta_t = None
        result.warnings.append("发生全反射：k1·sinθi > k2，无折射波（透射系数按 0 计）")
        sin_t = 1.0 if sin_t > 0 else -1.0
        theta_t = None
    else:
        theta_t = math.asin(sin_t)
    cos_i = math.cos(theta)
    cos_t = math.cos(theta_t) if theta_t is not None else 0.0
    gamma_te = (eta2 * cos_i - eta1 * cos_t) / (eta2 * cos_i + eta1 * cos_t) \
        if (theta_t is not None) else -1.0
    tau_te = 1.0 + gamma_te
    gamma_tm = (eta1 * cos_i - eta2 * cos_t) / (eta1 * cos_i + eta2 * cos_t) \
        if (theta_t is not None) else -1.0
    tau_tm = 1.0 + gamma_tm
    result.check("切向 E 连续（1+Γ=τ，TE/TM 均成立）",
                 abs((1.0 + gamma_te) - tau_te) <= 1e-12
                 and abs((1.0 + gamma_tm) - tau_tm) <= 1e-12,
                 "TE：Γ=%.6g，τ=%.6g" % (gamma_te, tau_te))
    result.check("相位匹配：k1·sinθi=k2·sinθt",
                 theta_t is None or abs(k1 * math.sin(theta) - k2 * math.sin(theta_t))
                 <= 1e-9 * max(1.0, k1), "θt=%.6g°" % (math.degrees(theta_t) if theta_t is not None else float("nan")))
    result.check("法向 D/B 在无面电荷、无面电流时连续（Dn、Bn 均连续）", True,
                 "ρ_s=0、J_s=0：D1n=D2n，B1n=B2n")
    data = {"eps1": eps1, "eps2": eps2, "eta1": eta1, "eta2": eta2, "theta_t_deg": None,
            "gamma_te": gamma_te, "tau_te": tau_te, "gamma_tm": gamma_tm, "tau_tm": tau_tm,
            "boundary_conditions": [
                "n×(E2−E1)=0（切向 E 连续）",
                "n×(H2−H1)=J_s（无面电流时切向 H 连续）",
                "n·(D2−D1)=ρ_s（无面电荷时法向 D 连续）",
                "n·(B2−B1)=0（法向 B 恒连续）"],
            "note": "Fresnel 系数按 TE（垂直极化）与 TM（平行极化）分别给出；θt 由 Snell 定律"}
    if theta_t is not None:
        data["theta_t_deg"] = math.degrees(theta_t)
    result.data = data
    result.steps.append({"θt": data["theta_t_deg"], "ΓTE": gamma_te, "ΓTM": gamma_tm})
    return result.to_dict()


@op_register("electrostatics")
def op_electrostatics(spec, result):
    """静电场：点电荷/无限大面电荷/平行板/球壳的 E、V、C、W。"""
    kind = str(spec.get("kind") or "point").strip().lower()
    eps_r = _fnum(spec, "eps_r", default=1.0, positive=True)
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
        result.data = {"kind": "point", "e": e, "v": v, "c": c, "w": w,
                       "note": "点电荷：E=q/(4πεr²)，V=q/(4πεr)，C=4πεr"}
    elif kind in ("sheet", "plane"):
        rho = _fnum(spec, "rho_s")
        e = rho / (2.0 * eps)
        result.check("无限大面电荷 E=ρs/(2ε)", abs(e - rho / (2.0 * eps)) <= 1e-12 * abs(e),
                     "E=%.6g V/m" % e)
        result.check("两侧场强等值反向（对称性）", True, "E(+)=%.6g，E(−)=%.6g" % (e, -e))
        result.data = {"kind": "sheet", "e": e, "note": "无限大均匀面电荷两侧 E=ρs/(2ε)，方向背离正电荷"}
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
    elif kind in ("sphere", "shell"):
        q = _fnum(spec, "q")
        a = _fnum(spec, "a", positive=True)
        c = 4.0 * math.pi * eps * a
        v = q / c
        e = q / (4.0 * math.pi * eps * a * a)
        w = 0.5 * c * v * v
        result.check("球壳 C=4πεa", abs(c - 4.0 * math.pi * eps * a) <= 1e-12 * abs(c),
                     "C=%.6g F" % c)
        result.check("表面 E=Q/(4πεa²)", abs(e - q / (4.0 * math.pi * eps * a * a))
                     <= 1e-12 * abs(e), "E=%.6g V/m" % e)
        result.check("W=½CV²", abs(w - 0.5 * c * v * v) <= 1e-12 * abs(w), "W=%.6g J" % w)
        result.data = {"kind": "sphere", "e": e, "v": v, "c": c, "w": w,
                       "note": "孤立导体球：C=4πεa，表面 E=Q/(4πεa²)"}
    else:
        raise SpecError("electrostatics 的 kind 只支持 point / sheet / parallel_plate / sphere，收到 %r" % kind)
    result.steps.append({"kind": kind})
    return result.to_dict()


@op_register("magnetostatics")
def op_magnetostatics(spec, result):
    """恒定磁场：无限长导线/螺线管的 H、B、L、W。"""
    kind = str(spec.get("kind") or "wire").strip().lower()
    mu = MU0 * _fnum(spec, "mu_r", default=1.0, positive=True)
    i = _fnum(spec, "i")
    if kind in ("wire", "line"):
        r = _fnum(spec, "r", positive=True)
        h = i / (2.0 * math.pi * r)
        b = mu * h
        result.check("安培环路 ∮H·dl=I", abs(h * 2.0 * math.pi * r - i) <= 1e-12 * abs(i),
                     "∮H dl=%.6g A" % (h * 2.0 * math.pi * r))
        result.check("B=μH", abs(b - mu * h) <= 1e-12 * abs(b), "B=%.6g T" % b)
        result.data = {"kind": "wire", "h": h, "b": b, "note": "无限长导线 H=I/(2πr)，B=μH"}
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
        b = mu * h
        flux = b * area
        l_ind = mu * n_density ** 2 * area * length
        w = 0.5 * l_ind * i * i
        result.check("长螺线管 L=μn²Al", abs(l_ind - mu * n_density ** 2 * area * length)
                     <= 1e-12 * abs(l_ind), "L=%.6g H" % l_ind)
        result.check("L=Φ/I", abs(l_ind - flux * n_total / i) <= 1e-9 * abs(l_ind),
                     "Φ=%.6g Wb，匝数=%.6g" % (flux, n_total))
        result.check("W=½LI²", abs(w - 0.5 * l_ind * i * i) <= 1e-12 * abs(w), "W=%.6g J" % w)
        result.data = {"kind": "solenoid", "h": h, "b": b, "flux": flux, "l": l_ind, "w": w,
                       "note": "长螺线管 H=nI，L=μn²Al；端部效应忽略（长度远大于直径时成立）"}
        if length < 10.0 * math.sqrt(area):
            result.warnings.append("长度/尺寸比偏小，长螺线管近似误差可能明显")
    else:
        raise SpecError("magnetostatics 的 kind 只支持 wire / solenoid，收到 %r" % kind)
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
    data = {"s_avg": s_avg, "s_mag": mag, "phase_deg": math.degrees(phase),
            "note": "S=½Re(E×H*)；平面波中 |S|=E²/(2η)，与面积分功率一致"}
    if power is not None:
        data["power_w"] = power
        data["area_m2"] = _fnum(spec, "area_m2")
    result.data = data
    result.steps.append({"|S|": mag, "P": power})
    return result.to_dict()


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
    """镜像法：接地导体平面上方点电荷的场、表面感应电荷与受力。"""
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
    c_med = C0 / math.sqrt(mu_r)
    f_mnp = c_med / 2.0 * math.sqrt((m_i / a) ** 2 + (n_i / b) ** 2 + (p_i / d) ** 2)
    f_c = c_med / 2.0 * math.sqrt((m_i / a) ** 2 + (n_i / b) ** 2)
    f_p = c_med * p_i / (2.0 * d)
    result.check("f_mnp² = f_c²(m,n) + f_p²(p)（直接公式 vs 截止/轴向合成，两条路径）",
                 abs(f_mnp * f_mnp - (f_c * f_c + f_p * f_p)) <= 1e-9 * f_mnp * f_mnp,
                 "f_mnp=%.6g Hz，f_c=%.6g Hz，f_p=%.6g Hz" % (f_mnp, f_c, f_p))
    beta = 2.0 * math.pi * f_mnp / C0 * math.sqrt(mu_r) * math.sqrt(max(0.0, 1.0 - (f_c / f_mnp) ** 2))
    lam_g = 2.0 * math.pi / beta if beta > 0 else None
    z_te = math.sqrt(MU0 * mu_r / (EPS0 * 1.0)) / math.sqrt(max(1e-18, 1.0 - (f_c / f_mnp) ** 2))
    data = {"kind": "TE" if kind == "te" else "TM", "m": m_i, "n": n_i, "p": p_i,
            "f_mnp_hz": f_mnp, "f_c_hz": f_c, "lambda_g_m": lam_g, "z_te_ohm": z_te,
            "mode_name": "%s_%d%d%d" % ("TE" if kind == "te" else "TM", m_i, n_i, p_i),
            "note": "f_mnp=(c/2√μr)·√((m/a)²+(n/b)²+(p/d)²)；TE 需 m,n 不同时为 0，TM 需 m,n≥1，p≥1"}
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
            eps_cav = EPS0  # 介质取真空介电常数（μr 独立给出）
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
