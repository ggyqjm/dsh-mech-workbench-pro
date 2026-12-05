#!/usr/bin/env node
/**
 * 离线成本探针：量化「常驻 schema」与「单次调用返回」的字节 / 估算 token。
 *
 * 不依赖宿主：用 mock ctx 加载 index.js，直接调 execute，render() 也自己复算。
 * 任何人都能在任意工作树上复现同一组数字：
 *
 *   node test/cost_probe.mjs                      # 测本仓库
 *   node test/cost_probe.mjs --root D:/DSHwork/v117-work   # 测另一棵工作树（基线）
 *   node test/cost_probe.mjs --json               # 机器可读
 *   node test/cost_probe.mjs --schema-only        # 只量 schema，不跑调用
 *
 * 口径（写死在这里，报告里的数字都由它产出）：
 *   * schema_bytes  = UTF-8 字节数，JSON.stringify({name, description, parameters})。
 *     宿主每轮请求都要下发这整份 schema，所以它是「常驻成本」。
 *   * token 估算    = bytes / 3.46。3.46 这个除数由任务书基线标定
 *     （36,708 B ≈ 10.6k tokens），全报告统一用它，只用于前后对比，不当绝对真值。
 *   * out_bytes    = UTF-8 字节数，JSON.stringify(工具返回值)（结构化载荷）。
 *   * render_bytes = UTF-8 字节数，output.render(args, value) 里所有 text 块文本之和
 *     （模型实际读到的文字）。图片块只记数量与附件字节，不折算 token——
 *     本轮优化不动任何出图内容，图片成本前后一致。
 *   * chain        = 「读题 → 分析 → 出图」三步的 out/render 字节之和。
 */

import { mkdtemp, mkdir, rm, writeFile } from 'node:fs/promises'
import { existsSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { deflateSync } from 'node:zlib'

const HERE = dirname(fileURLToPath(import.meta.url))

function argValue(flag, fallback) {
  const at = process.argv.indexOf(flag)
  return at >= 0 && process.argv[at + 1] ? process.argv[at + 1] : fallback
}
const ROOT = resolve(argValue('--root', dirname(HERE)))
const AS_JSON = process.argv.includes('--json')
const SCHEMA_ONLY = process.argv.includes('--schema-only')

const BYTES_PER_TOKEN = 3.46
const tokens = (bytes) => Math.round(bytes / BYTES_PER_TOKEN)
const utf8 = (text) => Buffer.byteLength(String(text), 'utf8')

// ---------------------------------------------------------------------------
// mock 宿主
// ---------------------------------------------------------------------------
const registered = new Map()
let savedImages = 0
let savedImageBytes = 0
const ctx = {
  tools: {
    register(definition) {
      registered.set(definition.name, definition)
    },
  },
  get(key) {
    if (key === 'attachments') {
      return {
        imageLimits: { maxImageBytes: 20 * 1024 * 1024 },
        async saveImage({ data }) {
          savedImages += 1
          savedImageBytes += data?.byteLength ?? data?.length ?? 0
          return { attachmentId: `probe-${savedImages}`, mediaType: 'image/png', bytes: data?.byteLength ?? 0 }
        },
      }
    }
    if (key === 'skills') return { registerProvider() {} }
    return undefined
  },
  logger: { warn() {}, info() {} },
}

const plugin = await import(pathToFileURL(join(ROOT, 'index.js')).href)
plugin.apply(ctx, {})

// ---------------------------------------------------------------------------
// schema 计量
// ---------------------------------------------------------------------------
const TOOL_ORDER = [
  'mech_read_problem', 'mech_verify_reading', 'mech_analyze', 'mech_diagram', 'mech_card',
  'viz_figure', 'viz_check', 'viz_annotate', 'viz_schematic',
  'ee_analyze', 'semi_analyze', 'signal_analyze', 'rf_analyze', 'comm_analyze', 'mcu_analyze',
  'solve_math',
]

function schemaOf(definition) {
  return {
    name: definition.name,
    description: definition.description,
    parameters: definition.parameters,
  }
}

const schemaRows = []
for (const name of TOOL_ORDER) {
  const definition = registered.get(name)
  if (!definition) {
    schemaRows.push({ tool: name, missing: true, schema_bytes: 0, desc_bytes: 0, param_bytes: 0, param_count: 0 })
    continue
  }
  const schema = schemaOf(definition)
  const schemaBytes = utf8(JSON.stringify(schema))
  const descBytes = utf8(definition.description ?? '')
  const paramBytes = utf8(JSON.stringify(definition.parameters ?? {}))
  schemaRows.push({
    tool: name,
    schema_bytes: schemaBytes,
    schema_tokens: tokens(schemaBytes),
    desc_bytes: descBytes,
    param_bytes: paramBytes,
    param_count: Object.keys(definition.parameters ?? {}).length,
  })
}
const schemaTotal = schemaRows.reduce((sum, row) => sum + row.schema_bytes, 0)

// ---------------------------------------------------------------------------
// 调用计量
// ---------------------------------------------------------------------------
const workDir = await mkdtemp(join(tmpdir(), 'cost-probe-'))
await mkdir(join(workDir, 'images'), { recursive: true })

/** 造一张确定性的 320x240 PNG（纯 zlib，不依赖任何图像库）。 */
function makePng(width = 320, height = 240) {
  const crcTable = new Int32Array(256).map((_, n) => {
    let c = n
    for (let k = 0; k < 8; k += 1) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1
    return c
  })
  const crc = (buf) => {
    let c = -1
    for (const byte of buf) c = crcTable[(c ^ byte) & 0xff] ^ (c >>> 8)
    return (c ^ -1) >>> 0
  }
  const chunk = (type, data) => {
    const head = Buffer.alloc(4)
    head.writeUInt32BE(data.length)
    const body = Buffer.concat([Buffer.from(type, 'ascii'), data])
    const tail = Buffer.alloc(4)
    tail.writeUInt32BE(crc(body))
    return Buffer.concat([head, body, tail])
  }
  const ihdr = Buffer.alloc(13)
  ihdr.writeUInt32BE(width, 0)
  ihdr.writeUInt32BE(height, 4)
  ihdr[8] = 8
  ihdr[9] = 2
  const raw = Buffer.alloc((width * 3 + 1) * height)
  for (let y = 0; y < height; y += 1) {
    const row = y * (width * 3 + 1)
    raw[row] = 0
    for (let x = 0; x < width; x += 1) {
      const at = row + 1 + x * 3
      raw[at] = (x * 255) / width
      raw[at + 1] = (y * 255) / height
      raw[at + 2] = 128
    }
  }
  return Buffer.concat([
    Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]),
    chunk('IHDR', ihdr),
    chunk('IDAT', deflateSync(raw)),
    chunk('IEND', Buffer.alloc(0)),
  ])
}
const problemImage = join(workDir, 'images', 'q1_beam.png')
await writeFile(problemImage, makePng())

