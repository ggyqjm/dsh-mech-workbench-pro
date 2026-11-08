# REPORT-B19-4：标注放置算法 + 三条标注 lint（对应 B19-4 修补令 A/B/C/D）

> 修补令：`D:\DSHwork\mech-iteration-v1.2\验收-B19-3-视觉不通过与B19-4修补令.md`
> 基线 HEAD：`50cd2e8`（B19-3）。
> 复验命令：`python test/cases/tikz_cases.py`（全门）+
> `python test/cases/tikz_cases.py --mutations`（变异先红证明）。
> 报告 JSON：`test/out/schematic-tikz/tikz_cases_report.json`、
> `test/out/schematic-tikz/tikz_mutations_report.json`。

---

## 0. 结论

| 项 | B19-3（视觉不通过） | B19-4（本版） |
|---|---|---|
| V1 斜置位号旋转 45° 压符号 | D_1..D_4 全旋转 | **水平 \node 外侧，0 finding** |
| V2 电容位号 "C" 压右顶点结点 | 盒距 0.3pt（重叠） | **已让位，label-on-dot 0** |
| V3 `C_2`↔`47 kΩ` 挤撞 | 盒相交（实测 7 处盒相交网） | **0 finding** |
| V4 双回流线 0.5 格 | 净距 0.5 格 | **1.2 格**（P2 顺带） |
| 三条新 lint | 无此门 | **G1/G12/G17 全 0 finding** |
| 变异注入 | 无 | **V1/V2/V3 各自单独跑，各自变红** |
| 机械门 | 全绿 | 全绿保持（golden 0 diff / cases 24/24 / lint 42 张同分布） |

---

## 1. 先红后绿（§3C 要求的证据链）

### 第一步：建门后先跑红（B19-3 产物，未修标签前）

gate E 上线后直接对 B19-3 产物跑，实测（`label_lint` 字段）：

```
G1  lint findings 0
G12 lint findings 6:
  label-rotated   ×4   D1(-45.0°) D2(+45.0°) D3(-45.0°) D4(+45.0°)
  label-on-dot    ×2   'C' 与结点圆 (174.7,60.3) 距离 <0.12 格
G17 lint findings 7:
  label-label-overlap  'C2'∩'47kΩ'  'C2'∩'RC1'  'C3'∩'47kΩ'
                       'C3'∩'RC2'   'C4'∩'RC3'  '47kΩ'∩'RC1'  '47kΩ'∩'RC2'
```

盒相交实测比人眼多抓 3 处（C4∩RC3、47kΩ∩RC1、47kΩ∩RC2）——
`C_1/C_4` "碰巧没撞" 的运气成分被量化否决。

### 第二步：修后全绿

```
G1  E 标注: 绿（16 个标签）
G12 E 标注: 绿（10 个标签）
G17 E 标注: 绿（36 个标签）
```

### 第三步：变异注入（各自单独编译 + 单独跑 lint）

```
MUT-V1 (G12 D1=l):     预期 label-rotated        → 实报 ['label-rotated']        ✅
    - 标签 'D1' 旋转 -45.0°（应恒水平）
MUT-V2 (G12 C=cur):    预期 label-on-dot         → 实报 ['label-on-dot']         ✅
    - 标签 'C' 与结点圆 (218.1,74.7) 距离 <0.12 格
MUT-V3 (G17 R21=cur):  预期 label-label-overlap  → 实报 ['label-label-overlap']  ✅
    - 标签 'C2' 与 '47kΩ' 盒相交
== MUTATIONS: PASS ==
```

如实说明：修补令预期 MUT-V1 会同时报 label-rotated + label-on-dot；
实测 MUT-V1 只报 label-rotated——D_1 的臂中位号距最近结点圆 >2 格，
几何上不可能压点。**label-on-dot 的"会红"证明由 MUT-V2 承担**（V2 变异
把 C 的位号放回顶点旁，实测触发）。

---

## 2. 必修四条逐条

### A. 斜置元件禁用 `l=`/`a=`  ✅
`emit_tikz`：斜置臂（|dx|>0 且 |dy|>0）一律裸 `to[D]` + 水平
`\node[anchor=center]`：位号在中点 + 外法线 ×0.55 格，数值 ×1.05（两行间距
0.5 格 ≥0.15）；外法线取"远离菱形中心"侧（菱形中心 = 四臂中点平均）。
无 `\rotatebox`。证据：§4 G12 裁片——四个位号水平、全在菱形外侧。

### B. 侧别由计算决定  ✅
- 上下文：导线段 + 结点圆 + 已放置标签盒（tikz cm 坐标）；
- 候选：对称元件（R/C/L/V/VAC/FUSE/LAMP/SW）两个画向（正向/反向）各给
  一组 l/a 盒；定向元件（D/I/极性电容）固定画向一组；
- 评分 `score = 1.0×导线距 + 2.0×结点距 + 1.5×已置标签距`（结点权重最高），
  评分盒加 0.12cm 保守边距（贴边即硬伤）；
