/**
 * 扩展内核注册层（extension API v1）。
 *
 * 设计目标：以后新增一个学科内核或一个新的画图内核，只需要新增一个
 * `extensions/<id>/extension.json` + 入口脚本，不需要修改 index.js / lib/python.js
 * / scripts/figure.py / scripts/schematic.py 的核心路由。
 *
 * 两类扩展：
 *   - subject：注册命名空间（例如 `statics:`），自动接入 `mech_analyze` 路由、
 *     结果缓存、常驻 worker；可选声明 `tool` 自动生成独立工具。
 *   - drawing：Python 侧 `drawing_registry.py` 读取同一份 manifest，可注册
 *     figure 的 preset / series，或 schematic 的 engine；同样可选声明 `tool`
 *     自动生成顶层出图工具。
 *
 * 安全边界：扩展脚本会在本机以当前用户权限执行，等价于安装一个本地插件；
 * 只应从可信来源加载。manifest 中的入口路径必须落在扩展目录内。
 *
 * @module dsh-mech-workbench-pro/lib/extensions
 */

import { existsSync, readdirSync, readFileSync, statSync } from 'node:fs'
import { delimiter, dirname, isAbsolute, join, relative, resolve as resolvePath } from 'node:path'
import { fileURLToPath } from 'node:url'

const PLUGIN_ROOT = fileURLToPath(new URL('..', import.meta.url))
const SCRIPTS_DIR = join(PLUGIN_ROOT, 'scripts')
const BUILTIN_CATALOG = join(PLUGIN_ROOT, 'extensions', 'builtin.json')
export const EXTENSION_SCHEMA = 'dsh-mech.extension/v1'
export const EXTENSION_ENV = 'DSH_MECH_EXTENSIONS'

/** 内置工具名：扩展声明的工具不得占用这些名字。 */
const RESERVED_TOOL_NAMES = new Set([
  'mech_read_problem',
  'mech_verify_reading',
  'mech_analyze',
  'mech_diagram',
  'mech_card',
  'ee_analyze',
  'semi_analyze',
  'viz_figure',
  'viz_check',
  'viz_annotate',
  'viz_schematic',
  'signal_analyze',
  'rf_analyze',
  'comm_analyze',
  'mcu_analyze',
  'symbolic_math',
])

const ID_RE = /^[a-z0-9][a-z0-9_.-]{1,63}$/
const NAMESPACE_RE = /^[a-z][a-z0-9_]{1,31}$/
const TOOL_NAME_RE = /^[a-z][a-z0-9_]{2,63}$/
const MODULE_RE = /^[A-Za-z0-9_.-]+$/

let registryCache = null

function readJson(path) {
  try {
    const text = readFileSync(path, 'utf8').replace(/^\uFEFF/, '')
    return { value: JSON.parse(text) }
  } catch (error) {
    return { error: `JSON 解析失败：${error?.message ?? error}` }
  }
}

function isStringArray(value) {
  return Array.isArray(value) && value.every((item) => typeof item === 'string')
}

function normalizeRequirements(value, fallback) {
  if (value === undefined) return { value: fallback }
  if (!isStringArray(value) || !value.length) return { error: 'requirements 必须是非空字符串数组' }
  const out = []
  for (const raw of value) {
    const name = raw.trim()
    if (!MODULE_RE.test(name)) return { error: `requirements 含非法模块名：${raw}` }
    if (!out.includes(name)) out.push(name)
  }
  return { value: out }
}

function normalizeTimeout(value, fallback = 120000) {
  if (value === undefined) return { value: fallback }
  if (!Number.isFinite(value) || value < 100 || value > 600000) {
    return { error: 'timeoutMs 必须是 100..600000 之间的数字' }
  }
  return { value: Math.trunc(value) }
}

