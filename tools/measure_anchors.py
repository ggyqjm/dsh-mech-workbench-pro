#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""S5.1：真编译 `\\pgfpointanchor` 量 circuitikz 字形锚点 → scripts/symbols_anchors.json。

    python tools/measure_anchors.py            # 重测并写 JSON（值变了就改文件）
    python tools/measure_anchors.py --check    # 只测不写；与现有 JSON 不一致则退出 1

为什么要有这个工具（v1.14.0 S5.1）：
  * `schematic_symbols.TIKZ_ANCHORS / OPAMP_ANCHORS` 此前是手填常数，注释写着
    "由探针复测"——但探针只覆盖四类，运放表根本没进过编译；
  * 布局端子、引线终点、几何门都读这张表，表一旦是手填的就不是"真源"；
  * 本工具是**唯一的表生成入口**：改表必须重跑它，JSON 里带 probe sha，
    门一旦发现 JSON 与实编译不一致就红（不静默）。

口径（与 tikz_emit 发射时一致，不许各写一份）：
  * `\\begin{circuitikz}[x=1cm,y=1cm]` + `\\ctikzset{bipoles/length=1cm}`；
  * 六型（npn/pnp/nmos/pmos/njfet/pjfet）× 原生 / `yscale=-1` 翻转；
  * 运放 `op amp` 三锚点：in1→`-`、in2→`+`、out→`out`；
  * 单位：TeX pt（1cm = 72.27/2.54 pt）→ 换算回 cm 写 JSON。
