#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""画图内核扩展注册层（extension API v1）。

`figure.py` 与 `schematic.py` 共享同一个发现器：扫描插件 `extensions/` 下以及
环境变量 `DSH_MECH_EXTENSIONS`（os.pathsep 分隔）指向的目录里的 manifest，
把 `kind=drawing` 的入口模块加载并调用其 `register(api)`。

扩展作者可注册三类能力，全部无需修改核心路由：
  * api.add_preset(name, expand_fn, consumed_keys=())
      —— 往 `viz_figure` 增加声明式 preset；
  * api.add_series(kind, matplotlib=fn, pillow=fn, extent=fn)
      —— 往 `viz_figure` 增加新的 series.kind（可只实现 matplotlib）；
  * api.add_engine(engine_id, renderer, aliases=())
      —— 往 `viz_schematic` 增加新的画图引擎（spec.engine="<id>"）。

扩展加载失败只记录在 `diagnostics()` 中，绝不拖垮内置渲染路径。
"""

import importlib.util
import json
import os
import re
import sys

SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
PLUGIN_ROOT = os.path.dirname(SCRIPTS_DIR)
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)

try:
    import presets as _presets
except Exception:  # pragma: no cover - 极端缺文件时退化为无内置 preset
    _presets = None

EXTENSION_SCHEMA = "dsh-mech.extension/v1"
EXTENSION_ENV = "DSH_MECH_EXTENSIONS"

_PRESET_RE = re.compile(r"^[a-z][a-z0-9_]{1,63}$")
_SERIES_RE = re.compile(r"^[a-z][a-z0-9_]{1,63}$")
_ENGINE_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{1,63}$")
_RESERVED_ENGINES = {
    "schc", "v3", "schc-native", "v2-schc", "schc-compat", "schc-v1", "compat",
}

# 与 scripts/figure.py 的内置列表保持一致；figure 加载时会用真实常量覆盖。
# 先在注册表里放一份，保证 schematic 先加载扩展时也能拒绝占用内置 kind 的扩展。
_DEFAULT_BUILTIN_SERIES = (
    "line", "step", "scatter", "area", "bar", "errorbar", "quiver",
    "hist", "stem", "barh", "stacked_bar", "pie", "box", "table", "graph",
    "contour", "heatmap", "surface3d", "function", "parametric",
    "polygon", "circle", "ellipse", "arrow", "vline", "hline", "text", "annotate",
    "inset",
)
_DEFAULT_BUILTIN_PILLOW = (
    "line", "step", "scatter", "area", "bar", "function", "parametric",
    "hist", "stem", "barh", "stacked_bar", "pie", "box", "table", "graph",
    "polygon", "circle", "ellipse", "vline", "hline", "text", "annotate", "arrow",
)


class SeriesContext(object):
    """传给扩展 series 渲染器的上下文。

    matplotlib 后端常用字段：
      backend="matplotlib", ax, fig, series, panel, skind, color, label,
      alpha, lw, helpers
    Pillow 后端常用字段：
      backend="pillow", img, draw, series, panel, skind, color, label,
      width_px, scale, px(x), py(y), xlim, ylim, box, helpers
    """

    def __init__(self, backend, unsupported=None, **kwargs):
        self.backend = backend
        self._unsupported = unsupported if isinstance(unsupported, list) else []
        self.helpers = kwargs.pop("helpers", {}) or {}
        for key, value in kwargs.items():
            setattr(self, key, value)

    def report_unsupported(self, message):
        """Pillow 等降级后端报告无法表达的系列特征；会进入响应 warnings。"""
        self._unsupported.append(str(message))


class DrawingExtensionAPI(object):
    """暴露给扩展入口 `register(api)` 的窄接口。"""

    def __init__(self, registry, descriptor):
        self._registry = registry
        self.descriptor = descriptor
        self.extension_id = descriptor["id"]

    def add_preset(self, name, expand_fn, consumed_keys=()):
        self._registry._add_extension_preset(self.extension_id, name, expand_fn, consumed_keys)

    def add_series(self, kind, matplotlib=None, pillow=None, extent=None):
        self._registry._add_extension_series(
            self.extension_id, kind, matplotlib=matplotlib, pillow=pillow, extent=extent)

    def add_engine(self, engine_id, renderer, aliases=()):
        self._registry._add_extension_engine(self.extension_id, engine_id, renderer, aliases)


class DrawingRegistry(object):
    def __init__(self):
        self.builtin_series = _DEFAULT_BUILTIN_SERIES
        self.builtin_pillow = _DEFAULT_BUILTIN_PILLOW
        self.extension_presets = {}
        self.extension_preset_meta = {}
        self.extension_series = {}
        self.extension_engines = {}
        self.extensions = []
        self._diagnostics = []
        self._loaded = False
        if _presets is not None:
            self.builtin_preset_names = tuple(getattr(_presets, "PRESET_NAMES", ()) or ())
            self.builtin_presets = getattr(_presets, "PRESETS", {}) or {}
        else:
            self.builtin_preset_names = ()
            self.builtin_presets = {}

    # ------------------------------------------------------------------ 发现
    def set_builtin_series(self, series_kinds, pillow_kinds):
        self.builtin_series = tuple(series_kinds or ())
        self.builtin_pillow = tuple(pillow_kinds or ())

    def diagnostics(self):
        return list(self._diagnostics)

    def ensure_loaded(self):
        if self._loaded:
            return
        self._loaded = True
        candidates = []
        seen = set()

        def scan(root):
            if not root or not os.path.isdir(root):
                return
            single = os.path.join(root, "extension.json")
            if os.path.isfile(single):
                paths = [(root, single)]
            else:
                try:
                    names = sorted(os.listdir(root))
                except OSError:
                    return
                paths = []
                for name in names:
                    if name.startswith(".") or name.startswith("_"):
                        continue
                    folder = os.path.join(root, name)
                    manifest = os.path.join(folder, "extension.json")
                    if os.path.isdir(folder) and os.path.isfile(manifest):
                        paths.append((folder, manifest))
            for folder, manifest in paths:
                key = os.path.normcase(os.path.realpath(manifest))
                if key in seen:
                    continue
                seen.add(key)
                candidates.append((folder, manifest))

        scan(os.path.join(PLUGIN_ROOT, "extensions"))
        raw = os.environ.get(EXTENSION_ENV, "")
        for piece in raw.split(os.pathsep):
            piece = piece.strip()
            if piece:
                scan(os.path.abspath(piece))

        loaded_ids = set()
        for folder, manifest in candidates:
            descriptor = self._parse_manifest(folder, manifest)
            if descriptor is None:
                continue
            if descriptor["id"] in loaded_ids:
                self._diagnostics.append("%s：drawing id=%s 重复，已跳过" % (manifest, descriptor["id"]))
                continue
            loaded_ids.add(descriptor["id"])
            self._load_extension(descriptor)

    def _parse_manifest(self, folder, manifest):
        try:
            with open(manifest, "r", encoding="utf-8-sig") as handle:
                raw = json.load(handle)
        except Exception as exc:
            self._diagnostics.append("%s：JSON 解析失败：%s" % (manifest, exc))
            return None
        if not isinstance(raw, dict):
            self._diagnostics.append("%s：顶层必须是对象" % manifest)
            return None
        if raw.get("schema") != EXTENSION_SCHEMA:
            self._diagnostics.append("%s：schema 必须是 %s" % (manifest, EXTENSION_SCHEMA))
            return None
        if raw.get("kind") != "drawing":
            return None
        ext_id = str(raw.get("id") or "").strip()
        if not re.match(r"^[a-z0-9][a-z0-9_.-]{1,63}$", ext_id):
            self._diagnostics.append("%s：id 非法" % manifest)
            return None
        entry_rel = str(raw.get("entry") or "").strip()
        if not entry_rel.endswith(".py") or os.path.isabs(entry_rel):
            self._diagnostics.append("%s：entry 必须是相对 .py 路径" % manifest)
            return None
        entry = os.path.realpath(os.path.join(folder, entry_rel))
        root_real = os.path.realpath(folder)
        try:
            inside = os.path.commonpath([root_real, entry]) == root_real and entry != root_real
        except ValueError:
            inside = False
        if not inside:
            self._diagnostics.append("%s：entry 不允许跳出扩展目录" % manifest)
            return None
        if not os.path.isfile(entry):
            self._diagnostics.append("%s：entry 文件不存在：%s" % (manifest, entry_rel))
            return None
        if raw.get("cache", "none") != "none":
            self._diagnostics.append("%s：drawing 扩展必须 cache=none，已按 none 处理" % manifest)
        return {
            "id": ext_id,
            "title": str(raw.get("title") or ext_id),
            "entry": entry,
            "root": root_real,
            "manifest": manifest,
        }

    def _load_extension(self, descriptor):
        ext_id = descriptor["id"]
        module_name = "dsh_mech_drawing_%s" % re.sub(r"[^0-9a-zA-Z_]", "_", ext_id)
        if descriptor["root"] not in sys.path:
            sys.path.append(descriptor["root"])
        try:
            spec = importlib.util.spec_from_file_location(module_name, descriptor["entry"])
            if spec is None or spec.loader is None:
                raise ImportError("无法创建模块 spec")
            module = importlib.util.module_from_spec(spec)
            sys.modules[module_name] = module
            spec.loader.exec_module(module)
            register = getattr(module, "register", None)
            if not callable(register):
                raise AttributeError("画图扩展入口必须定义 register(api)")
            api = DrawingExtensionAPI(self, descriptor)
            register(api)
            self.extensions.append(descriptor)
        except Exception as exc:  # 扩展错误隔离，绝不拖垮内置渲染
            sys.modules.pop(module_name, None)
            self._diagnostics.append("%s：加载失败：%s: %s" % (descriptor["manifest"], type(exc).__name__, exc))

    # -------------------------------------------------------- 注册校验 / 查询
    def _add_extension_preset(self, ext_id, name, expand_fn, consumed_keys):
        name = str(name or "").strip()
        if not _PRESET_RE.match(name):
            raise ValueError("preset 名非法：%r" % name)
        if name in self.builtin_presets or name in self.extension_presets:
            raise ValueError("preset 名冲突：%s" % name)
        if not callable(expand_fn):
            raise TypeError("preset %s 的 expand_fn 必须可调用" % name)
        if not isinstance(consumed_keys, (list, tuple, set)):
            raise TypeError("consumed_keys 必须是字符串序列")
        keys = tuple(str(item) for item in consumed_keys)
        self.extension_presets[name] = expand_fn
        self.extension_preset_meta[name] = keys

    def _add_extension_series(self, ext_id, kind, matplotlib=None, pillow=None, extent=None):
        kind = str(kind or "").strip()
        if not _SERIES_RE.match(kind):
            raise ValueError("series kind 非法：%r" % kind)
        if kind in self.builtin_series or kind in self.extension_series:
            raise ValueError("series kind 冲突：%s" % kind)
        if matplotlib is not None and not callable(matplotlib):
            raise TypeError("series %s 的 matplotlib 必须是函数" % kind)
        if pillow is not None and not callable(pillow):
            raise TypeError("series %s 的 pillow 必须是函数" % kind)
        if extent is not None and not callable(extent):
            raise TypeError("series %s 的 extent 必须是函数" % kind)
        if matplotlib is None and pillow is None:
            raise ValueError("series %s 至少需要一个渲染后端" % kind)
        self.extension_series[kind] = {
            "extension": ext_id,
            "matplotlib": matplotlib,
            "pillow": pillow,
            "extent": extent,
        }

    def _add_extension_engine(self, ext_id, engine_id, renderer, aliases):
        engine_id = str(engine_id or "").strip().lower()
        if not _ENGINE_RE.match(engine_id):
            raise ValueError("engine_id 非法：%r" % engine_id)
        if engine_id in _RESERVED_ENGINES or engine_id in self.extension_engines:
            raise ValueError("engine_id 冲突：%s" % engine_id)
        if not callable(renderer):
            raise TypeError("engine %s 的 renderer 必须可调用" % engine_id)
        names = [engine_id]
        for alias in aliases or ():
            alias = str(alias or "").strip().lower()
            if not alias:
                continue
            if not _ENGINE_RE.match(alias):
                raise ValueError("engine alias 非法：%r" % alias)
            if alias in _RESERVED_ENGINES:
                raise ValueError("engine alias 占用内置名：%s" % alias)
            if alias not in names:
                names.append(alias)
        for name in names:
            if name in self.extension_engines:
                raise ValueError("engine 名冲突：%s" % name)
        for name in names:
            self.extension_engines[name] = {"extension": ext_id, "renderer": renderer, "id": engine_id}

    # ------------------------------------------------------------ preset API
    def preset_names(self):
        return list(self.builtin_preset_names) + list(self.extension_presets)

    def has_preset(self, name):
        return name in self.builtin_presets or name in self.extension_presets

    def _normalize_built_preset(self, panel, built, preset):
        if not isinstance(built, dict):
            raise ValueError("preset=%r 的 expand_fn 必须返回对象" % preset)
        axes = built.get("axes") or []
        if not isinstance(axes, list):
            raise ValueError("preset=%r 的 axes 必须是数组" % preset)
        passthrough = {key: panel[key] for key in ("slot", "hide_xticklabels", "sharex") if key in panel}
        for index, axis in enumerate(axes):
            if not isinstance(axis, dict):
                raise ValueError("preset=%r 的 axes[%d] 必须是对象" % (preset, index))
            if index == 0:
                axis.update(passthrough)
            if panel.get("xlim") and panel.get("xlim") != axis.get("xlim"):
                axis["xlim"] = panel["xlim"]
            if panel.get("ylim"):
                axis["ylim"] = panel["ylim"]
            if panel.get("title") and index == 0:
                axis["title"] = panel["title"]
        result = {
            "axes": axes,
            "title": panel.get("main_title") or built.get("title"),
            "note": built.get("note") or [],
            "preset": preset,
        }
        for key, value in built.items():
            if key not in result:
                result[key] = value
        return result

    def expand(self, panel):
        preset = panel.get("preset")
        if preset in self.builtin_presets and _presets is not None:
            return _presets.expand(panel)
        if preset not in self.extension_presets:
            raise ValueError("未知 preset=%r（可用：%s）" % (preset, "/".join(self.preset_names())))
        built = self.extension_presets[preset](dict(panel))
        return self._normalize_built_preset(panel, built, preset)

    def consumed_keys(self):
        base = _presets.consumed_keys() if _presets is not None else ()
        extra = []
        for name in self.extension_presets:
            extra.extend(self.extension_preset_meta.get(name, ()))
        return tuple(base) + tuple(key for key in dict.fromkeys(extra) if key not in base)

    # ------------------------------------------------------------ series API
    def all_series_kinds(self):
        return tuple(self.builtin_series) + tuple(
            kind for kind in self.extension_series if kind not in self.builtin_series)

    def is_known_series(self, kind):
        return kind in self.builtin_series or kind in self.extension_series

    def supports_pillow(self, kind):
        if kind in self.builtin_pillow:
            return True
        ext = self.extension_series.get(kind)
        return bool(ext and ext.get("pillow") is not None)

    def extension_series_for(self, kind):
        return self.extension_series.get(kind)

    def extension_series_extent(self, series):
        ext = self.extension_series.get(series.get("kind"))
        if not ext or ext.get("extent") is None:
            return [], []
        value = ext["extent"](series) or ([], [])
        try:
            xs, ys = value
            return list(xs), list(ys)
        except Exception as exc:
            raise ValueError("扩展系列 %s 的 extent 必须返回 (xs, ys)：%s" % (series.get("kind"), exc))

    # ------------------------------------------------------------ engine API
    def get_engine(self, engine_id):
        key = str(engine_id or "").strip().lower()
        return self.extension_engines.get(key) if key else None

    def engine_list(self):
        return sorted({item["id"] for item in self.extension_engines.values()})


_DRAWING_REGISTRY = None


def get_registry(builtin_series=None, pillow_kinds=None):
    global _DRAWING_REGISTRY
    if _DRAWING_REGISTRY is None:
        _DRAWING_REGISTRY = DrawingRegistry()
    if builtin_series is not None or pillow_kinds is not None:
        _DRAWING_REGISTRY.set_builtin_series(
            tuple(builtin_series or _DRAWING_REGISTRY.builtin_series),
            tuple(pillow_kinds or _DRAWING_REGISTRY.builtin_pillow),
        )
    _DRAWING_REGISTRY.ensure_loaded()
    return _DRAWING_REGISTRY


def reload_registry(builtin_series=None, pillow_kinds=None):
    global _DRAWING_REGISTRY
    _DRAWING_REGISTRY = None
    return get_registry(builtin_series=builtin_series, pillow_kinds=pillow_kinds)


def extension_diagnostics():
    return get_registry().diagnostics()