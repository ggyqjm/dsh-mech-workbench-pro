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
import json
import shutil
import subprocess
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
       "G13", "G14", "G16", "G17", "G19", "G20", "G21",
       "G26", "L3")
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
    """--render 时把图渲到独立目录；否则只读 v2-progress。

    不再复用 RENDER_DIR 的旧产物——变异会往里写"故意坏"的 G1/L3，
    复用会让下一轮门静默读到坏图（G1/L3 假红或假绿）。
    """
    global SIDE_DIR, RENDER_DIR
    if do_render:
        import tempfile
        import sch_render_golden as rg
        _root = os.path.join(PLUGIN, "test", "out", "schematic")
        os.makedirs(_root, exist_ok=True)
        RENDER_DIR = tempfile.mkdtemp(prefix="ink-gates-", dir=_root)
        print("     render dir = %s（全新空目录）" % RENDER_DIR)
        rg.OUT_DIR = RENDER_DIR
        for i in ids:
            rg.render_one(i)
        SIDE_DIR = RENDER_DIR
        return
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
        # v1.14.1 S9+（lead I34）：标注框内不得有贯穿式墨迹（像素级）。
        iol = r.get("ink_over_label")
        if iol is not None:
            check("%s I34 ink-over-label=0" % i, not iol["hits"],
                  "; ".join("%s[%s]列%dpx/行%dpx"
                            % (h["text"], h["owner"], h["col_px"],
                               h["row_px"]) for h in iol["hits"][:3]) or "0")
            if iol.get("skipped"):
                print("     I34 skip（块内符号）%s: %s"
                      % (i, ", ".join("%s[%s]" % (s["text"], s["owner"])
                                     for s in iol["skipped"][:3])))

        nf = r.get("net_fold") or {}
        # v1.15.0 lead 新尺：I31 贴边双车道 + I35 块脚名
        band = r.get("i31_band") or {"hits": []}
        check("%s I31 贴边双车道=0" % i, not band["hits"],
              "; ".join("net%s %s %.0f%%" % (h["net"], h["band"],
                                             100 * h["frac"])
                        for h in band["hits"][:3]) or "0")
        bp = r.get("block_pin_names") or {}
        if i == "L3":
            check("L3 I35 四脚 pinname 齐全且在块内",
                  int(bp.get("npin") or 0) == 4
                  and not (bp.get("missing") or []),
                  "npin=%s nlabel=%s missing=%s"
                  % (bp.get("npin"), bp.get("nlabel"), bp.get("missing")))
            _h7 = (r.get("label_on_glyph") or {}).get("hits") or []
            _h8 = (r.get("label_over_wire") or {}).get("hits") or []
            check("L3 I7 字压符号（产品自查）=0", not _h7, str(_h7[:2]))
            check("L3 I8 字压线（产品自查）=0", not _h8, str(_h8[:2]))
        else:
            _h7 = (r.get("label_on_glyph") or {}).get("hits") or []
            _h8 = (r.get("label_over_wire") or {}).get("hits") or []
            if _h7 or _h8:
                print("     I7/I8 自查 info %s: I7=%s I8=%s"
                      % (i, _h7[:2], _h8[:2]))
        if i == "L3":
            check("L3 net_fold 为空（count==0）",
                  int(nf.get("count") or 0) == 0,
                  "count=%s nets=%s" % (nf.get("count"), nf.get("nets")))
            check("L3 layout_kind==digital_seq",
                  str(r.get("layout_kind") or "") == "digital_seq",
                  str(r.get("layout_kind")))
            # v1.15.0 A1 复核：回路水平段单一 y + 位号不在回路包围盒内
            try:
                _dj = json.load(open(p, encoding="utf-8"))
                _k = float(_dj.get("scale_x") or 1.0)
                _roof = []
                _loop = []
                for _poly, _net in zip(_dj.get("wire_polys") or [],
                                       _dj.get("wire_nets") or []):
                    if str(_net) != "1":
                        continue
                    _loop.extend(_poly)
                    for _a, _b in zip(_poly, _poly[1:]):
                        if abs(_a[1] - _b[1]) <= 1e-6 \
                                and abs(_a[0] - _b[0]) > 1.0 * _k:
                            _roof.append(round(_a[1], 3))
                check("L3 回路水平段单一 y（无中段台阶）",
                      len(set(_roof)) == 1,
                      "roof_y=%s" % sorted(set(_roof)))
                if _loop:
                    _lx0, _lx1 = min(q[0] for q in _loop), \
                        max(q[0] for q in _loop)
                    _ly0, _ly1 = min(q[1] for q in _loop), \
                        max(q[1] for q in _loop)
                    _bad = []
                    for _L in _dj.get("labels") or []:
                        if str(_L.get("kind")) != "des":
                            continue
                        _r = _L.get("rect") or []
                        if len(_r) < 4:
                            continue
                        _ox = min(_r[0] + _r[2], _lx1) - max(_r[0], _lx0)
                        _oy = min(_r[1] + _r[3], _ly1) - max(_r[1], _ly0)
                        if _ox > 0 and _oy > 0:
                            _bad.append("%s/%s" % (_L.get("owner"),
                                                   _L.get("text")))
                    check("L3 位号不在回路包围盒内", not _bad, str(_bad))
            except Exception as _exc:              # noqa: BLE001
                check("L3 回路水平段单一 y（无中段台阶）", False,
                      str(_exc)[:120])
                check("L3 位号不在回路包围盒内", False, str(_exc)[:120])
        if int(nf.get("count") or 0) > 0 and pg.get("ok"):
            _lim_actual = min(0.60 * float(nf.get("span_cm") or 0.0),
                              0.60 * float(pg["width_cm"]))
            _lim_est = float(nf.get("limit_cm") or 0.0)
            check("%s net_fold limit 对账（|est-actual|≤0.05cm）" % i,
                  abs(_lim_est - _lim_actual) <= 0.05,
                  "est=%.3f actual=%.3f page_est=%.2f page_actual=%.2f"
                  % (_lim_est, _lim_actual,
                     float(nf.get("page_w_est") or 0.0), pg["width_cm"]))
        # I32(c)：detour 仅报告指标（≥2.0 全列，不升门）
        dt = (r.get("detour") or {}).get("hits") or []
        if dt:
            print("     detour≥2.0 %s: %s" % (
                i, "; ".join("%s %.2fx (%s)" % (h["net"], h["ratio"],
                                                ",".join(h["pins"]))
                             for h in dt)))


