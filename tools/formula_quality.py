# -*- coding: utf-8 -*-
"""公式质量抽样（P0-B · B1）：constant_like / degenerate / unsampled。

用法：
    python tools/formula_quality.py [--course comm]
输出：stdout 最后一个 JSON 对象
    {"formula_quality": {...}, "courses": {...}, "details": [...]}

规则：
* formulas 元素两种形式：字符串 "y = f(x1,x2,...)" 或对象
  {"expr": "g = 2", "constant": true, "notes": "适用条件"}。
* constant_like：右值自由符号数 = 0 且未声明 constant:true。
  （单变量的非常数关系如 eta=m**2/(2+m**2) 不算注水——否则会误伤真公式。）
* degenerate：对每个自由符号在 [1e-3,1e3] 随机赋值 3 组（80 位精度），
  3 次结果两两相对差 <1e-9。
* unsampled：定义域/奇异点导致拿不到 3 组有效值（最多重抽 5 次）。
* constant:true 但 notes 为空 → constant_notes_missing（warning，不判错）。
"""
import json
import os
import random
import re
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

PLUGIN_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KNOWLEDGE = os.path.join(PLUGIN_ROOT, "assets", "knowledge")
for path in (os.path.join(PLUGIN_ROOT, ".pylibs"),):
    if os.path.isdir(path) and path not in sys.path:
        sys.path.insert(0, path)

try:
    import sympy
    import mpmath
    from sympy.parsing.sympy_parser import (
        parse_expr, standard_transformations, convert_xor,
        implicit_multiplication_application)
except Exception as exc:  # pragma: no cover
    sympy = None
    SYMPY_ERROR = str(exc)
else:
    SYMPY_ERROR = ""

TRANSFORMS = standard_transformations + (convert_xor, implicit_multiplication_application)
FUNCTIONS = {
    "sin": sympy.sin, "cos": sympy.cos, "tan": sympy.tan, "cot": sympy.cot,
    "asin": sympy.asin, "acos": sympy.acos, "atan": sympy.atan, "atan2": sympy.atan2,
    "sinh": sympy.sinh, "cosh": sympy.cosh, "tanh": sympy.tanh,
    "exp": sympy.exp, "log": sympy.log, "ln": sympy.log, "log10": lambda x: sympy.log(x, 10),
    "sqrt": sympy.sqrt, "abs": sympy.Abs, "sign": sympy.sign,
    "erf": sympy.erf, "erfc": sympy.erfc, "floor": sympy.floor, "ceil": sympy.ceiling,
    "Piecewise": sympy.Piecewise, "Integral": sympy.Integral,
}
IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def rhs_of(text):
    text = str(text or "").strip()
    for i, ch in enumerate(text):
        if ch == "=" and i > 0 and text[i - 1] not in "<>!=" \
                and (i + 1 >= len(text) or text[i + 1] != "="):
            return text[i + 1:].strip()
    return text


def parse(rhs):
    names = set(IDENT.findall(rhs))
    local = {"pi": sympy.pi}
    for name in names:
        if name in FUNCTIONS and re.search(r"\b%s\s*\(" % re.escape(name), rhs):
            local[name] = FUNCTIONS[name]
        elif name != "pi":
            local[name] = sympy.Symbol(name)
    return parse_expr(rhs, local_dict=local, transformations=TRANSFORMS, evaluate=True)


def sample_value(function, symbols, rng):
    with mpmath.workdps(80):
        args = [mpmath.mpf(repr(rng.uniform(1e-3, 1e3))) for _ in symbols]
        try:
            value = function(*args)
        except Exception:
            return None
        if isinstance(value, (complex, mpmath.mpc)):
            value = abs(value)
        try:
            value = mpmath.mpf(value)
        except Exception:
            return None
        if not mpmath.isfinite(value):
            return None
        return value


def relative(a, b):
    # 必须在 80 位精度上下文里做：mpmath 默认 15 位时指数范围近似 float，
    # 1e-3919 这类值会下溢；分母也不能用 1e-300 下限（会把极小值全压成同一个数）。
    with mpmath.workdps(80):
        denominator = max(abs(a), abs(b))
        if denominator == 0:
            return 0.0
        return float(abs(a - b) / denominator)


