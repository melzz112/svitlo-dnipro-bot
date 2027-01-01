"""Фонові сповіщення: перед відключенням, при зміні графіка, аварії з каналів, «люди пишуть»."""
import asyncio
import json
import logging
import time
from datetime import datetime, timedelta
from html import escape

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.types import BufferedInputFile

import card
import db
import directory_refresh
import health
import dtek_http
import dtek_site
import keyboards as kb
import outlook
import providers
import status
import svitlobot
import sweep
from config import (CITY, CROWD_MIN, DIGEST_HOUR, EVENING_HOUR, QUIET_FROM, QUIET_TO, DTEK_POLL_FAST_SEC, DTEK_POLL_INTERVAL_SEC, DTEK_STREETS, SOURCE, SVITLOBOT_ENABLED,
                    SVITLOBOT_BACKOFF_SEC, TZ)
from providers import get_schedule
from render import Pic, caption_fits, day_text, hm, now_h, now_status, schedule_pic

log = logging.getLogger(__name__)


def _slots_str(slots) -> str:
    """«06:00–10:00, 16:30–20:30» — і для порівняння, і для «було/стало»."""
    parts = [f"{'~' if s.kind == 'maybe' else ''}{hm(s.start)}–{hm(s.end)}" for s in sorted(slots or [], key=lambda s: s.start)]
    return ", ".join(parts) or "без відключень"


def _pkey(provider: str, name: str) -> str:
    """Ключі kv: у ДТЕК — старі (без префікса), щоб після деплою не було хибних «оновився»."""
    return name if provider == "dtek" else f"{provider}_{name}"


def _prov(user: dict) -> str:
    return user.get("provider") or "dtek"


def _matches(alert_provider: str, user: dict) -> bool:
    return alert_provider == "*" or alert_provider == _prov(user)


def _quiet_hour(hour: int) -> bool:
    return (hour >= QUIET_FROM or hour < QUIET_TO) if QUIET_FROM > QUIET_TO else QUIET_FROM <= hour < QUIET_TO


async def in_quiet(uid: int) -> bool:
    """Людина ввімкнула тихі години і зараз ніч (київський час)."""
    u = await db.get_user(uid) or {}
    return bool(u.get("quiet")) and _quiet_hour(datetime.now(TZ).hour)


EVENING_END = 23  # пізніше про завтра вже не пишемо
RATE_MAX, RATE_WINDOW = 6, 3600  # групових пушів на людину за годину; решту згортаємо в одне «ще N»
_rate: dict[int, list[float]] = {}
_skipped: dict[int, int] = {}


MUTE_TOPICS = ("sched", "warn", "evening", "group", "house", "poll")  # графік, нагадування, завтра, група, мій будинок, опитування близнюків
MUTE_DIRS = ("off", "on")  # вимкнули / дали


def muted(user: dict | None, cat: tuple[str, str | None] | None) -> bool:
    """Людина вимкнула цей вид сповіщень (⚙️ → 🎛 Які сповіщення). cat = (про що, вимкнули|дали|None)."""
    if not cat or not user:
        return False
    mute = set(filter(None, (user.get("mute") or "").split(",")))
    topic, direction = cat
    return topic in mute or (direction in mute)


async def _send(bot: Bot, uid: int, text: str, urgent: bool = False, photo: Pic | None = None,
                cat: tuple[str, str | None] | None = None, reply_to: int | None = None, markup=None,
                grp: str | None = None, head: bool = True):
    """uid — людина або її додаткова адреса (id < 0): пишемо людині, а першим рядком — про яку адресу мова (якщо їх
    кілька; head=False — пуш не про адресу). grp — пуш про групу: в рядку всі адреси людини в ній.
    urgent — аварія в самому будинку людини (і відповідь на її ж дію): іде й у тихі години і без ліміту.
    photo — картинка графіка: текст іде підписом до неї (якщо влазить у ліміт підпису).
    cat — вид сповіщення (див. muted): вимкнене людиною не шлемо. -> надіслане повідомлення або None."""
    u = await db.get_user(uid)
    if not u:
        return None  # адресу щойно видалили
    if cat and muted(u, cat):
        await db.bump("mute_skip")
        return None
    if not urgent and await in_quiet(uid):
        await db.bump("quiet_skip")
        return None
    header = await db.place_header(u, grp, text) if head else ""
    menu = kb.main_menu(uid if header else None)
    uid = u["uid"]
    text = header + text
    if not urgent:
        now = time.time()
        recent = [t for t in _rate.get(uid, []) if now - t < RATE_WINDOW]
        if len(recent) >= RATE_MAX:
            _rate[uid] = recent
            _skipped[uid] = _skipped.get(uid, 0) + 1
            await db.bump("rate_skip")
            return None
        _rate[uid] = recent + [now]
        if n := _skipped.pop(uid, 0):
            text += (f"\n\nℹ️ Ще {n} {'оновлення' if n < 5 else 'оновлень'} за останню годину не надсилав, "
                     "щоб не спамити, — актуальне завжди в «⚡ Зараз».")
    reply = {"reply_to_message_id": reply_to} if reply_to else {}
    try:
        if photo and caption_fits(text):
            msg = await bot.send_photo(uid, photo.file_id or BufferedInputFile(photo.png, "grafik.png"),
                                       caption=text, reply_markup=markup or menu)
            if not photo.file_id and msg.photo:  # далі тим самим людям — уже завантажене фото, без повторної заливки
                photo.file_id = msg.photo[-1].file_id
        else:
            try:
                msg = await bot.send_message(uid, photo.fallback(text) if photo else text,
                                             reply_markup=markup or menu, **reply)
            except TelegramBadRequest:
                if not reply:
                    raise
                msg = await bot.send_message(uid, text, reply_markup=markup or menu)  # те повідомлення видалили
        await db.bump("push")
        return msg
    except TelegramForbiddenError:
        await db.set_user(uid, blocked=1)  # не notify_on: то вибір людини, а блокування зніме /start
        await db.bump("blocked")
    except Exception as e:
        log.warning("send %s failed: %r", uid, e)
        await db.bump("push_fail")
    return None


async def _edit(bot: Bot, uid: int, message_id: int, text: str, markup=None, grp: str | None = None) -> bool:
    """Оновити вже надіслане сповіщення (тихо, без нового звуку). False — не вийшло (старе / видалене)."""
    u = await db.get_user(uid)
    if not u:
        return False
    header = await db.place_header(u, grp, text)
    try:
        await bot.edit_message_text(header + text, chat_id=u["uid"], message_id=message_id,
                                    reply_markup=markup or kb.main_menu(uid if header else None))
        await db.bump("push_edit")
        return True
    except TelegramBadRequest as e:
        return "not modified" in str(e)
    except TelegramForbiddenError:
        return False
    except Exception as e:
        log.warning("edit %s failed: %r", uid, e)
        return False


async def _send_or_edit(bot: Bot, uid: int, key: str, text: str, *, cat, urgent: bool = False,
                        max_age: int = 12 * 3600, markup=None, grp: str | None = None) -> None:
    """Одне повідомлення на одну подію: є свіже надіслане під key — редагуємо його (без звуку), інакше нове."""
    prev = json.loads(await db.kv_get(key) or "null")
    if prev and time.time() - prev.get("ts", 0) < max_age and not muted(await db.get_user(uid), cat):
        if await _edit(bot, uid, prev["id"], text, markup, grp):
            await db.kv_set(key, json.dumps({**prev, "text": text}, ensure_ascii=False))
            return
    msg = await _send(bot, uid, text, urgent=urgent, cat=cat, markup=markup, grp=grp)
    if isinstance(mid := getattr(msg, "message_id", None), int):
        await db.kv_set(key, json.dumps({"id": mid, "ts": int(time.time()), "text": text}, ensure_ascii=False))


