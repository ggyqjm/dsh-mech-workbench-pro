# -*- coding: utf-8 -*-
"""v1.14.0 S1：以 Lead 的 probe_ink.py 为唯一判据（不另写替代判据）。

做法：
  * `--baseline`：对 34 张 sidecar 跑 probe_ink，打印按不变式聚合的基线表；
  * `--mutations`：对 G1 的 sidecar 副本注入九类缺陷，probe_ink 必须红在
    对应 I 编号上（G1/G2/G3/G4/G5/G6/G9/G10 可机造；G7/G8/G11 因
    sidecar 无 labels / probe 无 I11 而记 SKIP，G12 走 tikz_anchor_cases）；
  * `--gate`：断言 probe_ink 退出码 0（S1 阶段预期红，红着交付）。

不 import 产品代码，不读报告；只读 *.geom.json。临时副本写系统临时目录，
不在 worktree 留中间产物（§8.11）。
"""
import argparse
import collections
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.dirname(os.path.dirname(HERE))
DEFAULT_DIR = os.path.join(PLUGIN, "test", "out", "schematic", "v2-progress")
PROBE = os.environ.get("INK_PROBE") or r"D:\DSHwork\_archive\probe_ink.py"


def run_probe(directory, verbose=False):
    argv = [sys.executable, PROBE, "--dir", directory]
    if verbose:
        argv.append("--verbose")
    p = subprocess.run(argv, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    return p.returncode, p.stdout + p.stderr


def parse_findings(text):
    """→ {inv: [图名...]}"""
    inv = collections.defaultdict(list)
    cur = None
    for line in text.splitlines():
        m = re.match(r"^([A-Za-z0-9_]+)\s+(OK|RED)\s*$", line.strip())
        if m:
            cur = m.group(1)
            continue
        m2 = re.match(r"\s+- (I\d+)(?:\s+(short|cross))?", line)
        if m2 and cur:
            key = m2.group(1) + (m2.group(2) or "")
            inv[key].append(cur)
    return inv


def baseline(directory):
    rc, out = run_probe(directory)
    inv = parse_findings(out)
    figs = sorted({f for v in inv.values() for f in v})
    print("== probe_ink 基线（dir=%s）==" % directory)
    for k in sorted(inv, key=lambda x: (int(re.match(r"I(\d+)", x).group(1)), x)):
        print("%-8s %2d 张  %s" % (k, len(inv[k]), " ".join(inv[k])))
    print("红图 %d 张；probe 退出码 %d" % (len(figs), rc))
    return rc, inv


def _load(name):
    with open(os.path.join(DEFAULT_DIR, name + ".geom.json"),
              encoding="utf-8") as fh:
        return json.load(fh)


def _mut_dir(base, mutate):
    d = tempfile.mkdtemp(prefix="inkmut_")
    data = json.loads(json.dumps(base))
    mutate(data)
    with open(os.path.join(d, "MUT.geom.json"), "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False)
    return d


def _bbox(data):
    xs = [p[0] for poly in data["wire_polys"] for p in poly]
    ys = [p[1] for poly in data["wire_polys"] for p in poly]
    return min(xs), min(ys), max(xs), max(ys)


MUTS = {}


def mut(name, inv, desc):
    def deco(fn):
        MUTS[name] = (inv, desc, fn)
        return fn
    return deco


@mut("MUT-G1", "I1", "加一条斜段")
def _m1(d):
    x0, y0, _x1, _y1 = _bbox(d)
    d["wire_polys"].append([[x0, y0], [x0 + 3, y0 + 3]])
    d["wire_nets"].append("MUT1")


@mut("MUT-G2", "I2", "导线穿非退化本体")
def _m2(d):
    def _r(b):
        return b.get("rect") if isinstance(b, dict) else b

    body = next(_r(b) for b in d["bodies"]
                if _r(b) and abs(_r(b)[2]) > 1 and abs(_r(b)[3]) > 1)
    x, y, w, h = body
    d["wire_polys"].append([[x - 5, y + h / 2], [x + w + 5, y + h / 2]])
    d["wire_nets"].append("MUT2")


@mut("MUT-G3", "I10", "造零宽本体（sidecar 契约 [x,y,w,h]）")
def _m3(d):
    # probe_ink v1.14.0 已归一 [x,y,w,h]→角点；这里造 w=0 的真实退化本体。
    d["bodies"].append([100.0, 100.0, 0.0, 120.0])


@mut("MUT-G4", "I3", "给某网加回边成环")
def _m4(d):
    idx = next(i for i, p in enumerate(d["wire_polys"]) if len(p) >= 2)
    a, b = d["wire_polys"][idx][0], d["wire_polys"][idx][-1]
    d["wire_polys"].append([a, b])
    d["wire_nets"].append(d["wire_nets"][idx])


@mut("MUT-G5", "I4", "删净某网导线")
def _m5(d):
    keep_p = [p for p, n in zip(d["wire_polys"], d["wire_nets"]) if str(n) != "2"]
    d["wire_polys"] = keep_p
    d["wire_nets"] = [n for n in d["wire_nets"] if str(n) != "2"]


@mut("MUT-G6", "I5", "异网端点落进另一网导线段内部")
def _m6(d):
    poly = max(d["wire_polys"], key=len)
    a, b = poly[0], poly[1]
    mid = ((a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0)
    d["wire_polys"].append([[mid[0] - 2, mid[1] - 2], [mid[0], mid[1]]])
    d["wire_nets"].append("MUT6")


@mut("MUT-G13", "I6", "同网三条独立折线各贴一条边（并集口径）")
def _m13(d):
    # Lead 口径：不是一条三边折线，而是三条独立折线、同一 net、各贴一条边。
    # 旧 no-ring（单折线）看不见，冻结 probe 的 I6 按 net 并集必须红。
    x0, y0, x1, y1 = _bbox(d)
    for poly in ([[x0, y0], [x1, y0]],          # 上边
                 [[x0, y0], [x0, y1]],          # 左边
                 [[x1, y0], [x1, y1]]):         # 右边
        d["wire_polys"].append(poly)
        d["wire_nets"].append("MUT13")


@mut("MUT-G14", "I5", "异网两端点重合（都是端点）")
def _m14(d):
    # 锁住 Lead 收紧后的口径：两端都是端点也算 t 短路。
    x0, y0, _x1, _y1 = _bbox(d)
    p = (x0 + 10.0, y0 + 10.0)
    d["wire_polys"].append([[p[0], p[1]], [p[0] + 5.0, p[1]]])
    d["wire_nets"].append("MUTA")
    d["wire_polys"].append([[p[0], p[1] + 5.0], [p[0], p[1]]])
    d["wire_nets"].append("MUTB")


@mut("MUT-G10", "I9", "cell_cm 改 1.4")
def _m10(d):
    d["cell_cm"] = 1.4


def mutations():
    base = _load("G1")
    ok = True
    for name in sorted(MUTS):
        inv, desc, fn = MUTS[name]
        d = _mut_dir(base, fn)
        try:
            rc, out = run_probe(d, verbose=True)
            hit = ("- " + inv) in out and rc != 0
            named = "MUT" in out or "1.400" in out
            print("%-4s %-4s %-28s rc=%d %s"
                  % ("PASS" if hit else "FAIL", inv, desc, rc,
                     "点名" if named else "未点名"))
            ok = ok and hit
        finally:
            shutil.rmtree(d, ignore_errors=True)
    for name, inv, why in (
            ("MUT-G7", "I8", "sidecar 无 labels（S5 标签后补）"),
            ("MUT-G8", "I7", "sidecar 无 labels（S5 标签后补）"),
            ("MUT-G11", "I11", "probe_ink 无 I11（S4 端口后补）"),
            ("MUT-G12", "—", "锚点门在 tikz_anchor_cases.py（已绿）")):
        print("SKIP %-4s %-4s %s" % (name, inv, why))
    return ok


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=DEFAULT_DIR)
    ap.add_argument("--baseline", action="store_true")
    ap.add_argument("--mutations", action="store_true")
    ap.add_argument("--gate", action="store_true")
    a = ap.parse_args(argv)
    do_all = not (a.baseline or a.mutations or a.gate)
    rc = 0
    if do_all or a.baseline:
        rc, _inv = baseline(a.dir)
    if do_all or a.mutations:
        if not mutations():
            rc = rc or 1
    if a.gate:
        rc2, out = run_probe(a.dir)
        print("GATE %s（probe 退出码 %d）" % ("PASS" if rc2 == 0 else "FAIL", rc2))
        rc = rc2
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
