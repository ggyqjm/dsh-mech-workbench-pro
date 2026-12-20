#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""扩展学科内核作者 SDK（extension API v1，纯标准库）。

新增一个学科内核只需要：
  1. 在 `extensions/<id>/extension.json` 声明 kind=subject 与 namespace；
  2. 在入口 .py 里用 `SubjectKernel` 注册 ops；
  3. CLI 交给 `SubjectKernel.main()` 统一处理。

行为约定与内置内核一致：
  * `python kernel.py --list-ops` 每行一个 JSON（op/summary/params/example_spec）；
  * `python kernel.py --spec <file>` 输出恰好一个 JSON 对象；
  * 成功 `{ok: true, op, data, steps, checks, warnings?, summary?}`；
  * 参数错误 `{ok: false, error, error_code: "bad_spec", hint?}`，退出码 1。

这个文件不依赖 numpy / matplotlib，也不反向 import 插件核心模块，保证第三方
学科内核可以单独测试、单独运行。
"""

import json
import math
import sys


class SpecError(Exception):
    """输入 spec 不合法（可读中文原因）。"""

    def __init__(self, message, hint=""):
        Exception.__init__(self, message)
        self.message = str(message)
        self.hint = str(hint or "")


class Result(object):
    """单个 op 的返回容器；字段与内置分析内核保持同口径。"""

    def __init__(self, op):
        self.op = op
        self.data = {}
        self.steps = []
        self.checks = []
        self.warnings = []
        self.summary = None

    def step(self, text):
        """记录一步推导/计算说明（给模型和用户看的可读步骤）。"""
        self.steps.append(str(text))
        return self

    def check(self, name, passed, note=""):
        """记录一条自检；未通过会自动追加一条 warning。"""
        passed = bool(passed)
        self.checks.append({"name": str(name), "pass": passed, "note": str(note)})
        if not passed:
            self.warnings.append("复核未通过：%s（%s）" % (name, note))
        return passed

    def warn(self, text):
        self.warnings.append(str(text))
        return self

    def to_dict(self):
        out = {
            "ok": True,
            "op": self.op,
            "data": self.data,
            "steps": self.steps,
            "checks": self.checks,
        }
        if self.warnings:
            out["warnings"] = self.warnings
        if self.summary:
            out["summary"] = str(self.summary)
        return out


def _sanitize(value):
    """把非有限浮点递归替换成 None，保证 stdout 是严格 JSON。"""
    if isinstance(value, dict):
        for key in list(value):
            value[key] = _sanitize(value[key])
        return value
    if isinstance(value, list):
        for index in range(len(value)):
            value[index] = _sanitize(value[index])
        return value
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


class SubjectKernel(object):
    """轻量学科内核基类/装饰器容器。

    示例::

        kernel = SubjectKernel("statics_extra", "结构力学扩展")

        @kernel.op("section_modulus", summary="计算矩形截面抗弯模量",
                   params="b, h", fields=("b", "h"), example={"b": 0.1, "h": 0.2})
        def section_modulus(spec, result):
            b = float(spec["b"]); h = float(spec["h"])
            result.data = {"W": b * h * h / 6.0}
            result.check("正数", b > 0 and h > 0, "b/h 必须为正")
            result.summary = "W=%.6g m^3" % result.data["W"]
            return result
    """

    def __init__(self, namespace, title="", version="1.0.0", description=""):
        self.namespace = str(namespace or "").strip()
        self.title = str(title or self.namespace)
        self.version = str(version or "1.0.0")
        self.description = str(description or "")
        self._ops = {}

    def op(self, name, summary="", params="", fields=None, example=None):
        """注册一个 op；`fields` 非空时，对未声明字段追加 warning。"""

        def decorator(fn):
            op_name = str(name).strip()
            if not op_name:
                raise ValueError("op name 不能为空")
            if op_name in self._ops:
                raise ValueError("重复注册 op: %s" % op_name)
            meta = {
                "fn": fn,
                "summary": str(summary or (fn.__doc__ or "").strip().splitlines()[0]
                               if (summary or fn.__doc__) else ""),
                "params": str(params or ""),
                "fields": set(fields) if fields is not None else None,
                "example": dict(example) if isinstance(example, dict) else None,
            }
            self._ops[op_name] = meta
            return fn

        return decorator

    def list_ops(self):
        rows = []
        for name, meta in self._ops.items():
            row = {"op": name, "summary": meta["summary"], "params": meta["params"]}
            if meta["example"] is not None:
                example = dict(meta["example"])
                example.setdefault("op", name)
                row["example_spec"] = example
            rows.append(row)
        return rows

    def dispatch(self, spec):
        if not isinstance(spec, dict):
            raise SpecError("spec 必须是 JSON 对象")
        op = str(spec.get("op") or "").strip()
        if not op:
            raise SpecError("缺少 op 字段", "可用 op：%s" % "、".join(self._ops))
        meta = self._ops.get(op)
        if meta is None:
            raise SpecError("未知 op=%r" % op, "可用 op：%s" % "、".join(self._ops))
        result = Result(op)
        fields = meta["fields"]
        if fields is not None:
            allowed = set(fields) | {"op"}
            for key in sorted(set(spec) - allowed):
                result.warn("未知参数 %r（%s 不认识；可用：%s）"
                            % (key, op, "、".join(sorted(allowed))))
        returned = meta["fn"](spec, result)
        if isinstance(returned, Result):
            result = returned
        elif isinstance(returned, dict):
            result.data = returned
        payload = _sanitize(result.to_dict())
        return payload

    def main(self, argv):
        try:
            args = list(argv or [])
            if "--list-ops" in args:
                for row in self.list_ops():
                    sys.stdout.write(json.dumps(row, ensure_ascii=False) + "\n")
                return 0
            spec_path = None
            spec_json = None
            index = 0
            while index < len(args):
                item = args[index]
                if item == "--spec" and index + 1 < len(args):
                    spec_path = args[index + 1]
                    index += 2
                elif item == "--spec-json" and index + 1 < len(args):
                    spec_json = args[index + 1]
                    index += 2
                else:
                    index += 1
            if spec_path:
                with open(spec_path, "r", encoding="utf-8-sig") as handle:
                    spec = json.load(handle)
            elif spec_json is not None:
                spec = json.loads(spec_json)
            else:
                raise SpecError("缺少 --spec <file> 或 --spec-json <json>")
            payload = self.dispatch(spec)
            sys.stdout.write(json.dumps(payload, ensure_ascii=False))
            return 0
        except SpecError as exc:
            payload = {"ok": False, "error": exc.message, "error_code": "bad_spec"}
            if exc.hint:
                payload["hint"] = exc.hint
            sys.stdout.write(json.dumps(payload, ensure_ascii=False))
            return 1
        except Exception as exc:  # noqa: BLE001 - CLI 边界必须返回可读 JSON
            payload = {
                "ok": False,
                "error": "扩展内核 %s 异常终止：%s: %s"
                         % (self.namespace or "?", type(exc).__name__, exc),
                "error_code": "kernel_error",
            }
            sys.stdout.write(json.dumps(payload, ensure_ascii=False))
            return 1


__all__ = ["SpecError", "Result", "SubjectKernel"]