#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""v1.5 A 批专项自测：A1 kmap 分组校验 / A3 figure checks / A4 constellation 视觉。

不进 run_all（与 b4_cases.py 同口径）：python test/cases/v15_a_cases.py
退出码 0=全过，1=有失败。图件落 test/out/v15/（供主管目视复核）。
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(PLUGIN, "scripts"))

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

import figure  # noqa: E402
import presets  # noqa: E402

OUT_DIR = os.path.join(PLUGIN, "test", "out", "v15")
os.makedirs(OUT_DIR, exist_ok=True)

_results = []


def check(name, cond, note=""):
    _results.append((name, bool(cond), note))
    print("    %s  %s%s" % ("PASS" if cond else "FAIL", name,
                            ("  — " + str(note) if note and not cond else "")))


def render_kmap(minterms, dontcares, groups, name):
    spec = {"preset": "kmap", "vars": ["A", "B", "C", "D"],
            "minterms": minterms, "dontcares": dontcares,
            "out": os.path.join(OUT_DIR, "%s.png" % name)}
    if groups is not None:
        spec["groups"] = groups
    return figure.render(spec)


def find_check(summary, needle):
    for c in summary.get("checks") or []:
        if needle in c.get("name", ""):
            return c
    return None


def red_reason(summary):
    for c in summary.get("checks") or []:
        if not c.get("pass"):
            return "%s | %s" % (c.get("name", ""), c.get("note", ""))
    return ""


# --------------------------------------------------------------------------
# A1：非法分组必须 ok=false + 红项指明原因（图上红框，PNG 落盘）
# --------------------------------------------------------------------------
print("[A1] kmap 非法分组（9 例）与合法组（4 例）")

# 主管开工单原例：第 2 组含 cell 12（值为 0）
r = render_kmap([0, 1, 2, 3, 4, 8], [], [[0, 1, 3, 2], [0, 4, 8, 12]], "a1_case1_zero_cell")
check("A1-1 含 0 的格 → ok=false", r.get("ok") is False, "ok=%r" % r.get("ok"))
c = find_check(r, "第 2 组")
check("A1-1 红项点明 cell 12 值为 0", c is not None and not c["pass"] and "0" in c["note"],
      red_reason(r))
check("A1-1 error 带路径与红项明细", "自检未通过" in (r.get("error") or "") and r.get("out"),
      r.get("error", ""))
check("A1-1 PNG 已落盘（图上有非法标记）", os.path.exists(r.get("out") or ""))

r = render_kmap([0, 1, 3], [], [[0, 1, 3]], "a1_case2_three_cells")
check("A1-2 3 格组 → ok=false（非 2^m）", r.get("ok") is False and "2^m" in red_reason(r),
      red_reason(r))

r = render_kmap([0, 5], [], [[0, 5]], "a1_case3_diagonal_2x2")
check("A1-3 2×2 块的对角两格 → ok=false（格数与形状不符）",
      r.get("ok") is False and "格数与矩形形状不符" in red_reason(r), red_reason(r))

r = render_kmap([0, 6], [], [[0, 6]], "a1_case4_not_gray_adjacent")
check("A1-4 非相邻两格（0,6）→ ok=false（占 2×2 网格两角，不成块）",
      r.get("ok") is False and ("格数与矩形形状不符" in red_reason(r)
                                or "不构成矩形块" in red_reason(r)), red_reason(r))

r = render_kmap([0, 15], [], [[0, 15]], "a1_case5_two_corners")
check("A1-5 [0,15] 两角格 → ok=false（2 格占 2×2 网格）",
      r.get("ok") is False and "格数与矩形形状不符" in red_reason(r), red_reason(r))

r = render_kmap([0, 1, 3, 7], [], [[0, 1, 3, 7]], "a1_case6_l_shape")
check("A1-6 L 形四格 → ok=false", r.get("ok") is False and "矩形形状不符" in red_reason(r),
      red_reason(r))

r = render_kmap([0, 1], [], [[0, 0, 1, 1]], "a1_case7_duplicates")
check("A1-7 组内重复格 → ok=false", r.get("ok") is False and "重复格" in red_reason(r),
      red_reason(r))

