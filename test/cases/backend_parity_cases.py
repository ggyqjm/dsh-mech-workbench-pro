#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""backend_parity_cases（B20 §4C + B21-4 门 B）：两后端标签一致性门（受限口径）。

对同一张图（同一 drawing 对象，与 tikz_cases 同参 embed(pitch=2.0,
bridge_style="diamond")）断言：
  1. **计划承载的 `\\node` 标签**：tikz 侧 plan 标签必须全部能对上 mpl 的
     (owner, kind, visible text) —— 缺一个即红；
  2. anchor 面相等；
  3. 标签中心距 < 0.02 格；
  4. 配额：每图打印 parity_labels=N / excluded=N / assertions=A，
     N>0 才算数；N=0 记 N/A 且不计入"有效图数"分子；断言 A ≥ N。
  5. G1 最低集合：plan 里必须至少有 Q1 + 两个 Port。

B21-3 把正交件标签改成 `l=`/`a=` 交 TeX 排版后，这批标签不属于 plan；
受限口径**排除**它们，但必须逐条列进"非 parity 清单"（图/owner/kind/text/位置）。
固定句：These labels' readability is handled by sch_readable in B21-5。

MUT-V5：把 tikz 侧某个 plan 标签挪 1 格（测试侧注入）→ 门必须判红。
G12 几何冻结断言（§5 例外条款）保持不变。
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
POLICY = "These labels' readability is handled by sch_readable in B21-5"

CHECKS = 0
FAILURES = []
EFFECTIVE = 0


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
    return spec, elements, drawing


def mpl_labels(spec, drawing, tmp_png):
    spec = dict(spec)
    spec["out"] = str(tmp_png)
    spec["dpi"] = 150
    row = v2.render(spec, drawing=drawing)
    out = {}
    for lb in row.get("labels_drawn", []):
        out[(lb["owner"], lb["kind"], lb["vis"])] = lb
    return out


def plan_labels(drawing):
    """drawing 里的标签计划（mpl 会画、tikz 可能改走 l=/a= 的那批）。"""
    out = {}
    for lb in drawing.get("labels", []):
        out[(lb["owner"], lb["kind"], labels_layer.vis_text(lb["text"]))] = {
            "pos": lb["pos"], "anchor": lb.get("anchor")}
    return out


def tikz_labels(drawing, spec, shift=None):
    """tikz 侧计划承载的 `\\node` 标签（l=/a= 不在其内）。"""
    tex = emit_tikz(drawing, spec)
    out = {}
    for lb in parse_labels(tex, drawing):
        pos = lb["pos"]
        if shift and lb["owner"] == shift[0] and lb["kind"] == shift[1]:
            pos = (pos[0] + shift[2], pos[1] + shift[3])
        out[(lb["owner"], lb["kind"], labels_layer.vis_text(lb["text"]))] = {
            "pos": pos, "anchor": lb["anchor"]}
    return out


def compare_restricted(item_id, mpl, tikz, plan, tol=TOL_POS):
    """受限口径：以 tikz plan 标签为主键，查 mpl 存在性/anchor/位置。

    返回 (problems, non_parity, assertions)。
    """
    problems = []
    planned = set(tikz)
    assertions = 0
    for k in sorted(planned):
        assertions += 1                     # 存在性
        if k not in mpl:
            problems.append("%s: plan 标签 mpl 无 %s" % (item_id, k))
            continue
        assertions += 1                     # anchor
        if mpl[k]["anchor"] != tikz[k]["anchor"]:
            problems.append("%s: %s anchor %s != %s"
                            % (item_id, k, mpl[k]["anchor"],
                               tikz[k]["anchor"]))
        assertions += 1                     # 位置
        d = math.hypot(mpl[k]["pos"][0] - tikz[k]["pos"][0],
                       mpl[k]["pos"][1] - tikz[k]["pos"][1])
        if d >= tol:
            problems.append("%s: %s 中心距 %.3f ≥ %.2f 格"
                            % (item_id, k, d, tol))
    assertions += 1                         # 配额（N>0）
    non_parity = []
    for k in sorted(set(plan) - planned):
        non_parity.append({"diagram": item_id, "owner": k[0], "kind": k[1],
                           "text": k[2],
                           "pos": list(plan[k]["pos"])})
    return problems, non_parity, assertions


