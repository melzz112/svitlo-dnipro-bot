"""Підсумок «є світло чи ні» для екрана «Зараз»: графік + екстрені (сайт ДТЕК, канали) + що пишуть люди.

Люди пишуть «дали» один раз і далі мовчать, поки світло є. Тому рахуємо не «за останні 30 хв»,
а все, що написали з початку поточного відключення (перший алерт ланцюжка або початок слоту за графіком),
по одному — останньому — голосу від людини. «Продовжено до 10:18» від ДТЕК не перекреслює «дали»,
які люди написали вже після початку відключення.
"""
import json
import logging
import re
import time
from datetime import datetime, timedelta
from html import escape

import db
import svitlobot
from config import DTEK_POLL_INTERVAL_SEC, SVITLOBOT_OFF_THRESHOLD, SVITLOBOT_ON_THRESHOLD, TZ
from providers import get_schedule
from render import hm, now_h

log = logging.getLogger(__name__)

NO_OUTAGE_WINDOW = 3 * 3600  # якщо офіційно відключення немає — дивимось останні 3 год
MAX_WINDOW = 12 * 3600


def _until_dt(until: str, ts: int) -> datetime | None:
    """'22:25 19.11' або '22:25' (дата = день алерту) -> datetime; None якщо не розібрати."""
    m = re.match(r"(\d{1,2}):(\d{2})(?:\s+(\d{2})\.(\d{2}))?", until or "")
    if not m:
        return None
    base = datetime.fromtimestamp(ts, TZ)
    h, mi = int(m.group(1)), int(m.group(2))
    day = base
    if m.group(3):  # року в тексті немає: на стику років «01.01» 31 грудня — вже наступний рік, «31.12» 1 січня — минулий
        month = int(m.group(4))
        year = base.year + (month < base.month - 6) - (month > base.month + 6)
        day = base.replace(year=year, month=month, day=int(m.group(3)))
    dt = day.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(hours=h, minutes=mi)
    if not m.group(3) and dt < base:  # «до 02:00» уночі — це вже наступна доба
        dt += timedelta(days=1)
    return dt


def _slot_end_at(a: dict, slots) -> datetime | None:
    """Пост написали під час відключення за графіком — кінець цього слоту (тоді й пост уже не про «зараз»)."""
    at = datetime.fromtimestamp(a["ts"], TZ)
    h = at.hour + at.minute / 60
    midnight = at.replace(hour=0, minute=0, second=0, microsecond=0)
    for s in slots or []:
        if s.kind == "off" and s.start <= h < s.end:
            return midnight + timedelta(hours=s.end)
    return None


def _is_active(a: dict, now: datetime, slots=None) -> bool:
    end = _until_dt(a["until"], a["ts"])
    if end is None:
        # «Світла ще немає, відновлення очікується» без часу: 3 год — або до кінця слоту графіка, під час
        # якого це написали (о 9:24 при відключенні 04:00–10:30 — до 10:30, а не до 12:24)
        slot_end = _slot_end_at(a, slots)
        if slot_end is not None:
            return now < slot_end
        return now.timestamp() - a["ts"] < 3 * 3600
    return end > now


async def _outage_chain(grp, provider, now, sch: dict | None = None):
    """Активні аварійні алерти групи: (останній — для причини, час першого — початок відключення).
    Сайт ДТЕК сказав «екстрене закінчилось» — усе, що було до того, вже не діє."""
    slots = (sch or {}).get("today", {}).get(grp)
    active = [a for a in await db.off_alerts(grp, provider) if _is_active(a, now, slots)]
    if ended := await db.last_alert("on", grp, 12 * 60, provider, src="dteksite"):
        active = [a for a in active if a["ts"] > ended["ts"]]
    if not active:
        return None, None
    return active[-1], active[0]["ts"]


def is_emergency_alert(a: dict | None) -> bool:
    return bool(a) and "екстрен" in a["text"].lower()