def _warn_slots(days: dict, grp: str, dates: dict) -> list[tuple[float, float, str]]:
    """Відключення, про які варто попередити: [(початок, кінець, ключ дня й початку)], години від сьогоднішньої півночі
    (завтрашні — 24+). Що триває через північ — одне відключення. Сьогоднішнє з 00:00 пропускаємо: про нього
    сказали ввечері, або воно тягнеться з учора."""
    out: list[tuple[float, float, str]] = []
    for day, shift in (("today", 0), ("tomorrow", 24)):
        slots = days[day].groups.get(grp, []) if day in days else []
        for s in sorted((s for s in slots if s.kind == "off"), key=lambda s: s.start):
            a, b = s.start + shift, s.end + shift
            if out and a <= out[-1][1]:
                out[-1] = (out[-1][0], max(b, out[-1][1]), out[-1][2])
            else:
                out.append((a, b, f"{dates[day]}|{s.start}"))
    return [x for x in out if x[0] > 0]


def _clock(h: float) -> str:
    return hm(h if h <= 24 else h - 24)


async def _warn_text(u: dict, g: str, days: dict, start: float, end: float, left: int, who: str, emergency: bool) -> str:
    """Попередження перед відключенням; якщо в людини вже темно — не «скоро вимкнуть», а до скільки ще темно."""
    sch = {day: d.groups for day, d in days.items()}
    try:
        dark, until = await status.dark_now(u, g, sch)
    except Exception:  # не з'ясували — звичайне попередження
        log.exception("чи темно в %s", u["id"])
        dark, until = False, None
    if not dark:
        return f"🔔 Через {left} хв вимкнуть світло{who} ({hm(start % 24)}–{_clock(end)}). Заряджай павербанк!"
    midnight = datetime.now(TZ).replace(hour=0, minute=0, second=0, microsecond=0)
    slot_end = midnight + timedelta(hours=end)
    later = datetime.fromtimestamp(until, TZ) if until and until > slot_end.timestamp() else None
    # до півночі, а графіка на завтра ще немає — може тягтися й далі
    approx = "щонайменше" if not later and end == 24 and g not in sch.get("tomorrow", {}) else "приблизно"
    text = (f"🕯 Світла в тебе вже немає, а о {hm(start % 24)} починається відключення за графіком{who}. "
            f"Темно буде {approx} до <b>{later or slot_end:%H:%M}</b>.")
    if emergency:
        text += "\n🚨 Діють екстрені, тож може бути й довше."
    return text


DONATE_GAP = 14 * 86400  # кнопку банки під пушем людина бачить не частіше
DONATE_NEW = 7 * 86400  # і не в перший тиждень знайомства


async def donate_due(u: dict) -> bool:
    """Чи доречна «☕ Підтримати розробника» під цим пушем: лише спокійні (вечірній, ранковий), зрідка,
    і не тоді, коли в людини темно чи в місті екстрені. Показали — donate_shown."""
    now, uid = time.time(), u["uid"]
    if now - (u.get("created") or 0) < DONATE_NEW or now - int(await db.kv_get(f"donate:{uid}") or 0) < DONATE_GAP:
        return False
    for x in await db.places(uid):
        if await db.get_emergency(_prov(x)) or await db.kv_get(f"house:{x['id']}") or await card.known_dark(x["id"]):
            return False
    return True


async def donate_shown(uid: int):
    await db.kv_set(f"donate:{uid}", str(int(time.time())))


async def _evening(bot: Bot, mine: list[dict], days: dict, dates: dict, emergency: bool, t: float):
    """🌙 «Завтра двома словами» — раз на вечір, щойно є графік на завтра. Завтра без відключень — новина лише тоді,
    коли сьогодні вони були. mine — адреси однієї людини в цього постачальника: усі одним повідомленням."""
    u, today, tomorrow = mine[0], days["today"].groups, days["tomorrow"].groups if "tomorrow" in days else {}
    parts: dict[tuple, list[str]] = {}  # черги -> назви адрес: дім і робота в одній групі — один абзац
    for x in mine:
        parts.setdefault(tuple(db.user_groups(x)), []).append(db.label(x))
    grps = [g for p in parts for g in p]
    if not EVENING_HOUR <= t < EVENING_END or muted(u, ("evening", None)) or not all(g in tomorrow for g in grps):
        return
    if not any(tomorrow[g] or today.get(g) for g in grps):
        return
    if not await db.mark_sent(f"evening:{dates['tomorrow']}:{u['id']}"):
        return
    lines = ["🌙 <b>Завтра двома словами</b>"]
    named = len(await db.places(u["uid"])) > 1
    for p, names in parts.items():
        if named:
            lines.append(f"\n<b>{escape(', '.join(names))}</b>")
        lines += [outlook.tomorrow_text(tomorrow[g], g if len(p) > 1 else "") for g in p]
    if emergency:
        lines.append("🚨 Зараз діють екстрені, тож графік може не спрацювати.")
    donate = await donate_due(u)
    msg = await _send(bot, u["id"], "\n".join(lines), cat=("evening", None), markup=kb.evening_kb(donate), head=False)
    if donate and msg:
        await donate_shown(u["uid"])
    await asyncio.sleep(0.05)


async def tick(bot: Bot):
    today = datetime.now(TZ).date()
    dates = providers.schedule_dates(today)
    users = await db.users_with_group()
    t = now_h()
    schedules = await asyncio.gather(*(providers.get_schedule_days(prov, today=today) for prov in db.PROVIDERS))
    for prov, days in zip(db.PROVIDERS, schedules):
        name = db.PROVIDER_NAME[prov]
        emergency = await db.get_emergency(prov)

        # 1) графік з'явився / змінився -> один пуш, лише з офіційного джерела (ДТЕК — сайт ДТЕК, ЦЕК — YASNO)
        changes: dict[str, list[tuple[str, Pic | None]]] = {}  # grp -> готові тексти з картинкою графіка
        try:
            found = await providers.track_changes(prov, today, days)
        except Exception:  # знімки — не привід зламати попередження
            log.exception("графік %s: порівняння не вдалось", prov)
            found = []
        for c in found:
            if c.date in dates.values():
                changes.setdefault(c.grp, []).append(change_text(c, name, emergency and c.day == "today", t))
        told: dict[str, set[int]] = {}  # черга -> кому вже кажемо: дім і робота в одній групі — один пуш
        people: dict[int, list[dict]] = {}
        for u in users:
            if not db.wants_push(u) or _prov(u) != prov:
                continue
            people.setdefault(u["uid"], []).append(u)
            grps = [g for g in db.user_groups(u) if u["uid"] not in told.setdefault(g, set())]  # кілька черг — про кожну
            for g in grps:
                told[g].add(u["uid"])
            for g in grps:
                for text, pic in changes.get(g, []):
                    await _send(bot, u["id"], text, photo=pic, cat=("sched", None), grp=g)
                    await asyncio.sleep(0.05)
            # 2) попередження перед відключенням — шлемо і під час екстрених (так просять користувачі)
            for g in grps:
                for start, end, key in _warn_slots(days, g, dates):
                    left = round((start - t) * 60)
                    day, _, at = key.partition("|")
                    if 0 <= left <= u["notify_min"] and await db.mark_sent(f"warn:{day}:{u['id']}:{prov}:{at}"):
                        if await card.note_slot(bot, u, start, end):
                            continue  # уже темно, і картка відкрита — рядок у ній, а не нове повідомлення
                        who = f" у групі {g}" if len(db.user_groups(u)) > 1 else ""
                        await _send(bot, u["id"], await _warn_text(u, g, days, start, end, left, who, bool(emergency)),
                                    cat=("warn", "off"), grp=g)
        for mine in people.values():
            await _evening(bot, mine, days, dates, bool(emergency), t)


