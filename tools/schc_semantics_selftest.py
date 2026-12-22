#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Self-proof for netlist electrical contract, digital function and linear analog solvers."""
import os, sys, json
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'scripts'))
sys.path.insert(0, os.path.join(ROOT, '.pylibs'))
import schc.api
from schc.verify import electrical, functional, analog, nonlinear
from schc.symbols import LIBRARY_DIR, load_library
SY = load_library(LIBRARY_DIR)

def C(t, name, pins, *vals):
    d = {"type": t, "name": name, "nodes": [str(x) for x in pins]}
    if vals:
        d["value"] = vals[0]
    return d

def elec(nl):
    d = schc.api.validate({"netlist": nl, "out": "/tmp/selftest.png", "engine": "schc", "render_backend": "svg"})
    return electrical.run(d, SY)

cases = []
# 1. ideal voltage source shorted -> must fail ELEC-001
r = elec([C("V", "V1", ["A", "A"], 5)])
cases.append(("V source short detected", r["status"] == "fail" and any(e["rule"] == "ELEC-001" for e in r["errors"])))
# 2. two voltage sources conflicting -> fail
r = elec([C("V", "V1", ["A", "0"], 5), C("V", "V2", ["A", "0"], 3), C("R", "R1", ["A", "0"], "1k")])
cases.append(("conflicting sources detected", r["status"] == "fail" and any(e["rule"] == "ELEC-002" for e in r["errors"])))
# 3. valid divider -> pass
r = elec([C("V", "V1", ["IN", "0"], 10), C("R", "R1", ["IN", "OUT"], "1k"), C("R", "R2", ["OUT", "0"], "1k")])
cases.append(("divider electrical pass", r["status"] == "pass"))
# 4. opamp input short -> fail
r = elec([C("U", "U1", ["P", "P", "OUT", "0"], "opamp"), C("R", "RL", ["P", "0"], "1k")])
cases.append(("opamp input short detected", r["status"] == "fail"))
# 5. digital inverter truth table
net = [{"type": "V", "name": "V1", "nodes": ["IN", "0"], "value": 5},
       {"type": "NOT", "name": "G1", "pins": {"in": "IN", "out": "OUT"}},
       {"type": "R", "name": "RL", "nodes": ["OUT", "0"], "value": "1k"}]
res = functional.verify_combinational(net, ["IN"], lambda v: {"OUT": 1 - v["IN"]})
cases.append(("inverter truth table", bool(res.get("ok"))))
# 6. analog divider DC ratio
circ = analog.LinearCircuit([C("V", "V1", ["IN", "0"], 10), C("R", "R1", ["IN", "OUT"], "1k"), C("R", "R2", ["OUT", "0"], "1k")])
sol = circ.solve()
solv = sol.get("nodes") or {}
vout = solv.get("OUT")
cases.append(("divider Vout=5V", vout is not None and abs(vout - 5.0) < 1e-4))

# 7. nonlinear DC: zener clamp 5 V through 10k/10k
znl = [{"type": "V", "name": "V1", "nodes": ["IN", "0"], "value": 12},
       {"type": "R", "name": "Rs", "nodes": ["IN", "OUT"], "value": "10k"},
       {"type": "D_zener", "name": "DZ", "nodes": ["0", "OUT"], "value": 5},
       {"type": "R", "name": "RL", "nodes": ["OUT", "0"], "value": "10k"}]
zs = nonlinear.solve_dc(znl)
cases.append(("zener DC clamp 5V", 4.9 <= zs.nodes["OUT"] <= 5.2))
# 8. nonlinear DC: CMOS inverter low output
cnl = [{"type": "V", "name": "VDD", "nodes": ["VDD", "0"], "value": 5},
       {"type": "V", "name": "Vin", "nodes": ["IN", "0"], "value": 3},
       {"type": "M", "name": "MP", "nodes": ["OUT", "IN", "VDD"], "polarity": "pmos"},
       {"type": "M", "name": "MN", "nodes": ["OUT", "IN", "0"], "polarity": "nmos"}]
cs = nonlinear.solve_dc(cnl)
cases.append(("CMOS inverter DC low", 0 <= cs.nodes["OUT"] < 0.5))

ok = sum(1 for _, v in cases if v)
for name, v in cases:
    print(("PASS " if v else "FAIL ") + name)
print("summary: %d/%d PASS" % (ok, len(cases)))
sys.exit(0 if ok == len(cases) else 1)