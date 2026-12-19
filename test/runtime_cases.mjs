#!/usr/bin/env node
/**
 * v3.5.0 运行时架构回归：常驻 worker 等价性、结果缓存（含路径无关内容寻址）、
 * 并发/超时恢复、读题预处理缓存、紧凑 schema 契约。不联网、不调用视觉 API。
 *
 * 运行：node test/runtime_cases.mjs
 */
import { copyFile, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises'
import { existsSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { dirname, join } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { deflateSync } from 'node:zlib'

import {
  clearScriptCache,
  getPythonRuntimeStats,
  resetPythonRuntimeStats,
  resolvePython,
  runScript,
  shutdownPythonWorkers,
} from '../lib/python.js'

const HERE = dirname(fileURLToPath(import.meta.url))
const ROOT = dirname(HERE)
const results = []
function record(name, ok, detail = '') {
  results.push({ name, ok })
  console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}${detail ? `  — ${detail}` : ''}`)
}

const python = await resolvePython('numpy')
const sympyPython = await resolvePython('sympy')
const work = await mkdtemp(join(tmpdir(), 'mw-runtime-'))

// 1) worker vs legacy：数值结果与错误文案逐字节一致
const cases = [
  ['ee.py', { op: 'bjt', kind: 'npn', config: 'divider', vcc: 12, r1: 10000, r2: 2200, rc: 1000, re: 470, beta: 150 }, 'numpy'],
  ['semi.py', { op: 'mos_op', kn: 2e-4, lambda: 0, vds: 3, vgs: 1.5, vth: 1, wl: 10 }, 'numpy'],
  ['signal.py', { op: 'dft', x: [1, 2, 3, 4] }, 'numpy'],
  ['rf.py', { op: 'resonator', kind: 'series', L: 1e-6, C: 1e-12, R: 1 }, 'numpy'],
  ['comm.py', { op: 'digital_mod', scheme: 'bpsk', eb_n0_db: 10 }, 'numpy'],
  ['mcu.py', { op: 'uart_baud', f_osc_hz: 16000000, baud: 9600 }, 'numpy'],
  ['dsp.py', { op: 'fft_butterfly', x: [1, 2, 3, 4] }, 'numpy'],
  ['em.py', { op: 'maxwell_boundary', er1: 1, er2: 4, theta_i: 30 }, 'numpy'],
  ['symbolic.py', { op: 'solve', equations: ['U - R1*I = 0', 'U - R2*I = 0', 'U = 12'], unknowns: ['U', 'I'] }, 'sympy'],
  ['analyze.py', {
    kind: 'beam', length: 4,
    supports: [{ x: 0, type: 'pin' }, { x: 4, type: 'roller' }],
    loads: [{ type: 'point_force', x: 2, value: -10, dir: 'transverse' }],
    section: { shape: 'rect', params: { b: 0.1, h: 0.2 } },
  }, 'numpy'],
  ['ee.py', { op: 'not_an_op' }, 'numpy'],
]
let mismatch = 0
for (const [script, spec, req] of cases) {
  const py = req === 'sympy' ? sympyPython : python
  process.env.DSH_MECH_CACHE = '0'
  process.env.DSH_MECH_WORKER = '1'
  let a
  let ae
  try { a = await runScript(script, spec, { python: py }) } catch (error) { ae = error.message }
  process.env.DSH_MECH_WORKER = '0'
  let b
  let be
  try { b = await runScript(script, spec, { python: py }) } catch (error) { be = error.message }
  process.env.DSH_MECH_WORKER = '1'
  const same = ae !== undefined ? ae === be : be === undefined && JSON.stringify(a) === JSON.stringify(b)
  if (!same) mismatch += 1
}
record('常驻 worker 与一次性进程输出/错误文案逐字节一致', mismatch === 0, `${cases.length - mismatch}/${cases.length}`)

// 2) 纯计算缓存：命中、键序无关、返回独立对象
process.env.DSH_MECH_CACHE = '1'
process.env.DSH_MECH_WORKER = '1'
clearScriptCache()
resetPythonRuntimeStats()
const specA = { op: 'dft', x: [1, 2, 3, 4] }
const first = await runScript('signal.py', specA, { python })
const second = await runScript('signal.py', { x: [1, 2, 3, 4], op: 'dft' }, { python })
const statsCache = getPythonRuntimeStats()
record('确定性结果缓存：相同 spec（键序无关）第二次命中且结果相同',
  JSON.stringify(first) === JSON.stringify(second)
    && statsCache.cacheHits === 1
    && statsCache.workerRuns === 1
    && first !== second,
  `hits=${statsCache.cacheHits} workerRuns=${statsCache.workerRuns}`)

// 3) 并发同键合并：只执行一次，各调用拿到独立对象
clearScriptCache()
resetPythonRuntimeStats()
const sharedSpec = { op: 'dft', x: [3, 1, 4, 1, 5] }
const parallel = await Promise.all(
  Array.from({ length: 5 }, () => runScript('signal.py', sharedSpec, { python })),
)
const statsJoin = getPythonRuntimeStats()
record('并发同键请求合并：只执行一次 worker，返回 5 个独立对象',
  parallel.every((item) => item.ok === true)
    && statsJoin.workerRuns === 1
    && statsJoin.cacheCoalesced >= 4
    && new Set(parallel).size === 5,
  `workerRuns=${statsJoin.workerRuns} coalesced=${statsJoin.cacheCoalesced}`)

// 4) 超时：终止 worker 后下一次调用自动起新 worker 恢复
process.env.DSH_MECH_CACHE = '0'
resetPythonRuntimeStats()
let timedOut = false
try {
  await runScript('signal.py', { op: 'dft', x: [9, 8, 7] }, { python, timeoutMs: 1 })
} catch (error) {
  timedOut = /执行超过/.test(error.message) && error.timeout === true
}
const recovered = await runScript('signal.py', { op: 'dft', x: [9, 8, 7] }, { python, timeoutMs: 30000 })
record('超时终止后 worker 池自动恢复', timedOut && recovered.ok === true,
  `timedOut=${timedOut} recovered=${recovered.ok === true}`)

// 5) 内容寻址缓存（ocr_whitelist）：同图命中，改图失效
function makePng(width = 64, height = 64, tint = 128) {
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
    for (let x = 0; x < width; x += 1) {
      const at = row + 1 + x * 3
      raw[at] = tint
      raw[at + 1] = tint
      raw[at + 2] = tint
    }
  }
  return Buffer.concat([
    Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]),
    chunk('IHDR', ihdr), chunk('IDAT', deflateSync(raw)), chunk('IEND', Buffer.alloc(0)),
  ])
}
const imagePath = join(work, 'ocr.png')
await writeFile(imagePath, makePng(64, 64, 128))
process.env.DSH_MECH_CACHE = '1'
clearScriptCache()
resetPythonRuntimeStats()
let ocrFirst
try { ocrFirst = await runScript('ocr_whitelist.py', { src: imagePath }, { python, timeoutMs: 60000 }) } catch { ocrFirst = null }
let ocrSecond
try { ocrSecond = await runScript('ocr_whitelist.py', { src: imagePath }, { python, timeoutMs: 60000 }) } catch { ocrSecond = null }
const afterSame = getPythonRuntimeStats()
await writeFile(imagePath, makePng(64, 64, 200))
let ocrChanged
try { ocrChanged = await runScript('ocr_whitelist.py', { src: imagePath }, { python, timeoutMs: 60000 }) } catch { ocrChanged = null }
const afterChange = getPythonRuntimeStats()
record('内容寻址缓存：同图命中、改图后拒绝旧缓存并重算',
  ocrFirst !== null && JSON.stringify(ocrFirst) === JSON.stringify(ocrSecond)
    && afterSame.cacheHits === 1
    && afterSame.workerRuns === 1
    && afterChange.cacheHits === 1
    && afterChange.workerRuns === 2,
  `first=${ocrFirst?.ok} hits=${afterSame.cacheHits}->${afterChange.cacheHits} workerRuns=${afterSame.workerRuns}->${afterChange.workerRuns}`)

// 5b) 内容寻址缓存与路径无关：同一图片复制/改名后直接命中，不重复调用 OCR
const renamedImage = join(work, 'ocr-renamed.png')
await copyFile(imagePath, renamedImage)
clearScriptCache()
resetPythonRuntimeStats()
let ocrOriginal
try { ocrOriginal = await runScript('ocr_whitelist.py', { src: imagePath }, { python, timeoutMs: 60000 }) } catch { ocrOriginal = null }
const beforeRename = getPythonRuntimeStats()
let ocrRenamed
try { ocrRenamed = await runScript('ocr_whitelist.py', { src: renamedImage }, { python, timeoutMs: 60000 }) } catch { ocrRenamed = null }
const afterRename = getPythonRuntimeStats()
record('内容寻址缓存与路径无关：同图改名/复制后命中旧结果',
  ocrOriginal !== null && ocrRenamed !== null
    && JSON.stringify(ocrOriginal) === JSON.stringify(ocrRenamed)
    && beforeRename.workerRuns === 1
    && afterRename.cacheHits === 1
    && afterRename.workerRuns === 1,
  `ok=${ocrOriginal?.ok} hits=${afterRename.cacheHits} workerRuns=${beforeRename.workerRuns}->${afterRename.workerRuns}`)

// 6) 紧凑 schema：16 个工具描述齐全、参数说明全部覆盖、总量 ≤ 15KB
process.env.DSH_MECH_SCHEMA = ''
const registered = new Map()
const ctx = {
  tools: { register(definition) { registered.set(definition.name, definition) } },
  get(key) { return key === 'skills' ? { registerProvider() {} } : undefined },
  logger: { warn() {}, info() {} },
}
const plugin = await import(pathToFileURL(join(ROOT, 'index.js')).href)
plugin.apply(ctx, {})
const schemaBytes = [...registered.values()]
  .reduce((sum, d) => sum + Buffer.byteLength(JSON.stringify({
    name: d.name, description: d.description, parameters: d.parameters,
  }), 'utf8'), 0)
const emptyFields = [...registered.values()].flatMap((d) => Object.entries(d.parameters ?? {})
  .filter(([, field]) => !field.description || !String(field.description).trim())
  .map(([key]) => `${d.name}.${key}`))
record('紧凑 schema：16 工具齐全、无空参数说明、总量 ≤ 15KB',
  registered.size === 16 && emptyFields.length === 0 && schemaBytes <= 15 * 1024,
  `${registered.size} 个工具 / ${schemaBytes} B${emptyFields.length ? ` / 空说明 ${emptyFields.join(',')}` : ''}`)

// 7) 读题预处理产物顺序重读缓存：第二次同图同参数不再运行 preprocess.py
const readTool = registered.get('mech_read_problem')
if (readTool) {
  const readArgs = {
    image: imagePath,
    workspace: work,
    out_dir: join(work, 'read-out'),
    second_reader: false,
    ocr: 'off',
    annotation: false,
  }
  process.env.DSH_MECH_CACHE = '0'
  resetPythonRuntimeStats()
  let firstRead = null
  let secondRead = null
  try { firstRead = await readTool.execute(readArgs, {}) } catch { firstRead = null }
  const statsAfterFirstRead = getPythonRuntimeStats()
  try { secondRead = await readTool.execute(readArgs, {}) } catch { secondRead = null }
  const statsAfterSecondRead = getPythonRuntimeStats()
  const firstDelta = statsAfterFirstRead.workerRuns
  const secondDelta = statsAfterSecondRead.workerRuns - statsAfterFirstRead.workerRuns
  record('读题预处理缓存：同图同参数第二次重读跳过 preprocess.py 并复用产物',
    firstRead?.ok === true && secondRead?.ok === true
      && existsSync(firstRead.main) && existsSync(secondRead.main)
      && firstDelta >= 2 && secondDelta === firstDelta - 1,
    `workerRuns=${firstDelta}+${secondDelta} main=${secondRead?.main ? 'ok' : 'missing'}`)
  process.env.DSH_MECH_CACHE = '1'
} else {
  record('读题预处理缓存：同图同参数第二次重读跳过 preprocess.py 并复用产物', false, '未注册 mech_read_problem')
}

await shutdownPythonWorkers()
await rm(work, { recursive: true, force: true }).catch(() => {})

const failed = results.filter((item) => !item.ok)
console.log(`\n${results.length - failed.length}/${results.length} 通过`)
process.exit(failed.length ? 1 : 0)
