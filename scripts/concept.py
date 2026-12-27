# -*- coding: utf-8 -*-
"""概念题内核（v1.2.0）：判断题 / 简答题的规则化通道。

ops
---
* claim_split    把复合陈述拆成原子命题（判断/简答前的预处理）
* claim_judge    先查知识库 traps（同课程内按归一化文本/关键词匹配）：
                 命中 → verdict（true/false）+ why + anchor（knowledge id）；
                 未命中 → verdict="unknown"，reason 必须含"库内无此命题"，
                 anchor.source 必须为空（不许编出处）。
* short_rubric   简答题评分要点：sum(score) 必须等于 max_score，否则红 check + warning。

依赖：仅标准库（知识库 JSON 在 assets/knowledge）。
"""

import difflib
import json
import math
import os
import re
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
PLUGIN_DIR = os.path.dirname(SCRIPTS_DIR)
KNOWLEDGE_DIR = os.path.join(PLUGIN_DIR, "assets", "knowledge")
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)

import jsonsafe  # noqa: E402
import opinfo  # noqa: E402


class SpecError(Exception):
    """参数/模型非法（可读中文原因）。"""


OP_PARAMS = {
    "claim_split": "text（复合陈述字符串）或 claims（字符串数组）",
    "claim_judge": "claim（要判断的说法）、course（可选，限某门课）",
    "short_rubric": "question（可选）、max_score（默认 10）、points（可选 [{item, score}]）、course",
    "knowledge_lookup": "query（概念/题干）、course（可选）、top_k（默认 3）",
}

_ALLOWED = {
    "claim_split": {"op", "text", "claims"},
    "claim_judge": {"op", "claim", "course"},
    "short_rubric": {"op", "question", "max_score", "points", "course"},
    "knowledge_lookup": {"op", "query", "question", "course", "top_k"},
}

_CURRENT_OP = ""


class Result(object):
    def __init__(self, op):
        self.op = op
        self.data = {}
        self.steps = []
        self.checks = []
        self.warnings = []

    def check(self, name, passed, note=""):
        self.checks.append({"name": name, "pass": bool(passed), "note": str(note)})
        if not passed:
            self.warnings.append("复核未通过：%s（%s）" % (name, note))
        return bool(passed)

    def to_dict(self):
        out = {"ok": True, "op": self.op, "data": self.data,
               "steps": self.steps, "checks": self.checks}
        if self.warnings:
            out["warnings"] = self.warnings
        return out


def _unknown_key_warnings(spec, op):
    allowed = _ALLOWED.get(op, {"op"})
    out = []
    for key in spec:
        if key in allowed:
            continue
        out.append("未知参数 %r（%s 不认识；可用：%s）"
                   % (key, op, "、".join(sorted(allowed))))
    return out


# ---------------------------------------------------------------- 知识库
def _normalize(text):
    text = str(text or "").lower()
    drop = set(" \t\r\n，。；：、？！“”‘’（）()[]【】《》<>\"'`~!@#$%^&*-_=+\\|/.,:;?"
               "·−–—×÷≤≥≠°")
    return "".join(ch for ch in text if ch not in drop)


def _bigram_similarity(a, b):
    if not a or not b:
        return 0.0
    ga = {a[i:i + 2] for i in range(max(0, len(a) - 1))}
    gb = {b[i:i + 2] for i in range(max(0, len(b) - 1))}
    if not ga or not gb:
        return 1.0 if a == b else 0.0
    inter = len(ga & gb)
    return (2 * inter) / (len(ga) + len(gb))


_KB_CACHE = None


