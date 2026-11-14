#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""netlist_erc 用例：--selftest 全链路 + G14 共射微变 + L1 双 NAND 真实网表。

风格同 test/cases/schematic_symbols_cases.py：print PASS/FAIL + sys.exit(main())。
spec 取自 test/cases/schematic_specs.py 的 GOLDEN（同一张图只存一份，避免漂移）。
断言：--selftest 退出码 0；G14 / L1 均无严重违规（R1-R4）且 ok/退出码契约一致。
"""

import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
SCRIPTS = os.path.join(ROOT, "scripts")
for path in (SCRIPTS, HERE):
    if path not in sys.path:
        sys.path.insert(0, path)

from schematic_specs import GOLDEN  # noqa: E402

ERC = os.path.join(SCRIPTS, "netlist_erc.py")
SEVERE_RULES = ("R1", "R2", "R3", "R4")  # 严重级（R5/R6 为提示级）


def _run_cli(args):
    """跑 scripts/netlist_erc.py 子进程，返回 (exit, stdout, stderr)。"""
    proc = subprocess.run([sys.executable, ERC] + args, cwd=ROOT,
                          capture_output=True, text=True,
                          encoding="utf-8", errors="replace")
    return proc.returncode, proc.stdout, proc.stderr


def _check(name, ok, note=""):
    print(("PASS " if ok else "FAIL ") + name + ((" | " + note) if note else ""))
    return ok


def _erc_real(case_id):
    """真实网表金标准：--spec 跑 GOLDEN[case_id]，断言无严重违规 + 契约一致。"""
    spec = GOLDEN[case_id]
    fd, path = tempfile.mkstemp(suffix=".json", prefix="erc_%s_" % case_id)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(spec, fh, ensure_ascii=False)
        code, out, err = _run_cli(["--spec", path])
    finally:
        try:
            os.remove(path)
        except OSError:
            pass
    try:
        report = json.loads(out)
    except ValueError:
        return _check("ERC %s（真实网表）" % case_id, False,
                      "stdout 不是单行 JSON：%r %r" % (out[:200], err[:200]))
    severe = [v for v in report.get("violations", []) if v["rule"] in SEVERE_RULES]
    ok = report.get("ok")
    contract = (code == (0 if ok else 1)) and \
        (ok == (not report.get("violations"))) and "error" not in report
    note = "违规=%d 严重=%d checked=%s exit=%d%s" % (
        len(report.get("violations", [])), len(severe), report.get("checked"),
        code, ("" if not severe else " 详情=%r" % severe))
    return _check("ERC %s（真实网表，无严重违规）" % case_id,
                  not severe and contract, note)


def main():
    ok_all = True
    # 1) 内嵌自测（CLI 全链路：7 例 ≥ 任务书 6 例，R1-R6 + ERC-03 全覆盖）
    code, out, _ = _run_cli(["--selftest"])
    passed = code == 0 and "FAIL" not in out and out.count("PASS") >= 6
    ok_all &= _check("netlist_erc --selftest（7 例内嵌自测全过）", passed,
                     "exit=%d" % code if passed else "exit=%d\n%s" % (code, out))
    # 2) 真实网表：G14 共射微变等效 / L1 双 NAND
    ok_all &= _erc_real("G14")
    ok_all &= _erc_real("L1")
    if not ok_all:
        print("FAIL netlist_erc 用例未全过")
        return 1
    print("PASS netlist_erc 用例全过（selftest + G14 + L1）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
