"""Збирає рендери Blender (колода, монета) у webp для games/static/art; решту малюють city.py і logos.py. python scripts/art/pack.py <тека з рендерами>"""
import sys
from pathlib import Path

from PIL import Image

SRC, OUT = Path(sys.argv[1]), Path(__file__).resolve().parents[2] / "games" / "static" / "art"
OUT.mkdir(exist_ok=True)


def find(name):
    return Image.open(max(SRC.rglob(f"{name}.png"), key=lambda p: p.stat().st_mtime))


def save(im, name, q=82, **kw):
    im.save(OUT / f"{name}.webp", quality=q, method=6, **kw)
    print(f"{name:14}{im.width}x{im.height}  {(OUT / f'{name}.webp').stat().st_size // 1024} КБ")


save(find("deck"), "deck", 72)
coin = Image.new("RGBA", (960, 96))
for f in range(10):
    coin.paste(find(f"coin_{f:02d}"), (96 * f, 0))
save(coin, "coin", 76)
print("усього", sum(p.stat().st_size for p in OUT.iterdir()) // 1024, "КБ")
