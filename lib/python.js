/**
 * Python 解释器解析与脚本调用。
 *
 * 依赖分三档，由 `requirement` 声明，脚本各取所需：
 *   * `base`       —— numpy + Pillow（随包的 Office 运行时就够，绘图兜底与图像处理用它）
 *   * `matplotlib` —— 再加 matplotlib（通用出图引擎的首选后端）
 *   * `sympy`      —— 再加 sympy（通用符号求解内核）
 * 也可以直接传模块名数组或逗号分隔的模块名，按需扩展而不必改这里。
 *
 * two 个刻意选择：
 *  1. spec 走临时文件而不是命令行，避免 Windows 命令行长度上限截断大图数据；
 *  2. 子进程的 stdout/stderr **写文件而不是管道** —— 受限沙箱里 Node 用管道 stdio
 *     捕获子进程输出会 `spawn EPERM`，文件通道在受限与非受限环境下都可用。
 *
 * @module dsh-mech-workbench-pro/lib/python
 */

import { spawn, spawnSync } from 'node:child_process'
import { existsSync, readdirSync, statSync } from 'node:fs'
import { createHash } from 'node:crypto'
import { mkdtemp, open, readFile, rm, writeFile } from 'node:fs/promises'
import { homedir, tmpdir } from 'node:os'
import { delimiter, dirname, join, resolve as resolvePath } from 'node:path'
import { fileURLToPath } from 'node:url'

import {
  getWorkerStats,
  prewarmWorker,
  resetWorkerStats,
  runInWorker,
  setWorkerWarnLogger,
  shutdownWorkers,
} from './worker_pool.js'
import { getExtensionScriptPolicy } from './extensions.js'

const SCRIPTS_DIR = fileURLToPath(new URL('../scripts', import.meta.url))

/** 插件根目录（安装后是 node_modules/dsh-mech-workbench）。 */
const PLUGIN_ROOT = fileURLToPath(new URL('..', import.meta.url))

/**
 * 随包 vendored 的**纯 Python** 依赖目录（sympy / mpmath）。
 * 由 `tools/vendor_pylibs.py` 生成：全程只是普通文件写入，绕开 pip 在受限沙箱里
 * 解包/改名被拒的问题，而且随插件包一起走，换机器不需要重新联网装。
 */
const PYLIBS = join(PLUGIN_ROOT, '.pylibs')

/**
 * 非致命告警的去处（目前用于"临时目录清理失败"）。
 * index.js 在 apply() 里通过 setPythonWarnLogger 接到宿主 logger 上；
 * 没接上时退回 console.warn，不影响主流程。
 */
let warnLog = (message) => console.warn(message)

/** 接入宿主 logger（可选）。 */
export function setPythonWarnLogger(fn) {
  if (typeof fn === 'function') {
    warnLog = fn
    setWorkerWarnLogger(fn)
  }
}

/** 调告警通道；日志通道自身故障绝不反过来影响主流程。 */
function warn(message) {
  try {
    warnLog(message)
  } catch {
    /* 忽略 */
  }
}

/**
 * DSH 桌面版随安装包带的运行时目录名：现役布局是 `runtime`，
 * 早期文档与旧安装写的是 `office-runtime`，两种都认。
 */
const DESKTOP_RUNTIME_DIRS = ['runtime', 'office-runtime']

/** 静默列目录（不存在 / 无权限 → 空数组）。 */
function listDirs(path) {
  try {
    return readdirSync(path, { withFileTypes: true })
      .filter((entry) => entry.isDirectory())
      .map((entry) => entry.name)
  } catch {
    return []
  }
}

/** 某个运行时根目录下的解释器路径。 */
function runtimePython(root) {
  return join(root, 'dependencies', 'python', process.platform === 'win32' ? 'python.exe' : 'python3')
}

