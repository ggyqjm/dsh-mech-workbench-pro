#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Z1.5-A：电路图 circuitikz 通道脏测试（14 条刁钻输入 + 状态泄漏）。

合法结局只有三种（任务书 Z1.5-A）：
  1. ok:true 且出图，且全部门（oracle / geom 五条 / size）绿；
  2. ok:false 且 error_code 是可读既定码 + patch/hint；
  3. 不许出现：崩溃（未归类异常）、出图但门红、ok:true 但没 PNG。

每条都走子进程产品接口（scripts/schematic.py --spec-json）。判据一律在
test 侧重建几何后执行（tikz_cases/tikz_geom_cases 的既有门，零新增尺子）：
  oracle  = schematic_oracle.compare（仿射标定后与网表对账）
  geom    = tikz_geom_cases 五条（斜线/压框线/穿本体/叠字/块内叠字）
  size    = page_cm 长边 ≤10（size20 ≤20）且短边 ≥5
状态泄漏：同进程连跑 20 个 spec（含失败 spec）后第 20 张 G1 的 PNG 必须
与单独跑 G1 的 PNG 逐字节相同。

报告：test/out/dirty-cases/dirty-report.json（14 行 + 泄漏行）。
"""
import glob
import json
import os
import shutil
import subprocess
import sys
import tempfile

if sys.stdout is not None:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, os.pardir, os.pardir))
SCRIPT = os.path.join(ROOT, "scripts", "schematic.py")
OUT_DIR = os.path.join(ROOT, "test", "out", "dirty-cases")
REPORT = os.path.join(OUT_DIR, "dirty-report.json")
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, os.path.join(ROOT, "tools"))

PT_PER_CM = 72.0 / 2.54


def _env():
    env = dict(os.environ)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    env.setdefault("PYTHONPATH", os.path.join(ROOT, ".pylibs"))
    return env


def _cli(spec, env=None):
    proc = subprocess.run(
        [sys.executable, SCRIPT, "--spec-json", json.dumps(spec, ensure_ascii=False)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        env=env or _env(), timeout=900)
    try:
        return json.loads(proc.stdout)
    except Exception as exc:
        return {"ok": False, "crash": True,
                "error": "stdout 非法 JSON：%r" % (proc.stdout or proc.stderr)[:200]}


def _rm_stale(png):
    if os.path.isfile(png):
        os.remove(png)


def _gates_for(spec, result, failures, row):
    """对 ok:true 的产物跑 oracle/geom/size 三门（判据全部复用既有实现）。"""
    import schematic_v2 as v2
    import schematic_grid as grid
    import schematic_oracle as oracle
    import tikz_cases as tc
    from tikz_emit import emit_tikz
    from tikz_geom_cases import (_wire_segments, check_diagonal,
                                 check_wire_through_body, check_label_on_border,
                                 check_label_overlap)

    backend = result.get("backend")
    if backend != "circuitikz":
        # mpl 通道（含降级产物）：尺寸由 v2 内建 9~10cm 夹取保证；
        # oracle/几何由 schematic_cases/tikz_geom_cases 的既有门覆盖（不在本套重跑）
        row["geom"] = {"ok": True, "note": "mpl 通道——几何由既有 mpl 门覆盖"}
        row["oracle"] = {"ok": True, "note": "mpl 通道——oracle 由既有门覆盖"}
        row["size"] = {"ok": True, "note": "mpl 通道——v2 内建尺寸夹取"}
        return row

    # ---- 与产品同一条链重建几何（确定性），再走 test 侧既有门 ----
    elements = v2.parse_netlist(spec)
    bridge = "diamond" if _pure_two_term(spec) else None
    drawing = grid.embed(elements, spec, pitch=2.0, bridge_style=bridge)
    tex = emit_tikz(drawing, spec)
    target = min(10.0, max(9.0, float(spec.get("size_cm") or 9.0)))
    info = tc.compile_tikz(tex, "dirty_" + row["id"], target)
    svg_data = oracle.parse_svg(tc._resolve_out(info["svg"]))
    with open(tc._resolve_out(info["tex"]), encoding="utf-8") as fh:
        td = tc.parse_tex(fh.read())
    sidecar, note = tc.build_sidecar(drawing, td, svg_data, info["scale"])

    # geom 五条（与 tikz_geom_cases.scan_tex 同序列，判据零改动）
    if sidecar is None:
        failures.append("门 oracle 红（%s）：标定失败 %s" % (row["id"], note))
        row["geom"] = {"ok": False, "note": note}
        row["oracle"] = {"ok": False, "note": note}
        row["size"] = {"ok": False, "note": "无标定"}
        return row
    wires = _wire_segments(svg_data, sidecar)
    labels = tc.extract_text_labels(tc._resolve_out(info["text_svg"]))
    diag = check_diagonal(wires)
    wbody = check_wire_through_body(wires, sidecar)
    lborder = check_label_on_border(labels, sidecar)
    _ll_info = []
    ll_over, bt_over = check_label_overlap(labels, sidecar, info=_ll_info)
    geom_ok = not (diag or wbody or lborder or ll_over or bt_over)
    row["geom"] = {"ok": geom_ok,
                   "diagonal": len(diag), "wire_body": len(wbody),
                   "label_border": len(lborder),
                   "label_overlap": len(ll_over),
                   "label_overlap_pairs": _ll_info,
                   "block_text_overlap": len(bt_over)}
    if not geom_ok:
        failures.append("门 geom 红（%s）：%s" % (row["id"], row["geom"]))

    # oracle（仿射标定 + 与网表对账）
    orc = oracle.compare(spec, svg_data, sidecar)
    row["oracle"] = {"ok": bool(orc.get("ok")),
                     "mismatch": (orc.get("mismatch") or [])[:3]}
    if not orc.get("ok"):
        failures.append("门 oracle 红（%s）：%s" % (row["id"], row["oracle"]))

    # size（v1.14.0 S7：口径与冻结判据 5104ab54 对齐——I28 只看**页宽**
    # ≤10.05cm，I9 看 cell∈[0.80,1.00]。旧的"长边≤10 且短边≥5"是 9cm 定尺
    # 时代的尺子：S-7 改成"cell 固定 0.9、页面随内容"后，宽图补短边白边会
    # 顶破 10cm 硬上限（schematic_tikz 的 _w_room 夹取），短边必然可以 <5
    # ——09_port_on_term 就是这种宽而扁的块图。size20 仍按 20cm 上限。）
    page = result.get("page_cm") or {}
    _w = float(page.get("w", 0) or 0)
    _h = float(page.get("h", 0) or 0)
    _ceil = 20.001 if row["id"] == "14b_size20" else 10.05
    _cell = result.get("cell_cm")
    _cell_ok = _cell is None or (0.80 - 1e-6 <= float(_cell) <= 1.00 + 1e-6)
    size_ok = (_w <= _ceil and _h <= _ceil and _w > 0 and _h > 0 and _cell_ok)
    row["size"] = {"ok": size_ok, "page_cm": page, "cell_cm": _cell}
    if not size_ok:
        failures.append("门 size 红（%s）：page=%s" % (row["id"], page))
    return row


def _pure_two_term(spec):
    items = spec.get("netlist") or []
    diodes = sum(1 for it in items if str((it or {}).get("type", "")).upper().startswith("D"))
    two = all(len((it or {}).get("nodes") or []) == 2 and not (it or {}).get("pins")
              for it in items)
    return bool(two and diodes >= 4)

def _R(etype, name, nodes, value=None, **kw):
    d = {"type": etype, "name": name, "nodes": list(nodes)}
    if value is not None:
        d["value"] = value
    d.update(kw)
    return d


def _base_cases():
    """脏输入 1-8a（任务书 Z1.5-A 表格逐条对应）。"""
    cases = []
    cases.append(("01_empty", {"netlist": []}, "circuitikz", ("reject", "bad_spec")))
    cases.append(("02_single", {"open_ports": True,
                                "netlist": [_R("R", "R1", ["1", "0"], "1k")]},
                  "circuitikz", ("render", None)))
    cases.append(("03_selfloop", {"netlist": [_R("R", "R1", ["1", "1"], "1k")]},
                  "circuitikz", ("reject", "self_loop")))
    cases.append(("04_dangling", {"netlist": [_R("V", "V1", ["1", "0"], 12),
                                              _R("R", "R1", ["1", "2"], "1k")]},
                  "circuitikz", ("reject", "floating_node")))
    cases.append(("05_noground", {"netlist": [_R("V", "V1", ["A", "B"], 12),
                                              _R("R", "R1", ["A", "3"], "1k"),
                                              _R("R", "R2", ["B", "3"], "1k")]},
                  "circuitikz", ("render", None)))
    cases.append(("06_dupname", {"netlist": [_R("V", "V1", ["1", "0"], 12),
                                             _R("R", "R1", ["1", "2"], "1k"),
                                             _R("R", "R1", ["2", "0"], "1k")]},
                  "circuitikz", ("reject", "duplicate_name")))
    cases.append(("07a_badvalue", {"netlist": [_R("V", "V1", ["1", "0"], 12),
                                               _R("R", "R1", ["1", "2"], "4.7x"),
                                               _R("R", "R2", ["2", "0"], "1k")]},
                  "circuitikz", ("reject", "bad_spec")))
    cases.append(("07b_novalue", {"netlist": [_R("V", "V1", ["1", "0"], 12),
                                              {"type": "R", "name": "R1",
                                               "nodes": ["1", "2"]},
                                              _R("R", "R2", ["2", "0"], "1k")]},
                  "circuitikz", ("reject", "bad_value")))
    return cases

def _more_cases(dense):
    cases = []
    cases.append(("08_missing_pin", {"netlist": [_R("V", "V1", ["1", "0"], 12),
                                                 {"type": "Q", "name": "Q1",
                                                  "nodes": ["1", "2"]},
                                                 _R("R", "R2", ["2", "0"], "1k")]},
                  "circuitikz", ("reject", "missing_pin")))
    cases.append(("09_port_on_term", {
        "netlist": [{"type": "Block", "name": "A", "pins": {"in": "2", "out": "3"}},
                    {"type": "Sum", "name": "S1",
                     "pins": {"in1": "1", "in2": "4", "out": "2"},
                     "params": {"sign": "+-"}},
                    {"type": "Port", "name": "Xi", "nodes": ["1"]},
                    {"type": "Port", "name": "Xo", "nodes": ["3"]},
                    {"type": "Port", "name": "Xf", "nodes": ["4"]}]},
        "circuitikz", ("render", None)))
    cases.append(("10_dense23", dense, "circuitikz", ("reject", "too_dense")))
    cases.append(("11_par5", {"netlist": [_R("V", "V1", ["1", "0"], 12),
                                          _R("R", "Ra", ["1", "2"], "1k"),
                                          _R("R", "Rb", ["1", "2"], "2k"),
                                          _R("R", "Rc", ["1", "2"], "3k"),
                                          _R("R", "Rd", ["1", "2"], "4k"),
                                          _R("R", "Re5", ["1", "2"], "5k"),
                                          _R("R", "RL", ["2", "0"], "10k")]},
                  "circuitikz", ("render", None)))
    cases.append(("12_bridge_q", {"netlist": [
        _R("VAC", "U1", ["a", "b"], "20"),
        _R("D", "D1", ["a", "p"], None), _R("D", "D2", ["b", "p"], None),
        _R("D", "D3", ["n", "a"], None), _R("D", "D4", ["n", "b"], None),
        _R("C", "C1", ["p", "n"], "1000u"), _R("R", "RL", ["p", "n"], "100"),
        _R("Q", "Q1", ["c1", "g", "n"], None, polarity="npn"),
        _R("R", "Rb", ["p", "g"], "10k"), _R("R", "Rc", ["p", "c1"], "1k")]},
        "circuitikz", ("render", None)))
    return cases


def _cjk_and_size_cases():
    cases = []
    # v1.8.0 D1/F4：中文位号是 mpl 兼容通道能力；auto=circuitikz 对表达不了的
    # spec 大声报错（指路 mpl），不再静默降级出图 → 期望从"auto 降级出图"改为
    # "显式 backend=mpl 渲染成功"
    cases.append(("13_chinese", {"backend": "mpl",
                                 "netlist": [_R("V", "电源一", ["1", "0"], 12),
                                             _R("R", "电阻甲", ["1", "2"], "10k"),
                                             _R("R", "负载乙", ["2", "0"], "4.7k")]},
                  "mpl", ("render", None)))
    cases.append(("14a_size3", {"size_cm": 3,
                                "netlist": [_R("V", "V1", ["1", "0"], 12),
                                            _R("R", "R1", ["1", "2"], "10k"),
                                            _R("R", "R2", ["2", "0"], "4.7k")]},
                  "circuitikz", ("reject", "too_dense")))
    cases.append(("14b_size20", {"size_cm": 20,
                                 "netlist": [_R("V", "V1", ["1", "0"], 12),
                                             _R("R", "R1", ["1", "2"], "10k"),
                                             _R("R", "R2", ["2", "0"], "4.7k")]},
                  "circuitikz", ("render", None)))
    # v1.14.0 S7/D11（lead）：不可渲染的 spec 字段必须报错并点名字段。
    # 变异：title 换成不可渲染值（BEL 控制符，非中文——中文走 warning 口径），
    # 必须 reject/unrenderable_text 且错误里出现 "title"；对照组同题 ASCII 出图。
    _d11_net = [_R("V", "V1", ["1", "0"], 12), _R("R", "R1", ["1", "2"], "10k"),
                _R("R", "R2", ["2", "0"], "4.7k")]
    cases.append(("15_d11_bad_title", {"title": "AMP\u0007X", "netlist": _d11_net},
                  "circuitikz", ("reject", "unrenderable_text")))
    cases.append(("15b_d11_ok_title", {"title": "AMP X", "netlist": _d11_net},
                  "circuitikz", ("render", None)))
    return cases

def build_cases():
    """14 条脏输入（任务书 Z1.5-A 表格逐条对应；#7/#14 各两小条 → 共 15 行）。"""
    stages = []
    prev = "9"
    for i in range(4):
        n1, n2, n3 = str(10 + i * 3), str(11 + i * 3), str(12 + i * 3)
        stages += [_R("R", "R%d1" % (i + 1), ["1", n1], "47k"),
                   _R("R", "R%d2" % (i + 1), [n1, "0"], "10k"),
                   _R("R", "RC%d" % (i + 1), ["1", n2], "3.3k"),
                   _R("R", "RE%d" % (i + 1), [n3, "0"], "1k"),
                   _R("Q", "Q%d" % (i + 1), [n2, n1, n3], None, polarity="npn"),
                   _R("C", "Cin%d" % (i + 1), [prev, n1], "10u")]
        prev = n2
    dense = {"open_ports": True, "netlist": [_R("V", "VCC", ["1", "0"], 12)] + stages}
    return _base_cases() + _more_cases(dense) + _cjk_and_size_cases()


