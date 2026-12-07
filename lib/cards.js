/**
 * 题目卡片：把一个题的「原图路径 / 转写 / 假设 / 步骤 / 答案 / 校核 / 存疑点」
 * 落盘成 JSON，供后续轮次（尤其是图片被压缩省略之后）按 id 取回。
 *
 * 目录默认 `<workspace>/.mech-cards`，每张卡片一个 `<id>.json`。
 *
 * **并发安全（v3.3.0）**：旧实现是无锁的「读-改-写」，实测 10 次并发 `append`
 * 只剩最后 1 条（丢 9 条）。现在两层保护：
 *   1. 进程内按文件路径串行化（`_queues`）——同一卡片的所有写操作排队；
 *   2. 落盘走「临时文件 + rename」原子替换——进程被强杀也不会留下半个 JSON。
 *
 * **损坏容忍**：JSON 解析失败时不再抛原生异常、也不再静默丢弃原内容：
 * `get` 给出可读错误并指出文件路径；`append` 把损坏文件改名备份后重建。
 *
 * @module dsh-mech-workbench-pro/lib/cards
 */

import { mkdir, readFile, readdir, rename, writeFile } from 'node:fs/promises'
import { join, resolve } from 'node:path'

import { safeSlug } from './paths.js'

const DEFAULT_DIR = '.mech-cards'

/** 每个卡片文件一条串行队列：key=绝对路径，value=上一个操作的 promise。 */
const _queues = new Map()

/**
 * 把一次写操作排进该文件的串行队列。
 *
 * @param key - 队列键（卡片文件绝对路径）。
 * @param task - 要执行的操作。
 * @returns task 的返回值。
 */
async function _serialized(key, task) {
  const previous = _queues.get(key) ?? Promise.resolve()
  // 用 catch 兜住前一个操作的失败，否则一次失败会毒化整条队列
  const current = previous.catch(() => {}).then(task)
  _queues.set(key, current)
  try {
    return await current
  } finally {
    // 队尾就是自己时清掉，避免 Map 无限增长
    if (_queues.get(key) === current) _queues.delete(key)
  }
}

/** 解析卡片目录：显式 `dir` 优先，否则 `<workspace>/.mech-cards`。 */
function cardsDir(options = {}) {
  if (options.dir) return resolve(options.dir)
  const workspace = options.workspace ? resolve(options.workspace) : process.cwd()
  return join(workspace, DEFAULT_DIR)
}

/**
 * 把标题变成安全的文件名片段。
 *
 * v3.3.0：旧实现清洗后为空时回落到固定的 `problem`，导致 `"///"` 与 `"***"`
 * 两个不同 id 映射到同一个 `problem.json`（后者覆盖前者）。现在回落值带唯一戳。
 */
function slug(text, fallback) {
  return safeSlug(text, fallback ?? `untitled-${Date.now().toString(36)}`, 48)
}

function cardPath(dir, id) {
  return join(dir, `${slug(id)}.json`)
}

/**
 * 原子写：先写临时文件再 rename，避免半个 JSON。
 *
 * @param path - 目标文件。
 * @param content - 文本内容。
 */
async function _atomicWrite(path, content) {
  const tmp = `${path}.tmp-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`
  await writeFile(tmp, content, 'utf8')
  await rename(tmp, path)
}

/**
 * 读取卡片文件；解析失败时给出**可读**错误（含路径与修复建议）。
 *
 * @param path - 卡片文件绝对路径。
 * @returns 解析后的对象。
 * @throws 文件不存在 / JSON 损坏时抛出中文错误。
 */
async function _readCard(path) {
  let raw
  try {
    raw = await readFile(path, 'utf8')
  } catch (error) {
    if (error?.code === 'ENOENT') {
      throw new Error(`卡片不存在：${path}。可先用 mech_card action="list" 看现有 id，或 action="save" 新建。`)
    }
    throw new Error(`读取卡片失败（${path}）：${error?.message ?? error}`)
  }
  try {
    return JSON.parse(raw)
  } catch (error) {
    throw new Error(
      `卡片文件损坏，无法解析 JSON：${path}（${error?.message ?? error}）。` +
        '该文件可能被中断的写入截断；可删除它后重新 save，或手工修好再读。',
    )
  }
}

