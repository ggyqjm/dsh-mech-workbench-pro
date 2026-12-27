# -*- coding: utf-8 -*-
"""概念题通道（concept.py）用例：≥20 例，判断题命中/未命中、拆分、评分要点。

跑法：python test/concept_cases.py
期望：全部 PASS，退出码 0。
"""
import json
import os
import subprocess
import sys
import tempfile

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.dirname(HERE)
PY = sys.executable
SCRIPT = os.path.join(PLUGIN, "scripts", "concept.py")
TMP = tempfile.mkdtemp(prefix="concept-cases-")
SPEC_PATH = os.path.join(TMP, "spec.json")

CHECKS = 0
FAILURES = []


def check(name, ok, note=""):
    global CHECKS
    CHECKS += 1
    if not ok:
        FAILURES.append(name)
    print("%-4s %-58s %s" % ("PASS" if ok else "FAIL", name, str(note)[:110]))


def run(spec):
    with open(SPEC_PATH, "w", encoding="utf-8") as fh:
        json.dump(spec, fh, ensure_ascii=False)
    proc = subprocess.run([PY, "-X", "utf8", SCRIPT, "--spec", SPEC_PATH],
                          cwd=PLUGIN, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=120)
    text = ((proc.stdout or "") + (proc.stderr or "")).strip()
    try:
        return json.loads(text.splitlines()[-1])
    except Exception:
        return {"ok": False, "error": "stdout 不是 JSON：%r" % text[:200]}


def has_warning(value, key):
    return any(key in item for item in (value.get("warnings") or []))


# ---------------------------------------------------------------- list-ops
proc = subprocess.run([PY, "-X", "utf8", SCRIPT, "--list-ops"],
                      cwd=PLUGIN, capture_output=True, text=True,
                      encoding="utf-8", errors="replace", timeout=120)
lines = [x for x in (proc.stdout or "").splitlines() if x.strip()]
ops = []
for line in lines:
    try:
        ops.append(json.loads(line)["op"])
    except Exception:
        pass
check("--list-ops 恰好 4 个 op", sorted(ops) == ["claim_judge", "claim_split", "knowledge_lookup", "short_rubric"],
      "ops=%s" % ops)

# ---------------------------------------------------------------- claim_judge 命中（false）
v = run({"op": "claim_judge", "claim": "AM 调制效率最高可达 100%", "course": "comm"})
check("判断题：库内 false 命题命中 → verdict=false + why + anchor",
      v.get("ok") is True and v["data"]["verdict"] is False and v["data"]["matched"] is True
      and v["data"]["why"] and v["data"]["anchor"]["source"].startswith("comm."),
      "source=%s verdict=%s" % (v["data"]["anchor"]["source"], v["data"]["verdict"]))

v = run({"op": "claim_judge", "claim": "RAM 断电后数据不丢失"})
check("判断题：跨课程（mcu）false 命题命中", 
      v.get("ok") is True and v["data"]["verdict"] is False
      and v["data"]["anchor"]["source"].startswith("mcu."),
      "source=%s" % v["data"]["anchor"]["source"])

# ---------------------------------------------------------------- claim_judge 命中（true）
v = run({"op": "claim_judge", "claim": "SPI 模式与从机必须匹配"})
check("判断题：库内 true 命题命中 → verdict=true",
      v.get("ok") is True and v["data"]["verdict"] is True,
      "verdict=%s" % v["data"]["verdict"])

# ---------------------------------------------------------------- 部分文本匹配
v = run({"op": "claim_judge", "claim": "单片机中断服务程序可以随意嵌套"})
check("判断题：部分文本（包含关系）也能命中",
      v.get("ok") is True and v["data"]["matched"] is True
      and v["data"]["verdict"] is False,
      "score=%s source=%s" % (v["data"]["score"], v["data"]["anchor"]["source"]))

# ---------------------------------------------------------------- 未命中
v = run({"op": "claim_judge", "claim": "量子计算机可以瞬间破解所有分组密码"})
check("判断题：库外命题 → verdict=unknown",
      v.get("ok") is True and v["data"]["verdict"] == "unknown"
      and v["data"]["matched"] is False,
      "reason=%s" % v["data"]["reason"][:40])
check("判断题：未命中时 reason 含『库内无此命题』",
      "库内无此命题" in str(v["data"]["reason"]), v["data"]["reason"][:50])
check("判断题：未命中时 anchor.source 必须为空（不许编出处）",
      v["data"]["anchor"]["source"] == "" and v["data"]["anchor"]["textbook"] == "",
      "anchor=%s" % json.dumps(v["data"]["anchor"], ensure_ascii=False)[:60])
check("判断题：未命中时 checks 全绿（不判失败，只标 unknown）",
      all(item["pass"] for item in v.get("checks") or []),
      "checks=%d" % len(v.get("checks") or []))

# 限定课程导致未命中
v = run({"op": "claim_judge", "claim": "AM 调制效率最高可达 100%", "course": "mcu"})
check("判断题：course 限定后跨课程命题视为未命中",
      v.get("ok") is True and v["data"]["verdict"] == "unknown",
      "course=mcu verdict=%s" % v["data"]["verdict"])

# 错误输入
v = run({"op": "claim_judge"})
check("判断题：缺 claim 给可读错误",
      v.get("ok") is False and "claim" in str(v.get("error")), str(v.get("error"))[:70])

v = run({"op": "claim_judge", "claim": "   "})
check("判断题：空白 claim 给可读错误",
      v.get("ok") is False and "claim" in str(v.get("error")), str(v.get("error"))[:70])

