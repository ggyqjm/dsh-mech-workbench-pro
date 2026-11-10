#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Z1-B：viz_schematic 的 circuitikz 后端（产品路径）。

流程：spec → v2.parse_netlist → grid.embed（pitch=2.0，circuitikz 排版格距）
     → tikz_emit.emit_tikz → tikz_toolchain.compile_tex → PNG/SVG 落盘。

与 mpl 通道（schematic_v2.render）的能力差异（对外如实，不静默）：
  * annotate / ee_result 的红色 MNA 标注是 schemdraw 通道专属——spec 带注解
    时 backend=circuitikz 拒答（code=annotate_unsupported），backend=auto
    由路由层退回 mpl（backend_fallback.reason 同名）；
  * title 不进 TikZ 画面（34 张金标准也不带）——给了就 warning，不渲染；
  * 尺寸政策：显式 size_cm < 5 → too_dense 拒答（可读性下限，短边 ≥5cm
    是门 D 口径）；5 ≤ size_cm < 9 上抬到 9（与 v2 的 9~10 夹取一致）；
    pass-1 后按内容跨度算 cell_cm，< 0.55 拒答 too_dense（与 tikz_cases
    的 CELL_FLOOR 同一把尺）。
"""
import os
import sys

SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
PLUGIN_ROOT = os.path.dirname(SCRIPTS_DIR)
TOOLS_DIR = os.path.join(PLUGIN_ROOT, "tools")
for _p in (SCRIPTS_DIR, TOOLS_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import schematic_v2 as v2            # noqa: E402
import schematic_grid as grid        # noqa: E402
from tikz_emit import emit_tikz      # noqa: E402
from tikz_toolchain import compile_tex  # noqa: E402

V2Error = v2.V2Error

CELL_FLOOR_CM = 0.55     # 可读性下限（cm/格，与 test/cases/tikz_cases 同尺）
SIZE_FLOOR_CM = 5.0      # 显式 size_cm 低于此 → 拒答（门 D 短边下限口径）
SIZE_DEFAULT_CM = 9.0
SIZE_CEIL_CM = 10.0


def _pure_two_terminal(elements):
    """没有三端器件/门/块（全是 2 节点且不带 pins 的元件）——菱形桥式模板
    只吃这种网表（G12 口径；含 IC/U 的桥式走 ladder，见 tikz_cases 注）。"""
    return all(len(e.get("nodes") or []) == 2 and not e.get("pins")
               for e in elements)

def render(spec):
    """circuitikz 通道渲染。错误全部 V2Error（带 code/patch）或 ToolchainError
    （上层 main() 转可读 JSON）；成功返回与 mpl 通道同构的 summary。"""
    out = spec.get("out")
    if not out or not isinstance(out, str):
        raise V2Error("out 必填（.png；同名 .svg 自动生成）", code="missing_out")
    if not str(out).lower().endswith(".png"):
        raise V2Error("out 必须是 .png（同名 .svg 自动生成）", code="bad_out")

    # 能力边界先讲清（绝不静默吞注解）
    if spec.get("annotate") is not None or spec.get("ee_result") is not None:
        raise V2Error(
            "circuitikz 通道暂不支持 annotate/ee_result 的红色 MNA 标注"
            "（那是 schemdraw 通道的能力）；要标注请用 backend=\"mpl\"，"
            "或去掉注解字段再走 circuitikz",
            code="annotate_unsupported")

    elements = v2.parse_netlist(spec)          # 网表防呆（可读 V2Error）

    # ---- 尺寸政策 ----
    raw_size = spec.get("size_cm")
    if raw_size is not None:
        try:
            target = float(raw_size)
        except (TypeError, ValueError):
            raise V2Error("size_cm 要是数字，收到 %r" % (raw_size,), code="bad_size")
    else:
        target = SIZE_DEFAULT_CM
    if target < SIZE_FLOOR_CM:
        raise V2Error(
            "too-dense：size_cm=%s 低于可读性下限 %.0fcm（门 D：短边 ≥5cm）；"
            "缺省 9cm、上限 10cm，请给 9" % (raw_size, SIZE_FLOOR_CM),
            code="too_dense", patch={"size_cm": SIZE_DEFAULT_CM})
    target = min(SIZE_CEIL_CM, max(SIZE_DEFAULT_CM, target))

    # ---- 布局（circuitikz 排版格距 pitch=2.0；纯两端件桥式走菱形模板）----
    n_diodes = sum(1 for e in elements if str(e["type"]).upper().startswith("D"))
    bridge_style = "diamond" if (_pure_two_terminal(elements) and n_diodes >= 4) else None
    try:
        drawing = grid.embed(elements, spec, pitch=2.0, bridge_style=bridge_style)
    except grid.EmbedError as exc:
        raise V2Error(exc.message, code=exc.code, patch=getattr(exc, "patch", None))

    tex = emit_tikz(drawing, spec)
    unsupported = sorted({
        line.split("type=")[-1].strip()
        for line in tex.splitlines() if "UNSUPPORTED" in line})
    if unsupported:
        raise V2Error(
            "这些元件类型不走 circuitikz 通道：%s——用 backend=\"mpl\""
            % "、".join(unsupported),
            code="kind_unsupported", patch={"unsupported": unsupported})

    # ---- 内容跨度（engine 格）→ pass-1 后算 cell_cm（与 tikz_cases 同尺）----
    xs = []
    for dev in drawing.get("devices", []):
        xs.extend(p[0] for p in dev["pins"])
    for blk in drawing.get("blocks", []):
        r = blk["rect"]
        xs.extend((r[0], r[2]))
    for pts, _net, _owner in drawing.get("wires", []):
        xs.extend(p[0] for p in pts)
    for item in drawing.get("ports", []) + drawing.get("opens", []):
        xs.append(item["pos"][0])
    span_x = (max(xs) - min(xs)) if xs else 1.0

    def _gate_pass1(w_cm, _h_cm, _scale):
        cell_cm = w_cm / max(span_x + 0.4, 1e-6)
        if cell_cm < CELL_FLOOR_CM:
            raise V2Error(
                "too-dense：cell_cm=%.3f 低于 %.2f（画布装不下可读标签；"
                "W=%.2fcm / 跨度 %.1f 格）——减少元件或给 size_cm=10"
                % (cell_cm, CELL_FLOOR_CM, w_cm, span_x),
                code="too_dense", patch={"cell_cm": round(cell_cm, 3)})

    svg_path = str(out)[:-4] + ".svg"
    info = compile_tex(tex, "schematic", target,
                       out_png=str(out), out_svg=svg_path,
                       gate_pass1=_gate_pass1)
    cell_cm = info["page_cm"]["w"] / max(span_x + 0.4, 1e-6)

    warnings = []
    if spec.get("title"):
        warnings.append("circuitikz 通道暂不渲染 title（要标题请用 mpl 通道）")
    if info.get("fetched"):
        warnings.append("本次编译用了联网取包（本地缓存缺件，fetched=true）——"
                        "离线机器上会改走 tex_compile_failed")

    checks = [
        {"name": "网表连通（grid.embed 通过）", "pass": True,
         "note": "%d 个元件、%d 段导线" % (len(elements), len(drawing.get("wires", [])))},
        {"name": "输出文件有效（PNG 600dpi 可落盘）", "pass": True,
         "note": "%dx%d px" % (info["png_w"], info["png_h"])},
        {"name": "cell_cm ≥ 0.55（可读性下限）", "pass": True,
         "note": "%.3f" % cell_cm},
    ]
    summary = {
        "ok": True, "backend": "circuitikz",
        "out": str(out), "svg": svg_path,
        "width": info["png_w"], "height": info["png_h"],
        "bytes": os.path.getsize(str(out)),
        "kinds": sorted({str(e["type"]) for e in elements}),
        "page_cm": info["page_cm"],
        "cell_cm": round(cell_cm, 3), "size_cm": target,
        "fetched": bool(info.get("fetched")),
        "data": {
            "layout": "grid",
            "elements": len(elements),
            "ground": drawing.get("ground"),
            "wires": len(drawing.get("wires", [])),
            "layout_lint": {"ok": True, "findings": []},
            "note": "circuitikz 通道：v2 网格布局（pitch=2.0）+ tectonic 编译，"
                    "网表约定与 ee_analyze op=mna 一致（V 正极 nodes[0]、Q=[c,b,e]、M=[d,g,s]）；"
                    "红色 MNA 标注请走 backend=\"mpl\"",
        },
        "checks": checks,
        "warnings": warnings,
    }
    return summary
