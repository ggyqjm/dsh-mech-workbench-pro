#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""v1.5 C 批专项自测（C1–C4）。不进 run_all（与 v15_a_cases 同口径）。

  C1：15 个内核 --list-ops 在 GBK 环境（清空 PYTHONIOENCODING/PYTHONUTF8）下全部 exit 0
      ——钉死 B4 的 stdout/stderr reconfigure，新增内核漏配即红。
  C2：hf:mixer 增益字段带口径（gain_power_meas_db / gain_voltage_model_db），旧名退场。
  C3：level_interface 非法电平族给近名提示（cmos3v3 → 你可能想用：lvcmos33）。
  C4：ic:dft 解析式单调断言（ln(1−FC)=k·ln(1−p)，2k 倍深，log 域不经 1−x），
      未饱和/饱和两口径都过。
"""
import json
import math
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.dirname(os.path.dirname(HERE))
SCRIPTS = os.path.join(PLUGIN, "scripts")
PY = sys.executable

sys.path.insert(0, SCRIPTS)
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

KERNELS = ["ee", "semi", "signal", "rf", "symbolic", "comm", "mcu", "concept", "em",
           "dsp", "analog", "process", "digital", "ic", "hf"]

_results = []


def check(name, cond, note=""):
    _results.append((name, bool(cond), note))
    print("    %s  %s%s" % ("PASS" if cond else "FAIL", name,
                            ("  — " + str(note) if note and not cond else "")))


# --------------------------------------------------------------------------
print("[C1] 15 内核 --list-ops 在 GBK 环境（PYTHONIOENCODING/PYTHONUTF8 清空）全部 exit 0")
env = {k: v for k, v in os.environ.items()
       if k not in ("PYTHONIOENCODING", "PYTHONUTF8", "PYTHONLEGACYWINDOWSSTDIO")}
for kernel in KERNELS:
    script = os.path.join(SCRIPTS, "%s.py" % kernel)
    # 只关心退出码：stdout/stderr 走 DEVNULL（无管道权限问题、无临时文件）
    done = subprocess.run([PY, "-X", "utf8", script, "--list-ops"],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                          cwd=PLUGIN, env=env, timeout=180)
    check("C1 %s --list-ops exit 0" % kernel, done.returncode == 0,
          "rc=%d" % done.returncode)

# --------------------------------------------------------------------------
print("[C2] hf:mixer 增益字段口径改名")
import hf  # noqa: E402

payload = hf.dispatch({"op": "mixer", "f_rf_hz": 1e7, "f_lo_hz": 1.55e7, "p_rf_dbm": -20,
                       "p_if_dbm": -23, "gm_s": 0.005, "r_load_ohm": 1000})
d = payload.get("data") or {}
check("C2 新字段 gain_power_meas_db（功率口径实测）",
       "gain_power_meas_db" in d and abs(d["gain_power_meas_db"] + 3.0) < 1e-9,
       json.dumps({k: d.get(k) for k in d if "gain" in k}, ensure_ascii=False))
check("C2 新字段 gain_voltage_model_db（理想无损上限）",
       "gain_voltage_model_db" in d
       and abs(d["gain_voltage_model_db"] - 20 * math.log10(2 / math.pi * 5)) < 1e-9)
check("C2 旧字段退场", "gain_meas_power_db" not in d and "gain_model_ideal_db" not in d
       and "gain_meas_db" not in d and "gain_model_db" not in d)
check("C2 note 写明口径与上限语义",
       "理想无损上限" in (d.get("note") or "") and "失配/损耗" in (d.get("note") or ""))

# --------------------------------------------------------------------------
print("[C3] level_interface 近名提示")
import digital  # noqa: E402

try:
    digital.dispatch({"op": "level_interface", "driver": "cmos3v3", "receiver": "lvcmos33"})
    check("C3 cmos3v3 必须报错", False, "没有报错")
except digital.SpecError as exc:
    text = str(exc)
    check("C3 报错列出合法值", "lvcmos33" in text and "ttl5v" in text, text[:120])
    check("C3 近名提示指向 lvcmos33", "你可能想用" in text and "lvcmos33" in text, text[:160])

# --------------------------------------------------------------------------
print("[C4] ic:dft 解析式单调断言")
import ic  # noqa: E402

for label, spec in (
    ("未饱和", {"op": "dft", "n_gates": 500, "n_ff": 50, "p_detect": 0.1, "patterns": 10}),
    ("饱和", {"op": "dft", "n_gates": 500, "n_ff": 50, "p_detect": 0.5, "patterns": 200}),
):
    payload = ic.dispatch(spec)
    checks = payload.get("checks") or []
    hit = [c for c in checks if "解析式单调" in c.get("name", "")]
    check("C4 %s：解析式单调 check 存在且通过" % label,
          len(hit) == 1 and hit[0].get("pass") is True,
          json.dumps(hit, ensure_ascii=False)[:180])
    if label == "饱和":
        check("C4 饱和：note 声明 log 域成立（下溢非失效）",
              bool(hit) and "log 域" in hit[0].get("note", ""),
              hit and hit[0].get("note", ""))

# ==========================================================================
bad = [item for item in _results if not item[1]]
print("=" * 78)
print("v1.5 C 批专项自测：共 %d 项检查，失败 %d 项" % (len(_results), len(bad)))
sys.exit(1 if bad else 0)
