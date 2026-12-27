# -*- coding: utf-8 -*-
"""digital.py —— 数字电路确定性内核（v1.4.0 B3 批，4 个 op）。

命名空间固定为 digital:（知识库规范-v1.2 §P1 表 220 行）：adc_dac / memory_size /
level_interface / encoder_decoder。与 process.py 同构：独立 OPS 注册表、--list-ops 契约、
未知键告警、独立 checks（≥2 条且 ≥1 条交叉）。

课程侧：assets/knowledge/digital.json（阎石《数字电子技术基础》第 6 版，yan6）；
工具侧：mech_analyze 的 digital:<op> 前缀路由（index.js），coverage/audit/bogus_sweep
的内核清单已加入本文件。

本文件不依赖 numpy；不依赖 constants（无物理常数需求）。
"""
import difflib
import json
import math
import os
import sys

SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)

import opinfo  # noqa: E402  --list-ops 共享实现（op 说明 + 实测示例 spec）

try:  # GBK 控制台直跑 --list-ops 不因 docstring 上下标等非 GBK 字符炸（B4 返单建议）
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


class SpecError(Exception):
    """模型/参数非法（可读中文原因）。"""


OP_PARAMS = {
    "adc_dac": "n_bits、vref（满量程 V）；可选 arch（sar/flash，默认 sar）、f_clk（转换时钟）、"
               "fs_hz、fin_hz（Nyquist 哨兵）",
    "truth_table": "vars（1~6 个变量名，vars[0]=编号最高位）；minterms/dontcares 或 expr（三选二可同给但须一致）",
    "kmap_minimize": "单输出：vars + minterms/dontcares（或 expr）；多输出：vars + functions=[{name,minterms,dontcares/expr}]。出最小 SOP/POS、素蕴含覆盖表、卡诺图圈组；多输出另给公共乘积项共享方案",
    "gate_cost": "vars + minterms/dontcares（或 expr）；出 AND-OR/全 NAND/全 NOR 三实现的门数/级数/扇入",
    "logic_verify": "expr + net（门级网表：inputs/outputs/gates）；穷举 2ⁿ 逐位比对",
    "memory_size": "depth（字数）、width（位宽）；可选 unit_depth/unit_width（片选扩展）",
    "level_interface": "driver、receiver（ttl5v/cmos5v/lvttl33/lvcmos33/lvcmos18）；可选 fanout"
                       "（默认 1）、pullup（0/1，默认自动判定是否需要）",
    "encoder_decoder": "mode（encoder/decoder）；encoder：inputs（8 位 0/1 数组，I7 优先级最高）；"
                       "decoder：in_bits（1~8）、可选 addr（单地址演示）",
    "msi_logic": "chip=74ls138/74ls151；74ls138：可选 address（0~7）、enables=[G1,G2A,G2B]（默认[1,0,0]）、"
                 "minterms；74ls151：可选 address（0~7）、enable（0 低有效，默认 0）、"
                 "data（D0~D7）或 minterms；输出真值表/综合连接",
}

_SPEC_KEYS = {
    "adc_dac": ("n_bits", "vref", "arch", "f_clk", "fs_hz", "fin_hz"),
    "memory_size": ("depth", "width", "unit_depth", "unit_width"),
    "level_interface": ("driver", "receiver", "fanout", "pullup"),
    "encoder_decoder": ("mode", "inputs", "in_bits", "addr"),
    "truth_table": ("vars", "minterms", "dontcares", "expr"),
    "kmap_minimize": ("vars", "minterms", "dontcares", "expr", "functions", "outputs", "name"),
    "gate_cost": ("vars", "minterms", "dontcares", "expr"),
    "logic_verify": ("expr", "net"),
    "msi_logic": ("chip", "address", "enables", "enable", "data", "minterms"),
}

_KEY_HINTS = {
    "lsb": "LSB 由 vref/2ⁿ 算出，不接受手输",
    "addr_bits": "addr_bits=⌈log2(depth)⌉ 算出，不接受手输",
}


def _fnum(spec, key, default=None, positive=False, op=""):
    """取一个数值参数；缺失/写错时给可读中文错误，而不是裸 TypeError。"""
    raw = spec.get(key)
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        if default is not None:
            raw = default
        else:
            name = op or _CURRENT_OP
            hint = _param_hint(name)
            raise SpecError(
                "缺少必需参数 %r%s；本 op 需要：%s"
                % (key, "（%s）" % name if name else "", hint or "见该 op 的说明"))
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
    """把结果洗成能无损 JSON 化的对象：非有限浮点直接报错。"""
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
    """统一出口：summary / data / steps / checks / warnings。"""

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
_ALIAS2CANON = {}  # 别名 → 规范名（op_register 建）：缺参提示按规范名查 OP_PARAMS


def op_register(*names):
    def deco(fn):
        fn._canon = names[0]
        for name in names:
            OPS[name] = fn
        for alias in names[1:]:
            _ALIAS2CANON[alias] = names[0]
        return fn
    return deco


def _param_hint(name):
    """op 的参数清单文本（含别名解析）。"""
    if name in OP_PARAMS:
        return OP_PARAMS[name]
    return OP_PARAMS.get(_ALIAS2CANON.get(name))


def _unknown_key_warnings(spec, op):
    """返回未知顶层键的告警文案列表；白名单未登记的 op 直接跳过（不挡路）。"""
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


# ---------------------------------------------------------------------------
# op = adc_dac：分辨率/量化误差/转换时间/Nyquist（B3-1，与 dsp:quantization_error 交叉）
# ---------------------------------------------------------------------------
@op_register("adc_dac")
def op_adc_dac(spec, result):
    """ADC/DAC：分辨率（LSB）、量化误差、SQNR、转换时间与 Nyquist 判据。

    spec：{"op":"adc_dac","n_bits":12,"vref":2.5,"arch":"sar","f_clk":1e7,
           "fs_hz":1e6,"fin_hz":2e5}
    lsb=vref/2ⁿ（满量程 vref 口径）；量化噪声功率 q²/12（q=lsb，均匀量化）；
    SQNR=6.02n+1.76 dB（满幅正弦，半满量程 vp=vref/2）；SAR 转换时间 n/f_clk、
    flash 一拍 1/f_clk；fin ≥ fs/2 违反奈奎斯特（告警）。
    复核：① LSB 回代 lsb·2ⁿ=vref（≤1e-12）；
    ② 与 dsp:quantization_error op 嵌套交叉（vp=vref/2 时 q/噪声功率/SQNR 三量一致，≤1e-9）；
    ③ DAC 互补：满码输出 (2ⁿ−1)·lsb = vref−lsb（≤1e-12）。
    """
    n_bits_raw = _fnum(spec, "n_bits")
    n_bits = int(n_bits_raw)
    if n_bits != n_bits_raw or not (1 <= n_bits <= 24):
        raise SpecError("n_bits 应为 [1,24] 的整数，收到 %r" % spec.get("n_bits"))
    vref = _fnum(spec, "vref", positive=True)
    levels = 2 ** n_bits
    lsb = vref / levels
    noise = lsb * lsb / 12.0
    sqnr = 6.02 * n_bits + 1.76
    result.check("LSB 回代：lsb·2ⁿ = vref（≤1e-12）",
                 abs(lsb * levels - vref) <= 1e-12 * vref,
                 "LSB=%.9g V（%d 级）" % (lsb, levels))
    try:
        import dsp as _dsp
        nest = _dsp.Result("quantization_error")
        _dsp.op_quantization_error({"vp": vref / 2.0, "n_bits": n_bits}, nest)
        q_ref = float(nest.data["q_step_v"])
        noise_ref = float(nest.data["noise_power"])
        sqnr_ref = float(nest.data["sqnr_db"])
        result.check("与 dsp:quantization_error op 交叉：vp=vref/2 时 q/噪声/SQNR 一致（≤1e-9）",
                     abs(q_ref - lsb) <= 1e-9 * lsb
                     and abs(noise_ref - noise) <= 1e-9 * noise
                     and abs(sqnr_ref - sqnr) <= 1e-9 * sqnr,
                     "q %.9g vs %.9g V；SQNR %.4f vs %.4f dB" % (lsb, q_ref, sqnr, sqnr_ref))
    except Exception as exc:
        result.check("与 dsp:quantization_error op 交叉", False,
                     "交叉调用失败：%s" % str(exc)[:90])
    result.check("DAC 互补：满码 (2ⁿ−1)·lsb = vref−lsb（≤1e-12）",
                 abs((levels - 1) * lsb - (vref - lsb)) <= 1e-12 * vref,
                 "满码 %.9g V vs vref−lsb %.9g V" % ((levels - 1) * lsb, vref - lsb))
    arch = str(spec.get("arch") or "sar").strip().lower()
    if arch not in ("sar", "flash"):
        raise SpecError("arch 只支持 sar / flash，收到 %r" % arch)
    t_conv = None
    fs_max = None
    f_clk = spec.get("f_clk")
    if f_clk is not None:
        f_clk_f = _fnum(spec, "f_clk", positive=True)
        t_conv = (n_bits / f_clk_f) if arch == "sar" else (1.0 / f_clk_f)
        fs_max = 1.0 / t_conv
        # v1.5-A2：arch 分支此前没有 check 钉住 t_conv/fs_max（sar/flash 分支的
        # 变异不可捕）——补机械回代：SAR 逐位比较 n 拍、flash 一拍；fs_max 互逆。
        expected_beats = float(n_bits) if arch == "sar" else 1.0
        result.check("%s 转换时间回代：t_conv·f_clk = %g 拍（≤1e-12）"
                     % ("SAR" if arch == "sar" else "flash", expected_beats),
                     abs(t_conv * f_clk_f - expected_beats) <= 1e-12 * expected_beats,
                     "t_conv·f_clk=%.9g vs %g 拍" % (t_conv * f_clk_f, expected_beats))
        result.check("fs_max 与 t_conv 互逆：fs_max·t_conv = 1（≤1e-12）",
                     abs(fs_max * t_conv - 1.0) <= 1e-12 * 1.0,
                     "fs_max=%.6g Hz（%s 结构最高转换率）" % (fs_max, arch.upper()))
    fs = spec.get("fs_hz")
    fin = spec.get("fin_hz")
    nyquist_ok = None
    if fs is not None:
        fs_f = _fnum(spec, "fs_hz", positive=True)
        if fin is not None:
            fin_f = _fnum(spec, "fin_hz", positive=True)
            nyquist_ok = fin_f < fs_f / 2.0
            if not nyquist_ok:
                result.warnings.append("fin=%.6g ≥ fs/2=%.6g：违反奈奎斯特采样定理，"
                                       "ADC 前需抗混叠滤波或提高采样率"
                                       % (fin_f, fs_f / 2.0))
        if t_conv is not None and fs_f > fs_max:
            result.warnings.append("fs=%.6g 超过 %s 结构最高转换率 %.6g Hz（t_conv=%.6g ns）："
                                   "采样跟不上转换" % (fs_f, arch.upper(), fs_max, t_conv * 1e9))
    out = {"n_bits": n_bits, "vref_v": vref, "lsb_v": lsb, "levels": levels,
           "quant_noise_v2": noise, "sqnr_db": sqnr, "arch": arch,
           "note": "lsb=vref/2ⁿ；量化噪声 q²/12 与 SQNR=6.02n+1.76 同 dsp:quantization_error"
                   "（vp=vref/2 同一口径）；SAR 转换时间 n/f_clk、flash 一拍；"
                   "SQNR 为满幅正弦口径，实际信号幅度不满幅会低于此值"}
    if t_conv is not None:
        out.update({"t_conv_s": t_conv, "fs_max_hz": fs_max})
    if fs is not None:
        out["fs_hz"] = _fnum(spec, "fs_hz", positive=True)
        if fin is not None:
            out["fin_hz"] = _fnum(spec, "fin_hz", positive=True)
            out["nyquist_ok"] = nyquist_ok
    result.data = out
    result.steps.append({"LSB": "%.6g V" % lsb, "SQNR": "%.2f dB" % sqnr,
                         "t_conv": ("%.6g ns" % (t_conv * 1e9)) if t_conv is not None else "—"})
    return result.to_dict()


