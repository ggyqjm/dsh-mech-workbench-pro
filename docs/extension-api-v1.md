# 扩展内核接口 v1（新学科内核 / 新画图内核）

> 目标：以后新增一门学科的**计算内核**，或新增一个**画图内核**，只需要新增一个扩展目录，
> 不再修改 `index.js`、`lib/python.js`、`scripts/figure.py`、`scripts/schematic.py` 的核心路由。
>
> 实现状态：v3.8.0 起生效；内置 16 个工具与 318 个 op 的行为、schema、SVG 输出保持不变。

## 1. 目录与发现规则

扩展目录结构：

```
<extension-dir>/
├── extension.json        # 清单（必须）
├── kernel.py             # kind=subject 的入口
└── drawing.py            # kind=drawing 的入口
```

发现位置（按顺序）：

1. 插件随包 `extensions/<id>/extension.json`（`_` 开头目录不扫描，`_templates` 是模板）；
2. 环境变量 `DSH_MECH_EXTENSIONS` 指向的目录：
   - 既可以指向含多个扩展子目录的父目录，也可以直接指向某个扩展目录；
   - 多个根目录用系统路径分隔符分隔（Windows 11 用 `;`，Linux/macOS 用 `:`）。

加载顺序与冲突规则：

- 内置内核（`extensions/builtin.json`）先注册，外部扩展不能覆盖内置 namespace / drawing id / 工具名；
- `id`、subject `namespace`、drawing `id`、tool `name` 任一冲突时跳过该扩展并记入诊断；
- 非法 manifest（schema 错、entry 跳出扩展目录、文件不存在等）只跳过该扩展，不影响内置功能；
- 诊断信息在插件 `apply()` 时通过宿主 logger 输出，也可在测试中调用 `extensionInventory()` 查看。

> **安全边界**：扩展入口是本地 Python 代码，会以当前用户权限执行，等价于安装本地插件。
> 只加载可信来源；manifest 校验只保证入口路径不越出扩展目录，不是 Python 沙箱。

Windows 11 兼容：使用 Node/Python 标准库 `path.delimiter` / `os.pathsep`，所有路径解析走
`path.resolve` / `os.path.realpath`，不依赖 POSIX 专有路径或 `fork`。

## 2. `extension.json` 清单

```json
{
  "schema": "dsh-mech.extension/v1",
  "id": "subject-statics-ext",
  "kind": "subject",
  "namespace": "statics_ext",
  "title": "结构力学扩展",
  "version": "0.1.0",
  "description": "可选说明",
  "entry": "kernel.py",
  "requirements": ["numpy"],
  "timeoutMs": 30000,
  "cache": "pure",
  "warmModules": [],
  "tool": {
    "name": "statics_ext_analyze",
    "description": "可选：自动注册的独立顶层工具说明",
    "specDescription": "{op:\"rect_modulus\", b, h}"
  }
}
```

| 字段 | 适用 | 说明 |
|---|---|---|
| `schema` | 全部 | 必须为 `dsh-mech.extension/v1` |
| `id` | 全部 | `^[a-z0-9][a-z0-9_.-]{1,63}$`，全局唯一 |
| `kind` | 全部 | `subject`（学科计算内核）或 `drawing`（画图内核） |
| `namespace` | subject | 学科命名空间，`^[a-z][a-z0-9_]{1,31}$`；调用写法 `op: "<namespace>:<op>"` |
| `entry` | 全部 | 扩展目录内的相对 `.py` 路径，禁止 `..` 跳出目录 |
| `requirements` | 全部 | Python 模块名数组；沿用 `resolvePython` 规则（如 `["numpy"]`、`["numpy","sympy"]`、`["matplotlib"]`）；subject 默认 `["numpy"]`，drawing 默认 `["matplotlib"]` |
| `timeoutMs` | 全部 | 单次调用超时，100–600000；subject 默认 120000，drawing 默认 180000 |
| `cache` | subject | `pure`（按 `python + 入口文件修订 + 规范化 spec` 缓存）、`content`（再加 `contentKeys` 文件内容哈希）、`none`（默认）；drawing 必须为 `none` |
| `contentKeys` | subject | `cache=content` 时必填，如 `["src","image"]`；对应文件按内容 SHA-256 寻址 |
| `warmModules` | 全部 | 复用 worker 时优先选择的预导入模块列表（如 `["matplotlib"]`），可为空 |
| `tool` | 全部（可选） | 自动注册一个独立顶层工具：`{name, description, specDescription}`；不写则只走 `mech_analyze` / `viz_figure` / `viz_schematic` 的既有入口 |

## 3. 新学科内核（kind = subject）

### 3.1 接入方式

- 调用方在 `mech_analyze` 里传 `spec.op = "<namespace>:<op>"`：
  - 例：`{"op":"statics_ext:rect_modulus","b":0.1,"h":0.2}`；
  - 插件去掉前缀后把 `op:"rect_modulus"` 交给扩展入口，自动走常驻 worker、超时、告警与结果缓存；
  - 返回和内置内核相同的 `{ok, op, data, steps, checks, warnings?, summary?}` 口径。
