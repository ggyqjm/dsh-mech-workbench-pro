#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""B21-3 单测：特殊类型逐个渲染并断言图元集合（任务书 §B21-3）。

每个用例：真实 GOLDEN spec → embed → emit_tikz →
  A. tex 结构断言（宏/内部符号/端子锚点/引线正交）
  B. tectonic 编译成功（circuitikz 接受全部宏）
  C. PDF 文本层断言（内部符号可读：& ∇ D CTR MUX Σ > 脚名）

断言的是"画的是什么"（H7 符号正确 + MUX 不坍缩 + Sum sign 一致），
编译成功同时证明 circuitikz 接受新宏（cI/dipchip/矩形门）。
"""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "test" / "cases"))
sys.path.insert(0, str(ROOT / "tools"))
# v1.7.2 T3（解释器自适应）：pymupdf 等随包依赖在 .pylibs——与
# tools/tikz_toolchain._import_pymupdf 同一条 vendor 链（判据不变）。
_PYLIBS = ROOT / ".pylibs"
if _PYLIBS.is_dir() and str(_PYLIBS) not in sys.path:
    sys.path.insert(0, str(_PYLIBS))

import schematic_grid as grid  # noqa: E402
import schematic_specs as specs  # noqa: E402
import schematic_v2 as v2  # noqa: E402
from tikz_emit import emit_tikz  # noqa: E402

def _default_tectonic():
    """跨平台默认引擎路径：Linux/macOS 是 tectonic，Windows 是 tectonic.exe。"""
    base = ROOT / "tools" / "bin" / "tectonic"
    for name in ("tectonic", "tectonic.exe"):
        candidate = base / name
        if candidate.is_file():
            return candidate
    return base / ("tectonic.exe" if os.name == "nt" else "tectonic")


TECTONIC = Path(os.environ.get("MECH_TECTONIC") or _default_tectonic())
TEX_CACHE = Path(os.environ.get("MECH_TEX_CACHE")
                 or ROOT / "tools" / "tex-cache")
OUT = ROOT / "test" / "out" / "b21" / "symbols"

CHECKS = 0
FAILURES = []


def check(name, ok, note=""):
    global CHECKS
    CHECKS += 1
    print("%-4s %-52s %s" % ("PASS" if ok else "FAIL", name, str(note)[:90]))
    if not ok:
        FAILURES.append(name)


def build(cid):
    spec = dict(specs.GOLDEN[cid])
    elements = v2.parse_netlist(spec)
    kw = {"pitch": 2.0}
    if cid == "G12":
        kw["bridge_style"] = "diamond"
    return spec, elements, grid.embed(elements, spec, **kw)


def compile_tex(cid, tex):
    d = OUT / cid
    d.mkdir(parents=True, exist_ok=True)
    tex_path = d / (cid + ".tex")
    tex_path.write_text(tex, encoding="utf-8")
    # v1.7.1：TEMP/TMP 固定到 repo 下 tex-cache/tmp（同 tikz_cases——AppData
    # 安全策略间歇性拦截 os error 5，导致偶发"无 PDF"）。
    _REPO_TMP = str(TEX_CACHE.parent / "tmp")
    os.makedirs(_REPO_TMP, exist_ok=True)
    env = dict(os.environ, TECTONIC_CACHE_DIR=str(TEX_CACHE),
               TEMP=_REPO_TMP, TMP=_REPO_TMP)
    out_log = d / "tectonic.out"
    err_log = d / "tectonic.err"
    with open(out_log, "w", encoding="utf-8") as fo, \
            open(err_log, "w", encoding="utf-8") as fe:
        subprocess.run([str(TECTONIC), "-X", "compile", "--outdir", str(d),
                        str(tex_path)], stdout=fo, stderr=fe, env=env)
    pdf = d / (cid + ".pdf")
    return pdf.exists(), pdf, err_log.read_text(encoding="utf-8",
                                                errors="replace")[-300:]


def pdf_text(pdf):
    import pymupdf
    with pymupdf.open(str(pdf)) as doc:
        return "\n".join(page.get_text() for page in doc)


def wires_orthogonal(tex):
    """所有 \\draw ... -- ...; 折线的每段必须水平或竖直（H5）。"""
    for m in re.finditer(r"\\draw\s+((?:\([\-\d.]+,\s*[\-\d.]+\)|\s|--)+);",
                         tex):
        pts = re.findall(r"\(([\-\d.]+),\s*([\-\d.]+)\)", m.group(1))
        for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
            if abs(float(x1) - float(x2)) > 1e-6 \
                    and abs(float(y1) - float(y2)) > 1e-6:
                return False, (x1, y1, x2, y2)
    return True, None


def run():
    OUT.mkdir(parents=True, exist_ok=True)
    texs = {}

    # ---- 先 emit 全部，存 tex ----
    for cid in ("G2", "G13", "G14", "G16", "G18", "G22", "G25",
                "L1", "L2", "L3", "L4", "L5", "F1"):
        try:
            spec, elements, drawing = build(cid)
            texs[cid] = (emit_tikz(drawing, spec), drawing, elements, spec)
        except Exception as exc:
            import traceback
            traceback.print_exc()
            print("!!! emit 崩溃 cid=%s: %s %s" % (cid, type(exc).__name__, exc))
            raise

    # ---- G14：受控源菱形（H7）。v1.7.5 起 _TO_MAP 用 cisource（菱形+叠画
    # 箭头，cI 是 circuitikz 的旧别名键，两者同形状）；v1.7.6 另加控制端
    # 开口（§3.6-5）。断言保留"菱形受控源"意图，按现行宏名检查。----
    t = texs["G14"][0]
    check("G14 to[cisource] 菱形受控源", "to[cisource]" in t, "受控源 H7")
    check("G14 无空端子 G 矩形", "type=G" not in t and "(G1) at" not in t
          or "rectangle" not in t.split("(G1)")[0][-60:] if "(G1) at" in t else True,
          "G 不再是块矩形")

    # ---- G13：独立电流源（圆圈+箭头，禁菱形）。v1.7.5 起宏为 dcisource
    # （to[I] 在 european 下=圆内横杠，与 V 同形——用户硬要求改箭头）。----
    t13 = texs["G13"][0]
    check("G13 to[dcisource] 独立电流源", "to[dcisource]" in t13
          and "to[cI" not in t13)

    # ---- G18：pnp 极性（QP → \\node[pnp]）----
    # v1.7.2 T2：高侧管翻转落到 tikz 通道（与 mpl orient="my" 对齐）——
    # e_up 的 QP 会带 yscale=-1 后缀；形状类型断言语义不变。
    t = texs["G18"][0]
    check("G18 QP 发 \\node[pnp]",
          "\\node[pnp] (QP)" in t or "\\node[pnp, yscale=-1] (QP)" in t)
    check("G18 QN 发 \\node[npn]", "\\node[npn] (QN)" in t)

    # ---- G2/G16：nmos/njfet ----
    check("G2 M1 发 \\node[nmos]", "\\node[nmos] (M1)" in texs["G2"][0])
    # v1.17：JFET 改自绘（circuitikz 的 njfet 默认单栅条、D/S 接在栅条上，
    # 不是国标 JFET）。判据：不再发 node[njfet]，且沟道加粗 + 极性箭头在场。
    _t16 = texs["G16"][0]
    check("G16 J1 无 \\node[njfet]（改自绘）", "\\node[njfet]" not in _t16)
    check("G16 J1 自绘 JFET（沟道 1.6× + 极性箭头）",
          "line width=0.64pt" in _t16 and "\\draw[->,>=stealth]" in _t16)

    # ---- L1：NAND 矩形+&+输出小圆；无 ieeestd ----
    t = texs["L1"][0]
    check("L1 无 ieeestd", "ieeestd" not in t)
    check("L1 NAND 矩形含 &", "\\&" in t)
    check("L1 输出小圆", "node[circle, draw" in t)
    check("L1 门引线正交锚点", "(G1.west)" in t and "(G1.east)" in t)

    # ---- L2：TRI 矩形+∇+三条端子引线（使能端必须画出来；实际锚点随
    # embed 几何——本基线 en 在西边）----
    t = texs["L2"][0]
    check("L2 TRI 内部 ∇", "\\nabla" in t)
    check("L2 TRI 三条端子引线齐（in/out/en 都画出）",
          t.count("(G1.") >= 3 and t.count("(G2.") >= 3)

    # ---- L3：DFF 矩形+D+时钟三角（v1.7.6 §3.6-2：flags 驱动，">" 文本
    # 改为块内侧时钟三角）；NOT 矩形+1+反相圆 ----
    t = texs["L3"][0]
    check("L3 DFF 内部 D", "{D};" in t)
    check("L3 时钟三角+反相圆（flags 驱动）",
          "-- cycle" in t and t.count("minimum size=0.12cm") >= 2)
    check("L3 NOT 矩形+1+小圆", "{1}" in t and "node[circle, draw" in t)

    # ---- L4：COUNTER 矩形+CTR ----
    check("L4 COUNTER 内部 CTR", "{CTR}" in texs["L4"][0])

    # ---- L5：MUX 矩形+MUX+端子不坍缩（=spec 端口数）----
    tex_l5, drawing_l5, _, _ = texs["L5"]
    check("L5 MUX 内部 MUX", "{MUX}" in tex_l5)
    blk = next(b for b in drawing_l5["blocks"] if b["name"] == "G1")
    terms = blk["terminals"]
    distinct = len({(round(p[0], 3), round(p[1], 3)) for p in terms.values()})
    check("L5 端子两两不同（不坍缩）", distinct == len(terms),
          "%d/%d" % (distinct, len(terms)))
    data_n = sum(1 for k in terms if k.startswith("d"))
    check("L5 数据端 = spec 端口数 4", data_n == 4, "d 端 %d 个" % data_n)

    # ---- F1：Sum 圆 + Σ + sign 一致 + 引线正交 ----
    t = texs["F1"][0]
    check("F1 Sum 圆 + Σ", "\\node[circle, draw" in t and "\\Sigma" in t)
    check("F1 sign +- 进图（+/−）", "{$+$}" in t and "{$-$}" in t)
    orth, bad = wires_orthogonal(t)
    check("F1 全部走线正交（H5）", orth, str(bad))

    # ---- G22：IC 自绘矩形 + 型号 7805 + 脚名（B21-5：弃用 dipchip，消灭跨侧斜线）----
    t = texs["G22"][0]
    check("G22 IC 矩形含型号 7805", "rectangle" in t and "{7805}" in t)
    check("G22 脚名 IN/OUT/GND 印出", all(s in t for s in ("{IN}", "{OUT}", "{GND}")))

    # ---- G25：IC 自绘矩形 + 型号 555 + 脚名（B21-5 验证：跨侧斜线已消灭）----
    t = texs["G25"][0]
    check("G25 IC 矩形含型号 555", "rectangle" in t and "{555}" in t)
    check("G25 脚名印出", all(s in t for s in ("{TRG}", "{OUT}", "{VCC}", "{GND}")))

    # ---- 全局：被测图的发射走线全部正交（H5）----
    for cid in ("G13", "G14", "G18", "L1", "L2", "L3", "L4", "L5", "G22", "G25"):
        orth, bad = wires_orthogonal(texs[cid][0])
        check("%s 走线正交（H5）" % cid, orth, str(bad))

    # ---- 编译 + PDF 文本断言 ----
    for cid in ("G14", "G22", "G25", "L1", "L2", "L3", "L4", "L5", "F1"):
        tex = texs[cid][0]
        ok, pdf, err = compile_tex(cid, tex)
        check("%s tectonic 编译" % cid, ok, err)
        if ok:
            txt = pdf_text(pdf)
            expect = {"L1": "&", "L2": "∇", "L3": "D", "L4": "CTR",
                      "L5": "MUX", "F1": "Σ", "G22": "GND", "G25": "555",
                      "G14": ""}[cid]
            if expect:
                check("%s PDF 文本层含 %r" % (cid, expect), expect in txt)

    print("\n%d 项检查，%d 项失败" % (CHECKS, len(FAILURES)))
    if FAILURES:
        print("失败：", FAILURES)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(run())
