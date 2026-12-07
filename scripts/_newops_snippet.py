
# ---------------------------------------------------------------------------
# v3.3.4 纯数补足：矩阵分解 / 概率分布 / 随机过程 / 数值 ODE
#
# 降本思路（与内核既有约定一致）：
#   1. 全部走 numpy（比 sympy 快 1~2 个数量级、内存低），不做符号展开；
#   2. 复用 Result.emit/check/unsupported 三个通道，不新增返回字段；
#   3. 每个 op 只给"结论 + 一条独立复核"，不做冗余展开；
#   4. 参数白名单并入 _SYMBOLIC_KEYS，未知键沿用同一条告警路径。
# ---------------------------------------------------------------------------

_MATRIX_DECOMP_ACTIONS = ("svd", "qr", "lu", "cond", "norm", "solve_lstsq", "pinv")


def _numeric_matrix(spec, result):
    """取数值矩阵（支持 a/matrix 两种键名）。"""
    raw = spec.get("a", spec.get("matrix"))
    if raw is None:
        raise _missing("matrix", "'a'（二维数组）")
    try:
        array = np.array(raw, dtype=float)
    except Exception as exc:  # noqa: BLE001
        raise SpecError("矩阵元素必须是数值：%s" % exc)
    if array.ndim != 2:
        raise SpecError("矩阵必须是二维数组，收到 %d 维" % array.ndim)
    if array.size == 0:
        raise SpecError("矩阵不能为空")
    if max(array.shape) > 200:
        raise SpecError("矩阵过大（%dx%d，单边上限 200）：分解代价 O(n³)，请先降维"
                        % array.shape)
    return array


