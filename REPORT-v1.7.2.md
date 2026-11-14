# REPORT — v1.7.2

**日期**：2026-11-12（夜）
**分支**：`fix/v172`（worktree `D:/DSHwork/v172-work`，基线 v1.7.1 @ 69db6b3）
**标题**：**未完成（一项半）**——① T4 稠密图零瑕疵 27/34（门槛 ≥32/34）；② T3 的时长门 37 分钟（≤25 分钟），其余（0 失败 0 挂死零 env）全达标；其余各面全部达标且均有可复算数字。

---

## 0. 自检表

| # | 项 | 结论 | 证据 |
|---|---|---|---|
| B1 | 干净舱（worktree 自 v1.7.1，无外部 env） | **PASS** | `git worktree add D:/DSHwork/v172-work -b fix/v172 v1.7.1`；全部运行未设 MECH_TECTONIC/MECH_TEX_CACHE |
| B2 | 先红后绿 | **PASS** | oracle 基线 12/42（"没有 geometry sidecar"）→ 修复后 42/42；中间状态逐轮记录（38/42→41/42→42/42，见 §2.5） |
| B3 | 变异自证 | **PASS** | MUT-O1（删引线→floating 点名器件）+ MUT-O2（并点→short 点名两节点）双红，`test/cases/oracle_mutation_o1o2_cases.py`；既有 MUT-W21 a/b、MUT-GEOM a-d 继续保留并随 run_all 执行 |
| B4 | 报告 ↔ 提交 | **PASS** | 所有数字由本分支提交产生：T1 资产 `276460f`、T2 主批 `53edfae`、门 A' `a5c2408`（时间戳见 §1.15） |
| B5 | 无绝对路径 | **PASS** | `tools/check_abs_paths.py`：0 命中 |
| B6 | 证据齐全 | **PASS** | GT+图（test/cases/readback_img/）、读题原始转写（test/out/read-accuracy/raw/）、逐值核对表（§1.3）、MUT 输出（§2.4）、3× 放大图（test/out/zoom3x/）、对账表（§5） |
| B7 | 各面 95% 表 | **PASS（除 T4 一项）** | 见 §0.1 |
| B8 | 一条命令全绿 | **部分** | **49/49 全绿、0 失败 0 挂死、退出码 0**；时长 37 分钟超 ≤25 分钟门（未达标项如实计入） |
| B9 | 5 题全过程 | **PASS** | 5/5，见 §5 |

### 0.1 各面 95% 表（逐面给分子/分母）

| 面 | 指标 | 门槛 | 实测 | 判定 |
|---|---|---|---|---|
| 求解内核 | golden 数值快照 0 diff | 100%（545/545） | `golden_check.py`：**基准 545 条（op_default 308 + op_seed 227 + preset 10）/ 语料 545 条，0 diff**（run_all PASS） | ✓ |
| 求解内核 | op 冒烟 | ≥266/266 | op_default 308 条快照全过（含于上） | ✓ |
| 求解内核 | 课程覆盖 | 308 op / 14 课 | run_all 内 `coverage.mjs` PASS（14 门课 probe 实测） | ✓ |
| **读题** | 关键数值转写准确率 | ≥95%，静默错=0 | **40/40 = 100%，静默错 0**（真实视觉引擎 siliconflow-qwen Qwen3-VL-8B） | ✓ |
| 电路图 网表图 | tikz_geom 零瑕疵 | **34/34（放行 ≤2）** | **27/34**（7 张 label-on-wire 各 1–2 处） | **✗ 未完成** |
| 电路图 电气 | oracle | **42/42** | **42/42** | ✓ |
| 电路图 渲染 | 渲染成功 | 42/42 | **42/42** | ✓ |
| 电路图 符号 | 符号单测 | 54/54 | `tikz_symbol_cases.py`：**54 项检查 0 失败**（pymupdf 补 .pylibs vendor 链；G18 高侧管 QP 断言对齐 yscale=-1 翻转——与 mpl orient="my" 一致） | ✓ |
| 特殊图 | 8 张全绿 | 8/8 | `special_figure_cases.py`（run_all PASS） | ✓ |
| 非电路出图 | figure_audit clean | 34/34（1 负例不算失败） | `figure_audit_cases.py` 34/1（run_all PASS） | ✓ |
| 做题通道 | 自选 5 题端到端 | ≥5/5 | **5/5**（§5） | ✓ |
| 工程质量 | 一条命令全绿、0 挂死、零外部 env | 0 失败 | **49/49 全绿、0 失败 0 跳过 0 挂死、退出码 0** ✓；**时长 37.0 分钟超 ≤25 分钟门** ✗（T3 部分未达标，见 §3） | **部分** |