/**
 * 随 DSH 一起安装的 Python 候选（已做存在性过滤，按可信度排序）。
 *
 * 1. `<安装目录>/resources/{runtime,office-runtime}/primary-runtime/dependencies/python/`
 *    —— 桌面版随包的运行时。**没有 office-runtime 目录**的新版 DSH 只能靠 `runtime`：
 *    0.3.1 只拼了 office-runtime，于是一个候选都命中不了，线上能用全靠手工设 DSH_MECH_PYTHON。
 * 2. `~/.dsh/dsh-runtimes/<代次>/dependencies/python/`
 *    —— DSH 自管运行时，升级会切代次，所以按目录名发现而不是写死。
 * 3. `~/.dsh/cache/<插件>/python/<发行包>/Scripts/python[.exe]`
 *    —— 其它插件（如 vision-toolkit）自带的 venv 缓存。这是**别的插件**的资产，
 *       只在前两类都不可用时兜底（例如随包运行时没装 matplotlib），
 *       每个候选都要过一遍依赖探测，选错了不会被采用。
 *
 * 一个都不能用时返回空数组，由 `pythonCandidates()` 继续降级到 PATH。
 */
function bundledPythonCandidates() {
  const out = []
  const add = (path) => {
    if (path && !out.includes(path) && existsSync(path)) out.push(path)
  }
  try {
    const installRoot = process.execPath ? dirname(process.execPath) : ''
    for (const dir of DESKTOP_RUNTIME_DIRS) {
      if (installRoot) add(runtimePython(join(installRoot, 'resources', dir, 'primary-runtime')))
    }
    // 旧配置项：直接指向 resources 目录本身
    const resources = process.env.DSH_DESKTOP_OFFICE_RESOURCES
    if (resources) add(runtimePython(resources))

    const home = homedir()
    const runtimeRoot = join(home, '.dsh', 'dsh-runtimes')
    const runtimes = listDirs(runtimeRoot).sort((a, b) => {
      const prefer = Number(b === 'dsh-primary-runtime') - Number(a === 'dsh-primary-runtime')
      return prefer || a.localeCompare(b)
    })
    for (const name of runtimes) add(runtimePython(join(runtimeRoot, name)))

    const cacheRoot = join(home, '.dsh', 'cache')
    const venvBin = process.platform === 'win32' ? 'Scripts' : 'bin'
    const venvPython = process.platform === 'win32' ? 'python.exe' : 'python3'
    for (const plugin of listDirs(cacheRoot)) {
      for (const dist of listDirs(join(cacheRoot, plugin, 'python'))) {
        add(join(cacheRoot, plugin, 'python', dist, venvBin, venvPython))
      }
    }
  } catch {
    /* 列目录失败就当没有候选，交给 PATH 兜底 */
  }
  return out
}

const REQUIREMENT_ALIASES = {
  base: ['numpy', 'PIL'],
  image: ['numpy', 'PIL'],
  matplotlib: ['numpy', 'PIL', 'matplotlib'],
  viz: ['numpy', 'PIL', 'matplotlib'],
  sympy: ['numpy', 'sympy'],
  symbolic: ['numpy', 'sympy'],
  math: ['numpy', 'sympy'],
  'sympy+matplotlib': ['numpy', 'sympy', 'matplotlib'],
  full: ['numpy', 'PIL', 'matplotlib', 'sympy'],
}

/**
 * 把 `requirement` 归一化成模块清单。
 *
 * @param requirement - 档位名、模块名数组，或逗号分隔的模块名。
 * @returns 模块名数组（非空）。
 */
export function requiredModules(requirement = 'base') {
  if (Array.isArray(requirement)) {
    const list = requirement.map((name) => String(name).trim()).filter(Boolean)
    return list.length ? list : REQUIREMENT_ALIASES.base
  }
  const key = String(requirement ?? 'base').trim()
  if (REQUIREMENT_ALIASES[key]) return REQUIREMENT_ALIASES[key]
  // 加号也当分隔符：写成 numpy+matplotlib 的调用很自然，原先会被当成一个模块名
  // 去 import，报出来的却是"缺少 numpy+matplotlib"，看着像环境坏了。
  const list = key.split(/[+,]/).map((name) => name.trim()).filter(Boolean)
  return list.length ? list : REQUIREMENT_ALIASES.base
}

/** 候选解释器，按优先级排列（环境变量 > 随包运行时 > PATH）。 */
function pythonCandidates() {
  const list = []
  if (process.env.DSH_VIZ_PYTHON) list.push(process.env.DSH_VIZ_PYTHON)
  if (process.env.DSH_SYMPY_PYTHON) list.push(process.env.DSH_SYMPY_PYTHON)
  if (process.env.DSH_MECH_PYTHON) list.push(process.env.DSH_MECH_PYTHON)
  list.push(...bundledPythonCandidates())
  list.push(process.platform === 'win32' ? 'py' : 'python3', 'python')
  return list
}

