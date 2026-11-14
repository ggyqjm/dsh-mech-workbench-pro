#!/usr/bin/env node
/**
 * 课程覆盖表（E2/E3，机器实测）。
 *
 * 用法：
 *   node tools/coverage.mjs           # 人类可读的 14 行表
 *   node tools/coverage.mjs --json    # 机器可读（stdout 一个 JSON）
 *
 * 数据来源：tools/course_matrix.json（唯一事实来源）。
 *   ＊ 每条 probe 真写临时 spec 文件 → `$PY scripts/<内核>.py --spec <文件>`；
 *   ＊ 解析 stdout JSON，按 path（点号路径，支持 data.v[2]/data.voltages.2）取值；
 *   ＊ 与 expect.value 比 rel（相对）或 abs（绝对）；
 *   ＊ 现场统计四件套：通过率 / 教材真题 / 独立复核 / 退化边界 / 量级哨兵。
 *
 * 评分公式（任务书 E3 写死，不许自调）：
 *   得分 = 40*probe通过率 + 20*(真题≥3) + 15*(复核≥2) + 15*(边界≥2) + 10*(哨兵≥1)
 *   其中四个 20/15/15 分项都必须有**实测证据**，不接受自填：
 *     - 真题：source 含引用标识（《书名》/第 N 章/例 N/习题 N/datasheet/手册/规范/年份）
 *             且该 probe 通过、且它的 checks 全绿；
 *     - 复核：该 probe 至少 2 条 checks 且全部 pass；
 *     - 边界：expect_error 的必须真的报错并含期望文本，expect_warning 的必须真的出警告；
 *     - 哨兵：探针真跑通且 warnings 非空。
 *
 * 退出码：0=14 门全达标；1=有课不达标；2=零覆盖（没有任何 probe 跑通）；
 *         3=找不到可用的 Python 解释器（不许静默当成"零覆盖"）。
 *
 * 解释器发现链：MECH_COVERAGE_PYTHON > PYTHON > PATH 上的 python/python3/py >
 *   .dsh/dsh-runtimes/<运行时>/dependencies/python/python.exe >
 *   .dsh/cache/dsh-vision-toolkit/python/<venv>/Scripts/python.exe（优先带 numpy 的）。
 */
