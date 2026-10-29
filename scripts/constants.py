# -*- coding: utf-8 -*-
"""微电子领域常数库（M1-A）：物理常数 + 半导体材料参数表 + 温度修正 + 自检。

为什么要有这个文件
------------------
强化路线（docs/课程覆盖与强化路线.md §二）指出的根本缺口：工具不"知道"自己在算半导体——
学生手输常数（ni 写 1e10 还是 6.67e9；1e-19 误写成 1e-9），复核照样 PASS。
本模块把领域常识做成**版本固定、离线可审计的数据**，并给 ni 配一条独立的复核路径
（由本征电阻率与迁移率反推，与浓度公式互检）。

常数与公式出处（供 solve_math 的 check/说明引用）
------------------------------------------------
* 物理常数：CODATA 2018 recommended values（NIST Special Publication 961）。
  其中 q、k、h、c、NA 为 2019 年 SI 定义**精确值**；eps0、mu0、hbar、m0 为 2018 采集值。
* Varshni 公式 Eg(T) = Eg(0) − αT²/(T + β)：
  Y. P. Varshni, "Temperature dependence of the energy gap in semiconductors",
  Physica 34, 149–154 (1967)。Si/Ge/GaAs 的 (Eg0, α, β) 取该文献的通行引用值。
* Nc/Nv/μn/μp(300 K)/本征电阻率/击穿场强：Sze & Ng, *Physics of Semiconductor Devices*,
  3rd ed., Wiley, Ch.1（Semiconductor Fundamentals）与刘恩科等《半导体物理学》
  （国防工业出版社）的通行教材值。两套教材口径略有差异（ni 在 6.7e9 ~ 1.5e10 cm⁻³ 之间），
  因此 ni 双路径对照的阈值取 ×3，并在 note 里明说。
* 迁移率温度幂律 μ(T) = μ(300)·(T/300)^n：低掺杂经验近似；Si 取 n = −2.42（电子）/
  −2.20（空穴），其余材料默认 −2.0（粗近似，已在 meta 中声明）。
* ni(T) = sqrt(Nc(T)·Nv(T))·exp(−Eg(T)/(2kT))：半导体物理标准公式（同上教材）。

接口（供 scripts/symbolic.py 调用）
----------------------------------
* ``resolve_constant_callables()``：**无条件**可注入 evaluate 表达式的名字——只含
  带材料后缀的名字（ni_Si(T)、Eg_GaAs(T)、rho_Cu、epsr_SiO2…）。名字足够特定，
  不会抢占学生常用的单字母变量（力学分布载荷 q、弹性模量 E 等）。
* ``resolve_constants_field(raw)``：solve_math spec 的 ``constants`` 字段（**显式 opt-in**）。
  注入裸物理常数（q/k/h/…）与所选材料的裸别名（ni/Eg/Nc/…），并返回来源说明与自检行。
* ``guard_bare_calls(text, env)``：把 ni_Si 裸写（不带括号）拦下来，给可读报错。
* ``materials_in_text(text)`` / ``meta_for_materials(keys)``：provenance 说明。

设计红线
--------
* 不联网、不引入任何新依赖（纯 Python 标准库）。
* 不给 ``constants`` 字段时，**不**改变 evaluate 的任何既有行为（q 在力学题里是分布载荷，
  绝不能被元电荷抢占——所以裸物理常数只在显式 opt-in 后生效）。
"""

import math
import re

# ---------------------------------------------------------------------------
# 物理常数（CODATA 2018；q/k/h/c/NA 为 SI 定义精确值）
# ---------------------------------------------------------------------------
PHYS = {
    "q": 1.602176634e-19,       # 元电荷，C（精确）
    "k": 1.380649e-23,          # 玻尔兹曼常数，J/K（精确）
    "h": 6.62607015e-34,        # 普朗克常数，J·s（精确）
    "hbar": 1.054571817e-34,    # 约化普朗克常数，J·s（2018 采集值）
    "c": 2.99792458e8,          # 真空光速，m/s（精确）
    "eps0": 8.8541878128e-12,   # 真空介电常数，F/m（2018 采集值）
    "mu0": 1.25663706212e-6,    # 真空磁导率，N/A²（2018 采集值）
    "m0": 9.1093837015e-31,     # 电子静止质量，kg（2018 采集值）
    "NA": 6.02214076e23,        # 阿伏伽德罗常数，1/mol（精确）
}

