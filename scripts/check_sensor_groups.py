"""Черги датчиків Світлобота — звірка з сайтом ДТЕК («Перевірити адресу») по кожній адресі датчика.

    python scripts/check_sensor_groups.py                 # лише показати
    python scripts/check_sensor_groups.py --write         # записати черги з сайту в svitlobot_channels.json

Для кожного датчика з адресою (street/house у svitlobot_channels.json) питає сайт ДТЕК про його вулицю (одна вулиця —
один запит, з паузою, як у боті) і порівнює чергу будинку з тією, що записана в списку. --write міняє лише ті канали,
де сайт дав рівно одну чергу ДТЕК для будинку; кілька черг, ЦЕК чи «будинку немає» — лише показує.
"""
import argparse
import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from address import find_house  # noqa: E402
from twins import CHANNELS_PATH  # noqa: E402


def compare(channels: dict, houses: list) -> list[dict]:
    """[{ch, street, house, was, site: [черги], cek, verdict}] — verdict: ok | diff | many | many_diff | cek | no_house |
    no_street. many — у будинку кілька черг і записана серед них; many_diff — записаної серед них немає."""
    by_street: dict[str, dict[str, object]] = {}
    for h in houses:
        by_street.setdefault(h.street, {})[h.num] = h
    out = []
    for ch, info in channels.items():
        street, num = info.get("street"), info.get("house")
        if not street or not num:
            continue
        row = {"ch": ch, "street": street, "house": num, "was": info.get("grp"), "site": [], "cek": False}
        if street not in by_street:
            row["verdict"] = "no_street"
        elif (found := find_house(by_street[street], num)) is None:  # «11Б» на сайті — «11/Б»
            row["verdict"] = "no_house"
        else:
            h = found[1]
            row["site"], row["cek"] = list(h.groups), bool(h.cek)
            if h.cek and not h.groups:
                row["verdict"] = "cek"
            elif len(h.groups) != 1:
                row["verdict"] = ("no_house" if not h.groups else "many" if info.get("grp") in h.groups
                                  else "many_diff")  # кілька черг, і записаної серед них немає
            else:
                row["verdict"] = "ok" if h.groups[0] == info.get("grp") and info.get("provider") != "cek" else "diff"
        out.append(row)
    return out


async def _main(write: bool, pause: float, out: str | None = None):
    import dtek_site

    channels = json.loads(CHANNELS_PATH.read_text(encoding="utf-8"))
    streets = sorted({v["street"] for v in channels.values() if v.get("street") and v.get("house")})
    print(f"Вулиць для перевірки: {len(streets)} (≈{len(streets) * pause / 60:.0f} хв)", flush=True)
    p = await dtek_site.probe(streets, pause=(pause, pause + 2))
    rows = compare(channels, p.houses)
    order = {"diff": 0, "many_diff": 1, "many": 2, "cek": 3, "no_house": 4, "no_street": 5, "ok": 6}
    for r in sorted(rows, key=lambda r: (order[r["verdict"]], r["ch"])):
        site = ",".join(r["site"]) or "—"
        print(f"{r['verdict']:9} {r['ch']:38} {r['street']}, {r['house']}: у списку {r['was']}, на сайті {site}"
              + (" (ЦЕК)" if r["cek"] else ""))
    counts = {k: sum(r["verdict"] == k for r in rows) for k in order}
    print("\nПідсумок:", ", ".join(f"{k} {n}" for k, n in counts.items() if n))
    if p.failed:
        print("Сайт не відповів по вулицях:", "; ".join(p.failed))
    if out:
        Path(out).write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    if write:
        fixed = [r for r in rows if r["verdict"] == "diff"]
        for r in fixed:
            channels[r["ch"]]["provider"], channels[r["ch"]]["grp"] = "dtek", r["site"][0]
        CHANNELS_PATH.write_text(json.dumps(channels, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"Виправлено черг: {len(fixed)} — записано в {CHANNELS_PATH}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--pause", type=float, default=3.0, help="секунд між вулицями (сайт не любить частих запитів)")
    ap.add_argument("--out", help="зберегти результат у JSON")
    a = ap.parse_args()
    asyncio.run(_main(a.write, a.pause, a.out))
