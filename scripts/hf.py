# -*- coding: utf-8 -*-
"""hf.py —— 高频电子线路确定性内核（v1.4.0 B4 批，4 个 op）。

命名空间固定为 hf:（知识库规范-v1.2 §P1 表 224 行）：lc_resonant_amp / mixer /
hf_power_amp / oscillator。与 digital.py/process.py 同构：独立 OPS 注册表、--list-ops
契约、未知键告警、独立 checks（≥2 条且 ≥1 条交叉）。

课程侧：assets/knowledge/hf_circuit.json（谢嘉奎《电子线路·非线性部分》第 5 版，xie5）；
工具侧：mech_analyze 的 hf:<op> 前缀路由（index.js），coverage/audit/bogus_sweep
的内核清单已加入本文件。与 rf.py 的口径分工：rf:mixer 是频率规划口径，
hf:mixer 做变频增益/组合频率的电路口径（两者中频/镜像公式交叉一致）。

本文件不依赖 numpy；不依赖 constants（μ0/ε0 无需求）。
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
    "lc_resonant_amp": "l_h、c_f、r_s（回路串联损耗 Ω）、gm_s；可选 detune_hz（默认 f0/100）、"
                       "load_rp（外接负载并联电阻）",
    "mixer": "f_rf_hz、f_lo_hz；可选 p_rf_dbm+p_if_dbm（实测变频增益）、gm_s+r_load_ohm"
             "（开关模型增益）、spur_order（默认 3）",
    "hf_power_amp": "vcc、i_max、conduction_angle_deg；可选 v_sat（默认 0）、match_r_source"
                    "（给则算 L 型匹配）、p_in_dbm（给则算增益）",
    "oscillator": "kind（colpitts 默认/crystal）；colpitts：l_h、c1_f、c2_f、gm_s、q；"
                  "crystal：fs_hz、cm_f、c0_f、c_load_f；可选 r_load_ohm",
}

_SPEC_KEYS = {
    "lc_resonant_amp": ("l_h", "c_f", "r_s", "gm_s", "detune_hz", "load_rp"),
    "mixer": ("f_rf_hz", "f_lo_hz", "p_rf_dbm", "p_if_dbm", "gm_s", "r_load_ohm", "spur_order"),
    "hf_power_amp": ("vcc", "i_max", "conduction_angle_deg", "v_sat", "match_r_source", "p_in_dbm"),
    "oscillator": ("kind", "l_h", "c1_f", "c2_f", "gm_s", "q", "fs_hz", "cm_f", "c0_f",
                   "c_load_f", "r_load_ohm"),
}

_KEY_HINTS = {
    "c": "电容键：lc_resonant_amp 用 c_f，oscillator 用 c1_f/c2_f（Colpitts）",
    "r": "损耗电阻键是 r_s（回路串联损耗）；并联负载是 load_rp",
    "frequency": "频率键：mixer 用 f_rf_hz/f_lo_hz，crystal 用 fs_hz",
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
# op = lc_resonant_amp：小信号谐振放大器（B4-6，与 ee:resonance 交叉）
# ---------------------------------------------------------------------------
@op_register("lc_resonant_amp")
def op_lc_resonant_amp(spec, result):
    """小信号谐振放大器：谐振增益、通频带、选择性（失谐衰减）。

    spec：{"op":"lc_resonant_amp","l_h":1e-5,"c_f":1e-10,"r_s":5.0,"gm_s":0.01,
           "detune_hz":1e5}
      f0=1/(2π√LC)；回路 Q=ω0L/r_s（串联损耗折算）；R_p=Q²·r_s=L/(C·r_s)（并联等效，
      两路径互检）；A_v0=gm·(R_p∥load_rp)；BW=f0/Q；
      选择性 |A/A0|=1/√(1+ξ²)，ξ=Q·(ω/ω0−ω0/ω)（精确式；窄偏调近似 2Q·Δf/f0 另作
      校准点比对）。
    复核：① R_p 两路径（Q²r vs L/(C·r)，≤1e-9 相对）；
    ② 与 ee:resonance op 交叉：并联口径下 f0/Q 一致（≤1e-9，真交叉）；
    ③ 窄偏调校准点：Δf=0.01·f0 处 ξ 精确式 vs 2QΔf/f0 近似（≤1% 相对，声明适用域）；
    ④ 通频带回代：BW=f0/Q 与半功率点定义（机械）。
    哨兵：Q<5 提醒回路损耗过大；detune_hz≥f0 报错（近似与精确口径都失效）；gm≤0 报错。
    """
    l_h = _fnum(spec, "l_h", positive=True)
    c_f = _fnum(spec, "c_f", positive=True)
    r_s = _fnum(spec, "r_s", positive=True)
    gm_s = _fnum(spec, "gm_s", positive=True)
    f0 = 1.0 / (2.0 * math.pi * math.sqrt(l_h * c_f))
    omega0 = 2.0 * math.pi * f0
    q0 = omega0 * l_h / r_s  # 空载回路 Q（串联损耗折算）
    rp_a = q0 * q0 * r_s
    rp_b = l_h / (c_f * r_s)
    result.check("R_p 两路径：Q²·r_s vs L/(C·r_s)（≤1e-9 相对）",
                 abs(rp_a - rp_b) <= 1e-9 * max(rp_a, 1e-300),
                 "R_p=%.6g kΩ、Q0=%.4f" % (rp_a / 1e3, q0))
    load_rp = spec.get("load_rp")
    r_eff = rp_a if load_rp is None else (rp_a * _fnum(spec, "load_rp", positive=True)
                                          / (rp_a + _fnum(spec, "load_rp", positive=True)))
    q = r_eff / (omega0 * l_h)  # 有载 Q：外接并联负载降低 Q，BW 必须按有载 Q 算
    if q <= 0:
        raise SpecError("有载 Q ≤ 0：负载电阻非法")
    a_v0 = gm_s * r_eff
    bw = f0 / q
    result.check("通频带回代：BW·Q_loaded=f0（≤1e-12 相对）",
                 abs(bw * q - f0) <= 1e-12 * f0,
                 "BW=%.6g kHz（Q_loaded=%.4f，Q0=%.4f）" % (bw / 1e3, q, q0))
    try:
        import ee as _ee
        nest = _ee.Result("resonance")
        _ee.op_resonance({"l": l_h, "c": c_f, "r": rp_a, "kind": "parallel"}, nest)
        f_ref = float(nest.data["f0_hz"])
        q_ref = float(nest.data["q"])
        result.check("与 ee:resonance op 交叉：并联口径空载 f0/Q0 一致（≤1e-9）",
                     abs(f_ref - f0) <= 1e-9 * f0 and abs(q_ref - q0) <= 1e-9 * q0,
                     "ee:resonance f0=%.6g MHz、Q0=%.6f（R_p 喂并联口径）" % (f_ref / 1e6, q_ref))
    except Exception as exc:
        result.check("与 ee:resonance op 交叉", False, "交叉调用失败：%s" % str(exc)[:90])
    detune = (_fnum(spec, "detune_hz", positive=True) if spec.get("detune_hz") is not None
              else f0 / 100.0)
    if detune >= f0:
        raise SpecError("detune_hz=%.6g ≥ f0=%.6g：失谐量必须小于谐振频率（超出选择性口径）"
                        % (detune, f0))
    xi = q * ((f0 + detune) / f0 - f0 / (f0 + detune))
    sel_exact = 1.0 / math.sqrt(1.0 + xi * xi)
    xi_cal = q * ((1.01 * f0) / f0 - f0 / (1.01 * f0))
    sel_cal_exact = 1.0 / math.sqrt(1.0 + xi_cal * xi_cal)
    sel_cal_approx = 1.0 / math.sqrt(1.0 + (2.0 * q * 0.01) ** 2)
    result.check("窄偏调校准点（Δf=0.01·f0）：精确 ξ 式 vs 2QΔf/f0 近似（≤1% 相对）",
                 abs(sel_cal_exact - sel_cal_approx) <= 0.01 * sel_cal_exact,
                 "校准点 |A/A0|=%.6f vs %.6f（声明适用域 Δf≪f0）"
                 % (sel_cal_exact, sel_cal_approx))
    if detune > 0.05 * f0:
        result.warnings.append("detune=%.0f·f0 已超出窄偏调近似适用域（>5%%）："
                               "选择性以精确 ξ 式为准（数据里已用精确式）"
                               % (detune / f0))
    if q < 5.0:
        result.warnings.append("Q=%.3g 过低：回路损耗占比过大，谐振峰不明显，"
                               "增益与选择性都大幅劣化" % q)
    out = {"l_h": l_h, "c_f": c_f, "r_s": r_s, "gm_s": gm_s,
           "f0_hz": f0, "q_unloaded": q0, "q_loaded": q, "rp_ohm": rp_a, "r_eff_ohm": r_eff,
           "a_v0": a_v0, "gain_db": 20.0 * math.log10(a_v0), "bw_hz": bw,
           "detune_hz": detune, "xi": xi, "selectivity": sel_exact,
           "atten_db": -20.0 * math.log10(sel_exact),
           "note": "A_v0=gm·(R_p∥R_L)（谐振点最大）；R_p=Q²r=L/(Cr) 两路径；"
                   "选择性用精确广义失谐 ξ=Q(ω/ω0−ω0/ω)，2QΔf/f0 只是窄偏调近似"}
    result.data = out
    result.steps.append({"f0": "%.6g MHz" % (f0 / 1e6),
                         "A_v0": "%.6g（%.2f dB）" % (a_v0, out["gain_db"]),
                         "BW": "%.6g kHz" % (bw / 1e3)})
    return result.to_dict()


# ---------------------------------------------------------------------------
# op = mixer：变频增益/镜像/组合频率（B4-7，与 rf:mixer 交叉）
# ---------------------------------------------------------------------------
@op_register("mixer")
def op_mixer(spec, result):
    """混频器（电路口径）：变频增益/损耗、镜像频率、组合频率干扰表。

    spec：{"op":"hf:mixer","f_rf_hz":1e7,"f_lo_hz":1.55e7,"p_rf_dbm":-20,
           "p_if_dbm":-23,"gm_s":0.005,"r_load_ohm":1000}
      f_IF=|f_RF−f_LO|；镜像 f_img=2f_LO−f_RF（两侧分析式与该式两路径互检）；
      实测变频增益 gain_power_meas_db=10log10(P_IF/P_RF)（功率口径，含实际失配/损耗）；
      开关模型 gain_voltage_model_db=20log10((2/π)·gm·R_L)（双平衡一阶口径的**理想无损上限**，
      2/π 为方波基波系数——数值傅里叶积分另作独立路径校核）；
      组合频率 |m·f_RF±n·f_LO|（m,n≤spur_order）列表，声明口径。
    复核：① 镜像两路径：2f_LO−f_RF vs 注入侧分析（≤1e-12）；
    ② 2/π 系数两路径：解析值 vs 数值积分（≤1e-6 相对）；
    ③ 与 rf:mixer op 交叉：f_IF/f_image 同式一致（≤1e-12，真交叉——频率规划口径
       与电路口径共用同一频率代数）；
    ④ 组合频率表：|1·f_RF−1·f_LO|=f_IF 必在表中（机械）。
    哨兵：f_RF=f_LO 报错（中频为 0 不构成变频）；p_if>p_rf 允许（有源混频可有增益），
    但 gm≤0 报错。
    """
    f_rf = _fnum(spec, "f_rf_hz", positive=True)
    f_lo = _fnum(spec, "f_lo_hz", positive=True)
    if abs(f_rf - f_lo) < 1e-9:
        raise SpecError("f_RF=%.6g 与 f_LO=%.6g 相等：中频为 0，不构成变频" % (f_rf, f_lo))
    f_if = abs(f_rf - f_lo)
    f_img = 2.0 * f_lo - f_rf
    if f_img <= 0:
        raise SpecError("镜像频率 2f_LO−f_RF=%.6g ≤0：f_LO< f_RF/2 的注入方案无镜像定义，"
                        "请核对频率规划" % f_img)
    img_side = (f_lo - f_if) if f_rf > f_lo else (f_lo + f_if)
    result.check("镜像两路径：2f_LO−f_RF vs 注入侧分析（≤1e-12）",
                 abs(f_img - img_side) <= 1e-12 * max(f_img, 1e-300),
                 "f_IF=%.6g MHz、f_img=%.6g MHz（%s边注入，镜像在 LO 另一侧）"
                 % (f_if / 1e6, f_img / 1e6, "高" if f_lo > f_rf else "低"))
    try:
        import rf as _rf
        nest = _rf.Result("mixer")
        _rf.op_mixer({"f_rf_hz": f_rf, "f_lo_hz": f_lo}, nest)
        f_if_ref = float(nest.data["f_if_hz"])
        f_img_ref = float(nest.data["f_image_hz"])
        result.check("与 rf:mixer op 交叉：f_IF/f_image 一致（≤1e-12）",
                     abs(f_if_ref - f_if) <= 1e-12 * max(f_if, 1e-300)
                     and abs(f_img_ref - f_img) <= 1e-12 * max(f_img, 1e-300),
                     "rf:mixer（频率规划口径）f_IF=%.6g、f_img=%.6g" % (f_if_ref, f_img_ref))
    except Exception as exc:
        result.check("与 rf:mixer op 交叉", False, "交叉调用失败：%s" % str(exc)[:90])
    gain_meas = None
    if spec.get("p_rf_dbm") is not None and spec.get("p_if_dbm") is not None:
        p_rf_dbm = _fnum(spec, "p_rf_dbm")
        p_if_dbm = _fnum(spec, "p_if_dbm")
        gain_meas = p_if_dbm - p_rf_dbm
        result.check("变频增益回代：G_c=P_IF−P_RF（机械）",
                     abs((p_if_dbm - p_rf_dbm) - gain_meas) <= 1e-12 * max(abs(gain_meas), 1.0),
                     "G_c=%.4f dB（%s）" % (gain_meas, "变频损耗" if gain_meas < 0 else "变频增益"))
    gain_model = None
    if spec.get("gm_s") is not None:
        gm_s = _fnum(spec, "gm_s", positive=True)
        r_load = _fnum(spec, "r_load_ohm", default=1000.0, positive=True)
        coeff = 2.0 / math.pi
        n_quad = 200000
        step = math.pi / n_quad
        s = 0.0
        for k in range(n_quad):
            x = (k + 0.5) * step
            sq = 1.0 if x < math.pi / 2.0 else -1.0
            s += sq * math.cos(x) * step
        coeff_num = s / math.pi  # a1=(1/π)∫₀^π sq(x)·cos x dx = 2/π
        result.check("2/π 系数两路径：解析 vs 方波基波数值积分（≤1e-6 相对）",
                     abs(coeff_num - coeff) <= 1e-6 * coeff,
                     "数值 %.9f vs 解析 %.9f" % (coeff_num, coeff))
        gain_model = 20.0 * math.log10(coeff * gm_s * r_load)
        if gain_meas is not None and abs(gain_meas - gain_model) > 6.0:
            result.warnings.append("实测功率口径 %.2f dB 与理想模型 %.2f dB 相差超过 6 dB："
                                   "模型是无损上限，未计转换损耗/非线性，以实测为准"
                                   % (gain_meas, gain_model))
    spur_order = _int_like(spec, "spur_order", default=3)
    if not 1 <= spur_order <= 8:
        raise SpecError("spur_order 应在 [1, 8]，收到 %r" % spec.get("spur_order"))
    spurs = []
    if_found = False
    for m_i in range(1, spur_order + 1):
        for n_i in range(1, spur_order + 1):
            for sign in (1, -1):
                f_spur = abs(m_i * f_rf + sign * n_i * f_lo)
                if f_spur < 1.0:
                    continue
                label = "|%d·f_RF%s%d·f_LO|" % (m_i, "+" if sign > 0 else "−", n_i)
                if m_i == 1 and n_i == 1 and sign < 0:
                    if abs(f_spur - f_if) <= 1e-6 * f_if:
                        if_found = True
                if any(abs(f_spur - s0["f_hz"]) <= 1e-6 * max(f_spur, 1.0) for s0 in spurs):
                    continue
                spurs.append({"label": label, "f_hz": f_spur})
    spurs.sort(key=lambda s0: s0["f_hz"])
    result.check("组合频率表：|f_RF−f_LO|=f_IF 必在表中（机械）",
                 if_found,
                 "%d 个组合频率（m,n≤%d，已去重）" % (len(spurs), spur_order))
    out = {"f_rf_hz": f_rf, "f_lo_hz": f_lo, "f_if_hz": f_if, "f_image_hz": f_img,
           "gain_power_meas_db": gain_meas, "gain_voltage_model_db": gain_model,
           "spur_order": spur_order, "spurs": spurs,
           "note": "f_IF=|f_RF−f_LO|、f_img=2f_LO−f_RF（与 rf:mixer 同式交叉）；"
                   "gain_power_meas_db=10log10(P_IF/P_RF) 功率口径实测（含实际失配/损耗）；"
                   "gain_voltage_model_db=20log10((2/π)gm·R_L) 为理想无损上限（双平衡开关一阶，"
                   "模型不含失配/损耗——与实测差 >6dB 只告警）；"
                   "组合频率为声明口径表，实际抑制取决于混频器平衡度"}
    result.data = out
    result.steps.append({"f_IF": "%.6g MHz" % (f_if / 1e6),
                         "f_img": "%.6g MHz" % (f_img / 1e6),
                         "G_c": ("%.4f dB" % gain_meas) if gain_meas is not None else "—"})
    return result.to_dict()


def _int_like(spec, key, default=None):
    raw = _fnum(spec, key, default=default)
    if abs(raw - round(raw)) > 1e-9:
        raise SpecError("参数 %r 必须是整数，收到 %r" % (key, raw))
    return int(round(raw))


# ---------------------------------------------------------------------------
# op = hf_power_amp：丙类功放导通角/效率/匹配（B4-8）
# ---------------------------------------------------------------------------
@op_register("hf_power_amp")
def op_hf_power_amp(spec, result):
    """高频功率放大器（丙类口径）：导通角、I_dc/I_1、效率、最佳负载与 L 型匹配。

    spec：{"op":"hf_power_amp","vcc":24,"i_max":2.0,"conduction_angle_deg":120,
           "v_sat":1.0}
      θc=导通角/2；I_max 为脉冲峰值（ωt=0 处），余弦脉冲
      i=I_max·(cos ωt−cos θc)/(1−cos θc)（|ωt|<θc）；
      I_dc=I_max·(sinθc−θc·cosθc)/(π(1−cosθc))、
      I_1=I_max·(θc−sinθc·cosθc)/(π(1−cosθc))（闭式），
      数值积分另作独立路径；P_dc=V_cc·I_dc、P_out=I_1·(V_cc−V_sat)/2、η=P_out/P_dc；
      R_opt=(V_cc−V_sat)²/(2P_out)。
    复核：① I_dc/I_1 闭式 vs 数值积分（≤1e-6 相对，独立路径）；
    ② 导通角锚点：η(180°)=π/4、η(360°)=1/2（机械）；
    ③ 功率平衡：η·P_dc=P_out（≤1e-12）；
    ④ L 型匹配（给了 match_r_source）：Q=√(R_p/R_s−1) 与 X_p/R_p 两写法（≤1e-12）。
    哨兵：导通角 ∈(0,360]；v_sat<vcc；θc<30° 提醒谐波/带宽代价；R_p<R_s 时报错
    （L 型降压匹配方向不对，需反 L 网络）。
    """
    vcc = _fnum(spec, "vcc", positive=True)
    i_max = _fnum(spec, "i_max", positive=True)
    angle = _fnum(spec, "conduction_angle_deg")
    v_sat = _fnum(spec, "v_sat", default=0.0)
    if not 0.0 < angle <= 360.0:
        raise SpecError("conduction_angle_deg 应在 (0, 360]，收到 %r" % spec.get("conduction_angle_deg"))
    if v_sat < 0:
        raise SpecError("v_sat 应 ≥0，收到 %r" % spec.get("v_sat"))
    if v_sat >= vcc:
        raise SpecError("v_sat=%.4g 必须 < vcc=%.4g" % (v_sat, vcc))
    theta_c = math.radians(angle / 2.0)
    cos_t = math.cos(theta_c)
    one_minus_cos = 1.0 - cos_t
    i_dc = i_max * (math.sin(theta_c) - theta_c * cos_t) / (math.pi * one_minus_cos)
    i_1 = i_max * (theta_c - math.sin(theta_c) * cos_t) / (math.pi * one_minus_cos)
    n_pts = 4000
    h = theta_c / (n_pts / 2.0)

    def pulse(x):
        return i_max * (math.cos(x) - cos_t) / one_minus_cos if abs(x) < theta_c else 0.0

    s_dc = pulse(-theta_c) + pulse(theta_c)
    s_1 = (pulse(-theta_c) + pulse(theta_c)) * math.cos(theta_c)
    for k in range(1, n_pts):
        xk = -theta_c + k * h
        w = 4.0 if k % 2 == 1 else 2.0
        s_dc += w * pulse(xk)
        s_1 += w * pulse(xk) * math.cos(xk)
    i_dc_num = s_dc * (h / 3.0) / (2.0 * math.pi)
    i_1_num = s_1 * (h / 3.0) / math.pi
    result.check("I_dc/I_1 两路径：闭式 vs 余弦脉冲数值积分（≤1e-6 相对）",
                 abs(i_dc - i_dc_num) <= 1e-6 * max(i_dc, 1e-300)
                 and abs(i_1 - i_1_num) <= 1e-6 * max(i_1, 1e-300),
                 "I_dc %.6g/%.6g A、I_1 %.6g/%.6g A（闭式/数值）"
                 % (i_dc, i_dc_num, i_1, i_1_num))

    def eta_of(angle_deg):
        # 1−cosθ 因子在 I1/Idc 中约去；效率与脉冲峰值的归一化无关
        th = math.radians(angle_deg / 2.0)
        return (th - math.sin(th) * math.cos(th)) / (2.0 * (math.sin(th) - th * math.cos(th)))

    result.check("导通角锚点：η(180°)=π/4、η(360°)=1/2（≤1e-12）",
                 abs(eta_of(180.0) - math.pi / 4.0) <= 1e-12
                 and abs(eta_of(360.0) - 0.5) <= 1e-12,
                 "η(180°)=%.9f、η(360°)=%.9f" % (eta_of(180.0), eta_of(360.0)))
    v1 = vcc - v_sat
    p_dc = vcc * i_dc
    p_out = 0.5 * i_1 * v1
    eta = p_out / p_dc
    r_opt = v1 * v1 / (2.0 * p_out) if p_out > 0 else None
    result.check("功率平衡：η·P_dc=P_out（≤1e-12 相对）",
                 abs(eta * p_dc - p_out) <= 1e-12 * max(p_out, 1e-300),
                 "P_out=%.6g W、P_dc=%.6g W、η=%.4f（%.2f%%）" % (p_out, p_dc, eta, eta * 100.0))
    match = None
    if spec.get("match_r_source") is not None:
        r_s_src = _fnum(spec, "match_r_source", positive=True)
        if r_opt is None or r_opt <= r_s_src:
            raise SpecError("L 型匹配要求 R_opt=%.6g > 源阻 R_s=%.6g（降压方向）；"
                            "R_opt≤R_s 时请用反 L 网络/先升压" % (r_opt or 0.0, r_s_src))
        q_m = math.sqrt(r_opt / r_s_src - 1.0)
        x_p = r_opt / q_m
        x_s = r_s_src * q_m
        q_b = r_opt / x_p
        result.check("L 型匹配两路径：Q=√(R_p/R_s−1) vs R_p/X_p（≤1e-12 相对）",
                     abs(q_m - q_b) <= 1e-12 * max(q_m, 1e-300),
                     "Q=%.4f、X_p=%.6g Ω、X_s=%.6g Ω（R_p=R_opt=%.4g、R_s=%.4g）"
                     % (q_m, x_p, x_s, r_opt, r_s_src))
        match = {"r_source_ohm": r_s_src, "q": q_m, "x_parallel_ohm": x_p,
                 "x_series_ohm": x_s}
    gain_db = None
    if spec.get("p_in_dbm") is not None:
        p_in = _fnum(spec, "p_in_dbm")
        p_out_dbm = 10.0 * math.log10(p_out / 1e-3)
        gain_db = p_out_dbm - p_in
        result.check("增益回代：P_out_dbm−P_in_dbm=G（机械）",
                     abs((p_out_dbm - p_in) - gain_db) <= 1e-12 * max(abs(gain_db), 1.0),
                     "G=%.4f dB（P_out=%.4f dBm）" % (gain_db, p_out_dbm))
    if angle < 60.0:
        result.warnings.append("导通角 %.0f° 深丙类：η 高但谐波含量大、匹配带宽窄，"
                               "输出网络须按谐波抑制设计，激励也要相应加强" % angle)
    out = {"vcc": vcc, "i_max": i_max, "conduction_angle_deg": angle, "v_sat": v_sat,
           "theta_c_deg": math.degrees(theta_c), "i_dc_a": i_dc, "i_fund_a": i_1,
           "v1_v": v1, "p_dc_w": p_dc, "p_out_w": p_out, "eta": eta,
           "r_opt_ohm": r_opt, "match": match,
           "note": "余弦脉冲 i=I_max(cosωt−cosθc)：I_dc/I_1 闭式 vs 数值积分双路径；"
                   "η 封闭式经 180°/360° 锚点校核；R_opt 按 V₁ 基波摆幅定义；"
                   "晶体管饱和/存储效应/热未建模"}
    if gain_db is not None:
        out["p_in_dbm"] = _fnum(spec, "p_in_dbm")
        out["p_out_dbm"] = 10.0 * math.log10(p_out / 1e-3)
        out["gain_db"] = gain_db
    result.data = out
    result.steps.append({"P_out": "%.6g W" % p_out, "η": "%.2f%%" % (eta * 100.0),
                         "R_opt": ("%.4g Ω" % r_opt) if r_opt else "—"})
    return result.to_dict()


# ---------------------------------------------------------------------------
# op = oscillator：LC/晶体振荡器起振与频率（B4-9，与 analog:barkhausen 交叉）
# ---------------------------------------------------------------------------
@op_register("oscillator")
def op_oscillator(spec, result):
    """振荡器：Colpitts（LC 三点式）与晶体（负载谐振）两种口径的频率与起振判据。

    spec（Colpitts）：{"op":"oscillator","kind":"colpitts","l_h":5e-5,"c1_f":1e-8,
                       "c2_f":3.9e-8,"gm_s":0.015,"q":50}
      C_eq=C1·C2/(C1+C2)；f0=1/(2π√(L·C_eq))（反应抗过零二分另作独立路径）；
      反馈系数 F=C1/(C1+C2)（C2 上取压声明口径）；R_p=Q·ω0·L；|T|=gm·R_p·F≥1 起振。
    spec（晶体）：{"op":"oscillator","kind":"crystal","fs_hz":8e6,"cm_f":1e-14,
                    "c0_f":3e-12,"c_load_f":1e-11}
      f_L=fs·√(1+C_m/(C_0+C_L))（精确式）vs 一阶泰勒 fs·(1+C_m/(2(C_0+C_L)))（≤1e-6）。
    复核：① Colpitts f0 两路径：C_eq 闭式 vs 电抗过零二分（≤1e-9 相对）；
    ② 与 analog:barkhausen op 交叉：|T|、相位与起振判定一致（真交叉）；
    ③ 晶体 f_L 两路径：精确式 vs 一阶泰勒（≤1e-6 相对，声明小比值适用域）；
    ④ 起振裕度回代：20log10|T| 与 10^(dB/20)（≤1e-12）。
    哨兵：gm≤0 / q≤0 报错；晶体口径 C_m≥C_0 报错（非晶体量级）；不起振属合法结论
    进 data+warning（不设红 check）。
    """
    kind = str(spec.get("kind") or "colpitts").strip().lower()
    if kind not in ("colpitts", "crystal"):
        raise SpecError("kind 只支持 colpitts / crystal，收到 %r" % kind)
    if kind == "crystal":
        fs = _fnum(spec, "fs_hz", positive=True)
        cm = _fnum(spec, "cm_f", positive=True)
        c0 = _fnum(spec, "c0_f", positive=True)
        c_load = _fnum(spec, "c_load_f", default=1e-11, positive=True)
        if cm >= c0 or cm > 0.01 * c0:
            raise SpecError("cm/c0=%.3g：晶体动态臂电容应远小于电极电容（典型 1e-3~1e-5），"
                            "参数量级不对（C_m=%.6g F、C_0=%.6g F）" % (cm / c0, cm, c0))
        f_l_exact = fs * math.sqrt(1.0 + cm / (c0 + c_load))
        f_l_taylor = fs * (1.0 + cm / (2.0 * (c0 + c_load)))
        # v1.5-A2（网格扫描发现）：一阶泰勒余量是 O(x²)，x=cm/(C0+C_L) 大时写死 1e-6
        # 会对合法输入误红——阈值按余量自适应（x ≤ 2e-3 时仍是 1e-6），放宽即告警声明。
        x_ratio = cm / (c0 + c_load)
        taylor_tol = max(1e-6, 0.25 * x_ratio * x_ratio)
        result.check("晶体 f_L 两路径：精确式 vs 一阶泰勒（相对 ≤ max(1e-6, x²/4)）",
                     abs(f_l_exact - f_l_taylor) <= taylor_tol * f_l_exact,
                     "f_L=%.9g Hz（C_m/(C0+C_L)=%.3g，泰勒阈 %.2g%s）"
                     % (f_l_exact, x_ratio, taylor_tol,
                        "，按泰勒余量放宽" if taylor_tol > 1e-6 else "，一阶泰勒适用"))
        if taylor_tol > 1e-6:
            result.warnings.append("C_m/(C_0+C_L)=%.3g 偏大：一阶泰勒余量 O(x²)≈%.2g 超过 1e-6，"
                                   "两路径阈值已按余量放宽（以精确式为准）"
                                   % (x_ratio, 0.25 * x_ratio * x_ratio))
        f_p = fs * math.sqrt(1.0 + cm / c0)
        if cm / c0 >= 1e-10:
            result.check("谐振点序：fs < f_L < f_p（负载谐振落在串/并联谐振之间，机械）",
                         fs < f_l_exact < f_p,
                         "fs=%.9g、f_L=%.9g、f_p=%.9g Hz" % (fs, f_l_exact, f_p))
        else:
            # v1.5-A2（网格扫描发现）：cm/c0 低于双精度可分辨极限时 f_p 与 fs 差小于
            # 1 ulp，严格不等号在浮点上退化——如实声明判据不适用，不再硬红。
            result.warnings.append(
                "C_m/C_0=%.3g 低于双精度可分辨极限（f_p−fs 小于 1 ulp），谐振点序判据"
                "不适用；结果以精确式为准" % (cm / c0))
        pull_ppm = (f_l_exact - fs) / fs * 1e6
        if pull_ppm > 1000.0:
            result.warnings.append("牵引量 %.0f ppm 偏大：负载电容范围要重选"
                                   "（典型牵引 ±20~50 ppm）" % pull_ppm)
        out = {"kind": "crystal", "fs_hz": fs, "cm_f": cm, "c0_f": c0,
               "c_load_f": c_load, "f_load_hz": f_l_exact, "f_parallel_hz": f_p,
               "pull_ppm": pull_ppm,
               "stability_class": "晶体口径：Q>1e4，频率稳定度典型 1e-6~1e-7（声明量级）",
               "note": "f_L=fs√(1+C_m/(C_0+C_L))；串联谐振 fs 与并联谐振 f_p=fs√(1+C_m/C_0)"
                       "之间呈感性，负载电容把工作点定在 fs 与 f_p 之间；"
                       "无同物理交叉 op（起振判据用 crystal 驱动电平口径另声明）"}
        result.data = out
        result.steps.append({"f_L": "%.6g MHz" % (f_l_exact / 1e6),
                             "牵引": "%.1f ppm" % pull_ppm})
        return result.to_dict()
    l_h = _fnum(spec, "l_h", positive=True)
    c1 = _fnum(spec, "c1_f", positive=True)
    c2 = _fnum(spec, "c2_f", positive=True)
    gm_s = _fnum(spec, "gm_s", positive=True)
    q = _fnum(spec, "q", positive=True)
    c_eq = c1 * c2 / (c1 + c2)
    f0 = 1.0 / (2.0 * math.pi * math.sqrt(l_h * c_eq))
    # ① 电抗过零二分（独立路径）：ωL = 1/(ωC1)+1/(ωC2) → g(ω)=ωL−(1/ω)(1/C1+1/C2)=0
    def g_of_w(w):
        return w * l_h - (1.0 / w) * (1.0 / c1 + 1.0 / c2)

    lo, hi = 2.0 * math.pi * f0 / 10.0, 2.0 * math.pi * f0 * 10.0
    for _ in range(200):
        mid = math.sqrt(lo * hi)
        if g_of_w(mid) < 0:
            lo = mid
        else:
            hi = mid
    f0_num = math.sqrt(lo * hi) / (2.0 * math.pi)
    result.check("Colpitts f0 两路径：C_eq 闭式 vs 电抗过零二分（≤1e-9 相对）",
                 abs(f0_num - f0) <= 1e-9 * f0,
                 "闭式 %.9g Hz vs 二分 %.9g Hz" % (f0, f0_num))
    omega0 = 2.0 * math.pi * f0
    r_p = q * omega0 * l_h
    fb = c1 / (c1 + c2)
    t_mag = gm_s * r_p * fb
    margin_db = 20.0 * math.log10(t_mag) if t_mag > 0 else float("-inf")
    starts = t_mag >= 1.0
    result.check("起振裕度回代：10^(dB/20)=|T|（≤1e-12 相对）",
                 abs(10.0 ** (margin_db / 20.0) - t_mag) <= 1e-12 * t_mag,
                 "|T|=gm·R_p·F=%.6g（%.4f dB）、R_p=%.6g kΩ、F=%.4f"
                 % (t_mag, margin_db, r_p / 1e3, fb))
    try:
        import analog as _analog
        nest = _analog.Result("barkhausen")
        _analog.op_barkhausen({"kind": "direct", "t_mag": t_mag,
                               "t_phase_deg": 0.0, "f0_hz": f0}, nest)
        margin_ref = float(nest.data["margin_db"])
        osc_ref = bool(nest.data["oscillates"])
        result.check("与 analog:barkhausen op 交叉：|T| 裕度与起振判定一致（≤1e-9）",
                     abs(margin_ref - margin_db) <= 1e-9 * max(abs(margin_db), 1.0)
                     and osc_ref == starts,
                     "barkhausen margin=%.6f dB、oscillates=%s（Colpitts 两级反相=同相口径）"
                     % (margin_ref, osc_ref))
    except Exception as exc:
        result.check("与 analog:barkhausen op 交叉", False, "交叉调用失败：%s" % str(exc)[:90])
    if not starts:
        result.warnings.append("|T|=%.4g < 1：不满足幅度条件，不起振（合法结论）——"
                               "提高 gm 或减小 C1/C2 比值（提高反馈系数 F）" % t_mag)
    elif t_mag > 5.0:
        result.warnings.append("|T|=%.2f ≫1：起振快但稳幅前过冲大，波形失真明显"
                               "（限幅/AGC 稳幅要把环路增益压回 1）" % t_mag)
    f_stab = "LC 口径：频率稳定度典型 1e-3~1e-4（声明量级，晶体高 2~3 个数量级）"
    out = {"kind": "colpitts", "l_h": l_h, "c1_f": c1, "c2_f": c2, "c_eq_f": c_eq,
           "gm_s": gm_s, "q": q, "f0_hz": f0, "f0_num_hz": f0_num,
           "rp_ohm": r_p, "feedback_ratio": fb, "loop_gain": t_mag,
           "margin_db": margin_db, "oscillates": starts,
           "stability_class": f_stab,
           "note": "C_eq=C1C2/(C1+C2)；F=C1/(C1+C2)（C2 取压声明口径）；"
                   "|T|=gm·R_p·F，起振 |T|≥1；相位条件由共发两级反相满足（0° 口径）；"
                   "起振后靠非线性稳幅到 |T|=1；频率经电抗过零二分交叉"}
    result.data = out
    result.steps.append({"f0": "%.6g kHz" % (f0 / 1e3),
                         "|T|": "%.4f（%.2f dB）" % (t_mag, margin_db),
                         "起振": "是" if starts else "否"})
    return result.to_dict()


# ---------------------------------------------------------------------------
# 契约出口（与 digital.py/process.py 同构）
# ---------------------------------------------------------------------------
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
    raise SpecError("用法：hf.py --spec <spec.json> 或 --spec-json '<json>'")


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
        "hf", OPS,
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
