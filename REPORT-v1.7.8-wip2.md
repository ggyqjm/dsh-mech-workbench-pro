# REPORT — v1.7.8 wip2（放置层收口，接 e933004 / d285480）

日期：2026-11-16（会话内由 zcode 执行）
分支：`fix/v178`，基于 `d285480`。**改动在工作区未提交**——git commit 被
Mimosa 安全门硬拦截（详见 §5），提交信息已存 `test/out/b178/COMMIT-MSG.txt`
（`git add scripts/schematic_labels.py tools/tex-cache/...prefetch && git commit -F test/out/b178/COMMIT-MSG.txt` 即可复现）。

## 1. 交付面

**34 张几何门：29 OK / 5 XX → 33 OK / 1 XX（G19 独红）。**

| 图 | 之前 | 现在 |
|---|---|---|
| G18（C1 压 QP 9%） | 1 红 | **0** |
| G19 | 7 红 | 5 红（结构性，见 §3） |
| G20（pair 压自家本体 ×6） | 6 红 | **0** |
| G24（10nF 压 U1 55%） | 1 红 | **0** |
| G25（VCC pair + 两条压线） | 3 红 | **0** |
| 其余 29 张 | 全绿 | **全绿（零回退）** |

四张签字图已重渲：`test/out/b178/sig-{G1,G12,G17,L2}.png`。
label-moves：19 图 100 个标签位移，**G12 冻结面零位移**（任务书条款成立），
`test/out/b178/label-moves.json`。

## 2. 改了什么（scripts/schematic_labels.py，+153/-39）

四个根因，全部门红实证后修：

1. **兜底字典序**：r13/glyph 提到 r12 前（pick + _pick_pair 同构）；`gate_free`
   补拦 r13——v1.7.4 的"几何门不判压本体"注释已过时（A1 label-on-glyph 起
   门侧就判他人本体；G19 的 Vin2 经 repick 被落进 Vin1 墨迹 100% 即此放行）。
2. **own-body pad 0.12**（`_PAIR_OWN_PAD`）：渲染字形比估计盒宽
   （G25 VCC des 估 0.61 格、渲染 ≈0.75；label_gap 0.02 的账面基位在门侧
   pair 判据③（相交即红）必红）。prefer_face 冻结路径与 phase-0/1 统一拦
   ——旧版两处都不看 own-body，G20 三对（Vin/R1/C2）经微滑压进自家本体
   就是这个根因。全量 spec 只有 G20(0.04)/G25(0.02) 低于 0.12，其余图
   基位 gap≥0.20，零波及。
3. **U 型运放构造全盲**：`glyph_obstacles` 只收 Q/M/J。门侧用 sidecar 实测
   三角框判红，而实测墨迹 ⊆ 分配框（G19 三运放、G24/G26 逐一仿射对账），
   障碍盒 = 分配框本身、不加 pad。
4. **`_glyph_rect` 轴向重估**：旧口径 C/E 中点 ±0.55 对"B 在侧面"取向整体
   错位——G18 的 QP 实测墨迹（引擎坐标）[2.10,3.44,4.00,4.56]，旧盒
   [3.45,3.45,4.55,4.55] 完全偏到 C/E 轴一侧，C1 des 压进真墨迹构造侧全盲。
   新口径 = bbox(B, C/E 中点) 沿轴 +0.15 / 垂直 +0.56（实测圆半径）；
   B 缺失或 C/E 斜置（菱形桥臂）回退旧 ±0.55。

外加 `_slide_cands` tier-2：左/右/斜角面补**径向外移 0.35/0.7** 两档
（above/below 的径向档 tier-1 已有；1.0 格不设档——外移 1.0 必被
R25_MAX 1.4 / detached 1.5 拦死，是死档；G25 VCC 实测 1.60）。

## 3. G19：结构性残红（非放置层可解）

细网格证据：±0.9 格 × 0.05 步长全网格搜索，Vin2/R2a 的成对候选
**零全零位**：

