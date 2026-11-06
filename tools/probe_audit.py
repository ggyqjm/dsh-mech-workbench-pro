# -*- coding: utf-8 -*-
"""probe_audit（P0）：按开工单 §2 判据逐条审计 probe，现状盘点只读不改条目。

【判据来源】
* 开工单 §2 的 P1–P6（机器可判的合格判据，逐条实现，见 CODES）；
* 主管 2026-11-01 口谕的六个运营口径，全部落成显式分类：
  同义反复（H_SPEC_COPIED）、只复述 title（H_CAP_ECHOES_TITLE）、
  无 op 绑定（S_NO_OP_BINDING）、op_regression 无算式（S_REGRESSION_CLASS，
  §2 P1 明文：note/source 含「op 覆盖网/回归/smoke/实测 spec」不计入）、
  断言太弱（S_ZERO_EXPECT / S_TOLERANCE_WEAK / S_NO_NUMERIC_ASSERT）、
  跳过不报（本工具行为准则：todo/异常/无法实跑一律列出，绝不静默）；
* 主管 2026-11-01 复验追加（对抗集 my_adv.py 找出的两处漏报）：
  handcheck 必须含独立算式（S_HANDCHECK_NO_EXPR：须有 = 和数字；§2 P2 的
  「<8 字符 / 含略·同上·TODO」子规则一并实现）；§2 的 expected 字典同样要
  有至少 1 个数值锚点（bool 不算），否则 S_NO_NUMERIC_ASSERT。

【主管裁决记录（2026-11-01，probe_audit 的行为边界）】
* viz_figure preset 是可执行目标：run_payload 认识 scripts/figure.py
  （figure.render 进程内，与 `figure.py --spec` 同入口），绑定宇宙 =
  308 op + 21 个 preset；不开「出图证据」豁免类，个别不可判分的 preset
  只许单条点名给理由。
* 迁移债边界：存量 probe 冻结至迁移批（P10 后，验收=逐课 100% §2 + F_* 归零
  + P6 全 pass）；S_SOURCE_EMPTY / S_NO_CITATION / S_NO_NUMERIC_ASSERT 属
  实质缺陷，必须随所属课的 P 批修完，不许推给迁移批——报告按此三组分组。

【双格式】
* legacy（course_matrix.json 现行 389 条）：op / probe(spec) / expect[] /
  expect_error / expect_warning / source(str) / kind(textbook|knowledge|smoke|edge)
  / knowledge[]（绑定点）；
* §2 目标格式（P1+ 批要写的）：id / course / point / kind(textbook_example|exam|
  derivation|design_task) / source{textbook,chapter,page,note} / spec / expected /
  tolerance / handcheck / evidence。
  两种格式都归一到内部形状后过同一套判据；§2 必填字段缺失单独记 F_*（格式迁移债）。

【P6 实跑口径】与 tools/coverage.mjs 完全一致（valueAt 点号路径含 [i] 下标 /
rel=|a−e|≤rel·(|e| or 1) / abs / equals 去空白字符串比较 / expect_error 必须
ok=false 且 error 含关键词 / expect_warning 必须 ok=true 且 warnings 含关键词），
跑法走 golden_lib 的进程内通道（dispatch → jsonsafe，与 CLI --spec stdout 同管线）；
期望报错的 probe 镜像内核 main() 的兜底：异常 → {"ok": false, "error": str(exc)}。

【§2 格式的 expected/evidence 约定】evidence = op 输出里被断言子树的点号路径前缀，
expected 的每个键 = 该前缀下的相对路径，值按 tolerance 作相对误差判定
（|a−e|/max(|e|,1) ≤ tolerance）。P1+ 批写 §2 probe 时按此契约。

【输出】逐类计数 + id 清单（--json 给全量明细）。退出码恒 0——现状盘点是报告
不是门禁；门禁行为由 test/cases/probe_cases.py 承担（3 条人造坏 probe 必须全被
标记 + 1 条合法 §2 probe 必须零违规）。
"""
import glob
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(PLUGIN, "scripts"))

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

from golden_lib import kernels  # noqa: E402  进程内运行器复用（含 15 内核加载）

MATRIX_PATH = os.path.join(PLUGIN, "tools", "course_matrix.json")
PROBES_V2_DIR = os.path.join(PLUGIN, "tools", "probes_v2")
KNOWLEDGE_GLOB = os.path.join(PLUGIN, "assets", "knowledge", "**", "*.json")

# §2 目标格式的 kind 白名单与必填字段
KIND_WHITELIST = {"textbook_example", "exam", "derivation", "design_task"}
LEGACY_KINDS = {"textbook", "knowledge", "smoke", "edge"}
S2_REQUIRED = ["id", "course", "point", "kind", "source", "spec", "expected",
               "tolerance", "handcheck", "evidence"]

