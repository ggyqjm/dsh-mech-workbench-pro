"""离线全量自测：一条命令跑完所有测试并汇总。

用法：
    python test/run_all.py

解释器约定：
  * 本脚本用**它自己所在的那个解释器**跑 Python 测试（`sys.executable`）。
  * 验证 Pillow 降级路径需要一个"有 numpy+Pillow、没有 matplotlib"的解释器：
    先看环境变量 MECH_NOMPL_PYTHON，再自动到 DSH 自带运行时里找（`runtime` 与
    `office-runtime` 两种布局都认）；都找不到就**如实记为 SKIP 并计入总数**，不当成通过。
  * Node 测试需要 `node` 在 PATH 上（DSH Desktop 自带的 Electron 也可以）。

不追求"全绿"的假象：跳过项单独列出并计入总数，失败项给出标题，退出码非零。
"""
import glob
import os
import shutil
import subprocess
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.dirname(HERE)


def _py_can(python, code):
    """隔离 PYTHONPATH 探测某个解释器能否 import 指定包。"""
    try:
        proc = subprocess.run([python, "-c", code], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=180,
                              env={k: v for k, v in os.environ.items()
                                   if k not in ("PYTHONPATH", "PYTHONHOME")})
        return proc.returncode == 0
    except Exception:
        return False


def _viz_candidates():
    """Z3：带 matplotlib 的解释器候选（显式 env 优先，其次 DSH 运行时）。"""
    env = os.environ.get("DSH_VIZ_PYTHON")
    if env:
        yield env
    home = os.path.expanduser("~")
    for pat in (os.path.join(home, ".dsh", "cache", "dsh-vision-toolkit", "python",
                             "*", "Scripts", "python.exe"),
                os.path.join(home, ".dsh", "dsh-runtimes", "*", "dependencies",
                             "python", "python.exe")):
        for p in sorted(glob.glob(pat)):
            yield p


def _resolve_python():
    """显式 DSH_VIZ_PYTHON → 探测可 import matplotlib 的解释器 → 否则原样。"""
    need = "import numpy, PIL, matplotlib"
    explicit = os.environ.get("DSH_VIZ_PYTHON")
    if explicit and os.path.isfile(explicit):
        if _py_can(explicit, need):
            return explicit, "DSH_VIZ_PYTHON", True
    for cand in _viz_candidates():
        if cand and os.path.isfile(cand) and os.path.normcase(cand) != os.path.normcase(sys.executable):
            if _py_can(cand, need):
                return cand, "自动探测", True
    if _py_can(sys.executable, need):
        return sys.executable, "当前解释器", True
    return sys.executable, "当前解释器（没有 matplotlib）", False


PY, PY_SOURCE, HAVE_MPL = _resolve_python()
NODE = shutil.which("node") or shutil.which("node.exe")
# 离线假 key（运行时拼出来，不落凭据字面量；不发真实网络请求）
DUMMY_KEY = "test" + "-dummy" + "-key"
VISION_DUMMY_ENV = {name: DUMMY_KEY for name in (
    "DEEPSEEK_API_KEY", "OPENAI_API_KEY", "SILICONFLOW_API_KEY", "ZHIPU_API_KEY", "GEMINI_API_KEY")}

HAVE_BASE = "import numpy, PIL"
NO_MATPLOTLIB = "import importlib.util as u; assert u.find_spec('matplotlib') is None"

# 并发保护：多个 run_all 同跑会互相写 test/out 与 test/tmp，表现为随机的
# "文件过小（0 字节）"「UnidentifiedImageError」「后端是 None」——看起来像产品缺陷，
# 实际是测试脚手架互踩（B22 期间实测：并发必红、单跑必绿）。
LOCK_PATH = os.path.join(HERE, ".run_all.lock")
LOCK_STALE_SECONDS = 6 * 3600


