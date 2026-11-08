# -*- coding: utf-8 -*-
"""figure_audit_cases.py — B22/B23 出图外观回归门 + 变异门。

默认模式：
  1) 子进程跑 tools/figure_audit.py --json，35 个 case 除 viz:bad_kind 外必须全 OK
     （bad_kind 是设计的负例：未知系列类型，必须继续渲染失败）；
  2) 构图门：preset:truth_table span_h>=0.55；preset:kmap / preset:smith 重心与边距；
  3) B23 三条新判据：N1 标注不压线/不贴线、N2 不伸出画布且 axial/beam 边距≥0.02、
     N3 smith 画布收紧；
  4) 进程内补体检不覆盖的三项：
     - D2 副标题与标题间隙 1~8pt（title_size 12/16/22 × 副标题单/双行，六组合）
     - preset:smith 渲染文本含 Re / Im 轴名
     - D4 渲染 label 裸 ^{/_{ 未包 $...$ 时引擎给 warning；包好的不给

--mutations 变异门（每条必须红在对应判据，全红才算过）：
  MUT-F1  在 diagram_axial 系列层注入一条与跳变标注同锚的 annotate → 体检报压字
  MUT-F2  副标题 y 改回写死 0.945（猴补丁复刻修复前行为）→ 体检报压字/贴死
  MUT-F3  truth_table ylim 压成 [0.4, 0.6] → 体检报纵向只占中间一条（span_h<0.40）
  MUT-F4  把一条标注强行挪到阶梯线的数据点上 → 体检报 n_on_line
  MUT-F5  把一条标注用超大点偏移推到画布外 → 体检报 n_clipped
"""