# 引用标识（与 coverage.mjs 的 CITATION 同源）：教材《书名》/章/例题/习题、
# datasheet/手册/规范、带年份文献。没有它，真题证据不成立（§2 P1 精神）。
CITATION = re.compile(
    r"《[^》]+》|第\s*[0-9一二三四五六七八九十]+\s*章|(?:例|习题)\s*[0-9一二三四五六七八九十]"
    r"|data\s*sheet|datasheet|手册|规范|specification|\b(?:19|20)\d{2}\b", re.IGNORECASE)

# §2 P1：note/source 含这些词 = 回归类，不计入真题/合格分子
REGRESSION_WORDS = ("op 覆盖网", "回归", "smoke", "实测 spec", "merged_specs", "强化测试")

WEAK_TOLERANCE = 2e-2   # §5：容差 > 2e-2 必须逐条给理由，现行格式无 note 字段 → 一律算无理由


def _norm(text):
    return re.sub(r"\s+", "", str(text or "")).lower()


def _js_str(value):
    """JS String() 语义（coverage.mjs 的 equals 比较建立在其上）：None→"null"、
    True→"true"、False→"false"，其余 str()。"""
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    return str(value)


def load_registry():
    """308 个注册 op（kernel:op，含别名）——无 op 绑定判据的分母。"""
    registry = set()
    for kernel, module in kernels().items():
        for op in getattr(module, "OPS", {}):
            registry.add("%s:%s" % (kernel, op))
    return registry


def load_knowledge():
    """全部知识条目：id -> {status, title}（P3 判据 + 复述嫌疑的 title 来源）。"""
    table = {}
    for path in sorted(glob.glob(KNOWLEDGE_GLOB, recursive=True)):
        try:
            with open(path, encoding="utf-8") as handle:
                doc = json.load(handle)
        except Exception:
            continue
        items = doc.get("entries") if isinstance(doc, dict) else doc
        if not isinstance(items, list):
            continue
        for entry in items:
            if isinstance(entry, dict) and entry.get("id"):
                table[entry["id"]] = {"status": entry.get("status"),
                                      "title": str(entry.get("title") or "")}
    return table


def load_probes_v2():
    """§2 probe 注册表：tools/probes_v2/<course>.json → [{...§2 字段...}]。

    P1 起新写的 probe 全部放这里（§2 全字段 + 手算 handcheck）；存量
    course_matrix probe 冻结至迁移批。审计与 coverage 分数互不影响。
    """
    out = []
    if not os.path.isdir(PROBES_V2_DIR):
        return out
    for path in sorted(glob.glob(os.path.join(PROBES_V2_DIR, "*.json"))):
        try:
            with open(path, encoding="utf-8") as handle:
                doc = json.load(handle)
        except Exception as exc:
            print("!! probes_v2 %s 解析失败: %s" % (os.path.basename(path), exc))
            continue
        course = str(doc.get("course") or os.path.basename(path)[:-5])
        for entry in doc.get("probes") or []:
            item = dict(entry)
            item.setdefault("course", course)
            out.append(item)
    return out


def supported_by_course(knowledge_files_dir=None):
    """每门课的 supported 知识点数（rf 合并 rf_ic + hf_circuit，coverage 同款）。"""
    counts = {}
    for path in sorted(glob.glob(KNOWLEDGE_GLOB, recursive=True)):
        base = os.path.basename(path)[:-5]
        try:
            with open(path, encoding="utf-8") as handle:
                doc = json.load(handle)
        except Exception:
            continue
        entries = doc.get("entries") if isinstance(doc, dict) else doc
        if not isinstance(entries, list):
            continue
        course = doc.get("course") if isinstance(doc, dict) else None
        course = course or base
        counts.setdefault(course, 0)
        counts.setdefault(base, 0)
        n = sum(1 for e in entries if isinstance(e, dict) and e.get("status") == "supported")
        counts[course] += n
        # CR-4（d）：course == base 时只累加一次；否则同一文件会被计两遍，
        # coverage.mjs 的 supported 分母没有这个翻倍（单一事实源）。
        if base != course:
            counts[base] += n
    return counts


def load_matrix():
    with open(MATRIX_PATH, encoding="utf-8") as handle:
        return json.load(handle)


_EXAMPLES = None


def _examples_cache():
    """op_examples.json 单次加载（同义反复嫌疑判据用）。"""
    global _EXAMPLES
    if _EXAMPLES is None:
        try:
            with open(os.path.join(PLUGIN, "scripts", "op_examples.json"), encoding="utf-8") as handle:
                _EXAMPLES = json.load(handle)
        except Exception:
            _EXAMPLES = {}
    return _EXAMPLES


