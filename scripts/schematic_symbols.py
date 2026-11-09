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

import math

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
        ax.fill([cx], [cy], markersize=0, color=color)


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
    def __init__(self, kind, pins, bbox, painter, supported=True, hint=""):
        self.kind = kind
        self.pins = pins            # [(name, x, y)]
        self.bbox = bbox            # (x0,y0,x1,y1)
        self.painter = painter
        self.supported = supported
        self.hint = hint


class UnsupportedSymbol(Exception):
    def __init__(self, kind, hint):
        super().__init__("符号 %s 未实现：%s" % (kind, hint))
        self.kind = kind
        self.hint = hint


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
    _line(ax, 0.0, -0.42, 0.0, 0.42, style["color"], style["lw"] * 1.6)    # 沟道
    _line(ax, -0.5, -0.30, -0.5, 0.30, style["color"], style["lw"])        # 栅极
    _line(ax, -1.0, 0.0, -0.5, 0.0, style["color"], style["lw"])
    _line(ax, 0.0, 0.42, 0.0, 1.0, style["color"], style["lw"])            # D → 上
    _line(ax, 0.0, -0.42, 0.0, -1.0, style["color"], style["lw"])          # S → 下
    if pjfet:
        _arrow_head(ax, (0.0, 0.0), (-0.5, 0.0), style["color"],
                    style["lw"], size=0.15, fill=False, at=0.3)
    else:
        _arrow_head(ax, (0.0, 0.0), (-0.5, 0.0), style["color"],
                    style["lw"], size=0.15, fill=False, at=0.3)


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
    paint_dff(ax, style)
    _text(ax, -0.30, 0.10, "J", style["color"], style["glyph_fs"] * 0.7)
    _text(ax, -0.30, -0.25, "K", style["color"], style["glyph_fs"] * 0.7)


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
# 注册表（59 类）
# ---------------------------------------------------------------------------
REGISTRY = {}
P1_SLOTS = {
    "SCR": "晶闸管（P1 插槽：先注册，禁止特判画近似符号）",
    "TRIAC": "双向晶闸管（P1 插槽）",
    "DIAC": "双向触发二极管（P1 插槽）",
    "OPTO": "光耦（P1 插槽）",
    "PHOTO_TRANSISTOR": "光电三极管（P1 插槽）",
    "OTA": "跨导运放（P1 插槽）",
    "HALL": "霍尔传感器（P1 插槽）",
    "RELAY": "继电器（P1 插槽）",
    "CRYSTAL": "晶振（P1 插槽）",
    "RESONATOR": "陶瓷谐振器（P1 插槽）",
    "MOTOR": "直流电机（P1 插槽）",
    "STEPPER": "步进电机（P1 插槽）",
    "THERMISTOR": "热敏电阻（P1 插槽）",
}


def _register(kind, symbol):
    REGISTRY[kind] = symbol


def _register_unsupported(kind):
    def painter(ax, style, params=None):
        raise UnsupportedSymbol(kind, P1_SLOTS[kind])
    REGISTRY[kind] = Symbol(kind, [("1", -0.5, 0), ("2", 0.5, 0)],
                            (-0.5, -0.5, 0.5, 0.5), painter, False, P1_SLOTS[kind])


# 模拟 40 类 = 27 个已实现 + 13 个 P1 插槽（总数见文件末断言）
for kind, painter, thick in [
    ("R", paint_resistor, 0.35), ("R_pot", paint_resistor_pot, 0.62),
    ("C", paint_capacitor, 0.35), ("C_pol", paint_capacitor_pol, 0.45),
    ("L", paint_inductor, 0.25), ("L_core", paint_inductor_core, 0.52),
    ("D", paint_diode, 0.35), ("D_zener", paint_diode_zener, 0.52),
    ("D_led", paint_diode_led, 0.62), ("D_schottky", paint_diode_schottky, 0.35),
    ("V", paint_source_v, 1.0), ("VAC", paint_source_vac, 1.0),
    ("I", paint_source_i, 1.0),
    ("SW", paint_switch, 0.55), ("SW_push", paint_switch_push, 0.85)]:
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

# 功能块（动态尺寸，IC 不占 59 类名额，单独一类）
_register("IC", Symbol("IC", [("in", -1.0, 0), ("out", 1.0, 0), ("gnd", 0, -0.8)],
                       (-1.0, -0.8, 1.0, 0.8), paint_ic))

for kind in P1_SLOTS:
    _register_unsupported(kind)

assert len(REGISTRY) == 59, "符号注册表必须是 59 类，当前 %d" % len(REGISTRY)
assert len(P1_SLOTS) == 13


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
