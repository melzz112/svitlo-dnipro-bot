"""Юзербот: читає Telegram і складає події в БД (бот їх розсилає).

- CHANNELS — канали-агрегатори. Пости -> parse_channel -> alerts (аварійні по групах, загальні).
  Коментарі до їх постів (прив'язана група обговорення) -> звіти людей.
- CHATS — додаткові чати, де пишуть люди: «1.1 нема світла», «-свет», «3.2 +» -> parse_user.
- svitlobot_channels.json — публічні TG-канали датчиків Світлобота: 🔴/🟢 -> стан точки в БД.

Запуск: python userbot.py (перший раз попросить номер і код). Використовуй ОКРЕМИЙ акаунт.
"""
import asyncio
import hashlib
import json
import logging
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path

from telethon import TelegramClient, events
from telethon.tl.functions.channels import GetFullChannelRequest, JoinChannelRequest
from telethon.tl.functions.messages import CheckChatInviteRequest, ImportChatInviteRequest
from telethon.tl.types import ChatInviteAlready, PeerUser

import chat_streets
import db
import groups as G
from config import API_HASH, API_ID, CHANNELS, CHATS, TZ
from parse import dedup_text, parse_channel, parse_schedule_posts, parse_user, ukey

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("userbot")


def alert_key(a, raw: str) -> str:
    day = datetime.now(TZ).strftime("%Y-%m-%d")
    if a.kind == "general":
        return f"general:{day}:{dedup_text(raw)}"
    # «off» з однаковим «до» — один раз; «on» без часу — не частіше раз на 2 год
    bucket = a.until or f"h{datetime.now(TZ).hour // 2}"
    return f"{a.provider}:{a.kind}:{a.grp}:{day}:{bucket}"


MIN_SHIFT_MIN = 60  # «продовжено до 10:16» після «до 10:03» — не новина; пушимо зсув від години
_post_lock = asyncio.Lock()  # два канали постять одне й те саме в ту ж секунду -> без дублів


def until_shift(new: str, old: str) -> int:
    """Різниця в хвилинах між «HH:MM [DD.MM]». Якщо в одного немає дати — порівнюємо лише час."""
    def parse(u):
        hm, _, dm = u.partition(" ")
        h, m = map(int, hm.split(":"))
        d, _, mo = dm.partition(".")
        return h * 60 + m, (int(mo), int(d)) if dm else None

    (tn, dn), (to, do) = parse(new), parse(old)
    if dn and do:
        from datetime import date

        days = (date(2000, *dn) - date(2000, *do)).days
        return days * 1440 + tn - to
    d = (tn - to) % 1440
    return d - 1440 if d > 720 else d


async def handle_post(raw: str):
    async with _post_lock:
        await _handle_post(raw)


async def save_schedules(raw: str, when: datetime) -> int:
    """Графіки ДТЕК/ЦЕК з поста -> БД. when — час поста (для постів без дати = «сьогодні» на момент поста)."""
    n = 0
    for prov, day, groups in parse_schedule_posts(raw, when.date()):
        if await db.save_channel_schedule(prov, day.isoformat(), groups, when.strftime("%H:%M %d.%m"), when.timestamp()):
            log.info("schedule %s %s: %d груп", prov, day, len(groups))
            n += 1
    return n


async def backfill(client, channels, limit=40):
    """При старті: дочитуємо останні пости, щоб графік на сьогодні/завтра був одразу (лише графіки, без пушів).
    Пости ВСІХ каналів сортуємо разом за часом — інакше вчорашній пост з другого каналу
    затирав би сьогоднішнє коригування з першого."""
    msgs = []
    for ch in channels:
        try:
            msgs += [m async for m in client.iter_messages(ch, limit=limit) if m.raw_text]
        except Exception as e:
            log.warning("backfill %s failed: %r", getattr(ch, "username", ch), e)
    for m in sorted(msgs, key=lambda m: m.date):
        await save_schedules(m.raw_text, m.date.astimezone(TZ))