def change_text(c, name: str, emergency: bool = False, now: float | None = None) -> tuple[str, Pic | None]:
    """Зміна графіка черги -> текст пуша (було / стало / що додали й прибрали) і картинка графіка."""
    title = "Сьогодні" if c.day == "today" else "Завтра"
    if c.old is None:
        head = f"📅 <b>{name}: з'явився графік на {title.lower()}</b> · група <b>{c.grp}</b>"
    else:
        head = (f"🔄 <b>{name}: графік на {title.lower()} змінився</b> · група <b>{c.grp}</b>\n"
                f"Було: {_slots_str(c.old)}\nСтало: <b>{_slots_str(c.new)}</b>")
        if c.added:
            head += f"\n➕ Додали: {_slots_str(c.added)}"
        if c.removed:
            head += f"\n➖ Прибрали: {_slots_str(c.removed)}"
    pic = schedule_pic(c.grp, c.new, title, now if c.day == "today" else None)
    text = f"{head}\n\n{day_text(c.grp, c.new, title, grid=pic is None)}\n\n"
    src = {"yasno": "сайт YASNO", "dtek": "сайт ДТЕК", "oua": "сайт ДТЕК"}.get(c.source, "сайт YASNO")
    text += f"🕒 Оновлено {escape(c.updated)} · {src}" if c.updated else f"ℹ️ Джерело: {src}"
    if emergency:
        text += "\n\n🚨 Зараз діють екстрені відключення — вони можуть бути поза цим графіком."
    return text, pic


# ---------- «вимкнули» — один раз: замок на групу ----------
# Перше «вимкнули» (чати, датчики, канал, сайт ДТЕК) замикає групу: наступні «вимкнули» з чатів і датчиків
# не шлемо — люди вже знають. Знімає замок лише надійне «світло дали»: датчики Світлобота, канал чи сайт ДТЕК.
# «Дали» з чатів замок не знімає (часто це «дали частині»). Страховка — замок сам спадає за OFF_LOCK_SEC.
OFF_LOCK_SEC = 4 * 3600


async def off_locked(prov: str, grp: str) -> bool:
    v = json.loads(await db.kv_get(f"offlock:{prov}:{grp}") or "null")
    return bool(v) and time.time() - v.get("ts", 0) < OFF_LOCK_SEC


async def lock_off(prov: str, grp: str, src: str):
    await db.kv_set(f"offlock:{prov}:{grp}", json.dumps({"ts": int(time.time()), "src": src}))
    await db.kv_set(f"onsent:{prov}:{grp}", "")  # нове відключення — наступне «дали» вже новина


# «Дали світло / триває відновлення» — так само один раз: каналі шлють його по колу кожні 1–2 год (59 за добу).
ON_REPEAT_SEC = 6 * 3600


async def on_already(prov: str, grp: str) -> bool:
    v = json.loads(await db.kv_get(f"onsent:{prov}:{grp}") or "null")
    return bool(v) and time.time() - v.get("ts", 0) < ON_REPEAT_SEC


async def mark_on(prov: str, grp: str):
    await db.kv_set(f"onsent:{prov}:{grp}", json.dumps({"ts": int(time.time())}))


async def unlock_off(prov: str, grp: str):
    await db.kv_set(f"offlock:{prov}:{grp}", "")


ON_HOLD_SEC = 5 * 60  # «світло дали» з каналів чекає 5 хв, щоб звірити з чатами


async def _contradicted_by_chats(a: dict) -> bool:
    """Канал каже «не підтверджується / відновлення», а люди в чатах пишуть «нема» -> не шлемо."""
    c = (await db.crowd(30, a.get("provider") or "dtek")).get(a["grp"])
    if not c:
        return False
    n_on, n_off = len(c["on"]), len(c["off"])
    return n_off >= 2 and n_off >= n_on


ALERT_FOOTER = {"channel": "За даними Telegram-каналів", "dteksite": "Офіційно — сайт ДТЕК, перевірка адрес групи"}
OFFICIAL_SRC = ("dteksite",)


async def send_alerts(bot: Bot):
    """Події з каналів і сайту ДТЕК (юзербот кладе в alerts) -> людям потрібної групи і постачальника,
    загальні — всім. Офіційні (сайт ДТЕК) — одразу, без звірки з чатами."""
    alerts = await db.pending_alerts()
    if not alerts:
        return
    users = [u for u in await db.users_with_group() if db.wants_push(u)]
    import config

    for a in alerts:
        src = a.get("src") or "channel"
        if src == "channel" and not config.CHANNEL_ALERTS:  # аварії з каналів вимкнені — лише сайт ДТЕК
            await db.mark_alert_sent(a["key"])
            continue
        if a["kind"] == "on" and src not in OFFICIAL_SRC:
            if time.time() - a["ts"] < ON_HOLD_SEC:
                continue  # ще чекаємо, що скажуть люди
            if await _contradicted_by_chats(a):
                await db.mark_alert_sent(a["key"])
                log.info("alert %s dropped: chats say no power", a["key"])
                continue
        await db.mark_alert_sent(a["key"])
        prov = a.get("provider") or "dtek"
        if a["kind"] in ("on", "off") and prov in db.PROVIDERS:
            # група вже знає — «люди пишуть» з тим самим не дублюємо
            await db.kv_set(f"{_pkey(prov, 'crowd')}:{a['grp']}", a["kind"])
            if a["grp"] != "*":
                if a["kind"] == "off":
                    await lock_off(prov, a["grp"], src)
                else:
                    await unlock_off(prov, a["grp"])
                    if await on_already(prov, a["grp"]):  # «триває відновлення» вже було — не повторюємо
                        log.info("alert %s: тихо, група вже знає, що дають світло", a["key"])
                        continue
                    await mark_on(prov, a["grp"])
        ahead = await _power_line(prov, [a["grp"]]) if a["kind"] == "on" and prov in db.PROVIDERS and a["grp"] != "*" else ""
        one = None if a["grp"] == "*" else a["grp"]
        for u in db.once([u for u in users if _matches(prov, u) and (not one or one in db.user_groups(u))]):
            if a["grp"] != "*" and a["kind"] in MUTE_DIRS and await card.group_event(bot, u, a["grp"], a["kind"], src):
                continue
            await _send(bot, u["id"], a["text"] + ahead + f"\n\n<i>{ALERT_FOOTER.get(src, ALERT_FOOTER['channel'])}</i>",
                        cat=("group", a["kind"] if a["kind"] in MUTE_DIRS else None), grp=one, head=bool(one))
            await asyncio.sleep(0.05)  # ліміт Telegram ~30 повідомлень/с


async def _power_line(prov: str, grps: list[str]) -> str:
    """«🗓 За графіком світло буде приблизно 3 год, до 21:30» до пуша «дали»; збій графіка пуш не зупиняє."""
    try:
        return await outlook.power_line(prov, grps)
    except Exception:
        log.exception("на скільки дали світло: %s %s", prov, grps)
        return ""


def _now_off_by_schedule(sch, grp) -> bool:
    t = now_h()
    return any(s.kind == "off" and s.start <= t < s.end for s in sch.get("today", {}).get(grp, []))


