#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""v1.7.2 T1：读题实测——5 张题图 × GT 关键量自动计分（不许人眼判）。

链路（与产品 mech_read_problem 同一链路）：
  1. preprocess.py（auto_orient + autocontrast，max_side 2000）
  2. vision.py --spec-json（真实视觉模型，provider 链 siliconflow-qwen → zhipu-glm）
  3. 从转写文本抽 (数值,单位) token，与 GT 规范化比对

判定口径：
  ✓  correct  ：转写文本里存在与 GT 等值的 (数值,单位)（kΩ/k/μ/u、4.7k↔4700、
                全半角、π/pi、上标 ×10ⁿ 等价归一）
  ✗  misread  ：GT 本体缺失，但存在"同单位且数字混淆变换"的 token
                （×10 / ÷10 / 单位错档 k↔M / 个位差 / 移位）——读错了
  ✗  missing  ：GT 与混淆变体都缺失
  静默错 = misread/missing 且模型未把该 key/值列入 low_confidence/unreadable
  判据：准确率 ≥ 0.95 且 静默错 = 0。

用法：python test/cases/read_accuracy_cases.py [--skip-run]（--skip-run 复读上次原始转写）
"""
import io
import json
import os
import re
import subprocess
import sys

if sys.stdout is not None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, os.pardir, os.pardir))
IMG_DIR = os.path.join(HERE, "readback_img")
OUT_DIR = os.path.join(ROOT, "test", "out", "read-accuracy")
RAW_DIR = os.path.join(OUT_DIR, "raw")

CASES = ["T1-a", "T1-b", "T1-c", "T1-d", "T1-e"]
UNITS = ["kΩ", "MΩ", "Ω", "μF", "μ", "mF", "nF", "pF", "F", "mH", "H", "m",
         "cm", "km", "kN", "N", "kN/m", "MPa", "GPa", "kPa", "Pa", "Hz", "kHz",
         "MHz", "ms", "μs", "ns", "s", "V", "mA", "A", "kA", "Hz", "W"]

_UNIT_TAIL = "|".join(sorted(UNITS, key=len, reverse=True))
_TOKEN_RE = re.compile(
    r"([0-9]+(?:\.[0-9]+)?(?:\s*[×x*]\s*10\s*(?:\^|\^\{)?\s*-?[0-9]+)?)\s*"
    r"(" + _UNIT_TAIL + r")")

# 混淆变换（"读错了"的形状）：数值缩放 / 单位错档 / 个位差
_CONFUSE_SCALES = [10.0, 0.1, 100.0, 0.01, 1000.0, 0.001]


def _num(norm_value):
    m = re.match(r"^([0-9]+(?:\.[0-9]+)?)", norm_value)
    return float(m.group(1)) if m else None


def norm(value):
    """值字符串规范化：单位/全半角/μ-u/π/上标统一。返回小写字符串。"""
    s = str(value)
    table = {"，": ",", "（": "(", "）": ")", "：": ":", "π": "pi",
             "×": "*", "μ": "u", "Ω": "ohm", "⁻": "^-", "⁵": "5",
             "⁴": "4", "³": "3", "²": "2", "⁶": "6", "≈": "=",
             "～": "~", "–": "-", "—": "-"}
    for a, b in table.items():
        s = s.replace(a, b)
    s = re.sub(r"10\s*\^-\s*([0-9])", r"e-\1", s)
    s = re.sub(r"\*\s*10\s*\^-\s*([0-9])", r"e-\1", s)
    s = s.lower().replace(" ", "")
    s = s.replace("kohm", "k").replace("mohm", "meg")
    return s


def tokens_of(text):
    """抽取 (原始 token, 数值, 规范化单位) 列表。"""
    out = []
    normed = norm(text)
    for m in re.finditer(
            r"([0-9]+(?:\.[0-9]+)?(?:e-?[0-9]+)?)\s*"
            r"(k|meg|ohm|uf|us|ms|hz|khz|mhz|v|ma|a|kn|mpa|gpa|hz|s|m|cm|n|w)?",
            normed):
        raw, num_s, unit = m.group(1), m.group(1), m.group(2) or ""
        try:
            val = float(num_s)
        except ValueError:
            continue
        out.append((m.group(0), val, unit))
    return out


def equivalent(gt_value, text):
    """GT 值是否以等值形式出现在文本里（数值+单位等价归一）。"""
    gt_n = norm(gt_value)
    gt_tok = _TOKEN_RE.match(gt_n.replace("ohm", "ohm"))
    toks = tokens_of(text)
    gt_unit = gt_tok.group(2).lower().replace(" ", "") if gt_tok else ""
    gt_num = _num(gt_n)
    # 数值+单位等价比对
    for _raw, val, unit in toks:
        if gt_num is not None and abs(val - gt_num) < 1e-9 * max(1.0, abs(gt_num)) \
                and _unit_eq(unit, gt_unit):
            return True
    # 字符串等价兜底（符号值：0.25pi / e-5 等）
    return gt_n in norm(text)


def _unit_eq(a, b):
    a = (a or "").lower()
    b = (b or "").lower()
    if a == b:
        return True
    alias = {"ohm": ["ohm", "k", "meg", "r"],
             "f": ["uf", "f"], "s": ["us", "ms", "s"],
             "hz": ["hz", "khz"], "": ["", "hz"]}
    for k, al in alias.items():
        if (a in al or a == k) and (b in al or b == k):
            return True
    return False


def confusables_of(gt_value, text):
    """GT 缺席时，找"数字混淆"的 token（×10ⁿ 档位错、个位差、单位错档）。"""
    gt_n = norm(gt_value)
    gt_tok = _TOKEN_RE.match(gt_n)
    toks = tokens_of(text)
    gt_num = _num(gt_n)
    gt_unit = gt_tok.group(2).lower() if gt_tok else ""
    out = []
    for raw, val, unit in toks:
        if gt_num is None or val == gt_num:
            continue
        ratio = val / gt_num if gt_num else 0
        scaled = any(abs(ratio - k) < 1e-9 for k in _CONFUSE_SCALES)
        digitish = unit == gt_unit and (
            abs(val - gt_num) < max(1.0, 0.11 * abs(gt_num)))
        if scaled or digitish:
            out.append(raw)
    return out


def flagged_by_model(transcription, key, wrong_token):
    """模型是否把该 key/值列入存疑（low_confidence/unreadable）。"""
    if not isinstance(transcription, dict):
        return False
    hay = json.dumps(transcription.get("low_confidence") or [],
                     ensure_ascii=False) + \
        json.dumps(transcription.get("unreadable") or [], ensure_ascii=False)
    hay_n = norm(hay)
    if norm(key) in hay_n or (wrong_token and norm(wrong_token) in hay_n):
        return True
    return False


def run_case(case, gt, vt_python):
    """单图：preprocess → vision → 抽值比对。返回行列表 + 元数据。"""
    img = os.path.join(IMG_DIR, gt["image"])
    main_png = os.path.join(RAW_DIR, case + "-processed.png")
    pre_spec = json.dumps({"src": img, "out": main_png,
                           "ops": [{"op": "auto_orient"},
                                   {"op": "autocontrast", "cutoff": 1.0}],
                           "max_side": 2000}, ensure_ascii=False)
    subprocess.run([vt_python, "-X", "utf8",
                    os.path.join(ROOT, "scripts", "preprocess.py"),
                    "--spec-json", pre_spec],
                   capture_output=True, timeout=180)
    vision_spec = json.dumps({"src": [main_png], "timeout": 240},
                             ensure_ascii=False)
    proc = subprocess.run(
        [vt_python, "-X", "utf8", os.path.join(ROOT, "scripts", "vision.py"),
         "--spec-json", vision_spec],
        capture_output=True, timeout=400)
    out = proc.stdout.decode("utf-8", errors="replace")
    try:
        result = json.loads(out)
    except Exception:
        result = {"ok": False, "raw": out[:2000]}
    with io.open(os.path.join(RAW_DIR, case + "-vision.json"), "w",
                 encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=2)
    trans = result.get("transcription")
    text = json.dumps(trans, ensure_ascii=False) if isinstance(trans, dict) \
        else str(result.get("raw") or "")
    rows = []
    for key, value in gt["key_values"].items():
        ok = equivalent(value, text)
        wrongs = [] if ok else confusables_of(value, text)
        flagged = flagged_by_model(trans if isinstance(trans, dict) else {},
                                   key, wrongs[0] if wrongs else None)
        verdict = "correct" if ok else (
            ("misread" if wrongs else "missing"))
        rows.append({"case": case, "key": key, "gt": value,
                     "verdict": verdict,
                     "wrong_tokens": wrongs[:3],
                     "flagged": flagged,
                     "silent": (verdict != "correct") and not flagged,
                     "provider": result.get("provider"),
                     "parsed": result.get("parsed", False)})
    return rows, result


def main():
    skip_run = "--skip-run" in sys.argv
    os.makedirs(RAW_DIR, exist_ok=True)
    vt_python = sys.executable
    all_rows = []
    meta = []
    for case in CASES:
        with io.open(os.path.join(IMG_DIR, case + ".json"),
                     encoding="utf-8") as fh:
            gt = json.load(fh)
        if skip_run:
            with io.open(os.path.join(RAW_DIR, case + "-vision.json"),
                         encoding="utf-8") as fh:
                result = json.load(fh)
            trans = result.get("transcription")
            text = json.dumps(trans, ensure_ascii=False) \
                if isinstance(trans, dict) else str(result.get("raw") or "")
            rows = []
            for key, value in gt["key_values"].items():
                ok = equivalent(value, text)
                wrongs = [] if ok else confusables_of(value, text)
                flagged = flagged_by_model(
                    trans if isinstance(trans, dict) else {},
                    key, wrongs[0] if wrongs else None)
                verdict = "correct" if ok else (
                    "misread" if wrongs else "missing")
                rows.append({"case": case, "key": key, "gt": value,
                             "verdict": verdict, "wrong_tokens": wrongs[:3],
                             "flagged": flagged,
                             "silent": (verdict != "correct") and not flagged,
                             "provider": result.get("provider"),
                             "parsed": result.get("parsed", False)})
        else:
            rows, result = run_case(case, gt, vt_python)
        all_rows.extend(rows)
        meta.append({"case": case, "provider": result.get("provider"),
                     "parsed": result.get("parsed", False),
                     "degraded": result.get("degraded", False)})
        for r in rows:
            print("%-5s %-10s GT=%-12s %s%s%s"
                  % (r["case"], r["key"], r["gt"], r["verdict"],
                     " wrong=%s" % r["wrong_tokens"] if r["wrong_tokens"] else "",
                     " [存疑已标]" if r["flagged"] else
                     (" [静默错!]" if r["silent"] else "")))
    total = len(all_rows)
    correct = sum(1 for r in all_rows if r["verdict"] == "correct")
    silent = [r for r in all_rows if r["silent"]]
    report = {
        "total": total, "correct": correct,
        "accuracy": round(correct / total, 4) if total else 0.0,
        "silent_errors": silent,
        "gate": {"accuracy_ge_0.95": (correct / total) >= 0.95 if total else False,
                 "silent_zero": len(silent) == 0},
        "cases": meta,
        "rows": all_rows,
    }
    os.makedirs(OUT_DIR, exist_ok=True)
    with io.open(os.path.join(OUT_DIR, "read_accuracy_report.json"), "w",
                 encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)
    print("== 总计 %d 值：正确 %d，准确率 %.2f%%，静默错 %d ==" %
          (total, correct, 100.0 * report["accuracy"], len(silent)))
    for r in silent:
        print("  静默错: %s.%s GT=%s 读到=%s"
              % (r["case"], r["key"], r["gt"], r["wrong_tokens"]))
    print("== 门：准确率≥95%%: %s；静默错=0: %s ==" %
          (report["gate"]["accuracy_ge_0.95"], report["gate"]["silent_zero"]))
    return 0 if all(report["gate"].values()) else 1


if __name__ == "__main__":
    sys.exit(main())
