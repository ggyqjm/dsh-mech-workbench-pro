# -*- coding: utf-8 -*-
"""golden 数值快照共享库（P0-R2）：语料加载 / 进程内运行器 / 取值口径记录器 / sha256 / diff。

被 tools/golden_gen.py（生成：stdout 打印，由 shell 重定向落盘）与
tools/golden_check.py（比对：0 diff 才 exit 0；run_all 第 30 项）共用。

【取值口径 —— v1.6 开工单 P0 细化逐条实现；改口径必须先改开工单】
1. 只记录数值叶子（int/float）。bool 是状态不记录（bool 是 int 子类，必须先判）。
   —— 唯一显式例外：`checks` 数组按 {name: 1/0} 记录（同名后写覆盖）。理由：check
   红/绿本身就是回归信号面（A1 kmap 分组校验、capture×timer_config 交叉、dft 深饱和
   锚点都只在 checks 上现形），不记则开工单指定的变异测试 ①②③ 全部抓不到。
2. 字符串只记录白名单字段（短枚举语义）：region / class_label / mode / kind /
   scheme / method / verdict / severity / level / type / label。其余字符串不记录
   （长文案、路径、格式化数字都在其中）。
3. 顶层 `ok` 记为 "true"/"false" 字符串：op 由绿翻红属重大回归，必须显性化。
   `error` 文本不记录（可含路径与长文案）；ok=false 足以触发比对差异。
4. 浮点全精度：float 以 JSON number 原样落盘（json.dumps 对 float 用 repr，全精度，
   跨进程稳定；int/float 身份保留，1 与 1.0 在文件里可分）。NaN/±Inf 若绕过
   jsonsafe 直达记录器，显式写 "NaN"/"Inf"/"-Inf" 字符串——正常路径
   jsonsafe.apply_to 已把非有限值置 null，按 null 记录，与 CLI stdout 逐字节同源。
5. 列表一律记 {"len": N, "head": [前 8 项（递归同口径）]}——len 不省略，warnings
   增减、曲线点数变化都要显形；字段名含 "curve" 的曲线类（curves/ber_curve）例外：
   记 {"len": N, "first": 前 2 项, "last": 后 2 项}。
6. 黑名单字段（连同子树不记录）：out / bytes / png_size / elapsed / steps /
   键名含 "path" 或 "stamp" / ts / timestamp / date / generated_at。
   steps 是纯格式化文案快照（记录后只剩空壳），与 *_path / 时间戳同类。
7. dict 键统一转 str 并排序（规范形）；被过滤的键直接消失；None 记 null；
   过滤后为空的容器保留空壳，结构可见。

【运行口径】
- 语料 = scripts/op_examples.json 全部默认 spec（kind=op_default）+ 全部 branch_seeds
  （kind=op_seed）+ 固定 preset 用例（kind=preset，见 PRESET_CASES，均出自
  test/cases/v15_a_cases.py 的 A1/A3 实测用例）。种子必须入快照：mcu:capture_compare
  的默认 spec 是 pwm，变异靶点 mcu.py 的 capture 分支只有种子打得到（变异测试①）；
  ic:dft 深饱和带 (-700,-40] 也是靠 seed 覆盖（变异测试③）。
- 运行 = 各内核 dispatch(spec) + jsonsafe.apply_to(...)，与 CLI `--spec` 的 stdout
  同一管线（main → dispatch → jsonsafe → dumps），进程内执行只为免 500+ 次解释器
  冷启动；op 抛异常在 check 阶段按「op 异常」整条报告并计为差异，gen 阶段直接中止。
- signal.py 与标准库重名，按 bogus_sweep.py 同款 importlib 按路径强载。
- sha256 = sha256(canonical_dumps(recorded_out))；canonical = ensure_ascii=False +
  sort_keys + 紧凑分隔符。gen/check 两端同一实现，哈希变化 ⇔ 记录面变化。
"""