r = render_kmap([0, 1, 2, 3, 4], [], [[0, 1, 2, 3, 4]], "a1_case8_five_cells")
check("A1-8 5 格组 → ok=false（非 2^m）", r.get("ok") is False and "2^m" in red_reason(r),
      red_reason(r))

r = render_kmap([0], [1, 3], [[0, 1, 3, 2]], "a1_case9_x_group_with_zero")
check("A1-9 全 1/X 组里混进 0 格 → ok=false（含非 1 格）",
      r.get("ok") is False and "含非 1 格" in red_reason(r), red_reason(r))

# 合法组：跨边界环绕必须通过（4 变量图四角 = [0,2,8,10]：rv/cv∈{0,2}，Gray 环上 2×2）
r = render_kmap([0, 2, 8, 10], [], [[0, 2, 8, 10]], "a1_ok1_wraparound_corners")
check("A1-10 四角环绕组 [0,2,8,10] → 合法（Gray 环上 2×2）",
      r.get("ok") is True, red_reason(r))

r = render_kmap([0, 8], [], [[0, 8]], "a1_ok2_wraparound_pair")
check("A1-11 跨边界环绕对 [0,8]（行 0↔3）→ 合法", r.get("ok") is True, red_reason(r))

r = render_kmap([], [0, 1, 3, 2], [[0, 1, 3, 2]], "a1_ok3_all_dontcare")
check("A1-12 全 X 组 → 合法（don't-care 组）", r.get("ok") is True, red_reason(r))

r = render_kmap([0, 1], [3, 2], [[0, 1, 3, 2]], "a1_ok4_one_with_x")
check("A1-13 1+X 混组 → 合法（X 当 1 用）", r.get("ok") is True, red_reason(r))

# --------------------------------------------------------------------------
# A3：六类 preset 的真 checks
# --------------------------------------------------------------------------
print("[A3] preset checks（bode/mohr/moment/timing/kmap/constellation）")

r = figure.render({"preset": "bode", "num": [100], "den": [1, 2, 100],
                   "out": os.path.join(OUT_DIR, "a3_bode.png")})
c = find_check(r, "bode")
check("A3-1 bode 互检进 checks 且通过", c is not None and c["pass"] is True,
      json.dumps(r.get("checks"), ensure_ascii=False)[:160])

r = figure.render({"preset": "mohr", "sigma_x": 100, "sigma_y": 40, "tau_xy": 30,
                   "out": os.path.join(OUT_DIR, "a3_mohr.png")})
names = [c.get("name", "") for c in r.get("checks") or []]
check("A3-2 mohr 三条 checks（复解/不变量/τmax）全过",
      len(names) == 3 and all(c["pass"] for c in r["checks"]), "; ".join(names))

r = figure.render({"preset": "moment", "points": [{"x": 0, "value": 0}, {"x": 2, "value": -8},
                                                  {"x": 4, "value": 0}, {"x": 6, "value": 4},
                                                  {"x": 8, "value": 0}],
                   "out": os.path.join(OUT_DIR, "a3_moment.png")})
c = find_check(r, "moment")
check("A3-3 moment 极值回代 check 通过（|M|max=8 @x=2）",
      c is not None and c["pass"] is True and "8" in c["note"], c and c.get("note"))

r = figure.render({"preset": "timing", "signals": [{"name": "clk", "waves": "1100"},
                                                   {"name": "d", "waves": "0101"}],
                   "regions": [{"from": 0, "to": 2, "label": "窗"}],
                   "out": os.path.join(OUT_DIR, "a3_timing.png")})
c = find_check(r, "timing 波形绘制跨度")
c2 = find_check(r, "timing regions")
check("A3-4 timing 跨度与 waves 一致 check 通过", c is not None and c["pass"] is True,
      c and c.get("note"))
check("A3-5 timing 合法 region 不越界 check 通过", c2 is not None and c2["pass"] is True,
      c2 and c2.get("note"))

