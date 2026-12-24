"""Жива картка відключення: одне повідомлення на все відключення замість окремих пушів з кожного джерела.

Пуші (будинок, близнюк, датчики групи, чати, канали) лише кажуть картці «погасло» / «дали». Що написати — картка щоразу
рахує з фактів: причина й «чи лише в мене» — diagnose.py, строк — сайт ДТЕК з поправкою (insights), чесне вікно (honest),
графік. У пуші — лише «погасло» і строк;
причина, сусіди й що робити — в тому ж повідомленні за кнопкою «Чому нема світла?». Правки тихі; звук — «погасло», «дали» і зсув строку від години. Відкрита картка — kv card:{uid},
закрита — card_done:{uid} (щоб друге «дали» не дзвонило і щоб «у мене ще нема» продовжило ту саму).
CARD_MODE: admin — лише ADMIN_IDS (обкатка), all — усі, off — нікому.
"""
import asyncio
import json
import logging
import math
import time
from datetime import datetime, timedelta

import db
import diagnose
import dtek_site
import honest
import insights
import keyboards as kb
import status
import svitlobot
import twins
from config import ADMIN_IDS, CARD_MODE, TZ
from providers import get_schedule

log = logging.getLogger(__name__)

SHIFT_SEC = 3600  # строк зсунувся на стільки — нова картка зі звуком
SHIFT_CHECKS = 2  # …і тримається стільки перевірок поспіль (джерела інколи блимають)
EVERY_SEC = 55
BATCH = 40  # карток за один такт (15 с): решта — наступного, щоб не затримати термінові пуші
EDIT_FAILS = 3  # повідомлення видалили — далі не правимо
QUIET_AFTER_ON_SEC = 30 * 60  # людина щойно сказала «є»: «погасло» з інших джерел ще мовчить
KNOWN_ON_SEC = 6 * 3600  # «дали» вже сказали, нового відключення не було: інші джерела про те саме мовчать
SELF_ON_SEC = 6 * 3600  # людина сама сказала «є» — «дали» по групі їй не новина
NEW_SEC = 30 * 60
OVERDUE_CLAIM_SEC = 3600
DISTRICT_SEC = 15 * 60  # стільки чекаємо, чи «гасне твій район» підтвердиться
FORGET_SEC, FORGET_DUE_SEC, FORGET_SURE_SEC = 12 * 3600, 3 * 3600, 3 * 86400

_LOCK = asyncio.Lock()  # кнопки й цикл правлять ту саму картку
_checked: dict[int, float] = {}


async def on(uid: int) -> bool:
    if CARD_MODE != "admin":
        return CARD_MODE == "all"
    return bool(u := await db.get_user(uid)) and u["uid"] in ADMIN_IDS


# ---------- час ----------
def h_ts(h: float) -> int:
    """Година від сьогоднішньої півночі (24+ — завтра) -> unix."""
    midnight = datetime.now(TZ).replace(hour=0, minute=0, second=0, microsecond=0)
    return round((midnight + timedelta(hours=h)).timestamp() / 60) * 60


def clock(ts: float) -> str:
    d, today = datetime.fromtimestamp(ts, TZ), datetime.now(TZ).date()
    if d.date() == today:
        return f"{d:%H:%M}"
    return f"{d:%H:%M} (завтра)" if d.date() == today + timedelta(days=1) else f"{d:%H:%M %d.%m}"


# ---------- стан ----------
async def _get(uid: int) -> dict | None:
    return json.loads(await db.kv_get(f"card:{uid}") or "null")


async def _put(uid: int, rec: dict | None):
    await db.kv_set(f"card:{uid}", json.dumps(rec, ensure_ascii=False) if rec else "")


async def _done(uid: int) -> dict:
    return json.loads(await db.kv_get(f"card_done:{uid}") or "null") or {}


def _prov(u: dict) -> str:
    return u.get("provider") or "dtek"