// 与任务书基线同口径：简支梁满跨均布载荷 → 每通道 21 个采样点、N/Q/M 三图。
const BEAM_SPEC = {
  kind: 'beam',
  length: 4,
  supports: [{ x: 0, type: 'pin' }, { x: 4, type: 'roller' }],
  loads: [{ type: 'distributed', x0: 0, x1: 4, q0: -5, q1: -5, dir: 'transverse' }],
  section: { shape: 'rect', params: { b: 0.1, h: 0.2 }, E: 200000000 },
}

/** 6 个代表性调用；chain 标记的三个构成「读题→分析→出图」典型链路。 */
const CASES = [
  {
    id: 'read',
    label: 'mech_read_problem（读题，第二读者关闭）',
    tool: 'mech_read_problem',
    chain: true,
    args: { image: problemImage, workspace: workDir, out_dir: join(workDir, 'images'), second_reader: false },
  },
  {
    id: 'analyze',
    label: 'mech_analyze（简支梁，均布+集中，21 点×3 图）',
    tool: 'mech_analyze',
    chain: true,
    args: { spec: BEAM_SPEC },
  },
  {
    id: 'figure',
    label: 'viz_figure（折线 + 图例）',
    tool: 'viz_figure',
    chain: true,
    args: {
      workspace: workDir,
      spec: {
        title: '弯矩分布',
        axes: [{
          xlabel: 'x (m)',
          ylabel: 'M (kN·m)',
          series: [{ kind: 'line', label: 'M', x: [0, 1, 2, 3, 4], y: [0, 5, 10, 5, 0] }],
        }],
      },
    },
  },
  {
    id: 'ee',
    label: 'ee_analyze（bjt 分压偏置）',
    tool: 'ee_analyze',
    args: {
      spec: { op: 'bjt', kind: 'npn', config: 'divider', vcc: 12, r1: 10000, r2: 2200, rc: 1000, re: 470, beta: 150 },
    },
  },
  {
    id: 'solve',
    label: 'solve_math（欧姆定律方程组）',
    tool: 'solve_math',
    args: {
      spec: { op: 'solve', equations: ['U - R1*I = 0', 'U - R2*I = 0', 'U = 12'], unknowns: ['U', 'I'] },
    },
  },
  {
    id: 'signal',
    label: 'signal_analyze（4 点 DFT）',
    tool: 'signal_analyze',
    args: { spec: { op: 'dft', x: [1, 2, 3, 4] } },
  },
]

function renderBytes(definition, args, value) {
  const render = definition?.output?.render
  if (typeof render !== 'function') return 0
  let blocks
  try {
    blocks = render(args, value)
  } catch {
    return 0
  }
  if (!Array.isArray(blocks)) return 0
  let bytes = 0
  let images = 0
  for (const block of blocks) {
    if (block?.type === 'text') bytes += utf8(block.text ?? '')
    else if (block?.type === 'image') images += 1
  }
  return { bytes, images }
}

