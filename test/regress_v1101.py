# -*- coding: utf-8 -*-
"""1.1.01 六条缺陷回归（直指"修前失败、修后必过"的行为）。

跑法：python test/regress_v1101.py
期望：6 项检查，0 项失败，退出码 0。

覆盖（对应任务书 §3）：
  1 ztransform 任意 ω：算对了不再判失败，且网格上仍做 DTFT 双算法复核
  2 ok 语义：复核没过 → ok=true + warning；真失败 → ok=false + error
  3 无穷限积分复核：mpmath 自适应，不再出假阴性
  4 array_factor 大阵列：sll_db 置空 + warning；网格够用仍给数
  5 mna 元件键名写错：点名未知键，而不是误报"必须接 2 个不同节点"
  6 channel_coding：syndrome 是输入码字的真实伴随式，note 与实际布局一致
"""
import cmath
import json
import math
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
TMP = tempfile.mkdtemp(prefix="mech-regress-")
SPEC_PATH = os.path.join(TMP, "spec.json")

CHECKS = 0
FAILURES = []


def check(name, passed, note=""):
    global CHECKS
    CHECKS += 1
    if not passed:
        FAILURES.append(name)
    print("%-4s %-62s %s" % ("PASS" if passed else "FAIL", name, str(note)[:110]))


def run(kernel, spec):
    with open(SPEC_PATH, "w", encoding="utf-8") as fh:
        json.dump(spec, fh, ensure_ascii=False)
    proc = subprocess.run(
        [PY, os.path.join(PLUGIN, "scripts", kernel + ".py"), "--spec", SPEC_PATH],
        cwd=PLUGIN, capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=600)
    text = ((proc.stdout or "") + (proc.stderr or "")).strip()
    try:
        return json.loads(text.splitlines()[-1])
    except Exception:
        return {"ok": None, "error": "输出不是 JSON：%r" % text[:300]}


def has_warning(value, key):
    return any(key in item for item in (value.get("warnings") or []))


def failed_checks(value):
    return [item["name"] for item in (value.get("checks") or []) if not item.get("pass")]


# ---------------------------------------------------------------- 缺陷 1
x = [0.0] * 5000
for i in range(0, 5000, 7):
    x[i] = float((i % 13) - 6)

value = run("signal", {"op": "ztransform", "x": x, "at": [0.7]})
atan = (value.get("data") or {}).get("at") or [{}]
ref = sum(cmath.exp(-1j * 0.7 * float(n)) * x[n] for n in range(len(x)))
on_grid = run("signal", {"op": "ztransform", "x": [1, 2, 3],
                         "at": [math.pi / 2]})
check("缺陷1 ztransform 任意 ω：ok=true + 跳过 FFT 对照 warning + 值正确；网格上仍双算法复核",
      value.get("ok") is True
      and has_warning(value, "跳过 FFT 采样对照")
      and abs(atan[0].get("abs_X", 0) - 14.16782377) < 1e-6
      and abs(atan[0].get("re_im", [0, 0])[0] - ref.real) < 1e-6
      and abs(atan[0].get("re_im", [0, 0])[1] - ref.imag) < 1e-6
      and on_grid.get("ok") is True
      and any("DTFT 双算法" in item["name"] for item in (on_grid.get("checks") or [])
              if item.get("pass")),
      "abs_X=%s（独立 DTFT |X|=%.8f）；网格上 checks=%d 项"
      % (atan[0].get("abs_X"), abs(ref), len(on_grid.get("checks") or [])))

# ---------------------------------------------------------------- 缺陷 2
signal_fail = run("signal", {"op": "fourier_transform", "expr": "exp(t)",
                             "t_min": 0, "t_max": 2, "w_max": 5})
symbolic_fail = run("symbolic", {"op": "integrate", "expr": "exp(-1000000*x)",
                                 "var": "x", "limits": [0, 1]})