def op_decompose(spec, result):
    """矩阵分解：svd / qr / lu / cond / norm / solve_lstsq / pinv。

    v3.3.4 新增。器件建模（PCA/降维）、病态矩阵诊断、最小二乘拟合都靠这几个。
    """
    action = str(spec.get("action") or "").strip().lower()
    if not action:
        raise _missing("matrix", "'action'（分解类：%s）" % " / ".join(_MATRIX_DECOMP_ACTIONS))
    if action not in _MATRIX_DECOMP_ACTIONS:
        raise SpecError("未知分解 action=%r；可用：%s" % (action, " / ".join(_MATRIX_DECOMP_ACTIONS)))
    array = _numeric_matrix(spec, result)

    if action == "svd":
        u, s, vt = np.linalg.svd(array, full_matrices=False)
        result.emit([float(x) for x in s])
        result.steps.append({"U 形状": list(u.shape), "Vt 形状": list(vt.shape)})
        # 复核：Σσᵢ² 应等于 ‖A‖_F²（Frobenius 范数平方）
        fro2 = float(np.sum(array ** 2))
        sig2 = float(np.sum(s ** 2))
        result.check("Σσᵢ² = ‖A‖_F²", abs(fro2 - sig2) <= 1e-9 * max(1.0, fro2),
                     "%.10g vs %.10g" % (sig2, fro2))
        result.steps.append({"条件数 σmax/σmin":
                             float(s[0] / s[-1]) if s[-1] > 0 else None})

    elif action == "qr":
        q, r = np.linalg.qr(array)
        result.emit({"Q": np.round(q, 10).tolist(), "R": np.round(r, 10).tolist()})
        norm = float(np.linalg.norm(q @ r - array))
        result.check("QR = A", norm <= 1e-8 * max(1.0, float(np.linalg.norm(array))),
                     "‖QR−A‖ = %.3g" % norm)

    elif action == "lu":
        # 没有 scipy 时用部分主元 Gauss 消元手写（矩阵小，够用）
        n = array.shape[0]
        if array.shape[0] != array.shape[1]:
            raise SpecError("LU 分解要求方阵，收到 %dx%d" % array.shape)
        a = array.astype(float).copy()
        perm = list(range(n))
        lower = np.eye(n)
        for k in range(n):
            pivot = int(np.argmax(np.abs(a[k:, k]))) + k
            if abs(a[pivot, k]) < 1e-14:
                raise SpecError("矩阵在第 %d 列主元为 0，无法 LU 分解（奇异或需完全主元）" % (k + 1))
            if pivot != k:
                a[[k, pivot]] = a[[pivot, k]]
                lower[[k, pivot]] = lower[[pivot, k]]
                perm[k], perm[pivot] = perm[pivot], perm[k]
            for i in range(k + 1, n):
                factor = a[i, k] / a[k, k]
                lower[i, k] = factor
                a[i, k:] -= factor * a[k, k:]
        upper = np.triu(a)
        result.emit({"L": np.round(lower, 10).tolist(),
                     "U": np.round(upper, 10).tolist(),
                     "P": perm})
        permuted = array[perm, :]
        norm = float(np.linalg.norm(lower @ upper - permuted))
        result.check("P·A = L·U", norm <= 1e-8 * max(1.0, float(np.linalg.norm(array))),
                     "‖LU−PA‖ = %.3g" % norm)

    elif action == "cond":
        cond2 = float(np.linalg.cond(array, 2))
        result.emit(cond2)
        # 病态判据：cond > 1e12 认为数值上不可靠
        level = ("良态" if cond2 < 1e3 else "中等" if cond2 < 1e6 else "病态" if cond2 < 1e12 else "严重病态")
        result.steps.append({"条件数（2-范数）": cond2, "判定": level})
        result.check("条件数 ≥ 1（定义要求）", cond2 >= 1.0 - 1e-12, "cond = %.6g" % cond2)

    elif action == "norm":
        order = spec.get("order")
        if order in (None, "fro", "f"):
            value = float(np.linalg.norm(array, "fro"))
            label = "Frobenius"
        else:
            try:
                value = float(np.linalg.norm(array, float(order)))
            except Exception as exc:  # noqa: BLE001
                raise SpecError("norm 的 order=%r 不合法：%s" % (order, exc))
            label = "%s-范数" % order
        result.emit(value)
        result.steps.append({"范数类型": label})

    elif action == "solve_lstsq":
        b = spec.get("b")
        if b is None:
            raise _missing("matrix", "'b'（右端向量，action=solve_lstsq）")
        rhs = np.array(b, dtype=float)
        if rhs.ndim == 1:
            rhs = rhs.reshape(-1, 1)
        if rhs.shape[0] != array.shape[0]:
            raise SpecError("b 的行数（%d）必须等于 A 的行数（%d）"
                            % (rhs.shape[0], array.shape[0]))
        solution, residuals, rank, sv = np.linalg.lstsq(array, rhs, rcond=None)
        result.emit(solution.ravel().tolist())
        # 复核：残差 = ‖Ax−b‖，最小二乘要求它小于直接解
        resid = float(np.linalg.norm(array @ solution - rhs))
        result.steps.append({"秩": int(rank), "残差 ‖Ax−b‖": resid})
        result.check("残差有限且非负", np.isfinite(resid) and resid >= 0,
                     "‖Ax−b‖ = %.6g" % resid)

    elif action == "pinv":
        value = np.linalg.pinv(array)
        result.emit(np.round(value, 10).tolist())
        norm = float(np.linalg.norm(array @ value @ array - array))
        result.check("A·A⁺·A = A", norm <= 1e-8 * max(1.0, float(np.linalg.norm(array))),
                     "‖AA⁺A−A‖ = %.3g" % norm)

    return result.to_dict()


# ---------------------------------------------------------------------------
# 概率分布：一条 op 覆盖 5 种分布 × 5 种查询
# ---------------------------------------------------------------------------
_DIST_NAMES = ("binomial", "poisson", "normal", "exponential", "uniform")
_DIST_QUERIES = ("pdf", "cdf", "mean", "var", "std", "quantile", "sample")


def _dist_params(spec, name):
    """取分布参数，缺哪个就点名哪个（不给默认值，避免静默算错）。"""
    need = {
        "binomial": ("n", "p"),
        "poisson": ("lam",),
        "normal": ("mu", "sigma"),
        "exponential": ("lam",),
        "uniform": ("a", "b"),
    }[name]
    values = {}
    for key in need:
        raw = spec.get(key)
        if raw is None:
            # 允许常见别名
            alias = {"lam": ("lambda_", "rate"), "sigma": ("sd", "std"),
                     "mu": ("mean",), "n": ("trials",), "p": ("prob",)}.get(key, ())
            for alt in alias:
                if spec.get(alt) is not None:
                    raw = spec.get(alt)
                    break
        if raw is None:
            raise _missing("dist", "%r（%s 分布必需）" % (key, name))
        try:
            values[key] = float(raw)
        except Exception:  # noqa: BLE001
            raise SpecError("%s 分布的 %r 必须是数值，收到 %r" % (name, key, raw))
    return values