/** 每种需求各自缓存一次解析结果；同一解释器已探测过的模块结果也缓存。 */
const cached = new Map()
const resolving = new Map()
const candidateModuleCache = new Map()

/**
 * 需求对应的探测代码：把随包 .pylibs 加进 sys.path 后逐个检查模块。
 *
 * 默认用 importlib.util.find_spec（只查模块定位、不执行重型包初始化），
 * 把 matplotlib/sympy 这类冷导入从「每次新进程启动都要付一次」降成毫秒级；
 * 设置 DSH_MECH_PROBE=full 可恢复逐模块真实 import 的严格探测。
 */
function probeCode(modules) {
  const full = process.env.DSH_MECH_PROBE === 'full'
  const check = full
    ? [
        '    try:',
        '        importlib.import_module(name)',
        '    except Exception as exc:',
        "        missing.append('%s:%s' % (name, type(exc).__name__))",
      ]
    : [
        '    try:',
        '        if importlib.util.find_spec(name) is None:',
        "            missing.append('%s:NotFound' % name)",
        '    except Exception as exc:',
        "        missing.append('%s:%s' % (name, type(exc).__name__))",
      ]
  return [
    'import sys',
    `sys.path.insert(0, ${JSON.stringify(PYLIBS)})`,
    'import importlib',
    full ? '' : 'import importlib.util',
    'missing = []',
    `for name in ${JSON.stringify(modules)}:`,
    ...check,
    "print('ok' if not missing else 'missing ' + ' '.join(missing))",
  ].filter((line) => line !== '').join('\n')
}

/**
 * 探测某个解释器对一组模块的可用性。
 *
 * 以 (解释器, 模块) 为粒度缓存：先查 numpy 再查 numpy+PIL 时只补测 PIL，
 * 不重复启动子进程、不重复 import 已确认可用的模块。spawn 错误/超时等
 * 瞬态故障不写入缓存，下次调用仍会重试。
 */
async function probeCandidate(candidate, modules, dir) {
  let cache = candidateModuleCache.get(candidate)
  if (!cache) {
    cache = new Map()
    candidateModuleCache.set(candidate, cache)
  }
  const unknown = []
  for (const name of modules) {
    if (!cache.has(name) && !unknown.includes(name)) unknown.push(name)
  }
  if (unknown.length) {
    const probe = await runProcess(candidate, ['-c', probeCode(unknown)], {
      dir,
      timeoutMs: 60000,
    })
    if (probe.spawnError) {
      return { ok: false, transient: true, detail: probe.spawnError.message ?? String(probe.spawnError) }
    }
    if (probe.timedOut) {
      return { ok: false, transient: true, detail: '探测超时' }
    }
    const stdout = String(probe.stdout ?? '').trim()
    if (probe.code === 0 && stdout.includes('ok')) {
      for (const name of unknown) cache.set(name, { ok: true })
    } else {
      const tokens = stdout.replace(/^missing\s*/, '').split(/\s+/).filter(Boolean)
      const failed = new Map()
      for (const token of tokens) {
        const cut = token.indexOf(':')
        const name = cut >= 0 ? token.slice(0, cut) : token
        if (unknown.includes(name)) failed.set(name, token)
      }
      for (const name of unknown) {
        if (failed.has(name)) cache.set(name, { ok: false, detail: failed.get(name) })
        else if (probe.code === 0) cache.set(name, { ok: true })
        else cache.set(name, { ok: false, detail: stdout || `退出码 ${probe.code}` })
      }
    }
  }
  const missing = modules.filter((name) => cache.get(name) && !cache.get(name).ok)
  if (missing.length) {
    return {
      ok: false,
      detail: missing.map((name) => cache.get(name).detail || name).join(' '),
    }
  }
  return { ok: true }
}

/** 子进程环境：把 .pylibs 放进 PYTHONPATH，任何脚本都能直接 import sympy。 */
function childEnv(extra) {
  // PYLIBS 供随包 sympy 使用；SCRIPTS_DIR 让外部扩展在 legacy/独立执行时
  // 也能 `from kernel_api import SubjectKernel`（脚本自身目录仍是 sys.path[0]）。
  const parts = [PYLIBS, SCRIPTS_DIR]
  if (process.env.PYTHONPATH) parts.push(process.env.PYTHONPATH)
  return {
    ...process.env,
    PYTHONPATH: parts.join(delimiter),
    // stdout 被重定向到文件时 Python 默认用系统区域编码（这里是 GBK），
    // 会让返回的路径/中文变成乱码。强制 UTF-8，脚本侧无需各自处理。
    PYTHONIOENCODING: 'utf-8',
    PYTHONUTF8: '1',
    ...extra,
  }
}