function normalizeCache(manifest) {
  const mode = manifest.cache === undefined ? 'none' : manifest.cache
  if (!['pure', 'content', 'none'].includes(mode)) {
    return { error: 'cache 只能是 pure / content / none' }
  }
  let contentKeys = []
  if (mode === 'content') {
    if (!isStringArray(manifest.contentKeys) || !manifest.contentKeys.length) {
      return { error: 'cache=content 时必须提供非空 contentKeys 字符串数组' }
    }
    contentKeys = [...new Set(manifest.contentKeys.map((item) => item.trim()).filter(Boolean))]
    if (!contentKeys.length) return { error: 'contentKeys 不能为空' }
  }
  return { value: { mode, contentKeys } }
}

function normalizeWarmModules(value) {
  if (value === undefined) return { value: [] }
  if (!isStringArray(value)) return { error: 'warmModules 必须是字符串数组' }
  const out = []
  for (const raw of value) {
    const name = raw.trim()
    if (!MODULE_RE.test(name)) return { error: `warmModules 含非法模块名：${raw}` }
    if (!out.includes(name)) out.push(name)
  }
  return { value: out }
}

function normalizeTool(raw, kind) {
  if (raw === undefined) return { value: null }
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) {
    return { error: 'tool 必须是对象' }
  }
  const name = String(raw.name ?? '').trim()
  if (!TOOL_NAME_RE.test(name)) return { error: 'tool.name 必须匹配 ^[a-z][a-z0-9_]{2,63}$' }
  if (RESERVED_TOOL_NAMES.has(name)) return { error: `tool.name=${name} 与内置工具冲突` }
  const description = String(raw.description ?? '').trim()
  if (!description) return { error: 'tool.description 不能为空' }
  const specDescription = String(
    raw.specDescription ?? (kind === 'drawing' ? '画图 spec（JSON 对象，字段见扩展文档）' : '内核 spec（JSON 对象，格式同 mech_analyze）'),
  ).trim()
  return {
    value: {
      name,
      description,
      specDescription,
    },
  }
}

function isInside(root, target) {
  const rel = relative(root, target)
  return rel !== '' && !rel.startsWith('..') && !isAbsolute(rel)
}

function listManifestPaths(root) {
  const out = []
  if (!root) return out
  try {
    if (statSync(root).isFile()) return out
  } catch {
    return out
  }
  if (existsSync(join(root, 'extension.json'))) {
    out.push({ root, manifestPath: join(root, 'extension.json') })
    return out
  }
  let entries = []
  try {
    entries = readdirSync(root, { withFileTypes: true })
  } catch {
    return out
  }
  for (const entry of entries.sort((a, b) => a.name.localeCompare(b.name))) {
    if (!entry.isDirectory() || entry.name.startsWith('.') || entry.name.startsWith('_')) continue
    const dir = join(root, entry.name)
    const manifestPath = join(dir, 'extension.json')
    if (existsSync(manifestPath)) out.push({ root: dir, manifestPath })
  }
  return out
}

function externalRoots() {
  const raw = process.env[EXTENSION_ENV]
  if (!raw) return []
  const seen = new Set()
  const out = []
  for (const piece of raw.split(delimiter)) {
    const trimmed = piece.trim()
    if (!trimmed) continue
    const absolute = resolvePath(trimmed)
    const key = process.platform === 'win32' ? absolute.toLowerCase() : absolute
    if (seen.has(key)) continue
    seen.add(key)
    out.push(absolute)
  }
  return out
}

