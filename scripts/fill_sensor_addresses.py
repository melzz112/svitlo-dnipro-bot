"""Адреси датчиків Світлобота для близнюків: назва каналу -> вулиця й будинок як на сайті ДТЕК.

    python scripts/fill_sensor_addresses.py --db-path dtek_seed.db           # лише показати
    python scripts/fill_sensor_addresses.py --db-path dtek_seed.db --write   # дописати знайдене в svitlobot_channels.json
    python scripts/fill_sensor_addresses.py --db-path dtek_seed.db --points points.txt --write

--points — точки з карти svitlobot.in.ua/map (рядок «slug|адреса|lat|lon|D14.1 або C1.1 або -»): точна адреса й
координати від самого Світлобота; нові канали додаються в список (юзербот підпишеться після перезапуску).

Група — з карти Світлобота (її колись вписав власник датчика), а якщо там «-» — з довідника ДТЕК за адресою.
Група на Світлоботі буває застарілою (Калинова 47 там 16.1, а на сайті ДТЕК і за фактом — 14.1), але й довідник
не завжди правий щодо самого датчика (адреса з назви каналу може бути неточною). Тому кожен запуск лише показує
розбіжності, а міняє групу тільки для каналів з --fix-groups, перевірених руками (сайт ДТЕК / історія датчика):

    python scripts/fill_sensor_addresses.py --db-path dtek_fresh.db --fix-groups svitlobot_kalinova_47 --write

Береться назва каналу («svitlobot_kalinova_47»), латиниця -> кирилиця, вулиця шукається в довіднику dtek_streets.
Канали, де street/house уже є, не чіпаємо. «НЕ ЗНАЙДЕНО» — дописати руками (поля "street" і "house").
"""
import argparse
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from address import match_street, norm_house, parse_text_address, street_options  # noqa: E402
from twins import CHANNELS_PATH, slug_address  # noqa: E402

_MULTI = [("tskoho", "цького"), ("tskogo", "цького"), ("skoho", "ського"), ("skogo", "ського"), ("skyi", "ський"),
          ("skiy", "ський"), ("skyy", "ський"), ("ska", "ська"), ("tska", "цька"), ("shose", "шосе"), ("shosse", "шосе"),
          ("shch", "щ"), ("kh", "х"), ("zh", "ж"), ("ch", "ч"), ("sh", "ш"), ("ts", "ц"), ("ya", "я"), ("yu", "ю"),
          ("ye", "є"), ("yi", "ї"), ("iy", "ий"), ("yy", "ий"), ("ia", "я"), ("iu", "ю")]
_ONE = str.maketrans("abvgdezyiklmnoprstufhcjw", "абвгдезиіклмнопрстуфгцйв")


def latin_to_cyr(s: str, i: str = "і") -> str:
    for a, b in _MULTI:
        s = s.replace(a, b)
    return s.translate(_ONE).replace("і", i)


def match(words: str, streets: list[str]) -> str | None:
    """Латиниця буває і з української («kalynova»), і з російської («kalinova») — пробуємо обидва «i»."""
    for i in ("і", "и"):
        if street := match_street(latin_to_cyr(words, i), streets):
            return street
    return None


def _house_exists(conn, street: str, house: str) -> bool:
    return bool(conn.execute(
        "SELECT 1 FROM dtek_houses h JOIN dtek_streets s ON s.id=h.street_id WHERE s.raw_name=? AND h.house_norm=?",
        (street, norm_house(house))).fetchone())


def _street_with_house(conn, query: str, house: str, streets: list[str]) -> str | None:
    """Вулиця ДТЕК, де такий будинок справді є («Макарова 1Б» не стане «вул. Макова, 1Б»)."""
    for st in dict.fromkeys(filter(None, [match_street(query, streets), *street_options(query, streets)])):
        if _house_exists(conn, st, house):
            return st
    return None


def _house_group(conn, street: str, house: str) -> str | None:
    row = conn.execute(
        "SELECT h.group_name FROM dtek_houses h JOIN dtek_streets s ON s.id=h.street_id "
        "WHERE s.raw_name=? AND h.house_norm=? AND h.group_name IS NOT NULL", (street, norm_house(house))).fetchone()
    return row[0] if row else None


def sync_groups(channels: dict, conn, fix: set[str] = frozenset()) -> list[tuple[str, str | None, str]]:
    """Датчики ДТЕК з адресою, чия група не збігається з довідником ДТЕК для цього будинку: [(канал, було, довідник)].
    Міняє групу лише каналам з fix. Адреси «з карти» (addr_src) і датчики ЦЕК пропускаємо."""
    changed = []
    for ch, info in channels.items():
        if info.get("provider") == "cek" or info.get("addr_src") or not (info.get("street") and info.get("house")):
            continue
        g = _house_group(conn, info["street"], info["house"])
        if g and g != info.get("grp"):
            changed.append((ch, info.get("grp"), g))
            if ch in fix:
                info["provider"], info["grp"] = "dtek", g
    return changed


