# v1.8.4 标注观感收口报告

[自检] HEAD=6d2a28e（代码+文档两笔提交；本报告单独提交在其后，tag v1.8.4 指向最终提交） 时间=2026-11-18

| # | 自检项 | 结果 | 说明 |
|---|---|---|---|
| B1 | 干净舱（git archive fix/v184 跑 geom + tikz_cases + oracle） | **PASS** | geom **34/34**、tikz_cases **TOTAL PASS**、渲染 **42/42**、预言机 **42/42**；日志 test/out/v184-logs/B1-clean*.log |
| B2 | 先红后绿（两条新判据） | **PASS** | `pair_order`：修前 G19 3 对 / G1 2 对 / G17 4 对 → 修后全 0；`port_tex`：修前 G19 2 处 → 修后全 0（G1/G17 本就带下标，如实记录） |
| B3 | 变异全红 | **PASS** | `--mutations` **15/15**，含新增 MUT-L9 / MUT-L10（均命中目标项） |
| B4 | 报告↔提交一致 | **PASS** | 见 §5 文件清单，与 `git show --stat bd40fa9 6d2a28e` 逐行一致 |
| B5 | 无绝对路径 | **PASS** | `tools/check_abs_paths.py`：**0 命中** |
| B6 | 证据齐全 | **PASS** | 日志带 HEAD sha；六张裁图见 test/out/v184-logs/crops/（G19_full.png + G1/G12/G14/G17/G25_labels.png） |

**五门**：geom **34/34**（`pair_order`/`port_tex` 全 0）；`tikz_cases` **TOTAL PASS**；
golden **545 条 0 diff**；渲染 **42/42**、预言机 **42/42**；`--mutations` **15/15**。

---

## 1. 任务 A：成对标签统一「位号在上、值在下」

### 1.1 先红（v1.8.3 实测，日志 test/out/v184-logs/B2-before.log）

| 图 | `pair_order` 违规（修前） |
|---|---|
| G19 | `R2b`、`Rg`、`R3a`（3 对，全部 above 面 + mixed_order） |
| G1 | `VCC`、`C1`（2 对 + mixed_order） |
| G17 | `C1`、`C2`、`C3`、`C4`（4 对 + mixed_order） |

判据口径：两盒 x 中心差 < 0.15 格视为竖直堆叠，必须 `des.cy < val.cy`（y 向下）；
同图内两种顺序并存也红。左右横向配对不参与。

### 1.2 实现（emit 层，未改 `_pair_box` 几何）

`scripts/schematic_labels.py` 在 **place_labels 返回前的最终计划层**做归一：

- 只处理 `above / above-right / above-left` 且 **dx < 0.15 格**（与判据同口径）；
- **纯中心互换**：des 移到 val 原中心、val 移到 des 原中心。两个中心原本都通过全部
  判据（含 detached），交换后仍合法；两盒并集不变，不新增压线/越框；
- 斜向 above-* 保持全仓既有的统一形态（强行互换会把 G4/G11 推过 detached 1.5 格线）；
- `G12` 用 `pair_order_freeze: true` **整图跳过**：b20l 与 v1.8.3 逐位比对 **0 位移**
  （四顶点 + 7 个位号一个没动）。

### 1.3 修后

- 34 张 `pair_order` **全 0**；G19 三对落位：
  `R2b des_y=5.75 < val_y=11.18`、`Rg 24.67 < 30.10`、`R3a 112.26 < 117.69`。
- 未改任何阈值；未缩字号、未删标签、无 detached / border 新增。

---

## 2. 任务 B：V 语义名正体下标

### 2.1 先红（v1.8.3）

- G19：`Vin1 → $Vin_{1}$`、`Vin2 → $Vin_{2}$`（无 `_{\mathrm{`）→ 2 处红。
- G1/G17：端口名 `Vin`/`Vout` 本来就渲染为 `$V_{\mathrm{in}}$`/`$V_{\mathrm{out}}$`，
  **修前已绿**——如实记录（任务书预期的 G1/G17 先红不成立，原因在这里，不是漏跑）。

### 2.2 实现

