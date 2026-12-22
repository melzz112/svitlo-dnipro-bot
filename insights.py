"""Історія відключень і самоперевірка бота.

1) Прогноз «коли дадуть». Обхід міста й перевірки вулиць бачать будинки без світла (site_houses); вулиці, де
   світла немає, перевіряються знову щонайменше раз на DTEK_SWEEP_HOT_SEC. Коли будинки, що були без світла,
   стають зі світлом — це завершене відключення: пишемо його в outage_log (вулиця, черга, тип, початок,
   кінець, що обіцяв ДТЕК). По схожих випадках (та сама вулиця -> черга -> місто, той самий тип) рахуємо,
   на скільки ДТЕК зазвичай помиляється з часом і скільки такі відключення тривають.
2) Точність. Раз на ACC_EVERY бот записує, що він каже про кожну групу в «⚡ Зараз» (є / немає світла),
   і що в той самий момент бачать датчики Світлобота в будинках групи (лише коли вони майже одностайні).
   Частка збігів за тиждень — в /stats і внизу «Зараз».
"""
import logging
import statistics
import time
from datetime import datetime

import db
from config import TZ

log = logging.getLogger(__name__)

OUT_KINDS = ("emergency", "accident", "planned", "other")
MAX_GAP_SEC = 30 * 60  # будинок бачили без світла не раніше ніж за 30 хв до «є світло» — інакше кінець невідомий
MIN_DUR_SEC = 5 * 60  # коротші — шум сайту
MAX_DUR_SEC = 3 * 86400
HISTORY_DAYS = 30
MIN_SAMPLES = {"street": 3, "grp": 5, "city": 8}


def _ts(s: str | None) -> int | None:
    """«17:16 20.11.2026» -> unix (Київ)."""
    try:
        return int(datetime.strptime((s or "").strip(), "%H:%M %d.%m.%Y").replace(tzinfo=TZ).timestamp())
    except ValueError:
        return None


async def record_ended(street: str, houses: list, now: int | None = None) -> int:
    """Свіжа відповідь сайту по вулиці (до запису в site_houses) -> завершені відключення в outage_log.
    houses — dtek_site.House. Повертає, скільки випадків записали."""
    now = now or int(time.time())
    kinds = ",".join("?" * len(OUT_KINDS))
    prev = await db._all(f"SELECT * FROM site_houses WHERE street=? AND kind IN ({kinds})", (street, *OUT_KINDS))
    if not prev:
        return 0
    fresh = {h.num: h for h in houses}
    ended: dict[tuple, dict] = {}
    for r in prev:
        h = fresh.get(r["num"])
        if h is None or h.kind in OUT_KINDS or r["cek"]:
            continue  # будинку у відповіді немає / досі без світла / ЦЕК
        if now - r["ts"] > MAX_GAP_SEC:
            continue  # давно не дивились — коли саме дали, не знаємо
        start = _ts(r["start"]) or r["ts"]
        if not MIN_DUR_SEC <= now - start <= MAX_DUR_SEC:
            continue
        key = (r["kind"], start)
        e = ended.setdefault(key, {"grp": (r["groups"] or "").split(",")[0], "reason": r["sub_type"] or "",
                                   "planned": _ts(r["end_"]), "n": 0})
        e["n"] += 1
    for (kind, start), e in ended.items():
        await db._exec(
            "INSERT INTO outage_log(street, grp, kind, reason, start_ts, end_ts, planned_end_ts, houses) "
            "VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(street, kind, start_ts) DO UPDATE SET houses=houses+excluded.houses",
            (street, e["grp"], kind, e["reason"][:120], start, now, e["planned"], e["n"]))
    if ended:
        await db._exec("DELETE FROM outage_log WHERE end_ts < ?", (now - 2 * HISTORY_DAYS * 86400,))
    return len(ended)


