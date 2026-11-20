# ANSI/IEEE 逻辑门符号参考（v1.10.0 T8）

## 1. 来源与许可

| 项 | 值 |
|---|---|
| 参考皮肤 | netlistsvg 默认数字皮肤 `default.svg` |
| 来源 | https://github.com/nturley/netlistsvg |
| 许可证 | MIT |
| 本仓库是否包含其文件 | **未 vendor**：仓库内没有任何 netlistsvg 的 SVG/JS 文件，仅参考其几何比例 |

本项目的门轮廓由 `scripts/gate_skins.py` 按下面的比例表**重画为折线**，
由 `tools/tikz_emit.py` 发射进 TikZ。这样做的原因有二：

1. 判据只能量"自己的墨迹"——用 `\node[ieeestd and port]` 之类现成符号，
   SVG 里量不到轮廓，判据会退化成"相信 TeX 宏名"；
2. `tools/schematic_oracle.parse_svg` 不采样 `C/Q/A` 曲线命令，圆弧必须
   自己折线化才能进入连通性/形状判据。

## 2. 比例表（唯一事实源：`scripts/gate_skins.py`）

- 门体高 **0.70 格** = 25 个皮肤单位 → **u = 0.028 格**
- 坐标：皮肤单位，y 向下，原点 = 门体左上角
- 「引脚」列为相对门体左上角的落位（格 = 单位 × u）

| 门 | 轮廓 | 体尺寸 | 反相泡 | 输入脚 | 输出脚 |
|---|---|---|---|---|---|
| AND | `M0,0 L0,25 L15,25 A15 12.5 0 0 0 15,0 Z` | 30×25 | 无 | (0,5) (0,20) | (30,12.5) |
| NAND | 同 AND | 30×25 | cx=34,cy=12.5,r=3 | (0,5) (0,20) | (36,12.5) |
| OR | `M0,0 A30 25 0 0 1 0,25 A30 25 0 0 0 30,12.5 A30 25 0 0 0 0,0` | 30×25 | 无 | (2,5) (2,20) | (30,12.5) |
| NOR | 同 OR | 30×25 | cx=34,cy=12.5,r=3 | (2,5) (2,20) | (36,12.5) |
| XOR | OR 平移 +3，另加前弧 `M0,0 A30 25 0 0 1 0,25` | 33×25 | 无 | (2,5) (2,20) | (33,12.5) |
| XNOR | 同 XOR | 33×25 | cx=36,cy=12.5,r=3 | (2,5) (2,20) | (38,12.5) |
| NOT | `M0,0 L0,20 L20,10 Z` | 20×20 | cx=24,cy=10,r=3 | (-1,10) | (27,10) |
| BUFFER | 同 NOT 去泡 | 20×20 | 无 | (0,10) | (20,10) |

矩形（IEC/GB）皮肤保留为 `gate_style="iec"`：体 1.0×0.7（NOT/BUFFER 0.5×0.7），
体内运算符 `&` / `≥1` / `=1` / `1`，反相泡直径 0.12 格。

**落位约定**：布局层把输入端子统一放在**槽位左边界**（= 符号引线外端），
OR/XOR 的 2u 内收与 NOT 的 −1u 由发射器补一段水平引线接上符号轮廓；
输出端子落在体右边或泡外缘。这样布线器"端子左侧即体外"的假设不被打破。

## 3. 判据对照（`scripts/gate_shape.py`）

| 皮肤 | 判据 | 抓什么 |
|---|---|---|
| ansi | `gate-and-shape` | AND/NAND 必须是"左直边 + 右圆弧"，不许四边全直 |
| ansi | `gate-or-shape` | OR/NOR 左边必须是曲线（无贯穿竖直线） |
| ansi | `gate-xor-arc` | XOR/XNOR 前方 3u 必须有平行弧（中线处出现两个 x 簇） |
| ansi | `gate-not-triangle` | NOT/BUFFER 必须是三角形（存在长斜边） |
| ansi | `gate-bubble` | NAND/NOR/XNOR/NOT 必有输出泡，其余不许有 |
| ansi | `gate-pin-on-edge` | 输入脚在槽位左边界、输出脚在体右边/泡外缘（0.01 格） |
| ansi | `gate-no-inner-symbol` | 异形门体内不许再印 `&`/`≥1`/`=1` |
| iec | `iec-gate-rect` | 必须是矩形墨迹 |
| iec | `iec-gate-op` | 体内必须有 `&`/`≥1`/`=1`/`1` |
| iec | `iec-gate-bubble` | 泡语义同 ANSI |
| iec | `iec-gate-pin-on-edge` | 同 ANSI 口径 |

皮肤无关判据（两套共用）：E1–E7（`scripts/digital_electrical.py`）、
D5 无斜线 / D6 跨度 / D7 端口在最外列。

## 4. 变异（证伪性来源）

| 变异 | 期望红在 |
|---|---|
| MUT-G1 | ansi 下 AND 画成矩形 → `gate-and-shape` |
| MUT-G2 | OR 左边画直 → `gate-or-shape`（同时 D5 允许红） |
| MUT-G3 | XOR 去掉前弧 → `gate-xor-arc` |
| MUT-G4 | NOT 画成矩形 → `gate-not-triangle` |
| MUT-G5 | NAND 少输出泡 → `gate-bubble` |
| MUT-G6 | 输入脚挪进体 0.1 格 → `gate-pin-on-edge` |
| MUT-G7 | ansi 下 OR 画成矩形 → `gate-or-shape` |
| MUT-G8 | iec 下画异形 → `iec-gate-rect` / `iec-gate-op` / D3 |