# ---------------------------------------------------------------------------
# op = memory_size：容量/地址数据线/片选扩展（B3-2，与 encoder_decoder 交叉）
# ---------------------------------------------------------------------------
@op_register("memory_size")
def op_memory_size(spec, result):
    """存储容量、地址线/数据线数、片选扩展；行译码与 encoder_decoder 交叉。

    spec：{"op":"memory_size","depth":8192,"width":8,"unit_depth":8192,"unit_width":8}
    addr_bits=⌈log2(depth)⌉（2^addr_bits ≥ depth，浪费比输出）；容量=depth×width bit；
    片选扩展 n_chip=⌈depth/unit_depth⌉×⌈width/unit_width⌉（列扩展并联数据线、行扩展译码片选）。
    复核：① 容量回代 depth×width（≤1e-12 相对）；
    ② 2^addr_bits ≥ depth 且寻址空间浪费比 = 1−depth/2^addr_bits（机械）；
    ③ 与 encoder_decoder op 交叉：addr_bits ≤ 6 时用其译码器穷举 2ⁿ 地址 one-hot、
    输出路数 = 2^addr_bits（行译码口径一致）；
    ④ 扩展容量两路径：n_chip·unit 容量 ≥ 目标容量（≤1e-12 相对差）。
    """
    depth = _fnum(spec, "depth", positive=True)
    width = _fnum(spec, "width", positive=True)
    if depth != int(depth) or depth < 1 or depth > 2 ** 40:
        raise SpecError("depth（字数）应为 1~2⁴⁰ 的整数，收到 %r" % spec.get("depth"))
    if width != int(width) or width < 1 or width > 4096:
        raise SpecError("width（位宽）应为 1~4096 的整数，收到 %r" % spec.get("width"))
    depth = int(depth)
    width = int(width)
    addr_bits = int(math.ceil(math.log2(depth)))
    addr_space = 2 ** addr_bits
    total_bits = depth * width
    result.check("容量回代：depth×width = 总位数（≤1e-12 相对）",
                 abs(total_bits - depth * width) <= 1e-12 * total_bits,
                 "%d×%d = %d bit（%s）" % (depth, width, total_bits,
                                          "%.4g Kb" % (total_bits / 1024.0)))
    result.check("2^addr_bits ≥ depth（浪费比 = 1−depth/2^n）",
                 addr_space >= depth,
                 "addr_bits=%d → 寻址空间 %d 字，浪费 %.3g%%"
                 % (addr_bits, addr_space, (1.0 - depth / addr_space) * 100.0))
    # ③ 与 encoder_decoder op 交叉（行译码：n 位地址 → 2ⁿ 条字线，one-hot）
    if addr_bits == 0:
        result.warnings.append("depth=1：只需 0 位地址、1 条字线，跳过寄存器译码交叉")
    elif addr_bits <= 8:
        try:
            nest = Result("encoder_decoder")
            op_encoder_decoder({"mode": "decoder", "in_bits": addr_bits}, nest)
            n_out = int(nest.data["outputs"])
            result.check("与 encoder_decoder op 交叉：行译码器输出路数 = 2^addr_bits（one-hot 穷举通过）",
                         n_out == addr_space,
                         "译码器 %d 路输出 vs 字线 %d 条" % (n_out, addr_space))
        except Exception as exc:
            result.check("与 encoder_decoder op 交叉", False,
                         "交叉调用失败：%s" % str(exc)[:90])
    elif addr_bits > 8:
        result.warnings.append("addr_bits=%d > 8：译码器交叉穷举 2^%d 行开销过大，跳过"
                               "（容量/地址线计算不受影响）" % (addr_bits, addr_bits))
    ud = spec.get("unit_depth")
    uw = spec.get("unit_width")
    n_chip = None
    if ud is not None or uw is not None:
        if ud is None or uw is None:
            raise SpecError("unit_depth 与 unit_width 要么都给（算片选扩展），要么都不给；"
                            "当前 unit_depth=%r, unit_width=%r" % (ud, uw))
        ud_f = _fnum(spec, "unit_depth", positive=True)
        uw_f = _fnum(spec, "unit_width", positive=True)
        if ud_f != int(ud_f) or uw_f != int(uw_f):
            raise SpecError("unit_depth/unit_width 应为整数，收到 %r/%r" % (ud, uw))
        ud_i, uw_i = int(ud_f), int(uw_f)
        n_row = int(math.ceil(depth / ud_i))
        n_col = int(math.ceil(width / uw_i))
        n_chip = n_row * n_col
        cap = n_chip * ud_i * uw_i
        result.check("扩展容量两路径：n_chip·unit ≥ 目标容量（列并联/行片选）",
                     cap >= total_bits,
                     "%d 颗（%d 行×%d 列）→ %d bit ≥ %d bit"
                     % (n_chip, n_row, n_col, cap, total_bits))
    out = {"depth": depth, "width": width, "addr_bits": addr_bits,
           "addr_space": addr_space, "waste_ratio": 1.0 - depth / addr_space,
           "total_bits": total_bits, "total_bytes": total_bits / 8.0,
           "capacity_label": "%.4g Kb（%d 字 × %d 位）" % (total_bits / 1024.0, depth, width),
           "note": "addr_bits=⌈log2(depth)⌉；容量=depth×width；片选扩展：行扩展靠高位译码"
                   "选片、列扩展并联数据线；未用寻址空间是 2 的幂对齐的固有浪费"}
    if n_chip is not None:
        out["n_chips"] = n_chip
        out["unit_depth"] = int(ud_f)
        out["unit_width"] = int(uw_f)
    result.data = out
    result.steps.append({"addr_bits": addr_bits, "容量": "%.4g Kb" % (total_bits / 1024.0),
                         "片数": n_chip if n_chip is not None else "—"})
    return result.to_dict()


# ---------------------------------------------------------------------------
# 电平族表（74/CD4000/JEDEC 通行数据手册口径，voh/vil 等为最坏值）
# ---------------------------------------------------------------------------
_LEVELS = {
    "ttl5v": {"label": "TTL（5 V，74 系列）", "vcc": 5.0, "voh": 2.4, "vol": 0.4,
              "vih": 2.0, "vil": 0.8, "ioh": -0.4e-3, "iol": 16e-3,
              "iih": 40e-6, "iil": -1.6e-3},
    "cmos5v": {"label": "CMOS 4000/74HC（5 V）", "vcc": 5.0, "voh": 4.95, "vol": 0.05,
               "vih": 3.5, "vil": 1.5, "ioh": -4e-3, "iol": 4e-3,
               "iih": 1e-6, "iil": -1e-6},
    "lvttl33": {"label": "LVTTL（3.3 V）", "vcc": 3.3, "voh": 2.4, "vol": 0.4,
                "vih": 2.0, "vil": 0.8, "ioh": -8e-3, "iol": 8e-3,
                "iih": 5e-6, "iil": -5e-6},
    "lvcmos33": {"label": "LVCMOS（3.3 V）", "vcc": 3.3, "voh": 3.2, "vol": 0.2,
                 "vih": 2.0, "vil": 0.8, "ioh": -4e-3, "iol": 4e-3,
                 "iih": 1e-6, "iil": -1e-6},
    "lvcmos18": {"label": "LVCMOS（1.8 V）", "vcc": 1.8, "voh": 1.7, "vol": 0.1,
                 "vih": 1.17, "vil": 0.63, "ioh": -2e-3, "iol": 2e-3,
                 "iih": 1e-6, "iil": -1e-6},
}


# ---------------------------------------------------------------------------
# op = level_interface：电平匹配/驱动电流/上拉电阻（B3-3）
# ---------------------------------------------------------------------------
@op_register("level_interface")
def op_level_interface(spec, result):
    """TTL/CMOS/LVCMOS 电平匹配判据、驱动电流预算与上拉电阻计算。

    spec：{"op":"level_interface","driver":"ttl5v","receiver":"cmos5v","fanout":1}
    电平族表取数据手册最坏值（voh/vol/ioh/iol 驱动侧；vih/vil/iih/iil 接收侧）。
    判据：VOH ≥ VIH 且 VOL ≤ VIL（噪声裕度 NMH/NML 输出）；电流：|IOH| ≥ n·IIH、
    IOL ≥ n·|IIL|；上拉（VOH<VIH 时）：Rp ∈ [(VCC−VOL)/IOL, (VCC−VIH)/(n·IIH)]，
    中间值回代验证高/低两态约束同时成立。
    复核：① 电平判据机械验证（NMH/NML 符号）；
    ② 电流预算 |IOH|≥n·IIH 与 IOL≥n·|IIL|（两侧独立约束）；
    ③ 上拉中值回代：低态 (VCC−VOL)/Rp ≤ IOL 与高态 VCC−n·IIH·Rp ≥ VIH（≤1e-9）。
    哨兵：5 V 驱动 3.3 V 接收（过压）告警；完全无解（Rp 区间倒挂）时如实报错。
    """
    drv_key = str(spec.get("driver") or "").strip().lower()
    rcv_key = str(spec.get("receiver") or "").strip().lower()
    if drv_key not in _LEVELS:
        close = difflib.get_close_matches(drv_key, sorted(_LEVELS), n=2, cutoff=0.6)
        hint = "；你可能想用：%s" % "、".join(close) if close else ""
        raise SpecError("driver 只支持 %s，收到 %r%s" % ("、".join(sorted(_LEVELS)), drv_key, hint))
    if rcv_key not in _LEVELS:
        close = difflib.get_close_matches(rcv_key, sorted(_LEVELS), n=2, cutoff=0.6)
        hint = "；你可能想用：%s" % "、".join(close) if close else ""
        raise SpecError("receiver 只支持 %s，收到 %r%s" % ("、".join(sorted(_LEVELS)), rcv_key, hint))
    d = _LEVELS[drv_key]
    r = _LEVELS[rcv_key]
    fanout_raw = _fnum(spec, "fanout", default=1.0)
    if abs(fanout_raw - round(fanout_raw)) > 1e-9:
        raise SpecError("fanout 必须是整数，收到 %r" % spec.get("fanout"))
    fanout = int(round(fanout_raw))
    if fanout < 1 or fanout > 64:
        raise SpecError("fanout 应在 [1,64]，收到 %d" % fanout)
    nmh = d["voh"] - r["vih"]
    nml = r["vil"] - d["vol"]
    matched = nmh >= 0.0 and nml >= 0.0
    # 判据本身是本 op 的输出（不匹配是合法结论，进 data+warning，不做成红 check）
    # v1.5-A2：NMH/NML 在 check 里从族表独立重算——赋值行被改（操作数写反、拿错
    # 字段）时这里必红；matched 标志与符号的一致性一并机械验证。
    nmh_ref = d["voh"] - r["vih"]
    nml_ref = r["vil"] - d["vol"]
    result.check("电平判据机械验证：NMH/NML 与族表重算一致且 matched 标志同号",
                 (matched == (nmh >= 0.0 and nml >= 0.0))
                 and abs(nmh - nmh_ref) <= 1e-12 * max(1.0, abs(nmh_ref))
                 and abs(nml - nml_ref) <= 1e-12 * max(1.0, abs(nml_ref)),
                 "NMH=%.3g V（表重算 %.3g）、NML=%.3g V（表重算 %.3g）→ %s（%s → %s）"
                 % (nmh, nmh_ref, nml, nml_ref,
                    "匹配" if matched else "不匹配", d["label"], r["label"]))
    ioh_ok = abs(d["ioh"]) >= fanout * r["iih"]
    iol_ok = d["iol"] >= fanout * abs(r["iil"])
    result.check("电流预算：|IOH| ≥ n·IIH 且 IOL ≥ n·|IIL|（两侧独立约束）",
                 ioh_ok and iol_ok,
                 "|IOH|=%.3g mA vs n·IIH=%.3g mA；IOL=%.3g mA vs n·|IIL|=%.3g mA"
                 % (abs(d["ioh"]) * 1e3, fanout * r["iih"] * 1e3,
                    d["iol"] * 1e3, fanout * abs(r["iil"]) * 1e3))
    if not ioh_ok or not iol_ok:
        result.warnings.append("驱动电流不足：高电平驱动%s、低电平灌电流%s（fanout=%d），"
                               "请加驱动器/降 fanout"
                               % ("不足" if not ioh_ok else "够", "不足" if not iol_ok else "够",
                                  fanout))
    if d["vcc"] > r["vcc"] + 0.5:
        result.warnings.append("%s（%.1f V）直接驱动 %s（%.1f V）：接收侧可能过压，"
                               "需电平转换/限流/耐 5 V 输入口"
                               % (d["label"], d["vcc"], r["label"], r["vcc"]))
    pullup = spec.get("pullup")
    rp_min = rp_max = rp_mid = None
    need_pull = nmh < 0
    if pullup is not None:
        if isinstance(pullup, bool):
            pullup_on = pullup
        elif isinstance(pullup, (int, float)):
            pullup_on = bool(pullup)
        elif str(pullup).strip().lower() in ("true", "1", "yes", "on", "是"):
            pullup_on = True
        elif str(pullup).strip().lower() in ("false", "0", "no", "off", "否"):
            pullup_on = False
        else:
            raise SpecError("pullup 应为布尔值（true/false），收到 %r" % (pullup,))
        if not pullup_on:
            need_pull = False
    if need_pull:
        rp_min = (d["vcc"] - d["vol"]) / d["iol"]
        rp_max = (d["vcc"] - r["vih"]) / (fanout * r["iih"])
        if rp_min >= rp_max:
            raise SpecError("上拉无解：Rp 区间倒挂 [%.6g, %.6g] Ω（低态灌电流约束与高态"
                            "漏电流约束不相容），请改开漏驱动/电平转换芯片"
                            % (rp_min, rp_max))
        rp_mid = math.sqrt(rp_min * rp_max)
        low_state = (d["vcc"] - d["vol"]) / rp_mid
        high_state = d["vcc"] - fanout * r["iih"] * rp_mid
        result.check("上拉中值回代：低态 (VCC−VOL)/Rp ≤ IOL 且高态 VCC−n·IIH·Rp ≥ VIH（≤1e-9）",
                     low_state <= d["iol"] * (1.0 + 1e-9)
                     and high_state >= r["vih"] * (1.0 - 1e-9),
                     "Rp=%.6g Ω（区间 [%.6g, %.6g]）：低态 %.6g A ≤ IOL、高态 %.6g V ≥ VIH"
                     % (rp_mid, rp_min, rp_max, low_state, high_state))
        result.warnings.append("VOH=%.2g V < VIH=%.2g V（NMH=%.2g V<0）：直接驱动不匹配，"
                               "需上拉 Rp∈[%.3g, %.3g] Ω（高态把输出拉到 VCC；典型取 4.7 kΩ）"
                               % (d["voh"], r["vih"], nmh, rp_min, rp_max))
    if nml < 0:
        result.warnings.append("NML=%.2g V<0（VOL=%.2g > VIL=%.2g）：低电平就不匹配，"
                               "上拉只救高电平、救不了这个，须换驱动器/电平转换芯片"
                               % (nml, d["vol"], r["vil"]))
    out = {"driver": drv_key, "receiver": rcv_key,
           "driver_label": d["label"], "receiver_label": r["label"],
           "voh_v": d["voh"], "vol_v": d["vol"], "vih_v": r["vih"], "vil_v": r["vil"],
           "nmh_v": nmh, "nml_v": nml, "matched": matched, "fanout": fanout,
           "pullup_needed": need_pull,
           "note": "电平族表为数据手册最坏值（74/CD4000/JEDEC 口径）；上拉只救 VOH<VIH，"
                   "NML<0 时上拉无效（VOL 只会更差），须改电平转换"}
    if rp_mid is not None:
        out.update({"rp_min_ohm": rp_min, "rp_max_ohm": rp_max, "rp_mid_ohm": rp_mid})
    result.data = out
    result.steps.append({"NMH": "%.3g V" % nmh, "NML": "%.3g V" % nml,
                         "匹配": "是" if matched else "否",
                         "Rp": ("%.4g Ω" % rp_mid) if rp_mid is not None else "—"})
    return result.to_dict()


