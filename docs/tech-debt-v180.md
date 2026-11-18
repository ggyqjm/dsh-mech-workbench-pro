# v1.8.0 技术债裁决（D 任务）—— 给结论，不两边都留

## D1：mpl 回退通道 → **裁决：②降级为"仅兼容、不进任何门"（已实施）**

### 数据（谁在用 mpl）

| 依赖方 | 证据 |
|---|---|
| 产品路由 | `scripts/schematic.py` backend 三态 `auto / mpl / circuitikz`；auto 在 v1.7.9 会静默退 mpl（`_render_tikz_with_fallback` 原实现） |
| tikz 侧反向引流 | `schematic_tikz.py` 5 处 SpecError 把用户引向 mpl：红色 MNA 标注（L84/258）、中文标注（L104）、v1 显式坐标/布局键（L120）、特殊元件类型（L170）、缺数值（L194） |
| 测试 | backend_parity_cases（mpl↔tikz 对照门）、schematic_cases（红 MNA/显式坐标/via/open_ports 24 项）、readback_cases、b1/b4_cases、coverage_v2_cases、probe_cases |
| 用户路径 | 中文标注、显式坐标布局、ee_result 红 MNA 标注、量级哨兵（v1 解析层）等 mpl 专属能力没有 circuitikz 等价物 |

**结论：不是"无人依赖"——删掉会破坏真实用户路径与一批测试 → 不选 ①。**

### ②的落地内容（全部已实施）

1. **auto 不再静默降级**（F4，任务书 §4.3"不许静默降级出图"）：
   - 引擎缺失 → `ok=false` + `error_code=tex_engine_missing` + 修复提示（tools/fetch_tectonic.py）；
   - 缓存缺失 → `tex_cache_missing`；表达不了/编译失败 → 原样上抛可读错误；
   - 判据用例 `test/cases/fail_loud_cases.py`（L1 缺引擎→无图；L1b 在位不误伤；L2 显式 mpl 可用且带声明）。
   - 先红后绿：`_verify/v180/fail_loud_RED.log`（v1.7.9 行为 ok=true 出 mpl-grid 图）→ GREEN 3/3。
   - 变异 MUT-SF4（旁路引擎检查 + 恢复静默回退）→ L1 复红。
2. **mpl 只剩显式入口**：`backend="mpl"` 显式声明才走；输出必带
   `"兼容通道（mpl）：本图由降级渲染器输出，质量低于主通道 circuitikz"` 声明。
3. **不进任何门**：新增门一律以 circuitikz 为准；mpl 相关既有测试改挂显式
   backend="mpl"（schematic_cases 24 项已改，全部通过），作为兼容通道自身的回归网。
4. README 已知问题段写明（见 E 任务改动）。

## D2：G19 长宽比 1.623 → **裁决：保留例外（写进 README 已知问题）**

- 现状：G19（三运放仪表放大）页面长宽比 **1.623**，门槛 1.6；`tikz_geom_cases`
  实测 33 OK / 1 XX（G19）/ 8 N/A；判据线未放宽（不许拉坐标已遵守）。
- 结构性原因：左右对称的横向拓扑，等比缩放不改变长宽比；要变方必须**纵向折叠
  输入级（重写 U 型块放置逻辑）**。
- 改布局工作量估算：U 型块放置算法重写 + 42 张全量回归重定基线 + oracle 42 张
  重录 ≈ **2–3 天**；收益只有 1 张图 1.623→1.6（视觉差异 ~1.4%，可忽略）。
- **结论：保留例外。** 理由：拓扑决定的比例不是渲染缺陷；花 2–3 天换 1.4% 的
  视觉比例、还冒 42 张回归风险，不值。已写进 README 已知问题（E 任务）。

## v1.8.1 追加（T3/T4 收口，2026-11-18）

### T3-B（落地）：mpl 通道维持 legacy，四条排版判据统一 info

- `tools/sch_lint.py`：`R12` 由 `high` 降为 `info`（`R13/R26/R27` 早在 B21-2 已是 info）。
  **只动这四条排版判据，其余判据阈值/严重度一个字未改。**
- 实测（mpl 通道 `backend="mpl"` 渲染 42 张 = 34 张原理图 + 8 张模板，再逐张 lint）：
  R12 失败 2 张（G13 2 对、G18 3 对）、R13 失败 0 张、R26 失败 18 张、R27 失败 23 张，
  **全部计为 info**；blocker/high 不因这四条增加。日志 `test/out/v181-logs/T3-mpl-lint.log`。
- circuitikz 主通道不受影响：`tikz_geom_cases.py` 的排版判据（lover/lborder/lwire/
  lglyph/lpair）阈值零改动，34 张实测与 v1.8.0 完全一致（见下条）。
- 顺带修一个使 lint 无法整批运行的真 bug（D3）：当前 circuitikz 产物的 `bodies`
  是 rect 数组与 dict 混排，旧代码对数组调用 `.get` → G1 起 `AttributeError`；
  现按形状归一（数组补唯一合成 owner，dict 原样），判据阈值未动。

### T4（量化后维持例外）：G19 1.623

- 量化说明单列在 [docs/g19-aspect.md](g19-aspect.md)；门槛 1.6 未动，未加白名单。
- **口径更正（重要）**：v1.8.0 文档里的“33 OK / 1 XX”在 **tag v1.8.0 的干净副本上
  复跑不成立**——实测是 **32 OK / 2 XX**：G19（lover=1、glyph=4）与
  G25（label-on-wire：R1 的 `10 kΩ` 压 x=5.5 的 VCC 立线）。本任务未改动任何
  生成/判据代码，v1.8.1 与 v1.8.0 逐张同值，属**零回退**；陈旧的是文档数字。
  证据：`test/tmp/logs/T3-geom-gate.log` 与 v1.8.0 干净副本同项复跑。

