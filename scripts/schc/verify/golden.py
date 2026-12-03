#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Golden report snapshots for the v2 verification corpus.

A golden entry stores a stable design fingerprint plus the verification
summary::

    {"id": "G1", "kind": "schematic",
     "design_hash": "…", "stats": {...}, "summary": {...}}

``design_hash`` covers the canonical DesignIR JSON (components, nets, ports,
styles); ``summary`` covers ERC/DRC/readability counters.  Template specs
(waveform/struct/curve) store only ``spec_hash`` because they have no
DesignIR.

The comparison is field-by-field, floats with an absolute tolerance, so a
golden diff names exactly what drifted instead of dumping two JSON blobs.
"""
from __future__ import annotations

import hashlib
import json
import os
from typing import Any, Iterable, Mapping

from .. import ir
from . import model

FORMAT = "schc-verify-golden-v1"
EPS = 1e-6


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"))


def digest(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def design_stats(design: ir.Design) -> dict[str, Any]:
    stats = {"sheets": len(design.sheets), "components": 0, "nets": 0, "pins": 0,
             "ports": 0, "kinds": {}}
    for sheet in design.sheets:
        stats["components"] += len(sheet.components)
        stats["nets"] += len(sheet.nets)
        stats["pins"] += sum(len(net.pins) for net in sheet.nets)
        stats["ports"] += len(sheet.ports)
        for comp in sheet.components:
            stats["kinds"][comp.kind] = stats["kinds"].get(comp.kind, 0) + 1
    stats["kinds"] = dict(sorted(stats["kinds"].items()))
    return stats


def entry_for(entry_id: str, kind: str, report: Mapping[str, Any] | None,
              design: ir.Design | Mapping[str, Any] | None = None,
              spec: Mapping[str, Any] | None = None) -> dict[str, Any]:
    item: dict[str, Any] = {"id": str(entry_id), "kind": str(kind)}
    if design is not None:
        d = model.as_design(design)
        item["design_hash"] = digest(d.as_dict())
        item["stats"] = design_stats(d)
    elif spec is not None:
        item["spec_hash"] = digest(spec)
    if report is not None:
        from .report import summary
        item["summary"] = summary(report)
    return item


def build_baseline(entries: Iterable[Mapping[str, Any]],
                   meta: Mapping[str, Any] | None = None) -> dict[str, Any]:
    rows = sorted(entries, key=lambda item: str(item["id"]).lower())
    return {"format": FORMAT, "version": 2,
            "count": len(rows), "entries": rows,
            "meta": dict(meta or {})}


def load_baseline(path: str) -> dict[str, Any]:
    with open(path, "r", encoding="utf-8") as handle:
        data = json.load(handle)
    if data.get("format") != FORMAT:
        raise ValueError("golden format %r != %r" % (data.get("format"), FORMAT))
    return data


def save_baseline(path: str, baseline: Mapping[str, Any]) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(baseline, handle, ensure_ascii=False, indent=2, sort_keys=False)
        handle.write("\n")


def _flatten(value: Any, prefix: str = "") -> dict[str, Any]:
    out: dict[str, Any] = {}
    if isinstance(value, Mapping):
        for key in value:
            out.update(_flatten(value[key], "%s.%s" % (prefix, key) if prefix else str(key)))
    elif isinstance(value, (list, tuple)):
        for idx, item in enumerate(value):
            out.update(_flatten(item, "%s[%d]" % (prefix, idx)))
    else:
        out[prefix or "$"] = value
    return out


def _values_equal(a: Any, b: Any) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(float(a) - float(b)) <= EPS
    return a == b


def diff_entry(old: Mapping[str, Any], new: Mapping[str, Any]) -> list[str]:
    """Return human-readable field diffs between two golden entries."""
    diffs: list[str] = []
    old_flat = _flatten(old)
    new_flat = _flatten(new)
    for key in sorted(set(old_flat) | set(new_flat)):
        if key not in old_flat:
            diffs.append("+%s = %r" % (key, new_flat[key]))
        elif key not in new_flat:
            diffs.append("-%s (was %r)" % (key, old_flat[key]))
        elif not _values_equal(old_flat[key], new_flat[key]):
            diffs.append("%s: %r -> %r" % (key, old_flat[key], new_flat[key]))
    return diffs


def compare(baseline: Mapping[str, Any], current: Iterable[Mapping[str, Any]]
            ) -> dict[str, Any]:
    golden = {str(item["id"]): item for item in baseline.get("entries") or []}
    fresh = {str(item["id"]): item for item in current}
    problems: list[dict[str, Any]] = []
    for entry_id in sorted(set(golden) | set(fresh)):
        if entry_id not in fresh:
            problems.append({"id": entry_id, "kind": "missing",
                             "diffs": ["entry present in golden but not in current corpus"]})
        elif entry_id not in golden:
            problems.append({"id": entry_id, "kind": "new",
                             "diffs": ["entry not in golden baseline"]})
        else:
            diffs = diff_entry(golden[entry_id], fresh[entry_id])
            if diffs:
                problems.append({"id": entry_id, "kind": "drift", "diffs": diffs})
    return {"ok": not problems, "checked": len(fresh),
            "golden_count": len(golden), "problems": problems}


__all__ = ["FORMAT", "canonical_json", "digest", "design_stats", "entry_for",
           "build_baseline", "load_baseline", "save_baseline", "compare",
           "diff_entry"]
