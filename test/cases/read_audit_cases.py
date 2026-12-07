#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""read_audit_cases（v0.4 读图链路）：index.js 归一 + audit.py 规则 + OCR 降级。

注册为 test/run_all.py 第 84 项。退出码 0=全过；1=有失败；2=环境不具备（缺脚本 / 缺 node）。

覆盖（契约 G）：
  * audit.py 规则各 1 例：duplicate_value / overconfident / no_evidence / no_unit /
    angle_ambiguity / OCR 双向差集（ocr_not_transcribed + not_in_image）/
    symbol_only / missing_arrow
  * duplicate_value 场景必须点名重复数值
  * 无 tesseract → ocr_whitelist.py 返回 skipped 且不报错
  * normalizeSecondReader 兼容映射（true / false / 字符串 / 缺省）
  * 默认 transcribe 的 summary 不含「必须核对」首行（audit 模式才加）

本用例只读脚本、不联网；视觉模型调用一律不碰。
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.dirname(os.path.dirname(HERE))
SCRIPTS = os.path.join(PLUGIN, "scripts")
INDEX = os.path.join(PLUGIN, "index.js")
NODE = shutil.which("node") or shutil.which("node.exe")

# 测试钩子：脚本未合并时可用环境变量指向 0.4.0 参考实现做本地预检；正式门禁不设。
AUDIT = os.environ.get("MECH_READ_AUDIT_SCRIPT") or os.path.join(SCRIPTS, "audit.py")
OCR = os.environ.get("MECH_READ_OCR_SCRIPT") or os.path.join(SCRIPTS, "ocr_whitelist.py")
REPROJECT = (os.environ.get("MECH_READ_REPROJECT_SCRIPT")
             or os.path.join(SCRIPTS, "reproject.py"))
IMAGE = os.path.join(HERE, "q1_beam.png")

_results = []


def check(name, ok, note=""):
    _results.append((name, bool(ok), note))
    print("    %s  %s%s" % ("PASS" if ok else "FAIL", name,
                            ("  — " + str(note) if note and not ok else "")))