def check_fold_scope():
    """42 张里不允许任何长网折行（v1.15.0：L3 已走 digital_seq）。"""
    import glob
    got, n = set(), 0
    for f in glob.glob(os.path.join(FALLBACK_DIR, "*.geom.json")):
        try:
            import json
            _p = f
            _rp = os.path.join(RENDER_DIR, os.path.basename(f))
            if SIDE_DIR == RENDER_DIR and os.path.isfile(_rp):
                _p = _rp
            d = json.load(open(_p, encoding="utf-8"))
        except Exception:
            continue
        n += 1
        nf = d.get("net_fold") or {}
        if int(nf.get("count") or 0) > 0:
            got.add(os.path.basename(f).split(".")[0])
    check("42 张 net_fold 集合 == 空集（L3 不再折行）", n >= 34 and not got,
          "n=%d got=%s" % (n, sorted(got)))


def mutations():
    import json
    import copy
    import hashlib

    def _sc_sha(obj):
        return hashlib.sha256(
            json.dumps(obj, sort_keys=True, ensure_ascii=False)
            .encode("utf-8")).hexdigest()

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

    # MUT-I31BAND：贴页顶注入两条共线短跑，并集 ≥60% 页宽 → I31 双车道必红
    d = copy.deepcopy(base)
    _polys = d.get("wire_polys") or []
    _xs = [q[0] for poly in _polys for q in poly]
    _ys = [q[1] for poly in _polys for q in poly]
    _k = float(d.get("scale_x") or 1.0)
    _l, _r, _t = min(_xs), max(_xs), min(_ys)
    _mid = (_l + _r) / 2.0
    d["wire_polys"] = _polys + [
        [[_l, 0.2 * _k], [_mid + 0.1 * _k, 0.2 * _k]],
        [[_mid - 0.1 * _k, 0.5 * _k], [_r, 0.5 * _k]]]
    d["wire_nets"] = list(d.get("wire_nets") or []) + [
        "MUT-I31BAND", "MUT-I31BAND"]
    _band = A.i31_band(d)["hits"]
    _named_band = any(h["net"] == "MUT-I31BAND" for h in _band)
    check("MUT-I31BAND 贴边双车道 → I31 红并点名",
          _named_band and _sc_sha(d) != _sc_sha(base),
          str(_band[:2]))

    # MUT-I7 / MUT-I8：把 G2 的 C1 标注压到异体墨迹 / 导线上 → 自查必红
    _p2 = os.path.join(SIDE_DIR, "G2.geom.json")
    try:
        _d2 = json.load(open(_p2, encoding="utf-8"))
        _i_lab = next(i for i, l in enumerate(_d2.get("labels") or [])
                      if str(l.get("text")) == "$C_{1}$")
        _own = {tuple(round(float(v), 3) for v in l["rect"])
                for l in _d2.get("labels") or []
                if str(l.get("owner")) == "C1"}   # 仅占位，下面用 bodies 排除
        _own_b = {tuple(round(float(v), 3) for v in b["rect"])
                  for b in _d2.get("bodies") or []
                  if isinstance(b, dict) and str(b.get("owner")) == "C1"}
        _ink = None
        for r in _d2.get("body_ink") or []:
            if tuple(round(float(v), 3) for v in r) not in _own_b:
                _ink = r
                break
        _m7 = copy.deepcopy(_d2)
        if _ink:
            _m7["labels"][_i_lab]["rect"] = list(_ink)
        _h7 = A.label_on_glyph(_m7)["hits"]
        _n7 = any(h["owner"] == "C1" for h in _h7)
        check("MUT-I7 C1 压异体墨迹 → I7 红并点名",
              _n7 and _sc_sha(_m7) != _sc_sha(_d2), str(_h7[:2]))
        _seg = None
        for _poly in _d2.get("wire_polys") or []:
            if len(_poly) >= 2:
                _a, _b = _poly[0], _poly[1]
                if abs(_a[0] - _b[0]) + abs(_a[1] - _b[1]) >= 2.0:
                    _seg = (_a, _b)
                    break
        _m8 = copy.deepcopy(_d2)
        if _seg:
            _lab = _m8["labels"][_i_lab]
            _w, _h = float(_lab["rect"][2]), float(_lab["rect"][3])
            _cx = (_seg[0][0] + _seg[1][0]) / 2.0
            _cy = (_seg[0][1] + _seg[1][1]) / 2.0
            _lab["rect"] = [_cx - _w / 2.0, _cy - _h / 2.0, _w, _h]
        _h8 = A.label_over_wire(_m8)["hits"]
        _n8 = any(h["owner"] == "C1" for h in _h8)
        check("MUT-I8 C1 压导线 → I8 红并点名",
              _n8 and _sc_sha(_m8) != _sc_sha(_d2), str(_h8[:2]))
    except Exception as _exc:                       # noqa: BLE001
        check("MUT-I7 C1 压异体墨迹 → I7 红并点名", False, str(_exc)[:120])
        check("MUT-I8 C1 压导线 → I8 红并点名", False, str(_exc)[:120])

    # MUT-PORTNAME：把 G22 的一条 portname 标签压到导线上 → I8 必红并
    # 点名 PWR:<net>（证"登记进 labels[] 后，标注×导线判据能看见端口名"）。
    _p22 = os.path.join(SIDE_DIR, "G22.geom.json")
    if not os.path.isfile(_p22):
        # --render 时 SIDE_DIR 是临时目录、IDS 不含 G22；回落到 v2-progress
        # （同 MUT-L3 的既有兜底），v2-progress 必有 G22 侧车。
        _p22 = os.path.join(FALLBACK_DIR, "G22.geom.json")
    try:
        _d22 = json.load(open(_p22, encoding="utf-8"))
        _pidx = next(i for i, l in enumerate(_d22.get("labels") or [])
                     if str(l.get("kind")) == "portname")
        _own22 = str(_d22["labels"][_pidx].get("owner") or "")
        _seg = None
        for _poly in _d22.get("wire_polys") or []:
            for _a, _b in zip(_poly, _poly[1:]):
                if abs(_a[0] - _b[0]) + abs(_a[1] - _b[1]) >= 2.0:
                    _seg = (_a, _b)
                    break
            if _seg:
                break
        _m22 = copy.deepcopy(_d22)
        if _seg:                                    # sidecar rect=[x,y,w,h]
            _lab22 = _m22["labels"][_pidx]
            _w22, _h22 = float(_lab22["rect"][2]), float(_lab22["rect"][3])
            _cx22 = (_seg[0][0] + _seg[1][0]) / 2.0
            _cy22 = (_seg[0][1] + _seg[1][1]) / 2.0
            _lab22["rect"] = [_cx22 - _w22 / 2.0, _cy22 - _h22 / 2.0,
                              _w22, _h22]
        _h8p = A.label_over_wire(_m22)["hits"]
        _named_pn = any(str(h["owner"]) == _own22 for h in _h8p) \
            and _own22.startswith("PWR:")
        check("MUT-PORTNAME 压 portname 到导线 → I8 红并点名 PWR:<net>",
              _named_pn and _sc_sha(_m22) != _sc_sha(_d22),
              "own=%s hits=%s" % (_own22, _h8p[:2]))
    except Exception as _exc:                       # noqa: BLE001
        check("MUT-PORTNAME 压 portname 到导线 → I8 红并点名 PWR:<net>",
              False, str(_exc)[:120])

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

    # ---- v1.15.0 A1：digital_seq 跳过折行 / net_names 校验 / MUT-FAMILY ----
    import schematic_grid as _grid
    import tikz_cases as _tc
    _spec, _el, _dw = _tc.build_drawing("L3", pitch=2.0)
    _n0 = len(_dw.get("wires") or [])
    _d_mpl = copy.deepcopy(_dw)
    _grid._net_fold_postprocess(
        _d_mpl, {"_tikz_channel": True, "backend": "mpl"})
    check("mpl backend 不折（线仍在、无 net_labels）",
          "_net_fold" not in _d_mpl
          and len(_d_mpl.get("wires") or []) == _n0
          and not (_d_mpl.get("net_labels") or []),
          "wires=%d" % len(_d_mpl.get("wires") or []))
    # net_names 校验：去掉 digital_seq 标记后单测校验分支本身
    _d_raw = copy.deepcopy(_dw)
    _d_raw.pop("layout_kind", None)
    _bad = dict(_spec)
    _bad["net_name_pins"] = {"1": [["G1", "q"]]}
    _bad["_tikz_channel"] = True
    _bad["backend"] = "circuitikz"
    try:
        _grid._net_fold_postprocess(copy.deepcopy(_d_raw), _bad)
        _raised = False
    except _grid.EmbedError as _exc:
        _raised = "net_names[1]" in str(_exc)
    check("net_names 引脚集合不符 → raise 点名", _raised,
          "未 raise" if not _raised else "ok")
    _d_seq = copy.deepcopy(_dw)
    _sp_seq = dict(_spec)
    _sp_seq["_tikz_channel"] = True
    _sp_seq["backend"] = "circuitikz"
    _grid._net_fold_postprocess(_d_seq, _sp_seq)
    check("digital_seq 跳过折行（线仍在、无 net_labels）",
          "_net_fold" not in _d_seq
          and len(_d_seq.get("wires") or []) == _n0
          and not (_d_seq.get("net_labels") or []),
          "wires=%d" % len(_d_seq.get("wires") or []))

    # MUT-FAMILY：强制打回 _State → L3 net_fold 复发、族别改变。
    # 上面 "L3 net_fold 为空 + layout_kind==digital_seq" 两条门因此必红点名 L3。
    # 先缓存正常 L3 侧车：MUT-FAMILY 会把 RENDER_DIR/L3 覆盖成 _State 产物。
    _p3 = os.path.join(SIDE_DIR, "L3.geom.json")
    if not os.path.isfile(_p3):
        _p3 = os.path.join(FALLBACK_DIR, "L3.geom.json")
    _l3_good = json.load(open(_p3, encoding="utf-8"))
    import sch_render_golden as _rg
    _old_dir = _rg.OUT_DIR
    _old_f = os.environ.get("SCHEMATIC_MUT_FAMILY")
    try:
        _rg.OUT_DIR = RENDER_DIR
        os.makedirs(RENDER_DIR, exist_ok=True)
        os.environ["SCHEMATIC_MUT_FAMILY"] = "state"
        _rg.render_one("L3")
    finally:
        _rg.OUT_DIR = _old_dir
        if _old_f is None:
            os.environ.pop("SCHEMATIC_MUT_FAMILY", None)
        else:
            os.environ["SCHEMATIC_MUT_FAMILY"] = _old_f
    try:
        _dm = json.load(open(os.path.join(RENDER_DIR, "L3.geom.json"),
                             encoding="utf-8"))
        _nf = _dm.get("net_fold") or {}
        check("MUT-FAMILY 打回 _State → L3 net_fold 复发（count≥1）",
              int(_nf.get("count") or 0) >= 1, str(_nf))
        check("MUT-FAMILY layout_kind 真的变了（≠digital_seq）",
              str(_dm.get("layout_kind") or "") != "digital_seq",
              str(_dm.get("layout_kind")))
    except Exception as _exc:                       # noqa: BLE001
        check("MUT-FAMILY 打回 _State → L3 net_fold 复发（count≥1）", False,
              str(_exc)[:120])
        check("MUT-FAMILY layout_kind 真的变了（≠digital_seq）", False,
              str(_exc)[:120])

    # MUT-I35：删掉 L3 的 clk 脚名 → I35 必红并精确点名 G1.clk
    try:
        _d3 = _l3_good
        _pre = A.block_pin_names(_d3)
        _d3m = copy.deepcopy(_d3)
        _idx = next(i for i, _L in enumerate(_d3m.get("labels") or [])
                    if str(_L.get("owner")) == "G1"
                    and str(_L.get("kind")) == "pinname"
                    and "clk" in str(_L.get("text")))
        _d3m["labels"].pop(_idx)
        _post = A.block_pin_names(_d3m)
        _named35 = "G1.clk" in (_post.get("missing") or [])
        check("MUT-I35 删 clk 脚名 → I35 红并点名",
              not (_pre.get("missing") or []) and _named35
              and _sc_sha(_d3m) != _sc_sha(_d3),
              "pre=%s post=%s" % (_pre.get("missing"),
                                  _post.get("missing")))
    except Exception as _exc:                       # noqa: BLE001
        check("MUT-I35 删 clk 脚名 → I35 红并点名", False,
              str(_exc)[:120])

    # MUT-LABELPAR：删 F3 mpl 侧一条 name 标签 → 三键集合差异必点名
    try:
        _plp = os.path.join(FALLBACK_DIR, "F3.geom.json")
        if not os.path.isfile(_plp):
            _plp = os.path.join(RENDER_DIR, "parity", "F3_mpl.geom.json")
        _dlp = json.load(open(_plp, encoding="utf-8"))
        _dlm = copy.deepcopy(_dlp)
        _nl = [i for i, _L in enumerate(_dlm.get("labels") or [])
               if str(_L.get("kind")) == "name"
               and str(_L.get("text") or "").strip()]
        _gone = None
        if _nl:
            _gone = _dlm["labels"].pop(_nl[0])
        _oc, _om = _parity_diff(_dlp, _dlm)
        _named_lp = bool(_gone) and any(
            it[0] == str(_gone.get("owner"))
            and it[2] == _norm_label(_gone.get("text"))
            for it in (_oc + _om))
        check("MUT-LABELPAR 删一条 name → 差异集点名",
              _named_lp and _sc_sha(_dlm) != _sc_sha(_dlp),
              "%s / %s" % (_gone and _gone.get("text"), _om[:2]))
    except Exception as _exc:                       # noqa: BLE001
        check("MUT-LABELPAR 删一条 name → 差异集点名", False,
              str(_exc)[:120])

    # MUT-BASELINE：改错 baseline_commit → validate 必红（D1）
    _tmp_wt = None
    try:
        import geom_diff as _gd
        # 基线 worktree：优先用环境变量显式指定；否则**从本仓库 git 历史自建**
        # 一个临时 worktree（HEAD~1）。这样换机/他人克隆/CI 都能跑，
        # 不再依赖开发者本机的某个 checkout 目录（旧版写死个人路径，
        # 换机即红，且把个人路径带进仓库）。
        _wt = os.environ.get("GEOM_DIFF_BASELINE_WT") or ""
        _tmp_wt = None
        _repo = os.path.dirname(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))))

        def _git_wt(*args):
            return subprocess.run(["git", "-C", _repo, "worktree"] + list(args),
                                  capture_output=True, text=True, timeout=300)

        if not (_wt and os.path.isdir(_wt)):
            _wt = ""
            # 每次用**唯一**路径：避免上一轮被中断后留下的 locked 注册挡住本轮。
            # （踩过：run_all 清理 test/tmp 删掉目录，但 .git/worktrees 里的注册还在，
            #  下一轮 worktree add 直接报 "already registered"）
            _tmp_wt = os.path.join(PLUGIN, "test", "tmp",
                                   "geom-baseline-%d" % os.getpid())
            shutil.rmtree(_tmp_wt, ignore_errors=True)
            _git_wt("prune")
            _mk = _git_wt("add", "--detach", "--force", _tmp_wt, "HEAD~1")
            if _mk.returncode == 0 and os.path.isdir(_tmp_wt):
                _wt = _tmp_wt
            else:
                raise RuntimeError(
                    "无法建立 git 基线 worktree（设 GEOM_DIFF_BASELINE_WT "
                    "指向旧版本 checkout）：%s"
                    % ((_mk.stderr or _mk.stdout or "").strip()[-200:],))
        _oj = os.path.join(RENDER_DIR, "geom-diff-smoke.json")
        _gd.main(["--old", _wt, "--new", RENDER_DIR, "--out", _oj])
        _ok = _gd.validate(_oj)
        _bad = json.load(open(_oj, encoding="utf-8"))
        _bad["baseline_commit"] = "deadbee"
        _bj = os.path.join(RENDER_DIR, "geom-diff-bad.json")
        with open(_bj, "w", encoding="utf-8") as _fh:
            json.dump(_bad, _fh)
        _rb = _gd.validate(_bj)
        check("MUT-BASELINE 改错 baseline_commit → 门红",
              _ok["ok"] and not _rb["ok"]
              and any("baseline_commit" in e for e in _rb["errors"]),
              str(_rb["errors"][:2]))
    except Exception as _exc:                       # noqa: BLE001
        check("MUT-BASELINE 改错 baseline_commit → 门红", False,
              str(_exc)[:120])
    finally:
        # 用完即清：否则 test/tmp 被 run_all 清掉后，.git/worktrees 里留下
        # locked 的僵尸注册，下一轮 worktree add 会直接失败。
        if _tmp_wt:
            _git_wt("remove", "--force", _tmp_wt)
            _git_wt("prune")


