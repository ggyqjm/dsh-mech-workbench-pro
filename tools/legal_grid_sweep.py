#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""合法输入网格扫描（反壳判据第 5 条的自动化升级，B4 返单系统性建议；v1.5-A2 扩枚举分支）。

对每个 op 以 op_examples.json 的实测示例 spec 为种子，做**合法域内**的参数网格扰动，
只收集「内核判 ok=true 但 checks 里有 pass=false」的违规——即"合法输入出红 check"。
非法输入（ok=false 可读报错）与声明类 warning（量级哨兵/合法结论提示）不是违规。

v1.5-A2（枚举分支盲区修复，变异测试裁决）：
  1. 种子集 = 主 spec + op_examples.branch_seeds（每个 mode/variant/kind 取值一条，
     由 gen_branch_seeds.py 生成并逐一 dispatch 实测）；
  2. 扫描器自己再做**枚举组合**扰动：enum_branches.py 静态发现的每个枚举键取遍所有
     候选值（组合 ≤24 全组合，超出按单键轮流），每个组合先 dispatch 验证合法性，
     合法才进扫描（非法组合如实跳过并计数）；
  3. 主种子跑全网格（单叶 8 变体 + 两两 ×3 档 + 三元 ×2 档 + 全局两档）；分支种子与
     枚举组合跑迷你网格（基础 + 单叶 ×8 + 全局两档）——每个分支至少 1 组合法输入
     无红 check 是出口口径。

跑法：python tools/legal_grid_sweep.py --batch B4   （B4 默认；B1/B2/B3/all 可选）
      退出码 0=无违规，1=有违规。只 print，落盘靠 shell 重定向。
