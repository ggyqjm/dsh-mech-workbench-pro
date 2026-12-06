#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""reproject.py —— 把 bbox 证据画回图像，生成一张「证据图」。

读图链路的一环：主模型视觉能力强，但它需要**能指认的位置**，
而不是一段「第 2 行右边有个 50」。本脚本是 annotate.py 的薄适配层，
只负责整理条目（归一化 bbox、颜色、重叠错位），实际绘图全部复用
annotate.py 的 box + label + color 能力，不维护第二套画框代码。

颜色约定（与契约一致）：
    绿 green  = 高置信且有 evidence
    黄 yellow = 角度未定 / 低置信
    橙 orange = 无箭头（可能零应力/零载荷）
    红 red    = 规则审计或弱模型报出的可疑点

输入（--spec <json 文件> 或 --spec-json '<json>'）：
    {
      "src": "mech-images/timu-processed.png",
      "items": [
        {"bbox": [0.22,0.42,0.34,0.46], "label": "t1: 80 MPa", "color": "green"},
        {"bbox": [0.55,0.32,0.60,0.36], "label": "τ（无数字）", "color": "red"}
      ],
      "out": "mech-images/timu-annotated.png",
      "legend": true,
      "transform": {"scale": [...], "rotate": 0, "perspective": false}
    }

输出：
    {"ok": true, "out": "...", "count": 2, "colors": {"green": 1, "red": 1},
     "width": 1600, "height": 900, "skipped": []}