def incident_reason(text: str) -> str | None:
    """Текст алерту каналу -> причина як у сайту ДТЕК («екстрене відключення»), щоб той самий випадок з каналу
    і з сайту ДТЕК був одним інцидентом. Зміни графіка — не аварія (None)."""
    from dtek_site import REASON_SHORT, classify

    kind = classify(re.sub(r"<[^>]+>", " ", text))
    if kind == "schedule":
        return None
    return REASON_SHORT.get(kind or "", "аварійне відключення")


async def channel_incident(a, extension: bool) -> int:
    """Аварія з каналу з часом «до …» -> group_incidents. -> sent для alerts: 1 — пуш групі шле інцидент
    (send_incidents, без дублів із сайтом ДТЕК), 0 — пушимо алертом як раніше («продовжено/скорочено»)."""
    from status import _until_dt

    if a.kind != "off" or not a.until or not G.is_group(a.grp) or not (reason := incident_reason(a.text)):
        return 0
    end = _until_dt(a.until, int(time.time()))
    if not end or end.timestamp() <= time.time():
        return 0
    iid, new = await db.upsert_incident(a.provider, a.grp, None, reason, int(time.time()), int(end.timestamp()))
    if extension:  # «продовжено до …» — окремий алерт; зведене по цьому ж інциденту не шлемо
        await db.mark_incident_notified(iid)
        return 0
    log.info("INCIDENT %s %s %s до %s (%s)", a.provider, a.grp, reason, a.until, "новий" if new else "вже є")
    return 1


async def _handle_post(raw: str):
    """Пост каналу -> графіки в БД і/або alerts з антиспамом; аварії з часом — у group_incidents.
    CHANNEL_ALERTS=false (за замовчуванням) — з каналів беремо лише графіки, аварії — тільки з сайту ДТЕК."""
    import config

    await save_schedules(raw, datetime.now(TZ))
    if not config.CHANNEL_ALERTS:
        return
    for a in parse_channel(raw):
        extension = False
        if a.kind == "general":
            # загальних — не частіше раз на 30 хв (крім «скасовано»: це важливо)
            if "скасован" not in raw.lower() and await db.last_alert("general", "*", 30, a.provider):
                continue
        elif a.kind == "off" and a.until:
            prev = await db.last_alert("off", a.grp, 12 * 60, a.provider)
            if prev and prev["until"]:
                shift = until_shift(a.until, prev["until"])
                if abs(shift) < MIN_SHIFT_MIN:
                    continue  # дрібне уточнення часу — не смикаємо людей
                extension = True
                old_label = "Аварійне/екстрене відключення"
                a.text = a.text.replace(old_label, "Відключення продовжено" if shift > 0 else "Відключення скорочено")
        sent = await channel_incident(a, extension)
        if await db.add_alert(alert_key(a, raw), a.kind, a.grp, a.until, a.text, a.provider, sent=sent):
            log.info("ALERT %s %s %s %s", a.provider, a.kind, a.grp, a.until)


async def resolve(client, names):
    """Канали + їх групи обговорень. Вступаємо, щоб отримувати апдейти."""
    channels, discussions = [], []
    for name in names:
        try:
            ent = await client.get_entity(name)
            await client(JoinChannelRequest(ent))
            channels.append(ent)
            full = await client(GetFullChannelRequest(ent))
            linked = full.full_chat.linked_chat_id
            disc = next((c for c in full.chats if c.id == linked), None) if linked else None
            if disc:
                await client(JoinChannelRequest(disc))
                discussions.append(disc)
            log.info("канал %s: обговорення %s", name, getattr(disc, "title", "немає"))
        except Exception as e:
            log.warning("не вдалось підключити %s: %r", name, e)
        await asyncio.sleep(3)  # не вступаємо пачкою — менше шансів на флуд-бан
    return channels, discussions