- 如果 manifest 声明了 `tool`，还会自动多出一个独立工具（本示例为 `statics_ext_analyze`）；
  参数固定为 `spec`（必填 JSON）、`out`（可选）、`workspace`（可选）。新增学科不会改变默认的 16 个工具数——
  只有存在带 `tool` 的扩展时才额外注册。

### 3.2 CLI 契约

扩展入口脚本必须兼容两种调用（`kernel_api.SubjectKernel` 已封装）：

```bash
python kernel.py --list-ops                 # 每行一个 JSON：op/summary/params/example_spec
python kernel.py --spec <spec.json>         # stdout 输出恰好一个 JSON 对象
```

- 成功：`{"ok": true, "op": "...", "data": {...}, "steps": [], "checks": [...], "warnings": [], "summary": "..."}`；
- 参数错误：`{"ok": false, "error": "...", "hint": "...", "error_code": "bad_spec"}`，退出码 1；
- 非有限浮点（Inf/NaN）由 `kernel_api` 递归转成 `null`，保证严格 JSON。

> 注意：常驻 worker 通过模块属性 `main(argv)` 调用入口，入口脚本必须定义 `def main(argv)`。

### 3.3 模板（推荐写法）

`extensions/_templates/subject/` 是可直接复制的模板：

```python
# kernel.py
import sys
from kernel_api import SpecError, SubjectKernel

kernel = SubjectKernel("statics_ext", "结构力学扩展")

@kernel.op("rect_modulus", summary="矩形截面抗弯模量", params="b, h",
           fields=("b", "h"), example={"b": 0.1, "h": 0.2})
def rect_modulus(spec, result):
    try:
        b, h = float(spec["b"]), float(spec["h"])
    except Exception:
        raise SpecError("b 和 h 必须是数字", "例：b=0.1, h=0.2")
    if b <= 0 or h <= 0:
        raise SpecError("b/h 必须为正")
    w = b * h * h / 6.0
    result.data = {"W": w, "area": b * h}
    result.step("W = b*h^2/6")
    result.check("正数", w > 0, "W=%.6g" % w)
    result.summary = "W=%.6g m^3" % w
    return result

def main(argv):
    return kernel.main(argv)

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
```

- `fields` 非空时，未声明字段会自动记 warning；
- `result.check(name, passed, note)` 不通过时自动追加 warning，并随返回体给模型；
- `result.summary` 可直接给一句话结论，也可以省略（由调用方按 data 拼装）；
- 扩展脚本在 worker 与 legacy 单次进程中都可以 `from kernel_api import ...`（插件已把 `scripts/` 放进子进程 `PYTHONPATH`）。

## 4. 新画图内核（kind = drawing）

同一份 `extension.json` 也被 Python 侧 `scripts/drawing_registry.py` 读取，入口模块需定义 `register(api)`：

```python
def register(api):
    api.add_preset("demo_pair", expand_fn, consumed_keys=("values", "labels", "main_title"))
    api.add_series("demo_bars", matplotlib=mpl_fn, pillow=pillow_fn, extent=extent_fn)
    api.add_engine("demo_engine", renderer_fn, aliases=("demo",))
```

三类能力可单用、可组合：

### 4.1 figure preset：`api.add_preset(name, expand_fn, consumed_keys=())`

- 接入 `viz_figure` / `mech_diagram` 的 `preset` 字段，如 `{"preset":"demo_pair", ...}`；
- `expand_fn(panel)` 接收面板 dict，返回与 `presets.py` 同结构的对象：
  `{"axes":[...], "title": "...", "note": [...], "checks": [{"name","pass","note"}], "width"?, "height"?, "pad_inches"?}`；
- `consumed_keys` 列出该 preset 消费的字段，避免被当成未识别顶层键；
- **不能覆盖内置 preset 名**；preset 自带的 `checks` 会进入 `figure.py` 的统一自检，红项使 `ok=false`。

### 4.2 figure series：`api.add_series(kind, matplotlib=fn, pillow=fn, extent=fn)`

- 接入 `axes[].series[].kind`，可出现在 `viz_figure` 任何面板里，也会计入返回体 `kinds`；
- `matplotlib(ctx)` 收到 `SeriesContext`：
  `ctx.ax`, `ctx.fig`, `ctx.series`, `ctx.panel`, `ctx.skind`, `ctx.color`, `ctx.label`, `ctx.alpha`, `ctx.lw`,
  `ctx.helpers["floats"]`, `ctx.helpers["require"]`；直接调用 `ctx.ax.*` 画图即可（扩展内可自行 `import numpy` / `matplotlib`）；
