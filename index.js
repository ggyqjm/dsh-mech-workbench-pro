/**
 * dsh-mech-workbench-pro —— 工科题解工作台（DeepSeek Harness 插件）。
 *
 * 定位：**学科无关的工科题解工具链**，不按学科枚举图型或题型。
 * 一条流水线：读图转写 → 回读自检 → 求解 → 可视化 → 独立视觉校核 → 存档。
 *
 * 工具：
 *   * `mech_read_problem`   拍照→预处理（转正/增强/放大/分栏）→（可选）独立第二读者转写；
 *   * `mech_verify_reading` 把转写渲染回图、与原图并排，做读题自检；
 *   * `viz_annotate`        在**学生原图**上标注讲解（网格定位、圈重点、箭头、尺寸线、局部放大）；
 *   * `solve_math`          通用符号/数值求解内核（代数、微积分、ODE、线性代数、拟合…）+ 独立验算；
 *   * `mech_analyze`        结构静力内核：反力、N/Q/M/T、截面几何、应力与 8 项不变量校核；
 *   * `mech_diagram`        工程图（力学预设：轴力/剪力/弯矩/扭矩/应力分布/莫尔圆/挠曲线）；
 *   * `viz_figure`          **通用出图引擎**：学科无关的声明式 spec → PNG（学科外观走 preset，不写学科分支）；
 *   * `viz_check`           独立视觉评审（图面质检，也能当"代看"通道）；
 *   * `mech_card`           题目卡片持久化，供后续轮次按 id 取回原图与结论；
 *   * `ee_analyze`          电工电子确定性内核：DC 电路 MNA、BJT 工作点、滤波器设计、整流稳压、Buck、555。
 *   * `semi_analyze`        微电子器件与工艺确定性内核（M2）：半导体物理/工艺/模拟 IC/数字，13 个 op。
 *   * `viz_schematic`       电路原理图渲染（M2.5）：JSON 网表 → schemdraw 教材级原理图，ee_analyze
 *                           结果原样传入即得红色 MNA 标注（节点电压/支路电流）。
 *   * `signal_analyze`      信号与系统/DSP 内核（M3）：傅里叶级数/变换、z 变换、卷积、采样、DFT、FIR/IIR 设计。
 *   * `rf_analyze`          高频/电磁内核（M3）：谐振、阻抗匹配、传输线、平面波、波导、天线。
 *   * `comm_analyze`        通信原理内核（M4）：模拟/数字调制、PCM、信道编码、匹配滤波、信道模型、链路预算。
 *   * `mcu_analyze`         单片机内核（M4）：UART/定时器/ADC/PWM/I²C/SPI/GPIO 电流/功耗预算。
 *
 * 以及六个随包技能（见 `skills/`：解题/读图/可视化/力学约定/电工电子专项/概念题骨架）。
 *
 * 设计约束：工具只做「确定性的事」，物理/数学判断留给模型；任何一步失败都返回可读原因，
 * 不静默失败，也不编造数值。
 *
 * @module dsh-mech-workbench-pro
 */

