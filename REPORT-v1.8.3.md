# v1.8.3 死期限收口报告

[自检] HEAD=546258e（三笔修复提交；本报告单独提交在其后，tag v1.8.3 指向最终提交） 时间=2026-11-18

| # | 自检项 | 结果 | 证据 |
|---|---|---|---|
| B1 | clean-room（git archive 干净目录：geom + tikz_cases + oracle） | **PASS** | geom **34/34**、tikz_cases **TOTAL PASS**、渲染 **42/42**、预言机 **42/42**；日志 test/out/v183-logs/B1-clean*.log |
| B2 | 先红后绿（G19 修前 5 项红 → 修后 0） | **PASS** | 修前 `G19 XX lover=1 glyph=4`；修后 `G19 OK diag=0 wbody=0 lover=0 glyph=0 …`（十项全 0） |
| B3 | 变异全红 | **PASS** | `tikz_geom_cases.py --mutations` → `== MUTATIONS: PASS ==`（MUT-GEOM-b/d + MUT-L1…L8 + MUT-Z5） |
| B4 | 报告↔提交一致 | **PASS** | 见 §4 文件清单，与 `git show --stat 26c97b8 dd45395 546258e` 逐行一致 |
| B5 | 无绝对路径 | **PASS** | `tools/check_abs_paths.py`：**0 命中**（三个禁词） |
| B6 | 证据齐全 | **PASS** | 全部日志带 HEAD sha；G19 修复后 PNG：test/out/v183-logs/G19.png（119,273 B，与 clean-room 逐字节同尺寸） |

**五门数字**：geom **34/34**；golden **545 条 0 diff**；oracle **42/42**；`run_all` **53/53、0 跳过、0 失败、7.2 分钟**；w1 **48 吻合 / 4 模型差异 / 0 ✗ / 0 GAP**。

---

## 1. R1：G19 五项标注红 → 0（走路 A 的加强版，未走 C）

### 1.1 修前的 5 行明细（S1 产出）

```
G19  XX  lover=1  glyph=4
  lover : "V−V1iinn012mV|10mV"        # Vin1/Vin2 两对数值标签互压
  glyph : (V in2, own=Vin2, over=Vin1, 100%)   # Vin2 位号整块落在 Vin1 本体上
  glyph : (−10 mV, own=Vin2, over=Vin1, 96%)
  glyph : (10 kΩ, own=R2a, over=U3, 38%)        # R2a 数值右移进 U3 运放三角
  glyph : (10 kΩ, own=R2a, over=U1, 33%)        # 另一侧同样不够
```

几何不等式：R2a 本体右缘到 U3 运放墨迹只有 **0.5 格**，而 8pt 的 `10 kΩ`
PDF 渲染盒约 **1.26 格**；Vin2 的四个面分别被 Vin1 本体、去 U2 的引线、
自身竖直地引线、地轨结点圆堵死。

### 1.2 最终修法（只改 G19 的 per-case spec + 一个通用插线函数）

| 项 | 值 |
|---|---|
| `label_gap` | 0.52 → 0.20（任务书允许 ≤0.34） |
| `column_inserts` | [0.75, 9.5] |
| `row_inserts` | [7.5] |
| `des_faces` | `{"Vin2": "below-left"}` |
| 实现 | `scripts/schematic_grid.py::_insert_lines(drawing, cuts, axis)` |

`_insert_lines` 的规则：器件/块按**中心**整体平移（跨切线的本体不会被拉长）；
导线端点命中引脚/块端子时跟随其新坐标，其余点按切线平移；row 插入时同步平移
`supply_row`/`gnd_row`。

**关键 bug（S1 卡点，已修）**：首版在 x 插列时把 `gnd_row`（y 值）也按 x 切线平移了，
导致地轨在 9、地钉在 8，oracle 报"节点 0 的引脚分布在 5 个互不连通分量里"。
加 `axis == 1` 守卫后 oracle 恢复 42/42。

### 1.3 修后实测

```
G19  OK    diag=0 wbody=0 lborder=0 lover=0 btov=0 dot=0 wire=0 detach=0 glyph=0 pair=0
page = 9.95 x 6.35 cm   ratio = 1.567   （原 1.623）
oracle = True（12 条网表边全部对上，无短路/悬空）
```

