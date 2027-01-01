import asyncio
import time
from datetime import datetime
from html import escape

import json
import re
import logging

import httpx
from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (BufferedInputFile, CallbackQuery, InlineQuery, InputMediaPhoto, Message,
                           ReplyKeyboardRemove)

import card
import cek_site
import db
import diagnose
import directory_refresh
import dtek_http
import dtek_site
import groups as G
import honest
import keyboards as kb
import live
import nearby
import newyear
import stats
from address import (norm_house, other_town, parse_text_address, reverse_geocode, street_core, street_matches,
                     street_options, street_type)
from parse import clean_chat_text
from providers import get_schedule_days
from config import ADMIN_IDS, GAMES_URL, TZ
from render import caption_fits, day_image, day_text, now_h, svitlofor_image
from status import _site_group, check_due, dark_now, emergency_today, house_block, house_seen, verdict

log = logging.getLogger(__name__)

router = Router()


@router.callback_query.outer_middleware()
async def ack_early(handler, event: CallbackQuery, data):
    """Відповідаємо на натискання одразу: Telegram чекає ≤15 с, а «Зараз» / «Графік» буває довше (YASNO, сайт).
    Без цього — «query is too old» у логах і «годинник» на кнопці."""
    live.stop(event.message)  # у цьому повідомленні зараз буде інший екран
    await _ack(event)
    return await handler(event, data)


async def _ack(cb: CallbackQuery):
    try:
        await cb.answer()
    except Exception:  # уже відповіли / застаріло — не важливо
        pass

MENU_TEXT = "⚡ <b>Світло Дніпро</b>\n{prov} · група <b>{grp}</b>\n\nОбери, що показати:"
PICK_TEXT = (
    "🏢 Обери свого <b>постачальника</b> (ДТЕК чи ЦЕК — є в рахунку за світло),\n"
    "🔢 потім свою <b>групу</b> відключень.\n\n"
    "Зараз: <b>{prov}</b>"
)
CHANNEL_NOTE = "\n\nℹ️ Графіка поки немає і в Telegram-каналах."
ICON = {"on": "💡", "off": "🕯"}


def _prov(u: dict) -> str:
    return u.get("provider") or "dtek"


def _pname(u: dict) -> str:
    return db.PROVIDER_NAME[_prov(u)]


def _no_queue(u: dict) -> bool:
    """Будинок ДТЕК без черги: адреса є, групи немає — стежимо за самим будинком."""
    return not u.get("grp") and bool(u.get("street")) and bool(u.get("house"))


def _menu_text(u: dict) -> str:
    if _no_queue(u):
        return (f"⚡ <b>Світло Дніпро</b>\n{_pname(u)} · 🏠 {escape(u['street'])}, {escape(u['house'])} (без черги)\n\n"
                "Обери, що показати:")
    return MENU_TEXT.format(prov=_pname(u), grp=" + ".join(db.user_groups(u)) or "—")


async def _me(ev) -> dict:
    """Адреса, яку людина зараз дивиться (їх може бути кілька, див. places.py)."""
    return await db.place_current(ev.from_user.id)


async def _tabs(u: dict) -> dict:
    """Перемикач адрес для клавіатури екрана."""
    return {"places": await db.places(u["uid"]), "cur": u["id"]}


async def _whose(u: dict) -> str:
    """«<b>💼 Робота</b>» першим рядком екрана — лише коли адрес кілька."""
    several = len({u["id"], *(x["id"] for x in await db.places(u["uid"]))}) > 1
    return f"<b>{escape(db.label(u))}</b>\n" if several else ""


async def _pick_text(u: dict, prov: str = "") -> str:
    return await _whose(u) + PICK_TEXT.format(prov=prov or _pname(u))


def place_line(u: dict) -> str:
    """«вул. Соколина, 14 · ДТЕК 5.1»."""
    grps = " + ".join(db.user_groups(u))
    addr = f"{escape(u['street'])}, {escape(u['house'])}" if u.get("street") and u.get("house") else ""
    if u.get("addr_q") and not addr:
        addr = "⏳ " + escape(u["addr_q"].replace("|", ", "))
    return " · ".join(x for x in (addr, f"{_pname(u)} {grps}" if grps else "без черги" if addr else "") if x)


async def _menu(uid: int) -> str:
    places = await db.places(uid)
    if len(places) < 2:
        return _menu_text(places[0] if places else await db.get_user(uid))
    lines = [f"<b>{escape(db.label(u))}</b>: {place_line(u)}" for u in places]
    return "⚡ <b>Світло Дніпро</b>\n\n" + "\n".join(lines) + "\n\nОбери, що показати:"


async def edit(cb: CallbackQuery, text: str, markup):
    """-> повідомлення, де тепер цей екран."""
    if _has_photo(cb):  # з картинки графіка — на текстовий екран: фото в текст не перетворити, шлемо нове
        return await _replace(cb, cb.message.answer(text, reply_markup=markup, disable_web_page_preview=True))
    try:
        await cb.message.edit_text(text, reply_markup=markup, disable_web_page_preview=True)
    except TelegramBadRequest as e:
        if "not modified" not in str(e):
            raise
    await _ack(cb)
    return cb.message


def _has_photo(cb: CallbackQuery) -> bool:
    return isinstance(getattr(cb.message, "photo", None), list)  # у Telegram — список розмірів фото або None


async def _replace(cb: CallbackQuery, send):
    """Нове повідомлення замість поточного (тексту на фото чи навпаки): спершу шлемо, потім прибираємо старе."""
    msg = await send
    try:
        await cb.message.delete()
    except TelegramBadRequest:
        pass  # старше 48 год — Telegram не дає видалити; лишається вище в чаті
    await _ack(cb)
    return msg


async def edit_photo(cb: CallbackQuery, png: bytes, caption: str, markup):
    """Екран з картинкою (графік). Якщо картинки немає чи підпис задовгий — звичайний текст."""
    photo = BufferedInputFile(png, "grafik.png")
    if not _has_photo(cb):
        await _replace(cb, cb.message.answer_photo(photo, caption=caption, reply_markup=markup))
        return
    try:
        await cb.message.edit_media(InputMediaPhoto(media=photo, caption=caption), reply_markup=markup)
    except TelegramBadRequest as e:
        if "not modified" not in str(e):
            raise
    await _ack(cb)


def _is_admin(user) -> bool:
    return bool(user) and user.id in ADMIN_IDS


def _stats_kb():
    from aiogram.utils.keyboard import InlineKeyboardBuilder

    b = InlineKeyboardBuilder()
    b.button(text="🔄 Оновити", callback_data="adm:stats")
    b.button(text="🗂 Довідник адрес", callback_data="adm:db")
    b.button(text="🛠 Адмінка", callback_data="au:home:0::all:0")
    b.adjust(1)
    return b.as_markup()


async def _db_kb():
    from aiogram.utils.keyboard import InlineKeyboardBuilder

    st = await directory_refresh.state()
    running = bool(st and st.get("running"))
    b = InlineKeyboardBuilder()
    if running:
        other = "fast" if st.get("pace") == "slow" else "slow"
        b.button(text="⏹ Зупинити", callback_data="adm:db:stop")
        b.button(text=f"⏩ Темп: {directory_refresh.PACE_NAME[other]}", callback_data=f"adm:db:start:{other}")
    else:
        b.button(text="🔄 Оновити довідник (повільно, ~12 год)", callback_data="adm:db:start:slow")
        b.button(text="🐇 Оновити швидше (~4 год)", callback_data="adm:db:start:fast")
    b.button(text="↻ Статус", callback_data="adm:db")
    b.adjust(1)
    return b.as_markup()


@router.message(Command("db"), F.from_user.id.in_(ADMIN_IDS))
async def db_cmd(m: Message):
    """Довідник адрес ДТЕК: стан і оновлення прямо на сервері (з телефона). Лише для адміна."""
    await m.answer(await directory_refresh.report(), reply_markup=await _db_kb())


@router.callback_query(F.data.startswith("adm:db"), F.from_user.id.in_(ADMIN_IDS))
async def db_action(cb: CallbackQuery):
    parts = cb.data.split(":")
    if parts[2:3] == ["stop"]:
        await directory_refresh.stop()
    elif parts[2:3] == ["start"] and parts[3:4] and parts[3] in directory_refresh.PACES:
        await directory_refresh.start(parts[3])
    await edit(cb, await directory_refresh.report(), await _db_kb())


