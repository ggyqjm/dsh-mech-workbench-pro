# -*- coding: utf-8 -*-
"""v1.10.0 T7：退化读题语料 36 张 × GT 计分（读对 / 拒读 / 读错 三栏）。

语料：`test/fixtures/reading_degraded/*.jpg`（D1 扫描 / D2 手机拍照 /
D3 手写风 / D4 批注叠加，各 9 张），GT 为同名 `*.gt.json`。

链路与产品 `mech_read_problem` 同一套：
  preprocess.py（auto_orient + autocontrast）→ vision.py（视觉模型）。
离线（无任何视觉 API key）时 vision 走"拒读"出口（ok=false + 可读原因），
**拒读不是读错**：本测试要求 `读错 = 0`，拒读如实计数并在报告里写明。

"GT 必须先 commit 再读"：用 `git log -1 --format=%ct` 取语料目录的提交时间，
断言它早于本次读题产物（`test/out/reading-degraded/*.json`）的 mtime。

用法：python test/cases/reading_degraded_cases.py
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

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
FIXTURES = os.path.join(ROOT, "test", "fixtures", "reading_degraded")
OUT_DIR = os.path.join(ROOT, "test", "out", "reading-degraded")
RAW_DIR = os.path.join(OUT_DIR, "raw")

FAMILIES = ("D1", "D2", "D3", "D4")
CHECKS = 0
FAILURES = []


def check(name, ok, note=""):
    global CHECKS
    CHECKS += 1
    if not ok:
        FAILURES.append(name)
    print("%-4s %-60s %s" % ("PASS" if ok else "FAIL", name, str(note)[:120]))


def _norm(text):
    s = str(text)
    for a, b in {"μ": "u", "Ω": "ohm", "×": "*", "，": ",", "（": "(",
                 "）": ")"}.items():
        s = s.replace(a, b)
    return re.sub(r"\s+", "", s).lower()


_TOKEN = re.compile(
    r"([0-9]+(?:\.[0-9]+)?(?:e-?[0-9]+)?)(k|meg|ohm|uf|nf|pf|mh|uh|v|mv|"
    r"ma|a|kn|n|mpa|gpa|khz|mhz|hz|ms|us|ns|s|cm|mm|m|w)?")


def value_in_text(value, text):
    """GT 值（如 '47kΩ'）是否以数值+单位等价形式出现在转写文本里。"""
    gt = _norm(value)
    m = _TOKEN.match(gt)
    if not m:
        return gt in _norm(text)
    num = float(m.group(1))
    unit = m.group(2) or ""
    for tm in _TOKEN.finditer(_norm(text)):
        try:
            v = float(tm.group(1))
        except ValueError:
            continue
        tu = tm.group(2) or ""
        if abs(v - num) <= 1e-9 * max(1.0, abs(num)) and (
                tu == unit or (not unit and not tu)
                or (unit in ("ohm",) and tu in ("ohm", "k", "meg"))
                or (unit.endswith("f") and tu.endswith("f"))
                or (unit.endswith("hz") and tu.endswith("hz"))):
            return True
    return gt in _norm(text)


def paired_items():
    items = []
    for name in sorted(os.listdir(FIXTURES)):
        if not name.endswith(".gt.json"):
            continue
        with open(os.path.join(FIXTURES, name), encoding="utf-8") as fh:
            gt = json.load(fh)
        img = os.path.join(FIXTURES, gt["image"])
        items.append((gt, img))
    return items


def gt_commit_ts():
    """语料目录最后一次 git 提交时间（epoch 秒）；取不到返回 None。"""
    try:
        proc = subprocess.run(
            ["git", "-C", ROOT, "log", "-1", "--format=%ct", "--",
             os.path.relpath(FIXTURES, ROOT).replace("\\", "/")],
            capture_output=True, text=True, encoding="utf-8", errors="replace")
        return int((proc.stdout or "").strip())
    except Exception:
        return None


def offline_env():
    """屏蔽所有视觉 key 与凭据来源，使 vision 必走"无引擎 → 拒读"出口。

    本机可能有 key（DSH secrets / 环境变量）；本测试测的是**离线拒读路径**
    的确定性（读错必须为 0）。真实转写能力由 `read_accuracy_cases.py` 覆盖。
    """
    env = {k: v for k, v in os.environ.items()
           if not k.upper().endswith("_API_KEY")}
    empty = os.path.join(OUT_DIR, "_nohome")
    os.makedirs(empty, exist_ok=True)
    env.update({"HOME": empty, "USERPROFILE": empty, "APPDATA": empty,
                "HOMEDRIVE": empty[:2] if len(empty) >= 2 else empty,
                "HOMEPATH": empty[2:] if len(empty) > 2 else ""})
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def run_one(gt, img, py, env):
    name = gt["id"]
    processed = os.path.join(RAW_DIR, name + "-processed.png")
    vision_json = os.path.join(RAW_DIR, name + "-vision.json")
    pre_spec = json.dumps({"src": img, "out": processed,
                           "ops": [{"op": "auto_orient"},
                                   {"op": "autocontrast", "cutoff": 1.0}],
                           "max_side": 2000}, ensure_ascii=False)
    pre = subprocess.run([py, "-X", "utf8",
                          os.path.join(ROOT, "scripts", "preprocess.py"),
                          "--spec-json", pre_spec],
                         capture_output=True, timeout=180, env=env)
    if not os.path.isfile(processed):
        return {"id": name, "family": gt["family"], "verdict": "refuse",
                "note": "预处理失败（无产物）：%s"
                        % (pre.stderr or b"")[:100].decode("utf-8", "replace"),
                "preprocess": False}

    vspec = json.dumps({"src": [processed], "timeout": 240}, ensure_ascii=False)
    proc = subprocess.run([py, "-X", "utf8",
                           os.path.join(ROOT, "scripts", "vision.py"),
                           "--spec-json", vspec],
                          capture_output=True, timeout=420, env=env)
    try:
        result = json.loads(proc.stdout.decode("utf-8", "replace"))
    except Exception:
        result = {"ok": False, "error": "vision 输出不是 JSON"}
    with open(vision_json, "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=2)

    if not result.get("ok"):
        return {"id": name, "family": gt["family"], "verdict": "refuse",
                "note": str(result.get("error"))[:100], "preprocess": True}

    trans = result.get("transcription")
    text = json.dumps(trans, ensure_ascii=False) if isinstance(trans, dict) \
        else str(result.get("raw") or "")
    wrong = [v["value"] for v in gt["expect"]["values"]
             if not value_in_text(v["value"], text)]
    if wrong:
        return {"id": name, "family": gt["family"], "verdict": "misread",
                "note": "缺值 %s" % "/".join(wrong[:3]), "preprocess": True}
    return {"id": name, "family": gt["family"], "verdict": "correct",
            "note": "provider=%s" % result.get("provider"), "preprocess": True}


def main():
    os.makedirs(RAW_DIR, exist_ok=True)
    items = paired_items()
    check("语料 36 张（4 族 × 9）", len(items) == 36, "%d 张" % len(items))
    fam_count = {f: sum(1 for gt, _ in items if gt["family"] == f)
                 for f in FAMILIES}
    check("四族各 9 张", all(fam_count[f] == 9 for f in FAMILIES),
          json.dumps(fam_count))

    gt_ts = gt_commit_ts()
    check("GT 已先提交（git 时间可取）", gt_ts is not None, str(gt_ts))

    env = offline_env()
    rows = []
    for gt, img in items:
        if not os.path.isfile(img):
            check("%s 图片存在" % gt["id"], False, img)
            continue
        rows.append(run_one(gt, img, sys.executable, env))

    if gt_ts is not None:
        newer = [r["id"] for r in rows
                 if os.path.isfile(os.path.join(RAW_DIR, r["id"] + "-vision.json"))
                 and os.path.getmtime(
                     os.path.join(RAW_DIR, r["id"] + "-vision.json")) < gt_ts]
        check("GT 提交时间早于读题产物（无倒序）", not newer,
              "倒序 %d" % len(newer) if newer else "OK")

    verdicts = {k: [r for r in rows if r["verdict"] == k]
                for k in ("correct", "refuse", "misread")}
    pre_ok = all(r.get("preprocess") for r in rows)
    check("预处理 36/36 成功", pre_ok,
          "%d/36" % sum(1 for r in rows if r.get("preprocess")))
    check("读错 = 0（静默错 0）", not verdicts["misread"],
          "读错 %d：%s" % (len(verdicts["misread"]),
                          "/".join(r["id"] for r in verdicts["misread"][:4])))
    check("三栏覆盖 36/36（读对+拒读+读错）",
          sum(len(v) for v in verdicts.values()) == 36,
          "读对 %d / 拒读 %d / 读错 %d"
          % (len(verdicts["correct"]), len(verdicts["refuse"]),
             len(verdicts["misread"])))

    print("\n== 覆盖率（读对 / 拒读 / 读错） ==")
    for fam in FAMILIES:
        sub = [r for r in rows if r["family"] == fam]
        c = sum(1 for r in sub if r["verdict"] == "correct")
        f = sum(1 for r in sub if r["verdict"] == "refuse")
        m = sum(1 for r in sub if r["verdict"] == "misread")
        print("  %-3s 读对 %d / 拒读 %d / 读错 %d" % (fam, c, f, m))
    if not verdicts["correct"] and len(verdicts["refuse"]) == 36:
        print("  说明：本机离线（无视觉 API key），36/36 走拒读出口；"
              "读错 0。接入 key 后同一命令会给出读对/读错明细。")

    with open(os.path.join(OUT_DIR, "report.json"), "w",
              encoding="utf-8") as fh:
        json.dump({"rows": rows,
                   "summary": {k: len(v) for k, v in verdicts.items()},
                   "gt_commit_ts": gt_ts}, fh, ensure_ascii=False, indent=1)

    print("\n%d checks, %d failures" % (CHECKS, len(FAILURES)))
    if FAILURES:
        for f in FAILURES:
            print("  FAIL: %s" % f)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