# ---------- строк ----------
async def _eta(u: dict, rec: dict, code: str, sch: dict, now: float) -> list | None:
    """Коли дадуть: [від, до, вид]; вид "min" — «щонайменше до». None — ніхто не каже."""
    prov = _prov(u)
    if code == "house":
        seen = await status.house_seen(u) or {}
        end = dtek_site.dt_ts(seen.get("end") or "")
        est = await insights.estimate(seen.get("kind"), u.get("street") or "", u.get("grp") or "",
                                      dtek_site.dt_ts(seen.get("start") or ""), end, now)
        t = est or end
        return [t, t, ""] if t and t > now else None
    if code == "schedule":
        cur = honest.current_slots(sch, now)
        for g in db.user_groups(u):
            if g not in cur:
                continue
            end = round(cur[g][1] / 60) * 60
            if end == h_ts(24) and g not in (sch.get("tomorrow") or {}):
                return [end, end, "min"]
            s = await honest.stats(prov, g, now)
            if s and s["hi"] - s["lo"] <= honest.MAX_WIDTH_MIN:
                lo, hi = math.floor((end + s["lo"] * 60) / 300) * 300, math.ceil((end + s["hi"] * 60) / 300) * 300
                if hi > now:
                    return [lo, hi, ""]
            return [end, end, ""]
    if code == "accident":
        for g in db.user_groups(u):
            alert, *_ = await status.official_outage(g, prov, sch)
            t = status._until_dt(alert["until"], alert["ts"]) if alert else None
            if t and t.timestamp() > now:
                return [int(t.timestamp()), int(t.timestamp()), ""]
    return None


def _eta_line(rec: dict, code: str, now: float, evidence: bool) -> str:
    eta = rec.get("eta")
    if not eta:
        return ("⏱ Коли дадуть, невідомо: діють екстрені" if code == "emergency" else "⏱ Коли дадуть, поки невідомо")
    lo, hi, kind = eta
    if hi <= now:
        return (f"⏳ Мали дати о {clock(hi)}, ще чекаємо" if evidence else
                f"⏳ Мали дати о {clock(hi)}. Підтвердження поки не бачу — дали в тебе?")
    was = f" (було {clock(rec['was'])})" if rec.get("was") else ""
    if kind == "min":
        return f"⏱ Темно щонайменше до <b>{clock(hi)}</b>: графіка на завтра ще немає"
    if hi - lo >= 600 and lo > now:
        return f"⏱ Дадуть приблизно між <b>{clock(lo)}</b> і <b>{clock(hi)}</b>{was}"
    return f"⏱ Дадуть приблизно о <b>{clock(hi)}</b>{was}"


# ---------- чи лише в мене ----------
async def _neighbours(u: dict, rec: dict, sch: dict, now: float) -> tuple[str, bool]:
    """(рядок, у більшості сусідів світло є). Датчики поруч (від двох), інакше — вся група (від трьох)."""
    n_on = n_off = 0
    where = "поруч"
    if u.get("street") and u.get("house"):
        n_on, n_off = await diagnose._near_sensors(u, sch, now)
    if n_on + n_off < 2 and rec.get("grp"):
        s = await svitlobot.group_state(_prov(u), rec["grp"]) or {}
        if s.get("on", 0) + s.get("off", 0) >= status.SENSORS_TRUST_MIN:
            n_on, n_off, where = s["on"], s["off"], "групи"
    total = n_on + n_off
    if not total:
        return "👥 Чи лише в тебе, поки не видно", False
    if n_off >= n_on:
        return f"👥 Не лише в тебе: {n_off} із {total} датчиків {where} без світла", False
    return f"👥 У сусідів світло є: {n_on} із {total} датчиків {where} зі світлом", True


# ---------- текст ----------
def _warning(rec: dict) -> bool:
    """«Гасне твій район», ще не підтверджено: у самої людини світло, може, й є."""
    return rec["scope"] == "district" and not rec.get("firm")


