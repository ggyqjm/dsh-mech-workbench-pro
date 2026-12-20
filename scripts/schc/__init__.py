"""Schematic Compiler v2 package."""
import os as _os
import sys as _sys
import sysconfig as _sysconfig


def _ensure_stdlib_signal():
    """避免 scripts/signal.py 遮蔽标准库 signal 导致 Python 3.13 导入失败。

    scripts/ 在 sys.path 前部时，标准库 multiprocessing.resource_tracker 等模块
    的 ``import signal`` 会命中同名内核脚本；它们随后访问 signal.SIGINT/SIGTERM
    会报 AttributeError。若当前 signal 不是标准库版本，这里显式从 stdlib 路径
    预加载一次并注册到 sys.modules，保证后续标准库与第三方库拿到正确模块。
    """
    existing = _sys.modules.get("signal")
    if existing is not None and hasattr(existing, "SIGINT"):
        return
    try:
        import importlib.util as _importlib_util
        stdlib = _sysconfig.get_paths().get("stdlib")
        candidate = _os.path.join(stdlib, "signal.py") if stdlib else ""
        if not candidate or not _os.path.isfile(candidate):
            return
        spec = _importlib_util.spec_from_file_location("_schc_stdlib_signal", candidate)
        if spec is None or spec.loader is None:
            return
        module = _importlib_util.module_from_spec(spec)
        _sys.modules["_schc_stdlib_signal"] = module
        spec.loader.exec_module(module)
        _sys.modules["signal"] = module
    except Exception:
        pass


_ensure_stdlib_signal()
del _ensure_stdlib_signal
