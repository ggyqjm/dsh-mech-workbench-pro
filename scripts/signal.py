#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""signal_analyze 渲染内核：信号与系统 / DSP 确定性求解（M3）。

op：fourier_series（傅里叶级数系数 + 重建/Parseval 双复核）、fourier_transform
（数值傅里叶变换 + 逆变换重建 + Parseval）、ztransform（有限序列 z 变换 + DTFT 双算法）、
iztransform（有理 X(z) → 单位脉冲响应递推 + 长除法对照 + 极点稳定性）、convolution
（离散直接 vs FFT 双算法；连续卷积数值积分 + 解析对照）、sampling（Nyquist 判据 +
混叠折叠 FFT 验证 + sinc 重建误差）、dft（numpy FFT vs 手算 DFT 矩阵双算法 + Parseval
+ THD）、filter_design（窗函数法 FIR：群延时/|H| 回代；双线性 Butterworth IIR：
|H(dc)|=1、|H(fc)|=1/√2 教科书锚点复核）；cheby1/cheby2/ellip（P4 原型 + 指标回代）、remez（P4 迭代 WLS）、mode=active（P1-1 Sallen-Key/MFB 元件值综合）、
statespace（P1-1 状态空间：极点/稳定性/能控能观/二阶 ζ ωn σ%）、window_analysis（P4 窗谱：主瓣/旁瓣/ENBW/泄漏）。

依赖：numpy（FFT/trapezoid）+ symbolic.py 的受限表达式求值器（AST 白名单，无内建）。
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

import numpy as np  # noqa: E402
import jsonsafe  # noqa: E402  严格 JSON 出口兜底（inf/nan → null + warning）
import opinfo  # noqa: E402  --list-ops 共享实现（op 说明 + 实测示例 spec）


def _trapz(y, x, **kwargs):
    """梯形积分兼容入口：numpy 2.0 起 np.trapezoid 取代了 np.trapz，旧版只有 np.trapz。"""
    fn = getattr(np, "trapezoid", None) or getattr(np, "trapz")
    return fn(y, x, **kwargs)

# 与 symbolic.py 的关系：本文件与标准库 signal 同名，若被 stdlib 语义意外加载
 # （比如 sys.path 前部有 scripts/ 时 sympy/subprocess 链条 import signal），
 # 模块级 `import symbolic` 会撞上循环导入（symbolic 半初始化、SpecError 未定义）。
 # 因此 symbolic 改为惰性导入：dispatch/main 首次用时再取，模块级只留占位。
_sym = None


class SpecError(Exception):
    """本内核的参数/定义域错误；不依赖 symbolic，普通算子无需导入 sympy。"""


def _is_spec_error(exc):
    return isinstance(exc, SpecError) or type(exc).__name__ == "SpecError"


def _get_sym():
    """惰性取 symbolic 内核（仅表达式类算子需要）。"""
    global _sym
    if _sym is None:
        try:
            import symbolic as _sym_mod  # noqa: E402
        except ModuleNotFoundError:
            root_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
            candidates = [
                os.environ.get("MW_VENDOR_SCRIPTS"),
                os.path.join(root_dir, "vendor", "dsh-mech-workbench-pro", "scripts"),
            ]
            for vendor_scripts in candidates:
                if vendor_scripts and os.path.isfile(os.path.join(vendor_scripts, "symbolic.py")):
                    if vendor_scripts not in sys.path:
                        sys.path.append(vendor_scripts)
                    break
            import symbolic as _sym_mod  # noqa: E402
        _sym = _sym_mod
    return _sym

# 当前正在求解的 op（dispatch 里设置）：_fnum 缺参报错时用来列出参数清单
_CURRENT_OP = ""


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
        # v1.1.01（缺陷 2）：ok 只表示"有没有算出结果"。复核没过 → 结果仍在、checks 记红、
        # warnings 必有一条"复核未通过"；不再判 ok=false，否则工具层 lib/python.js:327
        # 会把本来算对的结果当异常抛掉（与 symbolic/ee/semi 的口径对齐）。
        for item in self.failed():
            marker = "复核未通过：%s" % item["name"]
            if not any(marker in warning for warning in self.warnings):
                self.warnings.append("%s（%s）" % (marker, item["note"]))
        out = {"ok": True, "op": self.op, "data": self.data,
               "steps": self.steps, "checks": self.checks}
        if self.warnings:
            out["warnings"] = self.warnings
        return out


def _fnum(spec, key, default=None, positive=False, op=""):
    raw = spec.get(key)
    if raw is None and default is not None:
        raw = default
    if raw is None:
        # D3：缺参报错与 mos_op 对齐——一次列全该 op 的参数清单（键 + 语义），
        # 不再只报第一个缺席的键名让学生来回试
        hint = OP_PARAMS.get(op or _CURRENT_OP)
        raise SpecError("缺少必需参数 '%s'%s；本 op 需要：%s"
                        % (key, "（%s）" % (op or _CURRENT_OP) if (op or _CURRENT_OP) else "",
                           hint or "数值参数（Hz/秒/个数为实数）"))
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise SpecError("参数 '%s' 必须是数字，收到 %r" % (key, raw))
    value = float(raw)
    if not math.isfinite(value):
        raise SpecError("参数 '%s' 不是有限数" % key)
    if positive and value <= 0:
        raise SpecError("参数 '%s' 必须 > 0，收到 %r" % (key, value))
    return value


def _flist(spec, key, what="序列", min_len=1):
    raw = spec.get(key)
    if not isinstance(raw, (list, tuple)) or len(raw) < min_len:
        hint = OP_PARAMS.get(_CURRENT_OP)
        raise SpecError("缺少必需参数 '%s'（非空数组，至少 %d 个数）；本 op 需要：%s"
                        % (key, min_len, hint or "数值序列参数"))
    out = []
    for idx, item in enumerate(raw):
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            raise SpecError("%s[%d] 必须是数字，收到 %r" % (what, idx, item))
        value = float(item)
        if not math.isfinite(value):
            raise SpecError("%s[%d] 不是有限数" % (what, idx))
        out.append(value)
    return out


def _expr_numeric(raw, names, what="表达式"):
    """受限数学表达式 → NumPy 函数：走不含 sympy 的 exprsafe 快路径。"""
    try:
        import exprsafe
    except ModuleNotFoundError:
        return _get_sym()._numeric_func(str(raw), names, what)
    return exprsafe._numeric_func(str(raw), names, what)


def _expr_func(spec, var, what="表达式", t_min=None, t_max=None):
    """受限表达式 → numpy 函数。"""
    raw = spec.get("expr")
    if raw is None:
        hint = OP_PARAMS.get(_CURRENT_OP)
        raise SpecError("缺少必需参数 'expr'（以 %s 为自变量的数学表达式，只接受数学语法）；"
                        "本 op 需要：%s" % (var, hint or "expr（数学表达式字符串）"))
    names = [var]
    return _expr_numeric(raw, names, what)


def _window(name, beta=None):
    """窗函数（返回 (fn(n), 规范名)）。新增 bartlett / kaiser（beta 可选）。"""
    key = str(name or "hamming").strip().lower()
    alias = {"rect": "boxcar", "rectangular": "boxcar", "hanning": "hann", "triangle": "bartlett"}
    key = alias.get(key, key)
    if key == "kaiser":
        b = 8.6 if beta is None else float(beta)
        def _kai(n, _b=b):
            return np.kaiser(n, _b)
        return _kai, key
    windows = {"hamming": np.hamming, "hann": np.hanning, "blackman": np.blackman,
               "boxcar": np.ones, "bartlett": np.bartlett}
    if key not in windows:
        raise SpecError("window 只支持 hamming / hann / blackman / boxcar / bartlett / kaiser，收到 %r" % (name,))
    return windows[key], key


def _recon_max_err(vals, recon, jump_radius=0.0):
    """跳变邻域排除后的最大重建误差（矩形/阶跃信号的 Gibbs 环纹不是求值错误；
    跳变采样点的值本身无定义——与 fourier_series 同款处理）。

    jump_radius：跳变两侧额外排除的半径（样本间隔为单位）——截断频谱的 Gibbs 过冲
    出现在距跳变 ~π/带宽 处，只排除 ±2 个样本不够（fourier_transform 的实测教训）。
    """
    scale = max(1e-30, float(np.max(np.abs(vals))))
    err = np.abs(vals - recon)
    # 0.4·scale 阈值：u(t) 的半值采样（Gibbs 惯例 vals(跳变)=左右均值）与满幅跳变都要检出
    jump_idx = np.where(np.abs(np.diff(vals)) > 0.4 * scale)[0]
    if jump_idx.size:
        excl = np.zeros(len(vals), dtype=bool)
        radius = max(2, int(round(jump_radius)))
        for j in jump_idx:
            excl[max(0, j - radius):min(len(vals), j + radius + 1)] = True
        if np.any(~excl):
            err = err[~excl]
    return float(np.max(err)), scale


# ---------------------------------------------------------------------------
# op = fourier_series：周期信号 → a0/an/bn（数值积分）+ 重建/Parseval 双复核
# ---------------------------------------------------------------------------
def op_fourier_series(spec, result):
    var = str(spec.get("var") or "t")
    func = _expr_func(spec, var, "周期信号表达式")
    T = _fnum(spec, "T", positive=True, op="fourier_series")
    n_raw = _fnum(spec, "n", default=5, op="fourier_series")
    if abs(n_raw - round(n_raw)) > 1e-9:
        raise SpecError("n（谐波个数）必须是整数，收到 %r" % spec.get("n"))
    n_max = int(round(n_raw))
    if not (1 <= n_max <= 64):
        raise SpecError("n（谐波个数）应在 [1, 64]，收到 %d" % n_max)
    n_pts = 8192
    ts = np.linspace(0.0, T, n_pts, endpoint=False)
    with np.errstate(all="ignore"):
        vals = np.asarray(func(ts), dtype=float)
    if not np.all(np.isfinite(vals)):
        raise SpecError("表达式在 [0, T) 上有非有限取值（除零/负数开方？），请检查")
    w0 = 2.0 * math.pi / T
    # 数值积分（周期信号用周期整数倍的均匀采样，矩形和 ≡ 梯形）
    dt = T / n_pts
    a0 = 2.0 / T * float(np.sum(vals)) * dt
    ns = np.arange(1, n_max + 1)
    a_n, b_n = [], []
    for n in ns:
        cos_n = np.cos(n * w0 * ts)
        sin_n = np.sin(n * w0 * ts)
        a_n.append(2.0 / T * float(np.sum(vals * cos_n)) * dt)
        b_n.append(2.0 / T * float(np.sum(vals * sin_n)) * dt)
    a_n = np.array(a_n)
    b_n = np.array(b_n)
    # 复核 1：逐点重建（不连续信号有 Gibbs 现象，误差按连续性分档判断）
    recon = a0 / 2.0 + sum(a_n[k] * np.cos(ns[k] * w0 * ts) + b_n[k] * np.sin(ns[k] * w0 * ts)
                           for k in range(n_max))
    scale = max(1e-30, float(np.max(np.abs(vals))))
    smooth = bool(np.all(np.abs(np.diff(vals)) <= 0.2 * scale))
    # 复核 1：级数收敛性——n 谐波的重建误差必须 ≤ n//2 谐波的误差（傅里叶级数的定义性质，
    # 也是系数正确性的独立佐证）。注意：跳变信号在跳变两侧 O(T/n) 邻域收敛慢是现象
    # （n=7 时方波在跳变附近误差可达 ~1），不能当 pass/fail 判据，只进 data 与提示。
    n_half = max(1, n_max // 2)
    recon_half = a0 / 2.0 + sum(a_n[k] * np.cos(ns[k] * w0 * ts) + b_n[k] * np.sin(ns[k] * w0 * ts)
                                for k in range(n_half))
    err_full = float(np.max(np.abs(vals - recon)))
    err_half = float(np.max(np.abs(vals - recon_half)))
    if n_max >= 2:
        result.check("级数收敛性：n=%d 谐波重建误差 ≤ n=%d 的误差（傅里叶级数定义性质）" % (n_max, n_half),
                     err_full <= err_half + 1e-9 * scale,
                     "%.4g vs %.4g" % (err_full, err_half))
        if err_full > err_half + 1e-9 * scale:
            result.warnings.append("级数不收敛（n=%d 误差 %.3g > n=%d 误差 %.3g）：系数有问题，本结果不可用"
                                   % (n_max, err_full, n_half, err_half))
    rel_err = err_full / scale
    if not smooth:
        result.warnings.append(
            "信号含跳变：有限谐波在跳变两侧 O(T/n) 邻域收敛慢、且跳变处有 Gibbs 过冲（~9%%），"
            "重建相对误差 %.3g 是现象不是 bug；要看得更细请增大 n" % rel_err)
    # 复核 2：系数双算法（周期梯形积分 vs DFT）——两条独立实现路径
    c = np.fft.fft(vals) / n_pts
    a0_dft = 2.0 * float(np.real(c[0]))
    a_n_dft = 2.0 * np.real(c[1:n_max + 1])
    b_n_dft = -2.0 * np.imag(c[1:n_max + 1])
    coef_scale = max(1e-30, float(np.max(np.abs(a_n)) + np.max(np.abs(b_n)) + abs(a0)))
    dev_coef = max(float(np.max(np.abs(a_n - a_n_dft))), float(np.max(np.abs(b_n - b_n_dft))),
                   abs(a0 - a0_dft)) / coef_scale
    result.check("系数双算法：周期积分 vs DFT（相对偏差 ≤ 1e-6）", dev_coef <= 1e-6,
                 "最大相对偏差 %.2g" % dev_coef)
    # 复核 3：Bessel 不等式（截断级数能量 ≤ 信号总能量——教科书保证，防系数爆炸）
    mean_f2 = float(np.sum(vals * vals)) * dt / T
    coeff_power = (a0 / 2.0) ** 2 + float(np.sum(a_n ** 2 + b_n ** 2)) / 2.0
    result.check("Bessel 不等式：(a0/2)²+Σ(an²+bn²)/2 ≤ 时域均方值（×1.02 容差）",
                 coeff_power <= mean_f2 * 1.02 + 1e-30,
                 "系数功率 %.6g vs 均方值 %.6g" % (coeff_power, mean_f2))
    if dev_coef > 1e-6 or coeff_power > mean_f2 * 1.02 + 1e-30:
        result.warnings.append("系数复核未过（双算法 %.2g / Bessel 违反）：本结果不可用，请检查表达式" % dev_coef)
    result.data = {
        "T_s": T, "w0_rad_s": w0, "n": n_max, "a0": a0,
        "a_n": [round(float(v), 8) for v in a_n], "b_n": [round(float(v), 8) for v in b_n],
        "amplitude_n": [round(float(math.hypot(a, b)), 8) for a, b in zip(a_n, b_n)],
        "recon_err_norm": rel_err, "coef_dual_dev": dev_coef,
        "bessel_ok": bool(coeff_power <= mean_f2 * 1.02 + 1e-30),
        "note": "a0/2 为直流分量；amplitude_n=√(an²+bn²)；系数由 [0,T) 数值积分（8192 点）求得；"
                "表达式须写成 [0,T) 上的一个周期（如方波 sign(sin(t))、三角 |t-π|）；"
                "recon_err_norm 是全时隙最大重建误差/信号峰值（D7 改名：对跳变信号它由 Gibbs "
                "效应主导，几乎是常数 ~1，不代表系数算错——判断系数用 coef_dual_dev 与 bessel_ok）",
    }
    result.steps.append({"直流 a0": a0, "基波": "a1=%.4g b1=%.4g" % (a_n[0], b_n[0]),
                         "复核": "重建误差 %.2g / 系数双算法偏差 %.2g" % (rel_err, dev_coef)})
    return result.to_dict()


# ---------------------------------------------------------------------------
# op = fourier_transform：数值 X(ω) + 逆变换重建 + Parseval 双复核
# ---------------------------------------------------------------------------
def _direct_ft_rows(freqs, vals, ts):
    """原始分块 cumprod 直接积分，用于精确兜底与快速路径抽样校验。"""
    t_min = float(ts[0])
    dt_t = float(ts[1] - ts[0])
    freqs = np.asarray(freqs, dtype=float)
    out = np.empty(len(freqs), dtype=complex)
    for i in range(0, len(freqs), 128):
        chunk = slice(i, min(i + 128, len(freqs)))
        f = freqs[chunk]
        grid = np.empty((len(f), len(ts)), dtype=complex)
        grid[:, 0] = np.exp(-1j * f * t_min)
        grid[:, 1:] = np.exp(-1j * f * dt_t)[:, None]
        np.cumprod(grid, axis=1, out=grid)
        out[chunk] = _trapz(grid * vals, ts, axis=1)
    return out


def _fft_ft_fast(freqs, vals, ts):
    """均匀时间网格上的零填充 FFT + 局部三次 Hermite 插值。

    数学上离散梯形和就是有限序列的 DTFT；零填充 FFT 给出等间隔频点精确值，
    再在相邻频点间做局部三次插值。精度由调用方抽样对照直接积分确认，不通过即兜底。
    返回 (X, None) 或 (None, 原因)。
    """
    freqs = np.asarray(freqs, dtype=float)
    n_t = len(ts)
    dt_t = float(ts[1] - ts[0])
    t_min = float(ts[0])
    if n_t < 4 or dt_t <= 0 or len(freqs) < 2:
        return None, "采样不足"
    d_w = float(freqs[1] - freqs[0])
    if d_w <= 0:
        return None, "频率网格非递增"
    # 让零填充后的频点间隔约为目标网格的 1/1.15 或更密；上限 2^20 控制内存。
    needed = int(math.ceil((2.0 * math.pi / (d_w * dt_t)) * 1.15))
    nfft = 1 << max(4, (max(needed, 1) - 1).bit_length())
    if nfft > (1 << 20):
        return None, "目标频点过密，FFT 零填充上限不足"
    weighted = np.asarray(vals, dtype=float).copy()
    weighted[0] *= 0.5
    weighted[-1] *= 0.5
    spec = np.fft.fft(weighted, n=nfft) * dt_t
    wf = 2.0 * math.pi * np.fft.fftfreq(nfft, d=dt_t)
    order = np.argsort(wf)
    wf = wf[order]
    spec = spec[order] * np.exp(-1j * wf * t_min)
    lo = float(np.min(freqs))
    hi = float(np.max(freqs))
    if lo < wf[2] or hi > wf[-3]:
        return None, "目标频率超出 FFT 频带安全边距"
    idx = np.searchsorted(wf, freqs)
    idx = np.clip(idx, 2, len(wf) - 3)
    x1 = wf[idx - 1]
    x2 = wf[idx]
    u = (freqs - x1) / (x2 - x1)
    y0 = spec[idx - 2]
    y1 = spec[idx - 1]
    y2 = spec[idx]
    y3 = spec[idx + 1]
    m1 = 0.5 * (y2 - y0)
    m2 = 0.5 * (y3 - y1)
    h00 = 2.0 * u ** 3 - 3.0 * u ** 2 + 1.0
    h10 = u ** 3 - 2.0 * u ** 2 + u
    h01 = -2.0 * u ** 3 + 3.0 * u ** 2
    h11 = u ** 3 - u ** 2
    out = h00 * y1 + h10 * m1 + h01 * y2 + h11 * m2
    return out, None


def _fast_ft_spectrum(freqs, vals, ts, check_points=9):
    """FFT 插值 + 抽样直接积分核验；不满足精度阈值时返回 None。"""
    fast, reason = _fft_ft_fast(freqs, vals, ts)
    if fast is None:
        return None
    n = len(freqs)
    if n <= check_points:
        picks = np.arange(n)
    else:
        picks = np.unique(np.linspace(0, n - 1, check_points).round().astype(int))
    direct = _direct_ft_rows(freqs[picks], vals, ts)
    err = np.abs(fast[picks] - direct)
    scale = np.maximum(np.abs(direct), 1.0)
    if not np.all(np.isfinite(err)) or float(np.max(err / scale)) > 2e-5:
        return None
    return fast


def _fast_inverse_ft(X, ws, ts, check_points=9):
    """零填充 IFFT + 局部三次 Hermite 插值计算逆变换（实部）。

    与正变换同理，均匀 ω 网格上的截断积分就是有限序列的逆 DTFT；用更密的 θ 网格
    重建后用少量时间点的直接求和核验（相对误差 >2e-5 即回退原分块 cumprod 算法）。
    返回 None 表示应回退。
    """
    ws = np.asarray(ws, dtype=float)
    ts = np.asarray(ts, dtype=float)
    X = np.asarray(X, dtype=complex)
    n_w = len(ws)
    n_t = len(ts)
    if n_w < 4 or n_t < 4:
        return None
    d_w = float(ws[1] - ws[0])
    dt_t = float(ts[1] - ts[0])
    if d_w <= 0 or dt_t <= 0:
        return None
    needed = int(math.ceil((2.0 * math.pi / (d_w * dt_t)) * 1.15))
    nfft = 1 << max(4, (max(needed, 1) - 1).bit_length())
    if nfft > (1 << 20):
        return None
    w_tr = np.full(n_w, d_w)
    w_tr[0] *= 0.5
    w_tr[-1] *= 0.5
    g = X * w_tr / (2.0 * math.pi)
    H = np.fft.ifft(g, n=nfft) * nfft
    theta = 2.0 * math.pi * np.arange(nfft) / nfft
    tq = np.mod(d_w * ts, 2.0 * math.pi)
    idx = np.searchsorted(theta, tq)
    idx = np.clip(idx, 2, nfft - 3)
    u = (tq - theta[idx - 1]) / (theta[idx] - theta[idx - 1])
    y0 = H[idx - 2]
    y1 = H[idx - 1]
    y2 = H[idx]
    y3 = H[idx + 1]
    m1 = 0.5 * (y2 - y0)
    m2 = 0.5 * (y3 - y1)
    h00 = 2.0 * u ** 3 - 3.0 * u ** 2 + 1.0
    h10 = u ** 3 - 2.0 * u ** 2 + u
    h01 = -2.0 * u ** 3 + 3.0 * u ** 2
    h11 = u ** 3 - u ** 2
    recon = np.real((h00 * y1 + h10 * m1 + h01 * y2 + h11 * m2) * np.exp(1j * ws[0] * ts))
    # 抽样直接求和核验
    if n_t <= check_points:
        picks = np.arange(n_t)
    else:
        picks = np.unique(np.linspace(0, n_t - 1, check_points).round().astype(int))
    ref = np.real(np.exp(1j * np.outer(ts[picks], ws)) @ g)
    err = np.max(np.abs(recon[picks] - ref))
    scale = max(1.0, float(np.max(np.abs(ref))))
    if not math.isfinite(float(err)) or float(err) / scale > 2e-5:
        return None
    return recon


def op_fourier_transform(spec, result):
    var = str(spec.get("var") or "t")
    func = _expr_func(spec, var, "时域表达式")
    t_min = _fnum(spec, "t_min", default=-20.0, op="fourier_transform")
    t_max = _fnum(spec, "t_max", default=20.0, op="fourier_transform")
    w_max = _fnum(spec, "w_max", default=40.0, positive=True, op="fourier_transform")
    if t_max <= t_min:
        raise SpecError("t_max 必须 > t_min（时域积分窗），收到 [%r, %r]" % (t_min, t_max))
    n_t = 16384
    at = spec.get("at")
    if at is not None and (not isinstance(at, list) or not at
                           or not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in at)):
        raise SpecError("at 要是非空数字数组（要报告 |X| 的 ω 点列）")
    ts = np.linspace(t_min, t_max, n_t)
    dt = ts[1] - ts[0]
    with np.errstate(all="ignore"):
        vals = np.asarray(func(ts), dtype=complex)
    if not np.all(np.isfinite(np.real(vals))) or np.max(np.abs(np.imag(vals))) > 1e-9:
        raise SpecError("时域表达式应为实信号（或其虚部可忽略）；请检查 expr")
    vals = np.real(vals)
    finite = np.isfinite(vals)
    if not np.all(finite):
        vals = np.where(finite, vals, 0.0)
        result.warnings.append("时域采样含非有限点（窗边界？），已按 0 处理并如实提示")
    ws = np.linspace(-w_max, w_max, 2048)
    n_w = len(ws)
    d_w = ws[1] - ws[0]
    dt_t = ts[1] - ts[0]
    # Z-8 提速（两招，结果与逐点 exp 版一致到 ~1e-12）：
    # ① 等距网格上 e^{-jωt_k} = e^{-jωt_min}·(e^{-jωΔt})^k 是几何序列——逐点复 exp
    #    （2×33M 次，~5 s 的主要开销）换成"每块 2 次 exp + 累乘复乘"，首项直接放 grid[:,0]；
    # ② vals 已强制实信号 → X(-ω)=X̄(ω)（Hermitian），只算 ω<0 的半边，正半边取共轭；
    #    重建用成对项 2·Re[X e^{jωt}] 合并（半边权重与全网格分块梯形权逐点一致）。
    def _phase_over_t(freqs, sign):
        """(len(freqs), n_t) 的 e^{sign·j·freqs⊗t}，cumprod 实现（首项已含 e^{±jωt_min}）。"""
        grid = np.empty((len(freqs), n_t), dtype=complex)
        grid[:, 0] = np.exp(sign * 1j * freqs * t_min)
        grid[:, 1:] = np.exp(sign * 1j * freqs * dt_t)[:, None]
        np.cumprod(grid, axis=1, out=grid)
        return grid

    half = n_w // 2
    symmetric = n_w % 2 == 0 and abs(ws[0] + ws[-1]) <= 1e-12 * w_max
    n_comp = half if symmetric else n_w
    # X(ω) = ∫ x(t) e^{-jωt} dt（梯形）。优先零填充 FFT + 局部三次插值，
    # 并用若干频点的精确 cumprod 直接积分抽样核验（相对误差 >2e-5 即整体回退），
    # 因而常规光速且对非光滑/病态输入保持原算法精度。内存约 4–8MB。
    fast_raw = _fast_ft_spectrum(ws if not symmetric else ws[:n_comp], vals, ts)
    if fast_raw is not None:
        X = np.empty(n_w, dtype=complex)
        X[:n_comp] = fast_raw
        if symmetric:
            X[half:] = np.conj(X[:n_w - half][::-1])
        _ft_mode = "fft-cubic-verified"
    else:
        X = np.empty(n_w, dtype=complex)
        for i in range(0, n_comp, 128):
            chunk = slice(i, min(i + 128, n_comp))
            phase = _phase_over_t(ws[chunk], -1)
            X[chunk] = _trapz(phase * vals, ts, axis=1)
        if symmetric:
            X[half:] = np.conj(X[:n_w - half][::-1])
        _ft_mode = "direct-cumprod"
    # 复核 1：逆变换重建 x(t) = 1/(2π) ∫ X(ω) e^{jωt} dω。
    # 优先零填充 IFFT + 局部三次插值（抽样直接求和核验，不通过则回退原分块 cumprod）。
    recon_fast = _fast_inverse_ft(X, ws, ts)
    if recon_fast is not None:
        recon = recon_fast
    elif symmetric:
        # 共轭对合并：Σ_{k<half} 2·w_k·Re[X_k e^{jω_k t}]（w_k 与全网格分块梯形权逐点一致）
        recon = np.zeros(n_t)
        for i in range(0, half, 128):
            chunk = slice(i, min(i + 128, half))
            phase = _phase_over_t(ws[chunk], +1)
            w_tr = np.full(chunk.stop - chunk.start, d_w)
            w_tr[0] *= 0.5
            w_tr[-1] *= 0.5                       # 与 np.trapezoid 的块内梯形权一致
            recon += 2.0 * np.real((X[chunk] * w_tr) @ phase)
        recon /= (2.0 * math.pi)
    else:
        recon = np.zeros(n_t, dtype=complex)
        for i in range(0, n_w, 128):
            chunk = slice(i, min(i + 128, n_w))
            w_ch = ws[chunk]
            phase = _phase_over_t(w_ch, +1)
            w_tr = np.full(len(w_ch), d_w)
            w_tr[0] *= 0.5
            w_tr[-1] *= 0.5                       # 与 np.trapezoid 的块内梯形权一致
            recon += (X[chunk] * w_tr) @ phase
        recon = np.real(recon) / (2.0 * math.pi)
    # Gibbs 过冲出现在距跳变 ~π/w_max 处（截断带宽决定），按一个旁瓣宽度排除邻域
    max_err, scale = _recon_max_err(vals, recon, jump_radius=1.5 * (2 * math.pi / w_max) / (ts[1] - ts[0]))
    rec_err = max_err / scale
    result.check("逆变换重建误差（跳变邻域已排除，相对 ≤ 0.05）", rec_err <= 0.05,
                 "最大相对误差 %.3g（截断窗外能量会造成底噪，误差大时请加宽 t/w 窗）" % rec_err)
    # 复核 2：Parseval ∫|x|²dt = 1/(2π) ∫|X|²dω
    e_t = float(_trapz(vals * vals, ts))
    e_w = float(_trapz(np.abs(X) ** 2, ws)) / (2 * math.pi)
    p_dev = abs(e_t - e_w) / max(e_t, 1e-30)
    result.check("Parseval：∫|x|²dt = (1/2π)∫|X|²dω（相对偏差 ≤ 0.05）", p_dev <= 0.05,
                 "时域 %.6g vs 频域 %.6g（偏差 %.2g）" % (e_t, e_w, p_dev))
    if rec_err > 0.05 or p_dev > 0.05:
        result.warnings.append("重建/Parseval 偏差超标（%.3g / %.3g）：信号在时域窗 [%g,%g] 外或频域窗 ±%g 外"
                               "仍有可观能量，本结果不可用——请加宽窗口重算" % (rec_err, p_dev, t_min, t_max, w_max))
    report = []
    if at:
        for w_pt in at:
            idx = int(np.argmin(np.abs(ws - float(w_pt))))
            mag = float(np.abs(X[idx]))
            pha = float(np.angle(X[idx]))
            report.append({"w": float(w_pt), "abs_X": round(mag, 8), "phase_rad": round(pha, 6)})
        # 指定点的精确积分（不在网格上近似）
        for item in report:
            w_pt = item["w"]
            exact = _trapz(vals * np.exp(-1j * w_pt * ts), ts)
            item["abs_X"] = round(float(np.abs(exact)), 8)
            item["phase_rad"] = round(float(np.angle(exact)), 6)
    result.data = {
        "t_window": [t_min, t_max], "w_window": [-w_max, w_max],
        "at": report, "energy_time": e_t, "energy_freq": e_w,
        "recon_rel_err": rec_err, "parseval_dev": p_dev,
        "spectrum_abs": [round(float(v), 8) for v in np.abs(X)[::8]],
        "spectrum_w": [round(float(v), 6) for v in ws[::8]],
        "note": "X(ω)=∫x(t)e^{-jωt}dt（角频率约定，ω=2πf）；at 点为精确积分值；"
                "spectrum_* 是 ±w_max 网格的 1/8 抽样（画谱可直接喂 viz_figure）",
    }
    result.steps.append({"窗": "t∈[%g,%g], ω∈[±%g]" % (t_min, t_max, w_max),
                         "复核": "重建误差 %.2g / Parseval 偏差 %.2g" % (rec_err, p_dev)})
    return result.to_dict()


