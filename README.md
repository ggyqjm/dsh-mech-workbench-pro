# dsh-mech-workbench-pro

**通用工科题解工作台 Pro** —— DeepSeek Harness 插件。

把「读题图 → 回读自检 → 求解 → 可视化 → 出图后自检」这条链路变成模型手里的**确定性工具**，学科由**数据驱动**而不是写死在代码里：

- **读** 任意学科的题目照片 / 图表 / 表格（力学、结构、电工、数学、物理、流程图…）
- **解** 任意学科的方程与代数问题（符号精确解优先，缺 sympy 时数值降级**并如实声明**）
- **画** 任意学科的图（一个通用引擎 + 19 种通用系列类型），力学标准图只是数据化预设
- **验** 每一步都有独立复核，复核不过就 `pass:false` 并给出 warning，**绝不静默给错答案**

> 版本 **3.1.1**（与 v3.1.1 完全对齐，仅包名区分，方便与同名包对照）
> 16 个工具 · 308 个学科内核 op · 5 个随包技能 · 完整离线依赖（.pylibs + TikZ 缓存）

---

## 一、快速安装（推荐）

### 前置

- **DeepSeek Harness 0.2.2 或更高**（本包使用 `detail` 枚举等 0.2.2 特性）
- Windows / macOS / Linux 均可（Windows 已充分测试）
- 磁盘预留 **约 600 MB**（含离线 Python 依赖与 TikZ 缓存）

### 方式 A：git clone + plugin_manager（最稳）

```powershell
# 1. 克隆到任意目录（路径不要有空格更稳妥）
git clone https://github.com/ggyqjm/dsh-mech-workbench-pro.git
```

若 HTTPS 被拦，改用 SSH：

```powershell
git clone git@github.com:ggyqjm/dsh-mech-workbench-pro.git
```

**2. 在 DSH 里安装**

1. 新建一个会话，Agent 预设选 **「创造」/ `cordis` 预设**
   （设置 → Agent 预设 → 创造入口；只有该预设启用 `plugin_manager` 与 `cordis_inspect_query`）
2. 对会话说：
   > 用 plugin_manager 安装 bundle，target 指向 `<你克隆的目录绝对路径>`

   等价调用：`plugin_manager` `action: install_bundle`，`target: "D:\\path\\to\\dsh-mech-workbench-pro"`
3. 会弹一次授权，同意即可
4. 用 `cordis_inspect_query` 确认插件行已注册
5. **重启 DSH**（bundle 变更只在启动时加载）

### 方式 B：命令行安装（如果你习惯终端）

```powershell
dsh plugin --profile desktop add "link:<克隆目录绝对路径>"
```

然后重启 DSH。

### 安装成功的标志

重启后进入「插件」页，应看到：

- 名称：**dsh-mech-workbench-pro**
- 版本：**3.1.1**
- 状态：**运行中**（绿点）

对话里 `mech_read_problem`、`mech_analyze`、`viz_figure` 等 16 个工具可直接调用。

---

## 二、安装后自检（可选，但建议）

```powershell
cd <克隆目录>

# 契约自测：36 项，不联网
node test/selftest.mjs

# 校验已安装产物（模拟 DSH 实际加载的那份代码）
node test/verify_installed.mjs
```

期望：`36/36 通过`。

完整回归（约 12 分钟，需要 matplotlib 解释器）：

```powershell
python test/run_all.py
```

---

## 三、十六个工具

| 工具 | 作用 |
|---|---|
| `mech_read_problem` | 题目照片预处理（转正/去斜/透视/二值化/一页多题分栏，共 17 种算子）+ 可选独立视觉模型第二次转写 |
| `mech_verify_reading` | 把转写渲染成图与原图并排，做**读题自检**（发图前必做） |
| `mech_analyze` | 静定+超静定反力、N/Q/M/T 分布与极值、截面几何、应力、挠度/转角、桁架/刚架、8 项独立校核 |
| `mech_diagram` | 力学标准图（轴力/剪力/弯矩/扭矩/应力分布/莫尔圆/挠曲线），支持多图共享 x 轴 |
| `viz_figure` | 通用出图引擎：折线/阶梯/散点/柱/填充/误差棒/向量场/等高线/热力图/三维曲面/函数曲线 + 图元层 + 多子图 |
| `viz_check` | 独立视觉模型评审图面（文字重叠/裁切/自洽性） |
| `viz_annotate` | 在**学生原图**上标注讲解（网格定位、圈重点、箭头、尺寸线、局部放大） |
| `viz_schematic` | 电路原理图渲染（JSON 网表 → 教材级原理图，可带 MNA 红色标注） |
| `solve_math` | 通用符号/数值求解：方程、微积分、ODE、Laplace、矩阵、拟合、组合逻辑化简 |
| `mech_card` | 题目卡片持久化（图片路径+转写+步骤+答案+存疑，按 id 取回） |
| `ee_analyze` | 电工电子：DC 电路 MNA、BJT 工作点、滤波器、整流稳压、Buck、555、功放、二端口 |
| `semi_analyze` | 微电子器件与工艺：半导体物理、PN 结、MOS、氧化/扩散/注入/光刻、模拟 IC、STA、噪声 |
| `signal_analyze` | 信号与系统/DSP：傅里叶级数/变换、z 变换、卷积、采样、DFT、FIR/IIR 设计 |
| `rf_analyze` | 高频/电磁：谐振、阻抗匹配、传输线、平面波、波导、天线、微带、Fresnel |
| `comm_analyze` | 通信原理：模拟/数字调制、PCM、信道编码、匹配滤波、信道模型、链路预算 |
| `mcu_analyze` | 单片机：UART/定时器/ADC/PWM/I²C/SPI/GPIO 电流/功耗预算/中断/看门狗/低功耗 |

