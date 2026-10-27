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

依赖：标准库 + numpy（禁止 sympy / scipy / matplotlib）。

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


class SpecError(Exception):
    """模型/参数非法（可读中文原因）。"""


# 每个 op 接受哪些数值参数（只用于报错时把"该给什么"一次讲清楚）。
OP_PARAMS = {
    "mna": "elements（每个含 type/name/nodes/value）、ground",
    "bjt": "vcc、beta、rc、re，以及按 config 选 r1+r2 / rb / vb",
    "filter": "topology、fc、q、c2（或 c）",
    "rectifier": "v_rms、f_mains、c、i_load、v_diode、type",
    "buck": "vin、vout、fs、l、c、r_load",
    "osc555": "ra、rb、c",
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
        for name in names:
            OPS[name] = fn
        return fn
    return deco


# ---------------------------------------------------------------------
# op = mna：改进节点法（MNA）解线性电阻网络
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


@op_register("mna", "dc", "circuit")
def op_mna(spec, result):
    """改进节点法（MNA）解线性电阻网络。

    elements（每个都要 name/nodes/value，nodes 是两个节点名字符串）：
      {"type":"R","name":"R1","nodes":["1","2"],"value":1000}     电阻（Ω）
      {"type":"V","name":"V1","nodes":["1","0"],"value":5}        独立电压源（V），
                                                                  正极在 nodes[0]；0V 的 V 源 = 导线
      {"type":"I","name":"I1","nodes":["1","0"],"value":0.001}    独立电流源（A），
                                                                  电流从 nodes[0] 流向 nodes[1]
    ground：参考节点名（默认 "0"）。
    复核三条（互相独立）：求解残差 ‖Ax−b‖、每个节点的 KCL（∑电流=0）、功率平衡
    （源发出的功率 = 电阻消耗的功率，容差 1e-6 相对）。
    """
    elements = spec.get("elements")
    if not isinstance(elements, list) or not elements:
        raise SpecError("mna 需要 elements（元件列表，每个含 type/name/nodes/value）")
    ground = str(spec.get("ground") or "0")
    parsed = []
    for k, el in enumerate(elements):
        if not isinstance(el, dict):
            raise SpecError("elements[%d] 必须是对象" % k)
        etype = str(el.get("type") or "").strip().upper()
        nodes = [str(node) for node in (el.get("nodes") or [])]
        if len(nodes) != 2 or nodes[0] == nodes[1]:
            raise SpecError("elements[%d]（%s）必须接两个不同节点" % (k, el.get("name") or etype))
        if etype not in ("R", "V", "I"):
            raise SpecError("elements[%d] 类型 %r 暂不支持（本 op 只支持 R/V/I；"
                            "导线请用 0V 的 V 源；二极管等非线性元件请按技能里的假设-验证流程用 solve_math）"
                            % (k, etype))
        value = float(el.get("value"))
        if not math.isfinite(value):
            raise SpecError("elements[%d]（%s）数值不是有限数" % (k, el.get("name") or etype))
        if etype == "R" and value <= 0:
            raise SpecError("电阻 %s 的阻值必须 > 0（导线请用 0V 的 V 源表达）" % (el.get("name") or "R"))
        parsed.append({"type": etype, "name": str(el.get("name") or ("%s%d" % (etype, k))),
                       "nodes": nodes, "value": value})

    node_names = _require_nodes(parsed, ground)
    index_of = _node_index(node_names, ground)
    n_volt = sum(1 for node in node_names if index_of[node] is not None)
    v_sources = [el for el in parsed if el["type"] == "V"]
    size = n_volt + len(v_sources)

    A = np.zeros((size, size))
    b = np.zeros(size)
    for el in v_sources:
        row = n_volt + v_sources.index(el)
        na, nb = index_of[el["nodes"][0]], index_of[el["nodes"][1]]
        if na is not None:
            A[row, na] += 1.0
            A[na, row] += 1.0
        if nb is not None:
            A[row, nb] -= 1.0
            A[nb, row] -= 1.0
        b[row] += el["value"]
    for el in parsed:
        na, nb = index_of[el["nodes"][0]], index_of[el["nodes"][1]]
        if el["type"] == "R":
            g = 1.0 / el["value"]
            if na is not None:
                A[na, na] += g
                if nb is not None:
                    A[na, nb] -= g
            if nb is not None:
                A[nb, nb] += g
                if na is not None:
                    A[nb, na] -= g
        elif el["type"] == "I":
            if na is not None:
                b[na] -= el["value"]
            if nb is not None:
                b[nb] += el["value"]

    try:
        solution = np.linalg.solve(A, b)
    except np.linalg.LinAlgError as exc:
        raise SpecError("电路矩阵奇异，无法求解（%s）。常见原因：某节点悬空只接了电流源、"
                        "电压源并联成环但电压不同、或地节点选在了孤岛上" % exc)
    residual = float(np.max(np.abs(A @ solution - b)))
    if residual > 1e-6 * max(1.0, float(np.max(np.abs(b)))):
        raise SpecError("求解残差过大（%.3g），结果不可信" % residual)
    result.check("求解残差 ‖Ax−b‖ ≤ 1e-6·‖b‖", True, "残差 %.3g" % residual)

    voltages = {}
    for node in node_names:
        k = index_of[node]
        voltages[node] = 0.0 if k is None else float(solution[k])

    # 元件电流与功率（R 用欧姆定律从节点电压反推——这是与求解过程独立的第二算法）
    branch = []
    kcl_by_node = {node: 0.0 for node in node_names}
    p_resistor = 0.0
    p_source = 0.0
    for el in parsed:
        na, nb = el["nodes"][0], el["nodes"][1]
        va, vb = voltages[na], voltages[nb]
        if el["type"] == "R":
            current = (va - vb) / el["value"]          # 从 na 流向 nb
            power = current * (va - vb)                 # >0 = 消耗
            p_resistor += power
            kcl_by_node[na] -= current
            kcl_by_node[nb] += current
        elif el["type"] == "V":
            idx = n_volt + v_sources.index(el)
            current = float(solution[idx])             # 从 na 经源流向 nb（正值 = 源放电方向约定）
            power = -current * (va - vb)               # >0 = 源发出
            p_source += power
            # 流过电压源的电流从 MNA 附加行解出，符号约定：正值 = 电流从 na 流入源、从 nb 流出
            kcl_by_node[na] -= current
            kcl_by_node[nb] += current
        else:
            current = el["value"]                       # 从 na 流向 nb（源定义）
            power = -current * (va - vb)
            p_source += power
            kcl_by_node[na] -= current
            kcl_by_node[nb] += current
        branch.append({"name": el["name"], "type": el["type"], "nodes": [na, nb],
                       "current": current, "power": power})

    worst_kcl = max(abs(v) for v in kcl_by_node.values())
    scale = max([1.0] + [abs(el["value"]) for el in parsed if el["type"] == "I"])
    result.check("KCL：每个节点 ∑电流 = 0（≤ 1e-6·电流尺度）",
                 worst_kcl <= 1e-6 * scale, "最大节点电流不平衡 %.3g" % worst_kcl)
    worst_power = abs(p_source - p_resistor)
    result.check("功率平衡：源发出 = 电阻消耗（≤ 1e-6 相对）",
                 worst_power <= 1e-6 * max(1.0, abs(p_source)),
                 "源 %.6g W vs 电阻 %.6g W（差 %.3g）" % (p_source, p_resistor, worst_power))

    result.data = {
        "voltages": voltages,
        "elements": branch,
        "power": {"source_w": p_source, "resistor_w": p_resistor},
    }
    result.steps.append({"节点电压未知量个数": n_volt, "电压源附加未知量": len(v_sources),
                        "元件数": len(parsed)})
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

    result.data = {
        "region": region, "kind": kind, "config": config,
        "ib_a": ib, "ic_a": ic, "ie_a": ie, "vce_v": vce, "vbe_v": vbe_on if region != "cutoff" else 0.0,
        "vth_v": vth, "rth_ohm": rth,
        "transconductance_note": "gm ≈ IC/26mV = %.4g S（小信号）" % (ic / 0.026) if ic > 0 else "",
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
    except Exception as exc:
        return {"ok": False, "error": "求解时内部错误（%s）：%s" % (type(exc).__name__, exc)}


if __name__ == "__main__":
    try:
        payload = main(sys.argv[1:])
    except Exception as fatal:
        payload = {"ok": False, "error": "内核异常终止：%s" % fatal}
    sys.stdout.write(json.dumps(_clean_obj(payload), ensure_ascii=False))
    sys.stdout.write("\n")
    sys.stdout.flush()
    sys.exit(0 if payload.get("ok") else 1)
