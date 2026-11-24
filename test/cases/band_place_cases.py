# -*- coding: utf-8 -*-
"""v1.14.0 S2：行带放置**清单**（REPORT-ONLY，不作为重放置依据）。

Lead 裁定（2026-11-24）：
  * 旧版拿 `bodies`（实测字形盒）判重叠，而 3 端 glyph 盒**含自身引线**
    （Q1 盒 1.63 格高，圆本体只有 1 格）；"本体紧贴本符号引线顶端"是正常
    摆法，不是碰撞。据此挪部件属"判据量错对象"。
  * 正确口径是 **body_ink × body_ink**（sidecar 新字段，已去引脚引线）。
  * 本脚本**只打印清单**，退出码恒 0；不放行、不驱动重放置。

数据源：`test/out/schematic/v2-progress/*.geom.json`。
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


def _dedupe(rects, tol=0.5):
    out = []
    for r in rects:
        if not any(all(abs(r[i] - q[i]) <= tol for i in range(4)) for q in out):
            out.append(r)
    return out


def analyse(path):
    d = json.load(open(path, encoding="utf-8"))
    k = float(d.get("scale_x") or 1.0)
    src = d.get("body_ink")
    if src is None:
        return None, None, 0, False      # 旧 sidecar：无 body_ink，跳过
    rects = _dedupe([_corners(r) for r in src if r and len(r) >= 4])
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
    return degen, over, len(rects), True


def main(argv):
    directory = argv[0] if argv else DEFAULT_DIR
    files = sorted(glob.glob(os.path.join(directory, "*.geom.json")))
    print("REPORT-ONLY：body_ink × body_ink（去引线），不作为重放置依据")
    listed = 0
    for f in files:
        fid = os.path.basename(f).replace(".geom.json", "")
        degen, over, n, ok = analyse(f)
        if not ok:
            print("%-5s 无 body_ink（旧 sidecar）" % fid)
            continue
        if degen or over:
            listed += 1
            print("%-5s P1_degen=%d P2_overlap=%d (body_ink=%d)"
                  % (fid, len(degen), len(over), n))
    print("\n== 清单：%d 图，%d 有记录（NOT A GATE）==" % (len(files), listed))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
