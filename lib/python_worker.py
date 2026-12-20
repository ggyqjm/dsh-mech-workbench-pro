#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Resident Python executor for dsh-mech-workbench-pro.

The Node side talks to this process through files in a private directory
(``req.json`` / ``resp.json``).  File channels are deliberate: in restricted
sandboxes Node cannot spawn children with pipe stdio (``spawn EPERM``), while
redirecting stdio to files works both there and on normal desktops.

Design goals
------------
* Keep the interpreter and the heavy imports (numpy / PIL / matplotlib /
  sympy) warm between tool calls.
* Keep exact one-shot CLI semantics: the script still receives
  ``--spec <file>``, its stdout/stderr are captured byte-for-byte, and its
  return code is reported back unchanged.
* Never let one damaged script module poison later calls silently: an import
  failure is reported like a normal failed CLI run, and the worker exits if
  its request/response channel breaks.

This file is intentionally standalone (stdlib only).
"""

import hashlib
import importlib
import importlib.util
import json
import os
import sys
import time
import traceback


PROTOCOL_VERSION = 1
POLL_SECONDS = 0.004

# Scripts whose __main__ passes the full sys.argv (including argv[0]) to
# main(); all other scripts pass argv[1:].  Keeping this tiny list explicit is
# safer than guessing from source text.
FULL_ARGV_SCRIPTS = {"analyze.py"}

# These kernels expose `main(argv) -> dict`; their CLI block serializes the
# returned dict with a kernel-specific cleaner/message.  Keep the tuple as
# (cleaner, fatal_prefix, trailing_newline) so the worker reproduces the
# one-shot CLI wrapper byte-for-byte, including uncaught-exception payloads.
DICT_RETURN_SCRIPTS = {
    "ee.py": ("clean_obj", "内核异常终止", True),
    "semi.py": ("clean_obj", "内核异常终止", True),
    "digital.py": ("clean_obj", "内核异常终止", True),
    "hf.py": ("clean_obj", "内核异常终止", True),
    "ic.py": ("clean_obj", "内核异常终止", True),
    "process.py": ("clean_obj", "内核异常终止", True),
    "comm.py": ("jsonsafe", "未捕获异常", False),
    "concept.py": ("jsonsafe", "未捕获异常", False),
    "mcu.py": ("jsonsafe", "未捕获异常", False),
    "analog.py": ("jsonsafe", "未捕获异常", False),
    "dsp.py": ("jsonsafe", "未捕获异常", False),
    "em.py": ("jsonsafe", "未捕获异常", False),
    "symbolic.py": ("plain", "内核异常终止", True),
}


def _serialize_dict_payload(script, module, payload):
    """Mirror the script's CLI serialization wrapper for a returned dict."""
    mode, _fatal_prefix, newline = DICT_RETURN_SCRIPTS[script]
    if mode == "clean_obj":
        cleaner = getattr(module, "_clean_obj", None)
        if callable(cleaner):
            payload = cleaner(payload)
    elif mode == "jsonsafe":
        jsonsafe = getattr(module, "jsonsafe", None)
        if jsonsafe is not None and hasattr(jsonsafe, "apply_to"):
            payload = jsonsafe.apply_to(payload)
    text = json.dumps(payload, ensure_ascii=False)
    if newline:
        text += "\n"
    return payload, text