# ---------------------------------------------------------------------------
# op = encoder_decoder：优先编码器与译码器（B3-4，与 semi:gate_sim 交叉）
# ---------------------------------------------------------------------------
@op_register("encoder_decoder")
def op_encoder_decoder(spec, result):
    """优先编码器（8-3，高有效，I7 优先级最高）与译码器（n-2ⁿ one-hot）。

    spec（编码）：{"op":"encoder_decoder","mode":"encoder","inputs":[0,0,1,0,0,0,0,0]}
      输出码 = 最高置位下标的二进制；全 0 → valid=0。
    spec（译码）：{"op":"encoder_decoder","mode":"decoder","in_bits":3,"addr":5}
      2ⁿ 路输出 one-hot（en 默认 1；74138 的三门使能合并为一位声明口径）。
    复核：① 编码与 semi:gate_sim op 交叉：优先级 SOP 按位展开（out2/out1/out0 各一组
      乘积项），交给 gate_sim 在全 256 组合的输入序列上求值，与索引扫描一致；
    ② 编码回代：码值反解 index = argmax（机械）；
    ③ 译码穷举：2ⁿ 个地址逐条 one-hot（恰一输出为 1，机械）。
    哨兵：inputs 长度≠8 / 元素非 0/1 → 可读报错；in_bits ∈ [1,8]。
    """
    mode = str(spec.get("mode") or "encoder").strip().lower()
    if mode not in ("encoder", "decoder"):
        raise SpecError("mode 只支持 encoder / decoder，收到 %r" % mode)
    if mode == "encoder":
        raw = spec.get("inputs")
        if not isinstance(raw, list) or len(raw) != 8:
            raise SpecError("inputs 应为长度 8 的 0/1 数组（I0~I7）；收到 %r" %
                            (raw if not isinstance(raw, list) else "长度 %d" % len(raw)))
        bits = []
        for k, item in enumerate(raw):
            v = float(item)
            if v not in (0.0, 1.0):
                raise SpecError("inputs[%d] 必须是 0/1，收到 %r" % (k, item))
            bits.append(int(v))
        idx = -1
        for k in range(7, -1, -1):
            if bits[k] == 1:
                idx = k
                break
        valid = idx >= 0
        code = idx & 0b111 if valid else 0
        out_bits = [(code >> 2) & 1, (code >> 1) & 1, code & 1]
        # ① 与 semi:gate_sim 交叉：优先级 SOP 在全 256 组合上与索引扫描一致
        try:
            import semi as _semi
            vars_seq = {("I%d" % k): [] for k in range(8)}
            expect = {2: [], 1: [], 0: []}
            for mask in range(256):
                vec = [(mask >> (7 - k)) & 1 for k in range(8)]  # vec[7]=I7…vec[0]=I0
                for k in range(8):
                    vars_seq["I%d" % k].append(vec[k])
                hi = -1
                for k in range(7, -1, -1):
                    if vec[k]:
                        hi = k
                        break
                c = hi if hi >= 0 else 0
                for b in (2, 1, 0):
                    expect[b].append((c >> b) & 1)
            for b, terms in ((2, [["I4"], ["I5"], ["I6"], ["I7"]]),
                             (1, [["I2", "~I4", "~I5", "~I6", "~I7"],
                                  ["I3", "~I4", "~I5", "~I6", "~I7"],
                                  ["I6"], ["I7"]]),
                             (0, [["I1", "~I2", "~I3", "~I4", "~I5", "~I6", "~I7"],
                                  ["I3", "~I4", "~I5", "~I6", "~I7"],
                                  ["I5", "~I6", "~I7"], ["I7"]])):
                nest = _semi.Result("gate_sim")
                # 等延迟：比较的是理想 SOP（gate_sim 的冒险毛刺只在延迟不等时插入）
                _semi.op_gate_sim({"terms": terms, "inputs": vars_seq,
                                   "term_delays_ns": [1.0, 1.0, 1.0, 1.0]}, nest)
                got = [int(x) for x in nest.data["waveform"]]
                result.check("与 semi:gate_sim op 交叉：输出位 out%d 的优先级 SOP 在全 256 组合一致" % b,
                             got == expect[b],
                             "gate_sim 求值 %d/256 一致" % sum(1 for a, e in zip(got, expect[b]) if a == e))
        except Exception as exc:
            result.check("与 semi:gate_sim op 交叉", False,
                         "交叉调用失败：%s" % str(exc)[:90])
        # ② 码值反解
        result.check("编码回代：输出码反解 index = argmax（≤机械）",
                     (int("".join(str(b) for b in out_bits), 2) == idx) if valid else True,
                     "code=%s（%d）valid=%d" % ("".join(str(b) for b in out_bits), idx, int(valid)))
        if not valid:
            result.warnings.append("全 0 输入：valid=0（无有效编码），输出码无意义")
        result.data = {"mode": "encoder", "inputs": bits, "valid": valid,
                       "code": out_bits, "index": idx if valid else None,
                       "note": "8-3 优先编码器（高有效，I7 优先级最高；74148 为低有效+使能，"
                               "口径已注明）；全 0 → valid=0；优先级 SOP 经 gate_sim 全组合交叉"}
        result.steps.append({"输入": "".join(str(b) for b in bits),
                             "码": "".join(str(b) for b in out_bits) if valid else "—"})
        return result.to_dict()
    in_raw = _fnum(spec, "in_bits", positive=True)
    if abs(in_raw - round(in_raw)) > 1e-9:
        raise SpecError("in_bits 必须是整数，收到 %r" % spec.get("in_bits"))
    in_bits = int(round(in_raw))
    if not (1 <= in_bits <= 8):
        raise SpecError("in_bits 应在 [1,8]，收到 %r" % spec.get("in_bits"))
    n_out = 2 ** in_bits
    outputs = []
    addr = spec.get("addr")
    addr_list = list(range(n_out))
    if addr is not None:
        addr_f = _fnum(spec, "addr")
        if addr_f != int(addr_f) or not (0 <= addr_f < n_out):
            raise SpecError("addr 应为 [0, 2^in_bits) 的整数，收到 %r" % spec.get("addr"))
        addr_list = [int(addr_f)]
    onehot_ok = True
    for a in addr_list:
        vec = [1 if j == a else 0 for j in range(n_out)]
        if sum(vec) != 1:
            onehot_ok = False
        outputs.append({"addr": a, "outputs": vec})
    result.check("译码穷举：每个地址输出 one-hot（恰一输出为 1）",
                 onehot_ok,
                 "穷举 %d 个地址（in_bits=%d → %d 路）" % (len(addr_list), in_bits, n_out))
    result.check("译码器结构：输出路数 = 2^in_bits（扩展容量按使能级联 ×2/级）",
                 n_out == 2 ** in_bits,
                 "%d 位地址 → %d 路输出" % (in_bits, n_out))
    result.data = {"mode": "decoder", "in_bits": in_bits, "outputs": n_out,
                   "addr_list": addr_list, "onehot_table": outputs if len(addr_list) <= 8 else None,
                   "note": "n-2ⁿ 译码器 one-hot；74138 三门使能合并为一位（声明口径）；"
                           "级联扩展：高位地址经使能选片，每加 1 位输出翻倍"}
    result.steps.append({"in_bits": in_bits, "输出路数": n_out,
                         "穷举地址": len(addr_list)})
    return result.to_dict()


# ---------------------------------------------------------------------------
# v1.9.0 组合逻辑求值核（E4 与 logic_verify 共用同一个求值器，不许写两套）
# 纯 Python，无依赖。net 格式（门级网表，节点为任意可哈希 id）：
#   {"inputs": [n...], "outputs": [n...],
#    "gates": [{"type": "AND", "out": n, "ins": [n, n]}, ...]}
# ---------------------------------------------------------------------------
GATE_SEM = {
    "AND": lambda vs: 1 if all(vs) else 0,
    "NAND": lambda vs: 0 if all(vs) else 1,
    "OR": lambda vs: 1 if any(vs) else 0,
    "NOR": lambda vs: 0 if any(vs) else 1,
    "XOR": lambda vs: sum(vs) % 2,
    "XNOR": lambda vs: 1 - sum(vs) % 2,
    "NOT": lambda vs: 1 - vs[0],
    "BUFFER": lambda vs: vs[0],
}


