/**
 * Node-side pool for the resident Python worker (`lib/python_worker.py`).
 *
 * Why a pool and not one long-lived process?
 *   - Tool calls can overlap (e.g. host fans out independent requests); a
 *     single worker would serialize them and let one long computation block
 *     everything else.
 *   - One worker per Python interpreter is enough for sequential sessions;
 *     extra workers are spawned lazily only when calls overlap.
 *
 * The worker communicates through files instead of pipes because restricted
 * sandboxes reject `spawn` with pipe stdio (`spawn EPERM`) — the same reason
 * the legacy one-shot path writes stdout/stderr to files.
 *
 * @module dsh-mech-workbench-pro/lib/worker_pool
 */

import { spawn, spawnSync } from 'node:child_process'
import { existsSync } from 'node:fs'
import { mkdtemp, open, readFile, rename, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'

const WORKER_SCRIPT = fileURLToPath(new URL('./python_worker.py', import.meta.url))

let warnLog = (message) => console.warn(message)

/** 接入宿主 logger（可选）。 */
export function setWorkerWarnLogger(fn) {
  if (typeof fn === 'function') warnLog = fn
}

function warn(message) {
  try {
    warnLog(message)
  } catch {
    /* 日志通道自身故障不影响主流程 */
  }
}

const stats = {
  spawns: 0,
  requests: 0,
  timeouts: 0,
  workerErrors: 0,
  fallbacks: 0,
}

/** 读取运行统计（供测试与成本探针使用）。 */
export function getWorkerStats() {
  return { ...stats }
}

/** 重置运行统计（不会关闭已有 worker）。 */
export function resetWorkerStats() {
  for (const key of Object.keys(stats)) stats[key] = 0
}

/** 每个 Python 解释器一个池（key = python 路径）。 */
const pools = new Map()
let requestSeq = 0

function maxWorkers() {
  const raw = Number.parseInt(process.env.DSH_MECH_WORKERS ?? '', 10)
  if (Number.isFinite(raw) && raw >= 1 && raw <= 8) return raw
  return 3
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

/** 结束子进程及其整棵进程树（Windows 需要 taskkill /T）。 */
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

function markDead(worker) {
  worker.alive = false
  worker.busy = false
}

function removeFromPool(pool, worker) {
  const at = pool.workers.indexOf(worker)
  if (at >= 0) pool.workers.splice(at, 1)
}

async function cleanupWorkerDir(dir) {
  for (let attempt = 0; attempt < 3; attempt += 1) {
    try {
      await rm(dir, { recursive: true, force: true })
      return true
    } catch {
      await sleep(120 * (attempt + 1))
    }
  }
  return false
}

async function destroyWorker(pool, worker) {
  if (!worker) return
  markDead(worker)
  removeFromPool(pool, worker)
  killProcessTree(worker.child)
  const dir = worker.dir
  worker.dir = null
  if (dir) {
    const ok = await cleanupWorkerDir(dir)
    if (!ok) warn(`[dsh-mech-workbench-pro] 常驻 worker 临时目录清理失败：${dir}`)
  }
}

function spawnFailure(message) {
  const error = new Error(message)
  error.spawnFailure = true
  return error
}

/** 启动一个 worker 并等待它写出 ready.json。 */
async function spawnWorker(pool, python, env, scriptsDir) {
  const dir = await mkdtemp(join(tmpdir(), 'dsh-mech-worker-'))
  const outPath = join(dir, 'worker-out.log')
  const errPath = join(dir, 'worker-err.log')
  const outHandle = await open(outPath, 'a')
  const errHandle = await open(errPath, 'a')
  const childEnv = {
    ...env,
    // 常驻进程里不需要字节码缓存；只读安装目录也避免写 __pycache__ 失败。
    PYTHONDONTWRITEBYTECODE: '1',
    PYTHONUNBUFFERED: '1',
    // 预热 matplotlib 时使用无界面后端，避免桌面环境弹出额外窗口。
    MPLBACKEND: 'Agg',
  }
  let child
  try {
    child = spawn(
      python,
      [WORKER_SCRIPT, '--dir', dir, '--idle-ttl', '300'],
      {
        stdio: ['ignore', outHandle.fd, errHandle.fd],
        windowsHide: true,
        env: childEnv,
      },
    )
  } catch (error) {
    await outHandle.close().catch(() => {})
    await errHandle.close().catch(() => {})
    await cleanupWorkerDir(dir)
    throw spawnFailure(`无法启动常驻 Python worker：${error?.message ?? error}`)
  } finally {
    await outHandle.close().catch(() => {})
    await errHandle.close().catch(() => {})
  }
  const worker = {
    dir,
    child,
    busy: true,
    ready: false,
    alive: true,
    stderrPath: errPath,
    spawnError: null,
    exitInfo: null,
    preloaded: new Set(),
    preloadTargets: new Set(),
    preloadPromise: null,
  }
  stats.spawns += 1
  child.once('error', (error) => {
    worker.spawnError = error
    markDead(worker)
  })
  child.once('exit', (code, signal) => {
    worker.exitInfo = { code, signal }
    markDead(worker)
  })
  // 不让空闲 worker 单独拖住 Node 事件循环；请求期间由轮询计时器持有引用。
  child.unref()

  const readyPath = join(dir, 'ready.json')
  const startedAt = Date.now()
  const deadline = startedAt + 20000
  while (Date.now() < deadline) {
    if (worker.spawnError) {
      await destroyWorker(pool, worker)
      throw spawnFailure(`无法启动常驻 Python worker：${worker.spawnError.message ?? worker.spawnError}`)
    }
    if (existsSync(readyPath)) {
      worker.ready = true
      worker.alive = true
      return worker
    }
    if (child.exitCode !== null || child.signalCode !== null) break
    await sleep(Date.now() - startedAt < 500 ? 2 : 8)
  }
  const stderrTail = await tailFile(errPath, 600)
  await destroyWorker(pool, worker)
  throw spawnFailure(
    `常驻 Python worker 启动失败（${python}）` +
      `${worker.exitInfo ? `：退出码 ${worker.exitInfo.code}，信号 ${worker.exitInfo.signal ?? '无'}` : '：等待就绪超时'}` +
      `${stderrTail ? `；stderr：${stderrTail}` : ''}`,
  )
}

async function tailFile(path, limit) {
  try {
    const text = await readFile(path, 'utf8')
    return text.trim().slice(-limit)
  } catch {
    return ''
  }
}

function getPool(python, env, scriptsDir) {
  let pool = pools.get(python)
  if (!pool) {
    pool = { python, env, scriptsDir, workers: [], waiters: [], spawning: 0 }
    pools.set(python, pool)
  } else {
    // 宿主重启环境变量可能变化；保留最近一次传入值。
    pool.env = env
    pool.scriptsDir = scriptsDir
  }
  return pool
}

/** 为等待者启动一个新 worker；失败时拒绝该等待者。 */
async function serveWaiter(pool, waiter) {
  try {
    pool.spawning += 1
    const worker = await spawnWorker(pool, pool.python, pool.env, pool.scriptsDir)
    pool.spawning -= 1
    // 等待者可能已放弃（理论上很少）；若已放弃则归还空闲池。
    if (waiter.cancelled) {
      worker.busy = false
      pool.workers.push(worker)
      dispatchIdle(pool)
      return
    }
    pool.workers.push(worker)
    waiter.resolve(worker)
  } catch (error) {
    pool.spawning -= 1
    waiter.reject(error)
  }
}

function workerHasModules(worker, modules) {
  if (!modules || !modules.length) return false
  return modules.every((name) => worker.preloaded.has(name))
}

function pickIdle(pool, preferModules) {
  const idle = pool.workers.filter((item) => item.alive && item.ready && !item.busy)
  if (!idle.length) return null
  if (preferModules && preferModules.length) {
    const warm = idle.find((item) => workerHasModules(item, preferModules))
    if (warm) return warm
  }
  return idle[0]
}

/** 把空闲 worker 分给等待队列中的下一个请求（优先匹配预热了所需模块的 worker）。 */
function dispatchIdle(pool) {
  for (;;) {
    if (!pool.waiters.length) break
    let progressed = false
    for (let i = 0; i < pool.waiters.length; i += 1) {
      const waiter = pool.waiters[i]
      const worker = pickIdle(pool, waiter.preferModules)
      if (!worker) continue
      pool.waiters.splice(i, 1)
      worker.busy = true
      waiter.resolve(worker)
      progressed = true
      break
    }
    if (!progressed) break
  }
}

async function acquireWorker(pool, preferModules = []) {
  let waitedForWarm = false
  for (;;) {
    // 清理已经退出的 worker。
    for (const worker of [...pool.workers]) {
      if (!worker.alive || worker.child.exitCode !== null || worker.child.signalCode !== null) {
        await destroyWorker(pool, worker)
      }
    }
    const idleWorkers = pool.workers.filter((item) =>
      item.alive && item.ready && !item.busy)
    // 优先拿已经预热了所需重库的空闲 worker；如果没有，再看有没有
    // 正在预热同一组模块的 worker。此前这里直接退回任意空闲 worker，
    // 会在预热即将完成时重复冷导入 sympy/matplotlib（实测多付 ~2s）。
    let idle = preferModules.length
      ? idleWorkers.find((item) => workerHasModules(item, preferModules))
      : null
    if (!idle && preferModules.length && !waitedForWarm) {
      const warming = pool.workers.find((item) =>
        item.alive && item.busy && item.preloadPromise &&
        preferModules.every((name) => item.preloadTargets.has(name)))
      if (warming) {
        waitedForWarm = true
        await Promise.race([warming.preloadPromise, sleep(4000)])
        continue
      }
    }
    if (!idle && idleWorkers.length) idle = idleWorkers[0]
    if (idle) {
      idle.busy = true
      return idle
    }
    const active = pool.workers.length + pool.spawning
    if (active < maxWorkers()) {
      pool.spawning += 1
      let worker
      try {
        worker = await spawnWorker(pool, pool.python, pool.env, pool.scriptsDir)
      } finally {
        pool.spawning -= 1
      }
      worker.busy = true
      pool.workers.push(worker)
      return worker
    }
    const waiter = { resolve: null, reject: null, cancelled: false, preferModules }
    const promise = new Promise((resolve, reject) => {
      waiter.resolve = resolve
      waiter.reject = reject
    })
    pool.waiters.push(waiter)
    dispatchIdle(pool)
    try {
      return await promise
    } catch (error) {
      throw error
    }
  }
}

function releaseWorker(pool, worker) {
  if (!worker || !worker.alive) return
  worker.busy = false
  dispatchIdle(pool)
}

/**
 * 在后台把一个专用 worker 预热到已导入指定重库的状态。
 *
 * 只负责加速第一次调用，不改变任何脚本的解析/回退语义：预热失败时该
 * worker 仍可作为普通空闲 worker 使用，调用方照常走冷导入路径。
 *
 * @param options.python - 解释器路径。
 * @param options.env - 子进程环境。
 * @param options.scriptsDir - 脚本目录。
 * @param options.modules - 需要预导入的模块名（如 ['matplotlib'] / ['sympy']）。
 * @returns 预热完成（或失败）后解决，永不 reject。
 */
export async function prewarmWorker(options) {
  if (process.env.DSH_MECH_PREWARM === '0') return false
  // 预热会占住一个 worker 槽位；并发上限太小时不抢占正常执行资源。
  if (maxWorkers() < 3) return false
  const modules = [...new Set((options.modules ?? []).map(String).filter(Boolean))]
  if (!modules.length) return false
  const pool = getPool(options.python, options.env, options.scriptsDir)
  for (const worker of [...pool.workers]) {
    if (!worker.alive || worker.child.exitCode !== null || worker.child.signalCode !== null) {
      await destroyWorker(pool, worker)
    }
  }
  if (pool.workers.some((worker) => worker.alive && (
    workerHasModules(worker, modules) ||
    (worker.preloadPromise && modules.every((name) => worker.preloadTargets.has(name)))))) {
    return true
  }
  if (pool.workers.length + pool.spawning >= maxWorkers()) return false
  pool.spawning += 1
  let worker
  try {
    worker = await spawnWorker(pool, pool.python, pool.env, pool.scriptsDir)
  } catch {
    return false
  } finally {
    pool.spawning -= 1
  }
  worker.busy = true
  for (const name of modules) worker.preloadTargets.add(name)
  let resolvePreload
  worker.preloadPromise = new Promise((resolve) => { resolvePreload = resolve })
  pool.workers.push(worker)
  const id = `preload-${++requestSeq}-${Math.random().toString(36).slice(2, 8)}`
  const reqPath = join(worker.dir, 'req.json')
  const reqTmp = join(worker.dir, `req-${id}.tmp`)
  let broken = false
  try {
    await writeFile(reqTmp, JSON.stringify({ id, cmd: 'preload', modules }), 'utf8')
    await rename(reqTmp, reqPath)
    const response = await awaitWorkerResponse(worker, id, 15000, `preload ${modules.join('+')}`, false)
    if (response && response.code === 0) {
      for (const name of modules) worker.preloaded.add(name)
    } else {
      // 该解释器缺少这个重库：没有继续留一个专用空 worker 的必要。
      broken = true
    }
  } catch {
    broken = true
  } finally {
    for (const name of modules) worker.preloadTargets.delete(name)
    worker.preloadPromise = null
    if (resolvePreload) resolvePreload()
    if (broken || !worker.alive) {
      await destroyWorker(pool, worker)
      if (pool.waiters.length) {
        const waiter = pool.waiters.shift()
        serveWaiter(pool, waiter).catch(() => {})
      }
    } else {
      worker.busy = false
      dispatchIdle(pool)
    }
    await rm(reqTmp, { force: true }).catch(() => {})
    if (!broken) await rm(join(worker.dir, 'resp.json'), { force: true }).catch(() => {})
  }
  return true
}

async function awaitWorkerResponse(worker, id, timeoutMs, label, account = true) {
  const respPath = join(worker.dir, 'resp.json')
  const startedAt = Date.now()
  const deadline = startedAt + timeoutMs
  for (;;) {
    if (worker.spawnError) {
      const error = new Error(`常驻 Python worker 错误：${worker.spawnError.message ?? worker.spawnError}`)
      error.broken = true
      throw error
    }
    if (Date.now() >= deadline) {
      // 先判截止再读响应：若脚本完成时刻已超过上限，旧路径会杀掉进程，
      // 这里必须同样按超时处理，而不是被下一次轮询“补救”成成功。
      if (account) stats.timeouts += 1
      const error = new Error(`${label} 执行超过 ${Math.round(timeoutMs / 1000)} 秒，已终止`)
      error.timeout = true
      error.broken = true
      throw error
    }
    if (worker.child.exitCode !== null || worker.child.signalCode !== null) {
      // 极端情况下响应在退出前刚写完：再读一次。
      try {
        const text = await readFile(respPath, 'utf8')
        const parsed = JSON.parse(text)
        if (parsed && parsed.id === id) return parsed
      } catch {
        /* ignore */
      }
      if (account) stats.workerErrors += 1
      const stderrTail = await tailFile(worker.stderrPath, 600)
      const error = new Error(
        `常驻 Python worker 意外退出（退出码 ${worker.child.exitCode ?? '未知'}，信号 ${worker.child.signalCode ?? '无'}）` +
          `${stderrTail ? `：${stderrTail}` : ''}`,
      )
      error.broken = true
      throw error
    }
    try {
      const text = await readFile(respPath, 'utf8')
      const parsed = JSON.parse(text)
      if (parsed && parsed.id === id) return parsed
    } catch {
      /* 尚无响应或 JSON 正在写入（原子替换后不会出现半截） */
    }
    // 热调用首次 300 ms 用 1 ms 轮询，随后回落到 4 ms，兼顾延迟与空转成本。
    await sleep(Date.now() - startedAt < 300 ? 1 : 4)
  }
}

const SCRIPT_WARM_MODULES = {
  'figure.py': ['matplotlib'],
  'render_math.py': ['matplotlib'],
  'schematic.py': ['matplotlib', 'schc'],
  'schematic_v2.py': ['matplotlib', 'schc'],
  'symbolic.py': ['sympy'],
}

/**
 * 在常驻 worker 中运行一个脚本。
 *
 * @param options.script - scripts/ 下文件名（如 `ee.py`）。
 * @param options.spec - JSON spec 对象。
 * @param options.python - 解释器路径。
 * @param options.timeoutMs - 超时上限。
 * @param options.env - 子进程环境（含 PYTHONPATH/PYTHONIOENCODING）。
 * @param options.scriptsDir - 脚本目录（仅用于默认 cwd/日志）。
 * @returns `{ code, stdout, stderr, workerError }`。
 */
export async function runInWorker(options) {
  const { script, scriptPath, spec, python, timeoutMs, env, scriptsDir } = options
  const pool = getPool(python, env, scriptsDir)
  const preferModules = options.preferModules ?? SCRIPT_WARM_MODULES[script] ?? []
  let worker
  try {
    worker = await acquireWorker(pool, preferModules)
  } catch (error) {
    if (error?.spawnFailure) stats.fallbacks += 1
    throw error
  }
  const id = `${Date.now()}-${++requestSeq}-${Math.random().toString(36).slice(2, 8)}`
  const specPath = join(worker.dir, `spec-${id}.json`)
  const reqPath = join(worker.dir, 'req.json')
  const reqTmp = join(worker.dir, `req-${id}.tmp`)
  const respPath = join(worker.dir, 'resp.json')
  let broken = false
  try {
    await writeFile(specPath, JSON.stringify(spec), 'utf8')
    const request = { id, script, spec_path: specPath }
    if (scriptPath) request.script_path = scriptPath
    await writeFile(reqTmp, JSON.stringify(request), 'utf8')
    await rename(reqTmp, reqPath)
    stats.requests += 1
    let response = null
    try {
      response = await awaitWorkerResponse(worker, id, timeoutMs, script, true)
    } catch (error) {
      if (error?.broken || error?.timeout) broken = true
      throw error
    }
    return {
      code: response.code,
      stdout: response.stdout ?? '',
      stderr: response.stderr ?? '',
      workerError: response.worker_error ?? null,
    }
  } finally {
    if (broken) {
      await destroyWorker(pool, worker)
      // 若还有排队请求，给它补一个 worker（不让它一直挂到超时）。
      if (pool.waiters.length) {
        const waiter = pool.waiters.shift()
        serveWaiter(pool, waiter).catch(() => {})
      }
    } else {
      releaseWorker(pool, worker)
    }
    await rm(specPath, { force: true }).catch(() => {})
    if (!broken) await rm(respPath, { force: true }).catch(() => {})
  }
}

/** 关闭全部常驻 worker（测试或插件卸载时可用）。 */
export async function shutdownWorkers() {
  const all = [...pools.values()]
  pools.clear()
  const jobs = []
  for (const pool of all) {
    for (const waiter of pool.waiters.splice(0)) {
      waiter.cancelled = true
      waiter.reject(new Error('worker pool 已关闭'))
    }
    for (const worker of pool.workers.splice(0)) {
      jobs.push(destroyWorker(pool, worker))
    }
  }
  await Promise.all(jobs)
}

// 进程退出时同步结束子进程，避免留下轮询临时目录的孤儿 worker。
process.once('exit', () => {
  for (const pool of pools.values()) {
    for (const worker of pool.workers) killProcessTree(worker.child)
  }
})
