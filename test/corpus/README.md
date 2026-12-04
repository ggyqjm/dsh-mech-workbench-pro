# test/corpus — v2/v3 验证语料

本目录是 Schematic Compiler 验证门的固定语料，由 `tools/schc_verify.py`
（v2 报告）与 `tools/schc_gate.py` / `python -m schc.verify <gate>`（v3 门）
消费，不参与生产渲染。

```
test/corpus/
├── golden/
│   ├── report_baseline.json      # 42 张金标准的结构/报告基线
│   ├── native_visual.json        # v3 native 视觉回归清单（入口 → 每页 PNG 基线）
│   └── native_visual/            # v3 每页 320px 灰度 PNG 基线（SSIM 对比）
├── golden/random1000.json        # v3 1000 随机语料清单（seed/count/digest）
├── synthetic/                    # 7 张手写合成 spec（SYN01..SYN07），与 42 张金标准合称 "42+7"
└── mutations/                    # ERC/DRC/readability 正反例 + mutation 自证
```

## v3 门（只允许 0 allowlist）

| 门 | 命令 | 判据 |
|---|---|---|
| page-aware DRC/ERC | `python -m schc.verify page` | 每页 bbox/端口/页码/跨页；无 PDRC/PERC error |
| native golden | `python -m schc.verify native` | 42+7 语料里 41 张电气图 0 ERC/DRC/页/exam 硬伤；8 张模板走 v1 模板路径；**0 allowlist** |
| 视觉回归 | `python -m schc.verify visual` | 每页 PDF→320px 灰度 PNG，SSIM ≥ 0.99、像素差 ≤ 0.5% |
| 确定性 | `python -m schc.verify determinism` | 同 spec 两次编译：TikZ/SVG/sidecar 逐字节一致，且同页 scene_hash 一致 |
| 性能 | `python -m schc.verify perf` | 50 元件几何 <2s、42 图全量 <60s |
| 1000 随机语料 | `python -m schc.verify random` | 1000/1000 合法 + frontend/ERC 通过；generator digest 与清单一致 |

视觉/随机语料基线由 `--update` / `--update-manifest` 重建：
**基线变更必须在评审中单独说明**（它意味着画面或语料真的变了）。
`tools/schc_gate.py` 首次运行发现缺失基线时会自动 bootstrap；之后缺失即失败。

## synthetic/

都是 legacy netlist spec（与 `test/cases/schematic_specs.py` 同格式），
可直接被 `schc.frontend.elaborate()` 加载：

| id | 内容 | 覆盖点 |
|---|---|---|
| SYN01 | 电阻分压器 | 基础两端件 + 端口 |
| SYN02 | 一阶 RC 低通 | 电容网络 |
| SYN03 | 分压偏置共射放大器 | 三极管 + 耦合电容 |
| SYN04 | MOS 差分对 | 三端器件 + 电流源 |
| SYN05 | 惠斯通电桥 | 桥式拓扑 |
| SYN06 | CMOS 反相器链（两级） | PMOS/NMOS 互补 + 级联 |
| SYN07 | 运放反相放大器 | 运放 + 反馈网络 |

## mutations/

`*.case.json` 是自包含的验证用例：`design`（DesignIR JSON）、`symbols`
（最小 SymbolSpec 注册表）、可选 `placement`/`routed`/`labeled`，以及
`expect`：

```json
{"status": "pass|fail|partial", "rules": ["ERC-010"], "min": {"label_overlap": 1}}
```

正例必须报出指定规则，负例（`status: "pass"` 且 `rules: []`）必须保持干净。
`mutations.json` 在干净用例上注入 19 种已知缺陷（改 ref、双网引脚、线穿本体、
短路、断线、越页、坏 junction、缺 junction、零长线、斜线、越格、foreign pin、
器件重叠、未布线网络……），验证门必须把它们全部“杀死”（覆盖 DRC-001..014 全表）。

## 运行

```bash
python tools/schc_verify.py                 # 42+7 → 每张报告 + 汇总
python tools/schc_verify.py --mutation      # 正反例 + mutation 自证（要求 11/11 killed）
python tools/schc_verify.py --random 200    # 生成并校验 200 个合法 spec
python tools/schc_verify.py --golden        # 与 golden/report_baseline.json 比对
python tools/schc_verify.py --stage labeled # 全链：place → route → label → verify
```

验收口径：`49/49 loaded`（42 golden：34 电气 + 8 模板，7 synthetic 全电气）；
mutation `8/8 fixtures passed, 19/19 killed`；random `200/200 legal`；
golden `0 diff`。

## v3 一键运行

```bash
python tools/schc_gate.py                    # 全部 v2+v3 门（含视觉/确定性/性能/1000 语料）
python tools/schc_gate.py --fast             # 跳过视觉/确定性/性能/1000 四门
python -m schc.verify native --json test/out/schc-v3-gate/native.json
python -m schc.verify visual --update        # 重建视觉基线（评审后单独 commit）
python -m schc.verify random --update-manifest
```

`test/out/schc-v3-gate/` 保存每道门的 JSON 结果；失败项带图 id / 规则 id / 坐标。
