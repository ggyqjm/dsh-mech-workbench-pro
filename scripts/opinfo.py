# -*- coding: utf-8 -*-
"""--list-ops 共享实现（Z-4）：每个 op 输出一行 JSON（op / summary / params / example_spec）。

为什么要有这个文件
------------------
v1.0.2 的 222 个 op 里 187 个没有任何示例 spec——op 自己的 docstring 其实写得很好，
但只有翻源码才看得到。本模块给每个内核一条 `--list-ops` 通道：

    <PY> scripts/semi.py --list-ops
    {"op": "diffusion", "summary": "…", "params": "…", "example_spec": {"op": "diffusion", …}}

example_spec 全部来自 scripts/op_examples.json——强化测试实测跑通的 222 个 spec
（含全部别名），不是手编数据。输出是 JSONL（每行恰好含一次 "op"），方便管道过滤。
"""

import json
import os

_EXAMPLES = None


def _examples():
    global _EXAMPLES
    if _EXAMPLES is None:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "op_examples.json")
        try:
            with open(path, "r", encoding="utf-8") as handle:
                _EXAMPLES = json.load(handle)
        except Exception as exc:  # 示例库缺失不挡 --list-ops 本身
            _EXAMPLES = {}
            _EXAMPLES["_load_error"] = str(exc)
    return _EXAMPLES


def _resolve_params(ops, params_of):
    """别名（ms/snell/coding…）查不到参数清单时，按"同一 op 函数对象"取规范名的清单。

    op_register 先注册规范名再注册别名，所以同一函数对象第一次查到非 None 的
    就是规范名的参数文本；别名直接复用它。
    """
    canonical = {}
    for op, fn in ops.items():
        text = params_of(op)
        key = id(fn)
        if text is not None and key not in canonical:
            canonical[key] = text
    return {op: params_of(op) or canonical.get(id(ops[op])) for op in ops}


def build_rows(kernel, ops, summary_of, params_of=None):
    """rows：[{op, summary, params?, example_spec}]，按 op 名排序（含全部别名）。"""
    examples = _examples().get(kernel, {})
    params_map = _resolve_params(ops, params_of) if params_of is not None else {}
    rows = []
    for op in sorted(ops):
        entry = examples.get(op) or {}
        spec = entry.get("spec")
        if isinstance(spec, dict):
            spec = dict(spec)
            spec["op"] = op
        else:
            spec = None
        row = {"op": op, "summary": summary_of(op)}
        if params_of is not None:
            row["params"] = params_map.get(op)
        row["example_spec"] = spec
        rows.append(row)
    return rows


def to_jsonl(rows):
    return "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)


def first_docline(fn, fallback="见该 op 的说明"):
    """op 函数 docstring 的第一行（lambda/无 docstring 时退回 fallback）。"""
    doc = (getattr(fn, "__doc__", None) or "").strip().splitlines()
    return doc[0].strip() if doc else fallback
