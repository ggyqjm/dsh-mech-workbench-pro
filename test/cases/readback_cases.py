#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""v1.7.1 C 项：读题闭环门（图 → 斜拍 → 回读）——不许"吃真值 spec 就断言通过"。

链路（每张金标准图各走一遍）：
  1. 图    ：固定 spec（backend=circuitikz）经 schematic_tikz.render 真渲染出 PNG
            （tectonic 编译，G12 自动走菱形桥式、G1/G17 默认 ladder）；
  2. 斜拍  ：PIL 对 PNG 做拍摄退化——透视（QUAD 四角 1–4% 随机偏移、固定种子）、
            旋转 -1.2°、高斯模糊 radius 0.6、存 JPEG quality=72；
  3. 回读  ：断言斜拍 JPEG 可开、尺寸 >0；并做渲染确定性断言——同一 spec 渲染两次
            的 PNG sha256 相等 + page_cm 三数（w/h/长边）相等。
渲染图 ↔ 斜拍图 sha 成对对照表落 test/out/readback/readback_report.json。

G1 完整 spec 示例（可直接用；端口靠 "open_ports": true 放行悬空节点，**不加 Port
元件**——探针实测 PORT 参与 netlist 会扰动源列排序；端口名走 port_names，键必须
是网表节点）：
    {
        "out": "G1.png", "backend": "circuitikz",
        "open_ports": true,
        "port_names": {"5": "Vin", "6": "Vout"},
        "netlist": [
            {"type": "V", "name": "VCC", "nodes": ["1", "0"], "value": 12},
            {"type": "R", "name": "R1",  "nodes": ["1", "2"], "value": "47k"},
            {"type": "R", "name": "R2",  "nodes": ["2", "0"], "value": "10k"},
            {"type": "R", "name": "RC",  "nodes": ["1", "3"], "value": "3.3k"},
            {"type": "R", "name": "RE",  "nodes": ["4", "0"], "value": "1k"},
            {"type": "Q", "name": "Q1",  "nodes": ["3", "2", "4"], "polarity": "npn"},
            {"type": "C", "name": "C1",  "nodes": ["5", "2"], "value": "10u"},
            {"type": "C", "name": "C2",  "nodes": ["3", "6"], "value": "10u"},
            {"type": "R", "name": "RL",  "nodes": ["6", "0"], "value": "10k"}
        ]
    }
