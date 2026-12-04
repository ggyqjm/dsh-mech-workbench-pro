#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Real TeX/TikZ font-metric probe for schematic v3 (contract §3/§6).

The v2 label solver measured text with a hand-written Times-like width table.
v3 requires *real* font metrics: glyph advance widths are measured once by a
real TeX engine through TikZ/LaTeX and cached, so the label solver and both
renderers (TikZ + SVG) share one measured table.

Design constraints
------------------
* **Probe, not guess**: the cache is produced by compiling a tiny standalone
  TeX document with the repo's tectonic toolchain (``tools/tikz_toolchain``),
  which measures each glyph with ``\\settowidth`` / ``\\settototalheight`` and
  prints a ``SCHC-METRIC|...`` line into the TeX log (``--keep-logs``).
* **Cache**: results are stored in ``font_metrics_cache.json`` next to this
  module.  Loading the cache never compiles anything; regeneration is an
  explicit ``python -m scripts.schc.label.fontprobe --write-cache`` action.
* **Fail loud**: a missing/broken engine, a failed compile or a malformed log
  raises :class:`FontProbeError`.  There is no silent fallback inside the
  probe itself.  (``metrics.py`` may fall back to the built-in table only when
  the caller explicitly selects the ``table`` provider.)
* **Deterministic**: the generated cache has no timestamps, sorted keys and a
  fixed probe document (its SHA-256 is recorded).  Same engine + fonts ->
  byte-identical cache.

Usage::

    python -m scripts.schc.label.fontprobe --write-cache [--json]
    python -m scripts.schc.label.fontprobe --check
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from typing import Any, Iterable

SCHEMA = "schc.fontprobe.v1"
CACHE_FILENAME = "font_metrics_cache.json"
REFERENCE_SIZE_PT = 10.0

# Font families that the renderer can select (see label.metrics.TextStyle).
FAMILIES: tuple[tuple[str, str], ...] = (
    ("serif", "\\rmfamily"),
    ("sans", "\\sffamily"),
    ("mono", "\\ttfamily"),
)

# Probe samples: (character, TeX fragment).  Only characters that TeX text
# mode can typeset without extra font packages are listed; anything else
# (CJK, exotic symbols) keeps the conservative fallback in metrics.py.
_SAFE_CHARS: list[tuple[str, str]] = []
for _ch in ("abcdefghijklmnopqrstuvwxyz"
            "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
            "0123456789"):
    _SAFE_CHARS.append((_ch, _ch))
for _ch, _tex in (
        (" ", " "), (".", "."), (",", ","), (":", ":"), (";", ";"),
        ("-", "-"), ("+", "+"), ("=", "="), ("/", "/"), ("|", "|"),
        ("(", "("), (")", ")"), ("[", "["), ("]", "]"), ("<", "<"),
        (">", ">"), ("?", "?"), ("!", "!"), ("'", "'"), ("*", "*"),
        ("@", "@"), ("_", "\\_"), ("#", "\\#"), ("%", "\\%"),
        ("&", "\\&"), ("$", "\\$"), ("{", "\\{"), ("}", "\\}"),
        ("~", "\\textasciitilde{}"), ("^", "\\textasciicircum{}"),
        ("\\", "\\textbackslash{}"),
):
    _SAFE_CHARS.append((_ch, _tex))

_METRIC_RE = re.compile(
    r"SCHC-METRIC\|(?P<family>[a-z]+)\|(?P<index>\d+)\|"
    r"(?P<width>-?\d+(?:\.\d+)?)pt\|(?P<height>-?\d+(?:\.\d+)?)pt")


class FontProbeError(RuntimeError):
    """Loud font-probe failure (engine missing, compile failed, bad log)."""

    def __init__(self, code: str, message: str, detail: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.detail:
            out["detail"] = self.detail
        return out


# ---------------------------------------------------------------------------
# Probe document
# ---------------------------------------------------------------------------
def build_probe_tex(families: Iterable[str] = ("serif", "sans", "mono"),
                    reference_size_pt: float = REFERENCE_SIZE_PT) -> str:
    """Return the deterministic standalone TeX used to measure glyph widths."""
    family_cmds = dict(FAMILIES)
    unknown = [family for family in families if family not in family_cmds]
    if unknown:
        raise FontProbeError("bad_family",
                             "unknown font family/families: %r" % (unknown,))
    lines = [
        "\\documentclass[border=2mm]{standalone}",
        "\\usepackage{calc}",
        "\\newlength{\\schcw}",
        "\\newlength{\\schch}",
        "\\newcommand{\\schcprobe}[3]{%",
        "  \\settowidth{\\schcw}{#3}%",
        "  \\settototalheight{\\schch}{#3}%",
        "  \\typeout{SCHC-METRIC|#1|#2|\\the\\schcw|\\the\\schch}%",
        "}",
        "\\begin{document}",
    ]
    for family in families:
        lines.append("%% family: %s" % family)
        lines.append("%s\\fontsize{%spt}{%spt}\\selectfont"
                     % (family_cmds[family], _num(reference_size_pt),
                        _num(reference_size_pt * 1.2)))
        for index, (_char, tex) in enumerate(_SAFE_CHARS):
            lines.append("\\schcprobe{%s}{%d}{%s}" % (family, index, tex))
    lines += ["\\end{document}", ""]
    return "\n".join(lines)


def _num(value: float) -> str:
    text = "%.4f" % float(value)
    return text.rstrip("0").rstrip(".")


def sample_characters() -> list[str]:
    """Characters covered by the probe (stable order, used by the cache)."""
    return [char for char, _tex in _SAFE_CHARS]


# ---------------------------------------------------------------------------
# Toolchain plumbing (reuse the repo's tectonic discovery, never a second one)
# ---------------------------------------------------------------------------
def _repo_root() -> str:
    return os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.dirname(os.path.abspath(__file__)))))


