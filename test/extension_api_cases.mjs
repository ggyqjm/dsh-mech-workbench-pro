#!/usr/bin/env node
/**
 * 扩展内核 API v1 端到端回归：
 *   - 只新增扩展目录，不修改 index.js / lib/python.js / figure.py / schematic.py；
 *   - subject 扩展接入 mech_analyze 路由、常驻 worker、结果缓存和自动工具；
 *   - drawing 扩展接入 figure preset/series（matplotlib + Pillow）、schematic engine和自动工具；
 *   - 非法 manifest 被隔离，不影响内置工具与内置内核；
 *   - 无扩展时内置工具数仍为 16。
 *
 * 运行：node test/extension_api_cases.mjs
 */
import { mkdir, mkdtemp, rm, writeFile } from 'node:fs/promises'
import { existsSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { dirname, join } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'

import {
  clearScriptCache,
  getPythonRuntimeStats,
  resetPythonRuntimeStats,
  resolvePython,
  runScript,
  shutdownPythonWorkers,
} from '../lib/python.js'
import { refreshExtensions, extensionInventory } from '../lib/extensions.js'

const HERE = dirname(fileURLToPath(import.meta.url))
const ROOT = dirname(HERE)
const tmp = await mkdtemp(join(tmpdir(), 'mw-ext-'))
const extRoot = join(tmp, 'extensions')
const work = join(tmp, 'work')
await mkdir(extRoot, { recursive: true })
await mkdir(work, { recursive: true })

const results = []
function record(name, ok, detail = '') {
  results.push({ name, ok })
  console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}${detail ? `  — ${detail}` : ''}`)
}

function mockContext(registered, warnings = []) {
  return {
    tools: {
      register(definition) {
        registered.set(definition.name, definition)
      },
    },
    get(key) {
      if (key === 'attachments') {
        return {
          imageLimits: { maxImageBytes: 20 * 1024 * 1024 },
          async saveImage({ data, mediaType, name }) {
            return { attachmentId: `mock-${name}`, mediaType, bytes: data?.byteLength ?? 0, width: 100, height: 60 }
          },
        }
      }
      return undefined
    },
    logger: {
      warn(...args) {
        warnings.push(args.map(String).join(' '))
      },
      info() {},
    },
  }
}

try {
  // ---------------------------------------------------------------- 0) 无扩展默认行为
  delete process.env.DSH_MECH_EXTENSIONS
  refreshExtensions()
  const baseline = new Map()
  const baseWarnings = []
  const basePlugin = await import(pathToFileURL(join(ROOT, 'index.js')).href)
  basePlugin.apply(mockContext(baseline, baseWarnings))
  record('无扩展时维持 16 个内置工具', baseline.size === 16, `tools=${baseline.size}`)
  record('无扩展时注册表无诊断信息', extensionInventory().diagnostics.length === 0,
    `diagnostics=${extensionInventory().diagnostics.length}`)

  // ---------------------------------------------------------------- 1) 写入扩展 fixture
  const subjectDir = join(extRoot, 'subject-statics')
  await mkdir(subjectDir, { recursive: true })
  await writeFile(join(subjectDir, 'extension.json'), JSON.stringify({
    schema: 'dsh-mech.extension/v1',
    id: 'subject-statics-ext',
    kind: 'subject',
    namespace: 'statics_ext',
    title: '结构力学扩展',
    version: '0.1.0',
    entry: 'kernel.py',
    requirements: ['numpy'],
    timeoutMs: 30000,
    cache: 'pure',
    tool: {
      name: 'statics_ext_analyze',
      description: '扩展学科内核测试工具：矩形截面抗弯模量。',
      specDescription: '{op:"rect_modulus", b, h}',
    },
  }, null, 2))
  await writeFile(join(subjectDir, 'kernel.py'), `# -*- coding: utf-8 -*-
import sys
from kernel_api import SubjectKernel, SpecError

kernel = SubjectKernel("statics_ext", "结构力学扩展")


@kernel.op("rect_modulus", summary="矩形截面抗弯模量",
           params="b, h", fields=("b", "h"), example={"b": 0.1, "h": 0.2})
def rect_modulus(spec, result):
    try:
        b = float(spec["b"])
        h = float(spec["h"])
    except Exception:
        raise SpecError("b 和 h 必须是数字", "例：b=0.1, h=0.2")
    if b <= 0 or h <= 0:
        raise SpecError("b/h 必须为正", "矩形截面宽度和高度都要 > 0")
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
`)

  const drawingDir = join(extRoot, 'drawing-demo')
  await mkdir(drawingDir, { recursive: true })
  await writeFile(join(drawingDir, 'extension.json'), JSON.stringify({
    schema: 'dsh-mech.extension/v1',
    id: 'drawing-demo',
    kind: 'drawing',
    title: '演示绘图扩展',
    version: '0.1.0',
    entry: 'drawing.py',
    requirements: ['matplotlib'],
    timeoutMs: 60000,
    cache: 'none',
    tool: {
      name: 'viz_demo_strip',
      description: '扩展画图内核测试工具：输出演示图。',
      specDescription: '{out?, note?}',
    },
  }, null, 2))
  await writeFile(join(drawingDir, 'drawing.py'), `# -*- coding: utf-8 -*-
import json
import os
import sys


def _values(series):
    raw = series.get("values")
    if raw is None:
        raw = series.get("y") or []
    return [float(v) for v in raw]


def _extent(series):
    vals = _values(series)
    return [0.0, float(max(len(vals), 1))], [0.0, max([0.0] + vals) or 1.0]


def _mpl(ctx):
    vals = _values(ctx.series)
    xs = [i + 0.5 for i in range(len(vals))]
    ctx.ax.bar(xs, vals, width=0.6, color=ctx.color, alpha=ctx.alpha, label=ctx.label)
    labels = ctx.series.get("labels") or []
    if labels:
        ctx.ax.set_xticks(xs)
        ctx.ax.set_xticklabels([str(item) for item in labels])


def _pillow(ctx):
    vals = _values(ctx.series)
    labels = ctx.series.get("labels") or []
    count = max(len(vals), 1)
    span = float(ctx.xlim[1]) - float(ctx.xlim[0])
    step = span / count
    for index, value in enumerate(vals):
        x0 = ctx.px(ctx.xlim[0] + index * step + step * 0.2)
        x1 = ctx.px(ctx.xlim[0] + (index + 1) * step - step * 0.2)
        y0 = ctx.py(0.0)
        y1 = ctx.py(value)
        ctx.draw.rectangle([min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)], fill=ctx.color)
        if index < len(labels):
            ctx.helpers["draw_label"](((x0 + x1) / 2.0, ctx.py(0.0) + 8 * ctx.scale),
                                      str(labels[index]), "mm")


