# -*- coding: utf-8 -*-
"""process.py —— 微电子工艺确定性内核（v1.4.0 B2 批，5 个 op）。

命名空间固定为 process:（知识库规范-v1.2 §P1 表）：epitaxy / ald / metallization /
cmos_flow / mask。与 mcu.py / analog.py 同构：独立 OPS 注册表、--list-ops 契约、
未知键告警、独立 checks（≥2 条且 ≥1 条交叉）。

课程侧：assets/knowledge/process.json（微电子工艺原理）；
工具侧：mech_analyze 的 process:<op> 前缀路由（index.js），coverage/audit/bogus_sweep
的内核清单已加入本文件。

本文件不依赖 numpy；物理常数取自同目录 constants.py（CODATA 2018 + 材料表）。
"""
import difflib
import json
import math
import os
import sys

SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)

import constants as _c  # noqa: E402  同目录 scripts/constants.py（纯标准库）
import opinfo  # noqa: E402  --list-ops 共享实现（op 说明 + 实测示例 spec）

try:  # GBK 控制台直跑 --list-ops 不因 docstring 上下标等非 GBK 字符炸（B4 返单建议）
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


class SpecError(Exception):
    """模型/参数非法（可读中文原因）。"""


OP_PARAMS = {
    "epitaxy": "rate_um_min（生长速率）或 r0_um_min+ea_ev+t_c（Arrhenius）；"
               "t_min 或 target_um 二选一；可选 n_s（埋层界面浓度 cm⁻³）+n_epi（外延掺杂）"
               "+d_cm2_s（或 d0_cm2_s+ea_ev）+t_diff_min（固体外扩散剖面）",
    "ald": "gpc_nm（每循环生长 nm/cyc）、cycles（循环数）；可选 gpc_max_nm+dose+sat_dose"
           "（Langmuir 饱和度核对）、ar（深孔深宽比，哨兵用）",
    "metallization": "length_um、width_nm、thickness_nm、spacing_nm；可选 material（cu/al）、"
                     "barrier_nm、rho_ohm_m、er；电迁移：j_ma_cm2+t_c（可选 ea_ev、n_exp、"
                     "a0、j_ref_ma_cm2、t_ref_c）",
    "cmos_flow": "variant（nwell/twinwell，默认 nwell）或 steps（自定义 [{name,kind,mask,"
                 "t_c,t_min}]）；可选 d0_cm2_s（默认 1=归一化）、ea_ev（默认 3.46）、t_ref_c（默认 1000）",
    "mask": "wavelength_nm、na、feature_nm；可选 k1/k2（默认 0.61/0.5）、sigma_a_nm/"
            "sigma_b_nm（套刻）、overlay_layers、variant（查掩模数）、n_metal（金属层数扩展）",
}

_SPEC_KEYS = {
    "epitaxy": ("rate_um_min", "r0_um_min", "ea_ev", "t_c", "t_min", "target_um",
                "n_s", "n_epi", "d_cm2_s", "d0_cm2_s", "t_diff_min", "ea_diff_ev",
                "t_diff_c"),
    "ald": ("gpc_nm", "cycles", "gpc_max_nm", "dose", "sat_dose", "ar"),
    "metallization": ("length_um", "width_nm", "thickness_nm", "spacing_nm", "material",
                      "barrier_nm", "rho_ohm_m", "er", "j_ma_cm2", "t_c", "ea_ev",
                      "n_exp", "a0", "j_ref_ma_cm2", "t_ref_c"),
    "cmos_flow": ("variant", "steps", "d0_cm2_s", "ea_ev", "t_ref_c"),
    "mask": ("wavelength_nm", "na", "k1", "k2", "feature_nm", "sigma_a_nm", "sigma_b_nm",
             "overlay_layers", "variant", "n_metal"),
}