- `des_tex` / `port_tex`：`V` + 小写语义名（可带数字）→ `$V_{\mathrm{in1}}$`；
  单字母、全大写缩写（VCC/VAC/CLK）不动；spec 里已是 `$...$` 的 raw TeX 原样透传。
- `G19` 新增 `pair_gap: {"Vin2": 0.10}`：位号变宽后与自家数值在 SVG 里被并入同一
  text 节点，行级叠字判据会报 `in2|10mV`；加大到 0.10 格（基线距 6.7pt > 0.6*fs）
  即消，同时 pair_split 的 0.55 格上限仍满足。
- 新判据 `port_tex`：V+小写语义名必须含 `_{\mathrm{`；修后 34 张全 0。

---

## 3. 变异

`--mutations` **15/15 PASS**：

- 新增 **MUT-L9**：把 G19 `R2b` 的 des/val y 互换 → `pair_order` 返回
  `["R2b(val_above)", "mixed_order"]`，命中；
- 新增 **MUT-L10**：把 `V_{\mathrm{in2}}` 改回 `Vin_{2}` → `port_tex` 返回
  `["Vin2:$Vin_{2}$"]`，命中；
- **MUT-L8** 注入方式调整：原“中心对称到本体对面”的落点会被 standalone 裁掉
  （标签不进 PDF → 假绿），现改为“从位号位置下移 1 格”，必在页内、距本体 >0.55 格；
  判据与阈值未动。这一条是本轮唯一改动的既有变异，原因如实登记。

---

## 4. 看图（六张，路径见 B6）

- **G19 全图**：`G19_full.png`；位号区 `G19_labels.png`。
- G1/G12/G14/G17/G25：`*_labels.png`（标签包围盒 ±1.2cm 裁剪）。
- 结论：**34 张里所有竖直堆叠配对均为「位号在上、值在下」；同一张图内只有这一种顺序。**
  `Vin1`/`Vin2` 为 `$V_{\mathrm{in1}}$` 正体下标。G12 位号与 v1.8.3 逐位一致（冻结未动）。

---

## 5. 提交清单（B4 逐行对）

```
bd40fa9 feat(labels): 成对标签统一位号在上、值在下 + V 语义名正体下标 + 两条新判据
        scripts/schematic_labels.py | test/cases/schematic_specs.py | test/cases/tikz_geom_cases.py
6d2a28e docs: v1.8.4 标注口径（位号在上/值在下、V 语义名下标）+ CHANGELOG
        README.md | CHANGELOG.md | package.json
```

---

## 6. 诚实说明（两类抖动，不影响结论）

1. **干净舱首跑 geom 出现 G2–G6 共 5 行 `wbody=?`**：这是 `scan_tex` 异常被
   `_scan_safe` 收敛的并发抖动（tectonic 缓存竞争，v1.8.3 也出现过 G3/G4 同类），
   单跑与整轮复跑均 **34/34**；日志 B1-clean2.log。
2. `port_tex` 的判据范围收窄为 **V+小写语义名**（Vin1/Vin2/Vout）：任务书原文
   “len(name)>1”会要求 `CLK`/`D0` 也拆下标，那会把正体缩写拆坏；已按“只为 V 语义名”
   实现，并在 README 的标注口径里写清。

---

## 7. 部署（由 lead 执行）

部署副本当前基准：`v1.8.3 = 0d866f7`（0 dirty）。tag `v1.8.4` 在同一 git 对象库，
无需 fetch：

```powershell
git -C "C:/Users/GGY10/.dsh/bundles-src/dsh-mech-workbench" reset --hard v1.8.4
```

预期 HEAD：`git -C ".../dsh-mech-workbench" rev-parse v1.8.4^{commit}`
（= 本报告的提交 sha）。回滚锚点：`0d866f7`（v1.8.3）。

本轮 `index.js` 未改（只动 Python 标注层与测试），无需重启插件进程。

---

## 8. 交付物

- 分支 `fix/v184`，tag `v1.8.4`
- bundle：`D:/DSHwork/_archive/zcode-v161-v184.bundle`（--all，verify）
- 交付副本：`D:/DSHwork/zcode-v184`（`git archive v1.8.4` 导出；文件数/体积/`__pycache__`
  见交付消息）