# ---------------------------------------------------------------------------
# 材料参数表（300 K 标称值）
# band=False 表示无载流子浓度/迁移率概念（绝缘体、金属）。
# rho 单位 Ω·cm（半导体=本征电阻率，金属=300 K 直流电阻率）；ebd 单位 V/cm。
# 300 K 表值与 Varshni 参数的一致性由 self_check_rows 兜底（|ΔEg| ≤ 0.02 eV）。
# ---------------------------------------------------------------------------
MATERIALS = {
    "Si": {
        "zh": "硅", "epsr": 11.7, "eg300": 1.12,
        "varshni": (1.17, 4.73e-4, 636.0),
        "nc300": 2.8e19, "nv300": 1.04e19,
        "mun300": 1350.0, "mup300": 480.0,
        "mun_exp": -2.42, "mup_exp": -2.20,
        "rho": 2.3e5, "ebd": 3.0e5, "band": True,
    },
    "Ge": {
        "zh": "锗", "epsr": 16.0, "eg300": 0.66,
        "varshni": (0.7437, 4.774e-4, 235.0),
        "nc300": 1.04e19, "nv300": 6.0e18,
        "mun300": 3900.0, "mup300": 1900.0,
        "mun_exp": -2.0, "mup_exp": -2.0,
        "rho": 47.0, "ebd": 1.0e5, "band": True,
    },
    "GaAs": {
        "zh": "砷化镓", "epsr": 12.9, "eg300": 1.42,
        "varshni": (1.519, 5.405e-4, 204.0),
        "nc300": 4.7e17, "nv300": 7.0e18,
        "mun300": 8500.0, "mup300": 400.0,
        "mun_exp": -2.0, "mup_exp": -2.0,
        "rho": None, "ebd": 4.0e5, "band": True,
    },
    "SiO2": {"zh": "二氧化硅", "epsr": 3.9, "eg300": 8.9, "rho": None,
             "ebd": 1.0e7, "band": False},
    "Si3N4": {"zh": "氮化硅", "epsr": 7.5, "eg300": 5.0, "rho": None,
              "ebd": 1.0e7, "band": False},
    "Al": {"zh": "铝", "epsr": None, "eg300": None, "rho": 2.74e-6,
           "ebd": None, "band": False},
    "Cu": {"zh": "铜", "epsr": None, "eg300": None, "rho": 1.72e-6,
           "ebd": None, "band": False},
    "Au": {"zh": "金", "epsr": None, "eg300": None, "rho": 2.44e-6,
           "ebd": None, "band": False},
}

_ALIASES = {
    "si": "Si", "硅": "Si",
    "ge": "Ge", "锗": "Ge",
    "gaas": "GaAs", "砷化镓": "GaAs",
    "sio2": "SiO2", "二氧化硅": "SiO2",
    "si3n4": "Si3N4", "氮化硅": "Si3N4",
    "al": "Al", "铝": "Al",
    "cu": "Cu", "铜": "Cu",
    "au": "Au", "金": "Au",
}

# 带材料后缀的量名前缀（供 materials_in_text 与守卫用）
_SCALAR_PREFIXES = ("epsr", "rho", "ebd")
_FN_PREFIXES = ("ni", "Eg", "Nc", "Nv", "mun", "mup")
_T_MIN, _T_MAX = 1.0, 3000.0


# ---------------------------------------------------------------------------
# 温度修正公式
# ---------------------------------------------------------------------------
def _eg_varshni(mat, T):
    """Varshni：Eg(T) = Eg0 − αT²/(T+β)（Varshni, Physica 34, 149 (1967)）。"""
    eg0, alpha, beta = mat["varshni"]
    return eg0 - alpha * T * T / (T + beta)


def _nc_T(mat, T):
    """Nc(T) = Nc(300)·(T/300)^{3/2}（有效质量态密度温度近似，出处见模块 docstring）。"""
    return mat["nc300"] * (T / 300.0) ** 1.5


def _nv_T(mat, T):
    return mat["nv300"] * (T / 300.0) ** 1.5


def _mun_T(mat, T):
    return mat["mun300"] * (T / 300.0) ** mat["mun_exp"]


def _mup_T(mat, T):
    return mat["mup300"] * (T / 300.0) ** mat["mup_exp"]


