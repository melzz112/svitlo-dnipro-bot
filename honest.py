"""Чесний графік: наскільки вчасно за графіком дають світло — за датчиками Світлобота.

note() запам'ятовує слот, який іде зараз, з останнім відомим кінцем (графік ще можуть змінити). settle() через
4 год після кінця дивиться, коли датчики групи справді ввімкнулись: медіана -> slot_facts.delay_min.
line() — рядок для людей: «вчасно N з M» і звичний проміжок. Точного «насправді о 14:20» не обіцяємо: звірка за
9–19.12.2026 показала, що такий прогноз майже не точніший за сам графік. Про запізнення вимкнення теж мовчимо:
датчик помічає «світла нема» не одразу, тож справжню хвилину не знаємо.
"""
import logging
import math
import statistics
import time
from datetime import datetime, timedelta

import db
from config import TZ

log = logging.getLogger(__name__)

SETTLE_SEC = 4 * 3600  # стільки чекаємо «дали» після кінця слоту
DEAD_SEC = 3 * 86400  # «світла нема» довше — датчик лежить
MIN_KNOWN, MIN_OFF, MIN_OFF_SHARE = 4, 3, 0.3  # датчиків з відомим станом / без світла / частка: менше — не факт
OK_MIN = 15  # «вчасно» — не пізніше ніж на стільки хвилин
DAYS = 14
MIN_SLOTS = 10  # менше випадків — людям не показуємо
MAX_WIDTH_MIN = 60  # ширший проміжок нічого не каже
EVERY_SEC = 5 * 60
_next = 0.0


def current_slots(sch: dict, now: float) -> dict[str, tuple[int, int]]:
    """Слоти «off», що йдуть зараз: {черга: (початок, кінець)} unix; 24:00 + 00:00 завтра — одне відключення."""
    midnight = datetime.fromtimestamp(now, TZ).replace(hour=0, minute=0, second=0, microsecond=0)
    h = (now - midnight.timestamp()) / 3600
    out = {}
    for grp, slots in (sch.get("today") or {}).items():
        s = next((s for s in slots or [] if s.kind == "off" and s.start <= h < s.end), None)
        if not s:
            continue
        end = s.end
        if end >= 24:
            nxt = next((x for x in (sch.get("tomorrow") or {}).get(grp) or [] if x.kind == "off" and x.start == 0), None)
            end = 24 + (nxt.end if nxt else 0)
        out[grp] = tuple(int((midnight + timedelta(hours=x)).timestamp()) for x in (s.start, end))
    return out


async def note(provider: str, sch: dict, now: float, emergency: bool = False):
    """Записати / уточнити слоти, що йдуть зараз. Екстрені — графік не діє, такі слоти не рахуємо."""
    rows = await db._all("SELECT * FROM slot_facts WHERE provider=? AND settled=0 AND start_ts<=? AND end_ts>=?",
                         (provider, int(now), int(now) - EVERY_SEC * 3))
    open_ = {r["grp"]: r for r in rows}
    cur = {} if emergency else current_slots(sch, now)
    for grp, (a, b) in cur.items():
        r = open_.get(grp)
        if r and r["end_ts"] >= a:  # той самий слот (або продовження через північ)
            if r["end_ts"] != b:
                await db._exec("UPDATE slot_facts SET end_ts=? WHERE provider=? AND grp=? AND start_ts=?",
                               (b, provider, grp, r["start_ts"]))
        else:
            await db._exec("INSERT OR IGNORE INTO slot_facts(provider, grp, start_ts, end_ts) VALUES(?,?,?,?)",
                           (provider, grp, a, b))
    for grp, r in open_.items():
        # слот ще мав іти, а в графіку його вже нема (скасували, екстрені) — порівнювати нема з чим
        if r["end_ts"] > now and grp not in cur and (emergency or grp in (sch.get("today") or {})):
            await db._exec("DELETE FROM slot_facts WHERE provider=? AND grp=? AND start_ts=?",
                           (provider, grp, r["start_ts"]))


def measure(events: dict[str, list[tuple[int, str]]], a: int, b: int) -> tuple[int | None, int]:
    """Події датчиків групи за слот a–b -> (медіана запізнення, хв, або None; скільки датчиків були без світла).
    Беремо датчики, що в середині слоту були без світла, і їх перше «є» після неї (немає за 4 год — 240 хв)."""
    mid = (a + b) / 2
    known, delays = 0, []
    for evs in events.values():
        before = [e for e in evs if e[0] <= mid]
        if not before or (before[-1][1] == "off" and mid - before[-1][0] > DEAD_SEC):
            continue
        known += 1
        if before[-1][1] == "off":
            on = next((t for t, st in evs if st == "on" and mid < t <= b + SETTLE_SEC), b + SETTLE_SEC)
            delays.append((on - b) / 60)
    if known < MIN_KNOWN or len(delays) < MIN_OFF or len(delays) < MIN_OFF_SHARE * known:
        return None, len(delays)
    return round(statistics.median(delays)), len(delays)


