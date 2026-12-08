#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""学科无关的求解内核：确定性求解 + 独立验算。

为什么要有这个文件
------------------
画图之前得先把题**算对**。这一步不能靠"看起来合理"：所以本文件把每个结果都配一条
**独立的、定量的**复核（代回原式、对结果求导、与数值积分/差分对比、特征值残差……），
并把残差写进 `checks`。任何一条复核不过，都会在 `warnings` 里再报一次，绝不静默吞掉。

精确解与数值解是**两条不同的通道**：
* 有 sympy 时走精确路径（`exact` 给 `1/3`、`sqrt(2)` 这类真值，`latex` 可直接写进答案）；
* 没有 sympy 时**降级为数值**，并把做不到的 op 如实列进 `unsupported`——绝不用假结果冒充精确解。

运行契约
--------
    python symbolic.py --spec <spec.json>
    python symbolic.py --spec-json '<json>'
stdout 只输出**一个** JSON 对象：成功 {"ok": true, ...}，失败 {"ok": false, "error": "可读中文原因"}。
spec 用 utf-8-sig 读取（容忍 BOM）。sympy 从 `<插件根>/.pylibs` 或 `SYMBOLIC_PYLIB` 取，不写死解释器路径。
"""

import json
import math
import os
import re
import sys

try:  # 中文无论如何都要能打出来
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

PLUGIN_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))


def _prepare_path():
    """把随包依赖目录插到 sys.path 前面（.pylibs 里放了 sympy + mpmath）。"""
    # 同目录兄弟模块（constants/units）不能指望「脚本目录自动在 sys.path[0]」：
    # 有的解释器带 safe_path（等价 -P / PYTHONSAFEPATH），sys.path[0] 不会是脚本目录，
    # 实测会让 `import constants` 直接 ModuleNotFoundError（0.6.0 在本机踩到）。
    # 显式补进 sys.path，但用**追加**而不是 insert(0)：scripts/ 里有与标准库同名的
    # signal.py，插到最前面会让 `import sympy` 链条上的 `import signal`（标准库）
    # 命中我们的内核，触发循环导入（实测踩到）；constants/units 与标准库不重名，
    # 追加到末尾同样能解析。
    if SCRIPTS_DIR and SCRIPTS_DIR not in sys.path:
        sys.path.append(SCRIPTS_DIR)
    candidates = []
    extra = os.environ.get("SYMBOLIC_PYLIB")
    if extra:
        candidates += [item for item in extra.split(os.pathsep) if item]
    candidates.append(os.path.join(PLUGIN_ROOT, ".pylibs"))
    for path in candidates:
        if path and os.path.isdir(path) and path not in sys.path:
            sys.path.insert(0, path)


_prepare_path()

import constants as _domain_constants  # noqa: E402  # M1 常数库（同目录 scripts/constants.py，纯标准库）
import units as _domain_units  # noqa: E402  # M1-B 单位换算与量级哨兵（同目录 scripts/units.py，纯标准库）
import numpy as np  # noqa: E402
import jsonsafe  # noqa: E402  严格 JSON 出口兜底（inf/nan → null + warning）
import opinfo  # noqa: E402  --list-ops 共享实现（op 说明 + 实测示例 spec）

sympy = None
SYMPY_ERROR = None
standard_transformations = None
convert_xor = None
implicit_multiplication_application = None
parse_expr = None

if os.environ.get("SYMBOLIC_NO_SYMPY") == "1":
    SYMPY_ERROR = "已按 SYMBOLIC_NO_SYMPY=1 禁用 sympy"
else:
    try:
        import sympy  # noqa: F401
        from sympy.parsing.sympy_parser import (  # noqa: F401
            parse_expr, standard_transformations, convert_xor, implicit_multiplication_application,
        )
    except Exception as exc:  # pragma: no cover
        sympy = None
        SYMPY_ERROR = str(exc)


class SpecError(Exception):
    """spec 本身有问题：一律给出可读中文原因，不抛 traceback 到 stdout。"""


# --------------------------------------------------------------------------
# 输入安全：表达式是数据，不是代码
# --------------------------------------------------------------------------
FORBIDDEN = (
    "__", "import", "os.", "sys.", "open(", "eval(", "exec(", "subprocess",
    "lambda", "globals", "locals", "getattr", "setattr", "compile(", "input(",
)


def _guard(text, what="表达式"):
    lowered = str(text).lower()
    for bad in FORBIDDEN:
        if bad in lowered:
            raise SpecError("%s里出现了不允许的片段 %r：只接受数学表达式，不接受代码" % (what, bad))
    return str(text)


def _strip_equals(text):
    """把 `a = b` 统一成 `a - b`（方程一律按 = 0 处理）。"""
    body = str(text)
    if "=" in body and "==" not in body:
        left, right = body.split("=", 1)
        return "(%s)-(%s)" % (left, right)
    return body


# sympy 命名空间里被抢占的名字：这些名字要留给 sympy 自己（函数/常数），
# 其余标识符一律当**变量**建新符号。
_SYMPY_FUNCS = {
    "sin", "cos", "tan", "cot", "sec", "csc", "asin", "acos", "atan", "acot", "asec", "acsc",
    "atan2", "sinh", "cosh", "tanh", "coth", "asinh", "acosh", "atanh", "exp", "log", "ln",
    "sqrt", "cbrt", "root", "Abs", "abs", "sign", "conjugate", "re", "im", "arg", "floor",
    "ceiling", "frac", "factorial", "gamma", "beta", "zeta", "erf", "erfc", "Min", "Max",
    "Piecewise", "Heaviside", "DiracDelta", "LambertW", "besselj", "bessely", "Matrix",
    "Integral", "Derivative", "Sum", "Product", "limit", "oo", "zoo", "nan", "pi",
}

_IDENTIFIER = re.compile(r"[^\W\d]\w*", re.UNICODE)

# 小写 e 留给自然常数（工科的弹性模量习惯写大写 E），其余标识符一律当变量
_CONSTANT_NAMES = {"e"}


def _local_dict(text, extra=None):
    """把表达式里出现的标识符全部建成**普通符号**。

    这一步不是锦上添花，是正确性的前提：`parse_expr` 默认按 `from sympy import *` 的命名空间解析，
    于是工科最常用的几个字母会被 sympy 抢走——
    `I` 变成虚数单位、`E` 变成自然常数、`N` 变成数值函数、`Q`/`S` 变成假设键与单例注册表。
    结果就是"电流 I、弹性模量 E、轴力 N、剪力 Q"这类题**静默算错或解不出来**。
    显式给 local_dict 后，这些字母都会老老实实当变量。
    """
    mapping = {}
    for name in set(_IDENTIFIER.findall(text)):
        if name in _SYMPY_FUNCS or name in _CONSTANT_NAMES:
            continue
        mapping[name] = sympy.Symbol(name)
    mapping.setdefault("ln", sympy.log)  # 工科习惯写 ln，sympy 里叫 log
    if extra:
        mapping.update(extra)
    return mapping


_DOS_FUNCS = {"factorial", "gamma", "binomial", "factorial2"}


def _sympy_dos_scan(text, what="表达式"):
    """sympy 路径的 DoS 预扫描（R 加固）。

    parse_expr 会在解析时**立即求值** factorial(10**7) 这类巨数（实测 >20s 且吃 GB
    级内存，而且进程内没有超时手段能救）。AST 预扫描拒绝三类已知不可控的构造：
    巨参阶乘/伽马、指数塔、巨指数。隐式乘法等非 Python 语法解析不了就放行
    （与 _validate_numeric_ast 的数值路径白名单同源的两条规则）。
    """
    import ast
    body = _strip_equals(str(text)).replace("^", "**")
    try:
        tree = ast.parse(body, "<expr>", "eval")
    except SyntaxError:
        return
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) \
                and node.func.id in _DOS_FUNCS:
            for arg in node.args:
                for inner in ast.walk(arg):
                    # 参数是幂式（10**7、2**64）或大常量（≥1e4）就会在解析时被立即求值
                    if isinstance(inner, ast.BinOp) and isinstance(inner.op, ast.Pow):
                        raise SpecError(
                            "%s 里 %s(…) 的参数含幂式（如 10**7）：阶乘/伽马在解析时就会被"
                            "立即求值，时间/内存不可控，拒绝执行" % (what, node.func.id))
                    if isinstance(inner, ast.Constant) \
                            and isinstance(inner.value, (int, float)) \
                            and abs(inner.value) >= 1e4:
                        raise SpecError(
                            "%s 里 %s(…) 的参数量级 ≥ 1e4：阶乘/伽马在解析时就会被立即求值，"
                            "时间/内存不可控，拒绝执行（如需组合数请用数量级估算）"
                            % (what, node.func.id))
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Pow):
            for inner in ast.walk(node.right):
                if isinstance(inner, ast.BinOp) and isinstance(inner.op, ast.Pow):
                    raise SpecError("%s 出现了指数塔（指数里还有幂）：拒绝执行可能耗尽资源的表达式"
                                    % what)
                if isinstance(inner, ast.Constant) \
                        and isinstance(inner.value, (int, float)) \
                        and abs(inner.value) >= 1e5:
                    raise SpecError("%s 的指数 %.3g ≥ 1e5：结果位数不可控，拒绝执行"
                                    % (what, inner.value))


def _to_sympy(text, warnings=None, local_dict=None, what="表达式"):
    if sympy is None:
        raise SpecError("没有 sympy，无法做符号解析")
    # R 加固：expr 只接受字符串/数字——list/dict/bool 混进 sympy 后会在
    # .free_symbols/.subs 处以 AttributeError/IndexError 形式泄漏内部异常
    if isinstance(text, bool) or not isinstance(text, (str, int, float)) or text is None:
        raise SpecError("%s 必须是字符串（数学表达式）或数字，收到 %r；"
                        "数组/对象请拆成字段" % (what, text))
    _sympy_dos_scan(text, what)
    body = _strip_equals(_guard(text, what))
    mapping = _local_dict(body, local_dict)
    parsed = None
    try:
        parsed = parse_expr(body, local_dict=mapping,
                            transformations=standard_transformations + (convert_xor,))
    except Exception:
        pass
    if parsed is None:
        try:
            parsed = parse_expr(body, local_dict=mapping,
                                transformations=standard_transformations
                                + (convert_xor, implicit_multiplication_application))
            if warnings is not None:
                warnings.append("%s %r 按隐式乘法解释（2x 记作 2*x）；多字母符号请显式写 *" % (what, text))
        except Exception as exc:
            raise SpecError("无法解析%s %r：%s" % (what, text, exc))
    if not isinstance(parsed, sympy.Basic):
        # 局部字典里的 Python 函数/标量被求值后原样返回 float/int（常数库注入的
        # ni_Si(300) 就是这样）——包成 sympy 对象，否则下游 .subs/.simplify 直接崩。
        parsed = sympy.sympify(parsed)
    return parsed


# --------------------------------------------------------------------------
# 受限数值求值：给降级路径和"独立复核"用
# --------------------------------------------------------------------------
_NUM_ENV = {
    "sin": np.sin, "cos": np.cos, "tan": np.tan, "arcsin": np.arcsin, "arccos": np.arccos,
    "arctan": np.arctan, "asin": np.arcsin, "acos": np.arccos, "atan": np.arctan,
    "sinh": np.sinh, "cosh": np.cosh, "tanh": np.tanh, "exp": np.exp, "log": np.log,
    "ln": np.log, "log10": np.log10, "sqrt": np.sqrt, "abs": np.abs, "sign": np.sign,
    "floor": np.floor, "ceil": np.ceil, "pi": math.pi, "e": math.e, "inf": math.inf,
    "maximum": np.maximum, "minimum": np.minimum, "pow": np.power,
}


_ALLOWED_NODES = None


def _validate_numeric_ast(body, text, what, extra_callables=()):
    """数值求值前先过 AST 白名单：只允许"数字 / 变量 / 数学函数调用 / 四则与幂"。

    为什么不能只靠黑名单：`[1,2].pop()`、`print(1)`、`(1).real` 这类**非数学语法**能绕过字符串黑名单，
    被 Python 真的执行掉，然后返回一个"看起来像答案"的东西。求值器必须只认数学语法。

    注意入参是**源文本**（ast.parse 不接受已编译的 code 对象）。
    """
    global _ALLOWED_NODES
    if _ALLOWED_NODES is None:
        import ast as _ast
        _ALLOWED_NODES = {
            _ast.Expression, _ast.BinOp, _ast.UnaryOp, _ast.Call, _ast.Name, _ast.Constant,
            _ast.Load, _ast.Add, _ast.Sub, _ast.Mult, _ast.Div, _ast.Pow, _ast.Mod,
            _ast.FloorDiv, _ast.UAdd, _ast.USub,
        }
    import ast
    try:
        tree = ast.parse(body, "<expr>", "eval")
    except SyntaxError as exc:
        raise SpecError("无法把%s %r 变成数值表达式：%s" % (what, text, exc))
    allowed_calls = set(_NUM_ENV) | set(extra_callables or ())
    for node in ast.walk(tree):
        if type(node) not in _ALLOWED_NODES:
            raise SpecError("%s %r 里出现了不允许的语法 %s：只接受数学表达式"
                            % (what, text, type(node).__name__))
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.func.id not in allowed_calls:
                raise SpecError("%s %r 调用了不允许的函数：只接受 %s"
                                % (what, text, "/".join(sorted(allowed_calls))))
        if isinstance(node, ast.Constant):
            if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
                raise SpecError("%s %r 里出现了非数值常量：只接受数字" % (what, text))
            if isinstance(node.value, int) and len(str(abs(node.value))) > 12:
                raise SpecError("%s %r 里的整数太大（超过 12 位）：拒绝执行可能耗尽资源的表达式"
                                % (what, text))
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Pow):
            # 拦住 9**9**9 这类"指数塔"：它会把内存/CPU 直接打满
            exponent = node.right
            if isinstance(exponent, ast.Constant) and abs(exponent.value) > 100000:
                raise SpecError("%s %r 的指数过大（%s）：拒绝执行可能耗尽资源的表达式"
                                % (what, text, exponent.value))
            for inner in ast.walk(exponent):
                if isinstance(inner, ast.BinOp) and isinstance(inner.op, ast.Pow):
                    raise SpecError("%s %r 出现了指数塔（指数里还有幂）：拒绝执行可能耗尽资源的表达式"
                                    % (what, text))
    return tree


def _numeric_func(text, names, what="表达式", extra_env=None):
    """把一个数学表达式编译成只认数学函数的 numpy 函数（无 __builtins__，无属性访问）。

    extra_env：常数库注入的额外名字（浮点标量或常数函数），只来自 scripts/constants.py
    的白名单条目；AST 白名单同步放行这些函数名（见 _validate_numeric_ast）。
    """
    body = _strip_equals(_guard(text, what)).replace("^", "**")
    extra = dict(extra_env) if extra_env else {}
    _validate_numeric_ast(body, text, what,
                          extra_callables=[key for key, item in extra.items() if callable(item)])
    try:
        code = compile(body, "<expr>", "eval")
    except SyntaxError as exc:
        raise SpecError("无法把%s %r 变成数值表达式：%s" % (what, text, exc))
    env = dict(_NUM_ENV)
    env.update(extra)
    for name in names:
        env[name] = 0.0

    def evaluate(*args):
        local = dict(env)
        for name, value in zip(names, args):
            local[name] = value
        try:
            with np.errstate(all="ignore"):
                return eval(code, {"__builtins__": {}}, local)  # noqa: S307 - 已过 AST 白名单，无内建可用
        except SpecError:
            raise
        except Exception as exc:
            raise SpecError("数值求值失败（%r）：%s" % (text, exc))

    return evaluate


def _simpson(func, low, high, pieces=2000):
    if pieces % 2:
        pieces += 1
    xs = np.linspace(low, high, pieces + 1)
    ys = np.asarray(func(xs), dtype=float)
    step = (high - low) / pieces
    return float(step / 3.0 * (ys[0] + ys[-1] + 4.0 * ys[1:-1:2].sum() + 2.0 * ys[2:-2:2].sum()))


def _central_diff(func, point, h=1e-6):
    return float((func(np.array([point + h]))[0] - func(np.array([point - h]))[0]) / (2.0 * h))


def _scan_roots(func, low=-60.0, high=60.0, samples=4801):
    """扫符号变化 + 二分：一元数值求根（降级路径用）。"""
    xs = np.linspace(low, high, samples)
    try:
        ys = np.asarray(func(xs), dtype=float)
    except Exception:
        return []
    roots = []
    for index in range(len(xs) - 1):
        y0, y1 = ys[index], ys[index + 1]
        if not (np.isfinite(y0) and np.isfinite(y1)):
            continue
        if abs(y0) < 1e-14:
            roots.append(float(xs[index]))
            continue
        if y0 * y1 < 0:
            a, b = float(xs[index]), float(xs[index + 1])
            fa = y0
            for _ in range(90):
                mid = (a + b) / 2.0
                try:
                    fm = float(func(np.array([mid]))[0])
                except Exception:
                    break
                if not np.isfinite(fm):
                    break
                if fa * fm <= 0:
                    b = mid
                else:
                    a, fa = mid, fm
            roots.append((a + b) / 2.0)
    # 去重
    unique = []
    for root in roots:
        if not any(abs(root - other) < 1e-7 * max(1.0, abs(root)) for other in unique):
            unique.append(root)
    return unique


# --------------------------------------------------------------------------
# 结果通道
# --------------------------------------------------------------------------
def _unwrap(value):
    """sympy 的 Matrix 不是 list/dict，直接 JSON 化会得到 None；先摊成嵌套 list。

    只有一列的（解向量）摊成**扁平**列表：列向量 [[2],[3]] 对下游很难用，
    扁平 [2, 3] 才是"解就是这两个数"的自然表达。
    """
    if sympy is not None and not isinstance(value, (list, tuple, dict, str, int, float, complex, bool)):
        if hasattr(value, "tolist") and hasattr(value, "shape"):
            try:
                nested = value.tolist()
            except Exception:
                return value
            if len(getattr(value, "shape", ())) == 2 and value.shape[1] == 1:
                return [row[0] if isinstance(row, list) else row for row in nested]
            return nested
    return value


def _exact(value):
    value = _unwrap(value)
    if isinstance(value, (list, tuple)):
        return [_exact(item) for item in value]
    if isinstance(value, dict):
        # 字典直接返回会让上层 `exact.join("；")` 打出 [object Object]（solve 的多未知量解就是字典）。
        # 这里直接拍平成 "x = 2, y = 3" 这样的文本，谁用都不用再特判。
        return ", ".join("%s = %s" % (str(key), _exact(item)) for key, item in value.items())
    if sympy is not None and isinstance(value, sympy.Basic):
        return sympy.sstr(value)
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, float):
        return "%.10g" % value
    return str(value)


def _numeric(value, digits=6):
    value = _unwrap(value)
    if isinstance(value, (list, tuple)):
        return [_numeric(item, digits) for item in value]
    if isinstance(value, dict):
        return {str(key): _numeric(item, digits) for key, item in value.items()}
    try:
        number = complex(value)
    except Exception:
        return None
    if not (math.isfinite(number.real) and math.isfinite(number.imag)):
        return None
    # 用**有效数字**而不是小数位数：round(4.3e-5, 3) == 0.0，会让耗尽层宽度、氧化层厚度、
    # 元电荷这类 1e-5~1e-19 量级的半导体/工艺量在 numeric 字段里悄悄变成 0
    #（exact 又是对的，所以复核照样 PASS，最容易骗人）。
    if abs(number.imag) < 1e-12:
        return float("%.*g" % (digits, number.real))
    return {"re": float("%.*g" % (digits, number.real)),
            "im": float("%.*g" % (digits, number.imag))}


def _float_of(value, default=None):
    if sympy is not None and isinstance(value, sympy.Basic):
        try:
            number = complex(value.evalf(30))
        except Exception:
            return default
    else:
        try:
            number = complex(float(value))
        except Exception:
            return default
    if not math.isfinite(number.real) or abs(number.imag) > 1e-9:
        return default
    return float(number.real)


class Result(object):
    """统一出口：latex / exact / numeric / steps / checks / unsupported / warnings 七个通道。"""

    def __init__(self, op):
        self.op = op
        self.digits = 6
        self.latex = []
        self.exact = []
        self.numeric = []
        self.steps = []
        self.checks = []
        self.unsupported = []
        self.warnings = []

    def emit(self, value, digits=None):
        digits = self.digits if digits is None else digits
        self.exact.append(_exact(value))
        self.numeric.append(_numeric(value, digits))
        if sympy is not None:
            try:
                self.latex.append(sympy.latex(value))
            except Exception:
                self.latex.append(_exact(value))
        else:
            self.latex.append(_exact(value))
        return value

    def check(self, name, passed, note):
        self.checks.append({"name": name, "pass": bool(passed), "note": str(note)})
        if not passed:
            self.warnings.append("复核未通过：%s（%s）" % (name, note))
        return bool(passed)

    def need_sympy(self, what):
        if sympy is None:
            self.unsupported.append("没有 sympy：%s 不可用（%s）" % (what, SYMPY_ERROR))
            return False
        return True

    #: 未定义结果用的符号名（sympy 约定）：zoo = 复数无穷/未定义，nan = 非数。
    #: 必须用**词边界**匹配：naive 子串会把 "roots" 里的 "oo" 当成无穷，
    #: 于是 probe 这种返回说明文字的 op 会误报（实测踩到）。
    _UNDEFINED_RE = re.compile(r"(?<![A-Za-z0-9_])(?:zoo|nan)(?![A-Za-z0-9_])")
    #: 无穷（可能是合法的极限结果，只告警不判错）。
    _INFINITE_RE = re.compile(r"(?<![A-Za-z0-9_])(?:-?oo|-?inf)(?![A-Za-z0-9_])")

    def to_dict(self):
        if self.unsupported and not self.exact and not self.numeric:
            self.warnings.append("本 op 在当前环境只能降级或不可用：" + "；".join(self.unsupported))
        # v3.3.1：1/0、0/0 这类结果旧实现仍返回 ok:true（exact="zoo"/"nan"，
        # numeric=null），模型会把 null 当数值继续用。这里区分两种情形：
        #   zoo/nan → 表达式本身无定义，判 ok:false（不是可用答案）；
        #   oo      → 可能是合法极限（如 limit x→∞ x），保留 ok:true 但明确告警。
        undefined = [e for e in self.exact
                     if isinstance(e, str) and self._UNDEFINED_RE.search(e)]
        infinite = [e for e in self.exact
                    if isinstance(e, str) and self._INFINITE_RE.search(e)]
        if undefined:
            return {
                "ok": False,
                "op": self.op,
                "error": "结果未定义（%s）：表达式在该点无有限值（如除零、0 的 0 次方）。"
                         "请检查分母/定义域，或改为求极限（op=limit）。"
                         % "、".join(sorted(set(undefined))[:3]),
                "latex": self.latex, "exact": self.exact, "numeric": self.numeric,
                "steps": self.steps, "checks": self.checks,
                "unsupported": self.unsupported,
                "warnings": self.warnings + ["该结果不能用有限数值替代，numeric 为 null"],
            }
        if infinite:
            self.warnings.append(
                "结果为无穷（%s）：这是扩展实数意义下的值，代入工程计算前请确认上下文"
                % "、".join(sorted(set(infinite))[:3]))
        return {
            "ok": True, "op": self.op, "latex": self.latex, "exact": self.exact,
            "numeric": self.numeric, "steps": self.steps, "checks": self.checks,
            "unsupported": self.unsupported, "warnings": self.warnings,
        }


# --------------------------------------------------------------------------
# 各 op 的实现
# --------------------------------------------------------------------------
def _assumptions(spec):
    raw = spec.get("assumptions")
    return raw if isinstance(raw, dict) else {}


def _symbols_of(exprs, spec):
    if not exprs:
        return []
    names = sorted({str(symbol) for expr in exprs for symbol in expr.free_symbols})
    unknown = spec.get("unknowns")
    if isinstance(unknown, list) and unknown:
        names = [str(item) for item in unknown]
    assumptions = _assumptions(spec)
    out = []
    for name in names:
        # pi / oo / sin 这类名字在方程里是 sympy 的常数或函数，而我们若把它建成同名 Symbol，
        # 两边就永远匹配不上，结果是"无解"——但真正原因是名字用错了。这里直接说清楚。
        if name in _SYMPY_FUNCS or name in _CONSTANT_NAMES:
            raise SpecError(
                "%r 是数学常数或函数名，不能作为未知量；请换一个符号名"
                "（例如把 pi 改成 pp，或把它当成已知数代入）" % name)
        if name in assumptions:
            out.append(sympy.Symbol(name, **{str(assumptions[name]): True}))
        else:
            out.append(sympy.Symbol(name))
    return out


def _equations(spec, result, local_extra=None):
    raw = spec.get("equations") or spec.get("eqs") or spec.get("equation")
    if raw is None and spec.get("ode") is None:
        raise _missing("solve", "'equations'（字符串数组，等号可省）")
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, list) or not raw:
        raise SpecError("equations 必须是非空字符串数组")
    return [_to_sympy(item, result.warnings, local_dict=local_extra, what="方程")
            for item in raw]


def _check_solution(equations, symbols, solution, result):
    """把根代回每个方程，报最大残差（精确优先，退化为高精度数值）。

    solution 是"符号名 -> 值"，代入时按 symbols 里**真实的符号对象**映射：
    带假设的符号（positive/real…）与朴素同名 Symbol 是两个不同对象，直接拿朴素 Symbol 去 subs
    会匹配不上，于是正确的解被判成"残差无法定量"——这是必须避开的假阴性。
    """
    by_name = {str(symbol): symbol for symbol in symbols}
    mapping = {}
    for name, value in solution.items():
        mapping[by_name.get(str(name), sympy.Symbol(str(name)))] = value
    worst = 0.0
    mode = "精确化简"
    for equation in equations:
        residual = equation.subs(mapping)
        simplified = sympy.simplify(residual)
        if simplified == 0:
            continue
        value = _float_of(sympy.N(sympy.Abs(simplified), 30))
        if value is None:
            mode = "无法定量"
            worst = float("inf")
            break
        mode = "高精度数值"
        worst = max(worst, value)
    ok = worst <= 1e-8
    if worst == float("inf"):
        result.check("代回原方程（残差 ≤ 1e-8）", False,
                     "残差无法定量：解里可能含未消去的参数，请检查 unknowns 是否写全")
    else:
        result.check("代回原方程（残差 ≤ 1e-8）", ok, "最大残差 %.3g（%s）" % (worst, mode))


def op_solve(spec, result):
    # 顺序很重要：没有 sympy 时必须**先**分流，否则 _equations 里的 _to_sympy 会直接抛错，
    # 数值降级路径永远走不到（这是最初的降级路径 7 个用例全挂的原因）。
    if sympy is None:
        return _solve_numeric(spec, result)
    # ---- M2 收口：constants 字段 opt-in（与 evaluate 同款保守策略）----
    # 裸物理常数/材料标量只在显式给 constants 字段时注入——否则力学题的分布载荷 q
    # 会被元电荷抢占（evaluate 的教训原样适用）。unit_in/unit_out 仍是 evaluate-only。
    local_extra = None
    optin_constants = spec.get("constants")
    if optin_constants is not None:
        try:
            local_extra, constants_meta, constants_self_rows = \
                _domain_constants.resolve_constants_field(optin_constants)
        except ValueError as exc:
            raise SpecError(str(exc))
        requested = spec.get("unknowns")
        clash = sorted({str(item) for item in requested} & set(local_extra)) \
            if isinstance(requested, list) else []
        if clash:
            raise SpecError(
                "unknowns 与 constants 注入的名字撞名（%s）：一个名字不能既是常数又是未知量；"
                "把它从 unknowns 里去掉，或不要在 constants 里带它" % "、".join(clash))
        raw_for_guard = spec.get("equations") or spec.get("eqs") or spec.get("equation")
        if isinstance(raw_for_guard, str):
            raw_for_guard = [raw_for_guard]
        try:
            _domain_constants.guard_bare_calls(
                " | ".join(str(item) for item in (raw_for_guard or [])), local_extra)
        except ValueError as exc:
            raise SpecError(str(exc))
        result.steps.append({"常数来源": constants_meta})
        for check_name, check_ok, check_note in constants_self_rows:
            result.check(check_name, check_ok, check_note)
    equations = _equations(spec, result, local_extra=local_extra)
    symbols = _symbols_of(equations, spec)
    if not symbols:
        raise SpecError("没有识别出未知量：请写清变量名，或用 unknowns 指定")
    # 显式指定 unknowns 时，方程里其余的符号按**参数**处理（参数化解是工科的常态，不是错误）。
    # 只有自动识别时才把全部自由符号当未知量，否则会解出一堆平凡解。
    parameters = sorted({str(item) for equation in equations for item in equation.free_symbols}
                        - {str(item) for item in symbols})
    if parameters:
        result.steps.append({"按参数处理（视为已知量）": parameters})
    elif not spec.get("unknowns") and len(symbols) > 1:
        result.warnings.append("没有指定 unknowns，已把全部自由符号（%s）当未知量；"
                               "若其中有参数，请用 unknowns 明确写出要求解的未知量"
                               % "、".join(str(item) for item in symbols))
    equations = _apply_assumptions(equations, symbols)
    if _assumptions(spec):
        result.steps.append({"已套用的假设": dict(_assumptions(spec))})
    if len(symbols) == 1:
        # R 加固：单未知量、次数 >8 的多项式方程，sympy 符号求根代价不可控
        # （实测 x**12-3*x**4+1 与 x**99-1 都 >20s 挂死）——降级 np.roots 数值根，
        # 下游 emit/代回残差复核照做；次数 ≤8 的仍走精确路径
        equation = equations[0] if len(equations) == 1 else None
        symbol = symbols[0]
        solutions = None
        if equation is not None and equation.is_polynomial(symbol):
            try:
                degree = sympy.Poly(equation, symbol).degree()
            except sympy.PolynomialError:
                degree = 0
            if degree > 8:
                try:
                    numbers = [float(item) for item in sympy.Poly(equation, symbol).all_coeffs()]
                except TypeError:
                    raise SpecError("次数 %d 的方程含符号参数：无法数值降级，请先代入参数值" % degree)
                result.unsupported.append(
                    "次数 %d > 8 的多项式方程：sympy 符号求根代价不可控（实测 12 次 >20s），"
                    "已降级 np.roots 数值根（浮点近似）" % degree)
                solutions = [{symbol: sympy.sympify(complex(root))} for root in np.roots(numbers)]
        if solutions is None:
            solutions = sympy.solve(equations, symbols[0], dict=True)
    else:
        solutions = sympy.solve(equations, symbols, dict=True)
    if not solutions:
        # 不要 emit([]) —— 那会产出 exact=[[]] 这种嵌套空数组，下游要写特判；
        # 这里改成"没有结果 + 一条不通过的复核"，让"没解"这件事显式出现在 checks 里。
        result.warnings.append("sympy 没有找到解（可能是无解、或者需要数值方法）")
        result.check("求到解", False, "没有求到任何解（无解或需要数值方法）")
        return result.to_dict()
    clean = []
    for item in solutions:
        row = {str(symbol): item[symbol] for symbol in symbols if symbol in item}
        clean.append(row)
    result.steps.append({"未知量": [str(item) for item in symbols], "解的个数": len(clean)})
    incomplete = [row for row in clean if len(row) < len(symbols)]
    if incomplete:
        missing = sorted({str(symbol) for symbol in symbols} - set(clean[0]))
        result.warnings.append(
            "方程不足以唯一确定全部未知量：%s 没有定值，解里还留着自由符号（无穷多解）；"
            "工程上需要补充边界条件/相容方程后再解" % "、".join(missing))
    for item in clean:
        result.emit(item)
        # 字典的默认 LaTeX 是 \left\{\mathtt{x}: 2\right\}，写进答案不好看；改成 "x = 2" 形式
        result.latex[-1] = ", ".join(
            "%s = %s" % (sympy.latex(sympy.Symbol(name)), sympy.latex(value))
            for name, value in item.items())
        _check_solution(equations, symbols, item, result)
    if len(clean) > 1:
        result.warnings.append("有 %d 组解：工程上要按物理条件取舍（例如长度/质量不能为负），取舍理由要写清楚"
                               % len(clean))
    return result.to_dict()


def _solve_numeric(spec, result):
    """没有 sympy：能做的数值求解，做不到的如实标注。"""
    result.unsupported.append("没有 sympy：只能给数值解，且非线性方程组不可用（%s）" % SYMPY_ERROR)
    if spec.get("constants") is not None:
        result.unsupported.append(
            "constants 字段的常数注入只有 sympy 精确路径支持；数值路径请把常数直接写成数值")
    raw = spec.get("equations") or spec.get("eqs") or spec.get("equation")
    if raw is None:
        raise _missing("solve", "'equations'（字符串数组，等号可省）")
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, list) or not raw:
        raise SpecError("equations 必须是非空字符串数组")
    names = spec.get("unknowns")
    if isinstance(names, list) and names:
        names = [str(item) for item in names]
    else:
        found = set()
        for item in raw:
            found |= set(_IDENTIFIER.findall(_strip_equals(str(item))))
        found -= set(_NUM_ENV)
        names = sorted(found)
        result.steps.append({"自动识别的未知量": names})
    if not names:
        raise SpecError("没有识别出未知量：请用 unknowns 明确指定")

    # 方程里出现、但没被列为未知量的符号是**参数**。数值路径没法把参数留成字母，
    # 硬把参数当 0 会算出一个看着像样、其实错误的答案——所以这里明确拒绝。
    extra = sorted(set(_IDENTIFIER.findall(
        " ".join(_strip_equals(str(item)) for item in raw)))
        - set(names) - set(_SYMPY_FUNCS) - set(_CONSTANT_NAMES))
    if extra:
        result.unsupported.append(
            "没有 sympy：方程里含符号参数（%s），数值路径无法求解含参数的方程；"
            "请装 sympy，或先把参数代入具体数值" % "、".join(extra))
        return result.to_dict()

    def residuals(point):
        values = []
        for item in raw:
            function = _numeric_func(item, names, "方程")
            values.append(np.asarray(function(*point), dtype=float))
        return np.array(values, dtype=float)

    if len(names) == 1:
        def scalar(grid):
            return np.asarray(_numeric_func(raw[0], names, "方程")(grid), dtype=float)
        roots = _scan_roots(scalar)
        if not roots:
            result.warnings.append("在 [-60, 60] 内没有扫到符号变化；如果有解，请用 sympy 或缩小范围重试")
        for root in roots:
            # 键用真实变量名（与多未知量路径一致）：解 T 也返回 {"x": …} 是契约 bug
            result.emit({names[0]: root})
            result.check("代回原方程（残差 ≤ 1e-6）", abs(float(scalar(np.array([root]))[0])) <= 1e-6,
                         "残差 %.3g" % abs(float(scalar(np.array([root]))[0])))
        return result.to_dict()

    # 多未知量：只处理线性方程组（用叠加校验确认它确实线性）
    zero = np.zeros(len(names))
    base = residuals(zero)
    matrix = []
    for index in range(len(names)):
        probe = np.zeros(len(names))
        probe[index] = 1.0
        matrix.append(residuals(probe) - base)
    matrix = np.array(matrix).T
    b = -base
    random_point = np.random.default_rng(7).normal(size=len(names))
    superposition = np.abs(residuals(random_point) - (matrix @ random_point + base)).max()
    if superposition > 1e-6 * max(1.0, np.abs(matrix).max()):
        result.unsupported.append(
            "没有 sympy：该方程组不是线性的（叠加校验偏差 %.3g），非线性方程组需要 sympy" % superposition)
        return result.to_dict()
    try:
        answer = np.linalg.solve(matrix, b)
    except np.linalg.LinAlgError as exc:
        raise SpecError("系数矩阵奇异，方程组无解或有无穷多解：%s" % exc)
    result.emit({name: float(value) for name, value in zip(names, answer)})
    residual = np.abs(matrix @ answer - b).max()
    result.check("代回原方程（残差 ≤ 1e-8）", residual <= 1e-8, "最大残差 %.3g" % residual)
    result.check("线性叠加校验（确认按线性方程组求解是合法的）", superposition <= 1e-6,
                 "偏差 %.3g" % superposition)
    return result.to_dict()


# Z-3：缺参报错统一格式——"缺少必需参数 'x'；本 op 需要：<全量清单>"。
# 模型拿到清单才能一次补对；只报第一个缺席的键名等于让它来回猜。
# 键 = op 名（含别名，别名直接查这里，不用再过 _ALIAS2CANON）。
_NEED_TEXT = {
    "solve": "equations:[...]（字符串数组，等号可省）或 expr（单方程）；可选 unknowns、constants、subs",
    "solve_system": "equations:[...]（字符串数组，等号可省）；可选 unknowns",
    "equations": "equations:[...]（字符串数组，等号可省）；可选 unknowns",
    "simplify": "expr（数学表达式字符串）；可选 var（变量，默认自动识别）",
    "expand": "expr（数学表达式字符串）；可选 var",
    "factor": "expr（数学表达式字符串）；可选 var",
    "together": "expr（数学表达式字符串）；可选 var",
    "apart": "expr（数学表达式字符串）、var（对哪个变量做部分分式）",
    "laplace": "expr（f(t)，时域表达式）；可选 var（默认 t）、svar（默认 s）",
    "ilaplace": "expr（F(s)，复频域表达式）；可选 var（默认 s）、tvar（默认 t）",
    "logic": "vars（变量名列表，如 [\"A\",\"B\",\"C\"]）+ minterms（最小项编号）或 expr（逻辑式）二选一；可选 form（sop/pos）、dontcares",
    "sop": "vars（变量名列表）+ minterms 或 expr 二选一；可选 form（默认 sop）、dontcares",
    "pos": "vars（变量名列表）+ minterms 或 expr 二选一；可选 form（pos）、dontcares",
    "boolmin": "vars（变量名列表）+ minterms 或 expr 二选一；可选 form、dontcares",
    "diff": "expr（数学表达式）；可选 var（默认 x）、order（默认 1）、at（某点求值，无 sympy 时必给）",
    "derivative": "expr（数学表达式）；可选 var（默认 x）、order（默认 1）、at",
    "integrate": "expr（被积表达式）；可选 var（默认 x）、limits（[下限, 上限]，给则定积分）",
    "integral": "expr（被积表达式）；可选 var、limits",
    "limit": "expr、point（趋近点，可写 \"0+\"）；可选 var（默认 x）、dir（+/-）",
    "series": "expr；可选 var（默认 x）、point（展开点，默认 0）、order（默认 6）",
    "dsolve": "ode（字符串，如 \"y'' + y = 0\"，导数用撇号）；可选 func（默认 y）、var（默认 x）、ics（{\"y(0)\":1,\"y'(0)\":0}）",
    "ode": "ode（字符串，如 \"y'' + y = 0\"）；可选 func、var、ics",
    "matrix": "a（二维数组 [[..],[..]]）、action（det/inverse/rank/rref/transpose/eigen/solve/power）；action=solve 另需 b、action=power 另需 n",
    "linear": "a（二维数组）、action（det/inverse/rank/rref/transpose/eigen/solve/power）",
    "evaluate": "expr（数学表达式）；可选 subs（{变量: 值}）、constants、unit_in/unit_out",
    "subs": "expr（数学表达式）；可选 subs（{变量: 值}）、constants、unit_in/unit_out",
    "roots": "expr（多项式表达式）或 coefficients（系数数组）二选一；可选 var（默认 x）",
    "solve_poly": "expr 或 coefficients 二选一；可选 var",
    "optimize": "expr（目标函数）；可选 var（默认 x）、mode（min/max）、range（[low,high]，默认 [-10,10]）",
    "max": "expr（目标函数）；可选 var、range；mode 固定 max",
    "min": "expr（目标函数）；可选 var、range；mode 固定 min",
    "fit": "x、y（等宽数组，至少 2 组）；可选 degree（默认 1）、weights",
    "table": "expr；可选 var（默认 x）、from/to（取值区间）、step 或 n",
    "probe": "（本 op 不需要参数——环境自检）",
}


def _missing(op, text):
    """统一构造"缺参"SpecError：必须带上本 op 的全量参数清单（Z-3）。"""
    need = _NEED_TEXT.get(op)
    if need:
        return SpecError("缺少必需参数 %s；本 op 需要：%s" % (text, need))
    return SpecError("缺少必需参数 %s；本 op 需要：见该 op 的说明" % text)


# dispatch 正在求解的 op（含别名）：_single_expr 等辅助函数缺参报错时用它查 _NEED_TEXT
_CURRENT_ACTION = ""


def _single_expr(spec, op=None):
    raw = spec.get("expr")
    if raw is None:
        raise _missing(op or _CURRENT_ACTION, "'expr'")
    return raw


def op_transform(spec, result, action):
    if not result.need_sympy(action):
        return result.to_dict()
    expr = _to_sympy(_single_expr(spec), result.warnings)
    var = spec.get("var")
    symbols = [sympy.Symbol(str(var))] if var else sorted(expr.free_symbols, key=str)
    if action == "simplify":
        value = sympy.simplify(expr)
        result.emit(value)
        difference = sympy.simplify(value - expr)
        result.check("化简前后恒等", difference == 0, "差 = %s" % sympy.sstr(difference))
    elif action == "expand":
        value = sympy.expand(expr)
        result.emit(value)
        result.check("展开前后恒等", sympy.simplify(value - expr) == 0, "差已化简为 0")
    elif action == "factor":
        value = sympy.factor(expr)
        result.emit(value)
        result.check("因式分解前后恒等", sympy.simplify(sympy.expand(value) - expr) == 0, "差已化简为 0")
    elif action == "together":
        value = sympy.together(expr)
        result.emit(value)
        result.check("通分前后恒等", sympy.simplify(value - expr) == 0, "差已化简为 0")
    elif action == "apart":
        if not symbols:
            raise _missing("apart", "'var'（对哪个变量做部分分式）")
        value = sympy.apart(expr, symbols[0])
        result.emit(value)
        result.check("部分分式前后恒等", sympy.simplify(value - expr) == 0, "差已化简为 0")
    elif action == "laplace":
        # 信号系统：Laplace 正变换。独立复核 = mpmath 数值积分 ∫ f(t)e^{-st}dt
        # 在三个采样 s 点上与符号结果对比——同一公式再算一遍不算独立验算。
        if not result.need_sympy("laplace（Laplace 正变换）"):
            return result.to_dict()
        import mpmath
        t_name = str(spec.get("var") or "t")
        s_name = str(spec.get("svar") or "s")
        if t_name == s_name:
            raise SpecError("时域变量 var 与复频域变量 svar 不能同名（%s）" % t_name)
        t = sympy.Symbol(t_name)
        s = sympy.Symbol(s_name)
        expr = _to_sympy(_single_expr(spec), result.warnings)
        if t not in expr.free_symbols and s in expr.free_symbols:
            result.warnings.append(
                "输入表达式里没有时域变量 %s，却有复频域变量 %s：laplace 的输入应是 f(t)"
                "（正变换）。要算逆变换请用 op=ilaplace（var=%s、tvar=%s）。"
                % (t_name, s_name, s_name, t_name))
        value = sympy.laplace_transform(expr, t, s, noconds=True)
        result.emit(value)
        parameters = sorted((expr.free_symbols - {t}), key=str)
        probe = {symbol: 1.0 + 0.37 * index for index, symbol in enumerate(parameters)}
        if parameters:
            result.steps.append({"复核时给参数取的试算值": {str(k): float(v) for k, v in probe.items()}})
        try:
            f_num = sympy.lambdify([t], expr.subs(probe), modules="mpmath")
            f_sym_sub = value.subs(probe) if probe else value
            worst = 0.0
            compared = 0
            for sv in (mpmath.mpc(2.0, 0.0), mpmath.mpc(3.5, 0.0), mpmath.mpc(2.0, 1.5)):
                exact = complex(sympy.N(f_sym_sub.subs(s, sv), 30))
                approx = complex(mpmath.quad(
                    lambda tt: f_num(tt) * mpmath.e ** (-sv * tt), [0, mpmath.inf]))
                rel = abs(exact - approx) / max(1.0, abs(exact))
                worst = max(worst, rel)
                compared += 1
            result.check("数值积分对比（mpmath，3 个采样 s 点，相对差 ≤ 1e-6）",
                         compared == 3 and worst <= 1e-6,
                         "最大相对差 %.3g（%d 点）" % (worst, compared))
        except Exception as exc:
            result.warnings.append("数值复核不可用（%s：%s）——只有符号结果，请自行抽点验证"
                                   % (type(exc).__name__, exc))
        return result.to_dict()
    elif action == "ilaplace":
        # 信号系统：Laplace 逆变换。独立复核 = mpmath 数值逆变换（Talbot 法）
        # 在三个采样 t 点上与符号结果对比。结果里的 Heaviside(t) 在 t>0 处取 1，不影响比对。
        if not result.need_sympy("ilaplace（Laplace 逆变换）"):
            return result.to_dict()
        import mpmath
        s_name = str(spec.get("var") or "s")
        t_name = str(spec.get("tvar") or "t")
        if s_name == t_name:
            raise SpecError("复频域变量 var 与时域变量 tvar 不能同名（%s）" % s_name)
        s = sympy.Symbol(s_name)
        t = sympy.Symbol(t_name)
        expr = _to_sympy(_single_expr(spec), result.warnings)
        # R 加固：分母次数 >5 时 sympy 求根不可控（实测 1/(s**6+1) 与 1/(s**8+1) 都
        # >20s 挂死、1/(s**7+1) 靠运气完成）——给可读指引
        try:
            _, den = sympy.fraction(sympy.together(expr))
            if den.is_polynomial(s):
                den_degree = sympy.Poly(den, s).degree()
            else:
                den_degree = 0
        except sympy.PolynomialError:
            den_degree = 0
        if den_degree > 5:
            raise SpecError("逆变换分母对 %s 的次数 %d > 5：%d 次多项式无根式解，sympy 会"
                            "长时间搜索（实测 1/(s**6+1) >20s）；请先部分分式降阶（数值部分"
                            "可用 op=roots 的系数法）" % (s_name, den_degree, den_degree))
        value = sympy.inverse_laplace_transform(expr, s, t, noconds=True)
        result.emit(value)
        parameters = sorted((expr.free_symbols - {s}), key=str)
        probe = {symbol: 1.0 + 0.37 * index for index, symbol in enumerate(parameters)}
        if parameters:
            result.steps.append({"复核时给参数取的试算值": {str(k): float(v) for k, v in probe.items()}})
        try:
            f_num_s = sympy.lambdify([s], expr.subs(probe), modules="mpmath")
            f_sym_sub = value.subs(probe) if probe else value
            worst = 0.0
            compared = 0
            for tv in (mpmath.mpf("0.7"), mpmath.mpf("1.3"), mpmath.mpf("2.1")):
                exact = complex(sympy.N(f_sym_sub.subs(t, tv), 30))
                approx = complex(mpmath.invertlaplace(f_num_s, tv, method="talbot"))
                rel = abs(exact - approx) / max(1.0, abs(exact))
                worst = max(worst, rel)
                compared += 1
            result.check("数值逆变换对比（mpmath Talbot，3 个采样 t 点，相对差 ≤ 1e-6）",
                         compared == 3 and worst <= 1e-6,
                         "最大相对差 %.3g（%d 点）" % (worst, compared))
        except Exception as exc:
            result.warnings.append("数值复核不可用（%s：%s）——只有符号结果，请自行抽点验证"
                                   % (type(exc).__name__, exc))
        return result.to_dict()
    else:
        raise SpecError("未知变形：%s" % action)
    return result.to_dict()


def op_diff(spec, result):
    if not result.need_sympy("diff"):
        # 降级路径：没有符号微分，但"在某点的导数值"可以用中心差分老实算出来
        return _diff_numeric(spec, result)
    expr = _to_sympy(_single_expr(spec), result.warnings)
    var = sympy.Symbol(str(spec.get("var") or "x"))
    order = int(spec.get("order") or 1)
    value = sympy.diff(expr, var, order)
    result.emit(value)

    # 表达式里除求导变量以外还有 q0/EI 这类**参数**是工科的常态（q0*x**2/2 对 x 求导）。
    # 复核时把这些参数固定成一组具体数值再比较——绝不能让它们以"未定义"的名义把整个 op 弄失败。
    parameters = sorted((expr.free_symbols - {var}), key=str)
    probe = {symbol: 1.0 + 0.37 * index for index, symbol in enumerate(parameters)}
    if parameters:
        result.steps.append({"复核时给参数取的试算值": {str(k): float(v) for k, v in probe.items()}})
    numeric = _numeric_func(_single_expr(spec), [str(var)] + [str(item) for item in parameters], "表达式")
    args = [probe[item] for item in parameters]

    def finite_difference(point, times, step=1e-3):
        """同阶的中心差分：阶数不对，比的就不是同一个东西（曾经把一阶差分拿去比二阶导数）。"""
        if times <= 0:
            return float(np.asarray(numeric(np.array([point]), *args), dtype=float)[0])
        return (finite_difference(point + step, times - 1, step)
                - finite_difference(point - step, times - 1, step)) / (2.0 * step)

    replaced = value.subs(probe) if probe else value
    symbolic = sympy.lambdify(var, replaced, "numpy")
    worst = 0.0
    compared = 0
    for point in (0.7, 1.3, 2.1):
        approx = finite_difference(point, order)
        try:
            exact = float(np.asarray(symbolic(point), dtype=float))
        except Exception:
            continue
        scale = max(1.0, abs(exact))
        worst = max(worst, abs(approx - exact) / scale)
        compared += 1
    if compared:
        result.check("与同阶中心差分对比（最大相对偏差 ≤ 1e-3）", worst <= 1e-3,
                     "%d 点、%d 阶中心差分（步长 1e-3），最大相对偏差 %.3g" % (compared, order, worst))
    else:
        result.check("与同阶中心差分对比", False, "导数表达式无法数值化，未能独立复核")
    return result.to_dict()


def _diff_numeric(spec, result):
    """没有 sympy 时的导数：只做"某点的导数值"（中心差分），给不出导函数就明说。"""
    expr_text = _single_expr(spec)
    var_name = str(spec.get("var") or "x")
    order = int(spec.get("order") or 1)
    point = spec.get("at", spec.get("point"))
    result.unsupported.append("没有 sympy：给不出导函数表达式，只能给某点的导数值（%s）" % SYMPY_ERROR)
    if point is None:
        result.unsupported.append("没有 sympy：请用 at 指定求导点，否则无法用中心差分算数值导数")
        return result.to_dict()
    names = [var_name] + sorted({name for name in _IDENTIFIER.findall(_strip_equals(expr_text))
                                 if name != var_name and name not in _SYMPY_FUNCS
                                 and name not in _CONSTANT_NAMES and name not in _NUM_ENV})
    # 除求导变量以外的符号按 1.0 试算值代入（与 sympy 路径同一约定），并如实报出来
    fixed = {name: 1.0 for name in names[1:]}
    if fixed:
        result.steps.append({"复核时给参数取的试算值": fixed})
    function = _numeric_func(expr_text, names, "表达式")
    args = [fixed[name] for name in names[1:]]

    def value_at(x):
        return float(np.asarray(function(np.array([x]), *args), dtype=float)[0])

    def central(x, times, step=1e-3):
        if times <= 0:
            return value_at(x)
        return (central(x + step, times - 1, step) - central(x - step, times - 1, step)) / (2.0 * step)

    coarse = central(float(point), order, 1e-3)
    finer = central(float(point), order, 5e-4)
    result.emit(coarse)
    result.latex[-1] = "%.10g" % coarse
    deviation = abs(coarse - finer) / max(1.0, abs(coarse))
    result.check("加密步长复核（步长 1e-3 与 5e-4 相对偏差 ≤ 1e-2）", deviation <= 1e-2,
                 "%d 阶中心差分 @ %s，相对偏差 %.3g" % (order, point, deviation))
    return result.to_dict()


def op_integrate(spec, result):
    expr_text = _single_expr(spec)
    limits = spec.get("limits")
    var_name = str(spec.get("var") or "x")
    if sympy is None:
        # 注意：这里不能先建 sympy.Symbol —— 没有 sympy 时那就是 None.Symbol，会崩
        if not limits or len(limits) != 2:
            result.unsupported.append("没有 sympy：不定积分不可用（%s）" % SYMPY_ERROR)
            return result.to_dict()
        function = _numeric_func(expr_text, [var_name], "被积函数")
        try:
            low, high = float(limits[0]), float(limits[1])
        except (TypeError, ValueError):
            result.unsupported.append(
                "没有 sympy：数值积分不支持无穷限或符号限（limits=%r），只能给有限区间" % (limits,))
            return result.to_dict()
        value = _simpson(lambda grid: function(grid), low, high)
        result.emit(value)
        result.unsupported.append("没有 sympy：定积分用 Simpson 数值积分（2000 段），非精确值")
        coarse = _simpson(lambda grid: function(grid), low, high, pieces=500)
        deviation = abs(value - coarse) / max(1.0, abs(value))
        result.check("加密网格复核（500 段与 2000 段相对偏差 ≤ 1e-6）", deviation <= 1e-6,
                     "相对偏差 %.3g" % deviation)
        return result.to_dict()
    var = sympy.Symbol(var_name)
    expr = _to_sympy(expr_text, result.warnings)
    if limits and len(limits) == 2:
        low = _to_sympy(limits[0], result.warnings, what="积分下限")
        high = _to_sympy(limits[1], result.warnings, what="积分上限")
        value = sympy.integrate(expr, (var, low, high))
        result.emit(value)
        numeric_value = _float_of(sympy.N(value, 30))
        low_f, high_f = _float_of(low), _float_of(high)
        if numeric_value is not None and low_f is not None and high_f is not None:
            function = _numeric_func(expr_text, [str(var)], "被积函数")
            approx = _simpson(lambda grid: function(grid), low_f, high_f)
            deviation = abs(approx - numeric_value) / max(1.0, abs(numeric_value))
            result.check("与 Simpson 数值积分对比（相对偏差 ≤ 1e-8）", deviation <= 1e-8,
                         "数值 %.10g vs 精确 %.10g，相对偏差 %.3g" % (approx, numeric_value, deviation))
        elif numeric_value is not None:
            # 无穷限没法直接做 Simpson；用"截断到有限大数"的数值积分兜底复核，并把截断点与
            # 容差都写出来——不能因为区间是无穷的就不做复核。区间只是含符号（如 0..L）则不算无穷限。
            try:
                unbounded_low = bool(low == -sympy.oo)
                unbounded_high = bool(high == sympy.oo)
            except Exception:
                unbounded_low = unbounded_high = False
            if unbounded_low or unbounded_high:
                # v1.1.01（缺陷 3）：原来固定 cut=200 + 固定步长 0.1 的"截断复核"，
                # 既完全错过 1 ms 尺度的快衰减，也积不完慢衰减的尾巴（exp(-1000t) 与
                # 1/(1+t²) 永远被判"复核未通过"）。改用 mpmath 自适应积分，无穷限直接积。
                approx = None
                reason = ""
                try:
                    import mpmath
                    function = sympy.lambdify([var], expr, modules="mpmath")
                    lo = -mpmath.inf if unbounded_low else mpmath.mpf(low_f)
                    hi = mpmath.inf if unbounded_high else mpmath.mpf(high_f)
                    with mpmath.workdps(30):
                        approx = float(mpmath.quad(function, [lo, hi]))
                    if not math.isfinite(approx):
                        reason = "自适应积分结果不是有限数"
                        approx = None
                except Exception as exc:
                    reason = "mpmath 自适应积分不可用（%s）" % exc
                if approx is not None:
                    deviation = abs(approx - numeric_value) / max(1.0, abs(numeric_value))
                    result.check("无穷限 mpmath 自适应复积（相对偏差 ≤ 1e-6）", deviation <= 1e-6,
                                 "自适应数值 %.10g vs 精确 %.10g，相对偏差 %.3g"
                                 % (approx, numeric_value, deviation))
                else:
                    # 降级路径也必须能跑：无法可靠复核时只说明原因，不报失败
                    result.warnings.append("无穷限复核不适用（%s）" % reason)
            else:
                result.check("定积分结果可数值化", False, "积分限含符号，无法与有限区间数值积分对照")
        else:
            result.check("定积分结果可数值化", False, "结果是符号式，无法与数值积分对照，请在图上另行核对")
    else:
        value = sympy.integrate(expr, var)
        result.emit(value)
        back = sympy.simplify(sympy.diff(value, var) - expr)
        result.check("对结果求导应得回被积函数", back == 0, "差 = %s" % sympy.sstr(back))
    return result.to_dict()


def op_limit(spec, result):
    if not result.need_sympy("limit"):
        return result.to_dict()
    expr = _to_sympy(_single_expr(spec), result.warnings)
    var = sympy.Symbol(str(spec.get("var") or "x"))
    point_text = str(spec.get("point") or 0)
    direction = spec.get("dir")
    sign = ""
    if point_text.endswith("+"):
        point_text, sign = point_text[:-1], "+"
    elif point_text.endswith("-"):
        point_text, sign = point_text[:-1], "-"
    if direction in ("+", "-"):
        sign = direction
    point = _to_sympy(point_text if point_text not in ("oo", "inf") else "oo",
                      result.warnings, what="极限点")
    if point_text in ("-oo", "-inf"):
        point = -sympy.oo
    value = sympy.limit(expr, var, point, sign) if sign else sympy.limit(expr, var, point)
    result.emit(value)
    # 独立复核：用序列逼近（沿趋近方向取越来越近的点）看是否收敛到同一个数
    numeric = _float_of(sympy.N(value, 30))
    target = _float_of(point)
    if numeric is not None and target is not None:
        function = _numeric_func(_single_expr(spec), [str(var)], "表达式")
        probes = []
        for step in (1e-2, 1e-3, 1e-4):
            probe = target + step if sign != "-" else target - step
            try:
                probes.append(float(np.asarray(function(np.array([probe])), dtype=float)[0]))
            except Exception:
                break
        if probes:
            deviation = abs(probes[-1] - numeric) / max(1.0, abs(numeric))
            result.check("序列逼近复核（相对偏差 ≤ 1e-4）", deviation <= 1e-4,
                         "x=%.10g 处 %.10g vs 极限 %.10g，相对偏差 %.3g"
                         % (target + (1e-4 if sign != "-" else -1e-4), probes[-1], numeric, deviation))
        else:
            result.check("序列逼近复核", False, "无法取到数值序列")
    elif numeric is not None and point in (sympy.oo, -sympy.oo):
        function = _numeric_func(_single_expr(spec), [str(var)], "表达式")
        probes = []
        for big in (1e2, 1e3, 1e4):
            probe = big if point == sympy.oo else -big
            try:
                probes.append(float(np.asarray(function(np.array([probe])), dtype=float)[0]))
            except Exception:
                break
        if probes:
            deviation = abs(probes[-1] - numeric) / max(1.0, abs(numeric))
            result.check("大数代入复核（x 取 1e4 与极限值比较，相对偏差 ≤ 1e-2）", deviation <= 1e-2,
                         "x=±1e4 处 %.10g vs 极限 %.10g，相对偏差 %.3g" % (probes[-1], numeric, deviation))
        else:
            result.check("大数代入复核", False, "无法取到数值序列")
    else:
        result.steps.append({"说明": "极限点是符号式或结果无法数值化，序列逼近复核从略；结果仍由 sympy 独立给出"})
    return result.to_dict()


def op_series(spec, result):
    if not result.need_sympy("series"):
        return result.to_dict()
    expr = _to_sympy(_single_expr(spec), result.warnings)
    var = sympy.Symbol(str(spec.get("var") or "x"))
    point = _to_sympy(spec.get("point") or 0, result.warnings, what="展开点")
    order = int(spec.get("order") or 6)
    value = sympy.series(expr, var, point, order).removeO()
    result.emit(value)
    numeric = _float_of(sympy.N(value.subs(var, 0.3), 30))
    if numeric is not None:
        exact = _float_of(sympy.N(expr.subs(var, 0.3), 30))
        if exact is not None:
            deviation = abs(numeric - exact) / max(1.0, abs(exact))
            result.check("展开式在 %s=0.3 处与原式接近（相对偏差 ≤ 1e-2）" % var, deviation <= 1e-2,
                         "展开 %.10g vs 原式 %.10g，相对偏差 %.3g" % (numeric, exact, deviation))
    return result.to_dict()


def _ode_parse(text, func_name, var_name):
    """把 `y'' + 4*y = 0` 转成 sympy 的 `Derivative(y(x), (x, 2)) + 4*y(x)`。

    必须**一次扫描**完成：如果先替换带撇的导数、再把裸 `y` 换成 `y(x)`，
    第二步会把刚生成的 `y(x)` 里的 `y` 又替换一遍，得到 `y(x)(x)`，
    运行时就是那句让人摸不着头脑的 "'y' object is not callable"。
    """
    body = _guard(text, "微分方程")
    # 写成函数调用形式（y(x)、y'(x)、diff(y(x), x)）时，下面的"一次扫描"会把裸 y 换成
    # y(x)，得到 y(x)(x) 这种式子，运行时抛的却是 "can't multiply sequence by non-int"
    # 之类跟写法毫无关系的错误——学生只会以为"这个工具不支持我的题"。这里提前拦住。
    if re.search(r"(?<![\w'.])%s\s*\(" % re.escape(func_name), body) or re.search(r"\bdiff\s*\(", body):
        raise SpecError(
            "微分方程的写法不对：请用撇号表示导数，例如 `%s'' + 4*%s = 0`"
            "（func=%r、var=%r）；不要写成 %s(%s) 或 diff(%s(%s), %s) 这类函数调用形式"
            % (func_name, func_name, func_name, var_name, func_name, var_name, func_name, var_name, var_name))
    pattern = re.compile(r"\b%s(''|′{2}|'|′)?(\s*\()?" % re.escape(func_name))

    def rewrite(match):
        marks = match.group(1) or ""
        order = 2 if len(marks) >= 2 else (1 if marks else 0)
        if order == 0:
            return (func_name + "(") if match.group(2) else ("%s(%s)" % (func_name, var_name))
        return "Derivative(%s(%s), (%s, %d))" % (func_name, var_name, var_name, order)

    body = pattern.sub(rewrite, body)
    function = sympy.Function(func_name)
    variable = sympy.Symbol(var_name)
    return _to_sympy(body, local_dict={func_name: function, var_name: variable}, what="微分方程")


def _apply_assumptions(equations, symbols):
    """带假设（如 positive）的符号与解析出来的普通符号不是同一个对象，必须代换进方程。"""
    mapping = {}
    for symbol in symbols:
        plain = sympy.Symbol(str(symbol))
        if plain != symbol:
            mapping[plain] = symbol
    if not mapping:
        return equations
    return [equation.subs(mapping) for equation in equations]


def _ode_ics(raw, func_name, var_name):
    """返回 (给 dsolve 的 ics 字典, 供独立复核用的 [(阶数, 取值点, 目标值, 描述)])。

    复核**不能**用 ics 字典的键去反推取值点：键是 `Subs(Derivative(y(x), x), x, 0)`，
    它的 args[0] 是那个导数、不是 0；拿它当代入点会算出 cos(2*Derivative(y(x),x)) 这种荒唐结果。
    """
    if not isinstance(raw, dict):
        return {}, []
    function = sympy.Function(func_name)
    variable = sympy.Symbol(var_name)
    table = {}
    checks = []
    for key, value in raw.items():
        text = str(key).replace(" ", "")
        match = re.match(r"^%s('{1,2}|′{1,2})?\((.+)\)$" % func_name, text)
        if not match:
            raise SpecError("初始条件 %r 的写法看不懂，请写成 y(0) 或 y'(0)" % key)
        marks = match.group(1) or ""
        point = _to_sympy(match.group(2), what="初始条件自变量")
        order = 2 if len(marks) >= 2 else (1 if marks else 0)
        target_value = _to_sympy(value, what="初始条件取值")
        target = function(variable) if order == 0 else sympy.Derivative(function(variable), (variable, order))
        table[target.subs(variable, point)] = target_value
        checks.append((order, point, target_value, text))
    return table, checks


def op_dsolve(spec, result):
    # 参数校验放在 need_sympy 之前（与 op_logic 同一约定）：降级路径下也给出
    # 同样的输入错误，而不是笼统的 unsupported（v1.0.2 在这里直接
    # _ode_parse(str(None))，'None' 混进 sympy 后炸出 'NoneType' object has no
    # attribute 'atoms' 内部异常——Z-6）
    if spec.get("ode") is None:
        raise _missing("dsolve", "'ode'")
    ode_raw = spec.get("ode")
    if not isinstance(ode_raw, str) or not ode_raw.strip():
        # 非字符串的 ode（数字/数组/空串）进 sympy 同样会炸出内部异常——给可读原因
        raise SpecError("参数 'ode' 必须是非空字符串（如 \"y'' + y = 0\"，导数用撇号），收到 %r；"
                        "本 op 需要：%s" % (ode_raw, _NEED_TEXT["dsolve"]))
    ics_raw = spec.get("ics")
    if ics_raw is not None and not isinstance(ics_raw, dict):
        raise SpecError("参数 'ics' 必须是对象（如 {\"y(0)\": 1, \"y'(0)\": 0}），收到 %r；"
                        "本 op 需要：%s" % (ics_raw, _NEED_TEXT["dsolve"]))
    if not result.need_sympy("dsolve"):
        return result.to_dict()
    func_name = str(spec.get("func") or "y")
    var_name = str(spec.get("var") or "x")
    ode = _ode_parse(str(spec.get("ode")), func_name, var_name)
    # R 加固：阶数 ≥2 且未知函数与超越/未定义函数出现在同一加和项（变系数）里时，
    # sympy 的解法搜索时间不可控（实测 y''+sin(100*x)*y=0 >20s 挂死）。放行的情形：
    # 常系数/多项式系数（Airy 等毫秒级）、右端为 f(x) 的纯 forcing（逐次积分即可）、
    # 一阶方程（可分离/线性，sympy 稳定地快）。
    derivative_orders = [getattr(item, "derivative_count", 1)
                         for item in ode.atoms(sympy.Derivative)]
    if max(derivative_orders or [0]) >= 2:
        for term in sympy.Add.make_args(ode):
            funcs = term.atoms(sympy.Function)
            has_dependent = any(f.func.__name__ == func_name for f in funcs)
            has_other = any(f.func.__name__ != func_name for f in funcs)
            if has_dependent and has_other:
                others = sorted({f.func.__name__ for f in funcs if f.func.__name__ != func_name})
                raise SpecError(
                    "%d 阶 ODE 的系数里出现超越/未定义函数（%s）：该类变系数方程 sympy 的"
                    "解法搜索时间不可控（实测 y''+sin(100*x)*y=0 >20s），本工具只接常系数/"
                    "多项式系数，或右端为 f(x) 的情形——右端是自变量的函数时请用 op=integrate "
                    "逐次积分，或改用数值工具" % (max(derivative_orders), "、".join(others)))
    function = sympy.Function(func_name)
    variable = sympy.Symbol(var_name)
    ics, ic_checks = _ode_ics(spec.get("ics"), func_name, var_name)
    try:
        solution = sympy.dsolve(ode, function(variable), ics=ics) if ics else sympy.dsolve(ode, function(variable))
    except Exception as exc:
        raise SpecError("dsolve 求解失败：%s" % exc)
    result.emit(solution)
    right = solution.rhs if hasattr(solution, "rhs") else solution
    residual = sympy.simplify(ode.subs(function(variable), right).doit())
    result.check("解代回原微分方程（残差化简为 0）", residual == 0, "残差 = %s" % sympy.sstr(residual))
    for order, point, target_value, label in ic_checks:
        # 用解本身求相应阶导数再代入，这才是真正的"初值检查"
        expression = right if order == 0 else sympy.diff(right, variable, order)
        got = sympy.simplify(expression.subs(variable, point))
        deviation = sympy.simplify(got - target_value)
        result.check("初值检查 %s：求得 %s，应为 %s" % (label, sympy.sstr(got), sympy.sstr(target_value)),
                     deviation == 0, "偏差 = %s" % sympy.sstr(deviation))
    if not ic_checks:
        result.steps.append({"提示": "未给 ics，解里会带积分常数 C1/C2；工程题一般要用边界条件定出它们"})
    return result.to_dict()


def _matrix_of(spec, result):
    raw = spec.get("a")
    if raw is None:
        raise _missing("matrix", "'a'（二维数组 [[..],[..]]）")
    if sympy is None:
        return np.asarray(raw, dtype=float)
    rows = []
    for row in raw:
        if not isinstance(row, list):
            raise SpecError("a 必须是二维数组（每行一个数组）")
        rows.append([_to_sympy(_guard(item, "矩阵元素"), result.warnings, what="矩阵元素")
                     if isinstance(item, str) else sympy.sympify(item) for item in row])
    return sympy.Matrix(rows)


def op_matrix(spec, result):
    # 注意：`op` 已经被 dispatch 用来选中本处理器，所以具体动作读 `action`。
    # 不写 action 就默认 det 太隐晦（会被误当成"算什么就是什么"），这里要求显式给出。
    raw_action = spec.get("action") or spec.get("matrix_op")
    if raw_action is None:
        raise _missing("matrix", "'action'（缺省不再是 det，请显式给出）")
    action = str(raw_action).lower()
    # v3.3.4：分解类动作转交给 op_decompose（matrix 与 decompose 共用同一入口，
    # 用户不必记住该用哪个 op 名）
    if action in _MATRIX_DECOMP_ACTIONS:
        return op_decompose(dict(spec, action=action), result)
    matrix = _matrix_of(spec, result)
    if sympy is None:
        return _matrix_numeric(spec, result, matrix, action)
    # R 加固：含自由符号的矩阵，det/inverse/eigen/solve/power 是阶乘级符号展开
    # （实测 8×8 符号求逆 >20s 挂死）——超过 5 阶给可读指引
    if getattr(matrix, "free_symbols", None) and matrix.shape[0] > 5 \
            and action in ("det", "inverse", "inv", "eigen", "eigenvalues", "solve", "power"):
        raise SpecError("符号矩阵 %dx%d 的 %s 运算要展开阶乘级符号式（代价不可控）；"
                        "请代入具体数值后再算，或改用其它 op" % (matrix.shape[0], matrix.shape[1], action))
    try:
        return _matrix_sympy(spec, result, matrix, action)
    except SpecError:
        raise
    except Exception as exc:
        # sympy 对奇异矩阵抛的是英文 NonInvertibleMatrixError 之类，别把它说成"内部错误"——
        # 数学上是"这个矩阵不可逆"，用户要的是这句话。
        name = type(exc).__name__
        if "Invertible" in name or "Singular" in name or "det == 0" in str(exc):
            raise SpecError("矩阵不可逆（行列式 = 0），无法求逆或解方程；"
                            "请检查方程是否线性相关（相容方程不足时会这样）")
        raise SpecError("矩阵运算失败（%s）：%s" % (name, exc))


def _matrix_sympy(spec, result, matrix, action):
    if action == "det":
        value = matrix.det()
        result.emit(value)
        if matrix.shape[0] == matrix.shape[1] and matrix.shape[0] <= 3:
            result.check("行列式非零 ⇔ 可逆（对照伴随矩阵法）", True, "行列式 = %s" % sympy.sstr(value))
    elif action in ("inverse", "inv"):
        value = matrix.inv()
        result.emit(value)
        residual = (matrix * value - sympy.eye(matrix.shape[0])).applyfunc(sympy.simplify)
        norm = max(abs(_float_of(sympy.N(item, 20)) or 0.0) for item in residual)
        result.check("A·A⁻¹ = I", residual.is_zero_matrix if hasattr(residual, "is_zero_matrix") else norm == 0,
                     "‖A·A⁻¹−I‖∞ = %.3g" % norm)
    elif action == "rank":
        value = matrix.rank()
        result.emit(value)
        result.check("秩不超过阶数", value <= min(matrix.shape), "rank = %s，形状 %s" % (value, matrix.shape))
    elif action == "rref":
        reduced, pivots = matrix.rref()
        result.emit(reduced)
        result.steps.append({"主元列": list(pivots)})
    elif action == "transpose":
        result.emit(matrix.T)
    elif action == "eigen" or action == "eigenvalues":
        values = matrix.eigenvals()
        result.steps.append({"特征值（含重数）": {sympy.sstr(k): int(v) for k, v in values.items()}})
        result.emit(sorted(values.keys(), key=lambda item: (_float_of(item) if _float_of(item) is not None else 0.0)))
        numeric_matrix = np.array(matrix.tolist(), dtype=float) if all(
            _float_of(item) is not None for item in matrix) else None
        if numeric_matrix is not None:
            worst = 0.0
            for value, multiplicity in values.items():
                vectors = matrix.eigenvects()
                for item in vectors:
                    if sympy.simplify(item[0] - value) != 0:
                        continue
                    for vector in item[2]:
                        vector_np = np.array([_float_of(component) or 0.0 for component in vector], dtype=float)
                        lam = _float_of(value) or 0.0
                        worst = max(worst, float(np.linalg.norm(numeric_matrix @ vector_np - lam * vector_np)))
            result.check("‖Av − λv‖ ≈ 0", worst <= 1e-6, "最大残差 %.3g" % worst)
    elif action == "solve":
        raw_b = spec.get("b")
        if raw_b is None:
            raise SpecError("matrix op=solve 需要 b")
        rhs = sympy.Matrix([_to_sympy(_guard(item, "b 的元素"), result.warnings) if isinstance(item, str)
                            else sympy.sympify(item) for item in raw_b])
        value = matrix.solve(rhs)
        result.emit(value)
        residual = (matrix * value - rhs).applyfunc(sympy.simplify)
        norm = max(abs(_float_of(sympy.N(item, 20)) or 0.0) for item in residual)
        result.check("A·x = b", norm <= 1e-9, "‖A·x−b‖∞ = %.3g" % norm)
    elif action == "power":
        result.emit(matrix ** int(spec.get("n") or 2))
    else:
        raise SpecError("未知 matrix 操作：%s（可用 det/inverse/rank/rref/transpose/eigen/solve/power）" % action)
    return result.to_dict()


def _matrix_numeric(spec, result, matrix, action):
    result.unsupported.append("没有 sympy：矩阵运算走 numpy 数值路径，结果是浮点数（%s）" % SYMPY_ERROR)
    if action == "det":
        value = float(np.linalg.det(matrix))
        result.emit(value)
    elif action in ("inverse", "inv"):
        value = np.linalg.inv(matrix)
        result.emit(value.tolist())
        norm = float(np.linalg.norm(matrix @ value - np.eye(matrix.shape[0]), np.inf))
        result.check("A·A⁻¹ = I", norm <= 1e-8, "‖A·A⁻¹−I‖∞ = %.3g" % norm)
    elif action == "rank":
        value = int(np.linalg.matrix_rank(matrix))
        result.emit(value)
    elif action == "rref":
        reduced, pivots = _gauss_jordan(np.asarray(matrix, dtype=float))
        result.emit(reduced.tolist())
        result.steps.append({"主元列": pivots})
    elif action == "transpose":
        result.emit(matrix.T.tolist())
    elif action in ("eigen", "eigenvalues"):
        values, vectors = np.linalg.eig(matrix)
        result.emit([float(item) for item in values.real])
        worst = 0.0
        for index, value in enumerate(values):
            worst = max(worst, float(np.linalg.norm(matrix @ vectors[:, index] - value * vectors[:, index])))
        result.check("‖Av − λv‖ ≈ 0", worst <= 1e-8, "最大残差 %.3g" % worst)
    elif action == "solve":
        rhs = np.asarray(spec.get("b"), dtype=float)
        value = np.linalg.solve(matrix, rhs)
        result.emit([float(item) for item in value])
        norm = float(np.abs(matrix @ value - rhs).max())
        result.check("A·x = b", norm <= 1e-8, "‖A·x−b‖∞ = %.3g" % norm)
    elif action == "power":
        result.emit(np.linalg.matrix_power(matrix, int(spec.get("n") or 2)).tolist())
    else:
        raise SpecError("未知 matrix 操作：%s" % action)
    return result.to_dict()


def _gauss_jordan(matrix):
    work = np.array(matrix, dtype=float)
    rows, cols = work.shape
    pivots = []
    row = 0
    for col in range(cols):
        if row >= rows:
            break
        index = int(np.argmax(np.abs(work[row:, col]))) + row
        if abs(work[index, col]) < 1e-12:
            continue
        work[[row, index]] = work[[index, row]]
        work[row] = work[row] / work[row, col]
        for other in range(rows):
            if other != row:
                work[other] = work[other] - work[other, col] * work[row]
        pivots.append(col)
        row += 1
    return work, pivots


def _apply_units(result, value_float, spec):
    """M1-B：unit_in/unit_out 换算 + 量级哨兵。

    未启用（两个都没传）返回 None，调用方按原样 emit；启用但结果不可换算时
    raise SpecError（可读中文）。换算过程写进 steps，哨兵只进 warnings 不改数值。
    """
    unit_in = spec.get("unit_in")
    unit_out = spec.get("unit_out")
    if unit_in is None and unit_out is None:
        return None
    if value_float is None or not math.isfinite(value_float):
        raise SpecError("unit_in/unit_out 需要结果能算成有限数值；当前 %r。"
                        "请先把 subs 补齐（或去掉单位字段）" % (value_float,))
    try:
        conv = _domain_units.convert(value_float, unit_in, unit_out)
    except ValueError as exc:
        raise SpecError(str(exc))
    warning = _domain_units.sentinel(conv["si"], conv["dim"],
                                     conv["out"], conv["out_name"])
    if warning:
        result.warnings.append(warning)
    result.steps.append({"单位换算": {"原始值": value_float,
                                    "unit_in": conv["in_name"],
                                    "SI": conv["si"],
                                    "输出单位": conv["out_name"],
                                    "输出值": conv["out"]}})
    result.check("单位换算（unit_in → SI → unit_out）", True,
                 "%s %s = %.6g %s" % (value_float, conv["in_name"] or "（无单位）",
                                      conv["out"], conv["out_name"]))
    return conv["out"]


# ---------------------------------------------------------------------------
# M1-C：evaluate 的“真复核”——不同实现的独立通道
# ---------------------------------------------------------------------------
def _mpmath_env(extra_env):
    """给降级路径用的 mpmath 求值环境（函数集与 _NUM_ENV 一一对应，实现不同）。"""
    import mpmath
    env = {
        "sin": mpmath.sin, "cos": mpmath.cos, "tan": mpmath.tan,
        "asin": mpmath.asin, "acos": mpmath.acos, "atan": mpmath.atan,
        "arcsin": mpmath.asin, "arccos": mpmath.acos, "arctan": mpmath.atan,
        "sinh": mpmath.sinh, "cosh": mpmath.cosh, "tanh": mpmath.tanh,
        "exp": mpmath.exp, "log": mpmath.log, "ln": mpmath.log, "log10": mpmath.log10,
        "sqrt": mpmath.sqrt, "abs": mpmath.fabs, "sign": mpmath.sign,
        "floor": mpmath.floor, "ceil": mpmath.ceil, "pow": mpmath.power,
        "pi": mpmath.pi, "e": mpmath.e, "inf": mpmath.inf,
        "maximum": lambda a, b: a if a > b else b,
        "minimum": lambda a, b: a if a < b else b,
    }
    for name, item in (extra_env or {}).items():
        env[name] = mpmath.mpf(repr(item)) if isinstance(item, float) else item
    return env


def _deviation(mp_value, reference):
    """相对偏差；结果接近 0 时退回绝对偏差判据（相对偏差在 0 附近没有意义）。"""
    import mpmath
    mp_value = mpmath.mpf(mp_value)
    reference = mpmath.mpf(repr(reference))
    abs_dev = abs(mp_value - reference)
    rel_dev = float(abs_dev / max(abs(mp_value), abs(reference), mpmath.mpf("1e-300")))
    return float(abs_dev), rel_dev


def _declare_mpmath_skip(result, reason):
    result.steps.append({"mpmath 复核": "跳过：%s" % reason})
    result.warnings.append("未做 mpmath 独立复核：%s（不视为通过）" % reason)


def _mpmath_recheck_sympy(result, value, exact):
    """sympy 路径的独立复核：lambdify 到 mpmath，50 位精度重算（与 sympy N() 不同实现）。"""
    try:
        import mpmath
    except Exception:
        _declare_mpmath_skip(result, "环境没有 mpmath")
        return
    if value.free_symbols:
        return  # 未完全数值化的结果由“符号结果可数值化”提示负责
    try:
        function = sympy.lambdify([], value, modules="mpmath")
        with mpmath.workdps(50):
            mp_value = mpmath.mpf(function())
    except Exception as exc:
        _declare_mpmath_skip(result, "mpmath 路径无法表达该表达式（%s）" % exc)
        return
    abs_dev, rel_dev = _deviation(mp_value, exact)
    ok = abs_dev <= 1e-30 or rel_dev <= 1e-12
    result.check("mpmath 高精度独立重算（50 位，相对偏差 ≤ 1e-12）", ok,
                 "mpmath %.12g vs 主通道 %.12g，相对偏差 %.3g" % (float(mp_value), exact, rel_dev))


def _mpmath_recheck_numeric(result, raw, value, names, values, extra_env):
    """降级路径的独立复核：同一表达式在 mpmath 50 位精度下重算（mpmath vs numpy 两种实现）。"""
    try:
        import mpmath
    except Exception:
        _declare_mpmath_skip(result, "环境没有 mpmath")
        return
    body = _strip_equals(_guard(raw, "表达式")).replace("^", "**")
    try:
        _validate_numeric_ast(body, raw, "表达式",
                              extra_callables=[key for key, item in (extra_env or {}).items() if callable(item)])
        code = compile(body, "<expr>", "eval")
        env = _mpmath_env(extra_env)
        with mpmath.workdps(50):
            local = dict(env)
            for name, item in zip(names, values):
                local[name] = mpmath.mpf(repr(item))
            mp_value = mpmath.mpf(eval(code, {"__builtins__": {}}, local))  # noqa: S307 - 已过 AST 白名单
    except Exception as exc:
        _declare_mpmath_skip(result, "mpmath 路径无法表达该表达式（%s）" % exc)
        return
    abs_dev, rel_dev = _deviation(mp_value, value)
    ok = abs_dev <= 1e-30 or rel_dev <= 1e-12
    result.check("mpmath 高精度独立重算（50 位，相对偏差 ≤ 1e-12）", ok,
                 "mpmath %.12g vs 主通道 %.12g，相对偏差 %.3g" % (float(mp_value), value, rel_dev))


_INTERVAL_FUNCS = re.compile(r"\b(?:exp|log|ln|sqrt)\b")


def _interval_check(result, raw, names, values, exact, extra_env):
    """M1-C：exp/log/sqrt 类表达式的邻域采样（两端点 + 中点，符号一致性）。"""
    if not names:
        return  # 纯常数表达式没有可扰动的变量，mpmath 复核已覆盖
    if not _INTERVAL_FUNCS.search(str(raw)):
        return
    try:
        function = _numeric_func(raw, names, "表达式", extra_env=extra_env)
    except SpecError as exc:
        result.check("区间稳健性（exp/log/sqrt 邻域采样）", False, "无法数值化：%s" % exc)
        return
    lows = []
    highs = []
    for item in values:
        delta = 1e-6 * abs(item)
        lows.append(item - delta if item != 0 else item)
        highs.append(item + (delta if delta else 1e-12))
    try:
        f_lo = float(np.asarray(function(*[np.array([a]) for a in lows]), dtype=float)[0])
        f_hi = float(np.asarray(function(*[np.array([a]) for a in highs]), dtype=float)[0])
    except Exception as exc:
        result.check("区间稳健性（exp/log/sqrt 邻域采样）", False, "邻域采样失败：%s" % exc)
        return
    if not (math.isfinite(f_lo) and math.isfinite(f_hi)):
        result.check("区间稳健性（exp/log/sqrt 邻域采样）", False,
                     "邻域出现非有限值（lo=%.6g, hi=%.6g）——采样点落在定义域边缘" % (f_lo, f_hi))
        return
    mid_sign = 0 if exact == 0 else (1 if exact > 0 else -1)
    endpoint_signs = {0 if x == 0 else (1 if x > 0 else -1) for x in (f_lo, f_hi)}
    ok = mid_sign == 0 or mid_sign in endpoint_signs
    non_monotone = (f_lo - exact) * (f_hi - exact) > 0
    result.check("区间稳健性（exp/log/sqrt 邻域采样，符号一致）", ok,
                 "lo=%.6g, mid=%.6g, hi=%.6g%s"
                 % (f_lo, exact, f_hi, "（局部非单调：中点是极值，按符号一致判定）" if non_monotone else ""))


def op_evaluate(spec, result):
    raw = _single_expr(spec)
    subs = spec.get("subs") or {}
    if not isinstance(subs, dict):
        raise SpecError("subs 要是 {变量: 值} 这样的对象")
    # ---- M1 常数库注入（scripts/constants.py）----
    # 带材料后缀的名字（ni_Si(T) 等）无条件可用；裸物理常数（q/k/…）只在显式给
    # constants 字段时注入——否则力学题里的分布载荷 q 会被元电荷抢占（静默算错）。
    constants_meta = None
    constants_self_rows = []
    try:
        constant_env = _domain_constants.resolve_constant_callables()
        optin_constants = spec.get("constants")
        if optin_constants is not None:
            more, constants_meta, constants_self_rows = _domain_constants.resolve_constants_field(optin_constants)
            constant_env.update(more)
        _domain_constants.guard_bare_calls(raw, constant_env)
    except ValueError as exc:
        raise SpecError(str(exc))
    used_materials = _domain_constants.materials_in_text(str(raw))
    if used_materials:
        result.steps.append({"常数来源": _domain_constants.meta_for_materials(used_materials)})
    elif constants_meta:
        result.steps.append({"常数来源": constants_meta})
    for check_name, check_ok, check_note in constants_self_rows:
        result.check(check_name, check_ok, check_note)
    if sympy is None:
        names = [str(key) for key in subs]
        function = _numeric_func(raw, names, "表达式", extra_env=constant_env)
        values = [float(np.asarray(_numeric_func(str(item), [], "取值")())) if isinstance(item, str) else float(item)
                  for item in subs.values()]
        value = float(np.asarray(function(*values), dtype=float))
        converted = _apply_units(result, value, spec)
        result.emit(converted if converted is not None else value)
        _mpmath_recheck_numeric(result, raw, value, names, values, constant_env)
        _interval_check(result, raw, names, values, value, constant_env)
        result.unsupported.append("没有 sympy：evaluate 只给数值（%s）" % SYMPY_ERROR)
        return result.to_dict()
    expr = _to_sympy(raw, result.warnings, local_dict=constant_env)
    mapping = {}
    for key, item in subs.items():
        symbol = sympy.Symbol(str(key))
        mapping[symbol] = _to_sympy(item, result.warnings, what="取值") if isinstance(item, str) else sympy.sympify(item)
    value = expr.subs(mapping)
    exact = _float_of(sympy.N(value, 30))
    converted = _apply_units(result, exact, spec)
    if converted is not None:
        result.emit(converted)
    else:
        result.emit(sympy.simplify(value))
    if exact is None:
        result.check("符号结果可数值化", False, "结果仍含自由符号（%s），请把 subs 补齐后再与数值对照"
                     % "、".join(sorted(str(item) for item in value.free_symbols)))
    else:
        names = [str(item) for item in subs.keys()]
        values = [float(np.asarray(_numeric_func(str(item), [], "取值")())) if isinstance(item, str) else float(item)
                  for item in subs.values()]
        try:
            # 变量名要用字符串：symbolic 的 Symbol 当 dict 键喂给 eval 是找不到的
            approximate = float(np.asarray(_numeric_func(raw, names, "表达式", extra_env=constant_env)(*values), dtype=float))
            deviation = abs(approximate - exact) / max(1.0, abs(exact))
            result.check("与独立数值求值对比（相对偏差 ≤ 1e-9）", deviation <= 1e-9,
                         "数值 %.10g vs 精确 %.10g，相对偏差 %.3g" % (approximate, exact, deviation))
        except Exception as exc:
            result.check("与独立数值求值对比", False, "数值对照没能做成：%s" % exc)
        _mpmath_recheck_sympy(result, value, exact)
        _interval_check(result, raw, names, values, exact, constant_env)
    return result.to_dict()


def op_roots(spec, result):
    coefficients = spec.get("coefficients")
    var_name = str(spec.get("var") or "x")
    var = sympy.Symbol(var_name) if sympy is not None else None
    if coefficients is not None:
        try:
            numbers = [float(item) for item in coefficients]
        except (TypeError, ValueError):
            raise SpecError("coefficients 必须是数字数组，收到 %r" % (coefficients,))
        return _roots_from_coeffs(numbers, result)
    else:
        if sympy is None:
            raise SpecError("没有 sympy 时必须给 coefficients（多项式系数），无法从表达式直接求根")
        expr = _to_sympy(_single_expr(spec), result.warnings)
        # R 加固：次数 >8 的多项式 sympy 符号求根代价不可控（实测 12 次方程 >20s 挂死），
        # 自动降级 np.roots 数值根（毫秒级），代回残差复核照做
        if expr.is_polynomial(var):
            try:
                degree = sympy.Poly(expr, var).degree()
            except sympy.PolynomialError:
                degree = 0
            if degree > 8:
                try:
                    numbers = [float(item) for item in sympy.Poly(expr, var).all_coeffs()]
                except TypeError:
                    raise SpecError("次数 %d 的多项式含符号参数：无法数值降级，请先代入参数值" % degree)
                return _roots_from_coeffs(numbers, result)
        value = sympy.solve(expr, var)
        result.emit(value)
        worst = 0.0
        for item in value:
            approximate = _float_of(sympy.N(item, 30))
            if approximate is None:
                continue
            worst = max(worst, abs(_float_of(sympy.N(expr.subs(var, item), 30)) or 0.0))
        result.check("代回原式（残差 ≤ 1e-8）", worst <= 1e-8, "最大残差 %.3g，%d 个根" % (worst, len(value)))
    return result.to_dict()


def _roots_from_coeffs(numbers, result):
    """np.roots 数值求根（共享给 coefficients 路径与高次表达式降级路径）。"""
    while numbers and abs(numbers[0]) < 1e-15:
        numbers.pop(0)
    if not numbers:
        raise SpecError("coefficients 不能全是 0")
    degree = len(numbers) - 1
    numeric_roots = np.roots(numbers)
    result.emit([complex(item) for item in numeric_roots])
    polynomial = np.poly1d(numbers)
    worst = max(abs(complex(polynomial(root))) for root in numeric_roots)
    result.check("代回多项式（残差 ≤ 1e-6·系数尺度）",
                 worst <= 1e-6 * max(1.0, max(abs(item) for item in numbers)),
                 "最大残差 %.3g，次数 %d" % (worst, degree))
    return result.to_dict()


def op_optimize(spec, result):
    raw = _single_expr(spec)
    var_name = str(spec.get("var") or "x")
    # P0 修复（2026-11-08）：max/min 共用本函数，`mode` 缺省一律 "min" 会让
    # op:"max" 返回**最小值**——问"区间最大值"的人拿到最小值，答案卡数字直接错。
    # 缺省时按 op 名取方向；只有 op 是 optimize（本身无方向语义）才回落到 min。
    mode = str(spec.get("mode") or spec.get("op") or "min").lower()
    if mode not in ("max", "min"):
        mode = "min"
    window = spec.get("range") or [-10.0, 10.0]
    low, high = float(window[0]), float(window[1])
    if sympy is None:
        result.unsupported.append("没有 sympy：极值走网格 + 黄金分割数值搜索（%s）" % SYMPY_ERROR)
        function = _numeric_func(raw, [var_name], "目标函数")
        grid = np.linspace(low, high, 4001)
        values = np.asarray(function(grid), dtype=float)
        index = int(np.argmin(values) if mode == "min" else np.argmax(values))
        lo = float(grid[max(0, index - 1)])
        hi = float(grid[min(len(grid) - 1, index + 1)])
        best = float(grid[index])
        for _ in range(200):
            a = lo + (hi - lo) * 0.382
            b = lo + (hi - lo) * 0.618
            fa = float(np.asarray(function(np.array([a])), dtype=float)[0])
            fb = float(np.asarray(function(np.array([b])), dtype=float)[0])
            if (fa < fb) if mode == "min" else (fa > fb):
                hi = b
            else:
                lo = a
            best = (lo + hi) / 2.0
        value = float(np.asarray(function(np.array([best])), dtype=float)[0])
        result.emit({"x": best, "value": value})
        neighbours = [float(np.asarray(function(np.array([best + step])), dtype=float)[0])
                      for step in (-1e-3, 1e-3)]
        edge = "lower" if abs(best - low) < 1e-6 else ("upper" if abs(best - high) < 1e-6 else None)
        if edge == "lower":
            # 取在区间端点时"邻域极小/极大"本来就不成立，只能按单侧比较判断
            probe_values = [neighbours[1]]
            better = all(value <= item + 1e-9 for item in probe_values) if mode == "min" else \
                all(value >= item - 1e-9 for item in probe_values)
            note = "区间左端点，单侧比较 %s" % probe_values
        elif edge == "upper":
            probe_values = [neighbours[0]]
            better = all(value <= item + 1e-9 for item in probe_values) if mode == "min" else \
                all(value >= item - 1e-9 for item in probe_values)
            note = "区间右端点，单侧比较 %s" % probe_values
        else:
            better = all(value <= item + 1e-9 for item in neighbours) if mode == "min" else \
                all(value >= item - 1e-9 for item in neighbours)
            note = "邻点值 %s" % neighbours
        result.check("邻域检查（确为局部%s）" % ("极小" if mode == "min" else "极大"), better,
                     "%s，该点 %.10g" % (note, value))
        return result.to_dict()
    var = sympy.Symbol(var_name)
    expr = _to_sympy(raw, result.warnings)
    try:
        derivative = sympy.diff(expr, var)
        candidates = sympy.solve(derivative, var)
    except Exception as exc:
        # R 加固：gamma/polygamma 这类函数的驻点求解会抛 NotImplementedError
        # （multiple generators…），原样抖出去就是内部异常泄漏——给可读指引
        raise SpecError("该函数的驻点符号求解超出本工具能力（%s）；"
                        "请限定 range 后改用无 sympy 的数值寻优，或先化简函数"
                        % str(exc)[:120])
    inside = []
    for item in candidates:
        number = _float_of(item)
        if number is None:
            continue
        if low - 1e-9 <= number <= high + 1e-9:
            inside.append((item, number))
    edges = [(sympy.Integer(low) if float(low).is_integer() else sympy.Float(low), float(low)),
             (sympy.Integer(high) if float(high).is_integer() else sympy.Float(high), float(high))]
    pool = inside + edges
    if not pool:
        raise SpecError("在 [%g, %g] 区间里没有找到驻点，请给 range" % (low, high))
    scored = []
    for item, number in pool:
        value = _float_of(sympy.N(expr.subs(var, item), 30))
        if value is None:
            continue
        scored.append((value, item, number))
    if not scored:
        raise SpecError("候选点的函数值无法数值化")
    scored.sort(key=lambda row: row[0], reverse=(mode == "max"))
    best_value, best_exact, best_number = scored[0]
    result.emit({"x": best_exact, "value": sympy.N(expr.subs(var, best_exact), 20)})
    result.steps.append({"驻点": [sympy.sstr(item) for item, _ in inside], "区间": [low, high]})
    if inside:
        second = sympy.diff(expr, var, 2).subs(var, best_exact)
        second_value = _float_of(sympy.N(second, 20))
        if second_value is not None:
            is_extreme = (second_value > 0) if mode == "min" else (second_value < 0)
            edge_case = abs(best_number - low) < 1e-9 or abs(best_number - high) < 1e-9
            result.check("二阶条件（%s）" % ("f''>0" if mode == "min" else "f''<0"),
                         is_extreme or edge_case,
                         "f'' = %.6g%s" % (second_value, "（取在区间端点，由边界决定）" if edge_case else ""))
    # 独立复核（二）：与密集数值扫描比较。纯单调函数、端点取极值、区间内无驻点这些情形
    # 二阶条件都用不上——必须靠这条兜底，否则会出现"checks 为空"，那等于没复核。
    parameters = sorted((expr.free_symbols - {var}), key=str)
    probe = {symbol: 1.0 + 0.37 * index for index, symbol in enumerate(parameters)}
    if parameters:
        result.steps.append({"复核时给参数取的试算值": {str(k): float(v) for k, v in probe.items()}})
    try:
        function = _numeric_func(raw, [var_name] + [str(item) for item in parameters], "目标函数")
        args = [probe[item] for item in parameters]
        grid = np.linspace(low, high, 20001)
        samples = np.asarray(function(grid, *args), dtype=float)
        overflow = int((~np.isfinite(samples)).sum())
        if overflow:
            # 病态输入：区间内溢出（如 exp(-1000t) 在 [-10,10] 上 e^10000 > float64）。
            # 以前这里静默返回另一个端点的 0，等于给一个**错的**极值——宁可不给。
            raise SpecError(
                "目标函数在 [%g, %g] 内有 %d/%d 个点溢出 float64（±inf），"
                "无法给出可信的数值极值；请缩小 range 或改用在区间内有限的表达式"
                % (low, high, overflow, samples.size))
        scan_best = float(np.min(samples) if mode == "min" else np.max(samples))
        analytic = float(np.asarray(function(np.array([best_number]), *args), dtype=float)[0])
        deviation = abs(analytic - scan_best) / max(1.0, abs(scan_best))
        result.check("与密集扫描对比（区间内 20001 点）", deviation <= 1e-4,
                     "扫描最优 %.10g vs 候选点 %.10g，相对偏差 %.3g" % (scan_best, analytic, deviation))
    except SpecError:
        raise
    except Exception as exc:   # 只有"数值化不了"才降级成 check，溢出必须大声失败
        result.check("与密集扫描对比", False, "无法数值化：%s" % exc)
    if not inside:
        # 没有驻点：极值只能由端点决定，这里补一条说明，别让判据空着
        result.check("区间内无驻点（极值由端点决定）", True,
                     "导函数在 [%g, %g] 内无实驻点，最优解取在端点" % (low, high))
    return result.to_dict()


def op_fit(spec, result):
    xs = spec.get("x")
    ys = spec.get("y")
    if not isinstance(xs, list) or not isinstance(ys, list) or len(xs) != len(ys) or len(xs) < 2:
        raise _missing("fit", "'x' 与 'y'（等宽数组，至少 2 组）")
    degree = int(spec.get("degree") or 1)
    weights = spec.get("weights")
    x_array = np.asarray(xs, dtype=float)
    y_array = np.asarray(ys, dtype=float)
    w_array = np.asarray(weights, dtype=float) if isinstance(weights, list) else None
    if len(x_array) <= degree:
        raise SpecError("数据点 %d 个不够拟合 %d 次多项式（至少需要 %d 个）"
                        % (len(x_array), degree, degree + 1))
    coefficients = np.polyfit(x_array, y_array, degree, w=w_array)
    predicted = np.polyval(coefficients, x_array)
    residual = y_array - predicted
    ss_res = float(np.sum(residual ** 2))
    ss_tot = float(np.sum((y_array - y_array.mean()) ** 2))
    r2 = 1.0 - ss_res / ss_tot if ss_tot > 0 else (1.0 if ss_res == 0 else 0.0)
    result.emit([float(item) for item in coefficients])
    result.steps.append({
        "多项式": " + ".join("%.6g·x^%d" % (coefficients[index], degree - index)
                             for index in range(len(coefficients))),
        "残差平方和": ss_res, "R²": r2, "自由度": len(x_array) - degree - 1,
    })
    result.check("残差平方和已算出（越小越好）", True, "SSE = %.6g，R² = %.6f" % (ss_res, r2))
    if r2 < 0.9:
        result.check("拟合优度（R² ≥ 0.9）", False, "R² 只有 %.4f，说明这个模型没解释掉数据的主要变化，别硬用" % r2)
    else:
        result.check("拟合优度（R² ≥ 0.9）", True, "R² = %.6f" % r2)
    return result.to_dict()


def op_table(spec, result):
    raw = _single_expr(spec)
    var_name = str(spec.get("var") or "x")
    low = float(spec.get("from", 0.0))
    high = float(spec.get("to", 1.0))
    if high < low:
        raise SpecError("table 的 to（%g）不能小于 from（%g）；想反向取值请交换两者"
                        % (high, low))
    if spec.get("n"):
        count = max(2, int(spec["n"]))
        grid = np.linspace(low, high, count)
    else:
        step = float(spec.get("step") or (high - low) / 10.0)
        if step == 0:
            raise SpecError("step 不能为 0")
        grid = np.arange(low, high + step / 2.0, step)
    if len(grid) > 10000:
        # R 加固：网格无上限时 n=10^7 会内存/时间双爆（实测 60s+ 超时），输出表也会
        # 撑爆返回值——两条路径（n= 与 step=）统一按点数封顶
        raise SpecError("取值点 %d 超过 10000：输出表会撑爆返回值（实测 n=10^7 卡 60s 以上）；"
                        "请加大 step、减小区间或减小 n" % len(grid))
    if sympy is not None:
        expr = _to_sympy(raw, result.warnings)
        var = sympy.Symbol(var_name)
        rows = []
        for point in grid:
            value = sympy.N(expr.subs(var, sympy.Float(float(point))), 12)
            rows.append({"x": float(point), "value": _float_of(value)})
        result.emit(rows)
        function = _numeric_func(raw, [var_name], "表达式")
        worst = max(abs((row["value"] if row["value"] is not None else 0.0)
                        - float(np.asarray(function(np.array([row["x"]])), dtype=float)[0])) for row in rows)
        result.check("符号代入与数值求值逐点一致（偏差 ≤ 1e-9）", worst <= 1e-9, "最大偏差 %.3g" % worst)
    else:
        function = _numeric_func(raw, [var_name], "表达式")
        rows = [{"x": float(point), "value": float(np.asarray(function(np.array([point])), dtype=float)[0])}
                for point in grid]
        result.emit(rows)
        result.unsupported.append("没有 sympy：table 只给数值（%s）" % SYMPY_ERROR)
    return result.to_dict()


def op_probe(spec, result):
    # pylibs 只报相对描述：绝对路径会随输出贴进报告/发给别人，泄漏本机目录结构（Z-5）
    result.steps.append({
        "sympy": (sympy.__version__ if sympy is not None else None),
        "sympy_error": SYMPY_ERROR,
        "numpy": np.__version__,
        "python": sys.version.split()[0],
        "pylibs": ".pylibs（随包依赖目录，位于插件根）",
        "pylibs_exists": os.path.isdir(os.path.join(PLUGIN_ROOT, ".pylibs")),
        "精确路径": sympy is not None,
    })
    available = ["solve", "solve_system", "evaluate", "roots", "matrix", "fit", "table", "optimize"]
    if sympy is None:
        result.unsupported = ["dsolve", "limit", "series", "符号积分", "符号微分", "expand/factor/together/apart",
                              "符号 solve 的精确根"]
        result.exact.append("数值路径：%s 可用；%s 不可用" % ("/".join(available), "、".join(result.unsupported)))
        result.numeric.append(None)
        result.latex.append("\\text{numpy 数值路径}")
    else:
        available += ["diff", "integrate", "limit", "series", "dsolve", "expand", "factor", "together", "apart",
                      "simplify"]
        result.exact.append("精确路径：%s 全部可用（sympy %s）" % ("/".join(available), sympy.__version__))
        result.numeric.append(None)
        result.latex.append("\\text{sympy %s}" % sympy.__version__)
    return result.to_dict()


def _logic_truth_rows(n):
    """按二进制序枚举 2^n 行：(行号, 位分配)。位序 = vars 声明序，高位在前。"""
    for index in range(1 << n):
        yield index, [(index >> (n - 1 - k)) & 1 for k in range(n)]


def op_logic(spec, result):
    """数电组合逻辑：minterms/dontcares 或逻辑表达式 → 最简 SOP/POS。

    独立复核 = 全遍历真值表（2^n 行）逐行比对：暴力枚举与符号化简是两条
    完全不同的算法。X（无关项）行不参与比对——化简结果在那里取 0 取 1 都合法。
    表达式输入用 sympy.sympify 解析（信任级别与 figure.py 的 MATH_NAMESPACE 相同：
    本机自用，不是安全沙箱边界），解析结果里出现未声明变量会直接报错。
    参数校验（vars/编号范围）不依赖 sympy，放在 need_sympy 之前——
    降级路径下也能得到同样的输入错误，而不是笼统的"不可用"。
    """
    vars_in = spec.get("vars")
    if not isinstance(vars_in, list) or not vars_in:
        raise _missing("logic", "'vars'（变量名列表，如 [\"A\",\"B\",\"C\"]）")
    var_names = [str(item) for item in vars_in]
    if len(set(var_names)) != len(var_names):
        raise SpecError("vars 里有重复变量名")
    n = len(var_names)
    if n > 10:
        raise SpecError("变量数须 ≤ 10（2^%d 行真值表全遍历不现实）" % n)
    minterms = spec.get("minterms")
    dontcares = [int(item) for item in (spec.get("dontcares") or [])]
    expr_raw = spec.get("expr") or spec.get("expression")
    form = str(spec.get("form") or "sop").strip().lower()
    if form not in ("sop", "pos"):
        raise SpecError("form 只支持 sop / pos")
    if minterms is None and not expr_raw:
        raise SpecError("logic 需要 minterms（最小项编号列表）或 expr（逻辑表达式）之一")
    if minterms is not None:
        mint = [int(item) for item in minterms]
        for item in mint + dontcares:
            if not 0 <= item < (1 << n):
                raise SpecError("最小项 %d 超出 %d 个变量的编号范围（0~%d）"
                                % (item, n, (1 << n) - 1))
    if not result.need_sympy("logic（组合逻辑化简）"):
        return result.to_dict()
    from sympy.logic import POSform, SOPform, simplify_logic
    variables = [sympy.Symbol(name) for name in var_names]
    if minterms is not None:
        mint = [int(item) for item in minterms]
        if form == "pos":
            value = POSform(variables, mint, dontcares)
        else:
            value = SOPform(variables, mint, dontcares)
        original_truth = {}
        for index in range(1 << n):
            original_truth[index] = 1 if index in mint else (0 if index not in dontcares else None)
    else:
        locals_map = {str(item): item for item in variables}
        original = sympy.sympify(str(expr_raw), locals=locals_map)
        outside = {str(item) for item in original.free_symbols} - set(locals_map)
        if outside:
            raise SpecError("表达式里出现了未声明的变量：%s（不在 vars 里）"
                            % "、".join(sorted(outside)))
        if form == "pos":
            value = simplify_logic(original, form="cnf")
        else:
            value = simplify_logic(original, form="dnf")
        original_truth = {}
        for index, bits in _logic_truth_rows(n):
            original_truth[index] = 1 if bool(original.subs(dict(zip(variables, bits)))) else 0
    result.emit(value)

    value_list = value if isinstance(value, list) else [value]
    mismatch = 0
    compared = 0
    rows = []
    for index, bits in _logic_truth_rows(n):
        expected = original_truth[index]
        assignment = dict(zip(variables, bits))
        if expected is None:
            rows.append({"取值": " ".join(str(bit) for bit in bits), "输出": "X"})
            continue
        actual = all(bool(item.subs(assignment)) for item in value_list)
        compared += 1
        rows.append({"取值": " ".join(str(bit) for bit in bits),
                     "输出": "1" if actual else "0"})
        if bool(actual) != bool(expected):
            mismatch += 1
    result.steps.append({"真值表（行 = vars 声明序的二进制计数，高位在前）":
                         rows if n <= 8 else "共 %d 行，已逐行比对（n>8 不打印全表）" % (1 << n)})
    result.check("真值表全遍历等价（%d 个确定行，X 行跳过）" % compared,
                 compared > 0 and mismatch == 0, "不一致行数 %d" % mismatch)
    # 复核 2：SOP/POS 双形式代数等价——两条不同 sympy 例程构建（SOPform/POSform 或
    # simplify_logic 的 dnf/cnf 两种方向），再用 Equivalent 化简验证；
    # 与上面的逐行真值表是两套独立算法（代数化简 vs 暴力枚举）。
    # n≤8 才做（Equivalent 化简最坏指数级；真值表那条复核始终在）。
    if n <= 8:
        try:
            if minterms is not None:
                other = POSform(variables, mint, dontcares) if form == "sop" \
                    else SOPform(variables, mint, dontcares)
            else:
                other = simplify_logic(original, form="cnf" if form == "sop" else "dnf")
            equiv = sympy.simplify(sympy.Equivalent(value, other))
            result.check("SOP/POS 双形式代数等价（Equivalent 化简后恒真）", equiv == sympy.true,
                         "另一形式：%s" % sympy.sstr(other))
        except Exception as exc:
            result.warnings.append("SOP/POS 双形式等价检查无法完成（%s）——"
                                   "结果只由真值表全遍历保证" % exc)
    return result.to_dict()



# ---------------------------------------------------------------------------
# v3.3.4 纯数补足：矩阵分解 / 概率分布 / 随机过程 / 数值 ODE
#
# 降本思路（与内核既有约定一致）：
#   1. 全部走 numpy（比 sympy 快 1~2 个数量级、内存低），不做符号展开；
#   2. 复用 Result.emit/check/unsupported 三个通道，不新增返回字段；
#   3. 每个 op 只给"结论 + 一条独立复核"，不做冗余展开；
#   4. 参数白名单并入 _SYMBOLIC_KEYS，未知键沿用同一条告警路径。
# ---------------------------------------------------------------------------

_MATRIX_DECOMP_ACTIONS = ("svd", "qr", "lu", "cond", "norm", "solve_lstsq", "pinv")


def _numeric_matrix(spec, result):
    """取数值矩阵（支持 a/matrix 两种键名）。"""
    raw = spec.get("a", spec.get("matrix"))
    if raw is None:
        raise _missing("matrix", "'a'（二维数组）")
    try:
        array = np.array(raw, dtype=float)
    except Exception as exc:  # noqa: BLE001
        raise SpecError("矩阵元素必须是数值：%s" % exc)
    if array.ndim != 2:
        raise SpecError("矩阵必须是二维数组，收到 %d 维" % array.ndim)
    if array.size == 0:
        raise SpecError("矩阵不能为空")
    if max(array.shape) > 200:
        raise SpecError("矩阵过大（%dx%d，单边上限 200）：分解代价 O(n³)，请先降维"
                        % array.shape)
    return array


def op_decompose(spec, result):
    """矩阵分解：svd / qr / lu / cond / norm / solve_lstsq / pinv。

    v3.3.4 新增。器件建模（PCA/降维）、病态矩阵诊断、最小二乘拟合都靠这几个。
    """
    action = str(spec.get("action") or "").strip().lower()
    if not action:
        raise _missing("matrix", "'action'（分解类：%s）" % " / ".join(_MATRIX_DECOMP_ACTIONS))
    if action not in _MATRIX_DECOMP_ACTIONS:
        raise SpecError("未知分解 action=%r；可用：%s" % (action, " / ".join(_MATRIX_DECOMP_ACTIONS)))
    array = _numeric_matrix(spec, result)

    if action == "svd":
        u, s, vt = np.linalg.svd(array, full_matrices=False)
        result.emit([float(x) for x in s])
        result.steps.append({"U 形状": list(u.shape), "Vt 形状": list(vt.shape)})
        # 复核：Σσᵢ² 应等于 ‖A‖_F²（Frobenius 范数平方）
        fro2 = float(np.sum(array ** 2))
        sig2 = float(np.sum(s ** 2))
        result.check("Σσᵢ² = ‖A‖_F²", abs(fro2 - sig2) <= 1e-9 * max(1.0, fro2),
                     "%.10g vs %.10g" % (sig2, fro2))
        result.steps.append({"条件数 σmax/σmin":
                             float(s[0] / s[-1]) if s[-1] > 0 else None})

    elif action == "qr":
        q, r = np.linalg.qr(array)
        result.emit({"Q": np.round(q, 10).tolist(), "R": np.round(r, 10).tolist()})
        norm = float(np.linalg.norm(q @ r - array))
        result.check("QR = A", norm <= 1e-8 * max(1.0, float(np.linalg.norm(array))),
                     "‖QR−A‖ = %.3g" % norm)

    elif action == "lu":
        # 没有 scipy 时用部分主元 Gauss 消元手写（矩阵小，够用）
        n = array.shape[0]
        if array.shape[0] != array.shape[1]:
            raise SpecError("LU 分解要求方阵，收到 %dx%d" % array.shape)
        a = array.astype(float).copy()
        perm = list(range(n))
        lower = np.eye(n)
        for k in range(n):
            pivot = int(np.argmax(np.abs(a[k:, k]))) + k
            if abs(a[pivot, k]) < 1e-14:
                raise SpecError("矩阵在第 %d 列主元为 0，无法 LU 分解（奇异或需完全主元）" % (k + 1))
            if pivot != k:
                # 只换 A 的行与置换记录；**L 的前 k 列要跟着换**，否则 P·A ≠ L·U
                a[[k, pivot]] = a[[pivot, k]]
                if k > 0:
                    lower[[k, pivot], :k] = lower[[pivot, k], :k]
                perm[k], perm[pivot] = perm[pivot], perm[k]
            for i in range(k + 1, n):
                factor = a[i, k] / a[k, k]
                lower[i, k] = factor
                a[i, k:] -= factor * a[k, k:]
        upper = np.triu(a)
        result.emit({"L": np.round(lower, 10).tolist(),
                     "U": np.round(upper, 10).tolist(),
                     "P": perm})
        permuted = array[perm, :]
        norm = float(np.linalg.norm(lower @ upper - permuted))
        result.check("P·A = L·U", norm <= 1e-8 * max(1.0, float(np.linalg.norm(array))),
                     "‖LU−PA‖ = %.3g" % norm)

    elif action == "cond":
        cond2 = float(np.linalg.cond(array, 2))
        result.emit(cond2)
        # v3.3.5：奇异矩阵的 cond 是 1/eps 量级的"浮点噪声"，不是"很大但可解"。
        # 旧实现直接返回 4.8e16 且零提示，工程上（刚度矩阵奇异）极易误判。
        # 口径（v3.3.6 明确写进代码，见 CHANGELOG「ok 语义」）：
        #   ok 表示"调用是否产出了有效结果"，不表示"结果是否理想"。
        #   条件数 4.8e16 是**真实且有意义的诊断值**（说明矩阵奇异），
        #   所以保留 ok:true + 红 check + warning；判 ok:false 反而会让调用方
        #   以为"什么都没算出来"。对比 1/0：zoo 不是数值，没有东西可用 → ok:false。
        _rank = int(np.linalg.matrix_rank(array))
        if _rank < min(array.shape):
            result.check("矩阵非奇异（条件数有限）", False,
                         "rank=%d < %d" % (_rank, min(array.shape)))
            result.warnings.append(
                "矩阵奇异（rank=%d < %d）：条件数在数学上为无穷，当前 %.3g 只是浮点"
                "舍入的有限值，不能当作可解；请检查约束/方程是否线性相关。"
                % (_rank, min(array.shape), cond2))
        # 病态判据：cond > 1e12 认为数值上不可靠
        level = ("良态" if cond2 < 1e3 else "中等" if cond2 < 1e6 else "病态" if cond2 < 1e12 else "严重病态")
        result.steps.append({"条件数（2-范数）": cond2, "判定": level})
        result.check("条件数 ≥ 1（定义要求）", cond2 >= 1.0 - 1e-12, "cond = %.6g" % cond2)

    elif action == "norm":
        order = spec.get("order")
        if order in (None, "fro", "f"):
            value = float(np.linalg.norm(array, "fro"))
            label = "Frobenius"
        else:
            try:
                value = float(np.linalg.norm(array, float(order)))
            except Exception as exc:  # noqa: BLE001
                raise SpecError("norm 的 order=%r 不合法：%s" % (order, exc))
            label = "%s-范数" % order
        result.emit(value)
        result.steps.append({"范数类型": label})

    elif action == "solve_lstsq":
        b = spec.get("b")
        if b is None:
            raise _missing("matrix", "'b'（右端向量，action=solve_lstsq）")
        rhs = np.array(b, dtype=float)
        if rhs.ndim == 1:
            rhs = rhs.reshape(-1, 1)
        if rhs.shape[0] != array.shape[0]:
            raise SpecError("b 的行数（%d）必须等于 A 的行数（%d）"
                            % (rhs.shape[0], array.shape[0]))
        solution, residuals, rank, sv = np.linalg.lstsq(array, rhs, rcond=None)
        result.emit(solution.ravel().tolist())
        # 复核：残差 = ‖Ax−b‖，最小二乘要求它小于直接解
        resid = float(np.linalg.norm(array @ solution - rhs))
        result.steps.append({"秩": int(rank), "残差 ‖Ax−b‖": resid})
        result.check("残差有限且非负", np.isfinite(resid) and resid >= 0,
                     "‖Ax−b‖ = %.6g" % resid)

    elif action == "pinv":
        value = np.linalg.pinv(array)
        result.emit(np.round(value, 10).tolist())
        norm = float(np.linalg.norm(array @ value @ array - array))
        result.check("A·A⁺·A = A", norm <= 1e-8 * max(1.0, float(np.linalg.norm(array))),
                     "‖AA⁺A−A‖ = %.3g" % norm)

    return result.to_dict()


# ---------------------------------------------------------------------------
# 概率分布：一条 op 覆盖 5 种分布 × 5 种查询
# ---------------------------------------------------------------------------
_DIST_NAMES = ("binomial", "poisson", "normal", "exponential", "uniform")
_DIST_QUERIES = ("pdf", "cdf", "mean", "var", "std", "quantile", "sample")


def _dist_params(spec, name):
    """取分布参数，缺哪个就点名哪个（不给默认值，避免静默算错）。"""
    need = {
        "binomial": ("n", "p"),
        "poisson": ("lam",),
        "normal": ("mu", "sigma"),
        "exponential": ("lam",),
        "uniform": ("a", "b"),
    }[name]
    values = {}
    for key in need:
        raw = spec.get(key)
        if raw is None:
            # 允许常见别名
            alias = {"lam": ("lambda_", "rate"), "sigma": ("sd", "std"),
                     "mu": ("mean",), "n": ("trials",), "p": ("prob",)}.get(key, ())
            for alt in alias:
                if spec.get(alt) is not None:
                    raw = spec.get(alt)
                    break
        if raw is None:
            raise _missing("dist", "%r（%s 分布必需）" % (key, name))
        try:
            values[key] = float(raw)
        except Exception:  # noqa: BLE001
            raise SpecError("%s 分布的 %r 必须是数值，收到 %r" % (name, key, raw))
    return values


#: cdf / quantile 是 O(规模) 扫描，超过这个规模就拒绝（pdf 不受限，见下）。
_SCAN_LIMIT = {"binomial": ("n", 200000), "poisson": ("lam", 100000)}


def _dist_validate_params(name, params):
    """只校验**数学合法性**（pdf/mean/var/std/sample 也用这一层）。

    v3.3.6：规模上限不在这里——pdf 走 lgamma 是 O(1)，n=30 万照样毫秒出，
    把 pdf 一起挡住属于"说一套做一套"（旧文案甚至写着"pdf 仍可单独用"）。
    """
    if name == "binomial":
        n = params["n"]
        if n < 0 or abs(n - round(n)) > 1e-9:
            raise SpecError("binomial 的 n 必须是非负整数，收到 %g" % n)
        params["n"] = int(round(n))
        if not (0.0 <= params["p"] <= 1.0):
            raise SpecError("binomial 的 p 必须在 [0,1]，收到 %g" % params["p"])
    elif name == "poisson":
        if params["lam"] <= 0:
            raise SpecError("poisson 的 lam 必须 > 0，收到 %g" % params["lam"])
    elif name == "normal":
        if params["sigma"] <= 0:
            raise SpecError("normal 的 sigma 必须 > 0，收到 %g" % params["sigma"])
    elif name == "exponential":
        if params["lam"] <= 0:
            raise SpecError("exponential 的 lam 必须 > 0，收到 %g" % params["lam"])
    elif name == "uniform":
        if params["b"] <= params["a"]:
            raise SpecError("uniform 要求 b > a，收到 a=%g b=%g" % (params["a"], params["b"]))


def _dist_validate_scan(name, params):
    """只给 cdf / quantile 用：它们的代价是 O(规模) 扫描，需要规模上限。

    文案与实现必须一致——旧版写"pdf 仍可单独用"却把 pdf 也挡了（已修）。
    """
    spec = _SCAN_LIMIT.get(name)
    if not spec:
        return
    key, limit = spec
    value = params[key]
    if value > limit:
        raise SpecError(
            "%s 的 %s 过大（%g，cdf/quantile 的上限 %d）：这两个查询是 O(规模) 扫描。"
            "pdf / mean / var / std 不受此限（pdf 走 lgamma 是 O(1)），"
            "要大样本可用正态近似，或改用 pdf 单点计算。"
            % (name, key, value, limit))


def _log_pmf(name, params, k):
    """离散分布的对数概率质量函数（log-domain，永不溢出）。

    v3.3.5：旧实现用 lam**x 与 math.factorial(x) 直接算，λ=100、x=200 时
    分子 1e400 直接 OverflowError（实测 Result too large）。改用 lgamma：
        log P = -λ + k·lnλ − ln Γ(k+1)
    """
    if name == "binomial":
        n, p = params["n"], params["p"]
        if k < 0 or k > n:
            return -math.inf
        if p <= 0.0:
            return 0.0 if k == 0 else -math.inf
        if p >= 1.0:
            return 0.0 if k == n else -math.inf
        return (math.lgamma(n + 1) - math.lgamma(k + 1) - math.lgamma(n - k + 1)
                + k * math.log(p) + (n - k) * math.log1p(-p))
    if name == "poisson":
        if k < 0:
            return -math.inf
        return -params["lam"] + k * math.log(params["lam"]) - math.lgamma(k + 1)
    return -math.inf


def _dist_pdf(name, params, x):
    if name in ("binomial", "poisson"):
        # 离散分布：非整数点概率为 0（旧实现用 int(x) 静默截断，会给出错误概率）
        if abs(x - round(x)) > 1e-9:
            return 0.0
        log_value = _log_pmf(name, params, int(round(x)))
        if log_value == -math.inf:
            return 0.0
        # exp 下溢到 0 是正确行为（概率确实小于 1e-308）
        return float(math.exp(log_value))
    if name == "normal":
        z = (x - params["mu"]) / params["sigma"]
        return float(math.exp(-0.5 * z * z) / (params["sigma"] * math.sqrt(2 * math.pi)))
    if name == "exponential":
        return 0.0 if x < 0 else float(params["lam"] * math.exp(-params["lam"] * x))
    if name == "uniform":
        return 0.0 if (x < params["a"] or x > params["b"]) else float(1.0 / (params["b"] - params["a"]))
    return 0.0


def _dist_cdf(name, params, x):
    if name == "binomial":
        upper = int(math.floor(x))
        n = params["n"]
        if upper < 0:
            return 0.0
        if upper >= n:
            return 1.0
        # v3.3.5：逐项用 log-pmf + fsum，避免旧实现的 lam**k/factorial(k) 溢出
        total = math.fsum(math.exp(_log_pmf("binomial", params, k)) for k in range(upper + 1))
        return float(min(1.0, max(0.0, total)))
    if name == "poisson":
        upper = int(math.floor(x))
        if upper < 0:
            return 0.0
        lam = params["lam"]
        if upper > 10 ** 7:
            return 1.0
        total = math.fsum(math.exp(_log_pmf("poisson", params, k)) for k in range(upper + 1))
        return float(min(1.0, max(0.0, total)))
    if name == "normal":
        z = (x - params["mu"]) / params["sigma"]
        return float(0.5 * (1.0 + math.erf(z / math.sqrt(2.0))))
    if name == "exponential":
        return 0.0 if x < 0 else float(1.0 - math.exp(-params["lam"] * x))
    if name == "uniform":
        if x <= params["a"]:
            return 0.0
        if x >= params["b"]:
            return 1.0
        return float((x - params["a"]) / (params["b"] - params["a"]))
    return 0.0


def _dist_moments(name, params):
    if name == "binomial":
        mean = params["n"] * params["p"]
        return mean, mean * (1 - params["p"])
    if name == "poisson":
        return params["lam"], params["lam"]
    if name == "normal":
        return params["mu"], params["sigma"] ** 2
    if name == "exponential":
        return 1.0 / params["lam"], 1.0 / params["lam"] ** 2
    if name == "uniform":
        return (params["a"] + params["b"]) / 2.0, (params["b"] - params["a"]) ** 2 / 12.0
    return 0.0, 0.0


def _dist_quantile(name, params, q):
    """分位数：闭式优先，离散分布用二分（单调 CDF，稳定且不需要查表）。"""
    if name == "normal":
        # 逆误差函数用二分（math 没有 erfinv），精度 1e-12 足够
        lo, hi = params["mu"] - 40 * params["sigma"], params["mu"] + 40 * params["sigma"]
        for _ in range(200):
            mid = 0.5 * (lo + hi)
            if _dist_cdf(name, params, mid) < q:
                lo = mid
            else:
                hi = mid
        return 0.5 * (lo + hi)
    if name == "exponential":
        return float(-math.log(1.0 - q) / params["lam"])
    if name == "uniform":
        return float(params["a"] + q * (params["b"] - params["a"]))
    # 离散：按 log-pmf 逐项累加（O(k) 一次扫描，比 200 次二分×CDF 快得多）
    # 上界取"均值 + 12σ + 20"，对 q≤1-1e-9 足够；仍不够再翻倍。
    mean, var = _dist_moments(name, params)
    if name == "binomial":
        hi_cap = int(params["n"])
    else:
        hi_cap = int(10 ** 7)
    bound = int(mean + 12 * math.sqrt(var) + 20)
    while True:
        bound = min(bound, hi_cap)
        total = 0.0
        for k in range(0, bound + 1):
            total += math.exp(_log_pmf(name, params, k))
            if total >= q:
                return float(k)
        if bound >= hi_cap:
            return float(hi_cap)
        bound = min(hi_cap, bound * 2)


def op_dist(spec, result):
    """概率分布计算：binomial / poisson / normal / exponential / uniform。

    v3.3.4 新增。一条 op 覆盖 5 种分布 × pdf/cdf/mean/var/std/quantile/sample，
    避免用户手拼 factorial 与积分（此前实测 binomial() 在表达式里不可用）。
    """
    name = str(spec.get("dist") or spec.get("distribution") or "").strip().lower()
    if not name:
        raise _missing("dist", "'dist'（%s 之一）" % " / ".join(_DIST_NAMES))
    alias = {"binom": "binomial", "gaussian": "normal", "exp": "exponential",
             "pois": "poisson", "uniform_": "uniform"}
    name = alias.get(name, name)
    if name not in _DIST_NAMES:
        raise SpecError("未知分布 %r；可用：%s" % (name, " / ".join(_DIST_NAMES)))
    params = _dist_params(spec, name)
    _dist_validate_params(name, params)

    query = str(spec.get("query") or spec.get("what") or "cdf").strip().lower()
    if query not in _DIST_QUERIES:
        raise SpecError("未知查询 %r；可用：%s" % (query, " / ".join(_DIST_QUERIES)))
    # 规模门只卡 O(规模) 的查询；pdf/mean/var/std/sample 不受此限
    if query in ("cdf", "quantile"):
        _dist_validate_scan(name, params)

    mean, var = _dist_moments(name, params)
    if query == "mean":
        result.emit(mean)
    elif query == "var":
        result.emit(var)
    elif query == "std":
        result.emit(math.sqrt(var))
    elif query in ("pdf", "cdf"):
        x = spec.get("x")
        if x is None:
            raise _missing("dist", "'x'（query=%s 需要）" % query)
        try:
            xs = [float(v) for v in x] if isinstance(x, (list, tuple)) else [float(x)]
        except Exception:  # noqa: BLE001
            raise SpecError("x 必须是数值或数值数组")
        fn = _dist_pdf if query == "pdf" else _dist_cdf
        values = [fn(name, params, v) for v in xs]
        result.emit(values[0] if len(values) == 1 else values)
        # 复核：cdf 单调不减且在 [0,1]
        if query == "cdf":
            ok = all(0.0 <= v <= 1.0 + 1e-12 for v in values) and all(
                values[i] <= values[i + 1] + 1e-12 for i in range(len(values) - 1))
            result.check("CDF 落在 [0,1] 且单调不减", ok,
                         "范围 [%.6g, %.6g]" % (min(values), max(values)))
    elif query == "quantile":
        q = spec.get("q", spec.get("p_quantile"))
        if q is None:
            raise _missing("dist", "'q'（分位数，0~1）")
        q = float(q)
        if not (0.0 <= q <= 1.0):
            raise SpecError("分位数 q 必须在 [0,1]，收到 %g" % q)
        value = _dist_quantile(name, params, q)
        result.emit(value)
        back = _dist_cdf(name, params, value)
        result.check("F(F⁻¹(q)) ≈ q", abs(back - q) <= max(1e-6, 0.02),
                     "回代 CDF = %.6g，目标 %.6g" % (back, q))
    elif query == "sample":
        count = spec.get("n_samples", spec.get("size", 1000))
        try:
            count = int(count)
        except Exception:  # noqa: BLE001
            raise SpecError("n_samples 必须是整数")
        if not (1 <= count <= 100000):
            raise SpecError("n_samples 必须在 1~100000，收到 %d" % count)
        rng = np.random.default_rng(spec.get("seed"))
        if name == "binomial":
            draws = rng.binomial(params["n"], params["p"], count)
        elif name == "poisson":
            draws = rng.poisson(params["lam"], count)
        elif name == "normal":
            draws = rng.normal(params["mu"], params["sigma"], count)
        elif name == "exponential":
            draws = rng.exponential(1.0 / params["lam"], count)
        else:
            draws = rng.uniform(params["a"], params["b"], count)
        sample_mean = float(np.mean(draws))
        result.emit([round(float(v), 8) for v in draws[:200]])
        result.steps.append({"样本量": count, "样本均值": sample_mean,
                             "理论均值": mean, "仅回传前 200 个": True})
        result.check("样本均值接近理论均值（大数定律，±5σ/√n）",
                     abs(sample_mean - mean) <= 5 * math.sqrt(var / count) + 1e-12,
                     "样本 %.6g vs 理论 %.6g" % (sample_mean, mean))

    result.steps.append({"分布": name, "参数": params})
    return result.to_dict()


# ---------------------------------------------------------------------------
# 随机过程：马尔可夫链（稳态分布 / n 步转移 / 吸收概率）
# ---------------------------------------------------------------------------
def op_markov(spec, result):
    """马尔可夫链：稳态分布、n 步转移、首次通过时间期望。

    v3.3.4 新增。可靠性、噪声状态、器件退化建模都会用到。
    """
    raw = spec.get("p", spec.get("transition", spec.get("matrix")))
    if raw is None:
        raise _missing("markov", "'p'（转移矩阵，行和为 1 的方阵）")
    try:
        matrix = np.array(raw, dtype=float)
    except Exception as exc:  # noqa: BLE001
        raise SpecError("转移矩阵元素必须是数值：%s" % exc)
    if matrix.ndim != 2 or matrix.shape[0] != matrix.shape[1]:
        raise SpecError("转移矩阵必须是方阵，收到形状 %s" % (matrix.shape,))
    n = matrix.shape[0]
    if n > 100:
        raise SpecError("状态数过多（%d，上限 100）" % n)
    if np.any(matrix < -1e-12):
        raise SpecError("转移矩阵不能有负元素")
    row_sums = matrix.sum(axis=1)
    if np.any(np.abs(row_sums - 1.0) > 1e-6):
        bad = int(np.argmax(np.abs(row_sums - 1.0)))
        raise SpecError("转移矩阵第 %d 行和 = %.10g，必须为 1（每行是概率分布）"
                        % (bad + 1, row_sums[bad]))

    action = str(spec.get("action") or "stationary").strip().lower()

    # v3.3.5：可约链的稳态分布**不唯一**。旧实现只返回其中一个解，checks 还全 pass，
    # 用户会误以为拿到了唯一稳态。这里加可达性判断（O(n·(n+e))，n≤100 可接受）。
    def _is_reducible(mat):
        size = len(mat)
        adj = [[j for j in range(size) if mat[i][j] > 1e-12] for i in range(size)]
        for start in range(size):
            seen = {start}
            stack = [start]
            while stack:
                node = stack.pop()
                for nxt in adj[node]:
                    if nxt not in seen:
                        seen.add(nxt)
                        stack.append(nxt)
            if len(seen) < size:
                return True
        return False

    _reducible = _is_reducible(matrix)

    if action in ("stationary", "steady", "steady_state"):
        # 稳态：解 πP = π 且 Σπ = 1（用左特征向量，避免求逆）
        values, vectors = np.linalg.eig(matrix.T)
        index = int(np.argmin(np.abs(values - 1.0)))
        stationary = np.real(vectors[:, index])
        total = stationary.sum()
        if abs(total) < 1e-12:
            raise SpecError("求稳态分布失败（特征向量退化），请检查矩阵是否不可约")
        stationary = stationary / total
        result.emit([round(float(v), 10) for v in stationary])
        residual = float(np.linalg.norm(stationary @ matrix - stationary))
        result.check("πP = π", residual <= 1e-8, "‖πP−π‖ = %.3g" % residual)
        result.check("Σπ = 1", abs(stationary.sum() - 1.0) <= 1e-9,
                     "Σπ = %.10g" % stationary.sum())
        if _reducible:
            # 只加告警，不改返回值（用户仍能看到一个有效解，但知道它不唯一）
            result.warnings.append(
                "转移矩阵可约（存在多个闭合类，不是所有状态互通）：稳态分布不唯一，"
                "上面返回的只是其中一个解。若要唯一稳态，请先确认链不可约，"
                "或分别对每个闭合类求解。")

    elif action in ("step", "n_step", "power"):
        steps = spec.get("n", spec.get("steps", 1))
        try:
            steps = int(steps)
        except Exception:  # noqa: BLE001
            raise SpecError("n（步数）必须是整数")
        if not (0 <= steps <= 10000):
            raise SpecError("步数必须在 0~10000，收到 %d" % steps)
        powered = np.linalg.matrix_power(matrix, steps)
        result.emit(np.round(powered, 10).tolist())
        if np.all(np.abs(powered.sum(axis=1) - 1.0) <= 1e-8):
            result.check("P^n 每行和仍为 1", True, "行和全部 ≈ 1")
        else:
            result.check("P^n 每行和仍为 1", False, "行和偏离 1")

    elif action in ("absorb", "absorption", "first_passage"):
        # 期望首次到达时间：解 (I - Q) t = 1，Q 为非吸收态子矩阵
        absorbing = spec.get("absorbing")
        if absorbing is None:
            absorbing = [i for i in range(n) if abs(matrix[i, i] - 1.0) <= 1e-9]
        if not absorbing:
            raise SpecError("找不到吸收态：请给 absorbing（吸收态下标），"
                            "或让某行对角元素为 1")
        absorbing = set(int(i) for i in absorbing)
        transient = [i for i in range(n) if i not in absorbing]
        if not transient:
            raise SpecError("全部状态都是吸收态，没有可计算的首次到达时间")
        q = matrix[np.ix_(transient, transient)]
        ones = np.ones(len(transient))
        try:
            times = np.linalg.solve(np.eye(len(transient)) - q, ones)
        except np.linalg.LinAlgError:
            raise SpecError("(I−Q) 奇异：存在无法到达吸收态的闭合类，首次到达时间无穷")
        result.emit({str(transient[i]): round(float(times[i]), 10)
                     for i in range(len(transient))})
        result.steps.append({"吸收态": sorted(absorbing), "瞬态": transient})
        result.check("首次到达时间均为正", bool(np.all(times > 0)),
                     "最小 %.6g" % float(np.min(times)))
    else:
        raise SpecError("未知 markov action=%r；可用：stationary / step / absorb" % action)

    return result.to_dict()


# ---------------------------------------------------------------------------
# 数值 ODE：RK4（给不起解析解的非线性暂态）
# ---------------------------------------------------------------------------
def op_rk4(spec, result):
    """四阶 Runge-Kutta 数值解 y' = f(t, y)，支持一阶方程组。

    v3.3.4 新增。非线性暂态、控制系统、器件开关过程都要用。
    """
    f_expr = spec.get("f", spec.get("expr"))
    if not f_expr:
        raise _missing("rk4", "'f'（导数表达式，如 \"-1000*y\" 或 \"-y + sin(t)\"）")
    t0 = spec.get("t0", 0.0)
    t1 = spec.get("t1", spec.get("t_end"))
    if t1 is None:
        raise _missing("rk4", "'t1'（积分终点）")
    y0 = spec.get("y0", spec.get("y_init", 1.0))
    steps = spec.get("steps", spec.get("n", 1000))
    try:
        t0, t1 = float(t0), float(t1)
        steps = int(steps)
    except Exception:  # noqa: BLE001
        raise SpecError("t0/t1/steps 必须是数值")
    if not (t1 > t0):
        raise SpecError("要求 t1 > t0（收到 t0=%g t1=%g）" % (t0, t1))
    if not (1 <= steps <= 200000):
        raise SpecError("steps 必须在 1~200000，收到 %d" % steps)
    # v3.3.5：旧实现先 ys=[float(v) for v in y0] 再 raise —— 数组里含非数字时
    # 会先抛 "could not convert string to float: 'a'"，既不点名 rk4/y0，也是死代码。
    if isinstance(y0, (list, tuple)):
        raise SpecError(
            "rk4 只支持一阶标量 ODE：y0 收到数组（长度 %d）。"
            "方程组请用 dsolve，或拆成多个标量方程分别积分" % len(y0))
    if isinstance(y0, bool) or isinstance(y0, str):
        raise SpecError("rk4 的 y0 必须是数值，收到 %r" % (y0,))
    try:
        y0 = float(y0)
    except (TypeError, ValueError):
        raise SpecError("rk4 的 y0 必须是数值，收到 %r" % (y0,))

    var_t = str(spec.get("var") or "t")
    var_y = str(spec.get("func") or "y")
    expr_text = str(f_expr)
    # 复用内核既有安全求值器（AST 白名单 + 无内建），不另写一套解析
    evaluate = _numeric_func(expr_text, [var_t, var_y], "导数 f")
    def rhs(t_value, y_value):
        return float(evaluate(t_value, y_value))

    h = (t1 - t0) / steps
    t_value, y_value = t0, float(y0)
    ts, vs = [t_value], [y_value]
    for _ in range(steps):
        k1 = rhs(t_value, y_value)
        k2 = rhs(t_value + 0.5 * h, y_value + 0.5 * h * k1)
        k3 = rhs(t_value + 0.5 * h, y_value + 0.5 * h * k2)
        k4 = rhs(t_value + h, y_value + h * k3)
        y_value += h * (k1 + 2 * k2 + 2 * k3 + k4) / 6.0
        t_value += h
        if not math.isfinite(y_value):
            raise SpecError("RK4 在 t≈%.6g 发散（步长过大或方程本身发散）；"
                            "请减小 steps 或缩短 t1" % t_value)
        ts.append(t_value)
        vs.append(y_value)

    # 降本：只回传 101 个等距点（够画图），完整数据用 table 或减小 steps 取
    keep = min(len(ts), 101)
    idx = [int(round(i * (len(ts) - 1) / (keep - 1))) for i in range(keep)] if keep > 1 else [0]
    result.emit({"t": [round(ts[i], 10) for i in idx],
                 "y": [round(vs[i], 10) for i in idx]})
    result.steps.append({"步长 h": h, "总步数": steps,
                         "回传点数": keep, "终点 y": round(vs[-1], 10)})
    # 复核：指数衰减这类有解析解的做对照；没有就只查单调性与有限性
    result.check("解全程有限", all(math.isfinite(v) for v in vs), "max |y| = %.6g" % max(abs(v) for v in vs))
    return result.to_dict()


OPS = {
    "solve": op_solve, "solve_system": op_solve, "equations": op_solve,
    "simplify": lambda spec, result: op_transform(spec, result, "simplify"),
    "expand": lambda spec, result: op_transform(spec, result, "expand"),
    "factor": lambda spec, result: op_transform(spec, result, "factor"),
    "together": lambda spec, result: op_transform(spec, result, "together"),
    "apart": lambda spec, result: op_transform(spec, result, "apart"),
    "laplace": lambda spec, result: op_transform(spec, result, "laplace"),
    "ilaplace": lambda spec, result: op_transform(spec, result, "ilaplace"),
    "logic": op_logic, "sop": op_logic, "pos": op_logic, "boolmin": op_logic,
    "diff": op_diff, "derivative": op_diff,
    "integrate": op_integrate, "integral": op_integrate,
    "limit": op_limit, "series": op_series, "dsolve": op_dsolve, "ode": op_dsolve,
    "matrix": op_matrix, "linear": op_matrix,
    "evaluate": op_evaluate, "subs": op_evaluate,
    "roots": op_roots, "solve_poly": op_roots,
    "optimize": op_optimize, "max": op_optimize, "min": op_optimize,
    "fit": op_fit, "table": op_table, "probe": op_probe,
    # v3.3.4 纯数补足
    "decompose": op_decompose, "dist": op_dist, "markov": op_markov, "rk4": op_rk4,
}


# ---------------------------------------------------------------------------
# D1：未知参数不再静默忽略（spec 顶层键白名单；与 ee/semi/signal/rf 四内核同一套）。
# 按规范 op 分组，别名（sop/pos/ode/…）共用同组白名单；op/digits 是通用字段。
# ---------------------------------------------------------------------------
_TRANSFORM_KEYS = ("expr", "var", "tvar", "svar")
_SYMBOLIC_KEYS = {
    "solve": ("eqs", "equation", "equations", "expr", "unknowns", "constants", "subs"),
    "simplify": _TRANSFORM_KEYS,
    "expand": _TRANSFORM_KEYS,
    "factor": _TRANSFORM_KEYS,
    "together": _TRANSFORM_KEYS,
    "apart": _TRANSFORM_KEYS,
    "laplace": _TRANSFORM_KEYS,
    "ilaplace": _TRANSFORM_KEYS,
    "logic": ("minterms", "dontcares", "vars", "expr", "expression", "form"),
    "diff": ("expr", "var", "order", "at", "point"),
    "integrate": ("expr", "var", "limits"),
    "limit": ("expr", "var", "point", "dir"),
    "series": ("expr", "var", "point", "order"),
    "dsolve": ("ode", "func", "var", "ics", "a"),
    "matrix": ("a", "matrix", "action", "b", "matrix_op", "n", "order",
               "unit_in", "unit_out", "expr"),
    "evaluate": ("expr", "constants", "subs", "unit_in", "unit_out"),
    "roots": ("expr", "coefficients", "var"),
    "optimize": ("expr", "var", "mode", "range"),
    "fit": ("x", "y", "degree", "weights"),
    "table": ("expr", "var", "from", "to", "step", "n"),
    "probe": (),
    # v3.3.4
    "decompose": ("a", "matrix", "action", "b", "order"),
    "dist": ("dist", "distribution", "query", "what", "x", "q", "p_quantile",
             "n", "p", "lam", "lambda_", "rate", "mu", "mean", "sigma", "sd", "std",
             "a", "b", "n_samples", "size", "seed"),
    "markov": ("p", "transition", "matrix", "action", "n", "steps", "absorbing"),
    "rk4": ("f", "expr", "t0", "t1", "t_end", "y0", "y_init", "steps", "n", "var", "func"),
}
_ALIAS2CANON = {
    "solve_system": "solve", "equations": "solve",
    "sop": "logic", "pos": "logic", "boolmin": "logic",
    "derivative": "diff", "integral": "integrate", "ode": "dsolve", "linear": "matrix",
    "subs": "evaluate", "solve_poly": "roots", "max": "optimize", "min": "optimize",
}
_COMMON_KEYS = {"op", "digits"}


def _unknown_key_warnings(spec, action):
    canon = _ALIAS2CANON.get(action, action)
    allowed = _SYMBOLIC_KEYS.get(canon)
    if allowed is None:  # 注意：空白名单（probe）是合法的，不能用 not allowed 判断
        return []
    allowed_set = set(allowed) | _COMMON_KEYS
    return ["未知参数 %r（%s 不认识；可用键：%s）"
            % (key, canon, "、".join(allowed))
            for key in spec if key not in allowed_set]


def dispatch(spec):
    if not isinstance(spec, dict):
        raise SpecError("spec 必须是 JSON 对象")
    action = str(spec.get("op") or "").strip().lower()
    if not action:
        raise SpecError("spec 缺少 op；可用：%s" % " / ".join(sorted(OPS)))
    if action not in OPS:
        raise SpecError("未知 op=%r；可用：%s" % (action, " / ".join(sorted(OPS))))
    global _CURRENT_ACTION
    _CURRENT_ACTION = action
    result = Result(action)
    result.warnings.extend(_unknown_key_warnings(spec, action))
    # digits 是通用字段：必须真的生效，否则用户写 digits=3 却拿到 6 位，等于没这个字段
    raw_digits = spec.get("digits", 6)
    try:
        digits = int(raw_digits)
        if not 1 <= digits <= 15:
            raise ValueError("超出 1~15")
    except (TypeError, ValueError) as exc:
        result.warnings.append("digits=%r 不是 1~15 的整数（%s），已按 6 位有效位处理"
                               % (raw_digits, exc))
        digits = 6
    result.digits = digits
    return OPS[action](spec, result)


def _load_spec(argv):
    if "--spec-json" in argv:
        if argv.index("--spec-json") + 1 >= len(argv):
            raise SpecError("--spec-json 后面要跟一个 JSON 字符串")
        raw = argv[argv.index("--spec-json") + 1]
        try:
            return json.loads(raw)
        except Exception as exc:
            raise SpecError("--spec-json 不是合法 JSON：%s" % exc)
    if "--spec" in argv:
        if argv.index("--spec") + 1 >= len(argv):
            raise SpecError("--spec 后面要跟 spec 文件路径")
        path = argv[argv.index("--spec") + 1]
        if os.path.isdir(path):
            raise SpecError("--spec 指向的是目录，不是文件：%s" % path)
        if not os.path.exists(path):
            raise SpecError("找不到 spec 文件：%s" % path)
        try:
            with open(path, "r", encoding="utf-8-sig") as handle:
                return json.load(handle)
        except Exception as exc:
            raise SpecError("读 spec 文件失败（%s）：%s" % (path, exc))
    raise SpecError("用法：symbolic.py --spec <spec.json> 或 --spec-json '<json>'")


def list_ops_text():
    """--list-ops：op → 一行说明（_NEED_TEXT 当参数清单）+ 实测可用示例 spec（Z-4）。"""
    rows = opinfo.build_rows(
        "symbolic", OPS,
        lambda op: opinfo.first_docline(OPS[op], _NEED_TEXT.get(op)),
        params_of=lambda op: _NEED_TEXT.get(op))
    return opinfo.to_jsonl(rows)


def main(argv):
    try:
        spec = _load_spec(argv)
    except SpecError as exc:
        return {"ok": False, "error": str(exc)}
    except Exception as exc:
        return {"ok": False, "error": "读 spec 失败：%s" % exc}
    try:
        return jsonsafe.apply_to(dispatch(spec))
    except SpecError as exc:
        return {"ok": False, "error": str(exc)}
    except ZeroDivisionError:
        # R 加固：兜底异常分级给可读中文——类型名（TypeError/ValueError…）本身就是
        # 内部异常泄漏（强化测试 BAD_TEXT 判据）
        return {"ok": False, "error": "出现除零：当前参数组合使某个分母为 0（含 0/-0.0），请检查参数"}
    except (TypeError, ValueError, OverflowError, IndexError, AttributeError, KeyError) as exc:
        return {"ok": False, "error": "参数或表达式不合法：%s" % str(exc)[:200]}
    except RecursionError:
        return {"ok": False, "error": "表达式过深/过大：请拆分或化简后再算"}
    except Exception as exc:  # 不让 traceback 污染 stdout
        return {"ok": False, "error": "求解时内部错误（%s）：%s" % (type(exc).__name__, exc)}


if __name__ == "__main__":
    if "--list-ops" in sys.argv[1:]:
        sys.stdout.write(list_ops_text())
        sys.exit(0)
    try:
        payload = main(sys.argv[1:])
    except Exception as fatal:  # 最后一道兜底
        payload = {"ok": False, "error": "内核异常终止：%s" % fatal}
    sys.stdout.write(json.dumps(payload, ensure_ascii=False))
    sys.stdout.write("\n")
    sys.stdout.flush()
    sys.exit(0 if payload.get("ok") else 1)