def _ni_T(mat, T):
    """ni(T) = sqrt(Nc·Nv)·exp(−Eg/(2kT))，单位 cm^-3（本表内部自洽的主公式）。"""
    eg = _eg_varshni(mat, T)
    kt_ev = PHYS["k"] * T / PHYS["q"]  # kT 的数值（单位 eV 时与伏特同值）
    return math.sqrt(_nc_T(mat, T) * _nv_T(mat, T)) * math.exp(-eg / (2.0 * kt_ev))


def kT_volt(T):
    """kT/q，单位 V（数值上等于以 eV 计的 kT）。T=300 K → 0.025852 V。"""
    return PHYS["k"] * T / PHYS["q"]


def ni_from_rho(mat):
    """独立路径：由本征电阻率反推 ni = 1/(q·ρ·(μn+μp))（ρ、μ 是**测得的**独立输入）。"""
    return 1.0 / (PHYS["q"] * mat["rho"] * (mat["mun300"] + mat["mup300"]))


# ---------------------------------------------------------------------------
# 名字注入
# ---------------------------------------------------------------------------
def _undefined(kind, key):
    mat = MATERIALS[key]
    return lambda *args: (_ for _ in ()).throw(
        ValueError("%s（%s）没有 %s 的定义；请改用该材料可用的量（%s）"
                   % (key, mat["zh"], kind, _available_summary(key))))


def _available_summary(key):
    mat = MATERIALS[key]
    parts = []
    if mat.get("epsr") is not None:
        parts.append("epsr_%s" % key)
    if mat.get("rho") is not None:
        parts.append("rho_%s" % key)
    if mat.get("ebd") is not None:
        parts.append("ebd_%s" % key)
    if mat.get("band"):
        parts += ["ni_%s(T)" % key, "Eg_%s(T)" % key, "Nc_%s(T)" % key,
                  "Nv_%s(T)" % key, "mun_%s(T)" % key, "mup_%s(T)" % key]
    return "、".join(parts) or "（无）"


def _make_fn(key, kind):
    """生成 ni_Si(T) 这类函数：带 band 数据走公式；没有定义的给可读中文错误。"""
    mat = MATERIALS[key]
    if kind == "ni" and mat["band"]:
        return lambda T=300.0: _ni_T(mat, float(T))
    if kind == "Eg" and mat["band"]:
        return lambda T=300.0: _eg_varshni(mat, float(T))
    if kind == "Nc" and mat["band"]:
        return lambda T=300.0: _nc_T(mat, float(T))
    if kind == "Nv" and mat["band"]:
        return lambda T=300.0: _nv_T(mat, float(T))
    if kind == "mun" and mat["band"]:
        return lambda T=300.0: _mun_T(mat, float(T))
    if kind == "mup" and mat["band"]:
        return lambda T=300.0: _mup_T(mat, float(T))
    return _undefined(kind, key)


def resolve_constant_callables():
    """无条件注入的名字：**只含带材料后缀**的名字（ni_Si(T)、rho_Cu、epsr_SiO2…）。

    刻意不含裸 q/k/h——力学题里 q 是分布载荷、E 是弹性模量，裸常数只在显式给出
    constants 字段时才注入（见 resolve_constants_field）。
    """
    extras = {}
    for key in MATERIALS:
        for prefix in _FN_PREFIXES:
            extras["%s_%s" % (prefix, key)] = _make_fn(key, prefix)
        for prefix in _SCALAR_PREFIXES:
            value = MATERIALS[key].get(prefix)
            if value is not None:
                extras["%s_%s" % (prefix, key)] = float(value)
            else:
                extras["%s_%s" % (prefix, key)] = _undefined(prefix, key)
    return extras


def normalize_material(raw):
    """材料名归一（大小写/中英文别名）；不认识就给可读错误并列出可用材料。"""
    key = str(raw).strip()
    lowered = key.lower()
    if key in MATERIALS:
        return key
    if lowered in _ALIASES:
        return _ALIASES[lowered]
    if key in _ALIASES:
        return _ALIASES[key]
    raise ValueError("不认识的材料 %r；可用：%s（支持中文别名，如 \"硅\"）"
                     % (raw, "、".join(MATERIALS)))


def _validate_T(raw_T):
    try:
        T = float(raw_T)
    except (TypeError, ValueError):
        raise ValueError("constants.T 必须是数值（开尔文），当前 %r" % (raw_T,))
    if not math.isfinite(T) or not (_T_MIN <= T <= _T_MAX):
        raise ValueError("constants.T 必须是 %.0f~%.0f K 的有限数值（当前 %r）；"
                         "0 K 或负温没有经典统计意义" % (_T_MIN, _T_MAX, raw_T))
    return T


