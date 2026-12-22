#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Generalisation & fault-injection gate for the schematic compiler.

Runs deterministic random combinational gate DAGs outside the 725 certified
corpus (render / DRC / ERC / electrical contract) and injects known netlist
faults to prove that the electrical contract rejects them.
"""
from __future__ import annotations
import argparse, json, os, random, sys, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'scripts'))
sys.path.insert(0, os.path.join(ROOT, '.pylibs'))
import schc.api
from schc.verify import electrical
from schc.symbols import LIBRARY_DIR, load_library

SY = load_library(LIBRARY_DIR)
KINDS = ['AND', 'OR', 'XOR', 'NAND', 'NOR', 'XNOR']


def random_gate_dag(seed: int, gates: int = 5, nin: int = 3, layers: int = 2):
    """随机两级逻辑 DAG：每个门的输出要么驱动后级门，要么是输出端口，
    不产生悬空输出脚（那是测试网表缺陷而非版式缺陷）。"""
    rng = random.Random(seed)
    ins = ['I%d' % k for k in range(nin)]
    types = []
    for g in range(1, gates + 1):
        types.append('NOT' if rng.random() < 0.15 else rng.choice(KINDS))
    roots = [gates]
    slots = {g: (1 if types[g - 1] == 'NOT' else 2) for g in range(1, gates + 1)}
    assigned = {g: [] for g in range(1, gates + 1)}
    # 非根门挂到后面的某个门（保证其输出被使用）。
    for g in range(gates, 0, -1):
        if g in roots:
            continue
        parents = [p for p in range(g + 1, gates + 1) if len(assigned[p]) < slots[p]]
        p = rng.choice(parents)
        assigned[p].append('N%d' % g)
    comps = []
    for g in range(1, gates + 1):
        avail = list(ins) + ['N%d' % h for h in range(1, g)]
        idx = 0
        while len(assigned[g]) < slots[g]:
            if len(avail) > 1:
                a = avail.pop(idx % len(avail))
            elif avail:
                a = avail[0]
            else:
                a = 'N%d' % g
            assigned[g].append(a)
            idx += 1
        if types[g - 1] == 'NOT':
            comps.append({'type': 'NOT', 'name': 'G%d' % g,
                          'pins': {'in': assigned[g][0], 'out': 'N%d' % g}})
        else:
            comps.append({'type': types[g - 1], 'name': 'G%d' % g,
                          'pins': {'in1': assigned[g][0], 'in2': assigned[g][1],
                                   'out': 'N%d' % g}})
    # 确保每个主输入端口至少有一个负载，避免测试网表自身的 ERC-007 噪声。
    from collections import Counter as _Counter
    use = _Counter()
    for c in comps:
        for k, v in c.get('pins', {}).items():
            if k != 'out' and isinstance(v, str) and v.startswith('I'):
                use[v] += 1
    for i in ins:
        if use[i]:
            continue
        for c in comps:
            pins = c.get('pins', {})
            for k in ('in1', 'in2'):
                v = pins.get(k)
                if isinstance(v, str) and v.startswith('I') and use[v] > 1:
                    # 若同门的另一个输入已是 i，则换一个门
                    other = pins.get('in2' if k == 'in1' else 'in1')
                    if other == i:
                        continue
                    use[v] -= 1
                    pins[k] = i
                    use[i] += 1
                    break
            if use[i]:
                break
    for o in roots:
        comps.append({'type': 'Port', 'name': 'N%d' % o, 'nodes': ['N%d' % o]})
    for i in ins:
        comps.append({'type': 'Port', 'name': i, 'nodes': [i]})
    return comps


def faulty_cases():
    C = lambda t, n, nodes, v=None: (
        {'type': t, 'name': n, 'nodes': nodes,
         **({'value': v} if v is not None else {})})
    return [
        ('voltage_source_short', 'ELEC-001',
         [C('V', 'V1', ['A', 'A'], 5), C('R', 'R1', ['A', '0'], '1k')]),
        ('conflicting_sources', 'ELEC-002',
         [C('V', 'V1', ['A', '0'], 5), C('V', 'V2', ['A', '0'], 3),
          C('R', 'R1', ['A', '0'], '1k')]),
        ('negative_resistance', 'ELEC-011',
         [C('V', 'V1', ['A', '0'], 5), C('R', 'R1', ['A', '0'], '-1k')]),
        ('zero_volt_rail_short', 'ELEC-012',
         [C('V', 'V1', ['VCC', '0'], 0), C('R', 'R1', ['VCC', '0'], '1k')]),
        ('floating_bjt_base', 'ELEC-007',
         [C('V', 'V1', ['VCC', '0'], 5), C('R', 'RC', ['VCC', 'C'], '1k'),
          C('Q', 'Q1', ['C', 'B', '0'])]),
    ]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--count', type=int, default=20)
    ap.add_argument('--json', default='')
    args = ap.parse_args()
    tmp = os.path.join(tempfile.gettempdir(), 'schc_fuzz')
    os.makedirs(tmp, exist_ok=True)
    rows = []
    t0 = time.time()
    for seed in range(args.count):
        nl = random_gate_dag(seed)
        out = os.path.join(tmp, 'fuzz_%d.png' % seed)
        row = {'seed': seed}
        try:
            r = schc.api.render({'netlist': nl, 'out': out, 'engine': 'schc',
                                 'render_backend': 'svg'})
            rep = r['report']
            row.update({
                'ok': True,
                'score': rep.get('exam_score'),
                'crossings': (rep.get('readability') or {}).get('crossings'),
                'drc': len((rep.get('drc') or {}).get('errors') or []),
                'erc': len((rep.get('erc') or {}).get('errors') or []),
                'electrical': (r.get('electrical') or {}).get('status'),
            })
        except Exception as exc:
            row.update({'ok': False, 'error': '%s: %s' % (type(exc).__name__, str(exc)[:160])})
        rows.append(row)

    mut = []
    for name, rule, nl in faulty_cases():
        row = {'name': name, 'expected_rule': rule}
        try:
            d = schc.api.validate({'netlist': nl, 'out': os.path.join(tmp, 'bad.png'),
                                   'engine': 'schc', 'render_backend': 'svg'})
            res = electrical.run(d, SY)
            rules = [e.get('rule') for e in res.get('errors', [])]
            row.update({'rejected': res.get('status') == 'fail',
                        'rules': rules, 'expected_present': rule in rules})
        except Exception as exc:
            # Front-end validation rejecting a malformed netlist also counts
            # as blocking it, but the rule-specific case should reach ELEC.
            row.update({'rejected': True, 'rules': [],
                        'expected_present': False,
                        'error': '%s: %s' % (type(exc).__name__, str(exc)[:120])})
        mut.append(row)

    good_ok = [r for r in rows if r.get('ok') and r.get('drc') == 0
               and r.get('erc') == 0 and r.get('electrical') == 'pass']
    expected_ok = all(m.get('rejected') and m.get('expected_present') for m in mut)
    summary = {
        'random_total': len(rows), 'random_clean': len(good_ok),
        'min_score': min([r.get('score', 0) for r in rows], default=0),
        'avg_score': round(sum(r.get('score', 0) for r in rows) / max(1, len(rows)), 2),
        'max_crossings': max([r.get('crossings', 0) for r in rows], default=0),
        'mutation_total': len(mut),
        'mutation_rejected': sum(1 for m in mut if m.get('rejected')),
        'mutation_expected': sum(1 for m in mut if m.get('expected_present')),
        'mutation_ok': expected_ok,
        'elapsed': round(time.time() - t0, 2),
    }
    print(json.dumps({'summary': summary, 'random': rows, 'mutations': mut},
                     ensure_ascii=False, indent=1))
    if args.json:
        with open(args.json, 'w', encoding='utf-8') as f:
            json.dump({'summary': summary, 'random': rows, 'mutations': mut},
                      f, ensure_ascii=False, indent=1)
    ok = len(good_ok) == len(rows) and expected_ok
    print('FUZZ %s: random %d/%d clean, mutations %d/%d expected' % (
        'PASS' if ok else 'FAIL', len(good_ok), len(rows),
        summary['mutation_expected'], len(mut)))
    return 0 if ok else 1


if __name__ == '__main__':
    raise SystemExit(main())