# test/corpus — v2 验证语料

本目录是 Schematic Compiler v2 验证门的固定语料，由 `tools/schc_verify.py`
消费，不参与生产渲染。

```
test/corpus/
├── golden/       # 42 张 v1.7 金标准的结构基线（tools/schc_verify.py --update-golden 生成）
├── synthetic/    # 7 张手写合成 spec（SYN01..SYN07），与 42 张金标准合称 "42+7"
└── mutations/    # ERC/DRC/readability 正反例 + mutation 自证
```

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
