#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""v1.5-A2：为 op_examples.json 补齐「枚举分支种子」（每个 mode/variant/kind 取值一条）。

流程（对每个 op）：
  1. enum_branches.discover() 给出该 op 的枚举键与候选取值；
  2. 主 spec + 既有 branch_seeds 里已覆盖的 (key, value) 记为已覆盖；
  3. 缺失的 (key, value)：先只改这一个键生成候选 spec，dispatch 实测 ok=true 才收
     （[auto]）；不行则连同其他枚举键一起小搜索（其余键取各自候选值，组合 ≤24）；
     还不行记 [manual]，由 tools/branch_seeds_manual.json 人工供给；
  4. 非法组合（如 mcs51+stop）如实记 [skip]，不算缺失——分支覆盖按 (key, value)
     维度记账，不按组合维度。

用法（不直接改文件，stdout 重定向落盘——Mimosa 钩子口径）：
  python tools/gen_branch_seeds.py --dry 1>report.log     # 只看报告
  python tools/gen_branch_seeds.py --apply 1>new.json     # 报告+新 JSON 分隔线后输出
  python tools/gen_branch_seeds.py --check                # 退出码 1=仍有缺失/手工缺口
"""
import argparse
import copy
import json
import os
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

PLUGIN = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(PLUGIN, "scripts")
TOOLS = os.path.join(PLUGIN, "tools")
sys.path.insert(0, SCRIPTS)
sys.path.insert(0, TOOLS)

import enum_branches  # noqa: E402

MANUAL_PATH = os.path.join(TOOLS, "branch_seeds_manual.json")


def norm(value):
    return str(value).strip().lower() if isinstance(value, str) else value


def load_kernels():
    kernels = {}
    for name in enum_branches.KERNEL_FILES:
        kernels[name] = enum_branches._import_kernel(name)
    return kernels


def try_dispatch(module, spec):
    """dispatch 一次；返回 (ok, error)。异常按 ok=false 处理（内核兜底给可读错误）。"""
    try:
        payload = module.dispatch(copy.deepcopy(spec))
    except Exception as exc:
        return False, "%s: %s" % (type(exc).__name__, exc)
    if isinstance(payload, dict) and payload.get("ok"):
        return True, ""
    err = ""
    if isinstance(payload, dict):
        err = str(payload.get("error") or "")[:200]
    return False, err


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry", action="store_true")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if not (args.dry or args.apply or args.check):
        args.dry = True

    with open(os.path.join(SCRIPTS, "op_examples.json"), encoding="utf-8") as handle:
        examples = json.load(handle)
    manual = {}
    if os.path.exists(MANUAL_PATH):
        with open(MANUAL_PATH, encoding="utf-8") as handle:
            manual = json.load(handle)

    kernels = load_kernels()
    discovery = enum_branches.discover()

    report = []
    missing_after = []
    added_total = 0
    for full_op in sorted(discovery):
        kernel, op = full_op.split(":", 1)
        module = kernels[kernel]
        branches = discovery[full_op]
        entry = (examples.get(kernel, {}).get(op) or {})
        if "spec" not in entry:
            report.append("%-34s !! op_examples 无 spec，跳过" % full_op)
            missing_after.append(full_op)
            continue
        base = dict(entry["spec"])
        base["op"] = op
        seeds = [base] + [dict(s.get("spec") or {}) for s in (entry.get("branch_seeds") or [])]
        covered = set()
        for spec in seeds:
            for key, value in spec.items():
                if isinstance(value, str):
                    covered.add((key, norm(value)))
        entry.setdefault("branch_seeds", [])
        have_branches = {norm(s.get("branch") or "") for s in entry["branch_seeds"]}

        lines = ["%-34s" % full_op]
        enum_pairs = [(k, v) for k, values in branches.items() for v in values]
        for key, value in enum_pairs:
            if (key, norm(value)) in covered:
                lines.append("  [ok    ] %s=%s（已有种子覆盖）" % (key, value))
                continue
            # 1) 只改这一个键
            candidate = dict(base)
            candidate[key] = value
            ok, err = try_dispatch(module, candidate)
            if ok:
                label = "%s=%s" % (key, value)
                if label not in have_branches:
                    entry["branch_seeds"].append({"branch": label, "spec": candidate})
                    have_branches.add(label)
                    added_total += 1
                lines.append("  [auto  ] %s=%s" % (key, value))
                continue
            # 2) 连同其他枚举键一起小搜索
            other_keys = [k for k in branches if k != key]
            combos = [{}]
            for other in other_keys:
                combos = [dict(c, **{other: v}) for c in combos for v in branches[other]]
                if len(combos) > 24:
                    break
            fixed = False
            last_err = err
            for extra in combos[:24]:
                candidate = dict(base)
                candidate[key] = value
                candidate.update(extra)
                ok, err2 = try_dispatch(module, candidate)
                if ok:
                    label = "%s=%s%s" % (key, value,
                                         ("+" + ",".join("%s=%s" % kv for kv in sorted(extra.items()))
                                          if extra else ""))
                    if label not in have_branches:
                        entry["branch_seeds"].append({"branch": label, "spec": candidate})
                        have_branches.add(label)
                        added_total += 1
                    lines.append("  [auto* ] %s" % label)
                    fixed = True
                    break
                last_err = err2
            if fixed:
                continue
            # 3) 人工供给
            provided = None
            for s in (manual.get(full_op) or []):
                spec = dict(s.get("spec") or {})
                if norm(spec.get(key)) == norm(value) and spec.get("op") == op:
                    ok, err3 = try_dispatch(module, spec)
                    if ok:
                        provided = (s, spec)
                        break
                    lines.append("  [manual-x] %s=%s 人工种子不合法：%s" % (key, value, err3[:80]))
            if provided:
                source, spec = provided
                label = source.get("branch") or ("%s=%s" % (key, value))
                if label not in have_branches:
                    entry["branch_seeds"].append({"branch": label, "spec": spec})
                    have_branches.add(label)
                    added_total += 1
                lines.append("  [manual] %s（%s）" % (label, source.get("why", "人工供给")))
                continue
            lines.append("  [MISS  ] %s=%s  需人工：%s" % (key, value, (last_err or "无候选")[:110]))
            missing_after.append("%s %s=%s" % (full_op, key, value))
        report.extend(lines)

    # [skip] 非法组合统计（信息性）
    print("=== 分支种子报告（auto=自动生成 / manual=人工供给 / MISS=仍缺）===")
    for line in report:
        print(line)
    print("=" * 78)
    total_ops = sum(1 for full_op in discovery
                    if ((examples.get(full_op.split(":", 1)[0], {}) or {})
                        .get(full_op.split(":", 1)[1], {}) or {}).get("spec"))
    print("带枚举 op=%d，新增种子=%d，仍缺=%d"
          % (total_ops, added_total, len(missing_after)))
    for item in missing_after:
        print("  MISS: %s" % item)

    if args.apply:
        print("===JSON===")
        print(json.dumps(examples, ensure_ascii=False, indent=2))
    if args.check and missing_after:
        sys.exit(1)
    sys.exit(0)


if __name__ == "__main__":
    sys.exit(main())