G12_VERTICES = {(4.175, -0.175), (1.675, -2.675), (6.675, -2.675),
                (4.175, -5.175)}
G12_DES = {"VAC", "D1", "D2", "D3", "D4", "C", "RL"}


def check_g12_geometry(tex, carried=None):
    """§5：G12 的几何（四顶点/7 位号/四臂等长）不许动。

    B21-3 后 VAC/C/RL 的位号走 `l=` 交 TeX 排版，不再有 `% B20L kind=des`
    注释——因此"位号齐"的判据取 (计划 \\node 位号 ∪ to[] l= 承载位号)。
    """
    problems = []
    pts = set()
    for m in re.finditer(r"\(([-\d.]+), ([-\d.]+)\)", tex):
        pts.add((float(m.group(1)), float(m.group(2))))
    for v in G12_VERTICES:
        if v not in pts:
            problems.append("G12 顶点 %s 不在发射坐标里" % (v,))
    des_seen = set(re.findall(r"% B20L owner=(\S+) kind=des", tex))
    des_seen |= {c["owner"] for c in (carried or [])}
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


def to_carried_labels(drawing, tex, item_id, spec=None):
    """l=/a= 交给 TeX 排版的标签（B21-3 正交件）——受限口径下不计入 parity，
    但必须逐条列进"非 parity 清单"（图/owner/kind/text）。

    owner 反查不能按 to[] 端点坐标：tex 是 y 向下渲染坐标，drawing 器件引脚
    是引擎坐标（y 向上），不同坐标系按坐标反查恒 miss（owner 全落成 "?"，
    G12 位号断言因此缺 VAC/C/RL）。改用文案归一化反查：plan 侧取 B20 唯一
    决策层 place_labels 的结果，剥掉 TeX 数学壳后按字母数字比对（des 优先）。
    """
    def norm(s):
        return re.sub(r"[^A-Za-z0-9]", "", str(s))

    text2owner = {}
    try:
        plan_lbs = labels_layer.place_labels(drawing, spec)
    except TypeError:
        plan_lbs = labels_layer.place_labels(drawing)
    for want_kind in ("des", "val"):
        for lb in plan_lbs or []:
            if lb.get("kind") != want_kind:
                continue
            t = norm(lb.get("text", ""))
            if t and (want_kind, t) not in text2owner:
                text2owner[(want_kind, t)] = lb["owner"]
    pat = re.compile(
        r"\\draw\s+\(([-\d.]+),\s*([-\d.]+)\)\s+to\[([^\]]*)\]\s+"
        r"\(([-\d.]+),\s*([-\d.]+)\);")
    out = []
    total = 0
    for m in pat.finditer(tex):
        opts = m.group(3)
        if "l=" not in opts and "a=" not in opts:
            continue
        total += 1
        # 文案允许一层嵌套花括号（$V_{AC}$、$12\,\mathrm{V}$），非贪婪到首个
        # "}" 会把文案截成 "$V_{AC"。
        for kind_ch, text in re.findall(
                r"(l|a)=\{((?:[^{}]|\{[^{}]*\})*)\}", opts):
            kind = "des" if kind_ch == "l" else "val"
            owner = text2owner.get((kind, norm(text)), "?")
            out.append({"diagram": item_id, "owner": owner or "?",
                        "kind": kind, "text": text, "where": "to[] l=/a="})
    return out, total


def check_g1_minimum(planned, drawing, elements):
    """G1 最低集合：plan 里至少有 Q1 + 两个 Port（端口来自 port_names）。"""
    owners = {k[0] for k in planned}
    ports = [str(p.get("name")) for p in drawing.get("ports", [])]
    hit = [p for p in ports if p in owners]
    ok = ("Q1" in owners) and len(hit) >= 2
    check("G1 最低集合（Q1 + ≥2 Port）", ok,
          "owners 含 Q1=%s；port 命中 %s/%s"
          % ("Q1" in owners, hit, ports))
    return ok


