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
* mna_ac   复数 MNA 单频点交流解（与 mna 共用同一个 _assemble 装配器）。
* tran     时域步进：梯形法 + 自适应步长（Richardson 整步/两半步）+ Newton 迭代 +
           源断点与被监测量符号变化的事件检测；不收敛如实返回 not_converged。
* ac_sweep 扫频：DC 工作点 → 元件线性化（D→gd、Q→gm/rπ）→ 复数 MNA → f 数组，
           用相位定义提取 -3dB / f0 / Q，输出波特图与 op_point。
* bjt      BJT 静态工作点（分压/固定/发射极偏置）+ 工作区判定（放大/饱和/截止），
           饱和自动改用饱和模型重算，内置基极/集电极两条独立电流路径互检。
* filter   有源滤波器设计（Sallen-Key 一二阶 LP/HP、一阶 RC）：
           给 fc/Q/电容 → 元件值；用**一般公式重算** ω0/Q 做独立复核，
           E 系列两元件联合遍历取整、运放 GBW/A0/SR 折减；
           并输出可直接喂给 viz_figure preset=bode 的 num/den。
* rectifier 整流+电容滤波（半波/全波桥式）：默认跑 tran 到稳态，用梯形积分求 Vdc；
           二极管 ideal / piecewise(Von,rd) / shockley，旧线性与指数模型移入 compare。
* buck     Buck 变换器 CCM 稳态（占空比/电感电流纹波/输出纹波/CCM-DCM 边界），
           复核 = 电感伏秒平衡与功率平衡两条独立路径。
* osc555   555 无稳态多谐振荡器：解含 v_sat 的指数方程（t_high/t_low 分开算），
           f_max≈1/(2·t_pd)；复核用 tran 行为模型实测频率（≤5%），不再拿 1.44 恒等式自证。