def _expand(panel):
    values = panel.get("values") or []
    return {
        "axes": [{
            "title": panel.get("title") or "demo_pair",
            "series": [{
                "kind": "demo_bars",
                "values": values,
                "labels": panel.get("labels") or [],
                "label": "示例柱",
            }],
        }],
        "title": panel.get("main_title") or "Demo 扩展预设",
        "checks": [{"name": "数据非空", "pass": bool(values), "note": "values 不能为空"}],
    }


def _engine(spec):
    out = spec.get("out")
    if out:
        os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
        with open(out, "wb") as handle:
            handle.write(b"demo-engine")
    return {
        "ok": True,
        "out": out,
        "engine": "demo_engine",
        "backend": "demo-ext",
        "width": 120,
        "height": 80,
        "bytes": 11,
        "warnings": ["demo engine output"],
    }


def register(api):
    api.add_preset("demo_pair", _expand, consumed_keys=("values", "labels", "main_title"))
    api.add_series("demo_bars", matplotlib=_mpl, pillow=_pillow, extent=_extent)
    api.add_engine("demo_engine", _engine, aliases=("demo",))


def main(argv):
    spec_path = None
    for index, item in enumerate(argv):
        if item == "--spec" and index + 1 < len(argv):
            spec_path = argv[index + 1]
    if not spec_path:
        sys.stdout.write(json.dumps({"ok": False, "error": "缺少 --spec"}, ensure_ascii=False))
        return 1
    with open(spec_path, "r", encoding="utf-8") as handle:
        spec = json.load(handle)
    out = spec.get("out")
    if not out:
        sys.stdout.write(json.dumps({"ok": False, "error": "缺少 out"}, ensure_ascii=False))
        return 1
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, "wb") as handle:
        handle.write(b"\\x89PNG\\r\\n\\x1a\\n")
    sys.stdout.write(json.dumps({
        "ok": True,
        "out": out,
        "backend": "demo-ext",
        "width": 100,
        "height": 60,
        "bytes": os.path.getsize(out),
        "summary": "demo strip ok",
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
`)

  // 非法 manifest：entry 跳出扩展目录，必须被隔离而不是拖垮启动
  const badDir = join(extRoot, 'bad-escape')
  await mkdir(badDir, { recursive: true })
  await writeFile(join(badDir, 'extension.json'), JSON.stringify({
    schema: 'dsh-mech.extension/v1',
    id: 'bad-escape',
    kind: 'subject',
    namespace: 'bad_escape',
    entry: '../escape.py',
    requirements: ['numpy'],
  }, null, 2))

  process.env.DSH_MECH_EXTENSIONS = extRoot
  await shutdownPythonWorkers()
  clearScriptCache()
  refreshExtensions()
  const inventory = extensionInventory()
  record('扩展发现：subject/drawing 注册成功，非法项被隔离',
    inventory.subjects.some((item) => item.namespace === 'statics_ext' && item.origin === 'external')
      && inventory.drawings.some((item) => item.id === 'drawing-demo')
      && inventory.tools.includes('statics_ext_analyze')
      && inventory.tools.includes('viz_demo_strip')
      && inventory.diagnostics.some((line) => line.includes('entry 不允许跳出扩展目录')),
    `subjects=${inventory.subjects.length} drawings=${inventory.drawings.length} tools=${inventory.tools.join(',')} diagnostics=${inventory.diagnostics.length}`)

  // ---------------------------------------------------------------- 2) 插件注册 + 路由
  const registered = new Map()
  const appWarnings = []
  const plugin = await import(`${pathToFileURL(join(ROOT, 'index.js')).href}?ext=1`)
  plugin.apply(mockContext(registered, appWarnings))
  record('扩展自动注册顶层工具，内置 16 个保持不变',
    registered.size === 18
      && registered.has('statics_ext_analyze')
      && registered.has('viz_demo_strip')
      && registered.has('mech_analyze')
      && registered.has('viz_figure'),
    `tools=${registered.size}`)
  const analyzeTool = registered.get('mech_analyze')
  const desc = String(analyzeTool?.description ?? '')
  record('mech_analyze 描述自动列出扩展命名空间', desc.includes('statics_ext'), desc.slice(-60))

  // 学科扩展走 mech_analyze 路由 + 缓存
  clearScriptCache()
  resetPythonRuntimeStats()
  const routeSpec = { op: 'statics_ext:rect_modulus', b: 0.1, h: 0.2 }
  const routed = await analyzeTool.execute({ spec: routeSpec }, {})
  const routedAgain = await analyzeTool.execute({ spec: routeSpec }, {})
  const statsAfterRoute = getPythonRuntimeStats()
  const expectedW = 0.1 * 0.2 * 0.2 / 6.0
  record('subject 扩展字段：mech_analyze 路由 + 输出格式',
    routed.ok === true && Math.abs(routed.data.W - expectedW) < 1e-15
      && routed.summary.includes('op=statics_ext:rect_modulus')
      && routed.checks?.[0]?.pass === true
      && routedAgain.ok === true,
    `W=${routed.data?.W}`)
  record('subject 扩展复用常驻 worker 且命中纯计算缓存',
    statsAfterRoute.workerRuns === 1 && statsAfterRoute.cacheHits >= 1,
    `workerRuns=${statsAfterRoute.workerRuns} hits=${statsAfterRoute.cacheHits}`)

  // 自动生成的学科工具
  const subjectTool = registered.get('statics_ext_analyze')
  const direct = await subjectTool.execute({
    spec: { op: 'rect_modulus', b: 0.1, h: 0.2 },
    workspace: work,
  }, {})
  let invalidMessage = ''
  try {
    await subjectTool.execute({ spec: { op: 'rect_modulus', b: -1, h: 0.2 }, workspace: work }, {})
  } catch (error) {
    invalidMessage = String(error?.message ?? error)
  }
  record('subject 扩展自动工具：正常调用与带 hint 的参数错误',
    direct.ok === true && direct.extension === 'subject-statics-ext'
      && /b\/h 必须为正/.test(invalidMessage) && /高度都要 > 0/.test(invalidMessage),
    invalidMessage.slice(0, 90))

  // legacy 一次性进程路径也能跑扩展入口（windows spawn/受限环境回退口径）
  process.env.DSH_MECH_WORKER = '0'
  clearScriptCache()
  let legacyOk = false
  try {
    const legacy = await runScript('subject-statics-ext/kernel.py', { op: 'rect_modulus', b: 0.1, h: 0.2 }, {
      python: await resolvePython('numpy'),
      scriptPath: join(subjectDir, 'kernel.py'),
      timeoutMs: 30000,
    })
    legacyOk = legacy.ok === true && Math.abs(legacy.data.W - expectedW) < 1e-15
  } finally {
    process.env.DSH_MECH_WORKER = '1'
  }
  record('subject 扩展 legacy 单次进程路径等价', legacyOk)

  // ---------------------------------------------------------------- 3) 绘图扩展：figure preset + series
  const pyMpl = await resolvePython('matplotlib')
  const figMplPath = join(work, 'demo-mpl.png')
  const figMpl = await runScript('figure.py', {
    preset: 'demo_pair',
    values: [1, 3, 2],
    labels: ['A', 'B', 'C'],
    out: figMplPath,
    backend: 'matplotlib',
    width: 640,
    height: 400,
  }, { python: pyMpl, timeoutMs: 60000 })
  record('drawing 扩展：figure preset + 自定义 series（matplotlib）',
    figMpl.ok === true && figMpl.backend === 'matplotlib'
      && existsSync(figMplPath) && figMpl.kinds.includes('demo_bars')
      && figMpl.presets?.includes('demo_pair')
      && figMpl.checks?.some((item) => item.name === '数据非空' && item.pass === true),
    `kinds=${(figMpl.kinds ?? []).join(',')} presets=${(figMpl.presets ?? []).join(',')}`)

  const figPillowPath = join(work, 'demo-pillow.png')
  const figPillow = await runScript('figure.py', {
    preset: 'demo_pair',
    values: [1, 3, 2],
    labels: ['A', 'B', 'C'],
    out: figPillowPath,
    backend: 'pillow',
    width: 640,
    height: 400,
  }, { python: pyMpl, timeoutMs: 60000 })
  record('drawing 扩展：自定义 series Pillow 后端可用',
    figPillow.ok === true && figPillow.backend === 'pillow'
      && existsSync(figPillowPath) && figPillow.kinds.includes('demo_bars')
      && !(figPillow.unsupported ?? []).some((line) => line.includes('demo_bars')),
    `unsupported=${(figPillow.unsupported ?? []).join('|')}`)

  // viz_figure 顶层工具透传 preset
  const vizFigure = registered.get('viz_figure')
  const vizOut = join(work, 'demo-viz-figure.png')
  const vizResult = await vizFigure.execute({
    spec: {
      preset: 'demo_pair',
      values: [2, 4, 3],
      labels: ['x', 'y', 'z'],
      out: vizOut,
      width: 640,
      height: 400,
    },
    workspace: work,
  }, {})
  record('drawing 扩展：viz_figure 工具端到端出图',
    vizResult.ok === true && existsSync(vizOut) && vizResult.image?.attachmentId,
    `out=${vizResult.path ?? vizResult.out}`)

  // ---------------------------------------------------------------- 4) 绘图扩展：schematic engine
  const engineOut = join(work, 'demo-engine.png')
  const engineResult = await runScript('schematic.py', {
    engine: 'demo_engine',
    out: engineOut,
    netlist: [],
  }, { python: pyMpl, timeoutMs: 60000 })
  record('drawing 扩展：schematic 自定义 engine 路由',
    engineResult.ok === true && engineResult.engine === 'demo_engine'
      && engineResult.backend === 'demo-ext' && existsSync(engineOut),
    `engine=${engineResult.engine} backend=${engineResult.backend}`)

  // ---------------------------------------------------------------- 5) 自动生成的绘图工具
  const drawingTool = registered.get('viz_demo_strip')
  const toolResult = await drawingTool.execute({ spec: {}, workspace: work }, {})
  record('drawing 扩展自动工具：缺省路径 + 图片回传',
    toolResult.ok === true && toolResult.extension === 'drawing-demo'
      && existsSync(toolResult.out) && toolResult.out.includes('extension-figures')
      && toolResult.image?.attachmentId && toolResult.summary.includes('demo strip ok'),
    `out=${toolResult.out}`)

  const invFinal = extensionInventory()
  record('扩展诊断有记录且不污染默认无扩展场景', invFinal.diagnostics.length >= 1)
} finally {
  delete process.env.DSH_MECH_EXTENSIONS
  await shutdownPythonWorkers()
  await rm(tmp, { recursive: true, force: true }).catch(() => {})
}

const failed = results.filter((item) => !item.ok)
console.log(`\n${results.length - failed.length}/${results.length} 通过`)
process.exit(failed.length ? 1 : 0)