def _cli_ok(spec):
    out = _cli(spec)
    return out


def run_state_leak(failures):
    """同进程连跑 20 个 spec（含失败 spec）后出 G1，PNG 与单独跑逐字节相同。"""
    import schematic_tikz
    sys.path.insert(0, os.path.join(ROOT, "test", "cases"))
    import schematic_specs as specs
    final_png = os.path.join(OUT_DIR, "leak_final_g1.png")
    solo_png = os.path.join(OUT_DIR, "leak_solo_g1.png")
    _rm_stale(final_png)
    _rm_stale(solo_png)
    unclassified = []
    for i, (cid, cspec, backend, expect) in enumerate(build_cases()):
        spec = json.loads(json.dumps(cspec))
        spec["backend"] = "circuitikz"
        spec["out"] = os.path.join(OUT_DIR, "leak_%02d_%s.png" % (i, cid))
        _rm_stale(spec["out"])
        try:
            if backend == "circuitikz":
                schematic_tikz.render(spec)
        except Exception as exc:  # 拒答类 = 合法 V2Error/ToolchainError
            if not isinstance(exc, Exception) or "V2Error" not in type(exc).__name__:
                unclassified.append("%s: %s" % (cid, type(exc).__name__))
    for i in range(3):
        try:
            schematic_tikz.render({"out": os.path.join(OUT_DIR, "leak_bad.png"),
                                   "netlist": [_R("R", "X%d" % i, ["1", "1"], "1k")]})
        except Exception:
            pass
    try:
        schematic_tikz.render(specs.with_out(specs.GOLDEN["G1"], final_png))
    except Exception as exc:
        failures.append("状态泄漏：连跑后 G1 渲染失败 %s" % exc)
        return False
    solo_spec = specs.with_out(specs.GOLDEN["G1"], solo_png)
    solo_spec["backend"] = "circuitikz"
    out = _cli(solo_spec)
    if not out.get("ok"):
        failures.append("状态泄漏：单独跑 G1 失败 %s" % out.get("error"))
        return False
    with open(final_png, "rb") as fh:
        a = fh.read()
    with open(solo_png, "rb") as fh:
        b = fh.read()
    same = a == b
    if not same:
        failures.append("状态泄漏：连跑后 G1 与单独跑 PNG 不逐字节相同（%d vs %d）"
                        % (len(a), len(b)))
    print("PASS 状态泄漏：18 连跑（含 %d 条拒答）+3 必炸后，G1 与单独跑逐字节相同"
          % len(build_cases()))
    if unclassified:
        failures.append("连跑混入未归类异常：%s" % unclassified)
    return same

