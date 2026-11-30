/**
 * 校验「会话工作目录」补丁：`sessionWorkingDirectory` / `workspaceOf` 的解析优先级。
 *
 * 背景：上游 index.js 通过宿主的 `workingDirectory` 服务取 Session 目录
 * （`workingDirectory.get(session)`），本地曾退化成 `workspaceOf(args) =
 * resolve(args?.workspace ?? process.cwd())` —— 用户在 GUI 里切了工作区，
 * 工具仍写进进程启动目录。本测试把三条优先级与四条兜底路径钉死：
 *
 *   1. 显式 `args.workspace` 最优先（相对路径按进程 cwd 解析绝对化）；
 *   2. 否则取 `ctx.get('workingDirectory').get(session)`；
 *   3. 服务缺失 / get 抛错 / 返回空或非字符串 / 没有 session → `process.cwd()`。
 *
 * 运行：node test/verify_workspace_patch.mjs
 */
import assert from 'node:assert/strict'
import { resolve } from 'node:path'

const mod = await import(new URL('../index.js', import.meta.url).href)
const { sessionWorkingDirectory, workspaceOf } = mod.__test ?? {}
assert.ok(typeof sessionWorkingDirectory === 'function', 'index.js 必须导出 __test.sessionWorkingDirectory')
assert.ok(typeof workspaceOf === 'function', 'index.js 必须导出 __test.workspaceOf')

const CWD = process.cwd()
const SESSION = { id: 'session-1' }
const cases = []

function fakeCtx(getImpl) {
  return { get: getImpl }
}

cases.push([
  '服务返回会话目录 → 用它',
  () => workspaceOf({}, fakeCtx(() => ({ get: () => '/virtual/session-dir' })), { session: SESSION }),
  resolve('/virtual/session-dir'),
])

cases.push([
  '显式 workspace 压过服务（相对路径 → 绝对）',
  () => workspaceOf({ workspace: 'rel/dir' }, fakeCtx(() => ({ get: () => '/virtual/session-dir' })), { session: SESSION }),
  resolve('rel/dir'),
])

cases.push([
  'exec.agent.session 也能取到 session',
  () => workspaceOf({}, fakeCtx(() => ({ get: () => '/virtual/from-agent' })), { agent: { session: SESSION } }),
  resolve('/virtual/from-agent'),
])

cases.push([
  'ctx 抛错（服务不存在）→ cwd',
  () => workspaceOf({}, fakeCtx(() => { throw new Error('service not found') }), { session: SESSION }),
  CWD,
])

cases.push([
  'service.get 抛错 → cwd',
  () => workspaceOf({}, fakeCtx(() => ({ get: () => { throw new Error('unknown session') } })), { session: SESSION }),
  CWD,
])

cases.push([
  'service 返回 null → cwd',
  () => workspaceOf({}, fakeCtx(() => ({ get: () => null })), { session: SESSION }),
  CWD,
])

cases.push([
  'service 返回空串 → cwd',
  () => workspaceOf({}, fakeCtx(() => ({ get: () => '   ' })), { session: SESSION }),
  CWD,
])

cases.push([
  '没有 session（exec 为 undefined）→ cwd',
  () => workspaceOf({}, fakeCtx(() => ({ get: () => '/virtual/session-dir' })), undefined),
  CWD,
])

cases.push([
  '没有任何 ctx → cwd',
  () => workspaceOf({}, undefined, { session: SESSION }),
  CWD,
])

cases.push([
  'sessionWorkingDirectory 直接调用：无 session → cwd',
  () => sessionWorkingDirectory(fakeCtx(() => ({ get: () => '/virtual/session-dir' })), null),
  CWD,
])

let failed = 0
for (const [name, run, want] of cases) {
  let got
  try {
    got = run()
  } catch (error) {
    got = `THREW: ${error?.message ?? error}`
  }
  const ok = got === want
  if (!ok) failed += 1
  console.log(`${ok ? 'PASS' : 'FAIL'} ${name}${ok ? '' : `\n     期望 ${want}\n     实际 ${got}`}`)
}