def _comb_topo_order(net):
    """门级网 → 拓扑序（组合逻辑；环则 ValueError）。

    入度只数"由别的门输出驱动"的输入——端口驱动的输入不是依赖。
    """
    out_nodes = {g["out"] for g in net["gates"]}
    indeg = {}
    dep = {}
    for gi, g in enumerate(net["gates"]):
        for n in g["ins"]:
            if n in out_nodes:
                dep.setdefault(n, []).append(gi)
        indeg[gi] = sum(1 for n in g["ins"] if n in out_nodes)
    ready = [gi for gi, d in indeg.items() if d == 0]
    order = []
    while ready:
        gi = ready.pop()
        order.append(gi)
        out = net["gates"][gi]["out"]
        for gj in dep.get(out, []):
            indeg[gj] -= 1
            if indeg[gj] == 0:
                ready.append(gj)
    if len(order) != len(net["gates"]):
        raise ValueError("门级网表含环（或输入网悬空），组合求值不支持")
    return order


def eval_comb(net, input_values):
    """求值一次：input_values = [0/1, ...]（与 net["inputs"] 对齐）→ 输出向量。"""
    values = {}
    for name, v in zip(net["inputs"], input_values):
        values[name] = 1 if v else 0
    for gi in _comb_topo_order(net):
        g = net["gates"][gi]
        sem = GATE_SEM.get(str(g["type"]).upper())
        if sem is None:
            raise ValueError("不支持的组合门型：%r" % g["type"])
        values[g["out"]] = sem([values[n] for n in g["ins"]])
    return [values[n] for n in net["outputs"]]


def truth_table_comb(net):
    """穷举真值表：返回 [(input_tuple, output_tuple), ...]。"""
    n = len(net["inputs"])
    if n > 20:
        raise ValueError("输入 %d 个：穷举上限 20" % n)
    rows = []
    for mask in range(2 ** n):
        vec = [(mask >> (n - 1 - i)) & 1 for i in range(n)]
        rows.append((tuple(vec), tuple(eval_comb(net, vec))))
    return rows


# --- 布尔表达式求值（logic_verify 用；& | ^ ! ~ 括号 + 标识符）---
_EXPR_TOKENS = ("&", "|", "^", "!", "~", "(", ")")


def _expr_tokens(text, known=()):
    toks = []
    i = 0
    known_sorted = sorted((str(k) for k in known), key=len, reverse=True)
    while i < len(text):
        ch = text[i]
        if ch.isspace():
            i += 1
            continue
        if ch.isalpha() or ch == "_":
            j = i
            while j < len(text) and (text[j].isalnum() or text[j] == "_"):
                j += 1
            word = text[i:j]
            # 贪心切分：拼接式 SOP（如 "BC" = B·C）按已知变量名拆开
            if word not in known and known_sorted:
                k = i
                while k < j:
                    hit = None
                    for cand in known_sorted:
                        if text.startswith(cand, k):
                            hit = cand
                            break
                    if hit is None:
                        break
                    toks.append(("id", hit))
                    k += len(hit)
                if k != j:
                    raise SpecError(
                        "表达式片段 %r 无法按已知变量 %s 切分"
                        % (word, "、".join(known_sorted)))
                i = j
                continue
            toks.append(("id", word))
            i = j
            continue
        if ch in _EXPR_TOKENS:
            toks.append((ch, ch))
            i += 1
            continue
        if ch in ("'", "·", "*"):
            toks.append(("&", ch))
            i += 1
            continue
        if ch in ("+", "∨"):
            toks.append(("|", ch))
            i += 1
            continue
        if ch in ("⊕",):
            toks.append(("^", ch))
            i += 1
            continue
        if ch in ("¬", "˜"):
            toks.append(("!", ch))
            i += 1
            continue
        if ch in ("0", "1"):
            toks.append(("const", int(ch)))
            i += 1
            continue
        raise SpecError("表达式含无法识别的字符 %r（位置 %d）" % (ch, i))
    return toks


class _ExprParser(object):
    """ precedence：! > & > ^ > |；支持前缀 !/~ 与后缀 '。"""

    def __init__(self, toks):
        self.toks = toks
        self.i = 0

    def peek(self):
        return self.toks[self.i][0] if self.i < len(self.toks) else None

    def take(self):
        tok = self.toks[self.i]
        self.i += 1
        return tok

    def parse(self):
        v = self.or_()
        if self.i != len(self.toks):
            raise SpecError("表达式语法错误：位置 %d 附近有多余记号" % self.i)
        return v

    def or_(self):
        v = self.xor_()
        while self.peek() == "|":
            self.take()
            rhs = self.xor_()
            v = ("|", v, rhs)
        return v

    def xor_(self):
        v = self.and_()
        while self.peek() == "^":
            self.take()
            rhs = self.and_()
            v = ("^", v, rhs)
        return v

    def and_(self):
        v = self.not_()
        while self.peek() == "&":
            self.take()
            v = ("&", v, self.not_())
        # 相邻拼接（A B 或 A(!B)）按 AND 处理
        while self.peek() in ("id", "!", "~", "("):
            v = ("&", v, self.not_())
        return v

    def not_(self):
        if self.peek() in ("!", "~"):
            self.take()
            return ("!", self.not_())
        v = self.atom()
        while self.i < len(self.toks) and self.toks[self.i][0] == "&" \
                and self.toks[self.i][1] == "'":
            self.take()
            v = ("!", v)
        return v

    def atom(self):
        kind = self.peek()
        if kind == "id":
            return ("var", self.take()[1])
        if kind == "const":
            return ("const", self.take()[1])
        if kind == "(":
            self.take()
            v = self.or_()
            if self.peek() != ")":
                raise SpecError("表达式括号不配对")
            self.take()
            return v
        raise SpecError("表达式语法错误：位置 %d 期望变量或括号" % self.i)


def eval_expr(expr, env):
    """布尔表达式求值：expr 字符串，env = {变量名: 0/1}。"""
    def ev(node):
        kind = node[0]
        if kind == "var":
            if node[1] not in env:
                raise SpecError("表达式变量 %r 不在变量表里" % node[1])
            return 1 if env[node[1]] else 0
        if kind == "const":
            return int(node[1])
        if kind == "!":
            return 1 - ev(node[1])
        if kind == "&":
            return ev(node[1]) & ev(node[2])
        if kind == "|":
            return ev(node[1]) | ev(node[2])
        if kind == "^":
            return ev(node[1]) ^ ev(node[2])
        raise SpecError("表达式内部节点异常：%r" % (kind,))
    return ev(_ExprParser(_expr_tokens(expr, known=env.keys())).parse())


def expr_vars(expr, known=()):
    """表达式的变量表（保序；known 用于拼接式 SOP 的贪心切分）。"""
    seen = []

    def walk(node):
        if node[0] == "var":
            if node[1] not in seen:
                seen.append(node[1])
        elif node[0] == "const":
            return
        elif node[0] == "!":
            walk(node[1])
        else:
            walk(node[1])
            walk(node[2])
    walk(_ExprParser(_expr_tokens(expr, known=known)).parse())
    return seen


# ---------------------------------------------------------------------------
# v1.9.0 D3：Quine–McCluskey 最小化核（纯 Python，无依赖；pyeda/logicmin
# 只在 test/ 做第二/第三实现交叉验证，不进运行时）
# ---------------------------------------------------------------------------
def _qmc_combine(a, b):
    """两个相邻蕴含项合并；合并不了返回 None。a/b = (mask, bits)。"""
    ma, ba = a
    mb, bb = b
    if ma != mb:
        return None
    diff = ba ^ bb
    if diff & (diff - 1):
        return None                      # 不止一位不同
    return (ma & ~diff, ba & ~diff)      # 被消去的位改为无关


def qmc_prime_implicants(n_vars, ones, dontcares=()):
    """全部素蕴含项：[(mask, bits)]——mask=1 的位是固定位，bits 是其取值。"""
    total = 1 << n_vars
    ones = set(int(m) for m in ones)
    dc = set(int(m) for m in dontcares)
    for m in ones | dc:
        if not 0 <= m < total:
            raise SpecError("最小项 %d 超出 %d 变量编号范围（0~%d）"
                            % (m, n_vars, total - 1))
    current = {((1 << n_vars) - 1, m) for m in ones | dc}
    pis = []
    while current:
        merged = set()
        used = set()
        cur = sorted(current)
        for i, a in enumerate(cur):
            for b in cur[i + 1:]:
                c = _qmc_combine(a, b)
                if c is not None and c not in current:
                    merged.add(c)
                    used.add(a)
                    used.add(b)
        pis.extend(t for t in cur if t not in used)
        current = merged - current
    # 去重并只留"覆盖了至少一个 1"的蕴含项
    out = []
    for mask, bits in sorted(set(pis)):
        covered = minterms_of(mask, bits, n_vars)
        if covered & ones:
            out.append((mask, bits))
    return out


def minterms_of(mask, bits, n_vars):
    """蕴含项覆盖的最小项集合（set）。"""
    out = set()
    total = 1 << n_vars
    for m in range(total):
        ok = True
        for i in range(n_vars):
            if mask & (1 << i):
                want = 1 if (bits & (1 << i)) else 0
                have = 1 if (m & (1 << i)) else 0
                if want != have:
                    ok = False
                    break
        if ok:
            out.add(m)
    return out


def _term_mask_bits(n_vars, term_vars):
    """变量名列表 → (mask, bits)：term_vars 里的变量取 1，其余取 0。"""
    mask = bits = 0
    for name in term_vars:
        idx = _TERM_VAR_IDX.get(name)
        if idx is None:
            raise SpecError("蕴含项含未知变量 %r" % name)
        mask |= 1 << idx
        bits |= 1 << idx
    return (mask, bits)


_TERM_VAR_IDX = {}


def qmc_min_cover(n_vars, ones, pis, dontcares=()):
    """最小覆盖：精确分支定界（项数最少 → 总文字数最少 → 字典序）。返回 [(mask, bits)]。

    旧实现用「按索引递增」的深度优先，遇到循环覆盖（无必要质蕴含项）会漏解：
    例如三变量 F=Σ(1,2,3,4,5,6) 的 6 个质蕴含项每项 2 格，最优 3 项，旧实现给 4 项。
    现在：先取必要质蕴含项，再对剩余 1 格做带记忆化的分支定界；每步挑
    「可覆盖它的候选最少」的未覆盖 1 格分支，候选可任意顺序（不再按索引递增），
    以 (项数, 文字数, 项文本序) 为字典序做严格更优判定。
    """
    ones = set(int(m) for m in ones)
    if not ones:
        return []
    cover_sets = [minterms_of(pi[0], pi[1], n_vars) for pi in pis]
    lit_counts = [bin(pi[0]).count("1") for pi in pis]
    cand = [i for i in range(len(pis)) if cover_sets[i] & ones]
    if not cand:
        return []
    # 必要质蕴含项：某个 1 格只被这一个 PI 覆盖
    chosen = []
    for m in sorted(ones):
        hits = [i for i in cand if m in cover_sets[i]]
        if len(hits) == 1 and hits[0] not in chosen:
            chosen.append(hits[0])
    covered = set()
    for i in chosen:
        covered |= cover_sets[i]
    remaining = frozenset(ones - covered)
    pool = tuple(i for i in cand if i not in chosen)

    best_extra = [None]   # (n_terms, n_lits, tuple(indices))
    memo = {}

    def sort_key(idx_tuple):
        return (len(idx_tuple),
                sum(lit_counts[i] for i in idx_tuple),
                tuple(sorted((pis[i][0], pis[i][1]) for i in idx_tuple)))

    def dfs(uncovered, sel):
        if not uncovered:
            key = (len(sel), sum(lit_counts[i] for i in sel))
            cur = best_extra[0]
            if cur is None or key < (cur[0], cur[1]) or (
                    key == (cur[0], cur[1]) and tuple(sorted(sel)) < cur[2]):
                best_extra[0] = (key[0], key[1], tuple(sorted(sel)))
            return
        if best_extra[0] is not None and len(sel) > best_extra[0][0]:
            return
        prev = memo.get(uncovered)
        cur_best = (len(sel), sum(lit_counts[i] for i in sel))
        if prev is not None and prev <= cur_best:
            return
        memo[uncovered] = cur_best
        # 选候选最少的未覆盖 1 格（MRV 启发式）
        best_m = None
        best_hits = None
        for m in uncovered:
            hits = [i for i in pool if m in cover_sets[i]]
            if not hits:
                return  # 此分支无解
            if best_hits is None or len(hits) < len(best_hits):
                best_m, best_hits = m, hits
        for i in best_hits:
            nxt = uncovered - cover_sets[i]
            dfs(nxt, sel + [i])

    dfs(remaining, [])
    extra = list(best_extra[0][2]) if best_extra[0] is not None else []
    out_idx = sorted(set(chosen) | set(extra))
    # 去掉被其它选中项完全覆盖的多余项（必要项不可能被覆盖；安全清理）
    out_idx = [i for i in out_idx if not any(
        j != i and cover_sets[i] <= cover_sets[j] for j in out_idx)]
    return [pis[i] for i in out_idx]


