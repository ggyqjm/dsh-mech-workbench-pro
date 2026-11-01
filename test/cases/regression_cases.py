#!/usr/bin/env python
"""回归用例：RGBA 读图 / 多子图预设标题去重 / annotate 缺参提示。

这三条都是"看着能用、换个输入就炸或画重"的问题，出过一次就别再出第二次。
"""
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(HERE)
SCRIPTS = os.path.join(ROOT, "scripts")
sys.path.insert(0, SCRIPTS)

failures = []
checks = 0


def check(name, ok, note=""):
    global checks
    checks += 1
    print("%-58s %s%s" % (name, "PASS" if ok else "FAIL", ("  " + note) if note else ""))
    if not ok:
        failures.append(name)


def run_preprocess(spec):
    proc = subprocess.run(
        [sys.executable, os.path.join(SCRIPTS, "preprocess.py"),
         "--spec-json", json.dumps(spec, ensure_ascii=False)],
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    return proc


def main():
    try:
        from PIL import Image
    except Exception as exc:  # pragma: no cover
        print("SKIP：本解释器没有 PIL（%s）" % exc)
        return 2

    tmp = tempfile.mkdtemp(prefix="mech-regression-")

    # 1) 带 alpha 的 PNG 必须能读——matplotlib 输出的图就是这样
    rgba_path = os.path.join(tmp, "rgba_in.png")
    image = Image.new("RGBA", (240, 160), (0, 0, 0, 0))
    for x in range(40, 200):
        for y in range(40, 120):
            image.putpixel((x, y), (20, 30, 40, 255))
    image.save(rgba_path)
    out_path = os.path.join(tmp, "rgba_out.png")
    proc = run_preprocess({"image": rgba_path, "out": out_path,
                           "ops": [{"op": "autocontrast"}, {"op": "grayscale"}]})
    ok = proc.returncode == 0 and os.path.exists(out_path)
    check("RGBA PNG 能读（autocontrast 不再抛 not supported for mode RGBA）", ok,
          "" if ok else (proc.stderr or proc.stdout)[-200:])
    if ok:
        with Image.open(out_path) as produced:
            check("RGBA 产物已转为 RGB/L", produced.mode in ("RGB", "L"),
                  "mode=%s" % produced.mode)

    # 2) 多子图预设 + 显式 title：轴标题不能把主标题再画一遍
    try:
        import figure
        # 走真实链路：带 preset 的 spec 直接进 normalize_spec。
        # （不要先手动 presets.expand——那样 "preset" 字段还在，会被当成"再展开一次"而报缺 num/den。）
        merged, used, notes, preset_checks = figure.normalize_spec(
            {"preset": "bode", "num": [1], "den": [0.001, 1], "title": "RC 低通"})
        axis_title = (merged["axes"][0] or {}).get("title") or ""
        check("bode 预设：主标题不再重复画在子图轴标题里",
              str(merged.get("title")) == "RC 低通" and not str(axis_title).startswith("RC 低通"),
              "axis0.title=%r" % axis_title)
    except Exception as exc:
        check("bode 预设：主标题不再重复画在子图轴标题里", False, "异常：%r" % (exc,))

    # 3) annotate 的 arrow 缺 from 时要说清缺什么
    try:
        import annotate
        try:
            annotate.op_arrow(Image.new("RGB", (100, 100), (255, 255, 255)),
                              {"op": "arrow", "to": [0.5, 0.5]}, {"kinds": []})
            check("annotate arrow 缺 from 时给出可读错误", False, "没有报错")
        except Exception as exc:
            text = str(exc)
            check("annotate arrow 缺 from 时给出可读错误",
                  "from" in text.lower(), text[:80])
    except Exception as exc:
        check("annotate arrow 缺 from 时给出可读错误", False, "导入失败：%r" % (exc,))

    # 4) BJT 固定偏置进入饱和：IB 必须按饱和模型重解，基极回路 KVL 要自洽
    try:
        import ee
        result = ee.dispatch({"op": "bjt", "kind": "npn", "config": "fixed",
                              "vcc": 12, "r1": 470000, "rc": 4700, "re": 1000, "beta": 200})
        data = result["data"]
        base = [item for item in result["checks"] if item["name"].startswith("基极回路 KVL")]
        ok = (data["region"] == "saturation" and abs(data["ib_a"] - 1.9604e-5) < 3e-8
              and bool(base) and base[0]["pass"])
        check("BJT 饱和：IB 按饱和模型重解（基极 KVL 自洽）", ok,
              "IB=%.6g A IC=%.6g A region=%s" % (data["ib_a"], data["ic_a"], data["region"]))
    except Exception as exc:
        check("BJT 饱和：IB 按饱和模型重解（基极 KVL 自洽）", False, "异常：%r" % (exc,))

    # 5) ODE 写成函数调用形式时，报错要指出撇号写法（而不是 TypeError）
    try:
        import symbolic
        try:
            symbolic.dispatch({"op": "dsolve", "ode": "v(t) + 0.001*diff(v(t), t) = 5",
                               "func": "v", "var": "t", "ics": {"v(0)": 0}})
            check("ODE 函数调用写法给出可读报错", False, "没有报错")
        except Exception as exc:
            text = str(exc)
            check("ODE 函数调用写法给出可读报错", "撇号" in text, text[:70])
    except Exception as exc:
        check("ODE 函数调用写法给出可读报错", False, "导入失败：%r" % (exc,))

    # 6) 多未知量的解不能以对象形式返回（否则上层显示成 [object Object]）
    try:
        import symbolic
        result = symbolic.dispatch({"op": "solve", "equations": ["x + y = 3", "x - y = 1"],
                                    "unknowns": ["x", "y"]})
        bad = [item for item in result["exact"] if isinstance(item, dict)]
        check("多未知量的精确解已是文本（不再是 [object Object]）", not bad,
              "exact=%r" % (result["exact"][:1],))
    except Exception as exc:
        check("多未知量的精确解已是文本（不再是 [object Object]）", False, "异常：%r" % (exc,))

    # 7) 小量级数值（半导体/工艺题全是 1e-5~1e-19）不许被舍入成 0
    try:
        import symbolic
        tiny = symbolic._numeric(4.298e-5, 3)
        charge = symbolic._numeric(1.602e-19, 3)
        ok = (tiny != 0.0 and abs(tiny / 4.298e-5 - 1.0) < 1e-2
              and abs(charge / 1.602e-19 - 1.0) < 1e-2)
        check("小量级数值不被舍成 0（有效数字而非小数位）", ok,
              "4.298e-5->%r, 1.602e-19->%r" % (tiny, charge))
    except Exception as exc:
        check("小量级数值不被舍成 0（有效数字而非小数位）", False, "异常：%r" % (exc,))

    print("\n%d 项检查，%d 项失败" % (checks, len(failures)))
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