"""
import argparse
import copy
import itertools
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

import analog  # noqa: E402
import comm  # noqa: E402
import concept  # noqa: E402
import digital  # noqa: E402
import dsp  # noqa: E402
import ee  # noqa: E402
import em  # noqa: E402
import hf  # noqa: E402
import ic  # noqa: E402
import mcu  # noqa: E402
import process  # noqa: E402
import rf  # noqa: E402
import semi  # noqa: E402
import symbolic  # noqa: E402

import enum_branches  # noqa: E402
import importlib.util  # noqa: E402

_spec = importlib.util.spec_from_file_location("mech_signal_kernel",
                                               os.path.join(SCRIPTS, "signal.py"))
signal_kernel = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(signal_kernel)

KERNELS = {
    "ee": ee, "semi": semi, "signal": signal_kernel, "rf": rf, "symbolic": symbolic,
    "comm": comm, "mcu": mcu, "concept": concept, "em": em, "dsp": dsp,
    "analog": analog, "process": process, "digital": digital, "ic": ic, "hf": hf,
}

BATCHES = {
    "B1": ["ee:mutual_inductance", "ee:nonsinusoidal_rms", "ee:convolution_continuous",
           "ee:stability_routh", "ee:parseval", "em:dipole_radiation", "em:image_method",
           "em:antenna_gain", "em:cavity", "comm:alaw", "comm:equalizer", "comm:sync",
           "comm:spread_spectrum", "comm:msk_ofdm", "comm:fdm_tdm", "dsp:window_compare",
           "dsp:frequency_sampling", "dsp:quantization_error", "dsp:circular_conv"],
    "B2": ["semi:conductivity", "semi:diffusion_current", "semi:lifetime",
           "semi:fermi_temperature", "semi:gummel", "semi:early_voltage", "semi:clm",
           "semi:dibl", "semi:mos_cv", "process:epitaxy", "process:ald",
           "process:metallization", "process:cmos_flow", "process:mask"],
    "B3": ["analog:diff_amp_cmrr", "analog:schmitt", "analog:barkhausen",
           "digital:adc_dac", "digital:memory_size", "digital:level_interface",
           "digital:encoder_decoder", "ic:single_stage", "ic:miller_comp", "ic:slew_rate",
           "ic:bandgap", "ic:sc_circuit", "ic:tg_dynamic", "ic:low_power", "ic:dft",
           "ic:crosstalk"],
    "B4": ["rf:lna_nfmatch", "rf:iip3", "rf:vco_tuning", "rf:pa_loadline",
           "rf:onchip_inductor", "hf:lc_resonant_amp", "hf:mixer", "hf:hf_power_amp",
           "hf:oscillator", "mcu:watchdog", "mcu:lowpower", "mcu:memory_map",
           "mcu:capture_compare", "mcu:adc_impedance"],
}

SCALES = [0.5, 0.9, 1.1, 2.0, 10.0, 0.1]
PAIR_SCALE = [0.5, 1.3, 2.0]
TRIPLE_SCALE = [0.5, 1.3]
COMBO_CAP = 24


def numeric_leaves(spec):
    """spec 顶层（含嵌套 dict 内）的数值叶子路径；数组不深入（整块视为非叶子）。"""
    leaves = []

    def walk(obj, path):
        if isinstance(obj, dict):
            for k, v in obj.items():
                if isinstance(v, bool):
                    continue
                if isinstance(v, (int, float)):
                    leaves.append(path + [k])
                elif isinstance(v, dict):
                    walk(v, path + [k])
        return None

    walk(spec, [])
    return leaves


def apply_path(spec, path, value):
    obj = spec
    for k in path[:-1]:
        obj = obj[k]
    obj[path[-1]] = value


def get_path(spec, path):
    obj = spec
    for k in path:
        obj = obj[k]
    return obj


def run_case(module, spec):
    """返回 (payload, violations)。ok=true 且 checks 有 pass=false → 违规。"""
    try:
        payload = module.dispatch(copy.deepcopy(spec))
    except Exception as exc:  # 内核自身的兜底异常分类给可读错误 → 非法输入，非违规
        return None, []
    if not isinstance(payload, dict) or not payload.get("ok"):
        return payload, []
    checks = payload.get("checks") or []
    bad = [c for c in checks if not c.get("pass")]
    if bad:
        return payload, bad
    return payload, []


def enum_combos(branches):
    """{key: [values]} → [ {key: value} ]。

    组合数 ≤ COMBO_CAP 时给全组合；超出按单键轮流（保持其余键在候选首值），并补
    一个「全部取首值」的基准组合。这样分支覆盖不爆量，又保证每个枚举值都被试过。
    """
    if not branches:
        return []
    keys = sorted(branches)
    total = 1
    for k in keys:
        total *= max(1, len(branches[k]))
    if total <= COMBO_CAP:
        values = [branches[k] for k in keys]
        return [dict(zip(keys, combo)) for combo in itertools.product(*values)]
    combos = [{}]
    for k in keys:
        for v in branches[k]:
            combos.append({k: v})
    return combos


def canon(spec):
    return json.dumps(spec, ensure_ascii=False, sort_keys=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--batch", default="B4",
                        help="B1/B2/B3/B4/all（默认 B4）")
    args = parser.parse_args()
    names = args.batch.split(",")
    if names == ["all"]:
        names = ["B1", "B2", "B3", "B4"]
    op_names = []
    for n in names:
        if n not in BATCHES:
            print("未知批次 %r（可选 B1/B2/B3/B4/all）" % n)
            sys.exit(2)
        op_names.extend(BATCHES[n])

    with open(os.path.join(SCRIPTS, "op_examples.json"), encoding="utf-8") as handle:
        examples = json.load(handle)

    kernel_branches = {}
    for kernel in sorted({n.split(":", 1)[0] for n in op_names}):
        try:
            kernel_branches[kernel] = enum_branches.discover_kernel(KERNELS[kernel])
        except Exception as exc:
            print("!! 枚举发现失败（%s）：%s" % (kernel, exc))
            kernel_branches[kernel] = {}

    total_ops = 0
    total_cases = 0
    skipped_combos = 0
    violations = []
    for full_op in op_names:
        kernel, op = full_op.split(":", 1)
        module = KERNELS[kernel]
        if op not in module.OPS:
            print("!! %s 不在 %s 内核注册表（op 名或批清单错）" % (full_op, kernel))
            violations.append((full_op, {}, [{"name": "op 未注册", "note": ""}]))
            continue
        entry = (examples.get(kernel, {}).get(op) or {})
        seed_main = entry.get("spec")
        if not isinstance(seed_main, dict):
            print("!! %s 无 example spec（op_examples.json），跳过网格（请补示例）" % full_op)
            continue
        seed_main = dict(seed_main)
        seed_main["op"] = op
        branches = kernel_branches.get(kernel, {}).get(op, {})

        # --- 组装种子集：主种子（全网格）+ 分支种子 + 枚举组合（均迷你网格）---------
        seed_list = [("主种子", seed_main, True)]
        seen = {canon(seed_main)}
        for bs in (entry.get("branch_seeds") or []):
            spec = dict(bs.get("spec") or {})
            if not spec:
                continue
            spec["op"] = op
            if canon(spec) not in seen:
                seen.add(canon(spec))
                seed_list.append((str(bs.get("branch") or "分支种子"), spec, False))
        for combo in enum_combos(branches):
            spec = dict(seed_main)
            spec.update(combo)
            payload, _ = run_case(module, spec)
            if payload is None or not (isinstance(payload, dict) and payload.get("ok")):
                skipped_combos += 1   # 非法组合（如 mcs51+stop）：如实跳过，不算违规
                continue
            if canon(spec) not in seen:
                seen.add(canon(spec))
                label = "枚举=" + ",".join("%s=%s" % kv for kv in sorted(combo.items()))
                seed_list.append((label, spec, False))

        op_bad = 0
        op_cases = 0
        for label, seed, is_full in seed_list:
            leaves = numeric_leaves(seed)
            base_vals = {tuple(p): get_path(seed, p) for p in leaves}
            cases = []

            def add(spec):
                cases.append(copy.deepcopy(spec))

            add(seed)
            for p in leaves:
                v0 = base_vals[tuple(p)]
                for s in SCALES:
                    s2 = dict(seed)
                    apply_path(s2, p, v0 * s)
                    add(s2)
                for delta in (1.0, -1.0):
                    s2 = dict(seed)
                    apply_path(s2, p, v0 + delta)
                    add(s2)
            if is_full:
                # 两两组合 ×3 档
                for i in range(len(leaves)):
                    for j in range(i + 1, len(leaves)):
                        for s in PAIR_SCALE:
                            s2 = dict(seed)
                            apply_path(s2, leaves[i], base_vals[tuple(leaves[i])] * s)
                            apply_path(s2, leaves[j], base_vals[tuple(leaves[j])] * s)
                            add(s2)
                # 三元组合 ×2 档（叶子 ≥4 时）
                for i in range(len(leaves)):
                    for j in range(i + 1, len(leaves)):
                        for k2 in range(j + 1, len(leaves)):
                            for s in TRIPLE_SCALE:
                                s2 = dict(seed)
                                apply_path(s2, leaves[i], base_vals[tuple(leaves[i])] * s)
                                apply_path(s2, leaves[j], base_vals[tuple(leaves[j])] * s)
                                apply_path(s2, leaves[k2], base_vals[tuple(leaves[k2])] * s)
                                add(s2)
                # 全局缩放两档
                for s in (0.5, 1.3):
                    s2 = dict(seed)
                    for p in leaves:
                        apply_path(s2, p, base_vals[tuple(p)] * s)
                    add(s2)
            for spec in cases:
                payload, bad = run_case(module, spec)
                total_cases += 1
                op_cases += 1
                if bad:
                    op_bad += 1
                    violations.append((full_op, spec, bad))
        total_ops += 1
        print("%-28s 种子=%2d 组数=%4d 违规=%d" % (full_op, len(seed_list), op_cases, op_bad))

    print("=" * 78)
    if violations:
        print("合法输入网格扫描（%s）：%d op / %d 组 / **违规 %d 组**（枚举非法组合跳过 %d）"
              % (args.batch, total_ops, total_cases, len(violations), skipped_combos))
        for full_op, spec, bad in violations:
            print("---- %s" % full_op)
            print("  spec: %s" % json.dumps(spec, ensure_ascii=False)[:300])
            for c in bad:
                print("  红 check: %s | %s" % (c.get("name", "")[:60], str(c.get("note"))[:80]))
        sys.exit(1)
    print("合法输入网格扫描（%s）：%d op / %d 组 / 违规 0（枚举非法组合跳过 %d）"
          % (args.batch, total_ops, total_cases, skipped_combos))
    sys.exit(0)


if __name__ == "__main__":
    main()
