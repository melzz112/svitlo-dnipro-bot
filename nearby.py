"""Будинки поруч з геопозицією — зі свого переліку координат, без запитів назовні (куди людина стала, не бачить ніхто).

houses_geo.csv.gz: «вулиця, номер, широта, довгота» будинків довідника ДТЕК; координати — © OpenStreetMap contributors (ODbL).
Файл збирає scripts/build_houses_geo.py. Немає файлу чи поруч порожньо — handlers питає Nominatim, як і раніше.
"""
import csv
import gzip
import logging
import math
from functools import lru_cache
from pathlib import Path

log = logging.getLogger(__name__)

FILE = Path(__file__).with_name("houses_geo.csv.gz")
RADIUS_M = 150
LIMIT = 6


@lru_cache(maxsize=1)
def _load() -> list[tuple[str, str, float, float]]:
    try:
        with gzip.open(FILE, "rt", encoding="utf8", newline="") as f:
            return [(s, n, float(lat), float(lon)) for s, n, lat, lon in csv.reader(f)]
    except (OSError, ValueError) as e:
        log.warning("координати будинків: %r", e)
        return []


def houses(lat: float, lon: float, limit: int = LIMIT, radius: float = RADIUS_M) -> list[tuple[str, str, int]]:
    """[(вулиця, номер, метри)] — найближчі першими."""
    ky, kx = 111_320, 111_320 * math.cos(math.radians(lat))
    found: dict[tuple[str, str], int] = {}
    for street, num, a, b in _load():
        dy, dx = (a - lat) * ky, (b - lon) * kx
        if abs(dy) <= radius and abs(dx) <= radius and (d := math.hypot(dx, dy)) <= radius:
            found[street, num] = min(round(d), found.get((street, num), 10**6))
    return [(*k, d) for k, d in sorted(found.items(), key=lambda x: x[1])[:limit]]
