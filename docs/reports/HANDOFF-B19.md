# B16–B19 交接文档

> 基线 v1.7 电路图引擎，`D:\DSHwork\zcode-v161`，分支 `feat/schematic-v2`
> 交接时刻：HEAD = `33e98d1`（B16 十笔 + B17 一笔 + B19 一笔 = **12 笔新 commit**）
> bundle：`D:\DSHwork\zcode-v161-b19.bundle`

---

## 1 数字总表

| 指标 | B15 旧 | B16/B17/B19 新 |
|---|---|---|
| 渲染成功 | 42/42 | **42/42** |
| lint 全绿（27 条规则） | 0 | **30/42**（matplotlib 路径） |
| oracle 连通性 | 0（未独立验证） | **36/42** |
| circuitikz 路径 | 无 | **3/3 对照全过 6 判据** |
| 符号校样 | 0 | **59 类 PASS / 3 张 PNG** |

## 2 三条技术路线并存（交接后选一条主线）

| 路线 | 分支 | 状态 | 说明 |
|---|---|---|---|
| **matplotlib** | feat/schematic-v2 | 36/42 oracle ✓, 30/42 lint | 器件边模型已建成，剩余 12 张红是已知问题 |
| **circuitikz** | feat/schematic-v2（同分支） | 3/3 对照全过 | tikz_emit.py 只翻译，不决策；推荐走这条 |
| **schemdraw** | （B15 旧引擎） | 不可用 | 已淘汰 |

**建议**：circuitikz 路线是终局方案（符号/标签/定长/字距全交给库），matplotlib 路线冻结当退路。

## 3 关键文件变更（本轮 7309 行新增）

### 引擎（不改——下游所有渲染共用）
| 文件 | 状态 | 说明 |
|---|---|---|
| `scripts/schematic_grid.py` | **新增 1050 行** | 器件边模型：格点嵌装/定长本体/半格 BFS/桥式专用嵌入/轨走廊 |
| `scripts/schematic_symbols.py` | 修改 | 包络化（本体填满 1.0 格）+ 半导体空心 + 三端块约定（±1,0 端子） |
| `scripts/schematic_v2.py` | 修改 | render() 重写接 grid 引擎 + geom sidecar 加 bodies/texts/block_rects |
| `test/cases/schematic_specs.py` | 修改 | G12/G22 桥式 D3/D4 极性翻正 |

### lint（27 条）
| 文件 | 状态 | 说明 |
|---|---|---|
| `tools/sch_lint.py` | **重写** | 24 条旧口径修正 + R19-R24 新增 + R25-R27 标签层（本轮 B17） |

### oracle
| 文件 | 状态 | 说明 |
|---|---|---|
| `tools/schematic_oracle.py` | 修改 | 剔除集适配 bodies/block_rects + SVG text 兼容 + 度1引脚合法 |

### circuitikz（B19 新增）
| 文件 | 状态 | 说明 |
|---|---|---|
| `tools/tikz_emit.py` | **新增 421 行** | geom → TeX 翻译器（29 种元件 + SI 计数 + 位号下标） |
| `tools/tex_probe.py` | **新增 129 行** | tectonic 编译 + pymupdf 量测自检 |
| `tools/tikz_batch.py` | **新增 132 行** | 三张对照 + 两遍编译物理尺寸校准 |

## 4 lint 27 条规则清单

| code | 名称 | 级别 | 当前状态 |
|---|---|---|---|
| R01 | 输出文件完整 | blocker | ✓ |
| R02 | 宽 ≥1500 px | medium | 1 处（F3） |
| R03 | 白底 | high | ✓ |
| R04 | viewBox | medium | ✓ |
| R05 | 网表连通 | blocker | 5 处（oracle 匹配问题） |
| R06 | 无开路 | blocker | ✓ |
| R07 | 引脚落线+同网 | blocker | 2 处 |
| R08 | 本体不压节点 | high | 1 处 |
| R09 | 本体不互叠 | high | 3 处 |
| R10 | 走线正交 | high | ✓ |
| R11 | 走线不穿本体 | high | 5 处（force L 折中） |
| R12 | 标注互不重叠 | high | ✓ |
| R13 | 标注不压本体 | medium | ✓ |
| R14 | 地符号 | medium | ✓ |
| R15 | 字号 | high | ✓ |
| R16 | 画布尺寸 | high | ✓ |
| R17 | 命名一致 | low | ✓ |
| R18 | 无 unsupported | blocker | ✓ |
| R19 | body-off-segment | blocker | ✓ |
| R20 | dangling-wire | blocker | 1 处 |
| R21 | pin-side-mismatch | blocker | ✓ |
| R22 | bare-node-label | high | ✓ |
| R23 | solid-semiconductor | high | 1 处 |
| R24 | body-stretched | blocker | ✓ |
| **R25** | **label-detached** | **blocker** | ✓ |
| **R26** | **label-on-wire** | **blocker** | 22 处（密集图结构性问题） |
| **R27** | **label-ambiguous** | **high** | 18 处（同上） |