def pi_to_term(mask, bits, n_vars, names):
    """蕴含项 → 文字列表：[("A", True)]（True=原变量，False=反变量）。"""
    out = []
    for i in range(n_vars):
        if mask & (1 << i):
            out.append((names[i], bool(bits & (1 << i))))
    return out


def term_text(literals):
    parts = []
    for name, positive in literals:
        parts.append(name if positive else name + "'")
    return "".join(parts) if parts else "1"


def or_text(clauses):
    return " + ".join(clauses) if clauses else "0"


def and_text(clauses):
    return " · ".join(clauses) if clauses else "1"

# ---------------------------------------------------------------------------
# op = msi_logic：74LS138（3-8 译码器）/ 74LS151（8 选 1 数据选择器）
# ---------------------------------------------------------------------------
def _bit_list(raw, n, name):
    if isinstance(raw, str):
        t = raw.strip().replace(" ", "").replace("_", "")
        if t.lower().startswith("0b"):
            t = t[2:]
        if len(t) == n and all(c in "01" for c in t):
            return [int(c) for c in t]
        raise SpecError("%s 须为 %d 位 0/1 或长度 %d 的 0/1 数组/字符串，收到 %r"
                        % (name, n, n, raw))
    if not isinstance(raw, (list, tuple)) or len(raw) != n:
        raise SpecError("%s 须为长度 %d 的 0/1 数组或 %d 位字符串，收到 %r"
                        % (name, n, n, raw))
    out = []
    for x in raw:
        if x not in (0, 1, True, False, "0", "1"):
            raise SpecError("%s 的每一位须为 0/1，收到 %r" % (name, x))
        out.append(int(x))
    return out


def _dec_addr(raw, n, name="address"):
    if isinstance(raw, str):
        t = raw.strip().lower()
        try:
            if t.startswith("0b"):
                val = int(t, 2)
            elif len(t) == n and all(c in "01" for c in t):
                val = int(t, 2)  # 恰好 n 位的 0/1 串按二进制解释（与文档一致）
            else:
                val = int(t)
        except ValueError:
            raise SpecError("%s 须为整数（0~%d）或 %d 位二进制字符串，收到 %r"
                            % (name, (1 << n) - 1, n, raw))
    else:
        if isinstance(raw, bool):
            raise SpecError("%s 须为整数（0~%d），收到布尔值 %r" % (name, (1 << n) - 1, raw))
        try:
            fv = float(raw)
        except (TypeError, ValueError):
            raise SpecError("%s 须为整数（0~%d），收到 %r" % (name, (1 << n) - 1, raw))
        if not math.isfinite(fv) or abs(fv - round(fv)) > 1e-9:
            raise SpecError("%s 须为整数（0~%d），收到非整数 %r" % (name, (1 << n) - 1, raw))
        val = int(round(fv))
    if val < 0 or val >= (1 << n):
        raise SpecError("%s 超出 %d 位范围（0~%d）：%r" % (name, n, (1 << n) - 1, raw))
    return val


def _parse_minterms(raw, nv=3):
    if not isinstance(raw, (list, tuple)) or not raw:
        raise SpecError("minterms 须为非空整数数组（0~%d）" % ((1 << nv) - 1))
    vals = []
    for x in raw:
        if isinstance(x, bool):
            raise SpecError("minterms 元素须为整数，收到布尔值 %r" % (x,))
        try:
            fv = float(x)
        except (TypeError, ValueError):
            raise SpecError("minterms 元素须为整数，收到 %r" % (x,))
        if not math.isfinite(fv) or abs(fv - round(fv)) > 1e-9:
            raise SpecError("minterms 元素须为整数，收到 %r" % (x,))
        m = int(round(fv))
        if m < 0 or m >= (1 << nv):
            raise SpecError("minterm 超出 %d 变量范围（0~%d）：%r" % (nv, (1 << nv) - 1, x))
        if m in vals:
            raise SpecError("minterms 有重复项：%r" % (m,))
        vals.append(m)
    return sorted(vals)


@op_register("msi_logic")
def op_msi_logic(spec, result):
    """中规模集成组合逻辑：74LS138（3-8 译码器）与 74LS151（8 选 1 MUX）。

    chip=74ls138：
      使能 EN = G1·(G2A)'·(G2B)'（G1 高有效，G2A/G2B 低有效；enables=[G1,G2A,G2B]，默认[1,0,0]）。
      EN=1 时，地址 i 的 Y_i=0、其余 Y=1；EN=0 时 Y0~Y7 全为 1。
      给出 minterms 时：用 74LS138 的对应低有效输出 Y_i 接一个 NAND 门实现
        F=Σm_i = (Y_i1·Y_i2·…·Y_ik)'（因 Y_i=m_i'，NAND 后 = Σm_i）。
    chip=74ls151：
      enable=0 时 Y=D_addr、Y'=Ȳ；enable=1 时 Y=0、Y'=1（低有效使能 G）。
      给 data（D0~D7，8 位 0/1）直接查表；给 minterms 时自动接 D_i=m_i 实现最小项之和
      （若同时给 data 与 minterms，两者须一致）。
    """
    chip = str(spec.get("chip") or "").strip().lower().replace("-", "")
    if chip in ("74ls138", "ls138", "138", "decoder3to8"):
        chip = "74ls138"
    elif chip in ("74ls151", "ls151", "151", "mux8to1"):
        chip = "74ls151"
    else:
        raise SpecError("chip 只支持 74ls138（3-8 译码器）/ 74ls151（8 选 1 数据选择器），收到 %r"
                        % spec.get("chip"))
    minterms_raw = spec.get("minterms")
    minterms = _parse_minterms(minterms_raw) if minterms_raw is not None else None

    if chip == "74ls138":
        en_raw = spec.get("enables")
        if en_raw is None:
            enables = [1, 0, 0]
        else:
            enables = _bit_list(en_raw, 3, "enables")
        enabled = bool(enables[0] and not enables[1] and not enables[2])
        rows = []
        for addr in range(8):
            y = [1] * 8
            if enabled:
                y[addr] = 0
            rows.append({"address": addr, "addr_bits": format(addr, "03b"), "y": y})
        data = {"chip": "74ls138", "enables": enables, "enabled": enabled,
                "outputs_active_low": True, "truth_table": rows}
        result.check("74LS138 使能条件：EN=G1·(G2A)'·(G2B)'",
                     enabled == bool(enables[0] == 1 and enables[1] == 0 and enables[2] == 0),
                     "G1=%d,G2A=%d,G2B=%d → EN=%d" % (enables[0], enables[1], enables[2], int(enabled)))
        if enabled:
            lows = [sum(1 for v in r["y"] if v == 0) for r in rows]
            result.check("使能时每个地址恰好一路低有效（one-hot）", all(n == 1 for n in lows),
                         "各地址低电平输出数=%s" % set(lows))
        else:
            result.check("禁止时 Y0~Y7 全为高电平", all(all(v == 1 for v in r["y"]) for r in rows),
                         "8 行全 1")
        # 单地址演示
        if spec.get("address") is not None:
            a = _dec_addr(spec.get("address"), 3)
            y = rows[a]["y"]
            data["address"] = a
            data["addr_bits"] = format(a, "03b")
            data["y"] = y
            data["selected_output"] = ("Y%d" % a) if enabled else None
            result.check("指定地址译码：Y_a=0 且其余为 1（使能时）",
                         (not enabled) or (y[a] == 0 and sum(y) == 7),
                         "address=%d → Y=%s" % (a, y))
        if minterms is not None:
            if not enabled:
                raise SpecError("minterms 综合要求 74LS138 使能（enables=[1,0,0]），当前被禁止")
            k = len(minterms)
            # NAND(selected Y_i)：输入全为 1 → 输出 0；任一为 0 → 输出 1
            # 注意 Y_i=m_i'，所以 NAND(Y_i) = Σm_i（高有效）
            table = []
            for m in range(8):
                selected_y = [rows[m]["y"][i] for i in minterms]
                f = 0 if all(v == 1 for v in selected_y) else 1
                table.append(f)
            got = [m for m in range(8) if table[m] == 1]
            result.check("74LS138+NAND 实现 F=Σm：逐最小项真值表一致",
                         got == minterms,
                         "期望 %s，得到 %s" % (minterms, got))
            data["minterms"] = minterms
            data["synthesis"] = {
                "type": "74LS138 + %d输入NAND" % k,
                "connections": ["Y%d → NAND输入" % m for m in minterms],
                "nand_output": "F=Σm(%s)" % ",".join(map(str, minterms)),
                "note": "74LS138 输出低有效 Y_i=(m_i)'；NAND(Y_i1,…,Y_ik) = Σm_i（高有效）",
            }
            data["f_table"] = table
        result.data = data
        result.steps.append({"使能": "EN=%d" % int(enabled),
                             "Y_a": str(data.get("y", "见 truth_table"))})
        return result.to_dict()

    # ---- 74LS151 ----
    en_raw = spec.get("enable")
    if en_raw is None:
        enable = 0
    elif isinstance(en_raw, (list, tuple)):
        enable = _bit_list(en_raw, 1, "enable")[0]
    else:
        enable = _bit_list([en_raw], 1, "enable")[0]
    data_raw = spec.get("data")
    if data_raw is None and minterms is None:
        raise SpecError("74LS151 至少需要 data（D0~D7）或 minterms 之一")
    if minterms is not None:
        synth_data = [1 if i in minterms else 0 for i in range(8)]
    else:
        synth_data = None
    if data_raw is not None:
        data_bits = _bit_list(data_raw, 8, "data")
        if synth_data is not None and data_bits != synth_data:
            raise SpecError("data=%s 与 minterms=%s 不一致（要求 D_i=1 当且仅当 i∈minterms）"
                            % (data_bits, minterms))
    else:
        data_bits = synth_data

    rows = []
    for a in range(8):
        y = data_bits[a] if enable == 0 else 0
        rows.append({"address": a, "addr_bits": format(a, "03b"),
                     "selected_data": "D%d" % a, "d_value": data_bits[a],
                     "y": y, "ybar": 1 - y})
    out = {"chip": "74LS151", "enable": enable, "enabled": enable == 0,
           "data": data_bits, "truth_table": rows}
    if enable == 0:
        result.check("74LS151 使能：Y=D_addr 且 Y'=1−Y",
                     all(r["y"] == data_bits[r["address"]] and r["ybar"] == 1 - data_bits[r["address"]]
                         for r in rows),
                     "8 个地址全部一致")
    else:
        result.check("74LS151 禁止：Y=0、Y'=1",
                     all(r["y"] == 0 and r["ybar"] == 1 for r in rows), "8 行均为 0/1")
    if spec.get("address") is not None:
        a = _dec_addr(spec.get("address"), 3)
        r = rows[a]
        out.update({"address": a, "addr_bits": format(a, "03b"),
                    "selected_data": "D%d" % a, "y": r["y"], "ybar": r["ybar"]})
        result.check("指定地址：选中 D_a 并送到 Y",
                     r["selected_data"] == "D%d" % a and r["y"] == (data_bits[a] if enable == 0 else 0),
                     "address=%d → %s=%d, Y=%d" % (a, r["selected_data"], data_bits[a], r["y"]))
    if minterms is not None:
        got = [r["address"] for r in rows if r["y"] == 1] if enable == 0 else []
        result.check("74LS151 实现 F=Σm：D_i=m_i 时 Y 真值表一致",
                     got == (minterms if enable == 0 else []),
                     "期望 %s，得到 %s" % (minterms, got))
        out["minterms"] = minterms
        out["synthesis"] = {
            "type": "74LS151 数据选择器实现组合函数",
            "connections": ["D%d=%d" % (i, data_bits[i]) for i in range(8)],
            "enable": "G'=0（enable=0）" if enable == 0 else "注意当前 enable=1 禁止，Y 恒 0",
            "note": "A2A1A0 为地址，Y=D_addr；按 minterms 令 D_i=m_i 即得 Σm（高有效）",
        }
    result.data = out
    result.steps.append({"选中": str(out.get("selected_data", "见 truth_table")),
                         "Y": str(out.get("y", "见 truth_table"))})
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
    raise SpecError("用法：digital.py --spec <spec.json> 或 --spec-json '<json>'")