async def emergency_today(grp: str, provider: str) -> str | None:
    """Що показати замість графіка на сьогодні, поки діють екстрені (у місті або по групі). None — графік діє."""
    now = datetime.now(TZ)
    city = await db.get_emergency(provider)
    alert, _ = await _outage_chain(grp, provider, now)
    alert = alert if is_emergency_alert(alert) else None
    if not city and not alert:
        return None
    lines = [
        "🚨 <b>Зараз діють екстрені відключення</b>",
        "Графік не діє — світло вимикають без графіка, за командами Укренерго.",
    ]
    if alert and await partial_outage(grp, provider, alert, None, now):
        s = await _site_group(grp, now) or {}
        lines += ["", f"🟠 Група <b>{grp}</b>: екстрене лише на частині адрес ({s.get('off')} з {s.get('total')})"]
        if share := await _group_share(grp, now, "🏠 Сайт ДТЕК"):
            lines.append(share)
    elif alert:
        lines += ["", f"🔴 Група <b>{grp}</b> зараз без світла"]
        for icon in ("⏱", "🏠"):  # «з 13:16, орієнтовно до 17:16 20.11», «без світла 3 з 4 адрес»
            if m := re.search(icon + r" ([^\n]*)", alert["text"]):
                lines.append(f"{icon} {m.group(1)}")
    if city and city.get("text"):
        lines += ["", f"<i>{escape(city['text'])}</i>"]
    return "\n".join(lines)


def _label(alert_text: str) -> str:
    m = re.search(r"<b>(.*?)</b>", alert_text)
    return (m.group(1) if m else "відключення").lower()


def _ago(ts: float) -> str:
    m = int(time.time() - ts) // 60
    return f"{m} хв тому" if m < 60 else f"{m // 60} год {m % 60} хв тому"


ON_PARTIAL_MIN = 5  # стільки різних людей «дали», щоб під час офіційного відключення сказати «частково є світло»
OFF_LOCAL_MIN = 3  # стільки «нема» після офіційного кінця, щоб сказати «світла немає» (локальна аварія / затримка)


RECENT_SEC = 30 * 60
FAST_SEC = 5 * 60  # «за 5 хв ≥5 людей пишуть одне й те саме» — перемикаємо вердикт, хоч би що казав офіційний час
FAST_MIN = 5


def _recent_votes(people: dict, now: datetime) -> tuple[int, int]:
    """(«є», «нема») серед тих, хто писав за останні 30 хв (від кожної людини — останній голос)."""
    since = now.timestamp() - RECENT_SEC
    recent = [ev for ev, ts in people.values() if ts >= since]
    return recent.count("on"), len(recent) - recent.count("on")


def _hm_ts(ts: float) -> str:
    return datetime.fromtimestamp(ts, TZ).strftime("%H:%M")


async def official_outage(grp: str, provider: str, sch: dict | None = None, now: datetime | None = None):
    """Офіційно зараз відключення? -> (алерт з каналів/сайту ДТЕК або None, поточний слот графіка або None,
    час початку відключення, «до HH:MM» текстом). Під час екстрених у місті графік не діє — слот не враховуємо."""
    now = now or datetime.now(TZ)
    sch = sch if sch is not None else await get_schedule(provider=provider)
    city_em = await db.get_emergency(provider)
    t = now_h()
    slot = None if city_em else next(
        (s for s in sch.get("today", {}).get(grp, []) if s.kind == "off" and s.start <= t < s.end), None
    )
    # під час екстрених у місті графік не діє — пост каналу не прив'язуємо до слоту
    alert, alert_start = await _outage_chain(grp, provider, now, None if city_em else sch)
    starts = []
    if alert_start:
        starts.append(alert_start)
    if slot:
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
        starts.append((midnight + timedelta(hours=slot.start)).timestamp())
    if alert and alert["until"]:
        until = _short_until(alert["until"], now)
    elif slot:
        until = hm(slot.end)
    else:
        until = None
    return alert, slot, (min(starts) if starts else None), until


async def sensors_say_on(grp: str, provider: str) -> bool:
    """Свіжий стан датчиків Світлобота групи — «є світло» (у більшості точок)."""
    s = await svitlobot.group_state(provider, grp) or {}
    return s.get("state") == svitlobot.ON and not s.get("weak")  # 1–2 датчики — лише для показу


SENSORS_TRUST_MIN = 3  # стільки живих датчиків у групі, щоб статус групи визначали вони