def _title(rec: dict) -> str:
    since = f" з {clock(rec['start'])}"
    if _warning(rec):
        return (f"⚡ <b>Схоже, гасне твій район</b>\n{rec['n']} {'датчики' if rec['n'] < 5 else 'датчиків'} поруч "
                "вимкнулися за 2 хвилини, не за графіком")
    if rec["scope"] == "district":
        return f"🕯 <b>Схоже, у твоєму районі немає світла{since}</b>"
    if rec["scope"] == "house":
        return f"🕯 <b>{'Схоже, у' if rec['src'] == 'twin' else 'У'} твоєму будинку немає світла{since}</b>"
    if rec["scope"] == "group" and not rec.get("me"):
        return f"🕯 <b>Схоже, у твоїй групі {rec['grp']} немає світла{since}</b>"
    return f"🕯 <b>Світла немає{since}</b>"


def _advice(u: dict, rec: dict, code: str, now: float, lit: bool) -> tuple[str, bool, bool]:
    """(що робити, питати про під'їзд, дати текст заявки)."""
    if _warning(rec):
        return "👉 Світло може зникнути й у тебе. Стежу, скажу, якщо підтвердиться", False, False
    who = db.PROVIDER_NAME[_prov(u)]
    late = bool(rec.get("eta")) and now - rec["eta"][1] > OVERDUE_CLAIM_SEC
    if code == "emergency":
        return "👉 Нічого робити не треба: вимикають по місту", False, False
    if code == "schedule":
        return "👉 Нічого робити не треба, це за графіком", False, False
    if late:
        return f"👉 Затягнулося більш ніж на годину. Варто повідомити {who}", False, True
    if code in ("house", "accident"):
        return f"👉 {who} уже знає, заявку подавати не треба", False, False
    if code == "street":
        return f"👉 {who} уже бачить відключення на твоїй вулиці, зачекай", False, False
    if code == "late":
        return "👉 Вмикають не всіх одразу, зачекай ще трохи", False, False
    if (rec.get("me") or lit) and code in ("local", "unknown"):
        return "👉 <b>Глянь: у під'їзді чи в сусідів світло є?</b>", True, False
    if now - rec["start"] > OVERDUE_CLAIM_SEC and not lit:
        return "👉 Офіційної причини досі немає. Варто подати заявку", False, True
    return "👉 Офіційної причини ще немає, стежу далі", False, False


async def _build(u: dict, rec: dict, recheck: bool = False) -> tuple[str, object]:
    """Картка з фактів на зараз; заодно оновлює в rec строк і чи бачили групу темною."""
    now = time.time()
    prov = _prov(u)
    sch = await get_schedule(provider=prov)
    d = await diagnose.diagnose(u, recheck=recheck)
    view = await status.sensors_view(rec["grp"], prov) if rec.get("grp") else None
    if view == "off":
        rec["seen_off"] = True
    eta = await _eta(u, rec, d.code, sch, now)
    if eta or d.code == "emergency":  # під час екстрених старої обіцянки не тримаємо
        rec["eta"] = eta
    near, lit = await _neighbours(u, rec, sch, now)
    warning = _warning(rec)
    lines = [_title(rec)] if warning else [_title(rec), _eta_line(rec, d.code, now, rec["scope"] == "house" or view is not None)]
    if (nxt := rec.get("next")) and nxt[0] > now:
        lines.append(f"🗓 О {clock(nxt[0])} почнеться відключення за графіком: темно до <b>{clock(nxt[1])}</b>")
    more, ask, claim = bool(rec.get("more")), False, False
    if more or (lit and not warning):  # «у сусідів є» видно й у короткому: інакше людина з вибитим автоматом чекатиме дарма
        lines.append(near)
    if more:
        tip, ask, claim = _advice(u, rec, d.code, now, lit)
        if not d.ask:  # інакше причини немає, а питання про під'їзд уже в tip
            lines.append("\n" + d.text.partition("\n\n⏳ Питаю")[0])  # кнопки «Перевірити ще раз» тут немає: картка оновиться сама
        for g in db.user_groups(u) if not d.ask else ():
            incs = await db.active_incidents(prov, g, int(now))
            lines += [status.incident_line(i, datetime.now(TZ)) for i in incs[:2]]
        lines += [f"🔄 {x}" for x in rec.get("hist", [])[-5:]]
        if rec.get("stairs") and ask:
            flat = rec["stairs"] == "yes"
            lines.append("\n" + (diagnose.FLAT_TEXT if flat else diagnose.house_text(u)))
            ask, claim = False, not flat
        else:
            lines.append(f"\n{tip}")
        if d.code == "unknown" and not (u.get("street") and u.get("house")):
            lines.append("🏠 Вкажи адресу в налаштуваннях — тоді перевірю саме твій будинок")
    fresh = not rec.get("me") and now - rec["start"] < NEW_SEC
    url = None
    if claim:
        import cek_site

        url = cek_site.CEK_URL if prov == "cek" else dtek_site.PAGE_URL
    return "\n".join(lines), kb.card_kb(fresh, more, ask, diagnose.claim(u) if claim else "", url,
                                        db.PROVIDER_NAME[prov], u["id"])