def _acquire_run_lock():
    """独占锁；已有活跃实例时直接退出，并说清为什么。"""
    import atexit
    import json
    import time

    if os.environ.get("MECH_RUN_ALL_ALLOW_CONCURRENT") == "1":
        return None
    for _ in range(2):
        try:
            handle = os.open(LOCK_PATH, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            try:
                age = time.time() - os.path.getmtime(LOCK_PATH)
                with open(LOCK_PATH, encoding="utf-8") as fh:
                    owner = json.loads(fh.read() or "{}")
            except Exception:
                age, owner = LOCK_STALE_SECONDS + 1, {}
            if age < LOCK_STALE_SECONDS:
                print("已有 run_all 实例在跑（pid=%s，%.0f 秒前开始）。" % (owner.get("pid", "?"), age))
                print("并发跑会互相覆盖 test/out 与 test/tmp，制造随机假失败。")
                print("请等它结束；确认它已死可删除 %s 后重试；"
                      "确实要并发请设 MECH_RUN_ALL_ALLOW_CONCURRENT=1。" % LOCK_PATH)
                raise SystemExit(3)
            os.remove(LOCK_PATH)     # 陈旧锁（>6 小时）自动回收
            continue
        os.write(handle, json.dumps({"pid": os.getpid(), "cwd": PLUGIN}).encode())
        os.close(handle)
        atexit.register(lambda path=LOCK_PATH: os.remove(path) if os.path.exists(path) else None)
        return handle
    raise SystemExit(3)


_acquire_run_lock()


def _probe_pp(python, code, parts):
    """按给定 PYTHONPATH 探测（_bootstrap_deps 用；不改进程全局环境）。"""
    try:
        proc = subprocess.run([python, "-c", code], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=180,
                              env=dict(os.environ, PYTHONPATH=os.pathsep.join(parts)))
        return proc.returncode == 0
    except Exception:
        return False


def _bootstrap_deps():
    """自举依赖可见性：裸 python 直接跑 run_all 也能全绿。

    根因（v1.7.3 T2 实测）：本机基础解释器没有 numpy/Pillow/matplotlib，
    依赖装在 DSH 运行时的 site-packages 里；只有外部手配 PYTHONPATH 时
    子进程才看得到，于是出现"本地 48/49 红、zcode 绿"的环境不一致。
    这里把 .pylibs 前置，并在缺依赖时按用户目录探测一组可用
    site-packages 补进 PYTHONPATH（纯目录探测，不写死盘符/机器路径）。
    """
    parts = [p for p in os.environ.get("PYTHONPATH", "").split(os.pathsep) if p]
    pylibs = os.path.join(PLUGIN, ".pylibs")
    if pylibs not in parts:
        parts.insert(0, pylibs)
    need = "import numpy, PIL, matplotlib"
    if not _probe_pp(PY, need, parts):
        import glob
        home = os.path.expanduser("~")
        cands = []
        for pattern in (
                os.path.join(home, ".dsh", "cache", "dsh-vision-toolkit", "python",
                             "*", "Lib", "site-packages"),
                os.path.join(home, ".dsh", "cache", "*", "*", "Lib", "site-packages"),
                os.path.join(home, ".dsh", "dsh-runtimes", "*", "dependencies",
                             "python", "Lib", "site-packages")):
            cands.extend(glob.glob(pattern))
        for cand in cands:
            if cand in parts:
                continue
            if _probe_pp(PY, need, parts + [cand]):
                parts.append(cand)
                print("依赖自举：补入 %s" % cand)
                break
    os.environ["PYTHONPATH"] = os.pathsep.join(parts)


_bootstrap_deps()


def _probe(python, code):
    """用一个解释器跑一行探测代码；成功返回 True。

    探测必须**隔离 PYTHONPATH**：run_all 自己跑在带 .pylibs + 依赖
    site-packages 的环境里时，PYTHONPATH 会把 matplotlib 漏进"无
    matplotlib"候选解释器的探测，让降级路径整条链 SKIP（v1.7.3 T3
    实测：DSH 运行时 3.12 本就有 numpy+Pillow 无 mpl，却被误判）。
    """
    probe_env = {k: v for k, v in os.environ.items()
                 if k not in ("PYTHONPATH", "PYTHONHOME")}
    try:
        proc = subprocess.run([python, "-c", code], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=180,
                              env=probe_env)
        return proc.returncode == 0
    except Exception:
        return False


def _nompl_candidates():
    """自动发现「有 numpy+Pillow、没有 matplotlib」的解释器（不写死安装路径）。"""
    env = os.environ.get("MECH_NOMPL_PYTHON")
    if env:
        yield env
    patterns = []
    local = os.environ.get("LOCALAPPDATA")
    if local:
        patterns.append(os.path.join(local, "Programs", "*", "resources", "*", "primary-runtime",
                                     "dependencies", "python", "python.exe"))
    home = os.path.expanduser("~")
    patterns.append(os.path.join(home, ".dsh", "dsh-runtimes", "*", "dependencies", "python",
                                 "python.exe"))
    patterns.append(os.path.join(home, ".dsh", "dsh-runtimes", "*", "primary-runtime",
                                 "dependencies", "python", "python.exe"))
    for pattern in patterns:
        for path in sorted(glob.glob(pattern)):
            yield path


def find_nomp_python():
    for candidate in _nompl_candidates():
        if not candidate or not os.path.isfile(candidate):
            continue
        if os.path.normcase(candidate) == os.path.normcase(PY):
            continue
        if _probe(candidate, HAVE_BASE) and _probe(candidate, NO_MATPLOTLIB):
            return candidate
    return None


PY_NOMPL = find_nomp_python()

RUNS = []


def add(title, command=None, env=None, skip=None):
    """登记一项：给了 skip 就是本次不跑，但**照样计入总数**，不会被当成通过。

    Z3：找不到带 matplotlib 的解释器时，显式把依赖它的项记为 SKIP 并给出原因，
    不许静默 fail、也不许假装 PASS。
    """
    if (skip is None and not HAVE_MPL and command is not None
            and "无 matplotlib" not in title
            and any(k in title for k in ("figure_cases.py", "viz_cases.py",
                                         "figure_audit_cases.py", "coverage.mjs"))):
        skip = "没有找到带 matplotlib 的解释器（可用 DSH_VIZ_PYTHON 指定）"
    RUNS.append({"title": title, "command": command, "env": env or {}, "skip": skip})


def node_script(name):
    return [NODE, os.path.join(HERE, name)]


if NODE:
    add("selftest.mjs（插件契约 + 无损 JSON 校验）", node_script("selftest.mjs"))
    add("verify_workspace_patch.mjs（会话工作目录解析 + exec 形参）", node_script("verify_workspace_patch.mjs"))
    # 本机安装副本回退：file: 依赖的 pnpm 布局（~/.dsh/profiles/desktop/node_modules/<pkg>）。
    pnpm_copy = os.path.join(os.path.expanduser("~"), ".dsh", "profiles", "desktop",
                             "node_modules", "dsh-mech-workbench")
    verify_cmd = node_script("verify_installed.mjs")
    if os.path.isdir(pnpm_copy):
        verify_cmd.append(pnpm_copy)
    add("verify_installed.mjs（校验已安装产物）", verify_cmd)
else:
    add("Node 测试（selftest / verify_installed）", skip="PATH 上没有 node")

add("symbolic_cases.py（精确路径）", [PY, os.path.join(HERE, "symbolic_cases.py")])
add("symbolic_cases.py（强制降级路径）", [PY, os.path.join(HERE, "symbolic_cases.py")],
    {"SYMBOLIC_NO_SYMPY": "1"})
add("concept_cases.py（概念题通道：判断/简答/拆分 + example_spec 回放）",
    [PY, os.path.join(HERE, "concept_cases.py")])
add("formula_quality_cases.py（公式质量规则：合法单变量/伪装常数正反例）",
    [PY, os.path.join(HERE, "formula_quality_cases.py")])
if NODE:
    add("audit_no_python.mjs（无 Python 审计回归：[SKIPPED] + exit 0 / --require-python exit 2）",
        [NODE, os.path.join(HERE, "audit_no_python.mjs")])
else:
    add("audit_no_python.mjs（无 Python 审计回归）", skip="PATH 上没有 node")
add("ee_cases.py（电工预设：bode/kmap/truth_table 与 sympy 互检）",
    [PY, os.path.join(HERE, "ee_cases.py")])
add("ee_analyze_cases.py（电工内核：mna/bjt/filter/rectifier/buck/osc555）",
    [PY, os.path.join(HERE, "ee_analyze_cases.py")])
add("stiffness_cases.py（v1.7.9 Z1：梁变形/超静定/桁架/刚架，13 条手算锚点）",
    [PY, os.path.join(HERE, "cases", "stiffness_cases.py")])
add("science_oracle_cases.py（v1.8.0 A 任务：24+1 条科学他证三路对账 R1/R2/R3）",
    [PY, os.path.join(HERE, "cases", "science_oracle_cases.py")])
add("problem_six_categories.py（v1.8.0 B 任务：做题六类缺陷专项 14 例）",
    [PY, os.path.join(HERE, "cases", "problem_six_categories.py")])
add("fail_loud_cases.py（v1.8.0 C4.3：引擎缺失大声报错，不静默降级出图）",
    [PY, os.path.join(HERE, "cases", "fail_loud_cases.py")])
add("tran_cases.py（B2 时域：RC τ / RLC f_d / 整流稳态 / 555 行为模型）",
    [PY, os.path.join(HERE, "cases", "tran_cases.py")])
add("ac_cases.py（B3 扫频：一阶/二阶/共射 + tran 交叉验证）",
    [PY, os.path.join(HERE, "cases", "ac_cases.py")])
add("figure_cases.py（当前解释器的默认后端）", [PY, os.path.join(HERE, "figure_cases.py")])
add("figure_cases.py（强制 Pillow 后端）",
    [PY, os.path.join(HERE, "figure_cases.py"), "--force-backend", "pillow",
     "--out", os.path.join(HERE, "out", "presets_pillow")])
add("viz_cases.py（当前解释器）", [PY, os.path.join(HERE, "viz_cases.py")])
add("vision_cases.py（第二读者链路：json_object / 整理重试 / 绝不留丢转写）",
    [PY, os.path.join(HERE, "vision_cases.py")], dict(VISION_DUMMY_ENV))
add("regression_cases.py（RGBA 读图 / 预设标题去重 / 注释缺参）",
    [PY, os.path.join(HERE, "cases", "regression_cases.py")])
add("constants_cases.py（M1 常数库：材料常数/自检/来源说明）",
    [PY, os.path.join(HERE, "cases", "constants_cases.py")])
add("constants_cases.py（强制降级路径）",
    [PY, os.path.join(HERE, "cases", "constants_cases.py")], {"SYMBOLIC_NO_SYMPY": "1"})
add("semi_cases.py（M2 半导体内核：semiconductor）",
    [PY, os.path.join(HERE, "cases", "semi_cases.py")])
add("schematic_cases.py（M2.5 电路原理图：网表→schemdraw + MNA 红色标注）",
    [PY, os.path.join(HERE, "cases", "schematic_cases.py")])
# v2.0：Schematic Compiler v2 产品冒烟（104 符号库 + native IR 全链）
add("schc_v2_cases.py（v3.0：SymbolSpec 200 + native place/route/label/tikz）",
    [PY, os.path.join(HERE, "cases", "schc_v2_cases.py")])
add("schc_v3_pages_cases.py（v3.0：PageIR/自动分页/跨页端口/marker）",
    [PY, os.path.join(HERE, "cases", "schc_v3_pages_cases.py")])
add("schc_template_cases.py（v3.0：C1-C3/L6/S1-S4 模板图路由 + engine=schc 回归）",
    [PY, os.path.join(HERE, "cases", "schc_template_cases.py")])
add("schc_bjt_ce_amp_cases.py（v3.6：单级/多级 CE·CS 放大链教材模板 + 原生 SVG/PNG）",
    [PY, os.path.join(HERE, "cases", "schc_bjt_ce_amp_cases.py")])
add("schc_opamp_network_cases.py（三运放仪用放大/状态变量滤波器教材模板回归）",
    [PY, os.path.join(HERE, "cases", "schc_opamp_network_cases.py")])
add("v382_fix_cases.py（v3.8.2 检验修复：figure 键白名单/exam_score 口径/未知元件报错/运放 RL 布局/中文标题/均布载荷提示）",
    [PY, os.path.join(HERE, "cases", "v382_fix_cases.py")])
add("v383_fix_cases.py（v3.8.3 低分批返工：P 型器件/光敏管/IGBT/Darlington/VGA 字形、贴边引脚逃逸、卷面分一票否决、可读性权重）",
    [PY, os.path.join(HERE, "cases", "v383_fix_cases.py")])
add("schc_anchor_gate.py（v3.0：200 类 canonical 锚点/变体/动态引脚）",
    [PY, os.path.join(PLUGIN, "tools", "schc_anchor_gate.py")])
add("signal_cases.py（M3 信号/DSP：fourier/z/conv/sampling/dft/filter_design）",
    [PY, os.path.join(HERE, "cases", "signal_cases.py")])
add("rf_cases.py（M3 高频/电磁：resonator/matching/tline/plane_wave/waveguide/antenna）",
    [PY, os.path.join(HERE, "cases", "rf_cases.py")])
add("e2e_comm_midterm.py（B4 端到端：通信期中两道题，comm op 求解并断言数值）",
    [PY, os.path.join(HERE, "e2e_comm_midterm.py")])
add("comm_kernel_ext_cases.py（A律13折线/2DPSK+带宽/解析余弦匹配滤波回归）",
    [PY, os.path.join(HERE, "cases", "comm_kernel_ext_cases.py")])
add("e2e_cases.py（v1.6 E 批：8 例端到端 计算/证明/设计/判断/简答/画图/综合×2）",
    [PY, os.path.join(HERE, "e2e_cases.py")])
if PY_NOMPL:
    add("schematic_cases.py（无 matplotlib 解释器 → 如实拒绝）",
        [PY_NOMPL, os.path.join(HERE, "cases", "schematic_cases.py"), "--expect-no-mpl"])
    add("figure_cases.py（无 matplotlib 的解释器 → Pillow 降级）",
        [PY_NOMPL, os.path.join(HERE, "figure_cases.py"), "--expect-backend", "pillow",
         "--out", os.path.join(HERE, "out", "presets_nompl")])
    add("viz_cases.py（无 matplotlib 的解释器）",
        [PY_NOMPL, os.path.join(HERE, "viz_cases.py")])
    add("reading_cases.py（读图预处理全算子）",
        [PY, os.path.join(HERE, "reading_cases.py"), "--pillow-python", PY_NOMPL])
else:
    add("reading_cases.py（读图预处理全算子）",
        skip="没找到「有 numpy+Pillow、无 matplotlib」的解释器（可设 MECH_NOMPL_PYTHON）")

# 程序化出图自检（缺字形 tofu / 版式裁切 / 亮度对比度），与 viz_check 的视觉评审互补
add("verify_cases.py（渲染产物程序化自检：缺字形/版式/亮度）",
    [PY, os.path.join(HERE, "cases", "verify_cases.py"), os.path.join(HERE, "out", "reading")])
# 课程覆盖仪表（E2/E3）：真跑 course_matrix.json 的每条 probe；零覆盖会 exit 2 记为 SKIP
# 故意不注入 MECH_COVERAGE_PYTHON：让 coverage.mjs 走它自己的解释器发现链（这条链也会被验收）
add("coverage.mjs（14 门课 probe 实测）", [NODE, os.path.join(HERE, "..", "tools", "coverage.mjs")])
# 假键扫描（D1）：运行时全部 op 各传假键，必须告警
add("bogus_sweep.py（全部已注册 op 的假键扫描）", [PY, os.path.join(HERE, "..", "tools", "bogus_sweep.py")])
# 工具清单一致性：内核有、index.js 没注册 = 模型调不到，必须红
if NODE:
    add("tool_list.mjs（对外工具清单与契约：16 个）",
        [NODE, os.path.join(HERE, "cases", "tool_list.mjs")])
else:
    add("tool_list.mjs（对外工具清单与契约）", skip="PATH 上没有 node")

# golden 数值快照（P0-R2）：op 数值 / check 记录面任何变化必须在此显性暴露（0 diff 才过）
add("golden_check.py（数值快照比对：op_default 308 + op_seed + preset，0 diff 才过）",
    [PY, os.path.join(HERE, "..", "tools", "golden_check.py")])
# v3.8.7 独立解析对账门：不依赖 golden/probe 自洽，直接用解析公式复核 P0 修复与新增高频算子
add("kernel_v387_analytic_cases.py（v3.8.7 独立解析对账：Fresnel/Maxwell/施密特/Bode/CD/频率采样/Hall/BJT/74LS/CMOS/asm_delay）",
    [PY, os.path.join(HERE, "cases", "kernel_v387_analytic_cases.py")])
add("kernel_v388_cases.py（v3.8.8 独立解析对账：连续卷积因果截断、AM 调制指数别名、PLL 频率合成）",
    [PY, os.path.join(HERE, "cases", "kernel_v388_cases.py")])
add("kernel_v389_cases.py（v3.8.9 独立解析对账：耦合器 s41/S 参数/电通量/复振幅与坡印廷表达式/知识检索）",
    [PY, os.path.join(HERE, "cases", "kernel_v389_cases.py")])
add("kernel_v3810_cases.py（v3.8.10 跨内核独立复检：温度单位/有载 Q/电荷分享/白名单与四门锚点）",
    [PY, os.path.join(HERE, "cases", "kernel_v3810_cases.py")])
add("kernel_v3811_cases.py（v3.8.11 rf:plane_wave 极化轴 pol_axis 与趋肤效应定性三空）",
    [PY, os.path.join(HERE, "cases", "kernel_v3811_cases.py")])
add("kernel_v3812_cases.py（v3.8.12 历年卷缺口：v_min、复矢量/方向、静场分布、磁路、矢量分析、场关系）",
    [PY, os.path.join(HERE, "cases", "kernel_v3812_cases.py")])
add("kernel_v3812_patch_cases.py（v3.8.12 补丁：maxwell 法向 E、gamma η/H/Sav、复矢量极化、6 类考点）",
    [PY, os.path.join(HERE, "cases", "kernel_v3812_patch_cases.py")])
add("kernel_v39_census_cases.py（v3.9 全面普查：新算子/定时初值口径/Shockley 整流/介质腔体/FIR 四类型）",
    [PY, os.path.join(HERE, "cases", "kernel_v39_census_cases.py")])
add("kernel_v3813_audit_b_cases.py（v3.8.13 审计 B：kmap/linear_phase/filter_design/claim_judge/capture_compare 94 项）",
    [PY, os.path.join(HERE, "cases", "kernel_v3813_audit_b_cases.py")])
add("kernel_9audit_cases.py（v3.9 第二组内核审计：9 门课首轮独立复算 13 项）",
    [PY, os.path.join(HERE, "cases", "kernel_9audit_cases.py")])
add("kernel_9audit_r2_cases.py（v3.9 第二组内核审计：第二轮边界/退化分支 32 项）",
    [PY, os.path.join(HERE, "cases", "kernel_9audit_r2_cases.py")])
# probe 审计（P0）：§2 判据反例门（坏 probe 必抓 / 好 probe 零违规）+ 全库现状盘点
add("probe_cases.py（probe_audit 反例门 + 存量 probe 现状盘点）",
    [PY, os.path.join(HERE, "cases", "probe_cases.py")])
# CR-4（2026-11-02）：coverage 接入 probes_v2 的数据源扩展自检（第 32 项）
add("coverage_v2_cases.py（CR-4：空 v2 向后兼容 + 去重 + 分母单一事实源）",
    [PY, os.path.join(HERE, "cases", "coverage_v2_cases.py")])
# 环境门（2026-11-07）：.pylibs 只许纯 Python。踩过 numpy(cp313) 遮蔽随包 3.12 运行时，
# 导致 resolvePython 静默改派到别的插件 venv——功能看着正常，venv 一没就全挂。
add("pylibs_purity_cases.py（环境门：.pylibs 只许纯 Python，numpy 必须来自解释器）",
    [PY, os.path.join(HERE, "cases", "pylibs_purity_cases.py")])
# B22 出图外观门（2026-11-08）：体检 35 case 须 34 OK + viz:bad_kind 负例保持失败，
# 另含 D1~D4 构图/标注判据；变异门三条必须各自红在对应判据。
add("figure_audit_cases.py（B22 出图外观回归门：34/1 + 构图门 + D2/D4 进程内判据）",
    [PY, os.path.join(HERE, "cases", "figure_audit_cases.py")])
add("figure_audit_cases.py --mutations（B22 变异门：MUT-F1/F2/F3 必须全红在对应判据）",
    [PY, os.path.join(HERE, "cases", "figure_audit_cases.py"), "--mutations"])
# W1 端到端冒烟（2026-11-09）：真题链路 读题→核对→求解→出图→题解卡 一道走到底，
# 数值对 w1_manifest.json 里的手算基准，产物留 test/out/w1/ 供人工目检。
if NODE:
    add("w1_smoke.mjs（W1 端到端：读题→核对→求解→出图→题解卡，数值对手算）",
        [NODE, os.path.join(HERE, "w1_smoke.mjs")])
else:
    add("w1_smoke.mjs（W1 端到端冒烟）", skip="PATH 上没有 node")
# B21-4 门 A（追加在末尾）：oracle 变异测试 MUT-W21 a/b——"42/42"必须由真查
# 连通的尺子量出，不许是放软的尺子。两条变异都必须让 oracle 由绿变红。
add("tikz_oracle_mutation_cases.py（门 A：MUT-W21 a/b 双红）",
    [PY, os.path.join(HERE, "cases", "tikz_oracle_mutation_cases.py")])
# Z1-D（v1.7）：viz_schematic backend 三值路由——circuitikz 产品化（D1-D6）
add("schematic_backend_cases.py（Z1-D：backend 三值 / auto 降级 / 错误码 / bundles-only / 源码洁净）",
    [PY, os.path.join(HERE, "cases", "schematic_backend_cases.py")])
# Z1.5（v1.7）：circuitikz 通道脏测试（14 条 + 状态泄漏）
add("schematic_dirty_cases.py（Z1.5-A：脏输入 0 崩溃 / 0 废图 / 0 静默猜 + 泄漏）",
    [PY, os.path.join(HERE, "cases", "schematic_dirty_cases.py")])
# Z1.5-B（v1.7）：三道教材真题（oracle/geom/size 全门）
add("schematic_real_problems.py（Z1.5-B：分压偏置/桥式整流/两级共射）",
    [PY, os.path.join(HERE, "cases", "schematic_real_problems.py")])
# Z1.5-C（v1.7）：做题通道端到端（ee 分析 + 出图 + 题解卡带图往返）
add("e2e_schematic_problem.py（Z1.5-C：读题/分析/出图/出卡 四环节）",
    [PY, os.path.join(HERE, "e2e_schematic_problem.py")])
# Z4（v1.7）：8 张特殊图视觉门——依赖 B22/B23 车道的 tools/figure_audit.py，
# 该文件随 v1.7-dev 合并后才存在；条件注册 = 合并序依赖，不是跳过。
if os.path.isfile(os.path.join(PLUGIN, "tools", "figure_audit.py")):
    add("special_figure_cases.py（Z4：C1-C3/L6/S1-S4 五条判据 + 变异 5 必红）",
        [PY, os.path.join(HERE, "cases", "special_figure_cases.py")])
else:
    add("special_figure_cases.py（Z4：等 figure_audit 合并后激活）",
        skip="tools/figure_audit.py 不在本分支（B22/B23 车道文件，随 v1.7-dev 合并生效）")
# v1.7.1 C（追加在末尾）：读题闭环门 + port_names 指路文案门
add("readback_cases.py（v1.7.1-C：图→斜拍→回读 闭环 + 渲染确定性 sha 对照）",
    [PY, os.path.join(HERE, "cases", "readback_cases.py")])
add("readback_portname_cases.py（v1.7.1-C：port_names 键值写反指路文案）",
    [PY, os.path.join(HERE, "cases", "readback_portname_cases.py")])
# v1.7.2 T2（追加在末尾）：42 张金标准电气回归网一条命令门——渲染与 oracle
# 必须同时全绿（sidecar 生产/消费修复 + 引线/字形/布局缺陷修复的验收门）。
add("sch_render_golden.py --gate（v1.7.2-T2：渲染 42/42 + oracle 42/42）",
    [PY, os.path.join(PLUGIN, "tools", "sch_render_golden.py"), "--all", "--gate"])
# v1.7.2 T2 门 A'：MUT-O1/O2 变异自证——删引线必须开路类红+点名器件，
# 并点必须 short 红且点名两节点（预言机有牙，不许是放软的尺子）。
add("oracle_mutation_o1o2_cases.py（v1.7.2-T2 门 A'：MUT-O1/O2 双红）",
    [PY, os.path.join(HERE, "cases", "oracle_mutation_o1o2_cases.py")])
# v1.8.6（追加在任务段末尾）：八类 P1 符号集成门（出图 + 几何 5 判据 +
# 形状断言 + 隔离组不连通；39 项）
add("p1_symbols_cases.py（v1.8.6：八类 P1 符号集成 + 隔离）",
    [PY, os.path.join(HERE, "cases", "p1_symbols_cases.py")])
# v1.8.8（lead）：104 键符号形状门（142 项）此前只手工跑、没进门禁 —— 补齐注册。
# 它是"符号长得对不对"的唯一判据（S1 形状断言 + S2 不混淆 + S3 变异必红）。
add("symbol_spec_cases.py（v1.8.8：104 键符号形状门 142 项）",
    [PY, os.path.join(HERE, "cases", "symbol_spec_cases.py")])
# v1.9.0 D1：数字门级图几何门（D1–D8 吃 SVG 墨迹 + 变异 4 真红）与
# 逻辑语义门（E1–E5 + 真值预言机 + 变异 4 真红）。
add("digital_gate_cases.py（v1.9.0：数字门几何 D1–D8 + 变异 4/4）",
    [PY, os.path.join(HERE, "cases", "digital_gate_cases.py")])
add("digital_logic_cases.py（v1.9.0：门逻辑语义 E1–E5 + 变异 4/4）",
    [PY, os.path.join(HERE, "cases", "digital_logic_cases.py")])
# v1.9.0 D3：数电做题六步通路 e2e（四道真题 + logicmin 交叉验证；pyeda
# 缺失/编译失败时如实 SKIP）。
add("digital_pipeline_cases.py（v1.9.0：数电六步通路四道真题 e2e）",
    [PY, os.path.join(HERE, "cases", "digital_pipeline_cases.py")])
# v1.10.0 T4：电气门禁补齐注册——三份此前只手工跑的用例必须进 run_all，
# 否则"本地绿、门禁漏"会重演（v1.8.6 的 symbol_spec_cases 漏注册教训）。
add("netlist_erc_cases.py（v1.10.0：模拟 ERC 反例/豁免/severity）",
    [PY, os.path.join(HERE, "cases", "netlist_erc_cases.py")])
add("electrical_cases.py（v1.10.0：金标准 0 违规 + 数字 E1/E3/E6 + 契约）",
    [PY, os.path.join(HERE, "cases", "electrical_cases.py")])
add("electrical_schema_cases.py（v1.10.0：两通道 electrical 统一 schema）",
    [PY, os.path.join(HERE, "cases", "electrical_schema_cases.py")])
add("reasoning_cases.py（v1.10.0 T9：解题层规则 8 类注入全抓）",
    [PY, os.path.join(HERE, "cases", "reasoning_cases.py")])
# v1.10.0 T6：五内核真题整题流水线（求解 → 题解卡 → 图入参，三处同一数字）。
add("kernel_exams_cases.py（v1.10.0 T6：comm/rf/mcu/dsp/em 五题 e2e）",
    [PY, os.path.join(HERE, "cases", "kernel_exams_cases.py")])
# v1.11.0 S1/S1b：车道制判据 + 模电模板库（首批 2 个）。
add("layout_rule_cases.py（v1.11.0 M2：wire-parallel-foreign + MUT-G10）",
    [PY, os.path.join(HERE, "cases", "layout_rule_cases.py")])
# v1.11.0 S9-M8：ELK 分层布局他证（Node + vendored elkjs；缺则显式 SKIP）。
add("layout_oracle_cases.py（v1.11.0 M8：六图 ELK 他证：层/交叉/总长）",
    [PY, os.path.join(HERE, "cases", "layout_oracle_cases.py")])
# v1.11.0 S2：标签规则（des-on-body 覆盖压导线 + 端口名/电源标签距离）。
add("label_rule_cases.py（v1.11.0 M5：des-on-body + label-port-distance + MUT-G13/G14）",
    [PY, os.path.join(HERE, "cases", "label_rule_cases.py")])
# v1.11.0 S2b：数电皮肤（默认 ANSI，IEC 保留）四条 + 4 变异。
add("ansi_skin_cases.py（v1.11.0 §8.2：线宽/锚点/弧/间距 + MUT-A1..A4）",
    [PY, os.path.join(HERE, "cases", "ansi_skin_cases.py")])
add("template_cases.py（v1.11.0 M7：2 模板 参数/几何稳定/出图/预言机）",
    [PY, os.path.join(HERE, "cases", "template_cases.py")])
# v1.10.0 T7：退化读题语料 36 张（D1-D4 × 9）——离线拒读路径，读错必须为 0。
add("reading_degraded_cases.py（v1.10.0 T7：退化语料 36 张 × GT，读错=0）",
    [PY, os.path.join(HERE, "cases", "reading_degraded_cases.py")])
# v1.10.0 T3：调用成本报告（6 题 × 5 内核）；退出码非 0 = brief 与 default
# 的 data 不再逐字段相等（默认路径字节级不变由 brief 只在显式 true 时生效保证）。
add("cost_report.py（v1.10.0 T3：6 题 × 5 内核 default/brief 对账）",
    [PY, os.path.join(PLUGIN, "tools", "cost_report.py")])
# v1.13.0 S1：几何门的变异自证（含 MUT-A1 lead-orthogonal / MUT-A2
# terminal-pin-coincident 两条新判据）——此前只手工跑，补注册进门禁。
add("tikz_geom_cases.py --mutations（v1.13.0 S1：几何变异全红，含 MUT-A1/A2/A3）",
    [PY, os.path.join(HERE, "cases", "tikz_geom_cases.py"), "--mutations"])
# v1.13.0 S1+：锚点表 vs circuitikz 真锚点（真编译读 \pgfpointanchor，容差 0.01pt）
add("tikz_anchor_cases.py（v1.13.0 S1+：M/J 实测锚点表，漂移先红）",
    [PY, os.path.join(HERE, "cases", "tikz_anchor_cases.py")])
# v1.13.0 S1+：tex 层数值停点斜线快速门（不编译，34 张 + MUT）
add("tikz_tex_diag_cases.py（v1.13.0 S1+：数值停点斜线 0 条 + MUT）",
    [PY, os.path.join(HERE, "cases", "tikz_tex_diag_cases.py")])
# v1.13.0 S1+：tex 层翻转镜像快速门（端子与锚点反侧 = 纵贯线，34 张 + MUT）
add("tikz_tex_flip_cases.py（v1.13.0 S1+：翻转镜像反侧 0 条 + MUT QP）",
    [PY, os.path.join(HERE, "cases", "tikz_tex_flip_cases.py")])
# v1.13.0 EDA S1：三道只读墨迹门（netlist-ink / no-ring / page-width）。
# 12 张单回路/两级图独立渲染到 test/out/schematic/ink-gates（不与 golden
# 门并发写 v2-progress）；三条变异必须各自红在对应判据。
add("schematic_ink_gates.py（v1.13.0 EDA S1：墨迹三门 + MUT-N1/R1/P1）",
    [PY, os.path.join(HERE, "cases", "schematic_ink_gates.py"),
     "--render", "--mutations"])
# v1.14.0 S5.3（lead 裁定）：oracle 短路判据两条变异——两网并分量 / 异网
# 导线穿引脚（I16）。CLEAN 必须 0 假红。
add("oracle_short_cases.py（v1.14.0：MUT-S1 并分量 / MUT-S2 I16）",
    [PY, os.path.join(HERE, "cases", "oracle_short_cases.py")])
# v1.14.0 S5.3b（lead）：真实产物短路扫描——42 张 sidecar 上 并分量 + I16
# 逐张 0 命中才绿；合成 fixture 只证明判据自身会红，证明不了产品。
add("oracle_short_sweep.py（v1.14.0：42 张真实产物 0 短路 / I16）",
    [PY, os.path.join(PLUGIN, "tools", "oracle_short_sweep.py")])
# v1.18：卷面硬伤门（考试扣分项：悬浮端/引脚脱线/标签叠字/压线/压本体/
# 页宽格尺）。G3 rail_extend 是已登记例外（K-15）；G19 折行已知缺陷。
# v1.18.2：G22 桥式横轨死端已收口（轨只认有竖引线的抽头），撤出例外。
add("exam_score.py（v1.18：34 图卷面硬伤 0；已知例外 G3/G19）",
    [PY, os.path.join(PLUGIN, "tools", "exam_score.py"),
     "--dir", os.path.join(PLUGIN, "test", "out", "schematic", "v2-progress"),
     "--allow", "G3,G19"])

# v0.4 读图链路（2026-12-06）：audit 规则八类 + must_confirm 汇总 + OCR 降级 +
# normalizeSecondReader 兼容映射（第 84 项；默认 transcribe 零变化）。
add("read_audit_cases.py（v0.4 读图链路：audit 规则 8 类 + must_confirm + OCR skip）",
    [PY, os.path.join(HERE, "cases", "read_audit_cases.py")])

# 平台排除（v3.2.3）：CI 的 Linux 环境用 MECH_RUN_ALL_EXCLUDE 显式排除
# Windows 标定的像素/数值基线用例（逗号分隔子串）。**不是静默跳过**：
# 开始时打印完整名单；汇总里的"跳过"仍为 0，被排除项不计入总数。
_EXCLUDE_RAW = os.environ.get("MECH_RUN_ALL_EXCLUDE") or ""
if _EXCLUDE_RAW.strip():
    _pats = [p.strip() for p in _EXCLUDE_RAW.split(",") if p.strip()]
    _excluded = [r for r in RUNS if any(p in r["title"] for p in _pats)]
    RUNS = [r for r in RUNS if not any(p in r["title"] for p in _pats)]
    print("按平台排除 %d 项（MECH_RUN_ALL_EXCLUDE）：" % len(_excluded))
    for _r in _excluded:
        print("  - " + _r["title"])
    print("-" * 84)

print("=" * 84)
print("工程题解工作台 · 离线全量自测")
print("Python：%s" % PY)
print("        来源=%s · matplotlib=%s · numpy/Pillow 随该解释器" %
      (PY_SOURCE, "有" if HAVE_MPL else "没有"))
print("Node：  %s" % (NODE or "（没有）"))
print("降级用解释器（无 matplotlib）：%s" % (PY_NOMPL or "（没有）"))
print("=" * 84)

failures = []
skips = []
import threading
import time as _time
import tempfile as _tempfile

_T0 = _time.time()
# v1.7.2 T3：单条超时上限（批量编译门 900s、其余 600s，绝无无限等待）；
# coverage.mjs 的"子进程超时后管道排空陷阱"由**临时文件捕获**根治——
# stdout/stderr 走 TemporaryFile（Windows 句柄直传子进程），不存在可
# 挂死的管道；超时用 taskkill /T 连孙子进程一起杀，判失败而不是挂住。
DEFAULT_TIMEOUT = 600
LONG_TIMEOUT = 900
_PRINT_LOCK = threading.Lock()


def _execute(item):
    """跑一项；返回（verdict, returncode, seconds, tail_lines）。判据/超时口径与串行一致。"""
    if item["skip"]:
        return "SKIP", 2, 0.0, ["（%s）" % item["skip"]]
    env = dict(os.environ)
    env.update(item["env"])
    # Windows 默认 stdout 是 GBK：用例里的 '−'(U+2212)/中文注释式输出会直接
    # UnicodeEncodeError（reasoning_cases 实测 0 秒稳定失败）。统一按 UTF-8 输出。
    env["PYTHONIOENCODING"] = "utf-8"
    # 用「无 matplotlib」解释器当主解释器的项（--expect-no-mpl / 强制 Pillow
    # 后端）必须剥掉带 matplotlib 的 PYTHONPATH，否则降级断言在入口就失真。
    if PY_NOMPL and os.path.normcase(item["command"][0]) == os.path.normcase(PY_NOMPL):
        env["PYTHONPATH"] = os.path.join(PLUGIN, ".pylibs")
    timeout = 1500 if "coverage.mjs" in item["title"] \
        else (LONG_TIMEOUT if "sch_render_golden" in item["title"] else DEFAULT_TIMEOUT)
    out_fh = _tempfile.TemporaryFile()
    err_fh = _tempfile.TemporaryFile()
    started = _time.time()
    proc = subprocess.Popen(item["command"], stdout=out_fh, stderr=err_fh,
                            env=env, cwd=PLUGIN)
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                       capture_output=True)
        proc.wait(timeout=30)
        out_fh.close()
        err_fh.close()
        return "TIMEOUT", -1, _time.time() - started, \
            ["超时 %ds，已 taskkill /T" % timeout]
    out_fh.seek(0)
    err_fh.seek(0)
    text = out_fh.read().decode("utf-8", errors="replace") + \
        err_fh.read().decode("utf-8", errors="replace")
    out_fh.close()
    err_fh.close()
    tail = [line for line in text.strip().split("\n") if line.strip()][-3:]
    spent = _time.time() - started
    if proc.returncode == 0:
        return "PASS", 0, spent, tail
    if proc.returncode == 2:
        # 退出码 2 = 测试自己声明"什么都没覆盖到"，只能算跳过，不能算通过
        return "SKIP", 2, spent, tail
    return "FAIL", proc.returncode, spent, tail


