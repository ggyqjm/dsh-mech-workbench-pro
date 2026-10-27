#!/usr/bin/env node
/**
 * dsh-mech-workbench 环境医生。
 *
 * 一条命令看清"为什么出图/读图不能用"：
 *   1. 源码与安装副本的版本、逐文件哈希是否一致
 *   2. 四档解释器（base / matplotlib / sympy / full）分别解析到哪个 python
 *   3. 关键依赖版本（numpy / PIL / matplotlib / sympy）
 *   4. 出图冒烟：真的渲染一张最小图并检查文件
 *   5. 视觉引擎：key 来源、可用链路（加 --quick 跳过联网探测）
 *
 * 用法：
 *   node tools/doctor.mjs            # 全量（含视觉链路联网探测）
 *   node tools/doctor.mjs --quick    # 跳过联网
 *   node tools/doctor.mjs --json     # 机器可读
 */
import { spawn } from 'node:child_process'
import { createHash } from 'node:crypto'
import { existsSync, lstatSync, readFileSync, readdirSync, statSync, unlinkSync } from 'node:fs'
import { homedir, tmpdir } from 'node:os'
import { basename, dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

import { resolvePython, runScript } from '../lib/python.js'

const ROOT = dirname(dirname(fileURLToPath(import.meta.url)))
const INSTALLED = join(homedir(), '.dsh', 'profiles', 'desktop', 'node_modules', 'dsh-mech-workbench')
const SCRIPTS = join(ROOT, 'scripts')
const ARGS = new Set(process.argv.slice(2))
const QUICK = ARGS.has('--quick')
const JSON_OUT = ARGS.has('--json')

const checks = []
function record(name, ok, detail) {
  checks.push({ name, ok: ok === true, detail: String(detail ?? '') })
}

function sha256(path) {
  return createHash('sha256').update(readFileSync(path)).digest('hex').slice(0, 12)
}

function readJson(path) {
  try {
    return JSON.parse(readFileSync(path, 'utf8'))
  } catch {
    return undefined
  }
}

function run(cmd, args, options = {}) {
  return new Promise((resolve) => {
    let child
    try {
      child = spawn(cmd, args, { stdio: ['ignore', 'pipe', 'pipe'], ...options })
    } catch (error) {
      resolve({ code: -1, out: '', err: String(error.message ?? error) })
      return
    }
    let out = ''
    let err = ''
    child.stdout.setEncoding('utf8')
    child.stderr.setEncoding('utf8')
    child.stdout.on('data', (chunk) => { out += chunk })
    child.stderr.on('data', (chunk) => { err += chunk })
    child.on('error', (error) => resolve({ code: -1, out, err: String(error.message ?? error) }))
    child.on('close', (code) => resolve({ code, out, err }))
  })
}

/** 只显示路径尾部，避免刷屏。 */
function shortPath(path) {
  const parts = String(path).split(/[\\/]/).filter(Boolean)
  return parts.length <= 3 ? String(path) : '…' + '/' + parts.slice(-3).join('/')
}

function listFiles(dir, pattern) {
  if (!existsSync(dir)) return []
  return readdirSync(dir)
    .filter((name) => pattern.test(name))
    .sort()
    .map((name) => join(dir, name))
}

// ---------------------------------------------------------------- 1. 版本与同步
function checkVersion() {
  const sourcePkg = readJson(join(ROOT, 'package.json'))
  const version = sourcePkg?.version ?? '(缺少 version)'
  if (!existsSync(INSTALLED)) {
    record('安装副本', false, `未找到 ${INSTALLED}（插件可能没装进 desktop profile）`)
    return version
  }
  let linked = false
  try {
    linked = lstatSync(INSTALLED).isSymbolicLink()
  } catch {}
  const installedPkg = readJson(join(INSTALLED, 'package.json'))
  const installedVersion = installedPkg?.version ?? '(读不到)'
  record(
    '版本一致',
    version === installedVersion,
    `源码 ${version} / 安装副本 ${installedVersion}（${linked ? '符号链接，改源码即生效' : '独立拷贝，需要同步'}）`,
  )

  const pairs = [
    join(ROOT, 'index.js'),
    ...listFiles(join(ROOT, 'lib'), /\.js$/).map((p) => p),
    ...listFiles(SCRIPTS, /\.py$/).map((p) => p),
  ]
  const mismatched = []
  let compared = 0
  for (const source of pairs) {
    const target = join(INSTALLED, source.startsWith(ROOT) ? source.slice(ROOT.length + 1) : basename(source))
    if (!existsSync(target)) {
      mismatched.push(`${basename(source)}(缺)`)
      continue
    }
    compared += 1
    if (sha256(source) !== sha256(target)) mismatched.push(basename(source))
  }
  record(
    '文件同步',
    mismatched.length === 0,
    mismatched.length ? `${mismatched.length} 个不一致：${mismatched.slice(0, 6).join('、')}` : `${compared} 个文件哈希一致`,
  )
  return version
}

// ---------------------------------------------------------------- 2. 解释器四档
const TIERS = [
  ['base', 'base（numpy+PIL）'],
  ['matplotlib', 'matplotlib（+matplotlib）'],
  ['sympy', 'sympy（+sympy）'],
  ['full', 'full（全部依赖）'],
]

async function checkInterpreters() {
  const resolved = {}
  for (const [requirement, label] of TIERS) {
    try {
      const python = await resolvePython(requirement)
      resolved[requirement] = python
      record(`解释器 ${label}`, true, shortPath(python))
    } catch (error) {
      record(`解释器 ${label}`, false, String(error.message ?? error).split('。')[0].slice(0, 150))
    }
  }
  return resolved
}

// ---------------------------------------------------------------- 3. 依赖版本
// sympy 是随包 .pylibs 里的纯 Python 依赖，必须和 probeCode 一样先插进 sys.path。
const PYLIBS = join(ROOT, '.pylibs')
const VERSION_PROBE =
  'import sys, json\n' +
  `sys.path.insert(0, ${JSON.stringify(PYLIBS)})\n` +
  'out = {}\n' +
  'for name in ("numpy", "PIL", "matplotlib", "sympy"):\n' +
  '    try:\n' +
  '        module = __import__(name)\n' +
  '        out[name] = getattr(module, "__version__", "?")\n' +
  '    except Exception:\n' +
  '        out[name] = None\n' +
  'print(json.dumps(out))\n'

async function checkDependencyVersions(resolved) {
  // 不同依赖落在不同解释器上（随包运行时有 numpy/PIL/sympy、vision 运行时才有 matplotlib），
  // 所以要挨个探、按"先探到的非空值"合并。
  const pythons = [...new Set(Object.values(resolved).filter(Boolean))]
  if (!pythons.length) {
    record('依赖版本', false, '没有可用的解释器，无法探测')
    return {}
  }
  const merged = {}
  for (const python of pythons) {
    const probe = await run(python, ['-c', VERSION_PROBE])
    let found = {}
    try {
      found = JSON.parse(probe.out.trim())
    } catch {
      continue
    }
    for (const [name, version] of Object.entries(found)) {
      if (version && !merged[name]) merged[name] = version
    }
  }
  if (!Object.keys(merged).length) {
    record('依赖版本', false, '四档解释器都没能返回依赖版本')
    return {}
  }
  const text = ['numpy', 'PIL', 'matplotlib', 'sympy']
    .map((name) => `${name} ${merged[name] ?? '缺失'}`)
    .join(' / ')
  record('依赖版本', Boolean(merged.numpy && merged.PIL), text)
  return merged
}

// ---------------------------------------------------------------- 4. 出图冒烟
async function checkRender() {
  const out = join(tmpdir(), `mech-doctor-${Date.now()}.png`)
  try {
    const result = await runScript(
      'figure.py',
      {
        out,
        title: 'doctor 冒烟',
        axes: [{ xlabel: 'x', ylabel: 'y', series: [{ kind: 'line', x: [0, 1, 2], y: [0, 1, 4], label: 'y=x²' }] }],
      },
      { requirement: 'matplotlib', timeoutMs: 120000 },
    )
    const size = existsSync(out) ? statSync(out).size : 0
    record('出图冒烟', size > 2000, `${result.backend ?? '?'} 后端，${size} 字节，${result.width ?? '?'}x${result.height ?? '?'}`)
    if (process.env.MECH_DOCTOR_KEEP && existsSync(out)) return out
    if (existsSync(out)) unlinkSync(out)
    return undefined
  } catch (error) {
    record('出图冒烟', false, String(error.message ?? error).slice(0, 200))
    return undefined
  }
}

// ---------------------------------------------------------------- 5. 视觉引擎
async function checkVision(resolved) {
  const python = resolved.base ?? resolved.matplotlib
  if (!python) {
    record('视觉引擎', false, '没有可用的解释器')
    return
  }
  if (QUICK) {
    record('视觉引擎', true, '已跳过（--quick 不联网探测）')
    return
  }
  const run1 = await run(python, [join(SCRIPTS, 'vision.py'), '--doctor'], { timeout: 120000 })
  const text = run1.out.trim()
  const line = text.split('\n').filter(Boolean).pop() ?? ''
  let parsed
  try {
    parsed = JSON.parse(line)
  } catch {}
  if (!parsed) {
    record('视觉引擎', false, `--doctor 没有返回 JSON：${(run1.err || text).trim().slice(0, 140)}`)
    return
  }
  const keyed = (parsed.keys ?? []).filter((item) => item.found).map((item) => item.name)
  const chain = parsed.activeChain ?? parsed.chain ?? parsed.chainNames ?? []
  record(
    '视觉引擎',
    chain.length > 0,
    keyed.length ? `key：${keyed.join('、')}；链路：${chain.join(' > ') || '不可用'}` : '未找到任何 key（viz_check / 第二读者不可用）',
  )
}

// ---------------------------------------------------------------- 输出
function printReport(version) {
  const banner = `dsh-mech-workbench doctor  v${version}`
  process.stdout.write(`\n${banner}\n${'─'.repeat(Math.max(46, banner.length + 4))}\n`)
  for (const item of checks) {
    process.stdout.write(`${item.ok ? '✓' : '✗'} ${item.name.padEnd(26, ' ')} ${item.detail}\n`)
  }
  const failed = checks.filter((item) => !item.ok)
  process.stdout.write(`${'─'.repeat(46)}\n`)
  process.stdout.write(
    failed.length
      ? `结论：${checks.length - failed.length} 项通过、${failed.length} 项失败 → ${failed.map((item) => item.name).join('、')}\n`
      : `结论：${checks.length} 项全部通过\n`,
  )
  process.stdout.write(`提示：完整自测 python test/run_all.py；出图环境可用 DSH_VIZ_PYTHON 显式指定\n\n`)
  return failed.length === 0 ? 0 : 1
}

async function main() {
  const version = checkVersion()
  const resolved = await checkInterpreters()
  await checkDependencyVersions(resolved)
  await checkRender()
  await checkVision(resolved)
  if (JSON_OUT) {
    process.stdout.write(JSON.stringify({ version, ok: checks.every((item) => item.ok), checks }, null, 2) + '\n')
    return checks.every((item) => item.ok) ? 0 : 1
  }
  return printReport(version)
}

process.exitCode = await main()