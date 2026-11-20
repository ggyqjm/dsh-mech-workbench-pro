# -*- coding: utf-8 -*-
"""v1.11.0 M7：模电模板库（首批 2 个）——展开/可读拒答/几何稳定/出图。

判据（任务书 §2 M7）：
  * `template-spec-opaque`：展开后必须能反查 template id + 全部 params；
  * `template-geometry-stable`：同模板换参数（VCC 5→15、RC 1k→10k…），
    拓扑与元件相对位置不变（逐点 <1e-9 格；页面只允许文字长度引起的微调）；
  * `template-coverage`：每个模板出 1 张图，渲染 + 预言机 + 电气 全绿；
  * 缺参数必须可读拒答并点名缺哪个（MUT-G17 的前置）。

用法：python test/cases/template_cases.py
"""

import json
import os
import subprocess
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.dirname(os.path.dirname(HERE))
for _p in (os.path.join(PLUGIN, "scripts"), os.path.join(PLUGIN, "tools"), HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

OUT_DIR = os.path.join(HERE, "..", "out", "templates")
CHECKS = 0
FAILURES = []


def check(name, ok, note=""):
    global CHECKS
    CHECKS += 1
    if not ok:
        FAILURES.append(name)
    print("%-4s %-62s %s" % ("PASS" if ok else "FAIL", name, str(note)[:120]))


CASES = {
    "ce_divider_bias": (
        {"VCC": 12, "RB1": "47k", "RB2": "10k", "RC": "3.3k", "RE": "1k",
         "RL": "10k", "C1": "10u", "C2": "10u"},
        {"VCC": 15, "RB1": "100k", "RB2": "22k", "RC": "10k", "RE": "2k",
         "RL": "4.7k", "C1": "4.7u", "C2": "4.7u"},
    ),
    "inverting_amp": (
        {"VIN": 1, "R1": "1k", "RF": "10k", "RL": "2k"},
        {"VIN": 5, "R1": "2.2k", "RF": "22k", "RL": "4.7k"},
    ),
}


def expand(tid, params):
    import schematic_templates
    return schematic_templates.expand({"template": tid, "params": params,
                                       "out": "unused.png"})


def geometry(spec):
    import schematic_v2 as v2
    import schematic_grid as grid
    elements = v2.parse_netlist(spec)
    drawing = grid.embed(elements, spec, pitch=2.0)
    nodes = {str(k): tuple(round(float(v), 9) for v in pos)
             for k, pos in drawing["nodes"].items()}
    bodies = {}
    for dev in drawing.get("devices", []):
        bodies[dev["name"]] = (tuple(dev.get("body_rect") or ()),
                               tuple(tuple(p) for p in dev.get("pins") or ()))
    return nodes, bodies


def render(spec, name):
    import schematic_tikz
    spec = dict(spec)
    spec["out"] = os.path.join(OUT_DIR, name + ".png")
    os.makedirs(OUT_DIR, exist_ok=True)
    return schematic_tikz.render(spec), spec


def run_oracle(spec, out_png):
    spec_path = os.path.join(OUT_DIR, os.path.basename(out_png) + ".spec.json")
    with open(spec_path, "w", encoding="utf-8") as fh:
        json.dump(spec, fh, ensure_ascii=False, indent=1)
    proc = subprocess.run(
        [sys.executable, os.path.join(PLUGIN, "tools", "schematic_oracle.py"),
         "--svg", out_png[:-4] + ".svg", "--spec", spec_path],
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    try:
        return json.loads(proc.stdout or "{}")
    except Exception:
        return {"ok": False, "raw": (proc.stdout or "")[:200]}


def main():
    import schematic_templates
    tmpls = {t["id"] for t in schematic_templates.list_templates()}
    check("模板库注册 2 个（ce_divider_bias / inverting_amp）",
          {"ce_divider_bias", "inverting_amp"} <= tmpls, "、".join(sorted(tmpls)))

    for tid, (pa, pb) in CASES.items():
        print("== 模板 %s ==" % tid)
        a = expand(tid, pa)
        b = expand(tid, pb)

        # ---- template-spec-opaque ----
        info = schematic_templates.info(a) or {}
        echoed = {k: str(v) for k, v in (info.get("params") or {}).items()}
        want = {k: str(v) for k, v in pa.items()}
        check("%s 反查 id + params" % tid,
              info.get("id") == tid
              and all(echoed.get(k) == v for k, v in want.items()),
              "%s %s" % (info.get("id"), echoed))
        # 参数确实落到 netlist（不是只回显）
        by_name = {e["name"]: str(e.get("value")) for e in a["netlist"]
                   if e.get("value") is not None}
        first_name, first_val = (("RC", "3.3k") if tid == "ce_divider_bias"
                                 else ("R1", "1k"))
        check("%s 参数进入 netlist" % tid,
              by_name.get(first_name) == first_val,
              "%s=%s" % (first_name, by_name.get(first_name)))

        # ---- template-geometry-stable ----
        na, ba = geometry(a)
        nb, bb = geometry(b)
        same_nodes = na == nb
        same_bodies = ba == bb
        check("%s 换参数后节点坐标逐点相等" % tid, same_nodes,
              "%d 节点" % len(na))
        check("%s 换参数后元件几何逐点相等" % tid, same_bodies,
              "%d 元件" % len(ba))

        # ---- template-coverage：出图 + 预言机 + 电气 ----
        ra, spec_a = render(a, tid + "_a")
        rb, spec_b = render(b, tid + "_b")
        check("%s 参数组 A 出图" % tid, bool(ra.get("ok")),
              str(ra.get("error") or ra.get("page_cm"))[:110])
        check("%s 参数组 B 出图" % tid, bool(rb.get("ok")),
              str(rb.get("error") or rb.get("page_cm"))[:110])
        check("%s layout=template:%s" % (tid, tid),
              (ra.get("data") or {}).get("layout") == "template:" + tid,
              str((ra.get("data") or {}).get("layout")))
        import netlist_erc
        elec = netlist_erc.electrical_field(a)
        check("%s 电气 ok" % tid, bool(elec.get("ok")),
              json.dumps(elec.get("findings") or [], ensure_ascii=False)[:100])
        ora = run_oracle(a, spec_a["out"])
        orb = run_oracle(b, spec_b["out"])
        check("%s 预言机 A ok" % tid, bool(ora.get("ok")),
              json.dumps(ora, ensure_ascii=False)[:110])
        check("%s 预言机 B ok" % tid, bool(orb.get("ok")),
              json.dumps(orb, ensure_ascii=False)[:110])

    # ---- MUT-G17 前置：缺参数必须可读拒答并点名 ----
    try:
        expand("ce_divider_bias", {"VCC": 12})
        check("缺参数拒答", False, "未抛错")
    except schematic_templates.TemplateError as exc:
        check("缺参数拒答并点名", exc.code == "missing_params"
              and "RB1" in (exc.patch or {}).get("missing", []),
              "%s / %s" % (exc.code, exc.patch))
    try:
        expand("ce_divider_bias", {"NOPE": 1})
        check("未知参数拒答", False, "未抛错")
    except schematic_templates.TemplateError as exc:
        check("未知参数拒答", exc.code == "unknown_params", exc.code)

    print("\n%d checks, %d failures" % (CHECKS, len(FAILURES)))
    if FAILURES:
        for f in FAILURES:
            print("  FAIL: %s" % f)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
