"""受限数学表达式求值器（纯标准库 + NumPy，不依赖 sympy）。

从 symbolic.py 抽出的公共安全求值层：signal.py 的表达式类算子只需要数值求值，
不必为一个表达式冷加载 sympy（实测首次导入 ~0.95 s）。所有 AST 白名单、DoS 防护与
报错文案保持与 symbolic.py 原实现逐字一致。
"""
import math

import numpy as np


class SpecError(Exception):
    """spec 本身有问题：一律给出可读中文原因，不抛 traceback 到 stdout。"""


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

