#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Z1-C：tectonic 引擎 / TeX 包缓存的按需修复（损坏或缺失时用）。

按需下载（自 v3.1.2 / 2026-12-06 起，为减小仓库体积 + 规避 AGPL 冲突，均不再入库）：
  tools/bin/tectonic/        三平台分派（win x64 / linux x64·arm64 / macOS x64·arm64），压缩包 sha256 校验
  tools/tex-cache/bundles/   tectonic 内容寻址包缓存（--cache 联网灌一次）
  .pylibs/pymupdf            PyPI 官方 wheel（AGPL-3.0），sha256 校验后解包

用法（首次运行或损坏时）：
  python tools/fetch_tectonic.py --check    # 体检：引擎/缓存现状（不改任何东西）
  python tools/fetch_tectonic.py --engine   # 下载 tectonic 引擎（按 sys.platform 分派）
  python tools/fetch_tectonic.py --pymupdf  # 下载 pymupdf（AGPL-3.0）到 .pylibs/
  python tools/fetch_tectonic.py --cache    # 联网灌 TeX 包缓存
  python tools/fetch_tectonic.py --all      # 引擎 + pymupdf + 缓存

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
                  "relay.fullyjustified.net", "files.pythonhosted.org", "pypi.org")

# P1-2（2026-12-06）：三平台分派。key = (sys.platform, machine 归一化)。
# 校验的是**下载到的压缩包** sha256（GitHub Releases API 的 digest，权威）。
_TECTONIC_BASE = ("https://github.com/tectonic-typesetting/tectonic/releases/download/"
                  "tectonic%400.17.0/")
_TECTONIC_ASSETS = {
    ("win32", "x86_64"): ("tectonic-0.17.0-x86_64-pc-windows-msvc.zip",
                          "f61ce51f0b0ade1015b7de7ef368541c5424e9756ecbd0d7af97d6d48030845f"),
    ("linux", "x86_64"): ("tectonic-0.17.0-x86_64-unknown-linux-musl.tar.gz",
                          "8533d07f9ccbd7a65824b9e0459041bca34af1eb33daba48f59215593753a3b7"),
    ("linux", "aarch64"): ("tectonic-0.17.0-aarch64-unknown-linux-musl.tar.gz",
                           "b10954a95404f3ab2328d2fa59a5ebab8e657f893fab096f98be8db7c0c979b8"),
    ("darwin", "x86_64"): ("tectonic-0.17.0-x86_64-apple-darwin.tar.gz",
                           "7c90ef5b6ddb1eb1937e4337add5237b79338e4b9676459fa91187d24d6cdf80"),
    ("darwin", "arm64"): ("tectonic-0.17.0-aarch64-apple-darwin.tar.gz",
                          "a3f1cac7c5678f01661a92212f58480ae3b0634115d880dbc59e2953ded45667"),
}


def _plat():
    """归一化 (sys.platform, machine) → 资产表 key。"""
    import platform as _p
    plat = sys.platform
    m = _p.machine().lower()
    if m in ("amd64", "x86_64"):
        m = "x86_64"
    elif m in ("arm64", "aarch64"):
        m = "aarch64" if plat.startswith("linux") else "arm64"
    return plat, m


def _checked_url(default):
    """下载目标白名单校验（Mimosa SSRF 口径：env 可覆盖，但只许官方发行域）。"""
    from urllib.parse import urlsplit
    url = os.environ.get("MECH_TECTONIC_URL") or default
    host = (urlsplit(url).hostname or "").lower()
    if host not in _ALLOWED_HOSTS:
        raise SystemExit("拒绝下载：目标域 %r 不在白名单（%s）"
                         % (host, "、".join(_ALLOWED_HOSTS)))
    if urlsplit(url).scheme != "https":
        raise SystemExit("拒绝下载：只允许 https")
    return url


def _extract_binary(archive_path, member_pred):
    """从 zip / tar.gz 里取出可执行文件字节。"""
    import tarfile
    if archive_path.endswith(".zip"):
        with zipfile.ZipFile(archive_path) as z:
            names = [n for n in z.namelist() if member_pred(n)]
            if not names:
                raise RuntimeError("压缩包里没有可执行文件（内容：%s）" % z.namelist()[:5])
            return z.read(names[0])
    with tarfile.open(archive_path, "r:gz") as t:
        members = [m for m in t.getmembers() if m.isfile() and member_pred(m.name)]
        if not members:
            raise RuntimeError("tar 包里没有可执行文件（内容：%s）"
                               % [m.name for m in t.getmembers()][:5])
        return t.extractfile(members[0]).read()


