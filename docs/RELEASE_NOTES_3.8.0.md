# dsh-mech-workbench-pro v3.8.0 发布说明

**主题：可扩展内核架构（学科内核 / 画图内核接口 v1）**

本次升级把「新增一个学科/一类绘图」从改核心代码变成加一个扩展目录与清单。内置 16 个工具、318 个学科 op、已有学科与画图内核的行为与无扩展时的工具 schema 均保持不变；新增能力通过统一注册表接入。

## 1. 为什么要做

v3.7.0 的性能优化已把 76 例 bughunt 压到约 30 s（Linux 2 vCPU），但学科内核仍硬编码在 `index.js` 的命名空间正则和 `scripts/figure.py` / `scripts/schematic.py` 的分支里。每加一门新学科或一种新画图内核，都要动这四个核心文件，回归面随学科数线性放大。v3.8.0 把发现、契约校验、执行、缓存、绘图适配抽成独立层。

## 2. 架构改动

### 2.1 扩展发现与注册表（Node 侧 `lib/extensions.js`）

- 扫描位置：随包 `extensions/<id>/extension.json`；外部目录由 `DSH_MECH_EXTENSIONS` 指定（Windows 用 `;`，POSIX 用 `:`，支持给父目录或直接扩展目录）。
- manifest schema：`dsh-mech.extension/v1`，字段 `schema / id / kind / namespace / title / version / description / entry / requirements / timeoutMs / cache / contentKeys / warmModules / tool`。
- `kind: "subject"` 必须给 `namespace` 与 `entry`（扩展目录内 `.py`）；`kind: "drawing"` 可注册 preset / series / engine。
- 校验失败、重复 id/namespace、路径越界、非法 JSON、占用内置工具名：只跳过该扩展并记入 `diagnostics`，不影响内置能力。
- 内置元数据迁到 `extensions/builtin.json`：15 个学科命名空间（`analog/digital/dsp/em/process/ic/hf/ee/semi/signal/rf/comm/mcu/concept/symbolic`）与 2 个画图内核（`figure` / `schematic`）。
- 新增 API：`loadExtensionRegistry`、`refreshExtensions`、`extensionDiagnostics`、`subjectKernelDescriptors`、`externalSubjectNamespaces`、`resolveSubjectNamespace`、`drawingKernelDescriptors`、`extensionToolDescriptors`、`extensionByScriptPath`、`getExtensionScriptPolicy`、`extensionInventory`。

### 2.2 学科内核 SDK（`scripts/kernel_api.py`）

- 提供 `SubjectKernel`、`Result`、`SpecError`；统一实现 `--list-ops`、`--spec`、`--spec-json` 契约与严格 JSON 输出。
- 入口脚本写 `def main(argv): return kernel.main(argv)`；结果形态与内置内核一致：`{ok, op, data, steps, checks, warnings?, summary?}`，非法参数返回 `{ok:false, error, hint?, error_code:"bad_spec"}`。
- 模板位于 `extensions/_templates/subject/{extension.json,kernel.py}`。

### 2.3 执行链路适配

- `index.js`：`mech_analyze` 统一按注册表解析 `<namespace>:<op>`；内置命名空间同样走注册表，外部命名空间动态出现在工具描述与紧凑 schema 中。仅外部 manifest 声明 `tool` 时自动注册顶层工具（参数 `spec` / 可选 `out` / 可选 `workspace`），画图扩展返回的 PNG 自动回传为图片。
- `lib/python.js` / `lib/worker_pool.js` / `lib/python_worker.py`：支持扩展入口绝对路径、扩展 `cache` 策略（`pure` / `content` / `none`）与入口修订号缓存键；扩展调用可走常驻 worker，也可走 legacy 单次进程回退；worker 校验入口只允许 plugin root 或 `DSH_MECH_EXTENSIONS` 根内（解析真实路径，跨平台大小写规则一致）；legacy 的 `PYTHONPATH` 同时包含 `.pylibs` 与 `scripts/`，扩展在两种路径下都能 `import kernel_api`。
- `lib/tool_schema.js`：紧凑 schema 保留扩展命名空间提示，不覆盖动态描述。