# --------------------------------------------------------------------------
# P6 实跑：valueAt / near / equals 与 coverage.mjs 同口径
# --------------------------------------------------------------------------
def value_at(root, path):
    tokens = []
    for part in str(path).split("."):
        if not part:
            continue
        base = re.sub(r"\[\d+\]", "", part)
        if base:
            tokens.append(base)
        for hit in re.finditer(r"\[(\d+)\]", part):
            tokens.append(int(hit.group(1)))
    cur = root
    for token in tokens:
        if cur is None:
            return None
        if isinstance(token, int):
            if isinstance(cur, list):
                cur = cur[token] if 0 <= token < len(cur) else None
            elif isinstance(cur, dict):
                cur = cur.get(str(token))
            else:
                return None
            continue
        if isinstance(cur, dict):
            if token in cur:
                cur = cur[token]
            else:
                cur = cur.get(token)   # 数字字符串键兜底（voltages.2 类）
                if cur is None:
                    return None
        elif isinstance(cur, list) and token.isdigit():
            index = int(token)
            cur = cur[index] if 0 <= index < len(cur) else None
        else:
            return None
    return cur


def near(actual, item):
    """rel/abs 比对，语义与 coverage.mjs 的 near() 逐行对齐（含 JS 边角：
    rel/abs 键存在但值为 null → 容差按 0，即要求精确相等）。"""
    target = item.get("value")
    value = actual.get("value") if isinstance(actual, dict) else actual
    try:
        value = float(value)
        target = float(target)
    except (TypeError, ValueError):
        return False
    if value != value or target != target:   # NaN
        return False
    if abs(value) == float("inf") or abs(target) == float("inf"):
        return False
    if "rel" in item:
        tol = abs(float(item["rel"] or 0) * (abs(target) or 1.0))
    elif "abs" in item:
        tol = abs(float(item["abs"])) if item["abs"] is not None else 0.0
    else:
        tol = 1e-9
    return abs(value - target) <= tol


def equals_ok(actual, want):
    """与 coverage.mjs 同口径：JS String() 语义去空白比较（None→"null"）。"""
    return _norm(_js_str(actual)) == _norm(_js_str(want)) if want is not None else False


_VIZ_PRESETS = None


def viz_preset_names():
    """figure 工具的 preset 名单（presets.PRESETS）——viz_figure:* 的绑定宇宙。"""
    global _VIZ_PRESETS
    if _VIZ_PRESETS is None:
        import presets
        _VIZ_PRESETS = set(presets.PRESETS)
    return _VIZ_PRESETS


def run_payload(entry):
    """进程内跑一条 probe，返回与 CLI stdout 同管线的 payload。

    期望报错的 probe 镜像内核 main() 的兜底：异常 → {"ok": False, "error": str(exc)}。
    viz_figure:*（出图 probe）走 figure.render()——与 `python scripts/figure.py --spec`
    同一入口（主管 2026-11-01 裁决：preset 是可执行目标，纳入 P6，不开豁免类）。
    """
    spec = entry.get("probe") if "probe" in entry else entry.get("spec") or {}
    spec = dict(spec or {})
    op_full = str(entry.get("op") or "")
    kernel_name = op_full.split(":")[0]
    if kernel_name == "viz_figure":
        import figure
        from jsonsafe import apply_to
        if not str(spec.get("preset") or "") and ":" in op_full:
            spec["preset"] = op_full.split(":", 1)[1]
        try:
            return apply_to(figure.render(spec)), ""
        except Exception as exc:   # 镜像 figure.main() 兜底
            return {"ok": False, "error": str(exc)}, ""
    module = kernels().get(kernel_name)
    if module is None and "op" in spec:
        # §2 格式可能只有 spec.op（无 op 前缀字段）——按 spec.op 找内核
        for name, mod in kernels().items():
            if spec.get("op") in getattr(mod, "OPS", {}):
                module, kernel_name = mod, name
                break
    if module is None:
        return None, "无 op 绑定：%r 不在注册表" % op_full
    if not str(spec.get("op") or ""):
        spec["op"] = op_full.split(":")[-1]
    try:
        from jsonsafe import apply_to
        return apply_to(module.dispatch(spec)), ""
    except Exception as exc:   # 镜像 main() 兜底：可读错误进 error，ok=false
        return {"ok": False, "error": str(exc)}, ""


