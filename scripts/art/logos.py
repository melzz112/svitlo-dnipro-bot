"""Плоскі картинки «Дніпрополії»: клітинки, фішки й обкладинка. Усе намальовано тут, офіційних логотипів немає.

python scripts/art/logos.py  ->  games/static/art/{wide,tall,nook,balls,hero_dnipro}.webp
SVG з текстом знімає Chrome (шрифти Windows), тому на сервері цей скрипт не потрібен.
Порядок картинок у смугах той самий, що WIDE, TALL, NOOK у dnipro.js.
"""
import math
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image

OUT = Path(__file__).resolve().parents[2] / "games" / "static" / "art"
CHROME = os.environ.get("CHROME", r"C:\Program Files\Google\Chrome\Application\chrome.exe")
BLACK, BAHN, SERIF, IMPACT = "Arial Black", "Bahnschrift", "Georgia", "Impact"


# ---------- цеглинки ----------
def t(x, y, s, size, fill="#1d2228", font=BAHN, w=700, fit=None, extra=""):
    """Напис по центру; fit — ширина, у яку його вписати."""
    f = f' textLength="{fit}" lengthAdjust="spacingAndGlyphs"' if fit else ""
    return f'<text x="{x}" y="{y}" font-family="{font}" font-size="{size}" font-weight="{w}" fill="{fill}" text-anchor="middle"{f} {extra}>{s}</text>'


def p(d, fill="none", stroke=None, w=0, extra=""):
    st = f' stroke="{stroke}" stroke-width="{w}" stroke-linecap="round" stroke-linejoin="round"' if stroke else ""
    return f'<path d="{d}" fill="{fill}"{st} {extra}/>'


def r(x, y, w, h, fill, rx=0, extra=""):
    return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" fill="{fill}" {extra}/>'


def c(x, y, q, fill, stroke=None, w=0):
    st = f' stroke="{stroke}" stroke-width="{w}"' if stroke else ""
    return f'<circle cx="{x}" cy="{y}" r="{q}" fill="{fill}"{st}/>'


def g(s, x=0, y=0, k=1.0, rot=0):
    return f'<g transform="translate({x} {y}) rotate({rot}) scale({k})">{s}</g>'


def waves(x, y, n, step, col, w=3):
    d = f"M{x} {y}" + "".join(f"q{step / 4} {-step / 5} {step / 2} 0t{step / 2} 0" for _ in range(n))
    return p(d, stroke=col, w=w)


def star(x, y, q, col):
    pts = " ".join(f"{x + (q if i % 2 == 0 else q * .42) * math.sin(math.pi * i / 5):.1f},{y - (q if i % 2 == 0 else q * .42) * math.cos(math.pi * i / 5):.1f}" for i in range(10))
    return f'<polygon points="{pts}" fill="{col}"/>'


def bolt(x, y, k, col):
    return g(p("M6 -22L-12 4H-2L-7 22L13 -6H2Z", col), x, y, k)


def windows(x, y, nx, ny, dx, dy, w, h, col, rx=0):
    return "".join(r(x + i * dx, y + j * dy, w, h, col, rx) for i in range(nx) for j in range(ny))


# ---------- предмети ----------
def paper():
    return (r(6, -2, 44, 54, "#c7ced7", 2, 'transform="rotate(7 28 25)"') + r(0, 0, 44, 54, "#fff", 2, 'stroke="#8d98a5" stroke-width="1.6"')
            + r(4, 5, 36, 9, "#c62a33") + t(22, 12.6, "НОВИНИ", 8.4, "#fff", w=700, fit=31) + r(4, 18, 17, 15, "#2f86c8") + p("M4 33L11 24L15 28L18 25L21 29V33Z", "#fff") + c(17, 21.5, 2, "#ffd34d")
            + "".join(r(24, 18 + i * 4.4, 16, 2, "#7d8894") for i in range(4)) + "".join(r(4, 38 + i * 4.4, 36 if i < 2 else 22, 2, "#7d8894") for i in range(3)))


