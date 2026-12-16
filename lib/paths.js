/**
 * 路径安全与唯一命名（v3.3.0）。
 *
 * 修复三类真实缺陷：
 *   1. `out`/`out_dir` 可以 `../` 穿越出 workspace（实测写到 D:\ 根）；
 *   2. `stamp()` 只有秒级精度，同秒内两次调用生成同一文件名，后者静默覆盖前者；
 *   3. 输入 basename 直接做输出名（`q1_beam-processed.png`），并发调用必然互相覆盖。
 *
 * 设计原则：**默认不信任调用方给的路径**。所有写操作都过 `safeOut`，
 * 所有"默认文件名"都过 `uniqueName`（毫秒 + 计数器 + 随机后缀）。
 *
 * @module dsh-mech-workbench-pro/lib/paths
 */

import { resolve } from 'node:path'

/** 进程内单调计数器：同一毫秒内多次调用也不撞。 */
let _seq = 0

/** 6 位随机后缀（base36），与时间戳/计数器组合后碰撞概率可忽略。 */
function randomSuffix() {
  return Math.floor(Math.random() * 0x1000000).toString(36).padStart(4, '0')
}

/**
 * 生成一个几乎不可能重复的文件名片段。
 *
 * 旧实现是 `new Date().toISOString()` 去掉分隔符——只有**秒**精度，
 * 实测同一秒内连续 3 次调用全部得到同一名字。现在补到毫秒 + 计数器 + 随机。
 *
 * @returns 形如 `20261207T145730123-0042-k9x2` 的片段（可用于文件名）。
 */
export function uniqueStamp() {
  _seq = (_seq + 1) % 10000
  const now = new Date()
  const iso = now.toISOString() // 2026-12-07T14:57:30.123Z
  const date = iso.slice(0, 10).replace(/-/g, '')
  const time = iso.slice(11, 23).replace(/[:.]/g, '') // 145730123
  return `${date}T${time}-${String(_seq).padStart(4, '0')}-${randomSuffix()}`
}

/**
 * 路径比较用的归一化键：Windows 文件系统不区分大小写，`C:\Work` 与 `c:\work`
 * 是同一个目录；Linux/macOS 保持原样（macOS 虽也大小写不敏感，但保留区分更安全）。
 *
 * @param path - 待比较的路径。
 * @param platform - 平台名（默认当前平台；导出供测试）。
 * @returns 归一化后的字符串。
 */
export function pathCompareKey(path, platform = process.platform) {
  const text = String(path)
  return platform === 'win32' ? text.toLowerCase() : text
}

/**
 * 判断 `target` 是否等于 `root` 或位于其内部（纯字符串比较，不访问文件系统）。
 *
 * @param root - 目录根（已 resolve 的规范路径）。
 * @param target - 待判断的规范路径。
 * @param platform - 平台名（默认当前平台；导出供测试）。
 * @returns 在内部（或就是 root）返回 true。
 */
export function isPathInside(root, target, platform = process.platform) {
  const sepChar = platform === 'win32' ? '\\' : '/'
  const rootKey = pathCompareKey(root, platform)
  const targetKey = pathCompareKey(target, platform)
  const rootWithSep = rootKey.endsWith(sepChar) ? rootKey : rootKey + sepChar
  return targetKey === rootKey || targetKey.startsWith(rootWithSep)
}

/**
 * 把一个路径约束在 workspace 内；越界直接抛可读错误。
 *
 * 只对**写入路径**调用（`out`、`out_dir`）。读取路径允许绝对路径
 * （用户可能指向 workspace 外的题图），但也走一次规范化以免 `..` 混淆。
 *
 * @param workspace - 工作区根目录（绝对路径）。
 * @param target - 调用方给的路径（绝对或相对）。
 * @param label - 出错时点名的参数名（如 `out`）。
 * @returns 规范化后的绝对路径。
 * @throws 目标落在 workspace 之外时抛出，消息里给出两端路径。
 */
export function safeOut(workspace, target, label = 'out') {
  const root = resolve(workspace)
  const abs = resolve(root, target)
  // 用大小写归一后的键比较：旧实现直接 startsWith，在 Windows 上会把
  // 盘符/目录大小写写法不同的合法路径误判成"越界"（只误伤，不放行越界）。
  if (!isPathInside(root, abs)) {
    throw new Error(
      `${label} 不允许写到 workspace 之外：${abs}（workspace=${root}）。` +
        '要写到别处请显式传绝对路径的 workspace，或把 out 改成 workspace 内的相对路径。',
    )
  }
  return abs
}

/**
 * 读取路径的规范化：允许绝对路径，但把相对路径**相对 workspace** 解析。
 *
 * 修复"mech_read_problem 用 resolve(args.image) 落到进程 cwd"的不一致：
 * 与 viz_check / viz_annotate 等其他工具统一成同一套解析规则。
 *
 * @param workspace - 工作区根目录。
 * @param target - 调用方给的路径。
 * @returns 绝对路径。
 */
export function resolveIn(workspace, target) {
  return resolve(resolve(workspace), String(target ?? ''))
}

/** 文件名里不允许出现的字符（Windows 最严格，取并集）。 */
const UNSAFE_CHARS = /[\\/:*?"<>|\u0000-\u001f]/g

/**
 * Windows 保留设备名：不区分大小写，带扩展名也一样被当成设备
 * （`CON.json` 在 Windows 上仍是 CON）。落盘会报 EINVAL/EPERM。
 */
const WINDOWS_RESERVED_NAME = /^(con|prn|aux|nul|com[0-9]|lpt[0-9])(\..*)?$/i

/**
 * 把任意字符串变成安全的文件名片段（保留中文/emoji，只替换非法字符）。
 *
 * @param text - 原始文本。
 * @param fallback - 清洗后为空时的兜底。
 * @param maxLength - 最大长度（Windows 单段 255，留余量）。
 * @returns 安全片段。
 */
export function safeSlug(text, fallback = 'untitled', maxLength = 120) {
  const cleaned = String(text ?? '')
    .replace(UNSAFE_CHARS, '-')
    .replace(/-+/g, '-')
    .replace(/^[-.]+|[-.]+$/g, '')
    .slice(0, maxLength)
  const out = cleaned || fallback
  // Windows 把 CON/NUL/COM1… 当设备：加下划线前缀避开（顺手也避开了大小写变体）。
  return WINDOWS_RESERVED_NAME.test(out) ? `_${out}` : out
}