def check_power_ports():
    """sidecar power_ports 全量存在；任何标注不得与端口字形相交（I33 依赖）。"""
    import glob
    import json
    _exp_path = os.path.join(HERE, "power_port_expected.json")
    _exp = (json.load(open(_exp_path, encoding="utf-8")) or
            {}).get("figures") if os.path.isfile(_exp_path) else {}
    n, missing, overlaps, bad_exp = 0, [], 0, []
    for f in glob.glob(os.path.join(FALLBACK_DIR, "*.geom.json")):
        cid = os.path.basename(f).split(".")[0]
        try:
            d = json.load(open(f, encoding="utf-8"))
        except Exception:
            continue
        n += 1
        if "power_ports" not in d:
            missing.append(cid)
            continue
        pps = d.get("power_ports") or []
        _e = (_exp.get(cid) or {}).get("expected")
        _pe = d.get("power_ports_expected")
        if _e is None or _pe != _e or len(pps) != _e:
            bad_exp.append("%s:spec=%s/expected=%s/len=%s"
                           % (cid, _e, _pe, len(pps)))
        for lb in d.get("labels") or []:
            a = lb.get("rect")
            if not a:
                continue
            for pp in pps:
                b = pp.get("rect")
                if not b:
                    continue
                ox = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
                oy = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
                if ox > 0 and oy > 0:
                    overlaps += 1
    check("sidecar power_ports 全量存在", n >= 34 and not missing,
          "n=%d missing=%s" % (n, missing[:5]))
    check("power_ports 三方等值（spec 表/expected/len）", not bad_exp,
          str(bad_exp[:5]))
    check("标注 × power_ports 墨迹相交=0", overlaps == 0, "overlaps=%d" % overlaps)
    _bad_meta = [k for k, v in (_exp or {}).items()
                 if not str((v or {}).get("derived_from") or "").strip()]
    check("power_port_expected 每条带 derived_from（R10）", not _bad_meta,
          str(_bad_meta[:5]))
    # R1：mpl 非空路径真渲一张（G1），证明不是只对 F3 的空数组成立
    try:
        import schematic_specs as _sp
        import schematic_grid as _grid
        import schematic_v2 as _v2
        _s = dict(_sp.GOLDEN["G1"])
        _s["engine"] = "v2"
        _out = os.path.join(RENDER_DIR, "_a2_mpl_G1.png")
        os.makedirs(RENDER_DIR, exist_ok=True)
        _el = _v2.parse_netlist(_s)
        _dr = _grid.embed(_el, _s)
        _s["backend"] = "mpl"
        _s["out"] = _out
        _v2.render(_s, drawing=_dr)
        _md = json.load(open(_out[:-4] + ".geom.json", encoding="utf-8"))
        _me = _md.get("power_ports_expected")
        _ml = len(_md.get("power_ports") or [])
        check("mpl power_ports 非空且 len==expected",
              int(_me or 0) >= 1 and _ml == _me,
              "expected=%s len=%s" % (_me, _ml))
        # v1.15.0 B1（D-003）：两后端 bodies 契约一致——port 条目只进
        # port_glyph_boxes，bodies 只放器件/块/门；与 circuitikz G1 对账。
        _mb = _md.get("bodies") or []
        _mport = sum(1 for _b in _mb
                     if isinstance(_b, dict) and str(_b.get("kind")) == "port")
        _mpgb = len(_md.get("port_glyph_boxes") or [])
        _mpp = len(_md.get("power_ports") or [])
        _cp = os.path.join(FALLBACK_DIR, "G1.geom.json")
        _cd = (json.load(open(_cp, encoding="utf-8"))
               if os.path.isfile(_cp) else {})
        _cb = _cd.get("bodies") or []
        check("B1 mpl bodies 无 port 条目（与 circuitikz 同契约）",
              _mport == 0, "mpl port_in_bodies=%d" % _mport)
        check("B1 mpl/circuitikz bodies 数一致（器件/块/门）",
              len(_mb) == len(_cb) and len(_cb) > 0,
              "mpl=%d circuitikz=%d" % (len(_mb), len(_cb)))
        check("B1 mpl port_glyph_boxes 与 power_ports 同源",
              _mpgb == _mpp and _mpp >= 1,
              "pgb=%d pp=%d" % (_mpgb, _mpp))
    except Exception as _exc:                       # noqa: BLE001
        check("mpl power_ports 非空且 len==expected", False,
              str(_exc)[:120])


    # ---- v1.14.1 S9+（lead I34）：像素级标注贯穿的变异 ----
    p2 = os.path.join(SIDE_DIR, "G2.geom.json")
    if os.path.isfile(p2):
        try:
            from PIL import Image, ImageDraw
            import sch_render_golden as _rg
            _d2 = json.load(open(p2, encoding="utf-8"))
            _png2 = p2.replace(".geom.json", ".png")
            _lab = next((l for l in _d2.get("labels") or []
                         if l.get("text") == "$C_{1}$"), None)
            _p0, _p1 = _d2.get("ink_bbox_pt") or [], _d2.get("ink_bbox_px") or []
            if _lab and os.path.isfile(_png2) and len(_p0) == 4 and len(_p1) == 4:
                _sx, _sy = _p1[2] / _p0[2], _p1[3] / _p0[3]
                _cx = int(round(_p1[0] + (_lab["rect"][0]
                                          + _lab["rect"][2] / 2 - _p0[0]) * _sx))
                _y0 = int(round(_p1[1] + (_lab["rect"][1] - _p0[1]) * _sy))
                _y1 = int(round(_y0 + _lab["rect"][3] * _sy))
                _im = Image.open(_png2).convert("L")
                ImageDraw.Draw(_im).line([(_cx, _y0), (_cx, _y1)],
                                         fill=0, width=3)
                _tmp = os.path.join(RENDER_DIR, "G2_mut_i34a.png")
                os.makedirs(RENDER_DIR, exist_ok=True)
                _im.save(_tmp)
                _hit = A.ink_over_label(_d2, _tmp)
                _named = any(h["owner"] == "C1" and h["col_px"] >= 3
                             for h in (_hit or {}).get("hits") or [])
                check("MUT-I34a 导线压字 → I34 红并点名 C1", _named,
                      str((_hit or {}).get("hits", [])[:2]))
                # 负对照：空白区同样注入 3px 线 → 不红
                _im2 = Image.open(_png2).convert("L")
                _W, _H = _im2.size
                ImageDraw.Draw(_im2).line([(_W - 6, _H - 30),
                                           (_W - 6, _H - 12)], fill=0, width=3)
                _tmp2 = os.path.join(RENDER_DIR, "G2_mut_i34a_neg.png")
                _im2.save(_tmp2)
                _hit2 = A.ink_over_label(_d2, _tmp2)
                check("MUT-I34a 负对照（空白区线不红）",
                      not (_hit2 or {}).get("hits"),
                      str((_hit2 or {}).get("hits", [])[:2]))
            else:
                check("MUT-I34a 导线压字 → I34 红并点名 C1", False,
                      "缺 G2 $C_1$ 标签/PNG")
        except Exception as _exc:                   # noqa: BLE001
            check("MUT-I34a 导线压字 → I34 红并点名 C1", False,
                  str(_exc)[:120])

        # MUT-I34b：关闭标注让位 → G1 的 V_in 回压电容 → I34 必红点名
        _old_lab = os.environ.get("SCHEMATIC_MUT_LABEL_INK")
        _old_dir = None
        try:
            import sch_render_golden as _rg
            _old_dir = _rg.OUT_DIR
            _rg.OUT_DIR = RENDER_DIR
            os.environ["SCHEMATIC_MUT_LABEL_INK"] = "keep"
            _rg.render_one("G1")
        finally:
            try:
                _rg.OUT_DIR = _old_dir
            except Exception:
                pass
            if _old_lab is None:
                os.environ.pop("SCHEMATIC_MUT_LABEL_INK", None)
            else:
                os.environ["SCHEMATIC_MUT_LABEL_INK"] = _old_lab
        _pg = os.path.join(RENDER_DIR, "G1.geom.json")
        try:
            _dg = json.load(open(_pg, encoding="utf-8"))
            _hg = A.ink_over_label(_dg, _pg.replace(".geom.json", ".png"))
            _named_g = any(h["owner"] == "Vin"
                           for h in (_hg or {}).get("hits") or [])
            check("MUT-I34b V_in 强制压电容 → I34 红并点名 Vin", _named_g,
                  str((_hg or {}).get("hits", [])[:2]))
        except Exception as _exc:                   # noqa: BLE001
            check("MUT-I34b V_in 强制压电容 → I34 红并点名 Vin", False,
                  str(_exc)[:120])
    else:
        check("MUT-I34a 导线压字 → I34 红并点名 C1", False, "缺 G2 侧车")