/**
 * 保存或合并一张卡片。
 *
 * @param payload - 卡片字段；`id` 决定文件名，`merge: true` 时与既有内容深合并。
 * @param options - `workspace` 或 `dir`。
 * @returns 写入路径与卡片内容。
 */
export async function saveCard(payload, options = {}) {
  const dir = cardsDir(options)
  await mkdir(dir, { recursive: true })
  const id = payload?.id || slug(payload?.title) || `problem-${Date.now()}`
  const path = cardPath(dir, id)
  return _serialized(path, async () => {
    let existing = {}
    if (payload?.merge !== false) {
      try {
        existing = JSON.parse(await readFile(path, 'utf8'))
      } catch {
        existing = {}
      }
    }
    const now = new Date().toISOString()
    const merged = {
      ...existing,
      ...payload,
      id,
      created: existing.created ?? now,
      updated: now,
    }
    delete merged.merge
    await _atomicWrite(path, `${JSON.stringify(merged, null, 2)}\n`)
    return { path, card: merged }
  })
}

/** 读取一张卡片。 */
export async function getCard(id, options = {}) {
  const path = cardPath(cardsDir(options), id)
  return { path, card: await _readCard(path) }
}

/** 列出卡片目录下的全部卡片（按更新时间倒序）。 */
export async function listCards(options = {}) {
  const dir = cardsDir(options)
  let names = []
  try {
    names = (await readdir(dir)).filter((name) => name.endsWith('.json'))
  } catch {
    return { dir, cards: [] }
  }
  const cards = []
  for (const name of names) {
    const path = join(dir, name)
    try {
      const card = JSON.parse(await readFile(path, 'utf8'))
      cards.push({
        id: card.id ?? name.replace(/\.json$/, ''),
        title: card.title ?? '',
        updated: card.updated ?? '',
        answers: card.answers ?? undefined,
      })
    } catch {
      // 损坏的卡仍然列出来，但明确标注，并给出可读原因
      cards.push({
        id: name.replace(/\.json$/, ''),
        title: '(无法解析：文件可能被截断)',
        broken: true,
      })
    }
  }
  cards.sort((a, b) => String(b.updated ?? '').localeCompare(String(a.updated ?? '')))
  return { dir, cards }
}

/**
 * 追加一段内容到卡片的某个数组字段（如 steps、doubts）。
 *
 * v3.3.0：整个「读-改-写」在队列内完成；文件损坏时先备份再重建，
 * 绝不静默丢弃原内容。
 *
 * @param id - 卡片 id。
 * @param field - 数组字段名。
 * @param items - 追加条目。
 * @param options - `workspace` 或 `dir`。
 */
export async function appendCard(id, field, items, options = {}) {
  const dir = cardsDir(options)
  await mkdir(dir, { recursive: true })
  const path = cardPath(dir, id)
  return _serialized(path, async () => {
    let existing = { id }
    let backup = null
    try {
      existing = JSON.parse(await readFile(path, 'utf8'))
    } catch (error) {
      if (error?.code !== 'ENOENT') {
        // 损坏：改名备份后重建，并如实告知调用方
        backup = `${path}.broken-${Date.now().toString(36)}`
        try {
          await rename(path, backup)
        } catch {
          backup = null
        }
      }
    }
    const list = Array.isArray(existing[field]) ? [...existing[field]] : []
    list.push(...(Array.isArray(items) ? items : [items]))
    const now = new Date().toISOString()
    const merged = {
      ...existing,
      id,
      [field]: list,
      created: existing.created ?? now,
      updated: now,
    }
    await _atomicWrite(path, `${JSON.stringify(merged, null, 2)}\n`)
    const result = { path, card: merged }
    if (backup) result.backup = backup
    return result
  })
}
