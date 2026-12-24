"""Координати будинків довідника ДТЕК з OpenStreetMap -> houses_geo.csv.gz (nearby.py: «який з цих будинків твій?»).

    python scripts/build_houses_geo.py --db-path dtek_fresh.db              # скачає будинки Дніпра з Overpass (~13 МБ)
    python scripts/build_houses_geo.py --db-path dtek_fresh.db --osm x.json # вже скачані

Дані © OpenStreetMap contributors, ліцензія ODbL.
"""
import argparse
import csv
import gzip
import io
import json
import sqlite3
import sys
import time
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import address  # noqa: E402

address.street_core = lru_cache(None)(address.street_core)  # та сама назва порівнюється тисячі разів

BBOX = "48.32,34.75,48.60,35.30"
QUERY = f'[out:json][timeout:120][bbox:{BBOX}];nwr["addr:housenumber"]["addr:street"];out tags center qt;'
MIRRORS = ("https://overpass-api.de/api/interpreter", "https://overpass.private.coffee/api/interpreter",
           "https://overpass.kumi.systems/api/interpreter")
MIN_HOUSES = 10_000  # менше — збій, старий файл не чіпаємо


def download() -> list[dict]:
    import httpx

    for attempt in range(3):
        for url in MIRRORS:
            try:
                r = httpx.post(url, data={"data": QUERY}, timeout=150, headers={"User-Agent": address.USER_AGENT})
                if r.status_code == 200 and (found := r.json().get("elements")):
                    return found
                print(f"{url}: HTTP {r.status_code}", flush=True)
            except (httpx.HTTPError, ValueError) as e:
                print(f"{url}: {e!r}"[:150], flush=True)
        time.sleep(20 * (attempt + 1))
    raise SystemExit("Overpass не відповідає — спробуй пізніше, старий файл лишився")


def match(elements: list[dict], db_path: str) -> tuple[list[tuple], dict[str, int]]:
    """Будинки OSM -> назви довідника. Друге — вулиці OSM, яких у довіднику не знайшли: {назва: будинків}."""
    con = sqlite3.connect(db_path)
    streets: dict[str, dict[str, str]] = {}
    for name, num in con.execute("SELECT s.raw_name, h.house_raw FROM dtek_houses h JOIN dtek_streets s ON s.id=h.street_id"):
        streets.setdefault(name, {})[num] = num
    con.close()
    names = [s for s in streets if not s.lower().startswith("ріг ")]
    cands = lru_cache(None)(lambda st: [best] + [s for s in address.street_matches(st, names, 4) if s != best]
                            if (best := address.match_street(st, names)) else [])
    rows, missed = {}, {}
    for e in elements:
        t, pos = e["tags"], e.get("center") or e
        opts = cands(t["addr:street"])
        if not opts:
            missed[t["addr:street"]] = missed.get(t["addr:street"], 0) + 1
            continue
        for num in t["addr:housenumber"].replace(";", ",").split(","):
            hit = next(((s, h[0]) for s in opts if num.strip() and (h := address.find_house(streets[s], num))), None)
            if hit and "lat" in pos:
                rows.setdefault((*hit, round(pos["lat"], 6), round(pos["lon"], 6)))
    return sorted(rows), missed


def main():
    sys.stdout.reconfigure(encoding="utf8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db-path", default="dtek_fresh.db")
    ap.add_argument("--osm", help="відповідь Overpass (JSON); без неї — скачати")
    ap.add_argument("--out", default=str(ROOT / "houses_geo.csv.gz"))
    a = ap.parse_args()
    elements = json.loads(Path(a.osm).read_text(encoding="utf8"))["elements"] if a.osm else download()
    rows, missed = match(elements, a.db_path)
    houses = len({r[:2] for r in rows})
    print(f"OSM: {len(elements)} адрес -> {houses} будинків довідника на {len({r[0] for r in rows})} вулицях")
    top = sorted(missed.items(), key=lambda x: -x[1])[:15]
    print(f"Вулиць OSM без пари: {len(missed)}, найбільші: " + ", ".join(f"{s} ({n})" for s, n in top))
    if houses < MIN_HOUSES:
        raise SystemExit("Забагато пропусків — файл не міняю")
    buf = io.StringIO(newline="")
    csv.writer(buf).writerows(rows)
    with gzip.GzipFile(a.out, "wb", mtime=0) as f:  # mtime=0 — той самий вміст дає той самий файл
        f.write(buf.getvalue().encode("utf8"))
    print(f"{a.out}: {Path(a.out).stat().st_size // 1024} КБ")


if __name__ == "__main__":
    main()
