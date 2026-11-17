#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""v1.8.0 C4.3 失败要大声：引擎/依赖缺失必须报明确错误码，不许静默降级出图。

用例（任务书 §4.3）：
  L1  tectonic 缺失（$MECH_TECTONIC 指向不存在路径，不动共享文件、无并发竞态）：
      backend=auto 的原理图渲染必须 ok=false 且错误码 tex_engine_missing；
      不得静默回退 mpl-grid 出图（F4：v1.7.9 行为 = ok:true + mpl-grid，红）。
  L1b tectonic 在位时 auto 渲染不受影响（哨兵不误伤）。
  L2  显式 backend="mpl"（兼容通道，D 任务裁决保留）：仍可渲染，且输出必须带
      "兼容通道"声明（质量低于主通道 tikz/circuitikz）。
  L3  sympy 缺失：求解类的 sympy 降级诚实性由 symbolic_cases.py（精确/强制降级
      双路径）与 pylibs_purity_cases.py 把守；交付副本上的物理删除验证见 REPORT。

运行：python test/cases/fail_loud_cases.py
"""

import json
import os
import subprocess
import sys
import time

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
SCRIPTS = os.path.join(ROOT, "scripts")

RESULTS = []


def record(name, passed, note=""):
    RESULTS.append((name, bool(passed), note))
    print("%-4s %-58s %s" % ("PASS" if passed else "FAIL", name, str(note)[:110]))


def render_spec(spec_extra, out_png, env_extra=None):
    sys.path.insert(0, os.path.join(ROOT, "test", "cases"))
    from schematic_specs import GOLDEN
    spec = dict(GOLDEN["G1"])
    spec.update(spec_extra)
    spec["out"] = out_png
    spec.setdefault("backend", "auto")
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith("MECH_")
           and k not in ("PYTHONPATH", "PYTHONHOME", "DSH_VIZ_PYTHON",
                         "TECTONIC_CACHE_DIR", "TEMP", "TMP")}
    env["PYTHONIOENCODING"] = "utf-8"
    env.update(env_extra or {})
    proc = subprocess.run([sys.executable, os.path.join(SCRIPTS, "schematic.py"),
                           "--spec-json", json.dumps(spec, ensure_ascii=False)],
                          capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=300, shell=False, env=env,
                          cwd=ROOT)
    try:
        return json.loads((proc.stdout or "").strip().splitlines()[-1])
    except Exception:
        return {"ok": False, "error": (proc.stderr or proc.stdout or "")[-200:]}


def main():
    tmp = os.environ.get("TEMP", ".")
    print("[HEAD] %s · C4.3 失败要大声" % subprocess.run(
        ["git", "-C", ROOT, "rev-parse", "--short", "HEAD"], capture_output=True,
        text=True, shell=False).stdout.strip())

    # L1：tectonic 缺失 → 必须报 tex_engine_missing，不许静默降级出图
    # （文件名带时间戳：上一次 ok=true 的旧跑会残留同名 PNG，不能靠它判断）
    stamp = int(time.time() * 1000)
    out = os.path.join(tmp, "fail_loud_no_tectonic_%d.png" % stamp)
    r = render_spec({}, out, {"MECH_TECTONIC": "Z:/certainly/missing/tectonic.exe"})
    err = str(r.get("error") or "")
    loud = (not r.get("ok")) and ("tex_engine_missing" in err
                                  or "tex_engine_missing" in json.dumps(r, ensure_ascii=False))
    no_png = not os.path.isfile(out)
    record("L1 tectonic 缺失 → ok=false + tex_engine_missing + 无图", loud and no_png,
           "ok=%s err=%s png=%s" % (r.get("ok"), err[:90] or "-", no_png))

    # L1b：tectonic 正常时 auto 渲染不受影响（哨兵不误伤）
    out2 = os.path.join(tmp, "fail_loud_ok_path_%d.png" % stamp)
    r2 = render_spec({}, out2)
    record("L1b tectonic 在位 → auto 渲染正常（不误伤）",
           r2.get("ok") and os.path.isfile(out2)
           and str(r2.get("backend")) != "mpl-grid",
           "backend=%s" % r2.get("backend"))

    # L2：显式 backend=mpl（兼容通道）仍可用，且带"兼容通道"声明
    out3 = os.path.join(tmp, "fail_loud_mpl_explicit_%d.png" % stamp)
    r3 = render_spec({"backend": "mpl"}, out3)
    txt = json.dumps(r3, ensure_ascii=False)
    record("L2 显式 backend=mpl 可渲染且带兼容声明",
           r3.get("ok") and os.path.isfile(out3) and ("兼容" in txt),
           "backend=%s 兼容声明=%s" % (r3.get("backend"), "兼容" in txt))

    n_fail = sum(1 for _, ok, _ in RESULTS if not ok)
    print("== 失败大声：%d/%d 通过 ==" % (len(RESULTS) - n_fail, len(RESULTS)))
    sys.exit(1 if n_fail else 0)


if __name__ == "__main__":
    main()