def _norm_label(text):
    t = str(text or "")
    t = t.replace("\\Sigma", "Σ").replace("\\pm", "±").replace("\\mp", "∓")
    for ch in ("$", "{", "}", "\\"):
        t = t.replace(ch, "")
    t = t.replace("mathrm", "").replace("mathit", "")
    return "".join(t.split()).lower()


def _label_set(d):
    return {(str(lb.get("owner")), str(lb.get("kind")),
             _norm_label(lb.get("text")))
            for lb in d.get("labels") or []}


def _parity_diff(cside, mside):
    a, b = _label_set(cside), _label_set(mside)
    return sorted(a - b), sorted(b - a)


def _render_backend(cid, backend, outdir):
    import schematic_specs as _sp
    spec = dict(_sp.GOLDEN[cid])
    spec["engine"] = "v2"
    spec["backend"] = backend
    spec["out"] = os.path.join(outdir, "%s_%s.png" % (cid, backend))
    if backend == "mpl":
        import schematic_v2 as _v2
        _v2.render(spec)
    else:
        import schematic_tikz as _tz
        _tz.render(spec)
    return json.load(open(spec["out"][:-4] + ".geom.json", encoding="utf-8"))


def check_label_parity():
    """A3：F1/F3/L4 两后端 labels 三元组集合一致，差异只能进 allowlist。"""
    _al_path = os.path.join(HERE, "label_parity_allowlist.json")
    _al = []
    if os.path.isfile(_al_path):
        _al = (json.load(open(_al_path, encoding="utf-8")) or {}).get(
            "entries") or []
    _od = os.path.join(RENDER_DIR, "parity")
    os.makedirs(_od, exist_ok=True)
    problems, notes, skipped = [], [], []
    for cid in ("F1", "F3", "L4"):
        side = {}
        for be in ("circuitikz", "mpl"):
            try:
                side[be] = _render_backend(cid, be, _od)
            except Exception as exc:                # noqa: BLE001
                side[be] = None
                if cid == "F3":
                    skipped.append("F3: backend_unavailable (%s: %s)"
                                   % (be, str(exc)[:80]))
                else:
                    problems.append("%s/%s unavailable: %s"
                                    % (cid, be, str(exc)[:100]))
        if not side.get("circuitikz") or not side.get("mpl"):
            continue
        only_c, only_m = _parity_diff(side["circuitikz"], side["mpl"])
        _alw = 0
        for _side, items in (("circuitikz", only_c), ("mpl", only_m)):
            for it in items:
                ok = False
                for e in _al:
                    if str(e.get("id")) != cid or str(e.get("side")) != _side:
                        continue
                    if e.get("owner") and str(e.get("owner")) != it[0]:
                        continue
                    if e.get("kind") and str(e.get("kind")) != it[1]:
                        continue
                    if e.get("text") and _norm_label(e.get("text")) != it[2]:
                        continue
                    ok = True
                    break
                if ok:
                    _alw += 1
                else:
                    problems.append("%s/%s %s" % (cid, _side, it))
        notes.append("%s C=%d M=%d diff=%d/%d allowed=%d"
                     % (cid, len(_label_set(side["circuitikz"])),
                        len(_label_set(side["mpl"])), len(only_c),
                        len(only_m), _alw))
    for s in skipped:
        print("     " + s)
    check("A3 labels 三键集合 parity（allowlist 外=0）", not problems,
          " | ".join(notes + problems[:4]))
    if skipped:
        print("     A3 未覆盖：F3 跨后端 parity 不在 v1.15.0 范围（mpl-only 图族）")


