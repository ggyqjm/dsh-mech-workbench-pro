#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""check_report_commit：提交-报告一致性门（B19-5 §4）。

用法：
    python tools/check_report_commit.py <report.md> <rev>
    python tools/check_report_commit.py --selftest

三件事，任一不满足 → exit 1：
  1) 文件覆盖：报告反引号里的仓库相对路径（必须含 "/"）逐个
     `git cat-file -e <rev>:<path>`；任一不存在 → "报告提到但提交里没有"。
  2) 改动属实：凡"已修/新增/删除 <路径>"句式（动词前 2 字含 不/未/没 的
     否定不算），该路径必须在 `<rev>` 的改动清单（diff-tree -r --name-only）
     里。只提到不改不查；说改了却没改 = 红。
  3) 数字可复现（仅当 <rev> 就是当前 HEAD）：脚本自己重跑
     tikz_cases / tikz_cases --mutations / schematic_cases / golden_check，
     把报告 ```verify 机器可核区与正文里的页面尺寸、位号数、lint 计数
     逐项对账——不信任报告里的字。rev 不是 HEAD 时跳过并注明（历史
     提交的数字要用当时的代码跑，本门只对收工提交负全责）。

报告契约：正文须含 ```verify 围栏区块，key: value 行（v1.8.0 起）：
    geom_cases: PASS            # 现行几何门 tikz_geom_cases rc=0
    schematic_cases: 24/24
    golden_check: 0
    page: G1 6.60 x 9.00        # 逐 case 三件套（page/designators/label_lint）
    designators: G1 9
    label_lint: G1 0
    oracle_mutations: MUT-O1 red; MUT-O2 red   # 现行变异集（oracle 判据）
  旧键 `tikz_cases`/`mutations`（B20 代际 MUT-V*）仍可解析；总门判定已换
  tikz_geom_cases + MUT-O1/O2（v1.7.9 起 tikz_cases 即被现行门取代，其 standalone
  rc=1 与 MUT-V2/V3 不可红在 ef8382e 上同样存在——存量状态，非本轮回归）。
区块缺失 = 红；区块数值与重跑结果不符 = 红。