async def sensors_view(grp: str, provider: str) -> str | None:
    """Що бачать датчики в будинках групи: "on" (≥ 65% зі світлом), "off" (≤ 35%), "mixed" (між ними);
    None — датчиків менше SENSORS_TRUST_MIN чи даних немає. Датчики — факт, тож важать більше за графік і чати."""
    s = await svitlobot.group_state(provider, grp) or {}
    on, off = s.get("on", 0), s.get("off", 0)
    if on + off < SENSORS_TRUST_MIN:
        return None
    share = on / (on + off)
    if share >= SVITLOBOT_ON_THRESHOLD:
        return "on"
    if share <= SVITLOBOT_OFF_THRESHOLD:
        return "off"
    return "mixed"


PARTIAL_SHARE = 2 / 3  # без світла менше 2/3 перевірених адрес групи — «частина групи», а не вся група


async def partial_outage(grp: str, provider: str, alert: dict | None, slot, now: datetime | None = None) -> bool:
    """Офіційне відключення — лише на частині адрес групи (сайт ДТЕК: екстрене у 222 з 575), а не на всій:
    тоді його «до 00:00» — не час для всієї групи. За графіком чи з каналу (про всю групу) — False."""
    if provider != "dtek" or slot or (alert and alert.get("src") != "dteksite"):
        return False
    s = await _site_group(grp, now or datetime.now(TZ))
    return bool(s and s.get("off") and s["off"] < PARTIAL_SHARE * s.get("total", 0))


OWN_REPORT_SEC = 3600  # відповідь самої людини «є / нема світла» — найточніше, але недовго


async def _own_answer(user: dict, grp: str, provider: str) -> str | None:
    """«Є / нема», яке людина відмітила сама, — поки після цього в будинку чи групі нічого не змінилось."""
    own = await db.own_report(user["id"], OWN_REPORT_SEC)
    if not own:
        return None
    log_ = json.loads(await db.kv_get(f"house_log:{user['id']}") or "[]")
    changed = [t for t in (log_[-1] if log_ else []) if t]
    if own[0] == "off" and (on := json.loads(await db.kv_get(f"onsent:{provider}:{grp}") or "null")):
        changed.append(on.get("ts", 0))
    return None if max(changed, default=0) > own[1] else own[0]


async def dark_now(user: dict, grp: str, sch: dict) -> tuple[bool, float | None]:
    """У людини вже темно? -> (так/ні, обіцяний кінець або None). Від найточнішого: що сказала сама людина, відкрите
    відключення будинку, датчик-близнюк, сайт ДТЕК про будинок, далі група — датчики й офіційна аварія."""
    import dtek_site
    import twins

    now, provider = datetime.now(TZ), user.get("provider") or "dtek"
    ts = now.timestamp()
    rec = json.loads(await db.kv_get(f"house:{user['id']}") or "null")
    end = dtek_site.dt_ts((rec or {}).get("end") or "")
    if own := await _own_answer(user, grp, provider):
        return own == "off", end
    if rec:
        return True, end
    if user.get("street") and user.get("house"):
        link = await twins.best_link(user["street"], user["house"])
        if twin := (await twins.alive_sensors(ts)).get(link["channel"]) if link else None:
            return twin["status"] == "off", None
        seen = await house_seen(user) if provider == "dtek" else None
        if seen and seen.get("kind") and ts - seen.get("ts", 0) <= FRESH_SEC:
            end = dtek_site.dt_ts(seen.get("end") or "")
            if not end or end > ts:
                return True, end
    view = await sensors_view(grp, provider)
    if view:
        return view == "off", None
    alert, slot, _, _ = await official_outage(grp, provider, sch, now)
    if alert and not await partial_outage(grp, provider, alert, slot, now):
        until = _until_dt(alert["until"], alert["ts"])
        return True, until.timestamp() if until else None
    return False, None


async def _recent_end(grp: str, provider: str, sch: dict, now: datetime) -> float | None:
    """Коли (за останні 3 год) офіційно скінчилось відключення групи: «до …» аварії минуло, сайт ДТЕК написав
    «екстрене закінчилось» або скінчився слот графіка. None — офіційних відключень останнім часом не було."""
    ends = []
    for a in await db.off_alerts(grp, provider):
        if (end := _until_dt(a["until"], a["ts"])) and end <= now:
            ends.append(end.timestamp())
    if ended := await db.last_alert("on", grp, 12 * 60, provider, src="dteksite"):
        ends.append(ended["ts"])
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    for s in sch.get("today", {}).get(grp, []) or []:
        if s.kind == "off" and s.end <= now_h():
            ends.append((midnight + timedelta(hours=s.end)).timestamp())
    ends = [e for e in ends if e >= now.timestamp() - NO_OUTAGE_WINDOW]
    return max(ends) if ends else None


