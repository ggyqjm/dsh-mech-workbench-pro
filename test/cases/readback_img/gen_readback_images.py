#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""v1.7.2 T1：读题实测题图生成器（5 张：4 印刷体 + 1 手写风格）。

**本脚本是 GT 字面量的唯一来源**（防自证规矩 2）：GT JSON 里的每一个关键
数值都能在本文件里找到同一个字面量。跑法：
    python test/cases/readback_img/gen_readback_images.py
生成 5 张 JPG 到本目录（长边 ≥1600px，拍照退化固定种子可复现）。

退化链（任务书 §1.1）：透视（四角 1–4%）+ 旋转 ±1.5° + 高斯模糊 0.5–1.0
+ 亮度 0.9–1.1 + JPEG q=70–80 + 纸纹噪声。种子写死，可复现。
"""
import os
import random
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, os.pardir, os.pardir, os.pardir))

MSYH = r"C:\Windows\Fonts\msyh.ttc"
SIMHEI = r"C:\Windows\Fonts\simhei.ttf"
SEGOESC = r"C:\Windows\Fonts\segoesc.ttf"
TIMES = r"C:\Windows\Fonts\times.ttf"

W, H = 1650, 2200          # 页面像素（长边 2200 ≥1600 ✓）

# ---------------------------------------------------------------------------
# GT 字面量（题面文本里原样出现；GT JSON 与此逐字对应）
# ---------------------------------------------------------------------------
T1_A_TEXT = [
    "习题 1  单管共射放大电路如图所示，已知 VCC = 12V，",
    "R1 = 68kΩ，R2 = 22kΩ，RC = 3.3kΩ，RE = 1.5kΩ，",
    "C1 = 10μF，C2 = 22μF，RL = 5.1kΩ，三极管 β = 120，",
    "VBEQ = 0.7V。求静态工作点 Q（IBQ、ICQ、VCEQ）与中频",
    "电压增益 Au。",
]
T1_B_TEXT = [
    "习题 2  简支梁受集中力与均布载荷作用，已知梁长 L = 6m，",
    "集中力 F = 12kN 作用于 a = 2m 处，右半跨作用均布载荷",
    "q = 8kN/m（分布范围 b = 4m）。材料的弹性模量 E = 200GPa，",
    "截面惯性矩 I = 6×10⁻⁵ m⁴，许用正应力 [σ] = 160MPa。",
    "求支座反力、最大弯矩 Mmax 并校核正应力强度。",
]
T1_C_TEXT = [
    "习题 3  已知离散序列 x(n) = 2sin(0.25πn) + 5cos(0.75πn)，",
    "由模拟信号以采样频率 fs = 8000Hz 均匀采样得到，采样间隔",
    "Ts = 125μs。现取 N = 16 点做 DFT，谱线间隔 Δf = fs/N = 500Hz。",
    "(1) 求 x(n) 的数字周期 N0；(2) 说明 0.25π、0.75π 对应的",
    "模拟频率；(3) 画出 16 点 DFT 的幅频谱示意图（标出谱线位置）。",
]
T1_D_TEXT = [
    "习题 4  稳压管稳压电路如图，输入电压 V1 = 15V，限流电阻",
    "R1 = 1kΩ，负载电阻 RL = 2kΩ，稳压管 VZ = 6.8V，动态电阻",
    "rz = 20Ω，最小稳定电流 IZmin = 5mA，最大稳定电流",
    "IZmax = 40mA。",
    "(1) 求输出电压 V0 与限流电阻电流 I1；(2) 校核稳压管",
    "工作状态是否安全（IZ 是否在 IZmin 与 IZmax 之间）。",
]
# T1-e：手写参数（4 个任务书示例值逐字面量）+ 印刷体补充
T1_E_HAND = ["4.7kΩ", "10μF", "12V", "β=100"]
T1_E_TEXT = [
    "习题 5  单管放大电路直流通路如图，手写参数如下（图中手写体）：",
    "印刷参数：RE = 1kΩ，RL = 5.1kΩ，VBEQ = 0.7V。",
    "求 IBQ、ICQ 与 VCEQ。",
]

SEEDS = {"T1-a": 101, "T1-b": 202, "T1-c": 303, "T1-d": 404, "T1-e": 505}
PERSPECTIVE = 0.02
JPEG_Q = 76


# ---------------------------------------------------------------------------
# 画布工具（印刷体页）
# ---------------------------------------------------------------------------
def new_page():
    img = Image.new("RGB", (W, H), (250, 248, 242))
    px = np.clip(np.asarray(img).astype(int) + 5, 0, 255).astype(np.uint8)
    img = Image.fromarray(px)
    return img, ImageDraw.Draw(img)


def F(size, path=MSYH):
    return ImageFont.truetype(path, size)


def draw_lines(draw, lines, x, y, font, gap=66, color=(25, 22, 20)):
    for line in lines:
        draw.text((x, y), line, font=font, fill=color)
        y += gap
    return y


# ---------------------------------------------------------------------------
# 印刷体电路图（简笔）
# ---------------------------------------------------------------------------
def draw_amp_circuit(draw, ox, oy, labels=True):
    """共射放大电路简笔：R1/R2 分压 + RC/RE + 三极管 + C1/C2。
    labels=False 时不画值标签（T1-e 手写页用，避免与手写值冲突）。"""
    ink = (30, 28, 26)
    w = 4

    def lbl(x, y, text):
        if labels:
            draw.text((x, y), text, font=F(30), fill=ink)
    # 电源轨与地轨
    draw.line((ox + 60, oy + 0, ox + 760, oy + 0), fill=ink, width=w)
    draw.line((ox + 60, oy + 360, ox + 760, oy + 360), fill=ink, width=w)
    # R1（VCC→基极分压）
    draw.line((ox + 180, oy + 0, ox + 180, oy + 60), fill=ink, width=w)
    draw.rectangle((ox + 165, oy + 60, ox + 195, oy + 140), outline=ink, width=w)
    draw.line((ox + 180, oy + 140, ox + 180, oy + 220), fill=ink, width=w)
    lbl(ox + 205, oy + 70, "R1 68kΩ")
    # R2（基极→地）
    draw.line((ox + 180, oy + 220, ox + 180, oy + 280), fill=ink, width=w)
    draw.rectangle((ox + 165, oy + 280, ox + 195, oy + 330), outline=ink, width=w)
    draw.line((ox + 180, oy + 330, ox + 180, oy + 360), fill=ink, width=w)
    draw.text((ox + 205, oy + 288), "R2 22kΩ", font=F(30), fill=ink)
    # 基极行
    draw.line((ox + 180, oy + 220, ox + 420, oy + 220), fill=ink, width=w)
    # RC（VCC→集电极）
    draw.line((ox + 480, oy + 0, ox + 480, oy + 60), fill=ink, width=w)
    draw.rectangle((ox + 465, oy + 60, ox + 495, oy + 140), outline=ink, width=w)
    draw.line((ox + 480, oy + 140, ox + 480, oy + 200), fill=ink, width=w)
    draw.text((ox + 505, oy + 70), "RC 3.3kΩ", font=F(30), fill=ink)
    # RE（发射极→地）
    draw.line((ox + 480, oy + 290, ox + 480, oy + 300), fill=ink, width=w)
    draw.rectangle((ox + 465, oy + 300, ox + 495, oy + 345), outline=ink, width=w)
    draw.line((ox + 480, oy + 345, ox + 480, oy + 360), fill=ink, width=w)
    draw.text((ox + 505, oy + 306), "RE 1.5kΩ", font=F(30), fill=ink)
    # 三极管
    draw.line((ox + 440, oy + 200, ox + 440, oy + 290), fill=ink, width=6)
    draw.line((ox + 440, oy + 210, ox + 510, oy + 180), fill=ink, width=w)
    draw.line((ox + 440, oy + 280, ox + 510, oy + 310), fill=ink, width=w)
    draw.line((ox + 510, oy + 180, ox + 510, oy + 0), fill=ink, width=w)
    draw.line((ox + 510, oy + 310, ox + 510, oy + 360), fill=ink, width=w)
    draw.polygon([(ox + 462, oy + 288), (ox + 480, oy + 298), (ox + 466, oy + 305)],
                 fill=ink)
    draw.text((ox + 380, oy + 235), "β=120", font=F(30), fill=ink)
    # C1（输入耦合）
    draw.line((ox + 60, oy + 220, ox + 120, oy + 220), fill=ink, width=w)
    draw.line((ox + 120, oy + 195, ox + 120, oy + 245), fill=ink, width=5)
    draw.line((ox + 135, oy + 195, ox + 135, oy + 245), fill=ink, width=5)
    draw.line((ox + 135, oy + 220, ox + 180, oy + 220), fill=ink, width=w)
    draw.text((ox + 95, oy + 250), "C1 10μF", font=F(30), fill=ink)
    # C2（输出耦合）
    draw.line((ox + 480, oy + 200, ox + 560, oy + 200), fill=ink, width=w)
    draw.line((ox + 560, oy + 175, ox + 560, oy + 225), fill=ink, width=5)
    draw.line((ox + 575, oy + 175, ox + 575, oy + 225), fill=ink, width=5)
    draw.line((ox + 575, oy + 200, ox + 640, oy + 200), fill=ink, width=w)
    draw.text((ox + 555, oy + 232), "C2 22μF", font=F(30), fill=ink)
    draw.line((ox + 640, oy + 200, ox + 640, oy + 290), fill=ink, width=w)
    draw.rectangle((ox + 625, oy + 290, ox + 655, oy + 330), outline=ink, width=w)
    draw.line((ox + 640, oy + 330, ox + 640, oy + 360), fill=ink, width=w)
    draw.text((ox + 665, oy + 295), "RL 5.1kΩ", font=F(30), fill=ink)
    # 地符号
    for k, half in enumerate((36, 24, 12)):
        draw.line((ox + 180 - half, oy + 368 + k * 10, ox + 180 + half,
                   oy + 368 + k * 10), fill=ink, width=4)
    draw.line((ox + 180, oy + 360, ox + 180, oy + 368), fill=ink, width=w)


def draw_beam(draw, ox, oy):
    """简支梁：三角支座 + 集中力箭头 + 均布载荷斜线。"""
    ink = (30, 28, 26)
    draw.line((ox + 40, oy + 300, ox + 880, oy + 300), fill=ink, width=7)
    # 支座
    draw.polygon([(ox + 60, oy + 300), (ox + 40, oy + 340), (ox + 80, oy + 340)],
                 outline=ink, width=4)
    draw.line((ox + 30, oy + 348, ox + 90, oy + 348), fill=ink, width=4)
    draw.line((ox + 860, oy + 300, ox + 840, oy + 340), fill=ink, width=4)
    draw.line((ox + 820, oy + 348, ox + 880, oy + 348), fill=ink, width=4)
    # 均布载荷（右半跨 a..L）
    for k in range(15):
        x = ox + 460 + k * 28
        draw.line((x, oy + 210, x, oy + 295), fill=ink, width=3)
    draw.line((ox + 460, oy + 210, ox + 875, oy + 210), fill=ink, width=4)
    draw.text((ox + 590, oy + 150), "q = 8kN/m", font=F(32), fill=ink)
    # 集中力 F（x = a = 2m 处向下箭头）
    draw.line((ox + 250, oy + 90, ox + 250, oy + 280), fill=ink, width=5)
    draw.polygon([(ox + 235, oy + 255), (ox + 265, oy + 255), (ox + 250, oy + 285)],
                 fill=ink)
    draw.text((ox + 270, oy + 110), "F = 12kN", font=F(32), fill=ink)
    # 尺寸标注
    for x, label in ((60, ""), (250, "a=2m"), (460, ""), (875, "L=6m")):
        draw.line((ox + x, oy + 385, ox + x, oy + 415), fill=ink, width=3)
    draw.text((ox + 205, oy + 392), "a = 2m", font=F(28), fill=ink)
    draw.text((ox + 600, oy + 392), "L = 6m", font=F(28), fill=ink)
    draw.text((ox + 620, oy + 425), "(b = 4m)", font=F(26), fill=ink)


def draw_zener(draw, ox, oy):
    """稳压管电路：V1—R1—稳压管 VZ—RL。"""
    ink = (30, 28, 26)
    draw.line((ox + 80, oy + 40, ox + 620, oy + 40), fill=ink, width=4)
    draw.line((ox + 80, oy + 330, ox + 620, oy + 330), fill=ink, width=4)
    # V1（左侧源）
    draw.line((ox + 80, oy + 40, ox + 80, oy + 150), fill=ink, width=4)
    draw.line((ox + 50, oy + 150, ox + 110, oy + 150), fill=ink, width=5)
    draw.line((ox + 65, oy + 170, ox + 95, oy + 170), fill=ink, width=4)
    draw.line((ox + 80, oy + 170, ox + 80, oy + 330), fill=ink, width=4)
    draw.text((ox + 15, oy + 195), "V1", font=F(30), fill=ink)
    draw.text((ox + 120, oy + 145), "15V", font=F(30), fill=ink)
    # R1（顶边）
    draw.rectangle((ox + 230, oy + 20, ox + 320, oy + 60), outline=ink, width=4)
    draw.text((ox + 240, oy + 68), "R1 1kΩ", font=F(30), fill=ink)
    # 稳压管（竖直支路）
    draw.line((ox + 400, oy + 40, ox + 400, oy + 150), fill=ink, width=4)
    draw.line((ox + 375, oy + 150, ox + 425, oy + 150), fill=ink, width=6)
    draw.line((ox + 375, oy + 165, ox + 425, oy + 165), fill=ink, width=4)
    draw.line((ox + 390, oy + 165, ox + 375, oy + 178), fill=ink, width=4)
    draw.line((ox + 400, oy + 178, ox + 400, oy + 330), fill=ink, width=4)
    draw.text((ox + 300, oy + 195), "VZ 6.8V", font=F(30), fill=ink)
    draw.text((ox + 300, oy + 235), "IZmin=5mA", font=F(26), fill=ink)
    draw.text((ox + 300, oy + 268), "IZmax=40mA", font=F(26), fill=ink)
    # RL（负载）
    draw.line((ox + 560, oy + 40, ox + 560, oy + 160), fill=ink, width=4)
    draw.rectangle((ox + 545, oy + 160, ox + 575, oy + 230), outline=ink, width=4)
    draw.line((ox + 560, oy + 230, ox + 560, oy + 330), fill=ink, width=4)
    draw.text((ox + 585, oy + 175), "RL 2kΩ", font=F(30), fill=ink)


# ---------------------------------------------------------------------------
# 手写风格绘制（PIL 笔画 + 抖动）
# ---------------------------------------------------------------------------
def hand_text(img, draw, text, x, y, size=54, rng=None, color=(35, 30, 80)):
    """手写风格：Segoe Script + 逐字符随机偏移/旋转 + 笔画抖动。"""
    if rng is None:
        rng = random.Random(0)
    try:
        font = ImageFont.truetype(SEGOESC, size)
    except OSError:
        font = ImageFont.truetype(TIMES, size)
    cx = x
    for ch in text:
        dx = rng.randint(-3, 3)
        dy = rng.randint(-4, 4)
        draw.text((cx + dx, y + dy), ch, font=font, fill=color)
        cx += draw.textlength(ch, font=font) + rng.randint(-2, 2)
    return cx


def hand_underline(draw, x0, x1, y, rng, color=(35, 30, 80)):
    """手写波浪下划线。"""
    steps = 14
    for k in range(steps):
        xa = x0 + (x1 - x0) * k / steps
        xb = x0 + (x1 - x0) * (k + 1) / steps
        ya = y + rng.randint(-2, 2)
        yb = y + rng.randint(-2, 2)
        draw.line((xa, ya, xb, yb), fill=color, width=3)


# ---------------------------------------------------------------------------
# 拍照退化
# ---------------------------------------------------------------------------
def degrade(img, seed):
    rng = random.Random(seed)
    w, h = img.size
    quad = []
    for cx, cy in ((0, 0), (0, h), (w, h), (w, 0)):
        dx = rng.uniform(0.01, 0.04) * w * rng.choice((-1, 1))
        dy = rng.uniform(0.01, 0.04) * h * rng.choice((-1, 1))
        quad.extend((cx + dx, cy + dy))
    img = img.transform((w, h), Image.QUAD, data=quad,
                        resample=Image.BICUBIC, fillcolor=(255, 255, 255))
    img = img.rotate(rng.uniform(-1.5, 1.5), resample=Image.BICUBIC,
                     expand=True, fillcolor=(255, 255, 255))
    img = img.filter(ImageFilter.GaussianBlur(rng.uniform(0.5, 1.0)))
    px = np.asarray(img).astype(np.float32)
    px *= rng.uniform(0.9, 1.1)                       # 亮度
    nrand = np.random.default_rng(seed)               # 固定种子纸纹噪声
    px += nrand.normal(0, 5.0, px.shape)              # 纸纹噪声
    px = np.clip(px, 0, 255).astype(np.uint8)
    out = Image.fromarray(px)
    return out


def save_page(img, name, seed):
    img = degrade(img, seed)
    path = os.path.join(HERE, name + ".jpg")
    img.save(path, "JPEG", quality=JPEG_Q)
    print("saved", path, img.size)
    return path


def main():
    # ---- T1-a：共射放大电路（印刷） ----
    img, draw = new_page()
    y = draw_lines(draw, T1_A_TEXT, 90, 90, F(42))
    draw_amp_circuit(draw, 380, y + 60)
    img = save_page(img, "T1-a", SEEDS["T1-a"])

    # ---- T1-b：简支梁（印刷） ----
    img, draw = new_page()
    y = draw_lines(draw, T1_B_TEXT, 90, 90, F(42))
    draw_beam(draw, 330, y + 80)
    img = save_page(img, "T1-b", SEEDS["T1-b"])

    # ---- T1-c：离散信号（印刷，纯文本） ----
    img, draw = new_page()
    draw_lines(draw, T1_C_TEXT, 90, 110, F(44), gap=76)
    # 谱线示意（题面要求画的示意图轮廓——只画坐标轴，题面让学生画谱线）
    draw.line((200, 1500, 1500, 1500), fill=(30, 28, 26), width=4)
    draw.line((200, 1500, 200, 900), fill=(30, 28, 26), width=4)
    img.save(os.path.join(HERE, "T1-c-raw.png"))
    img = save_page(img, "T1-c", SEEDS["T1-c"])

    # ---- T1-d：稳压电路（印刷） ----
    img, draw = new_page()
    y = draw_lines(draw, T1_D_TEXT, 90, 90, F(42))
    draw_zener(draw, 420, y + 70)
    img = save_page(img, "T1-d", SEEDS["T1-d"])

    # ---- T1-e：手写风格 ----
    img, draw = new_page()
    y = draw_lines(draw, T1_E_TEXT, 90, 90, F(42))
    rng = random.Random(505)
    # 手写参数区（唯一参数来源——印刷文本不重复这些值）
    y += 30
    cx = hand_text(img, draw, "RC=4.7kΩ  C1=10μF", 130, y, size=56, rng=rng)
    hand_underline(draw, 120, cx, y + 78, rng)
    cx = hand_text(img, draw, "VCC=12V  β=100", 130, y + 130, size=56, rng=rng)
    hand_underline(draw, 120, cx, y + 208, rng)
    # 直流通路简图（无值标签——值全在上面的手写区）
    ink = (30, 28, 26)
    oy2 = y + 420
    draw.line((300, oy2, 1000, oy2), fill=ink, width=4)
    draw.line((300, oy2 + 400, 1000, oy2 + 400), fill=ink, width=4)
    draw.line((500, oy2, 500, oy2 + 130), fill=ink, width=4)
    draw.rectangle((480, oy2 + 130, 520, oy2 + 200), outline=ink, width=4)
    draw.text((530, oy2 + 145), "R1", font=F(30), fill=ink)
    draw.line((500, oy2 + 200, 500, oy2 + 260), fill=ink, width=4)
    draw.rectangle((480, oy2 + 260, 520, oy2 + 330), outline=ink, width=4)
    draw.text((530, oy2 + 275), "R2", font=F(30), fill=ink)
    draw.line((500, oy2 + 330, 500, oy2 + 400), fill=ink, width=4)
    draw.line((500, oy2 + 260, 700, oy2 + 260), fill=ink, width=4)
    draw.line((680, oy2 + 180, 680, oy2 + 270), fill=ink, width=6)
    draw.line((680, oy2 + 190, 760, oy2 + 160), fill=ink, width=4)
    draw.line((680, oy2 + 260, 760, oy2 + 300), fill=ink, width=4)
    draw.line((760, oy2 + 160, 760, oy2), fill=ink, width=4)
    draw.rectangle((740, oy2 + 40, 780, oy2 + 110), outline=ink, width=4)
    draw.text((790, oy2 + 55), "RC", font=F(30), fill=ink)
    draw.line((760, oy2 + 300, 760, oy2 + 330), fill=ink, width=4)
    draw.rectangle((740, oy2 + 330, 780, oy2 + 375), outline=ink, width=4)
    draw.text((790, oy2 + 338), "RE", font=F(30), fill=ink)
    draw.line((760, oy2 + 375, 760, oy2 + 400), fill=ink, width=4)
    for k, half in enumerate((36, 24, 12)):
        draw.line((500 - half, oy2 + 408 + k * 10, 500 + half,
                   oy2 + 408 + k * 10), fill=ink, width=4)
    img = save_page(img, "T1-e", SEEDS["T1-e"])
    print("DONE 5 images")


if __name__ == "__main__":
    main()