### 2.4 画图内核接口（`scripts/drawing_registry.py` + `scripts/figure.py` / `scripts/schematic.py`）

同一份 `extension.json` 被发现，只加载 `kind: "drawing"` 的入口并调用 `register(api)`：

- `api.add_preset(name, expand_fn, consumed_keys=())`：给 `viz_figure` 增加 preset（内置 preset 名受保护）。
- `api.add_series(kind, matplotlib=..., pillow=..., extent=...)`：增加自定义 series；matplotlib 与 Pillow 双后端均可，Pillow 自动范围由 `extent` 求得；内置 kind 名受保护。
- `api.add_engine(engine_id, renderer, aliases=())`：给 `viz_schematic` 增加 `spec.engine`。
- `SeriesContext` 提供 matplotlib 与 Pillow 两套上下文（`ax/fig/series/panel/...` 或 `img/draw/px/py/xlim/ylim/box/...`，以及 `helpers`）。
- 扩展加载异常单扩展隔离并记录诊断；无扩展时 preset/series/engine 行为直接透传原实现。
- 模板位于 `extensions/_templates/drawing/{extension.json,drawing.py}`。

### 2.5 文档与模板

- `docs/extension-api-v1.md`：发现规则、manifest 字段、subject/drawing 接入步骤、缓存策略、worker 行为、Windows 11 说明、排障表。
- `extensions/README.md` + 两套可复制模板。
- `package.json` 的 `files` 加入 `extensions`，版本升至 `3.8.0`。

## 3. 验证结果（Linux 2 vCPU，Node 22.23.4 / Python 3.12.11）

| 检查 | 结果 |
|---|---|
| `node test/extension_api_cases.mjs` | **15/15 PASS**（无扩展 16 工具；subject 路由/缓存/worker/legacy 等价；figure matplotlib + Pillow 自定义 preset/series；schematic 自定义 engine；自动工具与图片回传；非法 manifest 隔离） |
| `node test/selftest.mjs` | 38/38 PASS |
| `node test/runtime_cases.mjs` | 8/8 PASS（常驻 worker/legacy 逐字节一致、缓存、并发合并、超时恢复、紧凑 schema 16 工具） |
| `node test/windows_fix_cases.mjs` | 6/6 PASS（win32 路径/大小写/越界/保留设备名/超时） |
| `node test/cases/tool_list.mjs` | PASS（对外 16 工具契约不变） |
| `python3 tools/golden_check.py` | 564 条（318 op_default + 236 op_seed + 10 preset）**0 diff** |
| `schc_bjt_ce_amp_cases.py` | 26/26 PASS（网表—符号/位号/数值/导线/端口对应、DRC=0） |
| 76 例 bughunt + SVG 哈希 | 76/76 `stage=done`，ERC/DRC/page/exam_hard 全 0；77/77 SVG 与 v3.7 参考目录 **SHA-256 逐字节一致** |

环境限制（与 v3.7 基线一致，不是本次回归）：`figure_cases.py` 在当前离线镜像缺 DejaVu 下标字形时 46/48（2 项缺字形告警用例受本机字体影响）；`schematic_cases.py` 旧 TikZ 通道因未安装 `tectonic` 只跑通 19/28（9 项在引擎缺失处提前报错）；`schc` 原生 SVG/PNG 通道不依赖 `tectonic`，已由 76 例 bughunt 与 26 项共射验收覆盖。

## 4. Windows 11 兼容说明

- 扩展发现使用 `path.delimiter` 解析 `DSH_MECH_EXTENSIONS`（Windows 为 `;`），路径越界与 worker 入口校验按 win32 大小写归一。
- 扩展入口走与内置脚本相同的 worker / spawn 与失败回退链；未改变 v3.7.0 的 Windows 11 spawn 进程池逻辑。
- 未在真实 Windows 11 DSH 实机复测，部署后建议先跑 `node test/extension_api_cases.mjs` 与 `node test/windows_fix_cases.mjs`。

## 5. 升级与回退

- 直接安装 v3.8.0 即可；现有技能、工具调用、缓存键与输出格式不变。
- 若不需要扩展，可不创建任何外部目录；工具数仍为 16。
- 回退点：v3.7.0（commit `146addf`）。