def check_bodies():
    """B1/B2：bodies 三类计数对 spec 期望；port_glyph_boxes 与 power_ports 同源。"""
    import glob
    import schematic_specs as _sp
    _exp_path = os.path.join(HERE, "power_port_expected.json")
    _exp = (json.load(open(_exp_path, encoding="utf-8")) or {}).get(
        "figures", {}) if os.path.isfile(_exp_path) else {}
    _GATES = {"AND", "NAND", "OR", "NOR", "XOR", "XNOR", "NOT", "BUFFER",
              "TRI", "DFF", "COUNTER", "MUX"}
    _BLOCKS = {"BLOCK", "SUM", "IC", "E", "F", "H"}
    bad, rows, gaps = [], [], []
    n = 0
    for f in glob.glob(os.path.join(FALLBACK_DIR, "*.geom.json")):
        cid = os.path.basename(f).split(".")[0]
        d = json.load(open(f, encoding="utf-8"))
        n += 1
        spec = dict(_sp.GOLDEN.get(cid) or {})
        nl = spec.get("netlist") or []
        e_gate = sum(1 for e in nl if str(e.get("type", "")).upper() in _GATES)
        e_block = sum(1 for e in nl if str(e.get("type", "")).upper() in _BLOCKS)
        e_port = int((_exp.get(cid) or {}).get("expected") or 0)
        cnt = {"port": 0, "block": 0, "gate": 0}
        for b in d.get("bodies") or []:
            if isinstance(b, dict) and str(b.get("kind")) in cnt:
                cnt[str(b.get("kind"))] += 1
        # 冻结尺 I2 仍把 bodies 全量当器件本体；circuitikz 的 port 条目改由
        # port_glyph_boxes 提供（B2 同源），计数时取二者中非零者。
        if not cnt["port"]:
            cnt["port"] = len(d.get("port_glyph_boxes") or [])
        rows.append("%s p%d/%d b%d/%d g%d/%d"
                    % (cid, cnt["port"], e_port, cnt["block"], e_block,
                       cnt["gate"], e_gate))
        if (cnt["port"], cnt["block"], cnt["gate"]) != (e_port, e_block,
                                                        e_gate):
            bad.append("%s actual=%s expected=%s"
                       % (cid, cnt, {"port": e_port, "block": e_block,
                                     "gate": e_gate}))
        pgb = d.get("port_glyph_boxes") or []
        pps = d.get("power_ports") or []
        if len(pgb) != len(pps):
            gaps.append("%s len %d/%d" % (cid, len(pgb), len(pps)))
        else:
            for a, b in zip(pgb, pps):
                ra, rb = a.get("rect"), b.get("rect")
                if not ra or not rb:
                    gaps.append("%s missing rect" % cid)
                    break
                if max(abs(float(ra[i]) - float(rb[i])) for i in range(4)) > 1.0:
                    gaps.append("%s delta>1pt" % cid)
                    break
    check("B1 bodies 三类计数 == spec 期望（42 张）", n >= 34 and not bad,
          " | ".join(bad[:4]))
    check("B2 port_glyph_boxes 与 power_ports 同源（≤1pt）", not gaps,
          str(gaps[:4]))
    print("     B1 期望表：%s" % " | ".join(rows[:6]))


