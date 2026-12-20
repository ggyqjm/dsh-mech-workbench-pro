#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""单级/多级 BJT·MOS 放大电路教材模板 + 原生 SVG/PNG 产品路径回归。

覆盖：
  * 固定偏置/分压偏置单级共射与两级 BJT 共射、两级 CMOS 共源链通过 scripts/schematic.py 的
    engine="schc" + render_backend="svg" 端到端出 PNG/SVG；
  * 网表元件/网络/端口数与输出一致，SVG 中存在每个元件的符号、
    位号/数值标签、每条网络的导线、每个端口的箭头与文字；
  * ERC/DRC 0 error、标签 leader/overlap/on_wire 0、可读性 ≥90；
  * 输出 PNG 为真实可解码位图且尺寸与返回字段一致。

用法：python test/cases/schc_bjt_ce_amp_cases.py
"""
import json
import os
import shutil
import struct
import subprocess
import sys
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
SCRIPT = os.path.join(ROOT, "scripts", "schematic.py")
OUT_DIR = os.path.join(ROOT, "test", "out", "schc-bjt-ce-amp")
SVG_NS = "{http://www.w3.org/2000/svg}"

CHECKS = 0
FAILURES = []


def check(name, ok, note=""):
    global CHECKS
    CHECKS += 1
    if not ok:
        FAILURES.append(name)
    print("%-4s %-64s %s" % ("PASS" if ok else "FAIL", name, str(note)[:120]))


def el(etype, name, nodes, value=None):
    item = {"type": etype, "name": name, "nodes": list(nodes)}
    if value is not None:
        item["value"] = value
    return item


def fixed_bias():
    return {
        "title": "固定偏置共射电压放大电路",
        "open_ports": True,
        "port_names": {"IN": "Vin", "OUT": "Vout"},
        "netlist": [
            el("R", "RB", ["VCC", "B"], "300k"),
            el("R", "RC", ["VCC", "C"], "3k"),
            {"type": "Q", "name": "Q1", "nodes": ["C", "B", "E"],
             "polarity": "npn"},
            el("R", "RE", ["E", "0"], "1k"),
            el("C", "C1", ["IN", "B"], "10u"),
            el("C", "C2", ["C", "OUT"], "10u"),
            el("R", "RL", ["OUT", "0"], "5.1k"),
        ],
    }


def divider_bias():
    return {
        "title": "分压偏置共射电压放大电路",
        "open_ports": True,
        "port_names": {"IN": "Vin", "OUT": "Vout"},
        "netlist": [
            el("R", "R1", ["VCC", "B"], "47k"),
            el("R", "R2", ["B", "0"], "10k"),
            el("R", "RC", ["VCC", "C"], "3.3k"),
            {"type": "Q", "name": "Q1", "nodes": ["C", "B", "E"],
             "polarity": "npn"},
            el("R", "RE", ["E", "0"], "1k"),
            el("C", "CE", ["E", "0"], "47u"),
            el("C", "C1", ["IN", "B"], "10u"),
            el("C", "C2", ["C", "OUT"], "10u"),
            el("R", "RL", ["OUT", "0"], "10k"),
        ],
    }


def run_cli(spec):
    proc = subprocess.run(
        [sys.executable, SCRIPT, "--spec-json",
         json.dumps(spec, ensure_ascii=False)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=120)
    try:
        return json.loads(proc.stdout or "")
    except Exception as exc:
        return {"ok": False, "error": "stdout 非法 JSON: %s" % exc,
                "stderr": (proc.stderr or "")[-300:]}


def png_size(path):
    with open(path, "rb") as handle:
        head = handle.read(24)
    if len(head) < 24 or head[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    return struct.unpack(">II", head[16:24])


def verify_case(cid, spec, expected_components):
    out_png = os.path.join(OUT_DIR, cid + ".png")
    full = dict(spec)
    full.update({"out": out_png, "engine": "schc", "render_backend": "svg"})
    res = run_cli(full)
    check("%s ok=true" % cid, bool(res.get("ok")),
          res.get("error") or res.get("backend"))
    if not res.get("ok"):
        return
    check("%s 走原生 SVG 后端" % cid,
          res.get("engine") == "schc" and res.get("backend") == "schc-svg",
          "%s/%s" % (res.get("engine"), res.get("backend")))
    check("%s PNG/SVG 均落盘" % cid,
          os.path.isfile(out_png) and os.path.isfile(out_png[:-4] + ".svg"))
    dims = png_size(out_png)
    check("%s PNG 头合法且与返回尺寸一致" % cid,
          dims is not None and dims == (res.get("width"), res.get("height"))
          and dims[0] >= 500 and dims[1] >= 500, str(dims))
    design = res.get("design") or {}
    check("%s 网表/器件账目一致" % cid,
          design.get("components") == expected_components
          and design.get("ports") == 2 and design.get("nets", 0) >= 6,
          str(design))
    check("%s kinds 覆盖 R/C/Q" % cid,
          set(res.get("kinds") or []) == {"R", "C", "Q"},
          str(res.get("kinds")))
    report = res.get("report") or {}
    read = report.get("readability") or {}
    drc = report.get("drc") or {}
    erc = report.get("erc") or {}
    stats = res.get("label_stats") or {}
    check("%s ERC/DRC 0 error" % cid,
          not (drc.get("errors") or []) and not (erc.get("errors") or []),
          "drc=%d erc=%d" % (len(drc.get("errors") or []),
                              len(erc.get("errors") or [])))
    check("%s 可读性 ≥90 且 0 交叉/0 标签压线/0 重叠" % cid,
          (read.get("score") or 0) >= 90
          and read.get("label_overlap") == 0
          and read.get("label_on_wire") == 0
          and read.get("crossings") == 0,
          str(read))
    check("%s 标签无 leader/overlap/on_wire" % cid,
          stats.get("leader") == 0 and stats.get("overlap") == 0
          and stats.get("on_wire") == 0,
          str({k: stats.get(k) for k in ("leader", "overlap", "on_wire")}))

    root = ET.parse(out_png[:-4] + ".svg").getroot()
    ids = {}
    texts = {}
    for node in root.iter():
        did = node.get("data-id")
        if did:
            ids[did] = node
            if node.tag == SVG_NS + "text":
                texts[did] = (node.text or "").strip()
    missing_sym = []
    missing_label = []
    for item in spec["netlist"]:
        ref = item["name"]
        if "sym:%s:body:0" % ref not in ids:
            missing_sym.append(ref)
        if ("label:%s:designator" % ref) not in texts:
            missing_label.append(ref + ".des")
        if item.get("value") is not None and (
                texts.get("label:%s:value" % ref) != str(item["value"])):
            missing_label.append(ref + ".val")
    check("%s SVG 含全部器件符号" % cid, not missing_sym, str(missing_sym))
    check("%s SVG 位号/数值与网表一一对应" % cid, not missing_label,
          str(missing_label))
    net_ids = set()
    for did in ids:
        if did.startswith("wire:"):
            net_ids.add(did.split(":", 2)[1])
    expected_nets = {"VCC", "B", "C", "E", "0", "IN", "OUT"}
    check("%s SVG 导线覆盖全部 nets" % cid,
          expected_nets.issubset(net_ids), str(sorted(expected_nets - net_ids)))
    check("%s SVG 端口箭头/文字齐全" % cid,
          all(("port:arrow:%s" % p) in ids for p in ("Vin", "Vout"))
          and texts.get("annot:port:Vin") == "Vin"
          and texts.get("annot:port:Vout") == "Vout")



def two_stage_ce():
    return {
        "title": "两级 RC 耦合共射放大电路",
        "netlist": [
            el("V", "VCC", ["VCC", "0"], 12),
            el("R", "R11", ["VCC", "B1"], "47k"),
            el("R", "R12", ["B1", "0"], "10k"),
            el("R", "RC1", ["VCC", "C1"], "3.3k"),
            el("R", "RE1", ["E1", "0"], "1k"),
            {"type": "Q", "name": "Q1", "nodes": ["C1", "B1", "E1"],
             "polarity": "npn"},
            el("C", "C2", ["C1", "B2"], "10u"),
            el("R", "R21", ["VCC", "B2"], "47k"),
            el("R", "R22", ["B2", "0"], "10k"),
            el("R", "RC2", ["VCC", "C2"], "3.3k"),
            el("R", "RE2", ["E2", "0"], "1k"),
            {"type": "Q", "name": "Q2", "nodes": ["C2", "B2", "E2"],
             "polarity": "npn"},
            el("C", "C1", ["IN", "B1"], "10u"),
            el("C", "C3", ["C2", "OUT"], "10u"),
            el("R", "RL", ["OUT", "0"], "10k"),
            el("V", "Vin", ["IN", "0"], "10mV"),
        ],
    }


def two_stage_cmos():
    return {
        "title": "两级 RC 耦合共源放大电路",
        "netlist": [
            el("V", "VDD", ["VDD", "0"], 12),
            el("R", "RD1", ["VDD", "D1"], "3.3k"),
            el("R", "RG1", ["VDD", "G1"], "200k"),
            el("R", "RG2", ["G1", "0"], "100k"),
            {"type": "M", "name": "M1", "nodes": ["D1", "G1", "S1"],
             "polarity": "nmos"},
            el("R", "RS1", ["S1", "0"], "1k"),
            el("C", "C1", ["IN", "G1"], "10u"),
            el("C", "C2", ["D1", "G2"], "10u"),
            el("R", "RD2", ["VDD", "D2"], "3.3k"),
            el("R", "RG3", ["VDD", "G2"], "200k"),
            el("R", "RG4", ["G2", "0"], "100k"),
            {"type": "M", "name": "M2", "nodes": ["D2", "G2", "S2"],
             "polarity": "nmos"},
            el("R", "RS2", ["S2", "0"], "1k"),
            el("C", "C3", ["D2", "OUT"], "10u"),
            el("R", "RL", ["OUT", "0"], "10k"),
            el("V", "Vin", ["IN", "0"], "10mV"),
        ],
    }


def verify_chain(cid, spec, expected_components, kinds):
    out_png = os.path.join(OUT_DIR, cid + ".png")
    full = dict(spec)
    full.update({"out": out_png, "engine": "schc", "render_backend": "svg"})
    res = run_cli(full)
    check("%s ok=true" % cid, bool(res.get("ok")),
          res.get("error") or res.get("backend"))
    if not res.get("ok"):
        return
    design = res.get("design") or {}
    check("%s 网表/器件账目一致" % cid,
          design.get("components") == expected_components
          and design.get("ports") == 0,
          str(design))
    check("%s kinds 覆盖" % cid,
          set(res.get("kinds") or []) == set(kinds),
          str(res.get("kinds")))
    report = res.get("report") or {}
    read = report.get("readability") or {}
    stats = res.get("label_stats") or {}
    page = res.get("page_cm") or {}
    check("%s ERC/DRC 0 error" % cid,
          not ((report.get("drc") or {}).get("errors") or [])
          and not ((report.get("erc") or {}).get("errors") or []))
    check("%s 单页紧凑横向教材式布局" % cid,
          float(page.get("w", 99)) <= 14.5 and float(page.get("h", 99)) <= 10.5
          and float(page.get("w", 0)) > float(page.get("h", 0)),
          "%s x %s" % (page.get("w"), page.get("h")))
    check("%s 直通链可读性 ≥90/0 交叉/短导线" % cid,
          (read.get("score") or 0) >= 90
          and read.get("crossings") == 0
          and (read.get("wire_length") or 999) <= 75,
          str(read))
    check("%s 标签无 leader/overlap/on_wire" % cid,
          stats.get("leader") == 0 and stats.get("overlap") == 0
          and stats.get("on_wire") == 0,
          str({k: stats.get(k) for k in ("leader", "overlap", "on_wire")}))

def main():
    if os.path.isdir(OUT_DIR):
        shutil.rmtree(OUT_DIR, ignore_errors=True)
    os.makedirs(OUT_DIR, exist_ok=True)
    print("== 单级 NPN 共射教材模板（engine=schc, render_backend=svg） ==")
    verify_case("fixed_bias", fixed_bias(), 7)
    verify_case("divider_bias", divider_bias(), 9)
    print("== 多级 CE/CS 放大链模板 ==")
    verify_chain("two_stage_ce", two_stage_ce(), 16, ["R", "C", "Q", "V"])
    verify_chain("two_stage_cmos", two_stage_cmos(), 16,
                 ["R", "C", "M", "V"])
    print("== schc-bjt-ce-amp: %d checks, %d failure(s) ==" %
          (CHECKS, len(FAILURES)))
    return 0 if not FAILURES else 1


if __name__ == "__main__":
    raise SystemExit(main())