"""Адреси датчиків Світлобота для близнюків: назва каналу -> вулиця й будинок як на сайті ДТЕК.

    python scripts/fill_sensor_addresses.py --db-path dtek_seed.db           # лише показати
    python scripts/fill_sensor_addresses.py --db-path dtek_seed.db --write   # дописати знайдене в svitlobot_channels.json
    python scripts/fill_sensor_addresses.py --db-path dtek_seed.db --points points.txt --write

--points — точки з карти svitlobot.in.ua/map (рядок «slug|адреса|lat|lon|D14.1 або C1.1 або -»): точна адреса й
координати від самого Світлобота; нові канали додаються в список (юзербот підпишеться після перезапуску).
--js — друкує JS, який на відкритій карті повертає такі рядки лише для точок, яких ще немає в списку («?» замість
назви каналу: карта її не віддає, назва видна в картці датчика).

Група нового датчика — з довідника ДТЕК за адресою, а якщо будинку там немає — з карти (її вписав власник датчика).
Група на Світлоботі буває застарілою (Калинова 47 там 16.1, а на сайті ДТЕК і за фактом — 14.1), але й довідник
не завжди правий щодо самого датчика (адреса з назви каналу може бути неточною). Тому кожен запуск лише показує
розбіжності, а міняє групу тільки для каналів з --fix-groups, перевірених руками (сайт ДТЕК / історія датчика):

    python scripts/fill_sensor_addresses.py --db-path dtek_fresh.db --fix-groups svitlobot_kalinova_47 --write

Береться назва каналу («svitlobot_kalinova_47»), латиниця -> кирилиця, вулиця шукається в довіднику dtek_streets.
Канали, де street/house уже є, не чіпаємо. «НЕ ЗНАЙДЕНО» — дописати руками (поля "street" і "house").
"""
import argparse
import json
import re
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from address import find_house, match_street, norm_house, parse_text_address, street_options  # noqa: E402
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


def _street_with_house(conn, query: str, house: str, streets: list[str]) -> tuple[str, str] | None:
    """(вулиця, номер) як у ДТЕК — лише якщо такий будинок там справді є («Макарова 1Б» не стане «вул. Макова, 1Б»).
    Номер — як у боті: «5А» знайде «5/А»."""
    for st in dict.fromkeys(filter(None, [match_street(query, streets), *street_options(query, streets)])):
        nums = {r[0]: r[1] for r in conn.execute(
            "SELECT h.house_raw, h.house_norm FROM dtek_houses h JOIN dtek_streets s ON s.id=h.street_id "
            "WHERE s.raw_name=?", (st,))}
        if found := find_house(nums, house):
            return st, found[1]
    return None


def _other_town(addr: str) -> bool:
    """«с. Любимівка -> вул. Передова 48»: вулиця з такою назвою є і в Дніпрі, але це не вона."""
    return "->" in addr and not re.search(r"дн[іi]про\s*$", addr.split("->")[0].strip(), re.I)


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


def _house_groups(conn, street: str, house: str) -> tuple[str, list[str]] | None:
    """Будинок у довіднику -> ("dtek" | "cek", [черги]); None — такого будинку немає."""
    row = conn.execute(
        "SELECT h.operator, h.group_name, h.grps FROM dtek_houses h JOIN dtek_streets s ON s.id=h.street_id "
        "WHERE s.raw_name=? AND h.house_norm=?", (street, norm_house(house))).fetchone()
    return (row[0], [g for g in (row[2] or "").split(",") if g] or ([row[1]] if row[1] else [])) if row else None


def merge_points(channels: dict, points_path: str, streets: list[str], conn) -> None:
    """Точки з карти Світлобота -> svitlobot_channels.json: нові канали, координати, чого бракує у відомих.

    Адресу й чергу відомого датчика не перетираємо: вони вже звірені з сайтом ДТЕК, а на карті бувають застарілі.
    Черга нового датчика — з довідника ДТЕК за адресою; підпис на карті — якщо будинку в довіднику немає або
    в будинку кілька черг і підпис — одна з них."""
    for line in Path(points_path).read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        slug, addr, lat, lon, label = line.split("|")
        if slug.strip() in ("", "?"):  # назву каналу ще не подивились на карті
            print(f"ПРОПУСТИВ {addr}: немає назви каналу")
            continue
        ch = "svitlobot_" + slug.lstrip("~")
        ch = next((k for k in channels if k.lower() == ch.lower()), ch)
        fresh = ch not in channels
        info = channels.setdefault(ch, {})
        if not info.get("street"):
            place = addr.split("->")[-1].replace("i", "і")  # «Сiчових» з латинською i
            street_q, house = parse_text_address(re.sub(r"\(.*?\)", "", place))
            found = None
            if street_q and house and not _other_town(addr):
                found = (_street_with_house(conn, street_q, house, streets)
                         or ("-" in house and _street_with_house(conn, street_q, house.split("-")[0], streets)))  # «6-30» — кв. 30
            if found:
                info["street"], info["house"] = found
            elif street_q and house:
                # будинку в довіднику ДТЕК не знайшли — адреса як на карті; «поруч» усе одно рахуємо за координатами
                info["street"], info["house"], info["addr_src"] = street_q.strip(" ,"), norm_house(house), "map"
        info["lat"], info["lon"] = float(lat), float(lon)
        if not info.get("grp"):
            on_map = None if label == "-" else ("cek" if label[0] == "C" else "dtek", label[1:])
            site = None if info.get("addr_src") or not info.get("street") else _house_groups(
                conn, info["street"], info["house"])
            if site and site[1] and not (on_map and on_map[0] == site[0] and on_map[1] in site[1]):
                info["provider"], info["grp"] = site[0], site[1][0]
            elif on_map:
                info["provider"], info["grp"] = on_map
        if fresh:
            state = ("без групи" if not info.get("grp") else
                     "адреса з карти" if info.get("addr_src") else "адреса" if info.get("street") else "без адреси")
            print(f"НОВИЙ {ch:40} {info.get('provider') or '?'} {info.get('grp') or '?':5} {info.get('street', addr)}, "
                  f"{info.get('house', '')} [{state}; на карті: {addr}, {label}]")


