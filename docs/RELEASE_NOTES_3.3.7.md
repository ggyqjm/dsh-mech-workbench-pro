# 3.3.7 发布说明（2026-12-19）

本版本汇总性能与精度优化、合并后边界审计修复及独立 Python 内核文档。

## 性能与精度
- `ee:rectifier`：专用标量时域求解，默认 full 样例约 65–75×（7.14 s → 约 0.11 s），`steady_state_err` 7e-4 → 1.4e-14。
- `ee:osc555` / `ee:timer555`：事件驱动时域复核，热计算约 0.5 s → 0.2 ms；默认 `osc555` 误差 1.4811% → 0.0114%。
- `signal:fourier_transform`：零填充 FFT + 三次 Hermite 插值，约 16×；重建误差 8.0e-3 → 7.8e-6；异常自动回退旧算法。
- golden：5 条增量覆盖（rectifier 两条、fourier_transform、osc555、timer555），其余 540 条不变。

## 边界修复
- `ee:rectifier` ideal 统一使用并报告 `rd=0.002 Ω`。
- ideal / `v_diode=0` 的 PIV 复核改为带容差 `piv >= v_pk`，不再误红。
- `ee:osc555` / `ee:timer555` 拒绝 `v_oh <= v_ol` 的非法输出电平。

## 文档
- 新增 `docs/standalone-kernel.md`：脱离 DSH 的独立 Python 内核调用、`mw.py` 常驻 worker/目录缓存、性能与 v3.3.6 回退说明。
- 回归：`tran_cases` 11/11、`golden_check` 545 条 0 diff、独立部署冒烟 24 PASS / 0 FAIL / 3 SKIP。