def run_json(script, spec, timeout=120):
    """跑一个脚本的 --spec-json 契约，返回 (returncode, parsed_or_None, stdout, stderr)。"""
    proc = subprocess.run(
        [sys.executable, script, "--spec-json", json.dumps(spec, ensure_ascii=False)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        cwd=PLUGIN, timeout=timeout,
    )
    parsed = None
    try:
        parsed = json.loads((proc.stdout or "").strip())
    except Exception:
        parsed = None
    return proc.returncode, parsed, proc.stdout or "", proc.stderr or ""


def confirm_text(result):
    """把 must_confirm 压成一段可搜索文本（字段 + 问题 + 证据）。"""
    parts = []
    for item in (result or {}).get("must_confirm") or []:
        if not isinstance(item, dict):
            continue
        parts.append("%s %s %s" % (item.get("field", ""), item.get("question", ""),
                                   item.get("evidence", "")))
    return "\n".join(parts)


def has_confirm(result, *needles):
    text = confirm_text(result)
    return all(str(needle) in text for needle in needles)


def flag_types(result):
    return [item.get("type") for item in (result or {}).get("flags") or []
            if isinstance(item, dict)]


def quantity(symbol, value, unit="", bbox=None, evidence=None, confidence=None):
    item = {"symbol": symbol, "value": value, "unit": unit}
    if bbox is not None:
        item["bbox"] = bbox
    if evidence is not None:
        item["evidence"] = evidence
    if confidence is not None:
        item["confidence"] = confidence
    return item


def run_audit(spec):
    code, parsed, out, err = run_json(AUDIT, spec)
    if code != 0 or not isinstance(parsed, dict) or parsed.get("ok") is not True:
        print("      audit.py 失败：exit=%s stdout=%r stderr=%r" % (code, out[-400:], err[-400:]))
        return None
    return parsed


def test_rules():
    """audit.py 八类规则至少各命中 1 次（六类规则 + 两类模型 flag 透传）。"""
    # 1) duplicate_value：同一个 10 分别挂在 R_A / M 两个不同符号、不同位置
    duplicated = {
        "transcription": {
            "texts": [
                {"id": "t1", "text": "R_A = 10 kN", "bbox": [0.10, 0.10, 0.22, 0.16]},
                {"id": "t2", "text": "M = 10 kN·m", "bbox": [0.52, 0.52, 0.66, 0.58]},
            ],
            "quantities": [
                quantity("R_A", 10, "kN", evidence="t1"),
                quantity("M", 10, "kN·m", evidence="t2"),
            ],
        },
        "flags": [],
    }
    result = run_audit(duplicated)
    ok = (result is not None and "duplicate_value" in flag_types(result)
          and has_confirm(result, "10", "2 处"))
    check("audit.py duplicate_value：重复数值 10 被点名（2 处、R_A/M）", ok,
          "" if ok else (str(result)[:300] if result else "无结果"))

    # 2) overconfident：无低置信却给 1.0 置信度
    result = run_audit({
        "transcription": {"subject": {"confidence": 1.0}, "texts": [], "quantities": []},
        "flags": [],
    })
    ok = (result is not None and "overconfident" in flag_types(result)
          and has_confirm(result, "confidence", "置信度"))
    check("audit.py overconfident：0.99+ 且无低置信 → 确认项", ok,
          "" if ok else (str(result)[:300] if result else "无结果"))

    # 3) no_evidence：数值没有 bbox / evidence
    result = run_audit({
        "transcription": {
            "texts": [],
            "quantities": [quantity("P", 10, "kN")],
        },
        "flags": [],
    })
    ok = (result is not None and "no_evidence" in flag_types(result)
          and has_confirm(result, "P", "缺少位置证据"))
    check("audit.py no_evidence：数值缺 bbox → 确认项", ok,
          "" if ok else (str(result)[:300] if result else "无结果"))

    # 4) no_unit：有量无单位
    result = run_audit({
        "transcription": {
            "texts": [],
            "quantities": [quantity("P", 10, "", bbox=[0.2, 0.2, 0.3, 0.26])],
        },
        "flags": [],
    })
    ok = (result is not None and "no_unit" in flag_types(result)
          and has_confirm(result, "P", "没有单位"))
    check("audit.py no_unit：10 无单位 → 确认项", ok,
          "" if ok else (str(result)[:300] if result else "无结果"))

    # 5) angle_ambiguity：角度 picked 未定 + 候选
    result = run_audit({
        "transcription": {
            "angles": [{
                "value": 60,
                "picked": None,
                "candidates": ["截面角", "法线角"],
                "at": [0.1, 0.2, 0.3, 0.4],
            }],
            "texts": [],
            "quantities": [],
        },
        "flags": [],
    })
    ok = (result is not None and "angle_ambiguity" in flag_types(result)
          and has_confirm(result, "夹在哪两条线", "截面角", "法线角"))
    check("audit.py angle_ambiguity：60° 未定 → 候选确认", ok,
          "" if ok else (str(result)[:300] if result else "无结果"))

    # 6) OCR 双向差集：图上 50/120、转写只有 80
    result = run_audit({
        "transcription": {
            "texts": [{"id": "t1", "text": "P = 80 kN", "bbox": [0.2, 0.2, 0.3, 0.26]}],
            "quantities": [quantity("P", 80, "kN", evidence="t1")],
        },
        "flags": [],
        "ocr": [
            {"text": "50", "bbox": [0.4, 0.4, 0.5, 0.46], "conf": 0.9},
            {"text": "120", "bbox": [0.6, 0.6, 0.7, 0.66], "conf": 0.9},
        ],
    })
    types = flag_types(result) if result else []
    ok = ("ocr_not_transcribed" in types and "not_in_image" in types
          and has_confirm(result, "50", "120") and has_confirm(result, "80", "未在图中检出"))
    check("audit.py OCR 差集：漏读 50/120 + 疑似补全 80 双向命中", ok,
          "" if ok else (str(result)[:400] if result else "无结果"))

    # 7) symbol_only / missing_arrow：弱模型 flags 透传为确认项
    result = run_audit({
        "transcription": None,
        "flags": [
            {"type": "symbol_only", "at": [0.5, 0.3, 0.6, 0.4], "note": "看不出数值"},
            {"type": "missing_arrow", "at": [0.1, 0.5, 0.7, 0.8], "note": "无箭头"},
        ],
    })
    ok = (result is not None and has_confirm(result, "只有符号", "没发现应力或载荷箭头")
          and "symbol_only" in flag_types(result) and "missing_arrow" in flag_types(result))
    check("audit.py symbol_only / missing_arrow：模型 flags 透传", ok,
          "" if ok else (str(result)[:400] if result else "无结果"))


def test_ocr_skip():
    """缺 tesseract 时 OCR 必须 skipped=true、items=[]、ok=true，不报错。"""
    if not os.path.isfile(IMAGE):
        check("ocr_whitelist.py 缺 tesseract → skipped 不报错", False, "样例图不存在：%s" % IMAGE)
        return
    code, parsed, out, err = run_json(OCR, {"src": IMAGE})
    if code != 0 or not isinstance(parsed, dict) or parsed.get("ok") is not True:
        check("ocr_whitelist.py 缺 tesseract → skipped 不报错", False,
              "exit=%s stdout=%r stderr=%r" % (code, out[-300:], err[-300:]))
        return
    has_tesseract = bool(shutil.which("tesseract"))
    # 必须在分支外初始化：本机有 tesseract 时不会进 if，旧代码会 UnboundLocalError。
    local_appdata = os.environ.get("LOCALAPPDATA") or ""
    candidates = [r"C:\Program Files\Tesseract-OCR\tesseract.exe",
                  r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe"]
    if local_appdata:
        candidates.append(os.path.join(local_appdata, "Programs", "Tesseract-OCR", "tesseract.exe"))
    for candidate in candidates:
            if os.path.isfile(candidate):
                has_tesseract = True
                break
    if not has_tesseract:
        try:
            has_tesseract = importlib.util.find_spec("pytesseract") is not None
        except Exception:
            has_tesseract = False
    if has_tesseract:
        ok = isinstance(parsed.get("items"), list)
        check("ocr_whitelist.py 可调用（本机有 OCR 引擎，仅校验结构）", ok,
              "engine=%r skipped=%r" % (parsed.get("engine"), parsed.get("skipped")))
    else:
        ok = parsed.get("skipped") is True and parsed.get("items") == []
        check("ocr_whitelist.py 缺 tesseract → skipped=true、items=[]、ok=true", ok,
              "skipped=%r engine=%r reason=%r" % (parsed.get("skipped"), parsed.get("engine"),
                                                  parsed.get("reason")))


NODE_SCRIPT = r'''
import { pathToFileURL } from 'node:url'
const mod = await import(pathToFileURL(process.env.MECH_INDEX).href)
const norm = mod.normalizeSecondReader
const cases = [
  { input: true, expected: 'transcribe' },
  { input: false, expected: 'off' },
  { input: 'audit', expected: 'audit' },
  { input: undefined, expected: 'transcribe' },
  { input: 'off', expected: 'off' },
  { input: 'TRANSCRIBE', expected: 'transcribe' },
  { input: '???', expected: 'transcribe' },
  { input: 'audti', expected: 'transcribe' },
]
const mapping = cases.map((item) => ({
  input: String(item.input),
  actual: norm(item.input),
  expected: item.expected,
}))
const mappingOk = mapping.every((item) => item.actual === item.expected)
const notice = mod.secondReaderNotice('audti')
const noticeOk = typeof notice === 'string' && notice.includes('无法识别')
const noticeNull = mod.secondReaderNotice('audit') === null
const transcribeSummary = mod.buildReadSummary({
  mode: 'transcribe', main: 'm.png', pre: { notes: [] }, pieces: [],
  transcription: null, visionError: null, failedProviders: [],
  audit: null, auditError: null, mustConfirm: [], ocr: null, ocrMode: 'off',
  rules: null, rulesError: null, annotationPath: null,
})
const auditSummary = mod.buildReadSummary({
  mode: 'audit', main: 'm.png', pre: { notes: [] }, pieces: [],
  transcription: null, visionError: null, failedProviders: [],
  audit: { flags: [{ type: 'duplicate_value' }], provider: 'test' }, auditError: null,
  mustConfirm: [{ field: 'x', question: '确认 x', evidence: 'e', severity: 'high' }],
  ocr: null, ocrMode: 'off', rules: { skipped: [] }, rulesError: null, annotationPath: 'a.png',
})
const merged = mod.buildMustConfirm({
  rules: { must_confirm: [
    { field: 'value=10', question: '数值 10 属于谁', evidence: 'flags', severity: 'high' },
    { field: 'q', question: '次要问题', evidence: 'flags', severity: 'info' },
  ] },
  transcription: { low_confidence: [{ field: 'P', at: '右下', why: '模糊' }], unreadable: [{ at: '左上角' }] },
  audit: { unreadable: [{ at: '边框', note: '被遮挡' }] },
})
const boxes = mod.collectBBoxItems({
  audit: { flags: [
    { type: 'missing_arrow', at: [0.1, 0.1, 0.2, 0.2] },
    { type: 'angle_ambiguity', at: [[0.3, 0.3, 0.4, 0.4]] },
    { type: 'duplicate_value', value: '50', at: [0.5, 0.5, 0.6, 0.6] },
  ] },
  transcription: { texts: [{ id: 't1', text: '80', bbox: [0.7, 0.7, 0.8, 0.8] }], quantities: [] },
})
console.log(JSON.stringify({
  mappingOk,
  noticeOk,
  noticeNull,
  mapping,
  transcribeSummary,
  auditFirst: auditSummary.split('\n')[0],
  auditHasCheck: auditSummary.includes('必须核对（1 项）'),
  severities: merged.map((item) => item.severity),
  boxColors: boxes.map((item) => item.color),
  boxLabels: boxes.map((item) => item.label),
}))
'''


def test_index_helpers():
    """node 直接 import index.js：normalizeSecondReader 映射 + summary/汇总辅助。"""
    if not NODE:
        check("index.js normalizeSecondReader 映射", False, "PATH 上没有 node")
        return
    if not os.path.isfile(INDEX):
        check("index.js normalizeSecondReader 映射", False, "index.js 不存在")
        return
    env = dict(os.environ)
    env["MECH_INDEX"] = INDEX
    proc = subprocess.run([NODE, "--input-type=module", "-e", NODE_SCRIPT],
                          capture_output=True, text=True, encoding="utf-8",
                          errors="replace", env=env, cwd=PLUGIN, timeout=120)
    raw = (proc.stdout or "").strip()
    parsed = None
    try:
        parsed = json.loads(raw.splitlines()[-1]) if raw else None
    except Exception:
        parsed = None
    if proc.returncode != 0 or not isinstance(parsed, dict):
        check("index.js normalizeSecondReader 映射", False,
              "exit=%s stdout=%r stderr=%r" % (proc.returncode, raw[-400:], (proc.stderr or "")[-400:]))
        return

    mapping = parsed.get("mapping") or []
    detail = ", ".join("%s→%s" % (item.get("input"), item.get("actual")) for item in mapping)
    check("index.js normalizeSecondReader：true→transcribe / false→off / audit→audit / 缺省→transcribe",
          parsed.get("mappingOk") is True, detail)
    check("index.js 未知 second_reader 回落 transcribe 并给提示（不静默切 audit）",
          parsed.get("noticeOk") is True and parsed.get("noticeNull") is True,
          "noticeOk=%r noticeNull=%r" % (parsed.get("noticeOk"), parsed.get("noticeNull")))

    expected_transcribe = "预处理完成：m.png\n未做第二读者转写"
    check("默认 transcribe 的 summary 不含「必须核对」首行且与旧文案一致",
          parsed.get("transcribeSummary") == expected_transcribe,
          "实际=%r" % parsed.get("transcribeSummary"))

    check("audit 模式 summary 首行为「必须核对（N 项）：」",
          parsed.get("auditFirst") == "必须核对（1 项）：" and parsed.get("auditHasCheck") is True,
          "首行=%r" % parsed.get("auditFirst"))

    check("buildMustConfirm：high→warn→info 排序",
          parsed.get("severities") == ["high", "warn", "warn", "info", "info"],
          "实际=%r" % (parsed.get("severities"),))

    check("collectBBoxItems：橙/黄/红/绿 与 flag 标签",
          parsed.get("boxColors") == ["orange", "yellow", "red", "green"]
          and any("50" in str(label) for label in (parsed.get("boxLabels") or [])),
          "colors=%r labels=%r" % (parsed.get("boxColors"), parsed.get("boxLabels")))


def test_duplicate_variants():
    """v3.2.2：duplicate_value 三档 + OCR 空转写跳过（缺陷 1/2 的回归）。"""
    # a) 同一位置（bbox 完全相同）→ high，且 flag 标记 same_position
    spec = {"transcription": {"quantities": [
                {"symbol": "sigma_y", "value": "50", "unit": "MPa",
                 "bbox": [0.20, 0.40, 0.30, 0.50]},
                {"symbol": "tau_xy", "value": "50", "unit": "MPa",
                 "bbox": [0.20, 0.40, 0.30, 0.50]},
            ]}, "flags": [], "ocr": None}
    rc, parsed, _o, _e = run_json(AUDIT, spec)
    highs = [c for c in (parsed or {}).get("must_confirm") or []
             if c.get("severity") == "high" and "同一处" in str(c.get("question"))]
    same_flag = any(f.get("type") == "duplicate_value" and f.get("same_position")
                    for f in (parsed or {}).get("flags") or [])
    check("duplicate_value：同值 + 同位置 + 词根不同 → high（同一处）",
          rc == 0 and bool(highs) and same_flag,
          "highs=%d same_flag=%s" % (len(highs), same_flag))

    # b) 无坐标 → 降级 warn + skipped 说明，且不再刷 no_evidence
    spec2 = {"transcription": {"_no_bbox": True, "quantities": [
                 {"symbol": "sigma_y", "value": "50", "unit": "MPa", "where": "A"},
                 {"symbol": "tau_xy", "value": "50", "unit": "MPa", "where": "B"},
             ]}, "flags": [], "ocr": None}
    rc2, parsed2, _o2, _e2 = run_json(AUDIT, spec2)
    warns = [c for c in (parsed2 or {}).get("must_confirm") or []
             if c.get("severity") == "warn" and "没有给出位置坐标" in str(c.get("question"))]
    no_ev = [c for c in (parsed2 or {}).get("must_confirm") or []
             if c.get("evidence") == "flags.no_evidence"]
    skipped2 = "\n".join((parsed2 or {}).get("skipped") or [])
    check("duplicate_value：无 bbox → warn 降级 + skipped 说明 + 不刷 no_evidence",
          rc2 == 0 and bool(warns) and not no_ev and "无 bbox" in skipped2,
          "warns=%d no_evidence=%d skipped=%r" % (len(warns), len(no_ev), skipped2[:120]))

    # c) 无坐标且单位不一致 → 跳过降级（不误报）
    spec3 = {"transcription": {"_no_bbox": True, "quantities": [
                 {"symbol": "sigma_y", "value": "50", "unit": "MPa"},
                 {"symbol": "P", "value": "50", "unit": "kN"},
             ]}, "flags": [], "ocr": None}
    rc3, parsed3, _o3, _e3 = run_json(AUDIT, spec3)
    dup3 = [c for c in (parsed3 or {}).get("must_confirm") or []
            if "duplicate" in str(c.get("evidence"))]
    check("duplicate_value：无坐标且单位不一致 → 跳过（不误报）",
          rc3 == 0 and not dup3,
          "dup=%r" % (dup3,))

    # d) OCR 空转写 → 数字差集整条跳过，不把每个 OCR 数字报成漏读
    spec4 = {"transcription": None, "flags": [],
             "ocr": [{"text": "50", "bbox": [0.1, 0.1, 0.2, 0.2]},
                     {"text": "80", "bbox": [0.3, 0.3, 0.4, 0.4]}]}
    rc4, parsed4, _o4, _e4 = run_json(AUDIT, spec4)
    skipped4 = "\n".join((parsed4 or {}).get("skipped") or [])
    check("OCR 差集：transcription=null + 2 token → must_confirm=0 且 skipped 说明",
          rc4 == 0 and not (parsed4 or {}).get("must_confirm") and "转写为空" in skipped4,
          "must=%r skipped=%r" % ((parsed4 or {}).get("must_confirm"), skipped4[:120]))


def test_extra_read_cases():
    """v3.2.1：双值归属 / 同词根不误报 / reproject 证据图 + 中文字体。"""
    # a) 双值归属（锁死 0.4.0 真实失效）：50 同时挂 sigma_y 与 tau_xy → high
    spec = {"transcription": {
                "quantities": [
                    {"symbol": "sigma_y", "value": "50", "unit": "MPa",
                     "bbox": [0.20, 0.40, 0.30, 0.50]},
                    {"symbol": "tau_xy", "value": "50", "unit": "MPa",
                     "bbox": [0.60, 0.20, 0.70, 0.30]},
                ],
                "texts": [], "low_confidence": [], "unreadable": []},
            "flags": [], "ocr": None}
    rc, parsed, _out, _err = run_json(AUDIT, spec)
    high = [c for c in (parsed or {}).get("must_confirm") or []
            if isinstance(c, dict) and c.get("severity") == "high"
            and "50" in (str(c.get("question", "")) + str(c.get("evidence", "")))]
    check("audit.py 双值归属：sigma_y=50 + tau_xy=50 → severity=high 且点名 50",
          rc == 0 and bool(high),
          "rc=%s must_confirm=%r" % (rc, (parsed or {}).get("must_confirm")))

    # b) 同词根不误报：R_A=12 与 R_B=12 是同一物理量的不同位置 → 不报
    spec2 = {"transcription": {
                 "quantities": [
                     {"symbol": "R_A", "value": "12", "unit": "kN",
                      "bbox": [0.10, 0.30, 0.20, 0.40]},
                     {"symbol": "R_B", "value": "12", "unit": "kN",
                      "bbox": [0.70, 0.30, 0.80, 0.40]},
                 ],
                 "texts": [], "low_confidence": [], "unreadable": []},
             "flags": [], "ocr": None}
    rc2, parsed2, _o2, _e2 = run_json(AUDIT, spec2)
    check("audit.py 同词根不误报：R_A=12 + R_B=12 → must_confirm 为空",
          rc2 == 0 and not (parsed2 or {}).get("must_confirm"),
          "rc=%s must_confirm=%r" % (rc2, (parsed2 or {}).get("must_confirm")))

    # c) reproject 证据图：900x600 合成图 + 2 个 bbox → 文件/数量/颜色
    from PIL import Image, ImageDraw  # noqa: E402
    tmp = tempfile.mkdtemp(prefix="read-repro-")
    try:
        src = os.path.join(tmp, "synthetic-900x600.png")
        image = Image.new("RGB", (900, 600), (255, 255, 255))
        draw = ImageDraw.Draw(image)
        draw.rectangle([40, 40, 860, 560], outline=(0, 0, 0), width=3)
        image.save(src)
        out = os.path.join(tmp, "annotated.png")
        rc3, parsed3, _o3, err3 = run_json(REPROJECT, {
            "src": src,
            "items": [
                {"bbox": [0.10, 0.10, 0.30, 0.20], "label": "green: 80 MPa", "color": "green"},
                {"bbox": [0.50, 0.50, 0.80, 0.70], "label": "red: 50", "color": "red"},
            ],
            "out": out, "legend": True})
        colors = (parsed3 or {}).get("colors") or {}
        check("reproject.py 合成图 2 bbox → 文件存在 / count=2 / 含 red+green",
              rc3 == 0 and os.path.isfile(out) and (parsed3 or {}).get("count") == 2
              and colors.get("red") == 1 and colors.get("green") == 1,
              "rc=%s out=%s count=%r colors=%r err=%s"
              % (rc3, os.path.isfile(out), (parsed3 or {}).get("count"), colors,
                 (err3 or "")[:120]))

        # 字体：必须命中真实 CJK 字体，不能是 load_default 的占位字体
        if SCRIPTS not in sys.path:
            sys.path.insert(0, SCRIPTS)
        import annotate  # noqa: E402
        font = annotate._font(20)
        font_path = str(getattr(font, "path", "") or "").lower()
        cjk = ("msyh", "pingfang", "noto", "wqy", "songti", "simhei", "heiti")
        # 严格路径：命中真实 CJK 字体；容忍路径：系统确实没有 CJK 字体时，
        # 必须**明确告警**（缺中文字体：图例退化），不许静默出豆腐块。
        # CI 的 ubuntu job 会装 fonts-noto-cjk，从而走严格路径。
        hit = any(k in font_path for k in cjk) and not annotate._FONT_WARNINGS
        warned = bool(annotate._FONT_WARNINGS) and "缺中文字体" in annotate._FONT_WARNINGS[0]
        check("annotate.py 中文字体：命中 CJK 字体，或明确告警（不静默豆腐块）",
              hit or warned,
              "path=%r warnings=%r" % (font_path, annotate._FONT_WARNINGS))

        # v3.3.1 回归护栏：超过 max_side 时缩图**必须告警**。
        # 旧实现 8000x2000 静默缩到 6000x1500、warnings=[]，用户以为拿到原分辨率。
        wide_path = os.path.join(tmp, "wide.png")
        wide_out = os.path.join(tmp, "wide-out.png")
        Image.new("RGB", (7000, 500), (245, 245, 245)).save(wide_path)
        wide = annotate.annotate({"src": wide_path, "ops": [],
                                  "out": wide_out})
        wide_warn = " ".join(wide.get("warnings") or [])
        from PIL import Image as _Img  # noqa: E402
        wide_size = _Img.open(wide_out).size if os.path.isfile(wide_out) else (0, 0)
        check("annotate.py 超 max_side 缩图必须告警（不静默降分辨率）",
              bool(wide.get("ok")) and wide_size == (6000, 428)
              and "max_side" in wide_warn and ("缩" in wide_warn or "有损" in wide_warn),
              "ok=%r size=%r warnings=%r"
              % (wide.get("ok"), wide_size, wide_warn[:160]))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    if not os.path.isfile(AUDIT):
        print("[SKIP] scripts/audit.py 尚未就绪：%s" % AUDIT)
        return 2
    if not os.path.isfile(OCR):
        print("[SKIP] scripts/ocr_whitelist.py 尚未就绪：%s" % OCR)
        return 2

    print("read_audit_cases（v0.4 读图链路）")
    print("-" * 78)
    test_rules()
    test_ocr_skip()
    test_index_helpers()
    test_duplicate_variants()
    test_extra_read_cases()

    failed = [item for item in _results if not item[1]]
    print("-" * 78)
    print("共 %d 项：通过 %d、失败 %d" % (len(_results), len(_results) - len(failed), len(failed)))
    if failed:
        print("失败项：")
        for name, _ok, note in failed:
            print("  - %s%s" % (name, ("（%s）" % note) if note else ""))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
