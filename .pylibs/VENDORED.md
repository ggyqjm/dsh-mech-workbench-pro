# `.pylibs` 规则（随包 vendored 依赖）

这个目录随插件包一起发布，`lib/python.js` 会把它**插到子进程 `sys.path` 的最前面**。
所以这里放什么、放什么版本，直接决定用户机器上能不能 `import` 到对的库。

## 铁律：只放纯 Python 包

纯 Python wheel（`py3-none-any.whl`）在 3.12 / 3.13 上行为一致，可以随包走。
**编译型 wheel（带 `.pyd` / `.so`）不许进这里**，除非在 `test/cases/pylibs_purity_cases.py`
的 `BINARY_ALLOW` 里登记并写明理由——因为 `.pylibs` 优先级高于解释器自带的
site-packages，一个 ABI 不匹配的同名包会把解释器自带的那个**整片遮蔽掉**。

### 2026-11-07 真实事故（这道门就是为它加的）

有人为了装 pymupdf，把 numpy 2.5.4（**cp313** wheel）解进了 `.pylibs`。后果链条：

1. 随包的 Python 3.12 运行时 `import numpy` → `No module named 'numpy._core._multiarray_umath'`；
2. `resolvePython('base'/'numpy'/'sympy')` 探测失败 → **永久拒绝**随包运行时；
3. 全部 Python 调用被**静默**改派到 `~/.dsh/cache/dsh-vision-toolkit/.../Scripts/python.exe`
   ——那是**别的插件**的 venv 缓存；
4. 功能看着一切正常（266 个 op 全过），但只要 vision-toolkit 升级/卸载/换机器，**全学科一起挂**。

同批还混进了 `onnxruntime`(47M)、`networkx`(18M)、`google`/`protobuf`/`flatbuffers`/
`psutil`/`tabulate`/`packaging`/`yaml`——仓库内引用数全部为 **0**。已全部删除，296 M → 169 M。

## 当前内容

| 包 | 体积 | 为什么在 |
|---|---|---|
| `sympy` + `mpmath` | 64 M | 通用符号求解内核（`solve_math`、`symbolic` op），纯 Python |
| `schemdraw` | 1.6 M | 旧版电路图后端（`backend="schemdraw"`），纯 Python |
| ~~`pymupdf` 2.1~~ | ~~104 M~~ | **自 v3.1.2（2026-12-06）起移出仓库**：它是 AGPL-3.0，不能与 MIT 包一起分发；且实测 wheel 是 `cp311-abi3-win_amd64`（ABI3，**3.11+ 均可用，包括 3.12**——旧文所谓"cp313-only、3.12 导入失败属预期"是错的）。现由 `python tools/fetch_tectonic.py --pymupdf` 按需下载到 `.pylibs/`（sha256 校验，见 THIRD-PARTY-NOTICES.md）。缺它时 PDF 光栅化校验跳过并如实报告 |

## 加新包的正确姿势

1. 优先找 `py3-none-any` 的 wheel；`python tools/vendor_pylibs.py --list <包名>` 只接受纯 Python。
2. 必须是编译型的，先问一句"能不能不进 `.pylibs`，改成运行时由 `resolvePython` 找带它的解释器"。
3. 非进不可：写进 `BINARY_ALLOW`（附理由）→ 跑 `python test/cases/pylibs_purity_cases.py` → 进 `run_all`。
4. 任何时候跑完 `test/run_all.py`，第 34 项「pylibs_purity_cases」变红就说明这条铁律被破了。