import { execSync, spawn, spawnSync } from 'node:child_process'
import { closeSync, existsSync, mkdtempSync, openSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs'
import { homedir, tmpdir } from 'node:os'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const ROOT = dirname(dirname(fileURLToPath(import.meta.url)))
const MATRIX = process.env.MECH_COVERAGE_MATRIX
  || join(ROOT, 'tools', 'course_matrix.json')
// CR-4（数据源扩展）：§2 probe 目录。默认 tools/probes_v2/；MECH_COVERAGE_PROBES_V2
// 只给自检用（指向空目录/临时目录），不影响正常跑法。
const PROBES_V2_DIR = process.env.MECH_COVERAGE_PROBES_V2
  || join(ROOT, 'tools', 'probes_v2')

/** 引用标识：教材《书名》/章/例题/习题、datasheet/手册/规范、带年份的原始文献。 */
const CITATION = /《[^》]+》|第\s*[0-9一二三四五六七八九十]+\s*章|(?:例|习题)\s*[0-9一二三四五六七八九十]|data\s*sheet|datasheet|手册|规范|specification|\b(?:19|20)\d{2}\b/i

function runnable(cmd, args) {
  const done = spawnSync(cmd, args, { encoding: 'utf8', timeout: 60000 })
  return done.status === 0
}

function listDirs(dir) {
  try {
    return readdirSync(dir, { withFileTypes: true })
      .filter((item) => item.isDirectory())
      .map((item) => item.name)
  } catch (error) {
    return []
  }
}

/** 解释器发现链；返回 {cmd, numpy} 或 null。 */
function discoverPython() {
  const candidates = [
    process.env.MECH_COVERAGE_PYTHON,
    process.env.PYTHON,
    'python',
    'python3',
    'py',
  ].filter(Boolean)
  const dshHome = join(homedir(), '.dsh')
  for (const runtime of listDirs(join(dshHome, 'dsh-runtimes'))) {
    const base = join(dshHome, 'dsh-runtimes', runtime, 'dependencies', 'python')
    candidates.push(join(base, 'python.exe'), join(base, 'bin', 'python3'))
  }
  const visionBase = join(dshHome, 'cache', 'dsh-vision-toolkit', 'python')
  for (const item of listDirs(visionBase)) {
    candidates.push(join(visionBase, item, 'Scripts', 'python.exe'))
    candidates.push(join(visionBase, item, 'bin', 'python3'))
    candidates.push(join(visionBase, item, 'python.exe'))
  }
  const looksLikePath = (cmd) => cmd.includes('/') || cmd.includes('\\')
  const usable = candidates.filter((cmd) => (looksLikePath(cmd) ? existsSync(cmd) : true))
  let fallback = null
  for (const cmd of usable) {
    if (runnable(cmd, ['-c', 'import numpy'])) return { cmd, numpy: true }
    if (!fallback && runnable(cmd, ['-c', 'pass'])) fallback = cmd
  }
  return fallback ? { cmd: fallback, numpy: false } : null
}

const picked = discoverPython()
if (!picked) {
  console.error('未找到可用的 Python 解释器，无法实测课程覆盖。')
  console.error('请设置 MECH_COVERAGE_PYTHON=<python.exe 绝对路径>，或确认本机装了 Python + numpy。')
  process.exit(3)
}
const PYTHON = picked.cmd

/** 插件版本（knowledge_gate / probe_due 的分阶段到期判定用）。 */
function pluginVersion() {
  try {
    return String(JSON.parse(readFileSync(join(ROOT, 'package.json'), 'utf8')).version || '0.0.0')
  } catch { return '0.0.0' }
}
const PLUGIN_VERSION = pluginVersion()

/** 语义化版本比较：a ≥ b。 */
function versionAtLeast(a, b) {
  const pa = String(a).split('.').map((x) => parseInt(x, 10) || 0)
  const pb = String(b).split('.').map((x) => parseInt(x, 10) || 0)
  for (let i = 0; i < 3; i += 1) {
    if ((pa[i] || 0) > (pb[i] || 0)) return true
    if ((pa[i] || 0) < (pb[i] || 0)) return false
  }
  return true
}

/**
 * CR-2（v1.5-B1 生效）：knowledgeScore 双门槛的分阶段阈值。
 * course_matrix.knowledge_gate = {"<插件版本>": <knowledgeScore 门槛>}，取
 * 「版本 ≤ 当前插件版本」里最大的那档。v1.5 起门槛机制生效（v1.5 档 = 0，
 * 只亮灯不拦；v1.6 起按表收紧——表值由主管在 course_matrix 里调整）。
 */
function knowledgeGateTarget(matrix, version) {
  const gate = (matrix && matrix.knowledge_gate) || {}
  let best = 0
  for (const [ver, threshold] of Object.entries(gate)) {
    if (versionAtLeast(version, ver) && Number(threshold) > best) best = Number(threshold)
  }
  return best
}

const KERNELS = {
  ee: 'ee.py',
  semi: 'semi.py',
  signal: 'signal.py',
  rf: 'rf.py',
  symbolic: 'symbolic.py',
  comm: 'comm.py',
  mcu: 'mcu.py',
  em: 'em.py',
  dsp: 'dsp.py',
  analog: 'analog.py',
  process: 'process.py',
  digital: 'digital.py',
  ic: 'ic.py',
  hf: 'hf.py',
  concept: 'concept.py',
  viz_figure: 'figure.py',
}

function loadMatrix() {
  if (!existsSync(MATRIX)) {
    return { error: `缺少 ${MATRIX}` }
  }
  try {
    return JSON.parse(readFileSync(MATRIX, 'utf8'))
  } catch (error) {
    return { error: `course_matrix.json 不是合法 JSON：${error.message}` }
  }
}

/**
 * CR-4：加载 tools/probes_v2/<course>.json（目录、格式、解析口径与 probe_audit.py
 * 同一套：doc.course 缺省取文件名，entry.course 缺省取 doc.course，probes 数组）。
 * 只用于知识覆盖点集与 op 覆盖并集；**不参与 legacy 评分、不改门槛/pass/exit**。
 * 目录缺失、文件坏、条目缺 point 都只是"不贡献"——结构错误由 probe_audit 报红。
 * 目录为空时返回空 Map，输出与接入前逐字节一致（向后兼容）。
 */
function loadProbesV2() {
  const byCourse = new Map()
  if (!existsSync(PROBES_V2_DIR)) return byCourse
  let names = []
  try {
    names = readdirSync(PROBES_V2_DIR).filter((name) => name.endsWith('.json')).sort()
  } catch (error) {
    return byCourse
  }
  for (const name of names) {
    try {
      const doc = JSON.parse(readFileSync(join(PROBES_V2_DIR, name), 'utf8'))
      const fallback = String(doc.course || name.replace(/\.json$/, ''))
      for (const entry of doc.probes || []) {
        const course = String(entry.course || fallback)
        if (!byCourse.has(course)) byCourse.set(course, [])
        byCourse.get(course).push(entry)
      }
    } catch (error) {
      /* 坏文件不阻塞 coverage；由 probe_audit / test/cases 另行报红 */
    }
  }
  return byCourse
}

const V2_BY_COURSE = loadProbesV2()

// =============================================================================
// C 批（数据源切换）：课程列表 / probe / 五项证据全部改读 §2（assets/knowledge + probes_v2）。
// legacyScore 公式、target、双门槛、exit 语义保持不变。
// =============================================================================

/** 内核 op → kernel 反查表（v2 的 spec.op 没有 kernel 前缀，需要定位内核脚本）。 */
const KERNEL_OPS = discoverKernelOps()
const OP_TO_KERNEL = new Map()
if (KERNEL_OPS) {
  for (const full of KERNEL_OPS) {
    const sep = full.indexOf(':')
    const opName = full.slice(sep + 1)
    // 首次匹配优先（与 probe_audit 同向：同名 op 取先注册的内核）。
    if (!OP_TO_KERNEL.has(opName)) OP_TO_KERNEL.set(opName, full.slice(0, sep))
  }
}

/** 课程列表改从 assets/knowledge/*.json 扫（rf_ic + hf_circuit 合并为 rf；_template/_schema/_base 不算）。 */
const COURSE_ORDER = ['circuit', 'signals', 'semi_physics', 'device', 'process', 'analog',
  'digital', 'analog_ic', 'digital_ic', 'rf', 'em', 'comm', 'dsp', 'mcu']
function loadCoursesFromKnowledge() {
  const raw = new Map()
  let names = []
  try {
    names = readdirSync(join(ROOT, 'assets', 'knowledge'))
      .filter((n) => n.endsWith('.json')
        && !n.endsWith('_template.json')
        && !n.endsWith('_schema.json')
        && !n.endsWith('_base.json'))
      .sort()
  } catch (error) {
    return []
  }
  for (const name of names) {
    try {
      const doc = JSON.parse(readFileSync(join(ROOT, 'assets', 'knowledge', name), 'utf8'))
      const id = String(doc.course || name.replace(/\.json$/, ''))
      raw.set(id, { id, name: String(doc.name || id) })
    } catch (error) { /* 坏文件不阻塞，由 knowledge_audit 报红 */ }
  }
  const courses = []
  const rfName = (raw.get('hf_circuit') || raw.get('rf_ic') || { name: '高频电子线路' }).name
  for (const id of COURSE_ORDER) {
    if (id === 'rf') {
      courses.push({ id: 'rf', name: rfName, target: 90 })
    } else {
      const c = raw.get(id)
      if (c) courses.push({ id, name: c.name, target: id === 'mcu' ? 60 : 90 })
    }
  }
  return courses
}
const COURSES = loadCoursesFromKnowledge()

/** v2 source（对象或字符串）归一为可被 CITATION 检测的文本。 */
function sourceToText(source) {
  if (!source) return ''
  if (typeof source === 'string') return source
  const s = source
  return [s.textbook, s.chapter, s.section, s.problem, s.datasheet, s.note, s.source]
    .filter(Boolean).join(' ')
}

/**
 * 将 §2 probe 归一化为 legacy runProbe 口径：
 *   - op：v2.op（带 kernel:）或由 spec.op 经 OP_TO_KERNEL 反查；
 *   - expect：expected 字典里除 ok / error_contains 外的数值键 → {path, value, rel}；
 *     ok 键也作为数值断言（true→1 / false→0），与 probe_audit.run_p6 同向；
 *   - expect_error：expected.error_contains 优先，否则 legacy expect_error 字段；
 *   - sentinel：expected 恰为 {"ok":1} 的"只验不崩"探针（会产出 warnings）。
 */
function normalizeV2Entry(v2) {
  const expected = v2.expected || {}
  const evidence = v2.evidence || '.'
  const expect = []
  let expectError = v2.expect_error
  const expectWarning = v2.expect_warning
  for (const [key, want] of Object.entries(expected)) {
    if (key === 'error_contains') { expectError = String(want); continue }
    const path = `${evidence}.${key}`
    if (typeof want === 'string') {
      expect.push({ path, equals: want })
    } else {
      expect.push({ path, value: want, rel: v2.tolerance ?? 0.01 })
    }
  }
  const opRaw = String(v2.op || (v2.spec && v2.spec.op) || '')
  let op
  if (opRaw.includes(':')) op = opRaw
  else {
    const kernel = OP_TO_KERNEL.get(opRaw)
    op = kernel ? `${kernel}:${opRaw}` : opRaw
  }
  const sentinel = Object.keys(expected).length === 1 && expected.ok === 1
  return {
    op,
    probe: v2.spec || {},
    expect,
    expect_error: expectError,
    expect_warning: expectWarning,
    source: sourceToText(v2.source),
    sentinel,
    cap: v2.cap || v2.id || '',
    kind: v2.kind || '',
    knowledge: v2.point ? [v2.point] : [],
  }
}

/** 知识库：返回该课程的 supported id 集合、exam_types 与条目表（rf 合并 rf_ic/hf_circuit）。 */
function loadKnowledge(courseId) {
  const files = courseId === 'rf' ? ['rf_ic', 'hf_circuit'] : [courseId]
  const supported = new Set()
  const entries = []
  const examTypes = new Set()
  for (const name of files) {
    const path = join(ROOT, 'assets', 'knowledge', `${name}.json`)
    if (!existsSync(path)) continue
    try {
      const doc = JSON.parse(readFileSync(path, 'utf8'))
      for (const t of doc.exam_types || []) examTypes.add(t)
      for (const e of doc.entries || []) {
        entries.push(e)
        if (e.status === 'supported') supported.add(e.id)
      }
    } catch (error) {
      /* 知识库坏了不阻塞 probe 实测，由 knowledge_audit 报错 */
    }
  }
  return { supported, entries, examTypes: [...examTypes] }
}

/** 点号路径取值：data.v[2] / data.voltages.2 / data.checks[0].pass */
function valueAt(root, path) {
  const tokens = []
  for (const part of String(path).split('.')) {
    if (!part) continue
    const base = part.replace(/\[(\d+)\]/g, '')
    if (base) tokens.push(base)
    const indexRe = /\[(\d+)\]/g
    let hit
    while ((hit = indexRe.exec(part)) !== null) tokens.push(Number(hit[1]))
  }
  let cur = root
  for (const token of tokens) {
    if (cur === null || cur === undefined) return undefined
    if (typeof token === 'number') {
      if (Array.isArray(cur)) {
        cur = cur[token]
      } else {
        cur = cur[String(token)]
      }
      continue
    }
    if (cur[token] === undefined && !Number.isNaN(Number(token)) && cur[Number(token)] !== undefined) {
      cur = cur[Number(token)]
      continue
    }
    cur = cur[token]
  }
  return cur
}

function near(actual, item) {
  const target = item.value
  const value = typeof actual === 'object' && actual !== null ? Number(actual.value) : Number(actual)
  if (!Number.isFinite(value) || !Number.isFinite(target)) return false
  const tol = item.rel !== undefined
    ? Math.abs(item.rel * (Math.abs(target) || 1))
    : (item.abs !== undefined ? item.abs : 1e-9)
  return Math.abs(value - target) <= tol
}

async function runProbe(courseId, index, entry, workDir) {
  if (entry.todo) return { pass: false, reason: 'todo（能力尚未实现）' }
  const kernel = String(entry.op || '').split(':')[0]
  if (!KERNELS[kernel]) return { pass: false, reason: `未知内核 "${kernel}"` }
  const expect = entry.expect || []
  if (!expect.length && !entry.expect_error && !entry.expect_warning) {
    return { pass: false, reason: 'expect 为空（不算通过）' }
  }
  const specPath = join(workDir, `${courseId}_${index}.json`)
  try {
    writeFileSync(specPath, JSON.stringify(entry.probe ?? {}), 'utf8')
  } catch (error) {
    return { pass: false, reason: `写临时 spec 失败：${error.message}` }
  }
  // v1.7.2 T3：stdio 改走文件句柄 + 异步 spawn（6 并发池）——孙进程（kernel
  // 再 spawn 的 tectonic 等）超时后仍持有**管道**会让 spawnSync 排空永不返回
  // （Windows 挂死 50 分钟的病根）；文件句柄无管道可排。超时 120s（任务书
  // 口径）到点 taskkill /T 整树杀，判失败不挂住。
  const capPath = join(workDir, `${courseId}_${index}.out.txt`)
  const capFd = openSync(capPath, 'w')
  const child = spawn(PYTHON, ['-X', 'utf8', join(ROOT, 'scripts', KERNELS[kernel]),
    '--spec', specPath], {
    cwd: ROOT,
    env: { ...process.env, PYTHONIOENCODING: 'utf-8', PYTHONUTF8: '1' },
    stdio: ['ignore', capFd, capFd],
  })
  let timedOut = false
  const timer = setTimeout(() => {
    timedOut = true
    try {
      execSync(`taskkill /T /F /PID ${child.pid}`, { stdio: 'ignore' })
    } catch (error) { /* 已退出 */ }
  }, 120000)
  const exitCode = await new Promise((resolve) => {
    child.on('exit', (code) => resolve(code))
    child.on('error', () => resolve(-1))
  })
  clearTimeout(timer)
  closeSync(capFd)
  const text = timedOut
    ? '(probe 超时 120s，已 taskkill /T)'
    : readFileSync(capPath, 'utf8').trim()
  const lines = text.split('\n').filter((line) => line.trim())
  let result
  try {
    // Python json.dumps 会把 inf/nan 写成 Infinity/NaN（JSON.parse 不认），先归一化
    const last = lines[lines.length - 1]
      .replace(/-?Infinity/g, 'null')
      .replace(/NaN/g, 'null')
    result = JSON.parse(last)
  } catch (error) {
    return { pass: false, reason: `stdout 不是 JSON（exit=${exitCode}）：${text.slice(-160)}` }
  }
  const warnings = result.warnings || []
  const checks = result.checks || []
  const checksOk = checks.filter((item) => item.pass).length
  const checksFailed = checks.length - checksOk

  if (entry.expect_error !== undefined) {
    // 边界证据必须是「真的报错且报的是期望的那个」，只看 ok=false 不算。
    const good = result.ok === false && String(result.error || '').includes(entry.expect_error)
    return {
      pass: good,
      reason: good ? '' : `期望错误含「${entry.expect_error}」，实际：${result.ok ? 'ok=true' : result.error}`,
      error_edge: good,
      checks_ok: 0, checks_total: 0, checks_failed: 0,
    }
  }
  if (entry.expect_warning !== undefined) {
    const hasWarning = result.ok === true
      && warnings.some((item) => String(item).includes(entry.expect_warning))
    if (!hasWarning) {
      // 没出期望的警告就是边界未触及，不许记成边界证据。
      return {
        pass: false,
        reason: `期望 warning 含「${entry.expect_warning}」，实际 warnings=${JSON.stringify(warnings).slice(0, 120)}`,
        warning_edge: false, checks_ok: checksOk, checks_total: checks.length,
        checks_failed: checksFailed, warnings,
      }
    }
    const failures = []
    for (const item of expect) {
      const actual = valueAt(result, item.path)
      const good = item.equals !== undefined
        ? String(actual).replace(/\s+/g, '') === String(item.equals).replace(/\s+/g, '')
        : near(actual, item)
      if (!good) failures.push(`${item.path}=${JSON.stringify(actual)}，期望 ${JSON.stringify(item.value)}`)
    }
    return {
      pass: failures.length === 0,
      reason: failures.slice(0, 2).join('；'),
      warning_edge: true, checks_ok: checksOk, checks_total: checks.length,
      checks_failed: checksFailed, warnings,
    }
  }
  if (result.ok !== true) {
    return { pass: false, reason: `内核报错：${result.error}`, checks_ok: 0, checks_total: 0, checks_failed: 0 }
  }
  const failures = []
  for (const item of expect) {
    const actual = valueAt(result, item.path)
    const good = item.equals !== undefined
      ? String(actual).replace(/\s+/g, '') === String(item.equals).replace(/\s+/g, '')
      : near(actual, item)
    if (!good) {
      const wanted = item.equals !== undefined ? item.equals : item.value
      failures.push(`${item.path}=${JSON.stringify(actual)}，期望 ${JSON.stringify(wanted)}`)
    }
  }
  return {
    pass: failures.length === 0,
    reason: failures.slice(0, 2).join('；'),
    checks_ok: checksOk,
    checks_total: checks.length,
    checks_failed: checksFailed,
    warnings,
  }
}

const summary = loadMatrix()
if (summary.error) {
  console.error(summary.error)
  process.exit(2)
}

const workDir = mkdtempSync(join(tmpdir(), 'mech-coverage-'))
const rows = []
try {
  // v1.7.2 T3：probe 池 6 并发——1091 个 probe × ~0.7s 串行 ≈ 14 分钟，
  // 压到 ~3 分钟，run_all 的 25 分钟总预算才装得下；结果按原序聚合，
  // 每门课的评分逻辑一字不动。
  const jobs = []
  const jobBase = new Map()
  for (const course of COURSES) {
    jobBase.set(course.id, jobs.length)
    const probes = (V2_BY_COURSE.get(course.id) || []).map(normalizeV2Entry)
    probes.forEach((entry, index) => jobs.push({ course, index, entry }))
  }
  const outcomes = new Array(jobs.length)
  let nextJob = 0
  async function poolWorker() {
    while (nextJob < jobs.length) {
      const i = nextJob++
      const job = jobs[i]
      try {
        outcomes[i] = await runProbe(job.course.id, job.index, job.entry, workDir)
      } catch (error) {
        outcomes[i] = { pass: false, reason: `probe 异常：${error.message}` }
      }
    }
  }
  await Promise.all(Array.from({ length: 6 }, () => poolWorker()))
  for (const course of COURSES) {
    const base = jobBase.get(course.id)
    const probes = (V2_BY_COURSE.get(course.id) || []).map(normalizeV2Entry)
    let passed = 0
    let textbook = 0
    let checks = 0
    let edges = 0
    let sentinels = 0
    const failures = []
    probes.forEach((entry, index) => {
      const outcome = outcomes[base + index]
      if (outcome.pass) passed += 1
      else failures.push(`${entry.cap}：${outcome.reason}`)
      const source = String(entry.source || '').trim()
      const checksTotal = outcome.checks_total || 0
      const checksFailed = outcome.checks_failed || 0
      const checksAllGreen = checksTotal > 0 && checksFailed === 0
      // 真题证据：有引用标识 + 该 probe 实测通过 + 它的复核全绿（缺一条都不算）。
      if (source && CITATION.test(source) && outcome.pass && checksAllGreen) textbook += 1
      // 复核证据：至少 2 条独立 checks 且全部 pass。
      if (checksTotal >= 2 && checksFailed === 0) checks += 1
      // 边界证据：真的报错并含期望文本，或真的出了期望的警告。
      if (outcome.error_edge === true || outcome.warning_edge === true) edges += 1
      if (entry.sentinel && Array.isArray(outcome.warnings) && outcome.warnings.length) sentinels += 1
    })
    const cases = probes.length
    const rate = cases ? passed / cases : 0
    const legacyScore = Math.round((40 * rate
      + (textbook >= 3 ? 20 : 0)
      + (checks >= 2 ? 15 : 0)
      + (edges >= 2 ? 15 : 0)
      + (sentinels >= 1 ? 10 : 0)) * 10) / 10
    // v1.3.0：知识库口径（字段改名 knowledge_probe_rate，避免与审计的
    // knowledge_supported_rate 同名不同义；旧键 knowledge_rate 保留到 v1.5）。
    const knowledge = loadKnowledge(course.id)
    const knProbes = probes.filter((p) => p.kind === 'knowledge')
    const mappingErrors = knProbes.filter((p) => !Array.isArray(p.knowledge)
      || !p.knowledge.length)
    for (const p of mappingErrors) {
      failures.push(`${p.cap}：kind=knowledge 但缺少 knowledge 映射（knowledge id）`)
    }
    const covered = new Set()
    for (const p of probes) {
      for (const id of p.knowledge || []) if (knowledge.supported.has(id)) covered.add(id)
    }
    // CR-4：§2 probe 的 point 并入同一知识点集合（Set 去重，同点多条只算一次）；
    // 分母（knowledge.supported）与此前完全一致。
    for (const p of V2_BY_COURSE.get(course.id) || []) {
      const point = p && p.point
      if (typeof point === 'string' && knowledge.supported.has(point)) covered.add(point)
    }
    const knowledgeProbeRate = knowledge.supported.size
      ? Math.round((covered.size / knowledge.supported.size) * 1000) / 1000 : null
    const coveredExam = new Set()
    for (const e of knowledge.entries) {
      if (!covered.has(e.id)) continue
      for (const a of e.exam_abilities || []) coveredExam.add(a)
    }
    const examCovered = knowledge.examTypes.length
      ? coveredExam.size / knowledge.examTypes.length : 0
    const knowledgeScore = knowledgeProbeRate === null ? null
      : Math.round((70 * knowledgeProbeRate
        + 20 * Math.min(1, textbook / 3)
        + 10 * examCovered) * 10) / 10
    const crossMapped = knProbes.length
      ? Math.round(((knProbes.length - mappingErrors.length) / knProbes.length) * 1000) / 1000
      : null
    const target = Number(course.target ?? 90)
    // CR-2（v1.5-B1）：knowledgeScore 进 pass 判定（双门槛），分阶段阈值见
    // knowledge_gate；同时逐课亮红/黄/绿档位灯（<0.3 红 / <0.6 黄 / ≥0.6 绿，
    // 按 knowledge_probe_rate），分母（supported 总数）与覆盖数并列输出——
    // 杜绝"平均 100 但覆盖率 2%"的错觉。
    const knowledgeTarget = knowledgeGateTarget(summary, PLUGIN_VERSION)
    const knowledgeGrade = knowledgeProbeRate === null ? null
      : (knowledgeProbeRate < 0.3 ? '红' : (knowledgeProbeRate < 0.6 ? '黄' : '绿'))
    const failures2 = failures
    if (knowledgeScore !== null && knowledgeScore < knowledgeTarget) {
      failures2.push(`knowledgeScore ${knowledgeScore} < 本期门槛 ${knowledgeTarget}`
        + `（CR-2 分阶段，course_matrix.knowledge_gate）`)
    }
    rows.push({
      id: course.id,
      name: course.name,
      target,
      cases,
      passed,
      textbook,
      checks,
      edges,
      sentinels,
      score: legacyScore,
      legacy_score: legacyScore,
      knowledge_supported: knowledge.supported.size,
      knowledge_covered: covered.size,
      knowledge_cross_mapped: crossMapped,
      knowledge_probe_rate: knowledgeProbeRate,
      // deprecated（B4）：旧键保留一份，v1.5 移除
      knowledge_rate: knowledgeProbeRate,
      knowledge_score: knowledgeScore,
      knowledge_grade: knowledgeGrade,
      knowledge_target: knowledgeTarget,
      pass: cases > 0 && legacyScore >= target
        && (knowledgeScore === null || knowledgeScore >= knowledgeTarget),
      failures: failures2,
    })
  }
} finally {
  try { rmSync(workDir, { recursive: true, force: true }) } catch (error) { /* 临时目录清不掉不影响结论 */ }
}

const totalPassed = rows.reduce((acc, row) => acc + row.passed, 0)
const zeroCoverage = totalPassed === 0
const mappingFailures = rows.reduce((acc, row) => acc
  + row.failures.filter((f) => f.includes('缺少 knowledge 映射')).length, 0)

// Z-7：探针 op 覆盖率自检——probe 触及的 op 数 / 七内核注册的 op 总数。
// "14 门课 100 分"只证明被探针触到的 op；覆盖率 < 0.90 说明一半以上 op 没有
// 任何实测探针，仪表本身就要红。op 清单由现场 import 内核得出（不是硬编码 222）。
function discoverKernelOps() {
  // 用 importlib + 自定义模块名加载，避免 scripts/signal.py 遮蔽 stdlib signal
  // （否则 numpy 内部 import signal 拿到半初始化的本仓 signal.py → 循环导入）。
  const snippet = [
    'import json, os, importlib.util',
    "scripts = os.path.join(os.getcwd(), 'scripts')",
    'out = {}',
    'for name in ["ee", "semi", "signal", "rf", "symbolic", "comm", "mcu", "concept", "em", "dsp", "analog", "process", "digital", "ic", "hf"]:',
    '    try:',
    '        spec = importlib.util.spec_from_file_location(f"mech_{name}_kernel", os.path.join(scripts, f"{name}.py"))',
    '        mod = importlib.util.module_from_spec(spec)',
    '        spec.loader.exec_module(mod)',
    '        out[name] = sorted(getattr(mod, "OPS", []))',
    '    except Exception as exc:',
    '        out[name] = []',
    'print(json.dumps(out))',
  ].join('\n')
  const opsPath = join(mktemp(), 'ops.out.txt')
  function mktemp() {
    return mkdtempSync(join(tmpdir(), 'cov-ops-'))
  }
  const opsFd = openSync(opsPath, 'w')
  const done = spawnSync(PYTHON, ['-X', 'utf8', '-c', snippet], {
    cwd: ROOT,
    encoding: 'utf8',
    timeout: 120000,
    env: { ...process.env, PYTHONIOENCODING: 'utf-8', PYTHONUTF8: '1' },
    stdio: ['ignore', opsFd, opsFd],
  })
  closeSync(opsFd)
  try {
    const last = readFileSync(opsPath, 'utf8').trim().split('\n').filter(Boolean).pop()
    const parsed = JSON.parse(last)
    const ops = new Set()
    for (const [kernel, list] of Object.entries(parsed)) {
      for (const op of list) ops.add(`${kernel}:${op}`)
    }
    return ops
  } catch (error) {
    return null
  }
}

const kernelOps = KERNEL_OPS
const probedOps = new Set()
// C 批：probe 全部来自 §2，spec.op 经 OP_TO_KERNEL 反查为 kernel:op 计入覆盖。
for (const entries of V2_BY_COURSE.values()) {
  for (const entry of entries) {
    const op = String((entry && entry.spec && entry.spec.op) || '')
    if (!op) continue
    const full = entry.op && String(entry.op).includes(':') ? String(entry.op)
      : (OP_TO_KERNEL.get(op) ? `${OP_TO_KERNEL.get(op)}:${op}` : '')
    if (full) probedOps.add(full)
  }
}
let opCoverage = null
let opCoverageOk = false
const opsWithoutProbe = []
let overdueOps = []
if (kernelOps && kernelOps.size) {
  let covered = 0
  for (const op of probedOps) if (kernelOps.has(op)) covered += 1
  opCoverage = Math.round((covered / kernelOps.size) * 1000) / 1000
  opCoverageOk = opCoverage >= 0.9
  // v1.5-B2：探针门槛分档收紧——目标「全部注册 op 都有探针」；无 probe 的 op 按
  // course_matrix.probe_due 的版本宽限，无宽限或宽限已过期（≤ 当前插件版本）直接红。
  for (const op of kernelOps) {
    if (!probedOps.has(op)) {
      const due = String((summary.probe_due || {})[op] || '')
      opsWithoutProbe.push({ op, due: due || null })
      if (!due || versionAtLeast(PLUGIN_VERSION, due)) overdueOps.push(op)
    }
  }
  opsWithoutProbe.sort((a, b) => a.op.localeCompare(b.op))
}
const probeGateOk = Boolean(opCoverageOk) && overdueOps.length === 0

if (process.argv.includes('--json')) {
  const average = Math.round(rows.reduce((acc, row) => acc + row.score, 0) / Math.max(1, rows.length) * 10) / 10
  process.stdout.write(JSON.stringify({
    python: PYTHON,
    python_has_numpy: picked.numpy,
    version: summary.version,
    plugin_version: PLUGIN_VERSION,
    courses_total: rows.length,
    courses_pass: rows.filter((row) => row.pass).length,
    average,
    zero_coverage: zeroCoverage,
    mapping_failures: mappingFailures,
    deprecated_keys: {
      knowledge_rate: 'use knowledge_probe_rate; removed in v1.5',
    },
    knowledge_gate: {
      thresholds: (summary.knowledge_gate || {}),
      current_target: knowledgeGateTarget(summary, PLUGIN_VERSION),
    },
    op_coverage: opCoverage,
    op_coverage_ok: opCoverageOk,
    probe_gate_ok: probeGateOk,
    op_coverage_detail: {
      kernel_ops: kernelOps ? kernelOps.size : null,
      probed_ops: probedOps.size,
      without_probe: opsWithoutProbe,
      overdue_no_probe: overdueOps,
    },
    rows,
  }, null, 2) + '\n')
  process.exitCode = zeroCoverage ? 2
    : (rows.every((row) => row.pass) && probeGateOk && !mappingFailures ? 0 : 1)
} else {
  process.stdout.write('课程覆盖表（E3 实测·四项证据均需现场验证）\n'
    + 'legacy 评分 = 40*probe通过率 + 20*(真题≥3) + 15*(复核≥2) + 15*(边界≥2) + 10*(哨兵≥1)\n'
    + 'CR-2（v1.5-B1 生效）：pass 为双门槛——legacy ≥ 目标 且 knowledgeScore ≥ 本期门槛'
    + `（当前插件 v${PLUGIN_VERSION}，门槛 ${knowledgeGateTarget(summary, PLUGIN_VERSION)}，`
    + '分阶段表在 course_matrix.knowledge_gate）\n'
    + '档位灯按 knowledge_probe_rate：<0.3 红 / <0.6 黄 / ≥0.6 绿；'
    + '知识覆盖=已覆盖知识点/分母（该课 supported 总数）\n\n')
  process.stdout.write(`${'课程'.padEnd(22)}${'目标'.padEnd(5)}${'分'.padEnd(7)}`
    + `${'probe'.padEnd(9)}${'真题'.padEnd(6)}${'复核'.padEnd(6)}${'边界'.padEnd(6)}`
    + `${'哨兵'.padEnd(6)}${'知识覆盖'.padEnd(12)}${'档位'.padEnd(5)}判定\n`)
  for (const row of rows) {
    const kr = row.knowledge_probe_rate === null ? '-'
      : `${row.knowledge_covered}/${row.knowledge_supported}`
    process.stdout.write(`${row.name.padEnd(22)}${String(row.target).padEnd(5)}`
      + `${String(row.score).padEnd(7)}${`${row.passed}/${row.cases}`.padEnd(9)}`
      + `${String(row.textbook).padEnd(6)}${String(row.checks).padEnd(6)}`
      + `${String(row.edges).padEnd(6)}${String(row.sentinels).padEnd(6)}`
      + `${String(kr).padEnd(12)}${String(row.knowledge_grade || '-').padEnd(5)}`
      + `${row.pass ? 'OK' : '未达标'}\n`)
  }
  const average = Math.round(rows.reduce((acc, row) => acc + row.score, 0) / Math.max(1, rows.length) * 10) / 10
  process.stdout.write(`\n平均 ${average}（legacy 口径）   达标 ${rows.filter((row) => row.pass).length}/${rows.length}   `
    + `Python：${PYTHON}${picked.numpy ? '' : '（缺 numpy，probe 会大面积失败）'}\n`)
  if (opCoverage === null) {
    process.stdout.write('探针 op 覆盖率：无法统计（内核 op 清单获取失败）\n')
  } else {
    process.stdout.write(`探针 op 覆盖率：${opCoverage}（${probedOps.size}/${kernelOps.size} 个 op 有探针，`
      + `门槛 0.90 → ${opCoverageOk ? 'OK' : '不达标'}）\n`)
    if (opsWithoutProbe.length) {
      process.stdout.write(`无 probe 的 op（${opsWithoutProbe.length} 个，目标：全部注册 op 有探针；`
        + '宽限表 course_matrix.probe_due）：\n')
      for (const item of opsWithoutProbe.slice(0, 40)) {
        process.stdout.write(`  - ${item.op}${item.due ? `（宽限至 v${item.due}）` : '（无宽限——立即红）'}\n`)
      }
      if (opsWithoutProbe.length > 40) {
        process.stdout.write(`  · 其余 ${opsWithoutProbe.length - 40} 条略\n`)
      }
    } else {
      process.stdout.write('无 probe 的 op：0（全部注册 op 都有探针）\n')
    }
    process.stdout.write(`宽限已过期的无 probe op：${overdueOps.length} 个 → ${overdueOps.length ? '红（exit 1）' : '无'}\n`)
  }
  const failedRows = rows.filter((row) => !row.pass)
  if (failedRows.length) {
    process.stdout.write('未达标：\n')
    for (const row of failedRows) {
      process.stdout.write(`  - ${row.name}（${row.score}）${row.id}\n`)
      for (const failure of row.failures.slice(0, 6)) {
        process.stdout.write(`      · ${failure}\n`)
      }
      if (row.failures.length > 6) process.stdout.write(`      · 其余 ${row.failures.length - 6} 条失败略\n`)
    }
    process.stdout.write(zeroCoverage
      ? '\n零覆盖：没有任何 probe 跑通（exit 2）\n'
      : '\n有课未达标（exit 1）\n')
  } else if (overdueOps.length) {
    process.stdout.write(`\n${overdueOps.length} 个 op 的探针宽限已过期（probe_due ≤ v${PLUGIN_VERSION}）`
      + '——按 v1.5-B2 直接红（exit 1）\n')
  }
  process.exitCode = zeroCoverage ? 2
    : (failedRows.length || !probeGateOk || mappingFailures ? 1 : 0)
}
