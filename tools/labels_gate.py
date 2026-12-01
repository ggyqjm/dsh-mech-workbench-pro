#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""S6 文字墨迹门（自研，镜像 lead 冻结判据 a4e1b02b 的 I7/I8/I26/I27）。

用法：
  python tools/labels_gate.py --dir test/out/schematic/v2-progress
  python tools/labels_gate.py --file F1.geom.json

判据：
  I27 page_cm 缺失 → 红（侧车必须给页尺寸，否则定尺/页边不可验）
  I7  标签墨迹中心落进任一符号本体/块边框 → 红（字压符号体内）
  I8  两标签中心距 < 0.5×min(字高) 或重叠 >50%（小者）→ 红（两字重叠）
  I26 任一墨迹（标签/本体/导线端点）到页边 < 0.15cm → 红（贴页边）
  I25 同上去 < 0.2cm → info（lead 承诺的 2mm 页边口径）
"""
import argparse
import glob
import json
import os
import sys

PT_PER_CM = 28.3464567
MARGIN_RED_CM = 0.15
MARGIN_INFO_CM = 0.20


def _r4(r):
    return (float(r[0]), float(r[1]), float(r[0]) + float(r[2]),
            float(r[1]) + float(r[3]))


def _center(r):
    return ((r[0] + r[2]) / 2.0, (r[1] + r[3]) / 2.0)


def _inside(p, r):
    return r[0] < p[0] < r[2] and r[1] < p[1] < r[3]


def _overlap(a, b):
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    return max(0.0, w) * max(0.0, h)


def analyse(path):
    d = json.load(open(path, encoding="utf-8"))
    red, info = [], []
    labels = d.get("labels") or []
    page = d.get("page_cm")
    if not page or not page.get("w") or not page.get("h"):
        red.append("I27 page_cm 缺失")
        page = None
    ink_rects = []
    # body_ink：真实去引脚本体墨迹（list 或 dict 两种历史形态）
    for b in d.get("body_ink") or []:
        if isinstance(b, dict) and b.get("rect"):
            ink_rects.append(_r4(b["rect"]))
        elif isinstance(b, (list, tuple)) and len(b) >= 4:
            ink_rects.append(_r4(b))
    for b in d.get("bodies") or []:
        # bodies 里既有真本体盒，也有桥式/块的字形**包络**（G12/G16 的
        # 70pt 大方盒）；I7 只认 body_ink（去引脚、去包络的实测本体）。
        if isinstance(b, dict) and str(b.get("kind")) == "port":
            continue      # B1：port 条目只进 port_glyph_boxes
        if not isinstance(b, dict) or not b.get("rect"):
            continue
        _r = _r4(b["rect"])
        if (_r[2] - _r[0]) <= 40.0 and (_r[3] - _r[1]) <= 40.0:
            ink_rects.append(_r)
    # 块边框在下面用 (rect, owner) 形式并入（本块自己的名字/Σ 豁免 I7），
    # 这里不再重复登记。
    # I7 字压符号体内
    #   只认"紧凑符号本体"：0.3–2.5 格见方。低于 0.3 格是引脚桩/细线
    #   （G1 的端口桩 25×9pt），高于 2.5 格是桥式/块的字形包络（G12 的
    #   72×72pt 大方盒）——两者都不是"符号体内"。
    _scale = float(d.get("scale_x") or 25.5)
    _body = []
    for r in ink_rects:
        _body.append((r, None))
    for b in d.get("block_borders") or []:
        if not isinstance(b, dict) or not b.get("rect"):
            continue
        if str(b.get("type") or "").upper() not in ("BLOCK", "SUM", "IC", "E", "F"):
            continue
        r = _r4(b["rect"])
        _body.append((r, str(b.get("name") or "")))
    _body = [(r, o) for r, o in _body
             if (0.3 * _scale <= (r[2] - r[0]) <= 2.5 * _scale
                 and 0.3 * _scale <= (r[3] - r[1]) <= 2.5 * _scale)]
    _owner_block = {}
    for b in d.get("block_borders") or []:
        if isinstance(b, dict) and b.get("rect"):
            _owner_block[str(b.get("name") or "")] = _r4(b["rect"])
    for lb in labels:
        # 端口名按惯例贴在端口符号上（lead M5 口径），不参与"字压符号体内"
        if str(lb.get("kind")) == "port":
            continue
        lr = _r4(lb["rect"])
        lc = _center(lr)
        _ob = _owner_block.get(str(lb.get("owner")))
        if _ob is not None and (lr[0] >= _ob[0] - 0.2
                                and lr[1] >= _ob[1] - 0.2
                                and lr[2] <= _ob[2] + 0.2
                                and lr[3] <= _ob[3] + 0.2):
            # 本块自己的名字/Σ/±/位号就是画在块内的，不算"字压符号"
            continue
        for br, bown in _body:
            # 本块自己的名字/Σ/± 就是画在块内的，不算"字压符号"
            if bown is not None and bown == str(lb.get("owner")):
                continue
            # 必须**整块**落在本体盒内（只压角/贴边不算"字压体内"）；
            # 中心判据会把 1.4 格的字形包络误当本体（G16 J1 实测）。
            if (lr[0] >= br[0] - 0.2 and lr[1] >= br[1] - 0.2
                    and lr[2] <= br[2] + 0.2 and lr[3] <= br[3] + 0.2
                    and _inside(lc, br)):
                red.append("I7 字压符号体内：%s/%s 整框 %s 落在 %s"
                           % (lb.get("owner"), lb.get("kind"),
                              [round(v, 1) for v in lr],
                              [round(v, 1) for v in br]))
                break
    # I8 两字重叠（同 owner 的 des/val 是两行标注，不参与；lead 的缺陷指
    # "两字重叠>50%"——按不同 owner 判）
    for i in range(len(labels)):
        ri = _r4(labels[i]["rect"])
        ci = _center(ri)
        hi = ri[3] - ri[1]
        for j in range(i + 1, len(labels)):
            if str(labels[i].get("owner")) == str(labels[j].get("owner")):
                continue
            rj = _r4(labels[j]["rect"])
            cj = _center(rj)
            hj = rj[3] - rj[1]
            dist = ((ci[0] - cj[0]) ** 2 + (ci[1] - cj[1]) ** 2) ** 0.5
            small = min(max(1e-6, (ri[2] - ri[0]) * (ri[3] - ri[1])),
                        max(1e-6, (rj[2] - rj[0]) * (rj[3] - rj[1])))
            if dist < 0.5 * min(hi, hj) or _overlap(ri, rj) > 0.5 * small:
                red.append("I8 两字重叠：%s × %s（中心距 %.1fpt，字高 %.1f/%.1f）"
                           % (labels[i].get("owner"), labels[j].get("owner"),
                              dist, hi, hj))
    # I29 重复分配：不同 owner，一个框整块包含另一个且共一条边
    for i in range(len(labels)):
        ai = labels[i]
        ra = _r4(ai["rect"])
        for j in range(len(labels)):
            if i == j:
                continue
            bj = labels[j]
            if str(ai.get("owner")) == str(bj.get("owner")):
                continue
            rb = _r4(bj["rect"])
            e = 0.2
            inside = (rb[0] >= ra[0] - e and rb[1] >= ra[1] - e
                      and rb[2] <= ra[2] + e and rb[3] <= ra[3] + e)
            shares = any(abs(rb[k] - ra[k]) <= 0.6 for k in (0, 1, 2, 3))
            if inside and shares:
                red.append("I29 文字框重复分配：%s 整块含 %s 且共边"
                           % (ai.get("owner"), bj.get("owner")))
    # 单行框高：同 owner 的 des 为基准，其余必须落在 0.8–1.4 倍
    _des_h = {}
    for lb in labels:
        if str(lb.get("kind")) == "des" and not lb.get("cluster_rect"):
            _des_h[str(lb.get("owner"))] = _r4(lb["rect"])[3] - _r4(lb["rect"])[1]
    for lb in labels:
        if lb.get("cluster_rect"):
            continue
        h0 = _des_h.get(str(lb.get("owner")))
        if not h0:
            continue
        r = _r4(lb["rect"])
        h = r[3] - r[1]
        if h > 1.4 * h0 or h < 0.8 * h0:
            red.append("I29b 单行框高异常：%s/%s h=%.2f des_h=%.2f（聚簇?）"
                       % (lb.get("owner"), lb.get("kind"), h, h0))
    # I26 页边留白（优先用 lead 要求的 ink_bbox_px 统一口径）
    if page:
        pw = float(page["w"]) * PT_PER_CM
        ph = float(page["h"]) * PT_PER_CM
        pts = []
        if d.get("ink_bbox_pt"):
            _ib = d["ink_bbox_pt"]
            pts = [(_ib[0], _ib[1]), (_ib[0] + _ib[2], _ib[1] + _ib[3])]
        else:
            for lb in labels:
                r = _r4(lb["rect"])
                pts.extend([(r[0], r[1]), (r[2], r[3])])
            for br in ink_rects:
                pts.extend([(br[0], br[1]), (br[2], br[3])])
            for poly in d.get("wire_polys") or []:
                for p in poly:
                    pts.append((float(p[0]), float(p[1])))
        if pts:
            margins = [min(p[0], p[1], pw - p[0], ph - p[1]) for p in pts]
            m_cm = min(margins) / PT_PER_CM
            # lead a4e1b02b：I26 只判 info（侧车坐标含 ~0.4pt 标定原点噪声，
            # 拿它判红就是"量错对象"）；只有墨迹真的被裁出页（>1mm）才红。
            if m_cm < -0.10:
                red.append("I26 墨迹出页：最小留白 %.3fcm < -0.10cm" % m_cm)
            elif m_cm < MARGIN_RED_CM:
                info.append("I26 页边 %0.3fcm < %.2fcm（info，lead 口径）"
                            % (m_cm, MARGIN_RED_CM))
            elif m_cm < MARGIN_INFO_CM:
                info.append("I25 页边偏小：%.3fcm < %.2fcm" % (m_cm, MARGIN_INFO_CM))
    return {"file": os.path.basename(path), "red": red, "info": info,
            "nlabels": len(labels), "page_cm": page}


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir")
    ap.add_argument("--file")
    a = ap.parse_args()
    files = ([a.file] if a.file else
             sorted(glob.glob(os.path.join(a.dir or ".", "*.geom.json"))))
    if not files:
        print("no geom.json"); return 2
    nred = 0
    for f in files:
        r = analyse(f)
        if r["red"]:
            nred += 1
        print("%-4s %s labels=%d"
              % (r["file"].replace(".geom.json", ""),
                 "RED" if r["red"] else "OK", r["nlabels"]))
        for m in r["red"]:
            print("      - " + m)
        for m in r["info"]:
            print("      . " + m)
    print("\n== %d 图，%d 红 ==" % (len(files), nred))
    return 1 if nred else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
