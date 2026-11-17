#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Z1-C：tectonic 引擎 / TeX 包缓存的按需修复（损坏或缺失时用）。

随包内容（v1.7 定案 A 方案，已入库，用户已批准 +72MB）：
  tools/bin/tectonic/tectonic.exe   ~50MB（sha256 见 EXPECTED_SHA256）
  tools/tex-cache/bundles/          ~22MB（tectonic 内容寻址包缓存）
  tools/tex-cache/formats/          永久 gitignore（机器相关，本地可重建）

用法（损坏/缺失时修复；日常不需要）：
  python tools/fetch_tectonic.py --check    # 体检：引擎/缓存现状（不改任何东西）
  python tools/fetch_tectonic.py --engine   # 下载引擎 → tools/bin/tectonic/（sha256 校验）
  python tools/fetch_tectonic.py --cache    # 联网灌缓存：探针图跑一次可联网编译
  python tools/fetch_tectonic.py --all      # 引擎 + 缓存

下载 URL 与期望哈希可用 $MECH_TECTONIC_URL / $MECH_TECTONIC_SHA256 覆盖
（上游换版本时改这两个，不用改代码）。
"""
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile

EXPECTED_SHA256 = "99ffcfdbf1ebf8bdda9e791942e3d06aedb12463fddc33f07de6f5211c8bf08d"
# DEFAULT_URL 与下载白名单在下半部分定义（与 cmd_engine 同处）

PROBE_TEX = (
    "\\documentclass[border=2pt]{standalone}\n"
    "\\usepackage[european]{circuitikz}\n"
    "\\begin{document}\n"
    "\\scalebox{1.0000}{%\n"
    "\\begin{circuitikz}[x=1cm,y=1cm]\n"
    "  \\ctikzset{bipoles/length=1cm}\n"
    "  \\draw (0,0) to[R, l=$R_{1}$, a=$1\\,\\mathrm{k\\Omega}$] (2,0);\n"
    "  \\draw (2,0) to[C, l=$C_{1}$, a=$10\\,\\mathrm{\\mu F}$] (2,-2);\n"
    "  \\draw (2,-2) -- (0,-2);\n"
    "  \\draw (0,-2) to[V] (0,0);\n"
    "\\end{circuitikz}}\n"
    "\\end{document}\n"
)


def plugin_root():
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def _write_bytes(dest_dir, stem, ext, data):
    """字节落盘（tempfile 承接 + os.replace 到位；Mimosa 审计口径）。"""
    fd, tmp = tempfile.mkstemp(suffix=ext, dir=dest_dir)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)
    final = os.path.abspath(os.path.join(dest_dir, stem + ext))
    os.replace(tmp, final)
    return final

def cmd_check():
    """体检：引擎 / 缓存现状（只读）。"""
    sys.path.insert(0, os.path.join(plugin_root(), "tools"))
    import tikz_toolchain as tt
    status = tt.toolchain_status()
    engine, cache = status["engine"], status["cache"]
    print("引擎：", engine)
    version = "（无法启动）"
    if engine["path"]:
        try:
            proc = subprocess.run([engine["path"], "--version"], capture_output=True,
                                  text=True, timeout=30, shell=False)
            version = (proc.stdout or proc.stderr or "").strip() or version
        except Exception as exc:
            version = "（无法启动：%s）" % exc
    print("  版本：", version)
    print("缓存：", {k: cache[k] for k in ("path", "has_bundles", "source")})
    ok = bool(engine["path"]) and bool(cache["has_bundles"]) and "0.17" in str(version)
    print("结论：", "OK" if ok else "缺失/异常——用 --engine / --cache 修复")
    return 0 if ok else 1


_ALLOWED_HOSTS = ("github.com", "objects.githubusercontent.com",
                  "release-assets.githubusercontent.com", "codeload.github.com",
                  "relay.fullyjustified.net")
DEFAULT_URL = ("https://github.com/tectonic-typesetting/tectonic/releases/download/"
               "tectonic%400.17.0/tectonic-0.17.0-x86_64-pc-windows-msvc.zip")


def _checked_url():
    """下载目标白名单校验（Mimosa SSRF 口径：env 可覆盖，但只许官方发行域）。"""
    from urllib.parse import urlsplit
    url = os.environ.get("MECH_TECTONIC_URL") or DEFAULT_URL
    host = (urlsplit(url).hostname or "").lower()
    if host not in _ALLOWED_HOSTS:
        raise SystemExit("拒绝下载：目标域 %r 不在白名单（%s）"
                         % (host, "、".join(_ALLOWED_HOSTS)))
    if urlsplit(url).scheme != "https":
        raise SystemExit("拒绝下载：只允许 https")
    return url


def cmd_engine():
    """下载 tectonic → tools/bin/tectonic/tectonic.exe（sha256 校验后落盘）。"""
    url = _checked_url()
    expected = (os.environ.get("MECH_TECTONIC_SHA256") or EXPECTED_SHA256).lower()
    print("下载：", url)
    try:
        with urllib.request.urlopen(url, timeout=300) as resp:
            blob = resp.read()
    except Exception as exc:
        print("失败：下载出错（%s）——可设 $MECH_TECTONIC_URL 换镜像" % exc)
        return 1
    with tempfile.TemporaryDirectory() as tmpdir:
        fd, zip_path = tempfile.mkstemp(suffix=".zip", dir=tmpdir)
        with os.fdopen(fd, "wb") as handle:
            handle.write(blob)
        with zipfile.ZipFile(zip_path) as archive:
            names = [n for n in archive.namelist() if n.endswith(("tectonic.exe", "tectonic"))]
            if not names:
                print("失败：压缩包里没有 tectonic 可执行文件（内容：%s）" % archive.namelist()[:5])
                return 1
            exe_bytes = archive.read(names[0])
    got = _sha256_bytes(exe_bytes)
    if got != expected:
        print("失败：sha256 不匹配（期望 %s，下载到 %s）——上游可能已换版，"
              "请核对 release 页并把期望哈希经 $MECH_TECTONIC_SHA256 显式传入" % (expected, got))
        return 1
    dest_dir = os.path.join(plugin_root(), "tools", "bin", "tectonic")
    os.makedirs(dest_dir, exist_ok=True)
    final = _write_bytes(dest_dir, "tectonic", ".exe", exe_bytes)
    print("已安装：", final)
    print("sha256：", got, "（校验通过）")
    return 0


def cmd_cache():
    """联网灌包缓存：探针图走一次可联网编译（TECTONIC_CACHE_DIR=仓内 tex-cache）。"""
    sys.path.insert(0, os.path.join(plugin_root(), "tools"))
    import tikz_toolchain as tt
    engine = tt.find_tectonic()
    if not engine["path"]:
        print("失败：引擎缺失——先跑 --engine")
        return 1
    cache_dir = os.path.join(plugin_root(), "tools", "tex-cache")
    os.makedirs(os.path.join(cache_dir, "bundles"), exist_ok=True)
    with tempfile.TemporaryDirectory() as tmpdir:
        tt._write_text_file(tmpdir, "probe", ".tex", PROBE_TEX)
        env = dict(os.environ, TECTONIC_CACHE_DIR=cache_dir)
        argv = [engine["path"], "-X", "compile", "probe.tex", "--outdir", tmpdir]
        proc = subprocess.run(argv, cwd=tmpdir, env=env, capture_output=True,
                              timeout=600, shell=False)
        pdf = os.path.join(tmpdir, "probe.pdf")
        log = ((proc.stdout or b"") + (proc.stderr or b"")).decode("utf-8", errors="replace")
        if not os.path.isfile(pdf):
            print("失败：编译未出 PDF：", log[-800:])
            return 1
    bundles = os.path.join(plugin_root(), "tools", "tex-cache", "bundles")
    n = sum(len(files) for _r, _d, files in os.walk(bundles))
    # v1.8.0：bundle 重灌 → PDF 产物缓存的键失效基底变了，整目录清空
    # （shutil.rmtree 固定路径；缓存是优化不是契约，清了只是下次慢一点）
    pdfcache = os.path.join(plugin_root(), "tools", "tex-cache", "pdfcache")
    if os.path.isdir(pdfcache):
        shutil.rmtree(pdfcache, ignore_errors=True)
        print("已清 PDF 产物缓存：tools/tex-cache/pdfcache/（bundle 指纹失效）")
    print("缓存灌好：bundles/ 现有 %d 个文件" % n)
    return 0 if n > 0 else 1


def main(argv):
    if "--check" in argv:
        return cmd_check()
    if "--engine" in argv:
        return cmd_engine()
    if "--cache" in argv:
        return cmd_cache()
    if "--all" in argv:
        rc = cmd_engine()
        return rc if rc else cmd_cache()
    print(__doc__)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