async def get_chat(client, ref: str):
    """@username, числовий ID (-100…) або інвайт-посилання t.me/+xxxx / t.me/joinchat/xxxx."""
    try:
        if ref.lstrip("-").isdigit():
            return await client.get_entity(int(ref))
        if m := re.search(r"t\.me/(?:\+|joinchat/)([\w-]+)", ref):
            info = await client(CheckChatInviteRequest(m.group(1)))
            if isinstance(info, ChatInviteAlready):
                return info.chat
            await asyncio.sleep(3)
            return (await client(ImportChatInviteRequest(m.group(1)))).chats[0]
        return await client.get_entity(ref)
    except Exception as e:
        log.warning("не вдалось підключити чат %s: %r", ref, e)
        return None


# --- svitlobot Telegram channels ---
_SVB_CHANNELS_PATH = Path(__file__).with_name("svitlobot_channels.json")
# лише «🔴 21:56 Світло зникло» / «🟢 00:55 Світло з'явилося»; пости «Розклад: … 🔴 00:00 - 01:30» — не стан
_SVB_RE = re.compile(r"^\s*([🔴🟢])\s*(\d{1,2}:\d{2})\s+Світло")
_svb_map: dict[str, dict] = {}  # username -> {provider, grp}
_svb_id_map: dict[int, str] = {}  # entity.id -> username


def _load_svb_channels() -> dict[str, dict]:
    try:
        raw = json.loads(_SVB_CHANNELS_PATH.read_text(encoding="utf-8"))
        # з групою — для стану черги; без групи, але з адресою — лише як датчик-близнюк для сусідніх будинків
        return {k: v for k, v in raw.items()
                if isinstance(v, dict) and ((v.get("provider") and v.get("grp")) or v.get("street"))}
    except (OSError, ValueError):
        return {}


def _parse_svb_msg(text: str) -> str | None:
    m = _SVB_RE.search(text)
    if not m:
        return None
    return "off" if m.group(1) == "🔴" else "on"


async def _join_svb_channels(client, channels: dict[str, dict]) -> list:
    global _svb_map, _svb_id_map
    from telethon.errors import FloodWaitError
    from telethon.utils import get_peer_id

    _svb_map = channels
    entities = []
    pause = 5

    def _register(ent, username):
        _svb_id_map[ent.id] = username
        _svb_id_map[get_peer_id(ent)] = username  # event.chat_id uses marked peer ID
        if getattr(ent, "title", None):  # «Світлобот | Калинова 47» — адреса датчика для близнюків
            asyncio.create_task(db.kv_set(f"svb_title:{username}", ent.title))

    for username, info in channels.items():
        try:
            ent = await client.get_entity(f"@{username}")
            await client(JoinChannelRequest(ent))
            entities.append(ent)
            _register(ent, username)
            pause = 5
        except FloodWaitError as e:
            wait = e.seconds + 5
            log.warning("svitlobot join %s: flood wait %ds", username, wait)
            await asyncio.sleep(wait)
            try:
                ent = await client.get_entity(f"@{username}")
                await client(JoinChannelRequest(ent))
                entities.append(ent)
                _register(ent, username)
            except Exception as e2:
                log.warning("svitlobot join %s retry: %r", username, e2)
            pause = 10
        except Exception as e:
            log.warning("svitlobot join %s: %r", username, e)
        await asyncio.sleep(pause)
    log.info("svitlobot: підписано на %d/%d каналів", len(entities), len(channels))
    return entities


async def _backfill_svb(client, entities: list):
    filled = 0
    for ent in entities:
        username = _svb_id_map.get(ent.id)
        if not username:
            continue
        info = _svb_map[username]
        try:
            async for msg in client.iter_messages(ent, limit=5):
                if msg.raw_text and (status := _parse_svb_msg(msg.raw_text)):
                    await db.svitlobot_tg_record(
                        username, info.get("provider"), info.get("grp"),
                        status, int(msg.date.timestamp()))
                    filled += 1
                    break
        except Exception as e:
            log.warning("svitlobot backfill %s: %r", username, e)
    log.info("svitlobot backfill: %d/%d каналів зі статусом", filled, len(entities))