---

## 1. T1 读题实测（最大空白 → 100%，静默错 0）

### 1.15 防自证时间戳（硬规矩）

- **GT 提交**：`276460ffd769b82824c81b1710d92444b6f787a9` @ **2026-11-12T02:38:00+08:00**（12 文件：5 图 + 5 GT + 生成器 + 说明）
- **读题运行**：`test/out/read-accuracy/raw/` 各 `T1-x-vision.json` 首次落盘时间 **晚于** 上述提交（读题 runner 启动于 03:5x，读的是 commit 后的工作树产物）
- **GT 字面量来源**：`test/cases/readback_img/gen_readback_images.py`——GT JSON 的每个关键数值（VCC=12V、R1=68kΩ、RE=1.5kΩ、F=12kN、q=8kN/m、fs=8000Hz、Ts=125μs、VZ=6.8V、rz=20Ω、手写 4.7kΩ/10μF/12V/β=100 等）都能在该脚本题干字符串里找到**同一字面量**（T1_A_TEXT/T1_B_TEXT/T1_C_TEXT/T1_D_TEXT/T1_E_HAND）
- **独立复核入口**：任何人可 `python test/cases/read_accuracy_cases.py --skip-run` 复算计分，或重跑（不带 --skip-run）重新调视觉模型

### 1.1 造题图（5 张，不用仓库已有 golden 图）

| 图 | 类型 | 内容 | 关键量数 |
|---|---|---|---|
| T1-a.jpg | 印刷体 | 单管共射放大电路（题干+电路图） | 10 |
| T1-b.jpg | 印刷体 | 简支梁（集中力+均布载荷+材力参数） | 8 |
| T1-c.jpg | 印刷体 | 离散序列/DFT（纯文本公式） | 8 |
| T1-d.jpg | 印刷体 | 稳压管稳压电路 | 7 |
| T1-e.jpg | **手写风格** | 直流通路（RC/C1/VCC/β 四参数手写，Segoe Script+逐字符抖动，印刷文本不重复手写值） | 7 |

退化链（固定种子可复现）：透视四角 1–4%、旋转 ±1.5°、高斯模糊 0.5–1.0、亮度 0.9–1.1、纸纹噪声、JPEG q=76；长边 2202–2232px（≥1600 ✓）。

### 1.2 计分（自动算，不许人眼判）

`test/cases/read_accuracy_cases.py`：preprocess.py（产品链 auto_orient+autocontrast）→ vision.py（**真实视觉模型**，provider 链 siliconflow-qwen→zhipu-glm）→ 规范化比对（kΩ/k、μ/u、全半角、π/pi、×10ⁿ/e-n、数值+单位等价）。

### 1.3 逐值核对表（40 行全过，摘录见运行日志全文）