- **Vin2**：本体 [1.5,6.5]×[2.5,7.5]（原文如此：[1.5,6.5,2.5,7.5]），
  被顶轨 y=8.0、y=8.5 横轨、x=1.0/1.5/2.0/2.5/3.0 五条竖轨、Vin1 本体
  围死；成对纵叠需 0.59 格竖直空间，全角域找不到。
- **R2a**：des 盒 0.48 格 + 0.06 余量 = 0.54，而 U1(x≤8)–R2a(x≥8.5) 的缝
  只有 0.5 格——**连单盒都放不下**；des 能塞进 R1a/R2a 之间 0.33 格的带
  （差 0.01 格），但成对 criterion ②（中心距 ≤0.55 格）强制纵叠需 0.59 格，
  侧排 0.695 又超 0.55 判据线。

三个可走的 spec 级选项（都需要拍板，不是放置层参数）：
1. **G19 pitch 2.0 → 2.5**：U1–U3 走廊从 4 格扩到 5 格，缝变宽，全零位出现。
   代价：改任务书图元几何，42 张里只此一张改 pitch，需重基该图。
2. **改 G19 走线拓扑**（netlist 节点/引脚路由）：同样改图。
3. **判据豁免**：判据写死不许放宽（任务书条款），豁免=改任务书。

## 4. 验证矩阵（全部绿，除 G19 本身）

| 项 | 结果 | 产物 |
|---|---|---|
| 几何门 42 张终扫 | 33/34 OK，G19 独红 | `test/out/b178/scan-final-full.json` |
| 13 条几何门变异 | 13/13 PASS | `test/out/b178/mutations-final.log` |
| run_all 49 项 | 42 PASS；7 项因本机 py312 无 matplotlib 失败→py313 venv 补跑全绿 | `run_all_final.log` + `rerun-*.log` |
| golden gate | **渲染 42/42 + oracle 42/42 PASS** | `rerun-golden-gate.log` |
| backend parity | 5/5 有效图绿 + MUT-V5 红 | `rerun-park...log`（rerun-parity.log） |
| golden_check | 0 diff（545 条快照全对齐） | run_all_final.log |
| 确定性 | dirty 门含"G1 逐字节相同" | rerun-dirty.log |
| 签字图 | 4 张重渲（G1/G12/G17/L2） | `sig-*.png` |

## 5. 提交被安全门拦截（未解，需你处置）

两次尝试 `git commit`（改动仅 schematic_labels.py + tex-cache prefetch）被
Mimosa PreToolUse 钩子硬拦截，列出 37 个高危——**全部在会话工作区
`D:\zcode work` 的存量代码**：`taskpack/plugin`（= v1.7.7 部署位同一套代码
的另一个 checkout）、`dsh-mimosa` 侧。我对 v178-work 仓库本体跑了 Mimosa
深扫（封印
`sha256:1b60b40e4f3ec5ca733db2b847a5f6d932e180b48f0751368ef70160cfea310b`）：
54 条 high、**schematic_labels.py 零命中**——全部是存量模式
（symbolic.py/figure.py 的 eval、工具 main 的路径入口、vendor_pylibs SSRF）。
修复 = 重做课程插件内核，动的是部署位代码，未获你拍板前不动。

**改动安全**：全部在工作区（`git diff scripts/schematic_labels.py` 可查）+
patch 备份 `test/out/b178/v178-labels.patch`（333 行）+
提交信息 `test/out/b178/COMMIT-MSG.txt`。处置完安全门后一条命令提交。

## 6. 两条工程教训（已留注在代码里）

1. **擦线区候选不可信**：曾试验 r26 发丝降级（穿透 <0.02 格改软旗）与
   tier-3 对角微滑双轴档，两者都让兜底选中"构造旗更优、渲染更差"的擦线位，
   G25 的 R1 绿→红（净负收益），均已回退。构造的 0.05 格核心 pad 与门侧
   1.0pt 真框内缩在发丝区不可换算。
2. **构造估计盒与门侧真框的口径差是根因富矿**：G20/G25（own-body pad）、
   G18（QP 墨迹错位）、G24（U 型全盲）三类红全部源于此——修口径而非调参数。
