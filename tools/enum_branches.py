#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""枚举分支发现（v1.5-A2）：静态扫描各内核 op，找出「按字符串枚举取值分支」的 spec 键。

背景（B4 返单复核裁决）：legal_grid_sweep 只扰动数值叶子，字符串枚举（mode/variant/
kind…）不动 → capture_compare 的种子是 mode="pwm"，capture 分支的 bug 从未被扫到。
本工具用 AST 回答「一个 op 有哪些枚举分支」：

  * 赋值形态：LOCAL = spec.get("key") / str(...get(...)) / 链 .strip().lower()
  * 判据形态：LOCAL == "v" / LOCAL in ("a","b") / LOCAL not in 常量名 /
    LOCAL in 常量名[任意下标]（dict of dict → 各子表键的并集，覆盖
    `_LP_TABLE[variant]` 这类"取值依赖另一枚举"的二级分支）

这里只给**候选**分支集合，不给"合法输入"判断——候选值是否真能跑通由
gen_branch_seeds（生成时逐个 dispatch 实测）与 legal_grid_sweep（组合先验证再扫）
把关。CLI：
  python tools/enum_branches.py                 # 人类可读
  python tools/enum_branches.py --json          # {"kernel:op": {"key": [values...]}}
  python tools/enum_branches.py --kernel mcu,hf # 只扫部分内核