# ---------- показ ----------
def _grp(rec: dict) -> str | None:
    """Картка про всю групу — у заголовку всі адреси людини в ній; про будинок чи «в мене» — лише ця адреса."""
    return rec.get("grp") if rec["scope"] == "group" and not rec.get("me") else None


def _cat(rec: dict, what: str):
    if rec.get("me"):
        return None  # людина сама попросила стежити
    return ("house" if rec["scope"] == "house" else "group", what)


async def _post(bot, uid: int, rec: dict, body: str, markup) -> bool:
    """Нова картка зі звуком; стару прибираємо — вона завжди одна. False — людина такі сповіщення вимкнула."""
    import notifier

    msg = await notifier._send(bot, uid, body, urgent=rec["scope"] == "house" or bool(rec.get("me")),
                               cat=_cat(rec, "off"), markup=markup, grp=_grp(rec))
    mid = getattr(msg, "message_id", None)
    if not isinstance(mid, int):
        return False
    await _drop(bot, uid, rec.get("id"))
    rec.update(id=mid, body=body, fails=0)
    return True


async def _drop(bot, uid: int, mid: int | None):
    if mid and (u := await db.get_user(uid)):
        try:
            await bot.delete_message(u["uid"], mid)
        except Exception as e:  # давня чи вже видалена — не біда
            log.debug("картка %s: стару не прибрано: %r", uid, e)


async def _take(bot, uid: int, rec: dict, mid: int | None):
    """Людина натиснула кнопку: картка — у тому самому повідомленні, розгорнута, без звуку."""
    rec.update(me=True, more=True)
    if mid and mid != rec.get("id"):
        await _drop(bot, uid, rec.get("id"))
        rec.update(id=mid, body=None, fails=0)


async def _edit(bot, uid: int, rec: dict, body: str, markup):
    import notifier

    if rec.get("fails", 0) >= EDIT_FAILS:
        return
    if await notifier._edit(bot, uid, rec["id"], body, markup, _grp(rec)):
        rec.update(body=body, fails=0)
    else:
        rec["fails"] = rec.get("fails", 0) + 1


async def _show(bot, u: dict, rec: dict, repost: bool = False, recheck: bool = False):
    """Перерахувати й показати: без змін — нічого, зміна — тиха правка, строк зсунувся від години — зі звуком."""
    uid = u["id"]
    body, markup = await _build(u, rec, recheck)
    hi = rec["eta"][1] if rec.get("eta") else None
    if hi and not rec.get("told"):
        rec["told"] = hi
    if hi and hi > time.time() and abs(hi - rec["told"]) >= SHIFT_SEC:
        rec["shift"] = rec.get("shift", 0) + 1
        if rec["shift"] >= SHIFT_CHECKS:
            rec.setdefault("hist", []).append(f"{clock(time.time())} новий строк: {clock(rec['told'])} → {clock(hi)}")
            rec.update(was=rec["told"], told=hi, shift=0)
            body, markup = await _build(u, rec)
            repost = True
    else:
        rec["shift"] = 0
    if not (repost and await _post(bot, uid, rec, body, markup)) and body != rec.get("body"):
        await _edit(bot, uid, rec, body, markup)
    await _put(uid, rec)


