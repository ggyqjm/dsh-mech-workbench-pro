# -*- coding: utf-8 -*-
"""v1.11.0 M7：模电模板库（参数化教材电路）。

模板 = 参考网表（元件/节点顺序 = 已验证的金标准拓扑）+ 参数表 + 端口名。
`spec.template` + `spec.params` → 展开成**现有 netlist**，走今天的渲染路径
（零新渲染器）。坐标由该拓扑的确定性布局给出：同一模板换参数只改数值，
不改拓扑/元件顺序，因此几何逐点不变（判据 `template-geometry-stable`）。

为什么不用"显式坐标表"：v1.10 的 circuitikz 主通道明确拒绝 `spec.nodes`
（v1_layout_unsupported），mpl 通道也不吃显式坐标；把坐标塞进 `spec.nodes`
既走不通、也会把 IR 的坐标泄漏口从 G19 扩到整个模板库。本轮先把
"拓扑冻结 + 参数替换"做成可审计的最小闭环；显式相对坐标表留到 M7 全量
8 模板时再固化（届时需要布局层的 template_nodes 通道）。

口径：
  * 模板命中 → layout="template:<id>"，参数原样回显（template-spec-opaque）；
  * 未命中 → 现有自动布局，layout="auto"；
  * 缺参数 → 可读拒答并列出缺哪个（不猜默认值掩盖缺项；默认值只用于
    "用户没写但模板声明了 default"的字段，且会回显）。
"""

import copy

TEMPLATES = {}


class TemplateError(Exception):
    """模板错误：可读中文 + 机器可读 code（由调用方转 V2Error）。"""

    def __init__(self, message, code="template_error", patch=None):
        super().__init__(message)
        self.message = message
        self.code = code
        self.patch = patch or {}


def register(template):
    TEMPLATES[template["id"]] = template
    for alias in template.get("aliases") or []:
        TEMPLATES.setdefault(alias, template)
    return template


def get(template_id):
    obj = TEMPLATES.get(str(template_id or "").strip())
    if obj is None:
        raise TemplateError(
            "未知模板 %r；可用：%s" % (template_id, "、".join(sorted(
                t["id"] for t in {id(v): v for v in TEMPLATES.values()}.values()))),
            code="unknown_template")
    return obj


def list_templates():
    seen = {}
    for tpl in TEMPLATES.values():
        seen[tpl["id"]] = {"id": tpl["id"], "aliases": list(tpl.get("aliases") or []),
                           "params": sorted((tpl.get("params") or {}).keys())}
    return [seen[k] for k in sorted(seen)]


def _fmt_param(spec, name):
    value = spec[name]
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, (int, float)):
        return ("%g" % value)
    return str(value).strip()


def expand(spec):
    """把 `spec.template` + `spec.params` 展开成普通 netlist spec（幂等）。

    已展开（带 `_template_info`）直接返回原对象，避免两次展开。
    """
    if spec.get("_template_info"):
        return spec
    tid = spec.get("template")
    if not tid:
        return spec
    tpl = get(tid)
    params_in = spec.get("params")
    if params_in is None:
        params_in = {}
    if not isinstance(params_in, dict):
        raise TemplateError("params 必须是对象（模板 %s）" % tpl["id"],
                            code="bad_params")
    schema = tpl.get("params") or {}
    unknown = [k for k in params_in if k not in schema]
    if unknown:
        raise TemplateError(
            "模板 %s 不认识参数 %s；可用：%s"
            % (tpl["id"], "、".join(unknown), "、".join(sorted(schema))),
            code="unknown_params", patch={"unknown": unknown})

    values = {}
    missing = []
    for name, meta in schema.items():
        if name in params_in:
            values[name] = _fmt_param(params_in, name)
        elif "default" in meta:
            values[name] = _fmt_param(meta, "default")
        else:
            missing.append(name)
    if missing:
        raise TemplateError(
            "模板 %s 缺参数 %s（题面数值必须显式给出；模板不猜值）"
            % (tpl["id"], "、".join(missing)),
            code="missing_params", patch={"missing": missing})

    netlist = []
    for base in copy.deepcopy(tpl["netlist"]):
        val = base.pop("value_from", None)
        if val:
            base["value"] = values[val]
        netlist.append(base)
    out = dict(spec)
    out["netlist"] = netlist
    if tpl.get("port_names"):
        out.setdefault("port_names", dict(tpl["port_names"]))
    if tpl.get("open_ports") is not None:
        out.setdefault("open_ports", tpl["open_ports"])
    out["_template_info"] = {"id": tpl["id"], "params": dict(values)}
    return out


def info(spec):
    """返回展开时记录的模板信息（未命中模板 → None）。"""
    return spec.get("_template_info")


def build_drawing(template_id, params):
    """模板坐标通道：→ 与 grid.embed 同构的 drawing；未注册坐标表 → None。

    坐标只在模板模块内部（`TEMPLATE["build_drawing"]`），不写进 `spec`；
    `spec` 永远只有 template + params（IR 纯净度）。
    """
    tpl = get(template_id)
    builder = tpl.get("build_drawing")
    if builder is None:
        return None
    spec = expand({"template": tpl["id"], "params": dict(params or {}),
                   "out": "unused.png"})
    return builder(spec)


# 注册内置模板（放最后避免循环 import）
from . import ce_divider_bias, inverting_amp        # noqa: E402,F401

register(ce_divider_bias.TEMPLATE)
register(inverting_amp.TEMPLATE)