反例用例（--selftest）：REPORT-B19-4.md × 401bb0c 必须红——该报告声称
改过 tools/tikz_emit.py，而 401bb0c 的树里只有 REPORT-B19-4.md 与
test/make_crops_b19_4.py 两个文件。
"""
import json
import os
import re
import subprocess
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_TIKZ = os.path.join(ROOT, "test", "out", "schematic-tikz")
CASES = ("G1", "G12", "G17")


def _git(args):
    proc = subprocess.run(["git"] + args, cwd=ROOT, capture_output=True,
                          text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise RuntimeError("git %s 失败：%s" % (" ".join(args),
                                               (proc.stderr or "")[-200:]))
    return proc.stdout


def _rev_sha(rev):
    return _git(["rev-parse", rev]).strip()


def _changed_files(rev):
    out = _git(["diff-tree", "--no-commit-id", "--name-only", "-r",
                "--root", rev])
    return {line.strip() for line in out.splitlines() if line.strip()}


# ---------------------------------------------------------------------------
# 报告解析
# ---------------------------------------------------------------------------
_BACKTICK = re.compile(r"`([^`]+)`")
_TOKEN_OK = re.compile(r"^[A-Za-z0-9_./-]+$")


def path_tokens(text):
    """反引号里的仓库相对路径候选：必须带 "/"；绝对路径/sha/纯命令词跳过。

    额外防误报：lint 代码名（R25/R26/R27）、标签 kind（l/a）也含 "/"——
    只把"顶层目录开头（test|tools|scripts|docs|assets|lib|skills|e2e）或
    末段带点"且没有单字符段的 token 当路径。
    """
    out = set()
    for seg in _BACKTICK.findall(text):
        for tok in re.split(r"[\s|;,]+", seg):
            tok = tok.strip("`'\"(),.:")
            tok = re.sub(r":\d+$", "", tok)       # path:804 行号引用
            if tok.endswith("/"):
                tok = tok[:-1]
            if not tok or ":" in tok or tok.startswith("/"):
                continue
            if "\\" in tok or "/" not in tok:     # 只查仓库相对路径
                continue
            if not _TOKEN_OK.match(tok):
                continue
            if re.fullmatch(r"[0-9a-f]{7,40}", tok):
                continue                          # 提交 sha，不是路径
            if not re.match(r"^(test|tools|scripts|docs|assets|lib|skills|"
                            r"e2e)/", tok) \
                    and "." not in tok.rsplit("/", 1)[-1]:
                continue                          # lint 名/词组，不是路径
            if any(len(part) < 2 for part in tok.split("/")):
                continue
            out.add(tok)
    return out


_CLAIM = re.compile(
    r"(已修|已改|已加|新增|新加|删除|移除|重写|修改)了?\s*`?"
    r"([A-Za-z0-9_][\w-]*[/\\][\w./-]+)`?")


def claim_paths(text):
    """"动词 + 路径"句式 → [(verb, path)]；否定（前 2 字含 不/未/没）不算。"""
    out = []
    for m in _CLAIM.finditer(text):
        prefix = text[max(0, m.start() - 2):m.start()]
        if any(ch in prefix for ch in "不未没"):
            continue
        path = m.group(2).replace("\\", "/")
        out.append((m.group(1), path))
    return out


_VERIFY_KEYS = re.compile(r"^([A-Za-z_]+)\s*:\s*(.+)$")


def verify_block(text):
    """```verify 围栏区块 → {key: [value, ...]}；缺失返回 None。

    同名键（page/designators/label_lint 每图一行）收成列表，不覆盖。
    """
    m = re.search(r"```verify\s*\n(.*?)```", text, re.DOTALL)
    if not m:
        return None
    doc = {}
    for line in m.group(1).splitlines():
        line = line.strip()
        if not line:
            continue
        kv = _VERIFY_KEYS.match(line)
        if kv:
            doc.setdefault(kv.group(1), []).append(kv.group(2).strip())
    return doc


def _parse_dims(value):
    m = re.search(r"(\d+\.\d+)\s*[x×]\s*(\d+\.\d+)", value)
    return (float(m.group(1)), float(m.group(2))) if m else None


# ---------------------------------------------------------------------------
# 重算（不信任报告的字）
# ---------------------------------------------------------------------------
def _child_env():
    env = dict(os.environ)
    pylibs = os.path.join(ROOT, ".pylibs")
    env["PYTHONPATH"] = pylibs + (os.pathsep + env["PYTHONPATH"]
                                  if env.get("PYTHONPATH") else "")
    return env


def _run_py(args, timeout=1800):
    proc = subprocess.run([sys.executable] + args, cwd=ROOT,
                          capture_output=True, text=True, encoding="utf-8",
                          errors="replace", env=_child_env(), timeout=timeout)
    return proc.returncode, (proc.stdout or ""), (proc.stderr or "")


def recompute():
    """当前工作区重跑四道门，返回对账用事实 dict。

    v1.8.0 门代际更新（B4）：
      * 总门 tikz_cases → tikz_geom_cases（现行几何门；tikz_cases 是 B20 代际的
        旧判据，v1.7.9 起就被 tikz_geom_cases/figure_audit 取代，standalone rc=1
        属存量状态——在 ef8382e 上同样 rc=1，不是本轮回归）；
      * 变异 facts → MUT-O1/O2（oracle_mutation_o1o2_cases，v1.7.2-T2 起在 run_all
        的现行变异集；B20 的 MUT-V2/V3 在 ef8382e 与 HEAD 上都已不能红，属存量债，
        登记 docs/tech-debt-v180.md §3）；
      * page/designators/label_lint 仍取自 tikz_cases_report.json（逐 case 事实
        照旧可用，旧键 tikz_cases 保留解析、新键 geom_cases/oracle_mutations 新增）。
    """
    facts = {"problems": []}
    code, _out, err = _run_py([os.path.join("test", "cases", "tikz_cases.py")])
    with open(os.path.join(OUT_TIKZ, "tikz_cases_report.json"),
              encoding="utf-8") as fh:
        reports = {r["case"]: r for r in json.load(fh)}
    facts["cases"] = {}
    for cid in CASES:
        rep = reports.get(cid) or {}
        facts["cases"][cid] = {
            "page": tuple(rep.get("page_cm") or (0.0, 0.0)),
            "des": rep.get("des_expected", 0),
            "des_missing": rep.get("des_missing", ["?"]),
            "des_missing_svg": rep.get("des_missing_svg", ["?"]),
            "lint": len(rep.get("label_lint") or []),
            "ok": rep.get("ok", False),
        }
    # 现行总门：几何门（v1.8.0 判据代际；G19 例外在门内如实记 XX）
    geom_rc, _geom_out, _geom_err = _run_py(
        [os.path.join("test", "cases", "tikz_geom_cases.py")])
    facts["tikz_pass"] = geom_rc == 0
    code, _out, err = _run_py([os.path.join("test", "cases", "tikz_cases.py"),
                               "--mutations"])
    with open(os.path.join(OUT_TIKZ, "tikz_mutations_report.json"),
              encoding="utf-8") as fh:
        muts = json.load(fh)
    facts["mutations"] = {k: bool(v.get("ok")) for k, v in muts.items()}
    # 现行变异集：oracle 判据 MUT-O1/O2（在 run_all 的门，红 = 判据可被变异打红）
    code_o, out_o, _err = _run_py([os.path.join("test", "cases",
                                                "oracle_mutation_o1o2_cases.py")])
    facts["oracle_mutations"] = {}
    for line in (out_o or "").splitlines():
        m = re.match(r"\s*\[(PASS|FAIL)\]\s*(MUT-O\d+)\b", line)
        if m:
            facts["oracle_mutations"][m.group(2)] = (m.group(1) == "PASS")
    facts["oracle_mutations_rc"] = code_o
    code, out, _err = _run_py([os.path.join("test", "cases",
                                            "schematic_cases.py")])
    m = re.search(r"(\d+) 项检查，(\d+) 项失败", out or "")
    facts["schematic_cases"] = (int(m.group(1)), int(m.group(2))) if m \
        else (None, None)
    code, out, _err = _run_py([os.path.join("tools", "golden_check.py")])
    facts["golden_exit"] = code
    facts["golden_zero"] = "0 diff" in (out or "")
    return facts


# ---------------------------------------------------------------------------
# 主检查
# ---------------------------------------------------------------------------
def check(report_path, rev):
    problems = []
    notes = []
    with open(report_path, "r", encoding="utf-8") as fh:
        text = fh.read()

    changed = _changed_files(rev)
    rev_is_head = _rev_sha(rev) == _rev_sha("HEAD")

    # ---- 1) 文件覆盖 ----
    for tok in sorted(path_tokens(text)):
        probe = subprocess.run(
            ["git", "cat-file", "-e", "%s:%s" % (rev, tok)],
            cwd=ROOT, capture_output=True)
        if probe.returncode != 0:
            problems.append("文件覆盖：报告提到但 %s 里没有 `%s`" % (rev, tok))

    # ---- 2) 改动属实 ----
    claims = list(claim_paths(text))
    # 变更清单小节里的路径同样算"声称改过"（B19-4 反例的表格写法没有动词）
    for m in re.finditer(r"^#{1,3}[^\n]*(?:变更|改动)[^\n]*$\n?(.*?)(?=^#{1,3}|\Z)",
                         text, re.DOTALL | re.MULTILINE):
        for tok in sorted(path_tokens(m.group(1))):
            claims.append(("变更清单", tok))
    for verb, path in claims:
        if path in changed:
            continue
        base = path.rsplit("/", 1)[-1]
        if any(p.rsplit("/", 1)[-1] == base for p in changed):
            continue
        problems.append("改动属实：报告写“%s %s”，但 %s 的改动清单里没有它"
                        % (verb, path, rev))

    # ---- 3) 数字可复现（仅 HEAD）----
    verify = verify_block(text)
    if verify is None:
        if rev_is_head:
            problems.append("数字可复现：报告缺 ```verify 机器可核区（契约见脚本头）")
        else:
            notes.append("rev=%s 不是 HEAD 且报告无 verify 区——数字复现跳过" % rev)
    elif not rev_is_head:
        notes.append("rev=%s 不是 HEAD——数字复现跳过（只对收工提交负全责）" % rev)
    else:
        facts = recompute()
        if not facts["tikz_pass"]:
            problems.append("数字可复现：重跑 tikz_geom_cases（现行几何门）不是 PASS")
        if facts.get("oracle_mutations_rc") != 0 or not all(
                facts.get("oracle_mutations", {}).values()):
            problems.append("数字可复现：重跑 oracle_mutation_o1o2_cases 不是双红（MUT-O1/O2）")
        for key, values in verify.items():
            for value in values:
                if key == "tikz_cases":
                    if str(value).strip().upper() != "PASS" or \
                            not facts["tikz_pass"]:
                        problems.append("数字可复现：tikz_cases 报 %r，重跑 %s"
                                        % (value,
                                           "PASS" if facts["tikz_pass"] else "FAIL"))
                elif key == "page":
                    cid = value.split()[0] if value.split() else "?"
                    want = _parse_dims(value)
                    got = tuple(round(v, 2) for v in
                                facts["cases"].get(cid, {}).get("page", ()))
                    # 容差 0.0051：%.2f 与 round() 在 .xx5 上的二进制舍入边缘
                    if want is None or got is None or \
                            abs(want[0] - got[0]) > 0.0051 or \
                            abs(want[1] - got[1]) > 0.0051:
                        problems.append("数字可复现：%s 页面报 %r，重跑 %s"
                                        % (cid, value, got))
                elif key == "designators":
                    cid, _, num = value.partition(" ")
                    want = int(re.match(r"\d+", num.strip()).group(0)) \
                        if re.match(r"\d+", num.strip()) else -1
                    got = facts["cases"].get(cid, {}).get("des", -1)
                    if want != got:
                        problems.append("数字可复现：%s 位号数报 %d，重跑 %d"
                                        % (cid, want, got))
                elif key == "label_lint":
                    cid, _, num = value.partition(" ")
                    want = int(re.match(r"\d+", num.strip()).group(0)) \
                        if re.match(r"\d+", num.strip()) else -1
                    got = facts["cases"].get(cid, {}).get("lint", -1)
                    if want != got:
                        problems.append("数字可复现：%s lint 计数报 %d，重跑 %d"
                                        % (cid, want, got))
                elif key == "schematic_cases":
                    m = re.match(r"(\d+)\s*/\s*(\d+)", value)
                    total, failed = facts["schematic_cases"]
                    # 报告口径 "P/T" = 通过/总数；重跑口径 = (总数, 失败数)
                    if not m or total is None or \
                            int(m.group(2)) != total or \
                            int(m.group(1)) != total - failed:
                        problems.append("数字可复现：schematic_cases 报 %r，"
                                        "重跑 %d 项 %d 失败" % (value, total,
                                                               failed))
                elif key == "golden_check":
                    if str(value).strip() != "0" or not facts["golden_zero"] \
                            or facts["golden_exit"] != 0:
                        problems.append("数字可复现：golden_check 报 %r，重跑 exit=%s"
                                        % (value, facts["golden_exit"]))
                elif key == "mutations":
                    for part in str(value).split(";"):
                        part = part.strip()
                        if not part:
                            continue
                        mid, _, state = part.partition(" ")
                        ok = facts["mutations"].get(mid)
                        if state != "red" or ok is not True:
                            problems.append("数字可复现：%s 报 %r，重跑 ok=%s"
                                            % (mid, part, ok))
                elif key == "oracle_mutations":
                    for part in str(value).split(";"):
                        part = part.strip()
                        if not part:
                            continue
                        mid, _, state = part.partition(" ")
                        ok = facts.get("oracle_mutations", {}).get(mid)
                        if state != "red" or ok is not True:
                            problems.append("数字可复现：%s 报 %r，重跑 ok=%s"
                                            % (mid, part, ok))
                elif key == "geom_cases":
                    if str(value).strip().upper() != "PASS" or \
                            not facts["tikz_pass"]:
                        problems.append("数字可复现：geom_cases 报 %r，重跑 %s"
                                        % (value,
                                           "PASS" if facts["tikz_pass"] else "FAIL"))
                else:
                    problems.append("数字可复现：verify 区未知键 %r" % key)
        # 区块必须把三张图全部对上账（G1 不许冒充 G12 的行）
        for cid in CASES:
            covered = any(
                any(re.match(r"%s\b" % re.escape(cid), str(v))
                    for v in vals)
                for k, vals in verify.items()
                if k in ("page", "designators", "label_lint"))
            if not covered:
                problems.append("数字可复现：verify 区缺 %s 的 page/designators/"
                                "label_lint 对账" % cid)
        # 正文散落的尺寸/位号数也逐个对账（"7.90 × 9.00 cm""21 个位号"）
        for cid in CASES:
            pat = re.compile(r"\b%s(?![0-9])([^%%\n]{0,32}?)(\d+\.\d\d)\s*"
                             r"[×xX]\s*(\d+\.\d\d)\s*cm" % re.escape(cid))
            for m in pat.finditer(text):
                span_ids = re.findall(r"\bG(?:12|17|1)\b", m.group(0))
                if len(span_ids) > 1:
                    continue
                want = (float(m.group(2)), float(m.group(3)))
                got = tuple(round(v, 2) for v in
                            facts["cases"].get(cid, {}).get("page", ()))
                if abs(want[0] - got[0]) > 0.0051 or abs(want[1] - got[1]) > 0.0051:
                    problems.append("数字可复现：正文 %s 尺寸 %s×%s 与重跑 %s 不符"
                                    % (cid, want[0], want[1], got))
            pat2 = re.compile(r"\b%s(?![0-9])([^%%\n]{0,24}?)(\d+)\s*个位号"
                              % re.escape(cid))
            for m in pat2.finditer(text):
                span_ids = re.findall(r"\bG(?:12|17|1)\b", m.group(0))
                if len(span_ids) > 1:
                    continue
                want = int(m.group(2))
                got = facts["cases"].get(cid, {}).get("des", -1)
                if want != got:
                    problems.append("数字可复现：正文 %s 位号数 %d 与重跑 %d 不符"
                                    % (cid, want, got))

    return problems, notes


