#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""B2：图面数值格式与几何结点规则用例。"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

from schematic_fmt import fmt_si, fmt_voltage, fmt_current  # noqa: E402

CASES = [
    (1000, "", "1 k"),
    (1000.0, "V", "1 kV"),
    (999.6, "V", "1 kV"),
    (999.4, "Ω", "999 Ω"),
    (0.999, "V", "999 mV"),
    (1234, "Ω", "1.23 kΩ"),
    (4.7e3, "Ω", "4.7 kΩ"),
    (0.008, "A", "8 mA"),
    (0.000008, "A", "8 μA"),
    (0.000120, "A", "120 μA"),
    (-0.00012, "A", "-120 μA"),
    (12, "V", "12 V"),
    (1e-6, "F", "1 μF"),
    (1e-9, "F", "1 nF"),
    (1.5e6, "Ω", "1.5 MΩ"),
    (2.0000001, "V", "2 V"),
    (0, "V", "0 V"),
    (0, "", "0"),
    (470, "Ω", "470 Ω"),
]


def main():
    failures = []
    for value, unit, expected in CASES:
        actual = fmt_si(value, unit)
        ok = actual == expected
        print(("PASS" if ok else "FAIL") + " fmt_si(%r, %r) = %r（期望 %r）"
              % (value, unit, actual, expected))
        if not ok:
            failures.append((value, unit, expected, actual))

    # 词头必须跟单位，不能粘在数字后
    aliases = [fmt_voltage(1.2), fmt_current(0.003)]
    expect_alias = ["1.2 V", "3 mA"]
    ok_alias = aliases == expect_alias
    print(("PASS" if ok_alias else "FAIL") + " 电压/电流便捷函数：%r" % (aliases,))
    if not ok_alias:
        failures.append(("alias", "", expect_alias, aliases))

    # 非有限值必须显式失败，不静默
    try:
        fmt_si(float("nan"), "V")
        refused = False
    except ValueError:
        refused = True
    print(("PASS" if refused else "FAIL") + " 非有限值显式拒绝")
    if not refused:
        failures.append(("nan", "", "ValueError", "silent"))

    total = len(CASES) + 2

    # 白底导出：PNG 四角必须纯白；SVG 必须含白色背景绘制（不是透明）
    import json
    import subprocess
    import tempfile
    spec = {"netlist": [{"type": "V", "name": "V1", "nodes": ["n1", "0"], "value": 10},
                        {"type": "R", "name": "R1", "nodes": ["n1", "0"], "value": 1000}],
            "out": ""}
    with tempfile.TemporaryDirectory() as tmp:
        spec["out"] = os.path.join(tmp, "white.png")
        with open(os.path.join(tmp, "spec.json"), "w", encoding="utf-8") as handle:
            json.dump(spec, handle, ensure_ascii=False)
        stdout_path = os.path.join(tmp, "o.txt")
        stderr_path = os.path.join(tmp, "e.txt")
        with open(stdout_path, "w", encoding="utf-8") as fo, \
                open(stderr_path, "w", encoding="utf-8") as fe:
            subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "schematic.py"),
                            "--spec-json", json.dumps(spec, ensure_ascii=False)],
                           stdout=fo, stderr=fe)
        from PIL import Image
        with Image.open(spec["out"]) as image:
            pixels = [image.convert("RGB").getpixel(corner) for corner in
                      ((0, 0), (image.width - 1, 0), (0, image.height - 1),
                       (image.width - 1, image.height - 1))]
        svg_path = os.path.splitext(spec["out"])[0] + ".svg"
        with open(svg_path, "r", encoding="utf-8") as handle:
            svg_text = handle.read().lower()
    white_ok = all(pixel == (255, 255, 255) for pixel in pixels) and \
        ("#ffffff" in svg_text or "white" in svg_text)
    print(("PASS" if white_ok else "FAIL") + " PNG/SVG 白底（四角=%r）" % (pixels,))
    if not white_ok:
        failures.append(("white", "", "white", pixels))
    total += 1

    print("%d 项检查，%d 项失败" % (total, len(failures)))
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