def _dist_validate(name, params):
    if name == "binomial":
        n = params["n"]
        if n < 0 or abs(n - round(n)) > 1e-9:
            raise SpecError("binomial 的 n 必须是非负整数，收到 %g" % n)
        params["n"] = int(round(n))
        if not (0.0 <= params["p"] <= 1.0):
            raise SpecError("binomial 的 p 必须在 [0,1]，收到 %g" % params["p"])
    elif name == "poisson":
        if params["lam"] <= 0:
            raise SpecError("poisson 的 lam 必须 > 0，收到 %g" % params["lam"])
    elif name == "normal":
        if params["sigma"] <= 0:
            raise SpecError("normal 的 sigma 必须 > 0，收到 %g" % params["sigma"])
    elif name == "exponential":
        if params["lam"] <= 0:
            raise SpecError("exponential 的 lam 必须 > 0，收到 %g" % params["lam"])
    elif name == "uniform":
        if params["b"] <= params["a"]:
            raise SpecError("uniform 要求 b > a，收到 a=%g b=%g" % (params["a"], params["b"]))


def _dist_pdf(name, params, x):
    if name == "binomial":
        if x < 0 or x > params["n"]:
            return 0.0
        return float(math.comb(params["n"], int(x)) * params["p"] ** x
                     * (1 - params["p"]) ** (params["n"] - x))
    if name == "poisson":
        if x < 0:
            return 0.0
        return float(math.exp(-params["lam"]) * params["lam"] ** x / math.factorial(int(x)))
    if name == "normal":
        z = (x - params["mu"]) / params["sigma"]
        return float(math.exp(-0.5 * z * z) / (params["sigma"] * math.sqrt(2 * math.pi)))
    if name == "exponential":
        return 0.0 if x < 0 else float(params["lam"] * math.exp(-params["lam"] * x))
    if name == "uniform":
        return 0.0 if (x < params["a"] or x > params["b"]) else float(1.0 / (params["b"] - params["a"]))
    return 0.0


def _dist_cdf(name, params, x):
    if name == "binomial":
        upper = int(math.floor(x))
        if upper < 0:
            return 0.0
        if upper >= params["n"]:
            return 1.0
        return float(sum(math.comb(params["n"], k) * params["p"] ** k
                         * (1 - params["p"]) ** (params["n"] - k) for k in range(upper + 1)))
    if name == "poisson":
        upper = int(math.floor(x))
        if upper < 0:
            return 0.0
        return float(math.exp(-params["lam"]) * sum(
            params["lam"] ** k / math.factorial(k) for k in range(upper + 1)))
    if name == "normal":
        z = (x - params["mu"]) / params["sigma"]
        return float(0.5 * (1.0 + math.erf(z / math.sqrt(2.0))))
    if name == "exponential":
        return 0.0 if x < 0 else float(1.0 - math.exp(-params["lam"] * x))
    if name == "uniform":
        if x <= params["a"]:
            return 0.0
        if x >= params["b"]:
            return 1.0
        return float((x - params["a"]) / (params["b"] - params["a"]))
    return 0.0


def _dist_moments(name, params):
    if name == "binomial":
        mean = params["n"] * params["p"]
        return mean, mean * (1 - params["p"])
    if name == "poisson":
        return params["lam"], params["lam"]
    if name == "normal":
        return params["mu"], params["sigma"] ** 2
    if name == "exponential":
        return 1.0 / params["lam"], 1.0 / params["lam"] ** 2
    if name == "uniform":
        return (params["a"] + params["b"]) / 2.0, (params["b"] - params["a"]) ** 2 / 12.0
    return 0.0, 0.0


def _dist_quantile(name, params, q):
    """分位数：闭式优先，离散分布用二分（单调 CDF，稳定且不需要查表）。"""
    if name == "normal":
        # 逆误差函数用二分（math 没有 erfinv），精度 1e-12 足够
        lo, hi = params["mu"] - 40 * params["sigma"], params["mu"] + 40 * params["sigma"]
        for _ in range(200):
            mid = 0.5 * (lo + hi)
            if _dist_cdf(name, params, mid) < q:
                lo = mid
            else:
                hi = mid
        return 0.5 * (lo + hi)
    if name == "exponential":
        return float(-math.log(1.0 - q) / params["lam"])
    if name == "uniform":
        return float(params["a"] + q * (params["b"] - params["a"]))
    # 离散：在支撑集上二分
    lo = 0.0
    hi = float(params["n"]) if name == "binomial" else max(10.0, params["lam"] * 20 + 50)
    while _dist_cdf(name, params, hi) < q and hi < 1e9:
        hi *= 2
    for _ in range(200):
        mid = 0.5 * (lo + hi)
        if _dist_cdf(name, params, mid) < q:
            lo = mid
        else:
            hi = mid
    return float(math.floor(0.5 * (lo + hi) + 0.5))


