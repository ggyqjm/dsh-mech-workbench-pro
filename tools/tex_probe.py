#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Z1-C：TikZ 工具链体检（引擎 / 缓存 / 离线编译一张样图）。

用法：
  python tools/tex_probe.py --toolchain   # 三段体检，退出码 0=全绿 / 2=引擎段挂 / 3=缓存或编译段挂
  python tools/tex_probe.py --json        # 三段结果以 JSON 输出（供门吃）

三段判据（写死，不许放宽）：
  1 引擎段：tectonic 可发现（env → 随包 → PATH）且 --version 含 "Tectonic 0.17"。
  2 缓存段：tex-cache 可发现且 bundles/ 非空。
  3 编译段：compile_tex 走 -C（only-cached）离线编译探针图成功，
    fetched 必须=false（联网取包不算离线绿）、page_cm 长边 6±0.3cm、PNG ≥800px。
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import tikz_toolchain as tt   # noqa: E402

PROBE_TEX = (
    "\\documentclass[border=2pt]{standalone}\n"
    "\\usepackage[european]{circuitikz}\n"
    "\\begin{document}\n"
    "\\scalebox{1.0000}{%\n"
    "\\begin{circuitikz}[x=1cm,y=1cm]\n"
    "  \\ctikzset{bipoles/length=1cm}\n"
    "  \\draw (0,0) to[R, l=$R_{1}$, a=$1\\,\\mathrm{k\\Omega}$] (2,0);\n"
    "  \\draw (2,0) to[C, l=$C_{1}$, a=$10\\,\\mathrm{\\mu F}$] (2,-2);\n"
    "  \\draw (2,-2) -- (0,-2);\n"
    "  \\draw (0,-2) to[V] (0,0);\n"
    "\\end{circuitikz}}\n"
    "\\end{document}\n"
)


def probe_engine():
    engine = tt.find_tectonic()
    segment = {"segment": "engine", "found": bool(engine["path"]),
               "source": engine["source"], "path": engine["path"]}
    if engine["path"]:
        try:
            import subprocess
            proc = subprocess.run([engine["path"], "--version"], capture_output=True,
                                  text=True, timeout=30, shell=False)
            version = (proc.stdout or proc.stderr or "").strip()
            segment["version"] = version
            segment["ok"] = "0.17" in version
        except Exception as exc:
            segment["ok"] = False
            segment["error"] = str(exc)
    else:
        segment["ok"] = False
    return segment


def probe_cache():
    cache = tt.find_tex_cache()
    return {"segment": "cache", "path": cache["path"], "source": cache["source"],
            "has_bundles": cache["has_bundles"],
            "ok": bool(cache["path"]) and bool(cache["has_bundles"])}


def probe_compile():
    try:
        info = tt.compile_tex(PROBE_TEX, "tex_probe", 6.0)
    except tt.ToolchainError as exc:
        return {"segment": "compile", "ok": False, "error_code": exc.code,
                "error": exc.message, "detail": (exc.detail or "")[-600:]}
    offline_ok = (info["fetched"] is False
                  and 5.7 <= max(info["page_cm"]["w"], info["page_cm"]["h"]) <= 6.3
                  and info["png_w"] >= 800)
    return {"segment": "compile", "ok": offline_ok,
            "fetched": info["fetched"], "page_cm": info["page_cm"],
            "png": [info["png_w"], info["png_h"]],
            "png_path": info["png"], "svg_path": info["svg"]}

def run_toolchain_probe(as_json=False):
    segments = [probe_engine(), probe_cache(), probe_compile()]
    if as_json:
        sys.stdout.write(json.dumps(segments, ensure_ascii=False, indent=2) + "\n")
    else:
        print("=" * 70)
        print("TikZ 工具链三段体检（tex_probe --toolchain）")
        print("=" * 70)
        for seg in segments:
            verdict = "PASS" if seg.get("ok") else "FAIL"
            print("[%s] %s 段： %s" % (verdict, seg["segment"],
                                       {k: v for k, v in seg.items()
                                        if k not in ("segment", "ok")}))
    codes = [seg.get("ok") for seg in segments]
    if not codes[0]:
        return 2
    if not codes[1] or not codes[2]:
        return 3
    return 0


def main(argv):
    if "--toolchain" in argv or "--json" in argv:
        return run_toolchain_probe(as_json="--json" in argv)
    # 无参数 = 老行为（self-check 一张样图），保持向后兼容
    info = probe_compile()
    print(json.dumps(info, ensure_ascii=False, indent=2))
    return 0 if info.get("ok") else 3


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