# --------------------------------------------------------------------------
# 单条审计：返回违规列表 [(code, detail)]
# --------------------------------------------------------------------------
def audit_probe(entry, registry, knowledge, dup_index=None, course_id="", index=0):
    violations = []
    pid = str(entry.get("id") or ("%s#%03d" % (course_id, index)))
    kind = str(entry.get("kind") or "")
    source = entry.get("source")
    source_text = ""
    if isinstance(source, dict):
        source_text = " ".join(str(source.get(k) or "") for k in
                               ("textbook", "chapter", "note", "page"))
    else:
        source_text = str(source or "")
    cap = str(entry.get("cap") or "")
    searchable = source_text + " " + cap

    # ---- §2 格式层（迁移债：legacy 格式必然缺，如实计数） ----
    for field in S2_REQUIRED:
        if entry.get(field) in (None, "", [], {}):
            violations.append(("F_MISS_" + field.upper(), "缺 §2 必填字段 %s" % field))
    if kind not in KIND_WHITELIST:
        violations.append(("F_KIND_NOT_IN_WHITELIST",
                           "kind=%r 不在 §2 白名单 %s" % (kind, sorted(KIND_WHITELIST))))
    if not isinstance(source, dict):
        violations.append(("F_SOURCE_NOT_OBJECT", "source 是 %s，§2 要求对象" %
                           type(source).__name__))

    # ---- S 无 op 绑定（op 注册表 + viz_figure preset 绑定宇宙，主管裁决不开豁免类） ----
    op_full = str(entry.get("op") or "")
    spec = entry.get("probe") if "probe" in entry else entry.get("spec") or {}
    spec_op = str((spec or {}).get("op") or "")
    bound = op_full in registry
    if not bound and op_full.startswith("viz_figure:"):
        bound = op_full.split(":", 1)[1] in viz_preset_names()
    if not bound and spec_op:
        bound = any(spec_op in getattr(m, "OPS", {}) for m in kernels().values())
    if not op_full and not spec_op:
        violations.append(("S_NO_OP_BINDING", "op 与 spec.op 均缺失"))
    elif not bound:
        violations.append(("S_NO_OP_BINDING", "op=%r 不在注册表" % (op_full or spec_op)))

    # ---- S 回归类（P1：不计入分子）——每条至多记一次，理由合并 ----
    regression_reasons = []
    if kind == "op_regression":
        regression_reasons.append("kind=op_regression（§6.2 要求为 0）")
    if kind == "smoke":
        regression_reasons.append("kind=smoke")
    hit_words = [w for w in REGRESSION_WORDS if w in searchable]
    if hit_words:
        regression_reasons.append("cap/source 含「%s」" % "、".join(hit_words[:3]))
    if regression_reasons:
        violations.append(("S_REGRESSION_CLASS",
                           "回归类：%s —— P1 不计入真题/合格分子" % "；".join(regression_reasons)))

    # ---- P1 source ----
    if not source_text.strip():
        violations.append(("S_SOURCE_EMPTY", "source 为空（P1：不计入）"))
    elif entry.get("kind") in ("textbook", "textbook_example", "exam") \
            and not CITATION.search(searchable):
        violations.append(("S_NO_CITATION", "教材/真题类无引用标识（不计入真题分子）"))

    # ---- P3 知识点存在且 supported ----
    points = entry.get("knowledge") or ([entry["point"]] if entry.get("point") else [])
    if entry.get("kind") == "knowledge" and not points:
        violations.append(("S_KNOWLEDGE_MISSING_MAPPING",
                           "kind=knowledge 但缺 knowledge 映射（coverage 同款）"))
    for point in points:
        info = knowledge.get(str(point))
        if info is None:
            violations.append(("S_POINT_NOT_SUPPORTED", "绑定点 %r 不在知识库" % point))
        elif info["status"] != "supported":
            violations.append(("S_POINT_NOT_SUPPORTED",
                               "绑定点 %s status=%r" % (point, info["status"])))

    # ---- 断言强度（P2'/§5） ----
    expect = entry.get("expect") or []
    has_edge = entry.get("expect_error") is not None or entry.get("expect_warning") is not None
    # 符号 ops 的实质锚点：exact[i] 的 equals 断言可手推验证，视同数值锚点的姊妹规则；
    # 纯 op 名回显（如 {"path":"op","equals":"apart"}）不算，仍记 S_NO_NUMERIC_ASSERT
    has_exact_anchor = any(
        isinstance(item, dict) and str(item.get("path") or "").startswith("exact")
        and item.get("equals") is not None
        for item in expect)
    s2_expected = entry.get("expected")
    if entry.get("todo"):
        violations.append(("S_TODO", "todo（能力未实现）——跳过不报为零容忍"))
    if not expect and not has_edge and not s2_expected:
        violations.append(("S_ZERO_EXPECT", "expect/expected 为空且无边界断言"))
    for item in expect:
        if not isinstance(item, dict):
            continue
        for key in ("rel", "abs"):
            if item.get(key) is not None and abs(float(item[key])) > WEAK_TOLERANCE:
                violations.append(("S_TOLERANCE_WEAK",
                                   "%s=%s 超过 2e-2 且现行格式无理由字段" % (key, item[key])))
    if isinstance(entry.get("tolerance"), (int, float)) \
            and abs(float(entry["tolerance"])) > WEAK_TOLERANCE:
        violations.append(("S_TOLERANCE_WEAK",
                           "tolerance=%s 超过 2e-2（§5 要逐条理由，note=%r）"
                           % (entry["tolerance"], (source or {}).get("note") if isinstance(source, dict) else "")))
    numeric = [item for item in expect if isinstance(item, dict) and "value" in item]
    if expect and not numeric and not has_edge and not has_exact_anchor:
        violations.append(("S_NO_NUMERIC_ASSERT",
                           "断言全是 op 名回显/equals，无数值或 exact 符号锚点"))
    if s2_expected and not isinstance(s2_expected, dict):
        violations.append(("S_ZERO_EXPECT", "expected 不是对象"))
    # 主管 2026-11-01 必修 1：§2 的 expected 字典也要有数值锚点——
    # 否则新写的 §2 probe 可以 {"2": "5"} 全字符串而全绿（对抗集实测漏报）
    if isinstance(s2_expected, dict) and s2_expected:
        numeric_s2 = [v for v in s2_expected.values()
                      if isinstance(v, (int, float)) and not isinstance(v, bool)]
        if not numeric_s2:
            violations.append(("S_NO_NUMERIC_ASSERT",
                               "§2 expected 全为非数值（字符串/布尔），无数值锚点"))

    # ---- handcheck 算式启发（主管 2026-11-01 必修 2；§2 P2 子规则一并实现） ----
    handcheck = entry.get("handcheck")
    if isinstance(handcheck, str) and handcheck.strip():
        text = handcheck.strip()
        reasons = []
        if len(text) < 8:
            reasons.append("少于 8 字符")
        if any(word in text for word in ("略", "同上", "TODO")):
            reasons.append("含「略/同上/TODO」")
        if "=" not in text or not re.search(r"\d", text):
            reasons.append("无算式（须含 = 和数字）")
        if reasons:
            violations.append(("S_HANDCHECK_NO_EXPR",
                               "handcheck 无独立算式：%s" % "；".join(reasons)))

    # ---- 对冲词 + verdict=true 强制告警（v1.6 V 批：方向相反/基本/大致/约） ----
    # 第三次同类缺陷：handcheck 自己承认方向相反却用「KB 口径」把 verdict 圆成 true。
    # 凡 handcheck 含对冲词且 expected.verdict=1（真）→ 强制告警交人工复核。
    HEDGE_WORDS = ("方向相反", "基本", "大致", "约")
    if isinstance(handcheck, str) and handcheck.strip() \
            and any(w in handcheck for w in HEDGE_WORDS):
        s2_exp = entry.get("expected")
        if isinstance(s2_exp, dict) and s2_exp.get("verdict") == 1:
            violations.append(("W_HEDGE_TRUE_VERDICT",
                               "handcheck 含对冲词（%s）但 verdict=true → 强制人工复核"
                               % "、".join(w for w in HEDGE_WORDS if w in handcheck)))

    # ---- 同义反复嫌疑：spec 与 op_examples 的默认/种子 spec 逐字相同且无引用 ----
    if spec_op and not CITATION.search(searchable):
        kernel_name = op_full.split(":")[0] or None
        pool = []
        for mod_name, mod in kernels().items():
            if kernel_name and mod_name != kernel_name:
                continue
            ops = getattr(mod, "OPS", {})
            if spec_op in ops:
                ex = (_examples_cache().get(mod_name) or {}).get(spec_op) or {}
                pool.append(ex.get("spec") or {})
                for seed in ex.get("branch_seeds") or []:
                    pool.append(seed.get("spec") or {})
        for example_spec in pool:
            if example_spec and _norm(json.dumps(example_spec, sort_keys=True)) == \
                    _norm(json.dumps(spec, sort_keys=True)):
                violations.append(("H_SPEC_COPIED",
                                   "spec 与 op_examples 示例逐字相同且无引用标识（同义反复嫌疑）"))
                break

    # ---- 只复述 title 嫌疑：cap 归一化后与所绑知识点标题完全相同 ----
    for point in points:
        info = knowledge.get(str(point)) or {}
        title = _norm(info.get("title"))
        if title and _norm(cap) == title:
            violations.append(("H_CAP_ECHOES_TITLE",
                               "cap 与绑定点标题逐字相同（%s）——无独立信息" % point))

    # ---- P5 重复：同绑定点下 spec+expect 重复 ----
    if dup_index is not None:
        key = (json.dumps(points, sort_keys=True, ensure_ascii=False),
               json.dumps(spec, sort_keys=True, ensure_ascii=False),
               json.dumps(expect, sort_keys=True, ensure_ascii=False))
        dup_index.setdefault(key, []).append(pid)

    return violations