# ---------------------------------------------------------------- claim_split
v = run({"op": "claim_split", "text": "正弦稳态电路可以用相量法分析，并且功率分为有功和无功。它满足KCL。"})
check("拆分：复合陈述 → 3 个原子命题",
      v.get("ok") is True and v["data"]["count"] == 3,
      "atoms=%s" % json.dumps(v["data"]["atoms"], ensure_ascii=False)[:80])
check("拆分：原子命题不含『并且』", not any("并且" in a for a in v["data"]["atoms"]),
      "atoms=%s" % v["data"]["atoms"])

v = run({"op": "claim_split", "text": "基尔霍夫电流定律对任一节点成立"})
check("拆分：单一陈述 → 1 个原子命题",
      v.get("ok") is True and v["data"]["count"] == 1, "count=%s" % v["data"]["count"])

v = run({"op": "claim_split", "claims": ["电压参考方向是人为选定的", "功率因数等于 cosφ"]})
check("拆分：数组输入 → 2 个原子命题",
      v.get("ok") is True and v["data"]["count"] == 2, "count=%s" % v["data"]["count"])

v = run({"op": "claim_split", "text": "  ，。 "})
check("拆分：空内容给可读错误",
      v.get("ok") is False and "原子命题" in str(v.get("error")), str(v.get("error"))[:70])

v = run({"op": "claim_split"})
check("拆分：缺 text/claims 给可读错误",
      v.get("ok") is False and "text" in str(v.get("error")), str(v.get("error"))[:70])

# ---------------------------------------------------------------- short_rubric
v = run({"op": "short_rubric", "max_score": 10})
check("评分要点：默认 4 条且总分 = 10",
      v.get("ok") is True and abs(v["data"]["total"] - 10) < 1e-9
      and len(v["data"]["rubric"]) == 4,
      "total=%s" % v["data"]["total"])

v = run({"op": "short_rubric", "max_score": 6.5})
check("评分要点：小数满分也能精确求和",
      v.get("ok") is True and abs(v["data"]["total"] - 6.5) < 1e-9,
      "total=%s" % v["data"]["total"])

v = run({"op": "short_rubric", "max_score": 10,
         "points": [{"item": "定性", "score": 2}, {"item": "公式", "score": 3},
                    {"item": "计算", "score": 4}, {"item": "结论", "score": 1}]})
check("评分要点：自填要点总分相等 → 全绿",
      v.get("ok") is True and all(item["pass"] for item in v.get("checks") or []),
      "total=%s" % v["data"]["total"])

v = run({"op": "short_rubric", "max_score": 10,
         "points": [{"item": "定性", "score": 2}, {"item": "公式", "score": 3}]})
check("评分要点：总分不等 → 红 check + warning（不静默）",
      v.get("ok") is True
      and any(not item["pass"] for item in v.get("checks") or [])
      and has_warning(v, "复核未通过"),
      "total=%s warnings=%s" % (v["data"]["total"], str(v.get("warnings"))[:50]))

v = run({"op": "short_rubric", "max_score": 10,
         "points": [{"item": "定性", "score": 0}]})
check("评分要点：分值为 0 → 红 check",
      v.get("ok") is True and any(not item["pass"] for item in v.get("checks") or []),
      "min=%s" % min(item["score"] for item in v["data"]["rubric"]))

v = run({"op": "short_rubric", "max_score": 0})
check("评分要点：max_score=0 给可读错误",
      v.get("ok") is False and "max_score" in str(v.get("error")), str(v.get("error"))[:70])

v = run({"op": "short_rubric", "max_score": 10, "points": [{"item": "", "score": 1}]})
check("评分要点：空要点给可读错误",
      v.get("ok") is False and "item" in str(v.get("error")), str(v.get("error"))[:70])

# ---------------------------------------------------------------- 未知键
v = run({"op": "claim_judge", "claim": "SPI 模式与从机必须匹配", "bogus_key": 123})
check("未知参数键写 warning（不改变结果）",
      v.get("ok") is True and has_warning(v, "未知参数"),
      str(v.get("warnings"))[:70])

# ---------------------------------------------------------------- 出处一致性
v = run({"op": "claim_judge", "claim": "AM 调制效率最高可达 100%", "course": "comm"})
check("命中的 anchor.source 是真实 knowledge id（含课程前缀与 3 段以上）",
      v["data"]["anchor"]["source"].count(".") >= 2
      and v["data"]["anchor"]["source"].split(".")[0] == "comm",
      v["data"]["anchor"]["source"])

# ---------------------------------------------------------------- example_spec 原样回放
proc = subprocess.run([PY, "-X", "utf8", SCRIPT, "--list-ops"],
                      cwd=PLUGIN, capture_output=True, text=True,
                      encoding="utf-8", errors="replace", timeout=120)
rows = []
for line in (proc.stdout or "").splitlines():
    try:
        rows.append(json.loads(line))
    except Exception:
        pass
replayed = 0
replay_bad = []
for row in rows:
    spec = row.get("example_spec")
    if not isinstance(spec, dict):
        replay_bad.append("%s：example_spec 为空" % row.get("op"))
        continue
    value = run(spec)
    if value.get("ok") is True and value.get("op") == spec.get("op"):
        replayed += 1
    else:
        replay_bad.append("%s：回放失败（%s）" % (row.get("op"), str(value.get("error"))[:50]))
check("--list-ops 的 example_spec 原样回放（4 个 op 全部跑通）",
      replayed == 4 and not replay_bad,
      "回放 %d/4；%s" % (replayed, "；".join(replay_bad)[:70]))

print("=" * 78)
print("共 %d 项检查，%d 项失败（概念题通道）" % (CHECKS, len(FAILURES)))
if FAILURES:
    for name in FAILURES:
        print("  - " + name)
sys.exit(1 if FAILURES else 0)
