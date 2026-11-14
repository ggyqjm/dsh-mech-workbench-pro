# -*- coding: utf-8 -*-
"""门 A：oracle 变异测试（MUT-W21）——证明"全绿"不是被放软的尺子量出来的。

MUT-W21-a：从一张已绿图删掉一根"唯一连接"的导线 → oracle 必须由 ok 变 false。
MUT-W21-b：把某个 Port 挪回与块端子同点（即 L2/L5 修前的病态）→ oracle 必须判 short。

前提先断言（选靶前先证明"唯一连接"，避免变异选错靶产生假警报）；
两项变异都必须让 oracle 红，任一绿则本轮不算过。
"""
import os
import re
import sys

if sys.stdout is not None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, os.path.join(ROOT, "tools"))

import tikz_cases as tc                    # noqa: E402
import schematic_oracle as oracle          # noqa: E402

CANDIDATES = ["G1", "G9", "G12", "G17", "L2", "L5", "F3", "G2", "G10"]
PASS, FAIL = "PASS", "FAIL"
_results = []


def check(name, ok, detail=""):
    _results.append((name, bool(ok), detail))
    print("[%s] %-46s %s" % (PASS if ok else FAIL, name, detail))
    return bool(ok)


def _build(item_id):
    return tc.build_drawing(item_id, pitch=2.0, bridge_style="diamond")


_BASE_CACHE = {}


def _render(spec, drawing, stem):
    """emit → compile → parse → sidecar → oracle（与 tikz_cases 同一链路）。

    v1.7.3 T3：MUT-a / MUT-b 两轮各自渲染同一批基线（mutbase_<id>），
    完全相同的编译做两遍；这里按 stem 缓存基线结果，省掉重复渲染。
    """
    if stem.startswith("mutbase_") and stem in _BASE_CACHE:
        return _BASE_CACHE[stem]
    tex = tc.emit_tikz(drawing, spec)
    target = float(spec.get("size_cm") or 9.0)
    info = tc.compile_tikz(tex, stem, target)
    with open(tc._resolve_out(info["tex"]), encoding="utf-8") as fh:
        td = tc.parse_tex(fh.read())
    svg_data = oracle.parse_svg(tc._resolve_out(info["svg"]))
    sidecar, note = tc.build_sidecar(drawing, td, svg_data, info["scale"])
    if sidecar is None:
        out = ({"ok": False,
                "mismatch": [{"kind": "calib", "detail": note}]}, info)
    else:
        out = (oracle.compare(spec, svg_data, sidecar), info)
    if stem.startswith("mutbase_"):
        _BASE_CACHE[stem] = out
    return out


_NUM = r"-?\d+\.?\d*"
_COORD = r"\(%s,\s*%s\)" % (_NUM, _NUM)


def _pure_wire_lines(tex):
    """纯折线导线行：\\draw (a,b) -- (c,d) ...;（排除 to[]/node[]/锚点引线）。"""
    # 注意：_COORD 内部不得有捕获组，否则 m.group(1) 只拿到第一个数字。
    pattern = re.compile(
        r"^\s*\\draw\s+((?:%s\s*(?:--\s*)?)+)\s*;\s*$" % _COORD)
    lines = []
    for line in tex.splitlines():
        m = pattern.match(line)
        if not m:
            continue
        if "to[" in line or "node[" in line or "circle" in line:
            continue
        # 锚点引用形如 (Q1.B)/(bname.west)，首字符是字母；坐标 (0.5000, ...)
        # 首字符是数字。若用 \(\w+\.\w+ 会把每个坐标都当锚点排除（\w 含数字）。
        if re.search(r"\(\s*[A-Za-z][A-Za-z0-9_]*\.\w+", line):
            continue
        nums = [float(v) for v in re.findall(_NUM, m.group(1))]
        pts = list(zip(nums[0::2], nums[1::2]))
        if len(pts) >= 2:
            lines.append((line, pts))
    return lines


def find_leaf_wire(tex):
    """找"只被一条导线连到器件引脚"的端点 → (line, end, reason)。"""
    lines = _pure_wire_lines(tex)
    td = tc.parse_tex(tex)
    dev_ends = set()
    for p1, p2, _b in td["devices"]:
        dev_ends.add((round(p1[0], 6), round(p1[1], 6)))
        dev_ends.add((round(p2[0], 6), round(p2[1], 6)))

    def key(p):
        return (round(p[0], 6), round(p[1], 6))

    incident = {}
    for idx, (_line, pts) in enumerate(lines):
        for end in (key(pts[0]), key(pts[-1])):
            if end in dev_ends:
                incident.setdefault(end, []).append(idx)
    leaves = [(end, idxs[0]) for end, idxs in incident.items() if len(idxs) == 1]
    if not leaves:
        return None, None, ("未找到唯一连接的引脚导线（纯导线 %d 条，器件端点 %d）"
                            % (len(lines), len(dev_ends)))
    end, idx = leaves[0]
    return lines[idx][0], end, ("删唯一连接导线（端点 %s，器件端点 %d，"
                                "纯导线 %d）" % (end, len(dev_ends), len(lines)))


