#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""v1.8.6：八类 P1 符号集成用例（P1-1..P1-6）。

口径：
  * 全部走产品链（scripts/schematic.py，backend=mpl——八类 4/5 脚符号只有 mpl
    字形通道；circuitikz 通道如实拒答，不画方块冒充）；
  * 每例：出图 + 几何 5 判据（R10 斜线 / R11 压本体 / R12 标注互压 /
    R13 压他人本体 / R26 压导线）全 0 + 目标符号形状断言通过；
  * 隔离类（OPTO / RELAY）额外断言两组之间没有导线短接；
  * PNG 落盘 test/out/p1/，人工复核用。
"""
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
for _p in (os.path.join(ROOT, "scripts"), os.path.join(ROOT, "tools"),
           os.path.join(ROOT, ".pylibs"), HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

import sch_lint                 # noqa: E402
import symbol_spec_cases as ssc  # noqa: E402
import make_symbol_sheet as sheet_mod  # noqa: E402

OUT = os.path.join(ROOT, "test", "out", "p1")
CLI = os.path.join(ROOT, "scripts", "schematic.py")
ORACLE = os.path.join(ROOT, "tools", "schematic_oracle.py")

CHECKS = 0
FAILS = []


def check(name, ok, note=""):
    global CHECKS
    CHECKS += 1
    print("%-4s %-58s %s" % ("PASS" if ok else "FAIL", name, str(note)[:110]))
    if not ok:
        FAILS.append(name)


def _run(argv):
    """子进程（临时文件捕获，避开本机 CreatePipe 限制）。"""
    with tempfile.TemporaryDirectory() as tmp:
        op = os.path.join(tmp, "o.txt")
        ep = os.path.join(tmp, "e.txt")
        with open(op, "w", encoding="utf-8") as fo, \
                open(ep, "w", encoding="utf-8") as fe:
            subprocess.run(argv, stdout=fo, stderr=fe)
        with open(op, "r", encoding="utf-8", errors="replace") as fh:
            so = fh.read()
        with open(ep, "r", encoding="utf-8", errors="replace") as fh:
            se = fh.read()
    return so, se


def render(item_id, spec):
    spec = json.loads(json.dumps(spec))
    spec["backend"] = "mpl"
    # 逐图标签间距输入（与金标准同属 spec 数据，不改门阈值）
    spec.setdefault("label_gap", 0.10)
    spec["out"] = os.path.join(OUT, item_id + ".png")
    spec_path = os.path.join(OUT, item_id + ".spec.json")
    os.makedirs(OUT, exist_ok=True)
    with open(spec_path, "w", encoding="utf-8") as fh:
        json.dump(spec, fh, ensure_ascii=False, indent=1)
    stdout, stderr = _run([sys.executable, CLI, "--spec", spec_path])
    lines = [x for x in stdout.strip().splitlines() if x.strip()]
    try:
        res = json.loads(lines[0]) if len(lines) == 1 else \
            {"ok": False, "error": stdout[:200]}
    except Exception as exc:
        res = {"ok": False, "error": "JSON 解析失败：%s" % exc}
    if stderr.strip():
        res["stderr"] = stderr.strip()[-300:]
    return res, spec_path


def oracle_row(item_id, spec_path):
    svg = os.path.join(OUT, item_id + ".svg")
    out, _err = _run([sys.executable, ORACLE, "--svg", svg,
                      "--spec", spec_path])
    try:
        return json.loads(out)
    except Exception:
        return {"ok": False, "raw": out[:200]}


def lint(item_id, res):
    from PIL import Image
    png = os.path.join(OUT, item_id + ".png")
    row = {"width": res.get("width"), "height": res.get("height"),
           "oracle": res.get("oracle") or {}}
    if os.path.isfile(png):
        with Image.open(png) as im:
            row["width"], row["height"] = im.size
    findings, measured = sch_lint.lint_one(item_id, row, OUT)
    # v1.14.1（lead 裁定）：门槛改"无 red 判据"——R13/R26 是 info 软门，
    # 只有"深压 >15% 短边"/"压线 >0.5pt"才升 high（红）。
    targets = ("R10", "R11", "R12", "R13", "R26")
    flags = {f["code"]: f for f in findings if not f["ok"]}
    red = {c: flags[c] for c in targets
           if c in flags and flags[c].get("severity") in ("blocker", "high",
                                                          "medium")}
    return red, measured, flags


def shape_ok(kind, out_dir=None):
    out_dir = out_dir or os.path.join(OUT, "shape")
    png, _backend = sheet_mod.render_cell(kind, out_dir)
    svg = png[:-4] + ".svg"
    ink = ssc.parse_ink(svg)
    K = 28.35 * (ink.get("scale") or 1.0)
    return ssc.s1_pred(kind, ink, "", K, ssc.parse_svg_texts(svg))


def spec_opto():
    # 两侧独立供电（V1 输入侧 / V2 输出侧），两组之间不得有导线
    return {"open_ports": True, "netlist": [
        {"type": "V", "name": "V1", "nodes": ["vin", "0"], "value": "5"},
        {"type": "R", "name": "R1", "nodes": ["vin", "A"], "value": "1k"},
        {"type": "OPTO", "name": "X1",
         "pins": {"A": "A", "K": "0", "C": "C", "E": "g2"}},
        {"type": "V", "name": "V2", "nodes": ["vcc", "g2"], "value": "12"},
        {"type": "R", "name": "RL", "nodes": ["vcc", "C"], "value": "1k"}]}


def spec_relay():
    return {"open_ports": True, "netlist": [
        {"type": "V", "name": "V1", "nodes": ["vin", "0"], "value": "5"},
        {"type": "R", "name": "R1", "nodes": ["vin", "B"], "value": "1k"},
        {"type": "Q", "name": "Q1", "polarity": "npn",
         "nodes": ["vcc", "B", "coil-"]},
        {"type": "RELAY", "name": "K1",
         "pins": {"coil+": "vcc", "coil-": "coil-", "com": "0",
                  "no": "L", "nc": "NC1"}},
        {"type": "V", "name": "V2", "nodes": ["vcc2", "0"], "value": "12"},
        {"type": "R", "name": "R2", "nodes": ["L", "vcc2"], "value": "1k"}]}


def spec_motor():
    return {"open_ports": True, "netlist": [
        {"type": "V", "name": "V1", "nodes": ["vin", "0"], "value": "5"},
        {"type": "R", "name": "R1", "nodes": ["vin", "B"], "value": "1k"},
        {"type": "Q", "name": "Q1", "polarity": "npn",
         "nodes": ["vcc", "B", "M-"]},
        {"type": "V", "name": "V2", "nodes": ["vcc", "0"], "value": "12"},
        {"type": "MOTOR", "name": "M1", "nodes": ["vcc", "M-"], "value": "M"}]}


def spec_stepper():
    return {"open_ports": True, "netlist": [
        {"type": "V", "name": "V1", "nodes": ["1", "0"], "value": "5"},
        {"type": "STEPPER", "name": "SM1",
         "pins": {"a": "1", "a'": "0", "b": "2", "b'": "3"}},
        {"type": "R", "name": "RL", "nodes": ["2", "3"], "value": "1k"}]}


def spec_hall():
    return {"open_ports": True, "netlist": [
        {"type": "V", "name": "V1", "nodes": ["1", "0"], "value": "5"},
        {"type": "HALL", "name": "H1",
         "pins": {"vcc": "1", "gnd": "0", "out+": "2", "out-": "3"}},
        {"type": "U", "name": "U1", "nodes": ["2", "3", "4"]},
        {"type": "R", "name": "RL", "nodes": ["4", "0"], "value": "1k"}]}


def spec_thermistor(ptype):
    return {"open_ports": True, "netlist": [
        {"type": "V", "name": "V1", "nodes": ["1", "0"], "value": "5"},
        {"type": "R", "name": "R1", "nodes": ["1", "2"], "value": "1k"},
        {"type": "THERMISTOR", "name": "RT1", "nodes": ["2", "0"],
         "params": {"type": ptype}},
        {"type": "U", "name": "U1", "nodes": ["2", "3", "4"]},
        {"type": "R", "name": "R2", "nodes": ["3", "0"], "value": "1k"},
        {"type": "R", "name": "R3", "nodes": ["4", "3"], "value": "1k"}]}


def spec_resonator(kind):
    return {"open_ports": True, "netlist": [
        {"type": "V", "name": "V1", "nodes": ["1", "0"], "value": "5"},
        {"type": "R", "name": "R1", "nodes": ["1", "2"], "value": "1k"},
        {"type": kind, "name": "X1", "nodes": ["2", "0"]},
        {"type": "C", "name": "C1", "nodes": ["2", "0"], "value": "100p"}]}


def _pin_nodes(spec):
    pins = {}
    for item in spec["netlist"]:
        for name, node in (item.get("pins") or {}).items():
            pins[name] = str(node)
    return pins


def run_case(item_id, spec, kind, group_a=None, group_b=None):
    res, spec_path = render(item_id, spec)
    if not res.get("ok"):
        check("%s 出图" % item_id, False, res.get("error") or res.get("stderr"))
        return None
    failed = [c for c in (res.get("checks") or []) if not c.get("pass")]
    check("%s 出图+内核复核" % item_id, not failed,
          "复核未过：%s" % json.dumps(failed[:2], ensure_ascii=False)[:100])
    res["oracle"] = oracle_row(item_id, spec_path)
    check("%s 预言机同构" % item_id, bool(res["oracle"].get("ok")),
          str(res["oracle"].get("error") or res["oracle"].get("mismatch"))[:90])
    bad, _measured, flags = lint(item_id, res)
    check("%s 几何判据无红" % item_id, not bad,
          json.dumps({k: v.get("note") for k, v in bad.items() if v},
                      ensure_ascii=False)[:110])
    # lead 裁定：R13/R26 的每处接触都要打印（标签、归属、深入量），
    # 贴边/浅压不算红，但必须可见。
    for _code in ("R13", "R26"):
        _f = flags.get(_code)
        if _f is not None:
            print("      %s[%s] %s" % (_code, _f.get("severity"),
                                       _f.get("note")))
    ok, note = shape_ok(kind)
    check("%s 符号形状断言" % item_id, ok, note)
    if group_a and group_b:
        pins = _pin_nodes(spec)
        nets_a = {pins[p] for p in group_a if p in pins}
        nets_b = {pins[p] for p in group_b if p in pins}
        check("%s 隔离：两组无同网" % item_id, not (nets_a & nets_b),
              "A=%s B=%s" % (sorted(nets_a), sorted(nets_b)))
    return res


def main():
    os.makedirs(OUT, exist_ok=True)
    run_case("P1-1", spec_opto(), "OPTO",
             ("A", "K"), ("C", "E"))
    run_case("P1-2", spec_relay(), "RELAY",
             ("coil+", "coil-"), ("com", "no", "nc"))
    run_case("P1-3a", spec_motor(), "MOTOR")
    run_case("P1-3b", spec_stepper(), "STEPPER")
    run_case("P1-4", spec_hall(), "HALL")
    run_case("P1-5a", spec_thermistor("NTC"), "THERMISTOR")
    run_case("P1-5b", spec_thermistor("PTC"), "THERMISTOR")
    run_case("P1-6a", spec_resonator("RESONATOR"), "RESONATOR")
    run_case("P1-6b", spec_resonator("XTAL"), "RESONATOR")

    # P1-6 对照：同图不得同形（谐振器 vs 晶振的中间压电片朝向相反）
    def mid_rect_portrait(png):
        svg = png[:-4] + ".svg"
        ink = ssc.parse_ink(svg)
        K = 28.35 * (ink.get("scale") or 1.0)
        for pts, _f in ink["polys"]:
            if not (4 <= len(pts) <= 6):
                continue
            x0, y0, x1, y1 = ssc._poly_bbox(pts)
            w, h = x1 - x0, y1 - y0
            if 0.15 * K < min(w, h) and max(w, h) < 0.45 * K:
                return h > w
        return None

    try:
        ra = os.path.join(OUT, "P1-6a.png")
        rb = os.path.join(OUT, "P1-6b.png")
        pa = mid_rect_portrait(ra) if os.path.isfile(ra) else None
        pb = mid_rect_portrait(rb) if os.path.isfile(rb) else None
        check("P1-6 谐振器/晶振中间片朝向相反", pa is not None and pb is not None
              and pa != pb, "resonator_portrait=%s xtal_portrait=%s" % (pa, pb))
    except Exception as exc:
        check("P1-6 谐振器/晶振中间片朝向相反", False, str(exc)[:90])

    print("\n%d 项检查，%d 项失败" % (CHECKS, len(FAILS)))
    if FAILS:
        print("失败：", FAILS)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