transform 目前只用于说明（例如旋转过的图会在 notes 里写明），
坐标换算始终以 src 的像素尺寸为准 —— 因为 bbox 的定义就是「相对返回给主模型的那张图」。
"""

import json
import os
import sys

try:  # 与其它脚本保持一致：Windows 下 stdout 默认是 GBK，会把中文写坏
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

# 以脚本所在目录为准导入 annotate.py（无论从哪个工作目录调用）
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

try:
    import annotate as annotate_mod
except Exception as exc:  # 依赖缺失时也要给出可读原因
    annotate_mod = None
    ANNOTATE_ERROR = str(exc)
else:
    ANNOTATE_ERROR = None


# 颜色语义：green=高置信、yellow=角度/低置信、orange=无箭头、red=可疑。
COLORS = ("green", "yellow", "orange", "red", "blue", "gray")

COLOR_LEGEND = "证据图：绿=高置信 · 黄=角度/低置信 · 橙=无箭头 · 红=可疑"


def emit(obj, code=0):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()
    return code


def fail(message):
    return emit({"ok": False, "error": str(message)}, 1)


def log(message):
    try:
        sys.stderr.write("[reproject] %s\n" % message)
    except Exception:
        pass


def as_list(value):
    return value if isinstance(value, list) else []


def normalize_box(raw):
    """bbox 归一化到 0–1 并排序；不合法返回 None。"""
    if not isinstance(raw, (list, tuple)) or len(raw) < 4:
        return None
    try:
        x0, y0, x1, y1 = (float(raw[i]) for i in range(4))
    except Exception:
        return None
    x0, x1 = sorted((x0, x1))
    y0, y1 = sorted((y0, y1))
    box = [max(0.0, min(1.0, x0)), max(0.0, min(1.0, y0)),
           max(0.0, min(1.0, x1)), max(0.0, min(1.0, y1))]
    # 完全落在图外、或被裁成零面积的框没有证据意义，直接丢掉
    if box[2] - box[0] < 0.002 or box[3] - box[1] < 0.002:
        return None
    return box


def pick_color(raw):
    """颜色：优先 color，其次按 severity 映射；无法识别时退回绿色。"""
    color = str(raw.get("color") or "").strip().lower()
    if color in COLORS:
        return color
    severity = str(raw.get("severity") or "").strip().lower()
    mapped = {"high": "red", "warn": "yellow", "info": "green"}.get(severity)
    return mapped or "green"


def prepare_items(raw_items, skipped):
    """整理条目：归一 bbox、定颜色、按 y 再按 x 排序。

    合不住的条目（非对象、坐标非法、完全在图外）进 skipped，不报错。
    """
    items = []
    for raw in as_list(raw_items):
        if not isinstance(raw, dict):
            skipped.append("条目不是对象，已跳过：%r" % (raw,))
            continue
        label = str(raw.get("label") or "").strip()
        box = normalize_box(raw.get("bbox") or raw.get("at"))
        if not box:
            skipped.append("bbox 缺失、不合法或完全在图外，已跳过：%s"
                           % (label or raw.get("bbox")))
            continue
        items.append({
            "bbox": box,
            "label": label or "未标注",
            "color": pick_color(raw),
            "source": str(raw.get("source") or "").strip(),
        })
    items.sort(key=lambda item: (round(item["bbox"][1], 3), round(item["bbox"][0], 3)))
    return items


def shift_overlaps(items):
    """按 y 排序后，把相邻且重叠的框各自向下错开 0.6% 画幅，避免完全遮盖。"""
    placed = []
    last = None
    for item in items:
        box = list(item["bbox"])
        if last is not None:
            same_row = abs(box[1] - last[1]) < 0.004
            overlap_x = not (box[2] < last[0] or box[0] > last[2])
            if same_row and overlap_x:
                offset = min(0.006, max(0.0, 1.0 - box[3]))
                box = [box[0], box[1] + offset, box[2], min(1.0, box[3] + offset)]
        placed.append([item, box])
        last = box
    return placed


def build_ops(items):
    """把条目翻译成 annotate.py 的 box 操作（编号 + 标签 + 颜色）。"""
    ops = []
    for index, (item, box) in enumerate(shift_overlaps(items), start=1):
        label = item["label"]
        if len(label) > 48:
            label = label[:47] + "…"
        ops.append({
            "op": "box",
            "box": box,
            "label": "%d. %s" % (index, label),
            "color": item["color"],
        })
    return ops


def build_legend(items):
    """右侧图例在薄适配层里退化为底部说明（annotate.note 最多 4 行）。

    每个框左上角已有编号，说明行只补充颜色语义与前几条标签。
    """
    lines = [COLOR_LEGEND]
    for index, item in enumerate(items, start=1):
        if len(lines) >= 4:
            break
        label = item["label"]
        if len(label) > 36:
            label = label[:35] + "…"
        lines.append("%d. %s" % (index, label))
    if len(items) > 3:
        lines[-1] = "共 %d 条证据，编号见各框左上角" % len(items)
    return lines


def run(spec):
    if annotate_mod is None:
        return fail("无法导入 annotate.py，证据图不可用：%s" % ANNOTATE_ERROR)

    src = spec.get("src") or spec.get("image") or spec.get("path")
    if not src:
        return fail("spec 缺少 src（要标注的图片路径）")
    if not os.path.isfile(src):
        return fail("图片不存在：%s" % src)

    skipped = []
    items = prepare_items(spec.get("items") or spec.get("boxes"), skipped)
    if not items:
        return fail("没有可标注的 bbox 条目（items 为空或坐标不合法）：%s"
                    % ("；".join(skipped) if skipped else "items 未提供"))

    out = spec.get("out")
    if not out:
        root, ext = os.path.splitext(src)
        out = root + "-annotated" + (ext or ".png")

    annotate_spec = {
        "src": src,
        "out": out,
        "ops": build_ops(items),
    }
    if spec.get("legend", True) is not False:
        annotate_spec["note"] = build_legend(items)

    try:
        result = annotate_mod.annotate(annotate_spec)
    except Exception as exc:
        return fail("绘制证据图失败：%s" % exc)

    colors = {}
    for item in items:
        colors[item["color"]] = colors.get(item["color"], 0) + 1

    notes = []
    transform = spec.get("transform")
    if isinstance(transform, dict):
        rotate = transform.get("rotate")
        if isinstance(rotate, (int, float)) and abs(rotate) >= 0.5:
            notes.append("主图相对原图旋转了 %.1f°，bbox 已按主图像素绘制" % rotate)
        if transform.get("perspective"):
            notes.append("主图做过透视校正，bbox 已按主图像素绘制")

    return {
        "ok": True,
        "out": result.get("out") or os.path.abspath(out),
        "count": len(items),
        "colors": colors,
        "width": result.get("width"),
        "height": result.get("height"),
        "notes": notes,
        "skipped": skipped,
        # 字体缺失等非致命问题由 annotate 返回，这里原样透传（不吞掉）。
        "warnings": result.get("warnings") or [],
    }


def load_spec(argv):
    """解析 CLI：--spec / --spec-json 走通用契约。"""
    spec_path = None
    spec_json = None
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg == "--spec":
            i += 1
            if i >= len(argv):
                raise ValueError("--spec 后面缺少文件路径")
            spec_path = argv[i]
        elif arg.startswith("--spec="):
            spec_path = arg.split("=", 1)[1]
        elif arg == "--spec-json":
            i += 1
            if i >= len(argv):
                raise ValueError("--spec-json 后面缺少 JSON 内容")
            spec_json = argv[i]
        elif arg.startswith("--spec-json="):
            spec_json = arg.split("=", 1)[1]
        else:
            raise ValueError("未知参数 %r" % arg)
        i += 1

    spec = {}
    if spec_json is not None:
        try:
            spec = json.loads(spec_json)
        except Exception as exc:
            raise ValueError("--spec-json 不是合法 JSON：%s" % exc)
    elif spec_path is not None:
        if not os.path.isfile(spec_path):
            raise ValueError("spec 文件不存在：%s" % spec_path)
        try:
            with open(spec_path, "r", encoding="utf-8-sig") as handle:
                spec = json.load(handle)
        except Exception as exc:
            raise ValueError("spec 文件解析失败：%s" % exc)

    if not isinstance(spec, dict):
        raise ValueError("spec 必须是一个 JSON 对象")
    return spec


def main(argv):
    try:
        spec = load_spec(argv)
    except Exception as exc:
        return fail(exc)
    try:
        result = run(spec)
    except Exception as exc:
        log("失败：%s" % exc)
        return fail(exc)
    return emit(result, 0 if result.get("ok") else 1)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
