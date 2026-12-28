#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""B2 专项自测（v1.4.0）：半导体物理/器件/工艺 的 14 个新 op。

裁决口径：本文件**不注册进 run_all**（保持 28/29 项出口口径不变），每批独立跑、单独交日志。
每个 op：≥1 条手算数值断言 + ≥1 条边界可读报错断言；内核 checks 必须全绿（交叉复核在内核侧）。

跑法：python test/cases/b2_cases.py     （退出码 0=全过，1=有失败）
"""

import json
import math
import os
import subprocess
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(HERE)), "scripts")

CHECKS = 0
FAILURES = []


def check(name, ok, note=""):
    global CHECKS
    CHECKS += 1
    if not ok:
        FAILURES.append(name)
    print("%-4s %-56s %s" % ("PASS" if ok else "FAIL", name, str(note)[:110]))


def run(kernel, spec):
    payload = json.dumps(spec, ensure_ascii=False)
    proc = subprocess.run([sys.executable, os.path.join(SCRIPTS, kernel + ".py"),
                           "--spec-json", payload],
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    lines = [ln for ln in (proc.stdout or "").strip().splitlines() if ln.strip()]
    if len(lines) != 1:
        return {"ok": False, "error": "stdout 不是单个 JSON（%d 行）" % len(lines)}
    try:
        return json.loads(lines[0])
    except Exception as exc:
        return {"ok": False, "error": "stdout 不是合法 JSON（%s）" % exc}


def run_ok(name, kernel, spec, verify=None, note=""):
    value = run(kernel, spec)
    if not value.get("ok"):
        check(name, False, "内核报错：%s" % str(value.get("error"))[:110])
        return value
    failed = [c for c in value.get("checks", []) if not c.get("pass")]
    if failed:
        check(name, False, "复核未过：%s" % json.dumps(failed, ensure_ascii=False)[:110])
        return value
    if verify is not None:
        try:
            verdict = verify(value.get("data") or {})
        except Exception as exc:
            check(name, False, "校验抛异常：%s" % exc)
            return value
        if isinstance(verdict, tuple):
            good, vnote = verdict
        else:
            good, vnote = bool(verdict), ""
        if not good:
            check(name, False, vnote)
            return value
        note = vnote or note
    check(name, True, note)
    return value


def run_err(name, kernel, spec, expect):
    value = run(kernel, spec)
    error = str(value.get("error"))
    check(name, value.get("ok") is False and expect in error and "\n" not in error,
          error[:110])


# ------------------------------------------------------------------ semi_physics
run_ok("conductivity：Si 300K nd=1e15 → σ=0.2085 S/cm、ρ=4.797 Ω·cm（CT 掺杂迁移率）",
       "semi", {"op": "conductivity", "material": "Si", "T": 300, "nd": 1e15, "t2": 350},
       lambda d: abs(d["sigma_s_cm"] - 0.2084722665432631) < 1e-9
       and abs(d["rho_ohm_cm"] - 4.796801112115676) < 1e-9
       and abs(d["sigma_ratio_t2_over_t"] - 0.6888866875028145) < 1e-9
       and "doping" in d["mobility_model"],
       "掺杂迁移率模型下 σ(350)/σ(300) 仍≈μn 比（内核已交叉 semiconductor op）")
run_ok("conductivity：p 型 na=1e16 → σ=0.6319 S/cm（μp≈394）",
       "semi", {"op": "conductivity", "material": "Si", "T": 300, "na": 1e16},
       lambda d: abs(d["sigma_s_cm"] - 0.6319032106593119) < 1e-9)
run_ok("conductivity：na=nd=0 本征 Si → σ≈4.398e-6 S/cm（ni=1.5e10）",
       "semi", {"op": "conductivity", "material": "Si", "T": 300},
       lambda d: abs(d["sigma_s_cm"] - 4.39797486033e-06) < 1e-12 and d["type"] == "本征")
run_err("conductivity：负掺杂给可读错误", "semi",
        {"op": "conductivity", "material": "Si", "T": 300, "nd": -1}, "必须 ≥ 0")
run_err("conductivity：材料无载流子数据", "semi",
        {"op": "conductivity", "material": "Cu", "T": 300, "nd": 1e15}, "没有能带")

run_ok("diffusion_current：线性 n:1e16→1e15/1µm → J=−503.25 A/cm²",
       "semi", {"op": "diffusion_current", "kind": "n", "material": "Si", "T": 300,
                "profile": "linear", "n1": 1e16, "n2": 1e15, "dx_cm": 1e-4},
       lambda d: abs(d["j_diff_a_cm2"] + 503.2465605000001) < 1e-6
       and abs(d["d_cm2_s"] - 34.900199711687975) < 1e-9,
       "D=μn·kT/q=34.90 cm²/s（爱因斯坦）")
run_ok("diffusion_current：指数剖面内置电场平衡 J=0",
       "semi", {"op": "diffusion_current", "kind": "n", "material": "Si", "T": 300,
                "profile": "exponential", "n1": 1e16, "n2": 1e15, "dx_cm": 1e-4},
       lambda d: abs(d["j_total_at_ebi_a_cm2"]) < 1e-9
       and abs(d["e_bi_v_cm"] - 595.2642933233171) < 1e-6,
       "E_bi=−(kT/q)·k 时漂移+扩散解析为零")
run_err("diffusion_current：无梯度输入", "semi",
        {"op": "diffusion_current", "kind": "n", "material": "Si", "T": 300},
        "需要浓度梯度")

_v = run_ok("diffusion_current：线性最小输入 → ≥2 checks 全过（返单回归）",
            "semi", {"op": "diffusion_current", "kind": "n", "material": "Si", "T": 300,
                     "profile": "linear", "n1": 1e16, "n2": 1e15, "dx_cm": 1e-4},
            lambda d: abs(d["j_diff_a_cm2"] + 503.2465605000001) < 1e-6,
            "爱因斯坦回代 + 零净电流场平衡（独立路径）")
check("  └ 且含零净电流场平衡 check（E=−(kT/q)·(1/n)·dn/dx 时漂移+扩散=0）",
      _v.get("ok") and len(_v.get("checks", [])) >= 2
      and any("零净电流场平衡" in c["name"] and c["pass"] for c in _v.get("checks", [])))

run_ok("diffusion_current：题面 mun=1000 覆盖并改变 J（不再忽略迁移率）",
       "semi", {"op": "diffusion_current", "kind": "n", "material": "Si", "T": 300,
                "profile": "linear", "n1": 1e16, "n2": 1e15, "dx_cm": 1e-4,
                "mun": 1000, "mobility_model": "constant"},
       lambda d: abs(d["mu_cm2_vs"] - 1000.0) < 1e-9
       and abs(d["j_diff_a_cm2"] + 372.77523) < 1e-4,
       "D=μ·kT/q=25.852；J=qD·grad=-372.775 A/cm²")

run_ok("lifetime：tn=1µs、s=100、w=0.05cm → τeff=9.96e-7s、L=54.59µm（Si 掺杂迁移率）",
       "semi", {"op": "lifetime", "kind": "n", "material": "Si", "T": 300, "na": 1e16,
                "tn": 1e-6, "s_surf": 100, "w_cm": 0.05},
       lambda d: abs(d["tau_eff_s"] - 9.9601593625498e-07) < 1e-13
       and abs(d["mu_cm2_vs"] - 1157.1485036848205) < 1e-6
       and abs(d["l_diff_um"] - 54.58518222502569) < 1e-6
       and d.get("mobility_applied") == "doping:Si_Caughey-Thomas(net)",
       "μ(net=1e16)=1157.15 cm²/V·s，L=√(D·τeff)（内核已交叉 diffusion_current 的 D）")
run_ok("lifetime：题面 mun=1000 + mobility_model=constant 覆盖生效",
       "semi", {"op": "lifetime", "kind": "n", "material": "Si", "T": 300, "na": 1e16,
                "tn": 1e-6, "mun": 1000, "mobility_model": "constant"},
       lambda d: abs(d["mu_cm2_vs"] - 1000.0) < 1e-9
       and abs(d["l_diff_um"] - 50.84486187063107) < 1e-6
       and d.get("mobility_applied") == "constant",
       "D=μ·kT/q=25.852 cm²/s，L=50.8449 µm（题面迁移率不再被忽略）")
run_err("lifetime：kind 非法", "semi",
        {"op": "lifetime", "kind": "x", "tn": 1e-6, "na": 1e16}, "只支持 n / p")

run_ok("fermi_temperature：nd=1e16 → ni=1.5e10、EF−Ei=0.3467 eV、T_i=627.96 K",
       "semi", {"op": "fermi_temperature", "material": "Si", "nd": 1e16, "T": 300,
                "t2": 400},
       lambda d: abs(d["ni_cm3"] - 1.5e10) < 1e-3
       and abs(d["ef_minus_ei_ev"] - 0.3466764921058292) < 1e-9
       and abs(d["t_intrinsic_k"] - 627.9578619979109) < 1e-3
       and abs(d["ef_minus_ei_t2_ev"] - 0.2461564469574035) < 1e-9
       and d["ef_minus_ei_t2_ev"] < d["ef_minus_ei_ev"],
       "Si 刘恩科 ni 锚定 1.5e10；T↑ → EF−Ei 向 Ei 回移（内核已交叉 fermi_dirac）")
run_ok("fermi_temperature：题面 ni_cm3=1e10 覆盖主温度点并进入 EF−Ei",
       "semi", {"op": "fermi_temperature", "material": "Si", "nd": 1e16, "T": 300,
                "ni_cm3": 1e10},
       lambda d: abs(d["ni_cm3"] - 1e10) < 1e-3
       and abs(d["ef_minus_ei_ev"] - 0.3571585759940161) < 1e-9
       and d.get("ni_source") == "题面 ni_cm3",
       "EF−Ei=kT·ln(n0/ni) 随题面 ni 变化（不再被忽略）")
run_err("fermi_temperature：本征样品", "semi",
        {"op": "fermi_temperature", "material": "Si", "T": 300}, "至少一个非零")

# ------------------------------------------------------------------ device
run_ok("gummel：ne=1e19/we=1µm、nb=1e17/wb=0.5µm → ni=1.5e10、β=2747.42",
       "semi", {"op": "gummel", "ne": 1e19, "we_um": 1.0, "nb": 1e17, "wb_um": 0.5,
                "material": "Si", "T": 300, "area_cm2": 1e-4, "vbe": 0.7},
       lambda d: abs(d["ni_cm3"] - 1.5e10) < 1e-3
       and abs(d["beta_max"] - 2747.4180535557516) < 1e-6
       and abs(d["ic_a"] - 0.008343772701031404) < 1e-9
       and abs(d["ib_a"] - 3.0369505253242267e-06) < 1e-12,
       "IC/IB 两电流路径比值=β（内核互检）")
run_err("gummel：缺基区宽度", "semi",
        {"op": "gummel", "ne": 1e19, "nb": 1e17, "we_um": 1.0}, "需要 we")

_v = run_ok("gummel：最小输入（无 vbe/area）→ ≥2 checks 全过（返单回归）",
            "semi", {"op": "gummel", "ne": 1e19, "we_um": 1.0, "nb": 1e17,
                     "wb_um": 0.5, "material": "Si", "T": 300},
            lambda d: abs(d["beta_max"] - 2747.4180535557516) < 1e-6,
            "参考偏置 VBE=0.7V、A=1cm² 声明口径")
check("  └ 且含 bjt_iv 交叉（β 代入 Ic=β·Ib 模型）",
      _v.get("ok") and len(_v.get("checks", [])) >= 2
      and any("bjt_iv" in c["name"] and c["pass"] for c in _v.get("checks", [])))

run_ok("early_voltage：两点 (1V,1.05mA)/(5V,1.13mA) → VA=51.5V、ro=45575Ω",
       "semi", {"op": "early_voltage", "mode": "two_point", "vce1": 1, "ic1": 1.05e-3,
                "vce2": 5, "ic2": 1.13e-3, "ic_a": 1.13e-3},
       lambda d: abs(d["va_v"] - 51.5) < 1e-9
       and abs(d["vce_intercept_v"] + 51.5) < 1e-9
       and abs(d["ro_ohm"] - 45575.22123893806) < 1e-6,
       "截距=−VA 两路径（内核已与 clm 互检 ro）")
run_err("early_voltage：VCE 逆序", "semi",
        {"op": "early_voltage", "mode": "two_point", "vce1": 5, "ic1": 1e-3,
         "vce2": 1, "ic2": 1.1e-3}, "vce2 > vce1")

_v = run_ok("early_voltage：只给两点（无 ic_a）→ 0 失败项、ro=VA/ic0=50000Ω（返单回归）",
            "semi", {"op": "early_voltage", "mode": "two_point", "vce1": 1,
                     "ic1": 1.05e-3, "vce2": 5, "ic2": 1.13e-3},
            lambda d: abs(d["va_v"] - 51.5) < 1e-9
            and abs(d["ic0_a"] - 1.03e-3) < 1e-12
            and abs(d["ro_ohm"] - 50000.0) < 1e-6
            and "ro_source" in d and "ic_a" not in d,
            "缺省 ic_a 用外推 Ic0 代入（ro=VA/Ic0=1/斜率，精确微分口径）")
check("  └ 且 clm 交叉照常在列、无 warning（返单要求：不生成失败项/不写警告）",
      _v.get("ok") and any("clm" in c["name"] for c in _v.get("checks", []))
      and not _v.get("warnings"))
_v = run_ok("early_voltage：wb_mod 无 ic_a → 静默跳过交叉（无失败项、无警告）（返单回归）",
            "semi", {"op": "early_voltage", "mode": "wb_mod", "wb_um": 0.5,
                     "dwb_dvce_nm_v": 9.7},
            lambda d: abs(d["va_v"] - 51.546) < 1e-2 and "ro_ohm" not in d,
            "无工作点电流可交叉：不生成 check、不写 warning")
check("  └ 且确实无 clm check、无 warning",
      _v.get("ok") and not any("clm" in c["name"] for c in _v.get("checks", []))
      and not _v.get("warnings"))

run_ok("clm：λ=0.02,kn=1e-3,WL=10,Vov=0.3,VDS=2 → ro=1.0684e5 Ω",
       "semi", {"op": "clm", "lambda": 0.02, "kn": 1e-3, "wl": 10, "vov": 0.3, "vds": 2},
       lambda d: abs(d["id0_a"] - 4.5e-4) < 1e-12
       and abs(d["id_a"] - 4.68e-4) < 1e-9
       and abs(d["ro_ohm"] - 106837.60683760683) < 1e-6
       and abs(d["ro_exact_ohm"] - 111111.11111111111) < 1e-6,
       "ro_exact/ro=1+λ·VDS（内核已与 early_voltage 互检）")
run_err("clm：λ 非正", "semi",
        {"op": "clm", "lambda": -0.02, "id_a": 1e-4}, "必须 > 0")

run_ok("dibl：Vth 0.42→0.40 over 1.7V → η=11.765 mV/V",
       "semi", {"op": "dibl", "vth_vds1": 0.42, "vth_vds2": 0.40, "vds1": 0.1,
                "vds2": 1.8, "s_mv_dec": 80, "id1": 1e-9, "id2": 1.778e-9,
                "vth_long_v": 0.45},
       lambda d: abs(d["eta_mv_per_v"] - 11.764705882352919) < 1e-6
       and abs(d["dvth_v"] + 0.02) < 1e-12
       and abs(d["rolloff_v"] + 0.03) < 1e-12,
       "电压式/亚阈电流式两模式 η 互检（内核）")
run_err("dibl：VDS 逆序", "semi",
        {"op": "dibl", "vds1": 1.8, "vds2": 0.1, "vth_vds1": 0.4,
         "vth_vds2": 0.42}, "vds2 > vds1")

_v = run_ok("dibl：仅 vth 模式（反壳 A 组）→ ≥2 checks 全过（返单回归）",
            "semi", {"op": "dibl", "vth_vds1": 0.42, "vth_vds2": 0.40,
                     "vds1": 0.1, "vds2": 1.8},
            lambda d: abs(d["eta_mv_per_v"] - 11.764705882352919) < 1e-6,
            "η 回代 + mos_op 趋势交叉")
check("  └ 且含 mos_op 趋势交叉（Vth 降 → 同 Vgs 下 ID 升）",
      _v.get("ok") and len(_v.get("checks", [])) >= 2
      and any("mos_op" in c["name"] and c["pass"] for c in _v.get("checks", [])))
_v = run_ok("dibl：仅电流模式 → ≥2 checks 全过（返单回归）",
            "semi", {"op": "dibl", "s_mv_dec": 80, "id1": 1e-9, "id2": 1.778e-9,
                     "vds1": 0.1, "vds2": 1.8},
            lambda d: abs(d["eta_mv_per_v"] - 0.08 * math.log10(1.778) / 1.7 * 1e3) < 1e-9
            and abs(d["dvth_v"] + 0.08 * math.log10(1.778)) < 1e-12,
            "η=0.08·log10(1.778)/1.7=11.7614 mV/V（电流模式独立手算值）")
check("  └ 且含摆幅口径 check（S 代入库亚阈模型 → 每降 S 恰好 ÷10）",
      _v.get("ok") and len(_v.get("checks", [])) >= 2
      and any("亚阈摆幅口径" in c["name"] and c["pass"] for c in _v.get("checks", [])))

run_ok("mos_cv：tox=10nm、na=1e16 → Cox=3.453e-7、Cmin/Cox=0.0884",
       "semi", {"op": "mos_cv", "tox_nm": 10, "na": 1e16, "vfb": -0.9, "n_points": 41},
       lambda d: abs(d["cox_f_cm2"] - 3.453133246992001e-07) < 1e-12
       and abs(d["c_min_over_cox"] - 0.09106467569393922) < 1e-6
       and abs(d["wd_max_um"] - 0.29943619215015377) < 1e-9
       and abs(d["vth_v"] + 0.06771531633700578) < 1e-9,
       "与 mos_cap 交叉 Cox/Vth/C_HF_min（内核）")
run_ok("mos_cv：pmos 镜像 → Vth 幅值一致、曲线 Cmin 比一致",
       "semi", {"op": "mos_cv", "tox_nm": 10, "nd": 1e16, "vfb": 0.9,
                "polarity": "pmos", "n_points": 21},
       lambda d: abs(d["vth_v"] - 0.06771531633700578) < 1e-9
       and abs(d["c_min_over_cox"] - 0.09106467569393922) < 1e-6)
run_err("mos_cv：缺 vfb", "semi",
        {"op": "mos_cv", "tox_nm": 10, "na": 1e16}, "vfb")

# ------------------------------------------------------------------ process
run_ok("epitaxy：1µm/min×10min + 埋层外扩散 → h=10µm、x_tr=0.0738µm",
       "process", {"op": "epitaxy", "rate_um_min": 1.0, "t_min": 10, "n_s": 1e19,
                   "n_epi": 1e15, "d_cm2_s": 3e-15, "t_diff_min": 10},
       lambda d: abs(d["thickness_um"] - 10.0) < 1e-9
       and abs(d["x_tr_um"] - 0.07381879084341889) < 1e-6
       and abs(d["dose_out_cm2"] - 15138795132120.96) < 1e4,
       "剂量解析=N_s·2√(Dt)/√π（内核两路径互检）")
run_err("epitaxy：n_s ≤ n_epi 无过渡区", "process",
        {"op": "epitaxy", "rate_um_min": 1.0, "t_min": 10, "n_s": 1e15, "n_epi": 2e15,
         "d_cm2_s": 3e-15}, "必须大于")

_v = run_ok("epitaxy：最小输入（rate+t_min）→ ≥2 checks 全过（返单回归）",
            "process", {"op": "epitaxy", "rate_um_min": 1.0, "t_min": 10},
            lambda d: abs(d["thickness_um"] - 10.0) < 1e-9,
            "厚度回代 + cmos_flow 引擎交叉（标定锚点声明）")
check("  └ 且含 cmos_flow 交叉（Arrhenius D(T) 同式，≤1e-9）",
      _v.get("ok") and len(_v.get("checks", [])) >= 2
      and any("cmos_flow" in c["name"] and "标定锚点" in c["name"] and c["pass"]
              for c in _v.get("checks", [])))

run_ok("ald：gpc_max=0.12、dose=2×sat、500 cyc → θ=2/3、t=40nm",
       "process", {"op": "ald", "gpc_max_nm": 0.12, "dose": 2.0, "sat_dose": 1.0,
                   "cycles": 500},
       lambda d: abs(d["theta"] - 0.6666666666666666) < 1e-9
       and abs(d["gpc_nm"] - 0.08) < 1e-9
       and abs(d["thickness_nm"] - 40.0) < 1e-6,
       "gpc=gpc_max·θ（内核互检）+θ(d_sat)=0.5 锚点")
run_err("ald：cycles=0", "process",
        {"op": "ald", "cycles": 0, "gpc_nm": 0.11}, "必须 > 0")

run_ok("metallization：Cu 100µm/100nm/300nm+barrier5 → R=63.70Ω、寿命比 0.0394",
       "process", {"op": "metallization", "length_um": 100, "width_nm": 100,
                   "thickness_nm": 300, "spacing_nm": 100, "barrier_nm": 5,
                   "j_ma_cm2": 1.0, "t_c": 105},
       lambda d: abs(d["r_line_ohm"] - 63.703703703703674) < 1e-6
       and abs(d["c_f"] - 3.54167512512e-15) < 1e-27
       and abs(d["mttf_ratio"] - 0.03944486471287987) < 1e-9,
       "R/C 与 semi:parasitic 交叉、Black 两路径（内核）")
run_ok("metallization：无 barrier → R=57.33Ω（与 parasitic 逐位一致）",
       "process", {"op": "metallization", "length_um": 100, "width_nm": 100,
                   "thickness_nm": 300, "spacing_nm": 100},
       lambda d: abs(d["r_line_ohm"] - 57.333333333333314) < 1e-6)
run_err("metallization：阻挡层吃光导线", "process",
        {"op": "metallization", "length_um": 100, "width_nm": 100, "thickness_nm": 300,
         "spacing_nm": 100, "barrier_nm": 60}, "吃光")

run_ok("cmos_flow：nwell → 7 张掩模、t_eq@1000°C=5657.6min",
       "process", {"op": "cmos_flow", "variant": "nwell"},
       lambda d: d["mask_count"] == 7
       and abs(d["t_eq_min"] - 5657.605961343351) < 1e-3
       and d["hottest_t_c"] == 1150.0,
       "ΣD·t 与 thermal_budget 交叉（内核）")
run_ok("cmos_flow：twinwell → 8 张掩模（多 p 阱）",
       "process", {"op": "cmos_flow", "variant": "twinwell"},
       lambda d: d["mask_count"] == 8 and len(d["mask_list"]) == 8)
run_err("cmos_flow：variant 非法", "process",
        {"op": "cmos_flow", "variant": "bulk"}, "只支持 nwell / twinwell")

run_ok("mask：193nm/NA1.35 → R=87.21nm、DOF=52.95nm、σ=2.5nm、掩模 7+4=11",
       "process", {"op": "mask", "wavelength_nm": 193, "na": 1.35, "feature_nm": 45,
                   "sigma_a_nm": 2.0, "sigma_b_nm": 1.5, "overlay_layers": 3,
                   "variant": "nwell", "n_metal": 3},
       lambda d: abs(d["resolution_nm"] - 87.2074074074074) < 1e-6
       and abs(d["dof_nm"] - 52.94924554183813) < 1e-6
       and abs(d["sigma_total_nm"] - 2.5) < 1e-12
       and d["mask_count_base"] == 7 and d["mask_count_total"] == 11
       and abs(d["k1_effective"] - 45 * 1.35 / 193) < 1e-12
       and d["printable"] is False,
       "R/DOF 与 litho 交叉、掩模数与 cmos_flow 交叉（内核）；k1_eff=0.3148/printable=false（返单新增字段）")
run_err("mask：缺 feature_nm", "process",
        {"op": "mask", "wavelength_nm": 193, "na": 1.35}, "feature_nm")

# ------------------------------------------------------------------
print("=" * 70)
print("B2 专项自测（14 op）：共 %d 项检查，失败 %d 项" % (CHECKS, len(FAILURES)))
for f in FAILURES:
    print("  失败：%s" % f)
sys.exit(1 if FAILURES else 0)