hard_fail = [
    ("ztransform 70000 点", run("signal", {"op": "ztransform",
                                           "x": [1] * 70000, "at": [0]}), "65536"),
    ("ilaplace 1/(s**6+1)", run("symbolic", {"op": "ilaplace",
                                             "expr": "1/(s**6+1)"}), "次数"),
    ("channel_coding 1e6 bits", run("comm", {"op": "channel_coding",
                                             "kind": "hamming",
                                             "bits": [0] * 1000000}), "65536"),
]
check("缺陷2 答案在、复核挂→ok=true+warning（signal/symbolic 一致）；真失败仍 ok=false",
      (signal_fail.get("ok") is True and failed_checks(signal_fail)
       and has_warning(signal_fail, "复核未通过"))
      and (symbolic_fail.get("ok") is True and failed_checks(symbolic_fail)
           and has_warning(symbolic_fail, "复核未通过"))
      and all(item.get("ok") is False and expect in str(item.get("error"))
              and "\n" not in str(item.get("error"))
              for _, item, expect in hard_fail),
      "signal 红 %d 项 / symbolic 红 %d 项；超界 3 例均 ok=false"
      % (len(failed_checks(signal_fail)), len(failed_checks(symbolic_fail))))

# ---------------------------------------------------------------- 缺陷 3
int1 = run("symbolic", {"op": "integrate", "expr": "exp(-1000*t)",
                        "var": "t", "limits": [0, "oo"]})
int2 = run("symbolic", {"op": "integrate", "expr": "1/(1+t**2)",
                        "var": "t", "limits": [0, "oo"]})
ints_ok = (int1.get("ok") is True and int2.get("ok") is True
           and not has_warning(int1, "复核未通过")
           and not has_warning(int2, "复核未通过")
           and int1.get("exact") == ["1/1000"]
           and int2.get("exact") == ["pi/2"])
check("缺陷3 无穷限积分：ok=true、无'复核未通过'、exact 不变",
      ints_ok,
      "exact=%r / %r；warnings=%r / %r"
      % (int1.get("exact"), int2.get("exact"),
         int1.get("warnings"), int2.get("warnings")))

# ---------------------------------------------------------------- 缺陷 4
big = run("rf", {"op": "array_factor", "n_elements": 256,
                 "d_over_lambda": 0.5, "beta_deg": 0})
small = run("rf", {"op": "array_factor", "n_elements": 8,
                   "d_over_lambda": 0.5, "beta_deg": 0})
big_sll = (big.get("data") or {}).get("sll_db")
small_sll = (small.get("data") or {}).get("sll_db")
check("缺陷4 n=256：sll_db 置空 + warning；n=8 仍给数（≈ −13.4）",
      big.get("ok") is True and big_sll is None
      and has_warning(big, "sll_db 不可信已置空")
      and small_sll is not None and -14.5 < small_sll < -12.5,
      "n=256 sll_db=%r（warning 在）/ n=8 sll_db=%.4f" % (big_sll, small_sll))

# ---------------------------------------------------------------- 缺陷 5
bad_keys = run("ee", {"op": "mna", "ground": "0", "elements": [
    {"type": "V", "name": "V1", "n1": 1, "n2": 0, "value": 10},
    {"type": "R", "name": "R1", "n1": 1, "n2": 2, "value": 3000},
    {"type": "R", "name": "R2", "n1": 2, "n2": 0, "value": 7000}]})
good_keys = run("ee", {"op": "mna", "ground": "0", "elements": [
    {"type": "V", "name": "V1", "nodes": [1, 0], "value": 10},
    {"type": "R", "name": "R1", "nodes": [1, 2], "value": 3000},
    {"type": "R", "name": "R2", "nodes": [2, 0], "value": 7000}]})
err = str(bad_keys.get("error"))
check("缺陷5 元件键名写错：点名未知键 'n1'（可用：…）",
      bad_keys.get("ok") is False and "未知键 'n1'" in err and "可用：" in err
      and "必须接 2 个不同节点" not in err
      and good_keys.get("ok") is True,
      err[:100])

# ---------------------------------------------------------------- 缺陷 6
coding = run("comm", {"op": "channel_coding", "kind": "hamming",
                      "bits": [1, 0, 1, 1]})
data = coding.get("data") or {}
check("缺陷6 伴随式是输入码字的（[0,0,0]），码字不变，note 不再写 G=[I4|P]",
      data.get("codeword") == [0, 1, 1, 0, 0, 1, 1]
      and data.get("syndrome") == [0, 0, 0]
      and "G=[I4|P]" not in str(data.get("note")),
      "syndrome=%r codeword=%r" % (data.get("syndrome"), data.get("codeword")))

# ---------------------------------------------------------------- 汇总
print("=" * 78)
print("共 %d 项检查，%d 项失败（1.1.01 六条缺陷回归）" % (CHECKS, len(FAILURES)))
if FAILURES:
    for name in FAILURES:
        print("  - " + name)
sys.exit(1 if FAILURES else 0)