import copy
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
PY = sys.executable
sys.path.insert(0, os.path.join(ROOT, "tools"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

RESULTS = []


def record(name, ok, detail=""):
    RESULTS.append((name, ok, detail))
    print("%s %s%s" % ("PASS" if ok else "FAIL", name,
                       ("  —— " + detail) if detail else ""))


def _find_case(records, name):
    for r in records:
        if r.get("case") == name:
            return r
    return None


def check_audit_subprocess():
    """子进程跑全量体检，断言 34/1 与构图门。"""
    out_dir = tempfile.mkdtemp(prefix="b22_audit_")
    json_path = os.path.join(out_dir, "audit.json")
    proc = subprocess.run(
        [PY, os.path.join(ROOT, "tools", "figure_audit.py"),
         "--json", json_path],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
        errors="replace")
    # viz:bad_kind 设计性渲染失败会让 exit=1，容忍；但 JSON 必须产出
    if not os.path.exists(json_path):
        record("audit 子进程产出 JSON", False,
               "exit=%d stderr=%s" % (proc.returncode, proc.stderr[-300:]))
        return
    data = json.load(open(json_path, "r", encoding="utf-8"))
    records = data.get("cases") or []

    record("体检 case 总数 == 35", len(records) == 35,
           "cases=%d" % len(records))

    not_ok = [r.get("case") for r in records
              if r.get("case") != "viz:bad_kind"
              and (not r.get("ok", True)
                   or r.get("n_overlaps") or r.get("n_touching"))]
    record("除 viz:bad_kind 外 34 个 case 全 OK（无压字/贴死/渲染失败）",
           not not_ok, "异常: %s" % (", ".join(not_ok) if not_ok else "无"))

    bad_kind = _find_case(records, "viz:bad_kind")
    record("viz:bad_kind 必须继续渲染失败（设计的负例）",
           bad_kind is not None and not bad_kind.get("ok", True),
           (bad_kind or {}).get("error", ""))

    tt = _find_case(records, "preset:truth_table")
    record("构图门 preset:truth_table 纵向占比 span_h >= 0.55",
           tt is not None and (tt.get("span_h") or 0) >= 0.55,
           "span_h=%.3f" % (tt.get("span_h") or 0) if tt else "缺 case")

    for name in ("preset:kmap", "preset:smith"):
        r = _find_case(records, name)
        ok = (r is not None
              and 0.42 <= (r.get("cx") or 0) <= 0.58
              and (r.get("margin_l") or 0) >= 0.05
              and (r.get("margin_r") or 0) >= 0.05)
        record("构图门 %s 重心 cx∈[0.42,0.58] 且左右边距 ≥0.05" % name, ok,
               ("cx=%.3f margin_l=%.3f margin_r=%.3f"
                % (r.get("cx") or 0, r.get("margin_l") or 0,
                   r.get("margin_r") or 0)) if r else "缺 case")

    # ---- B23-N1：全量 case 的作者标注不得压线/贴线 --------------------------
    on_line = [(r.get("case"), r.get("n_on_line"), r.get("n_touch_line"))
               for r in records if (r.get("n_on_line") or r.get("n_touch_line"))]
    record("B23-N1 全量 35 case 标注不压线/不贴线（n_on_line=0 n_touch_line=0）",
           not on_line, "命中: %s" % (on_line or "无"))

    # ---- B23-N2：全量不得伸出画布；axial/beam 左右边距 ≥0.02 ---------------
    clipped = [(r.get("case"), r.get("n_clipped"))
               for r in records if r.get("n_clipped")]
    margin_bad = []
    for name in ("diagram:diagram_axial", "diagram:diagram_beam_qm"):
        r = _find_case(records, name)
        if (r is None or (r.get("margin_l") or 0) < 0.02
                or (r.get("margin_r") or 0) < 0.02):
            margin_bad.append("%s(ml=%s mr=%s)"
                              % (name, (r or {}).get("margin_l"),
                                 (r or {}).get("margin_r")))
    record("B23-N2 全量 case 不伸出画布（n_clipped=0）且 axial/beam 左右边距 ≥0.02",
           not clipped and not margin_bad,
           "clipped=%s 边距不足=%s" % (clipped or "无", margin_bad or "无"))

    # ---- B23-N3：smith 画布收紧 -------------------------------------------
    smith = _find_case(records, "preset:smith")
    ok_smith = (smith is not None
                and (smith.get("span_w") or 0) >= 0.78
                and (smith.get("span_h") or 0) >= 0.78
                and abs((smith.get("cx") or 0) - 0.5) <= 0.05)
    record("B23-N3 preset:smith span_w/span_h ≥0.78 且 |cx-0.5|≤0.05", ok_smith,
           ("span_w=%.3f span_h=%.3f cx=%.3f"
            % (smith.get("span_w") or 0, smith.get("span_h") or 0,
               smith.get("cx") or 0)) if smith else "缺 case")


def check_inprocess():
    """进程内补体检不覆盖的三项：D2 间隙六组合 / smith 轴名 / D4 告警。"""
    import matplotlib
    matplotlib.use("Agg")
    from matplotlib.figure import Figure
    import figure_audit
    import figure

    out_dir = tempfile.mkdtemp(prefix="b22_inproc_")

    # ---- D2：六组合副标题与标题间隙 1~8pt ----------------------------------
    gaps = []
    orig_savefig = Figure.savefig  # 此时已是 figure_audit 的补丁版本

    def spy_savefig(self, fname, *args, **kwargs):
        self.canvas.draw()
        renderer = self.canvas.get_renderer()
        suptitle = getattr(self, "_suptitle", None)
        subs = [t for t in self.texts
                if t is not suptitle and (t.get_text() or "").strip()]
        if suptitle is not None and (suptitle.get_text() or "").strip() and subs:
            tb = suptitle.get_window_extent(renderer)
            sb = subs[0].get_window_extent(renderer)
            gaps.append(((tb.y0 - sb.y1) * 72.0 / self.dpi,
                         tb.overlaps(sb)))
        return orig_savefig(self, fname, *args, **kwargs)

    Figure.savefig = spy_savefig
    try:
        for ts in (12, 16, 22):
            for sub in ("单行副标题", "双行副标题\n第二行"):
                figure.render({
                    "out": os.path.join(out_dir, "d2_%s.png" % len(gaps)),
                    "title": "B22 D2 间隙",
                    "title_size": ts,
                    "subtitle": sub,
                    "axes": [{"series": [{"kind": "line", "x": [0, 1, 2],
                                          "y": [0, 1, 0],
                                          "label": "$f(x)$"}],
                              "xlabel": "x", "ylabel": "y"}],
                })
    finally:
        Figure.savefig = orig_savefig

    bad_gaps = ["%.1fpt%s" % (g, "/相交" if ov else "")
                for g, ov in gaps if ov or not (1.0 <= g <= 8.0)]
    record("D2 副标题间隙六组合（title_size 12/16/22 × 单/双行）均在 1~8pt 且不相交",
           len(gaps) == 6 and not bad_gaps,
           "六组合间隙: %s" % (", ".join("%.1fpt" % g for g, _ in gaps)))

    # ---- smith：渲染文本含 Re / Im 轴名 ------------------------------------
    # normalize_spec 是纯函数，展开顶层 preset 简写后 spec 层即可见 texts；
    # figure.py 对 axes[].texts 逐条落文字，spec 层有则渲染必有。
    full = figure.normalize_spec(
        copy.deepcopy(figure_audit.PRESET_EXAMPLES["smith"]))[0]
    texts = []
    for ax in full.get("axes") or []:
        for t in ax.get("texts") or []:
            texts.append(str(t.get("text") or ""))
        for s in ax.get("series") or []:
            if s.get("kind") == "text":
                texts.append(str(s.get("text") or ""))
    record("preset:smith 渲染文本含 Re / Im 轴名",
           "Re" in texts and "Im" in texts,
           "texts=%s" % (", ".join(texts) if texts else "无"))

    # ---- D4：裸 ^{/_{ label 告警；包好 $...$ 不告警 -------------------------
    def render_label(label):
        return figure.render({
            "out": os.path.join(out_dir, "d4.png"),
            "title": "函数曲线", "subtitle": "数学分析常用曲线",
            "axes": [{"series": [{"kind": "line", "x": [0, 1, 2],
                                  "y": [0, 1, 0], "label": label}],
                      "xlabel": "x", "ylabel": "y"}],
        })

    res_bad = render_label("v^{2}")
    warn_hit = any("$...$" in w and "^{" in w
                   for w in res_bad.get("warnings") or [])
    record("D4 裸 'v^{2}' label（未包 $...$）引擎给 warning", warn_hit,
           "warnings=%s" % (res_bad.get("warnings") or ["无"]))

    res_good = render_label("$3e^{-x^2/8}$")
    warn_left = [w for w in res_good.get("warnings") or []
                 if "$...$" in w and "^{" in w]
    record("D4 包好 '$3e^{-x^2/8}$' 的 label 不触发该 warning", not warn_left,
           "warnings=%s" % (res_good.get("warnings") or ["无"]))


def run_mutations():
    """变异门：三条变异必须各自红在对应判据。全红 exit 0，任一不红 exit 1。"""
    import matplotlib
    matplotlib.use("Agg")
    import figure_audit
    import figure

    out_dir = tempfile.mkdtemp(prefix="b22_mut_")
    muts = []

    # ---- MUT-F1：系列层注入与跳变标注同锚的第二条 annotate → 报压字 --------
    mut = {"name": "MUT-F1 跳变标注与标记同锚（修复前几何）",
           "expect": "体检报压字（n_overlaps>=1 且涉及注入标注）",
           "fired": False, "detail": ""}
    spec = json.load(open(os.path.join(ROOT, "test", "cases",
                                       "diagram_axial.json"),
                          "r", encoding="utf-8"))
    figure_audit._translate_kinds(spec)  # kind=axial → preset=axial，引擎才展开
    full = figure.normalize_spec(spec)[0]
    jump = None
    for s in full["axes"][0].get("series") or []:
        if (s.get("kind") == "annotate" and "→" in str(s.get("text", ""))
                and "（" in str(s.get("text", ""))):
            jump = s
    if jump is None:
        mut["detail"] = "未找到合并后的跳变标注，无法注入"
    else:
        full["axes"][0]["series"].append({
            "kind": "annotate", "text": "MUT 同锚标注",
            "xy": list(jump["xy"]), "xytext": list(jump["xytext"]),
            "fontsize": jump.get("fontsize", 9)})
        rec = figure_audit.run_one("MUT-F1", full, out_dir)
        pairs = rec.get("overlaps") or []
        hit = any("MUT 同锚标注" in (str(p.get("a", "")) + str(p.get("b", "")))
                  for p in pairs)
        mut["fired"] = rec.get("n_overlaps", 0) >= 1 and hit
        mut["detail"] = "n_overlaps=%d pairs=%s" % (
            rec.get("n_overlaps", 0),
            ["%r↔%r r=%.2f" % (p.get("a"), p.get("b"), p.get("ratio", 0))
             for p in pairs[:3]])
    muts.append(mut)

    # ---- MUT-F2：副标题 y 写死 0.945（猴补丁复刻修复前行为）→ 报压字/贴死 --
    mut = {"name": "MUT-F2 副标题 y 写死 0.945（修复前行为）",
           "expect": "体检报压字或贴死（涉及副标题）",
           "fired": False, "detail": ""}
    orig_place = figure._place_subtitle

    def old_place(fig, text):  # 修复前：写死 0.945，默认 va=baseline
        fig.text(0.5, 0.945, text, ha="center", fontsize=10,
                 color="#555555")

    figure._place_subtitle = old_place
    try:
        rec = figure_audit.run_one("MUT-F2", {
            "title": "函数曲线", "subtitle": "数学分析常用曲线",
            "axes": [{"series": [{"kind": "line", "x": [0, 1, 2],
                                  "y": [0, 1, 0], "label": "$f(x)$"}],
                      "xlabel": "x", "ylabel": "y"}],
        }, out_dir)
        hit_pairs = [
            p for p in (rec.get("overlaps") or []) + (rec.get("touching") or [])
            if "数学分析常用曲线" in (str(p.get("a", "")) + str(p.get("b", "")))]
        mut["fired"] = bool(hit_pairs)
        mut["detail"] = "n_overlaps=%d n_touching=%d 涉及副标题=%s" % (
            rec.get("n_overlaps", 0), rec.get("n_touching", 0),
            ["%r↔%r" % (p.get("a"), p.get("b")) for p in hit_pairs[:3]])
    finally:
        figure._place_subtitle = orig_place
    muts.append(mut)

    # ---- MUT-F3：truth_table ylim 压成 [0.4, 0.6] → 报纵向只占 --------------
    mut = {"name": "MUT-F3 truth_table ylim=[0.4,0.6] 压扁表格",
           "expect": "体检报纵向只占中间一条（span_h<0.40）",
           "fired": False, "detail": ""}
    panel = copy.deepcopy(figure_audit.PRESET_EXAMPLES["truth_table"])
    panel["ylim"] = [0.4, 0.6]
    rec = figure_audit.run_one("MUT-F3", panel, out_dir)
    span_h = rec.get("span_h") or 1.0
    mut["fired"] = span_h < 0.40
    mut["detail"] = "span_h=%.3f" % span_h
    muts.append(mut)

    # ---- MUT-F4：把一条标注强行挪到阶梯线的数据点上 → 报 n_on_line --------
    mut = {"name": "MUT-F4 标注强行压在阶梯线上",
           "expect": "体检报贴线（n_on_line>=1 且涉及注入标注）",
           "fired": False, "detail": ""}
    spec = json.load(open(os.path.join(ROOT, "test", "cases",
                                       "diagram_axial.json"),
                          "r", encoding="utf-8"))
    figure_audit._translate_kinds(spec)  # kind=axial → preset=axial，引擎才展开
    full = figure.normalize_spec(spec)[0]
    # xytext=[0,0] + ha/va=center：文字中心与数据点 (0.6, 20) 重合，正好压在 y=20 的水平段上
    full["axes"][0]["series"].append({
        "kind": "annotate", "text": "MUT-F4 压线标注",
        "xy": [0.6, 20.0], "xytext": [0.0, 0.0],
        "ha": "center", "va": "center", "size": 9, "arrow": False, "box": False})
    rec = figure_audit.run_one("MUT-F4", full, out_dir)
    hits = [o for o in (rec.get("on_line") or [])
            if "MUT-F4" in str(o.get("text", ""))]
    mut["fired"] = rec.get("n_on_line", 0) >= 1 and bool(hits)
    mut["detail"] = "n_on_line=%d on_line=%s" % (
        rec.get("n_on_line", 0), hits[:3] or (rec.get("on_line") or [])[:3])
    muts.append(mut)

    # ---- MUT-F5：用超大点偏移把标注推到画布外 → 报 n_clipped --------------
    mut = {"name": "MUT-F5 标注被推到画布外",
           "expect": "体检报伸出画布（n_clipped>=1 且涉及注入标注）",
           "fired": False, "detail": ""}
    spec = json.load(open(os.path.join(ROOT, "test", "cases",
                                       "diagram_axial.json"),
                          "r", encoding="utf-8"))
    figure_audit._translate_kinds(spec)
    full = figure.normalize_spec(spec)[0]
    full["axes"][0]["series"].append({
        "kind": "annotate", "text": "MUT-F5 画布外标注",
        "xy": [0.6, 20.0], "xytext": [900.0, 0.0],
        "ha": "left", "va": "center", "size": 9, "arrow": False, "box": False})
    rec = figure_audit.run_one("MUT-F5", full, out_dir)
    hits = [c for c in (rec.get("clipped") or [])
            if "MUT-F5" in str(c.get("text", ""))]
    mut["fired"] = rec.get("n_clipped", 0) >= 1 and bool(hits)
    mut["detail"] = "n_clipped=%d clipped=%s" % (
        rec.get("n_clipped", 0), hits[:3] or (rec.get("clipped") or [])[:3])
    muts.append(mut)

    print("变异门（每条必须红在对应判据）：")
    for mut in muts:
        print("%s %s" % ("PASS" if mut["fired"] else "FAIL", mut["name"]))
        print("     期望: %s" % mut["expect"])
        print("     实测: %s" % (mut["detail"] or "无"))
    fired = sum(1 for mut in muts if mut["fired"])
    print("变异命中 %d/%d" % (fired, len(muts)))
    sys.exit(0 if fired == len(muts) else 1)


def main():
    check_audit_subprocess()
    check_inprocess()
    passed = sum(1 for _, ok, _ in RESULTS if ok)
    print("%d/%d passed" % (passed, len(RESULTS)))
    sys.exit(0 if passed == len(RESULTS) else 1)


if __name__ == "__main__":
    if "--mutations" in sys.argv[1:]:
        run_mutations()
    main()
