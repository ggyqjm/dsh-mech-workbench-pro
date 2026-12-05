/**
 * W1 端到端冒烟：一道真题走完整链路——读题 → 核对 → 求解 → 出图 → 题解卡。
 *
 * 本棒（W1B）在此基础上：
 *   1) 按 problem.tool 路由到 mech_analyze / ee_analyze / rf_analyze / signal_analyze / semi_analyze；
 *   2) 用 expect.items 逐项对账（每项一行：手算 / 插件输出 / 偏差 / 判定），
 *      不允许用一句“该题通过”代替数字；
 *   3) 生成 test/out/w1b/report.md（覆盖率单列 + 十节逐项表 + 能力缺口附录）；
 *   4) 对 unsupported 题（超静定等）仍调用工具并原样记录返回/报错，计 GAP 不计 PASS。
 *
 * 运行：node test/w1_smoke.mjs [--manifest <path>]
 *
 * 离线：不联网、不调视觉模型（mech_read_problem 固定 second_reader:false）。
 * 产物保留在 test/out/w1/<题号>/ 下，供人工目检与手算对照，跑完不删。
 *
 * manifest 每题字段：
 *   id / subject / tool（缺省 mech_analyze）/ image（相对 test/，可缺省）
 *   transcription / spec / handcalc（协调员推导原文）
 *   expect：{determinate, checks_all_pass, tol, items:[{label,path|probe,hand,unit,scale,reduce,accept_mismatch}]}
 *   expect 亦可沿用旧格式 reactions/extrema/stresses（种子题用）
 *   figure：{tool:'mech_diagram', channels:[...]} 或 {tool:'viz_figure', spec:{...}}
 *   card：{title, answers:[{label,path|probe|value_from_hand,unit,expect}], steps:[...]}
 *   gaps：[{item, reason, repro}]（能力缺口，报告附录）
 */

