# -*- coding: utf-8 -*-
"""模板 inverting_amp：反相比例放大（运放 + R1/Rf + 同相端平衡电阻 R2）。

参考拓扑 = 金标准 G8（U1 引脚 [−, +, out] = [2, 0, 3]）+ 教材要求的
同相端接地电阻 R2（节点 4）。教材摆法（任务书 §7.3）：

  * R1 水平放在 Vin 与反相输入之间；
  * Rf 在上方反馈（从反相节点翻到输出）；
  * 同相端经 R2 接地；
  * 输出在右，RL 从输出对地。

坐标是**引擎内部资产**：只出现在本文件的 build_drawing 里，`spec` 里永远
只有 `template` + `params`（IR 纯净度不破，见 schematic_templates/__init__.py）。
"""

# 布局坐标（engine 格，y 向下；patch=2 行距）
# 运放符号（circuitikz op amp）在 3×4 分配框内实际只有约 1.7×1.4 格：
# 输入锚点 = 中心 (5.5,6) 左右 0.85 格、上下 ±0.35 格；输出锚点 (+0.85,0)。
# 端子直接落在真实锚点上，引线才是水平/竖直（否则线会搭在三角斜边上）。
_X_OP_L, _X_OP_R = 4.0, 7.0
_X_IN = 4.65
_X_OUT_A = 6.35
_Y_OP_T, _Y_OP_B = 4.0, 8.0
_Y_OP_MID = 6.0
_Y_IN = 5.65          # 反相输入端（−）行
_Y_IN2 = 6.35         # 同相输入端（+）行
_Y_FB = 1.0           # 反馈电阻横线
_Y_GND = 12.0         # 地轨
_X_VIN = 0.5          # 输入源竖线
_X_R1 = 2.0           # R1 本体中心
_X_OUT = 9.0          # 输出竖线 / RL 列
_Y_RL = 9.0           # RL 本体中心
_Y_R2 = 10.0          # R2 本体中心


def _c(etype, name, nodes, **kw):
    item = {"type": etype, "name": name, "nodes": [str(n) for n in nodes]}
    item.update(kw)
    return item


TEMPLATE = {
    "id": "inverting_amp",
    "aliases": ["反相放大", "反相比例放大", "inverting amplifier"],
    "params": {
        "VIN": {"unit": "V"},
        "R1": {"unit": "ohm"},
        "RF": {"unit": "ohm"},
        "RL": {"unit": "ohm"},
        # 同相端平衡电阻（教材要求"经电阻接地"）；声明默认值并回显，
        # 题面给了就覆盖——模板不猜未声明的值。
        "R2": {"unit": "ohm", "default": "1k"},
    },
    "netlist": [
        _c("V", "Vin", ["1", "0"], value_from="VIN"),
        _c("R", "R1", ["1", "2"], value_from="R1"),
        _c("R", "Rf", ["2", "3"], value_from="RF"),
        _c("U", "U1", ["2", "4", "3"]),
        _c("R", "R2", ["4", "0"], value_from="R2"),
        _c("R", "RL", ["3", "0"], value_from="RL"),
    ],
}


def _dev(elem, orient, axis, rect, pins):
    """组装与 grid.embed 同构的两端件字典。"""
    cx = (rect[0] + rect[2]) / 2.0
    cy = (rect[1] + rect[3]) / 2.0
    return {
        "name": elem["name"], "kind": elem["kind"], "type": elem["type"],
        "orient": orient,
        "a_node": elem["nodes"][0], "b_node": elem["nodes"][1],
        "axis": (_pt(axis[0]), _pt(axis[1])),
        "body_center": _pt((cx, cy)),
        "body_rect": tuple(round(v, 6) for v in rect),
        "pins": [_pt(pins[0]), _pt(pins[1])],
        "params": dict(elem.get("params") or {}),
        "element": elem, "value": elem.get("value"),
    }


def _pt(p):
    return (round(float(p[0]), 6), round(float(p[1]), 6))


def _block(elem, rect, terminals):
    return {
        "name": elem["name"], "kind": elem["kind"], "type": elem["type"],
        "rect": tuple(rect), "terminals": {k: _pt(v) for k, v in terminals.items()},
        "node_map": {"in1": elem["nodes"][0], "in2": elem["nodes"][1],
                     "out": elem["nodes"][2]},
        "nodes": list(elem["nodes"]),
        "params": dict(elem.get("params") or {}),
        "element": elem, "flip": False,
        # 端子已落在 circuitikz 运放的真实锚点上 → 引线可走锚点式（水平/
        # 竖直）；自动布局的端子在外接框角上，不能走锚点式（会变斜线）。
        "exact_anchors": True,
    }


