# 独立 Python 内核（不依赖 DSH）

本仓库 `scripts/*.py` 是确定性计算内核，本身不依赖 DeepSeek Harness（DSH）；`index.js`、`lib/*.js`
只是 DSH 的工具注册、参数 schema、图片附件和卡片外壳。没有 Node/DSH 时，可直接用 Python 调用内核，
或使用外部薄启动器 `mw.py` 获得常驻 worker、目录缓存和统一 CLI。

## 1. 目录与环境

推荐把只读仓库副本放在部署目录的 `vendor/dsh-mech-workbench-pro`，自己写的启动器放 `app/`，
优化的脚本副本放 `optimized/scripts/`（不要改 `vendor/` 源码）：

```text
<deployment-root>/
├── .venv/                         # python3 -m venv .venv
├── vendor/dsh-mech-workbench-pro/ # 只读基线，内含 scripts/ 与 .pylibs/
├── optimized/scripts/             # 可选：ee.py / signal.py 优化副本
├── app/mw.py                      # 薄启动器
├── app/mw_runtime/                # config / catalog / worker / worker_client
└── .run/、.cache/                 # worker socket 与目录缓存
```

- Python：3.10+，实测 3.12.11。
- pip 依赖：`numpy`、`pillow`、`matplotlib`；`sympy`、`mpmath`、`schemdraw` 已在仓库
  `.pylibs/` 中，**不要用 pip 安装或覆盖 sympy**。
- 无图形界面时固定 `MPLBACKEND=Agg`，并设置 `MPLCONFIGDIR` 到可写缓存目录。
- 启动器把 `.pylibs/` 加到子进程 `PYTHONPATH` 首位；普通算子不导入 sympy，表达式算子按需加载。
- 可选组件：`tectonic`（TikZ 渲染）、`pymupdf`（PDF 读取）、视觉模型 API（`vision.py`）。
  未安装/未配置时相应能力降级：原理图返回 matplotlib 兼容结果，PDF/视觉相关调用明确报不可用，
  计算内核与其余冒烟项不受影响。

## 2. 直接调用内核（不经过启动器）

```bash
python scripts/ee.py --list-ops
python scripts/ee.py --spec-json '{"op":"rectifier","type":"full","v_rms":12,"f_mains":50,"c":0.0022,"i_load":0.5}'
PYTHONPATH="$PWD/.pylibs" python scripts/signal.py --spec-json '{"op":"fourier_transform","expr":"exp(-t**2)","t_min":-12,"t_max":12,"w_max":24,"at":[0,1,2]}'
```

`--list-ops` 返回每个算子的 `op`、参数说明与 `example_spec`；计算脚本以 JSON 为契约，
stdout 只输出 JSON，`ok`、`checks`、`warnings`、退出码原样保留。

## 3. 薄启动器 `mw.py`

```bash
PY=/home/user/mech-workbench-standalone/.venv/bin/python
MW=/home/user/mech-workbench-standalone/app/mw.py

"$PY" "$MW" list --summary          # 15 个计算域、318 个 op
"$PY" "$MW" list --domain ee        # 查看 op、说明、example_spec
"$PY" "$MW" list --json > ops.json

"$PY" "$MW" run ee --spec '{"op":"mna","..."}'
"$PY" "$MW" run semi --spec-file spec.json
"$PY" "$MW" run figure --spec-file fig.json --timeout 300
```

- `--no-daemon`：跳过常驻 worker，直接起独立子进程；`--timeout` 必须为正有限数。
- `--spec-file -`：从 stdin 读取 UTF-8 JSON（容忍 BOM）。
- 环境变量：`MW_OPTIMIZED=0` 关闭优化副本；`MW_NO_DAEMON=1` 禁用 worker；
  启动器还会自动写入 `MW_RUNTIME_VERSION` 参与运行层指纹（源码或运行时变化时 worker/目录缓存自动失效）。
- 默认经 Unix socket `.run/worker.sock` 交给常驻 worker：按域懒加载模块、复用 import，
  失败/超时自动回退或清理；目录缓存 `.cache/catalog-v2.json` 绑定脚本与运行时指纹，源码变化自动失效。
- 出图直接调用 `figure.py`，原理图直接调用 `schematic.py`，不需要 `index.js` 的 `mech_*` 工具。

## 4. 优化副本（2026-12-19）

| 算子 | 改动 | 实测 |
|---|---|---|
| `ee:rectifier` | 固定拓扑单未知量梯形法 + 标量 Newton；导通邻域按 `rd*C` 局部细分（单步上限 1024、总预算 120 万并给 warning） | 默认 full 约 7.14 s → 0.11 s；`steady_state_err` 7e-4 → 1.4e-14 |
| `ee:osc555` / `ee:timer555` | 同一行为模型解析充放电事件；条件不满足时回退通用 `_tran_run` | 热计算约 0.5 s → 0.2 ms；默认 osc555 误差 1.4811% → 0.0114% |
| `signal:fourier_transform` | 零填充 FFT + 局部三次 Hermite 插值，9 点直接积分抽样核验（>2e-5 回退旧算法） | 683.8 ms → 41–43 ms；重建误差 8.0e-3 → 7.8e-6 |
| 运行层 | 常驻 worker、目录指纹缓存、原子写、PID/cwd 校验、有限 timeout 校验、自动 venv 切换 | 308 示例同 worker 回放 16.45 s → 2.52 s |

合并后边界审计修复（2026-12-19）：
- `ee:rectifier` 的 `diode_model:"ideal"` 统一使用并报告 `rd=0.002 Ω`（原报告 `1e-4 Ω` 与求解器不一致）。
- ideal / `v_diode=0` 整流 PIV 复核改为 `piv >= v_pk`（带 `1e-12` 容差），不再把 `piv == v_pk` 误判为失败。
- `ee:osc555` / `ee:timer555` 拒绝 `v_oh <= v_ol` 的反相输出电平，避免事件驱动给出看似正常的假振荡结果。

## 5. 验证与回退

```bash
# 独立部署冒烟（24 PASS / 0 FAIL / 3 SKIP）
"$PY" app/smoke_test.py

# 上游纯 Python 测试（在仓库目录）
PYTHONPATH="$PWD/.pylibs" python test/cases/tran_cases.py      # 11/11
PYTHONPATH="$PWD/.pylibs" python tools/golden_check.py         # 545 条 0 diff
```

- 运行时回退：`MW_OPTIMIZED=0` 或 `--no-daemon`。
- 上游回退点：tag `v3.3.6` → `aa87ed5fc52f6fb8c93686056b2da9f7f0988c98`；
  在独立副本中 `git checkout aa87ed5fc52f6fb8c93686056b2da9f7f0988c98` 即可，不要改写当前工作树历史。
- 已知限制：`timer555` 原 golden 种子（`ra=rb=1 Ω, c=1 F`）时域与解析式差约 11.3% 且原 `check=false`
  （行为模型 `ron=0.1 Ω` 不可忽略），本次未放宽阈值；极端窄脉冲触到步数预算时会有 `grid_warning`。