import hashlib
import importlib.util
import json
import math
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.dirname(HERE)
SCRIPTS = os.path.join(PLUGIN, "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

import analog
import comm
import concept
import digital
import dsp
import ee
import em
import hf
import ic
import mcu
import process
import rf
import semi
import symbolic
from jsonsafe import apply_to

GOLDEN_PATH = os.path.join(PLUGIN, "test", "golden", "ops_308.json")
GOLDEN_OVERRIDES_PATH = os.path.join(PLUGIN, "test", "golden", "ops_308.overrides.json")
GOLDEN_FORMAT = "mech-golden/1"
GOLDEN_OVERRIDES_FORMAT = "mech-golden-overrides/1"

BLACKLIST_KEYS = {"out", "bytes", "png_size", "elapsed", "steps",
                  "ts", "timestamp", "date", "generated_at"}
STRING_WHITELIST = {"region", "class_label", "mode", "kind", "scheme", "method",
                    "verdict", "severity", "level", "type", "label"}
LIST_HEAD = 8
CURVE_HEAD = 2
KIND_RANK = {"op_default": 0, "op_seed": 1, "preset": 2}

# preset 用例（kind=preset）：出全部自 test/cases/v15_a_cases.py 的 A1/A3 实测用例，
# 经 presets.expand()（纯数据展开，不画图、无 PNG）。kmap 三条是变异测试②的靶点：
# 非法组在 checks 上记 0，校验被关掉即翻 1，同时 series 红框（alpha 0.95/width 3.2）
# 变彩块（alpha 0.3/无 width），两条记录面同时显形。
PRESET_CASES = [
    {"preset": "kmap", "tag": "a1_zero_cell",
     "spec": {"preset": "kmap", "vars": ["A", "B", "C", "D"],
              "minterms": [0, 1, 2, 3, 4, 8], "dontcares": [],
              "groups": [[0, 1, 3, 2], [0, 4, 8, 12]]}},
    {"preset": "kmap", "tag": "a1_three_cells",
     "spec": {"preset": "kmap", "vars": ["A", "B", "C"],
              "minterms": [0, 1, 3], "dontcares": [], "groups": [[0, 1, 3]]}},
    {"preset": "kmap", "tag": "a1_wraparound_ok",
     "spec": {"preset": "kmap", "vars": ["A", "B", "C", "D"],
              "minterms": [0, 2, 8, 10], "dontcares": [], "groups": [[0, 2, 8, 10]]}},
    {"preset": "bode", "tag": "a3",
     "spec": {"preset": "bode", "num": [100], "den": [1, 2, 100]}},
    {"preset": "mohr", "tag": "a3",
     "spec": {"preset": "mohr", "sigma_x": 100, "sigma_y": 40, "tau_xy": 30}},
    {"preset": "moment", "tag": "a3",
     "spec": {"preset": "moment",
              "points": [{"x": 0, "value": 0}, {"x": 2, "value": -8},
                         {"x": 4, "value": 0}, {"x": 6, "value": 4}, {"x": 8, "value": 0}]}},
    {"preset": "timing", "tag": "a3_ok",
     "spec": {"preset": "timing",
              "signals": [{"name": "clk", "waves": "1100"}, {"name": "d", "waves": "0101"}],
              "regions": [{"from": 0, "to": 2, "label": "窗"}]}},
    {"preset": "timing", "tag": "a3_bad_region",
     "spec": {"preset": "timing",
              "signals": [{"name": "clk", "waves": "1100"}, {"name": "d", "waves": "0101"}],
              "regions": [{"from": 3.5, "to": 5.0, "label": "越界窗"}]}},
    {"preset": "constellation", "tag": "a3_qpsk",
     "spec": {"preset": "constellation", "scheme": "qpsk"}},
    {"preset": "constellation", "tag": "a3_16qam",
     "spec": {"preset": "constellation", "scheme": "16qam"}},
]

_KERNELS = None


def kernels():
    """15 个内核模块（清单与加载方式照抄 tools/bogus_sweep.py）。"""
    global _KERNELS
    if _KERNELS is None:
        _spec = importlib.util.spec_from_file_location(
            "mech_signal_kernel", os.path.join(SCRIPTS, "signal.py"))
        signal_kernel = importlib.util.module_from_spec(_spec)
        _spec.loader.exec_module(signal_kernel)
        _KERNELS = {"ee": ee, "semi": semi, "signal": signal_kernel, "rf": rf,
                    "symbolic": symbolic, "comm": comm, "mcu": mcu, "concept": concept,
                    "em": em, "dsp": dsp, "analog": analog, "process": process,
                    "digital": digital, "ic": ic, "hf": hf}
    return _KERNELS


def load_corpus():
    """语料：op 默认 spec + 分支种子 + preset 用例；按 (kind, id) 排序保证稳定。"""
    entries = []
    examples_path = os.path.join(SCRIPTS, "op_examples.json")
    with open(examples_path, "r", encoding="utf-8") as handle:
        examples = json.load(handle)
    for kernel in sorted(examples):
        ops = examples[kernel]
        if not isinstance(ops, dict):
            continue
        for op in sorted(ops):
            entry = ops[op] or {}
            spec = entry.get("spec")
            if isinstance(spec, dict):
                # 与 opinfo.build_rows 同口径：spec["op"] = op_examples 的键名（含别名）
                spec = dict(spec)
                spec["op"] = op
                entries.append({"id": "%s:%s" % (kernel, op), "kind": "op_default",
                                "kernel": kernel, "op": op, "spec": spec})
            for seed in entry.get("branch_seeds") or []:
                seed_spec = dict(seed.get("spec") or {})
                seed_spec["op"] = op
                entries.append({"id": "%s:%s#%s" % (kernel, op, seed.get("branch") or "?"),
                                "kind": "op_seed", "kernel": kernel, "op": op,
                                "spec": seed_spec})
    for case in PRESET_CASES:
        entries.append({"id": "figure:%s@%s" % (case["preset"], case["tag"]),
                        "kind": "preset", "kernel": "figure", "op": case["preset"],
                        "spec": dict(case["spec"])})
    entries.sort(key=lambda item: (KIND_RANK[item["kind"]], item["id"]))
    return entries


def run_entry(entry):
    """进程内跑一条语料，返回与 CLI stdout 同管线的 payload（jsonsafe 后）。异常上抛。"""
    if entry["kind"] == "preset":
        import presets
        return presets.expand(dict(entry["spec"]))
    module = kernels()[entry["kernel"]]
    payload = module.dispatch(dict(entry["spec"]))
    return apply_to(payload)


_SKIP = object()
_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _blacklisted(key):
    text = str(key).lower()
    return (key in BLACKLIST_KEYS or text in BLACKLIST_KEYS
            or "path" in text or "stamp" in text)


def record(value, key=""):
    """按取值口径递归记录。返回 _SKIP 表示该值不记录（调用方丢键/丢项）。"""
    if isinstance(value, bool):
        return _SKIP
    if value is None:
        return None
    if isinstance(value, float):
        if math.isnan(value):
            return "NaN"
        if math.isinf(value):
            return "Inf" if value > 0 else "-Inf"
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        return value if key in STRING_WHITELIST else _SKIP
    if isinstance(value, dict):
        out = {}
        for raw_key in sorted(value, key=str):
            key_text = str(raw_key)
            item = value[raw_key]
            if _blacklisted(key_text):
                continue
            if key_text == "ok" and isinstance(item, bool) and key == "":
                out[key_text] = "true" if item else "false"
                continue
            if key_text == "checks" and isinstance(item, list):
                check_map = {}
                for one in item:
                    if isinstance(one, dict) and one.get("name") is not None:
                        check_map[str(one["name"])] = 1 if one.get("pass") else 0
                out[key_text] = check_map
                continue
            recorded = record(item, key_text)
            if recorded is not _SKIP:
                out[key_text] = recorded
        return out
    if isinstance(value, (list, tuple)):
        if "curve" in str(key):
            first = [x for x in (record(v) for v in value[:CURVE_HEAD]) if x is not _SKIP]
            last = [x for x in (record(v) for v in value[-CURVE_HEAD:]) if x is not _SKIP]
            return {"len": len(value), "first": first, "last": last}
        head = [x for x in (record(v) for v in value[:LIST_HEAD]) if x is not _SKIP]
        return {"len": len(value), "head": head}
    return _SKIP



def load_golden_document():
    """读取 golden 基准并把小型 overrides 文件按条目 id 并入（便于增量更新）。"""
    with open(GOLDEN_PATH, "r", encoding="utf-8") as handle:
        doc = json.load(handle)
    if not os.path.exists(GOLDEN_OVERRIDES_PATH):
        return doc
    with open(GOLDEN_OVERRIDES_PATH, "r", encoding="utf-8") as handle:
        patch = json.load(handle)
    if patch.get("format") != GOLDEN_OVERRIDES_FORMAT or patch.get("base") != "ops_308.json":
        raise ValueError("golden overrides 格式不匹配：%r" % GOLDEN_OVERRIDES_PATH)
    by_id = {entry["id"]: entry for entry in (patch.get("entries") or [])}
    if not by_id:
        return doc
    merged = [by_id.get(entry["id"], entry) for entry in (doc.get("entries") or [])]
    known = {entry["id"] for entry in doc.get("entries") or []}
    unknown = sorted(set(by_id) - known)
    if unknown:
        raise ValueError("golden overrides 含未知条目：%s" % ", ".join(unknown))
    doc["entries"] = merged
    return doc

def canonical_dumps(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_of(recorded_out):
    return hashlib.sha256(canonical_dumps(recorded_out).encode("utf-8")).hexdigest()


def build_document():
    """跑全部语料，构建 golden 文档（gen 用；任一 op 异常直接上抛中止）。"""
    entries = []
    counts = {"op_default": 0, "op_seed": 0, "preset": 0}
    for item in load_corpus():
        payload = run_entry(item)
        recorded = record(payload, "")
        entries.append({"id": item["id"], "kind": item["kind"], "op": item["op"],
                        "spec": item["spec"], "out": recorded,
                        "sha256": sha256_of(recorded)})
        counts[item["kind"]] += 1
    counts["total"] = len(entries)
    return {"format": GOLDEN_FORMAT, "counts": counts, "entries": entries}


def file_dumps(doc):
    """落盘字节：键已排序 + 无时间戳/绝对路径 → 连跑两次字节一致（幂等）。"""
    return json.dumps(doc, ensure_ascii=False, indent=1) + "\n"


def _key_path(path, key):
    text = str(key)
    if _KEY_RE.match(text):
        return "%s.%s" % (path, text)
    return '%s["%s"]' % (path, text)


def diff_walk(old, new, path, lines):
    """两棵记录树逐字段比对，差异以 (路径, 旧, 新) 追加进 lines。"""
    if isinstance(old, dict) and isinstance(new, dict):
        for key in sorted(set(old) | set(new), key=str):
            child = _key_path(path, key)
            if key not in old:
                lines.append((child, "（缺席）", new[key]))
            elif key not in new:
                lines.append((child, old[key], "（缺席）"))
            else:
                diff_walk(old[key], new[key], child, lines)
    elif isinstance(old, list) and isinstance(new, list):
        for index in range(max(len(old), len(new))):
            child = "%s[%d]" % (path, index)
            if index >= len(old):
                lines.append((child, "（缺席）", new[index]))
            elif index >= len(new):
                lines.append((child, old[index], "（缺席）"))
            else:
                diff_walk(old[index], new[index], child, lines)
    else:
        # 浮点末位噪声不算差异：Linux/Windows 的 libm 与 numpy 可能在最后 1-2 bit
        # 上不同（实测 2.3990591601586776e-05 vs ...773e-05）。用相对/绝对容差归一。
        if (isinstance(old, (int, float)) and isinstance(new, (int, float))
                and not isinstance(old, bool) and not isinstance(new, bool)):
            try:
                if abs(float(old) - float(new)) <= max(1e-9, 1e-7 * max(abs(float(old)), abs(float(new)))):
                    return
            except Exception:
                pass
        if old != new:
            lines.append((path, old, new))