"""
import argparse
import ast
import json
import os
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

PLUGIN = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(PLUGIN, "scripts")
sys.path.insert(0, SCRIPTS)

KERNEL_FILES = [
    "ee", "semi", "signal", "rf", "symbolic", "comm", "mcu", "concept", "em",
    "dsp", "analog", "process", "digital", "ic", "hf",
]

# 自由文本类键：即使被字面量比较也不当枚举分支（名字/表达式/路径类，取值不封闭）
DENY_KEYS = {"op", "out", "title", "expr", "text", "note", "label", "name",
             "id", "file", "path", "var", "vars_name", "unit"}
MAX_VALUES = 32


def _import_kernel(name):
    import importlib
    return importlib.import_module(name)


def _module_constants(tree):
    """模块级字面量常量：名字 → ast 节点（只收 Dict/List/Tuple/Set 字面量）。"""
    consts = {}
    for node in tree.body:
        targets = []
        if isinstance(node, ast.Assign):
            targets = node.targets
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            targets = [node.target]
        for target in targets:
            if isinstance(target, ast.Name) and isinstance(
                    node.value, (ast.Dict, ast.List, ast.Tuple, ast.Set)):
                consts[target.id] = node.value
    return consts


def _string_set(node, consts, depth=0):
    """把字面量/常量名解析成字符串集合；解析不了返回 None。"""
    if depth > 3:
        return None
    if isinstance(node, ast.Constant):
        return {node.value} if isinstance(node.value, str) and node.value else None
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        out = set()
        for item in node.elts:
            part = _string_set(item, consts, depth + 1)
            if part is None:
                return None
            out |= part
        return out
    if isinstance(node, ast.Dict):
        keys = []
        for k in node.keys:
            if not isinstance(k, ast.Constant) or not isinstance(k.value, str) or not k.value:
                return None
            keys.append(k.value)
        return set(keys)
    if isinstance(node, ast.Name) and node.id in consts:
        return _string_set(consts[node.id], consts, depth + 1)
    if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name) \
            and node.value.id in consts:
        base = consts[node.value.id]
        if isinstance(base, ast.Dict) and base.keys:
            unions = set()
            for v in base.values:
                part = _string_set(v, consts, depth + 1)
                if part is None:
                    return None
                unions |= part
            return unions
        return None
    return None


def _spec_get_key(node, depth=0):
    """节点是否是 spec.get("key")（允许 str(...) / .strip() / .lower() / or 默认值包裹）；返回 key。"""
    if depth > 6:
        return None
    if isinstance(node, ast.BoolOp):
        # `spec.get("mode") or "pwm"`：默认值形态，任一支是 spec.get 即认
        for value in node.values:
            key = _spec_get_key(value, depth + 1)
            if key:
                return key
        return None
    if isinstance(node, ast.IfExp):
        return _spec_get_key(node.body, depth + 1) or _spec_get_key(node.orelse, depth + 1)
    cur = node
    while True:
        if isinstance(cur, ast.BoolOp):
            # `spec.get("mode") or "pwm"`：unwrap 到 or 链后逐支递归
            for value in cur.values:
                key = _spec_get_key(value, depth + 1)
                if key:
                    return key
            return None
        if isinstance(cur, ast.IfExp):
            return (_spec_get_key(cur.body, depth + 1)
                    or _spec_get_key(cur.orelse, depth + 1))
        if isinstance(cur, ast.Call) and isinstance(cur.func, ast.Name) and cur.func.id == "str" \
                and cur.args:
            cur = cur.args[0]
            continue
        if isinstance(cur, ast.Call) and isinstance(cur.func, ast.Attribute) \
                and cur.func.attr in ("strip", "lower", "upper"):
            cur = cur.func.value
            continue
        break
    if isinstance(cur, ast.Subscript) and isinstance(cur.value, ast.Name) \
            and isinstance(cur.slice, ast.Constant) and isinstance(cur.slice.value, str):
        return cur.slice.value
    if isinstance(cur, ast.Call) and isinstance(cur.func, ast.Attribute) \
            and cur.func.attr == "get" and cur.args \
            and isinstance(cur.args[0], ast.Constant) \
            and isinstance(cur.args[0].value, str):
        receiver = cur.func.value
        if isinstance(receiver, ast.Name):
            return cur.args[0].value
    return None


def _scan_function(fn_node, consts):
    """单个 op 函数 → {key: set(values)}。"""
    local_key = {}
    for node in ast.walk(fn_node):
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            value = node.value if isinstance(node, ast.Assign) else node.value
            key = _spec_get_key(value) if value is not None else None
            if key:
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for target in targets:
                    if isinstance(target, ast.Name):
                        local_key[target.id] = key
    found = {}

    def add(key, values):
        if not key or key in DENY_KEYS:
            return
        vals = {v for v in values if v}
        if 2 <= len(vals) <= MAX_VALUES:
            found.setdefault(key, set()).update(vals)

    for node in ast.walk(fn_node):
        if not isinstance(node, ast.Compare):
            continue
        key = _spec_get_key(node.left)
        if not key and isinstance(node.left, ast.Name):
            key = local_key.get(node.left.id)
        if not key:
            continue
        for op, comparator in zip(node.ops, node.comparators):
            if isinstance(op, (ast.In, ast.NotIn)):
                values = _string_set(comparator, consts)
                if values:
                    add(key, values)
            elif isinstance(op, (ast.Eq, ast.NotEq, ast.Is, ast.IsNot)):
                values = _string_set(comparator, consts)
                if values:
                    add(key, values)
    return found


def discover_kernel(module):
    """一个内核模块 → {op: {key: sorted(values)}}。"""
    import inspect
    src = inspect.getsource(module)
    tree = ast.parse(src)
    consts = _module_constants(tree)
    funcs = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}
    ops = getattr(module, "OPS", {}) or {}
    out = {}
    for op_name, fn in ops.items():
        fn_name = getattr(fn, "__name__", None)
        node = funcs.get(fn_name or "")
        if node is None:
            continue
        found = _scan_function(node, consts)
        if found:
            out[op_name] = {k: sorted(v) for k, v in sorted(found.items())}
    return out


def discover(kernel_names=None):
    """{f"{kernel}:{op}": {key: [values]}}。"""
    result = {}
    for name in (kernel_names or KERNEL_FILES):
        module = _import_kernel(name)
        for op, branches in discover_kernel(module).items():
            result["%s:%s" % (name, op)] = branches
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    parser.add_argument("--kernel", default="", help="只扫这些内核（逗号分隔，默认全部）")
    args = parser.parse_args()
    names = [x for x in args.kernel.split(",") if x] or None
    result = discover(names)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
        return 0
    total_branches = 0
    for full_op in sorted(result):
        for key, values in result[full_op].items():
            total_branches += len(values)
            print("%-34s %-12s : %s" % (full_op, key, " / ".join(values)))
    print("=" * 78)
    print("枚举分支发现：%d 个 op 带枚举键，共 %d 个分支值" % (len(result), total_branches))
    return 0


if __name__ == "__main__":
    sys.exit(main())
