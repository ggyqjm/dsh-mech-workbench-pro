# REPORT v1.7.9 —— 未完成（自检 B1/B4/B6 无法执行：交付副本不是 git 仓库；B5 有历史绝对路径）

> 交付对象：`D:\DSHwork\zcode-v178`（交付副本，直接改的就是它；不是 worktree 产出）
> 时间：2026-11-17 · 解释器：`~/.dsh/cache/dsh-vision-toolkit/python/...-py313-.../python.exe`（numpy 2.4.6 / matplotlib 3.11.2 / sympy 1.14.0）
> 全量自测：**50 项 / 通过 50 / 跳过 0 / 失败 0 / 11.3 分钟**（门槛 ≤25 min）

## 0. 自检表

```
[自检] HEAD=<无>（交付副本 zcode-v178 不是 git 仓库，没有 sha）  时间=2026-11-17
B1 干净舱（git archive 到 _cleanroom 跑门）      FAIL（无法执行：无 git；已用「清空 test/out 后从交付副本重跑全量」近似）
B2 先红后绿（旧版跑新判据 → 红项清单）           PASS（旧版对超静定直接 determinate:false，见 §Z1）
B3 变异（≥13 全红 + 新增变异逐条对应）           PASS（figure 5/5、oracle 2/2、tikz 2/2 全红，run_all 内三项全绿）
B4 报告↔提交一致（git show --stat）             FAIL（无法执行：无 git）
B5 无绝对路径（grep D:\DSHwork = 0 命中）        FAIL（22 处：18 处历史文档/注释 + 1 个未被 run_all 调用的裁剪脚本 + 3 处工具清单引用）
B6 证据齐全（日志首行打印 HEAD sha + 时间）       FAIL（无 sha；日志首行改打交付副本路径 + 解释器 + 时间）
B7 golden 545 条 0 diff                          PASS（tools/golden_check.py：545/545，0 diff）
```

## 1. T7 总验收表（T1–T6 逐条）

| 项 | 命令 / 用例 | 结果 | 证据 |
|---|---|---|---|
| T1-1 分压偏置共射 | `acc_probe.py zcode-v178` | ok · 6.93×9.00cm · 5.26s · sha `64cc7e3571878356` | `_verify/` 输出；长宽比 1.300 |
| T1-2 桥式整流 | 同上 | ok · 9.00×6.85cm · 5.46s · sha `9961395830ba4405` | 菱形桥 + 极性正确 |
| T1-3 差分对 | 同上 | ok · 8.90×9.00cm · 5.44s · sha `912ab40578900960` | `I`=圆圈+箭头、`V`=圆圈+横杠 |
| T1-4 简支梁均布 v_max/θ_A | `test/cases/stiffness_cases.py` 用例 1 | PASS · v=-2.5e-3m、θ=-2.0e-3rad（解析 5qL⁴/384EI、qL³/24EI） | 13/13 |
| T1-5 两端固定梁中部集中 | 用例 6 | PASS · M(0)=M(L)=−PL/8=−5 kN·m | 同上 |
| T1-6 阶梯轴 τ/φ | 用例 7 | PASS · τ=15.915494 MPa、φ=9.947184e-3 rad | 同上 |
| T1-7 单跨刚架 | 用例 9 | PASS · M_CA=M_CD=8.8883 kN·m（手推 8.8889） | 同上 |
| T1-8 桁架 3 杆零杆 | 用例 8 | PASS · N_AD=N_CD=−7.0711 kN、BD 判为零杆 | 同上 |
| T1-9 悬空节点 | `acc_probe.py` | 拒答：`节点 '0'、'2' 只连了一个元件（悬空/开路）…给 spec 加 "open_ports": true 放行` | 原文未变 |
| T1-10 单节点自环 | 同上 | 拒答：`元件 R1 的两个节点相同（自环 1-1，画不出来）——请检查节点名拼写` | 原文未变 |
| T2 五连链路 | `e2e_schematic_problem.py` / `e2e_cases.py` / `w1_smoke.mjs` | 全绿：9 个环节 PASS / 0 FAIL；3 张卡 save→get 后图片路径仍在且文件存在 | run_all |
| T3 确定性 | `acc_probe.py --repeat 20` | **20 次 → 1 种 sha256**；min 5.30 / max 5.51 / avg 5.39s | 见上 |
| T3 并发 | 两进程同时渲染不同 spec | 两进程均 ok、PNG 落盘、**无 `tex_compile_failed`** | 各有独立 mkdtemp 工作目录，`-C` 只读共享缓存 |
| T4 与 v1.7.8 逐张比对 | 42 spec 原版 vs 新版 | Z7 阶段 **0 diff**；Z4 之后 9 张尺寸按设计改变，逐张见 §Z4 | `_verify/z7_corpus_diff2.log` |
| T5 体积 | 交付副本总体积 | **283.9 MB（超 ≤235MB 门槛）** | 构成见 §Z6-T5 |
| T5 时长 | `run_all.py` | **11.3 min（≤25min）**；单图 5.26s（≤8s） | 见上 |
| T6-1 9cm 宽可读性 | T1-1 按 9cm 宽插入 | 缩放 1.30×，**等效字号 12.83pt** | `_verify/t6_user_view.py` |
| T6-2 白底不透明 | T1-1 PNG | mode=RGB，**无透明像素** | 同上 |
| T6-3 A4 打印边距 | 600dpi 光栅量四边 | 左/上 1.92pt、右/下 2.04pt（页边框构造值正好 2pt） | 同上 |