def rocket():
    return (p("M-7 34Q0 62 7 34Z", "#ff9d1e") + p("M-4 34Q0 50 4 34Z", "#ffe08a") + p("M-11 14L-23 32V40L-9 31ZM11 14L23 32V40L9 31Z", "#1a4f9c")
            + p("M0 -44C15 -28 16 6 9 34H-9C-16 6 -15 -28 0 -44Z", "#e9eef5", "#1a4f9c", 2.6) + p("M0 -44C8 -35 12 -25 13 -15H-13C-12 -25 -8 -35 0 -44Z", "#d42f3a") + c(0, -4, 6.4, "#4aa8e8", "#1a4f9c", 2.6) + r(-12.6, 14, 25.2, 5, "#ffd23f"))


def tram():
    return (p("M0 -44L-12 -54H12Z", "none", "#454e59", 2.4) + r(-25, -44, 50, 70, "#c8232e", 9) + r(-25, -8, 50, 7, "#fff3d8") + p("M-19 -34H19V-12H-19Z", "#9fd3ee") + p("M-19 -34H-4L-14 -12H-19Z", "#c9e9f8")
            + r(-11, -42, 22, 6, "#1d2228", 1.5) + t(0, -37.2, "1", 6, "#ffcf3f") + c(-16, 9, 4.6, "#fff0b0") + c(16, 9, 4.6, "#fff0b0") + r(-20, 18, 40, 5, "#8e1620", 2) + r(-17, 26, 34, 4, "#454e59") + p("M-28 33H28", stroke="#7d8894", w=3))


def train():
    return (p("M-26 26V-20Q-26 -42 0 -42Q26 -42 26 -20V26Z", "#1d5fae") + p("M-18 -18Q-18 -32 0 -32Q18 -32 18 -18V-6H-18Z", "#bfe3f6") + r(-26, 2, 52, 8, "#ffd23f") + c(-15, 18, 4.4, "#fff3c4") + c(15, 18, 4.4, "#fff3c4") + r(-8, -39, 16, 4, "#ffd23f", 2)
            + p("M-16 28L-28 44M16 28L28 44M-21 36H21M-25 41H25", stroke="#5b6672", w=3.2))


def tree(col="#2f8f46"):
    return r(-4, 10, 8, 24, "#7a4a28") + c(0, -14, 21, col) + c(-14, 0, 15, col) + c(14, 0, 15, col) + c(-6, -18, 9, "#55b35e") + c(8, -4, 7, "#55b35e")


def dome(x, y, k):
    return g(p("M0 -20C3 -13 13 -10 11 0C10 4 6 5 6 7H-6C-6 5 -10 4 -11 0C-13 -10 -3 -13 0 -20Z", "#e9b227") + p("M0 -20V-31M-4 -27H4", stroke="#c98f10", w=2), x, y, k)


def island():
    return (r(-17, 2, 34, 24, "#fff", 0, 'stroke="#b9c3ce" stroke-width="1.6"') + r(-7, -9, 14, 12, "#fff", 0, 'stroke="#b9c3ce" stroke-width="1.6"') + dome(0, -14, 1) + dome(-13, -1, .55) + dome(13, -1, .55) + p("M-4 26V16A4 4 0 0 1 4 16V26Z", "#4b7fb5")
            + p("M-32 30Q0 18 32 30Z", "#4f9e52") + waves(-32, 35, 4, 16, "#2f86c8", 3) + waves(-24, 42, 3, 16, "#7dbde6", 3))


def wheel():
    s = c(0, 0, 25, "none", "#1a4f9c", 3) + c(0, 0, 4, "#1a4f9c") + p("M-14 34L0 0L14 34", stroke="#1a4f9c", w=3.2)
    for i in range(8):
        a = math.pi * i / 4
        x, y = 25 * math.cos(a), 25 * math.sin(a)
        s += p(f"M0 0L{x:.1f} {y:.1f}", stroke="#8fb4dc", w=1.4) + c(round(x, 1), round(y, 1), 5, ("#d42f3a", "#ffb81f", "#2f9e5b", "#2f86e0")[i % 4])
    return s