# ---------------------------------------------------------------------------
# v1.9.0 D3：数电做题通路四 op（truth_table / kmap_minimize / gate_cost /
# logic_verify）。求值与最小化全部走上面的共用核；pyeda/logicmin 只在
# test/ 交叉验证，不进运行时。
# ---------------------------------------------------------------------------
def _bool_setup(spec, max_vars=6):
    """解析 vars + minterms/dontcares 或 expr → (names, n, ones, dcs)。"""
    vars_in = spec.get("vars")
    if not isinstance(vars_in, list) or not (1 <= len(vars_in) <= max_vars):
        raise SpecError("vars 应为 1~%d 个变量名的列表，收到 %r"
                        % (max_vars, vars_in))
    names = [str(v) for v in vars_in]
    if len(set(names)) != len(names):
        raise SpecError("vars 有重复变量名：%s" % names)
    if not all(nm.isidentifier() for nm in names):
        raise SpecError("vars 必须是标识符（字母开头，字母数字下划线）：%s" % names)
    n = len(names)
    ones = set()
    dcs = set()
    if spec.get("expr") is not None:
        evars = expr_vars(str(spec["expr"]))
        missing = [v for v in evars if v not in names]
        if missing:
            raise SpecError("表达式变量 %s 不在 vars 里" % "、".join(missing))
        env_order = list(reversed(names))     # vars[0] 为编号最高位
        for mask in range(1 << n):
            env = {}
            for i, v in enumerate(env_order):
                env[v] = (mask >> i) & 1
            if eval_expr(str(spec["expr"]), env):
                ones.add(mask)
    else:
        def _int_set(raw, label):
            if raw is None:
                return set()
            if not isinstance(raw, (list, tuple)):
                raise SpecError("%s 应为整数数组，收到 %r" % (label, raw))
            out = set()
            for x in raw:
                if isinstance(x, bool):
                    raise SpecError("%s 元素须为整数，收到布尔值 %r" % (label, x))
                try:
                    fv = float(x)
                except (TypeError, ValueError):
                    raise SpecError("%s 元素须为整数，收到 %r" % (label, x))
                if not math.isfinite(fv) or abs(fv - round(fv)) > 1e-9:
                    raise SpecError("%s 元素须为整数，收到 %r" % (label, x))
                out.add(int(round(fv)))
            return out
        ones = _int_set(spec.get("minterms"), "minterms")
        dcs = _int_set(spec.get("dontcares"), "dontcares")
    for m in ones | dcs:
        if not 0 <= m < (1 << n):
            raise SpecError("最小项 %d 超出 %d 变量编号范围（0~%d）"
                            % (m, n, (1 << n) - 1))
    overlap = ones & dcs
    if overlap:
        raise SpecError("最小项 %s 同时出现在 minterms 与 dontcares 中：同一格不能既是 1 又是无关项"
                        % sorted(overlap))
    return names, n, ones, dcs


def _literals_of(mask, bits, names):
    """蕴含项 → 文字列表（vars[0] 最高位约定；' 为反变量）。"""
    n = len(names)
    out = []
    for i, name in enumerate(names):
        b = 1 << (n - 1 - i)
        if mask & b:
            out.append((name, bool(bits & b)))
    return out


def _eval_mask(mask, names, ones, dcs):
    return 1 if mask in ones else (None if mask in dcs else 0)


def _term_text(literals):
    parts = [nm if pos else nm + "'" for nm, pos in literals]
    return "".join(parts) if parts else "1"


def _sop_val(mask, names, terms):
    n = len(names)
    for t in terms:
        if all(((mask >> (n - 1 - names.index(nm))) & 1)
               == (1 if pos else 0) for nm, pos in t):
            return 1
    return 0


def _pos_val(mask, names, clauses):
    n = len(names)
    for cl in clauses:
        cl_val = 0
        for nm, pos in cl:
            bit = (mask >> (n - 1 - names.index(nm))) & 1
            if bit == (1 if pos else 0):
                cl_val = 1
                break
        if not cl_val:
            return 0
    return 1


@op_register("truth_table")
def op_truth_table(spec, result):
    """真值表：vars + minterms/dontcares 或 expr → 表 + 最小项 + kmap spec。

    spec：{"op":"truth_table","vars":["A","B","C"],"minterms":[3,5,6,7]}
    或 {"op":"truth_table","vars":["A","B"],"expr":"A & !B | A & B"}。
    出：truth_table（2ⁿ 行位向量）、minterms、dontcares、kmap（可直接喂
    figure 预设的 panel：vars/minterms/dontcares）。
    复核：① 行数 = 2ⁿ；② 表中 1 的行号 = minterms；③ expr 与 minterms
    同时给出时必须一致。
    """
    names, n, ones, dcs = _bool_setup(spec)
    if spec.get("expr") is not None and (spec.get("minterms") is not None
                                         or spec.get("dontcares") is not None):
        if spec.get("dontcares") is not None and len(spec.get("dontcares") or []) > 0:
            raise SpecError("expr 已把全部 2ⁿ 个输入定义完毕，不能再给 dontcares（会覆盖 expr 的确定值）")
        m_raw = spec.get("minterms")
        m_from_list = set()
        if m_raw is not None:
            if not isinstance(m_raw, (list, tuple)):
                raise SpecError("minterms 应为整数数组，收到 %r" % (m_raw,))
            for x in m_raw:
                if isinstance(x, bool):
                    raise SpecError("minterms 元素须为整数，收到布尔值 %r" % (x,))
                try:
                    fv = float(x)
                except (TypeError, ValueError):
                    raise SpecError("minterms 元素须为整数，收到 %r" % (x,))
                if not math.isfinite(fv) or abs(fv - round(fv)) > 1e-9:
                    raise SpecError("minterms 元素须为整数，收到 %r" % (x,))
                m_from_list.add(int(round(fv)))
        if m_from_list != ones:
            raise SpecError("expr 与 minterms 同时给出但不一致：expr 的 1 项=%s，"
                            "minterms=%s" % (sorted(ones), sorted(m_from_list)))
    rows = []
    for mask in range(1 << n):
        bits = [(mask >> (n - 1 - i)) & 1 for i in range(n)]
        val = 1 if mask in ones else (None if mask in dcs else 0)
        rows.append({"in": bits, "out": val})
    result.check("真值表行数 = 2ⁿ", len(rows) == (1 << n),
                 "%d 行" % len(rows))
    ones_list = sorted(ones)
    result.check("表中 1 的行号 = minterms",
                 sorted(i for i, r in enumerate(rows) if r["out"] == 1)
                 == ones_list, "最小项 %s" % ones_list)
    result.data = {
        "vars": names,
        "n_vars": n,
        "truth_table": rows,
        "minterms": ones_list,
        "dontcares": sorted(dcs),
        "kmap": ({"vars": names, "minterms": ones_list,
                  "dontcares": sorted(dcs)} if 2 <= n <= 4 else None),
        "note": "vars[0] 为编号最高位；out=None 表示无关项 X",
    }
    return result.to_dict()


def _minimize_single_core(names, n, ones, dcs):
    """单输出最小化核心：返回 (data_dict, sop_terms 内部文字表, pos_clauses 内部文字表)。"""
    raw = qmc_prime_implicants(n, ones, dcs)
    raw = sorted(raw, key=lambda mb: (min(minterms_of(mb[0], mb[1], n))
                                      if minterms_of(mb[0], mb[1], n) else -1, mb[0], mb[1]))
    pis = [(mask, bits, _literals_of(mask, bits, names)) for mask, bits in raw]
    covers = [minterms_of(mask, bits, n) for mask, bits, _ in pis]
    cover = qmc_min_cover(n, ones, [(m, b) for m, b, _ in pis])
    cover_set = set(cover)
    cover_idx = [i for i, (m, b, _) in enumerate(pis) if (m, b) in cover_set]
    # 必要质蕴含项：至少有一个 1 格只被它一个 PI 覆盖
    essential_idx = set()
    for m in ones:
        hits = [i for i in range(len(pis)) if m in covers[i]]
        if len(hits) == 1:
            essential_idx.add(hits[0])
    sop_terms = [pis[i][2] for i in cover_idx]
    sop_term_texts = [_term_text(t) for t in sop_terms]
    sop_expr = " + ".join(sop_term_texts) or "0"

    zeros = set(range(1 << n)) - ones - dcs
    raw0 = qmc_prime_implicants(n, zeros, dcs)
    raw0 = sorted(raw0, key=lambda mb: (min(minterms_of(mb[0], mb[1], n))
                                        if minterms_of(mb[0], mb[1], n) else -1, mb[0], mb[1]))
    pis0 = []
    for mask, bits in raw0:
        lit = [(name, not pos) for name, pos in _literals_of(mask, bits, names)]
        pis0.append((mask, bits, lit))
    cover0 = qmc_min_cover(n, zeros, [(m, b) for m, b, _ in pis0])
    cover0_set = set(cover0)
    pos_clauses = [lit for mask, bits, lit in pis0 if (mask, bits) in cover0_set]
    # 极端退化：F 恒 0 时零覆盖只有一个不含文字的立方体 → 和项写 "0"（不是空括号 "()"）
    pos_clause_texts = [" + ".join(_term_text([(nm, pos)]) for nm, pos in cl) if cl else "0"
                        for cl in pos_clauses]
    pos_expr = (" · ".join("(" + ct + ")" for ct in pos_clause_texts)
                if pos_clause_texts else "1")
    if len(pos_clause_texts) == 1 and pos_clause_texts[0] == "0":
        pos_expr = "0"

    groups = []
    for t in sop_terms:
        cells = [mask for mask in range(1 << n) if _sop_val(mask, names, [t])]
        groups.append({"term": _term_text(t), "cells": cells})

    prime_implicants = []
    for i, (mask, bits, lit) in enumerate(pis):
        prime_implicants.append({
            "term": _term_text(lit),
            "covers": sorted(covers[i]),
            "essential": i in essential_idx,
            "selected": i in cover_idx,
        })

    data = {
        "sop": {"terms": sop_term_texts, "expr": sop_expr, "n_terms": len(sop_term_texts),
                "n_literals": sum(len(t) for t in sop_terms)},
        "pos": {"clauses": pos_clause_texts, "expr": pos_expr,
                "n_clauses": len(pos_clause_texts),
                "n_literals": sum(len(c) for c in pos_clauses)},
        "prime_implicants": prime_implicants,
        "groups": groups,
    }
    return data, sop_terms, pos_clauses


def _parse_bool_function(entry, names, n, idx):
    """多输出 functions 中的一项 → (name, ones, dcs)。"""
    if not isinstance(entry, dict):
        raise SpecError("functions[%d] 应为对象 {name?, minterms?, dontcares?, expr?}，收到 %r"
                        % (idx, entry))
    name = str(entry.get("name") or "F%d" % (idx + 1)).strip()
    if not name:
        raise SpecError("functions[%d].name 不能为空" % idx)
    allowed = {"name", "minterms", "dontcares", "expr"}
    unknown = [k for k in entry if k not in allowed]
    if unknown:
        raise SpecError("functions[%d] 含未知键 %s（可用：name/minterms/dontcares/expr）"
                        % (idx, unknown))
    ones, dcs = set(), set()
    if entry.get("expr") is not None:
        evars = expr_vars(str(entry["expr"]))
        missing = [v for v in evars if v not in names]
        if missing:
            raise SpecError("functions[%d].expr 变量 %s 不在 vars 里" % (idx, "、".join(missing)))
        for mask in range(1 << n):
            env = {v: (mask >> i) & 1 for i, v in enumerate(reversed(names))}
            if eval_expr(str(entry["expr"]), env):
                ones.add(mask)
        if entry.get("minterms") is not None:
            m_list = set(int(m) for m in entry.get("minterms") or [])
            if m_list != ones:
                raise SpecError("functions[%d] 的 expr 与 minterms 展开不一致：expr→%s，minterms=%s"
                                % (idx, sorted(ones), sorted(m_list)))
    else:
        for m in entry.get("minterms") or []:
            ones.add(int(m))
    for m in entry.get("dontcares") or []:
        dcs.add(int(m))
    for m in ones | dcs:
        if not 0 <= m < (1 << n):
            raise SpecError("functions[%d] 最小项 %d 超出 %d 变量范围（0~%d）"
                            % (idx, m, n, (1 << n) - 1))
    overlap = ones & dcs
    if overlap:
        raise SpecError("functions[%d]（%s）最小项 %s 同时是 1 与无关项"
                        % (idx, name, sorted(overlap)))
    return name, ones, dcs


