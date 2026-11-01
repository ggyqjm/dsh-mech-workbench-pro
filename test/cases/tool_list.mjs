#!/usr/bin/env node
/**
 * 工具清单一致性检查。
 *
 * 为什么需要它：`scripts/*.py` 里有内核、`index.js` 里没注册工具，模型就调不到——
 * 这属于"仪表绿、功能不可用"的静默缺口，coverage.mjs 测不出来（它直连 python）。
 * 因此把"对外到底有几个工具、分别叫什么"钉成断言，少一个就红。
 *
 * 用法：node test/cases/tool_list.mjs
 * 退出码：0=清单一致；1=缺工具/多工具/契约不全。
 */
import { readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const ROOT = dirname(dirname(dirname(fileURLToPath(import.meta.url))))
const EXPECTED = [
  'mech_read_problem', 'mech_verify_reading', 'mech_analyze', 'mech_diagram', 'mech_card',
  'viz_figure', 'viz_check', 'viz_annotate', 'viz_schematic',
  'ee_analyze', 'semi_analyze', 'signal_analyze', 'rf_analyze', 'comm_analyze', 'mcu_analyze',
  'solve_math',
]

const source = readFileSync(join(ROOT, 'index.js'), 'utf8')
const found = [...source.matchAll(/name: '([a-z_]+)'/g)].map((hit) => hit[1])
const unique = [...new Set(found)]

const missing = EXPECTED.filter((name) => !unique.includes(name))
const extra = unique.filter((name) => !EXPECTED.includes(name))

// 每个工具都必须有 description 与 parameters，否则模型看不到用法，等于半个工具。
const withoutDescription = EXPECTED.filter((name) => {
  const at = source.indexOf(`name: '${name}'`)
  if (at < 0) return true
  const window = source.slice(at, at + 4000)
  return !/description:/.test(window) || !/parameters:/.test(window)
})

const problems = []
if (missing.length) problems.push(`缺少工具：${missing.join(', ')}`)
if (extra.length) problems.push(`多出未登记工具：${extra.join(', ')}`)
if (withoutDescription.length) problems.push(`工具缺 description/parameters：${withoutDescription.join(', ')}`)

// B3：mech_analyze 必须把概念题路由写进 description/spec，否则技能没加载时通道对模型不可见。
const mechAt = source.indexOf("name: 'mech_analyze'")
const mechWindow = mechAt >= 0 ? source.slice(mechAt, mechAt + 4000) : ''
const conceptRouteDeclared = /claim_judge/.test(mechWindow)
if (!conceptRouteDeclared) {
  problems.push('mech_analyze 的 description/spec 未声明 claim_judge 概念题路由')
}

console.log(`工具总数：${unique.length}（期望 ${EXPECTED.length}）`)
console.log(`清单：${unique.join(', ')}`)
console.log(`mech_analyze 概念题路由：${conceptRouteDeclared ? 'claim_judge 已声明' : '缺失'}`)
if (problems.length) {
  console.log('结论：FAIL')
  for (const problem of problems) console.log(`  - ${problem}`)
  process.exit(1)
}
console.log('结论：PASS（清单与契约齐全）')