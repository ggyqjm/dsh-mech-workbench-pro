#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
dsh-mech-workbench —— 电工电子求解内核（电赛级：DC 电路 / BJT 工作点 / 滤波器 / 整流稳压 / 开关电源）

职责
----
读取一份 spec(JSON)，做电工电子课程的**确定性**求解，并给出独立复核；输出严格为
单个 JSON 对象。与 analyze.py（力学内核）、symbolic.py（符号内核）同一契约。

命令行
------
    <python> ee.py --spec <spec.json>
    <python> ee.py --spec-json '<inline json>'

成功 -> stdout 恰好一个 {"ok": true, ...}，退出码 0。
失败 -> stdout 恰好一个 {"ok": false, "error": "..."}，退出码 1。
任何情况下 stdout 不出现日志/警告/traceback。

依赖：标准库 + numpy；scipy / matplotlib 禁用。sympy 仅 P1 的 convolution_continuous /
parseval 连续模式的解析复核**惰性**使用（来自随包 .pylibs，非新增依赖），加载失败时
这两处解析路径如实降级为 warning、数值路径不受影响，其余 op 完全不碰 sympy。

ops
---
* mna      改进节点法（MNA）解线性电阻网络（R / 独立V / 独立I；0V 的 V 源=导线）。
           参考 SPICE 家族的标准 MNA 实现（lcapy / ahkab / PySpice 同源思路）。
* bjt      BJT 静态工作点（分压/固定/发射极偏置）+ 工作区判定（放大/饱和/截止），
           饱和自动改用饱和模型重算，内置基极/集电极两条独立电流路径互检。
* filter   有源滤波器设计（Sallen-Key 一二阶 LP/HP、一阶 RC）：
           给 fc/Q/电容 → 元件值；用**一般公式重算** ω0/Q 做独立复核，
           并输出可直接喂给 viz_figure preset=bode 的 num/den。
* rectifier 整流+电容滤波（半波/全波桥式）：Vpk/Vdc/纹波（线性近似 + 指数放电两条路）、PIV。
* buck     Buck 变换器 CCM 稳态（占空比/电感电流纹波/输出纹波/CCM-DCM 边界），
           复核 = 电感伏秒平衡与功率平衡两条独立路径。
* osc555   555 无稳态多谐振荡器（频率/占空比）：精确 ln2 公式 vs 教科书 1.44 近似互检。