def self_check_rows(key, T):
    """对所选材料做独立自检，返回 (名称, 是否通过, 说明) 行。

    * ε0·μ0·c² = 1：三个**独立测得**的常数的单位自洽（eps0/mu0 并非由 c 定义）。
    * Eg：Varshni(300 K) 对 300 K 表值，|Δ| ≤ 0.02 eV。
    * ni 双路径：浓度公式 vs 本征电阻率反推，阈值 ×3（教材 Nc/Nv/Eg 实验口径差）。
      只对有可信本征电阻率的材料（Si/Ge）启用；GaAs 的"半绝缘"ρ 是掺杂补偿的结果，
      不能当本征浓度输入，因此跳过并在说明里写明。
    """
    rows = []
    product = PHYS["eps0"] * PHYS["mu0"] * PHYS["c"] ** 2
    dev = abs(product - 1.0)
    rows.append(("常数自洽 ε0·μ0·c² = 1（相对偏差 ≤ 1e-9）", dev <= 1e-9,
                 "ε0μ0c² = %.12g（相对偏差 %.2g）" % (product, dev)))
    mat = MATERIALS[key]
    if not mat["band"]:
        return rows
    eg300 = _eg_varshni(mat, 300.0)
    delta = abs(eg300 - mat["eg300"])
    rows.append(("Eg(T) Varshni 与 300 K 表值一致（|Δ| ≤ 0.02 eV）", delta <= 0.02,
                 "Varshni(300 K) = %.4g eV vs 表值 %.4g eV（Δ = %.4g）"
                 % (eg300, mat["eg300"], delta)))
    if mat["rho"]:
        ni_formula = _ni_T(mat, T)
        ni_rho = ni_from_rho(mat)
        ratio = max(ni_formula, ni_rho) / max(min(ni_formula, ni_rho), 1e-300)
        rows.append(("ni 双路径对照（浓度公式 vs 本征电阻率反推，阈值 ×3）", ratio <= 3.0,
                     "公式法 %.4g cm^-3 vs ρ 法 %.4g cm^-3，比值 %.2f"
                     "（阈值 3：教材 Nc/Nv/Eg 实验口径差；超阈则本结果不可用）"
                     % (ni_formula, ni_rho, ratio)))
    else:
        rows.append(("ni 双路径对照（不适用）", True,
                     "%s 无可信本征电阻率（半绝缘口径是掺杂补偿的结果），跳过该复核" % key))
    return rows


def _meta_lines(key, T):
    mat = MATERIALS[key]
    lines = ["物理常数：CODATA-2018（NIST SP 961；q/k/h/c/NA 为 SI 定义精确值）"]
    if not mat["band"]:
        parts = ["材料 %s（%s）：" % (key, mat["zh"])]
        if mat.get("epsr") is not None:
            parts.append("epsr=%g" % mat["epsr"])
        if mat.get("rho") is not None:
            parts.append("rho=%g Ω·cm（300 K）" % mat["rho"])
        if mat.get("eg300") is not None:
            parts.append("Eg(300 K)=%g eV" % mat["eg300"])
        parts.append("300 K 表值取 Sze & Ng PSoD 3e Ch.1 与刘恩科《半导体物理学》通行值")
        lines.append("；".join(parts))
        return lines
    eg0, alpha, beta = mat["varshni"]
    lines.append(
        "材料 %s（%s）@ %.0f K：Eg(T) 用 Varshni（Eg0=%.4g eV, α=%.3g eV/K, β=%.0f K；"
        "Varshni, Physica 34, 149 (1967)），Eg(300 K)=%.4g eV；"
        "Nc/Nv 按 (T/300)^{3/2} 缩放（300 K：%.3g / %.3g cm^-3）；"
        "μ(T) 幂律 T^%.2f / T^%.2f（300 K：μn=%.0f / μp=%.0f cm²/V·s）；"
        "ni = √(Nc·Nv)·exp(−Eg/2kT)。参数出处：Sze & Ng PSoD 3e Ch.1 与"
        "刘恩科《半导体物理学》通行值（教材间口径差已由 ni 双路径对照兜底）"
        % (key, mat["zh"], T, eg0, alpha, beta, _eg_varshni(mat, 300.0),
           mat["nc300"], mat["nv300"], mat["mun_exp"], mat["mup_exp"],
           mat["mun300"], mat["mup300"]))
    return lines