r = figure.render({"preset": "timing", "signals": [{"name": "clk", "waves": "1100"},
                                                   {"name": "d", "waves": "0101"}],
                   "regions": [{"from": 3.5, "to": 5.0, "label": "越界窗"}],
                   "out": os.path.join(OUT_DIR, "a3_timing_bad_region.png")})
check("A3-6 timing region 越界 → 红 check + ok=false",
      r.get("ok") is False and find_check(r, "timing regions")["pass"] is False,
      red_reason(r))

r = figure.render({"preset": "constellation", "scheme": "qpsk",
                   "out": os.path.join(OUT_DIR, "a3_qpsk.png")})
check("A3-7 constellation qpsk：点数=2^2、等幅、d_min 三条 checks 全过",
      len(r.get("checks") or []) == 3 and all(c["pass"] for c in r["checks"]),
      json.dumps(r.get("checks"), ensure_ascii=False)[:200])

r = figure.render({"preset": "constellation", "scheme": "16qam",
                   "out": os.path.join(OUT_DIR, "a3_16qam.png")})
c = find_check(r, "16QAM 方形栅格")
check("A3-8 constellation 16qam：方形栅格 check 通过（非等幅声明）",
      c is not None and c["pass"] is True and "非等幅" in c["note"], c and c.get("note"))

# --------------------------------------------------------------------------
# A4：constellation 视觉（断言在 preset 展开层做，强于看图）
# --------------------------------------------------------------------------
print("[A4] constellation 视觉判据")

built = presets.expand({"preset": "constellation", "scheme": "qpsk"})
ax = built["axes"][0]
check("A4-1 等比例（aspect=equal）", ax.get("aspect") == "equal", ax.get("aspect"))
sc = [s for s in ax["series"] if s.get("kind") == "scatter"]
check("A4-2 点径放大（size 8 → 60）", sc and sc[0].get("size") == 60,
      sc and sc[0].get("size"))

built = presets.expand({"preset": "constellation", "scheme": "16qam", "label_bits": True})
ax = built["axes"][0]
vlines = [s for s in ax["series"] if s.get("kind") == "vline"]
hlines = [s for s in ax["series"] if s.get("kind") == "hline"]
check("A4-3 16QAM 画 3 条 I 电平判决线 + 3 条 Q 电平判决线", len(vlines) == 3 and len(hlines) == 3,
      "vline=%d hline=%d" % (len(vlines), len(hlines)))
texts = [s.get("text", "") for s in ax["series"] if s.get("kind") == "text"]
bit_labels = [t for t in texts if len(t) == 4 and set(t) <= {"0", "1"}]
check("A4-4 16QAM 每点标注 4 位比特（16 个标签）", len(bit_labels) == 16,
      "bit 标签 %d 个" % len(bit_labels))
check("A4-5 比特映射声明进 note", any("比特标注映射" in n for n in built.get("note") or []))

built = presets.expand({"preset": "constellation", "scheme": "bpsk", "label_bits": True})
texts = [s.get("text", "") for s in built["axes"][0]["series"] if s.get("kind") == "text"]
check("A4-6 BPSK 比特标注（0/1 各一点）",
      texts.count("0") == 1 and texts.count("1") == 1, str(texts))

built = presets.expand({"preset": "constellation", "scheme": "qpsk"})
check("A4-7 默认不标比特（label_bits 缺省关）",
      not any(len(s.get("text", "")) == 2 and set(s["text"]) <= {"0", "1"}
              for s in built["axes"][0]["series"] if s.get("kind") == "text"))

# 验收图：主管目视（同时复制到 D:\DSHwork\zcode-v150\figs\）
for scheme in ("bpsk", "qpsk", "16qam"):
    r = figure.render({"preset": "constellation", "scheme": scheme, "label_bits": True,
                       "out": os.path.join(OUT_DIR, "a4_%s.png" % scheme)})
    check("A4-8 %s 验收图渲染成功（ok=true）" % scheme, r.get("ok") is True,
          r.get("error", ""))

# ==========================================================================
bad = [item for item in _results if not item[1]]
print("=" * 78)
print("v1.5 A 批专项自测：共 %d 项检查，失败 %d 项（图件 %s）" % (len(_results), len(bad), OUT_DIR))
sys.exit(1 if bad else 0)