### `detail` 档位（v3.1.1 新增）

`mech_analyze` 与 `solve_math` 支持 `detail` 参数：

- `"compact"`（默认）：`mech_analyze` 每图 ≤9 关键点（端点/极值/间断点保留），summary 不内嵌原始 JSON —— **省 token**
- `"full"`：全量曲线点 + 完整原始 JSON —— **画图或需要精确曲线时用**

> ⚠️ 用 `mech_analyze` 的曲线喂给 `mech_diagram` 画图时，**必须传 `detail:"full"`**，否则折线会偏粗。

---

## 四、五个随包技能

装好后这些技能自动可用（不需要单独安装）：

- `engineering-problem-solving` —— 工科解题总控（编排流水线）
- `problem-image-reading` —— 读题与核对规范
- `engineering-visualization` —— 可视化规范（该不该画、画哪种）
- `engineering-mechanics` —— 材料力学/理论力学专项（符号约定、答题骨架、必做校核）
- `electrical-signals-circuits` —— 电工电子专项（电路图识别、建模、求解、可视化）

---

## 五、环境与可选依赖

### 必需（已随包）

- `.pylibs/` —— sympy 1.14、mpmath、schemdraw、pymupdf（离线，无需 pip）
- Python 解释器由 DSH 自动探测（DSH 自带 python 即可）

### 可选

| 能力 | 需要 | 缺了会怎样 |
|---|---|---|
| TikZ 高保真电路图 | `tools/bin/tectonic` + `tools/tex-cache` | 明确提示 `tex_engine_missing`，传 `backend:"mpl"` 走兼容通道 |
| PDF 光栅化校验 | `.pylibs/pymupdf` | 该条校验跳过，不影响主流程 |
| 视觉二次转写 | 任意视觉模型 API key | 降级为仅主模型读图，如实说明 |

补齐 TikZ：

```powershell
python tools/fetch_tectonic.py
```

---

## 六、目录结构

```
dsh-mech-workbench-pro/
├── index.js              插件入口（16 个工具注册 + 技能 provider）
├── cordis.patch.yml      bundle 声明
├── lib/                  Node 侧辅助（卡片、图片、Python 调用）
├── scripts/              Python 学科内核（47 个）
├── tools/                TikZ 引擎、探针、校验工具
├── skills/               5 个随包技能
├── .pylibs/              离线 Python 依赖
├── symbols/              200 类 canonical 电路符号
├── assets/               知识库、模板
├── locale/               界面文案
├── test/                 自测（36 项 + 完整回归 83 项）
└── docs/                 设计文档、架构契约
```

---

## 七、常见问题

**Q：装完插件页显示「异常」怎么办？**
A：先确认 DSH ≥ 0.2.2。若是 `link:` 安装，检查 `package.json` 里有 `peerDependencies: {"@deepseek-ai/dsh-tools": "*"}`（本包已包含）。

**Q：工具调用报 `tex_engine_missing`？**
A：TikZ 引擎缺失，跑 `python tools/fetch_tectonic.py` 补齐，或调用时传 `backend:"mpl"`。

**Q：和 `dsh-mech-workbench` 冲突吗？**
A：**不冲突**。本包包名是 `dsh-mech-workbench-pro`，provider 名同步，可以共存。

**Q：怎么升级？**
A：`cd` 到克隆目录 → `git pull` → 重启 DSH。

**Q：占多少磁盘？**
A：完整约 **600 MB**（`.pylibs` 175 MB + `tools/tex-cache` 600 MB 展开后 + 源码）。只要核心功能的话可以删掉 `tools/tex-cache`，省 600 MB，代价是 TikZ 出图需另行补齐。

---

## 八、许可

MIT（见 `LICENSE`）。随包 Python 依赖各自遵循其原许可（sympy/mpmath BSD，schemdraw MIT，pymupdf AGPL，tectonic MIT）。

---

**作者**：ggyqjm · **版本**：3.1.1 · **DSH 要求**：≥ 0.2.2
