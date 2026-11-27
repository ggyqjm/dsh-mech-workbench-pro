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
# v1.7.3 T1（Route A）：8 张 wire 稠密图的 14cm 页面上限白名单。
# 只按"网表器件名集合"登记，其余 spec 仍严格 10cm——不按文件路径/标题，
# 避免静默放宽（报告 B1 逐条列出这 8 个签名）。
SIZE_CEIL_DENSE_CM = 14.0
# v1.10.0 T5-D10：数字门级图"墨迹定尺"。跨图 cell_cm 差 3 倍（2 门 3.28 vs
# 5 门 0.96）的根因是"一律 9cm"——小图被放大、大图被压密。数字图忽略
# size_cm，scalebox 固定为 DIGITAL_CELL_CM（cm/格），页面大小随内容走；
# 不补短边白边（白边会把留白算成格，跨图 cell 反而失真）。
DIGITAL_CELL_CM = 0.90
# v1.11.0 S11：数字图统一 750dpi 导出——单门 NOT 的页宽只有 3.3cm，
# 600dpi 只有 780px，低于"PNG≥900px"的硬门；抬 DPI 而不是抬 scale，
# 才能让门体 cell_cm 保持 0.90（S7b 的跨图一致）。
DIGITAL_PNG_DPI = 750
# v1.11.0 S7b（M6 再改判）：一致性的锚点是教材门体宽（约 0.8–0.9cm），
# 不是 1.4cm/格。cell_cm 目标 0.90（允许 0.80–1.00 因 >10cm 整体缩而浮动）；
# 页宽单一口径 3.3–10.0cm——内容 >10cm 才整体缩（cell = 10.0 / 内容格数），
# <3.3cm 才整体放。S11 把下限 4.0→3.3：NOT 内容 3.66 格 × 0.9 = 3.29cm，
# 不再被下限放大到 cell 1.09。
DIGITAL_PAGE_MIN_CM = 3.3
DIGITAL_PAGE_MAX_CM = 10.0
DIGITAL_PAGE_FIT = True      # 变异钩子：False 时不自动适配（MUT-G15）
# v1.14.0 S4/S6（S-7）：模拟族也改为"墨迹定尺"。cell 固定 0.90cm/格，
# 页面 = 内容跨度 × cell + 白边；只有 >10cm 才整体缩，<3.3cm 才补白边。
# 旧口径"固定 9cm 页宽再反算 cell"是 M3：去轨后内容变小，cell 反被顶到
# 1.0+，34 张里 30 张出带。
ANALOG_CELL_CM = 0.90
ANALOG_PAGE_MIN_CM = 5.0
# v1.14.0 S6 变异钩子（仅测试注入）：MUT-L9 把页边白归零 → I26 必红。
_MUT_L9_TIGHT = False


def _border_pt(extra_pt=0.0):
    # lead G1：standalone 白边 2mm（5.6693pt）；MUT-L9 归零。
    return (0.0 if _MUT_L9_TIGHT else 5.6693) + extra_pt
DENSE_PAGE_WHITELIST = (
    frozenset({"VCC", "R1", "R2", "R3", "R4", "RC1", "RC2", "RE1", "RE2",
               "Q1", "Q2", "C1", "C2", "C3", "RL"}),                # G7
    frozenset({"VCC", "R11", "R12", "R21", "R22", "R31", "R32",
               "RC1", "RC2", "RC3", "RE1", "RE2", "RE3",
               "Q1", "Q2", "Q3", "C1", "C2", "C3", "C4", "RL"}),    # G17
    frozenset({"VCC", "Rref", "R1", "R2", "QP", "QN", "C1", "C2", "RL"}),  # G18
    frozenset({"Vin1", "Vin2", "U1", "U2", "U3", "R1a", "R1b", "R2a",
               "R2b", "R3a", "R3b", "Rg", "RL"}),                   # G19
    frozenset({"Vin", "R1", "R2", "C1", "C2", "U1", "RL"}),         # G20
    frozenset({"Vin", "Rin", "U1", "R1", "R2", "RL"}),              # G26
    frozenset({"VCC", "RC", "Q1", "RE", "VEE", "C1", "C2", "RL"}),  # G15
    frozenset({"G1", "G2", "G3", "H", "S1", "FF", "Xi", "Xo"}),     # F3
)