def analyse(raw, rng):
    declared = False
    notes = ""
    if isinstance(raw, dict):
        text = str(raw.get("expr") or "")
        declared = bool(raw.get("constant"))
        notes = str(raw.get("notes") or "")
    else:
        text = str(raw or "")
    rhs = rhs_of(text)
    if not rhs:
        return "parse_error", "公式为空"
    try:
        expr = parse(rhs)
    except Exception as exc:
        return "parse_error", "无法解析：%s" % exc
    symbols = sorted(expr.free_symbols, key=lambda s: str(s))
    if declared:
        return ("constant_notes_missing" if not notes else "constant_declared"), \
            "constant:true，符号 %d 个，notes=%s" % (len(symbols), (notes[:40] or "（空）"))
    if len(symbols) == 0:
        return "constant_like", "右值不含变量：%s" % rhs
    # 退化判定以偏导为准（随机抽样在 1e-3..1e3 的大动态范围下会把 exp(-r²/2)
    # 这类真函数因下溢误判为常数；偏导为 0 才是真正的"与变量无关"）。
    try:
        derivatives = [sympy.simplify(sympy.diff(expr, symbol)) for symbol in symbols]
    except Exception:
        derivatives = None
    if derivatives is not None and all(d == 0 for d in derivatives):
        return "degenerate", "对所有变量偏导为 0（表达式与变量无关）"
    try:
        with mpmath.workdps(80):
            function = sympy.lambdify(symbols, expr, modules="mpmath")
    except Exception as exc:
        return "unsampled", "无法 lambdify：%s" % exc
    values = None
    for _attempt in range(5):
        got = []
        for _ in range(3):
            value = sample_value(function, symbols, rng)
            if value is None:
                break
            got.append(value)
        if len(got) == 3:
            values = got
            break
    if values is None:
        return "unsampled", "定义域/奇异点导致无法完成抽样（符号：%s）" % ",".join(map(str, symbols))
    a, b, c = values
    diffs = [relative(a, b), relative(a, c), relative(b, c)]
    # 裁决附加条件：单变量公式若抽样退化（3 组相对差 <1e-9）→ 计入 constant_like。
    # 只对不含超越函数的代数式启用，避免 erf/exp 在 [1e-3,1e3] 上饱和后误判。
    if len(symbols) == 1 and not expr.atoms(sympy.Function) and max(diffs) < 1e-9:
        return "constant_like", "单变量公式抽样退化（3 组相对差 <1e-9：%.3g/%.3g/%.3g）" % tuple(diffs)
    return "ok", ""


def main(argv):
    if sympy is None:
        print(json.dumps({"error": "没有 sympy：%s" % SYMPY_ERROR}, ensure_ascii=False))
        return 1
    only = ""
    if "--course" in argv:
        only = str(argv[argv.index("--course") + 1] or "")
    rng = random.Random(20261030)
    courses = {}
    details = []
    totals = {"total": 0, "constant_declared": 0, "constant_like": 0,
              "degenerate": 0, "unsampled": 0, "constant_notes_missing": 0,
              "parse_error": 0}
    keys = ("constant_declared", "constant_like", "degenerate", "unsampled",
            "constant_notes_missing", "parse_error")
    for name in sorted(os.listdir(KNOWLEDGE)):
        if not name.endswith(".json") or name.startswith("_"):
            continue
        course = name[:-5]
        if only and course != only:
            continue
        try:
            with open(os.path.join(KNOWLEDGE, name), "r", encoding="utf-8") as fh:
                doc = json.load(fh)
        except Exception:
            continue
        stat = {"total": 0}
        stat.update({key: 0 for key in keys})
        for entry in doc.get("entries") or []:
            for raw in entry.get("formulas") or []:
                stat["total"] += 1
                totals["total"] += 1
                kind, why = analyse(raw, rng)
                if kind == "ok":
                    pass
                elif kind in stat:
                    stat[kind] += 1
                    totals[kind] += 1
                else:
                    stat["parse_error"] += 1
                    totals["parse_error"] += 1
                if kind != "ok":
                    details.append({"course": course, "id": entry.get("id"),
                                    "formula": raw, "kind": kind, "why": why})
        base = stat["total"] - stat["constant_like"] - stat["degenerate"] - stat["parse_error"]
        stat["ok_rate"] = round(base / stat["total"], 3) if stat["total"] else 1.0
        courses[course] = stat
    base = totals["total"] - totals["constant_like"] - totals["degenerate"] - totals["parse_error"]
    totals["ok_rate"] = round(base / totals["total"], 3) if totals["total"] else 1.0
    print(json.dumps({"formula_quality": totals, "courses": courses,
                      "details": details}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