async def _open(bot, u: dict, scope: str, src: str, grp: str | None = None, start: float | None = None,
                event: str | None = None, me: bool = False, mid: int | None = None, **extra):
    now = int(time.time())
    rec = await _get(u["id"])
    if rec:  # уже знає — уточнюємо тихо; сама написала — картку вниз чату
        if scope == "house":
            rec.update(scope="house", src=src, event=event or rec.get("event"))
            rec["start"] = min(rec["start"], int(start or now))
        elif rec["scope"] == "district":  # група чи сама людина підтвердила
            rec.update(scope=scope, src=src)
        if me:
            await _take(bot, u["id"], rec, mid)
        await _show(bot, u, rec, recheck=me)
        return
    rec = {"scope": scope, "src": src, "grp": grp or u.get("grp"), "start": int(start or now), "event": event, **extra}
    if me:
        await _take(bot, u["id"], rec, mid)
    body, markup = await _build(u, rec, recheck=me)
    rec["told"] = rec["eta"][1] if rec.get("eta") else None
    if mid:
        await _edit(bot, u["id"], rec, body, markup)
    if rec.get("body") == body or await _post(bot, u["id"], rec, body, markup):  # не вдалось правити — новим
        await _put(u["id"], rec)


SRC_ON = {"site": ("Світло мало з'явитися", "сайт ДТЕК"), "twin": ("Схоже, світло дали", "датчик-близнюк"),
          "sensors": ("Схоже, світло дали", "датчики твоєї групи"), "crowd": ("Схоже, світло дали", "люди в чатах"), "near": ("Схоже, світло дали", "датчики поруч"),
          "channel": ("Схоже, світло дали", "Telegram-канали"), "dteksite": ("Світло мало з'явитися", "сайт ДТЕК")}


async def _close(bot, u: dict, rec: dict, src: str):
    """Світло є: стара картка — підсумок без кнопок, «дали» — нове повідомлення (правка в Telegram не дзвонить)."""
    import notifier

    uid, now = u["id"], int(time.time())
    dark = status._dur(max(now - rec["start"], 60))
    await _put(uid, None)
    await db.kv_set(f"card_done:{uid}", json.dumps({"ts": now, "by": src, "rec": {
        k: rec.get(k) for k in ("scope", "src", "grp", "start", "event")}}, ensure_ascii=False))
    await _edit(bot, uid, rec, f"✅ <b>Світло є з {clock(now)}</b>\nБуло темно {dark}", None)
    if src == "self" or not (db.wants_push(u) or rec.get("me")):
        return
    head, who = SRC_ON[src]
    text = f"💡 <b>{head}</b>\nБуло темно {dark}" + await notifier._power_line(_prov(u), db.user_groups(u))
    await notifier._send(bot, uid, text + f"\n\n<i>За даними: {who}</i>", urgent=rec["scope"] == "house" or bool(rec.get("me")),
                         cat=_cat(rec, "on"), markup=kb.card_on_kb(uid), grp=_grp(rec))


# ---------- події з пушів ----------
async def _said_on_lately(uid: int, sec: int) -> bool:
    d = await _done(uid)
    return d.get("by") == "self" and time.time() - d["ts"] < sec


async def _knows_on(uid: int) -> bool:
    """Про «дали» людина вже знає (від будь-якого джерела чи сама сказала). Датчик-близнюк бачить світло першим,
    чати й датчики групи доганяють за хвилини чи й годину — це те саме «дали», а не новина."""
    return time.time() - (await _done(uid)).get("ts", 0) < KNOWN_ON_SEC


async def _off_unseen(uid: int):
    """Відключення було, а картки людина не отримала (вимкнено, тихі години) — попереднє «дали» вже не про нього."""
    if not await _get(uid):
        await db.kv_set(f"card_done:{uid}", "")


async def _old_way(uid: int) -> bool:
    """Про це відключення будинку вже є повідомлення старого виду (до ввімкнення картки) — доживає по-старому."""
    return bool(await db.kv_get(f"house:{uid}") and await db.kv_get(f"housemsg:{uid}"))