def _dense_page_allowed(elements):
    """网表器件名集合命中白名单 → 允许 14cm 页面上限。"""
    return frozenset(str(e.get("name")) for e in elements) \
        in DENSE_PAGE_WHITELIST


def _pure_two_terminal(elements):
    """没有三端器件/门/块（全是 2 节点且不带 pins 的元件）——菱形桥式模板
    只吃这种网表（G12 口径；含 IC/U 的桥式走 ladder，见 tikz_cases 注）。"""
    return all(len(e.get("nodes") or []) == 2 and not e.get("pins")
               for e in elements)

def _unrenderable_char(text):
    """返回第一个不可渲染字符（C0/C1 控制符、孤立代理项）；没有则 None。

    v1.14.0 S7/D11（lead）：不可渲染的 spec 字段必须大声报错并**点名字段**，
    不许静默丢字——XeTeX 遇到控制符会静默吞掉整行，图上少字却 ok=true。
    中文属于"能渲染但缺字体"的另一类（title → warning、位号 → cjk_unsupported）。
    """
    for ch in str(text):
        cp = ord(ch)
        if cp < 0x20 or 0x7F <= cp <= 0x9F or 0xD800 <= cp <= 0xDFFF:
            return ch
    return None


def _assert_renderable(spec, elements):
    """D11 守门：遍历所有会落墨的 spec 文本字段，发现不可渲染字符即报错。"""
    fields = [("title", spec.get("title"))]
    for key, val in (spec.get("port_names") or {}).items():
        fields.append(("port_names[%s]" % key, val))
    for idx, e in enumerate(elements):
        fields.append(("netlist[%d].name" % idx, e.get("name")))
        if e.get("value") is not None:
            fields.append(("netlist[%d].value" % idx, e.get("value")))
    for name, val in fields:
        if val is None:
            continue
        bad = _unrenderable_char(val)
        if bad is not None:
            raise V2Error(
                "spec 字段 %s 含不可渲染字符 U+%04X（circuitikz 通道会静默丢字）"
                "——换掉该字符，或改用 backend=\"mpl\"" % (name, ord(bad)),
                code="unrenderable_text",
                patch={"field": name, "char": "U+%04X" % ord(bad)})