import { existsSync, readFileSync, statSync } from 'node:fs'
import { join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

import { appendCard, getCard, listCards, saveCard } from './lib/cards.js'
import { contentFrom, saveImageRef, toLossless } from './lib/images.js'
import { uniqueStamp, safeOut, resolveIn, safeSlug } from './lib/paths.js'
import { resolvePython, runScript, setPythonWarnLogger, warmPythonRuntimes } from './lib/python.js'
import {
  extensionDiagnostics,
  extensionToolDescriptors,
  externalSubjectNamespaces,
  resolveSubjectNamespace,
} from './lib/extensions.js'
import { applyCompactSchema } from './lib/tool_schema.js'

const PROVIDER_NAME = 'dsh-mech-workbench-pro'
const SKILL_NAMES = [
  'engineering-problem-solving',
  'problem-image-reading',
  'engineering-visualization',
  'engineering-mechanics',
  'electrical-signals-circuits',
  'concept-reasoning',
]

/**
 * 宿主包只在真实 Harness 进程里可解析（Desktop 通过 host module fallback 提供）。
 * 在独立自测中退化为恒等函数：定义形状保持一致，参数校验交给脚本。
 */
let rawDefineTool = (options) => options
try {
  const mod = await import('@deepseek-ai/dsh-tools')
  if (typeof mod.defineTool === 'function') rawDefineTool = mod.defineTool
} catch {
  rawDefineTool = (options) => options
}

/**
 * 所有工具统一在注册处过一道「无损 JSON」净化。
 *
 * DSH 用 `walkJsonValue` 校验工具返回值：`undefined` 值的键、NaN/±Infinity/-0、
 * 类实例、稀疏数组一律判非法，整次调用直接失败。真实踩过的坑是
 * **附件服务不可用时 `{ image: undefined }`**——它让 mech_diagram / mech_read_problem /
 * viz_annotate 全部报 `value is not lossless JSON`，而 PNG 其实早就写好、
 * 说明文字也拼好了，模型却只看到一个序列化错误。
 *
 * 放在这里而不是每个 `return` 里手写，是为了新增工具自动受保护。
 */
let runtimeWarmTriggered = false
let runtimeWarmTimer = null
let runtimeInToolCall = 0

function beginToolCall() {
  runtimeInToolCall += 1
  if (runtimeWarmTimer) {
    clearTimeout(runtimeWarmTimer)
    runtimeWarmTimer = null
  }
}

function endToolCall() {
  runtimeInToolCall = Math.max(0, runtimeInToolCall - 1)
  if (runtimeWarmTriggered || runtimeInToolCall > 0) return
  // 工具调用刚结束时模型通常正在阅读结果/思考；等一个短暂静默窗口后再后台
  // 预热重依赖，既不抢当前工具调用的 CPU，又能在下一次调用前把导入做好。
  runtimeWarmTimer = setTimeout(() => {
    runtimeWarmTimer = null
    if (runtimeWarmTriggered || runtimeInToolCall > 0) return
    runtimeWarmTriggered = true
    warmPythonRuntimes()
  }, 250)
  runtimeWarmTimer.unref?.()
}

function defineTool(definition) {
  const execute = definition?.execute
  if (typeof execute !== 'function') return rawDefineTool(definition)
  const declared = new Set(Object.keys(definition?.parameters ?? {}))
  return rawDefineTool({
    ...applyCompactSchema(definition),
    execute: async (...args) => {
      beginToolCall()
      try {
        // v3.3.0：未知参数不再静默吞掉。旧实现下 `detail` 传给没有该参数的内核
        // （ee/semi/signal/rf/comm/mcu）会被无声忽略，模型以为生效了。
        // 这里只**警告**不报错（宿主可能注入内部字段），并写进返回体的 warnings。
        const payload = args?.[0]
        if (payload && typeof payload === 'object' && declared.size) {
          const unknown = Object.keys(payload).filter((key) => !declared.has(key))
          if (unknown.length) {
            const result = await execute(...args)
            if (result && typeof result === 'object' && !Array.isArray(result)) {
              const note = `忽略未声明的参数：${unknown.join('、')}（本工具只认 ${[...declared].join('、')}）`
              const existing = Array.isArray(result.warnings) ? result.warnings : []
              return toLossless({ ...result, warnings: [...existing, note] })
            }
            return toLossless(result)
          }
        }
        return toLossless(await execute(...args))
      } finally {
        endToolCall()
      }
    },
  })
}

/** 当前时间戳，用于默认文件名。 */
function stamp() {
  // v3.3.0：旧的秒级时间戳同秒内必撞名（实测 3 次调用得到同一文件名，
  // 后者静默覆盖前者）。改用 lib/paths 的毫秒+计数器+随机后缀。
  return uniqueStamp()
}

/**
 * 会话工作目录（与上游一致）。
 *
 * 宿主用 `workingDirectory` 服务记录每个 Session 的当前目录：用户在 GUI 里切了工作区，
 * 工具的文件读写就该跟着走，而不是永远落在进程启动目录。取不到服务、服务抛错、或该
 * 会话没有记录时退回 `process.cwd()` —— **不许因为拿不到目录就让工具整体失败**。
 *
 * @param ctx - 插件上下文（可为 undefined，供独立自测直接调用）。
 * @param session - Session 对象；缺省时只走 cwd 兜底。
 * @returns {string} 绝对目录。
 */
function sessionWorkingDirectory(ctx, session) {
  try {
    const service = typeof ctx?.get === 'function' ? ctx.get('workingDirectory') : ctx?.workingDirectory
    if (service && typeof service.get === 'function' && session) {
      const dir = service.get(session)
      if (typeof dir === 'string' && dir.trim()) return dir
    }
  } catch {
    // 服务缺失，或实现对非本宿主的 Session 不认 —— 一律降级 cwd，不打断工具。
  }
  return process.cwd()
}

/** 工具 execute 的第二参数在不同宿主版本里形状不同，按可能的位置取 Session。 */
function sessionFromExec(exec) {
  return exec?.session ?? exec?.agent?.session ?? exec?.ctx?.session ?? null
}

/**
 * 解析工具的工作目录：显式 `workspace` 参数 > 会话工作目录 > 进程 cwd。
 *
 * @param args - 工具入参。
 * @param ctx - 插件上下文（取 workingDirectory 服务用）。
 * @param exec - 工具执行上下文（取 session 用）。
 * @returns {string} 绝对目录。
 */
function workspaceOf(args, ctx, exec) {
  const explicit = args?.workspace
  if (typeof explicit === 'string' && explicit.trim()) return resolve(explicit)
  return resolve(sessionWorkingDirectory(ctx, sessionFromExec(exec)))
}

/** 把极值对象拼成一句人能读的话。 */
function extremaText(extrema, unit) {
  if (!extrema) return ''
  const parts = []
  for (const [kind, value] of Object.entries(extrema)) {
    if (!value) continue
    const suffix = unit ? ` ${unit}` : ''
    parts.push(
      `${kind}: 最大 ${value.max}${suffix} @x=${value.max_x}，最小 ${value.min}${suffix} @x=${value.min_x}`,
    )
  }
  return parts.join('；')
}

function basenameNoExt(path) {
  const name = path.replace(/\\/g, '/').split('/').pop() ?? 'image'
  return name.replace(/\.[^.]+$/, '')
}

// --------------------------------------------------------------------------
// 返回档位（detail）
// --------------------------------------------------------------------------
/**
 * 读取返回档位：只有显式 `detail: "full"` 才走旧的全量行为，其余一律 compact。
 *
 * compact 只裁剪**展示层**字段（曲线采样点、静态说明文字、summary 里内嵌的原始
 * JSON 副本），不改任何数值：计算仍由 Python 内核按原 spec 完整跑完，extrema /
 * reactions / stresses / section / checks 逐字段与 full 相同。
 */
function wantsFull(args) {
  return String(args?.detail ?? '').trim().toLowerCase() === 'full'
}

/**
 * 把一条曲线裁到不超过 `limit` 个关键点。
 *
 * 优先级：两端点 → 最大/最小值所在点 → 间断点（相邻两点 x 相同）→ 均匀补足。
 * 只挑下标、复用原对象，**不重算、不改写任何 x/value**。
 *
 * @param {Array<{x:number,value:number}>} points - 原始曲线点（按 x 升序）。
 * @param {number} [limit] - 关键点上限。
 * @returns 裁剪后的点数组（长度 ≤ limit）。
 */
function compactSeries(points, limit = 9) {
  if (!Array.isArray(points) || points.length <= limit) return points
  const n = points.length
  const chosen = new Set()
  const add = (index) => {
    if (Number.isInteger(index) && index >= 0 && index < n) chosen.add(index)
  }
  add(0)
  add(n - 1)
  let iMax = 0
  let iMin = 0
  for (let i = 1; i < n; i += 1) {
    if (points[i].value > points[iMax].value) iMax = i
    if (points[i].value < points[iMin].value) iMin = i
  }
  add(iMax)
  add(iMin)
  for (let i = 1; i < n && chosen.size + 2 <= limit; i += 1) {
    if (Math.abs(points[i].x - points[i - 1].x) <= 1e-12) {
      add(i - 1)
      add(i)
    }
  }
  for (let k = 1; chosen.size < limit && k < limit; k += 1) {
    add(Math.round((k * (n - 1)) / (limit - 1)))
  }
  return [...chosen].sort((a, b) => a - b).map((index) => points[index])
}

/**
 * 把 analyze.py 的返回压成 compact 档。
 *
 * @param {object} result - 内核原样返回。
 * @returns 裁剪后的副本（数值字段一字未改）。
 */
function compactAnalysis(result) {
  const out = { ...result }
  if (result.diagrams && typeof result.diagrams === 'object') {
    const diagrams = {}
    for (const [channel, points] of Object.entries(result.diagrams)) {
      diagrams[channel] = compactSeries(points)
    }
    out.diagrams = diagrams
  }
  // conventions / sign_convention / method / section.units 都是每次调用一字不差的
  // 静态说明（技能 engineering-mechanics 里有全文），compact 档不再随结果重复下发。
  delete out.conventions
  if (out.deformation && typeof out.deformation === 'object') {
    const deformation = { ...out.deformation }
    delete deformation.sign_convention
    delete deformation.method
    out.deformation = deformation
  }
  if (out.section && typeof out.section === 'object') {
    const section = { ...out.section }
    delete section.units
    out.section = section
  }
  return out
}

/** 把逐条校核压成一行计数摘要（明细仍在结构化 `checks` 里）。 */
function checksDigest(checks) {
  const list = Array.isArray(checks) ? checks : []
  if (!list.length) return ''
  const passed = list.filter((check) => check.pass).length
  return `校核：${passed}/${list.length} PASS（明细见 checks）`
}

/**
 * 把"一步"渲染成人能读的样子。
 *
 * `steps` 里既可能是字符串，也可能是对象（probe 会回 `{sympy, numpy, python, ...}`），
 * 直接 `.join()` 会打印成 `[object Object]`——真实踩到过（solve_math probe 的"过程"一行）。
 * 对象按 `键=值` 展开，并丢掉 null / 空值，避免刷出一堆无意义的字段。
 */
function describeStep(step) {
  if (step === null || step === undefined) return ''
  if (typeof step === 'string') return step
  if (typeof step === 'number' || typeof step === 'boolean') return String(step)
  if (Array.isArray(step)) return step.map(describeStep).filter(Boolean).join('、')
  if (typeof step === 'object') {
    const pairs = Object.entries(step)
      .filter(([, value]) => value !== null && value !== undefined && value !== '')
      .map(([key, value]) => `${key}=${typeof value === 'object' ? JSON.stringify(value) : String(value)}`)
    return pairs.length ? pairs.join('，') : ''
  }
  return String(step)
}

// --------------------------------------------------------------------------
// 工程图：把旧的 `kind` 写法翻成新的 `preset`（同一套预设，老 spec 继续可用）
// --------------------------------------------------------------------------
const DIAGRAM_PRESETS = ['axial', 'shear', 'moment', 'torque', 'stress', 'mohr', 'deflection']

/** 递归把 spec / panels 里的 `kind` 翻成 `preset`，并校验预设名。 */
/** 从脚本错误里提取 hint（`SpecError(msg, hint)` 的第二参数）。 */
function withHint(message, hint) {
  const base = String(message ?? '')
  return hint ? `${base}（${hint}）` : base
}

function translateDiagramKeys(spec) {
  const walk = (node) => {
    if (!node || typeof node !== 'object') return
    if (typeof node.kind === 'string' && DIAGRAM_PRESETS.includes(node.kind) && !node.preset) {
      node.preset = node.kind
      delete node.kind
    }
    if (node.preset && !DIAGRAM_PRESETS.includes(node.preset)) {
      throw new Error(
        `未知的工程图 preset：${node.preset}（可用 ${DIAGRAM_PRESETS.join(' / ')}）；` +
          '其他学科的图型请直接用 viz_figure。',
      )
    }
    if (Array.isArray(node.panels)) node.panels.forEach(walk)
  }
  walk(spec)
  return spec
}

/** 回传本次用到哪些预设（`panels` 按顺序）。 */
function diagramKinds(spec) {
  if (Array.isArray(spec.panels) && spec.panels.length) {
    return spec.panels.map((panel) => panel?.preset).filter(Boolean)
  }
  return spec.preset ? [spec.preset] : []
}

/**
 * 从**调用方给出的数据**汇总极值（不做力学计算，只描述图上画了什么）。
 * 真正的反力/内力极值请用 mech_analyze 算，那里的结果带独立校核。
 */
function diagramExtrema(spec) {
  const out = {}
  const panels = Array.isArray(spec.panels) && spec.panels.length ? spec.panels : [spec]
  for (const panel of panels) {
    const name = panel?.preset
    if (!name) continue
    const samples = []
    for (const segment of panel.segments ?? []) {
      const x0 = Number(segment.x0 ?? 0)
      const x1 = Number(segment.x1 ?? x0)
      samples.push({ x: (x0 + x1) / 2, value: Number(segment.value ?? 0) })
    }
    for (const point of panel.points ?? []) {
      samples.push({ x: Number(point.x ?? 0), value: Number(point.value ?? 0) })
    }
    for (const mark of panel.marks ?? []) {
      samples.push({ x: Number(mark.x ?? 0), value: Number(mark.value ?? 0) })
    }
    if (!samples.length) continue
    let max = samples[0]
    let min = samples[0]
    for (const sample of samples) {
      if (sample.value > max.value) max = sample
      if (sample.value < min.value) min = sample
    }
    out[name] = { max: max.value, max_x: max.x, min: min.value, min_x: min.x }
  }
  return Object.keys(out).length ? out : null
}

// --------------------------------------------------------------------------
// 技能提供方：元数据直接读 SKILL.md 的 frontmatter，避免两处描述不一致
// --------------------------------------------------------------------------
function skillPath(name, ...parts) {
  return fileURLToPath(new URL(`./skills/${name}/${parts.join('/')}`, import.meta.url))
}

function frontmatter(raw) {
  const match = /^---\r?\n([\s\S]*?)\r?\n---\r?\n?/.exec(raw)
  if (!match) throw new Error('skill 缺少 YAML frontmatter')
  const text = match[1]
  const name = /^name:\s*(.+?)\s*$/m.exec(text)?.[1]
  const quoted = /^description:\s*"([^"]*)"\s*$/m.exec(text)?.[1]
  const plain = /^description:\s*(?!["'])(.+?)\s*$/m.exec(text)?.[1]
  const description = quoted ?? plain
  if (!name || !description) throw new Error('skill frontmatter 需要 name 与单行 description')
  return { name, description, bodyStart: match[0].length }
}

function createSkillProvider() {
  const candidates = []
  for (const name of SKILL_NAMES) {
    const directory = skillPath(name)
    const body = join(directory, 'SKILL.md')
    // 技能是可选取用资源：文件缺失只跳过它，绝不让它拖垮工具注册。
    if (!existsSync(body)) continue
    const metadata = frontmatter(readFileSync(body, 'utf8'))
    if (metadata.name !== name) throw new Error(`${body} 声明的是 ${metadata.name}，期望 ${name}`)
    candidates.push({
      path: body,
      name,
      description: metadata.description,
      invocation: { modelInvocable: true, userInvocable: true },
      provider: PROVIDER_NAME,
      source: 'bundled',
      resourceBase: { kind: 'directory', path: directory },
      rank: 600,
      locator: { body, bodyStart: metadata.bodyStart },
    })
  }
  return {
    name: PROVIDER_NAME,
    list: () => Promise.resolve(candidates),
    async get(candidate, options = {}) {
      const selected = candidates.find(
        (item) => item.name === candidate?.name && item.provider === candidate?.provider,
      )
      if (!selected) return undefined
      const { rank: _rank, locator, ...summary } = selected
      void options
      return { ...summary, content: readFileSync(locator.body, 'utf8').slice(locator.bodyStart).trim() }
    },
  }
}

// --------------------------------------------------------------------------
// 工具定义
// --------------------------------------------------------------------------
/**
 * 图面质检清单。要求视觉模型只输出 JSON，便于直接把结论吃进结构化字段。
 * 我（agent）当前路由不声明图片输入，自己看不见图，所以这张清单就是"代看"的标准。
 */
const QA_PROMPT = [
  '这是一张程序自动生成的图。请只做视觉质检，不要复述题目、不要臆测看不到的内容。逐项检查：',
  '1) 文字与符号是否完整（有无方框、乱码、缺字、被裁切）；',
  '2) 是否出现文字压住图形元素、标注互相重叠、文字越过画布边界；',
  '3) 图形是否自洽（轴名与单位、刻度与数据、图例与曲线、标注数值与图形是否一致，有无明显画错或画反）；',
  '4) 最影响可读性的一处问题是什么。',
  '只输出一个 JSON 对象，不要输出任何其他文字：',
  '{"verdict":"PASS 或 FAIL","text_ok":true,"overlap":["..."],"clipping":["..."],"consistency":["..."],"worst":"最影响可读性的一处问题","detail":"整体说明"}',
  '其中数组字段无问题时给空数组。',
].join('\n')

/**
 * 交给独立视觉模型评审一张图。
 *
 * @param path - 图片路径。
 * @param options - `prompt` 自定义提问（需自行要求 JSON）、`provider` 指定引擎。
 * @returns 结构化结论：`verdict`、`text`、`evidence`、引擎与尝试记录。
 * @throws 所有引擎都失败时抛出（由调用方决定是降级还是上报）。
 */
async function visionReview(path, options = {}) {
  const spec = { src: [resolve(path)], prompt: options.prompt ?? QA_PROMPT }
  if (options.provider) spec.provider = options.provider
  const result = await runScript('vision.py', spec, { timeoutMs: 300000 })
  const parsed =
    result.parsed && result.transcription && typeof result.transcription === 'object'
      ? result.transcription
      : null
  const text = parsed ? JSON.stringify(parsed, null, 2) : String(result.raw ?? '')
  const verdict = parsed?.verdict
    ? String(parsed.verdict).toUpperCase()
    : /\bFAIL\b/i.test(text)
      ? 'FAIL'
      : /\bPASS\b/i.test(text)
        ? 'PASS'
        : 'UNKNOWN'
  return {
    provider: result.provider ?? null,
    model: result.model ?? null,
    parsed: Boolean(parsed),
    verdict,
    text,
    evidence: parsed,
    raw: result.raw ?? null,
    attempts: result.attempts ?? [],
  }
}

// --------------------------------------------------------------------------
// v0.4 读图链路：second_reader 归一、bbox 证据、must_confirm 汇总
// --------------------------------------------------------------------------
const SEVERITY_RANK = { high: 0, warn: 1, info: 2 }

/**
 * `second_reader` 的兼容归一。
 *
 * v3.1.x 只有 true/false；本次新增 audit 三态，但**缺省仍是 transcribe**
 * （默认零变化）：true→transcribe、false→off；字符串按名匹配，未知值 → audit。
 *
 * @param value - 工具入参原值。
 * @returns {'off'|'transcribe'|'audit'} 归一后的模式。
 */
export function normalizeSecondReader(value) {
  if (value === true) return 'transcribe'
  if (value === false) return 'off'
  if (value === null || value === undefined) return 'transcribe'
  const mode = String(value).trim().toLowerCase()
  if (mode === 'off' || mode === 'none' || mode === 'false' || mode === '0') return 'off'
  if (mode === 'transcribe' || mode === 'transcription' || mode === 'on' || mode === 'true') {
    return 'transcribe'
  }
  if (mode === 'audit') return 'audit'
  // 未知值不再静默切 audit（会换提示词、换引擎、产生费用）：回落到默认 transcribe，
  // 并由 secondReaderNotice() 在 summary 里明确告知。
  return 'transcribe'
}

/** 未知 second_reader 取值的提示文案（合法值返回 null）。 */
export function secondReaderNotice(value) {
  if (value === null || value === undefined || value === true || value === false) return null
  const mode = String(value).trim().toLowerCase()
  const known = new Set(['off', 'none', 'false', '0',
    'transcribe', 'transcription', 'on', 'true', 'audit'])
  if (known.has(mode)) return null
  return `second_reader 取值无法识别（${JSON.stringify(value)}），已回落到 transcribe`
}

/** `ocr` 只认 off/auto/on；缺省与未知值一律 off（零副作用）。 */
function normalizeOcrMode(value) {
  const mode = String(value ?? 'off').trim().toLowerCase()
  return mode === 'auto' || mode === 'on' ? mode : 'off'
}

/** bbox 规整：只认 4 个数字，夹到 0–1；完全在图外或零面积返回 null。 */
function normalizeBBox(raw) {
  if (!Array.isArray(raw) || raw.length < 4) return null
  const numbers = raw.slice(0, 4).map((value) => Number(value))
  if (numbers.some((value) => !Number.isFinite(value))) return null
  const x0 = Math.min(numbers[0], numbers[2])
  const x1 = Math.max(numbers[0], numbers[2])
  const y0 = Math.min(numbers[1], numbers[3])
  const y1 = Math.max(numbers[1], numbers[3])
  const box = [x0, y0, x1, y1].map((value) => Math.min(1, Math.max(0, value)))
  if (box[2] - box[0] < 0.002 || box[3] - box[1] < 0.002) return null
  return box.map((value) => Number(value.toFixed(4)))
}

/** 一条 flag 的 bbox：`at` 既可能是单个 bbox，也可能是 bbox 数组。 */
function flagBoxes(flag) {
  const at = flag?.at
  if (!Array.isArray(at)) return []
  if (at.length >= 4 && at.every((value) => typeof value === 'number')) return [at]
  return at.filter((item) => Array.isArray(item))
}

/**
 * 证据图条目：先放审计/规则报出的可疑点（红/橙/黄），再放文本位置（绿）。
 * 同一个框只保留先来的那条——可疑点的颜色信息比「这是哪块文字」更重要。
 */
export function collectBBoxItems({ transcription, audit } = {}) {
  const items = []
  const seen = new Set()
  const push = (bbox, label, color) => {
    const box = normalizeBBox(bbox)
    if (!box) return
    const key = box.join(',')
    if (seen.has(key)) return
    seen.add(key)
    items.push({ bbox: box, label: String(label ?? '').slice(0, 60), color })
  }

  for (const flag of audit?.flags ?? []) {
    const type = String(flag?.type ?? '')
    if (!type) continue
    const color =
      type === 'missing_arrow' ? 'orange' : type === 'angle_ambiguity' ? 'yellow' : 'red'
    const value = flag?.value === undefined || flag?.value === null ? '' : ` ${flag.value}`
    for (const box of flagBoxes(flag)) push(box, `flag: ${type}${value}`, color)
  }

  for (const text of transcription?.texts ?? []) {
    push(text?.bbox, `${text?.id ?? 't'}：${text?.text ?? ''}`, 'green')
  }
  for (const quantity of transcription?.quantities ?? []) {
    const label = `${quantity?.symbol ?? 'q'}：${quantity?.value ?? ''} ${quantity?.unit ?? ''}`.trim()
    push(quantity?.bbox, label, 'green')
  }

  return items
}

/**
 * `must_confirm` 汇总：规则审计 + 低置信 + 不可读，去重后按严重程度排序。
 *
 * 排序规则：high（疑似归属错误、疑似补全）→ warn（角度、缺证据）
 * → info（低置信）。同级保持生成顺序。
 */
export function buildMustConfirm({ transcription, audit, rules } = {}) {
  const items = []
  const seen = new Set()
  const push = (item) => {
    const field = String(item?.field ?? '')
    const question = String(item?.question ?? '')
    if (!question) return
    const key = `${field}|${question}`
    if (seen.has(key)) return
    seen.add(key)
    const severity =
      item?.severity === 'high' || item?.severity === 'info' ? item.severity : 'warn'
    items.push({ field, question, evidence: String(item?.evidence ?? ''), severity })
  }

  for (const item of rules?.must_confirm ?? []) push(item)

  for (const item of transcription?.low_confidence ?? []) {
    const field = String(item?.field ?? '低置信字段')
    const at = item?.at ? `（位置 ${item.at}）` : ''
    const why = item?.why ? `，原因：${item.why}` : ''
    push({
      field,
      question: `请确认：${field}${at}${why}`,
      evidence: 'low_confidence',
      severity: 'info',
    })
  }
  for (const item of transcription?.unreadable ?? []) {
    const at = String(item?.at ?? '看不清的区域')
    push({
      field: 'unreadable',
      question: `请确认：${at} 是否遮挡了条件`,
      evidence: 'unreadable',
      severity: 'warn',
    })
  }
  for (const item of audit?.unreadable ?? []) {
    const at = String(item?.at ?? '')
    const note = String(item?.note ?? '')
    push({
      field: 'audit.unreadable',
      question: `审计员看不清：${at}${note ? `（${note}）` : ''}`,
      evidence: 'audit.unreadable',
      severity: 'warn',
    })
  }

  return items.sort((a, b) => (SEVERITY_RANK[a.severity] ?? 1) - (SEVERITY_RANK[b.severity] ?? 1))
}

/**
 * 组装 summary。只有 audit 模式才在首行放「必须核对（N 项）：」；
 * transcribe/off 模式的行序与文案与旧版逐字一致（默认零变化）。
 */
/**
 * 把本仓库 v2 转写（given/find 形状）适配成 audit.py 期望的 quantities/texts 形状。
 *
 * 0.4.0 的规则按 quantities 写；本仓库的转写是 given[{quantity,symbol,value,unit}]。
 * 没有逐条 bbox 时打 _no_bbox 标记，让 no_evidence 规则显式跳过，
 * 而不是把每个数值都误报成"缺位置证据"。
 */
function toAuditTranscription(transcription) {
  const src = transcription?.transcription ?? transcription
  if (!src || typeof src !== 'object') return null
  const rawQuantities = Array.isArray(src.quantities)
    ? src.quantities
    : Array.isArray(src.given)
      ? src.given.map((item) => ({
          symbol: item?.symbol ?? item?.quantity ?? '',
          value: item?.value ?? '',
          unit: item?.unit ?? '',
          bbox: Array.isArray(item?.bbox) ? item.bbox : Array.isArray(item?.at) ? item.at : null,
          confidence: item?.confidence,
        }))
      : []
  const hasBox = rawQuantities.some((q) => Array.isArray(q.bbox) && q.bbox.length >= 4)
  return {
    ...src,
    quantities: rawQuantities,
    texts: Array.isArray(src.texts) ? src.texts : [],
    _no_bbox: !hasBox,
  }
}

export /**
 * 把结构化转写压成一行要点（完整内容在 `transcription` 字段里）。
 *
 * v3.3.0：旧实现把整份 JSON 塞进 summary，与 transcription 字段重复，
 * 实测占返回体积约 41%。
 *
 * @param data - 转写对象。
 * @returns 一行摘要。
 */
function summarizeTranscription(data) {
  if (!data || typeof data !== 'object') return '（无结构化内容）'
  const parts = []
  if (data.subject?.name) parts.push(`学科=${data.subject.name}`)
  if (data.problem_type) parts.push(`题型=${data.problem_type}`)
  if (Array.isArray(data.given)) parts.push(`已知 ${data.given.length} 项`)
  if (Array.isArray(data.find)) parts.push(`所求 ${data.find.length} 项`)
  if (Array.isArray(data.figure)) parts.push(`图中要素 ${data.figure.length} 项`)
  if (Array.isArray(data.equations)) parts.push(`公式 ${data.equations.length} 条`)
  const low = Array.isArray(data.low_confidence) ? data.low_confidence.length : 0
  const unread = Array.isArray(data.unreadable) ? data.unreadable.length : 0
  if (low) parts.push(`低置信 ${low} 处`)
  if (unread) parts.push(`看不清 ${unread} 处`)
  return `${parts.join('，')}（完整结构化内容见 transcription 字段）`
}

export function buildReadSummary({
  mode,
  main,
  pre,
  pieces,
  transcription,
  visionError,
  failedProviders,
  audit,
  auditError,
  mustConfirm,
  ocr,
  ocrMode,
  rules,
  rulesError,
  annotationPath,
  annotationError,
  secondReaderWarning,
}) {
  const lines = []
  if (secondReaderWarning) lines.push(secondReaderWarning)
  if (mode === 'audit') {
    if (mustConfirm.length) {
      lines.push(`必须核对（${mustConfirm.length} 项）：`)
      mustConfirm.forEach((item, index) => {
        lines.push(`${index + 1}. [${item.severity}] ${item.question}`)
      })
    } else {
      lines.push('必须核对：无')
    }
  }
  lines.push(`预处理完成：${main}`)
  if (pre.notes?.length) lines.push(`已做操作：${pre.notes.join('、')}`)
  if (pieces.length) lines.push(`分栏输出 ${pieces.length} 张：${pieces.join('、')}`)
  if (mode === 'audit') {
    if (audit && !audit.degraded) {
      const count = audit.flags?.length ?? 0
      lines.push(
        `独立审计（${audit.provider ?? '未知引擎'}）报告 ${count} 个可疑点${count ? '，已并入 must_confirm' : ''}`,
      )
    } else {
      const reason = auditError ?? audit?.warning ?? '审计未返回可用结果'
      lines.push(`本次无独立审计：${reason}`)
    }
  } else {
    lines.push(
      transcription
        ? (transcription.parsed
            // v3.3.0：summary 不再内嵌整份转写（transcription 字段已完整返回，
            // 实测重复约 41% 返回体积）。这里只给要点。
            ? `第二读者转写（${transcription.provider ?? '未知引擎'}，已结构化${transcription.repaired ? '，经整理重试' : ''}）：`
              + summarizeTranscription(transcription.transcription)
            : `第二读者**未按 JSON 返回**（${transcription.provider ?? '未知引擎'}，已降级为原文，`
              + `原文通常仍可用，请按自然语言读）：${String(transcription.raw ?? '').slice(0, 1200)}`)
        : visionError
          ? `第二读者不可用（本次转写**完全来自主模型自己读图**，没有独立复核）：${visionError}`
          : '未做第二读者转写',
    )
  }
  if (failedProviders.length) lines.push(`第二读者链路：${failedProviders.join('、')}`)
  if (mode === 'audit') {
    if (ocrMode === 'off' || ocr === null) {
      lines.push('OCR 白名单：未调用（ocr=off）')
    } else if (ocr.skipped) {
      lines.push(`OCR 白名单：已跳过（${ocr.reason ?? '未安装 tesseract'}）`)
    } else {
      lines.push(`OCR 白名单：${ocr.items?.length ?? 0} 个数字 token（${ocr.engine ?? '未知引擎'}）`)
    }
    if (rules?.skipped?.length) lines.push(`规则审计跳过：${rules.skipped.join('；')}`)
    if (rulesError) lines.push(`规则审计不可用：${rulesError}`)
    if (annotationPath) lines.push(`证据图：${annotationPath}`)
    else if (annotationError) lines.push(`证据图生成失败：${annotationError}`)
    lines.push(
      annotationPath
        ? '请先核对 must_confirm 与证据图，再引用 quantities；存疑之处向学生复述确认。'
        : '请先核对 must_confirm 再引用 quantities；存疑之处向学生复述确认。',
    )
  } else {
    // transcribe 模式默认不产证据图；若调用方显式要求且失败，也要如实上报。
    if (annotationPath) lines.push(`证据图：${annotationPath}`)
    else if (annotationError) lines.push(`证据图生成失败：${annotationError}`)
  }
  return lines.join('\n')
}

/** v3.5.0：同一张原图 + 同一预处理参数的顺序重读直接复用已落盘产物。 */
const preprocessCache = new Map()
const PREPROCESS_CACHE_MAX = 16

function stableJson(value) {
  if (Array.isArray(value)) return `[${value.map(stableJson).join(',')}]`
  if (value && typeof value === 'object') {
    return `{${Object.keys(value).sort().filter((k) => value[k] !== undefined)
      .map((k) => `${JSON.stringify(k)}:${stableJson(value[k])}`).join(',')}}`
  }
  return JSON.stringify(value)
}

function preprocessCacheKey(preprocessSpec, outDir) {
  let info
  try {
    info = statSync(preprocessSpec.src)
  } catch {
    return null
  }
  return stableJson({
    src: preprocessSpec.src,
    size: info.size,
    mtime: Math.trunc(info.mtimeMs),
    outDir,
    ops: preprocessSpec.ops ?? null,
    max_side: preprocessSpec.max_side ?? null,
    split: preprocessSpec.split ?? null,
  })
}

function cacheLookupPreprocess(key) {
  if (!key || !preprocessCache.has(key)) return null
  const entry = preprocessCache.get(key)
  const paths = [entry.pre?.main, ...(entry.pre?.outputs ?? []).map((item) => item?.path)]
    .filter((item) => typeof item === 'string' && item)
  if (!paths.length || !paths.every((item) => existsSync(item))) {
    preprocessCache.delete(key)
    return null
  }
  preprocessCache.delete(key)
  preprocessCache.set(key, entry)
  return entry.pre
}

function cacheStorePreprocess(key, pre) {
  if (!key || !pre) return
  if (preprocessCache.has(key)) preprocessCache.delete(key)
  preprocessCache.set(key, { pre })
  while (preprocessCache.size > PREPROCESS_CACHE_MAX) {
    preprocessCache.delete(preprocessCache.keys().next().value)
  }
}

function registerTools(ctx) {
  // 1) 读题：预处理 → 可选审计/第二读者转写 → OCR → 规则审计 → 证据图
  ctx.tools.register(defineTool({
    name: 'mech_read_problem',
    description:
      '读题图片（任意学科，手写/印刷）：预处理（转正/去倾斜/增强/放大/分栏）后可选调独立视觉模型；' +
      'second_reader="audit" 时弱模型只做审计（不产出 given），再用确定性规则生成 must_confirm 与 bbox 证据图；' +
      '第二读者默认开启（true，等同 transcribe，保持旧行为）。' +
      '收到图片先调本工具；数值看不清用 ops.zoom 放大，读法存疑用 mech_verify_reading 核对。',
    parameters: {
      image: { type: 'string', required: true, description: '题目图片绝对路径' },
      workspace: { type: 'string', description: '工作区根目录（缺省会话目录）' },
      out_dir: { type: 'string', description: '预处理输出目录；缺省 <workspace>/mech-images' },
      ops: {
        type: 'json',
        description:
          '预处理操作数组，缺省 auto_orient+autocontrast。op：auto_orient、autocontrast(cutoff)、upscale(factor)、' +
          'zoom(box:[l,t,r,b] 为 0–1 归一化, factor)、deskew、perspective(corners:[[x,y]×4])、enhance_text、binarize。' +
          'rotate 的参数名是 angle（度，正=逆时针），不是 degrees。',
      },
      split: { type: 'json', description: '一页多题分栏：{"count":3,"axis":"y","overlap":0.05} 或 {"mode":"auto"}' },
      second_reader: {
        type: 'json',
        description:
          '弱模型角色：true（默认，等同 "transcribe"：原第二读者转写）/ false（等同 "off"：不调用）/ ' +
          '"transcribe"（完整转写）/ "audit"（只审计、只报 flags，并产出 must_confirm 与证据图）；' +
          '未知字符串回落到 "transcribe"（并在 summary 里明确告知）。',
      },
      audit_provider: {
        type: 'string',
        description: '审计用的视觉引擎（siliconflow-qwen / zhipu-glm / deepseek / sensenova / gemini），仅 audit 模式',
      },
      ocr: {
        type: 'string',
        description: 'OCR 数值白名单：off（默认，不调用）/ auto（有 tesseract 才跑）/ on；缺 tesseract 自动跳过，不阻断',
      },
      annotation: {
        type: 'boolean',
        description: '是否生成 bbox 证据图（annotation_path）；缺省：audit 模式 true、transcribe 模式 false',
      },
      questions: { type: 'json', description: '自定义审计问题清单（字符串数组），仅 second_reader=audit 时生效' },
      prompt: { type: 'string', description: '自定义转写提示词（仅 second_reader=transcribe 时生效）' },
    },
    timeoutMs: 300000,
    output: { schema: { type: 'json' }, render: (_args, value) => contentFrom(value, value.summary) },
    async execute(args, exec) {
      const workspace = workspaceOf(args, ctx, exec)
      const outDir = args.out_dir ? safeOut(workspace, args.out_dir, 'out_dir') : join(workspace, 'mech-images')
      // v3.3.0：旧实现直接用输入 basename 做输出名（q1_beam-processed.png），
      // 同一张图并发读两次必然互相覆盖。加唯一戳保证每次独立。
      const base = `${basenameNoExt(args.image)}-${stamp()}`
      const processed = join(outDir, `${base}-processed.png`)
      const preprocessSpec = {
        src: resolveIn(workspace, args.image),
        out: processed,
        ops: args.ops ?? [{ op: 'auto_orient' }, { op: 'autocontrast', cutoff: 1.0 }],
        max_side: 2000,
      }
      if (args.split) {
        preprocessSpec.split = args.split
        preprocessSpec.out_dir = join(outDir, `${base}-pieces`)
      }
      const preCacheKey = preprocessCacheKey(preprocessSpec, outDir)
      let pre = cacheLookupPreprocess(preCacheKey)
      if (!pre) {
        pre = await runScript('preprocess.py', preprocessSpec, { timeoutMs: 120000 })
        cacheStorePreprocess(preCacheKey, pre)
      }
      const main = pre.main ?? processed
      const allOutputs = pre.outputs ?? []
      // 方向候选对照图是给主模型核对方向的，**不能**当成题面切块喂给第二读者（会误导它）
      const orientSheet = allOutputs.find((item) => item.kind === 'orient-sheet')
      const pieces = allOutputs
        .filter((item) => item.kind !== 'orient-sheet')
        .map((item) => item.path)
        .filter((path) => path !== main)

      const mode = normalizeSecondReader(args.second_reader)
      const secondReaderWarning = secondReaderNotice(args.second_reader)
      const ocrMode = normalizeOcrMode(args.ocr)
      const wantAnnotation = args.annotation === undefined ? mode === 'audit' : Boolean(args.annotation)

      // 2) 视觉第二读者与 OCR 相互独立（都只依赖预处理后的 main），并行执行：
      //    视觉外部 API 通常 1–3 s，OCR 本地 0.1–1 s，串行会白白叠加两份延迟。
      let audit = null
      let auditError = null
      let transcription = null
      let visionError = null
      let ocr = null
      const visionTask = (async () => {
        // 2a) 审计：弱模型只回答封闭问题，不产出 given / quantities
        if (mode === 'audit') {
          const auditSpec = { images: [main], task: 'audit', timeout: 180 }
          if (args.audit_provider) auditSpec.provider = args.audit_provider
          if (Array.isArray(args.questions) && args.questions.length) auditSpec.questions = args.questions
          try {
            audit = await runScript('vision.py', auditSpec, { timeoutMs: 240000 })
          } catch (error) {
            auditError = String(error?.message ?? error)
          }
        }
        // 2b) 旧行为：完整第二读者转写（仅 second_reader=transcribe 时跑）
        if (mode === 'transcribe') {
          try {
            const visionSpec = { src: [main, ...pieces], timeout: 240 }
            if (args.prompt) visionSpec.prompt = args.prompt
            transcription = await runScript('vision.py', visionSpec, { timeoutMs: 300000 })
          } catch (error) {
            visionError = String(error?.message ?? error)
          }
        }
      })()

      // 3) OCR 数值白名单（可选；缺 tesseract 时脚本自己跳过，不阻断）
      const ocrTask = (async () => {
        if (ocrMode !== 'off') {
          try {
            ocr = await runScript('ocr_whitelist.py', { src: main }, { timeoutMs: 120000 })
          } catch (error) {
            ocr = { ok: false, skipped: true, items: [], reason: String(error?.message ?? error) }
          }
        }
      })()
      await Promise.all([visionTask, ocrTask])

      // 5) 确定性规则审计（合并弱模型报的 flags；脚本失败只降级，不阻断）
      let rules = null
      let rulesError = null
      try {
        rules = await runScript('audit.py', {
          transcription: toAuditTranscription(transcription),
          flags: audit?.flags ?? [],
          ocr: ocr?.ok === true && !ocr?.skipped ? ocr.items : null,
          questions: args.questions ?? null,
        }, { timeoutMs: 60000 })
      } catch (error) {
        rulesError = String(error?.message ?? error)
      }

      // 6) must_confirm 汇总并置顶
      const mustConfirm = buildMustConfirm({ transcription, audit, rules })

      // 7) 证据图：把 bbox 画回 main，主模型看图就能核对每个数值的位置
      let annotationPath = null
      let annotationError = null
      const bboxItems = collectBBoxItems({ transcription, audit })
      if (wantAnnotation && bboxItems.length) {
        try {
          const annotated = await runScript('reproject.py', {
            src: main,
            items: bboxItems,
            out: join(outDir, `${base}-annotated.png`),
            legend: true,
            transform: pre.transform ?? null,
          }, { timeoutMs: 120000 })
          annotationPath = annotated.out ?? null
        } catch (error) {
          annotationPath = null
          annotationError = String(error?.message ?? error)
        }
      }

      // 证据图是「看图核对」的关键：不仅给路径，还要内联成图片块，
      // 否则主模型只能看到一串路径，must_confirm 的价值就丢了一半。
      const extraImages = []
      if (annotationPath) {
        const savedAnnotation = await saveImageRef(ctx, annotationPath)
        if (savedAnnotation.image) {
          extraImages.push({
            image: savedAnnotation.image,
            note: '证据图：框=位置证据（绿=高置信、黄=角度/低置信、橙=无箭头、红=规则报可疑），编号对应右侧图例',
          })
        }
      }

      const { image, note } = await saveImageRef(ctx, main)
      // 第二张图内联在同一次结果里：转正方向像素判不出来时，一眼就能确认
      let extraImage
      let extraImageNote
      if (orientSheet) {
        const savedSheet = await saveImageRef(ctx, orientSheet.path)
        extraImage = savedSheet.image
        extraImageNote = savedSheet.image
          ? '方向候选对照图：文字被判定为竖排（像素判方向对「横排/竖排」可靠，对「转 +90 还是 -90」'
            + '不可靠——两候选统计量只差 9%），故把两个候选都给你。主图用的是第一格（rotate +90）；'
            + '若另一格才是正的，再加 ops:[{"op":"rotate","angle":180}]。'
          : `方向候选对照图未能内联（${savedSheet.note ?? '未知原因'}），请按路径 ${orientSheet.path} 查看。`
      }
      const failedProviders = (transcription?.attempts ?? [])
        .filter((item) => item.status !== 'ok' && item.status !== 'ok_after_repair')
        .map((item) => `${item.provider}=${item.status}`)

      const summary = buildReadSummary({
        mode,
        main,
        pre,
        pieces,
        transcription,
        visionError,
        failedProviders,
        audit,
        auditError,
        mustConfirm,
        ocr,
        ocrMode,
        rules,
        rulesError,
        annotationPath,
        annotationError,
        secondReaderWarning,
      })
      void exec
      return {
        ok: true,
        schema_version: 2,
        main,
        outputs: allOutputs,
        pieces,
        orient_sheet: orientSheet?.path ?? null,
        notes: pre.notes ?? [],
        transform: pre.transform ?? null,
        transcription: transcription ?? null,
        vision_error: visionError ?? null,
        audit:
          audit ??
          (mode === 'audit'
            ? { flags: [], unreadable: [], degraded: true, warning: auditError ?? '审计未返回结果' }
            : {
                flags: [],
                unreadable: [],
                degraded: false,
                skipped: true,
                reason: mode === 'off' ? 'second_reader=off' : 'second_reader=transcribe',
              }),
        rules,
        ocr: ocr ?? { ok: false, skipped: true, items: [], reason: 'ocr=off' },
        must_confirm: mustConfirm,
        annotation_path: annotationPath,
        annotation_error: annotationError,
        image,
        imageNote: note,
        extraImage,
        extraImageNote,
        extraImages,
        summary,
      }
    },
  }))

  // 2) 读题自检：把转写渲染回图，与原图并排
  ctx.tools.register(defineTool({
    name: 'mech_verify_reading',
    description:
      '读题自检（任意学科）：把你的转写渲染成图，与原图并排回传，逐项核对文字、数值、单位、符号、支座/连接/元件、坐标轴。数值有疑问先做这一步再解题。',
    parameters: {
      original: { type: 'string', required: true, description: '原图路径（通常用 mech_read_problem 的 main）' },
      transcription: { type: 'string', required: true, description: '转写文本，公式用 $...$；可分块写 已知/求/图中要素/存疑' },
      out: { type: 'string', description: '对照图路径；缺省 <workspace>/mech-images/compare-<ts>.png' },
      workspace: { type: 'string', description: '工作区根目录（缺省会话目录）' },
      crop_original: { type: 'json', description: '原图裁切 [l,t,r,b]（0–1 归一化）' },
      font_size: { type: 'number', description: '转写面板字号，缺省 22' },
    },
    timeoutMs: 180000,
    output: { schema: { type: 'json' }, render: (_args, value) => contentFrom(value, value.summary) },
    async execute(args, exec) {
      const workspace = workspaceOf(args, ctx, exec)
      const out = args.out
        ? safeOut(workspace, args.out, 'out')
        : join(workspace, 'mech-images', `compare-${stamp()}.png`)
      const spec = {
        original: resolveIn(workspace, args.original),
        transcription: args.transcription,
        out,
      }
      if (args.crop_original) spec.crop_original = args.crop_original
      if (args.font_size) spec.font_size = args.font_size
      const result = await runScript('render_math.py', spec, { timeoutMs: 120000 })
      const { image, note } = await saveImageRef(ctx, result.out ?? out)
      return {
        ok: true,
        path: result.out ?? out,
        renderer: result.renderer ?? null,
        warnings: result.warnings ?? [],
        substitutions: result.substitutions ?? [],
        image,
        imageNote: note,
        summary: [
          `对照图已生成（渲染器 ${result.renderer ?? '未知'}）：${result.out ?? out}`,
          '请逐项核对：题干文字、每个数值与单位、支座类型与位置、载荷方向与大小、截面尺寸。',
          '凡两边读法不一致或低置信的字段，应向学生复述并请其确认后再解题。',
        ].join('\n'),
      }
    },
  }))

  // 3) 数值分析 + 不变量校核
  ctx.tools.register(defineTool({
    name: 'mech_analyze',
    description:
      '力学数值内核：求支座反力与 N/Q/M/T 分布、极值、截面几何性质、最大应力，并做独立校核（ΣF=0、ΣM=0、dM/dx=Q、简支端 M=0、∫σdA=N、∫yσdA=M、量级）。静定才给结果，静不定明确拒绝。绘图把结果交 mech_diagram。' +
      '概念题：spec 给 {"op":"claim_split"|"claim_judge"|"short_rubric",...} 路由 concept 内核（判据来自 assets/knowledge）。' +
      '学科内核：op 写成 "em:<op>"/"dsp:<op>"/"analog:<op>"/"process:<op>"/"digital:<op>"/"ic:<op>"/"hf:<op>" 路由 scripts/<前缀>.py。' +
      (externalSubjectNamespaces().length
        ? `已安装扩展学科命名空间：${externalSubjectNamespaces().join('/')}。`
        : ''),
    parameters: {
      spec: {
        type: 'json',
        required: true,
        description:
          '模型：{kind:"bar|beam|shaft", length, units, supports:[{x,type}], section:{shape,params,E}, stations?, segments?:[{x0,x1,E,I}], ' +
          'loads:[{type:"point_force",x,value,dir}|{type:"distributed",x0,x1,q0,q1,dir}|{type:"point_moment",x,value}|{type:"point_torque",x,value}]}；' +
          '桁架/刚架：{kind:"truss|frame", nodes:[{name,x,y}], members:[{name,a,b,section|EA,EI}], supports:[{node,type}], loads:[{node,Fx,Fy,Mz}], member_udl?:[{member,q}]}；' +
          '超静定走力法（determinate:false, solved_by:"force_method"）；deformation 需 section.E；符号约定见技能 engineering-mechanics。' +
          '概念题：{op:"claim_split",text}|{op:"claim_judge",claim,course}|{op:"short_rubric",question,max_score}；学科内核例 {op:"em:electrostatics",kind:"parallel_plate",q:1e-9,area:0.01,d:1e-3}。',
      },
      detail: {
        type: 'string',
        enum: ['compact', 'full'],
        description: 'compact（缺省）极值+每图≤9 关键点（端点/极值/间断点保留），不内嵌原始 JSON；画图或需要精确曲线时用 full（全量点+完整原始 JSON，旧行为）。',
      },
    },
    timeoutMs: 180000,
    output: {
      schema: { type: 'json' },
      render: (_args, value) => [{ type: 'text', text: value.summary }],
    },
    async execute(args) {
      const full = wantsFull(args)
      // v1.3 P0 学科内核：op 带 em:/dsp:/analog: 前缀时路由到对应脚本（工具数不增）
      const nsOp = String((args.spec ?? {}).op || '').toLowerCase()
      const nsMatch = nsOp.match(/^([a-z][a-z0-9_]*):([a-z0-9_]+)$/)
      const subjectKernel = nsMatch ? resolveSubjectNamespace(nsMatch[1]) : null
      if (nsMatch && subjectKernel) {
        const spec = { ...(args.spec ?? {}), op: nsMatch[2] }
        const python = await resolvePython(subjectKernel.requirements)
        const res = await runScript(subjectKernel.script, spec, {
          timeoutMs: subjectKernel.timeoutMs,
          python,
          scriptPath: subjectKernel.origin === 'external' ? subjectKernel.scriptPath : undefined,
          preferModules: subjectKernel.warmModules?.length ? subjectKernel.warmModules : undefined,
        })
        const checks = (res.checks ?? []).map(
          (check) => `${check.pass ? 'PASS' : 'FAIL'} ${check.name}${check.note ? ` (${check.note})` : ''}`,
        )
        const data = res.data ?? {}
        const kv = Object.entries(data)
          .filter(([key]) => !['note', 'assumptions'].includes(key))
          .map(([key, item]) => `${key}=${typeof item === 'object' ? JSON.stringify(item) : item}`)
        const summary = [
          `op=${nsMatch[1]}:${res.op ?? nsMatch[2]}`,
          kv.join('　'),
          res.warnings?.length ? `警告：${res.warnings.join('；')}` : '',
          checks.length ? checks.join('；') : '',
          data.note ?? '',
          full ? `原始结果 JSON：${JSON.stringify(res)}` : '',
        ].filter(Boolean).join('\n')
        return { ...res, data, summary }
      }
      // v1.2.0 概念题通道：判断题/简答题走 concept.py（工具数不增，仍在 mech_analyze 内路由）
      const conceptOp = String((args.spec ?? {}).op || '').toLowerCase()
      if (['claim_split', 'claim_judge', 'short_rubric'].includes(conceptOp)) {
        const res = await runScript('concept.py', args.spec ?? {}, { timeoutMs: 60000 })
        const d = res.data ?? {}
        let text = ''
        if (conceptOp === 'claim_judge') {
          const anchor = d.anchor ?? {}
          text = `结论：${d.verdict}；依据：${d.matched ? (d.why || '命中知识库易错点') : d.reason}`
            + (anchor.source ? `；出处：${anchor.source}（${anchor.chapter || ''}）` : '；出处：无（库内无此命题）')
        } else if (conceptOp === 'claim_split') {
          text = `原子命题 ${d.count} 条：${(d.atoms ?? []).map((x, i) => `${i + 1}. ${x}`).join('；')}`
        } else {
          text = `评分要点（合计 ${d.total}/${d.max_score}）：`
            + (d.rubric ?? []).map((x) => `${x.item}(${x.score})`).join('；')
        }
        const warnings = (res.warnings ?? []).length ? `提示：${res.warnings.join('；')}` : ''
        const checks = (res.checks ?? []).map((c) => `${c.pass ? 'PASS' : 'FAIL'} ${c.name}`)
        return {
          ...res,
          summary: [text, warnings, checks.length ? `校核：${checks.join(' | ')}` : '',
            full ? `原始结果 JSON：${JSON.stringify(res)}` : ''].filter(Boolean).join('\n'),
        }
      }
      const raw = await runScript('analyze.py', args.spec ?? {}, { timeoutMs: 120000 })
      const result = full ? raw : compactAnalysis(raw)
      const checks = (result.checks ?? []).map(
        (check) => `${check.pass ? 'PASS' : 'FAIL'} ${check.name}${check.note ? ` (${check.note})` : ''}`,
      )
      const reactions = (result.reactions ?? [])
        .map((item) => `${item.type}@x=${item.x}: Rx=${item.Rx ?? 0}, Ry=${item.Ry ?? 0}, M=${item.M ?? 0}`)
        .join('；')
      const summary = [
        `kind=${result.kind} 静定=${result.determinate}`,
        reactions ? `反力：${reactions}` : '',
        result.extrema ? `极值：${extremaText(result.extrema)}` : '',
        result.stresses ? `应力：σmax=${result.stresses.sigma_max} @x=${result.stresses.sigma_max_x}，τmax=${result.stresses.tau_max}` : '',
        result.section ? `截面：A=${result.section.A}, Iy=${result.section.Iy}, W=${result.section.W}, Sy=${result.section.Sy}, Ip=${result.section.Ip}, Wp=${result.section.Wp}` : '',
        result.unsupported?.length ? `未覆盖：${result.unsupported.join('；')}` : '',
        result.warnings?.length ? `提示：${result.warnings.join('；')}` : '',
        full
          ? (checks.length ? `校核：${checks.join(' | ')}` : '')
          : checksDigest(result.checks),
        full ? `原始结果 JSON：${JSON.stringify(raw)}` : '',
      ]
        .filter(Boolean)
        .join('\n')
      return { ...result, summary }
    },
  }))

  // 4) 工程图：力学预设（跑在同一个通用引擎上，不是独立绘图器）
  ctx.tools.register(defineTool({
    name: 'mech_diagram',
    description:
      '画工程力学图并回传图片：轴力/剪力/弯矩/扭矩/应力分布/莫尔圆/挠曲线。preset（旧写法 kind 等价）取 axial|shear|moment|torque|stress|mohr|deflection；' +
      'panels 可把 N/Q/M 共享 x 轴纵向并列（最下图显示 x 刻度）。分段常值用 segments，曲线用 points，应力分布用 dist，平面应力用 sigma_x/sigma_y/tau_xy。' +
      '只呈现你给的数据：反力与极值先用 mech_analyze 算。用 mech_analyze 的曲线画图时先传 detail:"full" 取全量点——compact 每图仅 9 点（端点/极值/间断点保留），折线会偏粗。',
    parameters: {
      spec: {
        type: 'json',
        required: true,
        description:
          '{preset（或 kind）:"axial|shear|moment|torque|stress|mohr|deflection", unit, title, x_label, xlim, ylim, ' +
          'segments:[{x0,x1,value,label}], points:[{x,value}], dist:[{y,sigma}], sigma_x, sigma_y, tau_xy, neutral_axis, ' +
          'type:"linear|parabolic", marks:[{x,value,text}], footnotes:[], panels:[...同结构], width, height, dpi_scale, backend}。' +
          '例 {"preset":"moment","unit":"kN·m","points":[{"x":0,"value":0},{"x":2,"value":10},{"x":4,"value":0}]}。',
      },
      out: { type: 'string', description: 'PNG 路径；缺省 <workspace>/mech-diagrams/<preset>-<ts>.png' },
      workspace: { type: 'string', description: '工作区根目录（缺省会话目录）' },
    },
    timeoutMs: 240000,
    output: { schema: { type: 'json' }, render: (_args, value) => contentFrom(value, value.summary) },
    async execute(args, exec) {
      const workspace = workspaceOf(args, ctx, exec)
      // 深拷贝：translateDiagramKeys 会把 kind 改写为 preset，不能side-effect 改到调用方传进来的对象
      const spec = translateDiagramKeys(JSON.parse(JSON.stringify(args.spec ?? {})))
      const kinds = diagramKinds(spec)
      const kind = kinds[0] ?? 'diagram'
      if (!spec.out) {
        spec.out = args.out
          ? safeOut(workspace, args.out, 'out')
          : join(workspace, 'mech-diagrams', `${kind}-${stamp()}.png`)
      }
      const notes = []
      let python = null
      try {
        python = await resolvePython('matplotlib')
      } catch (error) {
        notes.push(
          `没有找到带 matplotlib 的解释器（${String(error?.message ?? error).slice(0, 160)}），本次走 Pillow 基础后端`,
        )
      }
      if (!python) python = await resolvePython('base')
      const result = await runScript('figure.py', spec, { timeoutMs: 180000, python })
      const { image, note } = await saveImageRef(ctx, result.out)
      // 必须用翻译后的 spec：diagramExtrema 读的是 panel.preset，
      // 传原始 spec（还是 kind）会一个都汇总不到，extrema 恒为 null
      const extrema = diagramExtrema(spec)
      const unit = spec.unit ?? spec.panels?.[0]?.unit ?? ''
      const summary = [
        `已生成 ${(kinds.length ? kinds : [kind]).join('、')} 图（${result.backend} 后端）：${result.out}（${result.width}x${result.height} px，${result.bytes} 字节）`,
        extremaText(extrema, unit) ? `图上数据的极值：${extremaText(extrema, unit)}` : '',
        '说明：这里的极值只描述"你给的数据画出来是什么样"，力学结论请引用 mech_analyze 的 extrema 与 checks。',
        result.unsupported?.length ? `该后端不支持（如实标注）：${result.unsupported.join('；')}` : '',
        result.warnings?.length ? `引擎提示：${result.warnings.join('；')}` : '',
        notes.length ? `提示：${notes.join('；')}` : '',
      ]
        .filter(Boolean)
        .join('\n')
      return {
        ok: true,
        path: result.out,
        backend: result.backend,
        width: result.width,
        height: result.height,
        bytes: result.bytes,
        kinds: kinds.length ? kinds : [kind],
        panels: result.panels ?? 1,
        extrema,
        unsupported: result.unsupported ?? [],
        warnings: [...(result.warnings ?? []), ...notes],
        image,
        imageNote: note,
        summary,
      }
    },
  }))

  // 5) 题目卡片
  ctx.tools.register(defineTool({
    name: 'mech_card',
    description:
      '题目卡片持久化：把图片路径、转写、假设、步骤、答案、校核、存疑存成 JSON，之后按 id 取回（图片被上下文压缩后仍可取）。',
    parameters: {
      action: { type: 'string', required: true, description: 'save | get | list | append' },
      workspace: { type: 'string', description: '工作区根目录（缺省会话目录）' },
      id: { type: 'string', description: '卡片 id（save 可省，按 title 生成）' },
      card: { type: 'json', description: 'save 的字段：{id,title,source_images,transcription,given,find,assumptions,answers,doubts}' },
      field: { type: 'string', description: 'append 的数组字段名：steps / doubts / checks / answers' },
      items: { type: 'json', description: 'append 追加的条目（单个对象或数组）' },
    },
    timeoutMs: 30000,
    output: {
      schema: { type: 'json' },
      render: (_args, value) => [{ type: 'text', text: value.summary }],
    },
    async execute(args, exec) {
      const options = { workspace: workspaceOf(args, ctx, exec) }
      const action = String(args.action ?? '').toLowerCase()
      if (action === 'save') {
        const saved = await saveCard(args.card ?? {}, options)
        return { ok: true, path: saved.path, card: saved.card, summary: `卡片已保存：${saved.path}` }
      }
      if (action === 'get') {
        if (!args.id) throw new Error('get 需要 id')
        const found = await getCard(args.id, options)
        // v3.3.0：旧实现把整张卡 JSON.stringify 进 summary，而 card 字段又完整
        // 返回一遍——实测 20000 字符的卡会双份回传（约 2 倍 token）。summary 只给
        // 人看的摘要，完整内容在 card 字段里。
        {
          const card = found.card ?? {}
          const fieldList = Object.keys(card).filter((k) => !['id', 'created', 'updated'].includes(k))
          const brief = fieldList.map((k) => {
            const v = card[k]
            if (Array.isArray(v)) return `${k}×${v.length}`
            if (v && typeof v === 'object') return `${k}{…}`
            return `${k}=${String(v).slice(0, 40)}`
          }).join('，')
          return {
            ok: true,
            path: found.path,
            card: found.card,
            summary: `卡片 ${args.id}（${found.path}）：${brief || '（空卡）'}`,
          }
        }
      }
      if (action === 'list') {
        const listed = await listCards(options)
        return {
          ok: true,
          dir: listed.dir,
          cards: listed.cards,
          summary: listed.cards.length
            ? `共 ${listed.cards.length} 张卡片（${listed.dir}）：${listed.cards.map((card) => `${card.id}${card.title ? `(${card.title})` : ''}`).join('、')}`
            : `还没有卡片（目录 ${listed.dir}）`,
        }
      }
      if (action === 'append') {
        if (!args.id) throw new Error('append 需要 id')
        if (!args.field) throw new Error('append 需要 field')
        const appended = await appendCard(args.id, args.field, args.items ?? [], options)
        return {
          ok: true,
          path: appended.path,
          card: appended.card,
          summary: `已向 ${args.id} 的 ${args.field} 追加 ${Array.isArray(args.items) ? args.items.length : 1} 条：${appended.path}`,
        }
      }
      throw new Error(`未知 action：${args.action}（可用 save / get / list / append）`)
    },
  }))

  // 6) 通用可视化：学科无关的声明式出图（力学图以外的任何学科图都走这里）
  ctx.tools.register(defineTool({
    name: 'viz_figure',
    description:
      '通用出图（学科无关）：声明式 spec → PNG，引擎负责排版。坐标系 cartesian/logx/logy/loglog/polar；' +
      '系列 line/step/scatter/area/bar/errorbar/quiver/contour/heatmap/surface3d/function/parametric；' +
      '图元 polygon/circle/ellipse/arrow/vline/hline/text/annotate/inset（局部放大镜）；grid 多子图。' +
      '文字支持 mathtext（$...$），中文写在公式外；缺字形进 warnings。图例多时 legend:{ncol:2,size:9}。' +
      'matplotlib 优先，缺则退 Pillow 并如实列 unsupported。' +
      '轴类型：axes[].type=cartesian|logx|logy|loglog|polar，也可写 axes[].yscale/xscale:"log"；' +
      '顶层 xscale/yscale 会作用到所有 axes（axes 里显式写的优先）。未识别的键会在 warnings 里点名。' +
      '也可给 preset 展开学科外观：力学 axial|shear|moment|torque|stress|mohr|deflection；' +
      '电工 bode（num/den 为 s 降幂系数，poles/zeros）|kmap（vars+minterms+groups）|truth_table（inputs+outputs）；' +
      '信号 spectrum（freqs+mags→dB）|polezero（poles/zeros+单位圆）|smith（points 归一化阻抗→Γ）|timing（signals+regions）。' +
      'check=true 出图后自动视觉评审。',
    parameters: {
      spec: {
        type: 'json',
        required: true,
        description:
          '{out?,title?,subtitle?,note?:[],width?,height?,dpi_scale?,backend?:"auto|matplotlib|pillow",grid?:{rows,cols},' +
          'axes:[{slot?:[r,c],type?,xlim?,ylim?,xlabel?,ylabel?,title?,grid?,legend?,legend_ncol?,legend_size?,legend_loc?,legend_framealpha?,aspect?:"equal",xticks?,yticks?,unit?,series:[...]}]}。' +
          'series:{kind,label?,color?,alpha?,style?}——line/step/scatter/area 用 x,y；bar 加 bar_width；errorbar 加 yerr；quiver 用 x,y,u,v；' +
          'contour/heatmap/surface3d 用 x,y,z（contour 加 levels,cmap,filled；surface3d 加 view）；' +
          'function 用 expr,xrange；parametric 用 fx,fy,trange；polygon 用 xy；circle/ellipse 用 center+r 或 width,height；' +
          'arrow 用 xy,xytext；annotate 用 xy,text,xytext；vline/hline 用 x 或 y；inset 用 box=[x0,x1,y0,y1],series[]。' +
          'style:"-"/"--" 或 {linestyle,color,marker}。字体 math_fontset?:dejavusans|dejavuserif|cm|stix|stixsans，font_family?，font_fallback?:false，latex?:true|false|"auto"。',
      },
      out: { type: 'string', description: '输出路径；缺省 <workspace>/figures/figure-<ts>.png（.svg/.pdf 仅 matplotlib）' },
      backend: { type: 'string', description: 'auto | matplotlib | pillow（缺省 auto）' },
      python: { type: 'string', description: '显式解释器路径（缺省自动探测）' },
      check: { type: 'boolean', description: '出图后自动调视觉模型质检，结论一并返回' },
      qa_provider: { type: 'string', description: '质检引擎：zhipu-glm/deepseek/siliconflow/sensenova/gemini（缺省故障转移）' },
      workspace: { type: 'string', description: '工作区根目录（缺省会话目录）' },
    },
    timeoutMs: 300000,
    output: { schema: { type: 'json' }, render: (_args, value) => contentFrom(value, value.summary) },
    async execute(args, exec) {
      const workspace = workspaceOf(args, ctx, exec)
      const spec = { ...(args.spec ?? {}) }
      if (!spec.out) {
        spec.out = args.out
          ? safeOut(workspace, args.out, 'out')
          : join(workspace, 'figures', `figure-${stamp()}.png`)
      }
      const requested = String(args.backend ?? spec.backend ?? 'auto')
      const notes = []
      let python = args.python ? resolveIn(workspace, args.python) : null
      if (!python && requested !== 'pillow') {
        try {
          python = await resolvePython('matplotlib')
        } catch (error) {
          notes.push(
            `没有找到带 matplotlib 的解释器（${String(error?.message ?? error).slice(0, 200)}），本次走 Pillow 基础后端`,
          )
        }
      }
      if (!python) python = await resolvePython('base')
      const result = await runScript('figure.py', spec, { timeoutMs: 240000, python })
      if (requested !== 'auto' && result.backend !== requested) {
        notes.push(`请求后端 ${requested}，实际后端 ${result.backend}`)
      }
      const { image, note } = await saveImageRef(ctx, result.out)
      let review = null
      let reviewError = null
      if (args.check) {
        try {
          review = await visionReview(result.out, { provider: args.qa_provider })
        } catch (error) {
          reviewError = String(error?.message ?? error)
        }
      }
      const summary = [
        `已出图（${result.backend} 后端）：${result.out}（${result.width}x${result.height} px，${result.bytes} 字节）`,
        `系列：${(result.kinds ?? []).join('、') || '无'}；子图 ${result.panels ?? 1} 个`,
        result.unsupported?.length
          ? `该后端不支持（如实标注，未静默降级）：${result.unsupported.join('；')}`
          : '',
        result.warnings?.length ? `引擎提示：${result.warnings.join('；')}` : '',
        notes.length ? `提示：${notes.join('；')}` : '',
        review
          ? `视觉评审：${review.verdict}（${review.provider ?? '未知引擎'}）\n${review.text}`
          : reviewError
            ? `视觉评审不可用：${reviewError}`
            : '',
      ]
        .filter(Boolean)
        .join('\n')
      return {
        ok: true,
        path: result.out,
        backend: result.backend,
        width: result.width,
        height: result.height,
        bytes: result.bytes,
        kinds: result.kinds ?? [],
        panels: result.panels ?? 1,
        unsupported: result.unsupported ?? [],
        warnings: [...(result.warnings ?? []), ...notes],
        review,
        review_error: reviewError,
        image,
        imageNote: note,
        summary,
      }
    },
  }))

  // 7) 独立视觉评审：我看不见图时的代看通道（也用于读题图与结构化证据）
  ctx.tools.register(defineTool({
    name: 'viz_check',
    description:
      '独立视觉评审：把图交给视觉模型，按固定清单返回 verdict(PASS/FAIL)、文字是否完整无乱码、有无压图/重叠/越界/裁切、图形是否自洽、最影响可读性的问题。用于出图自检，也可给 prompt 读题图。',
    parameters: {
      image: { type: 'string', required: true, description: '待检查图片路径（相对工作区或绝对）' },
      prompt: { type: 'string', description: '自定义提问（需自行要求只输出 JSON）；缺省用内置清单' },
      provider: { type: 'string', description: '视觉引擎：zhipu-glm/deepseek/siliconflow/sensenova/gemini' },
      workspace: { type: 'string', description: '工作区根目录（缺省会话目录）' },
    },
    timeoutMs: 300000,
    output: {
      schema: { type: 'json' },
      render: (_args, value) => [{ type: 'text', text: value.summary }],
    },
    async execute(args, exec) {
      const workspace = workspaceOf(args, ctx, exec)
      const path = resolveIn(workspace, args.image)
      if (!existsSync(path)) throw new Error(`图片不存在：${path}`)
      const review = await visionReview(path, { provider: args.provider, prompt: args.prompt })
      const summary = [
        `视觉评审（${review.provider ?? '未知引擎'}${review.model ? ` / ${review.model}` : ''}）：${review.verdict}`,
        review.parsed ? '' : '（引擎未按 JSON 返回，以下为原文）',
        review.text,
      ]
        .filter(Boolean)
        .join('\n')
      return {
        ok: true,
        path,
        verdict: review.verdict,
        provider: review.provider,
        model: review.model,
        parsed: review.parsed,
        evidence: review.evidence,
        raw: review.raw,
        attempts: review.attempts,
        summary,
      }
    },
  }))

  // 8) 原图标注：在学生的原图上圈重点、画箭头、加尺寸线、局部放大
  ctx.tools.register(defineTool({
    name: 'viz_annotate',
    description:
      '在原图上做讲解标注并回传图片：0–1 归一化坐标（左上原点，x 右 y 下；px:true 用像素）的 box/highlight/circle/ellipse/arrow/line/dimension/text，' +
      '以及 zoom 局部放大与 grid 坐标网格；另有 crop/invert/grayscale。只画不做物理判断；可先出 grid 图定位再精确标注。' +
      '底图长边超过 max_side（默认 6000）会等比缩小并在 warnings 里说明；要保留原分辨率请显式提高 max_side。',
    parameters: {
      src: { type: 'string', required: true, description: '原图路径（绝对，或相对 workspace）' },
      ops: {
        type: 'json',
        description:
          '标注操作数组，按顺序作用在当前底图上。op：crop、box(box,label)、highlight、circle、ellipse、arrow(from,to,label)、' +
          'line、dimension(from,to,text,offset)、text、zoom(box,factor,at)、grid(cols,rows)、invert、grayscale。' +
          'crop 之后坐标相对新底图；zoom 的 at 用 tl/tr/bl/br 或 [x,y]。',
      },
      out: { type: 'string', description: '输出 PNG；缺省 <workspace>/mech-images/annotated-<ts>.png' },
      note: { type: 'json', description: '底部说明文字数组（最多 4 行）' },
      workspace: { type: 'string', description: '工作区根目录（缺省会话目录）' },
    },
    timeoutMs: 180000,
    output: { schema: { type: 'json' }, render: (_args, value) => contentFrom(value, value.summary) },
    async execute(args, exec) {
      const workspace = workspaceOf(args, ctx, exec)
      if (!args.src || typeof args.src !== 'string') {
        throw new Error('viz_annotate 需要 src（原图路径，绝对路径或相对 workspace）')
      }
      const out = args.out
        ? safeOut(workspace, args.out, 'out')
        : join(workspace, 'mech-images', `annotated-${stamp()}.png`)
      const spec = {
        src: resolveIn(workspace, args.src),
        out,
        ops: args.ops ?? [],
      }
      if (args.note) spec.note = args.note
      const result = await runScript('annotate.py', spec, { timeoutMs: 120000 })
      const { image, note } = await saveImageRef(ctx, result.out ?? out)
      const summary = [
        `已在原图上标注：${result.out ?? out}（${result.width}x${result.height} px，${result.bytes} 字节）`,
        `用到：${(result.kinds ?? []).join('、') || '无'}`,
        (result.notes ?? []).length ? `说明：${result.notes.join('；')}` : '',
        (result.warnings ?? []).length ? `提示：${result.warnings.join('；')}` : '',
        (result.notes ?? []).some((item) => String(item).startsWith('grid'))
          ? '这是坐标网格图：读出路标刻度后，再用精确 0–1 坐标重新调用本工具做正式标注。'
          : '',
      ].filter(Boolean).join('\n')
      return {
        ok: true,
        path: result.out ?? out,
        width: result.width,
        height: result.height,
        bytes: result.bytes,
        kinds: result.kinds ?? [],
        notes: result.notes ?? [],
        warnings: result.warnings ?? [],
        image,
        imageNote: note,
        summary,
      }
    },
  }))

  // 9.5) 电路原理图渲染内核（M2.5：schematic.py，schemdraw vendored 于 .pylibs）
  ctx.tools.register(defineTool({
    name: 'viz_schematic',
    description:
      '画电路原理图（教材级符号，PNG + SVG）：JSON 网表（与 ee_analyze op=mna 的 elements 同一套写法）→ 标准原理图。' +
      '元件 R/C/L/D/V/VAC/I/Q/M/U。自动布局/布线/标签：spec.engine="schc"（推荐；模电/数电全类型无需 nodes，' +
      '单级 NPN 共射固定/分压偏置自动套教材模板）；默认 TikZ 出版通道，无 TeX 或快速出图传 render_backend:"svg"（直接输出 SVG + 300dpi PNG，附 ERC/DRC/可读性自检）。' +
      '传统通道：不传 engine 时单环自动矩形布局，多支路给 nodes；backend auto/mpl/circuitikz 规则不变；' +
      '计算联动 ee_result/annotate 的节点电压与支路电流红色标注走 backend:"mpl"；engine:"schc-compat" 仅作旧回退。' +
      '悬空/不连通/未知元件/重名/值非法给可读中文错误。',
    parameters: {
      spec: {
        type: 'json',
        required: true,
        description:
          '{"netlist":[...], "ground"?, "annotate"?/ee_result?, "nodes"?, "wires"?, "title"?, "font_family"?, ' +
          '"engine"?:"schc"|"schc-compat", "render_backend"?:"svg"}。' +
          'netlist 每项：{"type":"R","name":"R1","nodes":["n1","n2"],"value":1000}；value 可写数字或 "1k"/"4.7u"。' +
          '方向：V 正极 nodes[0]；I nodes[0]→nodes[1]；D nodes[0]=阳极；Q nodes=[C,B,E]（polarity:"pnp" 或 name 含 pnp）；' +
          'M nodes=[D,G,S]（polarity:"pmos"）；U nodes=[in1(−),in2(+),out]。' +
          'engine:"schc" 自动排版并支持 open_ports/port_names；传统单环自动矩形布局，其余需给 nodes:{节点:[x,y]}（1 格≈一个元件长度）；' +
          'Q/M/U 可给 "at":[x,y]，2 端口可给 "via":[x,y] 定 L 形拐点，wires:[{from,to}] 画地轨/母线。' +
          'open_ports:true 放行开路端口；电压>1000V 或电流>100A 触发量级哨兵。',
      },
      out: { type: 'string', description: '输出路径；缺省 <workspace>/figures/schematic-<ts>.png（同名 .svg 一并生成）' },
      python: { type: 'string', description: '显式解释器路径（缺省自动探测；无 Pillow 降级路径）' },
      workspace: { type: 'string', description: '工作区根目录（缺省会话目录）' },
    },
    timeoutMs: 300000,
    output: { schema: { type: 'json' }, render: (_args, value) => contentFrom(value, value.summary) },
    async execute(args, exec) {
      const workspace = workspaceOf(args, ctx, exec)
      const spec = { ...(args.spec ?? {}) }
      if (!spec.out) {
        spec.out = args.out
          ? safeOut(workspace, args.out, 'out')
          : join(workspace, 'figures', `schematic-${stamp()}.png`)
      }
      let python = null
      if (args.python) {
        python = resolveIn(workspace, args.python)
      } else {
        try {
          python = await resolvePython('matplotlib')
        } catch (error) {
          throw new Error(
            `viz_schematic 需要带 matplotlib 的解释器（${String(error?.message ?? error).slice(0, 200)}）；` +
            '电路图没有 Pillow 降级路径，请先跑 node tools/doctor.mjs 检查出图环境')
        }
      }
      const result = await runScript('schematic.py', spec, { timeoutMs: 240000, python })
      const { image, note } = await saveImageRef(ctx, result.out)
      const checks = (result.checks ?? []).map(
        (check) => `${check.pass ? 'PASS' : 'FAIL'} ${check.name}${check.note ? ` (${check.note})` : ''}`,
      )
      const data = result.data ?? {}
      // Z1-B：降级必须大声——backend_fallback 出现时给一行显眼提示
      const fallback = result.backend_fallback ?? null
      const backendLine = fallback
        ? `图已出（${fallback.actual} 后端）：注意：TikZ 通道不可用（${fallback.reason}），` +
          `当前为简化版渲染，标注可能重叠${(fallback.missing ?? []).length ? `；缺件：${fallback.missing.join('、')}` : ''}`
        : `后端 ${result.backend}${result.page_cm ? `（页面 ${result.page_cm.w}x${result.page_cm.h} cm）` : ''}`
      const nativeDesign = result.design ?? null
      const nativeReport = result.report ?? null
      const nativeLine = nativeDesign
        ? `原生编译 ${result.engine ?? 'schc'}：${nativeDesign.components} 元件 / ${nativeDesign.nets} 网络 / ${nativeDesign.ports} 端口` +
          `（${(result.kinds ?? []).join('、') || '无元件'}）`
        : `布局 ${data.layout ?? '?'}；元件 ${data.elements ?? 0} 个（${(result.kinds ?? []).join('、')}）；` +
          `地节点 ${data.ground ?? '（无）'}`
      const nativeReportLine = nativeReport
        ? (() => {
            const ercErrors = nativeReport.erc?.errors?.length ?? 0
            const ercWarnings = nativeReport.erc?.warnings?.length ?? 0
            const drcErrors = nativeReport.drc?.errors?.length ?? 0
            const drcWarnings = nativeReport.drc?.warnings?.length ?? 0
            const warnCount = ercWarnings + drcWarnings
            const ruleCounts = (list) => {
              const counts = new Map()
              for (const item of list) {
                const rule = item?.rule ?? '?'
                counts.set(rule, (counts.get(rule) ?? 0) + 1)
              }
              return [...counts.entries()].map(([rule, n]) => (n > 1 ? `${rule}×${n}` : rule)).join('、')
            }
            // 告警必须与错误一起出现在自检行里：旧版只报 errors，悬空器件
            // （ERC-015 warning）或网格告警（DRC-010 warning）时仍显示 "ERC 0 / DRC 0"。
            const ercE = nativeReport.erc?.errors ?? []
            const drcE = nativeReport.drc?.errors ?? []
            const ercW = nativeReport.erc?.warnings ?? []
            const drcW = nativeReport.drc?.warnings ?? []
            const head = `原生自检：ERC ${ercErrors} 错误` +
              (ercErrors ? `（${ruleCounts(ercE)}）` : '') +
              ` / ${ercWarnings} 警告` +
              (ercWarnings ? `（${ruleCounts(ercW)}）` : '') +
              `；DRC ${drcErrors} 错误` +
              (drcErrors ? `（${ruleCounts(drcE)}）` : '') +
              ` / ${drcWarnings} 警告` +
              (drcWarnings ? `（${ruleCounts(drcW)}）` : '')
            // 硬伤一票否决：有 ERC/DRC 错误时卷面分记 0，同时给出原始加权分。
            const cb = nativeReport.cost_breakdown ?? {}
            const hardNote = cb.hard_fail
              ? `（硬伤一票否决：${(cb.hard_fail_rules ?? []).join('、') || 'ERC/DRC 错误'}；加权原始分 ${cb.raw_score ?? '?'}）`
              : ''
            const scoreLine = `卷面分 ${nativeReport.exam_score ?? '?'}${hardNote}`
            const readLine = `可读性 ${nativeReport.readability?.score ?? '?'}（重叠 ${nativeReport.readability?.label_overlap ?? 0}、` +
              `压线 ${nativeReport.readability?.label_on_wire ?? 0}、交叉 ${nativeReport.readability?.crossings ?? 0}）`
            const notes = [...ercE, ...drcE, ...ercW, ...drcW]
            const detail = notes.length
              ? `（前 ${Math.min(notes.length, 4)} 条：${notes
                  .slice(0, 4)
                  .map((item) => `[${item?.rule ?? '?'}] ${item?.message ?? ''}`.trim())
                  .join('；')}${notes.length > 4 ? ' …' : ''}）`
              : ''
            return `${head}；${scoreLine}；${readLine}${detail}`
          })()
        : ''
      const nativeReportWarnings = nativeReport
        ? [...(nativeReport.erc?.warnings ?? []), ...(nativeReport.drc?.warnings ?? [])]
            .map((item) => `[${item?.rule ?? '?'}] ${item?.message ?? ''}`.trim())
        : []
      const summary = [
        `已出图：${result.out}（${result.width}x${result.height} px，${result.bytes} 字节；SVG：${result.svg}）`,
        backendLine,
        result.backend_note
          ? `通道定性：${result.backend_note}`
          : '',
        nativeLine,
        nativeReportLine,
        data.annotated_voltages || data.annotated_currents
          ? `MNA 红色标注：节点电压 ${data.annotated_voltages} 处、元件电流 ${data.annotated_currents} 处`
          : (fallback || nativeDesign
              ? ''
              : '未做 MNA 标注（要联动就把 ee_analyze 返回原样传给 ee_result）'),
        checks.length ? `验算：${checks.join('；')}` : '',
        result.warnings?.length ? `提示：${result.warnings.join('；')}` : '',
      ].filter(Boolean).join('\n')
      return {
        ok: true,
        path: result.out,
        svg: result.svg,
        backend: result.backend,
        engine: result.engine ?? null,
        backend_note: result.backend_note ?? null,
        backend_fallback: fallback ?? undefined,
        page_cm: result.page_cm ?? undefined,
        cell_cm: result.cell_cm ?? undefined,
        width: result.width,
        height: result.height,
        bytes: result.bytes,
        kinds: result.kinds ?? [],
        design: nativeDesign ?? undefined,
        report: nativeReport ?? undefined,
        data,
        checks: result.checks ?? [],
        warnings: [...(result.warnings ?? []), ...nativeReportWarnings],
        image,
        imageNote: note,
        summary,
      }
    },
  }))

  // 10) 电工电子求解内核：DC 电路 MNA / BJT 工作点 / 滤波器设计 / 整流稳压 / Buck / 555
  ctx.tools.register(defineTool({
    name: 'ee_analyze',
    description:
      '电工电子确定性求解内核（公式引擎+独立复核）。op 及参数名：' +
      'mna(elements:[{type,name,nodes,value}],ground)、bjt(kind,config,vcc,r1,r2,rc,re,beta)、' +
      'filter(topology,fc,q,c2)、rectifier(type,v_rms,f_mains,c,i_load)、buck(vin,vout,fs,l,c,r_load)、' +
      'osc555(ra,rb,c)、mna_ac(elements,freq)、two_port(form,p,abcd2,zl_ohm)、coupled、three_phase、' +
      'regulator(vin_v,vout_v,i_load_a)、power_amp(class,vcc_v,rl_ohm)、opamp_nonideal。' +
      '返回 checks 与 warnings；二极管等非线性元件用 solve_math 处理。',
    parameters: {
      spec: {
        type: 'json',
        required: true,
        description:
          '{"op":"<op>",…}。例：' +
          '{"op":"mna","elements":[{"type":"R","name":"R1","nodes":["1","2"],"value":1000},{"type":"V","name":"V1","nodes":["1","0"],"value":5}],"ground":"0"}；' +
          '{"op":"bjt","kind":"npn","config":"divider","vcc":12,"r1":10000,"r2":2200,"rc":1000,"re":470,"beta":150}。' +
          '其余 op 参数名见 description；filter 的 num/den 可直接喂 viz_figure preset=bode。',
      },
    },
    timeoutMs: 120000,
    output: {
      schema: { type: 'json' },
      render: (_args, value) => [{ type: 'text', text: value.summary }],
    },
    async execute(args) {
      const spec = args.spec ?? {}
      const python = await resolvePython('numpy')
      const result = await runScript('ee.py', spec, { timeoutMs: 60000, python })
      const checks = (result.checks ?? []).map(
        (check) => `${check.pass ? 'PASS' : 'FAIL'} ${check.name}${check.note ? ` (${check.note})` : ''}`,
      )
      const data = result.data ?? {}
      const kv = Object.entries(data)
        .filter(([key]) => !['bode_hint', 'note', 'verification', 'num_desc', 'den_desc'].includes(key))
        .map(([key, item]) => `${key}=${typeof item === 'object' ? JSON.stringify(item) : item}`)
      const summary = [
        `op=${result.op ?? spec.op}`,
        kv.join('　'),
        result.warnings?.length ? `警告：${result.warnings.join('；')}` : '',
        checks.length ? checks.join('；') : '',
        data.bode_hint ?? '',
      ].filter(Boolean).join('\n')
      return { ...result, data, summary }
    },
  }))

  // 8.5) 微电子器件与工艺内核（M2：semi.py）
  ctx.tools.register(defineTool({
    name: 'semi_analyze',
    description:
      '微电子器件与工艺确定性求解内核（材料常数内置）。op：' +
      'semiconductor、pn_junction、mos_cap、ionization、resistivity、schottky、band、surface_diffusion、knowledge_lookup、oxidation、diffusion、implant、litho、mos_op、current_mirror、diff_pair、opamp、' +
      'logic_effort、power、mos_iv、bjt_iv、diode_iv、sta、elmore、transistor_sizing、noise、mismatch、ff_timing、fsm、' +
      'fermi_dirac、hall、srh、heterojunction、quantum_well、absorption、ft_fmax、breakdown、tempco、' +
      'etch、cvd、cmp、thermal_budget、yield、fsm_minimize、gate_sim、counter、' +
      'opamp_design、noise_breakdown、cmrr_psrr、output_swing、sta_multi、parasitic、power_breakdown、clock_tree、' +
      'conductivity、diffusion_current、lifetime、fermi_temperature、gummel、early_voltage、clm、dibl、mos_cv。' +
      '例 {op:"mos_op",kn:2e-4,lambda:0,vds:3,vgs:1.5,vth:1,wl:10}；其余 op 参数名见 scripts/semi.py 的 OP_PARAMS，完整示例见 scripts/op_examples.json。返回 checks 与 warnings。',
    parameters: {
      spec: {
        type: 'json',
        required: true,
        description:
          '{"op":"<op>",…}。例：{"op":"semiconductor","material":"Si","T":300,"nd":1e15}（na/nd 至少一个，cm^-3）；' +
          '{"op":"pn_junction","na":1e17,"nd":1e16,"vr":5}。' +
          '各 op 参数见 scripts/semi.py 的 OP_PARAMS；缺参/错值给可读中文错误。',
      },
    },
    timeoutMs: 120000,
    output: {
      schema: { type: 'json' },
      render: (_args, value) => [{ type: 'text', text: value.summary }],
    },
    async execute(args) {
      const spec = args.spec ?? {}
      const python = await resolvePython('numpy')
      const result = await runScript('semi.py', spec, { timeoutMs: 60000, python })
      const checks = (result.checks ?? []).map(
        (check) => `${check.pass ? 'PASS' : 'FAIL'} ${check.name}${check.note ? ` (${check.note})` : ''}`,
      )
      const data = result.data ?? {}
      const kv = Object.entries(data)
        .filter(([key]) => !['note', 'assumptions'].includes(key))
        .map(([key, item]) => `${key}=${typeof item === 'object' ? JSON.stringify(item) : item}`)
      const summary = [
        `op=${result.op ?? spec.op}`,
        kv.join('　'),
        result.warnings?.length ? `警告：${result.warnings.join('；')}` : '',
        checks.length ? checks.join('；') : '',
        data.assumptions ? `假设：${data.assumptions}` : '',
        data.note ?? '',
      ].filter(Boolean).join('\n')
      return { ...result, data, summary }
    },
  }))

  // 8.6) 信号与系统 / DSP 内核（M3：signal.py）
  ctx.tools.register(defineTool({
    name: 'signal_analyze',
    description:
      '信号与系统 / DSP 确定性求解内核（公式引擎+独立复核）。op：' +
      'fourier_series、fourier_transform、ztransform、iztransform、convolution、sampling、dft、' +
      'filter_design（mode=fir|iir|active，type=cheby1|cheby2|ellip，method=remez）、' +
      'statespace、window_analysis、sysresp、sys_interconnect、multirate、psd_welch、lms。' +
      'dft 的 magnitude 可直接喂 viz_figure preset=spectrum。' +
      '例 {op:"dft",x:[1,2,3,4]}；其余 op 参数名见 scripts/signal.py 的 OP_PARAMS，完整示例见 scripts/op_examples.json。返回 checks 与 warnings。',
    parameters: {
      spec: {
        type: 'json',
        required: true,
        description:
          '{"op":"<op>",…}。例：{"op":"fourier_series","expr":"sign(sin(t))","T":6.2832,"n":7}；' +
          '{"op":"dft","x":[1,2,3,4]}；{"op":"filter_design","mode":"fir","fs":8000,"fc":2000,"n_taps":31}。' +
          '表达式用受限数学语法（sin/cos/exp/abs/sign/pi…）；fs/fc/T 单位 Hz/秒；各 op 参数见 scripts/signal.py 的 OP_PARAMS。',
      },
    },
    timeoutMs: 120000,
    output: {
      schema: { type: 'json' },
      render: (_args, value) => [{ type: 'text', text: value.summary }],
    },
    async execute(args) {
      const spec = args.spec ?? {}
      const python = await resolvePython('numpy')
      const result = await runScript('signal.py', spec, { timeoutMs: 120000, python })
      const checks = (result.checks ?? []).map(
        (check) => `${check.pass ? 'PASS' : 'FAIL'} ${check.name}${check.note ? ` (${check.note})` : ''}`,
      )
      const data = result.data ?? {}
      const kv = Object.entries(data)
        .filter(([key]) => !['note', 'spectrum_abs', 'spectrum_w', 'h'].includes(key))
        .map(([key, item]) => `${key}=${typeof item === 'object' ? JSON.stringify(item) : item}`)
      const summary = [
        `op=${result.op ?? spec.op}`,
        kv.join('　'),
        result.warnings?.length ? `警告：${result.warnings.join('；')}` : '',
        checks.length ? checks.join('；') : '',
        data.note ?? '',
      ].filter(Boolean).join('\n')
      return { ...result, data, summary }
    },
  }))

  // 8.7) 高频 / 电磁内核（M3：rf.py）
  ctx.tools.register(defineTool({
    name: 'rf_analyze',
    description:
      '高频电子线路 / 电磁场确定性求解内核（公式引擎+独立复核，常数用 CODATA-2018 库）。op：' +
      'resonator、matching、transmission_line、plane_wave、waveguide、antenna、microstrip、fresnel、' +
      'yparams、mixer、phasenoise、stability、fresnel_multilayer、waveguide_mode、polarization、array_factor、' +
      'lna_nfmatch、iip3、vco_tuning、pa_loadline、onchip_inductor、quarter_wave、smith_chart、' +
      'normal_incidence、directional_coupler、circulator、magic_tee、wilkinson。' +
      '复数阻抗写 "50+25j" 或 {"re":..,"im":..}。' +
      '例 {op:"resonator",kind:"series",L:1e-6,C:1e-12,R:1}；其余 op 参数名见 scripts/rf.py 的 OP_PARAMS，完整示例见 scripts/op_examples.json。返回 checks 与 warnings。',
    parameters: {
      spec: {
        type: 'json',
        required: true,
        description:
          '{"op":"<op>",…}。例：{"op":"resonator","kind":"series","L":100e-6,"C":100e-12,"R":10}；' +
          '{"op":"transmission_line","z0":50,"zl":"100","f":1e9,"length":0.0749}。' +
          '单位：L 亨利、C 法拉、R/Z0 欧姆、f Hz、length/尺寸 米、sigma S/m。各 op 参数见 scripts/rf.py 的 OP_PARAMS。',
      },
    },
    timeoutMs: 120000,
    output: {
      schema: { type: 'json' },
      render: (_args, value) => [{ type: 'text', text: value.summary }],
    },
    async execute(args) {
      const spec = args.spec ?? {}
      const python = await resolvePython('numpy')
      const result = await runScript('rf.py', spec, { timeoutMs: 120000, python })
      const checks = (result.checks ?? []).map(
        (check) => `${check.pass ? 'PASS' : 'FAIL'} ${check.name}${check.note ? ` (${check.note})` : ''}`,
      )
      const data = result.data ?? {}
      const kv = Object.entries(data)
        .filter(([key]) => !['note'].includes(key))
        .map(([key, item]) => `${key}=${typeof item === 'object' ? JSON.stringify(item) : item}`)
      const summary = [
        `op=${result.op ?? spec.op}`,
        kv.join('　'),
        result.warnings?.length ? `警告：${result.warnings.join('；')}` : '',
        checks.length ? checks.join('；') : '',
        data.note ?? '',
      ].filter(Boolean).join('\n')
      return { ...result, data, summary }
    },
  }))

  // 8.8) 通信原理内核（M4-1：comm.py）
  ctx.tools.register(defineTool({
    name: 'comm_analyze',
    description:
      '通信原理确定性求解内核。op：modulation（AM/FM/PM）、digital_mod（BASK/BFSK/BPSK/QPSK/16QAM 星座点、d_min、理论误码率）、' +
      'pcm、channel_coding（汉明(7,4)/CRC/卷积(2,1,3)）、matched_filter、channel_model（AWGN/瑞利 BER）、' +
      'link_budget（Friis、接收功率、噪声底、灵敏度）。' +
      '例 {op:"digital_mod",scheme:"bpsk",eb_n0_db:10}；其余 op 参数名见 scripts/comm.py 的 OP_PARAMS，完整示例见 scripts/op_examples.json。返回 checks 与 warnings。',
    parameters: {
      spec: {
        type: 'json',
        required: true,
        description:
          '{"op":"<op>",…}。例：{"op":"digital_mod","scheme":"bpsk","eb_n0_db":10}；' +
          '{"op":"link_budget","pt_dbm":0,"gt_dbi":0,"gr_dbi":0,"f_mhz":2400,"d_km":0.1}。' +
          '各 op 参数见 scripts/comm.py 的 OP_PARAMS。',
      },
    },
    timeoutMs: 120000,
    output: {
      schema: { type: 'json' },
      render: (_args, value) => [{ type: 'text', text: value.summary }],
    },
    async execute(args) {
      const spec = args.spec ?? {}
      const python = await resolvePython('numpy')
      const result = await runScript('comm.py', spec, { timeoutMs: 60000, python })
      const checks = (result.checks ?? []).map(
        (check) => `${check.pass ? 'PASS' : 'FAIL'} ${check.name}${check.note ? ` (${check.note})` : ''}`,
      )
      const data = result.data ?? {}
      const kv = Object.entries(data)
        .filter(([key]) => !['note', 'assumptions'].includes(key))
        .map(([key, item]) => `${key}=${typeof item === 'object' ? JSON.stringify(item) : item}`)
      const summary = [
        `op=${result.op ?? spec.op}`,
        kv.join('　'),
        result.warnings?.length ? `警告：${result.warnings.join('；')}` : '',
        checks.length ? checks.join('；') : '',
        data.note ?? '',
      ].filter(Boolean).join('\n')
      return { ...result, data, summary }
    },
  }))

  // 8.9) 单片机和嵌入式内核（M4-2：mcu.py）
  ctx.tools.register(defineTool({
    name: 'mcu_analyze',
    description:
      '单片机/嵌入式确定性求解内核（ATmega328P/STM32/8051 通用口径）。op：' +
      'uart_baud、timer_config、adc_spec、pwm_config、i2c_timing、spi_mode、gpio_current、power_budget、' +
      'interrupt、watchdog、lowpower、memory_map、capture_compare、adc_impedance。' +
      '例 {op:"uart_baud",f_osc_hz:16000000,baud:9600}；其余 op 参数名见 scripts/mcu.py 的 OP_PARAMS，完整示例见 scripts/op_examples.json。返回 checks 与 warnings。',
    parameters: {
      spec: {
        type: 'json',
        required: true,
        description:
          '{"op":"<op>",…}。例：{"op":"uart_baud","f_osc_hz":16000000,"baud":9600}；' +
          '{"op":"power_budget","modes":[{"name":"run","current_ma":20,"time_ms":10},{"name":"sleep","current_ua":5,"time_ms":4990}],"battery_mah":2000}。' +
          '各 op 参数见 scripts/mcu.py 的 OP_PARAMS。',
      },
    },
    timeoutMs: 120000,
    output: {
      schema: { type: 'json' },
      render: (_args, value) => [{ type: 'text', text: value.summary }],
    },
    async execute(args) {
      const spec = args.spec ?? {}
      const python = await resolvePython('numpy')
      const result = await runScript('mcu.py', spec, { timeoutMs: 60000, python })
      const checks = (result.checks ?? []).map(
        (check) => `${check.pass ? 'PASS' : 'FAIL'} ${check.name}${check.note ? ` (${check.note})` : ''}`,
      )
      const data = result.data ?? {}
      const kv = Object.entries(data)
        .filter(([key]) => !['note', 'assumptions'].includes(key))
        .map(([key, item]) => `${key}=${typeof item === 'object' ? JSON.stringify(item) : item}`)
      const summary = [
        `op=${result.op ?? spec.op}`,
        kv.join('　'),
        result.warnings?.length ? `警告：${result.warnings.join('；')}` : '',
        checks.length ? checks.join('；') : '',
        data.note ?? '',
      ].filter(Boolean).join('\n')
      return { ...result, data, summary }
    },
  }))

  // 9) 通用求解内核：学科无关的符号/数值求解 + 独立验算
  ctx.tools.register(defineTool({
    name: 'solve_math',
    description:
      '通用求解内核（学科无关）：方程、表达式、微分方程、矩阵的确定性求解与独立验算。' +
      'op：solve、simplify、expand、factor、together、apart、laplace、ilaplace、logic（数电组合逻辑：minterms/expr → 最简 SOP/POS）、' +
      'diff、integrate、limit、series、dsolve、matrix（det/inverse/eigen/rank/rref/transpose/solve/power）、' +
      'evaluate、roots、optimize、fit、table（数值表，可直接喂 viz_figure）、probe；' +
      'v3.3.4 纯数补足：decompose（svd/qr/lu/cond/norm/pinv/solve_lstsq）、' +
      'dist（binomial/poisson/normal/exponential/uniform × pdf/cdf/mean/var/std/quantile/sample）、' +
      'markov（stationary/step/absorb）、rk4（数值 ODE）。' +
      '返回精确解、LaTeX、数值近似与独立复核残差。有 sympy 走精确符号路径；无则 numpy 降级并把做不到的 op 列入 unsupported。',
    parameters: {
      spec: {
        type: 'json',
        required: true,
        description:
          '{"op":"...",...}。例：{"op":"solve","equations":["x^2-3*x+2=0"],"unknowns":["x"]}；' +
          '{"op":"integrate","expr":"x^2*exp(x)","var":"x","limits":[0,1]}；' +
          '{"op":"dsolve","ode":"y\'\'+2*y\'+y=0","func":"y","ics":{"y(0)":1,"y\'(0)":0}}；' +
          '{"op":"matrix","a":[[2,1],[1,3]],"op":"eigen"}；{"op":"fit","x":[0,1,2,3],"y":[1.1,2.9,5.2,6.8],"degree":1}。' +
          '纯数四件套：{"op":"decompose","a":[[1,2],[3,4]],"action":"svd"}；' +
          '{"op":"dist","dist":"normal","mu":0,"sigma":1,"x":1.96,"query":"cdf"}；' +
          '{"op":"markov","p":[[0.9,0.1],[0.2,0.8]],"action":"stationary"}；' +
          '{"op":"rk4","f":"-1000*y","t0":0,"t1":0.005,"y0":1,"steps":1000}。可选 digits。' +
          'evaluate/solve 支持 constants：{"material":"Si","T":300} 注入 ni/Eg/Nc/Nv/mun/mup/kT/T 与 q/k/h/eps0/mu0/c/m0；{"constants":{}} 只注入物理常数；' +
          '带材料后缀名始终可用（ni_Si(300)、Eg_GaAs(400)、epsr_SiO2、rho_Cu）；材料 Si/Ge/GaAs/SiO2/Si3N4/Al/Cu/Au；' +
          'solve 的 constants 仅 sympy 路径生效，unknowns 不得撞名。evaluate 另支持 unit_in/unit_out。' +
          '通信题用 comm_analyze，单片机时序/寄存器/功耗用 mcu_analyze。',
      },
      detail: {
        type: 'string',
        enum: ['compact', 'full'],
        description: 'compact（缺省）不内嵌原始 JSON；full 内嵌完整原始 JSON（旧行为）。',
      },
    },
    timeoutMs: 300000,
    output: {
      schema: { type: 'json' },
      render: (_args, value) => [{ type: 'text', text: value.summary }],
    },
    async execute(args) {
      const spec = args.spec ?? {}
      // 先找带 sympy 的解释器（随包 .pylibs 里有 sympy）；找不到就退回基础解释器，
      // 由 symbolic.py 自己降级并如实上报 —— 这样"没有 sympy"不会让整个工具不可用。
      let python = null
      let symbolic = false
      try {
        python = await resolvePython('numpy,sympy')
        symbolic = true
      } catch (error) {
        python = await resolvePython('base')
        void error
      }
      const result = await runScript('symbolic.py', spec, { timeoutMs: 240000, python })
      // exact/numeric 里偶尔会是对象（多未知量的数值解 {x: {re, im}} 等），
      // 直接 join 会打出 [object Object]，这里统一拍成可读文本。
      const describeValue = (value) => {
        if (typeof value === 'number') return String(value)
        if (typeof value === 'string') return value
        if (value && typeof value === 'object') {
          if ('re' in value && 'im' in value) {
            const im = Number(value.im)
            return `${Number(value.re)} ${im < 0 ? '-' : '+'} ${Math.abs(im)}j`
          }
          return Object.entries(value)
            .map(([key, item]) => `${key} = ${describeValue(item)}`)
            .join(', ')
        }
        return String(value ?? '')
      }
      const exact = (result.exact ?? []).filter((item) => item !== null && item !== undefined)
      const numeric = (result.numeric ?? []).filter((item) => item !== null && item !== undefined)
      const checks = (result.checks ?? []).map(
        (check) => `${check.pass ? 'PASS' : 'FAIL'} ${check.name}${check.note ? ` (${check.note})` : ''}`,
      )
      const summary = [
        `op=${result.op ?? spec.op}　解释器：${symbolic ? '带 sympy（精确符号路径）' : '无 sympy（数值降级路径）'}`,
        exact.length ? `精确解：${exact.map(describeValue).join('；')}` : '',
        numeric.length ? `数值：${numeric.map(describeValue).join('；')}` : '',
        (result.latex ?? []).length ? `LaTeX：${result.latex.join('　')}` : '',
        (result.steps ?? []).length
          ? `过程：${result.steps.map(describeStep).filter(Boolean).join('；')}` : '',
        result.unsupported?.length ? `本环境做不到（如实标注）：${result.unsupported.join('；')}` : '',
        result.warnings?.length ? `提示：${result.warnings.join('；')}` : '',
        checks.length ? `验算：${checks.join(' | ')}` : '',
        wantsFull(args) ? `原始结果 JSON：${JSON.stringify(result)}` : '',
      ].filter(Boolean).join('\n')
      return { ...result, python, sympy: symbolic, summary }
    },
  }))

  registerExtensionTools(ctx)
}

/**
 * 把 manifest 里声明了 `tool` 的外部扩展自动注册成顶层工具。
 *
 * 没有扩展时此函数什么也不做，内置工具数与 schema 保持不变。新增画图/学科
 * 内核只需在 extension.json 里写 tool 字段，不需要再改本文件。
 */
function registerExtensionTools(ctx) {
  for (const item of extensionToolDescriptors()) {
    const { extension, tool } = item
    const isDrawing = extension.kind === 'drawing'
    ctx.tools.register(defineTool({
      name: tool.name,
      description: tool.description,
      parameters: {
        spec: {
          type: 'json',
          required: true,
          description: tool.specDescription,
        },
        out: {
          type: 'string',
          description: isDrawing
            ? '输出路径（PNG）；缺省 <workspace>/extension-figures/<工具名>-<时间戳>.png'
            : '可选输出路径（若内核会落盘产物）',
        },
        workspace: { type: 'string', description: '工作区根目录（缺省会话目录）' },
      },
      timeoutMs: extension.timeoutMs,
      output: { schema: { type: 'json' }, render: (_args, value) => contentFrom(value, value.summary) },
      async execute(args, exec) {
        const workspace = workspaceOf(args, ctx, exec)
        const rawSpec = args.spec && typeof args.spec === 'object' && !Array.isArray(args.spec)
          ? args.spec
          : {}
        const spec = JSON.parse(JSON.stringify(rawSpec))
        if (!spec.out) {
          if (args.out) {
            spec.out = safeOut(workspace, args.out, 'out')
          } else if (isDrawing) {
            spec.out = join(workspace, 'extension-figures', `${tool.name}-${stamp()}.png`)
          }
        }
        const python = await resolvePython(extension.requirements)
        const result = await runScript(extension.script, spec, {
          timeoutMs: extension.timeoutMs,
          python,
          scriptPath: extension.scriptPath,
          preferModules: extension.warmModules?.length ? extension.warmModules : undefined,
        })
        const hasOut = typeof result.out === 'string' && result.out.length > 0 && existsSync(result.out)
        const baseSummary = result.summary
          ? String(result.summary)
          : `扩展${isDrawing ? '画图' : '学科'}内核 ${extension.id} 完成`
        const summary = hasOut ? `${baseSummary}\n输出：${result.out}` : baseSummary
        const payload = { ...result, extension: extension.id, summary }
        if (hasOut && /\.png$/i.test(result.out)) {
          const saved = await saveImageRef(ctx, result.out)
          if (saved.image) payload.image = saved.image
          if (saved.note) payload.imageNote = saved.note
        }
        return payload
      },
    }))
  }
}

// --------------------------------------------------------------------------
// 插件入口
// --------------------------------------------------------------------------

/** Cordis 插件名。 */
export const name = PROVIDER_NAME

/** 供测试直接校验内部纯函数（不对外承诺语义）。 */
export const __test = {
  sessionWorkingDirectory,
  workspaceOf,
  normalizeSecondReader,
  buildMustConfirm,
  collectBBoxItems,
  buildReadSummary,
}

/** 工具注册表是本插件唯一的硬依赖；attachments 与 skills 都按可选取用。 */
export const inject = ['tools']

/**
 * 注册工具与随包技能。
 *
 * @param ctx - 插件上下文。
 */
export function apply(ctx) {
  // 把 Python 调用层的非致命告警（如临时目录清理失败）接到宿主 logger 上。
  setPythonWarnLogger((message) => ctx?.logger?.warn?.('%s', message))
  for (const message of extensionDiagnostics()) {
    ctx?.logger?.warn?.('dsh-mech-workbench-pro 扩展内核：%s', message)
  }
  registerTools(ctx)
  try {
    const skills = typeof ctx.get === 'function' ? ctx.get('skills') : ctx.skills
    if (skills && typeof skills.registerProvider === 'function') {
      skills.registerProvider(createSkillProvider)
    }
  } catch (error) {
    // 技能目录有问题时只降级技能，工具仍须可用。
    ctx.logger?.warn?.('dsh-mech-workbench-pro: 技能注册失败：%s', error?.message ?? error)
  }
  // 插件加载后宿主通常还处在模型推理/用户输入阶段：先排一个很短的空闲
  // 预热窗口。若马上有工具调用，beginToolCall 会取消它，绝不抢当前调用；
  // 否则提前把 matplotlib/schc 与 sympy worker 备好，首次调用即可复用。
  if (!runtimeWarmTriggered && !runtimeWarmTimer) {
    runtimeWarmTimer = setTimeout(() => {
      runtimeWarmTimer = null
      if (runtimeWarmTriggered || runtimeInToolCall > 0) return
      runtimeWarmTriggered = true
      warmPythonRuntimes()
    }, 500)
    runtimeWarmTimer.unref?.()
  }
}