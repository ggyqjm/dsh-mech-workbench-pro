# -*- coding: utf-8 -*-
"""扩展画图内核模板：figure preset/series 或 schematic engine。"""
import json
import os
import sys


def _extent(series):
    values = [float(v) for v in (series.get("values") or [])]
    return [0.0, float(max(len(values), 1))], [0.0, max([0.0] + values) or 1.0]


def _mpl(ctx):
    values = [float(v) for v in (ctx.series.get("values") or [])]
    xs = [i + 0.5 for i in range(len(values))]
    ctx.ax.bar(xs, values, width=0.6, color=ctx.color, alpha=ctx.alpha, label=ctx.label)


def _pillow(ctx):
    values = [float(v) for v in (ctx.series.get("values") or [])]
    count = max(len(values), 1)
    step = (float(ctx.xlim[1]) - float(ctx.xlim[0])) / count
    for index, value in enumerate(values):
        x0 = ctx.px(ctx.xlim[0] + index * step + step * 0.2)
        x1 = ctx.px(ctx.xlim[0] + (index + 1) * step - step * 0.2)
        y0, y1 = ctx.py(0.0), ctx.py(value)
        ctx.draw.rectangle([min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)], fill=ctx.color)


def _expand(panel):
    return {
        "axes": [{"title": panel.get("title") or "example_bars", "series": [{
            "kind": "example_bars", "values": panel.get("values") or [1, 2, 3], "label": "示例柱",
        }]}],
        "title": panel.get("main_title") or "扩展预设",
    }


def register(api):
    # 三选一或同时注册：
    api.add_preset("example_bars", _expand, consumed_keys=("values", "main_title"))
    api.add_series("example_bars", matplotlib=_mpl, pillow=_pillow, extent=_extent)
    # api.add_engine("my_engine", renderer, aliases=("my",))


def main(argv):
    """独立工具入口（manifest.tool 存在时由插件调用）：读取 --spec，输出 JSON + out 图片。"""
    spec_path = argv[argv.index("--spec") + 1]
    with open(spec_path, "r", encoding="utf-8") as handle:
        spec = json.load(handle)
    out = spec.get("out")
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, "wb") as handle:
        handle.write(b"\x89PNG\r\n\x1a\n")
    sys.stdout.write(json.dumps({"ok": True, "out": out, "summary": "example drawing ok"}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