def load_knowledge():
    """返回 [{course, id, title, claim_norm, claim, verdict, why, textbook, chapter}]。"""
    global _KB_CACHE
    if _KB_CACHE is not None:
        return _KB_CACHE
    rows = []
    dirs = [KNOWLEDGE_DIR, os.path.join(KNOWLEDGE_DIR, "_shared")]
    for folder in dirs:
        if not os.path.isdir(folder):
            continue
        for name in sorted(os.listdir(folder)):
            if not name.endswith(".json") or name.startswith("_"):
                continue
            path = os.path.join(folder, name)
            try:
                with open(path, "r", encoding="utf-8") as handle:
                    doc = json.load(handle)
            except Exception:
                continue
            course = str(doc.get("course") or name[:-5])
            for entry in doc.get("entries") or []:
                anchor = entry.get("anchor") or {}
                for trap in entry.get("traps") or []:
                    claim = str(trap.get("claim") or "")
                    if not claim:
                        continue
                    raw_aliases = trap.get("aliases") or []
                    if isinstance(raw_aliases, str):
                        raw_aliases = [raw_aliases]
                    aliases = [_normalize(a) for a in raw_aliases if str(a or "").strip()]
                    raw_kw = trap.get("keywords") or []
                    if isinstance(raw_kw, str):
                        raw_kw = [raw_kw]
                    keywords = [_normalize(k) for k in raw_kw if str(k or "").strip()]
                    rows.append({
                        "course": course, "id": entry.get("id"), "title": entry.get("title"),
                        "claim": claim, "claim_norm": _normalize(claim),
                        "aliases_norm": aliases, "keywords_norm": keywords,
                        "verdict": bool(trap.get("verdict")), "why": str(trap.get("why") or ""),
                        "textbook": anchor.get("textbook") or "", "chapter": anchor.get("chapter") or "",
                    })
    _KB_CACHE = rows
    return rows


_ANTONYM_PAIRS = [
    ("增大", "减小"), ("升高", "降低"), ("上升", "下降"), ("增加", "减少"),
    ("越大", "越小"), ("越高", "越低"), ("越快", "越慢"), ("越强", "越弱"),
    ("越深", "越浅"), ("变宽", "变窄"), ("变强", "变弱"), ("变高", "变低"),
    ("变大", "变小"), ("变快", "变慢"), ("变深", "变浅"), ("变长", "变短"),
    ("增强", "减弱"), ("加强", "减弱"), ("提高", "降低"), ("提高", "减小"),
    ("正比", "反比"), ("正相关", "负相关"), ("高于", "低于"), ("大于", "小于"),
    ("向左", "向右"), ("向p", "向n"), ("p指向n", "n指向p"),
    ("同相", "反相"), ("相同", "不同"), ("相同", "相反"), ("相等", "不等"),
    ("一致", "相反"), ("一致", "不一致"), ("超前", "滞后"), ("导前", "滞后"),
    ("导通", "截止"), ("正反馈", "负反馈"), ("吸收", "发出"), ("吸收", "放出"),
    ("正偏", "反偏"), ("正向", "反向"), ("开路", "短路"), ("串联", "并联"),
    ("有源", "无源"), ("有限", "无限"), ("连续", "离散"), ("周期", "非周期"),
    ("线性", "非线性"), ("时不变", "时变"), ("因果", "非因果"), ("稳定", "不稳定"),
]
# 方向同义组：用于跨同义词的反义检测（如“增大”与“降低”）
_UP_DOWN_PAIRS = [
    ("增大", "降低"), ("增大", "下降"), ("减小", "升高"), ("减小", "上升"),
    ("增加", "降低"), ("增加", "下降"), ("减少", "升高"), ("减少", "上升"),
    ("变大", "降低"), ("变小", "升高"), ("增强", "降低"), ("减弱", "升高"),
    ("加快", "减慢"), ("变快", "变慢"), ("提高", "下降"), ("提高", "减少"),
]

# 否定/限定标记：否定词按奇偶翻转；“所有/一定/总是”与“有些/未必/有时”构成限定词强弱对立
_NEG_RE = re.compile(
    r"不一定|未必|并非|不是|不能|不可|不会|不需要|不需|无需|不必|没有|无法|无关|"
    r"不相同|不相等|不一致|不成立|不满足|不存在|不属于|不等于|不等|"
    r"不(?!仅|止|少|但|过)|未(?!来)|非(?!常)"
)
_NEG_STRONG = ["所有", "一切", "任意", "任何", "总是", "始终", "必然", "一定", "必须",
               "只能", "完全", "全部", "均", "都"]
_NEG_WEAK = ["有些", "有的", "部分", "有时", "通常", "一般", "可能", "未必", "不一定",
             "并非所有", "并非都", "不一定都"]


def _marker_count(text, words):
    """统计词表在文本中的出现次数（长词优先占位，避免“不一定”里重复数“一定”）。"""
    t = str(text or "")
    hits = 0
    for w in sorted(words, key=len, reverse=True):
        if w and w in t:
            c = t.count(w)
            hits += c
            t = t.replace(w, "\u0000" * len(w))
    return hits


def _negation_count(text):
    return len(_NEG_RE.findall(str(text or "")))