async def group_event(bot, u: dict, grp: str, what: str, src: str) -> bool:
    """Група: off | on | partial (частина групи, «почали вмикати»). True — подію взяла картка, окремий пуш не потрібен."""
    uid = u["id"]
    if not await on(uid):
        return False
    async with _LOCK:
        rec = await _get(uid)
        if what == "partial":
            return bool(rec) or await _knows_on(uid)
        if what == "off":
            if rec["scope"] == "district" if rec else (
                    not await _said_on_lately(uid, QUIET_AFTER_ON_SEC) and not await _old_way(uid)):
                await _open(bot, u, "group", src, grp)
                await _off_unseen(uid)
            return True
        if rec is None:
            return await _knows_on(uid)
        if rec["scope"] == "district":  # район вирішують датчики поруч, а не вся група
            await _district_step(bot, u, rec)
        elif rec["scope"] != "house":  # у будинку людини відключення своє — його закриє будинок
            await _close(bot, u, rec, src)
        return True


async def house_event(bot, uid: int, mode: str, src: str, event: str | None = None) -> bool:
    """Будинок людини (сайт ДТЕК / близнюк): off | upd | on. True — подію взяла картка."""
    if not await on(uid):
        return False
    async with _LOCK:
        u, rec = await db.get_user(uid), await _get(uid)
        if not u:
            return True  # адресу щойно видалили
        if mode == "on":
            if rec:
                await _close(bot, u, rec, src)
                return True
            return await _knows_on(uid)
        if rec is None and await _said_on_lately(uid, SELF_ON_SEC if mode == "upd" else QUIET_AFTER_ON_SEC):
            return True
        if rec is None and mode == "upd" and await _old_way(uid):
            return False
        house = json.loads(await db.kv_get(f"house:{uid}") or "null") or {}
        start = int(event.rpartition(":")[2]) if event else dtek_site.dt_ts(house.get("start") or "")
        await _open(bot, u, "house", src, start=start, event=event)
        await _off_unseen(uid)
        return True


async def district_event(bot, u: dict, grp: str, n: int, ts: float) -> bool:
    """«Гасне твій район» (district.py): відкрити картку-попередження. True — людина її отримала."""
    uid = u["id"]
    if not await on(uid):
        return False
    async with _LOCK:
        if await _get(uid) or await _old_way(uid) or await _said_on_lately(uid, QUIET_AFTER_ON_SEC):
            return False
        await _open(bot, u, "district", "near", grp, ts, n=n)
        return bool(await _get(uid))


async def _hush(bot, uid: int, rec: dict, text: str):
    """Попередження не справдилось: тихо закриваємо; card_done не пишемо — справжнє «погасло» має дзвонити."""
    await _put(uid, None)
    await _edit(bot, uid, rec, text, kb.card_on_kb(uid))


async def _district_step(bot, u: dict, rec: dict) -> bool:
    """Район підтвердився, обійшлося чи світло вернулось. True — картку закрито."""
    import district

    n_on, n_off = await district.near_counts(u, time.time())
    if rec.get("firm"):
        if n_on > n_off:
            await _close(bot, u, rec, "near")
            return True
    elif n_on and not n_off or time.time() - rec["start"] >= DISTRICT_SEC:
        if n_off < 2 or n_off < n_on:
            await _hush(bot, u["id"], rec, "✅ <b>Схоже, у тебе обійшлося</b>\nУ більшості датчиків поруч світло є")
            return True
        rec["firm"] = True
    return False


async def known_dark(uid: int) -> bool:
    """Картка вже каже «світла немає» (попередження про район — ще ні)."""
    rec = await _get(uid) if await on(uid) else None
    return bool(rec and not _warning(rec))


async def note_slot(bot, u: dict, start: float, end: float) -> bool:
    """Нагадування «скоро вимкнуть», коли картка вже відкрита: рядок у картці. True — окремо не шлемо."""
    if not await on(u["id"]):
        return False
    async with _LOCK:
        rec = await _get(u["id"])
        if not rec or _warning(rec):
            return False
        rec["next"] = [h_ts(start), h_ts(end)]
        await _show(bot, u, rec)
        return True


# ---------- людина ----------
async def open_self(bot, uid: int, mid: int | None = None):
    """Кнопка «Нема світла» (mid — повідомлення з нею): воно й стає карткою."""
    async with _LOCK:
        await _open(bot, await db.get_user(uid), "self", "self", me=True, mid=mid)