def run_p6(entry):
    """P6 实跑判定，返回 (状态, 明细)。状态 ∈ pass|fail|error|unrunnable|todo。"""
    if entry.get("todo"):
        return "todo", "能力尚未实现（coverage 同款跳过口径，不静默）"
    payload, err = run_payload(entry)
    if payload is None:
        return "unrunnable", err
    expect_error = entry.get("expect_error")
    if expect_error is not None:
        good = payload.get("ok") is False and expect_error in str(payload.get("error") or "")
        return ("pass", "") if good else ("fail", "期望错误含「%s」，实际：%s"
                                          % (expect_error, payload.get("ok") and "ok=true" or payload.get("error")))
    expect_warning = entry.get("expect_warning")
    warnings = payload.get("warnings") or []
    if expect_warning is not None:
        has = payload.get("ok") is True and any(expect_warning in str(w) for w in warnings)
        if not has:
            return "fail", "期望 warning 含「%s」，实际 warnings=%s" % (
                expect_warning, json.dumps(warnings, ensure_ascii=False)[:120])
    if payload.get("ok") is not True and expect_error is None:
        return "fail", "内核报错：%s" % payload.get("error")
    failures = []
    if isinstance(entry.get("expected"), dict):
        # §2 格式：evidence 前缀 + expected 相对键，tolerance 相对误差
        prefix = str(entry.get("evidence") or "")
        tol = entry.get("tolerance")
        for key, want in entry["expected"].items():
            actual = value_at(payload, "%s.%s" % (prefix, key) if prefix else key)
            try:
                rel = abs((float(actual) - float(want)) / (abs(float(want)) or 1.0))
            except (TypeError, ValueError):
                failures.append("%s=%r 不是数值（期望 %r）" % (key, actual, want))
                continue
            if rel > float(tol if tol is not None else 1e-9):
                failures.append("%s=%r 期望 %r（相对误差 %.3g > %s）"
                                % (key, actual, want, rel, tol))
    for item in entry.get("expect") or []:
        if not isinstance(item, dict):
            continue
        actual = value_at(payload, item.get("path") or "")
        if item.get("equals") is not None:
            if not equals_ok(actual, item.get("equals")):
                failures.append("%s=%r，期望 equals %r" % (item.get("path"), actual, item["equals"]))
        elif not near(actual, item):
            failures.append("%s=%r，期望 %r" % (item.get("path"), actual, item.get("value")))
    return ("fail", "；".join(failures[:3])) if failures else ("pass", "")