/**
 * 结束子进程。Windows 上必须连整棵进程树一起杀：
 * `child.kill()` 只结束直接子进程（TerminateProcess），Python 脚本里再起的
 * 孙进程（如 schematic_tikz → tectonic）会继续活着并占着临时目录里的文件，
 * 导致后续 rm 在 Windows 上失败。这里用 `taskkill /T /F` 结束整棵树。
 */
function killProcessTree(child) {
  if (!child || child.exitCode !== null || child.signalCode !== null) return
  if (process.platform === 'win32' && child.pid) {
    try {
      const killed = spawnSync('taskkill', ['/pid', String(child.pid), '/T', '/F'], {
        windowsHide: true,
        timeout: 10000,
      })
      if (!killed.error && killed.status === 0) return
    } catch {
      /* taskkill 不可用就退回 child.kill */
    }
  }
  try {
    child.kill()
  } catch {
    /* 进程可能已退出 */
  }
}

/**
 * 清理临时目录。Windows 上删不掉多半是还有子进程占着句柄，稍等重试几次；
 * 仍失败就如实告警（不静默留垃圾）。
 */
async function cleanupDir(dir) {
  let lastError = null
  for (let attempt = 0; attempt < 3; attempt += 1) {
    try {
      await rm(dir, { recursive: true, force: true })
      return true
    } catch (error) {
      lastError = error
      await new Promise((resolve) => setTimeout(resolve, 150 * (attempt + 1)))
    }
  }
  warn(
    `[dsh-mech-workbench-pro] 临时目录清理失败（可能仍有子进程占用或权限不足）：${dir} —— ` +
      `${lastError?.message ?? lastError}`,
  )
  return false
}

/**
 * 运行一个进程，把 stdout/stderr 落到文件再读回来。
 *
 * @param command - 可执行文件（或 PATH 上的命令名）。
 * @param args - 参数数组（不经 shell）。
 * @param options - `dir` 临时目录、`timeoutMs` 上限。
 * @returns `{ code, stdout, stderr, timedOut, spawnError }`。
 */
async function runProcess(command, args, options) {
  const dir = options.dir ?? (await mkdtemp(join(tmpdir(), 'dsh-mech-')))
  const stamp = `${Date.now()}-${Math.random().toString(36).slice(2)}`
  const outPath = join(dir, `out-${stamp}.log`)
  const errPath = join(dir, `err-${stamp}.log`)
  const outHandle = await open(outPath, 'w')
  const errHandle = await open(errPath, 'w')
  let child
  try {
    child = spawn(command, args, {
      stdio: ['ignore', outHandle.fd, errHandle.fd],
      windowsHide: true,
      env: childEnv(options.env),
    })
  } catch (error) {
    await outHandle.close().catch(() => {})
    await errHandle.close().catch(() => {})
    return { code: null, stdout: '', stderr: '', timedOut: false, spawnError: error }
  }
  let timedOut = false
  const outcome = await new Promise((resolve) => {
    let settled = false
    let timer = null
    let graceTimer = null
    const finish = (value) => {
      if (settled) return
      settled = true
      clearTimeout(timer)
      if (graceTimer) clearTimeout(graceTimer)
      resolve(value)
    }
    timer = setTimeout(() => {
      timedOut = true
      killProcessTree(child)
      // 不立刻 resolve：等 close 事件确认进程真的退出、句柄已释放，
      // 否则 Windows 上紧接着的 rm 会因文件仍被占用而失败。
      // 最多再等 5 秒兜底，绝不永久挂起。
      graceTimer = setTimeout(() => {
        finish({ code: null, timedOut: true, spawnError: undefined })
      }, 5000)
    }, options.timeoutMs ?? 180000)
    child.once('error', (error) => {
      finish({ code: null, timedOut: false, spawnError: error })
    })
    child.once('close', (code) => {
      finish({ code, timedOut, spawnError: undefined })
    })
  })
  await outHandle.close().catch(() => {})
  await errHandle.close().catch(() => {})
  const stdout = await readFile(outPath, 'utf8').catch(() => '')
  const stderr = await readFile(errPath, 'utf8').catch(() => '')
  await rm(outPath, { force: true }).catch(() => {})
  await rm(errPath, { force: true }).catch(() => {})
  return { ...outcome, stdout, stderr }
}