def build_drawing(spec):
    """模板坐标 → 与 grid.embed 同构的 drawing（不读 spec.nodes）。"""
    import schematic_v2 as v2
    elements = v2.parse_netlist(spec)
    by = {e["name"]: e for e in elements}

    # 输入源：竖放，上端接输入横线，下端落地轨（Vin 从左边进）
    vin = _dev(by["Vin"], "270",
               ((_X_VIN, _Y_IN), (_X_VIN, _Y_IN + 1.0)),
               (_X_VIN - 0.5, _Y_IN, _X_VIN + 0.5, _Y_IN + 1.0),
               ((_X_VIN, _Y_IN), (_X_VIN, _Y_IN + 1.0)))
    # R1 水平（Vin 与反相输入之间）
    r1 = _dev(by["R1"], "h",
              ((_X_VIN, _Y_IN), (_X_OP_L, _Y_IN)),
              (_X_R1 - 0.5, _Y_IN - 0.175, _X_R1 + 0.5, _Y_IN + 0.175),
              ((_X_R1 - 0.5, _Y_IN), (_X_R1 + 0.5, _Y_IN)))
    # Rf 上方反馈
    r_fb = _dev(by["Rf"], "h",
                ((_X_OP_L - 1.0, _Y_FB), (_X_OUT, _Y_FB)),
                (5.0, _Y_FB - 0.175, 6.0, _Y_FB + 0.175),
                ((5.0, _Y_FB), (6.0, _Y_FB)))
    # R2 同相端 → 地
    r2 = _dev(by["R2"], "270",
              ((_X_IN, _Y_IN2), (_X_IN, _Y_GND)),
              (_X_IN - 0.175, _Y_R2 - 0.5, _X_IN + 0.175, _Y_R2 + 0.5),
              ((_X_IN, _Y_R2 - 0.5), (_X_IN, _Y_R2 + 0.5)))
    # RL 输出 → 地
    rl = _dev(by["RL"], "270",
              ((_X_OUT, _Y_OP_MID), (_X_OUT, _Y_GND)),
              (_X_OUT - 0.175, _Y_RL - 0.5, _X_OUT + 0.175, _Y_RL + 0.5),
              ((_X_OUT, _Y_RL - 0.5), (_X_OUT, _Y_RL + 0.5)))

    u1 = _block(by["U1"], (_X_OP_L, _Y_OP_T, _X_OP_R, _Y_OP_B), {
        "in1": (_X_IN, _Y_IN),
        "in2": (_X_IN, _Y_IN2),
        "out": (_X_OUT_A, _Y_OP_MID),
    })

    wires = [
        # Vin 下端 → 地轨
        ([(_X_VIN, _Y_IN + 1.0), (_X_VIN, _Y_GND)], "0", "Vin"),
        # Vin 上端 → R1 左端
        ([(_X_VIN, _Y_IN), (_X_R1 - 0.5, _Y_IN)], "1", "Vin"),
        # R1 右端 → 反相节点 2（在节点处断开：断点共享端点才能被
        # 预言机的连通分量合并；整段穿点会被当成"穿而不接"）
        ([(_X_R1 + 0.5, _Y_IN), (_X_OP_L - 1.0, _Y_IN)], "2", "R1"),
        ([(_X_OP_L - 1.0, _Y_IN), (_X_IN, _Y_IN)], "2", "R1"),
        # Rf 左端 → 节点 2（上方横线 + 竖直下来）
        ([(5.0, _Y_FB), (_X_OP_L - 1.0, _Y_FB), (_X_OP_L - 1.0, _Y_IN)],
         "2", "Rf"),
        # Rf 右端 → 输出节点 3
        ([(6.0, _Y_FB), (_X_OUT, _Y_FB), (_X_OUT, _Y_OP_MID)], "3", "Rf"),
        # 运放输出 → 输出节点 → RL 上端
        ([(_X_OUT_A, _Y_OP_MID), (_X_OUT, _Y_OP_MID),
          (_X_OUT, _Y_RL - 0.5)], "3", "U1"),
        # 同相端 → R2 上端
        ([(_X_IN, _Y_IN2), (_X_IN, _Y_R2 - 0.5)], "4", "U1"),
        # R2 下端 → 地轨
        ([(_X_IN, _Y_R2 + 0.5), (_X_IN, _Y_GND)], "0", "R2"),
        # RL 下端 → 地轨
        ([(_X_OUT, _Y_RL + 0.5), (_X_OUT, _Y_GND)], "0", "RL"),
    ]

    return {
        "nodes": {
            "0": (_X_VIN, _Y_GND),
            "1": (_X_VIN, _Y_IN),
            "2": (_X_OP_L - 1.0, _Y_IN),
            "3": (_X_OUT, _Y_OP_MID),
            "4": (_X_IN, _Y_IN2),
        },
        "devices": [vin, r1, r_fb, r2, rl],
        "blocks": [u1],
        "wires": wires,
        "ports": [],
        "opens": [],
        "supply": None,
        "ground": "0",
        "use_top_rail": False,
        "supply_row": None,
        "gnd_row": _Y_GND,
        "supply_taps": [],
        "gnd_taps": [(_X_VIN, _Y_GND), (_X_IN, _Y_GND), (_X_OUT, _Y_GND)],
        "bridge": None,
    }


TEMPLATE["build_drawing"] = build_drawing
