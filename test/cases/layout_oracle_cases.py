# -*- coding: utf-8 -*-
"""v1.11.0 S9-M8：ELK 分层布局"他证"（离线测试，不进产品运行时）。

六张数电图（半加/全加/表决器/4-NAND 半加/DFF 反馈/4 选 1 MUX）的**纯连接表**
喂给 `tools/elk_layout.mjs`（elkjs 0.9.3，vendored 在 tools/vendor/，只在测试里
用 Node 跑），与我们的 `grid.embed` 分层结果比对：

  * 层数必须相等（差 1 即红）；
  * 交叉数：我们 ≤ ELK + 1（我们允许更多拐弯换可读性）；
  * 门-门总长：我们 ≤ ELK × 1.3（ELK 按自己的层距/行距归一化到我们的
    3 格/层、2 格/行再比）。

反馈环（L3 的 NOT→DFF）在两侧都先断回边再比——ELK layered 只吃 DAG，
不断环会把"谁在第几层"变成任意选择，不是有效他证。

缺 Node / 缺 ELK 包时 SKIP 并显式打印"未做 ELK 他证"，不许静默当真绿。

用法：python test/cases/layout_oracle_cases.py
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.dirname(os.path.dirname(HERE))
for _p in (os.path.join(PLUGIN, "scripts"), os.path.join(PLUGIN, "tools"), HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import digital_gate_cases as dc       # noqa: E402
import schematic_specs as S           # noqa: E402
import schematic_v2 as v2             # noqa: E402
import schematic_grid as grid         # noqa: E402

CHECKS = 0
FAILURES = []
OUT_PIN = ("out", "q", "qn", "y")
IN_PIN = ("in", "in1", "in2", "clk", "d", "clr", "s0", "s1", "d0",
          "d1", "d2", "d3", "en", "trg", "rst", "dis")
LAYER_PITCH = 3.0
ROW_PITCH = 2.0


def check(name, ok, note=""):
    global CHECKS
    CHECKS += 1
    if not ok:
        FAILURES.append(name)
    print("%-4s %-58s %s" % ("PASS" if ok else "FAIL", name, str(note)[:120]))


def figures():
    figs = {k: dict(v) for k, v in dc.FIGURES.items()
            if k in ("HA", "FA", "VOTER", "NAND_HA")}
    figs["L3"] = dict(S.GOLDEN["L3"])
    figs["L5"] = dict(S.GOLDEN["L5"])
    return figs


def graph_of(drawing):
    """drawing → (blocks, edges=[(u,v,net)], gate_nets)。"""
    blocks = {b["name"]: b for b in drawing.get("blocks") or []}
    net_pins = {}
    for b in blocks.values():
        for pin, net in (b.get("node_map") or {}).items():
            if net is None:
                continue
            net_pins.setdefault(str(net), []).append((b["name"], pin))
    edges = []
    for net, pins in net_pins.items():
        outs = [n for n, p in pins if p in OUT_PIN]
        ins = [n for n, p in pins if p in IN_PIN]
        for o in outs:
            for i in ins:
                if o != i:
                    edges.append((o, i, net))
    return blocks, edges


def drop_back_edges(blocks, edges):
    """DFS 去掉回边（只影响他证图；原 drawing 不动）。"""
    adj = {n: [] for n in blocks}
    for u, v, net in edges:
        adj[u].append((v, net))
    state = {n: 0 for n in blocks}       # 0=未访 1=栈内 2=完成
    back = set()

    def dfs(u):
        state[u] = 1
        for v, net in adj[u]:
            if state.get(v) == 1:
                back.add((u, v, net))
            elif state.get(v) == 0:
                dfs(v)
        state[u] = 2

    for n in sorted(blocks):
        if state[n] == 0:
            dfs(n)
    return [e for e in edges if e not in back], sorted(back)


def our_layers(blocks):
    """层：门级图用 level；块级图（DFF/MUX）按矩形左边分列。"""
    levels = [b.get("level") for b in blocks.values()]
    if all(v is not None for v in levels):
        lo = min(levels)
        rank = {n: int(b["level"]) - lo for n, b in blocks.items()}
    else:
        xs = sorted({round(b["rect"][0], 3) for b in blocks.values()})
        rank = {n: xs.index(round(b["rect"][0], 3))
                for n, b in blocks.items()}
    n_layer = max(rank.values()) + 1
    order = [[] for _ in range(n_layer)]
    for name in sorted(blocks, key=lambda x: (rank[x],
                                             blocks[x]["rect"][1], x)):
        order[rank[name]].append(name)
    return rank, order


def crossings(order, ranks, edges):
    """相邻层交叉数（长边按目标层位置投影到中间层，两侧同法）。"""
    pos = {n: i for layer in order for i, n in enumerate(layer)}
    total = 0
    for gap in range(len(order) - 1):
        items = []
        for u, v, _net in edges:
            ru, rv = ranks[u], ranks[v]
            if ru == rv:
                continue
            if ru > rv:
                u, v, ru, rv = v, u, rv, ru
            if ru <= gap < rv:
                items.append((pos[u], pos[v]))
        for i in range(len(items)):
            for j in range(i + 1, len(items)):
                if (items[i][0] - items[j][0]) * (items[i][1] - items[j][1]) < 0:
                    total += 1
    return total


def our_length(drawing, nets):
    total = 0.0
    for pts, net, _owner in drawing.get("wires") or []:
        if str(net) not in nets:
            continue
        total += sum(abs(pts[i + 1][0] - pts[i][0]) +
                     abs(pts[i + 1][1] - pts[i][1])
                     for i in range(len(pts) - 1))
    return round(total, 3)


def run_elk(blocks, edges):
    payload = {
        "nodes": [{"id": n, "w": 1.0,
                   "h": (b["rect"][3] - b["rect"][1])}
                  for n, b in blocks.items()],
        "edges": [{"s": u, "t": v} for u, v, _net in edges],
        "options": {"layerGap": LAYER_PITCH, "nodeGap": ROW_PITCH},
    }
    fd, path = tempfile.mkstemp(suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(payload, fh)
    try:
        proc = subprocess.run(
            ["node", os.path.join(PLUGIN, "tools", "elk_layout.mjs"), path],
            capture_output=True, text=True, encoding="utf-8", errors="replace")
    finally:
        os.unlink(path)
    try:
        return json.loads(proc.stdout or "{}")
    except Exception:
        return {"ok": False, "error": (proc.stdout or "")[:200]}


def elk_length_cells(elk, edges):
    """ELK 长度按自身层距/行距归一化到我们的 3 格/层、2 格/行。"""
    pos = elk["positions"]
    rank = elk["ranks"]
    xs = sorted({round(pos[n]["x"], 3) for n in pos})
    lgap = min([xs[i + 1] - xs[i] for i in range(len(xs) - 1)] or [1.0])
    ys = {}
    for n, r in rank.items():
        ys.setdefault(r, []).append(pos[n]["y"])
    rgap = 1.0
    for arr in ys.values():
        arr = sorted(arr)
        diffs = [arr[i + 1] - arr[i] for i in range(len(arr) - 1)
                 if arr[i + 1] > arr[i]]
        if diffs:
            rgap = min(rgap, min(diffs))
    total = 0.0
    for u, v, _net in edges:
        a, b = pos[u], pos[v]
        dx = abs((a["x"] + a["w"] / 2) - (b["x"] + b["w"] / 2))
        dy = abs((a["y"] + a["h"] / 2) - (b["y"] + b["h"] / 2))
        total += dx / lgap * LAYER_PITCH + dy / rgap * ROW_PITCH
    return round(total, 3)


def main():
    if not shutil.which("node"):
        print("SKIP：未做 ELK 他证（Node 不可用）")
        return 0
    figs = figures()
    print("== ELK 他证：六张数电图（纯连接表 → layered）==")
    print("%-8s %6s %6s %10s %10s %8s %s"
          % ("图", "层(我)", "层(ELK)", "交叉(我)", "交叉(ELK)",
             "总长比", "反馈断边"))
    skipped = False
    for name, spec in figs.items():
        drawing = grid.embed(v2.parse_netlist(spec), spec, pitch=2.0)
        blocks, all_edges = graph_of(drawing)
        if not blocks:
            check("%s 有块级图元" % name, False, "blocks=0")
            continue
        edges, back = drop_back_edges(blocks, all_edges)
        orank, oorder = our_layers(blocks)
        o_cross = crossings(oorder, orank, edges)
        o_len = our_length(drawing, {net for _u, _v, net in edges})

        elk = run_elk(blocks, edges)
        if elk.get("skip"):
            print("SKIP：未做 ELK 他证（%s）" % elk.get("error"))
            skipped = True
            break
        if not elk.get("ok"):
            check("%s ELK 布局" % name, False,
                  str(elk.get("error") or "")[:110])
            continue
        e_rank = elk["ranks"]
        e_order = elk["order"]
        e_cross = crossings(e_order, e_rank, edges)
        e_len = elk_length_cells(elk, edges)
        ratio = (o_len / e_len) if e_len else (1.0 if o_len == 0 else 999.0)
        print("%-8s %6d %6d %10d %10d %8.3f %s"
              % (name, len(oorder), elk["layers"], o_cross, e_cross, ratio,
                 "↓".join("%s→%s" % (u, v) for u, v, _n in back) or "-"))
        check("%s 层数与 ELK 相等" % name,
              len(oorder) == elk["layers"],
              "%d vs %d" % (len(oorder), elk["layers"]))
        check("%s 交叉数 ≤ ELK+1" % name, o_cross <= e_cross + 1,
              "%d vs %d" % (o_cross, e_cross))
        check("%s 门-门总长 ≤ ELK×1.3" % name, o_len <= e_len * 1.3 + 1e-9,
              "%.2f / %.2f = %.3f 格" % (o_len, e_len, ratio))

    if skipped:
        print("\nSKIP：未做 ELK 他证（ELK 包不可用，详见上方）")
        return 0
    print("\n%d checks, %d failures" % (CHECKS, len(FAILURES)))
    if FAILURES:
        for f in FAILURES:
            print("  FAIL: %s" % f)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
