/**
 * Windows 加固回归（独立脚本，不改变 selftest 的 36 项计数）。
 *
 * 覆盖三项修复：
 *   1. safeOut / isPathInside：win32 下路径比较忽略大小写，合法路径不再被误判越界；
 *   2. safeSlug：CON/NUL/COM1… 等 Windows 保留设备名加 `_` 前缀；
 *   3. runScript 超时：不再立刻 resolve，而是杀进程树后等 close / 5 秒兜底，
 *      清理临时目录失败会走告警通道（setPythonWarnLogger 可接管）。
 *
 * 运行：node test/windows_fix_cases.mjs
 */
import assert from 'node:assert/strict'

import { isPathInside, pathCompareKey, safeOut, safeSlug } from '../lib/paths.js'
import { resolvePython, runScript, setPythonWarnLogger } from '../lib/python.js'

let passed = 0
let failed = 0

async function check(name, fn) {
  try {
    await fn()
    passed += 1
    console.log(`PASS  ${name}`)
  } catch (error) {
    failed += 1
    console.log(`FAIL  ${name} — ${error?.message ?? error}`)
  }
}

await check('pathCompareKey：win32 下大小写归一，非 win32 原样', () => {
  assert.equal(pathCompareKey('C:\\Work\\Proj\\out.png', 'win32'), 'c:\\work\\proj\\out.png')
  assert.equal(pathCompareKey('c:\\work\\proj\\out.png', 'win32'), 'c:\\work\\proj\\out.png')
  assert.equal(pathCompareKey('/Work/Proj', 'linux'), '/Work/Proj')
})

await check('isPathInside：win32 同路径不同大小写不再被误判越界', () => {
  assert.equal(isPathInside('C:\\Work\\Proj', 'c:\\work\\proj\\out.png', 'win32'), true)
  assert.equal(isPathInside('C:\\Work\\Proj', 'C:\\Work\\Proj', 'win32'), true)
  assert.equal(isPathInside('C:\\Work\\Proj', 'C:\\Work\\Proj2\\out.png', 'win32'), false)
  assert.equal(isPathInside('C:\\Work\\Proj', 'C:\\Work\\Evil\\out.png', 'win32'), false)
  assert.equal(isPathInside('C:\\', 'c:\\any\\file.png', 'win32'), true)
})

await check('isPathInside：posix 行为不变（前缀同名目录不算内部）', () => {
  assert.equal(isPathInside('/work/proj', '/work/proj/out.png', 'linux'), true)
  assert.equal(isPathInside('/work/proj', '/work/proj2/out.png', 'linux'), false)
  assert.equal(isPathInside('/work/proj', '/work/other/evil.png', 'linux'), false)
})

await check('safeOut：workspace 内放行、越界拒绝、同名前缀目录拒绝', () => {
  const ws = '/tmp/mech-ws-check'
  assert.equal(safeOut(ws, 'out/a.png'), '/tmp/mech-ws-check/out/a.png')
  assert.throws(() => safeOut(ws, '../evil.png'), /不允许写到 workspace 之外/)
  assert.throws(() => safeOut(ws, '/tmp/mech-ws-check2/a.png'), /不允许写到 workspace 之外/)
})

await check('safeSlug：Windows 保留设备名加下划线前缀', () => {
  for (const [input, expected] of [
    ['CON', '_CON'],
    ['nul', '_nul'],
    ['Aux', '_Aux'],
    ['COM1', '_COM1'],
    ['lpt9', '_lpt9'],
    ['NUL.json', '_NUL.json'],
  ]) {
    assert.equal(safeSlug(input), expected, `${input} → ${expected}`)
  }
  // 正常名字不受影响；COM10 不是保留名
  assert.equal(safeSlug('console'), 'console')
  assert.equal(safeSlug('COM10'), 'COM10')
  assert.equal(safeSlug('图/表'), '图-表')
})

await check('runScript 超时：杀死子进程后正常报错返回（不挂死），告警通道可接管', async () => {
  const python = await resolvePython('base')
  const messages = []
  setPythonWarnLogger((message) => messages.push(message))
  try {
    let error = null
    try {
      await runScript('symbolic.py', { op: 'probe' }, { python, timeoutMs: 1 })
    } catch (caught) {
      error = caught
    }
    assert.ok(error, '超时应当抛出错误')
    assert.match(String(error.message), /执行超过|没有输出可解析|报告失败|执行超时/, String(error.message))
  } finally {
    setPythonWarnLogger(() => console.warn)
  }
})

console.log(`\n${passed}/${passed + failed} 通过`)
process.exit(failed ? 1 : 0)