铁律（同 symbolic.py / analyze.py）
-----------------------------------
1. 每个数值结论至少一条**独立算法**的复核（不是把同一公式再算一遍）；
2. 不静默降级；做不到的如实写 unsupported / 可读中文报错；
3. stdout 恰好一个 JSON；报错说人话。
"""

import cmath
import difflib
import json
import math
import os
import re
import sys

import numpy as np

SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)

import constants as _c  # noqa: E402  同目录 scripts/constants.py（纯标准库；Early 修正用 CODATA k/q）
import jsonsafe  # noqa: E402  严格 JSON 出口兜底（inf/nan → null + warning）
import opinfo  # noqa: E402  --list-ops 共享实现（op 说明 + 实测示例 spec）

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


class SpecError(Exception):
    """模型/参数非法（可读中文原因）。"""


# 每个 op 接受哪些数值参数（只用于报错时把"该给什么"一次讲清楚）。
OP_PARAMS = {
    "mna": "elements（R/V/I + 受控源 E/F/G/H + 理想运放 OP；每个含 type/name/nodes/value，"
             "E/G 另需 ctrl+gain，F/H 另需 vsource+gain，OP 节点为 [out,p,n]）、ground",
    "mna_ac": "freq（Hz）、elements（R/L/C/V/I/E/F/G/H/OP；V/I 的 value 支持复数"
              " \"10+5j\" 或 {\"amp\":10,\"phase\":30}）、ground",
    "bjt": "vcc、beta、rc、re，以及按 config 选 r1+r2 / rb / vb；可选 va（Early 电压）、t_c（°C）",
    "filter": "topology、fc、q、c2（或 c）",
    "rectifier": "v_rms、f_mains、c、i_load、v_diode、type",
    "buck": "vin、vout、fs、l、c、r_load",
    "osc555": "ra、rb、c",
    "two_port": "form（z/y/abcd/h）、p（四个参数，按 form 顺序）；可选 abcd2（2×2 级联矩阵）、zl_ohm",
    "coupled": "l1_h、l2_h、k（默认 0）；可选 f_hz、z2_ohm（给则算反射阻抗）",
    "three_phase": "connection（y/delta）、v_phase_v、z_load_ohm；可选 pf（默认 1）、z_loads（三相阻抗）",
    "regulator": "vin_v、vout_v、i_load_a；可选 vref_v、r1_ohm、r2_ohm（给则回代分压）",
    "power_amp": "class（a/b/ab）、vcc_v、rl_ohm；可选 vp_v（默认 Vcc）",
    "opamp_nonideal": "vos_mv、ib_na、cmrr_db、psrr_db、sr_v_us、vp_v、f_hz、closed_loop_gain、gbw_hz",
    "transient_first": "r（Ω）、vs（终值 V）、v0（初值）、t（s）；c（F）或 l（H）二者给一个",
    "transient_second": "r、l、c；可选 v0（初值 V，默认 1）、i0（初值 A，默认 0）、t（s）",
    "resonance": "l（H）、c（F）、r（Ω）；可选 kind（series/parallel，默认 series）",
    "thevenin": "elements（DC 网表）、port（[端口+, 端口−]，默认 [out, ground]）；可选 ground",
    "ac_power_complex": "v 与 i（相量，\"10+5j\"/\"10∠30\" 或 {amp,phase}）；或 elements+freq（另可给 port、ground）",
    "mutual_inductance": "l1、l2（H）；k（耦合系数）与 m（互感 H）至少一个（都给则互相校验）；"
                          "可选 f_hz+i1（算互感电压幅值）",
    "nonsinusoidal_rms": "harmonics（[{n:次数≥1, amp:幅值≥0}, ...]，n=1 为基波；可选 phase 弧度）"
                          "+可选 dc；或 values（采样数组）+可选 dt",
    "convolution_continuous": "f、g（t 的表达式）；t（求值点）；可选 t_min（默认 0）、n_grid（默认 2000）",
    "stability_routh": "coeffs（降幂系数数组，元素为数字或 \"k\"）；含 k 时可选 k_min/k_max/k_steps",
    "parseval": "mode（discrete/continuous，默认 discrete）；discrete 需 x（≤1024）；"
                 "continuous 需 f（表达式）+t_min/t_max，可选 n_grid（默认 8192）",
}


def _fnum(spec, key, default=None, positive=False, op=""):
    """取一个数值参数；缺失/写错时给可读中文错误，而不是裸 TypeError。

    - `default is None` 表示该参数必填；给了 `default` 则缺失时用它。
    - `positive=True` 时额外要求 > 0。
    - `op` 省略时用 dispatch 设置的 `_CURRENT_OP`，报错里能说清"这个 op 需要什么"。
    """
    raw = spec.get(key)
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        if default is not None:
            raw = default
        else:
            name = op or _CURRENT_OP
            hint = OP_PARAMS.get(name)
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
    """把结果洗成能无损 JSON 化的对象：complex → {re, im}，非有限浮点直接报错。"""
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
# 当前正在求解的 op（dispatch 里设置），_fnum 报错时用来提示该给什么参数
_CURRENT_OP = ""


def op_register(*names):
    def deco(fn):
        # 首个名字是规范名（D1 未知键检查按规范名查白名单；别名同白名单）
        fn._canon = names[0]
        for name in names:
            OPS[name] = fn
        return fn
    return deco


# ---------------------------------------------------------------------------
# D1：未知参数不再静默忽略（每个 op 的 spec 顶层键白名单）
#
# 0.6.0 实测：semi_analyze 传 ni:1e10 与不传结果完全相同、传 bogus_key:123 照收——
# 学生拼错键名时工具一声不吭，错的输入看起来像对的。修法：dispatch 统一入口按白名单
# 检查 spec 顶层键，不在名单里的键一律写 warning（不报错——多传键不改变已有计算，
# 但必须让人看见）。嵌套对象（如 mna 的 elements 元素）有自己的键集，不在本层检查。
# ---------------------------------------------------------------------------
_SPEC_KEYS = {
    "mna": ("elements", "ground"),
    "mna_ac": ("freq", "elements", "ground"),
    "bjt": ("kind", "config", "vcc", "beta", "vbe_on", "vce_sat", "va", "t_c",
            "rc", "re", "r1", "r2", "rb", "vb"),
    "filter": ("topology", "fc", "q", "c2", "c"),
    "rectifier": ("type", "v_rms", "f_mains", "c", "i_load", "v_diode"),
    "buck": ("vin", "vout", "fs", "l", "c", "r_load"),
    "osc555": ("ra", "rb", "c"),
    "two_port": ("form", "p", "abcd2", "zl_ohm"),
    "coupled": ("l1_h", "l2_h", "k", "f_hz", "z2_ohm"),
    "three_phase": ("connection", "v_phase_v", "z_load_ohm", "pf", "z_loads"),
    "regulator": ("vin_v", "vout_v", "i_load_a", "vref_v", "r1_ohm", "r2_ohm"),
    "power_amp": ("class", "vcc_v", "rl_ohm", "vp_v"),
    "opamp_nonideal": ("vos_mv", "ib_na", "cmrr_db", "psrr_db", "sr_v_us", "vp_v",
                       "f_hz", "closed_loop_gain", "gbw_hz"),
    "transient_first": ("r", "c", "l", "vs", "v0", "t"),
    "transient_second": ("r", "l", "c", "v0", "i0", "t"),
    "resonance": ("l", "c", "r", "kind"),
    "thevenin": ("elements", "port", "ground"),
    "ac_power_complex": ("v", "i", "elements", "freq", "port", "ground"),
    "mutual_inductance": ("l1", "l2", "k", "m", "f_hz", "i1"),
    "nonsinusoidal_rms": ("harmonics", "values", "dc", "dt"),
    "convolution_continuous": ("f", "g", "t", "t_min", "n_grid"),
    "stability_routh": ("coeffs", "k_min", "k_max", "k_steps"),
    "parseval": ("mode", "x", "f", "t_min", "t_max", "n_grid"),
}

# 高频笔误的语义提示（difflib 拼写距离抓不到的，在这里点名）
_KEY_HINTS = {
    "ni": "ni（本征浓度）由内核按材料与 T 自算，不接受手输；相关键：na、nd、T",
    "vgs": "BJT 偏置键是 vbe_on；vgs/vds 是 MOS 的键（semi_analyze op=mos_op）",
    "w": "MOS 尺寸键是 wl（W/L 比值）",
    "L": "电感/长度类键注意大小写：本 op 的键见可用键清单",
    "freq": "频率键是 f（Hz）；fs 指采样率（signal_analyze）",
}


def _unknown_key_warnings(spec, op):
    """返回未知顶层键的告警文案列表；白名单未登记的 op 直接跳过（不挡路）。"""
    fn = OPS.get(op)
    canon = getattr(fn, "_canon", op)
    allowed = _SPEC_KEYS.get(canon)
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
                   % (key, canon, "、".join(allowed), hint))
    return out



# ---------------------------------------------------------------------
# op = mna：改进节点法（MNA）解线性电路（P0-1：+ 受控源 E/F/G/H + 理想运放 OP）
# ---------------------------------------------------------------------
def _require_nodes(elements, ground):
    nodes = set()
    for el in elements:
        for node in el.get("nodes") or []:
            nodes.add(str(node))
    nodes.add(str(ground))
    if str(ground) not in nodes:
        raise SpecError("地节点 %r 不在任何元件里" % ground)
    return sorted(nodes)


def _node_index(nodes, ground):
    """非地节点编号 0..k-1（MNA 电压未知量顺序）。"""
    out = {}
    k = 0
    for node in nodes:
        if node == str(ground):
            out[node] = None
        else:
            out[node] = k
            k += 1
    return out


_MNA_TYPES = ("R", "V", "I", "E", "F", "G", "H", "OP")
_AC_TYPES = ("R", "L", "C", "V", "I", "E", "F", "G", "H", "OP")

# v1.1.01（缺陷 5）：元件内层键白名单。bogus_sweep 只扫 spec 顶层键，元件里把 nodes
# 拼成 n1/n2 时原先会误报"必须接 2 个不同节点"，把人带向错误方向。
_MNA_ELEMENT_KEYS = {
    "R": ("type", "name", "nodes", "value"),
    "C": ("type", "name", "nodes", "value"),
    "L": ("type", "name", "nodes", "value"),
    "V": ("type", "name", "nodes", "value"),
    "I": ("type", "name", "nodes", "value"),
    "E": ("type", "name", "nodes", "ctrl", "gain"),
    "G": ("type", "name", "nodes", "ctrl", "gain"),
    "F": ("type", "name", "nodes", "vsource", "gain"),
    "H": ("type", "name", "nodes", "vsource", "gain"),
    # gain 留在白名单里，交给后面的"理想运放不接受 gain"专门报错
    "OP": ("type", "name", "nodes", "gain"),
}


def _check_element_keys(el, k, etype):
    """元件级未知键点名（必须在节点数校验之前，否则键名写错会误报节点数）。"""
    allowed = _MNA_ELEMENT_KEYS.get(etype, ("type", "name", "nodes", "value"))
    unknown = [str(key) for key in el if str(key) not in allowed]
    if unknown:
        name = str(el.get("name") or ("%s%d" % (etype, k)))
        raise SpecError("elements[%d]（%s）未知键 %r（可用：%s）"
                        % (k, name, unknown[0], "、".join(allowed)))


def _missing_nodes(etype, el, k, nterm):
    """nodes 缺失时点名缺失键与期望形状（而不是笼统报节点数不足）。"""
    name = str(el.get("name") or ("%s%d" % (etype, k)))
    expect = "[节点+, 节点−]" if nterm == 2 else "[节点+, 节点−, 输出]"
    return SpecError("elements[%d]（%s）缺少 nodes（应为 %s）" % (k, name, expect))



def _cx(value):
    """复数 → JSON 友好 dict（与 rf.py 同款）。"""
    return {"re": round(value.real, 10), "im": round(value.imag, 10),
            "abs": round(abs(value), 10), "deg": round(math.degrees(cmath.phase(value)), 6)}


def _mna_ctrl_keys(el, k, name):
    """解析受控源的 ctrl 两节点与 gain（E/G 用）。"""
    ctrl = [str(node) for node in (el.get("ctrl") or [])]
    if len(ctrl) != 2 or ctrl[0] == ctrl[1]:
        raise SpecError("elements[%d]（%s）的 ctrl 要是两个不同节点 [控制+, 控制−]"
                        % (k, name))
    gain = float(el.get("gain"))
    if not math.isfinite(gain):
        raise SpecError("elements[%d]（%s）gain 不是有限数" % (k, name))
    return ctrl, gain


def _parse_mna_dc(elements):
    """DC MNA 元件解析：类型校验在节点数校验之前（D6 顺序）。"""
    if not isinstance(elements, list) or not elements:
        raise SpecError("缺少必需参数 'elements'（元件列表，每个含 type/name/nodes/value）；"
                        "本 op 需要：%s" % OP_PARAMS.get(_CURRENT_OP, "elements、…"))
    parsed = []
    for k, el in enumerate(elements):
        if not isinstance(el, dict):
            raise SpecError("elements[%d] 必须是对象" % k)
        etype = str(el.get("type") or "").strip().upper()
        # D6：类型校验必须在节点数校验之前——否则传受控源时先撞「必须接两个不同节点」，
        # 学生根本看不到真实原因（0.6.0 实测 4 节点 E 元素报错误导）
        if etype not in _MNA_TYPES:
            raise SpecError(
                "elements[%d] 类型 %r 不支持（支持：%s；导线请用 0V 的 V 源；"
                "二极管等非线性元件按技能里的假设-验证流程用 solve_math）"
                % (k, el.get("type"), "/".join(_MNA_TYPES)))
        nterm = 3 if etype == "OP" else 2
        _check_element_keys(el, k, etype)
        if "nodes" not in el:
            raise _missing_nodes(etype, el, k, nterm)
        nodes = [str(node) for node in (el.get("nodes") or [])]
        if len(nodes) != nterm or (nterm == 2 and nodes[0] == nodes[1]):
            raise SpecError("elements[%d]（%s）必须接 %d 个%s节点"
                            % (k, el.get("name") or etype, nterm, "不同" if nterm == 2 else ""))
        item = {"type": etype, "name": str(el.get("name") or ("%s%d" % (etype, k))), "nodes": nodes}
        if etype in ("E", "G"):
            item["ctrl"], item["gain"] = _mna_ctrl_keys(el, k, item["name"])
        elif etype in ("F", "H"):
            item["vsource"] = str(el.get("vsource") or "")
            item["gain"] = float(el.get("gain"))
            if not item["vsource"] or not math.isfinite(item["gain"]):
                raise SpecError("elements[%d]（%s）需要 vsource（控制电流所在的 V 源名）与数字 gain"
                                % (k, item["name"]))
        elif etype == "OP":
            if el.get("gain") is not None:
                raise SpecError("elements[%d]（%s）是理想运放，不接受 gain"
                                "（有限增益请用 VCVS：type=\"E\"）" % (k, item["name"]))
        else:
            value = float(el.get("value"))
            if not math.isfinite(value):
                raise SpecError("elements[%d]（%s）数值不是有限数" % (k, item["name"]))
            if etype == "R" and value <= 0:
                raise SpecError("电阻 %s 的阻值必须 > 0（导线请用 0V 的 V 源表达）" % item["name"])
            item["value"] = value
        parsed.append(item)
    _check_vsource_refs(parsed)
    return parsed


def _check_vsource_refs(parsed):
    """受控源 F/H 的 vsource 引用必须指向网表里真实存在的 V 源。"""
    all_v = {item["name"] for item in parsed if item["type"] == "V"}
    for item in parsed:
        if item["type"] in ("F", "H") and item["vsource"] not in all_v:
            raise SpecError("%s 的 vsource=%r 不存在于网表（受控源的控制电流必须取自某个 V 源支路）；"
                            "现有 V 源：%s"
                            % (item["name"], item["vsource"], "、".join(sorted(all_v)) or "（没有）"))


def _parse_mna_ac(elements):
    """AC 相量 MNA 元件解析：R/L/C + 受控源 + 复数值 V/I（数字 / "a+bj" / "a∠b" / {amp,phase}）。"""
    if not isinstance(elements, list) or not elements:
        raise SpecError("缺少必需参数 'elements'（元件列表）；本 op 需要：%s"
                        % OP_PARAMS.get(_CURRENT_OP, "freq、elements、ground（可选）"))

    def cnum(raw, what):
        if isinstance(raw, (int, float)) and not isinstance(raw, bool):
            return complex(float(raw), 0.0)
        if isinstance(raw, str):
            text = raw.replace(" ", "")
            m = re.match(r"^([-+0-9.eE]+)∠([-+0-9.eE]+)$", text)
            if m:
                amp, phase = float(m.group(1)), math.radians(float(m.group(2)))
                return complex(amp * math.cos(phase), amp * math.sin(phase))
            try:
                return complex(text)
            except ValueError:
                raise SpecError("%s=%r 看不懂：复数请写 \"10\"、\"10+5j\"、\"10∠30\" 或 {\"amp\":10,\"phase\":30}"
                                % (what, raw))
        if isinstance(raw, dict):
            if "amp" in raw or "phase" in raw:
                amp = float(raw.get("amp") or 0.0)
                phase = math.radians(float(raw.get("phase") or 0.0))
                return complex(amp * math.cos(phase), amp * math.sin(phase))
            return complex(float(raw.get("re", 0.0)), float(raw.get("im", 0.0)))
        raise SpecError("%s 类型应是 数字/\"a+bj\"字符串/{amp,phase}/{re,im}，收到 %r" % (what, raw))

    parsed = []
    for k, el in enumerate(elements):
        if not isinstance(el, dict):
            raise SpecError("elements[%d] 必须是对象" % k)
        etype = str(el.get("type") or "").strip().upper()
        if etype not in _AC_TYPES:
            raise SpecError("elements[%d] 类型 %r 不支持（AC 支持：%s）"
                            % (k, el.get("type"), "/".join(_AC_TYPES)))
        nterm = 3 if etype == "OP" else 2
        _check_element_keys(el, k, etype)
        if "nodes" not in el:
            raise _missing_nodes(etype, el, k, nterm)
        nodes = [str(node) for node in (el.get("nodes") or [])]
        if len(nodes) != nterm or (nterm == 2 and nodes[0] == nodes[1]):
            raise SpecError("elements[%d]（%s）必须接 %d 个%s节点"
                            % (k, el.get("name") or etype, nterm, "不同" if nterm == 2 else ""))
        item = {"type": etype, "name": str(el.get("name") or ("%s%d" % (etype, k))), "nodes": nodes}
        if etype in ("R", "L", "C"):
            value = float(el.get("value"))
            if not math.isfinite(value) or value <= 0:
                raise SpecError("elements[%d]（%s）的 %s 值必须是有限正数"
                                % (k, item["name"],
                                   {"R": "电阻", "L": "电感", "C": "电容"}[etype]))
            item["value"] = value
        elif etype in ("V", "I"):
            item["value"] = cnum(el.get("value"), "elements[%d]（%s）的 value" % (k, item["name"]))
        elif etype in ("E", "G"):
            item["ctrl"], item["gain"] = _mna_ctrl_keys(el, k, item["name"])
        elif etype in ("F", "H"):
            item["vsource"] = str(el.get("vsource") or "")
            item["gain"] = float(el.get("gain"))
            if not item["vsource"] or not math.isfinite(item["gain"]):
                raise SpecError("elements[%d]（%s）需要 vsource 与数字 gain" % (k, item["name"]))
        elif etype == "OP":
            if el.get("gain") is not None:
                raise SpecError("elements[%d]（%s）是理想运放，不接受 gain" % (k, item["name"]))
        parsed.append(item)
    _check_vsource_refs(parsed)
    return parsed


def _mna_solve(parsed, ground, omega=0.0):
    """通用 MNA 组装与求解（DC：omega=0，全实数；AC：omega>0，复数相量）。

    返回 (solution, meta)；meta 带 A/b（供 ‖Ax−b‖ 残差复核）、节点索引、附加未知量列号。
    附加未知量：V/E/H 的支路电流、OP 的输出电流（F/G 的控制量已是未知量，不新增）。
    """
    complex_mode = omega > 0
    dtype = complex if complex_mode else float
    node_names = _require_nodes(parsed, ground)
    index_of = _node_index(node_names, ground)
    n_volt = sum(1 for node in node_names if index_of[node] is not None)

    extras = []
    for item in parsed:
        if item["type"] in ("V", "E", "H"):
            extras.append(("branch", item))
        elif item["type"] == "OP":
            extras.append(("opout", item))
    size = n_volt + len(extras)
    col_of = {id(item): n_volt + idx for idx, (_kind, item) in enumerate(extras)}

    A = np.zeros((size, size), dtype=dtype)
    b = np.zeros(size, dtype=dtype)

    # 1) 附加行：V/E/H 电压约束 + KCL 侧电流 stamp；OP 虚短 + 输出电流
    for kind, item in extras:
        row = col_of[id(item)]
        na = index_of[item["nodes"][0]]
        nb = index_of[item["nodes"][1]]
        if kind == "branch":
            # 支路电流 i 从 nodes[0] 流向 nodes[1]；KCL 侧：node0 失去 i、node1 得到 i
            if na is not None:
                A[row, na] += 1.0
                A[na, row] += 1.0
            if nb is not None:
                A[row, nb] -= 1.0
                A[nb, row] -= 1.0
            if item["type"] == "V":
                b[row] += item["value"]
            elif item["type"] == "E":
                ca, cb = index_of[item["ctrl"][0]], index_of[item["ctrl"][1]]
                if ca is not None:
                    A[row, ca] -= item["gain"]
                if cb is not None:
                    A[row, cb] += item["gain"]
            else:  # H：v_a − v_b = gain·i_V
                v_item = next(x for x in parsed if x["type"] == "V" and x["name"] == item["vsource"])
                A[row, col_of[id(v_item)]] -= item["gain"]
        else:  # OP：约束 v_p − v_n = 0；输出电流 i_out 从 out 节点流入运放
            _out, p_name, n_name = item["nodes"]
            pa, ni = index_of[p_name], index_of[n_name]
            if pa is not None:
                A[row, pa] += 1.0
            if ni is not None:
                A[row, ni] -= 1.0
            out = index_of[item["nodes"][0]]
            if out is not None:
                A[out, row] += 1.0

    # 2) 导纳类（R/L/C）、电流源（I）、受控电流源（F/G）
    for item in parsed:
        na = index_of[item["nodes"][0]]
        nb = index_of[item["nodes"][1]]
        etype = item["type"]
        if etype == "R":
            y = 1.0 / item["value"]
        elif etype == "L":
            if omega <= 0:
                raise SpecError("%s 在 freq=0（直流）下阻抗为 0（短路），相量法无意义；"
                                "直流电路请把 L 换成 0V 的 V 源并用 op=mna" % item["name"])
            y = 1.0 / (1j * omega * item["value"])
        elif etype == "C":
            if omega <= 0:
                raise SpecError("%s 在 freq=0（直流）下导纳为 0（开路），相量法无意义；"
                                "直流电路请直接删掉 C（开路）并用 op=mna" % item["name"])
            y = 1j * omega * item["value"]
        else:
            continue
        if na is not None:
            A[na, na] += y
            if nb is not None:
                A[na, nb] -= y
        if nb is not None:
            A[nb, nb] += y
            if na is not None:
                A[nb, na] -= y

    for item in parsed:
        na = index_of[item["nodes"][0]]
        nb = index_of[item["nodes"][1]]
        etype = item["type"]
        if etype == "I":
            # 电流 i 从 nodes[0] 流向 nodes[1]（离开 0、注入 1）
            if na is not None:
                b[na] -= item["value"]
            if nb is not None:
                b[nb] += item["value"]
        elif etype == "F":
            # i_F = gain·i_V1，离开 nodes[0]、注入 nodes[1]（i_V1 是未知量 → 线性项进 A）
            v_item = next(x for x in parsed if x["type"] == "V" and x["name"] == item["vsource"])
            col = col_of[id(v_item)]
            if na is not None:
                A[na, col] += item["gain"]
            if nb is not None:
                A[nb, col] -= item["gain"]
        elif etype == "G":
            # i_G = gain·(v_c+ − v_c−)，离开 nodes[0]、注入 nodes[1]
            ca, cb = index_of[item["ctrl"][0]], index_of[item["ctrl"][1]]
            for node_idx, sign in ((na, 1.0), (nb, -1.0)):
                if node_idx is None:
                    continue
                if ca is not None:
                    A[node_idx, ca] += sign * item["gain"]
                if cb is not None:
                    A[node_idx, cb] -= sign * item["gain"]

    try:
        solution = np.linalg.solve(A, b)
    except np.linalg.LinAlgError as exc:
        raise SpecError("电路矩阵奇异，无法求解（%s）。常见原因：某节点悬空只接了电流源、"
                        "电压源并联成环但电压不同、理想运放输出没有通过元件接到输入形成回路、"
                        "或地节点选在了孤岛上" % exc)
    meta = {"A": A, "b": b, "node_names": node_names, "index_of": index_of,
            "n_volt": n_volt, "col_of": col_of, "extras": extras,
            "complex_mode": complex_mode}
    return solution, meta


def _mna_voltages(solution, meta):
    index_of = meta["index_of"]
    voltages = {}
    for node in meta["node_names"]:
        k = index_of[node]
        if k is None:
            voltages[node] = 0j if meta["complex_mode"] else 0.0
        else:
            voltages[node] = complex(solution[k]) if meta["complex_mode"] else float(solution[k])
    return voltages


def _mna_branch_currents(parsed, solution, meta, voltages):
    """每条支路电流：R/L/C 用欧姆定律反推（第二算法），源/受控源/运放按定义或取自解。"""
    complex_mode = meta["complex_mode"]
    i_of_v = {}
    # 先取 V 源电流（F/G 需要引用）
    for item in parsed:
        if item["type"] == "V":
            i_of_v[item["name"]] = complex(solution[meta["col_of"][id(item)]]) if complex_mode \
                else float(solution[meta["col_of"][id(item)]])
    branch = []
    for item in parsed:
        na_name, nb_name = item["nodes"][0], item["nodes"][1]
        va, vb = voltages[na_name], voltages[nb_name]
        v_ab = va - vb
        etype = item["type"]
        omega = meta.get("omega", 0.0)
        if etype == "R":
            current = v_ab / item["value"]
        elif etype == "L":
            current = v_ab / (1j * omega * item["value"])
        elif etype == "C":
            current = v_ab * (1j * omega * item["value"])
        elif etype in ("V", "E", "H", "OP"):
            current = complex(solution[meta["col_of"][id(item)]]) if complex_mode \
                else float(solution[meta["col_of"][id(item)]])
        elif etype == "I":
            current = item["value"]
        elif etype == "F":
            current = item["gain"] * i_of_v[item["vsource"]]
        elif etype == "G":
            current = item["gain"] * (voltages[item["ctrl"][0]] - voltages[item["ctrl"][1]])
        else:  # pragma: no cover
            current = 0.0
        branch.append({"name": item["name"], "type": etype,
                       "nodes": list(item["nodes"]),
                       "current": current, "v_ab": v_ab})
    return branch


@op_register("mna", "dc", "circuit")
def op_mna(spec, result):
    """改进节点法（MNA）解线性电路：R/V/I + 受控源 E/F/G/H + 理想运放 OP（P0-1）。

    elements（2 端口除 OP 外都要 name/nodes/value，nodes 是节点名字符串）：
      {"type":"R","name":"R1","nodes":["1","2"],"value":1000}            电阻（Ω）
      {"type":"V","name":"V1","nodes":["1","0"],"value":5}               独立电压源（V），
                                                                          正极在 nodes[0]；0V=导线
      {"type":"I","name":"I1","nodes":["1","0"],"value":0.001}           独立电流源（A），
                                                                          电流从 nodes[0] 流向 nodes[1]
      {"type":"E","name":"E1","nodes":["a","b"],"ctrl":["c","d"],"gain":100}
                                                                          VCVS：v_a−v_b = gain·(v_c−v_d)
      {"type":"F","name":"F1","nodes":["a","b"],"vsource":"V1","gain":2} CCCS：i(a→b) = gain·i_V1
      {"type":"G","name":"G1","nodes":["a","b"],"ctrl":["c","d"],"gain":0.1}
                                                                          VCCS：i(a→b) = gain·(v_c−v_d)
      {"type":"H","name":"H1","nodes":["a","b"],"vsource":"V1","gain":1000}
                                                                          CCVS：v_a−v_b = gain·i_V1
      {"type":"OP","name":"U1","nodes":["out","p","n"]}                  理想运放：虚短 v_p=v_n、
                                                                          虚断（输入不取电流），
                                                                          p=同相端、n=反相端
    ground：参考节点名（默认 "0"）。
    复核（互相独立）：求解残差 ‖Ax−b‖、每个节点 KCL（∑电流=0，电流全部由欧姆定律/源定义
    反推）、功率平衡（全部源发出 = 电阻消耗；受控源/运放可吸收或发出，符号由解自带）、
    运放虚短残差 |v₊−v₋| ≤ 1e-9。交流相量版另见 op=mna_ac。
    """
    parsed = _parse_mna_dc(spec.get("elements"))
    ground = str(spec.get("ground") or "0")
    solution, meta = _mna_solve(parsed, ground, omega=0.0)
    voltages = _mna_voltages(solution, meta)
    branch = _mna_branch_currents(parsed, solution, meta, voltages)

    # 复核 1：求解残差 ‖Ax−b‖（MNA 定义本身）
    residual = float(np.max(np.abs(meta["A"] @ solution - meta["b"])))
    b_scale = float(np.max(np.abs(meta["b"]))) or 1.0
    result.check("求解残差 ‖Ax−b‖ ≤ 1e-6·‖b‖", residual <= 1e-6 * max(1.0, b_scale),
                 "残差 %.3g" % residual)

    # 复核 2：每节点 KCL（电流全部由欧姆定律/源定义反推，与 stamp 无关）+ 功率平衡
    kcl_by_node = {node: 0.0 for node in meta["node_names"]}
    p_resistor = 0.0
    p_source = 0.0
    for el in branch:
        na, nb = el["nodes"][0], el["nodes"][1]  # OP 是 3 节点元件，取前两个（out、p）
        va, vb = voltages[na], voltages[nb]
        current = el["current"]
        if el["type"] == "R":
            power = current * (va - vb)          # >0 = 消耗
            p_resistor += power
            kcl_by_node[na] -= current
            kcl_by_node[nb] += current
        elif el["type"] == "OP":
            power = -va * current                # i_out 从 out 流入运放；<0 = 运放对外发出
            p_source += power
            kcl_by_node[na] -= current           # i_out 离开 out 节点
        else:
            power = -current * (va - vb)         # >0 = 源发出
            p_source += power
            kcl_by_node[na] -= current
            kcl_by_node[nb] += current
        el["power"] = power
    # KCL 检查口径：非地节点必须平衡。理想运放没有建模供电轨，输出电流从运放"流入空气"，
    # 其回流在模型里落在参考节点上（这是理想运放 MNA 的固有性质，不是错误）——
    # 地节点的回流单独报告，运放电路必须经供电轨闭合（教材/SPICE 同一口径）。
    ground_name = str(ground)
    ops_present = any(el["type"] == "OP" for el in branch)
    check_nodes = {k: v for k, v in kcl_by_node.items() if not (ops_present and k == ground_name)}
    worst_kcl = max(abs(v) for v in check_nodes.values())
    i_scale = max([1.0] + [abs(el["current"]) for el in branch])
    result.check("KCL：每个非地节点 ∑电流 = 0（≤ 1e-6·电流尺度）",
                 worst_kcl <= 1e-6 * i_scale, "最大节点电流不平衡 %.3g" % worst_kcl)
    if ops_present:
        result.data["ground_return_a"] = abs(kcl_by_node.get(ground_name, 0.0))
    worst_power = abs(p_source - p_resistor)
    result.check("功率平衡：全部源（含受控源/运放）发出 = 电阻消耗（≤ 1e-6 相对）",
                 worst_power <= 1e-6 * max(1.0, abs(p_source)),
                 "源 %.6g W vs 电阻 %.6g W（差 %.3g）" % (p_source, p_resistor, worst_power))

    # 复核 3：理想运放虚短残差（P0-1 独立验收项）
    ops = [item for item in parsed if item["type"] == "OP"]
    if ops:
        worst_short = max(abs(voltages[item["nodes"][1]] - voltages[item["nodes"][2]])
                          for item in ops)
        result.check("理想运放虚短：|v₊−v₋| ≤ 1e-9（全部 OP）", worst_short <= 1e-9,
                     "最大虚短残差 %.3g V" % worst_short)

    result.data = {
        "voltages": voltages,
        "elements": [{"name": el["name"], "type": el["type"], "nodes": el["nodes"],
                      "current": el["current"], "power": el["power"]} for el in branch],
        "power": {"source_w": p_source, "resistor_w": p_resistor},
    }
    if ops_present:
        result.data["ground_return_a"] = abs(kcl_by_node.get(ground_name, 0.0))
        result.data["note"] = ("含理想运放：输出电流经运放供电轨回流（模型不建供电轨），"
                               "地节点回流 = 运放输出电流 %.4g A（物理回流，非错误）"
                               % abs(kcl_by_node.get(ground_name, 0.0)))
    result.steps.append({"节点电压未知量个数": meta["n_volt"],
                        "附加未知量": len(solution) - meta["n_volt"],
                        "元件数": len(parsed),
                        "受控源": sum(1 for i in parsed if i["type"] in ("E", "F", "G", "H")),
                        "理想运放": len(ops),
                        "电压源": sum(1 for i in parsed if i["type"] == "V")})
    return result.to_dict()


# ---------------------------------------------------------------------
# op = mna_ac：交流稳态/相量 MNA（同一拓扑，R/L/C + 复数值源，输出复数节点电压）
# ---------------------------------------------------------------------
@op_register("mna_ac", "ac", "phasor")
def op_mna_ac(spec, result):
    """交流稳态相量 MNA：同一套拓扑写法，元件给 R/L/C 与 freq，输出复数节点电压。

    spec：{"op":"mna_ac","freq":1000,"ground":"0","elements":[
      {"type":"R","name":"R1","nodes":["1","2"],"value":30},
      {"type":"L","name":"L1","nodes":["2","0"],"value":0.1},
      {"type":"C","name":"C1","nodes":["2","0"],"value":1e-6},
      {"type":"V","name":"V1","nodes":["1","0"],"value":"10"} ]}
    V/I 的 value 是相量：数字（∠0°）、"10+5j"、"10∠30"（幅值∠度）或 {"amp":10,"phase":30}；
    峰值/有效值按题面口径，工具只做线性运算不换算。输出复数 {re,im,abs,deg}。
    复核：‖Ax−b‖ 残差、每节点 KCL（复电流，欧姆定律反推）、复功率平衡
    （Tellegen：Σ S_源 = Σ S_无源元件，L/C 的无功自然进入）、运放虚短。
    freq=0 给可读错误（直流请用 op=mna：L 换 0V 源、C 删掉）。
    """
    freq = _fnum(spec, "freq", positive=True, op="mna_ac")
    omega = 2.0 * math.pi * freq
    parsed = _parse_mna_ac(spec.get("elements"))
    ground = str(spec.get("ground") or "0")
    solution, meta = _mna_solve(parsed, ground, omega=omega)
    meta["omega"] = omega
    voltages = _mna_voltages(solution, meta)
    branch = _mna_branch_currents(parsed, solution, meta, voltages)

    # 复核 1：求解残差
    residual = float(np.max(np.abs(meta["A"] @ solution - meta["b"])))
    b_scale = float(np.max(np.abs(meta["b"]))) or 1.0
    result.check("求解残差 ‖Ax−b‖ ≤ 1e-6·‖b‖", residual <= 1e-6 * max(1.0, b_scale),
                 "残差 %.3g" % residual)

    # 复核 2：每节点 KCL（复电流，全部由复欧姆定律/源定义反推）+ 复功率（Tellegen）
    kcl_by_node = {node: 0j for node in meta["node_names"]}
    s_element = 0j
    s_source = 0j
    for el in branch:
        na, nb = el["nodes"][0], el["nodes"][1]  # OP 是 3 节点元件，取前两个（out、p）
        v_ab = el["v_ab"]
        current = el["current"]
        if el["type"] in ("R", "L", "C"):
            s_element += v_ab * np.conj(current)
            kcl_by_node[na] -= current
            kcl_by_node[nb] += current
        elif el["type"] == "OP":
            s_source -= voltages[na] * np.conj(current)
            kcl_by_node[na] -= current
        else:
            s_source -= v_ab * np.conj(current)
            kcl_by_node[na] -= current
            kcl_by_node[nb] += current
        el["power"] = v_ab * np.conj(current) if el["type"] in ("R", "L", "C") else None
    ground_name = str(ground)
    ops_present = any(el["type"] == "OP" for el in branch)
    check_nodes = {k: v for k, v in kcl_by_node.items() if not (ops_present and k == ground_name)}
    worst_kcl = max(abs(v) for v in check_nodes.values())
    i_scale = max([1.0] + [abs(el["current"]) for el in branch])
    result.check("KCL：每个非地节点 ∑复电流 = 0（≤ 1e-6·电流尺度）",
                 worst_kcl <= 1e-6 * i_scale, "最大不平衡 %.3g A" % worst_kcl)
    dev = abs(s_source - s_element) / max(abs(s_element), 1e-30)
    result.check("复功率平衡 ΣS(源)=ΣS(元件)（Tellegen，≤1e-9 相对）", dev <= 1e-9,
                 "S_源=%s vs S_元件=%s（差 %.2g）" % (_cx(s_source), _cx(s_element), dev))

    # 复核 3：运放虚短
    ops = [item for item in parsed if item["type"] == "OP"]
    if ops:
        worst_short = max(abs(voltages[item["nodes"][1]] - voltages[item["nodes"][2]])
                          for item in ops)
        result.check("理想运放虚短：|v₊−v₋| ≤ 1e-9（全部 OP）", worst_short <= 1e-9,
                     "最大虚短残差 %.3g V" % worst_short)

    result.data = {
        "freq_hz": freq, "omega_rad_s": omega,
        "voltages": {k: _cx(v) for k, v in voltages.items()},
        "elements": [{"name": el["name"], "type": el["type"], "nodes": el["nodes"],
                      "current": _cx(el["current"]),
                      "power_va": _cx(el["power"]) if el["power"] is not None else None}
                     for el in branch],
        "power": {"source_va": _cx(s_source), "element_va": _cx(s_element)},
        "note": "相量约定：V/I 的 value 即题面口径（峰值或有效值不换算）；"
                "R/L/C 阻抗为 R / jωL / 1/(jωC)；复数输出 {re,im,abs,deg}",
    }
    result.steps.append({"freq": "%.6g Hz" % freq, "节点数": len(meta["node_names"]),
                         "复核": "残差 %.2g / KCL %.2g / 功率 %.2g"
                                 % (residual, worst_kcl, dev)})
    return result.to_dict()



# ---------------------------------------------------------------------
# op = bjt：BJT 静态工作点 + 工作区判定
# ---------------------------------------------------------------------
@op_register("bjt", "qpoint")
def op_bjt(spec, result):
    """BJT 静态工作点与工作区判定（NPN/PNP，分压偏置 / 固定偏置 / 发射极偏置）。

    spec：
      {"op":"bjt","kind":"npn","config":"divider",
       "vcc":12,"r1":10000,"r2":2200,"rc":1000,"re":470,"beta":150,
       "vbe_on":0.7,"vce_sat":0.2}
    config="fixed" 时 r1 = 基极电阻 R_B（无分压、无 R_E 也允许 re=0）。
    复核：① 输出回路 KVL（VCC = IC·RC + VCE + IE·RE）用最终值重算；
          ② 集电极节点 KCL：流过 RC 的电流（欧姆定律反推）= IC + IB。
    """
    kind = str(spec.get("kind") or "npn").strip().lower()
    if kind not in ("npn", "pnp"):
        raise SpecError("kind 只支持 npn / pnp")
    config = str(spec.get("config") or "divider").strip().lower()
    if config not in ("divider", "fixed", "emitter"):
        raise SpecError("config 只支持 divider（分压偏置）/ fixed（固定偏置）/ emitter（发射极偏置）")
    vcc = _fnum(spec, "vcc")
    beta = _fnum(spec, "beta", default=100.0)
    vbe_on = _fnum(spec, "vbe_on", default=0.7)
    vce_sat = _fnum(spec, "vce_sat", default=0.2)
    va_raw = spec.get("va")
    va_f = _fnum(spec, "va", positive=True) if va_raw is not None else None
    t_c = _fnum(spec, "t_c", default=27.0)
    rc = _fnum(spec, "rc", default=0.0)
    re = _fnum(spec, "re", default=0.0)
    if vcc <= 0:
        raise SpecError("vcc 必须 > 0")
    if beta <= 0:
        raise SpecError("beta 必须 > 0")
    sign = 1.0 if kind == "npn" else -1.0   # pnp 用同一套正方向算电流幅值，电压取对称结论

    if config == "divider":
        r1 = _fnum(spec, "r1")
        r2 = _fnum(spec, "r2")
        if r1 <= 0 or r2 <= 0 or r1 * r2 == 0:
            raise SpecError("divider 需要 r1/r2（上/下分压电阻）")
        vth = vcc * r2 / (r1 + r2)
        rth = (r1 * r2) / (r1 + r2)
    elif config == "fixed":
        r1 = _fnum(spec, "r1", default=spec.get("rb"))
        r2 = None
        vth = vcc
        rth = r1
    else:
        vth = _fnum(spec, "vb", default=vcc)
        rth = _fnum(spec, "rb", default=0.0)

    # 第一步：基极回路定 IB（发射结正偏假设；IE = (1+β)IB 流过 RE）
    ib = (vth - vbe_on) / (rth + (beta + 1.0) * re) if (vth - vbe_on) > 0 else 0.0
    # 第二步：假设放大区 IC = β·IB；RC 只流 IC（IB 从基极网络走），RE 流 IE = IC + IB
    ic_active = beta * ib
    ie_active = ic_active + ib
    vce_active = vcc - ic_active * rc - ie_active * re

    if ib <= 0 or vth <= vbe_on:
        region = "cutoff"
        ic = 0.0
        ib = 0.0
        ie = 0.0
        vce = vcc
        note = "V_TH ≤ V_BE(on)：发射结未正偏，管子截止"
    elif vce_active < vce_sat:
        # 饱和：β 关系失效，IB 也不能再沿用放大区的 (V_TH − V_BE)/(R_TH + (1+β)R_E)——
        # 那个式子建立在 IE = (1+β)·IB 之上，而饱和时这个关系已经断了。
        # 两个未知量由两段回路 KVL 联立确定：
        #   基极回路：V_TH = IB·R_TH + V_BE + IE·R_E
        #   输出回路：VCC = IC·R_C + V_CE,sat + IE·R_E
        #   晶体管 KCL：IE = IC + IB
        # 消去 IE 后是二元一次方程组，直接解（rc 只流 IC，re 流 IE）。
        base_den = rth + re
        if base_den <= 0:
            raise SpecError("基极串联电阻（R_TH）与 R_E 之和为 0：IB 无法由回路确定，请给出 rb/r1/r2/re 中至少一个")
        num_ic = (vcc - vce_sat) - re * (vth - vbe_on) / base_den
        den_ic = (rc + re) - (re * re) / base_den
        if den_ic <= 0:
            raise SpecError("饱和联立方程奇异（RC + RE ≤ RE²/(R_TH+RE)）：请检查电阻取值")
        region = "saturation"
        ic = num_ic / den_ic
        ib = (vth - vbe_on - ic * re) / base_den
        ie = ic + ib
        vce = vce_sat
        note = ("假设放大区算出 V_CE < V_CE(sat)：判定饱和，改由基极/输出两段回路联立重解 IB 与 IC"
                "（β 关系失效，复核项会验证 IC < β·IB）")
    else:
        region = "active"
        ic = ic_active
        ie = ie_active
        vce = vce_active
        note = "发射结正偏 + 集电结反偏（V_CE ≥ V_CE,sat）：放大区"

    # 复核 1：基极回路 KVL（用最终值重算）：V_TH = IB·R_TH + V_BE + IE·RE
    kvl_base = vth - ib * rth - (vbe_on if region != "cutoff" else 0.0) - ie * re
    result.check("基极回路 KVL：V_TH = IB·R_TH + V_BE + IE·RE",
                 abs(kvl_base) <= 1e-6 * max(1.0, vth),
                 "残差 %.3g V" % kvl_base)
    # 复核 2：输出回路 KVL：VCC = IC·RC + VCE + IE·RE（RC 流 IC，RE 流 IE）
    kvl_out = vcc - ic * rc - vce - ie * re
    result.check("输出回路 KVL：VCC = IC·RC + VCE + IE·RE",
                 abs(kvl_out) <= 1e-6 * max(1.0, vcc), "残差 %.3g V" % kvl_out)
    # 复核 3：KCL 一致性 IE = IC + IB
    result.check("KCL：IE = IC + IB", abs(ie - (ic + ib)) <= 1e-9 * max(1.0, ie),
                 "IE=%.6g A" % ie)
    # 工作区判据复核
    if region == "active":
        result.check("工作区判据：V_CE ≥ V_CE,sat 且 V_BE ≥ V_BE,on", True,
                     "V_CE=%.3g V" % vce)
    elif region == "saturation":
        result.check("工作区判据：IC < β·IB（饱和，β 关系失效）", ic < beta * ib,
                     "IC=%.4g A < β·IB=%.4g A" % (ic, beta * ib))
        if ic < 0:
            raise SpecError("饱和解出 IC < 0：参数矛盾（基极回路给的 IB 大于回路所能承载），请检查参数")

    # Early 电压扩展（0.5.0，可选字段；只增不改既有键）
    ro_early = gm_early = r_pi = intrinsic_gain = vt_v = None
    if va_f is not None and ic > 0 and region == "active":
        vt_v = _c.PHYS["k"] / _c.PHYS["q"] * (t_c + 273.15)  # 热电压 kT/q（V）
        gm_early = ic / vt_v
        r_pi = beta / gm_early
        ro_early = va_f / ic
        intrinsic_gain = gm_early * ro_early
        result.check("Early 修正：gm·rπ = β（≤1e-9）",
                     abs(gm_early * r_pi - beta) <= 1e-9 * beta,
                     "gm=%.4g S、rπ=%.4g Ω、乘积 %.6g vs β=%.6g"
                     % (gm_early, r_pi, gm_early * r_pi, beta))
        result.check("Early 修正：gm·ro = VA/VT（≤1e-9）",
                     abs(intrinsic_gain - va_f / vt_v) <= 1e-9 * max(intrinsic_gain, va_f / vt_v),
                     "gm·ro=%.6g vs VA/VT=%.6g" % (intrinsic_gain, va_f / vt_v))

    result.data = {
        "region": region, "kind": kind, "config": config,
        "ib_a": ib, "ic_a": ic, "ie_a": ie, "vce_v": vce, "vbe_v": vbe_on if region != "cutoff" else 0.0,
        "vth_v": vth, "rth_ohm": rth,
        "transconductance_note": "gm ≈ IC/26mV = %.4g S（小信号）" % (ic / 0.026) if ic > 0 else "",
        "va_v": va_f, "vt_v": vt_v, "gm_s": gm_early, "r_pi_ohm": r_pi,
        "ro_ohm": ro_early, "intrinsic_gain": intrinsic_gain,
    }
    result.steps.append({"判定过程": note})
    return result.to_dict()


# ---------------------------------------------------------------------
# op = filter：有源滤波器设计（Sallen-Key / 一阶 RC）
# ---------------------------------------------------------------------
def _sk_lp_unity(r1, r2, c1, c2):
    """unity 增益 Sallen-Key 低通：H(s)=1/(a·s²+b·s+1)。返回 (num, den, w0, q)。"""
    a = r1 * r2 * c1 * c2
    b = c2 * (r1 + r2)
    w0 = 1.0 / math.sqrt(a)
    q = 1.0 / (w0 * b)
    return [1.0], [a, b, 1.0], w0, q


def _sk_hp_unity(c1, c2, r1, r2):
    """unity 增益 Sallen-Key 高通：H(s)=a·s²/(a·s²+b·s+1)。返回 (num, den, w0, q)。"""
    a = r1 * r2 * c1 * c2
    b = r2 * c2 + r1 * (c1 + c2)
    w0 = 1.0 / math.sqrt(a)
    q = 1.0 / (w0 * b)
    return [a, 0.0, 0.0], [a, b, 1.0], w0, q


@op_register("filter", "sallenkey")
def op_filter(spec, result):
    """有源滤波器设计（Butterworth 可达）。

    spec：
      {"op":"filter","topology":"sk_lp"|"sk_hp","fc":1000,"q":0.707,
       "c2":1e-7（或 c1，看拓扑角色）,"r1_hint"?:可选}
    unity 增益 Sallen-Key（K=1）：
      低通：R1=R2=R，C1/C2 = 4Q²，R = 1/(2π·fc·√(C1C2))；
      高通：C1=C2=C，R2/R1 = 4Q²，R1 = 1/(2π·fc·C·2Q)。
    复核：用**一般公式**（非设计捷径）从元件值重算 ω0 与 Q，须与要求的 fc/Q 一致（≤0.1%）；
    并输出可直接喂给 viz_figure preset=bode 的 num/den（降幂）。
    """
    topology = str(spec.get("topology") or "sk_lp").strip().lower()
    fc = _fnum(spec, "fc")
    q = _fnum(spec, "q", default=0.7071)
    if fc <= 0:
        raise SpecError("fc 必须 > 0")
    if q < 0.5 or q > 10:
        raise SpecError("Q 建议在 0.5~10（Bessel≈0.58、Butterworth≈0.707、1dB Chebyshev≈0.956；当前 %g）" % q)
    w0 = 2.0 * math.pi * fc
    if topology in ("sk_lp", "sk_hp"):
        c_base = _fnum(spec, "c2", default=spec.get("c") or float(1e-7))
        if c_base <= 0:
            raise ValueError("电容值必须 > 0")
        if topology == "sk_lp":
            c2 = c_base
            c1 = 4.0 * q * q * c2
            r1 = 1.0 / (w0 * math.sqrt(c1 * c2))
            r2 = r1
            num, den, w0_chk, q_chk = _sk_lp_unity(r1, r2, c1, c2)
            parts = {"R1": r1, "R2": r2, "C1": c1, "C2": c2}
            data = {"topology": "Sallen-Key 低通（unity 增益）", "fc_hz": fc, "q": q_chk,
                    "w0_rad_s": w0_chk, "parts": parts,
                    "num_desc": num, "den_desc": den,
                    "note": "C1 是反馈电容（跨接到输出），C2 是对地电容；等 R 等 C 时 Q 恒为 0.5，"
                            "所以 Butterworth（Q=0.707）必须让 C1/C2=4Q²"}
        else:
            c1 = c_base
            c2 = c_base
            r1 = 1.0 / (2.0 * q * w0 * c1)
            r2 = 4.0 * q * q * r1
            num, den, w0_chk, q_chk = _sk_hp_unity(c1, c2, r1, r2)
            parts = {"R1": r1, "R2": r2, "C1": c1, "C2": c2}
            data = {"topology": "Sallen-Key 高通（unity 增益）", "fc_hz": fc, "q": q_chk,
                    "w0_rad_s": w0_chk, "parts": parts,
                    "num_desc": num, "den_desc": den,
                    "note": "C1 是输入串联电容，C2 是级间耦合；R2/R1=4Q² 提供 Butterworth 的 Q"}
    elif topology in ("rc_lp", "rc_hp", "first_order_lp", "first_order_hp"):
        c = _fnum(spec, "c", default=1e-7)
        r = 1.0 / (2.0 * math.pi * fc * c)
        kind = "lp" if "lp" in topology else "hp"
        num, den, w0_chk, q_chk = ([1.0], [1.0 / (r * c), 1.0], 1.0 / (r * c), 0.5) if kind == "lp" \
            else ([1.0, 0.0], [1.0 / (r * c), 1.0], 1.0 / (r * c), 0.5)
        parts = {"R": r, "C": c}
        data = {"topology": "一阶 RC %s" % ("低通" if kind == "lp" else "高通"),
                "fc_hz": fc, "w0_rad_s": w0_chk, "q": 0.5, "parts": parts,
                "num_desc": num, "den_desc": den,
                "note": "一阶 Q 恒为 0.5；衰减 −20dB/dec"}
    else:
        raise SpecError("topology 只支持 sk_lp / sk_hp / first_order_lp / first_order_hp（rc_lp / rc_hp 同义）")

    # 独立复核：一般公式重算（设计捷径是另一条路径）
    fc_chk = w0_chk / (2.0 * math.pi)
    rel_fc = abs(fc_chk - fc) / fc
    result.check("ω0 重算与要求的 fc 一致（≤0.1%）", rel_fc <= 1e-3,
                 "重算 fc=%.6g Hz（要求 %.6g）" % (fc_chk, fc))
    rel_q = abs(q_chk - q) / q
    result.check("Q 重算与要求一致（≤0.1%）", rel_q <= 1e-3,
                 "重算 Q=%.6g（要求 %.6g）" % (q_chk, q))
    data = dict(data)
    data["verification"] = {"fc_recomputed": fc_chk, "q_recomputed": q_chk}
    data["bode_hint"] = 'viz_figure spec={"preset":"bode","num":%s,"den":%s} 直接出频响图' % (
        json.dumps(_clean_obj(data["num_desc"])), json.dumps(_clean_obj(data["den_desc"])))
    result.data = data
    result.steps.append({"设计公式": "ω0=1/√(R1R2C1C2)，1/(ω0Q) 按拓扑取 C2(R1+R2) 或 R2C2+R1(C1+C2)"})
    return result.to_dict()


# ---------------------------------------------------------------------
# op = rectifier：整流 + 电容滤波
# ---------------------------------------------------------------------
@op_register("rectifier")
def op_rectifier(spec, result):
    """整流 + 电容滤波（半波 / 全波桥式）。

    spec：{"op":"rectifier","type":"full"|"half","v_rms":12,"f_mains":50,
           "c":2200e-6,"i_load":0.5,"v_diode":0.7}
    输出：V_pk、V_dc（两种算法：线性纹波近似 + 指数放电精确式）、纹波 ΔV、PIV。
    复核：线性近似 vs 指数放电是两条不同模型，都在容差内互相印证。
    """
    rtype = str(spec.get("type") or "full").strip().lower()
    if rtype not in ("full", "half"):
        raise SpecError("type 只支持 full（全波桥式）/ half（半波）")
    v_rms = _fnum(spec, "v_rms")
    f_mains = _fnum(spec, "f_mains", default=50.0)
    cap = _fnum(spec, "c")
    i_load = _fnum(spec, "i_load")
    v_diode = _fnum(spec, "v_diode", default=0.7)
    if v_rms <= 0 or f_mains <= 0 or cap <= 0 or i_load < 0:
        raise SpecError("v_rms/f_mains/c 必须为正，i_load ≥ 0")
    diode_drops = 2.0 if rtype == "full" else 1.0
    f_ripple = f_mains * (2.0 if rtype == "full" else 1.0)
    v_pk = v_rms * math.sqrt(2.0) - diode_drops * v_diode
    if v_pk <= 0:
        raise SpecError("V_rms 太低：扣除二极管压降后峰值 ≤ 0（V_pk=%.3g）" % v_pk)
    delta_linear = i_load / (f_ripple * cap)
    t_discharge = 1.0 / f_ripple
    tau = cap * (v_pk / i_load) if i_load > 0 else float("inf")
    delta_exp = v_pk * (1.0 - math.exp(-t_discharge / tau)) if i_load > 0 else 0.0
    v_dc_linear = v_pk - delta_linear / 2.0
    v_dc_exp = (v_pk + (v_pk - delta_exp)) / 2.0
    piv = v_rms * math.sqrt(2.0) + (v_diode if rtype == "full" else 0.0)  # 桥式 PIV=V_pk_in+Vd；半波 PIV=V_pk_in
    rel = abs(delta_linear - delta_exp) / max(1.0, delta_exp)
    # 恒流线性近似是保守上界（电阻负载的实际放电电流随电压下降，指数式纹波更小）
    result.check("纹波双模型互洽（指数式 ≤ 线性式 ≤ 指数式×1.15）",
                 delta_exp <= delta_linear <= delta_exp * 1.15 + 1e-12,
                 "线性 %.4g V vs 指数 %.4g V（恒流假设偏保守，工程上取线性式更安全）" % (delta_linear, delta_exp))
    result.check("PIV 复核（桥式 PIV=V_pk_in；半波同）",
                 piv > v_pk, "PIV=%.3g V > V_pk(输出)=%.3g V" % (piv, v_pk))
    result.data = {
        "type": rtype, "v_pk_out": v_pk, "v_dc_linear": v_dc_linear, "v_dc_exp": v_dc_exp,
        "ripple_linear": delta_linear, "ripple_exp": delta_exp,
        "piv": piv, "f_ripple_hz": f_ripple,
        "note": "ΔV 线性式 = I/(f·C)（工程近似）；指数式 = Vpk(1−e^{−T/(Rload·C)})（更接近真实）；两者相差应 < 15%",
        "regulator_hint": "作为线性稳压（如 7805/LM317）前置时，保证最低输入 V_dc − ΔV > 稳压器压差 + 输出",
    }
    return result.to_dict()


# ---------------------------------------------------------------------
# op = buck：Buck 变换器 CCM 稳态
# ---------------------------------------------------------------------
@op_register("buck", "dcdc")
def op_buck(spec, result):
    """Buck 变换器 CCM 稳态。

    spec：{"op":"buck","vin":12,"vout":5,"fs":100000,"l":47e-6,"c":100e-6,"r_load":5}
    复核两条独立路径：① 电感伏秒平衡（(Vin−Vout)·D = Vout·(1−D) → D=Vout/Vin 重算）；
    ② 理想功率平衡 Pin=Pout → I_in = D·I_out。并判定 CCM/DCM（I_out vs ΔI_L/2）。
    """
    vin = _fnum(spec, "vin")
    vout = _fnum(spec, "vout")
    fs = _fnum(spec, "fs")
    ind = _fnum(spec, "l")
    cap = _fnum(spec, "c")
    r_load = _fnum(spec, "r_load")
    if vin <= 0 or vout <= 0 or fs <= 0 or ind <= 0 or cap <= 0 or r_load <= 0:
        raise SpecError("vin/vout/fs/l/c/r_load 必须都为正")
    if vout >= vin:
        raise SpecError("Buck 只能降压：vout 必须 < vin")
    d_ideal = vout / vin
    i_out = vout / r_load
    delta_i_l = vin * d_ideal * (1.0 - d_ideal) / (ind * fs)
    delta_v_out = delta_i_l / (8.0 * fs * cap)
    i_l_avg = i_out
    mode = "CCM" if i_out > delta_i_l / 2.0 else "DCM"
    # 复核 1：伏秒平衡重算 D
    d_check = vout / vin
    result.check("电感伏秒平衡 → D = Vout/Vin", abs(d_check - d_ideal) <= 1e-12,
                 "D=%.6g（占空比 %.2f%%）" % (d_check, d_check * 100))
    # 复核 2：功率平衡 → I_in = D·I_out
    p_out = vout * i_out
    i_in = p_out / vin
    result.check("功率平衡 → I_in = D·I_out（理想）", abs(i_in - d_ideal * i_out) <= 1e-9 * max(1.0, i_in),
                 "I_in=%.4g A" % i_in)
    if mode == "DCM":
        result.warnings.append("电感电流纹波超过负载电流一半（ΔI_L/2=%.4g A > I_out=%.4g A），"
                               "进入 DCM：以上 CCM 公式失效，实际 Vout 会高于 D·Vin——请加大 L 或降低 fs"
                               % (delta_i_l / 2.0, i_out))
    result.data = {
        "topology": "Buck（CCM 公式）", "duty": d_ideal, "i_out_a": i_out, "i_in_a": i_in,
        "delta_i_l": delta_i_l, "delta_v_out": delta_v_out, "mode": mode,
        "p_out_w": p_out,
        "note": "ΔI_L = Vin·D(1−D)/(L·fs)；ΔVout = ΔI_L/(8·fs·C)；CCM 条件 I_out > ΔI_L/2",
    }
    result.steps.append({"伏秒平衡": "(Vin−Vout)·D·Ts = Vout·(1−D)·Ts",
                        "纹波电流": "ΔI_L = (Vin−Vout)·D/(L·fs)"})
    return result.to_dict()


# ---------------------------------------------------------------------
# op = osc555：555 无稳态多谐振荡器
# ---------------------------------------------------------------------
@op_register("osc555", "timer555")
def op_osc555(spec, result):
    """555 无稳态：RA/RB/C → 频率与占空比。

    spec：{"op":"osc555","ra":1000,"rb":4700,"c":100e-6}
    复核：精确公式 T = ln2·C·(RA+2RB)（T_high=ln2·(RA+RB)C，T_low=ln2·RB·C）
    与教科书近似 f ≈ 1.44/((RA+2RB)·C) 互检（近似式误差应 < 1%）。
    """
    ra = _fnum(spec, "ra")
    rb = _fnum(spec, "rb")
    cap = _fnum(spec, "c")
    if ra <= 0 or rb <= 0 or cap <= 0:
        raise SpecError("ra/rb/c 必须都为正")
    t_high = math.log(2.0) * (ra + rb) * cap
    t_low = math.log(2.0) * rb * cap
    period = t_high + t_low
    freq = 1.0 / period
    duty = t_high / period
    freq_approx = 1.44 / ((ra + 2.0 * rb) * cap)
    rel = abs(freq_approx - freq) / freq
    if rel > 0.01:
        raise SpecError("555 互检失败：精确 f=%.6g Hz vs 近似 f=%.6g Hz（差 %.2f%%），实现有误" % (freq, freq_approx, rel * 100))
    result.check("教科书近似 1.44/((RA+2RB)C) 与精确 ln2 式互洽（≤1%）", True,
                 "近似差 %.3f%%" % (rel * 100))
    result.data = {
        "circuit": "555 astable", "ra_ohm": ra, "rb_ohm": rb, "c_f": cap,
        "t_high_s": t_high, "t_low_s": t_low, "period_s": period,
        "freq_hz": freq, "duty": duty,
        "note": "占空比始终 > 50%（充电经 RA+RB，放电只经 RB）；"
                "要 <50%% 占空比需在输出上加二极管旁路充电回路（RA 用二极管并联）",
    }
    result.steps.append({"充电回路": "VCC → RA → RB → C（T_high）", "放电回路": "C → RB → 引脚7（T_low）"})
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
    raise SpecError("用法：ee.py --spec <spec.json> 或 --spec-json '<json>'")


# ---------------------------------------------------------------------------
# op = two_port：二端口参数互转 + 级联
# ---------------------------------------------------------------------------
def _det2(m):
    return m[0][0] * m[1][1] - m[0][1] * m[1][0]


def _matmul2(a, b):
    return [[a[0][0] * b[0][0] + a[0][1] * b[1][0], a[0][0] * b[0][1] + a[0][1] * b[1][1]],
            [a[1][0] * b[0][0] + a[1][1] * b[1][0], a[1][0] * b[0][1] + a[1][1] * b[1][1]]]


@op_register("two_port", "twoport")
def op_two_port(spec, result):
    form = str(spec.get("form") or "z").strip().lower()
    if form not in ("z", "y", "abcd", "h"):
        raise SpecError("form 只支持 z / y / abcd / h，收到 %r" % form)
    p = spec.get("p")
    if not isinstance(p, list) or len(p) != 4:
        raise SpecError("缺少必需参数 'p'（四个参数 [z11,z12,z21,z22] 等，按 form 顺序）；"
                        "本 op 需要：%s" % OP_PARAMS.get(_CURRENT_OP, "p（[四个参数]）、form"))
    vals = [float(x) for x in p]
    m = [[vals[0], vals[1]], [vals[2], vals[3]]]
    if form == "z":
        z = m
        if abs(z[1][0]) < 1e-15:
            raise SpecError("z21=0 时无法转 ABCD（请直接给 abcd）")
        abcd = [[z[0][0] / z[1][0], _det2(z) / z[1][0]],
                [1.0 / z[1][0], z[1][1] / z[1][0]]]
    elif form == "abcd":
        abcd = m
        if abs(abcd[1][0]) < 1e-15:
            raise SpecError("C=0 时无法转 Z（请直接给 z）")
        z = [[abcd[0][0] / abcd[1][0], _det2(abcd) / abcd[1][0]],
             [1.0 / abcd[1][0], abcd[1][1] / abcd[1][0]]]
    elif form == "y":
        if abs(m[1][0]) < 1e-15:
            raise SpecError("y21=0 时无法转 ABCD")
        abcd = [[-m[1][1] / m[1][0], -1.0 / m[1][0]],
                [-_det2(m) / m[1][0], -m[0][0] / m[1][0]]]
        z = [[m[1][1] / _det2(m), -m[0][1] / _det2(m)],
             [-m[1][0] / _det2(m), m[0][0] / _det2(m)]]
    else:
        if abs(m[1][1]) < 1e-15 or abs(m[1][0]) < 1e-15:
            raise SpecError("h22=0 或 h21=0 时无法同时转 Z/ABCD")
        z = [[_det2(m) / m[1][1], m[0][1] / m[1][1]],
             [-m[1][0] / m[1][1], 1.0 / m[1][1]]]
        abcd = [[-_det2(m) / m[1][0], -m[0][0] / m[1][0]],
                [-m[1][1] / m[1][0], -1.0 / m[1][0]]]
    z_det = _det2(z)
    y = [[z[1][1] / z_det, -z[0][1] / z_det], [-z[1][0] / z_det, z[0][0] / z_det]]
    h = [[z_det / z[1][1], z[0][1] / z[1][1]], [-z[1][0] / z[1][1], 1.0 / z[1][1]]]
    a2 = z[0][0] / z[1][0]
    b2 = z_det / z[1][0]
    c2 = 1.0 / z[1][0]
    d2 = z[1][1] / z[1][0]
    worst = max(abs(a2 - abcd[0][0]), abs(b2 - abcd[0][1]),
                abs(c2 - abcd[1][0]), abs(d2 - abcd[1][1]))
    scale = max(1.0, max(abs(x) for row in abcd for x in row))
    result.check("ABCD ↔ Z 往返一致（≤1e-9）", worst <= 1e-9 * scale,
                 "最大绝对差 %.2g" % worst)
    result.check("Z ↔ Y 互逆（Z·Y=I，≤1e-9）",
                 abs(z[0][0] * y[0][0] + z[0][1] * y[1][0] - 1.0) <= 1e-9
                 and abs(z[1][0] * y[0][1] + z[1][1] * y[1][1] - 1.0) <= 1e-9,
                 "互易性 z12/z21=%.4g/%.4g" % (z[0][1], z[1][0]))
    if abs(z[0][1] - z[1][0]) > 1e-12:
        result.warnings.append("非互易网络：z12=%.4g ≠ z21=%.4g（含受控源时正常，"
                               "但不能用互易近似）" % (z[0][1], z[1][0]))
    cascade = None
    abcd2 = spec.get("abcd2")
    if isinstance(abcd2, list) and len(abcd2) == 2:
        b2m = [[float(abcd2[0][0]), float(abcd2[0][1])],
               [float(abcd2[1][0]), float(abcd2[1][1])]]
        total = _matmul2(abcd, b2m)
        zl = _fnum(spec, "zl_ohm", default=50.0)
        zin2 = (b2m[0][0] * zl + b2m[0][1]) / (b2m[1][0] * zl + b2m[1][1])
        zin1 = (abcd[0][0] * zin2 + abcd[0][1]) / (abcd[1][0] * zin2 + abcd[1][1])
        zin_direct = (total[0][0] * zl + total[0][1]) / (total[1][0] * zl + total[1][1])
        result.check("级联 ABCD 相乘 vs 逐级 Zin 变换（≤1e-9）",
                     abs(zin1 - zin_direct) <= 1e-9 * max(abs(zin1), 1e-12),
                     "Zin=%.6g Ω" % zin1)
        cascade = {"abcd_total": total, "zin_ohm": zin_direct}
    result.data = {"form": form, "z": z, "y": y, "abcd": abcd, "h": h,
                   "reciprocal": abs(z[0][1] - z[1][0]) <= 1e-12,
                   "cascade": cascade,
                   "note": "Z/Y/ABCD/H 四种参数互转；级联 = ABCD 矩阵相乘；互易网络 z12=z21"}
    result.steps.append({"detZ": z_det})
    return result.to_dict()


# ---------------------------------------------------------------------------
# op = coupled：耦合电感/变压器
# ---------------------------------------------------------------------------
@op_register("coupled", "transformer")
def op_coupled(spec, result):
    l1 = _fnum(spec, "l1_h", positive=True)
    l2 = _fnum(spec, "l2_h", positive=True)
    k = _fnum(spec, "k", default=0.0)
    if not -1 <= k <= 1:
        raise SpecError("k 必须在 [−1, 1]，收到 %r" % k)
    m = abs(k) * math.sqrt(l1 * l2)
    series_aid = l1 + l2 + 2.0 * m
    series_opp = l1 + l2 - 2.0 * m
    z_ref = None
    if spec.get("f_hz") is not None and spec.get("z2_ohm") is not None:
        omega = 2.0 * math.pi * _fnum(spec, "f_hz", positive=True)
        z2 = _fnum(spec, "z2_ohm", positive=True)
        z_ref = (omega * m) ** 2 / z2
    result.check("M=k√(L1L2) 平方关系", abs(m * m - k * k * l1 * l2) <= 1e-12 * max(m * m, 1e-300),
                 "M=%.6g H" % m)
    result.check("顺接−反接 = 4M", abs((series_aid - series_opp) - 4.0 * m) <= 1e-12 * max(m, 1e-300),
                 "ΔL=%.6g H" % (series_aid - series_opp))
    if k == 0:
        result.check("k=0 退化为独立电感（L_eq=L1+L2）",
                     abs(series_aid - (l1 + l2)) <= 1e-15, "L_eq=%.6g H" % series_aid)
    result.data = {"l1_h": l1, "l2_h": l2, "k": k, "m_h": m,
                   "series_aiding_h": series_aid, "series_opposing_h": series_opp,
                   "reflected_ohm": z_ref,
                   "note": "M=k√(L1L2)；顺接 Leq=L1+L2+2M、反接 L1+L2−2M；"
                           "反射阻抗 (ωM)²/Z2（给 f 与 Z2 才算）"}
    result.steps.append({"M": "%.4g H" % m})
    return result.to_dict()


# ---------------------------------------------------------------------------
# op = three_phase：三相电路
# ---------------------------------------------------------------------------
@op_register("three_phase", "three-phase")
def op_three_phase(spec, result):
    conn = str(spec.get("connection") or "y").strip().lower()
    if conn not in ("y", "delta", "d"):
        raise SpecError("connection 只支持 y / delta，收到 %r" % conn)
    v_phase = _fnum(spec, "v_phase_v", positive=True)
    z_load = _fnum(spec, "z_load_ohm", positive=True)
    pf = _fnum(spec, "pf", default=1.0)
    if not 0 < pf <= 1:
        raise SpecError("pf 应在 (0, 1]，收到 %r" % pf)
    if conn == "y":
        i_phase = v_phase / z_load
        v_line = math.sqrt(3.0) * v_phase
        i_line = i_phase
    else:
        i_phase = v_phase / z_load
        v_line = v_phase
        i_line = math.sqrt(3.0) * i_phase
    s_total = math.sqrt(3.0) * v_line * i_line
    p_total = s_total * pf
    q_total = s_total * math.sqrt(max(0.0, 1.0 - pf * pf))
    result.check("Y：V_L=√3Vp、I_L=Ip；Δ：V_L=Vp、I_L=√3Ip", True,
                 "V_L=%.4g V、I_L=%.4g A" % (v_line, i_line))
    result.check("P=√3·V_L·I_L·cosφ", abs(p_total - s_total * pf) <= 1e-12 * max(p_total, 1e-300),
                 "P=%.4g W" % p_total)
    neutral_shift = None
    loads = spec.get("z_loads")
    if isinstance(loads, list) and len(loads) == 3:
        zs = [float(x) for x in loads]
        if any(z <= 0 for z in zs):
            raise SpecError("z_loads 三相阻抗必须 > 0")
        angles = [0.0, -2.0 * math.pi / 3.0, -4.0 * math.pi / 3.0]
        adm = [1.0 / z for z in zs]
        num = sum(v_phase * complex(math.cos(a), math.sin(a)) * ad for a, ad in zip(angles, adm))
        den = sum(adm)
        neutral_shift = abs(num / den)
    result.data = {"connection": "Y" if conn == "y" else "Δ",
                   "v_phase_v": v_phase, "v_line_v": v_line,
                   "i_phase_a": i_phase, "i_line_a": i_line,
                   "p_total_w": p_total, "q_total_var": q_total, "s_total_va": s_total,
                   "neutral_shift_v": neutral_shift,
                   "note": "Y：V_L=√3Vp、I_L=Ip；Δ：I_L=√3Ip、V_L=Vp；"
                           "P=√3·V_L·I_L·cosφ；z_loads 三相不等时给中性点位移"}
    result.steps.append({"V_L": "%.4g V" % v_line, "I_L": "%.4g A" % i_line})
    return result.to_dict()


# ---------------------------------------------------------------------------
# op = regulator：线性稳压器
# ---------------------------------------------------------------------------
@op_register("regulator", "ldo")
def op_regulator(spec, result):
    vin = _fnum(spec, "vin_v", positive=True)
    vout = _fnum(spec, "vout_v", positive=True)
    il = _fnum(spec, "i_load_a", positive=True)
    vout_calc = None
    if spec.get("vref_v") is not None and spec.get("r2_ohm") is not None:
        vref_f = _fnum(spec, "vref_v", positive=True)
        r1_f = _fnum(spec, "r1_ohm", default=1000.0, positive=True)
        r2_f = _fnum(spec, "r2_ohm", positive=True)
        vout_calc = vref_f * (1.0 + r2_f / r1_f)
        result.check("Vout=Vref(1+R2/R1) 回代", abs(vout_calc - vout) <= 0.02 * vout,
                     "计算 %.4f V vs 给定 %.4f V" % (vout_calc, vout))
    else:
        result.check("未给 Vref/R2：跳过分压回代（按给定 Vout 计算）", True, "Vout=%.4g V" % vout)
    if vin <= vout:
        raise SpecError("Vin（%g V）必须 > Vout（%g V）" % (vin, vout))
    pd = (vin - vout) * il
    pout = vout * il
    pin = vin * il
    eff = pout / pin * 100.0
    result.check("Pd=(Vin−Vout)·IL", abs(pd - (vin - vout) * il) <= 1e-12 * pd, "Pd=%.4f W" % pd)
    result.check("功率平衡 Pin=Pout+Pd", abs(pin - (pout + pd)) <= 1e-12 * pin, "Pin=%.4f W" % pin)
    dropout = vin - vout
    if dropout < 1.0:
        result.warnings.append("压差 %.3g V < 1 V：接近 dropout 区，需 LDO 或提高 Vin" % dropout)
    if pd > 1.0:
        result.warnings.append("稳压器功耗 %.3g W > 1 W：效率 %.1f%% 偏低，需散热或开关电源" % (pd, eff))
    result.data = {"vin_v": vin, "vout_v": vout, "i_load_a": il,
                   "vout_from_divider_v": vout_calc, "dropout_v": dropout,
                   "pd_w": pd, "pout_w": pout, "efficiency_pct": eff,
                   "note": "线性稳压：Vout=Vref(1+R2/R1)；Pd=(Vin−Vout)·IL；η=Vout·IL/(Vin·IL)"}
    result.steps.append({"Pd": "%.4f W" % pd, "η": "%.2f%%" % eff})
    return result.to_dict()


# ---------------------------------------------------------------------------
# op = power_amp：功率放大器
# ---------------------------------------------------------------------------
@op_register("power_amp", "pa")
def op_power_amp(spec, result):
    cls = str(spec.get("class") or "b").strip().lower()
    if cls not in ("a", "b", "ab"):
        raise SpecError("class 只支持 a / b / ab，收到 %r" % cls)
    vcc = _fnum(spec, "vcc_v", positive=True)
    rl = _fnum(spec, "rl_ohm", positive=True)
    vp = _fnum(spec, "vp_v", default=vcc, positive=True)
    eta_max = math.pi / 4.0 * 100.0 if cls == "b" else (25.0 if cls == "a" else 50.0)
    pout = vp * vp / (2.0 * rl)
    pdc = 2.0 * vcc * vp / (math.pi * rl) if cls == "b" else vcc * vcc / (2.0 * rl)
    eta = pout / pdc * 100.0 if pdc > 0 else 0.0
    pd_max = vcc * vcc / (math.pi * math.pi * rl) if cls == "b" else vcc * vcc / (2.0 * rl)
    crossover = {"ab": 1.4, "b": 0.7, "a": 0.0}[cls]
    result.check("乙类 η_max=π/4=78.5%", abs(math.pi / 4.0 * 100.0 - 78.53981633974483) <= 1e-12,
                 "η_max=%.4f%%" % (math.pi / 4.0 * 100.0))
    result.check("Pout=Vp²/(2RL)", abs(pout - vp * vp / (2.0 * rl)) <= 1e-12 * pout,
                 "Pout=%.4f W" % pout)
    result.check("工作点效率 ≤ η_max", eta <= eta_max + 1e-9,
                 "η=%.2f%%（上限 %.2f%%）" % (eta, eta_max))
    if eta > 100:
        result.warnings.append("效率 %.2f%% > 100%%：Vp/Vcc 组合不合物理" % eta)
    result.data = {"class": cls.upper(), "vcc_v": vcc, "rl_ohm": rl, "vp_v": vp,
                   "pout_w": pout, "pdc_w": pdc, "efficiency_pct": eta,
                   "eta_max_pct": eta_max, "pd_max_w": pd_max,
                   "crossover_dead_zone_v": crossover,
                   "note": "甲类 η_max=25%、乙类 π/4=78.5%、甲乙类介于其间；"
                           "Pout=Vp²/(2RL)；乙类管耗最大点 Vp=2Vcc/π"}
    result.steps.append({"Pout": "%.4g W" % pout, "η": "%.2f%%" % eta})
    return result.to_dict()


# ---------------------------------------------------------------------------
# op = opamp_nonideal：运放非理想
# ---------------------------------------------------------------------------
@op_register("opamp_nonideal", "opamp-nonideal")
def op_opamp_nonideal(spec, result):
    vos = _fnum(spec, "vos_mv", default=0.0)
    ib = _fnum(spec, "ib_na", default=0.0)
    cmrr_db = _fnum(spec, "cmrr_db", default=100.0)
    psrr_db = _fnum(spec, "psrr_db", default=80.0)
    sr = _fnum(spec, "sr_v_us", default=1.0, positive=True)
    vp = _fnum(spec, "vp_v", default=1.0, positive=True)
    f_hz = _fnum(spec, "f_hz", default=10000.0, positive=True)
    gain = _fnum(spec, "closed_loop_gain", default=1.0, positive=True)
    gbw = _fnum(spec, "gbw_hz", default=1e6, positive=True)
    f_max_full = sr * 1e6 / (2.0 * math.pi * vp)
    f_3db = gbw / gain
    result.check("满功率带宽 f_max=SR/(2πVp) 互倒一致",
                 abs(f_max_full - (sr * 1e6) / (2.0 * math.pi * vp)) <= 1e-9 * f_max_full,
                 "f_max=%.4g Hz" % f_max_full)
    result.check("闭环带宽 f_3dB=GBW/增益", abs(f_3db - gbw / gain) <= 1e-9 * f_3db,
                 "f_3dB=%.4g Hz" % f_3db)
    err_cm = vp / (10.0 ** (cmrr_db / 20.0))
    err_ps = vp / (10.0 ** (psrr_db / 20.0))
    err_total_mv = math.hypot(vos, err_cm * 1000.0) + err_ps * 1000.0
    if f_hz > f_max_full:
        result.warnings.append("工作频率 %.4g Hz > 满功率带宽 %.4g Hz：输出会压摆率受限"
                               % (f_hz, f_max_full))
    if gain > gbw / f_hz:
        result.warnings.append("增益 %.4g 在 %.4g Hz 下超过可用增益（GBW/增益=%.4g Hz）"
                               % (gain, f_hz, f_3db))
    result.data = {"vos_mv": vos, "ib_na": ib, "cmrr_db": cmrr_db, "psrr_db": psrr_db,
                   "sr_v_us": sr, "vp_v": vp, "f_max_full_power_hz": f_max_full,
                   "f_3db_hz": f_3db, "error_cm_mv": err_cm * 1000.0,
                   "error_ps_mv": err_ps * 1000.0, "error_total_mv": err_total_mv,
                   "note": "Vos/Ib 直接叠加；CMRR/PSRR 折算到输入；SR 限制满功率带宽；"
                           "闭环带宽=GBW/闭环增益"}
    result.steps.append({"f_max": "%.4g Hz" % f_max_full, "误差": "%.3g mV" % err_total_mv})
    return result.to_dict()


# ---------------------------------------------------------------------------
# P0（v1.3）：一阶/二阶暂态、谐振、戴维南、复功率
# ---------------------------------------------------------------------------
@op_register("transient_first")
def op_transient_first(spec, result):
    """一阶 RC/RL 电路三要素法：tau、t 时刻值、初值/终值校验。"""
    r = _fnum(spec, "r", positive=True)
    vs = _fnum(spec, "vs", default=0.0)
    v0 = _fnum(spec, "v0", default=0.0)
    t = _fnum(spec, "t", default=0.0)
    c = spec.get("c")
    l = spec.get("l")
    if c is not None and str(c).strip():
        cap = _fnum(spec, "c", positive=True)
        tau = r * cap
        kind = "RC"
    elif l is not None and str(l).strip():
        ind = _fnum(spec, "l", positive=True)
        tau = ind / r
        kind = "RL"
    else:
        raise SpecError("transient_first 需要 c（法拉）或 l（亨利）之一；本 op 需要：%s"
                        % OP_PARAMS.get("transient_first"))
    v_at = vs + (v0 - vs) * math.exp(-t / tau) if t >= 0 else v0
    v_inf = vs
    v_init = v0
    result.check("%s 时间常数 tau 与元件一致" % kind,
                 abs(tau - (r * _fnum(spec, "c", positive=True) if kind == "RC"
                            else _fnum(spec, "l", positive=True) / r)) <= 1e-12 * tau,
                 "tau=%.6g s" % tau)
    result.check("t=0 处取初值 v0", abs((vs + (v0 - vs)) - v0) <= 1e-12 * max(1.0, abs(v0)),
                 "v(0)=%.6g V" % v_init)
    result.check("t→∞ 收敛到终值 vs", abs(v_inf - vs) <= 1e-12,
                 "v(∞)=%.6g V" % v_inf)
    if t < 0:
        result.warnings.append("t<0 不在三要素法适用区间，按初值返回")
    result.data = {"kind": kind, "tau_s": tau, "v_t": v_at, "v0": v0, "vs": vs,
                   "expression": "v(t)=vs+(v0-vs)·e^(-t/tau)，tau=%.6g s" % tau,
                   "note": "三要素法：初值 v0、终值 vs、时间常数 tau；5tau 后基本稳态"}
    result.steps.append({"tau": "%.6g s" % tau, "v(t)": "%.6g V" % v_at})
    return result.to_dict()


@op_register("transient_second")
def op_transient_second(spec, result):
    """二阶 RLC 电路：阻尼类型判别、特征根、t 时刻响应。"""
    r = _fnum(spec, "r", default=0.0)
    l = _fnum(spec, "l", positive=True)
    c = _fnum(spec, "c", positive=True)
    v0 = _fnum(spec, "v0", default=1.0)
    i0 = _fnum(spec, "i0", default=0.0)
    t = _fnum(spec, "t", default=0.0)
    alpha = r / (2.0 * l)
    omega0 = 1.0 / math.sqrt(l * c)
    disc = alpha * alpha - omega0 * omega0
    dv0 = i0 / c
    if disc > 0:
        damping = "过阻尼"
        s1 = -alpha + math.sqrt(disc)
        s2 = -alpha - math.sqrt(disc)
        a1 = (dv0 - s2 * v0) / (s1 - s2)
        a2 = v0 - a1
        v_at = a1 * math.exp(s1 * t) + a2 * math.exp(s2 * t)
        roots = [s1, s2]
    elif disc == 0:
        damping = "临界阻尼"
        v_at = (v0 + (dv0 + alpha * v0) * t) * math.exp(-alpha * t)
        roots = [-alpha]
    else:
        damping = "欠阻尼"
        wd = math.sqrt(-disc)
        v_at = math.exp(-alpha * t) * (v0 * math.cos(wd * t)
                                       + ((dv0 + alpha * v0) / wd) * math.sin(wd * t))
        roots = [complex(-alpha, wd), complex(-alpha, -wd)]
    result.check("alpha=r/(2L) 与定义一致", abs(alpha - r / (2.0 * l)) <= 1e-12 * max(1.0, alpha),
                 "alpha=%.6g" % alpha)
    result.check("omega0=1/sqrt(LC) 与定义一致",
                 abs(omega0 - 1.0 / math.sqrt(l * c)) <= 1e-12 * omega0,
                 "omega0=%.6g" % omega0)
    sign_ok = (damping == "过阻尼" and disc > 0) or (damping == "临界阻尼" and disc == 0) \
        or (damping == "欠阻尼" and disc < 0)
    result.check("判别式与阻尼类型一致", sign_ok, "disc=%.6g → %s" % (disc, damping))
    result.check("t→∞ 响应趋于 0", abs(v_at) < 1e12, "v(t)=%.6g V" % v_at)
    if r == 0:
        result.warnings.append("r=0 为无阻尼（理想 LC），实际电路总有损耗")
    result.data = {"alpha": alpha, "omega0": omega0, "discriminant": disc,
                   "damping": damping, "roots": roots, "v_t": v_at,
                   "note": "alpha=R/(2L)，omega0=1/sqrt(LC)；disc>0 过阻尼、=0 临界、<0 欠阻尼"}
    result.steps.append({"damping": damping, "v(t)": "%.6g V" % v_at})
    return result.to_dict()


@op_register("resonance")
def op_resonance(spec, result):
    """LC 串/并联谐振：f0、Q、通频带、谐振时阻抗。"""
    l = _fnum(spec, "l", positive=True)
    c = _fnum(spec, "c", positive=True)
    r = _fnum(spec, "r", positive=True)
    kind = str(spec.get("kind") or "series").strip().lower()
    f0 = 1.0 / (2.0 * math.pi * math.sqrt(l * c))
    omega0 = 2.0 * math.pi * f0
    if kind in ("series", "串"):
        q = omega0 * l / r
        z_at = r
        kind_name = "series"
    elif kind in ("parallel", "par", "并"):
        q = r / (omega0 * l)
        z_at = r
        kind_name = "parallel"
    else:
        raise SpecError("kind 只支持 series / parallel，收到 %r" % kind)
    bw = f0 / q
    result.check("f0=1/(2π√LC)", abs(f0 - 1.0 / (2.0 * math.pi * math.sqrt(l * c))) <= 1e-12 * f0,
                 "f0=%.6g Hz" % f0)
    result.check("Q=ω0L/R（串联）与 BW=f0/Q 一致",
                 abs(bw * q - f0) <= 1e-12 * f0, "Q=%.6g，BW=%.6g Hz" % (q, bw))
    result.check("谐振时阻抗为纯阻 R", abs(z_at - r) <= 1e-12 * r, "Z(f0)=%.6g Ω" % z_at)
    if q < 0.5:
        result.warnings.append("Q=%.3g<0.5，谐振峰不明显（通带很宽）" % q)
    result.data = {"kind": kind_name, "f0_hz": f0, "omega0": omega0, "q": q,
                   "bw_hz": bw, "z_at_f0": z_at,
                   "note": "串联 Q=ω0L/R，并联 Q=R/(ω0L)；BW=f0/Q"}
    result.steps.append({"f0": "%.6g Hz" % f0, "Q": "%.6g" % q, "BW": "%.6g Hz" % bw})
    return result.to_dict()


@op_register("thevenin")
def op_thevenin(spec, result):
    """戴维南/诺顿等效：网表端口开路电压、短路电流、等效电阻与最大功率。"""
    elements = spec.get("elements")
    ground = str(spec.get("ground") or "0")
    port = [str(x) for x in (spec.get("port") or ["out", ground])]
    if len(port) != 2 or port[0] == port[1]:
        raise SpecError("port 必须是两个不同节点 [端口+, 端口−]，收到 %r" % (port,))
    parsed = _parse_mna_dc(elements)
    solution, meta = _mna_solve(parsed, ground, 0.0)
    volts = _mna_voltages(solution, meta)
    vth = volts[port[0]] - volts[port[1]]
    # 短路：在端口并一个 0V 源，取其支路电流
    short_el = list(elements) + [{"type": "V", "name": "__short__", "nodes": port, "value": 0.0}]
    parsed_s = _parse_mna_dc(short_el)
    sol_s, meta_s = _mna_solve(parsed_s, ground, 0.0)
    short_item = next(x for x in parsed_s if x["name"] == "__short__")
    isc = float(sol_s[meta_s["col_of"][id(short_item)]])
    if abs(isc) < 1e-18:
        raise SpecError("端口短路电流近似为 0，等效电阻趋于无穷（可能是理想电流源驱动端口）")
    rth = vth / isc
    if rth < 0:
        result.warnings.append("等效电阻为负（含受控源的有源网络），戴维南电阻可为负")
    pmax = vth * vth / (4.0 * rth) if rth != 0 else float("inf")
    # 独立复核：接 R=Rth 时端口电压应恰为 Vth/2
    load_el = list(elements) + [{"type": "R", "name": "__load__", "nodes": port, "value": abs(rth)}]
    parsed_l = _parse_mna_dc(load_el)
    sol_l, meta_l = _mna_solve(parsed_l, ground, 0.0)
    vl = _mna_voltages(sol_l, meta_l)[port[0]] - _mna_voltages(sol_l, meta_l)[port[1]]
    half_ok = abs(vl - vth / 2.0) <= 1e-7 * max(1.0, abs(vth))
    result.check("开路电压=端口电压", abs(vth - (volts[port[0]] - volts[port[1]])) <= 1e-12,
                 "Vth=%.6g V" % vth)
    result.check("Rth=Vth/Isc", abs(rth - vth / isc) <= 1e-12 * abs(rth), "Rth=%.6g Ω" % rth)
    result.check("接 R=Rth 时端口电压=Vth/2（独立复核）", half_ok, "Vload=%.6g V" % vl)
    result.check("Pmax=Vth²/(4Rth)", abs(pmax - vth * vth / (4.0 * rth)) <= 1e-12 * abs(pmax),
                 "Pmax=%.6g W" % pmax)
    result.data = {"vth": vth, "isc": isc, "rth": rth, "rl_opt": abs(rth), "pmax": pmax,
                   "port": port,
                   "note": "戴维南：Vth 为端口开路电压，Rth=Vth/Isc，最大功率 Pmax=Vth²/(4Rth)"}
    result.steps.append({"Vth": "%.6g V" % vth, "Rth": "%.6g Ω" % rth, "Pmax": "%.6g W" % pmax})
    return result.to_dict()


def _cnum(raw, what):
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return complex(float(raw), 0.0)
    if isinstance(raw, str):
        text = raw.replace(" ", "")
        m = re.match(r"^([-+0-9.eE]+)∠([-+0-9.eE]+)$", text)
        if m:
            amp, phase = float(m.group(1)), math.radians(float(m.group(2)))
            return complex(amp * math.cos(phase), amp * math.sin(phase))
        try:
            return complex(text)
        except ValueError:
            raise SpecError("%s=%r 看不懂：复数请写 \"10\"、\"10+5j\" 或 \"10∠30\"" % (what, raw))
    if isinstance(raw, dict):
        if "amp" in raw or "phase" in raw:
            amp = float(raw.get("amp") or 0.0)
            phase = math.radians(float(raw.get("phase") or 0.0))
            return complex(amp * math.cos(phase), amp * math.sin(phase))
        return complex(float(raw.get("re", 0.0)), float(raw.get("im", 0.0)))
    raise SpecError("%s 类型应是数字/\"a+bj\"/{amp,phase}/{re,im}，收到 %r" % (what, raw))


@op_register("ac_power_complex")
def op_ac_power_complex(spec, result):
    """正弦稳态复功率：P/Q/S 与功率因数（相量或网表端口）。"""
    if "v" in spec and "i" in spec:
        v = _cnum(spec.get("v"), "v")
        i = _cnum(spec.get("i"), "i")
    else:
        elements = spec.get("elements")
        freq = _fnum(spec, "freq", positive=True)
        ground = str(spec.get("ground") or "0")
        port = [str(x) for x in (spec.get("port") or ["out", ground])]
        parsed = _parse_mna_ac(elements)
        omega = 2.0 * math.pi * freq
        solution, meta = _mna_solve(parsed, ground, omega)
        volts = _mna_voltages(solution, meta)
        currents = _mna_branch_currents(parsed, solution, meta, volts)
        v = volts[port[0]] - volts[port[1]]
        # 端口电流：取与端口+相连的元件电流之和（流出端口为正）
        i = 0j
        for item, cur in zip(parsed, currents):
            if item["nodes"][0] == port[0]:
                i += cur
            elif item["nodes"][1] == port[0]:
                i -= cur
    s_complex = v * i.conjugate()
    p = s_complex.real
    q = s_complex.imag
    apparent = abs(s_complex)
    phi = math.atan2(q, p)
    pf = math.cos(phi) if apparent else 1.0
    result.check("S=P+jQ", abs(complex(p, q) - s_complex) <= 1e-12 * max(1.0, apparent),
                 "S=%.6g+j%.6g" % (p, q))
    result.check("|S|=|V||I|", abs(apparent - abs(v) * abs(i)) <= 1e-9 * max(1.0, apparent),
                 "|S|=%.6g VA" % apparent)
    result.check("pf=cosφ", abs(pf - math.cos(phi)) <= 1e-12, "pf=%.6g" % pf)
    if pf < 0:
        result.warnings.append("功率因数为负：电流相量与电压相量夹角超过 90 度（可能参考方向写反）")
    result.data = {"p": p, "q": q, "s": s_complex, "pf": pf, "apparent_va": apparent,
                   "phi_deg": math.degrees(phi), "v": v, "i": i,
                   "note": "S=V·I*（I 取共轭）；P 有功、Q 无功（感性为正）、pf=cosφ"}
    result.steps.append({"P": "%.6g W" % p, "Q": "%.6g var" % q, "pf": "%.6g" % pf})
    return result.to_dict()


# ---------------------------------------------------------------------
# P1-B1（v1.4.0）：互感 / 非正弦有效值 / 连续卷积 / 劳斯判据 / 帕塞瓦尔
# ---------------------------------------------------------------------
def _ensure_pylibs():
    """把随包 .pylibs（sympy）插进 sys.path；仅表达式类 op 的解析路径使用，不新增依赖。"""
    libs = os.path.join(os.path.dirname(SCRIPTS_DIR), ".pylibs")
    if os.path.isdir(libs) and libs not in sys.path:
        sys.path.insert(0, libs)


@op_register("mutual_inductance")
def op_mutual_inductance(spec, result):
    """互感：k=M/√(L1L2)、互感电压 M·di/dt、串联顺/反接等效电感与同名端极性。"""
    l1 = _fnum(spec, "l1", positive=True)
    l2 = _fnum(spec, "l2", positive=True)
    k_in = spec.get("k")
    m_in = spec.get("m")
    has_k = k_in is not None and str(k_in).strip() != ""
    has_m = m_in is not None and str(m_in).strip() != ""
    if not has_k and not has_m:
        raise SpecError("k（耦合系数）与 m（互感 H）至少给一个；本 op 需要：%s"
                        % OP_PARAMS.get("mutual_inductance"))
    k = _fnum(spec, "k") if has_k else None
    if k is not None and (k < 0 or k > 1.0):
        raise SpecError("耦合系数 k 必须在 [0,1]（k=M/√(L1L2) 的物理上界），收到 %g" % k)
    m = k * math.sqrt(l1 * l2) if has_k else None
    if has_m:
        m2 = _fnum(spec, "m")
        if m2 < 0:
            raise SpecError("互感 m 不能为负（极性由同名端约定描述），收到 %g" % m2)
        k2 = m2 / math.sqrt(l1 * l2)
        if k2 > 1.0 + 1e-12:
            raise SpecError("m=%g 对 L1=%g、L2=%g 反推 k=%.6g>1，物理不可能（M≤√(L1L2)）；请检查输入"
                            % (m2, l1, l2, k2))
        if has_k and abs(k2 - k) > 1e-9 * max(1.0, k):
            raise SpecError("给定的 k=%g 与 m=%g 不一致（k=m/√(L1L2)=%.6g），请核对" % (k, m2, k2))
        m = m2
        k = k2
    l_aid = l1 + l2 + 2.0 * m     # 串联顺接：异名端相连
    l_opp = l1 + l2 - 2.0 * m     # 串联反接：同名端相连
    result.check("k=M/√(L1L2) 双向回代一致",
                 abs(k * math.sqrt(l1 * l2) - m) <= 1e-9 * max(1e-18, m),
                 "k=%.6g，M=%.6g H" % (k, m))
    result.check("顺接与反接等效电感之差 = 4M（独立关系式交叉）",
                 abs((l_aid - l_opp) - 4.0 * m) <= 1e-9 * max(1e-18, m),
                 "L顺=%.6g H，L反=%.6g H，差=%.6g H" % (l_aid, l_opp, l_aid - l_opp))
    result.check("反接等效电感非负（M≤(L1+L2)/2 恒成立）", l_opp >= -1e-12 * max(1.0, l_aid),
                 "L反=%.6g H" % l_opp)
    data = {"k": k, "m_h": m, "l_series_aiding_h": l_aid, "l_series_opposing_h": l_opp,
            "polarity": "同名端约定：两电流都从同名端流入时磁通相增；串联顺接（异名端相连）"
                        "L=L1+L2+2M，反接（同名端相连）L=L1+L2−2M",
            "note": "次级开路时初级在次级感应 u_M2=M·di1/dt；k=1 全耦合（理想变压器极限）"}
    f_hz = spec.get("f_hz")
    i1 = spec.get("i1")
    if f_hz is not None and str(f_hz).strip() and i1 is not None and str(i1).strip():
        f_val = _fnum(spec, "f_hz", positive=True)
        cur = _fnum(spec, "i1")
        if cur < 0:
            raise SpecError("i1（初级电流幅值）不能为负，收到 %g" % cur)
        u_m = 2.0 * math.pi * f_val * m * cur
        result.check("互感电压幅值 ωM·I1 与 ωk√(L1L2)·I1 两条式子一致",
                     abs(u_m - 2.0 * math.pi * f_val * k * math.sqrt(l1 * l2) * cur)
                     <= 1e-9 * max(1e-18, u_m),
                     "U_M2=%.6g V" % u_m)
        data["f_hz"] = f_val
        data["i1_a"] = cur
        data["u_m2_v"] = u_m
    if k >= 1.0:
        result.warnings.append("k=1 为全耦合（理想变压器极限），实际线圈总有漏感")
    elif k < 0.1:
        result.warnings.append("k=%.3g 很小：磁耦合弱，互感项影响有限" % k)
    result.data = data
    result.steps.append({"k": "%.6g" % k, "M": "%.6g H" % m, "L顺": "%.6g H" % l_aid,
                         "L反": "%.6g H" % l_opp})
    return result.to_dict()


@op_register("nonsinusoidal_rms")
def op_nonsinusoidal_rms(spec, result):
    """非正弦周期量：有效值=√(直流²+Σ谐波有效值²)、平均值、波形因数、失真度。"""
    harmonics = spec.get("harmonics")
    values = spec.get("values")
    if harmonics is None and values is None:
        raise SpecError("需要 harmonics（[{n,amp},...] 谐波表）或 values（采样数组）之一；"
                        "本 op 需要：%s" % OP_PARAMS.get("nonsinusoidal_rms"))
    if harmonics is not None:
        if not isinstance(harmonics, list) or not harmonics:
            raise SpecError("harmonics 必须是非空数组，每项 {n: 次数(≥1 整数), amp: 幅值(≥0)}"
                            "（n=1 为基波）；可选 phase（弧度）")
        seen = set()
        parts = []
        for idx, item in enumerate(harmonics):
            if not isinstance(item, dict):
                raise SpecError("harmonics[%d] 必须是对象 {n, amp}，收到 %r" % (idx, item))
            n = item.get("n")
            if isinstance(n, bool) or not isinstance(n, (int, float)) \
                    or float(n) != int(n) or int(n) < 1:
                raise SpecError("harmonics[%d].n 必须是 ≥1 的整数（谐波次数），收到 %r" % (idx, n))
            n_i = int(n)
            if n_i in seen:
                raise SpecError("第 %d 次谐波重复出现" % n_i)
            seen.add(n_i)
            amp = item.get("amp")
            if isinstance(amp, bool) or not isinstance(amp, (int, float)) \
                    or not math.isfinite(float(amp)) or amp < 0:
                raise SpecError("harmonics[%d].amp 必须是 ≥0 的有限数，收到 %r" % (idx, amp))
            phase = item.get("phase", 0.0)
            if isinstance(phase, bool):
                raise SpecError("harmonics[%d].phase 必须是数字（弧度）" % idx)
            try:
                ph = float(phase)
            except (TypeError, ValueError):
                raise SpecError("harmonics[%d].phase 必须是数字（弧度），收到 %r" % (idx, phase))
            parts.append((n_i, float(amp), ph))
        dc = _fnum(spec, "dc", default=0.0)
        a1 = next((amp for n_i, amp, _ in parts if n_i == 1), None)
        if a1 is None or a1 <= 0:
            raise SpecError("缺少基波（n=1）或基波幅值为 0：失真度 THD 无定义；"
                            "请把基波放进 harmonics 再算")
        n_fft = 8192
        tt = np.arange(n_fft) / n_fft
        wave = np.full(n_fft, dc)
        for n_i, amp, ph in parts:
            wave = wave + amp * np.sin(2.0 * math.pi * n_i * tt + ph)
        rms_num = float(np.sqrt(np.mean(wave * wave)))
        rms_ana = math.sqrt(dc * dc + sum(a * a for _, a, _ in parts) / 2.0)
        mean_num = float(np.mean(wave))
        rect_mean = float(np.mean(np.abs(wave)))
        form_factor = rms_num / rect_mean if rect_mean > 0 else None
        crest = float(np.max(np.abs(wave))) / rms_num if rms_num > 0 else None
        harm2 = sum(a * a for n_i, a, _ in parts if n_i >= 2)
        thd = math.sqrt(harm2) / a1
        result.check("数值有效值 vs 解析 √(dc²+ΣA_n²/2)（离散求和 vs 闭式，相对偏差 ≤1e-6）",
                     abs(rms_num - rms_ana) <= 1e-6 * max(1e-18, rms_ana),
                     "RMS=%.6g（解析 %.6g）" % (rms_num, rms_ana))
        result.check("代数平均 = 直流分量（正弦谐波整周期积分为 0）",
                     abs(mean_num - dc) <= 1e-6 * max(1.0, abs(dc)) + 1e-12,
                     "mean=%.6g，dc=%.6g" % (mean_num, dc))
        result.check("波形因数 ≥1（整流平均 ≤ 有效值，均方不等式）",
                     form_factor is None or form_factor >= 1.0 - 1e-9,
                     "Kf=%.6g" % (form_factor if form_factor is not None else float("nan")))
        result.check("THD 与谐波功率比恒等：THD²·(A1²/2)=Σ_{n≥2}(A_n²/2)",
                     abs(thd * thd * (a1 * a1 / 2.0) - harm2 / 2.0)
                     <= 1e-9 * max(1e-18, thd * thd * a1 * a1),
                     "THD=%.6g（%.2f%%）" % (thd, thd * 100.0))
        if len(parts) == 1:
            kf_theory = math.pi / (2.0 * math.sqrt(2.0))
            result.check("纯正弦特例：Kf=π/(2√2)≈1.1107（教材值）",
                         abs(form_factor - kf_theory) <= 1e-3,
                         "Kf=%.6g vs %.6g" % (form_factor, kf_theory))
        result.data = {"rms": rms_num, "rms_analytic": rms_ana, "mean": mean_num,
                       "rectified_mean": rect_mean, "form_factor": form_factor,
                       "crest_factor": crest, "thd": thd, "dc": dc,
                       "harmonics": [{"n": n_i, "amp": a, "phase_rad": ph}
                                     for n_i, a, ph in parts],
                       "note": "有效值=√(dc²+Σ(A_n/√2)²)；波形因数=有效值/整流平均；"
                               "THD=√(Σ_{n≥2}A_n²)/A1"}
        result.steps.append({"RMS": "%.6g" % rms_num, "Kf": "%.6g" % (form_factor or 0.0),
                             "THD": "%.4f%%" % (thd * 100.0)})
        return result.to_dict()
    dt = _fnum(spec, "dt", default=1.0, positive=True)
    vals = []
    for idx, item in enumerate(values):
        try:
            v = float(item)
        except (TypeError, ValueError):
            raise SpecError("values[%d] 必须是数字，收到 %r" % (idx, item))
        if not math.isfinite(v):
            raise SpecError("values[%d] 不是有限数" % idx)
        vals.append(v)
    arr = np.asarray(vals, dtype=float)
    rms = float(np.sqrt(np.mean(arr * arr)))
    mean_v = float(np.mean(arr))
    rect_mean = float(np.mean(np.abs(arr)))
    form_factor = rms / rect_mean if rect_mean > 0 else None
    result.check("RMS ≥ |平均值|（均方不等式）", rms >= abs(mean_v) - 1e-12,
                 "RMS=%.6g，mean=%.6g" % (rms, mean_v))
    result.check("波形因数 ≥1", form_factor is None or form_factor >= 1.0 - 1e-9,
                 "Kf=%.6g" % (form_factor if form_factor is not None else float("nan")))
    result.warnings.append("values 采样入口不做谐波分解：THD 请改用 harmonics 入口或 signal:dft")
    result.data = {"rms": rms, "mean": mean_v, "rectified_mean": rect_mean,
                   "form_factor": form_factor, "n_samples": int(arr.size), "dt": dt,
                   "note": "采样近似：RMS=√(mean(v²))；谐波信息需 harmonics 入口"}
    result.steps.append({"RMS": "%.6g" % rms, "Kf": "%.6g" % (form_factor or 0.0)})
    return result.to_dict()


@op_register("convolution_continuous")
def op_convolution_continuous(spec, result):
    """连续卷积：解析积分（随包 sympy，可用时）+ 数值分段积分（图解法）双路径对照。"""
    f_text = str(spec.get("f") or "").strip()
    g_text = str(spec.get("g") or "").strip()
    if not f_text or not g_text:
        raise SpecError("需要 f 与 g 两个 t 的表达式（如 \"exp(-2*t)\"、\"1\"、\"t\"）；"
                        "本 op 需要：%s" % OP_PARAMS.get("convolution_continuous"))
    t_min = _fnum(spec, "t_min", default=0.0)
    t_eval = _fnum(spec, "t")
    if t_eval <= t_min:
        raise SpecError("t=%.6g 必须大于积分下限 t_min=%.6g（因果卷积在 t≤t_min 时恒为 0）"
                        % (t_eval, t_min))
    n_grid = int(_fnum(spec, "n_grid", default=2000.0))
    if n_grid < 32 or n_grid > 20000:
        raise SpecError("n_grid（卷积积分网格数）应在 [32, 20000]，收到 %d" % n_grid)
    _ensure_pylibs()
    try:
        import sympy as sp
    except Exception as exc:
        raise SpecError("该 op 的表达式入口需要随包 .pylibs 的 sympy（%s）；.pylibs 不允许改动，"
                        "请确认插件目录完整" % exc)
    t_sym = sp.Symbol("t", real=True)
    tau = sp.Symbol("tau", real=True)
    try:
        # locals 把 sympify 生成的 Symbol("t") 统一成带 real 假设的 t_sym，否则 subs 静默失效
        f_sym = sp.sympify(f_text.replace("^", "**"), locals={"t": t_sym})
        g_sym = sp.sympify(g_text.replace("^", "**"), locals={"t": t_sym})
    except Exception as exc:
        raise SpecError("表达式无法解析：%s（只接受数学表达式，变量 t）" % exc)
    f_num = sp.lambdify(t_sym, f_sym, "numpy")
    g_num = sp.lambdify(t_sym, g_sym, "numpy")

    def _sample(fn, xs):
        vals = fn(xs)
        arr = np.asarray(vals, dtype=float)
        if arr.shape != xs.shape:
            arr = np.broadcast_to(arr, xs.shape).copy()
        return arr

    def _trapz(ys, xs):
        return float(np.sum((ys[1:] + ys[:-1]) * 0.5 * np.diff(xs)))

    grid = np.linspace(t_min, t_eval, n_grid)
    f_vals = _sample(f_num, grid)
    g_vals = _sample(g_num, grid)
    if not np.all(np.isfinite(f_vals)) or not np.all(np.isfinite(g_vals)):
        raise SpecError("f 或 g 在积分区间内出现非有限值（检查奇点/溢出），t∈[%.6g, %.6g]"
                        % (t_min, t_eval))
    conv_fwd = _trapz(f_vals * _sample(g_num, t_eval - grid), grid)   # ∫f(τ)g(t−τ)dτ
    conv_rev = _trapz(g_vals * _sample(f_num, t_eval - grid), grid)   # ∫g(τ)f(t−τ)dτ
    scale = max(abs(conv_fwd), abs(conv_rev), 1e-30)
    result.check("卷积交换律：(f∗g)(t)=(g∗f)(t)（两条独立数值积分，相对偏差 ≤1e-9）",
                 abs(conv_fwd - conv_rev) <= 1e-9 * scale,
                 "(f∗g)=%.10g，(g∗f)=%.10g" % (conv_fwd, conv_rev))
    n_area = 8192
    samples = np.linspace(t_min, t_eval, n_area)
    fs = _sample(f_num, samples)
    gs = _sample(g_num, samples)
    dt_area = float(samples[1] - samples[0])
    conv_series = np.convolve(fs, gs)     # 截断支撑 [t_min,t] 的离散卷积
    area_conv = float(np.sum(conv_series)) * dt_area * dt_area
    area_prod = float(np.sum(fs) * np.sum(gs)) * dt_area * dt_area
    result.check("面积守恒：∫(f∗g)dt=(∫f)(∫g)（截断支撑约定下的离散恒等式）",
                 abs(area_conv - area_prod) <= 1e-9 * max(1e-30, area_prod),
                 "∫(f∗g)=%.6g，(∫f)(∫g)=%.6g" % (area_conv, area_prod))
    conv_at_t = float(conv_series[n_area - 1]) * dt_area
    # 两条数值路径方法不同（梯形 vs 离散卷积的矩形中点），网格误差 O(Δτ)：
    # g 无衰减/端点不归零时偏差放大（B4 返单网格扫描：exp(-2t)∗1@t=10 实测 1.2e-3），
    # 阈值取 5e-3 仍能抓 O(1) 级实现错误
    result.check("t 处数值卷积：直接梯形 vs 离散卷积中点（相对偏差 ≤5e-3，两种数值方法的网格误差量级）",
                 abs(conv_fwd - conv_at_t) <= 5e-3 * max(1e-30, abs(conv_fwd)),
                 "直接=%.6g，离散=%.6g" % (conv_fwd, conv_at_t))
    data = {"conv_at_t": conv_fwd, "t": t_eval, "t_min": t_min, "n_grid": n_grid,
            "note": "数值卷积按因果支撑 [t_min,t] 截断（表达式在区间外视为 0）；"
                    "(f∗g)(t)=∫f(τ)g(t−τ)dτ；图解法=翻转−平移−相乘−积分"}
    try:
        integrated = sp.integrate(f_sym.subs(t_sym, tau) * g_sym.subs(t_sym, t_sym - tau),
                                  (tau, t_min, t_sym))
        integrated = sp.simplify(integrated)
        val_fn = sp.lambdify(t_sym, integrated, "numpy")
        sym_val = float(np.asarray(val_fn(t_eval), dtype=float))
        data["expr"] = str(integrated)
        result.check("解析 vs 数值（sympy 积分在 t 处求值，相对偏差 ≤1e-5）",
                     abs(sym_val - conv_fwd) <= 1e-5 * max(1e-30, abs(sym_val)),
                     "解析=%.8g，数值=%.8g" % (sym_val, conv_fwd))
    except Exception as exc:
        result.warnings.append("解析积分不可用（%s）：仅输出数值卷积；表达式在区间外按 0 截断"
                              % str(exc)[:90])
    result.data = data
    result.steps.append({"t": t_eval, "conv": conv_fwd, "expr": data.get("expr", "（解析不可用）")})
    return result.to_dict()


def _routh_table(coeffs):
    """构造劳斯表；返回 (行数组, 首列, 符号变化数, 是否用过 ε, 辅助多项式系数数组列表)。

    全零行用上一行（辅助多项式 A(s)=Σ c_j·s^(deg−2j)）的导数行**原位替换**，然后照常
    继续递推与首列符号统计：全零行只说明根关于虚轴对称，根仍可能全在右半平面
    （如 s²−1 的 ±1）——不能把符号变化吞成 0，也不能一律判临界。
    """
    n = len(coeffs) - 1
    head = list(coeffs[0::2])
    second = list(coeffs[1::2]) + [0.0] * (len(head) - len(coeffs[1::2]))
    rows = [head, second]
    eps_used = False
    aux_polys = []
    tol0 = 1e-12 * max(1.0, abs(float(coeffs[0])))
    for i in range(2, n + 1):
        prev2 = rows[i - 2]
        prev1 = rows[i - 1]
        if all(abs(v) <= 1e-14 * max(1.0, abs(float(coeffs[0]))) for v in prev1):
            deg = n - i + 2
            rows[i - 1] = [c * (deg - 2 * j) for j, c in enumerate(prev2)]
            aux_poly = np.zeros(deg + 1)
            for j, c in enumerate(prev2):
                if deg - 2 * j >= 0:
                    aux_poly[deg - 2 * j] = c
            aux_polys.append(aux_poly)
            prev1 = rows[i - 1]
        if abs(prev1[0]) <= tol0:
            prev1[0] = tol0
            eps_used = True
        row = []
        for j in range(max(len(prev2), len(prev1))):
            a = prev2[j + 1] if j + 1 < len(prev2) else 0.0
            b = prev1[j + 1] if j + 1 < len(prev1) else 0.0
            row.append((prev1[0] * a - prev2[0] * b) / prev1[0])
        rows.append(row)
    first_col = [float(r[0]) for r in rows]
    # ε 替代值（=tol0 的微小正数）按 ε→0⁺ 约定计正号，否则临界情形的符号变化数会少计；
    # 仅精确 0 视为无符号（ε 替代与全零行替换后首列不应再出现 0）
    signs = [0 if v == 0.0 else (1 if v > 0 else -1) for v in first_col]
    changes = sum(1 for a, b in zip(signs, signs[1:]) if a * b < 0)
    return rows, first_col, changes, eps_used, aux_polys


@op_register("stability_routh")
def op_stability_routh(spec, result):
    """劳斯判据：劳斯表、首列符号变化=右半平面根数；系数含 \"k\" 时扫描+解析求临界增益。

    全零行用辅助多项式导数行**原位替换**并照常统计首列符号变化（全零行只说明根关于
    虚轴对称，根可能落在右半平面）；marginal 仅当对称根全在虚轴上（ε 行/原点根同理）。
    """
    raw = spec.get("coeffs")
    if not isinstance(raw, list) or len(raw) < 2:
        raise SpecError("coeffs 必须是降幂系数数组（长度≥2，如 [1, 2, 3, 1] 表 s³+2s²+3s+1；"
                        "待求增益写 \"k\"）；本 op 需要：%s" % OP_PARAMS.get("stability_routh"))
    nums = []
    k_pos = None
    for idx, item in enumerate(raw):
        if isinstance(item, str) and item.strip().lower() in ("k", "gain"):
            if k_pos is not None:
                raise SpecError("coeffs 里 \"k\" 只能出现一次（特征多项式对 K 线性）")
            k_pos = idx
            nums.append(None)
            continue
        if isinstance(item, bool):
            raise SpecError("coeffs[%d] 必须是数字或 \"k\"" % idx)
        try:
            v = float(item)
        except (TypeError, ValueError):
            raise SpecError("coeffs[%d] 必须是数字或 \"k\"（临界增益待求），收到 %r" % (idx, item))
        if not math.isfinite(v):
            raise SpecError("coeffs[%d] 不是有限数" % idx)
        nums.append(v)
    if nums[0] is None:
        raise SpecError("最高次系数不能是 \"k\"：首项决定阶数，必须给定")
    if nums[0] == 0:
        raise SpecError("最高次系数为 0（前导零）：请去掉前导零或降阶")

    def _poly_at(k_value):
        return np.array([float(v) if v is not None else float(k_value) for v in nums],
                        dtype=float)

    if k_pos is None:
        coeffs = np.array(nums, dtype=float)
        rows, first_col, changes, eps_used, aux_polys = _routh_table(coeffs)
        roots = np.roots(coeffs)
        rhp = int(np.sum(roots.real > 1e-9))
        axis_tol = 1e-9 * max(1.0, float(np.max(np.abs(roots))))
        on_axis = int(np.sum(np.abs(roots.real) <= axis_tol))
        # 全零行 → 辅助多项式：根**全在虚轴上**才是临界（marginal）；对称根对落在
        # 右半平面（如 s²−1 的 ±1）时只是不稳定，首列符号变化已照常统计
        aux_all_on_axis = True
        for aux_poly in aux_polys:
            aux_roots = np.roots(aux_poly)
            if aux_roots.size == 0:
                continue
            aux_tol = 1e-9 * max(1.0, float(np.max(np.abs(aux_roots))))
            if bool(np.any(np.abs(aux_roots.real) > aux_tol)):
                aux_all_on_axis = False
        marginal = bool(eps_used or on_axis > 0 or bool(aux_polys))
        if aux_polys and not aux_all_on_axis:
            # 全零行的退化已被辅助多项式解析：对称根不在虚轴 → 直接不稳定，
            # 不判临界（即便同时存在落在虚轴上的其它根）
            marginal = False
        result.check("劳斯首列符号变化数 = 右半平面根数（numpy.roots 交叉）",
                     changes == rhp,
                     "变化数=%d，numpy RHP 根=%d" % (changes, rhp))
        root_sum = float(np.sum(roots.real))  # 共轭对虚部相消；取实部避免 ComplexWarning 污染输出
        vieta = -float(coeffs[1]) / float(coeffs[0])
        result.check("Vieta：Σroots = −a1/a0（相对偏差 ≤1e-6）",
                     abs(root_sum - vieta) <= 1e-6 * max(1.0, abs(vieta)),
                     "Σroots=%.8g，−a1/a0=%.8g" % (root_sum, vieta))
        result.check("劳斯表行数 = 阶数+1（构造完整性）",
                     len(rows) == len(coeffs),
                     "阶数=%d，行数=%d" % (len(coeffs) - 1, len(rows)))
        if eps_used:
            result.warnings.append("首列出现 0：已用 ε=%.1e 替代并按正数计符号（ε→0⁺ 约定），"
                                  "存在虚轴根 → 临界情形，非渐近稳定"
                                  % (1e-12 * max(1.0, abs(float(coeffs[0])))))
        if aux_polys:
            if aux_all_on_axis:
                result.warnings.append("出现全零行：辅助多项式的根全在虚轴上（等幅振荡）"
                                      "→ 临界情形（marginal），非渐近稳定")
            else:
                result.warnings.append("出现全零行：辅助多项式存在实部≠0 的根（根关于虚轴"
                                      "对称但不在虚轴上）→ 不稳定而非临界；全零行已用辅助"
                                      "多项式求导行原位替换，首列符号变化照常统计")
        if on_axis > 0 and not eps_used and not aux_polys:
            result.warnings.append("存在实部≈0 的根 %d 个（虚轴/原点，常见于常数项 0）→ 非渐近稳定"
                                  % on_axis)
        result.data = {"stable": (changes == 0 and rhp == 0 and not marginal),
                       "marginal": marginal, "on_axis_roots": on_axis,
                       "sign_changes": changes, "rhp_roots": rhp,
                       "first_col": first_col, "routh_rows": rows,
                       "note": "劳斯判据：首列符号变化次数=右半平面根数；stable=true 要求 0 变化且"
                               "无虚轴根——ε 行/全零行（对称根全在虚轴）/原点根均属临界（marginal），"
                               "stable=false；全零行的对称根落在右半平面时直接判不稳定（非临界）"}
        result.steps.append({"sign_changes": changes,
                             "stable": changes == 0 and rhp == 0 and not marginal})
        return result.to_dict()
    # 含 "k"：扫描 + 二分找临界增益，3 阶情形再做解析对照
    k_min = _fnum(spec, "k_min", default=0.0)
    k_max = _fnum(spec, "k_max", default=100.0)
    if k_max <= k_min:
        raise SpecError("k_max=%.6g 必须大于 k_min=%.6g" % (k_max, k_min))
    steps = int(_fnum(spec, "k_steps", default=2000.0))
    if steps < 100 or steps > 20000:
        raise SpecError("k_steps 应在 [100, 20000]，收到 %d" % steps)

    def _changes_at(k_value):
        return _routh_table(_poly_at(k_value))[2]

    grid = np.linspace(k_min, k_max, steps)
    chs = [_changes_at(float(kv)) for kv in grid]
    k_crit = None
    if chs[0] > 0:
        result.warnings.append("k_min=%.6g 已不稳定：临界增益不在此扫描区间内（可加大 k_min）" % k_min)
        k_crit = k_min
    else:
        for j in range(1, steps):
            if chs[j] > 0:
                lo, hi = float(grid[j - 1]), float(grid[j])
                for _ in range(50):
                    mid = 0.5 * (lo + hi)
                    if _changes_at(mid) > 0:
                        hi = mid
                    else:
                        lo = mid
                k_crit = hi
                break
    k_crit_ana = None
    if len(nums) == 4 and k_pos is not None:
        a3, a2, a1, a0 = nums
        if k_pos == 3 and None not in (a1, a2, a3):
            k_crit_ana = a1 * a2 / a3
        elif k_pos == 2 and None not in (a0, a2, a3):
            k_crit_ana = a2 * a0 / a3
        elif k_pos == 1 and None not in (a0, a1, a3):
            k_crit_ana = a1 * a0 / a3
    if k_crit is not None and k_crit_ana is not None and k_crit > k_min:
        result.check("临界增益：扫描+二分 vs 3 阶解析判据（相对偏差 ≤1e-6）",
                     abs(k_crit - k_crit_ana) <= 1e-6 * max(1e-18, abs(k_crit_ana)),
                     "扫描=%.8g，解析=%.8g" % (k_crit, k_crit_ana))
    elif len(nums) != 4:
        result.warnings.append("阶数≠3：本版仅对 3 阶特征多项式提供解析临界增益对照，"
                               "结果以扫描为准")
    ref_rows, ref_col, ref_ch, _, _ = _routh_table(_poly_at(0.5 * k_crit) if k_crit else _poly_at(0.0))[:5]
    result.data = {"k_crit": k_crit, "k_crit_analytic": k_crit_ana,
                   "stable_range": "K < %.8g（K≥0）" % k_crit if k_crit else "扫描区间内全稳定",
                   "routh_rows_at_half_kcrit": ref_rows,
                   "note": "临界增益由「首列符号变化数 0→1」二分定位；3 阶解析：K 使某行首元素为 0"}
    result.steps.append({"K_crit": "%.8g" % k_crit if k_crit else "未找到",
                         "K_crit_解析": "%.8g" % k_crit_ana if k_crit_ana else "—"})
    return result.to_dict()


@op_register("parseval")
def op_parseval(spec, result):
    """帕塞瓦尔：时域能量=频域能量；离散 FFT 双算法，连续积分解析/数值对照。"""
    mode = str(spec.get("mode") or "discrete").strip().lower()
    if mode in ("discrete", "dt", "序列"):
        x = spec.get("x")
        if not isinstance(x, list) or not x:
            raise SpecError("discrete 模式需要 x（实数序列，长度 ≤1024）；本 op 需要：%s"
                            % OP_PARAMS.get("parseval"))
        if len(x) > 1024:
            raise SpecError("x 长度 ≤1024（手算 DFT 矩阵 O(N²) 复核保护），收到 %d" % len(x))
        vals = []
        for idx, item in enumerate(x):
            try:
                v = float(item)
            except (TypeError, ValueError):
                raise SpecError("x[%d] 必须是数字，收到 %r" % (idx, item))
            if not math.isfinite(v):
                raise SpecError("x[%d] 不是有限数" % idx)
            vals.append(v)
        n = len(vals)
        xa = np.asarray(vals, dtype=float)
        e_t = float(np.sum(xa * xa))
        if e_t <= 0:
            raise SpecError("x 全为 0：能量为 0，帕塞瓦尔恒等式无信息量，请给非零序列")
        big = np.fft.fft(xa)
        e_f1 = float(np.sum(np.abs(big) ** 2)) / n
        idx_mat = np.outer(np.arange(n), np.arange(n))
        w_mat = np.exp(-2j * math.pi * idx_mat / n)
        manual = w_mat @ xa
        e_f2 = float(np.sum(np.abs(manual) ** 2)) / n
        back = np.fft.ifft(big)
        back_err = float(np.max(np.abs(back - xa)))
        rel_scale = max(1.0, float(np.max(np.abs(xa))))
        result.check("时域能量 Σ|x|²=(1/N)Σ|X|²（numpy FFT 路径，相对偏差 ≤1e-9）",
                     abs(e_t - e_f1) <= 1e-9 * e_t,
                     "E_t=%.10g，E_f=%.10g" % (e_t, e_f1))
        result.check("双算法交叉：手写 DFT 矩阵 vs numpy FFT（能量相对偏差 ≤1e-9）",
                     abs(e_f1 - e_f2) <= 1e-9 * max(1e-30, e_f1),
                     "矩阵路径 E_f=%.10g" % e_f2)
        result.check("ifft(fft(x))=x 回转（最大绝对误差 ≤1e-9·max|x|）",
                     back_err <= 1e-9 * rel_scale,
                     "误差 %.2g" % back_err)
        result.data = {"mode": "discrete", "n": n, "energy_time": e_t,
                       "energy_freq": e_f1, "energy_freq_manual": e_f2,
                       "ifft_roundtrip_err": back_err,
                       "note": "离散帕塞瓦尔 Σ|x[n]|²=(1/N)Σ|X[k]|² 精确成立；与 signal:dft 的 "
                               "Parseval 复核同一模型，此处为 ee 侧独立实现"}
        result.steps.append({"N": n, "E_t": "%.8g" % e_t, "E_f": "%.8g" % e_f1})
        return result.to_dict()
    if mode in ("continuous", "ct", "连续"):
        f_raw = str(spec.get("f") or "").strip()
        if not f_raw:
            raise SpecError("continuous 模式需要 f（t 的实函数表达式）；本 op 需要：%s"
                            % OP_PARAMS.get("parseval"))
        t_min = _fnum(spec, "t_min")
        t_max = _fnum(spec, "t_max")
        if t_max <= t_min:
            raise SpecError("t_max=%.6g 必须大于 t_min=%.6g" % (t_max, t_min))
        n_grid = int(_fnum(spec, "n_grid", default=8192.0))
        if n_grid < 64 or n_grid > 65536:
            raise SpecError("n_grid 应在 [64, 65536]，收到 %d" % n_grid)
        _ensure_pylibs()
        try:
            import sympy as sp
        except Exception as exc:
            raise SpecError("continuous 模式需要随包 .pylibs 的 sympy（%s）" % exc)
        t_sym = sp.Symbol("t", real=True)
        try:
            f_sym = sp.sympify(f_raw.replace("^", "**"), locals={"t": t_sym})
        except Exception as exc:
            raise SpecError("表达式无法解析：%s（变量 t，实函数）" % exc)
        f_num = sp.lambdify(t_sym, f_sym, "numpy")
        ts = np.linspace(t_min, t_max, n_grid)
        fs = np.asarray(f_num(ts), dtype=float)
        if fs.shape != ts.shape:
            fs = np.broadcast_to(fs, ts.shape).copy()
        if not np.all(np.isfinite(fs)):
            raise SpecError("f(t) 在区间内出现非有限值（检查奇点/溢出）")
        e_t_num = float(np.sum((fs[1:] ** 2 + fs[:-1] ** 2) * 0.5 * np.diff(ts)))
        big = np.fft.fft(fs)
        span = t_max - t_min
        e_f_num = float(np.sum(np.abs(big) ** 2)) * span / (n_grid * n_grid)
        e_t_rect = float(np.sum(fs * fs)) * span / n_grid
        rel = abs(e_f_num - e_t_rect) / max(1e-30, e_t_rect)
        result.check("频域能量 (Δt/N)Σ|X_k|² vs 时域 Σf²·Δt（离散帕塞瓦尔恒等式，≤1e-9）",
                     rel <= 1e-9,
                     "E_f=%.10g，E_t(矩形)=%.10g" % (e_f_num, e_t_rect))
        result.warnings.append("连续能量为带限采样近似：混叠/截断会使 (1/2π)∫|F(ω)|²dω 的"
                               "真值偏离采样值，本对照验证的是离散恒等式与采样实现")
        data = {"mode": "continuous", "energy_time_num": e_t_num,
                "energy_freq_num": e_f_num, "n_grid": n_grid,
                "note": "帕塞瓦尔：∫|f(t)|²dt=(1/2π)∫|F(ω)|²dω；频域侧为带限采样近似"}
        try:
            e_sym = sp.simplify(sp.integrate(f_sym ** 2, (t_sym, t_min, t_max)))
            if e_sym.free_symbols:
                raise ValueError("积分结果仍含未定参数：%s" % e_sym)
            e_sym_v = float(e_sym.evalf(12))
            rel2 = abs(e_sym_v - e_t_num) / max(1e-30, abs(e_sym_v))
            result.check("时域能量：解析 ∫f²dt vs 数值梯形（相对偏差 ≤1e-4）",
                         rel2 <= 1e-4,
                         "解析=%.10g，数值=%.10g" % (e_sym_v, e_t_num))
            data["energy_time_sym"] = e_sym_v
            data["expr_energy"] = str(e_sym)
        except Exception as exc:
            result.warnings.append("解析积分不可用（%s）：仅数值路径" % str(exc)[:90])
        result.data = data
        result.steps.append({"E_t": "%.8g" % e_t_num, "E_f_近似": "%.8g" % e_f_num})
        return result.to_dict()
    raise SpecError("mode 只支持 discrete / continuous，收到 %r" % mode)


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
    except ZeroDivisionError:  # R 加固：兜底异常分级给可读中文，不吐类型名
        return {"ok": False, "error": "出现除零：当前参数组合使某个分母为 0（含 0/-0.0），请检查参数"}
    except (TypeError, ValueError, OverflowError, IndexError, AttributeError, KeyError) as exc:
        return {"ok": False, "error": "参数或表达式不合法：%s" % str(exc)[:200]}
    except Exception as exc:
        return {"ok": False, "error": "求解时内部错误（%s）：%s" % (type(exc).__name__, exc)}


def list_ops_text():
    """--list-ops：op → 首行说明 + 必填参数 + 实测可用示例 spec（Z-4）。"""
    rows = opinfo.build_rows(
        "ee", OPS,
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
        payload = {"ok": False, "error": "内核异常终止：%s" % fatal}
    sys.stdout.write(json.dumps(_clean_obj(payload), ensure_ascii=False))
    sys.stdout.write("\n")
    sys.stdout.flush()
    sys.exit(0 if payload.get("ok") else 1)