const callRows = []
if (!SCHEMA_ONLY) {
  for (const item of CASES) {
    const definition = registered.get(item.tool)
    if (!definition) {
      callRows.push({ id: item.id, label: item.label, tool: item.tool, error: '工具未注册' })
      continue
    }
    savedImages = 0
    savedImageBytes = 0
    const started = process.hrtime.bigint()
    let value
    let error = null
    try {
      value = await definition.execute(item.args, {})
    } catch (err) {
      error = String(err?.message ?? err)
    }
    const ms = Number(process.hrtime.bigint() - started) / 1e6
    if (error) {
      callRows.push({ id: item.id, label: item.label, tool: item.tool, chain: !!item.chain, ms, error })
      continue
    }
    const outBytes = utf8(JSON.stringify(value))
    const rendered = renderBytes(definition, item.args, value)
    callRows.push({
      id: item.id,
      label: item.label,
      tool: item.tool,
      chain: !!item.chain,
      ms: Math.round(ms * 10) / 10,
      out_bytes: outBytes,
      out_tokens: tokens(outBytes),
      render_bytes: rendered.bytes,
      render_tokens: tokens(rendered.bytes),
      images: rendered.images,
      image_bytes: savedImageBytes,
      diagram_points: Object.fromEntries(
        Object.entries(value?.diagrams ?? {}).map(([key, list]) => [key, Array.isArray(list) ? list.length : 0]),
      ),
      summary_bytes: utf8(value?.summary ?? ''),
      has_raw_json_in_summary: /原始结果 JSON：/.test(String(value?.summary ?? '')),
    })
  }
}

const chainRows = callRows.filter((row) => row.chain && !row.error)
const chain = {
  calls: chainRows.length,
  out_bytes: chainRows.reduce((sum, row) => sum + row.out_bytes, 0),
  render_bytes: chainRows.reduce((sum, row) => sum + row.render_bytes, 0),
}
chain.out_tokens = tokens(chain.out_bytes)
chain.render_tokens = tokens(chain.render_bytes)

await rm(workDir, { recursive: true, force: true }).catch(() => {})

const payload = {
  root: ROOT,
  bytes_per_token: BYTES_PER_TOKEN,
  tools: schemaRows.length,
  schema_total_bytes: schemaTotal,
  schema_total_tokens: tokens(schemaTotal),
  schema: schemaRows,
  calls: callRows,
  chain,
}

if (AS_JSON) {
  console.log(JSON.stringify(payload, null, 2))
  process.exit(0)
}

const pad = (text, width) => String(text).padEnd(width)
const num = (value, width) => String(value).padStart(width)

console.log(`root = ${ROOT}`)
console.log(`工具数 = ${payload.tools}（期望 16）`)
console.log('')
console.log('== 常驻 schema ==')
console.log(`${pad('tool', 22)}${num('schema B', 10)}${num('tok', 8)}${num('desc B', 9)}${num('param B', 9)}${num('#p', 4)}`)
for (const row of schemaRows) {
  if (row.missing) {
    console.log(`${pad(row.tool, 22)}${num('缺失', 10)}`)
    continue
  }
  console.log(
    `${pad(row.tool, 22)}${num(row.schema_bytes, 10)}${num(row.schema_tokens, 8)}`
    + `${num(row.desc_bytes, 9)}${num(row.param_bytes, 9)}${num(row.param_count, 4)}`,
  )
}
console.log(`${pad('合计', 22)}${num(schemaTotal, 10)}${num(tokens(schemaTotal), 8)}`)
console.log('')
if (!SCHEMA_ONLY) {
  console.log('== 单次调用 ==')
  console.log(`${pad('case', 46)}${num('ms', 8)}${num('out B', 9)}${num('render B', 10)}${num('img', 4)}  备注`)
  for (const row of callRows) {
    if (row.error) {
      console.log(`${pad(row.label, 46)}${num(row.ms ?? '-', 8)}  ERROR ${row.error}`)
      continue
    }
    const notes = []
    if (row.has_raw_json_in_summary) notes.push('summary 内嵌原始 JSON')
    const points = Object.entries(row.diagram_points ?? {}).filter(([, count]) => count > 0)
    if (points.length) notes.push(`diagrams ${points.map(([key, count]) => `${key}:${count}`).join(' ')}`)
    if (row.images) notes.push(`内联图 ${row.images} 张`)
    console.log(
      `${pad(row.label, 46)}${num(row.ms, 8)}${num(row.out_bytes, 9)}${num(row.render_bytes, 10)}${num(row.images, 4)}  ${notes.join('；')}`,
    )
  }
  console.log('')
  console.log(
    `典型链路（读题→分析→出图，${chain.calls} 次调用）：`
    + `结构化 ${chain.out_bytes} B ≈ ${chain.out_tokens} tok；模型可见文本 ${chain.render_bytes} B ≈ ${chain.render_tokens} tok`,
  )
  console.log('')
  console.log(
    `单轮总成本（1 份常驻 schema + 链路）：`
    + `${schemaTotal + chain.render_bytes} B ≈ ${tokens(schemaTotal + chain.render_bytes)} tok`,
  )
}