@router.message(Command("db"))
async def db_denied(m: Message):
    log.warning("/db від чужого користувача %s", m.from_user.id if m.from_user else None)  # відповіді немає


@router.message(Command("stats"), F.from_user.id.in_(ADMIN_IDS))
async def stats_cmd(m: Message):
    """Лише для адміна. Усім іншим — тиша: команда ніби не існує (див. фільтр вище і handler нижче)."""
    await m.answer(await stats.build(), reply_markup=_stats_kb())


@router.callback_query(F.data == "adm:stats", F.from_user.id.in_(ADMIN_IDS))
async def stats_refresh(cb: CallbackQuery):
    await edit(cb, await stats.build(), _stats_kb())


@router.message(Command("stats"))
async def stats_denied(m: Message):
    log.warning("/stats від чужого користувача %s", m.from_user.id if m.from_user else None)  # відповіді немає


GAME_ARG = "g_"  # t.me/bot?start=g_<код> — друг кличе за стіл (games/)
GAME_TEXT = "🎲 <b>Тебе кличуть зіграти</b>\nДруг уже за столом і чекає 👇"
SRC_NEW_SEC = 600  # мітку /start пишемо лише новій людині: щойно створена, групу ще не обирала


async def _remember_src(u: dict, text: str | None):
    """t.me/bot?start=ads → «/start ads»: запам'ятовуємо, звідки прийшла нова людина (для /stats)."""
    parts = (text or "").split(maxsplit=1)
    src = re.sub(r"[^\w-]", "", parts[1])[:32] if len(parts) > 1 else ""
    src = "game" if src.startswith(GAME_ARG) else src  # код партії щоразу інший
    if src and not u.get("src") and not u.get("grp") and time.time() - (u.get("created") or 0) < SRC_NEW_SEC:
        await db.set_user(u["id"], src=src)
        u["src"] = src


@router.message(CommandStart())
@router.message(Command("menu"))
async def start(m: Message, state: FSMContext):
    await state.clear()
    u = await db.get_user(m.from_user.id)
    await _remember_src(u, m.text)
    if u.get("blocked"):
        await db.set_user(u["id"], blocked=0)  # пише нам — отже, розблокував
    await db.place_current(u["id"])  # адресу, яку почали додавати й кинули, прибираємо
    if not await db.places(u["id"]):
        await _hello(m, state)
    elif not u["grp"] and not _no_queue(u):
        await m.answer(await _pick_text(u), reply_markup=kb.groups_kb(None, _prov(u)))
    else:
        await m.answer(await _menu(u["id"]), reply_markup=kb.main_menu(gift=newyear.menu_on(), games=True))
    arg = (m.text or "").partition(" ")[2].strip()
    if GAMES_URL and re.fullmatch(GAME_ARG + r"[0-9a-f]{10}", arg):
        await m.answer(GAME_TEXT, reply_markup=kb.game_invite_kb(arg.removeprefix(GAME_ARG)))
    if newyear.menu_on() and (m.text or "").split()[1:] == [newyear.SRC]:  # друг переслав передбачення
        await m.answer(newyear.TEASER, reply_markup=newyear.open_kb())
    if not u["notify_on"] and not u.get("self_off") and (m.text or "").startswith("/start"):
        # давній запис: раніше блокування бота теж ставило notify_on=0 — чи це вибір людини, не знаємо, тож питаємо
        await m.answer(PUSH_OFF_TEXT, reply_markup=kb.push_on_kb())


HELLO_TEXT = (
    "👋 <b>Привіт! Я стежу за світлом у Дніпрі.</b>\n\n"
    "Попереджу перед відключенням, напишу, коли світло зникне, до котрої години, і коли його дадуть.\n\n"
    "🏠 <b>Скажи, де ти живеш</b>, і я стежитиму саме за твоїм будинком. Групу визначу сам.\n\n"
    "✍️ Напиши адресу, напр. <i>Яворницького 3</i>\n"
    "📍 або надішли геопозицію кнопкою внизу, коли ти вдома. Я перепитаю, чи правильно визначив будинок.\n\n"
    "🔒 Координати не зберігаю, лише вулицю й номер будинку."
)


async def _hello(m: Message, state: FSMContext):
    """Нова людина: одразу просимо адресу (текстом чи геопозицією), група вручну — запасний шлях."""
    await state.set_state(Addr.waiting)
    await m.answer(HELLO_TEXT, reply_markup=kb.location_kb(new=True))


PUSH_OFF_TEXT = "🔕 Сповіщення зараз вимкнені: я не напишу, коли вимикатимуть чи даватимуть світло."


@router.callback_query(kb.Toggle.filter(F.what == "push_on"))
async def push_on(cb: CallbackQuery, callback_data: kb.Toggle):
    await db.set_user(cb.from_user.id, notify_on=1, self_off=0, blocked=0)
    await edit(cb, "🔔 Сповіщення увімкнено. Налаштувати їх можна в «⚙️ Налаштування».", kb.main_menu())


@router.callback_query(kb.SetProvider.filter())
async def set_provider(cb: CallbackQuery, callback_data: kb.SetProvider):
    pid = (await db.place_target(cb.from_user.id))["id"]
    await db.set_user(pid, provider=callback_data.code, grp_extra="")
    u = await db.get_user(pid)
    await edit(cb, await _pick_text(u), kb.groups_kb(u["grp"], _prov(u)))


@router.callback_query(kb.SetGroup.filter())
async def set_group(cb: CallbackQuery, callback_data: kb.SetGroup, state: FSMContext):
    prov, _, code = callback_data.code.rpartition("-")  # «cek-5.1» — кнопка каже й постачальника
    if not G.is_group(code) or prov not in ("", *db.PROVIDERS):  # підроблена кнопка — ігноруємо
        await _ack(cb)
        return
    G.register([code])
    pid = (await db.place_target(cb.from_user.id))["id"]
    # обрав сам — інші черги будинку прибираємо; якщо обрав одну з черг свого будинку, сайт її не перепише
    await db.set_user(pid, grp=code, grp_extra="", **({"provider": prov} if prov else {}))
    await db.kv_set(f"grp_pin:{pid}", "1")
    await state.clear()
    await edit(cb, await _menu(cb.from_user.id), kb.main_menu())