def merge_points(channels: dict, points_path: str, streets: list[str], conn) -> None:
    """Точки з карти Світлобота -> svitlobot_channels.json: адреса, координати, нові канали."""
    import re

    for line in Path(points_path).read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        slug, addr, lat, lon, grp = line.split("|")
        ch = "svitlobot_" + slug.lstrip("~")
        ch = next((k for k in channels if k.lower() == ch.lower()), ch)
        info = channels.setdefault(ch, {})
        place = addr.split("->")[-1].replace("i", "і")  # «Сiчових» з латинською i
        street_q, house = parse_text_address(re.sub(r"\(.*?\)", "", place))
        street = _street_with_house(conn, street_q, house, streets) if street_q and house else None
        if street and house:
            info["street"], info["house"] = street, norm_house(house)
            info.pop("addr_src", None)
        elif street_q and house and not info.get("street"):
            # будинку в довіднику ДТЕК не знайшли — адреса як на карті; «поруч» усе одно рахуємо за координатами
            info["street"], info["house"], info["addr_src"] = street_q.strip(" ,"), norm_house(house), "map"
        info["lat"], info["lon"] = float(lat), float(lon)
        if grp != "-":
            info["provider"], info["grp"] = ("cek" if grp[0] == "C" else "dtek"), grp[1:]
        elif not info.get("grp") and street and house and (g := _house_group(conn, street, house)):
            info["provider"], info["grp"] = "dtek", g
        state = ("без групи" if not info.get("grp") else
                 "адреса з карти" if info.get("addr_src") else "адреса" if info.get("street") else "без адреси")
        print(f"{ch:40} {info.get('provider') or '?'} {info.get('grp') or '?':5} {info.get('street', addr)}, "
              f"{info.get('house', '')} [{state}]")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db-path", required=True, help="БД з довідником dtek_streets")
    ap.add_argument("--points", help="точки з карти Світлобота: slug|адреса|lat|lon|група")
    ap.add_argument("--write", action="store_true", help="дописати знайдене в svitlobot_channels.json")
    ap.add_argument("--fix-groups", default="", help="канали через кому: взяти групу з довідника ДТЕК")
    args = ap.parse_args()

    streets = [r[0] for r in sqlite3.connect(args.db_path).execute("SELECT raw_name FROM dtek_streets")]
    titles = {k.removeprefix("svb_title:"): v for k, v in
              sqlite3.connect(args.db_path).execute("SELECT k, v FROM kv WHERE k LIKE 'svb_title:%'")}
    channels = json.loads(CHANNELS_PATH.read_text(encoding="utf-8"))
    if args.points:
        merge_points(channels, args.points, streets, sqlite3.connect(args.db_path))
    fix = set(filter(None, args.fix_groups.split(",")))
    for ch, was, now in sync_groups(channels, sqlite3.connect(args.db_path), fix):
        print(f"{ch:40} група {was}, у довіднику ДТЕК {now}" + (" -> виправлено" if ch in fix else ""))
    found = 0
    for ch, info in channels.items():
        if info.get("street") and info.get("house"):
            print(f"{ch:40} = {info['street']}, {info['house']} (вже є)")
            continue
        words, house = slug_address(ch)
        title = titles.get(ch)  # «Світлобот | Калинова 47» з самого каналу (пише userbot) — точніше за назву
        if title:
            t_street, t_house = parse_text_address(title.split("|")[-1])
            if t_street and t_house and (street := match_street(t_street, streets)):
                print(f"{ch:40} -> {street}, {t_house} (з назви каналу)")
                found += 1
                if args.write:
                    info["street"], info["house"] = street, norm_house(t_house)
                continue
        street = match(words, streets) if words else None
        if street and house:
            print(f"{ch:40} -> {street}, {house}")
            found += 1
            if args.write:
                info["street"], info["house"] = street, norm_house(house)
        else:
            print(f"{ch:40} НЕ ЗНАЙДЕНО ({latin_to_cyr(words) or '—'}, {house or 'без номера'})")
    print(f"\nзнайдено {found} з {len(channels)}")
    if args.write:
        CHANNELS_PATH.write_text(json.dumps(channels, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print("записано в", CHANNELS_PATH)


if __name__ == "__main__":
    main()