async def crowd_check(bot: Bot):
    """Канал пише «відновлення до 00:00», а люди в чатах вже «дали» -> повідомляємо групу.
    Пуш лише коли стан групи змінюється (нема -> є або навпаки) і ≥ CROWD_MIN різних людей за 15 хв.
    ЦЕК — лише з повідомлень, де прямо згадано ЦЕК (номери груп ті самі, що в ДТЕК)."""
    users = None
    for prov in db.PROVIDERS:
        data = await db.crowd(15, prov)
        if not data:
            continue
        sch = await get_schedule(provider=prov)
        name = db.PROVIDER_NAME[prov]
        emergency = await db.get_emergency(prov)
        # під час екстрених «вимкнули» майже напевно правда — вистачає двох людей, щоб пушнути швидше
        min_off = min(CROWD_MIN, 2) if emergency else CROWD_MIN
        for grp, c in data.items():
            n_on, n_off = len(c["on"]), len(c["off"])
            # офіційно ще відключення (аварія «до …» / слот графіка) — вмикають поступово: «дали» від 3 людей
            # ще не новина; пушимо «почали вмикати» лише від ON_PARTIAL_MIN людей
            o_alert, o_slot, _, o_until = await status.official_outage(grp, prov, sch)
            official = bool(o_alert or o_slot)
            min_on = max(CROWD_MIN, status.ON_PARTIAL_MIN) if official else CROWD_MIN
            if n_on >= min_on and n_on >= 2 * n_off:
                new = "on"
            elif n_off >= min_off and n_off >= 2 * n_on:
                new = "off"
            else:
                continue
            skey = _pkey(prov, "crowd")
            prev = await db.kv_get(f"{skey}:{grp}")
            if prev is None:  # ще не знаємо — беремо з каналів/графіка
                a = await db.latest_alert(grp, hours=12, provider=prov)
                off = (a and a["kind"] == "off" and a["grp"] == grp) or (not emergency and _now_off_by_schedule(sch, grp))
                prev = "off" if off else "on"
            if new == prev:
                continue
            last_push = int(await db.kv_get(f"{skey}_ts:{grp}") or 0)
            if time.time() - last_push < 20 * 60:  # не смикаємо людей частіше раз на 20 хв
                continue
            await db.kv_set(f"{skey}:{grp}", new)
            if new == "off":
                if await off_locked(prov, grp):  # про це відключення група вже знає — не повторюємо
                    log.info("crowd %s %s -> off: тихо, група вже знає (%d off)", prov, grp, n_off)
                    continue
                await lock_off(prov, grp, "crowd")
            await db.kv_set(f"{skey}_ts:{grp}", str(int(time.time())))

            if new == "on":
                if await on_already(prov, grp):  # про «дали» група вже знає (канал / сайт / датчики)
                    log.info("crowd %s %s -> on: тихо, група вже знає", prov, grp)
                    continue
                await mark_on(prov, grp)
                what = "почали вмикати світло" if (n_off or official) else "дали світло"
                head, n = f"💡 <b>Люди пишуть: {name} {grp} — {what}</b>", n_on
                if official:
                    if await status.partial_outage(grp, prov, o_alert, o_slot):  # «до …» — лише для частини адрес
                        head += "\n🟡 Поки не всім — офіційно відключення лише на частині адрес групи"
                    else:
                        head += "\n🟡 Поки не всім" + (f" — офіційно відключення до <b>{o_until}</b>" if o_until else "")
                part = bool(n_off or official)
            elif part := (await status.sensors_say_on(grp, prov) or await status.partial_outage(grp, prov, o_alert, o_slot)):
                # датчики групи бачать світло / на сайті ДТЕК без світла лише частина адрес — не «вся група»
                head, n = f"🕯 <b>Люди пишуть: {name} {grp} — у частини людей вимкнули світло</b>", n_off
                if await status.sensors_say_on(grp, prov):
                    head += "\n📡 За датчиками в більшості будинків групи світло є"
            elif emergency:
                head, n = f"🚨 <b>{name} {grp}: вимкнули світло — екстрене відключення</b>", n_off
            else:
                head, n = f"🕯 <b>Люди пишуть: {name} {grp} — вимкнули світло</b>", n_off
            text = f"{head}\n👥 {n} людей за 15 хв"
            if places := [p for p, _ in c["places"].most_common(4)]:
                text += "\n📍 " + ", ".join(escape(p) for p in places)
            if new == "on" and not n_off and not official:  # дали всім, а не «почали вмикати»
                text += await _power_line(prov, [grp])
            if emergency:
                text += "\n⚠️ У місті діють екстрені — можуть знову вимкнути будь-коли" if new == "on" else (
                    "\n🚨 У місті офіційно діють екстрені відключення, графік не діє"
                )
            text += "\n\n<i>Неофіційно — за повідомленнями в чатах</i>"

            users = users if users is not None else [u for u in await db.users_with_group() if db.wants_push(u)]
            for u in db.once([u for u in users if grp in db.user_groups(u) and _prov(u) == prov]):
                if await card.group_event(bot, u, grp, "partial" if part else new, "crowd"):
                    continue
                await _send(bot, u["id"], text, cat=("group", new), grp=grp)
                await asyncio.sleep(0.05)
            log.info("crowd %s %s -> %s (%d on / %d off)", prov, grp, new, n_on, n_off)


EMERGENCY_OFF_SEC = 10 * 60  # «скасували» підтверджуємо 10 хв — разовий збій джерела не смикає людей
NOTICE_SOURCE = {"dtek": "сайт ДТЕК", "oua": "сайт ДТЕК", "yasno": "YASNO"}


async def emergency_check(bot: Bot):
    """Офіційно оголосили екстрені відключення в місті -> одразу пуш усім абонентам постачальника (усім групам);
    скасували -> «знову діє графік». Стан лежить у БД — за ним же екран «Зараз» пише «світла немає, екстрене»."""
    users = None
    for prov in db.PROVIDERS:
        em = await providers.get_emergency(prov)
        if em is None:
            continue  # джерела мовчать — стан не чіпаємо
        state = await db.get_emergency(prov)
        name, now, off_key = db.PROVIDER_NAME[prov], int(time.time()), f"emerg_off:{prov}"
        sch = None
        if em.active:
            await db.kv_set(off_key, "")
            if state:
                if em.text and em.text != state.get("text"):  # ДТЕК дописав район — оновлюємо мовчки
                    await db.set_emergency(prov, {**state, "text": em.text, "source": em.source})
                continue
            await db.set_emergency(prov, {"since": now, "text": em.text, "source": em.source})
            text = (
                f"🚨 <b>{name}: у Дніпрі екстрені відключення</b>\n"
                "Графік зараз не діє — світло можуть вимкнути будь-якої миті, без попередження."
            )
            if em.text:
                text += f"\n\n<i>{escape(em.text)}</i>"
            text += f"\n\nℹ️ Джерело: {NOTICE_SOURCE[em.source]}. Що з твоєю групою — у «⚡ Зараз»."
        else:
            if not state:
                continue
            off_since = int(await db.kv_get(off_key) or 0)
            if not off_since:
                await db.kv_set(off_key, str(now))
                continue
            if now - off_since < EMERGENCY_OFF_SEC:
                continue
            await db.set_emergency(prov, None)
            await db.kv_set(off_key, "")
            text = f"✅ <b>{name}: екстрені відключення в Дніпрі скасували</b>\nЗнову діє графік.\n\n"
            sch = await get_schedule(provider=prov)
        log.info("emergency %s -> %s (%s)", prov, em.active, em.source)
        users = users if users is not None else [u for u in await db.users_with_group() if db.wants_push(u)]
        mine = [u for u in users if _prov(u) == prov]
        for u in db.once(mine):
            tail = ""
            if sch:
                own = [x for x in mine if x["uid"] == u["uid"]]
                tail = "\n".join((f"{escape(db.label(x))}: " if len(own) > 1 else "")
                                 + now_status(sch.get("today", {}).get(x["grp"])) for x in own)
            await _send(bot, u["id"], text + tail, cat=("group", "off" if em.active else "on"), head=False)
            await asyncio.sleep(0.05)