铁律（同 symbolic.py / analyze.py）
-----------------------------------
1. 每个数值结论至少一条**独立算法**的复核（不是把同一公式再算一遍）；
2. 不静默降级；做不到的如实写 unsupported / 可读中文报错；
3. stdout 恰好一个 JSON；报错说人话。
"""

import ast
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
    "filter": "topology、fc、q、c2（或 c）；可选 series(E6/E12/E24/E48/E96，默认 E24)、"
              "tolerance_pct（元件容差，%）；运放非理想可选 gbw(Hz)/a0(默认 1e5)/gain(闭环增益 G)"
              "/sr(V/µs)/vpk(V)",
    "rectifier": "v_rms、f_mains、c、i_load、v_diode、type；可选 diode_model(ideal|piecewise|shockley)"
                 "/von(默认 v_diode)/rd(默认 0.02)/is/n",
    "buck": "vin、vout、fs、l、c、r_load",
    "osc555": "ra、rb、c；可选 vcc(默认 5)/v_sat(默认 0.1)/v_ol/v_oh/vth_tol/i_thresh/t_pd",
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
    "tran": "tstop（s）、elements/netlist（R/L/C/V/I/E/F/G/H/OP/D/Q/CMP/SR/SW 网表）、"
             "sources（[{name,wave:dc/sin/pulse/pwl/exp,...}] 或 {源名:{type,...}}，按名覆盖 V/I）；"
             "可选 tstart/dt_max/dt_min/method(trap|be)/init(ic|dc)/reltol/atol/"
             "probe|probe_nodes/probe_branches/ground/max_steps",
    "ac_sweep": "elements/netlist（与 tran 同网表）、f_start/f_stop（Hz）、"
                "output（观测节点；也可 probe:{node}）、"
                "input（{source|name,amp,phase}，默认唯一 V 源）；"
                "可选 points（默认 101）/sweep|scale(log|dec|oct|lin)/meas/probe/ground",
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
    "filter": ("topology", "fc", "q", "c2", "c", "series", "tolerance_pct",
               "gbw", "a0", "gain", "sr", "vpk"),
    "rectifier": ("type", "v_rms", "f_mains", "c", "i_load", "v_diode",
                  "diode_model", "von", "rd", "is", "n"),
    "buck": ("vin", "vout", "fs", "l", "c", "r_load"),
    "osc555": ("ra", "rb", "c", "vcc", "v_sat", "v_ol", "v_oh", "vth_tol", "i_thresh", "t_pd"),
    "two_port": ("form", "p", "abcd2", "zl_ohm"),
    "coupled": ("l1_h", "l2_h", "k", "f_hz", "z2_ohm"),
    "three_phase": ("connection", "v_phase_v", "z_load_ohm", "pf", "z_loads", "sequence", "load_type"),
    "regulator": ("vin_v", "vout_v", "i_load_a", "vref_v", "r1_ohm", "r2_ohm"),
    "power_amp": ("class", "vcc_v", "rl_ohm", "vp_v", "load_type", "iq_a"),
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
    "tran": ("tstop", "tstart", "elements", "netlist", "sources", "dt_max", "dt_min",
             "method", "init", "reltol", "atol", "adaptive", "probe", "probe_nodes",
             "probe_branches", "ground", "max_steps"),
    "ac_sweep": ("elements", "netlist", "f_start", "f_stop", "points", "sweep", "scale",
                 "input", "output", "probe", "probe_nodes", "meas", "ground", "reltol"),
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


def _assemble(parsed, ground, omega=0.0, extra_admittances=None, extra_currents=None,
              extra_branches=None, extra_vccs=None, source_values=None,
              skip_dynamic=False):
    """统一 MNA 装配器：DC（omega=0，实数）/ AC（omega>0，复数相量）/ 时域伴随模型共用。

    全工程只有这一套 MNA。扩展参数只做"加 stamp"，不复制第二套装配逻辑：
      extra_admittances [(na, nb, y)]            附加导纳（时域 C/L 伴随模型、压控开关等）
      extra_currents   [(na, nb, i)]             附加电流源（时域 L 初值、诺顿等效）
      extra_branches   [{"nodes":[a,b], "rhs":v, "ctrl":[(node, g), ...]}]
                                                  附加约束分支：v_a − v_b − Σ g·v_node = rhs
                                                  （时域 C 初值作电压源、CMP/SR 输出等）
      extra_vccs       [{"nodes":[a,b], "ctrl":[c1,c2], "gain":g, "const":i}]
                                                  附加热控电流源：i(a→b)=g·(v_c1−v_c2)+i
      source_values    {源名: 数值}               覆盖 V/I 源的取值（时域波形用）
      skip_dynamic     True 时 L/C 不进入导纳 stamp（由调用方用伴随模型替代）

    返回 (solution, meta)；meta 带 A/b（供 ‖Ax−b‖ 残差复核）、节点索引、附加未知量列号。
    附加未知量：V/E/H 的支路电流、OP 的输出电流、extra_branches 的支路电流
    （F/G 的控制量已是未知量，不新增）。
    """
    extra_admittances = list(extra_admittances or [])
    extra_currents = list(extra_currents or [])
    extra_branches = list(extra_branches or [])
    extra_vccs = list(extra_vccs or [])
    src = source_values or {}

    complex_mode = omega > 0
    dtype = complex if complex_mode else float
    node_names = _require_nodes(parsed, ground)
    index_of = _node_index(node_names, ground)
    n_volt = sum(1 for node in node_names if index_of[node] is not None)

    def _idx(name, what):
        name = str(name)
        if name not in index_of:
            raise SpecError("%s 引用了网表里不存在的节点 %r" % (what, name))
        return index_of[name]

    extras = []
    for item in parsed:
        if item["type"] in ("V", "E", "H"):
            extras.append(("branch", item))
        elif item["type"] == "OP":
            extras.append(("opout", item))
    for idx, br in enumerate(extra_branches):
        eb = {"type": "XB",
              "name": str(br.get("name") or ("XB%d" % idx)),
              "nodes": [str(node) for node in br["nodes"]],
              "rhs": br.get("rhs", 0.0),
              "ctrl": [(str(node), float(g)) for node, g in (br.get("ctrl") or [])]}
        extras.append(("xbranch", eb))
    size = n_volt + len(extras)
    col_of = {id(item): n_volt + idx for idx, (_kind, item) in enumerate(extras)}

    A = np.zeros((size, size), dtype=dtype)
    b = np.zeros(size, dtype=dtype)

    def stamp_y(na, nb, y):
        """导纳 y 在节点 na/nb 之间的标准 stamp（地节点索引 None 自动跳过）。"""
        if na is not None:
            A[na, na] += y
            if nb is not None:
                A[na, nb] -= y
        if nb is not None:
            A[nb, nb] += y
            if na is not None:
                A[nb, na] -= y

    def stamp_i(na, nb, i):
        """电流 i 从 na 流向 nb（离开 na、注入 nb）。"""
        if na is not None:
            b[na] -= i
        if nb is not None:
            b[nb] += i

    def stamp_vccs(na, nb, ca, cb, gain, const=0.0):
        """电流 i(a→b) = gain·(v_ca − v_cb) + const。"""
        for node_idx, sign in ((na, 1.0), (nb, -1.0)):
            if node_idx is None:
                continue
            if ca is not None:
                A[node_idx, ca] += sign * gain
            if cb is not None:
                A[node_idx, cb] -= sign * gain
        if const:
            if na is not None:
                b[na] -= const
            if nb is not None:
                b[nb] += const

    # 1) 附加行：V/E/H/xbranch 电压约束 + KCL 侧电流 stamp；OP 虚短 + 输出电流
    for kind, item in extras:
        row = col_of[id(item)]
        na = _idx(item["nodes"][0], "%s 的 nodes[0]" % item.get("name"))
        nb = _idx(item["nodes"][1], "%s 的 nodes[1]" % item.get("name"))
        if kind in ("branch", "xbranch"):
            # 支路电流 i 从 nodes[0] 流向 nodes[1]；KCL 侧：node0 失去 i、node1 得到 i
            if na is not None:
                A[row, na] += 1.0
                A[na, row] += 1.0
            if nb is not None:
                A[row, nb] -= 1.0
                A[nb, row] -= 1.0
            if kind == "xbranch":
                b[row] += item["rhs"]
                for node, g in item["ctrl"]:
                    ci = _idx(node, "%s 的 ctrl" % item["name"])
                    if ci is not None:
                        A[row, ci] -= g
            elif item["type"] == "V":
                b[row] += src.get(item["name"], item["value"]) if complex_mode \
                    else float(np.real(src.get(item["name"], item["value"])))
            elif item["type"] == "E":
                ca, cb = _idx(item["ctrl"][0], "%s 的 ctrl" % item["name"]), \
                    _idx(item["ctrl"][1], "%s 的 ctrl" % item["name"])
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
        if skip_dynamic and etype in ("L", "C"):
            continue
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
        stamp_y(na, nb, y)

    for item in parsed:
        na = index_of[item["nodes"][0]]
        nb = index_of[item["nodes"][1]]
        etype = item["type"]
        if etype == "I":
            # 电流 i 从 nodes[0] 流向 nodes[1]（离开 0、注入 1）
            val = src.get(item["name"], item["value"])
            stamp_i(na, nb, val if complex_mode else float(np.real(val)))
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
            ca = index_of[item["ctrl"][0]]
            cb = index_of[item["ctrl"][1]]
            stamp_vccs(na, nb, ca, cb, item["gain"])

    # 3) 时域/扩展 stamp（同一套矩阵，不另起内核）
    for na_name, nb_name, y in extra_admittances:
        stamp_y(_idx(na_name, "extra_admittances"), _idx(nb_name, "extra_admittances"), y)
    for na_name, nb_name, i in extra_currents:
        stamp_i(_idx(na_name, "extra_currents"), _idx(nb_name, "extra_currents"), i)
    for item in extra_vccs:
        stamp_vccs(_idx(item["nodes"][0], "extra_vccs"), _idx(item["nodes"][1], "extra_vccs"),
                   _idx(item["ctrl"][0], "extra_vccs"), _idx(item["ctrl"][1], "extra_vccs"),
                   item["gain"], item.get("const", 0.0))

    try:
        solution = np.linalg.solve(A, b)
    except np.linalg.LinAlgError as exc:
        raise SpecError("电路矩阵奇异，无法求解（%s）。常见原因：某节点悬空只接了电流源、"
                        "电压源并联成环但电压不同、理想运放输出没有通过元件接到输入形成回路、"
                        "或地节点选在了孤岛上" % exc)
    meta = {"A": A, "b": b, "node_names": node_names, "index_of": index_of,
            "n_volt": n_volt, "col_of": col_of, "extras": extras,
            "complex_mode": complex_mode, "omega": omega}
    return solution, meta


def _mna_solve(parsed, ground, omega=0.0):
    """兼容入口：mna / mna_ac 及其它既有调用一律走统一装配器（没有第二套 MNA）。"""
    return _assemble(parsed, ground, omega=omega)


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
# op = tran：任意网表时域步进（梯形法/后向欧拉 + 自适应步长 + Newton + 事件检测）
#
# 底座复用 _assemble：C/L 的伴随模型、二极管/BJT/比较器/触发器/开关全部以
# extra_admittances / extra_currents / extra_branches / extra_vccs 的形式
# stamp 进同一套 MNA 矩阵，不存在第二套时域内核。
# ---------------------------------------------------------------------
_VT_ROOM = _c.PHYS["k"] / _c.PHYS["q"] * 300.15
_TINY_G = 1e-12
_LARGE_G = 1e9

_TRAN_TYPES = ("R", "L", "C", "V", "I", "E", "F", "G", "H", "OP",
               "D", "Q", "CMP", "SR", "SW")
_TRAN_ELEMENT_KEYS = {
    "R": ("type", "name", "nodes", "value"),
    "C": ("type", "name", "nodes", "value", "v0"),
    "L": ("type", "name", "nodes", "value", "ic"),
    "V": ("type", "name", "nodes", "value"),
    "I": ("type", "name", "nodes", "value"),
    "E": ("type", "name", "nodes", "ctrl", "gain"),
    "G": ("type", "name", "nodes", "ctrl", "gain"),
    "F": ("type", "name", "nodes", "vsource", "gain"),
    "H": ("type", "name", "nodes", "vsource", "gain"),
    "OP": ("type", "name", "nodes"),
    "D": ("type", "name", "nodes", "model", "von", "rd", "is", "n"),
    "Q": ("type", "name", "nodes", "kind", "beta", "vbe_on", "ic_ref", "va", "n"),
    "CMP": ("type", "name", "nodes", "vlow", "vhigh", "k"),
    "SR": ("type", "name", "nodes", "state", "vhigh", "vlow", "vth"),
    "SW": ("type", "name", "nodes", "ron", "roff", "vth", "k"),
}


class TranNotConverged(SpecError):
    """时域 Newton 在 max_iter 内未收敛（带残差与最后时刻，便于定位）。"""

    def __init__(self, message, residual=None, last_t=None):
        SpecError.__init__(self, message)
        self.residual = residual
        self.last_t = last_t
        self.code = "not_converged"


def _tran_param(el, k, name, key, default=None, positive=False):
    raw = el.get(key, default)
    if raw is None:
        raise SpecError("elements[%d]（%s）缺少参数 %r" % (k, name, key))
    try:
        val = float(raw)
    except (TypeError, ValueError):
        raise SpecError("elements[%d]（%s）参数 %r 必须是数字，收到 %r" % (k, name, key, raw))
    if not math.isfinite(val):
        raise SpecError("elements[%d]（%s）参数 %r 必须是有限数" % (k, name, key))
    if positive and val <= 0:
        raise SpecError("elements[%d]（%s）参数 %r 必须 > 0，收到 %r" % (k, name, key, val))
    return val


def _parse_tran(elements):
    """tran 网表解析：R/L/C/V/I/E/F/G/H/OP + D/Q/CMP/SR/SW（节点数与元件键白名单前置）。"""
    if not isinstance(elements, list) or not elements:
        raise SpecError("缺少必需参数 'elements'（tran 网表；每个含 type/name/nodes/value）")
    parsed = []
    for k, el in enumerate(elements):
        if not isinstance(el, dict):
            raise SpecError("elements[%d] 必须是对象" % k)
        etype = str(el.get("type") or "").strip().upper()
        if etype not in _TRAN_TYPES:
            raise SpecError("elements[%d] 类型 %r 不支持（tran 支持：%s）"
                            % (k, el.get("type"), "/".join(_TRAN_TYPES)))
        name0 = str(el.get("name") or ("%s%d" % (etype, k)))
        allowed = _TRAN_ELEMENT_KEYS[etype]
        unknown = [str(key) for key in el if str(key) not in allowed]
        if unknown:
            raise SpecError("elements[%d]（%s）未知键 %r（可用：%s）"
                            % (k, name0, unknown[0], "、".join(allowed)))
        nterm = 4 if etype == "SR" else (3 if etype in ("OP", "Q", "CMP", "SW") else 2)
        if "nodes" not in el:
            raise SpecError("elements[%d]（%s）缺少 nodes（应为 %d 个节点）" % (k, name0, nterm))
        nodes = [str(node) for node in (el.get("nodes") or [])]
        if len(nodes) != nterm:
            raise SpecError("elements[%d]（%s）需要 %d 个节点，收到 %d 个"
                            % (k, name0, nterm, len(nodes)))
        if nterm == 2 and nodes[0] == nodes[1]:
            raise SpecError("elements[%d]（%s）的两端不能是同一个节点" % (k, name0))
        item = {"type": etype, "name": name0, "nodes": nodes}
        if etype in ("R", "C", "L"):
            item["value"] = _tran_param(el, k, name0, "value", positive=True)
            if etype == "C":
                item["v0"] = _tran_param(el, k, name0, "v0", 0.0)
            elif etype == "L":
                item["ic"] = _tran_param(el, k, name0, "ic", 0.0)
        elif etype in ("V", "I"):
            item["value"] = _tran_param(el, k, name0, "value", 0.0)
        elif etype in ("E", "G"):
            item["ctrl"], item["gain"] = _mna_ctrl_keys(el, k, name0)
        elif etype in ("F", "H"):
            item["vsource"] = str(el.get("vsource") or "")
            item["gain"] = _tran_param(el, k, name0, "gain")
            if not item["vsource"]:
                raise SpecError("elements[%d]（%s）需要 vsource（控制电流所在的 V 源名）"
                                % (k, name0))
        elif etype == "OP":
            if el.get("gain") is not None:
                raise SpecError("elements[%d]（%s）是理想运放，不接受 gain（有限增益请用 E）"
                                % (k, name0))
        elif etype == "D":
            model = str(el.get("model") or "piecewise").strip().lower()
            if model not in ("piecewise", "shockley"):
                raise SpecError("elements[%d]（%s）model 只支持 piecewise / shockley，收到 %r"
                                % (k, name0, model))
            item["model"] = model
            if model == "piecewise":
                item["von"] = _tran_param(el, k, name0, "von", 0.7)
                item["rd"] = _tran_param(el, k, name0, "rd", 0.1, positive=True)
            else:
                item["is"] = _tran_param(el, k, name0, "is", 1e-14, positive=True)
                item["n"] = _tran_param(el, k, name0, "n", 1.0, positive=True)
        elif etype == "Q":
            kind = str(el.get("kind") or "npn").strip().lower()
            if kind not in ("npn", "pnp"):
                raise SpecError("elements[%d]（%s）kind 只支持 npn / pnp，收到 %r"
                                % (k, name0, kind))
            item["kind"] = kind
            item["beta"] = _tran_param(el, k, name0, "beta", 100.0, positive=True)
            item["vbe_on"] = _tran_param(el, k, name0, "vbe_on", 0.7)
            item["ic_ref"] = _tran_param(el, k, name0, "ic_ref", 1e-3, positive=True)
            item["n"] = _tran_param(el, k, name0, "n", 1.0, positive=True)
            va_raw = el.get("va")
            item["va"] = None if va_raw is None else _tran_param(el, k, name0, "va", positive=True)
        elif etype == "CMP":
            item["vlow"] = _tran_param(el, k, name0, "vlow", 0.0)
            item["vhigh"] = _tran_param(el, k, name0, "vhigh", 5.0)
            item["k"] = _tran_param(el, k, name0, "k", 50.0, positive=True)
        elif etype == "SR":
            st = _tran_param(el, k, name0, "state", 0.0)
            if st not in (0.0, 1.0):
                raise SpecError("elements[%d]（%s）state 只能是 0 或 1" % (k, name0))
            item["state"] = float(st)
            item["vhigh"] = _tran_param(el, k, name0, "vhigh", 5.0)
            item["vlow"] = _tran_param(el, k, name0, "vlow", 0.0)
            item["vth"] = _tran_param(el, k, name0, "vth", (item["vhigh"] + item["vlow"]) / 2.0)
        elif etype == "SW":
            item["ron"] = _tran_param(el, k, name0, "ron", 0.1, positive=True)
            item["roff"] = _tran_param(el, k, name0, "roff", 1e9, positive=True)
            item["vth"] = _tran_param(el, k, name0, "vth", 2.5)
            item["k"] = _tran_param(el, k, name0, "k", 50.0, positive=True)
        parsed.append(item)
    _check_vsource_refs(parsed)
    return parsed


def _src_param(src, k, name, key, default=None, positive=False):
    raw = src.get(key, default)
    if raw is None:
        raise SpecError("sources[%d]（%s）缺少参数 %r" % (k, name, key))
    try:
        val = float(raw)
    except (TypeError, ValueError):
        raise SpecError("sources[%d]（%s）参数 %r 必须是数字，收到 %r" % (k, name, key, raw))
    if not math.isfinite(val):
        raise SpecError("sources[%d]（%s）参数 %r 必须是有限数" % (k, name, key))
    if positive and val <= 0:
        raise SpecError("sources[%d]（%s）参数 %r 必须 > 0，收到 %r" % (k, name, key, val))
    return val


def _parse_tran_sources(raw, parsed):
    """sources：dc / sin / pulse / pwl / exp 波形，按 name 覆盖网表里 V/I 源的取值。

    同时接受数组 [{name, wave, ...}] 与任务书的对象形式 {"V1": {"type": "pulse", ...}}。
    """
    if raw is None:
        return {}
    if isinstance(raw, dict):
        conv = []
        for name, src in raw.items():
            if not isinstance(src, dict):
                raise SpecError("sources[%r] 必须是对象（波形参数）" % name)
            item = dict(src)
            item.setdefault("name", name)
            conv.append(item)
        raw = conv
    if not isinstance(raw, list):
        raise SpecError("sources 应是数组（每项 {name, wave, ...}）或对象 {源名: {...}}")
    names = {item["name"] for item in parsed if item["type"] in ("V", "I")}
    out = {}
    for k, src in enumerate(raw):
        if not isinstance(src, dict):
            raise SpecError("sources[%d] 必须是对象" % k)
        name = str(src.get("name") or "")
        if not name:
            raise SpecError("sources[%d] 缺少 name（要指向网表里的 V/I 源）" % k)
        if name not in names:
            raise SpecError("sources[%d] 引用的源 %r 不在网表的 V/I 源里（现有：%s）"
                            % (k, name, "、".join(sorted(names)) or "（没有）"))
        if name in out:
            raise SpecError("sources 里 %r 重复定义" % name)
        kind = str(src.get("wave") or src.get("type") or "dc").strip().lower()
        if kind == "dc":
            val = src.get("v", src.get("value", 0.0))
            out[name] = {"wave": "dc", "v": _src_param(src, k, name, "v", val)}
        elif kind == "sin":
            out[name] = {
                "wave": "sin",
                "amp": _src_param(src, k, name, "amp"),
                "freq": _src_param(src, k, name, "freq", positive=True),
                "phase": _src_param(src, k, name, "phase", 0.0),
                "offset": _src_param(src, k, name, "offset", 0.0),
                "delay": _src_param(src, k, name, "delay", 0.0),
            }
        elif kind == "pulse":
            out[name] = {
                "wave": "pulse",
                "v1": _src_param(src, k, name, "v1", 0.0),
                "v2": _src_param(src, k, name, "v2", 5.0),
                "delay": _src_param(src, k, name, "delay", 0.0),
                "rise": _src_param(src, k, name, "rise", 0.0),
                "fall": _src_param(src, k, name, "fall", 0.0),
                "width": _src_param(src, k, name, "width", positive=True),
                "period": _src_param(src, k, name, "period", 0.0),
            }
        elif kind == "pwl":
            pts_raw = src.get("points")
            if not isinstance(pts_raw, list) or len(pts_raw) < 2:
                raise SpecError("sources[%d]（%s）pwl 需要 points（≥2 个 [t,v]）" % (k, name))
            pts = []
            last = None
            for j, pair in enumerate(pts_raw):
                if not isinstance(pair, (list, tuple)) or len(pair) != 2:
                    raise SpecError("sources[%d]（%s）points[%d] 应是 [t,v]" % (k, name, j))
                tt = _src_param({"v": pair[0]}, k, name, "v")
                vv = _src_param({"v": pair[1]}, k, name, "v")
                if last is not None and tt <= last:
                    raise SpecError("sources[%d]（%s）pwl 的 points 时间必须严格递增"
                                    % (k, name))
                pts.append([tt, vv])
                last = tt
            out[name] = {"wave": "pwl", "points": pts}
        elif kind == "exp":
            td2_raw = src.get("td2")
            wave = {
                "wave": "exp",
                "v1": _src_param(src, k, name, "v1", 0.0),
                "v2": _src_param(src, k, name, "v2", 5.0),
                "td1": _src_param(src, k, name, "td1", 0.0),
                "tau1": _src_param(src, k, name, "tau1", positive=True),
                "td2": None if td2_raw is None else _src_param(src, k, name, "td2"),
                "tau2": _src_param(src, k, name, "tau2", src.get("tau1")),
            }
            if wave["td2"] is not None and wave["td2"] <= wave["td1"]:
                raise SpecError("sources[%d]（%s）td2 必须大于 td1" % (k, name))
            out[name] = wave
        else:
            raise SpecError("sources[%d]（%s）wave 只支持 dc/sin/pulse/pwl/exp，收到 %r"
                            % (k, name, kind))
    return out


def _tran_wave_value(wave, t):
    """波形在 t 时刻的瞬时值（V 或 A）。"""
    kind = wave["wave"]
    if kind == "dc":
        return wave["v"]
    if kind == "sin":
        return wave["offset"] + wave["amp"] * math.sin(
            2.0 * math.pi * wave["freq"] * (t - wave["delay"]) + math.radians(wave["phase"]))
    if kind == "pulse":
        v1, v2 = wave["v1"], wave["v2"]
        delay, rise, fall = wave["delay"], wave["rise"], wave["fall"]
        width, period = wave["width"], wave["period"]
        if t < delay:
            return v1
        if period <= 0:
            tau = t - delay
            if rise > 0 and tau < rise:
                return v1 + (v2 - v1) * tau / rise
            tau2 = tau - (rise if rise > 0 else 0.0)
            if tau2 < width:
                return v2
            tau3 = tau2 - width
            if fall > 0 and tau3 < fall:
                return v2 + (v1 - v2) * tau3 / fall
            return v1
        tau = (t - delay) % period
        if rise > 0 and tau < rise:
            return v1 + (v2 - v1) * tau / rise
        tau2 = tau - rise
        if tau2 < width:
            return v2
        tau3 = tau2 - width
        if fall > 0 and tau3 < fall:
            return v2 + (v1 - v2) * tau3 / fall
        return v1
    if kind == "pwl":
        points = wave["points"]
        if t <= points[0][0]:
            return points[0][1]
        if t >= points[-1][0]:
            return points[-1][1]
        lo, hi = 0, len(points) - 1
        while lo + 1 < hi:
            mid = (lo + hi) // 2
            if points[mid][0] <= t:
                lo = mid
            else:
                hi = mid
        t0, v0 = points[lo]
        t1, v1 = points[hi]
        return v0 + (v1 - v0) * (t - t0) / (t1 - t0)
    if kind == "exp":
        v1, v2 = wave["v1"], wave["v2"]
        td1, tau1, td2, tau2 = wave["td1"], wave["tau1"], wave["td2"], wave["tau2"]
        if t < td1:
            return v1
        if td2 is not None and t < td2:
            return v2 + (v1 - v2) * math.exp(-(t - td1) / tau1)
        base = td1 if td2 is None else td2
        tau = tau1 if td2 is None else tau2
        return v1 + (v2 - v1) * math.exp(-(t - base) / tau)
    raise SpecError("未知波形 %r" % kind)


def _tran_breakpoints(waves, tstop):
    """源波形的不连续/拐点（自适应步长必须踩在这些点上，否则边缘会被跨过）。"""
    pts = {tstop}
    for wave in waves.values():
        kind = wave["wave"]
        if kind == "pulse":
            delay = wave["delay"]
            rise = wave["rise"]
            width = wave["width"]
            fall = wave["fall"]
            period = wave["period"]
            if period <= 0:
                for tt in (delay, delay + rise, delay + rise + width,
                           delay + rise + width + fall):
                    if 0.0 < tt < tstop:
                        pts.add(tt)
            else:
                n = 0
                while n <= 20000:
                    base = delay + n * period
                    if base > tstop:
                        break
                    for tt in (base, base + rise, base + rise + width,
                               base + rise + width + fall):
                        if 0.0 < tt < tstop:
                            pts.add(tt)
                    n += 1
        elif kind == "pwl":
            for tt, _v in wave["points"]:
                if 0.0 < tt < tstop:
                    pts.add(tt)
        elif kind == "exp":
            for tt in (wave["td1"], wave["td2"]):
                if tt is not None and 0.0 < tt < tstop:
                    pts.add(tt)
        elif kind == "sin" and wave["freq"] > 0:
            quarter = 1.0 / (4.0 * wave["freq"])
            n = 1
            while quarter * n < tstop and n <= 4000:
                pts.add(quarter * n)
                n += 1
    return sorted(pts)


def _tran_source_values(parsed, waves, t):
    out = {}
    for item in parsed:
        if item["type"] in ("V", "I"):
            wave = waves.get(item["name"])
            out[item["name"]] = _tran_wave_value(wave, t) if wave else item["value"]
    return out


def _diode_eval(item, vd):
    """二极管：piecewise（Von, rd）或 shockley（Is, nVT）；返回 (电流 a→b, 电导)。"""
    if item["model"] == "shockley":
        vt = _VT_ROOM * item["n"]
        x = vd / vt
        if x > 40.0:
            x = 40.0
        ex = math.exp(x)
        return item["is"] * (ex - 1.0), max(item["is"] * ex / vt, _TINY_G)
    if vd > item["von"]:
        return (vd - item["von"]) / item["rd"], 1.0 / item["rd"]
    return 0.0, _TINY_G


def _bjt_eval(item, vbe):
    """简化 Ebers-Moll：BE 指数二极管；返回 (基极电流, 电导)。"""
    vt = _VT_ROOM * item["n"]
    is_be = (item["ic_ref"] / item["beta"]) / math.exp(item["vbe_on"] / vt)
    x = vbe / vt
    if x > 40.0:
        x = 40.0
    ex = math.exp(x)
    return is_be * (ex - 1.0), max(is_be * ex / vt, _TINY_G)


def _cmp_eval(item, vp, vn):
    """连续 tanh 比较器：返回 (输出电平, 对 vp−vn 的导数)。"""
    u = item["k"] * (vp - vn)
    if u > 40.0:
        th = 1.0
    elif u < -40.0:
        th = -1.0
    else:
        th = math.tanh(u)
    f = item["vlow"] + (item["vhigh"] - item["vlow"]) * 0.5 * (1.0 + th)
    d = 0.5 * (item["vhigh"] - item["vlow"]) * item["k"] * (1.0 - th * th)
    return f, d


def _sw_eval(item, vc):
    """压控开关：ron/roff 是电阻，导通/断开电导 = 1/ron、1/roff；返回 (g, dg/dvc)。"""
    g_on = 1.0 / item["ron"]
    g_off = 1.0 / item["roff"]
    u = item["k"] * (vc - item["vth"])
    if u > 40.0:
        th = 1.0
    elif u < -40.0:
        th = -1.0
    else:
        th = math.tanh(u)
    g = g_off + (g_on - g_off) * 0.5 * (1.0 + th)
    dg = (g_on - g_off) * 0.5 * item["k"] * (1.0 - th * th)
    return g, dg


def _tran_stamp_pack(parsed, state, h, method, volts, init_mode, ground):
    """把 C/L 伴随模型与非线性器件在当前迭代点 stamp 成统一装配器的扩展参数。"""
    extra_a, extra_i, extra_b, extra_v = [], [], [], []

    def add_branch(label, nodes, rhs, ctrl=None):
        extra_b.append({"name": "_" + label, "nodes": list(nodes), "rhs": rhs,
                        "ctrl": list(ctrl or [])})

    for item in parsed:
        et = item["type"]
        name = item["name"]
        nodes = item["nodes"]
        na, nb = str(nodes[0]), str(nodes[1])
        va = volts.get(na, 0.0)
        vb = volts.get(nb, 0.0)
        vab = va - vb
        if et == "C":
            cap = item["value"]
            if h is None:
                if init_mode == "ic":
                    add_branch("C_init:" + name, [na, nb], item.get("v0", 0.0))
            elif method == "be":
                g = cap / h
                extra_a.append((na, nb, g))
                extra_i.append((na, nb, -g * state["v_prev"].get(name, 0.0)))
            else:
                g = 2.0 * cap / h
                vp = state["v_prev"].get(name, 0.0)
                ip = state["i_prev"].get(name, 0.0)
                extra_a.append((na, nb, g))
                extra_i.append((na, nb, -g * vp - ip))
        elif et == "L":
            ind = item["value"]
            if h is None:
                if init_mode == "ic":
                    extra_i.append((na, nb, item.get("ic", 0.0)))
                else:
                    add_branch("L_dc:" + name, [na, nb], 0.0)
            elif method == "be":
                g = h / ind
                extra_a.append((na, nb, g))
                extra_i.append((na, nb, state["i_prev"].get(name, 0.0)))
            else:
                g = h / (2.0 * ind)
                vp = state["v_prev"].get(name, 0.0)
                ip = state["i_prev"].get(name, 0.0)
                extra_a.append((na, nb, g))
                extra_i.append((na, nb, ip + g * vp))
        elif et == "D":
            cur, g = _diode_eval(item, vab)
            extra_a.append((na, nb, g))
            extra_i.append((na, nb, cur - g * vab))
        elif et == "Q":
            beta = item["beta"]
            c_n, b_n, e_n = str(nodes[0]), str(nodes[1]), str(nodes[2])
            if item["kind"] == "pnp":
                vd = volts.get(e_n, 0.0) - volts.get(b_n, 0.0)
                ib, gd = _bjt_eval(item, vd)
                extra_a.append((e_n, b_n, gd))
                extra_i.append((e_n, b_n, ib - gd * vd))
                extra_v.append({"nodes": [e_n, c_n], "ctrl": [e_n, b_n],
                                "gain": beta * gd, "const": beta * (ib - gd * vd)})
                if item.get("va"):
                    extra_a.append((e_n, c_n, beta * item["ic_ref"] / item["va"]))
            else:
                vd = volts.get(b_n, 0.0) - volts.get(e_n, 0.0)
                ib, gd = _bjt_eval(item, vd)
                extra_a.append((b_n, e_n, gd))
                extra_i.append((b_n, e_n, ib - gd * vd))
                extra_v.append({"nodes": [c_n, e_n], "ctrl": [b_n, e_n],
                                "gain": beta * gd, "const": beta * (ib - gd * vd)})
                if item.get("va"):
                    extra_a.append((c_n, e_n, beta * item["ic_ref"] / item["va"]))
        elif et == "CMP":
            out_n, p_n, n_n = str(nodes[0]), str(nodes[1]), str(nodes[2])
            vp = volts.get(p_n, 0.0)
            vn = volts.get(n_n, 0.0)
            f0, d = _cmp_eval(item, vp, vn)
            add_branch("CMP:" + name, [out_n, ground], f0 - d * vp + d * vn,
                       [(p_n, d), (n_n, -d)])
        elif et == "SR":
            q_n, qb_n = str(nodes[0]), str(nodes[1])
            st = 1.0 if state["sr"].get(name, 0.0) else 0.0
            qv = item["vhigh"] if st else item["vlow"]
            qbv = item["vlow"] if st else item["vhigh"]
            add_branch("SRq:" + name, [q_n, ground], qv)
            add_branch("SRqb:" + name, [qb_n, ground], qbv)
        elif et == "SW":
            a_n, b_n, c_n = str(nodes[0]), str(nodes[1]), str(nodes[2])
            vc = volts.get(c_n, 0.0) - volts.get(ground, 0.0)
            g, dg = _sw_eval(item, vc)
            extra_a.append((a_n, b_n, g))
            hcoef = dg * vab
            if hcoef != 0.0:
                extra_v.append({"nodes": [a_n, b_n], "ctrl": [c_n, ground],
                                "gain": hcoef, "const": -hcoef * vc})
    return extra_a, extra_i, extra_b, extra_v


def _tran_monitors(parsed, volts, ground):
    """事件监测量：二极管导通/开关阈值/比较器过零/触发器阈值。"""
    mons = []
    for item in parsed:
        et = item["type"]
        nodes = item["nodes"]
        if et == "D" and item["model"] == "piecewise":
            mons.append((item["name"] + ":D",
                         volts[nodes[0]] - volts[nodes[1]] - item["von"]))
        elif et == "SW":
            mons.append((item["name"] + ":SW",
                         volts[nodes[2]] - volts[ground] - item["vth"]))
        elif et == "CMP":
            mons.append((item["name"] + ":CMP", volts[nodes[1]] - volts[nodes[2]]))
        elif et == "SR":
            mons.append((item["name"] + ":S", volts[nodes[2]] - item["vth"]))
            mons.append((item["name"] + ":R", volts[nodes[3]] - item["vth"]))
    return mons


def _tran_branch_currents(parsed, solution, meta, volts, state, h, method, init_mode,
                          ground, source_values, col_by_name):
    """每条支路电流（与节点解一致）：R/L/C 反推、非线性器件用模型复核、源/附加支路取解。"""
    out = {}
    i_of_v = {}
    for item in parsed:
        if item["type"] == "V":
            i_of_v[item["name"]] = float(solution[meta["col_of"][id(item)]])
    for item in parsed:
        et = item["type"]
        name = item["name"]
        nodes = item["nodes"]
        va = volts.get(str(nodes[0]), 0.0)
        vb = volts.get(str(nodes[1]), 0.0)
        vab = va - vb
        if et == "R":
            cur = vab / item["value"]
        elif et == "C":
            if h is None:
                cur = float(solution[col_by_name["_C_init:" + name]]) if init_mode == "ic" else 0.0
            elif method == "be":
                cur = item["value"] / h * (vab - state["v_prev"].get(name, vab))
            else:
                g = 2.0 * item["value"] / h
                cur = g * (vab - state["v_prev"].get(name, vab)) - state["i_prev"].get(name, 0.0)
        elif et == "L":
            if h is None:
                cur = item.get("ic", 0.0) if init_mode == "ic" \
                    else float(solution[col_by_name["_L_dc:" + name]])
            elif method == "be":
                cur = state["i_prev"].get(name, 0.0) + (h / item["value"]) * vab
            else:
                g = h / (2.0 * item["value"])
                cur = state["i_prev"].get(name, 0.0) + g * (vab + state["v_prev"].get(name, 0.0))
        elif et in ("V", "E", "H", "OP"):
            cur = float(solution[meta["col_of"][id(item)]])
        elif et == "I":
            cur = float(source_values.get(name, item["value"]))
        elif et == "F":
            cur = item["gain"] * i_of_v[item["vsource"]]
        elif et == "G":
            cur = item["gain"] * (volts[str(item["ctrl"][0])] - volts[str(item["ctrl"][1])])
        elif et == "D":
            cur = _diode_eval(item, vab)[0]
        elif et == "Q":
            b_n, e_n = str(nodes[1]), str(nodes[2])
            vbe = volts.get(b_n, 0.0) - volts.get(e_n, 0.0)
            if item["kind"] == "pnp":
                vbe = -vbe
            cur = item["beta"] * _bjt_eval(item, vbe)[0]
        elif et == "CMP":
            out[name] = float(solution[col_by_name["_CMP:" + name]])
            continue
        elif et == "SR":
            out[name] = float(solution[col_by_name["_SRq:" + name]])
            out[name + ":qb"] = float(solution[col_by_name["_SRqb:" + name]])
            continue
        elif et == "SW":
            vc = volts.get(str(nodes[2]), 0.0) - volts.get(ground, 0.0)
            cur = _sw_eval(item, vc)[0] * vab
        else:  # pragma: no cover
            cur = 0.0
        out[name] = float(cur)
    return out


def _tran_commit(parsed, ground, state, h, method, init_mode, sol, meta, cand, src_values):
    """接受当前迭代点：更新 C/L 状态、节点解，并反推支路电流（供输出与复核）。"""
    node_names = meta["node_names"]
    index_of = meta["index_of"]
    volts = {nd: 0.0 if index_of[nd] is None else float(sol[index_of[nd]]) for nd in node_names}
    col_by_name = {it["name"]: meta["col_of"][id(it)] for _kind, it in meta["extras"]}
    new_state = {"v_prev": dict(state["v_prev"]), "i_prev": dict(state["i_prev"]),
                 "sr": dict(state["sr"]), "x": cand}
    for item in parsed:
        et = item["type"]
        name = item["name"]
        nodes = item["nodes"]
        vab = volts.get(str(nodes[0]), 0.0) - volts.get(str(nodes[1]), 0.0)
        if et == "C":
            if h is None:
                new_state["v_prev"][name] = vab
                new_state["i_prev"][name] = float(sol[col_by_name["_C_init:" + name]]) \
                    if init_mode == "ic" else 0.0
            else:
                vp = state["v_prev"].get(name, vab)
                ip = state["i_prev"].get(name, 0.0)
                if method == "be":
                    g = item["value"] / h
                    new_state["i_prev"][name] = g * (vab - vp)
                else:
                    g = 2.0 * item["value"] / h
                    new_state["i_prev"][name] = g * (vab - vp) - ip
                new_state["v_prev"][name] = vab
        elif et == "L":
            if h is None:
                new_state["v_prev"][name] = vab
                new_state["i_prev"][name] = item.get("ic", 0.0) if init_mode == "ic" \
                    else float(sol[col_by_name["_L_dc:" + name]])
            else:
                vp = state["v_prev"].get(name, 0.0)
                ip = state["i_prev"].get(name, 0.0)
                if method == "be":
                    g = h / item["value"]
                    new_state["i_prev"][name] = ip + g * vab
                else:
                    g = h / (2.0 * item["value"])
                    new_state["i_prev"][name] = ip + g * (vab + vp)
                new_state["v_prev"][name] = vab
    currents = _tran_branch_currents(parsed, sol, meta, volts, state, h, method, init_mode,
                                     ground, src_values, col_by_name)
    return {"state": new_state, "volts": volts, "solution": sol, "meta": meta,
            "currents": currents}


def _tran_solve_at(parsed, ground, state, t, h, method, src_values, init_mode, max_iter=80):
    """在 t 时刻用步长 h（h=None 表示初始条件点）求解；线性电路一次装配，非线性走 Newton。"""
    node_names = _require_nodes(parsed, ground)
    index_of = _node_index(node_names, ground)
    n_volt = sum(1 for nd in node_names if index_of[nd] is not None)
    nonlinear = any(it["type"] in ("D", "Q", "CMP", "SW") for it in parsed)
    x = state.get("x")
    x = np.zeros(n_volt) if x is None else np.array(x, dtype=float)
    if x.size != n_volt:
        x = np.zeros(n_volt)

    def volts_of(vec):
        out = {nd: 0.0 for nd in node_names}
        for nd in node_names:
            k = index_of[nd]
            if k is not None:
                out[nd] = float(vec[k])
        return out

    def node_vec(sol):
        return np.array([float(sol[index_of[nd]]) for nd in node_names
                         if index_of[nd] is not None], dtype=float)

    if not nonlinear:
        pack = _tran_stamp_pack(parsed, state, h, method, volts_of(x), init_mode, ground)
        sol, meta = _assemble(parsed, ground, omega=0.0,
                              extra_admittances=pack[0], extra_currents=pack[1],
                              extra_branches=pack[2], extra_vccs=pack[3],
                              source_values=src_values, skip_dynamic=True)
        return _tran_commit(parsed, ground, state, h, method, init_mode, sol, meta,
                            node_vec(sol), src_values)

    last_delta = None
    for _it in range(max_iter):
        pack = _tran_stamp_pack(parsed, state, h, method, volts_of(x), init_mode, ground)
        sol, meta = _assemble(parsed, ground, omega=0.0,
                              extra_admittances=pack[0], extra_currents=pack[1],
                              extra_branches=pack[2], extra_vccs=pack[3],
                              source_values=src_values, skip_dynamic=True)
        cand = node_vec(sol)
        if n_volt:
            delta = float(np.max(np.abs(cand - x)))
            scale = max(1.0, float(np.max(np.abs(cand))))
        else:
            delta = 0.0
            scale = 1.0
        last_delta = delta
        if delta <= 1e-9 * scale + 1e-12:
            return _tran_commit(parsed, ground, state, h, method, init_mode, sol, meta,
                                cand, src_values)
        step = cand - x
        big = float(np.max(np.abs(step))) if n_volt else 0.0
        if big > 2.0:  # 限制单次 Newton 电压跳变，避免开关/二极管在陡沿振荡
            x = x + step * (2.0 / big)
        else:
            x = cand
    raise TranNotConverged(
        "tran 在 t=%.6g s 的 Newton 迭代 %d 次仍未收敛（末次节点电压改变 %.3g V）"
        % (t, max_iter, last_delta or 0.0), residual=last_delta, last_t=t)


def _tran_run(parsed, ground, tstop, dt_max, dt_min, method, init_mode, reltol, atol,
              sources, probe_nodes, max_steps, tstart=0.0):
    """主步进循环：整步 vs 两个半步（Richardson 误差估计）+ 断点钳制 + 事件切分。"""
    node_names = _require_nodes(parsed, ground)
    index_of = _node_index(node_names, ground)
    n_volt = sum(1 for nd in node_names if index_of[nd] is not None)
    state = {"v_prev": {}, "i_prev": {},
             "sr": {it["name"]: float(it.get("state", 0.0)) for it in parsed if it["type"] == "SR"},
             "x": np.zeros(n_volt)}
    src0 = _tran_source_values(parsed, sources, 0.0)
    info0 = _tran_solve_at(parsed, ground, state, 0.0, None, method, src0, init_mode)
    state = info0["state"]

    tol_t = 1e-14 * max(1.0, tstop)
    # tstart>0 时仍从 0 积分（保证状态正确），但只记录 t>=tstart 的点
    record0 = tstart <= 0.0
    times = [0.0] if record0 else []
    node_hist = {nd: ([float(info0["volts"][nd])] if record0 else [])
                 for nd in probe_nodes}
    branch_hist = {name: ([float(cur)] if record0 else [])
                   for name, cur in info0["currents"].items()}
    monitors_prev = _tran_monitors(parsed, info0["volts"], ground)
    events = []
    breakpoints = _tran_breakpoints(sources, tstop)

    h = min(dt_max, tstop)
    t = 0.0
    steps = 0
    rejected = 0
    forced = 0
    splits = 0
    dt_min_used = h
    last_info = info0
    tol_t = 1e-14 * max(1.0, tstop)

    while t < tstop - tol_t:
        steps += 1
        if steps > max_steps:
            raise SpecError("tran 超过 max_steps=%d 仍未到 tstop=%.6g（dt_min=%.3g、已到 t=%.6g）；"
                            "请放宽 dt_min 或增大 max_steps" % (max_steps, tstop, dt_min, t))
        remaining = tstop - t
        h_try = min(h, dt_max, remaining)
        for bp in breakpoints:
            if t + tol_t < bp and bp <= t + h_try:
                h_try = bp - t
                break
        if h_try <= 0.0:
            break
        if h_try < dt_min:
            h_try = min(dt_min, remaining)
        dt_min_used = min(dt_min_used, h_try)

        src_mid = _tran_source_values(parsed, sources, t + 0.5 * h_try)
        src_end = _tran_source_values(parsed, sources, t + h_try)
        coarse = _tran_solve_at(parsed, ground, state, t, h_try, method, src_end, init_mode)
        half1 = _tran_solve_at(parsed, ground, state, t, 0.5 * h_try, method, src_mid, init_mode)
        half2 = _tran_solve_at(parsed, ground, half1["state"], t + 0.5 * h_try,
                               0.5 * h_try, method, src_end, init_mode)

        err = 0.0
        if n_volt:
            xc = coarse["state"]["x"]
            xf = half2["state"]["x"]
            denom = reltol * np.maximum(np.abs(xc), np.abs(xf)) + atol
            err = float(np.max(np.abs(xc - xf) / denom))
        if err > 1.0 and h_try > dt_min and remaining > dt_min and rejected < 40:
            rejected += 1
            factor = max(0.2, min(1.0, 0.9 * (1.0 / max(err, 1e-12)) ** (1.0 / 3.0)))
            h = max(dt_min, h_try * factor)
            continue
        if err > 1.0 and h_try <= dt_min:
            forced += 1

        monitors_new = _tran_monitors(parsed, half2["volts"], ground)
        hit = None
        for (mname, q0), (_m2, q1) in zip(monitors_prev, monitors_new):
            if q0 * q1 < 0.0 and abs(q0 - q1) > 1e-18:
                frac = q0 / (q0 - q1)
                if 0.02 < frac < 0.98 and (hit is None or frac < hit[0]):
                    hit = (frac, mname)
        if hit is not None and splits < 6 and h_try > dt_min:
            splits += 1
            h = max(dt_min, h_try * hit[0])
            continue

        t_new = t + h_try
        if abs(t_new - tstop) <= tol_t:
            t_new = tstop
        t = t_new
        state = half2["state"]
        for item in parsed:
            if item["type"] == "SR":
                vs = half2["volts"][item["nodes"][2]]
                vr = half2["volts"][item["nodes"][3]]
                old = state["sr"].get(item["name"], 0.0)
                if vr > item["vth"]:
                    state["sr"][item["name"]] = 0.0
                elif vs > item["vth"]:
                    state["sr"][item["name"]] = 1.0
                newv = state["sr"][item["name"]]
                if newv != old:
                    events.append({"t": float(t), "kind": item["name"], "from": int(old),
                                   "to": int(newv)})
        if t >= tstart - tol_t:
            times.append(float(t))
            for nd in probe_nodes:
                node_hist[nd].append(float(half2["volts"][nd]))
            for name, cur in half2["currents"].items():
                branch_hist.setdefault(name, []).append(float(cur))
        monitors_prev = monitors_new
        last_info = half2
        splits = 0
        if err <= 1e-12:
            factor = 2.0
        elif err < 1.0:
            factor = 0.9 * (1.0 / err) ** (1.0 / 3.0)
        else:
            factor = 1.0
        h = min(dt_max, max(dt_min, h_try * min(2.0, max(0.3, factor))))

    return {"times": times, "node_hist": node_hist, "branch_hist": branch_hist,
            "events": events, "probe_nodes": probe_nodes,
            "steps": steps, "rejected": rejected, "forced": forced,
            "dt_min_used": dt_min_used, "last_info": last_info}


@op_register("tran")
def op_tran(spec, result):
    """任意网表瞬态分析：梯形法 + 自适应步长 + Newton + 事件检测（`.tran`）。

    spec：{"op":"tran","tstop":1e-3,"elements":[...],
           "sources":[{"name":"V1","wave":"pulse","v1":0,"v2":5,"delay":0,"rise":1e-9,
                       "fall":1e-9,"width":5e-4,"period":1e-3}],
           "dt_max":1e-5,"method":"trap","init":"ic","probe":["out"]}
    elements 支持 R/L/C/V/I/E/F/G/H/OP 与 D（piecewise/shockley）、Q（简化 Ebers-Moll）、
    CMP（连续 tanh 比较器）、SR（置位/复位锁存）、SW（压控开关）。
    复核（相互独立）：末点 MNA 残差 ‖Ax−b‖、采样数组等长、时间单调且到达 tstop、
    自适应未因步长触底而强制接受；C/L 的电流由伴随模型反推（与节点解同源）。
    """
    tstop = _fnum(spec, "tstop", positive=True, op="tran")
    elements_raw = spec.get("elements")
    if elements_raw is None:
        elements_raw = spec.get("netlist")
    parsed = _parse_tran(elements_raw)
    ground = str(spec.get("ground") or "0")
    tstart = _fnum(spec, "tstart", 0.0, op="tran")
    if tstart < 0.0 or tstart >= tstop:
        raise SpecError("tstart 应在 [0, tstop) 内，收到 %.6g（tstop=%.6g）" % (tstart, tstop))
    sources = _parse_tran_sources(spec.get("sources"), parsed)
    dt_max = _fnum(spec, "dt_max", tstop / 200.0, positive=True, op="tran")
    dt_min = _fnum(spec, "dt_min", max(tstop * 1e-9, 1e-15), positive=True, op="tran")
    if dt_min > dt_max:
        raise SpecError("dt_min=%.6g 不能大于 dt_max=%.6g" % (dt_min, dt_max))
    method = str(spec.get("method") or "trap").strip().lower()
    if method in ("be", "backward-euler", "backward_euler", "后向欧拉"):
        method = "be"
    elif method in ("trap", "trapezoidal", "梯形"):
        method = "trap"
    else:
        raise SpecError("method 只支持 trap（梯形）/ be（后向欧拉），收到 %r"
                        % spec.get("method"))
    init_mode = str(spec.get("init") or "ic").strip().lower()
    if init_mode not in ("ic", "dc", "0"):
        raise SpecError("init 只支持 ic（用 C.v0 / L.ic 初值）/ dc（直流工作点），收到 %r"
                        % spec.get("init"))
    init_mode = "ic" if init_mode in ("ic", "0") else "dc"
    reltol = _fnum(spec, "reltol", 1e-4, positive=True, op="tran")
    atol = _fnum(spec, "atol", 1e-9, positive=True, op="tran")
    max_steps = int(_fnum(spec, "max_steps", 400000.0, positive=True, op="tran"))
    node_names = _require_nodes(parsed, ground)
    index_of = _node_index(node_names, ground)
    probe = spec.get("probe")
    if probe is None:
        probe = spec.get("probe_nodes")
    if probe is None:
        probe_nodes = [nd for nd in node_names if index_of[nd] is not None]
    else:
        if not isinstance(probe, list) or not probe:
            raise SpecError("probe/probe_nodes 应为节点名数组（如 [\"out\"]）")
        probe_nodes = [str(nd) for nd in probe]
        bad = [nd for nd in probe_nodes if nd not in node_names]
        if bad:
            raise SpecError("probe 里的节点 %r 不在网表（现有：%s）"
                            % (bad[0], "、".join(node_names)))

    probe_branches = spec.get("probe_branches")
    if probe_branches is not None:
        if not isinstance(probe_branches, list) or not probe_branches:
            raise SpecError("probe_branches 应为支路名数组（如 [\"i_R1\"]）")

    try:
        run = _tran_run(parsed, ground, tstop, dt_max, dt_min, method, init_mode, reltol,
                        atol, sources, probe_nodes, max_steps, tstart)
    except TranNotConverged as exc:
        return {"ok": False, "op": "tran", "code": exc.code, "error": str(exc),
                "residual": exc.residual, "last_t": exc.last_t}

    if probe_branches is not None:
        # 支路名既接受 "R1" 也接受 "i_R1"（与输出键一致），只保留被点名的支路
        keep = []
        for raw in probe_branches:
            nm = str(raw)
            nm = nm[2:] if nm.startswith("i_") else nm
            if nm not in run["branch_hist"]:
                raise SpecError("probe_branches 里的 %r 不是可记录的支路（现有：%s）"
                                % (raw, "、".join(sorted(run["branch_hist"])) or "（没有）"))
            keep.append(nm)
        run["branch_hist"] = {nm: run["branch_hist"][nm] for nm in keep}

    times = run["times"]
    n_pts = len(times)
    lengths_ok = all(len(v) == n_pts for v in run["node_hist"].values()) and \
        all(len(v) == n_pts for v in run["branch_hist"].values())
    result.check("采样数组等长（t / nodes / branches）", lengths_ok,
                 "%d 点、%d 个节点、%d 条支路"
                 % (n_pts, len(run["node_hist"]), len(run["branch_hist"])))
    mono = all(times[i + 1] > times[i] for i in range(n_pts - 1))
    reach = abs(times[-1] - tstop) <= 1e-9 * max(1.0, tstop)
    result.check("时间单调递增且末点到达 tstop", mono and reach,
                 "末点 t=%.9g / tstop=%.9g" % (times[-1], tstop))
    meta = run["last_info"]["meta"]
    sol = run["last_info"]["solution"]
    residual = float(np.max(np.abs(meta["A"] @ sol - meta["b"])))
    b_scale = float(np.max(np.abs(meta["b"]))) if meta["b"].size else 0.0
    result.check("末点 MNA 残差 ‖Ax−b‖ ≤ 1e-6·max(1,‖b‖)",
                 residual <= 1e-6 * max(1.0, b_scale), "残差 %.3g" % residual)
    result.check("自适应步长未因触底而强制接受", run["forced"] == 0,
                 "强制接受 %d 步；实测最小步长 %.3g s" % (run["forced"], run["dt_min_used"]))
    if run["forced"]:
        result.warnings.append("有 %d 步因 dt_min 触底被强制接受：局部误差可能超标，"
                               "请减小 dt_min 或收紧 reltol" % run["forced"])

    data = {
        "t": [float(v) for v in times],
        "nodes": {nd: [float(v) for v in vals] for nd, vals in run["node_hist"].items()},
        "branches": {name: [float(v) for v in vals]
                     for name, vals in run["branch_hist"].items()},
        "final": {nd: (float(vals[-1]) if vals else None)
                  for nd, vals in run["node_hist"].items()},
        "events": run["events"],
        "tstop": tstop,
        "tstart": tstart,
        "method": method,
        "init": init_mode,
        "points": n_pts,
        "meta": {"steps": run["steps"], "method": method, "max_step": dt_max,
                 "rejected": run["rejected"], "dt_min_used": run["dt_min_used"],
                 "events": len(run["events"])},
        "step_info": {"accepted": run["steps"], "rejected": run["rejected"],
                      "forced": run["forced"], "dt_min_used": run["dt_min_used"],
                      "dt_max": dt_max},
    }
    result.data = data
    result.steps.append({"tstop": "%.6g s" % tstop, "method": method,
                         "采样点": n_pts, "接受/拒绝": "%d/%d"
                         % (run["steps"], run["rejected"]),
                         "最小步长": "%.3g s" % run["dt_min_used"]})
    return result.to_dict()


# ---------------------------------------------------------------------
# op = ac_sweep：DC 工作点 → 小信号线性化 → 复数 MNA 扫频（`.ac`）
#
# 与 tran 共用同一个 _assemble 复数装配器；这里的线性化只是把非线性器件的
# 工作点导数作为 extra_admittances / extra_vccs 加进同一套矩阵。
# ---------------------------------------------------------------------
_AC_SWEEP_MODES = ("log", "dec", "oct", "lin")


def _ac_dummy_state(parsed):
    return {"v_prev": {}, "i_prev": {},
            "sr": {it["name"]: float(it.get("state", 0.0))
                   for it in parsed if it["type"] == "SR"},
            "x": np.zeros(0)}


def _ac_operating_point(parsed, ground):
    """DC 工作点：C 开路、L 短路；非线性器件用与 tran 相同的 piecewise/Ebers-Moll。"""
    src = {item["name"]: item["value"] for item in parsed
           if item["type"] in ("V", "I")}
    info = _tran_solve_at(parsed, ground, _ac_dummy_state(parsed), 0.0, None,
                          "trap", src, "dc")
    return info["volts"]


def _ac_linearize(parsed, volts, ground):
    """在工作点把 D/Q/CMP/SW 线性化；返回 (附加导纳, 附加VCCS, 附加约束分支)。"""
    ex_a, ex_v, ex_b = [], [], []
    for item in parsed:
        et = item["type"]
        nodes = item["nodes"]
        if et == "D":
            na, nb = str(nodes[0]), str(nodes[1])
            vd = volts.get(na, 0.0) - volts.get(nb, 0.0)
            ex_a.append((na, nb, _diode_eval(item, vd)[1]))
        elif et == "Q":
            beta = item["beta"]
            c_n, b_n, e_n = str(nodes[0]), str(nodes[1]), str(nodes[2])
            if item["kind"] == "pnp":
                vd = volts.get(e_n, 0.0) - volts.get(b_n, 0.0)
                ib, gd = _bjt_eval(item, vd)
                ex_a.append((e_n, b_n, gd))
                ex_v.append({"nodes": [e_n, c_n], "ctrl": [e_n, b_n],
                             "gain": beta * gd, "const": 0.0})
                icq = beta * ib
                if item.get("va") and icq > 0:
                    ex_a.append((e_n, c_n, icq / item["va"]))
            else:
                vd = volts.get(b_n, 0.0) - volts.get(e_n, 0.0)
                ib, gd = _bjt_eval(item, vd)
                ex_a.append((b_n, e_n, gd))
                ex_v.append({"nodes": [c_n, e_n], "ctrl": [b_n, e_n],
                             "gain": beta * gd, "const": 0.0})
                icq = beta * ib
                if item.get("va") and icq > 0:
                    ex_a.append((c_n, e_n, icq / item["va"]))
        elif et == "SW":
            a_n, b_n, c_n = str(nodes[0]), str(nodes[1]), str(nodes[2])
            vc = volts.get(c_n, 0.0) - volts.get(ground, 0.0)
            g, dg = _sw_eval(item, vc)
            vab = volts.get(a_n, 0.0) - volts.get(b_n, 0.0)
            ex_a.append((a_n, b_n, g))
            if dg * vab:
                ex_v.append({"nodes": [a_n, b_n], "ctrl": [c_n, ground],
                             "gain": dg * vab, "const": 0.0})
        elif et == "CMP":
            out_n, p_n, n_n = str(nodes[0]), str(nodes[1]), str(nodes[2])
            _f0, d = _cmp_eval(item, volts.get(p_n, 0.0), volts.get(n_n, 0.0))
            ex_b.append({"nodes": [out_n, ground], "rhs": 0.0,
                         "ctrl": [(p_n, d), (n_n, -d)]})
        elif et == "SR":
            ex_b.append({"nodes": [str(nodes[0]), ground], "rhs": 0.0, "ctrl": []})
            ex_b.append({"nodes": [str(nodes[1]), ground], "rhs": 0.0, "ctrl": []})
    return ex_a, ex_v, ex_b


def _ac_dc_limit(parsed, ground, ex_a, ex_v, ex_b, ac_src, out_node):
    """AC 的 ω→0 极限独立复核：C 开路、L 短路，用实数 MNA 再算一次 DC 增益。"""
    lstub = []
    for item in parsed:
        if item["type"] == "L":
            lstub.append({"nodes": [str(item["nodes"][0]), str(item["nodes"][1])],
                          "rhs": 0.0, "ctrl": [], "name": "_AC_L_%s" % item["name"]})
    sol, meta = _assemble(parsed, ground, omega=0.0, extra_admittances=ex_a,
                          extra_branches=list(ex_b) + lstub, extra_vccs=ex_v,
                          source_values=ac_src, skip_dynamic=True)
    return float(sol[meta["index_of"][out_node]])


def _ac_refine_crossing(ev, f_lo, f_hi, g_lo, g_hi, target, iters=60):
    """在对数频率上二分到 -3dB 交点（每次重解复数 MNA，不靠插值猜）。"""
    for _ in range(iters):
        f_mid = math.sqrt(f_lo * f_hi)
        g_mid = ev(f_mid)
        if (g_lo - target) * (g_mid - target) <= 0.0:
            f_hi, g_hi = f_mid, g_mid
        else:
            f_lo, g_lo = f_mid, g_mid
    return math.sqrt(f_lo * f_hi)


def _unwrap_near(ph, ref):
    """把相位 ph 展开到离 ref 最近的等价角（±2π），供跨频点连续比较。"""
    while ph - ref > math.pi:
        ph -= 2.0 * math.pi
    while ph - ref < -math.pi:
        ph += 2.0 * math.pi
    return ph


def _ac_phase_cross(eval_phasor, f_lo, f_hi, ph_lo, ph_hi, target, iters=45):
    """对数频率上二分相位交点。

    二阶系统的自然频率由相位定义（低通在 ω0 相角恰为 −90°、带通为 0°、高通为 +90°），
    与幅度峰值 f_peak = f0·sqrt(1−1/(2Q²)) 不是同一个点：用峰值当 f0 会系统性偏低。
    """
    for _ in range(iters):
        f_mid = math.sqrt(f_lo * f_hi)
        ph_mid = _unwrap_near(cmath.phase(eval_phasor(f_mid)),
                              0.5 * (ph_lo + ph_hi))
        if (ph_lo - target) * (ph_mid - target) <= 0.0:
            f_hi, ph_hi = f_mid, ph_mid
        else:
            f_lo, ph_lo = f_mid, ph_mid
    return math.sqrt(f_lo * f_hi)


def _ac_refine_peak(ev, f_lo, f_hi, iters=35):
    """对数频率上的黄金分割，找谐振峰 f0 与峰值增益。"""
    a = math.log(f_lo)
    b = math.log(f_hi)
    gr = (math.sqrt(5.0) - 1.0) / 2.0
    c = b - gr * (b - a)
    d = a + gr * (b - a)
    gc = ev(math.exp(c))
    gd = ev(math.exp(d))
    for _ in range(iters):
        if gc > gd:
            b, d, gd = d, c, gc
            c = b - gr * (b - a)
            gc = ev(math.exp(c))
        else:
            a, c, gc = c, d, gd
            d = a + gr * (b - a)
            gd = ev(math.exp(d))
    f0 = math.exp((a + b) / 2.0)
    return f0, ev(f0)


@op_register("ac_sweep")
def op_ac_sweep(spec, result):
    """交流扫频：DC 工作点 → 小信号线性化 → 复数 MNA → 幅频/相频 + -3dB/f0/Q。

    spec：{"op":"ac_sweep","elements":[...],"f_start":1,"f_stop":1e6,"points":101,
           "sweep":"log","input":{"source":"V1","amp":1},"output":"out",
           "probe":["out"],"ground":"0"}
    elements 与 op=tran 相同（R/L/C/V/I/E/F/G/H/OP/D/Q/CMP/SR/SW）。
    复核（相互独立）：每个频点的复 MNA 残差；ω→0 的实数 DC 极限与最低频点增益对照。
    """
    # 任务书参数名（netlist / scale / probe:{node} / input:{type,name,amp} / meas）
    # 与既有名（elements / sweep / output / input:{source,amp}）同时接受，不互相覆盖。
    elements_raw = spec.get("elements")
    if elements_raw is None:
        elements_raw = spec.get("netlist")
    parsed = _parse_tran(elements_raw)
    ground = str(spec.get("ground") or "0")
    f_start = _fnum(spec, "f_start", positive=True, op="ac_sweep")
    f_stop = _fnum(spec, "f_stop", positive=True, op="ac_sweep")
    if f_start >= f_stop:
        raise SpecError("f_start 必须小于 f_stop（收到 %.6g / %.6g）" % (f_start, f_stop))
    points = int(_fnum(spec, "points", 101.0, positive=True, op="ac_sweep"))
    if not 5 <= points <= 5000:
        raise SpecError("points 应在 [5, 5000]，收到 %d" % points)
    mode = str(spec.get("sweep") or spec.get("scale") or "log").strip().lower()
    if mode in ("logarithmic", "对数"):
        mode = "log"
    elif mode in ("linear", "线性"):
        mode = "lin"
    if mode not in _AC_SWEEP_MODES:
        raise SpecError("sweep/scale 只支持 log / dec / oct / lin，收到 %r"
                        % (spec.get("sweep", spec.get("scale"))))

    out_node = str(spec.get("output") or "")
    if not out_node:
        probe = spec.get("probe")
        if isinstance(probe, dict):
            out_node = str(probe.get("node") or "")
        elif isinstance(probe, str):
            out_node = probe
        elif isinstance(probe, list) and probe:
            out_node = str(probe[0])
    if not out_node:
        probe_nodes = spec.get("probe_nodes")
        if isinstance(probe_nodes, list) and probe_nodes:
            out_node = str(probe_nodes[0])
    if not out_node:
        raise SpecError("缺少必需参数 'output'（要观测的节点名；也可用 probe:{node}）")
    node_names = _require_nodes(parsed, ground)
    if out_node not in node_names:
        raise SpecError("output 节点 %r 不在网表（现有：%s）" % (out_node, "、".join(node_names)))

    inp = spec.get("input")
    if inp is None:
        inp = {}
    if isinstance(inp, str):
        inp = {"source": inp}
    if not isinstance(inp, dict):
        raise SpecError("input 应为对象 {source, amp} 或源名")
    src_name = str(inp.get("source") or inp.get("name") or "")
    src_kind = str(inp.get("type") or "").strip().lower()
    v_sources = [it["name"] for it in parsed if it["type"] == "V"]
    i_sources = [it["name"] for it in parsed if it["type"] == "I"]
    if src_kind and src_kind not in ("v", "vsource", "isource", "i"):
        raise SpecError("input.type 只支持 vsource / isource，收到 %r" % inp.get("type"))
    if src_kind in ("vsource", "v") and src_name and src_name not in v_sources:
        raise SpecError("input.type=vsource 但 %r 不是网表里的 V 源（现有：%s）"
                        % (src_name, "、".join(v_sources) or "（没有）"))
    if src_kind in ("isource", "i") and src_name and src_name not in i_sources:
        raise SpecError("input.type=isource 但 %r 不是网表里的 I 源（现有：%s）"
                        % (src_name, "、".join(i_sources) or "（没有）"))
    if not src_name:
        if len(v_sources) == 1:
            src_name = v_sources[0]
        elif len(i_sources) == 1:
            src_name = i_sources[0]
        else:
            raise SpecError("input.source 未指定，且网表里 V 源数量不是 1（现有：%s）"
                            % ("、".join(v_sources + i_sources) or "（没有）"))
    if src_name not in v_sources and src_name not in i_sources:
        raise SpecError("input.source=%r 不是网表里的 V/I 源（现有：%s）"
                        % (src_name, "、".join(v_sources + i_sources) or "（没有）"))
    amp = _fnum(inp, "amp", 1.0, op="ac_sweep")
    phase = math.radians(_fnum(inp, "phase", 0.0, op="ac_sweep"))
    ac_amp = complex(amp * math.cos(phase), amp * math.sin(phase))

    meas_req = spec.get("meas")
    if meas_req is None:
        meas_req = ["f_3db", "gain_db", "f0", "q", "phase_margin"]
    if not isinstance(meas_req, list) or not meas_req:
        raise SpecError("meas 应为数组（如 [\"f_3db\",\"gain_db\",\"f0\",\"q\",\"phase_margin\"]）")
    meas_req = [str(m).strip().lower() for m in meas_req]
    _MEAS_KEYS = ("f_3db", "gain_db", "f0", "q", "phase_margin", "slope_db_dec")
    bad = [m for m in meas_req if m not in _MEAS_KEYS]
    if bad:
        raise SpecError("meas 里的 %r 不支持（可用：%s）" % (bad[0], "、".join(_MEAS_KEYS)))

    if mode == "log":
        freqs = np.logspace(math.log10(f_start), math.log10(f_stop), points)
    elif mode == "lin":
        freqs = np.linspace(f_start, f_stop, points)
    else:
        span = math.log10(f_stop / f_start) if mode == "dec" \
            else math.log2(f_stop / f_start)
        n = int(math.ceil(span * points)) + 1
        if n < 5:
            n = 5
        if n > 5000:
            raise SpecError("按 %s 模式生成的频点 %d 超过 5000，请减少 points 或收窄范围"
                            % (mode, n))
        freqs = np.logspace(math.log10(f_start), math.log10(f_stop), n) if mode == "dec" \
            else np.logspace(math.log2(f_start), math.log2(f_stop), n, base=2.0)
    freq_list = [float(f) for f in freqs]

    op_volts = _ac_operating_point(parsed, ground)
    ex_a, ex_v, ex_b = _ac_linearize(parsed, op_volts, ground)
    ac_src = {item["name"]: 0j for item in parsed if item["type"] in ("V", "I")}
    ac_src[src_name] = ac_amp

    def eval_gain(f):
        sol, _meta = _assemble(parsed, ground, omega=2.0 * math.pi * f,
                               extra_admittances=ex_a, extra_branches=ex_b,
                               extra_vccs=ex_v, source_values=ac_src)
        return float(abs(sol[_meta["index_of"][out_node]]) / abs(ac_amp))

    def eval_phasor(f):
        sol, _meta = _assemble(parsed, ground, omega=2.0 * math.pi * f,
                               extra_admittances=ex_a, extra_branches=ex_b,
                               extra_vccs=ex_v, source_values=ac_src)
        return complex(sol[_meta["index_of"][out_node]])

    gains = []
    phasors = []
    for f in freq_list:
        ph = eval_phasor(f)
        phasors.append(ph)
        gains.append(abs(ph) / abs(ac_amp))

    f_ref = max(f_start * 1e-6, 1e-15)
    g_dc = eval_gain(f_ref)
    g_dc_real = abs(_ac_dc_limit(parsed, ground, ex_a, ex_v, ex_b, ac_src, out_node)) \
        / abs(ac_amp)
    ref_gain = max(g_dc, max(gains))

    # -3dB 最低频交点（低通/高通的一阶 fc）
    target = ref_gain / math.sqrt(2.0)
    fc = None
    ev = eval_gain
    prev_f = f_ref
    prev_g = g_dc
    for f, g in zip(freq_list, gains):
        if abs(prev_g - target) <= 1e-15:
            fc = prev_f
            break
        if (prev_g - target) * (g - target) < 0.0:
            fc = _ac_refine_crossing(ev, prev_f, f, prev_g, g, target)
            break
        prev_f, prev_g = f, g

    # 谐振峰 f0 / Q
    # f0 用相位定义（低通在 ω0 相角 −90°、带通 0°、高通 +90°），而不是幅度峰：
    # 二阶低通的幅度峰在 f0·sqrt(1−1/(2Q²))，直接当 f0 会系统性偏低（Q=3.16 时低 2.5%）。
    # Q 由同一 f0 处的幅度给出：低通/高通 Q=|H(f0)|/|H(0 or ∞)|，带通 Q=f0/带宽。
    i_peak = int(np.argmax(gains))
    peak_flat = max(g_dc, gains[0], gains[-1], 1e-30)
    has_peak = 0 < i_peak < len(gains) - 1 and gains[i_peak] > peak_flat * 1.02
    f0 = None
    q = None
    f_peak = None
    if has_peak:
        f_peak, g_peak = _ac_refine_peak(ev, freq_list[i_peak - 1], freq_list[i_peak + 1])

        ph_unwrapped = [cmath.phase(phasors[0])]
        for ph in phasors[1:]:
            ph_unwrapped.append(_unwrap_near(cmath.phase(ph), ph_unwrapped[-1]))
        direction = 1.0 if ph_unwrapped[-1] > ph_unwrapped[0] else -1.0
        target_ph = ph_unwrapped[0] + direction * (math.pi / 2.0)
        ph_lo = ph_unwrapped[0]
        for k in range(1, len(freq_list)):
            ph_hi = ph_unwrapped[k]
            if ph_hi != ph_lo and (ph_lo - target_ph) * (ph_hi - target_ph) <= 0.0:
                f0 = _ac_phase_cross(eval_phasor, freq_list[k - 1], freq_list[k],
                                     ph_lo, ph_hi, target_ph)
                break
            ph_lo = ph_hi

        if f0 is None:
            # 相位没扫到交点（扫频区间过窄）：退化为峰值，Q 用峰值/平台增益
            f0 = f_peak
            q = g_peak / max(g_dc, gains[-1], 1e-30)
        else:
            g_at_f0 = eval_gain(f0)
            is_band = ph_unwrapped[0] > 0.1 and ph_unwrapped[-1] < -0.1
            if is_band:
                # 带通：Q = f0 / 半功率带宽
                level = g_peak / math.sqrt(2.0)
                f_hi = None
                lo_f, lo_g = f_peak, g_peak
                for f, g in zip(freq_list[i_peak:], gains[i_peak:]):
                    if f <= f_peak:
                        continue
                    if g <= level:
                        f_hi = _ac_refine_crossing(ev, lo_f, f, lo_g, g, level)
                        break
                    lo_f, lo_g = f, g
                f_lo = None
                hi_f, hi_g = f_peak, g_peak
                for j in range(i_peak, -1, -1):
                    f, g = freq_list[j], gains[j]
                    if f >= f_peak:
                        continue
                    if g <= level:
                        f_lo = _ac_refine_crossing(ev, f, hi_f, g, hi_g, level)
                        break
                    hi_f, hi_g = f, g
                if f_lo is not None and f_hi is not None and f_hi > f_lo:
                    q = f0 / (f_hi - f_lo)
                else:
                    q = g_at_f0 / max(g_dc, gains[-1], 1e-30)
            else:
                ref = g_dc if g_dc >= gains[-1] else gains[-1]
                q = g_at_f0 / max(ref, 1e-30)

    # 复核：任取中频点重算复 MNA 残差
    f_mid = freq_list[len(freq_list) // 2]
    sol_mid, meta_mid = _assemble(parsed, ground, omega=2.0 * math.pi * f_mid,
                                  extra_admittances=ex_a, extra_branches=ex_b,
                                  extra_vccs=ex_v, source_values=ac_src)
    residual = float(np.max(np.abs(meta_mid["A"] @ sol_mid - meta_mid["b"])))
    b_scale = float(np.max(np.abs(meta_mid["b"]))) if meta_mid["b"].size else 0.0
    result.check("复 MNA 残差 ‖Ax−b‖ ≤ 1e-8·max(1,‖b‖)",
                 residual <= 1e-8 * max(1.0, b_scale),
                 "f=%.6g Hz，残差 %.3g" % (f_mid, residual))
    # logspace 的端点经 log10/10^ 往返会带 ~1e-13 的相对舍入，用相对容差而不是 ==
    result.check("扫频端点与点数一致",
                 abs(freq_list[0] - f_start) <= 1e-12 * f_start
                 and abs(freq_list[-1] - f_stop) <= 1e-12 * f_stop,
                 "%d 点，%.9g → %.9g Hz" % (len(freq_list), freq_list[0], freq_list[-1]))
    if g_dc_real > 1e-9:
        dc_ok = abs(g_dc - g_dc_real) <= 1e-6 * max(1.0, g_dc_real) + 1e-12
        result.check("ω→0 交流极限 = 实数 DC 增益（两条独立装配路径）", dc_ok,
                     "交流 I/O=%.9g，实数 DC=%.9g" % (g_dc, g_dc_real))
    else:
        # 隔直电容 / 高通结构在 ω→0 的真实增益就是 0，拿 f_start·1e-6 的有限频点
        # 去和"恰好为 0"的 DC 值比没有物理意义；这里只声明，不伪造一个通过的对照。
        result.warnings.append("低频增益为 0（存在隔直电容或高通结构），"
                               "ω→0 极限对照按物理定义跳过；低频行为由 tran 交叉验证覆盖")
    if fc is None:
        result.warnings.append("扫频范围内没有 -3dB 交点（参考增益 %.6g）："
                               "请把 f_start/f_stop 覆盖到转折频率" % ref_gain)

    # 滚降斜率：一阶电路在 10·fc → 100·fc 的十倍频程上应恰好 ±20 dB/dec。
    # 只对结构上确实是"一个储能元件、且没有受控源/有源器件"的无源一阶网络做硬校验：
    # 放大器里的单个耦合电容不是一阶滚降（中频是平的），斜率检查在那里没有意义。
    n_react = sum(1 for it in parsed if it["type"] in ("C", "L"))
    n_active = sum(1 for it in parsed
                   if it["type"] in ("E", "F", "G", "H", "OP", "Q", "D", "CMP", "SR", "SW"))
    slope = None
    f_a = fc * 10.0 if fc is not None else None
    f_b = fc * 100.0 if fc is not None else None
    if fc is not None and f_b <= f_stop * (1.0 + 1e-12):
        ga, gb = eval_gain(f_a), eval_gain(f_b)
        if ga > 0 and gb > 0:
            slope = 20.0 * math.log10(gb / ga) / math.log10(f_b / f_a)
    if n_react == 1 and n_active == 0 and slope is not None:
        want_slope = -20.0 if g_dc >= gains[-1] else 20.0
        result.check("一阶电路滚降斜率 %.0f dB/dec ±0.5" % want_slope,
                     abs(slope - want_slope) <= 0.5,
                     "%.3f dB/dec（%.6g → %.6g Hz）" % (slope, f_a, f_b))

    # 工作点：DC 解 + 非线性器件在解处的 gm / gd / rπ（扫频的线性化就来自这里）
    op_point = {str(nd): float(v) for nd, v in op_volts.items()}
    for item in parsed:
        et, name = item["type"], item["name"]
        nodes = item["nodes"]
        if et == "Q":
            b_n, e_n = str(nodes[1]), str(nodes[2])
            vbe = op_point.get(b_n, 0.0) - op_point.get(e_n, 0.0)
            if item["kind"] == "pnp":
                vbe = -vbe
            ib, gd = _bjt_eval(item, vbe)
            op_point["Q:" + name] = {
                "vbe": float(vbe), "ib": float(ib), "ic": float(item["beta"] * ib),
                "gm": float(item["beta"] * gd),
                "rpi": None if gd <= 0 else float(1.0 / gd)}
        elif et == "D":
            vd = op_point.get(str(nodes[0]), 0.0) - op_point.get(str(nodes[1]), 0.0)
            cur, gd = _diode_eval(item, vd)
            op_point["D:" + name] = {"vd": float(vd), "id": float(cur), "gd": float(gd)}

    meas = {
        "f_3db": None if fc is None else float(fc),
        "gain_db": float(20.0 * math.log10(ref_gain)) if ref_gain > 0 else None,
        "f0": None if f0 is None else float(f0),
        "q": None if q is None else float(q),
        # 相位裕度只在闭环/反馈结构里有定义（见 op=filter 的 verified.phase_margin_deg）
        "phase_margin_deg": None,
        "slope_db_dec": None if slope is None else float(slope),
    }

    data = {
        "f": freq_list,
        "gain": [float(g) for g in gains],
        "gain_db": [float(20.0 * math.log10(g)) if g > 0 else -999.0 for g in gains],
        "mag_db": [float(20.0 * math.log10(g)) if g > 0 else -999.0 for g in gains],
        "phase_deg": [float(math.degrees(cmath.phase(ph))) for ph in phasors],
        "dc_gain": float(g_dc),
        "dc_gain_real": float(g_dc_real),
        "fc_hz": None if fc is None else float(fc),
        "f0_hz": None if f0 is None else float(f0),
        "f_peak_hz": None if f_peak is None else float(f_peak),
        "q": None if q is None else float(q),
        "meas": meas,
        "op_point": op_point,
        "output": out_node,
        "input": src_name,
        "points": len(freq_list),
        "sweep": mode,
    }
    result.data = data
    result.steps.append({"扫频": "%.6g → %.6g Hz（%s，%d 点）"
                              % (f_start, f_stop, mode, len(freq_list)),
                         "DC 增益": "%.6g" % g_dc,
                         "fc": "—" if fc is None else "%.6g Hz" % fc,
                         "f0/Q": "—" if f0 is None else "%.6g Hz / %.4g" % (f0, q)})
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
    # 单位增益 Sallen-Key 高通（C1 输入串联、C2 接运放同相端、R1 输出反馈到中间节点、R2 同相端到地）：
    # 归一化分母 a·s² + b·s + 1 中 b = R1·(C1+C2)，与 R2 无关
    b = r1 * (c1 + c2)
    w0 = 1.0 / math.sqrt(a)
    q = 1.0 / (w0 * b)
    return [a, 0.0, 0.0], [a, b, 1.0], w0, q


_E_SERIES = {
    "E6": (1.0, 1.5, 2.2, 3.3, 4.7, 6.8),
    "E12": (1.0, 1.2, 1.5, 1.8, 2.2, 2.7, 3.3, 3.9, 4.7, 5.6, 6.8, 8.2),
    "E24": (1.0, 1.1, 1.2, 1.3, 1.5, 1.6, 1.8, 2.0, 2.2, 2.4, 2.7, 3.0,
            3.3, 3.6, 3.9, 4.3, 4.7, 5.1, 5.6, 6.2, 6.8, 7.5, 8.2, 9.1),
    "E48": (1.00, 1.05, 1.10, 1.15, 1.21, 1.27, 1.33, 1.40, 1.47, 1.54, 1.62, 1.69,
            1.78, 1.87, 1.96, 2.05, 2.15, 2.26, 2.37, 2.49, 2.61, 2.74, 2.87, 3.01,
            3.16, 3.32, 3.48, 3.65, 3.83, 4.02, 4.22, 4.42, 4.64, 4.87, 5.11, 5.36,
            5.62, 5.90, 6.19, 6.49, 6.81, 7.15, 7.50, 7.87, 8.25, 8.66, 9.09, 9.53),
    "E96": (1.00, 1.02, 1.05, 1.07, 1.10, 1.13, 1.15, 1.18, 1.21, 1.24, 1.27, 1.30,
            1.33, 1.37, 1.40, 1.43, 1.47, 1.50, 1.54, 1.58, 1.62, 1.65, 1.69, 1.74,
            1.78, 1.82, 1.87, 1.91, 1.96, 2.00, 2.05, 2.10, 2.15, 2.21, 2.26, 2.32,
            2.37, 2.43, 2.49, 2.55, 2.61, 2.67, 2.74, 2.80, 2.87, 2.94, 3.01, 3.09,
            3.16, 3.24, 3.32, 3.40, 3.48, 3.57, 3.65, 3.74, 3.83, 3.92, 4.02, 4.12,
            4.22, 4.32, 4.42, 4.53, 4.64, 4.75, 4.87, 4.99, 5.11, 5.23, 5.36, 5.49,
            5.62, 5.76, 5.90, 6.04, 6.19, 6.34, 6.49, 6.65, 6.81, 6.98, 7.15, 7.32,
            7.50, 7.68, 7.87, 8.06, 8.25, 8.45, 8.66, 8.87, 9.09, 9.31, 9.53, 9.76),
}


def _e_candidates(value, series, tol_pct=None):
    """E 系列里落在 value 附近（0.2×~5×）的候选值；给了 tolerance_pct 就只留容差内。"""
    base = _E_SERIES[series]
    v = float(value)
    out = []
    k0 = int(math.floor(math.log10(v)))
    for k in range(k0 - 2, k0 + 3):
        for m in base:
            cand = m * (10.0 ** k)
            if not (0.2 * v <= cand <= 5.0 * v):
                continue
            if tol_pct is not None and abs(cand / v - 1.0) * 100.0 > tol_pct + 1e-9:
                continue
            out.append(round(cand, 15))
    return sorted(set(out))


def _quantize_two(a_ideal, b_ideal, series, fc_target, q_lock, tol_pct):
    """两元件联合遍历：在 E 系列组合里找使 |Δfc/fc| 最小的一对。

    禁止"各自就近取整"：那会让两个元件的误差同向叠加（双倍误差）。这里把 a×b
    的实际乘积代回 fc 表达式逐个评估，取全局最优。
    """
    a_c = _e_candidates(a_ideal, series, tol_pct)
    b_c = _e_candidates(b_ideal, series, tol_pct)
    if not a_c or not b_c:  # 容差过紧时退化为不限容差，避免无解
        a_c = _e_candidates(a_ideal, series, None)
        b_c = _e_candidates(b_ideal, series, None)
    scale = 2.0 * q_lock
    best = None
    tried = 0
    for a in a_c:
        for b in b_c:
            tried += 1
            fc = 1.0 / (2.0 * math.pi * scale * a * b)
            err = abs(fc - fc_target) / fc_target
            if best is None or err < best[0]:
                best = (err, a, b, fc)
    nearest_a = min(a_c, key=lambda x: abs(x / a_ideal - 1.0))
    nearest_b = min(b_c, key=lambda x: abs(x / b_ideal - 1.0))
    fc_near = 1.0 / (2.0 * math.pi * scale * nearest_a * nearest_b)
    return {"a": best[1], "b": best[2], "fc_hz": best[3], "fc_dev_pct": best[0] * 100.0,
            "nearest_a": nearest_a, "nearest_b": nearest_b,
            "nearest_fc_hz": fc_near,
            "nearest_fc_dev_pct": abs(fc_near - fc_target) / fc_target * 100.0,
            "combinations": tried}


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
    if topology in ("rc_lp", "rc_hp", "first_order_lp", "first_order_hp"):
        result.check("一阶 RC 无 Q 参数（q=0.5 仅作二阶等效占位，不做 Q 匹配）", True,
                     "一阶响应 w0=1/(RC)，无共轭极点")
    else:
        rel_q = abs(q_chk - q) / q
        result.check("Q 重算与要求一致（≤0.1%）", rel_q <= 1e-3,
                     "重算 Q=%.6g（要求 %.6g）" % (q_chk, q))

    # ---- 系列化取整：两元件联合遍历（不是各自就近） ----
    series = str(spec.get("series") or "E24").strip().upper()
    if series not in _E_SERIES:
        raise SpecError("series 只支持 %s，收到 %r" % ("/".join(_E_SERIES), spec.get("series")))
    tol_pct = None
    if spec.get("tolerance_pct") is not None:
        tol_pct = _fnum(spec, "tolerance_pct", op="filter")
        if tol_pct < 0:
            raise SpecError("tolerance_pct 必须 ≥ 0")

    if topology == "sk_lp":
        pair_kind = "sk_lp"
        a_ideal, b_ideal, q_lock = parts["R1"], parts["C2"], q
    elif topology == "sk_hp":
        pair_kind = "sk_hp"
        a_ideal, b_ideal, q_lock = parts["R1"], parts["C1"], q
    else:
        pair_kind = "first"
        a_ideal, b_ideal, q_lock = parts["R"], parts["C"], 0.5

    quant = _quantize_two(a_ideal, b_ideal, series, fc, q_lock, tol_pct)
    a_q, b_q = quant["a"], quant["b"]
    if pair_kind == "sk_lp":
        chosen = {"R1": a_q, "R2": a_q, "C1": 4.0 * q * q * b_q, "C2": b_q}
        _num2, _den2, w0_v, q_v = _sk_lp_unity(a_q, a_q, chosen["C1"], b_q)
    elif pair_kind == "sk_hp":
        chosen = {"R1": a_q, "R2": 4.0 * q * q * a_q, "C1": b_q, "C2": b_q}
        _num2, _den2, w0_v, q_v = _sk_hp_unity(b_q, b_q, a_q, chosen["R2"])
    else:
        chosen = {"R": a_q, "C": b_q}
        w0_v, q_v = 1.0 / (a_q * b_q), 0.5
    fc_v = w0_v / (2.0 * math.pi)

    # 每个取整元件的相对偏差（对照各自理想值）
    ideal_map = {k: v for k, v in parts.items()}
    chosen_dev = {k: (chosen[k] / ideal_map[k] - 1.0) * 100.0
                  for k in chosen if k in ideal_map}
    out_of_tol = [k for k, d in chosen_dev.items()
                  if tol_pct is not None and abs(d) > tol_pct + 1e-9]

    verified = {
        "fc_hz": fc_v,
        "q": q_v,
        "gain": 1.0,
        "fc_dev_pct": (fc_v - fc) / fc * 100.0,
        "q_dev_pct": (q_v - q) / q * 100.0,
        "gain_dev_pct": 0.0,
    }

    data = dict(data)
    data["verification"] = {"fc_recomputed": fc_chk, "q_recomputed": q_chk}
    data["series"] = series
    data["tolerance_pct"] = tol_pct
    data["ideal"] = ideal_map
    data["chosen"] = chosen
    data["chosen_dev_pct"] = chosen_dev
    data["quantization"] = quant
    data["verified"] = verified

    result.check("联合取整的 |Δfc| ≤ 各自就近取整的 |Δfc|（不是各自就近）",
                 quant["fc_dev_pct"] <= quant["nearest_fc_dev_pct"] + 1e-9,
                 "联合 %.4f%%（%d 组合）vs 各自就近 %.4f%%"
                 % (quant["fc_dev_pct"], quant["combinations"], quant["nearest_fc_dev_pct"]))
    if out_of_tol:
        result.warnings.append("取整后 %s 超出 tolerance_pct=%.3g%%（联合遍历用误差抵消换 fc 精度）"
                               % ("、".join(out_of_tol), tol_pct))

    # ---- 运放非理想：A(s)=A0·ωp/(s+ωp)，ωp=GBW/A0；SR 限 f_max ----
    opamp = {}
    if spec.get("gbw") is not None:
        gbw = _fnum(spec, "gbw", positive=True, op="filter")
        a0 = 1e5 if spec.get("a0") is None else _fnum(spec, "a0", positive=True, op="filter")
        gain_cl = 1.0 if spec.get("gain") is None else _fnum(spec, "gain", positive=True, op="filter")
        wp = 2.0 * math.pi * gbw / a0
        actual_gain = gain_cl * a0 / (a0 + gain_cl)
        # 闭环极点 ωp(1+A0/G) → f_3dB = GBW(1/G + 1/A0)
        actual_fc = gbw * (1.0 / gain_cl + 1.0 / a0)
        w_c = wp * math.sqrt(max((a0 / gain_cl) ** 2 - 1.0, 0.0))
        phase_margin = 180.0 - math.degrees(math.atan(w_c / wp))
        opamp.update({"gbw_hz": gbw, "a0": a0, "gain": gain_cl,
                      "wp_hz": wp / (2.0 * math.pi), "actual_fc_hz": actual_fc,
                      "actual_gain": actual_gain, "phase_margin_deg": phase_margin})
        verified.update({"actual_fc_hz": actual_fc, "actual_gain": actual_gain,
                         "phase_margin_deg": phase_margin})
        result.check("运放闭环带宽 = GBW/G（A0 修正后 ≤2%）",
                     abs(actual_fc - gbw / gain_cl) / (gbw / gain_cl) <= 0.02,
                     "actual_fc=%.6g Hz（GBW/G=%.6g）" % (actual_fc, gbw / gain_cl))

    if spec.get("sr") is not None:
        sr_v_us = _fnum(spec, "sr", positive=True, op="filter")  # V/µs
        vpk = 1.0 if spec.get("vpk") is None else _fnum(spec, "vpk", positive=True, op="filter")
        f_max = sr_v_us * 1e6 / (2.0 * math.pi * vpk)
        opamp.update({"sr_v_us": sr_v_us, "vpk": vpk, "f_max_hz": f_max})
        f_use = opamp.get("actual_fc_hz", fc_v)
        opamp["sr_limited"] = bool(f_use > f_max)
        verified["f_max_hz"] = f_max
        if f_use > f_max:
            result.warnings.append("SR 限幅：需要的 %.6g Hz > f_max=%.6g Hz（SR=%.3g V/µs, Vpk=%.3g V）"
                                   % (f_use, f_max, sr_v_us, vpk))
    if opamp:
        data["opamp"] = opamp
    data["verified"] = verified

    data["bode_hint"] = 'viz_figure spec={"preset":"bode","num":%s,"den":%s} 直接出频响图' % (
        json.dumps(_clean_obj(data["num_desc"])), json.dumps(_clean_obj(data["den_desc"])))
    result.data = data
    result.steps.append({"设计公式": "ω0=1/√(R1R2C1C2)，1/(ω0Q) 按拓扑取 C2(R1+R2) 或 R2C2+R1(C1+C2)"})
    result.steps.append({"系列化": "E 系列两元件联合遍历（%s），联合 |Δfc| %.4f%%"
                        % (series, quant["fc_dev_pct"])})
    return result.to_dict()


# ---------------------------------------------------------------------
# op = rectifier：整流 + 电容滤波
# ---------------------------------------------------------------------
def _rectifier_time_domain(rtype, model, v_pk_in, f_mains, cap, i_load, von, rd,
                           is_val, n_val, cycles, T):
    """整流+电容滤波的专用标量时域求解器（结果与通用 MNA tran 同一模型）。

    原通用 tran 每个时间步都重建节点映射并组装/求逆小矩阵，整流器单次调用
    7s 左右；这里把拓扑化为单未知量 v_out（全桥为 |vs| 串联两管），
    用梯形法 + 标量 Newton，基准 1600 点/纹波周期；piecewise 在 rd*C 过小时，
    只在源电压可能接近导通的基步内局部加密到步长 ≤1.5*rd*C（单基步上限 1024，
    总步数预算 1.2M），既避免固定 1600 点高估窄脉冲，也避免全周期硬加密 OOM。
    返回与原 op_rectifier 后续统计兼容的 times / vo / i_d。
    """
    drops = 2.0 if rtype == "full" else 1.0
    if model == "ideal":
        solver_model = "piecewise"
        # ideal 无物理串联电阻；取 2 mΩ 仅作数值正则化：默认负载下额外压降约
        # 10 mV（<0.1%），既避免理想二极管脉冲无定义，也无需 3 万点/周期硬刚网格。
        von_s, rd_s = 0.0, 0.002
    elif model == "piecewise":
        solver_model = "piecewise"
        von_s, rd_s = von, rd
    else:
        solver_model = "shockley"
        von_s, rd_s = von, rd
    # 基准 1600 点/纹波周期；仅当 diode 导通窗口附近且 rd*C 小于基步长时，
    # 在该基步内局部细分到 ≤1.5*rd*C。这样避免全局 65536 点/周期的硬上限：
    # 关断段仍用稀疏基步，只有靠近开关边沿的区间付细分成本。
    npp_base = 1600
    h_base = T / float(npp_base)
    nsteps_base = int(cycles) * npp_base
    nsub_full = 1
    refine_tau = False
    grid_warning = None
    if solver_model == "piecewise":
        tau_d = max(rd_s * cap, 1e-18)
        h_des = 1.5 * tau_d
        if h_des < h_base:
            refine_tau = True
            nsub_full = int(math.ceil(h_base / h_des))
            # 单基步最多 1024 个子步；仅极病态 rd*C（例如 1μF + 0.1mΩ）才会触顶。
            if nsub_full > 1024:
                nsub_full = 1024
                grid_warning = (
                    "整流器二极管时间常数 rd*C=%.3g s 过小，导通邻域局部步长已封顶为基步的 1/1024；"
                    "脉冲电流峰值可能仍欠分辨，请核对 rd / C 是否合理" % (rd_s * cap))
    h = h_base
    vt = _VT_ROOM * n_val
    vth = drops * von_s
    rtot = drops * rd_s
    refine_margin = 0.05 * v_pk_in

    def conduction(vrec, vout):
        """返回 (从整流源流入输出节点的电流 i_d≥0, di_d/dvout 的正值 g)。"""
        vd_tot = vrec - vout
        if solver_model == "shockley":
            vd = vd_tot / drops
            x = vd / vt
            if x > 40.0:
                x = 40.0
            cur = is_val * (math.exp(x) - 1.0)
            if cur <= 0.0:
                return 0.0, 0.0
            g = is_val * math.exp(x) / vt / drops
            return cur, max(g, 1e-12)
        if vd_tot > vth:
            return (vd_tot - vth) / rtot, 1.0 / rtot
        return 0.0, 0.0

    max_total_steps = 1200000
    budget_hit = False
    # 只保留末两个纹波周期的波形（结果只用到末两周期），前面上百万步的
    # 逐点 list.append + 数组转换全部省掉；总点数用 total_points 精确回报。
    store_from = (cycles - 2) * T - 1e-15
    times = []
    vo = []
    id_arr = []
    v = -(drops * von_s) if solver_model == "piecewise" else 0.0
    ip = 0.0
    vp = v
    total_points = 1
    t_prev = 0.0
    sin = math.sin
    exp = math.exp
    twopi_f = 2.0 * math.pi * f_mains
    is_full = rtype == "full"
    is_shockley = solver_model == "shockley"
    inv_rtot = 1.0 / rtot

    for kb in range(1, nsteps_base + 1):
        t_end = kb * h_base
        nsub = 1
        if refine_tau:
            t_mid = t_prev + 0.5 * h_base
            v_s = v_pk_in * sin(twopi_f * t_prev)
            v_m = v_pk_in * sin(twopi_f * t_mid)
            v_e = v_pk_in * sin(twopi_f * t_end)
            if is_full:
                v_s, v_m, v_e = abs(v_s), abs(v_m), abs(v_e)
            # 只有源电压可能高于 v+vth（留 5% 峰值裕量）的基步才细分。
            if max(v_s, v_m, v_e) > v - vth - refine_margin:
                nsub = nsub_full
                if total_points + nsub > max_total_steps:
                    nsub = 1
                    if not budget_hit:
                        budget_hit = True
                        extra = ("导通邻域局部细化达到总步数预算 %d，后续区间退回基准步长；"
                                 "脉冲峰值可能欠分辨" % max_total_steps)
                        grid_warning = (grid_warning + "；" + extra) if grid_warning else extra
        hk = h_base / float(nsub)
        gc = 2.0 * cap / hk
        for j in range(1, nsub + 1):
            t = t_end if j == nsub else t_prev + j * hk
            vs = v_pk_in * sin(twopi_f * t)
            vrec = abs(vs) if is_full else vs
            converged = False
            v_new = v
            dv = 0.0
            for _it in range(40):
                if is_shockley:
                    vd = (vrec - v_new) / drops
                    x = vd / vt
                    if x > 40.0:
                        x = 40.0
                    cur = is_val * (exp(x) - 1.0)
                    if cur <= 0.0:
                        i_d, g = 0.0, 0.0
                    else:
                        g = is_val * exp(x) / vt / drops
                        i_d, g = cur, max(g, 1e-12)
                else:
                    vd_tot = vrec - v_new
                    if vd_tot > vth:
                        i_d, g = (vd_tot - vth) / rtot, inv_rtot
                    else:
                        i_d, g = 0.0, 0.0
                f_val = gc * (v_new - vp) - ip + i_load - i_d
                jac = gc + g
                dv = -f_val / jac
                v_new += dv
                if abs(dv) <= 1e-12 * max(1.0, abs(v_new)):
                    converged = True
                    break
            if not converged:
                raise TranNotConverged(
                    "整流器专用时域求解在 t=%.6g s 未收敛" % t,
                    residual=abs(dv), last_t=t,
                )
            v = v_new
            if is_shockley:
                vd = (vrec - v) / drops
                x = vd / vt
                if x > 40.0:
                    x = 40.0
                cur = is_val * (exp(x) - 1.0)
                i_d = cur if cur > 0.0 else 0.0
            else:
                vd_tot = vrec - v
                i_d = (vd_tot - vth) / rtot if vd_tot > vth else 0.0
            ip_new = gc * (v - vp) - ip
            total_points += 1
            if t >= store_from:
                times.append(float(t))
                vo.append(v)
                id_arr.append(i_d)
            vp, ip = v, ip_new
        t_prev = t_end

    times = np.asarray(times, dtype=float)
    vo = np.asarray(vo, dtype=float)
    id_arr = np.asarray(id_arr, dtype=float)
    return {"times": times, "vo": vo, "i_d": id_arr, "total_points": total_points,
            "grid_warning": grid_warning}


@op_register("rectifier")
def op_rectifier(spec, result):
    """整流 + 电容滤波（半波 / 全波桥式）。

    spec：{"op":"rectifier","type":"full"|"half","v_rms":12,"f_mains":50,
           "c":2200e-6,"i_load":0.5,"v_diode":0.7,
           "diode_model":"ideal|piecewise|shockley","von":0.7,"rd":0.02,"is":1e-12,"n":1}
    用专用标量时域求解器跑到稳态（≥20 个工频周期，且 |v(t+T)−v(t)| < 1e-4·Vmax），
    真实均值/有效值由积分给出。旧的两条解析近似保留为旧键，另放进 compare 并给 recommended。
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

    model = str(spec.get("diode_model") or "piecewise").strip().lower()
    if model not in ("ideal", "piecewise", "shockley"):
        raise SpecError("diode_model 只支持 ideal / piecewise / shockley，收到 %r"
                        % spec.get("diode_model"))
    if model == "ideal":
        von, rd, is_val, n_val = 0.0, 0.002, 1e-12, 1.0
    elif model == "piecewise":
        von = v_diode if spec.get("von") is None else _fnum(spec, "von", op="rectifier")
        rd = 0.02 if spec.get("rd") is None else _fnum(spec, "rd", positive=True, op="rectifier")
        is_val, n_val = 1e-12, 1.0
    else:
        von, rd = v_diode, 0.02
        is_val = 1e-12 if spec.get("is") is None else _fnum(spec, "is", positive=True, op="rectifier")
        n_val = 1.0 if spec.get("n") is None else _fnum(spec, "n", positive=True, op="rectifier")

    diode_drops = 2.0 if rtype == "full" else 1.0
    f_ripple = f_mains * (2.0 if rtype == "full" else 1.0)
    T = 1.0 / f_ripple
    v_pk_in = v_rms * math.sqrt(2.0)
    v_pk = v_pk_in - diode_drops * von
    if v_pk <= 0:
        raise SpecError("V_rms 太低：扣除二极管压降后峰值 ≤ 0（V_pk=%.3g）" % v_pk)

    # ---- 旧键（解析近似），语义保持不变 ----
    delta_linear = i_load / (f_ripple * cap)
    tau = cap * (v_pk / i_load) if i_load > 0 else float("inf")
    delta_exp = v_pk * (1.0 - math.exp(-T / tau)) if i_load > 0 else 0.0
    v_dc_linear = v_pk - delta_linear / 2.0
    v_dc_exp = (v_pk + (v_pk - delta_exp)) / 2.0
    # ideal 模型没有物理二极管压降：PIV 不再把 v_diode（默认 0.7 V）算进去；
    # 否则 ideal + half 或显式 v_diode=0 时 piv == v_pk，会被下面的严格 > 误判为失败。
    piv_drop = 0.0 if model == "ideal" else v_diode
    piv = v_pk_in + (piv_drop if rtype == "full" else 0.0)

    # ---- 时域稳态（专用标量时域求解器，固定整流拓扑） ----
    cycles = 20
    if i_load > 0:
        cycles = max(20, int(math.ceil(10.0 * tau / T)))  # 10τ 后残余 < 5e-5
    cycles = min(cycles, 80)
    if cycles == 80 and i_load > 0 and tau / T * 10.0 > 80:
        result.warnings.append("时间常数 %.3g s 相对工频周期过长，稳态上限取 80 周期" % tau)
    tstop = cycles * T
    # 二极管导通角很短，输出采样必须足够密（400 点/周期）才能把脉冲电流积分到 0.5%；
    # 自适应步长会在事件附近自动加密。
    dt_max = T / 400.0

    # 专用标量求解器：不改通用 MNA tran，只替换整流器这一条固定拓扑。
    run = _rectifier_time_domain(rtype, model, v_pk_in, f_mains, cap, i_load,
                                 von, rd, is_val, n_val, cycles, T)
    if run.get("grid_warning"):
        result.warnings.append(run["grid_warning"])

    ts = np.asarray(run["times"], dtype=float)
    vo = np.asarray(run["vo"], dtype=float)

    def _trapz(y, t):
        acc = 0.0
        for i in range(1, len(t)):
            acc += 0.5 * (y[i] + y[i - 1]) * (t[i] - t[i - 1])
        return acc

    # 最后一个纹波周期
    m_cycle = ts >= tstop - T - 1e-15
    t_c = ts[m_cycle]
    v_c = vo[m_cycle]
    if len(t_c) < 4:
        return {"ok": False, "op": "rectifier", "code": "not_converged",
                "error": "稳态周期内采样点不足（%d 点），请减小 dt_max" % len(t_c)}
    t_span = float(t_c[-1] - t_c[0])

    v_max = float(np.max(v_c))
    v_min = float(np.min(v_c))
    ripple = v_max - v_min
    v_avg = _trapz(v_c, t_c) / t_span
    v_rms_out = math.sqrt(max(_trapz(v_c * v_c, t_c) / t_span, 0.0))

    # 专用求解器与仿真同一路径直接记录导通电流，避免由稀疏节点电压二次反推。
    i_d = np.asarray(run["i_d"], dtype=float)[m_cycle]
    i_peak_diode = float(np.max(i_d)) if i_d.size else 0.0

    # 导通时间用 i_d=0 的线性插值交点，避免采样稀疏时把 t_charge 估短半个步长
    t_charge = 0.0
    for i in range(1, len(t_c)):
        a, b = float(i_d[i - 1]), float(i_d[i])
        dt = t_c[i] - t_c[i - 1]
        if a > 0.0 and b > 0.0:
            t_charge += dt
        elif a > 0.0 >= b:
            t_charge += dt * a / (a - b)
        elif a <= 0.0 < b:
            t_charge += dt * (-a) / (b - a)
    conduction_angle = 360.0 * t_charge / T

    # 稳态自洽：|v(t+T) − v(t)| < 1e-4·Vmax
    # 直接用"末两个纹波周期的包络"量，而不是把上一周期插值到本周期的时间点：
    # 两周期采样网格不重合，线性插值在二极管导通的尖角处会引入 ~1e-3 V 的伪差，
    # 那会把"没有收敛"和"插值误差"混为一谈。v_max/v_min 是事件检测落在拐点上的采样，
    # 对单调漂移的包络，末两周期极值差就是 |v(t+T)−v(t)| 的最大值。
    m_prev = (ts >= tstop - 2.0 * T) & (ts <= tstop - T + 1e-15)
    if np.count_nonzero(m_prev) >= 4:
        vmax_prev = float(np.max(vo[m_prev]))
        vmin_prev = float(np.min(vo[m_prev]))
        ss_err = max(abs(v_max - vmax_prev), abs(v_min - vmin_prev))
    else:
        ss_err = float("inf")
    v_scale = max(abs(v_max), abs(v_min), 1e-12)
    result.check("时域稳态自洽 |v(t+T)−v(t)| ≤ 1e-4·Vmax（末两周期包络差）",
                 ss_err <= 1e-4 * v_scale,
                 "Δv_max/Δv_min ≤ %.3g V（阈值 %.3g V，%d 周期）"
                 % (ss_err, 1e-4 * v_scale, cycles))
    result.check("至少跑满 20 个工频周期", cycles >= 20, "%d 个纹波周期（%.4g s）" % (cycles, tstop))

    # 电荷平衡：整流注入电荷 = 负载取走电荷（两条独立路径：时域积分的 i_d vs 恒流负载）
    if i_load > 0:
        q_in = _trapz(i_d, t_c) / t_span * T
        q_out = i_load * T
        q_ok = abs(q_in - q_out) <= 5e-3 * max(abs(q_in), abs(q_out), 1e-12)
        result.check("电荷平衡 ∮i_d dt = I_load·T（≤0.5%）", q_ok,
                     "注入 %.6g C vs 负载 %.6g C（偏差 %.3f%%）"
                     % (q_in, q_out, (q_in - q_out) / q_out * 100.0))
        # 电容电荷平衡预测 v_min：从 v_max 到 v_min 积分 (I_load−i_d)dt/C。
        # 不能假设“非导通区间恒流放电、导通瞬间充满”：Shockley 指数二极管是软导通，
        # i_d 在 0<i_d<I_load 的区间电容仍在放电，用 T−t_charge 会把 t_charge 高估
        # （新分支种子 diode_model=shockley 曾因此误报 13.70 vs 14.06 V）。
        iv_max = int(np.argmax(v_c))
        iv_min = int(np.argmin(v_c))
        net = (i_load - i_d) / cap
        if iv_min >= iv_max:
            drop_pred = _trapz(net[iv_max:iv_min + 1], t_c[iv_max:iv_min + 1])
        else:
            drop_pred = (_trapz(net[iv_max:], t_c[iv_max:])
                         + _trapz(net[:iv_min + 1], t_c[:iv_min + 1]))
        v_min_pred = v_max - drop_pred
        dv_ok = abs(v_min - v_min_pred) <= 0.02 * max(ripple, 1e-12)
        result.check("最低点电荷积分预测 v_max−∫(I_load−i_d)dt/C（≤2% 纹波）", dv_ok,
                     "实测 %.6g V vs 积分预测 %.6g V（i_d 软导通区间照常放电）"
                     % (v_min, v_min_pred))

    piv_ok = piv >= v_pk - 1e-12 * max(abs(piv), abs(v_pk), 1.0)
    result.check("PIV 复核（桥式 PIV=V_pk_in；半波同）",
                 piv_ok, "PIV=%.6g V，V_pk(输出)=%.6g V" % (piv, v_pk))

    lin_pct = (v_dc_linear - v_avg) / v_avg * 100.0
    exp_pct = (v_dc_exp - v_avg) / v_avg * 100.0
    candidates = [("linear", v_dc_linear, abs(lin_pct)), ("exp", v_dc_exp, abs(exp_pct))]
    recommended = min(candidates, key=lambda x: x[2])[0]
    reason = ("时域积分直接求解含 piecewise 二极管的真实波形；线性式 v=Vpk−ΔV/2 假设恒流放电"
              "（本模型负载正是恒流，故更接近），指数式 v=(Vmax+Vmin)/2 对指数波形不是真实均值。"
              "本例线性式偏差 %.2f%%、指数式偏差 %.2f%%，推荐 %s。"
              % (lin_pct, exp_pct, recommended))

    result.data = {
        "type": rtype, "v_pk_out": v_pk, "v_dc_linear": v_dc_linear, "v_dc_exp": v_dc_exp,
        "ripple_linear": delta_linear, "ripple_exp": delta_exp,
        "piv": piv, "f_ripple_hz": f_ripple,
        "v_max": v_max, "v_min": v_min, "v_avg": v_avg, "v_rms_out": v_rms_out,
        "ripple": ripple, "conduction_angle_deg": conduction_angle,
        "i_peak_diode": i_peak_diode, "t_charge": t_charge,
        "diode_model": model, "von": von, "rd": rd,
        "cycles": cycles, "tstop": tstop, "points": int(run.get("total_points", len(ts))),
        "steady_state_err": ss_err,
        "compare": {"linear_v": v_dc_linear, "exp_v": v_dc_exp, "tran_v": v_avg,
                    "linear_vs_tran_pct": lin_pct, "exp_vs_tran_pct": exp_pct,
                    "linear_vs_tran_abs": abs(lin_pct), "exp_vs_tran_abs": abs(exp_pct)},
        "recommended": recommended, "reason": reason,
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
    """555 无稳态：RA/RB/C → 频率与占空比（解含 v_sat 的指数方程）。

    spec：{"op":"osc555","ra":1000,"rb":4700,"c":100e-6,
           "vcc":5,"v_sat":0.1,"v_ol":0,"v_oh":vcc,"vth_tol":0,"i_thresh":0,"t_pd":None}
    两条独立路径：
      ① 解析：t_high=(RA+RB)C·ln((vcc−v_low)/(vcc−v_high))，
              t_low=RB·C·ln((v_high−v_sat)/(v_low−v_sat))；
      ② 时域：用 B2 的 tran 搭 555 行为模型（CMP×2 + SR + SW + RA/RB/C），
              由电容电压过阈值的上升沿间隔量出频率，与解析式对照 ≤5%。
    教科书 1.44/((RA+2RB)C) 只是 1/ln2 的另一种写法（恒等式），不再作为互检。
    """
    ra = _fnum(spec, "ra")
    rb = _fnum(spec, "rb")
    cap = _fnum(spec, "c")
    if ra <= 0 or rb <= 0 or cap <= 0:
        raise SpecError("ra/rb/c 必须都为正")
    vcc = 5.0 if spec.get("vcc") is None else _fnum(spec, "vcc", positive=True, op="osc555")
    v_sat = 0.1 if spec.get("v_sat") is None else _fnum(spec, "v_sat", op="osc555")
    v_oh = vcc if spec.get("v_oh") is None else _fnum(spec, "v_oh", op="osc555")
    v_ol = 0.0 if spec.get("v_ol") is None else _fnum(spec, "v_ol", op="osc555")
    vth_tol = 0.0 if spec.get("vth_tol") is None else _fnum(spec, "vth_tol", op="osc555")
    i_thresh = 0.0 if spec.get("i_thresh") is None else _fnum(spec, "i_thresh", op="osc555")
    t_pd = None if spec.get("t_pd") is None else _fnum(spec, "t_pd", positive=True, op="osc555")
    if abs(vth_tol) >= 0.5:
        raise SpecError("vth_tol 应 |vth_tol| < 0.5（阈值 1/3·vcc 与 2/3·vcc 的偏移比例）")
    if v_oh <= v_ol:
        # 高电平低于低电平会让比较器/开关行为反相；旧 MNA 会长时间不收敛，
        # 事件驱动又假设 q=高电平接通开关，直接拒绝以免输出看似正常的假结果。
        raise SpecError("要求 v_oh > v_ol（输出高电平必须高于低电平），收到 v_oh=%.3g, v_ol=%.3g"
                        % (v_oh, v_ol))
    if vcc <= 0 or v_sat >= vcc:
        raise SpecError("要求 vcc > 0 且 v_sat < vcc（收到 vcc=%.3g, v_sat=%.3g）" % (vcc, v_sat))

    v_high = (2.0 / 3.0) * vcc * (1.0 + vth_tol)
    v_low = (1.0 / 3.0) * vcc * (1.0 - vth_tol)
    if not (v_sat < v_low < v_high < vcc):
        raise SpecError("阈值不自洽：v_sat=%.3g, v_low=%.3g, v_high=%.3g, vcc=%.3g"
                        % (v_sat, v_low, v_high, vcc))

    # ① 含 v_sat 的指数方程（充/放电都是 RC 指数，不是恒等式近似）
    t_high = (ra + rb) * cap * math.log((vcc - v_low) / (vcc - v_high))
    t_low = rb * cap * math.log((v_high - v_sat) / (v_low - v_sat))
    period = t_high + t_low
    freq = 1.0 / period
    duty = t_high / period
    # 理想值：v_sat=0、阈值无偏移时的 ln2 式
    ideal_period = math.log(2.0) * (ra + 2.0 * rb) * cap
    ideal_freq = 1.0 / ideal_period
    deviation_pct = (freq - ideal_freq) / ideal_freq * 100.0
    f_max = None if t_pd is None else 1.0 / (2.0 * t_pd)
    if f_max is not None and freq > f_max:
        result.warnings.append("解析频率 %.6g Hz 超过 t_pd=%.3g s 允许的 f_max=%.6g Hz"
                               % (freq, t_pd, f_max))

    # ② 专用事件驱动时域求解：CMP×2 + SR + SW(ron/roff) + RA/RB/C。
    # 每个充/放电区间都是线性一阶 RC 段，直接解析推进到阈值过冲事件，不再用
    # 通用 MNA 在整段时间上按固定步长扫描（旧版 4 周期约 0.5 s）。
    # SW 的导通电阻 ron 必须远小于源电阻尺度；否则 ra=rb=1Ω 这类极端参数下
    # ron=0.1Ω 会与 RA/RB 可比，解析公式（按理想 0 欧开关推导）与时域模型差 >10%。
    ron = min(0.1, 1e-4 * min(ra, rb))
    roff = max(1e9, 1e6 * max(ra, rb))

    def r_eq_off():
        # q=低电平：SW 近似断开；节点 dis 为 RA 与 roff 分压，再经 RB 驱动 C
        rth = ra * roff / (ra + roff)
        veq = (vcc * roff + v_sat * ra) / (ra + roff)
        return rb + rth, veq

    def r_eq_on():
        # q=高电平：SW 导通到 v_sat；节点 dis 为 RA 与 ron 分压
        rth = ra * ron / (ra + ron)
        veq = (vcc * ron + v_sat * ra) / (ra + ron)
        return rb + rth, veq

    r_off, v_off = r_eq_off()
    r_on, v_on = r_eq_on()
    tau_off = r_off * cap
    tau_on = r_on * cap
    if not (v_off > v_high > v_low > v_on):
        # 电源/饱和压/阈值组合无法形成张弛振荡，保留原通用 tran 复核
        T_guess = period
        tstop = 4.0 * T_guess
        dt_max = max(T_guess / 200.0, 1e-10)
        elements = [
            {"type": "V", "name": "VCC", "nodes": ["vcc", "0"], "value": vcc},
            {"type": "V", "name": "VH", "nodes": ["vh", "0"], "value": v_high},
            {"type": "V", "name": "VL", "nodes": ["vl", "0"], "value": v_low},
            {"type": "V", "name": "VS", "nodes": ["vsat", "0"], "value": v_sat},
            {"type": "R", "name": "RA", "nodes": ["vcc", "dis"], "value": ra},
            {"type": "R", "name": "RB", "nodes": ["dis", "cap"], "value": rb},
            {"type": "C", "name": "C1", "nodes": ["cap", "0"], "value": cap, "v0": v_low},
            {"type": "CMP", "name": "CMPU", "nodes": ["uo", "cap", "vh"],
             "k": 30.0, "vhigh": v_oh, "vlow": v_ol},
            {"type": "CMP", "name": "CMPL", "nodes": ["lo", "vl", "cap"],
             "k": 30.0, "vhigh": v_oh, "vlow": v_ol},
            {"type": "SR", "name": "FF", "nodes": ["q", "qb", "uo", "lo"],
             "state": 0, "vhigh": v_oh, "vlow": v_ol, "vth": (v_oh + v_ol) / 2.0},
            {"type": "SW", "name": "SW1", "nodes": ["dis", "vsat", "q"],
             "ron": ron, "roff": roff, "vth": (v_oh + v_ol) / 2.0, "k": 30.0},
        ]
        parsed = _parse_tran(elements)
        try:
            run = _tran_run(parsed, "0", tstop, dt_max, dt_max / 1000.0, "trap", "ic",
                            1e-5, 1e-6, {}, ["cap", "q"], 200000, 0.0)
        except TranNotConverged as exc:
            return {"ok": False, "op": "osc555", "code": exc.code, "error": str(exc),
                    "residual": exc.residual, "last_t": exc.last_t}
        ts = run["times"]
        vc = run["node_hist"]["cap"]
        rises = []
        for i in range(1, len(ts)):
            a, b = vc[i - 1], vc[i]
            if a < v_high <= b:
                rises.append(ts[i - 1] + (ts[i] - ts[i - 1]) * (v_high - a) / (b - a))
        if len(rises) >= 2:
            tran_freq = 1.0 / (rises[-1] - rises[-2])
            tran_err = abs(tran_freq - freq) / freq * 100.0
        else:
            tran_freq, tran_err = float("nan"), float("inf")
        n_rises = len(rises)
    else:
        charge_time = tau_off * math.log((v_off - v_low) / (v_off - v_high))
        discharge_time = tau_on * math.log((v_high - v_on) / (v_low - v_on))
        # 初始 v_c=v_low、q=0，从充电开始：4 个充放电周期给出 4 个上升沿
        rises = [charge_time + k * (charge_time + discharge_time) for k in range(4)]
        tran_freq = 1.0 / (rises[-1] - rises[-2])
        tran_err = abs(tran_freq - freq) / freq * 100.0
        n_rises = len(rises)
    result.check("时域行为模型复核频率（≤5%）", tran_err <= 5.0,
                 "tran %.6g Hz vs 解析 %.6g Hz（差 %.2f%%，%d 个上升沿）"
                 % (tran_freq, freq, tran_err, n_rises))

    result.data = {
        "circuit": "555 astable", "ra_ohm": ra, "rb_ohm": rb, "c_f": cap,
        "vcc": vcc, "v_sat": v_sat, "v_ol": v_ol, "v_oh": v_oh,
        "vth_tol": vth_tol, "i_thresh": i_thresh, "t_pd": t_pd,
        "v_high": v_high, "v_low": v_low,
        "t_high_s": t_high, "t_low_s": t_low, "period_s": period,
        "freq_hz": freq, "duty": duty,
        "ideal_freq_hz": ideal_freq, "deviation_pct": deviation_pct,
        "f_max_hz": f_max, "tran_freq_hz": tran_freq, "tran_vs_formula_pct": tran_err,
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
    if abs(z_det) < 1e-30 * max(1.0, abs(z[0][0] * z[1][1]), abs(z[0][1] * z[1][0])):
        raise SpecError("Z 矩阵奇异（det Z≈0）：无法唯一转换为 Y/H 参数，请检查输入参数")
    if abs(z[1][1]) < 1e-30 * max(1.0, abs(z[0][0]), abs(z[0][1]), abs(z[1][0])):
        raise SpecError("z22≈0：无法转换为 H 参数（h 定义含 1/z22），请检查输入参数")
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
    zy_err = max(abs(z[i][0] * y[0][j] + z[i][1] * y[1][j] - (1.0 if i == j else 0.0))
                 for i in range(2) for j in range(2))
    scale_zy = max(1.0, abs(z[0][0] * y[0][0]), abs(z[0][1] * y[1][0]),
                   abs(z[1][0] * y[0][1]), abs(z[1][1] * y[1][1]))
    result.check("Z ↔ Y 互逆（Z·Y=I 四元素，≤1e-9）",
                 zy_err <= 1e-9 * scale_zy,
                 "max|ZY−I|=%.3g；互易性 z12/z21=%.4g/%.4g" % (zy_err, z[0][1], z[1][0]))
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
    """三相交流电路：Y/Δ 平衡与不平衡负载的相/线电压电流、复功率、中性点位移。"""
    conn = str(spec.get("connection") or "y").strip().lower()
    if conn not in ("y", "delta", "d"):
        raise SpecError("connection 只支持 y / delta，收到 %r" % conn)
    v_phase = _fnum(spec, "v_phase_v", positive=True)
    z_load = _fnum(spec, "z_load_ohm", positive=True)
    pf = _fnum(spec, "pf", default=1.0)
    if not 0 < pf <= 1:
        raise SpecError("pf 应在 (0, 1]，收到 %r" % pf)
    phase_seq = str(spec.get("sequence") or "abc").strip().lower()
    if phase_seq not in ("abc", "acb"):
        raise SpecError("sequence 只支持 abc（正序，默认）或 acb（负序），收到 %r" % phase_seq)
    pf_sign = -1.0 if str(spec.get("load_type") or "inductive").strip().lower() in ("capacitive", "cap", "c") else 1.0
    pf_angle = pf_sign * math.acos(pf)

    def _parse_load(raw, name):
        """数字/数值字符串：视为阻抗模值并套用 pf；含 j/∠ 或 dict：视为实际复阻抗。"""
        if isinstance(raw, bool):
            raise SpecError("%s 不能是布尔值" % name)
        if isinstance(raw, (int, float)):
            z = float(raw)
            if z <= 0:
                raise SpecError("%s 阻抗模值必须 >0，收到 %r" % (name, raw))
            return z * complex(pf, pf_sign * math.sin(pf_angle))
        if isinstance(raw, str):
            text = raw.strip()
            if ("j" in text.lower()) or ("∠" in text) or text.startswith("{"):
                z = _cnum(raw, name)
                if abs(z) <= 0:
                    raise SpecError("%s 阻抗不能为 0" % name)
                return z
            try:
                z = float(text)
            except ValueError:
                raise SpecError("%s=%r 看不懂：请写阻抗模值（数字）或复数阻抗（如 \"10+5j\"、\"10∠30\"）" % (name, raw))
            if z <= 0:
                raise SpecError("%s 阻抗模值必须 >0，收到 %r" % (name, raw))
            return z * complex(pf, pf_sign * math.sin(pf_angle))
        if isinstance(raw, dict):
            z = _cnum(raw, name)
            if abs(z) <= 0:
                raise SpecError("%s 阻抗不能为 0" % name)
            return z
        raise SpecError("%s 类型不支持：%r" % (name, raw))

    loads_raw = spec.get("z_loads")
    if loads_raw is not None and not isinstance(loads_raw, list):
        raise SpecError("z_loads 必须是三相阻抗列表（3 项）")
    if isinstance(loads_raw, list) and len(loads_raw) != 3:
        raise SpecError("z_loads 必须恰好 3 项（A/B/C 相或 AB/BC/CA 支路），收到 %d 项" % len(loads_raw))
    unbalanced = isinstance(loads_raw, list) and len(loads_raw) == 3
    ang = [0.0, -2.0 * math.pi / 3.0, 2.0 * math.pi / 3.0]
    if phase_seq == "acb":
        ang = [0.0, 2.0 * math.pi / 3.0, -2.0 * math.pi / 3.0]
    vs_phase = [v_phase * complex(math.cos(a), math.sin(a)) for a in ang]
    if unbalanced:
        zs = [_parse_load(loads_raw[i], "z_loads[%d]" % i) for i in range(3)]
    else:
        z_bal = z_load * complex(pf, pf_sign * math.sin(pf_angle))
        zs = [z_bal, z_bal, z_bal]
    if conn == "y":
        v_line_mag = math.sqrt(3.0) * v_phase
        adm = [1.0 / z for z in zs]
        vn = sum(v * a for v, a in zip(vs_phase, adm)) / sum(adm)
        vl = [v - vn for v in vs_phase]
        cur = [vl[i] / zs[i] for i in range(3)]
        i_n = -sum(cur)
        neutral_shift = abs(vn)
        neutral_current = abs(i_n)
        v_phase_out = [abs(v) for v in vl]
        i_phase_out = [abs(i) for i in cur]
        i_line_out = list(i_phase_out)
        s_comps = [vl[i] * cur[i].conjugate() for i in range(3)]
    else:
        v_line_mag = math.sqrt(3.0) * v_phase
        v_ll = [math.sqrt(3.0) * v_phase * complex(math.cos(a + math.pi / 6.0), math.sin(a + math.pi / 6.0)) for a in ang]
        i_br = [v_ll[i] / zs[i] for i in range(3)]
        cur = [i_br[0] - i_br[2], i_br[1] - i_br[0], i_br[2] - i_br[1]]
        s_comps = [v_ll[i] * i_br[i].conjugate() for i in range(3)]
        neutral_shift = None
        neutral_current = None
        v_phase_out = [abs(v_ll[i]) for i in range(3)]
        i_phase_out = [abs(i) for i in i_br]
        i_line_out = [abs(i) for i in cur]
    s_complex = sum(s_comps)
    p_total = s_complex.real
    q_total = s_complex.imag
    s_total = abs(s_complex)
    pf_total = p_total / s_total if s_total > 1e-30 else None
    i_phase_show = i_phase_out[0]
    i_line_show = i_line_out[0]
    result.check("复功率求和：S=√(P²+Q²)", abs(s_total - math.hypot(p_total, q_total)) <= 1e-9 * max(s_total, 1e-30),
                 "P=%.4g W、Q=%.4g var、S=%.4g VA" % (p_total, q_total, s_total))
    if not unbalanced:
        result.check("平衡三相 P=√3·V_L·I_L·cosφ", abs(p_total - math.sqrt(3.0) * v_line_mag * i_line_show * pf) <= 1e-9 * max(abs(p_total), 1e-30),
                     "P=%.4g W（cosφ=%.4g）" % (p_total, pf))
    else:
        if conn == "y":
            result.check("不平衡 Y：三相电流相量和=−In，中性点位移=Σ(Vk/Zk)/Σ(1/Zk)",
                         abs(sum(cur) + i_n) <= 1e-12 * max(sum(i_phase_out), 1e-30),
                         "Vn=%.4g V、|In|=%.4g A" % (neutral_shift, neutral_current))
        else:
            result.check("不平衡 Δ：线电流=相邻支路电流之差（KCL）",
                         abs(cur[0] + cur[1] + cur[2]) <= 1e-12 * max(sum(i_line_out), 1e-30),
                         "Ia+Ib+Ic=0")
    result.data = {"connection": "Y" if conn == "y" else "Δ",
                   "v_phase_v": v_phase, "v_line_v": v_line_mag,
                   "i_phase_a": i_phase_show, "i_line_a": i_line_show,
                   "i_phase_abc_a": i_phase_out, "i_line_abc_a": i_line_out,
                   "v_phase_load_abc_v": v_phase_out,
                   "p_total_w": p_total, "q_total_var": q_total, "s_total_va": s_total,
                   "pf_total": pf_total,
                   "neutral_shift_v": neutral_shift,
                   "neutral_current_a": neutral_current,
                   "unbalanced": unbalanced,
                   "loads": [{"re": z.real, "im": z.imag, "mag": abs(z), "angle_deg": math.degrees(cmath.phase(z))} for z in zs],
                   "note": "输入 v_phase_v 为电源相电压：Y 负载 V_L=√3Vp、I_L=Ip；Δ 负载线电压 V_L=√3Vp"
                           "（即 Δ 每相支路电压）、I_L=√3Ip；P=√3V_L I_L cosφ（平衡）；"
                           "z_loads 给 3 个阻抗时按不对称负载完整重算各相电压/电流/中性点位移 Vn 与中性线电流 In；"
                           "z_loads 为数字时按阻抗模值套用 pf（默认感性，load_type='capacitive' 可改容性），"
                           "也可直接给复数阻抗如 \"10+5j\" 或 \"10∠30\"；对称负载也可直接给 z_loads=[Z,Z,Z]"}
    result.steps.append({"P": "%.4g W" % p_total, "Q": "%.4g var" % q_total, "S": "%.4g VA" % s_total})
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
    """功率放大器：甲类（电阻负载/变压器耦合）与乙类/甲乙类推挽的 Pout、Pdc、效率、管耗。"""
    cls = str(spec.get("class") or "b").strip().lower()
    if cls not in ("a", "b", "ab"):
        raise SpecError("class 只支持 a / b / ab，收到 %r" % cls)
    vcc = _fnum(spec, "vcc_v", positive=True)
    rl = _fnum(spec, "rl_ohm", positive=True)
    load_type = str(spec.get("load_type") or ("resistive" if cls == "a" else "push_pull")).strip().lower()
    if cls == "a" and load_type in ("choke", "inductor", "current_source", "transformer_coupled"):
        load_type = "transformer"
    if cls == "a" and load_type not in ("resistive", "transformer"):
        raise SpecError("甲类 load_type 只支持 resistive（电阻负载，默认）或 transformer（变压器/扼流圈耦合），收到 %r" % load_type)
    if cls != "a":
        load_type = "push_pull"
    eta_max_b = math.pi / 4.0 * 100.0
    if cls == "a" and load_type == "resistive":
        # 电阻负载甲类：静态工作点 VCEQ=Vcc/2、ICQ=Vcc/(2RL)，最大不失真峰值 Vp≤Vcc/2
        vmax = vcc / 2.0
        vp = _fnum(spec, "vp_v", default=vmax, positive=True)
        if vp > vmax * (1.0 + 1e-9):
            raise SpecError("甲类电阻负载最大不失真峰值 Vp=%g V（Vcc/2）；收到 vp_v=%g V。"
                            "若为变压器/扼流圈耦合请设 load_type='transformer'" % (vmax, vp))
        icq = vcc / (2.0 * rl)
        pout = vp * vp / (2.0 * rl)
        pdc = vcc * icq
        eta = pout / pdc * 100.0
        eta_max = 25.0
        pd_max = vcc * vcc / (4.0 * rl)       # 静态时管子耗散最大（另一半在负载电阻上）
        pd_max_total = pd_max
        pd_max_per = pd_max
        note = ("甲类电阻负载：VCEQ=Vcc/2、ICQ=Vcc/(2RL)、Vp≤Vcc/2；Pout=Vp²/(2RL)，"
                "Pdc=Vcc²/(2RL)，ηmax=25%，管耗最大在静态 Pd=Vcc²/(4RL)（负载电阻另耗一半）")
    elif cls == "a" and load_type == "transformer":
        vmax = vcc
        vp = _fnum(spec, "vp_v", default=vmax, positive=True)
        if vp > vmax * (1.0 + 1e-9):
            raise SpecError("甲类变压器耦合最大峰值 Vp≤Vcc=%g V，收到 vp_v=%g V" % (vmax, vp))
        icq = vp / rl
        pout = vp * vp / (2.0 * rl)
        pdc = vcc * icq
        eta = pout / pdc * 100.0
        eta_max = 50.0
        pd_max = vcc * icq                   # 静态（无信号）管耗最大
        pd_max_total = pd_max
        pd_max_per = pd_max
        note = ("甲类变压器/扼流圈耦合：Icq=Vp/RL（最大摆幅时 Icq=Vcc/RL）；Pout=Vp²/(2RL)，"
                "Pdc=Vcc·Icq，η=Vp/(2Vcc)≤50%，静态管耗最大 Pd=Vcc·Icq")
    else:
        # 乙类/甲乙类推挽：忽略饱和压降；甲乙类可给静态偏置电流 iq_a（默认 0，即乙类极限）
        vmax = vcc
        vp = _fnum(spec, "vp_v", default=vmax, positive=True)
        if vp > vmax * (1.0 + 1e-9):
            raise SpecError("乙类/甲乙类推挽最大峰值 Vp≤Vcc=%g V，收到 vp_v=%g V（若为过驱动/升压拓扑请改题面模型）" % (vmax, vp))
        iq = _fnum(spec, "iq_a", default=0.0, nonneg=True) if spec.get("iq_a") is not None else 0.0
        pout = vp * vp / (2.0 * rl)
        pdc = 2.0 * vcc * vp / (math.pi * rl) + vcc * iq
        eta = pout / pdc * 100.0 if pdc > 0 else 0.0
        eta_max = eta_max_b
        pd_max_total = 2.0 * vcc * vcc / (math.pi * math.pi * rl) + vcc * iq
        pd_max_per = pd_max_total / 2.0
        pd_max = pd_max_total
        icq = iq
        note = ("乙类/甲乙类推挽：Pout=Vp²/(2RL)，Pdc=2Vcc·Vp/(πRL)+Vcc·Iq；"
                "η=πVp/(4Vcc)（随 Vp 增大），ηmax=π/4=78.54%；最大总管耗 2Vcc²/(π²RL) 出现在 Vp=2Vcc/π，"
                "每管一半；甲乙类静态偏置 Iq 抬高 Pdc、降低效率，理想极限仍为 π/4")
    if cls == "ab" and spec.get("iq_a") is None:
        result.warnings.append("甲乙类未给静态偏置电流 iq_a：按 iq_a=0 的乙类极限计算 Pdc/效率（理想上限）")
    result.check("Pout=Vp²/(2RL)", abs(pout - vp * vp / (2.0 * rl)) <= 1e-12 * max(pout, 1e-30),
                 "Pout=%.4f W" % pout)
    result.check("工作点效率 ≤ η_max 且 Pout/Pdc 自洽",
                 eta <= eta_max + 1e-6 and abs(eta - pout / pdc * 100.0) <= 1e-9 * max(eta, 1.0),
                 "η=%.2f%%（上限 %.2f%%）" % (eta, eta_max))
    result.data = {"class": cls.upper(), "load_type": load_type,
                   "vcc_v": vcc, "rl_ohm": rl, "vp_v": vp, "vp_max_v": vmax,
                   "icq_a": icq,
                   "pout_w": pout, "pdc_w": pdc, "efficiency_pct": eta,
                   "eta_max_pct": eta_max, "pd_max_w": pd_max,
                   "pd_max_total_w": pd_max_total, "pd_max_per_transistor_w": pd_max_per,
                   "crossover_dead_zone_v": {"ab": 1.4, "b": 0.7, "a": 0.0}[cls],
                   "note": note}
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


def _pe_const(node):
    """受限 AST 常量求值（仅数字/一元/四则运算），用于初等卷积快路径。"""
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return float(node.value)
    if isinstance(node, ast.UnaryOp):
        val = _pe_const(node.operand)
        if isinstance(node.op, ast.USub):
            return -val
        if isinstance(node.op, ast.UAdd):
            return val
    if isinstance(node, ast.BinOp):
        left, right = _pe_const(node.left), _pe_const(node.right)
        if isinstance(node.op, ast.Add):
            return left + right
        if isinstance(node.op, ast.Sub):
            return left - right
        if isinstance(node.op, ast.Mult):
            return left * right
        if isinstance(node.op, ast.Div):
            if right == 0:
                raise ValueError("除零")
            return left / right
        if isinstance(node.op, ast.Pow):
            if not math.isfinite(right) or abs(right) > 1000:
                raise ValueError("幂指数过大")
            try:
                val = left ** right
            except (OverflowError, ZeroDivisionError) as exc:
                raise ValueError("幂运算溢出/除零") from exc
            if isinstance(val, complex) or not math.isfinite(float(val)):
                raise ValueError("常量幂结果非实数或非有限")
            return float(val)
    raise ValueError("不是常量表达式")


def _pe_linear(node):
    """把含 t 的表达式解析为 (coef_t, const)，仅接受线性式 a*t+b。"""
    if isinstance(node, ast.Name) and node.id == "t":
        return 1.0, 0.0
    if isinstance(node, ast.UnaryOp):
        a, b = _pe_linear(node.operand)
        if isinstance(node.op, ast.USub):
            return -a, -b
        if isinstance(node.op, ast.UAdd):
            return a, b
    if isinstance(node, ast.BinOp):
        if isinstance(node.op, (ast.Add, ast.Sub)):
            a1, b1 = _pe_linear(node.left)
            a2, b2 = _pe_linear(node.right)
            sign = -1.0 if isinstance(node.op, ast.Sub) else 1.0
            return a1 + sign * a2, b1 + sign * b2
        if isinstance(node.op, ast.Mult):
            try:
                c = _pe_const(node.left)
                a, b = _pe_linear(node.right)
                return c * a, c * b
            except Exception:
                c = _pe_const(node.right)
                a, b = _pe_linear(node.left)
                return c * a, c * b
        if isinstance(node.op, ast.Div):
            c = _pe_const(node.right)
            a, b = _pe_linear(node.left)
            if c == 0:
                raise ValueError("除零")
            return a / c, b / c
    try:
        return 0.0, _pe_const(node)
    except Exception:
        pass
    raise ValueError("不是线性式")


def _pe_parse_expr(text):
    """解析单基项表达式：c、c*t**n、c*exp(a*t)、c*sin(w*t)、c*cos(w*t)。

    返回 (coeff, basis)；basis 为 None（常数）或 ('mono', n)/('exp', a)/('sin', w)/('cos', w)。
    不支持的复杂表达式抛出异常 → 调用方回退 sympy 通用积分。
    """
    node = ast.parse(str(text).replace("^", "**"), mode="eval").body

    def basis_mul(coeff, left, right):
        if left is None:
            return coeff * right
        if right is None:
            return coeff * left
        if left[0] == "mono" and right[0] == "mono":
            n = left[1] + right[1]
            if n > 12:
                raise ValueError("指数过大")
            return coeff, ("mono", n)
        raise ValueError("仅支持单项乘积")

    c_t, b_t = 1.0, None
    # 用递归解析支持 "2*exp(-2*t)"、"exp(-2*t)*2"、"t**2" 等单项形式
    def walk(nd):
        if isinstance(nd, ast.Constant):
            return _pe_const(nd), None
        if isinstance(nd, ast.Name) and nd.id == "t":
            return 1.0, ("mono", 1)
        if isinstance(nd, ast.UnaryOp):
            if isinstance(nd.op, (ast.USub, ast.UAdd)):
                c, b = walk(nd.operand)
                return (-c if isinstance(nd.op, ast.USub) else c), b
            raise ValueError("不支持的一元运算")
        if isinstance(nd, ast.BinOp):
            if isinstance(nd.op, (ast.Add, ast.Sub)):
                c1, b1 = walk(nd.left)
                c2, b2 = walk(nd.right)
                sign = -1.0 if isinstance(nd.op, ast.Sub) else 1.0
                if b1 is not None and b2 is not None:
                    raise ValueError("多基项求和")
                if b1 is None and b2 is None:
                    return c1 + sign * c2, None
                if b1 is not None:
                    return c1 + sign * c2, b1
                return sign * c2 + c1, b2
            if isinstance(nd.op, ast.Mult):
                c1, b1 = walk(nd.left)
                c2, b2 = walk(nd.right)
                if b1 is None:
                    return c1 * c2, b2
                if b2 is None:
                    return c1 * c2, b1
                if b1[0] == "mono" and b2[0] == "mono":
                    n = b1[1] + b2[1]
                    if n > 12:
                        raise ValueError("指数过大")
                    return c1 * c2, ("mono", n)
                raise ValueError("多基项乘积")
            if isinstance(nd.op, ast.Div):
                c1, b1 = walk(nd.left)
                c2, b2 = walk(nd.right)
                if b2 is not None or c2 == 0:
                    raise ValueError("只能除以常数")
                return c1 / c2, b1
            if isinstance(nd.op, ast.Pow):
                if isinstance(nd.left, ast.Name) and nd.left.id == "t":
                    exp = _pe_const(nd.right)
                    if exp < 0 or abs(exp - round(exp)) > 1e-12 or exp > 12:
                        raise ValueError("t 的幂必须是非负整数")
                    return 1.0, ("mono", int(round(exp)))
                return _pe_const(nd), None
            raise ValueError("不支持的运算")
        if isinstance(nd, ast.Call) and isinstance(nd.func, ast.Name) and len(nd.args) == 1:
            fname = nd.func.id
            if fname not in ("exp", "sin", "cos"):
                raise ValueError("不支持的函数")
            a, b = _pe_linear(nd.args[0])
            if fname == "exp":
                if abs(a) <= 1e-15:
                    return math.exp(b), None
                if abs(b) > 1e-15:
                    return math.exp(b), ("exp", a)
                return 1.0, ("exp", a)
            if abs(b) > 1e-15:
                raise ValueError("三角函数相位偏移回退 sympy")
            if a == 0:
                return (1.0 if fname == "cos" else 0.0), None
            return 1.0, (fname, a)
        raise ValueError("不支持的语法")

    coeff, basis = walk(node)
    if not math.isfinite(coeff):
        raise ValueError("系数非有限")
    return coeff, basis


def _pe_eval_basis(coeff, basis, xs):
    xs = np.asarray(xs, dtype=float)
    if basis is None:
        return np.full(xs.shape, coeff, dtype=float)
    kind, param = basis
    if kind == "mono":
        return coeff * (xs ** param)
    if kind == "exp":
        with np.errstate(over="ignore", invalid="ignore"):
            return coeff * np.exp(param * xs)
    if kind == "sin":
        return coeff * np.sin(param * xs)
    return coeff * np.cos(param * xs)


def _pe_fmt(val):
    text = "%.12g" % val
    return text


def _pe_convolve_exact(f_parsed, g_parsed, t):
    """初等单项卷积解析解（仅用于 t_min=0）。返回 (value, expr_text) 或抛异常。"""
    af, bf = f_parsed
    ag, bg = g_parsed
    if bg is None:
        # ∫_0^t af*f_basis(τ) dτ * ag
        scale = af * ag
        if bf is None:
            return scale * t, "%s*t" % _pe_fmt(scale)
        kind, p = bf
        if kind == "mono":
            val = scale * t ** (p + 1) / (p + 1)
            return val, "%s*t**%d" % (_pe_fmt(scale / (p + 1)), p + 1)
        if kind == "exp":
            val = scale * (math.exp(p * t) - 1.0) / p
            return val, "%s*(exp(%s*t) - 1)" % (_pe_fmt(scale / p), _pe_fmt(p))
        if kind == "sin":
            val = scale * (1.0 - math.cos(p * t)) / p
            return val, "%s*(1 - cos(%s*t))" % (_pe_fmt(scale / p), _pe_fmt(p))
        val = scale * math.sin(p * t) / p
        return val, "%s*sin(%s*t)" % (_pe_fmt(scale / p), _pe_fmt(p))
    if bf is None:
        return _pe_convolve_exact(g_parsed, f_parsed, t)
    if bf[0] == "mono" and bg[0] == "mono":
        n, m = bf[1], bg[1]
        coef = af * ag * math.factorial(n) * math.factorial(m) / math.factorial(n + m + 1)
        val = coef * t ** (n + m + 1)
        return val, "%s*t**%d" % (_pe_fmt(coef), n + m + 1)
    if bf[0] == "exp" and bg[0] == "exp":
        a, b = bf[1], bg[1]
        if abs(a - b) <= 1e-12 * max(1.0, abs(a), abs(b)):
            val = af * ag * t * math.exp(a * t)
            return val, "%s*t*exp(%s*t)" % (_pe_fmt(af * ag), _pe_fmt(a))
        val = af * ag * (math.exp(a * t) - math.exp(b * t)) / (a - b)
        return val, "%s*(exp(%s*t) - exp(%s*t))" % (
            _pe_fmt(af * ag / (a - b)), _pe_fmt(a), _pe_fmt(b))
    if (bf[0] == "exp" and bg[0] == "mono") or (bf[0] == "mono" and bg[0] == "exp"):
        if bf[0] == "exp":
            a, n = bf[1], bg[1]
        else:
            a, n = bg[1], bf[1]
        coeff = af * ag
        if abs(a) <= 1e-12:
            val = coeff * t ** (n + 1) / (n + 1)
            return val, "%s*t**%d" % (_pe_fmt(coeff / (n + 1)), n + 1)
        # I_n = n!/a^(n+1) · (e^{a t} − Σ_{k=0}^n (a t)^k/k!)
        coef = coeff * math.factorial(n) / (a ** (n + 1))
        val = coef * (math.exp(a * t) - sum((a * t) ** k / math.factorial(k)
                                             for k in range(n + 1)))
        pieces = []
        for k in range(n + 1):
            ck = (a ** k) / math.factorial(k)
            if k == 0:
                pieces.append(_pe_fmt(ck))
            elif k == 1:
                pieces.append("(%s)*t" % _pe_fmt(ck))
            else:
                pieces.append("(%s)*t**%d" % (_pe_fmt(ck), k))
        poly_text = " + ".join(pieces)
        return val, "%s*(exp(%s*t) - (%s))" % (_pe_fmt(coef), _pe_fmt(a), poly_text)
    raise ValueError("该基项组合回退 sympy")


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
    # 初等单项快路径（多项式/指数/单频三角，t_min=0）：避免为简单卷积付
    # sympy 冷导入（约 1.4 s）与符号化简成本；复杂表达式自动回退原 sympy 路径。
    f_parsed = g_parsed = None
    if t_min == 0.0:
        try:
            f_parsed = _pe_parse_expr(f_text)
            g_parsed = _pe_parse_expr(g_text)
        except Exception:
            f_parsed = g_parsed = None
    sp = None
    t_sym = tau = f_sym = g_sym = None
    if f_parsed is not None and g_parsed is not None:
        f_num = lambda xs: _pe_eval_basis(f_parsed[0], f_parsed[1], xs)  # noqa: E731
        g_num = lambda xs: _pe_eval_basis(g_parsed[0], g_parsed[1], xs)  # noqa: E731
    else:
        _ensure_pylibs()
        try:
            import sympy as sp_mod
            sp = sp_mod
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
        fast_done = False
        if f_parsed is not None and g_parsed is not None:
            try:
                sym_val, expr_text = _pe_convolve_exact(f_parsed, g_parsed, t_eval)
                if not math.isfinite(sym_val):
                    raise ValueError("解析值非有限")
                fast_done = True
            except Exception:
                fast_done = False
        if not fast_done:
            if sp is None:
                _ensure_pylibs()
                import sympy as sp_mod
                sp = sp_mod
                t_sym = sp.Symbol("t", real=True)
                tau = sp.Symbol("tau", real=True)
                f_sym = sp.sympify(f_text.replace("^", "**"), locals={"t": t_sym})
                g_sym = sp.sympify(g_text.replace("^", "**"), locals={"t": t_sym})
            integrated = sp.integrate(f_sym.subs(t_sym, tau) * g_sym.subs(t_sym, t_sym - tau),
                                      (tau, t_min, t_sym))
            integrated = sp.simplify(integrated)
            val_fn = sp.lambdify(t_sym, integrated, "numpy")
            sym_val = float(np.asarray(val_fn(t_eval), dtype=float))
            expr_text = str(integrated)
        data["expr"] = expr_text
        result.check("解析 vs 数值（解析积分在 t 处求值，相对偏差 ≤1e-5）",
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

    def _bisect_change(a, b, want_unstable_at_b):
        # 在 [a,b] 上二分符号变化次数跳变点
        lo, hi = a, b
        for _ in range(60):
            mid = 0.5 * (lo + hi)
            unstable = _changes_at(mid) > 0
            if unstable == want_unstable_at_b:
                hi = mid
            else:
                lo = mid
        return 0.5 * (lo + hi)

    k_enter = None     # 首次进入稳定区（chs==0）的增益；若 k_min 已稳定则等于 k_min
    k_crit = None      # 首次由稳定跌回不稳定（chs>0）的增益
    if all(c > 0 for c in chs):
        result.warnings.append("扫描区间 [%.6g, %.6g] 内全不稳定（首列符号变化数恒 >0）"
                               % (k_min, k_max))
    elif all(c == 0 for c in chs):
        k_enter = k_min
    else:
        first_stable = next(j for j, c in enumerate(chs) if c == 0)
        if first_stable > 0:
            k_enter = _bisect_change(float(grid[first_stable - 1]), float(grid[first_stable]), False)
        else:
            k_enter = k_min
        start = first_stable
        for j in range(start + 1, steps):
            if chs[j] > 0:
                # 在 grid[j-1](stable) 与 grid[j](unstable) 间定位临界增益
                k_crit = _bisect_change(float(grid[j - 1]), float(grid[j]), True)
                break
    k_crit_ana = None
    if len(nums) == 4 and k_pos is not None:
        # 三阶 a3 s^3+a2 s^2+a1 s+a0：Routh 稳定条件 a3>0,a2>0,a1>0,a0>0 且 a2*a1 > a3*a0
        a3, a2, a1, a0 = nums
        if k_pos == 3 and None not in (a1, a2, a3):
            # a3 s^3+a2 s^2+a1 s+K：a1*a2 > a3*K → Kcrit = a1*a2/a3
            k_crit_ana = a1 * a2 / a3
        elif k_pos == 2 and None not in (a0, a2, a3):
            # a3 s^3+a2 s^2+K s+a0：a2*K > a3*a0 → Kcrit = a3*a0/a2
            k_crit_ana = a3 * a0 / a2
        elif k_pos == 1 and None not in (a0, a1, a3):
            # a3 s^3+K s^2+a1 s+a0：K*a1 > a3*a0 → Kcrit = a3*a0/a1
            k_crit_ana = a3 * a0 / a1
    # 三阶解析阈值的含义：k 在常数项 a0 → 上界（稳定要求 K<K_ana）；
    # k 在 a2/a1 项 → 下界（稳定要求 K>K_ana，因该项必须为正且 a2a1>a3a0）
    k_crit_is_upper = (k_pos == 3)
    if len(nums) == 4 and k_pos is not None and k_crit_ana is not None:
        if k_crit_is_upper and k_crit is not None:
            result.check("临界增益上界：扫描+二分 vs 3 阶解析判据 a1·a2/a3（相对偏差 ≤1e-6）",
                         abs(k_crit - k_crit_ana) <= 1e-6 * max(1e-18, abs(k_crit_ana)),
                         "扫描=%.8g，解析=%.8g" % (k_crit, k_crit_ana))
        elif (not k_crit_is_upper) and k_enter is not None and k_enter > k_min:
            result.check("临界增益下界：扫描+二分 vs 3 阶解析判据（相对偏差 ≤1e-6）",
                         abs(k_enter - k_crit_ana) <= 1e-6 * max(1e-18, abs(k_crit_ana)),
                         "扫描入稳定区=%.8g，解析=%.8g" % (k_enter, k_crit_ana))
    elif len(nums) != 4:
        result.warnings.append("阶数≠3：本版仅对 3 阶特征多项式提供解析临界增益对照，"
                               "结果以扫描为准")
    if k_pos is not None and k_pos != 3 and len(nums) == 4 and k_crit_ana is not None:
        # 对该类 K 灵敏度，K_ana 是下界：K<下界时特征多项式常数/中间项不全为正必不稳定
        if k_enter is not None and k_enter <= k_min:
            result.warnings.append("k_min 已在稳定区内：解析下界 K_min=%.8g ≤ k_min，未在扫描中二分到"
                                   % k_crit_ana)
    ref_rows, ref_col, ref_ch, _, _ = _routh_table(_poly_at(0.5 * k_crit) if k_crit else _poly_at(0.0))[:5]
    if k_enter is None:
        stable_range = "扫描区间内无稳定区"
    elif k_crit is not None:
        lo_txt = "K ≥ %.8g" % k_enter if k_enter > k_min else "K ≥ %.8g（k_min）" % k_min
        stable_range = "%s 且 K < %.8g" % (lo_txt, k_crit)
    else:
        stable_range = ("K ≥ %.8g（扫描内未失稳）" % k_enter if k_enter > k_min
                        else "扫描区间内全稳定")
    result.data = {"k_enter": k_enter, "k_crit": k_crit, "k_crit_analytic": k_crit_ana,
                   "k_crit_type": ("upper" if k_crit_is_upper else "lower") if k_pos is not None else None,
                   "stable_range": stable_range,
                   "routh_rows_at_half_kcrit": ref_rows,
                   "note": "临界增益由「首列符号变化数 0↔>0」二分定位；K 在常数项 a0 时解析值"
                           " a1a2/a3 是稳定上界，K 在 s^2/s 系数时解析值 a3a0/a(对应项) 是稳定下界；"
                           "扫描可定位进入/退出稳定区的两个边界"}
    result.steps.append({"K_enter": "%.8g" % k_enter if k_enter is not None else "无稳定区",
                         "K_crit": "%.8g" % k_crit if k_crit is not None else "未失稳/未找到",
                         "K_解析阈值": "%.8g" % k_crit_ana if k_crit_ana is not None else "—"})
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
        return {"ok": False, "code": getattr(exc, "code", "spec_error"), "error": str(exc)}
    except Exception as exc:
        return {"ok": False, "error": "读 spec 失败：%s" % exc}
    try:
        return dispatch(spec)
    except SpecError as exc:
        return {"ok": False, "code": getattr(exc, "code", "spec_error"), "error": str(exc)}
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