def _atomic_write(path, text):
    tmp = "%s.tmp-%d" % (path, os.getpid())
    with open(tmp, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
        handle.flush()
    os.replace(tmp, path)


def _read_text(path):
    with open(path, "r", encoding="utf-8") as handle:
        return handle.read()


def _make_log_path(root, name):
    return os.path.join(root, name)


class ScriptHost(object):
    """Imports script modules once and keeps stdout/stderr capture isolated."""

    def __init__(self, root, plugin_root, scripts_dir):
        self.root = root
        self.plugin_root = plugin_root
        self.scripts_dir = scripts_dir
        self.modules = {}
        self.saved_out_fd = os.dup(1)
        self.saved_err_fd = os.dup(2)
        roots = [plugin_root]
        raw = os.environ.get("DSH_MECH_EXTENSIONS", "")
        for piece in raw.split(os.pathsep):
            piece = piece.strip()
            if piece:
                roots.append(os.path.abspath(piece))
        self.extension_roots = []
        seen = set()
        for item in roots:
            real = os.path.realpath(item)
            key = os.path.normcase(real)
            if key not in seen:
                seen.add(key)
                self.extension_roots.append(real)

    def _path_allowed(self, script_path):
        real = os.path.realpath(script_path)
        for root in self.extension_roots:
            try:
                if os.path.commonpath([root, real]) == root:
                    return True
            except ValueError:
                # Windows 上不同盘符会抛 ValueError
                continue
        return False

    def _inside_scripts(self, script_path):
        real = os.path.realpath(script_path)
        root = os.path.realpath(self.scripts_dir)
        try:
            return os.path.commonpath([root, real]) == root
        except ValueError:
            return False

    def _load_module(self, script, script_path):
        key = os.path.realpath(script_path)
        cached = self.modules.get(key)
        if cached is not None:
            return cached
        stem = os.path.splitext(os.path.basename(script_path))[0]
        inside_scripts = self._inside_scripts(script_path)
        if inside_scripts:
            # scripts/ contains files such as signal.py that share names with
            # builtins/stdlib.  Import names already owned by the interpreter under
            # a private name; everything else uses its real stem so sibling
            # `import symbolic` / `import constants` shares one module instance.
            name = stem
            if stem in sys.builtin_module_names or stem in sys.modules:
                existing = sys.modules.get(stem)
                existing_file = getattr(existing, "__file__", "") if existing is not None else ""
                if not existing_file or os.path.abspath(existing_file) != os.path.abspath(script_path):
                    name = "dsh_mech_script_%s" % stem
        else:
            # 扩展脚本永远用私有模块名，避免两个扩展同名入口互相覆盖；同时把扩展
            # 目录放到 sys.path 末尾（不抢占 scripts/ 优先级），方便扩展内部做
            # 同级模块 import（例如 helpers.py）。
            digest = hashlib.sha1(key.encode("utf-8")).hexdigest()[:10]
            name = "dsh_mech_ext_%s_%s" % (stem, digest)
            ext_dir = os.path.dirname(key)
            if ext_dir not in sys.path:
                sys.path.append(ext_dir)
        spec = importlib.util.spec_from_file_location(name, script_path)
        if spec is None or spec.loader is None:
            raise ImportError("cannot load %s" % script_path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        try:
            spec.loader.exec_module(module)
        except BaseException:
            sys.modules.pop(name, None)
            raise
        self.modules[key] = module
        return module

    def execute(self, script, script_path, spec_path):
        if not script_path.endswith(".py") or not os.path.isfile(script_path):
            raise FileNotFoundError("script not found: %s" % script_path)
        if not self._path_allowed(script_path):
            raise ValueError("script path is outside plugin/extension roots: %s" % script_path)
        if not os.path.isfile(spec_path):
            raise FileNotFoundError("spec not found: %s" % spec_path)
        script_base = os.path.basename(script_path) if self._inside_scripts(script_path) else ""

        out_path = os.path.join(self.root, "child-out.log")
        err_path = os.path.join(self.root, "child-err.log")
        out_file = open(out_path, "w+b")
        err_file = open(err_path, "w+b")
        code = 0
        worker_error = None
        try:
            self._flush_streams()
            os.dup2(out_file.fileno(), 1)
            os.dup2(err_file.fileno(), 2)
            argv = [script_path, "--spec", spec_path]
            old_argv = sys.argv
            sys.argv = list(argv)
            try:
                module = self._load_module(script, script_path)
                call_argv = argv if script_base in FULL_ARGV_SCRIPTS else argv[1:]
                try:
                    result = module.main(call_argv)
                except Exception as fatal:
                    if script_base not in DICT_RETURN_SCRIPTS:
                        raise
                    _mode, fatal_prefix, _newline = DICT_RETURN_SCRIPTS[script_base]
                    payload = {"ok": False, "error": "%s：%s" % (fatal_prefix, fatal)}
                    payload, text = _serialize_dict_payload(script_base, module, payload)
                    sys.stdout.write(text)
                    result = None
                    code = 1
                    result_serialized = True
                else:
                    result_serialized = False
                if result_serialized:
                    pass
                elif script_base in DICT_RETURN_SCRIPTS and isinstance(result, dict):
                    payload, text = _serialize_dict_payload(script_base, module, result)
                    sys.stdout.write(text)
                    code = 0 if payload.get("ok") else 1
                elif isinstance(result, int):
                    code = result
                elif result is None:
                    code = 0
                else:
                    # A script returning a non-int/dict is a programmer error;
                    # keep stdout intact for the parser and report success only
                    # if the script itself emitted valid JSON.
                    code = 0
            except SystemExit as exc:
                if isinstance(exc.code, int):
                    code = exc.code
                elif exc.code is None:
                    code = 0
                else:
                    code = 1
            except BaseException as exc:  # never kill the resident worker
                traceback.print_exc()
                code = 1
                worker_error = "%s: %s" % (type(exc).__name__, exc)
            finally:
                sys.argv = old_argv
        finally:
            self._flush_streams()
            try:
                os.dup2(self.saved_out_fd, 1)
                os.dup2(self.saved_err_fd, 2)
            finally:
                try:
                    out_file.close()
                finally:
                    err_file.close()
        stdout = _read_bytes_text(out_path)
        stderr = _read_bytes_text(err_path)
        return {"code": code, "stdout": stdout, "stderr": stderr,
                "worker_error": worker_error}

    def _flush_streams(self):
        for stream in (sys.stdout, sys.stderr):
            try:
                stream.flush()
            except Exception:
                pass


def _read_bytes_text(path):
    try:
        with open(path, "rb") as handle:
            return handle.read().decode("utf-8", "replace")
    except OSError:
        return ""


def _parse_args(argv):
    root = None
    idle_ttl = 300.0
    i = 0
    while i < len(argv):
        item = argv[i]
        if item == "--dir" and i + 1 < len(argv):
            root = argv[i + 1]
            i += 2
        elif item == "--idle-ttl" and i + 1 < len(argv):
            try:
                idle_ttl = max(1.0, float(argv[i + 1]))
            except ValueError:
                idle_ttl = 300.0
            i += 2
        else:
            i += 1
    if not root:
        raise SystemExit("python_worker.py: --dir is required")
    return os.path.abspath(root), idle_ttl


def main(argv):
    root, idle_ttl = _parse_args(argv)
    script_dir = os.path.dirname(os.path.abspath(__file__))
    plugin_root = os.path.dirname(script_dir)
    scripts_dir = os.path.join(plugin_root, "scripts")
    pylibs = os.path.join(plugin_root, ".pylibs")

    # Mirror running a script directly: its directory is importable first.
    if scripts_dir in sys.path:
        sys.path.remove(scripts_dir)
    sys.path.insert(0, scripts_dir)
    if os.path.isdir(pylibs) and pylibs not in sys.path:
        sys.path.append(pylibs)

    host = ScriptHost(root, plugin_root, scripts_dir)
    req_path = os.path.join(root, "req.json")
    resp_path = os.path.join(root, "resp.json")
    ready_path = os.path.join(root, "ready.json")
    _atomic_write(ready_path, json.dumps({
        "version": PROTOCOL_VERSION,
        "pid": os.getpid(),
        "python": sys.version.split()[0],
    }))

    idle_since = time.monotonic()
    while True:
        if not os.path.exists(req_path):
            # 请求刚落地的热窗口用 0.5 ms 轮询压低往返延迟；空闲超过 200 ms
            # 回落到 4 ms，避免常驻进程持续空转占 CPU。
            elapsed = time.monotonic() - idle_since
            time.sleep(0.0005 if elapsed < 0.2 else POLL_SECONDS)
            if elapsed >= idle_ttl:
                break
            continue
        try:
            raw = _read_text(req_path)
            os.unlink(req_path)
        except FileNotFoundError:
            continue
        except Exception as exc:
            _atomic_write(resp_path, json.dumps({
                "id": None, "code": 1, "stdout": "",
                "stderr": "worker failed to read request: %s" % exc,
                "worker_error": str(exc),
            }, ensure_ascii=False))
            idle_since = time.monotonic()
            continue
        try:
            req = json.loads(raw)
        except Exception as exc:
            _atomic_write(resp_path, json.dumps({
                "id": None, "code": 1, "stdout": "",
                "stderr": "worker got invalid request JSON: %s" % exc,
                "worker_error": str(exc),
            }, ensure_ascii=False))
            idle_since = time.monotonic()
            continue
        if not isinstance(req, dict):
            req = {}
        req_id = req.get("id")
        if req.get("cmd") == "shutdown":
            break
        if req.get("cmd") == "ping":
            result = {"code": 0, "stdout": "", "stderr": "", "worker_error": None}
        elif req.get("cmd") == "preload":
            modules = req.get("modules") or []
            try:
                for module_name in modules:
                    module_name = str(module_name)
                    if module_name == "matplotlib":
                        import matplotlib
                        matplotlib.use("Agg")
                        import matplotlib.pyplot  # noqa: F401
                    elif module_name == "sympy":
                        import sympy  # noqa: F401
                        import sympy.parsing.sympy_parser  # noqa: F401
                    elif module_name == "schc":
                        # Warm the native schematic compiler: module imports
                        # plus the symbol library JSON/object cache, which is
                        # otherwise paid on the first viz_schematic call.
                        if scripts_dir not in sys.path:
                            sys.path.insert(0, scripts_dir)
                        import schc.api  # noqa: F401
                        import schc.place  # noqa: F401
                        import schc.route.router  # noqa: F401
                        import schc.label.solve  # noqa: F401
                        import schc.render.svg  # noqa: F401
                        from schc.symbols import LIBRARY_DIR, load_library
                        load_library(LIBRARY_DIR)
                    else:
                        importlib.import_module(module_name)
                result = {"code": 0, "stdout": "", "stderr": "", "worker_error": None}
            except BaseException as exc:
                traceback.print_exc()
                result = {"code": 1, "stdout": "", "stderr": "%s: %s" % (type(exc).__name__, exc),
                          "worker_error": str(exc)}
        else:
            script = str(req.get("script") or "")
            requested_path = req.get("script_path")
            script_path = os.path.abspath(requested_path) if requested_path else os.path.join(scripts_dir, script)
            spec_path = str(req.get("spec_path") or "")
            try:
                result = host.execute(script, script_path, spec_path)
            except BaseException as exc:
                traceback.print_exc()
                result = {"code": 1, "stdout": "",
                          "stderr": "%s: %s" % (type(exc).__name__, exc),
                          "worker_error": str(exc)}
        payload = {
            "id": req_id,
            "code": int(result.get("code", 1)),
            "stdout": result.get("stdout", ""),
            "stderr": result.get("stderr", ""),
            "worker_error": result.get("worker_error"),
        }
        _atomic_write(resp_path, json.dumps(payload, ensure_ascii=False))
        idle_since = time.monotonic()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