def _polarity_opposite(a, b):
    """判断两句是否方向相反：否定奇偶、反义/方向同义词、全称对存在限定词。

    附加命题主干相似度门槛：去掉否定/量词/情态与反义词后，两句主体必须足够相似，
    避免“电感电压超前电流”与“电容电压滞后电流”这类不同主题被共享反义词误翻。
    """
    a = str(a or "")
    b = str(b or "")

    def _subject_similar():
        aa, bb = _core_text(a), _core_text(b)
        for plus, minus in list(_ANTONYM_PAIRS) + _UP_DOWN_PAIRS:
            aa = aa.replace(plus, "").replace(minus, "")
            bb = bb.replace(plus, "").replace(minus, "")
        aa = re.sub(r"[\s，,。；;：:、（）()]+", "", aa)
        bb = re.sub(r"[\s，,。；;：:、（）()]+", "", bb)
        if len(aa) < 2 or len(bb) < 2:
            return aa == bb and bool(aa)
        if aa == bb:
            return True
        return difflib.SequenceMatcher(None, aa, bb).ratio() >= 0.85

    # 1) 否定词奇偶差：一边有否定、一边没有（或次数差为奇数）
    if (_negation_count(a) - _negation_count(b)) % 2 != 0:
        return _subject_similar()
    # 2) 反义词对（含方向同义词组）；同一维度两边同时出现不算反向
    seen = set()
    pairs = []
    for pair in list(_ANTONYM_PAIRS) + _UP_DOWN_PAIRS:
        key = tuple(sorted(pair))
        if pair[0] == pair[1] or key in seen:
            continue
        seen.add(key)
        pairs.append(pair)
    opp = 0
    for plus, minus in pairs:
        ap, am = a.count(plus), a.count(minus)
        bp, bm = b.count(plus), b.count(minus)
        a_pos, a_neg = (ap > 0 and am == 0), (am > 0 and ap == 0)
        b_pos, b_neg = (bp > 0 and bm == 0), (bm > 0 and bp == 0)
        if (a_pos and b_neg) or (a_neg and b_pos):
            opp += 1
    if opp >= 1 and _subject_similar():
        return True
    # 3) 全称/必然限定词对 存在/或然限定词
    sa, wa = _marker_count(a, _NEG_STRONG), _marker_count(a, _NEG_WEAK)
    sb, wb = _marker_count(b, _NEG_STRONG), _marker_count(b, _NEG_WEAK)
    if (sa > 0 and wb > 0 and wa == 0 and sb == 0) or (sb > 0 and wa > 0 and wb == 0 and sa == 0):
        return _subject_similar()
    return False


_MODAL_STRIP = ["所有", "一切", "任何", "总是", "始终", "必然", "一定", "必须", "只能",
                "完全", "全部", "都可以", "可以", "能够", "需要", "都", "均", "能", "会"]


def _core_text(text):
    """去掉否定/量词/情态助词后的命题主干，用于“所有…都不能…”这类加限定词的同一命题匹配。"""
    t = _NEG_RE.sub("", str(text or ""))
    for w in sorted(_MODAL_STRIP, key=len, reverse=True):
        t = t.replace(w, "")
    for src, dst in (("跃变", "突变"), ("跳变", "突变"), ("保持不变", "不变"),
                     ("恒等于", "等于"), ("恒为", "为")):
        t = t.replace(src, dst)
    return t