async def _on_svb_post(event):
    text = event.raw_text or ""
    status = _parse_svb_msg(text)
    if not status:
        return
    username = _svb_id_map.get(event.chat_id)
    if not username:
        return
    info = _svb_map.get(username, {})
    await db.svitlobot_tg_record(
        username, info.get("provider"), info.get("grp"),
        status, int(event.date.timestamp()))
    log.info("svitlobot %s: %s", username, status)


async def main():
    svb_channels = _load_svb_channels()
    if not (API_ID and API_HASH and (CHANNELS or CHATS or svb_channels)):
        raise SystemExit("Заповни API_ID, API_HASH і CHANNELS/CHATS у .env")
    await db.init()
    client = TelegramClient(os.getenv("SESSION_PATH", "userbot"), API_ID, API_HASH)
    await client.start()

    await client.get_dialogs()  # щоб чати без @username знаходились по ID
    if "--list" in sys.argv:
        async for d in client.iter_dialogs():
            if d.is_group or d.is_channel:
                print(f"{d.id:>16}  {d.name}")
        return

    async def refresh_groups():
        """Нові черги (14.1, 18.1…) бот бачить у даних ДТЕК/YASNO — підтягуємо їх для розбору текстів."""
        while True:
            await asyncio.sleep(600)
            try:
                await db.load_known_groups()
            except Exception as e:
                log.warning("черги з БД: %r", e)

    asyncio.create_task(refresh_groups())
    channels, discussions = await resolve(client, CHANNELS)
    await backfill(client, channels)
    user_chats = discussions
    for c in CHATS:
        if ent := await get_chat(client, c):
            if all(ent.id != x.id for x in user_chats):
                user_chats.append(ent)

    async def on_post(event):
        await handle_post(event.raw_text or "")

    async def on_user_msg(event):
        msg = event.message
        if msg.fwd_from or not isinstance(msg.from_id, PeerUser):  # копії постів каналу, адміни від імені каналу
            return
        reply_raw = None
        if msg.reply_to and getattr(msg.reply_to, "reply_to_msg_id", None):
            try:  # «+» / «у меня тоже» / «а нам не дали» — сенс і група з повідомлення, на яке відповіли
                parent = await event.get_reply_message()
                if parent and isinstance(parent.from_id, PeerUser) and not parent.fwd_from:
                    reply_raw = parent.raw_text
            except Exception as e:
                log.debug("reply fetch failed: %r", e)
        res = parse_user(event.raw_text or "", reply_raw)
        if not res:
            return
        try:  # вулиця з повідомлення -> черга за довідником (і замість старого номера на кшталт 1.2)
            res = await chat_streets.apply(res, event.raw_text or "")
        except Exception as e:
            log.warning("вулиця з чату: %r", e)
        chat = getattr(event.chat, "title", "") or ""
        # автора НЕ зберігаємо — лише солоний хеш, щоб рахувати різних людей
        who = hashlib.sha256(f"{API_HASH}:{msg.from_id.user_id}".encode()).hexdigest()[:12]
        if not await db.add_chat_msg(
            chat, event.raw_text, res["district"], res["event"], res["groups"], res["street"], who, res["provider"]
        ):
            log.info("USER повтор (не рахуємо) | %s", event.raw_text[:60])
            return
        log.info("USER %s %s %s | %s", res["event"], res["groups"], res["street"] or "", event.raw_text[:60])

    if channels:
        client.add_event_handler(on_post, events.NewMessage(chats=channels))
    if user_chats:
        client.add_event_handler(on_user_msg, events.NewMessage(chats=user_chats))

    svb_entities = []
    if svb_channels:
        svb_entities = await _join_svb_channels(client, svb_channels)
        if svb_entities:
            await _backfill_svb(client, svb_entities)
            client.add_event_handler(_on_svb_post, events.NewMessage(chats=svb_entities))

    log.info("Слухаю: %d каналів, %d чатів, %d svitlobot", len(channels), len(user_chats), len(svb_entities))
    await client.run_until_disconnected()


if __name__ == "__main__":
    asyncio.run(main())
