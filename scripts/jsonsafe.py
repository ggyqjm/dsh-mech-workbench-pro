# -*- coding: utf-8 -*-
"""严格 JSON 出口的通用兜底：递归清洗非有限浮点（inf/nan → None）。

为什么要有这个文件
------------------
json.dumps 默认把 float('inf') 写成字面量 `Infinity`——那不是合法 JSON，
node 侧 JSON.parse 直接抛错，模型看到的是"整个调用失败"（v1.0.3 修的
rf:plane_wave 在理想介质 σ=0 下就是这样死的：skin_depth=1/α，α=0 → inf）。
ee/semi 的 `_clean_obj` 走的是"发现非有限值就 raise"的守卫，同样能挡住非法
JSON，契约保留不动；本模块给其余内核（rf/signal/symbolic/comm/mcu）用：
在 main() 出口把散落的 inf/nan 就地置 None，并返回告警文案——
"值无定义"要如实告诉调用方，绝不能静默丢字段，也不能让整个调用崩掉。
"""

import math


def sanitize_json(value, _path="data"):
    """递归把 dict/list 里的非有限 float 就地置 None。

    返回告警文案列表（每处一条，带字段路径）。int/bool/str 原样放行；
    只处理 float，因为 inf/nan 只可能以 float 形态出现在结果里。
    """
    problems = []
    if isinstance(value, dict):
        for key in list(value):
            item = value[key]
            if isinstance(item, float) and not math.isfinite(item):
                value[key] = None
                problems.append("%s.%s=%r 不是有限数（JSON 无法表示），已置 null；"
                                "该字段在当前输入下无定义" % (_path, key, item))
            elif isinstance(item, (dict, list)):
                problems.extend(sanitize_json(item, "%s.%s" % (_path, key)))
    elif isinstance(value, list):
        for index in range(len(value)):
            item = value[index]
            if isinstance(item, float) and not math.isfinite(item):
                value[index] = None
                problems.append("%s[%d]=%r 不是有限数（JSON 无法表示），已置 null；"
                                "该字段在当前输入下无定义" % (_path, index, item))
            elif isinstance(item, (dict, list)):
                problems.extend(sanitize_json(item, "%s[%d]" % (_path, index)))
    return problems


def apply_to(payload):
    """清洗 payload 并把告警并进它的 warnings 字段（就地修改，返回 payload）。

    成功结果才需要清洗；错误 payload（{"ok": false, "error": ...}）没有数值字段，
    走一遍也无害。warnings 键可能原本不存在，按需创建。
    """
    warnings = sanitize_json(payload)
    if warnings:
        existing = payload.get("warnings")
        if isinstance(existing, list):
            existing.extend(warnings)
        else:
            payload["warnings"] = warnings
    return payload
