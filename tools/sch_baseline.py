#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""B0：用 v1.6 旧代码渲染 §1 两图 + §8 全部金标准 spec，形成 v1 基线。

产物：
  test/out/schematic/v1-baseline/*.png / *.svg / *.json
  test/out/schematic/v1-baseline/BASELINE.md（元件数/斜线段/交叉数/压线数/被拒原因）

指标口径（与 §6 oracle 同源的最小实现）：
  - 元件数：成功返回的 data.elements；被拒记录 netlist 条数
  - 斜线段：SVG 里 line/path 线段中 min(|dx|,|dy|) > 1e-6 的条数
  - 交叉数：两条线段严格相交（不共端点）且不是同一条线的条数
  - 压线数：旧内核 data.layout_lint.findings（旧版只有这一种几何 lint）
  - 被拒原因：ok=false 时的 error 文本
"""
import json
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SCRIPT = os.path.join(ROOT, "scripts", "schematic.py")
OUT_DIR = os.path.join(ROOT, "test", "out", "schematic", "v1-baseline")
# 仓库内相对路径：请把 probe spec json 放在这里，或手动设置 MECH_PROBE_DIR 环境变量
# （部署后不应硬编码任何开发机的绝对目录）
PROBE_DIR = os.environ.get("MECH_PROBE_DIR") or os.path.join(ROOT, "test", "probe")
sys.path.insert(0, os.path.join(ROOT, "test", "cases"))

import schematic_specs as specs  # noqa: E402

TOL = 1e-6


def run_cli(spec):
    payload = json.dumps(spec, ensure_ascii=False)
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        stdout_path = os.path.join(tmp, "o.txt")
        stderr_path = os.path.join(tmp, "e.txt")
        with open(stdout_path, "w", encoding="utf-8") as fo, \
                open(stderr_path, "w", encoding="utf-8") as fe:
            subprocess.run([sys.executable, SCRIPT, "--spec-json", payload],
                           stdout=fo, stderr=fe)
        with open(stdout_path, "r", encoding="utf-8", errors="replace") as handle:
            text = handle.read()
    lines = [line for line in text.strip().splitlines() if line.strip()]
    if len(lines) != 1:
        return {"ok": False, "error": "stdout 行数=%d" % len(lines)}
    try:
        return json.loads(lines[0])
    except Exception as exc:
        return {"ok": False, "error": "JSON 解析失败 %s" % exc}


def _svg_segments(path):
    """读 SVG 的 line/path，返回轴对齐统计所需的线段列表（不展开 transform）。"""
    if not os.path.isfile(path):
        return []
    segments = []
    try:
        root = ET.parse(path).getroot()
    except Exception:
        return []
    for node in root.iter():
        tag = node.tag.split("}")[-1]
        if tag == "line":
            try:
                x1 = float(node.get("x1", 0))
                y1 = float(node.get("y1", 0))
                x2 = float(node.get("x2", 0))
                y2 = float(node.get("y2", 0))
                segments.append((x1, y1, x2, y2))
            except ValueError:
                pass
        elif tag == "path":
            data = node.get("d", "")
            nums = [float(v) for v in re.findall(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?", data)]
            # 只取 M/L 的绝对坐标对（schemdraw 的导线基本是 M x y L x y）
            if "M" in data and "L" in data and len(nums) >= 4:
                for idx in range(0, len(nums) - 3, 2):
                    segments.append((nums[idx], nums[idx + 1], nums[idx + 2], nums[idx + 3]))
    return segments


def _seg_stats(segments):
    diagonal = sum(1 for x1, y1, x2, y2 in segments
                   if min(abs(x2 - x1), abs(y2 - y1)) > TOL)
    crossings = 0
    for i in range(len(segments)):
        x1, y1, x2, y2 = segments[i]
        for j in range(i + 1, len(segments)):
            x3, y3, x4, y4 = segments[j]
            # 共享端点不算交叉
            ends = [(x1, y1), (x2, y2)]
            other = [(x3, y3), (x4, y4)]
            if any(abs(a[0] - b[0]) < 1e-4 and abs(a[1] - b[1]) < 1e-4
                   for a in ends for b in other):
                continue
            def orient(ax, ay, bx, by, cx, cy):
                return (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)
            d1 = orient(x3, y3, x4, y4, x1, y1)
            d2 = orient(x3, y3, x4, y4, x2, y2)
            d3 = orient(x1, y1, x2, y2, x3, y3)
            d4 = orient(x1, y1, x2, y2, x4, y4)
            if ((d1 > 0) != (d2 > 0)) and ((d3 > 0) != (d4 > 0)):
                crossings += 1
    return diagonal, crossings


def measure(item_id, spec, record):
    result = run_cli(spec)
    svg = os.path.splitext(spec["out"])[0] + ".svg"
    segments = _svg_segments(svg)
    diagonal, crossings = _seg_stats(segments)
    row = {
        "id": item_id,
        "ok": bool(result.get("ok")),
        "elements": result.get("data", {}).get("elements") if result.get("ok") else None,
        "netlist_count": len(spec.get("netlist") or []),
        "diagonals": diagonal,
        "crossings": crossings,
        "label_on_wire_old_lint": (result.get("data", {}).get("layout_lint") or {}).get("findings"),
        "error": None if result.get("ok") else str(result.get("error"))[:200],
        "width": result.get("width"),
        "height": result.get("height"),
    }
    record.append(row)
    return row


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    # PROBE_DIR 缺失时给可读错误，不静默空跑（B5 发布卫生）
    if not os.path.isdir(PROBE_DIR):
        print("[sch_baseline] 警告：PROBE_DIR = %s 不存在；§1 两图（divider/ce）将跳过。"
              "如需生成它们的基线，请把 probe spec json 放到该目录，"
              "或设置 MECH_PROBE_DIR 环境变量指向实际路径。" % PROBE_DIR,
              file=sys.stderr)
    rows = []
    # §1 两图
    for name in ("divider", "ce"):
        source = os.path.join(PROBE_DIR, name + ".json")
        if not os.path.isfile(source):
            continue
        with open(source, "r", encoding="utf-8") as handle:
            spec = json.load(handle)
        spec["out"] = os.path.join(OUT_DIR, "probe-%s.png" % name)
        measure("probe-" + name, spec, rows)
    # 金标准（模拟 26 张；数字/剖面/曲线旧引擎不支持，先记录被拒）
    for item_id in specs.all_ids():
        spec = specs.with_out(specs.GOLDEN[item_id], os.path.join(OUT_DIR, "%s.png" % item_id))
        measure(item_id, spec, rows)

    lines = ["# v1.6 基线（B0）", "",
             "旧引擎 = schemdraw 0.23 + `scripts/schematic.py`（v1.6）；"
             "本表由 `tools/sch_baseline.py` 自动生成。", "",
             "| # | ok | 元件数/网表条数 | 斜线段 | 交叉 | 旧 lint 压线数 | 被拒原因 |",
             "|---|---|---|---|---|---|---|"]
    for row in rows:
        count = ("%s/%s" % (row["elements"], row["netlist_count"])
                 if row["elements"] is not None else "-/%s" % row["netlist_count"])
        lines.append("| %s | %s | %s | %d | %d | %s | %s |" % (
            row["id"], "Y" if row["ok"] else "N", count, row["diagonals"],
            row["crossings"], row["label_on_wire_old_lint"], row["error"] or ""))
    ok_count = sum(1 for row in rows if row["ok"])
    lines += ["", "成功 %d / %d；其余为旧引擎明确拒绝（多支路无 nodes 坐标）。" % (ok_count, len(rows))]
    with open(os.path.join(OUT_DIR, "BASELINE.md"), "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")
    with open(os.path.join(OUT_DIR, "baseline.json"), "w", encoding="utf-8") as handle:
        json.dump(rows, handle, ensure_ascii=False, indent=2)
    print(json.dumps({"ok": True, "rows": len(rows), "success": ok_count,
                      "dir": OUT_DIR}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