async def _samples(kind: str, scope: str, value: str, since: int) -> list[dict]:
    where = {"street": "street=?", "grp": "grp=?", "city": "1=1"}[scope]
    args = (kind, since) + ((value,) if scope != "city" else ())
    return await db._all(f"SELECT start_ts, end_ts, planned_end_ts FROM outage_log WHERE kind=? AND end_ts>=? AND {where}",
                         args)


async def estimate(kind: str | None, street: str = "", grp: str = "", start: int | None = None, planned: int | None = None,
                   now: float | None = None) -> int | None:
    """Коли справді дадуть за схожими випадками (ті самі, що в forecast): обіцяне ДТЕК + його звичне запізнення, без
    обіцяного — звична тривалість. None — даних замало, ДТЕК зазвичай вкладається або цей час уже минув."""
    if kind not in OUT_KINDS:
        return None
    now = now or time.time()
    for scope, value in (("street", street), ("grp", grp), ("city", "")):
        if scope != "city" and not value:
            continue
        rows = await _samples(kind, scope, value, int(now - HISTORY_DAYS * 86400))
        if len(rows) >= MIN_SAMPLES[scope]:
            break
    else:
        return None
    delays = [r["end_ts"] - r["planned_end_ts"] for r in rows if r["planned_end_ts"]]
    if planned and len(delays) >= max(3, len(rows) // 2):
        delay = statistics.median(delays)
        eta = planned + delay if abs(delay) >= 15 * 60 else None
    else:
        eta = start + statistics.median([r["end_ts"] - r["start_ts"] for r in rows]) if start else None
    return round(eta / 300) * 300 if eta and eta > now else None


def _hm(ts: float) -> str:
    return datetime.fromtimestamp(ts, TZ).strftime("%H:%M")


def _dur(sec: float) -> str:
    sec = int(sec)
    h, m = sec // 3600, sec % 3600 // 60
    if h and m >= 5:
        return f"{h} год {m // 5 * 5} хв"
    return f"{h} год" if h else f"{max(m, 5) // 5 * 5} хв"


async def forecast(kind: str | None, street: str = "", grp: str = "", start: str | int | None = None,
                   planned_end: str | int | None = None, now: float | None = None) -> str | None:
    """Відключення зараз -> «📊 Зазвичай такі відключення …» за історією схожих. None — даних замало."""
    if kind not in OUT_KINDS:
        return None
    now = now or time.time()
    start_ts = start if isinstance(start, int) else _ts(start)
    planned = planned_end if isinstance(planned_end, int) else _ts(planned_end)
    since = int(now - HISTORY_DAYS * 86400)
    rows, where = [], ""
    for scope, value, label in (("street", street, "на цій вулиці"), ("grp", grp, f"у групі {grp}"),
                                ("city", "", "у Дніпрі")):
        if scope != "city" and not value:
            continue
        rows = await _samples(kind, scope, value, since)
        if len(rows) >= MIN_SAMPLES[scope]:
            where = label
            break
    else:
        return None
    n = len(rows)
    delays = [r["end_ts"] - r["planned_end_ts"] for r in rows if r["planned_end_ts"]]
    if planned and len(delays) >= max(3, n // 2):
        delay = statistics.median(delays)
        eta = planned + delay
        if eta < now:  # обіцяний час уже минув — тоді від тривалості
            eta = None
        if abs(delay) < 15 * 60:
            how = "ДТЕК зазвичай вкладається в обіцяний час"
        elif delay > 0:
            how = f"зазвичай дають на ~{_dur(delay)} пізніше, ніж обіцяє ДТЕК"
        else:
            how = f"зазвичай дають на ~{_dur(-delay)} раніше, ніж обіцяє ДТЕК"
        line = f"📊 {how[:1].upper()}{how[1:]}"
        if eta and abs(delay) >= 15 * 60:
            line += f" — ймовірно ≈ <b>{_hm(eta)}</b>"
        return f"{line}\n<i>за {n} схожими випадками {where} за місяць</i>"
    durs = [r["end_ts"] - r["start_ts"] for r in rows]
    med = statistics.median(durs)
    line = f"📊 Зазвичай такі відключення тривають ~{_dur(med)}"
    if start_ts and start_ts + med > now:
        line += f" — ймовірно світло ≈ <b>{_hm(start_ts + med)}</b>"
    return f"{line}\n<i>за {n} схожими випадками {where} за місяць</i>"


# ---------- точність: що казав бот і що бачили датчики ----------

ACC_EVERY = 15 * 60
ACC_MIN_ALIVE = 5  # датчиків у групі, щоб вважати їх правдою
ACC_SURE = 0.85  # частка датчиків в одному стані
ACC_SHOW_MIN = 60  # стільки порівнянь за тиждень, щоб показувати відсоток людям
_acc_last = 0.0


def said_state(verdict_text: str) -> str | None:
    """Перший рядок «⚡ Зараз» -> on | off | None (частково / невідомо — не рахуємо)."""
    head = verdict_text.lstrip()
    if head.startswith("🟢") and "не в усіх" not in head.split("\n")[0]:
        return "on"
    if head.startswith("🔴"):
        return "off"
    return None


def truth_state(s: dict | None) -> str | None:
    """Стан датчиків групи -> on | off | None (мало датчиків чи вони розходяться)."""
    if not s or s.get("weak"):
        return None
    on, off = s.get("on", 0), s.get("off", 0)
    alive = on + off
    if alive < ACC_MIN_ALIVE:
        return None
    if on >= ACC_SURE * alive:
        return "on"
    if off >= ACC_SURE * alive:
        return "off"
    return None


async def accuracy_sample(groups: list[tuple[str, str]], force: bool = False) -> int:
    """Раз на ACC_EVERY: для груп з людьми — вердикт бота проти датчиків. Повертає, скільки записали."""
    global _acc_last
    if not force and time.monotonic() - _acc_last < ACC_EVERY:
        return 0
    _acc_last = time.monotonic()
    import status
    import svitlobot

    now, rows = int(time.time()), []
    for prov, grp in groups:
        truth = truth_state(await svitlobot.group_state(prov, grp))
        if not truth:
            continue
        said = said_state(await status.verdict(grp, prov))
        if said:
            rows.append((now, prov, grp, said, truth))
    for r in rows:
        await db._exec("INSERT INTO accuracy(ts, provider, grp, said, truth) VALUES(?,?,?,?,?)", r)
    await db._exec("DELETE FROM accuracy WHERE ts < ?", (now - 60 * 86400,))
    return len(rows)


async def accuracy(days: int = 7, now: float | None = None) -> dict:
    """{"n": порівнянь, "ok": збігів, "pct": %, "miss_on": казали «є», а не було, "miss_off": навпаки, "worst": [(група, %)]}"""
    since = int((now or time.time()) - days * 86400)
    rows = await db._all("SELECT provider, grp, said, truth FROM accuracy WHERE ts>=?", (since,))
    n = len(rows)
    ok = sum(1 for r in rows if r["said"] == r["truth"])
    by: dict[str, list[int]] = {}
    for r in rows:
        k = r["grp"] if r["provider"] == "dtek" else f"ЦЕК {r['grp']}"
        by.setdefault(k, [0, 0])
        by[k][0] += 1
        by[k][1] += r["said"] == r["truth"]
    worst = sorted(((g, round(100 * o / t)) for g, (t, o) in by.items() if t >= 10), key=lambda x: x[1])[:3]
    return {"n": n, "ok": ok, "pct": round(100 * ok / n) if n else None,
            "miss_on": sum(1 for r in rows if r["said"] == "on" and r["truth"] == "off"),
            "miss_off": sum(1 for r in rows if r["said"] == "off" and r["truth"] == "on"), "worst": worst}


async def accuracy_line() -> str | None:
    """Для людей внизу «Зараз»: «🎯 Точність бота за тиждень: 94% (звірка з датчиками)»."""
    a = await accuracy()
    if a["n"] < ACC_SHOW_MIN:
        return None
    return f"🎯 Точність бота за тиждень: {a['pct']}% <i>(звірка з датчиками Світлобота)</i>"