def run(verbose=True):
    global EFFECTIVE
    problems = []
    non_parity_all = []
    stats = []
    tmp_dir = OUT_DIR / "parity-render"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    for item_id in IDS:
        spec, elements, drawing = build(item_id)
        mpl = mpl_labels(spec, drawing, tmp_dir / (item_id + ".png"))
        tikz_tex = emit_tikz(drawing, spec)
        tikz = tikz_labels(drawing, spec)
        plan = plan_labels(drawing)
        ps, non_parity, assertions = compare_restricted(
            item_id, mpl, tikz, plan)
        carried, n_carried = to_carried_labels(drawing, tikz_tex, item_id,
                                               spec)
        non_parity.extend(carried)
        if item_id == "G12":
            ps += check_g12_geometry(tikz_tex, carried)
        if item_id == "G1":
            if not check_g1_minimum(set(tikz), drawing, elements):
                ps.append("G1: plan 未覆盖 Q1/Port 最低集合")
        problems.extend(ps)
        non_parity_all.extend(non_parity)
        n_planned, n_excluded = len(tikz), len(non_parity)
        stats.append({"diagram": item_id, "parity_labels": n_planned,
                      "excluded": n_excluded, "to_carried": n_carried,
                      "assertions": assertions,
                      "problems": ps})
        if n_planned > 0:
            EFFECTIVE += 1
            check("%s parity_labels=%d excluded=%d assertions=%d"
                  % (item_id, n_planned, n_excluded, assertions),
                  (not ps) and assertions >= n_planned,
                  "; ".join(ps[:2]) if ps
                  else "assertions≥N; 非 parity %d 条" % n_excluded)
        else:
            check("%s parity: N/A（无计划承载标签）excluded=%d"
                  % (item_id, n_excluded), True,
                  "N=0，不计入有效图数")
    if verbose:
        print("非 parity 标签清单（%d 条）：" % len(non_parity_all))
        for row in non_parity_all:
            if "pos" in row:
                print("  %s %s/%s %r @(%.3f, %.3f)"
                      % (row["diagram"], row["owner"], row["kind"],
                         row["text"], row["pos"][0], row["pos"][1]))
            else:
                print("  %s %s/%s %r（%s）"
                      % (row["diagram"], row["owner"], row["kind"],
                         row["text"], row.get("where", "")))
        print(POLICY)
    return problems, non_parity_all, stats


def run_mutations(verbose=True):
    """MUT-V5：tikz 侧一个 plan 标签挪 1 格 → 门必红。"""
    spec, _elements, drawing = build("G1")
    mpl = mpl_labels(spec, drawing,
                     OUT_DIR / "parity-render" / "G1.png")
    tikz = tikz_labels(drawing, spec)
    if not tikz:
        check("MUT-V5 注入（无 plan 标签可挪）", False, "G1 plan 为空")
        return False
    owner, kind, _vis = sorted(tikz)[0]
    plan = plan_labels(drawing)
    shifted = tikz_labels(drawing, spec, shift=(owner, kind, 1.0, 0.0))
    problems, _np, _a = compare_restricted("G1+MUT-V5", mpl, shifted, plan)
    ok = bool(problems)
    if verbose:
        check("MUT-V5 注入（tikz %s.%s 挪 1 格）→ 门红" % (owner, kind), ok,
              problems[0][:80] if problems else "门未红——形同虚设！")
    return ok


def main(argv):
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    problems, non_parity, stats = run()
    mut_ok = run_mutations()
    report = {"problems": problems, "mut_v5_red": mut_ok, "ids": IDS,
              "stats": stats, "non_parity": non_parity,
              "policy": POLICY}
    (OUT_DIR / "parity_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print("\n%d 项检查，%d 项失败；有效图 %d/%d；MUT-V5 %s；非 parity %d 条"
          % (CHECKS, len(FAILURES), EFFECTIVE, len(IDS),
             "红（预期）" if mut_ok else "未红（异常）", len(non_parity)))
    if FAILURES or not mut_ok:
        print("失败项：")
        for name in FAILURES:
            print("  - %s" % name)
        return 1
    print("== BACKEND PARITY（受限口径）: %d/%d 有效图绿 + MUT-V5 红 =="
          % (EFFECTIVE, len(IDS)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
