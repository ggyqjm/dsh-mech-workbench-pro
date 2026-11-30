/**
 * dsh-mech-workbench —— 工科题解工作台（DeepSeek Harness 插件）。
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
 * 以及五个随包技能（见 `skills/`，含电工电子专项 electrical-signals-circuits）。
 *
 * 设计约束：工具只做「确定性的事」，物理/数学判断留给模型；任何一步失败都返回可读原因，
 * 不静默失败，也不编造数值。
 *
 * @module dsh-mech-workbench
 */

import { existsSync, readFileSync } from 'node:fs'
import { join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

import { appendCard, getCard, listCards, saveCard } from './lib/cards.js'
import { contentFrom, saveImageRef, toLossless } from './lib/images.js'
import { resolvePython, runScript } from './lib/python.js'

const PROVIDER_NAME = 'dsh-mech-workbench'
const SKILL_NAMES = [
  'engineering-problem-solving',
  'problem-image-reading',
  'engineering-visualization',
  'engineering-mechanics',
  'electrical-signals-circuits',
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
function defineTool(definition) {
  const execute = definition?.execute
  if (typeof execute !== 'function') return rawDefineTool(definition)
  return rawDefineTool({
    ...definition,
    execute: async (...args) => toLossless(await execute(...args)),
  })
}

/** 当前时间戳，用于默认文件名。 */
function stamp() {
  return new Date().toISOString().replace(/[-:]/g, '').replace(/\..*$/, '')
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

function registerTools(ctx) {
  // 1) 读题：预处理 + 可选的独立第二读者转写
  ctx.tools.register(defineTool({
    name: 'mech_read_problem',
    description:
      '读一张题目图片（**任意学科**：力学/数学/电路/热力学/化学/统计图表/表格/多栏试卷，手写或印刷）：' +
      '先做预处理（自动转正、去倾斜、增强、放大、一页多题分栏），再可选调用**独立视觉模型**做第二次转写，' +
      '返回结构化题面（学科、题面 LaTeX、已知、所求、图中要素、表格、公式、低置信字段、看不清的地方）。' +
      '学生发来图片后应优先调用本工具，而不是直接凭记忆读题；数值看不清时用 ops 里的 zoom 放大再看，' +
      '读法有疑问时再用 mech_verify_reading 出对照图核对。',
    parameters: {
      image: { type: 'string', required: true, description: '题目图片的绝对路径' },
      workspace: { type: 'string', description: '工作区根目录；缺省取会话工作目录，取不到再退回进程当前目录' },
      out_dir: { type: 'string', description: '预处理结果目录；缺省 <workspace>/mech-images' },
      ops: {
        type: 'json',
        description:
          '预处理操作数组，如 [{"op":"auto_orient"},{"op":"autocontrast","cutoff":1.0},{"op":"upscale","factor":1.6}]；' +
          '缺省 auto_orient + autocontrast。字太小时加 {"op":"zoom","box":[l,t,r,b],"factor":3}（box 用 0–1 归一化）；' +
          '纸张拍歪了用 {"op":"deskew"} 或 {"op":"perspective","corners":[[x,y]×4]}；' +
          '看不清的浅色扫描件用 {"op":"enhance_text"} 或 {"op":"binarize"}。',
      },
      split: { type: 'json', description: '一页多题时分栏：{"count":3,"axis":"y","overlap":0.05}，或 {"mode":"auto"} 按空白自动切分' },
      second_reader: { type: 'boolean', description: '是否调用独立视觉模型做第二次转写，默认 true（需要已配视觉引擎 key；失败会降级为仅由我自己读图，如实说明）' },
      prompt: { type: 'string', description: '自定义转写提示词（覆盖默认的结构化转写提示）' },
    },
    timeoutMs: 300000,
    output: { schema: { type: 'json' }, render: (_args, value) => contentFrom(value, value.summary) },
    async execute(args, exec) {
      const workspace = workspaceOf(args, ctx, exec)
      const outDir = args.out_dir ? resolve(args.out_dir) : join(workspace, 'mech-images')
      const base = basenameNoExt(args.image)
      const processed = join(outDir, `${base}-processed.png`)
      const preprocessSpec = {
        src: resolve(args.image),
        out: processed,
        ops: args.ops ?? [{ op: 'auto_orient' }, { op: 'autocontrast', cutoff: 1.0 }],
        max_side: 2000,
      }
      if (args.split) {
        preprocessSpec.split = args.split
        preprocessSpec.out_dir = join(outDir, `${base}-pieces`)
      }
      const pre = await runScript('preprocess.py', preprocessSpec, { timeoutMs: 120000 })
      const main = pre.main ?? processed
      const allOutputs = pre.outputs ?? []
      // 方向候选对照图是给主模型核对方向的，**不能**当成题面切块喂给第二读者（会误导它）
      const orientSheet = allOutputs.find((item) => item.kind === 'orient-sheet')
      const pieces = allOutputs
        .filter((item) => item.kind !== 'orient-sheet')
        .map((item) => item.path)
        .filter((path) => path !== main)

      let transcription
      let visionError
      if (args.second_reader !== false) {
        try {
          const visionSpec = { src: [main, ...pieces], timeout: 240 }
          if (args.prompt) visionSpec.prompt = args.prompt
          transcription = await runScript('vision.py', visionSpec, { timeoutMs: 300000 })
        } catch (error) {
          visionError = String(error?.message ?? error)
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
            + '若另一格才是正的，再加 ops:[{"op":"rotate","degrees":180}]。'
          : `方向候选对照图未能内联（${savedSheet.note ?? '未知原因'}），请按路径 ${orientSheet.path} 查看。`
      }
      const failedProviders = (transcription?.attempts ?? [])
        .filter((item) => item.status !== 'ok' && item.status !== 'ok_after_repair')
        .map((item) => `${item.provider}=${item.status}`)
      const summaryLines = [
        `预处理完成：${main}`,
        pre.notes?.length ? `已做操作：${pre.notes.join('、')}` : '',
        pieces.length ? `分栏输出 ${pieces.length} 张：${pieces.join('、')}` : '',
        transcription
          ? (transcription.parsed
              ? `第二读者转写（${transcription.provider ?? '未知引擎'}，已结构化${transcription.repaired ? '，经整理重试' : ''}）：` +
                JSON.stringify(transcription.transcription)
              : `第二读者**未按 JSON 返回**（${transcription.provider ?? '未知引擎'}，已降级为原文，`
                + `原文通常仍可用，请按自然语言读）：${String(transcription.raw ?? '').slice(0, 1200)}`)
          : visionError
            ? `第二读者不可用（本次转写**完全来自主模型自己读图**，没有独立复核）：${visionError}`
            : '未做第二读者转写',
        failedProviders.length ? `第二读者链路：${failedProviders.join('、')}` : '',
      ].filter(Boolean)
      void exec
      return {
        ok: true,
        main,
        outputs: allOutputs,
        pieces,
        orient_sheet: orientSheet?.path ?? null,
        notes: pre.notes ?? [],
        transcription: transcription ?? null,
        vision_error: visionError ?? null,
        image,
        imageNote: note,
        extraImage,
        extraImageNote,
        summary: summaryLines.join('\n'),
      }
    },
  }))

  // 2) 读题自检：把转写渲染回图，与原图并排
  ctx.tools.register(defineTool({
    name: 'mech_verify_reading',
    description:
      '读题自检（任意学科）：把你转写的题面渲染成图，与原始照片并排输出一张对照图并回传图片，' +
      '用于逐个核对学生题目的文字、数值、单位、符号、支座/连接/元件、坐标轴与图中要素。' +
      '凡有疑问的数值都应先做这一步再解题。',
    parameters: {
      original: { type: 'string', required: true, description: '原始题目图片路径（通常用 mech_read_problem 的 main）' },
      transcription: { type: 'string', required: true, description: '你读出来的题面文字，公式可用 LaTeX（$...$）；可分块写"已知/求/图中要素/存疑"' },
      out: { type: 'string', description: '对照图输出路径；缺省 <workspace>/mech-images/compare-<时间戳>.png' },
      workspace: { type: 'string', description: '工作区根目录；缺省取会话工作目录，取不到再退回进程当前目录' },
      crop_original: { type: 'json', description: '对原图裁切区域 [l,t,r,b]（0–1 归一化）' },
      font_size: { type: 'number', description: '转写面板字号，缺省 22' },
    },
    timeoutMs: 180000,
    output: { schema: { type: 'json' }, render: (_args, value) => contentFrom(value, value.summary) },
    async execute(args, exec) {
      const workspace = workspaceOf(args, ctx, exec)
      const out = args.out ? resolve(args.out) : join(workspace, 'mech-images', `compare-${stamp()}.png`)
      const spec = {
        original: resolve(args.original),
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
      '力学数值内核：按给定模型求支座反力、轴力 N、剪力 Q、弯矩 M、扭矩 T 的分布与极值，计算截面几何性质与最大应力，并做独立校核（ΣF=0、ΣM=0、dM/dx=Q、简支端 M=0、∫σdA=N、∫yσdA=M、单位与量级合理性）。静定问题才给结果；静不定会明确拒绝而不猜测。绘图请把结果交给 mech_diagram。' +
      '也承接概念题通道：spec 给 {"op":"claim_split"|"claim_judge"|"short_rubric", ...} 时路由到 concept 内核（判断题/简答题用，判定依据来自 assets/knowledge 的 traps 与公式，见 concept-reasoning 技能）。' +
      '也承接 P0 学科内核：op 写成 "em:<op>" / "dsp:<op>" / "analog:<op>" / "process:<op>" / "digital:<op>" / "ic:<op>" / "hf:<op>" 时分别路由到 scripts/em.py / dsp.py / analog.py / process.py / digital.py / ic.py / hf.py（电磁场、DSP、模拟电路、微电子工艺、数字电路、模拟/数字 IC、高频电子线路的确定性求解与独立复核），不新增工具。',
    parameters: {
      spec: {
        type: 'json',
        required: true,
        description:
          '模型定义：{kind:"bar|beam|shaft", length, units, supports:[{x,type}], loads:[{type,x,value,dir}|{type:"distributed",x0,x1,q0,q1,dir}|{type:"point_moment",x,value}|{type:"point_torque",x,value}], section:{shape,params,E}, stations?, segments?:[{x0,x1,E,I}]}；' +
          '桁架/刚架：{kind:"truss|frame", nodes:[{name,x,y}], members:[{name,a,b,section|EA,EI}], supports:[{node,type}], loads:[{node,Fx,Fy,Mz}], member_udl?:[{member,q}]}；' +
          '一次及以上超静定（梁/杆）走力法自动求解（determinate:false 但 solved_by:"force_method"）；' +
          '变形输出 deformation（梁 v/θ、轴 φ、杆 u；缺 E 时明说"变形不可算"）；' +
          '符号约定见技能 engineering-mechanics。' +
          '概念题：{op:"claim_split",text:"复合陈述"} 拆原子命题；' +
          '{op:"claim_judge",claim:"2DPSK 误码率与 2PSK 相同",course:"comm"} 查知识库 traps 判真伪；' +
          '{op:"short_rubric",question:"…",max_score:10} 出评分要点（总分必须等于满分）。' +
          'P0 学科内核：{op:"em:electrostatics",kind:"parallel_plate",q:1e-9,area:0.01,d:1e-3}、' +
          '{op:"dsp:fft_butterfly",x:[1,2,3,4]}、{op:"analog:bode_stability",poles_hz:[1000,1e6,1e8],dc_gain:1e4}' +
          '（em:/dsp:/analog:/process:/digital:/ic:/hf: 前缀分别路由到对应内核）。',
      },
    },
    timeoutMs: 180000,
    output: {
      schema: { type: 'json' },
      render: (_args, value) => [{ type: 'text', text: value.summary }],
    },
    async execute(args) {
      // v1.3 P0 学科内核：op 带 em:/dsp:/analog: 前缀时路由到对应脚本（工具数不增）
      const nsOp = String((args.spec ?? {}).op || '').toLowerCase()
      const nsMatch = nsOp.match(/^(em|dsp|analog|process|digital|ic|hf):([a-z0-9_]+)$/)
      if (nsMatch) {
        const spec = { ...(args.spec ?? {}), op: nsMatch[2] }
        const python = await resolvePython('numpy')
        const res = await runScript(`${nsMatch[1]}.py`, spec, { timeoutMs: 120000, python })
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
          `原始结果 JSON：${JSON.stringify(res)}`,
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
            `原始结果 JSON：${JSON.stringify(res)}`].filter(Boolean).join('\n'),
        }
      }
      const result = await runScript('analyze.py', args.spec ?? {}, { timeoutMs: 120000 })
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
        checks.length ? `校核：${checks.join(' | ')}` : '',
        `原始结果 JSON：${JSON.stringify(result)}`,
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
      '画工程力学图并回传图片：轴力图、剪力图、弯矩图、扭矩图、应力分布图、莫尔应力圆、挠曲线。' +
      '它**不是独立的绘图器**：预设只是把「学科数据」展开成通用图元（线/填充/多边形/圆/文字/引线标注），' +
      '真正的渲染、排版、降级与质检与 viz_figure 共用同一套引擎，所以力学图不会有单独的排版 bug。' +
      '`preset`（旧写法 `kind` 等价）取 axial / shear / moment / torque / stress / mohr / deflection；' +
      '`panels` 可把 N/Q/M 多图共享 x 轴纵向并列（材料力学三图标准画法，只让最下面一张显示 x 刻度）。' +
      '分段常值用 segments，曲线用 points，应力分布用 dist，平面应力状态用 sigma_x/sigma_y/tau_xy。' +
      '图只呈现你给的数据，本身不做力学计算：反力与内力极值请先用 mech_analyze 算出来，再把它给的数据画出来。',
    parameters: {
      spec: {
        type: 'json',
        required: true,
        description:
          '图定义：{preset（或 kind）:"axial|shear|moment|torque|stress|mohr|deflection", unit, title, x_label, ' +
          'xlim, ylim, segments:[{x0,x1,value,label}], points:[{x,value}], dist:[{y,sigma}], ' +
          'sigma_x, sigma_y, tau_xy, neutral_axis, type:"linear|parabolic"（应力分布）, ' +
          'marks:[{x,value,text}], footnotes:[], panels:[...同结构...], width, height, dpi_scale, backend}。' +
          '例：{"preset":"moment","unit":"kN·m","points":[{"x":0,"value":0},{"x":2,"value":10},{"x":4,"value":0}]}；' +
          '{"preset":"mohr","sigma_x":50,"sigma_y":-10,"tau_xy":20,"unit":"MPa"}；' +
          '{"panels":[{"preset":"shear",...},{"preset":"moment",...}],"title":"剪力图与弯矩图"}。',
      },
      out: { type: 'string', description: 'PNG 输出路径；缺省 <workspace>/mech-diagrams/<preset>-<时间戳>.png' },
      workspace: { type: 'string', description: '工作区根目录；缺省取会话工作目录，取不到再退回进程当前目录' },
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
          ? resolve(workspace, args.out)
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
      '题目卡片持久化：把一个题的图片路径、转写、假设、步骤、答案、校核结果、存疑点存成 JSON，之后（包括图片被上下文压缩省略之后）可按 id 取回。多轮追问、错题复习、批量刷题时使用。',
    parameters: {
      action: { type: 'string', required: true, description: 'save | get | list | append' },
      workspace: { type: 'string', description: '工作区根目录；缺省取会话工作目录，取不到再退回进程当前目录' },
      id: { type: 'string', description: '卡片 id（save 时可省，按 title 生成）' },
      card: { type: 'json', description: 'save 时的卡片字段：{id,title,source_images,transcription,given,find,assumptions,answers,doubts}' },
      field: { type: 'string', description: 'append 时的数组字段名，如 steps / doubts / checks / answers' },
      items: { type: 'json', description: 'append 时追加的条目（单个对象或数组）' },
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
        return { ok: true, path: found.path, card: found.card, summary: `卡片 ${args.id}：${JSON.stringify(found.card)}` }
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
      '通用出图工具（学科无关，不逐学科枚举图型）：给一份声明式 spec，引擎负责排版。坐标系支持直角/对数/极坐标/三维；系列支持折线·阶梯·散点·柱·填充·误差棒·向量场·等高线·热力图·三维曲面·函数曲线与参数曲线（受限表达式求值）；另有图元层（多边形·圆·椭圆·箭头·竖线横线·文字·引线标注）与多子图网格。局部放大用 kind="inset"（在主图上框一块区域另画放大镜，标书/讲义里的"放大 x→0 附近"直接这么画）。所有文字（标题、轴名、图例、文字标注、表格）都支持 mathtext（KaTeX 子集）：公式写在 $...$ 里，例如 "$\\frac{\\sin x}{x}$"、"$\\sigma_1$"、"$\\sum_{n=1}^{\\infty} a_n x^n$"、"$\\int_a^b f(x)\\,dx$"；中文写在公式外面，不要把中文塞进 $...$（会缺字形变空框），不需要本机装 LaTeX。系列一多就用 legend:{ncol:2,size:9} 排两列，别让图例竖着盖住曲线。matplotlib 优先，缺 matplotlib 时自动退回 Pillow 基础后端（含基础图例）并如实列出不支持项。也可以直接给 preset 让引擎展开学科外观（力学：axial/shear/moment/torque/stress/mohr/deflection；电工：bode=幅频+相频双面板（num/den 为 s 降幂系数，poles/zeros 可标转折频率）、kmap=卡诺图（vars+minterms+groups）、truth_table=真值表（inputs+outputs）；信号/DSP/高频（M3）：spectrum=频谱杆图（freqs+mags 自动转 dB）、polezero=零极点图（poles/zeros+单位圆稳定域）、smith=Smith 圆图（points 归一化阻抗 → Γ）、timing=数字时序波形（signals 波形串+regions 标窗））。缺字形（如 ⇒、σ₁）会写进 warnings，看到就改成 ASCII 或 mathtext。check=true 时出图后自动跑一次独立视觉评审。',
    parameters: {
      spec: {
        type: 'json',
        required: true,
        description:
          '图定义：{out?,title?,subtitle?,note?:[],width?,height?,dpi_scale?,backend?:"auto|matplotlib|pillow",grid?:{rows,cols},axes:[{slot?:[r,c],type?:"cartesian|logx|logy|loglog|polar",xlim?,ylim?,xlabel?,ylabel?,title?,grid?,legend?,legend_ncol?,legend_size?,legend_loc?,legend_framealpha?,aspect?:"equal",xticks?,yticks?,unit?,series:[...]}]}。series 形如 {kind,label?,color?,alpha?,style?}：line/step/scatter/area 用 x[]+y[]，bar 加 bar_width，errorbar 加 yerr[]，quiver 用 x/y/u/v，contour 用 x/y/z[][]（levels,cmap,filled），heatmap 用 z[][]，surface3d 用 x/y/z[][]（view:[elev,azim]），function 用 expr+xrange，parametric 用 fx/fy+trange，polygon 用 xy[[]]，circle/ellipse 用 center+r 或 width/height，arrow 用 xy+xytext，vline/hline 用 x 或 y，text 用 xy+text，annotate 用 xy+text+xytext，inset 用 box=[x0,x1,y0,y1]+series[]（子系列同语法，可选 at/xlim/ylim/title）。label 进图例，style 可给 "-"/"--" 或 {linestyle,color,marker}。数学排版：math_fontset?:"dejavusans|dejavuserif|cm|stix|stixsans"（cm/stix 是论文里常见的衬线数学字形），font_family?:字符串或数组（覆盖默认字体链，默认链末尾有 DejaVu Sans 兜底，缺字形不会画成方框），font_fallback?:false 可关掉兜底，latex?:true|false|"auto"（真 LaTeX：需要本机装 latex+dvipng，缺就明确报错；没装时用默认 mathtext 即可）。',
      },
      out: { type: 'string', description: '输出路径；缺省 <workspace>/figures/figure-<时间戳>.png。位图 (.png/.jpg/.webp/.bmp/.tif) 两后端都行；矢量 (.svg/.pdf) 只有 matplotlib 后端能写' },
      backend: { type: 'string', description: 'auto | matplotlib | pillow（缺省 auto：matplotlib 优先，缺则退回 pillow）' },
      python: { type: 'string', description: '显式指定解释器路径（缺省自动探测带 matplotlib 的解释器，再用带 numpy+Pillow 的）' },
      check: { type: 'boolean', description: '出图后自动调用独立视觉模型质检图面（文字重叠/裁切/自洽性），结论一并返回' },
      qa_provider: { type: 'string', description: '质检引擎：zhipu-glm / deepseek / siliconflow / sensenova / gemini（缺省按引擎链故障转移）' },
      workspace: { type: 'string', description: '工作区根目录；缺省取会话工作目录，取不到再退回进程当前目录' },
    },
    timeoutMs: 300000,
    output: { schema: { type: 'json' }, render: (_args, value) => contentFrom(value, value.summary) },
    async execute(args, exec) {
      const workspace = workspaceOf(args, ctx, exec)
      const spec = { ...(args.spec ?? {}) }
      if (!spec.out) {
        spec.out = args.out
          ? resolve(workspace, args.out)
          : join(workspace, 'figures', `figure-${stamp()}.png`)
      }
      const requested = String(args.backend ?? spec.backend ?? 'auto')
      const notes = []
      let python = args.python ? resolve(workspace, args.python) : null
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
      '独立视觉评审：把一张图交给视觉模型，按固定质检清单返回结论——文字是否完整无乱码、有无文字压图/标注重叠/越界/裁切、图形是否自洽（轴名单位刻度数据图例是否一致）、最影响可读性的问题、PASS 或 FAIL。用于出图后自检，也用于读题图（给 prompt 即可得到转写与结构化证据）。',
    parameters: {
      image: { type: 'string', required: true, description: '待检查图片路径（相对工作区或绝对路径）' },
      prompt: { type: 'string', description: '自定义提问（需自行要求模型只输出 JSON）；缺省用内置图面质检清单' },
      provider: { type: 'string', description: '视觉引擎：zhipu-glm / deepseek / siliconflow / sensenova / gemini' },
      workspace: { type: 'string', description: '工作区根目录；缺省取会话工作目录，取不到再退回进程当前目录' },
    },
    timeoutMs: 300000,
    output: {
      schema: { type: 'json' },
      render: (_args, value) => [{ type: 'text', text: value.summary }],
    },
    async execute(args, exec) {
      const workspace = workspaceOf(args, ctx, exec)
      const path = resolve(workspace, args.image)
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
      '在**原图**上做讲解式标注并回传图片：0–1 归一化坐标的矩形框/高亮/圆/椭圆/箭头/直线/尺寸线/文字，' +
      '以及 zoom 局部放大（把小字区域放大后贴回图上并引线相连）和 grid 坐标网格。' +
      '用途：讲解学生给的题图（受力图、电路图、几何图、图表、流程图）时在图上指出关键部位；' +
      '或先用 grid 出一张带 0–1 网格的图定位目标，再用精确坐标标注。' +
      '本工具只负责画，不做任何物理判断；坐标默认是相对当前底图的 0–1 比例（左上角为原点，x 向右，y 向下），' +
      '给 px:true 则用像素。' +
      '支持的 op：crop / box / highlight / circle / ellipse / arrow / line / dimension / text / zoom / grid / invert / grayscale。',
    parameters: {
      src: { type: 'string', required: true, description: '原图路径（绝对路径，或相对 workspace）' },
      ops: {
        type: 'json',
        description:
          '标注操作数组，按顺序作用在当前底图上。例：[{"op":"grid","cols":10,"rows":10},' +
          '{"op":"box","box":[0.1,0.2,0.4,0.5],"label":"危险截面"},' +
          '{"op":"arrow","from":[0.8,0.9],"to":[0.5,0.6],"label":"P=10kN"},' +
          '{"op":"dimension","from":[0.1,0.7],"to":[0.9,0.7],"text":"L = 4 m","offset":[0,-0.03]},' +
          '{"op":"zoom","box":[0.05,0.5,0.5,0.95],"factor":3,"at":"br","label":"放大"}]。' +
          'crop 之后所有坐标相对新底图；zoom 的 at 可用 tl/tr/bl/br 或 [x,y]。',
      },
      out: { type: 'string', description: '输出 PNG 路径；缺省 <workspace>/mech-images/annotated-<时间戳>.png' },
      note: { type: 'json', description: '底部说明文字数组（最多 4 行）' },
      workspace: { type: 'string', description: '工作区根目录；缺省取会话工作目录，取不到再退回进程当前目录' },
    },
    timeoutMs: 180000,
    output: { schema: { type: 'json' }, render: (_args, value) => contentFrom(value, value.summary) },
    async execute(args, exec) {
      const workspace = workspaceOf(args, ctx, exec)
      if (!args.src || typeof args.src !== 'string') {
        throw new Error('viz_annotate 需要 src（原图路径，绝对路径或相对 workspace）')
      }
      const out = args.out
        ? resolve(workspace, args.out)
        : join(workspace, 'mech-images', `annotated-${stamp()}.png`)
      const spec = {
        src: resolve(workspace, args.src),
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
      '画电路原理图（教材级符号，PNG 高分辨率 + SVG 矢量双格式）：给结构化 JSON 网表' +
      '（元件类型/节点连接/参数值，与 ee_analyze op=mna 的 elements 同一套写法）→ 标准原理图。' +
      '支持 R/C/L/二极管/BJT/MOS 管/理想运放/直流源/交流源/电流源/地。' +
      '计算联动（核心亮点）：把 ee_analyze 的完整返回原样传给 ee_result（或 annotate 直给 ' +
      '{voltages:{节点:V},currents:{元件:A}}），节点电压与支路电流会用**红色**自动标注在对应节点/元件旁。' +
      '布局：单环回路（分压/串联回路）自动走矩形教科书画法；多支路电路给 nodes 显式坐标' +
      '（mech_read_problem 读手绘电路图后按原图布局转网表+坐标，即可重绘成教材级标准图）。' +
      'backend 参数（v1.7 新增）："auto"（缺省，TikZ 工具链可用且网表可表达时走 circuitikz 出版级矢量渲染，' +
      '否则自动退回 matplotlib 并在 backend_fallback 里给原因）、"mpl"（强制 matplotlib，' +
      '**legacy 兼容通道**：只保证拓扑与符号正确、不保证排版，返回体 backend_note 以 legacy-mpl 开头）、' +
      '"circuitikz"（强制 TikZ，工具链不可用直接报错不降级；不支持红色 MNA 标注）。' +
      '防呆铁律与全工具一致：悬空节点/网表不连通/未知元件/重名/值非法给可读中文错误，绝不静默；' +
      '字体链与 viz_figure 同源，画风一致。',
    parameters: {
      spec: {
        type: 'json',
        required: true,
        description:
          '图定义：{"netlist":[...], "ground"?, "annotate"?/ee_result?, "nodes"?, "wires"?, "title"?, "font_family"?}。' +
          'netlist 每项：{"type":"R","name":"R1","nodes":["n1","n2"],"value":1000}；' +
          '类型 R/C/L/D/V/VAC/I/Q/M/U；value 支持数字或 "1k"/"4.7u" 字符串。' +
          '方向约定：V 正极在 nodes[0]、I 从 nodes[0] 流向 nodes[1]、D nodes[0]=阳极；' +
          'Q nodes=[集电极,基极,发射极]（polarity:"pnp" 或 name 含 pnp → PNP）、' +
          'M nodes=[漏极,栅极,源极]（polarity:"pmos" → PMOS）、' +
          'U nodes=[in1(−反相), in2(+同相), out]（反相放大器：信号→in1、地→in2）。' +
          '单环网表自动布局成矩形；其余必须给 nodes:{节点:[x,y]}（1 格 ≈ 一个元件长度；' +
          'Q/M/U 可给元件级 "at":[x,y] 摆符号位，2 端口可给 "via":[x,y] 定 L 形走线拐点，' +
          'spec.wires:[{from,to}] 画地轨/母线）。open_ports:true 放行开路端口（默认悬空=可读错误）；' +
          '电压 >1000 V 或电流 >100 A 触发量级哨兵警告。',
      },
      out: { type: 'string', description: '输出路径；缺省 <workspace>/figures/schematic-<时间戳>.png（同名 .svg 一并生成）' },
      python: { type: 'string', description: '显式指定解释器路径（缺省自动探测带 matplotlib 的解释器；电路图没有 Pillow 降级路径，没有 matplotlib 会明确报错）' },
      workspace: { type: 'string', description: '工作区根目录；缺省取会话工作目录，取不到再退回进程当前目录' },
    },
    timeoutMs: 300000,
    output: { schema: { type: 'json' }, render: (_args, value) => contentFrom(value, value.summary) },
    async execute(args, exec) {
      const workspace = workspaceOf(args, ctx, exec)
      const spec = { ...(args.spec ?? {}) }
      if (!spec.out) {
        spec.out = args.out
          ? resolve(workspace, args.out)
          : join(workspace, 'figures', `schematic-${stamp()}.png`)
      }
      let python = null
      if (args.python) {
        python = resolve(workspace, args.python)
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
      const summary = [
        `已出图：${result.out}（${result.width}x${result.height} px，${result.bytes} 字节；SVG：${result.svg}）`,
        backendLine,
        result.backend_note
          ? `通道定性：${result.backend_note}`
          : '',
        `布局 ${data.layout ?? '?'}；元件 ${data.elements ?? 0} 个（${(result.kinds ?? []).join('、')}）；` +
          `地节点 ${data.ground ?? '（无）'}`,
        data.annotated_voltages || data.annotated_currents
          ? `MNA 红色标注：节点电压 ${data.annotated_voltages} 处、元件电流 ${data.annotated_currents} 处`
          : (fallback
              ? '未做 MNA 标注（TikZ 通道与 mpl 网格通道均不支持红色标注；需要标注请用单环小图 + backend:"mpl"）'
              : '未做 MNA 标注（要联动就把 ee_analyze 返回原样传给 ee_result）'),
        checks.length ? `验算：${checks.join('；')}` : '',
        result.warnings?.length ? `提示：${result.warnings.join('；')}` : '',
      ].filter(Boolean).join('\n')
      return {
        ok: true,
        path: result.out,
        svg: result.svg,
        backend: result.backend,
        backend_note: result.backend_note ?? null,
        backend_fallback: fallback ?? undefined,
        page_cm: result.page_cm ?? undefined,
        cell_cm: result.cell_cm ?? undefined,
        width: result.width,
        height: result.height,
        bytes: result.bytes,
        kinds: result.kinds ?? [],
        data,
        checks: result.checks ?? [],
        warnings: result.warnings ?? [],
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
      '电工电子确定性求解内核（公式引擎 + 独立复核，覆盖电赛直流/模电/电源类）：' +
      'op=mna（改进节点法解线性电阻网络：R/独立V/独立I，0V 电压源=导线；' +
      '复核=求解残差+每节点 KCL+功率平衡三条独立路径）、' +
      'op=bjt（BJT 静态工作点与工作区判定：divider/fixed/emitter 偏置，' +
      '饱和自动改用饱和模型重算，复核=输出回路 KVL+集电极 KCL 两条路径）、' +
      'op=filter（Sallen-Key 一二阶低通/高通与一阶 RC 设计：给 fc/Q/电容 → 元件值，' +
      '用一般公式重算 ω0/Q 做独立复核，输出可直接喂 viz_figure preset=bode 的 num/den）、' +
      'op=rectifier（整流+电容滤波：Vpk/Vdc 双模型/纹波/PIV）、' +
      'op=buck（Buck CCM 稳态：占空比/纹波电流/输出纹波/CCM-DCM 判定，复核=伏秒平衡+功率平衡）、' +
      'op=osc555（555 无稳态：精确 ln2 公式与教科书 1.44 近似互检）、mna_ac（交流相量 MNA：同一拓扑给 R/L/C 与 freq → 复数节点电压，KCL/功率平衡复核）、' +
      'two_port（Z/Y/ABCD/H 四参数互转 + 级联 ABCD 相乘）、coupled（M=k√(L1L2)/顺反接等效/反射阻抗）、' +
      'three_phase（Y/Δ 线相关系 + P/Q/S + 中性点位移）、regulator（线性稳压 Vout 分压/Pd/效率）、' +
      'power_amp（甲/乙/甲乙类 Pout/η）、opamp_nonideal（Vos/Ib/CMRR/PSRR/SR → 满功率带宽/闭环带宽）。' +
      '二极管等非线性元件按 electrical-signals-circuits 技能的假设-验证流程用 solve_math 处理。',
    parameters: {
      spec: {
        type: 'json',
        required: true,
        description:
          '求解定义：{"op":"mna","elements":[{"type":"R","name":"R1","nodes":["1","2"],"value":1000},' +
          '{"type":"V","name":"V1","nodes":["1","0"],"value":5}],"ground":"0"}；' +
          '{"op":"bjt","kind":"npn","config":"divider","vcc":12,"r1":10000,"r2":2200,"rc":1000,"re":470,"beta":150}；' +
          '{"op":"filter","topology":"sk_lp","fc":1000,"q":0.707,"c2":1e-7}；' +
          '{"op":"rectifier","type":"full","v_rms":12,"f_mains":50,"c":2200e-6,"i_load":0.5}；' +
          '{"op":"buck","vin":12,"vout":5,"fs":100000,"l":47e-6,"c":100e-6,"r_load":5}；' +
          '{"op":"osc555","ra":1000,"rb":4700,"c":1e-5}；' +
          '{"op":"two_port","form":"z","p":[100,10,15,50],"abcd2":[[1,0],[0.01,1]],"zl_ohm":50}；' +
          '{"op":"regulator","vin_v":12,"vout_v":5,"i_load_a":0.5}；' +
          '{"op":"power_amp","class":"b","vcc_v":12,"rl_ohm":8}。',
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
      '微电子器件与工艺确定性求解内核（半导体物理/工艺/器件/模拟IC/数字，材料常数内置）：' +
      'op=semiconductor（热平衡统计 ni/n0/p0/EF−Ei/σ/D/L）、pn_junction（Vbi/耗尽区/Cj/BV）、' +
      'mos_cap（Cox/γ/Vth exact-Poisson 自洽/C-V 分区）、oxidation（Deal-Grove 干湿氧正反解）、' +
      'diffusion（预淀积 erfc/再分布 Gaussian）、implant（双 Gaussian，rp/ΔRp 由 LSS 表或题面给）、' +
      'litho（Rayleigh R/DOF）、mos_op（MOS 平方律工作点）、current_mirror（镜像电流/失配）、' +
      'diff_pair（差分对 Adm/CMRR/失谐）、opamp（两极点 PM/fc/ts 稳定性）、' +
      'logic_effort（逻辑努力路径延时/FO4）、power（αCV²f+静态功耗、E_cycle/EDP）、'
      +
      'mos_iv/bjt_iv/diode_iv（器件 I-V 曲线族：亚阈指数尾与平方律连续、与工作点 op 互检）、'
      +
      'sta/elmore/transistor_sizing（STA 建立/保持余量、RC 树 Elmore 延迟、反解 W/L）、'
      +
      'noise/mismatch（输入参考热+闪烁噪声、Pelgrom 失配 σΔVth）、'
      +
      'ff_timing/fsm（D 触发器时序预算、状态机仿真+竞争冒险检查）、'
      +
      'fermi_dirac/hall/srh（费米-狄拉克退化积分/霍尔系数/SRH 复合）、' +
      'heterojunction/quantum_well/absorption（Anderson 带阶+2DEG/量子阱基态/直接带隙吸收）、' +
      'ft_fmax/breakdown/tempco（fT/fmax、雪崩倍增与齐纳判据、VBE/Is/MOS 温度系数）、' +
      'etch/cvd/cmp/thermal_budget/yield（刻蚀/CVD/CMP/热预算/良率）、' +
      'fsm_minimize/gate_sim/counter（状态化简/门级仿真+静态冒险/计数器与移位寄存器）、' +
      'opamp_design/noise_breakdown/cmrr_psrr/output_swing（两级运放设计/噪声分解/CMRR-PSRR/摆幅-ICMR）、' +
      'sta_multi/parasitic/power_breakdown/clock_tree（多周期 STA/寄生 RC/功耗分解/时钟树）。' +
      'B2 补齐：conductivity（σ=nqμn+pqμp 温度标度）、diffusion_current（扩散电流+爱因斯坦关系）、' +
      'lifetime（SRH 体+表面复合、L=√(Dτ)）、fermi_temperature（EF−Ei 随温/本征温度）、' +
      'gummel（Gummel 数与 β）、early_voltage（两点法 VA 与 ro）、clm（沟长调制 λ 与 ro，与 early_voltage 互检）、' +
      'dibl（DIBL 系数电压/亚阈电流两模式）、mos_cv（HF C-V 全曲线）。' +
      '每个 op 返回 checks（独立复核）与 warnings（量级/模型适用哨兵）。',
    parameters: {
      spec: {
        type: 'json',
        required: true,
        description:
          '求解定义：{"op":"<op 名>", …参数}。例：' +
          '{"op":"semiconductor","material":"Si","T":300,"nd":1e15}（na/nd 至少一个，cm^-3）；' +
          '{"op":"pn_junction","na":1e17,"nd":1e16,"vr":5}；' +
          '{"op":"oxidation","t_c":1000,"atmosphere":"dry","orientation":"100","time_hr":2}；' +
          '{"op":"power","f":1e9,"c_load":50e-15,"vdd":1.0,"alpha":0.1,"i_leak":1e-6}；' +
          '{"op":"heterojunction","chi1":4.07,"chi2":3.87,"eg1_ev":1.42,"eg2_ev":1.80}；' +
          '{"op":"sta_multi","period_s":7e-9,"paths":[{"name":"p","delay_s":6.5e-9,"setup_s":0.2e-9}]}；' +
          '{"op":"opamp_design","gbw_hz":1e6,"pm_deg":60,"cl_f":1e-12,"sr_v_us":10,"vdd_v":3.3}。' +
          '各 op 必填/可选参数见 scripts/semi.py 的 OP_PARAMS 注释；缺参/错值给可读中文错误。',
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
      '信号与系统 / DSP 确定性求解内核（公式引擎 + 独立复核）：' +
      'op=fourier_series（周期信号 → a0/an/bn，复核=级数收敛性+系数双算法+Bessel 不等式；' +
      '表达式写成 [0,T) 上一个周期，方波 sign(sin(t))）、fourier_transform（数值 X(ω)，' +
      '复核=逆变换重建+Parseval；高斯/矩形/单边指数有解析锚点）、ztransform（有限序列 → X(z) ' +
      '与 DTFT 取样，双算法）、iztransform（有理 X(z)=B/A → 单位脉冲响应 h[n]，递推 vs 长除法' +
      '双算法 + 极点稳定性哨兵）、convolution（离散直接 vs FFT 双算法；连续卷积数值积分，' +
      '给 ans 解析式可对照）、sampling（Nyquist 判据 + 混叠折叠 FFT 验证 + sinc 重建误差）、' +
      'dft（numpy FFT vs 手算 DFT 矩阵双算法 + Parseval + THD，magnitude 可直接喂 viz_figure ' +
      'preset=spectrum）、filter_design（窗函数法 FIR：线性相位群延时 (N−1)/2 与阻带衰减回代；' +
      '双线性 Butterworth IIR：|H(fc)|=1/√2 教科书锚点回代；type=cheby1/cheby2/ellip'
      +
      '（mpmath 原型，指标回代 10^(−rp/20) 与 10^(−rs/20)）、method=remez（迭代加权最小二乘'
      +
      '等波纹 + 自动加阶到指标满足）、mode=active（Sallen-Key/MFB 有源滤波元件值综合，'
      +
      '元件回代 ω0/Q ≤1e-9）、statespace（状态空间：极点/稳定性/能控能观秩/Leverrier tf/'
      +
      '二阶 ζ ωn σ%）、window_analysis（窗谱：主瓣/旁瓣/ENBW/泄漏，Hamming −42.7 dB 等锚点）、'
      +
      'sysresp（二阶阶跃 Mp/tp/ts：解析式 vs RK4 数值峰值对拍）、sys_interconnect（级联/并联/反馈）、'
      +
      'multirate（抽取/内插，dc 增益回代）、psd_welch（分段+窗+重叠，Parseval 复核）、'
      +
      'lms（自适应滤波，与 Wiener 解 R⁻¹p 对拍）。'
      +
      '每个 op 返回 checks（独立复核）与 warnings（混叠/不稳定/量级哨兵）。',
    parameters: {
      spec: {
        type: 'json',
        required: true,
        description:
          '求解定义：{"op":"<op 名>", …参数}。例：' +
          '{"op":"fourier_series","expr":"sign(sin(t))","T":6.2832,"n":7}；' +
          '{"op":"fourier_transform","expr":"exp(-t**2)","at":[0,1,2]}；' +
          '{"op":"ztransform","x":[1,2,1]}；{"op":"iztransform","b":[1],"a":[1,-0.5]}；' +
          '{"op":"convolution","x":[1,2,3],"h":[0,1,0.5]}；' +
          '{"op":"sampling","fs":8000,"freqs":[1000],"expr":"sin(2*pi*1000*t)"}；' +
          '{"op":"dft","x":[1,2,3,4]}；' +
          '{"op":"filter_design","mode":"fir","fs":8000,"fc":2000,"n_taps":31}；' +
          '{"op":"sysresp","wn_rad_s":10,"zeta":0.5}；' +
          '{"op":"multirate","mode":"decimate","x":[1,2,3,4,5,6,7,8],"factor":2}；' +
          '{"op":"psd_welch","fs_hz":8000,"expr":"sin(2*pi*1000*t)","n_pts":1024}；' +
          '{"op":"lms","x":[1,2,3,4],"d":[2,4,6,8],"mu":0.001,"order":1}。' +
          '表达式求值用受限数学语法（sin/cos/exp/abs/sign/pi…）；fs/fc/T 单位 Hz/秒；' +
          '缺参/错值给可读中文错误。各 op 参数详见 scripts/signal.py 的 OP_PARAMS。',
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
      '高频电子线路 / 电磁场确定性求解内核（公式引擎 + 独立复核，常数用 M1 的 CODATA-2018 库）：' +
      'op=resonator（LC 串/并联谐振 f0/Q/BW，Q 与 BW 各两条公式互检，教材锚点 L=100µH/C=100pF/R=10Ω ' +
      '→ 1.59MHz/Q=100）、matching（L 型/π 型阻抗匹配，回代 Zin 实部=目标、虚部=0）、' +
      'transmission_line（Γ/VSWR/Zin，指数式 vs ABCD 矩阵双算法；λ/4 变换 Zin=Z0²/ZL 锚点）、' +
      'plane_wave（波阻抗 η=√(jωμ/(σ+jωε))、趋肤深度；自由空间 η0=376.730313668Ω 精确锚点、' +
      '铜 @1GHz δ≈2.09µm；无耗/良导体近似只在对应区间对照）、waveguide（矩形波导 fc(m,n)、λg、' +
      'vp/vg，λg 两式一致；WR-90 TE10 fc=6.557GHz 锚点）、antenna（λ=c/f、半波偶极子教材参考值 ' +
      '73.1+j42.5Ω/2.15dBi 如实标注为引用、短偶极子 Rr=80π²(l/λ)² 平方律自洽）、'
      +
      'microstrip（Hammerstad 微带线 Z0/εe/λg/损耗 + 由 Z0 反解线宽，正反解互检 ≤1%）、'
      +
      'fresnel（斜入射 TE/TM 反射透射系数，能量守恒 R+T=1、Brewster 角）、' +
      'yparams（Mason U/fmax/MSG）、mixer（变频损耗/镜像频率/IIP3 经验式）、' +
      'phasenoise（Leeson 1/f² 斜率与拐点）、stability（K/Δ/源载稳定圆）、' +
      'fresnel_multilayer（多层特征矩阵，N=1,d=0 退化自检）、waveguide_mode（TE10 场分布）、' +
      'polarization（Stokes/轴比/旋向）、array_factor（均匀线阵方向图/副瓣/栅瓣）、' +
      'lna_nfmatch（噪声参数法 NF 与噪声/功率匹配折衷，Γopt 锚点）、'
      +
      'iip3（双音/级联 Friis IIP3、P1dB+9.6 关系与 rf:mixer 同约定交叉）、'
      +
      'vco_tuning（变容管 C(V) 调谐范围、Kvco 解析 vs 数值、槽路经 rf:resonator 交叉）、'
      +
      'pa_loadline（导通角余弦脉冲 I_dc/I_1 闭式 vs 数值积分、η 锚点、ee:ac_power_complex 交叉）、'
      +
      'onchip_inductor（片上螺旋电感 current-sheet L/Q 上限/SRF，独立模型与 microstrip 无关）。' +
      '复数阻抗写 "50+25j" 或 {"re":..,"im":..}。每个 op 返回 checks 与 warnings' +
      '（截止区/不稳定/全反射/写反哨兵）。',
    parameters: {
      spec: {
        type: 'json',
        required: true,
        description:
          '求解定义：{"op":"<op 名>", …参数}。例：' +
          '{"op":"resonator","kind":"series","L":100e-6,"C":100e-12,"R":10}；' +
          '{"op":"matching","mode":"L","f":1e6,"r_source":50,"r_load":100}；' +
          '{"op":"transmission_line","z0":50,"zl":"100","f":1e9,"length":0.0749}；' +
          '{"op":"plane_wave","f":1e9,"er":1,"mur":1,"sigma":0}；' +
          '{"op":"waveguide","a":0.02286,"b":0.01016,"m":1,"n":0,"f":10e9}；' +
          '{"op":"antenna","f":100e6,"length":1.5}；' +
          '{"op":"yparams","y11":0.01,"y12":0.0001,"y21":0.02,"y22":0.005,"f_hz":1e9}；' +
          '{"op":"fresnel_multilayer","n_out":1.5,"layers":[{"n":1.5,"d_m":0}],"theta_i_deg":30}；' +
          '{"op":"array_factor","n_elements":8,"d_over_lambda":0.5}。' +
          '单位：L 亨利、C 法拉、R/Z0 欧姆、f Hz、length/尺寸 米、sigma S/m。' +
          '各 op 必填/可选参数见 scripts/rf.py 的 OP_PARAMS；缺参/错值给可读中文错误。',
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
      '通信原理确定性求解内核（模拟/数字调制、PCM、信道编码、匹配滤波、信道模型、链路预算）：' +
      'op=modulation（AM/FM/PM：调制度、功率效率、Carson 带宽）、' +
      'digital_mod（BASK/BFSK/BPSK/QPSK/16QAM：星座点、d_min、理论误码率，erfc 自算）、' +
      'pcm（量化间隔 Δ、量化噪声 σq²、SQNR、码率）、' +
      'channel_coding（汉明(7,4)/CRC/卷积(2,1,3)：编码、纠错译码、d_min/d_free）、' +
      'matched_filter（h(t)=s(T−t)、峰值 SNR=2E/N0）、' +
      'channel_model（AWGN/瑞利衰落 BER，闭式与数值积分互检）、' +
      'link_budget（Friis 自由空间损耗、接收功率、噪声底、灵敏度）。' +
      '每个 op 返回 checks（独立复核）与 warnings（近似式适用性/量级哨兵）。',
    parameters: {
      spec: {
        type: 'json',
        required: true,
        description:
          '求解定义：{"op":"<op 名>", …参数}。例：' +
          '{"op":"digital_mod","scheme":"bpsk","eb_n0_db":10}；' +
          '{"op":"modulation","kind":"am","ac":1,"am":1,"fm":1000}；' +
          '{"op":"pcm","vp":2,"n_bits":8,"fs":8000}；' +
          '{"op":"channel_coding","kind":"hamming","bits":[1,0,1,1]}；' +
          '{"op":"matched_filter","s":[0,1,1,0],"dt":1e-6,"n0":1e-12}；' +
          '{"op":"channel_model","scheme":"rayleigh","snr_db":10}；' +
          '{"op":"link_budget","pt_dbm":0,"gt_dbi":0,"gr_dbi":0,"f_mhz":2400,"d_km":0.1}。' +
          '各 op 必填/可选参数见 scripts/comm.py 的 OP_PARAMS 注释；缺参/错值给可读中文错误。',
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
      '单片机/嵌入式确定性求解内核（查手册公式 → 算寄存器值和时序，ATmega328P/STM32/8051 通用口径）：' +
      'op=uart_baud（UBRR/误差）、timer_config（分频/比较值/实际定时）、' +
      'adc_spec（LSB/量化误差/采样保持与源阻抗）、pwm_config（频率/占空比/TOP 反解）、' +
      'i2c_timing（标准/快速模式上升时间与上下拉电阻）、spi_mode（CPOL/CPHA 与时钟约束）、' +
      'gpio_current（限流电阻/端口总电流校验）、power_budget（分模式占空比平均电流与电池寿命）、' +
      'interrupt（向量地址/响应顺序/嵌套）、watchdog（超时/喂狗周期/复位源，timer_config 交叉）、' +
      'lowpower（低功耗模式电流/唤醒源，power_budget 与 interrupt 双交叉）、' +
      'memory_map（区域解码/位带别名/向量表落位，interrupt 交叉）、' +
      'capture_compare（输入捕获/输出比较/ADC 触发时序，timer_config 与 adc 交叉）、' +
      'adc_impedance（采样建立 (n+1)ln2·RC/源阻抗上限，12 位 9τ 口径与 adc 交叉）。' +
      '每个 op 返回 checks（独立复核）与 warnings（手册极限/量级哨兵）。',
    parameters: {
      spec: {
        type: 'json',
        required: true,
        description:
          '求解定义：{"op":"<op 名>", …参数}。例：' +
          '{"op":"uart_baud","f_osc_hz":16000000,"baud":9600}；' +
          '{"op":"timer_config","f_clk_hz":8000000,"prescaler":8,"t_target_s":0.001,"bits":16}；' +
          '{"op":"adc_spec","vref":5,"n_bits":10}；' +
          '{"op":"pwm_config","f_clk_hz":16000000,"prescaler":64,"n_bits":8}；' +
          '{"op":"i2c_timing","mode":"standard"}；' +
          '{"op":"spi_mode","cpol":0,"cpha":0}；' +
          '{"op":"gpio_current","vdd":5,"vf":2,"i_ma":10}；' +
          '{"op":"power_budget","modes":[{"name":"run","current_ma":20,"time_ms":10},' +
          '{"name":"sleep","current_ua":5,"time_ms":4990}],"battery_mah":2000}。' +
          '各 op 必填/可选参数见 scripts/mcu.py 的 OP_PARAMS 注释；缺参/错值给可读中文错误。',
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
      '通用求解内核（学科无关）：把工程/数学里的方程、表达式、微分方程、矩阵交给它做**确定性求解与独立验算**。' +
      'op：solve（方程/方程组）、simplify/expand/factor/together/apart、laplace/ilaplace（Laplace 正逆变换，mpmath 数值积分/Talbot 独立复核）、logic（数电组合逻辑：minterms/expr → 最简 SOP/POS，真值表全遍历等价复核）、diff、integrate（不定/定）、limit、series、' +
      'dsolve（ODE，可带初值）、matrix（det/inverse/eigen/rank/rref/transpose/solve/power）、evaluate、roots、' +
      'optimize、fit（最小二乘）、table（数值表，可直接喂给 viz_figure）、probe（本机能力自检）。' +
      '返回精确解、LaTeX、数值近似，以及**独立复核的定量残差**（代回原式、求导回代、与数值积分/差分对比、‖Av−λv‖ 等）。' +
      '有 sympy 时走精确符号路径；没有时用 numpy 数值降级，并把做不到的 op 如实列进 unsupported（绝不编造精确解）。',
    parameters: {
      spec: {
        type: 'json',
        required: true,
        description:
          '求解定义：{"op":"...", ...参数}。例：' +
          '{"op":"solve","equations":["x^2-3*x+2=0"],"unknowns":["x"]}；' +
          '{"op":"integrate","expr":"x^2*exp(x)","var":"x","limits":[0,1]}；' +
          '{"op":"dsolve","ode":"y\'\' + 2*y\' + y = 0","func":"y","ics":{"y(0)":1,"y\'(0)":0}}；' +
          '{"op":"matrix","a":[[2,1],[1,3]],"op":"eigen"}；' +
          '{"op":"fit","x":[0,1,2,3],"y":[1.1,2.9,5.2,6.8],"degree":1}。' +
          '可选 digits（有效位）。' +
          'evaluate 与 solve 另支持 constants（微电子常数库：{"material":"Si","T":300} 注入裸名 ni/Eg/Nc/Nv/mun/mup/kT/T 与物理常数 q/k/h/eps0/mu0/c/m0；' +
          '{"constants":{}} 只注入物理常数。表达式里始终可用带材料后缀的名字：ni_Si(300)、Eg_GaAs(400)、Nc_Si(400)、epsr_SiO2、rho_Cu、ebd_Si…，' +
          '材料：Si/Ge/GaAs/SiO2/Si3N4/Al/Cu/Au；来源说明在返回 steps 的常数来源里；' +
          'solve 的 constants 只在 sympy 精确路径生效（无 sympy 时如实进 unsupported），且 unknowns 不得与注入名撞名）；' +
          'evaluate 另支持 unit_in/unit_out（单位换算+量级哨兵：{"op":"evaluate","expr":"43","unit_in":"nm","unit_out":"m"} → 4.3e-08 m；' +
          '结果超出常见量级窗 3 个数量级会写 warning，如把 43 nm 算成 43 m 时）。' +
          '通信原理类题目请用 comm_analyze；单片机/嵌入式时序、寄存器值与功耗类请用 mcu_analyze。',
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
        `原始结果 JSON：${JSON.stringify(result)}`,
      ].filter(Boolean).join('\n')
      return { ...result, python, sympy: symbolic, summary }
    },
  }))
}

// --------------------------------------------------------------------------
// 插件入口
// --------------------------------------------------------------------------

/** Cordis 插件名。 */
export const name = PROVIDER_NAME

/** 供 `test/verify_workspace_patch.mjs` 直接校验目录解析（不对外承诺语义）。 */
export const __test = { sessionWorkingDirectory, workspaceOf }
/** 工具注册表是本插件唯一的硬依赖；attachments 与 skills 都按可选取用。 */
export const inject = ['tools']

/**
 * 注册工具与随包技能。
 *
 * @param ctx - 插件上下文。
 */
export function apply(ctx) {
  registerTools(ctx)
  try {
    const skills = typeof ctx.get === 'function' ? ctx.get('skills') : ctx.skills
    if (skills && typeof skills.registerProvider === 'function') {
      skills.registerProvider(createSkillProvider)
    }
  } catch (error) {
    // 技能目录有问题时只降级技能，工具仍须可用。
    ctx.logger?.warn?.('dsh-mech-workbench: 技能注册失败：%s', error?.message ?? error)
  }
}