function loadBuiltinCatalog(diagnostics) {
  const result = readJson(BUILTIN_CATALOG)
  if (result.error) {
    diagnostics.push(`builtin.json：${result.error}`)
    return { subjects: [], drawings: [] }
  }
  const data = result.value ?? {}
  if (data.schema !== 'dsh-mech.extension-catalog/v1') {
    diagnostics.push(`builtin.json：schema 不是 dsh-mech.extension-catalog/v1`)
    return { subjects: [], drawings: [] }
  }
  const subjects = []
  for (const raw of data.subjects ?? []) {
    const ns = String(raw.namespace ?? '').trim()
    const script = String(raw.script ?? '').trim()
    if (!NAMESPACE_RE.test(ns) || !script.endsWith('.py') || script.includes('/') || script.includes('\\')) {
      diagnostics.push(`builtin.json：非法内置学科项 ${JSON.stringify(raw)}`)
      continue
    }
    const reqs = normalizeRequirements(raw.requirements, ['numpy'])
    const timeout = normalizeTimeout(raw.timeoutMs, 120000)
    const cache = normalizeCache(raw)
    if (reqs.error || timeout.error || cache.error) {
      diagnostics.push(`builtin.json：${ns} 配置非法：${reqs.error || timeout.error || cache.error}`)
      continue
    }
    subjects.push({
      id: `builtin:subject:${ns}`,
      origin: 'builtin',
      kind: 'subject',
      namespace: ns,
      title: String(raw.title ?? ns),
      description: '',
      requirements: reqs.value,
      timeoutMs: timeout.value,
      cacheMode: cache.value.mode,
      contentKeys: cache.value.contentKeys,
      warmModules: [],
      tool: null,
      script,
      scriptPath: join(SCRIPTS_DIR, script),
      entryRel: script,
      root: PLUGIN_ROOT,
      manifestPath: BUILTIN_CATALOG,
      apiVersion: EXTENSION_SCHEMA,
    })
  }
  const drawings = []
  for (const raw of data.drawings ?? []) {
    const id = String(raw.id ?? '').trim()
    const script = String(raw.script ?? '').trim()
    if (!ID_RE.test(id) || !script.endsWith('.py') || script.includes('/') || script.includes('\\')) {
      diagnostics.push(`builtin.json：非法内置画图项 ${JSON.stringify(raw)}`)
      continue
    }
    const reqs = normalizeRequirements(raw.requirements, ['matplotlib'])
    const timeout = normalizeTimeout(raw.timeoutMs, 180000)
    if (reqs.error || timeout.error) {
      diagnostics.push(`builtin.json：${id} 配置非法：${reqs.error || timeout.error}`)
      continue
    }
    drawings.push({
      id,
      origin: 'builtin',
      kind: 'drawing',
      title: String(raw.title ?? id),
      description: '',
      requirements: reqs.value,
      timeoutMs: timeout.value,
      cacheMode: 'none',
      contentKeys: [],
      warmModules: [],
      tool: null,
      script,
      scriptPath: join(SCRIPTS_DIR, script),
      entryRel: script,
      root: PLUGIN_ROOT,
      manifestPath: BUILTIN_CATALOG,
      apiVersion: EXTENSION_SCHEMA,
    })
  }
  return { subjects, drawings }
}