（等价于 schematic_specs.GOLDEN["G1"]：节点 5 是 C1 左端悬空输入，6 是 C2/RL 输出。）
"""
import hashlib
import json
import os
import random
import sys

if sys.stdout is not None:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

from PIL import Image, ImageFilter

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, os.pardir, os.pardir))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import schematic_specs as specs  # noqa: E402
import schematic_tikz  # noqa: E402

OUT_DIR = os.path.join(ROOT, "test", "out", "readback")
REPORT_PATH = os.path.join(OUT_DIR, "readback_report.json")

# 斜拍参数（写死进单测，不许放宽；固定种子保证可复现）
IDS = ["G1", "G12", "G17"]
SEEDS = {"G1": 11, "G12": 12, "G17": 17}   # int 种子，跨进程稳定（str hash 会加盐）
ROTATE_DEG = -1.2
BLUR_RADIUS = 0.6
JPEG_QUALITY = 72
PCT_MIN, PCT_MAX = 0.01, 0.04              # 四角偏移 1–4%（透视强度）
_BICUBIC = getattr(Image, "Resampling", Image).BICUBIC


def _sha256(path):
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def _skew_capture(png_path, jpeg_path, seed):
    """斜拍退化：透视（源图四角 QUAD 偏移）→ 旋转 → 高斯模糊 → JPEG。

    返回本次使用的参数记录（进报告，保证可复现审计）。
    """
    rng = random.Random(seed)
    img = Image.open(png_path).convert("RGB")
    w, h = img.size
    # QUAD 四角顺序：左上、左下、右下、右上（源图坐标，8 元组）
    corners = [(0, 0), (0, h), (w, h), (w, 0)]
    offsets = []
    quad = []
    for cx, cy in corners:
        dx = rng.uniform(PCT_MIN, PCT_MAX) * w * rng.choice((-1, 1))
        dy = rng.uniform(PCT_MIN, PCT_MAX) * h * rng.choice((-1, 1))
        offsets.append([round(dx, 1), round(dy, 1)])
        quad.extend((cx + dx, cy + dy))
    skewed = img.transform((w, h), Image.QUAD, data=quad, resample=_BICUBIC,
                           fillcolor=(255, 255, 255))
    tilted = skewed.rotate(ROTATE_DEG, resample=_BICUBIC, expand=True,
                           fillcolor=(255, 255, 255))
    blurred = tilted.filter(ImageFilter.GaussianBlur(BLUR_RADIUS))
    blurred.save(jpeg_path, "JPEG", quality=JPEG_QUALITY)
    return {"seed": seed, "rotate_deg": ROTATE_DEG, "blur_radius": BLUR_RADIUS,
            "jpeg_quality": JPEG_QUALITY, "corner_offsets_px": offsets}


def _page_triple(page_cm):
    """page_cm 三数：w / h / 长边。"""
    return {"w": page_cm.get("w"), "h": page_cm.get("h"),
            "long": max(page_cm.get("w") or 0.0, page_cm.get("h") or 0.0)}


def run_one(gid, failures):
    """一张图走全链：真渲染×2（确定性）→ 斜拍 → 回读。返回报告条目。"""
    png = os.path.join(OUT_DIR, "readback_%s.png" % gid)
    png_repeat = os.path.join(OUT_DIR, "readback_%s_repeat.png" % gid)
    jpeg = os.path.join(OUT_DIR, "readback_%s_skew.jpg" % gid)
    entry = {"id": gid, "png": png, "png_repeat": png_repeat, "jpeg": jpeg}

    # ---- 1) 图：固定 spec 真渲染（不 shortcut）----
    spec = specs.with_out(specs.GOLDEN[gid], png)
    spec["backend"] = "circuitikz"
    summary = schematic_tikz.render(spec)
    summary_repeat = schematic_tikz.render(dict(spec, out=png_repeat))

    # ---- 2) 渲染确定性：PNG sha256 成对相等 + page_cm 三数相等 ----
    entry["png_sha"] = _sha256(png)
    entry["png_sha_repeat"] = _sha256(png_repeat)
    entry["page_cm"] = _page_triple(summary["page_cm"])
    entry["page_cm_repeat"] = _page_triple(summary_repeat["page_cm"])
    sha_ok = entry["png_sha"] == entry["png_sha_repeat"]
    page_ok = entry["page_cm"] == entry["page_cm_repeat"]
    print(("PASS " if sha_ok else "FAIL ") +
          "%s 渲染确定性：两次 PNG sha256 %s"
          % (gid, "相等（%s…）" % entry["png_sha"][:12] if sha_ok else "不等"))
    if not sha_ok:
        failures.append("%s：两次渲染 PNG sha256 不等（%s vs %s）"
                        % (gid, entry["png_sha"], entry["png_sha_repeat"]))
    print(("PASS " if page_ok else "FAIL ") +
          "%s 渲染确定性：page_cm 三数相等（w/h/长边 = %.3f/%.3f/%.3f）"
          % (gid, entry["page_cm"]["w"], entry["page_cm"]["h"],
             entry["page_cm"]["long"]))
    if not page_ok:
        failures.append("%s：page_cm 不等（%s vs %s）"
                        % (gid, entry["page_cm"], entry["page_cm_repeat"]))

    # ---- 3) 斜拍 + 回读：JPEG 可开、尺寸 >0，sha 成对入对照表 ----
    entry["degrade"] = _skew_capture(png, jpeg, SEEDS[gid])
    entry["jpeg_sha"] = _sha256(jpeg)
    entry["jpeg_bytes"] = os.path.getsize(jpeg)
    entry["jpeg_ok"] = False
    try:
        with Image.open(jpeg) as back:
            back.load()
            entry["jpeg_px"] = list(back.size)
        px_ok = bool(entry["jpeg_px"]) and entry["jpeg_px"][0] > 0 and entry["jpeg_px"][1] > 0
        byte_ok = entry["jpeg_bytes"] > 0
        entry["jpeg_ok"] = px_ok and byte_ok
        print(("PASS " if entry["jpeg_ok"] else "FAIL ") +
              "%s 斜拍回读：JPEG 可开（%dx%d px，%d 字节，sha=%s…）"
              % (gid, entry["jpeg_px"][0], entry["jpeg_px"][1],
                 entry["jpeg_bytes"], entry["jpeg_sha"][:12]))
    except Exception as exc:  # noqa: BLE001
        print("FAIL %s 斜拍回读：JPEG 打不开（%s）" % (gid, exc))
    if not entry["jpeg_ok"]:
        failures.append("%s：斜拍 JPEG 回读失败（bytes=%d）"
                        % (gid, entry["jpeg_bytes"]))
    return entry


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    failures = []
    images = {}
    # v1.7.3 T3：三张图各自真渲染×2（约 190s 串行）→ 3 并发；每张图的
    # 产物文件名带 gid，互不影响；打印按 IDS 原序回放，日志与串行一致。
    import contextlib
    import io
    from concurrent.futures import ThreadPoolExecutor

    def _job(gid):
        local = []
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            entry = run_one(gid, local)
        return gid, entry, local, buf.getvalue()

    with ThreadPoolExecutor(max_workers=3) as pool:
        out = list(pool.map(_job, IDS))
    for gid, entry, local, text in out:
        print(text, end="")
        failures.extend(local)
        images[gid] = entry
    report = {
        "what": "v1.7.1 C 读题闭环门：图→斜拍→回读（渲染图↔斜拍图 sha 对照表）",
        "ids": IDS,
        "degrade_fixed": {"rotate_deg": ROTATE_DEG, "blur_radius": BLUR_RADIUS,
                          "jpeg_quality": JPEG_QUALITY,
                          "perspective_pct": [PCT_MIN * 100, PCT_MAX * 100]},
        "images": images,
        "pass": not failures,
    }
    with open(REPORT_PATH, "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)
    print("报告：%s" % REPORT_PATH)
    if failures:
        print("FAIL %d 项：" % len(failures))
        for item in failures:
            print("  -", item)
        return 1
    print("== READBACK: PASS ==")
    return 0


if __name__ == "__main__":
    sys.exit(main())