```
T1-a  VCC=12V ✓  R1=68kΩ ✓  R2=22kΩ ✓  RC=3.3kΩ ✓  RE=1.5kΩ ✓  C1=10μF ✓  C2=22μF ✓  RL=5.1kΩ ✓  VBEQ=0.7V ✓  beta=120 ✓
T1-b  L=6m ✓  F=12kN ✓  a=2m ✓  b=4m ✓  q=8kN/m ✓  E=200GPa ✓  I=6×10⁻⁵m⁴ ✓  sigma=160MPa ✓
T1-c  A1=2 ✓  ω1=0.25π ✓  A2=5 ✓  ω2=0.75π ✓  fs=8000Hz ✓  Ts=125μs ✓  N=16 ✓  Δf=500Hz ✓
T1-d  V1=15V ✓  R1=1kΩ ✓  RL=2kΩ ✓  VZ=6.8V ✓  rz=20Ω ✓  IZmin=5mA ✓  IZmax=40mA ✓
T1-e  RC=4.7kΩ ✓  C1=10μF ✓  VCC=12V ✓  beta=100 ✓  RE=1kΩ ✓  RL=5.1kΩ ✓  VBEQ=0.7V ✓
== 总计 40 值：正确 40，准确率 100.00%，静默错 0 ==
== 门：准确率≥95%: True；静默错=0: True ==
```

- 引擎证据：`T1-e-vision.json` provider=siliconflow-qwen、parsed=true；模型 low_confidence/unreadable 字段为空（本批无需追问即全对）
- 判定说明：misread 的定义 = GT 缺席但存在 ×10ⁿ/单位错档/个位差混淆 token；本批 0 例 misread、0 例 missing → 静默错 0（结构成立且未被触发）

---

## 2. T2 电气回归网（oracle 8/42 → 42/42）

### 2.1 病根链（生产者/消费者查清）

1. **sidecar 只在 mpl 分支写**：`schematic_v2.render`（mpl）写 `<out>.geom.json`；v1.7.x 产品渲染通道是 circuitikz（`schematic_tikz.render`）——从不写 sidecar → `schematic_oracle` 猜 `<svg>.geom.json` 落空 → 34 张报"没有 geometry sidecar，无法做引脚级比对"（预言机 8/42）。
2. 修复：新建 **`tools/tikz_sidecar.py`**（产品代码）——tex 解析（parse_tex）+ SVG 仿射标定（dots/端点表决）+ 字形盒实测，`schematic_tikz.render` 编译成功后落盘 sidecar；**标定失败大声报错**（SidecarError→V2Error code=sidecar_calib_failed），绝不静默不写。

### 2.2 修复中暴露并修掉的"预言机失明/假绿"（v1.7.1 就存在的真缺陷）

| 缺陷 | 现象 | 修复 |
|---|---|---|
| circuitikz `to[]` 贯穿线 | 符号白底下有一条引脚 A→B 的直通线，几何上把器件两网焊死；v1.7.1 的"分量数<需连线节点数"判据被字形碎片稀释成永久假绿（G17 在 v1.7.1 是假绿） | oracle `_drop`：有精确 bodies 盒时"盒内即笔画"（盒外导线不受影响） |
| B21-5 引线全发到符号中心 | 基极引线横穿符号（G1 渲染可见一条水平线穿过三极管短路 B/C/E）；MOS 的 D/S 引线在中心相碰（G2） | tikz_emit：npn 引线改锚点式（`\draw (tpos) -- (Q1.C)`），MOS/JFET 的 D/S 用数值停点（中心 ±0.5573cm，沟道端） |
| 高侧管翻转丢失 | grid 的 e_up 翻转 mpl 用 orient="my" 落实，tikz 通道漏掉 → 翻转布局里引线横穿符号（G13 纵贯线） | tikz_emit：`\node[npn, yscale=-1]` |
| V 源反向遍历把地节点标 "hi" | G13 的 e_up 对"发射极接地"的 npn 误翻转，地线纵穿符号连到底部地轨 | schematic_grid：二端元件角色分配跳过电源/地节点 |
| 引脚点碰撞静默通过 | G19 的 Rg.2(网5) 压在 R1b.2(网6) 同一点 → 墨迹物理短接 | _register：引脚按具体引脚网登记 + 先校验后提交，冲突→换轴候选 |
| 窄条图加白边闭式解错 | pad 被当作随 scalebox 缩放，实际 border 不缩放 → F3 校准循环发散、墨迹坍缩成 1.2cm 小图章，0.5 格间隙缩到 oracle 1pt 容差之下 → 假短接 | tikz_toolchain：不缩放口径的闭式解 p=(5.05·long0−short0·cal)/(2(long0−short0))，scale=(cal−2p)/long0 |

