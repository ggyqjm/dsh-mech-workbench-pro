# -*- coding: utf-8 -*-
"""v1.14.0 S2：行带放置验收（只读 sidecar 的真实墨迹盒）。

两条硬判据（任务书 §7 S2 的验收口径）：
  P1 bodies 真实：每个 bodies 条目 w/h > 0.05 格（零厚/零宽即红）。
  P2 无重叠：任意两个 bodies 的真实墨迹盒，交叠 >0.02 格 × 0.02 格即红。

数据源：`test/out/schematic/v2-progress/*.geom.json`（渲染后几何，不是计划坐标）。
不写探针、不 import 产品代码；中间物不落地。
"""
import glob
import json
import os
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.dirname(os.path.dirname(HERE))
DEFAULT_DIR = os.path.join(PLUGIN, "test", "out", "schematic", "v2-progress")
DEGEN = 0.05
OVER = 0.02


def _corners(r):
    x, y, w, h = (float(r[0]), float(r[1]), float(r[2]), float(r[3]))
    return (x, y, x + w, y + h)


def analyse(path):
    d = json.load(open(path, encoding="utf-8"))
    k = float(d.get("scale_x") or 1.0)          # 单位/格
    rects = []
    for b in d.get("bodies") or []:
        r = b.get("rect") if isinstance(b, dict) else b
        if r and len(r) >= 4:
            rects.append(_corners(r))
    degen = [r for r in rects
             if (r[2] - r[0]) < DEGEN * k or (r[3] - r[1]) < DEGEN * k]
    over = []
    for i in range(len(rects)):
        for j in range(i + 1, len(rects)):
            a, b = rects[i], rects[j]
            ox = min(a[2], b[2]) - max(a[0], b[0])
            oy = min(a[3], b[3]) - max(a[1], b[1])
            if ox > OVER * k and oy > OVER * k:
                over.append((round(ox / k, 2), round(oy / k, 2)))
    return degen, over, len(rects)


def main(argv):
    directory = argv[0] if argv else DEFAULT_DIR
    files = sorted(glob.glob(os.path.join(directory, "*.geom.json")))
    bad = 0
    for f in files:
        fid = os.path.basename(f).replace(".geom.json", "")
        degen, over, n = analyse(f)
        if degen or over:
            bad += 1
            print("%-5s P1_degen=%d P2_overlap=%d (bodies=%d)"
                  % (fid, len(degen), len(over), n))
        else:
            print("%-5s OK (bodies=%d)" % (fid, n))
    print("\n== S2 放置：%d 图，%d 红 ==" % (len(files), bad))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
