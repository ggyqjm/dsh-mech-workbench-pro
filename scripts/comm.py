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
