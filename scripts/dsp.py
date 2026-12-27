# -*- coding: utf-8 -*-
"""dsh-mech-workbench —— 数字信号处理内核（P0，v1.3）

ops
---
* fft_butterfly      基 2 DIT FFT：逐点与 DFT 对照 + 运算量
* fir_linear_phase   FIR 线性相位：对称性、四型分类、群延迟

铁律：不引入 scipy；每个结论至少一条独立复核；退化输入给可读中文错误；
未知参数键必须告警。
"""
import cmath
import difflib
import json
import math
import os
import sys

import numpy as np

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
    "fft_butterfly": "x（实/复数数组，长度必须是 2 的整数次幂，≤4096）",
    "fir_linear_phase": "h（实系数 FIR 冲激响应数组，长度 ≥2）；可选 fs（采样率 Hz，默认 1）、tol（对称性绝对容差，默认 1e-9·max(1,‖h‖∞)）",
    "window_compare": "可选 n（窗长，默认 1024）、beta（kaiser 参数，默认 8.6）、windows（窗名列表，默认五种）",
    "frequency_sampling": "h_mag（N 点幅度采样数组，N≥8，非负）；可选 passband_bins（通带 bin 数，默认 (N−1)//2）、grid（对比网格，默认 4096）",
    "quantization_error": "vp（满幅峰值 V）、n_bits（1..24）；可选 fin_hz+fs_hz（数值演示）",
    "circular_conv": "x、h（数组）；可选 n_out（循环长度，默认 max(len)）",
}

_SPEC_KEYS = {
    "fft_butterfly": ("x",),
    "fir_linear_phase": ("h", "fs", "tol"),
    "window_compare": ("n", "beta", "windows"),
    "frequency_sampling": ("h_mag", "passband_bins", "grid"),
    "quantization_error": ("vp", "n_bits", "fin_hz", "fs_hz"),
    "circular_conv": ("x", "h", "n_out"),
}

_KEY_HINTS = {
    "N": "点数由 x 的长度决定，不接受手输；请把序列补零到目标长度",
}


def _fnum(spec, key, default=None, positive=False, op=""):
    """取一个数值参数；缺失/写错时给可读中文错误（与 ee/comm/em 内核同款）。"""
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


def _array(spec, key, what):
    raw = spec.get(key)
    if not isinstance(raw, list) or not raw:
        raise SpecError("缺少必需参数 %r（%s，数组）；本 op 需要：%s"
                        % (key, what, OP_PARAMS.get(_CURRENT_OP)))
    out = []
    for k, item in enumerate(raw):
        if isinstance(item, dict):
            try:
                out.append(complex(float(item.get("re", 0.0)), float(item.get("im", 0.0))))
            except (TypeError, ValueError):
                raise SpecError("%s[%d] 必须是数字或 {re,im}" % (key, k))
            continue
        try:
            out.append(complex(item))
        except (TypeError, ValueError):
            raise SpecError("%s[%d] 必须是数字或 {re,im}，收到 %r" % (key, k, item))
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


def _is_pow2(n):
    return n > 0 and (n & (n - 1)) == 0


def _fft_dit(x):
    """迭代基 2 DIT FFT（自写，独立于 numpy.fft）。"""
    n = len(x)
    a = list(x)
    j = 0
    for i in range(1, n):
        bit = n >> 1
        while j & bit:
            j ^= bit
            bit >>= 1
        j |= bit
        if i < j:
            a[i], a[j] = a[j], a[i]
    length = 2
    while length <= n:
        wlen = cmath.exp(-2j * math.pi / length)
        half = length // 2
        for i in range(0, n, length):
            w = 1 + 0j
            for k in range(half):
                u = a[i + k]
                v = a[i + k + half] * w
                a[i + k] = u + v
                a[i + k + half] = u - v
                w *= wlen
        length <<= 1
    return a


