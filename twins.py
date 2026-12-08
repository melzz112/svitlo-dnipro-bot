"""Датчики-близнюки: будинок без датчика ↔ сусідній датчик Світлобота, який гасне й вмикається разом з ним.

Пост датчика приходить за секунди (юзербот слухає канали), а сайт ДТЕК показує аварію десь за годину. Коли зв'язок
будинку з датчиком підтверджено, людям у будинку одразу пишемо «схоже, зникло / з'явилось світло».
Зв'язки беремо: з ручного вибору людини, з відповідей на опитування («датчик погас — а у вас?»), зі звірки з
історією відключень будинків на сайті ДТЕК. Ні карти мереж, ні «хто від якої підстанції» — лише пара будинок ↔ датчик.
Специфікація: docs/superpowers/specs/2026-12-08-sensor-twins-design.md.
"""
import json
import math
import re
import time
from pathlib import Path

import db
from config import TWIN_NEAR_M

CHANNELS_PATH = Path(__file__).with_name("svitlobot_channels.json")

_CITY_WORDS = {"dnipro", "dnepr", "dp", "dnipr0"}


def slug_address(slug: str) -> tuple[str, str | None]:
    """Назва каналу -> (слова вулиці латиницею, номер будинку). «svitlobot_kalinova_47» -> («kalinova», «47»),
    «svitlobot_DneprYantarnaya_81_2» -> («yantarnaya», «81/2»). Номера немає — None."""
    s = re.sub(r"(?i)^svitlobot_?", "", slug)
    s = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", s)  # CamelCase -> слова
    s = re.sub(r"(?<=[A-Za-z])(?=\d)", " ", s)  # «Myru51» -> «Myru 51»
    tokens = [t.lower() for t in re.split(r"[\s_\-]+", s) if t]
    nums: list[str] = []
    while tokens and re.fullmatch(r"\d+[a-zа-я]?", tokens[-1]):
        nums.insert(0, tokens.pop())
    words = [t for t in tokens if t not in _CITY_WORDS]
    return " ".join(words), ("/".join(nums) if nums else None)


def sensors(path: Path = CHANNELS_PATH) -> dict[str, dict]:
    """Датчики з відомою адресою: {канал: {provider, grp, street, house}}. Без адреси — у близнюках не беруть участі."""
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {ch: v for ch, v in raw.items() if v.get("street") and v.get("house")}


# ---------- координати адрес і «поруч» ----------
GEO_RETRY_SEC = 30 * 86400  # адресу, якої геокодер не знайшов, питаємо знову не раніше


