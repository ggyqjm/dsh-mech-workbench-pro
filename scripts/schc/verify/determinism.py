#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Determinism gate — same spec twice ⇒ identical TikZ / SVG / sidecar bytes.

Contract §6: ``determinism_gate`` — same spec twice must produce byte-identical
TikZ, SVG and sidecar.  The gate compiles the whole native pipeline twice (a
non-deterministic solver is as much a defect as an unstable serializer), then
per page compares:

    tex     ``render.tikz.build_tikz`` source bytes
    svg     ``render.svg.render_from_scene`` bytes
    sidecar ``render.sidecar.dumps`` bytes
    hash    the sidecar ``scene_hash`` against the SVG scene hash (same page,
            same geometry source) and across the two runs

``--full`` checks every electrical corpus entry; the default sample covers
every figure class (analog, digital, filter, multi-page, synthetic) while
keeping the gate fast enough for the one-command run.
"""
from __future__ import annotations

import hashlib
import os
import time
from typing import Any, Callable, Iterable, Mapping

from . import corpus, native_golden, pages

#: Stratified sample: component classes + page counts + synthetic archetypes.
DEFAULT_SAMPLE = ("G1", "G3", "G7", "G12", "G17", "G19", "F3",
                  "SYN01", "SYN04")


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _emit(entry: corpus.CorpusEntry, symbols: Mapping[str, Any]) -> dict[str, Any]:
    """Compile once and serialise every page in all three output formats."""
    from ..render import scene as render_scene
    from ..render import sidecar as render_sidecar
    from ..render import svg as render_svg
    from ..render import tikz as render_tikz

    compiled = native_golden.compile_native(entry.spec, symbols)
    design = compiled["design"]
    labeled = compiled["labeled"]
    pmap = pages.collect(design, placement=compiled["placement"],
                         routed=compiled["routed"], labeled=labeled)
    per_page: list[dict[str, Any]] = []
    for page in pmap.pages:
        sliced = pages.slice_labeled(labeled, page, pmap)
        # One symbol payload for all three serializers: TikZ accepts an explicit
        # registry while SVG/sidecar read labeled["symbols"]; comparing hashes
        # across differently-injected payloads would be a false positive.
        if symbols:
            sliced["symbols"] = {
                str(kind): (spec.as_dict() if hasattr(spec, "as_dict") else dict(spec))
                for kind, spec in symbols.items()}
        page_dict = page.to_dict()
        scene = render_scene.build_scene(sliced, page=page_dict)
        final = render_tikz.build_tikz(sliced, symbols=None, page=page_dict)
        tex = str(final["tex"])
        svg = render_svg.render_from_scene(scene)
        sidecar = render_sidecar.build(sliced, page=page_dict)
        sidecar_text = render_sidecar.dumps(sidecar)
        page_hashes = {
            "scene": str(scene.get("scene_hash") or ""),
            "tikz": str(final.get("scene_hash") or ""),
            "sidecar": str(sidecar.get("scene_hash") or ""),
            "sidecar_page": str((sidecar.get("pages") or [{}])[0].get("scene_hash")
                                if sidecar.get("pages") else ""),
        }
        per_page.append({
            "page": page.id,
            "tex": tex, "svg": svg, "sidecar": sidecar_text,
            "tex_sha": _sha256(tex.encode("utf-8")),
            "svg_sha": _sha256(svg.encode("utf-8")),
            "sidecar_sha": _sha256(sidecar_text.encode("utf-8")),
            "scene_hash": page_hashes["scene"],
            "format_hashes": page_hashes,
            "pages": len(pmap.pages),
        })
    return {"pages": per_page, "page_count": len(pmap.pages)}


def _compare(first: Mapping[str, Any], second: Mapping[str, Any]) -> list[str]:
    problems: list[str] = []
    a_pages = first.get("pages") or []
    b_pages = second.get("pages") or []
    if len(a_pages) != len(b_pages):
        return ["page count changed between runs: %d -> %d"
                % (len(a_pages), len(b_pages))]
    for a, b in zip(a_pages, b_pages):
        prefix = str(a.get("page"))
        if a["tex_sha"] != b["tex_sha"]:
            problems.append("%s: TikZ bytes differ (%s -> %s)"
                            % (prefix, a["tex_sha"][:12], b["tex_sha"][:12]))
        if a["svg_sha"] != b["svg_sha"]:
            problems.append("%s: SVG bytes differ (%s -> %s)"
                            % (prefix, a["svg_sha"][:12], b["svg_sha"][:12]))
        if a["sidecar_sha"] != b["sidecar_sha"]:
            problems.append("%s: sidecar bytes differ (%s -> %s)"
                            % (prefix, a["sidecar_sha"][:12],
                               b["sidecar_sha"][:12]))
        if a["scene_hash"] != b["scene_hash"]:
            problems.append("%s: scene_hash drifted (%s -> %s)"
                            % (prefix, a["scene_hash"][:12], b["scene_hash"][:12]))
        hashes = a.get("format_hashes") or {}
        if len({str(v) for v in hashes.values() if v}) > 1:
            problems.append("%s: scene hash not shared by TikZ/SVG/sidecar (%s)"
                            % (prefix, hashes))
        if not a["scene_hash"]:
            problems.append("%s: empty scene hash" % prefix)
    # Distinct pages must not share a hash (a flat single-page scene reused for
    # every page would otherwise look "deterministic").
    hashes = [str(page.get("scene_hash") or "") for page in a_pages]
    if len(hashes) > 1 and len(set(hashes)) != len(hashes):
        problems.append("duplicate scene_hash across pages: %s" % hashes)
    return problems


def run(root: str | None = None, full: bool = False,
        only: Iterable[str] | None = None,
        symbols: Mapping[str, Any] | None = None,
        logger: Callable[[str], None] | None = None) -> dict[str, Any]:
    root = root or native_golden.repo_root()
    say = logger or (lambda _msg: None)
    entries = [entry for entry in corpus.load_corpus(root) if entry.is_schematic]
    wanted = set(str(x) for x in (only or ()))
    if wanted:
        entries = [entry for entry in entries if entry.id in wanted]
    elif not full:
        entries = [entry for entry in entries if entry.id in set(DEFAULT_SAMPLE)]
    if symbols is None:
        symbols = native_golden._load_symbols(root)

    rows: list[dict[str, Any]] = []
    for entry in entries:
        started = time.perf_counter()
        row: dict[str, Any] = {"id": entry.id, "problems": []}
        try:
            first = _emit(entry, symbols)
            second = _emit(entry, symbols)
            row["problems"] = _compare(first, second)
            row["page_count"] = first.get("page_count")
            row["scene_hashes"] = [page.get("scene_hash")
                                   for page in first.get("pages") or []]
        except Exception as exc:  # noqa: BLE001
            row["problems"] = ["%s: %s" % (type(exc).__name__, exc)]
        row["status"] = "pass" if not row["problems"] else "fail"
        row["sec"] = round(time.perf_counter() - started, 3)
        rows.append(row)
        say("[%-4s] %-6s %d page(s)%s"
            % ("PASS" if row["status"] == "pass" else "FAIL", entry.id,
               row.get("page_count") or 0,
               "" if not row["problems"] else ": " + "; ".join(row["problems"])))
    failed = [row for row in rows if row["problems"]]
    return {"ok": not failed, "checked": len(rows), "failed": len(failed),
            "full": bool(full), "sample": sorted(entry.id for entry in entries),
            "rows": rows}


def summary_text(payload: Mapping[str, Any]) -> str:
    lines = ["determinism: %s (%d figures, %d failed%s)"
             % ("PASS" if payload.get("ok") else "FAIL",
                payload.get("checked", 0), payload.get("failed", 0),
                "" if payload.get("full") else ", sample mode")]
    for row in payload.get("rows") or []:
        if row.get("problems"):
            lines.append("  FAIL %-6s %s" % (row["id"],
                                             "; ".join(row["problems"])[:400]))
    return "\n".join(lines)


__all__ = ["DEFAULT_SAMPLE", "run", "summary_text"]