# --------------------------------------------------------------------------
# 全库盘点
# --------------------------------------------------------------------------
def audit_all():
    registry = load_registry()
    knowledge = load_knowledge()
    supported = supported_by_course()
    matrix = load_matrix()
    dup_index = {}
    records = []
    for course in matrix.get("courses") or []:
        for index, entry in enumerate(course.get("probes") or []):
            pid = str(entry.get("id") or "%s#%03d" % (course.get("id"), index))
            violations = audit_probe(entry, registry, knowledge, dup_index,
                                     course_id=str(course.get("id")), index=index)
            status, detail = run_p6(entry)
            records.append({"id": pid, "course": course.get("id"),
                            "course_name": course.get("name"), "cap": entry.get("cap"),
                            "kind": entry.get("kind"), "p6": status, "p6_detail": detail,
                            "store": "legacy", "point": None, "violations": violations})
    # §2 probe 注册表（tools/probes_v2/）：P1 起新写的 probe
    dup_v2 = {}
    for entry in load_probes_v2():
        pid = str(entry.get("id"))
        violations = audit_probe(entry, registry, knowledge, dup_v2,
                                 course_id=str(entry.get("course")), index=len(records))
        status, detail = run_p6(entry)
        records.append({"id": pid, "course": entry.get("course"),
                        "course_name": entry.get("course"), "cap": entry.get("cap"),
                        "kind": entry.get("kind"), "p6": status, "p6_detail": detail,
                        "store": "v2", "point": entry.get("point"), "violations": violations})
    duplicates = []
    for key, ids in dup_index.items():
        if len(ids) > 1:
            duplicates.append(ids)
            for record in records:
                if record["id"] in ids:
                    record["violations"].append(
                        ("S_DUPLICATE", "同绑定点下 spec+expect 与 %s 重复" % ids[0]))
    dup_groups_v2 = [ids for ids in dup_v2.values() if len(ids) > 1]
    for ids in dup_groups_v2:
        for record in records:
            if record["store"] == "v2" and record["id"] in ids:
                record["violations"].append(
                    ("S_DUPLICATE", "同绑定点下 spec+expected 与 %s 重复" % ids[0]))
    # 每课 §2 合规统计：合规 = 零违规 ∧ P6 pass；覆盖 = 合规 probe 绑定点去重
    v2_stats = {}
    for record in records:
        if record["store"] != "v2":
            continue
        st = v2_stats.setdefault(record["course"], {"total": 0, "compliant": 0, "points": set(),
                                                    "bad": []})
        st["total"] += 1
        if not record["violations"] and record["p6"] == "pass":
            st["compliant"] += 1
            if record["point"]:
                st["points"].add(record["point"])
        else:
            st["bad"].append(record["id"])
    for course, st in v2_stats.items():
        st["supported"] = supported.get(course)
    return {"registry": registry, "knowledge_total": len(knowledge), "records": records,
            "duplicates": duplicates, "v2_stats": v2_stats}