## 2. Z1–Z7 各自做到什么程度

### Z1 刚度层（P0，做完）
- `analyze.py` 新增：梁 `v(x)`/`θ(x)`（`EI·v''=M` 分段 Gauss 精确积分）、轴 `φ(x)=∫T/(GJ)dx`、
  杆 `u(x)=∫N/(EA)dx`，统一在 `deformation` 字段。
- **超静定不再拒绝**：`beam`/`bar` 走力法（主体系 → 多余约束单位工况 → `ΣδX=-Δ`），
  `determinate:false` + `solved_by:"force_method"`，内力图与变形照常输出。
- 新模型族：`kind="truss"`（轴力、零杆、静定度）、`kind="frame"`（杆端内力、杆上均布载荷）。
- 变截面：`segments:[{x0,x1,E,I}]` / `[{x0,x1,Ip}]` 逐段积分，不取平均 EI。
- **先红（旧版行为）**：改动前对固端+辊梁返回 `determinate:false` + "Phase 1 不支持静不定"，
  无 R_B、无 M 图、无挠度 —— 这就是红项。
- **后绿**：`test/cases/stiffness_cases.py` **13 条手算锚点全过**（要求 ≥12）。
- 缺 E 时明确 `deformation.available=false` + `reason`，**不静默给 0**；但力法反力/内力仍给
  （等截面下 EI 约掉，这是物理事实，不是猜）。

### Z2 符号结账（P1，做完）
- `docs/symbols-audit-70.md`：**70 行**，68 类可画（过 S1 形状门）、2 类明确不画并给理由
  （OTA 跨导运放、陶瓷谐振器）。
- 8 个 P1 插槽**逐条交代去向**，无空白格、无"后续补"。

### Z3 run_all 自举 + 时长（P1，做完）
- `run_all.py` 新增 `_resolve_python()`：`DSH_VIZ_PYTHON` → 探测可 `import matplotlib` 的解释器 →
  都没有则把依赖 matplotlib 的 4 项**显式 SKIP 并打印原因**（不许静默 fail）。
- 报告头打印：选用解释器、来源（自动探测/环境变量）、matplotlib 有无。
- 实测：从随包 3.12（无 matplotlib）启动 → 自动选中 vision-toolkit 3.13 → **50/50 全绿**；
  时长 **41 min → 11.3 min**。

### Z4 构图（P2，部分）
- **长宽比**：给 circuitikz 路线接上 `_aspect_widen`（目标 1/1.4，因为页面比例比图元比例差 5–10%）：
  T1-1 1.760→**1.300**、G8 1.640→1.394、G10 1.759→1.328、G21 1.758→1.358、G23 1.758→1.369。
  45 个 spec 复测只剩 G19（1.623）。
- **几何可读性门**：`test/cases/tikz_geom_cases.py` 实测 **33 OK / 1 XX / 8 N/A**；
  G19 仍有 `glyph=4`、`lover=1`。**我这批加宽的 9 张图五条判据全 0**（没有引入新位移）。
- **G19 例外登记**：三运放仪表放大是左右对称的横向拓扑；等比缩放在数学上不改变长宽比
  （长边 9.95、短边 6.13 同比缩放），要变方只能把两个输入级纵向折叠 = 重写 U 型块放置规则。
  维持 33/34 + 例外，未有放宽判据。

### Z5 文档对齐（P3，做完）
- `HANDOFF.md`：删掉"只解静定 / 不做变形"，改写为力法 + 桁架/刚架 + 变形口径 +
  仍不支持清单（三维、板壳、塑性、稳定、疲劳、大变形、剪切修正）。
- `CHANGELOG.md` 新增 `## [1.7.9]`（含 Known issues）；`package.json` → `1.7.9`。
- `docs/schematic-symbols.md` 主表声明"96 行 = 96 个 REGISTRY 键"，与注册表实测一致。
- `index.js` 的 `mech_analyze` 描述补上 `truss|frame`、`segments`、`solved_by`、`deformation`。

