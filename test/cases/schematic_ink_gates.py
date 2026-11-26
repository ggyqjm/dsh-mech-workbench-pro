# -*- coding: utf-8 -*-
"""v1.13.0 EDA S1：三道只读墨迹门（netlist-ink / no-ring / page-width）。

数据源：`test/out/schematic/v2-progress/<ID>.geom.json`（circuitikz 通道
sidecar）。判据只读墨迹（wire_polys / pins / cell_cm），不读引擎计划坐标、
不读报告。`--render` 先跑产品渲染再判（缺 sidecar 时自动补）。

判据口径：
  netlist-ink  E1..E5 全 0（与 Lead 的 probe_net 同一套定义）。
  no-ring      任一折线同时贴 ink bbox 两条边（<1 格）且长度 ≥1.5 格；
               ——"框"是一条长线沿两条边绕，短引线/端口 riser 不算。
  page-width   墨迹宽度 4.0–10.0cm，且 cell_cm ≥0.79。
               换算：cm = 格跨度 × cell_cm；sidecar 的 scale_x 是"单位/格"，
               不是"像素/cm"（旧探针漏乘 cell_cm，把 G17 的 15.0 格读成
               15.00cm；实测 PNG 只有 9.72cm）。

变异（门有牙）：
  MUT-N1 删掉某网的一段导线            → netlist-ink E2 必红并点名该网
  MUT-R1 在 bbox 上下各加一条横贯折线  → no-ring 必红
  MUT-P1 把 cell_cm 放大 1.6 倍        → page-width 必红

用法：python test/cases/schematic_ink_gates.py [--render] [--mutations]
"""
import os
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.dirname(os.path.dirname(HERE))
for _p in (os.path.join(PLUGIN, "scripts"), os.path.join(PLUGIN, "tools"), HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import schematic_ink_audit as A            # noqa: E402

RENDER_DIR = os.path.join(PLUGIN, "test", "out", "schematic", "ink-gates")
FALLBACK_DIR = os.path.join(PLUGIN, "test", "out", "schematic", "v2-progress")
IDS = ("G1", "G2", "G3", "G8", "G9", "G10", "G11",
       "G13", "G14", "G16", "G17", "G19", "G20", "G21")
SIDE_DIR = FALLBACK_DIR
CHECKS = 0
FAILS = []


def check(name, ok, note=""):
    global CHECKS
    CHECKS += 1
    print("%-4s %-58s %s" % ("PASS" if ok else "FAIL", name, str(note)[:120]))
    if not ok:
        FAILS.append(name)


def _ensure_render(ids, do_render):
    """--render 时把 12 张渲到独立目录（不与 golden 门并发写同一批 sidecar）。"""
    global SIDE_DIR
    if do_render:
        import sch_render_golden as rg
        rg.OUT_DIR = RENDER_DIR
        os.makedirs(RENDER_DIR, exist_ok=True)
        for i in ids:
            rg.render_one(i)
        SIDE_DIR = RENDER_DIR
        return
    def _fresh(path):
        try:
            import json
            d = json.load(open(path, encoding="utf-8"))
            return bool(d.get("page_cm"))
        except Exception:
            return False
    if all(_fresh(os.path.join(RENDER_DIR, i + ".geom.json")) for i in ids):
        SIDE_DIR = RENDER_DIR
    else:
        SIDE_DIR = FALLBACK_DIR


def run_gates(ids, do_render=False):
    _ensure_render(ids, do_render)
    for i in ids:
        p = os.path.join(SIDE_DIR, i + ".geom.json")
        r = A.audit(p)
        nk = r["netlist_ink"]
        bad = {k: v for k, v in nk.items() if v}
        check("%s netlist-ink E1..E5=0" % i, not bad,
              " ".join("%s=%d" % (k, len(v)) for k, v in bad.items()) or "0")
        ring = r["no_ring"]["hits"]
        ring = [h for h in ring if h["len_cm"] >= 1.5]
        check("%s no-ring=0" % i, not ring,
              "; ".join("%s:%s %.1fcm" % (h["net"], "/".join(h["sides"]),
                                          h["len_cm"]) for h in ring) or "0")
        # v1.14.1 S8（lead ②）：I31 单段 >0.6×内容跨度或 >60% 页宽即红。
        # 折行图以前用"竖管+干道"跨架，干道横贯整幅（G17 95%/G19 94% 页宽）。
        ls = r["long_seg"]
        check("%s long-seg I31=0（单段≤%.1fcm）" % (i, ls.get("limit_cm", 0)),
              not ls["hits"],
              "; ".join("%s %.1fcm" % (h["net"], h["len_cm"])
                        for h in ls["hits"][:3]) or "0")
        pg = r["page"]
        if not pg.get("ok"):
            check("%s page-width" % i, False, pg.get("reason"))
        else:
            # v1.14.0 S4/S-7：可见性 = 纸宽 ≥3cm（真 page_cm）+ 一格 0.79–0.90；
            # 不再要求"墨迹占纸 ≥4cm"（那是量错对象；去轨后小图应当缩小）。
            # v1.14.1（lead ③）：页宽上限与模拟族 I28 统一到 10.05cm。
            ok = (3.0 <= pg["width_cm"] <= 10.05
                  and 0.79 <= pg["cell_cm"] <= 0.90)
            check("%s page-width 3–10.05cm & cell∈[0.79,0.90]" % i, ok,
                  "W=%.2f H=%.2f cell=%.3f"
                  % (pg["width_cm"], pg["height_cm"], pg["cell_cm"]))


def mutations():
    import json
    import copy
    p = os.path.join(SIDE_DIR, "G13.geom.json")
    base = json.load(open(p, encoding="utf-8"))

    # MUT-N1：删掉 net 2 的全部导线 → 该网引脚无墨迹/分裂
    d = copy.deepcopy(base)
    keep_p = [poly for poly, net in zip(d["wire_polys"], d["wire_nets"])
              if str(net) != "2"]
    d["wire_polys"] = keep_p
    d["wire_nets"] = [net for net in d["wire_nets"] if str(net) != "2"]
    nk = A.netlist_ink(d)
    e1_named = any(it["net"] == "2" for it in nk["E1"])
    e2_named = any(it["net"] == "2" for it in nk["E2"])
    check("MUT-N1 删净 net 2 导线被 netlist-ink 抓住并点名",
          (e1_named or e2_named),
          "E1=%d E2=%d（net2=%s）" % (len(nk["E1"]), len(nk["E2"]),
                                     e1_named or e2_named))

    # MUT-R1：原样注回"三边框"轨（左竖 + 顶横 + 右竖，贴三条边）→ 必红
    d = copy.deepcopy(base)
    xs = [q[0] for poly in d["wire_polys"] for q in poly]
    ys = [q[1] for poly in d["wire_polys"] for q in poly]
    bx0, bx1, by0 = min(xs), max(xs), min(ys)
    d["wire_polys"].append([[bx0, by0], [bx1, by0], [bx1, max(ys)],
                            [bx0, max(ys)]])
    d["wire_nets"].append("MUT-R1")
    hits = A.no_ring(d)["hits"]
    named = any(h["net"] == "MUT-R1" for h in hits)
    check("MUT-R1 三边轨（左/上/右）被 no-ring 抓住并点名",
          bool(hits) and named,
          "; ".join("%s:%s" % (h["net"], "/".join(h["sides"]))
                    for h in hits[:3]) or "未抓住")

    # MUT-S1（I31）：在 G17 侧车注入一条横贯整幅的干道 → long-seg 必红
    p17 = os.path.join(SIDE_DIR, "G17.geom.json")
    if os.path.isfile(p17):
        d = copy.deepcopy(json.load(open(p17, encoding="utf-8")))
        xs = [q[0] for poly in d["wire_polys"] for q in poly]
        ys = [q[1] for poly in d["wire_polys"] for q in poly]
        d["wire_polys"].append([[min(xs), max(ys)], [max(xs), max(ys)]])
        d["wire_nets"].append("MUT-S1")
        hit = [h for h in A.long_seg(d)["hits"] if h["net"] == "MUT-S1"]
        check("MUT-S1 整幅干道被 long-seg(I31) 抓住并点名",
              bool(hit), "limit=%.1fcm hit=%s"
              % (A.long_seg(d)["limit_cm"],
                 [(h["net"], h["len_cm"]) for h in hit[:2]]))
    else:
        check("MUT-S1 整幅干道被 long-seg(I31) 抓住并点名", False,
              "缺 G17 侧车")

    # MUT-P1：页宽放大 2 倍（有真 page_cm 时改 page_cm，否则改 cell）→ 超 10cm
    d = copy.deepcopy(base)
    if d.get("page_cm", {}).get("w"):
        d["page_cm"] = {"w": float(d["page_cm"]["w"]) * 2.0,
                        "h": float(d["page_cm"]["h"]) * 2.0}
    else:
        d["cell_cm"] = float(d.get("cell_cm") or 1.0) * 2.0
    pg = A.page_width(d)
    check("MUT-P1 页宽放大被 page-width 抓住",
          bool(pg.get("ok")) and pg["width_cm"] > 10.0,
          "W=%.2fcm" % pg.get("width_cm", -1) if pg.get("ok") else
          str(pg.get("reason")))


def main(argv):
    do_render = "--render" in argv
    run_gates(IDS, do_render)
    if "--mutations" in argv:
        print("== 变异（门必须有牙）==")
        mutations()
    print("\n%d checks, %d failures" % (CHECKS, len(FAILS)))
    for f in FAILS:
        print("  FAIL: %s" % f)
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