async def verdict(grp: str, provider: str, brief: bool = False) -> str:
    """brief — для «Зараз» під блоком будинку: один рядок статусу групи + головні факти, без пояснень.
    Офіційний час — головний: поки офіційно відключення, «світло є» не пишемо, навіть якщо кілька людей
    написали «дали» (вмикають поступово). Люди лише уточнюють: багато «дали» -> «частково», після офіційного
    кінця «нема» -> «не всі зі світлом»."""
    now = datetime.now(TZ)
    sch = await get_schedule(provider=provider)
    city_em = await db.get_emergency(provider)  # у місті діють екстрені — графік не діє
    t = now_h()
    alert, slot, start, until = await official_outage(grp, provider, sch, now)
    channel_until = until
    # сайт ДТЕК (адреси групи з екстреним) — головне офіційне джерело; канали лише доповнюють
    site = await _site_group(grp, now) if provider == "dtek" else None
    if site and site.get("off") and (site_until := _site_until(site, now)):
        until = site_until
    today_slots = sch.get("today", {}).get(grp)
    note = None
    # датчики Світлобота в будинках групи — факт: коли їх досить, статус групи визначають вони
    sensors_on = await sensors_say_on(grp, provider)
    sv = await sensors_view(grp, provider)

    if alert or slot:
        # 1) офіційно зараз відключення — голоси з його початку (від кожної людини — останній)
        since_ts = max(start, now.timestamp() - MAX_WINDOW)
        people = await db.crowd_people(grp, provider, since_ts)
        n_on = sum(1 for ev, _ in people.values() if ev == "on")
        n_off = len(people) - n_on
        # свіжі голоси (30 хв) важать більше: «нема» о 3 ночі від людини, яка потім мовчить, не перекриває
        # хвилю «дали» зараз
        r_on, r_off = _recent_votes(people, now)
        till = f" до <b>{until}</b>" if until else ""
        if sv == "on" and slot and not alert:
            # за графіком групи — відключення, а датчики в будинках групи бачать світло: ДТЕК тепер має
            # індивідуальні графіки за адресами, груповий може не збігатися з реальністю
            head, sub = "🟢 <b>Світло є</b>", "датчики бачать світло — графік групи зараз не діє"
        elif await partial_outage(grp, provider, alert, slot, now):
            # сайт ДТЕК: екстрене лише на частині адрес групи (222 з 575) — це не «у групи світла немає»
            if sensors_on or n_on > n_off or r_on > r_off:
                head = "🟢 <b>Світло є, але не в усіх</b>"
            else:
                head = "🟠 <b>Частина групи без світла</b>"
            sub = "екстрене лише на частині адрес групи" + (" · датчики бачать світло" if sensors_on else "")
        elif sv == "on":
            head, sub = "🟡 <b>Частково є світло</b>", "датчики бачать світло в більшості будинків групи"
        elif sv == "mixed":
            head, sub = "🟡 <b>Частково є світло</b>", "датчики: світло лише в частині будинків групи"
        elif sv != "off" and ((n_on >= ON_PARTIAL_MIN and n_on >= 2 * n_off)
                              or (r_on >= ON_PARTIAL_MIN and r_on >= 2 * r_off)):
            head, sub = "🟡 <b>Частково є світло</b>", "люди масово пишуть «дали» — почали вмикати, але не всім"
        elif sv != "off" and ((n_on >= 1 and n_on >= n_off) or (r_on >= 2 and r_on > r_off)):
            head, sub = "🔴 <b>Світла немає</b>", "дехто пише, що дали — можливо, почали вмикати"
        else:
            reason = _label(alert["text"]) if alert else "за графіком"
            confirm = " · датчики підтверджують" if sv == "off" else " · люди підтверджують" if n_off >= 2 else ""
            head, sub = "🔴 <b>Світла немає</b>", reason + confirm
    else:
        # 2) офіційно відключення немає — «нема» рахуємо лише після офіційного кінця (раніші — про саме відключення)
        end_ts = await _recent_end(grp, provider, sch, now)
        since_ts = end_ts or now.timestamp() - NO_OUTAGE_WINDOW
        people = await db.crowd_people(grp, provider, since_ts)
        n_on = sum(1 for ev, _ in people.values() if ev == "on")
        n_off = len(people) - n_on
        r_on, r_off = _recent_votes(people, now)
        till = ""
        chats_off = (city_em and n_off >= 2 and n_off > n_on) or (n_off >= OFF_LOCAL_MIN and n_off > n_on)
        if sv == "off":
            head, sub = "🔴 <b>Світла немає</b>", ("екстрені відключення · датчики підтверджують" if city_em else
                                                  "датчики бачать відключення, хоча офіційно його немає — можливо, аварія")
        elif sv == "mixed":
            head, sub = "🟠 <b>Частина групи без світла</b>", "датчики: світла немає в частині будинків групи"
        elif chats_off and sensors_on:
            # кілька людей пишуть «нема», а датчики в будинках групи бачать світло — це частина групи, не вся
            head, sub = "🟠 <b>Частина групи без світла</b>", "люди пишуть «нема», але датчики бачать світло в більшості"
        elif city_em and n_off >= 2 and n_off > n_on:  # під час екстрених «нема» майже напевно правда
            head, sub = "🔴 <b>Світла немає</b>", "екстрені відключення · люди підтверджують"
        elif n_off >= OFF_LOCAL_MIN and n_off > n_on:
            head, sub = "🔴 <b>Світла немає</b>", "люди пишуть, хоча офіційно відключення немає — можливо, локальна аварія"
        elif sv == "on":
            head, sub = "🟢 <b>Світло є</b>", ("датчики бачать світло · у місті екстрені — можуть вимкнути"
                                              if city_em else "датчики бачать світло")
        elif city_em:
            head, sub = "🟠 <b>Екстрені відключення</b>", "графік зараз не діє — світло можуть вимкнути будь-якої миті"
        elif end_ts:
            head, sub = "🟢 <b>Світло є</b>", f"відключення скінчилось о {_hm_ts(end_ts)}"
        elif today_slots is None and not people:
            head, sub = "❔ <b>Невідомо</b>", "графіка немає, люди не пишуть"
        elif today_slots is None and n_on >= 2:
            head, sub = "🟢 <b>Світло є</b>", "люди пишуть, що дали"
        else:
            head, sub = "🟢 <b>Світло має бути</b>", "за графіком зараз без відключень"
        if n_off and not head.startswith("🔴"):
            note = f"⚠️ Не всі зі світлом — {n_off} {'пише' if n_off == 1 else 'пишуть'}, що досі нема"

    # 3) хвиля за 5 хв перекриває офіційний час: ≥5 людей і вдвічі більше, ніж протилежних
    fast = await db.crowd_people(grp, provider, now.timestamp() - FAST_SEC)
    f_on = sum(1 for ev, _ in fast.values() if ev == "on")
    f_off = len(fast) - f_on
    official = bool(alert or slot)
    if f_on >= FAST_MIN and f_on >= 2 * f_off and not head.startswith("🟢"):
        head = "🟡 <b>Є світло, але не в усіх</b>"
        sub = f"за 5 хв {f_on} людей пишуть «дали»"
        if official:  # час із сайту ДТЕК — це кінець для частини адрес, а не для всієї групи
            sub += (" · офіційно — відключення лише на частині адрес групи"
                    if await partial_outage(grp, provider, alert, slot, now) else f" · офіційно — відключення{till}")
        note = None
    elif f_off >= FAST_MIN and f_off >= 2 * f_on and not head.startswith("🔴"):
        head = "🟠 <b>Світла немає, але не в усіх</b>"
        sub = f"за 5 хв {f_off} людей пишуть «нема»" + ("" if official else " · офіційно відключення немає")
        note = None

    lines = [f"<b>Група {grp}</b> · {head}"] if brief else [head, f"<i>{sub}</i>", ""]
    # 3) факти — по рядку на джерело, коротко: датчики, сайт ДТЕК / канали, люди, графік
    if sensors := svitlobot.status_line(await svitlobot.group_state(provider, grp)):
        lines.append(sensors)  # фактичний стан за датчиками в будинках групи
    prefix = share_prefix(await _site_group(grp, now) if provider == "dtek" else None)
    if share := await _group_share(grp, now, prefix, streets=not brief) if provider == "dtek" else None:
        lines.append(share)  # екстрене хоч на кількох адресах групи — пуш усім не шлемо, але показуємо завжди
        if alert and alert.get("src") != "dteksite":
            ch_till = f" до {channel_until}" if channel_until else ""
            lines.append(f"📢 Канали: {_label(alert['text'])}{ch_till}")
    elif alert:
        src = "🚨 Сайт ДТЕК" if alert.get("src") == "dteksite" else "📢 Канали"
        lines.append(f"{src}: {_label(alert['text'])}{till}")
    if not share and not alert:  # те саме відключення вже описане рядком вище — не дублюємо
        for inc in (await db.active_incidents(provider, grp, int(now.timestamp())))[:2]:
            lines.append(incident_line(inc, now))  # аварія з часом ремонту на адресах групи (сайт ДТЕК / канали)
    if n_on or n_off:
        # з якого часу рахуємо (від кожної людини — останнє) + свіжі за 30 хв
        line = f"👥 Люди з {_hm_ts(since_ts)}: 💡 {n_on} · 🕯 {n_off}"
        if (r_on, r_off) != (n_on, n_off) and (r_on or r_off):
            line += f"  <i>(30 хв: 💡 {r_on} · 🕯 {r_off})</i>"
        lines.append(line)
    if city_em and "кстрені" not in head + sub:  # у заголовку вже сказано про екстрені — не повторюємо
        lines.append("🚨 У Дніпрі екстрені — графік не діє")
    if not city_em and not is_emergency_alert(alert) and (sched_line := _schedule_line(today_slots, slot, t)) \
            and not (brief and "більше без" in sched_line):  # коротко — лише коли графік щось обіцяє
        lines.append(sched_line)
        if slot and sv != "on" and (fact := await _honest_line(provider, grp, sch)):
            lines.append(fact)
    return "\n".join(lines).rstrip()