### Z6 总验收（P0，在交付副本上跑，见 §1 T1–T6）
- T5 体积 **未达标**：283.9 MB > 235 MB（详见下）。
- 其余 T1/T2/T3/T4/T6 全绿。

**Z6-T5 体积构成（清理 `test/out` 与 `tools/tex-cache/tmp` 之后）**

| 目录 | MB | 说明 |
|---|---|---|
| `.pylibs` | 168.0 | pymupdf 108.3 + sympy 51.9 + mpmath 5.6 + schemdraw 2.1（随包纯 Python 依赖） |
| `tools/bin` | 49.2 | tectonic 引擎（离线编译必需） |
| `tools/tex-cache/formats` | 23.3 | 首次编译生成 |
| `tools/tex-cache/bundles` | 21.2 | 离线 TeX 包（必需） |
| 其余（scripts/docs/test/代码） | 22.2 | |
| **合计** | **283.9** | 同形态原始 v1.7.8 副本是 338.2 MB（本副本更小） |

说明：任务书写的 225.0 MB 与这里的 283.9 MB 差在打包口径（`build-delivery.py` 会剔除
`test/out`、`tools/tex-cache/tmp` 等运行产物；本环境没有 release 仓库，无法执行该打包步骤）。

### Z7 渲染性能（P1，做完）
- `schematic_grid._route`：整数索引 BFS，消除 2080 万次 `round`；等价性靠"先 O(1) 复现原浮点
  可达性判据，再用残差还原坐标"。
- `tikz_toolchain`：预置 `.aux`，tectonic 每次编译由 2 趟 TeX 降为 1 趟（2.2s→1.6s/趟）。
- **试过并否掉的**：校准预演（只编译最终一回合）进程内 5.09s，但全量对拍暴露 **6/38 个用例
  尺寸差 0.001cm**（4 位小数刀刃），违反"逐字节不变"，已完全回退。
- 实测：T1-1 33.5s→**5.26s（6.4×）**；G17 71.0s→**7.79s（9.1×）**；G7 50.9s→5.99s；
  42 spec 原版/新版 PNG **逐字节一致（0 diff）**。

## 3. 明确没做到 / 例外

1. **B1/B4/B6 无法执行**：交付副本 `zcode-v178` 不是 git 仓库（无 HEAD sha、无提交可比）。
   要闭合这三项，必须在 `D:\DSHwork\zcode-v161` 的 worktree 里提交并打 tag 后重跑。
2. **B5 未清零**：22 处 `D:\DSHwork` —— 18 处是历史报表/HANDOFF 的原话（记录当时的产物路径，
   改动等于篡改历史）、`test/make_crops_b19_4.py` 是未被 run_all 调用的一次性裁剪脚本
   （被 `tools/git_commit_bundle.py` 的清单引用，删了会破坏清单）、3 处是工具清单里的同名字符串。
3. **T5 体积 283.9 MB > 235 MB**：见 §Z6-T5 的构成表；需要 `build-delivery.py` 的打包口径才能闭合。
4. **Z4 G19**：几何门仍 33/34（`glyph=4`、`lover=1`），长宽比 1.623；已按任务书登记例外，
   未放宽任何判据。
5. **Z2 两个 P1 符号本轮不做**：OTA、陶瓷谐振器（理由写在 `docs/symbols-audit-70.md` 表内）。
6. **Z1 未覆盖**：三维、板壳、塑性、压杆稳定、疲劳、大变形、剪切变形修正；
   刚架只支持平面、杆件等截面（变截面靠 `segments` 拼）。

## 4. 改动文件清单（本轮实际落盘）

| 文件 | 改动 |
|---|---|
| `scripts/schematic_grid.py` | `_route` 整数索引重写；`_aspect_widen` 加 `min_ratio` 参数；circuitikz 路线接上列补齐 |
| `scripts/stiffness.py` | **新增**：平面桁架 / 平面刚架直接刚度法 |
| `scripts/analyze.py` | 变形层（梁/轴/杆）、力法超静定、truss/frame 入口、缺 E 口径 |
| `tools/tikz_toolchain.py` | `AUX_SEED` + `_compile` 预置 `.aux` |
| `test/cases/stiffness_cases.py` | **新增**：13 条手算锚点 |
| `test/run_all.py` | 解释器自举 + 依赖 matplotlib 项的 SKIP + 头部打印 + 登记 stiffness_cases |
| `test/selftest.mjs` | 变形口径与超静定两条断言按 Z1 更新（旧断言是"不做变形/静不定必须拒绝"） |
| `docs/symbols-audit-70.md` | **新增**：70 行结账表 |
| `docs/schematic-symbols.md` / `HANDOFF.md` / `CHANGELOG.md` / `index.js` / `package.json` | 文档与描述对齐 + 版本 1.7.9 |