def distance_m(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * 6371000 * math.asin(math.sqrt(h))


async def _coords(street: str, num: str) -> tuple[float, float] | None:
    g = await db.house_geo_get(street, num)
    return (g["lat"], g["lon"]) if g and g["lat"] is not None else None


async def near(street: str, num: str, s_street: str, s_house: str, provider_house: str, provider_sensor: str) -> bool:
    """Будинок поруч з датчиком: той самий постачальник і ≤ TWIN_NEAR_M (без координат — та сама вулиця)."""
    if provider_sensor and provider_house != provider_sensor:  # у датчика без підпису постачальник невідомий
        return False
    a, b = await _coords(street, num), await _coords(s_street, s_house)
    if a and b:
        return distance_m(a, b) <= TWIN_NEAR_M
    return street == s_street


async def _geo_todo(now: float) -> tuple[str, str] | None:
    wanted = [(s["street"], s["house"]) for s in sensors().values()]
    wanted += [(u["street"], u["house"]) for u in await db.users_with_address()]
    for street, num in dict.fromkeys(wanted):
        g = await db.house_geo_get(street, num)
        if not g or (g["lat"] is None and now - g["ts"] >= GEO_RETRY_SEC):
            return street, num
    return None


async def geo_step(now: float | None = None) -> bool:
    """Одна адреса за виклик: спершу датчики, далі будинки підписників. True — щось геокодували.
    Координати датчиків з карти Світлобота (lat/lon у svitlobot_channels.json) пишемо всі одразу, без Nominatim."""
    import address

    now = time.time() if now is None else now
    wrote = False
    for s in sensors().values():
        if s.get("lat") is not None and not await db.house_geo_get(s["street"], s["house"]):
            await db.house_geo_set(s["street"], s["house"], s["lat"], s["lon"])
            wrote = True
    if wrote:
        return True
    todo = await _geo_todo(now)
    if not todo:
        return False
    found = await address.forward_geocode(*todo)
    await db.house_geo_set(*todo, *(found or (None, None)))
    return True


# ---------- живі датчики ----------
DEAD_OFF_SEC = 3 * 86400  # канал пише лише при зміні; «світла нема» понад 3 доби — це датчик лежить, а не світло


async def alive_sensors(now: float) -> dict[str, dict]:
    """Датчики з адресою і відомим станом, крім тих, що «без світла» понад DEAD_OFF_SEC: {канал: {..., status, changed_at}}."""
    rows = {r["channel"]: r for r in await db._all("SELECT * FROM svitlobot_tg WHERE status != ''")}
    out = {}
    for ch, info in sensors().items():
        r = rows.get(ch)
        if not r or (r["status"] == "off" and now - r["changed_at"] > DEAD_OFF_SEC):
            continue
        out[ch] = {**info, "status": r["status"], "changed_at": r["changed_at"]}
    return out


# ---------- зв'язки будинок ↔ датчик ----------
RATIO_MIN_VOTES = 5  # частку рахуємо лише від стількох голосів: інакше ручний зв'язок ламався б від першого промаху


def _state(link: dict, prev: str) -> str:
    from config import TWIN_BREAK_RATIO, TWIN_BREAK_STREAK, TWIN_CONFIRM_AGREE, TWIN_CONFIRM_RATIO

    a, d = link["agree"], link["disagree"]
    ratio = a / (a + d) if a + d else 0.0
    if prev == "confirmed":
        if link["miss_streak"] >= TWIN_BREAK_STREAK or (a + d >= RATIO_MIN_VOTES and ratio < TWIN_BREAK_RATIO):
            return "broken"
        return "confirmed"
    if link["manual"] and prev != "broken":
        return "confirmed"
    if a >= TWIN_CONFIRM_AGREE and ratio >= TWIN_CONFIRM_RATIO:
        return "confirmed"
    if prev == "broken" and not link["miss_streak"]:
        return "candidate"  # знову збіглося
    return prev


def _blank(street: str, num: str, channel: str) -> dict:
    return {"street": street, "num": num, "channel": channel, "agree": 0, "disagree": 0, "miss_streak": 0,
            "manual": 0, "state": "candidate"}


async def vote(event: str, street: str, num: str, channel: str, agree: bool) -> str:
    """Голос будинку за подію датчика (один на подію) -> новий стан зв'язку: candidate | confirmed | broken."""
    link = await db.twin_link_get(street, num, channel) or _blank(street, num, channel)
    if not await db.twin_vote_add(event, street, num, channel, int(agree)):
        return link["state"]
    if agree:
        link["agree"] += 1
        link["miss_streak"] = 0
    else:
        link["disagree"] += 1
        link["miss_streak"] += 1
    prev = link["state"]
    link["state"] = _state(link, prev)
    if prev == "confirmed" and link["state"] == "broken" and link["manual"]:
        await db.kv_set(f"twin_notice:{street}|{num}", channel)  # notifier скаже мешканцям один раз
    await db.twin_link_put(link)
    return link["state"]


async def set_manual(street: str, num: str, channel: str | None):
    """Людина сама вибрала датчик-близнюк (None — прибрати). Ручний зв'язок — на будинок, одразу підтверджений."""
    for link in await db.twin_links_for_house(street, num):
        if link["manual"] and link["channel"] != channel:
            link["manual"] = 0
            link["state"] = _state(link, "candidate")
            await db.twin_link_put(link)
    if channel:
        link = await db.twin_link_get(street, num, channel) or _blank(street, num, channel)
        link.update(manual=1, miss_streak=0, state="confirmed")
        await db.twin_link_put(link)


async def best_link(street: str, num: str) -> dict | None:
    links = [lk for lk in await db.twin_links_for_house(street, num) if lk["state"] == "confirmed"]
    return max(links, key=lambda lk: (lk["manual"], lk["agree"]), default=None)


def broke_manual_text(sensor_name: str) -> str:
    return (f"ℹ️ Датчик {sensor_name} двічі не збігся з твоїм будинком — пуші від нього вимкнув. "
            "Вибрати інший: ⚙️ Налаштування → «🔗 Мій датчик-близнюк».")