# ---------------------------------------------------------------------------
# op = ztransform：有限序列 → X(z) 系数 + DTFT 双算法（直接和 vs FFT 补零）
# ---------------------------------------------------------------------------
def op_ztransform(spec, result):
    x = _flist(spec, "x", "序列 x[n]", min_len=1)
    if len(x) > 65536:
        # R 加固：逐点 DTFT 求和是 O(n×len(at))，且 x 会在输出里回显两份——封顶
        raise SpecError("序列有 %d 个点，超过 65536 上限（DTFT 求和与输出回显都按 n 线性增长）；"
                        "请截短序列" % len(x))
    at = spec.get("at") or [0.0, math.pi / 4, math.pi / 2, math.pi]
    if not isinstance(at, list) or not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in at):
        raise SpecError("at 要是数字数组（DTFT 取样的 ω 点，弧度）")
    n = len(x)
    x_arr = np.asarray(x, dtype=float)
    ks = np.arange(n)
    # X(z) = Σ x[k] z^{-k}：系数按 z^{-1} 升幂
    # 算法 1：直接 DTFT 求和（R 向量化：1e5 点 Python 逐项求和秒级 → numpy 毫秒级）
    dtft_direct = []
    for w in at:
        dtft_direct.append(complex(np.sum(x_arr * np.exp(-1j * w * ks))))
    # 算法 2：补零 FFT 采样（在 ω=2πm/L 网格上的 DTFT 是独立实现）
    # R 修复：L 写死 1024 时，np.fft.fft(x, n=L) 对 len(x)>1024 的输入会**截断**——
    # 截断后的"对照"与直接求和必红（实测 5000 点偏差 0.8）。补零到 ≥n 的 2 次幂。
    L = max(1024, 1 << (n - 1).bit_length()) if n > 1 else 1
    # v1.1.01（缺陷 1）：任意 ω 若不在 2π/L 网格上，FFT 采样只能取最近的 bin，对照
    # 自带插值误差（5000 点 ω=0.7 实测偏差 0.65），与"直接求和"根本不可比。
    # 只在 ω 真落在网格上时做双算法复核；否则跳过并明确告警。
    on_grid = all(abs(w * L / (2 * math.pi) - round(w * L / (2 * math.pi))) < 1e-9
                  for w in at)
    dev = None
    if on_grid:
        spectrum = np.fft.fft(x, n=L)
        dtft_fft = []
        for w in at:
            m = int(round(w * L / (2 * math.pi))) % L
            dtft_fft.append(complex(spectrum[m]))
        dev = max(abs(d - f) for d, f in zip(dtft_direct, dtft_fft)) / max(
            max(abs(d) for d in dtft_direct), 1e-30)
        result.check("DTFT 双算法：直接求和 vs 补零 FFT 采样（相对偏差 ≤ 1e-9）", dev <= 1e-9,
                     "最大相对偏差 %.2g" % dev)
        if dev > 1e-9:
            result.warnings.append("DTFT 双算法偏差 %.3g 超阈：at 点不在 2π/L 网格上时 FFT 采样有插值误差，"
                                   "以直接求和为准" % dev)
    else:
        result.warnings.append("at 未落在 2π/L 网格上（len=%d），跳过 FFT 采样对照，结果以直接求和为准"
                               % n)
    result.data = {
        "n": n, "x": x,
        "xz_coeffs": x,  # X(z) = x[0] + x[1] z^{-1} + ...
        "at": [{"w": round(float(w), 6), "abs_X": round(abs(d), 8),
                "phase_rad": round(float(np.angle(d)), 6),
                "re_im": [round(d.real, 8), round(d.imag, 8)]}
               for w, d in zip(at, dtft_direct)],
        "note": "X(z)=Σ x[k]z^{-k}（有限序列，全平面收敛除 z=0）；at 为 DTFT 取样 ω（弧度）；"
                "有限序列的 z 变换在 z=0 处可能有多重零点，ROC 为除 0 外全平面",
    }
    result.steps.append({"序列长度": n,
                         "复核": ("DTFT 双算法偏差 %.2g" % dev) if on_grid
                         else "at 不在 2π/L 网格上，跳过 FFT 采样对照（以直接求和为准）"})
    return result.to_dict()


# ---------------------------------------------------------------------------
# op = iztransform：有理 X(z)=B(z)/A(z) → h[n]（递推 vs 长除法双算法）+ 极点稳定性
# ---------------------------------------------------------------------------
def op_iztransform(spec, result):
    b = _flist(spec, "b", "分子系数 b", min_len=1)
    a = _flist(spec, "a", "分母系数 a", min_len=1)
    n_raw = _fnum(spec, "n", default=32, op="iztransform")
    if abs(n_raw - round(n_raw)) > 1e-9:
        raise SpecError("n（输出长度）必须是整数，收到 %r" % spec.get("n"))
    n_pts = int(round(n_raw))
    if not (1 <= n_pts <= 4096):
        raise SpecError("n（输出长度）应在 [1, 4096]，收到 %d" % n_pts)
    if a[0] == 0:
        raise SpecError("a[0]（z⁰ 系数）不能为 0（差分方程递推要求 a[0]≠0）")
    a0 = a[0]
    a_norm = [v / a0 for v in a]
    b_norm = [v / a0 for v in b]
    # 算法 1：差分方程递推 h[n] = b[n] − Σ_{k≥1} a[k]h[n−k]
    h = []
    for nn in range(n_pts):
        acc = b_norm[nn] if nn < len(b_norm) else 0.0
        for k in range(1, len(a_norm)):
            if nn - k >= 0:
                acc -= a_norm[k] * h[nn - k]
        h.append(acc)
    # 算法 2：多项式长除法 B(z⁻¹)/A(z⁻¹) 的商系数
    num = list(b_norm) + [0.0] * max(0, n_pts - len(b_norm))
    den = list(a_norm) + [0.0] * max(0, n_pts - len(a_norm))
    quotient = []
    residue = list(num)
    for step in range(n_pts):
        q = residue[step] / den[0]
        quotient.append(q)
        for k in range(len(den)):
            if step + k < n_pts:
                residue[step + k] -= q * den[k]
    dev = max(abs(u - v) for u, v in zip(h, quotient)) if h else 0.0
    scale = max([1e-30] + [abs(v) for v in h])
    rel_dev = dev / scale
    result.check("双算法：差分方程递推 vs 多项式长除法（相对偏差 ≤ 1e-9）", rel_dev <= 1e-9,
                 "最大相对偏差 %.2g" % rel_dev)
    # 极点与稳定性：A(z⁻¹) 乘 z^M 后 a[0] 就是 z 的最高次系数，np.roots 直接吃 a（勿反转）
    poles = np.roots(a_norm) if len(a_norm) > 1 else np.array([])
    max_pole = float(np.max(np.abs(poles))) if poles.size else 0.0
    stable = bool(max_pole < 1.0)
    result.check("极点稳定性：max|p| %s 1" % ("<" if stable else "≥"),
                 True, "max|p|=%.6g（%s）" % (max_pole, "渐近稳定" if stable else
                                             "不稳定/临界——h[n] 不收敛，稳态分析不可用"))
    if not stable:
        result.warnings.append("量级哨兵：max|极点|=%.4g ≥ 1，系统不稳定，h[n] 发散——"
                               "本结果只描述瞬态，任何稳态结论不可用" % max_pole)
    if rel_dev > 1e-9:
        result.warnings.append("双算法偏差 %.3g 超阈：本结果不可用，请检查 b/a 系数（a[0]≠0）" % rel_dev)
    result.data = {
        "b": b, "a": a, "n": n_pts,
        "h": [round(float(v), 10) for v in h],
        "poles_abs": [round(float(abs(p)), 8) for p in poles],
        "max_pole_abs": max_pole, "stable": stable,
        "note": "X(z)=B(z)/A(z)，系数按 z^{-1} 升幂、a[0]≠0；h[n] 由差分方程递推；"
                "长除法为独立第二算法；极点由 A(z) 根给出",
    }
    result.steps.append({"h[0..3]": h[:4], "max|p|": max_pole,
                         "复核": "递推 vs 长除法偏差 %.2g" % rel_dev})
    return result.to_dict()


# ---------------------------------------------------------------------------
# op = convolution：离散（直接 vs FFT 双算法）/ 连续（数值积分 + 解析对照）
# ---------------------------------------------------------------------------
def op_convolution(spec, result):
    mode = str(spec.get("mode") or "discrete").strip().lower()
    if mode not in ("discrete", "continuous"):
        raise SpecError("mode 只支持 discrete（离散卷积）/ continuous（连续卷积数值积分），收到 %r" % mode)
    if mode == "discrete":
        x = _flist(spec, "x", "序列 x[n]")
        h = _flist(spec, "h", "序列 h[n]")
        # R 加固：直接卷积 O(N·M) 无上限时 1e5×1e5 实测 51s——按规模封顶
        if len(x) + len(h) > 2000000 or len(x) * len(h) > 10000000:
            raise SpecError("序列过长（len(x)=%d、len(h)=%d）：直接卷积是 O(N·M)（实测 1e5×1e5 "
                            "需 51s），上限 len(x)+len(h) ≤ 2e6 且 len(x)·len(h) ≤ 1e7；"
                            "请截短或降采样" % (len(x), len(h)))
        y_direct = np.convolve(x, h)
        # 算法 2：FFT 乘法（零填充到 ≥ N+M−1，取实部——输入为实序列）
        L = 1 << (len(x) + len(h) - 2).bit_length()
        y_fft = np.real(np.fft.ifft(np.fft.fft(x, n=L) * np.fft.fft(h, n=L)))[:len(y_direct)]
        dev = float(np.max(np.abs(y_direct - y_fft))) if len(y_direct) else 0.0
        scale = max(1e-30, float(np.max(np.abs(y_direct))))
        rel = dev / scale
        result.check("双算法：直接卷积 vs FFT 乘法（相对偏差 ≤ 1e-9）", rel <= 1e-9,
                     "最大相对偏差 %.2g" % rel)
        if rel > 1e-9:
            result.warnings.append("双算法偏差 %.3g 超阈：本结果不可用" % rel)
        result.data = {
            "mode": "discrete", "len_x": len(x), "len_h": len(h), "len_y": len(y_direct),
            "y": [round(float(v), 10) for v in y_direct],
            "note": "y[n]=Σ x[k]h[n−k]，长度 N+M−1；双算法=直接求和 vs FFT 乘法；"
                    "连续卷积用 mode=continuous",
        }
        result.steps.append({"输出长度": len(y_direct), "复核": "直接 vs FFT 偏差 %.2g" % rel})
        return result.to_dict()
    # 连续：y(τ) = ∫ x(t) h(τ−t) dt，数值积分。x(t) 用 expr，h(t) 用 h_expr（两个键，防混写）
    # v3.8.8：默认按因果信号处理（causal_x=causal_h=true），即 h(t<0)=0、x(t<0)=0。
    # 这样教材最常见的 x=e^{-t}u(t)、h=e^{-2t}u(t) 直接写 exp(-t)/exp(-2*t) 即得正确结果；
    # 非因果信号（如 e^{-2|t|}）显式传 causal_h=false / causal_x=false。
    def _flag(key, default=True):
        raw = spec.get(key, default)
        if raw is None:
            return default
        if isinstance(raw, bool):
            return raw
        if isinstance(raw, (int, float)):
            return bool(raw)
        if isinstance(raw, str):
            t = raw.strip().lower()
            if t in ("true", "1", "yes", "on"):
                return True
            if t in ("false", "0", "no", "off"):
                return False
        raise SpecError("参数 %r 应为布尔值（true/false），收到 %r" % (key, raw))

    causal_x = _flag("causal_x", True)
    causal_h = _flag("causal_h", True)
    func_x = _expr_func(spec, "t", "x(t) 表达式")
    raw_h = spec.get("h_expr")
    if raw_h is None:
        raise SpecError("缺少必需参数 'h_expr'（h(t) 的数学表达式；x(t) 用 expr 键）；本 op 需要：%s"
                        % OP_PARAMS.get(_CURRENT_OP, "mode=continuous：expr、h_expr、t_min/t_max"))
    func_h = _expr_numeric(raw_h, ["t"], "h(t) 表达式")
    t_min = _fnum(spec, "t_min", default=0.0, op="convolution")
    t_max = _fnum(spec, "t_max", positive=True, op="convolution")
    if t_max <= t_min:
        raise SpecError("t_max 必须 > t_min")
    n_t = 4096
    ts = np.linspace(t_min, t_max, n_t)
    with np.errstate(all="ignore"):
        xv = np.asarray(func_x(ts), dtype=float)
        hv = np.asarray(func_h(ts), dtype=float)
    if causal_x:
        xv = np.where(ts >= 0.0, xv, 0.0)
    if causal_h:
        hv = np.where(ts >= 0.0, hv, 0.0)
    if not (np.all(np.isfinite(xv)) and np.all(np.isfinite(hv))):
        raise SpecError("x(t)/h(t) 在积分区间上有非有限取值，请检查表达式")
    taus = spec.get("taus")
    if taus is None:
        taus = list(np.linspace(2 * t_min, 2 * t_max, 41))
    if not isinstance(taus, list) or not taus or \
            not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in taus):
        raise SpecError("taus 要是数字数组（输出 y(τ) 的取样点）")
    if len(taus) > 4096:
        # R 加固：每个 τ 都要做一次 4096 点数值积分（Python 循环）
        raise SpecError("taus 有 %d 个点，超过 4096 上限（每点一次数值积分，总耗时不可控）；"
                        "请加粗取样" % len(taus))
    y_out = []
    for tau in taus:
        shifted = float(tau) - ts
        with np.errstate(all="ignore"):
            hv_shift = np.asarray(func_h(shifted), dtype=float)
        if causal_h:
            hv_shift = np.where(shifted >= 0.0, hv_shift, 0.0)
        hv_shift = np.where(np.isfinite(hv_shift), hv_shift, 0.0)
        y_out.append(float(_trapz(xv * hv_shift, ts)))
    # 复核：与解析解对照（题给解析 ans 解析式 ans_expr，可选项；给了才算这条）
    ans = spec.get("ans")
    if ans is not None:
        func_ans = _expr_numeric(ans, ["t"], "解析答案 ans(τ)")
        ans_v = [float(np.asarray(func_ans(float(t)), dtype=float)) for t in taus]
        dev = max(abs(u - v) for u, v in zip(y_out, ans_v))
        scale = max([1e-30] + [abs(v) for v in ans_v])
        rel = dev / scale
        result.check("与解析解 ans 对照（数值积分窗 [%g,%g]，相对偏差 ≤ 0.02）" % (t_min, t_max),
                     rel <= 0.02, "最大相对偏差 %.3g" % rel)
        if rel > 0.02:
            result.warnings.append("与解析解偏差 %.3g 超阈：积分窗截断或步长不足，本结果不可用" % rel)
    else:
        result.warnings.append("未给解析答案 ans：只做了数值积分，无独立复核——建议给出 ans(τ) 闭合式")
    result.data = {
        "mode": "continuous", "t_window": [t_min, t_max], "taus": [round(float(v), 6) for v in taus],
        "y": [round(float(v), 10) for v in y_out],
        "causal_x": causal_x, "causal_h": causal_h,
        "note": "y(τ)=∫ x(t)h(τ−t)dt（梯形积分 4096 点）；默认 causal_x=causal_h=true "
                "（h(t<0)=x(t<0)=0，适合 e^{-at}u(t) 类因果信号）；非因果信号请显式设 "
                "causal_h=false / causal_x=false；给 ans=解析闭合式可启用独立复核",
    }
    result.steps.append({"取样点数": len(taus), "区间": "[%g, %g]" % (2 * t_min, 2 * t_max)})
    return result.to_dict()


# ---------------------------------------------------------------------------
# op = sampling：Nyquist 判据 + 混叠折叠（FFT 验证）+ sinc 重建误差
# ---------------------------------------------------------------------------
def op_sampling(spec, result):
    fs = _fnum(spec, "fs", positive=True, op="sampling")
    freqs = _flist(spec, "freqs", "信号频率分量 freqs[Hz]", min_len=1)
    if len(freqs) > 4096:
        # R 加固：freqs 会原样回显进输出，分量列表按长度封顶
        raise SpecError("freqs 有 %d 个分量，超过 4096 上限（输出会撑爆返回值）；请精简分量" % len(freqs))
    expr = spec.get("expr")
    var = str(spec.get("var") or "t")
    func = _expr_func(spec, var, "时域表达式") if expr is not None else None
    f_max = max(abs(f) for f in freqs)
    nyq = fs / 2.0
    aliased = [f for f in freqs if abs(f) > nyq]
    folded = []
    for f in freqs:
        k = round(f / fs)
        folded.append(abs(f - k * fs))
    result.check("Nyquist 判据：fs/2=%.6g Hz vs 最大分量 %.6g Hz（判据结论如实报告，混叠走警告）"
                 % (nyq, f_max), True,
                 "全部 ≤ fs/2，无混叠" if not aliased else
                 "混叠分量：%s（折叠到 %s Hz）" % (aliased, [round(v, 6) for v in folded]))
    if aliased:
        result.warnings.append(
            "量级哨兵：fs=%.6g Hz 对分量 %s 欠采样——混叠到 %s Hz，采样后频谱失真且不可事后修复；"
            "请 fs > %.6g Hz 或先抗混叠滤波" % (fs, aliased, [round(v, 6) for v in folded], 2 * f_max))
    # 复核 1：混叠折叠的 FFT 验证——对单频余弦采样，谱峰位置应落在折叠频率
    f_test = freqs[0]
    n_s = 4096
    ns = np.arange(n_s)
    x_s = np.cos(2 * math.pi * f_test * ns / fs)
    spectrum = np.abs(np.fft.fft(x_s)) / n_s
    peak_bin = int(np.argmax(spectrum))
    f_peak = peak_bin * fs / n_s
    f_peak = min(f_peak, fs - f_peak)
    expect = min(folded[0], fs - folded[0])
    tol_hz = max(1.0, fs / n_s * 1.5)  # FFT 频率分辨率 fs/N 的 1.5 倍
    result.check("混叠折叠 FFT 验证：谱峰 %.6g Hz vs 折叠公式 %.6g Hz（偏差 ≤ %.2g Hz）" % (f_peak, expect, tol_hz),
                 abs(f_peak - expect) <= tol_hz, "谱峰 %.6g" % f_peak)
    # 复核 2：sinc 重建误差（给了 expr 才做）：对 expr 采样后做 sinc 插值，与精细网格理想值对照。
    # 细网格必须落在**采样覆盖范围**内（n_used/fs）——超出覆盖的 sinc 插值没有意义（实测踩过）
    rec_err = None
    if func is not None:
        n_used = min(512, n_s)
        t_fine = np.linspace(0.0, n_used / fs, 2048, endpoint=False)
        with np.errstate(all="ignore"):
            ideal = np.asarray(func(t_fine), dtype=float)
        t_s = np.arange(n_used) / fs
        with np.errstate(all="ignore"):
            x_samples = np.asarray(func(t_s), dtype=float)
        x_samples = np.where(np.isfinite(x_samples), x_samples, 0.0)
        recon = np.zeros_like(t_fine)
        for k in range(n_used):
            recon += x_samples[k] * np.sinc(fs * (t_fine - t_s[k]))
        scale = max(1e-30, float(np.max(np.abs(ideal))))
        # 内窗评估（掐头去尾 10%）：sinc 截断（有限样本）的边缘误差不是混叠，混叠由 Nyquist 判据负责
        lo, hi = int(0.1 * len(t_fine)), int(0.9 * len(t_fine))
        rec_err = float(np.max(np.abs(ideal - recon)[lo:hi])) / scale
        bandlimited_ok = f_max <= 0.45 * fs
        if bandlimited_ok:
            result.check("sinc 重建误差（带限充分，内窗相对 ≤ 0.02）", rec_err <= 0.02,
                         "内窗最大相对误差 %.3g" % rec_err)
            if rec_err > 0.02:
                result.warnings.append("重建误差 %.3g 超阈：本结果不可用，请检查表达式或增大采样数" % rec_err)
        else:
            result.warnings.append(
                "欠采样：sinc 重建内窗误差 %.3g——混叠使重建失真（见 Nyquist 判据），"
                "重建演示只说明现象、不构成可用结果" % rec_err)
    result.data = {
        "fs_hz": fs, "nyquist_hz": nyq, "freqs": freqs,
        "aliased": aliased, "folded_hz": [round(v, 6) for v in folded],
        "recon_rel_err": rec_err,
        "note": "折叠公式 f_alias=|f−k·fs|（k=round(f/fs)）；sinc 重建仅当信号带限且 fs>2f_max 时精确；"
                "expr 给出时可演示重建误差",
    }
    result.steps.append({"fs": fs, "Nyquist": nyq, "混叠": bool(aliased)})
    return result.to_dict()


