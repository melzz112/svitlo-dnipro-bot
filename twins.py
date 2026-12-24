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
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import db
import health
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
    """Датчики, стану яких зараз можна вірити. Юзербот мовчить — жодного."""
    return await known_sensors(now) if await health.userbot_alive(now) else {}


async def known_sensors(now: float) -> dict[str, dict]:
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


# ---------- подія датчика -> пуші близнюкам і опитування сусідів ----------

@dataclass
class Push:
    uid: int
    street: str
    num: str
    channel: str
    status: str  # off | on
    sched_end: float | None = None  # будинок зараз у слоті відключення за графіком — до котрої години


@dataclass
class Poll:
    uid: int
    street: str
    num: str
    channel: str
    event: str


SEEN_KEY = "twin_seen"  # {канал: останній оброблений стан}


async def mark_seen(ev: dict):
    """Подію з pending_events(commit=False) оброблено — більше не повертати."""
    seen = json.loads(await db.kv_get(SEEN_KEY) or "{}")
    seen[ev["channel"]] = ev["status"]
    await db.kv_set(SEEN_KEY, json.dumps(seen))


async def pending_events(now: float, commit: bool = True) -> list[dict]:
    """Зміни датчиків, на які пора реагувати: стан протримався TWIN_SETTLE_SEC («блимання» не рахуємо) і не старший
    за TWIN_EVENT_MAX_AGE_SEC (після рестарту старе лише запам'ятовуємо). Новий датчик / перший запуск — без подій."""
    from config import TWIN_EVENT_MAX_AGE_SEC, TWIN_SETTLE_SEC

    if not await health.userbot_alive(now):
        return []  # нічого й не запам'ятовуємо: оживе — розберемо
    raw = await db.kv_get(SEEN_KEY)
    first = not raw
    seen = json.loads(raw) if raw else {}
    known = sensors()
    out = []
    for r in await db._all("SELECT channel, status, changed_at FROM svitlobot_tg WHERE status != ''"):
        ch, st = r["channel"], r["status"]
        if ch not in known or seen.get(ch) == st:
            continue
        if first or ch not in seen:
            seen[ch] = st
            continue
        age = now - r["changed_at"]
        if age < TWIN_SETTLE_SEC:
            continue
        if age > TWIN_EVENT_MAX_AGE_SEC:
            seen[ch] = st  # застаріле лише запам'ятовуємо
            continue
        if commit:
            seen[ch] = st
        out.append({"event": f"{ch}:{r['changed_at']}", "channel": ch, "status": st, "ts": r["changed_at"]})
    await db.kv_set(SEEN_KEY, json.dumps(seen))
    return out


def _hour(now: float) -> float:
    from config import TZ

    t = datetime.fromtimestamp(now, TZ)
    return t.hour + t.minute / 60


def _off_slot(sch: dict, provider: str | None, grp: str | None, h: float):
    """Слот «відключення за графіком», що йде зараз, або None."""
    if not grp:
        return None
    slots = sch.get(provider or "dtek", {}).get("today", {}).get(grp, [])
    return next((s for s in slots if s.kind == "off" and s.start <= h < s.end), None)


def _quiet_now(user: dict, now: float) -> bool:
    from config import TZ
    from notifier import _quiet_hour

    return bool(user.get("quiet")) and _quiet_hour(datetime.fromtimestamp(now, TZ).hour)


def _rec_start(rec: dict, now: float) -> float:
    """Початок відкритого відключення будинку з kv house:{uid}."""
    from dtek_site import dt_ts

    return rec.get("start_ts") or dt_ts(rec.get("start") or "") or now