def summarize(result):
    counts = {}
    for record in result["records"]:
        for code, _detail in record["violations"]:
            counts[code] = counts.get(code, 0) + 1
    p6_counts = {}
    for record in result["records"]:
        p6_counts[record["p6"]] = p6_counts.get(record["p6"], 0) + 1
    return counts, p6_counts


CODE_TITLES = {
    "F_MISS_ID": "§2 缺 id", "F_MISS_COURSE": "§2 缺 course", "F_MISS_POINT": "§2 缺 point",
    "F_MISS_KIND": "§2 缺 kind", "F_MISS_SOURCE": "§2 缺 source 对象",
    "F_MISS_SPEC": "§2 缺 spec", "F_MISS_EXPECTED": "§2 缺 expected",
    "F_MISS_TOLERANCE": "§2 缺 tolerance", "F_MISS_HANDCHECK": "§2 缺 handcheck",
    "F_MISS_EVIDENCE": "§2 缺 evidence",
    "F_KIND_NOT_IN_WHITELIST": "kind 在 §2 白名单外",
    "F_SOURCE_NOT_OBJECT": "source 非 §2 对象",
    "S_SOURCE_EMPTY": "P1 source 为空", "S_NO_CITATION": "P1 无引用标识（不计真题）",
    "S_REGRESSION_CLASS": "P1 回归类（op 覆盖网/smoke/实测 spec）",
    "S_NO_OP_BINDING": "无 op 绑定", "S_KNOWLEDGE_MISSING_MAPPING": "knowledge 类缺映射",
    "S_POINT_NOT_SUPPORTED": "P3 绑定点缺失/非 supported", "S_ZERO_EXPECT": "断言为零",
    "S_TOLERANCE_WEAK": "容差超 2e-2 无理由", "S_NO_NUMERIC_ASSERT": "无数值断言",
    "S_HANDCHECK_NO_EXPR": "handcheck 无算式",
    "S_DUPLICATE": "P5 重复（只算一次）", "S_TODO": "todo 跳过",
    "H_SPEC_COPIED": "同义反复嫌疑（spec=example）", "H_CAP_ECHOES_TITLE": "cap 复述标题嫌疑",
    "W_HEDGE_TRUE_VERDICT": "对冲词+verdict=true 强制人工复核",
    "P6_FAIL": "P6 实跑失败", "P6_ERROR": "P6 实跑异常",
}


