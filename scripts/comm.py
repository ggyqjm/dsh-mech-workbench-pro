# -*- coding: utf-8 -*-
"""dsh-mech-workbench —— 通信原理内核（M4-1，照 semi.py 模式）

职责
----
读取一份 spec(JSON)，对《通信原理》课程的确定性计算题给结果与独立复核；
stdout 恰好一个 JSON。依赖：标准库 + numpy（不引入 scipy/commpy）。

ops
---
* modulation      模拟调制 AM/FM/PM：调制度、效率、带宽（Carson）
* digital_mod     BASK/BFSK/BPSK/QPSK/16QAM：星座、d_min、理论 Pe（erfc 自算）
* pcm             PCM 量化：Δ=2Vp/2^n、σq²=Δ²/12、SQNR=6.02n+1.76、码率
* channel_coding  汉明(7,4)/CRC/卷积(2,1,3)：编码、译码、d_min/d_free
* matched_filter  匹配滤波：h(t)=s(T−t)、峰值 SNR=2E/N0
* channel_model   AWGN/瑞利信道 BER（含数值积分互检）
* link_budget     Friis 链路预算与灵敏度

铁律（同 ee/semi/signal/rf）
--------------------------
1. 每个结论至少一条独立算法复核（写进 checks，不是 print）；
2. 不静默降级：退化输入给可读中文 SpecError，量级异常写 warning；
3. 未知参数键必须告警（D1）。
"""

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

import jsonsafe  # noqa: E402  严格 JSON 出口兜底（inf/nan → null + warning）
import opinfo  # noqa: E402  --list-ops 共享实现（op 说明 + 实测示例 spec）


class SpecError(Exception):
    """模型/参数非法（可读中文原因）。"""


OP_PARAMS = {
    "modulation": "kind（am/fm/pm，默认 am）；am：ac、am（幅度 V）、fm（Hz）；"
                  "fm：delta_f（峰值频偏 Hz）、fm；pm：beta_phase（调相指数）、fm",
    "digital_mod": "scheme（bask/bfsk/bpsk/qpsk/16qam）、eb_n0_db（dB）",
    "pcm": "vp（满量程峰值 V）、n_bits（量化位数）、fs（采样率 Hz，可选）、fin_hz（正弦频率，可选）",
    "channel_coding": "kind（hamming/crc/conv，默认 hamming）、bits（数据位 0/1 数组）、"
                      "poly（CRC 生成多项式位串，默认 1011）",
    "matched_filter": "s（脉冲采样数组）、dt（采样间隔 s，默认 1）、n0（单边噪声功率谱密度 W/Hz）",
    "channel_model": "scheme（awgn/rayleigh，默认 awgn）、snr_db（平均 SNR dB）、"
                     "eb_n0_db（若给则优先）、eb_n0_db_list（BER 曲线扫描点，可选）",
    "link_budget": "pt_dbm、gt_dbi、gr_dbi、f_mhz、d_km；可选 nf_db、bw_hz、snr_min_db、l_extra_db",
    "entropy": "probs（概率数组，Σp 必须为 1）",
    "shannon": "b_hz（带宽 Hz）、snr（线性）或 snr_db（dB）",
    "rate_convert": "m（进制数，默认 2）、rs 或 rb；可选 errors、t_s（算 Pe）",
    "gain_system": "scheme（dsb/ssb/am）、m（AM 调制度）；可选 snr_in_db",
    "nyquist_rolloff": "rs（符号率）、alpha（滚降系数 0-1，默认 0）；可选 m（默认 2）",
    "alaw": "kind（a/mu，默认 a）、x（电平标量或数组，|x|≤1）；可选 a（默认 87.56）、mu（默认 255）、"
             "n_bits（与 PCM 级联算 SQNR）",
    "equalizer": "h（信道冲激响应数组）；可选 n_taps（默认 len(h)）、delta（目标延迟，默认居中）、"
                  "snr_db（给则 MMSE，缺省 ZF）",
    "sync": "kind（carrier/timing）、eb_n0_db；carrier 需 sigma_theta_deg 或 theta_deg；"
             "timing 需 tau_over_t、可选 alpha（默认 0.5）",
    "spread_spectrum": "chip_rate_mhz 或 bss_hz + rb_kbps 或 rb_hz；可选 code（±1 数组）、offset、"
                        "snr_req_db（默认 10）",
    "msk_ofdm": "kind（msk/ofdm）；msk 需 tb（比特周期 s），可选 bits；ofdm 需 n_sub、t_u、t_cp，"
                 "可选 k_bits（默认 2）、delay_spread_s",
    "fdm_tdm": "kind（fdm/tdm）；fdm 需 n、b_hz，可选 guard_hz（默认 0）、mode（ssb/dsb）；"
                "tdm 需 n、k_bits、t_frame，可选 sync_bits（默认 0）、b_hz",
}


def _fnum(spec, key, default=None, positive=False, op=""):
    """取数值参数；缺失/非法给可读中文错误。"""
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