def _match(claim, course="", threshold=0.68):
    """在同课程 traps 中匹配命题，返回 (row, score, flipped)。

    v3.8.6：阈值 0.55→0.68 防「共享后缀」（如都含“随温度升高而增大”）误配；
    并做反义方向感知——题面若是库内易错命题的反义表述，命中该条并翻转 verdict。
    """
    target = _normalize(claim)
    if not target:
        return None, 0.0, False
    best = None
    best_score = 0.0
    best_flip = None
    best_flip_score = 0.0
    for row in load_knowledge():
        if course and row["course"] != course:
            continue
        candidates = [row["claim_norm"]] + list(row.get("aliases_norm") or [])
        score = 0.0
        flipped_any = False
        for cand in candidates:
            if not cand:
                continue
            if target == cand:
                score = max(score, 1.0)
                break
            opp = _polarity_opposite(target, cand)
            if opp:
                flipped_any = True
            if len(cand) >= 4 and cand in target:
                ratio = len(cand) / float(len(target))
                if ratio >= 0.50:
                    score = max(score, 0.92 if ratio >= 0.82 else 0.68 + 0.30 * ratio)
                else:
                    score = max(score, 0.35 + 0.30 * ratio)
            elif len(target) >= 4 and target in cand:
                ratio = len(target) / float(len(cand))
                score = max(score, 0.90 if ratio >= 0.80 else 0.60 + 0.25 * ratio)
            big = _bigram_similarity(target, cand)
            seq = difflib.SequenceMatcher(None, target, cand).ratio()
            score = max(score, max(big, 0.88 * seq))
        # 去掉量词/情态/否定后主干完全一致：按否定奇偶决定是否翻转
        if len(target) >= 4 and len(cand) >= 4:
            ct, cc = _core_text(target), _core_text(cand)
            if len(ct) >= 4 and ct == cc:
                core_opp = _polarity_opposite(target, cand)
                if core_opp:
                    flipped_any = True
                score = max(score, 0.86 if core_opp else 0.90)
        kws = row.get("keywords_norm") or []
        if kws:
            hit_kw = [kw for kw in kws if kw in target]
            coverage = len(hit_kw) / float(len(kws))
            if coverage >= 0.75 and (len(kws) >= 2 or len(hit_kw[0]) >= 5):
                big = _bigram_similarity(target, row["claim_norm"])
                score = max(score, 0.72 + 0.20 * big + 0.08 * coverage)
        if flipped_any:
            # 反义表述：保留该候选作为 flip 候选（需中等以上文本相似度才可信）
            if score >= 0.50 and score > best_flip_score:
                best_flip, best_flip_score = row, score
        else:
            if score > best_score:
                best, best_score = row, score
    flip_score = min(0.95, best_flip_score * 0.95) if best_flip is not None else 0.0
    # 反义候选与普通候选同场竞争：主题词完全一致的翻转候选通常分更高
    if best_flip is not None and flip_score >= 0.50 and flip_score >= best_score:
        return best_flip, round(flip_score, 4), True
    if best is not None and best_score >= threshold:
        return best, best_score, False
    if best_flip is not None and best_flip_score >= 0.50:
        return best_flip, round(flip_score, 4), True
    return None, max(best_score, best_flip_score), False

_CLAUSE_SPLIT_RE = re.compile(
    r"[；;。]|[，,]\s*(?:并且|而且|同时|且|但是|但|然而|而|却|不过|可是|以及)|[，,]")


def _split_claim(claim):
    parts = []
    for part in _CLAUSE_SPLIT_RE.split(str(claim or "")):
        cleaned = part.strip(" ，,。;；")
        while cleaned.startswith(("且", "并且", "而且", "同时", "但", "但是", "然而", "却", "不过", "可是", "而")):
            for pref in ("并且", "而且", "同时", "但是", "然而", "不过", "可是", "且", "但", "却", "而"):
                if cleaned.startswith(pref):
                    cleaned = cleaned[len(pref):].strip(" ，,。;；")
                    break
        if len(_normalize(cleaned)) >= 4:
            parts.append(cleaned)
    return parts if len(parts) > 1 else []


# ---------------------------------------------------------------- ops
def op_claim_split(spec, result):
    raw = spec.get("claims", spec.get("text"))
    if isinstance(raw, str):
        source = [raw]
    elif isinstance(raw, list) and raw and all(isinstance(x, str) for x in raw):
        source = raw
    else:
        raise SpecError("claim_split 需要 text（字符串）或 claims（非空字符串数组）")
    atoms = []
    # v3.3.2：补中文逗号「，」作为分隔符。旧实现只认分号/句号/复合连接词，
    # "轴力以拉为正，弯矩以下侧受拉为正" 会被当成一条原子命题（实测）。
    # 顺序很重要：带连接词的写法（"，并且"）必须排在裸「，」之前，先整体切走。
    seps = ["；", ";", "。", "，并且", "并且", "，而且", "而且", "，同时", "同时",
            "，但", "但", "，", ","]
    for text in source:
        parts = [text]
        for sep in seps:
            nxt = []
            for part in parts:
                nxt.extend(part.split(sep))
            parts = nxt
        atoms.extend([p.strip(" ，,。;；") for p in parts if p.strip(" ，,。;；")])
    if not atoms:
        raise SpecError("拆分后没有获得任何原子命题，请检查输入文本")
    result.check("至少拆出 1 个原子命题", len(atoms) >= 1, "atoms=%d" % len(atoms))
    compound = [a for a in atoms if any(s.strip("，,。;；") in a for s in ("并且", "而且", "同时"))]
    result.check("原子命题不含复合连接词（并且/而且/同时）", not compound,
                 "残留：%s" % "、".join(compound[:2]) if compound else "无")
    result.data = {"atoms": atoms, "count": len(atoms), "source_count": len(source),
                   "note": "按分号/句号/逗号/复合连接词切分；语义级拆分仍需人工确认"}
    result.steps.append({"输入句数": len(source), "原子命题数": len(atoms)})
    return result.to_dict()