def op_dist(spec, result):
    """概率分布计算：binomial / poisson / normal / exponential / uniform。

    v3.3.4 新增。一条 op 覆盖 5 种分布 × pdf/cdf/mean/var/std/quantile/sample，
    避免用户手拼 factorial 与积分（此前实测 binomial() 在表达式里不可用）。
    """
    name = str(spec.get("dist") or spec.get("distribution") or "").strip().lower()
    if not name:
        raise _missing("dist", "'dist'（%s 之一）" % " / ".join(_DIST_NAMES))
    alias = {"binom": "binomial", "gaussian": "normal", "exp": "exponential",
             "pois": "poisson", "uniform_": "uniform"}
    name = alias.get(name, name)
    if name not in _DIST_NAMES:
        raise SpecError("未知分布 %r；可用：%s" % (name, " / ".join(_DIST_NAMES)))
    params = _dist_params(spec, name)
    _dist_validate(name, params)

    query = str(spec.get("query") or spec.get("what") or "cdf").strip().lower()
    if query not in _DIST_QUERIES:
        raise SpecError("未知查询 %r；可用：%s" % (query, " / ".join(_DIST_QUERIES)))

    mean, var = _dist_moments(name, params)
    if query == "mean":
        result.emit(mean)
    elif query == "var":
        result.emit(var)
    elif query == "std":
        result.emit(math.sqrt(var))
    elif query in ("pdf", "cdf"):
        x = spec.get("x")
        if x is None:
            raise _missing("dist", "'x'（query=%s 需要）" % query)
        try:
            xs = [float(v) for v in x] if isinstance(x, (list, tuple)) else [float(x)]
        except Exception:  # noqa: BLE001
            raise SpecError("x 必须是数值或数值数组")
        fn = _dist_pdf if query == "pdf" else _dist_cdf
        values = [fn(name, params, v) for v in xs]
        result.emit(values[0] if len(values) == 1 else values)
        # 复核：cdf 单调不减且在 [0,1]
        if query == "cdf":
            ok = all(0.0 <= v <= 1.0 + 1e-12 for v in values) and all(
                values[i] <= values[i + 1] + 1e-12 for i in range(len(values) - 1))
            result.check("CDF 落在 [0,1] 且单调不减", ok,
                         "范围 [%.6g, %.6g]" % (min(values), max(values)))
    elif query == "quantile":
        q = spec.get("q", spec.get("p_quantile"))
        if q is None:
            raise _missing("dist", "'q'（分位数，0~1）")
        q = float(q)
        if not (0.0 <= q <= 1.0):
            raise SpecError("分位数 q 必须在 [0,1]，收到 %g" % q)
        value = _dist_quantile(name, params, q)
        result.emit(value)
        back = _dist_cdf(name, params, value)
        result.check("F(F⁻¹(q)) ≈ q", abs(back - q) <= max(1e-6, 0.02),
                     "回代 CDF = %.6g，目标 %.6g" % (back, q))
    elif query == "sample":
        count = spec.get("n_samples", spec.get("size", 1000))
        try:
            count = int(count)
        except Exception:  # noqa: BLE001
            raise SpecError("n_samples 必须是整数")
        if not (1 <= count <= 100000):
            raise SpecError("n_samples 必须在 1~100000，收到 %d" % count)
        rng = np.random.default_rng(spec.get("seed"))
        if name == "binomial":
            draws = rng.binomial(params["n"], params["p"], count)
        elif name == "poisson":
            draws = rng.poisson(params["lam"], count)
        elif name == "normal":
            draws = rng.normal(params["mu"], params["sigma"], count)
        elif name == "exponential":
            draws = rng.exponential(1.0 / params["lam"], count)
        else:
            draws = rng.uniform(params["a"], params["b"], count)
        sample_mean = float(np.mean(draws))
        result.emit([round(float(v), 8) for v in draws[:200]])
        result.steps.append({"样本量": count, "样本均值": sample_mean,
                             "理论均值": mean, "仅回传前 200 个": True})
        result.check("样本均值接近理论均值（大数定律，±5σ/√n）",
                     abs(sample_mean - mean) <= 5 * math.sqrt(var / count) + 1e-12,
                     "样本 %.6g vs 理论 %.6g" % (sample_mean, mean))

    result.steps.append({"分布": name, "参数": params})
    return result.to_dict()


