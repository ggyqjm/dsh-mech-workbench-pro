# -*- coding: utf-8 -*-
"""v1.7.2 T2 门 A'：oracle 变异自证 MUT-O1/O2——证明"预言机 42/42"不是
放软的尺子量出来的（任务书 §2.3：两个变异都要红在 oracle 上，不许只在
lint 上红）。

MUT-O1（删一枚器件的一条引线）：
  删掉一张已绿图里"唯一接入"的器件引线（该引脚仅一条导线触及）→
  该引脚悬空 → oracle 必须红且 kind ∈ {open, floating}（开路类），detail
  点名该器件（"%s 的引脚 %s 悬空"或"节点 %s 的引脚分布在…"）。

MUT-O2（把两条不同网络的导线并到一点）：在两枚不同网的器件引脚间加一条
桥线（并到一点）→ 两网进同一走线分量 → oracle 必须判 short 且 detail
点名两节点（"节点 A 与节点 B 被导线短接（同一走线分量）"）。

链路与产品一致：grid.embed(pitch=2) → emit_tikz → compile_tex →
tikz_sidecar.build_sidecar → oracle.compare。每条变异先断言基线绿
（基线不绿 = 靶子无效，不算通过）。报告由 stdout 输出（run_all 捕获）。
"""
import math
import os
import sys

if sys.stdout is not None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, os.pardir, os.pardir))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, os.path.join(ROOT, "tools"))

import schematic_specs as specs            # noqa: E402
import schematic_v2 as v2                  # noqa: E402
import schematic_grid as grid              # noqa: E402
import schematic_oracle as oracle          # noqa: E402
from tikz_emit import emit_tikz            # noqa: E402
from tikz_toolchain import compile_tex     # noqa: E402
import tikz_sidecar                        # noqa: E402

CASES = ["G1", "G9", "G13", "G17", "L2"]
PASS, FAIL = "PASS", "FAIL"
_results = []


def check(name, ok, detail=""):
    _results.append((name, bool(ok), detail))
    print("[%s] %-52s %s" % (PASS if ok else FAIL, name, detail))
    return bool(ok)


def build(item_id):
    spec = dict(specs.GOLDEN[item_id])
    elements = v2.parse_netlist(spec)
    n_diodes = sum(1 for e in elements if str(e["type"]).upper().startswith("D"))
    pure2 = all(len(e.get("nodes") or []) == 2 and not e.get("pins")
                for e in elements)
    bs = "diamond" if (pure2 and n_diodes >= 4) in (False,) else None
    drawing = grid.embed(elements, spec, pitch=2.0, bridge_style=bs)
    return spec, elements, drawing


def oracle_of(drawing, spec, stem):
    spec2 = dict(spec)
    spec2["out"] = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                os.pardir, os.pardir, "out", "oracle-mutations",
                                stem + ".png")
    tex = emit_tikz(drawing, spec2)
    target = float(spec.get("size_cm") or 9.0)
    info = compile_tex(tex, stem, target)
    svg_data = oracle.parse_svg(info["svg"])
    sidecar, note = tikz_sidecar.build_sidecar(
        drawing, tikz_sidecar.parse_tex(tex), svg_data, info["scale"])
    if sidecar is None:
        return {"ok": False, "hmm": True,
                "mismatch": [{"kind": "calib", "detail": note}]}
    return oracle.compare(spec, svg_data, sidecar)


def wire_endpoints(drawing):
    """导线端点 → 触及该端点的 (wire_idx, net, owner) 列表。"""
    m = {}
    for wi, (pts, net, owner) in enumerate(drawing["wires"]):
        for ei in (0, len(pts) - 1):
            key = (round(pts[ei][0], 3), round(pts[ei][1], 3))
            m.setdefault(key, []).append((wi, net, owner))
    return m