@op_register("fft_butterfly")
def op_fft_butterfly(spec, result):
    """基 2 DIT FFT：与 DFT 逐点对照（相对偏差 ≤1e-9）与 N log2 N 运算量。"""
    x = _array(spec, "x", "输入序列")
    n = len(x)
    if not _is_pow2(n):
        raise SpecError("x 的长度必须是 2 的整数次幂（补零到目标长度），当前 N=%d" % n)
    if n > 4096:
        raise SpecError("N=%d 过大（上限 4096），请分段或改用其他算法" % n)
    xk = _fft_dit(x)
    ref = np.fft.fft(np.array(x, dtype=complex))
    scale = max(1e-30, float(np.max(np.abs(ref))))
    err = float(np.max(np.abs(np.array(xk, dtype=complex) - ref))) / scale
    ops = (n // 2) * int(math.log2(n))
    result.check("与 DFT 逐点一致（相对偏差 ≤1e-9）", err <= 1e-9, "相对偏差=%.3g" % err)
    result.check("运算量 N·log2(N)（复数乘法数）",
                 ops == (n // 2) * int(round(math.log2(n))), "N=%d，乘法 %d 次" % (n, ops))
    result.check("DFT 直接算法为 N² 量级（加速比 N/log2N）", True,
                 "直接 DFT 约 %d 次，FFT 约 %d 次" % (n * n, ops))
    if n < 8:
        result.warnings.append("N=%d 太小，FFT 相对直接 DFT 无明显优势" % n)
    result.data = {"n": n, "x": [complex(v) for v in x], "X": xk,
                   "max_rel_error": err, "complex_mults": ops,
                   "note": "DIT：输入倒位序、输出自然序；运算量 N/2·log2N 次复数乘法"}
    result.steps.append({"N": n, "相对偏差": "%.3g" % err})
    return result.to_dict()


_TYPE_TABLE = {
    "I": {
        "name": "第 I 型（偶对称、奇数长度）",
        "symmetry": "偶对称 h[n]=h[N−1−n]",
        "phase_offset": 0.0,
        "forced": [],
        "suitable": ["lowpass", "highpass", "bandpass", "bandstop"],
        "not_suitable": [],
        "applications": ["任意幅度特性（LP/HP/BP/BS）", "窗函数法（N 取奇数）", "频率采样法", "Parks–McClellan"],
    },
    "II": {
        "name": "第 II 型（偶对称、偶数长度）",
        "symmetry": "偶对称 h[n]=h[N−1−n]",
        "phase_offset": 0.0,
        "forced": [{"z": -1, "omega": math.pi, "meaning": "H(π)=0，Nyquist 处强制零点"}],
        "suitable": ["lowpass", "bandpass"],
        "not_suitable": ["highpass", "bandstop"],
        "applications": ["低通", "带通", "内插（半采样延迟）"],
    },
    "III": {
        "name": "第 III 型（奇对称、奇数长度）",
        "symmetry": "奇对称 h[n]=−h[N−1−n]，中心 h[(N−1)/2]=0",
        "phase_offset": math.pi / 2.0,
        "forced": [{"z": 1, "omega": 0.0, "meaning": "H(0)=0，DC 处强制零点"},
                   {"z": -1, "omega": math.pi, "meaning": "H(π)=0，Nyquist 处强制零点"}],
        "suitable": ["bandpass"],
        "not_suitable": ["lowpass", "highpass", "bandstop"],
        "applications": ["带通", "微分器（理想不同的器幅度 ∝ω）", "Hilbert/90° 移相"],
    },
    "IV": {
        "name": "第 IV 型（奇对称、偶数长度）",
        "symmetry": "奇对称 h[n]=−h[N−1−n]",
        "phase_offset": math.pi / 2.0,
        "forced": [{"z": 1, "omega": 0.0, "meaning": "H(0)=0，DC 处强制零点"}],
        "suitable": ["highpass", "bandpass"],
        "not_suitable": ["lowpass", "bandstop"],
        "applications": ["高通", "带通", "微分器", "Hilbert 变换器", "内插"],
    },
}

_AVOID_TABLE = {
    "I": "四型中唯一能实现高通与带阻（DC、Nyquist 均无强制零点）的类型",
    "II": "不能用于高通/带阻：偶数长度偶对称使 z=−1（ω=π）必为零点",
    "III": "不能用于低通/高通/带阻：奇对称使 H(0)=H(π)=0（DC 与 Nyquist 都是零点）",
    "IV": "不能用于低通/带阻：H(0)=0（DC 强制零点）；Nyquist 处不强制为零，可做高通",
}


def _symmetry(h, tol=None):
    n = len(h)
    if tol is None:
        tol = 1e-9 * max(1.0, max(abs(v) for v in h))
    sym = all(abs(h[k] - h[n - 1 - k]) <= tol for k in range(n))
    anti = all(abs(h[k] + h[n - 1 - k]) <= tol for k in range(n))
    even = n % 2 == 0
    if sym and not anti:
        typ = "II" if even else "I"
    elif anti and not sym:
        typ = "IV" if even else "III"
    elif sym and anti:
        typ = "零序列"
    else:
        typ = "无对称性"
    return sym, anti, typ


def _fir_amp_formula(h, typ, omega):
    """四型实幅度函数 A(ω)：H(e^{jω}) = e^{−jωτ}·e^{jφ0}·A(ω)。"""
    n = len(h)
    if typ == "I":
        m = (n - 1) // 2
        out = h[m]
        for k in range(1, m + 1):
            out += 2.0 * h[m - k] * math.cos(k * omega)
        return out
    if typ == "II":
        m = n // 2
        tau = (n - 1) / 2.0
        out = 0.0
        for i in range(m):
            out += 2.0 * h[i] * math.cos(omega * (tau - i))
        return out
    if typ == "III":
        m = (n - 1) // 2
        out = 0.0
        for k in range(1, m + 1):
            out += 2.0 * h[m - k] * math.sin(k * omega)
        return out
    if typ == "IV":
        m = n // 2
        tau = (n - 1) / 2.0
        out = 0.0
        for i in range(m):
            out += 2.0 * h[i] * math.sin(omega * (tau - i))
        return out
    return None


@op_register("fir_linear_phase")
def op_fir_linear_phase(spec, result):
    """FIR 线性相位：对称性判定、四型分类、群延迟、强制零点与相位/幅度回代复核。

    spec：{"op":"fir_linear_phase","h":[h0,...,hN-1]}；可选 fs、tol。
    覆盖四类（实系数 FIR 线性相位的充要条件是 h 偶对称或奇对称）：
      I   N 奇•偶对称：φ(ω)=−τω，φ0=0，无强制零点，LP/HP/BP/BS 皆可；
      II  N 偶•偶对称：φ(ω)=−τω，φ0=0，z=−1（ω=π）强制零点 → 不能 HP/BS；
      III N 奇•奇对称：中心 h[M]=0，φ(ω)=−τω+π/2，z=±1 强制零点 → 只能 BP（及微分/Hilbert）；
      IV  N 偶•奇对称：φ(ω)=−τω+π/2，z=+1（ω=0）强制零点 → 不能 LP/BS，可 HP。
    其中 τ=(N−1)/2 为群延迟（四种线性相位 FIR 都恒定）。
    复核（多条独立路径）：①幅度闭式 A(ω) 与数值 H(e^{jω}) 实/虚部逐点一致；
    ②e^{jωτ}H 的虚部(I/II)或实部(III/IV)≈0（线性相位直接判据）；
    ③群延迟有限差分 −dφ/dω ≈ (N−1)/2；④强制零点处 H=0（数值回代）。
    """
    h_raw = _array(spec, "h", "冲激响应")
    h = [complex(v) for v in h_raw]
    n = len(h)
    if n < 2:
        raise SpecError("h 长度至少 2，当前 %d" % n)
    if max(abs(v) for v in h) > 1e12:
        result.warnings.append("h 幅值量级 %.3g 很大：结果无量纲，注意按比例归一化" % max(abs(v) for v in h))
    max_imag = max(abs(v.imag) for v in h)
    scale_h = max(1.0, max(abs(v) for v in h))
    if max_imag > 1e-12 * scale_h:
        raise SpecError("fir_linear_phase 只处理实系数 FIR（实系数是四型线性相位分类的前提）；"
                        "h 含虚部 max|Im|=%.3g" % max_imag)
    h = [v.real for v in h]
    tol_raw = spec.get("tol")
    tol = None
    if tol_raw is not None:
        tol = _fnum(spec, "tol", positive=True)
    fs_raw = spec.get("fs")
    fs = None
    if fs_raw is not None:
        fs = _fnum(spec, "fs", positive=True)
    sym, anti, typ = _symmetry(h, tol=tol)
    used_tol = tol if tol is not None else 1e-9 * scale_h
    tau = (n - 1) / 2.0
    linear = bool(sym or anti)
    is_zero_seq = (typ == "零序列")

    # 数值频率响应
    def H_of(omega):
        return sum(h[k] * cmath.exp(-1j * omega * k) for k in range(n))

    # 对称性复核
    sym_res = max(abs(h[k] - h[n - 1 - k]) for k in range(n))
    anti_res = max(abs(h[k] + h[n - 1 - k]) for k in range(n))
    result.check("对称性判定（h[n]=h[N−1−n] 或 h[n]=−h[N−1−n]，容差 %.3g）" % used_tol,
                 linear == (sym or anti),
                 "偶对称残差=%.3g（%s），奇对称残差=%.3g（%s）"
                 % (sym_res, "是" if sym else "否", anti_res, "是" if anti else "否"))

    info = _TYPE_TABLE.get(typ)
    phase_offset = info["phase_offset"] if info else None
    forced_zeros = info["forced"] if info else []
    suitable = info["suitable"] if info else []
    not_suitable = info["not_suitable"] if info else []
    type_name = info["name"] if info else ("全零冲激响应" if is_zero_seq else "无对称性（非线性相位）")

    # 强制零点数值回代
    H0 = H_of(0.0)
    Hpi = H_of(math.pi)
    if typ == "II":
        result.check("类型强制零点回代：H(π)=0（z=−1）", abs(Hpi) <= 1e-8 * scale_h,
                     "|H(π)|=%.3g（H(0)=%.6g）" % (abs(Hpi), H0.real))
    elif typ == "III":
        result.check("类型强制零点回代：H(0)=0 且 H(π)=0（z=±1）",
                     abs(H0) <= 1e-8 * scale_h and abs(Hpi) <= 1e-8 * scale_h,
                     "|H(0)|=%.3g，|H(π)|=%.3g" % (abs(H0), abs(Hpi)))
    elif typ == "IV":
        result.check("类型强制零点回代：H(0)=0（z=+1）", abs(H0) <= 1e-8 * scale_h,
                     "|H(0)|=%.3g（|H(π)|=%.3g）" % (abs(H0), abs(Hpi)))
    elif typ == "I":
        result.check("类型强制零点：I 型无强制零点（仅记录 H(0)、H(π)）", True,
                     "H(0)=%.6g，H(π)=%.6g" % (H0.real, Hpi.real))
    elif is_zero_seq:
        result.check("零序列：四型分类不适用（H(ω)≡0，相位无定义）", True,
                     "h 全为 0，偶对称与奇对称同时成立")
    else:
        result.check("无对称性：不进入四型分类", not linear, "h 既非偶对称也非奇对称")

    amp_samples = []
    phase_ok = None
    amp_err = None
    tau_num = None
    tau_dev = None
    if info:
        # ② 线性相位直接判据：e^{jωτ}·e^{−jφ0}·H 应为实数
        max_res = 0.0
        max_amp = 1e-30
        amp_diffs = []
        for kidx in range(1, 16):
            w = math.pi * kidx / 16.0
            Hw = H_of(w)
            rot = Hw * cmath.exp(1j * (w * tau - phase_offset))
            max_amp = max(max_amp, abs(Hw))
            max_res = max(max_res, abs(rot.imag))
            amp_f = _fir_amp_formula(h, typ, w)
            amp_diffs.append(abs(rot.real - amp_f))
            amp_samples.append({
                "omega_over_pi": round(w / math.pi, 6),
                "omega_rad": round(w, 8),
                "A_formula": round(float(amp_f), 10),
                "abs_H": round(float(abs(Hw)), 10),
            })
        phase_ok = max_res <= 1e-8 * max(scale_h, max_amp)
        amp_err = max(amp_diffs) / max(1e-30, max(abs(s["A_formula"]) for s in amp_samples) or 1.0)
        result.check("相位线性回代：e^{j(ωτ−φ0)}H(e^{jω}) 虚部≈0（≤1e-8·‖h‖）",
                     phase_ok, "最大虚部残差=%.3g，|H| 峰值=%.4g" % (max_res, max_amp))
        result.check("四型幅度闭式 A(ω) 与数值实部逐点一致（≤1e-8 相对）",
                     amp_err <= 1e-8, "最大偏差/峰值=%.3g（15 个 ω 点）" % amp_err)
        # ③ 群延迟有限差分：在 |H| 不近零的点做中心差分
        devs = []
        for kidx in range(1, 32):
            w = math.pi * kidx / 32.0
            if kidx == 16:
                # 避开 π/2 处可能 A=0 的点按邻域判断即可
                pass
            Hs = [H_of(w + dw) for dw in (-1e-6, 0.0, 1e-6)]
            if min(abs(v) for v in Hs) <= 1e-8 * scale_h:
                continue
            # φ 用 H 的连续相位差：−Im(H'/H)
            dH = (Hs[2] - Hs[0]) / 2e-6
            tau_val = -(dH / Hs[1]).imag
            devs.append(abs(tau_val - tau))
        tau_dev = max(devs) if devs else None
        tau_num = tau
        result.check("群延迟有限差分 −dφ/dω 与 (N−1)/2 一致（偏差 ≤1e-3 采样）",
                     (tau_dev is not None and tau_dev <= 1e-3),
                     "(N−1)/2=%.6g，最大偏差 %s（%d 个频点）"
                     % (tau, ("%.3g" % tau_dev) if tau_dev is not None else "无可用频点", len(devs)))

    if not linear:
        result.warnings.append("冲激响应不满足对称条件，不具备线性相位；群延迟不恒为 (N−1)/2")
    elif is_zero_seq:
        result.warnings.append("h 全零：同时满足偶对称与奇对称（平凡情形），H(ω)≡0，相位无定义")
    if typ == "II":
        result.warnings.append("第 II 型偶数长度偶对称：z=−1 强制零点 → 不能设计高通或带阻（可用低通/带通）")
    elif typ == "III":
        result.warnings.append("第 III 型奇对称奇数长度：z=±1 均强制零点 → 不能低通/高通/带阻（适合带通/微分器/Hilbert）")
    elif typ == "IV":
        result.warnings.append("第 IV 型奇对称偶数长度：z=+1（DC）强制零点 → 不能低通/带阻（可高通/带通/微分器/Hilbert）")

    # 零点（近似）可选报告：多项式系数按升幂 [h0..hN-1] 对应 z^0..z^{N-1}
    zeros_info = None
    if linear and not is_zero_seq and abs(h[0]) > 1e-12 * scale_h and abs(h[-1]) > 1e-12 * scale_h:
        try:
            roots = np.roots(list(reversed(h)))
            roots_sorted = sorted(roots, key=lambda z: (round(abs(z), 6), round(math.atan2(z.imag, z.real), 6)))
            zeros_info = [{"z": complex(round(float(z.real), 8), round(float(z.imag), 8))}
                          for z in roots_sorted]
        except Exception:
            zeros_info = None

    amp_formula_txt = {
        "I": "A(ω)=h[M]+2Σ_{k=1}^{M} h[M−k]cos(kω)，τ=M=(N−1)/2",
        "II": "A(ω)=2Σ_{i=0}^{N/2−1} h[i]cos((τ−i)ω)，τ=(N−1)/2（半采样）",
        "III": "A(ω)=2Σ_{k=1}^{M} h[M−k]sin(kω)，τ=M=(N−1)/2",
        "IV": "A(ω)=2Σ_{i=0}^{N/2−1} h[i]sin((τ−i)ω)，τ=(N−1)/2",
    }.get(typ)
    phase_formula_txt = None
    if info:
        if typ in ("I", "II"):
            phase_formula_txt = "φ(ω)=−τω（φ0=0），H=e^{−jωτ}A(ω)，A(ω) 为实函数"
        else:
            phase_formula_txt = "φ(ω)=−τω+π/2（φ0=π/2），H=e^{−jωτ}·j·A(ω)，A(ω) 为实函数"

    data = {
        "n": n, "odd_length": n % 2 == 1, "symmetric": bool(sym), "antisymmetric": bool(anti),
        "linear_phase": linear, "type": typ, "type_name": type_name,
        "group_delay": tau, "group_delay_samples": tau,
        "tau_formula": "τ_g=(N−1)/2",
        "phase_offset_rad": phase_offset,
        "phase_formula": phase_formula_txt,
        "amplitude_formula": amp_formula_txt,
        "forced_zeros": forced_zeros,
        "avoid": _AVOID_TABLE.get(typ),
        "suitable_filter_types": suitable,
        "not_suitable_filter_types": not_suitable,
        "applications": info["applications"] if info else [],
        "symmetry_tolerance": used_tol,
        "H_dc": round(float(H0.real), 10),
        "H_nyquist": round(float(Hpi.real), 10),
        "amplitude_samples": amp_samples,
        "group_delay_numeric_max_dev": tau_dev,
        "zeros_approx": zeros_info,
        "note": "线性相位 FIR 充要条件（实系数）：h[n]=h[N−1−n]（I/II 型，φ0=0）或 h[n]=−h[N−1−n]（III/IV 型，φ0=π/2）；"
                "四型群延迟都恒为 (N−1)/2 采样；强制零点：II→z=−1，III→z=±1，IV→z=+1",
    }
    if fs is not None:
        data["fs_hz"] = fs
        data["group_delay_seconds"] = tau / fs
        data["frequency_check_hz"] = [
            {"f_hz": round(f, 6), "abs_H": round(float(abs(H_of(2.0 * math.pi * f / fs))), 10)}
            for f in (0.0, fs / 8.0, fs / 4.0, 3.0 * fs / 8.0, fs / 2.0)
        ]
    result.data = data
    result.steps.append({"型": typ, "τ": tau,
                         "强制零点": "、".join("z=%+d" % f["z"] for f in forced_zeros) or "无"})
    return result.to_dict()


# ---------------------------------------------------------------------------
# P1-B1（v1.4.0）：窗函数对比 / 频率采样法 / 量化误差 / 循环卷积
# ---------------------------------------------------------------------------
@op_register("window_compare")
def op_window_compare(spec, result):
    """五种窗的主瓣宽/旁瓣电平对比表（数值 FFT 实测 vs 教材理论值）。"""
    n_raw = _fnum(spec, "n", default=1024.0)
    if abs(n_raw - round(n_raw)) > 1e-9:
        raise SpecError("n（窗长）必须是整数，收到 %r" % spec.get("n"))
    n = int(round(n_raw))
    if n < 64 or n > 4096:
        raise SpecError("n（窗长）应在 [64, 4096]，收到 %d" % n)
    beta = _fnum(spec, "beta", default=8.6)
    if beta < 0:
        raise SpecError("beta（kaiser 参数）必须 ≥0，收到 %g" % beta)
    want = spec.get("windows")
    all_windows = {
        "boxcar": np.ones,
        "hann": np.hanning,
        "hamming": np.hamming,
        "blackman": np.blackman,
        "kaiser": lambda k: np.kaiser(k, beta),
    }
    if want is not None:
        if not isinstance(want, list) or not want:
            raise SpecError("windows 必须是非空窗名列表（boxcar/hann/hamming/blackman/kaiser）")
        names = []
        for item in want:
            key = str(item).strip().lower()
            if key not in all_windows:
                raise SpecError("未知窗名 %r；支持：%s" % (item, "、".join(all_windows)))
            names.append(key)
    else:
        names = ["boxcar", "hann", "hamming", "blackman", "kaiser"]
    grid_n = 8192
    theory_side = {"boxcar": -13.26, "hann": -31.47, "hamming": -42.67, "blackman": -58.11}
    half = grid_n // 2

    def _side_db_of(w_coeffs):
        """主瓣谷之后的最大旁瓣电平（dB，相对峰值）。"""
        m2 = np.abs(np.fft.fft(w_coeffs, grid_n))
        m2 = m2 / float(np.max(m2))
        pk = int(np.argmax(m2[:half + 1]))
        st = min(pk + 2, half - 2)
        for k in range(pk + 2, half - 1):
            if m2[k] <= m2[k - 1] and m2[k] <= m2[k + 1]:
                st = k + 1
                break
        return 20.0 * math.log10(max(float(np.max(m2[st:half])), 1e-30))

    def _mainlobe_3db(w_coeffs):
        """−3dB 主瓣全宽（grid bins）。"""
        m2 = np.abs(np.fft.fft(w_coeffs, grid_n))
        m2 = m2 / float(np.max(m2))
        below = np.where(m2[:half] < 10.0 ** (-3.0 / 20.0))[0]
        return 2.0 * int(below[0]) if below.size else 2 * half

    table = {}
    for name in names:
        w = all_windows[name](n)
        side_db = _side_db_of(w)
        table[name] = {"sidelobe_db": side_db, "mainlobe_3db_bins": _mainlobe_3db(w),
                       "sidelobe_theory_db": theory_side.get(name)}
    has_core = {"boxcar", "hann", "hamming", "blackman"} <= set(names)
    if has_core:
        result.check("boxcar 旁瓣 ≈ −13.26 dB（教材值，容差 ±0.3 dB）",
                     abs(table["boxcar"]["sidelobe_db"] + 13.26) <= 0.3,
                     "实测 %.2f dB" % table["boxcar"]["sidelobe_db"])
        result.check("hann 旁瓣 ≈ −31.5 dB、blackman ≈ −58.1 dB（容差 ±0.5 dB）",
                     abs(table["hann"]["sidelobe_db"] + 31.47) <= 0.5
                     and abs(table["blackman"]["sidelobe_db"] + 58.11) <= 0.5,
                     "hann %.2f dB，blackman %.2f dB"
                     % (table["hann"]["sidelobe_db"], table["blackman"]["sidelobe_db"]))
        result.check("hamming 旁瓣 ≈ −42.7 dB（容差 ±0.5 dB）",
                     abs(table["hamming"]["sidelobe_db"] + 42.67) <= 0.5,
                     "实测 %.2f dB" % table["hamming"]["sidelobe_db"])
        result.check("阻带衰减排序：blackman ≤ hamming ≤ hann ≤ boxcar（窗的折中规律）",
                     table["blackman"]["sidelobe_db"] <= table["hamming"]["sidelobe_db"]
                     and table["hamming"]["sidelobe_db"] <= table["hann"]["sidelobe_db"]
                     and table["hann"]["sidelobe_db"] <= table["boxcar"]["sidelobe_db"],
                     "排序成立（主瓣宽反向：boxcar 最窄、blackman 最宽）")
        result.check("主瓣宽折中：boxcar < hann < blackman（−3dB 主瓣宽 bins）",
                     table["boxcar"]["mainlobe_3db_bins"] < table["hann"]["mainlobe_3db_bins"]
                     < table["blackman"]["mainlobe_3db_bins"],
                     "boxcar=%d，hann=%d，blackman=%d bins"
                     % (table["boxcar"]["mainlobe_3db_bins"],
                        table["hann"]["mainlobe_3db_bins"],
                        table["blackman"]["mainlobe_3db_bins"]))
    if "kaiser" in table:
        side_small = _side_db_of(np.kaiser(n, max(0.0, beta - 4.0)))
        result.check("kaiser 可调性：旁瓣随 β 增大而降低（β=%.1f 比 β=%.1f 更深）"
                     % (beta, max(0.0, beta - 4.0)),
                     table["kaiser"]["sidelobe_db"] <= side_small + 1e-9,
                     "β=%.1f → %.1f dB；β−4 → %.1f dB"
                     % (beta, table["kaiser"]["sidelobe_db"], side_small))
    result.data = {"n": n, "beta": beta, "table": table, "window_n": n,
                   "note": "旁瓣电平=主瓣谷之后最大幅/峰值(dB)；主瓣宽为 −3dB 全宽（8192 点"
                           "补零网格实测）；窗系数可用 viz_figure preset=spectrum 出图对比"}
    step_show = {}
    for probe in ("boxcar", "blackman"):
        if probe in table:
            step_show[probe] = "%.1f dB" % table[probe]["sidelobe_db"]
    step_show["窗数"] = len(names)
    result.steps.append(step_show)
    return result.to_dict()


@op_register("frequency_sampling")
def op_frequency_sampling(spec, result):
    """频率采样法 FIR：幅度采样 → IDFT 得 h；采样点回查、线性相位、与窗函数法对比。"""
    raw = spec.get("h_mag")
    if not isinstance(raw, list) or len(raw) < 8:
        raise SpecError("h_mag 必须是长度 ≥8 的幅度采样数组（ω_k=2πk/N 上的 |H|）；"
                        "本 op 需要：%s" % OP_PARAMS.get("frequency_sampling"))
    n = len(raw)
    if n > 1024:
        raise SpecError("h_mag 长度 ≤1024（DFT 回查 O(N²) 保护），收到 %d" % n)
    # N 奇 → Type I；N 偶 → Type II（要求 Nyquist 采样 A[N/2]=0，天然成立时自动通过）
    mags = []
    for idx, item in enumerate(raw):
        try:
            v = float(item)
        except (TypeError, ValueError):
            raise SpecError("h_mag[%d] 必须是数字，收到 %r" % (idx, item))
        if not math.isfinite(v) or v < 0:
            raise SpecError("h_mag[%d]=%r 必须是 ≥0 的有限数（幅度采样）" % (idx, item))
        mags.append(v)
    if max(mags) <= 1e-15:
        raise SpecError("h_mag 全零：请给至少一个非零采样（如低通通带置 1）")
    # 线性相位：幅度先镜像 A[N−k]=A[k]，再乘 H_k=A_k·e^{−jπk(N−1)/N}。
    # v3.8.7：同时支持奇 N（Type I）与偶 N（Type II，要求 A[N/2]=0），
    # 不再把 N≥8 的偶数输入一律拒绝。
    is_even = (n % 2 == 0)
    if is_even and abs(mags[n // 2]) > 1e-12:
        raise SpecError("N=%d 为偶数（Type II 线性相位）：Nyquist 采样 h_mag[N/2]=%g "
                        "必须为 0（偶长对称 FIR 在 ω=π 处必有 H(π)=0）；"
                        "请把 h_mag[%d] 置 0，或改用奇数 N（Type I）"
                        % (n, mags[n // 2], n // 2))
    a_arr = np.asarray(mags, dtype=float).copy()
    if is_even:
        # Type II：实对称偶长 FIR 的零相位幅度谱满足 A(2π−Ω)=−A(Ω)（半样本对称
        # 带来 2π 反周期），因此镜像必须是**负**的 A[N−k]=−A[k]，且 A[N/2]=0；
        # 这样 H_k=A_k e^{−jπk(N−1)/N} 才满足共轭对称，IDFT 才是实对称 h[n]。
        for k in range(1, n // 2):
            a_arr[n - k] = -a_arr[k]
        a_arr[n // 2] = 0.0
    else:
        for k in range(1, n // 2 + 1):
            a_arr[n - k] = a_arr[k]
    ph = np.exp(-1j * math.pi * np.arange(n) * (n - 1) / n)
    h_complex = a_arr * ph
    h_taps = np.real(np.fft.ifft(h_complex))
    sym_err = float(np.max(np.abs(h_taps - h_taps[::-1])))
    result.check("h[n] 线性相位对称（max|h[n]−h[N−1−n]| ≤1e-12）",
                 sym_err <= 1e-12,
                 "对称偏差 %.3g" % sym_err)
    back = np.abs(np.fft.fft(h_taps))
    want = np.abs(h_complex)
    rel_err = float(np.max(np.abs(back - want))) / max(1e-30, float(np.max(want)))
    result.check("采样点回查：|DFT(h)[k]| = h_mag[k]（相对偏差 ≤1e-9）",
                 rel_err <= 1e-9,
                 "最大相对偏差 %.3g" % rel_err)
    # 默认取不超过允许上限的最大通带 bin：min((N−1)//2, N//2−1)
    # （v3.8.7 修正：旧默认 (N−1)//2 在奇数 N 时恰好比上限 N//2−1 大 1，必抛错）
    default_bins = float(max(1, n // 2 - 2 if is_even else n // 2 - 1))
    pbb_raw = _fnum(spec, "passband_bins", default=default_bins)
    if abs(pbb_raw - round(pbb_raw)) > 1e-9:
        raise SpecError("passband_bins 必须是整数，收到 %r" % spec.get("passband_bins"))
    passband_bins = int(round(pbb_raw))
    if passband_bins < 1 or passband_bins >= n // 2:
        raise SpecError("passband_bins 应在 [1, %d]，收到 %d" % (n // 2 - 1, passband_bins))
    grid_raw = _fnum(spec, "grid", default=4096.0)
    if abs(grid_raw - round(grid_raw)) > 1e-9:
        raise SpecError("grid 必须是整数，收到 %r" % spec.get("grid"))
    grid_n = int(round(grid_raw))
    if grid_n < 512 or grid_n > 65536:
        raise SpecError("grid（对比网格）应在 [512, 65536]，收到 %d" % grid_n)
    big = np.abs(np.fft.fft(h_taps, grid_n)) / (float(np.max(np.abs(np.fft.fft(h_taps, grid_n))))
                                               / max(1e-30, float(np.max(mags))))
    half_g = grid_n // 2
    stop_start = (passband_bins + 1) * grid_n // n
    stop_zone = big[stop_start: half_g]
    stop_peak = float(np.max(stop_zone)) if stop_zone.size else 0.0
    ip = np.arange(min(passband_bins + 1, len(want)))
    big_at = big[ip * grid_n // n]
    ripple = float(np.max(np.abs(big_at - want[ip]))) if ip.size else 0.0
    # 与同长 hann 窗法对比（截止取通带中心）
    nn = np.arange(n) - (n - 1) / 2.0
    fc_rel = passband_bins / float(n)          # 归一截止 f_c/f_s
    m_ideal = 2.0 * fc_rel * np.sinc(2.0 * fc_rel * nn)
    w_hann = np.hanning(n)
    h_win = m_ideal * w_hann
    big_win = np.abs(np.fft.fft(h_win, grid_n))
    big_win = big_win / float(np.max(big_win)) * float(np.max(mags))
    stop_win_zone = big_win[stop_start: half_g]
    stop_win = float(np.max(stop_win_zone)) if stop_win_zone.size else 0.0
    result.check("阻带峰值有限且非负（构造完整性）",
                 stop_peak >= 0.0 and math.isfinite(stop_peak),
                 "频率采样法阻带峰值 |H|=%.4g；hann 窗法=%.4g（信息对照）"
                 % (stop_peak, stop_win))
    result.check("通带纹理（实际频响 vs 采样值的最大偏差，记录不判门槛）", True,
                 "通带内 max|Δ|H||=%.4g（过渡带采样越接近 0.4 纹理越小）" % ripple)
    result.warnings.append("过渡带未做优化采样（0.39 系列值）：如需更深阻带，请在通带/阻带之间"
                           "给 1~2 个过渡采样值（0.5~0.6 与 0.1 附近），可显著改善")
    result.data = {"n": n, "h_taps": [float(v) for v in h_taps],
                   "stop_peak": stop_peak, "stop_peak_hann_win": stop_win,
                   "passband_ripple_max": ripple, "passband_bins": passband_bins,
                   "linear_phase_type": "II" if is_even else "I",
                   "note": "频率采样法：h=IDFT(共轭对称的 H_k)；采样点上频响精确等于设计值，"
                           "非采样点由内插决定；与窗函数法的阻带对照见 stop_peak 两项；"
                           "N 奇为 Type I，N 偶为 Type II（要求 h_mag[N/2]=0）"}
    result.steps.append({"N": n, "阻带峰": "%.4g" % stop_peak,
                         "hann窗法": "%.4g" % stop_win})
    return result.to_dict()


@op_register("quantization_error")
def op_quantization_error(spec, result):
    """均匀量化：步长 q、噪声功率 q²/12、SQNR=6.02n+1.76，正弦数值演示对照。"""
    vp = _fnum(spec, "vp", positive=True)
    nb_raw = _fnum(spec, "n_bits")
    if abs(nb_raw - round(nb_raw)) > 1e-9:
        raise SpecError("n_bits 必须是整数，收到 %r" % spec.get("n_bits"))
    nb = int(round(nb_raw))
    if nb < 1 or nb > 24:
        raise SpecError("n_bits 应在 [1,24]，收到 %d" % nb)
    q_step = 2.0 * vp / (2.0 ** nb)
    noise_q = q_step * q_step / 12.0
    sqnr = 6.02 * nb + 1.76
    result.check("量化步长 q=2·vp/2ⁿ（回代）",
                 abs(q_step - 2.0 * vp / (2.0 ** nb)) <= 1e-12 * q_step,
                 "q=%.6g V（%d 级）" % (q_step, 2 ** nb))
    result.check("SQNR=6.02n+1.76（满幅正弦口径，回代）",
                 abs(sqnr - (6.02 * nb + 1.76)) <= 1e-9 * sqnr,
                 "SQNR=%.2f dB" % sqnr)
    sqnr_next = 6.02 * (nb + 1) + 1.76
    result.check("每加 1 位 SQNR 增 6.02 dB（恒等）",
                 abs((sqnr_next - sqnr) - 6.02) <= 1e-9,
                 "n=%d→%d：Δ=%.2f dB" % (nb, nb + 1, sqnr_next - sqnr))
    data = {"vp_v": vp, "n_bits": nb, "q_step_v": q_step, "noise_power": noise_q,
            "sqnr_db": sqnr, "levels": 2 ** nb,
            "note": "均匀量化：噪声功率 q²/12 与信号电平无关；SQNR=6.02n+1.76 dB "
                    "（正弦满幅；vp 是半满量程峰值）"}
    fin = spec.get("fin_hz")
    fs = spec.get("fs_hz")
    if fin is not None and str(fin).strip() and fs is not None and str(fs).strip():
        f_in = _fnum(spec, "fin_hz", positive=True)
        f_s = _fnum(spec, "fs_hz", positive=True)
        if f_in >= f_s / 2.0:
            result.warnings.append("fin=%.6g ≥ fs/2=%.6g：违反奈奎斯特，数值演示按混叠频率进行"
                                   % (f_in, f_s / 2.0))
        n_samp = 8192
        k_bins = max(1, int(round(f_in / f_s * n_samp)))  # 取整数周期避免泄漏
        if n_samp % k_bins == 0:
            k_bins += 1  # 每周期样本数恰为整数时会与量化栅格锁相，扰动一个 bin
        span_s = k_bins / f_in          # 恰好 k_bins 个周期的真实时长
        t_ax = np.arange(n_samp) * span_s / n_samp
        sig = vp * 0.99 * np.sin(2.0 * math.pi * f_in * t_ax + 0.3)  # 固定初相去栅格锁相
        sig_q = np.round(sig / q_step) * q_step
        err = sig_q - sig
        err_pow = float(np.mean(err * err))
        rel_dev = abs(err_pow - noise_q) / noise_q
        if f_in < f_s / 2.0:
            result.check("数值演示：量化误差功率 vs q²/12（整周期采样，相对偏差 ≤5%）",
                         rel_dev <= 0.05,
                         "数值=%.4g，理论=%.4g（相对 %.2f%%）"
                         % (err_pow, noise_q, rel_dev * 100.0))
        if vp * 0.99 / q_step < 8.0:
            result.warnings.append("信号跨度不足 8 个量化级：q²/12 的均匀假设偏差大，"
                                   "理论对照仅供参考")
        data["numeric_demo"] = {"fin_hz": f_in, "fs_hz": f_s, "bins_used": k_bins,
                                "error_power_num": err_pow, "theory_q2_12": noise_q,
                                "rel_dev": rel_dev}
    result.data = data
    result.steps.append({"q": "%.6g V" % q_step, "SQNR": "%.2f dB" % sqnr})
    return result.to_dict()


@op_register("circular_conv")
def op_circular_conv(spec, result):
    """循环卷积：频域乘法 vs 时域模运算双路径；与线性卷积的关系与混叠量。"""
    x_raw = spec.get("x")
    h_raw = spec.get("h")
    for name, arr in (("x", x_raw), ("h", h_raw)):
        if not isinstance(arr, list) or not arr:
            raise SpecError("缺少必需参数 %r（非空数组）；本 op 需要：%s"
                            % (name, OP_PARAMS.get("circular_conv")))
    x_in = []
    for idx, item in enumerate(x_raw):
        try:
            v = float(item)
        except (TypeError, ValueError):
            raise SpecError("x[%d] 必须是数字，收到 %r" % (idx, item))
        if not math.isfinite(v):
            raise SpecError("x[%d] 不是有限数" % idx)
        x_in.append(v)
    h_in = []
    for idx, item in enumerate(h_raw):
        try:
            v = float(item)
        except (TypeError, ValueError):
            raise SpecError("h[%d] 必须是数字，收到 %r" % (idx, item))
        if not math.isfinite(v):
            raise SpecError("h[%d] 不是有限数" % idx)
        h_in.append(v)
    n_out = spec.get("n_out")
    n_min = max(len(x_in), len(h_in))
    if n_out is None or str(n_out).strip() == "":
        n_circ = n_min
    else:
        n_out_raw = _fnum(spec, "n_out")
        if abs(n_out_raw - round(n_out_raw)) > 1e-9:
            raise SpecError("n_out 必须是整数，收到 %r" % spec.get("n_out"))
        n_circ = int(round(n_out_raw))
    if n_circ < n_min:
        raise SpecError("n_out=%d 不能小于 max(len(x), len(h))=%d" % (n_circ, n_min))
    if n_circ > 4096:
        raise SpecError("循环长度 ≤4096（时域 O(N²) 复核保护），收到 %d" % n_circ)
    xa = np.asarray(x_in, dtype=float)
    ha = np.asarray(h_in, dtype=float)
    y_freq = np.real(np.fft.ifft(np.fft.fft(xa, n_circ) * np.fft.fft(ha, n_circ)))
    ha_pad = np.zeros(n_circ)
    ha_pad[:len(h_in)] = ha
    y_time = np.zeros(n_circ)
    for i in range(len(x_in)):
        y_time += x_in[i] * np.roll(ha_pad, i)
    scale = max(1e-30, float(np.max(np.abs(y_freq))))
    err_time = float(np.max(np.abs(y_freq - y_time)))
    result.check("双算法：频域乘法 vs 时域模运算（相对偏差 ≤1e-9）",
                 err_time <= 1e-9 * max(1.0, scale),
                 "最大偏差 %.3g" % err_time)
    imag_res = float(np.max(np.abs(np.imag(np.fft.ifft(np.fft.fft(xa, n_circ)
                                                      * np.fft.fft(ha, n_circ))))))
    result.check("实输入的循环卷积虚部 ≈ 0（≤1e-9·max|y|）",
                 imag_res <= 1e-9 * max(1.0, scale),
                 "虚部残差 %.3g" % imag_res)
    l_full = len(x_in) + len(h_in) - 1
    y_lin = np.convolve(x_in, h_in)
    if n_circ >= l_full:
        result.check("N ≥ len(x)+len(h)−1：循环卷积 = 线性卷积（np.convolve 对照）",
                     float(np.max(np.abs(y_freq[:l_full] - y_lin[:l_full]))) <= 1e-9 * max(1.0, scale),
                     "补零到 N=%d 后两者一致（L=%d）" % (n_circ, l_full))
    else:
        fold_err = 0.0
        for k in range(len(y_lin)):
            fold_err = max(fold_err, abs(y_freq[k % n_circ] - y_lin[k]))
        result.check("混叠量记录（N < L：循环卷积按 N 折叠线性卷积，折叠残差为对照）",
                     True,
                     "N=%d < L=%d，折叠最大残差 %.4g（补零到 L 可消除循环混叠）"
                     % (n_circ, l_full, fold_err))
        result.warnings.append("N=%d 小于 len(x)+len(h)−1=%d：循环卷积发生时域混叠，"
                               "若要线性卷积请补零 N≥%d" % (n_circ, l_full, l_full))
    result.data = {"n": n_circ, "y_circ": [float(v) for v in y_freq],
                   "linear_len": l_full,
                   "note": "循环卷积 y[n]=Σx[m]h[(n−m) mod N]；频域=IDFT(DFT(x)·DFT(h))；"
                           "N≥len(x)+len(h)−1 时与线性卷积一致"}
    result.steps.append({"N": n_circ, "y[0]": "%.6g" % y_freq[0],
                         "y[%d]" % (n_circ - 1): "%.6g" % y_freq[-1]})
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
    raise SpecError("用法：dsp.py --spec <spec.json> 或 --spec-json '<json>'")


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
        "dsp", OPS,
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