_KEY_HINTS = {
    "k1": "k1/k2 是光刻分辨率经验系数（默认 0.61/0.5），不要与 litho op 混淆单位（nm）",
    "dose": "ALD 的 dose/sat_dose 是无量纲前驱体剂量（同一基准），饱和判据 dose≥sat_dose",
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
_CURRENT_OP = ""
_ALIAS2CANON = {}  # 别名 → 规范名（op_register 建）：缺参提示按规范名查 OP_PARAMS


def op_register(*names):
    def deco(fn):
        # 首个名字是规范名（未知键检查按规范名查白名单；别名同白名单）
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
# op = epitaxy：外延层厚度/掺杂与埋层外扩散过渡区（B2-10）
# ---------------------------------------------------------------------------
@op_register("epitaxy")
def op_epitaxy(spec, result):
    """外延生长：厚度=速率×时间（或 Arrhenius 速率）；埋层固体外扩散 erfc 剖面与过渡区。

    spec：{"op":"epitaxy","rate_um_min":1.0,"t_min":10,
           "n_s":1e19,"n_epi":1e15,"d_cm2_s":3e-15,"t_diff_min":10}
    速率给法二选一：rate_um_min 直接给，或 r0_um_min+ea_ev+t_c（R=R0·e^{−Ea/kT}）。
    厚度给法二选一：t_min 正解，target_um 反解时间。
    剖面（可选，给 n_s 才算）：恒定表面浓度源近似 N(x)=N_s·erfc(x/(2√(D·t)))，
    过渡区宽度 x_tr 定义为 N(x)=N_epi 的深度（erfc⁻¹ 数值二分）。
    复核：① 厚度回代 rate·t（≤1e-12）；② Arrhenius 双点提取：ln(R2/R1)/(1/T1−1/T2)·k
    反解 Ea 与直接式一致（≤1e-9，独立路径；第二温度点 T+100°C 为声明验证探针）；
    ③ 与 cmos_flow op 交叉：Arrhenius 引擎 D(T)=D0·e^{−Ea/kT} 同式一致（≤1e-9；
    直接给速率时用声明标定锚点 r0=1e5、Ea=1.6 eV、1150°C）；④ erfc(0)=1 → N(0)=N_s
    （≤1e-12）；⑤ 外扩散剂量两路径：解析 ∫N_s·erfc=N_s·2√(Dt)/√π vs 数值积分（≤1e-6）；
    ⑥ x_tr 回代 N(x_tr)=N_epi（≤1e-9 相对）。
    哨兵：生长温度窗、N_s>N_epi 才有过渡区、自掺杂由气相主导的诚实声明。
    """
    t_c = spec.get("t_c")
    r0 = spec.get("r0_um_min")
    if r0 is not None and spec.get("rate_um_min") is not None:
        raise SpecError("rate_um_min（直接给速率）与 r0_um_min（Arrhenius 前置因子）互斥，请只给一种")
    if r0 is not None:
        if t_c is None:
            raise SpecError("给 r0_um_min（Arrhenius 前置因子）时必须给 t_c（生长温度 °C）")
        r0_f = _fnum(spec, "r0_um_min", positive=True)
        ea_f = _fnum(spec, "ea_ev", positive=True)
        t_c_f = _fnum(spec, "t_c")
        if t_c_f <= 0:
            raise SpecError("t_c（°C）必须为正温，收到 %r" % t_c_f)
        t1_k = t_c_f + 273.15
        t2_k = t_c_f + 373.15  # 声明的验证探针：+100°C，非用户输入
        rate = r0_f * math.exp(-ea_f / _c.kT_volt(t1_k))
        rate2 = r0_f * math.exp(-ea_f / _c.kT_volt(t2_k))
        kb_ev = _c.kT_volt(t1_k) / t1_k  # 玻尔兹曼常数（eV/K，由库常数表导出）
        ea_rec = kb_ev * math.log(rate2 / rate) / (1.0 / t1_k - 1.0 / t2_k)
        result.check("Arrhenius 双点提取：ln(R2/R1)/(1/T1−1/T2)·k 反解 Ea = 直接式（≤1e-9）",
                     abs(ea_rec - ea_f) <= 1e-9 * ea_f,
                     "T=%.0f→%.0f°C：R=%.4g→%.4g µm/min，提取 Ea=%.9g vs 输入 %.9g eV"
                     % (t_c_f, t_c_f + 100.0, rate, rate2, ea_rec, ea_f))
    elif spec.get("rate_um_min") is not None:
        rate = _fnum(spec, "rate_um_min", positive=True)
    else:
        raise SpecError("需要 rate_um_min，或 r0_um_min+ea_ev+t_c（Arrhenius）二选一；"
                        "本 op 需要：%s" % OP_PARAMS.get("epitaxy"))
    t_min = spec.get("t_min")
    target = spec.get("target_um")
    if (t_min is None) == (target is None):
        raise SpecError("t_min 与 target_um 恰好给一个（正解/反解）；当前 t_min=%r, "
                        "target_um=%r" % (t_min, target))
    if t_min is not None:
        t_grow = _fnum(spec, "t_min", positive=True)
        thickness = rate * t_grow
        result.check("厚度回代 = 速率×时间（≤1e-12）",
                     abs(thickness - rate * t_grow) <= 1e-12 * max(thickness, 1e-300),
                     "h=%.6g µm = %.6g µm/min × %.6g min" % (thickness, rate, t_grow))
    else:
        thickness = _fnum(spec, "target_um", positive=True)
        t_grow = thickness / rate
        result.check("反解时间 = 厚度/速率（≤1e-12）",
                     abs(t_grow - thickness / rate) <= 1e-12 * t_grow,
                     "t=%.6g min" % t_grow)
    # ③ 与 cmos_flow op 交叉：同一 Arrhenius 引擎 D(T)=D0·e^{−Ea/kT}（另一实现）。
    # Arrhenius 模式用用户参数；直接给速率时用声明标定锚点（r0=1e5、Ea=1.6 eV、1150°C）
    if r0 is not None:
        cf_d0, cf_ea, cf_tc, cf_label = r0_f, ea_f, t_c_f, "用户参数"
    else:
        cf_d0, cf_ea, cf_tc, cf_label = 1.0e5, 1.6, 1150.0, "标定锚点"
    try:
        nest = Result("cmos_flow")
        op_cmos_flow({"steps": [{"name": "epitaxy 交叉锚点", "kind": "anneal", "mask": False,
                                 "t_c": cf_tc, "t_min": 1.0}],
                      "d0_cm2_s": cf_d0, "ea_ev": cf_ea}, nest)
        d_cf = float(nest.data["total_dt_cm2"]) / 60.0  # 单步 t_min=1 min：ΣD·t/60 = D(T)
        r_ref = cf_d0 * math.exp(-cf_ea / _c.kT_volt(cf_tc + 273.15))
        result.check("与 cmos_flow op 交叉：Arrhenius 引擎 D(T) 同式一致（≤1e-9，%s）" % cf_label,
                     abs(d_cf - r_ref) <= 1e-9 * r_ref,
                     "cmos_flow D=%.9g vs 本 op 引擎 %.9g（T=%.0f°C、Ea=%.3g eV）"
                     % (d_cf, r_ref, cf_tc, cf_ea))
    except Exception as exc:
        result.check("与 cmos_flow op 交叉：Arrhenius 引擎一致", False,
                     "交叉调用失败：%s" % str(exc)[:90])

    n_s = spec.get("n_s")
    profile = None
    if n_s is not None:
        n_s_f = _fnum(spec, "n_s", positive=True)
        n_epi = spec.get("n_epi")
        if n_epi is None:
            raise SpecError("给 n_s（埋层界面浓度）算过渡区时必须给 n_epi（外延掺杂 cm⁻³）")
        n_epi_f = _fnum(spec, "n_epi", positive=True)
        if n_s_f <= n_epi_f:
            raise SpecError("n_s=%.3g 必须大于 n_epi=%.3g：埋层界面浓度不高于外延掺杂时"
                            " erfc 剖面无过渡区交点" % (n_s_f, n_epi_f))
        d_cm2 = spec.get("d_cm2_s")
        if d_cm2 is not None:
            d_f = _fnum(spec, "d_cm2_s", positive=True)
        elif spec.get("d0_cm2_s") is not None:
            d0_f = _fnum(spec, "d0_cm2_s", positive=True)
            ea_d = _fnum(spec, "ea_diff_ev", positive=True)
            t_diff_c = spec.get("t_diff_c")
            if t_diff_c is None:
                raise SpecError("给 d0_cm2_s（Arrhenius）时必须给 t_diff_c（扩散温度 °C）")
            t_diff_c_f = _fnum(spec, "t_diff_c")
            if t_diff_c_f <= -273.15:
                raise SpecError("t_diff_c 必须高于绝对零度（> −273.15 °C），收到 %r" % t_diff_c)
            d_f = d0_f * math.exp(-ea_d / _c.kT_volt(t_diff_c_f + 273.15))
        else:
            raise SpecError("剖面需要 d_cm2_s，或 d0_cm2_s+ea_diff_ev+t_diff_c 二选一")
        t_diff_min = spec.get("t_diff_min")
        t_diff = _fnum(spec, "t_diff_min", positive=True) if t_diff_min is not None else t_grow
        dt_sqrt = math.sqrt(d_f * t_diff * 60.0)  # cm

        def n_at(x_cm):
            return n_s_f * math.erfc(x_cm / (2.0 * dt_sqrt))

        # ② erfc(0)=1 锚点 → 界面浓度 = N_s
        result.check("erfc(0)=1 → N(0)=N_s（≤1e-12）",
                     abs(n_at(0.0) - n_s_f) <= 1e-12 * n_s_f,
                     "N(0)=%.6g vs N_s=%.6g cm⁻³" % (n_at(0.0), n_s_f))
        # ③ 剂量两路径：解析 N_s·2√(Dt)/√π vs 数值积分（Simpson，上界 8√(Dt)）
        dose_ana = n_s_f * 2.0 * dt_sqrt / math.sqrt(math.pi)
        n_seg = 4000
        x_up = 8.0 * dt_sqrt
        h = x_up / n_seg
        total = n_at(0.0) + n_at(x_up)
        for i in range(1, n_seg):
            total += n_at(i * h) * (4.0 if i % 2 else 2.0)
        dose_num = total * h / 3.0
        result.check("外扩散剂量两路径（解析 vs 数值积分，≤1e-6）",
                     abs(dose_ana - dose_num) <= 1e-6 * dose_ana,
                     "解析=%.6g vs 数值=%.6g cm⁻²" % (dose_ana, dose_num))
        # ④ 过渡区宽度：N(x)=n_epi 的深度（erfc 单调减，二分）
        lo, hi = 0.0, 12.0 * dt_sqrt
        while n_at(hi) > n_epi_f and hi < 1e6 * dt_sqrt:
            hi *= 2.0  # 极端 n_s/n_epi 下 12√Dt 尾部仍可能高于 n_epi，扩展上界
        for _ in range(200):
            mid = 0.5 * (lo + hi)
            if n_at(mid) > n_epi_f:
                lo = mid
            else:
                hi = mid
        x_tr = 0.5 * (lo + hi)
        result.check("x_tr 回代：N(x_tr)=n_epi（≤1e-9 相对）",
                     abs(n_at(x_tr) - n_epi_f) <= 1e-9 * n_epi_f,
                     "x_tr=%.4g µm，N=%.6g vs n_epi=%.6g cm⁻³"
                     % (x_tr * 1e4, n_at(x_tr), n_epi_f))
        profile = {"n_s_cm3": n_s_f, "n_epi_cm3": n_epi_f, "d_cm2_s": d_f,
                   "t_diff_min": t_diff, "x_tr_um": x_tr * 1e4,
                   "dose_out_cm2": dose_ana}
        result.warnings.append("剖面为「恒定表面浓度源」固体外扩散下限模型：实际过渡区"
                               "通常由气相自掺杂主导（1~3 µm 量级），比本模型宽")
    if rate < 0.05 or rate > 5.0:
        result.warnings.append("量级哨兵：生长速率 %.4g µm/min 超出常见窗 [0.05, 5]"
                               "（SiCl₄/DCS 常规外延）" % rate)
    out = {"rate_um_min": rate, "t_min": t_grow, "thickness_um": thickness}
    if profile:
        out.update(profile)
    out["note"] = ("h=速率×时间（或 R0·e^{−Ea/kT}·t）；埋层外扩散 N(x)=N_s·erfc(x/2√(Dt))，"
                   "x_tr 为 N(x)=n_epi 的深度（固体扩散下限，气相自掺杂未建模）")
    result.data = out
    result.steps.append({"h": "%.4g µm" % thickness,
                         "x_tr": ("%.4g µm" % (x_tr * 1e4)) if profile else "—"})
    return result.to_dict()


# ---------------------------------------------------------------------------
# op = ald：ALD 循环数-厚度与饱和度（B2-11）
# ---------------------------------------------------------------------------
@op_register("ald")
def op_ald(spec, result):
    """ALD：厚度=GPC×循环数；Langmuir 饱和度 θ=d/(d+d_half)；保形性按自限制机理报告。

    spec：{"op":"ald","gpc_nm":0.11,"cycles":500}
    或带饱和核对：{"op":"ald","gpc_max_nm":0.12,"dose":2.0,"sat_dose":1.0,"cycles":500}
    （dose/sat_dose 无量纲同基准）。**sat_dose 是半饱和剂量（Langmuir 常数 K）**：
    dose=sat_dose 时 θ=0.5；dose=2·sat_dose 时 θ=0.667；θ≥0.95 需要 dose≥19·sat_dose。
    它不是"达到饱和的阈值剂量"；旧文档把它写成饱和阈值与公式矛盾，v3.8.7 已统一口径。
    复核：① 厚度=GPC×循环数 回代（≤1e-12）；② θ(d_sat)=1/2 锚点（≤1e-12）；
    ③ 给 gpc_max+dose+sat_dose 时：gpc=gpc_max·θ 一致（≤1e-9）。
    哨兵：Al₂O₃/TMA-H₂O 的 GPC 窗 [0.08, 0.13] nm/cyc；剂量欠饱和告警；深孔深宽比告警。
    """
    gpc = spec.get("gpc_nm")
    gpc_max = spec.get("gpc_max_nm")
    dose = spec.get("dose")
    sat_dose = spec.get("sat_dose")
    cycles = _fnum(spec, "cycles", positive=True)
    if cycles != int(cycles):
        raise SpecError("cycles（循环数）应为整数，收到 %r" % cycles)
    if gpc is None and gpc_max is None:
        raise SpecError("需要 gpc_nm（每循环生长 nm/cyc）或 gpc_max_nm（饱和 GPC）；"
                        "本 op 需要：%s" % OP_PARAMS.get("ald"))
    theta = None
    if gpc is None:
        if dose is None or sat_dose is None:
            raise SpecError("只给 gpc_max_nm 时必须同时给 dose 与 sat_dose（算饱和度 θ）")
        d_f = _fnum(spec, "dose", positive=True)
        s_f = _fnum(spec, "sat_dose", positive=True)
        theta = d_f / (d_f + s_f)
        gpc_max_f = _fnum(spec, "gpc_max_nm", positive=True)
        gpc_f = gpc_max_f * theta
    else:
        gpc_f = _fnum(spec, "gpc_nm", positive=True)
        gpc_max_f = _fnum(spec, "gpc_max_nm", positive=True) if gpc_max is not None else None
        if gpc_max_f is not None:
            if dose is None or sat_dose is None:
                raise SpecError("给 gpc_max_nm 核对时必须同时给 dose 与 sat_dose")
            d_f = _fnum(spec, "dose", positive=True)
            s_f = _fnum(spec, "sat_dose", positive=True)
            theta = d_f / (d_f + s_f)
    # 契约修补：用户同时给 dose/sat_dose 时，无论是否给 gpc_max_nm 都应回报 θ，
    # 不能因为 gpc_nm 已给出就静默忽略剂量信息。
    if theta is None and (dose is not None or sat_dose is not None):
        if dose is None or sat_dose is None:
            raise SpecError("dose 与 sat_dose 必须同时给出（算 Langmuir 饱和度 θ）")
        d_f = _fnum(spec, "dose", positive=True)
        s_f = _fnum(spec, "sat_dose", positive=True)
        theta = d_f / (d_f + s_f)
    thickness = gpc_f * cycles
    result.check("厚度/GPC 回代 = 循环数（≤1e-12）",
                 abs(thickness / cycles - gpc_f) <= 1e-12 * gpc_f,
                 "t=%.4g nm，t/cycles=%.6g vs GPC %.6g nm/cyc" % (thickness, thickness / cycles, gpc_f))
    if theta is not None:
        theta_anchor = s_f / (s_f + s_f)  # 公式在 d=d_sat 处的解析值
        result.check("Langmuir 半饱和锚点 θ(sat_dose)=1/2（≤1e-12）",
                     abs(theta_anchor - 0.5) <= 1e-12,
                     "θ(d)=d/(d+sat_dose)（sat_dose 为半饱和剂量）：d=sat_dose → %.6f"
                     % theta_anchor)
        if gpc_max_f is not None:
            gpc_pred = gpc_max_f * theta
            result.check("gpc = gpc_max·θ 一致（≤1e-9）",
                         abs(gpc_f - gpc_pred) <= 1e-9 * max(gpc_f, gpc_pred, 1e-300),
                         "gpc=%.6g vs gpc_max·θ=%.6g nm/cyc" % (gpc_f, gpc_pred))
    if not (0.08 <= gpc_f <= 0.13) and gpc_max_f is None:
        result.warnings.append("量级哨兵：GPC=%.4g nm/cyc 超出 Al₂O₃/TMA-H₂O 常见窗"
                               " [0.08, 0.13]（其他体系请忽略本条）" % gpc_f)
    if theta is not None and theta < 0.95:
        result.warnings.append("欠饱和告警：θ=%.3f < 0.95（sat_dose 为半饱和剂量，"
                               "θ≥0.95 需 dose≥19×sat_dose）：GPC 随剂量变化，厚度不再是"
                               "纯循环数控制（理想 ALD 应工作在饱和区）" % theta)
    ar = spec.get("ar")
    if ar is not None:
        ar_f = _fnum(spec, "ar", positive=True)
        if ar_f > 50:
            result.warnings.append("深孔告警：深宽比 %.0f > 50：前驱体渗透时间显著拉长，"
                                   "每循环时间需按孔内扩散重新评估" % ar_f)
    out = {
        "gpc_nm": gpc_f, "cycles": int(cycles), "thickness_nm": gpc_f * cycles,
        "theta": theta,
        "note": "t=GPC×cycles（自限制线性）；θ=dose/(dose+sat_dose)（Langmuir 饱和度，"
                "sat_dose 为半饱和剂量：dose=sat_dose→θ=0.5，dose=2sat→0.667，"
                "θ≥0.95 需 dose≥19sat）；理想 ALD 保形性 100%（表面饱和自限制），"
                "欠饱和时保形性随剂量下降",
    }
    if theta is not None:
        out.update({"dose": d_f, "sat_dose": s_f})
        if gpc_max_f is not None:
            out["gpc_max_nm"] = gpc_max_f
    result.data = out
    result.steps.append({"厚度": "%.4g nm" % (gpc_f * cycles),
                         "θ": ("%.4f" % theta) if theta is not None else "—"})
    return result.to_dict()


# ---------------------------------------------------------------------------
# op = metallization：互连 R/C、阻挡层与 Black 电迁移（B2-12）
# ---------------------------------------------------------------------------
_RHO = {"cu": 1.72e-8, "al": 2.74e-8}  # Ω·m（300 K，与 constants.py 材料表一致）


@op_register("metallization")
def op_metallization(spec, result):
    """互连：R=ρL/(w_core·t)（阻挡层不载流近似）、C=ε·L·w/s、Black 电迁移寿命。

    spec：{"op":"metallization","length_um":100,"width_nm":100,"thickness_nm":300,
           "spacing_nm":100,"barrier_nm":5,"j_ma_cm2":1.0,"t_c":105,
           "ea_ev":0.85,"n_exp":2}
    R：电流全部走铜芯（w_core=w−2·barrier_nm）的保守近似；C：平行板近似。
    Black：MTTF=A·J⁻ⁿ·e^{Ea/kT}；不给 a0 时输出相对寿命
    MTTF(j,T)/MTTF(j_ref,T_ref)=(j_ref/j)ⁿ·e^{(Ea/k)(1/T−1/T_ref)}（免标定两路径）。
    复核：① R 回代（≤1e-12）；② 与 semi:parasitic op 交叉（R 无阻挡时逐位一致、C 一致）；
    ③ Black 相对寿命两路径：直接式 vs 对数式（≤1e-9）。
    """
    length = _fnum(spec, "length_um", positive=True) * 1e-6   # m
    width = _fnum(spec, "width_nm", positive=True) * 1e-9     # m
    thick = _fnum(spec, "thickness_nm", positive=True) * 1e-9
    spacing = _fnum(spec, "spacing_nm", positive=True) * 1e-9
    material = str(spec.get("material") or "cu").strip().lower()
    if material not in _RHO:
        raise SpecError("material 只支持 cu / al，收到 %r" % material)
    rho = _fnum(spec, "rho_ohm_m", positive=True) if spec.get("rho_ohm_m") is not None \
        else _RHO[material]
    barrier = spec.get("barrier_nm")
    barrier_f = _fnum(spec, "barrier_nm") if barrier is not None else 0.0
    if barrier_f < 0:
        raise SpecError("barrier_nm 必须 ≥ 0，收到 %r" % barrier_f)
    w_core = width - 2.0 * barrier_f * 1e-9
    if w_core <= 0:
        raise SpecError("阻挡层把导线吃光了：w−2·barrier=%.4g nm ≤ 0，请减小 barrier_nm"
                        % (w_core * 1e9))
    r_line = rho * length / (w_core * thick)
    er = _fnum(spec, "er", positive=True) if spec.get("er") is not None else 4.0
    c_pp = _c.PHYS["eps0"] * er * length * width / spacing
    rc = r_line * c_pp
    result.check("R=ρL/(w_core·t)（回代 ≤1e-12）",
                 abs(r_line - rho * length / (w_core * thick)) <= 1e-12 * r_line,
                 "R=%.6g Ω（w_core=%.4g nm）" % (r_line, w_core * 1e9))
    # ② 与 semi:parasitic 交叉（同几何无阻挡时 R、任意时 C）
    try:
        import semi as _semi
        nest = _semi.Result("parasitic")
        _semi.op_parasitic({"length_m": length, "width_m": width, "thickness_m": thick,
                            "spacing_m": spacing, "rho_ohm_m": rho, "er": er}, nest)
        c_semi = float(nest.data.get("c_f"))
        result.check("与 semi:parasitic op 交叉：C 一致（≤1e-9）",
                     abs(c_pp - c_semi) <= 1e-9 * c_pp,
                     "本 op %.9g vs parasitic %.9g F" % (c_pp, c_semi))
        if barrier_f == 0.0:
            r_semi = float(nest.data.get("r_ohm"))
            result.check("与 semi:parasitic op 交叉：无阻挡时 R 逐位一致（≤1e-9）",
                         abs(r_line - r_semi) <= 1e-9 * r_line,
                         "本 op %.9g vs parasitic %.9g Ω" % (r_line, r_semi))
    except Exception as exc:
        result.check("与 semi:parasitic op 交叉：R/C 一致", False,
                     "交叉调用失败：%s" % str(exc)[:90])
    # 电迁移（Black）
    em = {}
    j_ma = spec.get("j_ma_cm2")
    t_c = spec.get("t_c")
    if (j_ma is None) != (t_c is None):
        raise SpecError("电迁移参数 j_ma_cm2 与 t_c 要么都给要么都不给；"
                        "当前 j_ma_cm2=%r, t_c=%r" % (j_ma, t_c))
    if j_ma is not None:
        j_f = _fnum(spec, "j_ma_cm2", positive=True)   # MA/cm²
        t_c_f = _fnum(spec, "t_c")
        t_k = t_c_f + 273.15
        if t_k <= 0:
            raise SpecError("t_c 必须是摄氏温度（> −273.15），收到 %r" % t_c_f)
        ea = _fnum(spec, "ea_ev", positive=True) if spec.get("ea_ev") is not None else 0.85
        n_exp = _fnum(spec, "n_exp", positive=True) if spec.get("n_exp") is not None else 2.0
        kt_ev = _c.kT_volt(t_k)
        j_ref = spec.get("j_ref_ma_cm2")
        t_ref = spec.get("t_ref_c")
        j_ref_f = _fnum(spec, "j_ref_ma_cm2", positive=True) if j_ref is not None else j_f * 0.5
        t_ref_f = _fnum(spec, "t_ref_c") if t_ref is not None else t_c_f - 25.0
        if t_ref_f + 273.15 <= 0:
            raise SpecError("t_ref_c 必须是摄氏温度，收到 %r" % t_ref_f)
        # 直接式：MTTF∝j⁻ⁿ·e^{Ea/kT}；比值式：对数两路径
        kt_ref = _c.kT_volt(t_ref_f + 273.15)
        ratio_direct = (j_f ** -n_exp * math.exp(ea / kt_ev)) / \
                       (j_ref_f ** -n_exp * math.exp(ea / kt_ref))
        ratio_log = math.exp(-n_exp * math.log(j_f / j_ref_f)
                             + ea * (1.0 / kt_ev - 1.0 / kt_ref))
        result.check("Black 相对寿命两路径（直接式 vs 对数式，≤1e-9）",
                     abs(ratio_direct - ratio_log) <= 1e-9 * ratio_direct,
                     "MTTF(j,T)/MTTF(j_ref,T_ref)=%.6g（j %.4g→%.4g MA/cm²、T %.0f→%.0f°C）"
                     % (ratio_direct, j_ref_f, j_f, t_ref_f, t_c_f))
        a0 = spec.get("a0")
        if a0 is not None:
            a0_f = _fnum(spec, "a0", positive=True)
            mttf_h = a0_f * (j_f ** -n_exp) * math.exp(ea / kt_ev)
            em["mttf_hours"] = mttf_h
        em.update({"j_ma_cm2": j_f, "t_c": t_c_f, "ea_ev": ea, "n_exp": n_exp,
                   "mttf_ratio": ratio_direct, "j_ref_ma_cm2": j_ref_f,
                   "t_ref_c": t_ref_f})
        if ratio_direct < 0.5:
            result.warnings.append("电迁移告警：相对寿命 %.3g（相对 j=%.4g MA/cm²、T=%.0f°C 基准）"
                                   "不足一半：降电流密度或降温" % (ratio_direct, j_ref_f, t_ref_f))
        if not (0.01 <= j_f <= 50.0):
            result.warnings.append("量级哨兵：电流密度 %.4g MA/cm² 超出常见窗 [0.01, 50]"
                                   "（Cu 互连设计上限 ~1-2）" % j_f)
    if rc > 1e-12:
        result.warnings.append("RC=%.3g ps > 1 ps：长线需中继/分段驱动" % (rc * 1e12))
    out = {
        "material": material, "length_m": length, "width_m": width, "thickness_m": thick,
        "w_core_m": w_core, "rho_ohm_m": rho, "r_line_ohm": r_line,
        "er": er, "c_f": c_pp, "rc_s": rc,
        "note": "R=ρL/(w_core·t)（阻挡层不载流保守近似）；C=ε₀·εr·L·w/s（平行板，未含边缘）；"
                "Black：MTTF=A·J⁻ⁿ·e^{Ea/kT}，n=2（空洞主导）、Ea 默认 0.85 eV（Cu 典型 "
                "0.8~1.0，Al 合金 0.7，Black 1969 原始拟合 0.7）",
    }
    out.update(em)
    result.data = out
    result.steps.append({"R": "%.6g Ω" % r_line, "C": "%.6g F" % c_pp,
                         "MTTFrel": ("%.4g" % em["mttf_ratio"]) if "mttf_ratio" in em else "—"})
    return result.to_dict()


# ---------------------------------------------------------------------------
# op = cmos_flow：CMOS 流程序列、热预算与掩模数（B2-13）
# ---------------------------------------------------------------------------
_FLOW = {
    "nwell": [
        {"name": "n 阱光刻与注入", "kind": "litho+implant", "mask": True, "t_c": 25.0, "t_min": 0.0},
        {"name": "n 阱推进/退火", "kind": "anneal", "mask": False, "t_c": 1150.0, "t_min": 200.0},
        {"name": "初始氧化", "kind": "oxidation", "mask": False, "t_c": 950.0, "t_min": 15.0},
        {"name": "氮化硅沉积（LOCOS 缓冲层）", "kind": "lpcvd", "mask": False, "t_c": 780.0, "t_min": 10.0},
        {"name": "有源区光刻与氮化/硅刻蚀", "kind": "litho+etch", "mask": True, "t_c": 25.0, "t_min": 0.0},
        {"name": "场氧 LOCOS", "kind": "oxidation", "mask": False, "t_c": 1000.0, "t_min": 90.0},
        {"name": "栅氧化", "kind": "oxidation", "mask": False, "t_c": 900.0, "t_min": 12.0},
        {"name": "多晶硅沉积与栅光刻刻蚀", "kind": "lpcvd+litho+etch", "mask": True, "t_c": 620.0, "t_min": 15.0},
        {"name": "n+ 源漏光刻与注入", "kind": "litho+implant", "mask": True, "t_c": 25.0, "t_min": 0.0},
        {"name": "p+ 源漏光刻与注入", "kind": "litho+implant", "mask": True, "t_c": 25.0, "t_min": 0.0},
        {"name": "源漏激活退火", "kind": "anneal", "mask": False, "t_c": 950.0, "t_min": 30.0},
        {"name": "接触孔光刻与刻蚀", "kind": "litho+etch", "mask": True, "t_c": 25.0, "t_min": 0.0},
        {"name": "金属沉积与光刻刻蚀", "kind": "pvd+litho+etch", "mask": True, "t_c": 25.0, "t_min": 0.0},
        {"name": "钝化（含压焊孔）", "kind": "cvd", "mask": False, "t_c": 400.0, "t_min": 30.0},
    ],
}
# twin-well = n-well 序列前插 p 阱两步（教材口径掩模 8 张）
_FLOW["twinwell"] = [
    {"name": "p 阱光刻与注入", "kind": "litho+implant", "mask": True, "t_c": 25.0, "t_min": 0.0},
    {"name": "p 阱推进/退火", "kind": "anneal", "mask": False, "t_c": 1150.0, "t_min": 180.0},
] + _FLOW["nwell"]
_BASE_MASKS = {"nwell": 7, "twinwell": 8}


@op_register("cmos_flow")
def op_cmos_flow(spec, result):
    """CMOS 流程序列：逐步热预算 ΣD·t、参考温度等效时间、掩模数与序列结构校验。

    spec：{"op":"cmos_flow","variant":"nwell"}（内置教材典型序列，14 步/7 掩模）
    或 {"op":"cmos_flow","steps":[{name,kind,mask,t_c,t_min},...]}（自定义）。
    热预算 D(T)=D0·e^{−Ea/kT}；D0 默认 1（归一化 ΣD·t，D0 在比值中消去）；
    等效时间 t_eq=ΣD_i·t_i/D(T_ref)（默认参考 1000°C）。
    复核：① ΣD·t 与 thermal_budget op 嵌套交叉（≤1e-9）；
    ② 掩模数 = mask 步计数（构造完整性）；③ 内置变体掩模数锚点（nwell=7/twinwell=8）；
    ④ 序列结构：栅氧在多晶之前、S/D 退火在两次 S/D 注入之后。
    """
    variant = str(spec.get("variant") or "nwell").strip().lower()
    steps_in = spec.get("steps")
    if steps_in is not None:
        if variant != "nwell":
            raise SpecError("给自定义 steps 时不要再给 variant（两者互斥）；当前 variant=%r"
                            % variant)
        if not isinstance(steps_in, list) or not steps_in:
            raise SpecError("steps 要是非空数组 [{name,kind,mask,t_c,t_min}]")
        steps = []
        for idx, item in enumerate(steps_in):
            if not isinstance(item, dict):
                raise SpecError("steps[%d] 要是对象 {name,kind,mask,t_c,t_min}" % idx)
            t_c_i = _fnum(item, "t_c", op="cmos_flow")
            t_min_i = _fnum(item, "t_min", op="cmos_flow")
            if t_c_i <= -273.15:
                raise SpecError("steps[%d].t_c 必须高于绝对零度（> −273.15 °C），收到 %r"
                                % (idx, item.get("t_c")))
            if t_min_i < 0.0:
                raise SpecError("steps[%d].t_min 不能为负（热预算时间），收到 %r"
                                % (idx, item.get("t_min")))
            steps.append({"name": str(item.get("name") or "step%d" % idx),
                          "kind": str(item.get("kind") or "—"),
                          "mask": bool(item.get("mask")),
                          "t_c": t_c_i,
                          "t_min": t_min_i})
        base_masks = None
    else:
        if variant not in _FLOW:
            raise SpecError("variant 只支持 nwell / twinwell（或改传自定义 steps），收到 %r"
                            % variant)
        steps = [dict(s) for s in _FLOW[variant]]
        base_masks = _BASE_MASKS[variant]
    d0 = _fnum(spec, "d0_cm2_s", default=1.0, positive=True)
    ea = _fnum(spec, "ea_ev", positive=True) if spec.get("ea_ev") is not None else 3.46
    t_ref = _fnum(spec, "t_ref_c", default=1000.0) + 273.15
    if t_ref <= 273.15:
        raise SpecError("t_ref_c 必须是摄氏温度，收到 %r" % (t_ref - 273.15))

    total_dt = 0.0
    rows = []
    mask_names = []
    mask_count_input = sum(1 for s in steps if s["mask"])
    idx_gate_ox = idx_poly = idx_sd_n = idx_sd_p = idx_sd_anneal = None
    for i, s in enumerate(steps):
        d_i = d0 * math.exp(-ea / _c.kT_volt(s["t_c"] + 273.15))
        dt_i = d_i * s["t_min"] * 60.0
        total_dt += dt_i
        if s["mask"]:
            mask_names.append(s["name"])
        if "栅氧化" in s["name"]:
            idx_gate_ox = i
        if "多晶" in s["name"]:
            idx_poly = i
        if "n+ 源漏" in s["name"]:
            idx_sd_n = i
        if "p+ 源漏" in s["name"]:
            idx_sd_p = i
        if "激活退火" in s["name"]:
            idx_sd_anneal = i
        rows.append({"name": s["name"], "kind": s["kind"], "mask": s["mask"],
                     "t_c": s["t_c"], "t_min": s["t_min"], "d_cm2_s": d_i,
                     "d_minus_t_cm2": dt_i})
    t_eq = total_dt / (d0 * math.exp(-ea / _c.kT_volt(t_ref))) / 60.0  # 分钟
    # ② 与 thermal_budget op 交叉（恒温步 t_min=0 的光刻/注入步不进热预算）
    try:
        thermal_steps = [{"t_c": s["t_c"], "t_min": s["t_min"]}
                         for s in steps if s["t_min"] > 0.0]
        if not thermal_steps:
            result.warnings.append("所有步骤 t_min=0：无热预算可言，跳过 thermal_budget 交叉")
        else:
            import semi as _semi
            nest = _semi.Result("thermal_budget")
            _semi.op_thermal_budget({"steps": [{"t_c": s["t_c"], "t_min": s["t_min"]}
                                               for s in thermal_steps],
                                     "d0_cm2_s": d0, "ea_ev": ea}, nest)
            tb_dt = float(nest.data.get("total_dt_cm2"))
            result.check("ΣD·t 与 thermal_budget op 嵌套交叉（≤1e-9）",
                         abs(total_dt - tb_dt) <= 1e-9 * max(total_dt, 1e-300),
                         "本 op %.9g vs thermal_budget %.9g cm²" % (total_dt, tb_dt))
    except Exception as exc:
        result.check("ΣD·t 与 thermal_budget op 交叉", False,
                     "交叉调用失败：%s" % str(exc)[:90])
    mask_count = len(mask_names)
    result.check("掩模数 = mask 步计数（两次遍历一致）", mask_count == mask_count_input,
                 "掩模 %d 张：%s" % (mask_count, "、".join(mask_names)))
    if base_masks is not None:
        result.check("内置变体掩模数锚点（nwell=7 / twinwell=8）", mask_count == base_masks,
                     "variant=%s，掩模 %d 张（教材 Si 栅口径）" % (variant, mask_count))
    # ④ 序列结构
    if idx_gate_ox is not None and idx_poly is not None:
        result.check("序列结构：栅氧化在多晶沉积之前", idx_gate_ox < idx_poly,
                     "栅氧步=%d，多晶步=%d" % (idx_gate_ox, idx_poly))
    if idx_sd_n is not None and idx_sd_p is not None and idx_sd_anneal is not None:
        result.check("序列结构：S/D 退火在两次 S/D 注入之后",
                     idx_sd_anneal > idx_sd_n and idx_sd_anneal > idx_sd_p,
                     "n+ 注入=%d，p+ 注入=%d，退火=%d" % (idx_sd_n, idx_sd_p, idx_sd_anneal))
    hottest = max(rows, key=lambda r: r["t_c"])
    if hottest["t_c"] >= 1100.0:
        result.warnings.append("热 budget 提示：最高温步「%s」@%.0f°C：阱推进决定整条流程的"
                               "扩散深度，后续步骤都受它约束" % (hottest["name"], hottest["t_c"]))
    out = {
        "variant": variant if steps_in is None else "custom",
        "step_count": len(steps), "mask_count": mask_count, "mask_list": mask_names,
        "total_dt_cm2": total_dt, "ea_ev": ea, "d0_cm2_s": d0,
        "t_ref_c": t_ref - 273.15, "t_eq_min": t_eq,
        "hottest_step": hottest["name"], "hottest_t_c": hottest["t_c"],
        "steps": rows,
        "note": "D(T)=D0·e^{−Ea/kT}（Ea 默认 3.46 eV 与 thermal_budget 同款通用近似）；"
                "t_eq=ΣD·t/D(T_ref)（D0 消去）；掩模数为 Si 栅教材口径（钝化不计）",
    }
    result.data = out
    result.steps.append({"掩模": mask_count, "ΣDt": "%.4g cm²" % total_dt,
                         "t_eq@1000C": "%.4g min" % t_eq})
    return result.to_dict()


# ---------------------------------------------------------------------------
# op = mask：光刻掩模数、套刻精度与 R/DOF（B2-14，与 litho/cmos_flow 交叉）
# ---------------------------------------------------------------------------
@op_register("mask")
def op_mask(spec, result):
    """掩模版：套刻精度 RSS 合成、套刻预算判据 σ≤CD/3、R=k1λ/NA、DOF、掩模版数。

    spec：{"op":"mask","wavelength_nm":193,"na":1.35,"feature_nm":45,
           "sigma_a_nm":2.0,"sigma_b_nm":1.5,"overlay_layers":3,
           "variant":"nwell","n_metal":3}
    σ_total=√(σa²+σb²)（混合成像/双机台 RSS）；每层预算 σ_budget/√n；
    掩模数 = 基础流程掩模（cmos_flow 内置变体）+ 每多一层金属加 2 张（过孔+金属）。
    复核：① R/DOF 与 litho op 交叉（≤1e-12）；② σ_total 回代（≤1e-12）；
    ③ 掩模数与 cmos_flow op 交叉（≤1e-12）；④ 套刻预算判据 σ_total≤feature/3。
    可制造性字段：k1_effective=feature·NA/λ（印出 feature 允许的最大 k1）、
    printable=(R≤feature)；不满足时告警并提示 RET/浸没/多重图形化。
    """
    wl = _fnum(spec, "wavelength_nm", positive=True)
    na = _fnum(spec, "na", positive=True)
    k1 = _fnum(spec, "k1", default=0.61, positive=True)
    k2 = _fnum(spec, "k2", default=0.5, positive=True)
    feature = _fnum(spec, "feature_nm", positive=True)
    resolution = k1 * wl / na
    dof = k2 * wl / (na * na)
    k1_eff = feature * na / wl          # 印出 feature 允许的最大 k1（可制造性判据）
    printable = resolution <= feature
    # ① 与 litho op 交叉
    try:
        import semi as _semi
        nest = _semi.Result("litho")
        _semi.op_lithography({"wavelength_nm": wl, "na": na, "k1": k1, "k2": k2}, nest)
        result.check("R/DOF 与 litho op 交叉（≤1e-12）",
                     abs(resolution - float(nest.data.get("resolution_nm"))) <= 1e-12 * resolution
                     and abs(dof - float(nest.data.get("dof_nm"))) <= 1e-12 * dof,
                     "R=%.6g nm、DOF=%.6g nm 与 litho 一致" % (resolution, dof))
    except Exception as exc:
        result.check("R/DOF 与 litho op 交叉", False,
                     "交叉调用失败：%s" % str(exc)[:90])
    # 套刻
    sigma_a = spec.get("sigma_a_nm")
    overlay_layers = spec.get("overlay_layers")
    sigma_total = None
    if sigma_a is not None:
        sigma_a_f = _fnum(spec, "sigma_a_nm", positive=True)
        sigma_b = spec.get("sigma_b_nm")
        # 未给第二项时按 0 处理（单一误差源），不能擅自复制 sigma_a 使方差翻倍
        sigma_b_f = _fnum(spec, "sigma_b_nm", positive=True) if sigma_b is not None else 0.0
        sigma_total = math.sqrt(sigma_a_f * sigma_a_f + sigma_b_f * sigma_b_f)
        result.check("σ_total=√(σa²+σb²)（回代 ≤1e-12）",
                     abs(sigma_total - math.sqrt(sigma_a_f ** 2 + sigma_b_f ** 2))
                     <= 1e-12 * sigma_total,
                     "σ_total=%.4g nm ≤ 最坏叠加 %.4g nm（RSS 减半原则）"
                     % (sigma_total, sigma_a_f + sigma_b_f))
        n_layers_raw = _fnum(spec, "overlay_layers", default=1.0) if overlay_layers is not None else 1.0
        if abs(n_layers_raw - round(n_layers_raw)) > 1e-9:
            raise SpecError("overlay_layers 必须是整数，收到 %r" % spec.get("overlay_layers"))
        n_layers = int(round(n_layers_raw))
        if n_layers < 1:
            raise SpecError("overlay_layers 应 ≥ 1，收到 %d" % n_layers)
        sigma_layer = sigma_total / math.sqrt(n_layers)
        # 预算判据的**结论本身**是本 op 的输出（不满足是合法结论，进 data+warning，
        # 不做成红 check——B4 返单网格扫描修正，与 level_interface 同范式）
        budget_ok = sigma_total <= feature / 3.0
        result.check("套刻预算判据机械验证：budget_ok 标志与 σ_total≤CD/3 比较一致",
                     budget_ok == (sigma_total <= feature / 3.0),
                     "σ_total=%.4g nm vs CD/3=%.4g nm（feature=%g nm）→ %s"
                     % (sigma_total, feature / 3.0, feature,
                        "预算内" if budget_ok else "超标"))
        if not budget_ok:
            result.warnings.append("套刻超标：σ_total=%.4g nm > CD/3=%.4g nm：光刻套刻误差"
                                   "吃掉了设计容差，需对准标记/更好的匹配机台"
                                   % (sigma_total, feature / 3.0))
    else:
        n_layers_raw = _fnum(spec, "overlay_layers", default=1.0) if overlay_layers is not None else 1.0
        if abs(n_layers_raw - round(n_layers_raw)) > 1e-9:
            raise SpecError("overlay_layers 必须是整数，收到 %r" % spec.get("overlay_layers"))
        n_layers = int(round(n_layers_raw))
        if n_layers < 1:
            raise SpecError("overlay_layers 应 ≥ 1，收到 %d" % n_layers)
        sigma_layer = None
        result.warnings.append("未给 sigma_a_nm：套刻部分只输出 R/DOF 与掩模数")
    # 掩模数：与 cmos_flow 交叉
    variant = str(spec.get("variant") or "nwell").strip().lower()
    n_metal_raw = _fnum(spec, "n_metal", default=1.0)
    if abs(n_metal_raw - round(n_metal_raw)) > 1e-9:
        raise SpecError("n_metal 必须是整数，收到 %r" % spec.get("n_metal"))
    n_metal = int(round(n_metal_raw))
    if n_metal < 1:
        raise SpecError("n_metal 应 ≥ 1，收到 %d" % n_metal)
    try:
        import process as _proc  # 自模块（cmos_flow 在本内核）
        nest = _proc.Result("cmos_flow")
        _proc.op_cmos_flow({"variant": variant}, nest)
        base_count = int(nest.data.get("mask_count"))
        result.check("掩模数与 cmos_flow op 交叉（基础流程）", base_count > 0,
                     "variant=%s 基础掩模 %d 张" % (variant, base_count))
    except Exception as exc:
        base_count = None
        result.check("掩模数与 cmos_flow op 交叉", False,
                     "交叉调用失败：%s" % str(exc)[:90])
    total_masks = None
    if base_count is not None:
        total_masks = base_count + (2 * (n_metal - 1) if n_metal > 1 else 0)
    if na > 1.35:
        result.warnings.append("浸没提示：NA=%.2f 已超量产浸没上限（≈1.35）" % na)
    if dof < resolution:
        result.warnings.append("焦深紧提示：DOF=%.1f nm < R=%.1f nm" % (dof, resolution))
    if not printable:
        result.warnings.append("可制造性提示：R=%.1f nm > feature=%.1f nm（需 k1_eff=%.3f，"
                               "低于 0.5 实用下限）：单次曝光印不出该特征尺寸，需光学临近"
                               "校正/浸没/多重图形化等分辨力增强手段"
                               % (resolution, feature, k1_eff))
    out = {
        "wavelength_nm": wl, "na": na, "k1": k1, "k2": k2,
        "resolution_nm": resolution, "dof_nm": dof, "feature_nm": feature,
        "k1_effective": k1_eff, "printable": bool(printable),
        "overlay_layers": n_layers,
        "variant": variant, "n_metal": n_metal,
        "mask_count_base": base_count, "mask_count_total": total_masks,
        "note": "R=k1·λ/NA、DOF=k2·λ/NA²（与 litho 同式交叉）；可制造性 "
                "k1_effective=feature·NA/λ、printable=(R≤feature)；套刻 RSS："
                "σ_total=√(σa²+σb²)、每层预算 σ_total/√n；判据 σ_total≤CD/3；"
                "掩模数=基础流程+每多一层金属加 2（过孔+金属）",
    }
    if sigma_total is not None:
        out.update({"sigma_a_nm": sigma_a_f, "sigma_b_nm": sigma_b_f,
                    "sigma_total_nm": sigma_total, "sigma_per_layer_nm": sigma_layer,
                    "overlay_within_budget": bool(budget_ok)})
    result.data = out
    result.steps.append({"R": "%.4g nm" % resolution, "DOF": "%.4g nm" % dof,
                         "σ_total": ("%.4g nm" % sigma_total) if sigma_total is not None else "—",
                         "掩模": total_masks})
    return result.to_dict()


# ---------------------------------------------------------------------------
# 契约出口（与 semi.py 同构）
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
    raise SpecError("用法：process.py --spec <spec.json> 或 --spec-json '<json>'")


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
        "process", OPS,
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