async def plan_event(ev: dict, now: float, sch: dict, users: list[dict]) -> tuple[list[Push], list[Poll]]:
    """Що робити зі зміною датчика (без Telegram): кому пуш від близнюка, кого опитати. Правила — спека п. 4, 6
    і правка 2026-12-09: підтверджений близнюк пушить і під час відключення за графіком (справжній час, а не графік),
    а опитувань під час графіка немає — збіг нічого не скаже."""
    from config import TWIN_MATCH_WINDOW_SEC, TWIN_POLL_MAX_HOUSES, TWIN_POLL_PER_HOUSE, TWIN_POLLS_PER_DAY

    ch, status = ev["channel"], ev["status"]
    sensor = sensors().get(ch)
    if not sensor:
        return [], []
    h = _hour(now)
    sensor_sched = bool(_off_slot(sch, sensor.get("provider"), sensor.get("grp"), h))
    alive = ch in await alive_sensors(now)
    pushes: list[Push] = []
    by_house: dict[tuple[str, str], list[dict]] = {}
    links: dict[tuple[str, str], dict | None] = {}
    asked: set[int] = set()  # дім і робота поруч з тим самим датчиком — опитування одне
    for u in users:
        street, num, prov = u.get("street") or "", u.get("house") or "", u.get("provider") or "dtek"
        if not street or not num or not db.wants_push(u):
            continue
        if (street, num) not in links:
            links[street, num] = await best_link(street, num)
        link = links[street, num]
        mine = bool(link and link["channel"] == ch)
        slot = _off_slot(sch, prov, u.get("grp"), h)
        rec = json.loads(await db.kv_get(f"house:{u['id']}") or "null")
        if status == "on":
            ours = bool(rec) and str(rec.get("src", "")).startswith("twin") and rec.get("channel") == ch
            if mine and (ours or (not rec and slot)):
                pushes.append(Push(u["id"], street, num, ch, "on"))
            continue
        if mine:
            if not rec:
                pushes.append(Push(u["id"], street, num, ch, "off", slot.end if slot else None))
            continue
        if slot or sensor_sched:
            continue  # хтось із пари зараз без світла за графіком — збіг нічого не скаже
        if rec and _rec_start(rec, now) < ev["ts"] - TWIN_MATCH_WINDOW_SEC:
            continue  # у будинку вже давно нема світла — «теж нема» нічого не скаже про цей датчик
        mute = set(filter(None, (u.get("mute") or "").split(",")))
        if not alive or mute & {"house", "poll"} or _quiet_now(u, now):
            continue
        pair = await db.twin_link_get(street, num, ch)
        if pair and pair["state"] == "confirmed":
            continue
        if not await near(street, num, sensor["street"], sensor["house"], prov, sensor.get("provider")):
            continue
        if u["uid"] in asked or await db.twin_polls_today(u["uid"], now - 86400) >= TWIN_POLLS_PER_DAY:
            continue
        asked.add(u["uid"])
        by_house.setdefault((street, num), []).append(u)
    polls: list[Poll] = []
    ranked = []
    for (street, num), us in by_house.items():
        pair = await db.twin_link_get(street, num, ch)
        ranked.append(((pair["agree"] + pair["disagree"]) if pair else 0, street, num, us))
    ranked.sort(key=lambda x: x[0])
    for _, street, num, us in ranked[:TWIN_POLL_MAX_HOUSES]:
        room = TWIN_POLL_PER_HOUSE - await db.twin_polls_for_event_house(ev["event"], street, num)
        polls += [Poll(u["uid"], street, num, ch, ev["event"]) for u in us[:max(room, 0)]]
    return pushes, polls


_TYPE_PREFIX = re.compile(r"^(вул|просп|пров|бульв|б-р|ж/м|жм|наб|пл|узвіз|шосе|туп|проїзд|мкр)\.?\s+", re.I)


def sensor_name(info: dict) -> str:
    """«вул. Калинова», «47» -> «Калинова 47» — як люди називають датчик."""
    return f"{_TYPE_PREFIX.sub('', info.get('street') or '')} {info.get('house') or ''}".strip()


def _hm(h: float) -> str:
    m = round(h * 60)
    return f"{m // 60 % 24:02d}:{m % 60:02d}"


def push_text(status: str, street: str, num: str, name: str, agree: int, sched_end: float | None = None) -> str:
    if status == "off":
        seen = f", збігся {agree} раз" if agree else ""
        if sched_end is not None:
            return (f"🏠 <b>Схоже, у твоєму будинку зникло світло</b>\n{street}, {num}\n"
                    f"🗓 За графіком — до {_hm(sched_end)}\n<i>Датчик-близнюк {name}{seen}.</i>")
        return (f"🏠 <b>Схоже, у твоєму будинку зникло світло</b>\n{street}, {num}\n"
                f"<i>Датчик-близнюк {name}{seen}. Сайт ДТЕК покаже це пізніше.</i>")
    return f"💡 <b>Схоже, у твоєму будинку з'явилося світло</b>\n<i>За датчиком-близнюком {name}.</i>"


def poll_text(name: str) -> str:
    return (f"💡 Датчик на {name} показує, що світло зникло. А у вас?\n\n"
            "<i>Ваші відповіді вчать бота точніше й швидше повідомляти вам і сусідам.</i>")


PUSH_ANSWER_SEC = 6 * 3600  # кнопку під пушем близнюка можна натиснути пізніше, ніж відповісти на опитування


async def _place_of(uid: int, channel: str) -> dict | None:
    """Про яку адресу людини був пуш цього датчика: та, чий він близнюк; інакше — перша."""
    u = await db.get_user(uid)
    for x in await db.places(uid) if uid > 0 else ():
        if x["street"] and x["house"] and (link := await best_link(x["street"], x["house"])) and link["channel"] == channel:
            return x
    return u