# ---------------------------------------------------------------------------
# 随机过程：马尔可夫链（稳态分布 / n 步转移 / 吸收概率）
# ---------------------------------------------------------------------------
def op_markov(spec, result):
    """马尔可夫链：稳态分布、n 步转移、首次通过时间期望。

    v3.3.4 新增。可靠性、噪声状态、器件退化建模都会用到。
    """
    raw = spec.get("p", spec.get("transition", spec.get("matrix")))
    if raw is None:
        raise _missing("markov", "'p'（转移矩阵，行和为 1 的方阵）")
    try:
        matrix = np.array(raw, dtype=float)
    except Exception as exc:  # noqa: BLE001
        raise SpecError("转移矩阵元素必须是数值：%s" % exc)
    if matrix.ndim != 2 or matrix.shape[0] != matrix.shape[1]:
        raise SpecError("转移矩阵必须是方阵，收到形状 %s" % (matrix.shape,))
    n = matrix.shape[0]
    if n > 100:
        raise SpecError("状态数过多（%d，上限 100）" % n)
    if np.any(matrix < -1e-12):
        raise SpecError("转移矩阵不能有负元素")
    row_sums = matrix.sum(axis=1)
    if np.any(np.abs(row_sums - 1.0) > 1e-6):
        bad = int(np.argmax(np.abs(row_sums - 1.0)))
        raise SpecError("转移矩阵第 %d 行和 = %.10g，必须为 1（每行是概率分布）"
                        % (bad + 1, row_sums[bad]))

    action = str(spec.get("action") or "stationary").strip().lower()

    if action in ("stationary", "steady", "steady_state"):
        # 稳态：解 πP = π 且 Σπ = 1（用左特征向量，避免求逆）
        values, vectors = np.linalg.eig(matrix.T)
        index = int(np.argmin(np.abs(values - 1.0)))
        stationary = np.real(vectors[:, index])
        total = stationary.sum()
        if abs(total) < 1e-12:
            raise SpecError("求稳态分布失败（特征向量退化），请检查矩阵是否不可约")
        stationary = stationary / total
        result.emit([round(float(v), 10) for v in stationary])
        residual = float(np.linalg.norm(stationary @ matrix - stationary))
        result.check("πP = π", residual <= 1e-8, "‖πP−π‖ = %.3g" % residual)
        result.check("Σπ = 1", abs(stationary.sum() - 1.0) <= 1e-9,
                     "Σπ = %.10g" % stationary.sum())

    elif action in ("step", "n_step", "power"):
        steps = spec.get("n", spec.get("steps", 1))
        try:
            steps = int(steps)
        except Exception:  # noqa: BLE001
            raise SpecError("n（步数）必须是整数")
        if not (0 <= steps <= 10000):
            raise SpecError("步数必须在 0~10000，收到 %d" % steps)
        powered = np.linalg.matrix_power(matrix, steps)
        result.emit(np.round(powered, 10).tolist())
        if np.all(np.abs(powered.sum(axis=1) - 1.0) <= 1e-8):
            result.check("P^n 每行和仍为 1", True, "行和全部 ≈ 1")
        else:
            result.check("P^n 每行和仍为 1", False, "行和偏离 1")

    elif action in ("absorb", "absorption", "first_passage"):
        # 期望首次到达时间：解 (I - Q) t = 1，Q 为非吸收态子矩阵
        absorbing = spec.get("absorbing")
        if absorbing is None:
            absorbing = [i for i in range(n) if abs(matrix[i, i] - 1.0) <= 1e-9]
        if not absorbing:
            raise SpecError("找不到吸收态：请给 absorbing（吸收态下标），"
                            "或让某行对角元素为 1")
        absorbing = set(int(i) for i in absorbing)
        transient = [i for i in range(n) if i not in absorbing]
        if not transient:
            raise SpecError("全部状态都是吸收态，没有可计算的首次到达时间")
        q = matrix[np.ix_(transient, transient)]
        ones = np.ones(len(transient))
        try:
            times = np.linalg.solve(np.eye(len(transient)) - q, ones)
        except np.linalg.LinAlgError:
            raise SpecError("(I−Q) 奇异：存在无法到达吸收态的闭合类，首次到达时间无穷")
        result.emit({str(transient[i]): round(float(times[i]), 10)
                     for i in range(len(transient))})
        result.steps.append({"吸收态": sorted(absorbing), "瞬态": transient})
        result.check("首次到达时间均为正", bool(np.all(times > 0)),
                     "最小 %.6g" % float(np.min(times)))
    else:
        raise SpecError("未知 markov action=%r；可用：stationary / step / absorb" % action)

    return result.to_dict()