async def settle(now: float) -> int:
    """Слоти, що скінчились понад 4 год тому, — порівняти з датчиками. Повертає, скільки виміряли."""
    rows = await db._all("SELECT * FROM slot_facts WHERE settled=0 AND end_ts<=?", (int(now) - SETTLE_SEC,))
    done = 0
    for r in rows:
        a, b = r["start_ts"], r["end_ts"]
        evs: dict[str, list] = {}
        for e in await db._all(
                "SELECT e.channel, e.status, e.ts FROM sensor_events e JOIN svitlobot_tg s ON s.channel=e.channel "
                "WHERE s.provider=? AND s.grp=? AND e.ts<=? ORDER BY e.ts", (r["provider"], r["grp"], b + SETTLE_SEC)):
            evs.setdefault(e["channel"], []).append((e["ts"], e["status"]))
        # юзербот лежав — жодної події в усьому місті: датчики «застигли», міряти нема чим
        alive = await db._all("SELECT 1 FROM sensor_events WHERE ts BETWEEN ? AND ? LIMIT 1", (b - 3600, b + SETTLE_SEC))
        delay, n = measure(evs, a, b) if alive else (None, 0)
        await db._exec("UPDATE slot_facts SET settled=1, delay_min=?, sensors=? WHERE provider=? AND grp=? AND start_ts=?",
                       (delay, n, r["provider"], r["grp"], a))
        done += delay is not None
    if rows:
        await db._exec("DELETE FROM slot_facts WHERE end_ts<?", (int(now) - 90 * 86400,))
    return done


async def step(now: float | None = None):
    """З циклу notifier; сам тримає темп — раз на EVERY_SEC."""
    global _next
    from providers import get_schedule

    if time.monotonic() < _next:
        return
    _next = time.monotonic() + EVERY_SEC
    now = time.time() if now is None else now
    for prov in db.PROVIDERS:
        await note(prov, await get_schedule(provider=prov), now, bool(await db.get_emergency(prov)))
    await settle(now)


async def stats(provider: str, grp: str, now: float | None = None) -> dict | None:
    """{"n", "ok", "lo", "hi"} за DAYS діб: випадків, вчасно, звичний проміжок (20–80 %), хв. Мало даних — None."""
    now = time.time() if now is None else now
    d = [r["delay_min"] for r in await db._all(
        "SELECT delay_min FROM slot_facts WHERE provider=? AND grp=? AND settled=1 AND delay_min IS NOT NULL AND end_ts>=?",
        (provider, grp, int(now) - DAYS * 86400))]
    if len(d) < MIN_SLOTS:
        return None
    q = statistics.quantiles(d, n=5)
    return {"n": len(d), "ok": sum(x <= OK_MIN for x in d), "lo": q[0], "hi": q[3]}


async def line(provider: str, grp: str, sch: dict, now: float | None = None) -> str | None:
    """Для «Зараз» під час слоту: «📊 Зазвичай дають між 13:50 і 14:15 · вчасно 27 з 30»."""
    now = time.time() if now is None else now
    slot = current_slots(sch, now).get(grp)
    s = await stats(provider, grp, now) if slot else None
    if not s:
        return None
    # о 24:00 без графіка на завтра справжнього кінця не знаємо
    unsure = datetime.fromtimestamp(slot[1], TZ).strftime("%H:%M") == "00:00" and not (sch.get("tomorrow") or {}).get(grp)
    lo, hi = (math.floor((slot[1] + s["lo"] * 60) / 300) * 300, math.ceil((slot[1] + s["hi"] * 60) / 300) * 300)
    when = ""
    if not unsure and s["hi"] - s["lo"] <= MAX_WIDTH_MIN and hi > now:
        when = f"зазвичай дають між {datetime.fromtimestamp(lo, TZ):%H:%M} і {datetime.fromtimestamp(hi, TZ):%H:%M} · "
    return f"📊 {when}вчасно {s['ok']} з {s['n']}".replace("📊 з", "📊 З").replace("📊 в", "📊 В")


async def summary(provider: str, grp: str) -> str | None:
    """Для екрана графіка — з поясненням, що таке «вчасно»."""
    s = await stats(provider, grp)
    if not s:
        return None
    return (f"📊 <b>Чи можна вірити графіку?</b>\nУ групі {grp} світло дали вчасно {s['ok']} з {s['n']} разів "
            f"(запізнення до {OK_MIN} хв). Рахую за датчиками в будинках за {DAYS} днів.")