async def answer(uid: int, ev: str, v: str, now: float) -> str:
    """Кнопка під опитуванням чи пушем близнюка -> голос будинку. Адреса — з опитування (людина могла переїхати)."""
    from config import TWIN_VOTE_WINDOW_SEC

    ev = ev.replace("@", ":")
    channel, _, ts = ev.rpartition(":")
    name = sensor_name(sensors().get(channel) or {"street": channel})
    if v in ("off", "on", "away"):
        poll = await db.twin_poll_get(uid, ev)
        if not poll or now - int(ts) > TWIN_VOTE_WINDOW_SEC:
            return "⌛ Опитування вже закрите — дякую, що відгукнулися!"
        if v == "away":
            return "👌 Зрозуміло, дякую!"
        was = (await db.twin_link_get(poll["street"], poll["num"], channel) or {}).get("state")
        state = await vote(ev, poll["street"], poll["num"], channel, v == "off")
        await db.bump("twin_answer")
        text = "✅ Дякую! Записав — це допоможе точніше повідомляти вам і сусідам."
        if state == "confirmed" and was != "confirmed":
            text += f"\n\n🔗 Тепер повідомлятиму тобі одразу за датчиком {name}."
        return text
    if now - int(ts) > PUSH_ANSWER_SEC:
        return "⌛ Це вже давнє повідомлення — дякую!"
    u = await _place_of(uid, channel) or {}
    uid = u.get("id", uid)
    if not u.get("street") or not u.get("house"):
        return "👌 Дякую!"
    await vote(ev, u["street"], u["house"], channel, False)
    await db.bump("twin_answer")
    if v == "has":  # світло є — відключення «за близнюком» закриваємо без пуша
        rec = json.loads(await db.kv_get(f"house:{uid}") or "null")
        if rec and rec.get("src", "").startswith("twin") and rec.get("event") == ev:
            await db.kv_set(f"house:{uid}", "")
    return f"🙏 Дякую, врахую: датчик {name} цього разу не збігся з твоїм будинком."


# ---------- ручний вибір близнюка ----------
async def geo_house(street: str, num: str):
    """Координати будинку одразу (екран вибору близнюка), не чекаючи черги geo_step."""
    import address

    if await db.house_geo_get(street, num):
        return
    found = await address.forward_geocode(street, num)
    await db.house_geo_set(street, num, *(found or (None, None)))


async def pick_list(street: str, num: str, provider: str, now: float, offset: int = 0,
                    limit: int | None = None) -> list[tuple[str, str, int | None]]:
    """Живі датчики того ж постачальника, найближчі першими: [(канал, «Калинова 47», метри або None)].
    Без координат — спершу та сама вулиця, далі за назвою."""
    from config import TWIN_PICK_MAX

    limit = TWIN_PICK_MAX if limit is None else limit
    home = await _coords(street, num)
    items = []
    for ch, s in (await known_sensors(now)).items():
        if s.get("provider") and s["provider"] != provider:
            continue
        there = await _coords(s["street"], s["house"])
        dist = int(distance_m(home, there)) if home and there else None
        items.append((dist is None, s["street"] != street, dist or 0, sensor_name(s), ch, dist))
    items.sort()
    return [(ch, name, dist) for *_, name, ch, dist in items[offset:offset + limit]]


# ---------- звірка зв'язків з історією відключень будинків на сайті ДТЕК ----------
HIST_KEY = "twin_hist_cursor"


async def history_check(now: float):
    """Відключення будинків, що закінчились після минулої звірки: датчик зв'язку погас у межах ±90 хв від початку —
    голос «збіглося» (та сама подія, що й в опитуванні, — двічі не рахується), не погас — «не збіглося».
    Датчик без історії до того часу — пропускаємо (даних немає)."""
    from config import TWIN_MATCH_WINDOW_SEC as W

    if not await health.userbot_alive(now):
        return  # подій датчиків може бракувати — «не погас» було б наклепом на зв'язок
    cursor = int(await db.kv_get(HIST_KEY) or 0)
    last = cursor
    for o in await db.house_outages_closed_since(cursor + 1):
        last = max(last, o["end_ts"])
        for link in await db.twin_links_for_house(o["street"], o["num"]):
            if link["state"] == "broken":
                continue
            ch, start = link["channel"], o["start_ts"]
            if not await db.sensor_events_between(ch, 0, start - W):
                continue
            offs = [e for e in await db.sensor_events_between(ch, start - W, start + W) if e["status"] == "off"]
            if offs:
                await vote(f"{ch}:{offs[0]['ts']}", o["street"], o["num"], ch, True)
            else:
                await vote(f"dtek:{o['street']}:{o['num']}:{start}", o["street"], o["num"], ch, False)
    await db.kv_set(HIST_KEY, str(last))


# ---------- /stats ----------
async def stats(now: float) -> dict:
    from datetime import timedelta

    from config import TZ

    by_state = {r["state"]: r["n"] for r in await db._all("SELECT state, COUNT(*) n FROM twin_links GROUP BY state")}
    users = await db.users_with_address()
    covered = sum([1 for u in users if await best_link(u["street"], u["house"])])
    today = datetime.fromtimestamp(now, TZ)

    async def week(name: str) -> int:
        return sum([int(await db.kv_get(f"stat:{name}:{today - timedelta(days=i):%Y-%m-%d}") or 0) for i in range(7)])

    return {"confirmed": by_state.get("confirmed", 0), "candidate": by_state.get("candidate", 0),
            "broken": by_state.get("broken", 0), "covered": covered, "with_address": len(users),
            "pushes_7d": await week("twin_push"), "pushes_confirmed_by_dtek_7d": await week("twin_dtek_confirm"),
            "polls_sent_7d": await week("twin_poll"), "polls_answered_7d": await week("twin_answer")}