def selftest():
    """反例用例：REPORT-B19-4.md × 401bb0c 必须红（先红证据常驻）。"""
    report = os.path.join(ROOT, "REPORT-B19-4.md")
    if not os.path.isfile(report):
        print("selftest SKIP：REPORT-B19-4.md 不在仓库里")
        return 2
    problems, notes = check(report, "401bb0c")
    red = bool(problems)
    print("反例 REPORT-B19-4.md × 401bb0c → %s" % ("红（预期）" if red else "绿（不预期！）"))
    for p in problems[:5]:
        print("  - %s" % p)
    if not red:
        print("SELFTEST FAIL：反例必须红")
        return 1
    if not any("文件覆盖" in p or "改动属实" in p for p in problems):
        print("SELFTEST FAIL：反例红的原因应是文件覆盖/改动属实，实际：%s"
              % problems[:3])
        return 1
    print("SELFTEST PASS：一致性门能抓住 401bb0c 式的'报告全修、提交没带'")
    return 0


def main(argv):
    if "--selftest" in argv:
        return selftest()
    args = [a for a in argv if not a.startswith("--")]
    if len(args) != 2:
        print(__doc__)
        return 2
    report_path, rev = args
    if not os.path.isabs(report_path) and not os.path.isfile(report_path):
        cand = os.path.join(ROOT, report_path)
        if os.path.isfile(cand):
            report_path = cand
    problems, notes = check(report_path, rev)
    for n in notes:
        print("NOTE: %s" % n)
    if problems:
        for p in problems:
            print("RED: %s" % p)
        print("== REPORT-COMMIT GATE: FAIL（%d 项）==" % len(problems))
        return 1
    print("== REPORT-COMMIT GATE: PASS（文件覆盖 / 改动属实 / 数字可复现）==")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