JS = """const known = %s;
const u = performance.getEntriesByType('resource').map(e => e.name).filter(n => n.includes('getChannelsForMap')).pop();
const raw = u ? await (await fetch(u)).text() : '';
const all = raw.split('\\n').map(l => l.split(';&&&;')).filter(f => f.length > 9);
const box = all.filter(f => +f[6] > 48.32 && +f[6] < 48.60 && +f[7] > 34.75 && +f[7] < 35.30);
const free = new Set(known.map((k, i) => i)), fresh = [];
for (const f of box) {
  const i = [...free].find(i => Math.abs(known[i][1] - f[6]) < 0.0002 && Math.abs(known[i][2] - f[7]) < 0.0003);
  if (i === undefined) fresh.push(f); else free.delete(i);
}
const row = f => { const g = f[9].match(/(ДТЕК|ЦЕК)\\) — група ([\\d.]+)/);
  return ['?', f[3].replace(/^(м\\.)?\\s*Дніпро\\s*(->|,)\\s*/i, ''),
          (+f[6]).toFixed(4), (+f[7]).toFixed(4), g ? (g[1] == 'ЦЕК' ? 'C' : 'D') + g[2] : '-'].join('|'); };
[`усього ${all.length}, Дніпро ${box.length}, нових точок ${fresh.length}; без точки: `
 + ([...free].map(i => known[i][0]).join(' ') || '—'), ...fresh.map(row)]"""


def map_js(channels: dict) -> str:
    """JS для відкритої сторінки svitlobot.in.ua/map: рядки для --points лише по точках, яких ще немає в списку.
    Назв каналів у даних карти немає (з 23.12.2026) — впізнаємо за координатами, а «?» у рядку треба замінити назвою
    каналу з картки датчика. «Без точки» й нова точка з тією ж адресою — той самий датчик, який посунули на карті."""
    return JS % json.dumps([[k.lower().removeprefix("svitlobot_"), v.get("lat", 0), v.get("lon", 0)]
                            for k, v in channels.items()], ensure_ascii=False)


def map_only_hints(channels: dict, conn, streets: list[str]) -> list[str]:
    """Датчики з адресою «з карти», для яких у довіднику тепер є схожий будинок, — переносити руками: сенсор може
    стояти в іншому населеному пункті з такою ж вулицею."""
    out = []
    for ch, info in channels.items():
        if info.get("addr_src") and (hit := _street_with_house(conn, info["street"], info["house"], streets)):
            out.append(f"{ch}: «{info['street']}, {info['house']}» -> можливо, {hit[0]}, {hit[1]} "
                       f"({', '.join(_house_groups(conn, *hit)[1]) or 'без черги'}; у списку {info.get('grp')})")
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db-path", help="БД з довідником dtek_streets")
    ap.add_argument("--js", action="store_true", help="лише надрукувати JS для карти Світлобота (нові датчики)")
    ap.add_argument("--points", help="точки з карти Світлобота: slug|адреса|lat|lon|група")
    ap.add_argument("--write", action="store_true", help="дописати знайдене в svitlobot_channels.json")
    ap.add_argument("--fix-groups", default="", help="канали через кому: взяти групу з довідника ДТЕК")
    args = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    if args.js:
        print(map_js(json.loads(CHANNELS_PATH.read_text(encoding="utf-8"))))
        return
    if not args.db_path:
        ap.error("потрібен --db-path")

    streets = [r[0] for r in sqlite3.connect(args.db_path).execute("SELECT raw_name FROM dtek_streets")]
    titles = {k.removeprefix("svb_title:"): v for k, v in
              sqlite3.connect(args.db_path).execute("SELECT k, v FROM kv WHERE k LIKE 'svb_title:%'")}
    channels = json.loads(CHANNELS_PATH.read_text(encoding="utf-8"))
    if args.points:
        merge_points(channels, args.points, streets, sqlite3.connect(args.db_path))
    fix = set(filter(None, args.fix_groups.split(",")))
    for ch, was, now in sync_groups(channels, sqlite3.connect(args.db_path), fix):
        print(f"{ch:40} група {was}, у довіднику ДТЕК {now}" + (" -> виправлено" if ch in fix else ""))
    for line in map_only_hints(channels, sqlite3.connect(args.db_path), streets):
        print("ПЕРЕВІР", line)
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
