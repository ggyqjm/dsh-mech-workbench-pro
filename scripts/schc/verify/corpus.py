#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Corpus loading for the v2 verification gate.

The fixed corpus is the 42 frozen v1.7 golden specs
(``test/cases/schematic_specs.py``) plus the 7 hand-written synthetic specs in
``test/corpus/synthetic/*.json`` — the "42+7" target of the task contract.
Additional directories (e.g. the 200 random specs) can be loaded with
:func:`load_dir`.
"""
from __future__ import annotations

import importlib.util
import json
import os
from dataclasses import dataclass
from typing import Any, Iterable, Mapping


@dataclass(frozen=True)
class CorpusEntry:
    id: str
    source: str          # "golden" | "synthetic" | "dir"
    kind: str            # "schematic" | "template"
    spec: dict[str, Any]
    path: str | None = None

    @property
    def is_schematic(self) -> bool:
        return self.kind == "schematic"


def classify(spec: Mapping[str, Any]) -> str:
    """A spec with a non-empty ``netlist`` is an electrical schematic."""
    netlist = spec.get("netlist")
    return "schematic" if isinstance(netlist, list) and netlist else "template"


def _load_golden_module(root: str) -> Any:
    path = os.path.join(root, "test", "cases", "schematic_specs.py")
    if not os.path.isfile(path):
        raise FileNotFoundError("golden spec module not found: %s" % path)
    name = "_schc_verify_schematic_specs"
    module = importlib.util.module_from_spec(
        importlib.util.spec_from_file_location(name, path))
    assert module.__spec__ is not None and module.__spec__.loader is not None
    module.__spec__.loader.exec_module(module)
    return module


def natural_key(text: str) -> tuple:
    """Natural sort: G2 < G10, L2 < L10."""
    head = "".join(ch for ch in text if ch.isalpha())
    digits = "".join(ch for ch in text if ch.isdigit())
    return (head, int(digits) if digits else 0, text)


def load_golden(root: str) -> list[CorpusEntry]:
    """Load the 42 v1.7 golden specs from ``test/cases/schematic_specs.py``."""
    module = _load_golden_module(root)
    golden = getattr(module, "GOLDEN", None)
    if not isinstance(golden, dict):
        raise ValueError("schematic_specs.GOLDEN missing or not a dict")
    entries = []
    for name in sorted(golden, key=natural_key):
        spec = dict(golden[name])
        entries.append(CorpusEntry(id=str(name), source="golden",
                                   kind=classify(spec), spec=spec,
                                   path="test/cases/schematic_specs.py"))
    return entries


def _read_spec(path: str) -> dict[str, Any]:
    with open(path, "r", encoding="utf-8-sig") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise ValueError("spec file %s is not a JSON object" % path)
    return data


def load_dir(directory: str, source: str = "synthetic") -> list[CorpusEntry]:
    """Load every ``*.json`` spec in *directory* (non-recursive)."""
    if not os.path.isdir(directory):
        return []
    entries: list[CorpusEntry] = []
    for name in sorted(os.listdir(directory), key=natural_key):
        if not name.lower().endswith(".json"):
            continue
        path = os.path.join(directory, name)
        spec = _read_spec(path)
        entry_id = str(spec.get("id") or os.path.splitext(name)[0])
        payload = dict(spec.get("spec") or spec) if "spec" in spec else spec
        entries.append(CorpusEntry(id=entry_id, source=source,
                                   kind=classify(payload), spec=payload,
                                   path=os.path.relpath(path, os.getcwd())))
    return entries


def load_corpus(root: str, synthetic_dir: str | None = None
                ) -> list[CorpusEntry]:
    """Load the fixed 42+7 corpus (42 golden + 7 synthetic)."""
    golden = load_golden(root)
    synth = load_dir(synthetic_dir or os.path.join(root, "test", "corpus", "synthetic"))
    # guard: synthetic ids must not collide with golden ids
    seen = {entry.id for entry in golden}
    for entry in synth:
        if entry.id in seen:
            raise ValueError("corpus id collision: %s" % entry.id)
        seen.add(entry.id)
    return golden + synth


def counts(entries: Iterable[CorpusEntry]) -> dict[str, int]:
    rows = list(entries)
    return {
        "total": len(rows),
        "golden": sum(1 for e in rows if e.source == "golden"),
        "synthetic": sum(1 for e in rows if e.source == "synthetic"),
        "schematic": sum(1 for e in rows if e.kind == "schematic"),
        "template": sum(1 for e in rows if e.kind == "template"),
    }


def validate_structure(spec: Mapping[str, Any]) -> list[str]:
    """Structural validation of a legacy netlist spec (no symbol registry).

    Used by the random corpus generator to prove every emitted spec is legal
    without relying on the still-in-progress layout/route stack.
    """
    errors: list[str] = []
    netlist = spec.get("netlist")
    if not isinstance(netlist, list) or not netlist:
        return ["netlist missing/empty"]
    names: set[str] = set()
    node_counts: dict[str, int] = {}
    for idx, item in enumerate(netlist):
        if not isinstance(item, Mapping):
            errors.append("item[%d] not an object" % idx)
            continue
        name = str(item.get("name") or "")
        if not name:
            errors.append("item[%d] missing name" % idx)
            continue
        if name in names:
            errors.append("duplicate name %s" % name)
        names.add(name)
        if not item.get("type"):
            errors.append("%s missing type" % name)
        nodes = item.get("nodes")
        if nodes is None:
            nodes = list((item.get("pins") or {}).values())
        if not isinstance(nodes, (list, tuple)) or len(nodes) < 2:
            errors.append("%s has fewer than 2 nodes" % name)
            continue
        for node in nodes:
            node_counts[str(node)] = node_counts.get(str(node), 0) + 1
    for node, count in node_counts.items():
        if count < 2:
            errors.append("net %r has only %d pin(s)" % (node, count))
    for key, label in (spec.get("port_names") or {}).items():
        if str(key) not in node_counts:
            errors.append("port_names references unknown node %r" % key)
    return errors


__all__ = ["CorpusEntry", "classify", "natural_key", "load_golden", "load_dir",
           "load_corpus", "counts", "validate_structure"]
