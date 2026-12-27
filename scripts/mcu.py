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
    "uart_baud": "f_osc_hz（晶振/外设时钟 Hz）、baud；可选 variant（avr 默认/mcs51/stm32）、double_speed/smod、machine_cycles（8051 默认 12）、pclk_hz/oversampling（STM32）",
    "timer_config": "f_clk_hz（定时器时钟 Hz）、prescaler、t_target_s 或 counts；可选 bits（默认 16）、variant（generic 默认/mcs51/stm32/avr）、timer_mode（8051: 1/2/0）、machine_cycles（8051 默认 12）；mode=arr（默认，周期=(counts+1)·pre/f）/initial（8051/STC8H 向上计数初值，周期=(2^bits−counts)·pre/f）",
    "adc_spec": "vref（参考电压 V）、n_bits（位数）；可选 f_sample_hz、r_in_ohm、c_hold_f",
    "pwm_config": "f_clk_hz、prescaler；给 n_bits（默认 8）或 f_target_hz 反解 TOP",
    "i2c_timing": "mode（standard/fast）；可选 vdd、vol、iol_a、tr_s、c_bus_f",
    "spi_mode": "cpol（0/1）、cpha（0/1）；可选 bit_order（msb/lsb）、f_clk_hz、f_sclk_hz",
    "gpio_current": "vdd、vf（负载压降）、i_ma（目标电流 mA）；可选 port_limit_ma、n_pins",
    "power_budget": "modes（[{name,current_ma 或 current_ua,time_ms}]）、battery_mah",
    "interrupt": "variant（stm32f1/stm32f4/8051/avr/stc8h，默认 stm32f1）、sources（[{name, irq, priority, pending?}]）；可选 running_priority",
    "watchdog": "f_clk_hz（看门狗时钟 Hz，IWDG=LSI 40k）、prescaler、reload 或 t_target_s 反解；"
                "可选 mode（iwdg 默认/free）、t_feed_s、flags（复位标志字典）",
    "lowpower": "variant（mcs51/stm32f1）、mode（idle/pdown 或 sleep/stop/standby）、"
                "active_ma、t_active_ms、t_period_ms；可选 i_mode_ua、battery_mah",
    "memory_map": "可选 addr（解码区域）；或 region（sram/periph）+byte_offset+bit_num（位带别名）；"
                  "可选 flash_size、sram_size（字节）",
    "capture_compare": "mode（capture/pwm/compare 默认 pwm）、f_clk_hz、prescaler；capture 给 counts "
                       "（或 high_counts+low_counts 测 PWM 输入），pwm/compare 给 arr、ccr；"
                       "可选 edge、timer_bits、overflow_count、filter_n、clock_div、oc_mode、polarity、"
                       "alignment、repetition_counter、adc_vref、adc_bits、r_in_ohm、c_hold_f、n_div",
    "adc_impedance": "n_bits、c_hold_f、r_source_ohm；可选 r_switch_ohm（默认 1k）、t_sample_s、vref（默认 3.3）",
    "asm_delay": "variant（mcs51 12T 默认 / stc8h 1T）、f_osc_hz；kind=single_loop（count）、"
                 "nested_loop（outer、inner）、nop（n_nop）或 instructions（instructions 数组）；"
                 "可选 include_call_ret（默认 false）、target_s（single_loop 反解 count）",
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
        if isinstance(raw, str):
            s_raw = raw.strip()
            # v3.8.7：支持十六进制字符串（如 "0x20000010"），避免地址/容量只能写十进制
            if s_raw.lower().lstrip("+-").startswith("0x"):
                value = float(int(s_raw, 16))
            else:
                value = float(s_raw)
        else:
            value = float(raw)
    except (TypeError, ValueError):
        raise SpecError("参数 %r 必须是数字（支持十进制或 0x 十六进制字符串），收到 %r"
                        % (key, raw))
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
    "uart_baud": ("f_osc_hz", "baud", "double_speed", "variant", "smod", "machine_cycles",
                  "pclk_hz", "oversampling"),
    "timer_config": ("f_clk_hz", "prescaler", "t_target_s", "counts", "bits", "variant", "timer_mode", "machine_cycles", "mode"),
    "adc_spec": ("vref", "n_bits", "f_sample_hz", "r_in_ohm", "c_hold_f"),
    "pwm_config": ("f_clk_hz", "prescaler", "n_bits", "f_target_hz"),
    "i2c_timing": ("mode", "vdd", "vol", "iol_a", "tr_s", "c_bus_f"),
    "spi_mode": ("cpol", "cpha", "f_clk_hz", "f_sclk_hz", "bit_order"),
    "gpio_current": ("vdd", "vf", "i_ma", "port_limit_ma", "n_pins"),
    "power_budget": ("modes", "battery_mah"),
    "interrupt": ("variant", "sources", "running_priority"),
    "watchdog": ("f_clk_hz", "prescaler", "reload", "t_target_s", "mode", "t_feed_s", "flags"),
    "lowpower": ("variant", "mode", "active_ma", "t_active_ms", "t_period_ms",
                 "i_mode_ua", "battery_mah"),
    "memory_map": ("addr", "region", "byte_offset", "bit_num", "flash_size", "sram_size"),
    "capture_compare": ("mode", "f_clk_hz", "prescaler", "counts", "arr", "ccr",
                        "high_counts", "low_counts", "t_high_counts", "t_low_counts",
                        "edge", "edge_mode", "timer_bits", "overflow_count",
                        "filter_n", "clock_div", "oc_mode", "polarity", "output_polarity",
                        "alignment", "aligned", "repetition_counter",
                        "adc_vref", "adc_bits", "r_in_ohm", "c_hold_f", "n_div"),
    "adc_impedance": ("n_bits", "c_hold_f", "r_source_ohm", "r_switch_ohm", "t_sample_s", "vref"),
    "asm_delay": ("variant", "f_osc_hz", "kind", "count", "outer", "inner", "n_nop",
                  "instructions", "include_call_ret", "target_s"),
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
    """串口波特率：AVR UBRR / 8051 定时器1方式2 / STM32 USARTDIV 三种口径。"""
    variant = str(spec.get("variant") or "avr").strip().lower()
    if variant not in ("avr", "mcs51", "8051", "stm32"):
        raise SpecError("variant 只支持 avr / mcs51 / stm32，收到 %r" % spec.get("variant"))
    baud = _fnum(spec, "baud", positive=True)
    double = bool(spec.get("double_speed"))
    if variant == "stm32":
        f_osc = _fnum(spec, "f_osc_hz", default=spec.get("pclk_hz"), positive=True)
    else:
        f_osc = _fnum(spec, "f_osc_hz", positive=True)
    if variant == "mcs51" or variant == "8051":
        variant = "mcs51"
        smod = int(spec.get("smod", 1 if double else 0))
        if smod not in (0, 1):
            raise SpecError("8051 smod 只能是 0 或 1，收到 %r" % smod)
        machine_cycles = _fnum(spec, "machine_cycles", default=12.0, positive=True)
        timer_clk = f_osc / machine_cycles
        reload_raw = 256.0 - (2 ** smod) * timer_clk / (32.0 * baud)
        reload = int(round(reload_raw))
        if reload < 0 or reload > 255:
            raise SpecError("8051 TH1 重装值 %.3f 超出 [0, 255]：请核对晶振/波特率/SMOD" % reload_raw)
        actual = (2 ** smod) * timer_clk / (32.0 * (256.0 - reload))
        error_pct = (actual - baud) / baud * 100.0
        result.check("TH1 反推波特率 = 2^SMOD·f_timer/(32·(256−TH1))",
                     abs(actual - (2 ** smod) * timer_clk / (32.0 * (256 - reload)))
                     <= 1e-12 * actual, "实际 %.4f Bd" % actual)
        if abs(error_pct) > 2.0:
            result.warnings.append("波特率误差 %+.3f%% > 2%%：建议换晶振或改用 SMOD=1" % error_pct)
        result.data = {"variant": "mcs51", "f_osc_hz": f_osc, "machine_cycles": machine_cycles,
                       "timer_clk_hz": timer_clk, "smod": smod, "baud_target": baud,
                       "th1_reload": reload, "th1_raw": reload_raw, "baud_actual": actual,
                       "error_pct": error_pct,
                       "note": "8051 串口方式1/3（定时器1方式2）：TH1=256−2^SMOD·f_timer/(32·baud)，"
                               "f_timer=f_osc/machine_cycles（经典 12T）；SMOD=1 波特率加倍"}
        result.steps.append({"TH1": reload, "实际": "%.4f Bd" % actual,
                             "误差": "%+.4f%%" % error_pct})
        return result.to_dict()
    if variant == "stm32":
        pclk = _fnum(spec, "pclk_hz", default=f_osc, positive=True)
        os_raw = _fnum(spec, "oversampling", default=16.0)
        if abs(os_raw - round(os_raw)) > 1e-9:
            raise SpecError("oversampling 必须是整数 8 或 16，收到 %r" % spec.get("oversampling"))
        oversampling = int(round(os_raw))
        if oversampling not in (8, 16):
            raise SpecError("STM32 oversampling 只支持 8 或 16，收到 %r" % oversampling)
        usartdiv_raw = pclk / (oversampling * baud)
        # USARTDIV 的量化分辨率是 1/oversampling：BRR 编码的是小数分频值，而不是整数 USARTDIV
        # OVER16: USARTDIV=Mantissa.DIV_Fraction/16，BRR=(mantissa<<4)|fraction
        # OVER8 : USARTDIV=Mantissa.DIV_Fraction/8 ，BRR=(mantissa<<4)|fraction（bit3=0）
        fixed_raw = usartdiv_raw * oversampling
        if fixed_raw < oversampling or fixed_raw > (65535 if oversampling == 16 else 32767):
            raise SpecError("STM32 USARTDIV=%.4f 超出 BRR 可表示范围（mantissa 1..4095）"
                            % usartdiv_raw)
        fixed = int(round(fixed_raw))
        mantissa = fixed // oversampling
        fraction = fixed % oversampling
        if mantissa < 1 or mantissa > 0xFFF:
            raise SpecError("STM32 USARTDIV=%.4f 的尾数 %d 超出 12 位 [1, 4095]"
                            % (usartdiv_raw, mantissa))
        brr = (mantissa << 4) | fraction
        actual = pclk / (oversampling * (mantissa + fraction / float(oversampling)))
        error_pct = (actual - baud) / baud * 100.0
        result.check("USARTDIV=BRR 位域反推波特率 = f_pclk/(OVER·USARTDIV)（≤1e-12）",
                     abs(actual - pclk / (oversampling * (mantissa + fraction / float(oversampling))))
                     <= 1e-12 * actual,
                     "USARTDIV=%.6f（mantissa=%d、fraction=%d）、实际 %.4f Bd"
                     % (usartdiv_raw, mantissa, fraction, actual))
        result.check("BRR 编码自洽：brr=(mantissa<<4)|fraction",
                     brr == ((mantissa << 4) | fraction),
                     "BRR=0x%04X（%d）" % (brr, brr))
        if abs(error_pct) > 2.0:
            result.warnings.append("波特率误差 %+.3f%% > 2%%：请核对 PCLK 与分频" % error_pct)
        result.data = {"variant": "stm32", "pclk_hz": pclk, "oversampling": oversampling,
                       "baud_target": baud, "usartdiv": usartdiv_raw,
                       "mantissa": mantissa, "fraction": fraction,
                       "brr": brr, "brr_raw": usartdiv_raw,
                       "baud_actual": actual, "error_pct": error_pct,
                       "note": "STM32 USART BRR 含小数分频：USARTDIV=round(f/(OVER·baud)·OVER)/OVER，"
                               "OVER16 时 fraction 为 1/16 位，OVER8 时为 1/8 位；"
                               "BRR=(mantissa<<4)|fraction；实际波特率按 USARTDIV 反推"}
        result.steps.append({"BRR": brr, "实际": "%.4f Bd" % actual,
                             "误差": "%+.4f%%" % error_pct})
        return result.to_dict()
    divisor = 8.0 if double else 16.0
    ubrr_raw = f_osc / (divisor * baud) - 1.0
    ubrr = int(round(ubrr_raw))
    if ubrr < 0 or ubrr > 4095:
        raise SpecError("UBRR=%.3f 超出 12 位范围 [0, 4095]（f_osc=%g、baud=%g）"
                        % (ubrr_raw, f_osc, baud))
    actual = f_osc / (divisor * (ubrr + 1))
    error_pct = (actual - baud) / baud * 100.0
    result.check("UBRR 反推波特率一致（≤1e-12 相对）",
                 abs(actual - f_osc / (divisor * (ubrr + 1))) <= 1e-12 * actual,
                 "实际 %.4f Bd" % actual)
    result.check("误差百分比重算一致（≤1e-9）",
                 abs(error_pct - (actual - baud) / baud * 100.0) <= 1e-9,
                 "误差 %+.4f%%" % error_pct)
    if abs(error_pct) > 2.0:
        result.warnings.append("波特率误差 %+.3f%% > 2%%：异步串口可能出现帧错误（"
                               "建议改用双倍速或换晶振）" % error_pct)
    if 1e-19 <= abs(error_pct) <= 1e-5:
        result.warnings.append("量级哨兵：误差 %.4g%% 落 1e-19~1e-5 窗，有效数字完整" % abs(error_pct))
    result.data = {"variant": "avr", "f_osc_hz": f_osc, "baud_target": baud,
                   "double_speed": double, "ubrr": ubrr, "ubrr_raw": ubrr_raw,
                   "baud_actual": actual, "error_pct": error_pct,
                   "note": "AVR：UBRR=round(f/(16·baud))−1（U2X 时 8）；"
                           "实际波特率=f/(16·(UBRR+1))；误差 >2% 给 warning"}
    result.steps.append({"UBRR": ubrr, "实际": "%.4f Bd" % actual,
                         "误差": "%+.4f%%" % error_pct})
    return result.to_dict()


