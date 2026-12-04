#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""schc v3 — PageIR / 自动分页 / 跨页端口 / marker 冒烟。

覆盖契约 §2/§3 的验收面：
  * ir.py：Marker（Rail/TP/Probe/NC）进 IR、PageSpec、StyleSpec、Port.side；
  * frontend.py：marker 不丢、Net.klass 推导、多 sheet、固定页；
  * pages.py：单页 pages=[one]、30 级链自动分页、48 件图自动分页、跨页/跨
    sheet 端口可追踪、marker 归属不丢、place Placement 适配、确定性。

只依赖 schc.frontend / schc.ir / schc.pages（可选 symbols 注册表）；不跑
place/route/label/render，因此在并行开发时也能稳定复现。
"""
from __future__ import annotations

import dataclasses
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
for _path in (os.path.join(ROOT, "scripts"), HERE):
    if _path not in sys.path:
        sys.path.insert(0, _path)

try:  # 中文 check 标题在 Windows 控制台不乱码
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001 - older interpreters lack reconfigure
    pass

from schc.frontend import elaborate, net_class  # noqa: E402
from schc.ir import (Design, Marker, PageSpec, Port, Pose, StyleSpec,  # noqa: E402
                     validate_design)
from schc.pages import (PageIR, build_pages, marker_index,  # noqa: E402
                        normalize_pagination, pages_from_placement, port_index,
                        validate_page_ir)

CASES = 0
FAILURES: list[str] = []


@dataclasses.dataclass
class _BlockLike:
    """Stand-in for place.blocks.Block: PageIR.as_dict 必须能序列化它。"""

    bid: str
    refs: list[str]


def check(name: str, cond: bool, note: object = "") -> None:
    global CASES
    CASES += 1
    print("%-4s %-66s %s" % ("PASS" if cond else "FAIL", name, str(note)[:110]))
    if not cond:
        FAILURES.append(name)


def expect_raises(name: str, exc_type: type, fn) -> None:
    try:
        fn()
    except exc_type:
        check(name, True)
    except Exception as exc:  # noqa: BLE001
        check(name, False, "%s: %s" % (type(exc).__name__, exc))
    else:
        check(name, False, "no exception")


def chain_spec(stages: int, markers: bool = True) -> dict:
    netlist: list[dict] = [
        {"type": "V", "name": "V1", "nodes": ["IN", "0"], "value": 5},
        {"type": "R", "name": "RL", "nodes": ["OUT", "0"], "value": "1k"},
    ]
    if markers:
        netlist += [
            {"type": "Rail", "name": "RAIL0", "nodes": ["0"]},
            {"type": "TP", "name": "TP1", "nodes": ["OUT"]},
            {"type": "Probe", "name": "PR1", "nodes": ["N%d" % max(1, stages - 1)]},
            {"type": "NC", "name": "NC1", "nodes": ["SPARE"]},
        ]
    for index in range(1, stages + 1):
        netlist.append({
            "type": "NOT", "name": "G%d" % index,
            "nodes": ["IN" if index == 1 else "N%d" % (index - 1),
                      "OUT" if index == stages else "N%d" % index],
        })
    return {"netlist": netlist, "ground": "0",
            "port_names": {"IN": "Vin", "OUT": "Vout"}}


def series_spec(count: int) -> dict:
    netlist: list[dict] = [
        {"type": "V", "name": "V1", "nodes": ["IN", "0"], "value": 5},
        {"type": "TP", "name": "TPIN", "nodes": ["IN"]},
        {"type": "NC", "name": "NCOUT", "nodes": ["SPARE"]},
        {"type": "Rail", "name": "RAIL0", "nodes": ["0"]},
    ]
    for index in range(1, count + 1):
        netlist.append({
            "type": "R", "name": "R%d" % index,
            "nodes": ["IN" if index == 1 else "M%d" % (index - 1),
                      "M%d" % index if index < count else "OUT"],
            "value": "1k",
        })
    netlist.append({"type": "R", "name": "RL", "nodes": ["OUT", "0"]})
    return {"netlist": netlist, "ground": "0",
            "port_names": {"IN": "Vin", "OUT": "Vout"}}


def load_symbols():
    try:
        from schc.symbols import LIBRARY_DIR, load_library
        return load_library(LIBRARY_DIR)
    except Exception as exc:  # noqa: BLE001 - parallel symbol rewrite must not break pages
        print("note: symbols unavailable (%s), using fallback frames" % exc)
        return None


def refs_of(pages) -> list[str]:
    out: list[str] = []
    for page in pages:
        out.extend(page.refs())
    return sorted(out)


def main() -> int:
    symbols = load_symbols()
    print("== schc v3 pages ==")

    # ---- 1) IR 契约 ------------------------------------------------------
    check("Design.version == 3", Design().version == 3)
    marker = Marker("TP1", "TP", "N1")
    check("Marker as_dict 保留 kind/net", marker.as_dict()["kind"] == "TP")
    expect_raises("Marker 非法 kind 抛错", ValueError,
                  lambda: Marker("X", "BOGUS", "N1"))
    check("PageSpec frame=exam 合法",
          PageSpec(w=8, h=10, frame="exam").as_dict()["frame"] == "exam")
    expect_raises("PageSpec 非法 frame 抛错", ValueError,
                  lambda: PageSpec(w=8, h=10, frame="weird"))
    style = StyleSpec.from_mapping({"theme": "exam", "page": "A4",
                                    "title_block": {"title": "T"},
                                    "size_cm": 9})
    check("StyleSpec 可当 Mapping", dict(style)["theme"] == "exam")
    check("StyleSpec 保留 v2 额外键", style.as_dict().get("size_cm") == 9)
    check("StyleSpec A4 折算格数", abs(style.page_cells()[0] - 21.0) < 1e-6,
          style.page_cells())
    check("Port.side 进 IR", Port("SIG", "N1", "out", "left").as_dict()["side"] == "left")

    # PageIR.as_dict 必须容忍 place 侧对象：Block dataclass / dict 端口 / Pose 对象
    placeholder = PageIR(
        id="main", sheet="main", poses={"R1": Pose(x=1.0, y=2.0)},
        blocks=[_BlockLike(bid="b1", refs=["R1"])],
        ports=[{"name": "IN", "net": "N1", "direction": "in", "side": "left"}],
        wires=[{"net": "N1", "points": [[0.0, 0.0], [1.0, 0.0]]}],
        markers=[Marker("TP1", "TP", "N1")])
    try:
        placeholder_json = json.dumps(placeholder.as_dict(), ensure_ascii=False)
        serial_ok = True
    except Exception as exc:  # noqa: BLE001
        placeholder_json = "%s: %s" % (type(exc).__name__, exc)
        serial_ok = False
    check("PageIR.as_dict 容忍 dataclass block/dict 端口/Pose", serial_ok,
          placeholder_json[:100])
    check("PageIR 序列化后 blocks 是 mapping",
          isinstance(placeholder.as_dict()["blocks"][0], dict))

    # ---- 2) frontend：marker / 网络类别 / 多 sheet / 固定页 --------------
    chain = elaborate(chain_spec(30))
    markers = chain.sheet().markers
    check("marker 数量 4 不丢", len(markers) == 4, [m.kind for m in markers])
    check("marker 按 kind 保留",
          sorted(m.kind for m in markers) == ["NC", "Probe", "Rail", "TP"])
    check("marker-only 网络补进 IR",
          {m.net for m in markers} <= {n.name for n in chain.sheet().nets})
    check("validate_design 通过", validate_design(chain) == [],
          validate_design(chain))
    classes = {net.name: net.klass for net in chain.sheet().nets}
    check("ground 推导", classes.get("0") == "ground", classes.get("0"))
    check("链路 net 推导为 digital", classes.get("N1") == "digital", classes.get("N1"))
    check("NC net 推导为 nc", classes.get("SPARE") == "nc", classes.get("SPARE"))
    check("clock 推导", net_class("CLK") == "clock", net_class("CLK"))
    check("power 推导", net_class("VCC") == "power", net_class("VCC"))
    check("explicit hint 优先", net_class("N1", hint="clock") == "clock")

    class_spec = {
        "netlist": [
            {"type": "NOT", "name": "U1", "nodes": ["CLK", "D1"]},
            {"type": "NOT", "name": "U2", "nodes": ["D1", "D2"]},
            {"type": "R", "name": "R1", "nodes": ["D+", "0"]},
            {"type": "R", "name": "R2", "nodes": ["D-", "0"]},
            {"type": "R", "name": "R3", "nodes": ["D0", "0"]},
            {"type": "R", "name": "R4", "nodes": ["D1", "0"]},
            {"type": "R", "name": "R5", "nodes": ["D2", "0"]},
            {"type": "R", "name": "R6", "nodes": ["D3", "0"]},
        ],
        "ground": "0",
    }
    cls = {net.name: net.klass for net in elaborate(class_spec).sheet().nets}
    check("clock 网分类", cls.get("CLK") == "clock", cls)
    check("差分对分类", cls.get("D+") == "differential" and
          cls.get("D-") == "differential", cls)
    check("总线分类", cls.get("D0") == "bus" and cls.get("D3") == "bus", cls)

    multi = {
        "sheets": [
            {"id": "main", "netlist": [
                {"type": "V", "name": "V1", "nodes": ["VCC", "0"]},
                {"type": "R", "name": "R1", "nodes": ["VCC", "SIG"]},
                {"type": "PORT", "name": "SIG_OUT", "nodes": ["SIG"],
                 "direction": "out", "side": "right"},
                {"type": "TP", "name": "TP1", "nodes": ["SIG"]},
                {"type": "Rail", "name": "RAILV", "nodes": ["VCC"]},
            ]},
            {"id": "aux", "netlist": [
                {"type": "R", "name": "R2", "nodes": ["SIG", "0"]},
                {"type": "PORT", "name": "SIG_IN", "nodes": ["SIG"],
                 "direction": "in", "side": "left"},
                {"type": "R", "name": "R3", "nodes": ["A", "0"]},
            ], "port_names": {"A": "Ain"}},
        ],
        "ground": "0",
    }
    design_multi = elaborate(multi)
    check("多 sheet 解析", [sheet.id for sheet in design_multi.sheets] == ["main", "aux"])
    check("多 sheet validate", validate_design(design_multi) == [],
          validate_design(design_multi))
    expect_raises("重复 sheet id 抛错", ValueError, lambda: elaborate({
        "sheets": [{"id": "x", "netlist": [{"type": "R", "name": "R1", "nodes": ["1", "0"]}]},
                   {"id": "x", "netlist": [{"type": "R", "name": "R2", "nodes": ["2", "0"]}]}],
        "ground": "0"}))

    fixed_spec = chain_spec(6, markers=False)
    fixed_spec["page"] = {"w": 8.0, "h": 10.0, "margin": 0.5,
                          "frame": "exam", "title_block": {"title": "链"}}
    fixed_design = elaborate(fixed_spec)
    check("固定页进 Sheet.page", fixed_design.sheet().page is not None)
    check("固定页字段", fixed_design.sheet().page.as_dict()["frame"] == "exam")

    # ---- 3) 单页是 pages=[one] -------------------------------------------
    small = elaborate({
        "netlist": [
            {"type": "V", "name": "V1", "nodes": ["1", "0"]},
            {"type": "R", "name": "R1", "nodes": ["1", "2"]},
            {"type": "R", "name": "R2", "nodes": ["2", "0"]},
            {"type": "TP", "name": "TPO", "nodes": ["2"]},
        ],
        "ground": "0", "port_names": {"1": "VIN", "2": "VOUT"},
    })
    small_pages = build_pages(small, symbols=symbols)
    check("单页仍是 list", isinstance(small_pages, list), type(small_pages).__name__)
    check("单页长度 1 且 id=main", len(small_pages) == 1 and small_pages[0].id == "main",
          [page.id for page in small_pages])
    check("单页 poses 在页内", all(0 <= pose["x"] <= page.w and
                                   0 <= pose["y"] <= page.h
                                   for page in small_pages
                                   for pose in page.poses.values()))
    check("单页外端口存在",
          {port.name for port in small_pages[0].ports} == {"VIN", "VOUT"},
          [port.name for port in small_pages[0].ports])
    check("单页 marker 落页", marker_index(small_pages).get("TPO") == ["main"])
    check("单页 validate", validate_page_ir(small_pages, small) == [],
          validate_page_ir(small_pages, small))

    # ---- 4) 30 级链自动分页 ----------------------------------------------
    design30 = elaborate(chain_spec(30))
    pages30 = build_pages(design30, symbols=symbols)
    check("30 链自动分页 ≥2 页", len(pages30) >= 2, len(pages30))
    expected30 = sorted(component.ref for component in design30.sheet().components)
    check("30 链器件不丢不重", refs_of(pages30) == expected30,
          "pages=%d refs=%d expected=%d" % (len(pages30), len(refs_of(pages30)),
                                            len(expected30)))
    check("30 链页码/总页一致",
          [page.number for page in pages30] == list(range(1, len(pages30) + 1))
          and all(page.total == len(pages30) for page in pages30))
    check("30 链无页溢出", not any(page.overflow for page in pages30),
          [page.overflow for page in pages30])
    index30 = port_index(pages30)
    cross = [net for net, ports in index30.items()
             if len({port.page for port in ports}) > 1]
    check("30 链存在跨页 net 端口", bool(cross), cross[:4])
    if cross:
        net_name = cross[0]
        entries = index30[net_name]
        check("跨页端口双向 peers",
              all(entries) and all(port.kind in ("interpage", "inter-sheet")
                                   for port in entries)
              and all(any(page.id in port.peers for page in pages30
                          if page.id != port.page) for port in entries),
              [(port.page, port.kind, port.peers) for port in entries])
    check("30 链 marker 不丢",
          set(marker_index(pages30)) == {"RAIL0", "TP1", "PR1", "NC1"},
          marker_index(pages30))
    check("30 链 validate", validate_page_ir(pages30, design30) == [],
          validate_page_ir(pages30, design30))
    again = [page.as_dict() for page in build_pages(elaborate(chain_spec(30)),
                                                    symbols=symbols)]
    check("分页确定性（两次构建 JSON 相同）",
          json.dumps([page.as_dict() for page in pages30], sort_keys=True) ==
          json.dumps(again, sort_keys=True))
    check("PageIR JSON 可序列化",
          bool(json.dumps([page.as_dict() for page in pages30])))

    # ---- 5) 48 件图自动分页 ----------------------------------------------
    design48 = elaborate(series_spec(48))
    pages48 = build_pages(design48, symbols=symbols)
    check("48 件图自动分页 ≥2 页", len(pages48) >= 2, len(pages48))
    expected48 = sorted(component.ref for component in design48.sheet().components)
    check("48 件图器件不丢不重", refs_of(pages48) == expected48,
          "%d/%d" % (len(refs_of(pages48)), len(expected48)))
    check("48 件图 marker 不丢",
          set(marker_index(pages48)) == {"RAIL0", "TPIN", "NCOUT"},
          marker_index(pages48))
    check("48 件图无页溢出", not any(page.overflow for page in pages48))
    check("48 件图 validate", validate_page_ir(pages48, design48) == [],
          validate_page_ir(pages48, design48))

    # ---- 6) 多 sheet 端口可追踪 ------------------------------------------
    multi_pages = build_pages(design_multi, symbols=symbols)
    check("多 sheet 每 sheet 至少一页",
          {page.sheet for page in multi_pages} == {"main", "aux"},
          [page.id for page in multi_pages])
    multi_ports = port_index(multi_pages)
    sig_ports = [port for port in multi_ports.get("SIG", [])
                 if port.kind == "external"]
    check("跨 sheet 端口是同名 external 端口", len(sig_ports) == 2,
          [(port.name, port.page, port.kind) for port in multi_ports.get("SIG", [])])
    check("跨 sheet peers 互指",
          all(port.peers and any(other.page in port.peers
                                 for other in sig_ports if other.page != port.page)
              for port in sig_ports),
          [(port.page, port.peers) for port in sig_ports])
    check("跨 sheet 端口 side/direction 保留",
          {port.side for port in sig_ports} == {"left", "right"} and
          {port.direction for port in sig_ports} == {"in", "out"},
          [(port.side, port.direction) for port in sig_ports])
    check("多 sheet marker 不丢",
          set(marker_index(multi_pages)) == {"TP1", "RAILV"},
          marker_index(multi_pages))
    check("多 sheet validate", validate_page_ir(multi_pages, design_multi) == [],
          validate_page_ir(multi_pages, design_multi))

    # ---- 7) place Placement 适配 -----------------------------------------
    placement = {
        "poses": {ref: dict(pose) for page in pages30
                  for ref, pose in page.poses.items()},
        "sheet_sizes": {page.id: {"w": page.w, "h": page.h} for page in pages30},
        "page_of": {ref: page.id for page in pages30 for ref in page.refs()},
        "pages": [{"id": page.id, "sheet": page.sheet, "refs": page.refs(),
                   "w": page.w, "h": page.h,
                   "poses": {ref: dict(pose) for ref, pose in page.poses.items()},
                   "bands": dict(page.bands), "overflow": page.overflow}
                  for page in pages30],
    }
    adapted = build_pages(elaborate(chain_spec(30)), placement=placement,
                          symbols=symbols)
    check("placement 适配页数一致", len(adapted) == len(pages30),
          "%d/%d" % (len(adapted), len(pages30)))
    check("placement 适配坐标保留",
          all(adapted[index].poses == pages30[index].poses
              for index in range(len(adapted))),
          [adapted[0].poses.get("G1"), pages30[0].poses.get("G1")])
    check("placement 适配 validate",
          validate_page_ir(adapted, elaborate(chain_spec(30))) == [],
          validate_page_ir(adapted, elaborate(chain_spec(30))))

    v3_style = {"pages": [page.as_dict() for page in pages30]}
    adapted_v3 = pages_from_placement(elaborate(chain_spec(30)), v3_style,
                                      symbols=symbols)
    check("PageIR dict 适配", len(adapted_v3) == len(pages30),
          len(adapted_v3))
    check("PageIR dict 适配保留 title_block",
          all(page.title_block for page in adapted_v3))

    # ---- 8) 固定页 + 样式页框 --------------------------------------------
    fixed_pages = build_pages(elaborate(fixed_spec), symbols=symbols)
    check("固定页尺寸保持 8x10",
          all(abs(page.w - 8.0) < 1e-6 and abs(page.h - 10.0) < 1e-6
              for page in fixed_pages), [(page.w, page.h) for page in fixed_pages])
    check("固定页 frame=exam", all(page.frame == "exam" for page in fixed_pages))
    check("固定页标题栏进入每页",
          all(page.title_block.get("title") == "链" for page in fixed_pages),
          [page.title_block for page in fixed_pages])
    exam_spec = chain_spec(6, markers=False)
    exam_spec["theme"] = "exam"
    check("主题 exam → 页框 exam",
          all(page.frame == "exam" for page in build_pages(elaborate(exam_spec),
                                                           symbols=symbols)))

    # ---- 9) attach_pages / 配置校验 --------------------------------------
    attach_design = elaborate(chain_spec(30))
    check("Design.pages 默认空 list", attach_design.pages == [])
    from schc.pages import attach_pages
    attach_pages(attach_design, pages30)
    check("attach_pages 挂 list", isinstance(attach_design.pages, list) and
          len(attach_design.pages) == len(pages30))
    check("Design.as_dict 带 pages",
          len(attach_design.as_dict().get("pages") or []) == len(pages30))
    expect_raises("pagination.pitch 非法抛错", ValueError,
                  lambda: normalize_pagination({"pitch": 0}))
    expect_raises("pagination.pagination 非法抛错", ValueError,
                  lambda: normalize_pagination({"pagination": "sometimes"}))

    print("== schc v3 pages: %d checks, %d failure(s) ==" % (CASES, len(FAILURES)))
    return 0 if not FAILURES else 1


if __name__ == "__main__":
    raise SystemExit(main())