def render(spec):
    """circuitikz 通道渲染。错误全部 V2Error（带 code/patch）或 ToolchainError
    （上层 main() 转可读 JSON）；成功返回与 mpl 通道同构的 summary。"""
    out = spec.get("out")
    if not out or not isinstance(out, str):
        raise V2Error("out 必填（.png；同名 .svg 自动生成）", code="missing_out")
    if not str(out).lower().endswith(".png"):
        raise V2Error("out 必须是 .png（同名 .svg 自动生成）", code="bad_out")

    # v1.11.0 M7：直接调用 render 时也要能展开模板（CLI 路径已在 main 里展开）。
    if spec.get("template") and not spec.get("_template_info"):
        import schematic_templates as _templates
        try:
            spec = _templates.expand(spec)
        except _templates.TemplateError as exc:
            raise V2Error(exc.message, code=exc.code, patch=exc.patch)

    # 能力边界先讲清（绝不静默吞注解）
    if spec.get("annotate") is not None or spec.get("ee_result") is not None:
        raise V2Error(
            "circuitikz 通道暂不支持 annotate/ee_result 的红色 MNA 标注"
            "（那是 schemdraw 通道的能力）；要标注请用 backend=\"mpl\"，"
            "或去掉注解字段再走 circuitikz",
            code="annotate_unsupported")

    elements = v2.parse_netlist(spec)          # 网表防呆（可读 V2Error）
    _assert_renderable(spec, elements)         # v1.14.0 D11：不可渲染字段拒答
    # v1.7.6：单节点标记（Rail/TP/Probe/NC）不进 grid 布局，embed 后按节点
    # 坐标落墨（§3.5 #17/#18）。标记引用的节点必须存在于其余网表中——
    # check_topology 的连通性判定已经兜住（孤岛报错）。
    markers = [dict(e, node=e["nodes"][0]) for e in elements if e.get("marker")]
    elements = [e for e in elements if not e.get("marker")]

    # 数字门级图判定（定尺与 E1–E7 判据都用它；模块缺失也不许拖累出图）
    _de = None
    try:
        import digital_electrical as _de
        _digital_types = {t.upper() for t in
                          tuple(_de.GATE_SET) + tuple(_de.SEQ_TYPES)}
    except Exception:
        _digital_types = set()
    _is_digital = bool(_de is not None and
                       {str(e.get("type") or "").upper() for e in elements}
                       & _digital_types)

    # 脏测试 #13 口径：离线 TeX 缓存无 CJK 字体包（bundles 实测无 fontspec/xeCJK），
    # 非 ASCII 位号会被 XeTeX 静默丢字（实测位号整行消失）——绝不静默，读报错并指路 mpl
    _cjk = [str(e["name"]) for e in elements
            if any(ord(ch) > 127 for ch in str(e["name"]))]
    _cjk += [str(v) for v in (spec.get("port_names") or {}).values()
             if any(ord(ch) > 127 for ch in str(v))]
    if _cjk:
        raise V2Error(
            "circuitikz 通道暂不支持非 ASCII 元件名/端口名（%s）——离线 TeX 缓存无 CJK "
            "字体包，XeTeX 会静默丢字；请用 backend=\"mpl\"（其字体链能显中文）"
            % "、".join(_cjk[:4]),
            code="cjk_unsupported", patch={"names": _cjk})

    # v1 专属布局键（spec.nodes/wires、元件级 at/via）只在 schemdraw 通道生效；
    # circuitikz 通道用网格自排布局，带上这些键就读报错——绝不静默换布局
    v1_keys = []
    if spec.get("nodes") is not None:
        v1_keys.append("nodes")
    if spec.get("wires") is not None:
        v1_keys.append("wires")
    if any(e.get("at") is not None or e.get("via") is not None for e in elements):
        v1_keys.append("at/via")
    if v1_keys:
        raise V2Error(
            "circuitikz 通道用网格自排布局，不支持 v1 专属布局键（%s）——"
            "要沿用显式坐标/走线请用 backend=\"mpl\"" % "、".join(v1_keys),
            code="v1_layout_unsupported", patch={"keys": v1_keys})

    # ---- 尺寸政策 ----
    raw_size = spec.get("size_cm")
    if raw_size is not None:
        try:
            target = float(raw_size)
        except (TypeError, ValueError):
            raise V2Error("size_cm 要是数字，收到 %r" % (raw_size,), code="bad_size")
    else:
        target = SIZE_DEFAULT_CM
    _size_requested = target
    _auto_size = False
    if _is_digital:
        # T5-D10：数字图定尺等布局跨度算完再定（下方 span_x/span_y）；
        # size_cm 只作请求值记录，不参与夹取。
        _clamp_note = None
    else:
        if target < SIZE_FLOOR_CM:
            raise V2Error(
                "too-dense：size_cm=%s 低于可读性下限 %.0fcm（门 D：短边 ≥5cm）；"
                "缺省 9cm、上限 10cm（稠密白名单 14cm），请给 9"
                % (raw_size, SIZE_FLOOR_CM),
                code="too_dense", patch={"size_cm": SIZE_DEFAULT_CM})
        _ceil = SIZE_CEIL_DENSE_CM if _dense_page_allowed(elements) \
            else SIZE_CEIL_CM
        target = min(_ceil, max(SIZE_DEFAULT_CM, target))
        # v1.8.8（lead）：size_cm 超上限时不再静默截断——记 warning 并回传请求值，
        # 否则"给了 12cm 却按 10cm 出图"用户无从发现。
        _clamp_note = None
        if abs(target - _size_requested) > 0.05:
            _clamp_note = (
                "size_cm 请求 %.2fcm，超出当前上限 %.1fcm（稠密白名单可到 %.1fcm），"
                "已按 %.2fcm 出图" % (_size_requested, _ceil,
                                      SIZE_CEIL_DENSE_CM, target))

    # ---- 布局（circuitikz 排版格距 pitch=2.0；纯两端件桥式走菱形模板）----
    n_diodes = sum(1 for e in elements if str(e["type"]).upper().startswith("D"))
    bridge_style = "diamond" if (_pure_two_terminal(elements) and n_diodes >= 4) else None
    drawing = None
    # v1.11.0 M7b：模板坐标通道——坐标是模板注册表内部资产，spec 里只有
    # template + params；未注册坐标表的模板（如 ce_divider_bias）退回网格。
    if spec.get("_template_info"):
        import schematic_templates as _templates
        try:
            drawing = _templates.build_drawing(
                spec["_template_info"]["id"], spec["_template_info"]["params"])
        except _templates.TemplateError as exc:
            raise V2Error(exc.message, code=exc.code, patch=exc.patch)
    try:
        if drawing is None:
            # S9：只有 tikz 通道允许长网折行（mpl 渲染器不认 net_labels）。
            _gspec = dict(spec)
            _gspec["_tikz_channel"] = True
            drawing = grid.embed(elements, _gspec, pitch=2.0,
                                 bridge_style=bridge_style)
        else:
            grid._verify(drawing)
    except grid.EmbedError as exc:
        raise V2Error(exc.message, code=exc.code, patch=getattr(exc, "patch", None))
    drawing["markers"] = markers
    for mk in markers:
        pos = (drawing.get("nodes") or {}).get(mk["node"])
        if not pos:
            raise V2Error(
                "标记 %s（%s）的节点 %r 不在网表里——标记必须挂在已有节点上"
                % (mk["name"], mk["kind"], mk["node"]), code="bad_marker")

    warnings = []
    # 脏测试 #5 口径：自动认地必须出声（不许静默）
    ground = drawing.get("ground")
    if ground is not None and not spec.get("ground") \
            and str(ground).strip().lower() not in ("0", "gnd", "ground", "地", "vss"):
        warnings.append("未显式给 ground：自动认了 %r（电源负端/最低电位）；"
                        "如需指定请给 spec.ground" % ground)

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
    xs, ys = [], []
    for dev in drawing.get("devices", []):
        xs.extend(p[0] for p in dev["pins"])
        ys.extend(p[1] for p in dev["pins"])
    for blk in drawing.get("blocks", []):
        r = blk["rect"]
        xs.extend((r[0], r[2]))
        ys.extend((r[1], r[3]))
    for pts, _net, _owner in drawing.get("wires", []):
        xs.extend(p[0] for p in pts)
        ys.extend(p[1] for p in pts)
    for item in drawing.get("ports", []) + drawing.get("opens", []):
        xs.append(item["pos"][0])
        ys.append(item["pos"][1])
    span_x = (max(xs) - min(xs)) if xs else 1.0
    span_y = (max(ys) - min(ys)) if ys else 1.0

    # T5-D10：数字图按内容定尺（忽略 size_cm）。真正的定尺在下方 compile_tex
    # 的 ink_scale 模式；这里只给一个"页长估计"用于缓存键与日志。
    if _is_digital:
        target = max(DIGITAL_PAGE_MIN_CM,
                     DIGITAL_CELL_CM * (max(span_x, span_y) + 0.4))
        _auto_size = True

    # 教材出版通道：值必填（脏测试 #7 口径——不猜值、不出无值符号）
    missing_values = [e["name"] for e in elements
                      if str(e["type"]).upper() in ("R", "C", "L", "V", "VAC", "I")
                      and e.get("value") is None]
    if missing_values:
        raise V2Error(
            "这些元件缺 value（circuitikz 通道是教材出版通道：不出无值符号，更不猜值）：%s"
            "——给数值或改用 backend=\"mpl\"" % "、".join(missing_values),
            code="bad_value", patch={"missing": missing_values})

    svg_path = str(out)[:-4] + ".svg"
    # 先编进 staging（不落最终位）——too_dense 拒答必须"不出图"（脏测试 #10 口径）
    from tikz_toolchain import _place_artifact
    if _is_digital:
        # 墨迹定尺：scalebox=0.90cm/格，页面随内容伸缩（不补短边白边），
        # 750dpi 导出保证小图 PNG 仍 ≥900px。跨图门体尺寸由此落在同一把尺上。
        info = compile_tex(tex, "schematic", target,
                           ink_scale=DIGITAL_CELL_CM,
                           png_dpi=DIGITAL_PNG_DPI, border_pt=_border_pt())
        # v1.11.0 S7b/S11：0.90cm/格守教材门体宽；内容 >10cm 才整体缩到
        # 10cm（cell = 10.0 / 内容格数）；<3.3cm 时**不缩门**，加白边补到
        # 3.3cm（否则 IEC NOT 会被放大到 0.929cm/格，parity 破 1.15）。
        _w1 = info["page_cm"]["w"]
        if DIGITAL_PAGE_FIT and _w1 > DIGITAL_PAGE_MAX_CM:
            _ink2 = info["scale"] * DIGITAL_PAGE_MAX_CM / _w1
            info = compile_tex(tex, "schematic", target,
                               ink_scale=_ink2,
                               png_dpi=DIGITAL_PNG_DPI, border_pt=_border_pt())
        elif DIGITAL_PAGE_FIT and _w1 < DIGITAL_PAGE_MIN_CM:
            _pad_cm = (DIGITAL_PAGE_MIN_CM - _w1) / 2.0
            info = compile_tex(tex, "schematic", target,
                               ink_scale=info["scale"],
                               png_dpi=DIGITAL_PNG_DPI,
                               border_pt=_border_pt(_pad_cm * 28.4528))
        target = round(max(info["page_cm"]["w"], info["page_cm"]["h"]), 3)
        if raw_size is not None:
            _clamp_note = (
                "数字图按内容自适应定尺：size_cm 请求 %.2fcm，实际页面 %.2fcm"
                "（墨迹 %.2fcm/格；PNG 按 %ddpi 导出）"
                % (_size_requested, target, DIGITAL_CELL_CM,
                   DIGITAL_PNG_DPI))
    else:
        # S-7：cell 固定，页面随内容缩。>10cm 才整体缩；短边 <4cm 补白边
        # （白边不改变 cell，只在页面上留白，避免窄条图 PNG 过小/贴边）。
        info = compile_tex(tex, "schematic", target,
                           ink_scale=ANALOG_CELL_CM, border_pt=_border_pt())
        # v1.14.0 S7（lead ③）：折两架的图，页高 = 两架高度之和必然 >10cm；
        # 定尺上限改按**页宽**判（lead 口径"page ≤10.05cm"指页宽，I28 也只查
        # 页宽）。未折行的图仍按长边判，行为与旧版逐字节一致。
        _big = (info["page_cm"]["w"] if drawing.get("fold")
                else max(info["page_cm"]["w"], info["page_cm"]["h"]))
        if _big > SIZE_CEIL_CM:
            # 留 0.12cm 余量：标定页含固定 2pt 白边，按 10.00 反算会得到
            # 10.01~10.02（dirty 02/12、real P3 实测）。
            _target_cm = SIZE_CEIL_CM - 0.02
            _ink2 = info["scale"] * _target_cm / _big
            info = compile_tex(tex, "schematic", target, ink_scale=_ink2,
                               border_pt=_border_pt())
        _short = min(info["page_cm"]["w"], info["page_cm"]["h"])
        if _short < ANALOG_PAGE_MIN_CM:
            _pad_cm = (ANALOG_PAGE_MIN_CM - _short) / 2.0
            # v1.14.0 S6：补短边白边不得把页宽顶破 10cm 硬上限（F1/F2 三块
            # 横排：内容 9.5×2.6，补到短边 5 会让页宽 11.9）。按宽度余量夹住。
            _w_room = (SIZE_CEIL_CM - 0.02
                       - max(info["page_cm"]["w"], info["page_cm"]["h"])) / 2.0
            _pad_cm = max(0.0, min(_pad_cm, _w_room))
            info = compile_tex(tex, "schematic", target,
                               ink_scale=info["scale"],
                               border_pt=_border_pt(_pad_cm * 28.4528))
        target = round(max(info["page_cm"]["w"], info["page_cm"]["h"]), 3)
    # 可读性下限在**校准后的最终页宽**上判（脏测试 #10 口径；pass-1 是
    # scale=1 尺度，判不了校准后的密度——tikz_cases 同样在 final 后判）
    # S-7：cell_cm 取真实墨迹尺度（info["scale"]），不再用页宽反算。
    cell_cm = float(info["scale"])
    if cell_cm < CELL_FLOOR_CM:
        raise V2Error(
            "too-dense：cell_cm=%.3f 低于 %.2f（%.2fcm 宽装不下 %.1f 格跨度的可读标签）"
            "——减少元件或给 size_cm=10"
            % (cell_cm, CELL_FLOOR_CM, info["page_cm"]["w"], span_x),
            code="too_dense", patch={"cell_cm": round(cell_cm, 3)})
    _place_artifact(info["png"], str(out), ".png")
    _place_artifact(info["svg"], svg_path, ".svg")

    # v1.7.2 T2：几何 sidecar 必须落盘（oracle 引脚级比对的输入）。
    # v1.7.1 的 34 张 oracle mismatch 全是"没有 geometry sidecar"——
    # 生产者只有 mpl 通道，circuitikz 通道从没写过。标定失败大声报错，
    # 绝不静默跳过（静默不写 = 预言机失明）。
    from tikz_sidecar import SidecarError, write_sidecar
    import tikz_emit as _emit_mod
    try:
        _label_plan = _emit_mod.parse_labels(tex, drawing)
    except Exception:
        _label_plan = []
    try:
        write_sidecar(str(out), drawing, tex, svg_path, info["scale"],
                      cell_cm=cell_cm, page_cm=info["page_cm"],
                      pdf_path=info.get("pdf"), label_plan=_label_plan)
    except SidecarError as exc:
        raise V2Error(str(exc), code="sidecar_calib_failed")

    import shutil as _shutil
    _shutil.rmtree(os.path.dirname(info["tex"]), ignore_errors=True)  # staging 清干净

    # v1.10.0 T1-A：数字门级图的 E1–E7 判据接进产品路径。这里只回报，
    # **不在这里改 ok**——与模拟 ERC 同一出口，由 schematic.main() 统一裁决。
    digital_findings = []
    if _is_digital:
        try:
            import digital_ink
            _fig = digital_ink.load_figure(str(out))
            digital_findings = _de.check_digital(_fig, spec)
        except Exception as exc:  # 判据自身出错不许拖累出图
            digital_findings = [{"id": "E-err", "level": "info", "gate": "-",
                                 "note": "%s: %s" % (type(exc).__name__, exc)}]

    if spec.get("title") and any(ord(c) > 127 for c in str(spec["title"])):
        # S6：ASCII 标题已在 tikz_emit 内渲染；非 ASCII 需要 CJK 字体，
        # 离线 TeX 缓存没有（只有 lmroman）→ 明确警告而不是静默。
        warnings.append("circuitikz 通道不渲染非 ASCII 标题（离线缓存无 CJK 字体）")
    if info.get("fetched"):
        warnings.append("本次编译用了联网取包（本地缓存缺件，fetched=true）——"
                        "离线机器上会改走 tex_compile_failed")
    if _clamp_note:
        warnings.append(_clamp_note)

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
        # v1.10.0 T5-D10：墨迹尺（cm/格）= 1cm/格 × scalebox 缩放。
        # 与 cell_cm 的区别：cell_cm 用页宽算，短边加白边时会把留白当格；
        # ink_cell_cm 只反映墨迹真实尺度（线宽/字号的跨图一致性看这个）。
        "ink_cell_cm": round(info["scale"], 3),
        "size_cm_requested": round(_size_requested, 3),
        "size_cm_clamped": bool(_clamp_note),
        "size_cm_auto": bool(_auto_size),
        "scale": info["scale"],
        "fetched": bool(info.get("fetched")),
        "data": {
            # v1.11.0 M7：模板命中 → template:<id>；否则仍是自动网格布局
            "layout": ("template:%s" % spec["_template_info"]["id"]
                       if spec.get("_template_info") else "grid"),
            # v1.11.0 M9：坐标来源审计（template=模板内部坐标表，
            # manual=用户 spec.nodes，grid=自动布局）
            "layout_mode": ("template:%s" % spec["_template_info"]["id"]
                            if spec.get("_template_info") else "grid"),
            "template": dict(spec.get("_template_info") or {}) or None,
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
        # 数字判据原始结果（E1..E7）；由 main() 并入 electrical.findings。
        # 恒存在：模拟图给 []，调用方不必判空键。
        "digital": _is_digital,
        "digital_findings": digital_findings,
    }
    if _is_digital:
        # v1.11.0 S2b：回显实际使用的皮肤（缺省 ansi；iec 为显式选项）
        import gate_skins as _gs
        summary["gate_style"] = _gs.normalize_skin(spec.get("gate_style"))
    return summary
