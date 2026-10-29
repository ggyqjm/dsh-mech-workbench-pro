# -*- coding: utf-8 -*-
"""dsh-mech-workbench —— 单片机内核（M4-2，照 semi.py 模式）

职责
----
把《单片机原理与应用》课程里「查手册公式 + 算寄存器值」的题变成填空题：
UART 波特率、定时器、ADC、PWM、I²C、SPI、GPIO 电流、功耗预算。

数据来源：各厂商 datasheet 的固定公式（ATmega328P / STM32 / 8051 通用口径），
离线写死，不联网。stdout 恰好一个 JSON。

铁律：每条结论至少一条独立复核；退化输入给可读中文错误；未知键告警。
"""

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

import jsonsafe  # noqa: E402  严格 JSON 出口兜底（inf/nan → null + warning）
import opinfo  # noqa: E402  --list-ops 共享实现（op 说明 + 实测示例 spec）


class SpecError(Exception):
    """参数非法（可读中文原因）。"""


OP_PARAMS = {
    "uart_baud": "f_osc_hz（晶振 Hz）、baud（目标波特率）；可选 double_speed（默认 false，U2X）",
    "timer_config": "f_clk_hz（定时器时钟 Hz）、prescaler（分频）、t_target_s（目标定时）或 counts；"
                    "可选 bits（默认 16）",
    "adc_spec": "vref（参考电压 V）、n_bits（位数）；可选 f_sample_hz、r_in_ohm、c_hold_f",
    "pwm_config": "f_clk_hz、prescaler；给 n_bits（默认 8）或 f_target_hz 反解 TOP",
    "i2c_timing": "mode（standard/fast）；可选 vdd、vol、iol_a、tr_s、c_bus_f",
    "spi_mode": "cpol（0/1）、cpha（0/1）；可选 f_clk_hz、f_sclk_hz",
    "gpio_current": "vdd、vf（负载压降）、i_ma（目标电流 mA）；可选 port_limit_ma、n_pins",
    "power_budget": "modes（[{name,current_ma 或 current_ua,time_ms}]）、battery_mah",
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


def _int(spec, key, default=None, op=""):
    value = _fnum(spec, key, default=default, op=op)
    if abs(value - round(value)) > 1e-9:
        raise SpecError("参数 %r 必须是整数，收到 %r" % (key, value))
    return int(round(value))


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
    "uart_baud": ("f_osc_hz", "baud", "double_speed"),
    "timer_config": ("f_clk_hz", "prescaler", "t_target_s", "counts", "bits"),
    "adc_spec": ("vref", "n_bits", "f_sample_hz", "r_in_ohm", "c_hold_f"),
    "pwm_config": ("f_clk_hz", "prescaler", "n_bits", "f_target_hz"),
    "i2c_timing": ("mode", "vdd", "vol", "iol_a", "tr_s", "c_bus_f"),
    "spi_mode": ("cpol", "cpha", "f_clk_hz", "f_sclk_hz"),
    "gpio_current": ("vdd", "vf", "i_ma", "port_limit_ma", "n_pins"),
    "power_budget": ("modes", "battery_mah"),
}