def bag(col, s, size, font=BLACK, ink="#fff"):
    return p("M-24 -14H24L28 26H-28Z", col) + p("M-10 -10V-20Q-10 -30 0 -30Q10 -30 10 -20V-10", stroke=col, w=4) + t(0, 14, s, size, ink, font)


def plane(col="#1d5fae"):
    return p("M44 0C44 -5 34 -7 24 -7H12L-8 -34H-17L-7 -7H-24L-34 -18H-41L-35 0L-41 18H-34L-24 7H-7L-17 34H-8L12 7H24C34 7 44 5 44 0Z", col)


# ---------- клітинки 132x84 (бокові) ----------
def swoosh(col, a=6, b=126, y=66):
    return p(f"M{a} {y}Q{(a + b) / 2} {y + 9} {b} {y - 4}Q{(a + b) / 2} {y + 15} {a} {y}Z", col)


WIDE = {
    "news": g(paper(), 42, 13, 1.12),
    "bill": g(p("M0 0H52V66L45 61L39 66L32 61L26 66L20 61L13 66L7 61L0 66Z", "#fff", "#8d98a5", 1.8) + r(7, 8, 26, 4, "#7d8894") + r(7, 16, 18, 4, "#b4bdc8") + r(7, 47, 38, 7, "#c62a33") + bolt(31, 31, .72, "#f2a516"), 40, 8),
    "Набережна": g(wheel(), 66, 34, .86) + waves(10, 60, 7, 16, "#2f86c8", 3.4) + t(66, 79, "НАБЕРЕЖНА", 17, "#1a4f9c", fit=112),
    "Цирк": g(p("M-46 22Q-46 -6 0 -22Q46 -6 46 22Z", "#d42f3a") + "".join(p(f"M0 -22Q{a} -6 {a * 1.12:.1f} 22H{a * 1.12 + 11:.1f}Q{a + 9} -6 0 -22Z", "#fff") for a in (-34, -14, 6, 26)) + p("M0 -22V-34M0 -34L13 -30L0 -26", "#ffb81f", "#e0980c", 1.6) + r(-46, 20, 92, 5, "#ffb81f", 2), 66, 37) + t(66, 81, "ЦИРК", 20, "#b01d28", BLACK, 900, 70),
    "ДТЕК": bolt(20, 42, 1.36, "#f5a800") + t(87, 53, "ДТЕК", 31, "#23282f", BLACK, 900, 80) + r(48, 62, 78, 5, "#f5a800"),
    "Оперний театр": g(p("M-40 -8L0 -28L40 -8Z", "#8c2340") + r(-38, -7, 76, 5, "#d9b45a") + "".join(r(-34 + i * 15.2, -1, 7.4, 23, "#f0e2bd", 0, 'stroke="#c4a45a" stroke-width="1"') for i in range(5)) + r(-42, 22, 84, 5, "#8c2340") + c(0, -15, 4, "#d9b45a"), 66, 33) + t(66, 79, "ОПЕРНИЙ", 17, "#8c2340", SERIF, 700, 100),
    "Дніпро-Арена": g(p("M-52 8Q-52 -20 0 -22Q52 -20 52 8Q0 26 -52 8Z", "#1d5fae") + p("M-40 5Q-38 -10 0 -11Q38 -10 40 5Q0 16 -40 5Z", "#3fa650") + p("M0 -11V12.4M-20 -9Q-24 2 -20 10.6M20 -9Q24 2 20 10.6", stroke="#fff", w=1.6) + p("M-46 -9L-48 -28M46 -9L48 -28", stroke="#5b6672", w=2.6) + r(-55, -34, 13, 7, "#ffd23f", 1.5) + r(42, -34, 13, 7, "#ffd23f", 1.5), 66, 39) + t(66, 80, "ДНІПРО-АРЕНА", 16, "#1a4f9c", BLACK, 900, 122),
    "Метро": c(34, 42, 27, "#d0202c") + p("M19 56L27 28L34 46L41 28L49 56", stroke="#fff", w=6.6) + t(95, 50, "МЕТРО", 24, "#d0202c", BAHN, 700, 62),
    "EVA": t(66, 53, "EVA", 48, "#e0257d", SERIF, 700, 104) + p("M20 65C44 57 88 73 112 63", stroke="#7cbf3f", w=4) + p("M112 63C109 54 117 50 124 51C124 59 119 64 112 63Z", "#7cbf3f"),
    "VARUS": r(4, 21, 124, 42, "#f07c12", 8) + t(63, 52, "VARUS", 27, "#fff", BLACK, 900, 100) + p("M106 21C104 9 113 4 124 5C125 15 118 22 106 21Z", "#4fa83d") + p("M108 19Q113 12 120 9", stroke="#2f7d25", w=1.6),
    "АТБ": r(9, 15, 114, 54, "#1657b0", 6) + p("M9 57H123V63Q123 69 117 69H15Q9 69 9 63Z", "#e2252f") + t(66, 52, "АТБ", 39, "#fff", BLACK, 900, 92, 'font-style="italic"'),
    "Axelhof": g(r(-19, -19, 38, 38, "none", 0, 'stroke="#a07a2c" stroke-width="2.6" transform="rotate(45)"') + t(0, 11, "A", 32, "#6b1f2e", SERIF), 66, 31, .92) + t(66, 77, "AXELHOF", 18, "#6b1f2e", SERIF, 700, 104),
    "Водоканал": g(p("M0 -30C14 -10 20 0 20 11A20 20 0 0 1 -20 11C-20 0 -14 -10 0 -30Z", "#2196d8") + p("M-11 12A11 11 0 0 0 0 23", stroke="#fff", w=3.4), 66, 32, .94) + t(66, 79, "ВОДОКАНАЛ", 17, "#1571ab", BAHN, 700, 114),
    "Гранд Готель Україна": g(r(-42, -8, 84, 30, "#e9d3a4") + p("M-46 -8H46L40 -16H-40Z", "#4c7a63") + p("M-11 -16V-30Q0 -42 11 -30V-16Z", "#4c7a63") + p("M0 -36V-45M-34 -16V-26L-29 -16M34 -16V-26L29 -16", stroke="#4c7a63", w=3) + windows(-37, -3, 7, 2, 11.6, 12, 5, 8, "#5a4326", 1) + r(-6, 9, 12, 13, "#7b2430"), 66, 39, .95) + t(66, 79, "ГРАНД ГОТЕЛЬ", 15, "#345a48", SERIF, 700, 118),
    "Алюмаш": g(p("M-26 -20H26V-12H8V-4H18V4H8V12H26V20H-26V12H-8V4H-18V-4H-8V-12H-26Z", "#aab6c3", "#5f6f80", 2.2) + p("M-24 -17.5H24M-24 14.5H24", stroke="#e8eef4", w=2.2), 66, 30, 1.05) + t(66, 77, "АЛЮМАШ", 21, "#42566b", BLACK, 900, 108),
    "ЮМЗ": g(c(-19, 13, 16, "#23282f") + c(-19, 13, 7, "#ffd23f") + c(25, 19, 10, "#23282f") + c(25, 19, 4.4, "#ffd23f") + p("M-8 -4H32Q36 -4 36 2V13H33A9 9 0 0 0 16 17H-2A18 18 0 0 0 -8 0Z", "#1f6fc4") + p("M-29 -6V-29H1L5 -4H-8Q-14 -9 -29 -6Z", "#1f6fc4") + p("M-25 -11V-25H-2L0 -9Q-12 -13 -25 -11Z", "#bfe3f6") + r(20, -18, 4, 14, "#454e59") + c(25, -24, 3.6, "#c3ccd6") + c(31, -30, 5, "#dbe1e8"), 38, 46, .92) + t(105, 58, "ЮМЗ", 27, "#d42f3a", IMPACT, 400, 46),
    "Інтерпайп": g("".join(c(x, y, 12, "#fff", "#ee7a10", 6.4) for x, y in ((-28, 0), (0, 0), (28, 0), (-14, -20), (14, -20))), 66, 38, .84) + t(66, 77, "ІНТЕРПАЙП", 20, "#23282f", BAHN, 700, 118),
    "Аеропорт": g(plane(), 66, 33, .82, -18) + t(66, 80, "АЕРОПОРТ", 18, "#1a4f9c", BAHN, 700, 106),
    "КБ «Південне»": g(f'<ellipse rx="42" ry="13" fill="none" stroke="#d42f3a" stroke-width="3" transform="rotate(-18)"/>' + c(0, 0, 17, "#1a4f9c") + p("M-15 -7Q0 1 15 -7M-15 8Q0 0 15 8M0 -17V17", stroke="#7db0e6", w=1.7) + g(r(-5, -5, 10, 10, "#ffd23f", 1.5) + r(-18, -3.6, 11, 7, "#4aa8e8") + r(7, -3.6, 11, 7, "#4aa8e8"), 38, -14, .82, -25), 66, 31) + t(66, 79, "КБ ПІВДЕННЕ", 17, "#1a4f9c", BAHN, 700, 118),
    "Південмаш": g(rocket(), 25, 38, .84, 14) + t(87, 45, "ПІВДЕН", 20, "#1a4f9c", BLACK, 900, 78) + t(87, 64, "МАШ", 20, "#d42f3a", BLACK, 900, 50),
}
# ---------- клітинки 78x120 (верх і низ) ----------
TALL = {
    "news": g(paper(), 13, 28, 1.14),
    "АЛЛО": g(c(0, 0, 27, "#e3222c") + p("M-14 -13C-18 -4 -8 14 6 17C12 18 15 13 13 10L6 5L1 8C-4 6 -8 0 -8 -4L-3 -7L-5 -16C-8 -19 -13 -16 -14 -13Z", "#fff"), 39, 42) + t(39, 101, "АЛЛО", 24, "#23282f", BLACK, 900, 70),
    "COMFY": g(p("M-29 -22H29Q33 -22 33 -18V14Q33 18 29 18H2L-11 30V18H-29Q-33 18 -33 14V-18Q-33 -22 -29 -22Z", "#62b32e") + p("M-15 -3Q0 13 15 -3", stroke="#fff", w=5) + c(-12, -11, 3.4, "#fff") + c(12, -11, 3.4, "#fff"), 39, 43) + t(39, 101, "COMFY", 22, "#3d8418", BLACK, 900, 71),
    "Трамвай": g(tram(), 39, 58, .96) + t(39, 111, "Трамвай", 19, "#b01d28", BAHN, 700, 68),
    "Парк Шевченка": g(tree(), 39, 42, 1.0) + r(18, 74, 42, 3, "#7a4a28") + t(39, 94, "Парк", 18, "#256e37", BAHN, 700) + t(39, 111, "Шевченка", 18, "#256e37", BAHN, 700, 72),
    "Монастирський острів": g(island(), 39, 46, 1.08) + t(39, 111, "Острів", 20, "#1a5f9c", BAHN, 700, 62),
    "Озерка": g(p("M-30 -24H30L34 -6H-34Z", "#d42f3a") + "".join(p(f"M{-18 + i * 24} -24H{-6 + i * 24}L{-6.8 + i * 27.2:.1f} -6H{-20.4 + i * 27.2:.1f}Z", "#fff") for i in range(2)) + p("M-34 -6A6.8 6.8 0 0 0 -20.4 -6A6.8 6.8 0 0 0 -6.8 -6A6.8 6.8 0 0 0 6.8 -6A6.8 6.8 0 0 0 20.4 -6A6.8 6.8 0 0 0 34 -6Z", "#a81f2b") + r(-29, 0, 3.4, 34, "#7a4a28") + r(25.6, 0, 3.4, 34, "#7a4a28") + r(-31, 18, 62, 16, "#b8743c", 2) + c(-18, 13, 8, "#e5392f") + c(-2, 12, 8.6, "#f5a11a") + c(14, 13, 8, "#5cab3a"), 39, 46) + t(39, 104, "Озерка", 21, "#8e1620", BAHN, 700, 68),
    "Караван": g(p("M-30 26V4C-31 -6 -24 -10 -18 -9C-14 -20 -6 -20 -3 -9C1 -20 9 -20 12 -8C15 -4 17 -4 18 -10V-22Q18 -28 24 -28H31Q35 -27 34 -22L26 -19V-4C26 6 20 8 17 9V26H12V11H-19V26H-24V8Z", "#d98e2b") + p("M-13 -4H8L5 5H-10Z", "#a8323a") + c(26, -24, 1.5, "#23282f") + p("M-34 27H34", stroke="#e8bf7a", w=3.4), 39, 48) + t(39, 101, "Караван", 20, "#a5610f", BAHN, 700, 72),
    "МОСТ-Сіті": g(r(-22, -34, 17, 48, "#2f5f96") + r(3, -24, 17, 38, "#4b84c4") + windows(-19, -30, 2, 7, 6.6, 6, 4, 3.6, "#cfe6fb") + windows(6, -20, 2, 5, 6.6, 6, 4, 3.6, "#e2f1ff") + p("M-34 14H34M-34 26Q-17 4 0 26Q17 4 34 26", stroke="#23405f", w=4), 39, 47) + t(39, 95, "МОСТ", 21, "#23405f", BLACK, 900, 66) + t(39, 112, "сіті", 17, "#4b84c4", BAHN, 700),
    "Вокзал": g(train(), 39, 48, .96) + t(39, 111, "Вокзал", 20, "#1a4f9c", BAHN, 700, 66),
    "Готель «Парус»": g(p("M-22 32V22C-20 -8 -6 -30 20 -42V32Z", "#cfd9e4", "#5f7489", 2.2) + "".join(p(f"M{-21 + (i * i) * .62:.1f} {24 - i * 9}H20", stroke="#7f95aa", w=1.6) for i in range(7)) + p("M20 -42V32H12V-38Z", "#2f86e0") + p("M12 -4H20V32H12Z", "#ffd23f") + waves(-32, 39, 4, 16, "#2f86c8", 3.2), 39, 49) + t(39, 111, "Парус", 21, "#2b4a68", BAHN, 700, 60),
}
# ---------- кути 132x120 ----------
NOOK = {
    "start": g(p("M-44 -12H8V-34L50 0L8 34V12H-44Z", "#2f9e4b") + p("M-38 -6H14V-20L39 0", stroke="#7fd08d", w=3.4), 66, 45) + t(66, 105, "СТАРТ", 25, "#1f7a37", BLACK, 900, 100),
    "dark": g(r(-9, -8, 18, 40, "#fff6dc", 2, 'stroke="#d9c48c" stroke-width="1.6"') + p("M-9 -8Q-9 6 -5 4Q-2 2 0 -8Z", "#e9d9a4") + p("M0 -44C10 -30 11 -24 8 -17A9 9 0 0 1 -8 -17C-11 -24 -5 -30 0 -44Z", "#ffa21a") + p("M0 -31C5 -24 5 -20 3 -17A4 4 0 0 1 -3 -17C-5 -20 -3 -25 0 -31Z", "#fff0a8") + p("M-28 30H28Q26 42 0 42Q-26 42 -28 30Z", "#c98f2a") + p("M27 33A8 8 0 1 1 25 39", stroke="#c98f2a", w=4), 62, 48, .95) + t(66, 109, "БЕЗ СВІТЛА", 19, "#2b333d", BAHN, 700, 112),
    "park": g(p("M0 -46L16 -22H8L24 0H13L32 26H-32L-13 0H-24L-8 -22H-16Z", "#24833f") + p("M0 -46L16 -22H8L24 0H13L32 26H0Z", "#1b6b33") + r(-5, 26, 10, 9, "#7a4a28") + star(0, -47, 9, "#ffc62b") + "".join(c(x, y, 3.7, q) for x, y, q in ((-6, -20, "#e5392f"), (6, -8, "#ffc62b"), (-10, 2, "#4aa8e8"), (12, 12, "#e5392f"), (-16, 18, "#ffc62b"), (0, 14, "#fff"))), 66, 53, .98) + t(66, 110, "ПАРК ГЛОБИ", 19, "#1b6b33", BAHN, 700, 114),
    "go_dark": g(r(-29, -38, 58, 72, "#dfe5ec", 7, 'stroke="#8d98a5" stroke-width="2.4"') + r(-15, -22, 30, 44, "#2b333d", 4) + p("M-11 2H11V16Q11 19 8 19H-8Q-11 19 -11 16Z", "#e2252f") + t(0, -7, "0", 13, "#fff", BLACK, 900) + c(-20, -29, 3, "#8d98a5") + c(20, -29, 3, "#8d98a5") + c(-20, 26, 3, "#8d98a5") + c(20, 26, 3, "#8d98a5"), 66, 45) + t(66, 108, "ВІДКЛЮЧЕННЯ", 18, "#b01d28", BAHN, 700, 122),
}


