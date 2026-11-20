#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""viz_schematic 离线自测（M2.5）：网表→原理图渲染 + MNA 红色标注 + 防呆。

跑法：
    python test/cases/schematic_cases.py
    # 无 matplotlib 的降级解释器：电路图没有 Pillow 降级路径，只要求可读报错
    python test/cases/schematic_cases.py --expect-no-mpl

判据与 semi_cases 同款：算对 + 复核全过；错误类用例要求可读中文（无 traceback）。
渲染产物落 test/out/schematic/（PNG+SVG），供人工抽查与 verify_cases 亮度检查。
"""

import json
import os
import subprocess
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.dirname(os.path.dirname(HERE))
SCRIPT = os.path.join(PLUGIN, "scripts", "schematic.py")
OUT_DIR = os.path.join(HERE, "out", "schematic")
EXPECT_NO_MPL = "--expect-no-mpl" in sys.argv

CHECKS = 0
FAILURES = []


def check(name, ok, note=""):
    global CHECKS
    CHECKS += 1
    if not ok:
        FAILURES.append(name)
    print("%-4s %-58s %s" % ("PASS" if ok else "FAIL", name, str(note)[:110]))


MECH_NO_PIPE = os.environ.get("MECH_NO_PIPE") not in (None, "", "0")


def _run_cli(argv):
    """跑子进程并返回 (stdout, stderr)。

    MECH_NO_PIPE=1：本机 shell 沙箱禁 CreatePipe（capture_output 会 WinError 5），
    改走临时文件重定向再读回——两条路径的 stdout 语义完全一致。
    """
    if MECH_NO_PIPE:
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            stdout_path = os.path.join(tmp, "stdout.txt")
            stderr_path = os.path.join(tmp, "stderr.txt")
            with open(stdout_path, "w", encoding="utf-8") as fo, \
                    open(stderr_path, "w", encoding="utf-8") as fe:
                proc = subprocess.run(argv, stdout=fo, stderr=fe)
            with open(stdout_path, "r", encoding="utf-8", errors="replace") as handle:
                stdout = handle.read()
            with open(stderr_path, "r", encoding="utf-8", errors="replace") as handle:
                stderr = handle.read()
            return stdout, stderr
    proc = subprocess.run(argv, capture_output=True, text=True,
                          encoding="utf-8", errors="replace")
    return proc.stdout or "", proc.stderr or ""


def run_spec(spec):
    """调内核，stdout 必须是单个 JSON。"""
    payload = json.dumps(spec, ensure_ascii=False)
    stdout, stderr = _run_cli([sys.executable, SCRIPT, "--spec-json", payload])
    lines = [line for line in (stdout or "").strip().splitlines() if line.strip()]
    if len(lines) != 1:
        return {"ok": False, "error": "stdout 不是单个 JSON（%d 行）" % len(lines)}, stderr or ""
    try:
        return json.loads(lines[0]), stderr or ""
    except Exception as exc:
        return {"ok": False, "error": "stdout 不是合法 JSON（%s）" % exc}, stderr or ""


def run_ok(name, spec, verify=None):
    """正常类用例：ok=True、checks 全过；verify(spec 结果) 再断言细节。"""
    value, stderr = run_spec(spec)
    if not value.get("ok"):
        check(name, False, "内核报错：%s" % str(value.get("error"))[:110])
        return value
    failed = [item for item in value.get("checks", []) if not item.get("pass")]
    if failed:
        check(name, False, "复核未过：%s" % json.dumps(failed, ensure_ascii=False)[:110])
        return value
    note = ""
    if verify is not None:
        try:
            good, note = verify(value)
        except Exception as exc:
            check(name, False, "校验抛异常：%s" % exc)
            return value
        if not good:
            check(name, False, note)
            return value
    check(name, True, note)
    return value


def run_err(name, spec, expect):
    """错误类用例：ok=False、错误可读（含 expect 片段、无换行 traceback）。"""
    value, _ = run_spec(spec)
    error = str(value.get("error"))
    check(name, value.get("ok") is False and expect in error and "\n" not in error,
          error[:110])


# ---------------------------------------------------------------------------
# 0) 降级解释器：没有 matplotlib 就要求可读报错（没有 Pillow 降级路径，如实拒绝）
# ---------------------------------------------------------------------------
if EXPECT_NO_MPL:
    try:
        import matplotlib  # noqa: F401
        HAS_MPL = True
    except Exception:
        HAS_MPL = False
    if HAS_MPL:
        # 被 run_all 用「无 matplotlib 解释器」调起才有意义；解释器其实带 matplotlib 时按约定跳过
        print("SKIP：该解释器有 matplotlib，无降级拒绝可验（exit 2）")
        sys.exit(2)
    value, _ = run_spec({"out": os.path.join(OUT_DIR, "nompl.png"),
                         "backend": "mpl",
                         "netlist": [{"type": "V", "name": "V1", "nodes": ["a", "0"], "value": 5},
                                     {"type": "R", "name": "R1", "nodes": ["a", "0"], "value": 1000}],
                         "ground": "0"})
    # v1.7.2 说明：本门的题设是"mpl 通道在无 matplotlib 的解释器上可读拒绝"。
    # spec 必须显式 backend=mpl——circuitikz 通道成熟后，auto 路由在无 mpl
    # 解释器上能正常出图（那是产品能力，不是缺陷），旧题设（不指定 backend）
    # 已失效。
    check("无 matplotlib 解释器：mpl 通道可读拒绝（无 Pillow 降级路径）",
          value.get("ok") is False and "matplotlib" in str(value.get("error"))
          and "\n" not in str(value.get("error")),
          str(value.get("error"))[:110])
    print("\n%d 项检查，%d 项失败" % (CHECKS, len(FAILURES)))
    sys.exit(1 if FAILURES else 0)

os.makedirs(OUT_DIR, exist_ok=True)


def out_path(name):
    return os.path.join(OUT_DIR, name)


# ---------------------------------------------------------------------------
# 1) 分压电路（单环 → 矩形自动布局，旗舰用例）+ annotate 红色标注
# ---------------------------------------------------------------------------
divider = {"out": out_path("divider.png"), "title": "分压器（MNA 标注）", "ground": "0",
           # v1.8.0 D1/F4：红 MNA 标注是 mpl 兼容通道的能力，auto=circuitikz 不再静默
           # 回退 —— 显式声明 backend（本文件这些用例就是在验 mpl 通道特性）
           "backend": "mpl",
           "netlist": [{"type": "V", "name": "V1", "nodes": ["n1", "0"], "value": 12},
                       {"type": "R", "name": "R1", "nodes": ["n1", "n2"], "value": "1k"},
                       {"type": "R", "name": "R2", "nodes": ["n2", "0"], "value": "2k"}],
           "annotate": {"voltages": {"n1": 12, "n2": 8}, "currents": {"R1": 0.004, "R2": 0.004}}}
value = run_ok("分压器：单环矩形布局 + 红色标注（PNG+SVG 落盘）", divider,
               lambda v: (v["data"]["layout"] == "cycle-rectangle"
                          and v["data"]["annotated_voltages"] == 2
                          and v["data"]["annotated_currents"] == 2
                          and os.path.isfile(v["svg"]) and os.path.getsize(v["svg"]) > 500
                          and v["width"] > 300 and v["height"] > 300,
                          "layout=%s %dx%d" % (v["data"]["layout"], v["width"], v["height"])))

# ---------------------------------------------------------------------------
# 2) RC 低通 / RL 串联 / 半波整流（单环自动布局，覆盖 C / L / D / VAC）
# ---------------------------------------------------------------------------
run_ok("RC 低通：V+R+C 单环自动布局（C 覆盖）",
       {"out": out_path("rc_lowpass.png"), "ground": "0", "backend": "mpl",
        "netlist": [{"type": "V", "name": "Vin", "nodes": ["in", "0"], "value": "5V"},
                    {"type": "R", "name": "R1", "nodes": ["in", "out"], "value": "1k"},
                    {"type": "C", "name": "C1", "nodes": ["out", "0"], "value": "100n"}]},
       lambda v: (v["data"]["layout"] == "cycle-rectangle" and sorted(v["kinds"]) == ["C", "R", "V"],
                  "kinds=%s" % v["kinds"]))

run_ok("RL 串联：V+L+R 单环自动布局（L 覆盖）",
       {"out": out_path("rl_series.png"), "ground": "0", "backend": "mpl",
        "netlist": [{"type": "V", "name": "Vin", "nodes": ["in", "0"], "value": 5},
                    {"type": "L", "name": "L1", "nodes": ["in", "out"], "value": "10m"},
                    {"type": "R", "name": "RL", "nodes": ["out", "0"], "value": 50}]},
       lambda v: (v["data"]["layout"] == "cycle-rectangle" and sorted(v["kinds"]) == ["L", "R", "V"],
                  "kinds=%s" % v["kinds"]))

run_ok("半波整流：VAC+D+RL 单环自动布局（D/VAC 覆盖，D 阳极→阴极）",
       {"out": out_path("rectifier.png"), "ground": "0", "backend": "mpl",
        "netlist": [{"type": "VAC", "name": "Vac", "nodes": ["a", "0"], "value": "12V"},
                    {"type": "D", "name": "D1", "nodes": ["a", "b"]},
                    {"type": "R", "name": "RL", "nodes": ["b", "0"], "value": "100"}]},
       lambda v: (v["data"]["layout"] == "cycle-rectangle" and sorted(v["kinds"]) == ["D", "R", "VAC"],
                  "kinds=%s" % v["kinds"]))

# ---------------------------------------------------------------------------
# 3) CE 放大器（显式坐标 + at + via；Q 覆盖）
# ---------------------------------------------------------------------------
ce = {"out": out_path("ce_amp.png"), "title": "CE 放大器（显式坐标）", "ground": "0",
      "backend": "mpl",   # 显式坐标/v1 布局键 = mpl 兼容通道能力（v1.8.0 D1/F4）
      "nodes": {"0": [6, 0], "vcc": [0, 4], "b": [3, 4], "c": [4, 5], "out": [8, 3]},
      "netlist": [{"type": "V", "name": "VCC", "nodes": ["vcc", "0"], "value": 12, "via": [0, 0]},
                  {"type": "R", "name": "R1", "nodes": ["vcc", "b"], "value": "47k"},
                  {"type": "R", "name": "R2", "nodes": ["b", "0"], "value": "10k"},
                  {"type": "Q", "name": "Q1", "nodes": ["c", "b", "0"], "polarity": "npn", "at": [4.5, 2.6]},
                  {"type": "R", "name": "RC", "nodes": ["vcc", "c"], "value": "3.3k", "via": [0, 5]},
                  {"type": "C", "name": "C2", "nodes": ["c", "out"], "value": "10u"},
                  {"type": "R", "name": "RL", "nodes": ["out", "0"], "value": "10k", "via": [8, 0]}],
      "annotate": {"voltages": {"b": 2.1, "c": 6.5}, "currents": {"RC": 0.0017}}}
run_ok("CE 放大器：显式坐标 + BJT at + L 形 via（Q 覆盖）", ce,
       lambda v: (v["data"]["layout"] == "explicit" and "Q" in v["data"]["types"]
                  and v["data"]["annotated_voltages"] == 2,
                  "types=%s" % v["data"]["types"]))

# ---------------------------------------------------------------------------
# 4) CS 放大器（NMOS；M 覆盖）
# ---------------------------------------------------------------------------
cs = {"out": out_path("cs_amp.png"), "title": "CS 放大器（NMOS）", "ground": "0",
      "backend": "mpl",   # 显式坐标（v1.8.0 D1/F4）
      "nodes": {"0": [4.5, 0], "vdd": [0, 4], "g": [3, 3], "d": [5, 4.6], "s": [5, 1.2]},
      "netlist": [{"type": "V", "name": "VDD", "nodes": ["vdd", "0"], "value": 12},
                  {"type": "R", "name": "RD", "nodes": ["vdd", "d"], "value": "3.3k", "via": [0, 4.6]},
                  {"type": "R", "name": "R1", "nodes": ["vdd", "g"], "value": "200k", "via": [3, 4]},
                  {"type": "R", "name": "R2", "nodes": ["g", "0"], "value": "100k"},
                  {"type": "M", "name": "M1", "nodes": ["d", "g", "s"], "polarity": "nmos", "at": [5, 2.6]},
                  {"type": "R", "name": "RS", "nodes": ["s", "0"], "value": "1k", "via": [5.6, 0]}],
      "annotate": {"voltages": {"g": 4.0, "s": 1.0}, "currents": {"RD": 0.001}}}
run_ok("CS 放大器：NMOS 徽章 + 栅极分压（M 覆盖）", cs,
       lambda v: (v["data"]["layout"] == "explicit" and "M" in v["data"]["types"],
                  "types=%s" % v["data"]["types"]))

# ---------------------------------------------------------------------------
# 5) 反相放大器（理想运放；U 覆盖；in1=−反相、in2=+同相）
# ---------------------------------------------------------------------------
opamp = {"out": out_path("opamp_inv.png"), "title": "反相放大器", "ground": "0",
         "backend": "mpl",   # 显式坐标（v1.8.0 D1/F4）
         "nodes": {"0": [2, 0], "vin": [0, 3], "n1": [2, 3], "out": [7, 1.5]},
         "netlist": [{"type": "V", "name": "Vin", "nodes": ["vin", "0"], "value": 1, "via": [0, 0]},
                     {"type": "R", "name": "R1", "nodes": ["vin", "n1"], "value": "1k"},
                     {"type": "U", "name": "U1", "nodes": ["n1", "0", "out"], "at": [4.5, 0.8]},
                     {"type": "R", "name": "Rf", "nodes": ["n1", "out"], "value": "10k", "via": [7, 3]},
                     {"type": "R", "name": "RL", "nodes": ["out", "0"], "value": "2k", "via": [7, 0]}],
         "annotate": {"voltages": {"n1": 0, "out": -10}, "currents": {"R1": 0.001}}}
run_ok("反相放大器：运放 in1(−)/in2(+) 引脚语义 + 反馈（U 覆盖）", opamp,
       lambda v: (v["data"]["layout"] == "explicit" and "U" in v["data"]["types"],
                  "types=%s" % v["data"]["types"]))

# ---------------------------------------------------------------------------
# 6) 计算联动：ee_analyze op=mna 的真实返回喂给 ee_result（红线标注自动对号）
# ---------------------------------------------------------------------------
EE = os.path.join(PLUGIN, "scripts", "ee.py")
mna_spec = {"op": "mna", "ground": "0",
            "elements": [{"type": "V", "name": "V1", "nodes": ["n1", "0"], "value": 12},
                         {"type": "R", "name": "R1", "nodes": ["n1", "n2"], "value": 1000},
                         {"type": "R", "name": "R2", "nodes": ["n2", "0"], "value": 2000}]}
stdout, stderr = _run_cli([sys.executable, EE, "--spec-json", json.dumps(mna_spec)])
ee_result = json.loads([line for line in (stdout or "").strip().splitlines()
                        if line.strip()][0])
v_n2 = ee_result["data"]["voltages"]["n2"]
i_r1 = [item for item in ee_result["data"]["elements"] if item["name"] == "R1"][0]["current"]
run_ok("计算联动：ee_analyze op=mna 结果原样喂 ee_result（电压/电流自动对号）",
       {"out": out_path("mna_link.png"), "title": "ee_analyze 联动", "ground": "0",
        "backend": "mpl",   # ee_result 红 MNA 标注 = mpl 兼容通道（v1.8.0 D1/F4）
        "netlist": mna_spec["elements"],
        "ee_result": ee_result},
       lambda v: (v["data"]["annotated_voltages"] == 3 and v["data"]["annotated_currents"] == 3
                  and abs(v_n2 - 8.0) < 1e-9 and abs(i_r1 - 0.004) < 1e-12,
                  "n2=%.4gV（期望 8V）i_R1=%.4gA（期望 4mA）" % (v_n2, i_r1)))

# ee_result 缺 data 时如实警告，不编造
value, _ = run_spec({"out": out_path("mna_bad.png"), "ground": "0",
                     "backend": "mpl",   # v1.8.0 D1/F4
                     "netlist": mna_spec["elements"], "ee_result": {"ok": True}})
check("ee_result 缺 data.voltages/elements → 如实警告（不编造）",
      value.get("ok") is True and any("没找到" in item for item in value.get("warnings", [])),
      str(value.get("warnings"))[:110])

# annotate 引用不存在的节点/元件 → 警告并忽略
value, _ = run_spec({"out": out_path("anno_bad.png"), "ground": "0",
                     "backend": "mpl",   # v1.8.0 D1/F4
                     "netlist": mna_spec["elements"],
                     "annotate": {"voltages": {"n1": 12, "幽灵": 1}, "currents": {"R9": 1}}})
check("标注引用不存在的节点/元件 → 警告并忽略（不静默）",
      value.get("ok") is True
      and sum("不存在" in item for item in value.get("warnings", [])) == 2
      and value["data"]["annotated_voltages"] == 1,
      str(value.get("warnings"))[:110])

# ---------------------------------------------------------------------------
# 7) 防呆：悬空 / 不连通 / 未知元件 / 重名 / 值非法 / 布局边界
# ---------------------------------------------------------------------------
run_err("悬空节点给可读错误（指出节点与元件 + open_ports 逃生口）",
        {"out": out_path("e1.png"), "ground": "0",
         "netlist": [{"type": "V", "name": "V1", "nodes": ["n1", "0"], "value": 5},
                     {"type": "R", "name": "R1", "nodes": ["n1", "n2"], "value": 1000}]},
        "悬空")

run_err("网表不连通（两个孤岛）给可读错误并列出孤岛",
        {"out": out_path("e2.png"), "ground": "0",
         "netlist": [{"type": "V", "name": "V1", "nodes": ["a", "0"], "value": 5},
                     {"type": "R", "name": "R1", "nodes": ["b", "c"], "value": 1000}]},
        "不连通")

run_err("未知元件类型给可读错误（列出支持的类型）",
        {"out": out_path("e3.png"), "ground": "0",
         "netlist": [{"type": "X", "name": "X1", "nodes": ["a", "0"], "value": 5}]},
        "未知元件类型")

run_err("元件名重复给可读错误",
        {"out": out_path("e4.png"), "ground": "0",
         "netlist": [{"type": "R", "name": "R1", "nodes": ["a", "0"], "value": 1000},
                     {"type": "R", "name": "R1", "nodes": ["a", "b"], "value": 1000}]},
        "重复")

run_err("R ≤ 0 给可读错误",
        {"out": out_path("e5.png"), "ground": "0",
         "netlist": [{"type": "R", "name": "R1", "nodes": ["a", "0"], "value": 0}]},
        "> 0")

run_err("非法值字符串给可读错误（m/M 词头提示）",
        {"out": out_path("e6.png"), "ground": "0",
         "netlist": [{"type": "R", "name": "R1", "nodes": ["a", "0"], "value": "1千欧"}]},
        "看不懂")

# 非单环（R2∥R3 并联在 n2-0 之间）：v1 布局器只会拒绝并指路，v2 引擎能做多支路
# 自动布局。两种结果都允许，但**不允许悄悄画出重叠图**：拒答必须可读且给出下一步；
# 出图必须 lint 全绿、PNG 真的落盘。判据随引擎能力演进，底线不变。
_v7_spec = {"out": out_path("e7.png"), "ground": "0",
            "netlist": [{"type": "V", "name": "V1", "nodes": ["n1", "0"], "value": 12},
                        {"type": "R", "name": "R1", "nodes": ["n1", "n2"], "value": 1000},
                        {"type": "R", "name": "R2", "nodes": ["n2", "0"], "value": 2000},
                        {"type": "R", "name": "R3", "nodes": ["n2", "0"], "value": 2000}]}
_v7, _ = run_spec(_v7_spec)
_v7_error = str(_v7.get("error") or "")
_v7_lint = ((_v7.get("data") or {}).get("layout_lint") or {})
_v7_refused = (_v7.get("ok") is False and "nodes 显式坐标" in _v7_error)
_v7_drawn = (_v7.get("ok") is True and bool(_v7_lint.get("ok"))
             and os.path.isfile(_v7_spec["out"]))
check("非单环（并联支路）→ 可读拒答指路，或出图且 lint 全绿（不硬画不重叠）",
      _v7_refused or _v7_drawn,
      ("拒答：" + _v7_error[:90]) if _v7.get("ok") is False
      else ("出图：lint ok=%s findings=%s" % (_v7_lint.get("ok"), _v7_lint.get("findings"))))

run_err("nodes 显式坐标缺节点 → 可读错误（列出缺谁）",
        {"out": out_path("e8.png"), "ground": "0", "backend": "mpl",
         "nodes": {"0": [0, 0]},
         "netlist": [{"type": "V", "name": "V1", "nodes": ["a", "0"], "value": 5},
                     {"type": "R", "name": "R1", "nodes": ["a", "0"], "value": 1000}]},
        "缺这些节点")

run_err("via 与终点不对齐 → 可读错误",
        {"out": out_path("e9.png"), "ground": "0", "backend": "mpl",
         "nodes": {"0": [0, 0], "a": [0, 3], "b": [3, 1]},
         "netlist": [{"type": "V", "name": "V1", "nodes": ["a", "0"], "value": 5},
                     {"type": "R", "name": "R1", "nodes": ["a", "b"], "value": 1000, "via": [2, 2]},
                     {"type": "R", "name": "R2", "nodes": ["b", "0"], "value": 1000, "via": [3, 0]}]},
        "对齐")

run_err("ground 指定不存在的节点 → 可读错误",
        {"out": out_path("e10.png"), "ground": "gnd_x",
         "netlist": [{"type": "V", "name": "V1", "nodes": ["a", "0"], "value": 5}]},
        "不在网表节点里")

# open_ports=true：悬空放行 + 警告（不静默）
value, _ = run_spec({"out": out_path("open_port.png"), "ground": "0", "open_ports": True,
                     "backend": "mpl",   # 显式坐标（v1.8.0 D1/F4）
                     "nodes": {"0": [0, 0], "n1": [0, 3], "n2": [3, 3]},
                     "netlist": [{"type": "V", "name": "V1", "nodes": ["n1", "0"], "value": 5},
                                 {"type": "R", "name": "R1", "nodes": ["n1", "n2"], "value": 1000}]})
check("open_ports=true：悬空放行且写警告（如实不静默）",
      value.get("ok") is True and any("开路端" in item for item in value.get("warnings", [])),
      str(value.get("warnings"))[:110])

# 量级哨兵：电压 5000 V → 警告（v1 schemdraw 通道专属：量级哨兵在 v1 解析层）
value, _ = run_spec({"out": out_path("sentinel.png"), "ground": "0", "backend": "mpl",
                     "netlist": [{"type": "V", "name": "HV", "nodes": ["a", "0"], "value": 5000},
                                 {"type": "R", "name": "R1", "nodes": ["a", "0"], "value": 1000}]})
check("电压 5000 V 触发量级哨兵（m/M 词头混写防护）",
      value.get("ok") is True and any("量级哨兵" in item for item in value.get("warnings", [])),
      str(value.get("warnings"))[:110])

# 同节点对并联自动偏移（第二条件并列支路）
run_ok("同节点对并联（V∥R）：自动偏移成并列支路，不重叠不报错",
       {"out": out_path("parallel.png"), "ground": "0",
        "netlist": [{"type": "V", "name": "V1", "nodes": ["a", "0"], "value": 5},
                    {"type": "R", "name": "R1", "nodes": ["a", "0"], "value": 1000}]},
       lambda v: (v.get("ok"), "offsets 生效" ))

# 中文标题：stderr 不允许出现缺字形警告（字体链复用 viz_figure）
_, stderr = run_spec({"out": out_path("cjk_title.png"), "title": "中文标题：戴维南等效电路 μΩ",
                      "ground": "0",
                      "netlist": [{"type": "V", "name": "V1", "nodes": ["a", "0"], "value": 5},
                                  {"type": "R", "name": "R1", "nodes": ["a", "0"], "value": 1000}]})
check("中文/希腊字母标题无缺字形警告（stderr 干净）", "missing from font" not in (stderr or ""),
      (stderr or "stderr 干净")[:110])

# ---------------------------------------------------------------------------
# v1.10.0 T5-D9：mpl 通道两处真穿字（G4 Vin2 / G19 R1a）——R26 墨迹净距 ≥2.0pt
# ---------------------------------------------------------------------------
try:
    sys.path.insert(0, os.path.join(PLUGIN, "tools"))
    import sch_lint
    import schematic_specs as _specs
    for cid in ("G4", "G19"):
        spec = dict(_specs.GOLDEN[cid])
        spec["out"] = out_path("d9_%s.png" % cid)
        spec["backend"] = "mpl"
        value, _ = run_spec(spec)
        if not value.get("ok"):
            check("D9 %s mpl 渲染" % cid, False, str(value.get("error"))[:110])
            continue
        row = {"id": cid, "ok": True, "error": None, "png": spec["out"],
               "width": value.get("width"), "height": value.get("height")}
        findings, measured = sch_lint.lint_one(cid, row, OUT_DIR)
        bad26 = [f for f in findings if f["code"] == "R26" and not f["ok"]]
        bad12 = [f for f in findings if f["code"] == "R12" and not f["ok"]]
        check("D9 %s R26 墨迹离线 ≥2.0pt" % cid, not bad26,
              "clear=%s" % (measured.get("label_on_wire_clear") or "0"))
        check("D9 %s R12 不新增" % cid, not bad12, "%d 对" % len(bad12))
except Exception as exc:  # 判据自身出错不许静默
    check("D9 mpl 穿字回归", False, "%s: %s" % (type(exc).__name__, exc))

# ---------------------------------------------------------------------------
# 汇总
# ---------------------------------------------------------------------------
print("\n%d 项检查，%d 项失败" % (CHECKS, len(FAILURES)))
if FAILURES:
    print("失败项：")
    for name in FAILURES:
        print("  - %s" % name)
sys.exit(1 if FAILURES else 0)
