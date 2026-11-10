# tools/bin —— 随包二进制

## tectonic（TikZ 后端的 TeX 引擎，v1.7 起随包）

`tectonic/tectonic.exe`（0.17.0，≈50MB，单文件免安装）已随包入库——
电路图 `backend="circuitikz"` / `"auto"` 直接可用，不需要安装任何 TeX。

sha256：`99ffcfdbf1ebf8bdda9e791942e3d06aedb12463fddc33f07de6f5211c8bf08d`

损坏或缺失时修复：`python tools/fetch_tectonic.py --engine`（sha256 校验 + 落盘）。

TeX 包缓存在 `<repo>/tools/tex-cache/bundles/`（≈22MB，随包）；`formats/`
不入库（机器相关，首次 `-C` 编译时由 tectonic 本地重建）。缓存损坏修复：
`python tools/fetch_tectonic.py --cache`。体检一条命令：
`python tools/tex_probe.py --toolchain`（退出码 0=全绿 / 2=引擎段挂 / 3=缓存或编译段挂）。

运行时必须显式设缓存目录（`tools/tikz_toolchain.py` 已自动设
`TECTONIC_CACHE_DIR`；0.17 没有 `--cache-dir` 参数，不设会 panic）。
已知边界：tectonic 0.17 在部分机器上 rc=1 只是 fontconfig 报权限，PDF 已写出
即为成功（工具链按"PDF 落盘"判成功，不看退出码）。