import { mkdir, stat, readFile, writeFile } from 'node:fs/promises'
import { existsSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'

const HERE = dirname(fileURLToPath(import.meta.url))
const ROOT = dirname(HERE)
const OUT = join(HERE, 'out', 'w1')
const OUTB = join(HERE, 'out', 'w1b')

// ---- 结果记录（通过 / 失败 / 跳过 / 缺口 四态） ----
const results = []
const skips = []
const gaps = []
const reportRows = {} // id -> [{label, hand, got, unit, verdict, note}]
const coverage = {} // id -> {read, verify, solve, figure, card}
function record(name, ok, detail = '') {
  results.push({ name, ok, detail })
  console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}${detail ? `  — ${detail}` : ''}`)
}
function skip(name, detail = '') {
  skips.push({ name, detail })
  console.log(`SKIP  ${name}${detail ? `  — ${detail}` : ''}`)
}
function approx(actual, expected, tol = 1e-6) {
  return typeof actual === 'number' && Number.isFinite(actual)
    && Math.abs(actual - expected) <= tol * Math.max(1, Math.abs(expected))
}
// 模型差异豁免的相对偏差；DEFAULT_MISMATCH_BOUND 是豁免上限（10%），
// item.mismatch_bound 可单项覆盖，但**不允许写 Infinity/无界**。
const DEFAULT_MISMATCH_BOUND = 0.10
function relDiff(actual, expected) {
  if (typeof actual !== 'number' || !Number.isFinite(actual)) return Infinity
  if (typeof expected !== 'number' || !Number.isFinite(expected)) return Infinity
  const denom = Math.max(Math.abs(actual), Math.abs(expected))
  return denom > 0 ? Math.abs(actual - expected) / denom : Infinity
}
function fmt(v, digits = 6) {
  if (typeof v !== 'number' || !Number.isFinite(v)) return '—'
  if (v === 0) return '0'
  const abs = Math.abs(v)
  if (abs >= 1e-3 && abs < 1e6) return Number(v.toFixed(digits)).toString()
  return v.toExponential(6)
}

// ---- 加载插件（mock ctx，同 selftest） ----
const registered = new Map()
const mockAttachments = {
  imageLimits: { maxImageBytes: 20 * 1024 * 1024 },
  async saveImage({ data, mediaType, name }) {
    return { attachmentId: `mock-${name}`, mediaType, bytes: data?.byteLength ?? data?.length ?? 0 }
  },
}
const ctx = {
  tools: { register(definition) { registered.set(definition.name, definition) } },
  get(key) {
    if (key === 'skills') return { registerProvider() {} }
    if (key === 'attachments') return mockAttachments
    return undefined
  },
  logger: { warn() {}, info() {} },
}
const plugin = await import(pathToFileURL(join(ROOT, 'index.js')).href)
plugin.apply(ctx, {})

/** 无损 JSON 校验（复刻 DSH walkJsonValue；与 selftest 同一份判据） */
function losslessProblems(value, path = '$') {
  const problems = []
  const ancestors = new Set()
  const walk = (node, at) => {
    if (node === undefined) { problems.push(`${at} 是 undefined`); return }
    if (node === null || typeof node === 'boolean' || typeof node === 'string') return
    if (typeof node === 'number') {
      if (!Number.isFinite(node)) problems.push(`${at} 是非有限数字 ${node}`)
      else if (Object.is(node, -0)) problems.push(`${at} 是 -0`)
      return
    }
    if (typeof node !== 'object') { problems.push(`${at} 类型 ${typeof node} 无法 JSON 表示`); return }
    if (ancestors.has(node)) { problems.push(`${at} 存在环`); return }
    ancestors.add(node)
    if (Array.isArray(node)) {
      if (Object.getPrototypeOf(node) !== Array.prototype) problems.push(`${at} 数组原型非原生`)
      for (let index = 0; index < node.length; index += 1) walk(node[index], `${at}[${index}]`)
    } else {
      const prototype = Object.getPrototypeOf(node)
      if (prototype !== null && prototype !== Object.prototype) problems.push(`${at} 不是纯对象`)
      for (const key of Reflect.ownKeys(node)) {
        if (typeof key !== 'string') continue
        if (Object.prototype.propertyIsEnumerable.call(node, key)) walk(node[key], `${at}.${key}`)
      }
    }
    ancestors.delete(node)
  }
  walk(value, path)
  return problems
}

async function run(toolName, args) {
  const definition = registered.get(toolName)
  if (!definition) throw new Error(`工具未注册：${toolName}`)
  const value = await definition.execute(args, {})
  const problems = losslessProblems(value)
  if (problems.length) {
    throw new Error(`${toolName} 返回值不是无损 JSON：${problems.slice(0, 3).join('；')}`)
  }
  return value
}

// ---- 取值：path 支持 elements@V1.current 这类“按 name/x 定位数组元素”的段 ----
function getValue(obj, path) {
  let node = obj
  for (const seg of String(path).split('.')) {
    if (node == null) return undefined
    if (seg.includes('@')) {
      const [coll, key] = seg.split('@')
      const arr = node[coll]
      node = Array.isArray(arr)
        ? arr.find((item) => item && (item.name === key || item.id === key || String(item.x) === key))
        : undefined
    } else {
      node = node[seg]
    }
  }
  return node
}

function evalProbe(obj, probe) {
  if (!probe) return undefined
  if (probe.kind === 'absmax') {
    const arr = getValue(obj, probe.path) ?? []
    const [lo, hi] = probe.window ?? [-Infinity, Infinity]
    let best = 0
    for (const item of arr) {
      const x = typeof item === 'object' ? item.x : undefined
      const v = typeof item === 'object' ? item.value : item
      if (x === undefined || (x > lo + 1e-9 && x <= hi + 1e-9)) best = Math.max(best, Math.abs(v))
    }
    return best
  }
  if (probe.kind === 'ratio') {
    let a = getValue(obj, probe.a.path)
    let b = getValue(obj, probe.b.path)
    if (probe.a.reduce === 'abs') a = Math.abs(a)
    if (probe.b.reduce === 'abs') b = Math.abs(b)
    if (typeof a !== 'number' || typeof b !== 'number' || b === 0) return undefined
    return a / b
  }
  // scaled：插件不单列某字段时，用它已输出的量换算（如 V_E = I_E × R_E）
  if (probe.kind === 'scaled') {
    const value = getValue(obj, probe.path)
    if (typeof value !== 'number') return undefined
    return value * (probe.factor ?? 1)
  }
  return undefined
}

function evalItem(obj, item) {
  if (item.probe) return evalProbe(obj, item.probe)
  let v = getValue(obj, item.path)
  if (typeof v === 'number' && item.scale) v *= item.scale
  if (typeof v === 'number' && item.reduce === 'abs') v = Math.abs(v)
  return v
}

// ---- manifest ----
const argv = process.argv.slice(2)
const manifestPath = argv[argv.indexOf('--manifest') + 1] || join(HERE, 'w1_manifest.json')
const manifest = JSON.parse(await readFile(resolve(manifestPath), 'utf8'))
if (!Array.isArray(manifest.problems) || manifest.problems.length === 0) {
  console.error('manifest 没有 problems：' + manifestPath)
  process.exitCode = 2
  throw new Error('empty manifest')
}
console.log(`W1 端到端冒烟：${manifest.problems.length} 题（manifest: ${manifestPath}）`)
console.log(`产物目录：${OUT}\n`)

// ---- 内力通道 → 出图 preset ----
const CHANNEL_KIND = { N: 'axial', Q: 'shear', M: 'moment', T: 'torque' }
const CHANNEL_UNIT = { N: 'kN', Q: 'kN', M: 'kN·m', T: 'kN·m' }
const STEPPED_OK = new Set(['N', 'Q', 'T'])

function pointsToSegments(points) {
  const pts = [...points].sort((a, b) => a.x - b.x)
  const segments = []
  let x0 = pts[0].x
  let value = pts[0].value
  for (let i = 1; i < pts.length; i += 1) {
    const p = pts[i]
    const sameX = Math.abs(p.x - pts[i - 1].x) <= 1e-12 * Math.max(1, Math.abs(p.x))
    const changed = Math.abs(p.value - value) > 1e-9 * Math.max(1, Math.abs(p.value), Math.abs(value))
    if (!sameX && changed) return null
    if (sameX) {
      if (p.x - x0 > 1e-12) segments.push({ x0, x1: p.x, value })
      x0 = p.x
      value = p.value
    }
  }
  if (pts[pts.length - 1].x - x0 > 1e-12) segments.push({ x0, x1: pts[pts.length - 1].x, value })
  return segments.length ? segments : null
}

function panelFor(ch, points) {
  const base = { kind: CHANNEL_KIND[ch], unit: CHANNEL_UNIT[ch] }
  if (STEPPED_OK.has(ch)) {
    const segments = pointsToSegments(points)
    if (segments) return { ...base, segments }
  }
  return { ...base, points: points.map((p) => ({ x: p.x, value: p.value })) }
}

// 豁免判定只经 modelBound（带界）——不要再用无边界的 allowModel：
// 无界豁免把任何错数都放行，MUT-W1 就是用它漏过 hand=9.9 的。
function modelBound(problem, label) {
  const item = (problem.expect?.items ?? []).find((it) => it.label === label && it.accept_mismatch)
  if (!item) return null
  const bound = item.mismatch_bound ?? DEFAULT_MISMATCH_BOUND
  return Number.isFinite(bound) ? bound : DEFAULT_MISMATCH_BOUND
}

// ---- 逐题走五环节 ----
for (const problem of manifest.problems) {
  const id = problem.id
  const tol = problem.expect?.tol ?? 1e-6
  const tool = problem.tool ?? 'mech_analyze'
  const dir = join(OUT, id)
  await mkdir(dir, { recursive: true })
  const image = problem.image ? join(HERE, problem.image) : null
  const rows = []
  reportRows[id] = rows
  coverage[id] = { read: 'none', verify: 'none', solve: 'none', figure: 'none', card: 'none' }
  console.log(`—— ${id}（${problem.subject ?? '未标注学科'}，tool=${tool}）`)

  // ① 读题（离线：只预处理，不调视觉模型）
  if (image && existsSync(image)) {
    try {
      const value = await run('mech_read_problem', {
        image, workspace: dir, out_dir: join(dir, 'read'), second_reader: false,
      })
      const info = await stat(value.main)
      const ok = value.ok === true && info.size > 1000 && value.transcription === null
      record(`${id} ①读题：预处理落盘、未调视觉模型`, ok,
        `${info.size} 字节 outputs=${(value.outputs ?? []).length}`)
      coverage[id].read = ok ? 'pass' : 'fail'
    } catch (error) {
      record(`${id} ①读题`, false, String(error?.message ?? error))
      coverage[id].read = 'fail'
    }
  } else {
    skip(`${id} ①读题`, problem.image ? `题图不存在：${problem.image}` : '无题图')
    coverage[id].read = 'skip'
  }

  // ② 核对
  if (image && existsSync(image) && problem.transcription) {
    try {
      const out = join(dir, 'verify.png')
      const value = await run('mech_verify_reading', {
        workspace: dir, original: image, transcription: problem.transcription, out,
      })
      const info = await stat(value.path)
      const ok = value.ok === true && info.size > 1000 && typeof value.renderer === 'string'
      record(`${id} ②核对：对照图落盘`, ok, `${info.size} 字节 renderer=${value.renderer}`)
      coverage[id].verify = ok ? 'pass' : 'fail'
    } catch (error) {
      record(`${id} ②核对`, false, String(error?.message ?? error))
      coverage[id].verify = 'fail'
    }
  } else {
    skip(`${id} ②核对`, '无题图或无转写')
    coverage[id].verify = 'skip'
  }

  // ③ 求解：数值对手算基准
  let analyzed = null
  if (problem.unsupported) {
    // 能力缺口题：仍然真调用，原样记录返回/报错，计 GAP
    let observed = ''
    try {
      const value = await run(tool, { workspace: dir, spec: problem.spec })
      observed = `determinate=${value.determinate ?? '无此字段'}`
      if (value.determinate === false) observed += '（工具声明静不定并拒绝求解）'
    } catch (error) {
      observed = `报错：${String(error?.message ?? error)}`
    }
    for (const item of problem.expect?.items ?? []) {
      rows.push({ label: item.label, hand: item.hand, got: undefined, unit: item.unit, verdict: 'GAP', note: observed })
    }
    skip(`${id} ③求解`, `能力缺口：${observed}`)
    coverage[id].solve = 'gap'
  } else {
    try {
      // ④ 要拿全量曲线画图，所以这里显式要 full 档（默认 compact 只给每图 ≤9 关键点）
      const value = await run(tool, { workspace: dir, spec: problem.spec, detail: 'full' })
      analyzed = value
      const expect = problem.expect ?? {}
      let ok = true
      const parts = []

      // 旧格式（种子题）：reactions / extrema / stresses
      if (expect.reactions || expect.extrema || expect.stresses) {
        ok = value.determinate === (expect.determinate ?? true)
        for (const want of expect.reactions ?? []) {
          const got = (value.reactions ?? []).find((r) => Math.abs(r.x - want.x) <= 1e-9)
          for (const key of ['Rx', 'Ry', 'Mz']) {
            if (want[key] === undefined) continue
            const good = got && approx(got[key], want[key], tol)
            ok = ok && good
            rows.push({ label: `${key}@${want.x}`, hand: want[key], got: got?.[key], unit: 'kN',
              verdict: good ? '✓' : '✗' })
            parts.push(`${key}@${want.x}=${fmt(got?.[key])}${good ? '✓' : '✗'}`)
          }
        }
        for (const [path, want] of Object.entries(expect.extrema ?? {})) {
          const got = getValue(value.extrema ?? {}, path)
          const good = approx(got, want, tol)
          ok = ok && good
          rows.push({ label: path, hand: want, got, unit: '', verdict: good ? '✓' : '✗' })
          parts.push(`${path}=${fmt(got)}${good ? '✓' : '✗'}`)
        }
        for (const [path, want] of Object.entries(expect.stresses ?? {})) {
          const got = getValue(value.stresses ?? {}, path)
          const good = approx(got, want, tol)
          ok = ok && good
          rows.push({ label: path, hand: want, got, unit: 'MPa', verdict: good ? '✓' : '✗' })
          parts.push(`${path}=${fmt(got)}${good ? '✓' : '✗'}`)
        }
      }

      // 新格式：items 逐项
      for (const item of expect.items ?? []) {
        const got = evalItem(value, item)
        const good = approx(got, item.hand, tol)
        // 模型差异豁免必须有界：超出 mismatch_bound（缺省 10%）即判 ✗。
        // 无界的豁免等于把任何错数也放行——MUT-W1：曾把 I_E 手算改成 9.9（差 660%）仍 exit 0。
        const rel = (!good && item.accept_mismatch) ? relDiff(got, item.hand) : null
        const bound = item.mismatch_bound ?? DEFAULT_MISMATCH_BOUND
        const exempt = rel !== null && Number.isFinite(rel) && rel <= bound
        const verdict = good ? '✓'
          : (exempt ? `模型差异${(rel * 100).toFixed(2)}%` : '✗')
        if (!good && !exempt) ok = false
        rows.push({ label: item.label, hand: item.hand, got, unit: item.unit, verdict,
          note: item.mismatch_note
            ?? (item.accept_mismatch ? `预期模型差异（${item.accept_mismatch}）` : (item.note ?? '')) })
        parts.push(`${item.label}=${fmt(got)}${good ? '✓' : (exempt ? `≠${(rel * 100).toFixed(1)}%` : '✗')}`)
      }

      // 结构断言
      if (tool === 'mech_analyze') {
        const channelsOk = (problem.diagrams ?? []).every((ch) => (value.diagrams?.[ch] ?? []).length >= 2)
        const checksOk = !expect.checks_all_pass || (value.checks ?? []).every((c) => c.pass)
        ok = ok && channelsOk && checksOk
          && value.reactions && value.extrema && value.stresses && Array.isArray(value.checks)
      } else {
        const checksOk = !expect.checks_all_pass || (value.checks ?? []).every((c) => c.pass)
        ok = ok && checksOk && value.data !== undefined
      }
      record(`${id} ③求解（${tool}）：逐项对手算（tol=${tol}）`, ok,
        parts.join(' ') + (value.checks ? ` checks=${value.checks.length}` : ''))
      coverage[id].solve = ok ? 'pass' : 'fail'
    } catch (error) {
      record(`${id} ③求解（${tool}）`, false, String(error?.message ?? error))
      coverage[id].solve = 'fail'
    }
  }

  // ④ 出图
  if (problem.figure?.tool === 'viz_figure') {
    try {
      const out = join(dir, 'figure.png')
      const value = await run('viz_figure', { workspace: dir, spec: problem.figure.spec, out })
      const info = await stat(value.path)
      const png = await readFile(value.path)
      const isPng = png[0] === 0x89 && png[1] === 0x50
      const ok = value.ok === true && info.size > 10000 && isPng
      record(`${id} ④出图（viz_figure）：PNG 落盘`, ok, `${info.size} 字节 kinds=${(value.kinds ?? []).join(',')}`)
      coverage[id].figure = ok ? 'pass' : 'fail'
    } catch (error) {
      record(`${id} ④出图（viz_figure）`, false, String(error?.message ?? error))
      coverage[id].figure = 'fail'
    }
  } else if (analyzed) {
    try {
      const channels = problem.figure?.channels ?? problem.diagrams ?? []
      const panels = channels.map((ch) => panelFor(ch, analyzed.diagrams[ch]))
      const spec = panels.length === 1 ? panels[0] : { panels, x_label: 'x (m)' }
      const out = join(dir, `diagram-${channels.join('')}.png`)
      const value = await run('mech_diagram', { workspace: dir, spec, out })
      const info = await stat(value.path)
      const png = await readFile(value.path)
      const isPng = png[0] === 0x89 && png[1] === 0x50
      const kindsOk = (value.kinds ?? []).join(',') === channels.map((ch) => CHANNEL_KIND[ch]).join(',')
      let extremaOk = true
      const detail = []
      for (const ch of channels) {
        const kind = CHANNEL_KIND[ch]
        const a = analyzed.extrema?.[ch]
        const d = value.extrema?.[kind] ?? {}
        for (const field of ['max', 'min']) {
          if (a?.[field] === undefined) continue
          const good = approx(d[field], a[field], 1e-6)
          extremaOk = extremaOk && good
          detail.push(`${ch}.${field}:图${fmt(d[field])}/解${fmt(a[field])}${good ? '✓' : '✗'}`)
        }
      }
      const ok = value.ok === true && info.size > 10000 && isPng && kindsOk && extremaOk
      record(`${id} ④出图（mech_diagram）：PNG、kind 齐全、图上极值=求解极值`, ok,
        `${info.size} 字节 kinds=${(value.kinds ?? []).join(',')} ${detail.join(' ')}`)
      coverage[id].figure = ok ? 'pass' : 'fail'
    } catch (error) {
      record(`${id} ④出图（mech_diagram）`, false, String(error?.message ?? error))
      coverage[id].figure = 'fail'
    }
  } else {
    record(`${id} ④出图`, false, '求解未成功且未提供静态图 spec')
    coverage[id].figure = 'fail'
  }

  // 能力缺口统一登记（供报告附录使用；unsupported 题在 ③ 已记 observed）
  for (const gap of problem.gaps ?? []) gaps.push({ id, ...gap })

  // ⑤ 题解卡
  try {
    const cardId = `w1-${id}`
    const answers = (problem.card?.answers ?? []).map((item) => {
      let value
      if (item.value_from_hand !== undefined) value = item.value_from_hand
      else value = evalItem(analyzed ?? {}, item)
      return { label: item.label, value, unit: item.unit }
    })
    const steps = problem.card?.steps ?? []
    const saved = await run('mech_card', {
      workspace: dir, action: 'save',
      card: {
        id: cardId,
        title: problem.card?.title ?? id,
        source_images: problem.image ? [problem.image] : [],
        transcription: problem.transcription ?? '',
        answers,
        steps: [],
      },
    })
    if (steps.length) {
      await run('mech_card', { workspace: dir, action: 'append', id: cardId, field: 'steps', items: steps })
    }
    const got = await run('mech_card', { workspace: dir, action: 'get', id: cardId })
    const listed = await run('mech_card', { workspace: dir, action: 'list' })
    let ok = saved.ok === true && got.ok === true
      && listed.cards.some((card) => card.id === cardId)
      && got.card.steps.length === steps.length
      && got.card.answers.length === answers.length
    const detail = []
    for (let i = 0; i < answers.length; i += 1) {
      const want = problem.card.answers[i].expect
      const stored = got.card.answers[i].value
      const good = approx(stored, want, tol)
      const mb = modelBound(problem, answers[i].label)
      const rel = mb === null ? null : relDiff(stored, want)
      const modelOk = rel !== null && rel <= mb
      if (!good && !modelOk) ok = false
      detail.push(`${answers[i].label}=${fmt(stored)}${answers[i].unit}(期${fmt(want)}${good ? '✓' : (modelOk ? `≠模型差异${(rel * 100).toFixed(1)}%` : '✗')})`)
    }
    record(`${id} ⑤题解卡：存/追加/取回/列表，答案数字与手算对账`, ok,
      detail.join(' ') + (problem.unsupported ? '（求解不支持，卡片数字取自手算）' : ''))
    coverage[id].card = ok ? 'pass' : 'fail'
  } catch (error) {
    record(`${id} ⑤题解卡`, false, String(error?.message ?? error))
    coverage[id].card = 'fail'
  }
}

// ---- 生成对账报告 ----
const real = manifest.problems.filter((p) => p.id.startsWith('real-'))
const count = (key, value) => real.filter((p) => coverage[p.id]?.[key] === value).length
const withImage = real.filter((p) => p.image).length
const skipReal = skips.filter((item) => item.name.startsWith('real-'))
let md = []
md.push('# W1B 十道真题逐项对账')
md.push('')
md.push(`> 自动生成于 ${new Date().toISOString()}。手算基准逐项抄自 \`W1-十道真题与独立手算基准.md\`，`)
md.push('> 未用插件输出反填；插件输出取自本轮实际运行。')
md.push('')
md.push('## 覆盖率')
md.push('')
md.push('```')
md.push(`题数 ${real.length} ／ 有题图 ${withImage}（${Math.round(100 * withImage / real.length)}%）`)
md.push(`读题环节覆盖 ${count('read', 'pass')}/${real.length} ／ 核对环节覆盖 ${count('verify', 'pass')}/${real.length}`)
md.push(`求解环节覆盖 ${count('solve', 'pass') + count('solve', 'gap')}/${real.length}（可解 ${count('solve', 'pass')}，能力缺口 ${count('solve', 'gap')}）`)
md.push(`出图覆盖 ${count('figure', 'pass')}/${real.length} ／ 卡片覆盖 ${count('card', 'pass')}/${real.length}`)
md.push(`SKIP 项数 ${skipReal.length}（十题口径，明细见附录 A）`)
md.push('```')
md.push('')