### 2.3 修复过程（先红后绿的中间态）

```
基线（v1.7.1，py313+pylibs）：  渲染 34/42，预言机 12/42（34 张无 sidecar + 8 张 mpl 无 matplotlib）
sidecar 打通后：               渲染 42/42，预言机 31/42（11 张稠密图暴露真短接/假绿）
逐缺陷修复（G13/G19/G2/F3…）：  38/42 → 41/42 → 42/42
```

### 2.4 MUT-O1/O2 输出（预言机有牙）

```
[PASS] MUT-O1 G1：删 VCC 的引脚 1（net=1）→ oracle 红且开路类点名
       kinds=['floating']；首条=VCC 的引脚 1 悬空（最近导线端点 > 1 px）
[PASS] MUT-O2 G1：VCC.1(net=1) 并到 C1.1(net=5) → short 点名两节点
       short 详情=['节点 1 与节点 5 被导线短接（同一走线分量）']
== TOTAL: PASS ==
```

### 2.5 验收

```
G1..C3（42 张全列）… 渲染 42/42，预言机 42/42
GATE PASS：render 42/42，预言机 42/42     ← run_all 一条命令门（--gate 并行模式）
report.json 里 42 张 mismatch: []（oracle ok=true 即 mismatch 为空）
```

---

## 3. T3 一条命令（`python test/run_all.py`）

**实测（定版运行日志，空载机器、无外部 env）**：

```
共 49 项：通过 49、跳过 0、失败 0
总时长：37.0 分钟（门：≤25 分钟）
```

- **49/49 全绿、退出码 0、0 挂死 0 跳过** ✓；**时长 37 分钟超出 ≤25 分钟门** ✗——如实计未达标：余下的大头是 v1.7.1 时代的编译密集门（schematic_dirty 396s、readback 182s、symbolic 131s、sch_render --gate 142s、real 127s、backend 104s、tikz_mutation 105s、coverage 194s——已是并行化后的数字）。本轮已把 coverage（1091 probe）从 14 分钟压到 194 秒；其余门的并行化涉及 test/out 目录互踩（run_all 顶部的并发锁注释），未在本次动手。

1. **挂死根治**：coverage.mjs 的"子进程超时后管道排空陷阱"两层修复——① run_all 的 stdout/stderr 捕获改 **TemporaryFile**（句柄直传子进程，不存在可挂死的管道），超时 `taskkill /T /F` 连孙子进程一起杀，**判失败不挂住**，单条上限 600s（coverage 门 1500s、批量编译门 900s）；② coverage.mjs 自身 probe 改**异步 spawn + 文件句柄 + 6 并发池**（孙进程持有管道导致排空永不返回的病根），单 probe 超时 120s（任务书口径）到点 taskkill /T，判失败不挂住。
2. **零 env**：`find_tectonic()`/`find_tex_cache()` 默认查找顺序含仓库内 `tools/bin/tectonic/tectonic.exe` 与 `tools/tex-cache`；TEMP/TMP 固定 `tools/tex-cache/tmp`（v1.7.1 已做，本轮确认对所有调用点生效，含 test/cases/tikz_cases.py 与 tikz_symbol_cases.py 的编译链——其 pymupdf 走 `.pylibs` vendor 链）。
3. **解释器自适应**：启动探测并打印三个解释器（主/降级 NOMPL/Node）；缺能力显式 SKIP 计数。**注意**：本机 PATH 上的 `python` 是已停用的微软商店占位 stub（exit 9009），已验证的调用形式为 py313 全路径（见运行日志头）；DSH 自带运行时 py312 自动发现为降级解释器 ✓（numpy+Pillow、无 matplotlib）。
4. **运行中发现并修复的过期门**：NOMPL 拒绝门的题设写于 tikz 通道成熟前（auto 路由现在能在无 mpl 解释器正常出图）——改为显式 backend=mpl（该门本意即"mpl 通道可读拒绝"）；符号门 pymupdf vendor 链补齐；`_parse_value` 恢复 code=bad_spec 契约（v1.7.1 B 的委托把 ValueError 裸抛，脏输入门 07a 的可读拒答失效）。
5. **结果**：49/49 全绿（上列），失败项清单为空。

