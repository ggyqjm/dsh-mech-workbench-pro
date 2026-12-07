# -*- coding: utf-8 -*-
"""电工预设离线自测（bode / truth_table / kmap）。

跑法：
    python test/ee_cases.py

覆盖三类断言：
1. 展开正确性：bode 频响与 sympy 独立对照（sympy 从随包 .pylibs 加载）；
   kmap 的 Gray 码布局；truth_table 的行数与报错。
2. 双算法互检：bode 的直接幂和 vs Horner（引擎内建，出现坏值会让用例失败）。
3. 渲染冒烟：三个预设经 figure.py 主入口各出一张 PNG（当前解释器的后端）。
"""
import json
import math
import os
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(PLUGIN, "scripts"))
sys.path.insert(0, os.path.join(PLUGIN, ".pylibs"))

import presets  # noqa: E402
import sympy  # noqa: E402

RESULTS = []


def record(name, passed, detail=""):
    RESULTS.append((name, bool(passed), detail))
    print("%-4s %-56s %s" % ("PASS" if passed else "FAIL", name, detail))


# ---------------------------------------------------------------- bode
spec = {"preset": "bode", "num": [100.0], "den": [1.0, 2.0, 100.0], "wmin": 0.1, "wmax": 1e3,
        "poles": [{"re": -1.0, "im": 9.9499}, {"re": -1.0, "im": -9.9499}]}
built = presets.expand(dict(spec))
axes = built["axes"]
record("bode：幅频/相频双面板，logx 坐标", len(axes) == 2 and all(a["type"] == "logx" for a in axes))
mag = axes[0]["series"][0]
peak_db = max(mag["y"])
peak_w = mag["x"][mag["y"].index(peak_db)]
record("bode：谐振峰 ω≈9.7（ωn·√(1−2ζ²)）", abs(peak_w - 9.7) < 0.6,
       "%.3f rad/s, %.2f dB" % (peak_w, peak_db))
record("bode：谐振峰高 ≈ 14 dB（ζ=0.1）", 13.0 < peak_db < 15.5, "%.2f dB" % peak_db)


def h_db(w):
    s = 1j * w
    return 20 * math.log10(abs(100.0 / (s * s + 2 * s + 100)))


slope = h_db(1000) - h_db(100)
record("bode：高频渐近 −40dB/dec（二阶系统）", -44 < slope < -36, "%.2f dB/dec" % slope)
record("bode： Horner 互检自检注记", any("自检" in n for n in built["note"]))
record("bode： 转折频率/直流增益注记", any("转折频率" in n for n in built["note"])
       and any("直流增益" in n for n in built["note"]))

s_sym = sympy.Symbol("s", positive=True)
h_sym = 100 / (s_sym ** 2 + 2 * s_sym + 100)
idx = min(range(len(mag["x"])), key=lambda k: abs(mag["x"][k] - 10.0))
val_preset = 10 ** (mag["y"][idx] / 20.0)
val_sym = complex(h_sym.subs(s_sym, 1j * 10.0).evalf(30))
rel = abs(abs(val_sym) - val_preset) / abs(val_preset)
record("bode：与 sympy 独立对照（ω=10）", rel < 1e-9, "相对差 %.3g" % rel)

# 相频对照：ω=10 时相位应约 −90°（二阶系统在 ωn 处恰 −90°）
pha = axes[1]["series"][0]
idx = min(range(len(pha["x"])), key=lambda k: abs(pha["x"][k] - 10.0))
record("bode：ω=10 相位 ≈ −90°", abs(pha["y"][idx] + 90.0) < 3.0, "%.2f°" % pha["y"][idx])

# ---------------------------------------------------------------- truth_table
built = presets.expand({"preset": "truth_table", "inputs": ["A", "B"],
                        "outputs": [{"name": "F", "rows": ["0", "1", "1", "1"]}]})
ser = built["axes"][0]["series"][0]
record("truth_table：列 = 输入 + 输出", len(ser["columns"]) == 3, str(ser["columns"]))
record("truth_table：行数 = 2^n", len(ser["rows"]) == 4)
try:
    presets.expand({"preset": "truth_table", "inputs": ["A", "B"],
                    "outputs": [{"name": "F", "rows": ["0", "1"]}]})
    record("truth_table：行数不足必须报错", False)
except ValueError as exc:
    record("truth_table：行数不足必须报错", "≠" in str(exc), str(exc)[:60])

# ---------------------------------------------------------------- kmap
spec = {"preset": "kmap", "vars": ["A", "B", "C", "D"],
        "minterms": list(range(12)),
        "groups": [[0, 1, 3, 2], [0, 4, 8, 12]], "expression": "A'B' + A'C'"}