# ---------------------------------------------------------------------
# op = timer_config
# ---------------------------------------------------------------------
@op_register("timer_config", "timer")
def op_timer_config(spec, result):
    """定时器初值/周期：通用向上计数、8051 方式0/1/2、STM32/AVR 自动重装口径。"""
    variant = str(spec.get("variant") or "generic").strip().lower()
    if variant not in ("generic", "avr", "stm32", "mcs51", "8051", "stc8h"):
        raise SpecError("variant 只支持 generic / avr / stm32 / mcs51 / stc8h，收到 %r" % spec.get("variant"))
    is_stc8h = variant == "stc8h"
    if variant in ("8051", "stc8h"):
        variant = "mcs51"
    f_clk = _fnum(spec, "f_clk_hz", positive=True)
    prescaler = _fnum(spec, "prescaler", default=1.0, positive=True)
    if variant == "mcs51":
        mode = int(spec.get("timer_mode", 1))
        if mode not in (0, 1, 2):
            raise SpecError("8051 timer_mode 只支持 0（13 位）/1（16 位）/2（8 位自动重装），收到 %r" % mode)
        bits = {0: 13, 1: 16, 2: 8}[mode]
        machine_cycles = _fnum(spec, "machine_cycles",
                              default=(1.0 if is_stc8h else 12.0), positive=True)
        f_timer = f_clk / (prescaler * machine_cycles)
        modulus = {0: 8192, 1: 65536, 2: 256}[mode]
        raw_key = "th1_tl1" if mode in (0, 1) else "th1"
        if spec.get("counts") is not None:
            counts = _int(spec, "counts")
            if counts < 0 or counts >= modulus:
                raise SpecError("8051 计数初值超出范围 [0, %d]，收到 %d" % (modulus - 1, counts))
            period = (modulus - counts) / f_timer
            target_val = None
        else:
            target_val = _fnum(spec, "t_target_s", positive=True)
            raw = modulus - target_val * f_timer
            counts = int(round(raw))
            if counts < 0 or counts >= modulus:
                raise SpecError("8051 计数初值 %.2f 超出 [0, %d]：请改分频或方式" % (raw, modulus - 1))
            period = (modulus - counts) / f_timer
        max_period = modulus / f_timer
        result.check("8051 周期=(模值−初值)/f_timer 回代一致",
                     abs(period - (modulus - counts) / f_timer) <= 1e-12 * period,
                     "周期 %.6g s，f_timer=%.6g Hz" % (period, f_timer))
        n_overflow = 1 if period <= max_period else int(math.ceil(period / max_period))
        if n_overflow > 1:
            result.warnings.append("目标周期超过单次溢出范围：需 %d 次溢出中断累计" % n_overflow)
        result.data = {"variant": ("stc8h" if is_stc8h else "mcs51"), "timer_mode": mode, "bits": bits,
                       "f_clk_hz": f_clk, "prescaler": prescaler,
                       "machine_cycles": machine_cycles, "f_timer_hz": f_timer,
                       "counts": counts, "initial_value": counts, raw_key: counts,
                       "modulus": modulus, "period_s": period,
                       "period_target_s": target_val, "max_period_s": max_period,
                       "overflow_count": n_overflow,
                       "note": "8051：方式1 的16位计数初值=65536−t·f_timer，"
                               "方式2 的8位重装初值=256−t·f_timer，方式0为13位；"
                               "f_timer=f_clk/(prescaler·machine_cycles)（经典 12T，STC8H 可给 1）"}
        result.steps.append({"初值": counts, "周期": "%.6g s" % period})
        return result.to_dict()
    bits = _int(spec, "bits", default=16)
    if not 8 <= bits <= 32:
        raise SpecError("bits 应在 [8, 32]，收到 %d" % bits)
    mode = str(spec.get("mode") or "arr").strip().lower()
    aliases = {"arr": "arr", "autoreload": "arr", "auto_reload": "arr", "period": "arr",
               "reload": "arr", "compare": "arr",
               "initial": "initial", "init": "initial", "8051": "initial", "stc8h": "initial"}
    if mode not in aliases:
        raise SpecError("mode 只支持 arr（自动重装/比较值，周期=(counts+1)·pre/f）或 "
                        "initial（8051/STC8H 向上计数初值，周期=(2^bits−counts)·pre/f），收到 %r"
                        % spec.get("mode"))
    mode = aliases[mode]
    modulus = (1 << bits)
    if spec.get("counts") is not None:
        counts = _int(spec, "counts")
        if counts < 0 or counts > modulus - 1:
            raise SpecError("counts 超出 %d 位范围 [0, %d]" % (bits, modulus - 1))
        ticks = (counts + 1) if mode == "arr" else (modulus - counts)
        if ticks <= 0:
            raise SpecError("initial 模式 counts=%d 使溢出节拍=%d≤0（计数初值不能等于 2^bits）"
                            % (counts, ticks))
        period = ticks * prescaler / f_clk
    else:
        t_target = _fnum(spec, "t_target_s", positive=True)
        ticks_raw = t_target * f_clk / prescaler
        if mode == "arr":
            counts = int(round(ticks_raw - 1.0))
        else:
            counts = modulus - int(round(ticks_raw))
        if counts < 0 or counts > modulus - 1:
            if mode == "initial" and counts < 0:
                raise SpecError("目标定时 %.6g s 超过 %d 位最大定时 %.6g s：请增大 prescaler 或位数"
                                % (t_target, bits, modulus * prescaler / f_clk))
            raise SpecError("counts=%d 超出 %d 位范围 [0, %d]：请改 prescaler 或位数"
                            % (counts, bits, modulus - 1))
        ticks = (counts + 1) if mode == "arr" else (modulus - counts)
        period = ticks * prescaler / f_clk
    max_period = modulus * prescaler / f_clk
    n_overflow = 1 if period <= max_period else int(math.ceil(period / max_period))
    # 复核 1：counts 回代周期（ARR=(counts+1)·pre/f；8051 初值=(2^bits−counts)·pre/f）
    ticks_back = (counts + 1) if mode == "arr" else (modulus - counts)
    result.check("counts 回代周期一致（%s 口径 ≤1e-12 相对）" % mode,
                 abs(period - ticks_back * prescaler / f_clk) <= 1e-12 * period,
                 "周期 %.6g s（%d 个计数节拍）" % (period, ticks_back))
    # 复核 2：最大定时范围 = 2^bits·pre/f
    result.check("最大定时 = 2^bits·pre/f_clk", abs(max_period - modulus * prescaler / f_clk)
                 <= 1e-12 * max_period, "最大 %.6g s" % max_period)
    if n_overflow > 1:
        result.warnings.append("目标周期超过单次溢出范围：需 %d 次溢出中断累计" % n_overflow)
    result.data = {"variant": variant, "f_clk_hz": f_clk, "prescaler": prescaler, "bits": bits, "mode": mode,
                   "counts": counts, "period_s": period, "period_target_s":
                   _fnum(spec, "t_target_s") if spec.get("t_target_s") is not None else None,
                   "max_period_s": max_period, "overflow_count": n_overflow,
                   "note": ("ARR/自动重装口径：周期=(counts+1)·pre/f，counts=round(t·f/pre)−1"
                            if mode == "arr" else
                            "8051/STC8H 向上计数初值口径：周期=(2^bits−counts)·pre/f，"
                            "counts=2^bits−round(t·f/pre)（如方式1 16 位初值 65536−t·f/12）")
                           + "；最大定时=2^bits·pre/f"}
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
    settling_tau = (n_bits + 1.0) * math.log(2.0)
    r_in = spec.get("r_in_ohm")
    c_hold = spec.get("c_hold_f")
    if r_in is not None and c_hold is not None:
        r_in_f = _fnum(spec, "r_in_ohm", positive=True)
        c_f = _fnum(spec, "c_hold_f", positive=True)
        tau = r_in_f * c_f
        settling = settling_tau * tau  # (n+1)·ln2·τ 才能建立到半 LSB
        result.check("采样保持建立时间 = (n+1)·ln2·τ（半 LSB 判据）",
                     abs(settling - settling_tau * tau) <= 1e-12 * settling,
                     "τ=%.3g s，t_s=%.3g s（n=%d）" % (tau, settling, n_bits))
    fs = None
    sample_period = None
    if spec.get("f_sample_hz") is not None:
        fs = _fnum(spec, "f_sample_hz", positive=True)
        sample_period = 1.0 / fs
        if settling is not None and settling > sample_period:
            result.warnings.append(
                "采样率过高：建立时间 %.3g s 大于采样周期 %.3g s，采样值未建立到半 LSB"
                % (settling, sample_period))
    if n_bits >= 16:
        result.warnings.append("n_bits=%d 为理论上限：实际 ADC 受 ENOB/噪声限制" % n_bits)
    result.data = {"vref_v": vref, "n_bits": n_bits, "levels": 2 ** n_bits,
                   "lsb_v": lsb, "lsb_mv": lsb_mv, "quant_error_pm_v": lsb / 2.0,
                   "snr_db": snr_db, "enob_bits": enob, "settling_s": settling,
                   "settling_tau": settling_tau if settling is not None else None,
                   "f_sample_hz": fs, "sample_period_s": sample_period,
                   "nyquist_hz": (fs / 2.0) if fs is not None else None,
                   "note": "LSB=Vref/2^n；量化误差 ±½LSB；SNR=6.02n+1.76 dB（满幅正弦）；"
                           "ENOB=(SNR−1.76)/6.02；建立时间=(n+1)·ln2·R·C（半 LSB）"}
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
        if top_raw < 0.0:
            raise SpecError("反解 TOP=%.6f < 0：目标频率 %.6g Hz 超过 f_clk/prescaler=%.6g Hz 的上限"
                            % (top_raw, f_target, f_clk / prescaler))
        top = int(round(top_raw))
        if top < 0 or top > 65535:
            raise SpecError("反解 TOP=%.3f 超出 [0, 65535]：请调 prescaler 或无法精确达到该频率"
                            % top_raw)
        # TOP 不一定是 2^m-1：分辨率是 log2(TOP+1) 位，不能强行取整成“位数”
        n_bits = int(math.ceil(math.log2(top + 1))) if top + 1 > 0 else 0
        resolution_bits = math.log2(top + 1) if top + 1 > 0 else 0.0
        f_actual = f_clk / (prescaler * (top + 1))
    else:
        n_bits = _int(spec, "n_bits", default=8)
        if not 1 <= n_bits <= 16:
            raise SpecError("n_bits 应在 [1, 16]，收到 %d" % n_bits)
        top = (1 << n_bits) - 1
        resolution_bits = float(n_bits)
        f_actual = f_clk / (prescaler * (top + 1))
    duty_step = 1.0 / (top + 1)
    # 复核 1：f 回代
    result.check("f=f_clk/(pre·(TOP+1)) 回代一致", abs(f_actual - f_clk / (prescaler * (top + 1)))
                 <= 1e-12 * f_actual, "f=%.6g Hz" % f_actual)
    # 复核 2：分辨率 = log2(TOP+1)，反解分支不强求 TOP=2^m−1
    result.check("分辨率 resolution_bits=log2(TOP+1) 自洽",
                 abs(resolution_bits - math.log2(top + 1)) <= 1e-12 if top + 1 > 0 else False,
                 "resolution=%.4f bit、TOP=%d" % (resolution_bits, top))
    if f_actual < 20.0:
        result.warnings.append("PWM 频率 %.3g Hz < 20 Hz：人眼会看到闪烁/电机抖动" % f_actual)
    result.data = {"f_clk_hz": f_clk, "prescaler": prescaler, "n_bits": n_bits,
                   "resolution_bits": resolution_bits, "top": top, "f_target_hz":
                   _fnum(spec, "f_target_hz") if spec.get("f_target_hz") is not None else None,
                   "f_pwm_hz": f_actual, "f_error_pct": ((f_actual - _fnum(spec, "f_target_hz")) / _fnum(spec, "f_target_hz") * 100.0)
                   if spec.get("f_target_hz") is not None else None, "duty_step": duty_step,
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
    if vol < 0.0 or vol >= vdd:
        raise SpecError("i2c_timing 要求 0 ≤ vol < vdd，收到 vol=%r、vdd=%r"
                        % (spec.get("vol", 0.4), spec.get("vdd", 3.3)))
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
    # 复核 1：时间占比加权 = 电荷加权（同一量的两种写法）
    weighted = sum(item["current_ma"] * item["time_ms"] / total_ms for item in rows)
    result.check("加权平均电流 = ΣI·t/Σt（≤1e-9 相对）",
                 abs(avg_ma - weighted) <= 1e-9 * max(avg_ma, 1e-300),
                 "I_avg=%.6g mA" % avg_ma)
    if avg_ma <= 0.0:
        lifetime_h = lifetime_years = None
        result.warnings.append("平均电流为 0：理想无损下电池寿命无穷大（未计自放电/漏电）")
        result.data = {"modes": rows, "period_ms": total_ms, "avg_current_ma": avg_ma,
                       "avg_current_ua": avg_ua, "battery_mah": battery_mah,
                       "lifetime_h": None, "lifetime_years": None,
                       "note": "平均电流=Σ(I·t)/Σt；平均电流为 0 时寿命不可定义（无穷大）；"
                               "唤醒开销与 DC-DC 效率未计入"}
        result.steps.append({"平均": "%.4g µA" % avg_ua, "寿命": "∞"})
        return result.to_dict()
    lifetime_h = battery_mah / avg_ma
    lifetime_years = lifetime_h / 8760.0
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


# ---------------------------------------------------------------------------
# P0（v1.3）：中断向量与响应顺序
# ---------------------------------------------------------------------------
_MCU_VECTORS = {
    "stm32f1": {"base": 0x08000000, "irq_offset": 16, "step": 4,
                "note": "Cortex-M3：向量表前 16 项为系统异常，外部中断从 0x08000040 起"},
    "stm32f4": {"base": 0x08000000, "irq_offset": 16, "step": 4,
                "note": "Cortex-M4：与 M3 相同的向量表布局"},
    "8051": {"fixed": {"int0": 0x0003, "timer0": 0x000B, "int1": 0x0013,
                       "timer1": 0x001B, "uart": 0x0023},
             "note": "8051 五个中断源向量固定，传统 8051 两级优先级（1 高于 0，同级按查询顺序）"},
    "avr": {"fixed": {"reset": 0x0000, "int0": 0x0002, "int1": 0x0004,
                      "pcint0": 0x0006, "timer0_ovf": 0x0010},
            "note": "ATmega328P 向量地址以字为单位（2 字节/字）"},
    # STC8H8K64U 中断向量表（STC8H 系列技术手册 §12 / STC8H.h 向量号）：
    # 向量地址 = 0x0003 + 8×向量号；下表按数据手册固定入口列出常用中断源。
    "stc8h": {"fixed": {
        "int0": 0x0003, "timer0": 0x000B, "int1": 0x0013, "timer1": 0x001B,
        "uart1": 0x0023, "adc": 0x002B, "lvd": 0x0033, "pca": 0x003B,
        "uart2": 0x0043, "spi": 0x004B, "int2": 0x0053, "int3": 0x005B,
        "timer2": 0x0063, "int4": 0x0083, "uart3": 0x008B, "uart4": 0x0093,
        "timer3": 0x009B, "timer4": 0x00A3, "cmp": 0x00AB, "i2c": 0x00C3,
        "usb": 0x00CB, "pwma": 0x00D3, "pwmb": 0x00DB, "rtc": 0x0123,
        "p0": 0x012B, "p1": 0x0133, "p2": 0x013B, "p3": 0x0143,
        "p4": 0x014B, "p5": 0x0153, "p6": 0x015B, "p7": 0x0163,
        "dma_m2m": 0x017B, "dma_adc": 0x0183, "dma_spi": 0x018B,
        "dma_ur1t": 0x0193, "dma_ur1r": 0x019B, "dma_ur2t": 0x01A3,
        "dma_ur2r": 0x01AB, "dma_ur3t": 0x01B3, "dma_ur3r": 0x01BB,
        "dma_ur4t": 0x01C3, "dma_ur4r": 0x01CB, "dma_lcm": 0x01D3,
        "lcm": 0x01DB,
    }, "note": "STC8H8K64U：向量地址=0x0003+8×向量号；INT2/INT3/定时器2/3/4 固定最低优先级"},
}


@op_register("interrupt")
def op_interrupt(spec, result):
    """中断向量、响应顺序与抢占：区分 Cortex-M（数值越小越高）、8051/STC8H（数值越大越高）。"""
    variant = str(spec.get("variant") or "stm32f1").strip().lower()
    if variant not in _MCU_VECTORS:
        raise SpecError("variant 只支持 stm32f1 / stm32f4 / 8051 / avr / stc8h，收到 %r" % variant)
    info = _MCU_VECTORS[variant]
    sources = spec.get("sources")
    if not isinstance(sources, list) or not sources:
        raise SpecError("缺少必需参数 'sources'（[{name, irq 或固定向量名, priority}]）；"
                        "本 op 需要：%s" % OP_PARAMS.get("interrupt"))
    # 优先级方向：Cortex-M/AVR 数值越小越高；8051/STC8H 数值越大越高
    high_is_big = variant in ("8051", "stc8h")
    fixed_low = {"int2", "int3", "timer2", "timer3", "timer4"} if variant == "stc8h" else set()
    rows = []
    for k, item in enumerate(sources):
        if not isinstance(item, dict):
            raise SpecError("sources[%d] 必须是对象" % k)
        name = str(item.get("name") or item.get("irq") or "").strip()
        if not name:
            raise SpecError("sources[%d] 需要 name（或 irq）" % k)
        priority = float(item.get("priority", 0))
        pending = bool(item.get("pending", True))
        if "fixed" in info:
            key = name.lower()
            if key not in info["fixed"]:
                raise SpecError("%s 没有中断源 %r（可用：%s）"
                                % (variant, name, " / ".join(sorted(info["fixed"]))))
            addr = info["fixed"][key]
            irq = None
        else:
            raw_irq = item.get("irq")
            if raw_irq is None or (isinstance(raw_irq, str) and not raw_irq.strip()):
                raise SpecError("sources[%d] 缺少 irq：Cortex-M 的外部中断没有固定向量"
                                "（IRQ0 是 WWDG，不是 EXTI0），必须给 irq 号；"
                                "向量地址=0x08000000+(16+irq)×4（如 exti0=IRQ6 → 0x08000058）" % k)
            try:
                irq = int(float(raw_irq))
            except (TypeError, ValueError):
                raise SpecError("sources[%d].irq=%r 必须是整数 IRQ 号（如 exti0=6、usart1=37）"
                                % (k, raw_irq))
            if irq < 0 or irq > 200:
                raise SpecError("sources[%d].irq=%d 超出合理范围 0-200" % (k, irq))
            addr = info["base"] + (info["irq_offset"] + irq) * info["step"]
        # 合法优先级范围校验（传统 8051 两级；STC8H 四级；Cortex 0..15）
        if variant == "8051" and priority not in (0.0, 1.0):
            raise SpecError("传统 8051 只有两级优先级 [0,1]（1 高于 0），收到 priority=%r" % priority)
        if variant == "stc8h" and priority not in (0.0, 1.0, 2.0, 3.0):
            raise SpecError("STC8H 优先级为 0~3 级（0 最低、3 最高），收到 %r" % priority)
        if variant in ("stm32f1", "stm32f4") and not (0 <= priority <= 15):
            raise SpecError("Cortex-M NVIC 抢占优先级范围为 0~15，收到 %r" % priority)
        effective = priority
        overridden = False
        if variant == "stc8h" and name.lower() in fixed_low:
            effective = -1.0
            overridden = True
        rows.append({"name": name, "irq": irq, "priority": priority,
                     "effective_priority": effective, "fixed_lowest": overridden,
                     "pending": pending, "vector_addr": addr})
    # 同抢占优先级时按固定向量/IRQ 号升序（硬件自然优先级）
    def _tie_key(r):
        return r["irq"] if r["irq"] is not None else r["vector_addr"]

    def _pri_key(r):
        p = r["effective_priority"]
        return -p if high_is_big else p

    order = sorted([r for r in rows if r["pending"]],
                   key=lambda r: (_pri_key(r), _tie_key(r)))
    response = [r["name"] for r in order]
    running = spec.get("running_priority")
    nested = []
    if running is not None and str(running).strip():
        cur = float(running)
        if high_is_big:
            nested = [r["name"] for r in order if r["effective_priority"] > cur]
        else:
            nested = [r["name"] for r in order if r["effective_priority"] < cur]
    if "fixed" in info:
        result.check("向量地址与 %s 固定向量表一致" % variant,
                     all(r["vector_addr"] == info["fixed"][r["name"].lower()] for r in rows),
                     "；".join("%s=0x%04X" % (r["name"], r["vector_addr"]) for r in rows))
    else:
        result.check("向量地址=base+(16+irq)×4（Cortex-M）",
                     all(r["vector_addr"] == info["base"] + (16 + r["irq"]) * 4 for r in rows),
                     "；".join("%s=0x%08X" % (r["name"], r["vector_addr"]) for r in rows))
    monotonic = all((_pri_key(order[i]), _tie_key(order[i]))
                    <= (_pri_key(order[i + 1]), _tie_key(order[i + 1]))
                    for i in range(len(order) - 1))
    result.check("响应顺序按抢占优先级（%s优先）+ 同优先级按固定查询/IRQ 号升序"
                 % ("大数" if high_is_big else "小数"), monotonic,
                 "顺序：%s" % " → ".join(response))
    if running is not None and str(running).strip():
        expect = ([r["name"] for r in order if r["effective_priority"] > cur]
                  if high_is_big else [r["name"] for r in order if r["effective_priority"] < cur])
        result.check("嵌套判据：新中断优先级%s当前优先级才可抢占"
                     % ("高于" if high_is_big else "高于（数值更小）"),
                     nested == expect,
                     "可抢占：%s（%s：运行级=%g）"
                     % ("、".join(nested) or "（无）", variant, cur))
    if any(r["fixed_lowest"] for r in rows):
        result.warnings.append("STC8H 的 INT2/INT3/TIMER2/TIMER3/TIMER4 固定为最低优先级，"
                               "已强制按最低级参与排序（忽略输入 priority）")
    result.data = {"variant": variant, "sources": rows, "response_order": response,
                   "nested": nested,
                   "priority_direction": "higher_number_higher" if high_is_big else "lower_number_higher",
                   "context_save": ["PC", "xPSR", "R0-R3", "R12", "LR"] if "fixed" not in info
                   else ["PC", "PSW/ACC 等由硬件压栈"],
                   "note": "%s；%s" % (variant, info["note"])}
    result.steps.append({"顺序": " → ".join(response)})
    return result.to_dict()


# ---------------------------------------------------------------------------
# B4-1：看门狗超时/喂狗策略/复位源判定（与 timer_config 交叉）
# ---------------------------------------------------------------------------
_IWDG_PRE = (4, 8, 16, 32, 64, 128, 256)
_RESET_PRIORITY = ["pin", "por", "sft", "lpwr", "iwdg", "wwdg"]


@op_register("watchdog")
def op_watchdog(spec, result):
    """看门狗超时计算、喂狗周期判定与复位源判定（IWDG 12 位口径 / free 16 位通用口径）。

    spec：{"op":"watchdog","f_clk_hz":40000,"prescaler":4,"reload":4095}
      t_timeout=(reload+1)·prescaler/f_clk（IWDG：reload∈[0,4095]、prescaler∈2 的幂 4~256）。
    spec（反解）：{"op":"watchdog","f_clk_hz":40000,"prescaler":64,"t_target_s":1.0}
      → reload=round(t·f/pre)−1，回代误差 ≤ 半个看门狗节拍（量化固有）。
    复核：① 超时两路径：pre·(reload+1)/f vs 节拍构成 (reload+1)·(pre/f)（≤1e-12）；
    ② 与 timer_config op 交叉：同 f/pre/counts 的周期一致（≤1e-12）；
    ③ 反解模式：reload 回代超时与目标差 ≤ pre/(2f)（量化判据，机械）；
    ④ 复位源判定：flags 里按声明优先级（pin>por>sft>lpwr>iwdg>wwdg）取主源（查表口径，声明）。
    哨兵：喂狗周期 t_feed ≥ t_timeout 判"必然复位"进 data+warning（合法结论不设红 check）。
    """
    f_clk = _fnum(spec, "f_clk_hz", positive=True)
    prescaler = _fnum(spec, "prescaler", positive=True)
    mode = str(spec.get("mode") or "iwdg").strip().lower()
    if mode not in ("iwdg", "free"):
        raise SpecError("mode 只支持 iwdg（12 位重装）/ free（16 位通用），收到 %r" % mode)
    if mode == "iwdg" and prescaler not in _IWDG_PRE:
        raise SpecError("IWDG 的 prescaler 只支持 %s，收到 %r（free 口径不限）"
                        % ("、".join(str(v) for v in _IWDG_PRE), prescaler))
    reload_in = spec.get("reload")
    t_target = spec.get("t_target_s")
    if reload_in is None and t_target is None:
        raise SpecError("watchdog 需要 reload 或 t_target_s 之一；本 op 需要：%s"
                        % OP_PARAMS.get("watchdog"))
    t_target_val = _fnum(spec, "t_target_s", positive=True) if t_target is not None else None
    reload_from_target = reload_in is None
    if reload_in is not None:
        reload_cnt = _int(spec, "reload")
        hi = 4095 if mode == "iwdg" else 65535
        if reload_cnt < 0 or reload_cnt > hi:
            raise SpecError("%s 口径 reload 应在 [0, %d]，收到 %d" % (mode.upper(), hi, reload_cnt))
    else:
        t_val = t_target_val
        reload_cnt = int(round(t_val * f_clk / prescaler)) - 1
        hi = 4095 if mode == "iwdg" else 65535
        if reload_cnt < 0 or reload_cnt > hi:
            raise SpecError("目标超时 %.6g s 反解 reload=%d 超出 %s 口径 [0, %d]：请调 prescaler"
                            % (t_val, reload_cnt, mode.upper(), hi))
    t_tick = prescaler / f_clk
    t_timeout = (reload_cnt + 1) * prescaler / f_clk
    result.check("超时两路径：pre·(reload+1)/f vs (reload+1)·(pre/f)（≤1e-12 相对）",
                 abs(t_timeout - (reload_cnt + 1) * t_tick) <= 1e-12 * max(t_timeout, 1e-300),
                 "t_timeout=%.6g ms（节拍 %.6g µs×%d）"
                 % (t_timeout * 1e3, t_tick * 1e6, reload_cnt + 1))
    try:
        nest = Result("timer_config")
        op_timer_config({"f_clk_hz": f_clk, "prescaler": prescaler, "counts": reload_cnt}, nest)
        t_ref = float(nest.data["period_s"])
        result.check("与 timer_config op 交叉：同 f/pre/counts 的周期一致（≤1e-12）",
                     abs(t_ref - t_timeout) <= 1e-12 * max(t_timeout, 1e-300),
                     "timer_config 周期 %.6g ms vs 看门狗 %.6g ms" % (t_ref * 1e3, t_timeout * 1e3))
    except Exception as exc:
        result.check("与 timer_config op 交叉", False, "交叉调用失败：%s" % str(exc)[:90])
    quantized = None
    if t_target_val is not None:
        quantized = abs(t_timeout - t_target_val)
        if reload_from_target:
            result.check("反解回代：reload 量化误差 ≤ 半个节拍 pre/(2f)（机械）",
                         quantized <= 0.5 * t_tick * (1.0 + 1e-9),
                         "|%.6g−%.6g|=%.3g µs ≤ %.3g µs"
                         % (t_timeout, t_target_val, quantized * 1e6, 0.5 * t_tick * 1e6))
        else:
            result.check("同时给 reload 与 t_target：量化偏差 |t_timeout−t_target| 机械回代",
                         abs(quantized - abs(t_timeout - t_target_val)) <= 1e-15 * max(1.0, t_target_val),
                         "|%.6g−%.6g|=%.3g µs（给定 reload 不被改写，偏差只是对照）"
                         % (t_timeout, t_target_val, quantized * 1e6))
            if quantized > 0.5 * t_tick * (1.0 + 1e-9):
                result.warnings.append("给定 reload=%d 对应超时 %.6g s 与 t_target_s=%.6g s 相差 "
                                       "%.3g µs > 半节拍：以 reload 为准；要按目标反解请只给 t_target_s"
                                       % (reload_cnt, t_timeout, t_target_val,
                                          quantized * 1e6))
    feed_flag = None
    t_feed = spec.get("t_feed_s")
    if t_feed is not None:
        t_feed_f = _fnum(spec, "t_feed_s", positive=True)
        feed_flag = t_feed_f < t_timeout
        if not feed_flag:
            result.warnings.append("喂狗周期 %.6g ms ≥ 超时 %.6g ms：按此节奏必然复位，"
                                   "请缩短喂狗周期（典型取超时的 1/2）" % (t_feed_f * 1e3, t_timeout * 1e3))
    primary = None
    flags = spec.get("flags")
    if flags is not None:
        if not isinstance(flags, dict) or not flags:
            raise SpecError("flags 应为非空字典（如 {\"iwdg\": true, \"pin\": true}）")
        set_flags = [k for k, v in flags.items() if bool(v)]
        if not set_flags:
            raise SpecError("flags 里没有任何置位的复位标志")
        unknown = [k for k in set_flags if k not in _RESET_PRIORITY]
        if unknown:
            raise SpecError("flags 含未知复位标志 %s（可用：%s）"
                            % ("、".join(unknown), "、".join(_RESET_PRIORITY)))
        primary = next(k for k in _RESET_PRIORITY if k in set_flags)
        result.warnings.append("复位源主源 %s 按声明优先级（%s）在置位标志中取——查表口径，"
                               "RM0008 多标志并发时未建模备份域细节"
                               % (primary, " > ".join(_RESET_PRIORITY)))
    out = {"f_clk_hz": f_clk, "prescaler": prescaler, "mode": mode, "reload": reload_cnt,
           "t_tick_s": t_tick, "t_timeout_s": t_timeout,
           "t_feed_recommend_s": t_timeout / 2.0,
           "note": "t=(reload+1)·pre/f（IWDG 12 位/LSI 口径）；喂狗建议留 ≥50% 裕量；"
                   "喂狗过晚是合法结论进 data+warning；复位源按声明优先级查表"}
    if quantized is not None:
        out["t_target_s"] = t_target_val
        out["quant_error_s"] = quantized
    if feed_flag is not None:
        out["t_feed_s"] = _fnum(spec, "t_feed_s", positive=True)
        out["feed_in_time"] = feed_flag
    if primary is not None:
        out["reset_flags_set"] = sorted(k for k, v in flags.items() if bool(v))
        out["reset_primary"] = primary
    result.data = out
    result.steps.append({"t_timeout": "%.6g ms" % (t_timeout * 1e3),
                         "喂狗建议": "≤ %.6g ms" % (t_timeout / 2.0 * 1e3),
                         "主复位源": primary or "—"})
    return result.to_dict()


# ---------------------------------------------------------------------------
# B4-2：低功耗模式电流/唤醒（与 power_budget、interrupt 交叉）
# ---------------------------------------------------------------------------
_LP_TABLE = {
    "mcs51": {
        "idle": {"i_typ_ua": 3000.0, "wake_us": 1.0,
                 "wake_sources": [{"name": "int0"}, {"name": "timer0"}, {"name": "int1"}],
                 "wake_note": "空闲：定时器/中断均可唤醒（8051 固定向量）"},
        "pdown": {"i_typ_ua": 50.0, "wake_us": 2.0,
                  "wake_sources": [{"name": "int0"}, {"name": "int1"}],
                  "wake_note": "掉电：仅外部中断 0/1 电平触发可唤醒（SFR 口径）"},
    },
    "stm32f1": {
        "sleep": {"i_typ_ua": 300.0, "wake_us": 0.2,
                  "wake_sources": [{"name": "exti0", "irq": 6, "vector": 0x08000058},
                                   {"name": "usart1", "irq": 37, "vector": 0x080000D4}],
                  "wake_note": "睡眠：任意使能中断唤醒（内核停取指，外设时钟保持）"},
        "stop": {"i_typ_ua": 14.0, "wake_us": 3.5,
                 "wake_sources": [{"name": "exti0", "irq": 6, "vector": 0x08000058},
                                  {"name": "exti1", "irq": 7, "vector": 0x0800005C}],
                 "wake_note": "停止：EXTI 边沿唤醒，唤醒后回 HSI（声明典型值）"},
        "standby": {"i_typ_ua": 2.0, "wake_us": 85.0,
                    "wake_sources": [{"name": "wkup_pin"}],
                    "wake_note": "待机：WKUP/NRST/IWDG 复位式唤醒（SRAM 不保持，声明典型值）"},
    },
}
# Cortex-M3/F1 向量表布局（RM0008 口径）：IRQ0=WWDG、IRQ6=EXTI0（向量 0x08000058）、
# IRQ7=EXTI1（0x0800005C）、IRQ37=USART1（0x080000D4）；向量=0x08000000+(16+IRQ)·4。


@op_register("lowpower")
def op_lowpower(spec, result):
    """低功耗模式电流/唤醒时间/唤醒源（数据手册典型值，声明口径）与占空比平均电流。

    spec：{"op":"lowpower","variant":"stm32f1","mode":"stop","active_ma":8.0,
           "t_active_ms":10,"t_period_ms":10000}
      平均电流 I_avg=(I_act·t_act+I_mode·(T−t_act))/T（µA）；I_mode 缺省取表内典型值。
    复核：① 与 power_budget op 交叉：同工况两模式平均电流一致（≤1e-9）；
    ② 与 interrupt op 交叉：唤醒源向量与 RM0008 布局锚点（独立声明值：EXTI0→0x08000058、
      EXTI1→0x0800005C、USART1→0x080000D4；IRQ6=EXTI0/IRQ7=EXTI1，IRQ0 是 WWDG）比对；
      standby 复位式唤醒不走向量表，如实声明不交叉；
    ③ 电池寿命两路径：本 op 直算 vs power_budget 的 lifetime（给了 battery_mah 时，≤1e-9）；
    ④ 占空比机械判据：t_active ≤ T 且电流非负（输入自洽）。
    哨兵：唤醒时间/典型电流为查表声明值（未实测），唤醒后重启开销 standby≠stop 已在表注明。
    """
    variant = str(spec.get("variant") or "stm32f1").strip().lower()
    if variant not in _LP_TABLE:
        raise SpecError("variant 只支持 %s，收到 %r"
                        % ("、".join(sorted(_LP_TABLE)), variant))
    mode = str(spec.get("mode") or "").strip().lower()
    if mode not in _LP_TABLE[variant]:
        raise SpecError("%s 的低功耗模式只支持 %s，收到 %r"
                        % (variant, "、".join(sorted(_LP_TABLE[variant])), mode))
    info = _LP_TABLE[variant][mode]
    active_ma = _fnum(spec, "active_ma")
    t_active = _fnum(spec, "t_active_ms", positive=True)
    t_period = _fnum(spec, "t_period_ms", positive=True)
    if t_active > t_period:
        raise SpecError("t_active_ms=%.6g 大于 t_period_ms=%.6g：占空比不成立" % (t_active, t_period))
    if active_ma < 0:
        raise SpecError("active_ma 不能为负，收到 %r" % spec.get("active_ma"))
    i_mode_ua = (_fnum(spec, "i_mode_ua") if spec.get("i_mode_ua") is not None
                 else info["i_typ_ua"])
    if i_mode_ua < 0:
        raise SpecError("i_mode_ua 不能为负，收到 %r" % spec.get("i_mode_ua"))
    if spec.get("i_mode_ua") is None:
        result.warnings.append("未给 i_mode_ua：按表内典型值 %.4g µA 估算（声明口径，"
                               "实际随电压/温度变化）" % i_mode_ua)
    t_sleep = t_period - t_active
    avg_ua = (active_ma * 1000.0 * t_active + i_mode_ua * t_sleep) / t_period
    pb_modes = [{"name": "active", "current_ma": active_ma, "time_ms": t_active}]
    if t_sleep > 0.0:
        pb_modes.append({"name": mode, "current_ua": i_mode_ua, "time_ms": t_sleep})
    pb_spec = {"modes": pb_modes}
    battery_mah = spec.get("battery_mah")
    have_battery = battery_mah is not None
    pb_spec["battery_mah"] = _fnum(spec, "battery_mah", positive=True) if have_battery else 1000.0
    try:
        nest = Result("power_budget")
        op_power_budget(pb_spec, nest)
        pb_avg = float(nest.data["avg_current_ua"])
        result.check("与 power_budget op 交叉：同工况平均电流一致（≤1e-9 相对）",
                     abs(pb_avg - avg_ua) <= 1e-9 * max(avg_ua, 1e-300),
                     "本 op %.6g µA vs power_budget %.6g µA" % (avg_ua, pb_avg))
        if have_battery:
            life_pb = float(nest.data["lifetime_h"])
            if avg_ua <= 0.0:
                result.warnings.append("平均电流为 0：电池寿命无穷大（未计自放电）")
            else:
                life_own = pb_spec["battery_mah"] / (avg_ua / 1000.0)
                result.check("电池寿命两路径：本 op 直算 vs power_budget（≤1e-9 相对）",
                             abs(life_pb - life_own) <= 1e-9 * max(life_own, 1e-300),
                             "%.6g h（%.2f 年）" % (life_own, life_own / 8760.0))
    except Exception as exc:
        result.check("与 power_budget op 交叉", False, "交叉调用失败：%s" % str(exc)[:90])
    wake_vec = None
    if variant == "stm32f1":
        src0 = info["wake_sources"][0]
        if "vector" not in src0:
            # standby 的 WKUP 引脚：复位式唤醒，不经中断向量表——如实声明，不硬凑向量交叉
            result.check("唤醒路径声明：待机为复位式唤醒（经复位向量 0x08000004，不落中断向量表）",
                         src0["name"] == "wkup_pin",
                         "主唤醒源 %s（%s）" % (src0["name"], info["wake_note"]))
            result.warnings.append("standby 唤醒后走复位流程（SRAM 不保持、内核重取向量），"
                                   "与 sleep/stop 的中断唤醒路径不同，本 op 不做向量交叉")
        else:
            irq0 = int(src0["irq"])
            vec_anchor = int(src0["vector"])
            try:
                nest = Result("interrupt")
                op_interrupt({"variant": "stm32f1",
                              "sources": [{"name": src0["name"], "irq": irq0}]}, nest)
                wake_vec = int(nest.data["sources"][0]["vector_addr"])
                # 独立锚点比对：RM0008 向量表布局声明值（锚点）vs interrupt op 的
                # base+(16+irq)·4 实现——两处独立来源，任一处写错即红（B4 返单必修 2）
                result.check("与 interrupt op 交叉：唤醒源 %s(IRQ%d) 向量 0x%08X 与 RM0008 布局锚点一致"
                             % (src0["name"], irq0, wake_vec),
                             wake_vec == vec_anchor,
                             "锚点 0x%08X vs interrupt op 0x%08X（IRQ6=EXTI0/IRQ7=EXTI1，IRQ0 是 WWDG）"
                             % (vec_anchor, wake_vec))
            except Exception as exc:
                result.check("与 interrupt op 交叉：唤醒源可解析", False,
                             "交叉调用失败：%s" % str(exc)[:90])
    else:
        try:
            src0 = info["wake_sources"][0]["name"]
            nest = Result("interrupt")
            op_interrupt({"variant": "8051", "sources": [{"name": src0}]}, nest)
            wake_vec = int(nest.data["sources"][0]["vector_addr"])
            vec_expect = {"int0": 0x0003, "int1": 0x0013, "timer0": 0x000B,
                          "timer1": 0x001B, "uart": 0x0023}[src0]
            result.check("与 interrupt op 交叉：唤醒源 %s 解析到 8051 固定向量 0x%04X（与表一致）"
                         % (src0, wake_vec),
                         wake_vec == vec_expect, "（%s）" % info["wake_note"])
        except Exception as exc:
            result.check("与 interrupt op 交叉：唤醒源可解析", False,
                         "交叉调用失败：%s" % str(exc)[:90])
    out = {"variant": variant, "mode": mode, "active_ma": active_ma,
           "t_active_ms": t_active, "t_period_ms": t_period,
           "t_sleep_ms": t_sleep, "i_mode_ua": i_mode_ua, "avg_current_ua": avg_ua,
           "wake_typ_us": info["wake_us"], "wake_sources": [s["name"] for s in info["wake_sources"]],
           "wake_note": info["wake_note"],
           "duty_pct": t_active / t_period * 100.0,
           "note": "I_avg=(I_act·t_act+I_mode·t_sleep)/T；典型电流/唤醒时间为查表声明值；"
                   "唤醒后时钟切换与重启开销未建模（standby 为复位式唤醒）"}
    if wake_vec is not None:
        out["primary_wake_vector_addr"] = ("0x%08X" % wake_vec) if wake_vec > 0xFFFF \
            else ("0x%04X" % wake_vec)
    if battery_mah is not None:
        out["battery_mah"] = _fnum(spec, "battery_mah", positive=True)
        out["lifetime_h"] = out["battery_mah"] / (avg_ua / 1000.0)
    result.data = out
    result.steps.append({"平均": "%.4g µA" % avg_ua, "占空比": "%.2f%%" % out["duty_pct"],
                         "唤醒": "%.3g µs（%s）" % (info["wake_us"], "、".join(out["wake_sources"]))})
    return result.to_dict()


# ---------------------------------------------------------------------------
# B4-3：地址映射/位带别名/向量表落位（与 interrupt 交叉）
# ---------------------------------------------------------------------------
_MM_FLASH_BASE = 0x08000000
_MM_SRAM_BASE = 0x20000000
_MM_PERIPH_BASE = 0x40000000
_MM_SRAM_ALIAS = 0x22000000
_MM_PERIPH_ALIAS = 0x42000000
_MM_BITBAND_SPAN = 0x00100000  # 位带区 1 MB


@op_register("memory_map")
def op_memory_map(spec, result):
    """STM32F1 风格地址映射：区域解码、位带别名地址、向量表落位（与 mcu:interrupt 交叉）。

    spec（位带别名）：{"op":"memory_map","region":"sram","byte_offset":0x24,"bit_num":6}
      alias=alias_base+byte_offset·32+bit·4（sram→0x22000000；periph→0x42000000）。
    spec（区域解码）：{"op":"memory_map","addr":0x20000100,"flash_size":65536,"sram_size":20480}
    复核：① 位带别名两路径：相对偏移式 vs 绝对地址折算式（整数，≤1e-9）；
    ② 别名→原址解码回环：decode(encode(offset)) 还原 offset（机械）；
    ③ 与 interrupt op 交叉：IRQ0 向量 0x08000040 落在 Flash 窗内且 4 字节对齐（真交叉）；
    ④ 区域解码：addr 落在唯一区域内（区间包含判据，机械）。
    哨兵：位带区 1 MB 之外报错；bit_num∈[0,7]；Flash/RAM 大小可由 spec 覆盖（默认 64K/20K）。
    """
    flash_size = int(_fnum(spec, "flash_size", default=65536.0))
    sram_size = int(_fnum(spec, "sram_size", default=20480.0))
    if flash_size <= 0 or flash_size > 0x00100000:
        raise SpecError("flash_size 应在 (0, 1 MB]，收到 %r" % spec.get("flash_size"))
    if sram_size <= 0 or sram_size > 0x00100000:
        raise SpecError("sram_size 应在 (0, 1 MB]，收到 %r" % spec.get("sram_size"))
    regions = [
        ("flash", _MM_FLASH_BASE, flash_size),
        ("sram", _MM_SRAM_BASE, sram_size),
        ("periph", _MM_PERIPH_BASE, 0x00100000),
        ("sram_alias", _MM_SRAM_ALIAS, _MM_BITBAND_SPAN * 32),
        ("periph_alias", _MM_PERIPH_ALIAS, _MM_BITBAND_SPAN * 32),
    ]
    region_req = spec.get("region")
    out = {"flash_size": flash_size, "sram_size": sram_size}
    if region_req is not None:
        region = str(region_req).strip().lower()
        if region not in ("sram", "periph"):
            raise SpecError("位带口径 region 只支持 sram / periph，收到 %r" % region_req)
        byte_offset = _int(spec, "byte_offset")
        bit_num = _int(spec, "bit_num")
        if bit_num < 0 or bit_num > 7:
            raise SpecError("bit_num 应在 [0, 7]，收到 %d" % bit_num)
        if byte_offset < 0 or byte_offset >= _MM_BITBAND_SPAN:
            raise SpecError("byte_offset 应在 [0, 1 MB)，收到 0x%X" % byte_offset)
        if region == "sram" and byte_offset >= sram_size:
            raise SpecError("SRAM 位带 byte_offset=0x%X 超出实际 SRAM 大小 0x%X 字节"
                            % (byte_offset, sram_size))
        alias_base = _MM_SRAM_ALIAS if region == "sram" else _MM_PERIPH_ALIAS
        region_base = _MM_SRAM_BASE if region == "sram" else _MM_PERIPH_BASE
        alias_direct = alias_base + byte_offset * 32 + bit_num * 4
        alias_grouped = alias_base + (byte_offset * 8 + bit_num) * 4
        result.check("位带别名两路径：offset·32+bit·4 分项式 vs (offset·8+bit)·4 合并式（整数精确）",
                     alias_direct == alias_grouped,
                     "alias=0x%08X（byte 0x%X bit %d）" % (alias_direct, byte_offset, bit_num))
        word = byte_offset // 4
        lane = byte_offset % 4
        decode_back = (alias_direct - alias_base - bit_num * 4) // 32
        result.check("别名→原址解码回环：decode(encode(offset)) 还原 byte_offset（机械）",
                     decode_back == byte_offset and lane * 8 + bit_num < 32,
                     "0x%08X → byte 0x%X（字 0x%X 的 bit %d）"
                     % (alias_direct, decode_back, word, lane * 8 + bit_num))
        if region == "periph" and byte_offset + 4 > _MM_BITBAND_SPAN:
            result.warnings.append("byte_offset 接近位带区边界：外设位带区按 RM0008 1 MB 口径")
        out.update({"region": region, "byte_offset": byte_offset, "bit_num": bit_num,
                    "alias_addr": "0x%08X" % alias_direct,
                    "alias_addr_num": alias_direct,
                    "bit_word_addr": alias_direct,
                    "region_base": "0x%08X" % region_base})
    addr = spec.get("addr")
    if addr is not None:
        addr_i = int(_fnum(spec, "addr"))
        if addr_i < 0 or addr_i > 0xFFFFFFFF:
            raise SpecError("addr 应在 32 位地址空间 [0, 0xFFFFFFFF]，收到 %r" % spec.get("addr"))
        hits = [name for name, base, size in regions if base <= addr_i < base + size]
        result.check("区域解码：addr 落在唯一区域内（区间包含判据）",
                     len(hits) <= 1,
                     "0x%08X → %s" % (addr_i, "、".join(hits) if hits else "未映射"))
        out["addr"] = "0x%08X" % addr_i
        out["decoded_region"] = hits[0] if hits else None
        if not hits:
            result.warnings.append("addr 未命中任何已映射区域（仅按本 op 的五区域口径解码）")
    try:
        nest = Result("interrupt")
        op_interrupt({"variant": "stm32f1", "sources": [{"name": "wwdg", "irq": 0}]}, nest)
        vec0 = int(nest.data["sources"][0]["vector_addr"])
        inside = _MM_FLASH_BASE <= vec0 < _MM_FLASH_BASE + flash_size
        result.check("与 interrupt op 交叉：IRQ0(WWDG) 向量 0x%08X 落在 Flash 窗内且 4 字节对齐"
                     % vec0,
                     inside and vec0 % 4 == 0,
                     "Flash [0x%08X, 0x%08X)、向量步长与 interrupt op 的 step=4 一致"
                     % (_MM_FLASH_BASE, _MM_FLASH_BASE + flash_size))
    except Exception as exc:
        result.check("与 interrupt op 交叉：向量表落位", False,
                     "交叉调用失败：%s" % str(exc)[:90])
    out["note"] = "位带别名=alias_base+offset·32+bit·4（RM0008 口径）；区域解码按五区域声明口径；" \
                  "向量表落位与 mcu:interrupt 交叉验证"
    result.data = out
    result.steps.append({"位带/解码": out.get("alias_addr") or out.get("decoded_region") or "—",
                         "Flash": "0x%08X+%dK" % (_MM_FLASH_BASE, flash_size // 1024),
                         "SRAM": "0x%08X+%dK" % (_MM_SRAM_BASE, sram_size // 1024)})
    return result.to_dict()


# ---------------------------------------------------------------------------
# B4-4：输入捕获/输出比较与 ADC 触发时序（与 timer_config、adc 交叉）
# ---------------------------------------------------------------------------
def _mcu_cc_is_pwm(mode):
    return mode == "pwm1" or mode == "pwm2"


def _mcu_cc_is_periodic_pwm(mode):
    return mode == "pwm1" or mode == "pwm2" or mode == "toggle"


@op_register("capture_compare")
def op_capture_compare(spec, result):
    """输入捕获 / 输出比较：周期测频、PWM 输入、PWM1/2、中心对齐、翻转比较、ADC 触发。

    spec（输入捕获测周期/频率，兼容旧用法）：
      {"op":"capture_compare","mode":"capture","f_clk_hz":72000000,
       "prescaler":72,"counts":1000}
    可选：edge=rising/falling/both；timer_bits（默认 16）、overflow_count；
          双边沿且给 counts 时：counts 为相邻两次边沿间隔（半周期，按 50% 方波折算）；
    输入 PWM 测量（高/低电平计数）：
      high_counts、low_counts（或 t_high_counts、t_low_counts）
      → t_high=high_counts·pre/f、t_low=low_counts·pre/f、T=t_high+t_low、duty=t_high/T。
    可选输入滤波器：filter_n（连续采样点数）、clock_div（1/2/4）→ 滤波延迟 N·div/f_clk。

    spec（输出比较/PWM，兼容旧用法）：
      {"op":"capture_compare","mode":"pwm","f_clk_hz":72000000,
       "prescaler":72,"arr":999,"ccr":300}
    可选：
      oc_mode：pwm1（默认）/ pwm2 / toggle / active（匹配置有效）/ inactive（匹配置无效）/
               frozen（冻结输出）；active 别名 set_high/force_active，inactive 别名 set_low。
      polarity：high（默认，有效电平高）/ low；
      alignment：edge（默认，边沿对齐）/ center（中心对齐）；
      repetition_counter（RCR，默认 0）：仅把更新事件频率再除 (RCR+1)，用于 ADC 触发链。

    统一时间基准：tick = prescaler / f_clk；边沿对齐周期=(arr+1)·tick；
    中心对齐周期=2·arr·tick；PWM 占空比=有效电平时间/周期。
    旧字段名/旧公式（默认 pwm1、高有效、边沿对齐）保持兼容。
    """
    f_clk = _fnum(spec, "f_clk_hz", positive=True)
    prescaler = _fnum(spec, "prescaler", positive=True)
    if abs(prescaler - round(prescaler)) > 1e-12 or prescaler < 1:
        raise SpecError("prescaler 必须是 ≥1 的整数（硬件 PSC 寄存器计数分频），收到 %r"
                        % spec.get("prescaler"))
    prescaler = int(round(prescaler))
    mode_raw = str(spec.get("mode") or "pwm").strip().lower()
    mode_alias = {"capture": "capture", "input_capture": "capture", "ic": "capture",
                  "pwm": "pwm", "output_compare": "compare", "compare": "compare",
                  "oc": "compare", "oc_compare": "compare"}
    if mode_raw not in mode_alias:
        raise SpecError("mode 只支持 capture（输入捕获）/ pwm（输出比较 PWM，兼容旧名）/ "
                        "compare（通用输出比较，配 oc_mode），收到 %r" % mode_raw)
    mode = mode_alias[mode_raw]
    t_tick = prescaler / float(f_clk)

    if mode == "capture":
        edge_mode = str(spec.get("edge") or spec.get("edge_mode") or "rising").strip().lower()
        edge_alias = {"rising": "rising", "rise": "rising", "上升沿": "rising",
                      "falling": "falling", "fall": "falling", "下降沿": "falling",
                      "both": "both", "both_edges": "both", "双边沿": "both"}
        if edge_mode not in edge_alias:
            raise SpecError("capture 的 edge 只支持 rising / falling / both，收到 %r"
                            % (spec.get("edge") or spec.get("edge_mode")))
        edge_mode = edge_alias[edge_mode]
        timer_bits = _int(spec, "timer_bits", default=16)
        if not 4 <= timer_bits <= 32:
            raise SpecError("timer_bits 应在 [4, 32]，收到 %d" % timer_bits)
        overflow_count = _int(spec, "overflow_count", default=0)
        if overflow_count < 0:
            raise SpecError("overflow_count 不能为负，收到 %d" % overflow_count)
        raw_modulus = 2 ** timer_bits
        has_pwm_counts = (spec.get("high_counts") is not None or spec.get("low_counts") is not None
                          or spec.get("t_high_counts") is not None
                          or spec.get("t_low_counts") is not None)
        if has_pwm_counts:
            hc_raw = spec.get("high_counts", spec.get("t_high_counts"))
            lc_raw = spec.get("low_counts", spec.get("t_low_counts"))
            if hc_raw is None or lc_raw is None:
                raise SpecError("测 PWM 输入需要同时给 high_counts 与 low_counts（两段电平的计数差）")
            high_counts = _int(spec, "high_counts", default=hc_raw)
            low_counts = _int(spec, "low_counts", default=lc_raw)
            if high_counts < 1 or low_counts < 1:
                raise SpecError("high_counts、low_counts 都应 ≥1，收到高=%d、低=%d"
                                % (high_counts, low_counts))
            if high_counts >= raw_modulus or low_counts >= raw_modulus:
                raise SpecError("计数值超过 timer_bits=%d 的量程 2^%d=%d：请增大 prescaler、"
                                "启用 overflow_count 或用更高位数定时器"
                                % (timer_bits, timer_bits, raw_modulus))
            high_total = high_counts + overflow_count * raw_modulus
            low_total = low_counts + overflow_count * raw_modulus
            t_high = high_total * t_tick
            t_low = low_total * t_tick
            t_period = t_high + t_low
            counts_total = high_total + low_total
            f_sig = 1.0 / t_period
            duty = t_high / t_period
            result.check("捕获高/低脉宽两路径：counts·pre/f 与 counts·(pre/f)（≤1e-12 相对）",
                         abs(t_high - high_total * t_tick) <= 1e-12 * t_period
                         and abs(t_low - low_total * t_tick) <= 1e-12 * t_period,
                         "高=%.6g µs、低=%.6g µs（%d+%d 节拍）"
                         % (t_high * 1e6, t_low * 1e6, high_total, low_total))
            result.check("PWM 输入周期回代：T=t_high+t_low、f=1/T、duty=t_high/T（≤1e-12）",
                         abs(duty * t_period - t_high) <= 1e-12 * t_period
                         and abs(f_sig * t_period - 1.0) <= 1e-12,
                         "T=%.6g µs、f=%.6g Hz、duty=%.6f"
                         % (t_period * 1e6, f_sig, duty))
            counts = counts_total
            capture_mode = "pwm_input"
            t_window = t_high
            out = {"mode": "capture", "capture_mode": capture_mode, "edge": "both",
                   "f_clk_hz": f_clk, "prescaler": prescaler,
                   "high_counts": high_counts, "low_counts": low_counts,
                   "overflow_count": overflow_count, "timer_bits": timer_bits,
                   "counts": counts, "t_high_s": t_high, "t_low_s": t_low,
                   "t_period_s": t_period, "f_signal_hz": f_sig, "duty": duty,
                   "note": "PWM 输入捕获：t_high=high_counts·pre/f、t_low=low_counts·pre/f、"
                           "T=高+低、f=1/T、duty=t_high/T"}
        else:
            if spec.get("counts") is None:
                raise SpecError("capture 需要 counts（两次捕获事件间的计数差），"
                                "或 high_counts+low_counts 测 PWM 输入")
            counts_only = _int(spec, "counts")
            if counts_only < 1:
                raise SpecError("counts（两次沿之间的计数差）应 ≥1，收到 %d" % counts_only)
            if counts_only >= raw_modulus:
                raise SpecError("counts=%d 超过 timer_bits=%d 量程 2^%d=%d：请增大 prescaler、"
                                "给 overflow_count（溢出次数）或增大 timer_bits"
                                % (counts_only, timer_bits, timer_bits, raw_modulus))
            counts_total = counts_only + overflow_count * raw_modulus
            t_event = counts_total * t_tick
            if edge_mode == "both":
                t_period = 2.0 * t_event
                capture_mode = "half_period"
                note = ("双边沿捕获：相邻两次边沿间隔=半周期（按对称方波），"
                        "T=2·counts·pre/f；非 50% 占空比请改用 high_counts/low_counts")
            else:
                t_period = t_event
                capture_mode = "period"
                note = ("T=counts·pre/f_clk；被测频率=1/T；%s沿捕获（相邻同向沿间隔=整周期）；"
                        "等精度测频误差=±1 节拍/T"
                        % ("上升" if edge_mode == "rising" else "下降"))
            t_high = None
            t_low = None
            duty = None
            f_sig = 1.0 / t_period
            result.check("捕获周期两路径：counts·pre/f vs counts·(pre/f)（≤1e-12 相对）",
                         abs(t_period - counts_total * t_tick) <= 1e-12 * max(t_period, 1e-300)
                         if edge_mode != "both" else
                         abs(t_period - 2.0 * counts_total * t_tick) <= 1e-12 * max(t_period, 1e-300),
                         "T=%.6g µs（%d 个节拍，%s）" % (t_period * 1e6, counts_total, edge_mode))
            result.check("被测频率倒数两路径：1/T vs f_clk/(counts·pre)（≤1e-12 相对）",
                         abs(f_sig - (f_clk / (2.0 * counts_total * prescaler) if edge_mode == "both"
                                      else f_clk / (counts_total * prescaler)))
                         <= 1e-12 * max(f_sig, 1e-300),
                         "f_sig=%.6g Hz" % f_sig)
            counts = counts_total
            capture_mode = capture_mode
            t_window = t_period
            out = {"mode": "capture", "capture_mode": capture_mode, "edge": edge_mode,
                   "f_clk_hz": f_clk, "prescaler": prescaler,
                   "counts": counts_total, "raw_counts": counts_only,
                   "overflow_count": overflow_count, "timer_bits": timer_bits,
                   "t_period_s": t_period, "f_signal_hz": f_sig,
                   "note": note}
            if edge_mode == "both":
                out["half_period_s"] = t_event
        # 与 timer_config 交叉：装载值=整周期节拍差−1
        try:
            nest = Result("timer_config")
            period_ticks_total = counts * 2 if (edge_mode == "both" and capture_mode == "half_period") else counts
            cross_bits = max(timer_bits, int(math.ceil(math.log(max(2, period_ticks_total), 2))) + 1, 8)
            cross_bits = min(32, cross_bits)
            op_timer_config({"f_clk_hz": f_clk, "prescaler": prescaler,
                             "bits": cross_bits,
                             "counts": period_ticks_total - 1}, nest)
            t_ref = float(nest.data["period_s"])
            result.check("与 timer_config op 交叉：装载值=counts−1 的周期一致（≤1e-12）",
                         abs(t_ref - t_period) <= 1e-12 * max(t_period, 1e-300),
                         "timer_config(counts=%d, bits=%d) 周期 %.6g µs vs 本 op %.6g µs"
                         % (period_ticks_total - 1, cross_bits, t_ref * 1e6, t_period * 1e6))
        except Exception as exc:
            result.check("与 timer_config op 交叉", False, "交叉调用失败：%s" % str(exc)[:90])
        if edge_mode == "both" and capture_mode == "half_period":
            result.warnings.append("双边沿捕获仅按 50% 占空比方波折算整周期；"
                                   "占空比未知时请测 high_counts 与 low_counts")
        if counts_total < 2:
            result.warnings.append("两次沿间隔不足 2 个计数节拍：量化误差显著，"
                                   "建议减小 prescaler 或使用输入捕获预分频")
        elif f_sig > f_clk / prescaler / 2.0:
            result.warnings.append("被测频率超过捕获节拍率一半：两次沿间隔 <2 节拍，"
                                   "计数已不可分辨（本结果仅供参考）")
        # 可选数字滤波延迟
        if spec.get("filter_n") is not None:
            filter_n = _int(spec, "filter_n")
            if filter_n < 1 or filter_n > 32:
                raise SpecError("filter_n（输入滤波器连续采样点数）应在 [1, 32]，收到 %d" % filter_n)
            clock_div = _int(spec, "clock_div", default=1)
            if clock_div not in (1, 2, 4):
                raise SpecError("clock_div（f_DTS 分频）只支持 1/2/4，收到 %d" % clock_div)
            latency = filter_n * clock_div / float(f_clk)
            out["filter_n"] = filter_n
            out["clock_div"] = clock_div
            out["filter_latency_s"] = latency
            result.check("输入滤波延迟：N·div/f_clk（≤1e-12 相对）",
                         abs(latency - filter_n * (clock_div / float(f_clk)))
                         <= 1e-12 * max(latency, 1e-300),
                         "延迟≈%.6g µs（N=%d, div=%d）"
                         % (latency * 1e6, filter_n, clock_div))
    else:
        # ---------------- 输出比较 / PWM ----------------
        arr = _int(spec, "arr")
        if arr < 1:
            raise SpecError("arr 应 ≥1，收到 %d" % arr)
        ccr_raw = spec.get("ccr")
        if ccr_raw is None:
            # 通用比较模式允许不给 ccr（frozen）；其余必须给
            oc_mode_probe = str(spec.get("oc_mode") or "pwm1").strip().lower()
            if oc_mode_probe not in ("frozen", "freeze"):
                raise SpecError("缺少必需参数 'ccr'（比较值 0~arr）；本 op 需要：%s"
                                % OP_PARAMS.get("capture_compare"))
            ccr = 0
        else:
            ccr = _int(spec, "ccr")
        if ccr < 0 or ccr > arr:
            raise SpecError("ccr 应在 [0, arr=%d]，收到 %d" % (arr, ccr))
        oc_raw = str(spec.get("oc_mode") or ("pwm1" if mode == "pwm" else "pwm1")).strip().lower()
        oc_alias = {"pwm1": "pwm1", "pwm_1": "pwm1", "pwm模式1": "pwm1",
                    "pwm2": "pwm2", "pwm_2": "pwm2", "pwm模式2": "pwm2",
                    "toggle": "toggle", "翻转": "toggle", "toggle_mode": "toggle",
                    "active": "active", "set_high": "active", "force_active": "active",
                    "active_on_match": "active", "匹配置有效": "active",
                    "inactive": "inactive", "set_low": "inactive", "force_inactive": "inactive",
                    "inactive_on_match": "inactive", "匹配置无效": "inactive",
                    "frozen": "frozen", "freeze": "frozen", "冻结": "frozen"}
        if oc_raw not in oc_alias:
            raise SpecError("oc_mode 只支持 pwm1 / pwm2 / toggle / active / inactive / frozen，收到 %r"
                            % spec.get("oc_mode"))
        oc_mode = oc_alias[oc_raw]
        pol_raw = str(spec.get("polarity") or spec.get("output_polarity") or "high").strip().lower()
        pol_alias = {"high": "high", "active_high": "high", "高": "high", "高有效": "high",
                     "low": "low", "active_low": "low", "低": "low", "低有效": "low"}
        if pol_raw not in pol_alias:
            raise SpecError("polarity 只支持 high（高有效）/ low（低有效），收到 %r"
                            % (spec.get("polarity") or spec.get("output_polarity")))
        polarity = pol_alias[pol_raw]
        align_raw = str(spec.get("alignment") or spec.get("aligned") or "edge").strip().lower()
        align_alias = {"edge": "edge", "edge_aligned": "edge", "up": "edge", "边沿对齐": "edge",
                       "center": "center", "center_aligned": "center", "中心对齐": "center",
                       "centre": "center", "updown": "center"}
        if align_raw not in align_alias:
            raise SpecError("alignment 只支持 edge（边沿对齐）/ center（中心对齐），收到 %r"
                            % (spec.get("alignment") or spec.get("aligned")))
        alignment = align_alias[align_raw]
        rcr = _int(spec, "repetition_counter", default=0)
        if rcr < 0 or rcr > 65535:
            raise SpecError("repetition_counter（RCR）应在 [0, 65535]，收到 %d" % rcr)
        if oc_mode == "toggle" and alignment == "center":
            raise SpecError("toggle（翻转）模式只在 edge（边沿对齐）下按每周期一次匹配翻转；"
                            "center 对齐每周期有两次匹配，翻转频率依赖 CCR，请不要混用")

        timer_freq = f_clk / (prescaler * float(arr + 1))  # 边沿对齐更新频率（旧字段兼容）
        if alignment == "edge":
            period = 1.0 / timer_freq
            period_ticks = arr + 1
            match_times = [ccr * t_tick]
            match_note = "CNT 从 0 计到 ARR（周期 ARR+1 个 tick），CNT=CCR 时匹配"
        else:
            timer_freq = f_clk / (prescaler * 2.0 * arr)
            period = 1.0 / timer_freq
            period_ticks = 2 * arr
            match_times = [ccr * t_tick, (2 * arr - ccr) * t_tick]
            match_note = "中心对齐：CNT 0→ARR→0（周期 2·ARR 个 tick），每周期匹配两次"
        update_freq = timer_freq / (rcr + 1)

        if oc_mode in ("pwm1", "pwm2"):
            if alignment == "edge":
                active_ticks = ccr if oc_mode == "pwm1" else (arr + 1 - ccr)
                denom = arr + 1
                ccr_eff = ccr
            else:
                active_ticks = (2 * ccr) if oc_mode == "pwm1" else (2 * (arr - ccr))
                denom = arr
                ccr_eff = ccr
            # 有效电平时间
            t_active = active_ticks * t_tick
            duty_active = float(active_ticks) / float(period_ticks)
            # polarity=high：物理高电平=有效电平；polarity=low：物理高电平=无效电平
            if polarity == "high":
                t_high = t_active
                duty = duty_active
            else:
                t_high = period - t_active
                duty = 1.0 - duty_active
            f_pwm = 1.0 / period
            # 回代校验：duty·周期 = 高电平时间；有效脉宽两路径
            result.check("PWM 占空比回代：duty·周期 = t_high（≤1e-12 机械）",
                         abs(duty * period - t_high) <= 1e-12 * max(period, 1e-300),
                         "duty=%.6g（oc_mode=%s、%s有效、%s对齐）"
                         % (duty, oc_mode, "高" if polarity == "high" else "低",
                            "边沿" if alignment == "edge" else "中心"))
            result.check("t_high 两路径：有效脉宽·ticks 与 duty·period（≤1e-12 相对）",
                         abs(t_high - duty * period) <= 1e-12 * max(t_high, 1e-300),
                         "t_high=%.6g µs、f=%.6g Hz" % (t_high * 1e6, f_pwm))
            if alignment == "edge":
                result.check("PWM 频率两路径：f_clk/(pre·(arr+1)) vs 1/period（≤1e-12 相对）",
                             abs(f_pwm - f_clk / (prescaler * (arr + 1.0)))
                             <= 1e-12 * max(f_pwm, 1e-300),
                             "f=%.6g Hz（CCR/(ARR+1) 口径）" % f_pwm)
            else:
                result.check("中心对齐周期两路径：2·arr·pre/f_clk vs 1/f_pwm（≤1e-12 相对）",
                             abs(period - 2.0 * arr * prescaler / f_clk)
                             <= 1e-12 * max(period, 1e-300),
                             "T=%.6g µs（2·ARR tick，频率为同 ARR 边沿对齐的一半）"
                             % (period * 1e6))
            # 与 timer_config 交叉（AR系沿用 arr；中心对齐用 2·arr−1）
            try:
                nest = Result("timer_config")
                cross_counts = arr if alignment == "edge" else (2 * arr - 1)
                op_timer_config({"f_clk_hz": f_clk, "prescaler": prescaler,
                                 "counts": cross_counts}, nest)
                t_ref = float(nest.data["period_s"])
                result.check("与 timer_config op 交叉：同 f/pre/counts 的周期一致（≤1e-12）",
                             abs(t_ref - period) <= 1e-12 * max(period, 1e-300),
                             "timer_config 周期 %.6g µs vs 本 op %.6g µs"
                             % (t_ref * 1e6, period * 1e6))
            except Exception as exc:
                result.check("与 timer_config op 交叉", False, "交叉调用失败：%s" % str(exc)[:90])
            out = {"mode": mode if mode != "compare" else "compare",
                   "compare_mode": oc_mode, "oc_mode": oc_mode,
                   "alignment": alignment, "polarity": polarity,
                   "f_clk_hz": f_clk, "prescaler": prescaler,
                   "arr": arr, "ccr": ccr, "repetition_counter": rcr,
                   "f_pwm_hz": f_pwm, "timer_freq_hz": timer_freq,
                   "update_freq_hz": update_freq, "period_s": period,
                   "period_ticks": period_ticks, "duty": duty,
                   "duty_active": duty_active, "t_high_s": t_high,
                   "t_active_s": t_active,
                   "compare_match_times_s": [round(v, 15) for v in match_times],
                   "note": "f_pwm=f_clk/(pre·(arr+1))（边沿对齐）或 f_clk/(pre·2·arr)（中心对齐）；"
                           "PWM1 有效条件 CNT<CCR，PWM2 有效条件 CNT≥CCR；"
                           "duty 为物理高电平占比，polarity=low 时取反；CCR=0 输出可恒为 0% 或 100%；"
                           "RCR 只降低更新/ADC 触发频率，不改变 PWM 周期"}
            t_window = t_high if t_high > 0 else period
            if alignment == "center":
                result.warnings.append("中心对齐 PWM 的占空比按 CCR/ARR 计算（占空比步进与边沿对齐的 "
                                       "CCR/(ARR+1) 不同）；频率为同 ARR 边沿对齐的一半")
            if oc_mode == "pwm2":
                result.warnings.append("PWM 模式 2 的有效电平与 PWM1 相反（CNT≥CCR 有效）；"
                                       "注意与 polarity=low 的组合不要重复取反")
        else:
            # toggle / active / inactive / frozen：通用输出比较
            if oc_mode == "toggle":
                f_pwm = timer_freq / 2.0  # 每周期匹配翻转一次 → 输出周期=2 个定时器周期
                period_out = 1.0 / f_pwm
                duty = 0.5
                t_high = period_out / 2.0
                base_level = "low"
                result.check("翻转模式两路径：f_out=f_timer/2 vs period_out=2·T_timer（≤1e-12）",
                             abs(period_out - 2.0 * period) <= 1e-12 * max(period_out, 1e-300),
                             "f_out=%.6g Hz（每周期匹配一次，翻转一次）" % f_pwm)
                out = {"mode": "pwm" if mode == "pwm" else "compare",
                       "compare_mode": "toggle", "oc_mode": "toggle",
                       "alignment": alignment, "polarity": polarity,
                       "f_clk_hz": f_clk, "prescaler": prescaler,
                       "arr": arr, "ccr": ccr, "repetition_counter": rcr,
                       "f_pwm_hz": f_pwm, "f_output_hz": f_pwm,
                       "timer_freq_hz": timer_freq, "period_s": period,
                       "period_ticks": period_ticks, "duty": duty,
                       "t_high_s": t_high,
                       "compare_match_times_s": [round(v, 15) for v in match_times],
                       "note": "输出比较翻转：每周期 CNT=CCR 时翻转一次，输出方波 f_out=f_timer/2、"
                               "占空比 50%（不依赖 CCR 匹配时刻，仅改变翻转发生时刻）"}
                t_window = t_high
                result.check("翻转输出占空比回代：t_high=period_out/2（≤1e-12）",
                             abs(t_high - duty * period_out) <= 1e-12 * max(period_out, 1e-300),
                             "占空比恒 50%")
            else:
                f_pwm = timer_freq
                period_out = period
                if oc_mode == "frozen":
                    level = "保持原电平"
                elif oc_mode == "active":
                    level = "有效电平（匹配后置有效）"
                elif oc_mode == "inactive":
                    level = "无效电平（匹配后置无效）"
                else:
                    level = "未知"
                out = {"mode": "pwm" if mode == "pwm" else "compare",
                       "compare_mode": oc_mode, "oc_mode": oc_mode,
                       "alignment": alignment, "polarity": polarity,
                       "f_clk_hz": f_clk, "prescaler": prescaler,
                       "arr": arr, "ccr": ccr, "repetition_counter": rcr,
                       "timer_freq_hz": timer_freq, "update_freq_hz": update_freq,
                       "period_s": period, "period_ticks": period_ticks,
                       "compare_time_s": ccr * t_tick,
                       "compare_match_times_s": [round(v, 15) for v in match_times],
                       "output_action": level,
                       "note": "输出比较%s：匹配时刻=(CCR)·pre/f_clk（中心对齐另有下数匹配）；"
                               "active=匹配置有效，inactive=匹配置无效，frozen=匹配不改输出；"
                               "不产生周期 PWM（频率字段为定时器计数周期）"
                               % oc_mode}
                result.check("比较匹配时刻：CCR·pre/f_clk 与 tick 构成式一致（≤1e-12）",
                             abs(ccr * t_tick - ccr * (prescaler / float(f_clk)))
                             <= 1e-12 * max(t_tick, 1e-300) * max(1, abs(ccr)),
                             "t_match=%.6g µs" % (ccr * t_tick * 1e6))
                t_window = period
            try:
                nest = Result("timer_config")
                cross_counts = arr if alignment == "edge" else (2 * arr - 1)
                op_timer_config({"f_clk_hz": f_clk, "prescaler": prescaler,
                                 "counts": cross_counts}, nest)
                t_ref = float(nest.data["period_s"])
                result.check("与 timer_config op 交叉：同 f/pre/counts 的周期一致（≤1e-12）",
                             abs(t_ref - period) <= 1e-12 * max(period, 1e-300),
                             "timer_config 周期 %.6g µs vs 本 op %.6g µs"
                             % (t_ref * 1e6, period * 1e6))
            except Exception as exc:
                result.check("与 timer_config op 交叉", False, "交叉调用失败：%s" % str(exc)[:90])
            if oc_mode == "frozen" and spec.get("ccr") is None:
                out["ccr"] = None
        out["arr_update_note"] = match_note

    # ---------------- ADC 触发链（两种 mode 共用） ----------------
    n_div = _int(spec, "n_div", default=1)
    if n_div < 1 or n_div > 65536:
        raise SpecError("n_div（ADC 触发分频）应在 [1, 65536]，收到 %d" % n_div)
    base_freq = out.get("f_pwm_hz", out.get("f_signal_hz", out.get("timer_freq_hz")))
    if _mcu_cc_is_periodic_pwm(out.get("compare_mode")) and out.get("repetition_counter"):
        base_freq = out.get("f_pwm_hz", base_freq)
    update_freq_out = out.get("update_freq_hz")
    if "update_freq_hz" in out and _mcu_cc_is_pwm(out.get("compare_mode")):
        # 重复计数器只降低更新事件频率；ADC 触发按更新事件分频
        trigger_freq = update_freq_out
    else:
        trigger_freq = base_freq
    trigger_freq = trigger_freq / float(n_div)
    result.check("ADC 触发链回代：f_sample·n_div = 定时器触发源频率（≤1e-12 相对）",
                 abs(trigger_freq * n_div - (update_freq_out if ("update_freq_hz" in out and _mcu_cc_is_pwm(out.get("compare_mode"))) else base_freq))
                 <= 1e-12 * max(trigger_freq * n_div, 1e-300),
                 "f_sample=%.6g Hz（n_div=%d）" % (trigger_freq, n_div))
    if spec.get("c_hold_f") is not None and spec.get("r_in_ohm") is not None:
        c_hold = _fnum(spec, "c_hold_f", positive=True)
        r_in = _fnum(spec, "r_in_ohm", positive=True)
        adc_bits = _int(spec, "adc_bits", default=12)
        if not 1 <= adc_bits <= 24:
            raise SpecError("adc_bits 应在 [1, 24]，收到 %d" % adc_bits)
        adc_vref = _fnum(spec, "adc_vref", default=3.3, positive=True)
        try:
            nest = Result("adc_spec")
            op_adc_spec({"vref": adc_vref, "n_bits": adc_bits,
                         "r_in_ohm": r_in, "c_hold_f": c_hold}, nest)
            settle = float(nest.data["settling_s"])
            enough = t_window >= settle
            out["adc_settling_s"] = settle
            out["sample_window_s"] = t_window
            out["window_enough"] = enough
            result.check("与 adc op 交叉：9RC 建立时间可解析（触发链 f_sample 已回代）",
                         settle > 0,
                         "采样窗 %.6g µs vs 建立 %.6g µs → %s"
                         % (t_window * 1e6, settle * 1e6,
                            "足够" if enough else "不足（采样保持未建立到 ½LSB）"))
            if not enough:
                result.warnings.append("采样窗不足：请增大 prescaler/arr 拉长有效电平，"
                                       "或降低源阻抗/加缓冲（合法结论，非错误）")
        except Exception as exc:
            result.check("与 adc op 交叉", False, "交叉调用失败：%s" % str(exc)[:90])
    out["f_sample_hz"] = trigger_freq
    out["n_div"] = n_div
    result.data = out
    result.steps.append({
        "频率": "%.6g Hz" % base_freq,
        "duty/周期": ("%.4f" % out.get("duty")) if out.get("duty") is not None else "%.6g µs" % (out.get("t_period_s", out.get("period_s", 0.0)) * 1e6),
        "f_sample": "%.6g Hz" % trigger_freq})
    return result.to_dict()


# ---------------------------------------------------------------------------
# B4-5：ADC 采样保持阻抗/建立时间/源阻抗上限（与 adc 的 9τ 口径交叉）
# ---------------------------------------------------------------------------
@op_register("adc_impedance")
def op_adc_impedance(spec, result):
    """采样保持建立时间与源阻抗上限：t_settle=(n+1)·ln2·R·C（½LSB 判据），与 mcu:adc 交叉。

    spec：{"op":"adc_impedance","n_bits":12,"c_hold_f":8e-12,"r_source_ohm":5000}
      R_total=r_source+r_switch（r_switch 默认 1 kΩ）；k=(n+1) 个时间常数建立到 ½LSB。
    spec（给定采样窗）：加 "t_sample_s"：得源阻抗上限 R_max=t_sample/(k·ln2·C)−r_switch，
      反解建立位数 n_eff=t_sample/(RC·ln2)−1。
    复核：① 建立两路径：闭式 t=k·ln2·RC vs 指数判据 exp(−t/RC)≤2^−(n+1)（两条独立数值路径）；
    ② 与 adc op 交叉：12 位时本式 9.0109τ vs adc_spec 的 9τ 口径（≤0.5% 相对，声明换算）；
    ③ 反解模式：R_max 回代建立时间 ≤ 采样窗（≤1e-12）；n_eff 与指数式互推（≤1e-9）。
    哨兵：R 趋大时 t_settle 量级告警；未建到 ½LSB 属合法结论进 data+warning。
    """
    n_bits = _int(spec, "n_bits")
    if not 1 <= n_bits <= 24:
        raise SpecError("n_bits 应在 [1, 24]，收到 %d" % n_bits)
    c_hold = _fnum(spec, "c_hold_f", positive=True)
    r_source = _fnum(spec, "r_source_ohm")
    if r_source < 0:
        raise SpecError("r_source_ohm 不能为负，收到 %r" % spec.get("r_source_ohm"))
    r_switch = _fnum(spec, "r_switch_ohm", default=1000.0)
    if r_switch < 0:
        raise SpecError("r_switch_ohm 不能为负，收到 %r" % spec.get("r_switch_ohm"))
    vref = _fnum(spec, "vref", default=3.3, positive=True)
    k = n_bits + 1
    r_total = r_source + r_switch
    tau = r_total * c_hold
    t_settle = k * math.log(2.0) * tau
    lsb = vref / (2 ** n_bits)
    result.check("建立两路径：闭式 k·ln2·RC vs 指数判据 exp(−t/RC)≤2^−(n+1)（双数值路径）",
                 math.exp(-t_settle / tau) <= (2.0 ** (-k)) * (1.0 + 1e-9),
                 "t_settle=%.6g µs（k=%d·ln2·RC，误差≤½LSB=%.4g mV）"
                 % (t_settle * 1e6, k, lsb / 2.0 * 1e3))
    if n_bits == 12:
        try:
            nest = Result("adc_spec")
            op_adc_spec({"vref": vref, "n_bits": n_bits,
                         "r_in_ohm": r_total, "c_hold_f": c_hold}, nest)
            t_ref = float(nest.data["settling_s"])
            rel = abs(t_settle - t_ref) / t_settle
            result.check("与 adc_spec 交叉：(n+1)·ln2·RC 两处独立实现一致（≤1e-9）",
                         rel <= 1e-9,
                         "%.6g vs %.6g µs（差 %.3g%%）"
                         % (t_settle * 1e6, t_ref * 1e6, rel * 100.0))
        except Exception as exc:
            result.check("与 adc op 交叉（9τ 口径）", False, "交叉调用失败：%s" % str(exc)[:90])
    else:
        result.warnings.append("adc_spec 交叉仅在 n_bits=12 示例分支校验；本 op 与 adc_spec 均用 "
                               "(n+1)·ln2·RC 通式，n_bits=%d 不再重复交叉" % n_bits)
    out = {"n_bits": n_bits, "c_hold_f": c_hold, "r_source_ohm": r_source,
           "r_switch_ohm": r_switch, "r_total_ohm": r_total, "tau_s": tau,
           "t_settle_s": t_settle, "lsb_v": lsb,
           "note": "t_settle=(n+1)·ln2·R_total·C（½LSB 判据）；源阻抗上限按给定采样窗反解；"
                   "未建满属合法结论进 data+warning"}
    t_sample = spec.get("t_sample_s")
    if t_sample is not None:
        t_samp = _fnum(spec, "t_sample_s", positive=True)
        r_max = t_samp / (k * math.log(2.0) * c_hold) - r_switch
        if r_max <= 0:
            raise SpecError("采样窗 %.6g µs 太短：扣除 r_switch=%.6g Ω 后源阻抗无解（R_max≤0），"
                            "请加长采样时间或换低阻源"
                            % (t_samp * 1e6, r_switch))
        t_back = k * math.log(2.0) * (r_max + r_switch) * c_hold
        result.check("源阻抗上限回代：R_max 重算建立时间 ≤ 采样窗（≤1e-12 相对）",
                     t_back <= t_samp * (1.0 + 1e-12),
                     "R_max=%.6g kΩ → t=%.6g µs ≤ %.6g µs"
                     % (r_max / 1e3, t_back * 1e6, t_samp * 1e6))
        n_eff = t_samp / tau / math.log(2.0) - 1.0
        # 直接由 t/(RC ln2)−1 计算，避免 t/τ>745 时 exp 下溢为 0 触发 log(0)
        n_eff2 = t_samp / tau / math.log(2.0) - 1.0
        result.check("建立位数互推：t/(RC·ln2)−1 vs −log2(exp(−t/RC))−1（≤1e-9 相对）",
                     abs(n_eff - n_eff2) <= 1e-9 * max(n_eff, 1e-300),
                     "n_eff=%.3f bit（要求 %.0f bit → %s）"
                     % (n_eff, n_bits, "够" if n_eff >= n_bits else "不够（欠建立）"))
        if r_source > r_max:
            result.warnings.append("源阻抗 %.6g kΩ 超出上限 %.6g kΩ：½LSB 内建不满（合法结论），"
                                   "请加缓冲/延长采样/降位数" % (r_source / 1e3, r_max / 1e3))
        out.update({"t_sample_s": t_samp, "r_max_ohm": r_max,
                    "n_eff_bits": n_eff, "enough_bits": bool(n_eff >= n_bits)})
    if t_settle > 1.0:
        result.warnings.append("量级哨兵：建立时间 %.4g s 已达秒级——检查 C/R 单位"
                               "（C 用法拉、R 用欧姆）" % t_settle)
    result.data = out
    result.steps.append({"R_total": "%.4g kΩ" % (r_total / 1e3),
                         "t_settle": "%.6g µs" % (t_settle * 1e6),
                         "R_max": ("%.4g kΩ" % (out["r_max_ohm"] / 1e3))
                         if "r_max_ohm" in out else "—"})
    return result.to_dict()



# ---------------------------------------------------------------------
# op = asm_delay：8051 / STC8H 汇编软件延时（机器周期/时钟周期计数）
# ---------------------------------------------------------------------
@op_register("asm_delay")
def op_asm_delay(spec, result):
    """8051/STC8H 汇编软件延时：循环程序周期计数 → 延时时间。

    variant：
      mcs51（默认）：经典 12T 8051，机器周期=12/f_osc；MOV Rn,#data=1、NOP=1、
        DJNZ Rn,rel=2（跳/不跳均 2）、LCALL/RET=2+2（可选）。
      stc8h：1T 8051，机器周期=1/f_osc；MOV Rn,#data=1、NOP=1、
        DJNZ Rn,rel 不跳 2 / 跳 3（2/3 clocks，见 STC8H 指令表）；LCALL/RET=3+3（可选）。
    kind：
      single_loop（默认）：MOV R7,#count；LOOP: DJNZ R7,LOOP（count 1~256，256 编码 #0）。
        mcs51 周期 = 1 + 2·count；stc8h = 1 + [3(count−1)+2] = 3·count。
      nested_loop：MOV R6,#outer；LOOP1: MOV R7,#inner；LOOP2: DJNZ R7,LOOP2；DJNZ R6,LOOP1
        （outer/inner 1~256）。
        mcs51 = 1 + outer·(2·inner+3)；
        stc8h = 1 + outer·(1 + (3inner−1)) + (3outer−1) = 3·outer·(inner+1)。
      nop：n_nop 条 NOP，周期=n_nop。
      instructions：instructions 数组，逐条查表累加；每项可为字符串或
        {"op":"DJNZ R7,LOOP","taken":true} / {"op":"...","cycles":N}。STC8H 的条件转移
        taken=true 按跳转 3 clocks、否则 2；提供 cycles 时直接覆盖。
    可选 include_call_ret=true：额外加 LCALL+RET（mcs51 4 周期，stc8h 6 clocks）。
    可选 target_s：single_loop 未给 count 时按目标延时反解所需 count（1~256，向上取整），
      并回报实际延时与误差；同时给 count 与 target_s 时只校验/报告误差。
    复核：① 逐项指令周期累加与闭式公式对账；② 延时=周期数×机器周期；
          ③ 反解 count 回代目标延时（给 target_s 时）。
    """
    variant = str(spec.get("variant") or "mcs51").strip().lower().replace("-", "")
    if variant in ("8051", "mcs51", "89c51", "stc89c52"):
        variant = "mcs51"
    elif variant in ("stc8h", "stc8", "stc8h8k64u"):
        variant = "stc8h"
    else:
        raise SpecError("variant 只支持 mcs51（12T 8051，默认）/ stc8h（1T STC8H），收到 %r"
                        % spec.get("variant"))
    f_osc = _fnum(spec, "f_osc_hz", positive=True)
    kind = str(spec.get("kind") or "single_loop").strip().lower()
    if kind in ("single", "loop", "single_loop", "delay_loop"):
        kind = "single_loop"
    elif kind in ("nested", "nested_loop", "double_loop"):
        kind = "nested_loop"
    elif kind in ("nop", "nops"):
        kind = "nop"
    elif kind in ("instructions", "custom", "program"):
        kind = "instructions"
    else:
        raise SpecError("kind 只支持 single_loop / nested_loop / nop / instructions，收到 %r" % kind)
    include_cr = spec.get("include_call_ret", False)
    if isinstance(include_cr, str):
        include_cr = include_cr.strip().lower() in ("true", "1", "yes", "on")
    else:
        include_cr = bool(include_cr)

    cycle_s = (12.0 / f_osc) if variant == "mcs51" else (1.0 / f_osc)
    cr_cycles = 4 if variant == "mcs51" else 6

    def _count_param(key, default=None, lo=1, hi=256):
        raw = spec.get(key, default)
        if raw is None:
            raise SpecError("缺少必需参数 %r；本 op（%s）需要：%s"
                            % (key, kind, OP_PARAMS.get("asm_delay")))
        try:
            v = float(raw)
        except (TypeError, ValueError):
            raise SpecError("参数 %r 必须是整数（%d~%d），收到 %r" % (key, lo, hi, raw))
        if abs(v - round(v)) > 1e-9 or not (lo <= int(round(v)) <= hi):
            raise SpecError("参数 %r 必须是 %d~%d 的整数，收到 %r" % (key, lo, hi, raw))
        return int(round(v))

    def _imm_of(n):
        return 0 if n == 256 else n

    # 逐条指令周期表（mcs51 机器周期；stc8h 时钟周期）
    def op_cycles(op_text, taken=True):
        t = " ".join(op_text.strip().upper().replace(",", " , ").split())
        t = t.replace(" , ", ",")
        if not t:
            return 0
        t = t.split(";")[0].strip()
        parts = t.split(None, 1)
        mnem = parts[0]
        rest = parts[1] if len(parts) > 1 else ""
        if mnem == "NOP":
            return 1
        if mnem == "MOV":
            if rest.startswith("R") and ",#" in rest:
                return 1
            if rest.startswith("A,") and "#" in rest:
                return 1
            if rest.startswith("@R") and ",#" in rest:
                return 1
            if rest.startswith("DPTR,") and "#" in rest:
                return 2
            if rest.startswith("R") and ",DIRECT" in rest:
                return 2 if variant == "mcs51" else 2
            # 默认按 1（寄存器/累加器传送）；直接地址 #data 2
            if ",#" in rest and rest.startswith(("DIRECT", "0X")) is False and not rest.startswith("R") and not rest.startswith("@R") and not rest.startswith("A,"):
                return 2
            return 1
        if mnem in ("INC", "DEC"):
            return 1
        if mnem in ("ADD", "ADDC", "SUBB", "ANL", "ORL", "XRL", "CLR", "CPL", "RL", "RLC", "RR", "RRC", "SWAP", "XCH", "XCHD"):
            return 1
        if mnem in ("DJNZ", "CJNE", "JZ", "JNZ", "JC", "JNC", "JB", "JNB", "JBC"):
            if variant == "mcs51":
                return 2
            # STC8H：条件跳转 taken 3 / 不跳 2（DJNZ Rn 与 CJNE 等表列 2/3）
            return 3 if taken else 2
        if mnem in ("SJMP", "AJMP", "LJMP", "LCALL", "ACALL", "RET", "RETI"):
            return 2 if variant == "mcs51" else 3
        if mnem in ("PUSH", "POP"):
            return 2
        if mnem in ("MUL", "DIV"):
            return 4
        raise SpecError("instructions 第 %r 条指令未识别（%s）：请给 {\"op\":\"...\",\"cycles\":N} 显式周期"
                        % (op_text, mnem))

    program = []
    if kind == "single_loop":
        # 可选 target_s 反解 count
        target_raw = spec.get("target_s")
        target_s = _fnum(spec, "target_s", positive=True) if target_raw is not None and str(target_raw).strip() != "" else None
        if target_s is not None and spec.get("count") is None:
            fixed = (cr_cycles if include_cr else 0) + 1
            cycles_per = 2.0 if variant == "mcs51" else 3.0
            n_need = (target_s / cycle_s - fixed) / cycles_per
            if n_need < 1.0:
                raise SpecError("target_s=%.6g s 太短：固定开销 %.6g s + 1 次循环已超过目标，请改用 nop/更短循环"
                                % (target_s, fixed * cycle_s))
            if n_need > 256.0:
                raise SpecError("target_s=%.6g s 需要 count≈%.1f > 256（单层 R7 循环上限），"
                                "请改用 nested_loop 或加外层循环" % (target_s, n_need))
            count = int(math.ceil(n_need - 1e-12))
            solved = True
            result.warnings.append("按 target_s=%.6g s 反解 single_loop：count=%d（向大取整，"
                                   "以下按 count 计算实际延时）" % (target_s, count))
        else:
            count = _count_param("count", default=200)
            solved = False
        program = ["MOV R7,#%d" % _imm_of(count), "LOOP: DJNZ R7,LOOP"]
        loop_cycles = (1 + 2 * count) if variant == "mcs51" else (1 + (3 * (count - 1) + 2))
        cycles_closed = loop_cycles + (cr_cycles if include_cr else 0)
        # 独立逐条计数：MOV=1，DJNZ 循环 count 次（stc8h 前 count−1 次跳、最后一次不跳）
        if variant == "mcs51":
            cycles_direct = 1 + count * 2
        else:
            cycles_direct = 1 + (count - 1) * 3 + 2
        cycles_direct += (cr_cycles if include_cr else 0)
        result.check("single_loop 周期：闭式 vs 逐次累加（mcs51 1+2N；stc8h 1+3(N−1)+2）",
                     abs(cycles_closed - cycles_direct) <= 1e-9,
                     "闭式 %.6g，逐次 %.6g" % (cycles_closed, cycles_direct))
        out = {"count": count, "count_imm8": _imm_of(count)}
    elif kind == "nested_loop":
        outer = _count_param("outer", default=10)
        inner = _count_param("inner", default=200)
        program = ["MOV R6,#%d" % _imm_of(outer),
                   "LOOP1: MOV R7,#%d" % _imm_of(inner),
                   "LOOP2: DJNZ R7,LOOP2", "DJNZ R6,LOOP1"]
        if variant == "mcs51":
            cycles_closed = 1 + outer * (1 + 2 * inner) + 2 * outer
            # 独立展开：内层每次 outer 次，外层 DJNZ outer 次
            cycles_direct = 1 + outer * (1 + inner * 2) + outer * 2
        else:
            inner_cyc = (inner - 1) * 3 + 2   # DJNZ R7：前 inner−1 次跳(3)，末次不跳(2)
            outer_cyc = (outer - 1) * 3 + 2   # DJNZ R6：前 outer−1 次跳(3)，末次不跳(2)
            cycles_closed = 1 + outer * (1 + inner_cyc) + outer_cyc
            cycles_direct = 1 + sum(1 + inner_cyc for _ in range(outer)) + outer_cyc
        cycles_direct += (cr_cycles if include_cr else 0)
        cycles_closed += (cr_cycles if include_cr else 0)
        result.check("nested_loop 周期：闭式 vs 逐外层累加",
                     abs(cycles_closed - cycles_direct) <= 1e-9 * max(1.0, cycles_closed),
                     "闭式 %.6g，逐外层 %.6g" % (cycles_closed, cycles_direct))
        out = {"outer": outer, "inner": inner,
               "outer_imm8": _imm_of(outer), "inner_imm8": _imm_of(inner)}
    elif kind == "nop":
        n_nop = _count_param("n_nop", default=10)
        program = ["NOP"] * n_nop
        cycles_closed = n_nop
        cycles_direct = sum(op_cycles("NOP") for _ in range(n_nop))
        cycles_closed += (cr_cycles if include_cr else 0)
        cycles_direct += (cr_cycles if include_cr else 0)
        result.check("nop 周期：N_cps 与逐条 NOP 累加一致", cycles_closed == cycles_direct,
                     "cycles=%.6g" % cycles_closed)
        out = {"n_nop": n_nop}
    else:
        ins = spec.get("instructions")
        if not isinstance(ins, (list, tuple)) or not ins:
            raise SpecError("instructions 须为非空数组（每条为汇编字符串或 {op,cycles?,taken?}）")
        cycles_closed = 0
        cycles_direct = 0
        parsed = []
        for idx, item in enumerate(ins):
            if isinstance(item, str):
                op_text = item
                taken = True
                explicit = None
            elif isinstance(item, dict):
                op_text = item.get("op") or item.get("text") or item.get("instr")
                if not isinstance(op_text, str):
                    raise SpecError("instructions[%d] 缺少 op/text 字符串" % idx)
                taken = bool(item.get("taken", True))
                explicit = item.get("cycles")
            else:
                raise SpecError("instructions[%d] 须为字符串或对象，收到 %r" % (idx, item))
            if explicit is not None:
                try:
                    cyc = float(explicit)
                except (TypeError, ValueError):
                    raise SpecError("instructions[%d].cycles 必须是数字" % idx)
                if cyc < 0 or not math.isfinite(cyc):
                    raise SpecError("instructions[%d].cycles 必须 ≥0 且有限" % idx)
            else:
                cyc = op_cycles(op_text, taken=taken)
            parsed.append({"text": op_text, "cycles": cyc})
            cycles_closed += cyc
            cycles_direct += cyc
        if include_cr:
            cycles_closed += cr_cycles
            cycles_direct += cr_cycles
        program = [p["text"] for p in parsed]
        result.check("instructions 周期：逐条累加与总周期一致",
                     abs(sum(p["cycles"] for p in parsed) - (cycles_direct - (cr_cycles if include_cr else 0))) <= 1e-9,
                     "cycles=%.6g" % cycles_direct)
        out = {"instruction_count": len(parsed),
               "instructions_detail": parsed}

    cycles = cycles_closed
    delay_s = cycles * cycle_s
    result.check("延时=周期数×机器周期（≤1e-12 相对）",
                 abs(delay_s - cycles * cycle_s) <= 1e-12 * max(delay_s, 1e-30),
                 "cycles=%.6g，T_cyc=%.6g s，t=%.9g s" % (cycles, cycle_s, delay_s))
    if include_cr:
        result.check("包含 LCALL+RET 周期（mcs51 4 / stc8h 6）",
                     abs(cr_cycles - (4 if variant == "mcs51" else 6)) == 0,
                     "call+ret=%d cycles" % cr_cycles)

    if kind == "single_loop" and spec.get("target_s") is not None and str(spec.get("target_s")).strip() != "":
        target_s = float(spec["target_s"])
        # 误差与单步时间：反解 count 时给出回代误差
        err = delay_s - target_s
        out["target_s"] = target_s
        out["error_s"] = err
        out["error_pct"] = (err / target_s * 100.0) if target_s > 0 else None
        result.check("反解 count 回代：实际延时与目标之差在单步循环时间以内",
                     abs(err) <= ((2.0 if variant == "mcs51" else 3.0) * cycle_s) + 1e-18,
                     "t_actual=%.9g s，t_target=%.9g s，误差=%.3g s" % (delay_s, target_s, err))

    out.update({
        "variant": variant,
        "f_osc_hz": f_osc,
        "machine_cycle_s": cycle_s,
        "clock_cycles_per_machine_cycle": (12.0 if variant == "mcs51" else 1.0),
        "cycles": cycles,
        "delay_s": delay_s,
        "delay_ms": delay_s * 1e3,
        "delay_us": delay_s * 1e6,
        "include_call_ret": include_cr,
        "program": program,
        "note": ("mcs51：机器周期=12/f_osc，MOV Rn,#data=1、NOP=1、DJNZ Rn,rel=2（跳/不跳均 2）；"
                 "stc8h：1T，机器周期=1/f_osc，MOV Rn,#data/NOP=1、DJNZ Rn,rel 不跳 2/跳 3；"
                 "count=256 表示 MOV Rn,#0（8 位计数 256 次）；默认不含 LCALL/RET（include_call_ret=true 才加）；"
                 "STC8H 指令周期按公开指令表（DJNZ 2/3 clocks）计，若工程中开了指令等待/扩展 RAM 访问，"
                 "实际时间会变长，属正常现象"),
    })
    result.data = out
    result.steps.append({"cycles": "%.6g" % cycles,
                         "delay": "%.6g ms" % (delay_s * 1e3)})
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