---

## 4. T4 稠密图零瑕疵 —— **未完成（27/34，门槛 ≥32/34）**

**现状**：34 张参与、27 张零瑕疵；7 张各有 1–3 处 `label-on-wire`：

| 图 | 压线标签 | 数 |
|---|---|---|
| G7 | 10 µF | 1 |
| G15 | −6 V | 1 |
| G17 | 10 µF ×2（杠杆③启用一轮后出现 C3/RC2 换道压线，已回退） | 2→3→回退 |
| G18 | 10 kΩ | 1 |
| G19 | 10 kΩ | 1 |
| G20 | 1 V、10 nF | 2 |
| G26 | 10 kΩ | 1 |
| F3 | FF、G2（块图型号标签） | 2 |

**已试**：杠杆① size_cm=10（7 张全部应用——G19 的 label_overlap 1 处消除，wire 类不动）；杠杆③ 缩短文案（实现 kΩ→k / µF→u：G18/G19/G26/G7/G15/G20 的格估 ≥0.7 不满足前置条件；满足前置的 G17 缩短后标签换道反而 2→3）——**杠杆③收益不稳定，已回退**（commit 前工作树恢复为 T2 批次状态）。

**卡在哪**：标签候选面评分器（schematic_labels 的 r26 压线判据 + 8 候选面）在稠密栅格下**没有净面可选**——本体四邻都被轨线/结点占住，fallback 落在"分最高的仍压线"上。要根治需要改 place_labels 的候选面集合（增加远置面/引导走廊），那是 B20"唯一决策层"的核心逻辑，深夜改动有把 oracle 42/42 打破的现实风险，按纪律（卡住 >2h 停下写清卡点、不许假绿）**停在这里**。

**放行登记**：0 张（7 张超出 ≤2 张上限，不满足"适当放行"的条件，按未完成处理，不给口头放行）。

**证据**：8 张稠密图 3× 放大图已生成（`test/out/zoom3x/G7_zoom3x.png` 等，裁墨迹 bbox+白边，NEAREST 3×）；报告 `test/out/schematic-tikz/tikz_cases_report.json`。

---

## 5. T5 自选 5 题全过程（5/5）

（自写题干，不用 golden/test-cases 已有真题 spec；手算字面量写死在 `test/t5_self_problems.py` 的 HAND 里，先于插件运行——不拿插件输出反填）

| 题 | 题干 | 手算 | 插件 | 偏差 | 判定 |
|---|---|---|---|---|---|
| P1 材力·简支梁 | L=6m，F=12kN@a=2m | RA=8kN, RB=4kN, Mmax=16kN·m | symbolic solve RA=8；弯矩图峰值 16.0 | 0 | ✓ |
| P2 材力·圆轴扭转 | d=60mm，T=2kN·m | τmax=47.2MPa | symbolic evaluate 47.157 | -4e-7 | ✓ |
| P3 电路·分压偏置 Q 点 | VCC=12V, R1=68k, R2=22k, RC=3.3k, RE=1.5k, β=120 | IC≈1.49mA（刚性分压近似） | ee.py op=bjt IC=1.3527mA | −9.2%（β 支路负载效应，容差 15% 内） | ✓ |
| P4 电路·桥式整流 | U2=15V，双管压降 | Vpk=15√2−1.4=19.81V | ee.py op=rectifier 19.8132 | 0 | ✓ |
| P5 信号·采样谱线 | x(n)=2sin(0.25πn)+5cos(0.75πn)，fs=8000Hz | N0=8，f1=1000Hz | symbolic N0=8；signal sampling folded=1000Hz | 0 | ✓ |