def _report(item, verdict, rc, seconds, tail):
    with _PRINT_LOCK:
        print("-" * 84)
        if verdict == "SKIP" and item["skip"]:
            print("[SKIP] %s   %s" % (item["title"], tail[0] if tail else ""))
        elif verdict == "TIMEOUT":
            print("[FAIL] %s   (%s)" % (item["title"], tail[0]))
        else:
            print("[%s] %s   (exit=%d, %.0fs)"
                  % (verdict, item["title"], rc, seconds))
        for line in ([] if (verdict == "SKIP" and item["skip"]) else tail):
            print("    " + line[:150])


# v1.7.3 T3：32 核机器上串行 35.6 分钟。按「均摊双车道」并行执行互不共享
# 产物的项（各测试自身 test/out/<name> 与 stem 相互独立；本文件仍用独占
# 锁禁止两个 run_all 实例互踩）。reading_cases → verify_cases 有产物依赖，
# 强制同车道顺序执行。MECH_RUN_ALL_LANES=1 可退回纯串行。
# v1.8.0：默认 3 车道（缓存后 53/53 全绿两连跑 5.9/5.8 分钟，比 2 车道 -31%）；
# 脚本级互斥锁照旧兜底，MECH_RUN_ALL_LANES 可改回 1/2。
LANES = max(1, int(os.environ.get("MECH_RUN_ALL_LANES", "3")))
_buckets = [[] for _ in range(LANES)]
_lane_of = {}
_load = [0] * LANES
for _item in RUNS:
    # F2（v1.8.0）：_lane_of 的键是完整标题（"reading_cases.py（…）"），
    # 旧写法 `"reading_cases" in _lane_of` 永远为 False，导致 verify_cases 从不
    # 与 reading_cases 同车道——干净工作树上 out/reading 为空 → 零覆盖 SKIP。
    _reading_lane = next((lane for title, lane in _lane_of.items()
                          if title.startswith("reading_cases")), None)
    if _item["title"].startswith("verify_cases") and _reading_lane is not None:
        _idx = _reading_lane
    else:
        _idx = _load.index(min(_load))
    _buckets[_idx].append(_item)
    _lane_of[_item["title"]] = _idx
    _load[_idx] += 1


