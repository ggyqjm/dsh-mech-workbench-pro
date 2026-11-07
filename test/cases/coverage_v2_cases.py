#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""coverage_v2_cases（CR-4）：probes_v2 接入 coverage 的 (a)-(d) 自检。

注册为 run_all 第 32 项。退出码 0=四条全过；1=有失败。

CR-4 契约（主管 2026-11-02 签发）：
  (a) probes_v2 为空时，coverage.mjs 输出与冻结基线**逐字节一致**；
  (b) 注入一条绑定「未被 legacy 覆盖」知识点的合成 probe → 该课分子 +1，
      knowledge_probe_rate 精确等于 round((N+1)/分母, 3)；
  (c) 两条绑定同一知识点 → 只 +1（点集去重）；
  (d) coverage.mjs 与 probe_audit.supported_by_course() 的每课 supported 数相等
      （单一事实源；rf 在 coverage 侧合并 rf_ic + hf_circuit）。
另按 CR-4 要求连跑两遍验确定性（同一输入两次输出逐字节一致）。

本测试只读 course_matrix / knowledge / probes_v2；不改任何数据。
"""
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.dirname(os.path.dirname(HERE))
TOOLS = os.path.join(PLUGIN, "tools")
sys.path.insert(0, TOOLS)

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

from probe_audit import supported_by_course  # noqa: E402

PY = sys.executable
NODE = shutil.which("node") or shutil.which("node.exe")
COVERAGE = os.path.join(TOOLS, "coverage.mjs")
MATRIX = os.path.join(TOOLS, "course_matrix.json")
FIXTURE = os.path.join(HERE, "fixtures", "coverage_legacy_baseline.txt")
COURSE = "semi_physics"

_results = []


def check(name, cond, note=""):
    _results.append((name, bool(cond), note))
    print("    %s  %s%s" % ("PASS" if cond else "FAIL", name,
                            ("  — " + str(note) if note and not cond else "")))


def normalize(text):
    """去掉 BOM/CRLF，并把解释器绝对路径/插件版本归一（跨机器、跨版本可比）；忽略末尾换行差异。

    版本号与 knowledge_gate 是**表头**，不是测量值：每次 bump 版本都会让这行变，
    若把它算进"逐字节一致"，冻结基线就变成"每次发版必须记得重建"，迟早漏。
    测量值（各课分子/分母/rate、op 覆盖、宽限计数）一律不归一，照旧可比。
    """
    text = text.replace("\ufeff", "").replace("\r\n", "\n")
    text = re.sub(r"Python：[^\n]*", "Python：<PY>", text)
    text = re.sub(r"（当前插件 v[^，）]*(?:，门槛 \d+)?", "（当前插件 <VER>", text)
    return text.rstrip("\n")


def js_round3(value):
    """复刻 coverage.mjs 的 Math.round(x*1000)/1000（正数）。"""
    return math.floor(value * 1000 + 0.5) / 1000


def run_coverage(v2_dir, matrix=None):
    env = dict(os.environ)
    env["MECH_COVERAGE_PROBES_V2"] = v2_dir
    env["MECH_COVERAGE_PYTHON"] = PY
    if matrix:
        env["MECH_COVERAGE_MATRIX"] = matrix
    last = None
    for _attempt in range(2):
        proc = subprocess.run([NODE, COVERAGE], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", env=env, cwd=PLUGIN,
                              timeout=1800)
        last = (proc.returncode, proc.stdout or "", proc.stderr or "")
        if last[1].strip():
            return last
    return last


def parse_rows(text, name_to_id):
    """把人类可读表的每门课一行解析成 {id: {knowledge_covered, knowledge_supported}}。

    表列用 2+ 空格分隔；每行有两个分数列（probe passed/cases、知识覆盖 covered/分母），
    取最后一个分数列作知识覆盖。判定列只认 OK / 未达标。
    """
    rows = {}
    for line in text.replace("\r\n", "\n").split("\n"):
        stripped = line.strip()
        if not stripped or not (stripped.endswith("OK") or stripped.endswith("未达标")):
            continue
        parts = [p for p in re.split(r"\s{2,}", stripped) if p]
        fractions = [p for p in parts if re.fullmatch(r"\d+/\d+", p)]
        if len(parts) < 8 or not fractions:
            continue
        name = parts[0]
        course_id = name_to_id.get(name) or name
        covered, supported = fractions[-1].split("/")
        rows[course_id] = {"knowledge_covered": int(covered),
                           "knowledge_supported": int(supported)}
    return rows


def write_json(path, obj):
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(obj, handle, ensure_ascii=False, indent=2)


if not NODE:
    print("[SKIP] PATH 上没有 node，无法跑 coverage_v2_cases")
    sys.exit(2)

doc = json.load(open(MATRIX, encoding="utf-8"))


def build_name_to_id():
    """从 assets/knowledge/*.json 建 name→id（coverage.mjs 同款口径）。

    course_matrix.courses 已清空（C 批），coverage.mjs 改从 knowledge 扫课，
    本夹具同步改数据源，判据（每课 supported 与 probe_audit 一致）不动。
    rf_ic + hf_circuit 合并为 rf（name 取 hf_circuit 的 name）。
    """
    knowledge_dir = os.path.join(PLUGIN, "assets", "knowledge")
    mapping = {}
    rf_name = None
    for fname in sorted(os.listdir(knowledge_dir)):
        if not fname.endswith(".json") or fname.startswith("_") or "_base" in fname:
            continue
        try:
            kdoc = json.load(open(os.path.join(knowledge_dir, fname), encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(kdoc, dict):
            continue
        cid = str(kdoc.get("course") or fname[:-5])
        cname = str(kdoc.get("name") or cid)
        if cid in ("rf_ic", "hf_circuit"):
            # coverage.mjs 优先取 hf_circuit 的 name 作为 rf 的显示名
            if cid == "hf_circuit" or rf_name is None:
                rf_name = cname
            continue
        mapping[cname] = cid
    if rf_name:
        mapping[rf_name] = "rf"
    return mapping


name_to_id = build_name_to_id()
work_root = tempfile.mkdtemp(prefix="cr4-coverage-")
empty_v2 = os.path.join(work_root, "v2-empty")
os.makedirs(empty_v2, exist_ok=True)

try:
    # ---------- (a) 空 v2 → 与冻结基线逐字节一致 ----------
    print("[a] probes_v2 为空时与冻结基线对拍")
    _rc, out_a, err_a = run_coverage(empty_v2)
    if not out_a.strip():
        raise RuntimeError("coverage 没有输出：%s" % (err_a or "").strip()[-400:])
    got = normalize(out_a)
    want = normalize(open(FIXTURE, encoding="utf-8").read())
    if got != want:
        got_lines = got.split("\n")
        want_lines = want.split("\n")
        for index in range(max(len(got_lines), len(want_lines))):
            g = got_lines[index] if index < len(got_lines) else "<缺行>"
            w = want_lines[index] if index < len(want_lines) else "<缺行>"
            if g != w:
                print("      首个差异行 %d：got=%r want=%r" % (index + 1, g, w))
                break
    check("(a) 空 probes_v2 与冻结基线 0 diff", got == want,
          "输出长度 %d vs 基线 %d" % (len(got), len(want)))

    # ---------- 确定性：同一输入连跑两遍 ----------
    print("[determinism] 同一输入连跑两遍")
    course_doc = next(c for c in doc.get("courses") or [] if c.get("id") == COURSE)
    reduced_matrix = os.path.join(work_root, "matrix-one.json")
    write_json(reduced_matrix, {
        "version": doc.get("version"), "knowledge_gate": doc.get("knowledge_gate"),
        "probe_due": doc.get("probe_due"), "courses": [course_doc],
    })
    _rc1, out_r1, _ = run_coverage(empty_v2, reduced_matrix)
    _rc2, out_r2, _ = run_coverage(empty_v2, reduced_matrix)
    check("determinism 连跑两遍逐字节一致", normalize(out_r1) == normalize(out_r2))

    # 基线分子（legacy 覆盖点集）与知识点全集
    knowledge_doc = json.load(open(os.path.join(PLUGIN, "assets", "knowledge",
                                                "%s.json" % COURSE), encoding="utf-8"))
    supported = {e.get("id") for e in knowledge_doc.get("entries") or []
                 if e.get("status") == "supported"}
    legacy_covered = set()
    for probe in course_doc.get("probes") or []:
        for point in probe.get("knowledge") or []:
            if point in supported:
                legacy_covered.add(point)
    uncovered = sorted(supported - legacy_covered)
    if not uncovered:
        raise RuntimeError("课程 %s 没有未被 legacy 覆盖的知识点，无法做 (b)/(c)" % COURSE)
    synthetic_point = uncovered[0]
    denominator = len(supported)

    base_rows = parse_rows(out_r1, name_to_id)
    if COURSE not in base_rows:
        raise RuntimeError("基线表里找不到课程 %s：%r" % (COURSE, list(base_rows)))
    n0 = base_rows[COURSE]["knowledge_covered"]
    base_rate = js_round3(n0 / denominator)
    check("基线 legacy 分子与点集一致", n0 == len(legacy_covered),
          "row=%s set=%s" % (n0, len(legacy_covered)))

    # ---------- (b) 一条合成 probe → +1，rate 精确 ----------
    print("[b] 注入 1 条绑定未覆盖知识点的 probe")
    one_v2 = os.path.join(work_root, "v2-one")
    os.makedirs(one_v2, exist_ok=True)
    write_json(os.path.join(one_v2, "synthetic.json"), {
        "format": "probes-v2/1", "course": COURSE,
        "probes": [{"id": "cr4.syn.one", "course": COURSE, "point": synthetic_point,
                    "kind": "textbook_example"}],
    })
    _rcb, out_b, _ = run_coverage(one_v2, reduced_matrix)
    one_row = parse_rows(out_b, name_to_id)[COURSE]
    n1 = one_row["knowledge_covered"]
    want_rate = js_round3((n0 + 1) / denominator)
    check("(b) 分子 +1", n1 == n0 + 1, "before=%s after=%s" % (n0, n1))
    check("(b) rate = round((N+1)/分母,3)", js_round3(n1 / denominator) == want_rate,
          "rate=%s want=%s den=%s" % (js_round3(n1 / denominator), want_rate, denominator))
    check("(b) 分母不变", one_row["knowledge_supported"] == base_rows[COURSE]["knowledge_supported"])
    print("      (b) 实测：%s/%s → %s/%s，rate %s → %s" % (
        n0, denominator, n1, denominator, base_rate, js_round3(n1 / denominator)))

    # ---------- (c) 两条同点 → 只 +1 ----------
    print("[c] 注入 2 条绑定同一知识点的 probe")
    two_v2 = os.path.join(work_root, "v2-two")
    os.makedirs(two_v2, exist_ok=True)
    write_json(os.path.join(two_v2, "synthetic.json"), {
        "format": "probes-v2/1", "course": COURSE,
        "probes": [
            {"id": "cr4.syn.two.a", "course": COURSE, "point": synthetic_point,
             "kind": "textbook_example"},
            {"id": "cr4.syn.two.b", "course": COURSE, "point": synthetic_point,
             "kind": "textbook_example"},
        ],
    })
    _rcc, out_c, _ = run_coverage(two_v2, reduced_matrix)
    two_row = parse_rows(out_c, name_to_id)[COURSE]
    n2 = two_row["knowledge_covered"]
    check("(c) 同点两条只 +1（去重）", n2 == n0 + 1, "before=%s after=%s" % (n0, n2))
    check("(c) rate 与单条相同", js_round3(n2 / denominator) == js_round3(n1 / denominator))
    print("      (c) 实测：%s/%s（与单条 %s/%s 相同），rate %s" % (
        n2, denominator, n1, denominator, js_round3(n2 / denominator)))

    # ---------- (d) coverage 与 probe_audit 的 supported 数相等 ----------
    print("[d] coverage.mjs 与 probe_audit.py 的 supported 数")
    empty_probes_matrix = os.path.join(work_root, "matrix-denominators.json")
    write_json(empty_probes_matrix, {
        "version": doc.get("version"), "knowledge_gate": doc.get("knowledge_gate"),
        "probe_due": doc.get("probe_due"),
        "courses": [{"id": c.get("id"), "name": c.get("name"),
                     "target": c.get("target"), "probes": []}
                    for c in doc.get("courses") or []],
    })
    _rcd, out_d, _ = run_coverage(empty_v2, empty_probes_matrix)
    den_rows = parse_rows(out_d, name_to_id)
    audit_counts = supported_by_course()
    mismatches = []
    for cid, row in den_rows.items():
        if cid == "rf":
            expected = audit_counts.get("rf_ic", 0) + audit_counts.get("hf_circuit", 0)
        else:
            expected = audit_counts.get(cid, 0)
        if row["knowledge_supported"] != expected:
            mismatches.append((cid, row["knowledge_supported"], expected))
    check("(d) 14 课 supported 数与 probe_audit 相等",
          not mismatches and len(den_rows) == 14,
          "mismatches=%s rows=%s" % (mismatches, len(den_rows)))
    if mismatches:
        for cid, got_n, want_n in mismatches:
            print("      %s: coverage=%s audit=%s" % (cid, got_n, want_n))
finally:
    shutil.rmtree(work_root, ignore_errors=True)

failed = [name for name, ok, _ in _results if not ok]
print("    %d 项检查，失败 %d 项" % (len(_results), len(failed)))
sys.exit(1 if failed else 0)
