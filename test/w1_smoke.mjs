/**
 * W1 端到端冒烟：一道真题走完整链路——读题 → 核对 → 求解 → 出图 → 题解卡。
 *
 * 这是全套门禁里唯一覆盖「五个工具串起来」的环节：selftest 是逐工具点测，
 * 这里按 manifest 逐题驱动 mech_read_problem → mech_verify_reading →
 * mech_analyze → mech_diagram → mech_card，数值一律对**手算基准**（协调员给出），
 * 不允许工具自证。
 *
 * 运行（工作区 Node）：
 *   node mech-workbench/test/w1_smoke.mjs [--manifest <path>]
 *
 * 离线：不联网、不调视觉模型（mech_read_problem 固定 second_reader:false）。
 * 产物保留在 test/out/w1/<题号>/ 下（读题切块、核对图、内力图、.mech-cards/），
 * 供人工目检与手算对照，跑完**不删**。
 *
 * manifest（默认 test/w1_manifest.json）每题字段：
 *   id            题号（唯一，产物目录名）
 *   subject       学科标注（报告用）
 *   image         题图路径（相对 test/；可缺省——缺省则读题/核对两环节记 SKIP）
 *   transcription 题面转写（核对环节渲染对照用）
 *   spec          mech_analyze 的求解 spec
 *   expect        手算基准：
 *                   determinate      必为 true（静不定题不进本门）
 *                   reactions        [{x, Rx?, Ry?, Mz?}] 按 x 定位，逐字段比
 *                   extrema          {"Q.max": 5, "M.abs_max": 40, ...}
 *                   stresses         {"sigma_max": 15}
 *                   tol              相对容差（缺省 1e-6）
 *                   checks_all_pass  true 则断言 analyze 的 checks 全绿
 *   diagrams      要求非空并出图的内力通道 ["N","Q","M","T"] 子集
 *   card          {title, answers:[{label,path,unit,expect}], steps:[...]}
 *                 answers.path 在 analyze 返回值上取数（如 "extrema.M.max"），
 *                 存卡后与 expect 对账——卡片数字必须就是求解数字。
 */