def cmd_engine():
    """按平台下载 tectonic → tools/bin/tectonic/（压缩包 sha256 校验后解出可执行文件）。"""
    key = _plat()
    asset = _TECTONIC_ASSETS.get(key)
    if asset is None:
        print("失败：当前平台 %r 无预置 tectonic 资产——请用系统包管理器安装 tectonic，"
              "或设 $MECH_TECTONIC 指向已有可执行文件（TikZ 通道会自动查找 PATH）。" % (key,))
        print("（支持矩阵：Windows x64 / Linux x64·arm64 / macOS x64·arm64）")
        return 1
    name, archive_sha = asset
    default_url = _TECTONIC_BASE + name
    url = _checked_url(default_url)
    expected = (os.environ.get("MECH_TECTONIC_SHA256") or archive_sha).lower()
    print("平台：", key, "资产：", name)
    print("下载：", url)
    try:
        with urllib.request.urlopen(url, timeout=600) as resp:
            blob = resp.read()
    except Exception as exc:
        print("失败：下载出错（%s）——可设 $MECH_TECTONIC_URL 换镜像" % exc)
        return 1
    got = _sha256_bytes(blob)
    if got != expected:
        print("失败：压缩包 sha256 不匹配（期望 %s，下载到 %s）——上游可能已换版，"
              "请核对 release 页并把期望哈希经 $MECH_TECTONIC_SHA256 显式传入" % (expected, got))
        return 1
    ext = ".zip" if name.endswith(".zip") else ".tar.gz"
    with tempfile.TemporaryDirectory() as tmpdir:
        arch_path = os.path.join(tmpdir, "tectonic" + ext)
        with open(arch_path, "wb") as handle:
            handle.write(blob)
        try:
            exe_bytes = _extract_binary(
                arch_path, lambda n: os.path.basename(n) in ("tectonic.exe", "tectonic"))
        except Exception as exc:
            print("失败：解包出错（%s）" % exc)
            return 1
    dest_dir = os.path.join(plugin_root(), "tools", "bin", "tectonic")
    os.makedirs(dest_dir, exist_ok=True)
    final = _write_bytes(dest_dir, "tectonic", ".exe" if sys.platform == "win32" else "",
                         exe_bytes)
    try:
        os.chmod(final, 0o755)
    except Exception:
        pass
    print("已安装：", final)
    print("压缩包 sha256：", got, "（校验通过）")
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


# ---------------------------------------------------------------------------
# P0-1：pymupdf 按需下载（AGPL-3.0，法律上不可随 MIT 包分发）
# wheel 取自官方 PyPI（files.pythonhosted.org），sha256 与 PyPI JSON 一致。
# ---------------------------------------------------------------------------
PYMUPDF_VERSION = "2.1"
_PYMUPDF_WHEELS = {
    ("win32", "x86_64"): (
        "https://files.pythonhosted.org/packages/9d/1a/"
        "397ef60ed67c5b99c8584d2f07c3970b0cd693283212a233b06737f7c859/"
        "pymupdf-2.1-cp311-abi3-win_amd64.whl",
        "e1122bbc3a1212396f0d70d19f78e084991b59ebdfc9d846c28ca8b509de01ad"),
    ("linux", "x86_64"): (
        "https://files.pythonhosted.org/packages/f4/dc/"
        "e244c162ab621a45bfe36e33fe432264ef7e40592f739474864df66a2dd8/"
        "pymupdf-2.1-cp311-abi3-manylinux_2_28_x86_64.whl",
        "a9efa2e9e5f469d3b5749199329739cfef1ff1d1846538ced4885c544eecbcd9"),
    ("linux", "aarch64"): (
        "https://files.pythonhosted.org/packages/10/f9/"
        "bf895749cbe37a881f4e3d6eb29b6112bedf366829f3709c94c1e3b6ac22/"
        "pymupdf-2.1-cp311-abi3-manylinux_2_28_aarch64.whl",
        "5a1a1fee36d5598013614e06eef25aaa68819d828f5401170dbcaf6f2714d1dd"),
    ("darwin", "arm64"): (
        "https://files.pythonhosted.org/packages/36/5c/"
        "e636dacbb4d3d39985e20904e3f13712c181e0e9bec6553953583a6723b1/"
        "pymupdf-2.1-cp311-abi3-macosx_11_0_arm64.whl",
        "1bb2284bde6067f05f83961ea678480060870dc966ad520bcf97da0b0eccf40c"),
}


def cmd_pymupdf():
    """按平台下载 pymupdf wheel → 解包到 .pylibs/（sha256 校验后落盘）。"""
    key = _plat()
    wheel = _PYMUPDF_WHEELS.get(key)
    if wheel is None:
        print("提示：当前平台 %r 无预置 pymupdf wheel（2.1 仅提供 win / linux / macOS-arm64）。" % (key,))
        print("PDF 光栅化校验将跳过，不影响核心功能。如需该能力请用系统 pip 安装 pymupdf"
              "（注意其为 AGPL-3.0）。")
        return 1
    default_url, sha = wheel
    url = _checked_url(default_url)
    print("平台：", key, "下载：", url)
    try:
        with urllib.request.urlopen(url, timeout=600) as resp:
            blob = resp.read()
    except Exception as exc:
        print("失败：下载出错（%s）" % exc)
        return 1
    got = _sha256_bytes(blob)
    if got != sha:
        print("失败：sha256 不匹配（期望 %s，下载到 %s）" % (sha, got))
        return 1
    target = os.path.join(plugin_root(), ".pylibs")
    os.makedirs(target, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmpdir:
        whl = os.path.join(tmpdir, "pymupdf.whl")
        with open(whl, "wb") as handle:
            handle.write(blob)
        with zipfile.ZipFile(whl) as z:
            z.extractall(target)
    print("已解包到：", target)
    print("sha256：", got, "（校验通过）")
    print("注意：pymupdf 为 AGPL-3.0，使用时须遵守其许可，或向 Artifex 购买商业许可。")
    return 0


def main(argv):
    if "--pymupdf" in argv:
        return cmd_pymupdf()
    if "--check" in argv:
        return cmd_check()
    if "--engine" in argv:
        return cmd_engine()
    if "--cache" in argv:
        return cmd_cache()
    if "--all" in argv:
        rc = cmd_engine()
        if rc:
            return rc
        rc = cmd_pymupdf()
        return rc if rc else cmd_cache()
    print(__doc__)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
