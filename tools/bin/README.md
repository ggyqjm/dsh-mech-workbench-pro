# tools/bin —— 外部二进制（不入库）

## tectonic（TikZ 后端的 TeX 引擎）

电路图 `backend="tikz"` 需要它。**默认路径（matplotlib 自绘）不需要**，缺了只会
让 tikz 通道给出可读错误，不影响插件其它功能。

```bash
# 下载到本目录（约 50MB，单文件，无安装）
# https://github.com/tectonic-typesetting/tectonic/releases
#   -> tectonic-<ver>-x86_64-pc-windows-msvc.zip -> 解压出 tectonic.exe -> tools/bin/tectonic/
```

运行前必须设缓存目录，否则它写 %LOCALAPPDATA% 失败会直接 panic：

```bash
export TECTONIC_CACHE_DIR="<repo>/tools/tex-cache"   # 0.17 无 --cache-dir 参数
```

首次编译会从 `relay.fullyjustified.net` 按需取包（需要网络，之后走本地缓存）。