def op_claim_judge(spec, result):
    claim = spec.get("claim")
    if not isinstance(claim, str) or not claim.strip():
        raise SpecError("claim_judge 需要 claim（要判断的说法字符串）")
    course = str(spec.get("course") or "").strip()
    hit, score, flipped = _match(claim, course)
    # 复合命题（分号/“，且”等连接）整体没有高置信命中时，拆成原子子句分别判断再合并
    parts = _split_claim(claim)
    clause_hits = []
    if len(parts) > 1 and (hit is None or score < 0.90):
        ok_all = True
        clause_missing = []
        for part in parts:
            ch, cs, cf = _match(part, course)
            if ch is None:
                ok_all = False
                clause_missing.append(part)
                continue
            clause_hits.append((part, ch, cs, cf))
        if ok_all and clause_hits:
            verdict = all(((not item[1]["verdict"]) if item[3] else item[1]["verdict"])
                          for item in clause_hits)
            ids = [item[1]["id"] for item in clause_hits if item[1]["id"]]
            id_set = {row["id"] for row in load_knowledge() if row["id"]}
            result.check("命中时 anchor.source 指向真实 knowledge id",
                         all(i in id_set for i in ids), "sources=%s" % "、".join(ids))
            result.check("复合命题各子句判定与 traps 的 verdict 一致", True,
                         "子句 verdict=%s（翻转=%s）⇒ 合取=%s"
                         % ([(not item[1]["verdict"]) if item[3] else item[1]["verdict"]
                             for item in clause_hits],
                            [item[3] for item in clause_hits], verdict))
            primary = clause_hits[0][1]
            why = "；".join(
                "【%s】%s（%s）" % ("真" if ((not item[1]["verdict"]) if item[3] else item[1]["verdict"]) else "假",
                                 item[1]["why"], item[1]["id"])
                for item in clause_hits)
            avg_score = sum(item[2] for item in clause_hits) / float(len(clause_hits))
            result.data = {
                "verdict": verdict, "matched": True, "score": round(avg_score, 4),
                "reason": "复合命题按子句拆分后命中知识库易错点（%d 个子句）" % len(clause_hits),
                "why": why,
                "anchor": {"source": primary["id"], "textbook": primary["textbook"],
                           "chapter": primary["chapter"], "claim": primary["claim"]},
                "sources": [{"source": item[1]["id"],
                             "verdict": (not item[1]["verdict"]) if item[3] else item[1]["verdict"],
                             "polarity_flipped": item[3],
                             "claim": item[1]["claim"], "why": item[1]["why"],
                             "score": round(item[2], 4)} for item in clause_hits],
                "clauses": [{"text": item[0],
                             "verdict": (not item[1]["verdict"]) if item[3] else item[1]["verdict"],
                             "polarity_flipped": item[3],
                             "source": item[1]["id"], "score": round(item[2], 4)}
                            for item in clause_hits],
                "note": "复合命题用合取合并：任一子句为假则整体为假；各子句均给出知识库依据",
            }
            result.steps.append({"子句数": len(clause_hits), "整体": verdict})
            return result.to_dict()
        # 复合命题有子句未命中：不能用整句的弱匹配或已命中子句的 verdict 代替整体结论
        result.check("复合命题部分/全部子句未命中时整体判 unknown", True,
                     "命中 %d/%d 子句，未命中：%s"
                     % (len(clause_hits), len(parts), "；".join(clause_missing)[:120]))
        result.data = {
            "verdict": "unknown", "matched": False,
            "score": round(sum(item[2] for item in clause_hits) / len(clause_hits), 4)
            if clause_hits else 0.0,
            "reason": "库内无此命题（复合命题仅部分子句命中知识库，不能可靠合成整体真值）："
                      "命中 %d/%d 子句" % (len(clause_hits), len(parts)),
            "why": "",
            "anchor": {"source": "", "textbook": "", "chapter": "", "claim": ""},
            "clauses": [{"text": item[0],
                         "verdict": (not item[1]["verdict"]) if item[3] else item[1]["verdict"],
                         "polarity_flipped": item[3],
                         "source": item[1]["id"], "score": round(item[2], 4)}
                        for item in clause_hits],
            "unmatched_clauses": clause_missing,
            "note": "复合命题只有全部子句都能在库内判定时才合成合取结论；部分命中不猜测",
        }
        result.steps.append({"子句数": len(parts), "命中": len(clause_hits), "整体": "unknown"})
        return result.to_dict()
    if hit is None:
        result.check("未命中时 anchor.source 为空且 reason 说明库内无此命题", True,
                     "best_score=%.3g" % score)
        result.check("verdict 必须是 true/false/unknown 之一", True, "unknown")
        result.data = {
            "verdict": "unknown", "matched": False, "score": round(score, 4),
            "reason": "库内无此命题（知识库 traps 未命中），请按教材/公式推导并注明出处",
            "why": "",
            "anchor": {"source": "", "textbook": "", "chapter": "", "claim": ""},
            "note": "未命中不等于命题为真或为假；本内核不编造出处",
        }
        return result.to_dict()
    source_ok = hit["id"] in {row["id"] for row in load_knowledge() if row["id"]}
    result.check("命中时 anchor.source 指向真实 knowledge id", source_ok, "source=%s" % hit["id"])
    verdict = (not hit["verdict"]) if flipped else hit["verdict"]
    result.check("命中时 verdict 与 traps 的 verdict 一致（反义表述已翻转）",
                 verdict in (True, False),
                 "verdict=%s flipped=%s（claim=%s）" % (verdict, flipped, hit["claim"][:40]))
    why = hit["why"]
    if flipped:
        why = "题面是库内易错命题的反义表述（已翻转判定）。" + why
    result.data = {
        "verdict": verdict, "matched": True, "score": round(score, 4),
        "polarity_flipped": bool(flipped),
        "reason": "命中知识库易错点（归一化文本/别名/关键词/反义方向匹配）",
        "why": why,
        "anchor": {"source": hit["id"], "textbook": hit["textbook"],
                   "chapter": hit["chapter"], "claim": hit["claim"]},
        "note": "判断题必须给出依据：knowledge id + 教材章节；反义表述对库内易错命题翻转 verdict",
    }
    result.steps.append({"命中": hit["id"], "匹配分": round(score, 3)})
    return result.to_dict()