_site_next = 0.0
_site_warned = 0.0
MAX_USER_STREETS = 30  # скільки вулиць підписників перевіряти за раз (решта — наступного разу: найдавніші першими)
MAX_OUT_STREETS = 10  # і ще стільки понад це — де в підписника зараз нема світла: щоб швидко сказати «дали»
STREET_TS_KEY = "user_street_ts"  # {вулиця: коли сайт востаннє віддав по ній будинки}


async def _finish_address(u: dict, street: str, h) -> str:
    """Адреса чекала на сайт ДТЕК — сайт відповів: ставимо будинок і групу, повертаємо текст для людини."""
    _, _, house = u["addr_q"].partition("|")
    if h is None:
        await db.set_user(u["id"], addr_q="")
        return (f"🏠 Сайт ДТЕК відповів, але будинку <b>{escape(house)}</b> на вулиці <b>{escape(street)}</b> там немає.\n"
                "Перевір номер (⚙️ Налаштування → 📍) — або твій будинок обслуговує ЦЕК, тоді обери групу вручну.")
    if h.cek:
        grp = dtek_site.cek_group(h)
        await db.set_user(u["id"], addr_q="", provider="cek", street="", house="", grp_extra="",
                          **({"grp": grp} if grp else {}))
        return (f"🏠 {escape(street)}, {escape(h.num)}\nЗа даними сайту ДТЕК твій будинок обслуговує <b>ЦЕК</b>"
                + (f" · група <b>{grp}</b>. Поставив ЦЕК {grp}." if grp else ". Обери групу ЦЕК вручну (є в рахунку)."))
    fields = dtek_site.group_fields(h.groups) if h.groups else {}
    await db.set_user(u["id"], addr_q="", provider="dtek", street=street, house=h.num, **fields)
    await db.log_addr_ok(street, h.num, ", ".join(h.groups or []) or "без черги")
    await db.kv_set(f"grp_pin:{u['id']}", "")
    grp_line = (dtek_site.group_line(h.groups)
                or "🏢 ДТЕК · у цього будинку на сайті ДТЕК черги немає — стежу за самим будинком")
    return (f"✅ <b>Знайшов твій будинок!</b>\n🏠 {escape(street)}, {escape(h.num)}\n{grp_line}\n\n"
            "Тепер стежу за ним на сайті ДТЕК і напишу, щойно буде аварія, продовження чи світло повернеться.")


async def subscriber_streets(urgent: list[str] = (), only_urgent: bool = False
                             ) -> tuple[list[str], list[dict], list[dict], dict[int, list[str]]]:
    """Вулиці, де є підписники: адреси «⏳ чекає на сайт» і urgent (людина чекає відповіді) — першими,
    далі адреси людей (і будинки без черги). only_urgent — позапланова перевірка: лише перші дві.
    -> (вулиці, люди з адресою, люди, що чекають, кандидати вулиць для тих, хто чекає)."""
    addr_users = await db.users_with_address()
    user_streets = list(dict.fromkeys(u["street"] for u in addr_users))
    if len(user_streets) > MAX_USER_STREETS:  # найдавніше перевірені першими — так за кілька заходів обійдемо всі
        checked = json.loads(await db.kv_get(STREET_TS_KEY) or "{}")
        queue = sorted(user_streets, key=lambda st: checked.get(st, 0))
        out = {u["street"] for u in addr_users if await db.kv_get(f"house:{u['id']}")}
        extra = [st for st in queue[MAX_USER_STREETS:] if st in out][:MAX_OUT_STREETS]
        user_streets = extra + queue[:MAX_USER_STREETS]
    pending = await db.users_addr_pending()
    cands = {u["id"]: await dtek_site.street_candidates(u["addr_q"].partition("|")[0]) for u in pending}
    pending_streets = [st for c in cands.values() for st in c]
    rest = [] if only_urgent else user_streets + list(DTEK_STREETS)
    streets = list(dict.fromkeys(pending_streets + list(urgent) + rest))
    return streets, addr_users, pending, cands


async def _mark_checked(streets: list[str], failed: list[str], addr_users: list[dict]):
    """Час перевірки вулиць підписників: що не відповіло — лишається «давнім» і піде першим наступного разу."""
    keep = {u["street"] for u in addr_users}
    checked = {st: ts for st, ts in json.loads(await db.kv_get(STREET_TS_KEY) or "{}").items() if st in keep}
    now = int(time.time())
    checked.update({st: now for st in streets if st in keep and st not in failed})
    await db.kv_set(STREET_TS_KEY, json.dumps(checked, ensure_ascii=False))


SOON_MIN_GAP = 60  # позапланова перевірка (людина вказала адресу) — не частіше раза на хвилину
_site_last = -1e9


async def _set_next(at_monotonic: float):
    """Коли наступна перевірка — для «⚡ Зараз» («наступна ≈ 12:49»)."""
    global _site_next
    _site_next = at_monotonic
    await db.kv_set("site_next_ts", str(int(time.time() + at_monotonic - time.monotonic())))


# стан будинку (kv house:<id>) правлять і сайт ДТЕК, і датчики-близнюки: «прочитати — надіслати — записати» по черзі
_STATE_LOCK = asyncio.Lock()


async def _answered(street: str, addr_users: list[dict]) -> bool:
    """Поки людина чекала, обхід уже перевірив цю вулицю для всіх її підписників — вдруге сайт не питаємо."""
    seen = [json.loads(await db.kv_get(f"house_seen:{u['id']}") or "null") for u in addr_users if u["street"] == street]
    return bool(seen) and all(s and time.time() - s.get("ts", 0) <= status.ASK_SEC for s in seen)