built = presets.expand(dict(spec))
polys = [s for s in built["axes"][0]["series"] if s["kind"] == "polygon"]
texts = [s for s in built["axes"][0]["series"] if s["kind"] == "text"]
value_texts = [t for t in texts if t.get("size") == 13 and t["text"] in ("1", "0", "X")]
record("kmap：16 个取值文本", len(value_texts) == 16)
record("kmap：12 个 '1'（minterms 0..11）", len([t for t in value_texts if t["text"] == "1"]) == 12)
one_at = [(t["xy"][0], t["xy"][1]) for t in value_texts if t["text"] == "1"]
record("kmap：Gray 布局（m=1 → 0 行 1 列；m=2 → 0 行 3 列）",
       any(abs(x - 1.5) < 1e-9 and abs(y + 0.5) < 1e-9 for x, y in one_at)
       and any(abs(x - 3.5) < 1e-9 and abs(y + 0.5) < 1e-9 for x, y in one_at))
# v1.5-A1：第 2 组 [0,4,8,12] 含 minterm 12（值为 0）→ 非法组：不涂色、逐格红框、
# checks 逐组记 pass=false（figure 层 ok=false）；合法组照常涂色。
record("kmap：合法组涂色 4 格（第 2 组含 0 格，改判非法）",
       len([p for p in polys if p.get("alpha") == 0.3]) == 4)
record("kmap：非法组逐格红框 4 格（#c62828 描边）",
       len([p for p in polys if p.get("edgecolor") == "#c62828"]) == 4)
record("kmap：非法组 checks 记 pass=false 并给原因",
       any(("第 2 组" in c.get("name", "")) and not c.get("pass") and "值为 0" in c.get("note", "")
           for c in built.get("checks") or []))
record("kmap：图注标明第 2 组非法", any("第 2 组" in n and "非法" in n for n in built["note"]))
record("kmap：化简式进说明带", any("A'B'" in n for n in built["note"]))

# 变量数越界
try:
    presets.expand({"preset": "kmap", "vars": ["A"], "minterms": [0]})
    record("kmap：变量数越界必须报错", False)
except ValueError:
    record("kmap：变量数越界必须报错", True)

# ---------------------------------------------------------------- M3 预设（spectrum/polezero/smith/timing）
built = presets.expand({"preset": "spectrum", "freqs": [1000, 3000, 5000],
                        "mags": [1.0, 0.1, 0.001]})
spec_series = built["axes"][0]["series"]
stems = [s for s in spec_series if s["kind"] == "line" and len(s["x"]) == 2 and s["x"][0] == s["x"][1]]
record("spectrum：3 根谱线杆 + 线性自动转 dB（0dB/-20dB/-60dB）",
       len(stems) == 3 and abs(stems[1]["y"][1] + 20.0) < 1e-6
       and built["axes"][0]["ylabel"].endswith("(dB)"),
       "mags_db=%s" % [round(s["y"][1], 2) for s in stems])
try:
    presets.expand({"preset": "spectrum", "freqs": [1, 2], "mags": [1.0]})
    record("spectrum：mags 与 freqs 不等长必须报错", False)
except ValueError:
    record("spectrum：mags 与 freqs 不等长必须报错", True)

built = presets.expand({"preset": "polezero", "poles": [0.5, "0.3+0.4j"],
                        "zeros": ["-1"]})
record("polezero：2 极点 1 零点（×/○ 散点 + 单位圆）+ 稳定说明",
       any("单位圆" in n for n in built["note"]) and len(built["axes"][0]["series"]) >= 5,
       "series=%d" % len(built["axes"][0]["series"]))
built = presets.expand({"preset": "polezero", "poles": [1.1]})
record("polezero：极点出单位圆 → 不稳定说明",
       any("不稳定" in n for n in built["note"]))

built = presets.expand({"preset": "smith", "points": [{"z": "0.5+0.5j", "label": "S11"}]})
gam = built["points"][0]["gamma"]
expect_g = (complex(0.5, 0.5) - 1) / (complex(0.5, 0.5) + 1)
record("smith：Γ=(z−1)/(z+1) 数值正确（z=0.5+0.5j）+ 圆族与点齐备",
       abs(gam["re"] - expect_g.real) < 1e-9 and abs(gam["im"] - expect_g.imag) < 1e-9
       and abs(gam["mag"] - 0.4472136) < 1e-5,
       "Γ=%.3f%+.3fj |Γ|=%.4f" % (gam["re"], gam["im"], gam["mag"]))