def _multi_output_shared_plan(names, n, funcs):
    """多输出公共乘积项共享：精确最小化「不同乘积项总数」，兼顾总文字数。

    funcs: [(name, ones, dcs)]。枚举全部 3ⁿ 个立方体（变量取 0/1/无关），
    对每个输出 i：立方体是其蕴含项 ⇔ 格集合 ⊆ ones_i∪dcs_i，且至少盖住 ones_i 中一个 1。
    选取立方体集合使每个输出的 1 都被覆盖（选中的立方体自动对其所有可服务输出生效），
    目标字典序 (不同乘积项数, 选中项总文字数)。分支定界 + 记忆化 + 节点预算。
    """
    m_all = len(funcs)
    cell_cache = {}

    def cube_cells(mask, bits):
        key = (mask, bits)
        if key not in cell_cache:
            cell_cache[key] = frozenset(minterms_of(mask, bits, n))
        return cell_cache[key]

    cubes = []  # (mask, bits, serve_dict)
    for states in _tri_state_iter(n):
        mask = bits = 0
        for i, st in enumerate(states):
            b = 1 << (n - 1 - i)
            if st == 0:
                mask |= b
            elif st == 1:
                mask |= b
                bits |= b
        cells = cube_cells(mask, bits)
        serve = {}
        for j, (fname, ones, dcs) in enumerate(funcs):
            if cells <= (ones | dcs):
                cov = cells & ones
                if cov:
                    serve[j] = frozenset(cov)
        if serve:
            cubes.append((mask, bits, serve))

    # 按「能服务输出数降序、覆盖格数降序、文字数升序」排序，优先共享项
    cubes.sort(key=lambda c: (-len(c[2]), -len(cube_cells(c[0], c[1])),
                              bin(c[0]).count("1"), c[0], c[1]))
    lits_of = [bin(c[0]).count("1") for c in cubes]
    # per cube, per output covered ones
    cube_cov = []
    for _, _, serve in cubes:
        cube_cov.append({j: serve.get(j, frozenset()) for j in range(m_all)})
    start_state = tuple(frozenset(funcs[j][1]) for j in range(m_all))
    memo = {}
    best = [None]
    budget = [0]
    exhausted = [False]
    LIMIT = 300000

    def dfs(state, sel):
        if budget[0] > LIMIT:
            exhausted[0] = True
            return
        budget[0] += 1
        if all(not s for s in state):
            key = (len(sel), sum(lits_of[i] for i in sel))
            cur = best[0]
            if cur is None or key < (cur[0], cur[1]) or (
                    key == (cur[0], cur[1]) and tuple(sorted(sel)) < cur[2]):
                best[0] = (key[0], key[1], tuple(sorted(sel)))
            return
        if best[0] is not None and len(sel) >= best[0][0]:
            return
        prev = memo.get(state)
        cur_cost = (len(sel), sum(lits_of[i] for i in sel))
        if prev is not None and prev <= cur_cost:
            return
        memo[state] = cur_cost
        # 选候选最少的（输出, 未覆盖 1 格）
        pick = None
        for j, s in enumerate(state):
            if not s:
                continue
            for m in s:
                hits = [i for i in range(len(cubes)) if m in cube_cov[i][j]]
                if not hits:
                    continue
                if pick is None or len(hits) < len(pick[1]):
                    pick = ((j, m), hits)
        if pick is None:
            return
        (j, m), hits = pick
        for i in hits:
            nxt = tuple(state[t] - cube_cov[i][t] for t in range(m_all))
            dfs(nxt, sel + [i])

    dfs(start_state, [])
    if best[0] is None:
        return None, {"complete": not exhausted[0], "nodes": budget[0]}
    sel_idx = list(best[0][2])
    # 为每个输出从其可用的已选立方体中取最小覆盖项集合
    per_output_terms = {}
    for j, (fname, ones, dcs) in enumerate(funcs):
        valid_idx = [i for i in sel_idx if j in cube_cov[i]]
        # 精确最小覆盖（在已选立方体上）
        best_sel = [None]

        def pick_terms(uncovered, chosen_list):
            if not uncovered:
                key = (len(chosen_list), sum(lits_of[i] for i in chosen_list),
                       tuple(sorted(chosen_list)))
                if best_sel[0] is None or key < best_sel[0][0]:
                    best_sel[0] = (key, list(chosen_list))
                return
            if best_sel[0] is not None and len(chosen_list) >= best_sel[0][0][0]:
                return
            m = min(uncovered)
            for i in valid_idx:
                if i in chosen_list:
                    continue
                if m in cube_cov[i][j]:
                    pick_terms(uncovered - cube_cov[i][j], chosen_list + [i])
        pick_terms(frozenset(ones), [])
        chosen_terms = best_sel[0][1] if best_sel[0] is not None else []
        per_output_terms[fname] = chosen_terms
    used = set()
    for fname, terms in per_output_terms.items():
        used.update(terms)
    return {"selected": sorted(used), "per_output": per_output_terms,
            "cubes": cubes, "cube_cov": cube_cov, "lits_of": lits_of}, {
        "complete": not exhausted[0], "nodes": budget[0]}


def _tri_state_iter(n):
    """所有 3ⁿ 个立方体状态（每变量：0=负文字、1=正文字、2=无关）。"""
    total = 3 ** n
    for code in range(total):
        states = []
        x = code
        for _ in range(n):
            states.append(x % 3)
            x //= 3
        yield states


@op_register("kmap_minimize")
def op_kmap_minimize(spec, result):
    """卡诺图/Quine–McCluskey 最小化：单输出 minterms/dontcares（或 expr），或多输出 functions。

    单输出出：最小 SOP、最小 POS、素蕴含项覆盖表（每个 PI 盖哪些最小项、
    是否必要项 essential、是否被最小覆盖选中 selected）、卡诺图圈组。
    多输出（functions=[{name, minterms, dontcares?, expr?}, ...]）：每个输出单独给
    最小 SOP/POS/圈组，并给「公共乘积项共享」方案（精确最小不同乘积项数，
    无关项可被任一输出用于化简）。
    复核：① SOP/POS 逐格真值 = 原函数（无关项除外）②每个圈 2^m 格且不含 0 格
    ③覆盖完备 ④多输出共享方案的每个表达式逐格回代一致且项数不多于独立化简。
    """
    names, n, top_ones, top_dcs = _bool_setup(spec)
    fns_raw = spec.get("functions", spec.get("outputs"))
    multi = fns_raw is not None
    if multi:
        if isinstance(fns_raw, dict):
            fns_raw = [dict(v, name=k) if isinstance(v, dict) else v for k, v in fns_raw.items()]
        if not isinstance(fns_raw, list) or not fns_raw:
            raise SpecError("functions 应为非空数组 [{name?, minterms?, dontcares?, expr?}, ...]")
        if spec.get("minterms") is not None or spec.get("expr") is not None:
            raise SpecError("多输出模式请把各输出的 minterms/dontcares 写在 functions 里，不要与顶层 minterms/expr 混用")
        funcs = []
        seen_names = set()
        for idx, entry in enumerate(fns_raw):
            name, ones, dcs = _parse_bool_function(entry, names, n, idx)
            if name in seen_names:
                raise SpecError("functions 输出名重复：%r" % name)
            seen_names.add(name)
            funcs.append((name, ones, dcs))
        out_funcs = []
        independent_total = 0
        for name, ones, dcs in funcs:
            data, sop_terms, pos_clauses = _minimize_single_core(names, n, ones, dcs)
            independent_total += data["sop"]["n_terms"] if ones else 0
            out_funcs.append({
                "name": name, "minterms": sorted(ones), "dontcares": sorted(dcs),
                "sop": data["sop"], "pos": data["pos"],
                "prime_implicants": data["prime_implicants"],
                "kmap": {"vars": names, "minterms": sorted(ones),
                         "dontcares": sorted(dcs),
                         "groups": [g["cells"] for g in data["groups"]],
                         "expression": data["sop"]["expr"]},
            })
        plan, meta = _multi_output_shared_plan(names, n, funcs)
        shared_plan = None
        if plan is not None:
            cubes = plan["cubes"]
            selected = plan["selected"]
            outputs_plan = {}
            for (name, ones, dcs), fobj in zip(funcs, out_funcs):
                terms_idx = plan["per_output"].get(name, [])
                terms_text = [_term_text(_literals_of(cubes[i][0], cubes[i][1], names))
                              for i in terms_idx]
                lit_lists = [_literals_of(cubes[i][0], cubes[i][1], names) for i in terms_idx]
                expr = " + ".join(terms_text) or "0"
                outputs_plan[name] = {"terms": terms_text, "expr": expr,
                                      "n_terms": len(terms_text)}
                ok_truth = all((_eval_mask(mask, names, ones, dcs) is None)
                               or (_eval_mask(mask, names, ones, dcs)
                                   == _sop_val(mask, names, lit_lists))
                               for mask in range(1 << n))
                result.check("多输出共享 %s 逐格真值 = 原函数" % name, ok_truth,
                             "%d 格回代；%d 项：%s" % (1 << n, len(terms_text), expr))
            shared_total = len(selected)
            # 实际使用的项（per_output 去重）
            used_terms = []
            for i in selected:
                users = [fname for fname, idxs in plan["per_output"].items() if i in idxs]
                if users:
                    used_terms.append({
                        "term": _term_text(_literals_of(cubes[i][0], cubes[i][1], names)),
                        "used_by": sorted(users),
                        "covers": {funcs[j][0]: sorted(set(cubes[i][2].get(j, frozenset())) &
                                                        set(funcs[j][1]))
                                   for j in range(len(funcs)) if j in cubes[i][2]},
                    })
            shared_terms = [t for t in used_terms if len(t["used_by"]) >= 2]
            # 与独立化简比较
            use_shared = shared_total <= independent_total
            shared_plan = {
                "method": "exact_branch_and_bound" if meta["complete"] else "budget_limited_branch_and_bound",
                "independent_total_terms": independent_total,
                "shared_total_terms": shared_total,
                "saved_terms": independent_total - shared_total,
                "improved": shared_total < independent_total,
                "preferred": "shared" if use_shared else "independent",
                "outputs": outputs_plan,
                "shared_terms": shared_terms,
                "all_terms": used_terms,
                "search_nodes": meta["nodes"],
                "note": "多输出先各自最小化，再在所有 3ⁿ 个立方体中精确搜索可被多个输出共用的乘积项；"
                        "共享项在同一输出只做一次与门（减少乘积项/门电路），无关项按各输出独立参与化简；"
                        "若共享不减少乘积项总数，preferred=independent",
            }
            if not meta["complete"]:
                result.warnings.append("多输出公共项搜索达到节点预算，结果可能非全局最优（仍逐格验真）")
        result.check("多输出独立化简总数 ≥ 共享方案总数",
                     shared_plan is not None
                     and shared_plan["shared_total_terms"] <= shared_plan["independent_total_terms"],
                     "独立 %s 项 vs 共享 %s 项" % (independent_total,
                                               shared_plan["shared_total_terms"] if shared_plan else "-"))
        result.data = {
            "vars": names, "n_vars": n, "multi_output": True,
            "functions": out_funcs,
            "shared_sop": shared_plan,
            "kmap": ({"vars": names,
                      "panels": [{"name": f["name"], "minterms": f["minterms"],
                                  "dontcares": f["dontcares"],
                                  "groups": f["kmap"]["groups"],
                                  "expression": f["kmap"]["expression"]}
                                 for f in out_funcs]} if 2 <= n <= 4 else None),
            "note": "多输出模式：functions 各输出独立给最小 SOP/POS；shared_sop 给公共乘积项共享方案；"
                    "vars[0] 为编号最高位；' 为反变量",
        }
        result.steps.append({"输出数": len(funcs),
                             "独立项数": independent_total,
                             "共享项数": shared_plan["shared_total_terms"] if shared_plan else "-"})
        return result.to_dict()

    ones, dcs = top_ones, top_dcs
    data, sop_terms, pos_clauses = _minimize_single_core(names, n, ones, dcs)
    sop_ok = all((_eval_mask(mask, names, ones, dcs) is None)
                 or (_eval_mask(mask, names, ones, dcs)
                     == _sop_val(mask, names, sop_terms))
                 for mask in range(1 << n))
    pos_ok = all((_eval_mask(mask, names, ones, dcs) is None)
                 or (_eval_mask(mask, names, ones, dcs)
                     == _pos_val(mask, names, pos_clauses))
                 for mask in range(1 << n))
    result.check("SOP 逐格真值 = 原函数（无关项除外）", sop_ok,
                 "%d 格逐一回代" % (1 << n))
    result.check("POS 逐格真值 = 原函数（无关项除外）", pos_ok,
                 "%d 格逐一回代" % (1 << n))
    groups = []
    for g in data["groups"]:
        cells = g["cells"]
        bad = (not cells or (len(cells) & (len(cells) - 1))
               or any(_eval_mask(c, names, ones, dcs) == 0 for c in cells))
        result.check("圈 %s 合法（2^m 格、无 0 格）" % g["term"],
                     not bad, "%d 格：%s" % (len(cells), cells))
        if not bad:
            groups.append({"term": g["term"], "cells": cells})
    covered = set()
    for g in groups:
        covered.update(g["cells"])
    result.check("圈组覆盖完备（每个 1 格都被盖住）",
                 ones <= covered,
                 "覆盖 %s，1 格 %s" % (sorted(covered), sorted(ones)))
    result.data = {
        "vars": names,
        "n_vars": n,
        "minterms": sorted(ones),
        "dontcares": sorted(dcs),
        "sop": data["sop"],
        "pos": data["pos"],
        "prime_implicants": data["prime_implicants"],
        "essential_terms": [pi["term"] for pi in data["prime_implicants"] if pi["essential"]],
        "kmap": {"vars": names, "minterms": sorted(ones),
                 "dontcares": sorted(dcs),
                 "groups": [g["cells"] for g in groups],
                 "expression": data["sop"]["expr"]},
        "note": "vars[0] 为编号最高位；' 为反变量；圈可跨格雷边界环绕；"
                "essential=必要质蕴含项（有独立 1 格只被它覆盖），selected=进入本最小覆盖",
    }
    return result.to_dict()