/**
 * 解析一个满足依赖要求的 Python 解释器。
 *
 * @param requirement - `'base'` / `'matplotlib'` / `'sympy'` 等档位名，
 *   或模块名数组、逗号分隔的模块名。探测时会把随包 `.pylibs` 加进 `sys.path`。
 * @returns 解释器可执行文件路径（或 PATH 上的命令名）。
 * @throws 全部候选都不可用时给出可执行的修复建议。
 */
export async function resolvePython(requirement = 'base') {
  const modules = requiredModules(requirement)
  const key = modules.join(',')
  if (cached.has(key)) return cached.get(key)
  if (resolving.has(key)) return resolving.get(key)
  const job = (async () => {
    const problems = []
    const dir = await mkdtemp(join(tmpdir(), 'dsh-mech-probe-'))
    try {
      for (const candidate of pythonCandidates()) {
        if ((candidate.includes('\\') || candidate.includes('/')) && !existsSync(candidate)) {
          problems.push(`${candidate}: 不存在`)
          continue
        }
        const probe = await probeCandidate(candidate, modules, dir)
        if (probe.ok) {
          cached.set(key, candidate)
          return candidate
        }
        const detail = String(probe.detail ?? '').slice(0, 200)
        problems.push(`${candidate}: 缺少 ${modules.join(' + ')}（${detail || '依赖不可用'}）`)
        if (probe.transient) continue
      }
    } finally {
      await cleanupDir(dir)
    }
    throw new Error(
      `找不到可用的 Python 解释器（需要 ${modules.join(' + ')}）。` +
        `已尝试：${problems.join('；')}。` +
        '随包运行时（resources/runtime、~/.dsh/dsh-runtimes）都会自动尝试；' +
        '可用 DSH_MECH_PYTHON 指定解释器、DSH_VIZ_PYTHON 指定带 matplotlib 的解释器、' +
        'DSH_SYMPY_PYTHON 指定带 sympy 的解释器；' +
        '纯 Python 依赖也可用 `python tools/vendor_pylibs.py --list <包名>` 装进随包的 .pylibs。' +
        '可用别名：base/image、matplotlib/viz、sympy/symbolic/math、sympy+matplotlib、full；' +
        '也可以直接逗号或加号分隔模块名（如 numpy,matplotlib）。',
    )
  })()
  resolving.set(key, job)
  try {
    return await job
  } finally {
    resolving.delete(key)
  }
}

/**
 * 确定性结果缓存与运行时统计（v3.4.0 架构升级）。
 *
 * 只缓存「同样输入必然得到同样输出」的脚本；出图/标注/预处理等会落盘或
 * 依赖时间戳的脚本不进入缓存。视觉/OCR 脚本按图片内容 SHA-256 建键：
 * 同一张图改了内容必然未命中，同一张图重复核对才复用，避免重复外部 API 费用。
 */
const scriptCache = new Map()
const scriptInflight = new Map()
const CACHE_MAX_ENTRIES = 256
const CACHE_MAX_ENTRY_BYTES = 2 * 1024 * 1024

const PURE_CACHEABLE = new Set([
  'analog.py',
  'analyze.py',
  'audit.py',
  'comm.py',
  'concept.py',
  'digital.py',
  'dsp.py',
  'ee.py',
  'em.py',
  'hf.py',
  'ic.py',
  'mcu.py',
  'process.py',
  'rf.py',
  'semi.py',
  'signal.py',
  'symbolic.py',
])

const CONTENT_KEYED = new Map([
  ['vision.py', ['images', 'src', 'image', 'path']],
  ['ocr_whitelist.py', ['src', 'image', 'path']],
])

const cacheStats = {
  cacheHits: 0,
  cacheCoalesced: 0,
  cacheStores: 0,
  cacheEvictions: 0,
  workerRuns: 0,
  legacyRuns: 0,
}

/** 规范化对象键序，避免模型换一个键的顺序就绕开缓存。 */
function normalizeForCache(value) {
  if (Array.isArray(value)) return value.map(normalizeForCache)
  if (value && typeof value === 'object') {
    const out = {}
    for (const key of Object.keys(value).sort()) {
      if (value[key] !== undefined) out[key] = normalizeForCache(value[key])
    }
    return out
  }
  return value
}