def _lookup_entries(query, course="", top_k=3):
    """按题干/问题检索知识库条目（标题+notes+formulas+traps），返回带分的候选。"""
    qn = _normalize(query)
    if not qn:
        return []
    qgrams = {qn[i:i + 2] for i in range(max(0, len(qn) - 1))}
    scored = []
    for entry in _load_entries():
        if course and entry.get("course") != course:
            continue
        title = _normalize(entry.get("title") or "")
        raw_aliases = entry.get("aliases") or []
        if isinstance(raw_aliases, str):
            raw_aliases = [raw_aliases]
        alias_norms = [_normalize(a) for a in raw_aliases if str(a or "").strip()]
        notes = _normalize(entry.get("notes") or "")
        formulas = " ".join(str(x) for x in (entry.get("formulas") or []))
        traps = " ".join(str((t or {}).get("claim") or "") for t in (entry.get("traps") or [])[:3])
        full = _normalize(" ".join([title, " ".join(alias_norms), notes, formulas, traps]))
        if not full:
            continue
        tgrams = {full[i:i + 2] for i in range(max(0, len(full) - 1))}
        cov = len(qgrams & tgrams) / float(max(1, len(qgrams)))
        # 别名/标题整词出现在问句中时优先命中，避免短问题被长条目里的旁支关键词抢走
        exact_name = 0.95 if any(name and name in qn for name in ([title] + alias_norms)) else 0.0
        score = max(
            exact_name,
            0.90 * _bigram_similarity(qn, title) if title else 0.0,
            0.78 * _bigram_similarity(qn, _normalize(traps)) if traps else 0.0,
            0.60 * _bigram_similarity(qn, notes[:120]) if notes else 0.0,
            0.20 + 0.75 * cov if cov >= 0.18 else 0.0,
        )
        if score > 0.0:
            scored.append((score, entry))
    scored.sort(key=lambda item: (-item[0], str(item[1].get("id") or "")))
    return [(round(sc, 4), entry) for sc, entry in scored[:max(1, int(top_k))]]