# підсумок по групі (оновлюється щохвилини обходом і кожною перевіркою) свіжий весь інтервал опитування + 10 хв
FRESH_SEC = max(DTEK_POLL_INTERVAL_SEC or 15 * 60, 10 * 60) + 10 * 60
ASK_SEC = 5 * 60  # людина відкрила «Зараз», а її будинок перевіряли давніше — показуємо, що є, і перевіряємо ще раз


async def _site_probe() -> dict | None:
    return json.loads(await db.kv_get("site_probe") or "null")


async def _site_group(grp: str, now: datetime) -> dict | None:
    """Свіжий (≤15 хв) підсумок перевірки адрес групи на сайті ДТЕК: {"total", "off", "end", "streets"}."""
    s = json.loads(await db.kv_get(f"site_grp:{grp}") or "null")
    if not s or now.timestamp() - s.get("ts", 0) > FRESH_SEC:
        return None
    return s


def share_prefix(s: dict | None) -> str:
    """Що саме на адресах групи — замість безликого «Сайт ДТЕК»: здебільшого екстрене чи аварії/ремонти."""
    s = s or {}
    em = s.get("off", 0)
    out = s.get("out", em)  # старий підсумок без «out» — лише екстрене
    return "🚨 Екстрені" if out and em * 2 >= out else "🚧 Аварії"