function stableStringify(value) {
  return JSON.stringify(normalizeForCache(value))
}

function scriptRevision(scriptPath) {
  try {
    const info = statSync(scriptPath)
    return `${info.size}:${Math.trunc(info.mtimeMs)}`
  } catch {
    return 'missing'
  }
}


/** 生成缓存键；返回 null 表示该调用不适合缓存。 */
async function makeCacheKey(script, scriptPath, spec, python, extPolicy) {
  if (process.env.DSH_MECH_CACHE === '0') return null
  const prefix = `${stableStringify(python)}|${script}|${scriptRevision(scriptPath)}`
  if (extPolicy) {
    if (extPolicy.mode === 'pure') {
      return `pure|${prefix}|${stableStringify(spec)}`
    }
    if (extPolicy.mode !== 'content') return null
  } else if (PURE_CACHEABLE.has(script)) {
    return `pure|${prefix}|${stableStringify(spec)}`
  }
  const contentKeys = extPolicy ? extPolicy.contentKeys : CONTENT_KEYED.get(script)
  if (!contentKeys || !contentKeys.length) return null
  if (!spec || typeof spec !== 'object') return null
  // v3.5.0：内容寻址键不再拼原始路径。读题每次预处理都会生成带时间戳的新
  // 文件名（同图不同路径），旧键因 spec.images 路径不同而永远不命中；现在把
  // 路径字段替换为内容令牌（长度+SHA-256），同图复制/改名/重读都能复用，
  // 改图必然失配。键仍包含脚本修订号与其余 spec 字段。
  const normalizedSpec = { ...spec }
  const digests = []
  let pathCount = 0
  const readDigest = async (raw) => {
    try {
      const absolute = resolvePath(raw)
      const bytes = await readFile(absolute)
      const digest = createHash('sha256').update(bytes).digest('hex')
      const token = `@content:${digests.length}`
      digests.push(`${bytes.length}:${digest}`)
      return token
    } catch {
      return null
    }
  }
  for (const key of contentKeys) {
    const value = spec[key]
    if (typeof value === 'string') {
      const token = await readDigest(value)
      if (token === null) return null // 缺文件/不可读交给脚本报原始错误，不缓存失败路径
      normalizedSpec[key] = token
      pathCount += 1
    } else if (Array.isArray(value)) {
      const next = []
      let touched = false
      for (const item of value) {
        if (typeof item === 'string') {
          const token = await readDigest(item)
          if (token === null) return null
          next.push(token)
          pathCount += 1
          touched = true
        } else {
          next.push(item)
        }
      }
      if (touched) normalizedSpec[key] = next
    }
  }
  if (!pathCount) return null
  return `content|${prefix}|${stableStringify(normalizedSpec)}|${digests.join(',')}`
}

function cacheStore(key, json) {
  if (!key || Buffer.byteLength(json, 'utf8') > CACHE_MAX_ENTRY_BYTES) return
  if (scriptCache.has(key)) scriptCache.delete(key)
  scriptCache.set(key, json)
  cacheStats.cacheStores += 1
  while (scriptCache.size > CACHE_MAX_ENTRIES) {
    const oldest = scriptCache.keys().next().value
    scriptCache.delete(oldest)
    cacheStats.cacheEvictions += 1
  }
}

function cacheLookup(key) {
  if (!key || !scriptCache.has(key)) return undefined
  const value = scriptCache.get(key)
  // 刷新为最近使用。
  scriptCache.delete(key)
  scriptCache.set(key, value)
  return value
}

/** 按旧的错误口径把脚本返回体转换成返回值或异常。 */
function finalizeParsed(script, parsed, spec) {
  if (parsed.ok === false) {
    // v3.3.0：脚本的 SpecError(msg, hint) 会把 hint 放在单独字段里；
    // 旧实现只取 error，导致"dir='down' 非法"这类报错丢掉了"支持：axial, transverse"
    // 的关键提示，模型只能盲猜。这里把 hint 拼回错误消息。
    const base = parsed.error ?? `${script} 报告失败`
    const hint = parsed.hint ?? parsed.detail
    throw new Error(hint ? `${base}（${hint}）` : base)
  }
  // v1.10.0 T3（D7）：brief 模式只回"答案层"字段（ok/data/error*），
  // 步骤/校核/说明等展示字段裁掉；默认路径一字未改（逐字节不变）。
  if (spec && spec.brief === true) {
    const out = {}
    for (const key of ['ok', 'data', 'error', 'error_code', 'code']) {
      if (key in parsed) out[key] = parsed[key]
    }
    out.brief = true
    return out
  }
  return parsed
}

