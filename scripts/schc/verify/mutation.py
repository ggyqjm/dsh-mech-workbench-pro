#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Mutation self-proof for the verification package.

Two layers:

1. **Fixture cases** (``test/corpus/mutations/*.case.json``) — hand-written
   positive *and* negative examples for ERC, DRC and readability.  A positive
   case must be reported as failing with the named rule; a negative control
   must stay clean.
2. **Programmatic mutations** (``test/corpus/mutations/mutations.json``) —
   known defects injected into a clean case (duplicate ref, pin on two nets,
   wire through body, shorted nets, …).  The verifier must "kill" every
   mutant by reporting the expected rule.

The kill rate is the self-proof that the gates are not vacuous: a verifier
that only ever returns "pass" fails this module.
"""
from __future__ import annotations

import copy
import json
import os
from dataclasses import dataclass, field
from typing import Any, Mapping

from . import drc, erc, readability


@dataclass
class CaseResult:
    id: str
    stage: str
    ok: bool
    expected: dict[str, Any] = field(default_factory=dict)
    actual: dict[str, Any] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {"id": self.id, "stage": self.stage, "ok": self.ok,
                "expected": self.expected, "actual": self.actual,
                "problems": self.problems}


def _load_json(path: str) -> Any:
    with open(path, "r", encoding="utf-8-sig") as handle:
        return json.load(handle)


def _rules_of(block: Mapping[str, Any]) -> list[str]:
    rules = [str(item.get("rule")) for item in block.get("errors") or []]
    rules += [str(item.get("rule")) for item in block.get("warnings") or []]
    return sorted(set(rules))


def evaluate_case(case: Mapping[str, Any]) -> CaseResult:
    stage = str(case.get("stage") or "erc").lower()
    expect = dict(case.get("expect") or {})
    if stage == "erc":
        block = erc.run(case["design"], symbols=case.get("symbols"))
        status = block["status"]
        actual = {"status": status, "rules": _rules_of(block),
                  "errors": len(block["errors"]), "warnings": len(block["warnings"])}
    elif stage == "drc":
        block = drc.run(case["design"], routed=case.get("routed"),
                        placement=case.get("placement"),
                        symbols=case.get("symbols"),
                        config=case.get("config"))
        status = block["status"]
        actual = {"status": status, "rules": _rules_of(block),
                  "errors": len(block["errors"]), "warnings": len(block["warnings"])}
    elif stage == "readability":
        result = readability.analyze(case["design"], routed=case.get("routed"),
                                     labeled=case.get("labeled"),
                                     symbols=case.get("symbols"),
                                     config=case.get("config"))
        status = result["details"]["status"]
        actual = {key: result[key] for key in
                  ("score", "label_overlap", "label_on_wire", "crossings",
                   "wire_length")}
        actual["status"] = status
    else:
        return CaseResult(str(case.get("id") or "?"), stage, False,
                          expect, {}, ["unknown stage %r" % stage])

    problems: list[str] = []
    wanted_status = expect.get("status")
    if wanted_status is not None and status != wanted_status:
        problems.append("status expected %r got %r" % (wanted_status, status))
    missing_rules = [rule for rule in expect.get("rules") or []
                     if rule not in actual.get("rules", [])]
    if missing_rules:
        problems.append("missing rules: %s (got %s)"
                        % (", ".join(missing_rules), ", ".join(actual.get("rules", []))))
    for key, minimum in (expect.get("min") or {}).items():
        value = actual.get(key)
        if value is None or float(value) < float(minimum):
            problems.append("%s expected >= %r got %r" % (key, minimum, value))
    return CaseResult(str(case.get("id") or "?"), stage, not problems,
                      expect, actual, problems)


# ---------------------------------------------------------------------------
# Programmatic mutation operators
# ---------------------------------------------------------------------------
def _sheet0(case: dict[str, Any]) -> dict[str, Any]:
    return case["design"]["sheets"][0]


def apply_mutation(case: dict[str, Any], op: str) -> dict[str, Any]:
    mutant = copy.deepcopy(case)
    sheet = _sheet0(mutant)
    if op == "duplicate_ref":
        comps = sheet["components"]
        if len(comps) < 2:
            raise ValueError("duplicate_ref needs >=2 components")
        comps[1]["ref"] = comps[0]["ref"]
    elif op == "unknown_kind":
        sheet["components"][0]["kind"] = "NoSuchKind"
    elif op == "pin_two_nets":
        nets = [n for n in sheet["nets"] if n.get("pins")]
        if len(nets) < 2:
            raise ValueError("pin_two_nets needs >=2 nets with pins")
        pin = str(nets[0]["pins"][0])
        if pin not in nets[1]["pins"]:
            nets[1]["pins"].append(pin)
    elif op == "port_missing_net":
        sheet.setdefault("ports", []).append(
            {"name": "BOGUS", "net": "NO_SUCH_NET", "direction": "in"})
    elif op == "empty_net":
        sheet.setdefault("nets", []).append(
            {"name": "EMPTY_NET", "class": "analog", "pins": [],
             "constraints": {}})
    elif op == "wire_through_body":
        routed = mutant.setdefault("routed", {})
        routed.setdefault("wires", []).append(
            {"net": "MID", "points": [[4.0, 5.2], [4.0, 6.4]]})
    elif op == "short_net":
        routed = mutant.setdefault("routed", {})
        routed.setdefault("wires", []).append(
            {"net": "GND", "points": [[5.2, 5.0], [5.2, 4.0]]})
    elif op == "gap_pin":
        for wire in mutant.setdefault("routed", {}).get("wires") or []:
            if wire.get("net") == "GND":
                wire["points"][0] = [1.2, 4.0]
                break
        else:
            raise ValueError("gap_pin needs a GND wire")
    elif op == "out_of_page":
        routed = mutant.setdefault("routed", {})
        routed.setdefault("wires", []).append(
            {"net": "GND", "points": [[1.0, 1.0], [-1.0, 1.0]]})
    elif op == "bad_junction":
        routed = mutant.setdefault("routed", {})
        routed.setdefault("junctions", []).append({"x": 10.0, "y": 10.0})
    elif op == "missing_junction":
        routed = mutant.setdefault("routed", {})
        routed.setdefault("wires", []).append(
            {"net": "MID", "points": [[3.5, 2.5], [3.5, 4.0]]})
    elif op == "zero_length":
        routed = mutant.setdefault("routed", {})
        routed.setdefault("wires", []).append(
            {"net": "GND", "points": [[3.0, 1.0], [3.0, 1.0]]})
    elif op == "non_orthogonal":
        routed = mutant.setdefault("routed", {})
        routed.setdefault("wires", []).append(
            {"net": "GND", "points": [[6.5, 1.0], [7.0, 1.5]]})
    elif op == "off_grid":
        routed = mutant.setdefault("routed", {})
        routed.setdefault("wires", []).append(
            {"net": "MID", "points": [[3.75, 1.25], [4.25, 1.25]]})
    elif op == "dangling":
        routed = mutant.setdefault("routed", {})
        routed.setdefault("wires", []).append(
            {"net": "MID", "points": [[6.5, 6.0], [7.0, 6.0]]})
    elif op == "foreign_pin":
        routed = mutant.setdefault("routed", {})
        routed.setdefault("wires", []).append(
            {"net": "GND", "points": [[2.0, 5.0], [1.0, 5.0]]})
    elif op == "component_out_of_page":
        moved = {"x": 25.0, "y": 6.0, "rot": 0, "mirror": 0}
        for comp in sheet["components"]:
            if comp.get("ref") == "R2":
                comp["pose"] = dict(moved)
        for block in ("placement", "routed"):
            poses = mutant.setdefault(block, {}).setdefault("poses", {})
            if "R2" in poses:
                poses["R2"] = dict(moved)
    elif op == "unrouted_net":
        routed = mutant.setdefault("routed", {})
        routed["wires"] = [w for w in routed.get("wires") or []
                           if str(w.get("net")) != "MID"]
        routed["opens"] = []
    elif op == "body_overlap":
        moved = {"x": 4.05, "y": 6.0, "rot": 0, "mirror": 0}
        for comp in sheet["components"]:
            if comp.get("ref") == "R2":
                comp["pose"] = dict(moved)
        for block in ("placement", "routed"):
            poses = mutant.setdefault(block, {}).setdefault("poses", {})
            if "R2" in poses:
                poses["R2"] = dict(moved)
    else:
        raise ValueError("unknown mutation op %r" % op)
    return mutant


def run_dir(root: str) -> dict[str, Any]:
    """Run all fixture cases + programmatic mutations under *root*."""
    fixture_dir = os.path.join(root, "test", "corpus", "mutations")
    results: list[CaseResult] = []
    cases: dict[str, dict[str, Any]] = {}
    if os.path.isdir(fixture_dir):
        for name in sorted(os.listdir(fixture_dir)):
            if not name.endswith(".case.json"):
                continue
            case = _load_json(os.path.join(fixture_dir, name))
            case.setdefault("id", name[:-len(".case.json")])
            cases[str(case["id"])] = case
            results.append(evaluate_case(case))

    mutations: list[dict[str, Any]] = []
    mutation_path = os.path.join(fixture_dir, "mutations.json")
    if os.path.isfile(mutation_path):
        mutation_spec = _load_json(mutation_path)
        for item in mutation_spec.get("mutations") or []:
            base_id = str(item.get("base") or "")
            if base_id not in cases:
                results.append(CaseResult(
                    str(item.get("id") or "?"), str(item.get("stage") or "?"),
                    False, dict(item), {}, ["base case %r not found" % base_id]))
                continue
            mutant = apply_mutation(cases[base_id], str(item.get("op")))
            mutant["id"] = str(item.get("id") or (base_id + "-" + str(item.get("op"))))
            mutant["stage"] = item.get("stage") or cases[base_id].get("stage", "erc")
            # A mutation is "killed" when the expected rule appears; severity may
            # be error or warning, so do not force a status here.
            mutant["expect"] = {"rules": list(item.get("expect_rules") or [])}
            result = evaluate_case(mutant)
            mutations.append(result.as_dict())
            results.append(result)

    fixture_results = [r.as_dict() for r in results if r.id not in
                       {str(m.get("id")) for m in mutations}]
    failures = [r for r in results if not r.ok]
    return {
        "ok": not failures,
        "fixtures": {"total": len(fixture_results),
                     "passed": sum(1 for r in fixture_results if r["ok"]),
                     "results": fixture_results},
        "mutations": {"total": len(mutations),
                      "killed": sum(1 for r in mutations if r["ok"]),
                      "survived": [r["id"] for r in mutations if not r["ok"]],
                      "results": mutations},
        "failures": [r.as_dict() for r in failures],
    }


__all__ = ["CaseResult", "evaluate_case", "apply_mutation", "run_dir"]
