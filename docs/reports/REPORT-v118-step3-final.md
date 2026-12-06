# v118-step3 · K-16/K-18 两列折返最终报告（2026-12-03）

## 结论
- **G17 完成**：1.5 格收紧后 `page 10.024cm ≤ 10.05`、`cell_cm 0.8015 ≥ 0.80`，
  `net_labels 0`，VCHK V1/V2=0，roundtrip 0，probe 全绿，oracle pass。
- **G19 完成（回退方案）**：两列几何不成立（阶段簇宽 >7 格，实测 cell 只有
  0.569/0.579 且 I4 悬浮），按任务书改用「旧折行 + 真实正交折线桥」替代同名网标；
  `net_labels 0`、VCHK 0、roundtrip 0、probe 全绿、oracle pass。
- 全量：render 42/42 + oracle 42/42；probe_ink_v116 34/34；VCHK 34/34 无违规；
  roundtrip 34/34 无违规。

## 全量门
| 门 | 结果 |
|---|---|
| render（tools/sch_render_golden.py --all） | 42/42 |
| oracle | 42/42 |
| probe_ink_v116（--dir v2-progress） | 34 图 / 0 红 |
| V-CHK v0（严格，无白名单） | 34 图 / 0 违规图 |
| roundtrip（--tol 1.5） | 34 图 / 0 违规图 |
| sch_lint --all | 命令 exit 0；blocker=124 high=9 medium=0 info=67（存量工具口径，见未闭项） |
| sch_lint G17/G19 | 各 3 条 blocker（R07/R19/R21），与 e96b78b 基线同 3 条，未新增规则红 |

## G17 前后
| 项 | P2（e96b78b） | 本轮 |
|---|---|---|
| page_cm（宽×高） | 10.057 × 15.399 | **10.024 × 16.966** |
| cell_cm | 0.7257（I9 红） | **0.8015** |
| net_labels | 0 | **0** |
| VCHK V1/V2 | 0 | **0** |
| roundtrip | 0 | **0** |
| probe | I28 页宽 / I9 cell 红 | **全绿** |
| oracle | pass | **pass** |

实现（scripts/schematic_grid.py + test/cases/schematic_specs.py）：
1. `two_column_source_dx=0.5`：未归属阶段簇的 VCC 源及电源桩/抽头/端口整体右移
   0.5 格，列1 左缘从 −0.50 收进 0；
2. 跨阶段网（net6）的旧结点标记删除，列1 右界从 5.50 收回到 4.75（省 0.75 格）；
3. `TWO_COLUMN_GAP_X 0.60→0.30`（省 0.30 格）；
4. `two_column_col1_dx=-0.5`：列2 左收 0.5（BFS 跨网在列缝占 x=5.0/5.5 竖廊，
   原留缝 1.05 格），页宽再省 0.45cm，cell 过 0.80。

## G19 前后
| 项 | 旧折行（e96b78b） | 本轮（折行+真实桥） |
|---|---|---|
| page_cm（宽×高） | 10.017 × 14.878 | **10.017 × 16.213** |
| cell_cm | 0.8161 | **0.8176** |
| net_labels | 5（net7×3 / net8×2） | **0** |
| VCHK | V2 net7/8 分段网标 + V1 7/8 断分量 | **0** |
| roundtrip | net7/net8 NET 伪引脚 | **0** |
| probe | OK | **OK** |
| oracle | pass | **pass** |

两列尝试结论：按三阶段两列（U1/U2/U3 各一簇）实测 page 10.12/10.13、cell 0.579/0.569、
I4 4–5 只引脚悬浮（阶段簇宽 >7 格），判定该几何在 10cm 内不成立，按任务书 B 备选执行。

折行桥实现：`fold_bridge=True` → `_fold_labels_to_wires` 把每个跨面网的同侧切点
用竖线并联，再经上下架空隙的两条专用车道（错层 0.35 格、横向分两段避开 I31
≥80% 页宽长段）接回；桥全部为真实正交导线，无同名网标/假节点。为留车道，
G19 折行纵缝 1.6→3.2 格（页高 +1.34cm，probe 只查页宽）。

## 未闭项 / 风险
- `sch_lint` 的 blocker=124 是存量工具与 v2 sidecar 口径不一致（R07 读 `geom["wires"]`，
  v2 写 `wire_polys`；R19/R21 需要的 bodies axis/pins 未入 sidecar），e96b78b 同分布、
  本轮未新增；不是几何红。命令本身 exit 0。
- G17 cell 0.8015 仅比门限高 0.0015，后续标签/字号改动可能再破；G19 page 10.017
  距 10.05 余量 0.033cm、页高 16.2cm（I28 只查页宽，probe 全绿）。
- 未改主工作区 D:/DSHwork/v117-work；未改 G3 `rail_extend` / G22 spec。

## 复现
```
python tools/sch_render_golden.py --all
python D:/DSHwork/_archive/probe_ink_v116.py --dir test/out/schematic/v2-progress
python tools/vchk.py --dir test/out/schematic/v2-progress
python tools/roundtrip.py --dir test/out/schematic/v2-progress
python tools/sch_lint.py --all
```