def _site_until(s: dict, now: datetime) -> str | None:
    end = re.match(r"(\d{1,2}:\d{2})(?:\s+(\d{2}\.\d{2}))?", s.get("end") or "")
    return _short_until(" ".join(x for x in end.groups() if x), now) if end else None


async def _group_share(grp: str, now: datetime, prefix: str = "🏠 Сайт ДТЕК", streets: bool = True) -> str | None:
    """«🚨 Сайт ДТЕК: 153 з 7789 адрес до 19:30 · вул. Всесвіту (38), вул. Мандриківська (30) та ще 10 вулиць».
    Рахує всі відомі адреси групи (обхід міста + вулиці підписників): екстрені й аварії."""
    s = await _site_group(grp, now)
    n = (s or {}).get("out", (s or {}).get("off"))
    if not s or not n:
        return None
    until = f" до <b>{u}</b>" if (u := _site_until(s, now)) else ""
    by = s.get("by_street") or [[x, 0] for x in s.get("streets") or []]
    top = [f"{escape(st)} ({k})" if k else escape(st) for st, k in by[:3]]
    rest = max(s.get("n_streets", len(by)) - len(top), 0)
    where = (" · " + ", ".join(top) + (f" та ще {rest} {_streets_word(rest)}" if rest else "")) if top and streets else ""
    return f"{prefix}: {n} з {s['total']} адрес{until}{where}"