def print_report(result, out=sys.stdout):
    records = result["records"]
    legacy = [r for r in records if r.get("store") == "legacy"]
    v2 = [r for r in records if r.get("store") == "v2"]
    counts = {}
    for record in legacy:
        for code, _detail in record["violations"]:
            counts[code] = counts.get(code, 0) + 1
    p6_counts = {}
    for record in legacy:
        p6_counts[record["p6"]] = p6_counts.get(record["p6"], 0) + 1
    per_course = {}
    for record in legacy:
        per_course.setdefault(record["course_name"], {"total": 0, "bad": 0})
        per_course[record["course_name"]]["total"] += 1
        if record["violations"] or record["p6"] != "pass":
            per_course[record["course_name"]]["bad"] += 1
    kind_counts = {}
    for record in legacy:
        kind_counts[record["kind"]] = kind_counts.get(record["kind"], 0) + 1

    print("probe_audit —— §2 判据现状盘点（只读，未改任何条目）")
    print("语料：course_matrix %d 条（存量，冻结至迁移批）+ probes_v2 %d 条（§2，P1+ 增量）；"
          "知识库 %d 条；op 注册表 %d 个（另认 viz_figure preset %d 个为可执行目标）"
          % (len(legacy), len(v2), result["knowledge_total"],
             len(result["registry"]), len(viz_preset_names())))
    print("kind 分布（存量）：%s" % json.dumps(kind_counts, ensure_ascii=False, sort_keys=True))
    print("")
    print("[P6 实跑·存量]（coverage.mjs 同口径，进程内执行）：%s"
          % json.dumps(p6_counts, ensure_ascii=False, sort_keys=True))
    bad_p6 = [r for r in records if r["p6"] not in ("pass",)]
    for record in bad_p6[:20]:
        print("  %s [%s] %s → %s：%s" % (record["id"], record["kind"], record["cap"],
                                         record["p6"], record["p6_detail"]))
    if len(bad_p6) > 20:
        print("  · 其余 %d 条略" % (len(bad_p6) - 20))
    print("")
    print("[判据命中计数]（一条 probe 可命中多类；分组 = 主管 2026-11-01 迁移裁决）")
    substantive = ["S_NO_OP_BINDING", "S_SOURCE_EMPTY", "S_NO_CITATION", "S_REGRESSION_CLASS",
                   "S_ZERO_EXPECT", "S_TOLERANCE_WEAK", "S_NO_NUMERIC_ASSERT",
                   "S_HANDCHECK_NO_EXPR", "S_POINT_NOT_SUPPORTED",
                   "S_KNOWLEDGE_MISSING_MAPPING", "S_DUPLICATE", "S_TODO", "P6_FAIL", "P6_ERROR"]
    suspect = ["H_SPEC_COPIED", "H_CAP_ECHOES_TITLE"]
    format_debt = [code for code in counts if code.startswith("F_")]
    printed = set()
    for title, codes in (
            ("实质缺陷——随所属课 P 批修完，不许推给迁移批", substantive),
            ("格式迁移债——存量 probe 冻结，迁移批（P10 后）统一 §2 化", format_debt),
            ("嫌疑——人工抽样裁决", suspect)):
        rows = [(code, counts[code]) for code in codes if code in counts]
        if not rows:
            continue
        print("  〔%s〕" % title)
        for code, count in rows:
            print("    %-26s %-30s %d" % (code, CODE_TITLES.get(code, ""), count))
            printed.add(code)
    for code in sorted(counts):
        if code not in printed:
            print("    %-26s %-30s %d" % (code, CODE_TITLES.get(code, ""), counts[code]))
    print("")
    print("[逐课分布]（总数 / 命中≥1 类判据的条数）")
    for name, stat in sorted(per_course.items(), key=lambda kv: -kv[1]["bad"]):
        print("  %-14s %3d / %3d" % (name, stat["bad"], stat["total"]))
    print("")
    dup_ids = [ids for ids in result["duplicates"]]
    if dup_ids:
        print("[P5 重复组] %d 组（组内只算一次）：" % len(dup_ids))
        for ids in dup_ids[:10]:
            print("  " + " = ".join(ids))
    print("")
    print("[§2 合规 probe]（tools/probes_v2/；合规 = 零违规 ∧ P6 pass；"
          "覆盖 = 合规 probe 绑定点去重 / 课 supported）")
    for course, st in sorted(result["v2_stats"].items()):
        supp = st.get("supported")
        rate = (len(st["points"]) / supp) if supp else None
        rate_text = (" / %d → §2 覆盖率 %.3f" % (supp, rate)) if rate is not None else ""
        print("  %-10s 合规 %d/%d · 覆盖知识点 %d%s"
              % (course, st["compliant"], st["total"], len(st["points"]), rate_text))
        for pid in st["bad"][:10]:
            print("    !! 未合规: %s" % pid)
        if len(st["bad"]) > 10:
            print("    · 其余 %d 条略" % (len(st["bad"]) - 10))
    clean = [r for r in legacy if not r["violations"] and r["p6"] == "pass"]
    print("")
    print("[结论] 存量按 §2 全字段口径：%d/%d 条存在迁移债或实质命中；"
          % (len(legacy) - len(clean), len(legacy)))
    print("       §2 增量 %d 条中合规 %d 条——明细见 --json（本报告不美化，数量即现状）。"
          % (len(v2), sum(st["compliant"] for st in result["v2_stats"].values())))


def main():
    result = audit_all()
    if "--json" in sys.argv:
        counts, p6_counts = summarize(result)
        print(json.dumps({"counts": counts, "p6": p6_counts,
                          "duplicates": result["duplicates"],
                          "records": result["records"]},
                         ensure_ascii=False, indent=1))
    else:
        print_report(result)
    return 0


if __name__ == "__main__":
    sys.exit(main())
