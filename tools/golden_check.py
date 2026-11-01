# -*- coding: utf-8 -*-
"""golden 数值快照比对（P0-R2，run_all 第 30 项）：重跑语料，与基准逐字段比对。

用法：python tools/golden_check.py
exit 0 = 0 diff；exit 1 = 有差异 / 语料漂移 / 基准缺失 / op 异常。
差异按 `kernel:op → 字段路径 → 旧值/新值` 逐行列出；确认是预期变化
（真修 bug）请跑 golden_gen 更新基准，并单独一个 commit 逐字段说明（开工单 R2）。
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from golden_lib import (GOLDEN_FORMAT, GOLDEN_PATH, diff_walk,  # noqa: E402
                        file_dumps, load_corpus, record, run_entry, sha256_of)


def _fmt(value):
    text = json.dumps(value, ensure_ascii=False)
    return text if len(text) <= 80 else text[:77] + "..."


def main():
    if not os.path.exists(GOLDEN_PATH):
        sys.stderr.write("golden 基准不存在：%s\n先跑：md test\\golden 2>nul && "
                         "python tools/golden_gen.py 1> test/golden/ops_308.json\n"
                         % GOLDEN_PATH)
        return 1
    with open(GOLDEN_PATH, "r", encoding="utf-8") as handle:
        doc = json.load(handle)
    if doc.get("format") != GOLDEN_FORMAT:
        sys.stderr.write("golden 基准 format=%r 不认识（期望 %r）\n"
                         % (doc.get("format"), GOLDEN_FORMAT))
        return 1
    golden = {entry["id"]: entry for entry in doc.get("entries") or []}
    corpus = load_corpus()

    problems = []
    missing_sha = 0
    for entry in golden.values():
        sha = entry.get("sha256") or ""
        if not (len(sha) == 64 and all(c in "0123456789abcdef" for c in sha)):
            problems.append((entry["id"], "sha256", "（非法）", _fmt(sha)[:40]))
            missing_sha += 1

    corpus_ids = set()
    diff_total = 0
    for item in corpus:
        corpus_ids.add(item["id"])
        base = golden.get(item["id"])
        if base is None:
            problems.append((item["id"], "（整条）", "语料新增", "golden 缺此条 → 需重新生成基准"))
            continue
        try:
            payload = run_entry(item)
            recorded = record(payload, "")
            error_text = ""
        except Exception as exc:  # op 崩了也按差异报告，不让整个 check 裸崩
            recorded, error_text = None, "%s: %s" % (type(exc).__name__, str(exc)[:120])
        if error_text:
            problems.append((item["id"], "（op 异常）", "基准正常", error_text))
            continue
        lines = []
        if base.get("spec") != item["spec"]:
            diff_walk(base.get("spec"), item["spec"], "spec", lines)
        diff_walk(base.get("out"), recorded, "out", lines)
        for path, old, new in lines:
            problems.append((item["id"], path, _fmt(old), _fmt(new)))
        diff_total += len(lines)
    for entry_id in sorted(set(golden) - corpus_ids):
        problems.append((entry_id, "（整条）", "golden 有此条", "语料已无 → 需重新生成基准"))

    counts = doc.get("counts") or {}
    print("golden 比对：基准 %d 条（op_default %s + op_seed %s + preset %s）/ 语料 %d 条"
          % (len(golden), counts.get("op_default"), counts.get("op_seed"),
             counts.get("preset"), len(corpus)))
    if problems:
        for entry_id, path, old, new in problems:
            print("%s → %s → %s / %s" % (entry_id, path, old, new))
        print("共 %d 条差异（字段级 %d）。确认是预期变化请跑 golden_gen 并在 commit 里说明。"
              % (len(problems), diff_total))
        return 1
    print("0 diff —— 全部记录面与基准一致（sha256 齐全，非法哈希 %d 条）" % missing_sha)
    return 0


if __name__ == "__main__":
    sys.exit(main())