- `pillow(ctx)` 收到 Pillow 上下文：
  `ctx.img`, `ctx.draw`, `ctx.series`, `ctx.panel`, `ctx.skind`, `ctx.color`, `ctx.label`, `ctx.width_px`, `ctx.scale`,
  `ctx.px(x)`, `ctx.py(y)`, `ctx.xlim`, `ctx.ylim`, `ctx.box`,
  `ctx.helpers["rgba"](color, alpha?)`, `ctx.helpers["draw_label"](xy, text, anchor="mm", text_color="#333333", size=None)`；
  无法表达的特性调用 `ctx.report_unsupported("...")` 写入 `unsupported` warnings；
- `extent(series)` 只在 Pillow 后端需要：返回 `(xs, ys)` 用于自动值域；不提供时 Pillow 以 `[0,1]` 兜底（建议提供）；
- 至少提供 `matplotlib` 或 `pillow` 之一；不能覆盖内置 kind；
- 不提供 `pillow` 时，Pillow 后端会如实体现在 `unsupported` 中，并提示改用 matplotlib。

### 4.3 schematic engine：`api.add_engine(engine_id, renderer, aliases=())`

- 接入 `viz_schematic` 的 `spec.engine = "<engine_id>"`（或 alias）；
- `renderer(spec)` 返回结果 dict，至少包含 `ok`, `out`, `backend`, `width`, `height`, `bytes`（可带 `checks` / `warnings` / `svg`）；
- `schematic.py` 退出前仍会补齐 `electrical` 字段，并对 `strict_electrical`、`backend_note` 等统一出口做处理；
- 不能占用内置引擎名：`schc`、`v3`、`schc-native`、`v2-schc`、`schc-compat`、`schc-v1`、`compat`。

### 4.4 独立顶层画图工具（manifest.tool）

若画图扩展需要独立工具名（而不是挂在 `viz_figure`/`viz_schematic` 下），在 manifest 写 `tool`：

- 入口脚本除 `register(api)` 外，还要定义 `main(argv)`，读取 `--spec <json>` 并向 stdout 打印结果 JSON；
- 工具参数固定为 `spec`（必填 JSON）、`out`（可选）、`workspace`（可选）；
- 若 `spec.out` 未给：`out` 参数会被解析进 workspace；否则画图扩展默认写入 `<workspace>/extension-figures/<tool.name>-<timestamp>.png`；
- 返回体中若 `out` 存在且是 `.png`，主插件会调用附件服务生成 `image` 字段（与内置工具相同的图片回传约定）；
- 未写 `tool` 的 drawing 扩展不增加顶层工具数。

## 5. 缓存、worker 与 Windows 11

- 扩展入口和内置脚本一样走 `lib/python.js`：常驻 worker、超时终止、legacy 单次进程回退、错误文案格式化；
- `cache: "pure"` 的 subject 扩展按「解释器 + 入口文件大小/mtime + 规范化 spec」缓存（键序无关，并发同键合并）；
- `cache: "content"` 的 `contentKeys` 字段按文件内容 SHA-256 寻址，同图换路径仍命中；
- `python_worker.py` 只允许加载 `plugin_root` 与 `DSH_MECH_EXTENSIONS` 根目录内的 `.py` 文件；
- Windows 11 的 `spawn` / 文件通道 / `taskkill /T /F` / 路径大小写兼容沿用 v3.7.0 实现，无 POSIX 专属假设。

## 6. 排障与校验

```bash
# 查看已发现的内核、工具与诊断
node -e "import('./lib/extensions.js').then(m => console.log(JSON.stringify(m.extensionInventory(), null, 2)))"

# 扩展端到端回归（包含 subject、figure preset/series、schematic engine、自动工具、非法 manifest 隔离）
node test/extension_api_cases.mjs

# 原有回归
node test/selftest.mjs
node test/runtime_cases.mjs
node test/windows_fix_cases.mjs
```

常见诊断：

| 诊断关键字 | 原因 | 修复 |
|---|---|---|
| `schema 必须是 dsh-mech.extension/v1` | manifest schema 写错 | 改回 v1 |
| `entry 不允许跳出扩展目录` | `entry` 含 `../` 越界 | 把脚本放进扩展目录并用相对路径 |
| `id 冲突` / `namespace=... 已被注册` | 与内置或其他扩展重名 | 换唯一 id/namespace |
| `cache=content 时必须提供非空 contentKeys` | 内容寻址缓存缺字段 | 补 `contentKeys` 或改 `cache:"pure"` |
| `drawing 扩展必须 cache=none` | drawing 试图开启结果缓存 | 改为 `"cache":"none"` |
| `加载失败：... register(api)` | 画图扩展入口缺少 `register(api)` 或 import 失败 | 按模板补齐入口 |

## 7. 内置兼容层

内置学科命名空间仍由 `extensions/builtin.json` 映射到 `scripts/*.py`；内置画图引擎为 `figure.py` 与 `schematic.py`。
这条兼容路径只用于保留现有 16 个工具与 318 个 op 的行为不变，新内核不需要修改它。