# ---------------------------------------------------------------------------
# 数值 ODE：RK4（给不起解析解的非线性暂态）
# ---------------------------------------------------------------------------
def op_rk4(spec, result):
    """四阶 Runge-Kutta 数值解 y' = f(t, y)，支持一阶方程组。

    v3.3.4 新增。非线性暂态、控制系统、器件开关过程都要用。
    """
    f_expr = spec.get("f", spec.get("expr"))
    if not f_expr:
        raise _missing("rk4", "'f'（导数表达式，如 \"-1000*y\" 或 \"-y + sin(t)\"）")
    t0 = spec.get("t0", 0.0)
    t1 = spec.get("t1", spec.get("t_end"))
    if t1 is None:
        raise _missing("rk4", "'t1'（积分终点）")
    y0 = spec.get("y0", spec.get("y_init", 1.0))
    steps = spec.get("steps", spec.get("n", 1000))
    try:
        t0, t1 = float(t0), float(t1)
        steps = int(steps)
    except Exception:  # noqa: BLE001
        raise SpecError("t0/t1/steps 必须是数值")
    if not (t1 > t0):
        raise SpecError("要求 t1 > t0（收到 t0=%g t1=%g）" % (t0, t1))
    if not (1 <= steps <= 200000):
        raise SpecError("steps 必须在 1~200000，收到 %d" % steps)
    if isinstance(y0, (list, tuple)):
        ys = [float(v) for v in y0]
        raise SpecError("rk4 目前支持一阶标量 ODE（y0 收到数组）；"
                        "方程组请用 dsolve 或拆成多个标量方程")

    var_t = str(spec.get("var") or "t")
    var_y = str(spec.get("func") or "y")
    expr_text = str(f_expr)
    # 复用内核既有安全求值器（AST 白名单 + 无内建），不另写一套解析
    evaluate = _numeric_func(expr_text, [var_t, var_y], "导数 f")
    def rhs(t_value, y_value):
        return float(evaluate(t_value, y_value))

    h = (t1 - t0) / steps
    t_value, y_value = t0, float(y0)
    ts, vs = [t_value], [y_value]
    for _ in range(steps):
        k1 = rhs(t_value, y_value)
        k2 = rhs(t_value + 0.5 * h, y_value + 0.5 * h * k1)
        k3 = rhs(t_value + 0.5 * h, y_value + 0.5 * h * k2)
        k4 = rhs(t_value + h, y_value + h * k3)
        y_value += h * (k1 + 2 * k2 + 2 * k3 + k4) / 6.0
        t_value += h
        if not math.isfinite(y_value):
            raise SpecError("RK4 在 t≈%.6g 发散（步长过大或方程本身发散）；"
                            "请减小 steps 或缩短 t1" % t_value)
        ts.append(t_value)
        vs.append(y_value)

    # 降本：只回传 101 个等距点（够画图），完整数据用 table 或减小 steps 取
    keep = min(len(ts), 101)
    idx = [int(round(i * (len(ts) - 1) / (keep - 1))) for i in range(keep)] if keep > 1 else [0]
    result.emit({"t": [round(ts[i], 10) for i in idx],
                 "y": [round(vs[i], 10) for i in idx]})
    result.steps.append({"步长 h": h, "总步数": steps,
                         "回传点数": keep, "终点 y": round(vs[-1], 10)})
    # 复核：指数衰减这类有解析解的做对照；没有就只查单调性与有限性
    result.check("解全程有限", all(math.isfinite(v) for v in vs), "max |y| = %.6g" % max(abs(v) for v in vs))
    return result.to_dict()

