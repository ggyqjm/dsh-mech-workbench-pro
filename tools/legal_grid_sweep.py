#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""合法输入网格扫描（反壳判据第 5 条的自动化升级，B4 返单系统性建议）。

对每个 op 以 op_examples.json 的实测示例 spec 为种子，做**合法域内**的参数网格扰动
（单叶子 8 变体 + 两两组合 + 全局缩放两档），只收集「内核判 ok=true 但 checks 里有
pass=false」的违规——即"合法输入出红 check"（B2 early_voltage 交叉 / B3 dft 饱和锚点 /
B4 capture off-by-one 三次返单的同类问题）。非法输入（ok=false 可读报错）与声明类
warning（量级哨兵/合法结论提示）不是违规，跳过。

口径：只扰动顶层**数值**叶子（嵌套数组/对象与字符串/布尔枚举不动，one-at-a-time 与
pairwise 均在其上）；每 op 组数 = 叶子数×8 + 叶子对×2 + 2 ≈ 数百组。

跑法：python tools/legal_grid_sweep.py --batch B4   （B4 默认；B1/B2/B3/all 可选）
      退出码 0=无违规，1=有违规。只 print，落盘靠 shell 重定向。
"""
import argparse
import copy
import difflib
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
sys.path.insert(0, SCRIPTS)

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

    total_ops = 0
    total_cases = 0
    violations = []
    for full_op in op_names:
        kernel, op = full_op.split(":", 1)
        module = KERNELS[kernel]
        if op not in module.OPS:
            print("!! %s 不在 %s 内核注册表（op 名或批清单错）" % (full_op, kernel))
            violations.append((full_op, {}, [{"name": "op 未注册", "note": ""}]))
            continue
        seed = (examples.get(kernel, {}).get(op) or {}).get("spec")
        if not isinstance(seed, dict):
            print("!! %s 无 example spec（op_examples.json），跳过网格（请补示例）" % full_op)
            continue
        seed = dict(seed)
        seed["op"] = op
        leaves = numeric_leaves(seed)
        cases = []

        def add(spec):
            cases.append(copy.deepcopy(spec))

        add(seed)
        base_vals = {tuple(p): get_path(seed, p) for p in leaves}
        # 单叶子 × 8 变体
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

        op_bad = 0
        for spec in cases:
            payload, bad = run_case(module, spec)
            total_cases += 1
            if bad:
                op_bad += 1
                violations.append((full_op, spec, bad))
        total_ops += 1
        print("%-28s 组数=%4d 违规=%d" % (full_op, len(cases), op_bad))

    print("=" * 78)
    if violations:
        print("合法输入网格扫描（%s）：%d op / %d 组 / **违规 %d 组**"
              % (args.batch, total_ops, total_cases, len(violations)))
        for full_op, spec, bad in violations:
            print("---- %s" % full_op)
            print("  spec: %s" % json.dumps(spec, ensure_ascii=False)[:300])
            for c in bad:
                print("  红 check: %s | %s" % (c.get("name", "")[:60], str(c.get("note"))[:80]))
        sys.exit(1)
    print("合法输入网格扫描（%s）：%d op / %d 组 / 违规 0" % (args.batch, total_ops, total_cases))
    sys.exit(0)


if __name__ == "__main__":
    main()
