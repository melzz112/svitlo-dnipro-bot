"""Колода одним аркушем: 9 колонок (6…Т) x 4 масті (S H D C), плюс рубашка окремо.

python scripts/art/deck.py <тека>. Фігури — Vector Playing Cards (Byron Knoll, public domain), решта малюється тут.
"""
import math
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

OUT = Path(sys.argv[1])
SRC = Path(__file__).parent / "faces.png"
W, H, K = 240, 336, 4  # K — запас для згладжування
RANKS, SUITS = "6789TJQKA", "SHDC"
SHOWN = {"T": "10", "J": "В", "Q": "Д", "K": "К", "A": "Т"}
RED, BLACK = (178, 24, 32), (22, 20, 24)
PATHS = {
    "H": [((50, 30), (44, 12), (26, 4), (13, 14)), ((-4, 28), (2, 52), (22, 70)), ((34, 81), (44, 90), (50, 100)), ((56, 90), (66, 81), (78, 70)), ((98, 52), (104, 28), (87, 14)), ((74, 4), (56, 12), (50, 30))],
    "D": [((50, 0), (60, 20), (74, 38), (90, 50)), ((74, 62), (60, 80), (50, 100)), ((40, 80), (26, 62), (10, 50)), ((26, 38), (40, 20), (50, 0))],
    "S": [((50, 0), (56, 16), (70, 28), (82, 40)), ((102, 58), (94, 82), (74, 82)), ((64, 82), (57, 76), (53, 68)), ((54, 84), (60, 94), (70, 100)), ((56, 99), (44, 99), (30, 100)), ((40, 94), (46, 84), (47, 68)),
          ((43, 76), (36, 82), (26, 82)), ((6, 82), (-2, 58), (18, 40)), ((30, 28), (44, 16), (50, 0))],
}


def bez(p0, p1, p2, p3, n=24):
    return [tuple((1 - t) ** 3 * a + 3 * (1 - t) ** 2 * t * b + 3 * (1 - t) * t * t * c + t ** 3 * d for a, b, c, d in zip(p0, p1, p2, p3)) for t in (i / n for i in range(n + 1))]


def suit(s, size, color):
    q = size * K
    im = Image.new("RGBA", (q, q))
    d = ImageDraw.Draw(im)

    def poly(pts):
        d.polygon([(x * q / 100, y * q / 100) for x, y in pts], fill=color)
    if s == "C":
        for x, y in ((50, 24), (25, 57), (75, 57)):
            d.ellipse([(x - 23.5) * q / 100, (y - 23.5) * q / 100, (x + 23.5) * q / 100, (y + 23.5) * q / 100], fill=color)
        poly([(42, 36), (58, 36), (60, 60), (40, 60)])
        poly(bez((47, 56), (47, 80), (40, 93), (29, 100)) + bez((71, 100), (60, 93), (53, 80), (53, 56)))
    else:
        cur, pts = PATHS[s][0][3], bez(*PATHS[s][0])
        for seg in PATHS[s][1:]:
            pts += bez(cur, *seg)
            cur = seg[2]
        poly(pts)
    return im.resize((size, size), Image.LANCZOS)


def paper():
    im = Image.new("RGB", (W, H), (250, 247, 240))
    g = Image.effect_noise((W, H), 9).convert("L").filter(ImageFilter.GaussianBlur(.6))
    return Image.blend(im, Image.merge("RGB", (g,) * 3).point(lambda v: min(255, v + 122)), .06)


L, M, R = .36, .5, .64
ROWS = {"6": [(x, y) for x in (L, R) for y in (.2, .5, .8)], "7": [(x, y) for x in (L, R) for y in (.2, .5, .8)] + [(M, .35)],
        "8": [(x, y) for x in (L, R) for y in (.2, .5, .8)] + [(M, .35), (M, .65)],
        "9": [(x, y) for x in (L, R) for y in (.17, .39, .61, .83)] + [(M, .5)],
        "T": [(x, y) for x in (L, R) for y in (.17, .39, .61, .83)] + [(M, .28), (M, .72)]}


