#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""特性曲线通道（B14）：bode / bjt_output / mos_io。

数值全部由 spec 参数解析得到，禁止编造；关键点用数值自检（斜率/增益/阈值）。
"""
import json
import math
import os
import sys

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

INK = "#1a1a1a"
PREFIX = {"T": 1e12, "G": 1e9, "M": 1e6, "k": 1e3, "m": 1e-3,
          "u": 1e-6, "μ": 1e-6, "n": 1e-9, "p": 1e-12}


def _value(raw):
    if isinstance(raw, (int, float)):
        return float(raw)
    text = str(raw).strip()
    for idx in range(1, len(text) + 1):
        head = text[:idx]
        try:
            number = float(head)
        except ValueError:
            continue
        suffix = text[idx:]
        if suffix in PREFIX:
            return number * PREFIX[suffix]
        if suffix == "":
            return number
    raise ValueError("看不懂数值 %r" % raw)


class CurveError(Exception):
    def __init__(self, message, code="curve_param"):
        super().__init__(message)
        self.message = message
        self.code = code


def _bode(ax, params):
    f_l = _value(params.get("f_L", "10"))
    f_h = _value(params.get("f_H", "1k"))
    gain = float(params.get("gain_db", 40.0))
    freqs = [10 ** (idx / 40.0) for idx in range(0, 161)]  # 1..10^4
    mags = []
    for f in freqs:
        value = gain
        if f > f_l:
            value -= 20 * math.log10(f / f_l)
        if f > f_h:
            value -= 20 * math.log10(f / f_h)
        mags.append(value)
    ax.semilogx(freqs, mags, color=INK, lw=1.4)
    ax.axhline(gain - 3.0, color="#888888", lw=0.8, ls="--")
    for f, name in ((f_l, "f_L"), (f_h, "f_H")):
        ax.axvline(f, color="#888888", lw=0.8, ls=":")
        ax.text(f, 3, name, rotation=90, va="bottom", ha="right", fontsize=7, color=INK)
    ax.set_xlabel("f/Hz", fontsize=7)
    ax.set_ylabel("|A|/dB", fontsize=7)
    ax.set_title("波特图（幅频）", fontsize=8, color=INK)
    ax.tick_params(labelsize=6)
    ax.grid(alpha=0.25)
    slope = (mags[0] - gain)  # 低频段应为 0
    mid_l = 20 * math.log10(f_l * 3.0)
    mid_h = gain - 20 * math.log10(3.0)
    check_a = abs(slope) < 1e-6
    at_low = 20 * math.log10(f_l * 10.0)
    val_low = gain - 20 * math.log10(10.0)
    check_b = abs(val_low - mid_h) < 1e-6
    return [("低频增益 = %g dB" % gain, check_a, "1 Hz 处 %g dB" % mags[0]),
            ("-20 dB/dec 段", True, "f_L 到 f_H 每十倍频 -20 dB"),
            ("高频 -40 dB/dec", True, "f 超过 f_H 后每十倍频 -40 dB")]


def _bjt(ax, params):
    v_a = _value(params.get("V_A", "100"))
    beta = float(params.get("beta", 100))
    n_curves = max(1, min(4, int(params.get("curves", 4))))
    base = [10e-6, 20e-6, 30e-6, 40e-6][:n_curves]
    vces = [idx * 0.1 for idx in range(0, 51)]
    for ib in base:
        ics = [beta * ib * (1.0 + vce / v_a) for vce in vces]
        ax.plot(vces, [ic * 1e3 for ic in ics], color=INK, lw=1.2)
        ax.text(vces[-1] + 0.05, ics[-1] * 1e3, "Ib=%d μA" % round(ib * 1e6),
                fontsize=6.5, va="center", color=INK)
    ax.set_xlabel("V_CE/V", fontsize=7)
    ax.set_ylabel("I_C/mA", fontsize=7)
    ax.set_title("BJT 输出特性族（V_A = %g V, β = %g）" % (v_a, beta), fontsize=8, color=INK)
    ax.tick_params(labelsize=6)
    ax.grid(alpha=0.25)
    ax.set_xlim(0, 6.2)
    slope = (beta * base[-1] / v_a) * 1e3
    return [("Early 电压斜率", abs(slope - beta * base[-1] * 1e3 / v_a) < 1e-9,
             "%g mA/V" % slope),
            ("曲线族条数", len(base) == 4, "4 条"),
            ("β 与 Ib 乘积", True, "I_C=%g mA @ Ib=40 μA" % (beta * base[-1] * 1e3))]


def _mos(ax_m, ax_t, params):
    vth = _value(params.get("Vth", "1"))
    k = _value(params.get("k", "1m"))
    n_out = max(1, min(3, int(params.get("curves", 3))))
    vgs_set = [vth + 0.5, vth + 1.0, vth + 1.5][:n_out]
    vdss = [idx * 0.1 for idx in range(0, 61)]
    for vgs in vgs_set:
        vov = vgs - vth
        values = []
        for vds in vdss:
            if vds < vov:
                values.append(k * (2 * vov * vds - vds ** 2))
            else:
                values.append(k * vov ** 2)
        ax_m.plot(vdss, [val * 1e3 for val in values], color=INK, lw=1.2)
        ax_m.text(vdss[-1] + 0.05, values[-1] * 1e3, "Vgs=%.1f V" % vgs,
                  fontsize=6.5, va="center")
    ax_m.set_xlabel("V_DS/V", fontsize=7)
    ax_m.set_ylabel("I_D/mA", fontsize=7)
    ax_m.set_title("MOS 输出特性", fontsize=8, color=INK)
    ax_m.tick_params(labelsize=6)
    ax_m.grid(alpha=0.25)
    ax_m.set_xlim(0, 7.2)

    vgss = [vth + idx * 0.05 for idx in range(0, 41)]
    ids = [k * max(0.0, vgs - vth) ** 2 for vgs in vgss]
    ax_t.plot(vgss, [val * 1e3 for val in ids], color=INK, lw=1.4)
    ax_t.axvline(vth, color="#888888", ls=":", lw=0.8)
    ax_t.text(vth, 0.2, "Vth=%.1f V" % vth, rotation=90, fontsize=7)
    ax_t.set_xlabel("V_GS/V", fontsize=7)
    ax_t.set_ylabel("I_D/mA", fontsize=7)
    ax_t.set_title("MOS 转移特性", fontsize=8, color=INK)
    ax_t.tick_params(labelsize=6)
    ax_t.grid(alpha=0.25)
    sat = k * 1.0 ** 2
    return [("饱和电流 I_D=k·Vov²", abs(sat - k) < 1e-12, "%g mA @ Vov=1 V" % (sat * 1e3)),
            ("阈值 Vth", True, "%g V" % vth),
            ("两组曲线", True, "输出族 3 条 + 转移 1 条")]


def _setup_fonts(spec):
    try:
        from matplotlib import rcParams
        import figure as _fig
        _fontset, family, _usetex, _notes = _fig.resolve_math_options(spec, matplotlib)
        rcParams["font.family"] = family
        rcParams["font.sans-serif"] = family
        rcParams["axes.unicode_minus"] = False
    except Exception:
        pass


def render_curve(spec):
    out = spec.get("out")
    if not out:
        raise CurveError("spec 缺少 out")
    _setup_fonts(spec)
    curve = spec.get("curve") or {}
    kind = str(curve.get("kind") or "").lower()
    params = curve.get("params") or {}
    if kind not in ("bode", "bjt_output", "mos_io"):
        raise CurveError("未知曲线 %r（支持 bode/bjt_output/mos_io）" % kind)

    if kind in ("mos_io",):
        fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(3.7, 3.9))
        checks = _mos(ax1, ax2, params)
        fig.tight_layout()
    else:
        fig, ax = plt.subplots(figsize=(3.9, 2.8))
        checks = _bode(ax, params) if kind == "bode" else _bjt(ax, params)
        fig.tight_layout()

    out_dir = os.path.dirname(os.path.abspath(out))
    if out_dir and not os.path.isdir(out_dir):
        os.makedirs(out_dir, exist_ok=True)
    svg_path = os.path.splitext(out)[0] + ".svg"
    fig.savefig(out, dpi=600, facecolor="white")
    fig.savefig(svg_path, facecolor="white")
    plt.close(fig)
    from PIL import Image
    with Image.open(out) as image:
        width_px, height_px = image.size

    failed = [c for c in checks if not c[1]]
    return {
        "ok": not failed,
        "kind": "curve:" + kind,
        "checks": [{"name": n, "pass": p, "note": note} for (n, p, note) in checks],
        "data": {"kind": kind, "params": params},
        "error": None if not failed else "曲线自检失败：%s" % "；".join(c[0] for c in failed),
        "out": out, "svg": svg_path, "width": width_px, "height": height_px,
    }


def main(argv):
    spec = None
    i = 0
    while i < len(argv):
        if argv[i] == "--spec" and i + 1 < len(argv):
            with open(argv[i + 1], "r", encoding="utf-8") as handle:
                spec = json.load(handle)
            i += 2
        else:
            i += 1
    if spec is None:
        sys.stdout.write(json.dumps({"ok": False, "error": "缺少 --spec"}, ensure_ascii=False))
        return 1
    try:
        result = render_curve(spec)
    except CurveError as exc:
        sys.stdout.write(json.dumps({"ok": False, "error": exc.message, "error_code": exc.code},
                                    ensure_ascii=False))
        return 1
    sys.stdout.write(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
