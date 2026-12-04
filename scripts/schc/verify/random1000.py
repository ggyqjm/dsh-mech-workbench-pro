#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""1000-spec deterministic random corpus gate.

``schc.verify.random_specs`` already generates legal netlist specs from a
seeded RNG.  This gate hardens it for v3:

    * generates exactly 1000 specs and proves every one is structurally legal
      (unique refs, canonical pin order, every net has >= 2 pins, ports valid);
    * elaborates every spec through the v3 frontend and ``validate_design``;
    * runs ERC on every spec when the symbol library is available;
    * compiles a deterministic sample through the full native pipeline
      (place → route → label) to prove the corpus is actually compilable;
    * pins the generator output with a manifest digest under
      ``test/corpus/golden/random1000.json`` so a silently changed generator
      fails the gate instead of silently changing the corpus.

The generated JSON files are *not* committed (1000 files / ~2 MB of churn);
the manifest digest plus the seeded generator reproduce them exactly.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from typing import Any, Callable, Iterable, Mapping

from . import corpus, native_golden, random_specs

FORMAT = "schc.random1000.v1"
COUNT = 1000
SEED = 20261203
MANIFEST = os.path.join("test", "corpus", "golden", "random1000.json")
NATIVE_SAMPLE = 25


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def digest_specs(specs: Iterable[Mapping[str, Any]]) -> str:
    return hashlib.sha256(canonical_json(list(specs)).encode("utf-8")).hexdigest()


def _manifest_path(root: str) -> str:
    return os.path.join(root, MANIFEST)


def load_manifest(root: str) -> dict[str, Any] | None:
    path = _manifest_path(root)
    if not os.path.isfile(path):
        return None
    with open(path, "r", encoding="utf-8-sig") as handle:
        return json.load(handle)


def save_manifest(root: str, payload: Mapping[str, Any]) -> str:
    path = _manifest_path(root)
    directory = os.path.dirname(os.path.abspath(path))
    if directory:
        os.makedirs(directory, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=1)
        handle.write("\n")
    return path


def build_manifest(specs: list[dict[str, Any]], payload: Mapping[str, Any]
                   ) -> dict[str, Any]:
    archetypes: dict[str, int] = {}
    for spec in specs:
        generator = spec.get("generator") or {}
        name = str(generator.get("archetype") or "?")
        archetypes[name] = archetypes.get(name, 0) + 1
    return {
        "format": FORMAT,
        "version": 1,
        "count": len(specs),
        "seed": SEED,
        "digest": digest_specs(specs),
        "archetypes": dict(sorted(archetypes.items())),
        "generator": "schc.verify.random_specs.generate(%d, seed=%d)"
                     % (COUNT, SEED),
        "verified": {
            "structural_legal": int(payload.get("legal", 0)),
            "frontend_ok": int(payload.get("frontend_ok", 0)),
            "erc_clean": int(payload.get("erc_clean", 0)),
        },
    }