const verdictTotal = { '✓': 0, '✗': 0, '模型差异': 0, GAP: 0 }
let displayedRows = 0
const esc = (s) => String(s ?? '').replace(/\|/g, '\\|')
for (const p of real) {
  const rows = reportRows[p.id] ?? []
  md.push(`## ${p.id} — ${p.subject}`)
  md.push('')
  md.push('| 项 | 我的手算 | 插件输出 | 偏差 | 判定 |')
  md.push('|---|---|---|---|---|')
  for (const row of rows) {
    // 判定列带偏差百分比（如"模型差异7.55%"），汇总键必须归一化到四类之一；
    // 否则会生成 "模型差异7.55%" 这类新键，汇总行的"模型差异"恒为 0（v1.8.2 修）。
    const vk = (row.verdict === '✓' || row.verdict === '✗' || row.verdict === 'GAP')
      ? row.verdict
      : (String(row.verdict).startsWith('模型差异') ? '模型差异' : '✗')
    verdictTotal[vk] = (verdictTotal[vk] ?? 0) + 1
    displayedRows += 1
    let diff = '—'
    if (typeof row.got === 'number' && typeof row.hand === 'number') {
      const abs = row.got - row.hand
      const rel = row.hand !== 0 ? Math.abs(abs / row.hand) : 0
      diff = `${fmt(abs)}${row.hand !== 0 ? `（${(100 * rel).toFixed(4)} %）` : ''}`
    }
    const note = row.verdict === 'GAP' ? (row.note || '能力缺口（插件无此输出）') : (row.note || '')
    const handCell = `${fmt(row.hand)}${row.unit ? ` ${esc(row.unit)}` : ''}`
    const gotCell = row.verdict === 'GAP'
      ? '—（未输出）'
      : `${fmt(row.got)}${row.unit ? ` ${esc(row.unit)}` : ''}`
    md.push(`| ${esc(row.label)} | ${handCell} | ${gotCell} | ${diff} | ${row.verdict}${note ? ` — ${esc(note)}` : ''} |`)
  }
  for (const gap of p.gaps ?? []) {
    if (!rows.some((row) => row.verdict === 'GAP')) {
      verdictTotal.GAP = (verdictTotal.GAP ?? 0) + 1
      displayedRows += 1
      const handCell = gap.hand === undefined ? '见 handcalc' : `${fmt(gap.hand)}${gap.unit ? ` ${esc(gap.unit)}` : ''}`
      md.push(`| ${esc(gap.item)} | ${handCell} | —（未输出） | — | GAP — ${esc(gap.reason)} |`)
    }
  }
  md.push('')
  md.push(`<details><summary>handcalc 原文</summary>`)
  md.push('')
  md.push('```')
  md.push(p.handcalc ?? '（未提供）')
  md.push('```')
  md.push('</details>')
  if (p.section_note) {
    md.push('')
    md.push(`> ${p.section_note}`)
  }
  md.push('')
}
md.push('## 判定汇总')
md.push('')
md.push(`- 逐项数字行：${displayedRows} 行（其中 GAP ${verdictTotal.GAP ?? 0} 行无插件输出）`)
md.push(`- ✓ 吻合 ${verdictTotal['✓'] ?? 0} 项 ／ 模型差异 ${verdictTotal['模型差异'] ?? 0} 项 ／ ✗ 不符 ${verdictTotal['✗'] ?? 0} 项 ／ GAP ${verdictTotal.GAP ?? 0} 项`)
md.push('')
md.push('## 能力缺口附录')
md.push('')
if (gaps.length === 0) md.push('（无）')
for (const gap of gaps) {
  md.push(`### ${gap.id}`)
  md.push(`- **项**：${gap.item}`)
  md.push(`- **原因**：${gap.reason}`)
  md.push(`- **最小复现 spec**：\`${gap.repro}\``)
  md.push('')
}
md.push('## 附录 A：SKIP 明细（十题）')
md.push('')
for (const item of skipReal) md.push(`- ${item.name} — ${item.detail}`)
md.push('')
md.push('## 附录 B：种子题（不计入十题覆盖率）')
md.push('')
for (const p of manifest.problems.filter((q) => q.id.startsWith('seed-'))) {
  md.push(`- ${p.id}：求解 ${coverage[p.id]?.solve} ／ 出图 ${coverage[p.id]?.figure} ／ 卡片 ${coverage[p.id]?.card}`)
  for (const item of skips.filter((s) => s.name.startsWith(p.id))) md.push(`  - SKIP ${item.name} — ${item.detail}`)
}
md.push('')

await mkdir(OUTB, { recursive: true })
await writeFile(join(OUTB, 'report.md'), md.join('\n'), 'utf8')

// ---- 汇总 ----
const failed = results.filter((item) => !item.ok)
console.log(`\n${results.length - failed.length}/${results.length} 通过，${skips.length} 跳过`)
if (skips.length) for (const item of skips) console.log(`  跳过：${item.name} — ${item.detail}`)
if (failed.length) {
  console.log('失败项：')
  for (const item of failed) console.log(`  - ${item.name}: ${item.detail}`)
  process.exitCode = 1
}
console.log(`报告：${join(OUTB, 'report.md')}`)
console.log(`产物保留在 ${OUT}`)