def run_o1():
    """MUT-O1：删一枚器件的唯一接入引线 → oracle 开路类红 + 点名器件。"""
    for item_id in CASES:
        spec, elements, drawing = build(item_id)
        base = oracle_of(drawing, spec, item_id + "-o1-base")
        if not base.get("ok"):
            check("MUT-O1 基线 %s 为绿" % item_id, False,
                  "基线不绿，靶子无效：%s" % (base.get("mismatch") or [{}])[:1])
            continue
        pwm = wire_endpoints(drawing)
        target = None
        for dev in drawing["devices"]:
            for idx, q in enumerate(dev["pins"]):
                node = dev["a_node"] if idx == 0 else dev["b_node"]
                ppt = (round(q[0], 3), round(q[1], 3))
                ends = pwm.get(ppt, [])
                if len(ends) == 1:
                    target = (dev["name"], node, str(idx + 1), ends[0][0])
                    break
            if target:
                break
        if not target:
            check("MUT-O1 前提 %s" % item_id, False, "没有唯一接入引脚的器件")
            continue
        name, node, pin, wi = target
        before = list(drawing["wires"])
        del drawing["wires"][wi]
        out = oracle_of(drawing, spec, item_id + "-o1-mut")
        drawing["wires"] = before
        kinds = [m.get("kind") for m in out.get("mismatch") or []]
        details = "；".join(m.get("detail", "") for m in out.get("mismatch") or [])
        named = name in details or str(node) in details
        check("MUT-O1 %s：删 %s 的引脚 %s（net=%s）→ oracle 红且开路类点名"
              % (item_id, name, pin, node),
              out.get("ok") is False and any(k in ("open", "floating")
                                             for k in kinds) and named,
              ("kinds=%s；首条=%s" % (kinds,
                                     (out.get("mismatch") or [{}])[0].get("detail", "")))[:110])
        return
    check("MUT-O1 前提", False, "候选图均无可删引线")


def run_o2():
    """MUT-O2：两枚不同网器件引脚间加桥线（并到一点）→ short 点名两节点。"""
    for item_id in CASES:
        spec, elements, drawing = build(item_id)
        base = oracle_of(drawing, spec, item_id + "-o2-base")
        if not base.get("ok"):
            check("MUT-O2 基线 %s 为绿" % item_id, False,
                  "基线不绿，靶子无效：%s" % (base.get("mismatch") or [{}])[:1])
            continue
        pins = []
        for dev in drawing["devices"]:
            for idx, q in enumerate(dev["pins"]):
                node = dev["a_node"] if idx == 0 else dev["b_node"]
                pins.append(((q[0], q[1]), dev["name"], node, str(idx + 1)))
        pick = None
        for i, (pa, na, nodea, pina) in enumerate(pins):
            for pb, nb, nodeb, pinb in pins[i + 1:]:
                # 必须跨网且跨器件：同一器件两端的桥线与本体贯穿线重合，
                # 会被字形盒当笔画吞掉（MUT-O2 靶子失效）。
                if nodea != nodeb and na != nb and pa != pb:
                    pick = (pa, na, nodea, pina, pb, nb, nodeb, pinb)
                    break
            if pick:
                break
        if not pick:
            check("MUT-O2 前提 %s" % item_id, False, "没有跨网引脚对")
            continue
        pa, na, nodea, pina, pb, nb, nodeb, pinb = pick
        before = list(drawing["wires"])
        # 出版通道禁止斜线（emit_tikz 的 _assert_wire_runs_orthogonal 会先抛），
        # 变异桥也必须是正交折线：L 形在目标引脚处并到一点。
        drawing["wires"].append(
            ([pa, (pb[0], pa[1]), pb], "MUT-O2", "mut-o2"))
        out = oracle_of(drawing, spec, item_id + "-o2-mut")
        drawing["wires"] = before
        shorts = [m for m in out.get("mismatch") or [] if m.get("kind") == "short"]
        named = any(str(min(nodea, nodeb)) in m.get("detail", "")
                    and str(max(nodea, nodeb)) in m.get("detail", "")
                    for m in shorts)
        check("MUT-O2 %s：%s.%s(net=%s) 并到 %s.%s(net=%s) → short 点名两节点"
              % (item_id, na, pina, nodea, nb, pinb, nodeb),
              out.get("ok") is False and shorts and named,
              "short 详情=%s" % [m.get("detail", "")[:80] for m in shorts[:2]])
        return
    check("MUT-O2 前提", False, "候选图均无跨网引脚对")


def main():
    run_o1()
    run_o2()
    failed = [r for r in _results if not r[1]]
    print("== TOTAL: %s ==" % (PASS if not failed else FAIL))
    for name, _ok, detail in failed:
        print("  未过：%s :: %s" % (name, detail))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
