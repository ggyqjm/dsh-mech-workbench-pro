# 强化工作汇报（REPORT）

> 2026-10-29，接手人：TRAE。任务来源：`00-任务书-给TRAE.md` + `01-课程能力清单与锚点.md`。
> 本文件按轮追加：做了什么 / 命令原文 / 输出尾部 / 未解决项。

---

## 轮次 0：能力自检 + B2 基线

- 跑命令 `echo DSH_OK` → `DSH_OK`；读 `package.json` version=1.0.0。
- 写探针 `_probe.txt` → 成功（已删）；git 用 `%TEMP%\mingit\cmd\git.exe`
  （PortableGit 对 `.git` 写入被系统拒绝，未改环境变量）。
- Python：`C:\Users\<you>\.dsh\cache\dsh-vision-toolkit\python\...\python.exe`
  （3.13.15 / numpy 2.4.6 / PIL 12.3.0 / matplotlib 3.11.2；sympy 1.14.0 由 `.pylibs` 引导）。
- 命令：`git -C . log --oneline -1` → `5fb0c9d 1.0.0 基线（外部交付）`，`git tag v1.0.0` 已打。
- 命令：`python test/run_all.py` → 共 22 项：通过 22、跳过 0、失败 0。
- 命令：`node tools/doctor.mjs` → 9/9。

## 轮次 1：M0 仪表三件套（B1/B2/B3）

- 新增 `tools/course_matrix.json`（14 门课，初始 162 条 probe，todo 用 `todo:true`）。
- 重写 `tools/coverage.mjs`：逐条写临时 spec → `$PY scripts/<内核>.py --spec` → 点号路径取值
  → 现场统计四件套 → E3 公式 → 14 行表；退出码 0/1/2。
- 新增 `tools/bogus_sweep.py`：遍历 5 个内核 `OPS`；修 `rf.py` 别名 `ms/snell` 白名单漏配。
- `test/run_all.py` 登记两条（coverage 传 `MECH_COVERAGE_PYTHON`）。
- 输出尾部：
  - `coverage.mjs` 首轮：平均 77.4、达标 1/14（分数低是预期）。
  - `bogus_sweep.py`：扫描 122 / 告警 122。
- 未解决：若干锚点与 `01` 冲突（mos_op / 微带 / Hann / 亚阈 / BPSK），下一轮按权威数据修正。

## 轮次 2：P0 通信原理 + 单片机

- 新内核 `scripts/comm.py`（7 op）与 `scripts/mcu.py`（8 op），各带 ≥2 条独立复核。
- 口径更正：BPSK 10 dB → **3.87e-6**（`01` 的 7.7e-6 漏了 0.5 系数）。
- 课程矩阵：通信 6 条既有 + 14 条新 + 3 张图；单片机 12 条真题 + 哨兵/边界。
- 输出尾部：
  - `coverage.mjs`：通信 94.8 OK、单片机 100 OK。
  - `bogus_sweep.py`：扫描 137 / 告警 137。

## 轮次 3：信号/DSP 5 op + 半导体系 11 op

- `signal.py`：sysresp / sys_interconnect / multirate / psd_welch / lms。
- `semi.py`：heterojunction / quantum_well / absorption / ft_fmax / breakdown / tempco /
  etch / cvd / cmp / thermal_budget / yield。
- 输出尾部：信号 100、DSP 100、半导体物理 100、器件 100、工艺 100（均 OK）。

## 轮次 4：电路/模电 6 op（ee.py）

- two_port / coupled / three_phase / regulator / power_amp / opamp_nonideal。
- 电路 100、模电 100（均 OK）。

## 轮次 5：射频/电磁 8 op（rf.py）

- yparams / mixer / phasenoise / stability / fresnel_multilayer / waveguide_mode /
  polarization / array_factor。
- 高频 100、电磁 100（均 OK）。微带锚点改用 `docs/使用手册` 的例（48.325 Ω）。

## 轮次 6：数字/模拟IC/数字IC 11 op（semi.py）+ 3 个出图预设

- fsm_minimize / gate_sim / counter / opamp_design / noise_breakdown / cmrr_psrr /
  output_swing / sta_multi / parasitic / power_breakdown / clock_tree。
- `presets.py`：constellation / eye / ber_curve；数字课 kmap/truth_table/timing 接通。
- 静态冒险：AB + A'C 的共识冗余项是 **BC**（`01` 的 AC 为笔误），gate_sim 已按正确式告警。

## 轮次 7：收尾（本次）

- 更新 CHANGELOG / HANDOFF / 本 REPORT / `docs/课程覆盖与强化路线.md`（完成版）。
- 最终验收命令与输出尾部：

```
python test/run_all.py
共 24 项：通过 24、跳过 0、失败 0

node tools/coverage.mjs
平均 99.8   达标 14/14

python tools/bogus_sweep.py
假键扫描：扫描 222 / 告警 222

node tools/doctor.mjs
结论：9 项全部通过（文件同步 21 个文件哈希一致）
```

## 轮次 8：安装到 DSH（使用者指令）

- `robocopy` 把交付目录同步到 `C:\Users\<you>\.dsh\bundles-src\dsh-mech-workbench`
  （排除 `.git`/`test/out`/`test/tmp`/`__pycache__`）。
- 安装副本自检：`doctor` 9/9；`verify_installed.mjs` 11/11；安装副本 `coverage.mjs`
  平均 100、14/14；安装副本 `comm.py`/`mcu.py` 冒烟通过（BPSK 3.87e-6、UART UBRR=103）。

## 未解决 / 风险

1. ~~doctor 文件同步~~ 已解决：bundle 快照已同步，doctor 9/9。
2. ~~微带 53.9707 Ω 锚点~~ 已解决（v1.6.2）：缺的是 **h**，不是 er。Hammerstad 厚度修正依赖
   `t/h`，`w/h=1.5` 固定时 h 越小 → `t/h` 越大 → 有效宽度加宽越多 → Z0 越低。取
   `w=0.381 mm`、**`h=0.254 mm`（10 mil）**、`er=4.5`、`t=35 µm` → **53.9791 Ω**，与 53.9707
   差 0.016%（相当于 h 差 1 µm，`dZ0/dh ≈ 8.7 Ω/mm`）。原记录只写了 `w/h=1.5`，按 h=1 mm
   归一才得 55.9989。旁证：仓库既有微带 probe（`tools/probes_v2/rf.json`）也取 `h=0.254 mm`。
3. **mos_op 2.5e-4 A 锚点**：平方律下对应 Vov=0.5（不是 `01` 写的 Vov=1）；probe 已注明。
4. **viz_figure 的 `out` 用相对路径 `test/tmp/...`**（避免硬编码 `C:\Users\`）；产物被
   `.gitignore` 忽略，不随包提交。
