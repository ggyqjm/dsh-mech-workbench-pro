# -*- coding: utf-8 -*-
"""模板 ce_divider_bias：分压偏置共射放大（教材 §共射放大电路）。

参考拓扑 = 金标准 G1（Vin/Vout 挂在 C1 左端/C2 右端），元件顺序与节点编号
逐字沿用 G1——这样展开后的几何与该金标准同源，换参数不加坐标。
"""

def _c(etype, name, nodes, **kw):
    item = {"type": etype, "name": name, "nodes": [str(n) for n in nodes]}
    item.update(kw)
    return item


TEMPLATE = {
    "id": "ce_divider_bias",
    "aliases": ["共射放大", "分压偏置共射", "ce amplifier", "CE 放大"],
    # 只有 VCC 声明 default（题面通常显式给；其余必须由用户填，模板不猜值）
    "params": {
        "VCC": {"unit": "V", "default": "12"},
        "RB1": {"unit": "ohm"},
        "RB2": {"unit": "ohm"},
        "RC": {"unit": "ohm"},
        "RE": {"unit": "ohm"},
        "RL": {"unit": "ohm"},
        "C1": {"unit": "F"},
        "C2": {"unit": "F"},
    },
    # 参考网表（顺序 = G1；节点编号 1..6,0；0 = 地）
    "netlist": [
        _c("V", "VCC", ["1", "0"], value_from="VCC"),
        _c("R", "R1", ["1", "2"], value_from="RB1"),
        _c("R", "R2", ["2", "0"], value_from="RB2"),
        _c("R", "RC", ["1", "3"], value_from="RC"),
        _c("R", "RE", ["4", "0"], value_from="RE"),
        _c("Q", "Q1", ["3", "2", "4"], polarity="npn"),
        _c("C", "C1", ["5", "2"], value_from="C1"),
        _c("C", "C2", ["3", "6"], value_from="C2"),
        _c("R", "RL", ["6", "0"], value_from="RL"),
    ],
    "port_names": {"5": "Vin", "6": "Vout"},
    "open_ports": True,
}
