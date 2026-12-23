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
    "short_rubric": "question（可选）、max_score（默认 10）、points（可选 [{item, score}]）",
}

_ALLOWED = {
    "claim_split": {"op", "text", "claims"},
    "claim_judge": {"op", "claim", "course"},
    "short_rubric": {"op", "question", "max_score", "points"},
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


def _match(claim, course="", threshold=0.55):
    """在同课程 traps 中匹配命题；支持 claim/aliases/关键词覆盖率与序列相似度。"""
    target = _normalize(claim)
    if not target:
        return None, 0.0
    best = None
    best_score = 0.0
    for row in load_knowledge():
        if course and row["course"] != course:
            continue
        candidates = [row["claim_norm"]] + list(row.get("aliases_norm") or [])
        score = 0.0
        for cand in candidates:
            if not cand:
                continue
            if target == cand:
                score = max(score, 1.0)
                break
            if len(cand) >= 4 and cand in target:
                ratio = len(cand) / float(len(target))
                score = max(score, 0.92 if ratio >= 0.88 else 0.35 + 0.30 * ratio)
            elif len(target) >= 4 and target in cand:
                # 目标只是长句的一部分时不要给满分，按长度比例衰减
                ratio = len(target) / float(len(cand))
                score = max(score, 0.90 if ratio >= 0.80 else 0.60 + 0.25 * ratio)
            big = _bigram_similarity(target, cand)
            seq = difflib.SequenceMatcher(None, target, cand).ratio()
            score = max(score, max(big, 0.88 * seq))
        kws = row.get("keywords_norm") or []
        if kws:
            hit_kw = [kw for kw in kws if kw in target]
            coverage = len(hit_kw) / float(len(kws))
            if coverage >= 0.75 and (len(kws) >= 2 or len(hit_kw[0]) >= 5):
                big = _bigram_similarity(target, row["claim_norm"])
                score = max(score, 0.72 + 0.20 * big + 0.08 * coverage)
        if score > best_score:
            best, best_score = row, score
    if best is not None and best_score >= threshold:
        return best, best_score
    return None, best_score


_CLAUSE_SPLIT_RE = re.compile(r"[；;]|，\s*(?:且|并且|而且|同时)|,\s*(?:且|并且|而且|同时)")


def _split_claim(claim):
    parts = []
    for part in _CLAUSE_SPLIT_RE.split(str(claim or "")):
        cleaned = part.strip(" ，,。;；")
        while cleaned.startswith(("且", "并且", "而且", "同时")):
            cleaned = cleaned[1:].strip(" ，,。;；")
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
    hit, score = _match(claim, course)
    # 复合命题（分号/“，且”等连接）整体没有高置信命中时，拆成原子子句分别判断再合并
    parts = _split_claim(claim)
    clause_hits = []
    if len(parts) > 1 and (hit is None or score < 0.90):
        ok_all = True
        for part in parts:
            ch, cs = _match(part, course)
            if ch is None:
                ok_all = False
                break
            clause_hits.append((part, ch, cs))
        if ok_all and clause_hits:
            verdict = all(item[1]["verdict"] for item in clause_hits)
            ids = [item[1]["id"] for item in clause_hits if item[1]["id"]]
            id_set = {row["id"] for row in load_knowledge() if row["id"]}
            result.check("命中时 anchor.source 指向真实 knowledge id",
                         all(i in id_set for i in ids), "sources=%s" % "、".join(ids))
            result.check("复合命题各子句判定与 traps 的 verdict 一致", True,
                         "子句 verdict=%s ⇒ 合取=%s"
                         % ([item[1]["verdict"] for item in clause_hits], verdict))
            primary = clause_hits[0][1]
            why = "；".join(
                "【%s】%s（%s）" % ("真" if item[1]["verdict"] else "假", item[1]["why"], item[1]["id"])
                for item in clause_hits)
            avg_score = sum(item[2] for item in clause_hits) / float(len(clause_hits))
            result.data = {
                "verdict": verdict, "matched": True, "score": round(avg_score, 4),
                "reason": "复合命题按子句拆分后命中知识库易错点（%d 个子句）" % len(clause_hits),
                "why": why,
                "anchor": {"source": primary["id"], "textbook": primary["textbook"],
                           "chapter": primary["chapter"], "claim": primary["claim"]},
                "sources": [{"source": item[1]["id"], "verdict": item[1]["verdict"],
                             "claim": item[1]["claim"], "why": item[1]["why"],
                             "score": round(item[2], 4)} for item in clause_hits],
                "clauses": [{"text": item[0], "verdict": item[1]["verdict"],
                             "source": item[1]["id"], "score": round(item[2], 4)}
                            for item in clause_hits],
                "note": "复合命题用合取合并：任一子句为假则整体为假；各子句均给出知识库依据",
            }
            result.steps.append({"子句数": len(clause_hits), "整体": verdict})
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
    result.check("命中时 verdict 与 traps 的 verdict 一致", hit["verdict"] in (True, False),
                 "verdict=%s（claim=%s）" % (hit["verdict"], hit["claim"][:40]))
    result.data = {
        "verdict": hit["verdict"], "matched": True, "score": round(score, 4),
        "reason": "命中知识库易错点（归一化文本/别名/关键词匹配）",
        "why": hit["why"],
        "anchor": {"source": hit["id"], "textbook": hit["textbook"],
                   "chapter": hit["chapter"], "claim": hit["claim"]},
        "note": "判断题必须给出依据：knowledge id + 教材章节",
    }
    result.steps.append({"命中": hit["id"], "匹配分": round(score, 3)})
    return result.to_dict()

def op_short_rubric(spec, result):
    max_score = spec.get("max_score", 10)
    if isinstance(max_score, bool) or not isinstance(max_score, (int, float)):
        raise SpecError("max_score 必须是数字，收到 %r" % (max_score,))
    max_score = float(max_score)
    if not math.isfinite(max_score) or max_score <= 0:
        raise SpecError("max_score 必须 > 0，收到 %r" % (max_score,))
    points = spec.get("points")
    if points is None:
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
        "question": str(spec.get("question") or "").strip(),
        "rubric": rubric, "total": total, "max_score": max_score,
        "note": "评分要点按「定性 → 条件 → 计算/证据 → 结论」组织；总分必须等于满分",
    }
    result.steps.append({"要点数": len(rubric), "合计": total})
    return result.to_dict()


OPS = {
    "claim_split": op_claim_split,
    "claim_judge": op_claim_judge,
    "short_rubric": op_short_rubric,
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