try:
    presets.expand({"preset": "smith", "points": [{"z": "垃圾"}]})
    record("smith：复数解析失败必须报错", False)
except (ValueError,):
    record("smith：复数解析失败必须报错", True)

built = presets.expand({"preset": "timing",
                        "signals": [{"name": "CLK", "waves": "0101"},
                                    {"name": "DATA", "waves": "0011"}], "step": 2.0})
line_series = [s for s in built["axes"][0]["series"] if s["kind"] == "line" and len(s["x"]) > 2]
name_texts = [s for s in built["axes"][0]["series"]
              if s["kind"] == "text" and s["text"] in ("CLK", "DATA")]
record("timing：两行波形（每信号折线 8 点）+ 信号名 text 标注",
       len(line_series) == 2 and len(name_texts) == 2,
       "rows=%d names=%d" % (len(line_series), len(name_texts)))
try:
    presets.expand({"preset": "timing", "signals": [{"name": "X", "waves": "0121"}]})
    record("timing：waves 含非法字符必须报错", False)
except ValueError:
    record("timing：waves 含非法字符必须报错", True)

# ---------------------------------------------------------------- 渲染冒烟
import figure  # noqa: E402

for name, rspec in (
    ("bode", {"preset": "bode", "num": [100.0], "den": [1.0, 2.0, 100.0], "wmin": 0.1, "wmax": 1e3,
              "poles": [{"re": -1.0, "im": 9.9499}, {"re": -1.0, "im": -9.9499}]}),
    ("kmap", {"preset": "kmap", "vars": ["A", "B", "C", "D"],
              "minterms": list(range(12)), "groups": [[0, 1, 3, 2], [0, 4, 8, 12]]}),
    ("truth_table", {"preset": "truth_table", "inputs": ["A", "B"],
                     "outputs": [{"name": "F", "rows": ["0", "1", "1", "1"]}]}),
    ("spectrum", {"preset": "spectrum", "freqs": [1000, 2000, 3000, 5000],
                  "mags": [1.0, 0.5, 0.08, 0.002], "window": "hamming"}),
    ("polezero", {"preset": "polezero", "poles": [{"re": 0.5, "im": 0.3}, {"re": 0.5, "im": -0.3}],
                  "zeros": [0.0]}),
    ("smith", {"preset": "smith", "points": [{"z": "0.5+0.5j", "label": "S11"},
                                             {"z": "1-1.2j", "label": "Zin"}]}),
    ("timing", {"preset": "timing",
                "signals": [{"name": "CLK", "waves": "01010101"},
                            {"name": "D", "waves": "00110011"},
                            {"name": "Q", "waves": "00001111"}],
                "regions": [{"from": 4, "to": 6, "label": "建立窗口"}]}),
):
    out = os.path.join(HERE, "out", "ee-" + name + ".png")
    rspec = dict(rspec)
    rspec["out"] = out
    # v3.3.1：先删旧产物。旧实现只看"文件存在且 >1000 字节"，run_all 又不清理
    # test/out，于是上一次的陈旧 PNG 会把本次的渲染失败兜成"通过"——v3.3.0 的
    # bode 崩溃就是这样被本地 84/84 放过去的（见 CHANGELOG）。
    if os.path.exists(out):
        os.remove(out)
    try:
        figure.main(["--spec-json", json.dumps(rspec, ensure_ascii=False)])
        record("render：" + name + " 出 PNG", os.path.exists(out) and os.path.getsize(out) > 1000,
               str(os.path.getsize(out)) + " bytes" if os.path.exists(out) else "missing")
    except Exception as exc:
        record("render：" + name + " 出 PNG", False, str(exc)[:140])

# ------------------------------------------- 回归护栏（v3.3.1）
# v3.3.0 的对数轴检查把标量 x/y（vline 的 x:10、hline 的 y:10）当序列迭代，
# 整张图抛 TypeError，bode 预设（带 poles 会加参考线）全灭。以下四条锁死这条路径。
for _tag, _panel in (
    ("logx + vline（标量 x）",
     {"type": "logx", "series": [{"kind": "line", "x": [1, 10], "y": [1, 2]},
                                 {"kind": "vline", "x": 10}]}),
    ("logy + hline（标量 y）",
     {"type": "logy", "series": [{"kind": "line", "x": [1, 2], "y": [1, 10]},
                                 {"kind": "hline", "y": 10}]}),
    ("loglog + vline + hline",
     {"type": "loglog", "series": [{"kind": "line", "x": [1, 10], "y": [1, 10]},
                                   {"kind": "vline", "x": 5}, {"kind": "hline", "y": 5}]}),
):
    _spec = {"out": os.path.join(HERE, "out", "ee-logref-" + str(abs(hash(_tag)) % 99999) + ".png"),
             "axes": [_panel]}
    if os.path.exists(_spec["out"]):
        os.remove(_spec["out"])
    try:
        _r = figure.render(dict(_spec))
        record(_tag, bool(_r.get("ok")) and os.path.exists(_spec["out"]),
               str(_r.get("error") or "")[:100])
    except Exception as _exc:  # noqa: BLE001
        record(_tag, False, repr(_exc)[:140])

