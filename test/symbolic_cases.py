#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""求解内核离线自测（不联网、不需要图形环境）。

跑法（两个解释器都可以）：
    python test/symbolic_cases.py
    # 强制走 numpy 降级路径，验证"没有 sympy 时不许假装精确"
    $env:SYMBOLIC_NO_SYMPY=1; python test/symbolic_cases.py

判据分两类，这是刻意的：
* 有 sympy 时，每个用例都要求"算对 + 复核全过"；
* 降级（无 sympy）时，**只有**该环境真能做的 op 才要求算对；
  其余 op 只要求**诚实**——要么给出结果并声明"这是数值不是精确解"，要么明确进 unsupported，
  或者直接返回可读的中文错误。装出来的精确解才算失败。
"""

import json
import os
import subprocess
import sys

try:  # 控制台可能是 GBK：中文和上标符号都要能打出来
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(os.path.dirname(HERE), "scripts", "symbolic.py")
NO_SYMPY = os.environ.get("SYMBOLIC_NO_SYMPY") == "1"


def run(spec):
    """调用内核，并把 stdout 解析成单个 JSON 对象。"""
    payload = json.dumps(spec, ensure_ascii=False)
    process = subprocess.run(
        [sys.executable, SCRIPT, "--spec-json", payload],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    lines = [line for line in (process.stdout or "").strip().splitlines() if line.strip()]
    if len(lines) != 1:
        return {"ok": False, "error": "stdout 不是单个 JSON（%d 行）：%r" % (len(lines), (process.stdout or "")[:400])}
    try:
        return json.loads(lines[0])
    except Exception as exc:
        return {"ok": False, "error": "stdout 不是合法 JSON（%s）：%r" % (exc, lines[0][:400])}


def checks_pass(value):
    failed = [item for item in value.get("checks", []) if not item.get("pass")]
    return (not failed), failed


RESULTS = []


def record(name, passed, detail=""):
    RESULTS.append((name, bool(passed), detail))
    print("%-4s %-56s %s" % ("PASS" if passed else "FAIL", name, detail))


def numeric_at(value, index=0):
    series = value.get("numeric") or [None] * (index + 1)
    return series[index]


def case(name, spec, verify=None, mode="both"):
    """通用用例。

    @param mode - both：两种环境都要求算对；
                  exact / unsupported：只有 sympy 路径要求算对。
                        降级路径只要求诚实（声明降级、或明确不可用、或给出可读错误）。
    """
    value = run(spec)
    if NO_SYMPY and mode in ("exact", "unsupported"):
        if not value.get("ok"):
            error = str(value.get("error"))
            good = any(ord(char) > 127 for char in error)   # 可读中文错误，而不是 traceback
            record(name + "［降级路径·诚实性］", good, "明确报错：%s" % error[:70])
            return value
        if mode == "unsupported":
            good = bool(value.get("unsupported"))
            detail = "如实声明不可用：%s" % (value["unsupported"][:1] or ["（空）"])
        else:
            good = bool(value.get("unsupported")) or bool(value.get("warnings")) or not value.get("exact")
            detail = "非精确但已声明：unsupported=%s" % (value.get("unsupported") or [])[:1]
        record(name + "［降级路径·诚实性］", good, detail)
        return value
    if not value.get("ok"):
        record(name, False, "内核报错：%s" % value.get("error"))
        return value
    ok, failed = checks_pass(value)
    if not ok:
        record(name, False, "复核未通过：%s" % json.dumps(failed, ensure_ascii=False)[:200])
        return value
    if verify is not None:
        try:
            good, note = verify(value)
        except Exception as exc:
            record(name, False, "校验抛异常：%s" % exc)
            return value
        record(name, good, note)
    else:
        record(name, True, "checks 全过（%d 项）" % len(value.get("checks", [])))
    return value


# ---------------------------------------------------------------- 代数与方程
case("一元二次（精确根 2 和 3）",
     {"op": "solve", "equations": ["x**2-5*x+6=0"], "unknowns": ["x"]},
     lambda v: (sorted(item["x"] for item in (v["numeric"] or [])) == [2.0, 3.0], str(v["exact"])))

case("一元二次（复根）",
     {"op": "solve", "equations": ["x**2+1=0"], "unknowns": ["x"]},
     lambda v: (all(isinstance(item["x"], dict) and abs(item["x"]["im"]) > 0.9 for item in (v["numeric"] or [])),
                str(v["exact"])), mode="exact")

case("三元线性方程组（相容）",
     {"op": "solve", "equations": ["x+y+z-6=0", "2*x-y+z-3=0", "x+2*y-z-2=0"],
      "unknowns": ["x", "y", "z"]},
     lambda v: (abs(numeric_at(v)["x"] - 1.0) < 1e-9 and abs(numeric_at(v)["y"] - 2.0) < 1e-9
                and abs(numeric_at(v)["z"] - 3.0) < 1e-9, str(numeric_at(v))))

case("非线性方程组（圆与直线）",
     {"op": "solve", "equations": ["x**2+y**2-5=0", "x-y-1=0"], "unknowns": ["x", "y"]},
     lambda v: (len(v["numeric"] or []) == 2, str(v["exact"])), mode="unsupported")

case("串联分压（物理·欧姆定律方程组，R1·I 是双线性）",
     {"op": "solve",
      "equations": ["U-12=0", "U-R1*I-R2*I=0", "R1-100=0", "R2-200=0"],
      "unknowns": ["U", "I", "R1", "R2"]},
     lambda v: (numeric_at(v).get("I") == 0.04 and numeric_at(v).get("U") == 12.0,
                "U=%s V, I=%s A" % (numeric_at(v).get("U"), numeric_at(v).get("I"))),
     mode="unsupported")

case("工科单字母当变量（I / E / N / Q，线性）",
     {"op": "solve", "equations": ["E-2*N-190=0", "N-5=0", "Q-4=0", "I-N-1=0"],
      "unknowns": ["I", "E", "N", "Q"]},
     lambda v: (abs(numeric_at(v)["I"] - 6.0) < 1e-9 and abs(numeric_at(v)["E"] - 200.0) < 1e-9,
                "I=%s E=%s（若被当成虚数单位/自然常数就会解错或解不出）"
                % (numeric_at(v)["I"], numeric_at(v)["E"])))

case("工科单字母参与乘积（I·E − N·Q）",
     {"op": "solve", "equations": ["I*E-N*Q=0", "E-200=0", "N-5=0", "Q-4=0"],
      "unknowns": ["I", "E", "N", "Q"]},
     lambda v: (abs(numeric_at(v)["I"] - 0.1) < 1e-12, "I = 20/200 = %s" % numeric_at(v)["I"]),
     mode="unsupported")

case("多字母符号不当乘积（RA / RB / q0，线性）",
     {"op": "solve", "equations": ["RA+RB-30=0", "4*RB-60=0", "q0-2*RA+30=0"],
      "unknowns": ["RA", "RB", "q0"]},
     lambda v: (abs(numeric_at(v)["RB"] - 15.0) < 1e-9 and abs(numeric_at(v)["q0"]) < 1e-9,
                "RA=%s RB=%s q0=%s（RA 与 RB 必须是两个独立符号）"
                % (numeric_at(v)["RA"], numeric_at(v)["RB"], numeric_at(v)["q0"])))

case("含符号参数的乘积式（RB·EI − 40·EI，带 positive 假设）",
     {"op": "solve", "equations": ["RA+RB-30=0", "RB*EI-40*EI=0"],
      "unknowns": ["RA", "RB"], "assumptions": {"EI": "positive"}},
     lambda v: (abs(numeric_at(v)["RB"] - 40.0) < 1e-9 and abs(numeric_at(v)["RA"] + 10.0) < 1e-9,
                "RA=%s RB=%s（EI 按参数处理并被约掉）" % (numeric_at(v)["RA"], numeric_at(v)["RB"])),
     mode="unsupported")

# ---------------------------------------------------------------- M2 收口：solve 的 constants 字段
# 裸物理常数/材料标量 opt-in 注入 solve（与 evaluate 同源）；不给 constants 时 q/k 等仍是普通变量。
eva_value = case("evaluate constants：kT·ln(NA·ND/ni²)（Si 300K，锚点 ≈0.80 V；库内 kT 已是 kT/q 伏特）",
                 {"op": "evaluate", "expr": "kT*ln(1e17*1e16/ni**2)",
                  "constants": {"material": "Si", "T": 300}},
                 lambda v: (abs(numeric_at(v) - 0.7993) < 2e-3, "Vbi=%s V" % numeric_at(v)),
                 mode="exact")

case("solve constants：同一内建电位按方程解出（与 evaluate 互检 + 锚点）",
     {"op": "solve", "equations": ["kT*ln(1e17*1e16/ni**2) - Vbi = 0"],
      "unknowns": ["Vbi"], "constants": {"material": "Si", "T": 300}},
     lambda v: (bool(eva_value.get("numeric"))
                and abs(numeric_at(v)["Vbi"] - numeric_at(eva_value)) <= 1e-9 * max(1.0, abs(numeric_at(eva_value)))
                and abs(numeric_at(v)["Vbi"] - 0.7993) < 2e-3,
                "solve=%s evaluate=%s（solve 的 constants 注入与 evaluate 同源）"
                % (numeric_at(v)["Vbi"], numeric_at(eva_value))),
     mode="exact")

case("不带 constants 时 q 仍是普通变量（力学分布载荷保护，solve 侧同款）",
     {"op": "solve", "equations": ["2*q-10=0"], "unknowns": ["q"]},
     lambda v: (abs(numeric_at(v)["q"] - 5.0) < 1e-9,
                "q=%s（若被元电荷抢占会错成 1e-19 量级）" % numeric_at(v)["q"]))

value = run({"op": "solve", "equations": ["x-T=0"], "unknowns": ["T"],
             "constants": {"material": "Si", "T": 300}})
if NO_SYMPY:
    record("solve constants：unknowns 撞名（降级路径如实进 unsupported）",
           bool(value.get("unsupported")),
           str((value.get("unsupported") or [str(value.get("error"))])[0])[:70])
else:
    record("solve constants：unknowns 撞名给可读错误",
           value.get("ok") is False and "撞名" in str(value.get("error")),
           str(value.get("error"))[:70])

value = run({"op": "solve", "equations": ["kTf*x-1=0"], "unknowns": ["x"],
             "constants": {"material": "Si"}})
if NO_SYMPY:
    record("solve constants：裸写 kTf（降级路径如实进 unsupported）",
           bool(value.get("unsupported")),
           str((value.get("unsupported") or [str(value.get("error"))])[0])[:70])
else:
    record("solve constants：裸写常数函数给可读错误",
           value.get("ok") is False and "kTf" in str(value.get("error")),
           str(value.get("error"))[:70])

# ---------------------------------------------------------------- 微积分
case("参数化求解（含符号系数）",
     {"op": "solve", "equations": ["a*x+b=0"], "unknowns": ["x"]},
     # 0.3.4 起 exact 里的字典已拍平成 "x = -b/a" 文本（原来放字典会让上层显示 [object Object]）
     lambda v: (v["exact"] and v["exact"][0] == "x = -b/a", str(v["exact"])), mode="unsupported")

case("三角方程 sin(x)=1/2",
     {"op": "solve", "equations": ["sin(x)-1/2=0"], "unknowns": ["x"]},
     lambda v: (len(v["numeric"] or []) >= 2, "%d 组解" % len(v["numeric"] or [])))

case("定积分 ∫0^1 x² dx = 1/3",
     {"op": "integrate", "expr": "x**2", "var": "x", "limits": [0, 1]},
     lambda v: (abs(numeric_at(v) - 1 / 3.0) < 1e-5,
                "数值 %s（sympy 路径的精确形式：%s）" % (numeric_at(v), (v["exact"] or ["—"])[0])))

case("定积分（超越函数，与 Simpson 对照）",
     {"op": "integrate", "expr": "exp(-x**2)", "var": "x", "limits": [0, 2]})

case("不定积分：求导应回到被积函数",
     {"op": "integrate", "expr": "x*sin(x)", "var": "x"}, mode="unsupported")

case("微分", {"op": "diff", "expr": "x**3*sin(x)", "var": "x"}, mode="unsupported")

case("高阶微分",
     {"op": "diff", "expr": "x**4", "var": "x", "order": 2},
     lambda v: (v["exact"][0] == "12*x**2", str(v["exact"])), mode="unsupported")

case("极限 sin(x)/x → 1",
     {"op": "limit", "expr": "sin(x)/x", "var": "x", "point": 0},
     lambda v: (abs(numeric_at(v) - 1.0) < 1e-12, str(numeric_at(v))), mode="unsupported")

case("极限 (1+1/x)^x → e",
     {"op": "limit", "expr": "(1+1/x)**x", "var": "x", "point": "oo"}, mode="unsupported")

case("幂级数展开 e^x",
     {"op": "series", "expr": "exp(x)", "var": "x", "point": 0, "order": 5}, mode="unsupported")

case("二阶常系数 ODE（带初值 y(0)=1, y'(0)=0）",
     {"op": "dsolve", "ode": "y'' + 4*y = 0", "func": "y", "var": "x",
      "ics": {"y(0)": 1, "y'(0)": 0}},
     lambda v: ("cos(2*x)" in v["exact"][0], str(v["exact"])), mode="unsupported")

case("一阶 ODE（无初值，应提示积分常数）",
     {"op": "dsolve", "ode": "y' - 2*y = 0", "func": "y", "var": "x"},
     lambda v: (any("积分常数" in json.dumps(item, ensure_ascii=False) for item in v["steps"]),
                str(v["exact"])), mode="unsupported")

case("梁挠曲线 ODE（机械·EI·v'' = -M）",
     {"op": "dsolve", "ode": "EI*v'' = -M", "func": "v", "var": "x",
      "ics": {"v(0)": 0, "v(1)": 0}},
     lambda v: ("M*x/(2*EI)" in v["exact"][0].replace(" ", ""), str(v["exact"])), mode="unsupported")

# Z-6 回归：dsolve 缺 ode / 脏类型必须给可读错误，不得泄漏 atoms/NoneType 内部异常
for _label, _spec in (
        ("缺 ode", {"op": "dsolve"}),
        ("ode=None", {"op": "dsolve", "ode": None}),
        ("ode 非字符串", {"op": "dsolve", "ode": 123}),
        ("ics 非对象", {"op": "dsolve", "ode": "y'' + y = 0", "ics": [1, 0]}),
):
    _value = run(_spec)
    _text = json.dumps(_value, ensure_ascii=False)
    _good = (_value.get("ok") is False
             and "本 op 需要" in str(_value.get("error"))
             and "atoms" not in _text and "NoneType" not in _text
             and any(ord(ch) > 127 for ch in str(_value.get("error"))))
    record("dsolve %s → 可读错误不泄漏内部异常（Z-6）" % _label, _good,
           str(_value.get("error"))[:90])

# R 加固回归：DoS 守卫——挂起类输入必须在秒级给可读错误或数值降级，不得挂死。
# 这些用例测的是 sympy 路径的守卫；降级路径（无 sympy）有各自的诚实行为，跳过。
if not NO_SYMPY:
    for _label, _spec, _expect_in in (
            ("12 次多项式求根降级", {"op": "solve", "equations": ["x**12 - 3*x**4 + 1 = 0"],
                                   "unknowns": ["x"]}, "np.roots"),
            ("99 次多项式求根降级", {"op": "solve", "equations": ["x**99 - 1 = 0"],
                                   "unknowns": ["x"]}, "np.roots"),
            ("solve_poly 50 次降级", {"op": "solve_poly", "expr": "x**50 - 3*x**20 + 1"},
             "代回多项式"),
            ("factorial 巨参拒绝", {"op": "evaluate", "expr": "factorial(10**7)"}, "拒绝执行"),
            ("指数塔拒绝", {"op": "evaluate", "expr": "2**(2**20)"}, "指数塔"),
            ("dsolve 变系数拒绝", {"op": "dsolve", "ode": "y'' + sin(100*x)*y = 0"}, "时间不可控"),
            ("ilaplace 9 次分母拒绝", {"op": "ilaplace", "expr": "1/(s**9+1)"}, "> 5"),
            ("matrix 8x8 符号求逆拒绝", {"op": "matrix", "action": "inverse",
                                       "a": [["s%d%d" % (i, j) for j in range(8)] for i in range(8)]},
             "阶乘级符号式"),
            ("table n=1e6 拒绝", {"op": "table", "expr": "sin(x)", "from": 0, "to": 1,
                                  "n": 1000000}, "超过 10000"),
    ):
        _value = run(_spec)
        _text = json.dumps(_value, ensure_ascii=False)
        _ok_shape = (_value.get("ok") is True and _expect_in in _text) or \
                    (_value.get("ok") is False and _expect_in in str(_value.get("error")))
        record("DoS 守卫：%s（秒级返回）" % _label, _ok_shape,
               str(_value.get("error") or "ok")[:90])

    _value = run({"op": "optimize", "expr": "sin(x)*exp(-x**4)*gamma(x)", "var": "x"})
    record("optimize gamma 病态 → 可读错误不泄漏 NotImplementedError（R）",
           _value.get("ok") is False and "超出本工具能力" in str(_value.get("error"))
           and "NotImplementedError" not in json.dumps(_value, ensure_ascii=False),
           str(_value.get("error"))[:90])

    _value = run({"op": "evaluate", "expr": "gamma(x)+factorial(20)"})
    record("evaluate：符号 gamma + 小阶乘不受 DoS 守卫误伤（R）",
           _value.get("ok") is True, str(_value.get("error"))[:90])

# ---------------------------------------------------------------- 线性代数
case("2×2 矩阵求逆",
     {"op": "matrix", "a": [[2, 1], [1, 3]], "action": "inverse"})

case("3×3 行列式",
     {"op": "matrix", "a": [[1, 2, 3], [4, 5, 6], [7, 8, 10]], "action": "det"},
     lambda v: (abs(numeric_at(v) + 3.0) < 1e-12, str(v["exact"][0])))

case("矩阵特征值",
     {"op": "matrix", "a": [[2, 0], [0, 3]], "action": "eigen"},
     lambda v: (sorted(numeric_at(v)) == [2.0, 3.0], str(numeric_at(v))))

case("矩阵解方程组 A·x = b",
     {"op": "matrix", "a": [[3, 1], [1, 2]], "b": [9, 8], "action": "solve"},
     lambda v: (abs(numeric_at(v)[0] - 2.0) < 1e-9 and abs(numeric_at(v)[1] - 3.0) < 1e-9,
                "x = %s（解向量按扁平列表回传）" % numeric_at(v)))

case("矩阵秩与行阶梯",
     {"op": "matrix", "a": [[1, 2], [2, 4]], "action": "rank"},
     lambda v: (numeric_at(v) == 1, "rank = %s" % numeric_at(v)))

# ---------------------------------------------------------------- 数值与数据
case("多项式求根（系数法）",
     {"op": "roots", "coefficients": [1, -6, 11, -6]},
     lambda v: (sorted(round(item, 6) for item in numeric_at(v)) == [1.0, 2.0, 3.0], str(numeric_at(v))))

case("表达式求值（保留精确分数）",
     {"op": "evaluate", "expr": "x**3 + y", "subs": {"x": "2/3", "y": 1}},
     lambda v: (v["exact"][0] == "35/27", "精确 %s / 数值 %s" % (v["exact"][0], numeric_at(v))),
     mode="exact")

case("最小二乘拟合（线性 + R²）",
     {"op": "fit", "x": [0, 1, 2, 3, 4], "y": [0.1, 1.9, 4.2, 5.9, 8.1], "degree": 1},
     lambda v: (v["steps"][0]["R²"] > 0.99, "R² = %.6f" % v["steps"][0]["R²"]))

case("二次拟合（抛物线与数值表）",
     {"op": "fit", "x": [0, 1, 2, 3, 4], "y": [1.0, 2.1, 5.2, 10.1, 17.2], "degree": 2},
     lambda v: (v["steps"][0]["R²"] > 0.999, "R² = %.6f" % v["steps"][0]["R²"]))

case("数值表（给可视化用）",
     {"op": "table", "expr": "x**2-1", "var": "x", "from": 0, "to": 2, "n": 5},
     lambda v: (len(numeric_at(v)) == 5 and numeric_at(v)[4]["value"] == 3.0, str(numeric_at(v)[4])))

case("一元极值（f''>0 判定极小）",
     {"op": "optimize", "expr": "x**2-4*x+7", "var": "x", "mode": "min"},
     lambda v: (abs(numeric_at(v)["x"] - 2.0) < 1e-9, str(numeric_at(v))))

case("区间极值（端点也是候选）",
     {"op": "optimize", "expr": "x**3-3*x", "var": "x", "range": [-3, 3], "mode": "max"},
     lambda v: (abs(numeric_at(v)["value"] - 18.0) < 1e-6, str(numeric_at(v))))

case("变形：因式分解",
     {"op": "factor", "expr": "x**2-1"},
     lambda v: (v["exact"][0] == "(x - 1)*(x + 1)", str(v["exact"])), mode="unsupported")

# ---------------------------------------------------------------- 安全与诚实
value = run({"op": "evaluate", "expr": "__import__('os').system('echo hi')", "subs": {"x": 1}})
record("拒绝注入式输入（可读中文原因）",
       value.get("ok") is False and "不允许" in str(value.get("error")), str(value.get("error"))[:70])

value = run({"op": "evaluate", "expr": "getattr(x, 'foo')", "subs": {"x": 1}})
record("拒绝属性访问", value.get("ok") is False, str(value.get("error"))[:70])

value = run({"op": "no_such_op"})
record("未知 op 给出可读错误",
       value.get("ok") is False and "未知 op" in str(value.get("error")), str(value.get("error"))[:60])

value = run({"op": "solve"})
record("缺 equations 不吐 traceback（只给可读原因）",
       value.get("ok") is False and "equations" in str(value.get("error")), str(value.get("error"))[:70])

value = run({"op": "integrate", "expr": "x**", "var": "x", "limits": [0, 1]})
record("语法坏掉的表达式给出可读错误",
       value.get("ok") is False and "\n" not in str(value.get("error")), str(value.get("error"))[:70])

value = run({"op": "solve", "equations": ["a*x+b=0"]})
if NO_SYMPY:
    # 降级路径下"自动识别出 3 个未知量、1 个方程"本就解不出，只要**说清楚**就算过关
    good = bool(value.get("exact")) or bool(value.get("unsupported")) or bool(value.get("warnings")) \
        or (value.get("ok") is False and isinstance(value.get("error"), str))
    detail = "降级路径：%s" % (str(value.get("unsupported") or value.get("error") or value.get("exact"))[:60])
else:
    good = value.get("ok") is True and bool(value.get("exact"))
    detail = str(value.get("exact"))[:60]
record("未指定未知量时自动识别", good, detail)

value = run({"op": "solve", "equations": ["x+y-1=0", "x+y-2=0"], "unknowns": ["x", "y"]})
# 无解/奇异方程组：要么说清"没有解"，要么给出可读错误 —— 就是不许假装成功给出一组数
empty_result = not value.get("exact") or all(not item for item in value.get("exact"))
record("无解方程组不许假装成功",
       (value.get("ok") is True and (empty_result or bool(value.get("warnings"))))
       or (value.get("ok") is False and isinstance(value.get("error"), str)),
       "ok=%s exact=%s warnings=%s" % (value.get("ok"), value.get("exact"), (value.get("warnings") or [])[:1]))

# ---------------------------------------------------------------- 电工扩展（laplace / ilaplace / logic）
case("laplace：t²e^{-3t} → 2/(s+3)³（数值积分独立复核）",
     {"op": "laplace", "expr": "t**2*exp(-3*t)", "var": "t", "svar": "s"},
     lambda v: (checks_pass(v)[0] and "2/(s + 3)**3" in str(v.get("exact", [""])[0]),
                str(v.get("exact"))[:60]),
     mode="exact")

case("laplace：sin(2t) → 2/(s²+4)（振荡衰减积分复核）",
     {"op": "laplace", "expr": "sin(2*t)", "var": "t", "svar": "s"},
     lambda v: (checks_pass(v)[0] and any("4" in str(item) for item in v.get("exact", [])),
                str(v.get("exact"))[:70]),
     mode="exact")

case("laplace：e^t → 1/(s−1)（收敛域内采样点 s=2,3.5）",
     {"op": "laplace", "expr": "exp(t)", "var": "t", "svar": "s"},
     lambda v: (checks_pass(v)[0] and "s - 1" in str(v.get("exact", [""])[0]),
                str(v.get("exact"))[:70]),
     mode="exact")

case("laplace：带参数 R·C 的放电电流（参数探针复核）",
     {"op": "laplace", "expr": "exp(-t/R)/R", "var": "t", "svar": "s"},
     lambda v: (checks_pass(v)[0] and bool(v.get("steps")),
                str(v.get("exact"))[:70]),
     mode="exact")

case("ilaplace：1/(s+2)² → t·e^{-2t}（Talbot 数值逆变换复核）",
     {"op": "ilaplace", "expr": "1/(s+2)**2", "var": "s", "tvar": "t"},
     lambda v: (checks_pass(v)[0] and "exp(-2*t)" in str(v.get("exact", [""])[0]),
                str(v.get("exact"))[:70]),
     mode="exact")

case("ilaplace：2/(s²+4) → sin(2t)（含 Heaviside 的结果不影响比对）",
     {"op": "ilaplace", "expr": "2/(s**2+4)", "var": "s", "tvar": "t"},
     lambda v: (checks_pass(v)[0] and "sin(2*t)" in str(v.get("exact", [""])[0]),
                str(v.get("exact"))[:70]),
     mode="exact")

case("logic：minterms{1,3,5,7} → F=C（SOP + 真值表全遍历复核）",
     {"op": "logic", "vars": ["A", "B", "C"], "minterms": [1, 3, 5, 7], "form": "sop"},
     lambda v: (checks_pass(v)[0] and str(v.get("exact", [""])[0]).strip() == "C",
                str(v.get("exact"))[:60]),
     mode="exact")

case("logic：POS 形式（同一真值）",
     {"op": "logic", "vars": ["A", "B", "C"], "minterms": [1, 3, 5, 7], "form": "pos"},
     lambda v: (checks_pass(v)[0] and bool(v.get("exact")),
                str(v.get("exact"))[:60]),
     mode="exact")

case("logic：表达式吸收律 A&(A|B) → A（真值表复核）",
     {"op": "logic", "vars": ["A", "B"], "expr": "A & (A | B)", "form": "sop"},
     lambda v: (checks_pass(v)[0] and str(v.get("exact", [""])[0]).strip() == "A",
                str(v.get("exact"))[:60]),
     mode="exact")

case("logic：含无关项 X 的化简（X 行跳过复核；dc 行恰使 B|C ≡ B⊕C，SOPform 取更简的 B|C）",
     {"op": "logic", "vars": ["A", "B", "C"], "minterms": [1, 2, 5, 6],
      "dontcares": [3, 7], "form": "sop"},
     lambda v: (checks_pass(v)[0] and str(v.get("exact", [""])[0]).strip() in ("B | C", "C | B"),
                str(v.get("exact"))[:60]),
     mode="exact")

case("logic：异或解析（^ 在逻辑语境是异或）",
     {"op": "logic", "vars": ["A", "B"], "expr": "A ^ B", "form": "sop"},
     lambda v: (checks_pass(v)[0] and bool(v.get("exact")),
                str(v.get("exact"))[:60]),
     mode="exact")

value = run({"op": "logic", "vars": ["A", "B"], "minterms": [1, 2, 9]})
record("logic：最小项越界给出可读错误",
       value.get("ok") is False and "9" in str(value.get("error")) and "\n" not in str(value.get("error")),
       str(value.get("error"))[:70])

value = run({"op": "logic", "vars": ["A", "B"], "expr": "A & C"})
if NO_SYMPY:
    good = (value.get("ok") is True and bool(value.get("unsupported"))) \
        or (value.get("ok") is False and isinstance(value.get("error"), str))
    record("logic：未声明变量给出可读错误（降级路径如实不可用）", good,
           str(value.get("unsupported") or value.get("error"))[:70])
else:
    record("logic：未声明变量给出可读错误",
           value.get("ok") is False and "C" in str(value.get("error")), str(value.get("error"))[:70])

probe = run({"op": "probe"})
record("probe 如实报告 sympy 可用性",
       probe.get("ok") is True and bool(probe["steps"][0]["精确路径"]) != NO_SYMPY,
       "精确路径=%s sympy=%s" % (probe["steps"][0]["精确路径"], probe["steps"][0]["sympy"]))

# ---------------------------------------------- v3.3.4 纯数补足（4 个新 op）
# 每个 op 都配独立解析锚点：数值不对就红，不靠"能跑通"充数。
import math as _math

_svd = run({"op": "decompose", "a": [[1, 2], [3, 4]], "action": "svd"})
_svd_vals = (_svd.get("numeric") or [None])[0]
record("decompose：SVD 奇异值 = 5.46499 / 0.365966（解析锚点）",
       bool(_svd.get("ok")) and isinstance(_svd_vals, list) and len(_svd_vals) == 2
       and abs(_svd_vals[0] - 5.4649857) < 1e-5 and abs(_svd_vals[1] - 0.3659662) < 1e-5,
       str(_svd_vals)[:60])

_lu = run({"op": "decompose", "a": [[4, 3], [6, 3]], "action": "lu"})
_lu_checks = [c for c in (_lu.get("checks") or []) if c.get("name") == "P·A = L·U"]
record("decompose：LU 满足 P·A = L·U（P 有交换时也成立）",
       bool(_lu.get("ok")) and bool(_lu_checks) and _lu_checks[0].get("pass") is True,
       str(_lu_checks)[:70])

_cond = run({"op": "decompose", "a": [[1, 2], [2, 4.0001]], "action": "cond"})
_cond_val = (_cond.get("numeric") or [None])[0]
record("decompose：病态矩阵条件数 ≈ 2.5e5（量级锚点）",
       bool(_cond.get("ok")) and isinstance(_cond_val, (int, float))
       and 1e5 < _cond_val < 1e6,
       "cond=%r" % (_cond_val,))

_bin = run({"op": "dist", "dist": "binomial", "n": 10, "p": 0.3, "x": 3, "query": "pdf"})
_bin_val = (_bin.get("numeric") or [None])[0]
record("dist：二项 P(X=3; n=10,p=0.3) = 0.266828（手算锚点）",
       bool(_bin.get("ok")) and abs(float(_bin_val) - 0.2668279) < 1e-6,
       "P=%r" % (_bin_val,))

_yield = run({"op": "dist", "dist": "normal", "mu": 0, "sigma": 1, "x": 3, "query": "cdf"})
_yield_val = (_yield.get("numeric") or [None])[0]
record("dist：正态 3σ 良率 = 0.99865（良率场景锚点）",
       bool(_yield.get("ok")) and abs(float(_yield_val) - 0.9986501) < 1e-6,
       "P(|Z|<3)=%r" % (_yield_val,))

_quant = run({"op": "dist", "dist": "normal", "mu": 0, "sigma": 1,
              "q": 0.975, "query": "quantile"})
_quant_val = (_quant.get("numeric") or [None])[0]
record("dist：正态 97.5% 分位数 = 1.95996（z 表锚点）",
       bool(_quant.get("ok")) and abs(float(_quant_val) - 1.959964) < 1e-4,
       "z=%.6f" % float(_quant_val or 0))

_bad_dist = run({"op": "dist", "dist": "normal", "mu": 0, "sigma": 0, "query": "cdf", "x": 1})
record("dist：sigma=0 必须报错（不静默）",
       _bad_dist.get("ok") is False and "sigma" in str(_bad_dist.get("error")),
       str(_bad_dist.get("error"))[:60])

_mk = run({"op": "markov", "p": [[0.9, 0.1], [0.2, 0.8]], "action": "stationary"})
_mk_vals = (_mk.get("numeric") or [None])[0]
record("markov：稳态分布 = (2/3, 1/3)（解析锚点）",
       bool(_mk.get("ok")) and isinstance(_mk_vals, list)
       and abs(_mk_vals[0] - 2.0 / 3.0) < 1e-6 and abs(_mk_vals[1] - 1.0 / 3.0) < 1e-6,
       str(_mk_vals)[:50])

_bad_mk = run({"op": "markov", "p": [[0.5, 0.4], [0.2, 0.8]]})
record("markov：行和≠1 必须报错（不静默归一化）",
       _bad_mk.get("ok") is False and "行和" in str(_bad_mk.get("error")),
       str(_bad_mk.get("error"))[:60])

_rk = run({"op": "rk4", "f": "-y", "t0": 0, "t1": 2, "y0": 1, "steps": 200})
_rk_y = (_rk.get("numeric") or [{}])[0].get("y", [None])[-1]
record("rk4：y'=-y,y(0)=1 在 t=2 与 e⁻² 相对误差 < 1e-4",
       bool(_rk.get("ok")) and _rk_y is not None
       and abs(_rk_y - _math.exp(-2)) / _math.exp(-2) < 1e-4,
       "RK4=%.8f 解析=%.8f" % (_rk_y or 0, _math.exp(-2)))

_bad_rk = run({"op": "rk4", "f": "-y", "t0": 1, "t1": 0})
record("rk4：t1<=t0 必须报错",
       _bad_rk.get("ok") is False and "t1" in str(_bad_rk.get("error")),
       str(_bad_rk.get("error"))[:60])

# ---------------------------------------------- v3.3.5 大参数/形态回归
# P1：泊松 λ=100 曾是 OverflowError（lam**x / factorial 直接算）。
# 这里锁死"大 λ 的 pdf/cdf/quantile"三个入口。
_pdf_big = run({"op": "dist", "dist": "poisson", "lam": 100, "x": 200, "query": "pdf"})
_pdf_big_v = (_pdf_big.get("numeric") or [None])[0]
record("dist：泊松 λ=100, x=200 的 pdf 不溢出且 = 4.71697e-19",
       bool(_pdf_big.get("ok")) and _pdf_big_v is not None
       and abs(float(_pdf_big_v) - 4.7169706028e-19) / 4.7169706028e-19 < 1e-6,
       "pdf=%r" % (_pdf_big_v,))

_q_big = run({"op": "dist", "dist": "poisson", "lam": 100, "q": 0.975, "query": "quantile"})
_q_big_v = (_q_big.get("numeric") or [None])[0]
record("dist：泊松 λ=100 的 97.5% 分位数 = 120（cdf(119)=0.9718 < 0.975 ≤ cdf(120)=0.9773）",
       bool(_q_big.get("ok")) and _q_big_v == 120,
       "quantile=%r" % (_q_big_v,))

_cdf_big = run({"op": "dist", "dist": "poisson", "lam": 100, "x": 200, "query": "cdf"})
_cdf_big_v = (_cdf_big.get("numeric") or [None])[0]
record("dist：泊松 λ=100 的 cdf(200) = 1（不溢出）",
       bool(_cdf_big.get("ok")) and abs(float(_cdf_big_v) - 1.0) < 1e-12,
       "cdf=%r" % (_cdf_big_v,))

_bin_big = run({"op": "dist", "dist": "binomial", "n": 1000, "p": 0.1,
                "x": 120, "query": "cdf"})
_bin_big_v = (_bin_big.get("numeric") or [None])[0]
record("dist：二项 n=1000,p=0.1 的 cdf(120) = 0.982743（独立 fsum 锚点）",
       bool(_bin_big.get("ok")) and abs(float(_bin_big_v) - 0.9827427695) < 1e-6,
       "cdf=%r" % (_bin_big_v,))

# 次要 1：rk4 的 y0 数组必须点名 y0（旧实现先 float() 后 raise，报错降级）
_rk_bad = run({"op": "rk4", "f": "-y", "t0": 0, "t1": 1, "y0": ["a"]})
record("rk4：y0 数组必须点名 y0（不再抛 could not convert string to float）",
       _rk_bad.get("ok") is False and "y0" in str(_rk_bad.get("error")),
       str(_rk_bad.get("error"))[:80])

# 次要 2：可约链的稳态不唯一，必须告警
_mk_red = run({"op": "markov", "p": [[1, 0], [0, 1]], "action": "stationary"})
_mk_warn = " ".join(_mk_red.get("warnings") or [])
record("markov：可约链（多个闭合类）必须告警稳态不唯一",
       bool(_mk_red.get("ok")) and ("可约" in _mk_warn or "不唯一" in _mk_warn),
       _mk_warn[:80])

# 次要 3：奇异矩阵 cond 必须提示"数值奇异"
_cd_sing = run({"op": "decompose", "a": [[1, 2], [2, 4]], "action": "cond"})
_cd_warn = " ".join(_cd_sing.get("warnings") or [])
_cd_fail = any(c.get("pass") is False for c in (_cd_sing.get("checks") or []))
record("decompose：奇异矩阵 cond 必须提示数值奇异（并有一条红 check）",
       bool(_cd_sing.get("ok")) and ("奇异" in _cd_warn) and _cd_fail,
       _cd_warn[:80])

# ---------------------------------------------- v3.3.6 口径修正回归
# 口径 B：规模门只卡 O(规模) 的 cdf/quantile；pdf 走 lgamma 是 O(1)，不该被挡。
_big_pdf = run({"op": "dist", "dist": "binomial", "n": 300000, "p": 0.1,
                "x": 30000, "query": "pdf"})
_big_pdf_v = (_big_pdf.get("numeric") or [None])[0]
record("dist：binomial n=300000 的 pdf 必须放行（规模门只卡 cdf/quantile）",
       bool(_big_pdf.get("ok")) and _big_pdf_v is not None
       and abs(float(_big_pdf_v) - 2.4278785811e-3) / 2.4278785811e-3 < 1e-6,
       "pdf=%r" % (_big_pdf_v,))

_big_pois = run({"op": "dist", "dist": "poisson", "lam": 200000,
                 "x": 200000, "query": "pdf"})
_big_pois_v = (_big_pois.get("numeric") or [None])[0]
record("dist：poisson λ=200000 的 pdf 必须放行",
       bool(_big_pois.get("ok")) and _big_pois_v is not None
       and abs(float(_big_pois_v) - 8.9206168624e-4) / 8.9206168624e-4 < 1e-6,
       "pdf=%r" % (_big_pois_v,))

_big_cdf = run({"op": "dist", "dist": "binomial", "n": 300000, "p": 0.1,
                "x": 30000, "query": "cdf"})
record("dist：binomial n=300000 的 cdf 必须被规模门拒绝，且文案点明 pdf 不受限",
       _big_cdf.get("ok") is False
       and "上限" in str(_big_cdf.get("error"))
       and "pdf" in str(_big_cdf.get("error")),
       str(_big_cdf.get("error"))[:100])

# 口径 A：ok 表示"是否产出有效结果"，不表示"结果是否理想"。
#   cond 奇异 = 有结果（真实诊断值）→ ok:true + 红 check
#   1/0     = 没结果（zoo 不是数值）  → ok:false
_cond_ok = run({"op": "decompose", "a": [[1, 2], [2, 4]], "action": "cond"})
record("口径A：cond 奇异保留 ok:true（有诊断值）+ 红 check + warning",
       bool(_cond_ok.get("ok"))
       and any(c.get("pass") is False for c in (_cond_ok.get("checks") or []))
       and any("奇异" in w for w in (_cond_ok.get("warnings") or [])),
       "cond=%r" % ((_cond_ok.get("numeric") or [None])[0],))

_div0 = run({"op": "evaluate", "expr": "1/0"})
# 口径 A 的实质是"没东西可用 → ok:false"，两条路径的**错误文案不同但结论一致**：
#   sympy 路径：exact 得到 zoo → "结果未定义（zoo）…"
#   numpy 降级路径：求值阶段就抛 ZeroDivisionError → "数值求值失败…division by zero"
# 用例只锁"结论"（ok:false + 有可读错误），不锁具体措辞，否则降级路径必红。
record("口径A：1/0 判 ok:false（无可用数值），与 cond 形成对照",
       _div0.get("ok") is False and bool(str(_div0.get("error") or "").strip()),
       str(_div0.get("error"))[:80])

# ---------------------------------------------------------------- 汇总
passed = sum(1 for _, ok, _ in RESULTS if ok)
total = len(RESULTS)
print("")
print("%d/%d passed  （%s）" % (passed, total, "numpy 降级路径" if NO_SYMPY else "sympy 精确路径"))
print(json.dumps(probe.get("steps", [{}])[0], ensure_ascii=False))
sys.exit(0 if passed == total else 1)