def _load_toolchain() -> Any:
    tools_dir = os.path.join(_repo_root(), "tools")
    if tools_dir not in sys.path:
        sys.path.insert(0, tools_dir)
    import tikz_toolchain  # type: ignore  # noqa: E402

    return tikz_toolchain


def _run_engine(tex: str, workdir: str, only_cached: bool) -> tuple[bool, str]:
    """Compile *tex* with tectonic --keep-logs; return (ok, log text)."""
    toolchain = _load_toolchain()
    engine = toolchain.find_tectonic()
    if not engine.get("path"):
        raise FontProbeError(
            "tex_engine_missing",
            "找不到 tectonic 引擎（$MECH_TECTONIC → tools/bin/tectonic → PATH；"
            "本次来源 %r）——用 tools/fetch_tectonic.py 修复" % engine.get("source"),
            detail=str(engine))
    cache = toolchain.find_tex_cache()
    if not cache.get("path") or not cache.get("has_bundles"):
        raise FontProbeError(
            "tex_cache_missing",
            "TeX 缓存不可用（$MECH_TEX_CACHE=%r，需 <cache>/bundles/ 非空）"
            % cache.get("path"))
    os.makedirs(workdir, exist_ok=True)
    stem = "fontprobe"
    tex_path = os.path.join(workdir, stem + ".tex")
    with open(tex_path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(tex)
    env = dict(os.environ,
               TECTONIC_CACHE_DIR=str(cache["path"]),
               TEMP=os.path.join(str(cache["path"]), "tmp"),
               TMP=os.path.join(str(cache["path"]), "tmp"))
    argv = [str(engine["path"]), "-X", "compile", "--keep-logs"]
    if only_cached:
        argv.append("-C")
    argv += [stem + ".tex", "--outdir", workdir]
    try:
        proc = subprocess.run(argv, cwd=workdir, env=env, capture_output=True,
                              timeout=180, shell=False)
    except OSError as exc:  # pragma: no cover - environment specific
        raise FontProbeError("tex_engine_missing",
                             "tectonic 无法启动：%s" % exc) from exc
    log_path = os.path.join(workdir, stem + ".log")
    log_text = ""
    if os.path.isfile(log_path):
        with open(log_path, "r", encoding="utf-8", errors="replace") as handle:
            log_text = handle.read()
    console = ((proc.stdout or b"") + (proc.stderr or b"")).decode(
        "utf-8", errors="replace")
    pdf = os.path.join(workdir, stem + ".pdf")
    ok = proc.returncode == 0 and os.path.isfile(pdf) and os.path.getsize(pdf) > 0
    return ok, log_text + "\n" + console


def _compile_probe(tex: str) -> tuple[dict[str, dict[str, float]], dict[str, Any]]:
    """Compile the probe once (cached-only first, one network retry) and parse."""
    tmp_root = os.path.join(_repo_root(), "tools", "tex-cache", "tmp")
    os.makedirs(tmp_root, exist_ok=True)
    workdir = tempfile.mkdtemp(prefix="schc-fontprobe-", dir=tmp_root)
    try:
        ok, log = _run_engine(tex, workdir, only_cached=True)
        fetched = False
        if not ok:
            ok, log = _run_engine(tex, workdir, only_cached=False)
            fetched = True
        if not ok:
            tail = "\n".join(line for line in log.splitlines() if line.strip())[-2000:]
            raise FontProbeError("tex_compile_failed",
                                 "字体探针 TeX 编译失败（tectonic）", detail=tail)
        metrics: dict[str, dict[str, float]] = {}
        names = sample_characters()
        for match in _METRIC_RE.finditer(log):
            family = match.group("family")
            index = int(match.group("index"))
            if index >= len(names):
                raise FontProbeError(
                    "bad_log", "字体探针日志索引越界：%d >= %d" % (index, len(names)),
                    detail=match.group(0))
            char = names[index]
            metrics.setdefault(family, {})[char] = {
                "width_pt": round(float(match.group("width")), 6),
                "height_pt": round(float(match.group("height")), 6),
            }
        if not metrics:
            tail = "\n".join(line for line in log.splitlines() if line.strip())[-2000:]
            raise FontProbeError(
                "bad_log", "字体探针日志中没有 SCHC-METRIC 记录", detail=tail)
        return metrics, {"fetched": fetched, "workdir": workdir}
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


# ---------------------------------------------------------------------------
# Cache IO
# ---------------------------------------------------------------------------
def cache_path() -> str:
    """Default cache path (alongside this module, inside the repo)."""
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), CACHE_FILENAME)