function parseExtensionManifest(dir, manifestPath, diagnostics) {
  const loaded = readJson(manifestPath)
  if (loaded.error) {
    diagnostics.push(`${manifestPath}：${loaded.error}`)
    return null
  }
  const raw = loaded.value
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) {
    diagnostics.push(`${manifestPath}：顶层必须是 JSON 对象`)
    return null
  }
  const reject = (message) => {
    diagnostics.push(`${manifestPath}：${message}`)
    return null
  }
  if (raw.schema !== EXTENSION_SCHEMA) return reject(`schema 必须是 ${EXTENSION_SCHEMA}`)
  const kind = String(raw.kind ?? '').trim()
  if (!['subject', 'drawing'].includes(kind)) return reject('kind 只能是 subject / drawing')
  const id = String(raw.id ?? '').trim()
  if (!ID_RE.test(id)) return reject('id 必须匹配 ^[a-z0-9][a-z0-9_.-]{1,63}$')
  let namespace = ''
  if (kind === 'subject') {
    namespace = String(raw.namespace ?? '').trim()
    if (!NAMESPACE_RE.test(namespace)) {
      return reject('subject 扩展的 namespace 必须匹配 ^[a-z][a-z0-9_]{1,31}$')
    }
  }
  const entryRaw = String(raw.entry ?? '').trim()
  if (!entryRaw || !entryRaw.endsWith('.py') || isAbsolute(entryRaw)) {
    return reject('entry 必须是指向扩展目录内 .py 文件的相对路径')
  }
  const entry = resolvePath(dir, entryRaw)
  if (!isInside(dir, entry)) return reject('entry 不允许跳出扩展目录')
  if (!existsSync(entry) || !statSync(entry).isFile()) return reject(`entry 文件不存在：${entryRaw}`)
  const requirements = normalizeRequirements(raw.requirements, kind === 'subject' ? ['numpy'] : ['matplotlib'])
  if (requirements.error) return reject(requirements.error)
  const timeout = normalizeTimeout(raw.timeoutMs, kind === 'subject' ? 120000 : 180000)
  if (timeout.error) return reject(timeout.error)
  const cache = normalizeCache(raw)
  if (cache.error) return reject(cache.error)
  if (kind === 'drawing' && cache.value.mode !== 'none') {
    return reject('drawing 扩展必须 cache=none（出图会落盘，不做结果缓存）')
  }
  const warmModules = normalizeWarmModules(raw.warmModules)
  if (warmModules.error) return reject(warmModules.error)
  const tool = normalizeTool(raw.tool, kind)
  if (tool.error) return reject(tool.error)
  return {
    id,
    origin: 'external',
    kind,
    namespace,
    title: String(raw.title ?? id).trim() || id,
    description: String(raw.description ?? '').trim(),
    version: String(raw.version ?? '0.0.0').trim(),
    requirements: requirements.value,
    timeoutMs: timeout.value,
    cacheMode: cache.value.mode,
    contentKeys: cache.value.contentKeys,
    warmModules: warmModules.value,
    tool: tool.value,
    script: `${id}/${entryRaw.replace(/\\/g, '/')}`,
    scriptPath: entry,
    entryRel: entryRaw.replace(/\\/g, '/'),
    root: dir,
    manifestPath,
    apiVersion: EXTENSION_SCHEMA,
  }
}

function buildRegistry() {
  const diagnostics = []
  const builtin = loadBuiltinCatalog(diagnostics)
  const extensions = [...builtin.subjects, ...builtin.drawings]
  const subjectsByNamespace = new Map()
  const drawingsById = new Map()
  const ids = new Set()
  const toolNames = new Map()

  for (const item of extensions) {
    ids.add(`${item.kind}:${item.id}`)
    if (item.kind === 'subject') subjectsByNamespace.set(item.namespace, item)
    else drawingsById.set(item.id, item)
  }

  // 内置扩展目录（随包携带，用户可直接往 extensions/ 下放目录）
  const pluginExtDir = join(PLUGIN_ROOT, 'extensions')
  const candidates = []
  const seenManifest = new Set()
  const addCandidates = (root) => {
    for (const item of listManifestPaths(root)) {
      const key = process.platform === 'win32' ? item.manifestPath.toLowerCase() : item.manifestPath
      if (seenManifest.has(key)) continue
      seenManifest.add(key)
      candidates.push(item)
    }
  }
  addCandidates(pluginExtDir)
  for (const root of externalRoots()) addCandidates(root)

  for (const { root, manifestPath } of candidates) {
    const descriptor = parseExtensionManifest(root, manifestPath, diagnostics)
    if (!descriptor) continue
    const idKey = `${descriptor.kind}:${descriptor.id}`
    if (ids.has(idKey)) {
      diagnostics.push(`${manifestPath}：id 冲突（${idKey}），已跳过`)
      continue
    }
    if (descriptor.kind === 'subject') {
      if (subjectsByNamespace.has(descriptor.namespace)) {
        diagnostics.push(`${manifestPath}：namespace=${descriptor.namespace} 已被注册，已跳过`)
        continue
      }
      subjectsByNamespace.set(descriptor.namespace, descriptor)
      ids.add(idKey)
    } else {
      if (drawingsById.has(descriptor.id)) {
        diagnostics.push(`${manifestPath}：drawing id=${descriptor.id} 已被注册，已跳过`)
        continue
      }
      drawingsById.set(descriptor.id, descriptor)
      ids.add(idKey)
    }
    if (descriptor.tool) {
      const name = descriptor.tool.name
      if (toolNames.has(name)) {
        diagnostics.push(`${manifestPath}：tool.name=${name} 与扩展 ${toolNames.get(name)} 冲突，工具未注册`)
        descriptor.tool = null
      } else {
        toolNames.set(name, descriptor.id)
      }
    }
    extensions.push(descriptor)
  }

  return {
    builtins: builtin,
    extensions,
    subjectsByNamespace,
    drawingsById,
    diagnostics,
  }
}

