"""Адреси датчиків Світлобота для близнюків: назва каналу -> вулиця й будинок як на сайті ДТЕК.

    python scripts/fill_sensor_addresses.py --db-path dtek_seed.db           # лише показати
    python scripts/fill_sensor_addresses.py --db-path dtek_seed.db --write   # дописати знайдене в svitlobot_channels.json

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

from address import match_street, norm_house, parse_text_address  # noqa: E402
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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db-path", required=True, help="БД з довідником dtek_streets")
    ap.add_argument("--write", action="store_true", help="дописати знайдене в svitlobot_channels.json")
    args = ap.parse_args()

    streets = [r[0] for r in sqlite3.connect(args.db_path).execute("SELECT raw_name FROM dtek_streets")]
    titles = {k.removeprefix("svb_title:"): v for k, v in
              sqlite3.connect(args.db_path).execute("SELECT k, v FROM kv WHERE k LIKE 'svb_title:%'")}
    channels = json.loads(CHANNELS_PATH.read_text(encoding="utf-8"))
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
