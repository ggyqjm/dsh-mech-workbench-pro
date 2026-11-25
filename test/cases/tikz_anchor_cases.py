#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""v1.14.0 S5.1：锚点门——`scripts/symbols_anchors.json` vs circuitikz 真锚点。

    python test/cases/tikz_anchor_cases.py

判据（全部写死，不许放宽）：
  1 probe 同步：JSON.probe_sha256 == 用 tools/measure_anchors.build_probe_tex()
    现生成的 tex sha（JSON 由旧探针生成 → 红，要求重跑测量工具）；
  2 真编译：tectonic 真编译该 tex，解析 `ANCHOR/FLIP` 行；
  3 逐值比对：六型（npn/pnp/nmos/pmos/njfet/pjfet）× 原生/翻转 + 运放
    in1/in2/out，JSON 值 vs 实测，容差 0.01pt；
  4 翻转事实：yscale=-1 必须是 (x, -y)；
  5 payload 自校验：anchors_sha256 与重算值一致（JSON 被手改必红）。

为什么不再读 tools/anchor_probe.tex：那份探针没设 `bipoles/length=1cm`，
量的是 circuitikz 默认 1.4cm 字形——比 emit_tikz 实际发射的字形大 1.4 倍，
是 v1.13.0 表（G −0.98 / D,S 0.7701）漂在脚外的根因。探针口径必须与
发射口径同源（1cm），否则门在测一个不存在的形状。
"""
import hashlib
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, os.path.join(ROOT, "tools"))

import measure_anchors as ma  # noqa: E402

TOL_PT = 0.01


def _sha(payload):
    blob = json.dumps(payload, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def main():
    tex = ma.build_probe_tex()
    out, _version = ma._compile(tex)
    rows = ma.parse(out)
    with open(ma.ANCHOR_JSON, "r", encoding="utf-8") as fh:
        data = json.load(fh)

    problems = []
    probe_sha = hashlib.sha256(tex.encode("utf-8")).hexdigest()
    if data.get("probe_sha256") != probe_sha:
        problems.append("JSON.probe_sha256=%r ≠ 现探针 %s——JSON 由旧探针生成，"
                        "请重跑 tools/measure_anchors.py"
                        % (data.get("probe_sha256"), probe_sha))
    payload = dict(data)
    claimed = payload.pop("anchors_sha256", None)
    if claimed != _sha(payload):
        problems.append("JSON.anchors_sha256 与重算不一致（JSON 被手改或损坏）")

    shapes = data.get("shapes") or {}
    checked = 0
    for key, _shape, pins, _flip in ma.SHAPES:
        entry = shapes.get(key)
        if not entry:
            problems.append("JSON 缺形状 %r" % key)
            continue
        for pin_name, _anchor in pins:
            vals = entry.get(pin_name) or {}
            for tag, row_key in (("native", "ANCHOR"), ("flip", "FLIP")):
                want = vals.get(tag)
                got = rows.get((row_key, key, pin_name))
                if want is None:
                    problems.append("JSON 缺 %s.%s.%s" % (key, pin_name, tag))
                    continue
                if got is None:
                    problems.append("探针没输出 %s.%s.%s"
                                    % (row_key, key, pin_name))
                    continue
                wpt = (want[0] * ma.CM_TO_PT, want[1] * ma.CM_TO_PT)
                if (abs(got[0] - wpt[0]) > TOL_PT
                        or abs(got[1] - wpt[1]) > TOL_PT):
                    problems.append(
                        "%s.%s.%s JSON (%.4f,%.4f)pt / 实测 (%.4f,%.4f)pt"
                        % (key, pin_name, tag, wpt[0], wpt[1], got[0], got[1]))
                checked += 1
            nat = vals.get("native")
            flp = vals.get("flip")
            if nat and flp and (abs(flp[0] - nat[0]) > 0.02 / ma.CM_TO_PT
                                or abs(flp[1] + nat[1]) > 0.01 / ma.CM_TO_PT):
                problems.append("%s.%s flip %r 不是 (x,-y)（native=%r）"
                                % (key, pin_name, flp, nat))
    op = shapes.get("op amp") or {}
    for pin_name, _anchor in ma.OPAMP[1]:
        vals = op.get(pin_name) or {}
        want = vals.get("native")
        got = rows.get(("ANCHOR", "opamp", pin_name))
        if want is None or got is None:
            problems.append("运放 %s 缺 JSON 或实测" % pin_name)
            continue
        wpt = (want[0] * ma.CM_TO_PT, want[1] * ma.CM_TO_PT)
        if abs(got[0] - wpt[0]) > TOL_PT or abs(got[1] - wpt[1]) > TOL_PT:
            problems.append("op amp.%s JSON (%.4f,%.4f)pt / 实测 (%.4f,%.4f)pt"
                            % (pin_name, wpt[0], wpt[1], got[0], got[1]))
        checked += 1

    if problems:
        print("== ANCHOR GATE: FAIL ==")
        for p in problems:
            print("  -", p)
        return 1
    print("== ANCHOR GATE: PASS（%d 项，容差 %.2fpt，probe %s）=="
          % (checked, TOL_PT, probe_sha[:12]))
    for key in sorted(shapes):
        print("  %-7s %s" % (key, {k: v["native"] for k, v in shapes[key].items()}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