def find_port_near_terminal(drawing):
    """找"与块端子相距 1 格"的 PORT 引脚。"""
    ports = [p for p in drawing.get("ports", []) if p.get("pin")]
    if not ports:
        return None
    for port in ports:
        for blk in drawing.get("blocks", []):
            for tname, tpos in blk["terminals"].items():
                dx = abs(port["pos"][0] - tpos[0])
                dy = abs(port["pos"][1] - tpos[1])
                if (dx < 1.0 + 1e-6 and dy < 1e-6) or \
                        (dy < 1.0 + 1e-6 and dx < 1e-6):
                    if dx < 1e-6 and dy < 1e-6:
                        continue        # 已在端子上 = 修前病态
                    return port["name"], blk["name"], tname, tpos
    return None


def run_mut_a():
    for item_id in CANDIDATES:
        try:
            spec, _el, drawing = _build(item_id)
            tex = tc.emit_tikz(drawing, spec)
        except Exception as exc:                              # noqa: BLE001
            print("  跳过 %s（构建失败：%s）" % (item_id, exc))
            continue
        line, end, why = find_leaf_wire(tex)
        if line is None:
            print("  跳过 %s（%s）" % (item_id, why))
            continue
        res, _info = _render(spec, drawing, "mutbase_" + item_id)
        if not res.get("ok"):
            print("  跳过 %s（基线不绿）" % item_id)
            continue
        check("基线 %s（pitch=2）为绿" % item_id, True, "ok=True mismatch=[]")
        mutated = tex.replace(line + "\n", "", 1)
        if mutated == tex:
            mutated = tex.replace(line, "", 1)
        if mutated == tex:
            check("MUT-W21-a 删除行", False, "删除失败：%s" % line.strip()[:60])
            return
        target = float(spec.get("size_cm") or 9.0)
        info = tc.compile_tikz(mutated, "mut_w21a", target)
        with open(tc._resolve_out(info["tex"]), encoding="utf-8") as fh:
            td = tc.parse_tex(fh.read())
        svg_data = oracle.parse_svg(tc._resolve_out(info["svg"]))
        sidecar, note = tc.build_sidecar(drawing, td, svg_data, info["scale"])
        if sidecar is None:
            check("MUT-W21-a oracle 变红", False, "sidecar 标定失败：%s" % note)
            return
        out = oracle.compare(spec, svg_data, sidecar)
        kinds = [m.get("kind") for m in (out.get("mismatch") or [])]
        check("MUT-W21-a oracle 变红（floating/short）",
              out.get("ok") is False
              and any(k in ("floating", "short", "open") for k in kinds),
              "%s 图=%s；kinds=%s；首个=%s"
              % (why, item_id, kinds, (out.get("mismatch") or [{}])[0]))
        return
    check("MUT-W21-a 前提（唯一连接导线）", False, "候选图里找不到可删的唯一连接导线")


def run_mut_b():
    for item_id in CANDIDATES:
        try:
            spec, _el, drawing = _build(item_id)
        except Exception as exc:                              # noqa: BLE001
            print("  跳过 %s（构建失败：%s）" % (item_id, exc))
            continue
        found = find_port_near_terminal(drawing)
        if not found:
            print("  跳过 %s（无 PORT 紧邻块端子）" % item_id)
            continue
        res, _info = _render(spec, drawing, "mutbase_" + item_id)
        if not res.get("ok"):
            print("  跳过 %s（基线不绿）" % item_id)
            continue
        check("基线 %s（pitch=2）为绿" % item_id, True, "ok=True mismatch=[]")
        port_name, blk_name, tname, tpos = found
        # 变异：端口挪回端子同点 + 删其引线（L2/L5 修前病态）
        for port in drawing["ports"]:
            if port["name"] == port_name:
                port["pos"] = (tpos[0], tpos[1])
                break
        before = len(drawing["wires"])
        drawing["wires"] = [w for w in drawing["wires"] if w[2] != port_name]
        check("MUT-W21-b 变异落地（端口回端子并删引线）",
              len(drawing["wires"]) == before - 1,
              "端口 %s → %s.%s@%s；删线 %d→%d"
              % (port_name, blk_name, tname, tpos, before,
                 len(drawing["wires"])))
        out, _info2 = _render(spec, drawing, "mut_w21b_" + item_id)
        kinds = [m.get("kind") for m in (out.get("mismatch") or [])]
        check("MUT-W21-b oracle 判 short",
              out.get("ok") is False and "short" in kinds,
              "图=%s；kinds=%s；首个=%s"
              % (item_id, kinds, (out.get("mismatch") or [{}])[0]))
        return
    check("MUT-W21-b 前提（端口紧邻块端子）", False,
          "候选图里找不到可回挪的端口")


def main():
    run_mut_a()
    run_mut_b()
    failed = [r for r in _results if not r[1]]
    print("== TOTAL: %s ==" % (PASS if not failed else FAIL))
    for name, _ok, detail in failed:
        print("  未过：%s :: %s" % (name, detail))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
