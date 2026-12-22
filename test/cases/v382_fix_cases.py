#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""v3.8.2 检验缺陷修复回归（6 条）。

1. figure 多面板：hide_xticklabels / sharex / zlabel / axis_off / preset 是
   真实支持的键，不再误报“未识别的键”；
2. exam_score：DRC-010（自由顶点不在 0.5 网格）只记录、不扣分，DRC-013 仍
   扣 4 分，ERC-015 警告仍扣 3 分，drc_warning 与 drc_warnings_reported 分开；
3. schc 未知元件类型：可读中文报错（带类型、位号与支持列表），不再是
   KeyError "symbol kind 'XYZ' not found in registry"；
4. 反相比例运放带 RL：RL 竖放到输出侧，0 交叉、可读性 ≥95；
5. SVG 后端中文 spec.title 真正写进 SVG（allow_cjk_text）；默认 TikZ 配置
   仍只保留 ASCII 标题；
6. mech_analyze 均布载荷缺 q0：报错直接给出 q0/q1 写法提示。
"""
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
for p in (os.path.join(ROOT, ".pylibs"), os.path.join(ROOT, "scripts")):
    if p not in sys.path:
        sys.path.insert(0, p)

OUT_DIR = os.path.join(ROOT, "test", "out", "v382-fix")
CHECKS = 0
FAILURES = []


def check(name, ok, note=""):
    global CHECKS
    CHECKS += 1
    if not ok:
        FAILURES.append(name)
    print("%-4s %-64s %s" % ("PASS" if ok else "FAIL", name, str(note)[:120]))


def C(etype, name, nodes, value=None, **kw):
    item = {"type": etype, "name": name, "nodes": list(nodes)}
    if value is not None:
        item["value"] = value
    item.update(kw)
    return item


# ---------------------------------------------------------------------------
# 1) figure 多面板键白名单
# ---------------------------------------------------------------------------
def case_figure_panel_keys():
    try:
        os.makedirs(OUT_DIR, exist_ok=True)
        import figure
    except Exception as exc:  # noqa: BLE001
        check("figure 多面板键：可导入 figure", False, "%s: %s" % (type(exc).__name__, exc))
        return
    spec = {
        "out": os.path.join(OUT_DIR, "multipanel-keys.png"),
        "width": 900, "height": 600,
        "grid": {"rows": 2, "cols": 1, "sharex": True},
        "axes": [
            {"type": "cartesian", "slot": [0, 0], "title": "A", "hide_xticklabels": True,
             "sharex": True, "series": [{"kind": "line", "x": [0, 1, 2], "y": [0, 1, 0]}]},
            {"type": "cartesian", "slot": [1, 0], "title": "B",
             "series": [{"kind": "line", "x": [0, 1, 2], "y": [1, 0, 1]}]},
        ],
    }
    try:
        res = figure.render(spec)
    except Exception as exc:  # noqa: BLE001
        check("figure 多面板键：渲染成功", False, "%s: %s" % (type(exc).__name__, exc))
        return
    warns = list(res.get("warnings") or [])
    bad = [w for w in warns if "未识别的键" in w]
    check("figure 多面板：hide_xticklabels/sharex 不再误报未识别的键", not bad,
          "warnings=%d %s" % (len(warns), (bad[0][:50] if bad else "")))
    check("figure 多面板：出图 ok", bool(res.get("ok")) and os.path.exists(spec["out"]),
          "%dx%d" % (res.get("width") or 0, res.get("height") or 0))

    # axis_off / zlabel 同样是 figure.py 真正读取的面板键，不应出现在“未识别”里。
    spec2 = {
        "out": os.path.join(OUT_DIR, "panel-axis-off.png"),
        "width": 600, "height": 420,
        "axes": [{"type": "cartesian", "slot": [0, 0], "axis_off": True, "zlabel": "z",
                  "series": [{"kind": "line", "x": [0, 1], "y": [0, 1]}]}],
    }
    try:
        res2 = figure.render(spec2)
        warns2 = list(res2.get("warnings") or [])
        bad2 = [w for w in warns2 if "未识别的键" in w]
        check("figure 面板键：axis_off / zlabel 不再误报未识别的键", not bad2,
              "warnings=%d" % len(warns2))
    except Exception as exc:  # noqa: BLE001
        check("figure 面板键：axis_off / zlabel 不再误报未识别的键", False,
              "%s: %s" % (type(exc).__name__, exc))


# ---------------------------------------------------------------------------
# 2) exam_score 口径
# ---------------------------------------------------------------------------
def case_exam_score():
    from schc.verify import exam_score

    drc010 = {"status": "pass", "errors": [],
              "warnings": [{"rule": "DRC-010", "severity": "warning", "message": "x"}] * 7}
    s, b = exam_score.compute({}, drc010, {"score": 95})
    check("exam_score：DRC-010×7 不扣分（可读性 95 → 95）", s == 95, s)
    check("exam_score：drc_warning 只数扣分项、reported 数全部",
          b["drc_warning"] == 0 and b["drc_warnings_reported"] == 7
          and b["drc_warnings_not_penalized"] == 7, b["drc_warning"])
    check("exam_score：DRC-010 在 non_penalized_drc_rules 中注明",
          "DRC-010" in (b.get("non_penalized_drc_rules") or []), b.get("non_penalized_drc_rules"))

    drc013 = {"status": "pass", "errors": [],
              "warnings": [{"rule": "DRC-013", "severity": "warning", "message": "zero"}] * 2}
    s2, b2 = exam_score.compute({}, drc013, {"score": 93})
    check("exam_score：DRC-013×2 仍扣 8 分（93 → 100-8-7=85）", s2 == 85, s2)

    erc015 = {"errors": [], "warnings": [{"rule": "ERC-015", "severity": "warning"}] * 2}
    s3, b3 = exam_score.compute(erc015, {"status": "pass", "errors": [], "warnings": []},
                                {"score": 100})
    check("exam_score：ERC-015×2 仍扣 6 分（→94）", s3 == 94, s3)

    s4, _ = exam_score.compute({"errors": [], "warnings": []},
                               {"status": "pass", "errors": [], "warnings": []},
                               {"score": 100})
    check("exam_score：全清零图纸仍为 100", s4 == 100, s4)


# ---------------------------------------------------------------------------
# 3) 未知元件类型 → 可读中文错误
# ---------------------------------------------------------------------------
def case_unknown_kind():
    from schc import api

    try:
        api.validate({"netlist": [{"type": "XYZ", "name": "X1",
                                   "nodes": ["a", "b"], "value": 1}]})
        check("未知元件类型：抛 ValueError", False, "没有抛错")
    except ValueError as exc:
        msg = str(exc)
        check("未知元件类型：中文可读（带类型、位号、支持列表）",
              "未知元件类型 'XYZ'" in msg and "main/X1" in msg and "支持：" in msg
              and "R" in msg and "Q" in msg and "U" in msg and "symbol kind" not in msg,
              msg[:70])
    except Exception as exc:  # noqa: BLE001
        check("未知元件类型：抛 ValueError", False, "%s: %s" % (type(exc).__name__, exc))

    legal = {"netlist": [C("R", "R1", ["a", "0"], 1000)]}
    try:
        design = api.validate(legal)
        check("未知元件类型：合法网表仍通过校验",
              len(design.sheet().components) == 1, design.sheet().components[0].kind)
    except Exception as exc:  # noqa: BLE001
        check("未知元件类型：合法网表仍通过校验", False, "%s: %s" % (type(exc).__name__, exc))


# ---------------------------------------------------------------------------
# 4) 反相比例运放带 RL 的布局
# ---------------------------------------------------------------------------
def case_opamp_load():
    from schc import api

    spec = {
        "out": os.path.join(OUT_DIR, "opamp-inv-load.png"),
        "title": "反相比例运算电路",
        "engine": "schc", "render_backend": "svg", "open_ports": True,
        "port_names": {"IN": "Vin", "OUT": "Vout"},
        "netlist": [
            C("R", "R1", ["IN", "N1"], "10k"),
            C("R", "Rf", ["N1", "OUT"], "100k"),
            C("U", "U1", ["N1", "0", "OUT"]),
            C("R", "RL", ["OUT", "0"], "10k"),
        ],
    }
    try:
        res = api.render(dict(spec), engine="schc")
    except Exception as exc:  # noqa: BLE001
        check("运放带 RL：原生出图成功", False, "%s: %s" % (type(exc).__name__, exc))
        return
    rep = res.get("report") or {}
    read = rep.get("readability") or {}
    drc = rep.get("drc") or {}
    erc = rep.get("erc") or {}
    check("运放带 RL：出图 ok 且 DRC/ERC 0 error",
          bool(res.get("ok")) and not drc.get("errors") and not erc.get("errors"),
          "drc=%d erc=%d" % (len(drc.get("errors") or []), len(erc.get("errors") or [])))
    check("运放带 RL：0 交叉且可读性 ≥95", read.get("crossings") == 0
          and float(read.get("score") or 0) >= 95,
          "score=%s crossings=%s" % (read.get("score"), read.get("crossings")))
    check("运放带 RL：卷面分 ≥95（不再被 DRC-010 拉到 45）",
          int(rep.get("exam_score") or 0) >= 95, rep.get("exam_score"))
    # RL 位于运放右侧（输出侧）而不是顶部反馈区：比较 RL 与 Rf 的中心 x。
    from schc.frontend import elaborate
    from schc.place import solve as solve_placement
    from schc.symbols import LIBRARY_DIR, load_library
    design = elaborate({k: v for k, v in spec.items() if k != "out"})
    placement = solve_placement(design, load_library(LIBRARY_DIR),
                                {"margin": 0.3, "port_labels_outside": False})
    poses = None
    for page in placement.get("pages") or []:
        poses = page.get("poses")
    if isinstance(poses, dict):
        spread = poses.get("RL") or poses.get("ref:RL") or {}
        rf = poses.get("Rf") or poses.get("ref:Rf") or {}
        check("运放带 RL：RL 在输出侧（x 在 Rf 右侧）",
              bool(spread) and bool(rf) and float(spread.get("x", 0)) > float(rf.get("x", 0)),
              "RL.x=%s Rf.x=%s" % (spread.get("x"), rf.get("x")))
    else:
        check("运放带 RL：RL 在输出侧（x 在 Rf 右侧）", False, "place 结果无 poses")


# ---------------------------------------------------------------------------
# 5) 中文标题：SVG 通道保留、默认（TikZ）通道仍丢弃
# ---------------------------------------------------------------------------
def case_cjk_title():
    from schc import api
    from schc.label import annotations as ann

    page = {"w": 8.0, "h": 6.0, "margin": 0.3, "frame": "box", "y_axis": "up",
            "title_block": {"title": "分压偏置共射电压放大电路"}}
    default_ids = [a["id"] for a in ann.build_page_annotations(page)]
    allow_ids = [a["id"] for a in ann.build_page_annotations(
        page, config={"allow_cjk_text": True})]
    check("中文标题：默认（TikZ）通道仍不输出非 ASCII 页眉",
          "annot:title" not in default_ids, default_ids)
    check("中文标题：allow_cjk_text=True 时生成 annot:title",
          "annot:title" in allow_ids, allow_ids)

    spec = {
        "out": os.path.join(OUT_DIR, "title-cn.png"),
        "title": "分压偏置共射电压放大电路",
        "engine": "schc", "render_backend": "svg",
        "netlist": [
            C("V", "V1", ["n1", "0"], 5),
            C("R", "R1", ["n1", "n2"], 1000),
            C("R", "R2", ["n2", "0"], 1000),
        ],
    }
    try:
        res = api.render(spec, engine="schc")
    except Exception as exc:  # noqa: BLE001
        check("中文标题：SVG 出图成功", False, "%s: %s" % (type(exc).__name__, exc))
        return
    svg_path = res.get("svg") or ""
    svg = open(svg_path, encoding="utf-8").read() if os.path.isfile(svg_path) else ""
    check("中文标题：SVG 文本包含 spec.title 原文", "分压偏置共射电压放大电路" in svg,
          os.path.basename(svg_path))
    check("中文标题：SVG 出图 ok 且 report 正常", bool(res.get("ok")) and bool(res.get("report")),
          res.get("width"))


# ---------------------------------------------------------------------------
# 6) mech_analyze 均布载荷缺 q0 的提示
# ---------------------------------------------------------------------------
def case_analyze_q0_hint():
    import analyze

    spec = {
        "kind": "beam", "length": 6.0,
        "supports": [{"x": 0, "type": "pin"}, {"x": 6, "type": "roller"}],
        "loads": [{"type": "distributed", "x0": 0, "x1": 6, "value": -10,
                   "dir": "transverse"}],
        "section": {"shape": "rect", "params": {"b": 0.12, "h": 0.25}, "E": 2.1e11},
    }
    try:
        analyze.build_model(spec)
        check("均布载荷缺 q0：抛出 SpecError", False, "没有抛错")
    except analyze.SpecError as exc:
        msg, detail = exc.msg, exc.detail
        check("均布载荷缺 q0：报错点名 q0 且给出 q0/q1 写法",
              "缺少字段 'q0'" in msg and "distributed" in msg
              and "q1" in detail and '"q0"' in detail and "value" in detail,
              msg)
    except Exception as exc:  # noqa: BLE001
        check("均布载荷缺 q0：抛出 SpecError", False, "%s: %s" % (type(exc).__name__, exc))

    ok_spec = dict(spec, loads=[{"type": "distributed", "x0": 0, "x1": 6,
                                 "q0": -10, "dir": "transverse"}])
    try:
        analyze.build_model(ok_spec)
        check("均布载荷只给 q0（q1 缺省 = q0）仍可建模", True)
    except Exception as exc:  # noqa: BLE001
        check("均布载荷只给 q0（q1 缺省 = q0）仍可建模", False, "%s" % exc)


def main():
    if os.path.isdir(OUT_DIR):
        shutil.rmtree(OUT_DIR, ignore_errors=True)
    os.makedirs(OUT_DIR, exist_ok=True)
    for func in (case_figure_panel_keys, case_exam_score, case_unknown_kind,
                 case_opamp_load, case_cjk_title, case_analyze_q0_hint):
        try:
            func()
        except Exception as exc:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            check("%s 未崩溃" % func.__name__, False, "%s: %s" % (type(exc).__name__, exc))
    print("== v382-fix: %d checks, %d failure(s) ==" % (CHECKS, len(FAILURES)))
    if FAILURES:
        print("FAIL:", "；".join(FAILURES))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())