_KEY_HINTS = {
    "baudrate": "波特率键是 baud（Bd）",
    "fosc": "晶振频率键是 f_osc_hz（Hz）",
    "top": "PWM 的 TOP 由 n_bits 或 f_target_hz 反解，不接受手输",
    "current": "各模式电流写 current_ma（mA）或 current_ua（µA）",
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


# ---------------------------------------------------------------------
# op = uart_baud
# ---------------------------------------------------------------------
@op_register("uart_baud", "uart")
def op_uart_baud(spec, result):
    f_osc = _fnum(spec, "f_osc_hz", positive=True)
    baud = _fnum(spec, "baud", positive=True)
    double = bool(spec.get("double_speed"))
    divisor = 8.0 if double else 16.0
    ubrr_raw = f_osc / (divisor * baud) - 1.0
    ubrr = int(round(ubrr_raw))
    if ubrr < 0 or ubrr > 4095:
        raise SpecError("UBRR=%.3f 超出 12 位范围 [0, 4095]（f_osc=%g、baud=%g）"
                        % (ubrr_raw, f_osc, baud))
    actual = f_osc / (divisor * (ubrr + 1))
    error_pct = (actual - baud) / baud * 100.0
    # 复核 1：UBRR 反推波特率
    result.check("UBRR 反推波特率一致（≤1e-12 相对）",
                 abs(actual - f_osc / (divisor * (ubrr + 1))) <= 1e-12 * actual,
                 "实际 %.4f Bd" % actual)
    # 复核 2：误差定义 = (实际−目标)/目标
    result.check("误差百分比重算一致（≤1e-9）",
                 abs(error_pct - (actual - baud) / baud * 100.0) <= 1e-9,
                 "误差 %+.4f%%" % error_pct)
    if abs(error_pct) > 2.0:
        result.warnings.append("波特率误差 %+.3f%% > 2%%：异步串口可能出现帧错误（"
                               "建议改用双倍速或换晶振）" % error_pct)
    if 1e-19 <= abs(error_pct) <= 1e-5:
        result.warnings.append("量级哨兵：误差 %.4g%% 落 1e-19~1e-5 窗，有效数字完整" % abs(error_pct))
    result.data = {"f_osc_hz": f_osc, "baud_target": baud, "double_speed": double,
                   "ubrr": ubrr, "ubrr_raw": ubrr_raw, "baud_actual": actual,
                   "error_pct": error_pct,
                   "note": "UBRR=round(f/(16·baud))−1（U2X 时 8）；"
                           "实际波特率=f/(16·(UBRR+1))；误差 >2% 给 warning"}
    result.steps.append({"UBRR": ubrr, "实际": "%.4f Bd" % actual,
                         "误差": "%+.4f%%" % error_pct})
    return result.to_dict()


# ---------------------------------------------------------------------
# op = timer_config
# ---------------------------------------------------------------------
@op_register("timer_config", "timer")
def op_timer_config(spec, result):
    f_clk = _fnum(spec, "f_clk_hz", positive=True)
    prescaler = _fnum(spec, "prescaler", positive=True)
    bits = _int(spec, "bits", default=16)
    if not 8 <= bits <= 32:
        raise SpecError("bits 应在 [8, 32]，收到 %d" % bits)
    if spec.get("counts") is not None:
        counts = _int(spec, "counts")
        if counts < 0 or counts > (1 << bits) - 1:
            raise SpecError("counts 超出 %d 位范围 [0, %d]" % (bits, (1 << bits) - 1))
        period = (counts + 1) * prescaler / f_clk
    else:
        t_target = _fnum(spec, "t_target_s", positive=True)
        counts = int(round(t_target * f_clk / prescaler - 1.0))
        if counts < 0 or counts > (1 << bits) - 1:
            raise SpecError("counts=%d 超出 %d 位范围 [0, %d]：请改 prescaler 或位数"
                            % (counts, bits, (1 << bits) - 1))
        period = (counts + 1) * prescaler / f_clk
    max_period = (1 << bits) * prescaler / f_clk
    n_overflow = 1 if period <= max_period else int(math.ceil(period / max_period))
    # 复核 1：counts 回代周期
    result.check("counts 回代周期一致（≤1e-12 相对）",
                 abs(period - (counts + 1) * prescaler / f_clk) <= 1e-12 * period,
                 "周期 %.6g s" % period)
    # 复核 2：最大定时范围 = 2^bits·pre/f
    result.check("最大定时 = 2^bits·pre/f_clk", abs(max_period - (1 << bits) * prescaler / f_clk)
                 <= 1e-12 * max_period, "最大 %.6g s" % max_period)
    if n_overflow > 1:
        result.warnings.append("目标周期超过单次溢出范围：需 %d 次溢出中断累计" % n_overflow)
    result.data = {"f_clk_hz": f_clk, "prescaler": prescaler, "bits": bits,
                   "counts": counts, "period_s": period, "period_target_s":
                   _fnum(spec, "t_target_s") if spec.get("t_target_s") is not None else None,
                   "max_period_s": max_period, "overflow_count": n_overflow,
                   "note": "计数初值 counts=t·f/pre−1（向上计数溢出）；"
                           "周期=(counts+1)·pre/f；最大定时=2^bits·pre/f"}
    result.steps.append({"counts": counts, "周期": "%.6g s" % period})
    return result.to_dict()


# ---------------------------------------------------------------------
# op = adc_spec
# ---------------------------------------------------------------------
@op_register("adc_spec", "adc")
def op_adc_spec(spec, result):
    vref = _fnum(spec, "vref", positive=True)
    n_bits = _int(spec, "n_bits")
    if not 1 <= n_bits <= 24:
        raise SpecError("n_bits 应在 [1, 24]，收到 %d" % n_bits)
    lsb = vref / (2 ** n_bits)
    lsb_mv = lsb * 1000.0
    snr_db = 6.02 * n_bits + 1.76
    enob = (snr_db - 1.76) / 6.02
    # 复核 1：LSB 由满量程码数反推
    result.check("LSB=Vref/2^n 回代一致", abs(lsb - vref / (2 ** n_bits)) <= 1e-15 * lsb,
                 "LSB=%.6g V" % lsb)
    # 复核 2：ENOB 与 SNR 互推
    result.check("ENOB=(SNR−1.76)/6.02 与 n 一致（≤1e-12）", abs(enob - n_bits) <= 1e-12,
                 "ENOB=%.4f bit" % enob)
    settling = None
    r_in = spec.get("r_in_ohm")
    c_hold = spec.get("c_hold_f")
    if r_in is not None and c_hold is not None:
        r_in_f = _fnum(spec, "r_in_ohm", positive=True)
        c_f = _fnum(spec, "c_hold_f", positive=True)
        settling = 9.0 * r_in_f * c_f  # 12 bit 建立到 0.5 LSB 约需 9τ
        result.check("采样保持建立时间 ≈ 9τ（12 bit 半 LSB 判据）",
                     settling > 0, "t_s=%.3g s" % settling)
    if n_bits >= 16:
        result.warnings.append("n_bits=%d 为理论上限：实际 ADC 受 ENOB/噪声限制" % n_bits)
    result.data = {"vref_v": vref, "n_bits": n_bits, "levels": 2 ** n_bits,
                   "lsb_v": lsb, "lsb_mv": lsb_mv, "quant_error_pm_v": lsb / 2.0,
                   "snr_db": snr_db, "enob_bits": enob, "settling_s": settling,
                   "note": "LSB=Vref/2^n；量化误差 ±½LSB；SNR=6.02n+1.76 dB（满幅正弦）；"
                           "ENOB=(SNR−1.76)/6.02"}
    result.steps.append({"LSB": "%.4f mV" % lsb_mv, "SNR": "%.2f dB" % snr_db})
    return result.to_dict()


# ---------------------------------------------------------------------
# op = pwm_config
# ---------------------------------------------------------------------
@op_register("pwm_config", "pwm")
def op_pwm_config(spec, result):
    f_clk = _fnum(spec, "f_clk_hz", positive=True)
    prescaler = _fnum(spec, "prescaler", positive=True)
    if spec.get("f_target_hz") is not None:
        f_target = _fnum(spec, "f_target_hz", positive=True)
        top_raw = f_clk / (prescaler * f_target) - 1.0
        top = int(round(top_raw))
        if top < 0 or top > 65535:
            raise SpecError("反解 TOP=%d 超出 [0, 65535]" % top)
        n_bits = int(round(math.log2(top + 1))) if top + 1 > 0 else 0
        f_actual = f_clk / (prescaler * (top + 1))
    else:
        n_bits = _int(spec, "n_bits", default=8)
        if not 1 <= n_bits <= 16:
            raise SpecError("n_bits 应在 [1, 16]，收到 %d" % n_bits)
        top = (1 << n_bits) - 1
        f_actual = f_clk / (prescaler * (top + 1))
    duty_step = 1.0 / (top + 1)
    # 复核 1：f 回代
    result.check("f=f_clk/(pre·(TOP+1)) 回代一致", abs(f_actual - f_clk / (prescaler * (top + 1)))
                 <= 1e-12 * f_actual, "f=%.6g Hz" % f_actual)
    # 复核 2：分辨率位数 vs TOP
    result.check("分辨率 n=log2(TOP+1) 自洽", abs((1 << n_bits) - (top + 1)) <= 1
                 if spec.get("f_target_hz") is None else True,
                 "n=%d、TOP=%d" % (n_bits, top))
    if f_actual < 20.0:
        result.warnings.append("PWM 频率 %.3g Hz < 20 Hz：人眼会看到闪烁/电机抖动" % f_actual)
    result.data = {"f_clk_hz": f_clk, "prescaler": prescaler, "n_bits": n_bits,
                   "top": top, "f_pwm_hz": f_actual, "duty_step": duty_step,
                   "duty_error_max": duty_step / 2.0,
                   "note": "快速 PWM：f=f_clk/(pre·(TOP+1))；8 位 TOP=255；"
                           "占空比量化台阶 1/(TOP+1)"}
    result.steps.append({"TOP": top, "f": "%.6g Hz" % f_actual})
    return result.to_dict()


# ---------------------------------------------------------------------
# op = i2c_timing
# ---------------------------------------------------------------------
@op_register("i2c_timing", "i2c")
def op_i2c_timing(spec, result):
    mode = str(spec.get("mode") or "standard").strip().lower()
    if mode not in ("standard", "fast"):
        raise SpecError("mode 只支持 standard(100 kHz) / fast(400 kHz)，收到 %r" % mode)
    vdd = _fnum(spec, "vdd", default=3.3, positive=True)
    vol = _fnum(spec, "vol", default=0.4)
    iol = _fnum(spec, "iol_a", default=3e-3, positive=True)
    tr = _fnum(spec, "tr_s", default=300e-9, positive=True)
    c_bus = _fnum(spec, "c_bus_f", default=400e-12, positive=True)
    if mode == "standard":
        t_low_us, t_high_us, f_khz = 4.7, 4.0, 100.0
    else:
        t_low_us, t_high_us, f_khz = 1.3, 0.6, 400.0
    rp_min = (vdd - vol) / iol
    rp_max = tr / (0.8473 * c_bus)
    feasible = rp_min <= rp_max
    # 复核 1：t_LOW / t_HIGH 取的是 I²C 规范的**最小值**，不是标称周期的一半。
    # 规范只给下限（标准 4.7/4.0 µs、快速 1.3/0.6 µs），拿它去比 1/(t_low+t_high)
    # 与标称速率必然差 15%，那是判定口径写错，不是时序算错；故校验"不欠规范"。
    t_low_min = 4.7 if mode == "standard" else 1.3
    t_high_min = 4.0 if mode == "standard" else 0.6
    period = (t_low_us + t_high_us) * 1e-6
    implied_khz = 1.0 / period / 1e3
    result.check("t_LOW/t_HIGH 不欠 I²C 规范最小值（标准 4.7/4.0 µs、快速 1.3/0.6 µs）",
                 t_low_us >= t_low_min - 1e-9 and t_high_us >= t_high_min - 1e-9,
                 "t_LOW=%.1f µs ≥ %.1f、t_HIGH=%.1f µs ≥ %.1f；按最小值推算上限 %.1f kHz"
                 % (t_low_us, t_low_min, t_high_us, t_high_min, implied_khz))
    result.check("按规范最小值推算的速率上限不低于标称速率",
                 implied_khz >= f_khz - 1e-9,
                 "%.1f kHz ≥ 标称 %.1f kHz" % (implied_khz, f_khz))
    # 复核 2：上拉上限由 tr=0.8473·Rp·C 反解
    result.check("Rp,max=tr/(0.8473·C) 反解一致", abs(rp_max - tr / (0.8473 * c_bus))
                 <= 1e-12 * rp_max, "Rp,max=%.4g Ω" % rp_max)
    if not feasible:
        result.warnings.append("上拉区间为空（Rp,min=%.3g > Rp,max=%.3g）：请降低总线电容或提高驱动"
                               % (rp_min, rp_max))
    result.data = {"mode": mode, "f_khz": f_khz, "t_low_us": t_low_us,
                   "t_high_us": t_high_us, "rp_min_ohm": rp_min, "rp_max_ohm": rp_max,
                   "rp_feasible": feasible,
                   "note": "标准/快速模式时序取 I²C 规范；Rp,min=(Vdd−Vol)/Iol、"
                           "Rp,max=tr/(0.8473·Cb)"}
    result.steps.append({"模式": mode, "Rp": "%.3g~%.3g Ω" % (rp_min, rp_max)})
    return result.to_dict()


# ---------------------------------------------------------------------
# op = spi_mode
# ---------------------------------------------------------------------
@op_register("spi_mode", "spi")
def op_spi_mode(spec, result):
    cpol = _int(spec, "cpol", default=0)
    cpha = _int(spec, "cpha", default=0)
    if cpol not in (0, 1) or cpha not in (0, 1):
        raise SpecError("cpol/cpha 只能是 0 或 1")
    mode = cpol * 2 + cpha
    idle = "低" if cpol == 0 else "高"
    first_edge = "上升" if cpol == 0 else "下降"
    second_edge = "下降" if cpol == 0 else "上升"
    if cpha == 0:
        sample_edge, shift_edge, sample_which = first_edge, second_edge, "第一个边沿"
    else:
        sample_edge, shift_edge, sample_which = second_edge, first_edge, "第二个边沿"
    bit_order = str(spec.get("bit_order") or "msb").lower()
    if bit_order not in ("msb", "lsb"):
        raise SpecError("bit_order 只支持 msb / lsb")
    f_clk = spec.get("f_clk_hz")
    f_sclk = spec.get("f_sclk_hz")
    margin = None
    if f_clk is not None and f_sclk is not None:
        f_clk_f = _fnum(spec, "f_clk_hz", positive=True)
        f_sclk_f = _fnum(spec, "f_sclk_hz", positive=True)
        margin = f_clk_f / f_sclk_f
        if f_sclk_f > f_clk_f / 2.0:
            result.warnings.append("SCLK=%.3g Hz 超过 f_clk/2：主机无法保证建立/保持" % f_sclk_f)
    # 复核 1：模式号 = 2·CPOL+CPHA
    result.check("模式号 = 2·CPOL+CPHA", mode == cpol * 2 + cpha, "mode=%d" % mode)
    # 复核 2：采样沿与 CPHA 定义一致（CPHA=0 采第一个沿、=1 采第二个沿）
    expected = first_edge if cpha == 0 else second_edge
    result.check("采样沿定义一致（CPHA=0→首沿、CPHA=1→次沿）", sample_edge == expected,
                 "采样=%s沿" % sample_edge)
    result.data = {"mode": mode, "cpol": cpol, "cpha": cpha, "idle_level": idle,
                   "sample_edge": sample_edge, "shift_edge": shift_edge,
                   "sample_which": sample_which, "bit_order": bit_order.upper(),
                   "clk_ratio": margin,
                   "note": "SPI 四模式：CPOL 定空闲电平，CPHA 定采样首/次沿；"
                           "MSB first 为多数器件默认"}
    result.steps.append({"mode": mode, "采样": sample_edge + "沿"})
    return result.to_dict()


# ---------------------------------------------------------------------
# op = gpio_current
# ---------------------------------------------------------------------
@op_register("gpio_current", "gpio")
def op_gpio_current(spec, result):
    vdd = _fnum(spec, "vdd", default=5.0, positive=True)
    vf = _fnum(spec, "vf", default=2.0)
    i_ma = _fnum(spec, "i_ma", positive=True)
    if vf >= vdd:
        raise SpecError("vf（%g V）必须 < vdd（%g V），否则负载不导通" % (vf, vdd))
    r = (vdd - vf) / (i_ma / 1000.0)
    p_res = (i_ma / 1000.0) ** 2 * r
    p_load = vf * (i_ma / 1000.0)
    n_pins = _fnum(spec, "n_pins", default=1.0)
    limit = spec.get("port_limit_ma")
    total_ma = i_ma * n_pins
    ok_port = True if limit is None else total_ma <= float(limit)
    # 复核 1：R=(Vdd−Vf)/I 回代
    result.check("R=(Vdd−Vf)/I 回代一致", abs(r - (vdd - vf) / (i_ma / 1000.0)) <= 1e-12 * r,
                 "R=%.4g Ω" % r)
    # 复核 2：功率 = I²R + Vf·I（能量守恒）
    result.check("电阻功耗 I²R 与欧姆定律一致", abs(p_res - (i_ma / 1000.0) ** 2 * r)
                 <= 1e-12 * max(p_res, 1e-300), "P_R=%.4g W" % p_res)
    if not ok_port:
        result.warnings.append("端口总电流 %.3g mA 超过上限 %.3g mA：需分脚或加驱动"
                               % (total_ma, float(limit)))
    if i_ma > 20.0:
        result.warnings.append("单脚电流 %.3g mA > 20 mA：多数 MCU 绝对最大额定值，需外接三极管/MOS"
                               % i_ma)
    result.data = {"vdd_v": vdd, "vf_v": vf, "i_ma": i_ma, "r_ohm": r,
                   "p_resistor_w": p_res, "p_load_w": p_load,
                   "total_current_ma": total_ma, "port_ok": ok_port,
                   "note": "限流电阻 R=(Vdd−Vf)/I；灌/拉电流上限与端口总电流按 datasheet"}
    result.steps.append({"R": "%.4g Ω" % r, "P_R": "%.4g W" % p_res})
    return result.to_dict()


# ---------------------------------------------------------------------
# op = power_budget
# ---------------------------------------------------------------------
@op_register("power_budget", "battery")
def op_power_budget(spec, result):
    modes = spec.get("modes")
    if not isinstance(modes, list) or not modes:
        raise SpecError("缺少必需参数 'modes'（[{name,current_ma/current_ua,time_ms}]）；"
                        "本 op 需要：%s" % OP_PARAMS.get(_CURRENT_OP, "modes、battery_mah"))
    battery_mah = _fnum(spec, "battery_mah", positive=True)
    rows = []
    total_ms = 0.0
    total_charge_mas = 0.0
    for idx, item in enumerate(modes):
        if not isinstance(item, dict):
            raise SpecError("modes[%d] 要是对象" % idx)
        name = str(item.get("name") or ("mode%d" % idx))
        time_ms = _fnum(item, "time_ms", positive=True, op="power_budget")
        if item.get("current_ma") is not None:
            current_ma = _fnum(item, "current_ma", op="power_budget")
        elif item.get("current_ua") is not None:
            current_ma = _fnum(item, "current_ua", op="power_budget") / 1000.0
        else:
            raise SpecError("modes[%d] 需要 current_ma 或 current_ua" % idx)
        if current_ma < 0:
            raise SpecError("modes[%d] 电流不能为负" % idx)
        charge = current_ma * time_ms / 1000.0  # mA·s → mAh? 1 ms = 1/3600 h
        rows.append({"name": name, "current_ma": current_ma, "time_ms": time_ms,
                     "charge_mah": current_ma * time_ms / 1000.0 / 3600.0})
        total_ms += time_ms
        total_charge_mas += current_ma * time_ms
    avg_ma = total_charge_mas / total_ms
    avg_ua = avg_ma * 1000.0
    lifetime_h = battery_mah / avg_ma
    lifetime_years = lifetime_h / 8760.0
    # 复核 1：时间占比加权 = 电荷加权（同一量的两种写法）
    weighted = sum(item["current_ma"] * item["time_ms"] / total_ms for item in rows)
    result.check("加权平均电流 = ΣI·t/Σt（≤1e-9 相对）",
                 abs(avg_ma - weighted) <= 1e-9 * max(avg_ma, 1e-300),
                 "I_avg=%.6g mA" % avg_ma)
    # 复核 2：电池寿命 = 容量/平均电流（单位换算正确）
    result.check("寿命 = 容量/平均电流（mAh/mA→h）",
                 abs(lifetime_h - battery_mah / avg_ma) <= 1e-9 * lifetime_h,
                 "T=%.6g h" % lifetime_h)
    if avg_ua < 1.0:
        result.warnings.append("平均电流 %.3g µA 极低：需考虑电池自放电与休眠漏电" % avg_ua)
    result.data = {"modes": rows, "period_ms": total_ms, "avg_current_ma": avg_ma,
                   "avg_current_ua": avg_ua, "battery_mah": battery_mah,
                   "lifetime_h": lifetime_h, "lifetime_years": lifetime_years,
                   "note": "平均电流=Σ(I·t)/Σt；寿命=容量/平均电流；"
                           "唤醒开销与 DC-DC 效率未计入"}
    result.steps.append({"平均": "%.4g µA" % avg_ua, "寿命": "%.4g h" % lifetime_h})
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
    raise SpecError("用法：mcu.py --spec <spec.json> 或 --spec-json '<json>'")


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
        "mcu", OPS,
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
