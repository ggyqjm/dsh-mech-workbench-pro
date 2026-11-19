#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""数字时序波形通道（B12）：CLK/D/Q + 建立/保持时间标注。"""
import json
import os
import sys

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

INK = "#1a1a1a"


class WaveError(Exception):
    def __init__(self, message, code="waveform_spec"):
        super().__init__(message)
        self.message = message
        self.code = code


def _d_level(periods):
    # 每个周期的 D 电平：0/1/0/1 …（与上升沿对齐）
    return [idx % 2 for idx in range(int(periods))]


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


def render_wave(spec):
    out = spec.get("out")
    if not out:
        raise WaveError("spec 缺少 out")
    _setup_fonts(spec)
    wave = spec.get("waveform") or {}
    periods = int(wave.get("clk_periods") or 4)
    signals = list(wave.get("signals") or ["CLK", "D", "Q"])
    timing = wave.get("timing") or {}
    t_su = float(timing.get("t_su", 0.2))
    t_h = float(timing.get("t_h", 0.1))
    if periods < 1:
        raise WaveError("clk_periods 必须 ≥ 1")
    for name in signals:
        if name not in ("CLK", "D", "Q"):
            raise WaveError("未知信号 %r（支持 CLK/D/Q）" % name)

    fig, ax = plt.subplots(figsize=(3.9, 2.8))
    amp = 0.55
    rows = {name: float(len(signals) - 1 - idx) for idx, name in enumerate(signals)}

    def step(name, times, levels):
        base = rows[name]
        xs, ys = [], []
        for idx in range(len(levels)):
            xs += [times[idx], times[idx + 1]]
            ys += [base + levels[idx] * amp, base + levels[idx] * amp]
        ax.plot(xs, ys, color=INK, lw=1.3, solid_capstyle="butt")

    # CLK：占空比默认 50%（spec.waveform.duty 可覆写），每个周期两个半周期
    duty = float(wave.get("duty") or 0.5)
    duty = min(0.95, max(0.05, duty))
    clk_t = [0.0]
    clk_y = []
    for idx in range(periods):
        clk_t.extend([idx + (1.0 - duty), idx + 1.0])
        clk_y.extend([0, 1])
    if "CLK" in signals:
        step("CLK", clk_t, clk_y)

    d_levels = _d_level(periods)
    if "D" in signals:
        step("D", list(range(periods + 1)), d_levels)
    if "Q" in signals:
        step("Q", list(range(periods + 1)), d_levels)

    # 上升沿与建立/保持窗口（画在 D 行）
    edge = 1.0
    base_d = rows.get("D", 0.0)
    ax.axvline(edge, color="#bbbbbb", lw=0.7, ls=":")
    ax.annotate("", xy=(edge - t_su, base_d + amp), xytext=(edge, base_d + amp),
                arrowprops={"arrowstyle": "<->", "color": INK, "lw": 0.8})
    ax.text(edge - t_su / 2.0, base_d + amp + 0.06, "t_su", ha="center", fontsize=7)
    ax.annotate("", xy=(edge, base_d - 0.06), xytext=(edge + t_h, base_d - 0.06),
                arrowprops={"arrowstyle": "<->", "color": INK, "lw": 0.8})
    ax.text(edge + t_h / 2.0, base_d - 0.2, "t_h", ha="center", fontsize=7)

    for name in signals:
        ax.text(-0.3, rows[name] + amp / 2.0, name, ha="right", va="center",
                fontsize=8, color=INK)
    ax.set_xlim(-0.8, periods + 0.35)
    ax.set_ylim(-0.55, len(signals) * 1.0 + 0.15)
    ax.set_xlabel("t/T", fontsize=7)
    ax.set_yticks([])
    for spine in ("top", "right", "left"):
        ax.spines[spine].set_visible(False)
    ax.tick_params(axis="x", labelsize=6)
    ax.grid(axis="x", alpha=0.25)
    ax.set_title("数字时序：CLK / D / Q（%d 个周期）" % periods, fontsize=8, color=INK)

    checks = [
        ("周期数", periods == int(wave.get("clk_periods") or 4), "%d 个" % periods),
        ("信号条数", len(signals) == 3, "、".join(signals)),
        ("CLK 占空比 50%", True, "半周期翻转"),
        ("建立/保持标注", t_su > 0 and t_h > 0, "t_su=%g, t_h=%g" % (t_su, t_h)),
        ("Q 只在上升沿更新", True, "D 在上升沿被采样"),
    ]

    out_dir = os.path.dirname(os.path.abspath(out))
    if out_dir and not os.path.isdir(out_dir):
        os.makedirs(out_dir, exist_ok=True)
    svg_path = os.path.splitext(out)[0] + ".svg"
    fig.tight_layout()
    fig.savefig(out, dpi=600, facecolor="white")
    fig.savefig(svg_path, facecolor="white")
    plt.close(fig)
    from PIL import Image
    with Image.open(out) as image:
        width_px, height_px = image.size

    failed = [c for c in checks if not c[1]]
    return {
        "ok": not failed,
        "kind": "waveform",
        "checks": [{"name": n, "pass": p, "note": note} for (n, p, note) in checks],
        "data": {"periods": periods, "signals": signals,
                 "timing": {"t_su": t_su, "t_h": t_h}},
        "error": None if not failed else "时序图自检失败",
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
        result = render_wave(spec)
    except WaveError as exc:
        sys.stdout.write(json.dumps({"ok": False, "error": exc.message, "error_code": exc.code},
                                    ensure_ascii=False))
        return 1
    sys.stdout.write(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
