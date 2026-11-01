#!/usr/bin/env node
/**
 * B2 回归：无 Python 环境下审计必须 [SKIPPED] + exit 0，且不得出现"op 不存在"；
 * 同时覆盖 --require-python 的 exit 2 分支。
 *
 * 用法：node test/audit_no_python.mjs
 * 做法：把 PATH 缩到系统目录、USERPROFILE/HOME 指向空临时目录，清掉
 *      MECH_AUDIT_PYTHON / PYTHON，使探测链（PATH + 插件运行时目录）全部落空。
 */
import { mkdtempSync, rmSync } from 'node:fs'
import { spawnSync } from 'node:child_process'
import { tmpdir } from 'node:os'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const ROOT = dirname(dirname(fileURLToPath(import.meta.url)))
const AUDIT = join(ROOT, 'tools', 'knowledge_audit.mjs')
const fakeHome = mkdtempSync(join(tmpdir(), 'mech-nopy-'))
const env = {
  ...process.env,
  PATH: process.env.SystemRoot ? join(process.env.SystemRoot, 'System32') : '',
  USERPROFILE: fakeHome,
  HOME: fakeHome,
}
delete env.MECH_AUDIT_PYTHON
delete env.PYTHON

const results = []
function record(name, ok, detail = '') {
  results.push(ok)
  console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}${detail ? `  — ${detail}` : ''}`)
}

function run(extra = []) {
  const done = spawnSync(process.execPath, [AUDIT, ...extra], {
    cwd: ROOT, encoding: 'utf8', env, timeout: 120000,
  })
  return { code: done.status, text: `${done.stdout || ''}${done.stderr || ''}` }
}

try {
  const normal = run()
  record('无 Python：exit 0', normal.code === 0, `exit=${normal.code}`)
  record('无 Python：输出含 [SKIPPED]', normal.text.includes('[SKIPPED]'),
    normal.text.split('\n').find((x) => x.includes('[SKIPPED]'))?.slice(0, 70) || '（无）')
  record('无 Python：全文不含"op 不存在"', !normal.text.includes('op 不存在'))

  const strict = run(['--require-python'])
  record('--require-python：exit 2', strict.code === 2, `exit=${strict.code}`)
} finally {
  rmSync(fakeHome, { recursive: true, force: true })
}

console.log('='.repeat(78))
console.log(`共 ${results.length} 项检查，${results.filter((x) => !x).length} 项失败（B2 无 Python 回归）`)
process.exit(results.every(Boolean) ? 0 : 1)