# bode 必须带 poles 也出图（poles 会加谐振参考线，正是 v3.3.0 的崩溃路径）
_bode = {"preset": "bode", "num": [100.0], "den": [1.0, 2.0, 100.0], "wmin": 0.1, "wmax": 1e3,
         "poles": [{"re": -1.0, "im": 9.9499}, {"re": -1.0, "im": -9.9499}],
         "out": os.path.join(HERE, "out", "ee-bode-poles.png")}
if os.path.exists(_bode["out"]):
    os.remove(_bode["out"])
try:
    _br = figure.render(dict(_bode))
    record("bode（带 poles 参考线）不崩", bool(_br.get("ok")) and os.path.exists(_bode["out"]),
           str(_br.get("error") or "")[:100])
except Exception as _exc:  # noqa: BLE001
    record("bode（带 poles 参考线）不崩", False, repr(_exc)[:140])

# ------------------------------------------- 轴类型键校验（v3.3.3）
# 旧实现只认 panel["type"]；`axes:[{yscale:"log"}]` 与**顶层** `{"yscale":"log"}`
# 都被静默忽略，用户以为设了对数轴。以下三条锁死"能生效"与"会告警"。
import hashlib  # noqa: E402

def _sha(path):
    if not os.path.exists(path):
        return None
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


_line = {"kind": "line", "x": [1, 3], "y": [1, 1000]}
_p_top = os.path.join(HERE, "out", "axis-top-yscale.png")
_p_typ = os.path.join(HERE, "out", "axis-type-logy.png")
_r_top = figure.render({"out": _p_top, "yscale": "log", "axes": [{"series": [_line]}]})
_r_typ = figure.render({"out": _p_typ, "axes": [{"type": "logy", "series": [_line]}]})
record("顶层 yscale 生效（与 type=logy 同图）",
       bool(_r_top.get("ok")) and bool(_r_typ.get("ok")) and _sha(_p_top) == _sha(_p_typ),
       "sha=%s/%s" % ((_sha(_p_top) or "-")[:8], (_sha(_p_typ) or "-")[:8]))

_r_unk_top = figure.render({"out": os.path.join(HERE, "out", "axis-unk-top.png"),
                            "y_scale": "log", "axes": [{"series": [_line]}]})
_w_top = " ".join(_r_unk_top.get("warnings") or [])
record("spec 顶层未知键必须告警", "顶层" in _w_top and "y_scale" in _w_top,
       _w_top[:100])

# v3.3.5：显式 type 存在时，顶层 yscale 必须**给出未生效提示**（旧实现静默丢弃）
_r_typed = figure.render({"out": os.path.join(HERE, "out", "axis-typed.png"),
                          "yscale": "log",
                          "axes": [{"type": "cartesian", "series": [_line]}]})
_w_typed = " ".join(_r_typed.get("warnings") or [])
record("顶层 yscale + axes[].type=cartesian 必须提示未生效",
       bool(_r_typed.get("ok")) and "未生效" in _w_typed and "yscale" in _w_typed,
       _w_typed[:100])

_r_typed_ok = figure.render({"out": os.path.join(HERE, "out", "axis-typed-ok.png"),
                             "yscale": "log",
                             "axes": [{"type": "logy", "series": [_line]}]})
_w_typed_ok = " ".join(_r_typed_ok.get("warnings") or [])
record("顶层 yscale 与 axes[].type=logy 一致时不该误报",
       bool(_r_typed_ok.get("ok")) and "未生效" not in _w_typed_ok,
       _w_typed_ok[:100])

_r_unk_panel = figure.render({"out": os.path.join(HERE, "out", "axis-unk-panel.png"),
                              "axes": [{"foo": 1, "series": [_line]}]})
_w_panel = " ".join(_r_unk_panel.get("warnings") or [])
record("axes[] 未知键必须告警", "未识别" in _w_panel and "foo" in _w_panel,
       _w_panel[:100])

# ---------------------------------------------------------------- 汇总
passed = sum(1 for _, ok, _ in RESULTS if ok)
total = len(RESULTS)
print("")
print("%d/%d passed" % (passed, total))
sys.exit(0 if passed == total else 1)