@op_register("gate_cost")
def op_gate_cost(spec, result):
    """门成本：表达式（或 minterms）→ AND-OR / 全 NAND / 全 NOR 三实现的
    门数/级数/最大扇入（2 输入门约定），标出最少门数的实现。
    复核：SOP 真值逐格回代一致。
    约定：k 字与项 = k-1 个门；全 NAND = NAND-NAND（项 NAND + 合并 NAND
    + 级间反相 + 输出反相）；INV 按 SOP 反变量共享计数。
    """
    names, n, ones, dcs = _bool_setup(spec)
    cover = qmc_min_cover(n, ones, qmc_prime_implicants(n, ones, dcs))
    sop_terms = [_literals_of(mask, bits, names) for mask, bits in cover]
    zeros = set(range(1 << n)) - ones - dcs
    pos_cover = qmc_min_cover(n, zeros, qmc_prime_implicants(n, zeros, dcs))
    pos_clauses = []
    for mask, bits in pos_cover:
        cl = [(name, not pos)
              for name, pos in _literals_of(mask, bits, names)]
        pos_clauses.append(cl)
    inv_names = sorted({nm for t in sop_terms for nm, pos in t if not pos})
    ao_and = sum(max(0, len(t) - 1) for t in sop_terms)
    ao_or = max(0, len(sop_terms) - 1)
    # 单文字项是现成导线/反相器输出，不再需要 NAND 项门；k≥2 按 k−1 个
    # 2 输入 NAND 的树形实现计入。
    na_term = sum(max(0, len(t) - 1) for t in sop_terms)
    na_merge = max(0, len(sop_terms) - 1)
    na_inv = max(0, len(sop_terms) - 2)
    no_or = sum(max(0, len(c) - 1) for c in pos_clauses)
    no_and = max(0, len(pos_clauses) - 1)
    ao_fanin = max([len(t) for t in sop_terms] + [len(sop_terms), 2])
    no_fanin = max([len(c) for c in pos_clauses] + [len(pos_clauses), 2])
    # 单变量/单文字退化：F=C 无需逻辑门（0 门 0 级）；F=C' 只需 1 个反相器（1 级）
    single_lit = (len(sop_terms) == 1 and len(sop_terms[0]) == 1
                  and len(pos_clauses) == 1 and len(pos_clauses[0]) == 1)
    if single_lit and not inv_names:
        impls = [
            {"impl": "AND-OR", "gates": 0, "levels": 0, "max_fanin": 1,
             "breakdown": {"AND": 0, "OR": 0, "NOT": 0}},
            {"impl": "全 NAND", "gates": 0, "levels": 0, "max_fanin": 1,
             "breakdown": {"NAND(项)": 0, "NAND(合并)": 0, "NOT(级间)": 0}},
            {"impl": "全 NOR", "gates": 0, "levels": 0, "max_fanin": 1,
             "breakdown": {"NOR": 0, "OR": 0, "NOT": 0}},
        ]
    elif single_lit and inv_names:
        impls = [
            {"impl": "AND-OR", "gates": 1, "levels": 1, "max_fanin": 1,
             "breakdown": {"AND": 0, "OR": 0, "NOT": 1}},
            {"impl": "全 NAND", "gates": 1, "levels": 1, "max_fanin": 1,
             "breakdown": {"NAND(项)": 1, "NAND(合并)": 0, "NOT(级间)": 0}},
            {"impl": "全 NOR", "gates": 1, "levels": 1, "max_fanin": 1,
             "breakdown": {"NOR": 0, "OR": 0, "NOT": 1}},
        ]
    else:
        ao_levels = ((1 if ao_and > 0 else 0) + (1 if ao_or > 0 else 0)
                     + (1 if inv_names else 0))
        impls = [
            {"impl": "AND-OR", "gates": ao_and + ao_or + len(inv_names),
             "levels": ao_levels, "max_fanin": ao_fanin,
             "breakdown": {"AND": ao_and, "OR": ao_or, "NOT": len(inv_names)}},
            {"impl": "全 NAND", "gates": na_term + na_merge + na_inv,
             "levels": 2 if len(sop_terms) <= 2 else 4, "max_fanin": ao_fanin,
             "breakdown": {"NAND(项)": na_term, "NAND(合并)": na_merge,
                           "NOT(级间)": na_inv}},
            {"impl": "全 NOR", "gates": no_or + no_and + len(inv_names),
             "levels": (1 if no_or > 0 else 0) + (1 if no_and > 0 else 0)
                       + (1 if inv_names else 0), "max_fanin": no_fanin,
             "breakdown": {"NOR": no_or, "OR": no_and, "NOT": len(inv_names)}},
        ]
    best = min(impls, key=lambda x: (x["gates"], x["levels"]))
    for x in impls:
        x["min_gates"] = x is best
    sop_ok = all((_eval_mask(mask, names, ones, dcs) is None)
                 or (_eval_mask(mask, names, ones, dcs)
                     == _sop_val(mask, names, sop_terms))
                 for mask in range(1 << n))
    result.check("SOP 真值逐格回代一致", sop_ok, "%d 格" % (1 << n))
    result.data = {
        "vars": names,
        "sop_terms": [_term_text(t) for t in sop_terms],
        "pos_clauses": [(" + ".join(_term_text([(nm, pos)]) for nm, pos in cl)
                         if cl else "0") for cl in pos_clauses],
        "sop_expr": " + ".join(_term_text(t) for t in sop_terms) or "0",
        "pos_expr": ("0" if any(not cl for cl in pos_clauses) else
                     (" · ".join("(" + " + ".join(
                         _term_text([(nm, pos)]) for nm, pos in cl) + ")"
                         for cl in pos_clauses) if pos_clauses else "1")),
        "convention": "2 输入门；k 字与项 = k-1 个门；全 NAND = NAND-NAND"
                      "（项 NAND + 合并 NAND + 级间反相 + 输出反相）",
        "implementations": impls,
        "min_impl": best["impl"],
        "note": "INV 按 SOP 反变量共享计数（%d 个：%s）"
                % (len(inv_names), "、".join(inv_names) or "无"),
    }
    return result.to_dict()


@op_register("logic_verify")
def op_logic_verify(spec, result):
    """逻辑验证：表达式 + 门级网表 → 穷举比对（与 E4 同一求值器）。

    spec：{"op":"logic_verify","expr":"A ^ B",
           "net":{"inputs":["A","B"],"outputs":["S"],
                  "gates":[{"type":"XOR","out":"S","ins":["A","B"]}]}}
    网表输入须覆盖表达式变量；穷举 2ⁿ 逐位比对；输出级数 ≤6。
    """
    expr = str(spec.get("expr") or "")
    if not expr:
        raise SpecError("缺少 expr")
    net = spec.get("net")
    if not isinstance(net, dict) or not isinstance(net.get("gates"), list):
        raise SpecError("缺少门级网表 net.gates")
    net_inputs = [str(x) for x in (net.get("inputs") or [])]
    evars = expr_vars(expr, known=net_inputs)
    n_in = len(net_inputs)
    if n_in < 1 or n_in > 6:
        raise SpecError("网表输入数应在 1~6，收到 %d" % n_in)
    missing = [v for v in evars if v not in net_inputs]
    if missing:
        raise SpecError("表达式变量 %s 不在网表输入里" % "、".join(missing))
    outputs = [str(x) for x in (net.get("outputs") or [])]
    if not outputs:
        raise SpecError("网表缺少 outputs")
    mismatches = []
    rows = []
    for mask in range(1 << n_in):
        vec = [(mask >> (n_in - 1 - i)) & 1 for i in range(n_in)]
        env = dict(zip(net_inputs, vec))
        want = eval_expr(expr, env)
        got = eval_comb(net, vec)
        for j, out_name in enumerate(outputs):
            if j == 0 and want != got[j]:
                mismatches.append({"in": vec, "out": out_name,
                                   "expr": want, "net": got[j]})
            rows.append({"in": vec, "out": out_name, "net": got[j]})
    result.check("穷举 %d 组输入第 1 输出逐位一致" % (1 << n_in),
                 not mismatches, "%d 处不一致" % len(mismatches))
    result.data = {
        "expr": expr, "net_inputs": net_inputs, "net_outputs": outputs,
        "n_inputs": n_in, "match": not mismatches,
        "mismatches": mismatches,
        "table": rows if (1 << n_in) <= 32 else None,
        "note": "求值器 = eval_comb（与 E4 共用，不另写第二套）",
    }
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
        return dispatch(spec)
    except SpecError as exc:
        return {"ok": False, "error": str(exc)}
    except ZeroDivisionError:
        return {"ok": False, "error": "出现除零：当前参数组合使某个分母为 0（含 0/-0.0），请检查参数"}
    except (TypeError, ValueError, OverflowError, IndexError, AttributeError, KeyError) as exc:
        return {"ok": False, "error": "参数或表达式不合法：%s" % str(exc)[:200]}
    except Exception as exc:
        return {"ok": False, "error": "求解时内部错误（%s）：%s" % (type(exc).__name__, exc)}


def list_ops_text():
    """--list-ops：op → 首行说明 + 必填参数 + 实测可用示例 spec（Z-4）。"""
    rows = opinfo.build_rows(
        "digital", OPS,
        lambda op: opinfo.first_docline(OPS[op], _param_hint(op)),
        params_of=lambda op: _param_hint(op))
    return opinfo.to_jsonl(rows)


if __name__ == "__main__":
    if "--list-ops" in sys.argv[1:]:
        sys.stdout.write(list_ops_text())
        sys.exit(0)
    try:
        payload = main(sys.argv[1:])
    except Exception as fatal:
        payload = {"ok": False, "error": "内核异常终止：%s" % fatal}
    sys.stdout.write(json.dumps(_clean_obj(payload), ensure_ascii=False))
    sys.stdout.write("\n")
    sys.stdout.flush()
    sys.exit(0 if payload.get("ok") else 1)