import { mkdir, stat, readFile } from 'node:fs/promises'
import { existsSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'

const HERE = dirname(fileURLToPath(import.meta.url))
const ROOT = dirname(HERE)
const OUT = join(HERE, 'out', 'w1')

// ---- 结果记录（通过 / 失败 / 跳过 三态，跳过不计入通过） ----
const results = []
const skips = []
function record(name, ok, detail = '') {
  results.push({ name, ok, detail })
  console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}${detail ? `  — ${detail}` : ''}`)
}
function skip(name, detail = '') {
  skips.push(name)
  console.log(`SKIP  ${name}${detail ? `  — ${detail}` : ''}`)
}
function approx(actual, expected, tol = 1e-6) {
  return typeof actual === 'number' && Number.isFinite(actual)
    && Math.abs(actual - expected) <= tol * Math.max(1, Math.abs(expected))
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

/** 无损 JSON 校验（复刻 DSH walkJsonValue；与 selftest 同一份判据，避免工具成功却整次被判失败） */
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
const STEPPED_OK = new Set(['N', 'Q', 'T']) // M 恒为曲线

/** analyze 的采样点（间断点处同 x 左右两值）→ 阶梯段；值有线性变化时返回 null 走 points */
function pointsToSegments(points) {
  const pts = [...points].sort((a, b) => a.x - b.x)
  const segments = []
  let x0 = pts[0].x
  let value = pts[0].value
  for (let i = 1; i < pts.length; i += 1) {
    const p = pts[i]
    const sameX = Math.abs(p.x - pts[i - 1].x) <= 1e-12 * Math.max(1, Math.abs(p.x))
    const changed = Math.abs(p.value - value) > 1e-9 * Math.max(1, Math.abs(p.value), Math.abs(value))
    if (!sameX && changed) return null // 非同 x 的值变化 = 线性段，转曲线画法
    if (sameX) {
      if (p.x - x0 > 1e-12) segments.push({ x0, x1: p.x, value })
      x0 = p.x
      value = p.value
    }
  }
  if (pts[pts.length - 1].x - x0 > 1e-12) {
    segments.push({ x0, x1: pts[pts.length - 1].x, value })
  }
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

function resolvePath(obj, path) {
  return path.split('.').reduce((node, key) => (node == null ? undefined : node[key]), obj)
}

// ---- 逐题走五环节 ----
for (const problem of manifest.problems) {
  const id = problem.id
  const tol = problem.expect?.tol ?? 1e-6
  const dir = join(OUT, id)
  await mkdir(dir, { recursive: true })
  const image = problem.image ? join(HERE, problem.image) : null
  console.log(`—— ${id}（${problem.subject ?? '未标注学科'}）`)

  // ① 读题（离线：只预处理，不调视觉模型，transcription 必须为 null）
  if (image && existsSync(image)) {
    try {
      const value = await run('mech_read_problem', {
        image, workspace: dir, out_dir: join(dir, 'read'), second_reader: false,
      })
      const info = await stat(value.main)
      record(`${id} ①读题：预处理落盘、未调视觉模型`,
        value.ok === true && info.size > 1000 && value.transcription === null,
        `${info.size} 字节 outputs=${(value.outputs ?? []).length}`)
    } catch (error) {
      record(`${id} ①读题`, false, String(error?.message ?? error))
    }
  } else {
    skip(`${id} ①读题`, problem.image ? `题图不存在：${problem.image}` : '无题图')
  }

  // ② 核对：转写回渲染对照图
  if (image && existsSync(image) && problem.transcription) {
    try {
      const out = join(dir, 'verify.png')
      const value = await run('mech_verify_reading', {
        workspace: dir, original: image, transcription: problem.transcription, out,
      })
      const info = await stat(value.path)
      record(`${id} ②核对：对照图落盘`,
        value.ok === true && info.size > 1000 && typeof value.renderer === 'string',
        `${info.size} 字节 renderer=${value.renderer}`)
    } catch (error) {
      record(`${id} ②核对`, false, String(error?.message ?? error))
    }
  } else {
    skip(`${id} ②核对`, '无题图或无转写')
  }

  // ③ 求解：数值对手算基准
  let analyzed = null
  try {
    const value = await run('mech_analyze', { workspace: dir, spec: problem.spec })
    analyzed = value
    const expect = problem.expect
    const parts = []
    let ok = value.determinate === (expect.determinate ?? true)
    for (const want of expect.reactions ?? []) {
      const got = (value.reactions ?? []).find((r) => Math.abs(r.x - want.x) <= 1e-9)
      for (const key of ['Rx', 'Ry', 'Mz']) {
        if (want[key] === undefined) continue
        const good = got && approx(got[key], want[key], tol)
        ok = ok && good
        parts.push(`${key}@${want.x}=${got?.[key]?.toFixed?.(4) ?? '缺'}(期${want[key]}${good ? '✓' : '✗'})`)
      }
    }
    for (const [path, want] of Object.entries(expect.extrema ?? {})) {
      const got = resolvePath(value.extrema ?? {}, path)
      const good = approx(got, want, tol)
      ok = ok && good
      parts.push(`${path}=${typeof got === 'number' ? got.toFixed(4) : '缺'}(期${want}${good ? '✓' : '✗'})`)
    }
    for (const [path, want] of Object.entries(expect.stresses ?? {})) {
      const got = resolvePath(value.stresses ?? {}, path)
      const good = approx(got, want, tol)
      ok = ok && good
      parts.push(`${path}=${typeof got === 'number' ? got.toFixed(4) : '缺'}(期${want}${good ? '✓' : '✗'})`)
    }
    const channelsOk = (problem.diagrams ?? []).every((ch) => (value.diagrams?.[ch] ?? []).length >= 2)
    const checksOk = !expect.checks_all_pass || (value.checks ?? []).every((check) => check.pass)
    ok = ok && channelsOk && checksOk
      && value.reactions && value.extrema && value.stresses && Array.isArray(value.checks)
    record(`${id} ③求解：反力/极值/应力对手算（tol=${tol}）、checks 全绿、通道非空`, ok,
      parts.join(' ') + ` checks=${(value.checks ?? []).length}`)
  } catch (error) {
    record(`${id} ③求解`, false, String(error?.message ?? error))
  }

  // ④ 出图：analyze 的内力采样直接转图 spec，极值回传与求解对账
  if (analyzed) {
    try {
      const channels = problem.diagrams ?? []
      const panels = channels.map((ch) => panelFor(ch, analyzed.diagrams[ch]))
      const spec = panels.length === 1 ? panels[0] : { panels, x_label: 'x (m)' }
      // 固定文件名：产物目录跨次保留，不能每次再生一个带时间戳的 PNG 堆着。
      const out = join(dir, `diagram-${channels.join('')}.png`)
      const value = await run('mech_diagram', { workspace: dir, spec, out })
      const info = await stat(value.path)
      const png = await readFile(value.path)
      const isPng = png[0] === 0x89 && png[1] === 0x50
      const kindsOk = value.kinds.join(',') === channels.map((ch) => CHANNEL_KIND[ch]).join(',')
      let extremaOk = true
      const detail = []
      for (const ch of channels) {
        const kind = CHANNEL_KIND[ch]
        const a = analyzed.extrema[ch]
        const d = value.extrema[kind] ?? {}
        for (const field of ['max', 'min']) {
          if (a?.[field] === undefined) continue
          const good = approx(d[field], a[field], 1e-6)
          extremaOk = extremaOk && good
          detail.push(`${ch}.${field}:图${d[field]?.toFixed?.(4) ?? '缺'}/解${a[field].toFixed(4)}${good ? '✓' : '✗'}`)
        }
      }
      record(`${id} ④出图：PNG 落盘、kind 齐全、图上极值=求解极值`,
        value.ok === true && info.size > 10000 && isPng && kindsOk && extremaOk,
        `${info.size} 字节 kinds=${value.kinds.join(',')} ${detail.join(' ')}`)
    } catch (error) {
      record(`${id} ④出图`, false, String(error?.message ?? error))
    }
  } else {
    record(`${id} ④出图`, false, '求解未成功，无法出图')
  }

  // ⑤ 题解卡：答案数字直接取求解结果，存/追加/取回/列表，数字与手算对账
  if (analyzed) {
    try {
      const cardId = `w1-${id}`
      const answers = (problem.card?.answers ?? []).map((item) => ({
        label: item.label, value: resolvePath(analyzed, item.path), unit: item.unit,
      }))
      const steps = problem.card?.steps ?? []
      const saved = await run('mech_card', {
        workspace: dir, action: 'save',
        card: {
          id: cardId,
          title: problem.card?.title ?? id,
          source_images: problem.image ? [problem.image] : [],
          transcription: problem.transcription ?? '',
          answers,
          // 产物目录跨次运行保留：先把 steps 覆盖成空，再走 append 追加，
          // 既真跑追加路径又幂等（否则 merge 语义会让重跑把步骤累加成两倍）。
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
        && answers.every((item) => typeof item.value === 'number' && Number.isFinite(item.value))
      const detail = []
      for (let i = 0; i < answers.length; i += 1) {
        const want = problem.card.answers[i].expect
        const good = approx(got.card.answers[i].value, want, tol)
        ok = ok && good
        detail.push(`${answers[i].label}=${got.card.answers[i].value?.toFixed?.(4)}${answers[i].unit}(期${want}${good ? '✓' : '✗'})`)
      }
      record(`${id} ⑤题解卡：存/追加/取回/列表，答案数字=求解=手算`, ok, detail.join(' '))
    } catch (error) {
      record(`${id} ⑤题解卡`, false, String(error?.message ?? error))
    }
  } else {
    record(`${id} ⑤题解卡`, false, '求解未成功，无法存卡')
  }
}

// ---- 汇总 ----
const failed = results.filter((item) => !item.ok)
console.log(`\n${results.length - failed.length}/${results.length} 通过，${skips.length} 跳过`)
if (skips.length) for (const name of skips) console.log(`  跳过：${name}`)
if (failed.length) {
  console.log('失败项：')
  for (const item of failed) console.log(`  - ${item.name}: ${item.detail}`)
  process.exitCode = 1
}
console.log(`产物保留在 ${OUT}`)