// 结构检查：每个用 workspaceOf 的工具都必须收得到 exec（否则会话目录永远是 cwd）。
// 不能靠 `execute.length` —— `defineTool` 把它包成 `(...args) =>`，length 恒为 0。
const { readFileSync } = await import('node:fs')
const source = readFileSync(new URL('../index.js', import.meta.url), 'utf8').split('\n')
const callLines = []
for (let i = 0; i < source.length; i += 1) {
  if (!source[i].includes('workspaceOf(args, ctx, exec)')) continue
  if (source[i].includes('function workspaceOf')) continue
  let sig = null
  for (let j = i; j >= 0 && j > i - 120; j -= 1) {
    if (source[j].includes('async execute(')) { sig = source[j]; break }
  }
  callLines.push({ line: i + 1, sig })
}
const missing = callLines.filter((c) => !c.sig || !/\bexec\b\s*\)/.test(c.sig))
if (missing.length) {
  failed += 1
  for (const c of missing) console.log(`FAIL index.js:${c.line} 用了 workspaceOf 但 execute 没接 exec：${String(c.sig).trim()}`)
} else {
  console.log(`PASS ${callLines.length} 处 workspaceOf 调用所在 execute 都接了 exec 形参`)
}

const registered = []
const ctx = {
  get: (name) => (name === 'workingDirectory' ? { get: () => '/virtual/session-dir' } : undefined),
  tools: { register: (def) => registered.push(def) },
  logger: { warn: () => {} },
}
mod.apply(ctx)
const withWorkspaceArg = registered.filter((d) => d?.parameters?.workspace)
if (withWorkspaceArg.length === 0) {
  failed += 1
  console.log('FAIL 没有注册出带 workspace 参数的工具，结构检查失效')
} else {
  console.log(`PASS 注册 ${registered.length} 个工具，其中 ${withWorkspaceArg.length} 个带 workspace 参数`)
}

// 双向不变量：`workspace` 参数与 `workspaceOf` 调用必须一一对应。
// 反例（本次修掉的）：7 个纯计算内核（solve_math / *_analyze）声明了 workspace 却从不读，
// 调用方以为结果会落到该目录 —— 声明了就要用，不用就别声明。
const blocks = []
let cur = null
for (let i = 0; i < source.length; i += 1) {
  const m = source[i].match(/^\s{4}name: '([^']+)',$/)
  if (m) {
    cur = { name: m[1], from: i, to: source.length, body: '' }
    if (blocks.length) blocks[blocks.length - 1].to = i
    blocks.push(cur)
  }
}
for (const b of blocks) b.body = source.slice(b.from, b.to).join('\n')

const DECLARE = /^\s+workspace: \{/m
const declaresOnly = blocks.filter((b) => DECLARE.test(b.body) && !b.body.includes('workspaceOf(args, ctx, exec)'))
const usesOnly = blocks.filter((b) => b.body.includes('workspaceOf(args, ctx, exec)') && !DECLARE.test(b.body))
for (const b of declaresOnly) {
  failed += 1
  console.log(`FAIL ${b.name} 声明了 workspace 参数却从不使用（死参数）`)
}
for (const b of usesOnly) {
  failed += 1
  console.log(`FAIL ${b.name} 使用了 workspaceOf 却没声明 workspace 参数（调用方无法指定）`)
}
if (!declaresOnly.length && !usesOnly.length) {
  const paired = blocks.filter((b) => b.body.includes('workspaceOf(args, ctx, exec)'))
  console.log(`PASS workspace 参数与 workspaceOf 一一对应（${paired.map((b) => b.name).join(' / ')}）`)
}

if (failed) {
  console.error(`\n== ${failed} 项失败 ==`)
  process.exit(1)
}
console.log(`\n== ${cases.length + 3} 项全部通过 ==`)