def _streets_word(n: int) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return "вулиця"
    return "вулиці" if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else "вулиць"


async def _honest_line(provider: str, grp: str, sch: dict) -> str | None:
    import honest

    try:
        return await honest.line(provider, grp, sch)
    except Exception:  # статистика — не привід зламати «Зараз»
        log.exception("чесний графік")
        return None


async def house_seen(user: dict) -> dict | None:
    """Найсвіжіше, що сайт ДТЕК казав про будинок людини: {"kind", "reason", "start", "end", "ts"} або None."""
    import dtek_site

    seen = json.loads(await db.kv_get(f"house_seen:{user['id']}") or "null")
    if (row := await dtek_site.site_house(user["street"], user["house"])) and not row[0].cek \
            and row[1] > (seen or {}).get("ts", 0):
        h, ts = row  # обхід міста бачив будинок пізніше за перевірку підписників
        seen = {"kind": h.kind, "reason": dtek_site.reason(h) if h.kind else "", "start": h.start, "end": h.end, "ts": ts}
    return seen


async def check_due(user: dict) -> bool:
    """Людина дивиться на свій будинок, а сайт про нього питали давно (чи ніколи) — час перевірити позапланово."""
    import dtek_site

    if not user.get("street") or not user.get("house") or (user.get("provider") or "dtek") != "dtek":
        return False
    seen = await house_seen(user) or {}
    return bool(DTEK_POLL_INTERVAL_SEC) and time.time() - seen.get("ts", 0) > ASK_SEC and not await dtek_site.site_blocked()


async def house_block(user: dict, ask: bool = False) -> str | None:
    """Перший блок «Зараз» для того, хто вказав адресу: що сайт ДТЕК каже саме про його будинок.
    Беремо найсвіжіше: перевірку вулиць підписників чи обхід міста. ask — людина сама відкрила «Зараз»:
    якщо даним понад 5 хв, просимо позапланову перевірку її вулиці (відповідь покаже live.watch у handlers.now)."""
    import dtek_site

    if not user.get("street") or not user.get("house") or (user.get("provider") or "dtek") != "dtek":
        return None
    seen = await house_seen(user)
    addr = f"{escape(user['street'])}, {escape(user['house'])}"
    now = datetime.now(TZ)
    if asked := ask and await check_due(user):
        dtek_site.poll_soon(user["street"])
    if not seen or now.timestamp() - seen.get("ts", 0) > FRESH_SEC:
        probe = await _site_probe()
        if probe and not probe.get("ok"):  # остання перевірка справді впала
            return f"🏠 <b>{addr}</b>\n⚠️ Сайт ДТЕК зараз не відповідає — дивись нижче за групою"
        planned = int(await db.kv_get("site_next_ts") or 0)
        if not planned and probe and DTEK_POLL_INTERVAL_SEC:
            planned = probe["ts"] + DTEK_POLL_INTERVAL_SEC
        left = planned - now.timestamp()
        if asked:
            when = "перевіряю просто зараз, екран оновиться сам"
        elif planned and left <= 90:
            when = "перевіряю просто зараз — онови за хвилину"
        elif planned:
            when = f"наступна перевірка ≈ {datetime.fromtimestamp(planned, TZ):%H:%M}"
        else:
            when = "перевірю найближчим часом"
        if seen and seen.get("ts"):  # перевіряли, але давно — кажемо коли, а не «ще не перевіряв»
            last = datetime.fromtimestamp(seen["ts"], TZ)
            ago = f"{last:%H:%M}" if last.date() == now.date() else f"{last:%H:%M %d.%m}"
            return f"🏠 <b>{addr}</b>\n⏳ Востаннє перевіряв на сайті ДТЕК о {ago} — {when}"
        return f"🏠 <b>{addr}</b>\n⏳ Ще не перевіряв на сайті ДТЕК — {when}"
    ago = int(now.timestamp() - seen["ts"]) // 60
    renew = ", оновлюю — екран зміниться сам" if asked else ""
    checked = f" <i>· {f'{ago} хв тому' if ago else 'щойно'}{renew}</i>"
    hours = await _outage_hours(user["id"], now)
    end = re.match(r"(\d{1,2}:\d{2})(?:\s+(\d{2}\.\d{2}))?", seen.get("end") or "")
    until = f" до <b>{_short_until(' '.join(x for x in end.groups() if x), now)}</b>" if end else ""
    if seen.get("kind") == "schedule":  # ДТЕК перейшов на індивідуальні графіки — час саме для будинку
        state = f"🔴 За графіком{until}"
    elif seen.get("kind"):
        reason = seen.get("reason") or "відключення"
        state = f"🔴 {reason[:1].upper()}{reason[1:]}{until}"
        if fc := await _forecast(seen, user):
            state += f"\n{fc}"
    else:  # лише про сам будинок: що діється по групі — один раз, нижче
        state = "✅ Відключень немає"
    return f"🏠 <b>{addr}</b>{checked}\n{state}{hours}"