def build_cache(families: Iterable[str] = ("serif", "sans", "mono"),
                reference_size_pt: float = REFERENCE_SIZE_PT) -> dict[str, Any]:
    """Run the probe and return a fresh cache dict (does not write)."""
    families = tuple(families)
    tex = build_probe_tex(families, reference_size_pt)
    raw, _info = _compile_probe(tex)
    missing = [family for family in families if not raw.get(family)]
    if missing:
        raise FontProbeError("bad_log",
                             "字体探针缺少 family 数据：%r" % (missing,))
    payload: dict[str, Any] = {
        "schema": SCHEMA,
        "source": "tikz-probe",
        "engine": "tectonic",
        "reference_size_pt": float(reference_size_pt),
        "probe_tex_sha256": hashlib.sha256(tex.encode("utf-8")).hexdigest(),
        "families": {},
    }
    for family in families:
        glyphs = {}
        for char in sample_characters():
            item = raw[family].get(char)
            if item is None:
                continue
            glyphs[char] = {
                "width_em": round(float(item["width_pt"]) / float(reference_size_pt), 6),
                "height_em": round(float(item["height_pt"]) / float(reference_size_pt), 6),
            }
        payload["families"][family] = {
            "face": family,
            "glyph_count": len(glyphs),
            "glyphs": glyphs,
        }
    return payload


def probe_font_metrics(families: Iterable[str] = ("serif", "sans", "mono"),
                       reference_size_pt: float = REFERENCE_SIZE_PT,
                       cache_path: str | None = None,
                       write: bool = True) -> dict[str, Any]:
    """Run the TikZ probe; optionally persist the cache; returns the cache dict."""
    cache = build_cache(families, reference_size_pt)
    if write:
        write_cache(cache, cache_path)
    return cache


def write_cache(cache: dict[str, Any] | None = None, path: str | None = None) -> str:
    """Write *cache* (or build a fresh one) atomically; returns the path."""
    if cache is None:
        cache = build_cache()
    target = path or cache_path()
    directory = os.path.dirname(os.path.abspath(target))
    os.makedirs(directory, exist_ok=True)
    text = json.dumps(cache, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    handle = tempfile.NamedTemporaryFile("w", encoding="utf-8", newline="\n",
                                         dir=directory, delete=False,
                                         prefix=".fontprobe-", suffix=".json")
    try:
        handle.write(text)
        handle.close()
        os.replace(handle.name, target)
    finally:
        if not handle.closed:
            handle.close()
        try:
            os.unlink(handle.name)
        except OSError:
            pass
    return target


def load_cache(path: str | None = None) -> dict[str, Any] | None:
    """Load the cache; ``None`` when absent.  Malformed cache raises."""
    target = path or cache_path()
    if not os.path.isfile(target):
        return None
    with open(target, "r", encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict) or data.get("schema") != SCHEMA:
        raise FontProbeError(
            "bad_cache",
            "字体度量缓存 schema 不匹配：%r（期望 %r）"
            % (data.get("schema") if isinstance(data, dict) else type(data),
               SCHEMA))
    families = data.get("families")
    if not isinstance(families, dict) or not families:
        raise FontProbeError("bad_cache", "字体度量缓存没有 families 数据")
    return data


def cache_glyphs(path: str | None = None,
                 family: str = "serif") -> dict[str, dict[str, float]]:
    """Return ``{char: {width_em, height_em}}`` from the cache (empty if none)."""
    data = load_cache(path)
    if not data:
        return {}
    entry = (data.get("families") or {}).get(family) or {}
    glyphs = entry.get("glyphs") or {}
    return {str(char): dict(values) for char, values in glyphs.items()}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="schc v3 TikZ font-metric probe")
    parser.add_argument("--write-cache", action="store_true",
                        help="run the probe and rewrite font_metrics_cache.json")
    parser.add_argument("--check", action="store_true",
                        help="validate the existing cache without compiling")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    report: dict[str, Any] = {"ok": True}
    try:
        if args.write_cache:
            path = write_cache()
            data = load_cache(path) or {}
            report["cache"] = path
            report["families"] = {
                family: len((entry.get("glyphs") or {}))
                for family, entry in (data.get("families") or {}).items()}
            report["probe_tex_sha256"] = data.get("probe_tex_sha256")
        elif args.check:
            data = load_cache()
            if data is None:
                raise FontProbeError("cache_missing", "字体度量缓存不存在")
            report["families"] = {
                family: len((entry.get("glyphs") or {}))
                for family, entry in (data.get("families") or {}).items()}
            report["probe_tex_sha256"] = data.get("probe_tex_sha256")
        else:
            report["cache"] = cache_path()
            report["exists"] = os.path.isfile(cache_path())
    except FontProbeError as exc:
        report = {"ok": False, "error": exc.to_dict()}
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(json.dumps(report, ensure_ascii=False))
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