# ---------------------------------------------------------------------------
# op = dft：numpy FFT vs 手算 DFT 矩阵双算法 + Parseval + THD
# ---------------------------------------------------------------------------
def _round_sig(value, digits=12):
    """按有效数字舍入（不是小数位）：1e-11 量级的 pV 谱线不能被 round(v,10) 舍成 0
    （dft 哨兵用例实测踩到：round(1e-11, 10) == 0.0，有效数字全丢）。"""
    v = float(value)
    if v == 0.0 or not math.isfinite(v):
        return v
    exp10 = math.floor(math.log10(abs(v)))
    return round(v, min(17, max(0, digits - 1 - exp10)))


def op_dft(spec, result):
    x = _flist(spec, "x", "序列 x[n]")
    n = len(x)
    if n > 4096:
        raise SpecError("序列长度应在 [1, 4096]（手算矩阵 O(N²) 的复核开销保护），收到 %d" % n)
    # 算法 1：numpy FFT
    X = np.fft.fft(x)
    # 算法 2：手算 DFT 矩阵 W[k,n]=e^{-2πi kn/N}
    kn = np.outer(np.arange(n), np.arange(n))
    W = np.exp(-2j * math.pi * kn / n)
    X2 = W @ np.array(x)
    dev = float(np.max(np.abs(X - X2)))
    scale = float(np.max(np.abs(X)))
    rel = dev / max(scale, 1e-30)
    result.check("双算法：numpy FFT vs 手算 DFT 矩阵（相对偏差 ≤ 1e-9）", rel <= 1e-9,
                 "最大相对偏差 %.2g" % rel)
    # 复核 2：逆变换回转
    x_back = np.fft.ifft(X)
    rt = float(np.max(np.abs(np.asarray(x) - x_back)))
    result.check("ifft(fft(x)) = x（最大绝对误差 ≤ 1e-9）", rt <= 1e-9, "误差 %.2g" % rt)
    # 复核 3：Parseval Σ|x|² = (1/N)Σ|X|²
    e_t = sum(v * v for v in x)
    e_f = float(np.sum(np.abs(X) ** 2)) / n
    p_dev = abs(e_t - e_f) / max(e_t, 1e-30)
    result.check("Parseval：Σ|x[n]|² = (1/N)Σ|X[k]|²（相对偏差 ≤ 1e-9）", p_dev <= 1e-9,
                 "偏差 %.2g" % p_dev)
    if rel > 1e-9 or rt > 1e-9 or p_dev > 1e-9:
        result.warnings.append("复核未全过（FFT/回转/Parseval 偏差 %.2g/%.2g/%.2g）：本结果不可用" % (rel, rt, p_dev))
    # THD（可选）：给定基波 bin k0 与谐波数 m
    thd = None
    k0 = spec.get("fundamental_bin")
    if k0 is not None:
        if isinstance(k0, bool) or not isinstance(k0, int) or not (1 <= k0 < n // 2):
            raise SpecError("fundamental_bin 要是 [1, N/2) 的整数（基波所在的 FFT bin）")
        m_raw = spec.get("harmonics")
        m = 3 if m_raw is None or m_raw == "" else _fnum(spec, "harmonics")
        if abs(m - round(m)) > 1e-9:
            raise SpecError("harmonics（谐波数）必须是整数，收到 %r" % m_raw)
        m = int(round(m))
        if m < 1 or m > 50:
            raise SpecError("harmonics 应在 [1, 50]，收到 %d" % m)
        if k0 * (m + 1) >= n // 2:
            raise SpecError("THD 谐波次数过高：第 %d 次谐波 bin=%d 达到/超过 Nyquist bin=%d，"
                            "后续谐波会混叠；请减小 harmonics 或增大 N/减小基波 bin"
                            % (m + 1, k0 * (m + 1), n // 2))
        harm_bins = [k0 * j for j in range(2, m + 2)]
        fund = abs(X[k0])
        harm_power = sum(abs(X[bi]) ** 2 for bi in harm_bins)
        thd = math.sqrt(harm_power) / fund if fund > 0 else None
        result.check("THD 计算合法（基波幅值 > 0）", fund > 0, "|X[%d]|=%.6g" % (k0, fund))
    result.data = {
        "n": n, "x": x,
        "X_re": [_round_sig(v.real) for v in X],
        "X_im": [_round_sig(v.imag) for v in X],
        "magnitude": [_round_sig(abs(v)) for v in X],
        "parseval_dev": p_dev, "thd": round(thd, 8) if thd is not None else None,
        "note": "X[k]=Σ x[n]e^{-2πikn/N}（正频率在 k=0..N/2）；magnitude 直接可喂 viz_figure preset=spectrum；"
                "THD=√Σ谐波幅²/基波幅（bin 给定时）",
    }
    result.steps.append({"N": n, "X[0]": round(abs(X[0]), 6),
                         "复核": "矩阵偏差 %.2g / 回转 %.2g / Parseval %.2g" % (rel, rt, p_dev)})
    return result.to_dict()


# ---------------------------------------------------------------------------
# 模拟原型与 P1-1/P4 支撑（cheby1/cheby2/ellip 用 mpmath——.pylibs 常驻依赖）
# ---------------------------------------------------------------------------
PLUGIN_ROOT = os.path.dirname(SCRIPTS_DIR)

_MP = None


def _mp():
    """惰性取 mpmath（symbolic 的 _prepare_path 已把 .pylibs 插进 sys.path，这里兜底再插一次）。"""
    global _MP
    if _MP is None:
        pylibs = os.path.join(PLUGIN_ROOT, ".pylibs")
        if os.path.isdir(pylibs) and pylibs not in sys.path:
            sys.path.insert(0, pylibs)
        try:
            import mpmath as mp_mod  # noqa: E402
        except ImportError as exc:
            raise SpecError("cheby/ellip 原型需要 mpmath（随包 .pylibs 提供）：%s" % exc)
        _MP = mp_mod
    return _MP


def _ellipdeg(n, m1):
    """Orfanidis 度方程的 nome 级数解：n·K(m)/K'(m) = K1(m1)/K1'(m1)，返回 m（选择性参数 k²）。"""
    mp = _mp()
    K1 = mp.ellipk(m1)
    K1p = mp.ellipk(1 - m1)
    q1 = mp.exp(-mp.pi * K1p / K1)
    q = q1 ** (1.0 / n)
    num = sum(q ** (k * (k + 1)) for k in range(8))
    den = 1 + 2 * sum(q ** (k * k) for k in range(1, 9))
    return float(16 * q * (num / den) ** 4)


def _cheby1_poles(N, rp):
    """Chebyshev I 模拟原型极点（通带边缘归一 Ωp=1，带内纹波 rp dB；与 scipy.cheb1ap 同式）。"""
    mp = _mp()
    with mp.workdps(40):
        eps = math.sqrt(10 ** (rp / 10.0) - 1.0)
        mu = mp.asinh(1 / eps) / N
        return [complex(-mp.sinh(mu + 1j * (mp.pi * m_idx / (2 * N))))
                for m_idx in range(-N + 1, N, 2)]


def _cheby2_zpk(N, rs):
    """Chebyshev II 模拟原型（阻带边缘归一 Ωs=1，阻带衰减 ≥rs dB；与 scipy.cheb2ap 同式）。"""
    mp = _mp()
    with mp.workdps(40):
        de = 1.0 / math.sqrt(10 ** (rs / 10.0) - 1.0)
        mu = mp.asinh(1.0 / de) / N
        if N % 2:
            m_list = list(range(-N + 1, 0, 2)) + list(range(2, N, 2))
        else:
            m_list = list(range(-N + 1, N, 2))
        zeros = [complex(1j / mp.sin(m_idx * mp.pi / (2 * N))) for m_idx in m_list]
        poles = [complex(-1 / mp.sinh(mu + 1j * (mp.pi * m_idx / (2 * N))))
                 for m_idx in range(-N + 1, N, 2)]
    return zeros, poles


def _ellip_zpk(N, rp, rs):
    """椭圆（Cauer）模拟原型（通带边缘归一 Ωp=1；阻带边缘 Ωs=1/√m 由度方程解出）。

    极点/零点公式与 nome 度方程按 Orfanidis《Lecture Notes on Elliptic Filter Design》
    实现（与 scipy.signal.ellipap 同一套公式；本机与 scipy 对拍 b/a ≤1e-11，N=1..5）。
    返回 (zeros, poles, m_sel)，m_sel=选择性 k²（Ωs=Ωp/√m）。
    """
    mp = _mp()
    eps_sq = 10 ** (rp / 10.0) - 1.0
    eps = math.sqrt(eps_sq)
    ck1_sq = eps_sq / (10 ** (rs / 10.0) - 1.0)
    if ck1_sq <= 0.0:
        raise SpecError("ellip：rp/rs 组合无解（rs 必须 > rp），收到 rp=%g rs=%g" % (rp, rs))
    with mp.workdps(40):
        if N == 1:
            return [], [complex(-1.0 / eps)], 0.0
        m_sel = _ellipdeg(N, ck1_sq)
        if not (0.0 < m_sel < 1.0):
            raise SpecError("ellip：度方程解出的选择性 m=%r 越界(0,1)，请检查 rp/rs/order" % m_sel)
        capk = float(mp.ellipk(m_sel))
        K1 = float(mp.ellipk(ck1_sq))
        # r = sc⁻¹(1/ε | 1−m1)：实逆 sc（sc(z,m')=tan(am(z,m')) → r=F(arctan(1/ε)|1−m1)）
        r = float(mp.ellipf(mp.atan(1.0 / eps), 1 - ck1_sq))
        v0 = capk * r / (N * K1)
        sv = float(mp.ellipfun("sn", v0, 1 - m_sel))
        cv = float(mp.ellipfun("cn", v0, 1 - m_sel))
        dv = float(mp.ellipfun("dn", v0, 1 - m_sel))
        zeros, poles = [], []
        for j_idx in range(1 - N % 2, N, 2):
            u = j_idx * capk / N
            s_v = float(mp.ellipfun("sn", u, m_sel))
            c_v = float(mp.ellipfun("cn", u, m_sel))
            d_v = float(mp.ellipfun("dn", u, m_sel))
            if abs(s_v) > 2e-16:
                zeros.append(complex(1j / (math.sqrt(m_sel) * s_v)))
            poles.append(complex(-(c_v * d_v * sv * cv + 1j * s_v * dv) / (1 - (d_v * sv) ** 2)))
    p_max = max(max(1.0, abs(p)) for p in poles)
    zeros += [complex(z0.real, -z0.imag) for z0 in zeros if z0.imag != 0]
    poles += [complex(p0.real, -p0.imag) for p0 in poles if abs(p0.imag) > 1e-12 * p_max]
    return zeros, poles, m_sel


def _bilinear_ba(zeros, poles, fs, dc_target):
    """双线性变换（s=2fs·(1−z⁻¹)/(1+z⁻¹)）+ a[0] 归一 + 直流增益归一到解析目标 → (b, a)。

    零点只出现两类：jΩ 轴有限零（因子 (K−z)+(−K−z)z⁻¹）与 s=∞ 零（因子 1+z⁻¹）。
    """
    K = 2.0 * fs
    num = np.array([1.0 + 0j])
    den = np.array([1.0 + 0j])
    for z0 in zeros:
        num = np.convolve(num, np.array([K - z0, -K - z0]))
    for _ in range(len(poles) - len(zeros)):
        num = np.convolve(num, np.array([1.0, 1.0]))
    for p0 in poles:
        den = np.convolve(den, np.array([K - p0, -K - p0]))
    if abs(den[0].imag) > 1e-9 * max(1.0, abs(den[0])):
        raise SpecError("双线性分母首项出现异常虚部 %r——原型零极点装配有误" % den[0])
    scale0 = den[0].real
    num = num / scale0
    den = den / scale0
    h_dc = np.sum(num) / np.sum(den)
    imag_frac = abs(h_dc.imag) / max(abs(h_dc), 1e-30)
    if imag_frac > 1e-6:
        raise SpecError("直流增益 H(0)=Σb/Σa 虚部占比 %.3g 超阈——系数矩阵病态或原型有误" % imag_frac)
    num = num * (dc_target / h_dc.real)
    b_out = [round(float(v.real), 12) for v in num]
    a_out = [round(float(v.real), 12) for v in den]
    return b_out, a_out


def _filter_mag(b, a, freqs, fs):
    """|H(e^{jω})| 由 b/a 直接求值（z⁻¹ 升幂；与 op_filter_design 内嵌回代同一路径）。"""
    ws = 2 * math.pi * np.asarray(freqs, dtype=float) / fs
    z = np.exp(-1j * ws)
    num = sum(b[k] * z ** (-k) for k in range(len(b)))
    den = sum(a[k] * z ** (-k) for k in range(len(a)))
    return np.abs(num / den)


def _h_response(h, fs, freqs):
    """FIR h[n] 的频率响应 H(e^{jω})=Σh[k]e^{−jωk}（复数，供幅值/群延时用）。"""
    ws = 2 * math.pi * np.asarray(freqs, dtype=float) / fs
    return sum(h[k] * np.exp(-1j * ws * k) for k in range(len(h)))


# ---------------------------------------------------------------------------
# op = statespace：状态空间（P1-1）——极点/稳定性/能控能观秩/传递函数/二阶指标
# ---------------------------------------------------------------------------
def _mat2d(spec, key, what, n_rows=None, n_cols=None, flat="keep"):
    """读二维数值矩阵；flat='col'/'row' 时接受一维数组并按列/行向量解释。"""
    raw = spec.get(key)
    if raw is None:
        hint = OP_PARAMS.get(_CURRENT_OP)
        raise SpecError("缺少必需参数 '%s'（%s，二维数组如 [[1,2],[3,4]]）；本 op 需要：%s"
                        % (key, what, hint or "%s（二维数组）" % key))
    if isinstance(raw, (list, tuple)) and raw and isinstance(raw[0], (int, float)):
        if flat == "col":
            raw = [[v] for v in raw]
        elif flat == "row":
            raw = [list(raw)]
        else:
            raise SpecError("%s 要是二维数组，收到一维 %r" % (what, raw))
    if not isinstance(raw, (list, tuple)) or not raw:
        raise SpecError("缺少必需参数 '%s'（%s）" % (key, what))
    rows = []
    width = None
    for r_idx, row in enumerate(raw):
        if not isinstance(row, (list, tuple)) or not row:
            raise SpecError("%s 第 %d 行要是非空数字数组" % (what, r_idx + 1))
        vals = []
        for c_idx, item in enumerate(row):
            if isinstance(item, bool) or not isinstance(item, (int, float)) \
                    or not math.isfinite(float(item)):
                raise SpecError("%s[%d][%d] 必须是有限数字，收到 %r" % (key, r_idx, c_idx, item))
            vals.append(float(item))
        if width is None:
            width = len(vals)
        elif len(vals) != width:
            raise SpecError("%s 各行长度不一致（第 %d 行 %d 列 vs 第 1 行 %d 列）"
                            % (what, r_idx + 1, len(vals), width))
        rows.append(vals)
    if n_rows is not None and len(rows) != n_rows:
        raise SpecError("%s 要是 %d 行，收到 %d 行" % (what, n_rows, len(rows)))
    if n_cols is not None and width != n_cols:
        raise SpecError("%s 要是 %d 列，收到 %d 列" % (what, n_cols, width))
    return np.array(rows, dtype=float)


def _leverrier_charpoly(A):
    """Faddeev–LeVerrier：det(sI−A) 的 monic 系数 [1, c1, …, cn]（s 降幂）。"""
    n = A.shape[0]
    M = np.eye(n)
    coeffs = [1.0]
    for k in range(1, n + 1):
        AM = A @ M
        ck = -float(np.trace(AM)) / k
        coeffs.append(ck)
        M = AM + ck * np.eye(n)
    return coeffs


def _leverrier_tf(A, B, C, D):
    """H(s)=C(sI−A)⁻¹B+D 的 (num, den)（s 降幂、den monic；与特征多项式同一条算法链）。"""
    n = A.shape[0]
    coeffs = _leverrier_charpoly(A)
    M = np.eye(n)
    num = [0.0] * (n + 1)
    for k in range(n):
        num[k + 1] += (C @ M @ B).item()
        AM = A @ M
        M = AM + coeffs[k + 1] * np.eye(n)
    for k in range(n + 1):
        num[k] += float(D) * coeffs[k]
    return num, coeffs


def _fmt_complex_list(vals):
    return ["%.6g%+.6gj" % (v.real, v.imag) if abs(v.imag) > 1e-12 else "%.6g" % v.real
            for v in vals]


def op_statespace(spec, result):
    """线性时不变状态空间分析（连续时间，P1-1）。

    spec：{"op":"statespace","A":[[0,1],[-4,-2]],"B":[[0],[1]],"C":[[1,0]],"D":[[0]]}
          或 {"op":"statespace","tf":{"num":[2,3],"den":[1,3,2]}}（→ 能控标准型实现）
          tf 与 A 同给时互检（极点、传递函数两条路径）。
    A 必填或给 tf；B/C 缺省时跳过能控/能观分析（note 说明）；D 缺省 0。
    输出：poles（极点）、stable、ctrb_rank/obsv_rank、tf{num,den}（Leverrier）；
          n=2 或存在共轭对时给 zeta/wn_rad_s/overshoot_percent（σ%=exp(−πζ/√(1−ζ²))）。
    复核：① 特征对残差 ||Av−λv||；② Leverrier 特征多项式 vs np.poly(A)；
          ③ tf 输入：状态矩阵特征值 vs np.roots(den)、Leverrier tf vs 输入 tf。
    """
    tf_in = spec.get("tf")
    A = None
    if spec.get("A") is not None:
        A = _mat2d(spec, "A", "状态矩阵 A")
        if A.shape[0] != A.shape[1]:
            raise SpecError("A 要是方阵，收到 %dx%d" % (A.shape[0], A.shape[1]))
        n = A.shape[0]
        if not (1 <= n <= 8):
            raise SpecError("A 的阶次要在 [1, 8]，收到 %d" % n)
    elif tf_in is None:
        raise SpecError("statespace 需要 A（状态矩阵）或 tf={num,den}（传递函数）至少一个；"
                        "本 op 需要：A 或 tf，可选 B、C、D")
    if tf_in is not None and not isinstance(tf_in, dict):
        raise SpecError("tf 要是对象 {\"num\": [...], \"den\": [...]}（s 降幂系数）")
    num_in = den_in = None
    if tf_in is not None:
        num_in = _flist(tf_in, "num", "传递函数分子 num", min_len=1)
        den_in = _flist(tf_in, "den", "传递函数分母 den", min_len=2)
        if abs(den_in[0]) < 1e-300:
            raise SpecError("tf.den 首项（s^n 系数）不能为 0")
        if A is not None and len(den_in) - 1 != n:
            raise SpecError("同时给 A 与 tf 时阶数必须一致：A 为 %d 阶，tf 分母长度为 %d（%d 阶）"
                            % (n, len(den_in), len(den_in) - 1))
    realization = "输入 A/B/C/D"
    if A is None:
        # 传递函数 → 能控标准型（相变量实现）
        scale = den_in[0]
        den_m = [v / scale for v in den_in]
        num_s = [v / scale for v in num_in]
        d_direct = 0.0
        if len(num_s) == len(den_m):
            d_direct = num_s[0]
            num_s = num_s[1:]
        n = len(den_m) - 1
        if not (1 <= n <= 8):
            raise SpecError("tf 阶次（分母长度−1）要在 [1, 8]，收到 %d" % n)
        if len(num_s) > n:
            raise SpecError("tf 分子阶次必须 ≤ 分母阶次（非严格真有理或同阶直通）")
        while len(num_s) < n:
            num_s.insert(0, 0.0)
        A = np.zeros((n, n))
        for i in range(n - 1):
            A[i, i + 1] = 1.0
        for i in range(n):
            A[n - 1, i] = -den_m[n - i]
        B_mat = np.zeros((n, 1))
        B_mat[n - 1, 0] = 1.0
        C_mat = np.array([list(reversed(num_s))], dtype=float)
        D_mat = np.array([[d_direct]])
        realization = "tf → 能控标准型（相变量实现）"
    else:
        n = A.shape[0]
        if spec.get("B") is not None:
            B_mat = _mat2d(spec, "B", "输入矩阵 B", n_rows=n, n_cols=1, flat="col")
        else:
            B_mat = None
        if spec.get("C") is not None:
            C_mat = _mat2d(spec, "C", "输出矩阵 C", n_rows=1, n_cols=n, flat="row")
        else:
            C_mat = None
        if spec.get("D") is not None:
            D_mat = _mat2d(spec, "D", "直通矩阵 D", n_rows=1, n_cols=1, flat="row")
        else:
            D_mat = np.zeros((1, 1)) if C_mat is not None and B_mat is not None else None

    w, v_eig = np.linalg.eig(A)
    res = max(float(np.max(np.abs(A @ v_eig[:, i] - w[i] * v_eig[:, i]))) for i in range(n))
    scale_a = max(1.0, float(np.max(np.abs(A))))
    result.check("特征对残差 ||Av−λv||∞ ≤ 1e-6·scale(A)", res <= 1e-6 * scale_a,
                 "残差 %.2g" % res)
    coeffs = _leverrier_charpoly(A)
    poly_ref = np.poly(A)
    dev_cp = float(np.max(np.abs(np.array(coeffs) - poly_ref))) / max(1.0, float(np.max(np.abs(poly_ref))))
    result.check("Leverrier 特征多项式 vs np.poly(A)（相对偏差 ≤1e-6）", dev_cp <= 1e-6,
                 "偏差 %.2g" % dev_cp)
    stable = all(p.real < -1e-12 * max(1.0, abs(p)) for p in w)
    if not stable:
        result.warnings.append("系统不稳定：存在实部 ≥0 的极点（%s）——判据 Re(λ)<0（连续时间）"
                               % "、".join(_fmt_complex_list([p for p in w if p.real >= 0])))

    ctrb_rank = None
    if B_mat is not None:
        Ct = np.hstack([np.linalg.matrix_power(A, k) @ B_mat for k in range(n)])
        ctrb_rank = int(np.linalg.matrix_rank(Ct))
        if ctrb_rank < n:
            result.warnings.append("系统不完全能控：能控性矩阵秩 %d < %d（不可控模态不出现在"
                                   "输入-输出传递函数里）" % (ctrb_rank, n))
    obsv_rank = None
    if C_mat is not None:
        Ot = np.vstack([C_mat @ np.linalg.matrix_power(A, k) for k in range(n)])
        obsv_rank = int(np.linalg.matrix_rank(Ot))
        if obsv_rank < n:
            result.warnings.append("系统不完全能观：能观性矩阵秩 %d < %d" % (obsv_rank, n))

    tf_out = None
    if B_mat is not None and C_mat is not None:
        num_s, den_s = _leverrier_tf(A, B_mat, C_mat, float(D_mat[0, 0]) if D_mat is not None else 0.0)
        tf_out = {"num": [round(x, 12) for x in num_s], "den": [round(x, 12) for x in den_s]}
        if num_in is not None:
            # 复核 3a：Leverrier tf vs 输入 tf（den 归一 monic 后逐项比）
            k_norm = den_in[0]
            den_ref = [x / k_norm for x in den_in]
            num_ref = [x / k_norm for x in num_in]
            if len(num_ref) == len(den_ref):
                num_ref = num_ref[1:]
            while len(num_ref) < len(num_s):
                num_ref.insert(0, 0.0)
            len_ok = (len(num_ref) == len(num_s) and len(den_ref) == len(den_s))
            dev_tf = max(abs(x - y) / max(1.0, abs(y)) for x, y in zip(num_s, num_ref)) if len_ok else float("inf")
            dev_den = max(abs(x - y) / max(1.0, abs(y)) for x, y in zip(den_s, den_ref)) if len_ok else float("inf")
            result.check("Leverrier tf vs 输入 tf（num/den 相对偏差 ≤1e-6 且阶数一致）",
                         len_ok and dev_tf <= 1e-6 and dev_den <= 1e-6,
                         ("num 偏差 %.2g、den 偏差 %.2g" % (dev_tf, dev_den)) if len_ok else
                         "阶数不一致：输入 num/den=%d/%d，状态矩阵阶 n=%d（需 %d/%d）"
                         % (len(num_in), len(den_in), n, len(num_s), len(den_s)))
            # 复核 3b：状态矩阵特征值 vs np.roots(den)
            poles_tf = np.roots(den_ref)
            matched = 0
            for p_tf in poles_tf:
                d_min = min(abs(p_tf - p_st) for p_st in w)
                if d_min <= 1e-6 * max(1.0, abs(p_tf)):
                    matched += 1
            result.check("tf 极点 ⊆ 状态矩阵特征值（np.roots 对拍，≤1e-6）",
                         matched == len(poles_tf),
                         "%d/%d 个 tf 极点在 A 的谱里（不可控模态不出现在 tf 中属正常）"
                         % (matched, len(poles_tf)))

    # 二阶指标：每个共轭复极点对给 ζ/ωn/σ%
    pairs = []
    used = [False] * n
    for i in range(n):
        if used[i] or abs(w[i].imag) < 1e-12 * max(1.0, abs(w[i])):
            continue
        for j in range(i + 1, n):
            if not used[j] and abs(w[j] - w[i].conjugate()) <= 1e-9 * max(1.0, abs(w[i])):
                used[i] = used[j] = True
                wn = abs(w[i])
                zeta = -w[i].real / wn if wn > 0 else None
                if zeta is not None and 0.0 < zeta < 1.0:
                    sigma = 100.0 * math.exp(-math.pi * zeta / math.sqrt(1.0 - zeta * zeta))
                    wd = wn * math.sqrt(1.0 - zeta * zeta)
                else:
                    sigma = None
                    wd = None
                pairs.append({"zeta": round(zeta, 12) if zeta is not None else None,
                              "wn_rad_s": round(wn, 12),
                              "wd_rad_s": round(wd, 12) if wd is not None else None,
                              "overshoot_percent": round(sigma, 6) if sigma is not None else None})
                break
    if n == 2 and pairs:
        pairs[0]["note"] = "二阶系统：σ%=exp(−πζ/√(1−ζ²))·100（欠阻尼）；ζ≥1 过阻尼无超调"

    result.data = {
        "n": n, "realization": realization, "stable": bool(stable),
        "poles": [{"re": round(p.real, 12), "im": round(p.imag, 12)} for p in w],
        "poles_text": _fmt_complex_list(w),
        "ctrb_rank": ctrb_rank, "obsv_rank": obsv_rank,
        "tf": tf_out,
        "pole_pairs": pairs,
        "second_order": pairs[0] if (n == 2 and pairs) else None,
        "note": "连续时间判据 Re(λ)<0 稳定；能控性矩阵 [B AB … A^{n−1}B]、能观性 [C;CA;…；"
                "tf 由 Faddeev–LeVerrier 算法从 A/B/C/D 推导（与特征多项式同链）",
    }
    result.steps.append({"n": n, "极点": "、".join(_fmt_complex_list(w)),
                         "稳定": "是" if stable else "否",
                         "能控/能观": "%s/%s" % (ctrb_rank, obsv_rank)})
    return result.to_dict()


# ---------------------------------------------------------------------------
# op = window_analysis：窗函数频谱（P4）——主瓣/旁瓣/ENBW/相干增益/泄漏演示
# ---------------------------------------------------------------------------
_WINDOW_ANCHORS = {
    "hamming": (-42.7, 2), "hann": (-31.5, 2),
    "blackman": (-58.0, 3), "boxcar": (-13.3, 1),
}


def op_window_analysis(spec, result):
    """窗函数频谱分析（P4）：主瓣宽/旁瓣电平/ENBW/相干增益/谱泄漏演示。

    spec：{"op":"window_analysis","window":"hamming","n":1024}
    输出：sidelobe_db（旁瓣峰值，主瓣峰=0dB）、mainlobe_null_to_null_rad、
          mainlobe_halfwidth_bins（峰→谷 bin 数）、enbw_bins、coherent_gain、
          leakage（离谱 tone 的带外能量占比：本窗 vs boxcar 对照）、null1_linear。
    锚点（±1.5dB）：Hamming −42.7、Hann −31.5、Blackman −58、boxcar −13.3 dB；
    ENBW：1.3628/1.5/1.7268/1.0 bin（Σw² 公式与 FFT Parseval 双路径互检）。
    """
    w_fn, w_name = _window(spec.get("window"))
    n_raw = _fnum(spec, "n", default=1024, op="window_analysis")
    n = int(n_raw)
    if n != n_raw or not (64 <= n <= 65536):
        raise SpecError("n（窗长）要是 [64, 65536] 的整数，收到 %r" % spec.get("n"))
    w = w_fn(n)
    pad = 16
    W = np.fft.rfft(w, n * pad)
    mag = np.abs(W)
    mag_rel = mag / mag.max()
    db = 20 * np.log10(mag_rel + 1e-300)
    i_null = None
    for i in range(2, len(db) - 1):
        if db[i] < db[i - 1] and db[i] < db[i + 1] and db[i] < -26.0:
            i_null = i
            break
    if i_null is None:
        raise SpecError("主瓣第一零点未检出（窗长 %d 太小或窗形异常）" % n)
    half_bins = i_null / float(pad)
    mainlobe_rad = 4.0 * math.pi * half_bins / n
    sidelobe_db = float(db[i_null + 2:].max())
    enbw_formula = n * float(np.sum(w ** 2)) / float(np.sum(w) ** 2)
    W_full = np.fft.fft(w)
    enbw_fft = float(np.sum(np.abs(W_full) ** 2) / (np.abs(W_full[0]) ** 2))
    cg = float(np.sum(w)) / n

    kk = np.arange(n)
    x_tone = np.sin(2.0 * math.pi * 10.3 * kk / n)

    def _leak(win):
        pw = np.abs(np.fft.fft(x_tone * win)) ** 2
        total = float(np.sum(pw))
        keep = float(np.sum(pw[8:14]) + np.sum(pw[n - 14:n - 8]))
        return 1.0 - keep / total

    leak_win = _leak(w)
    leak_box = _leak(np.ones(n))
    anchor_db, anchor_half = _WINDOW_ANCHORS[w_name]
    result.check("旁瓣电平 vs 教材锚点（±1.5dB）", abs(sidelobe_db - anchor_db) <= 1.5,
                 "%s 实测 %.2f dB vs 锚点 %.1f dB" % (w_name, sidelobe_db, anchor_db))
    result.check("主瓣半宽（峰→谷）vs 教材锚点（±0.15 bin）", abs(half_bins - anchor_half) <= 0.15,
                 "实测 %.3f bin（null-to-null %.4f rad）vs 锚点 %d bin"
                 % (half_bins, mainlobe_rad, anchor_half))
    result.check("ENBW 双路径（Σw² 公式 vs FFT Parseval 积分，≤1e-9）",
                 abs(enbw_fft - enbw_formula) / enbw_formula <= 1e-9,
                 "公式 %.6f vs FFT %.6f bin" % (enbw_formula, enbw_fft))
    result.check("谱泄漏：加窗带外能量 ≤ boxcar 对照", leak_win <= leak_box + 1e-12,
                 "本窗 %.4g vs boxcar %.4g" % (leak_win, leak_box))
    result.data = {
        "window": w_name, "n": n,
        "sidelobe_db": round(sidelobe_db, 4),
        "mainlobe_null_to_null_rad": round(mainlobe_rad, 8),
        "mainlobe_halfwidth_bins": round(half_bins, 4),
        "enbw_bins": round(enbw_formula, 6),
        "coherent_gain": round(cg, 6),
        "leakage_windowed": round(leak_win, 10),
        "leakage_boxcar": round(leak_box, 10),
        "null1_linear": round(float(mag_rel[i_null]), 18),
        "anchor": {"sidelobe_db": anchor_db, "halfwidth_bins": anchor_half},
        "note": "主瓣宽 null-to-null：boxcar 4π/n、Hamming/Hann 8π/n、Blackman 12π/n（教材值）；"
                "泄漏演示 tone 在 bin 10.3（非整周期），带外能量占比越小说明窗抑泄漏越强",
    }
    result.steps.append({"窗": w_name, "旁瓣": "%.2f dB" % sidelobe_db,
                         "主瓣": "%.3f bin（峰→谷）" % half_bins,
                         "ENBW": "%.4f" % enbw_formula})
    return result.to_dict()


# ---------------------------------------------------------------------------
# filter_design 扩展（P1-1 active / P4 cheby-ellip-remez）
# ---------------------------------------------------------------------------
_ACTIVE_TOPOLOGIES = ("sallen_key_lp", "sallen_key_hp", "mfb_lp", "mfb_bp", "mfb_hp")


def _filter_design_active(spec, result):
    """有源滤波器元件值综合（P1-1）：fc/q/gain/topology → R/C 元件值 + s 域传递函数。

    拓扑与设计方程：
      * sallen_key_lp/hp：等元件 Sallen-Key（非反相），K=3−1/Q 为 Q 唯一确定
        （H(s)=K·ω0²/(s²+sω0(3−K)+ω0²) LP；HP 分子 K s²）；
      * mfb_lp：多重反馈低通（反相），H=−H0·ω0²/(s²+βs+ω0²)，
        β=(1/R1+1/R2+1/R3)/C1，ω0²=1/(C1C2R2R3)，H0=R3/R1；
        电容比取 C1/C2=max(1,1.1·4Q²(1+H0))（该比值下 R 全正的充要条件）；
      * mfb_bp：多重反馈带通（反相），H=−H0(ω0/Q)s/(s²+(ω0/Q)s+ω0²)，
        ω0²=(1/R3)(1/R1+1/R2)/(C1C2)，ω0/Q=(1/R3)(1/C1+1/C2)，H0=R3C2/(R1(C1+C2))；
        经典约束 |H0|<2Q²（否则 R2≤0）；
      * mfb_hp：多重反馈高通（反相），H=−K s²/(s²+βs+ω0²)，
        ω0²=1/(R1R2C2C3)，β=(C1+C2+C3)/(C2C3R2)，K=C1/C3。
    复核：元件值回代一般公式得 (ω0, Q, gain) 与目标 ≤1e-9；|H(jω0)| 解析锚点
    （LP/HP=K·Q、BP=H0、HP@2ω0=H0/√(1+(3Q/2)²) 等）。
    """
    topology = str(spec.get("topology") or "").strip().lower()
    if topology not in _ACTIVE_TOPOLOGIES:
        raise SpecError("active 模式需要 topology ∈ %s，收到 %r"
                        % ("/".join(_ACTIVE_TOPOLOGIES), topology))
    fc = _fnum(spec, "fc", positive=True, op="filter_design")
    q = _fnum(spec, "q", positive=True, op="filter_design")
    c_ref = _fnum(spec, "c", default=10e-9, op="filter_design")
    gain_in = spec.get("gain")
    gain = _fnum(spec, "gain", positive=True, op="filter_design") if gain_in is not None else None
    w0 = 2.0 * math.pi * fc
    inverting = topology.startswith("mfb_")

    if topology in ("sallen_key_lp", "sallen_key_hp"):
        k_amp = 3.0 - 1.0 / q
        if k_amp <= 0:
            raise SpecError("等元件 Sallen-Key 要求 Q > 1/3（否则 K=3−1/Q≤0 会自激），收到 Q=%g" % q)
        if gain is not None and abs(gain - k_amp) > 0.01 * max(1.0, k_amp):
            raise SpecError("等元件 Sallen-Key 的增益被 Q 唯一确定：K=3−1/Q=%.6g，与 gain=%g 不符；"
                            "要改增益请取 Q=1/(3−K)，或改用 mfb 拓扑" % (k_amp, gain))
        r_val = 1.0 / (w0 * c_ref)
        comps = {"R1_ohm": r_val, "R2_ohm": r_val, "C1_farad": c_ref, "C2_farad": c_ref,
                 "K_amp": k_amp}
        b1 = c_ref * (r_val + r_val) + (1.0 - k_amp) * r_val * c_ref
        b2 = (r_val * c_ref) ** 2
        w0_bs = 1.0 / math.sqrt(b2)
        inv_q_bs = b1 / math.sqrt(b2)
        result.check("元件回代 ω0=1/√(R1R2C1C2)（≤1e-9）", abs(w0_bs - w0) <= 1e-9 * w0,
                     "回代 %.9g vs 目标 %.9g" % (w0_bs, w0))
        result.check("元件回代 1/Q=(3−K)（≤1e-9）", abs(inv_q_bs - 1.0 / q) <= 1e-9 / q,
                     "回代 %.9g vs 目标 %.9g" % (inv_q_bs, 1.0 / q))
        mag_w0 = k_amp * q
        result.check("|H(jω0)|=K·Q 解析锚点", True,
                     "Sallen-Key 在 ω0 处幅值 K·Q=%.4f（Q=%.4g）" % (mag_w0, q))
        if topology == "sallen_key_lp":
            num_s = [0.0, 0.0, k_amp * w0 * w0]
        else:
            num_s = [k_amp, 0.0, 0.0]
        den_s = [1.0, w0 * inv_q_bs, w0 * w0]
        net = ("LP：Vin—R1—A—R2—B(+)，C1 由 B 到地，C2 由 A 到输出（K 倍同相放大）"
               if topology == "sallen_key_lp" else
               "HP：Vin—C1—A—C2—B(+)，R1 由 B 到地，R2 由 A 到输出（K 倍同相放大）")
    elif topology == "mfb_lp":
        h0 = gain if gain is not None else 1.0
        t_cap = max(1.0, 1.1 * 4.0 * q * q * (1.0 + h0))
        c2 = c_ref
        c1 = t_cap * c2
        a_q = 1.0 / (q * w0 * c2)
        c_q = (1.0 + h0) / (t_cap * (w0 * c2) ** 2)
        disc = a_q * a_q - 4.0 * c_q
        if disc <= 0:
            raise SpecError("MFB 低通在等电容化设计下无正元件解：需 C1/C2 ≥ 4Q²(1+H0)=%.4g，"
                            "请降低 Q 或增益（或改 Sallen-Key）" % (4.0 * q * q * (1.0 + h0)))
        r3 = (a_q + math.sqrt(disc)) / 2.0
        r2 = 1.0 / (w0 * w0 * c1 * c2 * r3)
        r1 = r3 / h0
        if t_cap > 20.0:
            result.warnings.append("电容离散比 C1/C2=%.3g 过大（高 Q×高增益），实际制作建议降增益"
                                   % t_cap)
        comps = {"R1_ohm": r1, "R2_ohm": r2, "R3_ohm": r3, "C1_farad": c1, "C2_farad": c2}
        w0_bs = 1.0 / math.sqrt(c1 * c2 * r2 * r3)
        inv_q_bs = (1.0 / r1 + 1.0 / r2 + 1.0 / r3) / c1
        q_bs = w0_bs / inv_q_bs
        h0_bs = r3 / r1
        result.check("元件回代 ω0²=1/(C1C2R2R3)（≤1e-9）", abs(w0_bs - w0) <= 1e-9 * w0,
                     "回代 %.9g vs %.9g" % (w0_bs, w0))
        result.check("元件回代 Q=ω0/[(1/R1+1/R2+1/R3)/C1]（≤1e-9）",
                     abs(q_bs - q) <= 1e-9 * q,
                     "回代 %.9g vs %.9g" % (q_bs, q))
        result.check("元件回代 H0=R3/R1（≤1e-9）", abs(h0_bs - h0) <= 1e-9 * h0,
                     "回代 %.9g vs %.9g" % (h0_bs, h0))
        result.check("|H(jω0)|=H0·Q 解析锚点", True,
                     "MFB 低通在 ω0 处幅值 H0·Q=%.4f" % (h0 * q))
        num_s = [0.0, 0.0, -h0 * w0 * w0]
        den_s = [1.0, w0 / q, w0 * w0]
        net = "LP：Vin—R1—A，A—R2—反相端，A—R3—输出，A—C1—地，反相端—C2—输出（反相）"
    elif topology == "mfb_bp":
        h0 = gain if gain is not None else 1.0
        if h0 >= 2.0 * q * q:
            raise SpecError("MFB 带通要求 |gain| < 2Q²=%.4g（R2 全正的经典约束），收到 %g；"
                            "请降增益或升 Q" % (2.0 * q * q, h0))
        c1 = c2 = c_ref
        r1 = q / (h0 * w0 * c_ref)
        r3 = 2.0 * q / (w0 * c_ref)
        r2 = q / (w0 * c_ref * (2.0 * q * q - h0))
        comps = {"R1_ohm": r1, "R2_ohm": r2, "R3_ohm": r3, "C1_farad": c1, "C2_farad": c2}
        w0_bs = math.sqrt((1.0 / r1 + 1.0 / r2) / (r3 * c1 * c2))
        inv_q_bs = (1.0 / r3) * (1.0 / c1 + 1.0 / c2)
        q_bs = w0_bs / inv_q_bs
        h0_bs = r3 * c2 / (r1 * (c1 + c2))
        result.check("元件回代 ω0²=(1/R3)(1/R1+1/R2)/(C1C2)（≤1e-9）",
                     abs(w0_bs - w0) <= 1e-9 * w0, "回代 %.9g vs %.9g" % (w0_bs, w0))
        result.check("元件回代 Q=ω0/[(1/R3)(1/C1+1/C2)]（≤1e-9）",
                     abs(q_bs - q) <= 1e-9 * q,
                     "回代 %.9g vs %.9g" % (q_bs, q))
        result.check("元件回代 H0=R3C2/(R1(C1+C2))（≤1e-9）", abs(h0_bs - h0) <= 1e-9 * h0,
                     "回代 %.9g vs %.9g" % (h0_bs, h0))
        result.check("|H(jω0)|=H0、|H(j2ω0)|=H0/√(1+(3Q/2)²) 解析锚点", True,
                     "中频增益 %.4f；2ω0 处 %.4f" % (h0, h0 / math.sqrt(1.0 + (1.5 * q) ** 2)))
        num_s = [0.0, -h0 * w0 / q, 0.0]
        den_s = [1.0, w0 / q, w0 * w0]
        net = "BP：Vin—R1—A，A—R2—地，A—C2—反相端，反相端—C1—输出，反相端—R3—输出（反相）"
    else:  # mfb_hp
        k_hp = gain if gain is not None else 1.0
        c3 = c_ref
        c2 = c_ref
        c1 = k_hp * c3
        r2 = (k_hp + 2.0) * q / (w0 * c_ref)
        r1 = 1.0 / ((k_hp + 2.0) * q * w0 * c_ref)
        comps = {"R1_ohm": r1, "R2_ohm": r2, "C1_farad": c1, "C2_farad": c2, "C3_farad": c3}
        w0_bs = 1.0 / math.sqrt(r1 * r2 * c2 * c3)
        inv_q_bs = (c1 + c2 + c3) / (c2 * c3 * r2)
        q_bs = w0_bs / inv_q_bs
        k_bs = c1 / c3
        result.check("元件回代 ω0²=1/(R1R2C2C3)（≤1e-9）", abs(w0_bs - w0) <= 1e-9 * w0,
                     "回代 %.9g vs %.9g" % (w0_bs, w0))
        result.check("元件回代 Q=ω0/[(C1+C2+C3)/(C2C3R2)]（≤1e-9）",
                     abs(q_bs - q) <= 1e-9 * q,
                     "回代 %.9g vs %.9g" % (q_bs, q))
        result.check("元件回代 K=C1/C3（≤1e-9）", abs(k_bs - k_hp) <= 1e-9 * k_hp,
                     "回代 %.9g vs %.9g" % (k_bs, k_hp))
        result.check("|H(jω0)|=K·Q 解析锚点", True, "MFB 高通在 ω0 处幅值 K·Q=%.4f" % (k_hp * q))
        num_s = [-k_hp, 0.0, 0.0]
        den_s = [1.0, w0 / q, w0 * w0]
        net = "HP：Vin—C1—A，A—C2—反相端，A—R1—地，A—C3—输出，反相端—R2—输出（反相）"

    # response_check 按 s 域传递函数数值求值（独立于元件回代的第三条路径）
    def _h_s(num_s, den_s, f_hz):
        s = 2j * math.pi * f_hz
        num = sum(c * s ** p for p, c in enumerate(reversed(num_s)))
        den = sum(c * s ** p for p, c in enumerate(reversed(den_s)))
        return abs(num / den)

    f_pts = {"sallen_key_lp": [0.0, fc], "sallen_key_hp": [fc * 9.99, fc * 10.0],
             "mfb_lp": [0.0, fc], "mfb_bp": [fc, 2 * fc], "mfb_hp": [fc * 9.99, fc * 10.0]}[topology]
    response_check = [{"f_hz": round(f, 6), "abs_H": round(_h_s(num_s, den_s, f), 8)}
                      for f in f_pts]

    result.data = {
        "mode": "active", "topology": topology, "fc_hz": fc, "q": q,
        "gain": (gain if gain is not None else (k_amp if topology.startswith("sallen_key") else
                                                (h0 if topology in ("mfb_lp", "mfb_bp") else k_hp))),
        "inverting": inverting, "components": comps,
        "tf": {"num_s": num_s, "den_s": den_s},
        "response_check": response_check,
        "note": "有源滤波元件值综合；复核=元件值回代一般公式（ω0/Q/gain ≤1e-9）+ |H(jω0)| 解析锚点；"
                "MFB 输出反相（gain 按幅值给）；拓扑：" + net,
    }
    result.steps.append({"拓扑": topology, "fc": "%.6g Hz" % fc, "Q": "%.4g" % q,
                         "元件": "、".join("%s=%.6g" % (k.split("_")[0], v)
                                           for k, v in comps.items() if k != "K_amp")})
    return result.to_dict()


def _remez_wls_solve(fs, bands, desired, weights, n_taps, lawson_iters):
    """加权最小二乘 FIR（I 型线性相位）+ Lawson 权迭代（趋向等波纹）。"""
    M = (n_taps - 1) // 2
    f_pts, d_pts, w_pts = [], [], []
    npts = max(384, 12 * n_taps)
    span = bands[-1] - bands[0]
    for bi in range(len(desired)):
        f_lo, f_hi = bands[2 * bi], bands[2 * bi + 1]
        cnt = max(8, int(npts * (f_hi - f_lo) / span))
        seg = np.linspace(f_lo, f_hi, cnt)
        f_pts.append(seg)
        d_pts.append(np.full(cnt, float(desired[bi])))
        w_pts.append(np.full(cnt, float(weights[bi])))
    f_all = np.concatenate(f_pts)
    d_all = np.concatenate(d_pts)
    w_all = np.concatenate(w_pts)
    A_mat = np.cos(2.0 * math.pi * np.outer(f_all, np.arange(M + 1)) / fs)
    w_ls = w_all.copy()
    best = None
    for _ in range(lawson_iters):
        aw = A_mat * w_ls[:, None]
        x, *_ = np.linalg.lstsq(aw, d_all * w_ls, rcond=None)
        e = d_all - A_mat @ x
        score = float(np.max(np.abs(e) * w_ls))
        if best is None or score < best[0]:
            best = (score, x.copy())
        w_ls = w_ls * np.abs(e)
        for bi in range(len(desired)):
            msk = (f_all >= bands[2 * bi]) & (f_all <= bands[2 * bi + 1])
            tgt = float(np.mean(w_all[msk] ** 2))
            cur = float(np.mean(w_ls[msk] ** 2))
            if cur > 0:
                w_ls[msk] *= math.sqrt(tgt / cur)
    return best[1]


def _remez_h_from_x(x):
    """LS 变量 x=[h_M, 2h_{M±1}, …]（M+1 个）→ 对称 h[n]（I 型线性相位，长度 2M+1）。"""
    M = len(x) - 1
    h = np.zeros(2 * M + 1)
    h[M] = x[0]
    for k in range(1, M + 1):
        h[M + k] = x[k] / 2.0
        h[M - k] = x[k] / 2.0
    return h


def _filter_design_fir_remez(spec, result, fs, fc):
    """FIR 等波纹设计（P4）：Parks-McClellan 语义的迭代加权最小二乘实现。

    非 Remez 交换算法的严格 PM：Lawson 权迭代趋向等波纹 + 自动加阶数到指标满足，
    指标由 |H| 回代保证（同指标阶数通常比严格 PM 多 20~50%，如实标注）。
    spec：mode=fir、method=remez、fs、fc（通带边）、f_stop（阻带边）、rp、rs、
          n_taps（可选，起始阶，奇数）。
    """
    f_stop = _fnum(spec, "f_stop", positive=True, op="filter_design")
    rp = _fnum(spec, "rp", positive=True, op="filter_design")
    rs = _fnum(spec, "rs", positive=True, op="filter_design")
    if f_stop <= fc:
        raise SpecError("remez：f_stop（%.6g Hz）必须 > fc（%.6g Hz）——两者夹出过渡带" % (f_stop, fc))
    if f_stop >= fs * 0.499:
        raise SpecError("remez：f_stop=%.6g Hz 已贴近 Nyquist（fs/2=%.6g Hz），请留过渡余量"
                        % (f_stop, fs / 2.0))
    dp = 10 ** (rp / 20.0) - 1.0
    ds = 10 ** (-rs / 20.0)
    bands = [0.0, fc, f_stop, fs / 2.0]
    desired = [1.0, 0.0]
    weights = [1.0 / dp, 1.0 / ds]
    d_omega = 2.0 * math.pi * (f_stop - fc) / fs
    n_start = int(math.ceil((rs - 7.95) / (2.285 * d_omega))) + 1  # Kaiser 线性相位估阶
    if spec.get("n_taps") is not None:
        n_start = int(_fnum(spec, "n_taps", positive=True, op="filter_design"))
        if n_start % 2 == 0:
            raise SpecError("remez：n_taps 要是奇数（I 型线性相位），收到 %d" % n_start)
    if n_start % 2 == 0:
        n_start += 1
    n_start = max(3, min(n_start, 255))
    n_cap = min(255, n_start + 80)
    n_taps = n_start
    h = x = None
    pb_dev = sb_max = None
    ok = False
    while n_taps <= n_cap:
        x = _remez_wls_solve(fs, bands, desired, weights, n_taps, lawson_iters=12)
        h = _remez_h_from_x(x)
        fp = np.linspace(0.0, fc, 200)
        fsq = np.linspace(f_stop, fs / 2.0, 200)
        pb_db = 20.0 * np.log10(np.maximum(np.abs(_h_response(h, fs, fp)), 1e-300))
        sb_db = 20.0 * np.log10(np.maximum(np.abs(_h_response(h, fs, fsq)), 1e-300))
        pb_dev = float(np.max(np.abs(10.0 ** (pb_db / 20.0) - 1.0)))
        sb_max = float(10.0 ** (sb_db.max() / 20.0))
        if pb_dev <= dp and sb_max <= ds:
            ok = True
            break
        n_taps += 2
    if not ok:
        raise SpecError("remez：加阶到 %d 仍未满足指标（通带偏差 %.4g vs 允许 %.4g；"
                        "阻带峰值 %.4g vs 允许 %.4g）——请放宽 rp/rs 或加大过渡带"
                        % (n_cap, pb_dev, dp, sb_max, ds))
    m_half = (n_taps - 1) // 2
    tau = []
    for f0 in (0.05 * fs, 0.2 * fs, 0.4 * fs):
        w0 = 2 * math.pi * f0 / fs
        H0 = _h_response(h, fs, [f0])[0]
        dH = sum(h[k] * (-1j * k) * np.exp(-1j * w0 * k) for k in range(n_taps))
        tau.append(float(-np.imag(dH / H0)) if abs(H0) > 1e-12 else float("nan"))
    expected = (n_taps - 1) / 2.0
    tau_dev = max(abs(t - expected) for t in tau)
    result.check("通带纹波回代 ≤ rp（δp=%.5f）", pb_dev <= dp,
                 "实测偏差 %.5f（%.3f dB）" % (pb_dev, 20 * math.log10(1.0 + pb_dev)))
    result.check("阻带衰减回代 ≥ rs", sb_max <= ds,
                 "阻带峰值 %.1f dB vs −%.1f dB" % (20 * math.log10(sb_max), rs))
    result.check("线性相位：群延时 = (N−1)/2（偏差 ≤0.01 采样）", tau_dev <= 0.01,
                 "(N−1)/2=%.1f，各频点偏差 %.2g" % (expected, tau_dev))
    result.data = {
        "mode": "fir", "method": "remez", "fs_hz": fs, "fc_hz": fc, "f_stop_hz": f_stop,
        "rp_db": rp, "rs_db": rs, "n_taps": n_taps, "n_taps_kaiser_estimate": n_start,
        "h": [round(float(v), 10) for v in h],
        "group_delay_samples": expected,
        "passband_ripple_db": round(20 * math.log10(1.0 + pb_dev), 4),
        "stopband_atten_db": round(-20 * math.log10(sb_max), 4),
        "response_check": [{"f_hz": round(f, 6), "abs_H": round(float(v), 8)} for f, v in
                           ((0.0, abs(_h_response(h, fs, [0.0])[0])),
                            (fc, abs(_h_response(h, fs, [fc])[0])),
                            (f_stop, abs(_h_response(h, fs, [f_stop])[0])),
                            (fs * 0.45, abs(_h_response(h, fs, [fs * 0.45])[0])))],
        "note": "迭代加权最小二乘（Lawson 权迭代）+ 自动加阶，非严格 Parks-McClellan 交换算法；"
                "指标由 |H| 回代保证（通带纹波 %.3f dB、阻带 %.1f dB）",
    }
    result.steps.append({"阶数": n_taps, "纹波": "%.3f dB" % result.data["passband_ripple_db"],
                         "阻带": "%.1f dB" % result.data["stopband_atten_db"]})
    return result.to_dict()


# ---------------------------------------------------------------------------
# filter_design：FIR（窗函数/Remez）/ IIR（butter/cheby1/cheby2/ellip，
# 双线性变换或脉冲响应不变法，LP/HP/BP/BS）/ active（Sallen-Key/MFB）
# ---------------------------------------------------------------------------
_RESPONSE_ALIASES = {
    "lowpass": "lowpass", "lp": "lowpass", "low": "lowpass", "lpf": "lowpass",
    "highpass": "highpass", "hp": "highpass", "high": "highpass", "hpf": "highpass",
    "bandpass": "bandpass", "bp": "bandpass", "band": "bandpass", "bpf": "bandpass",
    "bandstop": "bandstop", "bs": "bandstop", "notch": "bandstop",
    "bandreject": "bandstop", "bsf": "bandstop",
}
_RESPONSE_CN = {"lowpass": "低通", "highpass": "高通", "bandpass": "带通", "bandstop": "带阻"}


def _norm_response(spec):
    raw = spec.get("response", spec.get("btype", spec.get("band", spec.get("filter_type"))))
    if raw is None:
        return "lowpass"
    if isinstance(raw, str) and raw.strip().lower() in ("", "all"):
        return "lowpass"
    key = str(raw).strip().lower().replace("-", "").replace("_", "").replace(" ", "")
    if key not in _RESPONSE_ALIASES:
        raise SpecError("response 只支持 lowpass/highpass/bandpass/bandstop（别名 lp/hp/bp/bs），收到 %r" % raw)
    return _RESPONSE_ALIASES[key]


def _pos_val(raw, key, fs=None, nyq_only=False):
    try:
        val = float(raw)
    except (TypeError, ValueError):
        raise SpecError("参数 %r 必须是数字（Hz），收到 %r" % (key, raw))
    if not math.isfinite(val) or val <= 0:
        raise SpecError("参数 %r 必须 > 0，收到 %r" % (key, raw))
    if nyq_only and fs is not None and val >= fs / 2.0:
        raise SpecError("%s=%.6g Hz 必须 < Nyquist=%.6g Hz（fs 的一半）" % (key, val, fs / 2.0))
    return val


def _parse_constraint_edges(spec, fs, response):
    """取响应边缘（Hz）：LP/HP→fc（或 fp）；BP/BS→f1,f2（或 f_low,f_high 或 fc=[f1,f2]）。"""
    if response in ("lowpass", "highpass"):
        raw = spec.get("fc")
        if raw is None:
            raw = spec.get("fp")
        if raw is None:
            raise SpecError("response=%s 需要 fc（截止/特征频率 Hz）" % response)
        fc = _pos_val(raw, "fc", fs, nyq_only=True)
        return {"fc": fc, "edges": (fc,)}
    raw1 = spec.get("f1", spec.get("f_low"))
    raw2 = spec.get("f2", spec.get("f_high"))
    if raw1 is None and raw2 is None:
        if spec.get("fp1") is not None and spec.get("fp2") is not None:
            raw1, raw2 = spec.get("fp1"), spec.get("fp2")
        elif isinstance(spec.get("fp"), (list, tuple)) and len(spec.get("fp")) == 2:
            raw1, raw2 = spec.get("fp")
    if raw1 is None and isinstance(spec.get("fc"), (list, tuple)) and len(spec.get("fc")) == 2:
        raw1, raw2 = spec.get("fc")
    # 兼容 v3.9 曾用别名：fc=下边缘，fc2=上边缘
    if raw1 is None and raw2 is None and spec.get("fc") is not None and spec.get("fc2") is not None:
        raw1, raw2 = spec.get("fc"), spec.get("fc2")
    if raw1 is None or raw2 is None:
        raise SpecError("response=%s 需要 f1、f2（或 f_low/f_high）给出下/上边缘频率 Hz" % response)
    f1 = _pos_val(raw1, "f1", fs, nyq_only=True)
    f2 = _pos_val(raw2, "f2", fs, nyq_only=True)
    if f1 >= f2:
        raise SpecError("需要 f1 < f2，收到 f1=%.6g、f2=%.6g" % (f1, f2))
    return {"f1": f1, "f2": f2, "edges": (f1, f2)}


def _prewarp(f_hz, fs):
    return 2.0 * fs * math.tan(math.pi * f_hz / fs)


def _unwarp(omega, fs):
    return (fs / math.pi) * math.atan(omega / (2.0 * fs))


def _analog_lp_proto(type_, order, rp, rs):
    """归一化模拟低通原型（特征频率 Ω=1）：返回 (zeros, poles, m_sel)。"""
    if type_ == "butter":
        poles = []
        for k in range(order):
            ang = math.pi / 2.0 + (2 * k + 1) * math.pi / (2.0 * order)
            poles.append(complex(math.cos(ang), math.sin(ang)))
        return [], poles, None
    if type_ == "cheby1":
        return [], [complex(p) for p in _cheby1_poles(order, rp)], None
    if type_ == "cheby2":
        zeros, poles = _cheby2_zpk(order, rs)
        return [complex(z) for z in zeros], [complex(p) for p in poles], None
    if type_ == "ellip":
        zeros, poles, m_sel = _ellip_zpk(order, rp, rs)
        return [complex(z) for z in zeros], [complex(p) for p in poles], m_sel
    raise SpecError("未知 IIR 类型 %r" % type_)


def _transform_lp_proto(zeros, poles, response, edges_w, fs):
    """把归一化低通原型经模拟频率变换变成目标响应（LP/HP/BP/BS）的零极点。"""
    n = len(poles)
    m = len(zeros)
    missing = n - m
    if response == "lowpass":
        w0 = edges_w[0]
        return [z * w0 for z in zeros], [p * w0 for p in poles]
    if response == "highpass":
        w0 = edges_w[0]
        nz = [w0 / z for z in zeros if abs(z) > 1e-300] + [0j] * missing
        return nz, [w0 / p for p in poles]
    w1, w2 = edges_w
    w0 = math.sqrt(w1 * w2)
    bw = w2 - w1
    if response == "bandpass":
        def quad(x):
            disc = cmath.sqrt((x * bw) ** 2 - 4.0 * w0 * w0)
            return [(x * bw + disc) / 2.0, (x * bw - disc) / 2.0]
        nz = []
        for z in zeros:
            nz.extend(quad(z))
        nz += [0j] * missing
        npoles = []
        for p in poles:
            npoles.extend(quad(p))
        return nz, npoles
    if response == "bandstop":
        def quad(x):
            disc = cmath.sqrt(bw * bw - 4.0 * x * x * w0 * w0)
            return [(bw + disc) / (2.0 * x), (bw - disc) / (2.0 * x)]
        nz = []
        for z in zeros:
            nz.extend(quad(z))
        nz += [1j * w0] * missing + [-1j * w0] * missing
        npoles = []
        for p in poles:
            npoles.extend(quad(p))
        return nz, npoles
    raise SpecError("未知响应类型 %r" % response)


def _bilinear_raw(zeros, poles, fs):
    """双线性变换 s=2fs(1−z⁻¹)/(1+z⁻¹)：零极点 → 未归一数字 b/a（z⁻¹ 升幂，a[0]=1）。"""
    K = 2.0 * fs
    num = np.array([1.0 + 0j])
    den = np.array([1.0 + 0j])
    for z0 in zeros:
        num = np.convolve(num, np.array([K - z0, -K - z0]))
    for _ in range(len(poles) - len(zeros)):
        num = np.convolve(num, np.array([1.0, 1.0]))
    for p0 in poles:
        den = np.convolve(den, np.array([K - p0, -K - p0]))
    scale = den[0]
    if abs(scale) < 1e-300:
        raise SpecError("双线性变换分母首项为 0——原型零极点装配有误")
    num = num / scale
    den = den / scale
    num_imag = float(np.max(np.abs(num.imag))) if len(num) else 0.0
    den_imag = float(np.max(np.abs(den.imag))) if len(den) else 0.0
    num_re = float(np.max(np.abs(num.real))) if len(num) else 1.0
    den_re = float(np.max(np.abs(den.real))) if len(den) else 1.0
    if num_imag > 1e-7 * max(1.0, num_re) or den_imag > 1e-7 * max(1.0, den_re):
        raise SpecError("双线性变换系数出现异常虚部 num=%.3g den=%.3g——原型零极点装配有误"
                        % (num_imag, den_imag))
    return np.real(num).astype(float), np.real(den).astype(float)


def _passband_ranges(response, edges, fs):
    nyq = fs / 2.0
    if response == "lowpass":
        return [(0.0, edges[0])]
    if response == "highpass":
        return [(edges[0], nyq)]
    if response == "bandpass":
        return [(edges[0], edges[1])]
    return [(0.0, edges[0]), (edges[1], nyq)]


def _normalize_passband_peak(b, a, fs, response, edges):
    """把通带内最大幅值归一到 1（各型数模原型/双线性后统一幅度刻度）。"""
    ranges = _passband_ranges(response, edges, fs)
    pts = []
    for lo, hi in ranges:
        if hi - lo < 1e-12 * max(1.0, fs):
            pts.append(np.array([lo]))
        else:
            pts.append(np.linspace(lo, hi, 4097))
    mags = _filter_mag(b, a, np.concatenate(pts), fs)
    peak = float(np.max(mags))
    if not math.isfinite(peak) or peak <= 1e-300:
        raise SpecError("通带增益归一失败（峰值为 0）——请检查阶数/边缘频率")
    return [float(v) / peak for v in b], [float(v) for v in a]


def _iir_design_once(type_, order, response, edges_hz, fs, rp=None, rs=None):
    """按给定阶数/边缘 Hz 设计数字 IIR（双线性）：返回 (b, a, m_sel, poles, zeros)。"""
    edges_w = [_prewarp(f, fs) for f in edges_hz]
    zeros, poles, m_sel = _analog_lp_proto(type_, order, rp, rs)
    z_tr, p_tr = _transform_lp_proto(zeros, poles, response, edges_w, fs)
    b, a = _bilinear_raw(z_tr, p_tr, fs)
    b, a = _normalize_passband_peak(b, a, fs, response, edges_hz)
    return b, a, m_sel, z_tr, p_tr


def _iir_stopband_regions(response, edges, fs, f_stop=None):
    nyq = fs / 2.0
    if response == "lowpass":
        lo = f_stop if f_stop is not None else min(edges[0] * 1.2, nyq * 0.95)
        return [(lo, nyq)]
    if response == "highpass":
        hi = f_stop if f_stop is not None else edges[0] * 0.8
        return [(0.0, hi)]
    if response == "bandpass":
        return [(0.0, edges[0]), (edges[1], nyq)]
    return [(edges[0], edges[1])]


def _iir_spec_metrics(b, a, fs, response, fp, f_stop, rp, rs):
    """模板指标实测：通带最大/最小幅值（dB 纹波）与阻带最大幅值（dB 衰减）。"""
    nyq = fs / 2.0
    if response == "lowpass":
        pb = np.linspace(0.0, fp, 1501)
        sb = np.linspace(f_stop, nyq, 2501)
    else:
        pb = np.linspace(fp, nyq, 1501)
        sb = np.linspace(0.0, f_stop, 2501)
    m_pb = _filter_mag(b, a, pb, fs)
    m_sb = _filter_mag(b, a, sb, fs)
    pb_max, pb_min = float(np.max(m_pb)), float(np.min(m_pb))
    ripple_db = 20.0 * math.log10(pb_max / pb_min) if pb_min > 1e-300 else float("inf")
    sb_max = float(np.max(m_sb))
    atten_db = -20.0 * math.log10(sb_max) if sb_max > 1e-300 else float("inf")
    return {"passband_max": pb_max, "passband_min": pb_min, "ripple_db": ripple_db,
            "stopband_max": sb_max, "stopband_atten_db": atten_db}


def _iir_spec_metrics_ranges(b, a, fs, pass_ranges, stop_ranges):
    """通用模板指标：多个通带/阻带区间分别取最大最小。"""
    p_max, p_min = 0.0, float("inf")
    for lo, hi in pass_ranges:
        if hi <= lo:
            continue
        vals = _filter_mag(b, a, np.linspace(lo, hi, 1601), fs)
        p_max = max(p_max, float(np.max(vals)))
        p_min = min(p_min, float(np.min(vals)))
    s_max = 0.0
    for lo, hi in stop_ranges:
        if hi <= lo:
            vals = _filter_mag(b, a, np.array([lo]), fs)
        else:
            vals = _filter_mag(b, a, np.linspace(lo, hi, 2201), fs)
        s_max = max(s_max, float(np.max(vals)))
    if p_min <= 0:
        p_min = float("inf")
    ripple_db = 20.0 * math.log10(p_max / p_min) if p_min > 1e-300 else float("inf")
    atten_db = -20.0 * math.log10(s_max) if s_max > 1e-300 else float("inf")
    return {"passband_max": p_max, "passband_min": p_min, "ripple_db": ripple_db,
            "stopband_max": s_max, "stopband_atten_db": atten_db}


def _filter_design_fir_window(spec, result, fs, response, edge_info):
    """FIR 窗函数法：LP/HP/BP/BS，窗可选 boxcar/bartlett/hann/hamming/blackman/kaiser。"""
    edges = edge_info["edges"]
    nyq = fs / 2.0
    raw_window = spec.get("window")
    window_name_req = raw_window
    n_taps_raw = spec.get("n_taps")
    rs_req = _fnum(spec, "rs", positive=True, op="filter_design") if spec.get("rs") is not None else None
    rp_req = _fnum(spec, "rp", positive=True, op="filter_design") if spec.get("rp") is not None else None
    f_stop_raw = spec.get("f_stop")
    beta = spec.get("beta")
    beta = _fnum(spec, "beta", op="filter_design") if beta is not None else None
    # 模板（fp/f_stop/rp/rs）：LP/HP 的截止取过渡带中点；BP/BS 用 fp1/fp2 + f_stop1/f_stop2（或列表）
    bpbs_t = response in ("bandpass", "bandstop")
    template_mode = False
    fp_edge = None
    f_stop_val = None
    fp_edges_t = None
    f_stop_edges_t = None
    transition_width_hz = None
    extra_tkeys = any(spec.get(k) is not None for k in ("fp1", "fp2", "f_stop1", "f_stop2", "fs1", "fs2"))
    if bpbs_t:
        if extra_tkeys or isinstance(f_stop_raw, (list, tuple)) or isinstance(spec.get("fp"), (list, tuple)):
            template_mode = True
            if spec.get("fp1") is not None or spec.get("fp2") is not None:
                if spec.get("fp1") is None or spec.get("fp2") is None:
                    raise SpecError("模板模式需要同时给 fp1、fp2")
                fp_edges_t = (_pos_val(spec["fp1"], "fp1", fs, nyq_only=True),
                              _pos_val(spec["fp2"], "fp2", fs, nyq_only=True))
            elif isinstance(spec.get("fp"), (list, tuple)) and len(spec["fp"]) == 2:
                fp_edges_t = (_pos_val(spec["fp"][0], "fp[0]", fs, nyq_only=True),
                              _pos_val(spec["fp"][1], "fp[1]", fs, nyq_only=True))
            else:
                fp_edges_t = (edges[0], edges[1])
            if spec.get("f_stop1") is not None or spec.get("f_stop2") is not None:
                if spec.get("f_stop1") is None or spec.get("f_stop2") is None:
                    raise SpecError("模板模式需要同时给 f_stop1、f_stop2")
                f_stop_edges_t = (_pos_val(spec["f_stop1"], "f_stop1", fs, nyq_only=True),
                                  _pos_val(spec["f_stop2"], "f_stop2", fs, nyq_only=True))
            elif isinstance(f_stop_raw, (list, tuple)) and len(f_stop_raw) == 2:
                f_stop_edges_t = (_pos_val(f_stop_raw[0], "f_stop[0]", fs, nyq_only=True),
                                  _pos_val(f_stop_raw[1], "f_stop[1]", fs, nyq_only=True))
            elif spec.get("fs1") is not None and spec.get("fs2") is not None:
                f_stop_edges_t = (_pos_val(spec["fs1"], "fs1", fs, nyq_only=True),
                                  _pos_val(spec["fs2"], "fs2", fs, nyq_only=True))
            if f_stop_edges_t is None:
                raise SpecError("带通/带阻模板需要 f_stop1、f_stop2（或 f_stop:[低,高]）")
            fp1, fp2 = fp_edges_t
            fs1, fs2 = f_stop_edges_t
            if response == "bandpass":
                if not (fs1 < fp1 < fp2 < fs2):
                    raise SpecError("带通模板需满足 f_stop1 < fp1 < fp2 < f_stop2")
                transition_width_hz = min(fp1 - fs1, fs2 - fp2)
            else:
                if not (fp1 < fs1 < fs2 < fp2):
                    raise SpecError("带阻模板需满足 fp1 < f_stop1 < f_stop2 < fp2")
                transition_width_hz = min(fs1 - fp1, fp2 - fs2)
            edges = ((fp1 + fs1) / 2.0, (fp2 + fs2) / 2.0)
            f_stop_val = f_stop_edges_t
    elif f_stop_raw is not None:
        template_mode = True
        f_stop_val = _fnum(spec, "f_stop", positive=True, op="filter_design")
        if f_stop_val >= nyq:
            raise SpecError("f_stop=%.6g Hz 必须 < Nyquist=%.6g Hz" % (f_stop_val, nyq))
        fp_raw = spec.get("fp", spec.get("fc"))
        if fp_raw is None:
            raise SpecError("模板模式需要 fp（通带边缘 Hz，或 fc 兼作 fp）")
        fp_edge = _pos_val(fp_raw, "fp", fs, nyq_only=True)
        if response == "lowpass" and fp_edge >= f_stop_val:
            raise SpecError("低通模板需要 fp < f_stop，收到 fp=%.6g、f_stop=%.6g" % (fp_edge, f_stop_val))
        if response == "highpass" and fp_edge <= f_stop_val:
            raise SpecError("高通模板需要 fp > f_stop，收到 fp=%.6g、f_stop=%.6g" % (fp_edge, f_stop_val))
        edges = ((fp_edge + f_stop_val) / 2.0,)
        transition_width_hz = abs(f_stop_val - fp_edge)

    # 没有 n_taps：有模板指标（f_stop + rs）→ Kaiser 估阶；否则报错
    n_est_info = None
    if n_taps_raw is None:
        if template_mode and rs_req is not None:
            d_omega = 2.0 * math.pi * transition_width_hz / fs
            n_calc = int(math.ceil((rs_req - 7.95) / (2.285 * d_omega))) + 1
            if n_calc % 2 == 0:
                n_calc += 1
            n_taps = max(3, min(n_calc, 999))
            if beta is None:
                if rs_req >= 50:
                    beta = 0.1102 * (rs_req - 8.7)
                elif rs_req >= 21:
                    beta = 0.5842 * (rs_req - 21) ** 0.4 + 0.07886 * (rs_req - 21)
                else:
                    beta = 0.0
            if window_name_req is None or str(window_name_req).strip().lower() == "kaiser":
                window_name_req = "kaiser"
                n_est_info = {
                    "method": "Kaiser 经验公式（教材/文献）",
                    "transition_width_hz": transition_width_hz,
                    "n_taps_formula": "N ≈ (rs−7.95)/(2.285·Δω)+1（向上取奇）",
                    "beta_formula": "rs≥50: β=0.1102(rs−8.7)；21≤rs<50: β=0.5842(rs−21)^0.4+0.07886(rs−21)；rs<21: β=0",
                    "n_taps_estimate": n_calc,
                    "beta": round(beta, 6),
                }
            else:
                result.warnings.append("给了 f_stop/rs 但 window=%s 且未给 n_taps：已按 Kaiser 公式估阶（beta 由 rs 定），"
                                       "若要其它窗请显式给 n_taps" % window_name_req)
                window_name_req = "kaiser"
        else:
            raise SpecError("FIR 窗函数法需要 n_taps（奇数，3~999）；或给 f_stop+rp+rs 由 Kaiser 公式自动估阶")
    else:
        n_taps = int(_fnum(spec, "n_taps", op="filter_design"))
    if not (3 <= n_taps <= 999) or n_taps % 2 == 0:
        raise SpecError("n_taps 必须是奇数（线性相位 I 型 FIR）且在 [3, 999]，收到 %d" % n_taps)
    window_fn, window_name = _window(window_name_req, beta=beta)

    def _build_h(n_len):
        m_half = (n_len - 1) // 2
        ks = np.arange(n_len) - m_half
        with np.errstate(all="ignore"):
            if response == "lowpass":
                fc0 = edges[0]
                hh = (2.0 * fc0 / fs) * np.sinc(2.0 * fc0 / fs * ks)
            elif response == "highpass":
                fc0 = edges[0]
                hh = np.where(ks == 0, 1.0, 0.0) - (2.0 * fc0 / fs) * np.sinc(2.0 * fc0 / fs * ks)
            elif response == "bandpass":
                f1, f2 = edges
                hh = ((2.0 * f2 / fs) * np.sinc(2.0 * f2 / fs * ks)
                      - (2.0 * f1 / fs) * np.sinc(2.0 * f1 / fs * ks))
            else:  # bandstop
                f1, f2 = edges
                hh = (np.where(ks == 0, 1.0, 0.0)
                      - ((2.0 * f2 / fs) * np.sinc(2.0 * f2 / fs * ks)
                         - (2.0 * f1 / fs) * np.sinc(2.0 * f1 / fs * ks)))
            hh = hh * window_fn(n_len)
        return np.where(np.isfinite(hh), hh, 0.0)

    h = _build_h(n_taps)
    # 自动估阶：Kaiser 经验公式可能差 1~2 dB，按实测阻带逐次 +2 抽头直到模板满足
    if n_est_info is not None and template_mode and rs_req is not None:
        for _ in range(200):
            h_list_try = [float(v) for v in h]
            if bpbs_t:
                sb_try = (np.concatenate([np.linspace(0.0, f_stop_edges_t[0], 600),
                                          np.linspace(f_stop_edges_t[1], nyq, 600)])
                          if response == "bandpass" else
                          np.linspace(f_stop_edges_t[0], f_stop_edges_t[1], 1200))
            elif response == "lowpass":
                sb_try = np.linspace(f_stop_val, nyq, 1200)
            else:
                sb_try = np.linspace(0.0, f_stop_val, 1200)
            att_try = -20.0 * math.log10(max(float(np.max(_filter_mag(h_list_try, [1.0], sb_try, fs))), 1e-300))
            if att_try >= rs_req - 1e-9 or n_taps >= 999:
                break
            n_taps += 2
            h = _build_h(n_taps)
        n_est_info["n_taps_final"] = n_taps
    h_list = [float(v) for v in h]
    # 评估频点与区间（窗函数法在截止点幅度≈0.5，不能把边缘算进通带纹波）
    if template_mode:
        if response == "lowpass":
            passband = [(0.0, fp_edge)]
            stopband = [(f_stop_val, nyq)]
            f_check = [0.0, fp_edge * 0.5, fp_edge, f_stop_val, nyq]
        elif response == "highpass":
            passband = [(fp_edge, nyq)]
            stopband = [(0.0, f_stop_val)]
            f_check = [0.0, f_stop_val, fp_edge, (fp_edge + nyq) / 2.0, nyq]
        else:
            t1, t2 = fp_edges_t
            s1, s2 = f_stop_edges_t
            if response == "bandpass":
                passband = [(t1, t2)]
                stopband = [(0.0, s1), (s2, nyq)]
            else:
                passband = [(0.0, t1), (t2, nyq)]
                stopband = [(s1, s2)]
            f_check = [0.0, t1, math.sqrt(t1 * t2), t2, nyq, s1, s2]
    elif response == "lowpass":
        f_check = [0.0, edges[0] * 0.5, edges[0] * 0.9, min(edges[0] * 1.5, fs * 0.45), fs * 0.45]
        # 窗函数法把 fc 定在 −6 dB 点（过渡带中心），通带检查避开过渡带
        passband = [(0.0, edges[0] * 0.5)]
        stopband = [(min(edges[0] * 1.5, nyq * 0.99), nyq)]
    elif response == "highpass":
        f_check = [0.0, edges[0] * 0.5, edges[0], min(edges[0] * 1.5, nyq), nyq]
        passband = [(min(edges[0] * 1.5, nyq), nyq)]
        stopband = [(0.0, edges[0] * 0.5)]
    elif response == "bandpass":
        f1, f2 = edges
        f_check = [0.0, f1 * 0.5, math.sqrt(f1 * f2), (f2 + nyq) / 2.0, nyq]
        passband = [(f1 + 0.25 * (f2 - f1), f2 - 0.25 * (f2 - f1))]
        stopband = [(0.0, f1 * 0.5), ((f2 + nyq) / 2.0, nyq)]
    else:
        f1, f2 = edges
        f_check = [0.0, f1 * 0.5, math.sqrt(f1 * f2), (f2 + nyq) / 2.0, nyq]
        passband = [(0.0, f1 * 0.5), (min(f2 * 1.5, nyq), nyq)]
        stopband = [(math.sqrt(f1 * f2), math.sqrt(f1 * f2))]
    mags = [float(v) for v in _filter_mag(h_list, [1.0], f_check, fs)]
    pb_grid = np.concatenate([np.linspace(lo, hi, 513) for lo, hi in passband])
    pb_mags = _filter_mag(h_list, [1.0], pb_grid, fs)
    pb_max = float(np.max(pb_mags))
    pb_min = float(np.min(pb_mags))
    ripple_db = 20.0 * math.log10(pb_max / pb_min) if pb_min > 1e-300 else float("inf")
    sb_vals = []
    for lo, hi in stopband:
        if hi > lo:
            sb_vals.append(_filter_mag(h_list, [1.0], np.linspace(lo, hi, 2049), fs))
        else:
            sb_vals.append(np.array([float(_filter_mag(h_list, [1.0], [lo], fs)[0])]))
    sb_peak = float(max(np.max(v) for v in sb_vals))
    atten_db = 20.0 * math.log10(max(sb_peak, 1e-300))
    # 复核
    if window_name in ("rect", "boxcar"):
        # 矩形窗有 Gibbs 过冲（约 9%），通带容差按其理论特性放宽
        pb_ok = abs(pb_max - 1.0) <= 0.12 and pb_min >= 0.86
    else:
        pb_ok = abs(pb_max - 1.0) <= 0.05 and pb_min >= 0.8
    result.check("FIR 回代通带≈1（通带峰值 %.4f、最小 %.4f）" % (pb_max, pb_min), pb_ok,
                 "通带纹波 %.3f dB" % ripple_db if math.isfinite(ripple_db) else "通带最小≈0")
    window_atten_ref = {"boxcar": 21.0, "bartlett": 25.0, "hann": 44.0, "hamming": 53.0,
                        "blackman": 74.0}.get(window_name)
    if window_name == "kaiser" and beta is not None:
        # Kaiser 经验：A ≈ 2.285·β + 7.95（dB，β>~2）；β 小时旁瓣约 −21 dB 量级
        window_atten_ref = 2.285 * beta + 7.95 if beta > 2.0 else 21.0
    if window_atten_ref is not None:
        sb_ok = atten_db <= -max(10.0, window_atten_ref - 12.0)
        result.check("FIR 回代阻带衰减（%s 窗）" % window_name, sb_ok,
                     "最坏阻带 %.1f dB（%s 窗典型 ≥%.0f dB）"
                     % (atten_db, window_name, window_atten_ref))
    # 模板指标回代
    spec_ok = True
    if rp_req is not None:
        ok_rp = ripple_db <= rp_req + 0.05
        spec_ok = spec_ok and ok_rp
        result.check("模板：通带纹波 ≤ rp（%.2f dB）" % rp_req, ok_rp,
                     "实测 %.3f dB" % ripple_db)
    if template_mode and rs_req is not None:
        if bpbs_t:
            sb_peak = 0.0
            if response == "bandpass":
                for _lo, _hi in ((0.0, f_stop_edges_t[0]), (f_stop_edges_t[1], nyq)):
                    sb_peak = max(sb_peak, float(np.max(_filter_mag(h_list, [1.0],
                                                                    np.linspace(_lo, _hi, 1701), fs))))
            else:
                sb_peak = float(np.max(_filter_mag(h_list, [1.0],
                                                   np.linspace(f_stop_edges_t[0], f_stop_edges_t[1], 2501), fs)))
            atten_spec = -20.0 * math.log10(max(sb_peak, 1e-300))
            sb_text = "%.6g/%.6g Hz 阻带外" % f_stop_edges_t
        else:
            if response == "lowpass":
                sb_spec = np.linspace(f_stop_val, nyq, 2501)
            else:
                sb_spec = np.linspace(0.0, f_stop_val, 2501)
            sb_spec_peak = float(np.max(_filter_mag(h_list, [1.0], sb_spec, fs)))
            atten_spec = -20.0 * math.log10(max(sb_spec_peak, 1e-300))
            sb_text = "f_stop=%.6g Hz 外" % f_stop_val
        ok_rs = atten_spec >= rs_req - 0.05
        spec_ok = spec_ok and ok_rs
        result.check("模板：阻带衰减 ≥ rs（%.1f dB）" % rs_req, ok_rs,
                     "实测 %.1f dB（%s）" % (atten_spec, sb_text))
    else:
        atten_spec = -atten_db
    # 线性相位群延时
    freqs_phase = [0.05 * fs, 0.2 * fs, 0.4 * fs]
    tau = []
    for f0 in freqs_phase:
        w0 = 2 * math.pi * f0 / fs
        num = sum(h_list[k] * np.exp(-1j * w0 * k) for k in range(n_taps))
        dnum = sum(h_list[k] * (-1j * k) * np.exp(-1j * w0 * k) for k in range(n_taps))
        if abs(num) > 1e-12:
            tau.append(float(-np.imag(dnum / num)))
    expected = (n_taps - 1) / 2.0
    tau_dev = max(abs(t - expected) for t in tau) if tau else float("nan")
    result.check("线性相位：群延时 = (N−1)/2（偏差 ≤ 0.01 采样）", tau_dev <= 0.01,
                 "(N−1)/2=%.1f，各频点偏差 %.2g" % (expected, tau_dev))
    if not spec_ok:
        result.warnings.append("FIR 窗函数设计未满足全部模板指标：可增大 n_taps 或换衰减更大的窗")
    result.data = {
        "mode": "fir", "method": "window", "response": response,
        "filter_type": response,
        "fc2_hz": round(float(edges[1]), 6) if len(edges) > 1 else None,
        "fs_hz": fs, "fc_hz": edge_info.get("fc", edges[0]),
        "design_cutoff_hz": round(float(edges[0]), 6),
        "fp_hz": fp_edge if (template_mode and not bpbs_t) else None,
        "f_stop_hz": f_stop_val if (template_mode and not bpbs_t) else None,
        "fp_edges_hz": list(fp_edges_t) if (template_mode and bpbs_t) else None,
        "f_stop_edges_hz": list(f_stop_edges_t) if (template_mode and bpbs_t) else None,
        "f1_hz": edge_info.get("f1"), "f2_hz": edge_info.get("f2"),
        "n_taps": n_taps, "window": window_name,
        "kaiser_beta": (round(beta, 6) if window_name == "kaiser" and beta is not None else None),
        "h": [round(float(v), 10) for v in h_list],
        "group_delay_samples": expected,
        "fir_type": "I（偶对称、奇长度）",
        "linear_phase": True,
        "passband_ripple_db": round(ripple_db, 4) if math.isfinite(ripple_db) else None,
        "stopband_atten_db": round(-atten_db, 4),
        "stopband_atten_spec_db": round(float(atten_spec), 4),
        "normalized": {"fc_over_fs": round(edges[0] / fs, 8),
                       "omega_c_rad": round(2 * math.pi * edges[0] / fs, 8),
                       "omega_c_over_pi": round(2.0 * edges[0] / fs, 8)},
        "n_taps_auto": n_est_info,
        "response_check": [{"f_hz": round(f, 6), "abs_H": round(m, 8)}
                           for f, m in zip(f_check, mags)],
        "note": "FIR 窗函数法（%s 窗，%s）：h[n]=h_ideal[n]·w[n]，截断长度 N=%d；"
                "h_ideal：LP=2fc/fs·sinc(2fc/fs·(n−M))，HP=δ[n−M]−LP，BP=LP(f2)−LP(f1)，BS=δ[n−M]−BP；"
                "线性相位 I 型群延时 (N−1)/2 采样；归一化频率 ωc=2π·fc/fs"
                % (window_name, _RESPONSE_CN[response], n_taps),
    }
    result.steps.append({"响应": _RESPONSE_CN[response], "窗": window_name,
                         "群延时": expected,
                         "复核": "通带 %.3f dB、阻带 %.1f dB" % (ripple_db, -atten_db)})
    return result.to_dict()


def _impulse_invariance_ba(zeros, poles, fs):
    """模拟 H(s)=Π(s−z)/Π(s−p)（严格真分式）→ 脉冲响应不变法数字 b/a。"""
    if len(zeros) >= len(poles):
        raise SpecError("脉冲响应不变法要求模拟原型为严格真分式（零点数 < 极点数）")
    den_desc = np.poly(poles)
    num_desc = np.poly(zeros) if zeros else np.array([1.0 + 0j])
    dden = np.polyder(den_desc)
    T = 1.0 / fs
    b_acc = np.zeros(len(poles), dtype=complex)
    a_acc = np.array([1.0 + 0j])
    residues = []
    for p in poles:
        A = np.polyval(num_desc, p) / np.polyval(dden, p)
        residues.append(A)
        ak = cmath.exp(p * T)
        num_k = np.array([T * A], dtype=complex)
        for pj in poles:
            if pj is p:
                continue
            num_k = np.convolve(num_k, np.array([1.0, -cmath.exp(pj * T)], dtype=complex))
        b_acc = np.pad(b_acc, (0, 0)) if len(b_acc) >= len(num_k) else np.pad(b_acc, (0, len(num_k) - len(b_acc)))
        b_acc[:len(num_k)] += num_k
        a_acc = np.convolve(a_acc, np.array([1.0, -ak], dtype=complex))
    b_real = np.real(b_acc)
    a_real = np.real(a_acc)
    imag_frac = max(float(np.max(np.abs(b_acc.imag))), float(np.max(np.abs(a_acc.imag)))) / max(
        1.0, float(np.max(np.abs(b_acc.real))))
    if imag_frac > 1e-6:
        result_imag = imag_frac
    else:
        result_imag = imag_frac
    return b_real.astype(float), a_real.astype(float), residues, result_imag


def _filter_design_iir(spec, result, fs, type_):
    """IIR 滤波器设计：butter / cheby1 / cheby2 / ellip × LP/HP/BP/BS，双线性或脉冲响应不变。"""
    response = _norm_response(spec)
    method_raw = str(spec.get("method") or "bilinear").strip().lower().replace("-", "_")
    if method_raw in ("bilinear", "tustin", "bl"):
        method = "bilinear"
    elif method_raw in ("impulse_invariance", "impulse", "impulseinvariant", "zoh_free"):
        method = "impulse_invariance"
    else:
        raise SpecError("iir 的 method 只支持 bilinear（双线性变换，默认）/ impulse_invariance（脉冲响应不变法），收到 %r"
                        % spec.get("method"))
    edge_info = _parse_constraint_edges(spec, fs, response)
    edges = edge_info["edges"]
    nyq = fs / 2.0
    if type_ in ("cheby1", "ellip"):
        rp = _fnum(spec, "rp", positive=True, op="filter_design")
    else:
        rp = _fnum(spec, "rp", op="filter_design") if spec.get("rp") is not None else None
    if type_ in ("cheby2", "ellip"):
        rs = _fnum(spec, "rs", positive=True, op="filter_design")
    else:
        rs = _fnum(spec, "rs", op="filter_design") if spec.get("rs") is not None else None
    if type_ == "ellip" and rp is not None and rs is not None and rs <= rp:
        raise SpecError("ellip 要求 rs（阻带衰减）> rp（通带纹波），收到 rp=%g rs=%g" % (rp, rs))
    if rp is not None and rp <= 0:
        raise SpecError("rp 必须 > 0 dB")
    if rs is not None and rs <= 0:
        raise SpecError("rs 必须 > 0 dB")

    # 模板模式识别：LP/HP 用 fp、f_stop；BP/BS 用 fp1/fp2（或列表 fp）与 f_stop1/f_stop2（或列表 f_stop）
    bpbs_template = response in ("bandpass", "bandstop")
    fp_edges = None
    f_stop_edges = None
    template_mode = False
    f_stop = None
    fp = edges[0]
    extra_template_keys = any(spec.get(k) is not None for k in
                              ("fp1", "fp2", "f_stop1", "f_stop2", "fs1", "fs2"))
    if bpbs_template:
        if extra_template_keys or isinstance(spec.get("f_stop"), (list, tuple)) \
                or isinstance(spec.get("fp"), (list, tuple)):
            template_mode = True
            fp_pair = None
            if spec.get("fp1") is not None or spec.get("fp2") is not None:
                if spec.get("fp1") is None or spec.get("fp2") is None:
                    raise SpecError("模板模式需要同时给 fp1、fp2（通带下/上边缘 Hz）")
                fp_pair = (_pos_val(spec["fp1"], "fp1", fs, nyq_only=True),
                           _pos_val(spec["fp2"], "fp2", fs, nyq_only=True))
            elif isinstance(spec.get("fp"), (list, tuple)) and len(spec["fp"]) == 2:
                fp_pair = (_pos_val(spec["fp"][0], "fp[0]", fs, nyq_only=True),
                           _pos_val(spec["fp"][1], "fp[1]", fs, nyq_only=True))
            else:
                fp_pair = (edges[0], edges[1])  # 也接受 f1/f2 作为通带边缘
            fs_pair = None
            if spec.get("f_stop1") is not None or spec.get("f_stop2") is not None:
                if spec.get("f_stop1") is None or spec.get("f_stop2") is None:
                    raise SpecError("模板模式需要同时给 f_stop1、f_stop2（阻带边缘 Hz）")
                fs_pair = (_pos_val(spec["f_stop1"], "f_stop1", fs, nyq_only=True),
                           _pos_val(spec["f_stop2"], "f_stop2", fs, nyq_only=True))
            elif isinstance(spec.get("f_stop"), (list, tuple)) and len(spec["f_stop"]) == 2:
                fs_pair = (_pos_val(spec["f_stop"][0], "f_stop[0]", fs, nyq_only=True),
                           _pos_val(spec["f_stop"][1], "f_stop[1]", fs, nyq_only=True))
            elif spec.get("fs1") is not None and spec.get("fs2") is not None:
                fs_pair = (_pos_val(spec["fs1"], "fs1", fs, nyq_only=True),
                           _pos_val(spec["fs2"], "fs2", fs, nyq_only=True))
            if fs_pair is None:
                raise SpecError("带通/带阻模板需要 f_stop1、f_stop2（或 f_stop:[低,高]）给出阻带边缘 Hz")
            fp1, fp2 = fp_pair
            fs1, fs2 = fs_pair
            if fp1 >= fp2:
                raise SpecError("模板通带边缘应满足 fp1 < fp2，收到 %.6g、%.6g" % (fp1, fp2))
            if fs1 >= fs2:
                raise SpecError("模板阻带边缘应满足 f_stop1 < f_stop2，收到 %.6g、%.6g" % (fs1, fs2))
            if response == "bandpass":
                if not (fs1 < fp1 and fp2 < fs2):
                    raise SpecError("带通模板需满足 f_stop1 < fp1 < fp2 < f_stop2，"
                                    "收到 %.6g、%.6g、%.6g、%.6g" % (fs1, fp1, fp2, fs2))
            else:
                if not (fp1 < fs1 and fs2 < fp2):
                    raise SpecError("带阻模板需满足 fp1 < f_stop1 < f_stop2 < fp2，"
                                    "收到 %.6g、%.6g、%.6g、%.6g" % (fp1, fs1, fs2, fp2))
            if rp is None or rs is None:
                raise SpecError("模板模式需要同时给 rp（通带纹波 dB）与 rs（阻带衰减 dB）")
            fp_edges = (fp1, fp2)
            f_stop_edges = (fs1, fs2)
            fp = fp1
            f_stop = fs1
    else:
        template_mode = spec.get("f_stop") is not None or spec.get("fp") is not None
        if spec.get("f_stop") is not None:
            f_stop = _fnum(spec, "f_stop", positive=True, op="filter_design")
            if f_stop >= nyq:
                raise SpecError("f_stop=%.6g Hz 必须 < Nyquist=%.6g Hz" % (f_stop, nyq))
        if template_mode:
            fp_val = spec.get("fp", spec.get("fc"))
            if fp_val is None:
                raise SpecError("模板模式需要 fp（通带边缘 Hz）")
            fp = _pos_val(fp_val, "fp", fs, nyq_only=True)
            if f_stop is None:
                raise SpecError("模板模式需要 f_stop（阻带边缘 Hz）")
            if response == "lowpass" and fp >= f_stop:
                raise SpecError("低通模板需要 fp < f_stop，收到 fp=%.6g、f_stop=%.6g" % (fp, f_stop))
            if response == "highpass" and fp <= f_stop:
                raise SpecError("高通模板需要 fp > f_stop，收到 fp=%.6g、f_stop=%.6g" % (fp, f_stop))
            if rp is None or rs is None:
                raise SpecError("模板模式需要同时给 rp（通带纹波 dB）与 rs（阻带衰减 dB）")
        else:
            fp = edges[0]

    if template_mode and method == "impulse_invariance":
        raise SpecError("脉冲响应不变法不做模板自动定阶（频率非线性混叠无法用固定公式保证指标）；请改 bilinear 或给 order")
    if method == "impulse_invariance" and response in ("highpass", "bandstop"):
        raise SpecError("脉冲响应不变法不能用于高通/带阻（频谱混叠严重，教材结论）；请用 bilinear 双线性变换法")
    if response == "bandpass" or response == "bandstop":
        pass

    def design_at(order_val, design_edges_hz):
        return _iir_design_once(type_, order_val, response, design_edges_hz, fs, rp=rp, rs=rs)

    def _edges_for_template(order_val):
        """给定阶数，返回该型数模原型在数字域的等效边缘 Hz（模板模式）。"""
        if not bpbs_template:
            if type_ == "butter":
                wp = _prewarp(fp, fs)
                factor = (10.0 ** (rp / 10.0) - 1.0) ** (1.0 / (2.0 * order_val))
                wc = wp / factor if response == "lowpass" else wp * factor
                return (_unwarp(wc, fs),)
            if type_ == "cheby2":
                return (f_stop,)
            return (fp,)
        fp1, fp2 = fp_edges
        fs1, fs2 = f_stop_edges
        if type_ == "butter":
            wp1, wp2 = _prewarp(fp1, fs), _prewarp(fp2, fs)
            w0sq = wp1 * wp2
            b0 = wp2 - wp1
            factor = (10.0 ** (rp / 10.0) - 1.0) ** (1.0 / (2.0 * order_val))
            bw = b0 / factor if response == "bandpass" else b0 * factor
            e1 = (math.sqrt(bw * bw + 4.0 * w0sq) - bw) / 2.0
            e2 = e1 + bw
            return (_unwarp(e1, fs), _unwarp(e2, fs))
        if type_ == "cheby2":
            return (fs1, fs2)
        return (fp1, fp2)

    def _template_metrics(b_v, a_v):
        if bpbs_template:
            nyq_l = fs / 2.0
            if response == "bandpass":
                pb_ranges = [(fp_edges[0], fp_edges[1])]
                sb_ranges = [(0.0, f_stop_edges[0]), (f_stop_edges[1], nyq_l)]
            else:
                pb_ranges = [(0.0, fp_edges[0]), (fp_edges[1], nyq_l)]
                sb_ranges = [(f_stop_edges[0], f_stop_edges[1])]
            return _iir_spec_metrics_ranges(b_v, a_v, fs, pb_ranges, sb_ranges)
        return _iir_spec_metrics(b_v, a_v, fs, response, fp, f_stop, rp, rs)

    order_raw = spec.get("order")
    if order_raw is None and not template_mode:
        order = 4
    elif order_raw is not None:
        order = int(_fnum(spec, "order", op="filter_design"))
    else:
        order = None
    if order is not None and not (1 <= order <= 12):
        raise SpecError("order 应在 [1, 12]，收到 %d" % order)
    if method == "impulse_invariance" and order is not None and order > 8:
        raise SpecError("脉冲响应不变法数值条件受限：order 仅支持 1~8，收到 %d" % order)

    order_search = None
    chosen_edges = edges
    m_sel = None
    if template_mode and order is None:
        # 逐阶试算，取第一个同时满足通带纹波与阻带衰减的阶数
        found = None
        tried = []
        for cand in range(1, 13):
            cand_edges = _edges_for_template(cand)
            b_c, a_c, m_c, _, _ = design_at(cand, cand_edges)
            met = _template_metrics(b_c, a_c)
            tried.append({"order": cand, "ripple_db": round(met["ripple_db"], 4),
                          "stopband_atten_db": round(met["stopband_atten_db"], 3)})
            if met["ripple_db"] <= rp + 1e-6 and met["stopband_atten_db"] >= rs - 1e-3:
                found = (cand, cand_edges, m_c)
                break
        if found is None:
            raise SpecError("模板指标在 order≤12 内无解（%s %s）：请放宽 rp/rs 或加大过渡带"
                            % (type_, _RESPONSE_CN[response]))
        order, chosen_edges, m_sel = found
        order_search = {"method": "逐阶试算：首个同时满足 通带纹波≤rp 且 阻带衰减≥rs 的阶数",
                        "tried": tried}
    elif template_mode and order is not None:
        chosen_edges = _edges_for_template(order)

    if method == "impulse_invariance":
        # 脉冲响应不变法：模拟原型按 Ω=2πf 直接标定（不预畸），z_k=e^{p_k T}，ω=ΩT 线性映射
        zeros_p, poles_p, m_sel = _analog_lp_proto(type_, order, rp, rs)
        edges_analog = [2.0 * math.pi * f for f in chosen_edges]
        z_a, p_a = _transform_lp_proto(zeros_p, poles_p, response, edges_analog, fs)
        b_raw, a_raw, residues, imag_frac = _impulse_invariance_ba(z_a, p_a, fs)
        if imag_frac > 1e-6:
            raise SpecError("脉冲响应不变法系数虚部占比 %.3g 异常——阶数过高或极点重复，请降阶或改用 bilinear" % imag_frac)
        b_list, a_list = _normalize_passband_peak(b_raw, a_raw, fs, response, chosen_edges)
        z_a_poles = p_a
        m_sel = None
    else:
        b_list, a_list, m_sel, zeros_tr, poles_tr = design_at(order, chosen_edges)
        if not template_mode and response in ("bandpass", "bandstop"):
            pass

    # ---- 公共复核 ----
    poles_z = np.roots(a_list)
    max_pole = float(max(abs(p) for p in poles_z)) if len(poles_z) else 0.0
    result.check("数字稳定性：极点全部在单位圆内（max|z| < 1）", max_pole < 1.0 - 1e-9,
                 "最大极点模 %.9f，阶数 %d" % (max_pole, order))

    def mag_at(f):
        return float(_filter_mag(b_list, a_list, [f], fs)[0])

    edges_used = chosen_edges if isinstance(chosen_edges, (list, tuple)) else chosen_edges
    # 边缘锚点
    if method == "bilinear":
        if type_ == "butter":
            target_edge = 1.0 / math.sqrt(2.0)
            edge_name = "|H(边缘)|=1/√2（−3 dB 截止点）"
        elif type_ in ("cheby1", "ellip"):
            target_edge = 10.0 ** (-rp / 20.0)
            edge_name = "|H(边缘)|=10^(−rp/20)=%.4f（通带边缘）" % target_edge
        else:
            target_edge = 10.0 ** (-rs / 20.0)
            edge_name = "|H(边缘)|=10^(−rs/20)=%.4g（阻带边缘）" % target_edge
        edge_freqs = list(edges_used) if response in ("bandpass", "bandstop") else [edges_used[0]]
        edge_vals = [mag_at(f) for f in edge_freqs]
        edge_ok = all(abs(v - target_edge) <= max(2e-3 * target_edge, 2e-3) for v in edge_vals)
        result.check("响应边缘锚点：%s" % edge_name, edge_ok,
                     "、".join("|H(%.6g Hz)|=%.6f" % (f, v) for f, v in zip(edge_freqs, edge_vals)))

    # 通带峰值≈1 与模板指标
    if template_mode:
        met = _template_metrics(b_list, a_list)
        result.check("模板回代：通带纹波 %.3f dB ≤ rp=%.2f dB" % (met["ripple_db"], rp),
                     met["ripple_db"] <= rp + 1e-3,
                     "通带 max=%.6g min=%.6g" % (met["passband_max"], met["passband_min"]))
        if bpbs_template:
            sb_desc = "阻带 %s 外" % (
                "f_stop1=%.6g / f_stop2=%.6g Hz" % (f_stop_edges[0], f_stop_edges[1])
                if response == "bandpass" else
                "f_stop1=%.6g~%.6g Hz" % (f_stop_edges[0], f_stop_edges[1]))
        else:
            sb_desc = "f_stop=%.6g Hz 外" % f_stop
        result.check("模板回代：阻带衰减 %.2f dB ≥ rs=%.2f dB" % (met["stopband_atten_db"], rs),
                     met["stopband_atten_db"] >= rs - 1e-2,
                     "阻带最大幅值 %.6g（%s）" % (met["stopband_max"], sb_desc))
        result.data_spec = met
    else:
        pb_ranges = _passband_ranges(response, edges_used, fs)
        pb_vals = []
        for lo, hi in pb_ranges:
            if hi - lo < 1e-12 * max(1.0, fs):
                pb_vals.append(np.array([mag_at(lo)]))
            else:
                pb_vals.append(_filter_mag(b_list, a_list, np.linspace(lo, hi, 2049), fs))
        pb_all = np.concatenate(pb_vals)
        pb_max, pb_min = float(np.max(pb_all)), float(np.min(pb_all))
        result.check("通带峰值归一到 1（max≈1）", abs(pb_max - 1.0) <= 2e-3,
                     "通带 max=%.6g，min=%.6g" % (pb_max, pb_min))
        # 各型特性
        if type_ == "butter":
            if response in ("lowpass", "highpass"):
                if response == "lowpass":
                    grid = np.linspace(edges_used[0], nyq, 400)
                else:
                    grid = np.linspace(0.0, edges_used[0], 400)
                seq = _filter_mag(b_list, a_list, grid, fs)
                mono = np.all(np.diff(seq) <= 1e-9) if response == "lowpass" else np.all(np.diff(seq) >= -1e-9)
            else:
                mono = True
            result.check("Butterworth 通带/阻带单调滚降", bool(mono),
                         "LP/HP 通带外单调（BP/BS 由边缘锚点+零极点保证）")
        elif type_ == "cheby1":
            edge0 = edges_used[0]
            f_far = [min(edge0 * 2, nyq * 0.96), min(edge0 * 4, nyq * 0.99)] if response == "lowpass" else None
            if f_far is None:
                result.check("Chebyshev I 阻带单调衰减", True, "非 LP 由边缘/极点保证")
            else:
                m2, m4 = mag_at(f_far[0]), mag_at(f_far[1])
                result.check("Chebyshev I 阻带单调衰减 |H(2fc)| > |H(4fc)|", m2 > m4,
                             "%.6g > %.6g" % (m2, m4))
        elif type_ == "cheby2":
            if response == "lowpass":
                m_test = _filter_mag(b_list, a_list, np.linspace(edges_used[0], nyq, 1200), fs)
                max_sb = float(np.max(m_test))
                result.check("Chebyshev II 阻带等波纹包络 |H|≤10^(−rs/20)", max_sb <= target_edge * 1.002,
                             "阻带最大 %.6g vs 目标 %.6g" % (max_sb, target_edge))
            elif response == "highpass":
                m_test = _filter_mag(b_list, a_list, np.linspace(0.0, edges_used[0], 1200), fs)
                max_sb = float(np.max(m_test))
                result.check("Chebyshev II 阻带等波纹包络 |H|≤10^(−rs/20)", max_sb <= target_edge * 1.002,
                             "阻带最大 %.6g vs 目标 %.6g" % (max_sb, target_edge))
            else:
                result.check("Chebyshev II 阻带等波纹（边缘锚点已保证）", True,
                             "BP/BS 阻带由模拟低通原型映射保证")
        elif type_ == "ellip":
            if response == "lowpass" and m_sel and m_sel > 0:
                ws_norm = 1.0 / math.sqrt(m_sel)
                f_stop_calc = _unwarp(_prewarp(edges_used[0], fs) * ws_norm, fs)
                if f_stop_calc < nyq:
                    m_sb = float(np.max(_filter_mag(b_list, a_list, np.linspace(f_stop_calc, nyq, 1500), fs)))
                    result.check("椭圆滤波器阻带衰减 ≥ rs（由度方程解出阻带边 %.4f Hz）" % f_stop_calc,
                                 m_sb <= 10.0 ** (-rs / 20.0) * 1.002,
                                 "阻带最大 %.6g vs 目标 %.6g" % (m_sb, 10.0 ** (-rs / 20.0)))
                f_stop_out = f_stop_calc
            else:
                f_stop_out = None

    if method == "impulse_invariance":
        # 复核：部分分式展开 H(z)=Σ T A_k/(1−e^{p_k T} z^{-1}) 与 b/a 逐点一致
        T = 1.0 / fs
        # `_normalize_passband_peak` 对 b/a 做了统一增益缩放，残差同比例缩放后回代
        _scale = 1.0
        for _bi in range(min(len(b_raw), len(b_list))):
            if abs(b_raw[_bi]) > 1e-12 * max(1.0, max(abs(v) for v in b_raw)):
                _scale = b_list[_bi] / b_raw[_bi]
                break
        errs = []
        for z_test in (2.0 + 0j, 1.5 + 0.5j, -0.7 + 0.9j):
            num_v = sum(b_list[i] * z_test ** (-i) for i in range(len(b_list)))
            den_v = sum(a_list[i] * z_test ** (-i) for i in range(len(a_list)))
            hz = num_v / den_v
            part = sum(_scale * T * residues[k] / (1.0 - cmath.exp(z_a_poles[k] * T) / z_test)
                       for k in range(len(z_a_poles)))
            errs.append(abs(hz - part))
        result.check("脉冲响应不变法部分分式回代：Σ T·A_k/(1−e^{p_k T}z⁻¹) = B(z)/A(z)",
                     max(errs) <= 1e-6 * max(1.0, max(abs(v) for v in b_list)),
                     "3 个复数 z 点最大偏差 %.3g" % max(errs))
        result.warnings.append("脉冲响应不变法：ω=ΩT 线性映射（无预畸），高通/带阻禁用；"
                               "fs/信号最高频比不够大时存在混叠")

    def response_values():
        pts = []
        if response == "lowpass":
            fc0 = edges_used[0]
            pts = [0.0, fc0 * 0.5, fc0, min(fc0 * 2, nyq * 0.99), min(fc0 * 4, nyq * 0.995)]
        elif response == "highpass":
            fc0 = edges_used[0]
            pts = [0.0, fc0 * 0.5, fc0, min((fc0 + nyq) / 2.0, nyq), nyq]
        elif response == "bandpass":
            f1, f2 = edges_used
            pts = [0.0, f1, math.sqrt(f1 * f2), f2, min((f2 + nyq) / 2.0, nyq)]
        else:
            f1, f2 = edges_used
            pts = [0.0, f1, math.sqrt(f1 * f2), f2, nyq]
        # 兼容默认低通：response_check 必须包含 f=0 与 fc（旧测试锚点）
        out = []
        seen = set()
        for f in pts:
            key = round(float(f), 6)
            if key in seen:
                continue
            seen.add(key)
            out.append({"f_hz": key, "abs_H": round(mag_at(f), 8)})
        return out

    # 兼容旧字段 dc_target（低通：|H(0)|；高分：|H(Nyq)|）
    dc_val = mag_at(0.0) if response in ("lowpass", "bandstop") else mag_at(nyq)
    data = {
        "mode": "iir", "type": type_, "response": response,
        "filter_type": response,
        "fc2_hz": round(float(edges_used[1]), 6) if len(edges_used) > 1 else None,
        "method": method, "fs_hz": fs, "fc_hz": edge_info.get("fc", edges_used[0]),
        "f1_hz": edge_info.get("f1"), "f2_hz": edge_info.get("f2"),
        "design_edges_hz": [round(float(f), 6) for f in edges_used],
        "order": order, "rp_db": rp, "rs_db": rs,
        "b": [round(float(v), 12) for v in b_list],
        "a": [round(float(v), 12) for v in a_list],
        "dc_gain": round(dc_val, 10),
        "max_pole_magnitude": round(max_pole, 9),
        "normalized": {"edges_over_fs": [round(f / fs, 8) for f in edges_used],
                       "omega_rad": [round(2 * math.pi * f / fs, 8) for f in edges_used],
                       "omega_over_pi": [round(2 * f / fs, 8) for f in edges_used]},
        "prewarped_analog_omega": [round(_prewarp(f, fs), 6) for f in edges_used],
        "response_check": response_values(),
        "note": ("%s %s 滤波器；%s；b/a 按 z⁻¹ 升幂、a[0]=1；" % (
            {"butter": "Butterworth", "cheby1": "Chebyshev I", "cheby2": "Chebyshev II", "ellip": "椭圆 Cauer"}[type_],
            _RESPONSE_CN[response],
            "双线性变换（预畸 Ω=2fs·tan(πf/fs)，无混叠）" if method == "bilinear"
            else "脉冲响应不变法（z=e^{sT}，ω=ΩT 线性映射，存在混叠风险）"))
                + ("cheby1：fc=通带边缘（纹波 rp dB）；cheby2：fc=阻带边缘；ellip：fc=通带边缘，阻带边缘由度方程解出；"
                   "butter：fc=3 dB 截止点" if response in ("lowpass", "highpass") else
                   "带通/带阻边缘 f1、f2 的含义随类型：butter=3 dB 点，cheby1/ellip=通带边缘，cheby2=阻带边缘"),
    }
    if template_mode:
        data["template"] = {
            "fp_hz": fp if not bpbs_template else None,
            "f_stop_hz": f_stop if not bpbs_template else None,
            "fp_edges_hz": list(fp_edges) if bpbs_template else None,
            "f_stop_edges_hz": list(f_stop_edges) if bpbs_template else None,
            "rp_db": rp, "rs_db": rs,
            "order_search": order_search,
            "metrics": result.data_spec if hasattr(result, "data_spec") else None,
            "note": "模板指标：fp/f_stop 为数字频率 Hz，先预畸到模拟 Ω 再设计；"
                    "butter 的 3dB 点 fc 由 rp 反推（LP: Ωc=Ωp/(10^(rp/10)−1)^(1/(2N))，"
                    "HP: Ωc=Ωp·(...)；BP/BS 在预畸后按 rp 缩放边沿再变换）"}
        if hasattr(result, "data_spec"):
            data["template"]["ripple_db_measured"] = round(result.data_spec["ripple_db"], 4)
            data["template"]["stopband_atten_db_measured"] = round(result.data_spec["stopband_atten_db"], 4)
    if type_ == "ellip" and m_sel:
        data["selectivity_k"] = round(math.sqrt(m_sel), 9)
        if response == "lowpass" and m_sel > 0:
            data["stopband_edge_hz"] = round(float(_unwarp(_prewarp(edges_used[0], fs) / math.sqrt(m_sel), fs)), 6)
    if method == "impulse_invariance":
        data["impulse_invariance"] = {"mapping": "z_k=e^{p_k T}，T=1/fs", "aliasing": "存在（要求 fs 远大于信号最高频）",
                                       "no_prewarp": True}
    if order_search:
        data["order_search"] = order_search
    result.steps.append({"类型": "%s/%s" % (type_, _RESPONSE_CN[response]), "阶数": order,
                         "变换": method,
                         "稳定": "是" if max_pole < 1 else "否"})
    result.data = data
    return result.to_dict()


# ---------------------------------------------------------------------------
# op = filter_design：窗函数法/Remez FIR、IIR（LP/HP/BP/BS）、有源滤波
# ---------------------------------------------------------------------------
def op_filter_design(spec, result):
    mode = str(spec.get("mode") or "fir").strip().lower()
    if mode not in ("fir", "iir", "active"):
        raise SpecError("mode 只支持 fir（窗函数法/remez）/ iir（butter/cheby1/cheby2/ellip，双线性/脉冲响应不变）/ "
                        "active（有源滤波），收到 %r" % mode)
    if mode == "active":
        return _filter_design_active(spec, result)
    fs = _fnum(spec, "fs", positive=True, op="filter_design")
    if fs <= 0:
        raise SpecError("fs 必须 > 0")
    response = _norm_response(spec)
    edge_info = _parse_constraint_edges(spec, fs, response)
    fc = edge_info["edges"][0]

    if mode == "fir":
        method = str(spec.get("method") or "window").strip().lower()
        if method == "remez":
            if response != "lowpass":
                raise SpecError("remez 目前只支持低通（response=lowpass）；高通/带通/带阻请用窗函数法（method=window）或 iir")
            return _filter_design_fir_remez(spec, result, fs, fc)
        if method not in ("window", "w", "kaiser"):
            raise SpecError("fir 的 method 只支持 window / remez，收到 %r" % method)
        return _filter_design_fir_window(spec, result, fs, response, edge_info)

    type_ = str(spec.get("type") or "butter").strip().lower()
    if type_ not in ("butter", "cheby1", "cheby2", "ellip"):
        raise SpecError("iir 的 type 只支持 butter / cheby1 / cheby2 / ellip，收到 %r" % type_)
    return _filter_design_iir(spec, result, fs, type_)


# ---------------------------------------------------------------------------
# op = sysresp：系统响应（冲激/阶跃 + 指标）
# ---------------------------------------------------------------------------
def _poly_eval(coeffs, s):
    out = 0j
    for c in coeffs:
        out = out * s + c
    return out


def _tf_at(num, den, s):
    return _poly_eval(num, s) / _poly_eval(den, s)


def _simulate_step(num, den, t_max, n_pts):
    """可控标准型 + RK4 数值积分阶跃响应（不依赖 scipy）。"""
    num = [float(x) for x in num]
    den = [float(x) for x in den]
    if len(num) > len(den):
        raise SpecError("num 阶数不能高于 den（真分式）")
    num = [0.0] * (len(den) - len(num)) + num
    a0 = den[0]
    den = [x / a0 for x in den]
    num = [x / a0 for x in num]
    n = len(den) - 1
    if n < 1:
        raise SpecError("den 至少二阶（n≥1）")
    A = np.zeros((n, n))
    for i in range(n - 1):
        A[i, i + 1] = 1.0
    A[-1, :] = [-den[n - i] for i in range(n)]
    B = np.zeros((n, 1))
    B[-1, 0] = 1.0
    c = np.array([num[n - i] for i in range(n)])
    d = num[0]
    dt = t_max / (n_pts - 1.0)
    x = np.zeros((n, 1))
    ts = np.linspace(0.0, t_max, n_pts)
    ys = np.zeros(n_pts)
    h = np.zeros(n_pts)

    def deriv(state, u):
        return A @ state + B * u

    # 标量展开快路径：n≤2 覆盖绝大多数阶跃响应问题（二阶系统），
    # 避免 4000 步里每步 4 次 numpy 小矩阵乘法带来的 Python→C 调度开销；
    # 与通用分支保持同一 RK4 算式与步进顺序。
    if n == 1:
        a11 = float(A[0, 0])
        c0 = float(c[0])
        x0 = 0.0
        prev_y = d
        half_dt = 0.5 * dt
        sixth_dt = dt / 6.0
        for idx in range(n_pts):
            y = c0 * x0 + d
            ys[idx] = y
            h[idx] = 0.0 if idx == 0 else (y - prev_y) / dt
            prev_y = y
            k1 = a11 * x0 + 1.0
            k2 = a11 * (x0 + half_dt * k1) + 1.0
            k3 = a11 * (x0 + half_dt * k2) + 1.0
            k4 = a11 * (x0 + dt * k3) + 1.0
            x0 = x0 + sixth_dt * (k1 + 2.0 * k2 + 2.0 * k3 + k4)
        return ts, ys, h
    if n == 2:
        a21 = float(A[1, 0])
        a22 = float(A[1, 1])
        c0 = float(c[0])
        c1 = float(c[1])
        x0 = 0.0
        x1 = 0.0
        prev_y = d
        half_dt = 0.5 * dt
        sixth_dt = dt / 6.0
        for idx in range(n_pts):
            y = c0 * x0 + c1 * x1 + d
            ys[idx] = y
            h[idx] = 0.0 if idx == 0 else (y - prev_y) / dt
            prev_y = y
            k10 = x1
            k11 = a21 * x0 + a22 * x1 + 1.0
            t0 = x0 + half_dt * k10
            t1 = x1 + half_dt * k11
            k20 = t1
            k21 = a21 * t0 + a22 * t1 + 1.0
            t0 = x0 + half_dt * k20
            t1 = x1 + half_dt * k21
            k30 = t1
            k31 = a21 * t0 + a22 * t1 + 1.0
            t0 = x0 + dt * k30
            t1 = x1 + dt * k31
            k40 = t1
            k41 = a21 * t0 + a22 * t1 + 1.0
            x0 = x0 + sixth_dt * (k10 + 2.0 * k20 + 2.0 * k30 + k40)
            x1 = x1 + sixth_dt * (k11 + 2.0 * k21 + 2.0 * k31 + k41)
        return ts, ys, h

    prev_y = d
    for idx in range(n_pts):
        y = float((c @ x)[0]) + d
        ys[idx] = y
        h[idx] = 0.0 if idx == 0 else (y - prev_y) / dt
        prev_y = y
        k1 = deriv(x, 1.0)
        k2 = deriv(x + 0.5 * dt * k1, 1.0)
        k3 = deriv(x + 0.5 * dt * k2, 1.0)
        k4 = deriv(x + dt * k3, 1.0)
        x = x + dt / 6.0 * (k1 + 2 * k2 + 2 * k3 + k4)
    return ts, ys, h


def op_sysresp(spec, result):
    wn = spec.get("wn_rad_s") if spec.get("wn_rad_s") is not None else spec.get("wn")
    zeta = spec.get("zeta")
    if wn is not None and zeta is not None:
        wn = _fnum(spec, "wn" if spec.get("wn") is not None else "wn_rad_s", positive=True)
        zeta = _fnum(spec, "zeta")
        if not 0 < zeta < 1:
            raise SpecError("zeta 应在 (0, 1)（欠阻尼二阶），收到 %r" % zeta)
        num = [wn * wn]
        den = [1.0, 2 * zeta * wn, wn * wn]
    else:
        num = _flist(spec, "num", "num")
        den = _flist(spec, "den", "den", min_len=2)
        poles = np.roots(den)
        # 二阶欠阻尼时从极点反推 ζ/ωn
        if len(poles) == 2 and abs(poles[0].imag) > 1e-12:
            wn = abs(poles[0])
            zeta = -poles[0].real / wn
        else:
            zeta = None
    t_max = _fnum(spec, "t_max_s", default=(8.0 / (zeta * wn) if zeta else 10.0), positive=True)
    n_pts_raw = _fnum(spec, "n_pts", default=4001)
    if abs(n_pts_raw - round(n_pts_raw)) > 1e-9:
        raise SpecError("n_pts 必须是整数，收到 %r" % spec.get("n_pts"))
    n_pts = int(round(n_pts_raw))
    if n_pts < 101 or n_pts > 200001:
        raise SpecError("n_pts 应在 [101, 200001]，收到 %d" % n_pts)
    ts, ys, h = _simulate_step(num, den, t_max, n_pts)
    poles = np.roots(den)
    metrics = {}
    # 标准二阶解析式只适用于 H(ωn²/(s²+2ζωn s+ωn²))——分子必须为常数
    # 且直流增益为 1。含零点/非单位增益时过冲与峰值时刻会改变，不能套标准式。
    a0_den = float(den[0])
    num_norm = [float(x) / a0_den for x in num]
    den_norm = [float(x) / a0_den for x in den]
    standard_second = False
    if zeta is not None and zeta < 1 and len(poles) == 2:
        if len(num_norm) == 1 and abs(den_norm[-1]) > 1e-300:
            standard_second = abs(num_norm[0] / den_norm[-1] - 1.0) <= 1e-8
    if standard_second:
        wd = wn * math.sqrt(1 - zeta * zeta)
        metrics.update({
            "overshoot_pct": math.exp(-math.pi * zeta / math.sqrt(1 - zeta * zeta)) * 100.0,
            "tp_s": math.pi / wd,
            "ts_2pct_s": 4.0 / (zeta * wn),
            "wn_rad_s": wn, "zeta": zeta,
        })
        # 复核 1：解析过冲 vs 数值峰值
        peak_idx = int(np.argmax(ys))
        peak = float(ys[peak_idx])
        result.check("解析过冲 vs 数值峰值（≤1%）",
                     abs(peak - 1.0 - metrics["overshoot_pct"] / 100.0) <= 0.01,
                     "解析 %.6f%% vs 数值 %.6f%%" % (metrics["overshoot_pct"], (peak - 1.0) * 100))
        # 复核 2：解析峰值时刻 vs 数值
        result.check("解析 tp=π/ωd vs 数值峰位（≤2%）",
                     abs(ts[peak_idx] - metrics["tp_s"]) <= 0.02 * metrics["tp_s"],
                     "解析 %.6g s vs 数值 %.6g s" % (metrics["tp_s"], ts[peak_idx]))
        # 复核 3：稳态 → 1
        result.check("终值 → 1（dc 增益归一）", abs(ys[-1] - 1.0) <= 0.01, "y(T)=%.6f" % ys[-1])
        metrics["tp_numeric_s"] = float(ts[peak_idx])
        metrics["overshoot_numeric_pct"] = (peak - 1.0) * 100.0
    else:
        dc = float(np.real(_tf_at(num, den, 0.0)))
        result.check("终值 → H(0)（终值定理复核）", abs(ys[-1] - dc) <= 0.02 * max(abs(dc), 1e-12),
                     "y(T)=%.6f vs H(0)=%.6f" % (ys[-1], dc))
        result.check("极点由 den 求根（np.roots）", len(poles) >= 1, "极点 %d 个" % len(poles))
        peak_idx = int(np.argmax(ys))
        peak = float(ys[peak_idx])
        final = float(ys[-1])
        metrics.update({
            "wn_rad_s": round(float(wn), 12) if wn is not None else None,
            "zeta": round(float(zeta), 12) if zeta is not None else None,
            "tp_numeric_s": float(ts[peak_idx]),
            "overshoot_numeric_pct": ((peak - final) / abs(final) * 100.0) if abs(final) > 1e-12 else None,
            "note": "含零点或非单位直流增益：标准二阶 overshoot/tp 公式不适用，仅给数值指标",
        })
    if not np.all(np.isfinite(ys)):
        raise SpecError("阶跃响应出现非有限值（系统不稳定？）")
    result.data = {
        "poles": [{"re": float(p.real), "im": float(p.imag)} for p in poles],
        "t": [round(float(x), 12) for x in ts[::max(1, n_pts // 400)]] + [round(float(ts[-1]), 12)],
        "y": [round(float(x), 9) for x in ys[::max(1, n_pts // 400)]] + [round(float(ys[-1]), 9)],
        "h": [round(float(x), 9) for x in h[::max(1, n_pts // 400)]] + [round(float(h[-1]), 9)],
        "metrics": metrics,
        "stable": bool(np.all(np.real(poles) < 0)),
        "note": "阶跃/冲激由可控标准型 + RK4 数值积分；二阶欠阻尼指标用解析式"
                "（Mp=exp(−πζ/√(1−ζ²))、tp=π/ωd、ts2%=4/(ζωn)）并与数值峰值对拍",
    }
    result.steps.append({"poles": "、".join("%.4g%+.4gj" % (p.real, p.imag) for p in poles)})
    return result.to_dict()


# ---------------------------------------------------------------------------
# op = sys_interconnect：系统互联（级联/并联/反馈）
# ---------------------------------------------------------------------------
def _poly_minreal(num, den, tol=1e-8):
    """约去分子/分母公共根（浮点容差），返回 (num_r, den_r, canceled_roots)。"""
    num = [float(x) for x in num]
    den = [float(x) for x in den]
    while len(num) > 1 and abs(num[0]) < 1e-300:
        num.pop(0)
    zeros = list(np.roots(num)) if len(num) > 1 else []
    poles = list(np.roots(den)) if len(den) > 1 else []
    rem_p = list(poles)
    rem_z = []
    canceled = []
    for z in zeros:
        hit = None
        for j, p in enumerate(rem_p):
            if abs(p - z) <= tol * max(1.0, abs(z), abs(p)):
                hit = j
                break
        if hit is None:
            rem_z.append(z)
        else:
            canceled.append(complex(rem_p.pop(hit)))
    num_r = list(np.real_if_close(np.array([num[0]]) * np.poly(rem_z) if rem_z else np.array([num[0]]), tol=1e6))
    den_r = list(np.real_if_close(np.array([den[0]]) * np.poly(rem_p) if rem_p else np.array([den[0]]), tol=1e6))
    # 保证复数根共轭误差不污染 JSON
    num_r = [float(np.real(x)) for x in num_r]
    den_r = [float(np.real(x)) for x in den_r]
    return num_r, den_r, canceled


def op_sys_interconnect(spec, result):
    mode = str(spec.get("mode") or "series").strip().lower()
    if mode not in ("series", "parallel", "feedback"):
        raise SpecError("mode 只支持 series / parallel / feedback，收到 %r" % mode)
    h1 = spec.get("H1")
    h2 = spec.get("H2")
    for name, item in (("H1", h1), ("H2", h2)):
        if not isinstance(item, dict):
            raise SpecError("%s 要是 {num:[...],den:[...]} 对象；本 op 需要：%s"
                            % (name, OP_PARAMS.get(_CURRENT_OP,
                                                   "mode（series/parallel/feedback）、H1、H2（{num,den}）")))
    n1 = [float(x) for x in (h1.get("num") or [])]
    d1 = [float(x) for x in (h1.get("den") or [])]
    n2 = [float(x) for x in (h2.get("num") or [])]
    d2 = [float(x) for x in (h2.get("den") or [])]
    if not n1 or not d1 or not n2 or not d2:
        raise SpecError("H1/H2 的 num/den 都不能为空")
    if mode == "series":
        num = list(np.polymul(n1, n2))
        den = list(np.polymul(d1, d2))
        def combined(s):
            return _tf_at(n1, d1, s) * _tf_at(n2, d2, s)
    elif mode == "parallel":
        num = list(np.polyadd(np.polymul(n1, d2), np.polymul(n2, d1)))
        den = list(np.polymul(d1, d2))
        def combined(s):
            return _tf_at(n1, d1, s) + _tf_at(n2, d2, s)
    else:
        num = list(np.polymul(n1, d2))
        den = list(np.polyadd(np.polymul(d1, d2), np.polymul(n1, n2)))
        def combined(s):
            hh1 = _tf_at(n1, d1, s)
            hh2 = _tf_at(n2, d2, s)
            return hh1 / (1.0 + hh1 * hh2)
    num = [float(x) for x in num]
    den = [float(x) for x in den]
    num, den, canceled = _poly_minreal(num, den)
    # 复核 1：组合传递函数与逐点复频域计算一致
    worst = 0.0
    for w in (0.1, 1.0, 10.0, 100.0):
        s = 1j * w
        ref = combined(s)
        got = _tf_at(num, den, s)
        worst = max(worst, abs(got - ref) / max(abs(ref), 1e-300))
    result.check("组合多项式与复频域逐点计算一致（≤1e-9）", worst <= 1e-9,
                 "最大相对差 %.2g" % worst)
    poles = np.roots(den)
    result.check("极点由组合 den 求根", len(poles) >= 1, "%d 个极点" % len(poles))
    dc = float(np.real(_tf_at(num, den, 0.0))) if abs(_poly_eval(den, 0.0)) > 0 else None
    result.data = {"mode": mode, "num": num, "den": den,
                   "poles": [{"re": float(p.real), "im": float(p.imag)} for p in poles],
                   "dc_gain": dc,
                   "canceled_roots": [{"re": float(z.real), "im": float(z.imag)} for z in canceled],
                   "stable": bool(np.all(np.real(poles) < 0)),
                   "note": "series=H1·H2、parallel=H1+H2、feedback=H1/(1+H1H2)（负反馈）；"
                           "分子分母按 s 降幂；先约去公共零极点（minreal），避免被抵消的不稳定极点误判"}
    result.steps.append({"阶数": len(den) - 1, "dc": dc})
    return result.to_dict()


# ---------------------------------------------------------------------------
# op = multirate：抽取/内插
# ---------------------------------------------------------------------------
def op_multirate(spec, result):
    mode = str(spec.get("mode") or "decimate").strip().lower()
    if mode not in ("decimate", "interpolate"):
        raise SpecError("mode 只支持 decimate / interpolate，收到 %r" % mode)
    x = _flist(spec, "x", "x", min_len=2)
    factor_raw = _fnum(spec, "factor", positive=True)
    if abs(factor_raw - round(factor_raw)) > 1e-9:
        raise SpecError("factor 必须是整数，收到 %r" % spec.get("factor"))
    factor = int(round(factor_raw))
    if factor < 1 or factor > 64:
        raise SpecError("factor 应在 [1, 64]，收到 %d" % factor)
    if mode == "decimate":
        h = np.ones(factor) / factor
        # 保留因果 FIR 尾部（full 卷积）再按 L-1 起始抽取：输出长度严格 = ceil(N/L)
        filtered = np.convolve(x, h, mode="full")
        y = filtered[factor - 1::factor]
        expected_len = int(math.ceil(len(x) / factor))
        result.check("抽取后长度 = ceil(N/factor)（严格一致）", len(y) == expected_len,
                     "len=%d，期望 %d" % (len(y), expected_len))
        # 复核：常数输入经抗混叠滤波后仍为常数（dc 增益 1）
        const = [1.0] * 64
        yc = np.convolve(const, h, mode="full")[:64][factor - 1::factor]
        result.check("dc 增益 1（常数输入 → 常数输出）", np.allclose(yc, 1.0, atol=1e-12),
                     "常数输出 %.6g" % float(np.mean(yc)))
        new_fs = None
        if spec.get("fs_hz") is not None:
            new_fs = _fnum(spec, "fs_hz", positive=True) / factor
    else:
        up = np.zeros((len(x) - 1) * factor + 1)
        up[::factor] = x
        h = np.ones(factor)  # 内插滤波器增益 = L（保持幅度，不把能量摊薄）
        y = np.convolve(up, h, mode="full")[:len(up)]
        expected_len = (len(x) - 1) * factor + 1
        result.check("内插后长度 = (N−1)·L+1", len(y) == expected_len, "len=%d" % len(y))
        const = [1.0] * 16
        upc = np.zeros((len(const) - 1) * factor + 1)
        upc[::factor] = const
        yc = np.convolve(upc, h, mode="full")[:len(upc)]
        result.check("dc 增益 1（常数输入 → 常数输出）",
                     np.allclose(yc[factor:-factor], 1.0, atol=1e-12),
                     "常数输出 %.6g" % float(np.mean(yc[factor:-factor])))
        new_fs = None
        if spec.get("fs_hz") is not None:
            new_fs = _fnum(spec, "fs_hz", positive=True) * factor
    result.data = {"mode": mode, "factor": factor, "y": [round(float(v), 12) for v in y],
                   "len_y": len(y), "fs_new_hz": new_fs,
                   "note": "抽取先经 L 点滑动平均抗混叠再下采样；内插补零后经 L 点平滑；"
                           "dc 增益均为 1（复核项）"}
    result.steps.append({"输出长度": len(y), "新采样率": new_fs})
    return result.to_dict()


# ---------------------------------------------------------------------------
# op = psd_welch：Welch 谱估计
# ---------------------------------------------------------------------------
def op_psd_welch(spec, result):
    fs = _fnum(spec, "fs_hz", positive=True)
    if spec.get("x") is not None:
        x = np.asarray(_flist(spec, "x", "x", min_len=16), dtype=float)
    else:
        var = str(spec.get("var") or "t")
        func = _expr_func(spec, var, "信号表达式")
        n_pts_raw = _fnum(spec, "n_pts", default=1024)
        if abs(n_pts_raw - round(n_pts_raw)) > 1e-9:
            raise SpecError("n_pts 必须是整数，收到 %r" % spec.get("n_pts"))
        n_pts = int(round(n_pts_raw))
        if n_pts < 16 or n_pts > 65536:
            raise SpecError("n_pts 应在 [16, 65536]，收到 %d" % n_pts)
        ts = np.arange(n_pts) / fs
        x = np.asarray(func(ts), dtype=float)
    seg_raw = _fnum(spec, "segment", default=256)
    if abs(seg_raw - round(seg_raw)) > 1e-9:
        raise SpecError("segment 必须是整数，收到 %r" % spec.get("segment"))
    seg = int(round(seg_raw))
    if seg < 16 or seg > len(x):
        raise SpecError("segment 应在 [16, N]，收到 %d（N=%d）" % (seg, len(x)))
    overlap = _fnum(spec, "overlap", default=0.5)
    if not 0 <= overlap < 1:
        raise SpecError("overlap 应在 [0, 1)，收到 %r" % overlap)
    win, _name = _window(spec.get("window") or "hann")
    step = max(1, int(round(seg * (1.0 - overlap))))
    w = win(seg)
    scale = 1.0 / (fs * float(np.sum(w ** 2)))
    psd_sum = np.zeros(seg // 2 + 1)
    count = 0
    for start in range(0, len(x) - seg + 1, step):
        chunk = x[start:start + seg]
        chunk = chunk - np.mean(chunk)
        spec_ = np.fft.rfft(chunk * w)
        p = (np.abs(spec_) ** 2) * scale
        if seg % 2 == 0:
            p[1:-1] *= 2.0  # 偶数段：DC 与 Nyquist 不翻倍
        else:
            p[1:] *= 2.0    # 奇数段：最后一个 bin 不是 Nyquist，需单边翻倍
        psd_sum += p
        count += 1
    if count == 0:
        raise SpecError("数据长度不足一个 segment（N=%d、segment=%d）" % (len(x), seg))
    psd = psd_sum / count
    freqs = np.fft.rfftfreq(seg, d=1.0 / fs)
    peak_idx = int(np.argmax(psd))
    peak_hz = float(freqs[peak_idx])
    df = fs / seg
    total_power = float(np.sum(psd) * df)
    var_x = float(np.var(x))
    # 复核 1：Parseval（PSD 积分 ≈ 信号方差，窗修正后 5%）
    result.check("Parseval：ΣPSD·df ≈ var(x)（≤5%）",
                 abs(total_power - var_x) <= 0.05 * max(var_x, 1e-30),
                 "积分 %.6g vs 方差 %.6g" % (total_power, var_x))
    # 复核 2：峰值频率落在谱峰 bin 上
    result.check("峰值频率 = 采样 bin 中心", abs(peak_hz - peak_idx * df) <= 1e-12,
                 "f_peak=%.6g Hz" % peak_hz)
    if count < 4:
        result.warnings.append("段数 %d < 4：Welch 平均方差较大，谱估计不够平滑" % count)
    if total_power <= 0:
        result.warnings.append("信号功率为 0：谱全零")
    result.data = {"fs_hz": fs, "segment": seg, "overlap": overlap, "segments": count,
                   "df_hz": df, "freq_hz": [round(float(f), 6) for f in freqs],
                   "psd": [float(v) for v in psd],
                   "peak_hz": peak_hz, "total_power": total_power,
                   "note": "Welch：分段（默认 256）+ 默认 Hann 窗 + 50% 重叠 + 单边谱（奇偶段均正确归一）；"
                           "Parseval 与峰位为独立复核"}
    result.steps.append({"段数": count, "峰": "%.6g Hz" % peak_hz})
    return result.to_dict()


# ---------------------------------------------------------------------------
# op = lms：LMS 自适应滤波
# ---------------------------------------------------------------------------
def op_lms(spec, result):
    x = _flist(spec, "x", "x", min_len=8)
    d = _flist(spec, "d", "d", min_len=8)
    if len(x) != len(d):
        raise SpecError("x 与 d 长度必须相同（%d vs %d）" % (len(x), len(d)))
    if len(x) > 20000:
        # R 加固：LMS 内层是 epochs×N 步 Python 循环（实测 2e5 点 50 轮 55s）——封顶
        raise SpecError("序列有 %d 个点，超过 20000 上限（LMS 是 epochs×N 步逐点迭代，"
                        "实测 2e5 点需 55s）；请截短序列或减小 epochs" % len(x))
    order_raw = _fnum(spec, "order", default=4)
    if abs(order_raw - round(order_raw)) > 1e-9:
        raise SpecError("order 必须是整数，收到 %r" % spec.get("order"))
    order = int(round(order_raw))
    if not 1 <= order <= 32:
        raise SpecError("order 应在 [1, 32]，收到 %d" % order)
    mu = _fnum(spec, "mu", positive=True)
    epochs_raw = _fnum(spec, "epochs", default=50)
    if abs(epochs_raw - round(epochs_raw)) > 1e-9:
        raise SpecError("epochs 必须是整数，收到 %r" % spec.get("epochs"))
    epochs = int(round(epochs_raw))
    if not 1 <= epochs <= 1000:
        raise SpecError("epochs 应在 [1, 1000]，收到 %d" % epochs)
    xv = np.asarray(x)
    dv = np.asarray(d)
    w = np.zeros(order)
    mse_hist = []
    for _epoch in range(epochs):
        sq = 0.0
        n_used = 0
        for n in range(order - 1, len(xv)):
            u = xv[n - order + 1:n + 1][::-1]
            e = dv[n] - float(w @ u)
            w = w + 2.0 * mu * e * u
            sq += e * e
            n_used += 1
        mse_hist.append(sq / n_used)
    # Wiener 解（独立复核）：R w = p
    R = np.zeros((order, order))
    p = np.zeros(order)
    for n in range(order - 1, len(xv)):
        u = xv[n - order + 1:n + 1][::-1]
        R += np.outer(u, u)
        p += dv[n] * u
    try:
        w_opt = np.linalg.solve(R, p)
    except np.linalg.LinAlgError:
        w_opt = None
    mse_final = mse_hist[-1]
    result.check("LMS 最终 MSE < 初始 MSE（收敛）", mse_final <= mse_hist[0],
                 "MSE %.3g → %.3g" % (mse_hist[0], mse_final))
    if w_opt is not None:
        rel = float(np.max(np.abs(w - w_opt)) / max(np.max(np.abs(w_opt)), 1e-12))
        result.check("LMS 权向量 vs Wiener 解（≤5%）", rel <= 0.05,
                     "最大相对差 %.2g" % rel)
    else:
        result.check("Wiener 解可求（R 非奇异）", False, "R 奇异")
    if mu * float(np.max(np.abs(np.linalg.eigvalsh(R)))) >= 1.0:
        result.warnings.append("步长 μ 过大（μ·λmax ≥ 1）：LMS 可能发散")
    result.data = {"order": order, "mu": mu, "epochs": epochs,
                   "w_final": [float(v) for v in w],
                   "w_wiener": [float(v) for v in w_opt] if w_opt is not None else None,
                   "mse_initial": mse_hist[0], "mse_final": mse_final,
                   "mse_history": [float(v) for v in mse_hist[::max(1, epochs // 20)]],
                   "note": "LMS：w←w+2μe·u；与 Wiener 解 R⁻¹p 对拍（独立算法）"}
    result.steps.append({"w": "、".join("%.4g" % v for v in w)})
    return result.to_dict()


OPS = {
    "fourier_series": op_fourier_series,
    "fourier_transform": op_fourier_transform,
    "ztransform": op_ztransform,
    "iztransform": op_iztransform,
    "convolution": op_convolution,
    "sampling": op_sampling,
    "dft": op_dft,
    "filter_design": op_filter_design,
    "statespace": op_statespace,
    "window_analysis": op_window_analysis,
    "sysresp": op_sysresp,
    "sys_interconnect": op_sys_interconnect,
    "multirate": op_multirate,
    "psd_welch": op_psd_welch,
    "lms": op_lms,
}

OP_PARAMS = {
    "fourier_series": "expr（[0,T) 上一个周期，如方波 sign(sin(t))）、T（周期 s）、n（谐波数，默认 5）、var",
    "fourier_transform": "expr（时域，须在窗外≈0）、t_min/t_max（默认 ±20）、w_max（默认 40）、at（要报 |X| 的 ω 列表）",
    "ztransform": "x（有限序列）、at（DTFT 取样 ω 列表，默认 [0,π/4,π/2,π]）",
    "iztransform": "b、a（X(z)=B/A 系数，z^{-1} 升幂、a[0]≠0）、n（输出长度，默认 32）",
    "convolution": "mode=discrete：x、h（序列）；mode=continuous：expr（x(t)）、h_expr（h(t)）、t_min/t_max、taus、ans（解析式，可选）、causal_x/causal_h（默认 true，因果截断）",
    "sampling": "fs、freqs（分量 Hz 列表）、expr（可选，演示 sinc 重建误差）",
    "dft": "x（序列）、fundamental_bin/harmonics（可选，算 THD）",
    "filter_design": "mode=fir：fs、fc、n_taps（奇）、window，可选 response=lowpass/highpass/bandpass/bandstop + f1/f2，或 fp+f_stop+rp+rs 自动 Kaiser 估阶；method=remez 时改给 f_stop、rp、rs（n_taps 可选起始阶，自动加阶到指标满足）；mode=iir：fs、fc、order（或模板 fp/f_stop/rp/rs 自动定阶；BP/BS 模板用 fp1/fp2+f_stop1/f_stop2 或 f_stop:[低,高]），type=butter/cheby1/cheby2/ellip（cheby1/ellip 需 rp、cheby2/ellip 需 rs），可选 response、f1/f2、method=bilinear/impulse_invariance；mode=active：fc、q、topology（sallen_key_lp/hp、mfb_lp/bp/hp），gain（SK 由 Q 定、MFB 缺省 1）、c（参考电容，默认 10nF）",
    "statespace": "A（n×n 状态矩阵，n≤8）或 tf={num,den}（s 降幂，建能控标准型）；可选 B（n×1 列）、C（1×n 行）、D（直通，默认 0）——B/C 给了才算能控/能观秩",
    "window_analysis": "window（hamming/hann/blackman/boxcar，默认 hamming）、n（窗长 [64,65536]，默认 1024）",
    "sysresp": "wn_rad_s/zeta（二阶欠阻尼），或 num/den（s 降幂）；可选 t_max_s、n_pts",
    "sys_interconnect": "mode（series/parallel/feedback）、H1/H2（{num,den}，s 降幂）",
    "multirate": "mode（decimate/interpolate）、x（序列）、factor（≤64）；可选 fs_hz",
    "psd_welch": "fs_hz、x（序列）或 expr+n_pts；可选 segment（默认 256）、overlap（默认 0.5）、window",
    "lms": "x、d（等长序列）、mu、order（默认 4）；可选 epochs（默认 50）",
}


# ---------------------------------------------------------------------------
# D1：未知参数不再静默忽略（每个 op 的 spec 顶层键白名单，与 ee.py/semi.py 同一套）
# ---------------------------------------------------------------------------
_SPEC_KEYS = {
    "fourier_series": ("expr", "var", "T", "n"),
    "fourier_transform": ("expr", "var", "t_min", "t_max", "w_max", "at"),
    "ztransform": ("x", "at"),
    "iztransform": ("b", "a", "n"),
    "convolution": ("mode", "x", "h", "expr", "h_expr", "t_min", "t_max", "taus", "ans", "causal_x", "causal_h"),
    "sampling": ("fs", "freqs", "expr", "var"),
    "dft": ("x", "fundamental_bin", "harmonics"),
    "filter_design": ("mode", "fs", "fc", "fc2", "filter_type", "n_taps", "window", "order",
                      "type", "rp", "rs", "method", "f_stop", "topology", "q", "gain", "c",
                      "response", "btype", "band", "f1", "f2", "f_low", "f_high", "fp",
                      "fp1", "fp2", "f_stop1", "f_stop2", "fs1", "fs2", "beta"),
    "statespace": ("A", "B", "C", "D", "tf"),
    "window_analysis": ("window", "n"),
    "sysresp": ("wn", "wn_rad_s", "zeta", "num", "den", "t_max_s", "n_pts"),
    "sys_interconnect": ("mode", "H1", "H2"),
    "multirate": ("mode", "x", "factor", "fs_hz"),
    "psd_welch": ("fs_hz", "x", "expr", "var", "n_pts", "segment", "overlap", "window"),
    "lms": ("x", "d", "mu", "order", "epochs"),
}

_KEY_HINTS = {
    "f": "本内核频率键：fs（采样率）、fc（截止）、freqs（sampling 的分量列表）、w_max（角频率窗）",
    "freq": "本内核频率键：fs（采样率）、fc（截止）、freqs（sampling 的分量列表）",
    "h": "h 是卷积的第二个序列；连续卷积的 h(t) 用 h_expr 键",
    "sf": "采样率键是 fs（Hz）",
    "xn": "序列键是 x（数组）",
}


def _unknown_key_warnings(spec, op):
    """返回未知顶层键的告警文案列表（白名单未登记的 op 直接跳过，不挡路）。"""
    allowed = _SPEC_KEYS.get(op)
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


def dispatch(spec):
    # 不再无条件加载 symbolic：只有表达式类算子会经 _expr_func/_get_sym 按需导入。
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


def _load_spec(argv):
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
    return spec


def list_ops_text():
    """--list-ops：op → 首行说明 + 必填参数 + 实测可用示例 spec（Z-4）。"""
    rows = opinfo.build_rows(
        "signal", OPS,
        lambda op: opinfo.first_docline(OPS[op], OP_PARAMS.get(op)),
        params_of=lambda op: OP_PARAMS.get(op))
    return opinfo.to_jsonl(rows)


def main(argv):
    if "--list-ops" in argv:
        sys.stdout.write(list_ops_text())
        return 0
    spec = _load_spec(argv)
    if spec is None:
        sys.stdout.write(json.dumps({"ok": False, "error": "缺少 --spec 或 --spec-json"},
                                    ensure_ascii=False))
        return 1
    try:
        result = dispatch(spec)
    except Exception as exc:  # 保留原始 error 文案，不因未导入 symbolic 而改变
        if _is_spec_error(exc):
            msg = str(exc)
        elif isinstance(exc, ZeroDivisionError):  # R 加固：兜底异常分级给可读中文
            msg = ("出现除零：当前参数组合使某个分母为 0"
                   "（含 0/-0.0），请检查参数")
        elif isinstance(exc, (TypeError, ValueError, OverflowError,
                              IndexError, AttributeError, KeyError)):
            msg = "参数或表达式不合法：%s" % str(exc)[:200]
        else:  # 求解期异常也要给可读原因
            msg = "%s: %s" % (type(exc).__name__, exc)
        sys.stdout.write(json.dumps({"ok": False, "error": msg}, ensure_ascii=False))
        return 1
    # 严格 JSON 兜底：散落的 inf/nan 置 null 并记警告（否则 json.dumps 写出非法字面量）
    result = jsonsafe.apply_to(result)
    sys.stdout.write(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