## 5 剩余工作精确清单

### 5.1 R26/R27（22+18 处）—— 标注层结构性问题
**根因**：owner 绑定标注后，标注贴体 → 必然靠近引线（R26）和相邻本体（R27）。
**修法**：先修 inner key（见 5.2），BFS 不穿块后，走线让出标注空间 → R26/R27 大部分自然消除。
**残余**：密集图（G17/G19/G22/G24）的标注间距可能仍不达 0.3 格 → 需要加列/拉宽。

### 5.2 inner key 尺度（R11×5 的根因）
**现状**：`block_glyph` 用 ×2 索引，`passable` 用 `_k`（×1e5）查 → 永远不匹配 → inner 死码。
**修法**：`block_glyph` 改用 `_k()` 索引（已试过，因 BFS 大面积重搜而回退）。
**正确做法**：修 inner 后，为每块在四边保留 1 格 BFS 通道（在 place_blocks 时预留走廊边）。
**预计**：R11×5 消除 + R26/R27 大幅改善。

### 5.3 oracle（R05×5：G9/G25/L2/L5/F3）
**修法**：oracle TOL 已放宽到 1.0 pt。每张需单独看：
- G9/G25：force L 连通后引脚到轨引线的终点与 oracle 预期的 rail 端点匹配差
- L2/L5/F3：块间走线交叠/短接/浮空

### 5.4 对称图模板（7 张：G4/G5/G6/G10/G11/G12/G13）
**修法**：按 B17 §2 的参数化几何表直接布置，不走通用搜索。
**G12 桥式**需菱形四臂等长——当前引擎仍是两列竖腿。模板需定义：
四管位置（含对角/斜臂）、AC 进出点、负载挂点、+/- 轨。

### 5.5 F3 U 形布局
反馈环 S1→G1 需要双行蛇形块布局。当前单行 24 格宽超画布。
**修法**：block 布局支持两行（第一行 G1→G2→G3，第二行 H→S1 反馈回 G1）。

### 5.6 变体 + 符号校样
9 张变体图 + 354 张符号校样。等主体 42 张全绿后处理。

## 6 环境信息

| 工具 | 位置 | 版本 |
|---|---|---|
| Python | `C:\Users\<you>\.dsh\cache\dsh-vision-toolkit\python\0eaa22a0...` | 3.13 |
| tectonic | `D:\DSHwork\zcode-v161\tools\bin\tectonic\tectonic.exe` | 0.17.0 |
| pymupdf | `D:\DSHwork\zcode-v161\.pylibs`（wheel 解压） | 2.1 |
| matplotlib | 同 Python 自带 | 3.x |
| tectonic cache | `D:\DSHwork\mech-iteration-v1.2\tex-spike\cache` | 43.6 MB |

**网络**：`github.com` 直连超时 → 用 `gh-proxy.com` 镜像；`pypi.org` 通。

## 7 怎么验证

```bash
# 1. 渲染 42 张
set PYTHONPATH=D:\DSHwork\zcode-v161\.pylibs
python tools\sch_render_golden.py --all

# 2. lint
python tools\sch_lint.py --all

# 3. circuitikz 三张对照
python tools\tikz_batch.py

# 4. 符号校样
python tools\sch_symbol_sheet.py

# 5. bundle
git bundle create zcode-v161-b19.bundle feat/schematic-v2 --all
```

## 8 下次会话的开工命令

```bash
cd D:\DSHwork\zcode-v161
git log --oneline -5     # 应见 33e98d1 为 HEAD
git branch               # 应见 feat/schematic-v2
```
