#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""backend_parity_cases（B20 §4C）：两后端标签一致性门。

对同一张图（**同一 drawing 对象**——与 tikz_cases 同参 embed(pitch=2.0,
bridge_style="diamond")，杜绝"两张不一样的图互比"）断言：
  1. 两后端 (owner, kind, 可见文本) 集合完全相等（多一个少一个都红）；
  2. anchor 面相等；
  3. 标签中心距 < 0.02 格（两后端都在计划坐标渲染，任何漂移即红）；
  4. 任一后端缺标签 → 红（不是"跳过"）。
覆盖 G1/G12/G17/L2/F1（模拟/整流/多级/数字/方框五族）。

MUT-V5（--mutations 内嵌于主流程）：把 tikz 侧某标签的位置挪 1 格
（测试侧注入，不动生产代码）→ 门必须判红，防门形同虚设。

G12 几何冻结断言（§5 例外条款）：tikz 输出的菱形四顶点坐标、7 个位号、
四臂等长逐项核对本棒不得改变。
"""
import json
import math
import re
import sys
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "tools"))

import schematic_grid as grid            # noqa: E402
import schematic_labels as labels_layer  # noqa: E402
import schematic_specs as specs          # noqa: E402
import schematic_v2 as v2                # noqa: E402
from tikz_emit import emit_tikz, parse_labels  # noqa: E402

IDS = ["G1", "G12", "G17", "L2", "F1"]
TOL_POS = 0.02       # 格
OUT_DIR = ROOT / "test" / "out" / "b20"

CHECKS = 0
FAILURES = []


def check(name, ok, note=""):
    global CHECKS
    CHECKS += 1
    if not ok:
        FAILURES.append(name)
    print("%-4s %-56s %s" % ("PASS" if ok else "FAIL", name, str(note)[:100]))


def build(item_id):
    spec = dict(specs.GOLDEN[item_id])
    elements = v2.parse_netlist(spec)
    drawing = grid.embed(elements, spec, pitch=2.0, bridge_style="diamond")
    return spec, drawing


def mpl_labels(spec, drawing, tmp_png):
    spec = dict(spec)
    spec["out"] = str(tmp_png)
    spec["dpi"] = 150
    row = v2.render(spec, drawing=drawing)
    out = {}
    for lb in row.get("labels_drawn", []):
        out[(lb["owner"], lb["kind"], lb["vis"])] = lb
    return out


def tikz_labels(drawing, spec, shift=None):
    tex = emit_tikz(drawing, spec)
    out = {}
    for lb in parse_labels(tex, drawing):
        pos = lb["pos"]
        if shift and lb["owner"] == shift[0] and lb["kind"] == shift[1]:
            pos = (pos[0] + shift[2], pos[1] + shift[3])
        out[(lb["owner"], lb["kind"], labels_layer.vis_text(lb["text"]))] = {
            "pos": pos, "anchor": lb["anchor"]}
    return out


def compare(item_id, mpl, tikz, tol=TOL_POS):
    """返回 problems。集合/anchor/位置三查。"""
    problems = []
    keys_m = set(mpl)
    keys_t = set(tikz)
    for k in sorted(keys_m - keys_t):
        problems.append("%s: mpl 有 tikz 无 %s" % (item_id, k))
    for k in sorted(keys_t - keys_m):
        problems.append("%s: tikz 有 mpl 无 %s" % (item_id, k))
    for k in sorted(keys_m & keys_t):
        if mpl[k]["anchor"] != tikz[k]["anchor"]:
            problems.append("%s: %s anchor %s != %s"
                            % (item_id, k, mpl[k]["anchor"],
                               tikz[k]["anchor"]))
        d = math.hypot(mpl[k]["pos"][0] - tikz[k]["pos"][0],
                       mpl[k]["pos"][1] - tikz[k]["pos"][1])
        if d >= tol:
            problems.append("%s: %s 中心距 %.3f ≥ %.2f 格"
                            % (item_id, k, d, tol))
    return problems


G12_VERTICES = {(4.175, -0.175), (1.675, -2.675), (6.675, -2.675),
                (4.175, -5.175)}
G12_DES = {"VAC", "D1", "D2", "D3", "D4", "C", "RL"}


def check_g12_geometry(tex):
    """§5：G12 的几何（四顶点/7 位号/四臂等长）不许动。"""
    problems = []
    pts = set()
    for m in re.finditer(r"\(([-\d.]+), ([-\d.]+)\)", tex):
        pts.add((float(m.group(1)), float(m.group(2))))
    for v in G12_VERTICES:
        if v not in pts:
            problems.append("G12 顶点 %s 不在发射坐标里" % (v,))
    des_seen = set(re.findall(r"% B20L owner=(\S+) kind=des", tex))
    if not G12_DES <= des_seen:
        problems.append("G12 位号缺 %s" % sorted(G12_DES - des_seen))
    if G12_VERTICES <= pts:
        cx = sum(v[0] for v in G12_VERTICES) / 4.0
        cy = sum(v[1] for v in G12_VERTICES) / 4.0
        arms = sorted(round(math.hypot(v[0] - cx, v[1] - cy), 6)
                      for v in G12_VERTICES)
        if arms[0] != arms[-1]:
            problems.append("G12 四臂不等长 %s" % arms[:2])
    return problems


def run(verbose=True):
    problems = []
    tmp_dir = OUT_DIR / "parity-render"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    for item_id in IDS:
        spec, drawing = build(item_id)
        mpl = mpl_labels(spec, drawing, tmp_dir / (item_id + ".png"))
        tikz = tikz_labels(drawing, spec)
        ps = compare(item_id, mpl, tikz)
        if item_id == "G12":
            ps += check_g12_geometry(emit_tikz(drawing, spec))
        problems.extend(ps)
        if verbose:
            check("%s parity（%d 标签）" % (item_id, len(mpl)), not ps,
                  "; ".join(ps[:2]))
    return problems


def run_mutations(verbose=True):
    """MUT-V5：tikz 侧某标签挪 1 格 → 门必红。"""
    spec, drawing = build("G1")
    mpl = mpl_labels(spec, drawing,
                     OUT_DIR / "parity-render" / "G1.png")
    tikz = tikz_labels(drawing, spec, shift=("R1", "des", 1.0, 0.0))
    problems = compare("G1+MUT-V5", mpl, tikz)
    ok = bool(problems)
    if verbose:
        check("MUT-V5 注入（tikz R1.des 挪 1 格）→ 门红", ok,
              problems[0][:80] if problems else "门未红——形同虚设！")
    return ok


def main(argv):
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    problems = run()
    mut_ok = run_mutations()
    report = {"problems": problems, "mut_v5_red": mut_ok, "ids": IDS}
    (OUT_DIR / "parity_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print("\n%d 项检查，%d 项失败；MUT-V5 %s"
          % (CHECKS, len(FAILURES), "红（预期）" if mut_ok else "未红（异常）"))
    if FAILURES or not mut_ok:
        print("失败项：")
        for name in FAILURES:
            print("  - %s" % name)
        return 1
    print("== BACKEND PARITY: 5/5 绿 + MUT-V5 红 ==")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