function parseScriptOutput(script, run) {
  const parsed = parseJsonObject(run.stdout)
  if (!parsed) {
    throw new Error(
      `${script} 没有输出可解析的 JSON（退出码 ${run.code}）。stderr：` +
        `${String(run.stderr).trim().slice(0, 800) || '(空)'}`,
    )
  }
  return parsed
}

/** 旧路径：一次性子进程。保留作为 worker 不可用时的兜底与对照基线。 */
async function runLegacyScript(script, scriptPath, spec, { python, timeoutMs }) {
  const dir = await mkdtemp(join(tmpdir(), 'dsh-mech-'))
  const specPath = join(dir, 'spec.json')
  try {
    await writeFile(specPath, JSON.stringify(spec), 'utf8')
    const run = await runProcess(python, [scriptPath, '--spec', specPath], {
      dir,
      timeoutMs,
    })
    if (run.spawnError) throw new Error(`无法启动 ${script}：${run.spawnError.message ?? run.spawnError}`)
    if (run.timedOut) throw new Error(`${script} 执行超过 ${Math.round(timeoutMs / 1000)} 秒，已终止`)
    return parseScriptOutput(script, run)
  } finally {
    await cleanupDir(dir)
  }
}

async function executeScript(script, scriptPath, spec, { python, timeoutMs, preferModules }) {
  if (process.env.DSH_MECH_WORKER !== '0') {
    try {
      const run = await runInWorker({
        script,
        scriptPath,
        spec,
        python,
        timeoutMs,
        preferModules,
        env: childEnv({}),
        scriptsDir: SCRIPTS_DIR,
      })
      cacheStats.workerRuns += 1
      return parseScriptOutput(script, run)
    } catch (error) {
      if (error?.spawnFailure) {
        // worker 无法启动（受限环境/解释器异常）时保持旧路径可用。
        cacheStats.legacyRuns += 1
        return runLegacyScript(script, scriptPath, spec, { python, timeoutMs })
      }
      throw error
    }
  }
  cacheStats.legacyRuns += 1
  return runLegacyScript(script, scriptPath, spec, { python, timeoutMs })
}

/**
 * 运行一个 Python 脚本并取回它打印的 JSON。
 *
 * v3.4.0：默认走常驻 worker（模块/解释器复用）+ 确定性结果缓存；设置
 * `DSH_MECH_WORKER=0` 或 `DSH_MECH_CACHE=0` 可分别退回旧行为做对照。
 *
 * @param script - `scripts/` 下的脚本文件名；扩展内核传入可读的逻辑名。
 * @param spec - 传给脚本的 JSON spec。
 * @param options - `timeoutMs` 上限、`python` 显式解释器、`requirement` 依赖要求；
 *   扩展内核额外传 `scriptPath`（扩展入口绝对路径）与可选 `preferModules`。
 * @returns 脚本输出的 JSON 对象。
 * @throws 脚本失败、输出非 JSON 或 `ok: false` 时抛出带原因的 Error。
 */