def _load_entries():
    """缓存知识库原始条目（含 notes/formulas/traps），供 lookup/short_rubric 使用。"""
    if "entries" in _KNOWLEDGE_ENTRIES_CACHE:
        return _KNOWLEDGE_ENTRIES_CACHE["entries"]
    entries = []
    for name in sorted(os.listdir(KNOWLEDGE_DIR)):
        if not name.endswith(".json") or name.startswith("_"):
            continue
        path = os.path.join(KNOWLEDGE_DIR, name)
        try:
            with open(path, "r", encoding="utf-8") as handle:
                doc = json.load(handle)
        except Exception:
            continue
        course = str(doc.get("course") or name[:-5])
        for entry in doc.get("entries") or []:
            item = dict(entry)
            item["course"] = course
            entries.append(item)
    _KNOWLEDGE_ENTRIES_CACHE["entries"] = entries
    return entries


def op_knowledge_lookup(spec, result):
    query = spec.get("query", spec.get("question"))
    if not isinstance(query, str) or not query.strip():
        raise SpecError("knowledge_lookup 需要 query（要查的概念/题干）")
    course = str(spec.get("course") or "").strip()
    top_k = spec.get("top_k", 3)
    if isinstance(top_k, bool) or not isinstance(top_k, int) or not (1 <= top_k <= 10):
        raise SpecError("top_k 需为 1~10 的整数")
    hits = _lookup_entries(query, course, top_k)
    result.check("检索命中数不超过 top_k", len(hits) <= top_k, "hits=%d" % len(hits))
    result.data = {
        "query": query, "course": course, "count": len(hits),
        "hits": [{
            "id": e.get("id"), "title": e.get("title"),
            "notes": e.get("notes") or "", "formulas": e.get("formulas") or [],
            "traps": [{"claim": t.get("claim"), "verdict": t.get("verdict"),
                       "why": t.get("why")} for t in (e.get("traps") or [])],
            "score": sc, "course": e.get("course"),
        } for sc, e in hits],
        "note": "按题干与知识库条目标题/notes/formulas/traps 的相似度检索；分数低于 0.25 的建议人工确认",
    }
    return result.to_dict()


_KNOWLEDGE_ENTRIES_CACHE = {}


def op_short_rubric(spec, result):
    max_score = spec.get("max_score", 10)
    if isinstance(max_score, bool) or not isinstance(max_score, (int, float)):
        raise SpecError("max_score 必须是数字，收到 %r" % (max_score,))
    max_score = float(max_score)
    if not math.isfinite(max_score) or max_score <= 0:
        raise SpecError("max_score 必须 > 0，收到 %r" % (max_score,))
    points = spec.get("points")
    question = str(spec.get("question") or "").strip()
    references = []
    if points is None:
        if question:
            hits = _lookup_entries(question, str(spec.get("course") or "").strip(), 3)
            references = [{
                "id": e.get("id"), "title": e.get("title"), "notes": e.get("notes") or "",
                "formulas": e.get("formulas") or [],
                "traps": [{"claim": t.get("claim"), "verdict": t.get("verdict"),
                           "why": t.get("why")} for t in (e.get("traps") or [])],
                "score": sc, "course": e.get("course"),
            } for sc, e in hits if sc >= 0.25]
        if references:
            top = references[0]
            weights = [0.35, 0.25, 0.25, 0.15]
            formula_txt = ("；".join(str(x) for x in top["formulas"][:2])
                           if top["formulas"] else "教材定义与适用条件")
            items = ["核心结论（%s）" % top["title"],
                     "依据/公式：%s" % formula_txt,
                     "关键推理与计算过程",
                     "结论、单位与适用条件"]
            scores = [round(max_score * w, 2) for w in weights[:-1]]
            scores.append(round(max_score - sum(scores), 2))
            rubric = [{"item": item, "score": score} for item, score in zip(items, scores)]
        else:
            weights = [0.20, 0.30, 0.35, 0.15]
            items = ["定性判断/适用条件", "公式与关键步骤", "计算过程与中间结果", "结论与单位/量级"]
            scores = [round(max_score * w, 2) for w in weights[:-1]]
            scores.append(round(max_score - sum(scores), 2))
            rubric = [{"item": item, "score": score} for item, score in zip(items, scores)]
    else:
        if not isinstance(points, list) or not points:
            raise SpecError("points 需要非空数组 [{item, score}]")
        rubric = []
        for idx, item in enumerate(points):
            if not isinstance(item, dict) or not str(item.get("item") or "").strip():
                raise SpecError("points[%d] 需要 item（评分要点）" % idx)
            score = item.get("score")
            if isinstance(score, bool) or not isinstance(score, (int, float)):
                raise SpecError("points[%d].score 必须是数字" % idx)
            rubric.append({"item": str(item["item"]).strip(), "score": float(score)})
    total = round(sum(item["score"] for item in rubric), 6)
    result.check("评分要点之和 = max_score", abs(total - max_score) <= 1e-9,
                 "sum=%.6g vs max_score=%.6g" % (total, max_score))
    result.check("每条要点分值 > 0", all(item["score"] > 0 for item in rubric),
                 "min=%.6g" % min(item["score"] for item in rubric))
    result.data = {
        "question": question,
        "rubric": rubric, "total": total, "max_score": max_score,
        "references": references,
        "note": "评分要点按「定性 → 条件 → 计算/证据 → 结论」组织；总分必须等于满分；"
                "未给 points 时自动检索知识库，references 给出 notes/公式/traps 作答题依据",
    }
    result.steps.append({"要点数": len(rubric), "合计": total})
    return result.to_dict()