async def site_check(bot: Bot):
    """Сайт ДТЕК, «Перевірити адресу» — бережно: раз на 5 хв, лише вулиці з
    підписниками, 3–5 с між запитами; відмова сайту -> пауза (dtek_http.backoff). Людина щойно вказала адресу —
    позапланово (не частіше раза на хвилину). Будинки людей -> особисті пуші; аварії з часом ремонту ->
    group_incidents (send_incidents шле групі одне зведене сповіщення)."""
    global _site_warned, _site_last
    if not DTEK_POLL_INTERVAL_SEC or SOURCE != "dtek" or CITY != "dnipro":
        return
    regular = time.monotonic() >= _site_next
    if not regular and (time.monotonic() - _site_last < SOON_MIN_GAP or not dtek_site.take_poll_soon()):
        return
    if left := dtek_http.backoff_left():
        if regular:
            await _set_next(time.monotonic() + left)
        return
    _site_last = time.monotonic()
    if regular:
        await _set_next(time.monotonic() + DTEK_POLL_INTERVAL_SEC)
    # позапланова (людина вказала адресу / відкрила «Зараз» зі старими даними) — лише ці вулиці, графік заходів не чіпаємо
    urgent = dtek_site.take_urgent(MAX_USER_STREETS)
    if urgent and not regular:
        everyone = await db.users_with_address()
        urgent = [st for st in urgent if not await _answered(st, everyone)]
    streets, addr_users, pending, cands = await subscriber_streets(urgent, only_urgent=not regular)
    if not streets:
        return  # підписників з адресою немає — сайт не смикаємо зовсім
    started = time.monotonic()
    try:
        probe = await dtek_site.probe(streets)
    except dtek_http.ERRORS as e:
        if not regular and isinstance(e, ValueError) and not dtek_http.backoff_left():
            # сайт відповідає, просто по цих вулицях даних не дає — це не «сайт лежить»: планову не відсуваємо
            log.warning("сайт ДТЕК: позапланово без відповіді: %s", ", ".join(streets))
            return
        await _set_next(time.monotonic() + (dtek_http.backoff_left() or DTEK_POLL_INTERVAL_SEC))
        log.warning("сайт ДТЕК: перевірка адрес не вдалась: %r", e)
        await health.mark("dtek", False, repr(e))
        await db.kv_set("site_probe", json.dumps({"ok": False, "ts": int(time.time()), "err": str(e)[:80]}, ensure_ascii=False))
        return
    async with _STATE_LOCK:  # обхід тривав хвилини; далі пишемо стан будинків — не разом з пушами датчиків
        await db.kv_set("site_probe", json.dumps({"ok": True, "ts": int(time.time()), "houses": len(probe.houses)}))
        await _mark_checked(streets, probe.failed, addr_users)
        await health.mark("dtek", True)
        if probe.page_fetched:  # сторінку тягнули (раз на ~20 хв) — заодно свіже вікно «Шановні клієнти!»
            providers.set_notice("dtek", probe.attention)
        for u, street, h in dtek_site.resolve_pending(probe, pending, cands):
            await _send(bot, u["id"], await _finish_address(u, street, h), urgent=True)
            await asyncio.sleep(0.05)
        for change in await dtek_site.apply(probe):
            log.info("сайт ДТЕК: %s", change)
        for uid, text, mode in await dtek_site.apply_users(probe, addr_users):
            await house_push(bot, uid, text, mode)  # будинок людини — і вночі
            await asyncio.sleep(0.05)
        if n := await dtek_site.record_incidents(probe.houses):
            log.info("сайт ДТЕК: нових аварій по чергах: %d", n)
        if regular:
            # сайт відмовив посеред обходу — решта вулиць одразу після паузи
            usual, left = started + await poll_interval(addr_users), dtek_http.backoff_left()
            await _set_next(time.monotonic() + left if left else usual)
        if time.monotonic() - _site_warned > 3600 and probe.failed:
            _site_warned = time.monotonic()
            log.warning("сайт ДТЕК: вулиці без відповіді: %s", ", ".join(probe.failed))


async def house_push(bot: Bot, uid: int, text: str, mode: str, markup=None, src: str = "site", event: str | None = None):
    """Будинок людини — одне повідомлення на одне відключення: «нема світла» — нове (зі звуком), «продовжено /
    скорочено» — правимо те саме (тихо, з історією змін), «світло з'явилось» — відповідь на нього (зі звуком),
    а саме повідомлення позначаємо завершеним. mode: off | upd | on | info."""
    key = f"housemsg:{uid}"
    if mode != "info" and await card.house_event(bot, uid, mode, src, event):
        return
    if mode == "info":
        await _send(bot, uid, text, urgent=True, cat=("house", None))
    elif mode in ("off", "upd"):
        if mode == "off":
            await db.kv_set(key, "")
        await _send_or_edit(bot, uid, key, text, cat=("house", "off"), urgent=True, max_age=3 * 86400, markup=markup)
    elif mode == "on":
        u = await db.get_user(uid)
        text += await _power_line(_prov(u), db.user_groups(u))
        prev = json.loads(await db.kv_get(key) or "null")
        await db.kv_set(key, "")
        reply_to = None
        if prev and prev.get("id"):
            done = prev.get("text", "") + f"\n\n✅ <b>Світло з'явилося ≈ {datetime.now(TZ):%H:%M}</b>"
            if await _edit(bot, uid, prev["id"], done):
                reply_to = prev["id"]
        await _send(bot, uid, text, urgent=True, cat=("house", "on"), reply_to=reply_to, markup=markup)


_fast_mode = False


async def poll_interval(addr_users: list[dict]) -> int:
    """DTEK_POLL_INTERVAL_SEC спокійно; DTEK_POLL_FAST_SEC (якщо він менший), поки в місті екстрені, у когось із підписників зараз нема світла (сайт ДТЕК)
    чи по його черзі є аварія — щоб швидко сказати і про продовження, і «світло повернулось»."""
    global _fast_mode
    reason = None
    if DTEK_POLL_FAST_SEC and DTEK_POLL_FAST_SEC < DTEK_POLL_INTERVAL_SEC:
        if await db.get_emergency("dtek"):
            reason = "екстрені в місті"
        elif any([await db.kv_get(f"house:{u['id']}") for u in addr_users]):
            reason = "у підписника нема світла"
        else:
            for g in {g for u in addr_users for g in db.user_groups(u)}:
                if await db.active_incidents("dtek", g):
                    reason = f"аварія по черзі {g}"
                    break
    if bool(reason) != _fast_mode:
        _fast_mode = bool(reason)
        log.info("сайт ДТЕК: опитування раз на %d хв%s", (DTEK_POLL_FAST_SEC if reason else DTEK_POLL_INTERVAL_SEC) // 60,
                 f" ({reason})" if reason else "")
    return DTEK_POLL_FAST_SEC if reason else DTEK_POLL_INTERVAL_SEC


INCIDENT_MERGE_SEC = 60 * 60  # та сама причина по групі з кінцем у межах години — те саме відключення, не новина


async def send_incidents(bot: Bot):
    """Нові аварії по чергах -> одне зведене сповіщення всім підписникам черги на (черга, причина, кінець).
    Сусідні вулиці / канал з тим самим — уже той самий інцидент (унікальний ключ у group_incidents);
    кінець, зсунутий менше ніж на годину від уже розісланого, — теж не дублюємо. Жителям будинку, про який
    уже прийшов особистий пуш, зведене не шлемо; з вказаною адресою — аварії з сайту (на конкретній вулиці) теж
    ні: свій будинок перевіряємо окремо. Аварії з каналів (без вулиці) — всім у черзі."""
    for inc in await db.pending_incidents():
        await db.mark_incident_notified(inc["id"])
        prev = await db.notified_incidents(inc["operator"], inc["group_name"], inc["reason"], inc["id"])
        if any(abs(x["end_time"] - inc["end_time"]) < INCIDENT_MERGE_SEC for x in prev):
            continue  # той самий випадок з сусідньої вулиці / дрібне уточнення часу
        head = None
        if prev:  # той самий випадок, кінець зсунувся на годину і більше
            longer = inc["end_time"] > prev[0]["end_time"]
            head = "відключення продовжено" if longer else "відключення скорочено"
            if longer and (n := await db.extensions_today(inc["operator"], inc["group_name"], inc["reason"])) >= 2:
                head += f" (вже {n}-й раз)"
        text = incident_text(inc, db.PROVIDER_NAME.get(inc["operator"], inc["operator"]), head)
        if fc := await _incident_forecast(inc):
            text = text.replace("\nℹ️ Можуть", f"\n{fc}\nℹ️ Можуть", 1)
        if head:
            text += f"\n🔄 Оновлено о {datetime.now(TZ):%H:%M}"
        told: set[int] = set()  # дім і робота в одній групі — одне повідомлення
        for u in await db.users_in_group(inc["operator"], inc["group_name"]):
            if u["uid"] in told:
                continue
            if await db.kv_get(f"house:{u['id']}"):  # про свій будинок людина вже отримала особистий пуш
                continue
            if inc.get("street_name") and u.get("street") and u.get("house"):
                continue  # аварія на чужій адресі: свій будинок сайт ДТЕК перевіряє окремо й пушить особисто
            if await card.known_dark(u["id"]):
                continue  # картка відкрита: аварія групи — у ній за кнопкою
            # той самий випадок (продовжили / скоротили) — правимо вже надіслане, без нового звуку
            key = f"incmsg:{u['id']}:{inc['operator']}:{inc['group_name']}:{inc['reason']}"
            if not head:
                await db.kv_set(key, "")
            told.add(u["uid"])
            await _send_or_edit(bot, u["id"], key, text, cat=("group", "off"), grp=inc["group_name"])
            await asyncio.sleep(0.05)
        log.info("аварія %s %s: %s до %s — групі розіслано", inc["operator"], inc["group_name"], inc["reason"],
                 datetime.fromtimestamp(inc["end_time"], TZ).strftime("%H:%M %d.%m"))


