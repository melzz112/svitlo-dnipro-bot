"""«Схоже, гасне твій район»: 3+ датчики поруч погасли за 2 хвилини, і це не графік.

check() з циклу notifier шукає таку групку серед свіжих подій і відкриває людям поруч (з адресою, тієї ж черги) живу картку
card.py у стані «район»: далі вона тихо стає «немає світла» або «обійшлося». Звірка на 18–21.12.2026: ~3 сигнали на добу поза
графіком; з датчиків поруч, де світло ще було, за 15 хв гасли 25 із 44 — тому пишемо «схоже».
"""
import json
import logging
import time
from datetime import datetime

import card
import db
import status
import twins
from config import DISTRICT_ENABLED, TZ
from providers import get_schedule

log = logging.getLogger(__name__)

RADIUS_M = 1500
WINDOW_SEC = 120
MIN_SENSORS = 3
FRESH_SEC = 5 * 60  # старші події (рестарт, юзербот дочитував канали) — вже не новина
PLAN_BEFORE_H, PLAN_AFTER_H = 20 / 60, 45 / 60  # відключення за графіком: від 20 хв до початку слоту до 45 хв після
COOLDOWN_SEC = 30 * 60
KEY = "district"  # kv: недавні сигнали [[lat, lon, ts], ...]


def _pos(s: dict) -> tuple[float, float]:
    return s["lat"], s["lon"]


def _hour(ts: float) -> float:
    d = datetime.fromtimestamp(ts, TZ)
    return d.hour + d.minute / 60 + d.second / 3600


def planned(sch: dict, grp: str, ts: float) -> bool:
    """Черга гасне за графіком. Графіка черги немає — теж так: не знаємо, тож мовчимо."""
    if grp not in (sch.get("today") or {}):
        return True
    h = _hour(ts)
    starts = [s.start for s in sch["today"][grp] or []] + [24 + s.start for s in (sch.get("tomorrow") or {}).get(grp) or []]
    return any(-PLAN_BEFORE_H <= h - x <= PLAN_AFTER_H for x in starts)


def clusters(offs: list[tuple[str, float]], known: dict[str, dict], is_planned) -> list[tuple[str, set[str], float]]:
    """Події «погас» [(канал, час)] -> [(останній датчик, усі датчики групки, час)]; планові відкинуто."""
    out = []
    offs = sorted(offs, key=lambda e: e[1])
    for ch, t in offs:
        w = {c for c, x in offs if t - WINDOW_SEC <= x <= t and twins.distance_m(_pos(known[c]), _pos(known[ch])) <= RADIUS_M}
        if len(w) >= MIN_SENSORS and sum(bool(is_planned(c, t)) for c in w) * 2 < len(w):
            out.append((ch, w, t))
    return out


async def _known(now: float) -> dict[str, dict]:
    return {ch: s for ch, s in (await twins.alive_sensors(now)).items()
            if s.get("lat") is not None and s.get("provider") and s.get("grp")}


async def near_counts(u: dict, now: float) -> tuple[int, int]:
    """(зі світлом, без світла) серед датчиків поруч з домом у чергах людини."""
    home = await twins._coords(u.get("street") or "", u.get("house") or "")
    if not home:
        return 0, 0
    st = [s["status"] for s in (await _known(now)).values()
          if s["provider"] == (u.get("provider") or "dtek") and s["grp"] in db.user_groups(u)
          and twins.distance_m(home, _pos(s)) <= RADIUS_M]
    return st.count("on"), st.count("off")


async def _twin_lit(u: dict, now: float) -> bool:
    link = await twins.best_link(u["street"], u["house"])
    twin = (await twins.alive_sensors(now)).get(link["channel"]) if link else None
    return bool(twin and twin["status"] == "on")


async def check(bot):
    if not DISTRICT_ENABLED:
        return
    now = time.time()
    known = await _known(now)
    offs = [(ch, s["changed_at"]) for ch, s in known.items() if s["status"] == "off" and now - s["changed_at"] <= FRESH_SEC]
    if len(offs) < MIN_SENSORS:
        return
    sch = {p: await get_schedule(provider=p) for p in {known[ch]["provider"] for ch, _ in offs}}
    dark_city = {p for p in sch if await db.get_emergency(p)}

    def is_planned(ch: str, t: float) -> bool:
        s = known[ch]
        return s["provider"] in dark_city or planned(sch[s["provider"]], s["grp"], t)

    past = [x for x in json.loads(await db.kv_get(KEY) or "[]") if now - x[2] < COOLDOWN_SEC]
    for center, chans, t in clusters(offs, known, is_planned):
        if any(twins.distance_m((x[0], x[1]), _pos(known[c])) <= RADIUS_M for x in past for c in chans):
            continue
        past.append([*_pos(known[center]), t])
        await db.kv_set(KEY, json.dumps(past))  # до розсилки: збій посередині не повторить сигнал усім
        n = await _tell(bot, _pos(known[center]), {(known[c]["provider"], known[c]["grp"]) for c in chans}, len(chans), t, sch, now)
        log.info("район: %d датчиків поруч з %s погасли, людей: %d", len(chans), center, n)


async def _tell(bot, center: tuple[float, float], grps: set, n: int, t: float, sch: dict, now: float) -> int:
    told, seen = 0, set()
    for u in await db.users_with_group():
        if u["uid"] in seen:
            continue  # дім і робота поруч — попередження одне
        prov = u.get("provider") or "dtek"
        if not (db.wants_push(u) and u.get("street") and u.get("house")):
            continue
        grp = next((g for g in db.user_groups(u) if (prov, g) in grps), None)
        home = await twins._coords(u["street"], u["house"]) if grp else None
        if not home or twins.distance_m(home, center) > RADIUS_M:
            continue
        try:
            if (await status.dark_now(u, grp, sch[prov]))[0] or await _twin_lit(u, now):
                continue
            if await card.district_event(bot, u, grp, n, t):
                told += 1
                seen.add(u["uid"])
        except Exception:  # одна людина не валить решту
            log.exception("район: %s", u["id"])
    return told