export async function runScript(script, spec, options = {}) {
  const timeoutMs = options.timeoutMs ?? 180000
  const python = options.python ?? (await resolvePython(options.requirement ?? 'base'))
  // 扩展内核用 options.scriptPath 指向扩展目录里的入口脚本；内置脚本仍是
  // scripts/ 下的文件名，行为与 v3.7 完全一致。
  const scriptPath = options.scriptPath ? resolvePath(options.scriptPath) : join(SCRIPTS_DIR, script)
  const extPolicy = options.scriptPath ? getExtensionScriptPolicy(scriptPath) : null
  const preferModules = options.preferModules ?? extPolicy?.warmModules ?? undefined
  const key = await makeCacheKey(script, scriptPath, spec, python, extPolicy)

  if (key) {
    const cached = cacheLookup(key)
    if (cached !== undefined) {
      cacheStats.cacheHits += 1
      return finalizeParsed(script, JSON.parse(cached), spec)
    }
    const pending = scriptInflight.get(key)
    if (pending) {
      cacheStats.cacheCoalesced += 1
      const packed = await pending
      const raw = packed.json !== undefined ? JSON.parse(packed.json) : packed.parsed
      return finalizeParsed(script, raw, spec)
    }
  }

  const work = (async () => {
    const parsed = await executeScript(script, scriptPath, spec, { python, timeoutMs, preferModules })
    if (parsed && parsed.ok !== false) {
      let json
      try {
        json = JSON.stringify(parsed)
      } catch {
        json = undefined
      }
      if (key && json !== undefined) cacheStore(key, json)
      return { json, parsed }
    }
    return { parsed }
  })()

  if (!key) {
    const packed = await work
    return finalizeParsed(script, packed.parsed, spec)
  }
  scriptInflight.set(key, work)
  try {
    const packed = await work
    // 首个调用返回原始对象；并发合并的等待者从 JSON 克隆独立副本。
    return finalizeParsed(script, packed.parsed, spec)
  } finally {
    scriptInflight.delete(key)
  }
}

let warmStarted = false

/**
 * 后台预热常用重依赖解释器与专用 worker（首轮工具调用前即可开始）。
 *
 * 只在正常执行路径上加速：预热不改变 resolvePython 的依赖判定，也不改
 * 脚本行为；若某个运行时缺少 matplotlib/sympy，预热静默失败，后续调用
 * 仍按原逻辑探测并回退。可用 DSH_MECH_PREWARM=0 关闭。
 */
export function warmPythonRuntimes() {
  if (warmStarted) return
  warmStarted = true
  if (process.env.DSH_MECH_PREWARM === '0') return
  void (async () => {
    let base
    try {
      base = await resolvePython('base')
    } catch {
      return
    }
    // 复用实际调用会走的同一个解析缓存，提前把探测子进程的等待挪到后台。
    resolvePython('matplotlib').catch(() => {})
    resolvePython('numpy,sympy').catch(() => {})
    // 独立空闲 worker 预导入重库，随后由 acquireWorker 按脚本需求优先复用。
    prewarmWorker({
      python: base,
      env: childEnv({}),
      scriptsDir: SCRIPTS_DIR,
      modules: ['matplotlib', 'schc'],
    }).catch(() => {})
    prewarmWorker({
      python: base,
      env: childEnv({}),
      scriptsDir: SCRIPTS_DIR,
      modules: ['sympy'],
    }).catch(() => {})
  })()
}

/** 运行时统计（供自测与成本探针使用）。 */
export function getPythonRuntimeStats() {
  return {
    ...getWorkerStats(),
    ...cacheStats,
    cacheEntries: scriptCache.size,
    inflight: scriptInflight.size,
    pureCacheable: [...PURE_CACHEABLE],
    contentKeyed: [...CONTENT_KEYED.keys()],
  }
}

/** 只清零计数器，不销毁已预热 worker / 已缓存结果。 */
export function resetPythonRuntimeStats() {
  resetWorkerStats()
  for (const key of Object.keys(cacheStats)) cacheStats[key] = 0
}

/** 清空结果缓存（测试或手工排障用）。 */
export function clearScriptCache() {
  scriptCache.clear()
  scriptInflight.clear()
}

export { shutdownWorkers as shutdownPythonWorkers }

/** 从混合输出里取出最后一个 JSON 对象。 */
function parseJsonObject(text) {
  if (!text) return undefined
  const trimmed = String(text).trim()
  try {
    return JSON.parse(trimmed)
  } catch {
    /* 继续按括号配对扫描 */
  }
  const start = trimmed.indexOf('{')
  if (start < 0) return undefined
  let depth = 0
  let inString = false
  let escaped = false
  for (let i = start; i < trimmed.length; i += 1) {
    const ch = trimmed[i]
    if (inString) {
      if (escaped) escaped = false
      else if (ch === '\\') escaped = true
      else if (ch === '"') inString = false
      continue
    }
    if (ch === '"') inString = true
    else if (ch === '{') depth += 1
    else if (ch === '}') {
      depth -= 1
      if (depth === 0) {
        try {
          return JSON.parse(trimmed.slice(start, i + 1))
        } catch {
          return undefined
        }
      }
    }
  }
  return undefined
}

/** 读取图片字节，供附件服务使用。 */
export async function readBytes(path) {
  return new Uint8Array(await readFile(path))
}