@router.callback_query(kb.Nav.filter(F.to == "menu"))
async def menu(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    await _me(cb)
    await edit(cb, await _menu(cb.from_user.id), kb.main_menu(gift=newyear.menu_on(), games=True))


@router.callback_query(kb.Nav.filter(F.to == "groups"))
async def groups(cb: CallbackQuery):
    u = await db.place_target(cb.from_user.id)
    await edit(cb, await _pick_text(u), kb.groups_kb(u["grp"], _prov(u), back=True))


async def _need_group(cb: CallbackQuery):
    u = await _me(cb)
    if not u["grp"]:
        await edit(cb, await _pick_text(u), kb.groups_kb(None, _prov(u)))
        return None
    return u


@router.callback_query(kb.Nav.filter(F.to == "sched"))
async def sched(cb: CallbackQuery, callback_data: kb.Nav):
    if not (u := await _need_group(cb)):
        return
    day = "tomorrow" if callback_data.arg.partition("-")[0] == "tomorrow" else "today"
    title = "Сьогодні" if day == "today" else "Завтра"
    em = await emergency_today(u["grp"], _prov(u)) if day == "today" else None
    schedule = (await get_schedule_days(_prov(u)))[day]
    slots = schedule.groups.get(u["grp"])
    png = day_image(slots, now_h() if day == "today" else None, title, u["grp"])
    text = await _whose(u) + f"🏢 {_pname(u)}\n" + day_text(u["grp"], slots, title)
    for g in db.user_groups(u)[1:]:  # інші черги будинку — текстом під картинкою першої
        text += "\n\n" + day_text(g, schedule.groups.get(g), title, grid=True)
    if em:  # графік показуємо завжди, але з попередженням, що під час екстрених він може не діяти
        text = f"{em}\n\n" + text
    if slots and await db.get_emergency(_prov(u)):
        text += "\n\n⚠️ Зараз діють екстрені — графік на завтра діятиме, якщо їх скасують."
    if slots and not em and (fact := await honest.summary(_prov(u), u["grp"])):
        text += f"\n\n{fact}"
    if slots is not None and (label := schedule.label()):
        text += f"\n\n{label}"
    elif slots is None and schedule.emergency:
        text += "\n\n🚨 За даними YASNO діють екстрені відключення."
    elif slots is None and schedule.source == "channel":
        text += CHANNEL_NOTE
    if png and caption_fits(text):
        await edit_photo(cb, png, text, kb.sched_kb(day, **await _tabs(u)))
        return
    # без картинки (чи підпис задовгий для фото) — текстом, зі смужкою з квадратиків
    grid = day_text(u["grp"], slots, title, grid=True)
    await edit(cb, text.replace(day_text(u["grp"], slots, title), grid, 1), kb.sched_kb(day, **await _tabs(u)))


def _crowd_line(stats: dict, chat: dict | None = None) -> str:
    chat = chat or {}
    off, on = stats.get("off", 0) + chat.get("off", 0), stats.get("on", 0) + chat.get("on", 0)
    if not off and not on:
        return "👥 Звітів від людей за 30 хв немає"
    return f"👥 Люди за 30 хв (бот + чати): 🕯 нема — {off}, 💡 є — {on}"


def _ago(ts: int) -> str:
    m = (int(time.time()) - ts) // 60
    return f"{m} хв тому" if m < 60 else f"{m // 60} год {m % 60} хв тому"


@router.callback_query(kb.Nav.filter(F.to == "now"))
async def now(cb: CallbackQuery, callback_data: kb.Nav | None = None):
    began = live.mark()
    arg, pid = kb.split_place(callback_data.arg if callback_data else "", cb.from_user.id)
    if arg == "new":  # з пушу: пуш лишаємо, «Зараз» — окремим повідомленням про адресу цього пуша
        await db.place_open(cb.from_user.id, pid)

        async def edit(cb, text, markup):
            msg = await cb.message.answer(text, reply_markup=markup, disable_web_page_preview=True)
            await _ack(cb)
            return msg
    else:
        edit = globals()["edit"]
    u = await _me(cb)
    if not _no_queue(u) and not (u := await _need_group(cb)):
        return
    is_admin = cb.from_user.id in ADMIN_IDS
    asked = int(time.time())
    due = await check_due(u)
    msg = await edit(cb, *await _now_screen(u, is_admin, ask=True))
    if not due:
        return

    async def ready() -> bool:
        x = await db.get_user(u["id"])
        return not x or (await house_seen(x) or {}).get("ts", 0) >= asked or await dtek_site.site_blocked()

    async def render():
        x = await db.get_user(u["id"])
        return await _now_screen(x, is_admin) if x and (x["grp"] or _no_queue(x)) else None

    live.watch(getattr(cb, "bot", None), msg, began, ready, render)  # сайт відповість — екран оновиться сам


async def _now_screen(u: dict, is_admin: bool, ask: bool = False) -> tuple:
    """«⚡ Зараз» для адреси u -> (текст, кнопки). ask — людина сама відкрила: старі дані просимо перевірити."""
    whose, tabs = await _whose(u), await _tabs(u)
    tabs["dark"] = {x["id"] for x in tabs["places"] if x["id"] != u["id"] and await _dark(x)}
    if _no_queue(u):  # будинок без черги: лише те, що сайт ДТЕК каже про сам будинок
        clock = datetime.now(TZ).strftime("%H:%M")
        text = whose + f"⚡ <b>{_pname(u)} · будинок без черги</b> · {clock}\n\n{await house_block(u, ask=ask)}"
        return text, kb.now_kb(admin=is_admin, ask_dark="🔴" not in text, **tabs)
    clock = datetime.now(TZ).strftime("%H:%M")
    grps = db.user_groups(u)
    text = whose + f"⚡ <b>{_pname(u)} · {'група' if len(grps) == 1 else 'групи'} {' + '.join(grps)}</b> · {clock}\n\n"
    house = await house_block(u, ask=ask)  # найточніше — що сайт ДТЕК каже саме про твій будинок
    if len(grps) == 1:
        if house:
            text += f"{house}\n\n" + await verdict(u["grp"], _prov(u), brief=True)  # група — коротко, другорядне
        else:
            text += await verdict(u["grp"], _prov(u))
        return text, kb.now_kb(await _outages_count(u), admin=is_admin, ask_dark="🔴" not in text, **tabs)
    # кілька черг будинку: кожна — однаковим коротким блоком; «у місті екстрені» — один раз унизу
    blocks, city = [], ""
    for g in grps:
        lines = (await verdict(g, _prov(u), brief=True)).split("\n")
        city = next((x for x in lines if x.startswith(CITY_EM_LINE)), city)
        blocks.append("\n".join(x for x in lines if not x.startswith(CITY_EM_LINE)))
    text += (f"{house}\n\n" if house else "") + "\n\n".join(blocks) + "\n\n" + MULTI_WHY
    if city:
        text += f"\n\n{city}"
    return text, kb.now_kb([(g, await _outages_count(u, g)) for g in grps], admin=is_admin,
                           ask_dark="🔴" not in text, **tabs)


async def _dark(u: dict) -> bool:
    """Чи темно за іншою адресою людини — позначка 🕯 на її кнопці."""
    try:
        sch = {day: d.groups for day, d in (await get_schedule_days(_prov(u))).items()}
        return bool(u["grp"]) and (await dark_now(u, u["grp"], sch))[0]
    except Exception:  # позначка — не привід зламати «Зараз»
        log.exception("чи темно: %s", u["id"])
        return False


CITY_EM_LINE = "🚨 У Дніпрі екстрені"
MULTI_WHY = ("<i>❓ Чому дві групи? На сайті ДТЕК твій будинок записаний одразу в кількох чергах: великі будинки "
             "часто живляться кількома лініями — різні під'їзди чи частини будинку від різних. Котрий під'їзд у якій "
             "черзі, ДТЕК не вказує, тож я стежу за всіма й попереджаю про кожну. Знаєш свою — обери її в "
             "⚙️ Налаштування → група, і я лишу тільки її.</i>")


async def _outages_count(u: dict, grp: str | None = None) -> int:
    grp = grp or u.get("grp")
    if _prov(u) != "dtek" or not grp:
        return 0
    s = await _site_group(grp, datetime.now(TZ)) or {}
    return int(s.get("out", s.get("off")) or 0)


OUTAGES_MAX = 3800  # ліміт Telegram — 4096 символів


def outages_text(grp: str, houses: list, now: datetime) -> str:
    """Вулиці групи без світла за сайтом ДТЕК (без номерів будинків): найбільші першими."""
    head = f"🏠 <b>Група {grp}: адреси без світла</b> · {now:%H:%M}\n"
    if not houses:
        return head + "\nЗа сайтом ДТЕК зараз усі відомі адреси групи зі світлом ✅"
    by: dict[tuple, list[str]] = {}
    for h in houses:
        why = "екстрене" if h.kind == "emergency" else dtek_site.reason(h)
        by.setdefault((h.street, why, dtek_site.short_dt(h.end)), []).append(h.num)
    total = len(houses)
    lines = [head + f"Всього <b>{total}</b> адрес на {len({k[0] for k in by})} вулицях\n"]  # далі — лише вулиці
    shown = 0
    for (street, why, end), nums in sorted(by.items(), key=lambda x: (-len(x[1]), x[0][0])):
        till = f" до {end}" if end else ""
        line = f"📍 <b>{escape(street)}</b> — {len(nums)} буд. · {escape(why)}{till}"
        if sum(len(x) for x in lines) + len(line) > OUTAGES_MAX:
            lines.append(f"… і ще {total - shown} адрес")
            break
        lines.append(line)
        shown += len(nums)
    lines.append("\n<i>Дані сайту ДТЕК: бот по колу перевіряє всі вулиці міста.</i>")
    return "\n".join(lines)


@router.callback_query(kb.Nav.filter(F.to == "outages"))
async def outages(cb: CallbackQuery, callback_data: kb.Nav | None = None):
    if not (u := await _need_group(cb)):
        return
    arg = callback_data.arg if callback_data else ""
    grp = arg if arg in db.user_groups(u) else u["grp"]  # будинок з кількома чергами — та, що натиснули
    houses = await dtek_site.group_outages(grp) if _prov(u) == "dtek" else []
    b = kb.InlineKeyboardBuilder()
    b.button(text="🔄 Оновити", callback_data=kb.Nav(to="outages", arg=arg))
    b.button(text="⚡ Зараз", callback_data=kb.Nav(to="now"))
    b.adjust(2)
    await edit(cb, outages_text(grp, houses, datetime.now(TZ)), b.as_markup())


@router.callback_query(kb.Nav.filter(F.to == "svitlofor"))
async def svitlofor(cb: CallbackQuery):
    if cb.from_user.id not in ADMIN_IDS:
        await _ack(cb)
        return
    if not (u := await _need_group(cb)):
        return
    grp, prov = u["grp"], _prov(u)
    now = datetime.now(TZ)
    site = json.loads(await db.kv_get(f"site_grp:{grp}") or "null")
    import svitlobot
    sensors = await svitlobot.group_state(prov, grp)
    png = svitlofor_image(grp, site, sensors, now)
    b = kb.InlineKeyboardBuilder()
    b.button(text="🔄 Оновити", callback_data=kb.Nav(to="svitlofor"))
    b.button(text="⚡ Зараз", callback_data=kb.Nav(to="now"))
    b.adjust(2)
    if png:
        photo = BufferedInputFile(png, "svitlofor.png")
        await _replace(cb, cb.message.answer_photo(photo, reply_markup=b.as_markup()))
    else:
        await edit(cb, f"🚦 Група <b>{grp}</b>: немає даних для світлофора", b.as_markup())


@router.callback_query(kb.Nav.filter(F.to == "chats"))
async def chats(cb: CallbackQuery):
    if not (u := await _need_group(cb)):
        return
    p, g = _prov(u), u["grp"]
    head = await _whose(u) + f"💬 <b>Що пишуть про {_pname(u)} {g}</b> <i>(не перевірено)</i>\n\n"
    c = (await db.chat_stats(provider=p)).get(g)
    if c:
        head += f"За 30 хв пишуть (людей): 💡 «є» — {c.get('on', 0)}, 🕯 «нема» — {c.get('off', 0)}\n\n"
    # «+» / «++» у відповідь на чуже — у підрахунку людей є, а в стрічці без контексту лише заважають
    msgs = [r for r in await db.recent_chat_msgs(g, p) if re.search(r"\w", clean_chat_text(r["text"]))]
    if not msgs:
        text = head + f"За останні 2 год про групу {g} ніхто не писав."
    else:
        lines = []
        for r in msgs:
            place = " · ".join(x for x in (r["district"] or "", _street_label(r.get("street") or "")) if x)
            lines.append(
                f"{ICON.get(r['event'], '❔')} {_ago(r['ts'])}{f' · <b>{escape(place)}</b>' if place else ''}\n"
                f"<i>{escape(clean_chat_text(r['text'])[:120])}</i>"
            )
        text = head + "\n".join(lines)
    await edit(cb, text[:4000], kb.simple_kb("chats", **await _tabs(u)))


def _street_label(street: str) -> str:
    """«Шевченка» -> «вул. Шевченка»; назва з довідника ДТЕК уже з типом («вул. Солончакова») — як є."""
    if not street:
        return ""
    typed = street_type(street) or re.match(r"^[а-яіїєґ]+[./-]", street)  # «с-т Тополь», «ж/м Тополя-1»
    return street if typed else f"вул. {street}"


async def _need_place(cb: CallbackQuery) -> dict | None:
    """Людина з групою або з адресою будинку без черги; інакше — екран вибору групи."""
    u = await _me(cb)
    return u if _no_queue(u) else await _need_group(cb)


@router.callback_query(kb.Nav.filter(F.to == "report"))
async def report_menu(cb: CallbackQuery):
    if not (u := await _need_place(cb)):
        return
    if _no_queue(u):
        head, crowd = f"🏠 {escape(u['street'])}, {escape(u['house'])}", ""
    else:
        head = f"{_pname(u)} · група <b>{u['grp']}</b>"
        crowd = f"{_crowd_line(await db.report_stats(u['grp'], provider=_prov(u)))}\n\n"
    text = (f"{await _whose(u)}🙋 <b>Як у тебе зараз?</b> · {head}\n\n{crowd}"
            "Нема світла — натисни, і я пошукаю причину й підкажу, що робити.")
    await edit(cb, text, kb.report_kb(**await _tabs(u)))


@router.callback_query(kb.Report.filter())
async def report(cb: CallbackQuery, callback_data: kb.Report):
    if not (u := await _need_place(cb)):
        return
    # без черги теж записуємо: звіт бачать сусіди з того самого будинку
    await db.add_report(u["id"], u["grp"] or "", callback_data.status, _prov(u))
    crowd = _crowd_line(await db.report_stats(u["grp"], provider=_prov(u))) if u["grp"] else ""
    if await card.on(u["id"]):
        if callback_data.status == "off":
            await card.open_self(cb.bot, u["id"], None if _has_photo(cb) else cb.message.message_id)
            try:
                await cb.answer("🕯 Записав. Стежу за твоїм світлом")
            except Exception:  # збирали картку довго — Telegram уже не чекає
                pass
            return
        await card.said_on(cb.bot, u["id"])
    if callback_data.status == "off":  # «у всіх є, а в мене нема» — пояснюємо, чому
        d = await diagnose.diagnose(u)
        text = f"🔎 <b>Чому нема світла</b> · {datetime.now(TZ):%H:%M}\n\n{d.text}" + (f"\n\n{crowd}" if crowd else "")
        await edit(cb, text, kb.diag_kb(d.ask))
        return
    await edit(cb, f"✅ Дякую! Записав: {ICON[callback_data.status]}\n\n{crowd}".rstrip(), kb.report_kb(**await _tabs(u)))


@router.callback_query(kb.CardBtn.filter())
async def card_button(cb: CallbackQuery, callback_data: kb.CardBtn):
    """Кнопки живої картки (card.py)."""
    a, pid = kb.split_place(callback_data.a, cb.from_user.id)
    u = await db.place_open(cb.from_user.id, pid)  # чужу чи видалену адресу не відкриє — буде перша
    uid = u["id"]
    if a == "on":
        await db.add_report(uid, u["grp"] or "", "on", _prov(u))
        await card.said_on(cb.bot, uid)
    elif a == "still":
        await db.add_report(uid, u["grp"] or "", "off", _prov(u))
        await card.still_dark(cb.bot, uid, cb.message.message_id)
    elif a == "more":
        await card.toggle_more(cb.bot, uid)
    elif a in ("yes", "no"):
        if a == "yes":
            await db.del_report(uid)  # вибитий автомат — не відключення групи, сусідів не лякаємо
        await card.stairs(cb.bot, uid, a)
    await _ack(cb)


@router.callback_query(kb.Stairs.filter())
async def stairs(cb: CallbackQuery, callback_data: kb.Stairs):
    """Відповідь «чи є світло в під'їзді»: є — справа у квартирі, нема — у будинку чи лінії."""
    if not (u := await _need_place(cb)):
        return
    if callback_data.v == "yes":
        await db.del_report(u["id"])  # вибитий автомат — не відключення групи, сусідів не лякаємо
        await edit(cb, diagnose.FLAT_TEXT, kb.diag_kb(False))
        return
    url = cek_site.CEK_URL if _prov(u) == "cek" else dtek_site.PAGE_URL
    await edit(cb, diagnose.house_text(u), kb.claim_kb(diagnose.claim(u), url, _pname(u)))


SETTINGS_TEXT = "⚙️ <b>Налаштування</b>\n\nЗа скільки хвилин попереджати про відключення:"


@router.callback_query(kb.Nav.filter(F.to == "settings"))
async def settings(cb: CallbackQuery):
    await _me(cb)
    await _settings(cb)


async def _settings(cb: CallbackQuery, note: str = ""):
    uid = cb.from_user.id
    await edit(cb, SETTINGS_TEXT + note, kb.settings_kb(await db.get_user(uid), len(await db.places(uid))))


@router.callback_query(kb.Notify.filter())
async def notify(cb: CallbackQuery, callback_data: kb.Notify):
    u = await db.get_user(cb.from_user.id)
    if callback_data.value == 0:
        on = not (u["notify_on"] and not u.get("blocked"))
        await db.set_user(cb.from_user.id, notify_on=int(on), self_off=int(not on), blocked=0)
    else:
        await db.set_user(cb.from_user.id, notify_min=callback_data.value, notify_on=1, self_off=0, blocked=0)
    await _settings(cb)


@router.callback_query(kb.Toggle.filter(F.what.in_({"quiet", "digest"})))
async def toggle(cb: CallbackQuery, callback_data: kb.Toggle):
    """🌙 тихі години (вночі — лише аварія в самому будинку) і ☀️ ранкове зведення."""
    u = await db.get_user(cb.from_user.id)
    await db.set_user(cb.from_user.id, **{callback_data.what: 0 if u.get(callback_data.what) else 1})
    await _settings(cb)


NOTIF_TEXT = (
    "🎛 <b>Які сповіщення надсилати</b>\n\n"
    "Натисни, щоб вимкнути або ввімкнути. Наприклад, вимкни «🕯 Коли вимикають» — і бот писатиме лише, "
    "коли світло дали.\n\n"
    "<i>Відключення, продовження й «дали» — одним повідомленням, яке оновлюється без зайвого звуку.</i>"
)


@router.callback_query(kb.Nav.filter(F.to == "notif"))
async def notif(cb: CallbackQuery):
    await edit(cb, NOTIF_TEXT, kb.notif_kb(await db.get_user(cb.from_user.id)))


@router.callback_query(kb.Toggle.filter(F.what == "evening_off"))
async def evening_off(cb: CallbackQuery, callback_data: kb.Toggle):
    u = await db.get_user(cb.from_user.id)
    mute = set(filter(None, (u.get("mute") or "").split(","))) | {"evening"}
    await db.set_user(cb.from_user.id, mute=",".join(sorted(mute)))
    await edit(cb, "🔕 Більше не писатиму ввечері про завтра.\nПовернути: «⚙️ Налаштування» → «🎛 Які сповіщення надсилати».",
               kb.main_menu())


@router.callback_query(kb.Toggle.filter(F.what == "news_off"))
async def news_off(cb: CallbackQuery):
    """Кнопка під розсилкою: саму розсилку не чіпаємо, відповідаємо окремо."""
    u = await db.get_user(cb.from_user.id)
    mute = set(filter(None, (u.get("mute") or "").split(","))) | {"news"}
    await db.set_user(cb.from_user.id, mute=",".join(sorted(mute)))
    await cb.message.answer("🔕 Новин більше не надсилатиму, про світло писатиму як завжди.\n"
                            "Повернути: «⚙️ Налаштування» → «🎛 Які сповіщення надсилати».", reply_markup=kb.main_menu())


@router.callback_query(kb.Toggle.filter(F.what.startswith("m_")))
async def toggle_mute(cb: CallbackQuery, callback_data: kb.Toggle):
    code = callback_data.what[2:]
    known = {c for c, _ in kb.NOTIF_TOPICS + kb.NOTIF_DIRS}
    if code not in known:
        await _ack(cb)
        return
    u = await db.get_user(cb.from_user.id)
    mute = set(filter(None, (u.get("mute") or "").split(","))) & known
    mute ^= {code}
    if {"off", "on"} <= mute:  # і «вимикають», і «дають» вимкнено — це просто «сповіщення вимк»
        mute.discard("off" if code == "on" else "on")
        await cb.answer("Хоч щось лишимо: щоб вимкнути все — «🔕 Сповіщення: вимк» у налаштуваннях", show_alert=True)
    await db.set_user(cb.from_user.id, mute=",".join(sorted(mute)))
    await edit(cb, NOTIF_TEXT, kb.notif_kb(await db.get_user(cb.from_user.id)))


TWIN_TEXT = (
    "🔗 <b>Датчик-близнюк</b>\n\n"
    "Якщо знаєш датчик Світлобота, з яким твій будинок гасне й вмикається одночасно, — вибери його. "
    "Тоді бот писатиме «схоже, зникло / з'явилось світло» одразу за датчиком, не чекаючи сайту ДТЕК "
    "(він показує десь за годину).\n\n<i>Найближчі датчики першими. Не знаєш — нічого: бот сам навчиться з "
    "опитувань.</i>"
)


async def _twin_screen(cb: CallbackQuery, u: dict, page: int = 0):
    import twins
    from config import TWIN_PICK_MAX

    street, num, now, prov = u["street"], u["house"], time.time(), u.get("provider") or "dtek"
    try:
        await twins.geo_house(street, num)  # без координат будинку відстаней немає — список був би навмання
    except Exception as e:
        log.warning("geo %s %s: %r", street, num, e)
    best = await twins.best_link(street, num)
    current = best["channel"] if best and best["manual"] else None
    items = await twins.pick_list(street, num, prov, now, offset=page * TWIN_PICK_MAX, limit=TWIN_PICK_MAX + 1)
    more = len(items) > TWIN_PICK_MAX
    items = items[:TWIN_PICK_MAX]
    if current and page == 0:  # вибраний близнюк завжди першим, навіть далекий
        mine = [i for i in await twins.pick_list(street, num, prov, now, limit=10**6) if i[0] == current]
        items = (mine + [i for i in items if i[0] != current])[:TWIN_PICK_MAX]
    whose = await _whose(u)
    await edit(cb, whose + (TWIN_TEXT if items else TWIN_TEXT + "\n\nПоки що поруч немає живих датчиків."),
               kb.twin_pick_kb(items, current, page, more))


@router.callback_query(kb.TwinPage.filter())
async def twin_page(cb: CallbackQuery, callback_data: kb.TwinPage):
    u = await _me(cb)
    if not (u.get("street") and u.get("house")):
        await _ack(cb)
        return
    await _twin_screen(cb, u, max(0, callback_data.page))


@router.callback_query(kb.Nav.filter(F.to == "twin"))
async def twin_menu(cb: CallbackQuery):
    u = await _me(cb)
    if not (u.get("street") and u.get("house")):
        await _settings(cb)
        return
    await _twin_screen(cb, u)


@router.callback_query(kb.TwinPick.filter())
async def twin_pick(cb: CallbackQuery, callback_data: kb.TwinPick):
    import twins

    u = await _me(cb)
    if not (u.get("street") and u.get("house")):
        await _ack(cb)
        return
    await twins.set_manual(u["street"], u["house"], callback_data.ch or None)
    await _twin_screen(cb, u)


@router.callback_query(kb.TwinVote.filter())
async def twin_vote(cb: CallbackQuery, callback_data: kb.TwinVote):
    """Відповідь на опитування датчика-близнюка або кнопка під його пушем: голос + дописуємо відповідь, кнопки прибираємо."""
    import twins

    text = await twins.answer(cb.from_user.id, callback_data.ev, callback_data.v, time.time())
    try:
        await cb.message.edit_text(f"{cb.message.html_text}\n\n{text}", reply_markup=None)
    except TelegramBadRequest:
        pass
    await _ack(cb)


# ---------- адреса: геопозиція або текст -> будинок на сайті ДТЕК -> група і точні пуші ----------


class Addr(StatesGroup):
    waiting = State()  # чекаємо геопозицію або адресу текстом
    house = State()  # вулицю знаємо, чекаємо номер будинку
    pick = State()  # кілька схожих вулиць — людина обирає кнопкою


ADDR_TEXT = (
    "📍 <b>Твоя адреса</b>\n"
    "Я знайду твій будинок на сайті ДТЕК, сам визначу групу і стежитиму саме за ним: "
    "щойно там аварія чи екстрене — пуш, до котрої години, і коли світло повернеться.\n\n"
    "✍️ Просто напиши свою адресу, напр. <i>Яворницького 3</i>. Можна лише вулицю — "
    "я покажу всі будинки на ній кнопками, лишиться обрати свій.\n"
    "Або натисни <b>«📍 Надіслати геопозицію»</b> (з телефону, коли ти на місці): покажу будинок і сусідні, "
    "а ти обереш свій.\n\n"
    "🔒 Координати використовуються лише щоб знайти адресу (OpenStreetMap) і не зберігаються. "
    "Я зберігаю тільки вулицю й номер будинку — видалити можна в налаштуваннях."
)


@router.callback_query(kb.Nav.filter(F.to == "addr"))
async def addr_start(cb: CallbackQuery, state: FSMContext):
    await state.set_state(Addr.waiting)
    u = await db.place_target(cb.from_user.id)
    await cb.message.answer(await _whose(u) + ADDR_TEXT, reply_markup=kb.location_kb())
    await _ack(cb)


@router.callback_query(kb.Nav.filter(F.to == "addr_del"))
async def addr_delete(cb: CallbackQuery):
    pid = (await _me(cb))["id"]
    await db.set_user(pid, street="", house="", addr_q="")
    await db.kv_set(f"house:{pid}", "")
    await db.kv_set(f"house_seen:{pid}", "")
    await _settings(cb, "\n\n🗑 Адресу видалено.")


@router.message(Addr.waiting, F.text == kb.CANCEL_BTN)
@router.message(Addr.house, F.text == kb.CANCEL_BTN)
@router.message(Addr.pick, F.text == kb.CANCEL_BTN)
async def addr_cancel(m: Message, state: FSMContext):
    await state.clear()
    await m.answer("Скасовано.", reply_markup=ReplyKeyboardRemove())
    u = await _me(m)
    if db.is_set(u):
        await m.answer(await _menu(m.from_user.id), reply_markup=kb.main_menu())
    else:
        await m.answer(await _pick_text(u), reply_markup=kb.groups_kb(None, _prov(u)))


@router.message(StateFilter(Addr), F.text == kb.GROUP_BTN)
async def addr_skip(m: Message, state: FSMContext):
    await state.clear()
    u = await db.place_target(m.from_user.id)
    await m.answer("Добре, без адреси. Додати її можна будь-коли в «⚙️ Налаштування».", reply_markup=ReplyKeyboardRemove())
    await m.answer(await _pick_text(u), reply_markup=kb.groups_kb(u["grp"], _prov(u)))


@router.message(Addr.waiting, F.location)
async def addr_location(m: Message, state: FSMContext):
    """Геопозиція -> найближчі будинки кнопками: телефон легко промахується на сусідній, тож завжди перепитуємо."""
    lat, lon = m.location.latitude, m.location.longitude
    if near := await asyncio.to_thread(nearby.houses, lat, lon):
        await _ask_geo(m, state, near)
        return
    try:  # у своєму переліку координат поруч нічого — питаємо OpenStreetMap
        road, house, city = await reverse_geocode(lat, lon)
    except (httpx.HTTPError, ValueError) as e:
        log.warning("reverse geocode failed: %r", e)
        await m.answer("Не вдалось визначити адресу за геопозицією 😕 Напиши її текстом, напр. <i>Яворницького 3</i>.")
        return
    if city and "дніпр" not in city.lower():
        await m.answer(f"Схоже, це не Дніпро ({city}) — бот поки лише для Дніпра. Напиши адресу текстом.")
        return
    if not road:
        await m.answer("Не бачу вулиці в цій точці. Напиши адресу текстом, напр. <i>Яворницького 3</i>.")
        return
    if not house:
        await _street_only(m, state, road)
        return
    await _ask_geo(m, state, [(road, house, None)])


async def _ask_geo(m: Message, state: FSMContext, near: list[tuple[str, str, int | None]]):
    street, num, _ = near[0]
    await state.update_data(near=[[s, n] for s, n, _ in near])
    await state.set_state(Addr.pick)
    others = "Якщо ні, обери свій зі списку: це сусідні будинки." if len(near) > 1 else "Якщо ні, обери інший або напиши адресу."
    await m.answer(f"📍 Схоже, це <b>{escape(street)}, {escape(num)}</b>. Правильно?\n\n"
                   f"Геопозиція інколи показує на сусідів. {others}", reply_markup=kb.geo_kb(near))


@router.callback_query(kb.GeoPick.filter())
async def geo_pick(cb: CallbackQuery, callback_data: kb.GeoPick, state: FSMContext):
    await _ack(cb)
    near, i = (await state.get_data()).get("near") or [], callback_data.i
    if i == -2 or not near or i >= len(near):
        await state.set_state(Addr.waiting)
        await edit(cb, "✍️ Напиши адресу, напр. <i>Яворницького 3</i>. Можна лише вулицю: покажу всі її будинки.", None)
        return
    street, num = near[max(i, 0)]
    if i == -1:
        await edit(cb, f"🏘 Інший будинок на <b>{escape(street)}</b>", None)
        await _street_only(cb.message, state, street, uid=cb.from_user.id)
        return
    await edit(cb, f"📍 {escape(street)}, {escape(num)}", None)
    await _addr_resolve(cb.message, state, street, num, uid=cb.from_user.id)


OTHER_TOWN_TEXT = (
    "🏘 Схоже, це <b>{town}</b>, а не м. Дніпро. Будинки за адресою я поки знаходжу лише в Дніпрі — "
    "у довіднику ДТЕК тільки вулиці міста.\n\n"
    "Свою групу можна дізнатись на сайті ДТЕК (dtek-dnem.com.ua → «Відключення») або в рахунку за світло, "
    "а тут обрати її вручну — графік і пуші працюватимуть 👇"
)


@router.message(Addr.waiting, F.text)
async def addr_text(m: Message, state: FSMContext):
    if town := other_town(m.text):
        await db.log_addr_fail(m.text, "", "town", town, uid=m.from_user.id)
        await state.clear()
        await m.answer(OTHER_TOWN_TEXT.format(town=escape(town)), reply_markup=ReplyKeyboardRemove())
        u = await db.place_target(m.from_user.id)
        await m.answer(await _pick_text(u), reply_markup=kb.groups_kb(u["grp"], _prov(u)))
        return
    street, house = parse_text_address(m.text)
    if not street:
        await m.answer("Напиши вулицю (можна з номером будинку), напр. <i>Яворницького</i> чи <i>Яворницького 3</i>.")
        return
    if not house:
        await _street_only(m, state, street)
        return
    await _addr_resolve(m, state, street, house)


def _house_sort(num: str):
    d = re.match(r"\d+", num)
    return (0, int(d.group()), num) if d else (1, 0, num)


# Записи довідника, що не є житловими будинками: «112Д/прим.151», «/опора 352», «/з.д.0023», «23/Б кв. 18»,
# «100/п.274,274а», «б/н» — у кнопках лише заважають (написати такий номер текстом усе одно можна)
_NOT_HOME = re.compile(r"(?i)прим|опор|з\.д|кв\.|/п\.|^\D")


async def street_houses(street: str, near: str = "") -> list[str]:
    """Будинки вулиці з довідника ДТЕК, за номером; near («134 К1») — спершу будинки з тим самим числом."""
    nums = sorted({n for r in await db.cached_houses(street) if (n := r["num"]) and not _NOT_HOME.search(n)},
                  key=_house_sort)
    d = re.match(r"\d+", norm_house(near)) if near else None
    if d:
        same = [n for n in nums if re.match(r"\d+", n) and re.match(r"\d+", n).group() == d.group()]
        nums = same + [n for n in nums if n not in same]
    return nums


async def _street_variants(street_q: str) -> list[str]:
    """Назва від людини -> вулиці ДТЕК. Рівно одна з такою самою назвою — список з однієї (одразу будинки);
    тезки різного типу (вул. / пров. Шевченка) чи неточна назва — кілька варіантів кнопками."""
    known = [s for s in await db.street_names() if not s.lower().startswith("ріг ")]  # «ріг вул. А/вул. Б» — не вулиця
    if not known:
        return []
    q = " ".join(street_q.lower().replace("’", "'").split())
    literal = [s for s in known if q in s.lower().replace("’", "'")]  # «Набережна Перемоги» -> вул. Набережна Перемоги
    if len(literal) == 1:
        return literal
    core, typ = street_core(street_q), street_type(street_q)
    exact = [s for s in known if street_core(s) == core]
    if typ and len(exact) > 1:
        exact = [s for s in exact if street_type(s) == typ] or exact
    if len(exact) == 1 and not literal:
        return exact
    best = await dtek_site.street_candidates(street_q)
    return list(dict.fromkeys(literal + exact + best + street_options(street_q, known)))[:6]


async def _offer_houses(m: Message, state: FSMContext, street: str, nums: list[str], head: str = ""):
    await state.update_data(street=street, hnums=nums)
    await state.set_state(Addr.house)
    more = (f"\nПоказав перші {kb.HOUSE_KB_MAX} — якщо свого немає, просто напиши номер."
            if len(nums) > kb.HOUSE_KB_MAX else "")
    await m.answer(f"{head}🏠 <b>{escape(street)}</b> — обери свій будинок ({len(nums)}) на клавіатурі внизу "
                   f"👇 або напиши номер.{more}\n\nНемає твого номера — тисни «{kb.NO_HOUSE_BTN}».",
                   reply_markup=kb.house_reply_kb(nums))


async def _street_only(m: Message, state: FSMContext, street_q: str, uid: int | None = None):
    """Лише вулиця (текстом чи з геопозиції): одна — одразу будинки кнопками; кілька схожих — спершу вулиця."""
    opts = await _street_variants(street_q)
    if len(opts) == 1 and (nums := await street_houses(opts[0])):
        await _offer_houses(m, state, opts[0], nums)
        return
    if len(opts) > 1:
        await state.update_data(opts=opts, house="")
        await state.set_state(Addr.pick)
        await m.answer("Яку вулицю маєш на увазі?", reply_markup=kb.street_pick_kb(opts))
        return
    if not opts and await db.street_names():
        await db.log_addr_fail(street_q, "", "street", uid=uid or m.from_user.id)
        await m.answer(f"Не знайшов вулицю «{escape(street_q)}» у переліку ДТЕК. Перевір назву й напиши ще раз "
                       "(напр. <i>просп. Яворницького</i>).")
        return
    # вулицю ще не опитували (будинків у довіднику немає) — питаємо номер, знайдемо на сайті
    await state.update_data(street=opts[0] if opts else street_q)
    await state.set_state(Addr.house)
    await m.answer(f"Вулиця: <b>{escape(opts[0] if opts else street_q)}</b>.\nНапиши номер будинку (напр. <i>14А</i>).")


@router.message(Addr.house, F.text)
async def addr_house(m: Message, state: FSMContext):
    data = await state.get_data()
    if m.text == kb.NO_HOUSE_BTN:
        await state.clear()
        await _not_in_dtek(m, m.from_user.id, data.get("street", ""), "")
        return
    if m.text in (data.get("hnums") or []):  # кнопка з клавіатури — номер точно як у довіднику
        await _addr_resolve(m, state, data.get("street", ""), m.text)
        return
    house = norm_house(m.text)
    if not house:
        await m.answer("Номер будинку — це цифри (і літера, якщо є), напр. <i>14А</i> чи <i>5/2</i>.")
        return
    if not house[0].isdigit():  # замість номера написали іншу вулицю чи всю адресу — шукаємо її
        await state.set_state(Addr.waiting)
        await addr_text(m, state)
        return
    await _addr_resolve(m, state, data.get("street", ""), house)


GRP_NONE_LINE = "🏢 ДТЕК · у цього будинку на сайті ДТЕК черги немає — стежу за самим будинком"


async def _addr_resolve(m: Message, state: FSMContext, street_q: str, house: str, uid: int | None = None):
    """Спершу довідник (dtek_streets / dtek_houses) — 0 запитів до сайту. Сайт ДТЕК — лише якщо будинку в
    довіднику немає і сайт не на паузі (після відмови — кілька хвилин тиші)."""
    uid = uid or m.from_user.id
    pid = (await db.place_target(uid))["id"]  # яку з адрес людини ставимо
    res = await dtek_site.lookup_cached(street_q, house)
    local = bool(res and res.house)
    if not local and not await dtek_site.site_blocked():
        await m.answer("🔎 Шукаю будинок на сайті ДТЕК…")
        try:
            res = await dtek_site.lookup(street_q, house)
        except dtek_http.ERRORS as e:
            log.warning("ДТЕК lookup %r %r failed: %r", street_q, house, e)
            await dtek_site.mark_blocked(str(e))
            res = await dtek_site.lookup_cached(street_q, house)
            local = bool(res and res.house)
    if res is None:  # вулицю ще не опитували, а сайт не відповідає — чекаємо його
        cands = await dtek_site.street_candidates(street_q)
        if cands:
            await state.clear()
            num = norm_house(house)
            await db.set_user(pid, addr_q=f"{street_q}|{num}")
            await m.answer(
                f"⏳ Сайт ДТЕК зараз не пускає бота. Адресу <b>{escape(cands[0])}, {escape(num)}</b> я запам'ятав: "
                "щойно сайт відповість, сам знайду будинок, поставлю групу і напишу тобі.\n\n"
                "Поки що можеш обрати групу вручну 👇", reply_markup=ReplyKeyboardRemove())
            u = await db.get_user(pid)
            await m.answer(await _pick_text(u), reply_markup=kb.groups_kb(u["grp"], _prov(u)))
            return
        res = dtek_site.Lookup()  # вулиці немає в переліку ДТЕК — нижче попросимо перевірити назву
    if not res.street:
        await db.log_addr_fail(street_q, house, "street", uid=uid)
    if not res.street and (opts := street_options(street_q, await db.street_names())):
        await state.update_data(opts=opts, house=house)  # «Шевченка» -> вул. / пров.; одруківка -> схожі
        await state.set_state(Addr.pick)
        await m.answer(f"Яку вулицю маєш на увазі? Будинок <b>{escape(norm_house(house))}</b>:",
                       reply_markup=kb.street_pick_kb(opts))
        return
    if not res.street:
        await m.answer(f"Не знайшов вулицю «{escape(street_q)}» у переліку ДТЕК. Перевір назву й напиши ще раз "
                       "(напр. <i>просп. Яворницького 3</i>). Якщо ти абонент ЦЕК — натисни «❌ Скасувати» "
                       "і обери групу вручну.", reply_markup=kb.location_kb())
        await state.set_state(Addr.waiting)
        return
    if not res.house and (alt := await _massif_alt(street_q, house, res.street)):
        # «Тополь 1» — найчастіше ж/м Тополя-1 без номера будинку, а не будинок 1 на с-т Тополь
        await state.update_data(opts=[alt, res.street], house="")
        await state.set_state(Addr.pick)
        await m.answer(f"Ти про <b>{escape(alt)}</b> чи про <b>{escape(res.street)}</b>? Обери — покажу будинки:",
                       reply_markup=kb.street_pick_kb([alt, res.street]))
        return
    await state.clear()
    if res.house and (same := next((x for x in await db.places(uid) if x["id"] != pid and x["house"] == res.house.num
                                    and x["street"] == res.street), None)):
        await db.place_current(uid)  # порожню нову адресу прибираємо
        await m.answer(f"🏠 {escape(res.street)}, {escape(res.house.num)} у тебе вже є: <b>{escape(db.label(same))}</b>.",
                       reply_markup=ReplyKeyboardRemove())
        await m.answer(await _menu(uid), reply_markup=kb.main_menu())
        return
    if db.is_set(await db.get_user(pid)):
        await db.set_user(pid, addr_q="")  # адресу знайшли — більше не чекаємо сайт
    if not res.house:
        await db.log_addr_fail(street_q, house, "house", res.street, uid=uid)
        if nums := await street_houses(res.street, near=house):  # номер не збігся — даємо обрати зі списку
            await _offer_houses(m, state, res.street, nums,
                                head=f"Будинку <b>{escape(norm_house(house))}</b> не знайшов у даних ДТЕК. "
                                     "Ось усі будинки вулиці — схожі номери першими.\n\n")
            return
        await _not_in_dtek(m, uid, res.street, house)
        return
    h = res.house
    if h.cek:  # сайт ДТЕК позначив будинок як ЦЕК
        cek_grp = dtek_site.cek_group(h)
        if cek_grp:
            await db.set_user(pid, provider="cek", grp=cek_grp, grp_extra="", street="", house="")
            await db.log_addr_ok(res.street, h.num, f"ЦЕК {cek_grp}")
            await m.answer(
                f"🏠 {escape(res.street)}, {escape(h.num)}\nЗа даними сайту ДТЕК твій будинок обслуговує <b>ЦЕК</b> · "
                f"група <b>{cek_grp}</b>. Поставив ЦЕК {cek_grp}.\n\nℹ️ Сповіщень саме по будинку для ЦЕК поки немає — "
                "лише графік, аварії з каналів і те, що пишуть люди.", reply_markup=ReplyKeyboardRemove())
            await m.answer(await _menu(uid), reply_markup=kb.main_menu())
        else:
            await m.answer(
                f"🏠 {escape(res.street)}, {escape(h.num)}\nЗа даними сайту ДТЕК твій будинок обслуговує <b>ЦЕК</b>. "
                "Обери групу ЦЕК вручну (є в рахунку за світло).", reply_markup=ReplyKeyboardRemove())
            u = await db.get_user(pid)
            await m.answer(await _pick_text(u, "ЦЕК"), reply_markup=kb.groups_kb(u["grp"], "cek"))
        return
    # будинок без черги — групу прибираємо: стежимо саме за будинком (за ним опитуємо його вулицю);
    # кілька черг (якому під'їзду яка — ДТЕК не каже) — стежимо за всіма
    first = not await db.places(uid)
    await db.set_user(pid, street=res.street, house=h.num, provider="dtek", **dtek_site.group_fields(h.groups))
    await db.log_addr_ok(res.street, h.num, ", ".join(h.groups) or "без черги")
    await db.kv_set(f"grp_pin:{pid}", "")
    more = "\n\n💼 Є ще робота чи батьки? Додай їх адреси в «⚙️ Налаштування»." if first else ""
    grp_line = dtek_site.group_line(h.groups) or GRP_NONE_LINE
    if local:  # з довідника — черга відома, а чи є зараз світло, покаже найближча перевірка сайту
        await db.kv_set(f"house:{pid}", "")
        await db.kv_set(f"house_seen:{pid}", "")
        wait = ("⏳ Сайт ДТЕК зараз не пускає бота — чи є світло в будинку, перевірю, щойно він відповість."
                if await dtek_site.site_blocked() else
                "ℹ️ Чи є зараз світло в будинку — перевіряю на сайті ДТЕК, за хвилину буде в «⚡ Зараз».")
        if not await dtek_site.site_blocked():
            dtek_site.poll_soon(res.street)  # не чекаємо планової перевірки
            await db.kv_set("site_next_ts", str(int(time.time()) + 30))
        await m.answer(
            f"✅ <b>Знайшов!</b>\n🏠 {escape(res.street)}, {escape(h.num)}\n{grp_line}\n{wait}\n\n"
            "Далі я стежу за твоїм будинком на сайті ДТЕК і напишу, щойно буде аварія, продовження чи світло повернеться."
            + more, reply_markup=ReplyKeyboardRemove(),
        )
        await m.answer(await _menu(uid), reply_markup=kb.main_menu())
        return
    # одразу запам'ятовуємо поточний стан, щоб перша ж перевірка не дублювала те, що людина бачить зараз
    await db.kv_set(f"house_seen:{pid}", json.dumps(
        {"kind": h.kind, "reason": dtek_site.reason(h) if h.kind else "", "start": h.start, "end": h.end,
         "ts": int(time.time()), "groups": h.groups, "street": res.street, "num": h.num}, ensure_ascii=False))
    off = bool(h.kind) and h.kind != "schedule"
    await db.kv_set(f"house:{pid}", json.dumps({"start": h.start, "end": h.end, "miss": 0}) if off else "")
    if off:
        now_line = f"🔴 Зараз: {dtek_site.reason(h)}" + (f" до <b>{dtek_site.short_dt(h.end)}</b>" if h.end else "")
    elif h.kind == "schedule":
        now_line = "🔴 Зараз: відключення за графіком"
    else:
        now_line = "✅ Зараз відключень немає"
    await m.answer(
        f"✅ <b>Знайшов!</b>\n🏠 {escape(res.street)}, {escape(h.num)}\n{grp_line}\n{now_line}\n\n"
        "Тепер я перевіряю твій будинок на сайті ДТЕК і напишу, щойно буде аварія, "
        "продовження чи світло повернеться." + more,
        reply_markup=ReplyKeyboardRemove(),
    )
    await m.answer(await _menu(uid), reply_markup=kb.main_menu())


async def _massif_alt(street_q: str, house: str, found_street: str) -> str | None:
    """«Тополь» + «1» -> «ж/м Тополя-1», якщо такий масив є в довіднику (людина не дописала номер будинку)."""
    if not re.fullmatch(r"\d{1,2}", norm_house(house)):
        return None
    for s in street_matches(f"{street_q}-{norm_house(house)}", await db.street_names(), limit=4):
        if s != found_street and street_type(s) == "ж/м" and s.endswith(f"-{norm_house(house)}"):
            return s
    return None


async def _not_in_dtek(m: Message, uid: int, street: str, house: str):
    """Будинку немає в даних ДТЕК — найімовірніше, його обслуговує ЦЕК: група вручну."""
    what = f"будинку <b>{escape(house)}</b>" if house else "твого будинку"
    await m.answer(
        f"На вулиці <b>{escape(street)}</b> {what} немає в даних ДТЕК.\n"
        "Схоже, твій будинок обслуговує <b>ЦЕК</b>. Обери постачальника й групу вручну "
        "(вони є в рахунку за світло).", reply_markup=ReplyKeyboardRemove(),
    )
    u = await db.place_target(uid)
    await m.answer(await _pick_text(u, "ЦЕК"), reply_markup=kb.groups_kb(u["grp"], "cek"))


@router.callback_query(kb.StreetPick.filter())
async def addr_pick(cb: CallbackQuery, callback_data: kb.StreetPick, state: FSMContext):
    """Людина обрала вулицю з підказок -> той самий будинок уже на ній; без номера — будинки вулиці кнопками."""
    await _ack(cb)
    data = await state.get_data()
    opts, house = data.get("opts") or [], data.get("house") or ""
    if not (0 <= callback_data.i < len(opts)):
        await cb.message.answer("Підказка застаріла — напиши адресу ще раз, напр. <i>Яворницького 3</i>.")
        await state.set_state(Addr.waiting)
        return
    street = opts[callback_data.i]
    if house:
        await _addr_resolve(cb.message, state, street, house, uid=cb.from_user.id)
    elif nums := await street_houses(street):
        await _offer_houses(cb.message, state, street, nums)
    else:
        await state.update_data(street=street)
        await state.set_state(Addr.house)
        await cb.message.answer(f"Вулиця: <b>{escape(street)}</b>.\nНапиши номер будинку (напр. <i>14А</i>).")


@router.callback_query(kb.HousePick.filter())
async def addr_house_pick(cb: CallbackQuery, callback_data: kb.HousePick, state: FSMContext):
    await _ack(cb)
    data = await state.get_data()
    street, nums = data.get("street") or "", data.get("hnums") or []
    if not street or not nums or callback_data.i >= len(nums):
        await cb.message.answer("Підказка застаріла — напиши адресу ще раз, напр. <i>Яворницького 3</i>.")
        await state.set_state(Addr.waiting)
        return
    if callback_data.i < 0:  # «мого будинку тут немає»
        await state.clear()
        await _not_in_dtek(cb.message, cb.from_user.id, street, "")
        return
    await _addr_resolve(cb.message, state, street, nums[callback_data.i], uid=cb.from_user.id)


@router.callback_query(kb.HousePage.filter())
async def addr_house_page(cb: CallbackQuery, callback_data: kb.HousePage, state: FSMContext):
    await _ack(cb)
    nums = (await state.get_data()).get("hnums") or []
    if nums:
        try:
            await cb.message.edit_reply_markup(reply_markup=kb.house_pick_kb(nums, callback_data.p))
        except TelegramBadRequest:  # та сама сторінка — «message is not modified»
            pass


@router.message(Addr.pick, F.text)
async def addr_pick_text(m: Message, state: FSMContext):
    """Замість кнопки людина написала адресу заново."""
    await state.set_state(Addr.waiting)
    await addr_text(m, state)


# ---------- inline: «@бот Микитинська 14» у будь-якому чаті -> черга будинку з довідника ----------

def _inline_house(street: str, h: dict) -> tuple[str, str]:
    if h["operator"] == "cek":
        what = f"ЦЕК · черга {h['group_name']}" if h["group_name"] else "ЦЕК"
    elif h["group_name"]:
        what = f"ДТЕК · черга {h['group_name']}"
    else:
        what = "ДТЕК · без черги"
    return f"{street}, {h['num']} — {what}", what


@router.inline_query()
async def inline_lookup(q: InlineQuery):
    from aiogram.types import InlineQueryResultArticle, InlineQueryResultsButton, InputTextMessageContent

    text = (q.query or "").strip()
    button = InlineQueryResultsButton(text="⚡ Сповіщення по своєму будинку — у боті", start_parameter="inline")
    street_q, house = parse_text_address(text) if len(text) >= 3 else ("", None)
    results = []
    if street_q and house:
        names = await db.street_names()
        best = await dtek_site.street_candidates(street_q)
        for name in list(dict.fromkeys(best + street_options(street_q, names, limit=5)))[:5]:
            if h := await db.find_house(name, house):
                title, what = _inline_house(name, h)
                results.append(InlineQueryResultArticle(
                    id=str(len(results)), title=title, description="Довідник адрес сайту ДТЕК",
                    input_message_content=InputTextMessageContent(
                        message_text=f"🏠 <b>{escape(name)}, {escape(h['num'])}</b>\n⚡ {what}",
                        parse_mode="HTML")))
    if not results:
        hint = ("Напиши вулицю і номер будинку, напр. Микитинська 14" if not house
                else f"Не знайшов «{text}» у довіднику ДТЕК — перевір назву")
        results.append(InlineQueryResultArticle(
            id="hint", title=hint, description="Черга відключень за адресою (Дніпро)",
            input_message_content=InputTextMessageContent(message_text=f"🔎 {escape(hint)}", parse_mode="HTML")))
    await q.answer(results, cache_time=300, is_personal=False, button=button)


import places  # noqa: E402 — «📍 Мої адреси»; сам бере edit / _hello звідси, тому наприкінці

router.include_router(places.router)
router.include_router(newyear.router)
