"""Нічне місто: набережна Дніпра, ялинка, дошка, шашки, сорочки карт і малюнки у вікнах лобі.

python scripts/art/city.py  ->  games/static/art/{city_*,tree,cap,table,disc*,shirt*,chip,win_*}.webp
Святкове лежить окремими файлами (*_fest, tree, cap): після 7 січня сторінка просто їх не показує.
Одиниці — пікселі екрана 390 завширшки, усе знімається втричі більшим.
"""
import base64
import math
import random
import sys
from concurrent.futures import ThreadPoolExecutor

from logos import OUT, WIDE, shoot

WARM = ("#ffcf70", "#ffb84d", "#ffe2a0")
SNOW = "#dfe9f6"
HZ, TALL = 150, 276  # лінія берега і висота смуги міста; ті самі числа стоять у style.css
OWN = (("#dd3b45", "#8c1a25"), ("#2f86e0", "#144a89"), ("#eda41c", "#8f5c05"), ("#35a853", "#14592a"))


def pic(name, w, h, body, defs="", k=3):
    shoot(f'<svg viewBox="0 0 {w} {h}" width="{round(w * k)}" height="{round(h * k)}"><defs>{defs}</defs>{body}</svg>', round(w * k), round(h * k), name)


# ---------- місто ----------
def windows(rnd, x, y, w, h, lit, off, cw=5, ch=7, gx=4.5, gy=6):
    nx, ny = int((w - 6) // (cw + gx)), int((h - 8) // (ch + gy))
    ox, out = (w - (nx * (cw + gx) - gx)) / 2, ""
    for j in range(ny):
        for i in range(nx):
            on, a, c = rnd.random() < lit, rnd.uniform(.75, 1), rnd.choice(WARM)
            out += f'<rect x="{x + ox + i * (cw + gx):.1f}" y="{y + 8 + j * (ch + gy):.1f}" width="{cw}" height="{ch}" fill="{c if on else off}" opacity="{a if on else .55:.2f}"/>'
    return out


BLOCKS = ((-6, 52, 92, "#111d31"), (50, 34, 64, "#111d31"), (166, 40, 58, "#13213a"), (310, 34, 84, "#111d31"), (348, 50, 106, "#0f1a2d"))
TOWERS = ((92, 122), (128, 136))


def city(lit, off):
    rnd, y, x, b = random.Random(5), HZ, -8, ""
    while x < 400:  # далекий берег
        w, h = rnd.uniform(16, 34), rnd.uniform(26, 70)
        b += f'<rect x="{x:.0f}" y="{y - h:.0f}" width="{w:.0f}" height="{h:.0f}" fill="#1f3251"/>'
        x += w + rnd.uniform(-2, 5)
    for x, w, h, c in BLOCKS:
        b += f'<rect x="{x}" y="{y - h}" width="{w}" height="{h}" fill="{c}"/>' + windows(rnd, x, y - h, w, h, lit, off)
    for x, h in TOWERS:
        b += f'<path d="M{x} {y}V{y - h + 10}q15 -20 30 0V{y}z" fill="#0e192b"/>' + windows(rnd, x, y - h + 10, 30, h - 12, lit * 1.2, off, 4, 6, 3.5, 6)
    b += f'<path d="M244 {y}V{y - 128}C274 {y - 120} 298 {y - 70} 302 {y}z" fill="#0d1728"/>'  # «Парус»
    for j in range(9):
        for i in range(int((10 + j * 4) // 9) + 1):
            on, c = rnd.random() < lit, rnd.choice(WARM)
            b += f'<rect x="{249 + i * 9}" y="{y - 114 + j * 12.6:.1f}" width="5.5" height="5" fill="{c if on else off}" opacity="{1 if on else .7}"/>'
    b += f'<rect y="{y}" width="390" height="8" fill="#0a1220"/>'  # міст
    b += "".join(f'<path d="M{-10 + k * 50} {y + 8}q25 -2 50 0v14q-25 -22 -50 0z" fill="#0a1220"/>' for k in range(9))
    for _ in range(20):
        b += f'<rect x="{rnd.uniform(0, 350):.0f}" y="{y + rnd.uniform(34, 122):.0f}" width="{rnd.uniform(10, 40):.0f}" height="1.6" fill="#b8d0ea" opacity="{rnd.uniform(.08, .24):.2f}"/>'
    return b


def cap(rnd, x, y, w, t=5, waves=0):
    """Сніг на краю: згори рівний, знизу нерівний."""
    n = waves or max(3, int(w / 9))
    d = f"M{x - 1.5} {y + 2}Q{x - 1} {y - t} {x + 5} {y - t}H{x + w - 5}Q{x + w + 1} {y - t} {x + w + 1.5} {y + 2}"
    d += "".join(f"q{-(w + 3) / n / 2:.1f} {rnd.uniform(1, 5):.1f} {-(w + 3) / n:.1f} 0" for _ in range(n))
    return f'<path d="{d}z" fill="{SNOW}"/>'


def bulb(x, y, c, r=2.2):
    return f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r * 3.4:.1f}" fill="{c}" opacity=".22"/><circle cx="{x:.1f}" cy="{y:.1f}" r="{r}" fill="{c}"/>'


def city_fest():
    rnd, y = random.Random(8), HZ
    b = "".join(cap(rnd, x, y - h, w) for x, w, h, _ in BLOCKS)
    b += "".join(f'<path d="M{x - 1} {y - h + 12}q16 -24 32 0q-4 3 -8 0q-4 4 -8 1q-4 3 -8 -1q-4 3 -8 0z" fill="{SNOW}"/>' for x, h in TOWERS)
    b += f'<path d="M242.5 {y - 126}q2 -7 9 -4C274 {y - 120} 290 {y - 92} 297 {y - 52}C284 {y - 88} 268 {y - 110} 242.5 {y - 122}z" fill="{SNOW}"/>'
    b += f'<rect y="{y}" width="390" height="4" fill="{SNOW}"/>'
    return b


def lamps():
    """Вогники на мосту: у лобі їх немає, там гірлянда висить над вікнами."""
    rnd, y, b = random.Random(3), HZ, ""
    for k in range(20):
        x = 9.75 + k * 19.5
        b += bulb(x, y + 11 + 3 * math.sin(k * math.pi / 2.5), "#ffd98a", 1.5) + f'<rect x="{x - 1:.1f}" y="{y + 30}" width="2" height="{rnd.uniform(16, 46):.0f}" fill="#ffcf70" opacity=".16"/>'
    return b


def tree(x=85, y=141, h=112):
    rnd = random.Random(2)
    o = f'<ellipse cx="{x}" cy="{y - h * .45}" rx="84" ry="60" fill="url(#g)"/><rect x="{x - 3}" y="{y - 8}" width="6" height="9" fill="#2a1a12"/>'
    for i in range(6):
        w, b = h * (.30 - .043 * i), y - 6 - h * .1433 * i
        top = b - h * .27
        o += (f'<path d="M{x} {top:.1f}C{x + w * .25:.1f} {b - h * .12:.1f} {x + w * .7:.1f} {b - h * .03:.1f} {x + w:.1f} {b:.1f}q{-w * .25:.1f} {h * .035:.1f} {-w * .5:.1f} {h * .008:.1f}'
              f'q{-w * .25:.1f} {h * .04:.1f} {-w * .5:.1f} {h * .012:.1f}q{-w * .25:.1f} {h * .03:.1f} {-w * .5:.1f} {-h * .012:.1f}q{-w * .25:.1f} {h * .03:.1f} {-w * .5:.1f} {-h * .008:.1f}'
              f'C{x - w * .7:.1f} {b - h * .03:.1f} {x - w * .25:.1f} {b - h * .12:.1f} {x} {top:.1f}z" fill="{"#1c4a3e" if i % 2 else "#18413a"}"/>')
    for _ in range(34):
        q = rnd.random() ** 1.3
        w = h * (.27 - .24 * q)
        o += bulb(x + rnd.uniform(-w, w) * .88, y - 10 - h * .84 * q, rnd.choice(["#ffd98a", "#ffd98a", "#ffb347", "#ff7a62"]), 1.25)
    return o + f'<circle cx="{x}" cy="{y - h}" r="19" fill="#ffd98a" opacity=".22"/><polygon points="{star(x, y - h, 8, 3.4)}" fill="#ffe9b0"/>'


def star(x, y, a, b, k=1.0):
    return " ".join(f"{x + math.sin(i * math.pi / 5) * (b if i % 2 else a):.1f},{y - math.cos(i * math.pi / 5) * k * (b if i % 2 else a):.1f}" for i in range(10))


# ---------- предмети ----------
def flake(x, y, r, c, w):
    arm = f'M0 0V{-r}M0 {-r * .55}l{r * .26} {-r * .24}M0 {-r * .55}l{-r * .26} {-r * .24}'
    return "".join(f'<path transform="translate({x} {y}) rotate({k * 60})" d="{arm}" stroke="{c}" stroke-width="{w}" stroke-linecap="round" fill="none"/>' for k in range(6))


def shirt(fest):
    """Сорочка карти — будинок уночі. На свята його вікна складаються в ялинку."""
    b = '<rect width="240" height="336" rx="14" fill="#f6f1e6"/><rect x="11" y="11" width="218" height="314" rx="7" fill="#1c3050"/>'
    for j, wide in enumerate((0, 1, 3, 5, 3, 5, 7, 5, 7, 9, 1)):
        for i in range(9):
            on = wide and abs(i - 4) <= (wide - 1) / 2 if fest else (i * 7 + j * 5) % 11 == 0
            c = "#35507a" if not on else "#fff1c4" if fest and j == 1 else "#ff8a66" if fest and (i * 3 + j * 5) % 7 == 0 else "#ffc861"
            b += f'<rect x="{23 + i * 22.3:.1f}" y="{24 + j * 26.8:.1f}" width="15" height="20" rx="1" fill="{c}"/>'
    return b


def table():
    """Дошка: 40x38 одиниць, клітинка 4.4 (і .866 по вертикалі), як у checkers.js."""
    w, h, cw, ch = 400, 380, 44, 38.1
    x0, y0 = w / 2 - 4 * cw, h / 2 - 4 * ch
    b = f'<rect x="6" y="{y0 - 13}" width="{w - 12}" height="{8 * ch + 30}" rx="5" fill="#0b1628"/><rect x="6" y="{y0 - 15}" width="{w - 12}" height="{8 * ch + 25}" rx="5" fill="#294267"/>'
    b += f'<rect x="{x0 - 2.2}" y="{y0 - 2.2}" width="{8 * cw + 4.4}" height="{8 * ch + 4.4}" fill="#ffcf70"/>'
    return b + "".join(f'<rect x="{x0 + i * cw:.1f}" y="{y0 + j * ch:.1f}" width="{cw + .2}" height="{ch + .2:.1f}" fill="{"#3d5f8f" if (i + j) % 2 else "#d3e0ef"}"/>' for j in range(8) for i in range(8))


def disc(x, y, dark, fest, king=False):
    top, side, ring, edge = ("#16233b", "#070d18", "#ffcf70", "#3d5478") if dark else ("#fbf6ea", "#b9ad95", "#c0392f", "#fff")

    def one(y):
        return (f'<path d="M{x - 70} {y}v20a70 60 0 0 0 140 0v-20z" fill="{side}"/><ellipse cx="{x}" cy="{y}" rx="70" ry="60" fill="{top}" stroke="{edge}" stroke-width="2"/>'
                f'<ellipse cx="{x}" cy="{y}" rx="55" ry="47" fill="none" stroke="{ring}" stroke-width="3.5"/>')
    if king:
        return one(y) + one(y - 20) + f'<polygon points="{star(x, y - 20, 38, 16, .87)}" fill="{ring}"/>'
    mark = f'<g transform="translate({x} {y}) scale(1 .87)">{flake(0, 0, 36, ring, 5)}</g>' if fest else f'<ellipse cx="{x}" cy="{y}" rx="30" ry="26" fill="none" stroke="{ring}" stroke-width="3.5"/>'
    return one(y) + mark


def discs(fest):
    return "".join(disc(k * 176 + 88, 98, k > 1, fest, k % 2) for k in range(4))


def chips():
    """Фішки «Дніпрополії» поза святами: вікно, у якому горить світло."""
    return "".join(f'<circle cx="{i * 128 + 64}" cy="64" r="60" fill="{k}"/><circle cx="{i * 128 + 64}" cy="64" r="53" fill="{c}"/>'
                   + "".join(f'<rect x="{i * 128 + 38 + a * 28}" y="{36 + e * 30}" width="24" height="25" rx="2" fill="#fff1c9" opacity="{1 if (a + e + i) % 2 else .5}"/>' for a in (0, 1) for e in (0, 1))
                   for i, (c, k) in enumerate(OWN))


# ---------- малюнки у вікнах лобі ----------
SHADE = '<filter id="s" x="-20%" y="-20%" width="140%" height="150%"><feDropShadow dx="0" dy="4" stdDeviation="4" flood-opacity=".45"/></filter>'


def hand():
    deck = "data:image/webp;base64," + base64.b64encode((OUT / "deck.webp").read_bytes()).decode()
    out = ""
    for x, y, rot, rank, suit in ((16, 20, -15, 6, 2), (54, 8, -1, 7, 0), (92, 20, 14, 8, 1)):
        out += (f'<g transform="rotate({rot} {x + 37} {y + 52})" filter="url(#s)"><svg x="{x}" y="{y}" width="74" height="103.6" viewBox="{rank * 240} {suit * 336} 240 336">'
                f'<rect x="{rank * 240}" y="{suit * 336}" width="240" height="336" rx="15" fill="#faf7f0"/><image href="{deck}" width="2160" height="1344"/></svg></g>')
    return out


def stacks():
    k = .54
    white = "".join(disc(74, y, False, False) for y in (150, 124, 98))
    return f'<g transform="scale({k})" filter="url(#s)">{white}{disc(222, 150, True, False)}{disc(222, 124, True, False)}</g>'


def tiles():
    def one(key, price, c, x, y):
        return f'<g transform="translate({x} {y}) rotate(-7)" filter="url(#s)"><rect width="78" height="60" fill="#fff"/><rect width="78" height="14" fill="{c}"/><text x="39" y="11" font-family="Bahnschrift" font-weight="700" font-size="11" fill="#fff" text-anchor="middle">{price} ₴</text><svg x="6" y="16" width="66" height="42" viewBox="0 0 132 84">{WIDE[key]}</svg></g>'
    return one("Метро", 180, "#6f5040", 4, 18) + one("Набережна", 150, "#5a7a1c", 84, 13)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    glow = '<radialGradient id="g"><stop stop-color="#ffc46b" stop-opacity=".42"/><stop offset="1" stop-color="#ffc46b" stop-opacity="0"/></radialGradient>'
    jobs = [("city_dark", 390, TALL, city(.05, "#22344f")), ("city_lit", 390, TALL, city(.5, "#4c5f7e")), ("city_fest", 390, TALL, city_fest()), ("lamps", 390, TALL, lamps()), ("tree", 170, 150, tree(), glow),
            ("cap", 180, 16, cap(random.Random(6), 2, 9, 176, 7)), ("table", 400, 380, table()), ("disc", 704, 200, discs(False), "", 1), ("disc_fest", 704, 200, discs(True), "", 1),
            ("shirt", 240, 336, shirt(False), "", 1), ("shirt_fest", 240, 336, shirt(True), "", 1), ("chip", 512, 128, chips(), "", 1),
            ("win_durak", 184, 142, hand(), SHADE), ("win_checkers", 168, 134, stacks(), SHADE), ("win_dnipro", 168, 82, tiles(), SHADE)]
    jobs = [j for j in jobs if j[0] in sys.argv[1:] or len(sys.argv) < 2]  # можна назвати лише потрібні
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(lambda j: pic(*j), jobs))