async def said_on(bot, uid: int) -> bool:
    """«У мене є / уже дали»: закриваємо без звуку. Щойно відкрита близнюком — датчик помилився, це голос проти зв'язку."""
    async with _LOCK:
        rec = await _get(uid)
        if not rec:
            return False
        if _warning(rec):
            await _hush(bot, uid, rec, "✅ <b>Добре, світло в тебе є</b>\nЯкщо зникне, скажу")
            return True
        await _close(bot, await db.get_user(uid), rec, "self")
    if rec.get("event") and time.time() - rec["start"] < NEW_SEC:
        await twins.answer(uid, rec["event"], "has", time.time())
    return True


async def still_dark(bot, uid: int, mid: int | None = None):
    """«У мене ще нема» під «дали»: та сама картка з тим самим початком."""
    async with _LOCK:
        d = await _done(uid)
        old = (d.get("rec") or {}) if time.time() - d.get("ts", 0) < SELF_ON_SEC else {}
        await db.kv_set(f"card_done:{uid}", "")
        await _open(bot, await db.get_user(uid), "self", "self", old.get("grp"), old.get("start"), me=True, mid=mid)
    if d.get("by") == "twin" and old.get("event"):
        await twins.answer(uid, old["event"], "none", time.time())


async def _change(bot, uid: int, recheck: bool = False, **kw):
    async with _LOCK:
        if rec := await _get(uid):
            rec.update({k: v(rec) if callable(v) else v for k, v in kw.items()})
            await _show(bot, await db.get_user(uid), rec, recheck=recheck and bool(rec.get("more")))


async def toggle_more(bot, uid: int):
    """«Чому нема світла?» / «Згорнути»."""
    await _change(bot, uid, recheck=True, more=lambda r: not r.get("more"))


async def stairs(bot, uid: int, v: str):
    await _change(bot, uid, stairs=v)


# ---------- оновлення ----------
async def _refresh(bot, uid: int):
    rec = await _get(uid)
    if not rec:
        return
    u, now = await db.get_user(uid), time.time()
    if not u:  # адресу видалили разом з карткою, а цикл устиг її записати
        await _put(uid, None)
        return
    if rec["scope"] == "house" and not await db.kv_get(f"house:{uid}"):
        rec["scope"] = "self" if rec.get("me") else "group"  # будинок більше не стежимо як «без світла» — далі за групою
    view = await status.sensors_view(rec["grp"], _prov(u)) if rec.get("grp") else None
    if rec["scope"] == "district":
        if view == "off":
            rec.update(scope="group", src="sensors")
        elif await _district_step(bot, u, rec):
            return
    elif rec["scope"] != "house" and view == "on" and rec.get("seen_off"):
        await _close(bot, u, rec, "sensors")
        return
    sure = rec["scope"] in ("house", "district") or view == "off"
    limit = rec["start"] + (FORGET_SURE_SEC if sure else FORGET_SEC)
    if rec.get("eta") and not sure:
        limit = max(limit, rec["eta"][1] + FORGET_DUE_SEC)
    if now > limit:
        await _put(uid, None)
        await _edit(bot, uid, rec, f"⌛ <b>Світла не було з {clock(rec['start'])}</b>\nНовин давно немає, тож більше не "
                                   "стежу. Якщо світла досі нема, натисни в меню «🙋 У мене є / нема світла».", None)
        return
    await _show(bot, u, rec)


async def refresh_all(bot):
    """З циклу notifier: кожну відкриту картку — раз на хвилину, найдавніше перевірені першими."""
    now = time.monotonic()
    uids = [int(r["k"].rpartition(":")[2]) for r in await db._all("SELECT k FROM kv WHERE k LIKE 'card:%' AND v!=''")]
    for uid in _checked.keys() - set(uids):
        del _checked[uid]
    due = sorted((x for x in uids if now - _checked.get(x, -1e9) >= EVERY_SEC), key=lambda x: _checked.get(x, -1e9))
    for uid in due[:BATCH]:
        _checked[uid] = now
        try:
            async with _LOCK:
                await _refresh(bot, uid)
        except Exception:  # одна картка не валить решту
            log.exception("картка %s", uid)