def flake(col="#fff"):
    arm = p("M0 0V-22M0 -13L-7 -19M0 -13L7 -19", stroke=col, w=4)
    return "".join(g(arm, rot=60 * i) for i in range(6))


def ball(col, deep, lite):
    return (r(-8, -47, 16, 10, "#f0bb35", 3) + c(0, 0, 40, col) + p("M29 -27A40 40 0 1 1 -33 23A44 44 0 0 0 29 -27Z", deep) + p("M-27 -14A31 31 0 0 1 -10 -29", stroke=lite, w=6) + g(flake(), 0, 2, .96))


BALLS = [ball("#dd3b45", "#b3232f", "#f7a9ac"), ball("#2f86e0", "#1b5cab", "#a5d0f8"), ball("#eda41c", "#c17d08", "#fbd98e"), ball("#35a853", "#1d7a39", "#abe0b4")]


# ---------- знімок ----------
def shoot(html, w, h, name):
    with tempfile.TemporaryDirectory() as d:
        page, png = Path(d) / "p.html", Path(d) / "p.png"
        page.write_text(f"<!doctype html><meta charset=utf-8><style>*{{margin:0;padding:0;box-sizing:border-box}}body{{width:{w}px;height:{h}px;overflow:hidden}}svg{{display:block}}</style>{html}", encoding="utf-8")
        subprocess.run([CHROME, "--headless=new", f"--user-data-dir={Path(d) / 'u'}", "--hide-scrollbars", "--force-device-scale-factor=1", "--default-background-color=00000000",
                        f"--window-size={w},{h}", f"--screenshot={png}", page.as_uri()], check=True, capture_output=True, timeout=60)
        im = Image.open(png).convert("RGBA")
    im.save(OUT / f"{name}.webp", quality=88, method=6)
    print(f"{name:12}{im.width}x{im.height}  {(OUT / f'{name}.webp').stat().st_size // 1024} КБ")