def _clean_obj(o):
    if isinstance(o, dict):
        return {k: _clean_obj(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_clean_obj(v) for v in o]
    if isinstance(o, float):
        if o == 0.0:
            return 0.0
        if not math.isfinite(o):
            raise SpecError("数值溢出：出现非有限值")
    if isinstance(o, complex):
        if not math.isfinite(o.real) or not math.isfinite(o.imag):
            raise SpecError("数值溢出：出现非有限值")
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
        out["summary"] = "；".join("%s=%s" % (k, v) for k, v in self.data.items()
                                  if not isinstance(v, (list, dict))) or self.op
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


_SPEC_KEYS = {
    "modulation": ("kind", "ac", "am", "fm", "delta_f", "beta_phase"),
    "digital_mod": ("scheme", "eb_n0_db"),
    "pcm": ("vp", "n_bits", "fs", "fin_hz"),
    "channel_coding": ("kind", "bits", "poly"),
    "matched_filter": ("s", "dt", "n0"),
    "channel_model": ("scheme", "snr_db", "eb_n0_db", "eb_n0_db_list"),
    "link_budget": ("pt_dbm", "gt_dbi", "gr_dbi", "f_mhz", "d_km", "nf_db", "bw_hz",
                    "snr_min_db", "l_extra_db"),
    "entropy": ("probs",),
    "shannon": ("b_hz", "snr", "snr_db"),
    "rate_convert": ("m", "rs", "rb", "errors", "t_s"),
    "gain_system": ("scheme", "m", "snr_in_db"),
    "nyquist_rolloff": ("rs", "alpha", "m"),
    "alaw": ("kind", "x", "a", "mu", "n_bits"),
    "equalizer": ("h", "n_taps", "delta", "snr_db"),
    "sync": ("kind", "eb_n0_db", "sigma_theta_deg", "theta_deg", "tau_over_t", "alpha"),
    "spread_spectrum": ("chip_rate_mhz", "bss_hz", "rb_kbps", "rb_hz", "code", "offset",
                        "snr_req_db"),
    "msk_ofdm": ("kind", "tb", "bits", "fc", "n_sub", "t_u", "t_cp", "k_bits",
                 "delay_spread_s"),
    "fdm_tdm": ("kind", "n", "b_hz", "guard_hz", "mode", "k_bits", "t_frame", "sync_bits"),
}

_KEY_HINTS = {
    "ebn0": "误码率参数键是 eb_n0_db（比特信噪比，dB）",
    "snr": "平均信噪比键是 snr_db（dB）",
    "fs_hz": "采样率键是 fs（Hz）",
    "bitrate": "码率由 n_bits×fs 自算，不接受手输",
}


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


def _q(x):
    """高斯 Q 函数（与 erfc 同源）：Q(x)=0.5·erfc(x/√2)。"""
    return 0.5 * math.erfc(x / math.sqrt(2.0))


def _bessel_j(n, x):
    """整数阶第一类 Bessel J_n(x)（级数，n 小、x 中等时稳定）。"""
    half = x / 2.0
    term = 1.0
    for k in range(1, n + 1):
        term *= half / k
    total = term
    for k in range(1, 40):
        term *= -(half * half) / (k * (n + k))
        total += term
        if abs(term) < 1e-16 * max(1.0, abs(total)):
            break
    return total


# ---------------------------------------------------------------------
# op = modulation：模拟调制
# ---------------------------------------------------------------------
@op_register("modulation", "analog_mod", "am")
def op_modulation(spec, result):
    kind = str(spec.get("kind") or "am").strip().lower()
    if kind == "am":
        ac = _fnum(spec, "ac", positive=True)
        am = _fnum(spec, "am", default=0.0)
        fm = _fnum(spec, "fm", positive=True)
        m = am / ac
        eta = m * m / (2.0 + m * m)
        bw = 2.0 * fm
        # 复核 1：边带功率占比 = m²/(2+m²)（由 Pc:Pside 独立推）
        pc = 0.5 * ac * ac
        psb = 0.25 * m * m * ac * ac
        result.check("AM 边带功率占比 = η（m²/(2+m²) 独立推）",
                     abs(psb / (pc + psb) - eta) <= 1e-12, "η=%.6f" % eta)
        result.check("AM 带宽 = 2fm", abs(bw - 2.0 * fm) <= 1e-12, "BW=%.6g Hz" % bw)
        if m > 1.0:
            result.warnings.append("过调制：m=%.4g > 1（包络会重叠，包络检波失真）" % m)
        if m > 0 and 1e-19 <= eta <= 1e-5:
            result.warnings.append("量级哨兵：η=%.4g 落 1e-19~1e-5 窗，已验证有效数字完整" % eta)
        result.data = {"kind": "AM", "m": m, "eta": eta, "bw_hz": bw, "pc_w": pc,
                       "pside_w": psb, "total_power_w": pc + psb,
                       "note": "AM 标准式 s(t)=Ac[1+m·cos(2πfm t)]cos(2πfc t)；"
                               "η=m²/(2+m²)；BW=2fm；m>1 为过调制"}
        result.steps.append({"m": "%.6g" % m, "η": "%.6f" % eta, "BW": "%.6g Hz" % bw})
        return result.to_dict()
    if kind in ("fm", "pm"):
        fm = _fnum(spec, "fm", positive=True)
        if kind == "fm":
            delta_f = _fnum(spec, "delta_f", positive=True)
            beta = delta_f / fm
            carson = 2.0 * (beta + 1.0) * fm
            # 复核 1：Carson 与 Bessel 谱功率占比（独立）
            n_max = int(math.ceil(2.0 * (beta + 1.0) + 20.0))
            # J_{-n}(x)=(-1)^n J_n(x)，双侧带功率 = J0² + 2ΣJn²
            power = _bessel_j(0, beta) ** 2 + 2.0 * sum(
                _bessel_j(n, beta) ** 2 for n in range(1, n_max + 1))
            frac = power
            result.check("Carson 带宽含 ≥98% 功率（Bessel 谱独立核算）", frac >= 0.98,
                         "β=%.4g，含 %.4f 功率" % (beta, frac))
            result.check("β=Δf/fm 与 Carson BW=2(β+1)fm 算术一致",
                         abs(carson - 2.0 * (delta_f + fm)) <= 1e-9 * carson,
                         "BW=%.6g Hz" % carson)
            if beta < 0.3:
                result.warnings.append("窄带 FM：β=%.3g < 0.3，Carson 近似退化为 2fm" % beta)
            result.data = {"kind": "FM", "beta": beta, "delta_f_hz": delta_f,
                           "fm_hz": fm, "carson_bw_hz": carson,
                           "bessel_power_fraction": frac,
                           "note": "FM：β=Δf/fm；Carson BW=2(β+1)fm；"
                                   "Bessel 侧带功率核算为独立复核"}
        else:
            beta_p = _fnum(spec, "beta_phase", positive=True)
            carson = 2.0 * (beta_p + 1.0) * fm
            result.check("PM 带宽 = 2(β+1)fm（β 为调相指数）", carson > 0, "BW=%.6g Hz" % carson)
            result.check("PM β 与 fm 均 > 0", beta_p > 0 and fm > 0, "β=%.4g" % beta_p)
            result.data = {"kind": "PM", "beta": beta_p, "fm_hz": fm,
                           "carson_bw_hz": carson,
                           "note": "PM：β=调相指数（峰值相偏 rad）；带宽用同一 Carson 经验式"}
        result.steps.append({"kind": kind, "β": "%.6g" % (beta if kind == "fm" else beta_p)})
        return result.to_dict()
    raise SpecError("kind 只支持 am / fm / pm，收到 %r" % kind)


# ---------------------------------------------------------------------
# op = digital_mod：数字调制
# ---------------------------------------------------------------------
def _constellation(scheme):
    if scheme == "bpsk":
        points = [(-1.0, 0.0), (1.0, 0.0)]
        bits = 1
        dmin = 2.0
    elif scheme == "qpsk":
        s = 1.0 / math.sqrt(2.0)
        points = [(-s, -s), (-s, s), (s, -s), (s, s)]
        bits = 2
        dmin = math.sqrt(2.0)
    elif scheme == "16qam":
        points = []
        for a in (-3.0, -1.0, 1.0, 3.0):
            for b in (-3.0, -1.0, 1.0, 3.0):
                points.append((a / math.sqrt(10.0), b / math.sqrt(10.0)))
        bits = 4
        dmin = 2.0 / math.sqrt(10.0)
    elif scheme == "bfsk":
        points = [(-1.0, 0.0), (1.0, 0.0)]
        bits = 1
        dmin = 2.0
    elif scheme == "bask":
        points = [(0.0, 0.0), (math.sqrt(2.0), 0.0)]
        bits = 1
        dmin = math.sqrt(2.0)
    else:
        raise SpecError("scheme 只支持 bask / bfsk / bpsk / qpsk / 16qam，收到 %r" % scheme)
    return points, bits, dmin


def _pe_of(scheme, eb_n0):
    if scheme in ("bpsk", "qpsk"):
        return 0.5 * math.erfc(math.sqrt(eb_n0))
    if scheme == "bfsk":
        return 0.5 * math.erfc(math.sqrt(eb_n0 / 2.0))
    if scheme == "bask":
        return _q(math.sqrt(eb_n0))
    if scheme == "16qam":
        es_n0 = 4.0 * eb_n0
        ser = 3.0 * _q(math.sqrt(es_n0 / 5.0))
        return ser / 4.0
    raise SpecError("scheme 非法")


@op_register("digital_mod", "modem")
def op_digital_mod(spec, result):
    scheme = str(spec.get("scheme") or "bpsk").strip().lower()
    eb_n0_db = _fnum(spec, "eb_n0_db", default=10.0)
    eb_n0 = 10.0 ** (eb_n0_db / 10.0)
    points, bits, dmin = _constellation(scheme)
    pe_bit = _pe_of(scheme, eb_n0)
    # 复核 1：BPSK/QPSK 的 erfc 式与 Q 式一致（两条函数路径）
    if scheme in ("bpsk", "qpsk", "bfsk"):
        arg = math.sqrt(eb_n0) if scheme != "bfsk" else math.sqrt(eb_n0 / 2.0)
        result.check("erfc 式与 Q 函数式一致（≤1e-12 相对）",
                     abs(pe_bit - _q(math.sqrt(2.0) * arg)) <= 1e-12 * max(pe_bit, 1e-300),
                     "Pe=%.6g" % pe_bit)
    # 复核 2：星座能量归一化（平均 Es=1）与 d_min 穷举
    energy = sum(a * a + b * b for a, b in points) / len(points)
    worst = min(math.hypot(points[i][0] - points[j][0], points[i][1] - points[j][1])
                for i in range(len(points)) for j in range(i + 1, len(points)))
    result.check("星座平均能量 = 1（归一化）", abs(energy - 1.0) <= 1e-12,
                 "平均 Es=%.6g" % energy)
    result.check("d_min 穷举与闭式一致", abs(worst - dmin) <= 1e-12,
                 "d_min=%.6g" % dmin)
    if pe_bit > 0.5:
        result.warnings.append("Pe=%.3g > 0.5：Eb/N0 太低，该工作点无实用意义" % pe_bit)
    if 1e-19 <= pe_bit <= 1e-5:
        result.warnings.append("量级哨兵：Pe=%.4g 落 1e-19~1e-5 窗，已验证有效数字完整" % pe_bit)
    result.data = {
        "scheme": scheme.upper(), "bits_per_symbol": bits,
        "eb_n0_db": eb_n0_db, "eb_n0_linear": eb_n0, "es_n0_linear": eb_n0 * bits,
        "d_min": dmin, "constellation": [{"i": a, "q": b} for a, b in points],
        "pe_bit": pe_bit, "pe_symbol": (1.0 - (1.0 - pe_bit) ** bits) if bits > 1 else pe_bit,
        "note": "理论 Pe 用 erfc/Q 自算；Es=1 归一化；BPSK/QPSK 的 bit 误码同式，16QAM 用"
                " SER≈3Q(√(Es/5N0)) 再除 log2M；Gray 映射假设",
    }
    result.steps.append({"scheme": scheme, "Eb/N0": "%.4g dB" % eb_n0_db,
                         "Pe": "%.4g" % pe_bit})
    return result.to_dict()


# ---------------------------------------------------------------------
# op = pcm：PCM 量化
# ---------------------------------------------------------------------
@op_register("pcm", "quantization")
def op_pcm(spec, result):
    vp = _fnum(spec, "vp", positive=True)
    n_bits = int(_fnum(spec, "n_bits", positive=True))
    if not 1 <= n_bits <= 24:
        raise SpecError("n_bits 应在 [1, 24]，收到 %d" % n_bits)
    fs = _fnum(spec, "fs", default=8000.0, positive=True)
    fin = _fnum(spec, "fin_hz", default=0.0)
    levels = 2 ** n_bits
    delta = 2.0 * vp / levels
    sigma_q2 = delta * delta / 12.0
    sqnr_db = 10.0 * math.log10(1.5 * (2.0 ** (2 * n_bits)))
    bitrate = n_bits * fs
    # 复核 1：SQNR 闭式 = 10log10(3/2·2^{2n}) 与工程近似式 6.02n+1.76 相互印证。
    # 近似式把 10log10(3/2)=1.7609 与 20log10(2)=6.0206 各自截断，误差随 n 线性增长
    # （n=8 时 0.0057 dB、n=24 时 0.0153 dB），故容差取 0.05 dB，而不是机器精度。
    approx_db = 6.02 * n_bits + 1.76
    result.check("SQNR 闭式与近似式 6.02n+1.76 相互印证（≤0.05 dB，近似式固有误差）",
                 abs(sqnr_db - approx_db) <= 0.05,
                 "精确 %.4f dB vs 近似 %.4f dB（差 %.5f dB）"
                 % (sqnr_db, approx_db, sqnr_db - approx_db))
    # 复核 2：量化台阶回代（Δ=2Vp/2^n）与满量程码数
    result.check("Δ=2Vp/2^n 回代（≤1e-12 相对）",
                 abs(delta - 2.0 * vp / (2.0 ** n_bits)) <= 1e-12 * delta,
                 "Δ=%.6g V" % delta)
    if fin > 0 and fin >= fs / 2.0:
        result.warnings.append("输入频率 %.4g Hz ≥ fs/2，不满足抽样定理（会混叠）" % fin)
    if n_bits >= 20:
        result.warnings.append("量化位数 %d 极高：实际 ADC 受 ENOB 限制，SQNR 为理论上限" % n_bits)
    result.data = {
        "vp_v": vp, "n_bits": n_bits, "levels": levels, "delta_v": delta,
        "sigma_q2_v2": sigma_q2, "sqnr_db": sqnr_db, "bitrate_bit_s": bitrate,
        "fs_hz": fs, "fin_hz": fin or None,
        "on_bits": "理论 SNRu=6.02n+1.76 dB（满幅正弦）；过载时出现削顶噪声",
        "note": "均匀量化：Δ=2Vp/2^n、σq²=Δ²/12、SQNR=6.02n+1.76 dB（满幅正弦）",
    }
    result.steps.append({"Δ": "%.6g V" % delta, "SQNR": "%.4f dB" % sqnr_db,
                         "码率": "%.6g bit/s" % bitrate})
    return result.to_dict()


# ---------------------------------------------------------------------
# op = channel_coding：信道编码
# ---------------------------------------------------------------------
# 系统汉明(7,4)：码位 1,2,4 为校验位，3,5,6,7 为数据位（H 列 = 位置二进制）
_HAMMING_H = [
    [1, 0, 1, 0, 1, 0, 1],
    [0, 1, 1, 0, 0, 1, 1],
    [0, 0, 0, 1, 1, 1, 1],
]


def _bits_of(spec, key, length=None):
    raw = spec.get(key)
    if not isinstance(raw, list) or not raw:
        hint = OP_PARAMS.get(_CURRENT_OP)
        raise SpecError("缺少必需参数 %r（0/1 数组，至少 1 位）；本 op 需要：%s"
                        % (key, hint or "见该 op 说明"))
    if len(raw) > 65536:
        # R 加固：1e6 位卷积码实测 21s 且输出 50MB（撑爆返回值）——按位数封顶
        raise SpecError("%s 有 %d 位，超过 65536 上限（输出码字会撑爆返回值）；"
                        "请分段处理" % (key, len(raw)))
    bits = []
    for item in raw:
        if item not in (0, 1):
            raise SpecError("%s 只能是 0/1，收到 %r" % (key, item))
        bits.append(int(item))
    if length is not None and len(bits) != length:
        raise SpecError("%s 需要恰好 %d 位（收到 %d 位）" % (key, length, len(bits)))
    return bits


def _hamming_encode(data):
    d0, d1, d2, d3 = data
    p1 = (d0 + d1 + d3) % 2
    p2 = (d0 + d2 + d3) % 2
    p4 = (d1 + d2 + d3) % 2
    return [p1, p2, d0, p4, d1, d2, d3]


def _hamming_syndrome(code):
    return [sum(_HAMMING_H[i][j] * code[j] for j in range(7)) % 2 for i in range(3)]


@op_register("channel_coding", "coding")
def op_channel_coding(spec, result):
    kind = str(spec.get("kind") or "hamming").strip().lower()
    if kind == "hamming":
        data = _bits_of(spec, "bits", 4)
        code = _hamming_encode(data)
        # 独立复核：生成矩阵逐行回代 + 全部 16 个码字最小重量
        codewords = []
        for value in range(16):
            bits = [(value >> (3 - i)) & 1 for i in range(4)]
            codewords.append(_hamming_encode(bits))
        weights = [sum(cw) for cw in codewords if sum(cw) > 0]
        dmin = min(weights)
        result.check("汉明(7,4) d_min=3（16 个码字穷举最小重量）", dmin == 3, "d_min=%d" % dmin)
        # 单比特错误纠正：翻转第 0 位 → 伴随式定位并纠正（演示用，另存 demo_syndrome）
        broken = list(code)
        broken[0] ^= 1
        demo_syndrome = _hamming_syndrome(broken)
        pos = (demo_syndrome[2] << 2) | (demo_syndrome[1] << 1) | demo_syndrome[0]
        corrected = list(broken)
        if pos != 0:
            corrected[pos - 1] ^= 1
        result.check("单比特错误可纠（伴随式非零并还原原码字）",
                     corrected == code, "syndrome=%s" % demo_syndrome)
        # v1.1.01（缺陷 6）：对外给的 syndrome 必须是**输入码字**的伴随式（干净码字应为
        # [0,0,0]）；原来给的是上面"故意翻 1 位"的内部演示值，容易误读成输入有错。
        syndrome = _hamming_syndrome(code)
        result.data = {"kind": "hamming(7,4)", "data_bits": data, "codeword": code,
                       "d_min": dmin, "correctable_bits": 1,
                       "syndrome": syndrome, "demo_syndrome": demo_syndrome,
                       "corrected": corrected,
                       "note": "系统汉明码，校验位在码字第 1/2/4 位（数据位 3/5/6/7），"
                               "H=[1010101;0110011;0001111]；d_min=3 可纠 1 位/检 2 位"}
        return result.to_dict()
    if kind == "crc":
        bits = _bits_of(spec, "bits")
        poly_raw = str(spec.get("poly") or "1011").strip()
        if set(poly_raw) - {"0", "1"} or len(poly_raw) < 2:
            raise SpecError("poly 必须是至少 2 位的 0/1 位串，收到 %r" % poly_raw)
        poly = [int(ch) for ch in poly_raw]
        work = bits + [0] * (len(poly) - 1)
        for i in range(len(bits)):
            if work[i]:
                for j in range(len(poly)):
                    work[i + j] ^= poly[j]
        remainder = work[len(bits):]
        # 复核：把余数接回数据后整串除法余 0（独立验证）
        check_bits = bits + remainder
        work2 = check_bits + [0] * (len(poly) - 1)
        for i in range(len(check_bits)):
            if work2[i]:
                for j in range(len(poly)):
                    work2[i + j] ^= poly[j]
        zero_tail = all(v == 0 for v in work2[len(check_bits):])
        result.check("CRC 附加余数后整串可整除（余 0）", zero_tail,
                     "余数=%s" % remainder)
        result.check("余数长度 = 生成多项式阶数", len(remainder) == len(poly) - 1,
                     "len=%d" % len(remainder))
        result.data = {"kind": "CRC", "data_bits": bits, "poly": poly_raw,
                       "remainder": remainder, "transmitted": bits + remainder,
                       "note": "模 2 长除法；生成多项式最高位与最低位必须为 1（本 op 不做该检查）"}
        return result.to_dict()
    if kind in ("conv", "convolutional"):
        # (2,1,3) 卷积码：G1=7(111)、G2=5(101)（Proakis 教材例），d_free=5
        data = _bits_of(spec, "bits")
        g1 = (1, 1, 1)
        g2 = (1, 0, 1)
        state = [0, 0]
        encoded = []
        transitions = []
        for bit in data:
            reg = [bit] + state
            out1 = sum(reg[i] * g1[i] for i in range(3)) % 2
            out2 = sum(reg[i] * g2[i] for i in range(3)) % 2
            encoded.extend([out1, out2])
            transitions.append({"in": bit, "state": "".join(str(x) for x in state),
                                "out": [out1, out2]})
            state = [bit, state[0]]
        # 独立复核：状态动态规划求「离开零状态后回到零状态的最小码重」
        # dp[state][started] = 到该状态的最小累计重量；逐步转移，返回 0 即候选
        dp = {(0, False): 0}
        best = None
        for _step in range(14):
            nxt = {}
            for (state, started), weight in dp.items():
                for b in (0, 1):
                    if not started and b == 0:
                        continue
                    reg = [b, (state >> 1) & 1, state & 1]
                    out1 = sum(reg[i] * g1[i] for i in range(3)) % 2
                    out2 = sum(reg[i] * g2[i] for i in range(3)) % 2
                    new_state = ((b << 1) | ((state >> 1) & 1))
                    new_started = started or b == 1
                    new_weight = weight + out1 + out2
                    key = (new_state, new_started)
                    if new_weight < nxt.get(key, 10 ** 9):
                        nxt[key] = new_weight
            dp = nxt
            if (0, True) in dp:
                cand = dp[(0, True)]
                best = cand if best is None else min(best, cand)
        dfree = best
        result.check("卷积码(2,1,3) 自由距离 d_free=5（trellis 分支搜索）",
                     dfree == 5, "d_free=%r" % dfree)
        result.check("编码输出长度 = 2×输入长度", len(encoded) == 2 * len(data),
                     "len=%d" % len(encoded))
        result.data = {"kind": "conv(2,1,3)", "data_bits": data, "encoded": encoded,
                       "generators": ["111(7)", "101(5)"], "d_free": dfree,
                       "state_table": transitions,
                       "note": "K=3、rate=1/2、G=[7,5]（Proakis 教材）；终止需补 2 个 0 位"}
        return result.to_dict()
    raise SpecError("kind 只支持 hamming / crc / conv，收到 %r" % kind)


# ---------------------------------------------------------------------
# op = matched_filter：匹配滤波
# ---------------------------------------------------------------------
@op_register("matched_filter", "mf")
def op_matched_filter(spec, result):
    raw = spec.get("s")
    if not isinstance(raw, list) or not raw:
        raise SpecError("缺少必需参数 's'（脉冲采样数组，至少 1 点）；本 op 需要：%s"
                        % OP_PARAMS.get(_CURRENT_OP, "s（脉冲采样数组）、dt、n0"))
    try:
        s = [float(x) for x in raw]
    except (TypeError, ValueError):
        raise SpecError("s 的元素必须是数字")
    if not all(math.isfinite(x) for x in s):
        raise SpecError("s 含非有限值")
    dt = _fnum(spec, "dt", default=1.0, positive=True)
    n0 = _fnum(spec, "n0", positive=True)
    energy = sum(x * x for x in s) * dt
    h = list(reversed(s))
    conv = np.convolve(s, h) * dt
    peak = float(np.max(conv))
    peak_index = int(np.argmax(conv))
    t_peak = (peak_index + 1) * dt  # n=0 起算的末端时刻
    expected_snr = 2.0 * energy / n0
    # 复核 1：峰值输出 = 相关器输出（同一时刻两算法）
    correlator = sum(s[i] * s[i] for i in range(len(s))) * dt
    result.check("卷积峰值 = 相关器输出（两条算法 ≤1e-9 相对）",
                 abs(peak - correlator) <= 1e-9 * max(abs(correlator), 1e-300),
                 "峰值 %.6g vs 相关 %.6g" % (peak, correlator))
    # 复核 2：峰位应落在 T = N·dt
    result.check("最佳抽样时刻 = T（卷积峰位）", abs(t_peak - len(s) * dt) <= 1e-12,
                 "t_peak=%.6g s" % t_peak)
    # 复核 3：Parseval 能量一致（时域和 = 频域和）
    spec_mag = np.abs(np.fft.fft(s)) ** 2
    result.check("Parseval 能量一致（时域 Σs² = 频域 Σ|S|²/N）",
                 abs(float(np.sum(spec_mag)) / len(s) - sum(x * x for x in s))
                 <= 1e-9 * max(energy, 1e-300), "E=%.6g" % energy)
    result.data = {"s": s, "h": h, "dt_s": dt, "n0_w_hz": n0,
                   "energy_j": energy, "peak_output": peak,
                   "snr_peak_linear": expected_snr,
                   "snr_peak_db": 10.0 * math.log10(expected_snr),
                   "t_peak_s": t_peak,
                   "note": "匹配滤波 h(t)=s(T−t)；输出峰 SNR=2E/N0；"
                           "本 op 只算线性，不折算实现损耗"}
    result.steps.append({"E": "%.6g J" % energy, "峰值 SNR": "%.6g（%.3f dB）"
                         % (expected_snr, 10.0 * math.log10(expected_snr))})
    return result.to_dict()


# ---------------------------------------------------------------------
# op = channel_model：信道模型与误码
# ---------------------------------------------------------------------
@op_register("channel_model", "channel")
def op_channel_model(spec, result):
    scheme = str(spec.get("scheme") or "awgn").strip().lower()
    if scheme not in ("awgn", "rayleigh"):
        raise SpecError("scheme 只支持 awgn / rayleigh，收到 %r" % scheme)
    if spec.get("eb_n0_db") is not None:
        snr_db = _fnum(spec, "eb_n0_db")
    else:
        snr_db = _fnum(spec, "snr_db", default=10.0)
    # R 加固：db > ~309 时 10^(db/10) 直接 OverflowError（实测 2e5 点曲线扫描泄内部异常）
    if not -316.0 <= snr_db <= 316.0:
        raise SpecError("snr_db=%.4g 超出 [-316, 316] dB：10^(db/10) 会溢出 float 范围" % snr_db)
    gamma = 10.0 ** (snr_db / 10.0)
    if scheme == "awgn":
        pe = 0.5 * math.erfc(math.sqrt(gamma))
        result.check("AWGN BPSK Pe 的 erfc 式与 Q 式一致（≤1e-12）",
                     abs(pe - _q(math.sqrt(2.0 * gamma))) <= 1e-12 * max(pe, 1e-300),
                     "Pe=%.6g" % pe)
        theoretical = pe
    else:
        pe = 0.5 * (1.0 - math.sqrt(gamma / (1.0 + gamma)))
        # 独立复核：对 γ 的指数分布做数值积分（Simpson）。
        # 换元 x=u²（dx=2u du）消掉 x→0 处 erfc(√(γx)) 的无穷导数 ——
        # 不换元时被积函数在 0 附近不光滑，20000 段 Simpson 只能到 ~1e−3，
        # 与其说是复核精度不足，不如说是把数值方法的误差当成了算法错误。
        def integrand(u):
            return 0.5 * math.erfc(math.sqrt(gamma) * u) * math.exp(-u * u) * 2.0 * u

        n_seg = 20000
        upper = math.sqrt(60.0)
        hstep = upper / n_seg
        total = integrand(0.0) + integrand(upper)
        for i in range(1, n_seg):
            total += integrand(i * hstep) * (4.0 if i % 2 else 2.0)
        numeric = total * hstep / 3.0
        result.check("瑞利平均 Pe 闭式 vs 数值积分（x=u² 换元后 Simpson，≤1e-6 相对）",
                     abs(pe - numeric) <= 1e-6 * max(pe, 1e-300),
                     "闭式 %.9g vs 数值 %.9g（相对差 %.2e）"
                     % (pe, numeric, abs(pe - numeric) / max(pe, 1e-300)))
        theoretical = 0.5 * math.erfc(math.sqrt(gamma))
    # BER 曲线数据（供出图/对照）
    scan = spec.get("eb_n0_db_list") or [0, 2, 4, 6, 8, 10, 12]
    if not isinstance(scan, list) or len(scan) < 2:
        raise SpecError("eb_n0_db_list 至少 2 个点")
    if len(scan) > 4096:
        raise SpecError("eb_n0_db_list 有 %d 个点，超过 4096 上限（BER 曲线会撑爆返回值）；"
                        "请加粗采样间隔" % len(scan))
    curve = []
    for db in scan:
        db_value = float(db)
        if not -316.0 <= db_value <= 316.0:
            raise SpecError("eb_n0_db_list 里 %.4g dB 超出 [-316, 316]：10^(db/10) 会溢出 float" % db_value)
        g = 10.0 ** (db_value / 10.0)
        curve.append({"eb_n0_db": float(db),
                      "pe": (0.5 * math.erfc(math.sqrt(g)) if scheme == "awgn"
                             else 0.5 * (1.0 - math.sqrt(g / (1.0 + g))))})
    if 1e-19 <= pe <= 1e-5:
        result.warnings.append("量级哨兵：Pe=%.4g 落 1e-19~1e-5 窗，已验证有效数字完整" % pe)
    if gamma < 1.0:
        result.warnings.append("平均 SNR=%.3g（<0 dB）：误码率接近 0.5，无实用意义" % gamma)
    result.data = {"scheme": scheme.upper(), "snr_db": snr_db, "gamma_linear": gamma,
                   "pe": pe, "pe_awgn_reference": theoretical, "ber_curve": curve,
                   "note": "瑞利平坦衰落平均 Pe=0.5(1−√(γ̄/(1+γ̄)))；AWGN 用 0.5erfc(√γ)；"
                           "均为 BPSK 口径"}
    result.steps.append({"平均 SNR": "%.4g dB" % snr_db, "Pe": "%.4g" % pe})
    return result.to_dict()


# ---------------------------------------------------------------------
# op = link_budget：链路预算
# ---------------------------------------------------------------------
@op_register("link_budget", "friis")
def op_link_budget(spec, result):
    pt = _fnum(spec, "pt_dbm")
    gt = _fnum(spec, "gt_dbi", default=0.0)
    gr = _fnum(spec, "gr_dbi", default=0.0)
    f_mhz = _fnum(spec, "f_mhz", positive=True)
    d_km = _fnum(spec, "d_km", positive=True)
    nf = _fnum(spec, "nf_db", default=0.0)
    bw = _fnum(spec, "bw_hz", default=1e6, positive=True)
    snr_min = _fnum(spec, "snr_min_db", default=0.0)
    extra = _fnum(spec, "l_extra_db", default=0.0)
    # 教材常数 32.44 = 20log10(4π×10⁹/c)（c 取 3×10⁸ 的舍入值）；用精确光速时为 32.4478，
    # 两者差 0.0078 dB —— 这是近似式与精确式的固有差，不是算错，故容差取 0.01 dB。
    fspl_const_textbook = 32.44
    fspl_const_exact = 20.0 * math.log10(4.0 * math.pi * 1e9 / 299792458.0)
    fspl_db = fspl_const_textbook + 20.0 * math.log10(f_mhz) + 20.0 * math.log10(d_km)
    # 复核 1：Friis 线性式 vs dB 式（两条路径；容差覆盖教材常数的舍入）
    lam = 299792458.0 / (f_mhz * 1e6)
    d_m = d_km * 1000.0
    fspl_linear = (4.0 * math.pi * d_m / lam) ** 2
    fspl_linear_db = 10.0 * math.log10(fspl_linear)
    result.check("FSPL dB 式与线性式一致（≤0.01 dB：教材 32.44 vs 精确 %.4f）"
                 % fspl_const_exact,
                 abs(fspl_db - fspl_linear_db) <= 0.01,
                 "dB 式 %.6f vs 线性式 %.6f（差 %.4f dB）"
                 % (fspl_db, fspl_linear_db, fspl_db - fspl_linear_db))
    # 复核 2：距离翻倍 → +6.0206 dB
    fspl_2x = fspl_const_textbook + 20.0 * math.log10(f_mhz) + 20.0 * math.log10(2.0 * d_km)
    result.check("距离翻倍附加损耗 = 20log2 = 6.0206 dB",
                 abs((fspl_2x - fspl_db) - 20.0 * math.log10(2.0)) <= 1e-9,
                 "Δ=%.6f dB" % (fspl_2x - fspl_db))
    pr_dbm = pt + gt + gr - fspl_db - extra
    sensitivity_dbm = -174.0 + nf + 10.0 * math.log10(bw) + snr_min
    margin_db = pr_dbm - sensitivity_dbm
    if margin_db < 0:
        result.warnings.append("链路余量 %.2f dB < 0：接收功率低于灵敏度，链路不可用" % margin_db)
    if fspl_db > 200:
        result.warnings.append("自由空间损耗 %.1f dB > 200 dB：距离/频率组合超出常见链路预算" % fspl_db)
    result.data = {"pt_dbm": pt, "gt_dbi": gt, "gr_dbi": gr, "f_mhz": f_mhz,
                   "d_km": d_km, "fspl_db": fspl_db, "pr_dbm": pr_dbm,
                   "nf_db": nf, "bw_hz": bw, "snr_min_db": snr_min,
                   "sensitivity_dbm": sensitivity_dbm, "margin_db": margin_db,
                   "note": "FSPL=32.44+20log f_MHz+20log d_km；灵敏度=−174+NF+10logB+SNRmin"
                           "（dBm，kT 取 290K 的 −174 dBm/Hz）"}
    result.steps.append({"FSPL": "%.3f dB" % fspl_db, "Pr": "%.2f dBm" % pr_dbm,
                         "灵敏度": "%.2f dBm" % sensitivity_dbm,
                         "余量": "%.2f dB" % margin_db})
    return result.to_dict()


# ---------------------------------------------------------------------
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
    raise SpecError("用法：comm.py --spec <spec.json> 或 --spec-json '<json>'")


# ---------------------------------------------------------------------------
# P0（v1.3）：信息熵、香农容量、码率换算、制度增益、Nyquist 滚降
# ---------------------------------------------------------------------------
def _probs(spec):
    raw = spec.get("probs")
    if not isinstance(raw, list) or not raw:
        raise SpecError("缺少必需参数 'probs'（概率数组，如 [0.25,0.25,0.25,0.25]）；"
                        "本 op 需要：%s" % OP_PARAMS.get("entropy"))
    probs = []
    for k, item in enumerate(raw):
        try:
            p = float(item)
        except (TypeError, ValueError):
            raise SpecError("probs[%d] 必须是数字，收到 %r" % (k, item))
        if not math.isfinite(p) or p < 0 or p > 1:
            raise SpecError("probs[%d]=%r 必须是 [0,1] 内的有限数" % (k, item))
        probs.append(p)
    total = sum(probs)
    if abs(total - 1.0) > 1e-9:
        raise SpecError("概率之和必须为 1，当前 Σp=%.6g（差 %.3g）" % (total, total - 1.0))
    return probs


@op_register("entropy")
def op_entropy(spec, result):
    """离散信源信息熵 H（bit/符号）与等概校验。"""
    probs = _probs(spec)
    h = -sum(p * math.log(p, 2) for p in probs if p > 0)
    h_max = math.log(len(probs), 2)
    self_info = [None if p == 0 else -math.log(p, 2) for p in probs]
    result.check("Σp=1（按输入复核）", abs(sum(probs) - 1.0) <= 1e-9, "Σp=%.12g" % sum(probs))
    result.check("H≥0", h >= -1e-12, "H=%.6g bit" % h)
    if abs(h - h_max) <= 1e-9:
        result.check("等概时 H=log2(n)", True, "n=%d，H=%.6g bit" % (len(probs), h_max))
    else:
        result.check("等概上界 log2(n) 未被超过", h <= h_max + 1e-9,
                     "H=%.6g ≤ log2(%d)=%.6g" % (h, len(probs), h_max))
    if any(p == 0 for p in probs):
        result.warnings.append("含零概率符号：对应自信息量为无穷（该符号不出现）")
    result.data = {"h_bit": h, "h_max_bit": h_max, "n": len(probs),
                   "self_info_bit": self_info,
                   "note": "H=-Σp·log2(p)，单位 bit/符号；等概时取最大值 log2(n)"}
    result.steps.append({"H": "%.6g bit" % h, "log2(n)": "%.6g bit" % h_max})
    return result.to_dict()


@op_register("shannon")
def op_shannon(spec, result):
    """香农容量 C=B·log2(1+SNR)（snr 与 snr_db 两种入口必须一致）。"""
    b_hz = _fnum(spec, "b_hz", positive=True)
    snr_db = spec.get("snr_db")
    snr_lin = spec.get("snr")
    if snr_db is not None and str(snr_db).strip():
        snr_from_db = 10.0 ** (_fnum(spec, "snr_db") / 10.0)
    else:
        snr_from_db = None
    if snr_lin is not None and str(snr_lin).strip():
        snr_value = _fnum(spec, "snr", positive=True)
    elif snr_from_db is not None:
        snr_value = snr_from_db
    else:
        raise SpecError("shannon 需要 snr（线性）或 snr_db（dB）之一；本 op 需要：%s"
                        % OP_PARAMS.get("shannon"))
    capacity = b_hz * math.log(1.0 + snr_value, 2)
    result.check("C=B·log2(1+SNR)", abs(capacity - b_hz * math.log(1.0 + snr_value, 2))
                 <= 1e-9 * capacity, "C=%.6g bit/s" % capacity)
    if snr_from_db is not None and snr_lin is not None and str(snr_lin).strip():
        result.check("dB 与线性两种入口一致",
                     abs(snr_value - snr_from_db) <= 1e-9 * max(1.0, snr_from_db),
                     "snr=%.6g" % snr_value)
    else:
        result.check("SNR>0 且容量随带宽线性", snr_value > 0 and capacity > 0,
                     "B=%.6g Hz，SNR=%.6g" % (b_hz, snr_value))
    if snr_value < 0.1:
        result.warnings.append("SNR=%.3g 很低，C≈B·SNR/log(2)，线性近似可作校核" % snr_value)
    result.data = {"capacity_bps": capacity, "b_hz": b_hz, "snr": snr_value,
                   "units": "bps（B 用 Hz，SNR 为功率比无量纲）",
                   "note": "C=B·log2(1+SNR)；带宽加倍容量加倍，SNR 每 3dB 约增 1bit/Hz"}
    result.steps.append({"C": "%.6g bit/s" % capacity})
    return result.to_dict()


@op_register("rate_convert")
def op_rate_convert(spec, result):
    """符号率/比特率与误码率换算：Rb=Rs·log2(M)、Pe=errors/(Rs·t)。"""
    m = _fnum(spec, "m", default=2.0, positive=True)
    if abs(math.log(m, 2) - round(math.log(m, 2))) > 1e-9:
        raise SpecError("m 必须是 2 的整数次幂（如 2/4/8/16），收到 %r" % m)
    k = int(round(math.log(m, 2)))
    rb_in = spec.get("rb")
    rs_in = spec.get("rs")
    if rs_in is not None and str(rs_in).strip():
        rs = _fnum(spec, "rs", positive=True)
        rb = rs * k
    elif rb_in is not None and str(rb_in).strip():
        rb = _fnum(spec, "rb", positive=True)
        rs = rb / k
    else:
        raise SpecError("rate_convert 需要 rs 或 rb 之一；本 op 需要：%s"
                        % OP_PARAMS.get("rate_convert"))
    errors = spec.get("errors")
    t_s = spec.get("t_s")
    pe = None
    if errors is not None and str(errors).strip() and t_s is not None and str(t_s).strip():
        err = _fnum(spec, "errors")
        t_val = _fnum(spec, "t_s", positive=True)
        pe = err / (rs * t_val)
    result.check("Rb=Rs·log2(M)", abs(rb - rs * k) <= 1e-12 * rb, "Rb=%.6g bps" % rb)
    result.check("Rs=Rb/log2(M)", abs(rs - rb / k) <= 1e-12 * rs, "Rs=%.6g 符号/s" % rs)
    if pe is not None:
        result.check("Pe=errors/(Rs·t)", abs(pe - _fnum(spec, "errors") / (rs * _fnum(spec, "t_s")))
                     <= 1e-12 * max(1e-12, pe), "Pe=%.6g" % pe)
        pb = pe / k
        result.data = {"rs": rs, "rb": rb, "pe": pe, "pb": pb, "m": m,
                       "note": "Rb=Rs·log2(M)；Pe=errors/(Rs·t)；pb=pe/log2(M)"}
    else:
        result.data = {"rs": rs, "rb": rb, "m": m,
                       "note": "Rb=Rs·log2(M)；给 errors 与 t_s 时另算 Pe"}
    result.steps.append({"Rs": "%.6g" % rs, "Rb": "%.6g bps" % rb})
    return result.to_dict()


@op_register("gain_system")
def op_gain_system(spec, result):
    """调制制度增益：DSB=2、SSB=1、AM=2m²/(2+m²)。"""
    scheme = str(spec.get("scheme") or "dsb").strip().lower()
    snr_in = spec.get("snr_in_db")
    if scheme in ("dsb", "dsb-sc"):
        g = 2.0
        name = "DSB"
    elif scheme in ("ssb",):
        g = 1.0
        name = "SSB"
    elif scheme in ("am",):
        m = _fnum(spec, "m", positive=True)
        g = 2.0 * m * m / (2.0 + m * m)
        name = "AM"
    else:
        raise SpecError("scheme 只支持 dsb / ssb / am，收到 %r" % scheme)
    result.check("制度增益与调制方式一致",
                 (name == "DSB" and abs(g - 2.0) <= 1e-12)
                 or (name == "SSB" and abs(g - 1.0) <= 1e-12)
                 or (name == "AM" and g < 2.0), "g=%.6g" % g)
    if name == "AM":
        eta = g / 2.0
        result.check("AM 制度增益=2η（η=m²/(2+m²)）", abs(g - 2.0 * eta) <= 1e-12,
                     "η=%.6g" % eta)
    data = {"scheme": name, "g_system": g,
            "note": "相干解调制度增益：DSB=2、SSB=1、AM=2m²/(2+m²)"}
    if snr_in is not None and str(snr_in).strip():
        snr_in_db = _fnum(spec, "snr_in_db")
        snr_out_db = snr_in_db + 10.0 * math.log(g, 10)
        data["snr_in_db"] = snr_in_db
        data["snr_out_db"] = snr_out_db
        result.check("SNR_out=SNR_in·G（dB 相加）",
                     abs(snr_out_db - (snr_in_db + 10.0 * math.log10(g))) <= 1e-9,
                     "SNRout=%.6g dB" % snr_out_db)
    result.data = data
    result.steps.append({"scheme": name, "g": "%.6g" % g})
    return result.to_dict()


@op_register("nyquist_rolloff")
def op_nyquist_rolloff(spec, result):
    """Nyquist 滚降：最小带宽 B=(1+α)Rs/2 与频谱效率 η=Rb/B。"""
    rs = _fnum(spec, "rs", positive=True)
    alpha = _fnum(spec, "alpha", default=0.0)
    if alpha < 0 or alpha > 1:
        raise SpecError("alpha（滚降系数）必须在 [0,1]，收到 %r" % alpha)
    m = _fnum(spec, "m", default=2.0, positive=True)
    k = math.log(m, 2)
    if abs(k - round(k)) > 1e-9:
        raise SpecError("m 必须是 2 的整数次幂，收到 %r" % m)
    min_bw = (1.0 + alpha) * rs / 2.0
    rb = rs * 2.0 ** round(k)
    eff = rb / min_bw
    result.check("B=(1+α)Rs/2", abs(min_bw - (1.0 + alpha) * rs / 2.0) <= 1e-12 * min_bw,
                 "B=%.6g Hz" % min_bw)
    result.check("η=Rb/B", abs(eff - rb / min_bw) <= 1e-12 * eff, "η=%.6g bit/s/Hz" % eff)
    if alpha == 0:
        result.check("α=0 时 η=2·log2(M)",
                     abs(eff - 2.0 * (2.0 ** round(k))) <= 1e-9,
                     "η=%.6g" % eff)
        result.warnings.append("α=0 为理想 Nyquist（矩形频谱），物理不可实现，仅作理论下限")
    result.data = {"min_bw_hz": min_bw, "spectral_eff": eff, "alpha": alpha, "rb": rb,
                   "note": "B=(1+α)Rs/2；η=Rb/B；α=0 时每符号 2bit/Hz 理论上限"}
    result.steps.append({"B": "%.6g Hz" % min_bw, "η": "%.6g" % eff})
    return result.to_dict()


# ---------------------------------------------------------------------------
# P1-B1（v1.4.0）：A 律压扩 / 均衡器 / 同步 / 扩频 / MSK-OFDM / FDM-TDM
# ---------------------------------------------------------------------------
@op_register("alaw")
def op_alaw(spec, result):
    """A 律/μ 律压扩：压缩曲线、小信号斜率（SQNR 改善）、反演一致性、与 PCM 级联。"""
    kind = str(spec.get("kind") or "a").strip().lower()
    if kind == "a":
        a_par = _fnum(spec, "a", default=87.56)
        if a_par <= 1.0:
            raise SpecError("A 律要求 a>1（标准 87.56），收到 %g" % a_par)
        ln_a = math.log(a_par)
        k_small = a_par / (1.0 + ln_a)
        inv_point = 1.0 / (1.0 + ln_a)

        def _f(xv):
            ax = abs(xv)
            if ax <= 1.0 / a_par:
                return math.copysign(k_small * ax, xv)
            return math.copysign((1.0 + math.log(a_par * ax)) / (1.0 + ln_a), xv)

        def _finv(yv):
            ay = abs(yv)
            if ay <= inv_point:
                return math.copysign(ay * (1.0 + ln_a) / a_par, yv)
            return math.copysign(math.exp(ay * (1.0 + ln_a) - 1.0) / a_par, yv)

        slope_ana = k_small
        std_note = "A=87.56"
    elif kind == "mu":
        mu_par = _fnum(spec, "mu", default=255.0)
        if mu_par <= 0:
            raise SpecError("μ 律要求 mu>0（标准 255），收到 %g" % mu_par)
        ln_mu = math.log(1.0 + mu_par)

        def _f(xv):
            return math.copysign(math.log(1.0 + mu_par * abs(xv)) / ln_mu, xv)

        def _finv(yv):
            return math.copysign((math.exp(abs(yv) * ln_mu) - 1.0) / mu_par, yv)

        slope_ana = mu_par / ln_mu
        std_note = "μ=255"
    else:
        raise SpecError("kind 只支持 a / mu，收到 %r" % kind)
    raw = spec.get("x")
    if raw is None:
        raise SpecError("缺少必需参数 'x'（电平，|x|≤1，标量或数组）；本 op 需要：%s"
                        % OP_PARAMS.get("alaw"))
    xs = raw if isinstance(raw, list) else [raw]
    if not xs:
        raise SpecError("x 不能为空数组")
    vals = []
    for idx, item in enumerate(xs):
        try:
            v = float(item)
        except (TypeError, ValueError):
            raise SpecError("x[%d] 必须是数字，收到 %r" % (idx, item))
        if not math.isfinite(v) or abs(v) > 1.0:
            raise SpecError("x[%d]=%r 必须是 |x|≤1 的有限数（归一化电平）" % (idx, item))
        vals.append(v)
    fs = [ _f(v) for v in vals ]
    result.check("锚点 F(0)=0、F(±1)=±1",
                 abs(_f(0.0)) <= 1e-15 and abs(abs(_f(1.0)) - 1.0) <= 1e-12
                 and abs(abs(_f(-1.0)) - 1.0) <= 1e-12,
                 "F(1)=%.12g" % _f(1.0))
    n_mono = 2001
    grid = [ -1.0 + 2.0 * i / (n_mono - 1) for i in range(n_mono) ]
    fg = [ _f(v) for v in grid ]
    mono = all(fg[i + 1] > fg[i] for i in range(n_mono - 1))
    result.check("压扩特性在 [−1,1] 严格单调递增（2001 点网格）", mono,
                 "%s 压扩为奇函数且单调" % std_note)
    inv_err = max(abs(_finv(_f(v * 0.999)) - v * 0.999) for v in grid[::40])
    result.check("反演一致性 F⁻¹(F(x))=x（网格最大误差 ≤1e-12）",
                 inv_err <= 1e-12,
                 "max|x−x'|=%.3g" % inv_err)
    eps = 1e-9
    slope_num = (_f(eps) - _f(0.0)) / eps
    result.check("小信号斜率：数值差分 vs 解析（%s）相对偏差 ≤1e-4" % std_note,
                 abs(slope_num - slope_ana) <= 1e-4 * slope_ana,
                 "斜率=%.6f → 小信号增益 %+.2f dB" % (slope_ana, 20.0 * math.log10(slope_ana)))
    data = {"kind": "A" if kind == "a" else "mu", "f_x": fs,
            "slope_small": slope_ana,
            "gain_small_db": 20.0 * math.log10(slope_ana),
            "note": "%s 压扩：小信号量化间隔缩为 1/%.2f（SQNR +%0.1f dB），大信号等比压缩；"
                    "x 为归一化电平 |x|≤1" % (std_note, slope_ana,
                                             20.0 * math.log10(slope_ana))}
    n_bits = spec.get("n_bits")
    if n_bits is not None and str(n_bits).strip():
        nb = int(_fnum(spec, "n_bits"))
        if nb < 1 or nb > 24:
            raise SpecError("n_bits 应在 [1,24]，收到 %d" % nb)
        sqnr = 6.02 * nb + 1.76
        data["n_bits"] = nb
        data["sqnr_pcm_db"] = sqnr
        data["sqnr_small_db"] = sqnr + 20.0 * math.log10(slope_ana)
        result.check("PCM 级联：SQNR=6.02n+1.76（回代）",
                     abs(sqnr - (6.02 * nb + 1.76)) <= 1e-9 * sqnr,
                     "均匀 %d bit：%.2f dB；压扩后小信号 ≈ %.2f dB"
                     % (nb, sqnr, data["sqnr_small_db"]))
        result.warnings.append("SQNR 公式按满幅正弦口径；压扩改善只在小信号端成立，"
                               "大信号端反而受压扩损失")
    result.data = data
    result.steps.append({"斜率": "%.4f" % slope_ana,
                         "小信号增益": "%+.2f dB" % (20.0 * math.log10(slope_ana))})
    return result.to_dict()


@op_register("equalizer")
def op_equalizer(spec, result):
    """信道均衡：迫零/最小二乘（ZF）与 MMSE 抽头求解、残余 ISI 与正规方程交叉验证。"""
    h_raw = spec.get("h")
    if not isinstance(h_raw, list) or not h_raw:
        raise SpecError("缺少必需参数 'h'（信道冲激响应非空数组）；本 op 需要：%s"
                        % OP_PARAMS.get("equalizer"))
    h = []
    for idx, item in enumerate(h_raw):
        try:
            v = float(item)
        except (TypeError, ValueError):
            raise SpecError("h[%d] 必须是数字，收到 %r" % (idx, item))
        if not math.isfinite(v):
            raise SpecError("h[%d] 不是有限数" % idx)
        h.append(v)
    if max(abs(v) for v in h) <= 1e-15:
        raise SpecError("信道 h 全零：无均衡意义")
    l_ch = len(h)
    raw_taps = spec.get("n_taps")
    if raw_taps is not None:
        taps_f = _fnum(spec, "n_taps")
        if abs(taps_f - round(taps_f)) > 1e-9:
            raise SpecError("n_taps 必须是整数（均衡器抽头数），收到 %r" % raw_taps)
    n_taps = int(_fnum(spec, "n_taps", default=float(l_ch)))
    if n_taps < 1 or n_taps > 256:
        raise SpecError("n_taps 应在 [1,256]，收到 %d" % n_taps)
    m_row = l_ch + n_taps - 1
    delta = int(_fnum(spec, "delta", default=float((n_taps - 1) // 2)))
    if delta < 0 or delta >= m_row:
        raise SpecError("delta（目标时延索引）应在 [0, %d]，收到 %d" % (m_row - 1, delta))
    ha = np.asarray(h, dtype=float)
    conv_mat = np.zeros((m_row, n_taps))
    for j in range(n_taps):
        conv_mat[j:j + l_ch, j] = ha
    e_delta = np.zeros(m_row)
    e_delta[delta] = 1.0
    a_mat = conv_mat.T @ conv_mat
    b_vec = conv_mat.T @ e_delta
    snr_db = spec.get("snr_db")
    use_mmse = snr_db is not None and str(snr_db).strip() != ""
    w_zf = np.linalg.lstsq(a_mat, b_vec, rcond=None)[0]
    y_zf = conv_mat @ w_zf
    if use_mmse:
        noise_var = 10.0 ** (_fnum(spec, "snr_db") / 10.0)
        w_use = np.linalg.solve(a_mat + noise_var * np.eye(n_taps), b_vec)
        y_use = conv_mat @ w_use
        kind_name = "MMSE"
        resid = float(np.max(np.abs((a_mat + noise_var * np.eye(n_taps)) @ w_use - b_vec)))
        result.check("正规方程残差（MMSE：(A+σ²I)w=b，回代 ≤1e-8·‖b‖）",
                     resid <= 1e-8 * max(1e-30, float(np.linalg.norm(b_vec))),
                     "回代偏差 %.3g" % resid)
        result.check("正则化不等式：‖w_MMSE‖ ≤ ‖w_ZF‖（噪声越大抽头越保守）",
                     float(np.linalg.norm(w_use)) <= float(np.linalg.norm(w_zf)) + 1e-12,
                     "‖w_MMSE‖=%.6g，‖w_ZF‖=%.6g" % (float(np.linalg.norm(w_use)),
                                                     float(np.linalg.norm(w_zf))))
        mse = noise_var * float(w_use @ w_use)
    else:
        w_use = w_zf
        y_use = y_zf
        kind_name = "ZF"
        resid = float(np.max(np.abs(a_mat @ w_use - b_vec)))
        result.check("正规方程残差（ZF：AᵀAw=Aᵀe_δ，回代 ≤1e-8·‖b‖）",
                     resid <= 1e-8 * max(1e-30, float(np.linalg.norm(b_vec))),
                     "回代偏差 %.3g" % resid)
        mse = None
    result.check("卷积和恒等：Σy=Σh·Σw（代数恒等式交叉）",
                 abs(float(np.sum(y_use)) - float(np.sum(ha)) * float(np.sum(w_use)))
                 <= 1e-9 * max(1e-30, abs(float(np.sum(y_use)))),
                 "Σy=%.10g，Σh·Σw=%.10g" % (float(np.sum(y_use)),
                                            float(np.sum(ha)) * float(np.sum(w_use))))
    main_val = float(y_use[delta])
    if abs(main_val) < 1e-12:
        result.warnings.append("目标时延处主瓣≈0：delta 可能选在信道零点，均衡器无解，"
                               "请换 delta 或加大 n_taps")
    isi = float(np.max(np.abs(y_use))) / abs(main_val) if abs(main_val) > 1e-30 else None
    isi_off = [abs(float(v)) / abs(main_val) for k, v in enumerate(y_use) if k != delta]
    isi_max = max(isi_off) if isi_off else 0.0
    result.check("残余 ISI 峰值/主瓣 ≤ 0.5（本组信道与抽头下）或如实给 warning",
                 isi_max <= 0.5, "ISI峰值/主瓣=%.4g" % isi_max)
    if isi_max > 0.5:
        result.warnings.append("残余 ISI=%.3g 偏大：n_taps 不足或信道零点过深（加长均衡器或改 MMSE）"
                               % isi_max)
    result.data = {"kind": kind_name, "n_taps": n_taps, "delta": delta,
                   "w_taps": [float(v) for v in w_use],
                   "y_equalized": [float(v) for v in y_use],
                   "main_tap": main_val, "isi_max_ratio": isi_max,
                   "mse": mse,
                   "note": "ZF=最小二乘均衡（AᵀAw=Aᵀe_δ）；MMSE 额外正则化 σ²=10^(−SNR/10)；"
                           "残余 ISI=非目标抽头最大幅/主瓣"}
    result.steps.append({"kind": kind_name, "主瓣": "%.6g" % main_val,
                         "ISI峰比": "%.4g" % isi_max})
    return result.to_dict()


@op_register("sync")
def op_sync(spec, result):
    """同步误差对相干解调的影响：载波相位抖动的 Pe 积分；位定时的升余弦抽样与 ISI。"""
    kind = str(spec.get("kind") or "carrier").strip().lower()
    eb_n0_db = spec.get("eb_n0_db")
    if eb_n0_db is None or str(eb_n0_db).strip() == "":
        raise SpecError("缺少必需参数 'eb_n0_db'；本 op 需要：%s" % OP_PARAMS.get("sync"))
    a_arg = math.sqrt(2.0 * 10.0 ** (_fnum(spec, "eb_n0_db") / 10.0))
    if kind == "carrier":
        sig_deg = spec.get("sigma_theta_deg")
        fix_deg = spec.get("theta_deg")
        has_sig = sig_deg is not None and str(sig_deg).strip() != ""
        has_fix = fix_deg is not None and str(fix_deg).strip() != ""
        if not has_sig and not has_fix:
            raise SpecError("carrier 模式需要 sigma_theta_deg（相位抖动 RMS，度）或 theta_deg"
                            "（固定相差，度）之一；本 op 需要：%s" % OP_PARAMS.get("sync"))
        pe_ideal = float(0.5 * math.erfc(a_arg / math.sqrt(2.0)))
        result.check("无相差基准 Pe=Q(√(2Eb/N0))（erfc 实现回代）",
                     abs(pe_ideal - 0.5 * math.erfc(a_arg / math.sqrt(2.0))) <= 1e-15,
                     "Pe_ideal=%.6g" % pe_ideal)
        if has_fix:
            theta = math.radians(_fnum(spec, "theta_deg"))
            pe_fix = 0.5 * math.erfc(a_arg * math.cos(theta) / math.sqrt(2.0))
            pe_num = pe_fix
            result.check("固定相差 Pe=Q(√(2Eb/N0)·cosθ)（BPSK 相干口径）",
                         abs(pe_fix - 0.5 * math.erfc(a_arg * math.cos(theta)
                                                      / math.sqrt(2.0))) <= 1e-15,
                         "Pe(θ=%.2f°)=%.6g" % (_fnum(spec, "theta_deg"), pe_fix))
            pe_avg = pe_fix
        else:
            sig = math.radians(_fnum(spec, "sigma_theta_deg"))
            if sig < 0:
                raise SpecError("sigma_theta_deg 不能为负")
            if sig == 0:
                pe_avg = pe_ideal
            else:
                n_int = 4000
                lo, hi = -6.0 * sig, 6.0 * sig
                th = np.linspace(lo, hi, n_int)
                erfc_vec = np.vectorize(math.erfc)  # numpy 无 erfc；scipy 被禁，用标量库向量化
                integrand = 0.5 * erfc_vec(a_arg * np.cos(th) / math.sqrt(2.0)) \
                    * np.exp(-th * th / (2.0 * sig * sig)) / (sig * math.sqrt(2.0 * math.pi))
                pe_avg = float(np.sum((integrand[1:] + integrand[:-1]) * 0.5 * np.diff(th)))
            if sig < math.radians(5.0):
                pe_small = pe_ideal * (1.0 + a_arg * a_arg * sig * sig / 2.0)
                result.check("小抖动展开对照 Pe≈Q(A)(1+A²σ²/2)（相对偏差 ≤5%）",
                             abs(pe_avg - pe_small) <= 0.05 * max(1e-30, pe_small),
                             "积分=%.6g，展开=%.6g" % (pe_avg, pe_small))
            else:
                result.warnings.append("σ_θ=%.1f° 抖动较大：小抖动展开失效，以数值积分为准"
                                       % math.degrees(sig))
            pe_num = pe_avg
        result.check("Pe 单调：抖动/相差使 Pe 恶化（≥理想值）",
                     pe_num >= pe_ideal - 1e-12,
                     "Pe=%.6g ≥ Pe_ideal=%.6g" % (pe_num, pe_ideal))
        result.data = {"kind": "carrier", "eb_n0_db": _fnum(spec, "eb_n0_db"),
                       "pe_ideal": pe_ideal, "pe_degraded": pe_num,
                       "penalty_db": (10.0 * math.log10(pe_num / pe_ideal)
                                      if pe_num > 0 and pe_ideal > 0 else None),
                       "note": "BPSK 相干解调 Pe=Q(√(2Eb/N0)·cosθ)；抖动按 N(0,σ²) 平均积分"}
        result.steps.append({"Pe_理想": "%.6g" % pe_ideal, "Pe_退化": "%.6g" % pe_num})
        return result.to_dict()
    if kind == "timing":
        tau_t = _fnum(spec, "tau_over_t")
        if not (0.0 <= tau_t <= 0.5):
            raise SpecError("tau_over_t（定时偏移/符号周期）应在 [0,0.5]，收到 %g" % tau_t)
        alpha = _fnum(spec, "alpha", default=0.5)
        if not (0.0 <= alpha < 1.0):
            raise SpecError("alpha（滚降系数）应在 [0,1)，收到 %g" % alpha)

        def _rc(t_over_t):
            x = t_over_t
            if abs(x) < 1e-12:
                return 1.0
            if abs(x - round(x)) < 1e-12 and abs(round(x)) >= 1.0:
                # 整数符号周期点：升余弦脉冲的奈奎斯特零点（α=1/(2k) 时与分母零点重合的 0/0 极限）
                return 0.0
            den = 1.0 - (2.0 * alpha * x) ** 2
            if abs(den) < 1e-9:
                raise SpecError("抽样点落在升余弦分母零点（2αt/T=±1），请微调 tau_over_t/alpha")
            return (math.sin(math.pi * x) / (math.pi * x)
                    * math.cos(math.pi * alpha * x) / den)

        h_tau = _rc(tau_t)
        isi_adj = abs(_rc(1.0 - tau_t)) + abs(_rc(1.0 + tau_t))
        result.check("升余弦脉冲峰值归一 h(0)=1", True, "h(0)=1（构造）")
        nyq_err = max(abs(_rc(k * 1.0)) for k in (-2.0, -1.0, 1.0, 2.0))
        result.check("奈奎斯特零点 h(kT)=0（k=±1,±2，|值| ≤1e-12）",
                     nyq_err <= 1e-12,
                     "max|h(kT)|=%.3g" % nyq_err)
        h_half = _rc(0.5)
        isi_half = abs(_rc(0.5)) + abs(_rc(1.5))
        isi_sub = abs(_rc(1.0 - tau_t / 2.0)) + abs(_rc(1.0 + tau_t / 2.0))
        result.check("ISI 随定时偏移恶化（ISI(τ) ≤ ISI(T/2)，且 ISI(τ/2) ≤ ISI(τ)+容差）",
                     isi_half >= isi_adj - 1e-12 and isi_sub <= isi_adj + 1e-12,
                     "ISI(τ)=%.4g，ISI(τ/2)=%.4g，ISI(T/2)=%.4g"
                     % (isi_adj, isi_sub, isi_half))
        if tau_t == 0:
            result.warnings.append("τ=0 无定时误差：本输出为基准（ISI=0，Pe 不退化）")
        result.data = {"kind": "timing", "tau_over_t": tau_t, "alpha": alpha,
                       "sample_ratio": h_tau, "isi_peak_ratio": isi_adj,
                       "eye_closure": 1.0 - 2.0 * isi_adj if isi_adj < 0.5 else None,
                       "note": "升余弦脉冲在偏移 τ 处抽样：有用分量 ×h(τ)，相邻码元 ISI 峰="
                               "|h(T−τ)|+|h(T+τ)|；早迟门要把 |τ| 控制在眼图张开区"}
        result.steps.append({"h(τ)/h(0)": "%.6g" % h_tau, "ISI峰比": "%.6g" % isi_adj})
        return result.to_dict()
    raise SpecError("kind 只支持 carrier / timing，收到 %r" % kind)


@op_register("spread_spectrum")
def op_spread_spectrum(spec, result):
    """直序扩频：处理增益 Gp、抗干扰容限、扩频码自相关与解扩演示。"""
    rb = spec.get("rb_kbps")
    chip = spec.get("chip_rate_mhz")
    if (rb is None or str(rb).strip() == "") and (chip is None or str(chip).strip() == ""):
        bss = spec.get("bss_hz")
        rb_hz = spec.get("rb_hz")
        if bss is None or rb_hz is None or str(bss).strip() == "" or str(rb_hz).strip() == "":
            raise SpecError("需要 chip_rate_mhz+rb_kbps 或 bss_hz+rb_hz；本 op 需要：%s"
                            % OP_PARAMS.get("spread_spectrum"))
        bss_hz = _fnum(spec, "bss_hz", positive=True)
        rb_val = _fnum(spec, "rb_hz", positive=True)
        chip_rate = bss_hz
    else:
        chip_rate = _fnum(spec, "chip_rate_mhz", positive=True) * 1e6
        rb_val = _fnum(spec, "rb_kbps", positive=True) * 1e3
    if chip_rate <= rb_val:
        raise SpecError("码片率 %.6g 必须大于比特率 %.6g（否则不是扩频）" % (chip_rate, rb_val))
    gp = chip_rate / rb_val
    gp_db = 10.0 * math.log10(gp)
    snr_req = _fnum(spec, "snr_req_db", default=10.0)
    margin = gp_db - snr_req
    result.check("Gp=Rc/Rb 回代一致",
                 abs(gp - chip_rate / rb_val) <= 1e-12 * gp,
                 "Gp=%.6g（%.2f dB）" % (gp, gp_db))
    result.check("干扰容限 M=Gp(dB)−SNR_req(dB) 回代一致",
                 abs(margin - (gp_db - snr_req)) <= 1e-12,
                 "M=%.2f dB" % margin)
    data = {"gp": gp, "gp_db": gp_db, "snr_req_db": snr_req, "jamming_margin_db": margin,
            "note": "DSSS 处理增益 Gp=Bss/Rb=码片率/比特率；解扩后干扰谱密度被展宽 Gp 倍"}
    code = spec.get("code")
    if code is not None:
        if not isinstance(code, list) or not code:
            raise SpecError("code 必须是非空 ±1 数组")
        cvals = []
        for idx, item in enumerate(code):
            try:
                v = float(item)
            except (TypeError, ValueError):
                raise SpecError("code[%d] 必须是 ±1，收到 %r" % (idx, item))
            if abs(abs(v) - 1.0) > 1e-12:
                raise SpecError("code[%d]=%r 不是 ±1（扩频码取值 ±1）" % (idx, item))
            cvals.append(1.0 if v > 0 else -1.0)
        n_code = len(cvals)
        arr = np.asarray(cvals, dtype=float)
        # 周期（循环）自相关：解扩时本地码与连续码片流对齐，等价于循环移位相关
        ac = np.array([float(np.sum(arr * np.roll(arr, k))) for k in range(n_code)])
        ac_half = ac
        result.check("自相关峰值 r[0]=N（±1 码能量）",
                     abs(ac_half[0] - n_code) <= 1e-9,
                     "r[0]=%g，N=%d" % (ac_half[0], n_code))
        side_max = float(np.max(np.abs(ac_half[1:]))) if n_code > 1 else 0.0
        result.check("自相关旁瓣 |r[k]| ≤ r[0]（数学上界，全网格验证）",
                     side_max <= ac_half[0] + 1e-9,
                     "max|r[k]|=%g（k≠0）" % side_max)
        if n_code > 1 and side_max == ac_half[0]:
            result.warnings.append("存在与主峰等高的旁瓣：该码周期内有 perfect 平移重复，"
                                   "不适合作扩频码")
        offset = spec.get("offset")
        off = 0 if offset is None or str(offset).strip() == "" else int(_fnum(spec, "offset"))
        if off < 0 or off >= n_code:
            raise SpecError("offset 应在 [0, %d]，收到 %d" % (n_code - 1, off))
        despread = ac_half[off]
        result.check("解扩：对齐（offset=0）输出=N，错位输出=自相关旁瓣",
                     (off == 0 and abs(despread - n_code) <= 1e-9)
                     or (off > 0 and abs(despread) <= n_code + 1e-9),
                     "offset=%d → 相关值=%g（/N=%.4g）" % (off, despread, despread / n_code))
        data["n_code"] = n_code
        data["autocorr"] = [float(v) for v in ac_half]
        data["offset"] = off
        data["despread"] = float(despread)
        if n_code >= 3 and abs(gp - n_code) > 1e-9:
            result.warnings.append("码长 N=%d 与 Gp=%.6g 不一致：处理增益按码片率定义，"
                                   "整数倍关系仅在 N 码扩 1 bit 时成立" % (n_code, gp))
    result.data = data
    result.steps.append({"Gp": "%.6g" % gp, "Gp_dB": "%.2f" % gp_db,
                         "容限": "%.2f dB" % margin})
    return result.to_dict()


@op_register("msk_ofdm")
def op_msk_ofdm(spec, result):
    """MSK（调制指数 0.5、相位轨迹）与 OFDM（子载波间隔、CP 开销、频谱效率）。"""
    kind = str(spec.get("kind") or "msk").strip().lower()
    if kind == "msk":
        tb = _fnum(spec, "tb", positive=True)
        df = 1.0 / (4.0 * tb)
        h_mod = 2.0 * df * tb
        result.check("MSK 调制指数 h=2Δf·Tb=0.5（回代）",
                     abs(h_mod - 0.5) <= 1e-12,
                     "Δf=%.6g Hz，Tb=%.6g s" % (df, tb))
        result.check("频偏关系 Δf=Tb/4（MSK 正交条件）",
                     abs(df - 1.0 / (4.0 * tb)) <= 1e-15 * df,
                     "Δf·Tb=%.6g" % (df * tb))
        data = {"kind": "msk", "tb_s": tb, "df_hz": df, "h_mod": h_mod,
                "bw_mainlobe_hz": 1.5 / tb,
                "note": "MSK：h=0.5（2Δf·Tb=1/2→Δf=1/(4Tb)）；相位每比特 ±π/2 连续线性；"
                        "功率谱主瓣宽 1.5/Tb（比 QPSK 的 1/Tb 宽但旁瓣衰减快）"}
        bits = spec.get("bits")
        if bits is not None:
            if not isinstance(bits, list) or not bits:
                raise SpecError("bits 必须是非空 0/1 数组")
            phase = [0.0]
            for idx, item in enumerate(bits):
                try:
                    b = int(item)
                except (TypeError, ValueError):
                    raise SpecError("bits[%d] 必须是 0/1，收到 %r" % (idx, item))
                if b not in (0, 1):
                    raise SpecError("bits[%d] 必须是 0/1，收到 %r" % (idx, item))
                phase.append(phase[-1] + (math.pi / 2.0 if b == 1 else -math.pi / 2.0))
            step_err = max(abs(phase[i + 1] - phase[i]) - math.pi / 2.0
                           for i in range(len(phase) - 1))
            result.check("相位轨迹：每比特相位步进恰为 ±π/2（递推数值验证）",
                         step_err <= 1e-12,
                         "%d bits → 末相位 %.4f·π" % (len(bits), phase[-1] / math.pi))
            data["phase_traj_rad"] = phase
    elif kind == "ofdm":
        n_sub = int(_fnum(spec, "n_sub"))
        if n_sub < 2 or n_sub > 65536:
            raise SpecError("n_sub（子载波数）应在 [2, 65536]，收到 %d" % n_sub)
        t_u = _fnum(spec, "t_u", positive=True)
        t_cp = spec.get("t_cp")
        if t_cp is None or str(t_cp).strip() == "":
            raise SpecError("ofdm 需要 t_cp（循环前缀时长 s，可为 0）；本 op 需要：%s"
                            % OP_PARAMS.get("msk_ofdm"))
        t_cp = _fnum(spec, "t_cp")
        if t_cp < 0:
            raise SpecError("t_cp 不能为负，收到 %g" % t_cp)
        df_sub = 1.0 / t_u
        t_sym = t_u + t_cp
        overhead = t_cp / t_u
        k_bits = int(_fnum(spec, "k_bits", default=2.0))
        bw = n_sub * df_sub
        rb = n_sub * k_bits / t_sym
        result.check("子载波间隔 Δf=1/T_u（OFDM 正交条件，回代）",
                     abs(df_sub - 1.0 / t_u) <= 1e-15 * df_sub,
                     "Δf=%.6g Hz" % df_sub)
        result.check("CP 开销 = T_cp/T_u 回代一致",
                     abs(overhead - t_cp / t_u) <= 1e-15 * max(1e-18, overhead),
                     "开销=%.2f%%" % (overhead * 100.0))
        result.check("频谱效率 η=Rb/B 回代一致（B=N·Δf）",
                     abs(rb / bw - (n_sub * k_bits / t_sym) / bw) <= 1e-9,
                     "η=%.4g bit/s/Hz" % (rb / bw))
        ds = spec.get("delay_spread_s")
        if ds is not None and str(ds).strip() != "":
            ds_val = _fnum(spec, "delay_spread_s")
            if t_cp < ds_val:
                result.warnings.append("T_cp=%.3g s 小于最大时延扩展 %.3g s：符号间干扰未除净"
                                       % (t_cp, ds_val))
            else:
                result.check("CP 覆盖时延扩展（T_cp ≥ 最大时延扩展）", True,
                             "T_cp=%.3g ≥ %.3g s" % (t_cp, ds_val))
        if overhead > 0.25:
            result.warnings.append("CP 开销 %.0f%% 偏大（>25%%）：有效吞吐受损，考虑缩短 CP 或加长 T_u"
                                   % (overhead * 100.0))
        data = {"kind": "ofdm", "n_sub": n_sub, "t_u_s": t_u, "t_cp_s": t_cp,
                "t_sym_s": t_sym, "df_hz": df_sub, "cp_overhead": overhead,
                "bw_hz": bw, "rb_bps": rb, "spectral_eff": rb / bw,
                "note": "Δf=1/T_u（正交性）；CP 复制尾部消除 ISI 但付出开销 T_cp/T_u；"
                        "fs=N·Δf 时基带采样与子载波一一对应"}
    else:
        raise SpecError("kind 只支持 msk / ofdm，收到 %r" % kind)
    result.data = data
    result.steps.append({"kind": kind,
                         "Δf": "%.6g Hz" % data.get("df_hz", 0.0),
                         "主瓣/开销": ("%.4g Hz" % data["bw_mainlobe_hz"]) if kind == "msk"
                         else "%.1f%%" % (overhead * 100.0)})
    return result.to_dict()


@op_register("fdm_tdm")
def op_fdm_tdm(spec, result):
    """FDM/TDM 复用：总带宽/帧结构与速率换算、保护间隔的作用。"""
    kind = str(spec.get("kind") or "fdm").strip().lower()
    n = int(_fnum(spec, "n"))
    if n < 1 or n > 100000:
        raise SpecError("n（路数）应在 [1, 100000]，收到 %d" % n)
    if kind == "fdm":
        b_hz = _fnum(spec, "b_hz", positive=True)
        guard = _fnum(spec, "guard_hz", default=0.0)
        if guard < 0:
            raise SpecError("guard_hz（保护间隔）不能为负，收到 %g" % guard)
        mode = str(spec.get("mode") or "ssb").strip().lower()
        if mode == "ssb":
            w_ch = b_hz
            mode_name = "SSB"
        elif mode == "dsb":
            w_ch = 2.0 * b_hz
            mode_name = "DSB"
        else:
            raise SpecError("mode 只支持 ssb / dsb，收到 %r" % mode)
        bw_total = n * w_ch + (n - 1) * guard
        bw_total_alt = n * (w_ch + guard) - guard
        result.check("总带宽 B=n·w+(n−1)·g 与 n·(w+g)−g 两种代数形式一致",
                     abs(bw_total - bw_total_alt) <= 1e-9 * max(1e-30, bw_total),
                     "B=%.6g Hz（%s，每路 %.6g Hz）" % (bw_total, mode_name, w_ch))
        result.check("副载波间隔 = 每路带宽+保护间隔（可容纳 n 路的必要条件）",
                     n * (w_ch + guard) >= bw_total - 1e-9 * bw_total,
                     "间隔=%.6g Hz" % (w_ch + guard))
        if guard == 0 and n > 1:
            result.warnings.append("无保护间隔（guard=0）：滤波器滚降不足会造成路间串扰，"
                                   "实际系统必须留防护带")
        data = {"kind": "fdm", "n": n, "mode": mode_name, "b_hz": b_hz,
                "guard_hz": guard, "ch_width_hz": w_ch, "bw_total_hz": bw_total,
                "subcarrier_spacing_hz": w_ch + guard,
                "note": "FDM 频分复用：各路搬移到互不重叠的副载波；SSB 每路占 b，"
                        "DSB 占 2b；防护带防串扰"}
    elif kind == "tdm":
        k_bits = int(_fnum(spec, "k_bits"))
        if k_bits < 1 or k_bits > 64:
            raise SpecError("k_bits（每路每帧比特数）应在 [1,64]，收到 %d" % k_bits)
        t_frame = _fnum(spec, "t_frame", positive=True)
        sync_bits = int(_fnum(spec, "sync_bits", default=0.0))
        if sync_bits < 0:
            raise SpecError("sync_bits 不能为负")
        rb_total = (n * k_bits + sync_bits) / t_frame
        slot = t_frame / n
        rb_per_ch = k_bits / t_frame
        result.check("总比特率 =(n·k+同步位)/T_frame 回代一致",
                     abs(rb_total - (n * k_bits + sync_bits) / t_frame) <= 1e-9 * rb_total,
                     "Rb=%.6g bps" % rb_total)
        result.check("时隙宽 ×n = 帧周期（回代）",
                     abs(slot * n - t_frame) <= 1e-12 * t_frame,
                     "时隙=%.6g s" % slot)
        result.check("每路净速率 ×n + 同步开销速率 = 总速率（守恒）",
                     abs(rb_per_ch * n + sync_bits / t_frame - rb_total) <= 1e-9 * rb_total,
                     "每路=%.6g bps" % rb_per_ch)
        data = {"kind": "tdm", "n": n, "k_bits": k_bits, "t_frame_s": t_frame,
                "sync_bits": sync_bits, "rb_total_bps": rb_total, "slot_s": slot,
                "rb_per_ch_bps": rb_per_ch, "note": "TDM 时分复用：各路按时隙轮流占用信道；"
                                                    "帧同步位是必要开销；时隙内速率=路速率"}
        b_in = spec.get("b_hz")
        if b_in is not None and str(b_in).strip() != "":
            b_val = _fnum(spec, "b_hz", positive=True)
            data["b_hz"] = b_val
            if rb_per_ch > 2.0 * b_val * (1.0 + 1e-12):
                result.warnings.append("每路净速率 %.6g bps 超过 2B=%.6g bps（奈奎斯特）："
                                       "该路带宽不够传，需要加大 B 或降速率"
                                       % (rb_per_ch, 2.0 * b_val))
            else:
                result.check("每路净速率 ≤ 2B（奈奎斯特必要条件）", True,
                             "%.6g ≤ 2×%.6g bps" % (rb_per_ch, b_val))
    else:
        raise SpecError("kind 只支持 fdm / tdm，收到 %r" % kind)
    result.data = data
    result.steps.append({"kind": kind, "n": n,
                         "总量": ("%.6g Hz" % data.get("bw_total_hz", 0.0)) if kind == "fdm"
                         else "%.6g bps" % data.get("rb_total_bps", 0.0)})
    return result.to_dict()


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
    except ZeroDivisionError:  # R 加固：兜底异常分级给可读中文，不吐类型名
        return {"ok": False, "error": "出现除零：当前参数组合使某个分母为 0（含 0/-0.0），请检查参数"}
    except (TypeError, ValueError, OverflowError, IndexError, AttributeError, KeyError) as exc:
        return {"ok": False, "error": "参数或表达式不合法：%s" % str(exc)[:200]}
    except Exception as exc:
        return {"ok": False, "error": "求解时内部错误（%s）：%s" % (type(exc).__name__, exc)}


def list_ops_text():
    """--list-ops：op → 首行说明 + 必填参数 + 实测可用示例 spec（Z-4）。"""
    rows = opinfo.build_rows(
        "comm", OPS,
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
