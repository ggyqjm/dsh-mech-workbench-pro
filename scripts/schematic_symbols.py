#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""B3：国标（IEC 矩形制）符号注册表——59 类 + 4 个剖面模板。

设计约束：
  * 所有符号在局部坐标里画（原点=符号中心，+x 右、+y 上，1 单位 ≈ 1 格）；
  * 引脚位置是几何事实，不靠“画完再猜”；`pins()` 与 `paint()` 共用同一份数据；
  * 数字门一律矩形 + 内部 IEC 标记（& / ≥1 / 1 / =1），不做美式 D 形/盾形；
  * 表外符号不画“差不多的”：`draw()` 抛 UnsupportedSymbol，带 hint 指路 P1；
  * 输出给布局层的是变换后的绝对引脚坐标，布局层不得再猜符号内部。

`orient` 支持 6 个方向：0/90/180/270 + 水平镜像（my）+ 垂直镜像（mx），
别名 h/v/h_flip/v_flip 便于布局层直接使用。
"""

import json
import math
import os

# ---------------------------------------------------------------------------
# 基础几何
# ---------------------------------------------------------------------------
def _tr(orient, x, y):
    """局部坐标 → 绝对偏移（不含平移）。"""
    if orient in ("h", "0", "E"):
        return (x, y)
    if orient in ("v", "90", "N"):
        return (-y, x)
    if orient in ("180", "W"):
        return (-x, -y)
    if orient in ("270", "S"):
        return (y, -x)
    if orient in ("my", "h_flip"):
        return (x, -y)
    if orient in ("mx", "v_flip"):
        return (-x, y)
    if isinstance(orient, str) and orient.startswith("a"):
        # B20：任意角旋转（"a45.0" = 数据坐标（y 向上）逆时针 45°）——
        # 菱形桥臂（pitch-2 diamond）的 d45 器件按引脚方向渲染用
        import math as _math
        deg = _math.radians(float(orient[1:]))
        cos, sin = _math.cos(deg), _math.sin(deg)
        return (x * cos - y * sin, x * sin + y * cos)
    raise ValueError("未知 orient=%r（允许 0/90/180/270/my/mx/h/v/"
                     "h_flip/v_flip/a<deg>）" % (orient,))


def _poly(ax, pts, color, lw, fill=False):
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    if fill:
        ax.fill(xs, ys, color=color, linewidth=0)
    ax.plot(xs, ys, color=color, lw=lw, solid_capstyle="round", solid_joinstyle="miter")


def _line(ax, x1, y1, x2, y2, color, lw):
    ax.plot([x1, x2], [y1, y2], color=color, lw=lw, solid_capstyle="round")


def _arc(ax, cx, cy, rx, ry, a1, a2, color, lw, samples=20):
    pts = []
    for idx in range(samples + 1):
        angle = math.radians(a1 + (a2 - a1) * idx / samples)
        pts.append((cx + rx * math.cos(angle), cy + ry * math.sin(angle)))
    _poly(ax, pts, color, lw)


def _circle(ax, cx, cy, r, color, lw, fill=False):
    _arc(ax, cx, cy, r, r, 0, 360, color, lw, samples=40)
    if fill:
        # v1.18.3：旧实现把 markersize 传给 Polygon.fill → mpl+Probe 直接
        # AttributeError（符号审计复现）。用 _poly 的 fill 通道画实心圆
        # （_Ax 包装器只代理 plot/fill/text，不暴露 add_patch）。
        pts = [(cx + r * math.cos(2 * math.pi * i / 40),
                cy + r * math.sin(2 * math.pi * i / 40))
               for i in range(41)]
        _poly(ax, pts, color, lw, fill=True)


def _text(ax, x, y, text, color, fs, rotation=0, weight="normal", ha="center"):
    ax.text(x, y, text, color=color, fontsize=fs, ha=ha, va="center",
            rotation=rotation, weight=weight, family="sans-serif")


def _dot(ax, x, y, color):
    ax.plot([x], [y], marker="o", markersize=3.2, color=color)


def _arrow_head(ax, p_from, p_to, color, lw, size=0.16, fill=False, at=0.6):
    """沿 p_from→p_to 方向、在 at 比例处画箭头（尖端朝 p_to）。"""
    dx, dy = p_to[0] - p_from[0], p_to[1] - p_from[1]
    length = math.hypot(dx, dy)
    if length < 1e-9:
        return
    ux, uy = dx / length, dy / length
    nx, ny = -uy, ux
    bx, by = p_from[0] + dx * at, p_from[1] + dy * at
    tip = (bx + ux * size, by + uy * size)
    b1 = (bx + nx * size * 0.55, by + ny * size * 0.55)
    b2 = (bx - nx * size * 0.55, by - ny * size * 0.55)
    _poly(ax, [tip, b1, b2], color, lw, fill=fill)


# ---------------------------------------------------------------------------
# 符号数据（局部坐标）
# ---------------------------------------------------------------------------
class Symbol:
    def __init__(self, kind, pins, bbox, painter, supported=True, hint="",
                 groups=()):
        self.kind = kind
        self.pins = pins            # [(name, x, y)]
        self.bbox = bbox            # (x0,y0,x1,y1)
        self.painter = painter
        self.supported = supported
        self.hint = hint
        # v1.8.6：电气隔离组（光耦等）。组内引脚可连通，跨组不得连通。
        self.groups = tuple(tuple(g) for g in groups)


class UnsupportedSymbol(Exception):
    def __init__(self, kind, hint):
        super().__init__("符号 %s 未实现：%s" % (kind, hint))
        self.kind = kind
        self.hint = hint


# ---------------------------------------------------------------------------
# v1.7.6 引脚元数据（任务书 §3.6-1）：每符号每引脚必须绑 etype，六值之内。
# _PIN_DEFS[kind] = [{"name","etype","num","flags","glyph_only"}, ...]
#   glyph_only=True 的引脚只出现在字形里（如 MOS 衬底 B），不占网表节点。
# 导入期校验：缺 etype / 越界 etype / 引脚名与 symbol.pins 不一致 → 直接 raise，
# 不允许"符号注册了、etype 空着"。
# ---------------------------------------------------------------------------
ETYPE_VALUES = ("input", "output", "bidirectional", "power_in", "passive",
                "no_connect")
FLAG_VALUES = ("clk", "invert")

_PIN_DEFS = {}


def _pd(name, etype, flags=(), num=None, glyph_only=False):
    """引脚元数据速记：_pd("clk", "input", ("clk",))。"""
    return {"name": str(name), "etype": str(etype), "num": num,
            "flags": tuple(flags), "glyph_only": bool(glyph_only)}


def _p2():
    """2 端无源件缺省引脚（1=入端，2=出端，均为 passive）。"""
    return [_pd("1", "passive"), _pd("2", "passive")]


def pin_defs(kind):
    """kind → 引脚元数据列表（未知 kind → KeyError，与 get() 同口径）。"""
    get(kind)
    return _PIN_DEFS[kind]


# ---------------------------------------------------------------------------
# v1.13.0 S1（能力 A）：SymbolSpec 端子表 —— 布局器取端子的唯一真源。
# 端子 = 字形引脚（位置/朝向/etype 全从注册表来），不再按块框角点二次推断。
# ---------------------------------------------------------------------------
PIN_NODE_ORDER = {
    # 网表节点序（nodes[0..2]）→ 引脚名；与 tikz_emit / netlist_erc 共用一张表。
    "Q_npn": ("C", "B", "E"), "Q_pnp": ("C", "B", "E"),
    "Q_photo": ("C", "B", "E"), "IGBT": ("C", "G", "E"),
    "M_nmos": ("D", "G", "S"), "M_pmos": ("D", "G", "S"),
    "M_nmos_d": ("D", "G", "S"), "M_pmos_d": ("D", "G", "S"),
    "J_njfet": ("D", "G", "S"), "J_pjfet": ("D", "G", "S"),
    "U": ("in1", "in2", "out"),
    "SCR": ("A", "G", "K"), "TRIAC": ("MT1", "G", "MT2"),
    "Diff": ("in1", "in2", "out"), "CMP": ("in1", "in2", "out"),
    "MULT": ("in1", "in2", "out"),
}


def node_pin_names(kind):
    """kind → nodes 序的引脚名（三元组）；未登记 → None（调用方回退旧路径）。"""
    return PIN_NODE_ORDER.get(kind)


# v1.14.0 S5.1：circuitikz 字形锚点的**唯一真源** = scripts/symbols_anchors.json，
# 由 tools/measure_anchors.py 真编译 `\pgfpointanchor` 生成（带 probe sha）。
# 手填常数到此为止：v1.13.0 的表是在 bipoles/length 默认 1.4cm 下量的，
# 而 emit_tikz 发射时设的是 1cm —— 表比真实字形大 1.4 倍（G −0.98 vs −0.7、
# D/S 0.7701 vs 0.55、npn C/E 1.0 vs 0.55），布局端子因此一直漂在脚外。
# 注意：M_nmos_d/M_pmos_d/SCR/TRIAC/IGBT/Q_photo 是自绘字形，不在表里
# （它们的引脚端点就是绘制端点，注册表 pins() 即真值）。
_ANCHOR_JSON = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "symbols_anchors.json")
_ANCHOR_KIND_SHAPE = {
    "Q_npn": "npn", "Q_pnp": "pnp",
    "M_nmos": "nmos", "M_pmos": "pmos",
    "J_njfet": "njfet", "J_pjfet": "pjfet",
}


def _load_anchors(path=_ANCHOR_JSON):
    """读锚点 JSON；缺文件/缺形状直接 raise（绝不静默回退到手填表）。"""
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    shapes = data.get("shapes") or {}
    table = {}
    for kind, shape in _ANCHOR_KIND_SHAPE.items():
        entry = shapes.get(shape)
        if not entry:
            raise RuntimeError("symbols_anchors.json 缺形状 %r（kind=%s）"
                               % (shape, kind))
        table[kind] = {pin: tuple(vals["native"])
                       for pin, vals in entry.items()}
    op = shapes.get("op amp")
    if not op:
        raise RuntimeError("symbols_anchors.json 缺形状 'op amp'")
    opamp = {pin: tuple(vals["native"]) for pin, vals in op.items()}
    meta = {"probe_sha256": data.get("probe_sha256"),
            "anchors_sha256": data.get("anchors_sha256"),
            "cm_to_pt": data.get("cm_to_pt")}
    return table, opamp, meta


TIKZ_ANCHORS, OPAMP_ANCHORS, ANCHOR_META = _load_anchors()

# 运放族（同一个 circuitikz `op amp` 节点，锚点 in1/in2/out 单源）。
OPAMP_KINDS = frozenset(("U", "OPAMP", "Diff", "CMP", "MULT"))


# v1.17：JFET 改为自绘字形（circuitikz 的 njfet/pjfet 默认是单条栅条、
# D/S 直接接在栅条上，不是国标 JFET）。字形端子沿用块内 0.55 格半径
# （与旧锚点同尺寸，布局不重排），原生朝向仍是 N 沟道 D 上、P 沟道 D 下。
_JFET_GLYPH_PINS = {
    "J_njfet": {"G": (-0.7, 0.0), "D": (0.0, 0.55), "S": (0.0, -0.55)},
    "J_pjfet": {"G": (-0.7, 0.0), "D": (0.0, -0.55), "S": (0.0, 0.55)},
}


def glyph_pins(kind, params=None, orient="h"):
    """字形引脚真实偏移：circuitikz 节点走实测锚点表，其余走注册表 pins()。

    与渲染器同源——布局端子、几何门、引线终点都读这一张表。
    """
    if kind in OPAMP_KINDS:
        return [(name, *_tr(orient, *OPAMP_ANCHORS[name]))
                for name, _x, _y in get(kind).pins if name in OPAMP_ANCHORS]
    if kind in _JFET_GLYPH_PINS:
        table = _JFET_GLYPH_PINS[kind]
        return [(name, *_tr(orient, table[name][0], table[name][1]))
                for name, _x, _y in get(kind).pins if name in table]
    table = TIKZ_ANCHORS.get(kind)
    if not table:
        return pins(kind, params, orient)
    return [(name, *_tr(orient, table[name][0], table[name][1]))
            for name, _x, _y in get(kind).pins if name in table]


# v1.13.0 S1+：circuitikz op amp 锚点（cm，节点局部系，y 向上）。
# v1.14.0 S5.1：改由 symbols_anchors.json 提供（op amp 三锚点 in1/in2/out），
# 不再手填；布局端子 = 这三个锚点（见 schematic_grid.place_blocks）。

# v1.13.0 S1+：circuitikz 各形状的**原生朝向**——C（MOS/JFET 的 D）是否在下。
# npn/nmos/njfet 原生 C/D 在上、E/S 在下；pnp/pmos/pjfet 原生相反。
# 这条表同时给两处用（不许各判一次）：
#   * tikz_emit：镜像开关 mirror = flip != NATIVE_C_DOWN[shape]
#     （flip=True 表示布局要求 E/S 到上方；原生 E/S 已在上时不要再翻）；
#   * schematic_grid 的 M/J 端子 orient：同样按 flip != 原生判定。
NATIVE_C_DOWN = {
    "npn": False, "pnp": True,
    "nmos": False, "pmos": True,
    "njfet": False, "pjfet": True,
}


# 自带固定引脚的块级符号（4/5 脚）：端子只能是字形引脚本身，
# 不是矩形周边等分槽位。布局器与几何门共用这一张表。
GLYPH_BLOCK_KINDS = ("OPTO", "OTA", "HALL", "RELAY", "STEPPER")


def terminal_pins(kind, params=None, orient="h"):
    """kind → 端子表 [{"name","etype","pos":(dx,dy),"dir"}]（局部偏移，不含平移）。

    只含字形引脚（衬底等 glyph_only 引脚不占端子）；位置取 `glyph_pins()`——
    circuitikz 节点（M/J）用实测锚点，自绘字形用注册表坐标，因此 `dir`
    也由真实位置反推，不另建一份角点表。
    """
    out = []
    defs = {d["name"]: d for d in _PIN_DEFS[kind]} if kind in _PIN_DEFS else {}
    for name, dx, dy in glyph_pins(kind, params, orient):
        meta = defs.get(name)
        etype = meta["etype"] if meta else _etype_for_pin(kind, name)
        if dy > 0:
            dir_ = "up"
        elif dy < 0:
            dir_ = "down"
        elif dx < 0:
            dir_ = "left"
        elif dx > 0:
            dir_ = "right"
        else:
            dir_ = "none"
        out.append({"name": name, "etype": etype, "pos": (dx, dy), "dir": dir_})
    return out


def _etype_for_pin(kind, name):
    """动态引脚名（IC/Block 的 params 引脚）的 etype 推断（ERC/校验共用）。"""
    key = str(name).lower()
    if key in ("out", "y", "q", "qn", "cout", "s", "dout") or \
            key.startswith(("out", "y", "q", "dout")):
        return "output"
    if key in ("vcc", "vdd", "vee", "vss", "gnd", "vref", "power"):
        return "power_in"
    if key in ("clk", "clr", "en", "we", "rst", "en_port"):
        return "input"
    if key in ("nc",):
        return "no_connect"
    if key.startswith(("d", "in", "a", "s", "j", "k", "t", "r", "addr",
                       "ser", "din")):
        return "input"
    return "passive"


def _validate_registry():
    """导入期校验（任务书 §3.6-1）：REGISTRY 每类必须有合法 _PIN_DEFS。"""
    problems = []
    for kind, symbol in REGISTRY.items():
        defs = _PIN_DEFS.get(kind)
        if not defs:
            problems.append("%s 缺 _PIN_DEFS（每引脚必须绑 etype）" % kind)
            continue
        real_names = [p[0] for p in symbol.pins]
        covered = [d["name"] for d in defs if not d["glyph_only"]]
        for name in real_names:
            if name not in covered:
                problems.append("%s 引脚 %r 没绑 etype" % (kind, name))
        for d in defs:
            if d["etype"] not in ETYPE_VALUES:
                problems.append("%s/%s etype=%r 越界（六值之外）"
                                % (kind, d["name"], d["etype"]))
            for flag in d["flags"]:
                if flag not in FLAG_VALUES:
                    problems.append("%s/%s flag=%r 越界" % (kind, d["name"], flag))
        for name in covered:
            if name not in real_names:
                problems.append("%s _PIN_DEFS 引脚 %r 不在 symbol.pins 里"
                                % (kind, name))
        # v1.8.6：隔离组（groups）必须是真实引脚，且一脚不得跨两组
        seen = set()
        for group in getattr(symbol, "groups", ()):
            for name in group:
                if name not in real_names:
                    problems.append("%s 隔离组引脚 %r 不在 symbol.pins 里"
                                    % (kind, name))
                if name in seen:
                    problems.append("%s 隔离组引脚 %r 重复出现在两组"
                                    % (kind, name))
                seen.add(name)
    if problems:
        raise ImportError("符号注册表引脚元数据校验失败：\n  " + "\n  ".join(problems))


def _two_term(kind, painter, thick=0.35):
    """2 端符号：引脚 = 本体短边中点 (±0.5, 0)；bbox 随本体厚度变化。"""
    half = thick / 2.0
    return Symbol(kind, [("1", -0.5, 0.0), ("2", 0.5, 0.0)],
                  (-0.5, -half, 0.5, half), painter)


def _block_pins(names_in, names_out):
    pins = []
    for idx, name in enumerate(names_in):
        y = 0.25 * (len(names_in) - 1) - 0.5 * idx
        pins.append((name, -0.7, y))
    for idx, name in enumerate(names_out):
        y = 0.25 * (len(names_out) - 1) - 0.5 * idx
        pins.append((name, 0.7, y))
    return pins


# --- 无源 ---------------------------------------------------------------
# B16 包络约定：2 端符号本体画满 [-0.5, 0.5]（引脚即本体短边中点），
# 厚度按符号种类注册（bbox 随 thick 变化），半导体一律空心。
def paint_resistor(ax, style, params=None):
    _poly(ax, [(-0.5, -0.175), (0.5, -0.175), (0.5, 0.175), (-0.5, 0.175),
               (-0.5, -0.175)], style["color"], style["lw"])


def paint_resistor_pot(ax, style, params=None):
    paint_resistor(ax, style)
    _line(ax, -0.05, 0.28, -0.12, 0.10, style["color"], style["lw"])
    arrow = [(-0.12, 0.10), (-0.18, 0.19), (-0.05, 0.17)]
    _poly(ax, arrow, style["color"], style["lw"], fill=False)


def paint_resistor_var(ax, style, params=None):
    paint_resistor(ax, style)
    _line(ax, -0.30, 0.26, 0.30, 0.06, style["color"], style["lw"])
    _line(ax, 0.22, 0.05, 0.30, 0.06, style["color"], style["lw"])
    _line(ax, 0.30, 0.06, 0.30, 0.13, style["color"], style["lw"])


def paint_capacitor(ax, style, params=None):
    _line(ax, -0.05, -0.175, -0.05, 0.175, style["color"], style["lw"])
    _line(ax, 0.05, -0.175, 0.05, 0.175, style["color"], style["lw"])
    _line(ax, -0.5, 0.0, -0.05, 0.0, style["color"], style["lw"])
    _line(ax, 0.05, 0.0, 0.5, 0.0, style["color"], style["lw"])


def paint_capacitor_pol(ax, style, params=None):
    paint_capacitor(ax, style)
    _arc(ax, 0.05, 0.0, 0.16, 0.19, 90, 270, style["color"], style["lw"])
    _text(ax, -0.22, 0.13, "+", style["color"], style["glyph_fs"] * 0.8)


def paint_capacitor_var(ax, style, params=None):
    paint_capacitor(ax, style)
    _line(ax, -0.28, 0.26, 0.22, 0.08, style["color"], style["lw"])
    arrow = [(0.22, 0.08), (0.14, 0.15), (0.24, 0.16)]
    _poly(ax, arrow, style["color"], style["lw"], fill=False)


def paint_inductor(ax, style, params=None):
    for idx in range(4):
        cx = -0.375 + 0.25 * idx
        _arc(ax, cx, 0.0, 0.125, 0.125, 0, 180, style["color"], style["lw"], samples=12)
    _line(ax, -0.5, 0.0, -0.5, 0.0, style["color"], style["lw"])


def paint_inductor_core(ax, style, params=None):
    paint_inductor(ax, style)
    _line(ax, -0.30, 0.18, 0.30, 0.18, style["color"], style["lw"])
    _line(ax, -0.30, 0.26, 0.30, 0.26, style["color"], style["lw"])


def paint_diode(ax, style, params=None, zener=False, led=False, schottky=False, photo=False):
    # 空心三角 + 竖杠（国标）；引脚 1 = 阳极（三角底边侧）
    _line(ax, -0.5, 0.0, -0.25, 0.0, style["color"], style["lw"])
    _poly(ax, [(-0.25, 0.175), (-0.25, -0.175), (0.10, 0.0), (-0.25, 0.175)],
          style["color"], style["lw"], fill=False)
    _line(ax, 0.20, -0.175, 0.20, 0.175, style["color"], style["lw"])
    _line(ax, 0.20, 0.0, 0.5, 0.0, style["color"], style["lw"])
    if zener:
        _line(ax, 0.20, 0.175, 0.10, 0.26, style["color"], style["lw"])
        _line(ax, 0.20, -0.175, 0.30, -0.26, style["color"], style["lw"])
    if schottky:
        _line(ax, 0.20, 0.175, 0.20, 0.10, style["color"], style["lw"])
        _line(ax, 0.20, 0.10, 0.12, 0.10, style["color"], style["lw"])
        _line(ax, 0.20, -0.175, 0.20, -0.10, style["color"], style["lw"])
        _line(ax, 0.20, -0.10, 0.28, -0.10, style["color"], style["lw"])
    if led:
        for dx in (0.0, 0.12):
            _line(ax, 0.02 + dx, 0.16, 0.16 + dx, 0.30, style["color"], style["lw"])
            _line(ax, 0.16 + dx, 0.30, 0.10 + dx, 0.30, style["color"], style["lw"])
            _line(ax, 0.16 + dx, 0.30, 0.16 + dx, 0.24, style["color"], style["lw"])
    if photo:
        for dx in (0.0, 0.12):
            _line(ax, -0.36 + dx, 0.30, -0.20 + dx, 0.14, style["color"], style["lw"])
            _line(ax, -0.20 + dx, 0.14, -0.26 + dx, 0.14, style["color"], style["lw"])
            _line(ax, -0.20 + dx, 0.14, -0.20 + dx, 0.20, style["color"], style["lw"])


def paint_diode_zener(ax, style, params=None):
    paint_diode(ax, style, zener=True)


def paint_diode_led(ax, style, params=None):
    paint_diode(ax, style, led=True)


def paint_diode_schottky(ax, style, params=None):
    paint_diode(ax, style, schottky=True)


def paint_diode_photo(ax, style, params=None):
    paint_diode(ax, style, photo=True)


def paint_source_v(ax, style, params=None):
    _circle(ax, 0, 0, 0.5, style["color"], style["lw"])
    _line(ax, -0.5, 0.0, -0.5, 0.0, style["color"], style["lw"])
    # 极性符号用线段画（随 orient 旋转后仍清晰）：+ 在 pin1 侧，− 在 pin2 侧
    _line(ax, -0.38, 0.0, -0.22, 0.0, style["color"], style["lw"])
    _line(ax, -0.30, -0.08, -0.30, 0.08, style["color"], style["lw"])
    _line(ax, 0.22, 0.0, 0.38, 0.0, style["color"], style["lw"])


def paint_source_vac(ax, style, params=None):
    _circle(ax, 0, 0, 0.5, style["color"], style["lw"])
    pts = [(0.28 * (t / 16.0) - 0.14, 0.18 * math.sin(2 * math.pi * t / 16.0))
           for t in range(17)]
    _poly(ax, pts, style["color"], style["lw"])


def paint_source_i(ax, style, params=None):
    _circle(ax, 0, 0, 0.5, style["color"], style["lw"])
    _line(ax, 0, -0.22, 0, 0.22, style["color"], style["lw"])
    _poly(ax, [(0, 0.28), (-0.10, 0.12), (0.10, 0.12)], style["color"],
          style["lw"], fill=False)


def paint_switch(ax, style, params=None):
    _line(ax, -0.5, 0, -0.18, 0, style["color"], style["lw"])
    _line(ax, -0.18, 0, 0.34, 0.26, style["color"], style["lw"])
    _line(ax, 0.34, 0, 0.5, 0, style["color"], style["lw"])
    _dot(ax, -0.18, 0, style["color"])
    _dot(ax, 0.34, 0, style["color"])


def paint_switch_push(ax, style, params=None):
    paint_switch(ax, style)
    _line(ax, -0.08, 0.40, 0.12, 0.40, style["color"], style["lw"])
    _line(ax, 0.02, 0.40, 0.02, 0.22, style["color"], style["lw"])


def paint_switch_changeover(ax, style, params=None):
    _line(ax, -0.5, 0, -0.20, 0, style["color"], style["lw"])
    _line(ax, -0.20, 0, 0.30, 0.24, style["color"], style["lw"])
    _line(ax, 0.30, 0.22, 0.50, 0.22, style["color"], style["lw"])
    _line(ax, 0.30, -0.22, 0.50, -0.22, style["color"], style["lw"])
    _dot(ax, -0.20, 0, style["color"])
    _dot(ax, 0.30, 0.22, style["color"])


def paint_fuse(ax, style, params=None):
    _poly(ax, [(-0.25, -0.14), (0.25, -0.14), (0.25, 0.14), (-0.25, 0.14),
               (-0.25, -0.14)], style["color"], style["lw"])
    _line(ax, -0.5, 0, 0.5, 0, style["color"], style["lw"])


def paint_lamp(ax, style, params=None):
    _circle(ax, 0, 0, 0.35, style["color"], style["lw"])
    _line(ax, -0.22, -0.22, 0.22, 0.22, style["color"], style["lw"])
    _line(ax, -0.22, 0.22, 0.22, -0.22, style["color"], style["lw"])
    _line(ax, -0.5, 0, -0.35, 0, style["color"], style["lw"])
    _line(ax, 0.35, 0, 0.5, 0, style["color"], style["lw"])
def paint_source_vac(ax, style, params=None):
    _circle(ax, 0, 0, 0.30, style["color"], style["lw"])
    pts = [(0.16 * (t / 16.0) - 0.08, 0.12 * math.sin(2 * math.pi * t / 16.0))
           for t in range(17)]
    _poly(ax, pts, style["color"], style["lw"])


def paint_source_i(ax, style, params=None):
    _circle(ax, 0, 0, 0.30, style["color"], style["lw"])
    _line(ax, 0, -0.14, 0, 0.14, style["color"], style["lw"])
    _poly(ax, [(0, 0.18), (-0.07, 0.08), (0.07, 0.08)], style["color"], style["lw"], fill=True)


def paint_switch(ax, style, params=None):
    _line(ax, -0.5, 0, -0.18, 0, style["color"], style["lw"])
    _line(ax, -0.18, 0, 0.34, 0.24, style["color"], style["lw"])
    _dot(ax, -0.18, 0, style["color"])
    _dot(ax, 0.34, 0, style["color"])


def paint_switch_push(ax, style, params=None):
    paint_switch(ax, style)
    _line(ax, -0.05, 0.44, 0.05, 0.44, style["color"], style["lw"])
    _line(ax, 0, 0.44, 0, 0.28, style["color"], style["lw"])


def paint_switch_changeover(ax, style, params=None):
    _line(ax, -0.5, 0, -0.20, 0, style["color"], style["lw"])
    _line(ax, -0.20, 0, 0.30, 0.24, style["color"], style["lw"])
    _line(ax, 0.30, 0.22, 0.50, 0.22, style["color"], style["lw"])
    _line(ax, 0.30, -0.22, 0.50, -0.22, style["color"], style["lw"])
    _dot(ax, -0.20, 0, style["color"])
    _dot(ax, 0.30, 0.22, style["color"])


def paint_fuse(ax, style, params=None):
    _poly(ax, [(-0.28, -0.14), (0.28, -0.14), (0.28, 0.14), (-0.28, 0.14),
               (-0.28, -0.14)], style["color"], style["lw"])
    _line(ax, -0.5, 0, 0.5, 0, style["color"], style["lw"])


def paint_lamp(ax, style, params=None):
    _circle(ax, 0, 0, 0.28, style["color"], style["lw"])
    _line(ax, -0.18, -0.18, 0.18, 0.18, style["color"], style["lw"])
    _line(ax, -0.18, 0.18, 0.18, -0.18, style["color"], style["lw"])


def paint_speaker(ax, style, params=None):
    _poly(ax, [(-0.12, -0.14), (0.02, -0.14), (0.28, -0.30), (0.28, 0.30),
               (0.02, 0.14), (-0.12, 0.14), (-0.12, -0.14)], style["color"], style["lw"])


def paint_mic(ax, style, params=None):
    _poly(ax, [(-0.16, -0.20), (-0.16, 0.14), (-0.08, 0.28), (0.06, 0.28),
               (0.14, 0.14), (0.14, -0.20)], style["color"], style["lw"])
    _line(ax, 0.0, -0.28, 0.0, -0.40, style["color"], style["lw"])


def paint_battery(ax, style, params=None):
    _line(ax, -0.10, -0.35, -0.10, 0.35, style["color"], style["lw"])
    _line(ax, 0.10, -0.20, 0.10, 0.20, style["color"], style["lw"])
    _line(ax, 0.30, -0.35, 0.30, 0.35, style["color"], style["lw"])
    _line(ax, 0.50, -0.20, 0.50, 0.20, style["color"], style["lw"])


def paint_solar(ax, style, params=None):
    paint_battery(ax, style)
    for dx in (-0.2, 0.15):
        _line(ax, dx, 0.42, dx + 0.12, 0.56, style["color"], style["lw"])
        _line(ax, dx + 0.12, 0.56, dx + 0.06, 0.56, style["color"], style["lw"])


def paint_transformer(ax, style, params=None):
    for sign in (-1, 1):
        cx = 0.22 * sign
        for idx in range(3):
            cy = -0.24 + 0.24 * idx
            _arc(ax, cx, cy, 0.14, 0.12, 0, 180, style["color"], style["lw"], samples=10)
    _line(ax, -0.06, -0.42, -0.06, 0.42, style["color"], style["lw"])
    _line(ax, 0.06, -0.42, 0.06, 0.42, style["color"], style["lw"])


def paint_ground(ax, style, params=None):
    _line(ax, 0, 0.5, 0, 0.16, style["color"], style["lw"])
    _line(ax, -0.30, 0.16, 0.30, 0.16, style["color"], style["lw"])
    _line(ax, -0.20, 0.04, 0.20, 0.04, style["color"], style["lw"])
    _line(ax, -0.10, -0.08, 0.10, -0.08, style["color"], style["lw"])


def paint_port(ax, style, params=None):
    _poly(ax, [(-0.28, -0.20), (0.10, -0.20), (0.10, 0.20), (-0.28, 0.20),
               (-0.28, -0.20)], style["color"], style["lw"])
    _line(ax, 0.10, 0, 0.30, 0, style["color"], style["lw"])


def paint_bus(ax, style, params=None):
    _line(ax, -0.5, 0.0, 0.5, 0.0, style["color"], style["lw"] * 1.8)
    _line(ax, -0.22, 0.16, 0.0, 0.0, style["color"], style["lw"])
    _line(ax, 0.0, 0.0, 0.0, 0.16, style["color"], style["lw"])


# --- 三端器件 -----------------------------------------------------------
# B16 块约定：三端符号占 2×2 块，端子落在块边界中点：
#   B/G = (-1, 0)，C/D = (0, +1)（上），E/S = (0, -1)（下）；bbox = (-1,-1,1,1)
def paint_bjt(ax, style, params=None, pnp=False):
    # 圆内：基极 bar + 斜引线；圆外：C/E 垂直引到块边界端子（零斜线出块）
    _circle(ax, 0.15, 0.0, 0.42, style["color"], style["lw"])
    _line(ax, -0.25, -0.30, -0.25, 0.30, style["color"], style["lw"] * 1.4)
    _line(ax, -1.0, 0.0, -0.25, 0.0, style["color"], style["lw"])
    _line(ax, -0.25, 0.18, 0.0, 0.42, style["color"], style["lw"])    # C 斜段
    _line(ax, 0.0, 0.42, 0.0, 1.0, style["color"], style["lw"])       # C 垂直出块
    _line(ax, -0.25, -0.18, 0.0, -0.42, style["color"], style["lw"])  # E 斜段
    _line(ax, 0.0, -0.42, 0.0, -1.0, style["color"], style["lw"])     # E 垂直出块
    if pnp:
        # PNP：箭头在发射极垂直段上指向基极（朝内/朝上）
        _arrow_head(ax, (0.0, -0.95), (0.0, -0.42), style["color"],
                    style["lw"], size=0.16, fill=False, at=0.35)
    else:
        # NPN：箭头在发射极垂直段上指向发射极端子（朝外/朝下）
        _arrow_head(ax, (0.0, -0.42), (0.0, -0.95), style["color"],
                    style["lw"], size=0.16, fill=False, at=0.3)


def paint_bjt_pnp(ax, style, params=None):
    paint_bjt(ax, style, pnp=True)


def paint_mos(ax, style, params=None, pmos=False):
    _line(ax, -1.0, 0.0, -0.45, 0.0, style["color"], style["lw"])          # 栅极
    _line(ax, -0.45, -0.42, -0.45, 0.42, style["color"], style["lw"] * 1.2)
    _line(ax, -0.20, -0.42, -0.20, -0.14, style["color"], style["lw"] * 1.4)
    _line(ax, -0.20, -0.08, -0.20, 0.08, style["color"], style["lw"] * 1.4)
    _line(ax, -0.20, 0.14, -0.20, 0.42, style["color"], style["lw"] * 1.4)
    _line(ax, 0.0, 1.0, 0.0, 0.28, style["color"], style["lw"])            # D → 上
    _line(ax, -0.20, 0.28, 0.0, 0.28, style["color"], style["lw"])
    _line(ax, 0.0, -1.0, 0.0, -0.28, style["color"], style["lw"])          # S → 下
    _line(ax, -0.20, -0.28, 0.0, -0.28, style["color"], style["lw"])
    _line(ax, 0.0, 0.28, 0.0, -0.28, style["color"], style["lw"])          # 体
    if pmos:
        _arrow_head(ax, (-0.20, 0.0), (0.0, 0.0), style["color"],
                    style["lw"], size=0.15, fill=False, at=0.2)
    else:
        _arrow_head(ax, (0.0, 0.0), (-0.20, 0.0), style["color"],
                    style["lw"], size=0.15, fill=False, at=0.2)


def paint_mos_pmos(ax, style, params=None):
    paint_mos(ax, style, pmos=True)


def paint_jfet(ax, style, params=None, pjfet=False):
    # GB/T 4728.5 结型场效应管：沟道实线在上，栅条与沟道**平行且留缝**。
    # v1.17 修：旧字形栅条压到 x=-0.5（离沟道半格）、N/P 箭头同向且指向
    # 沟道外侧——不是 JFET 符号。现栅条贴沟道（缝 0.28），箭头按极性：
    # N 沟道指向栅条（朝内），P 沟道背离栅条（朝外）。
    _line(ax, 0.0, -0.42, 0.0, 0.42, style["color"], style["lw"] * 1.6)    # 沟道
    _line(ax, -0.28, -0.28, -0.28, 0.28, style["color"], style["lw"])      # 栅条
    _line(ax, -1.0, 0.0, -0.28, 0.0, style["color"], style["lw"])          # 栅极引线
    _line(ax, 0.0, 0.42, 0.0, 1.0, style["color"], style["lw"])            # D → 上
    _line(ax, 0.0, -0.42, 0.0, -1.0, style["color"], style["lw"])          # S → 下
    if pjfet:
        # P 沟道：箭头尖端朝左（背离沟道/指向栅极引线）
        _poly(ax, [(-0.52, 0.0), (-0.34, 0.075), (-0.34, -0.075)],
              style["color"], style["lw"], fill=True)
    else:
        # N 沟道：箭头尖端朝右（指向栅条）
        _poly(ax, [(-0.32, 0.0), (-0.50, 0.075), (-0.50, -0.075)],
              style["color"], style["lw"], fill=True)


def paint_jfet_pjfet(ax, style, params=None):
    paint_jfet(ax, style, pjfet=True)


# --- 运放 / 受控源 ------------------------------------------------------
def paint_opamp(ax, style, params=None):
    # 块约定：in1=(-1,+1) 左上、in2=(-1,-1) 左下、out=(+1,0)
    _poly(ax, [(-1.0, 1.0), (-1.0, -1.0), (0.85, 0.0), (-1.0, 1.0)],
          style["color"], style["lw"])
    _line(ax, 0.85, 0.0, 1.0, 0.0, style["color"], style["lw"])
    _text(ax, -0.55, 0.40, "−", style["color"], style["glyph_fs"])
    _text(ax, -0.55, -0.40, "+", style["color"], style["glyph_fs"])


def paint_dependent(ax, style, params=None, symbol="G"):
    _poly(ax, [(0.0, 0.42), (0.42, 0.0), (0.0, -0.42), (-0.42, 0.0), (0.0, 0.42)],
          style["color"], style["lw"])
    if symbol in ("E", "H"):
        _text(ax, 0.0, 0.10, "+", style["color"], style["glyph_fs"] * 0.8)
        _text(ax, 0.0, -0.14, "−", style["color"], style["glyph_fs"] * 0.8)
    else:
        _poly(ax, [(0.0, 0.20), (0.0, -0.20)], style["color"], style["lw"])
        _poly(ax, [(0.0, -0.24), (-0.07, -0.12), (0.07, -0.12)],
              style["color"], style["lw"], fill=True)
    _line(ax, -0.50, 0.0, -0.42, 0.0, style["color"], style["lw"])
    _line(ax, 0.42, 0.0, 0.50, 0.0, style["color"], style["lw"])
    _line(ax, 0.0, 0.42, 0.0, 0.50, style["color"], style["lw"])
    _line(ax, 0.0, -0.42, 0.0, -0.50, style["color"], style["lw"])


def paint_dependent_e(ax, style, params=None):
    paint_dependent(ax, style, symbol="E")


def paint_dependent_f(ax, style, params=None):
    paint_dependent(ax, style, symbol="F")


def paint_source_controlled(ax, style, params=None):
    # B21-3：2 端受控源（VCCS）——菱形 + 电流箭头（任务书 H7：受控源
    # 是菱形，独立源才是圆圈+箭头）。与 to[cI]（tikz 侧）同形。
    _poly(ax, [(0.0, 0.42), (0.42, 0.0), (0.0, -0.42), (-0.42, 0.0),
               (0.0, 0.42)], style["color"], style["lw"])
    _poly(ax, [(0.0, 0.20), (0.0, -0.20)], style["color"], style["lw"])
    _poly(ax, [(0.0, -0.24), (-0.07, -0.12), (0.07, -0.12)],
          style["color"], style["lw"], fill=True)
    _line(ax, -0.50, 0.0, -0.42, 0.0, style["color"], style["lw"])
    _line(ax, 0.42, 0.0, 0.50, 0.0, style["color"], style["lw"])


def paint_dependent_h(ax, style, params=None):
    paint_dependent(ax, style, symbol="H")


# --- 数字门（IEC 矩形制） ---------------------------------------------
def _gate_painter(mark, bubble=False, inputs=2, extra_line=False, rotation=0):
    def painter(ax, style, params=None):
        _poly(ax, [(-0.55, -0.40), (0.55, -0.40), (0.55, 0.40), (-0.55, 0.40),
                   (-0.55, -0.40)], style["color"], style["lw"])
        if bubble:
            _circle(ax, 0.64, 0, 0.09, style["color"], style["lw"], fill=False)
        _text(ax, -0.05, 0.0, mark, style["color"], style["glyph_fs"], weight="bold")
        if extra_line:
            _arc(ax, -0.56, 0.0, 0.10, 0.32, -90, 90, style["color"], style["lw"], samples=10)
    return painter


def paint_buffer(ax, style, params=None):
    _poly(ax, [(-0.55, -0.40), (0.55, -0.40), (0.55, 0.40), (-0.55, 0.40),
               (-0.55, -0.40)], style["color"], style["lw"])
    _text(ax, 0.0, 0.0, "1", style["color"], style["glyph_fs"], weight="bold")


def paint_tristate(ax, style, params=None):
    _poly(ax, [(-0.55, -0.45), (0.55, -0.45), (0.55, 0.45), (-0.55, 0.45),
               (-0.55, -0.45)], style["color"], style["lw"])
    _text(ax, 0.0, 0.05, "▽", style["color"], style["glyph_fs"] * 1.1)
    _text(ax, 0.0, -0.30, "EN", style["color"], style["glyph_fs"] * 0.6)


def paint_schmitt(ax, style, params=None):
    _poly(ax, [(-0.55, -0.40), (0.55, -0.40), (0.55, 0.40), (-0.55, 0.40),
               (-0.55, -0.40)], style["color"], style["lw"])
    _poly(ax, [(-0.18, -0.18), (0.18, -0.18), (0.18, -0.06), (-0.18, 0.06),
               (-0.18, 0.18), (0.18, 0.18)], style["color"], style["lw"])


def paint_dff(ax, style, params=None):
    _poly(ax, [(-0.60, -0.80), (0.60, -0.80), (0.60, 0.80), (-0.60, 0.80),
               (-0.60, -0.80)], style["color"], style["lw"])
    _text(ax, -0.30, 0.42, "D", style["color"], style["glyph_fs"] * 0.8)
    _poly(ax, [(-0.60, -0.55), (-0.44, -0.48), (-0.60, -0.41)], style["color"], style["lw"])
    _text(ax, 0.32, 0.42, "Q", style["color"], style["glyph_fs"] * 0.8)
    _text(ax, 0.32, -0.42, "Q̄", style["color"], style["glyph_fs"] * 0.8)


def paint_jkff(ax, style, params=None):
    # JK 触发器：框内标 J/K/Q/Q̄ 与时钟三角，不沿用 D 触发器的 "D" 字样
    _poly(ax, [(-0.60, -0.80), (0.60, -0.80), (0.60, 0.80), (-0.60, 0.80),
               (-0.60, -0.80)], style["color"], style["lw"])
    _poly(ax, [(-0.60, -0.55), (-0.44, -0.48), (-0.60, -0.41)], style["color"], style["lw"])
    _text(ax, -0.30, 0.42, "J", style["color"], style["glyph_fs"] * 0.7)
    _text(ax, -0.30, -0.05, "K", style["color"], style["glyph_fs"] * 0.7)
    _text(ax, 0.32, 0.42, "Q", style["color"], style["glyph_fs"] * 0.8)
    _text(ax, 0.32, -0.42, "Q̄", style["color"], style["glyph_fs"] * 0.8)


def paint_mux(ax, style, params=None):
    _poly(ax, [(-0.75, -0.90), (0.75, -0.90), (0.75, 0.90), (-0.75, 0.90),
               (-0.75, -0.90)], style["color"], style["lw"])
    _line(ax, -0.40, -0.70, 0.10, 0.55, style["color"], style["lw"])
    _line(ax, -0.40, -0.20, 0.10, 0.55, style["color"], style["lw"])
    _line(ax, -0.40, 0.30, 0.10, 0.55, style["color"], style["lw"])
    _line(ax, -0.40, 0.75, 0.10, 0.55, style["color"], style["lw"])
    _text(ax, 0.42, 0.55, "MUX", style["color"], style["glyph_fs"] * 0.6)


def paint_counter(ax, style, params=None):
    _poly(ax, [(-0.75, -0.90), (0.75, -0.90), (0.75, 0.90), (-0.75, 0.90),
               (-0.75, -0.90)], style["color"], style["lw"])
    _text(ax, 0.0, 0.55, "CTR", style["color"], style["glyph_fs"] * 0.6)
    _text(ax, -0.42, -0.55, "CLK", style["color"], style["glyph_fs"] * 0.5)


def paint_mem(ax, style, params=None):
    _poly(ax, [(-0.70, -0.90), (0.70, -0.90), (0.70, 0.90), (-0.70, 0.90),
               (-0.70, -0.90)], style["color"], style["lw"])
    _text(ax, 0.0, 0.55, "RAM", style["color"], style["glyph_fs"] * 0.6)
    _text(ax, -0.35, 0.05, "A", style["color"], style["glyph_fs"] * 0.6)
    _text(ax, 0.35, 0.05, "D", style["color"], style["glyph_fs"] * 0.6)


def paint_block(ax, style, params=None):
    width = float((params or {}).get("width", 1.1))
    height = float((params or {}).get("height", 1.0))
    _poly(ax, [(-width, -height), (width, -height), (width, height), (-width, height),
               (-width, -height)], style["color"], style["lw"])
    label = (params or {}).get("label")
    if label:
        _text(ax, 0, 0, label, style["color"], style["glyph_fs"] * 0.9)


def paint_sum(ax, style, params=None):
    _circle(ax, 0, 0, 0.34, style["color"], style["lw"])
    _line(ax, -0.20, 0, 0.20, 0, style["color"], style["lw"])
    _line(ax, 0, -0.20, 0, 0.20, style["color"], style["lw"])


def paint_ic(ax, style, params=None):
    params = params or {}
    width = float(params.get("width", 1.0))
    height = float(params.get("height", 0.8))
    _poly(ax, [(-width, -height), (width, -height), (width, height), (-width, height),
               (-width, -height)], style["color"], style["lw"])
    label = params.get("label")
    if label:
        _text(ax, 0, 0, label, style["color"], style["glyph_fs"] * 0.9, weight="bold")
    for name, side, offset in params.get("pin_labels", []):
        if side == "left":
            _text(ax, -width + 0.12, offset, name, style["color"], style["glyph_fs"] * 0.55,
                  ha="left")
        elif side == "right":
            _text(ax, width - 0.12, offset, name, style["color"], style["glyph_fs"] * 0.55,
                  ha="right")
        elif side == "bottom":
            _text(ax, offset, -height + 0.12, name, style["color"],
                  style["glyph_fs"] * 0.55)


# ---------------------------------------------------------------------------
# v1.7.6 新增字形（任务书 §3.5 70 类扩容）
# ---------------------------------------------------------------------------
def paint_test_point(ax, style, params=None):
    """测试点 TP：引线 + 开口小圆（GB/T 4728.9 端子/测试点）。"""
    _line(ax, -0.5, 0.0, 0.0, 0.0, style["color"], style["lw"])
    _circle(ax, 0.14, 0.0, 0.14, style["color"], style["lw"], fill=False)


def paint_probe(ax, style, params=None):
    """探针：引线 + 实心小圆 + 针头斜杠（区别于 TP 的空心圆）。"""
    _line(ax, -0.5, 0.0, 0.0, 0.0, style["color"], style["lw"])
    _circle(ax, 0.14, 0.0, 0.13, style["color"], style["lw"], fill=True)
    _line(ax, 0.14, 0.0, 0.42, 0.26, style["color"], style["lw"])


def paint_nc(ax, style, params=None):
    """NC / no_connect：短引线 + 叉（GB/T 4728.2 限定符号；KiCad no_connect）。"""
    _line(ax, -0.5, 0.0, -0.10, 0.0, style["color"], style["lw"])
    _line(ax, -0.10, -0.18, 0.26, 0.18, style["color"], style["lw"])
    _line(ax, -0.10, 0.18, 0.26, -0.18, style["color"], style["lw"])


def paint_rail(ax, style, params=None):
    """电源轨标记（VCC/VDD/VEE/VSS）：竖引线 + 横杠 + 文字（GB/T 4728.3）。"""
    _line(ax, 0.0, -0.5, 0.0, 0.18, style["color"], style["lw"])
    _line(ax, -0.30, 0.18, 0.30, 0.18, style["color"], style["lw"] * 1.4)


def paint_xtal(ax, style, params=None):
    """石英晶体：两极板 + 中间矩形（GB/T 4728.4 晶体谐振器）。"""
    _line(ax, -0.5, 0.0, -0.18, 0.0, style["color"], style["lw"])
    _line(ax, -0.18, -0.28, -0.18, 0.28, style["color"], style["lw"])
    _line(ax, 0.18, -0.28, 0.18, 0.28, style["color"], style["lw"])
    _poly(ax, [(-0.10, -0.16), (0.10, -0.16), (0.10, 0.16), (-0.10, 0.16),
               (-0.10, -0.16)], style["color"], style["lw"], fill=False)
    _line(ax, 0.18, 0.0, 0.5, 0.0, style["color"], style["lw"])


def paint_res_lc(ax, style, params=None):
    """射频 LC 谐振器：方框内 L‖C（教材高频章节谐振回路盒）。"""
    _line(ax, -0.5, 0.0, -0.34, 0.0, style["color"], style["lw"])
    _poly(ax, [(-0.34, -0.30), (0.34, -0.30), (0.34, 0.30), (-0.34, 0.30),
               (-0.34, -0.30)], style["color"], style["lw"], fill=False)
    for idx in range(3):
        cx = -0.20 + 0.15 * idx
        _arc(ax, cx, 0.12, 0.075, 0.10, 0, 180, style["color"], style["lw"], samples=8)
    _line(ax, -0.14, -0.16, 0.14, -0.16, style["color"], style["lw"])
    _line(ax, -0.06, -0.24, -0.06, -0.08, style["color"], style["lw"])
    _line(ax, 0.06, -0.24, 0.06, -0.08, style["color"], style["lw"])
    _line(ax, 0.34, 0.0, 0.5, 0.0, style["color"], style["lw"])


def paint_jump(ax, style, params=None):
    """短路跳线：两焊点 + 跨接半弧。"""
    _line(ax, -0.5, 0.0, -0.16, 0.0, style["color"], style["lw"])
    _arc(ax, 0.0, 0.0, 0.16, 0.16, 0, 180, style["color"], style["lw"], samples=10)
    _line(ax, 0.16, 0.0, 0.5, 0.0, style["color"], style["lw"])
    _dot(ax, -0.16, 0.0, style["color"])
    _dot(ax, 0.16, 0.0, style["color"])


def paint_saw(ax, style, params=None):
    """SAW 滤波器：方框 + SAW 标记（GB/T 4728.10 电信传输）。"""
    _poly(ax, [(-0.34, -0.26), (0.34, -0.26), (0.34, 0.26), (-0.34, 0.26),
               (-0.34, -0.26)], style["color"], style["lw"], fill=False)
    _text(ax, 0.0, 0.0, "SAW", style["color"], style["glyph_fs"] * 0.7)
    _line(ax, -0.5, 0.0, -0.34, 0.0, style["color"], style["lw"])
    _line(ax, 0.34, 0.0, 0.5, 0.0, style["color"], style["lw"])


def paint_vref(ax, style, params=None):
    """电压基准/带隙：方框 + V_REF（GB/T 4728.13 模拟元件）。"""
    _poly(ax, [(-0.34, -0.26), (0.34, -0.26), (0.34, 0.26), (-0.34, 0.26),
               (-0.34, -0.26)], style["color"], style["lw"], fill=False)
    _text(ax, 0.0, 0.0, "VREF", style["color"], style["glyph_fs"] * 0.62)
    _line(ax, -0.5, 0.0, -0.34, 0.0, style["color"], style["lw"])
    _line(ax, 0.34, 0.0, 0.5, 0.0, style["color"], style["lw"])


def paint_filter(ax, style, params=None):
    """有源滤波单元：方框 + HP/LP/BP（GB/T 4728.13）。"""
    mode = str((params or {}).get("mode") or "LP")
    _poly(ax, [(-0.34, -0.26), (0.34, -0.26), (0.34, 0.26), (-0.34, 0.26),
               (-0.34, -0.26)], style["color"], style["lw"], fill=False)
    _text(ax, 0.0, 0.0, str(mode), style["color"], style["glyph_fs"] * 0.7)
    _line(ax, -0.5, 0.0, -0.34, 0.0, style["color"], style["lw"])
    _line(ax, 0.34, 0.0, 0.5, 0.0, style["color"], style["lw"])


def paint_r_array(ax, style, params=None):
    """排阻：外框 + 4 只横向电阻，引脚与电阻逐行对齐（GB/T 4728.4）。"""
    _poly(ax, [(-0.42, -0.53), (0.42, -0.53), (0.42, 0.53), (-0.42, 0.53),
               (-0.42, -0.53)], style["color"], style["lw"], fill=False)
    for y in (0.45, 0.15, -0.15, -0.45):
        _line(ax, -0.6, y, -0.22, y, style["color"], style["lw"])
        _line(ax, 0.22, y, 0.6, y, style["color"], style["lw"])
        _poly(ax, [(-0.22, y - 0.065), (0.22, y - 0.065),
                   (0.22, y + 0.065), (-0.22, y + 0.065),
                   (-0.22, y - 0.065)], style["color"], style["lw"] * 0.85, fill=False)


def paint_transformer_rf(ax, style, params=None):
    """空心射频变压器/耦合线圈：双线圈无铁芯（GB/T 4728.6 耦合）。"""
    for sign in (-1, 1):
        cx = 0.20 * sign
        for idx in range(3):
            cy = -0.24 + 0.24 * idx
            _arc(ax, cx, cy, 0.14, 0.12, 0, 180, style["color"], style["lw"], samples=10)


def paint_diode_var(ax, style, params=None):
    """变容二极管：空心三角 + 竖杠 + 电容板（GB/T 4728.5）。"""
    paint_diode(ax, style)
    _line(ax, 0.30, -0.175, 0.30, 0.175, style["color"], style["lw"])


def paint_diode_tvs(ax, style, params=None):
    """双向稳压 TVS：两只稳压管背靠背（GB/T 4728.5）。"""
    _poly(ax, [(-0.18, 0.16), (-0.18, -0.16), (0.16, 0.0), (-0.18, 0.16)],
          style["color"], style["lw"], fill=False)
    _poly(ax, [(0.18, 0.16), (0.18, -0.16), (-0.16, 0.0), (0.18, 0.16)],
          style["color"], style["lw"], fill=False)
    _line(ax, -0.32, -0.16, -0.32, 0.16, style["color"], style["lw"])
    _line(ax, -0.32, 0.16, -0.24, 0.24, style["color"], style["lw"])
    _line(ax, 0.32, -0.16, 0.32, 0.16, style["color"], style["lw"])
    _line(ax, 0.32, -0.16, 0.24, -0.24, style["color"], style["lw"])
    _line(ax, -0.5, 0.0, -0.32, 0.0, style["color"], style["lw"])
    _line(ax, 0.32, 0.0, 0.5, 0.0, style["color"], style["lw"])


def paint_diac(ax, style, params=None):
    """双向触发二极管 DIAC：两只二极管反向串联 + 中间竖杠（GB/T 4728.5）。"""
    _poly(ax, [(-0.34, 0.14), (-0.34, -0.14), (0.0, 0.0), (-0.34, 0.14)],
          style["color"], style["lw"], fill=False)
    _poly(ax, [(0.34, 0.14), (0.34, -0.14), (0.0, 0.0), (0.34, 0.14)],
          style["color"], style["lw"], fill=False)
    _line(ax, -0.16, -0.18, -0.16, 0.18, style["color"], style["lw"])
    _line(ax, 0.16, -0.18, 0.16, 0.18, style["color"], style["lw"])
    _line(ax, -0.5, 0.0, -0.34, 0.0, style["color"], style["lw"])
    _line(ax, 0.34, 0.0, 0.5, 0.0, style["color"], style["lw"])


def paint_scr(ax, style, params=None):
    """晶闸管 SCR（垂直画法：A 上 K 下 G 左）：空心三角 + 栅极斜线。"""
    _line(ax, 0.0, 0.5, 0.0, 0.30, style["color"], style["lw"])
    _poly(ax, [(-0.24, 0.30), (0.24, 0.30), (0.0, -0.06), (-0.24, 0.30)],
          style["color"], style["lw"], fill=False)
    _line(ax, -0.24, -0.06, 0.24, -0.06, style["color"], style["lw"])
    _line(ax, 0.0, -0.06, 0.0, -0.5, style["color"], style["lw"])
    _line(ax, -0.5, -0.22, -0.10, -0.22, style["color"], style["lw"])
    _line(ax, -0.10, -0.22, 0.10, -0.22, style["color"], style["lw"] * 1.2)


def paint_triac(ax, style, params=None):
    """双向晶闸管 TRIAC：两只反向 SCR 并联 + 公共门（GB/T 4728.5）。"""
    _poly(ax, [(-0.24, 0.30), (0.24, 0.30), (0.0, -0.02), (-0.24, 0.30)],
          style["color"], style["lw"], fill=False)
    _poly(ax, [(-0.24, -0.30), (0.24, -0.30), (0.0, 0.02), (-0.24, -0.30)],
          style["color"], style["lw"], fill=False)
    _line(ax, -0.24, -0.02, 0.24, -0.02, style["color"], style["lw"])
    _line(ax, -0.24, 0.02, 0.24, 0.02, style["color"], style["lw"])
    _line(ax, 0.0, 0.30, 0.0, 0.5, style["color"], style["lw"])
    _line(ax, 0.0, -0.30, 0.0, -0.5, style["color"], style["lw"])
    _line(ax, -0.5, -0.22, -0.08, -0.22, style["color"], style["lw"])
    _line(ax, -0.08, -0.22, 0.08, -0.22, style["color"], style["lw"] * 1.2)


def paint_igbt(ax, style, params=None):
    """IGBT：绝缘栅 + 电导调制沟道（GB/T 4728.5，栅极双杠）。"""
    _line(ax, -1.0, 0.0, -0.45, 0.0, style["color"], style["lw"])
    _line(ax, -0.45, -0.42, -0.45, 0.42, style["color"], style["lw"] * 1.2)
    _line(ax, -0.20, -0.42, -0.20, 0.42, style["color"], style["lw"] * 1.4)
    _line(ax, 0.0, 1.0, 0.0, 0.28, style["color"], style["lw"])
    _line(ax, -0.20, 0.28, 0.0, 0.28, style["color"], style["lw"])
    _line(ax, 0.0, -1.0, 0.0, -0.34, style["color"], style["lw"])
    _line(ax, -0.20, -0.34, 0.0, -0.34, style["color"], style["lw"])
    # 发射极箭头直接画在发射极引线上（原先的悬空空心三角与引线不相连）
    _arrow_head(ax, (0.0, -0.34), (0.0, -1.0), style["color"], style["lw"],
                size=0.16, fill=True, at=0.32)


def paint_bjt_photo(ax, style, params=None):
    """光电三极管：npn + 两束入射光箭头（GB/T 4728.5）。"""
    paint_bjt(ax, style)
    for dx in (0.0, 0.14):
        _line(ax, -0.62 + dx, 0.66, -0.44 + dx, 0.48, style["color"], style["lw"])
        _arrow_head(ax, (-0.62 + dx, 0.66), (-0.40 + dx, 0.44), style["color"],
                    style["lw"], size=0.10, fill=False, at=0.9)


def paint_mos_depl(ax, style, params=None, pmos=False):
    """耗尽型 MOS：沟道实线 + 沟道中部衬底箭头（GB/T 4728.5；N 沟道箭头朝内）。"""
    _line(ax, -1.0, 0.0, -0.45, 0.0, style["color"], style["lw"])
    _line(ax, -0.45, -0.42, -0.45, 0.42, style["color"], style["lw"] * 1.2)
    _line(ax, -0.20, -0.42, -0.20, 0.42, style["color"], style["lw"] * 1.4)
    _line(ax, 0.0, 1.0, 0.0, 0.28, style["color"], style["lw"])
    _line(ax, -0.20, 0.28, 0.0, 0.28, style["color"], style["lw"])
    _line(ax, 0.0, -1.0, 0.0, -0.28, style["color"], style["lw"])
    _line(ax, -0.20, -0.28, 0.0, -0.28, style["color"], style["lw"])
    if pmos:
        _arrow_head(ax, (-0.20, 0.0), (0.0, 0.0), style["color"],
                    style["lw"], size=0.15, fill=False, at=0.2)
    else:
        _arrow_head(ax, (0.0, 0.0), (-0.20, 0.0), style["color"],
                    style["lw"], size=0.15, fill=False, at=0.2)


def paint_mos_depl_p(ax, style, params=None):
    paint_mos_depl(ax, style, pmos=True)


def paint_tg(ax, style, params=None):
    """传输门 TG：对顶双三角 + 上下控制端（阎石《数字电子技术基础》TG 画法）。"""
    _poly(ax, [(-0.34, 0.30), (-0.34, -0.30), (0.0, 0.0), (-0.34, 0.30)],
          style["color"], style["lw"], fill=False)
    _poly(ax, [(0.34, 0.30), (0.34, -0.30), (0.0, 0.0), (0.34, 0.30)],
          style["color"], style["lw"], fill=False)
    _line(ax, -0.5, 0.0, -0.34, 0.0, style["color"], style["lw"])
    _line(ax, 0.34, 0.0, 0.5, 0.0, style["color"], style["lw"])
    _line(ax, -0.17, 0.15, -0.17, 0.44, style["color"], style["lw"])
    _line(ax, 0.17, -0.15, 0.17, -0.44, style["color"], style["lw"])
    _text(ax, -0.17, 0.56, "C", style["color"], style["glyph_fs"] * 0.7)
    _text(ax, 0.17, -0.56, "C" + chr(772), style["color"], style["glyph_fs"] * 0.7)


def paint_diff(ax, style, params=None):
    """差分放大器：三角 + A_d（GB/T 4728.13）。"""
    paint_opamp(ax, style, params)
    _text(ax, 0.10, 0.0, "A$_d$", style["color"], style["glyph_fs"] * 0.8)


def paint_cmp(ax, style, params=None):
    """比较器：三角 + 输出侧数字菱形/小三角（GB/T 4728.13）。"""
    paint_opamp(ax, style, params)
    _poly(ax, [(0.28, -0.14), (0.52, 0.0), (0.28, 0.14), (0.28, -0.14)],
          style["color"], style["lw"], fill=False)


def paint_mult(ax, style, params=None):
    """模拟乘法器：方框 + ×（GB/T 4728.13）。"""
    _poly(ax, [(-0.42, -0.42), (0.42, -0.42), (0.42, 0.42), (-0.42, 0.42),
               (-0.42, -0.42)], style["color"], style["lw"], fill=False)
    _text(ax, 0.0, 0.0, "×", style["color"], style["glyph_fs"])
    _line(ax, -0.5, 0.24, -0.42, 0.24, style["color"], style["lw"])
    _line(ax, -0.5, -0.24, -0.42, -0.24, style["color"], style["lw"])
    _line(ax, 0.42, 0.0, 0.5, 0.0, style["color"], style["lw"])


def _digital_box(ax, style, mark, in_names, out_names):
    """数字块通用：矩形 + 左侧输入名 + 右侧输出名 + 中央标记（GB/T 4728.12）。"""
    _poly(ax, [(-0.60, -0.80), (0.60, -0.80), (0.60, 0.80), (-0.60, 0.80),
               (-0.60, -0.80)], style["color"], style["lw"])
    _text(ax, 0.0, 0.55, mark, style["color"], style["glyph_fs"] * 0.7)
    span = max(len(in_names), len(out_names))
    for idx, name in enumerate(in_names):
        y = 0.30 - 1.1 * idx / max(span - 1, 1)
        _text(ax, -0.34, y, str(name), style["color"], style["glyph_fs"] * 0.6)
    for idx, name in enumerate(out_names):
        y = 0.30 - 1.1 * idx / max(span - 1, 1)
        _text(ax, 0.34, y, str(name), style["color"], style["glyph_fs"] * 0.6)


def paint_dlatch(ax, style, params=None):
    _digital_box(ax, style, "DL", ("D", "EN"), ("Q", "Q" + chr(772)))


def paint_tff(ax, style, params=None):
    _digital_box(ax, style, "T", ("T", "CLK"), ("Q", "Q" + chr(772)))


def paint_rslatch(ax, style, params=None):
    _digital_box(ax, style, "RS", ("S*", "R*"), ("Q", "Q" + chr(772)))


def paint_dec(ax, style, params=None):
    _digital_box(ax, style, "DEC", ("A$_0$", "A$_1$", "A$_2$"),
                 ("Y$_0$", "Y$_1$", "Y$_2$", "Y$_3$"))


def paint_enc(ax, style, params=None):
    _digital_box(ax, style, "ENC", ("I$_0$", "I$_1$", "I$_2$", "I$_3$"),
                 ("Y$_0$", "Y$_1$"))


def paint_ha(ax, style, params=None):
    _digital_box(ax, style, "HA", ("A", "B"), ("S", "C$_o$"))


def paint_fa(ax, style, params=None):
    _digital_box(ax, style, "FA", ("A", "B", "C$_i$"), ("S", "C$_o$"))


def paint_srg(ax, style, params=None):
    _digital_box(ax, style, "SRG", ("SER", "CLK", "CLR"), ("Q$_A$", "Q$_B$"))


def paint_mixer_ring(ax, style, params=None):
    """环形混频器（简绘）：圆环 × 四管对 + 文字（教材高频混频章节）。"""
    _circle(ax, 0.0, 0.0, 0.30, style["color"], style["lw"], fill=False)
    _text(ax, 0.0, 0.0, "×", style["color"], style["glyph_fs"])
    _line(ax, -0.5, 0.0, -0.30, 0.0, style["color"], style["lw"])
    _line(ax, -0.5, 0.24, -0.30, 0.10, style["color"], style["lw"])
    _line(ax, 0.30, 0.0, 0.5, 0.0, style["color"], style["lw"])


def paint_header(ax, style, params=None):
    """单排接插件 Header：外框 + 下缘引脚（GB/T 4728.13 连接件）。"""
    _poly(ax, [(-0.42, -0.10), (0.42, -0.10), (0.42, 0.30), (-0.42, 0.30),
               (-0.42, -0.10)], style["color"], style["lw"], fill=False)
    n = int((params or {}).get("n") or 4)
    for idx in range(n):
        x = -0.30 + 0.60 * idx / max(n - 1, 1)
        _line(ax, x, -0.10, x, -0.34, style["color"], style["lw"])


def paint_inductor_var(ax, style, params=None):
    """可调电感：线圈 + 斜箭头（GB/T 4728.4 可变性限定）。"""
    paint_inductor(ax, style)
    _line(ax, -0.28, 0.30, 0.28, 0.06, style["color"], style["lw"])
    _arrow_head(ax, (-0.28, 0.30), (0.28, 0.06), style["color"], style["lw"],
                size=0.10, fill=False, at=0.95)


# ---------------------------------------------------------------------------
# v1.8.6：八类 P1 符号正画（GB/T 4728 分部依据见 STD_REF）
# ---------------------------------------------------------------------------
def _dashed_line(ax, x1, y1, x2, y2, color, lw, dash=(3.0, 2.0)):
    """虚线（机械联动等）：线型走 plot kwargs，_Ax 包装层原样透传。"""
    ax.plot([x1, x2], [y1, y2], color=color, lw=lw,
            linestyle=(0, dash), solid_capstyle="butt")


def paint_opto(ax, style, params=None):
    """光耦合器：左 LED + 右光敏三极管 + 中间双隔离线（GB/T 4728.5）。

    引脚：A/K 左侧（LED 阳极/阴极），C/E 右侧（光敏管集电极/发射极）。
    两耦合箭头（实心）由 LED 指向隔离边界；隔离线为两条平行竖线。
    """
    c, lw, fs = style["color"], style["lw"], style["glyph_fs"]
    # --- 左：LED（竖放，A 上 K 下）---
    _line(ax, -1.0, 0.5, -0.72, 0.5, c, lw)
    _line(ax, -0.72, 0.5, -0.72, 0.26, c, lw)
    _poly(ax, [(-0.90, 0.26), (-0.54, 0.26), (-0.72, -0.02), (-0.90, 0.26)],
          c, lw, fill=False)
    _line(ax, -0.90, -0.04, -0.54, -0.04, c, lw)
    _line(ax, -0.72, -0.04, -0.72, -0.5, c, lw)
    _line(ax, -0.72, -0.5, -1.0, -0.5, c, lw)
    # 两条向右的发射箭头（实心箭羽）
    for yy in (0.32, 0.14):
        _line(ax, -0.50, yy, -0.24, yy, c, lw)
        _arrow_head(ax, (-0.50, yy), (-0.20, yy), c, lw,
                    size=0.11, fill=True, at=0.92)
    # --- 中间：双隔离线（两条平行竖线，不与其他线共端）---
    _line(ax, -0.12, -0.62, -0.12, 0.62, c, lw)
    _line(ax, -0.05, -0.62, -0.05, 0.62, c, lw)
    # --- 右：光敏三极管（基极悬空不引出；C 上 E 下，E 带箭头）---
    _line(ax, 0.18, -0.30, 0.18, 0.30, c, lw * 1.3)
    _line(ax, 0.18, 0.14, 0.45, 0.34, c, lw)
    _line(ax, 0.45, 0.34, 0.45, 0.5, c, lw)
    _line(ax, 0.45, 0.5, 1.0, 0.5, c, lw)
    _line(ax, 0.18, -0.14, 0.45, -0.34, c, lw)
    _line(ax, 0.45, -0.34, 0.45, -0.5, c, lw)
    _line(ax, 0.45, -0.5, 1.0, -0.5, c, lw)
    _arrow_head(ax, (0.18, -0.14), (0.45, -0.34), c, lw,
                size=0.12, fill=True, at=0.75)


def paint_ota(ax, style, params=None):
    """跨导运算放大器：三角 + 输出电流源箭头 + 偏置端 Iabc（GB/T 4728.13）。"""
    c, lw, fs = style["color"], style["lw"], style["glyph_fs"]
    _poly(ax, [(-1.0, 1.0), (-1.0, -1.0), (0.85, 0.0), (-1.0, 1.0)],
          c, lw, fill=False)
    _line(ax, 0.85, 0.0, 1.0, 0.0, c, lw)
    # 输入极性：+ 上、− 下（用线段画，不依赖字体）
    _line(ax, -0.82, 0.45, -0.62, 0.45, c, lw)
    _line(ax, -0.72, 0.35, -0.72, 0.55, c, lw)
    _line(ax, -0.82, -0.42, -0.62, -0.42, c, lw)
    # 输出电流源标志：输出口内侧实心箭头
    _line(ax, 0.35, 0.0, 0.72, 0.0, c, lw)
    _arrow_head(ax, (0.35, 0.0), (0.74, 0.0), c, lw,
                size=0.13, fill=True, at=0.96)
    # 偏置端 Iabc：从三角下边引出到 bbox 下沿
    _line(ax, 0.0, -0.459, 0.0, -1.0, c, lw)
    _text(ax, 0.10, 0.28, "$g_m$", c, fs * 0.85)


def paint_hall(ax, style, params=None):
    """霍尔元件：矩形薄片 + 内部 H；激励端一对、霍尔输出端一对（GB/T 4728.6）。"""
    c, lw, fs = style["color"], style["lw"], style["glyph_fs"]
    _poly(ax, [(-0.60, -0.35), (0.60, -0.35), (0.60, 0.35), (-0.60, 0.35),
               (-0.60, -0.35)], c, lw, fill=False)
    # 引脚在 bbox 上下沿 y=±0.5，经竖短段接到薄片角（y=±0.35）
    for yy, py in ((0.5, 0.35), (-0.5, -0.35)):
        _line(ax, -1.0, yy, -0.60, yy, c, lw)
        _line(ax, -0.60, yy, -0.60, py, c, lw)
        _line(ax, 0.60, py, 0.60, yy, c, lw)
        _line(ax, 0.60, yy, 1.0, yy, c, lw)
    _text(ax, 0.0, 0.0, "H", c, fs * 1.15, weight="bold")


def paint_relay(ax, style, params=None):
    """继电器：线圈长条 + 闸刀触点 + 机械联动虚线（GB/T 4728.7）。

    线圈在左（矩形长条，非电感圆弧），触点在右：COM 在下，NO 在上，NC 在中。
    """
    c, lw, fs = style["color"], style["lw"], style["glyph_fs"]
    # 线圈：矩形长条（竖放）+ 两端引线
    _poly(ax, [(-0.95, -0.50), (-0.55, -0.50), (-0.55, 0.50), (-0.95, 0.50),
               (-0.95, -0.50)], c, lw, fill=False)
    _line(ax, -1.0, 0.5, -0.95, 0.5, c, lw)
    _line(ax, -1.0, -0.5, -0.95, -0.5, c, lw)
    # 机械联动：线圈→触点组的虚线
    _dashed_line(ax, -0.55, 0.0, 0.55, 0.0, c, lw)
    # 触点：COM 引线 + 闸刀
    _line(ax, 1.0, -0.5, 0.72, -0.5, c, lw)
    _line(ax, 0.72, -0.5, 0.95, 0.14, c, lw)
    _dot(ax, 0.72, -0.5, c)
    # NO 触点（上路）：引线 + 短斜触片
    _line(ax, 1.0, 0.5, 0.98, 0.5, c, lw)
    _line(ax, 0.98, 0.5, 0.86, 0.38, c, lw)
    _dot(ax, 0.98, 0.5, c)
    # NC 触点（中路）：引线 + 短斜触片
    _line(ax, 1.0, 0.0, 0.94, 0.0, c, lw)
    _line(ax, 0.94, 0.0, 0.86, 0.14, c, lw)
    _dot(ax, 0.94, 0.0, c)


def paint_resonator(ax, style, params=None):
    """陶瓷谐振器：两极板 + 中间横向压电片（GB/T 4728.4）。

    与 C 的区别 = 极板之间有矩形；与 XTAL 的区别 = 中间矩形横放（宽>高），
    XTAL 的中间矩形竖放。
    """
    c, lw = style["color"], style["lw"]
    _line(ax, -0.5, 0.0, -0.20, 0.0, c, lw)
    _line(ax, -0.20, -0.28, -0.20, 0.28, c, lw)
    _line(ax, 0.20, -0.28, 0.20, 0.28, c, lw)
    _poly(ax, [(-0.16, -0.12), (0.16, -0.12), (0.16, 0.12), (-0.16, 0.12),
               (-0.16, -0.12)], c, lw, fill=False)
    _line(ax, 0.20, 0.0, 0.5, 0.0, c, lw)


def paint_motor(ax, style, params=None):
    """直流电动机：圆 + 圆内 M + 极性标记（GB/T 4728.6）。"""
    c, lw, fs = style["color"], style["lw"], style["glyph_fs"]
    _circle(ax, 0.0, 0.0, 0.42, c, lw)
    _line(ax, -0.5, 0.0, -0.42, 0.0, c, lw)
    _line(ax, 0.42, 0.0, 0.5, 0.0, c, lw)
    _text(ax, 0.0, 0.02, "M", c, fs * 1.25, weight="bold")
    # 直流电机端子极性：左上 +，右上 −（短线段）
    _line(ax, -0.30, 0.30, -0.18, 0.30, c, lw)
    _line(ax, -0.24, 0.24, -0.24, 0.36, c, lw)
    _line(ax, 0.18, 0.30, 0.30, 0.30, c, lw)


def paint_stepper(ax, style, params=None):
    """步进电动机：圆 + M + 阶梯记号（GB/T 4728.6）。"""
    c, lw, fs = style["color"], style["lw"], style["glyph_fs"]
    _circle(ax, 0.0, 0.0, 0.45, c, lw)
    _text(ax, 0.0, 0.14, "M", c, fs * 1.15, weight="bold")
    # 步进记号：圆内下部的三级阶梯
    y0 = -0.30
    for idx in range(3):
        x = -0.30 + 0.14 * idx
        _line(ax, x, y0, x + 0.12, y0, c, lw)
        _line(ax, x + 0.12, y0, x + 0.12, y0 + 0.10, c, lw)
        y0 += 0.10
    # 四端引线：引脚在 (±0.5, ±0.5)，折向圆边
    for sy in (1.0, -1.0):
        _line(ax, -0.5, 0.5 * sy, -0.32, 0.5 * sy, c, lw)
        _line(ax, -0.32, 0.5 * sy, -0.32, 0.32 * sy, c, lw)
        _line(ax, 0.32, 0.5 * sy, 0.5, 0.5 * sy, c, lw)
        _line(ax, 0.32, 0.32 * sy, 0.32, 0.5 * sy, c, lw)


def paint_thermistor(ax, style, params=None):
    """热敏电阻：电阻方框 + 斜穿线 + 温度标识（GB/T 4728.4）。

    params["type"]="PTC" 时画 +t°；缺省 NTC 画 −t°。
    """
    c, lw, fs = style["color"], style["lw"], style["glyph_fs"]
    _poly(ax, [(-0.40, -0.20), (0.40, -0.20), (0.40, 0.20), (-0.40, 0.20),
               (-0.40, -0.20)], c, lw, fill=False)
    _line(ax, -0.5, 0.0, -0.40, 0.0, c, lw)
    _line(ax, 0.40, 0.0, 0.5, 0.0, c, lw)
    # 斜穿方框（IEC 热敏限定符号），并在左下加折角短横
    _line(ax, -0.48, -0.32, 0.42, 0.30, c, lw)
    _line(ax, -0.48, -0.32, -0.58, -0.32, c, lw)
    mark = "+t°" if str((params or {}).get("type", "")).upper() == "PTC" else "-t°"
    _text(ax, 0.02, 0.33, mark, c, fs * 0.85)


# ---------------------------------------------------------------------------
# v1.8.6 附带 8 类常用符号（任务书 S1 要求注册表补足 104 键）
# ---------------------------------------------------------------------------
def paint_battery(ax, style, params=None):
    """电池组：多组长/短极板（GB/T 4728.3）。"""
    c, lw = style["color"], style["lw"]
    _line(ax, -0.5, 0.0, -0.32, 0.0, c, lw)
    _line(ax, 0.32, 0.0, 0.5, 0.0, c, lw)
    for x, half in ((-0.32, 0.30), (-0.22, 0.15), (-0.08, 0.30),
                    (0.02, 0.15), (0.14, 0.30), (0.24, 0.15)):
        _line(ax, x, -half, x, half, c, lw)


def paint_speaker(ax, style, params=None):
    """扬声器：音圈方 + 锥盆 + 右侧两声波弧（GB/T 4728.10）。"""
    c, lw = style["color"], style["lw"]
    _line(ax, -0.5, 0.0, -0.22, 0.0, c, lw)
    _line(ax, 0.22, 0.0, 0.5, 0.0, c, lw)
    _poly(ax, [(-0.22, -0.14), (-0.03, -0.14), (0.22, -0.36), (0.22, 0.36),
               (-0.03, 0.14), (-0.22, 0.14), (-0.22, -0.14)],
          c, lw, fill=False)
    _arc(ax, 0.22, 0.0, 0.10, 0.22, -55, 55, c, lw, samples=12)
    _arc(ax, 0.22, 0.0, 0.16, 0.32, -55, 55, c, lw, samples=14)


def paint_mic(ax, style, params=None):
    """传声器：话筒圆 + 内部竖杆 + 左侧两声波弧（GB/T 4728.10）。"""
    c, lw = style["color"], style["lw"]
    _line(ax, -0.5, 0.0, -0.24, 0.0, c, lw)
    _line(ax, 0.24, 0.0, 0.5, 0.0, c, lw)
    _circle(ax, 0.0, 0.0, 0.22, c, lw)
    _line(ax, 0.0, -0.22, 0.0, 0.22, c, lw)
    _arc(ax, -0.24, 0.0, 0.10, 0.20, 125, 235, c, lw, samples=12)
    _arc(ax, -0.24, 0.0, 0.16, 0.30, 125, 235, c, lw, samples=14)


def paint_photoresistor(ax, style, params=None):
    """光敏电阻：电阻方框 + 两支入射光箭头（GB/T 4728.5）。"""
    c, lw = style["color"], style["lw"]
    _poly(ax, [(-0.35, -0.15), (0.35, -0.15), (0.35, 0.15), (-0.35, 0.15),
               (-0.35, -0.15)], c, lw, fill=False)
    _line(ax, -0.5, 0.0, -0.35, 0.0, c, lw)
    _line(ax, 0.35, 0.0, 0.5, 0.0, c, lw)
    for dx in (0.0, 0.16):
        _line(ax, -0.48 + dx, 0.32, -0.24 + dx, 0.08, c, lw)
        _arrow_head(ax, (-0.48 + dx, 0.32), (-0.22 + dx, 0.06), c, lw,
                    size=0.10, fill=True, at=0.95)


def paint_thermocouple(ax, style, params=None):
    """热电偶：两种导体在热端汇于一点，结点实心（GB/T 4728.6）。"""
    c, lw = style["color"], style["lw"]
    _line(ax, -0.5, 0.0, -0.30, 0.0, c, lw)
    _line(ax, -0.30, 0.0, -0.05, 0.22, c, lw)
    _line(ax, -0.30, 0.0, -0.05, -0.22, c, lw)
    _line(ax, -0.05, 0.22, 0.20, 0.0, c, lw)
    _line(ax, -0.05, -0.22, 0.20, 0.0, c, lw)
    _line(ax, 0.20, 0.0, 0.5, 0.0, c, lw)
    # 热端结点：实心小菱形（不用 marker，保证墨迹层可解析）
    _poly(ax, [(0.20, -0.05), (0.25, 0.0), (0.20, 0.05), (0.15, 0.0),
               (0.20, -0.05)], c, lw, fill=True)


def paint_spark_gap(ax, style, params=None):
    """放电间隙：两枚对顶空心三角电极，中间留弧隙（GB/T 4728.7）。"""
    c, lw = style["color"], style["lw"]
    _line(ax, -0.5, 0.0, -0.28, 0.0, c, lw)
    _line(ax, 0.28, 0.0, 0.5, 0.0, c, lw)
    _poly(ax, [(-0.28, -0.20), (-0.28, 0.20), (-0.04, 0.0), (-0.28, -0.20)],
          c, lw, fill=False)
    _poly(ax, [(0.28, -0.20), (0.28, 0.20), (0.04, 0.0), (0.28, -0.20)],
          c, lw, fill=False)


def paint_delay_line(ax, style, params=None):
    """延迟线：方框内一级阶跃波形（GB/T 4728.10）。"""
    c, lw = style["color"], style["lw"]
    _poly(ax, [(-0.38, -0.22), (0.38, -0.22), (0.38, 0.22), (-0.38, 0.22),
               (-0.38, -0.22)], c, lw, fill=False)
    _line(ax, -0.5, 0.0, -0.38, 0.0, c, lw)
    _line(ax, 0.38, 0.0, 0.5, 0.0, c, lw)
    _poly(ax, [(-0.24, -0.10), (0.0, -0.10), (0.0, 0.10), (0.24, 0.10)],
          c, lw)


def paint_attenuator(ax, style, params=None):
    """衰减器：方框内斜向衰减箭头（GB/T 4728.10）。"""
    c, lw = style["color"], style["lw"]
    _poly(ax, [(-0.38, -0.22), (0.38, -0.22), (0.38, 0.22), (-0.38, 0.22),
               (-0.38, -0.22)], c, lw, fill=False)
    _line(ax, -0.5, 0.0, -0.38, 0.0, c, lw)
    _line(ax, 0.38, 0.0, 0.5, 0.0, c, lw)
    _line(ax, -0.20, -0.12, 0.14, 0.10, c, lw)
    _arrow_head(ax, (-0.20, -0.12), (0.18, 0.12), c, lw,
                size=0.10, fill=True, at=0.98)


# ---------------------------------------------------------------------------
# 注册表
# ---------------------------------------------------------------------------
REGISTRY = {}
# v1.8.6：最后 8 个 P1 插槽全部转正（任务书 v1.8.6 §0）——P1 插槽清空。
P1_SLOTS = {}


def _register(kind, symbol):
    REGISTRY[kind] = symbol


# 模拟 2 端件（v1.7.6 增补 FUSE/LAMP——此前只有 tikz 映射、注册表缺失导致
# grid KeyError；新增 11 类无源/半导体两端件见 §3.5）
for kind, painter, thick in [
    ("R", paint_resistor, 0.35), ("R_pot", paint_resistor_pot, 0.62),
    ("C", paint_capacitor, 0.35), ("C_pol", paint_capacitor_pol, 0.45),
    ("L", paint_inductor, 0.25), ("L_core", paint_inductor_core, 0.52),
    ("D", paint_diode, 0.35), ("D_zener", paint_diode_zener, 0.52),
    ("D_led", paint_diode_led, 0.62), ("D_schottky", paint_diode_schottky, 0.35),
    ("V", paint_source_v, 1.0), ("VAC", paint_source_vac, 1.0),
    ("I", paint_source_i, 1.0),
    ("SW", paint_switch, 0.55), ("SW_push", paint_switch_push, 0.85),
    ("FUSE", paint_fuse, 0.28), ("LAMP", paint_lamp, 0.70),
    ("L_var", paint_inductor_var, 0.30), ("D_var", paint_diode_var, 0.52),
    ("D_photo", paint_diode_photo, 0.62), ("D_tvs", paint_diode_tvs, 0.52),
    ("DIAC", paint_diac, 0.35), ("XTAL", paint_xtal, 0.56),
    ("RES_LC", paint_res_lc, 0.60), ("JUMP", paint_jump, 0.35)]:
    _register(kind, _two_term(kind, painter, thick))

# v1.8.6：八类 P1 符号转正（单一符号键，一次画出完整图形）。
_register("OPTO", Symbol("OPTO",
                         [("A", -1.0, 0.5), ("K", -1.0, -0.5),
                          ("C", 1.0, 0.5), ("E", 1.0, -0.5)],
                         (-1.0, -0.75, 1.0, 0.75), paint_opto,
                         groups=(("A", "K"), ("C", "E"))))
_register("OTA", Symbol("OTA",
                        [("inp", -1.0, 0.5), ("inn", -1.0, -0.5),
                         ("out", 1.0, 0.0), ("iabc", 0.0, -1.0)],
                        (-1.0, -1.0, 1.0, 1.0), paint_ota))
_register("HALL", Symbol("HALL",
                         [("vcc", -1.0, 0.5), ("gnd", -1.0, -0.5),
                          ("out+", 1.0, 0.5), ("out-", 1.0, -0.5)],
                         (-1.0, -0.5, 1.0, 0.5), paint_hall))
_register("RELAY", Symbol("RELAY",
                          [("coil+", -1.0, 0.5), ("coil-", -1.0, -0.5),
                           ("com", 1.0, -0.5), ("no", 1.0, 0.5), ("nc", 1.0, 0.0)],
                          (-1.0, -0.75, 1.0, 0.75), paint_relay))
_register("RESONATOR", Symbol("RESONATOR",
                              [("1", -0.5, 0.0), ("2", 0.5, 0.0)],
                              (-0.5, -0.3, 0.5, 0.3), paint_resonator))
_register("MOTOR", Symbol("MOTOR",
                          [("+", -0.5, 0.0), ("-", 0.5, 0.0)],
                          (-0.5, -0.42, 0.5, 0.42), paint_motor))
_register("STEPPER", Symbol("STEPPER",
                            [("a", -0.5, 0.5), ("a'", -0.5, -0.5),
                             ("b", 0.5, 0.5), ("b'", 0.5, -0.5)],
                            (-0.5, -0.5, 0.5, 0.5), paint_stepper))
_register("THERMISTOR", Symbol("THERMISTOR",
                               [("1", -0.5, 0.0), ("2", 0.5, 0.0)],
                               (-0.5, -0.35, 0.5, 0.35), paint_thermistor))

# v1.8.6 附带 8 类常用符号（注册表 96 → 104）
for kind, painter, thick in [
    ("BATTERY", paint_battery, 0.60), ("SPEAKER", paint_speaker, 0.84),
    ("MIC", paint_mic, 0.60), ("PHOTORESISTOR", paint_photoresistor, 0.70),
    ("THERMOCOUPLE", paint_thermocouple, 0.60), ("SPARK_GAP", paint_spark_gap, 0.40),
    ("DELAY_LINE", paint_delay_line, 0.44), ("ATTENUATOR", paint_attenuator, 0.44)]:
    _register(kind, _two_term(kind, painter, thick))

_register("ground", Symbol("ground", [("1", 0, 0.5)], (-0.5, -0.5, 0.5, 0.5), paint_ground))
_register("port", Symbol("port", [("1", 0.3, 0.0)], (-0.5, -0.5, 0.5, 0.5), paint_port))

# 三端（6）：B16 块约定，端子 = 块边界中点，bbox = (-1,-1,1,1)
_register("Q_npn", Symbol("Q_npn", [("B", -1.0, 0), ("C", 0.0, 1.0), ("E", 0.0, -1.0)],
                          (-1.0, -1.0, 1.0, 1.0), paint_bjt))
_register("Q_pnp", Symbol("Q_pnp", [("B", -1.0, 0), ("C", 0.0, 1.0), ("E", 0.0, -1.0)],
                          (-1.0, -1.0, 1.0, 1.0), paint_bjt_pnp))
_register("M_nmos", Symbol("M_nmos", [("G", -1.0, 0), ("D", 0.0, 1.0), ("S", 0.0, -1.0)],
                           (-1.0, -1.0, 1.0, 1.0), paint_mos))
_register("M_pmos", Symbol("M_pmos", [("G", -1.0, 0), ("D", 0.0, 1.0), ("S", 0.0, -1.0)],
                           (-1.0, -1.0, 1.0, 1.0), paint_mos_pmos))
_register("J_njfet", Symbol("J_njfet", [("G", -1.0, 0), ("D", 0.0, 1.0), ("S", 0.0, -1.0)],
                            (-1.0, -1.0, 1.0, 1.0), paint_jfet))
_register("J_pjfet", Symbol("J_pjfet", [("G", -1.0, 0), ("D", 0.0, 1.0), ("S", 0.0, -1.0)],
                            (-1.0, -1.0, 1.0, 1.0), paint_jfet_pjfet))

# 运放/受控源（4）
_register("U", Symbol("U", [("in1", -1.0, 1.0), ("in2", -1.0, -1.0), ("out", 1.0, 0.0)],
                      (-1.0, -1.0, 1.0, 1.0), paint_opamp))
# B21-3：G 改两端件（菱形+箭头，2 节点 VCCS 走 to[]/to[cI] 通道；
# 4 节点受控源块形保留在 E/F）。bbox 覆盖菱形（±0.42）供 lint/标签用。
_register("G", _two_term("G", paint_source_controlled, 0.84))
_register("E", Symbol("E", [("out1", 0, 0.5), ("out2", 0, -0.5),
                            ("ctrl1", -0.5, 0), ("ctrl2", 0.5, 0)],
                       (-0.42, -0.5, 0.42, 0.5), paint_dependent_e))
_register("F", Symbol("F", [("out1", 0, 0.5), ("out2", 0, -0.5),
                            ("ctrl1", -0.5, 0), ("ctrl2", 0.5, 0)],
                       (-0.42, -0.5, 0.42, 0.5), paint_dependent_f))

# 数字/框图（19）
_register("AND", Symbol("AND", _block_pins(["in1", "in2"], ["out"]),
                        (-0.55, -0.40, 0.64, 0.40), _gate_painter("&")))
_register("OR", Symbol("OR", _block_pins(["in1", "in2"], ["out"]),
                       (-0.55, -0.40, 0.64, 0.40), _gate_painter("≥1")))
_register("NOT", Symbol("NOT", _block_pins(["in"], ["out"]),
                        (-0.55, -0.40, 0.64, 0.40), _gate_painter("1", bubble=True, inputs=1)))
_register("NAND", Symbol("NAND", _block_pins(["in1", "in2"], ["out"]),
                         (-0.55, -0.40, 0.64, 0.40), _gate_painter("&", bubble=True)))
_register("NOR", Symbol("NOR", _block_pins(["in1", "in2"], ["out"]),
                        (-0.55, -0.40, 0.64, 0.40), _gate_painter("≥1", bubble=True)))
_register("XOR", Symbol("XOR", _block_pins(["in1", "in2"], ["out"]),
                        (-0.55, -0.40, 0.64, 0.40), _gate_painter("=1", extra_line=True)))
_register("XNOR", Symbol("XNOR", _block_pins(["in1", "in2"], ["out"]),
                         (-0.55, -0.40, 0.64, 0.40),
                         _gate_painter("=1", bubble=True, extra_line=True)))
_register("BUFFER", Symbol("BUFFER", _block_pins(["in"], ["out"]),
                           (-0.55, -0.40, 0.55, 0.40), paint_buffer))
_register("TRI", Symbol("TRI", _block_pins(["in"], ["out", "en"]),
                        (-0.55, -0.45, 0.55, 0.45), paint_tristate))
_register("SCHMITT", Symbol("SCHMITT", _block_pins(["in"], ["out"]),
                            (-0.55, -0.40, 0.55, 0.40), paint_schmitt))
_register("DFF", Symbol("DFF", [("d", -0.7, 0.42), ("clk", -0.7, -0.45),
                                ("q", 0.7, 0.42), ("qn", 0.7, -0.42)],
                        (-0.6, -0.8, 0.6, 0.8), paint_dff))
_register("JKFF", Symbol("JKFF", [("j", -0.7, 0.42), ("k", -0.7, -0.05), ("clk", -0.7, -0.55),
                                 ("q", 0.7, 0.42), ("qn", 0.7, -0.42)],
                         (-0.6, -0.8, 0.6, 0.8), paint_jkff))
_register("MUX", Symbol("MUX", [("d0", -0.7, 0.60), ("d1", -0.7, 0.20),
                                 ("d2", -0.7, -0.20), ("d3", -0.7, -0.60),
                                 ("s0", -0.3, -0.90), ("s1", 0.1, -0.90), ("y", 0.8, 0.0)],
                         (-0.75, -0.9, 0.75, 0.9), paint_mux))
_register("COUNTER", Symbol("COUNTER", [("clk", -0.7, -0.55), ("clr", -0.7, 0.55),
                                         ("q0", 0.8, 0.60), ("q1", 0.8, 0.20),
                                         ("q2", 0.8, -0.20), ("q3", 0.8, -0.60)],
                           (-0.75, -0.9, 0.75, 0.9), paint_counter))
_register("MEM", Symbol("MEM", [("addr", -0.7, 0.30), ("we", -0.7, -0.30),
                                 ("din", 0.7, 0.30), ("dout", 0.7, -0.30)],
                          (-0.7, -0.9, 0.7, 0.9), paint_mem))
_register("Block", Symbol("Block", [("in", -0.7, 0), ("out", 0.7, 0)],
                          (-0.55, -0.45, 0.55, 0.45), paint_block))
_register("Sum", Symbol("Sum", [("in1", -0.36, 0.0), ("in2", 0.0, -0.36), ("out", 0.36, 0.0)],
                        (-0.34, -0.34, 0.34, 0.34), paint_sum))
_register("Bus", Symbol("Bus", [("1", -0.5, 0), ("2", 0.5, 0)],
                        (-0.5, -0.5, 0.5, 0.5), paint_bus))

# --- v1.7.6 §3.5 新增：两端件通道续批（方框型器件也走两端件通道） ---
_register("SAW", _two_term("SAW", paint_saw, 0.52))
_register("VREF", _two_term("VREF", paint_vref, 0.52))
_register("FILTER", _two_term("FILTER", paint_filter, 0.52))
_register("TG", _two_term("TG", paint_tg, 0.90))

# --- v1.7.6 §3.5 新增：受控源四分（E=VCVS 已有；H=CCVS 新增，F=CCCS/G=VCCS） ---
_register("H", Symbol("H", [("out1", 0, 0.5), ("out2", 0, -0.5),
                            ("ctrl1", -0.5, 0), ("ctrl2", 0.5, 0)],
                      (-0.42, -0.5, 0.42, 0.5), paint_dependent_h))

# --- v1.7.6 §3.5 新增：块通道（变压器/排阻/混频器/接插件/数字块） ---
_register("TRANSFORMER", Symbol("TRANSFORMER",
                                [("p1", -0.6, 0.4), ("p2", -0.6, -0.4),
                                 ("s1", 0.6, 0.4), ("s2", 0.6, -0.4)],
                                (-0.6, -0.6, 0.6, 0.6), paint_transformer))
_register("TRANSFORMER_RF", Symbol("TRANSFORMER_RF",
                                   [("p1", -0.6, 0.4), ("p2", -0.6, -0.4),
                                    ("s1", 0.6, 0.4), ("s2", 0.6, -0.4)],
                                   (-0.6, -0.6, 0.6, 0.6), paint_transformer_rf))
_register("R_array", Symbol("R_array",
                            [("a1", -0.6, 0.45), ("a2", -0.6, 0.15),
                             ("a3", -0.6, -0.15), ("a4", -0.6, -0.45),
                             ("b1", 0.6, 0.45), ("b2", 0.6, 0.15),
                             ("b3", 0.6, -0.15), ("b4", 0.6, -0.45)],
                            (-0.5, -0.35, 0.5, 0.35), paint_r_array))
_register("MIXER_RING", Symbol("MIXER_RING",
                               [("rf", -0.5, 0.0), ("lo", -0.5, 0.24),
                                ("if", 0.5, 0.0)],
                               (-0.5, -0.35, 0.5, 0.35), paint_mixer_ring))
_register("HEADER", Symbol("HEADER",
                           [("p1", -0.30, -0.4), ("p2", -0.10, -0.4),
                            ("p3", 0.10, -0.4), ("p4", 0.30, -0.4)],
                           (-0.42, -0.40, 0.42, 0.30), paint_header))
_register("DLatch", Symbol("DLatch", [("d", -0.7, 0.42), ("en", -0.7, -0.10),
                                      ("q", 0.7, 0.42), ("qn", 0.7, -0.42)],
                           (-0.6, -0.8, 0.6, 0.8), paint_dlatch))
_register("TFF", Symbol("TFF", [("t", -0.7, 0.30), ("clk", -0.7, -0.30),
                                ("q", 0.7, 0.30), ("qn", 0.7, -0.30)],
                        (-0.6, -0.8, 0.6, 0.8), paint_tff))
_register("RS", Symbol("RS", [("s", -0.7, 0.30), ("r", -0.7, -0.30),
                              ("q", 0.7, 0.30), ("qn", 0.7, -0.30)],
                       (-0.6, -0.8, 0.6, 0.8), paint_rslatch))
_register("DEC", Symbol("DEC", [("a0", -0.7, 0.6), ("a1", -0.7, 0.2),
                                ("a2", -0.7, -0.2), ("y0", 0.8, 0.6),
                                ("y1", 0.8, 0.2), ("y2", 0.8, -0.2),
                                ("y3", 0.8, -0.6)],
                        (-0.7, -0.9, 0.8, 0.9), paint_dec))
_register("ENC", Symbol("ENC", [("i0", -0.7, 0.6), ("i1", -0.7, 0.2),
                                ("i2", -0.7, -0.2), ("i3", -0.7, -0.6),
                                ("y0", 0.8, 0.3), ("y1", 0.8, -0.3)],
                        (-0.7, -0.9, 0.8, 0.9), paint_enc))
_register("HA", Symbol("HA", [("a", -0.7, 0.30), ("b", -0.7, -0.30),
                              ("s", 0.7, 0.30), ("cout", 0.7, -0.30)],
                       (-0.6, -0.8, 0.6, 0.8), paint_ha))
_register("FA", Symbol("FA", [("a", -0.7, 0.45), ("b", -0.7, 0.0),
                              ("cin", -0.7, -0.45), ("s", 0.7, 0.30),
                              ("cout", 0.7, -0.30)],
                       (-0.6, -0.8, 0.6, 0.8), paint_fa))
_register("SRG", Symbol("SRG", [("ser", -0.7, 0.45), ("clk", -0.7, 0.0),
                                ("clr", -0.7, -0.45), ("qa", 0.8, 0.30),
                                ("qb", 0.8, -0.30)],
                        (-0.7, -0.9, 0.8, 0.9), paint_srg))
_register("RAM", Symbol("RAM", [("addr", -0.7, 0.30), ("we", -0.7, -0.30),
                                ("din", 0.7, 0.30), ("dout", 0.7, -0.30)],
                        (-0.7, -0.9, 0.7, 0.9), paint_mem))

# --- v1.7.6 §3.5 新增：U 形（差分/比较器/乘法器走 U 的三端几何） ---
_register("Diff", Symbol("Diff", [("in1", -1.0, 1.0), ("in2", -1.0, -1.0),
                                  ("out", 1.0, 0.0)],
                         (-1.0, -1.0, 1.0, 1.0), paint_diff))
_register("CMP", Symbol("CMP", [("in1", -1.0, 1.0), ("in2", -1.0, -1.0),
                                ("out", 1.0, 0.0)],
                        (-1.0, -1.0, 1.0, 1.0), paint_cmp))
_register("MULT", Symbol("MULT", [("in1", -1.0, 1.0), ("in2", -1.0, -1.0),
                                  ("out", 1.0, 0.0)],
                         (-1.0, -1.0, 1.0, 1.0), paint_mult))

# --- v1.7.6 §3.5 新增：Q/M 形（栅极在左、C/A/MT1 在上、E/K/MT2 在下；
# 网表节点序与 Q 一致：[上端子, 栅/门, 下端子]） ---
_register("SCR", Symbol("SCR", [("G", -1.0, 0), ("A", 0.0, 1.0), ("K", 0.0, -1.0)],
                        (-1.0, -1.0, 1.0, 1.0), paint_scr))
_register("TRIAC", Symbol("TRIAC", [("G", -1.0, 0), ("MT1", 0.0, 1.0),
                                    ("MT2", 0.0, -1.0)],
                          (-1.0, -1.0, 1.0, 1.0), paint_triac))
_register("IGBT", Symbol("IGBT", [("G", -1.0, 0), ("C", 0.0, 1.0), ("E", 0.0, -1.0)],
                         (-1.0, -1.0, 1.0, 1.0), paint_igbt))
_register("Q_photo", Symbol("Q_photo", [("B", -1.0, 0), ("C", 0.0, 1.0),
                                        ("E", 0.0, -1.0)],
                            (-1.0, -1.0, 1.0, 1.0), paint_bjt_photo))
_register("M_nmos_d", Symbol("M_nmos_d", [("G", -1.0, 0), ("D", 0.0, 1.0),
                                          ("S", 0.0, -1.0)],
                             (-1.0, -1.0, 1.0, 1.0), paint_mos_depl))
_register("M_pmos_d", Symbol("M_pmos_d", [("G", -1.0, 0), ("D", 0.0, 1.0),
                                          ("S", 0.0, -1.0)],
                             (-1.0, -1.0, 1.0, 1.0), paint_mos_depl_p))

# --- v1.7.6 §3.5 新增：标记类（单节点，v2 提取为 marker、不经 grid 布局） ---
_register("Rail", Symbol("Rail", [("1", 0.0, -0.5)], (-0.4, -0.5, 0.4, 0.4),
                         paint_rail))
_register("TP", Symbol("TP", [("1", -0.5, 0.0)], (-0.5, -0.25, 0.40, 0.25),
                       paint_test_point))
_register("Probe", Symbol("Probe", [("1", -0.5, 0.0)], (-0.5, -0.25, 0.45, 0.35),
                          paint_probe))
_register("NC", Symbol("NC", [("1", -0.5, 0.0)], (-0.5, -0.30, 0.40, 0.30),
                       paint_nc))

# 功能块（动态尺寸，IC 不占 59 类名额，单独一类）
_register("IC", Symbol("IC", [("in", -1.0, 0), ("out", 1.0, 0), ("gnd", 0, -0.8)],
                       (-1.0, -0.8, 1.0, 0.8), paint_ic))

assert len(REGISTRY) == 104, "符号注册表必须是 104 类，当前 %d" % len(REGISTRY)
assert len(P1_SLOTS) == 0, "v1.8.6 起 P1 插槽必须为空"


def get(kind):
    key = kind if kind in REGISTRY else {
        "npn": "Q_npn", "pnp": "Q_pnp", "nmos": "M_nmos", "pmos": "M_pmos",
        "njfet": "J_njfet", "pjfet": "J_pjfet", "opamp": "U", "vccs": "G",
    }.get(str(kind).lower())
    if key not in REGISTRY:
        raise KeyError("未知符号 %r" % (kind,))
    return REGISTRY[key]


def pins(kind, params=None, orient="h"):
    """返回绝对偏移引脚 [(name, dx, dy)]；不含元件中心平移。"""
    symbol = get(kind)
    params = params or {}
    if kind == "IC":
        pin_list = _ic_pins(params)
    elif kind == "Block":
        pin_list = _block_dynamic_pins(params)
    else:
        pin_list = symbol.pins
    return [(name, *_tr(orient, x, y)) for name, x, y in pin_list]


def _block_dynamic_pins(params):
    width = float(params.get("width", 1.1))
    height = float(params.get("height", 1.0))
    result = []
    # 缺省就是单入单出功能块（方框图 F1-F3 的最小形态）
    result.append(("in", -width, 0))
    result.append(("out", width, 0))
    for extra in params.get("extra_pins", []):
        result.append((str(extra[0]), float(extra[1]) * width, float(extra[2]) * height))
    return result


def _ic_pins(params):
    width = float(params.get("width", 1.0))
    height = float(params.get("height", 0.8))
    layout = params.get("pin_layout") or [("in", "left", 0.0), ("out", "right", 0.0),
                                          ("gnd", "bottom", 0.0)]
    result = []
    for name, side, offset in layout:
        if side == "left":
            result.append((name, -width, offset * height))
        elif side == "right":
            result.append((name, width, offset * height))
        elif side == "bottom":
            result.append((name, offset * width, -height))
        elif side == "top":
            result.append((name, offset * width, height))
    return result


def bbox(kind, params=None):
    symbol = get(kind)
    params = params or {}
    if kind == "IC":
        return (-float(params.get("width", 1.0)), -float(params.get("height", 0.8)),
                float(params.get("width", 1.0)), float(params.get("height", 0.8)))
    if kind == "Block":
        return (-float(params.get("width", 1.1)), -float(params.get("height", 1.0)),
                float(params.get("width", 1.1)), float(params.get("height", 1.0)))
    return symbol.bbox


def draw(ax, kind, x, y, orient="h", params=None, style=None, scale=1.0):
    """在 (x,y) 画符号，返回绝对引脚 [(name, x, y)]；scale 缩放局部坐标。"""
    symbol = get(kind)
    if not symbol.supported:
        raise UnsupportedSymbol(kind, symbol.hint)
    style = style or {"color": "#000000", "lw": 1.4, "glyph_fs": 9}
    params = params or {}

    def painter_xform(ax_, style_, params_):
        # 用变换后的画布：直接改 painter 内部的局部坐标为绝对坐标
        class _Ax:
            def __init__(self, base, ox, oy, orient_, scale_):
                self.base = base
                self.ox = ox
                self.oy = oy
                self.orient = orient_
                self.scale = scale_

            def plot(self, xs, ys, **kwargs):
                pts = [_tr(self.orient, px * self.scale, py * self.scale)
                       for px, py in zip(xs, ys)]
                self.base.plot([self.ox + p[0] for p in pts],
                               [self.oy + p[1] for p in pts], **kwargs)

            def fill(self, xs, ys, **kwargs):
                pts = [_tr(self.orient, px * self.scale, py * self.scale)
                       for px, py in zip(xs, ys)]
                self.base.fill([self.ox + p[0] for p in pts],
                               [self.oy + p[1] for p in pts], **kwargs)

            def text(self, tx, ty, text, **kwargs):
                px, py = _tr(self.orient, tx * self.scale, ty * self.scale)
                rot = kwargs.pop("rotation", 0)
                if self.orient in ("v", "90", "N", "270", "S"):
                    rot += 90
                self.base.text(self.ox + px, self.oy + py, text, rotation=rot,
                               **kwargs)

        symbol.painter(_Ax(ax, x, y, orient, scale), style, params)

    painter_xform(ax, style, params)
    return [(name, x + dx * scale, y + dy * scale)
            for name, dx, dy in pins(kind, params, orient)]


# ---------------------------------------------------------------------------
# v1.7.6 引脚元数据总表（任务书 §3.6-1：六值 etype，每引脚必绑，不许留空）。
# 依据约定：无源件 passive；门/触发器输入 input、输出 output、低有效/时钟走
# flags；电源标记 power_in；NC 专用 no_connect；源/负载端口按教材惯例 passive
# （任务书 §3.5 第 11/27 行 "pass×2/pass×3"）。
# ---------------------------------------------------------------------------
for _k in ("R", "R_pot", "C", "C_pol", "L", "L_core", "D", "D_zener", "D_led",
           "D_schottky", "V", "VAC", "I", "SW", "SW_push", "FUSE", "LAMP",
           "L_var", "D_var", "D_photo", "D_tvs", "DIAC", "XTAL", "RES_LC",
           "JUMP", "SAW", "VREF", "FILTER"):
    _PIN_DEFS[_k] = _p2()

for _k in ("Q_npn", "Q_pnp", "Q_photo"):
    _PIN_DEFS[_k] = [_pd("B", "passive"), _pd("C", "passive"), _pd("E", "passive")]
for _k in ("J_njfet", "J_pjfet"):
    _PIN_DEFS[_k] = [_pd("G", "passive"), _pd("D", "passive"), _pd("S", "passive")]

for _k in ("M_nmos", "M_pmos", "M_nmos_d", "M_pmos_d"):
    # §3.6-3：MOS 四端子 G/D/S/B，B 为沟道中部箭头（字形内，默认与 S 同电位）
    _PIN_DEFS[_k] = [_pd("G", "passive"), _pd("D", "passive"), _pd("S", "passive"),
                     _pd("B", "passive", glyph_only=True)]

for _k in ("TRANSFORMER", "TRANSFORMER_RF"):
    _PIN_DEFS[_k] = [_pd("p1", "passive"), _pd("p2", "passive"),
                     _pd("s1", "passive"), _pd("s2", "passive")]

_PIN_DEFS["R_array"] = [_pd("a%d" % i, "passive") for i in (1, 2, 3, 4)] + \
                       [_pd("b%d" % i, "passive") for i in (1, 2, 3, 4)]
_PIN_DEFS["MIXER_RING"] = [_pd("rf", "passive"), _pd("lo", "passive"),
                           _pd("if", "passive")]
_PIN_DEFS["HEADER"] = [_pd("p%d" % i, "passive") for i in (1, 2, 3, 4)]

_PIN_DEFS["G"] = [_pd("1", "passive"), _pd("2", "passive"),
                  _pd("nc1", "input", glyph_only=True),
                  _pd("nc2", "input", glyph_only=True)]
for _k in ("E", "F", "H"):
    _PIN_DEFS[_k] = [_pd("out1", "passive"), _pd("out2", "passive"),
                     _pd("ctrl1", "input"), _pd("ctrl2", "input")]

_PIN_DEFS["U"] = [_pd("in1", "input"), _pd("in2", "input"), _pd("out", "output"),
                  _pd("vcc", "power_in", glyph_only=True),
                  _pd("vee", "power_in", glyph_only=True)]
for _k in ("Diff", "CMP", "MULT"):
    _PIN_DEFS[_k] = [_pd("in1", "input"), _pd("in2", "input"), _pd("out", "output")]

_PIN_DEFS["SCR"] = [_pd("A", "passive"), _pd("G", "input"), _pd("K", "passive")]
_PIN_DEFS["TRIAC"] = [_pd("MT1", "passive"), _pd("G", "input"), _pd("MT2", "passive")]
_PIN_DEFS["IGBT"] = [_pd("C", "passive"), _pd("G", "input"), _pd("E", "passive")]

for _k, mark, invert in (("AND", "&", False), ("OR", "≥1", False),
                         ("NAND", "&", True), ("NOR", "≥1", True),
                         ("XOR", "=1", False), ("XNOR", "=1", True)):
    defs = [_pd("in1", "input"), _pd("in2", "input")]
    defs.append(_pd("out", "output", ("invert",) if invert else ()))
    _PIN_DEFS[_k] = defs
_PIN_DEFS["NOT"] = [_pd("in", "input"), _pd("out", "output", ("invert",))]
_PIN_DEFS["BUFFER"] = [_pd("in", "input"), _pd("out", "output")]
_PIN_DEFS["TRI"] = [_pd("in", "input"), _pd("out", "output"), _pd("en", "input")]
_PIN_DEFS["SCHMITT"] = [_pd("in", "input"), _pd("out", "output")]

_PIN_DEFS["DFF"] = [_pd("d", "input"), _pd("clk", "input", ("clk",)),
                    _pd("q", "output"), _pd("qn", "output", ("invert",))]
_PIN_DEFS["JKFF"] = [_pd("j", "input"), _pd("k", "input"),
                     _pd("clk", "input", ("clk",)),
                     _pd("q", "output"), _pd("qn", "output", ("invert",))]
_PIN_DEFS["MUX"] = [_pd("d%d" % i, "input") for i in range(4)] + \
                   [_pd("s%d" % i, "input") for i in range(2)] + \
                   [_pd("y", "output")]
_PIN_DEFS["COUNTER"] = [_pd("clk", "input", ("clk",)), _pd("clr", "input")] + \
                       [_pd("q%d" % i, "output") for i in range(4)]
for _k in ("MEM", "RAM"):
    _PIN_DEFS[_k] = [_pd("addr", "input"), _pd("we", "input"),
                     _pd("din", "input"), _pd("dout", "output")]
_PIN_DEFS["DLatch"] = [_pd("d", "input"), _pd("en", "input"),
                       _pd("q", "output"), _pd("qn", "output", ("invert",))]
_PIN_DEFS["TFF"] = [_pd("t", "input"), _pd("clk", "input", ("clk",)),
                    _pd("q", "output"), _pd("qn", "output", ("invert",))]
_PIN_DEFS["RS"] = [_pd("s", "input", ("invert",)), _pd("r", "input", ("invert",)),
                   _pd("q", "output"), _pd("qn", "output", ("invert",))]
_PIN_DEFS["DEC"] = [_pd("a%d" % i, "input") for i in range(3)] + \
                   [_pd("y%d" % i, "output") for i in range(4)]
_PIN_DEFS["ENC"] = [_pd("i%d" % i, "input") for i in range(4)] + \
                   [_pd("y%d" % i, "output") for i in range(2)]
_PIN_DEFS["HA"] = [_pd("a", "input"), _pd("b", "input"),
                   _pd("s", "output"), _pd("cout", "output")]
_PIN_DEFS["FA"] = [_pd("a", "input"), _pd("b", "input"), _pd("cin", "input"),
                   _pd("s", "output"), _pd("cout", "output")]
_PIN_DEFS["SRG"] = [_pd("ser", "input"), _pd("clk", "input", ("clk",)),
                    _pd("clr", "input"), _pd("qa", "output"), _pd("qb", "output")]

_PIN_DEFS["Block"] = [_pd("in", "input"), _pd("out", "output")]
_PIN_DEFS["Sum"] = [_pd("in1", "input"), _pd("in2", "input"), _pd("out", "output")]
_PIN_DEFS["Bus"] = [_pd("1", "bidirectional"), _pd("2", "bidirectional")]
_PIN_DEFS["IC"] = [_pd("in", "input"), _pd("out", "output"), _pd("gnd", "power_in")]
_PIN_DEFS["ground"] = [_pd("1", "power_in")]
_PIN_DEFS["port"] = [_pd("1", "bidirectional")]
_PIN_DEFS["Rail"] = [_pd("1", "power_in")]
_PIN_DEFS["TP"] = [_pd("1", "passive")]
_PIN_DEFS["Probe"] = [_pd("1", "passive")]
_PIN_DEFS["NC"] = [_pd("1", "no_connect")]
_PIN_DEFS["TG"] = [_pd("1", "bidirectional"), _pd("2", "bidirectional"),
                   _pd("c1", "input", glyph_only=True),
                   _pd("c2", "input", glyph_only=True, flags=("invert",))]

# v1.8.6：八类 P1 符号的引脚元数据（etype 六值内，与 engraving 引脚一一对应）
_PIN_DEFS["OPTO"] = [_pd("A", "passive"), _pd("K", "passive"),
                     _pd("C", "passive"), _pd("E", "passive")]
_PIN_DEFS["OTA"] = [_pd("inp", "input"), _pd("inn", "input"),
                    _pd("out", "output"), _pd("iabc", "input")]
_PIN_DEFS["HALL"] = [_pd("vcc", "power_in"), _pd("gnd", "power_in"),
                     _pd("out+", "output"), _pd("out-", "output")]
_PIN_DEFS["RELAY"] = [_pd("coil+", "passive"), _pd("coil-", "passive"),
                      _pd("com", "passive"), _pd("no", "passive"),
                      _pd("nc", "passive")]
_PIN_DEFS["RESONATOR"] = _p2()
_PIN_DEFS["MOTOR"] = [_pd("+", "power_in"), _pd("-", "power_in")]
_PIN_DEFS["STEPPER"] = [_pd("a", "passive"), _pd("a'", "passive"),
                        _pd("b", "passive"), _pd("b'", "passive")]
_PIN_DEFS["THERMISTOR"] = _p2()
for _k in ("BATTERY", "SPEAKER", "MIC", "PHOTORESISTOR", "THERMOCOUPLE",
           "SPARK_GAP", "DELAY_LINE", "ATTENUATOR"):
    _PIN_DEFS[_k] = _p2()

# §3.6-1：导入期校验——任何符号缺 etype/越界即在 import 时失败（不许静默注册）
_validate_registry()

# 中文名（§3.1 名称列单源数据；文档/校样图/门禁共用）
BRIEF_ZH = {
    "R": "电阻", "R_pot": "电位器", "R_array": "排阻", "C": "电容",
    "C_pol": "电解电容", "L": "电感", "L_var": "可调电感",
    "L_core": "铁芯电感", "TRANSFORMER": "铁芯变压器",
    "TRANSFORMER_RF": "空心变压器/耦合线圈",
    "V": "直流电压源", "I": "直流电流源", "VAC": "交流电压源",
    "E": "受控电压源(压控 VCVS)", "H": "受控电压源(流控 CCVS)",
    "G": "受控电流源(压控 VCCS)", "F": "受控电流源(流控 CCCS)",
    "ground": "接地", "Rail": "电源轨标记", "TP": "测试点", "Probe": "探针",
    "NC": "不连接(NC)",
    "D": "二极管", "D_zener": "稳压二极管", "D_schottky": "肖特基二极管",
    "D_led": "发光二极管", "D_var": "变容二极管", "D_photo": "光电二极管",
    "D_tvs": "双向稳压(TVS)", "DIAC": "双向触发二极管",
    "SCR": "晶闸管", "TRIAC": "双向晶闸管",
    "Q_npn": "三极管 npn", "Q_pnp": "三极管 pnp", "Q_photo": "光电三极管",
    "M_nmos": "NMOS(增强)", "M_pmos": "PMOS(增强)",
    "M_nmos_d": "NMOS(耗尽)", "M_pmos_d": "PMOS(耗尽)",
    "J_njfet": "结型场效应管 N", "J_pjfet": "结型场效应管 P",
    "IGBT": "IGBT", "U": "运算放大器", "Diff": "差分放大器",
    "CMP": "比较器", "MULT": "模拟乘法器", "FILTER": "有源滤波单元",
    "VREF": "电压基准",
    "AND": "与门", "OR": "或门", "NOT": "非门", "NAND": "与非门",
    "NOR": "或非门", "XOR": "异或门", "XNOR": "同或门", "BUFFER": "缓冲器",
    "TRI": "三态缓冲", "TG": "传输门", "SCHMITT": "施密特触发器",
    "DLatch": "D 锁存器", "DFF": "D 触发器", "JKFF": "JK 触发器",
    "TFF": "T 触发器", "RS": "RS 锁存器", "MUX": "多路选择器",
    "DEC": "译码器", "ENC": "编码器", "HA": "半加器", "FA": "全加器",
    "SRG": "移位寄存器", "COUNTER": "计数器", "RAM": "存储器(SRAM)",
    "MEM": "存储器",
    "XTAL": "石英晶体", "SAW": "声表面波滤波器", "RES_LC": "LC 谐振器",
    "MIXER_RING": "环形混频器", "HEADER": "排针", "JUMP": "短路跳线",
    "SW": "开关", "SW_push": "按钮开关", "FUSE": "熔断器", "LAMP": "灯",
    "Bus": "总线", "Block": "功能块", "Sum": "求和点", "IC": "集成电路框",
    "port": "端口",
    "OPTO": "光耦合器", "OTA": "跨导运算放大器", "HALL": "霍尔元件",
    "RELAY": "继电器", "RESONATOR": "陶瓷谐振器", "MOTOR": "直流电动机",
    "STEPPER": "步进电动机", "THERMISTOR": "热敏电阻",
    "BATTERY": "电池组", "SPEAKER": "扬声器", "MIC": "传声器",
    "PHOTORESISTOR": "光敏电阻", "THERMOCOUPLE": "热电偶",
    "SPARK_GAP": "放电间隙", "DELAY_LINE": "延迟线", "ATTENUATOR": "衰减器",
}

# 依据（std_ref）：任务书 §3.1 依据列的单源数据；文档与校样图都从这里取。
# 粒度 = GB/T 4728 分部级条款 + 教材（作者·版次·章节）；如实到能查证的层级，
# 不写"常见画法"，也不虚编 S 编号。
STD_REF = {
    "R": "GB/T 4728.4（电阻器一般符号）", "R_pot": "GB/T 4728.4（电位器）",
    "R_array": "GB/T 4728.4（电阻阵列）", "C": "GB/T 4728.4（电容器一般符号）",
    "C_pol": "GB/T 4728.4（极性电容器）", "L": "GB/T 4728.4（电感器）",
    "L_var": "GB/T 4728.4（可变电感器）", "L_core": "GB/T 4728.4（带磁芯电感器）",
    "TRANSFORMER": "GB/T 4728.6（铁芯变压器）",
    "TRANSFORMER_RF": "GB/T 4728.6（耦合线圈/空心变压器）",
    "V": "GB/T 4728.3（理想电压源）", "I": "GB/T 4728.3（理想电流源）",
    "VAC": "GB/T 4728.3（交流电压源）",
    "E": "GB/T 4728.3（受控电压源·压控）", "H": "GB/T 4728.3（受控电压源·流控）",
    "G": "GB/T 4728.3（受控电流源·压控）", "F": "GB/T 4728.3（受控电流源·流控）",
    "ground": "GB/T 4728.2（地/机壳一般符号）", "Rail": "GB/T 4728.3（电源标记）",
    "TP": "GB/T 4728.9（测试点）", "Probe": "GB/T 4728.9（探针/测试探针）",
    "NC": "GB/T 4728.2（不连接限定符号）",
    "D": "GB/T 4728.5（半导体二极管一般符号）",
    "D_zener": "GB/T 4728.5（稳压二极管）", "D_schottky": "GB/T 4728.5（肖特基二极管）",
    "D_led": "GB/T 4728.5（发光二极管）", "D_var": "GB/T 4728.5（变容二极管）",
    "D_photo": "GB/T 4728.5（光电二极管）", "D_tvs": "GB/T 4728.5（双向击穿二极管/TVS）",
    "DIAC": "GB/T 4728.5（双向触发二极管）", "SCR": "GB/T 4728.5（晶闸管）",
    "TRIAC": "GB/T 4728.5（双向晶闸管）",
    "Q_npn": "GB/T 4728.5（npn 三极管）", "Q_pnp": "GB/T 4728.5（pnp 三极管）",
    "Q_photo": "GB/T 4728.5（光电三极管）",
    "M_nmos": "GB/T 4728.5（N 沟道增强型 MOS）",
    "M_pmos": "GB/T 4728.5（P 沟道增强型 MOS）",
    "M_nmos_d": "GB/T 4728.5（N 沟道耗尽型 MOS）",
    "M_pmos_d": "GB/T 4728.5（P 沟道耗尽型 MOS）",
    "J_njfet": "GB/T 4728.5（N 沟道结型场效应管）",
    "J_pjfet": "GB/T 4728.5（P 沟道结型场效应管）",
    "IGBT": "GB/T 4728.5（绝缘栅双极晶体管）",
    "U": "GB/T 4728.13（运算放大器）", "Diff": "GB/T 4728.13（差分放大器）",
    "CMP": "GB/T 4728.13（比较器）", "MULT": "GB/T 4728.13（乘法器）",
    "FILTER": "GB/T 4728.13（滤波单元）", "VREF": "GB/T 4728.13（电压基准）",
    "AND": "GB/T 4728.12（与）", "OR": "GB/T 4728.12（或）",
    "NOT": "GB/T 4728.12（非）", "NAND": "GB/T 4728.12（与非）",
    "NOR": "GB/T 4728.12（或非）", "XOR": "GB/T 4728.12（异或）",
    "XNOR": "GB/T 4728.12（同或）", "BUFFER": "GB/T 4728.12（缓冲器）",
    "TRI": "GB/T 4728.12（三态输出）", "TG": "阎石《数字电子技术基础》传输门",
    "SCHMITT": "GB/T 4728.12（施密特触发特性）",
    "DLatch": "阎石《数字电子技术基础》锁存器", "DFF": "GB/T 4728.12（边沿触发 D）",
    "JKFF": "阎石《数字电子技术基础》JK 触发器", "TFF": "阎石《数字电子技术基础》T 触发器",
    "RS": "阎石《数字电子技术基础》基本 RS 锁存",
    "MUX": "GB/T 4728.12（多路选择器）", "DEC": "阎石《数字电子技术基础》译码器",
    "ENC": "阎石《数字电子技术基础》编码器", "HA": "阎石《数字电子技术基础》半加器",
    "FA": "阎石《数字电子技术基础》全加器", "SRG": "GB/T 4728.12（移位寄存器 SRG）",
    "COUNTER": "GB/T 4728.12（计数器 CTR）", "RAM": "GB/T 4728.12（存储器 RAM）",
    "MEM": "GB/T 4728.12（存储器一般符号）",
    "XTAL": "GB/T 4728.4（晶体谐振器）", "SAW": "GB/T 4728.10（声表面波滤波器）",
    "RES_LC": "教材高频章节（LC 谐振回路）", "MIXER_RING": "教材高频章节（环形混频器）",
    "HEADER": "GB/T 4728.13（连接器件）", "JUMP": "GB/T 4728.13（跳线/短接）",
    "SW": "GB/T 4728.7（开关一般符号）", "SW_push": "GB/T 4728.7（按钮开关）",
    "FUSE": "GB/T 4728.7（熔断器）", "LAMP": "GB/T 4728.8（灯一般符号）",
    "Bus": "GB/T 4728.3（总线）", "Block": "GB/T 4728.13（方框单元）",
    "Sum": "GB/T 4728.13（求和点）", "IC": "GB/T 4728.13（集成电路框）",
    "port": "GB/T 4728.13（端口标记）",
    "OPTO": "GB/T 4728.5（光耦合器）", "OTA": "GB/T 4728.13（跨导放大器）",
    "HALL": "GB/T 4728.6（霍尔元件）", "RELAY": "GB/T 4728.7（继电器）",
    "RESONATOR": "GB/T 4728.4（陶瓷谐振器）", "MOTOR": "GB/T 4728.6（旋转电动机）",
    "STEPPER": "GB/T 4728.6（步进电动机）", "THERMISTOR": "GB/T 4728.4（热敏电阻器）",
    "BATTERY": "GB/T 4728.3（电池组）", "SPEAKER": "GB/T 4728.10（扬声器）",
    "MIC": "GB/T 4728.10（传声器）", "PHOTORESISTOR": "GB/T 4728.5（光敏电阻器）",
    "THERMOCOUPLE": "GB/T 4728.6（热电偶）", "SPARK_GAP": "GB/T 4728.7（放电间隙）",
    "DELAY_LINE": "GB/T 4728.10（延迟线）", "ATTENUATOR": "GB/T 4728.10（衰减器）",
}
