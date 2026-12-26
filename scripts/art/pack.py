"""Збирає рендери у webp для games/static/art. python scripts/art/pack.py <тека з рендерами>"""
import json
import sys
from pathlib import Path

from PIL import Image, ImageChops, ImageFilter

SRC, OUT = Path(sys.argv[1]), Path(__file__).resolve().parents[2] / "games" / "static" / "art"
OUT.mkdir(exist_ok=True)


def find(name):
    return Image.open(max(SRC.rglob(f"{name}.png"), key=lambda p: p.stat().st_mtime))


def bloom(im, cut=205, k=.55, r=(4, 14, 36)):
    """Світіння довкола яскравих місць, як у фото."""
    hot = im.convert("RGB").point(lambda v: max(0, v - cut) * 255 // (255 - cut))
    warm = Image.merge("RGB", [c.point(lambda v, m=m: int(v * m)) for c, m in zip(hot.split(), (1, .62, .28))])
    out = im.convert("RGB")
    for q in r:
        out = ImageChops.screen(out, warm.filter(ImageFilter.GaussianBlur(q)).point(lambda v: min(255, int(v * k))))
    return out


def save(im, name, q=82, **kw):
    im.save(OUT / f"{name}.webp", quality=q, method=6, **kw)
    print(f"{name:14}{im.width}x{im.height}  {(OUT / f'{name}.webp').stat().st_size // 1024} КБ")


for n in ("bg_dark", "bg_lit"):
    save(bloom(find(n), 215, .4 if n == "bg_dark" else .2).resize((900, 1950), Image.LANCZOS), n, 74)
for n in ("durak", "checkers"):
    save(bloom(find("hero_" + n), 200, .42), "hero_" + n, 78)
save(find("deck"), "deck", 72)
save(find("back"), "back", 80)
save(find("board"), "board", 80)
men = Image.new("RGBA", (264 * 4, 300))
for i, n in enumerate(("wm", "wk", "bm", "bk")):
    men.paste(find(n), (264 * i, 0))
save(men.resize((176 * 4, 200), Image.LANCZOS), "men", 84)
dice = Image.new("RGBA", (144 * 12, 144 * 6))
for n in range(6):
    for f in range(12):
        dice.paste(find(f"die{n + 1}_{f:02d}"), (144 * f, 144 * n))
white = [c.point(lambda v: min(255, int(v * 1.22))) for c in dice.split()[:3]]  # чисто білі, щоб читалися на темному полі
save(Image.merge("RGBA", [*white, dice.getchannel("A")]), "dice", 76)
coin = Image.new("RGBA", (960, 96))
for f in range(10):
    coin.paste(find(f"coin_{f:02d}"), (96 * f, 0))
save(coin, "coin", 76)
print(json.loads(max(SRC.rglob("spots.json"), key=lambda p: p.stat().st_mtime).read_text()))
print("усього", sum(p.stat().st_size for p in OUT.iterdir()) // 1024, "КБ")