async def _incident_forecast(inc: dict) -> str | None:
    import insights

    kind = {v: k for k, v in dtek_site.REASON_SHORT.items()}.get(inc.get("reason"))
    try:
        return await insights.forecast(kind, inc.get("street_name") or "", inc["group_name"],
                                       inc.get("start_time"), inc.get("end_time"))
    except Exception:
        log.exception("прогноз аварії")
        return None


def incident_text(inc: dict, name: str, head: str | None = None) -> str:
    now = datetime.now(TZ)
    title = f"{name}: {head}" if head else f"{name}: аварія на адресах групи"
    lines = [f"🚧 <b>{title} · група {inc['group_name']}</b>", f"⚡ {escape(inc['reason'])}"]
    if inc.get("street_name"):
        lines.append(f"📍 {escape(inc['street_name'])}")
    lines.append(f"⏱ Орієнтовно до <b>{status.incident_until(inc, now)}</b>")
    lines.append("ℹ️ Можуть вимкнути не всю групу — лише частину адрес. Що з тобою — у «⚡ Зараз».")
    src = "сайт ДТЕК (перевірка адрес)" if inc.get("street_name") else "Telegram-канали"
    lines.append(f"\n<i>За даними: {src}</i>")
    return "\n".join(lines)


_svb_next = 0.0
_svb_fails = 0


async def svitlobot_check(bot: Bot):
    """Датчики Світлобота (раз на svitlobot.poll_interval()) -> стан кожної групи ДТЕК/ЦЕК; ON<->OFF -> пуш групі.
    403 / 429 — пауза SVITLOBOT_BACKOFF_SEC; інша біда (мережа, 401/404/5xx) — 2×, 4× … до години."""
    global _svb_next, _svb_fails
    if not SVITLOBOT_ENABLED or time.monotonic() < _svb_next:
        return
    _svb_next = time.monotonic() + svitlobot.poll_interval()
    if svitlobot.tg_mode() and not await health.userbot_alive():
        return  # стани застаріли; адміну про це каже health.check
    try:
        points = await svitlobot.fetch_points()
    except svitlobot.SourceError as e:
        _svb_fails += 1
        if e.status in (403, 429):  # джерело просить відчепитись — година (або довший Retry-After)
            pause = max(e.retry_after or 0, SVITLOBOT_BACKOFF_SEC)
        else:
            pause = e.retry_after or min(svitlobot.poll_interval() * 2 ** _svb_fails, 3600)
        _svb_next = time.monotonic() + pause
        log.warning("світлобот: %s — наступна спроба за %d с", e, pause)
        await health.mark("svitlobot", False, str(e))
        return
    _svb_fails = 0
    await health.mark("svitlobot", True)
    changes = await svitlobot.apply(points)
    if not changes:
        return
    users = [u for u in await db.users_with_group() if db.wants_push(u)]
    for c in changes:
        log.info("світлобот: %s %s -> %s (%d/%d)", c.provider, c.grp, c.state, c.stat.on, c.stat.alive)
        if c.state == svitlobot.OFF:
            if await off_locked(c.provider, c.grp):
                continue  # «вимкнули» вже було — датчики лише підтверджують
            await lock_off(c.provider, c.grp, "svitlobot")
        else:
            await unlock_off(c.provider, c.grp)  # датчики бачать світло — наступне «вимкнули» вже новина
            if await on_already(c.provider, c.grp):
                continue
            await mark_on(c.provider, c.grp)
        ahead = await _power_line(c.provider, [c.grp]) if c.state == svitlobot.ON else ""
        text = svitlobot.notify_text(c, db.PROVIDER_NAME[c.provider]) + ahead + "\n\n<i>За даними датчиків Світлобота</i>"
        told: set[int] = set()
        for u in users:
            if c.grp in db.user_groups(u) and _prov(u) == c.provider and u["uid"] not in told:
                if await db.kv_get(f"house:{u['id']}"):
                    continue  # про свій будинок людина вже знає (близнюк чи сайт ДТЕК) — групою не дублюємо
                told.add(u["uid"])
                if await card.group_event(bot, u, c.grp, c.state, "sensors"):
                    continue
                await _send(bot, u["id"], text, cat=("group", "off" if c.state == svitlobot.OFF else "on"), grp=c.grp)
                await asyncio.sleep(0.05)


async def digest_text(u: dict) -> str:
    """☀️ Ранкове зведення: будинок (сайт ДТЕК), графік на сьогодні, екстрені й аварії по черзі — по кожній адресі."""
    all_ = await db.places(u["id"])
    mine = [x for x in all_ if x["push"]] or [u]
    lines = ["☀️ <b>Доброго ранку!</b>"]
    for x in mine:
        if len(all_) > 1:
            lines += ["", f"<b>{escape(db.label(x))}</b>"]
        lines += await _digest_place(x)
    if any([await db.get_emergency(p) for p in {_prov(x) for x in mine}]):
        lines += ["", "🚨 У Дніпрі діють екстрені відключення — графік може не діяти"]
    return "\n".join(lines)


async def _digest_place(u: dict) -> list[str]:
    prov, grp = _prov(u), u.get("grp")
    name = db.PROVIDER_NAME[prov]
    lines = []
    if house := await status.house_block(u):
        lines += ["", house]
    if grp:
        days = await providers.get_schedule_days(prov)
        now = datetime.now(TZ)
        for g in db.user_groups(u):  # у будинку з кількома чергами — графік кожної
            lines += ["", f"🏢 {name}\n" + day_text(g, days["today"].groups.get(g), "Сьогодні")]
            for inc in (await db.active_incidents(prov, g, int(now.timestamp())))[:2]:
                lines.append(status.incident_line(inc, now))
    return lines


async def morning_digest(bot: Bot):
    """Раз на день о DIGEST_HOUR — тим, хто ввімкнув «☀️ Зведення»."""
    now = datetime.now(TZ)
    if now.hour != DIGEST_HOUR or await db.kv_get(f"digest_day:{now:%Y-%m-%d}"):
        return
    await db.kv_set(f"digest_day:{now:%Y-%m-%d}", "1")
    users = await db._all("SELECT * FROM users WHERE digest=1 AND notify_on=1 AND blocked=0")
    for u in users:
        try:
            donate = await donate_due({**u, "uid": u["id"]})
            msg = await _send(bot, u["id"], await digest_text(u), urgent=True, head=False,
                              markup=kb.main_menu(donate=True) if donate else None)
            if donate and msg:
                await donate_shown(u["id"])
        except Exception:
            log.exception("зведення %s", u["id"])
        await asyncio.sleep(0.05)
    if users:
        log.info("ранкове зведення: %d людей", len(users))