- **判据线一个字未改**：`label_on_glyph` 8% 阈值、`label_on_wire`、R25/R27 等全部原值。
- **G19 没有被摘掉、没有跳过**：仍在 34 张里，几何门 34/34。
- 未缩字号（仍 8pt）、未删标签、未把标签甩到图外（`label_detached=0`、`label_border=0`）。

### 1.4 为什么不是路 C

路 A 已把 5 项打到 0，且顺手把比例从 1.623 收到 1.567，没有触发"重定 42 张基线"
的代价（只动本题 spec），因此不需要登记例外、不需要 `docs/g19-labels.md` 的兜底算式，
也不存在"33/34"的分母问题。**结论：34/34。**

---

## 2. R2：mpl 通道机器可读定性（选 4A）

- `scripts/schematic.py`：返回体新增 `backend_note`。
  - mpl / `mpl-grid` / `schemdraw-matplotlib` / 降级：`"legacy-mpl: 只保证拓扑与符号，不保证排版（R12/R13/R26/R27 为 info）"`
  - circuitikz 主通道：`null`
- `index.js`：`viz_schematic` 返回体透出 `backend_note`，summary 里显性打印
  "通道定性：…"；工具描述同步写 `legacy 兼容通道`。
- `test/cases/schematic_backend_cases.py`：新增 **D7** 断言
  （mpl 必须以 `legacy-mpl:` 开头且含"不保证排版"；circuitikz 必须为 `null`）。
- 三处口径一致：README 已知问题 1 / 工具描述 / 返回体。
- 未做 4B（恢复四条判据并真修，预估 2–3 天，按任务书不选）。

---

## 3. §5 文档纠偏

- README 已知问题第 3 条改为当前态：**48 项数值吻合 / 0 项不符 / 0 项未输出**；
  挠度-转角、变截面、特征阻抗"均已实现并有独立手算锚点"。
- 全仓 `能力缺口` 检索：CHANGELOG 两处指这四条的表述已改为"未实现/未输出"；
  `docs/problem-audit.md`、`HANDOFF.md` 的历史叙述保留（指分类瑕疵，不指这四项）。
- `docs/g19-aspect.md` 更新为"已解决（1.623 → 1.567）"，保留 v1.8.1 量化过程作历史。

---

## 4. 提交清单（B4 逐行对）

```
26c97b8 fix(G19): 五项标注红清零——按图插列/插行 + label_gap 0.20 + Vin2 位号面钉 below-left
        scripts/schematic_grid.py | test/cases/schematic_specs.py
dd45395 feat(R2): viz_schematic 返回体加机器可读 backend_note（mpl=legacy-mpl，主通道=null）+ D7 断言
        scripts/schematic.py | index.js | test/cases/schematic_backend_cases.py
546258e docs: README/CHANGELOG/G19 量化文档改为 v1.8.3 当前态
        README.md | CHANGELOG.md | docs/g19-aspect.md | package.json
```

---

## 5. 部署（由 lead 执行，本棒不碰部署副本）

部署副本当前基准：`v1.8.2 = b9eed54`（0 dirty）。tag `v1.8.3` 已在同一 git 对象库里
（worktree 与副本共用 refs），**不需要再 fetch**，一条命令：

```powershell
git -C "C:/Users/GGY10/.dsh/bundles-src/dsh-mech-workbench" reset --hard v1.8.3
```

预期 HEAD = `git -C ".../dsh-mech-workbench" rev-parse v1.8.3^{commit}`
（= 本报告的提交 sha；`git log --oneline -1` 应显示 v1.8.3 的收口提交）。

回滚锚点：`b9eed54`（v1.8.2）。

部署后确认：

```powershell
git -C "C:/Users/GGY10/.dsh/bundles-src/dsh-mech-workbench" status --short   # 应为空
git -C "C:/Users/GGY10/.dsh/bundles-src/dsh-mech-workbench" log --oneline -1
```

本轮 `index.js` 有改动（backend_note），**建议重启 DSH 插件进程**让工具描述生效。

---

## 6. 交付物

- 分支 `fix/v183`，tag `v1.8.3`
- bundle：`D:/DSHwork/_archive/zcode-v161-v183.bundle`
- 交付副本：`D:/DSHwork/zcode-v183`（文件数 / 体积 / `__pycache__` 见交付消息）
- GitHub：`_archive/push_inc.py v1.8.3`（增量推 main；结果见交付消息）