async def _forecast(seen: dict, user: dict) -> str | None:
    import insights

    try:
        fc = await insights.forecast(seen.get("kind"), user.get("street") or "", user.get("grp") or "",
                                     seen.get("start"), seen.get("end"))
    except Exception:  # прогноз — не привід зламати «Зараз»
        log.exception("прогноз")
        return None
    # коротко: без «за N схожими випадками…»; «вкладається в обіцяний час» нічого не додає до «до 23:13»
    line = (fc or "").split("\n")[0]
    return None if not line or "вкладається" in line else line


def _dur(sec: int) -> str:
    h, m = sec // 3600, sec % 3600 // 60
    return (f"{h} год {m} хв" if m else f"{h} год") if h else f"{m} хв"


async def _outage_hours(uid: int, now: datetime) -> str:
    """«⏳ Без світла: сьогодні 5 год 20 хв · за 7 днів 18 год» — за перевірками сайту ДТЕК."""
    from dtek_site import outage_seconds

    log_ = json.loads(await db.kv_get(f"house_log:{uid}") or "[]")
    if not log_:
        return ""
    ts = now.timestamp()
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    today, week = outage_seconds(log_, midnight, ts), outage_seconds(log_, ts - 7 * 86400, ts)
    if not week:
        return ""
    wk = f"{week // 3600} год" if week >= 10 * 3600 else _dur(week)  # «47 год», а не «47 год 52 хв»
    return f"\n⏳ Без світла: сьогодні {_dur(today) if today else '—'} · за тиждень {wk}"


def incident_until(inc: dict, now: datetime) -> str:
    return _short_until(datetime.fromtimestamp(inc["end_time"], TZ).strftime("%H:%M %d.%m"), now)


def incident_line(inc: dict, now: datetime) -> str:
    """«🚧 Аварія: аварійні ремонтні роботи до 18:00 · вул. Березинська»."""
    where = f" · {escape(inc['street_name'])}" if inc.get("street_name") else ""
    return f"🚧 Аварія: {escape(inc['reason'])} до <b>{incident_until(inc, now)}</b>{where}"


def _short_until(until: str, now: datetime) -> str:
    """«10:18 20.11» -> «10:18» сьогодні, «02:06 (завтра)» — наступного дня."""
    hm_, _, dm = until.partition(" ")
    if not dm or dm == now.strftime("%d.%m"):
        return hm_
    if dm == (now + timedelta(days=1)).strftime("%d.%m"):
        return f"{hm_} (завтра)"
    return until


def _schedule_line(slots, current, t: float) -> str | None:
    if slots is None:
        return None
    if current:
        return f"📅 Графік: відключення до <b>{hm(current.end)}</b>"
    nxt = min((s for s in slots if s.kind == "off" and s.start > t), key=lambda s: s.start, default=None)
    if not nxt:
        return "📅 Графік: сьогодні більше без відключень"
    left = nxt.start - t
    wait = f"{int(left)} год {round(left % 1 * 60)} хв" if left >= 1 else f"{round(left * 60)} хв"
    return f"📅 Графік: далі <b>{hm(nxt.start)}–{hm(nxt.end)}</b> (через {wait})"
