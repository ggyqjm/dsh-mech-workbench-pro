#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""渲染金标准并跑预言机：python tools/sch_render_golden.py G1 G2 ...
   python tools/sch_render_golden.py --all
"""
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "test", "cases"))

import schematic_specs as specs  # noqa: E402
import sch_stamp  # noqa: E402  B21-2：几何新鲜度戳

OUT_DIR = os.path.join(ROOT, "test", "out", "schematic", "v2-progress")
CLI = os.path.join(ROOT, "scripts", "schematic.py")
ORACLE = os.path.join(ROOT, "tools", "schematic_oracle.py")


def _run(argv):
    with tempfile.TemporaryDirectory() as tmp:
        stdout_path = os.path.join(tmp, "o.txt")
        stderr_path = os.path.join(tmp, "e.txt")
        with open(stdout_path, "w", encoding="utf-8") as fo, \
                open(stderr_path, "w", encoding="utf-8") as fe:
            subprocess.run(argv, stdout=fo, stderr=fe)
        with open(stdout_path, "r", encoding="utf-8", errors="replace") as handle:
            stdout = handle.read()
        with open(stderr_path, "r", encoding="utf-8", errors="replace") as handle:
            stderr = handle.read()
    return stdout, stderr


def render_one(item_id, run_oracle=True, debug=False):
    os.makedirs(OUT_DIR, exist_ok=True)
    spec = specs.with_out(specs.GOLDEN[item_id], os.path.join(OUT_DIR, item_id + ".png"))
    spec["engine"] = "v2"
    if debug:
        spec["debug_layout"] = True
    spec_path = os.path.join(OUT_DIR, item_id + ".spec.json")
    with open(spec_path, "w", encoding="utf-8") as handle:
        json.dump(spec, handle, ensure_ascii=False, indent=2)
    stdout, stderr = _run([sys.executable, CLI, "--spec", spec_path])
    lines = [line for line in stdout.strip().splitlines() if line.strip()]
    result = json.loads(lines[0]) if len(lines) == 1 else {"ok": False, "error": stdout[:200]}
    row = {"id": item_id, "ok": bool(result.get("ok")),
           "error": result.get("error"), "png": spec["out"],
           "checks": result.get("checks"), "kind": result.get("kind"),
           "width": result.get("width"), "height": result.get("height")}
    template_checks = any(key in spec for key in ("struct", "curve", "waveform"))
    if result.get("ok") and run_oracle:
        if template_checks:
            # 剖面/曲线/时序不参与网表预言机，由模板断言自检
            row["oracle"] = {"ok": bool(result.get("ok")), "mode": "self-check",
                             "checks": result.get("checks")}
        elif not os.path.isfile(spec["out"]):
            row["oracle"] = {"ok": False, "error": "png 未生成"}
        else:
            oracle_stdout, _ = _run([sys.executable, ORACLE, "--svg",
                                     os.path.splitext(spec["out"])[0] + ".svg",
                                     "--spec", spec_path])
            try:
                row["oracle"] = json.loads(oracle_stdout)
            except Exception:
                row["oracle"] = {"ok": False, "raw": oracle_stdout[:300]}
    if stderr.strip():
        row["stderr"] = stderr.strip()[-400:]
    return row


def main(argv):
    global OUT_DIR
    if "--out" in argv:
        _i = argv.index("--out")
        if _i + 1 < len(argv):
            OUT_DIR = os.path.abspath(argv[_i + 1])
            argv = [a for _j, a in enumerate(argv)
                    if _j not in (_i, _i + 1)]
    ids = [arg for arg in argv if not arg.startswith("--")]
    if "--all" in argv or not ids:
        ids = specs.all_ids()
    if "--block-order" in argv:
        # v1.14.0 S6/C1：块序表（图号 → 声明链 → 实际块序 → 一致?）
        import schematic_v2 as _v2
        import schematic_grid as _grid
        for cid in ids:
            spec = dict(specs.GOLDEN[cid])
            if not isinstance(spec.get("netlist"), list) or not spec["netlist"]:
                continue
            spec["engine"] = "v2"
            try:
                elements = _v2.parse_netlist(spec)
                drawing = _grid.embed(elements, spec)
            except Exception as exc:
                print("%-4s ERR %s" % (cid, exc))
                continue
            placed = drawing.get("block_order") or []
            if not placed:
                continue
            declared = [str(e["name"]) for e in elements
                        if str(e.get("type", "")).upper() in
                        ("BLOCK", "SUM", "E", "F", "IC")]
            # 链一致 = 相邻两块存在"上一块输出 → 下一块输入"
            by_name = {str(e["name"]): e for e in elements}
            links = 0
            for a, b in zip(placed, placed[1:]):
                pins_a = (by_name[a].get("pins") or {})
                out_a = {str(v) for k, v in pins_a.items()
                         if str(k).lower() in ("out", "y", "q", "qn",
                                               "dout", "z")
                         or str(k).lower().startswith("q")}
                ins_b = {str(v) for k, v in
                         (by_name[b].get("pins") or {}).items()
                         if str(k).lower() not in ("out", "y", "q", "qn",
                                                   "dout", "z", "vcc", "vdd",
                                                   "gnd", "vss", "vee")
                         and not str(k).lower().startswith("q")}
                if out_a & ins_b:
                    links += 1
            print("%-4s declared=%s placed=%s chain=%d/%d"
                  % (cid, "->".join(declared), "->".join(placed),
                     links, max(1, len(placed) - 1)))
        return 0
    rows = []
    debug = "--dump" in argv
    if "--gate" in argv and len(ids) > 6:
        # v1.7.2 T3：--gate 走并行渲染（42 张互相独立、各自起 CLI 子进程；
        # v1.7.3 起 12 并发，适配 32 核机器——6 并发时整门 ~128s，12 并发
        # 把 run_all 的双车道预算进一步压薄）。
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=12) as pool:
            rows = list(pool.map(lambda cid: render_one(cid, debug=debug), ids))
    else:
        for item_id in ids:
            rows.append(render_one(item_id, debug=debug))
    for row in rows:
        oracle_ok = row.get("oracle", {}).get("ok")
        print("%-4s render=%-5s oracle=%-5s %s" % (
            row["id"], row["ok"], oracle_ok if row["ok"] else "-",
            row.get("error") or ""))
    with open(os.path.join(OUT_DIR, "render-report.json"), "w", encoding="utf-8") as handle:
        # B21-2：几何新鲜度戳——sch_lint 启动时校验，过期不打分（tools/sch_stamp.py）
        payload = {"stamp": sch_stamp.build(ROOT), "rows": rows}
        json.dump(payload, handle, ensure_ascii=False, indent=2)
    render_ok = sum(1 for row in rows if row["ok"])
    oracle_ok_n = sum(1 for row in rows if (row.get("oracle") or {}).get("ok"))
    print("渲染 %d/%d，预言机 %d/%d" % (render_ok, len(rows), oracle_ok_n, len(rows)))
    if "--gate" in argv:
        # v1.7.2 T2：run_all 一条命令门——渲染与预言机必须全绿，任何一张
        # 不绿（含 F3 类编译坍缩）都算失败，不许"只要 ok=true"。
        if render_ok != len(rows) or oracle_ok_n != len(rows):
            bad = [row["id"] for row in rows
                   if not row["ok"] or not (row.get("oracle") or {}).get("ok")]
            print("GATE FAIL：render %d/%d oracle %d/%d 未绿：%s"
                  % (render_ok, len(rows), oracle_ok_n, len(rows),
                     "、".join(bad)))
            return 1
        print("GATE PASS：render %d/%d，预言机 %d/%d" % (render_ok, len(rows),
                                                         oracle_ok_n, len(rows)))
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
