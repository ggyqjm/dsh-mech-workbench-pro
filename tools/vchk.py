#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""V-CHK · 防作弊硬门 v0（P0, v1.16）

只读 sidecar `*.geom.json`，判定是否用了"同名标签断线"等规避交叉的做法。
规则（K-12）：
  V2 信号网上出现断线网标 → 红（仅 clock/reset/bus 白名单允许）。
  V1 某网被拆成 >1 个互不连通分量、且靠网标连接 → 红。
用法：
  python tools/vchk.py [--dir <sidecar目录>] [--whitelist clock,reset,bus]
默认 dir = test/out/schematic/v2-progress；默认白名单空（严格）。
退出码：0 全绿；1 有违规；2 无输入。
"""
import os
import sys
import json
import glob
import argparse


def _rk(p):
    return (round(float(p[0]), 4), round(float(p[1]), 4))


def _fold_continuation_nets(d):
    """K-21：折行两架的同名网标续接——同网同时有 L、R 两端才算。

    这是"长距离总线跨架"的标注约定，不是用网标规避交叉的假断点；
    只登记这种双端折行标签，单侧/无名标签仍按 V1/V2 红。
    """
    sides = {}
    for nl in d.get("net_labels") or []:
        if not isinstance(nl, dict):
            continue
        net = str(nl.get("net") or "")
        if not net:
            continue
        sides.setdefault(net, set()).add(str(nl.get("src") or ""))
    return {n for n, ss in sides.items() if "L" in ss and "R" in ss}


def _netlabel_nets(d):
    nets = set()
    for l in d.get("labels") or []:
        if not isinstance(l, dict):
            continue
        if str(l.get("kind")) == "netname" or str(l.get("owner", "")).startswith("NET:"):
            own = str(l.get("owner", "") or "")
            nets.add(own.split(":", 1)[1] if ":" in own else own)
    for p in d.get("pins") or []:
        if isinstance(p, dict) and str(p.get("name")) == "NET":
            nets.add(str(p.get("node") or p.get("pin") or ""))
    for nl in d.get("net_labels") or []:
        if isinstance(nl, dict):
            nets.add(str(nl.get("net") or ""))
    return {n for n in nets if n not in ("", "None")}


def _components(polys):
    n = len(polys)
    parent = list(range(n))

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    def uni(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    endmap = {}
    for i, poly in enumerate(polys):
        if not poly:
            continue
        for pt in (poly[0], poly[-1]):
            endmap.setdefault(_rk(pt), []).append(i)
    for _k, idxs in endmap.items():
        for j in idxs[1:]:
            uni(idxs[0], j)
    return len({find(i) for i in range(n)})


def check_fig(path, whitelist):
    d = json.load(open(path, encoding="utf-8"))
    findings = []
    lab_nets = _netlabel_nets(d)
    fold_ok = _fold_continuation_nets(d)
    bad2 = sorted(n for n in lab_nets
                  if n not in whitelist and n not in fold_ok)
    if bad2:
        findings.append(("V2", "信号网出现断线网标(仅 clock/reset/bus 允许)", bad2))
    bynet = {}
    for poly, net in zip(d.get("wire_polys") or [], d.get("wire_nets") or []):
        bynet.setdefault(str(net), []).append(poly)
    for net in lab_nets:
        if net in whitelist or net in fold_ok:
            continue
        polys = bynet.get(net) or []
        if polys:
            c = _components(polys)
            if c > 1:
                findings.append(("V1", "网 %s 被拆成 %d 个互不连通分量(靠网标连接)"
                                 % (net, c), []))
    return findings


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=os.path.join("test", "out", "schematic", "v2-progress"))
    ap.add_argument("--whitelist", default="")
    a = ap.parse_args(argv)
    wl = {x.strip() for x in a.whitelist.split(",") if x.strip()}
    files = sorted(glob.glob(os.path.join(a.dir, "*.geom.json")))
    if not files:
        print("V-CHK: 无 sidecar（%s）" % a.dir)
        return 2
    bad = []
    for f in files:
        cid = os.path.basename(f).split(".")[0]
        try:
            fs = check_fig(f, wl)
        except Exception as e:                      # noqa: BLE001
            fs = [("ERR", type(e).__name__ + ":" + str(e)[:60], [])]
        if fs:
            bad.append((cid, fs))
    for cid, fs in bad:
        print("FAIL %-5s" % cid)
        for code, msg, extra in fs:
            print("     %s %s %s" % (code, msg, extra if extra else ""))
    print("V-CHK: %d 图 / %d 违规图（白名单=%s）"
          % (len(files), len(bad), sorted(wl) or "空(严格)"))
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