def check_i34_all():
    """34 张全量 I34（像素级标注贯穿）——lead 新尺 3fd67409 的本体侧镜像。"""
    import glob
    import json
    n, hits, skips = 0, [], []
    for f in glob.glob(os.path.join(FALLBACK_DIR, "*.geom.json")):
        cid = os.path.basename(f).split(".")[0]
        try:
            d = json.load(open(f, encoding="utf-8"))
        except Exception:
            continue
        r = A.ink_over_label(d, f.replace(".geom.json", ".png"))
        if r is None:
            continue
        n += 1
        for h in r["hits"]:
            hits.append((cid, h))
        if r.get("skipped"):
            skips.append(cid)
    check("34 张 I34 ink-over-label=0", n >= 34 and not hits,
          "; ".join("%s %s[%s]列%dpx"
                    % (c, h["text"], h["owner"], h["col_px"])
                    for c, h in hits[:3]) or "n=%d" % n)
    if skips:
        print("     I34 块内符号排除：%s" % ", ".join(sorted(skips)))


def main(argv):
    do_render = "--render" in argv
    run_gates(IDS, do_render)
    check_fold_scope()
    check_power_ports()
    check_bodies()
    check_label_parity()
    check_i34_all()
    if "--mutations" in argv:
        print("== 变异（门必须有牙）==")
        mutations()
    print("\n%d checks, %d failures" % (CHECKS, len(FAILS)))
    for f in FAILS:
        print("  FAIL: %s" % f)
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