_SCRIPT_LOCKS = {}
_FAILED_ITEMS = []


def _lane_run(bucket):
    for item in bucket:
        # 同一脚本的多条注册（figure_cases 默认/Pillow、symbolic 正常/降级、
        # figure_audit 正常/变异、constants 正常/降级……）写同一批产物目录，
        # 必须互斥；不同脚本之间才允许并行。
        key = "skip" if item["skip"] else os.path.basename(item["command"][1])
        with _SCRIPT_LOCKS.setdefault(key, threading.Lock()):
            verdict, rc, seconds, tail = _execute(item)
        _report(item, verdict, rc, seconds, tail)
        if verdict in ("FAIL", "TIMEOUT"):
            failures.append(item["title"])
            _FAILED_ITEMS.append(item)
        elif verdict == "SKIP":
            skips.append(item["title"])


if LANES == 1:
    _lane_run(RUNS)
else:
    _threads = [threading.Thread(target=_lane_run, args=(bucket,), daemon=True)
                for bucket in _buckets if bucket]
    for _t in _threads:
        _t.start()
    for _t in _threads:
        _t.join()

# 失败重试一次（v3.2.3）：并发 lane 下少数用例会互踩/抖动（B22 已知）。
# 只重试失败项，且明确打印 [RETRY-PASS]/[RETRY-FAIL]；持续失败仍然红。
if _FAILED_ITEMS:
    print("-" * 84)
    print("失败重试：%d 项（每项一次，顺序执行）" % len(_FAILED_ITEMS))
    for _item in _FAILED_ITEMS:
        _v, _rc, _s, _tail = _execute(_item)
        if _v == "PASS":
            if _item["title"] in failures:
                failures.remove(_item["title"])
            print("[RETRY-PASS] %s   (%.0fs)" % (_item["title"], _s))
        else:
            print("[RETRY-FAIL] %s   (%s, %.0fs)" % (_item["title"], _v, _s))

print("=" * 84)
_total_s = _time.time() - _T0
for title in skips:
    print("跳过：%s" % title)
print("共 %d 项：通过 %d、跳过 %d、失败 %d"
      % (len(RUNS), len(RUNS) - len(skips) - len(failures), len(skips), len(failures)))
print("总时长：%.1f 分钟（门：≤25 分钟）" % (_total_s / 60.0))
if failures:
    print("失败项：")
    for title in failures:
        print("  - " + title)
sys.exit(1 if failures else 0)