/**
 * 读取（并缓存）扩展注册表。环境变量 DSH_MECH_EXTENSIONS 变更后调用
 * refreshExtensions() 或传 { force: true } 重新扫描。
 */
export function loadExtensionRegistry({ force = false } = {}) {
  if (!registryCache || force) registryCache = buildRegistry()
  return registryCache
}

export function refreshExtensions() {
  registryCache = null
  return loadExtensionRegistry()
}

export function extensionDiagnostics() {
  return [...loadExtensionRegistry().diagnostics]
}

/** 所有学科内核描述（内置 + 外部），按命名空间查找用。 */
export function subjectKernelDescriptors() {
  return [...loadExtensionRegistry().subjectsByNamespace.values()]
}

export function externalSubjectNamespaces() {
  return loadExtensionRegistry()
    .extensions
    .filter((item) => item.kind === 'subject' && item.origin === 'external')
    .map((item) => item.namespace)
    .sort()
}

export function resolveSubjectNamespace(namespace) {
  const key = String(namespace ?? '').trim().toLowerCase()
  if (!key) return null
  return loadExtensionRegistry().subjectsByNamespace.get(key) ?? null
}

export function drawingKernelDescriptors() {
  return [...loadExtensionRegistry().drawingsById.values()]
}

export function extensionToolDescriptors() {
  return loadExtensionRegistry()
    .extensions
    .filter((item) => item.origin === 'external' && item.tool)
    .map((extension) => ({ extension, tool: extension.tool }))
}

/** 根据入口绝对路径找扩展描述（供 python.js 查缓存策略 / 预热模块）。 */
export function extensionByScriptPath(scriptPath) {
  if (!scriptPath) return null
  const target = resolvePath(scriptPath)
  const key = process.platform === 'win32' ? target.toLowerCase() : target
  for (const item of loadExtensionRegistry().extensions) {
    if (item.origin !== 'external') continue
    const port = process.platform === 'win32' ? item.scriptPath.toLowerCase() : item.scriptPath
    if (port === key) return item
  }
  return null
}

export function getExtensionScriptPolicy(scriptPath) {
  const extension = extensionByScriptPath(scriptPath)
  if (!extension) return null
  return {
    mode: extension.cacheMode,
    contentKeys: extension.contentKeys,
    warmModules: extension.warmModules,
  }
}

export function extensionInventory() {
  const registry = loadExtensionRegistry()
  return {
    schema: EXTENSION_SCHEMA,
    env: EXTENSION_ENV,
    subjects: subjectKernelDescriptors().map((item) => ({
      namespace: item.namespace,
      origin: item.origin,
      id: item.id,
      script: item.script,
      cache: item.cacheMode,
    })),
    drawings: drawingKernelDescriptors().map((item) => ({
      id: item.id,
      origin: item.origin,
      script: item.script,
      tool: item.tool?.name ?? null,
    })),
    tools: extensionToolDescriptors().map((item) => item.tool.name),
    diagnostics: [...registry.diagnostics],
  }
}