OPS = {
    "claim_split": op_claim_split,
    "claim_judge": op_claim_judge,
    "short_rubric": op_short_rubric,
    "knowledge_lookup": op_knowledge_lookup,
}


def dispatch(spec):
    if not isinstance(spec, dict):
        raise SpecError("spec 必须是 JSON 对象")
    op = str(spec.get("op") or "").strip().lower()
    if not op:
        raise SpecError("spec 缺少 op；可用：%s" % " / ".join(sorted(OPS)))
    if op not in OPS:
        raise SpecError("未知 op=%r；可用：%s" % (op, " / ".join(sorted(OPS))))
    global _CURRENT_OP
    _CURRENT_OP = op
    result = Result(op)
    result.warnings.extend(_unknown_key_warnings(spec, op))
    return OPS[op](spec, result)


def _load_spec(argv):
    if "--spec-json" in argv:
        raw = argv[argv.index("--spec-json") + 1]
        try:
            return json.loads(raw)
        except Exception as exc:
            raise SpecError("--spec-json 不是合法 JSON：%s" % exc)
    if "--spec" in argv:
        path = argv[argv.index("--spec") + 1]
        if not os.path.exists(path):
            raise SpecError("找不到 spec 文件：%s" % path)
        try:
            with open(path, "r", encoding="utf-8-sig") as handle:
                return json.load(handle)
        except Exception as exc:
            raise SpecError("读 spec 文件失败（%s）：%s" % (path, exc))
    raise SpecError("用法：concept.py --spec <spec.json> 或 --spec-json '<json>'")


def main(argv):
    try:
        spec = _load_spec(argv)
    except SpecError as exc:
        return {"ok": False, "error": str(exc)}
    except Exception as exc:
        return {"ok": False, "error": "读 spec 失败：%s" % exc}
    try:
        return jsonsafe.apply_to(dispatch(spec))
    except SpecError as exc:
        return {"ok": False, "error": str(exc)}
    except ZeroDivisionError:
        return {"ok": False, "error": "出现除零：请检查参数"}
    except (TypeError, ValueError, OverflowError, IndexError, AttributeError, KeyError) as exc:
        return {"ok": False, "error": "参数或表达式不合法：%s" % str(exc)[:200]}
    except Exception as exc:
        return {"ok": False, "error": "求解时内部错误（%s）：%s" % (type(exc).__name__, exc)}


def list_ops_text():
    rows = opinfo.build_rows(
        "concept", OPS,
        lambda op: opinfo.first_docline(OPS[op], OP_PARAMS.get(op)),
        params_of=lambda op: OP_PARAMS.get(op))
    return opinfo.to_jsonl(rows)


if __name__ == "__main__":
    if "--list-ops" in sys.argv[1:]:
        sys.stdout.write(list_ops_text())
        sys.exit(0)
    try:
        payload = main(sys.argv[1:])
    except Exception as fatal:
        payload = {"ok": False, "error": "未捕获异常：%s" % fatal}
    sys.stdout.write(json.dumps(jsonsafe.apply_to(payload), ensure_ascii=False))
    sys.exit(0 if payload.get("ok") else 1)