def strip(items, vw, vh, cols, k, name):
    w, h = round(vw * k), round(vh * k)
    rows = math.ceil(len(items) / cols)
    s = "".join(f'<svg style="position:absolute;left:{i % cols * w}px;top:{i // cols * h}px" width="{w}" height="{h}" viewBox="0 0 {vw} {vh}">{x}</svg>' for i, x in enumerate(items))
    shoot(s, w * cols, h * rows, name)


def cover():
    """Обкладинка в лобі: те саме поле під кутом, гірлянда й дві фішки."""
    area = ["#129c92", "#d9508f", "#7a5a48", "#8461d0", "#c2622c", "#1d6fb8", "#5b7083", "#b0304a"]

    def tile(key, k, i, price):
        return f'<div class="t" style="--c:{area[k]}"><em>{price} ₴</em><svg viewBox="0 0 132 84" width="200" height="127">{WIDE[key]}</svg></div>'

    rows = [["АТБ", "Метро", "Південмаш", "Дніпро-Арена", "EVA"], ["Водоканал", "ЮМЗ", "КБ «Південне»", "Інтерпайп", "Цирк"], ["VARUS", "Набережна", "Axelhof", "ДТЕК", "Аеропорт"]]
    price = [[220, 180, 400, 180, 200], [150, 320, 360, 340, 160], [200, 150, 280, 150, 180]]
    html = "".join(f'<div class="r" style="margin-left:{-70 + j * 60}px">{"".join(tile(x, (j * 3 + i * 2) % 8, i, price[j][i]) for i, x in enumerate(row))}</div>' for j, row in enumerate(rows))
    pts = [(20 + i * 75, 22 + 34 * abs(math.sin(i * .62))) for i in range(16)]
    wire = p("M" + "L".join(f"{x:.0f} {y:.0f}" for x, y in pts), stroke="#3d5a45", w=4)
    lamps = "".join(f'<circle cx="{x:.0f}" cy="{y + 8:.0f}" r="34" fill="url(#g)"/><circle cx="{x:.0f}" cy="{y + 8:.0f}" r="7" fill="#fff3cf"/>' for x, y in pts)
    toks = g(BALLS[0], 690, 300, 1.05, -8) + g(BALLS[1], 985, 175, .95, 10)
    shoot(f"""<style>body{{background:#22272d;perspective:1300px}}.f{{position:absolute;left:-40px;top:-70px;transform:rotateX(34deg) rotateZ(-9deg);transform-origin:50% 50%}}
      .r{{display:flex;gap:8px;margin-bottom:8px}}.t{{width:236px;height:196px;background:linear-gradient(160deg,#fff,#e6eaef);display:flex;flex-direction:column;align-items:center;gap:14px;border-radius:3px;box-shadow:0 10px 22px rgba(0,0,0,.5)}}
      .t em{{width:100%;height:36px;background:var(--c);color:#fff;font:700 25px/36px Bahnschrift;text-align:center;border-radius:3px 3px 0 0}}</style>
      <div class="f">{html}</div><svg style="position:absolute;inset:0" width="1086" height="480"><defs><radialGradient id="g"><stop offset="0" stop-color="#ffd27a" stop-opacity=".85"/><stop offset=".4" stop-color="#ffa53c" stop-opacity=".28"/><stop offset="1" stop-color="#ff8a28" stop-opacity="0"/></radialGradient>
      <filter id="s"><feDropShadow dx="0" dy="9" stdDeviation="9" flood-opacity=".5"/></filter></defs>{wire}{lamps}<g filter="url(#s)">{toks}</g></svg><div style="position:absolute;inset:0;background:linear-gradient(78deg,rgba(20,24,29,.97) 12%,rgba(20,24,29,.9) 34%,rgba(20,24,29,.45) 56%,transparent 74%)"></div>""", 1086, 480, "hero_dnipro")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    strip(list(WIDE.values()), 132, 84, 5, 2.4, "wide")
    strip(list(TALL.values()), 78, 120, 6, 2.4, "tall")
    strip(list(NOOK.values()), 132, 120, 4, 2.4, "nook")
    strip([g(b, 50, 54) for b in BALLS], 100, 100, 4, 1.28, "balls")
    cover()
    print("WIDE =", list(WIDE), "\nTALL =", list(TALL), "\nNOOK =", list(NOOK))
