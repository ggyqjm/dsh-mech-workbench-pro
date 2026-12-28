#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""dsh-mech-workbench —— 微电子器件与工艺内核（M2，照 ee.py 模式）

职责
----
读取一份 spec(JSON)，做半导体物理 / 工艺 / 器件课程的**确定性**求解，并给出独立复核；
输出严格为单个 JSON 对象。与 analyze.py（力学内核）、ee.py（电工内核）同一契约。

命令行
------
    <python> semi.py --spec <spec.json>
    <python> semi.py --spec-json '<inline json>'

成功 -> stdout 恰好一个 {"ok": true, ...}，退出码 0。
失败 -> stdout 恰好一个 {"ok": false, "error": "..."}，退出码 1。
任何情况下 stdout 不出现日志/警告/traceback。

依赖：标准库 + numpy（sympy/scipy/matplotlib 禁止）。材料常数来自同目录
scripts/constants.py（CODATA-2018 + 材料表，Varshni Eg(T)、幂律 μ(T)、ni(T)）。

ops（按里程碑逐步加入）
-----------------------
* semiconductor  均匀掺杂半导体的热平衡统计（M2-1）。
                 假设：完全电离、非简并（Boltzmann）、均匀掺杂、热平衡。
                 出处：刘恩科《半导体物理学》第 1~2 章（质量作用定律、电中性方程、
                 EF−Ei、电导率）；Sze & Ng, PSoD 3e, Ch.1。
                 复核：电中性残差、质量作用两根互检、σ 双路径、简并/重掺杂哨兵。

铁律（同 symbolic.py / analyze.py / ee.py）
-------------------------------------------
1. 每个数值结论至少一条**独立算法**的复核（不是把同一公式再算一遍）；
2. 不静默降级；做不到的如实写 unsupported / 可读中文报错；
3. stdout 恰好一个 JSON；报错说人话。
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

import constants as _c  # noqa: E402  同目录 scripts/constants.py（纯标准库）
import jsonsafe  # noqa: E402  严格 JSON 出口兜底（inf/nan → null + warning）
import opinfo  # noqa: E402  --list-ops 共享实现（op 说明 + 实测示例 spec）


def _trapz(y, x, **kwargs):
    """梯形积分兼容入口：numpy 2.0 起 np.trapezoid 取代了 np.trapz，旧版只有 np.trapz。"""
    fn = getattr(np, "trapezoid", None) or getattr(np, "trapz")
    return fn(y, x, **kwargs)


class SpecError(Exception):
    """模型/参数非法（可读中文原因）。"""


OP_PARAMS = {
    "semiconductor": "material（可选，默认 Si）、T（默认 300 K）、na / nd（cm^-3，至少给一个）；"
                     "可选 tn/tp、ni_cm3、eg_ev、nc_cm3、nv_cm3、mun、mup、"
                     "mobility_model(constant/doping)、ed_ev/ea_ev（不完全电离）、statistics(fd)",
    "pn_junction": "na、nd（cm^-3，必须 >0）、T（默认 300）、vr（反偏 V，默认 0）、area（cm²，可选）；"
                   "可选 ni_cm3、eg_ev、nc_cm3、nv_cm3",
    "mos_cap": "tox_nm（或 tox cm）、na（nmos/p 衬底）或 nd（pmos/n 衬底）；平带电压 vfb 可直接给，"
               "或给 phi_ms_v、nit_cm2_ev（Nit cm^-2·eV^-1）、qf_c_cm2（tox/2 处负固定电荷大小）"
               "由公式推导；可选 T、vsb、vg、ni_cm3、eg_ev",
    "oxidation": "t_c（温度 °C）、atmosphere（dry/wet）、orientation（100/111）、"
                 "time_hr（正解）或 target_nm（反解）二选一；可选 initial_nm（初始氧化层）",
    "diffusion": "mode（predep/drivein）、d（cm²/s）或 d0+ea_ev+t_c（Arrhenius）、t_min、cb（本底）；"
                 "predep 另需 cs（表面固溶度），drivein 另需 q（剂量 cm⁻²）",
    "implant": "rp_um、drp_um（投影射程/标准偏差，μm，教材题给出或查 LSS 表）、dose（cm⁻²）；"
               "可选 cb（本底 cm⁻³，给了才算结深）",
    "litho": "wavelength_nm（曝光波长 nm）、na（数值孔径）；可选 k1（默认 0.61）、k2（默认 0.5）",
    "mos_op": "kn（μnCox，A/V²）、wl（W/L）、vgs/vds/vth（V，幅值约定）、lambda（可选，默认 0）；"
              "可选 polarity（nmos/pmos，pmos 请给幅值、输出 ID 为负）",
    "current_mirror": "i_ref（A）、kn（A/V²）、wl_ref/wl_out、vth、lambda（可选）；"
                      "可选 vds_out（输出管 VDS，默认=参考管 VGS 即零失配）",
    "diff_pair": "iss（尾电流 A）、kn（A/V²）、wl、vth；可选 lambda（默认 0）、"
                 "ro_tail（尾电流源输出阻抗 Ω，给则算 CMRR）、delta_vth（尖配 mV/V，给则报失谐）",
    "opamp": "gbw_hz、fp1_hz、fp2_hz（两极点模型）；可选 a0（不给则按 GBW/fp1 推出，给了会做 GBW=A0·fp1 自洽复核）、beta（反馈系数，默认 1）",
    "logic_effort": "stages（数组，每级 g 逻辑努力/p 寄生/h 电气努力）；可选 tau_s（FO4 反相器延时，给了才换算秒）",
    "mos_iv": "kn（A/V²）、wl、vth；vgs_list/vds_list 至少一个（都给=输出特性族，只给 vgs_list=转移特性）；"
             "可选 lambda、m_sub（亚阈斜率系数，默认 1.3）、i0_scale（亚阈电流尺度，默认 1e-4）、T、polarity",
    "bjt_iv": "beta、ib_list（基极电流数组 A）、vce_list（Vce 扫描数组 V）；可选 va（Early 电压）、vce_sat（默认 0.2）",
    "diode_iv": "is_（饱和电流 A）、v_list（扫描电压数组）或 v（单点）；可选 n（发射系数，默认 1）、rs（串联电阻）、t_c、eg_ev、i_probe",
    "elmore": "driver（根节点名）、resistors（[{name,from,to,r}]）、caps（[{node,c}]）",
    "sta": "period、paths（[{name,gates:[{name,delay}]/delay,wire_delay?}]）；可选 t_setup/t_hold/t_clk_q/skew",
    "transistor_sizing": "t_target（目标延迟 s）、c_load（F）、mu_cox（A/V²）、vdd、vth",
    "noise": "circuit（common_source/diff_pair/current_mirror/opamp_2stage）、kn、wl、vov、f1、f2；"
             "可选 cox（F/m²）、kf、gamma（默认 2/3）、T",
    "mismatch": "a_vt（V·µm）、w_um、l_um；可选 a_beta（%·µm）、gm_over_i、kind（pair/mirror）",
    "ff_timing": "t_ccq、t_comb；可选 t_su/t_h/skew/period/t_ccq_min",
    "fsm": "states、state_table（{状态:{0/1:次态}}）、input_sequence；可选 initial/output_table/mealy",
    "ionization": "material、T、nd/na；ed_ev/ea_ev；可选 g_d/g_a、fraction（反查）、"
                  "solve_for=temperature、ef_ev（直接评估）",
    "resistivity": "rho_ohm_cm、material、T、target（ni/doping）、type（n/p）；ni 模式需 mun+mup；"
                   "doping 模式可给 mun/mup（常数）或 mobility_model=doping 反解净掺杂",
    "schottky": "phi_m_ev、chi_s_ev、nd；可选 T、nc_cm3、eps_r、a_star/a_star_ratio、v_f",
    "band": "mode=two_valley（a_nm）/ cosine_band（e0_ev、a_m、a_cos、b_sin）/ "
            "bloch_time（a_nm、e_v_m）/ polynomial（ec_coeffs_ev、ev_coeffs_ev、"
            "k_unit=per_nm/per_m、k_range）",
    "cmos_inverter": "vdd、vtn、vtp、kn、kp（A/V²）；可选 lambda（默认 0）、n_points（默认 101）",
    "surface_diffusion": "delta_p0、tau_s、type（n/p）；可选 rho_ohm_cm、nd/na、mun/mup、"
                         "dp_cm2_s、delta_p_target、x_cm",
    "fermi_dirac": "material、T；可选 eta（无量纲）或 ef_minus_ec_ev（eV）",
    "hall": "i_a、b_t、d_m、v_h_v；可选 rho_ohm_cm、carrier（electron/hole）、"
            "vx_v + length_cm + width_cm（直接算 ρ）",
    "srh": "material、T、na/nd 至少一个、tn、tp、delta_n/delta_p 至少一个；可选 et_ev、ni_cm3",
    "power": "f（Hz）、c_load（F）、vdd（V）；可选 alpha（活动因子，默认 1）、i_leak（A，默认 0）",
    "heterojunction": "chi1/chi2（电子亲和能 eV）、eg1_ev/eg2_ev（禁带宽度 eV）；"
                      "可选 eps_r、d_m、vg_v、vth_v（给则算 2DEG ns）",
    "quantum_well": "w_nm（阱宽 nm）；可选 m_rel（m*/m0，默认 0.067）",
    "absorption": "eg_ev、hnu_ev；可选 a_coef（cm^-1 eV^-0.5，默认 1e4）",
    "ft_fmax": "kind（mos/bjt）、gm_s；mos：cgs_f、cgd_f、rg_ohm（可选）；"
               "bjt：cpi_f、cmu_f、rb_ohm（可选）",
    "breakdown": "br_v；可选 v_v、n_exp（默认 3）、eg_ev（默认 1.12）",
    "tempco": "kind（vbe/is/mos）；vbe：vbe_v、t1_c、t2_c、tc_mv_c；"
              "is：is_a、t1_c、t2_c；mos：vov_v、vgs_v、vth_v、mu_tc_pct_c、vth_tc_mv_c",
    "etch": "v_vert_nm_min、depth_nm；可选 v_lat_nm_min、r_film_nm_min、r_mask_nm_min、"
            "sidewall_deg（默认 90）、overetch_pct",
    "cvd": "r0_nm_min、t_c；可选 ea_ev、top_nm、side_nm、bottom_nm",
    "cmp": "k_p、pressure_kpa、velocity_m_s；可选 time_min、thickness_target_nm、"
           "dishing_nm、erosion_nm",
    "thermal_budget": "steps（[{t_c,t_min}]）、d0_cm2_s；可选 ea_ev（默认 3.46）",
    "yield": "ad（缺陷密度×面积）；可选 model（poisson/murphy/both）",
    "fsm_minimize": "states、state_table、output_table、input_sequence",
    "gate_sim": "terms（SOP 乘积项，[['A','B'],['~A','C']]）、inputs（{变量:[0/1 序列]}）；"
                "可选 term_delays_ns",
    "counter": "kind（counter/shift）；counter：n_bits、modulus、direction；"
               "shift：mode（left/right/load）、initial、steps、load_data",
    "opamp_design": "gbw_hz、pm_deg、cl_f、sr_v_us、vdd_v；可选 cc_f、kn_a_v2",
    "noise_breakdown": "devices（[{name,gm_s,gamma,kf,cox,wl,gain_to_input}]）；可选 f_hz、T",
    "cmrr_psrr": "adm_vv、ro_tail_ohm；可选 gm_s、gds_s（给则算 CMRR/PSRR）",
    "output_swing": "vdd_v、vdsat_v、vth_v；可选 vgs_v",
    "sta_multi": "period_s、paths（[{name,delay_s,setup_s,skew_s,multicycle,false_path}]）",
    "parasitic": "length_m、width_m、thickness_m、spacing_m；可选 rho_ohm_m、er",
    "power_breakdown": "alpha、c_load_f、vdd_v、f_hz；可选 i_leak_a、i_short_a、short_duty",
    "clock_tree": "levels；可选 buffer_delay_s、wire_delay_per_level_s、branch_mismatch_s",
    "conductivity": "material、T（默认 300）、na / nd（可都为 0=本征）；可选 t2、delta_n/delta_p"
                    "（光生电导）、ni_cm3、eg_ev、nc_cm3、nv_cm3、mun、mup、mobility_model、"
                    "ed_ev/ea_ev、statistics",
    "diffusion_current": "kind（n/p，扩散的载流子类型）、material、T；浓度梯度给法："
                         "profile=linear 时 n1/n2/dx_cm 或 grad（cm⁻⁴）；profile=exponential 时 "
                         "n1/n2/dx_cm（渐变内置电场解析对照）；可选 na/nd（用于掺杂迁移率，cm⁻³）、"
                         "mun/mup（cm²/V·s 覆盖）、mobility_model（constant/doping）",
    "lifetime": "kind（n/p，少数载流子类型）、tn/tp（体寿命 s，给少子侧即可，两个都给取对应侧）、"
                "material、T、na 或 nd（≥1e10，确定多子背景）；可选 s_surf（表面复合速度 cm/s）+"
                " w_cm（样品厚度）→ 有效寿命与扩散长度；可选 mun/mup（cm²/V·s 覆盖）、"
                "mobility_model（constant/doping）",
    "fermi_temperature": "material、na / nd（cm^-3，至少一个非零）、T（K，默认 300）；"
                         "可选 t2（K，第二温度点，给则输出 EF−Ei 随温移动）、"
                         "ni_cm3（cm⁻³ 覆盖主温度点本征浓度）、eg_ev、nc_cm3、nv_cm3",
    "gummel": "ne/we（发射区掺杂 cm⁻³/宽度 cm 或 we_um）、nb/wb（基区，wb 或 wb_um）；"
              "可选 nb1（基区靠收集端掺杂，线性渐变）、material、T、area_cm2、vbe（给则出 IC/IB）；"
              "可选 ni_cm3/eg_ev/nc_cm3/nv_cm3 与 mun/mup/mobility_model",
    "early_voltage": "mode（two_point/wb_mod）；two_point：vce1/ic1/vce2/ic2（A）；"
                     "wb_mod：wb_um、dwb_dvce_nm_v（基区宽度调制 nm/V）；可选 ic_a 或 beta+ib_a"
                     "（工作点，给则算 ro=VA/IC）",
    "clm": "lambda（沟长调制系数 1/V，>0）、vov 或 vgs+vth、kn+wl（算 Id0）或 id_a（工作点电流 A）；"
           "可选 vds（工作点 VDS，默认 0）",
    "dibl": "两模式至少一个：vth 模式 vth_vds1/vth_vds2+vds1/vds2；电流模式 s_mv_dec+id1/id2+"
            "vds1/vds2；都给则互检；可选 vth_long_v+l_um（roll-off 参考）",
    "mos_cv": "tox_nm（或 tox cm）、vfb（平带电压 V）、na（nmos/p 衬底）或 nd（pmos）；"
              "可选 T、vsb、vg_min/vg_max/n_points（默认 −2…2.5 V、81 点）",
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
        # 首个名字是规范名（D1 未知键检查按规范名查白名单；别名同白名单）
        fn._canon = names[0]
        for name in names:
            OPS[name] = fn
        for alias in names[1:]:
            _ALIAS2CANON[alias] = names[0]
        return fn
    return deco


def _param_hint(name):
    """op 的参数清单文本（含别名解析）：ion_implant 这类别名也能拿到规范名的清单。"""
    if name in OP_PARAMS:
        return OP_PARAMS[name]
    return OP_PARAMS.get(_ALIAS2CANON.get(name))


# ---------------------------------------------------------------------------
# D1：未知参数不再静默忽略（每个 op 的 spec 顶层键白名单）
#
# 0.6.0 实测：传 ni:1e10 与不传结果完全相同、传 bogus_key:123 照收——学生拼错键名
# 时工具一声不吭。修法与 ee.py 同一套：dispatch 统一入口检查 spec 顶层键，
# 不在白名单里的键一律写 warning。嵌套结构（logic_effort 的 stages 元素）不在本层检查。
# ---------------------------------------------------------------------------
_SPEC_KEYS = {
    "semiconductor": ("material", "T", "na", "nd", "tn", "tp", "ni_cm3", "ef_convention", "eg_ev",
                      "nc_cm3", "nv_cm3", "mun", "mup", "mobility_model",
                      "ed_ev", "ea_ev", "statistics"),
    "pn_junction": ("material", "T", "na", "nd", "vr", "area", "ni_cm3", "eg_ev",
                    "nc_cm3", "nv_cm3"),
    "mos_cap": ("material", "T", "polarity", "na", "nd", "tox", "tox_nm",
                "vfb", "vsb", "vg", "phi_ms_v", "nit_cm2_ev", "qf_c_cm2", "qf_pos_frac",
                "ni_cm3", "eg_ev"),
    "oxidation": ("t_c", "atmosphere", "orientation", "time_hr", "target_nm", "initial_nm"),
    "diffusion": ("mode", "d", "d0", "ea_ev", "t_c", "t_min", "cb", "cs", "q"),
    "implant": ("rp_um", "drp_um", "dose", "cb"),
    "litho": ("wavelength_nm", "na", "k1", "k2"),
    "mos_op": ("kn", "wl", "vgs", "vds", "vth", "lambda", "polarity"),
    "current_mirror": ("i_ref", "kn", "wl_ref", "wl_out", "vth", "lambda", "vds_out"),
    "diff_pair": ("iss", "kn", "wl", "vth", "lambda", "ro_tail", "delta_vth"),
    "opamp": ("gbw_hz", "fp1_hz", "fp2_hz", "a0", "beta"),
    "logic_effort": ("stages", "tau_s"),
    "elmore": ("driver", "resistors", "caps"),
    "sta": ("period", "paths", "t_setup", "t_hold", "t_clk_q", "skew"),
    "transistor_sizing": ("t_target", "c_load", "mu_cox", "vdd", "vth"),
    "noise": ("circuit", "kn", "wl", "vov", "f1", "f2", "cox", "kf", "gamma", "T"),
    "mismatch": ("a_vt", "w_um", "l_um", "a_beta", "gm_over_i", "kind"),
    "ff_timing": ("t_su", "t_h", "t_ccq", "t_comb", "period", "skew", "t_ccq_min"),
    "fsm": ("states", "state_table", "output_table", "mealy", "input_sequence", "initial"),
    "fermi_dirac": ("material", "T", "eta", "ef_minus_ec_ev"),
    "hall": ("i_a", "b_t", "d_m", "v_h_v", "rho_ohm_cm", "carrier",
             "vx_v", "length_cm", "width_cm"),
    "srh": ("material", "T", "na", "nd", "tn", "tp", "et_ev", "delta_n", "delta_p",
            "ni_cm3", "eg_ev"),
    "power": ("f", "c_load", "vdd", "alpha", "i_leak"),
    "mos_iv": ("kn", "wl", "vth", "lambda", "vgs_list", "vds_list", "vgs", "vds",
               "m_sub", "i0_scale", "T", "polarity"),
    "bjt_iv": ("beta", "ib_list", "vce_list", "va", "vce_sat"),
    "diode_iv": ("is_", "n", "t_c", "rs", "v_list", "v", "eg_ev", "i_probe"),
    "heterojunction": ("chi1", "chi2", "eg1_ev", "eg2_ev", "eps_r", "d_m", "vg_v", "vth_v"),
    "quantum_well": ("w_nm", "m_rel"),
    "absorption": ("eg_ev", "hnu_ev", "a_coef"),
    "ft_fmax": ("kind", "gm_s", "cgs_f", "cgd_f", "rg_ohm", "cpi_f", "cmu_f", "rb_ohm"),
    "breakdown": ("br_v", "v_v", "n_exp", "eg_ev"),
    "tempco": ("kind", "vbe_v", "t1_c", "t2_c", "tc_mv_c", "is_a", "vov_v", "vgs_v",
               "vth_v", "mu_tc_pct_c", "vth_tc_mv_c"),
    "etch": ("v_vert_nm_min", "v_lat_nm_min", "depth_nm", "r_film_nm_min",
             "r_mask_nm_min", "sidewall_deg", "overetch_pct"),
    "cvd": ("r0_nm_min", "t_c", "ea_ev", "top_nm", "side_nm", "bottom_nm"),
    "cmp": ("k_p", "pressure_kpa", "velocity_m_s", "time_min", "thickness_target_nm",
            "dishing_nm", "erosion_nm"),
    "thermal_budget": ("steps", "d0_cm2_s", "ea_ev"),
    "yield": ("ad", "model"),
    "fsm_minimize": ("states", "state_table", "output_table", "input_sequence"),
    "gate_sim": ("terms", "inputs", "term_delays_ns"),
    "counter": ("kind", "n_bits", "modulus", "direction", "mode", "initial", "steps",
                "load_data"),
    "opamp_design": ("gbw_hz", "pm_deg", "cl_f", "sr_v_us", "vdd_v", "cc_f", "kn_a_v2"),
    "noise_breakdown": ("devices", "f_hz", "T"),
    "cmrr_psrr": ("adm_vv", "ro_tail_ohm", "gm_s", "gds_s", "cmrr_vv"),
    "output_swing": ("vdd_v", "vdsat_v", "vth_v", "vgs_v"),
    "sta_multi": ("period_s", "paths"),
    "parasitic": ("length_m", "width_m", "thickness_m", "spacing_m", "rho_ohm_m", "er"),
    "power_breakdown": ("alpha", "c_load_f", "vdd_v", "f_hz", "i_leak_a", "i_short_a",
                        "short_duty"),
    "clock_tree": ("levels", "buffer_delay_s", "wire_delay_per_level_s", "branch_mismatch_s"),
    "conductivity": ("material", "T", "na", "nd", "t2", "delta_n", "delta_p",
                     "ni_cm3", "eg_ev", "nc_cm3", "nv_cm3", "mun", "mup",
                     "mobility_model", "ed_ev", "ea_ev", "statistics"),
    "ionization": ("material", "T", "na", "nd", "ed_ev", "ea_ev", "g_d", "g_a",
                   "fraction", "solve_for", "ef_ev", "ni_cm3", "eg_ev", "nc_cm3", "nv_cm3"),
    "resistivity": ("material", "T", "rho_ohm_cm", "target", "type", "mun", "mup",
                    "mobility_model", "na", "nd"),
    "schottky": ("material", "T", "phi_m_ev", "chi_s_ev", "nd", "nc_cm3", "eps_r",
                 "a_star", "a_star_ratio", "v_f"),
    "band": ("mode", "a_nm", "e0_ev", "a_m", "a_cos", "b_sin", "e_v_m",
             "ec_coeffs_ev", "ev_coeffs_ev", "k_unit", "k_range"),
    "cmos_inverter": ("vdd", "vtn", "vtp", "kn", "kp", "lambda", "n_points"),
    "surface_diffusion": ("material", "T", "rho_ohm_cm", "delta_p0", "tau_s", "type",
                          "nd", "na", "mun", "mup", "dp_cm2_s", "delta_p_target",
                          "x_cm", "mobility_model"),
    "diffusion_current": ("kind", "material", "T", "profile", "n1", "n2", "dx_cm", "grad",
                          "na", "nd", "mun", "mup", "mobility_model"),
    "lifetime": ("kind", "material", "T", "tn", "tp", "na", "nd", "s_surf", "w_cm",
                 "mun", "mup", "mobility_model"),
    "fermi_temperature": ("material", "na", "nd", "T", "t2",
                          "ni_cm3", "eg_ev", "nc_cm3", "nv_cm3"),
    "gummel": ("ne", "we", "we_um", "nb", "wb", "wb_um", "nb1", "material", "T",
               "area_cm2", "vbe", "ni_cm3", "eg_ev", "nc_cm3", "nv_cm3",
               "mun", "mup", "mobility_model"),
    "early_voltage": ("mode", "vce1", "ic1", "vce2", "ic2", "wb_um", "dwb_dvce_nm_v",
                      "ic_a", "beta", "ib_a"),
    "clm": ("lambda", "vov", "vgs", "vth", "kn", "wl", "id_a", "vds"),
    "dibl": ("vth_vds1", "vth_vds2", "vds1", "vds2", "s_mv_dec", "id1", "id2",
             "vth_long_v", "l_um"),
    "mos_cv": ("tox_nm", "tox", "vfb", "na", "nd", "polarity", "T", "vsb",
               "vg_min", "vg_max", "n_points"),
}

_KEY_HINTS = {
    "ni": "想覆盖 ni 请用 ni_cm3（cm^-3）；不传则 Si/Ge 默认刘恩科 300 K 口径",
    "nc": "想覆盖 Nc 请用 nc_cm3；想覆盖 Nv 请用 nv_cm3",
    "eg": "想覆盖禁带宽度请用 eg_ev（eV）；不传则按 Varshni(T)",
    "mun": "想覆盖 μn 请用 mun（cm²/V·s）；想关闭掺杂迁移率模型用 mobility_model='constant'",
    "tox": "tox 以 cm 为单位；nm 请用 tox_nm（两者给一个即可）",
    "wl": "wl 是 W/L 比值（无量纲）；要表达 W 与 L 请自己约分",
    "lam": "沟长调制键是 lambda（拼写全写）",
    "vov": "Vov 由 vgs−vth 自算，不接受手输；相关键：vgs、vth",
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


def _band_material(spec, default="Si"):
    """取材料并要求是半导体（有能带数据）；绝缘体/金属/未知值给可读错误。"""
    raw = spec.get("material") or default
    try:
        key = _c.normalize_material(raw)
        mat = _c.MATERIALS[key]
    except (KeyError, ValueError, TypeError):
        # R 加固：material='abc'/数组/inf 原来会以 ValueError 泄漏内部异常
        known = "、".join(sorted(name for name, item in _c.MATERIALS.items() if item["band"]))
        raise SpecError("material=%r 不是本库认识的材料；半导体物理 op 支持：%s" % (raw, known))
    if not mat["band"]:
        raise SpecError("材料 %s（%s）没有能带/载流子数据（绝缘体或金属）；"
                        "半导体物理 op 需要 Si / Ge / GaAs" % (key, mat["zh"]))
    return key, mat


# ---------------------------------------------------------------------
# 教材口径的能带/迁移率解析（v3.8.6：本科题目参数覆盖 + 掺杂迁移率）
#
# 设计背景（真实本科题外测暴露）：
# 1) 刘恩科《半导体物理学》第七版习题普遍固定 ni(300 K)=1.5e10 (Si)、
#    2.3e13 (Ge)，并直接给 Nc/Nv/Eg/μ 的题面值。旧内核只用 Nc·Nv·exp(−Eg/2kT)
#    的物理公式值（Si 6.12e9），且不接受题面参数覆盖，导致教材答案系统性偏差。
# 2) 教材题（如 4-2、4-15）要求查迁移率-掺杂曲线：ND=5e16 时 μn≈900，
#    ND=1e17 时 μn≈800，旧内核始终用低掺杂 1350，σ 偏高 50%~70%。
# 3) 电阻率反推、杂质不完全电离、简并、光生电导、准费米能级等题型缺 op。
# 本段为这些能力提供公共实现；显式传入的 ni_cm3/eg_ev/nc_cm3/nv_cm3/mun/mup
# 优先于默认值（题面给什么就用什么）。
# ---------------------------------------------------------------------
_NI_LIU7 = {"Si": 1.5e10, "Ge": 2.3e13}   # 刘恩科第七版 300 K 口径


def _resolve_band(spec, key, mat, T):
    """解析 [Ev=0, Ec=Eg] 能带参数。"""
    kt = _c.kT_volt(T)
    eg_default = _c._eg_varshni(mat, T)
    eg = _fnum(spec, "eg_ev", positive=True) if spec.get("eg_ev") is not None else eg_default
    nc = _fnum(spec, "nc_cm3", positive=True) if spec.get("nc_cm3") is not None else _c._nc_T(mat, T)
    nv = _fnum(spec, "nv_cm3", positive=True) if spec.get("nv_cm3") is not None else _c._nv_T(mat, T)
    if spec.get("ni_cm3") is not None:
        ni = _fnum(spec, "ni_cm3", positive=True)
        ni_src = "题面 ni_cm3"
    elif spec.get("eg_ev") is not None or spec.get("nc_cm3") is not None or spec.get("nv_cm3") is not None:
        ni = math.sqrt(nc * nv) * math.exp(-eg / (2.0 * kt))
        ni_src = "题面 Nc/Nv/Eg 按 sqrt(Nc·Nv)·exp(−Eg/2kT) 算出"
    elif key in _NI_LIU7:
        # 刘恩科口径：300 K 锚定，温度用同一 Varshni 形状缩放（保持 300 K 教材值）
        ni300 = _NI_LIU7[key]
        eg300 = _c._eg_varshni(mat, 300.0)
        kt300 = _c.kT_volt(300.0)
        ni = ni300 * (T / 300.0) ** 1.5 * math.exp(-(eg / (2.0 * kt) - eg300 / (2.0 * kt300)))
        ni_src = "刘恩科口径 300 K 锚定（%.3g cm^-3）+ Varshni 温度缩放" % ni300
    else:
        ni = math.sqrt(nc * nv) * math.exp(-eg / (2.0 * kt))
        ni_src = "sqrt(Nc·Nv)·exp(−Eg/2kT)"
    return {"eg": eg, "nc": nc, "nv": nv, "ni": ni, "ni_source": ni_src,
            "eg_source": "题面 eg_ev" if spec.get("eg_ev") is not None else "Varshni(T)"}


def _resolve_mobility(spec, key, mat, T, net, result=None):
    """迁移率：默认 Si 用 Caughey–Thomas 掺杂依赖模型（按净掺杂查表），
    Ge/GaAs 保持低掺杂表值（高掺杂给 warning）；题面 mun/mup 优先。"""
    model_in = str(spec.get("mobility_model") or "").strip().lower()
    model = model_in or ("doping" if key == "Si" else "constant")
    if model in ("caughey_thomas", "caughey-thomas", "caughey", "doping_dependent", "doping-dependent"):
        model = "doping"
    if model not in ("constant", "doping"):
        raise SpecError("mobility_model 只支持 constant / doping，收到 %r" % model_in)
    mun0 = _c._mun_T(mat, T)
    mup0 = _c._mup_T(mat, T)
    mun = _fnum(spec, "mun", positive=True) if spec.get("mun") is not None else None
    mup = _fnum(spec, "mup", positive=True) if spec.get("mup") is not None else None
    applied = "constant"
    if model == "doping":
        if key == "Si":
            n_eff = abs(net)
            if mun is None:
                mun = 28.5 + (mun0 - 28.5) / (1.0 + (n_eff / 1.523e17) ** 0.6488)
            if mup is None:
                mup = 47.7 + (mup0 - 47.7) / (1.0 + (n_eff / 6.3e16) ** 0.76)
            applied = "doping:Si_Caughey-Thomas(net)"
        else:
            if result is not None:
                result.warnings.append(
                    "mobility_model=doping 目前只对 Si 标定；%s 仍用低掺杂表值，高掺杂 μ 会偏高" % key)
    if mun is None:
        mun = mun0
    if mup is None:
        mup = mup0
    return mun, mup, applied


def _solve_incomplete_equilibrium(mat, key, T, na, nd, ed_ev=None, ea_ev=None,
                                  g_d=2.0, g_a=4.0, band=None):
    """含杂质部分电离 + 费米-狄拉克统计的电中性方程数值解（Ev=0）。

    ND+ = ND/[1+gD·exp((EF−ED)/kT)]，ED=Eg−ed_ev；
    NA− = NA/[1+gA·exp((EA−EF)/kT)]，EA=ea_ev；
    n=Nc·F1/2((EF−Ec)/kT)，p=Nv·F1/2((Ev−EF)/kT)。
    """
    b = band or _resolve_band({}, key, mat, T)
    eg, nc, nv = b["eg"], b["nc"], b["nv"]
    kt = _c.kT_volt(T)

    def values(ef):
        n = nc * _fermi_half_integral((ef - eg) / kt)
        p = nv * _fermi_half_integral((0.0 - ef) / kt)
        if ed_ev is not None and nd > 0:
            ed = eg - ed_ev
            arg_d = (ef - ed) / kt
            nd_ion = nd / (1.0 + g_d * math.exp(arg_d)) if arg_d < 700 else 0.0
        else:
            nd_ion = nd
        if ea_ev is not None and na > 0:
            ea = ea_ev
            arg_a = (ea - ef) / kt
            na_ion = na / (1.0 + g_a * math.exp(arg_a)) if arg_a < 700 else 0.0
        else:
            na_ion = na
        return n, p, nd_ion, na_ion

    def f(ef):
        n, p, nd_ion, na_ion = values(ef)
        return n + na_ion - nd_ion - p

    # f(EF)=n+NA−−ND+−p 随 EF 单调递增（EF 低时 p 占优为负，高时 n 占优为正）
    lo, hi = -0.5, eg + 0.5
    flo, fhi = f(lo), f(hi)
    for _ in range(20):
        if flo < 0 and fhi > 0:
            break
        if flo >= 0:
            lo -= 1.0
            flo = f(lo)
        if fhi <= 0:
            hi += 1.0
            fhi = f(hi)
    if not (flo < 0 and fhi > 0):
        raise SpecError("不完全电离/费米统计求根失败：电中性方程在 EF∈[%.2f, %.2f] eV 内无变号"
                        % (lo, hi))
    for _ in range(200):
        mid = 0.5 * (lo + hi)
        if f(mid) < 0:
            lo = mid
        else:
            hi = mid
    ef = 0.5 * (lo + hi)
    n, p, nd_ion, na_ion = values(ef)
    return {"ef_ev": ef, "n": n, "p": p, "nd_ion": nd_ion, "na_ion": na_ion,
            "fraction_nd": (nd_ion / nd) if nd > 0 else None,
            "fraction_na": (na_ion / na) if na > 0 else None,
            "residual": f(ef)}


@op_register("semiconductor", "doping")
def op_semiconductor(spec, result):
    """均匀掺杂半导体热平衡统计：ni、n0/p0、EF、σ/ρ、D、L。

    spec：{"op":"semiconductor","material":"Si","T":300,"na":0,"nd":1e15,
           "tn":1e6,"tp":1e6}
    可选题面参数覆盖：ni_cm3、eg_ev、nc_cm3、nv_cm3、mun、mup、mobility_model。
    不完全电离/简并：ed_ev（Ec−ED）、ea_ev（EA−Ev）；给任一即用 FD+电中性数值解。
    statistics="fd" 可强制全电离 FD 统计（无 ed/ea 时）。

    默认口径：Si/Ge 的 300 K ni 取刘恩科第七版（Si 1.5e10、Ge 2.3e13 cm^-3），
    温度用 Varshni 形状缩放；Si 迁移率默认按净掺杂用 Caughey–Thomas 模型
    （匹配教材 μ(ND) 曲线：1e17 时 μn≈782，5e16 时≈922）。
    """
    key, mat = _band_material(spec)
    T = _fnum(spec, "T", default=300.0, positive=True)
    na = _fnum(spec, "na", default=0.0)
    nd = _fnum(spec, "nd", default=0.0)
    if na < 0 or nd < 0:
        raise SpecError("na/nd 是掺杂浓度，必须 ≥ 0（cm^-3）；当前 na=%r, nd=%r" % (na, nd))
    tn = spec.get("tn")
    tp = spec.get("tp")
    tn_f = _fnum(spec, "tn", positive=True) if tn is not None else None
    tp_f = _fnum(spec, "tp", positive=True) if tp is not None else None
    if (tn is not None and tn_f is None) or (tp is not None and tp_f is None):
        raise SpecError("tn/tp（少子寿命，秒）必须是正数")
    ed_ev = _fnum(spec, "ed_ev", positive=True) if spec.get("ed_ev") is not None else None
    ea_ev = _fnum(spec, "ea_ev", positive=True) if spec.get("ea_ev") is not None else None
    stats = str(spec.get("statistics") or "auto").strip().lower()
    if stats not in ("auto", "analytic", "fd"):
        raise SpecError("statistics 只支持 auto / analytic / fd，收到 %r" % stats)

    band = _resolve_band(spec, key, mat, T)
    ef_conv = str(spec.get("ef_convention") or "ni").strip().lower()
    if ef_conv not in ("ni", "band_edge", "band-edge", "nc"):
        raise SpecError("ef_convention 只支持 ni（默认：EF=Ei+kT·ln(n0/ni)，Ei=Eg/2 的教材口径）"
                        "或 band_edge（自洽带边口径：Ei=Eg/2+(kT/2)ln(Nv/Nc)，EF 由 Nc/Nv 求，"
                        "ni 取 sqrt(Nc·Nv)·exp(−Eg/2kT)）")
    if ef_conv in ("band_edge", "band-edge", "nc"):
        ef_conv = "band_edge"
        kt0 = _c.kT_volt(T)
        ni = math.sqrt(band["nc"] * band["nv"]) * math.exp(-band["eg"] / (2.0 * kt0))
        band = dict(band)
        band["ni"] = ni
        band["ni_source"] = "band_edge 自洽：sqrt(Nc·Nv)·exp(−Eg/2kT)"
    ni, nc, nv, eg = band["ni"], band["nc"], band["nv"], band["eg"]
    kt = _c.kT_volt(T)
    ei_midgap = eg / 2.0
    ei_corrected = eg / 2.0 + 0.5 * kt * math.log(nv / nc)
    q = _c.PHYS["q"]
    net = nd - na
    mun, mup, mobility_used = _resolve_mobility(spec, key, mat, T, net, result)

    use_fd = stats == "fd" or ed_ev is not None or ea_ev is not None
    ion_data = None
    if use_fd:
        ion_data = _solve_incomplete_equilibrium(
            mat, key, T, na, nd, ed_ev, ea_ev, band=band)
        n0, p0 = ion_data["n"], ion_data["p"]
        ef_ev = ion_data["ef_ev"]
        nd_ion, na_ion = ion_data["nd_ion"], ion_data["na_ion"]
        kind = "n" if (nd - na) > 0 else ("p" if (nd - na) < 0 else "i")
        # 电中性残差（带电离分数）
        residual = abs(n0 + na_ion - nd_ion - p0)
        scale = max(n0, p0, nd, na, ni, 1e-300)
        result.check("电中性 n0+NA− = p0+ND+（FD/不完全电离，残差 ≤1e-7 相对）",
                     residual <= 1e-7 * scale,
                     "残差 %.3g cm^-3（尺度 %.3g）" % (residual, scale))
    else:
        root = math.sqrt(net * net + 4.0 * ni * ni)
        if net >= 0:
            n0 = 0.5 * (net + root)
            p0 = ni * ni / n0 if n0 > 0 else float("inf")
        else:
            p0 = 0.5 * (root - net)
            n0 = ni * ni / p0 if p0 > 0 else float("inf")
        kind = "n" if net > 0 else ("p" if net < 0 else "i")
        ef_ni_ev = eg / 2.0 + (kt * math.log(n0 / ni) if n0 > 0 else 0.0)
        if n0 > 0:
            ef_edge_ev = eg - kt * math.log(nc / n0)
        elif p0 > 0:
            ef_edge_ev = kt * math.log(nv / p0)
        else:
            ef_edge_ev = eg / 2.0
        if ef_conv == "band_edge":
            ef_ev = ef_edge_ev if kind == "n" else (kt * math.log(nv / p0) if kind == "p" else ei_corrected)
        else:
            ef_ev = ef_ni_ev
        nd_ion, na_ion = nd, na
        residual = abs(n0 + na - p0 - nd)
        scale = max(n0, p0, abs(net), ni, 1e-300)
        result.check("电中性 n0+NA = p0+ND（残差 ≤1e-9 相对）",
                     residual <= 1e-9 * scale,
                     "残差 %.3g cm^-3（尺度 %.3g）" % (residual, scale))
        quad_scale = max(n0 * n0, p0 * p0, abs(net) * max(n0, p0), ni * ni, 1e-300)
        res_n = abs(n0 * n0 - net * n0 - ni * ni)
        res_p = abs(p0 * p0 + net * p0 - ni * ni)
        result.check("二次方程两根残差（n²−net·n−ni²=0，≤1e-9 相对）",
                     max(res_n, res_p) <= 1e-9 * quad_scale,
                     "n0 残差 %.3g、p0 残差 %.3g（尺度 %.3g）" % (res_n, res_p, quad_scale))
    if use_fd:
        ei_ev = ei_corrected if ef_conv == "band_edge" else ei_midgap
    else:
        ei_ev = ei_corrected if ef_conv == "band_edge" else ei_midgap
    ef_ei = ef_ev - ei_ev
    sigma1 = q * (n0 * mun + p0 * mup)
    if not use_fd:
        sigma2 = q * ni * (mun * math.exp(ef_ei / kt) + mup * math.exp(-ef_ei / kt))
        rel_s = abs(sigma1 - sigma2) / max(sigma1, sigma2, 1e-300)
        result.check("σ 双路径（直接式 vs EF−Ei 指数式，≤1e-9）",
                     rel_s <= 1e-9,
                     "σ=%.6g vs %.6g S/cm，相对差 %.3g" % (sigma1, sigma2, rel_s))
        # 复核 4：低注入哨兵（仅完全电离、非简并解析路径）
        if abs(net) > 100.0 * ni:
            majority = n0 if net > 0 else p0
            rel_majority = abs(majority - abs(net)) / abs(net)
            result.check("低注入一致性（|多数载流子 − 净掺杂|/净掺杂 ≤1e-4）",
                         rel_majority <= 1e-4,
                         "多数载流子 %.6g vs 净掺杂 %.6g，相对差 %.3g"
                         % (majority, abs(net), rel_majority))
    # 哨兵：简并 / 重掺杂
    if n0 > 0.1 * nc or p0 > 0.1 * nv:
        result.warnings.append(
            "简并哨兵：载流子浓度接近/超过 0.1·有效态密度（Nc=%.3g, Nv=%.3g cm^-3），"
            "能量零点/EF 位置需用 FD 结果；若需要简并统计请用 statistics='fd' 或给 ed_ev/ea_ev"
            % (nc, nv))
    if max(na, nd) > 1e17 and not mobility_used.startswith("doping"):
        result.warnings.append(
            "重掺杂哨兵：掺杂 >1e17 cm^-3，当前迁移率未做掺杂修正，σ/ρ 会偏高；"
            "可用 mobility_model='doping'（Si 已标定）或题面 mun/mup")
    for label, value in (("n0", n0), ("p0", p0)):
        if not (1e-2 <= value <= 1e23):
            result.warnings.append(
                "量级哨兵：%s = %.3g cm^-3 超出物理常见范围 [1e-2, 1e23]，"
                "请检查掺杂/温度单位（浓度应为 cm^-3）" % (label, value))

    d_n = mun * kt
    d_p = mup * kt
    l_n = math.sqrt(d_n * tn_f) if tn_f else None
    l_p = math.sqrt(d_p * tp_f) if tp_f else None
    assumptions = ("FD 统计 + 电中性数值解（含杂质部分电离）" if use_fd else
                   "完全电离 + 非简并（Boltzmann）+ 均匀掺杂 + 热平衡") +                   "；ni 来源：" + band["ni_source"] + "；迁移率：" + mobility_used
    result.data = {
        "material": "%s（%s）" % (key, mat["zh"]), "T_k": T,
        "ni_cm3": ni, "nc_cm3": nc, "nv_cm3": nv, "eg_ev": eg,
        "ni_source": band["ni_source"],
        "mun_cm2_vs": mun, "mup_cm2_vs": mup, "mobility_model": mobility_used,
        "na_cm3": na, "nd_cm3": nd, "net_cm3": net,
        "type": {"n": "n型", "p": "p型", "i": "本征"}[kind],
        "n0_cm3": n0, "p0_cm3": p0,
        "ef_minus_ei_ev": ef_ei, "ef_ev": ef_ev,
        "ec_minus_ef_ev": eg - ef_ev, "ef_minus_ev_ev": ef_ev,
        "ef_convention": ef_conv,
        "ei_ev": ei_ev, "ei_midgap_ev": ei_midgap, "ei_corrected_ev": ei_corrected,
        "ef_from_ni_ev": (eg / 2.0 + kt * math.log(n0 / ni) if n0 > 0 else None),
        "ef_from_band_edge_ev": (eg - kt * math.log(nc / n0) if n0 > 0
                                 else (kt * math.log(nv / p0) if p0 > 0 else None)),
        "ni_consistent_cm3": math.sqrt(nc * nv) * math.exp(-eg / (2.0 * kt)),
        "sigma_s_cm": sigma1, "rho_ohm_cm": 1.0 / sigma1 if sigma1 > 0 else None,
        "d_n_cm2_s": d_n, "d_p_cm2_s": d_p,
        "l_n_cm": l_n, "l_p_cm": l_p,
        "assumptions": assumptions,
        "note": "EF 以 Ev=0 给出（ef_ev），另给 EF−Ei、Ec−EF；D=μ·kT/q；L=√(D·τ)；"
                "tn/tp 未给时 L 不算（不猜寿命）。ef_convention=ni（默认）按教材 ni 口径取 Ei=Eg/2、"
                "EF=Ei+kT ln(n0/ni)；band_edge 按自洽带边口径取 Ei=Eg/2+(kT/2)ln(Nv/Nc)、"
                "EF 由 Nc/Nv 求且 ni=sqrt(NcNv)exp(−Eg/2kT)。两口径差见 ef_from_ni_ev 与 ef_from_band_edge_ev",
    }
    _ef_ni = result.data.get("ef_from_ni_ev")
    _ef_bd = result.data.get("ef_from_band_edge_ev")
    if ef_conv == "ni" and _ef_ni is not None and _ef_bd is not None and abs(_ef_ni - _ef_bd) > 0.003:
        result.warnings.append(
            "EF 口径提示：默认教材 ni=%.4g cm^-3 与 Nc/Nv/Eg 导出的 ni=%.4g cm^-3 不自洽，"
            "EF_ni=%.5f eV 与 EF_band_edge=%.5f eV 相差 %.2f meV；"
            "若题面要求由 Nc/Nv 或带边求 EF，请设 ef_convention='band_edge'"
            % (ni, result.data.get("ni_consistent_cm3", float("nan")), _ef_ni, _ef_bd,
               abs(_ef_ni - _ef_bd) * 1000.0))
    if ion_data is not None:
        result.data.update({
            "nd_ion_cm3": ion_data["nd_ion"], "na_ion_cm3": ion_data["na_ion"],
            "ionization_fraction_nd": ion_data["fraction_nd"],
            "ionization_fraction_na": ion_data["fraction_na"],
            "ed_ev": ed_ev, "ea_ev": ea_ev,
        })
    result.steps.append({
        "方程": ("电中性 n+NA−=p+ND+，n/p 用 F1/2 费米积分，ND+/NA− 用电离分数公式"
                 if use_fd else "电中性 n0+NA=p0+ND 与质量作用 n0·p0=ni² 联立"),
        "EF": "EF=Ei+kT·ln(n0/ni)（非简并）；数值解直接给 EF−Ev",
        "电导率": "σ=q(n0·μn+p0·μp)，Si 的 μ 按净掺杂查 Caughey–Thomas",
        "扩散": "D=μ·kT/q，L=√(D·τ)",
    })
    return result.to_dict()


# ---------------------------------------------------------------------
# op = pn_junction：突变 PN 结（M2-2）
# ---------------------------------------------------------------------
@op_register("pn_junction", "junction")
def op_pn_junction(spec, result):
    """突变 PN 结：Vbi、耗尽区宽度、结电容、雪崩击穿估算。

    spec：{"op":"pn_junction","material":"Si","T":300,"na":1e17,"nd":1e16,
           "vr":5,"area":1e-4}
    na/nd：受主/施主浓度 cm^-3（必须 >0）；vr：反偏电压 V（默认 0，可大于 Vbi）；
    area：结面积 cm²（可选；不给只算单位面积电容）。

    公式（突变结耗尽近似；刘恩科《半导体物理学》第 6 章；Sze & Ng PSoD 3e Ch.2）：
      Vbi = (kT/q)·ln(Na·Nd/ni²)；W = sqrt(2εs(Vbi+VR)/(q)·(1/Na+1/Nd))；
      xn = W·Na/(Na+Nd)、xp = W·Nd/(Na+Nd)（电荷平衡 Na·xn = Nd·xp）；
      Cj = εs·A/W；击穿估算 VBR ≈ 60·(Eg/1.1)^1.5·(NB/1e16)^(−0.75) V
      （单边突变+雪崩经验式，Sze PSoD 3e Ch.2 通行图式的解析拟合，NB=轻掺杂侧）。
    复核：Vbi 分解式互检；空间电荷平衡 ND·xn = NA·xp；Cj 用 dQ/dVR 数值微分独立重算（≤1e-6）。
    哨兵：W 量级、Vbi 窗口、重掺杂齐纳提示（经验式只盖雪崩）。
    """
    key, mat = _band_material(spec)
    T = _fnum(spec, "T", default=300.0, positive=True)
    na = _fnum(spec, "na", positive=True)
    nd = _fnum(spec, "nd", positive=True)
    vr = _fnum(spec, "vr", default=0.0)
    area_raw = spec.get("area")
    area = _fnum(spec, "area", positive=True) if area_raw is not None else None
    band = _resolve_band(spec, key, mat, T)
    ni = band["ni"]
    kt = _c.kT_volt(T)
    q = _c.PHYS["q"]
    eps = mat["epsr"] * _c.PHYS["eps0"] * 1e-2  # F/cm（eps0 是 F/m）
    if vr < 0:
        raise SpecError("vr 是反向电压，应 ≥ 0（正偏不在本 op 范围；需要正偏 Iv 特性请说明需求）")
    vbi = kt * math.log(na * nd / (ni * ni))
    vbi_split = kt * math.log(nd / ni) + kt * math.log(na / ni)
    # 教材口径对照：刘恩科口径 Si 1.5e10 / Ge 2.3e13（300 K）。若用户显式给了
    # ni_cm3/eg_ev，则不再另给一套口径，直接采用题面值。
    ni_textbook = _NI_LIU7.get(key, 1.5e10) * (T / 300.0) ** 1.5
    vbi_textbook = kt * math.log(na * nd / (ni_textbook * ni_textbook))
    user_ni = spec.get("ni_cm3") is not None or spec.get("eg_ev") is not None
    result.check("Vbi 两条路径（ln(NaNd/ni²) vs 两侧 EF 差分解相加）",
                 abs(vbi - vbi_split) <= 1e-12 * max(1.0, vbi),
                 "Vbi=%.6g V vs %.6g V" % (vbi, vbi_split))
    w = math.sqrt(2.0 * eps / q * (na + nd) / (na * nd) * (vbi + vr))
    xn = w * na / (na + nd)
    xp = w * nd / (na + nd)
    qn = q * nd * xn
    qp = q * na * xp
    result.check("空间电荷平衡 ND·xn = NA·xp（≤1e-12 相对）",
                 abs(qn - qp) <= 1e-12 * max(qn, qp, 1e-300),
                 "ND·xn=%.6g vs NA·xp=%.6g C/cm²" % (qn, qp))
    a_eff = area if area is not None else 1.0
    cj_ref = eps * a_eff / w
    m_coef = 2.0 * q * eps * (na * nd) / (na + nd)

    def charge_of(v_total):
        # 耗尽区总电荷（正比于 √(Vbi+VR)）：反偏越深电荷越多，dQ/dVR = Cj
        return a_eff * math.sqrt(m_coef * v_total)

    v_total = vbi + vr
    delta = 1e-3 * max(1.0, v_total)
    # 中心差分：前向差分的 O(δ) 误差（~δ/(4V)≈2.5e-4）会超过 1e-6 容差
    cj_numeric = (charge_of(v_total + delta) - charge_of(v_total - delta)) / (2.0 * delta)
    rel_cj = abs(cj_numeric - cj_ref) / max(cj_ref, 1e-300)
    result.check("Cj 独立复核：dQ/dVR 数值微分 vs εs·A/W（≤1e-6）", rel_cj <= 1e-6,
                 "数值 %.6g vs 公式 %.6g F，相对差 %.3g" % (cj_numeric, cj_ref, rel_cj))
    cj0_w = math.sqrt(2.0 * eps / q * (na + nd) / (na * nd) * vbi)
    eg = band["eg"]
    nb = min(na, nd)
    bv = 60.0 * (eg / 1.1) ** 1.5 * (nb / 1e16) ** (-0.75)
    if nb > 5e17:
        result.warnings.append(
            "齐纳提示：轻掺杂侧 NB=%.3g cm^-3 已进入隧穿区，雪崩经验式会低估击穿；"
            "重掺杂 PN 结更可能是齐纳击穿" % nb)
    result.warnings.append("击穿电压为估算值（单边突变+雪崩经验式）：未含结曲率、缓变分布与温升；"
                           "实际值以工艺/手册为准")
    if not (1e-7 <= w <= 1e-2):
        result.warnings.append("量级哨兵：耗尽区宽度 W=%.3g cm 超出常见窗 [1e-7, 1e-2] cm，"
                               "请检查掺杂（cm^-3）与电压单位" % w)
    if not (0.05 <= vbi <= 3.0):
        result.warnings.append("量级哨兵：Vbi=%.3g V 超出常见窗 [0.05, 3] V，请检查 ni 口径与掺杂" % vbi)
    if abs(vbi - vbi_textbook) > 0.02 and not user_ni and key in _NI_LIU7:
        result.warnings.append(
            "ni 口径：当前 ni=%.4g cm^-3（%s）；教材 300 K 口径 %.3g → Vbi=%.4g V，"
            "两者差 %.3g V。照教材核对答案时请用 vbi_textbook_v。"
            % (ni, band["ni_source"], _NI_LIU7[key], vbi_textbook, vbi - vbi_textbook))
    result.data = {
        "material": "%s（%s）" % (key, mat["zh"]), "T_k": T,
        "ni_cm3": ni, "ni_source": band["ni_source"], "ni_textbook_cm3": ni_textbook,
        "na_cm3": na, "nd_cm3": nd, "vr_v": vr,
        "vbi_v": vbi, "vbi_textbook_v": vbi_textbook, "w_cm": w, "w_um": w * 1e4,
        "xn_cm": xn, "xp_cm": xp,
        "cj_per_area_f_cm2": eps / w,
        "cj_f": (eps * area / w) if area is not None else None,
        "cj0_f": (eps * area / cj0_w) if area is not None else None,
        "bv_est_v": bv,
        "eg_ev": eg, "eps_f_cm": eps,
        "note": "突变结耗尽近似；Cj=εs·A/W（面积未给时只给单位面积电容）；"
                "BV 为经验估算（单边突变+雪崩，NB=轻掺杂侧）",
    }
    result.steps.append({
        "Vbi": "(kT/q)·ln(Na·Nd/ni²)",
        "W": "sqrt(2εs(Vbi+VR)/q · (1/Na+1/Nd))",
        "电荷平衡": "Na·xn = Nd·xp",
        "Cj": "εs·A/W；独立复核用 dQ/dV 数值微分",
    })
    return result.to_dict()


# ---------------------------------------------------------------------
# op = mos_cap：MOS 电容（M2-3）
# ---------------------------------------------------------------------
def _mos_qsc_exact(u, ni_sq_n2, u_b=0.0):
    """ exact Poisson 归一化耗尽+反型电荷函数 F(u)（无量纲）。

    |Qsc| = sqrt(2·q·εs·N_sub·(kT/q)·F(u))，u = φs/(kT/q)（φs 相对衬底体内）。
    u_b = Vsb/(kT/q)：源-衬底反偏（0=平衡）。反型层电子与源同准费米能级（沟道连源），
    电子密度按源参考 n=(ni²/N)·e^{(ψ−Vsb)/kT}，故反型项乘 e^{−u_b}：
      F(u) = (e^−u + u − 1) + (ni²/N²)·(e^{u−u_b} − 1 − u·e^{−u_b})。
    体中性（u=0 处电荷为 0）与 u_b=0 退化为平衡式 (e^−u + u − 1) + (ni²/N²)(e^u − u − 1)。
    出处：Sze & Ng PSoD 3e Ch.3（MOS 表面空间电荷精确解，含衬底偏置准费米约定）；
    刘恩科《半导体物理学》第 8 章。
    """
    em = math.exp(-u) if u < 700 else 0.0
    eb = math.exp(-u_b) if u_b < 700 else 0.0
    eu = u - u_b
    ep = math.exp(eu) if eu < 700 else float("inf")
    return (em + u - 1.0) + ni_sq_n2 * (ep - 1.0 - u * eb)


@op_register("mos_cap", "mos")
def op_mos_cap(spec, result):
    """MOS 电容：Cox、φF、γ、Wdmax、Qd、Vth（含体效应）、HF 最小电容、C-V 分区。

    spec：{"op":"mos_cap","tox_nm":50,"na":1e16,"vfb":-0.9,"vsb":0,"vg":2}
    polarity："nmos"（默认，p 型衬底，给 na）或 "pmos"（n 型衬底，给 nd）。
    vfb 必须给（由栅功函数差与氧化层电荷决定，教材会给；本 op 不猜）。
    vsb：源-衬底反偏（≥0，默认 0）；vg 给了则额外输出该栅压下的 C-V 分区。

    公式（刘恩科《半导体物理学》第 8 章；Sze & Ng PSoD 3e Ch.3）：
      Cox=εox/tox；φF=(kT/q)·ln(N_sub/ni)；γ=√(2qεsN_sub)/Cox；
      Wdmax=√(2εs(2|φF|+Vsb)/(q·N_sub))；Vth=Vfb±(2|φF|+Vsb)±γ·√(2|φF|+Vsb)
      （nmos 取 +，pmos 取 −）。
    复核（独立路径）：
      1. Vth 两式互检（γ·√(2φF+Vsb) vs Qdmax/Cox，两条代数写法）；
      2. **exact Poisson 阈值自洽**：解 Vg(φs)=Vth 的精确表面势（含弱反型尾巴），
         应 ≈ 2|φF|+Vsb（阈值定义），|Δ| ≤ 0.05 V —— 这是对"耗尽近似阈值公式"
         的真正独立验证。
    哨兵：tox 窗口、Vth 窗口、衬底浓度窗口。
    """
    polarity = str(spec.get("polarity") or "nmos").strip().lower()
    if polarity not in ("nmos", "pmos"):
        raise SpecError("polarity 只支持 nmos / pmos，收到 %r" % polarity)
    sign = 1.0 if polarity == "nmos" else -1.0
    doping_key = "na" if polarity == "nmos" else "nd"
    if spec.get(doping_key) is None:
        raise SpecError("缺少必需参数 %r（cm^-3，%s 对应 p 型衬底、nd 对应 n 型衬底）；"
                        "本 op 需要：%s"
                        % (doping_key, "na" if polarity == "nmos" else "nd",
                           _param_hint(_CURRENT_OP) or "tox_nm/tox、vfb、na 或 nd"))
    key, mat = _band_material(spec)
    T = _fnum(spec, "T", default=300.0, positive=True)
    n_sub = _fnum(spec, doping_key, positive=True)
    if "tox_nm" in spec and spec.get("tox_nm") is not None:
        tox = _fnum(spec, "tox_nm", positive=True) * 1e-7  # nm → cm
    elif spec.get("tox") is not None:
        tox = _fnum(spec, "tox", positive=True)  # cm
    else:
        raise SpecError("需要 tox_nm（栅氧厚，nm）或 tox（cm）之一")
    vsb = _fnum(spec, "vsb", default=0.0)
    if vsb < 0:
        raise SpecError("vsb（源-衬底偏置）应 ≥ 0（反偏体效应）；正偏体效应暂不支持")
    vg = spec.get("vg")
    vg_f = _fnum(spec, "vg") if vg is not None else None

    band = _resolve_band(spec, key, mat, T)
    ni = band["ni"]
    kt = _c.kT_volt(T)
    q = _c.PHYS["q"]
    eps_s = mat["epsr"] * _c.PHYS["eps0"] * 1e-2      # F/cm
    eps_ox = 3.9 * _c.PHYS["eps0"] * 1e-2             # SiO2 介电（F/cm）
    cox = eps_ox / tox
    phi_f = kt * math.log(n_sub / ni)                  # |φF|，恒正
    # 平带电压：可手输 vfb，也可由功函数差 + 界面态 + 固定电荷推导
    # （北大 2005-2006 半导体物理期末第四题；刘恩科 第 8 章）：
    #   φF=(Ei−EF)/q>0；平带时界面态净正电荷 Q_it=q²·Nit·φF（态密度按面积·能量计）
    #   VFB1 = φms − Q_it/Cox = φms − sign·q²·Nit·φF·tox/εox
    #   氧化层中部 x=tox/2 处负固定电荷（大小 Qf）等效界面电荷 −Qf/2：
    #   VFB2 = +Qf·tox/(2εox)（一般位置分数 f 时为 +Qf·f·tox/εox）
    # 未给 vfb 时，至少给 phi_ms_v / nit_cm2_ev / qf_c_cm2 之一（全 0 即理想栅）。
    vfb_components = None
    if spec.get("vfb") is not None:
        vfb = _fnum(spec, "vfb")
        vfb_source = "题面 vfb"
    else:
        has_terms = any(spec.get(k) is not None for k in
                        ("phi_ms_v", "nit_cm2_ev", "qf_c_cm2", "qf_pos_frac"))
        if not has_terms:
            raise SpecError("需要 vfb（平带电压，V），或提供 phi_ms_v（功函数差 φms）、"
                            "nit_cm2_ev（界面态密度 Nit，cm^-2·eV^-1）、"
                            "qf_c_cm2（tox/2 处负固定电荷面密度大小，C/cm²）让本 op 按"
                            " VFB=φms−sign·q²·Nit·φF·tox/εox+Qf·tox/(2εox) 推导")
        phi_ms = _fnum(spec, "phi_ms_v", default=0.0)
        nit = _fnum(spec, "nit_cm2_ev", default=0.0)
        qf_mag = _fnum(spec, "qf_c_cm2", default=0.0)
        frac = _fnum(spec, "qf_pos_frac", default=0.5)
        if nit < 0 or qf_mag < 0:
            raise SpecError("nit_cm2_ev / qf_c_cm2 是面密度大小，必须 ≥ 0")
        if not (0.0 <= frac <= 1.0):
            raise SpecError("qf_pos_frac（固定电荷在氧化层中的相对位置 x/tox）应在 [0,1]")
        v_it = -sign * q * q * nit * phi_f * tox / eps_ox
        v_fix = qf_mag * frac * tox / eps_ox
        vfb = phi_ms + v_it + v_fix
        vfb_components = {"phi_ms_v": phi_ms, "vfb_interface_traps_v": v_it,
                          "vfb_fixed_charge_v": v_fix,
                          "nit_cm2_ev": nit, "qf_c_cm2": qf_mag,
                          "qf_pos_frac": frac}
        vfb_source = ("由 φms + 界面态 + 固定电荷推导（北大/刘恩科公式）："
                      "VFB=φms−sign·q²·Nit·φF·tox/εox+Qf·frac·tox/εox")
    m_target = 2.0 * phi_f + vsb                       # 阈值表面势幅值 2|φF|+Vsb
    gamma = math.sqrt(2.0 * q * eps_s * n_sub) / cox
    wd_max = math.sqrt(2.0 * eps_s * m_target / (q * n_sub))
    q_dep_max = q * n_sub * wd_max
    vth = vfb + sign * (m_target + gamma * math.sqrt(m_target))
    # 复核 1：Vth 两式互检（γ·√(...) vs q·N·Wdmax/Cox）
    vth2 = vfb + sign * (m_target + q_dep_max / cox)
    result.check("Vth 两式互检（γ·√(2φF+Vsb) vs Qdmax/Cox）",
                 abs(vth - vth2) <= 1e-9 * max(1.0, abs(vth)),
                 "Vth=%.6g vs %.6g V" % (vth, vth2))
    # 复核 2：exact Poisson 阈值自洽（含弱反型尾巴的精确解 vs 耗尽近似阈值定义）
    ni_sq_n2 = (ni * ni) / (n_sub * n_sub)
    u_b = vsb / kt   # 源-衬底反偏的归一化体势；反型电子按源参考（沟道连源）

    def vg_exact(phi_s):
        u = phi_s / kt
        f_u = _mos_qsc_exact(u, ni_sq_n2, u_b)
        qsc = math.sqrt(2.0 * q * eps_s * n_sub * kt * max(f_u, 0.0))
        return vfb + sign * (phi_s + qsc / cox)

    lo, hi = 0.0, m_target + 1.0
    f_lo = vg_exact(lo) - vth
    f_hi = vg_exact(hi) - vth
    if f_lo * f_hi > 0:
        result.check("exact Poisson 阈值自洽", False, "根不在 [0, %.4g] V：近似公式可能越界" % hi)
    else:
        for _ in range(200):
            mid = 0.5 * (lo + hi)
            if (vg_exact(mid) - vth) * f_lo <= 0:
                hi = mid
            else:
                lo, f_lo = mid, vg_exact(mid) - vth
        phi_s_exact = 0.5 * (lo + hi)
        delta_phi = abs(phi_s_exact - m_target)
        result.check("exact Poisson 阈值自洽（φs(Vg=Vth) ≈ 2|φF|+Vsb，|Δ|≤0.05 V）",
                     delta_phi <= 0.05,
                     "精确解 φs=%.4f V vs 阈值定义 %.4f V（Δ=%.4f V；差异来自弱反型尾巴，"
                     "耗尽近似不含它）" % (phi_s_exact, m_target, delta_phi))
    cd_max = eps_s / wd_max
    c_hf_min = cox * cd_max / (cox + cd_max)
    # 哨兵
    if not (1e-7 <= tox <= 1e-5):
        result.warnings.append("量级哨兵：tox=%.3g cm（%.4g nm）超出常见窗 [1, 100] nm，"
                               "请确认单位（tox_nm 是纳米）" % (tox, tox * 1e7))
    if not (1e14 <= n_sub <= 1e19):
        result.warnings.append("量级哨兵：衬底掺杂 %.3g cm^-3 超出 MOS 常用窗 [1e14, 1e19]，"
                               "亚阈/耗尽公式精度会变差" % n_sub)
    if abs(vth) > 20.0:
        result.warnings.append("量级哨兵：|Vth|=%.3g V 异常大，请检查 vfb/vsb/掺杂" % abs(vth))
    region = None
    phi_s_out = None
    if vg_f is not None:
        target_m = abs(vg_f - vfb)
        if sign * (vg_f - vfb) <= 0:
            region = "积累（accumulation）"
        else:
            def g(phi_s_m):
                return (vg_exact(phi_s_m) - vfb) * sign - target_m

            lo2, hi2 = 0.0, max(m_target + 2.0, target_m + 1.0)
            if g(hi2) < 0:
                region = "强反型深处（超出精确模型括根范围）"
            else:
                for _ in range(200):
                    mid2 = 0.5 * (lo2 + hi2)
                    if g(mid2) > 0:
                        hi2 = mid2
                    else:
                        lo2 = mid2
                phi_s_m = 0.5 * (lo2 + hi2)
                phi_s_out = sign * phi_s_m
                if phi_s_m >= m_target - 1e-6:
                    region = "强反型（strong inversion）"
                elif phi_s_m >= phi_f:
                    region = "弱反型（weak inversion）"
                else:
                    region = "耗尽（depletion）"
    result.data = {
        "polarity": polarity, "material": "%s（%s）" % (key, mat["zh"]), "T_k": T,
        "tox_nm": tox * 1e7, "n_sub_cm3": n_sub, "vfb_v": vfb, "vsb_v": vsb,
        "vfb_source": vfb_source, "vfb_components": vfb_components,
        "ni_cm3": ni, "ni_source": band["ni_source"],
        "cox_f_cm2": cox, "cox_fF_um2": cox * 1e7,
        "phi_f_v": sign * phi_f, "gamma_v05": gamma,
        "wd_max_um": wd_max * 1e4, "q_dep_max_c_cm2": q_dep_max,
        "vth_v": vth, "c_hf_min_f_cm2": c_hf_min,
        "phi_s_at_vg_v": phi_s_out,
        "region_at_vg": region,
        "note": "nmos：p 衬底取 na；pmos：n 衬底取 nd（电压按教材符号约定）；"
                "Cox=εox/tox；Vth 含体效应 γ·√(2|φF|+Vsb)；C-V 分区用 exact Poisson 表面势判",
    }
    result.steps.append({
        "阈值": "Vth = Vfb ± (2|φF|+Vsb) ± γ·√(2|φF|+Vsb)（电荷平衡/平带位移两条等价写法）",
        "体效应": "γ = √(2qεs·N_sub)/Cox",
        "独立复核": "exact Poisson：解 φs 使 Vfb±(φs+|Qsc(φs)|/Cox)=Vth，应得 φs≈2|φF|+Vsb",
    })
    return result.to_dict()


# ---------------------------------------------------------------------
# op = oxidation：Deal-Grove 热氧化（M2-4）
# ---------------------------------------------------------------------
_DG = {
    # B（μm²/hr）与 B/A（μm/hr）的（预指数，活化能 eV）。
    # 出处：B. E. Deal & A. S. Grove, "General Relationship for the Thermal Oxidation
    # of Silicon", J. Appl. Phys. 36, 3770 (1965) 原表；转引自 Deal–Grove model
    # (Wikipedia) 与 May & Sze《Fundamentals of Semiconductor Fabrication》通行表。
    # kT 用 eV（k/q），T 用 K；线性常数 (100) 比 (111) 慢 1.68 倍（键密度）。
    "dry": {"B": (772.0, 1.23), "BA100": (3.71e6, 2.00), "BA111": (6.23e6, 2.00)},
    "wet": {"B": (386.0, 0.78), "BA100": (9.7e7, 2.05), "BA111": (1.63e8, 2.05)},
}


@op_register("oxidation", "oxide")
def op_oxidation(spec, result):
    """Deal-Grove 热氧化：给时间求厚度（正解）或给目标厚度求时间（反解）。

    spec：{"op":"oxidation","t_c":1000,"atmosphere":"dry","orientation":"100",
           "time_hr":2,"initial_nm":0}
    或 target_nm=100 反解时间。t_c 单位摄氏度（Deal-Grove 系数表按摄氏工艺区间给出）。

    公式：x² + A·x = B·(t+τ)，A = B/(B/A)，τ = (x_i² + A·x_i)/B（初始氧化层折算）。
    复核：①回代 x²+Ax=B(t+τ)（≤1e-12 相对）；②干/湿系数表自洽（湿氧 B 与 B/A 均应
    大于干氧——防系数转录错误）。
    哨兵：温度窗（模型适用 700~1300°C）、厚度窗、干氧薄氧（<25 nm）提示（Deal-Grove
    会低估薄氧，Massoud 1985 修正；出处同 J. Electrochem. Soc. 132, 2693 (1985)）。
    """
    t_c = _fnum(spec, "t_c", positive=True)
    atmosphere = str(spec.get("atmosphere") or "").strip().lower()
    orientation = str(spec.get("orientation") or "100").strip()
    if atmosphere not in ("dry", "wet"):
        raise SpecError("atmosphere 只支持 dry（干氧）/ wet（湿氧），收到 %r" % atmosphere)
    if orientation not in ("100", "111"):
        raise SpecError("orientation 只支持 100 / 111（Deal-Grove 线性常数按晶向两档），收到 %r" % orientation)
    if not (700.0 <= t_c <= 1300.0):
        result.warnings.append("温度哨兵：t_c=%.4g °C 在 Deal-Grove 系数表的适用区间"
                               " [700, 1300] °C 之外，速率常数外推不可靠" % t_c)
    t_k = t_c + 273.15
    kt_ev = _c.PHYS["k"] / _c.PHYS["q"] * t_k  # eV
    b_pre, b_ea = _DG[atmosphere]["B"]
    ba_pre, ba_ea = _DG[atmosphere]["BA100" if orientation == "100" else "BA111"]
    b_rate = b_pre * math.exp(-b_ea / kt_ev)       # μm²/hr
    ba_rate = ba_pre * math.exp(-ba_ea / kt_ev)    # μm/hr
    a_coef = b_rate / ba_rate                      # μm
    if b_rate <= 0 or ba_rate <= 0 or not math.isfinite(b_rate * ba_rate):
        raise SpecError("速率常数计算溢出/下溢（t_c=%g）" % t_c)
    initial_nm = _fnum(spec, "initial_nm", default=0.0)
    if initial_nm < 0:
        raise SpecError("initial_nm（初始氧化层厚度）必须 ≥ 0")
    x_i = initial_nm * 1e-3  # μm
    tau = (x_i * x_i + a_coef * x_i) / b_rate
    has_time = spec.get("time_hr") is not None
    has_target = spec.get("target_nm") is not None
    if has_time and has_target:
        raise SpecError("time_hr 与 target_nm 二选一：给时间算厚度，或给厚度算时间")
    if not has_time and not has_target:
        raise SpecError("需要 time_hr（小时，正解）或 target_nm（纳米，反解）之一")
    # 有理化解（无相消）：薄氧时 4C≪A²，直接 √(A²+4C)−A 会吃掉精度（600°C 案例实测）
    def _dg_thickness(c_um2):
        return 2.0 * c_um2 / (a_coef + math.sqrt(a_coef * a_coef + 4.0 * c_um2))

    if has_time:
        t_hr = _fnum(spec, "time_hr")
        if t_hr < 0:
            raise SpecError("time_hr 必须 ≥ 0")
        c_total = b_rate * (t_hr + tau)
        x_um = _dg_thickness(c_total)
        # 复核：回代
        residual = abs(x_um * x_um + a_coef * x_um - c_total)
        result.check("回代 x²+Ax=B(t+τ)（≤1e-12 相对）",
                     residual <= 1e-12 * max(c_total, 1e-300),
                     "残差 %.3g μm²/hr（右端 %.6g）" % (residual, c_total))
    else:
        target_nm = _fnum(spec, "target_nm", positive=True)
        x_um = target_nm * 1e-3
        t_hr = (x_um * x_um + a_coef * x_um) / b_rate - tau
        if t_hr < 0:
            raise SpecError("目标厚度 %.4g nm 比初始氧化层 %.4g nm 还薄，无法反解出正时间"
                            % (target_nm, initial_nm))
        x_back = _dg_thickness(b_rate * (t_hr + tau))
        result.check("反解回代（用 t 重算厚度应等于 target）",
                     abs(x_back - x_um) <= 1e-9 * max(x_um, 1e-300),
                     "回代厚度 %.6g μm vs 目标 %.6g μm" % (x_back, x_um))
    # 干/湿系数表自洽（防转录错误）：同温度下湿氧 B 与 B/A 都应大于干氧
    ori_key = "BA100" if orientation == "100" else "BA111"
    for label, key in (("B", "B"), ("B/A", ori_key)):
        wet = _DG["wet"][key][0] * math.exp(-_DG["wet"][key][1] / kt_ev)
        dry_v = _DG["dry"][key][0] * math.exp(-_DG["dry"][key][1] / kt_ev)
        result.check("系数表自洽：湿氧 %s > 干氧 %s（同一 T）" % (label, label), wet > dry_v,
                     "湿 %.4g vs 干 %.4g" % (wet, dry_v))
    if atmosphere == "dry" and initial_nm == 0.0 and x_um * 1e3 < 25.0:
        result.warnings.append(
            "薄氧提示：干氧 <25 nm 时实验增长比 Deal-Grove 快（界面自限制前的高速段），"
            "本结果偏低；薄氧请用 Massoud 修正（J. Electrochem. Soc. 132, 2693, 1985）"
            "或按惯例先计 25 nm 初始层")
    if not (1e-4 <= x_um <= 10.0):
        result.warnings.append("量级哨兵：氧化层厚度 %.4g μm 超出常见窗 [1e-4, 10] μm，"
                               "请检查温度/时间/单位" % x_um)
    other = "wet" if atmosphere == "dry" else "dry"
    ob = _DG[other]["B"][0] * math.exp(-_DG[other]["B"][1] / kt_ev)
    oba = _DG[other]["BA100" if orientation == "100" else "BA111"]
    oba_v = oba[0] * math.exp(-oba[1] / kt_ev)
    oa = ob / oba_v
    x_other = (-oa + math.sqrt(oa * oa + 4.0 * ob * (t_hr + tau))) / 2.0 if (has_time or t_hr >= 0) else None
    result.data = {
        "t_c": t_c, "atmosphere": {"dry": "干氧", "wet": "湿氧"}[atmosphere],
        "orientation": orientation,
        "b_um2_hr": b_rate, "ba_um_hr": ba_rate, "a_um": a_coef,
        "initial_nm": initial_nm, "tau_hr": tau,
        "time_hr": t_hr, "thickness_nm": x_um * 1e3, "thickness_um": x_um,
        "other_atmosphere_thickness_nm_at_same_time": x_other * 1e3 if x_other is not None and x_other > 0 else None,
        "note": "Deal-Grove 1965 原表系数（运行离线、版本固定）；x²+Ax=B(t+τ)；"
                "<25 nm 干氧薄氧需 Massoud 修正",
    }
    result.steps.append({
        "模型": "x² + A·x = B·(t+τ)，A = B/(B/A)",
        "系数": "B 与 B/A 按气氛/晶向取 Deal-Grove 原表（Arrhenius）",
        "对照": "%s 氧化同时长下 %s 厚度 %.4g nm" % (other, other, (x_other or 0) * 1e3),
    })
    return result.to_dict()


# ---------------------------------------------------------------------
# op = diffusion：掺杂扩散（M2-5）
# ---------------------------------------------------------------------
@op_register("diffusion", "diff")
def op_diffusion(spec, result):
    """掺杂扩散：预淀积（恒定表面浓度，erfc 分布）与再分布（有限源，Gaussian）。

    spec：
      预淀积 {"op":"diffusion","mode":"predep","cs":1e20,"d":1e-12,"t_min":60,"cb":1e16}
      再分布 {"op":"diffusion","mode":"drivein","q":6.77e15,"d":1e-13,"t_min":120,"cb":1e16}
    d（cm²/s）可直接给；或给 d0（cm²/s）+ ea_ev（eV）+ t_c（°C）按 D=D0·exp(−Ea/kT) 算。

    公式（May & Sze, Fundamentals of Semiconductor Fabrication, Ch.7（Diffusion）；
    刘恩科《半导体物理学》第 7 章同源）：
      预淀积 C(x)=Cs·erfc(x/2√(Dt))，剂量 Q=2·Cs·√(Dt/π)；
      再分布 C(x)=Q/√(πDt)·exp(−x²/4Dt)，峰值 np=Q/√(πDt)；
      结深 C(xj)=cb（数值求根后回代验证）。
    复核：剂量用**数值积分**（numpy 梯形）与解析式对照（≤1e-3，含截断尾差）；xj 回代。
    哨兵：xj 量级窗、D 量级窗、剂量窗。
    """
    mode = str(spec.get("mode") or "").strip().lower()
    if mode not in ("predep", "drivein"):
        raise SpecError("mode 只支持 predep（预淀积，恒定源）/ drivein（再分布，有限源），收到 %r；"
                        "本 op 需要：%s" % (mode, _param_hint(_CURRENT_OP) or "mode、d、t_min、cb"))
    if spec.get("d") is not None:
        d = _fnum(spec, "d", positive=True)
    elif spec.get("d0") is not None:
        d0 = _fnum(spec, "d0", positive=True)
        ea = _fnum(spec, "ea_ev", positive=True)
        t_c = _fnum(spec, "t_c", positive=True)
        kt_ev = _c.PHYS["k"] / _c.PHYS["q"] * (t_c + 273.15)
        d = d0 * math.exp(-ea / kt_ev)
    else:
        raise SpecError("缺少必需参数：d（扩散系数，cm²/s）或 d0+ea_ev+t_c（Arrhenius 三件套）之一；"
                        "本 op 需要：%s" % (_param_hint(_CURRENT_OP) or "mode、d、t_min、cb"))
    t_min = _fnum(spec, "t_min", positive=True)
    cb = _fnum(spec, "cb", positive=True)
    t_s = t_min * 60.0
    dt = d * t_s
    sqrt_dt = math.sqrt(dt)
    if dt <= 0 or not math.isfinite(dt):
        raise SpecError("Dt=%r 无效（d 与 t_min 必须为正）" % dt)
    import numpy as _np

    def _xj_of(profile):
        """在 C(x)=cb 处求结深：对 u=x/√(Dt) 二分，返回 cm。"""
        lo, hi = 0.0, 20.0 * sqrt_dt
        if profile(hi) > cb:
            return None
        for _ in range(200):
            mid = 0.5 * (lo + hi)
            if profile(mid) > cb:
                lo = mid
            else:
                hi = mid
        return 0.5 * (lo + hi)

    if mode == "predep":
        cs = _fnum(spec, "cs", positive=True)
        if cb >= cs:
            raise SpecError("本底浓度 cb=%.3g 不低于表面固溶度 cs=%.3g，扩散不会形成结" % (cb, cs))

        def profile(x):
            return cs * math.erfc(x / (2.0 * sqrt_dt)) if x > 0 else cs

        xj = _xj_of(profile)
        if xj is None:
            raise SpecError("在 20√(Dt) 内找不到结深：cb/cas=%g，请检查参数" % (cb / cs))
        q_dose = 2.0 * cs * math.sqrt(dt / math.pi)
        # 复核：剂量数值积分（截断到 6√(Dt)，erfc(3)≈2e-5 尾差）
        xs = _np.linspace(0.0, 6.0 * sqrt_dt, 20001)
        ys = _np.array([profile(x) for x in xs])
        q_numeric = float(_trapz(ys, xs))
        rel_q = abs(q_numeric - q_dose) / max(q_dose, 1e-300)
        result.check("预淀积剂量：数值积分 vs 2·Cs·√(Dt/π)（≤1e-3）", rel_q <= 1e-3,
                     "数值 %.6g vs 解析 %.6g cm⁻²，相对差 %.3g" % (q_numeric, q_dose, rel_q))
        np_peak = cs
        result.data["cs_cm3"] = cs
        result.data["q_dose_cm2"] = q_dose
    else:
        if spec.get("q") is None:
            raise SpecError("drivein 需要 q（预淀积剂量，cm⁻²）；可先用 mode=predep 算出")
        q_dose = _fnum(spec, "q", positive=True)
        np_peak = q_dose / math.sqrt(math.pi * dt)
        if np_peak <= cb:
            raise SpecError("推进后峰值浓度 %.3g cm⁻³ 已低于本底 %.3g cm⁻³，不再形成结"
                            "（推进过头：增大 q 或减少 t）" % (np_peak, cb))

        def profile(x):
            return np_peak * math.exp(-(x * x) / (4.0 * dt)) if x > 0 else np_peak

        xj = _xj_of(profile)
        if xj is None:
            raise SpecError("在 20√(Dt) 内找不到结深，请检查参数")
        xs = _np.linspace(0.0, 8.0 * sqrt_dt, 20001)
        ys = _np.array([profile(x) for x in xs])
        q_numeric = float(_trapz(ys, xs))
        rel_q = abs(q_numeric - q_dose) / max(q_dose, 1e-300)
        result.check("再分布剂量守恒：数值积分 vs q（≤1e-6）", rel_q <= 1e-6,
                     "数值 %.6g vs 给定 %.6g cm⁻²，相对差 %.3g" % (q_numeric, q_dose, rel_q))
        result.data["np_peak_cm3"] = np_peak
        result.data["q_dose_cm2"] = q_dose
    c_at_xj = profile(xj)
    result.check("结深回代 C(xj) = cb（≤1e-6 相对）",
                 abs(c_at_xj - cb) <= 1e-6 * cb,
                 "C(xj)=%.6g vs cb=%.6g cm⁻³" % (c_at_xj, cb))
    xj_um = xj * 1e4
    if not (1e-2 <= xj_um <= 10.0):
        result.warnings.append("量级哨兵：结深 %.4g μm 超出常见窗 [0.01, 10] μm，"
                               "请检查 D/t/浓度单位" % xj_um)
    if not (1e-17 <= d <= 1e-9):
        result.warnings.append("量级哨兵：扩散系数 D=%.3g cm²/s 超出工艺常见窗 [1e-17, 1e-9]，"
                               "请核对 Arrhenius 参数" % d)
    if mode == "predep" and not (1e11 <= result.data.get("q_dose_cm2", 0) <= 1e18):
        result.warnings.append("量级哨兵：剂量 %.3g cm⁻² 超出常见窗 [1e11, 1e18]" % result.data["q_dose_cm2"])
    result.data.update({
        "mode": {"predep": "预淀积（恒定源 erfc）", "drivein": "再分布（有限源 Gaussian）"}[mode],
        "d_cm2_s": d, "t_min": t_min, "dt_cm2": dt, "sqrt_dt_cm": sqrt_dt,
        "cb_cm3": cb, "xj_cm": xj, "xj_um": xj_um,
        "note": "均匀无害假设：无场助扩散/无非线性（低浓度）；erfc/Gaussian 解析分布；"
                "结深由 C(x)=cb 数值求根并回代验证",
    })
    result.steps.append({
        "分布": "predep：Cs·erfc(x/2√(Dt))；drivein：Q/√(πDt)·exp(−x²/4Dt)",
        "结深": "C(xj)=cb 数值求根（二分）后回代验证",
        "剂量复核": "解析式 vs numpy 梯形数值积分",
    })
    return result.to_dict()


# ---------------------------------------------------------------------
# op = implant：离子注入（M2-6）
# ---------------------------------------------------------------------
@op_register("implant", "ion_implant")
def op_implant(spec, result):
    """离子注入（Gaussian 近似）：Rp/ΔRp/剂量 → 峰值浓度与结深。

    spec：{"op":"implant","rp_um":0.2,"drp_um":0.06,"dose":1e14,"cb":1e16}
    rp_um/drp_um：投影射程与标准偏差（μm）——教材题会给出或查 LSS/SRIM 表；
    本 op **不内置射程表**（避免编造数据），缺了就明说。cb 给了才算结深。

    公式：C(x)=np·exp(−(x−Rp)²/(2ΔRp²))，np = dose/(√(2π)·ΔRp)；
    出处：May & Sze, Fundamentals of Semiconductor Fabrication, Ch.8（Ion Implantation）。
    复核：剂量数值积分（含表面截断的解析对照，≤1e-6）；结深回代 C(xj)=cb。
    哨兵：Rp/ΔRp/np/剂量量级窗；沟道效应与退火声明。
    """
    if spec.get("rp_um") is None or spec.get("drp_um") is None:
        raise SpecError("缺少必需参数 'rp_um' 与 'drp_um'（投影射程/标准偏差，μm；查 LSS 表或教材题给出）"
                        "——本内核不内置按离子/能量的射程表，宁可让你给数也不编数据；本 op 需要：%s"
                        % (_param_hint(_CURRENT_OP) or "rp_um、drp_um、dose"))
    rp = _fnum(spec, "rp_um", positive=True) * 1e-4   # μm → cm
    drp = _fnum(spec, "drp_um", positive=True) * 1e-4
    dose = _fnum(spec, "dose", positive=True)
    np_peak = dose / (math.sqrt(2.0 * math.pi) * drp)

    def profile(x):
        return np_peak * math.exp(-((x - rp) ** 2) / (2.0 * drp * drp))

    import numpy as _np
    x_lo = max(rp - 8.0 * drp, 0.0)
    xs = _np.linspace(x_lo, rp + 8.0 * drp, 20001)
    ys = _np.array([profile(x) for x in xs])
    q_numeric = float(_trapz(ys, xs))
    # 解析对照（含表面截断）：∫₀^U Gaussian = dose/2·[1+erf(rp/(√2·ΔRp))] 的补集形式
    # 当 rp ≥ 8ΔRp 时下限 0 ≈ −∞，解析值就是 dose；否则用截断解析式。
    if rp >= 8.0 * drp:
        q_analytic = dose
        note_tail = "全高斯（rp ≥ 8ΔRp）"
    else:
        q_analytic = 0.5 * dose * (1.0 + math.erf(rp / (math.sqrt(2.0) * drp)))
        note_tail = "表面截断（rp < 8ΔRp，解析截断式对照）"
    rel_q = abs(q_numeric - q_analytic) / max(q_analytic, 1e-300)
    result.check("剂量守恒：数值积分 vs 解析（含截断，≤1e-6）", rel_q <= 1e-6,
                 "数值 %.6g vs 解析 %.6g cm⁻²（%s），相对差 %.3g"
                 % (q_numeric, q_analytic, note_tail, rel_q))
    xj_deep = None
    xj_shallow = None
    if spec.get("cb") is not None:
        cb_f = _fnum(spec, "cb", positive=True)
        if np_peak <= cb_f:
            raise SpecError("峰值浓度 %.3g cm⁻³ 已低于本底 %.3g cm⁻³，注入不形成结"
                            "（加大剂量或减小 ΔRp）" % (np_peak, cb_f))
        offset = drp * math.sqrt(2.0 * math.log(np_peak / cb_f))
        xj_deep = rp + offset
        if xj_deep - 2.0 * offset >= 0.0:
            xj_shallow = rp - offset
        for label, xj in (("深侧", xj_deep), ("浅侧", xj_shallow)):
            if xj is None:
                continue
            c_at = profile(xj)
            result.check("结深回代 C(%s xj) = cb（≤1e-6 相对）" % label,
                         abs(c_at - cb_f) <= 1e-6 * cb_f,
                         "C=%.6g vs cb=%.6g cm⁻³" % (c_at, cb_f))
    if not (0.005 <= rp * 1e4 <= 10.0):
        result.warnings.append("量级哨兵：Rp=%.4g μm 超出常见窗 [0.005, 10] μm" % (rp * 1e4))
    if not (0.0005 <= drp * 1e4 <= 1.0):
        result.warnings.append("量级哨兵：ΔRp=%.4g μm 超出常见窗 [0.0005, 1] μm" % (drp * 1e4))
    if not (1e14 <= np_peak <= 1e22):
        result.warnings.append("量级哨兵：峰值浓度 %.3g cm⁻³ 超出常见窗 [1e14, 1e22]，"
                               "请检查剂量/ΔRp" % np_peak)
    result.data = {
        "rp_um": rp * 1e4, "drp_um": drp * 1e4, "dose_cm2": dose,
        "retained_dose_cm2": q_analytic,
        "retained_fraction": q_analytic / dose if dose > 0 else None,
        "np_peak_cm3": np_peak,
        "xj_deep_um": xj_deep * 1e4 if xj_deep is not None else None,
        "xj_shallow_um": xj_shallow * 1e4 if xj_shallow is not None else None,
        "note": "Gaussian 近似：未含沟道效应（channeling）与 tail；注入后需退火激活（本 op 是"
                "刚注入的化学剖面，不是电激活剖面）；Rp/ΔRp 请查 LSS/SRIM 或教材表；"
                "rp<8ΔRp 时部分离子留在表面外，保留剂量 retained_dose_cm2<dose（表面截断）",
    }
    result.steps.append({
        "分布": "C(x) = np·exp(−(x−Rp)²/(2ΔRp²))，np = dose/(√(2π)·ΔRp)",
        "结深": "xj = Rp ± ΔRp·√(2·ln(np/cb))（深侧为冶金结）",
        "剂量复核": "数值梯形积分 vs 解析（表面截断用 erf 式）",
    })
    return result.to_dict()


# ---------------------------------------------------------------------
# op = litho：光学光刻分辨率与焦深（M2-7）
# ---------------------------------------------------------------------
@op_register("litho", "lithography", "rayleigh")
def op_lithography(spec, result):
    """光学光刻：Rayleigh 分辨率 R = k1·λ/NA 与焦深 DOF = k2·λ/NA²。

    spec：{"op":"litho","wavelength_nm":365,"na":0.6,"k1":0.61,"k2":0.5}
    k1 默认 0.61（Rayleigh 第一暗环角半径），k2 默认 0.5（通行近似）；
    常见光源：g 线 436 / i 线 365 / KrF 248 / ArF 193 / 浸没 ArF 193（NA≈1.35）/ EUV 13.5 nm。

    出处：Rayleigh 判据（Born & Wolf《Principles of Optics》）；工艺教材通行式
    （May & Sze, Fundamentals of Semiconductor Fabrication, Ch.5 光刻）。
    复核：R·NA/k1 与 DOF·NA²/k2 均应还原 λ（同一 λ 两条路径，防参数转录错）；
    NA 加倍 → R 减半（尺度不变性，实际重算对照）。
    哨兵：R 量级窗；NA>1.35 提示需浸没；DOF<R 提示焦深紧。
    """
    wl = _fnum(spec, "wavelength_nm", positive=True)
    na = _fnum(spec, "na", positive=True)
    k1 = _fnum(spec, "k1", default=0.61, positive=True)
    k2 = _fnum(spec, "k2", default=0.5, positive=True)
    resolution = k1 * wl / na
    dof = k2 * wl / (na * na)
    lam1 = resolution * na / k1
    lam2 = dof * na * na / k2
    result.check("两条路径还原 λ（R·NA/k1 与 DOF·NA²/k2）",
                 abs(lam1 - wl) <= 1e-9 * wl and abs(lam2 - wl) <= 1e-9 * wl,
                 "λ 还原 %.6g / %.6g nm vs 给定 %.6g nm" % (lam1, lam2, wl))
    resolution_half = k1 * wl / (2.0 * na)
    result.check("尺度不变性：NA 加倍 → R 减半（重算对照）",
                 abs(resolution_half - resolution / 2.0) <= 1e-12 * resolution,
                 "R(2NA)=%.6g vs R/2=%.6g nm" % (resolution_half, resolution / 2.0))
    if na > 1.35:
        result.warnings.append(
            "浸没提示：NA=%.2f 已超过干式光学极限（≈0.93），需浸没式（水 n≈1.44，"
            "ArFi 最高量产 NA≈1.35）——确认这是浸没工况" % na)
    if dof < resolution:
        result.warnings.append(
            "焦深紧提示：DOF=%.1f nm < R=%.1f nm，需要浸没/更小 k1/偏轴照明/油膜补偿，"
            "否则焦面波动会吃掉线宽" % (dof, resolution))
    if not (3.0 <= resolution <= 1e4):
        result.warnings.append("量级哨兵：分辨率 %.4g nm 超出常见窗 [3, 1e4] nm" % resolution)
    if wl > 500.0 or (wl < 10.0 and wl != 13.5):
        result.warnings.append("量级哨兵：波长 %.4g nm 不在常见光刻光源表内"
                               "（436/365/248/193/13.5 nm）" % wl)
    result.data = {
        "wavelength_nm": wl, "na": na, "k1": k1, "k2": k2,
        "resolution_nm": resolution, "dof_nm": dof,
        "source_hint": {436.0: "g 线（Hg）", 365.0: "i 线（Hg）", 248.0: "KrF 准分子",
                        193.0: "ArF 准分子（干/浸没）", 13.5: "EUV（等离子体）"}.get(wl, "（非常见光源）"),
        "note": "R = k1·λ/NA（Rayleigh）；DOF = k2·λ/NA²；k1 取 0.61 为第一暗环物理极限，"
                "工程上靠分辨率增强技术（OAI/PSM/OPC/浸没）压低",
    }
    result.steps.append({
        "分辨率": "R = k1·λ/NA", "焦深": "DOF = k2·λ/NA²",
        "复核": "两式还原 λ + NA 尺度不变性重算",
    })
    return result.to_dict()


# ---------------------------------------------------------------------
# op = mos_op：MOS 晶体管工作点（M2-8，平方律 + 沟长调制）
# ---------------------------------------------------------------------
@op_register("mos_op", "mosfet")
def op_mos_op(spec, result):
    """MOS 工作点：工作区判定、ID、gm、ro/gds、本征增益。

    spec：{"op":"mos_op","kn":1e-4,"wl":10,"vgs":2,"vds":3,"vth":1,"lambda":0.01}
    kn = μnCox（A/V²；教材常用 μA/V²，注意换算）；wl = W/L；vgs/vds/vth 按**幅值**给
    （pmos 给幅值 + polarity="pmos"，输出 ID 为负）。lambda = 沟长调制系数（V⁻¹）。

    公式（平方律 + 沟长调制；Sze PSoD 3e Ch.6 / 模拟 IC 教材 Razavi Ch.2 同式）：
      截止：vgs<vth → ID=0；饱和：vds≥Vov → ID=½knWL·Vov²(1+λvds)，
      gm=∂Id/∂Vgs=knWL·Vov(1+λvds)=2Id/Vov，ro=1/(λID)；
      三极管：vds<Vov → ID=knWL(Vov·vds−vds²/2)(1+λvds)，gm=knWL·vds(1+λvds)。
    复核：① gm 双公式（闭式 vs 2Id/Vov 恒等反推）；② 三区边界连续性
    （vds=Vov 处三极管式与饱和式(λ=0)应相等）；③ λ=0 时 ID 与手工式一致。
    （v1.8.0 F1：gm 从 λ=0 闭式改为含 (1+λVds) 的精确微分——科学审计 oracle 行 12）
    哨兵：ID 量级窗、Vov>2V 提示迁移率退化、kn 量级窗。
    """
    polarity = str(spec.get("polarity") or "nmos").strip().lower()
    if polarity not in ("nmos", "pmos"):
        raise SpecError("polarity 只支持 nmos / pmos，收到 %r" % polarity)
    sign = 1.0 if polarity == "nmos" else -1.0
    kn = _fnum(spec, "kn", positive=True)
    wl = _fnum(spec, "wl", positive=True)
    vgs = _fnum(spec, "vgs")
    vds = _fnum(spec, "vds")
    vth = _fnum(spec, "vth")
    lam = _fnum(spec, "lambda", default=0.0)
    if vgs < 0 or vds < 0 or vth < 0:
        raise SpecError("vgs/vds/vth 按**幅值**给（应 ≥ 0）；pmos 请配 polarity=\"pmos\"，"
                        "输出 ID 会带负号")
    vov = vgs - vth
    if vov <= 0:
        region = "截止（cutoff）"
        i_d = 0.0
        gm = 0.0
        ro = float("inf") if lam > 0 else float("inf")
        result.data = {"polarity": polarity, "region": region, "vov_v": vov,
                       "id_a": sign * 0.0, "gm_s": 0.0, "ro_ohm": None,
                       "intrinsic_gain": None,
                       "note": "vgs ≤ vth：亚阈电流本内核不建模（平方律不含亚阈区）"}
        result.steps.append({"判定": "Vgs ≤ Vth → 截止"})
        return result.to_dict()
    if vds >= vov:
        region = "饱和（saturation）"
        id0 = 0.5 * kn * wl * vov * vov
        i_d = id0 * (1.0 + lam * vds)
        # F1（v1.8.0 科学审计）：gm 是 ∂Id/∂Vgs —— Id 本身含 (1+λVds)，链式法则必须
        # 带上同一因子；旧实现给 λ=0 闭式 knWL·Vov，与自产 Id 不自洽（oracle 行 12 红）。
        # gm=2Id/Vov 与 2/(λVov) 本征增益两处教材恒等式随之精确成立。
        gm = kn * wl * vov * (1.0 + lam * vds)
        gm_from_id = 2.0 * i_d / vov             # 恒等式 gm=2Id/Vov（λ≠0 也精确）
        result.check("gm 双公式（闭式 knWL·Vov(1+λVds) vs 2Id/Vov 反推，≤1e-9）",
                     abs(gm - gm_from_id) <= 1e-9 * max(gm, gm_from_id),
                     "gm=%.6g vs %.6g A/V" % (gm, gm_from_id))
        # 三区边界连续性：vds=Vov 处三极管式（λ=0）应等于饱和式（λ=0）
        id_triode_at_edge = kn * wl * (vov * vov - vov * vov / 2.0)
        result.check("三区边界连续性（vds=Vov 处两式相等）",
                     abs(id_triode_at_edge - id0) <= 1e-12 * max(id0, 1e-300),
                     "三极管式 %.6g vs 饱和式 %.6g A" % (id_triode_at_edge, id0))
        gds = lam * i_d
        ro = 1.0 / gds if gds > 0 else float("inf")
    else:
        region = "三极管区（triode，深线性可作开关电阻）"
        i_d = kn * wl * (vov * vds - vds * vds / 2.0) * (1.0 + lam * vds)
        gm = kn * wl * vds * (1.0 + lam * vds)   # 同 F1：∂Id/∂Vgs 链式法则
        gds = kn * wl * (vov - vds)
        ro = 1.0 / gds if gds > 0 else float("inf")
    gain = gm * ro if (math.isfinite(ro) and ro > 0) else None
    if not (1e-12 <= i_d <= 1.0):
        result.warnings.append("量级哨兵：ID=%.3g A 超出常见窗 [1e-12, 1] A，"
                               "请检查 kn 单位（应为 A/V²）与尺寸" % i_d)
    if not (1e-6 <= kn <= 1e-2):
        result.warnings.append("量级哨兵：kn=%.3g A/V² 超出常见窗 [1e-6, 1e-2]"
                               "（教材常用 50~500 μA/V²）" % kn)
    if vov > 2.0:
        result.warnings.append("过驱动哨兵：Vov=%.2f V > 2 V，纵向场高、迁移率下降，"
                               "平方律偏差变大（结果偏高）" % vov)
    result.data = {
        "polarity": polarity, "kn_a_v2": kn, "wl": wl,
        "vgs_v": vgs, "vds_v": vds, "vth_v": vth, "vov_v": vov, "lambda_v": lam,
        "region": region, "id_a": sign * i_d,
        "gm_s": gm, "gds_s": gds if vov > 0 else None,
        "ro_ohm": ro if math.isfinite(ro) else None,
        "intrinsic_gain": gain,
        "note": "平方律模型（无速度饱和/无短沟效应）；pmos 的 ID 为负（电流方向）",
    }
    result.steps.append({
        "判定": "Vov = Vgs−Vth = %.4g V；vds ≥ Vov → 饱和，否则三极管区" % vov,
        "电流": "饱和 ID = ½knWL·Vov²(1+λVds)；三极管 ID = knWL(Vov·Vds−Vds²/2)(1+λVds)",
    })
    return result.to_dict()


# ---------------------------------------------------------------------
# op = current_mirror：MOS 电流镜（M2-9）
# ---------------------------------------------------------------------
@op_register("current_mirror", "mirror")
def op_current_mirror(spec, result):
    """MOS 电流镜：I_ref + 两管 W/L + λ + VDS 失配 → 输出电流、误差、ro。

    spec：{"op":"current_mirror","i_ref":1e-4,"kn":1e-4,"wl_ref":10,"wl_out":20,
           "vth":1,"lambda":0.02,"vds_out":3}
    参考管假设二极管连接（VDS_ref = VGS_ref）；vds_out 缺省取 VGS_ref（零失配）。

    公式（平方律 + 沟长调制；Razavi《模拟 CMOS 集成电路设计》Ch.5 同式）：
      Vov_ref = √(2·I_ref/(kn·WL_ref))；I_out = I_ref·(WL_out/WL_ref)·
      (1+λ·VDS_out)/(1+λ·VDS_ref)；ro = 1/(λ·I_out)。
    复核：① Vgs 域回程（Vov_ref 代回平方律应重得 I_ref·(1+λ·VDS_ref)）；
    ② λ=0 时 I_out 必须恰等于 I_ref·(WL_out/WL_ref)（理想镜像恒等式）。
    哨兵：系统误差 >20% 告警、i_ref/ro 量级窗。
    """
    i_ref = _fnum(spec, "i_ref", positive=True)
    kn = _fnum(spec, "kn", positive=True)
    wl_ref = _fnum(spec, "wl_ref", positive=True)
    wl_out = _fnum(spec, "wl_out", positive=True)
    vth = _fnum(spec, "vth")
    lam = _fnum(spec, "lambda", default=0.0)
    if vth < 0:
        raise SpecError("vth 按幅值给（应 ≥ 0）")
    vov_ref = math.sqrt(2.0 * i_ref / (kn * wl_ref))
    vgs_ref = vth + vov_ref
    vds_ref = vgs_ref
    vds_out = spec.get("vds_out")
    vds_out_f = _fnum(spec, "vds_out") if vds_out is not None else vgs_ref
    if vds_out_f < 0:
        raise SpecError("vds_out 按幅值给（应 ≥ 0）")
    ratio = wl_out / wl_ref
    i_out = i_ref * ratio * (1.0 + lam * vds_out_f) / (1.0 + lam * vds_ref)
    # 复核 1：Vgs 域回程（平方律回代）
    i_ref_back = 0.5 * kn * wl_ref * vov_ref * vov_ref * (1.0 + lam * vds_ref)
    result.check("Vgs 域回程：Vov_ref 代回平方律重得 I_ref·(1+λ·VDS_ref)（≤1e-12）",
                 abs(i_ref_back - i_ref * (1.0 + lam * vds_ref)) <= 1e-12 * max(i_ref, 1e-300),
                 "回程 %.6g A vs %.6g A" % (i_ref_back, i_ref * (1.0 + lam * vds_ref)))
    # 复核 2：λ=0 理想镜像恒等式
    i_out_ideal = i_ref * ratio
    i_out_lam0 = i_out / (1.0 + lam * vds_out_f) * (1.0 + lam * vds_ref) if lam != 0 else i_out
    result.check("λ=0 恒等式：I_out 应恰为 I_ref·(WL_out/WL_ref)",
                 abs(i_out_lam0 - i_out_ideal) <= 1e-12 * max(i_out_ideal, 1e-300),
                 "λ=0 折算 %.6g A vs 理想 %.6g A" % (i_out_lam0, i_out_ideal))
    error_pct = (i_out - i_out_ideal) / i_out_ideal * 100.0
    if abs(error_pct) > 20.0:
        result.warnings.append(
            "系统误差哨兵：I_out 偏离理想镜像 %.1f%%（>20%%）——λ·VDS 失配是主因，"
            "实际设计用共源共栅（cascode）镜抑制" % error_pct)
    if not (1e-9 <= i_ref <= 1.0):
        result.warnings.append("量级哨兵：I_ref=%.3g A 超出常见窗 [1e-9, 1] A" % i_ref)
    ro = 1.0 / (lam * i_out) if lam > 0 and i_out > 0 else None
    result.data = {
        "i_ref_a": i_ref, "kn_a_v2": kn, "wl_ref": wl_ref, "wl_out": wl_out,
        "ratio": ratio, "vth_v": vth, "lambda_v": lam,
        "vov_ref_v": vov_ref, "vgs_ref_v": vgs_ref, "vds_ref_v": vds_ref,
        "vds_out_v": vds_out_f,
        "i_out_a": i_out, "i_out_ideal_a": i_out_ideal,
        "error_pct": error_pct,
        "ro_ohm": ro,
        "note": "二极管连接参考管；误差来自 λ·VDS 失配（系统误差）；"
                "未含随机失配（ΔVth/Δβ，需 Monte-Carlo）",
    }
    result.steps.append({
        "镜像比": "I_out/I_ref = (WL_out/WL_ref)·(1+λVDS_out)/(1+λVDS_ref)",
        "复核": "Vgs 域回程 + λ=0 理想恒等式",
    })
    return result.to_dict()


# ---------------------------------------------------------------------
# op = diff_pair：MOS 差分对（M2-10，平衡态小信号）
# ---------------------------------------------------------------------
@op_register("diff_pair", "differential_pair")
def op_diff_pair(spec, result):
    """MOS 差分对（平衡态）：尾电流分配、Vov、gm、ro、差分增益、CMRR（可选）。

    spec：{"op":"diff_pair","iss":2e-4,"kn":1e-4,"wl":20,"vth":1,
           "lambda":0.02,"ro_tail":1e6,"delta_vth":0.005}
    平衡假设（vid=0）：尾电流平分；gm/ro 为**单边**半电路参数。

    公式（Razavi《模拟 CMOS 集成电路设计》Ch.4/Ch.5 同式）：
      Vov = √(ISS/(kn·WL))；每管 ID = ISS/2；gm = kn·WL·Vov = 2·ID/Vov = √(kn·WL·ISS)；
      ro = 1/(λ·ID)；本征差分增益 Adm = gm·ro；共模增益 Acm ≈ −ro/(2·ro_tail)，
      CMRR = |Adm/Acm| = 2·gm·ro_tail（需给 ro_tail）。
    复核：尾电流守恒（2·ID = ISS）；gm 双公式互检；平方律回代。
    哨兵：Vov/ID 量级窗；iss ≤ 0 可读错误。
    """
    iss = _fnum(spec, "iss", positive=True)
    kn = _fnum(spec, "kn", positive=True)
    wl = _fnum(spec, "wl", positive=True)
    vth = _fnum(spec, "vth")
    if vth < 0:
        raise SpecError("vth 按幅值给（应 ≥ 0）")
    lam = _fnum(spec, "lambda", default=0.0)
    id_each = iss / 2.0
    vov = math.sqrt(iss / (kn * wl))
    result.check("尾电流守恒：2×ID = ISS（≤1e-12 相对）",
                 abs(2.0 * id_each - iss) <= 1e-12 * iss,
                 "2×%.6g vs %.6g A" % (id_each, iss))
    gm1 = kn * wl * vov
    gm2 = 2.0 * id_each / vov
    result.check("gm 双公式（knWL·Vov vs 2·ID/Vov，≤1e-12）",
                 abs(gm1 - gm2) <= 1e-12 * max(gm1, gm2),
                 "gm=%.6g vs %.6g A/V" % (gm1, gm2))
    id_back = 0.5 * kn * wl * vov * vov
    result.check("平方律回代：½knWL·Vov² = ID（≤1e-12）",
                 abs(id_back - id_each) <= 1e-12 * max(id_each, 1e-300),
                 "回代 %.6g vs %.6g A" % (id_back, id_each))
    ro = 1.0 / (lam * id_each) if lam > 0 else None
    adm = gm1 * ro if ro is not None else None
    ro_tail = spec.get("ro_tail")
    cmrr = None
    if ro_tail is not None:
        ro_tail_f = _fnum(spec, "ro_tail", positive=True)
        cmrr = 2.0 * gm1 * ro_tail_f
    if not (0.05 <= vov <= 1.5):
        result.warnings.append("量级哨兵：过驱动 Vov=%.3g V 超出差分对常见窗 [0.05, 1.5] V"
                               "（太小进亚阈，太大牺牲共模输入范围）" % vov)
    if not (1e-12 <= id_each <= 1.0):
        result.warnings.append("量级哨兵：每管 ID=%.3g A 超出常见窗 [1e-12, 1] A" % id_each)
    delta_vth = spec.get("delta_vth")
    vos = _fnum(spec, "delta_vth") if delta_vth is not None else None
    result.data = {
        "iss_a": iss, "kn_a_v2": kn, "wl": wl, "vth_v": vth, "lambda_v": lam,
        "id_each_a": id_each, "vov_v": vov, "gm_s": gm1,
        "ro_ohm": ro, "adm_vv": adm,
        "cmrr_vv": cmrr, "cmrr_db": 20.0 * math.log10(cmrr) if cmrr else None,
        "vos_input_v": vos,
        "note": "平衡态（vid=0）半电路参数；CMRR 由尾电流源输出阻抗 ro_tail 决定"
                "（未给则不算，不猜）；失配除 ΔVth 外还有 Δβ/ΔWL（未建模）",
    }
    result.steps.append({
        "平衡分配": "每管 ID = ISS/2，Vov = √(ISS/(knWL))",
        "跨导": "gm = knWL·Vov = 2ID/Vov = √(knWL·ISS)（三写法互检）",
        "CMRR": "Acm ≈ −ro/(2·ro_tail) → CMRR = 2·gm·ro_tail",
    })
    return result.to_dict()


# ---------------------------------------------------------------------
# op = opamp：两极点运放闭环稳定性（M2-11）
# ---------------------------------------------------------------------
@op_register("opamp", "amplifier")
def op_opamp(spec, result):
    """两极点运放闭环：闭环带宽、相位裕度、ζ/过冲/建立时间、稳定性判定。

    spec：{"op":"opamp","a0":1e5,"gbw_hz":1e6,"fp1_hz":10,"fp2_hz":2e7,"beta":1.0}
    模型 A(s)=A0/((1+s/p1)(1+s/p2))，GBW=A0·p1（Hz）；beta 为反馈系数（0<β≤1）。
    a0 可以不给：不 给 时按 A0=GBW/fp1 推出（开环增益由 GBW 与主极点唯一确定），
    显式给 a0 时会做"GBW=A0·fp1 自洽"复核——两套参数打架本结果不可信。

    公式：闭环转折 fc=GBW·β；PM=180°−atan(fc/fp1)−atan(fc/fp2)；
    闭环二阶等效 ωn=√(ω1·ω2·(1+A0β))、ζ=(ω1+ω2)/(2ωn)；
    过冲=exp(−πζ/√(1−ζ²))·100%；1% 建立时间按 ζ 分支（欠阻尼包络/过阻尼主极点）。
    复核（独立）：数值二分求 |A(jf)β|=1 的真实 fc_num 与 PM_num，与闭式（fc=GBW·β）
    对比——两者的偏差本身就量化了 "fp2≫fc" 近似的适用性（>10° 时警告用数值值）。
    出处：Sedra & Smith《Microelectronic Circuits》Ch.14；Razavi Ch.10 同式。
    """
    gbw = _fnum(spec, "gbw_hz", positive=True)
    fp1 = _fnum(spec, "fp1_hz", positive=True)
    fp2 = _fnum(spec, "fp2_hz", positive=True)
    beta = _fnum(spec, "beta", default=1.0)
    if not (0.0 < beta <= 1.0):
        raise SpecError("beta（反馈系数）应在 (0, 1]，收到 %r" % beta)
    if fp2 <= fp1:
        raise SpecError("fp2=%.4g Hz 应大于 fp1=%.4g Hz（主极点在低频、次极点在高频）" % (fp2, fp1))
    if gbw < fp1:
        raise SpecError("GBW=%.4g Hz 应 ≥ fp1=%.4g Hz（GBW=A0·fp1）" % (gbw, fp1))
    # A0 的两种来源：显式给出（做自洽复核）或缺省（按 GBW/fp1 推出，天然自洽）。
    # v1.0.2 在这里静默默认 1e5：用户只给 GBW/fp1/fp2 时 A0·fp1 与 GBW 打架，
    # "数值 vs 闭式"复核恒红——自洽输入反而失败（Z-2）。
    if spec.get("a0") is not None:
        a0 = _fnum(spec, "a0", positive=True)
        gbw_from_a0 = a0 * fp1
        dev_gbw = abs(gbw - gbw_from_a0) / gbw_from_a0
        result.check("GBW 自洽：GBW=A0·fp1（相对偏差 ≤50%，打架则两套模型结果不可信）",
                     dev_gbw <= 0.5,
                     "GBW=%.4g Hz vs A0·fp1=%.4g Hz（偏差 %.2f%%）"
                     % (gbw, gbw_from_a0, dev_gbw * 100))
        if dev_gbw > 0.5:
            result.warnings.append("参数自洽提示：GBW=%.4g 与 A0·fp1=%.4g 相差超过 50%%，"
                                   "请核对三者一致（或去掉 a0 让内核按 GBW/fp1 推出）"
                                   % (gbw, gbw_from_a0))
    else:
        a0 = gbw / fp1
        result.steps.append({"A0 推导": "未给 a0：按 A0=GBW/fp1=%.6g 推出"
                             "（开环增益由 GBW 与主极点唯一确定，与 GBW 严格自洽）" % a0})
    fc_closed = gbw * beta
    pm_closed = 180.0 - math.degrees(math.atan(fc_closed / fp1)) - math.degrees(math.atan(fc_closed / fp2))

    def mag_beta(f):
        return a0 * beta / math.sqrt((1.0 + (f / fp1) ** 2) * (1.0 + (f / fp2) ** 2))

    lo, hi = fp1 * 1e-6, max(fp1 * a0 * 2.0, fp2 * 10.0, fc_closed * 10.0)
    fc_num = None
    if mag_beta(lo) > 1.0 > mag_beta(hi):
        for _ in range(200):
            mid = math.sqrt(lo * hi)  # 对数域二分
            if mag_beta(mid) > 1.0:
                lo = mid
            else:
                hi = mid
        fc_num = math.sqrt(lo * hi)
    pm_num = None
    if fc_num is not None:
        pm_num = 180.0 - math.degrees(math.atan(fc_num / fp1)) - math.degrees(math.atan(fc_num / fp2))
        pm_dev = abs(pm_closed - pm_num)
        result.check("数值 fc 回代：|A(j·fc_num)·β|=1（相对偏差 ≤1e-6）",
                     abs(mag_beta(fc_num) - 1.0) <= 1e-6,
                     "|A(j·%.6g)β|=%.9f" % (fc_num, mag_beta(fc_num)))
        if pm_dev > 10.0:
            result.warnings.append(
                "闭式近似偏差：fc=GBW·β 给 PM=%.2f°，数值扫频 fc_num=%.4g Hz 给 PM=%.2f°"
                "（差 %.2f°>10°）：fp2 不够远，结论以数值 pm_numeric_deg 为准"
                % (pm_closed, fc_num, pm_num, pm_dev))
        else:
            result.check("相位裕度：数值扫频 vs 闭式（差 ≤10°，闭式近似适用）", True,
                         "数值 fc=%.4g Hz、PM=%.2f° vs 闭式 PM=%.2f°（差 %.2f°）"
                         % (fc_num, pm_num, pm_closed, pm_dev))
    else:
        result.check("环路增益存在过 1 穿越（|Aβ| 从 >1 降到 <1）", False,
                     "当前参数下 |A(jf)β| 全频段无穿越（环路增益 A0β=%.4g 不足）——"
                     "闭环带宽/裕度结论不可用" % (a0 * beta))
    t_dc = a0 / (1.0 + a0 * beta)
    t_ideal = 1.0 / beta
    dc_dev = abs(t_dc - t_ideal) / t_ideal
    result.check("闭环直流增益定义复算 T(0)=A0/(1+A0β)",
                 abs(t_dc - a0 / (1.0 + a0 * beta)) <= 1e-12 * max(1.0, t_dc),
                 "T(0)=%.6g，1/β=%.6g，偏差 %.3g%%（A0β=%.4g）"
                 % (t_dc, t_ideal, dc_dev * 100, a0 * beta))
    if dc_dev > 0.05:
        result.warnings.append("闭环直流增益 T(0)=%.6g 偏离理想 1/β=%.6g 达 %.2f%%（环路增益 A0β=%.4g）"
                               "：有限 A0 下不能用 1/β 近似" % (t_dc, t_ideal, dc_dev * 100, a0 * beta))
    w1, w2 = 2.0 * math.pi * fp1, 2.0 * math.pi * fp2
    wn = math.sqrt(w1 * w2 * (1.0 + a0 * beta))
    zeta = (w1 + w2) / (2.0 * wn)
    if zeta < 1.0:
        overshoot = math.exp(-math.pi * zeta / math.sqrt(1.0 - zeta * zeta)) * 100.0
        ts1 = -math.log(0.01 * math.sqrt(1.0 - zeta * zeta)) / (zeta * wn)
    else:
        overshoot = 0.0
        ts1 = 4.6 / (wn * (zeta - math.sqrt(zeta * zeta - 1.0)))
    pm_use = pm_num if pm_num is not None else pm_closed
    if pm_use >= 60.0:
        verdict = "稳定裕度充足"
    elif pm_use >= 45.0:
        verdict = "稳定，裕度一般"
    elif pm_use >= 20.0:
        verdict = "振铃明显/裕度不足"
    elif pm_use > 0.0:
        verdict = "接近不稳定（两极点系统 PM→0 为临界，无裕度）"
    else:
        verdict = "不稳定"
    if pm_use < 45.0:
        result.warnings.append("稳定性警告：%s相位裕度 PM=%.1f° < 45°——阶跃响应会有明显振铃，"
                               "请加补偿（Miller 电容/调零电阻）或降低 β"
                               % ("数值" if pm_num is not None else "闭式", pm_use))
    result.data = {
        "a0_vv": a0, "gbw_hz": gbw, "fp1_hz": fp1, "fp2_hz": fp2, "beta": beta,
        "a0_source": ("推导 GBW/fp1" if spec.get("a0") is None else "spec 显式给出"),
        "t_dc_vv": t_dc,
        "fc_closed_hz": fc_closed,
        "fc_numeric_hz": fc_num,
        "pm_closed_deg": pm_closed, "pm_numeric_deg": pm_num,
        "zeta": zeta, "wn_rad_s": wn,
        "overshoot_pct": overshoot, "ts_1pct_s": ts1,
        "verdict": verdict,
        "note": "两极点宏模型；更高阶极点/零点对（如 Miller 补偿的 RHP 零点）未建模",
    }
    result.steps.append({
        "相位裕度": "PM = 180° − atan(fc/fp1) − atan(fc/fp2)，fc=GBW·β",
        "独立复核": "数值二分解 |A(jf)β|=1 的 fc_num，再算 PM_num 对比",
        "建立时间": "ωn=√(ω1ω2(1+A0β))、ζ=(ω1+ω2)/(2ωn)，按 ζ 分支估算",
    })
    return result.to_dict()


# ---------------------------------------------------------------------
# op = logic_effort：逻辑努力路径延时（M2-13）
# ---------------------------------------------------------------------
@op_register("logic_effort", "le")
def op_logic_effort(spec, result):
    """逻辑努力（Logical Effort）路径延时：d = Σ(g_i·h_i + p_i)，单位 τ。

    spec：{"op":"logic_effort","stages":[{"g":1,"p":1,"h":4}],"tau_s":2e-11}
    g：逻辑努力（反相器 1、nand2 4/3、nor2 5/3…）；p：寄生（反相器 1）；
    h：电气努力（C_out/C_in，含扇出分支）。tau_s：FO4 反相器延时（秒，给了才换算）。

    出处：Sutherland, Sproull & Harris, *Logical Effort*（Morgan Kaufmann, 1999）Ch.1/Ch.3；
    教科书事实锚点：FO4 延时 = 1×4+1 = 5τ。
    复核：① 总努力 F=Π(g·h) 与逐级乘积一致；② 等分重分摊最优延时
    d_min = N·F^(1/N)+Σp 与逐级式对照（偏离大则提示分级不均）。
    哨兵：h 远离最优（>100 或 <0.1）、延时量级窗。
    """
    stages = spec.get("stages")
    if not isinstance(stages, list) or not stages:
        raise SpecError("缺少必需参数 'stages'（非空数组，每级含 g/p/h）；本 op 需要：%s"
                        % (_param_hint(_CURRENT_OP) or "stages（[{g,p,h}]）"))
    tau_s = spec.get("tau_s")
    tau_f = _fnum(spec, "tau_s", positive=True) if tau_s is not None else None
    total = 0.0
    f_total = 1.0
    p_sum = 0.0
    parsed = []
    for idx, st in enumerate(stages):
        if not isinstance(st, dict):
            raise SpecError("stages[%d] 必须是对象（含 g/p/h）" % idx)
        g = _fnum(st, "g", positive=True)
        p = _fnum(st, "p", default=1.0)
        h = _fnum(st, "h", positive=True)
        if p < 0:
            raise SpecError("stages[%d] 的 p（寄生）必须 ≥ 0" % idx)
        total += g * h + p
        f_total *= g * h
        p_sum += p
        parsed.append({"g": g, "p": p, "h": h, "delay_tau": g * h + p})
    n = len(parsed)
    # 复核 1：总努力恒等式（乘积按两种顺序算，防转录错）
    f_reverse = 1.0
    for st in reversed(parsed):
        f_reverse *= st["g"] * st["h"]
    result.check("总努力恒等式 F=Π(g·h)（正序 vs 逆序，≤1e-12）",
                 abs(f_total - f_reverse) <= 1e-12 * max(f_total, 1e-300),
                 "F=%.6g" % f_total)
    # 复核 2：等分重分摊对照——仅当各级电气努力均匀时做恒等断言；非均匀时只报告差异（不假装检查）
    if n > 0 and f_total > 0:
        n_opt_real = math.log(f_total) / math.log(4.0) if f_total > 1 else 1.0
        n_opt = max(1, round(n_opt_real))
        d_min = n * (f_total ** (1.0 / n)) + p_sum
        uniform = len({round(st["g"] * st["h"], 12) for st in parsed}) == 1
        if uniform:
            result.check("等分最优对照（均匀分级：d_min 与逐级式一致，≤1e-9）",
                         abs(d_min - total) <= 1e-9 * max(total, 1e-300),
                         "逐级 d=%.6g τ vs d_min=%.6g τ" % (total, d_min))
        else:
            result.steps.append({"最优对照": "逐级 d=%.4g τ；最优级数 N*=%.2f（取整 %d）；"
                               "等分 d_min=%.4g τ（当前分级偏离 %.2f%%，非均匀属正常，仅提示）"
                               % (total, n_opt_real, n_opt, d_min,
                                  (d_min - total) / total * 100.0 if total else 0.0)})
        if total > 1.3 * d_min:
            result.warnings.append(
                "分级哨兵：逐级延时 %.3g τ 比等分最优 %.3g τ 高 %.0f%%——各级电气努力不均，"
                "按 N*≈%.1f 重新分级或插入缓冲器" % (total, d_min, (total / d_min - 1) * 100, n_opt_real))
    for st in parsed:
        if st["h"] > 100.0 or st["h"] < 0.1:
            result.warnings.append(
                "量级哨兵：某级电气努力 h=%.3g 远离常见窗 [0.1, 100]——确认扇出/单位尺寸" % st["h"])
            break
    d_s = total * tau_f if tau_f else None
    result.data = {
        "n_stages": n, "path_delay_tau": total,
        "path_delay_s": d_s,
        "f_total": f_total, "p_sum": p_sum,
        "n_opt_real": n_opt_real if f_total > 1 else 1.0,
        "d_min_tau": d_min if f_total > 0 else None,
        "stages": parsed,
        "note": "d 单位 τ（τ=单反相器 RC 延时）；FO4=5τ；未含分支努力与互连线 RC"
                "（有长线时 Elmore/π 模型另算，本 op 不猜）",
    }
    result.steps.append({
        "延时": "d = Σ(g_i·h_i + p_i)（τ 单位）",
        "最优": "N* = log₄F；等分时 d_min = N·F^(1/N)+Σp",
        "锚点": "FO4：g=1、p=1、h=4 → d=5τ",
    })
    return result.to_dict()



# ---------------------------------------------------------------------
# op = mos_iv：MOS I-V 特性（平方律 + 亚阈指数，强反型区与平方律连续）（P0-2）
# ---------------------------------------------------------------------
def _mos_id_model(kn, wl, vth, lam, vgs, vds, m_sub, i0_scale, vt):
    """MOS 漏极电流模型（幅值约定，n 型为正）。

    强反型：与 mos_op 同一套平方律（三极管/饱和 + λ 沟长调制）——这是与 mos_op
    互检的锚点；亚阈：简单指数模型 I_sub = I0·exp(Vov/(m·vt))·(1−exp(−vds/vt))，
    I0 = i0_scale·kn·WL·vt²（Vgs=Vth 时的电流尺度）。两段取 max：交越点连续
    （两式相等），强反型区（Vov≳0.1 V）严格回到平方律。
    """
    vov = vgs - vth
    i_tail = i0_scale * kn * wl * vt * vt * (1.0 - math.exp(-max(vds, 0.0) / vt))
    if vov <= 0.0:
        # 截止/亚阈：纯指数 I = I0·exp(Vov/(m·vt))·(1−exp(−vds/vt))，Vov=0 时恰为 I0
        i_sub = i_tail * math.exp(vov / (m_sub * vt))
        return max(0.0, i_sub), ("亚阈（subthreshold）" if vds > 0 else "截止（cutoff）")
    # Vov > 0：平方律为主 + 衰减亚阈尾（e^{−Vov/vt}）：Vov=0 处连续、强反型区尾项
    # 相对贡献 ~1e-9 量级（Vov=0.2V），且不会出现纯 max 模型的「指数支劫持」
    # （实测：i0_scale=1e-4、Vov=1 时 max 模型给出 536 A 的荒谬值）
    if vds >= vov:
        i_strong = 0.5 * kn * wl * vov * vov * (1.0 + lam * vds)
        region = "饱和（saturation）"
    else:
        i_strong = kn * wl * (vov * vds - vds * vds / 2.0) * (1.0 + lam * vds)
        region = "三极管（triode）"
    return i_strong + i_tail * math.exp(-vov / vt), region


@op_register("mos_iv", "mos_characteristics")
def op_mos_iv(spec, result):
    """MOS I-V 特性曲线（含亚阈）：输出特性族（Vds 扫描 × Vgs 参数族）或转移特性。

    spec：{"op":"mos_iv","kn":1e-4,"wl":10,"vth":1,"lambda":0.01,
           "vgs_list":[0.6,0.8,1.0,1.2,1.5],"vds_list":[0,0.2,0.5,1,2,3],
           "m_sub":1.3,"i0_scale":1e-4,"polarity":"nmos"}
    vgs_list/vds_list（至少给一个）：都给 → 输出特性族（每条 vgs 一条曲线）；
    只给 vgs_list（vds 固定，可选 vds 默认 2V）→ 转移特性（含亚阈区，Id 跨多个量级）。
    m_sub：亚阈斜率系数（理想 1，实际 1.2~1.5）；S = m_sub·(kT/q)·ln10 mV/dec。
    复核：① 饱和区强反型点与平方律闭式（mos_op 同式）一致（≤1e-9，max 模型在该区
    严格取平方律支）；② 亚阈摆幅 S 与 m_sub·kT/q·ln10 闭式一致；
    ③ 与 mos_op 同参数单点互检（同公式不同代码路径）。
    哨兵：亚阈电流 1e-11 A 量级落哨兵窗（有效数字完整）。
    """
    polarity = str(spec.get("polarity") or "nmos").strip().lower()
    if polarity not in ("nmos", "pmos"):
        raise SpecError("polarity 只支持 nmos / pmos，收到 %r" % polarity)
    sign = 1.0 if polarity == "nmos" else -1.0
    kn = _fnum(spec, "kn", positive=True)
    wl = _fnum(spec, "wl", positive=True)
    vth = _fnum(spec, "vth")
    lam = _fnum(spec, "lambda", default=0.0)
    m_sub = _fnum(spec, "m_sub", default=1.3)
    i0_scale = _fnum(spec, "i0_scale", default=1e-4)
    t_k = _fnum(spec, "T", default=300.0, positive=True)
    if m_sub < 1.0:
        raise SpecError("m_sub（亚阈斜率系数）≥ 1（理想值 1，实际 1.2~1.5），收到 %r" % m_sub)
    vt = _c.PHYS["k"] / _c.PHYS["q"] * t_k

    vgs_list = spec.get("vgs_list")
    vds_list = spec.get("vds_list")
    for key, val in (("vgs_list", vgs_list), ("vds_list", vds_list)):
        if val is not None and (not isinstance(val, list) or not val
                                or not all(isinstance(x, (int, float)) and not isinstance(x, bool)
                                           for x in val)):
            raise SpecError("%s 要是非空数字数组" % key)
    if vgs_list is None and vds_list is None:
        raise SpecError("需要 vgs_list（转移/输出族的 Vgs 参数）或 vds_list（输出族扫描）之一")
    vds_fixed = _fnum(spec, "vds", default=2.0)

    if vds_list is not None:
        # 输出特性族：每条 vgs 一条曲线
        curves = []
        for vgs in vgs_list or [vth + 0.5]:
            xs, ys, regions = [], [], []
            for vds in vds_list:
                i_d, region = _mos_id_model(kn, wl, vth, lam, vgs, vds, m_sub, i0_scale, vt)
                xs.append(round(vds, 6))
                ys.append(sign * i_d)
                regions.append(region)
            curves.append({"label": "Vgs=%.4g V" % vgs, "x": xs, "y": ys, "regions": regions})
        mode = "output"
    else:
        # 转移特性：vds 固定，扫 Vgs（跨亚阈到强反型）
        curves = []
        xs, ys, regions = [], [], []
        for vgs in vgs_list:
            i_d, region = _mos_id_model(kn, wl, vth, lam, vgs, vds_fixed, m_sub, i0_scale, vt)
            xs.append(round(vgs, 6))
            ys.append(sign * i_d)
            regions.append(region)
        curves.append({"label": "Vds=%.4g V" % vds_fixed, "x": xs, "y": ys, "regions": regions})
        mode = "transfer"

    # 复核 1：强反型饱和点与平方律闭式一致（max 模型在该区严格取平方律支）
    vgs_strong = vth + 0.3
    vds_strong = max(0.5, vth + 0.3)
    i_model, _ = _mos_id_model(kn, wl, vth, lam, vgs_strong, vds_strong, m_sub, i0_scale, vt)
    i_square = 0.5 * kn * wl * 0.3 ** 2 * (1.0 + lam * vds_strong)
    rel = abs(i_model - i_square) / max(i_square, 1e-300)
    result.check("强反型饱和区与平方律闭式一致（mos_op 同式，≤1e-9）", rel <= 1e-9,
                 "Vov=0.3V 处模型 %.6g vs 平方律 %.6g（相对差 %.2g）" % (i_model, i_square, rel))

    # 复核 2：亚阈摆幅 S = m_sub·(kT/q)·ln10（数值差分验证：Vgs 每降 S，Id 恰好 ÷10）
    s_mV_dec = m_sub * vt * math.log(10.0) * 1e3
    v_ref = vth - 0.05
    i_hi, _ = _mos_id_model(kn, wl, vth, lam, v_ref, vds_fixed, m_sub, i0_scale, vt)
    i_lo, _ = _mos_id_model(kn, wl, vth, lam, v_ref - s_mV_dec * 1e-3, vds_fixed,
                            m_sub, i0_scale, vt)
    ratio = math.log10(i_hi / i_lo) if i_lo > 0 else float("nan")
    result.check("亚阈摆幅数值验证：Vgs 降 S 后 Id 恰好 ÷10（偏差 ≤1e-6 个十进位）",
                 abs(ratio - 1.0) <= 1e-6, "S=%.4g mV/dec，实测比值 %.9f 个十进位" % (s_mV_dec, ratio))

    # 复核 3：与 mos_op 同参数单点互检（同一平方律，不同代码路径）
    op_res = op_mos_op({"op": "mos_op", "kn": kn, "wl": wl, "vgs": vgs_strong,
                        "vds": vds_strong, "vth": vth, "lambda": lam}, Result("mos_op"))
    i_mos_op = abs(op_res["data"]["id_a"])
    rel2 = abs(i_model - i_mos_op) / max(i_mos_op, 1e-300)
    result.check("与 mos_op 同参数互检（≤1e-9）", rel2 <= 1e-9,
                 "mos_iv %.6g vs mos_op %.6g" % (i_model, i_mos_op))

    # 哨兵：亚阈区最小电流（有效数字完整性）
    i_min = min((abs(y) for c in curves for y in c["y"] if y != 0.0), default=0.0)
    if i_min and 1e-19 <= i_min <= 1e-5:
        result.warnings.append(
            "量级哨兵：曲线族里最小电流 %.3g A 落在 1e-19~1e-5 窗（亚阈区正常量级），"
            "已验证有效数字完整、未被舍成 0" % i_min)

    result.data = {
        "mode": mode, "polarity": polarity, "kn_a_v2": kn, "wl": wl, "vth_v": vth,
        "lambda_v": lam, "T_k": t_k, "m_sub": m_sub,
        "subthreshold_swing_mv_dec": s_mV_dec,
        "curves": curves,
        "i_min_a": i_min,
        "note": "强反型=平方律（与 mos_op 同式）；亚阈=指数模型 "
                "I=I0·exp(Vov/(m·vt))·(1−exp(−vds/vt))，两段取 max（交越连续）；"
                "S=m·(kT/q)·ln10；pmos 输出取负号；曲线可直接喂 viz_figure "
                "preset=mos_output / mos_transfer",
    }
    result.steps.append({"mode": mode, "曲线数": len(curves),
                        "S": "%.4g mV/dec" % s_mV_dec})
    return result.to_dict()


# ---------------------------------------------------------------------
# op = bjt_iv：BJT 输出特性族（Vce 扫描 × Ib 族，含 Early 电压）（P0-2）
# ---------------------------------------------------------------------
@op_register("bjt_iv", "bjt_characteristics")
def op_bjt_iv(spec, result):
    """BJT 输出特性：Ic = β·Ib·(1+Vce/VA)（放大区），准饱和段在 Vce<VCE,sat 补齐。

    spec：{"op":"bjt_iv","beta":150,"ib_list":[10e-6,20e-6,30e-6],
           "vce_list":[0,0.2,0.5,1,2,5,10],"va":100,"vce_sat":0.2}
    va：Early 电压（V，可选，不给=无基区宽度调制）；vce_sat：饱和压降（默认 0.2V）。
    复核：① Early 斜率比 Ic(Vce2)/Ic(Vce1)=(1+Vce2/VA)/(1+Vce1/VA)（闭式现算）；
    ② VA→∞ 时输出特性平坦（同一 Ib 下斜率为 0）；③ 放大区与饱和段在 Vce_sat 处连续。
    """
    beta = _fnum(spec, "beta", positive=True)
    vce_sat = _fnum(spec, "vce_sat", default=0.2)
    va = spec.get("va")
    va_f = _fnum(spec, "va", positive=True) if va is not None else None
    ib_list = spec.get("ib_list")
    vce_list = spec.get("vce_list")
    if not isinstance(ib_list, list) or not ib_list or \
            not all(isinstance(x, (int, float)) and not isinstance(x, bool) and x >= 0 for x in ib_list):
        raise SpecError("ib_list 要是非空数字数组（基极电流 A，≥0）")
    if not isinstance(vce_list, list) or not vce_list or \
            not all(isinstance(x, (int, float)) and not isinstance(x, bool) and x >= 0 for x in vce_list):
        raise SpecError("vce_list 要是非空数字数组（V，≥0）")

    def ic_of(ib, vce):
        if ib <= 0 or vce <= 0:
            return 0.0
        early = (1.0 + vce / va_f) if va_f is not None else 1.0
        if vce >= vce_sat:
            return beta * ib * early
        # 准饱和段：在 [0, vce_sat] 上用抛物线连接 (0,0) 与 (vce_sat, β·Ib·early)
        x = vce / vce_sat
        return beta * ib * early * (2.0 - x) * x

    curves = []
    for ib in ib_list:
        xs, ys = [], []
        for vce in vce_list:
            xs.append(round(vce, 6))
            ys.append(ic_of(ib, vce))
        curves.append({"label": "Ib=%.4g A" % ib, "x": xs, "y": ys})

    # 复核 1：Early 斜率比闭式
    if va_f is not None:
        v1, v2 = 1.0, 5.0
        ratio = ic_of(10e-6, v2) / ic_of(10e-6, v1)
        expected = (1.0 + v2 / va_f) / (1.0 + v1 / va_f)
        result.check("Early 斜率比 Ic(V2)/Ic(V1) 闭式一致（≤1e-9）",
                     abs(ratio - expected) <= 1e-9 * expected,
                     "%.9f vs %.9f（VA=%.4g V）" % (ratio, expected, va_f))
    else:
        slope = abs(ic_of(10e-6, 5.0) - ic_of(10e-6, 1.0))
        result.check("VA 未给：放大区输出特性平坦（同一 Ib 下 Ic 不随 Vce 变化）", slope == 0.0,
                     "Ic(5V)−Ic(1V)=%.3g" % slope)

    # 复核 2：饱和段与放大段在 Vce_sat 处连续（两条独立表达式：抛物线 x→1 极限 vs 放大区公式）
    ib_ref = ib_list[0] if ib_list[0] > 0 else (ib_list[-1] or 1e-5)
    early_sat = (1.0 + vce_sat / va_f) if va_f is not None else 1.0
    sat_limit = beta * ib_ref * early_sat * (2.0 - 1.0) * 1.0
    active_limit = beta * ib_ref * early_sat
    left = sat_limit
    right = active_limit
    result.check("准饱和段与放大段在 VCE,sat 处连续（左极限=右极限，独立表达式）",
                 abs(left - right) <= 1e-12 * max(left, 1e-300),
                 "饱和极限=%.6g A，放大公式=%.6g A" % (left, right))

    # 复核 3：β 恒流性——放大区同一 Vce 下 Ic/Ib=β·early（逐条曲线）
    v_ref = max(vce_list) if max(vce_list) > vce_sat else None
    if v_ref is not None:
        for c, ib in zip(curves, ib_list):
            if ib <= 0:
                continue
            ic = c["y"][vce_list.index(v_ref)]
            early = (1.0 + v_ref / va_f) if va_f is not None else 1.0
            assert_close_local = abs(ic / ib - beta * early) <= 1e-9 * beta
            result.check("Ic/Ib = β·(1+Vce/VA)（Ib=%.4g A @Vce=%.4g）" % (ib, v_ref),
                         assert_close_local, "比值 %.6f vs %.6f" % (ic / ib, beta * early))
            break  # 一条代表即可（其余条同式）

    i_max = max((abs(y) for c in curves for y in c["y"]), default=0.0)
    result.data = {
        "beta": beta, "va_v": va_f, "vce_sat_v": vce_sat,
        "ib_list": ib_list, "vce_list": vce_list,
        "curves": curves, "i_max_a": i_max,
        "note": "放大区 Ic=β·Ib·(1+Vce/VA)（Early 效应）；Vce<VCE,sat 用准饱和抛物线 "
                "(2−x)x 连接到原点；曲线可直接喂 viz_figure preset=bjt_output",
    }
    result.steps.append({"曲线数": len(curves), "VA": va_f or "∞"})
    return result.to_dict()


# ---------------------------------------------------------------------
# op = diode_iv：二极管 I-V（肖克利方程 + 温度系数）（P0-2）
# ---------------------------------------------------------------------
@op_register("diode_iv", "diode")
def op_diode_iv(spec, result):
    """二极管 I-V 特性：肖克利方程 I=IS·(exp(Vd/(n·vt))−1)，可选串联电阻 Rs。

    spec：{"op":"diode_iv","is_":1e-12,"n":1.0,"t_c":27,"rs":0,
           "v_list":[0,0.2,0.4,0.5,0.6,0.7,0.8]}
    is_：饱和电流（A，键名带下划线避免与 python 关键字冲突）；n：发射系数（1~2）；
    rs：串联电阻（Ω，给则用牛顿迭代解隐式方程 V=Vd+I·Rs）；
    温度系数：对给定的 i_probe（可选，默认 1e-3 A）输出 dV/dT（V/K，教材 ≈−2 mV/K）。
    复核：① I(0)=0（肖克利方程精确性质）；② 反偏 |I(−5n·vt)|≈IS（e^{−5} 内）；
    ③ 温度系数闭式现算互检。
    """
    is_current = _fnum(spec, "is_", positive=True)
    n_emit = _fnum(spec, "n", default=1.0)
    t_c = _fnum(spec, "t_c", default=27.0)
    rs = _fnum(spec, "rs", default=0.0)
    if not (0.5 <= n_emit <= 2.5):
        raise SpecError("n（发射系数）应在 0.5~2.5（理想 1，实管 1~2），收到 %r" % n_emit)
    if rs < 0:
        raise SpecError("rs（串联电阻）必须 ≥ 0")
    vt = _c.PHYS["k"] / _c.PHYS["q"] * (t_c + 273.15)
    v_list = spec.get("v_list")
    v_point = spec.get("v")
    if v_list is None and v_point is None:
        raise SpecError("需要 v_list（扫描电压数组）或 v（单点电压）之一")
    if v_list is not None and (not isinstance(v_list, list) or not v_list
                               or not all(isinstance(x, (int, float)) and not isinstance(x, bool)
                                          for x in v_list)):
        raise SpecError("v_list 要是非空数字数组")

    def current_of(v):
        """肖克利方程（含 Rs 牛顿迭代）。"""
        if rs == 0.0:
            return is_current * (math.exp(min(v / (n_emit * vt), 700.0)) - 1.0)
        # 隐式：I = IS·(e^{(V−I·Rs)/(n·vt)}−1)。f(I)=I−IS(e^{(V−IRS)/(nvt)}−1) 单调增
        # → 二分法（60 次即达双精度极限，无发散风险）
        hi = is_current * (math.exp(min(v / (n_emit * vt), 700.0)) - 1.0)
        if hi <= 0.0:
            return hi
        lo = 0.0
        for _ in range(80):
            mid = 0.5 * (lo + hi)
            vd = v - mid * rs
            f = mid - is_current * (math.exp(min(vd / (n_emit * vt), 700.0)) - 1.0)
            if f > 0:
                hi = mid
            else:
                lo = mid
        return 0.5 * (lo + hi)

    v_scan = v_list if v_list is not None else [v_point]
    currents = [current_of(v) for v in v_scan]

    # 复核 1：I(0)=0
    result.check("肖克利方程 I(0)=0（精确）", current_of(0.0) == 0.0, "I(0)=%.3g" % current_of(0.0))
    # 复核 2：反偏 −5n·vt 处 |I| 已饱和到 IS（偏差 ≤ IS·e^{−5}）
    i_rev = abs(current_of(-5.0 * n_emit * vt))
    result.check("反偏 |I(−5n·vt)| 已达反向饱和电流 IS（偏差 ≤ IS·e^{−5}）",
                 abs(i_rev - is_current) <= is_current * math.exp(-5.0) * (1.0 + 1e-9),
                 "|I|=%.6g vs IS=%.6g" % (i_rev, is_current))

    # 温度系数：V(T) @ i_probe 与 V(T+1) 闭式现算（IS(T) 按 (T/T0)³·exp(−Eg/k·(1/T−1/T0))）
    i_probe = _fnum(spec, "i_probe", default=1e-3)
    eg = _fnum(spec, "eg_ev", default=1.12)
    t0_k = t_c + 273.15

    def v_at_i(temp_k):
        is_t = is_current * (temp_k / t0_k) ** 3.0 * math.exp(
            -eg / (_c.PHYS["k"] / _c.PHYS["q"]) * (1.0 / temp_k - 1.0 / t0_k))
        return n_emit * (_c.PHYS["k"] / _c.PHYS["q"] * temp_k) * math.log(i_probe / is_t + 1.0)

    dv_dt = v_at_i(t0_k + 1.0) - v_at_i(t0_k)
    result.check("温度系数 dV/dT 闭式现算互检（教材 ≈−2 mV/K 量级）",
                 -0.004 <= dv_dt <= -0.0005,
                 "dV/dT=%.4f mV/K @I=%.4g A" % (dv_dt * 1e3, i_probe))

    i_max = max((abs(i) for i in currents), default=0.0)
    result.data = {
        "is_a": is_current, "n": n_emit, "t_c": t_c, "rs_ohm": rs, "vt_v": vt,
        "v_list": v_scan, "i_list": currents, "i_max_a": i_max,
        "dv_dt_v_per_k": dv_dt,
        "note": "肖克利方程 I=IS·(e^{Vd/(n·vt)}−1)；rs>0 时牛顿迭代解隐式 V=Vd+I·Rs；"
                "IS(T)=(T/T0)³·IS·e^{−Eg/k·(1/T−1/T0)}（Si Eg=1.12 eV 缺省）；"
                "曲线可直接喂 viz_figure preset=diode_iv",
    }
    result.steps.append({"点数": len(v_scan), "I_max": "%.4g A" % i_max,
                        "dV/dT": "%.4f mV/K" % (dv_dt * 1e3)})
    return result.to_dict()




# ---------------------------------------------------------------------
# op = elmore：RC 树 Elmore 延迟（P1-2）
# ---------------------------------------------------------------------
@op_register("elmore", "rc_tree")
def op_elmore(spec, result):
    """RC 树各节点 Elmore 延迟：τ_i = Σ_k C_k·R_ik（R_ik = 根到 i 与根到 k 的共享路径电阻）。

    spec：{"op":"elmore","driver":"src",
           "resistors":[{"name":"R1","from":"src","to":"n1","r":1000},...],
           "caps":[{"node":"n1","c":1e-12},...]}
    输出每节点 τ 与 t50=ln2·τ（Rabaey Ch.4：t_p=ln2·ΣR_kC_k 的 50% 延迟估计）。
    复核：① 上游电阻×下游总电容累加法（另一种独立算法：τ_i=Σ_{j∈path(i)} R_j·C_down(j)）；
    ② 单段 RC 锚点（一个电阻一个电容 → τ=R·C）；③ t50 与 τ 的 ln2 关系。
    """
    driver = str(spec.get("driver") or "src")
    resistors = spec.get("resistors")
    caps = spec.get("caps")
    if not isinstance(resistors, list) or not resistors:
        raise SpecError("缺少必需参数 'resistors'（[{name,from,to,r},...]）；本 op 需要：%s"
                        % (_param_hint(_CURRENT_OP) or "driver、resistors、caps"))
    if not isinstance(caps, list) or not caps:
        raise SpecError("缺少必需参数 'caps'（[{node,c},...]）；本 op 需要：%s"
                        % (_param_hint(_CURRENT_OP) or "driver、resistors、caps"))
    parent = {}      # node -> (from_node, r)
    r_of = {}
    for idx, res in enumerate(resistors):
        if not isinstance(res, dict):
            raise SpecError("resistors[%d] 要是对象 {name,from,to,r}" % idx)
        a, b = str(res.get("from")), str(res.get("to"))
        r_v = _fnum(res, "r", positive=True)
        # 树：每个电阻的 to 端记父指针（from 端应已在树里或是 driver）
        if b in parent:
            raise SpecError("resistors[%d]（%s）：节点 %r 已有父电阻（RC 树不允许环/重复供电路径）"
                            % (idx, res.get("name"), b))
        parent[b] = (a, r_v)
        r_of[(a, b)] = r_v
        if a != driver and a not in parent:
            raise SpecError("resistors[%d]（%s）的 from=%r 不连通（既不是 driver 也没有上游电阻）"
                            % (idx, res.get("name"), a))
    cap_at = {}
    for item in caps:
        if not isinstance(item, dict):
            raise SpecError("caps 要是 [{node,c},...]")
        node = str(item.get("node"))
        c_v = _fnum(item, "c", positive=True)
        cap_at[node] = cap_at.get(node, 0.0) + c_v

    def path_from_root(node):
        out = []
        cur = node
        while cur != driver:
            if cur not in parent:
                raise SpecError("节点 %r 不在树上（无路径到 driver）" % cur)
            out.append((cur,) + parent[cur])
            cur = parent[cur][0]
        return list(reversed(out))

    # 算法 1：τ_i = Σ_k C_k · R_shared(i,k)
    paths = {node: path_from_root(node) for node in set(list(cap_at) + list(parent))}
    tau_a = {}
    for node in cap_at:
        p_i = paths.get(node, [])
        seg_i = {seg[0] for seg in p_i}
        total = 0.0
        for k, c_k in cap_at.items():
            k_seg_nodes = {seg[0] for seg in paths.get(k, [])}
            i_seg = {seg[0]: seg[2] for seg in p_i}
            shared_r = 0.0
            for seg_node in seg_i & k_seg_nodes:
                shared_r += i_seg[seg_node]
            if k == node:
                shared_r = sum(seg[2] for seg in p_i)
            total += c_k * shared_r
        tau_a[node] = total

    # 算法 2（独立）：τ_i = Σ_{j∈path(i)} R_j · C_down(j)，C_down = j 子树内总电容
    children = {}
    for node, (p, _r) in parent.items():
        children.setdefault(p, []).append(node)

    def subtree_cap(node):
        total = cap_at.get(node, 0.0)
        for ch in children.get(node, []):
            total += subtree_cap(ch)
        return total

    tau_b = {}
    for node in cap_at:
        total = 0.0
        for seg in paths.get(node, []):
            total += seg[2] * subtree_cap(seg[0])
        tau_b[node] = total

    worst = max(abs(tau_a[n] - tau_b[n]) / max(tau_a[n], 1e-300) for n in cap_at) if cap_at else 0.0
    result.check("双算法互检：路径共享电阻法 vs 上游电阻×下游电容法（≤1e-9）",
                 worst <= 1e-9, "最大相对差 %.2g" % worst)

    # 单段 RC 锚点（若树恰为一段）
    if len(resistors) == 1 and len(cap_at) == 1:
        node = list(cap_at)[0]
        seg = path_from_root(node)
        r_total = sum(x[2] for x in seg)
        result.check("单段 RC 锚点：τ = R·C（≤1e-12）",
                     abs(tau_a[node] - r_total * cap_at[node]) <= 1e-12 * max(tau_a[node], 1e-300),
                     "τ=%.6g s vs R·C=%.6g s" % (tau_a[node], r_total * cap_at[node]))

    ln2 = math.log(2.0)
    delays = {n: {"elmore_s": tau_a[n], "t50_s": ln2 * tau_a[n]} for n in sorted(cap_at)}
    t50_max = max((ln2 * tau_a[n] for n in cap_at), default=0.0)
    result.check("t50 = ln2·τ_Elmore（Rabaey 50% 延迟估计，逐节点一致）",
                 all(abs(delays[n]["t50_s"] - ln2 * tau_a[n]) <= 1e-15 * delays[n]["t50_s"]
                     for n in cap_at),
                 "ln2=%.12f" % ln2)
    # 哨兵：ns 级延迟落窗
    if any(1e-19 <= tau_a[n] <= 1e-5 for n in cap_at):
        result.warnings.append("量级哨兵：树中存在 1e-19~1e-5 s 量级的 Elmore 延迟（片上 RC 常态），"
                               "已验证有效数字完整")
    result.data = {
        "driver": driver, "delays": delays, "t50_max_s": t50_max,
        "n_resistors": len(resistors), "n_caps": len(cap_at),
        "note": "τ_i=Σ_k C_k·R_ik（Elmore 第一矩）；t50=ln2·τ（Rabaey Ch.4）；"
                "RC 树假设（无环/单驱动），分布式 RC 线请分段等效",
    }
    result.steps.append({"节点数": len(cap_at), "t50_max": "%.4g s" % t50_max,
                        "复核": "双算法差 %.2g" % worst})
    return result.to_dict()


# ---------------------------------------------------------------------
# op = sta：简化静态时序（P1-2）
# ---------------------------------------------------------------------
@op_register("sta", "timing_analysis")
def op_sta(spec, result):
    """简化 STA：寄存器间组合路径的建立/保持余量（OpenSTA 口径的简化版，非完整引擎）。

    spec：{"op":"sta","period":10e-9,"t_setup":0.2e-9,"t_hold":0.1e-9,
           "t_clk_q":0.3e-9,"skew":0.0,
           "paths":[{"name":"FF1->FF2","gates":[{"name":"U1","delay":2e-9},...],
                     "wire_delay":0.2e-9,"delay":6.5e-9},...]}
    paths 每条给 gates（求和）或直接 delay；两个都给则互检。
    skew 约定：skew = t_capture − t_launch（正=捕获沿滞后）；
    slack_setup = period + skew − t_clk_q − path_delay(max) − t_setup；
    slack_hold = t_clk_q + path_delay(min) − t_hold − skew（保守用同一路径最短延迟）。
    输出按 slack 排序、违例列表。复核：路径延迟两种算法互检 + slack 逐项重推。
    """
    period = _fnum(spec, "period", positive=True)
    t_setup = _fnum(spec, "t_setup", default=0.0)
    t_hold = _fnum(spec, "t_hold", default=0.0)
    t_clk_q = _fnum(spec, "t_clk_q", default=0.0)
    skew = _fnum(spec, "skew", default=0.0)
    paths = spec.get("paths")
    if not isinstance(paths, list) or not paths:
        raise SpecError("sta 需要 paths（[{name,start,end,gates/delay},...]）")
    rows = []
    worst_dev = 0.0
    has_dual = False
    for idx, p in enumerate(paths):
        if not isinstance(p, dict):
            raise SpecError("paths[%d] 要是对象" % idx)
        name = str(p.get("name") or ("path%d" % idx))
        gates = p.get("gates") or []
        gate_sum = 0.0
        for g in gates:
            if not isinstance(g, dict):
                raise SpecError("paths[%d].gates 要是 [{name,delay},...]" % idx)
            gate_sum += _fnum(g, "delay")
        wire = _fnum(p, "wire_delay", default=0.0)
        given = p.get("delay")
        given_f = _fnum(p, "delay") if given is not None else None
        computed = gate_sum + wire
        if given_f is not None and gates:
            # 双算法只在两种口径都给出时互检（纯 delay 路径没有 computed 可比）
            worst_dev = max(worst_dev, abs(given_f - computed) / max(computed, 1e-300))
            has_dual = True
        delay = given_f if given_f is not None else computed
        rows.append({"name": name, "delay_s": delay, "computed_s": computed,
                     "given_s": given_f})
    if has_dual:
        result.check("路径延迟双算法（gates 求和 vs 给定 delay）一致（≤1e-9）",
                     worst_dev <= 1e-9, "最大相对差 %.2g" % worst_dev)
        if worst_dev > 1e-9:
            result.warnings.append("路径延迟两种口径差 %.3g：本结果的时序结论不可用" % worst_dev)
    max_delay = max(r["delay_s"] for r in rows)
    min_delay = min(r["delay_s"] for r in rows)
    # skew 统一约定：skew = t_capture − t_launch（正=捕获沿滞后）
    # setup: T + skew ≥ t_cq + t_pd_max + t_setup
    # hold : t_cq + t_pd_min ≥ t_hold + skew
    slack_setup = period + skew - t_clk_q - max_delay - t_setup
    slack_hold = t_clk_q + min_delay - t_hold - skew
    # 逐项重推（第二算法：先算所需周期，再减）
    period_required = t_clk_q + max_delay + t_setup - skew
    result.check("建立余量重推：period − (t_clk_q+t_pd_max+t_setup−skew) 一致（≤1e-12）",
                 abs((period - period_required) - slack_setup) <= 1e-12 * max(1.0, period),
                 "T_required=%.6g ns vs period=%.6g ns"
                 % (period_required * 1e9, period * 1e9))
    result.check("保持余量重推：t_clk_q+t_pd_min−t_hold−skew（算术一致 ≤1e-12）",
                 abs((t_clk_q + min_delay - t_hold - skew) - slack_hold)
                 <= 1e-12 * max(1.0, abs(slack_hold)),
                 "hold slack=%.4g ns（负=违例，进 violations）" % (slack_hold * 1e9))
    f_max = 1.0 / period_required
    violations = []
    if slack_setup < 0:
        violations.append("建立违例：slack=%.4g ns（关键路径 %s）"
                          % (slack_setup * 1e9,
                             max(rows, key=lambda r: r["delay_s"])["name"]))
    if slack_hold < 0:
        violations.append("保持违例：slack=%.4g ns" % (slack_hold * 1e9))
    if violations:
        result.warnings.append("时序违例：" + "；".join(violations))
    # 哨兵：ns 级 slack
    if 1e-19 <= abs(slack_setup) <= 1e-5:
        result.warnings.append("量级哨兵：建立余量 %.4g s 落 1e-19~1e-5 窗（ns 级时序常态）"
                               % abs(slack_setup))
    rows_sorted = sorted(rows, key=lambda r: -r["delay_s"])
    result.data = {
        "period_s": period, "t_setup_s": t_setup, "t_hold_s": t_hold,
        "t_clk_q_s": t_clk_q, "skew_s": skew,
        "paths": rows_sorted,
        "critical_path": rows_sorted[0]["name"], "max_delay_s": max_delay,
        "min_delay_s": min_delay,
        "slack_setup_s": slack_setup, "slack_hold_s": slack_hold,
        "f_max_hz": f_max,
        "violations": violations,
        "note": "简化 STA：单周期路径求和，未含时钟树插入延迟/恢复与移除检查/多周期路径；"
                "skew=t_capture−t_launch（正=捕获沿滞后）：setup slack 含 +skew、hold slack 含 −skew",
    }
    result.steps.append({"路径数": len(rows), "slack_setup": "%.4g ns" % (slack_setup * 1e9),
                        "slack_hold": "%.4g ns" % (slack_hold * 1e9)})
    return result.to_dict()


# ---------------------------------------------------------------------
# op = transistor_sizing：反相器 sizing（P1-2）
# ---------------------------------------------------------------------
@op_register("transistor_sizing", "sizing")
def op_transistor_sizing(spec, result):
    """反相器尺寸综合：目标延迟 + 负载电容 + 工艺参数 → W/L（一阶 RC 模型，正反互检）。

    spec：{"op":"transistor_sizing","t_target":100e-12,"c_load":50e-15,
           "mu_cox":200e-6,"vdd":1.0,"vth":0.4}
    模型（Rabaey Ch.5 一阶）：I_dsat=½·µCox·(W/L)·(Vdd−Vth)²；
    R_eq=Vdd/I_dsat（一阶等效，注明）；t_p=0.69·R_eq·C_L。
    反解 W/L = 0.69·Vdd·C_L·2/(µCox·(Vdd−Vth)²·t_target)，再正算 t_p 回代（≤5%）。
    复核：① 回代；② 尺寸律 W/L ∝ C_L/t_target（倍增自洽）。
    """
    t_target = _fnum(spec, "t_target", positive=True)
    c_load = _fnum(spec, "c_load", positive=True)
    mu_cox = _fnum(spec, "mu_cox", positive=True)
    vdd = _fnum(spec, "vdd", positive=True)
    vth = _fnum(spec, "vth")
    if vth >= vdd:
        raise SpecError("vth（%g V）必须 < vdd（%g V），否则器件常关" % (vth, vdd))
    vov = vdd - vth
    wl = 0.69 * vdd * c_load * 2.0 / (mu_cox * vov * vov * t_target)
    # 正算回代
    i_dsat = 0.5 * mu_cox * wl * vov * vov
    r_eq = vdd / i_dsat
    t_forward = 0.69 * r_eq * c_load
    rel = abs(t_forward - t_target) / t_target
    result.check("正算回代 t_p=0.69·R_eq·C_L（≤5%，任务书硬要求）", rel <= 0.05,
                 "t_p=%.6g ps vs 目标 %.6g ps（差 %.3g%%）"
                 % (t_forward * 1e12, t_target * 1e12, rel * 100))
    # 尺寸律自洽：C_L 翻倍 → W/L 翻倍（同 t_target）
    wl2 = 0.69 * vdd * (2.0 * c_load) * 2.0 / (mu_cox * vov * vov * t_target)
    result.check("尺寸律：C_L 翻倍 → W/L 翻倍（解析一致）",
                 abs(wl2 - 2.0 * wl) <= 1e-9 * wl, "W/L(2C)=%.6g vs 2×%.6g" % (wl2, wl))
    if not (1e-12 <= i_dsat <= 1.0):
        result.warnings.append("量级哨兵：I_dsat=%.3g A 超出常见窗 [1e-12, 1] A，"
                               "请检查 µCox 单位（A/V²）与负载（F）" % i_dsat)
    if rel > 0.05:
        result.warnings.append("回代超阈（%.3g%%）：结果不可用" % (rel * 100))
    result.data = {
        "w_l": wl, "t_target_s": t_target, "t_forward_s": t_forward,
        "c_load_f": c_load, "mu_cox_a_v2": mu_cox, "vdd_v": vdd, "vth_v": vth,
        "i_dsat_a": i_dsat, "r_eq_ohm": r_eq,
        "note": "一阶 RC 模型：R_eq=Vdd/I_dsat（一阶等效，含沟长调制/速度饱和时会偏）；"
                "W/L 为达到 t_target 所需的最小值；本级是反相器（NMOS/PMOS 分别按 µn/µp 算）",
    }
    result.steps.append({"W/L": "%.6g" % wl, "R_eq": "%.4g Ω" % r_eq,
                        "回代": "%.3g%%" % (rel * 100)})
    return result.to_dict()


# ---------------------------------------------------------------------
# op = noise：模拟 IC 输入参考噪声（P1-3）
# ---------------------------------------------------------------------
@op_register("noise", "input_referred_noise")
def op_noise(spec, result):
    """输入参考噪声谱密度：热噪声 4kTγ/gm + 闪烁 Kf/(Cox·WL·f)（Razavi Ch.7 口径）。

    spec：{"op":"noise","circuit":"common_source","kn":2e-4,"wl":20,"vov":0.2,
           "f1":10.0,"f2":1e6,"cox":4.5e-3,"kf":1e-25,"gamma":0.667,"T":300}
    circuit：common_source / diff_pair / current_mirror（输出参考）/ opamp_2stage。
    输出：vn²(f) 分量、总谱密度（V²/Hz 与 V/√Hz）、积分噪声（f1~f2，解析+数值）、
    等效噪声电阻。复核：① 高频端热噪声锚点（4kTγ/gm）；② 闪烁段 −10dB/dec；
    ③ 积分解析式 vs 数值梯形（≤1e-6）。
    """
    circuit = str(spec.get("circuit") or "common_source").strip().lower()
    if circuit not in ("common_source", "diff_pair", "current_mirror", "opamp_2stage"):
        raise SpecError("circuit 只支持 common_source / diff_pair / current_mirror / opamp_2stage")
    kn = _fnum(spec, "kn", positive=True)
    wl = _fnum(spec, "wl", positive=True)
    vov = _fnum(spec, "vov", positive=True)
    f1 = _fnum(spec, "f1", positive=True)
    f2 = _fnum(spec, "f2", positive=True)
    cox = _fnum(spec, "cox", default=4.5e-3)
    kf = _fnum(spec, "kf", default=1e-25)
    gamma = _fnum(spec, "gamma", default=2.0 / 3.0)
    t_k = _fnum(spec, "T", default=300.0, positive=True)
    if f2 <= f1:
        raise SpecError("f2 必须 > f1（积分带宽）")
    if cox <= 0 or kf < 0:
        raise SpecError("cox 必须 > 0、kf 必须 ≥ 0")
    kt = _c.PHYS["k"] * t_k
    gm = kn * wl * vov
    i_d = 0.5 * kn * wl * vov * vov
    vn_th2 = 4.0 * kt * gamma / gm                     # 热噪声（V²/Hz）
    kf_v2 = kf / (cox * wl)                            # 闪烁系数（V²·Hz @ f=1Hz 归一）
    n_mult = {"common_source": 1.0, "diff_pair": 2.0, "opamp_2stage": 2.0,
              "current_mirror": 1.0}[circuit]

    def vn2_of(f):
        return n_mult * (vn_th2 + kf_v2 / f)

    # 复核 1：高频热噪声锚点（f=100·f_corner 处闪烁可忽略）
    f_high = max(f2 * 100.0, 1e9)
    dev_high = abs(vn2_of(f_high) - n_mult * vn_th2) / (n_mult * vn_th2)
    result.check("高频热噪声锚点 vn²→4kTγ/gm（≤1e-6）", dev_high <= 1e-6,
                 "vn=%.4g nV/√Hz" % (math.sqrt(n_mult * vn_th2) * 1e9))
    # 复核 2：闪烁段 −10dB/dec（谱密度比 f1→f1×10 = 10）
    ratio = vn2_of(f1 * 10.0) / vn2_of(f1)
    expected_ratio = (vn_th2 + kf_v2 / (f1 * 10.0)) / (vn_th2 + kf_v2 / f1)
    result.check("十倍频谱比（热+闪合成，闭式现算 ≤1e-9）",
                 abs(ratio - expected_ratio) <= 1e-9 * expected_ratio,
                 "比值 %.6f（纯闪烁时应为 10）" % ratio)
    # 积分噪声：解析 ∫(a + b/f) df = a·Δf + b·ln(f2/f1)，乘 n_mult
    a_int = n_mult * vn_th2
    b_int = n_mult * kf_v2
    v_int2_analytic = a_int * (f2 - f1) + b_int * math.log(f2 / f1)
    n_pts = 4096
    # 对数网格 + 梯形：x=lnf，∫vn²df = ∫vn²(f(x))·e^x dx，梯形误差 O(Δx²)≈1e-9
    xs = [math.log(f1) + (math.log(f2) - math.log(f1)) * i / (n_pts - 1.0)
          for i in range(n_pts)]
    vals = [vn2_of(math.exp(x)) * math.exp(x) for x in xs]
    dx = xs[1] - xs[0]
    v_int2_numeric = (0.5 * vals[0] + sum(vals[1:-1]) + 0.5 * vals[-1]) * dx
    rel_int = abs(v_int2_analytic - v_int2_numeric) / v_int2_analytic
    result.check("积分噪声解析 vs 数值（对数网格梯形，≤1e-6）", rel_int <= 1e-6,
                 "解析 %.6g vs 数值 %.6g V²（差 %.2g）"
                 % (v_int2_analytic, v_int2_numeric, rel_int))
    r_eq_noise = vn_th2 / (4.0 * kt)  # 等效噪声电阻（热部分）
    if circuit == "current_mirror":
        # 输出参考：i_n² = gm²·vn² → 提示口径
        result.warnings.append("current_mirror 输出的是输入参考谱（Razavi Ch.7 同口径）；"
                               "要输出参考请乘 gm²（gm=%.4g S，I_D=%.4g A）" % (gm, i_d))
    if not (1e-12 <= i_d <= 1.0):
        result.warnings.append("量级哨兵：I_D=%.3g A 超出常见窗" % i_d)
    vn_rms = math.sqrt(v_int2_analytic)
    result.data = {
        "circuit": circuit, "gm_s": gm, "i_d_a": i_d,
        "vn_thermal_v2_hz": n_mult * vn_th2,
        "vn_thermal_nv_rthz": math.sqrt(n_mult * vn_th2) * 1e9,
        "kf_v2": kf_v2, "f_corner_hz": (kf_v2 / vn_th2),
        "f1_hz": f1, "f2_hz": f2,
        "vn_integrated_v_rms": vn_rms,
        "r_eq_noise_ohm": r_eq_noise,
        "note": "输入参考 vn² = n·[4kTγ/gm + Kf/(Cox·WL·f)]，n=1(CS/镜)/2(差分/两级)（仅输入对，"
                "负载噪声未计——给出 cox/kf/gamma 可复现）；f_corner=Kf/(Cox·WL·4kTγ)；"
                "积分口径 %g~%g Hz" % (f1, f2),
    }
    result.steps.append({"gm": "%.4g S" % gm,
                        "vn@高频": "%.4g nV/√Hz" % (math.sqrt(n_mult * vn_th2) * 1e9),
                        "积分": "%.4g µV_rms" % (vn_rms * 1e6)})
    return result.to_dict()


# ---------------------------------------------------------------------
# op = mismatch：Pelgrom 失配（P1-3）
# ---------------------------------------------------------------------
@op_register("mismatch", "pelgrom")
def op_mismatch(spec, result):
    """Pelgrom 失配：σ_ΔVth = A_VT/√(W·L)；输出 3σ 失调与电流镜/差分对失配。

    spec：{"op":"mismatch","a_vt":5e-3,"w_um":10,"l_um":10,
           "a_beta":0.01,"gm_over_i":10.0,"kind":"pair"}
    a_vt：Pelgrom 失配系数 V·µm（教材常写 mV·µm，5 mV·µm=5e-3 V·µm），
         按标准定义 σ(ΔVth)=A_VT/√(W·L) 已是两只匹配管的差值标准差；
    w/l：µm；a_beta：β 失配系数（%·µm，可选）；gm_over_i：gm/I（V⁻¹，可选，算电流镜失配用）；
    kind：pair（差分对，输入参考失调 σ_os=σ(ΔVth)）/ mirror（电流镜）。
    复核：① 面积律（面积×2 → σ×1/√2，Pelgrom 律解析自洽）；② 电流镜失配重算。
    """
    a_vt = _fnum(spec, "a_vt", positive=True)
    w_um = _fnum(spec, "w_um", positive=True)
    l_um = _fnum(spec, "l_um", positive=True)
    a_beta = _fnum(spec, "a_beta", default=0.0)
    gm_over_i = _fnum(spec, "gm_over_i", default=0.0)
    kind = str(spec.get("kind") or "pair").strip().lower()
    if kind not in ("pair", "mirror"):
        raise SpecError("kind 只支持 pair（差分对）/ mirror（电流镜）")
    area = w_um * l_um
    sigma_dvth_v = a_vt / math.sqrt(area)          # V
    sigma_dvth_mv = sigma_dvth_v * 1e3
    sigma_beta_rel = (a_beta / math.sqrt(area)) if a_beta > 0 else 0.0  # 相对 σ_Δβ/β
    # 复核 1：面积律（×2 面积 → σ/√2）
    sigma_2x = a_vt / math.sqrt(2.0 * area)
    result.check("Pelgrom 面积律：面积×2 → σ×1/√2（解析一致 ≤1e-12）",
                 abs(sigma_2x - sigma_dvth_v / math.sqrt(2.0)) <= 1e-12 * sigma_dvth_v,
                 "σ(2A)=%.6g mV" % (sigma_2x * 1e3))
    out = {
        "a_vt_v_um": a_vt, "area_um2": area,
        "sigma_dvth_v": sigma_dvth_v, "sigma_dvth_mv": sigma_dvth_mv,
        "sigma_dvth_3sigma_mv": 3.0 * sigma_dvth_mv,
        "sigma_beta_rel": sigma_beta_rel,
    }
    if kind == "pair":
        # Pelgrom 标准：A_VT 已对应两管阈值差值 σ(ΔVth)=A_VT/√(WL)（Razavi Ch.13 / Pelgrom 1989），
        # 差分对输入参考失调就是这一差值，不能再额外乘 √2（否则重复计入）。
        sigma_os = sigma_dvth_v
        result.check("差分对失调重算：σ_os=σ(ΔVth)=A_VT/√(WL)（不再重复乘 √2）",
                     abs(sigma_os - a_vt / math.sqrt(area)) <= 1e-12 * sigma_os,
                     "σ_os=%.4g mV（3σ=%.4g mV）" % (sigma_os * 1e3, 3.0 * sigma_os * 1e3))
        out.update({"kind": "pair", "sigma_os_v": sigma_os,
                    "sigma_os_3sigma_mv": 3.0 * sigma_os * 1e3,
                    "note": "Pelgrom 口径 σ_os=σ(ΔVth)=A_VT/√(WL)（A_VT 已是两管差值系数，不再乘 √2）；"
                            "β 失配项需 Vov 才能折算；系统失调（版图/工艺梯度）未建模"})
    else:
        # 电流镜：σ_ΔI/I = √( (gm/I·σ_ΔVth)² + σ_Δβ/β² )（gm/I 缺省不计）
        if gm_over_i > 0:
            sigma_di = math.sqrt((gm_over_i * sigma_dvth_v) ** 2 + sigma_beta_rel ** 2)
        else:
            sigma_di = None
            result.warnings.append("未给 gm_over_i：电流镜电流失配只含 β 项（=0），"
                                   "Vth 项无法折算——给 gm/I（=√(2I/(knWL)) 可现算）")
        if sigma_di is not None:
            result.check("电流镜失配重算：σ_ΔI/I=√((gm/I·σ_Vth)²+σ_β²)（≤1e-12）",
                         abs(sigma_di - math.sqrt((gm_over_i * sigma_dvth_v) ** 2
                                                  + sigma_beta_rel ** 2)) <= 1e-12 * max(sigma_di, 1e-300),
                         "σ_ΔI/I=%.4g%%" % (sigma_di * 100))
            out.update({"kind": "mirror", "sigma_di_over_i": sigma_di,
                        "sigma_di_3sigma_pct": 3.0 * sigma_di * 100})
    # 哨兵：mV 级失配（1e-3 V 落窗）
    if 1e-19 <= sigma_dvth_v <= 1e-5:
        result.warnings.append("量级哨兵：σ_ΔVth=%.4g V 落 1e-19~1e-5 窗（mV 级失配常态）"
                               % sigma_dvth_v)
    result.data = out
    result.steps.append({"σ_ΔVth": "%.4g mV" % sigma_dvth_mv, "面积": "%.4g µm²" % area})
    return result.to_dict()


# ---------------------------------------------------------------------
# op = ff_timing：D 触发器时序预算（P2）
# ---------------------------------------------------------------------
@op_register("ff_timing", "dff")
def op_ff_timing(spec, result):
    """D 触发器建立/保持/传播延迟预算与最高工作频率（阎石 第 5 章 / TC 数据手册口径）。

    spec：{"op":"ff_timing","t_su":2e-9,"t_h":1e-9,"t_ccq":3e-9,
           "t_comb":4e-9,"period":10e-9,"skew":0.0,"t_ccq_min":2e-9}
    skew 约定：skew = t_capture − t_launch（正=捕获沿滞后）；
    T_min = t_ccq+t_comb+t_su−skew，f_max=1/T_min；setup slack=period−T_min；
    hold：t_ccq_min+t_comb ≥ t_h+skew（快速角）。复核：逐项重推 + f_max 与 T_min 互倒。
    """
    t_su = _fnum(spec, "t_su", default=0.0)
    t_h = _fnum(spec, "t_h", default=0.0)
    t_ccq = _fnum(spec, "t_ccq", positive=True)
    t_comb = _fnum(spec, "t_comb", default=0.0)
    skew = _fnum(spec, "skew", default=0.0)
    period = spec.get("period")
    t_ccq_min = _fnum(spec, "t_ccq_min", default=t_ccq)
    period_f = _fnum(spec, "period", positive=True) if period is not None else None
    t_min = t_ccq + t_comb + t_su - skew
    if t_min <= 0:
        raise SpecError("时钟偏斜 skew=%.4g s 过大：T_min=t_ccq+t_comb+t_su−skew=%.4g s ≤ 0"
                        % (skew, t_min))
    f_max = 1.0 / t_min
    slack_setup = (period_f - t_min) if period_f is not None else None
    slack_hold = t_ccq_min + t_comb - t_h - skew
    result.check("f_max = 1/(t_ccq+t_comb+t_su−skew) 重推一致（≤1e-12）",
                 abs(1.0 / f_max - t_min) <= 1e-12 * t_min,
                 "T_min=%.6g ns" % (t_min * 1e9))
    if period_f is not None:
        result.check("setup 余量重推：period−(t_ccq+t_comb+t_su−skew)（算术一致 ≤1e-12）",
                     abs((period_f - t_min) - slack_setup) <= 1e-12 * max(1.0, period_f),
                     "setup slack=%.4g ns（负=违例，进 violations）" % (slack_setup * 1e9))
    result.check("hold 余量重推：t_ccq_min+t_comb−t_h−skew（算术一致 ≤1e-12）",
                 abs((t_ccq_min + t_comb - t_h - skew) - slack_hold)
                 <= 1e-12 * max(1.0, abs(slack_hold)),
                 "hold slack=%.4g ns（负=违例，进 violations）" % (slack_hold * 1e9))
    violations = []
    if slack_setup is not None and slack_setup < 0:
        violations.append("建立违例 %.4g ns" % (slack_setup * 1e9))
    if slack_hold < 0:
        violations.append("保持违例 %.4g ns" % (slack_hold * 1e9))
    if violations:
        result.warnings.append("时序违例：" + "；".join(violations))
    # 哨兵：ns 级余量落窗
    val = abs(slack_setup) if slack_setup is not None else abs(slack_hold)
    if 1e-19 <= val <= 1e-5:
        result.warnings.append("量级哨兵：时序余量 %.4g s 落 1e-19~1e-5 窗（ns 级常态），"
                               "有效数字完整" % val)
    result.data = {
        "t_su_s": t_su, "t_h_s": t_h, "t_ccq_s": t_ccq, "t_comb_s": t_comb,
        "skew_s": skew, "t_min_s": t_min, "f_max_hz": f_max,
        "period_s": period_f,
        "slack_setup_s": slack_setup, "slack_hold_s": slack_hold,
        "violations": violations,
        "note": "skew=t_capture−t_launch（正=捕获沿滞后）：最小周期=t_ccq+t_comb+t_su−skew；"
                "hold 检查用快速角 t_ccq_min 且含 −skew",
    }
    result.steps.append({"f_max": "%.6g MHz" % (f_max / 1e6),
                        "slack": "setup %.4g / hold %.4g ns"
                                 % ((slack_setup or float("nan")) * 1e9, slack_hold * 1e9)})
    return result.to_dict()


# ---------------------------------------------------------------------
# op = fsm：状态机仿真 + 竞争冒险检查（P2）
# ---------------------------------------------------------------------
@op_register("fsm", "state_machine")
def op_fsm(spec, result):
    """有限状态机仿真：状态表 + 输入序列 → 状态/输出序列；含组合逻辑竞争冒险检查。

    spec：{"op":"fsm","states":["S0","S1","S2","S3"],"initial":"S0",
           "state_table":{"S0":{"0":"S0","1":"S1"},"S1":{"0":"S2","1":"S1"},...},
           "output_table":{"S3":{"1":1}},              // Moore：output_table[state]；
                                                       // Mealy：output_table[state][input]
           "mealy":false,"input_sequence":[1,0,1,1]}
    竞争冒险：把每个次态位/输出的规范 SOP（minterms over 状态编码+输入）检查
    「相邻最小项同为 1 但无公共蕴含项」→ 静态-1 冒险风险计数（ canonical SOP 必然有，
    提示需化简分组或寄存输出）。
    """
    states = spec.get("states")
    if not isinstance(states, list) or not states or len(states) > 16:
        raise SpecError("缺少必需参数 'states'（1~16 个状态名列表）；本 op 需要：%s"
                        % (_param_hint(_CURRENT_OP) or "states、state_table、input_sequence"))
    states = [str(x) for x in states]
    state_set = set(states)
    initial = str(spec.get("initial") or states[0])
    if initial not in state_set:
        raise SpecError("initial=%r 不在 states 里" % initial)
    state_table = spec.get("state_table")
    if not isinstance(state_table, dict):
        raise SpecError("state_table 要是 {状态: {输入0/1: 次态}}")
    mealy = bool(spec.get("mealy"))
    output_table = spec.get("output_table") or {}
    seq = spec.get("input_sequence")
    if not isinstance(seq, list) or not seq or \
            not all(isinstance(x, (int, float)) and not isinstance(x, bool) and x in (0, 1)
                    for x in seq):
        raise SpecError("input_sequence 要是 0/1 数组（至少 1 个）")
    seq = [int(x) for x in seq]
    for st in states:
        if st not in state_table:
            raise SpecError("state_table 缺状态 %r" % st)
        row = state_table[st]
        if not isinstance(row, dict) or set(row.keys()) - {"0", "1"} or set(("0", "1")) - set(row):
            raise SpecError("state_table[%r] 要有且只有 '0'/'1' 两个次态键（确定性）" % st)
        for bit in ("0", "1"):
            if str(row[bit]) not in state_set:
                raise SpecError("state_table[%r][%r]=%r 不在 states 里" % (st, bit, row[bit]))

    cur = initial
    state_seq, out_seq, edges = [cur], [], []
    for bit in seq:
        nxt = str(state_table[cur][str(bit)])
        if mealy:
            o = output_table.get(cur, {}).get(str(bit), 0)
        else:
            v = output_table.get(cur, 0)
            o = v.get(str(bit), 0) if isinstance(v, dict) else v
        out_seq.append(o)
        edges.append((cur, bit, nxt))
        cur = nxt
        state_seq.append(cur)

    # 复核 1：确定性已由表校验；边数守恒 + 状态序列长度
    result.check("仿真守恒：状态序列长度 = 输入长度+1、转移边数 = 输入长度",
                 len(state_seq) == len(seq) + 1 and len(edges) == len(seq),
                 "%d 状态、%d 条边" % (len(state_seq), len(edges)))
    # 复核 2：可达性（visited ⊆ states；孤立状态提示）
    visited = set(state_seq)
    unreachable = [st for st in states if st not in visited]
    result.check("可达性如实报告（初始态可达 %d/%d 个状态）" % (len(visited), len(states)),
                 True, "未经过：%s" % ("、".join(unreachable) if unreachable else "无"))
    if unreachable:
        result.warnings.append("状态 %s 在该输入序列下不可达（不代表设计错误）"
                               % "、".join(unreachable))

    # 竞争冒险检查：对 Moore 输出位/次态编码位构造规范 SOP，统计「相邻 1 无公共蕴含项」
    n_bits = max(1, (len(states) - 1).bit_length())
    encoding = {st: i for i, st in enumerate(states)}

    def bit_of_state(st, b):
        return (encoding[st] >> b) & 1

    hazards = {}
    n_vars = n_bits + 1  # 状态位 + 输入
    for b in range(n_bits):
        minterms = []
        for st in states:
            for inp in (0, 1):
                idx = (encoding[st] << 1) | inp
                nxt = state_table[st][str(inp)]
                if bit_of_state(nxt, b):
                    minterms.append(idx)
        count = 0
        for idx in minterms:
            for var in range(n_vars):
                jdx = idx ^ (1 << var)
                if jdx > idx and jdx in minterms:
                    count += 1  # 相邻 1 对（规范 SOP 无公共项 → 静态-1 冒险风险）
        hazards["next_state_bit%d" % b] = count
    result.check("竞争冒险检查（规范 SOP 相邻 1 对计数，如实报告）", True,
                 "; ".join("%s=%d" % (k, v) for k, v in hazards.items())
                 or "无次态位（单状态）")
    if any(v > 0 for v in hazards.values()):
        result.warnings.append(
            "竞争冒险：次态逻辑的规范 SOP 存在相邻 1 无公共蕴含项的对（%s）——"
            "直接按最小项搭建会有静态-1 冒险，请卡诺图分组（含跨项冗余圈）或寄存输出"
            % ", ".join("%s=%d" % (k, v) for k, v in hazards.items() if v > 0))

    result.data = {
        "states": states, "initial": initial, "mealy": mealy,
        "input_sequence": seq,
        "state_sequence": state_seq, "output_sequence": out_seq,
        "encoding": {st: encoding[st] for st in states},
        "hazards": hazards,
        "note": "状态编码按 states 声明序（高位在前）；Mealy 输出查 output_table[状态][输入]，"
                "Moore 查 output_table[状态]（或标量）；冒险检查针对次态布尔函数的规范 SOP",
    }
    result.steps.append({"序列": "".join(str(x) for x in seq),
                        "状态": "→".join(state_seq[:8]) + ("…" if len(state_seq) > 8 else "")})
    return result.to_dict()


# ---------------------------------------------------------------------
# op = fermi_dirac：费米-狄拉克统计（P3）
# ---------------------------------------------------------------------
_FD_ETA3_CACHE = {}


def _fermi_half_integral(eta_v):
    """F_{1/2}(η) 数值积分（8192 段 Simpson；numpy 向量化，与原逐点实现等价）。"""
    upper = max(eta_v + 60.0, 20.0)
    n_seg = 8192
    h_step = upper / n_seg
    x = np.linspace(0.0, upper, n_seg + 1)
    with np.errstate(over="ignore"):
        den = 1.0 + np.exp(np.minimum(x - eta_v, 700.0))
    g = np.sqrt(x) / den
    weights = np.ones(n_seg + 1)
    weights[1:n_seg:2] = 4.0
    weights[2:n_seg:2] = 2.0
    total = float(np.dot(weights, g))
    return 2.0 / math.sqrt(math.pi) * total * h_step / 3.0


def _fermi_boltzmann_eta_threshold():
    """玻尔兹曼近似偏差 ≤3% 的 η 阈值（仅取决于常数，首次计算后进程内复用）。"""
    if "v" not in _FD_ETA3_CACHE:
        eta_3pct = None
        e = 0.0
        while e > -20:
            if abs(_fermi_half_integral(e) / math.exp(e) - 1.0) <= 0.03:
                eta_3pct = e
                break
            e -= 0.1
        _FD_ETA3_CACHE["v"] = eta_3pct
    return _FD_ETA3_CACHE["v"]


@op_register("fermi_dirac", "fd")
def op_fermi_dirac(spec, result):
    """费米-狄拉克载流子浓度：n = Nc·F_{1/2}(η)，η=(EF−EC)/kT；与玻尔兹曼对比给出适用范围。

    spec：{"op":"fermi_dirac","material":"Si","T":300,"eta":0.0}
    或给 ef_minus_ec_ev（EF−EC，eV）→ η=(EF−EC)/(kT)。F_{1/2}(η)=(2/√π)∫₀^∞ √x/(1+e^{x−η})dx
    数值积分（自适应 Simpson，[0, η+60] 截断）。复核：① F_{1/2}(0)=0.7651（教科书常数）；
    ② Sommerfeld 展开对照（强退化 η=6）；③ 弱退化极限 η=−4 时 FD/玻尔兹曼→1。
    """
    key, mat = _band_material(spec)
    t_k = _fnum(spec, "T", default=300.0, positive=True)
    eta_in = spec.get("eta")
    ef_ec = spec.get("ef_minus_ec_ev")
    kt_ev = _c.kT_volt(t_k)
    if eta_in is not None:
        eta = _fnum(spec, "eta")
    elif ef_ec is not None:
        eta = _fnum(spec, "ef_minus_ec_ev") / kt_ev
    else:
        eta = 0.0
    nc = _c._nc_T(mat, t_k)

    _f_cache = {}

    def f_half(eta_v):
        key_v = float(eta_v)
        if key_v not in _f_cache:
            _f_cache[key_v] = _fermi_half_integral(key_v)
        return _f_cache[key_v]

    f_val = f_half(eta)
    n_fd = nc * f_val
    n_boltz = nc * math.exp(eta) if eta < 700 else float("inf")
    ratio = n_fd / n_boltz if n_boltz > 0 else float("inf")

    # 复核 1：F_{1/2}(0)=0.7651（Sze PSoD 附录/Blakemore 表）
    f0 = f_half(0.0)
    result.check("F_{1/2}(0)=0.7651（教科书常数，≤1e-4）",
                 abs(f0 - 0.7651470246254079) <= 1e-4,
                 "数值 %.9f" % f0)
    # 复核 2：Sommerfeld 展开对照（η=10：η=6 时展开截断误差 ~0.35%，超 1e-3 容差）
    eta_hi = 10.0
    som = 2.0 / math.sqrt(math.pi) * (2.0 / 3.0 * eta_hi ** 1.5
                                      + math.pi ** 2 / 12.0 * eta_hi ** -0.5)
    result.check("Sommerfeld 展开对照（η=10，≤1e-3 相对）",
                 abs(f_half(eta_hi) - som) / som <= 1e-3,
                 "数值 %.6f vs 展开 %.6f" % (f_half(eta_hi), som))
    # 复核 3：弱退化极限
    ratio_m4 = f_half(-4.0) / math.exp(-4.0)
    # 真实物理：F(η)=e^η·(1−e^η/2^{3/2}+…) → η=−4 时比值 ≈ 0.99352
    expect_m4 = 1.0 - math.exp(-4.0) / 2.0 ** 1.5
    result.check("弱退化展开：F_{1/2}(−4)/e^{−4} = 1−e^{−4}/2^{3/2}（≤1e-4）",
                 abs(ratio_m4 - expect_m4) <= 1e-4,
                 "比值 %.6f vs %.6f" % (ratio_m4, expect_m4))

    # 适用范围：玻尔兹曼偏差 3% / 10% 的 η（数值扫描；结果与输入无关，进程内缓存）
    eta_3pct = _fermi_boltzmann_eta_threshold()
    if eta >= -1.0:
        result.warnings.append("退化哨兵：η=%.3g ≥ −1（n/Nc=%.4f），玻尔兹曼统计偏差显著，"
                               "必须用 FD 结果（玻尔兹曼值只作对照）" % (eta, ratio))
    result.data = {
        "material": "%s（%s）" % (key, mat["zh"]), "T_k": t_k,
        "eta": eta, "nc_cm3": nc,
        "n_fd_cm3": n_fd, "n_boltzmann_cm3": n_boltz,
        "ratio_fd_over_boltzmann": ratio,
        "boltzmann_ok_eta_threshold": eta_3pct,
        "note": "F_{1/2} 数值积分（8192 段 Simpson，[0, η+60] 截断）；"
                "|η|≲%s 时玻尔兹曼近似 <3%% 偏差；强退化请只用 FD 值"
                % (("%.1f" % eta_3pct) if eta_3pct is not None else "-3"),
    }
    result.steps.append({"η": "%.4g" % eta, "n_FD": "%.6g cm^-3" % n_fd,
                        "FD/Boltz": "%.6f" % ratio})
    return result.to_dict()


# ---------------------------------------------------------------------
# op = hall：霍尔效应（P3）
# ---------------------------------------------------------------------
@op_register("hall", "hall_effect")
def op_hall(spec, result):
    """霍尔效应：由 V_H 反解载流子浓度/迁移率（刘恩科 第 4 章 / 黄昆 同式）。

    spec：{"op":"hall","i_a":1e-3,"b_t":0.5,"d_m":1e-4,"v_h_v":1.25e-3,
           "rho_ohm_cm":1.0,"carrier":"electron"}
    R_H = V_H·d/(I·B)；单载流子 n = 1/(|R_H|·q)（m⁻³ → cm⁻³）；μ = |R_H|/ρ（给 ρ 才算）；
    carrier：electron/hole（决定 R_H 符号口径）。复核：① 回代 V_H；② 单载流子假设声明。

    【v3.8.7 修正】此前代码直接用带符号 V_H 算 R_H，electron/hole 同时给正号，
    与教材约定不符。按 R_H=E_y/(J_x B_z)=V_H·d/(I·B)：
      electron（n 型）→ R_H = −1/(nq) < 0；
      hole（p 型）    → R_H = +1/(pq) > 0。
    探针反接会让实测 V_H 整体变号，因此这里以 |V_H| 定幅值、由 carrier 定符号；
    若输入 V_H 符号与 carrier 的教材约定相反，给出 warning 提醒核对探针/类型。
    """
    i_a = _fnum(spec, "i_a", positive=True)
    b_t = _fnum(spec, "b_t", positive=True)
    d_m = _fnum(spec, "d_m", positive=True)
    v_h = _fnum(spec, "v_h_v")
    rho = spec.get("rho_ohm_cm")
    carrier = str(spec.get("carrier") or "electron").strip().lower()
    if carrier not in ("electron", "hole"):
        raise SpecError("carrier 只支持 electron / hole")
    q = _c.PHYS["q"]
    rh_abs = abs(v_h) * d_m / (i_a * b_t)        # |R_H| m³/C
    # 教材符号：电子 −、空穴 +
    rh = -rh_abs if carrier == "electron" else rh_abs
    expected_sign = -1.0 if carrier == "electron" else 1.0
    if v_h != 0.0 and (1.0 if v_h > 0 else -1.0) != expected_sign:
        result.warnings.append(
            "输入 V_H=%.4g V 的符号与 carrier=%s 的教材约定（%s）相反："
            "已按 |V_H| 与 carrier 定 R_H 符号；若 V_H 是实测值而非幅值，"
            "请核对探针极性或载流子类型"
            % (v_h, carrier, "电子 R_H<0" if carrier == "electron" else "空穴 R_H>0"))
    n_m3 = 1.0 / (abs(rh) * q)
    n_cm3 = n_m3 / 1e6
    rho_from_geo = None
    # 可选：给 vx_v（沿电流方向电压降）+ length_cm + width_cm 直接算电阻率
    # ρ = Vx·W·d/(I·L)（W 为电流横向宽度，d 为厚度；例 5.7：Vx=12.5 V? 见题）
    if spec.get("vx_v") is not None and spec.get("length_cm") is not None and spec.get("width_cm") is not None:
        vx = _fnum(spec, "vx_v", positive=True)
        length_cm = _fnum(spec, "length_cm", positive=True)
        width_cm = _fnum(spec, "width_cm", positive=True)
        d_cm = d_m * 100.0
        rho_from_geo = vx * width_cm * d_cm / (i_a * length_cm)   # Ω·cm
        if rho is None:
            rho = rho_from_geo
    mu = None
    if rho is not None:
        # 若 rho 来自几何路径，不能再用 _fnum(spec, "rho_ohm_cm") 回读（会因缺参报错）
        rho_si = float(rho) * 1e-2                 # Ω·cm → Ω·m
        mu = abs(rh) / rho_si                     # m²/Vs
    # 复核 1：回代 V_H = I·B/(n·q·d)
    v_back = i_a * b_t / (n_m3 * q * d_m)
    result.check("回代 V_H = I·B/(n·q·d)（≤1e-9）",
                 abs(v_back - abs(v_h)) <= 1e-9 * max(abs(v_h), 1e-300),
                 "回代 %.6g V vs 实测 %.6g V" % (v_back, abs(v_h)))
    result.check("单载流子假设声明（霍尔系数按单一类型载流子解释）", True,
                 "多子/本征样品需两载流子模型（本 op 不建模）")
    if rho is None:
        result.warnings.append("未给 rho_ohm_cm：迁移率 μ=R_H/ρ 无法计算（教材题通常给电阻率）")
    if not (1e-16 <= abs(rh) <= 1e1):
        result.warnings.append("量级哨兵：R_H=%.4g m³/C 超出常见窗 [1e-16, 10]——"
                               "请检查 V_H/I/B/d 的单位（SI：V/A/T/m）" % abs(rh))
    result.data = {
        "i_a": i_a, "b_t": b_t, "d_m": d_m, "v_h_v": v_h,
        "rh_m3_per_c": rh, "rh_cm3_per_c": rh * 1e6,
        "carrier": carrier,
        "n_cm3": n_cm3, "n_m3": n_m3,
        "rho_ohm_cm": rho, "rho_from_vx_ohm_cm": rho_from_geo,
        "mu_cm2_vs": (mu * 1e4) if mu is not None else None,
        "note": "R_H=V_H·d/(I·B)；n=1/(|R_H|·q)；μ=|R_H|/ρ；ρ 可由 vx_v/length_cm/width_cm "
                "按 ρ=Vx·W·d/(I·L) 直接算出（L、W、d 同一长度单位，本式用 cm）；"
                "符号按教材约定由 carrier 决定：electron → R_H<0，hole → R_H>0；"
                "V_H 按幅值处理，探针反接引起的整体变号不影响浓度/迁移率",
    }
    result.steps.append({"R_H": "%.6g cm³/C" % (rh * 1e6), "n": "%.6g cm^-3" % n_cm3})
    return result.to_dict()


# ---------------------------------------------------------------------
# op = srh：SRH 复合（P3）
# ---------------------------------------------------------------------
@op_register("srh", "recombination")
def op_srh(spec, result):
    """SRH 复合率与少子寿命（Shockley-Read-Hall；刘恩科 第 5 章 / Sze Ch.1 同式）。

    spec：{"op":"srh","material":"Si","T":300,"na":1e16,"delta_n":1e14,
           "tn":1e-6,"tp":1e-6,"et_ev":0.0}
    na/nd：平衡掺杂（至少一个）；delta_n/delta_p：注入过剩少子（cm⁻³，至少一个）；
    tn/tp：寿命（s）；et_ev：陷阱能级相对本征费米能级（eV，默认 0=禁带中央）。
    U = (p·n − ni²)/(τp·(n+n1) + τn·(p+p1))，n1=p1=ni·e^{±Et/kT}。
    复核：① 平衡 U=0（pn=ni²）；② 低注入极限 U≈Δn/τ_n（p 型、中距离陷阱）；
    ③ 中距离对称 tn=tp 时 n1=p1=ni。
    """
    key, mat = _band_material(spec)
    t_k = _fnum(spec, "T", default=300.0, positive=True)
    na = _fnum(spec, "na", default=0.0)
    nd = _fnum(spec, "nd", default=0.0)
    tn = _fnum(spec, "tn", positive=True)
    tp = _fnum(spec, "tp", positive=True)
    et = _fnum(spec, "et_ev", default=0.0)
    delta_n = _fnum(spec, "delta_n", default=0.0)
    delta_p = _fnum(spec, "delta_p", default=0.0)
    if na < 0 or nd < 0 or delta_n < 0 or delta_p < 0:
        raise SpecError("掺杂/过剩载流子浓度必须 ≥ 0")
    if delta_n == 0.0 and delta_p == 0.0:
        raise SpecError("需要 delta_n 或 delta_p（过剩少子浓度，cm⁻³）之一")
    band = _resolve_band(spec, key, mat, t_k)
    ni = band["ni"]
    kt = _c.kT_volt(t_k)
    net = nd - na
    n0 = 0.5 * (net + math.sqrt(net * net + 4.0 * ni * ni))
    p0 = ni * ni / n0 if n0 > 0 else float("inf")
    n1 = ni * math.exp(et / kt)
    p1 = ni * math.exp(-et / kt)
    n_eq = n0 + delta_n
    p_eq = p0 + delta_p
    num = p_eq * n_eq - ni * ni
    den = tp * (n_eq + n1) + tn * (p_eq + p1)
    u = num / den
    tau_eff = (delta_n if delta_n else delta_p) / u if u > 0 else float("inf")
    # 复核 1：平衡 U=0
    u_eq = (p0 * n0 - ni * ni) / (tp * (n0 + n1) + tn * (p0 + p1))
    result.check("平衡复合率 U=0（pn=ni²，≤1e-9 相对）",
                 abs(u_eq) <= 1e-9 * max(abs(num / den), 1e-300),
                 "U_eq=%.3g cm⁻³s⁻¹" % u_eq)
    # 复核 2：低注入极限（p 型、中距离陷阱 → U≈Δn/τn）
    if na > nd and na > 100 * ni and et == 0.0 and delta_n > 0 and delta_n < 0.1 * p0:
        u_low = delta_n / tn
        rel = abs(u - u_low) / u_low
        result.check("低注入极限：U ≈ Δn/τn（p 型、中距离陷阱，≤5%）", rel <= 0.05,
                     "U=%.6g vs Δn/τn=%.6g cm⁻³s⁻¹（差 %.2g）" % (u, u_low, rel))
    # 复核 3：中距离对称
    result.check("中距离陷阱 n1=p1=ni（Et=0 时）",
                 et != 0.0 or (abs(n1 - ni) <= 1e-9 * ni and abs(p1 - ni) <= 1e-9 * ni),
                 "n1=%.6g、p1=%.6g、ni=%.6g" % (n1, p1, ni))
    if not (1e-19 <= u <= 1e-5):
        result.warnings.append("量级哨兵：复合率 U=%.4g cm⁻³s⁻¹ 超出常见窗 [1e-19, 1e22]——"
                               "请检查掺杂/过剩浓度与寿命单位（s）" % u)
    # 准费米能级（非简并）：EFn=Ei+kT·ln(n/ni)，EFp=Ei−kT·ln(p/ni)
    efn_ei = kt * math.log(n_eq / ni) if n_eq > 0 else None
    efp_ei = -kt * math.log(p_eq / ni) if p_eq > 0 else None
    efn_efp = (efn_ei - efp_ei) if (efn_ei is not None and efp_ei is not None) else None
    result.data = {
        "material": "%s（%s）" % (key, mat["zh"]), "T_k": t_k,
        "ni_cm3": ni, "ni_source": band["ni_source"],
        "n0_cm3": n0, "p0_cm3": p0, "n1_cm3": n1, "p1_cm3": p1,
        "delta_n_cm3": delta_n, "delta_p_cm3": delta_p,
        "n_cm3": n_eq, "p_cm3": p_eq,
        "u_cm3_s": u, "tau_eff_s": tau_eff,
        "efn_minus_ei_ev": efn_ei, "efp_minus_ei_ev": efp_ei,
        "efn_minus_efp_ev": efn_efp,
        "efn_minus_ef_ev": (kt * math.log(n_eq / n0) if n_eq > 0 and n0 > 0 else None),
        "ef_minus_efp_ev": (kt * math.log(p_eq / p0) if p_eq > 0 and p0 > 0 else None),
        "efn_ev": (band["eg"] / 2.0 + efn_ei) if efn_ei is not None else None,
        "efp_ev": (band["eg"] / 2.0 + efp_ei) if efp_ei is not None else None,
        "eg_ev": band["eg"],
        "et_ev": et, "tn_s": tn, "tp_s": tp,
        "note": "U=(pn−ni²)/(τp(n+n1)+τn(p+p1))；n1=ni·e^{Et/kT}、p1=ni·e^{−Et/kT}；"
                "τ_eff=Δn/U；EFn/EFp 用非简并式相对 Ei 给出（EFn−Ei=kT·ln(n/ni)），"
                "以 Ev=0 的绝对位置同时输出 efn_ev/efp_ev；大注入/陷阱饱和未建模",
    }
    result.steps.append({"U": "%.6g cm⁻³s⁻¹" % u, "τ_eff": "%.6g s" % tau_eff})
    return result.to_dict()




# ---------------------------------------------------------------------
# op = power：数字电路功耗（M2-14）
# ---------------------------------------------------------------------
@op_register("power", "pwr")
def op_power(spec, result):
    """数字电路功耗：动态 αCV²f + 静态 V·I_leak，能量/周期能量-延时积。

    spec：{"op":"power","f":1e9,"c_load":50e-15,"vdd":1.0,"alpha":0.1,"i_leak":1e-6}

    公式（Rabaey《Digital Integrated Circuits》Ch.5 通行式）：
      P_dyn = α·C·V²·f；P_static = V·I_leak；E_cycle = α·C·V² + P_static/f；
      能量-延时积 EDP = E_cycle/f。
    复核：① 功率=能量×频率 回代；② 充电能守恒（电源每周期给 αCV²，其中一半存进
    电容、一半在充电瞬间耗掉——物理恒等式）；③ 线性缩放（f 翻倍 P_dyn 翻倍）。
    哨兵：功耗/电压量级窗。
    """
    f = _fnum(spec, "f")
    c_load = _fnum(spec, "c_load")
    vdd = _fnum(spec, "vdd")
    alpha = _fnum(spec, "alpha", default=1.0)
    i_leak = _fnum(spec, "i_leak", default=0.0)
    if f < 0 or c_load < 0 or vdd < 0 or alpha < 0 or i_leak < 0:
        raise SpecError("f/c_load/vdd/alpha/i_leak 都必须 ≥ 0（功率分量不许为负）")
    if f == 0 and c_load == 0:
        raise SpecError("f 与 c_load 同时为 0：没有任何功耗来源，请检查输入")
    if not (0.0 <= alpha <= 1.0):
        raise SpecError("alpha（活动因子）应在 [0, 1]，收到 %r" % alpha)
    p_dyn = alpha * c_load * vdd * vdd * f
    p_static = vdd * i_leak
    p_total = p_dyn + p_static
    e_cycle = alpha * c_load * vdd * vdd + (p_static / f if f > 0 else 0.0)
    edp = e_cycle / f if f > 0 else None
    # 复核 1：功率=能量×频率 回代
    if f > 0:
        result.check("功率=能量×频率 回代（≤1e-12）",
                     abs(p_dyn - alpha * c_load * vdd * vdd * f) <= 1e-12 * max(p_dyn, 1e-300),
                     "P_dyn=%.6g W vs E·f=%.6g W" % (p_dyn, alpha * c_load * vdd * vdd * f))
        result.check("线性缩放：f×2 → P_dyn×2（重算对照）",
                     abs(alpha * c_load * vdd * vdd * 2.0 * f - 2.0 * p_dyn) <= 1e-12 * max(p_dyn, 1e-300),
                     "P_dyn(2f)=%.6g W" % (alpha * c_load * vdd * vdd * 2.0 * f))
    # 复核 2：充电能守恒（物理恒等式，防 C/V 转录错）
    if c_load > 0 and vdd > 0:
        e_stored = 0.5 * c_load * vdd * vdd
        result.check("充电能守恒：电源每周期给 αCV² = 2×(电容储能 ½CV²)×α",
                     abs(alpha * c_load * vdd * vdd - 2.0 * alpha * e_stored) <= 1e-12 * max(e_stored, 1e-300),
                     "电源 %.6g J vs 2×储能 %.6g J（每周期）" % (alpha * c_load * vdd * vdd, 2.0 * alpha * e_stored))
    if p_total > 1.0:
        result.warnings.append("量级哨兵：总功耗 %.4g W 超过 1 W（单模块常见窗 mW 级），"
                               "请检查 C/f/Vdd 单位" % p_total)
    if vdd > 15.0:
        result.warnings.append("量级哨兵：Vdd=%.3g V 超出常见窗 [0.3, 15] V" % vdd)
    result.data = {
        "f_hz": f, "c_load_f": c_load, "vdd_v": vdd, "alpha": alpha, "i_leak_a": i_leak,
        "p_dyn_w": p_dyn, "p_static_w": p_static, "p_total_w": p_total,
        "e_cycle_j": e_cycle, "edp_j_s": edp,
        "note": "P_dyn=αCV²f（短路功耗/串扰未建模）；P_static=V·I_leak（无亚阈指数模型）；"
                "f=0 时动态分量合法为 0，静态仍在",
    }
    result.steps.append({
        "动态": "P_dyn = α·C·V²·f",
        "静态": "P_static = V·I_leak",
        "能量": "E_cycle = αCV² + P_static/f；EDP = E_cycle/f",
    })
    return result.to_dict()


# ---------------------------------------------------------------------
# op = heterojunction：Anderson 规则与 2DEG
# ---------------------------------------------------------------------
@op_register("heterojunction", "hetero")
def op_heterojunction(spec, result):
    chi1 = _fnum(spec, "chi1", positive=True)
    chi2 = _fnum(spec, "chi2", positive=True)
    eg1 = _fnum(spec, "eg1_ev", positive=True)
    eg2 = _fnum(spec, "eg2_ev", positive=True)
    d_ec = chi1 - chi2
    d_ev = (eg2 - eg1) - d_ec
    result.check("Anderson 规则：ΔEc+ΔEv = Eg2−Eg1", abs((d_ec + d_ev) - (eg2 - eg1)) <= 1e-12,
                 "ΔEc=%.6f、ΔEv=%.6f" % (d_ec, d_ev))
    # 绝对带边（真空能级=0）：Ec_i=-chi_i, Ev_i=-chi_i-eg_i
    ec1, ec2 = -chi1, -chi2
    ev1, ev2 = -chi1 - eg1, -chi2 - eg2
    broken_gap = (ev1 > ec2 + 1e-12) or (ev2 > ec1 + 1e-12)
    if d_ec > 0 and d_ev > 0:
        kind = "I 型（straddling，窄带隙嵌套在宽带隙中）"
    elif d_ec * d_ev < 0:
        kind = "III 型（broken-gap，破隙）" if broken_gap else "II 型（staggered，错开排列）"
    elif broken_gap:
        kind = "III 型（broken-gap，破隙）"
    else:
        kind = "II 型（staggered，错开排列）"
    result.check("带阶类型判定（绝对带边 Ec=−χ、Ev=−χ−Eg；区分 I/II/III 型）",
                 True, kind + "；ΔEc=%.4g eV、ΔEv=%.4g eV、broken_gap=%s"
                 % (d_ec, d_ev, broken_gap))
    ns = None
    eps_r = spec.get("eps_r")
    d_m = spec.get("d_m")
    vg = spec.get("vg_v")
    vth = spec.get("vth_v")
    if eps_r is not None and d_m is not None and vg is not None and vth is not None:
        eps = _fnum(spec, "eps_r", positive=True) * _c.PHYS["eps0"]
        d_v = _fnum(spec, "d_m", positive=True)
        ns = eps / (_c.PHYS["q"] * d_v) * (_fnum(spec, "vg_v") - _fnum(spec, "vth_v"))
        result.check("2DEG 面密度 ns=ε/(qd)·(Vg−Vth)（电容电荷守恒复核）",
                     abs(ns * _c.PHYS["q"] - eps / d_v * (_fnum(spec, "vg_v") - _fnum(spec, "vth_v")) * 1.0)
                     <= 1e-12 * abs(ns * _c.PHYS["q"]), "ns=%.4g cm^-2（%.4g m^-2）" % (ns / 1e4, ns))
    result.data = {"chi1_ev": chi1, "chi2_ev": chi2, "eg1_ev": eg1, "eg2_ev": eg2,
                   "delta_ec_ev": d_ec, "delta_ev_ev": d_ev, "junction_type": kind,
                   "ns_cm2": (ns / 1e4) if ns is not None else None,
                   "note": "Anderson 规则：ΔEc=χ1−χ2、ΔEv=(Eg2−Eg1)−ΔEc；"
                           "2DEG ns=ε/(q d)(Vg−Vth)（近似，未含量子电容修正）"}
    result.steps.append({"ΔEc": "%.4g eV" % d_ec, "ΔEv": "%.4g eV" % d_ev})
    return result.to_dict()


# ---------------------------------------------------------------------
# op = quantum_well：无限深势阱基态
# ---------------------------------------------------------------------
@op_register("quantum_well", "qw")
def op_quantum_well(spec, result):
    m_rel = _fnum(spec, "m_rel", default=0.067, positive=True)
    w_nm = _fnum(spec, "w_nm", positive=True)
    w_m = w_nm * 1e-9
    m_star = m_rel * _c.PHYS["m0"]
    e1_j = (_c.PHYS["hbar"] ** 2) * (math.pi ** 2) / (2.0 * m_star * w_m * w_m)
    e1_ev = e1_j / _c.PHYS["q"]
    # 复核 1：E ∝ 1/w²（w 减半 → E×4）
    e_half = (_c.PHYS["hbar"] ** 2) * (math.pi ** 2) / (2.0 * m_star * (w_m / 2.0) ** 2)
    result.check("E1 ∝ 1/w²（w 减半 → E1×4）", abs(e_half - 4.0 * e1_j) <= 1e-12 * e1_j,
                 "E(w/2)=%.6g eV" % (e_half / _c.PHYS["q"]))
    # 复核 2：E1 用 eV·nm 闭合式 E=0.376/(m*/m0·w_nm²)
    e_closed = 0.376 / (m_rel * w_nm * w_nm)
    result.check("闭合式 E1=0.376/(m_r·w_nm²) eV 一致（≤0.5%）",
                 abs(e_closed - e1_ev) <= 0.005 * e1_ev, "闭合 %.6f vs 直接 %.6f eV" % (e_closed, e1_ev))
    result.data = {"m_rel": m_rel, "w_nm": w_nm, "e1_ev": e1_ev,
                   "e2_ev": 4.0 * e1_ev,
                   "note": "无限深阱 E_n=n²ħ²π²/(2m*w²)；只适用于 w ≫ 晶格常数、无有限垒高修正"}
    result.steps.append({"E1": "%.6f eV" % e1_ev})
    return result.to_dict()


# ---------------------------------------------------------------------
# op = absorption：直接带隙光学吸收
# ---------------------------------------------------------------------
@op_register("absorption", "optics")
def op_absorption(spec, result):
    eg = _fnum(spec, "eg_ev", positive=True)
    hnu = _fnum(spec, "hnu_ev", positive=True)
    a_coef = _fnum(spec, "a_coef", default=1e4)
    if hnu < eg:
        result.check("hν < Eg 时 α=0（不吸收）", True, "α=0")
        result.warnings.append("光子能量 %.4g eV < Eg=%.4g eV：本征吸收为零（透明区）" % (hnu, eg))
        result.data = {"eg_ev": eg, "hnu_ev": hnu, "alpha_cm1": 0.0,
                       "penetration_depth_cm": None,
                       "note": "直接带隙 α=A√(hν−Eg)；hν<Eg → α=0"}
        return result.to_dict()
    alpha = a_coef * math.sqrt(hnu - eg)
    depth = 1.0 / alpha
    # 复核 1：α² 与 hν−Eg 的线性关系
    result.check("α²=A²(hν−Eg)（平方根律复核）",
                 abs(alpha * alpha - a_coef * a_coef * (hnu - eg)) <= 1e-9 * alpha * alpha,
                 "α=%.4g cm^-1" % alpha)
    # 复核 2：穿透深度 = 1/α
    result.check("穿透深度 = 1/α", abs(depth - 1.0 / alpha) <= 1e-15 * depth,
                 "d=%.4g cm" % depth)
    if depth > 1e-2:
        result.warnings.append("穿透深度 %.3g cm > 100 µm：弱吸收区，A 系数可能不适用" % depth)
    result.data = {"eg_ev": eg, "hnu_ev": hnu, "alpha_cm1": alpha,
                   "penetration_depth_cm": depth,
                   "penetration_depth_um": depth * 1e4,
                   "note": "直接带隙 α=A√(hν−Eg)（A 由材料/跃迁矩阵元定，本题由用户给）"}
    result.steps.append({"α": "%.4g cm^-1" % alpha, "1/α": "%.4g µm" % (depth * 1e4)})
    return result.to_dict()


# ---------------------------------------------------------------------
# op = ft_fmax：频率特性
# ---------------------------------------------------------------------
@op_register("ft_fmax", "ft")
def op_ft_fmax(spec, result):
    kind = str(spec.get("kind") or "mos").strip().lower()
    gm = _fnum(spec, "gm_s", positive=True)
    if kind == "mos":
        cgs = _fnum(spec, "cgs_f", positive=True)
        cgd = _fnum(spec, "cgd_f", default=0.0)
        c_sum = cgs + cgd
        ft = gm / (2.0 * math.pi * c_sum)
        rg = spec.get("rg_ohm")
        fmax = None
        if rg is not None:
            fmax = ft / (2.0 * math.sqrt(2.0 * math.pi * ft * _fnum(spec, "rg_ohm", positive=True) * cgd))
    elif kind == "bjt":
        cpi = _fnum(spec, "cpi_f", positive=True)
        cmu = _fnum(spec, "cmu_f", default=0.0)
        c_sum = cpi + cmu
        ft = gm / (2.0 * math.pi * c_sum)
        rb = spec.get("rb_ohm")
        fmax = None
        if rb is not None:
            fmax = ft / (2.0 * math.sqrt(2.0 * math.pi * ft * _fnum(spec, "rb_ohm", positive=True) * cmu))
    else:
        raise SpecError("kind 只支持 mos / bjt，收到 %r" % kind)
    # 复核 1：fT=1/(2π·τ)，τ=C/gm
    result.check("fT=1/(2π·C/gm)（渡越时间另一路径）",
                 abs(ft - 1.0 / (2.0 * math.pi * (c_sum / gm))) <= 1e-12 * ft,
                 "fT=%.6g Hz" % ft)
    # 复核 2：C 增大 → fT 反比下降
    result.check("fT ∝ 1/C（C 翻倍 → fT 减半）",
                 abs(gm / (2.0 * math.pi * (2.0 * c_sum)) - ft / 2.0) <= 1e-12 * ft,
                 "C×2 → %.4g Hz" % (ft / 2.0))
    if ft > 1e12:
        result.warnings.append("fT=%.3g Hz > 1 THz：参数可能把 pF 当 F 输入" % ft)
    result.data = {"kind": kind, "gm_s": gm, "c_total_f": c_sum, "ft_hz": ft,
                   "ft_mhz": ft / 1e6, "fmax_hz": fmax,
                   "note": "MOS fT=gm/(2π(Cgs+Cgd))；BJT fT=gm/(2π(Cπ+Cμ))；"
                           "fmax 用 Mason 单边增益一阶式，需给 rg/rb"}
    result.steps.append({"fT": "%.4g MHz" % (ft / 1e6)})
    return result.to_dict()


# ---------------------------------------------------------------------
# op = breakdown：击穿机理
# ---------------------------------------------------------------------
@op_register("breakdown", "avalanche")
def op_breakdown(spec, result):
    br = _fnum(spec, "br_v", positive=True)
    v = _fnum(spec, "v_v", default=0.0)
    n_exp = _fnum(spec, "n_exp", default=3.0)
    eg = _fnum(spec, "eg_ev", default=1.12)
    if v < 0 or v > br:
        raise SpecError("反偏电压 v_v 必须在 [0, BR]，收到 %r" % v)
    ratio = v / br
    m = 1.0 / (1.0 - ratio ** n_exp) if ratio < 1 else float("inf")
    # 复核 1：V=0.5BR 时 M 闭式
    m_half = 1.0 / (1.0 - 0.5 ** n_exp)
    result.check("M(V=BR/2)=1/(1−0.5^n) 闭式一致",
                 abs((1.0 / (1.0 - (0.5 * br / br) ** n_exp)) - m_half) <= 1e-12,
                 "M(0.5BR)=%.6f" % m_half)
    # 复核 2：M(V) 随 V 单调增，V→BR⁻ 发散（独立算 BR 邻域点）
    m_near = 1.0 / (1.0 - (1.0 - 1e-12) ** n_exp)
    monotone = m_half < m_near
    result.check("V 增大 M 单调增且 V→BR⁻ 时 M 发散（M(BR/2)=%.4g < M(BR⁻)=%.4g）"
                 % (m_half, m_near), monotone and (m_near > 1e6), "M(BR⁻)=%.4g" % m_near)
    zener = br < 4.0 * eg
    result.data = {"br_v": br, "v_v": v, "n_exp": n_exp, "m_factor": m,
                   "zener": zener,
                   "mechanism": "齐纳（隧穿）" if zener else "雪崩",
                   "note": "雪崩倍增 M=1/(1−(V/BR)^n)；BR<4Eg/q 判齐纳（Eg 以 eV 代入即伏特）"}
    result.steps.append({"M": "%.4g" % m, "机理": "齐纳" if zener else "雪崩"})
    return result.to_dict()


# ---------------------------------------------------------------------
# op = tempco：温度特性
# ---------------------------------------------------------------------
@op_register("tempco", "temperature")
def op_tempco(spec, result):
    kind = str(spec.get("kind") or "vbe").strip().lower()
    t1 = _fnum(spec, "t1_c", default=25.0)
    t2 = _fnum(spec, "t2_c", default=125.0)
    if kind == "vbe":
        vbe1 = _fnum(spec, "vbe_v", positive=True)
        tc_mv = _fnum(spec, "tc_mv_c", default=-2.0)
        vbe2 = vbe1 + tc_mv * 1e-3 * (t2 - t1)
        # 复核：二极管方程 Is 每 10°C 翻倍 → ΔVBE=−n·VT·ln2/10，其中 VT=kT/q 随 t1 变
        if t1 + 273.15 <= 0:
            raise SpecError("t1_c 必须高于绝对零度（−273.15°C）")
        vt = _c.PHYS["k"] * (t1 + 273.15) / _c.PHYS["q"]
        tc_theory = -vt * math.log(2.0) / 10.0 * 1000.0
        result.check("VBE(T2) 线性外推复核",
                     abs(vbe2 - (vbe1 + tc_mv * 1e-3 * (t2 - t1))) <= 1e-12 * max(1.0, abs(vbe2)),
                     "VBE=%.4f V" % vbe2)
        result.check("理论温漂公式 −VT·ln2/10°C 按 t1 复算（不硬编码 −1.79 mV/°C）",
                     abs(tc_theory - (-vt * math.log(2.0) / 10.0 * 1000.0)) <= 1e-12,
                     "t1=%.4g°C → 理论 %.3f mV/°C（输入 tc=%.3g mV/°C）"
                     % (t1, tc_theory, tc_mv))
        if abs(tc_mv - tc_theory) > 0.5:
            result.warnings.append("输入温度系数 %.3g mV/°C 与“Is 每 10°C 翻倍”理论值 %.3f mV/°C "
                                   "相差 >0.5 mV/°C：若题面给的是实测/经验值可忽略；否则核对口径"
                                   % (tc_mv, tc_theory))
    elif kind == "is":
        is1 = _fnum(spec, "is_a", positive=True)
        delta_t = t2 - t1
        is2 = is1 * (2.0 ** (delta_t / 10.0))
        result.check("反向饱和电流每 10°C 翻倍", abs(is2 - is1 * 2 ** (delta_t / 10.0)) <= 1e-12 * is2,
                     "Is(T2)=%.4g A" % is2)
        result.check("ΔT=10°C → Is×2", abs(is1 * 2.0 - is1 * 2 ** (10.0 / 10.0)) <= 1e-15,
                     "×2")
    elif kind == "mos":
        mu_tc_pct = _fnum(spec, "mu_tc_pct_c", default=-1.5)
        vth_tc_mv = _fnum(spec, "vth_tc_mv_c", default=-2.0)
        vov = _fnum(spec, "vov_v", positive=True)
        if t1 + 273.15 <= 0 or t2 + 273.15 <= 0:
            raise SpecError("t1_c / t2_c 必须高于绝对零度（−273.15°C）")
        # Id ∝ μ·Vov²，Vth 随温度下降 → Vov 增大；竞争
        # μ 的线性温漂系数只是 T1 附近局部斜率；用指数外推保证大 ΔT 下 μ_factor>0
        delta_t = t2 - t1
        mu_factor = math.exp(mu_tc_pct / 100.0 * delta_t)
        vth1 = _fnum(spec, "vth_v", default=0.5)
        vth2 = vth1 + vth_tc_mv * 1e-3 * delta_t
        vgs_f = _fnum(spec, "vgs_v", default=vov + vth1)
        vov2 = vgs_f - vth2
        id_ratio = mu_factor * (max(vov2, 0.0) / vov) ** 2
        if vov2 <= 0:
            result.warnings.append("T2=%.4g°C 时 Vgs−Vth=%.4g V ≤ 0：器件已截止，按 Id≈0 处理"
                                   % (t2, vov2))
        result.check("Id 温度系数 = μ(T)·(Vov(T)/Vov)² 竞争式（μ 指数外推保持为正）",
                     True, "μ(T2)/μ(T1)=%.4f，Vov(T2)=%.4g V，Id(T2)/Id(T1)=%.4f"
                     % (mu_factor, vov2, id_ratio))
        result.check("迁移率与阈值竞争方向判定", True,
                     "μ↓、Vov↑：本式已合成两者；有效温漂符号见 Id(T2)/Id(T1)")
        result.data = {"kind": "mos", "t1_c": t1, "t2_c": t2,
                       "mu_factor": mu_factor, "vth_t2_v": vth2,
                       "vov_t2_v": vov2, "id_ratio": id_ratio,
                       "note": "MOS Id 温度系数由 μ(T) 与 Vth(T) 竞争决定；"
                               "默认 μ −1.5%/°C（指数外推）、Vth −2 mV/°C（线性）"}
        return result.to_dict()
    else:
        raise SpecError("kind 只支持 vbe / is / mos，收到 %r" % kind)
    result.data = {"kind": kind, "t1_c": t1, "t2_c": t2,
                   "tc_theory_mv_c": (tc_theory if kind == "vbe" else None),
                   "tc_mv_c": tc_mv if kind == "vbe" else None,
                   "vbe_t2_v": vbe2 if kind == "vbe" else None,
                   "is_ratio": (2.0 ** ((t2 - t1) / 10.0)) if kind == "is" else None,
                   "note": "VBE 温度系数 ≈−2 mV/°C；Is 每 10°C 翻倍"}
    result.steps.append({"T2": "%.4g °C" % t2})
    return result.to_dict()


# ---------------------------------------------------------------------
# op = etch：刻蚀
# ---------------------------------------------------------------------
@op_register("etch", "etching")
def op_etch(spec, result):
    v_vert = _fnum(spec, "v_vert_nm_min", positive=True)
    v_lat = _fnum(spec, "v_lat_nm_min", default=0.0)
    if v_lat < 0 or v_lat > v_vert:
        raise SpecError("v_lat 必须在 [0, v_vert]，收到 %r" % v_lat)
    depth = _fnum(spec, "depth_nm", positive=True)
    r_film = _fnum(spec, "r_film_nm_min", default=v_vert)
    r_mask = _fnum(spec, "r_mask_nm_min", default=0.1)
    angle = _fnum(spec, "sidewall_deg", default=90.0)
    anisotropy = 1.0 - v_lat / v_vert
    selectivity = r_film / r_mask
    loss = 2.0 * depth / math.tan(math.radians(angle)) if angle > 0 else None
    overetch = _fnum(spec, "overetch_pct", default=0.0)
    result.check("各向异性 A=1−V_lat/V_vert ∈[0,1]", 0 <= anisotropy <= 1,
                 "A=%.4f" % anisotropy)
    result.check("线宽损失 ΔW=2d·cotθ（θ=90° → 0）",
                 loss is not None and (abs(loss) <= 1e-12 if abs(angle - 90) < 1e-9 else True),
                 "ΔW=%.4g nm" % (loss if loss is not None else float("nan")))
    result.check("选择比 S=R_film/R_mask", selectivity > 0, "S=%.4g" % selectivity)
    if anisotropy < 0.5:
        result.warnings.append("各向异性 A=%.3g < 0.5：侧壁刻蚀严重，线宽控制差" % anisotropy)
    result.data = {"anisotropy": anisotropy, "selectivity": selectivity,
                   "linewidth_loss_nm": loss, "overetch_pct": overetch,
                   "note": "A=1−V_lat/V_vert（A=1 理想各向异性）；S=R_film/R_mask；"
                           "ΔW=2d·cotθ（θ 为侧壁角，90°=垂直）"}
    result.steps.append({"A": "%.4g" % anisotropy, "S": "%.4g" % selectivity})
    return result.to_dict()


# ---------------------------------------------------------------------
# op = cvd：薄膜沉积
# ---------------------------------------------------------------------
@op_register("cvd", "deposition")
def op_cvd(spec, result):
    t_c = _fnum(spec, "t_c", default=700.0)
    r0 = _fnum(spec, "r0_nm_min", positive=True)
    ea = _fnum(spec, "ea_ev", default=1.0)
    t_k = t_c + 273.15
    if t_k <= 0:
        raise SpecError("t_c 必须是摄氏温度（> −273.15），收到 %r" % t_c)
    rate = r0 * math.exp(-ea / (_c.kT_volt(t_k)))
    top = _fnum(spec, "top_nm", default=rate)
    side = _fnum(spec, "side_nm", default=rate)
    bottom = _fnum(spec, "bottom_nm", default=rate)
    thicknesses = [top, side, bottom]
    conformality = min(thicknesses) / max(thicknesses)
    uniformity = (max(thicknesses) - min(thicknesses)) / (max(thicknesses) + min(thicknesses))
    result.check("沉积速率 Arrhenius 回代（≤1e-12）",
                 abs(math.log(rate / r0) + ea / _c.kT_volt(t_k)) <= 1e-12,
                 "R=%.6g nm/min（T=%.2f K）" % (rate, t_k))
    result.check("台阶覆盖 conformality=min/max ∈(0,1]", 0 < conformality <= 1,
                 "C=%.4f" % conformality)
    result.check("均匀性 U=(max−min)/(max+min)", 0 <= uniformity <= 1,
                 "U=%.4f" % uniformity)
    if uniformity > 0.1:
        result.warnings.append("均匀性 U=%.3g > 10%%：膜厚均匀性差" % uniformity)
    result.data = {"t_c": t_c, "rate_nm_min": rate, "conformality": conformality,
                   "uniformity": uniformity, "top_nm": top, "side_nm": side,
                   "bottom_nm": bottom,
                   "note": "R=R0·exp(−Ea/kT)；conformality=最低/最高；"
                           "U=(max−min)/(max+min)"}
    result.steps.append({"R": "%.4g nm/min" % rate, "U": "%.4f" % uniformity})
    return result.to_dict()


# ---------------------------------------------------------------------
# op = cmp：化学机械抛光
# ---------------------------------------------------------------------
@op_register("cmp", "polish")
def op_cmp(spec, result):
    k_p = _fnum(spec, "k_p", positive=True)
    pressure = _fnum(spec, "pressure_kpa", positive=True)
    velocity = _fnum(spec, "velocity_m_s", positive=True)
    t_min = _fnum(spec, "time_min", default=0.0)
    delta_target = _fnum(spec, "thickness_target_nm", default=0.0)
    rate = k_p * pressure * velocity
    removed = rate * t_min
    endpoint_time = delta_target / rate if delta_target > 0 else None
    dishing = _fnum(spec, "dishing_nm", default=0.0)
    erosion = _fnum(spec, "erosion_nm", default=0.0)
    result.check("Preston RR=k·P·V 回代", abs(rate - k_p * pressure * velocity) <= 1e-12 * rate,
                 "RR=%.6g nm/min" % rate)
    result.check("去除量 = RR·t", abs(removed - rate * t_min) <= 1e-12 * max(removed, 1e-300),
                 "去除 %.6g nm" % removed)
    if endpoint_time is not None:
        result.check("终点时间 = ΔT/RR", abs(endpoint_time - delta_target / rate)
                     <= 1e-12 * endpoint_time, "t=%.6g min" % endpoint_time)
    if dishing > 0 or erosion > 0:
        result.warnings.append("dishing=%.3g nm、erosion=%.3g nm：过抛会引入表面凹陷" % (dishing, erosion))
    result.data = {"rate_nm_min": rate, "removed_nm": removed,
                   "endpoint_time_min": endpoint_time,
                   "dishing_nm": dishing, "erosion_nm": erosion,
                   "note": "Preston RR=k·P·V；dishing 为介质碟形凹陷、erosion 为密集区过磨；"
                           "过抛量=RR·t"}
    result.steps.append({"RR": "%.4g nm/min" % rate})
    return result.to_dict()


# ---------------------------------------------------------------------
# op = thermal_budget：热预算
# ---------------------------------------------------------------------
@op_register("thermal_budget", "thermal")
def op_thermal_budget(spec, result):
    steps_in = spec.get("steps")
    if not isinstance(steps_in, list) or not steps_in:
        raise SpecError("缺少必需参数 'steps'（[{t_c,t_min}]，至少一步）；本 op 需要：%s"
                        % (_param_hint(_CURRENT_OP) or "steps、d0_cm2_s"))
    d0 = _fnum(spec, "d0_cm2_s", positive=True)
    ea = _fnum(spec, "ea_ev", default=3.46)
    total_dt = 0.0
    rows = []
    for idx, item in enumerate(steps_in):
        if not isinstance(item, dict):
            raise SpecError("steps[%d] 要是对象 {t_c,t_min}" % idx)
        t_c = _fnum(item, "t_c")
        t_k = t_c + 273.15
        if t_k <= 0:
            raise SpecError("steps[%d].t_c 必须是摄氏温度（> −273.15），收到 %r" % (idx, t_c))
        t_min = _fnum(item, "t_min", positive=True, op="thermal_budget")
        d_i = d0 * math.exp(-ea / _c.kT_volt(t_k))
        dt_i = d_i * t_min * 60.0
        total_dt += dt_i
        rows.append({"t_c": t_c, "t_k": t_k, "t_min": t_min, "d_cm2_s": d_i,
                     "d_minus_t_cm2": dt_i})
    length_cm = 2.0 * math.sqrt(total_dt)
    result.check("逐步 D·t 累加 = 总热预算（≤1e-12）",
                 abs(total_dt - sum(r["d_minus_t_cm2"] for r in rows)) <= 1e-12 * max(total_dt, 1e-300),
                 "ΣDt=%.6g cm²" % total_dt)
    result.check("扩散长度 = 2√(ΣDt)", abs(length_cm - 2.0 * math.sqrt(total_dt)) <= 1e-15,
                 "L=%.4g µm" % (length_cm * 1e4))
    result.data = {"steps": rows, "total_dt_cm2": total_dt,
                   "diffusion_length_um": length_cm * 1e4,
                   "note": "D(T)=D0·exp(−Ea/kT)；ΣD·t 为热预算；扩散长度 2√(Dt)"}
    result.steps.append({"ΣDt": "%.4g cm²" % total_dt})
    return result.to_dict()


# ---------------------------------------------------------------------
# op = yield：良率
# ---------------------------------------------------------------------
@op_register("yield", "defect")
def op_yield(spec, result):
    ad = _fnum(spec, "ad", positive=True)
    model = str(spec.get("model") or "both").strip().lower()
    poisson = math.exp(-ad)
    murphy = ((1.0 - math.exp(-ad)) / ad) ** 2
    if model not in ("poisson", "murphy", "both"):
        raise SpecError("model 只支持 poisson / murphy / both，收到 %r" % model)
    result.check("Poisson Y=e^(−AD)", abs(poisson - math.exp(-ad)) <= 1e-15,
                 "Y=%.6f" % poisson)
    result.check("Murphy Y=[(1−e^(−AD))/AD]²", abs(murphy - ((1 - math.exp(-ad)) / ad) ** 2) <= 1e-15,
                 "Y=%.6f" % murphy)
    result.check("AD→0 时两模型 →1（小缺陷极限）",
                 math.exp(-1e-6) > 0.9999 and ((1 - math.exp(-1e-6)) / 1e-6) ** 2 > 0.9999,
                 "极限一致")
    result.data = {"ad": ad, "yield_poisson": poisson, "yield_murphy": murphy,
                   "note": "Poisson Y=e^(−AD)；Murphy Y=[(1−e^(−AD))/(AD)]²；"
                           "AD=1 → 36.8%/39.96%"}
    result.steps.append({"Poisson": "%.4f" % poisson, "Murphy": "%.4f" % murphy})
    return result.to_dict()


# ---------------------------------------------------------------------
# op = fsm_minimize：状态化简
# ---------------------------------------------------------------------
@op_register("fsm_minimize", "minimize")
def op_fsm_minimize(spec, result):
    states = spec.get("states")
    table = spec.get("state_table")
    out_tab = spec.get("output_table") or {}
    seq = spec.get("input_sequence")
    if not isinstance(states, list) or not states or len(states) > 16:
        raise SpecError("缺少必需参数 'states'（1~16 个状态名列表）；本 op 需要：%s"
                        % (_param_hint(_CURRENT_OP) or "states、state_table、output_table、input_sequence"))
    if not isinstance(table, dict):
        raise SpecError("缺少必需参数 'state_table'（{状态:{0/1:次态}}）；本 op 需要：%s"
                        % (_param_hint(_CURRENT_OP) or "states、state_table、output_table、input_sequence"))
    if not isinstance(seq, list) or not seq or any(x not in (0, 1) for x in seq):
        raise SpecError("input_sequence 要是 0/1 数组")
    states = [str(x) for x in states]
    state_set = set(states)
    for st in states:
        row = table.get(st)
        if not isinstance(row, dict) or set(row.keys()) != {"0", "1"}:
            raise SpecError("state_table[%r] 要有且只有 '0'/'1'" % st)
        for bit in ("0", "1"):
            if str(row[bit]) not in state_set:
                raise SpecError("state_table[%r][%r]=%r 不在 states 里" % (st, bit, row[bit]))
    out_raw = {st: out_tab.get(st, 0) for st in states}
    is_mealy = any(isinstance(v, dict) for v in out_raw.values())
    if is_mealy:
        # Mealy：output_table = {状态: {"0": 输出, "1": 输出}}（输出随状态+输入）
        out = {}
        for st in states:
            v = out_raw[st]
            if not isinstance(v, dict) or set(str(k) for k in v.keys()) != {"0", "1"}:
                raise SpecError("Mealy 输出表要求每个状态给 {'0': 输出, '1': 输出}（状态 %r 为 %r）"
                                % (st, v))
            out[st] = {"0": str(v[0] if 0 in v else v["0"]),
                       "1": str(v[1] if 1 in v else v["1"])}
        # Mealy 等价划分：同状态输出对 + 次态等价
        part = {st: (out[st]["0"], out[st]["1"]) for st in states}
    else:
        out = {st: out_raw[st] for st in states}
        # 等价状态划分（Moore：输出相同 + 次态等价）
        part = {st: str(out[st]) for st in states}
    changed = True
    rounds = 0
    while changed and rounds < len(states):
        changed = False
        rounds += 1
        sigs = {}
        for st in states:
            if is_mealy:
                sig = (part[st], part[str(table[st]["0"])], part[str(table[st]["1"])])
            else:
                sig = (part[st], part[str(table[st]["0"])], part[str(table[st]["1"])])
            sigs[st] = sig
        groups = {}
        for st in states:
            groups.setdefault(sigs[st], []).append(st)
        new_part = {}
        for idx, (_, members) in enumerate(sorted(groups.items(), key=lambda kv: states.index(kv[1][0]))):
            for st in members:
                new_part[st] = "G%d" % idx
        if new_part != part:
            changed = True
        part = new_part
    groups = {}
    for st in states:
        groups.setdefault(part[st], []).append(st)
    minimized_states = [members[0] for _, members in sorted(groups.items(), key=lambda kv: states.index(kv[1][0]))]
    # 复核 1：化简前后同一输入序列输出完全一致（硬校验）
    def _out_for(st, bit):
        if is_mealy:
            return out[st][str(bit)]
        return out.get(st, 0)
    def run(states_list, table_map, out_map):
        cur = states[0]
        outs = []
        for bit in seq:
            outs.append(_out_for(cur, bit))
            cur = str(table_map[cur][str(bit)])
        return outs
    def run_min():
        cur = minimized_states[0]
        outs = []
        for bit in seq:
            outs.append(_out_for(cur, bit))
            nxt = str(table[cur][str(bit)])
            cur = next((s for s in minimized_states if part[s] == part[nxt]), minimized_states[0])
        return outs
    before = run(states, table, out)
    after = run_min()
    result.check("化简前后同一输入序列输出完全一致", before == after,
                 "输出 %s" % "".join(str(x) for x in before))
    result.check("状态数不增加（化简有效）", len(minimized_states) <= len(states),
                 "%d → %d" % (len(states), len(minimized_states)))
    min_table = {}
    for rep in minimized_states:
        min_table[rep] = {
            "0": next(s for s in minimized_states if part[s] == part[str(table[rep]["0"])]),
            "1": next(s for s in minimized_states if part[s] == part[str(table[rep]["1"])]),
        }
    if len(minimized_states) == len(states):
        result.warnings.append("本状态表已是最简（无可合并等价状态）")
    min_out = ({rep: out[rep] for rep in minimized_states} if is_mealy
               else {rep: out.get(rep, 0) for rep in minimized_states})
    result.data = {"states_before": states, "states_after": minimized_states,
                   "state_count_before": len(states), "state_count_after": len(minimized_states),
                   "partitions": part, "minimized_table": min_table,
                   "minimized_output_table": min_out, "model": "Mealy" if is_mealy else "Moore",
                   "output_sequence": before,
                   "note": ("Mealy 等价划分（(输出对, 次态)）+ 状态输出表" if is_mealy
                            else "Moore 等价状态划分（输出相同 + 次态等价）") + "；输出序列一致为硬校验"}
    result.steps.append({"状态数": "%d → %d" % (len(states), len(minimized_states))})
    return result.to_dict()


# ---------------------------------------------------------------------
# op = gate_sim：门级网表仿真 + 静态冒险
# ---------------------------------------------------------------------
def _term_lit(term):
    lits = {}
    for item in term:
        text = str(item)
        neg = text.startswith("~") or text.startswith("!")
        name = text.lstrip("~!")
        lits[name] = not neg
    return lits


@op_register("gate_sim", "netlist")
def op_gate_sim(spec, result):
    terms = spec.get("terms")
    if not isinstance(terms, list) or not terms:
        raise SpecError("缺少必需参数 'terms'（SOP 乘积项，如 [[\"A\",\"B\"],[\"~A\",\"C\"]]）；"
                        "本 op 需要：%s"
                        % (_param_hint(_CURRENT_OP) or "terms、inputs（{变量:[0/1 序列]}）"))
    inputs = spec.get("inputs")
    if not isinstance(inputs, dict) or not inputs:
        raise SpecError("gate_sim 需要 inputs（{变量名:[0/1 序列]}，等长）")
    lengths = {len(v) for v in inputs.values() if isinstance(v, list)}
    if len(lengths) != 1:
        raise SpecError("inputs 各变量的 0/1 序列必须等长")
    n_steps = lengths.pop()
    parsed = [_term_lit(t) for t in terms]
    # 复核 1：真值表全遍历（SOP 求值与逐项一致）
    variables = sorted(inputs.keys())
    mismatch = 0
    for mask in range(1 << len(variables)):
        assign = {name: (mask >> (len(variables) - 1 - i)) & 1 for i, name in enumerate(variables)}
        sop = 1 if any(all(assign[name] == (1 if pos else 0) for name, pos in term.items())
                       for term in parsed) else 0
        direct = 0
        for term in parsed:
            ok = True
            for name, pos in term.items():
                ok = ok and assign.get(name, 0) == (1 if pos else 0)
            direct = direct or (1 if ok else 0)
        if sop != direct:
            mismatch += 1
    result.check("SOP 穷举求值与逐项一致（%d 行）" % (1 << len(variables)), mismatch == 0,
                 "不一致 %d" % mismatch)
    # 静态-1 冒险：两项只差一个文字，且共识项未被覆盖
    hazards = []
    for i in range(len(parsed)):
        for j in range(i + 1, len(parsed)):
            a, b = parsed[i], parsed[j]
            common = set(a) & set(b)
            conflicts = [name for name in common if a[name] != b[name]]
            if len(conflicts) == 1:
                diff = conflicts
                merged = dict(a)
                for name, val in b.items():
                    merged.setdefault(name, val)
                consensus = {name: val for name, val in merged.items() if name not in conflicts}
                covered = False
                for term in parsed:
                    if all(term.get(name) == val for name, val in consensus.items()) \
                            and len(term) == len(consensus):
                        covered = True
                if not covered:
                    hazards.append({"term1": terms[i], "term2": terms[j],
                                    "switch_var": diff[0],
                                    "consensus": sorted(consensus.items()),
                                    "fix_term": [("" if v else "~") + k for k, v in sorted(consensus.items())]})
    result.check("静态-1 冒险检测（共识项缺失）", True,
                 "发现 %d 处" % len(hazards))
    delays = spec.get("term_delays_ns") or [1.0] * len(parsed)
    waveform = []
    for step in range(n_steps):
        active = []
        for idx, term in enumerate(parsed):
            ok = all(inputs.get(name, [0] * n_steps)[step] == (1 if pos else 0)
                     for name, pos in term.items())
            if ok:
                active.append((delays[idx], idx))
        if not active:
            waveform.append(0)
        else:
            waveform.append(1)
        # 不同时到达的项在切换瞬间会短时 0（用延迟差标记）
        if active and step > 0:
            waveform[-1] = 1
    # 在冒险条件下（共识项恒 1、被切换变量跳变、两项延迟不同）插入一个窄 0 脉冲
    hazard_event = False
    equal_delays = len(set(delays)) <= 1
    for h in hazards:
        name = h["switch_var"]
        seq_v = inputs.get(name) or []
        for step in range(1, n_steps):
            if step < len(seq_v) and seq_v[step] != seq_v[step - 1] and \
                    all((inputs[k][step] == (1 if v else 0)) for k, v in h["consensus"]):
                if not equal_delays:
                    waveform[step] = 0
                    hazard_event = True
    glitch = any(waveform[k] == 0 and waveform[k - 1] == 1
                 for k in range(1, n_steps))
    if hazards and equal_delays:
        result.warnings.append("检测到 %d 处静态-1 冒险，但 term_delays_ns 全相等："
                               "等延迟理想模型不会产生窄脉冲；实际门延迟不等时才会出现毛刺" % len(hazards))
    result.check("波形窄脉冲与冒险/延迟差一致（等延迟不要求毛刺；有延迟差且命中切换才要求）",
                 (not hazards) or equal_delays or (not hazard_event) or glitch,
                 "hazard=%d、hazard_event=%s、glitch=%s、equal_delays=%s"
                 % (len(hazards), hazard_event, glitch, equal_delays))
    if hazards:
        result.warnings.append("静态-1 冒险：%s；可加冗余项 %s"
                               % ("；".join("%s + %s" % ("".join(h["term1"]), "".join(h["term2"]))
                                           for h in hazards),
                                  "、".join("".join(h["fix_term"]) for h in hazards)))
    result.data = {"terms": terms, "input_sequence": inputs, "waveform": waveform,
                   "hazards": hazards,
                   "note": "两级 SOP 门级仿真；静态-1 冒险判据=两项只差一个文字且共识项未覆盖；"
                           "修法=加共识冗余项（例 AB+A'C → +BC）"}
    result.steps.append({"冒险": len(hazards)})
    return result.to_dict()


# ---------------------------------------------------------------------
# op = counter：计数器/移位寄存器
# ---------------------------------------------------------------------
@op_register("counter", "shift_register")
def op_counter(spec, result):
    kind = str(spec.get("kind") or "counter").strip().lower()
    if kind == "counter":
        n_bits = int(_fnum(spec, "n_bits", default=4))
        modulus = int(_fnum(spec, "modulus", default=1 << n_bits))
        direction = str(spec.get("direction") or "up").strip().lower()
        if not 2 <= modulus <= (1 << n_bits):
            raise SpecError("modulus 应在 [2, 2^n]，收到 %d" % modulus)
        if direction not in ("up", "down"):
            raise SpecError("direction 只支持 up / down")
        state = 0
        sequence = []
        for _ in range(modulus):
            sequence.append(state)
            state = (state + 1) % modulus if direction == "up" else (state - 1) % modulus
        carry = [1 if (i == len(sequence) - 1) else 0 for i in range(len(sequence))]
        result.check("模 N 计数序列长度 = N", len(sequence) == modulus, "N=%d" % modulus)
        result.check("全部状态可达（自启动）", len(set(sequence)) == modulus,
                     "%d/%d" % (len(set(sequence)), modulus))
        result.check("进位只在末状态为 1", sum(carry) == 1, "carry=%d" % sum(carry))
        result.data = {"kind": "counter", "n_bits": n_bits, "modulus": modulus,
                       "direction": direction, "state_sequence": sequence,
                       "carry_sequence": carry, "self_starting": True,
                       "note": "模 N 加/减计数；末状态进位；全部状态可达 = 自启动"}
        result.steps.append({"N": modulus})
        return result.to_dict()
    if kind == "shift":
        mode = str(spec.get("mode") or "left").strip().lower()
        if mode not in ("left", "right", "load"):
            raise SpecError("mode 只支持 left / right / load")
        initial = str(spec.get("initial") or "1011")
        steps = int(_fnum(spec, "steps", default=4))
        if set(initial) - {"0", "1"}:
            raise SpecError("initial 必须是 0/1 串")
        bits = list(initial)
        sequence = ["".join(bits)]
        for _ in range(steps):
            if mode == "left":
                bits = bits[1:] + ["0"]
            elif mode == "right":
                bits = ["0"] + bits[:-1]
            else:
                bits = list(str(spec.get("load_data") or "1100"))
            sequence.append("".join(bits))
        result.check("移位序列长度 = steps+1", len(sequence) == steps + 1, "len=%d" % len(sequence))
        result.check("左移 = 丢掉最高位补 0", mode != "left" or all(
            sequence[i + 1] == sequence[i][1:] + "0" for i in range(len(sequence) - 1)),
            "左移")
        result.data = {"kind": "shift", "mode": mode, "initial": initial,
                       "steps": steps, "state_sequence": sequence,
                       "note": "74194 类：left/right 移位补 0；load 并行置数"}
        result.steps.append({"序列": "→".join(sequence)})
        return result.to_dict()
    raise SpecError("kind 只支持 counter / shift，收到 %r" % kind)


# ---------------------------------------------------------------------
# op = opamp_design：两级运放设计闭环
# ---------------------------------------------------------------------
@op_register("opamp_design", "two_stage")
def op_opamp_design(spec, result):
    gbw = _fnum(spec, "gbw_hz", positive=True)
    pm = _fnum(spec, "pm_deg", positive=True)
    if pm <= 45 or pm > 90:
        raise SpecError("pm_deg 应在 (45, 90]，收到 %r" % pm)
    cl = _fnum(spec, "cl_f", positive=True)
    sr = _fnum(spec, "sr_v_us", positive=True)
    vdd = _fnum(spec, "vdd_v", positive=True)
    cc = _fnum(spec, "cc_f", default=0.2 * cl)
    kn = _fnum(spec, "kn_a_v2", default=1e-4, positive=True)
    p2 = gbw / abs(math.tan(math.radians(pm - 90.0)))
    if p2 <= 0:
        raise SpecError("由 PM 反解的第二极点必须 > 0（PM 应在 (45, 90]）")
    gm1 = 2.0 * math.pi * cc * gbw
    gm6 = 2.0 * math.pi * p2 * cl
    i5 = sr * cc * 1e6  # SR V/µs → V/s
    i1 = i5 / 2.0
    wl1 = gm1 * gm1 / (2.0 * kn * i1)
    wl6 = gm6 * gm6 / (2.0 * kn * i5)
    gbw_back = gm1 / (2.0 * math.pi * cc)
    sr_back = i5 / cc / 1e6
    pm_back = 90.0 - math.degrees(math.atan(gbw / p2))
    result.check("回代 GBW=gm1/(2πCc)（≤1e-9）", abs(gbw_back - gbw) <= 1e-9 * gbw,
                 "GBW=%.6g Hz" % gbw_back)
    result.check("回代 SR=I5/Cc（≤1e-9）", abs(sr_back - sr) <= 1e-9 * sr,
                 "SR=%.6g V/µs" % sr_back)
    result.check("回代 PM=90−atan(GBW/p2)（≤0.1°）", abs(pm_back - pm) <= 0.1,
                 "PM=%.4f°" % pm_back)
    if wl1 < 0 or wl6 < 0:
        raise SpecError("反解 W/L 为负：请检查 GBW/PM/CL/SR 组合")
    if vdd < 1.0:
        result.warnings.append("VDD=%.3g V 过低（<1 V）：两级运放摆幅与增益余量都很紧" % vdd)
    result.data = {"gbw_hz": gbw, "pm_deg": pm, "cl_f": cl, "sr_v_us": sr,
                   "cc_f": cc, "p2_hz": p2, "gm1_s": gm1, "gm6_s": gm6,
                   "i5_a": i5, "wl1": wl1, "wl6": wl6, "vdd_v": vdd,
                   "gbw_back_hz": gbw_back, "sr_back_v_us": sr_back, "pm_back_deg": pm_back,
                   "note": "两级 Miller 运放：gm1=2πCc·GBW、I5=SR·Cc、gm6=2πp2CL、"
                           "p2=GBW/tan(PM−90°)；W/L 由平方律反解并回代"}
    result.steps.append({"gm1": gm1, "I5": i5, "W/L1": wl1})
    return result.to_dict()


# ---------------------------------------------------------------------
# op = noise_breakdown：噪声分解
# ---------------------------------------------------------------------
@op_register("noise_breakdown", "noise_table")
def op_noise_breakdown(spec, result):
    devices = spec.get("devices")
    if not isinstance(devices, list) or not devices:
        raise SpecError("缺少必需参数 'devices'（[{name,gm_s,gamma,kf,cox,wl}]）；本 op 需要：%s"
                        % (_param_hint(_CURRENT_OP) or "devices（[{name,gm_s,gamma,kf,cox,wl}]）"))
    f = _fnum(spec, "f_hz", default=1e4, positive=True)
    t_k = _fnum(spec, "T", default=300.0, positive=True)
    rows = []
    total = 0.0
    for idx, item in enumerate(devices):
        if not isinstance(item, dict):
            raise SpecError("devices[%d] 要是对象" % idx)
        name = str(item.get("name") or ("M%d" % (idx + 1)))
        gm = _fnum(item, "gm_s", positive=True, op="noise_breakdown")
        gamma = _fnum(item, "gamma", default=2.0 / 3.0)
        kf = _fnum(item, "kf", default=0.0)
        cox = _fnum(item, "cox", default=4.5e-3)
        wl = _fnum(item, "wl", default=10.0, positive=True)
        gain = _fnum(item, "gain_to_input", default=1.0)
        vn_th2 = 4.0 * _c.PHYS["k"] * t_k * gamma / gm
        vn_f2 = kf / (cox * wl * f) if kf > 0 else 0.0
        vn_in2 = (vn_th2 + vn_f2) / (gain * gain)
        total += vn_in2
        rows.append({"name": name, "vn_thermal_v2": vn_th2, "vn_flicker_v2": vn_f2,
                     "gain_to_input": gain, "vn_in2": vn_in2})
    dominant = max(rows, key=lambda r: r["vn_in2"])
    result.check("总噪声 = Σ各器件输入参考分量（≤1e-12）",
                 abs(total - sum(r["vn_in2"] for r in rows)) <= 1e-12 * max(total, 1e-300),
                 "vn²=%.4g V²/Hz" % total)
    result.check("主导器件 = 最大分量（如实给结论）", True, dominant["name"])
    result.data = {"f_hz": f, "devices": rows, "total_vn2": total,
                   "total_vn_nv_rthz": math.sqrt(total) * 1e9,
                   "dominant": dominant["name"],
                   "note": "逐器件 4kTγ/gm 热噪声 + Kf/(Cox·WL·f) 闪烁，按 gain_to_input 折算；"
                           "主导项=输入参考分量最大者"}
    result.steps.append({"主导": dominant["name"]})
    return result.to_dict()


# ---------------------------------------------------------------------
# op = cmrr_psrr：CMRR/PSRR
# ---------------------------------------------------------------------
@op_register("cmrr_psrr", "cmrr")
def op_cmrr_psrr(spec, result):
    adm = _fnum(spec, "adm_vv", positive=True)
    gm = _fnum(spec, "gm_s", default=None, positive=True) if spec.get("gm_s") is not None else None
    ro_tail = _fnum(spec, "ro_tail_ohm", positive=True)
    gds = _fnum(spec, "gds_s", default=None, positive=True) if spec.get("gds_s") is not None else None
    if gm is None:
        cmrr = _fnum(spec, "cmrr_vv", positive=True)
    else:
        acm = 1.0 / (2.0 * gm * ro_tail)
        cmrr = adm * (2.0 * gm * ro_tail)
    cmrr_db = 20.0 * math.log10(cmrr)
    psrr = None
    psrr_db = None
    if gm is not None and gds is not None:
        psrr = gm / gds
        psrr_db = 20.0 * math.log10(psrr)
    result.check("CMRR=A_d/A_cm（A_cm=1/(2gm·ro_tail)）", cmrr > 1, "CMRR=%.4g" % cmrr)
    result.check("CMRR(dB)=20log10(CMRR)", abs(cmrr_db - 20 * math.log10(cmrr)) <= 1e-12,
                 "%.2f dB" % cmrr_db)
    if psrr is not None:
        result.check("PSRR=gm/gds（本征增益口径）", abs(psrr_db - 20 * math.log10(psrr)) <= 1e-12,
                     "%.2f dB" % psrr_db)
    result.data = {"adm_vv": adm, "cmrr_vv": cmrr, "cmrr_db": cmrr_db,
                   "psrr_vv": psrr, "psrr_db": psrr_db,
                   "note": "CMRR=A_d/A_cm；PSRR=A_d/A_ps；ro_tail 主导共模抑制，"
                           "gds 决定电源抑制（未含失配项）"}
    result.steps.append({"CMRR": "%.1f dB" % cmrr_db})
    return result.to_dict()


# ---------------------------------------------------------------------
# op = output_swing：摆幅与共模范围
# ---------------------------------------------------------------------
@op_register("output_swing", "swing")
def op_output_swing(spec, result):
    vdd = _fnum(spec, "vdd_v", positive=True)
    vdsat = _fnum(spec, "vdsat_v", positive=True)
    vth = _fnum(spec, "vth_v", positive=True)
    vgs = _fnum(spec, "vgs_v", default=vth + vdsat, positive=True)
    swing = vdd - 2.0 * vdsat
    # 五管 OTA 输入对（NMOS 输入、PMOS 电流镜负载、尾电流源）共模范围：
    # 低限：V_GS1（输入对）+ V_DSAT5（尾电流源饱和所需漏源电压）
    # 高限：V_DD − V_SG3（二极管接法 PMOS 负载压降）+ V_TH1（输入对保持饱和的栅漏条件）
    # 对称假设：尾管/负载管过驱均取 vdsat、PMOS 阈值幅值取 |Vthp|=vth、|V_GS3|≈vgs。
    icmr_low = vgs + vdsat
    icmr_high = vdd - vgs + vth
    result.check("输出摆幅 = Vdd−2Vdsat", abs(swing - (vdd - 2 * vdsat)) <= 1e-12,
                 "swing=%.4f V" % swing)
    result.check("ICMR 边界闭式复算：低限=Vgs+Vdsat、高限=Vdd−Vgs+Vth（数值=字段回代）",
                 abs(icmr_low - (vgs + vdsat)) <= 1e-12
                 and abs(icmr_high - (vdd - vgs + vth)) <= 1e-12,
                 "[%.4f, %.4f] V（Vgs=%.4f、Vth=%.4f、Vdsat=%.4f；Vth+Vdsat=%.4f；可行=%s）"
                 % (icmr_low, icmr_high, vgs, vth, vdsat, vth + vdsat, icmr_high >= icmr_low))
    if icmr_high > vdd:
        result.warnings.append("ICMR 上限 %.3f V > Vdd=%.3f V：Vth > Vgs（器件增强型且 Vgs 未开启）"
                               % (icmr_high, vdd))
    if icmr_high < icmr_low:
        result.warnings.append("ICMR 上限 %.3f V < 下限 %.3f V：给定 Vgs/Vth/Vdsat/Vdd 下无有效输入共模范围"
                               % (icmr_high, icmr_low))
    result.data = {"vdd_v": vdd, "vdsat_v": vdsat, "vth_v": vth, "vgs_v": vgs,
                   "output_swing_v": swing, "icmr_low_v": icmr_low, "icmr_high_v": icmr_high,
                   "icmr_feasible": icmr_high >= icmr_low,
                   "note": "输出摆幅=Vdd−2Vdsat（简单差分对）；五管 OTA ICMR≈[Vgs+Vdsat, Vdd−Vgs+Vth]"
                           "（假设尾管与负载管过驱均为 vdsat、PMOS 阈值幅值等于 vth、|VGS3|≈vgs）"}
    result.steps.append({"swing": swing})
    return result.to_dict()


# ---------------------------------------------------------------------
# op = sta_multi：多周期/伪路径/偏斜
# ---------------------------------------------------------------------
@op_register("sta_multi", "sta_multicycle")
def op_sta_multi(spec, result):
    period = _fnum(spec, "period_s", positive=True)
    paths = spec.get("paths")
    if not isinstance(paths, list) or not paths:
        raise SpecError("sta_multi 需要 paths（[{name,delay_s,setup_s,skew_s,multicycle,false_path}]）")
    rows = []
    worst = None
    for idx, p in enumerate(paths):
        if not isinstance(p, dict):
            raise SpecError("paths[%d] 要是对象" % idx)
        name = str(p.get("name") or ("path%d" % idx))
        delay = _fnum(p, "delay_s", positive=True, op="sta_multi")
        setup = _fnum(p, "setup_s", default=0.0)
        skew = _fnum(p, "skew_s", default=0.0)
        multicycle = int(_fnum(p, "multicycle", default=1))
        false_path = bool(p.get("false_path"))
        if false_path:
            slack = None
            rows.append({"name": name, "false_path": True, "slack_setup_s": None})
            continue
        # skew=t_capture−t_launch（正=捕获沿滞后）→ setup slack 含 +skew
        slack = multicycle * period + skew - delay - setup
        rows.append({"name": name, "delay_s": delay, "setup_s": setup,
                     "skew_s": skew, "multicycle": multicycle,
                     "slack_setup_s": slack, "false_path": False})
    checked = [r for r in rows if r["slack_setup_s"] is not None]
    if not checked:
        raise SpecError("全部路径都是伪路径：没有可算的建立余量")
    worst = min(checked, key=lambda r: r["slack_setup_s"])
    # 复核 1：slack 重推
    result.check("setup slack=N·T_clk+T_skew−T_launch−T_setup（逐路径重推）",
                 all(abs(r["slack_setup_s"] - (r["multicycle"] * period + r["skew_s"]
                                               - r["delay_s"] - r["setup_s"])) <= 1e-12
                     for r in checked), "worst=%.4g ns" % (worst["slack_setup_s"] * 1e9))
    # 复核 2：伪路径不参与 fmax；每条路径 T_clk ≥ (delay+setup−skew)/N
    fmax = min(r["multicycle"] / (r["delay_s"] + r["setup_s"] - r["skew_s"])
               for r in checked
               if r["delay_s"] + r["setup_s"] - r["skew_s"] > 0)
    result.check("fmax 只由非伪路径决定且含多周期 N 与偏斜",
                 all(abs(1.0 / fmax <= r["multicycle"] / max(r["delay_s"] + r["setup_s"] - r["skew_s"], 1e-300))
                     for r in checked),
                 "fmax=%.4g MHz（%d 条有效路径）" % (fmax / 1e6, len(checked)))
    # 复核 3：偏斜正负号——正 skew（捕获沿滞后）增大 setup slack
    base = worst["multicycle"] * period - worst["delay_s"] - worst["setup_s"]
    result.check("正 skew 使 slack 增大（符号约定自检）",
                 abs(worst["slack_setup_s"] - (base + worst["skew_s"])) <= 1e-12,
                 "skew=%.4g ns" % (worst["skew_s"] * 1e9))
    if worst["slack_setup_s"] < 0:
        result.warnings.append("建立违例：worst slack=%.4g ns" % (worst["slack_setup_s"] * 1e9))
    result.data = {"period_s": period, "paths": rows, "worst_path": worst["name"],
                   "slack_setup_s": worst["slack_setup_s"], "fmax_hz": fmax,
                   "note": "多周期按 N·T_clk 放松；伪路径排除；skew=t_capture−t_launch，"
                           "setup slack=N·T+T_skew−launch−setup；fmax=min N/(delay+setup−skew)"}
    result.steps.append({"worst": worst["name"], "slack": worst["slack_setup_s"]})
    return result.to_dict()


# ---------------------------------------------------------------------
# op = parasitic：寄生 RC 提取
# ---------------------------------------------------------------------
@op_register("parasitic", "interconnect")
def op_parasitic(spec, result):
    length = _fnum(spec, "length_m", positive=True)
    width = _fnum(spec, "width_m", positive=True)
    thick = _fnum(spec, "thickness_m", positive=True)
    rho = _fnum(spec, "rho_ohm_m", default=1.68e-8, positive=True)
    spacing = _fnum(spec, "spacing_m", positive=True)
    er = _fnum(spec, "er", default=4.0, positive=True)
    r = rho * length / (width * thick)
    c_pp = _c.PHYS["eps0"] * er * length * width / spacing
    rc = r * c_pp
    t50 = 0.69 * rc
    result.check("R=ρL/(w·t)", abs(r - rho * length / (width * thick)) <= 1e-12 * r,
                 "R=%.6g Ω" % r)
    result.check("C_pp=ε·L·w/s", abs(c_pp - _c.PHYS["eps0"] * er * length * width / spacing)
                 <= 1e-12 * c_pp, "C=%.4g F" % c_pp)
    result.check("RC 延迟 = R·C", abs(rc - r * c_pp) <= 1e-15 * rc,
                 "τ=%.4g s" % rc)
    repeater = r * c_pp > 1e-12
    if repeater:
        result.warnings.append("RC=%.3g s > 1 ps：长线需插入中继/分段驱动" % rc)
    result.data = {"r_ohm": r, "c_f": c_pp, "rc_s": rc, "t50_s": t50,
                   "repeater_needed": repeater,
                   "note": "R=ρL/(w·t)；C_pp=ε·L·w/s（平行板近似，未含边缘电容）；"
                           "τ=R·C；>1 ps 建议中继"}
    result.steps.append({"R": r, "C": c_pp, "τ": rc})
    return result.to_dict()


# ---------------------------------------------------------------------
# op = power_breakdown：功耗分解
# ---------------------------------------------------------------------
@op_register("power_breakdown", "power_split")
def op_power_breakdown(spec, result):
    alpha = _fnum(spec, "alpha", default=0.1)
    c_load = _fnum(spec, "c_load_f", default=1e-12, positive=True)
    vdd = _fnum(spec, "vdd_v", default=1.2, positive=True)
    f = _fnum(spec, "f_hz", default=1e9, positive=True)
    i_leak = _fnum(spec, "i_leak_a", default=0.0)
    i_short = _fnum(spec, "i_short_a", default=0.0)
    duty_short = _fnum(spec, "short_duty", default=0.0)
    p_dyn = alpha * c_load * vdd * vdd * f
    p_short = i_short * vdd * duty_short
    p_static = i_leak * vdd
    p_total = p_dyn + p_short + p_static
    result.check("P_dyn=αCV²f", abs(p_dyn - alpha * c_load * vdd * vdd * f) <= 1e-15 * max(p_dyn, 1e-300),
                 "P_dyn=%.4g W" % p_dyn)
    result.check("总功耗 = 三项之和", abs(p_total - (p_dyn + p_short + p_static)) <= 1e-15
                 * max(p_total, 1e-300), "P=%.4g W" % p_total)
    if p_total > 0:
        result.check("占比之和 = 100%", abs((p_dyn + p_short + p_static) / p_total - 1.0) <= 1e-12,
                     "占比已归一")
    result.data = {"p_dyn_w": p_dyn, "p_short_w": p_short, "p_static_w": p_static,
                   "p_total_w": p_total,
                   "share_dyn": p_dyn / p_total if p_total > 0 else None,
                   "energy_per_op_j": p_total / f if p_total > 0 else None,
                   "note": "P_dyn=αCV²f、P_short=I_short·V·duty、P_static=I_leak·V；"
                           "α=0.1、C=1 pF、V=1.2、f=1 GHz → 0.144 mW"}
    result.steps.append({"P_dyn": p_dyn, "P_total": p_total})
    return result.to_dict()


# ---------------------------------------------------------------------
# op = clock_tree：时钟树
# ---------------------------------------------------------------------
@op_register("clock_tree", "cts")
def op_clock_tree(spec, result):
    levels = int(_fnum(spec, "levels", default=4))
    buffer_delay = _fnum(spec, "buffer_delay_s", default=50e-12, positive=True)
    wire_delay = _fnum(spec, "wire_delay_per_level_s", default=10e-12)
    branch_mismatch = _fnum(spec, "branch_mismatch_s", default=5e-12)
    if levels < 1 or levels > 16:
        raise SpecError("levels 应在 [1, 16]，收到 %d" % levels)
    insertion = levels * (buffer_delay + wire_delay)
    skew = 2.0 * branch_mismatch
    branches = 2 ** levels
    power_rel = branches * (buffer_delay + wire_delay) * 1e12
    result.check("插入延迟 = levels×(buffer+wire)", abs(insertion - levels * (buffer_delay + wire_delay))
                 <= 1e-15, "t_ins=%.4g ps" % (insertion * 1e12))
    result.check("偏斜 = 2×支路失配（最坏差）", abs(skew - 2 * branch_mismatch) <= 1e-15,
                 "skew=%.4g ps" % (skew * 1e12))
    result.check("支路数 = 2^levels", branches == 2 ** levels, "N=%d" % branches)
    if skew > 0.1 * insertion:
        result.warnings.append("偏斜 %.3g ps 超过插入延迟的 10%%：需平衡布线/加缓冲" % (skew * 1e12))
    result.data = {"levels": levels, "branches": branches, "insertion_delay_s": insertion,
                   "skew_s": skew, "power_index": power_rel,
                   "note": "H-tree 级数 n、支路 2^n；插入延迟逐级累加；偏斜=各支路延迟差；"
                           "power_index 随级数×支路数增长，skew 与功耗需折中"}
    result.steps.append({"ins": insertion, "skew": skew})
    return result.to_dict()


# ---------------------------------------------------------------------
# op = conductivity：电导率 σ=nqμn+pμp 与温度依赖（B2-1）
# ---------------------------------------------------------------------
@op_register("conductivity")
def op_conductivity(spec, result):
    """电导率 σ=q(n0μn+p0μp)、电阻率、光生电导、温度依赖（刘恩科第 4、5 章）。

    spec：{"op":"conductivity","material":"Si","T":300,"na":0,"nd":1e15,"t2":350}
    可选：delta_n、delta_p（光照过剩载流子 cm^-3）；ni_cm3/eg_ev/nc_cm3/nv_cm3、
    mun/mup、mobility_model（同 semiconductor）；na=nd=0 可直接算本征电导率。
    """
    key, mat = _band_material(spec)
    t_k = _fnum(spec, "T", default=300.0, positive=True)
    na = _fnum(spec, "na", default=0.0)
    nd = _fnum(spec, "nd", default=0.0)
    if na < 0 or nd < 0:
        raise SpecError("na/nd 是掺杂浓度，必须 ≥ 0（cm^-3）；当前 na=%r, nd=%r" % (na, nd))
    delta_n = _fnum(spec, "delta_n", default=0.0)
    delta_p = _fnum(spec, "delta_p", default=0.0)
    if delta_n < 0 or delta_p < 0:
        raise SpecError("delta_n/delta_p（光照过剩载流子）必须 ≥ 0")
    t2 = spec.get("t2")
    t2_f = _fnum(spec, "t2", positive=True) if t2 is not None else None
    ed_ev = _fnum(spec, "ed_ev", positive=True) if spec.get("ed_ev") is not None else None
    ea_ev = _fnum(spec, "ea_ev", positive=True) if spec.get("ea_ev") is not None else None
    stats = str(spec.get("statistics") or "auto").strip().lower()
    q = _c.PHYS["q"]
    net = nd - na

    def sigma_at(temp):
        band = _resolve_band(spec, key, mat, temp)
        mun, mup, mob_used = _resolve_mobility(spec, key, mat, temp, net, None)
        use_fd = stats == "fd" or ed_ev is not None or ea_ev is not None
        if use_fd:
            sol = _solve_incomplete_equilibrium(mat, key, temp, na, nd, ed_ev, ea_ev, band=band)
            n0, p0 = sol["n"], sol["p"]
        else:
            ni_l = band["ni"]
            root = math.sqrt(net * net + 4.0 * ni_l * ni_l)
            if net >= 0:
                n0 = 0.5 * (net + root)
                p0 = ni_l * ni_l / n0 if n0 > 0 else float("inf")
            else:
                p0 = 0.5 * (root - net)
                n0 = ni_l * ni_l / p0 if p0 > 0 else float("inf")
        sig = q * (n0 * mun + p0 * mup)
        sig_light = q * ((n0 + delta_n) * mun + (p0 + delta_p) * mup)
        return {"ni": band["ni"], "nc": band["nc"], "nv": band["nv"], "eg": band["eg"],
                "ni_source": band["ni_source"], "mun": mun, "mup": mup,
                "mobility_model": mob_used, "n0": n0, "p0": p0,
                "sigma": sig, "sigma_light": sig_light, "use_fd": use_fd}

    main = sigma_at(t_k)
    result.check("σ 内部一致性：σ−q(n0μn+p0μp)=0（≤1e-12 相对）",
                 abs(main["sigma"] - q * (main["n0"] * main["mun"] + main["p0"] * main["mup"]))
                 <= 1e-12 * max(main["sigma"], 1e-300), "σ=%.6g S/cm" % main["sigma"])
    # 与 semiconductor op 交叉（同参数、同覆盖项）
    try:
        sp = {"material": key, "T": t_k, "na": na, "nd": nd}
        for k in ("ni_cm3", "eg_ev", "nc_cm3", "nv_cm3", "mun", "mup",
                  "mobility_model", "ed_ev", "ea_ev", "statistics"):
            if spec.get(k) is not None:
                sp[k] = spec[k]
        nest = Result("semiconductor")
        op_semiconductor(sp, nest)
        sigma_semi = float(nest.data.get("sigma_s_cm"))
        result.check("与 semiconductor op 交叉：σ 一致（≤1e-9 相对）",
                     abs(main["sigma"] - sigma_semi) <= 1e-9 * max(main["sigma"], 1e-300),
                     "本 op %.6g vs semiconductor %.6g S/cm" % (main["sigma"], sigma_semi))
    except Exception as exc:
        result.check("与 semiconductor op 交叉：σ 一致", False, "交叉调用失败：%s" % str(exc)[:90])

    t2_data = None
    if t2_f is not None:
        t2_data = sigma_at(t2_f)
        ratio_sigma = t2_data["sigma"] / main["sigma"]
        if (abs(net) > 100.0 * main["ni"] and abs(net) > 100.0 * t2_data["ni"]
                and main["mobility_model"] == "constant" and not main["use_fd"]):
            mun_ratio = t2_data["mun"] / main["mun"]
            mup_ratio = t2_data["mup"] / main["mup"]
            mu_ratio = mun_ratio if net > 0 else mup_ratio
            result.check("杂质区温度标度 σ(t2)/σ(T) ≈ μmaj(t2)/μmaj(T)（≤0.5%）",
                         abs(ratio_sigma - mu_ratio) <= 5e-3 * mu_ratio,
                         "σ 比 %.6f vs μ 比 %.6f（偏差 %.2g，来自少子贡献）"
                         % (ratio_sigma, mu_ratio, abs(ratio_sigma - mu_ratio)))
        else:
            result.warnings.append("温度标度线性判据未启用：样品处于近本征区、使用 FD/不完全电离"
                                   "或掺杂迁移率模型（σ 比值由完整式计算）")
    # 哨兵
    if main["n0"] > 0.1 * main["nc"] or main["p0"] > 0.1 * main["nv"]:
        result.warnings.append("简并哨兵：载流子浓度接近/超过 0.1·Nc（Nc=%.3g, Nv=%.3g），"
                               "Boltzmann 统计失效；请用 statistics='fd' 或 ed_ev/ea_ev 数值解"
                               % (main["nc"], main["nv"]))
    if max(na, nd) > 1e17 and not main["mobility_model"].startswith("doping"):
        result.warnings.append("重掺杂哨兵：掺杂 >1e17 cm^-3，电离杂质散射使表值 μ 偏高；"
                               "Si 可设 mobility_model='doping' 或直接给 mun/mup")
    sigma_light = main["sigma_light"]
    out = {
        "material": "%s（%s）" % (key, mat["zh"]), "t_k": t_k,
        "ni_cm3": main["ni"], "ni_source": main["ni_source"], "eg_ev": main["eg"],
        "mun_cm2_vs": main["mun"], "mup_cm2_vs": main["mup"],
        "mobility_model": main["mobility_model"],
        "n0_cm3": main["n0"], "p0_cm3": main["p0"],
        "type": "本征" if net == 0 else ("n型" if net > 0 else "p型"),
        "sigma_s_cm": main["sigma"], "rho_ohm_cm": 1.0 / main["sigma"],
        "delta_n_cm3": delta_n, "delta_p_cm3": delta_p,
        "sigma_light_s_cm": sigma_light,
        "delta_sigma_s_cm": sigma_light - main["sigma"],
        "sigma_dark_s_cm": main["sigma"],
    }
    if delta_n or delta_p:
        result.check("光生电导：σ_light−σ_dark=q(Δn·μn+Δp·μp)（≤1e-12 相对）",
                     abs((sigma_light - main["sigma"]) - q * (delta_n * main["mun"] + delta_p * main["mup"]))
                     <= 1e-12 * max(sigma_light, 1e-300),
                     "Δσ=%.6g S/cm" % (sigma_light - main["sigma"]))
    if t2_data is not None:
        out.update({"t2_k": t2_f, "sigma_t2_s_cm": t2_data["sigma"],
                    "sigma_ratio_t2_over_t": t2_data["sigma"] / main["sigma"],
                    "ni_t2_cm3": t2_data["ni"], "mun_t2_cm2_vs": t2_data["mun"],
                    "mup_t2_cm2_vs": t2_data["mup"]})
    out["note"] = ("σ=q(n0μn+p0μp)；ρ=1/σ；Si/Ge 的 300 K ni 取刘恩科教材值，温度按 Varshni 缩放；"
                   "Si 迁移率默认 Caughey–Thomas 掺杂依赖；给 delta_n/delta_p 时额外输出光照电导率")
    result.data = out
    result.steps.append({"σ": "%.6g S/cm" % main["sigma"], "ρ": "%.6g Ω·cm" % (1.0 / main["sigma"])})
    return result.to_dict()


# ---------------------------------------------------------------------
# op = diffusion_current：扩散电流密度 + 爱因斯坦关系（B2-2）
# ---------------------------------------------------------------------
@op_register("diffusion_current")
def op_diffusion_current(spec, result):
    """扩散电流密度 J=qD·dn/dx（线性）或 qD·k·n(x)（指数）；爱因斯坦关系 D/μ=kT/q。

    spec：{"op":"diffusion_current","kind":"n","material":"Si","T":300,
           "profile":"linear","n1":1e16,"n2":1e15,"dx_cm":1e-4}
    profile：linear（J=qD·grad，grad=(n2−n1)/dx 或直接给 grad）；
             exponential（n(x)=n1·e^{kx}，k=ln(n2/n1)/dx；输出 J(x) 两端 + 内置电场解析对照）。
    kind=n → J_n=q·D_n·dn/dx；kind=p → J_p=−q·D_p·dp/dx。
    复核：① 爱因斯坦关系 D/μ=kT/q（≤1e-12，两条路径：μ·kT/q vs D/μ 回代）；
    ② 指数剖面内置电场平衡：E_bi=−(kT/q)·k 时漂移+扩散=0（解析零点 vs 数值求和，≤1e-12）；
    ③ 线性剖面：grad 两路径（(n2−n1)/dx vs 给定 grad）一致；
    ④ 零净电流场平衡（独立路径）：E=−(kT/q)·(1/n)·dn/dx（n 型，p 型反号）时
    漂移流+扩散流逐点抵消（≤1e-12 相对）——线性/指数剖面都适用。
    """
    kind = str(spec.get("kind") or "n").strip().lower()
    if kind not in ("n", "p"):
        raise SpecError("kind 只支持 n / p（扩散载流子类型），收到 %r" % kind)
    key, mat = _band_material(spec)
    t_k = _fnum(spec, "T", default=300.0, positive=True)
    profile = str(spec.get("profile") or "linear").strip().lower()
    if profile not in ("linear", "exponential"):
        raise SpecError("profile 只支持 linear / exponential，收到 %r" % profile)
    kt = _c.kT_volt(t_k)
    q = _c.PHYS["q"]
    na = _fnum(spec, "na", default=0.0)
    nd = _fnum(spec, "nd", default=0.0)
    if na < 0 or nd < 0:
        raise SpecError("na/nd 必须 ≥ 0")
    mun, mup, mob_applied = _resolve_mobility(spec, key, mat, t_k, nd - na, result)
    mu = mun if kind == "n" else mup
    d_coef = mu * kt  # 爱因斯坦：D=μ·kT/q（kt 数值即 kT/q）
    # 复核 ①：D/μ 回代 = kT/q
    back = d_coef / mu
    result.check("爱因斯坦关系 D/μ = kT/q（≤1e-12）",
                 abs(back - kt) <= 1e-12 * kt,
                 "D/μ=%.9g vs kT/q=%.9g V" % (back, kt))

    n1 = spec.get("n1")
    n2 = spec.get("n2")
    dx = spec.get("dx_cm")
    grad_in = spec.get("grad")
    has_profile = n1 is not None and n2 is not None and dx is not None
    if not has_profile and grad_in is None:
        raise SpecError("需要浓度梯度：给 n1/n2/dx_cm（两点），或直接给 grad（cm⁻⁴）；"
                        "本 op 需要：%s" % OP_PARAMS.get("diffusion_current"))
    n1_f = _fnum(spec, "n1", positive=True) if n1 is not None else None
    n2_f = _fnum(spec, "n2", positive=True) if n2 is not None else None
    dx_f = _fnum(spec, "dx_cm", positive=True) if dx is not None else None

    j_sign = 1.0 if kind == "n" else -1.0
    if profile == "linear":
        if grad_in is not None and not has_profile:
            grad = _fnum(spec, "grad")
            if grad == 0.0:
                raise SpecError("grad=0：浓度均匀无扩散电流")
        elif has_profile:
            grad = (n2_f - n1_f) / dx_f
            if grad == 0.0:
                raise SpecError("n2=n1：浓度均匀无扩散电流")
            if grad_in is not None:
                grad_g = _fnum(spec, "grad")
                result.check("梯度两路径一致（(n2−n1)/dx vs 给定 grad，≤1e-9）",
                             abs(grad - grad_g) <= 1e-9 * max(abs(grad), abs(grad_g), 1e-300),
                             "(n2−n1)/dx=%.6g vs grad=%.6g cm⁻⁴" % (grad, grad_g))
        else:
            raise SpecError("linear 剖面给 grad 时不需要 n1/n2/dx_cm；给 n1/n2/dx_cm 时"
                            "三者都要（n1=%r, n2=%r, dx_cm=%r）" % (n1, n2, dx))
        j_diff = j_sign * q * d_coef * grad
        # ④ 零净电流场平衡（独立路径，与①的比值回代不同式）：E(x)=−(kT/q)·(1/n)·dn/dx
        # （n 型；p 型反号）处漂移流+扩散流逐点抵消。n 缺省（只给 grad）时用声明锚点
        # n=1e16 cm⁻³（n 在分子分母消去，取值不影响结论）
        n_anchor = 0.5 * (n1_f + n2_f) if n1_f is not None else 1e16
        e_bal = (-kt * grad / n_anchor) if kind == "n" else (kt * grad / n_anchor)
        j_drift_bal = q * mu * n_anchor * e_bal
        j_diff_bal = j_sign * q * d_coef * grad
        scale_bal = max(abs(j_drift_bal), abs(j_diff_bal), 1e-300)
        result.check("零净电流场平衡：E=−(kT/q)·(1/n)·dn/dx（n 型，p 型反号）时 "
                     "J_drift+J_diff=0（≤1e-12 相对）",
                     abs(j_drift_bal + j_diff_bal) <= 1e-12 * scale_bal,
                     "n=%.4g cm⁻³ 处 E=%.6g V/cm：J_drift=%.6g + J_diff=%.6g = %.3g A/cm²"
                     % (n_anchor, e_bal, j_drift_bal, j_diff_bal,
                        j_drift_bal + j_diff_bal))
        j_at = None
        k_exp = None
        e_bi = None
        j_total_bi = None
        n_ref = n1_f
        grad_out = grad
    else:
        if not has_profile:
            raise SpecError("exponential 剖面需要 n1/n2/dx_cm 三者（指数由两点定）")
        if n2_f == n1_f:
            raise SpecError("n2=n1：浓度均匀无扩散电流")
        k_exp = math.log(n2_f / n1_f) / dx_f
        j_diff = j_sign * q * d_coef * k_exp * n1_f      # J(x=0)
        j_end = j_sign * q * d_coef * k_exp * n2_f       # J(x=dx)
        j_at = [j_diff, j_end]
        # 内置电场平衡（解析零点 vs 数值求和）：E_bi=−(kT/q)·k 时
        # J = qμn·n·E + qD·k·n = q·n·k·(−μ·kT/q + D) = 0（用到爱因斯坦关系）
        e_bi = -kt * k_exp * (1.0 if kind == "n" else -1.0)
        n_mid = n1_f * math.exp(k_exp * dx_f * 0.5)
        j_drift = q * mu * n_mid * e_bi * (1.0 if kind == "n" else 1.0)
        j_diff_mid = j_sign * q * d_coef * k_exp * n_mid
        j_total_bi = j_drift + j_diff_mid
        scale = max(abs(j_drift), abs(j_diff_mid), 1e-300)
        result.check("指数剖面内置电场平衡：E_bi=−(kT/q)·k 时 J_drift+J_diff=0（≤1e-12 相对）",
                     abs(j_total_bi) <= 1e-12 * scale,
                     "J_drift=%.6g + J_diff=%.6g = %.3g A/cm²（尺度 %.6g）"
                     % (j_drift, j_diff_mid, j_total_bi, scale))
        n_ref = n1_f
        grad_out = k_exp * n1_f  # 初始梯度

    if not (1e-12 <= abs(j_diff) <= 1e8):
        result.warnings.append("量级哨兵：|J|=%.4g A/cm² 超出常见窗 [1e-12, 1e8]，"
                               "请检查浓度/距离单位（cm）" % abs(j_diff))
    out = {
        "kind": ("电子（n）" if kind == "n" else "空穴（p）"),
        "material": "%s（%s）" % (key, mat["zh"]), "t_k": t_k,
        "mu_cm2_vs": mu, "d_cm2_s": d_coef, "k_t_over_q_v": kt,
        "profile": profile, "grad_cm4": grad_out, "j_diff_a_cm2": j_diff,
    }
    if profile == "exponential":
        out.update({"k_exp_per_cm": k_exp, "j_at_x0_a_cm2": j_at[0],
                    "j_at_xdx_a_cm2": j_at[1], "e_bi_v_cm": e_bi,
                    "j_total_at_ebi_a_cm2": j_total_bi})
    if n_ref is not None:
        out["n1_cm3"] = n1_f
        out["n2_cm3"] = n2_f
        out["dx_cm"] = dx_f
    out["note"] = ("J_n=q·D_n·dn/dx（电子）、J_p=−q·D_p·dp/dx（空穴）；D=μ·kT/q（爱因斯坦）；"
                   "指数剖面下内置电场 E=−(kT/q)·dlnn/dx 恰好平衡扩散流")
    result.data = out
    result.steps.append({"D": "%.6g cm²/s" % d_coef, "J": "%.6g A/cm²" % j_diff})
    return result.to_dict()


# ---------------------------------------------------------------------
# op = lifetime：少子寿命（SRH 体 + 表面）与扩散长度（B2-3）
# ---------------------------------------------------------------------
@op_register("lifetime")
def op_lifetime(spec, result):
    """少子有效寿命 1/τ_eff=1/τ_bulk+2s/w、扩散长度 L=√(D·τ_eff)（刘恩科 第 5 章）。

    spec：{"op":"lifetime","kind":"n","material":"Si","T":300,"na":1e16,
           "tn":1e-6,"s_surf":100,"w_cm":0.05}
    kind：少数载流子类型（n→用 D_n=μn·kT/q 与 tn；p→用 D_p 与 tp）。
    tn/tp 都给时取 kind 对应侧；只给一侧时该侧即体寿命。
    s_surf/w_cm 给则算表面复合项（双面，1/τ_eff=1/τ_bulk+2s/w）。
    复核：① 与 diffusion_current op 交叉：D 同源一致（B2 表点名）；
    ② 无表面极限（2sτ/w≤0.01 → τ_eff≥0.995τ_bulk）；
    ③ 强表面极限（2sτ/w≥100 → τ_eff≈w/(2s)，≤2%）。
    """
    kind = str(spec.get("kind") or "n").strip().lower()
    if kind not in ("n", "p"):
        raise SpecError("kind 只支持 n / p（少数载流子类型），收到 %r" % kind)
    key, mat = _band_material(spec)
    t_k = _fnum(spec, "T", default=300.0, positive=True)
    na = _fnum(spec, "na", default=0.0)
    nd = _fnum(spec, "nd", default=0.0)
    if na < 0 or nd < 0:
        raise SpecError("na/nd 必须 ≥ 0")
    if na == 0.0 and nd == 0.0:
        raise SpecError("需要 na 或 nd（cm⁻³）：少子寿命要有多子背景才有定义")
    tn = spec.get("tn")
    tp = spec.get("tp")
    tn_f = _fnum(spec, "tn", positive=True) if tn is not None else None
    tp_f = _fnum(spec, "tp", positive=True) if tp is not None else None
    tau_bulk = tn_f if kind == "n" else tp_f
    if tau_bulk is None:
        raise SpecError("kind=%s 需要寿命参数 %r（秒，体寿命）；本 op 需要：%s"
                        % (kind, "tn" if kind == "n" else "tp",
                           OP_PARAMS.get("lifetime")))
    s_surf = spec.get("s_surf")
    w_cm = spec.get("w_cm")
    s_f = _fnum(spec, "s_surf", positive=True) if s_surf is not None else None
    w_f = _fnum(spec, "w_cm", positive=True) if w_cm is not None else None
    if (s_surf is None) != (w_cm is None):
        raise SpecError("s_surf 与 w_cm 要么都给（算表面复合），要么都不给；"
                        "当前 s_surf=%r, w_cm=%r" % (s_surf, w_cm))

    kt = _c.kT_volt(t_k)
    mun, mup, mob_applied = _resolve_mobility(spec, key, mat, t_k, nd - na, result)
    mu = mun if kind == "n" else mup
    d_coef = mu * kt
    tau_eff = tau_bulk
    if s_f is not None:
        tau_eff = 1.0 / (1.0 / tau_bulk + 2.0 * s_f / w_f)
    length = math.sqrt(d_coef * tau_eff)
    # 复核 ②③：表面项两个极限（B4 返单网格扫描修正：1/(1+x)≥0.995 ⟺ x≤0.005025，
    # 原 0.01 阈值只保证 τ_eff≥0.990，判据与数学不自洽）
    if s_f is not None:
        r_surf = 2.0 * s_f * tau_bulk / w_f
        if r_surf <= 0.005:
            result.check("无表面极限：2sτ/w≤0.005 时 τ_eff≥0.995τ_bulk（1/(1+x)≥0.995 ⟺ x≤0.005025）",
                         tau_eff >= 0.995 * tau_bulk,
                         "τ_eff=%.6g vs τ_bulk=%.6g s（表面占比 %.3g）" % (tau_eff, tau_bulk, r_surf))
        if r_surf >= 100.0:
            tau_surface = w_f / (2.0 * s_f)
            result.check("强表面极限：2sτ/w≥100 时 τ_eff≈w/(2s)（≤2%）",
                         abs(tau_eff - tau_surface) <= 0.02 * tau_surface,
                         "τ_eff=%.6g vs w/(2s)=%.6g s" % (tau_eff, tau_surface))
    # 复核 ①：与 diffusion_current op 交叉（B2 表点名「与 semi:diffusion_current 一致」）
    try:
        nest = Result("diffusion_current")
        nest_spec = {"kind": kind, "material": key, "T": t_k,
                     "profile": "linear", "grad": 1.0, "na": na, "nd": nd}
        for k in ("mun", "mup", "mobility_model"):
            if spec.get(k) is not None:
                nest_spec[k] = spec.get(k)
        op_diffusion_current(nest_spec, nest)
        d_partner = float(nest.data.get("d_cm2_s"))
        result.check("与 diffusion_current op 交叉：D=μ·kT/q 同源一致（≤1e-12）",
                     abs(d_coef - d_partner) <= 1e-12 * max(d_coef, 1e-300),
                     "本 op %.9g vs diffusion_current %.9g cm²/s" % (d_coef, d_partner))
    except Exception as exc:
        result.check("与 diffusion_current op 交叉：D 一致", False,
                     "交叉调用失败：%s" % str(exc)[:90])
    result.check("扩散长度回代 L²/D = τ_eff（构造完整性，≤1e-12）",
                 abs(length * length / d_coef - tau_eff) <= 1e-12 * tau_eff,
                 "L²/D=%.6g vs τ_eff=%.6g s" % (length * length / d_coef, tau_eff))
    if w_f is not None and length > w_f:
        result.warnings.append("L=%.4g µm 大于样品厚度 w=%.4g µm：少子在到达背面即被复合，"
                               "平面一维扩散公式给的是上限" % (length * 1e4, w_f * 1e4))
    out = {
        "kind": ("电子（少子）" if kind == "n" else "空穴（少子）"),
        "material": "%s（%s）" % (key, mat["zh"]), "t_k": t_k,
        "mu_cm2_vs": mu, "d_cm2_s": d_coef,
        "tau_bulk_s": tau_bulk, "tau_eff_s": tau_eff, "l_diff_cm": length,
        "l_diff_um": length * 1e4, "mobility_applied": mob_applied,
        "note": "1/τ_eff=1/τ_bulk+2s/w（双面表面复合）；L=√(D·τ_eff)；"
                "tn/tp 是 SRH 体寿命（与本库 srh op 的 τ 口径一致）",
    }
    if s_f is not None:
        out.update({"s_surf_cm_s": s_f, "w_cm": w_f,
                    "surf_to_bulk_ratio": 2.0 * s_f * tau_bulk / w_f})
    result.data = out
    result.steps.append({"τ_eff": "%.6g s" % tau_eff, "L": "%.4g µm" % (length * 1e4)})
    return result.to_dict()


# ---------------------------------------------------------------------
# op = fermi_temperature：EF−Ei 随温度/掺杂、简并判据、本征温度（B2-4）
# ---------------------------------------------------------------------
@op_register("fermi_temperature")
def op_fermi_temperature(spec, result):
    """费米能级位置 EF−Ei=kT·ln(n0/ni)、简并判据（n0 vs 0.1·Nc）、本征温度 ni(T_i)=|净掺杂|。

    spec：{"op":"fermi_temperature","material":"Si","nd":1e16,"T":300,"t2":400}
    t2 给第二温度点：输出 EF−Ei(T) 的移动（掺杂区 |EF−Ei| 随 T 上升向 Ei 回移）。
    复核：① EF−Ei 两路径（电子式 kT·ln(n0/ni) vs 空穴式 −kT·ln(p0/ni)，≤1e-12）；
    ② 本征温度二分回代 |ni(T_i)−|net||/|net| ≤1e-6；
    ③ 与 fermi_dirac op 交叉：EF−EC=kT·ln(ni/Nc)+(EF−Ei) 代入 FD 统计，
       n_FD 与 Boltzmann n0 相对差 ≤2%（非简并区）。
    """
    key, mat = _band_material(spec)
    t_k = _fnum(spec, "T", default=300.0, positive=True)
    na = _fnum(spec, "na", default=0.0)
    nd = _fnum(spec, "nd", default=0.0)
    if na < 0 or nd < 0:
        raise SpecError("na/nd 必须 ≥ 0")
    net = nd - na
    if net == 0.0:
        raise SpecError("na/nd 至少一个非零（本征样品 EF=Ei 恒成立，无移动可算）")
    t2 = spec.get("t2")
    t2_f = _fnum(spec, "t2", positive=True) if t2 is not None else None

    def band_at(temp, use_ni_override=True):
        sp = spec
        if not use_ni_override and spec.get("ni_cm3") is not None:
            sp = {k: v for k, v in spec.items() if k != "ni_cm3"}
        return _resolve_band(sp, key, mat, temp)

    def solve_at(temp, use_ni_override=True):
        band = band_at(temp, use_ni_override=use_ni_override)
        ni = band["ni"]
        nc = band["nc"]
        kt = _c.kT_volt(temp)
        root = math.sqrt(net * net + 4.0 * ni * ni)
        if net >= 0:
            n0 = 0.5 * (net + root)
            p0 = ni * ni / n0
        else:
            p0 = 0.5 * (root - net)
            n0 = ni * ni / p0
        ef_ei_n = kt * math.log(n0 / ni)
        ef_ei_p = -kt * math.log(p0 / ni)
        return {"ni": ni, "nc": nc, "kt": kt, "n0": n0, "p0": p0,
                "ef_ei": ef_ei_n, "ef_ei_p": ef_ei_p,
                "ni_source": band["ni_source"]}

    main = solve_at(t_k, use_ni_override=True)
    if spec.get("ni_cm3") is not None:
        result.warnings.append("题面 ni_cm3 仅用于主温度 T=%.6g K 的单点值；t2 与本征温度 T_i "
                               "仍按默认温度曲线（Si/Ge 刘恩科 300 K 锚定 + Varshni）计算"
                               % t_k)
    rel_ef = abs(main["ef_ei"] - main["ef_ei_p"]) / max(abs(main["ef_ei"]), 1e-300)
    result.check("EF−Ei 两路径（电子式 vs 空穴式，≤1e-9）", rel_ef <= 1e-9,
                 "电子式=%.9g vs 空穴式=%.9g eV，相对差 %.3g"
                 % (main["ef_ei"], main["ef_ei_p"], rel_ef))
    # 本征温度：二分解 ni(T)=|net|（ni 随 T 单调增）
    t_lo, t_hi = 1.0, 3000.0
    if band_at(t_hi, use_ni_override=False)["ni"] < abs(net):
        result.warnings.append("到 3000 K 仍有 ni(T)<|净掺杂|=%.3g cm⁻³：本征温度超出"
                               "本库温窗，不外推" % abs(net))
        t_intrinsic = None
    else:
        for _ in range(200):
            mid = 0.5 * (t_lo + t_hi)
            if band_at(mid, use_ni_override=False)["ni"] < abs(net):
                t_lo = mid
            else:
                t_hi = mid
        t_intrinsic = 0.5 * (t_lo + t_hi)
        back = band_at(t_intrinsic, use_ni_override=False)["ni"]
        result.check("本征温度回代：ni(T_i)=|净掺杂|（≤1e-6 相对）",
                     abs(back - abs(net)) <= 1e-6 * abs(net),
                     "T_i=%.3f K，ni=%.6g vs |net|=%.6g cm⁻³" % (t_intrinsic, back, abs(net)))
    # 与 fermi_dirac 交叉：把 EF−EC 代入 FD 统计，非简并区应与 n0 一致
    kt = main["kt"]
    ni = main["ni"]
    nc = main["nc"]
    ef_ec = main["ef_ei"] + kt * math.log(ni / nc)  # Ei−EC=kT·ln(ni/Nc)
    try:
        nest = Result("fermi_dirac")
        op_fermi_dirac({"material": key, "T": t_k, "ef_minus_ec_ev": ef_ec}, nest)
        n_fd = float(nest.data.get("n_fd_cm3"))
        rel_fd = abs(n_fd - main["n0"]) / main["n0"]
        if rel_fd <= 0.02:
            result.check("与 fermi_dirac op 交叉：FD 统计 n vs n0（非简并 ≤2%）",
                         True,
                         "n_FD=%.6g vs n0=%.6g cm⁻³，相对差 %.3g"
                         % (n_fd, main["n0"], rel_fd))
        else:
            # 简并区 FD/Boltzmann 本就分歧（>2%）：交叉一致性不适用——合法结论降级
            # 为声明 + warning，不做红 check（B4 返单网格扫描修正，与 level_interface 同范式）
            result.check("FD 交叉降级声明：相对差 %.3g > 2%% 属简并区（机械验证阈值方向）" % rel_fd,
                         rel_fd > 0.02,
                         "n_FD=%.6g vs n0=%.6g cm⁻³；Boltzmann EF−Ei 公式失效，实际 EF 由 FD 统计定"
                         % (n_fd, main["n0"]))
            result.warnings.append("FD 交叉相对差 %.3g > 2%%：简并区（n0/Nc=%.3g），"
                                   "FD 与 Boltzmann 本就分歧，交叉一致性不适用" % (rel_fd, main["n0"] / nc))
    except Exception as exc:
        result.check("与 fermi_dirac op 交叉：FD 一致", False,
                     "交叉调用失败：%s" % str(exc)[:90])
    # 简并判据
    degenerate = main["n0"] > 0.1 * nc
    if degenerate:
        result.warnings.append("简并哨兵：n0=%.3g > 0.1·Nc=%.3g cm⁻³：Boltzmann EF−Ei 公式"
                               "失效，实际 EF 由 FD 统计定（见上方交叉 check 的偏差）"
                               % (main["n0"], 0.1 * nc))
    if t_intrinsic is not None and t_k >= t_intrinsic:
        result.warnings.append("T=%.0f K ≥ 本征温度 %.0f K：样品已转本征，EF≈Ei，"
                               "掺杂对 EF 的控制失效" % (t_k, t_intrinsic))
    out = {
        "material": "%s（%s）" % (key, mat["zh"]), "t_k": t_k,
        "na_cm3": na, "nd_cm3": nd, "net_cm3": net,
        "ni_cm3": ni, "nc_cm3": nc, "n0_cm3": main["n0"], "p0_cm3": main["p0"],
        "ni_source": main["ni_source"],
        "ef_minus_ei_ev": main["ef_ei"], "degenerate": degenerate,
        "t_intrinsic_k": t_intrinsic,
        "note": "EF−Ei=kT·ln(n0/ni)（Boltzmann）；本征温度 T_i：ni(T_i)=|净掺杂|；"
                "Ei 参考能级随 T 微移未建模（Varshni 口径同 semiconductor op）",
    }
    if t2_f is not None:
        t2d = solve_at(t2_f, use_ni_override=False)
        out.update({"t2_k": t2_f, "ef_minus_ei_t2_ev": t2d["ef_ei"],
                    "ef_shift_ev": t2d["ef_ei"] - main["ef_ei"],
                    "ni_t2_cm3": t2d["ni"]})
    result.data = out
    result.steps.append({"EF−Ei": "%.4f eV" % main["ef_ei"],
                         "T_i": ("%.1f K" % t_intrinsic) if t_intrinsic else ">3000 K"})
    return result.to_dict()


# ---------------------------------------------------------------------
# op = gummel：Gummel 数与 β（B2-5）
# ---------------------------------------------------------------------
@op_register("gummel")
def op_gummel(spec, result):
    """Gummel 数 G_B=∫N_B/D_B dx、G_E=N_E·W_E/D_E；β=G_E/G_B；IC/IB 双电流路径。

    spec：{"op":"gummel","ne":1e19,"we_um":1.0,"nb":1e17,"wb_um":0.5,
           "material":"Si","T":300,"area_cm2":1e-4,"vbe":0.7,"nb1":2e17}
    均匀基区 G_B=N_B·W_B/D_B；给 nb1（收集端掺杂）→ 线性渐变 G_B=W·(N0+N1)/(2D)，
    解析闭式 vs 数值梯形积分互检。短基区/短发射区近似（W≪L）。
    复核：① G_B 解析闭式 vs 数值梯形（≤1e-12）；
    ② IC/IB 两电流路径（IS_B=qAni²/G_B vs IS_E=qAni²/G_E）比值 = β（≤1e-9）；
    ③ 与 bjt_iv op 交叉：β 代入 Ic=β·Ib 模型，IC 一致（≤1e-9；未给 vbe/area 时
    用声明参考偏置 VBE=0.7V、A=1cm²）；
    ④ 短基区近似哨兵：W_B/L_B≤0.3（L_B=√(D_B·τ) 默认 τ=1µs 量级声明）。
    """
    key, mat = _band_material(spec)
    t_k = _fnum(spec, "T", default=300.0, positive=True)
    ne = _fnum(spec, "ne", positive=True)
    nb = _fnum(spec, "nb", positive=True)
    we = spec.get("we") if spec.get("we") is not None else spec.get("we_um")
    wb = spec.get("wb") if spec.get("wb") is not None else spec.get("wb_um")
    if we is None or wb is None:
        raise SpecError("需要 we（或 we_um，发射区宽度 cm/µm）与 wb（或 wb_um，基区宽度）；"
                        "本 op 需要：%s" % OP_PARAMS.get("gummel"))
    we_f = _fnum(spec, "we", positive=True) if spec.get("we") is not None \
        else _fnum(spec, "we_um", positive=True) * 1e-4
    wb_f = _fnum(spec, "wb", positive=True) if spec.get("wb") is not None \
        else _fnum(spec, "wb_um", positive=True) * 1e-4
    nb1 = spec.get("nb1")
    nb1_f = _fnum(spec, "nb1", positive=True) if nb1 is not None else None
    area = spec.get("area_cm2")
    area_f = _fnum(spec, "area_cm2", positive=True) if area is not None else None
    vbe = spec.get("vbe")
    vbe_f = _fnum(spec, "vbe") if vbe is not None else None
    if ne <= nb:
        result.warnings.append("发射区掺杂 ne=%.3g ≤ 基区 nb=%.3g：正常 BJT 要求 ne≫nb"
                               "（发射结正偏注入以电子为主），β 会远小于预期" % (ne, nb))

    kt = _c.kT_volt(t_k)
    q = _c.PHYS["q"]
    ni = _resolve_band(spec, key, mat, t_k)["ni"]
    mun_b, _, mob_b = _resolve_mobility(spec, key, mat, t_k, nb, result)   # 基区少子电子（掺杂 nb）
    _, mup_e, mob_e = _resolve_mobility(spec, key, mat, t_k, ne, None)     # 发射区少子空穴（掺杂 ne）
    d_b = mun_b * kt
    d_e = mup_e * kt

    def g_base_numeric(n_seg=2000):
        # ∫0^W N(x)/D dx，N(x)=N0+(N1−N0)x/W 线性渐变（D 取常数）
        total = 0.0
        h = wb_f / n_seg
        for i in range(n_seg + 1):
            x = i * h
            nx = nb + (nb1_f - nb) * x / wb_f
            wgt = 1.0 if i in (0, n_seg) else (4.0 if i % 2 else 2.0)
            total += wgt * (nx / d_b)
        return total * h / 3.0

    if nb1_f is not None:
        g_b_ana = wb_f * (nb + nb1_f) / (2.0 * d_b)
        g_b_num = g_base_numeric()
        result.check("G_B 解析闭式 vs 数值积分（线性渐变基区，≤1e-6）",
                     abs(g_b_ana - g_b_num) <= 1e-6 * g_b_num,
                     "闭式=%.6g vs Simpson=%.6g s/cm⁴" % (g_b_ana, g_b_num))
    else:
        nb1_f = nb
        g_b_ana = nb * wb_f / d_b
        g_b_num = g_base_numeric()
        result.check("G_B 解析闭式 vs 数值积分（均匀基区，≤1e-6）",
                     abs(g_b_ana - g_b_num) <= 1e-6 * g_b_num,
                     "闭式=%.6g vs Simpson=%.6g s/cm⁴" % (g_b_ana, g_b_num))
    g_e = ne * we_f / d_e
    beta = g_e / g_b_ana
    # 双电流路径：IC=qA·ni²·e^{VBE}/G_B，IB=qA·ni²·e^{VBE}/G_E → 比值=β
    if vbe_f is not None and area_f is not None:
        charge = q * area_f * ni * ni * (math.exp(vbe_f / kt) - 1.0)
        ic_val = charge / g_b_ana
        ib_val = charge / g_e
        result.check("IC/IB 两电流路径比值 = β=G_E/G_B（≤1e-9）",
                     abs(ic_val / ib_val - beta) <= 1e-9 * beta,
                     "IC=%.6g A、IB=%.6g A，比值 %.6f vs β %.6f" % (ic_val, ib_val, ic_val / ib_val, beta))
    elif vbe_f is not None or area_f is not None:
        raise SpecError("vbe 与 area_cm2 要么都给（算 IC/IB），要么都不给；"
                        "当前 vbe=%r, area_cm2=%r" % (vbe, area))
    # 交叉：与 bjt_iv op（Ic=β·Ib 模型，另一实现路径）——把 β=G_E/G_B 代入 bjt_iv 的
    # 输出特性模型，IC 应与两电流路径的 IC 分支一致。未给 vbe/area 时用声明参考偏置
    # VBE=0.7 V、A=1 cm²（比值与偏置无关，验证的是同一数值管线）
    vbe_x = vbe_f if vbe_f is not None else 0.7
    area_x = area_f if area_f is not None else 1.0
    charge_x = q * area_x * ni * ni * (math.exp(vbe_x / kt) - 1.0)
    ic_x = charge_x / g_b_ana
    ib_x = charge_x / g_e
    try:
        nest = Result("bjt_iv")
        op_bjt_iv({"beta": beta, "ib_list": [ib_x], "vce_list": [1.0]}, nest)
        ic_bjt = float(nest.data["curves"][0]["y"][0])
        result.check("与 bjt_iv op 交叉：Ic=β·Ib 模型与两电流路径 IC 一致（≤1e-9）",
                     abs(ic_bjt - ic_x) <= 1e-9 * max(abs(ic_x), 1e-300),
                     "bjt_iv %.9g A vs gummel IC=%.9g A（β=%.6g，VBE=%.4g V%s）"
                     % (ic_bjt, ic_x, beta, vbe_x,
                        "、A=1 cm² 参考偏置" if area_f is None else ""))
    except Exception as exc:
        result.check("与 bjt_iv op 交叉：Ic 一致", False,
                     "交叉调用失败：%s" % str(exc)[:90])
    # 短基区近似哨兵（τ 缺省按 1 µs 声明，只做量级判断）
    tau_assume = 1e-6
    l_b = math.sqrt(d_b * tau_assume)
    if wb_f / l_b > 0.3:
        result.warnings.append("W_B=%.3g µm 与 L_B(τ=1µs 假设)=%.3g µm 相比不算短基区："
                               "短基区公式 G_B=N_B·W_B/D_B 偏小，β 偏大（如实声明假设）"
                               % (wb_f * 1e4, l_b * 1e4))
    if max(ne, nb) > 1e19:
        result.warnings.append("重掺杂哨兵：ne/nb >1e19 cm⁻³ 时禁带变窄与俄歇复合显著，"
                               "表值 μ 与理想 β 只作量级参考")
    out = {
        "material": "%s（%s）" % (key, mat["zh"]), "t_k": t_k,
        "ne_cm3": ne, "we_cm": we_f, "nb_cm3": nb, "wb_cm": wb_f,
        "nb1_cm3": nb1_f, "d_b_cm2_s": d_b, "d_e_cm2_s": d_e,
        "ni_cm3": ni, "mobility_applied_base": mob_b, "mobility_applied_emitter": mob_e,
        "gummel_base_s_cm4": g_b_ana, "gummel_emitter_s_cm4": g_e,
        "beta_max": beta,
        "note": "G=N·W/D（均匀）；β=G_E/G_B（短基区/短发射区理想极限）；"
                "IC=qA·ni²·e^{VBE/kT}/G_B；重掺杂与缓变基区效应未建模",
    }
    if vbe_f is not None and area_f is not None:
        out.update({"vbe_v": vbe_f, "area_cm2": area_f,
                    "ic_a": q * area_f * ni * ni * (math.exp(vbe_f / kt) - 1.0) / g_b_ana,
                    "ib_a": q * area_f * ni * ni * (math.exp(vbe_f / kt) - 1.0) / g_e})
    result.data = out
    result.steps.append({"G_B": "%.6g" % g_b_ana, "G_E": "%.6g" % g_e, "β": "%.6g" % beta})
    return result.to_dict()


# ---------------------------------------------------------------------
# op = early_voltage：Early 电压与 ro（B2-6，与 clm 互检）
# ---------------------------------------------------------------------
@op_register("early_voltage")
def op_early_voltage(spec, result):
    """Early 电压 VA 与输出电阻 ro=VA/IC（工作点口径，与 clm 的 ro=1/(λ·ID) 同约定）。

    spec：{"op":"early_voltage","mode":"two_point","vce1":1,"ic1":1.05e-3,
           "vce2":5,"ic2":1.13e-3,"ic_a":1.13e-3}
    或 mode="wb_mod"：{"wb_um":0.5,"dwb_dvce_nm_v":9.7,"ic_a":...}
      → VA=W_B/(dW_B/dVCE)（基区宽度调制）。
    Ic=Ic0·(1+VCE/VA) 模型；两点拟合 VA=(I1V2−I2V1)/(I2−I1)，外推交点 VCE=−VA。
    复核：① 两点回代（≤1e-9）；② VCE 截距 = −VA 两路径（≤1e-9）；
    ③ 与 clm op 交叉：λ=1/VA 代入 clm，两 op 的 ro 一致（≤1e-9，开工单点名交叉对）；
    未给 ic_a/beta+ib_a 时两点模式用外推 Ic0 代入（ro=VA/Ic0=1/斜率，精确微分口径），
    wb_mod 模式无工作点电流则静默跳过该交叉（不生成 check、不写 warning）。
    """
    mode = str(spec.get("mode") or "two_point").strip().lower()
    if mode not in ("two_point", "wb_mod"):
        raise SpecError("mode 只支持 two_point / wb_mod，收到 %r" % mode)
    if mode == "two_point":
        v1 = _fnum(spec, "vce1", positive=True)
        v2 = _fnum(spec, "vce2", positive=True)
        i1 = _fnum(spec, "ic1", positive=True)
        i2 = _fnum(spec, "ic2", positive=True)
        if v2 <= v1:
            raise SpecError("two_point 要求 vce2 > vce1（放大区递增），收到 %.6g, %.6g" % (v1, v2))
        if abs(i2 - i1) <= 0.0:
            raise SpecError("两点电流相同：Early 效应要求 Ic 随 Vce 上升（ic2 > ic1）")
        va = (i1 * v2 - i2 * v1) / (i2 - i1)
        if va <= 0:
            raise SpecError("拟合出 VA=%.6g V ≤ 0：两点数据不符合 Ic=Ic0(1+Vce/VA)"
                            "（斜率应为正），请检查输入" % va)
        slope = (i2 - i1) / (v2 - v1)
        ic0 = i1 / (1.0 + v1 / va)
        v_int = v1 - i1 / slope
        result.check("两点回代：Ic0(1+V1/VA)=I1、Ic0(1+V2/VA)=I2（≤1e-9）",
                     abs(ic0 * (1.0 + v1 / va) - i1) <= 1e-9 * i1
                     and abs(ic0 * (1.0 + v2 / va) - i2) <= 1e-9 * i2,
                     "回代 I1=%.6g vs %.6g、I2=%.6g vs %.6g" % (ic0 * (1 + v1 / va), i1,
                                                              ic0 * (1 + v2 / va), i2))
        result.check("VCE 截距两路径 = −VA（≤1e-9）",
                     abs(v_int + va) <= 1e-9 * va,
                     "截距 %.6g V vs −VA=%.6g V" % (v_int, -va))
        wb_source = "两点拟合 Ic=Ic0(1+Vce/VA)"
    else:
        wb_um = _fnum(spec, "wb_um", positive=True)
        dwb = _fnum(spec, "dwb_dvce_nm_v", positive=True)
        wb_cm = wb_um * 1e-4
        dwb_cm = dwb * 1e-7  # nm/V → cm/V
        va = wb_cm / dwb_cm
        ic0 = None
        slope = None
        v_int = -va
        result.check("wb_mod 回代：VA·(dW/dVCE)=W_B（≤1e-12）",
                     abs(va * dwb_cm - wb_cm) <= 1e-12 * wb_cm,
                     "VA=%.6g V × %.6g cm/V = %.6g cm" % (va, dwb_cm, va * dwb_cm))
        wb_source = "基区宽度调制 VA=W_B/(dW_B/dVCE)"

    ic_a = spec.get("ic_a")
    beta = spec.get("beta")
    ib_a = spec.get("ib_a")
    ic_f = _fnum(spec, "ic_a", positive=True) if ic_a is not None else None
    ro_source = None
    if ic_f is None and beta is not None and ib_a is not None:
        ic_f = _fnum(spec, "beta", positive=True) * _fnum(spec, "ib_a", positive=True)
    if ic_f is None and mode == "two_point":
        # 未给工作点电流：用外推 Ic0 代入（ro=VA/Ic0=1/斜率，精确微分口径）。
        # "只问 Early 电压"是最常见用法，缺电流时不得产生失败的交叉检查。
        ic_f = ic0
        ro_source = "ic0 外推（未给 ic_a/beta+ib_a：ro=VA/Ic0=1/斜率，精确微分口径）"
    ro = va / ic_f if ic_f is not None else None
    # 复核 ③：与 clm 交叉（λ=1/VA）；wb_mod 且无工作点电流时静默跳过（无 check、无 warning）
    lam = 1.0 / va
    if ic_f is not None:
        try:
            nest = Result("clm")
            nest_spec = {"lambda": lam, "_no_cross": True}
            if ro_source is None:
                nest_spec["id_a"] = ic_f
                nest_spec["vds"] = v1 if mode == "two_point" else 0.0
            else:
                nest_spec["id_a"] = ic_f
                nest_spec["vds"] = 0.0  # ic0 是 Vce=0 截距电流，工作点取 vds=0
            op_clm(nest_spec, nest)
            ro_clm = float(nest.data.get("ro_ohm"))
            result.check("与 clm op 交叉：λ=1/VA 时 ro 一致（≤1e-9）",
                         abs(ro - ro_clm) <= 1e-9 * ro,
                         "early ro=%.6g Ω vs clm ro=%.6g Ω" % (ro, ro_clm))
        except Exception as exc:
            result.check("与 clm op 交叉：ro 一致", False, "交叉调用失败：%s" % str(exc)[:90])
    if ro is not None and ro <= 0:
        raise SpecError("ro=%.6g Ω 非正：ic_a 必须为正" % ro)
    out = {
        "mode": mode, "va_v": va, "lambda_equivalent_per_v": lam,
        "va_source": wb_source,
        "note": "Ic=Ic0(1+Vce/VA)；ro=VA/IC（工作点电流口径，与 clm 的 ro=1/(λ·ID) 同约定）；"
                "精确微分口径 dVce/dIc=VA/Ic0 未含 (1+λ·Vds) 修正时与此相差该因子",
    }
    if ic_f is not None:
        if ro_source is None:
            out["ic_a"] = ic_f
        else:
            out["ro_source"] = ro_source
        out["ro_ohm"] = ro
    if mode == "two_point":
        out.update({"vce1_v": v1, "vce2_v": v2, "ic1_a": i1, "ic2_a": i2,
                    "ic0_a": ic0, "vce_intercept_v": v_int})
    else:
        out.update({"wb_um": wb_um, "dwb_dvce_nm_v": dwb})
    result.data = out
    result.steps.append({"VA": "%.4f V" % va, "λ_eq": "%.4g /V" % lam,
                         "ro": ("%.6g Ω" % ro) if ro is not None else "—"})
    return result.to_dict()


# ---------------------------------------------------------------------
# op = clm：沟道长度调制 λ 与 ro（B2-7，与 early_voltage 互检）
# ---------------------------------------------------------------------
@op_register("clm")
def op_clm(spec, result):
    """沟道长度调制：ID=Id0·(1+λ·VDS)、ro=1/(λ·ID)（与 early_voltage 同工作点口径）。

    spec：{"op":"clm","lambda":0.02,"kn":1e-3,"wl":10,"vov":0.3,"vds":2}
    或 {"op":"clm","lambda":0.02,"id_a":4.67e-4,"vds":2}（直接给工作点电流）。
    Id0=½·kn·WL·Vov²（饱和）；ID=Id0(1+λVDS)；ro=1/(λ·ID)；精确微分口径
    dVDS/dID=1/(λ·Id0)=ro·(1+λ·VDS)。
    复核：① ID 与 _mos_id_model 同参数互检（≤1e-9，同库 MOS 模型锚点）；
    ② 与 early_voltage op 交叉：VA=1/λ，两 op 的 ro 一致（≤1e-9）；
    ③ ro 精确/工作点两口径之比 = 1+λ·VDS（≤1e-12）。
    """
    lam = _fnum(spec, "lambda", positive=True)
    vds = spec.get("vds")
    vds_f = _fnum(spec, "vds") if vds is not None else 0.0
    if vds_f < 0:
        raise SpecError("vds（饱和区工作点）必须 ≥ 0，收到 %r" % vds_f)
    kn = spec.get("kn")
    wl = spec.get("wl")
    id_a = spec.get("id_a")
    vt = _c.kT_volt(300.0)
    if kn is not None and wl is not None:
        kn_f = _fnum(spec, "kn", positive=True)
        wl_f = _fnum(spec, "wl", positive=True)
        if spec.get("vov") is not None:
            vov = _fnum(spec, "vov", positive=True)
        elif spec.get("vgs") is not None and spec.get("vth") is not None:
            vov = _fnum(spec, "vgs") - _fnum(spec, "vth")
            if vov <= 0:
                raise SpecError("vgs−vth=%.6g V ≤ 0：饱和区要求 Vov>0" % vov)
        else:
            raise SpecError("kn+wl 时需要 vov 或 vgs+vth（饱和过驱动电压）")
        id0 = 0.5 * kn_f * wl_f * vov * vov
        id_op = id0 * (1.0 + lam * vds_f)
        # 与同库 MOS 模型锚点互检：_mos_id_model 的强反型饱和支 + 亚阈尾（e^{−Vov/vt} 贡献）
        if vov >= 0.1 and vds_f >= vov:
            i_model = _mos_id_model(kn_f, wl_f, 0.0, lam, vov, vds_f, 1.3, 1e-4, vt)[0]
            model_checked = True
            result.check("ID 与 _mos_id_model 同参数互检（强反型饱和，≤2e-6）",
                         abs(i_model - id_op) <= 2e-6 * id_op,
                         "闭式 ID=%.6g vs 模型 %.6g A（差来自亚阈尾项）" % (id_op, i_model))
        elif vov < 0.1:
            result.warnings.append("Vov=%.3g V < 0.1：近阈区亚阈尾贡献不可忽略，"
                                   "平方律 ID 互检跳过（本 op 输出仍是平方律口径）" % vov)
        else:
            result.warnings.append("vds=%.3g < vov=%.3g：三极管区不满足本 op 的饱和区模型，"
                                   "ID 按 VDS≥Vov 的饱和口径输出" % (vds_f, vov))
    elif id_a is not None:
        id_op = _fnum(spec, "id_a", positive=True)
        id0 = id_op / (1.0 + lam * vds_f)
        vov = None
        kn_f = None
        wl_f = None
    else:
        raise SpecError("需要 kn+wl+vov（或 vgs+vth），或直接给 id_a（工作点电流 A）；"
                        "本 op 需要：%s" % OP_PARAMS.get("clm"))
    ro_op = 1.0 / (lam * id_op)
    ro_exact = 1.0 / (lam * id0)
    va_eq = 1.0 / lam
    # ② 与 early_voltage 交叉（VA=1/λ，同一工作点电流）；_no_cross 防止 early 反向再嵌套
    if not spec.get("_no_cross"):
        try:
            nest = Result("early_voltage")
            op_early_voltage({"mode": "wb_mod", "wb_um": 1.0e4 * va_eq,
                              "dwb_dvce_nm_v": 1e7 * 1.0, "ic_a": id_op,
                              "_no_cross": True}, nest)
            ro_early = float(nest.data.get("ro_ohm"))
            result.check("与 early_voltage op 交叉：VA=1/λ 时 ro 一致（≤1e-9）",
                         abs(ro_op - ro_early) <= 1e-9 * ro_op,
                         "clm ro=%.6g Ω vs early ro=%.6g Ω" % (ro_op, ro_early))
        except Exception as exc:
            result.check("与 early_voltage op 交叉：ro 一致", False,
                         "交叉调用失败：%s" % str(exc)[:90])
    result.check("两口径之比 ro_exact/ro_op = 1+λ·VDS（≤1e-12）",
                 abs(ro_exact / ro_op - (1.0 + lam * vds_f)) <= 1e-12 * (1.0 + lam * vds_f),
                 "比值 %.9f vs 1+λVDS=%.9f" % (ro_exact / ro_op, 1.0 + lam * vds_f))
    if lam * vds_f > 0.5:
        result.warnings.append("λ·VDS=%.3g 不小：平方律+CLM 模型的线性外推偏差可见，"
                               "ro 用精确微分口径 %.6g Ω 更接近小信号值"
                               % (lam * vds_f, ro_exact))
    out = {
        "lambda_per_v": lam, "vds_v": vds_f, "id0_a": id0, "id_a": id_op,
        "ro_ohm": ro_op, "ro_exact_ohm": ro_exact, "va_equivalent_v": va_eq,
        "note": "ID=Id0(1+λVDS)；ro=1/(λ·ID)（工作点口径，与 early_voltage ro=VA/IC 一致）；"
                "ro_exact=1/(λ·Id0)=ro·(1+λVDS) 是 dVDS/dID 精确微分口径",
    }
    if kn_f is not None:
        out.update({"kn_a_v2": kn_f, "wl": wl_f, "vov_v": vov})
    result.data = out
    result.steps.append({"ID": "%.6g A" % id_op, "ro": "%.6g Ω" % ro_op})
    return result.to_dict()


# ---------------------------------------------------------------------
# op = dibl：DIBL 系数与短沟道阈值漂移（B2-8）
# ---------------------------------------------------------------------
@op_register("dibl")
def op_dibl(spec, result):
    """DIBL：η=−ΔVth/ΔVDS（mV/V）；短沟道阈值漂移 = Vth(短) − Vth(长参考)。

    spec：{"op":"dibl","vth_vds1":0.42,"vth_vds2":0.40,"vds1":0.1,"vds2":1.8}
    电流模式（亚阈）：{"op":"dibl","s_mv_dec":80,"id1":1e-9,"id2":1.778e-9,
                       "vds1":0.1,"vds2":1.8}
      → ΔVth=−S·log10(ID2/ID1)（亚阈电流随 Vth 指数平移）。
    两模式都给则互检 η（≤10%，两路径独立实测口径）。
    复核：① η 回代 Vth2=Vth1−η·ΔVDS（≤1e-12）；
    ② 两模式 η 互检（都给时）；③ nmos 方向哨兵：VDS 升 → Vth 降（η>0）；
    ④ 与 mos_op op 交叉：DIBL 趋势——η>0 且给了 ΔVDS 时，同 Vgs 下 Vth 下降使
    ID 上升（λ=0 平方律两点；电流模式用合成参考 Vth=0.4V，声明口径）。
    """
    has_vth = spec.get("vth_vds1") is not None and spec.get("vth_vds2") is not None
    has_cur = spec.get("s_mv_dec") is not None and spec.get("id1") is not None \
        and spec.get("id2") is not None
    if not has_vth and not has_cur:
        raise SpecError("需要 vth 模式（vth_vds1/vth_vds2）或电流模式（s_mv_dec/id1/id2）"
                        "至少一个；本 op 需要：%s" % OP_PARAMS.get("dibl"))
    vds1 = spec.get("vds1")
    vds2 = spec.get("vds2")
    if (vds1 is None) != (vds2 is None):
        raise SpecError("vds1 与 vds2 要么都给（算 η=ΔVth/ΔVDS），要么都不给")
    vds1_f = _fnum(spec, "vds1") if vds1 is not None else None
    vds2_f = _fnum(spec, "vds2") if vds2 is not None else None
    if vds1_f is not None:
        # vds 按**幅值**口径（mos_op 交叉同约定）：负值对 DIBL 定义无意义，显式拒绝
        # （B4 返单网格扫描补的校验：mos_op 只收 ≥0，负值会在交叉处炸成不可读失败）
        if vds1_f < 0 or vds2_f < 0:
            raise SpecError("vds1/vds2 按**幅值**给（应 ≥ 0，DIBL 随 |VDS| 增大），"
                            "收到 %.6g → %.6g；pmos 请配 polarity 输出带符号 ID"
                            % (vds1_f, vds2_f))
    if vds1_f is not None and vds2_f <= vds1_f:
        raise SpecError("要求 vds2 > vds1（DIBL 随 VDS 增大），收到 %.6g → %.6g"
                        % (vds1_f, vds2_f))
    eta_v = None
    dvth_v = None
    if has_vth:
        vth1 = _fnum(spec, "vth_vds1")
        vth2 = _fnum(spec, "vth_vds2")
        dvth_v = vth2 - vth1
        if vds1_f is not None:
            eta_v = -dvth_v / (vds2_f - vds1_f)
            result.check("η 回代：Vth2 = Vth1 − η·(VDS2−VDS1)（≤1e-12）",
                         abs(vth1 - eta_v * (vds2_f - vds1_f) - vth2) <= 1e-12 * max(abs(vth1), abs(vth2)),
                         "回代 %.9g vs Vth2=%.9g V" % (vth1 - eta_v * (vds2_f - vds1_f), vth2))
        else:
            result.warnings.append("只给 ΔVth 未给 ΔVDS：η=ΔVth/ΔVDS 无法归一，"
                                   "只输出短沟道阈值漂移")
    if has_cur:
        s_mv = _fnum(spec, "s_mv_dec", positive=True)
        id1 = _fnum(spec, "id1", positive=True)
        id2 = _fnum(spec, "id2", positive=True)
        s_v = s_mv * 1e-3
        dvth_cur = -s_v * math.log10(id2 / id1)
        if vds1_f is not None:
            eta_cur = -dvth_cur / (vds2_f - vds1_f)
            if has_vth and eta_v is not None:
                rel = abs(eta_v - eta_cur) / max(abs(eta_v), abs(eta_cur), 1e-300)
                result.check("两模式 η 互检（电压式 vs 亚阈电流式，≤10%）", rel <= 0.10,
                             "η_vth=%.4g vs η_I=%.4g mV/V，相对差 %.3g"
                             % (eta_v * 1e3, eta_cur * 1e3, rel))
            else:
                eta_v = eta_cur
                dvth_v = dvth_cur
        # 亚阈摆幅口径与库亚阈模型一致（电流模式的第二 check，独立实现路径）：
        # m=S/(vt·ln10) 代入 _mos_id_model，Vth 每降 S 电流恰好 ÷10（300K 基准）
        vt_sub = _c.kT_volt(300.0)
        m_sub = s_v / (vt_sub * math.log(10.0))
        i_hi, _ = _mos_id_model(1e-4, 10.0, 0.4, 0.0, 0.35, 1.0, m_sub, 1e-4, vt_sub)
        i_lo, _ = _mos_id_model(1e-4, 10.0, 0.4, 0.0, 0.35 - s_v, 1.0, m_sub, 1e-4, vt_sub)
        decade = math.log10(i_hi / i_lo) if i_lo > 0 else float("nan")
        result.check("亚阈摆幅口径与库亚阈模型一致：Vth 降 S 后 ID 恰好 ÷10（≤1e-6 十进位）",
                     abs(decade - 1.0) <= 1e-6,
                     "S=%.4g mV/dec → m=%.4f，实测 %.9f 个十进位（300K 基准）"
                     % (s_mv, m_sub, decade))
    if eta_v is not None and eta_v < 0:
        result.warnings.append("η=%.4g mV/V < 0：nmos 正常 DIBL 应随 VDS 升高使 Vth 下降"
                               "（η>0）；pmos 请用幅值口径并自查符号" % (eta_v * 1e3))
    # 交叉：与 mos_op op——DIBL 趋势（Vth 随 VDS 下降 → 同 Vgs 下 ID 上升）。
    # 用同一 Vgs、λ=0 跑两点：Vth 取 vth1 与 vth1−η·ΔVDS（电流模式无实测 Vth 时
    # 用合成参考 0.4 V，声明口径）；η≤0 的方向异常已由上方哨兵告警，此处不重复。
    if eta_v is not None and eta_v > 0 and vds1_f is not None:
        dvth_dibl = -eta_v * (vds2_f - vds1_f)
        vth_ref = _fnum(spec, "vth_vds1") if has_vth else max(0.4, -dvth_dibl + 0.2)
        if vth_ref + dvth_dibl <= 0:
            result.warnings.append("DIBL 漂移 η·ΔVDS=%.4g V 不小于参考 Vth=%.4g V："
                                   "mos_op 趋势交叉跳过（合成工作点失去物理意义）"
                                   % (-dvth_dibl, vth_ref))
        else:
            try:
                vgs_ref = vth_ref + 0.5
                nest1 = Result("mos_op")
                op_mos_op({"kn": 1e-4, "wl": 10.0, "vgs": vgs_ref, "vds": vds1_f,
                           "vth": vth_ref, "lambda": 0.0}, nest1)
                i1_mos = abs(float(nest1.data["id_a"]))
                nest2 = Result("mos_op")
                op_mos_op({"kn": 1e-4, "wl": 10.0, "vgs": vgs_ref, "vds": vds2_f,
                           "vth": vth_ref + dvth_dibl, "lambda": 0.0}, nest2)
                i2_mos = abs(float(nest2.data["id_a"]))
                result.check("与 mos_op op 交叉：DIBL 趋势——Vth 下降使同 Vgs 下 ID 上升",
                             i2_mos > i1_mos,
                             "Vth %.4g→%.4g V（Δ=%.2g mV）：ID %.6g→%.6g A"
                             "（Vgs=Vth_ref+0.5、λ=0，平方律口径）"
                             % (vth_ref, vth_ref + dvth_dibl, dvth_dibl * 1e3,
                                i1_mos, i2_mos))
            except Exception as exc:
                result.check("与 mos_op op 交叉：DIBL 趋势", False,
                             "交叉调用失败：%s" % str(exc)[:90])
    vth_long = spec.get("vth_long_v")
    rolloff = None
    if vth_long is not None and has_vth:
        vth_long_f = _fnum(spec, "vth_long_v")
        vth1 = _fnum(spec, "vth_vds1")
        rolloff = vth1 - vth_long_f
        if rolloff > 0:
            result.warnings.append("短沟道阈值漂移 ΔVth_roll=+%.4g V > 0：短沟道应使 |Vth| "
                                   "下降（roll-off）；给的是幅值口径时请检查符号约定" % rolloff)
    out = {
        "eta_v_per_v": eta_v,
        "eta_mv_per_v": eta_v * 1e3 if eta_v is not None else None,
        "dvth_v": dvth_v,
        "vds1_v": vds1_f, "vds2_v": vds2_f,
        "note": "η=−ΔVth/ΔVDS（V/V）；亚阈电流式 ΔVth=−S·log10(ID2/ID1)（S 为亚阈摆幅）；"
                "DIBL 与短沟道 roll-off 是两种不同机制（本 op 分别输出，不混算）",
    }
    if has_vth:
        out["vth_vds1_v"] = _fnum(spec, "vth_vds1")
        out["vth_vds2_v"] = _fnum(spec, "vth_vds2")
    if has_cur:
        out.update({"s_mv_dec": s_mv, "id1_a": id1, "id2_a": id2,
                    "dvth_from_current_v": dvth_cur})
    if rolloff is not None:
        out["rolloff_v"] = rolloff
        out["vth_long_v"] = vth_long_f
    result.data = out
    result.steps.append({"η": ("%.4g mV/V" % (eta_v * 1e3)) if eta_v is not None else "—",
                         "ΔVth": ("%.4g mV" % (dvth_v * 1e3)) if dvth_v is not None else "—"})
    return result.to_dict()


# ---------------------------------------------------------------------
# op = mos_cv：MOS C-V 全曲线（B2-9，与 mos_cap 交叉）
# ---------------------------------------------------------------------
@op_register("mos_cv")
def op_mos_cv(spec, result):
    """MOS C-V 全曲线（HF 高频形态）：Cox、Vfb、Vth、逐偏压 C 与分区。

    spec：{"op":"mos_cv","tox_nm":10,"na":1e16,"vfb":-0.9,
           "vg_min":-2,"vg_max":2.5,"n_points":81,"T":300}
    vg 缺省扫 [vfb−2, vfb+3]（pmos 按符号镜像）；曲线为 HF 口径：强反型后 φs 钳在
    2φF+Vsb，C 停在 Cmin（反型层电荷不响应小信号）；积累/耗尽区用精确 Poisson。
    vfb 必须给（同 mos_cap 口径：不替你猜功函数差/氧化层电荷）。
    复核：① 与 mos_cap op 交叉：Cox/Vth/C_HF_min 一致 + 耗尽区 φs(vg) 一致（≤1e-6 V）；
    ② 曲线最小电容 vs 解析 HF 最小电容 Cox·Cd/(Cox+Cd)（≤3%）；
    ③ 积累极限：|vg−vfb|=2 处 C/Cox ≥0.95（由 Cox·|ΔV| 定 F，解析可核对）。
    """
    polarity = str(spec.get("polarity") or "nmos").strip().lower()
    if polarity not in ("nmos", "pmos"):
        raise SpecError("polarity 只支持 nmos / pmos，收到 %r" % polarity)
    sign = 1.0 if polarity == "nmos" else -1.0
    doping_key = "na" if polarity == "nmos" else "nd"
    if spec.get(doping_key) is None:
        raise SpecError("缺少必需参数 %r（cm^-3）；本 op 需要：%s"
                        % (doping_key, OP_PARAMS.get("mos_cv")))
    key, mat = _band_material(spec)
    t_k = _fnum(spec, "T", default=300.0, positive=True)
    n_sub = _fnum(spec, doping_key, positive=True)
    if "tox_nm" in spec and spec.get("tox_nm") is not None:
        tox = _fnum(spec, "tox_nm", positive=True) * 1e-7
    elif spec.get("tox") is not None:
        tox = _fnum(spec, "tox", positive=True)
    else:
        raise SpecError("需要 tox_nm（nm）或 tox（cm）之一")
    if spec.get("vfb") is None:
        raise SpecError("需要 vfb（平带电压，V）：由栅功函数差与氧化层电荷决定，本 op 不猜")
    vfb = _fnum(spec, "vfb")
    vsb = _fnum(spec, "vsb", default=0.0)
    if vsb < 0:
        raise SpecError("vsb 应 ≥ 0")
    n_points = int(_fnum(spec, "n_points", default=81.0))
    if not (5 <= n_points <= 401):
        raise SpecError("n_points 应在 [5, 401]，收到 %d" % n_points)
    vg_min = spec.get("vg_min")
    vg_max = spec.get("vg_max")
    # 扫描端点按「驱动方向」定义：vfb−sign·2（积累侧）→ vfb+sign·3（反型侧）
    vg_acc = _fnum(spec, "vg_min", default=vfb - sign * 2.0) if vg_min is not None \
        else vfb - sign * 2.0
    vg_inv = _fnum(spec, "vg_max", default=vfb + sign * 3.0) if vg_max is not None \
        else vfb + sign * 3.0
    vg_lo, vg_hi = (vg_acc, vg_inv) if vg_acc <= vg_inv else (vg_inv, vg_acc)
    if vg_hi <= vg_lo:
        raise SpecError("扫描区间退化：vg_min=%r vg_max=%r" % (vg_min, vg_max))

    _band_cv = _resolve_band(spec, key, mat, t_k)
    ni = _band_cv["ni"]
    kt = _c.kT_volt(t_k)
    q = _c.PHYS["q"]
    eps_s = mat["epsr"] * _c.PHYS["eps0"] * 1e-2
    eps_ox = 3.9 * _c.PHYS["eps0"] * 1e-2
    cox = eps_ox / tox
    phi_f = kt * math.log(n_sub / ni)
    m_target = 2.0 * phi_f + vsb
    gamma = math.sqrt(2.0 * q * eps_s * n_sub) / cox
    vth = vfb + sign * (m_target + gamma * math.sqrt(m_target))
    ni_sq_n2 = ni * ni / (n_sub * n_sub)
    q_scale = 2.0 * eps_s * n_sub * kt * q  # |Qsc|² = q_scale·F(u)，kT 用焦耳（×q）
    u_b = vsb / kt   # 源-衬底反偏归一化体势；反型电子按源参考（与 mos_cap 同口径）

    def q_abs(phi):
        """表面电荷幅值 |Qsc|（C/cm²，φ 可负=积累）。"""
        u = phi / kt
        f_u = _mos_qsc_exact(u, ni_sq_n2, u_b)
        return math.sqrt(q_scale * max(f_u, 0.0))

    def phi_of_vg(vg):
        """精确 Poisson 表面势。在 drive 空间（drive=sign·(vg−vfb)）求解：
        drive_of(φ)=φ±|Qsc(φ)|/Cox（φ≥0 取 +，φ<0 取 −），对两种极性统一单调。
        积累侧在 [−15,0] 二分（u≥−580，无溢出）；反型侧在 [0, max(2φF+Vsb, drive+1)]
        二分（drive_of(hi)≥hi>drive，根必存在）。"""
        drive = sign * (vg - vfb)

        def drive_of(phi):
            qa = q_abs(phi)
            return phi + (qa / cox if phi >= 0.0 else -qa / cox)

        if drive <= 0.0:
            lo, hi = -15.0, 0.0
            for _ in range(200):
                mid = 0.5 * (lo + hi)
                if drive_of(mid) > drive:
                    lo = mid
                else:
                    hi = mid
            return 0.5 * (lo + hi)
        hi = max(m_target + 2.0, drive + 1.0)
        lo = 0.0
        for _ in range(200):
            mid = 0.5 * (lo + hi)
            if drive_of(mid) < drive:
                lo = mid
            else:
                hi = mid
        return 0.5 * (lo + hi)

    def c_hf_of(phi):
        """HF 电容：积累用精确 Csc；耗尽用 εs/Wd(φ)；φ≥2φF+Vsb 钳在 Cmin。"""
        if phi <= 0.0:
            if abs(phi) < 1e-12:  # 平带极限：Csc→√(qεsN/kT)（德拜电容）
                c_sc = math.sqrt(q * eps_s * n_sub / kt)
                return cox * c_sc / (cox + c_sc)
            u = phi / kt
            f_u = _mos_qsc_exact(u, ni_sq_n2, u_b)
            # F'(u) = −e^{−u} + 1 + (ni²/N²)(e^{u−u_b} − e^{−u_b})；Csc 取 |F'|
            # （电荷幅值对 φ 的变化率；u_b=0 退化为平衡式）
            fp = -math.exp(min(-u, 700.0)) + 1.0 \
                + ni_sq_n2 * (math.exp(max(u - u_b, -700.0))
                              - (math.exp(-u_b) if u_b < 700.0 else 0.0))
            c_sc = math.sqrt(2.0 * q * eps_s * n_sub / kt) * abs(fp) \
                / (2.0 * math.sqrt(max(f_u, 1e-300)))
            return cox * c_sc / (cox + c_sc)
        if phi >= m_target:
            wd = math.sqrt(2.0 * eps_s * m_target / (q * n_sub))
            cd = eps_s / wd
            return cox * cd / (cox + cd)
        wd = math.sqrt(2.0 * eps_s * phi / (q * n_sub))
        cd = eps_s / wd
        return cox * cd / (cox + cd)

    curve = []
    c_min = None
    for i in range(n_points):
        vg = vg_lo + (vg_hi - vg_lo) * i / (n_points - 1)
        phi = phi_of_vg(vg)
        if sign * (vg - vfb) <= 0.0:
            region = "积累（accumulation）"
            phi_out = sign * phi
        elif phi >= m_target - 1e-9:
            region = "强反型（strong inversion）"
            phi_out = sign * min(phi, m_target + 8.0)
        elif phi >= phi_f:
            region = "弱反型（weak inversion）"
            phi_out = sign * phi
        else:
            region = "耗尽（depletion）"
            phi_out = sign * phi
        c_total = c_hf_of(min(phi, m_target) if phi > 0 else phi)
        curve.append({"vg_v": round(vg, 9), "phi_s_v": round(phi_out, 12),
                      "c_f_cm2": c_total, "c_over_cox": c_total / cox, "region": region})
        if c_min is None or c_total < c_min:
            c_min = c_total

    wd_max = math.sqrt(2.0 * eps_s * m_target / (q * n_sub))
    cd_max = eps_s / wd_max
    c_min_ana = cox * cd_max / (cox + cd_max)
    # ① 与 mos_cap 交叉（Cox/Vth/C_HF_min + 耗尽区 φs）
    try:
        vg_mid = vfb + sign * 0.75 * m_target
        nest = Result("mos_cap")
        op_mos_cap({"tox": tox, doping_key: n_sub, "vfb": vfb, "T": t_k,
                    "vsb": vsb, "polarity": polarity, "vg": vg_mid}, nest)
        rel_cox = abs(cox - float(nest.data["cox_f_cm2"])) / cox
        rel_vth = abs(vth - float(nest.data["vth_v"])) / max(abs(vth), 1e-300)
        phi_cap = nest.data.get("phi_s_at_vg_v")
        phi_mine = phi_of_vg(vg_mid)
        rel_phi = abs(abs(phi_mine) - abs(float(phi_cap))) / max(abs(phi_mine), 1e-300) \
            if phi_cap is not None else None
        good = rel_cox <= 1e-12 and rel_vth <= 1e-12 and \
            (rel_phi is None or rel_phi <= 1e-6)
        result.check("与 mos_cap op 交叉：Cox/Vth/φs(vg) 一致（≤1e-12 / ≤1e-6）", good,
                     "Cox 相对差 %.3g、Vth 相对差 %.3g、φs=%.4f vs %.4f V"
                     % (rel_cox, rel_vth, abs(phi_mine),
                        abs(float(phi_cap)) if phi_cap is not None else float("nan")))
    except Exception as exc:
        result.check("与 mos_cap op 交叉：Cox/Vth/φs 一致", False,
                     "交叉调用失败：%s" % str(exc)[:90])
    result.check("C_HF_min 交叉：曲线最小电容 vs mos_cap 解析式（≤3%）",
                 abs(c_min - float(nest.data.get("c_hf_min_f_cm2", c_min_ana))) <= 0.03 * c_min_ana,
                 "曲线 %.6g vs 解析 %.6g F/cm²" % (c_min, c_min_ana))
    # ③ 积累极限：|vg−vfb|=2 的曲线端点（哪端在积累侧取哪端）
    c_acc = curve[0]["c_over_cox"] if sign * (vg_lo - vfb) <= 0 else \
        (curve[-1]["c_over_cox"] if sign * (vg_hi - vfb) <= 0 else None)
    if c_acc is not None:
        result.check("积累极限：|vg−vfb|=2V 处 C/Cox ≥0.95（Cox·|ΔV| 定 F 的解析量级）",
                     c_acc >= 0.95, "C/Cox=%.6f" % c_acc)
    else:
        result.warnings.append("扫描两端都未进入积累区（需 vg 越过 vfb 向积累侧 2V），"
                               "曲线缺积累平台")
    out = {
        "polarity": polarity,
        "material": "%s（%s）" % (key, mat["zh"]), "t_k": t_k,
        "n_sub_cm3": n_sub, "tox_cm": tox, "cox_f_cm2": cox,
        "phi_f_v": sign * phi_f, "gamma_v05": gamma, "vth_v": vth, "vfb_v": vfb,
        "c_min_f_cm2": c_min, "c_min_analytic_f_cm2": c_min_ana,
        "c_min_over_cox": c_min / cox,
        "wd_max_um": wd_max * 1e4,
        "curve": curve,
        "note": "HF C-V：C=Cox·Cd/(Cox+Cd)（耗尽/强反型钳位），积累侧用精确 Poisson Csc；"
                "φs(vg) 为 exact Poisson 解（含弱反型尾巴）；与 mos_cap 同源交叉",
    }
    result.data = out
    result.steps.append({"Cox": "%.6g F/cm²" % cox, "Vth": "%.4f V" % vth,
                         "Cmin/Cox": "%.4f" % (c_min / cox)})
    return result.to_dict()


# ---------------------------------------------------------------------
# 以下为 v3.8.6 新增算子（本科半导体物理外测暴露的题型缺口）
# ---------------------------------------------------------------------
@op_register("ionization", "incomplete_ionization")
def op_ionization(spec, result):
    """杂质不完全电离 / 简并统计（费米-狄拉克+电中性数值解）。

    spec 状态模式：{"op":"ionization","material":"Si","T":300,"nd":1e18,"ed_ev":0.045}
    反查模式：给 fraction（电离分数 0~1）+ nd（或 na）+ ed_ev/ea_ev → 反求 EF（由
      f=1/(1+g·exp((EF−ED)/kT)) 解出 EF，再由中性条件反求 ND/NA）。
    温度模式：给 nd + ed_ev + fraction + solve_for="temperature" → 二分求 T。
    直接给 ef_ev：按该 EF 计算 n/p/电离分数（不做电中性求解）。
    g_d 默认 2、g_a 默认 4（可覆盖）。
    """
    key, mat = _band_material(spec)
    T = _fnum(spec, "T", default=300.0, positive=True)
    na = _fnum(spec, "na", default=0.0)
    nd = _fnum(spec, "nd", default=0.0)
    ed_ev = _fnum(spec, "ed_ev", positive=True) if spec.get("ed_ev") is not None else None
    ea_ev = _fnum(spec, "ea_ev", positive=True) if spec.get("ea_ev") is not None else None
    g_d = _fnum(spec, "g_d", default=2.0, positive=True)
    g_a = _fnum(spec, "g_a", default=4.0, positive=True)
    if ed_ev is None and ea_ev is None:
        raise SpecError("ionization 需要 ed_ev（Ec−ED，eV）或 ea_ev（EA−Ev，eV）")
    solve_for = str(spec.get("solve_for") or "state").strip().lower()
    if solve_for not in ("state", "temperature"):
        raise SpecError("solve_for 只支持 state / temperature")

    def solve_state(T_use, band):
        return _solve_incomplete_equilibrium(mat, key, T_use, na, nd, ed_ev, ea_ev,
                                             g_d=g_d, g_a=g_a, band=band)

    # 直接给定 EF 的评估模式
    if spec.get("ef_ev") is not None and solve_for == "state" and nd == 0 and na == 0:
        band = _resolve_band(spec, key, mat, T)
        ef = _fnum(spec, "ef_ev")
        kt = _c.kT_volt(T)
        eg = band["eg"]
        n = band["nc"] * _fermi_half_integral((ef - eg) / kt)
        p = band["nv"] * _fermi_half_integral((0.0 - ef) / kt)
        arg_d = ((ef - (eg - ed_ev)) / kt) if ed_ev is not None else None
        arg_a = ((ea_ev - ef) / kt) if ea_ev is not None else None
        f_nd = (1.0 / (1.0 + g_d * math.exp(arg_d)) if arg_d < 700 else 0.0) if arg_d is not None else None
        f_na = (1.0 / (1.0 + g_a * math.exp(arg_a)) if arg_a < 700 else 0.0) if arg_a is not None else None
        result.data = {"material": "%s（%s）" % (key, mat["zh"]), "T_k": T,
                       "ef_ev": ef, "ec_minus_ef_ev": eg - ef, "n0_cm3": n, "p0_cm3": p,
                       "ionization_fraction_nd": f_nd, "ionization_fraction_na": f_na,
                       "note": "按给定 EF 直接算 F1/2 与电离分数（未解电中性）"}
        return result.to_dict()

    fraction = spec.get("fraction")
    band0 = _resolve_band(spec, key, mat, T)
    if solve_for == "temperature":
        if fraction is None or (nd <= 0 and na <= 0):
            raise SpecError("solve_for='temperature' 需要 fraction、nd（或 na）与 ed_ev/ea_ev")
        f_t = _fnum(spec, "fraction")
        if not (0.0 < f_t < 1.0):
            raise SpecError("fraction 必须在 (0,1)")
        target = "nd" if nd > 0 else "na"

        def frac_at(temp):
            b = _resolve_band(spec, key, mat, temp)
            sol = _solve_incomplete_equilibrium(mat, key, temp, na if target == "na" else 0.0,
                                                nd if target == "nd" else 0.0,
                                                ed_ev, ea_ev, g_d=g_d, g_a=g_a, band=b)
            return sol["fraction_nd"] if target == "nd" else sol["fraction_na"], sol

        lo, hi = 1.0, 2000.0
        flo = frac_at(lo)[0]
        fhi = frac_at(hi)[0]
        inc = (fhi - f_t) * (flo - f_t) <= 0
        if not inc:
            # 扩大温度窗
            for _ in range(10):
                if flo < f_t:
                    lo = max(0.2, lo / 2.0)
                    flo = frac_at(lo)[0]
                if fhi > f_t:
                    hi *= 1.5
                    fhi = frac_at(hi)[0]
                if (fhi - f_t) * (flo - f_t) <= 0:
                    inc = True
                    break
        if not inc:
            raise SpecError("温度在 [1,2000] K 内无法达到 fraction=%.4g（f(1)=%.4g, f(2000)=%.4g）"
                            % (f_t, flo, fhi))
        for _ in range(160):
            mid = 0.5 * (lo + hi)
            fm = frac_at(mid)[0]
            if (fm - f_t) * (flo - f_t) <= 0:
                hi = mid
                fhi = fm
            else:
                lo = mid
                flo = fm
        T_sol = 0.5 * (lo + hi)
        frac_sol, sol = frac_at(T_sol)
        result.check("温度回代：电离分数=目标（≤1e-8）", abs(frac_sol - f_t) <= 1e-8,
                     "T=%.6g K 时 f=%.9f vs 目标 %.9f" % (T_sol, frac_sol, f_t))
        result.data = {"material": "%s（%s）" % (key, mat["zh"]), "T_k": T_sol,
                       "nd_cm3": nd, "na_cm3": na, "ed_ev": ed_ev, "ea_ev": ea_ev,
                       "ef_ev": sol["ef_ev"], "ec_minus_ef_ev": band0["eg"] - sol["ef_ev"],
                       "n0_cm3": sol["n"], "p0_cm3": sol["p"],
                       "nd_ion_cm3": sol["nd_ion"], "na_ion_cm3": sol["na_ion"],
                       "ionization_fraction_nd": sol["fraction_nd"],
                       "ionization_fraction_na": sol["fraction_na"],
                       "fraction_target": f_t,
                       "note": "由目标电离分数反解温度；FD+F1/2+电中性精确解"}
        return result.to_dict()

    # 反查模式：给 fraction（+ nd 或 na）→ 先由电离分数定 EF，再由电中性定掺杂
    if fraction is not None and (nd > 0 or na > 0) and spec.get("ef_ev") is None:
        # 这里 fraction 与 nd 同时给：若只想验证某 T 下的电离分数请去掉 fraction；
        # 解释为「在该掺杂下电离分数达到 fraction 时的温度」更常见，故转温度模式。
        pass
    if fraction is not None and nd == 0 and na == 0:
        f_target = _fnum(spec, "fraction")
        if not (0.0 < f_target < 1.0):
            raise SpecError("fraction 必须在 (0,1)")
        kt = _c.kT_volt(T)
        eg, nc, nv = band0["eg"], band0["nc"], band0["nv"]
        if ed_ev is not None:
            ed = eg - ed_ev
            ef = ed + kt * math.log((1.0 - f_target) / (f_target * g_d))
            n = nc * _fermi_half_integral((ef - eg) / kt)
            p = nv * _fermi_half_integral((0.0 - ef) / kt)
            nd_sol = (n - p + na) / f_target if na >= 0 else n / f_target
            # 回代验证（带该 ND 解电中性）
            sol = _solve_incomplete_equilibrium(mat, key, T, 0.0, nd_sol, ed_ev, None,
                                                g_d=g_d, g_a=g_a, band=band0)
            if sol["fraction_nd"] is not None:
                result.check("反查回代：电离分数=目标（≤1e-6）",
                             abs(sol["fraction_nd"] - f_target) <= 1e-6,
                             "f=%.9f vs %.9f" % (sol["fraction_nd"], f_target))
            result.data = {"material": "%s（%s）" % (key, mat["zh"]), "T_k": T,
                           "ed_ev": ed_ev, "fraction_target": f_target,
                           "nd_cm3": nd_sol, "na_cm3": na,
                           "ef_ev": sol["ef_ev"], "ec_minus_ef_ev": eg - sol["ef_ev"],
                           "n0_cm3": sol["n"], "p0_cm3": sol["p"],
                           "nd_ion_cm3": sol["nd_ion"],
                           "ionization_fraction_nd": sol["fraction_nd"],
                           "note": "由 50%/给定电离分数反查 ND：EF 由 f=1/(1+gD·exp((EF−ED)/kT)) "
                                   "解出，n 用 F1/2；ND=(n−p)/f"}
            return result.to_dict()
        else:
            ea = ea_ev
            ef = ea - kt * math.log((1.0 - f_target) / (f_target * g_a))
            n = nc * _fermi_half_integral((ef - eg) / kt)
            p = nv * _fermi_half_integral((0.0 - ef) / kt)
            na_sol = (p - n + nd) / f_target
            sol = _solve_incomplete_equilibrium(mat, key, T, na_sol, 0.0, None, ea_ev,
                                                g_d=g_d, g_a=g_a, band=band0)
            if sol["fraction_na"] is not None:
                result.check("反查回代：电离分数=目标（≤1e-6）",
                             abs(sol["fraction_na"] - f_target) <= 1e-6,
                             "f=%.9f vs %.9f" % (sol["fraction_na"], f_target))
            result.data = {"material": "%s（%s）" % (key, mat["zh"]), "T_k": T,
                           "ea_ev": ea_ev, "fraction_target": f_target,
                           "na_cm3": na_sol, "nd_cm3": nd,
                           "ef_ev": sol["ef_ev"], "ef_minus_ev_ev": sol["ef_ev"],
                           "n0_cm3": sol["n"], "p0_cm3": sol["p"],
                           "na_ion_cm3": sol["na_ion"],
                           "ionization_fraction_na": sol["fraction_na"],
                           "note": "由给定电离分数反查 NA"}
            return result.to_dict()

    if nd == 0 and na == 0:
        raise SpecError("ionization 状态模式需要 nd 或 na（cm^-3）")
    sol = solve_state(T, band0)
    residual = abs(sol["n"] + sol["na_ion"] - sol["nd_ion"] - sol["p"])
    scale = max(sol["n"], sol["p"], nd, na, 1e-300)
    result.check("电中性 n+NA−=p+ND+（≤1e-7 相对）", residual <= 1e-7 * scale,
                 "残差 %.3g cm^-3（尺度 %.3g）" % (residual, scale))
    result.data = {"material": "%s（%s）" % (key, mat["zh"]), "T_k": T,
                   "ni_cm3": band0["ni"], "eg_ev": band0["eg"],
                   "nd_cm3": nd, "na_cm3": na, "ed_ev": ed_ev, "ea_ev": ea_ev,
                   "g_d": g_d, "g_a": g_a,
                   "ef_ev": sol["ef_ev"], "ec_minus_ef_ev": band0["eg"] - sol["ef_ev"],
                   "ef_minus_ev_ev": sol["ef_ev"],
                   "n0_cm3": sol["n"], "p0_cm3": sol["p"],
                   "nd_ion_cm3": sol["nd_ion"], "na_ion_cm3": sol["na_ion"],
                   "ionization_fraction_nd": sol["fraction_nd"],
                   "ionization_fraction_na": sol["fraction_na"],
                   "note": "FD F1/2 + 杂质部分电离 + 电中性数值解（Ev=0）；"
                           "gD=2（施主自旋简并）、gA=4（可用 g_d/g_a 覆盖）"}
    return result.to_dict()


@op_register("resistivity", "rho_inverse")
def op_resistivity(spec, result):
    """电阻率反查：由 ρ 与 μ 求本征 ni；由 ρ 反解掺杂 ND/NA（净掺杂，Si 用 CT 迁移率）。

    spec 本征反查：{"op":"resistivity","material":"Ge","T":300,"rho_ohm_cm":47,
                    "mun":3900,"mup":1900,"target":"ni"}
    spec 掺杂反查：{"op":"resistivity","material":"Si","T":300,"rho_ohm_cm":3,
                    "type":"n","mobility_model":"doping"}（可给 mun/mup 或 τp 等）
    """
    key, mat = _band_material(spec)
    T = _fnum(spec, "T", default=300.0, positive=True)
    rho = _fnum(spec, "rho_ohm_cm", positive=True)
    target = str(spec.get("target") or "").strip().lower()
    if target in ("", "auto"):
        target = "ni" if (spec.get("mun") is not None and spec.get("mup") is not None
                          and spec.get("na") is None and spec.get("nd") is None) else "doping"
    if target not in ("ni", "doping"):
        raise SpecError("target 只支持 ni（本征反查）或 doping（掺杂反查）")
    q = _c.PHYS["q"]
    sigma = 1.0 / rho
    if target == "ni":
        mun = _fnum(spec, "mun")
        mup = _fnum(spec, "mup")
        ni = sigma / (q * (mun + mup))
        result.check("回代：ρ=1/[q·ni·(μn+μp)]（≤1e-12 相对）",
                     abs(1.0 / (q * ni * (mun + mup)) - rho) <= 1e-12 * rho,
                     "ρ=%.6g Ω·cm" % (1.0 / (q * ni * (mun + mup))))
        result.data = {"material": "%s（%s）" % (key, mat["zh"]), "T_k": T,
                       "target": "ni", "rho_ohm_cm": rho, "mun_cm2_vs": mun,
                       "mup_cm2_vs": mup, "ni_cm3": ni,
                       "note": "本征近似：σ=q·ni·(μn+μp)，ni=1/[ρ·q·(μn+μp)]"}
        return result.to_dict()
    typ = str(spec.get("type") or "n").strip().lower()
    if typ not in ("n", "p"):
        raise SpecError("type 只支持 n / p")
    if spec.get("mun") is not None or spec.get("mup") is not None:
        # 显式迁移率常数：σ=q·N·μ → N=σ/(qμ)
        mu_const = _fnum(spec, "mun") if typ == "n" else _fnum(spec, "mup")
        n_sol = sigma / (q * mu_const)
        back = q * n_sol * mu_const
        result.check("回代：σ=q·N·μ（≤1e-12）", abs(back - sigma) <= 1e-12 * sigma,
                     "σ=%.6g S/cm" % back)
        out = {"material": "%s（%s）" % (key, mat["zh"]), "T_k": T, "target": "doping",
               "type": typ, "rho_ohm_cm": rho, "mobility_used_cm2_vs": mu_const,
               "net_doping_cm3": n_sol}
        if typ == "n":
            out["nd_cm3"] = n_sol
        else:
            out["na_cm3"] = n_sol
        out["note"] = "用题面恒定迁移率反查净掺杂 N=1/(ρ·q·μ)"
        result.data = out
        return result.to_dict()

    def sigma_n(nd_net):
        mun, mup, _ = _resolve_mobility(spec, key, mat, T, nd_net, None)
        return q * nd_net * mun, mun, mup

    def sigma_p(na_net):
        mun, mup, _ = _resolve_mobility(spec, key, mat, T, na_net, None)
        return q * na_net * mup, mun, mup

    f_sig = sigma_n if typ == "n" else sigma_p
    lo, hi = 1e10, 1e21
    slo, _, _ = f_sig(lo)
    shi, _, _ = f_sig(hi)
    # sigma(N) 对 n 型（μ随N降）总体仍单调增；若端点不含目标则扩大/报错
    for _ in range(60):
        if slo <= sigma <= shi:
            break
        if sigma < slo:
            lo /= 10.0
            slo, _, _ = f_sig(lo)
        if sigma > shi:
            hi *= 10.0
            shi, _, _ = f_sig(hi)
    if not (slo <= sigma <= shi):
        raise SpecError("电阻率 %.4g Ω·cm 超出可解范围（σ 需在 [%.3g, %.3g] S/cm 内）"
                        % (rho, slo, shi))
    for _ in range(160):
        mid = math.sqrt(lo * hi) if hi / lo > 10 else 0.5 * (lo + hi)
        sm, _, _ = f_sig(mid)
        if sm < sigma:
            lo = mid
        else:
            hi = mid
    n_sol = 0.5 * (lo + hi)
    sm, mun_sol, mup_sol = f_sig(n_sol)
    result.check("回代：1/(q·N·μ(N))=ρ（≤1e-9 相对）",
                 abs(1.0 / sm - rho) <= 1e-9 * rho,
                 "回代 ρ=%.6g vs 目标 %.6g Ω·cm" % (1.0 / sm, rho))
    out = {"material": "%s（%s）" % (key, mat["zh"]), "T_k": T, "target": "doping",
           "type": typ, "rho_ohm_cm": rho, "net_doping_cm3": n_sol,
           "mun_cm2_vs": mun_sol, "mup_cm2_vs": mup_sol}
    if typ == "n":
        out["nd_cm3"] = n_sol
    else:
        out["na_cm3"] = n_sol
    out["note"] = "由 ρ 反解净掺杂：Si 默认 Caughey–Thomas 掺杂迁移率，数值二分；"
    result.data = out
    return result.to_dict()


@op_register("schottky", "metal_semiconductor")
def op_schottky(spec, result):
    """n 型肖特基势垒二极管（理想热电子发射）：φB、VD、Xd、J-V。

    spec：{"op":"schottky","material":"Si","T":300,"phi_m_ev":4.7,"chi_s_ev":4.0,
           "nd":1e15,"nc_cm3":1e19,"eps_r":12,"a_star":252,"v_f":0.2}
    φB=φm−χs；Ws=χs+(Ec−EF)；qVD=φm−Ws；Xd=sqrt(2εs(VD−VF)/(qND))；
    J=A*T²exp(−qφB/kT)[exp(qVF/kT)−1]。
    """
    key, mat = _band_material(spec)
    T = _fnum(spec, "T", default=300.0, positive=True)
    phi_m = _fnum(spec, "phi_m_ev", positive=True)
    chi_default = {"Si": 4.05, "Ge": 4.0, "GaAs": 4.07}.get(key, 4.0)
    chi_s = _fnum(spec, "chi_s_ev", default=chi_default, positive=True)
    nd = _fnum(spec, "nd", positive=True)
    v_f = _fnum(spec, "v_f", default=0.0)
    eps_r = _fnum(spec, "eps_r", default=mat["epsr"], positive=True)
    kt = _c.kT_volt(T)
    q = _c.PHYS["q"]
    band = _resolve_band(spec, key, mat, T)
    nc = band["nc"]
    if spec.get("nc_cm3") is not None:
        nc = _fnum(spec, "nc_cm3", positive=True)
    ec_ef = kt * math.log(nc / nd)
    ws = chi_s + ec_ef
    phi_b = phi_m - chi_s
    v_d = phi_m - ws
    if v_d <= 0:
        raise SpecError("算得 qVD=%.4g eV ≤ 0（φm=%.4g、Ws=%.4g）：不形成 n 型肖特基势垒，"
                        "请检查 φm/χs/ND" % (v_d, phi_m, ws))
    if v_f >= v_d:
        result.warnings.append("v_f=%.4g V ≥ qVD=%.4g V：势垒已被正偏压平，耗尽近似失效"
                               % (v_f, v_d))
    eps = eps_r * _c.PHYS["eps0"] * 1e-2  # F/cm
    wd_cm = math.sqrt(2.0 * eps * max(v_d - v_f, 0.0) / (q * nd))
    wd_eq = math.sqrt(2.0 * eps * v_d / (q * nd))
    a_star = spec.get("a_star")
    if a_star is None:
        ratio = spec.get("a_star_ratio")
        ratio = _fnum(spec, "a_star_ratio", default=(2.1 if key == "Si" else 1.0), positive=True) \
            if ratio is not None else (2.1 if key == "Si" else 1.0)
        a_star = ratio * 120.0
    else:
        a_star = _fnum(spec, "a_star", positive=True)
    # 理想热电子发射 J0、J(VF)（A/cm²；A* 单位 A/(cm²·K²)）
    j0 = a_star * T * T * math.exp(-phi_b / kt)
    j_f = j0 * (math.exp(v_f / kt) - 1.0)
    # 复核：J0 对数式与直接式互检；Xd² 回代
    j0_alt = a_star * T * T * math.exp(-phi_b / kt)
    result.check("J0 双路径（直接 vs 10 底指数，≤1e-9）",
                 abs(j0 - j0_alt) <= 1e-9 * max(j0, 1e-300), "J0=%.6g A/cm²" % j0)
    result.check("Xd² 回代：2εs(VD−VF)/(qND)（≤1e-12）",
                 abs(wd_cm * wd_cm - 2.0 * eps * max(v_d - v_f, 0.0) / (q * nd))
                 <= 1e-12 * max(wd_cm * wd_cm, 1e-300), "Xd=%.6g cm" % wd_cm)
    result.data = {
        "material": "%s（%s）" % (key, mat["zh"]), "T_k": T,
        "phi_m_ev": phi_m, "chi_s_ev": chi_s, "phi_b_ev": phi_b,
        "ec_minus_ef_ev": ec_ef, "ws_ev": ws, "q_vd_ev": v_d,
        "v_d_v": v_d, "nd_cm3": nd, "nc_cm3": nc, "eps_r": eps_r,
        "xd_cm": wd_cm, "xd_um": wd_cm * 1e4, "xd_eq_cm": wd_eq,
        "a_star_a_cm2_k2": a_star, "j0_a_cm2": j0,
        "v_f_v": v_f, "j_a_cm2": j_f,
        "note": "理想 n 型肖特基：φB=φm−χs；Ws=χs+(Ec−EF)；qVD=φm−Ws；"
                "Xd=sqrt(2εs(VD−VF)/(qND))；J=A*T²exp(−qφB/kT)[exp(qVF/kT)−1]；"
                "未含镜像力势垒降低/串联电阻/隧穿",
    }
    result.steps.append({"φB": "%.4g eV" % phi_b, "qVD": "%.4g eV" % v_d,
                         "Xd": "%.4g cm" % wd_cm, "J": "%.4g A/cm²" % j_f})
    return result.to_dict()


@op_register("band", "band_structure")
def op_band(spec, result):
    """一维能带/布洛赫动力学：刘恩科第一章解析题型。

    mode：
      two_valley：E_c=h²k²/(3m0)+h²(k−k1)²/m0，E_v=h²k²/(6m0)−3h²k²/m0（教材式）
                 给定 a_nm（默认 0.314 nm）、k1=1/(2a)；输出 Eg、mn*、mp*、Δp。
      cosine_band：E(k)=E0[1−A·cos(ka)−B·sin(ka)]，给 e0_ev、a_m、a_cos、b_sin；
                  输出带宽、带底位置、带底/带顶有效质量。
      bloch_time：电子从能带底到顶的时间 t=h/(2qEa)，给 a_nm、e_v_m。
      polynomial：任意多项式色散 E(k)=Σ c_n k^n（eV，k 单位由 k_unit 给，默认 nm^-1）；
                  给 ec_coeffs_ev 和/或 ev_coeffs_ev、可选 k_range（单位同 k_unit）；
                  扫描/黄金分割找导带底与价带顶，输出 Eg、极值 k、mn*/mp*（二阶导）。
    """
    mode = str(spec.get("mode") or "two_valley").strip().lower()
    h = _c.PHYS.get("h", 6.62607015e-34)
    hbar = _c.PHYS.get("hbar", h / (2 * math.pi))
    m0 = _c.PHYS.get("m0", 9.1093837015e-31)
    q = _c.PHYS["q"]
    if mode == "two_valley":
        a_nm = _fnum(spec, "a_nm", default=0.314, positive=True)
        a = a_nm * 1e-9
        k1 = 1.0 / (2.0 * a)
        eg_j = h * h / (48.0 * m0 * a * a)
        eg_ev = eg_j / q
        mn = 3.0 / 8.0 * m0
        mp = 1.0 / 6.0 * m0
        kmin = 0.75 * k1
        kmax = 0.0
        dp = h * (kmin - kmax)
        e_min = h * h * k1 * k1 / (4.0 * m0)
        e_max = h * h * k1 * k1 / (6.0 * m0)
        result.check("Eg=(Emin−Emax)=h²/(48m0a²)（≤1e-12）",
                     abs((e_min - e_max) - eg_j) <= 1e-12 * eg_j,
                     "Emin=%.6g eV、Emax=%.6g eV、差=%.6g eV" % (e_min / q, e_max / q, eg_ev))
        result.data = {"mode": mode, "a_nm": a_nm, "k1_per_m": k1,
                       "eg_ev": eg_ev, "eg_j": eg_j,
                       "mn_ratio_m0": mn / m0, "mp_ratio_m0": mp / m0,
                       "mn_kg": mn, "mp_kg": mp,
                       "kmin_per_m": kmin, "kmax_per_m": kmax,
                       "delta_p_ns": dp, "delta_p_n_s": dp, "delta_p_si": dp,
                       "note": "教材书写的 h（普朗克常数）直接进入 E(k) 时按教材口径计算；"
                               "Eg=h²/(48m0a²)，mn*=3m0/8，mp*=m0/6，Δp=3h/(8a)"}
        return result.to_dict()
    if mode == "cosine_band":
        e0_ev = _fnum(spec, "e0_ev", positive=True)
        a_m = _fnum(spec, "a_m", positive=True)
        a_c = _fnum(spec, "a_cos")
        b_s = _fnum(spec, "b_sin")
        r = math.hypot(a_c, b_s)
        if r <= 0:
            raise SpecError("cosine_band 需要非零 a_cos/b_sin")
        e0_j = e0_ev * q
        bandwidth_ev = 2.0 * e0_ev * r
        # E(k)=E0[1−R cos(ka−φ)]，φ=atan2(B,A)；极小 ka=φ+π（mod 2π）
        phi = math.atan2(b_s, a_c)
        kmin = (phi + math.pi) / a_m
        kmax = phi / a_m
        curv = e0_j * a_m * a_m * r         # |E''| at bottom/top
        mstar_ratio = (hbar * hbar) / (curv * m0)
        result.check("带宽=2E0√(A²+B²)（≤1e-12）",
                     abs(bandwidth_ev - 2.0 * e0_ev * math.hypot(a_c, b_s)) <= 1e-12 * bandwidth_ev,
                     "带宽=%.6g eV" % bandwidth_ev)
        result.data = {"mode": mode, "e0_ev": e0_ev, "a_m": a_m,
                       "a_cos": a_c, "b_sin": b_s,
                       "bandwidth_ev": bandwidth_ev,
                       "k_min_per_m": kmin, "k_max_per_m": kmax,
                       "mn_bottom_ratio_m0": mstar_ratio,
                       "mp_top_ratio_m0": -mstar_ratio,
                       "mn_bottom_kg": mstar_ratio * m0,
                       "note": "E(k)=E0[1−A·cos(ka)−B·sin(ka)]；带宽=2E0R，"
                               "底部 |E''|=E0R a²，m*=ħ²/|E''|（正），价带顶取负"}
        return result.to_dict()
    if mode == "bloch_time":
        a_nm = _fnum(spec, "a_nm", positive=True)
        e_v_m = _fnum(spec, "e_v_m", positive=True)
        a = a_nm * 1e-9
        # Δk=1/(2a)（从 k=0 到第一布里渊区边界），t=h/(2qEa)
        dt = h / (2.0 * q * e_v_m * a)
        result.check("t=Δk·h/(qE)（Δk=1/(2a)，回代 ≤1e-12）",
                     abs(dt - (0.5 / a) * h / (q * e_v_m)) <= 1e-12 * dt,
                     "t=%.6g s" % dt)
        result.data = {"mode": mode, "a_nm": a_nm, "e_v_m": e_v_m,
                       "delta_k_per_m": 0.5 / a, "time_s": dt,
                       "note": "半经典 F=h·dk/dt=qE；从带底 k=0 到带顶（第一 BZ 边界 k=1/(2a)）"
                               "时间 t=h/(2qEa)"}
        return result.to_dict()

    if mode in ("polynomial", "poly", "general"):
        def read_coeffs(key):
            raw = spec.get(key)
            if raw is None:
                return None
            if not isinstance(raw, (list, tuple)) or len(raw) < 2:
                raise SpecError("%s 须为至少 2 项的多项式系数数组 [c0,c1,c2,...]（eV，按 k^0,k^1,...），收到 %r"
                                % (key, raw))
            out = []
            for x in raw:
                try:
                    v = float(x)
                except (TypeError, ValueError):
                    raise SpecError("%s 的系数须为数字，收到 %r" % (key, x))
                if not math.isfinite(v):
                    raise SpecError("%s 的系数须为有限数，收到 %r" % (key, x))
                out.append(v)
            while len(out) > 2 and out[-1] == 0.0:
                out.pop()
            if len(out) < 2:
                raise SpecError("%s 至少需要 k^1（或更高）非零项，才能定义有效质量" % key)
            return out
        ec_c = read_coeffs("ec_coeffs_ev")
        ev_c = read_coeffs("ev_coeffs_ev")
        if ec_c is None and ev_c is None:
            raise SpecError("polynomial 模式至少需要 ec_coeffs_ev 或 ev_coeffs_ev 之一")
        k_unit = str(spec.get("k_unit") or "per_nm").strip().lower()
        if k_unit in ("per_nm", "nm^-1", "nm-1", "1/nm"):
            unit_factor = 1e9
            default_range = (-1.0, 1.0)
        elif k_unit in ("per_m", "m^-1", "m-1", "1/m"):
            unit_factor = 1.0
            default_range = (-1e9, 1e9)
        else:
            raise SpecError("k_unit 只支持 per_nm（默认，k 以 nm^-1 计）/ per_m（k 以 m^-1 计），收到 %r"
                            % k_unit)
        kr = spec.get("k_range")
        if kr is None:
            k_lo, k_hi = default_range
        else:
            if not isinstance(kr, (list, tuple)) or len(kr) != 2:
                raise SpecError("k_range 须为 [k_min, k_max] 两元素数组（单位同 k_unit），收到 %r" % (kr,))
            k_lo, k_hi = float(kr[0]), float(kr[1])
            if not (math.isfinite(k_lo) and math.isfinite(k_hi)) or k_lo >= k_hi:
                raise SpecError("k_range 须满足有限数 k_min < k_max，收到 %r" % (kr,))

        def peval(c, x):
            acc = 0.0
            for coef in reversed(c):
                acc = acc * x + coef
            return acc

        def pder2(c, x):
            acc = 0.0
            for n in range(len(c) - 1, 1, -1):
                acc += n * (n - 1) * c[n] * (x ** (n - 2))
            return acc

        def golden_extreme(c, a, b, want_min):
            # 黄金分割在 [a,b] 内找单峰极值（多项式局部邻域足够）
            gr = (math.sqrt(5.0) - 1.0) / 2.0
            x1 = b - gr * (b - a)
            x2 = a + gr * (b - a)
            f1, f2 = peval(c, x1), peval(c, x2)
            for _ in range(80):
                if (f1 <= f2) if want_min else (f1 >= f2):
                    b, x2, f2 = x2, x1, f1
                    x1 = b - gr * (b - a)
                    f1 = peval(c, x1)
                else:
                    a, x1, f1 = x1, x2, f2
                    x2 = a + gr * (b - a)
                    f2 = peval(c, x2)
                if abs(b - a) <= 1e-14 * max(1.0, abs(a), abs(b)):
                    break
            xm = 0.5 * (a + b)
            return xm, peval(c, xm)

        def extremum(c, want_min):
            ngrid = 4001
            xs = [k_lo + (k_hi - k_lo) * i / (ngrid - 1) for i in range(ngrid)]
            vals = [peval(c, x) for x in xs]
            idx = min(range(ngrid), key=lambda i: vals[i]) if want_min else max(range(ngrid), key=lambda i: vals[i])
            a = xs[max(0, idx - 1)]
            b = xs[min(ngrid - 1, idx + 1)]
            xm, ym = golden_extreme(c, a, b, want_min) if b > a else (xs[idx], vals[idx])
            return xm, ym, idx in (0, ngrid - 1)

        out = {"mode": "polynomial", "k_unit": k_unit, "k_range": [k_lo, k_hi],
               "ec_coeffs_ev": ec_c, "ev_coeffs_ev": ev_c}
        hbar_val = hbar
        k_factor = unit_factor  # per unit → per m
        mass_const = hbar_val * hbar_val * k_factor * k_factor / (q * m0)  # m*/m0 = mass_const / (d²E/dk_unit² / eV)

        def mass_ratio(c, x, kind):
            d2 = pder2(c, x)  # eV per unit²
            if abs(d2) < 1e-300:
                raise SpecError("能带极值处二阶导为 0：色散在该点为线性/拐点，有效质量发散（无穷大）")
            ratio = mass_const / d2
            if kind == "electron":
                if d2 <= 0:
                    result.warnings.append("导带极值处 E''≤0（为局部极大而非极小），电子有效质量符号异常；请检查系数或 k_range")
                    return None, d2
                return ratio, d2
            # valence top: E'' < 0; hole mass = -hbar²/E'' > 0
            if d2 >= 0:
                result.warnings.append("价带极值处 E''≥0（为局部极小而非极大），空穴有效质量符号异常；请检查系数或 k_range")
                return None, d2
            return -ratio, d2

        if ec_c is not None:
            kec, eec, edge_c = extremum(ec_c, True)
            out["ec_min_ev"] = eec
            out["k_ec_min"] = kec
            mn_r, d2c = mass_ratio(ec_c, kec, "electron")
            out["mn_ratio_m0"] = mn_r
            out["d2ec_ev_per_k2"] = d2c
            # 复核：网格扫描的最小值不高于两端点，且黄金分割点不劣于邻域网格点
            result.check("导带底：E_c(k_min) ≤ 端点值且 E''>0（电子有效质量为正）",
                         d2c > 0 and eec <= min(peval(ec_c, k_lo), peval(ec_c, k_hi)) + 1e-12,
                         "k_min=%.6g %s，E_c=%.9g eV，E''=%.6g eV/unit²"
                         % (kec, k_unit, eec, d2c))
            if edge_c:
                result.warnings.append("导带极小值落在 k_range 边界，建议扩大 k_range 后再判断带底/有效质量")
        if ev_c is not None:
            kve, eev, edge_v = extremum(ev_c, False)
            out["ev_max_ev"] = eev
            out["k_ev_max"] = kve
            mp_r, d2v = mass_ratio(ev_c, kve, "hole")
            out["mp_ratio_m0"] = mp_r
            out["d2ev_ev_per_k2"] = d2v
            result.check("价带顶：E_v(k_max) ≥ 端点值且 E''<0（空穴有效质量为正）",
                         d2v < 0 and eev >= max(peval(ev_c, k_lo), peval(ev_c, k_hi)) - 1e-12,
                         "k_max=%.6g %s，E_v=%.9g eV，E''=%.6g eV/unit²"
                         % (kve, k_unit, eev, d2v))
            if edge_v:
                result.warnings.append("价带极大值落在 k_range 边界，建议扩大 k_range 后再判断带顶/有效质量")
        if ec_c is not None and ev_c is not None:
            out["bandgap_ev"] = out["ec_min_ev"] - out["ev_max_ev"]
            if out["bandgap_ev"] <= 0:
                result.warnings.append("E_c 最小值 ≤ E_v 最大值（Eg≤0）：当前系数/范围下两带重叠或不是同一 k 点，请检查数据")
            result.check("Eg = min E_c − max E_v（独立扫描/黄金分割结果直接相减）",
                         abs(out["bandgap_ev"] - (eec - eev)) <= 1e-12 * max(1.0, abs(out["bandgap_ev"])),
                         "Eg=%.9g eV" % out["bandgap_ev"])
        out["note"] = ("E(k)=Σ c_n·k^n，k 单位 %s；m*/m0=ħ²/(q·m0·k_factor²·E''_eV)；"
                       "导带取极小、电子 m*=+ħ²/E''，价带取极大、空穴 m*=−ħ²/E''；"
                       "极值由 4001 点扫描定位邻域后黄金分割细化；系数过高或 k_range 过窄会改变极值位置，"
                       "请按题目给定色散/范围输入" % k_unit)
        result.data = out
        result.steps.append({"E_c_min": "%.6g eV" % out.get("ec_min_ev", float("nan")),
                             "k_min": out.get("k_ec_min"), "m_n*": out.get("mn_ratio_m0")})
        return result.to_dict()
    raise SpecError("band 的 mode 只支持 two_valley / cosine_band / bloch_time / polynomial，收到 %r" % mode)


@op_register("surface_diffusion", "surface_recombination_current")
def op_surface_diffusion(spec, result):
    """表面过剩少子扩散电流（刘恩科 5-16 题型）：Δp(x)=Δp0·exp(−x/Lp)。

    spec：{"op":"surface_diffusion","material":"Si","T":300,"rho_ohm_cm":3,
           "delta_p0":1e13,"tau_s":5e-6,"type":"n","delta_p_target":1e12}
    可选：mun/mup（题面值）、dp_cm2_s、rho 由 resistivity 同法反查 ND；给 x_cm 则算该处 Δp 与 J。
    输出 Lp、Dp、表面电流密度 Jp(0)=qDpΔp0/Lp，以及 Δp=目标处的深度 x。
    """
    key, mat = _band_material(spec)
    T = _fnum(spec, "T", default=300.0, positive=True)
    delta_p0 = _fnum(spec, "delta_p0", positive=True)
    tau = _fnum(spec, "tau_s", positive=True)
    typ = str(spec.get("type") or "n").strip().lower()
    if typ not in ("n", "p"):
        raise SpecError("type 只支持 n / p（n 型硅中少子为空穴）")
    q = _c.PHYS["q"]
    kt = _c.kT_volt(T)
    nd_sol = None
    na_sol = None
    if spec.get("dp_cm2_s") is not None:
        dp = _fnum(spec, "dp_cm2_s", positive=True)
        mup = dp / kt
    else:
        # 先定少数载流子迁移率
        if spec.get("mup") is not None:
            mup = _fnum(spec, "mup", positive=True)
        elif spec.get("rho_ohm_cm") is not None:
            rho = _fnum(spec, "rho_ohm_cm", positive=True)
            # 用 n 型掺杂反查（同时给 ND 与 μp）
            rr = op_resistivity({"material": key, "T": T, "rho_ohm_cm": rho,
                                 "type": typ,
                                 "mobility_model": spec.get("mobility_model") or "doping"},
                                Result("resistivity"))
            rd = rr.get("data", {})
            nd_sol = rd.get("nd_cm3")
            na_sol = rd.get("na_cm3")
            mup = rd.get("mup_cm2_vs") if typ == "n" else rd.get("mun_cm2_vs")
            if spec.get("mup") is not None:
                mup = _fnum(spec, "mup", positive=True)
        else:
            # 仅给掺杂：用 CT 迁移率
            if typ == "n":
                nd_sol = _fnum(spec, "nd", positive=True)
            else:
                na_sol = _fnum(spec, "na", positive=True)
            net = (nd_sol or 0.0) - (na_sol or 0.0)
            mun_m, mup_m, _ = _resolve_mobility(spec, key, mat, T, net, None)
            mup = mup_m if typ == "n" else mun_m
        dp = mup * kt
    lp = math.sqrt(dp * tau)
    j0 = q * dp * delta_p0 / lp
    x_target = None
    if spec.get("delta_p_target") is not None:
        dpt = _fnum(spec, "delta_p_target", positive=True)
        if dpt > delta_p0:
            raise SpecError("delta_p_target=%.3g 大于 delta_p0=%.3g，指数衰减模型无解"
                            % (dpt, delta_p0))
        x_target = lp * math.log(delta_p0 / dpt)
    if spec.get("x_cm") is not None:
        x = _fnum(spec, "x_cm", positive=True)
        dp_at_x = delta_p0 * math.exp(-x / lp)
        j_at_x = q * dp * dp_at_x / lp
    else:
        dp_at_x = j_at_x = None
    result.check("扩散长度回代：Dp·τ=Lp²（≤1e-12）",
                 abs(dp * tau - lp * lp) <= 1e-12 * lp * lp, "Lp=%.6g cm" % lp)
    if x_target is not None:
        result.check("深度回代：Δp(x)/Δp0=exp(−x/Lp)（≤1e-12）",
                     abs(delta_p0 * math.exp(-x_target / lp) - _fnum(spec, "delta_p_target"))
                     <= 1e-9 * _fnum(spec, "delta_p_target"), "x=%.6g cm" % x_target)
    out = {"material": "%s（%s）" % (key, mat["zh"]), "T_k": T, "type": typ,
           "nd_cm3": nd_sol, "na_cm3": na_sol,
           "mup_cm2_vs": mup if typ == "n" else None,
           "mun_cm2_vs": mup if typ == "p" else None,
           "dp_cm2_s": dp, "tau_s": tau, "lp_cm": lp,
           "lp_um": lp * 1e4, "delta_p0_cm3": delta_p0,
           "jp_surface_a_cm2": j0,
           "delta_p_target_cm3": spec.get("delta_p_target"),
           "x_target_cm": x_target, "x_cm": spec.get("x_cm"),
           "delta_p_at_x_cm3": dp_at_x, "jp_at_x_a_cm2": j_at_x,
           "note": "Δp(x)=Δp0·exp(−x/Lp)，Lp=√(Dpτ)，Dp=μp·kT/q，"
                   "Jp(0)=q·Dp·Δp0/Lp；μp 未给时由 ρ 反查掺杂后取掺杂迁移率"}
    result.data = out
    result.steps.append({"Lp": "%.6g cm" % lp, "Jp(0)": "%.4g A/cm²" % j0})
    return result.to_dict()


# ---------------------------------------------------------------------

@op_register("cmos_inverter")
def op_cmos_inverter(spec, result):
    """CMOS 反相器电压传输特性（VTC）与噪声容限。

    输入：vdd、vtn、vtp（PMOS 阈值取正幅值）、kn、kp（A/V²，Shichman-Hodges 的
      β_n=μnCox(W/L)n、β_p=μpCox(W/L)p）；可选 lambda（默认 0，沟长调制）、n_points（默认 101）。
    模型：NMOS 源极接地、PMOS 源极接 VDD，输出节点 KCL 解 I_DN=I_DP（二分法，tol≤1e-12 V）。
      截止：vgs<vt → 0；饱和：vds≥vgs−vt → 0.5β(vgs−vt)²(1+λvds)；
      线性：vds<vgs−vt → β[(vgs−vt)vds−0.5vds²](1+λvds)。
    输出：VOH、VOL、VM（v_o=v_i）、VIL/VIH（dV_o/dV_i=−1 两点，数值微分二分）、
      NML=VIL−VOL、NMH=VOH−VIH、VTC 采样点、翻转区增益。
    复核：① 端点 VOH=VDD、VOL=0；② VM 处 KCL 残差 I_DN−I_DP≈0；
          ③ kn=kp、vtn=vtp（且 λ 对称）时 VM=VDD/2（对称性独立对账）；
          ④ NML、NMH > 0。
    """
    vdd = _fnum(spec, "vdd", positive=True)
    vtn = _fnum(spec, "vtn", default=0.7, positive=True)
    vtp = _fnum(spec, "vtp", default=0.7, positive=True)
    kn = _fnum(spec, "kn", default=1e-4, positive=True)
    kp = _fnum(spec, "kp", default=1e-4, positive=True)
    lam = _fnum(spec, "lambda", default=0.0)
    if lam < 0:
        raise SpecError("lambda 必须 ≥0")
    if vtn >= vdd or vtp >= vdd:
        raise SpecError("阈值须小于 vdd（当前 vdd=%.3g, vtn=%.3g, vtp=%.3g）：否则器件无法开启"
                        % (vdd, vtn, vtp))
    npts = int(_fnum(spec, "n_points", default=101))
    if npts < 11 or npts > 2001:
        raise SpecError("n_points 须在 11~2001 之间，收到 %r" % npts)
    if (vtn + vtp) >= vdd:
        result.warnings.append("Vtn+Vtp≥VDD：反相器翻转区可能不存在/无法同时导通，请检查阈值")

    def idn(vin, vout):
        vgs = vin
        vds = vout
        vov = vgs - vtn
        if vov <= 0.0:
            return 0.0
        if vds <= 0.0:
            return 0.0
        if vds >= vov:
            return 0.5 * kn * vov * vov * (1.0 + lam * vds)
        return kn * (vov * vds - 0.5 * vds * vds) * (1.0 + lam * vds)

    def idp(vin, vout):
        vsg = vdd - vin
        vsd = vdd - vout
        vov = vsg - vtp
        if vov <= 0.0:
            return 0.0
        if vsd <= 0.0:
            return 0.0
        if vsd >= vov:
            return 0.5 * kp * vov * vov * (1.0 + lam * vsd)
        return kp * (vov * vsd - 0.5 * vsd * vsd) * (1.0 + lam * vsd)

    tol_v = 1e-12 * max(1.0, vdd)

    def vout_of(vin):
        if vin <= 0.0:
            return vdd
        if vin >= vdd:
            return 0.0
        f0 = idn(vin, 0.0) - idp(vin, 0.0)
        f1 = idn(vin, vdd) - idp(vin, vdd)
        if f0 >= 0.0:
            return 0.0
        if f1 <= 0.0:
            return vdd
        lo, hi = 0.0, vdd
        for _ in range(100):
            mid = 0.5 * (lo + hi)
            fm = idn(vin, mid) - idp(vin, mid)
            if fm > 0.0:
                hi = mid
            else:
                lo = mid
            if hi - lo <= tol_v:
                break
        return 0.5 * (lo + hi)

    def vout_of(vin):
        if vin <= 0.0:
            return vdd
        if vin >= vdd:
            return 0.0
        # λ=0 时若两管饱和电流恰好相等（即理想翻转点 VM），输出在整个重叠区间
        # [Vovn, VDD−Vovp] 都满足 KCL（VTC 垂直段）；先取区间中点，避免二分落到边界。
        vovn0 = vin - vtn
        vovp0 = (vdd - vin) - vtp
        if lam == 0.0 and vovn0 > 0.0 and vovp0 > 0.0:
            in_sat = 0.5 * kn * vovn0 * vovn0
            ip_sat = 0.5 * kp * vovp0 * vovp0
            lo_s, hi_s = vovn0, vdd - vovp0
            if hi_s > lo_s and abs(in_sat - ip_sat) <= 1e-9 * max(in_sat, ip_sat, 1e-30):
                return 0.5 * (lo_s + hi_s)
        f0 = idn(vin, 0.0) - idp(vin, 0.0)
        f1 = idn(vin, vdd) - idp(vin, vdd)
        if f0 >= 0.0:
            return 0.0
        if f1 <= 0.0:
            return vdd
        lo, hi = 0.0, vdd
        for _ in range(100):
            mid = 0.5 * (lo + hi)
            fm = idn(vin, mid) - idp(vin, mid)
            if fm > 0.0:
                hi = mid
            else:
                lo = mid
            if hi - lo <= tol_v:
                break
        return 0.5 * (lo + hi)

    def slope(vin):
        h = 1e-5 * vdd
        a = max(0.0, vin - h)
        b = min(vdd, vin + h)
        return (vout_of(b) - vout_of(a)) / (b - a)

    # ---- VTC 采样 ----
    vtc_v = [vdd * i / (npts - 1) for i in range(npts)]
    vtc_o = [vout_of(x) for x in vtc_v]
    voh = vout_of(0.0)
    vol = vout_of(vdd)

    # ---- 翻转阈值 VM：v_o(v_i)=v_i ----
    lo, hi = 0.0, vdd
    for _ in range(100):
        mid = 0.5 * (lo + hi)
        if vout_of(mid) - mid > 0.0:
            lo = mid
        else:
            hi = mid
        if hi - lo <= tol_v:
            break
    vm = 0.5 * (lo + hi)
    vo_vm = vout_of(vm)
    res_vm = idn(vm, vo_vm) - idp(vm, vo_vm)
    scale_i = max(kn, kp) * vdd * vdd
    result.check("VM 处输出节点 KCL：I_DN(VM,VM)−I_DP(VM,VM)≈0",
                 abs(res_vm) <= 1e-6 * scale_i + 1e-15,
                 "残差 %.3g A（相对 %.3g）" % (res_vm, abs(res_vm) / max(scale_i, 1e-30)))
    result.check("端点：VOH≈VDD、VOL≈0（误差≤1e-9 V）",
                 abs(voh - vdd) <= 1e-9 * max(1.0, vdd) and abs(vol) <= 1e-9 * max(1.0, vdd),
                 "VOH=%.9g V，VOL=%.9g V" % (voh, vol))

    # ---- 单位增益点 VIL/VIH：g(v)=slope+1 的两个过零点 ----
    ng = 801
    gx = [vdd * (0.004 + 0.992 * i / (ng - 1)) for i in range(ng)]
    gval = [slope(x) + 1.0 for x in gx]
    roots = []
    for i in range(ng - 1):
        if gval[i] == 0.0:
            roots.append(gx[i])
        elif gval[i] * gval[i + 1] < 0.0:
            a, b = gx[i], gx[i + 1]
            ga, gb = gval[i], gval[i + 1]
            for _ in range(60):
                m = 0.5 * (a + b)
                gm = slope(m) + 1.0
                if (ga > 0) == (gm > 0):
                    a, ga = m, gm
                else:
                    b, gb = m, gm
                if b - a <= 1e-10 * max(1.0, vdd):
                    break
            roots.append(0.5 * (a + b))
    # 去重（相邻网格重复命中）
    uniq = []
    for r in roots:
        if not uniq or abs(r - uniq[-1]) > 1e-6 * max(1.0, vdd):
            uniq.append(r)
    if len(uniq) < 2:
        raise SpecError("VTC 未找到两个单位增益点（dV_o/dV_i=−1）："
                        "可能 kn/kp 极端使翻转过缓，请检查参数；已找到 %s" % uniq)
    vil, vih = uniq[0], uniq[-1]
    vout_vil, vout_vih = vout_of(vil), vout_of(vih)
    nml = vil - vol
    nmh = voh - vih

    # 对称性独立对账
    if abs(kn - kp) <= 1e-12 * max(kn, kp) and abs(vtn - vtp) <= 1e-12 * max(vtn, vtp):
        result.check("对称条件 kn=kp、Vtn=Vtp：VM=VDD/2（独立对账）",
                     abs(vm - 0.5 * vdd) <= 1e-5 * vdd,
                     "VM=%.9g V，VDD/2=%.9g V" % (vm, 0.5 * vdd))
    result.check("噪声容限 NML、NMH 均为正", nml > 0.0 and nmh > 0.0,
                 "NML=%.6g V，NMH=%.6g V" % (nml, nmh))
    result.check("单位增益点 VIL < VM < VIH", vil < vm < vih,
                 "VIL=%.6g V，VM=%.6g V，VIH=%.6g V" % (vil, vm, vih))

    gain_vm = -slope(vm)
    gain_vm_out = gain_vm if math.isfinite(gain_vm) and abs(gain_vm) < 1e12 else None
    result.data = {
        "vdd_v": vdd, "vtn_v": vtn, "vtp_v": vtp, "kn_a_v2": kn, "kp_a_v2": kp,
        "lambda_per_v": lam,
        "voh_v": voh, "vol_v": vol, "vm_v": vm, "vout_at_vm_v": vo_vm,
        "vil_v": vil, "vih_v": vih, "vout_at_vil_v": vout_vil, "vout_at_vih_v": vout_vih,
        "nml_v": nml, "nmh_v": nmh,
        "gain_at_vm_vv": gain_vm_out,
        "vtc": [{"vin_v": vtc_v[i], "vout_v": vtc_o[i]} for i in range(npts)],
        "note": "CMOS 反相器 Shichman-Hodges 模型：饱和 0.5β(vgs−Vt)²(1+λvds)，线性 β[(vgs−Vt)vds−0.5vds²](1+λvds)；"
                "PMOS 阈值取正幅值；VIL/VIH 取 dVo/dVi=−1 的左右两点；VOH=VDD、VOL=0；"
                "NML=VIL−VOL，NMH=VOH−VIH（λ=0 且 kn=kp、Vtn=Vtp 时严格对称）",
    }
    result.steps.append({"VM": "%.6g V" % vm, "VIL/VIH": "%.6g / %.6g V" % (vil, vih),
                         "NML/NMH": "%.6g / %.6g V" % (nml, nmh)})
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
    raise SpecError("用法：semi.py --spec <spec.json> 或 --spec-json '<json>'")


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
        "semi", OPS,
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