def run(root: str | None = None, symbols: Mapping[str, Any] | None = None,
        update_manifest: bool = False, materialize: str | None = None,
        native_sample: int = NATIVE_SAMPLE, seed: int = SEED,
        count: int = COUNT,
        logger: Callable[[str], None] | None = None) -> dict[str, Any]:
    root = root or native_golden.repo_root()
    say = logger or (lambda _msg: None)
    started = time.perf_counter()
    specs = random_specs.generate(count, seed=seed)
    digest = digest_specs(specs)
    structural = random_specs.check(specs)
    legal = count - len({str(item).split(":")[0] for item in structural})

    from ..frontend import elaborate
    from .. import ir

    frontend_errors: list[str] = []
    if symbols is None:
        symbols = native_golden._load_symbols(root)
    erc_errors: list[str] = []
    from . import erc as verify_erc

    frontend_ok = 0
    erc_clean = 0
    for spec in specs:
        try:
            design = elaborate(dict(spec))
            if spec.get("open_ports"):
                design.styles["open_ports"] = True
            problems = ir.validate_design(design)
            if problems:
                frontend_errors.extend("%s: %s" % (spec.get("id"), p)
                                       for p in problems)
                continue
            frontend_ok += 1
            if symbols:
                findings = verify_erc.run(design, symbols=symbols)["errors"]
                if findings:
                    erc_errors.extend("%s: %s %s" % (spec.get("id"),
                                                     f["rule"], f["message"])
                                      for f in findings)
                else:
                    erc_clean += 1
        except Exception as exc:  # noqa: BLE001
            frontend_errors.append("%s: %s: %s" % (spec.get("id"),
                                                   type(exc).__name__, exc))

    # Native pipeline sample: every k-th spec so the sample covers the whole
    # generated range and every archetype deterministically.
    step = max(1, count // max(1, int(native_sample)))
    sample = [specs[index] for index in range(0, count, step)][:native_sample]
    native_rows: list[dict[str, Any]] = []
    native_errors: list[str] = []
    for spec in sample:
        try:
            native_golden.compile_native(spec, symbols)
            native_rows.append({"id": spec.get("id"), "status": "pass"})
        except Exception as exc:  # noqa: BLE001
            native_rows.append({"id": spec.get("id"), "status": "error",
                                "error": "%s: %s" % (type(exc).__name__, exc)})
            native_errors.append("%s: %s: %s" % (spec.get("id"),
                                                 type(exc).__name__, exc))

    if materialize:
        os.makedirs(materialize, exist_ok=True)
        for spec in specs:
            path = os.path.join(materialize, "%s.json" % spec.get("id"))
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(spec, handle, ensure_ascii=False, indent=1)
        say("materialised %d specs → %s" % (len(specs), materialize))

    payload: dict[str, Any] = {
        "ok": False, "count": count, "legal": legal, "digest": digest,
        "frontend_ok": frontend_ok, "erc_clean": erc_clean,
        "structural_problems": structural,
        "frontend_problems": frontend_errors,
        "erc_problems": erc_errors,
        "native_sample": {"checked": len(native_rows), "failed": len(native_errors),
                          "rows": native_rows},
        "sec": round(time.perf_counter() - started, 3),
    }
    manifest = load_manifest(root)
    manifest_problems: list[str] = []
    if manifest is None:
        manifest_problems.append("manifest missing: %s" % MANIFEST)
    elif update_manifest:
        pass
    else:
        if int(manifest.get("count") or -1) != count:
            manifest_problems.append("manifest count %r != %d"
                                     % (manifest.get("count"), count))
        if str(manifest.get("digest") or "") != digest:
            manifest_problems.append("generator digest drift: %s != %s"
                                     % (manifest.get("digest"), digest))
    payload["manifest_problems"] = manifest_problems

    if update_manifest:
        saved = save_manifest(root, build_manifest(specs, payload))
        payload["manifest"] = saved
        payload["manifest_problems"] = []
        say("manifest written: %s (%d specs, digest %s)"
            % (saved, count, digest[:16]))
        payload["ok"] = (not structural and not frontend_errors and not erc_errors
                         and not native_errors)
        return payload

    ok = (legal == count and frontend_ok == count
          and (not symbols or erc_clean == count)
          and not native_errors and not manifest_problems)
    payload["ok"] = ok
    say("[%s] random corpus: %d/%d legal, %d/%d frontend, %d/%d ERC clean, "
        "%d/%d native sample, digest %s"
        % ("PASS" if ok else "FAIL", legal, count, frontend_ok, count,
           erc_clean, count, len(native_rows) - len(native_errors),
           len(native_rows), digest[:16]))
    for problem in (structural + frontend_errors + erc_errors + native_errors
                    + manifest_problems)[:12]:
        say("  [FAIL] %s" % problem)
    return payload


def summary_text(payload: Mapping[str, Any]) -> str:
    lines = [
        "random1000: %s (%d specs, digest %s)"
        % ("PASS" if payload.get("ok") else "FAIL", payload.get("count", 0),
           str(payload.get("digest") or "")[:16]),
        "  legal %d/%d; frontend %d/%d; ERC clean %d/%d; native sample %d/%d"
        % (payload.get("legal", 0), payload.get("count", 0),
           payload.get("frontend_ok", 0), payload.get("count", 0),
           payload.get("erc_clean", 0), payload.get("count", 0),
           int((payload.get("native_sample") or {}).get("checked", 0))
           - int((payload.get("native_sample") or {}).get("failed", 0)),
           int((payload.get("native_sample") or {}).get("checked", 0))),
    ]
    for problem in (payload.get("manifest_problems") or [])[:5]:
        lines.append("  MANIFEST: %s" % problem)
    return "\n".join(lines)


__all__ = ["FORMAT", "COUNT", "SEED", "MANIFEST", "NATIVE_SAMPLE",
           "canonical_json", "digest_specs", "load_manifest", "save_manifest",
           "build_manifest", "run", "summary_text"]