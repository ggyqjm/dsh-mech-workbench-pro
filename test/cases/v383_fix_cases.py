#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""v3.8.3 返工回归（低分批复查：符号库 / 贴边引脚开路 / 打分口径）。

1. 符号库：PNP、PMOS、PMOS 耗尽型、P-JFET 的漏/源（集/射）斜引线按引脚所在
   半区接线，不再交叉成 X；Q_photo 入射光不再压集电极；IGBT 发射极箭头落在
   发射极引线上；Q_darlington 改为单管壳内两级 NPN；VGA 标注避开增益箭头。
2. 布线：最右侧引脚距图框仅 0.2 格时仍有自适应逃逸候选，不再整网丢弃。
   G24（语料）修复前 4 个 DRC-011 开路、卷面分 26；现在 DRC 0 错误。
3. 打分：可读性交叉权重 3 分/处（原 1 分）；卷面分对 ERC/DRC 错误一票否决
   （0 分，原始加权分保留在 raw_score）。
"""
import math
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
for p in (os.path.join(ROOT, ".pylibs"), os.path.join(ROOT, "scripts")):
    if p not in sys.path:
        sys.path.insert(0, p)

OUT_DIR = os.path.join(ROOT, "test", "out", "v383-fix")
CHECKS = 0
FAILURES = []


def check(name, ok, note=""):
    global CHECKS
    CHECKS += 1
    if not ok:
        FAILURES.append(name)
    print("%-4s %-64s %s" % ("PASS" if ok else "FAIL", name, str(note)[:120]))


def _eq(a, b, tol=1e-6):
    return abs(float(a[0]) - float(b[0])) <= tol and abs(float(a[1]) - float(b[1])) <= tol


def _proper_cross(a, b, c, d):
    """两条线段严格相交（不含端点相接/共线）。"""
    def orient(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
    o1, o2 = orient(a, b, c), orient(a, b, d)
    o3, o4 = orient(c, d, a), orient(c, d, b)
    eps = 1e-9
    return (abs(o1) > eps and abs(o2) > eps and abs(o3) > eps and abs(o4) > eps
            and o1 * o2 < 0 and o3 * o4 < 0)


def _lead_to(spec, pin_xy):
    """返回终点落在 pin 上的折线（引脚引线）。"""
    out = []
    for prim in spec.body:
        if prim.get("op") not in ("polyline", "line"):
            continue
        pts = prim.get("pts") or []
        if len(pts) >= 2 and (_eq(pts[-1], pin_xy) or _eq(pts[0], pin_xy)):
            out.append([(float(p[0]), float(p[1])) for p in pts])
    return out


# ---------------------------------------------------------------------------
# 1) 符号库几何
# ---------------------------------------------------------------------------
def case_symbols():
    from schc.symbols import load_library
    lib = load_library(os.path.join(ROOT, "symbols"))

    for kind, upper, lower in (("Q_pnp", "E", "C"), ("M_pmos", "S", "D"),
                               ("M_pmos_d", "S", "D"),
                               ("J_pjfet", "S", "D")):
        spec = lib[kind]
        pins = {str(p["name"]): (float(p["at"][0]), float(p["at"][1]))
                for p in spec.pins}
        up, lo = pins[upper], pins[lower]
        lu, ll = _lead_to(spec, up), _lead_to(spec, lo)
        ok_side = bool(lu) and bool(ll)
        if ok_side:
            # 上引脚的引线起点在基/栅条上半区，下引脚在下半区（不再上下互换）
            ok_side = lu[0][0][1] * up[1] > 0 and ll[0][0][1] * lo[1] > 0
        check("%s：%s（上）/%s（下）引线各接自己半区" % (kind, upper, lower),
              ok_side, "u=%s l=%s" % (lu[:1], ll[:1]))
        crossed = bool(lu) and bool(ll) and _proper_cross(
            lu[0][0], lu[0][-1], ll[0][0], ll[0][-1])
        check("%s：两根斜引线不再交叉成 X" % kind, not crossed)

    # Q_photo：两束入射光不与集电极引线相交
    qp = lib["Q_photo"]
    pins = {str(p["name"]): (float(p["at"][0]), float(p["at"][1]))
            for p in qp.pins}
    coll = _lead_to(qp, pins["C"])[0]
    rays = []
    for prim in qp.body:
        if prim.get("op") != "polyline":
            continue
        pts = prim.get("pts") or []
        if len(pts) == 2 and float(pts[0][0]) > 0.4:
            rays.append(((float(pts[0][0]), float(pts[0][1])),
                         (float(pts[1][0]), float(pts[1][1]))))
    check("Q_photo：保留两束入射光且不穿过集电极引线",
          len(rays) == 2 and not any(_proper_cross(r[0], r[1], coll[0], coll[-1])
                                     for r in rays),
          "rays=%d" % len(rays))

    # IGBT：箭头实心三角落在发射极引线（x=0，y∈(-1,-0.34)）上
    ig = lib["IGBT"]
    arrow = [p for p in ig.body if p.get("op") == "polygon"]
    ok_igbt = bool(arrow) and arrow[0].get("fill") and all(
        abs(float(x)) < 0.12 and -1.0 < float(y) < -0.34
        for x, y in arrow[0]["pts"])
    check("IGBT：发射极箭头贴在发射极引线上", ok_igbt,
          arrow[0]["pts"] if arrow else "none")

    # Q_darlington：单管壳（圆）+ 两级发射极箭头
    dar = lib["Q_darlington"]
    has_circle = any(p.get("op") == "circle" for p in dar.body)
    n_arrow = len([p for p in dar.body if p.get("op") == "polygon" and p.get("fill")])
    check("Q_darlington：管壳 + 两级箭头", has_circle and n_arrow == 2,
          "circle=%s arrows=%d" % (has_circle, n_arrow))

    # VGA：标注移到左上，避开增益箭头
    vga = lib["VGA"]
    txt = [p for p in vga.body if p.get("op") == "text" and p.get("text") == "VGA"]
    check("VGA：标注在左上方、让开对角箭头",
          bool(txt) and float(txt[0]["at"][0]) <= -0.35 and float(txt[0]["at"][1]) >= 0.2,
          txt[0]["at"] if txt else "none")


# ---------------------------------------------------------------------------
# 2) 贴边引脚的逃逸候选（G24 语料）
# ---------------------------------------------------------------------------
def case_edge_pin_escape():
    from schc import api
    from schc.verify import corpus
    os.makedirs(OUT_DIR, exist_ok=True)
    entry = None
    for e in corpus.load_corpus(ROOT):
        if getattr(e, "id", "") == "G24" and getattr(e, "is_schematic", False):
            entry = e
            break
    if entry is None:
        check("G24 语料可载入", False, "corpus 中找不到 G24")
        return
    spec = dict(entry.spec)
    for k in ("id", "generator"):
        spec.pop(k, None)
    spec["engine"] = "schc"
    spec["render_backend"] = "svg"
    spec["out"] = os.path.join(OUT_DIR, "G24.png")
    res = api.render(spec, engine="schc")
    rep = res.get("report") or {}
    drc_block = rep.get("drc") or {}
    drc_errors = list(drc_block.get("errors") or [])
    opens = [e for e in drc_errors if e.get("rule") == "DRC-011"]
    check("G24：出图 ok 且 DRC 0 错误（原 4 个 DRC-011 开路）",
          bool(res.get("ok")) and not drc_errors,
          "errors=%s" % [e.get("rule") for e in drc_errors][:6])
    check("G24：不再报 DRC-011 开路", not opens, "opens=%d" % len(opens))
    read = rep.get("readability") or {}
    check("G24：卷面分 = 可读性分（无错误时不再叠加任何否决）",
          rep.get("exam_score") == read.get("score")
          and float(read.get("score") or 0) < 80,
          "exam=%s read=%s crossings=%s" % (rep.get("exam_score"), read.get("score"),
                                            read.get("crossings")))
    cb = rep.get("cost_breakdown") or {}
    check("G24：cost_breakdown 标记 hard_fail=False 且保留 raw_score",
          cb.get("hard_fail") is False and cb.get("raw_score") == rep.get("exam_score"),
          "hard=%s raw=%s" % (cb.get("hard_fail"), cb.get("raw_score")))


# ---------------------------------------------------------------------------
# 3) 打分口径
# ---------------------------------------------------------------------------
def case_exam_score_gate():
    from schc.verify import exam_score
    drc_block = {
        "status": "fail",
        "errors": [{"rule": "DRC-011", "message": "open"},
                   {"rule": "DRC-011", "message": "open"}],
        "warnings": [],
    }
    s, b = exam_score.compute({"errors": [], "warnings": []}, drc_block, {"score": 90})
    check("卷面分：有 DRC 错误 → 一票否决为 0", s == 0, s)
    check("卷面分：否决后仍保留 raw_score（100-15×2-10=60）与 hard_fail_rules",
          b.get("raw_score") == 60 and b.get("hard_fail") is True
          and b.get("hard_fail_rules") == ["DRC-011"],
          "raw=%s rules=%s" % (b.get("raw_score"), b.get("hard_fail_rules")))

    erc_block = {"errors": [{"rule": "ERC-001", "message": "short"}], "warnings": []}
    s2, b2 = exam_score.compute(erc_block, {"status": "pass", "errors": [], "warnings": []},
                                {"score": 100})
    check("卷面分：有 ERC 错误 → 一票否决为 0",
          s2 == 0 and b2.get("hard_fail") is True and b2.get("raw_score") == 88, s2)

    clean = {"status": "pass", "errors": [],
             "warnings": [{"rule": "DRC-013", "message": "zero"}]}
    s3, b3 = exam_score.compute({"errors": [], "warnings": []}, clean, {"score": 97})
    check("卷面分：只有警告时照常按权重扣分（100-4-3=93，不触发否决）",
          s3 == 93 and b3.get("hard_fail") is False, s3)


def case_readability_weights():
    from schc.verify import readability
    check("可读性：交叉权重 3.0（原 1.0）", float(readability.DEFAULTS["crossing_weight"]) == 3.0,
          readability.DEFAULTS["crossing_weight"])
    design = {"sheets": [{"components": [], "nets": []}]}
    wires = [{"net": "a", "points": [[0.0, 2.0], [4.0, 2.0]], "page": ""},
             {"net": "b", "points": [[2.0, 0.0], [2.0, 4.0]], "page": ""}]
    r = readability.analyze(design, routed={"wires": wires}, labeled={"labels": []})
    pen = r["details"]["penalty_breakdown"]
    check("可读性：1 处交叉扣 3 分（97 分不再虚高到 99）",
          r["crossings"] == 1 and pen["crossings"] == 3.0 and r["score"] == 97,
          "score=%s crossings=%s pen=%s" % (r["score"], r["crossings"], pen["crossings"]))
    # 标签压在导线上：扣 10 分（原 8 分）
    lab = {"labels": [{"text": "10k", "x": 2.5, "y": 2.0, "size_pt": 10.0,
                       "owner": "R1"}]}
    r2 = readability.analyze(design, routed={"wires": wires[:1]}, labeled=lab)
    check("可读性：标签压线 1 处扣 10 分",
          r2["label_on_wire"] == 1 and r2["details"]["penalty_breakdown"]["label_on_wire"] == 10.0,
          r2["details"]["penalty_breakdown"])


def main():
    if os.path.isdir(OUT_DIR):
        shutil.rmtree(OUT_DIR, ignore_errors=True)
    os.makedirs(OUT_DIR, exist_ok=True)
    for func in (case_symbols, case_edge_pin_escape, case_exam_score_gate,
                 case_readability_weights):
        try:
            func()
        except Exception as exc:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            check("%s 未崩溃" % func.__name__, False, "%s: %s" % (type(exc).__name__, exc))
    print("== v383-fix: %d checks, %d failure(s) ==" % (CHECKS, len(FAILURES)))
    if FAILURES:
        print("FAILED: " + "; ".join(FAILURES))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())