- **实盒两遍编译**：pass-A（scale 1）实测标签盒 → `match_pass_a` 按
  可见文本 + 仿射最近邻回配到 (dev,kind) → 最终发射按实盒评分；
  rev 排布的预测 = 实测盒按"最近本体边"镜像（中心镜像差 ~4pt 会漏判贴边碰撞）；
- **tier-3 兜底**：两个编排都有硬伤 → 裸 `to[]` + `\node`，每标签 8 候选
  （4 侧 + 4 角）按分贪心，位号先定、数值避开位号再选；
- **全配置 best-response 迭代**：上一轮全部实测盒播种进上下文，各器件
  评分跳过自己的旧盒、决定后整体替换——消除"先到先得"级联（G17 无迭代时
  4 处碰撞，播种后一轮即净）；
- **偏差声明**：修补令 B 建议的 `l_=`/`a_=` 翻面**不可用**——探针实测
  （probe_sides.tex）：`l_=` 把标签放到本体上/与同器件另一标签同坐标互撞
  （A2/v2 同点、B2/w2 同点）。改用画向反转（对称符号不变，端点不变，
  侧别整体互换），效果等同且无坏点。探针文件与图留存 `test/out/tikz-probe/`。

### C. 三条标注 lint  ✅
`test/cases/tikz_cases.py::lint_labels`：解析最终编译产物的 **text 模式 SVG**
（`page.get_svg_image(text_as_path=False)`，另存 `<stem>.text.svg`），
按 transform 分组字形 → 每标签 bbox + 旋转角（`atan2(b,a)`）：

| lint | 判据 | 级别 | G1 | G12 | G17 |
|---|---|---|---|---|---|
| `label-rotated` | 旋转角 ≠0°（>1°） | blocker | 0 | 0 | 0 |
| `label-on-dot` | 盒到结点圆心距 <0.12 格 | blocker | 0 | 0 | 0 |
| `label-label-overlap` | 两盒相交（含 1px） | blocker | 0 | 0 | 0 |

结点圆从同一 text-SVG 的实心圆提取（r≈1.6·scale，按位置去重——
fill+stroke 双路径会各报一次）。
变异证明见 §1 第三步；`--mutations` exit 0。

### D. mpl 标注存量 = 对照基线，不当"已修"  ✅

**mpl 42 张（`sch_lint --all`，存量不动）**：
`blocker=23 high=30 medium=3 low=0`；其中标注层 R26×21、R27×18、
R25 全绿；oracle R05 5 张（G9/G25/L2/L5/F3）——与 B19-2 交接清单一致，
本轮零改动（golden 545 条 0 diff 为证）。

**tikz 3 张（本轮新建的三条 lint）**：`label-rotated 0 / label-on-dot 0 /
label-label-overlap 0`。

两套口径不同（mpl 的 R25/R26/R27 基于自绘标注盒；tikz 的三条基于
渲染文本节点），不可互相抵扣——**mpl 的标注问题仍是开放存量**。

---

## 3. 顺带（P2）

- V4：G12 交流回流 T 接点改为 `cy + d + 1.2`（下轨下方 1.2 格），
  双回流线净距 0.5 → 1.2 格。页面 9.00×5.88cm（门 D 仍绿）。
- `1 mF` 数值未动（spec 给定）。

---

## 4. 交付物

1. 三张 600dpi PNG + 每图 2 张 1200dpi 局部裁片（≥2×）：
   - `test/out/schematic-tikz/G1/G1.png` + `G1_crop_source_c1.png` / `G1_crop_rc_c2.png`
   - `test/out/schematic-tikz/G12/G12.png` + `G12_crop_diamond_arms.png` / `G12_crop_vertex_c.png`
   - `test/out/schematic-tikz/G17/G17.png` + `G17_crop_coupling_c2.png` / `G17_crop_r21_47k.png`
2. `tikz_cases` PASS 日志（含 `E 标注: 绿（16/10/36 个标签）`）。
3. 变异先红证据：§1 第三步 + `tikz_mutations_report.json`。
4. 本报告。
5. commit + bundle（`D:\DSHwork\zcode-v161-b19-4.bundle`）。

尺寸门：G1 7.90×9.00 / G12 9.00×5.88 / G17 9.95×5.58cm；空白 ≤2.1%。

---

## 5. 三张贴图

### G1
![G1](test/out/schematic-tikz/G1/G1.png)

### G12（菱形臂裁片见 §4）
![G12](test/out/schematic-tikz/G12/G12.png)

### G17
![G17](test/out/schematic-tikz/G17/G17.png)

---

## 6. 变更清单

| 文件 | 变更 |
|---|---|
| `tools/tikz_emit.py` | 标签引擎（斜置 \node / 画向评分 / tier-3 8 候选 / 实盒两遍 / best-response 播种）+ `label_anchor_plan` |
| `test/cases/tikz_cases.py` | 门 E 三条 lint（text-SVG）+ pass-A 实盒匹配 + 标签迭代 + `--mutations` |
| `scripts/schematic_grid.py` | V4：菱形回线 T 接点 cy+d+1.2 |
| `test/make_crops_b19_4.py` | 裁片生成 |
| `REPORT-B19.md` | 勘误轨线坐标（6.5/9.5 → 4.5/6.5，以提交文件为准）+ 标注存量对照声明 |
