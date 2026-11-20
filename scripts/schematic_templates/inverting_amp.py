# -*- coding: utf-8 -*-
"""模板 inverting_amp：反相比例放大（运放 + R1/Rf）。

参考拓扑 = 金标准 G8（U1 引脚 [−, +, out] = [2, 0, 3]，同相端接地）。
注意：v1.11 的 `port_names` 要求节点在布局里有坐标，而 Vin 源的正端是
**电源节点**（supply 不落 nodes_pos）——给节点 1 挂端口名会被可读拒答。
本模板先不带 port_names（输入由源位号 `Vin 1 V` 自带，输出节点留给后续
M5 的端口外置机制统一处理），拓扑与 G8 一致。
"""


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
    },
    "netlist": [
        _c("V", "Vin", ["1", "0"], value_from="VIN"),
        _c("R", "R1", ["1", "2"], value_from="R1"),
        _c("R", "Rf", ["2", "3"], value_from="RF"),
        _c("U", "U1", ["2", "0", "3"]),
        _c("R", "RL", ["3", "0"], value_from="RL"),
    ],
}