async def accuracy_check(bot: Bot):
    """Самоперевірка раз на 15 хв: що бот каже про групи з людьми проти датчиків Світлобота."""
    import insights

    groups = sorted({(_prov(u), u["grp"]) for u in await db.users_with_group() if u.get("grp")})
    await insights.accuracy_sample(groups)


async def twin_check(bot: Bot, now: float | None = None):
    """Датчики-близнюки (twins.py): зміна датчика -> пуш будинкам-близнюкам і опитування сусідів; зламані ручні
    зв'язки — одне повідомлення мешканцям."""
    import twins

    now = time.time() if now is None else now
    for row in await db._all("SELECT k, v FROM kv WHERE k LIKE 'twin_notice:%' AND v != ''"):
        street, num = row["k"].removeprefix("twin_notice:").split("|", 1)
        name = twins.sensor_name(twins.sensors().get(row["v"]) or {"street": row["v"], "house": ""})
        await db.kv_set(row["k"], "")
        for u in await db._all("SELECT id FROM spots WHERE street=? AND house=?", (street, num)):
            await _send(bot, u["id"], twins.broke_manual_text(name), cat=("house", None))
    events = await twins.pending_events(now, commit=False)  # оброблені позначаємо по одній, нижче
    if not events:
        return
    sch = {p: await get_schedule(provider=p) for p in db.PROVIDERS}
    users = await db.users_with_address()
    for ev in events:
        try:
            await _twin_event(bot, ev, now, sch, users)
        except Exception as e:  # одна подія не валить решту; не позначена — спробуємо на наступному такті
            log.warning("twin event %s: %r", ev["event"], e)
            continue
        await twins.mark_seen(ev)


async def _twin_event(bot: Bot, ev: dict, now: float, sch: dict, users: list[dict]):
    import twins

    pushes, polls = await twins.plan_event(ev, now, sch, users)
    name = twins.sensor_name(twins.sensors()[ev["channel"]])
    for p in pushes:
        await _twin_push(bot, p, ev, name)
    for p in polls:
        here = next((x for x in await db.places(p.uid) if (x["street"], x["house"]) == (p.street, p.num)), None)
        try:
            msg = await bot.send_message(p.uid, (await db.place_header(here) if here else "") + twins.poll_text(name), reply_markup=kb.twin_poll_kb(ev["event"]))
        except TelegramForbiddenError:
            await db.set_user(p.uid, blocked=1)
            continue
        except Exception as e:
            log.warning("twin poll %s: %r", p.uid, e)
            continue
        await db.twin_poll_add(p.uid, ev["event"], p.street, p.num, p.channel, getattr(msg, "message_id", None))
        await db.bump("twin_poll")


async def _twin_push(bot: Bot, p, ev: dict, name: str):
    """Пуш від близнюка — у тому ж механізмі «одне повідомлення на відключення будинку» (kv house:{uid})."""
    import twins

    link = await twins.best_link(p.street, p.num) or {}
    await db.bump("twin_push")
    if p.status == "off":
        await house_push(bot, p.uid, twins.push_text("off", p.street, p.num, name, link.get("agree", 0), p.sched_end), "off",
                         markup=kb.twin_push_kb(ev["event"], "off"), src="twin", event=ev["event"])
        await db.kv_set(f"house:{p.uid}", json.dumps(
            {"src": "twin", "channel": p.channel, "event": ev["event"], "start_ts": ev["ts"], "start": "", "end": "",
             "told": "", "ext": 0, "miss": 0, "hist": []}, ensure_ascii=False))
        await dtek_site.log_outage(p.uid, True)
        return
    rec = json.loads(await db.kv_get(f"house:{p.uid}") or "null")
    await house_push(bot, p.uid, twins.push_text("on", p.street, p.num, name, link.get("agree", 0)), "on",
                     markup=kb.twin_push_kb(ev["event"], "on"), src="twin", event=ev["event"])
    if rec:
        start = rec.get("start_ts") or dtek_site.dt_ts(rec.get("start") or "") or ev["ts"]
        await db.kv_set(f"twin_closed:{p.uid}", json.dumps({"start_ts": int(start), "end_ts": ev["ts"]}))
        await db.kv_set(f"house:{p.uid}", "")
        await dtek_site.log_outage(p.uid, False)


_twin_hist_next = 0.0


async def twin_history(bot: Bot):
    """Раз на 15 хв: звірка зв'язків близнюків з історією ДТЕК і прибирання старої історії."""
    global _twin_hist_next
    import twins

    if time.monotonic() < _twin_hist_next:
        return
    _twin_hist_next = time.monotonic() + 900
    now = time.time()
    await twins.history_check(now)
    await db.twin_cleanup(now)


_twin_geo_next = 0.0


async def twin_geo(bot: Bot):
    """Координати адрес датчиків і будинків підписників — по одній за такт (Nominatim: ≤1 запит/с).
    Нема чого геокодувати — 10 хв не перевіряємо."""
    global _twin_geo_next
    import twins

    if time.monotonic() < _twin_geo_next:
        return
    if not await twins.geo_step():
        _twin_geo_next = time.monotonic() + 600


async def card_refresh(bot: Bot):
    """Живі картки відключень (card.py): тихі правки раз на хвилину."""
    await card.refresh_all(bot)


async def district_check(bot: Bot):
    """«Схоже, гасне твій район» (district.py)."""
    import district

    await district.check(bot)


async def honest_step(bot: Bot):
    """Чесний графік (honest.py): запам'ятати слоти, що йдуть, і звірити завершені з датчиками."""
    import honest

    await honest.step()


async def _site_loop(bot: Bot, pause: float, first_done: asyncio.Event):
    """site_check окремо від решти: обхід до 40 вулиць з паузами 3–5 с триває хвилини, а пуш датчика має йти одразу."""
    while True:
        try:
            await site_check(bot)
        except Exception:
            log.exception("notifier site_check failed")
        first_done.set()
        await asyncio.sleep(pause)


async def loop(bot: Bot, every=60):
    """Аварії, датчики, «люди пишуть» і екстрені — кожні 15 с; графік — раз на хвилину; сайт ДТЕК — окремою задачею."""
    first_done = asyncio.Event()
    site = asyncio.create_task(_site_loop(bot, every // 4, first_done))
    try:
        await _jobs_loop(bot, every, first_done)
    finally:
        site.cancel()


async def _jobs_loop(bot: Bot, every: int, site_seen: asyncio.Event):
    asyncio.create_task(directory_refresh.run(bot))  # оновлення довідника (/db) — своїм темпом
    asyncio.create_task(sweep.run())  # обхід усіх вулиць міста — «Зараз» бачить усі адреси групи
    n = 0
    while True:
        for job in (svitlobot_check, send_alerts, send_incidents, crowd_check, emergency_check,
                    health.check, morning_digest, accuracy_check, twin_check, twin_history, twin_geo,
                    honest_step, district_check, card_refresh) + (
                (tick,) if n % 4 == 0 else ()):
            if job is emergency_check and not site_seen.is_set():
                continue  # вікно «Шановні клієнти!» дає перший обхід; YASNO знає лише про всю область — хибний пуш місту
            try:
                async with _STATE_LOCK:
                    await job(bot)
            except Exception:
                log.exception("notifier %s failed", job.__name__)
        n += 1
        await asyncio.sleep(every // 4)