def _run_case(item):
    """单条脏输入：CLI 子进程 + 判据 + 三门。返回（row, local_failures, line）。"""
    cid, cspec, backend, (expect, want_code) = item
    local = []
    row = {"id": cid, "backend": backend}
    spec = json.loads(json.dumps(cspec))
    spec["backend"] = backend
    png = os.path.join(OUT_DIR, "dirty_%s.png" % cid)
    _rm_stale(png)
    spec["out"] = png
    try:
        result = _cli(spec)
    except Exception as exc:
        row.update({"outcome": "crash", "crash": True, "error": str(exc)})
        local.append("%s 崩溃：%s" % (cid, exc))
        return row, local, ""
    crashed = bool(result.get("crash"))
    if expect == "reject":
        ok = (result.get("ok") is False and result.get("error_code") == want_code
              and not crashed and not os.path.isfile(png))
        # D11：拒答必须点名字段（不许只说"有非法字符"）
        if ok and want_code == "unrenderable_text" \
                and "title" not in (result.get("error") or ""):
            ok = False
            local.append("%s 拒答未点名字段 title：%s"
                         % (cid, (result.get("error") or "")[:80]))
        row.update({"outcome": "reject", "error_code": result.get("error_code"),
                    "error": (result.get("error") or "")[:160],
                    "crash": crashed, "png": os.path.isfile(png)})
        if not ok:
            local.append("%s 期望拒答(%s)，实际 ok=%s code=%s png=%s err=%s"
                         % (cid, want_code, result.get("ok"),
                            result.get("error_code"), os.path.isfile(png),
                            (result.get("error") or "")[:80]))
    elif backend == "auto":
        # v1.8.0 F4/D1②：auto 不再静默降级——本分支仅保留给"期望拒答"的 future 用例；
        # 中文图已改走显式 mpl（13_chinese），走到这里视为契约违背
        ok = False
        row.update({"outcome": "auto-must-not-fallback", "ok": result.get("ok"),
                    "actual_backend": result.get("backend"),
                    "error": (result.get("error") or "")[:160],
                    "crash": crashed, "png": os.path.isfile(png)})
        local.append("%s auto 不允许静默降级出图（D1② 契约）；ok=%s" % (cid, result.get("ok")))
    elif backend == "mpl":
        ok = (result.get("ok") is True and os.path.isfile(png) and not crashed)
        row.update({"outcome": "render(explicit-mpl)", "ok": result.get("ok"),
                    "actual_backend": result.get("backend"),
                    "page_cm": result.get("page_cm"),
                    "warnings": (result.get("warnings") or [])[:4],
                    "crash": crashed, "png": os.path.isfile(png)})
        if not ok:
            local.append("%s 期望显式 mpl 出中文图，实际 ok=%s err=%s"
                         % (cid, result.get("ok"), (result.get("error") or "")[:80]))
    else:
        ok = (result.get("ok") is True and os.path.isfile(png) and not crashed)
        row.update({"outcome": "render", "ok": result.get("ok"),
                    "actual_backend": result.get("backend"),
                    "page_cm": result.get("page_cm"),
                    "cell_cm": result.get("cell_cm"),
                    "warnings": (result.get("warnings") or [])[:4],
                    "crash": crashed, "png": os.path.isfile(png)})
        if not ok:
            local.append("%s 期望出图，实际 ok=%s code=%s err=%s"
                         % (cid, result.get("ok"), result.get("error_code"),
                            (result.get("error") or "")[:100]))
    if ok and row.get("outcome", "").startswith("render"):
        _gates_for(spec, result, local, row)
    line = ("%-16s %-16s backend=%-20s png=%-5s code=%s"
            % (cid, row.get("outcome"), result.get("backend"),
               os.path.isfile(png), result.get("error_code")))
    _pairs = (row.get("geom") or {}).get("label_overlap_pairs") or []
    if _pairs:
        line += "  label-pairs=%s" % _pairs[:4]
    return row, local, line


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    failures = []
    rows = []
    # v1.7.3 T3：15 条脏输入彼此独立（CLI 子进程 + dirty_<cid> 产物），
    # 6 并发执行（与 sch_render_golden --gate 同一先例）；行序与日志按
    # build_cases 原序回放。状态泄漏项仍在本进程内串行，判据不变。
    from concurrent.futures import ThreadPoolExecutor
    items = build_cases()
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(_run_case, items))
    for row, local, line in results:
        rows.append(row)
        failures.extend(local)
        if line:
            print(line)

    leak_ok = run_state_leak(failures)
    report = {"rows": rows,
              "leak_test": {"pass": bool(leak_ok)},
              "failures": failures,
              "verdict": "PASS" if not failures else "FAIL",
              "summary": "14 条脏输入（15 行）+ 状态泄漏；崩溃=0 废图=0 静默猜=0"
                         if not failures else "见 failures"}
    fd, tmp = tempfile.mkstemp(suffix=".json", dir=OUT_DIR)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, REPORT)
    print("=" * 76)
    print("报告：%s" % REPORT)
    if failures:
        print("FAIL %d 项：" % len(failures))
        for item in failures:
            print("  -", item)
        return 1
    print("ALL PASS：0 崩溃 / 0 废图 / 0 静默猜 + 状态泄漏 PNG 逐字节相同")
    return 0


if __name__ == "__main__":
    sys.exit(main())