def index(im, r, s, color):
    text, f = SHOWN.get(r, r), ImageFont.truetype("georgiab.ttf", 58 * K)
    t = Image.new("RGBA", (110 * K, 70 * K))
    d = ImageDraw.Draw(t)
    x0, y0, x1, y1 = d.textbbox((0, 0), text, font=f)
    d.text((-x0, -y0), text, font=f, fill=color)
    t = t.crop((0, 0, x1 - x0, y1 - y0))
    h = 46
    w = min(46, round((x1 - x0) * h / (y1 - y0)))
    t = t.resize((w, h), Image.LANCZOS)
    m = suit(s, 34, color)
    cx = 32
    for turn in range(2):
        im.paste(t, (cx - w // 2, 14), t)
        im.paste(m, (cx - 17, 66), m)
        im = im.rotate(180)
    return im


def face(r, s):
    im, color = paper(), RED if s in "HD" else BLACK
    if r in "JQK":
        sheet = Image.open(SRC).convert("RGB")
        fw, fh = sheet.width / 4, sheet.height / 3
        c, q = "SHDC".index(s), "JQK".index(r)
        pic = sheet.crop((round(c * fw) + 1, round(q * fh) + 1, round((c + 1) * fw) - 1, round((q + 1) * fh) - 1))
        for turn in range(2):  # власна масть аркуша дублює нашу позначку
            wipe(pic)
            pic = pic.rotate(180)
        ph = 296
        pw = round(pic.width * ph / pic.height)
        pic = pic.resize((pw, ph), Image.LANCZOS)
        box = ((W - pw) // 2, (H - ph) // 2)
        im.paste(Image.composite(pic, im.crop((*box, box[0] + pw, box[1] + ph)), pic.convert("L").point(lambda v: 255 if v < 246 else 0).filter(ImageFilter.GaussianBlur(.5))), box)
        d = ImageDraw.Draw(im)
        for x, y in ((0, 0), (W - 56, H - 106)):  # чисте місце під позначку
            d.rectangle([x, y, x + 56, y + 106], fill=(249, 246, 239))
    elif r == "A":
        m = suit(s, 132, color)
        im.paste(m, ((W - 132) // 2, (H - 132) // 2), m)
    else:
        z = 38 if r in "9T" else 46
        m = suit(s, z, color)
        for x, y in ROWS[r]:
            q = m if y <= .5 else m.rotate(180)
            im.paste(q, (round(x * W - z / 2), round(y * H - z / 2)), q)
    return index(im, r, s, color)


def wipe(pic):
    """Зафарбовує білим значок масті в лівому верхньому куті: зв'язну пляму одного кольору."""
    px, (w, h) = pic.load(), pic.size
    dark = lambda p: min(p[1], p[2]) < 110  # noqa: E731
    todo = [(x, y) for x in range(2, w // 4) for y in range(h // 20, h // 7) if dark(px[x, y])]
    todo = [min(todo, key=lambda q: q[0] + abs(q[1] - h * .09))] if todo else []
    seen = set(todo)
    while todo:
        x, y = todo.pop()
        for a, b in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
            if 0 <= a < w * .36 and 0 <= b < h * .24 and (a, b) not in seen and dark(px[a, b]):
                seen.add((a, b))
                todo.append((a, b))
    for x, y in seen:
        for a in range(-2, 3):
            for b in range(-2, 3):
                if 0 <= x + a < w and 0 <= y + b < h:
                    px[x + a, y + b] = (255, 255, 255)


def snow(d, x, y, r, color, w):
    for i in range(6):
        a = math.pi * i / 3 + math.pi / 6
        c, s = math.cos(a), math.sin(a)
        d.line([x, y, x + c * r, y + s * r], fill=color, width=w)
        for at, ln in ((.45, .34), (.72, .28)):
            for q in (1, -1):
                b = a + q * math.pi / 3.2
                d.line([x + c * r * at, y + s * r * at, x + c * r * at + math.cos(b) * ln * r, y + s * r * at + math.sin(b) * ln * r], fill=color, width=w)


def back():
    q = K
    im = Image.new("RGB", (W * q, H * q), (250, 247, 240))
    d = ImageDraw.Draw(im)
    wine, deep, line, gold = (122, 18, 30), (96, 12, 23), (226, 200, 186), (212, 170, 92)
    d.rounded_rectangle([12 * q, 12 * q, (W - 12) * q, (H - 12) * q], 8 * q, fill=wine)
    clip = Image.new("L", im.size)
    ImageDraw.Draw(clip).rounded_rectangle([20 * q, 20 * q, (W - 20) * q, (H - 20) * q], 5 * q, fill=255)
    pat = Image.new("RGB", im.size, deep)
    p = ImageDraw.Draw(pat)
    sx, sy = 40, 49.33
    for j in range(-1, 9):
        for i in range(-1, 8):
            x, y = 120 + (i - 3) * sx, 168 + (j - 3) * sy
            p.polygon([(x * q, (y - sy / 2) * q), ((x + sx / 2) * q, y * q), (x * q, (y + sy / 2) * q), ((x - sx / 2) * q, y * q)], outline=line, width=round(1.1 * q))
            snow(p, x * q, y * q, 11.5 * q, line, round(1.3 * q))
            p.ellipse([(x + sx / 2 - 2.6) * q, (y - 2.6) * q, (x + sx / 2 + 2.6) * q, (y + 2.6) * q], fill=gold)
    im.paste(pat, (0, 0), clip)
    d.rounded_rectangle([20 * q, 20 * q, (W - 20) * q, (H - 20) * q], 5 * q, outline=gold, width=2 * q)
    cx, cy = W / 2 * q, H / 2 * q
    d.ellipse([cx - 47 * q, cy - 47 * q, cx + 47 * q, cy + 47 * q], fill=wine, outline=gold, width=round(2.4 * q))
    d.ellipse([cx - 41 * q, cy - 41 * q, cx + 41 * q, cy + 41 * q], outline=gold, width=q)
    snow(d, cx, cy, 34 * q, (246, 232, 214), round(2.6 * q))
    return im.resize((W, H), Image.LANCZOS)


OUT.mkdir(parents=True, exist_ok=True)
sheet = Image.new("RGB", (W * 9, H * 4))
for j, s in enumerate(SUITS):
    for i, r in enumerate(RANKS):
        sheet.paste(face(r, s), (i * W, j * H))
sheet.save(OUT / "deck.png")
back().save(OUT / "back.png")
