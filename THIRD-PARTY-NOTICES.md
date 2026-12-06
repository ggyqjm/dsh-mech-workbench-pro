# Third-Party Notices / 第三方组件许可

本仓库（`dsh-mech-workbench-pro`）自身源码以 **MIT** 许可发布（见 `LICENSE`）。
下面列出的第三方组件**各自遵循其原许可**，与本项目的 MIT 许可相互独立。
其中部分组件不随仓库分发，而是在首次运行时按需下载（见 `tools/fetch_tectonic.py`）。

| 组件 | 许可 | 用途 | 分发方式 | 许可全文 |
|------|------|------|----------|----------|
| **sympy** | BSD-3-Clause | 符号求解内核（`solve_math` 精确路径） | 随包（`.pylibs/`） | https://github.com/sympy/sympy/blob/master/LICENSE |
| **mpmath** | BSD-3-Clause | sympy 的任意精度数值后端 | 随包（`.pylibs/`） | https://github.com/mpmath/mpmath/blob/master/LICENSE |
| **schemdraw** | MIT | 旧版电路图后端（`backend="schemdraw"`） | 随包（`.pylibs/`） | https://github.com/cdelker/schemdraw/blob/main/LICENSE |
| **pymupdf** | **AGPL-3.0**（或 Artifex 商业许可） | TikZ 链把 PDF 转 PNG/SVG、PDF 光栅化校验 | **不随包，按需下载** | https://www.gnu.org/licenses/agpl-3.0.html · https://pymupdf.readthedocs.io/en/latest/about.html#license |
| **tectonic** | MIT | TikZ/LaTeX 排版引擎（高保真电路图） | **不随包，按需下载** | https://github.com/tectonic-typesetting/tectonic/blob/master/LICENSE |

## 为什么 pymupdf 与 tectonic 不随包分发

- **pymupdf 是 AGPL-3.0**：把一个 AGPL 二进制与 MIT 源码包一起分发，会要求整个组合遵循 AGPL，
  与「本项目源码用 MIT」冲突。因此 pymupdf 不再入库，改为首次需要时由
  `python tools/fetch_tectonic.py --pymupdf` 按需下载到 `.pylibs/`。
  下载得到的 pymupdf 仍受 AGPL-3.0 约束，使用者须自行遵守（含对外提供服务时的源码提供义务），
  或向 Artifex 购买商业许可。
- **tectonic 约 50 MB**：为控制仓库体积，同样改为按需下载（`--engine`）。

## 缺失时的行为

- 缺 pymupdf：涉及 PDF 光栅化校验的环节**跳过并如实报告**（`skipped`），不静默给错结论；
  TikZ 的 PDF→PNG/SVG 导出需要 pymupdf，缺失时该能力不可用并给出可读提示。
- 缺 tectonic：TikZ 通道返回 `tex_engine_missing`，提示改用 `backend:"mpl"`。

以上均不影响纯符号求解、力学/信号/通信/嵌入式计算与 matplotlib/Pillow 出图等核心功能。