"""
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import tikz_toolchain as tt  # noqa: E402

CM_TO_PT = 72.27 / 2.54
ANCHOR_JSON = os.path.join(ROOT, "scripts", "symbols_anchors.json")

# 形状 → (circuitikz 节点名, [(JSON 引脚名, PGF 锚点名)…], 是否测翻转)
SHAPES = (
    ("npn", "npn", (("B", "B"), ("C", "C"), ("E", "E")), True),
    ("pnp", "pnp", (("B", "B"), ("C", "C"), ("E", "E")), True),
    ("nmos", "nmos", (("G", "G"), ("D", "D"), ("S", "S")), True),
    ("pmos", "pmos", (("G", "G"), ("D", "D"), ("S", "S")), True),
    ("njfet", "njfet", (("G", "G"), ("D", "D"), ("S", "S")), True),
    ("pjfet", "pjfet", (("G", "G"), ("D", "D"), ("S", "S")), True),
)
OPAMP = ("op amp", (("in1", "-"), ("in2", "+"), ("out", "out")))


def build_probe_tex():
    """生成探针 tex；形状表是这里唯一的一份（改形状先改 SHAPES）。"""
    nodes = []
    lines = ["\\documentclass[border=2pt]{standalone}",
             "\\usepackage[european]{circuitikz}",
             "\\begin{document}",
             "\\begin{circuitikz}[x=1cm,y=1cm]",
             "  \\ctikzset{bipoles/length=1cm}"]
    for key, shape, pins, _flip in SHAPES:
        nodes.append(("p_%s" % key, shape))
        nodes.append(("p_%s_f" % key, "%s, yscale=-1" % shape))
    nodes.append(("p_opamp", OPAMP[0]))
    for name, spec in nodes:
        lines.append("  \\node[%s] (%s) at (0,0) {};" % (spec, name))
    lines.append("  \\makeatletter")
    for key, _shape, pins, _flip in SHAPES:
        for pin_name, anchor in pins:
            lines.append("  \\pgfpointanchor{p_%s}{%s}\\typeout{ANCHOR %s.%s "
                         "\\the\\pgf@x\\space\\the\\pgf@y}"
                         % (key, anchor, key, pin_name))
            lines.append("  \\pgfpointanchor{p_%s_f}{%s}\\typeout{FLIP %s.%s "
                         "\\the\\pgf@x\\space\\the\\pgf@y}"
                         % (key, anchor, key, pin_name))
    for pin_name, anchor in OPAMP[1]:
        lines.append("  \\pgfpointanchor{p_opamp}{%s}\\typeout{ANCHOR opamp.%s "
                     "\\the\\pgf@x\\space\\the\\pgf@y}"
                     % (anchor, pin_name))
    lines += ["  \\makeatother", "\\end{circuitikz}", "\\end{document}", ""]
    return "\n".join(lines)


def _compile(tex):
    engine = tt.find_tectonic()
    if not engine.get("path"):
        raise RuntimeError("找不到 tectonic（来源 %s）；锚点无法测真值"
                           % engine.get("source"))
    cache = tt.find_tex_cache()
    if not cache.get("path") or not cache.get("has_bundles"):
        raise RuntimeError("TeX 缓存不可用（%r）" % (cache.get("path"),))
    repo_tmp = os.path.join(ROOT, "tools", "tex-cache", "tmp")
    os.makedirs(repo_tmp, exist_ok=True)
    workdir = tempfile.mkdtemp(prefix="measure-anchors-", dir=repo_tmp)
    probe = os.path.join(workdir, "measure_anchors.tex")
    with open(probe, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(tex)
    env = dict(os.environ,
               TECTONIC_CACHE_DIR=os.path.join(ROOT, "tools", "tex-cache"),
               TEMP=repo_tmp, TMP=repo_tmp)
    proc = subprocess.run([engine["path"], "-X", "compile", "--keep-logs",
                           probe, "--outdir", workdir],
                          cwd=workdir, env=env, capture_output=True,
                          timeout=300, shell=False)
    out = ((proc.stdout or b"") + (proc.stderr or b"")).decode(
        "utf-8", errors="replace")
    log_path = os.path.join(workdir, "measure_anchors.log")
    if os.path.isfile(log_path):
        with open(log_path, "r", encoding="utf-8", errors="replace") as fh:
            out += "\n" + fh.read()
    pdf = os.path.join(workdir, "measure_anchors.pdf")
    if not os.path.isfile(pdf) or os.path.getsize(pdf) <= 0:
        raise RuntimeError("探针编译失败：%s" % out[-1500:])
    try:
        proc_v = subprocess.run([engine["path"], "--version"], capture_output=True,
                                text=True, timeout=30, shell=False)
        version = (proc_v.stdout or proc_v.stderr or "").strip().splitlines()[0]
    except Exception:
        version = ""
    return out, version


_PAT = re.compile(r"^\s*(ANCHOR|FLIP)\s+([A-Za-z0-9]+)\.([A-Za-z0-9+_-]+)\s+"
                  r"(-?\d+(?:\.\d+)?)pt\s+(-?\d+(?:\.\d+)?)pt\s*$")


def parse(out):
    rows = {}
    for line in out.splitlines():
        m = _PAT.match(line)
        if m:
            rows[(m.group(1), m.group(2), m.group(3))] = (
                float(m.group(4)), float(m.group(5)))
    return rows


def _cm(v_pt):
    return round(v_pt / CM_TO_PT, 4)


def build_payload(rows):
    shapes = {}
    for key, _shape, pins, _flip in SHAPES:
        entry = {}
        for pin_name, _anchor in pins:
            nat = rows.get(("ANCHOR", key, pin_name))
            flp = rows.get(("FLIP", key, pin_name))
            if nat is None:
                raise RuntimeError("探针没输出 ANCHOR %s.%s" % (key, pin_name))
            if flp is None:
                raise RuntimeError("探针没输出 FLIP %s.%s" % (key, pin_name))
            entry[pin_name] = {
                "native": [_cm(nat[0]), _cm(nat[1])],
                "flip": [_cm(flp[0]), _cm(flp[1])],
            }
            # yscale=-1 的物理事实：x 不变、y 取反（drift 先在这里红）
            if abs(flp[0] - nat[0]) > 0.02 / CM_TO_PT \
                    or abs(flp[1] + nat[1]) > 0.01 / CM_TO_PT:
                raise RuntimeError("%s.%s flip 不是 (x,-y)：native=%r flip=%r"
                                   % (key, pin_name, nat, flp))
        shapes[key] = entry
    op = {}
    for pin_name, _anchor in OPAMP[1]:
        got = rows.get(("ANCHOR", "opamp", pin_name))
        if got is None:
            raise RuntimeError("探针没输出 ANCHOR opamp.%s" % pin_name)
        op[pin_name] = {"native": [_cm(got[0]), _cm(got[1])]}
    shapes["op amp"] = op
    return shapes


def _sha(obj):
    blob = json.dumps(obj, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def main(argv):
    check = "--check" in argv
    tex = build_probe_tex()
    out, version = _compile(tex)
    shapes = build_payload(parse(out))
    payload = {
        "schema": 1,
        "tool": "tools/measure_anchors.py",
        "source": {
            "kind": "circuitikz \\pgfpointanchor",
            "bipoles_length": "1cm",
            "x_y": "1cm",
            "tectonic": version,
        },
        "units": {"json": "cm", "probe": "pt"},
        "cm_to_pt": round(CM_TO_PT, 6),
        "probe_sha256": hashlib.sha256(tex.encode("utf-8")).hexdigest(),
        "shapes": shapes,
    }
    payload["anchors_sha256"] = _sha(payload)
    if check:
        if not os.path.isfile(ANCHOR_JSON):
            print("== MEASURE ANCHORS: FAIL（%s 不存在）==" % ANCHOR_JSON)
            return 1
        with open(ANCHOR_JSON, "r", encoding="utf-8") as fh:
            old = json.load(fh)
        if old.get("shapes") != shapes:
            print("== MEASURE ANCHORS: FAIL（实编译与 JSON 不一致）==")
            _diff_shapes(old.get("shapes") or {}, shapes)
            return 1
        print("== MEASURE ANCHORS: PASS（%d 形状，probe %s）=="
              % (len(shapes), payload["probe_sha256"][:12]))
        return 0
    with open(ANCHOR_JSON, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    print("wrote %s（%d 形状，probe %s，anchors %s）"
          % (ANCHOR_JSON, len(shapes), payload["probe_sha256"][:12],
             payload["anchors_sha256"][:12]))
    for key in sorted(shapes):
        print("  %-7s %s" % (key, {k: v["native"] for k, v in shapes[key].items()}))
    return 0


def _diff_shapes(old, new):
    for key in sorted(set(old) | set(new)):
        a, b = old.get(key) or {}, new.get(key) or {}
        for pin in sorted(set(a) | set(b)):
            if (a.get(pin) or {}).get("native") != (b.get(pin) or {}).get("native"):
                print("  - %s.%s JSON=%r 实测=%r"
                      % (key, pin, (a.get(pin) or {}).get("native"),
                         (b.get(pin) or {}).get("native")))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