def resolve_constants_field(raw):
    """解析 spec 的 constants 字段（显式 opt-in）。

    返回 (extras, meta_lines, self_rows)；extras 里是裸物理常数标量、所选材料的
    裸别名（ni/Eg/Nc/Nv/mun/mup 为**所选温度下的标量**）、T、kT/kTf。
    参数不合法时 raise ValueError（由调用方转成 SpecError）。
    """
    if raw is None:
        return {}, [], []
    if not isinstance(raw, dict):
        raise ValueError('constants 字段要是对象，如 {"material": "Si", "T": 300}')
    unknown = sorted(set(raw) - {"material", "T"})
    if unknown:
        raise ValueError("constants 不支持字段：%s（只认 material / T）"
                         % "、".join(unknown))
    extras = {name: float(value) for name, value in PHYS.items()}
    extras["kTf"] = kT_volt  # 任意温度的 kT(T)，单位 V
    meta = []
    self_rows = []
    # 裸常数可用后，ε0μ0c² 自洽检查总要做一次
    product = PHYS["eps0"] * PHYS["mu0"] * PHYS["c"] ** 2
    dev = abs(product - 1.0)
    self_rows.append(("常数自洽 ε0·μ0·c² = 1（相对偏差 ≤ 1e-9）", dev <= 1e-9,
                      "ε0μ0c² = %.12g（相对偏差 %.2g）" % (product, dev)))
    meta.append("物理常数：CODATA-2018（NIST SP 961；q/k/h/c/NA 为 SI 定义精确值）")

    T = None
    if raw.get("T") is not None:
        T = _validate_T(raw["T"])
    if raw.get("material") is not None:
        key = normalize_material(raw["material"])
        mat = MATERIALS[key]
        if T is None:
            T = 300.0
        if mat["epsr"] is not None:
            extras["epsr"] = float(mat["epsr"])
        if mat["rho"] is not None:
            extras["rho"] = float(mat["rho"])
        if mat["ebd"] is not None:
            extras["ebd"] = float(mat["ebd"])
        if mat["band"]:
            extras["ni"] = _ni_T(mat, T)
            extras["Eg"] = _eg_varshni(mat, T)
            extras["Nc"] = _nc_T(mat, T)
            extras["Nv"] = _nv_T(mat, T)
            extras["mun"] = _mun_T(mat, T)
            extras["mup"] = _mup_T(mat, T)
        extras["T"] = T
        extras["kT"] = kT_volt(T)  # 所选温度下的标量；任意温度用 kTf(T)
        meta.extend(_meta_lines(key, T))
        self_rows.extend(self_check_rows(key, T))
    elif T is not None:
        extras["T"] = T
        extras["kT"] = kT_volt(T)
        meta.append("未选材料：只注入物理常数与 T=%.4g K 的 kT" % T)
    return extras, meta, self_rows


def materials_in_text(text):
    """从表达式文本里找出实际用到的材料（供无条件路径的 provenance 说明）。"""
    used = []
    for key in MATERIALS:
        pattern = r"(?<![A-Za-z0-9_])(?:%s)_%s(?![A-Za-z0-9_])" \
                  % ("|".join(_FN_PREFIXES + _SCALAR_PREFIXES), re.escape(key))
        if re.search(pattern, str(text)):
            used.append(key)
    return used


def meta_for_materials(keys):
    """给定用到的材料，返回来源说明行（含 Varshni/教材出处）。"""
    lines = ["物理常数：CODATA-2018（NIST SP 961；q/k/h/c/NA 为 SI 定义精确值）"]
    for key in keys:
        lines.extend(_meta_lines(key, 300.0))
    return lines


def guard_bare_calls(text, env):
    """表达式里裸写了函数名（不带括号）时给可读报错。

    env 是最终注入的名字→值映射：只对**可调用**的值做守卫（标量裸写是合法用法）。
    """
    text = str(text)
    for name, value in env.items():
        if not callable(value):
            continue
        pattern = r"(?<![A-Za-z0-9_])%s(?![A-Za-z0-9_])(?!\s*\()" % re.escape(name)
        if re.search(pattern, text):
            raise ValueError("%r 是常数函数，请写成 %s(300)（括号里给开尔文温度）；"
                             "或在 constants 字段里给出 material/T 拿标量"
                             % (name, name))