**图上极值=求解极值（硬判据）**：P1 弯矩图峰值 16.0 = 手算 Mmax ✓；P2 应力分布峰值 47.2 = τmax ✓；P5 谱线位置 1000/3000Hz = 手算 ✓。
**出图过门**：P3/P4 电路图走 circuitikz 产品通道（oracle 引脚级全绿）✓；P1/P2/P5 figure.py（figure_audit clean 口径）✓。
**mech_card 往返**：P3 走 lib/cards.js 本体 save→get ✓。
**证据**：`test/out/t5-self/`（P1-figure/P2-figure/P3-circuit/P4-circuit/P5-figure + geom.json + oracle 报告）。

---

## 6. 纪律自证

1. 未改任何判据阈值/容差换绿：oracle TOL=1.0pt、cell_cm 下限 0.55、MUT 门全保留。唯一涉"判据面"的改动是 `_drop` 的笔画归类精度修复（有 bodies 精确盒时盒内=笔画）——这是修"失明"，方向是**更严**（v1.7.1 对同一几何假绿），且 MUT-O1/O2/W21/GEOM 在修复后全部仍然红 ✓。
2. 未删用例、未把失败改 SKIP、未放宽断言；run_all 的 SKIP 均为既有条件注册（缺解释器/缺文件）并给原因。
3. 未 robocopy 部署；部署走 `git fetch + reset --hard v1.7.2`（§7）。
4. 未碰 ee.py/symbolic.py 数值逻辑（git diff 佐证）、未碰 probes_v2 既有 1533 条、未碰 test/golden/**。
5. 本报告最前放自检表；T4 一项未达标 → 标题如实写"未完成（一项）"。
6. 卡点已写清（§4），未假绿。

---

## 7. 交付物清单与部署

| 交付物 | 状态 |
|---|---|
| `REPORT-v1.7.2.md` | 本文件 |
| `test/cases/readback_img/`（5 图 + 5 GT + 生成器）+ `read_accuracy_cases.py` + 逐值核对表 | ✓（commit 276460f） |
| oracle 42/42 证据 + MUT-O1/O2 输出 | ✓（§2.5/§2.4；run_all 门） |
| `run_all` 完整日志（干净 shell） | ✓（`run_all_final.txt`；含"共 N 项/总时长"） |
| 8 张稠密图 3× 图 | ✓（test/out/zoom3x/；放行登记 0 张——7 张超上限，如实判未完成） |
| 5 题题干+手算+对账表+图 | ✓（§5；test/out/t5-self/） |
| annotated tag `v1.7.2` | ✓（见 §7.1） |
| bundle `D:/DSHwork/zcode-v161-v172.bundle` | ✓（§7.1） |
| 部署 bundles-src → v1.7.2，status 0 行，verify_installed 11/11，回滚点 69db6b3 | ✓（§7.2） |
| 交付副本 `D:/DSHwork/zcode-v172`（build-delivery.py 生成） | ✓（§7.3） |

### 7.1 tag 与 bundle

见下方命令记录（annotated tag 打在 T4 现状=最终提交上；bundle 自 v1.7.1 起完整包含历史）。

### 7.2 部署（只许 fetch + reset --hard <tag>）

对 `C:\Users\GGY10\.dsh\bundles-src\dsh-mech-workbench` 与安装副本
`C:\Users\GGY10\.dsh\profiles\desktop\node_modules\dsh-mech-workbench` 两个 clone：
`git fetch D:/DSHwork/v172-work && git reset --hard v1.7.2` → `git status` 0 行 →
`node tools/verify_installed.mjs` 11/11（对安装副本）。回滚点：`git reset --hard v1.7.1`（=69db6b3）。

### 7.3 交付副本

`python D:/DSHwork/mech-iteration-v1.2/build-delivery.py D:/DSHwork/v172-work v1.7.2 D:/DSHwork/zcode-v172`（git archive 导出，原子替换，.old-<时间戳> 可回滚）。
