#!/usr/bin/env node
/**
 * 知识库审计 + op 需求推导（v1.2.0）。
 *
 * 用法：
 *   node tools/knowledge_audit.mjs                 # 全量审计
 *   node tools/knowledge_audit.mjs --course comm   # 单课
 *   node tools/knowledge_audit.mjs --ops           # 只输出 op 需求清单（按覆盖数降序）
 *   node tools/knowledge_audit.mjs --schema-only   # 只校验 schema 与字段约束
 *   node tools/knowledge_audit.mjs --json          # 机器可读输出
 *
 * 退出码：0=通过；1=有字段违规/supported 无依据/依赖成环/knowledge probe 映射失败；
 *         2=知识库文件缺失或 JSON 解析失败；3=找不到可用 Python（公式复核需要）。
 *
 * 数据来源：assets/knowledge/*.json + assets/knowledge/_shared/*.json +
 *           tools/course_matrix.json + 各内核 --list-ops 实测。
 */
import { spawnSync } from 'node:child_process'
import { existsSync, mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs'
import { homedir, tmpdir } from 'node:os'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const ROOT = dirname(dirname(fileURLToPath(import.meta.url)))
const KDIR = join(ROOT, 'assets', 'knowledge')
const SHARED = join(KDIR, '_shared')
const MATRIX = join(ROOT, 'tools', 'course_matrix.json')
const SCHEMA_ID = 'mech-workbench/knowledge/v1'
const LEVELS = ['concept', 'formula', 'method']
const ABILITIES = ['judge', 'short', 'calc', 'prove', 'draw', 'design']
const STATUSES = ['supported', 'partial', 'missing', 'planned']

const argv = process.argv.slice(2)
const ONLY_COURSE = argv.includes('--course') ? String(argv[argv.indexOf('--course') + 1] || '') : ''
const OPS_ONLY = argv.includes('--ops')
const SCHEMA_ONLY = argv.includes('--schema-only')
const AS_JSON = argv.includes('--json')

const violations = []
const warnings = []
function fail(where, message) { violations.push(`${where}：${message}`) }
function warn(where, message) { warnings.push(`${where}：${message}`) }

/** 解释器发现链：MECH_AUDIT_PYTHON → PATH 上的 python / python3 / py -3 → 插件内解释器目录。 */
function listDirs(dir) {
  try {
    return readdirSync(dir, { withFileTypes: true }).filter((x) => x.isDirectory()).map((x) => x.name)
  } catch { return [] }
}
function executable(cmd, args) {
  const done = spawnSync(cmd, [...args], { encoding: 'utf8', timeout: 60000 })
  return done.status === 0
}
function discoverPython() {
  const candidates = []
  if (process.env.MECH_AUDIT_PYTHON) {
    candidates.push({ cmd: process.env.MECH_AUDIT_PYTHON, prefix: [], label: 'MECH_AUDIT_PYTHON' })
  }
  if (process.env.PYTHON) candidates.push({ cmd: process.env.PYTHON, prefix: [], label: 'PYTHON' })
  candidates.push({ cmd: 'python', prefix: [], label: 'python' })
  candidates.push({ cmd: 'python3', prefix: [], label: 'python3' })
  candidates.push({ cmd: 'py', prefix: ['-3'], label: 'py -3' })
  const home = join(homedir(), '.dsh')
  for (const runtime of listDirs(join(home, 'dsh-runtimes'))) {
    const base = join(home, 'dsh-runtimes', runtime, 'dependencies', 'python')
    candidates.push({ cmd: join(base, 'python.exe'), prefix: [], label: 'dsh-runtime' })
    candidates.push({ cmd: join(base, 'bin', 'python3'), prefix: [], label: 'dsh-runtime' })
  }
  const vision = join(home, 'cache', 'dsh-vision-toolkit', 'python')
  for (const item of listDirs(vision)) {
    candidates.push({ cmd: join(vision, item, 'Scripts', 'python.exe'), prefix: [], label: 'vision-toolkit' })
    candidates.push({ cmd: join(vision, item, 'bin', 'python3'), prefix: [], label: 'vision-toolkit' })
    candidates.push({ cmd: join(vision, item, 'python.exe'), prefix: [], label: 'vision-toolkit' })
  }
  const looksPath = (c) => c.includes('/') || c.includes('\\')
  const usable = candidates.filter((c) => (looksPath(c.cmd) ? existsSync(c.cmd) : true))
  for (const item of usable) {
    if (executable(item.cmd, [...item.prefix, '-c', 'import numpy'])) {
      return { found: true, cmd: item.cmd, prefix: item.prefix, backend: item.label, numpy: true }
    }
  }
  for (const item of usable) {
    if (executable(item.cmd, [...item.prefix, '-c', 'pass'])) {
      return { found: true, cmd: item.cmd, prefix: item.prefix, backend: item.label, numpy: false }
    }
  }
  return { found: false, cmd: null, prefix: [], backend: null, numpy: false }
}
const PYPROBE = discoverPython()
const PYTHON = PYPROBE.cmd
const REQUIRE_PYTHON = argv.includes('--require-python')
if (REQUIRE_PYTHON && !PYPROBE.found) {
  console.error('[ERROR] 未找到可用 Python，--require-python 要求必须存在（exit 2）')
  process.exit(2)
}

/** 各内核已注册 op：<namespace>:<op>。 */
function discoverOps() {
  const kernels = [
    ['ee', 'ee.py'], ['semi', 'semi.py'], ['signal', 'signal.py'], ['rf', 'rf.py'],
    ['symbolic', 'symbolic.py'], ['comm', 'comm.py'], ['mcu', 'mcu.py'],
    ['concept', 'concept.py'], ['em', 'em.py'], ['dsp', 'dsp.py'], ['analog', 'analog.py'],
    ['process', 'process.py'], ['digital', 'digital.py'], ['ic', 'ic.py'],
    ['hf', 'hf.py'],
  ]
  const ops = new Set()
  const seen = {}
  if (!PYPROBE.found) return { ops, seen, ok: false }
  for (const [name, file] of kernels) {
    const script = join(ROOT, 'scripts', file)
    if (!existsSync(script)) continue
    const done = spawnSync(PYTHON, [...PYPROBE.prefix, '-X', 'utf8', script, '--list-ops'], {
      cwd: ROOT, encoding: 'utf8', timeout: 180000,
      env: { ...process.env, PYTHONIOENCODING: 'utf-8', PYTHONUTF8: '1' },
    })
    const lines = String(done.stdout || '').split('\n').map((x) => x.trim()).filter(Boolean)
    let count = 0
    for (const line of lines) {
      try {
        const item = JSON.parse(line)
        if (item && item.op) { ops.add(`${name}:${item.op}`); count += 1 }
      } catch { /* 非 JSON 行忽略 */ }
    }
    seen[name] = count
  }
  return { ops, seen, ok: ops.size > 0 }
}

function readJson(path) {
  try { return JSON.parse(readFileSync(path, 'utf8')) } catch (error) {
    fail(path, `JSON 解析失败：${error.message}`)
    return null
  }
}

function isAsciiId(text) { return typeof text === 'string' && /^[a-z0-9_]+(?:\.[a-z0-9_]+){2,}$/.test(text) }
function isIdent(text) { return typeof text === 'string' && /^[a-z0-9_]+$/.test(text) }
function sameText(a, b) { return String(a).replace(/\s+/g, '').toLowerCase() === String(b).replace(/\s+/g, '').toLowerCase() }

/** 类 Jaccard 相似度，用于"同章节 title 高度相似 → 凑数拆分"告警。 */
function similarity(a, b) {
  const x = String(a); const y = String(b)
  if (!x || !y) return 0
  const setX = new Set(x); const setY = new Set(y)
  let inter = 0
  for (const ch of setX) if (setY.has(ch)) inter += 1
  return (2 * inter) / (setX.size + setY.size)
}

/** verdict=false 但 why 与 claim 语义同向的判定（只告警，不拦）。 */
function normalizeText(text) {
  return String(text || '').replace(/[\s，。；、：""''（）()「」]/g, '')
}
function whySupportsClaim(claim, why) {
  const c = normalizeText(claim)
  const w = normalizeText(why)
  if (!c || !w) return false
  const hit = w.indexOf(c)
  if (hit >= 0) {
    const prev = w.slice(Math.max(0, hit - 1), hit)
    // 命中位置前一个字符是字母/希腊字母（如 ΔVBE）→ 是另一个量名的一部分，不算原句
    if (/[A-Za-zΔδ]/i.test(prev)) return false
    const after = w.slice(hit + c.length, hit + c.length + 8)
    // “X增大而减小 / 但… / 然而…”：why 里引用 claim 后立刻转折 → 不是同向
    if (/^而(减|下|降|小|低|变|不)/.test(after) || /^(但|然而|其实|却)/.test(after)) return false
    return true
  }
  const parts = c.split(/[比与是和或]/).filter((x) => x.length >= 2)
  const dir = /(慢|快|高|低|大|小|宽|窄|无关|相同|相等)/.exec(c)
  const negated = /不|并非|不是|相反|错误|恰好/.test(w)
  return parts.length >= 2 && Boolean(dir) && !negated
    && parts.every((part) => w.includes(part)) && w.includes(dir[1])
}

/** 校验一份课程文件（含 shared）；返回课程统计。 */
function validateCourse(doc, path, sharedIds, isShared = false) {
  const where = path
  const label = doc.course || path
  for (const key of ['schema', 'course', 'name', 'textbooks', 'includes', 'variants',
    'exam_types', 'entries']) {
    if (!(key in doc)) fail(where, `缺少课程级字段 ${key}`)
  }
  if (doc.schema !== SCHEMA_ID) fail(where, `schema 必须是 ${SCHEMA_ID}`)
  if (!isIdent(doc.course || '')) fail(where, 'course 必须是 ASCII 标识符')
  if (typeof doc.name !== 'string' || !doc.name) fail(where, 'name 不能为空')
  if (!Array.isArray(doc.textbooks) || !doc.textbooks.length) fail(where, 'textbooks 不能为空')
  const tbIds = new Set()
  for (const [i, tb] of (doc.textbooks || []).entries()) {
    if (!tb || !isIdent(tb.id || '')) fail(where, `textbooks[${i}].id 必须是 ASCII 标识符`)
    else if (tbIds.has(tb.id)) fail(where, `textbooks[${i}].id 重复：${tb.id}`)
    else tbIds.add(tb.id)
    if (!tb.title) fail(where, `textbooks[${i}].title 不能为空`)
    if (typeof tb.default !== 'boolean') fail(where, `textbooks[${i}].default 必须是布尔`)
  }
  if (!Array.isArray(doc.includes)) fail(where, 'includes 必须是数组')
  for (const item of doc.includes || []) {
    if (!sharedNames.has(item)) fail(where, `includes 引用了不存在的 shared：${item}`)
  }
  if (!Array.isArray(doc.exam_types) || !doc.exam_types.length) fail(where, 'exam_types 不能为空')
  const examTypes = new Set(doc.exam_types || [])
  for (const item of examTypes) if (!ABILITIES.includes(item)) fail(where, `exam_types 含非法值 ${item}`)
  if (!Array.isArray(doc.variants)) fail(where, 'variants 必须是数组')
  const variants = new Set()
  for (const [i, item] of (doc.variants || []).entries()) {
    if (!item || !isIdent(item.id || '')) fail(where, `variants[${i}].id 非法`)
    else if (variants.has(item.id)) fail(where, `variants[${i}].id 重复：${item.id}`)
    else variants.add(item.id)
    if (!item.name) fail(where, `variants[${i}].name 不能为空`)
    if (typeof item.default !== 'boolean') fail(where, `variants[${i}].default 必须是布尔`)
    if (item.textbook !== null && item.textbook !== undefined && !tbIds.has(item.textbook)) {
      fail(where, `variants[${i}].textbook=${item.textbook} 不在 textbooks 里`)
    }
  }
  if ((doc.variants || []).filter((x) => x.default).length > 1) fail(where, 'variants 只能有一个 default')

  const entries = Array.isArray(doc.entries) ? doc.entries : []
  if (!Array.isArray(doc.entries)) fail(where, 'entries 必须是数组')
  const ids = new Set()
  const byId = new Map()
  const levelCount = { concept: 0, formula: 0, method: 0 }
  const statusCount = { supported: 0, partial: 0, missing: 0, planned: 0 }
  const titleByChapter = new Map()

  for (const [i, e] of entries.entries()) {
    const ep = `${label}[${i}]`
    if (!e || typeof e !== 'object') { fail(ep, '条目必须是对象'); continue }
    if (!isAsciiId(e.id)) fail(ep, `id 不合规：${e.id}`)
    if (ids.has(e.id)) fail(ep, `id 重复：${e.id}`)
    if (e.id) { ids.add(e.id); byId.set(e.id, e) }
    if (!['base', 'variant'].includes(e.layer)) fail(ep, `layer 非法：${e.layer}`)
    if (e.layer === 'base') {
      if (e.applies !== null && !Array.isArray(e.applies)) fail(ep, 'layer=base 时 applies 必须是 null 或数组')
      for (const v of (Array.isArray(e.applies) ? e.applies : [])) {
        if (!variants.has(v)) fail(ep, `applies 含未定义体系 ${v}`)
      }
    }
    if (e.layer === 'variant') {
      if (!Array.isArray(e.applies) || !e.applies.length) fail(ep, 'layer=variant 时 applies 必须非空')
      for (const v of e.applies || []) if (!variants.has(v)) fail(ep, `applies 含未定义体系 ${v}`)
    }
    if (typeof e.chapter !== 'string' || !e.chapter.trim()) fail(ep, 'chapter 不能为空')
    if (typeof e.section !== 'string' || !e.section.trim()) fail(ep, 'section 不能为空')
    if (typeof e.title !== 'string' || !e.title.trim()) fail(ep, 'title 不能为空')
    if (!LEVELS.includes(e.level)) fail(ep, `level 非法：${e.level}`)
    else levelCount[e.level] += 1
    if (!Array.isArray(e.exam_abilities) || !e.exam_abilities.length) fail(ep, 'exam_abilities 不能为空')
    for (const a of e.exam_abilities || []) if (!examTypes.has(a)) fail(ep, `exam_abilities 含 ${a}，不在课程 exam_types`)
    if (!Array.isArray(e.required_ops) || !e.required_ops.length) fail(ep, 'required_ops 不能为空')
    for (const op of e.required_ops || []) if (typeof op !== 'string' || !op) fail(ep, 'required_ops 含非字符串')
    if (!STATUSES.includes(e.status)) fail(ep, `status 非法：${e.status}`)
    else statusCount[e.status] += 1
    const anchor = e.anchor || {}
    if (!tbIds.has(anchor.textbook)) fail(ep, `anchor.textbook=${anchor.textbook} 不在 textbooks`)
    if (typeof anchor.chapter !== 'string' || !anchor.chapter.trim()) fail(ep, 'anchor.chapter 不能为空')
    // v1.3.0 方案 A：anchor 增加 section（节级定位），全库同构
    if (typeof anchor.section !== 'string' || !anchor.section.trim()) {
      fail(ep, 'anchor.section 不能为空（方案 A：anchor 需 textbook/chapter/section/page）')
    }
    if (anchor.page !== null && !Number.isInteger(anchor.page)) fail(ep, 'anchor.page 必须是整数或 null')
    if (anchor.unverified !== undefined && typeof anchor.unverified !== 'boolean') fail(ep, 'anchor.unverified 必须是布尔')
    if (!Array.isArray(e.formulas)) fail(ep, 'formulas 必须是数组')
    for (const [j, f] of (e.formulas || []).entries()) {
      if (typeof f === 'string') {
        if (!f.trim()) fail(ep, `formulas[${j}] 不能为空字符串`)
      } else if (f && typeof f === 'object') {
        if (typeof f.expr !== 'string' || !f.expr.trim()) fail(ep, `formulas[${j}].expr 不能为空`)
        if (f.constant !== true) fail(ep, `formulas[${j}].constant 必须是 true`)
        if (f.notes !== undefined && typeof f.notes !== 'string') fail(ep, `formulas[${j}].notes 必须是字符串`)
        if (!String(f.notes || '').trim()) warn(ep, `formulas[${j}] 是常数结论但没有 notes（须写明适用条件）`)
      } else {
        fail(ep, `formulas[${j}] 必须是字符串或 {expr, constant:true, notes}`)
      }
    }
    if (!Array.isArray(e.traps) || !e.traps.length) fail(ep, 'traps 至少 1 条')
    for (const [j, t] of (e.traps || []).entries()) {
      if (!t || !t.claim || typeof t.verdict !== 'boolean' || !t.why) fail(ep, `traps[${j}] 需要 claim/verdict/why`)
      // v1.3.0：verdict=false 但 why 用肯定措辞解释该说法 → 只告警，供人工复核
      if (t && t.verdict === false && /确实|正是如此|这条是对的/.test(String(t.why || ''))) {
        warn(ep, `traps[${j}]：verdict=false 但 why 用肯定措辞（「确实/正是如此/这条是对的」），请人工复核真伪`)
      }
      // v1.4.0：verdict=false 但 why 与 claim 语义同向（含原句或同向比较词）→ 只告警
      if (t && t.verdict === false && whySupportsClaim(t.claim, t.why)) {
        warn(ep, `traps[${j}]：verdict=false 但 why 与 claim 同向（含 claim 原句/同向比较词），疑似方向写反`)
      }
    }
    if (typeof e.notes !== 'string') fail(ep, 'notes 必须是字符串')
    if (!Array.isArray(e.prereq)) fail(ep, 'prereq 必须是数组')

    if (e.chapter && e.title) {
      const key = String(e.chapter)
      // B6：只在同 level 且同章、两条 title 互为前缀/子串时才报"凑数拆分"；
      // 跨 level 的正常分层（concept vs formula vs method）不打标。
      const prev = titleByChapter.get(key) || []
      for (const old of prev) {
        const sameLevel = old.level === e.level
        const contained = String(old.title).includes(String(e.title))
          || String(e.title).includes(String(old.title))
        if (sameLevel && contained && similarity(old.title, e.title) > 0.9) {
          warn(ep, `同章节同 level 的 title 高度相似（${old.title} / ${e.title}），疑似凑数拆分`)
        }
      }
      prev.push({ title: e.title, level: e.level })
      titleByChapter.set(key, prev)
    }
  }

  // prereq 存在性与环
  for (const [i, e] of entries.entries()) {
    for (const p of e.prereq || []) {
      if (!ids.has(p) && !sharedIds.has(p)) fail(`${label}[${i}]`, `prereq 不存在：${p}`)
    }
  }
  const colour = new Map()
  const cycle = (id, stack) => {
    colour.set(id, 1)
    for (const p of (byId.get(id)?.prereq || [])) {
      if (!byId.has(p)) continue
      if (colour.get(p) === 1) { fail(label, `prereq 依赖成环：${[...stack, p].join(' -> ')}`); return true }
      if (!colour.get(p) && cycle(p, [...stack, p])) return true
    }
    colour.set(id, 2)
    return false
  }
  for (const id of ids) if (!colour.get(id) && cycle(id, [id])) break

  if (!isShared && entries.length) {
    for (const level of LEVELS) if (!levelCount[level]) fail(label, `level 缺档：整门课没有 ${level} 级条目`)
  }
  const denom = statusCount.supported + statusCount.partial + statusCount.missing
  const supportedRate = denom ? statusCount.supported / denom : 0
  return {
    course: label, name: doc.name, file: path, entries: entries.length, ...levelCount,
    ...statusCount,
    knowledge_supported_rate: Math.round(supportedRate * 1000) / 1000,
    // deprecated（B4）：旧键保留一份，v1.5 移除
    knowledgeRate: Math.round(supportedRate * 1000) / 1000,
    base: entries.filter((e) => e.layer === 'base').length,
    variant: entries.filter((e) => e.layer === 'variant').length,
    ids, entriesList: entries,
  }
}

/** 公式质量抽样（tools/formula_quality.py，一次进程算完）。 */
function runFormulaQuality(courseFilter) {
  if (!PYPROBE.found) return null
  const args = [...PYPROBE.prefix, '-X', 'utf8', join(ROOT, 'tools', 'formula_quality.py')]
  if (courseFilter) args.push('--course', courseFilter)
  const done = spawnSync(PYTHON, args, {
    cwd: ROOT, encoding: 'utf8', timeout: 300000,
    env: { ...process.env, PYTHONIOENCODING: 'utf-8', PYTHONUTF8: '1' },
  })
  const lines = String(done.stdout || '').split('\n').map((x) => x.trim()).filter(Boolean)
  try {
    return JSON.parse(lines[lines.length - 1])
  } catch {
    return null
  }
}

/** 公式解析：按第一个单等号取右式，交给 symbolic.py evaluate 解析。 */
function parseFormula(formula, workDir, index) {
  const source = typeof formula === 'string' ? formula : String((formula || {}).expr || '')
  let rhs = source
  const m = rhs.match(/(?<![<>!=])=(?!=)/)
  if (m) rhs = rhs.slice(m.index + 1)
  const specPath = join(workDir, `formula_${index}.json`)
  writeFileSync(specPath, JSON.stringify({ op: 'evaluate', expr: rhs }), 'utf8')
  const done = spawnSync(PYTHON, [...PYPROBE.prefix, '-X', 'utf8',
    join(ROOT, 'scripts', 'symbolic.py'), '--spec', specPath], {
    cwd: ROOT, encoding: 'utf8', timeout: 120000,
    env: { ...process.env, PYTHONIOENCODING: 'utf-8', PYTHONUTF8: '1' },
  })
  const lines = String(done.stdout || '').split('\n').map((x) => x.trim()).filter(Boolean)
  try {
    const payload = JSON.parse(lines[lines.length - 1].replace(/-?Infinity/g, 'null'))
    return payload.ok === true ? '' : String(payload.error || '解析失败')
  } catch {
    return `输出不是 JSON（exit=${done.status}）`
  }
}

// ---------------------------------------------------------------- 载入
if (!existsSync(KDIR)) {
  console.error(`缺少知识库目录：${KDIR}`)
  process.exit(2)
}
const schemaDoc = existsSync(join(KDIR, '_schema.json'))
  ? readJson(join(KDIR, '_schema.json')) : null
if (!schemaDoc) fail('_schema.json', '缺少 schema 本体')
else if (!String(schemaDoc.$id || '').includes(SCHEMA_ID)) {
  fail('_schema.json', `$id 不含 ${SCHEMA_ID}`)
}
const sharedData = {}
if (existsSync(SHARED)) {
  for (const file of readdirSync(SHARED).filter((x) => x.endsWith('.json'))) {
    const doc = readJson(join(SHARED, file))
    if (doc) sharedData[file.replace(/\.json$/, '')] = doc
  }
}

const courseFiles = readdirSync(KDIR).filter((x) => x.endsWith('.json')
  && !x.startsWith('_'))
  .sort()

const sharedNames = new Set(Object.keys(sharedData))
const sharedIds = new Set()
for (const [name, doc] of Object.entries(sharedData)) {
  for (const e of doc.entries || []) sharedIds.add(e.id)
}

const { ops, seen, ok: opProbeOk } = discoverOps()
const registered = ops

const courses = []
for (const file of courseFiles) {
  const doc = readJson(join(KDIR, file))
  if (!doc) continue
  const stat = validateCourse(doc, file, sharedIds)
  courses.push(stat)
}
for (const [name, doc] of Object.entries(sharedData)) {
  const stat = validateCourse(doc, `_shared/${name}.json`, sharedIds, true)
  stat.shared = true
  courses.push(stat)
}

// supported 必须有真实 op；missing 必须有 planned；partial 必须 notes 说明
for (const stat of courses) {
  for (const [i, e] of stat.entriesList.entries()) {
    const real = (e.required_ops || []).filter((op) => !op.startsWith('planned:'))
    const planned = (e.required_ops || []).filter((op) => op.startsWith('planned:'))
    if (e.status === 'supported') {
      if (!real.length) fail(`${stat.course}[${i}]`, 'status=supported 但 required_ops 没有真实 op')
      // B2：只有成功枚举出 op 清单时才检查"op 是否存在"；枚举失败属于环境问题，
      // 绝不能把环境失败说成内容错误（不出现"op 不存在"）。
      if (opProbeOk) {
        for (const op of real) {
          if (!registered.has(op)) fail(`${stat.course}[${i}]`, `status=supported 但 op 不存在：${op}`)
        }
      }
    }
    if (e.status === 'missing' && !planned.length) fail(`${stat.course}[${i}]`, 'status=missing 但没有 planned op')
    if (e.status === 'partial' && !String(e.notes || '').trim()) fail(`${stat.course}[${i}]`, 'status=partial 但 notes 为空（须说明缺什么）')
    for (const op of planned) {
      const name = op.slice('planned:'.length)
      if (!/^[a-z0-9_]+:[a-z0-9_]+$/.test(name)) fail(`${stat.course}[${i}]`, `planned op 命名不合规：${op}`)
    }
  }
}

// course_matrix knowledge probe 映射
let matrix = null
if (existsSync(MATRIX)) {
  matrix = readJson(MATRIX)
} else {
  fail('tools/course_matrix.json', '文件不存在')
}
const allIds = new Set()
for (const stat of courses) for (const id of stat.ids) allIds.add(id)
if (matrix) {
  for (const course of matrix.courses || []) {
    for (const [i, probe] of (course.probes || []).entries()) {
      if (probe.kind !== 'knowledge') continue
      const list = Array.isArray(probe.knowledge) ? probe.knowledge : []
      if (!list.length) fail(`matrix/${course.id}[${i}]`, 'kind=knowledge 但没有 knowledge 映射')
      for (const id of list) if (!allIds.has(id)) fail(`matrix/${course.id}[${i}]`, `knowledge id 不存在：${id}`)
    }
  }
}

// 公式抽样解析（每门有条目的课 5 条；--schema-only 跳过）
const formulaReport = []
const skippedChecks = []
let formulaQuality = null
let branchSeedStats = null
const pythonUsable = PYPROBE.found && PYPROBE.numpy
if (!SCHEMA_ONLY) {
  if (!pythonUsable) {
    skippedChecks.push('supported_op_existence', 'formula_parse', 'formula_quality')
    const reason = PYPROBE.found ? '解释器没有 numpy' : '未找到可用 Python'
    process.stderr.write(`[SKIPPED] ${reason}（已试：MECH_AUDIT_PYTHON / python / python3 / py -3），`
      + 'op 相关检查已跳过；schema / dup / dangling 等不依赖 op 的检查结果仍然有效\n')
  } else {
    const workDir = mkdtempSync(join(tmpdir(), 'mech-audit-'))
    let index = 0
    try {
      for (const stat of courses) {
        if (stat.shared || !stat.entries) continue
        const formulas = []
        for (const e of stat.entriesList) {
          for (const f of e.formulas || []) formulas.push({ id: e.id, formula: f })
        }
        const sample = formulas.slice(0, 5)
        const bad = []
        for (const item of sample) {
          index += 1
          const why = parseFormula(item.formula, workDir, index)
          if (why) bad.push({ id: item.id, formula: item.formula, why })
        }
        formulaReport.push({ course: stat.course, sampled: sample.length, failed: bad.length, bad })
      }
    } finally {
      rmSync(workDir, { recursive: true, force: true })
    }
    for (const row of formulaReport) {
      for (const item of row.bad) fail(`${row.course}/${item.id}`, `formula 不可解析：${JSON.stringify(item.formula)}（${item.why}）`)
    }
    if (!opProbeOk) skippedChecks.push('supported_op_existence')
    formulaQuality = runFormulaQuality(ONLY_COURSE)
    if (!formulaQuality) warn('formula_quality', '公式质量抽样未返回结果')

    // v1.5-A2：枚举分支种子门槛——op_examples.json 必须为每个 op 的每个
    // mode/variant/kind 取值各给一条种子（legal_grid_sweep 分支覆盖的地基；
    // B4 复核裁决：种子只盖 pwm 分支时，capture 分支的 bug 扫一万组也看不见）。
    try {
      const branchDone = spawnSync(PYTHON, [...PYPROBE.prefix, '-X', 'utf8',
        join(ROOT, 'tools', 'enum_branches.py'), '--json'], {
        cwd: ROOT, encoding: 'utf8', timeout: 300000,
        env: { ...process.env, PYTHONIOENCODING: 'utf-8', PYTHONUTF8: '1' },
      })
      const outLines = String(branchDone.stdout || '').trim().split('\n')
      const branchMap = JSON.parse(outLines[outLines.length - 1] || '{}')
      const examplesPath = join(ROOT, 'scripts', 'op_examples.json')
      const examples = existsSync(examplesPath) ? JSON.parse(readFileSync(examplesPath, 'utf8')) : {}
      let branchTotal = 0
      let branchMissing = 0
      for (const [fullOp, keys] of Object.entries(branchMap)) {
        const colon = fullOp.indexOf(':')
        const kernelName = fullOp.slice(0, colon)
        const opName = fullOp.slice(colon + 1)
        const entry = (examples[kernelName] || {})[opName]
        if (!entry || !entry.spec) {
          fail(`branch_seed/${fullOp}`, 'op_examples.json 无 spec，枚举分支无从覆盖')
          continue
        }
        const seeds = [entry.spec, ...((entry.branch_seeds || []).map((s) => s.spec || {}))]
        for (const [key, values] of Object.entries(keys)) {
          for (const value of values) {
            branchTotal += 1
            const hit = seeds.some((spec) => String(spec[key] ?? '').trim().toLowerCase()
              === String(value).trim().toLowerCase())
            if (!hit) {
              branchMissing += 1
              fail(`branch_seed/${fullOp}`, `枚举分支缺种子：${key}=${value}（主 spec 与 branch_seeds 都没覆盖）`)
            }
          }
        }
      }
      branchSeedStats = { ops: Object.keys(branchMap).length, total: branchTotal, missing: branchMissing }
    } catch (error) {
      warn('branch_seed', `枚举分支门槛执行失败（${error.message}），请检查 tools/enum_branches.py`)
    }
  }
}

// op 需求清单
const opMap = new Map()
for (const stat of courses) {
  if (stat.shared) continue
  for (const e of stat.entriesList) {
    for (const op of e.required_ops || []) {
      const item = opMap.get(op) || { op, covered: 0, exam: new Set(), planned: op.startsWith('planned:') }
      item.covered += 1
      for (const a of e.exam_abilities || []) item.exam.add(a)
      opMap.set(op, item)
    }
  }
}
const opRows = [...opMap.values()]
  .map((x) => ({ op: x.op, covered: x.covered, exam: [...x.exam].sort().join(','),
    status: x.planned ? 'planned'
      : (opProbeOk ? (registered.has(x.op) ? 'existing' : 'MISSING') : 'unknown') }))
  .sort((a, b) => b.covered - a.covered || a.op.localeCompare(b.op))

const targetRows = []
for (const stat of courses) {
  if (stat.shared) continue
  const missing = []
  for (const e of stat.entriesList) {
    if (e.status === 'missing') {
      missing.push({ id: e.id, title: e.title,
        planned: (e.required_ops || []).filter((x) => x.startsWith('planned:')).join(',') })
    }
  }
  targetRows.push({ course: stat.course, missing: missing.length, items: missing })
}

const qualityCourses = (formulaQuality && formulaQuality.courses) || {}
const summary = {
  schema: SCHEMA_ID,
  ops_registered: registered.size,
  ops_by_kernel: seen,
  python_probe: {
    found: PYPROBE.found, backend: PYPROBE.backend, numpy: PYPROBE.numpy,
    skipped_checks: skippedChecks,
  },
  deprecated_keys: {
    knowledgeRate: 'use knowledge_supported_rate; removed in v1.5',
  },
  courses: courses.filter((x) => !x.shared).map((x) => ({
    course: x.course, name: x.name, entries: x.entries, concept: x.concept,
    formula: x.formula, method: x.method, base: x.base, variant: x.variant,
    supported: x.supported, partial: x.partial, missing: x.missing, planned: x.planned,
    knowledge_supported_rate: x.knowledge_supported_rate,
    knowledgeRate: x.knowledgeRate,
    formula_quality: qualityCourses[x.course] || null,
  })),
  shared: courses.filter((x) => x.shared).map((x) => ({
    course: x.course, entries: x.entries, concept: x.concept, formula: x.formula,
    method: x.method, supported: x.supported, partial: x.partial, missing: x.missing,
  })),
  ops: opRows,
  gaps: targetRows,
  formulas: formulaReport,
  formula_quality: (formulaQuality && formulaQuality.formula_quality) || null,
  formula_quality_details: (formulaQuality && formulaQuality.details) || [],
  branch_seed: branchSeedStats,
  violations,
  warnings,
}
if (ONLY_COURSE) {
  summary.scope = ONLY_COURSE
  summary.courses = summary.courses.filter((x) => x.course === ONLY_COURSE)
  summary.shared = []
  summary.gaps = summary.gaps.filter((x) => x.course === ONLY_COURSE)
}

if (AS_JSON) {
  process.stdout.write(JSON.stringify(summary, null, 2) + '\n')
  process.exit(violations.length ? 1 : 0)
}

if (OPS_ONLY) {
  process.stdout.write('op'.padEnd(34) + '覆盖知识点'.padEnd(12) + '影响题型'.padEnd(22) + '状态\n')
  for (const row of opRows) {
    process.stdout.write(String(row.op).padEnd(34) + String(row.covered).padEnd(12)
      + String(row.exam).padEnd(22) + row.status + '\n')
  }
  process.exit(violations.length ? 1 : 0)
}

const shown = ONLY_COURSE
  ? summary.courses.filter((c) => c.course === ONLY_COURSE)
  : summary.courses

if (!ONLY_COURSE) {
  process.stdout.write(`知识库审计 v1.3.0 · schema=${SCHEMA_ID} · 已注册 op=${opProbeOk ? registered.size : '未知（跳过）'}\n`)
  if (skippedChecks.length) {
    process.stdout.write('[SKIPPED] 未找到可用 Python 或 op 枚举失败：'
      + `${skippedChecks.join('、')} 已跳过（不影响 schema/重复/悬空等检查）\n`)
  }
  process.stdout.write('① 逐课清点\n')
}
process.stdout.write(`${'course'.padEnd(16)}${'条目'.padEnd(6)}${'concept'.padEnd(9)}`
  + `${'formula'.padEnd(9)}${'method'.padEnd(8)}${'supported'.padEnd(11)}`
  + `${'partial'.padEnd(9)}${'missing'.padEnd(9)}${'planned'.padEnd(9)}支持率\n`)
for (const row of shown) {
  process.stdout.write(`${row.course.padEnd(16)}${String(row.entries).padEnd(6)}`
    + `${String(row.concept).padEnd(9)}${String(row.formula).padEnd(9)}`
    + `${String(row.method).padEnd(8)}${String(row.supported).padEnd(11)}`
    + `${String(row.partial).padEnd(9)}${String(row.missing).padEnd(9)}`
    + `${String(row.planned).padEnd(9)}${row.knowledge_supported_rate}\n`)
}
if (ONLY_COURSE) {
  const gap = summary.gaps.find((g) => g.course === ONLY_COURSE)
  process.stdout.write('\n③ 缺口（missing 条目 → planned op）\n')
  if (!gap || !gap.items.length) process.stdout.write('（无）\n')
  else for (const item of gap.items) process.stdout.write(`- ${item.id}  ${item.title}  → ${item.planned || '（无 planned）'}\n`)
} else {
  process.stdout.write('\n② op 需求清单（按覆盖知识点数降序，前 25 条）\n')
  process.stdout.write('op'.padEnd(34) + '覆盖'.padEnd(7) + '影响题型'.padEnd(24) + '状态\n')
  for (const row of opRows.slice(0, 25)) {
    process.stdout.write(String(row.op).padEnd(34) + String(row.covered).padEnd(7)
      + String(row.exam).padEnd(24) + row.status + '\n')
  }
  process.stdout.write('\n③ 科目缺口摘要\n')
  for (const gap of summary.gaps) {
    process.stdout.write(`- ${gap.course}：missing ${gap.missing} 条\n`)
  }
  process.stdout.write('\n④ 交叉校验\n')
  process.stdout.write(`- course_matrix knowledge probe 映射：${violations.some((v) => v.includes('matrix')) ? '失败' : '通过'}\n`)
  process.stdout.write(`- supported op 真实性：${!opProbeOk ? '已跳过（无 Python / op 枚举失败）'
    : (violations.some((v) => v.includes('op 不存在')) ? '失败' : '通过')}\n`)
  if (!SCHEMA_ONLY && pythonUsable) {
    const sampled = formulaReport.reduce((a, x) => a + x.sampled, 0)
    const failed = formulaReport.reduce((a, x) => a + x.failed, 0)
    process.stdout.write(`- formulas 抽样解析：${sampled - failed}/${sampled} 通过\n`)
    if (summary.formula_quality) {
      const q = summary.formula_quality
      process.stdout.write(`- formulas 质量：constant_like=${q.constant_like} / degenerate=${q.degenerate}`
        + ` / unsampled=${q.unsampled} / 常数声明=${q.constant_declared}（ok_rate=${q.ok_rate}）\n`)
    }
    if (branchSeedStats) {
      process.stdout.write(`- 枚举分支种子：${branchSeedStats.ops} 个 op / ${branchSeedStats.total} 个分支值，`
        + `缺 ${branchSeedStats.missing} 条\n`)
    }
  } else {
    process.stdout.write('- formulas 解析/质量：已跳过（无 Python）\n')
  }
}

if (warnings.length) {
  process.stdout.write(`\n告警（${warnings.length}）：\n`)
  for (const item of warnings.slice(0, 20)) process.stdout.write(`  · ${item}\n`)
  if (warnings.length > 20) process.stdout.write(`  · 其余 ${warnings.length - 20} 条略\n`)
}
if (violations.length) {
  process.stdout.write(`\n失败（${violations.length}）：\n`)
  for (const item of violations.slice(0, 40)) process.stdout.write(`  · ${item}\n`)
  if (violations.length > 40) process.stdout.write(`  · 其余 ${violations.length - 40} 条略\n`)
} else {
  process.stdout.write('\n审计通过（exit 0）\n')
}
process.exit(violations.length ? 1 : 0)
