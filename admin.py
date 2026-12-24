"""Адмінка (/admin): люди списком, картка людини з правкою групи / адреси / сповіщень, розсилка всім або частині.

Лише для ADMIN_IDS: фільтр стоїть на всьому роутері, решті бот мовчить, ніби команди немає.
Розсилка: чернетка (копія повідомлення адміна) -> кому -> підтвердження -> черга в БД (broadcasts, broadcast_to).
Перезапуск бота її не губить: resume() дошле решті. Кожному — не більше одного разу: адресата позначаємо ще до відправки.
"""
import asyncio
import logging
import time
from datetime import datetime
from html import escape

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.filters import Command
from aiogram.filters.callback_data import CallbackData
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

import db
import dtek_http
import dtek_site
import groups as G
import keyboards as kb
import support
from address import parse_text_address, street_options
from config import ADMIN_IDS, TZ

log = logging.getLogger(__name__)
router = Router()

PER_PAGE = 10
FIND_MAX = 30
DAY = 86400
SEND_PAUSE = 0.1  # ~10 повідомлень/с: лишаємо запас до ліміту Telegram (30/с) для термінових пушів
BATCH = 20


def _is_admin(event) -> bool:
    return bool(event.from_user) and event.from_user.id in ADMIN_IDS


router.message.filter(_is_admin)
router.callback_query.filter(_is_admin)


class Adm(CallbackData, prefix="au"):
    """a — дія, uid — людина (або її додаткова адреса, id < 0), v — значення, f і p — з якого списку й сторінки прийшли."""
    a: str
    uid: int = 0
    v: str = ""
    f: str = "all"
    p: int = 0


class Bc(CallbackData, prefix="abc"):
    a: str  # new | aud | grps | btn | ask | go | back | stop | drop
    id: int = 0
    v: str = ""


class St(StatesGroup):
    find = State()
    addr = State()  # нова адреса людини
    write = State()  # повідомлення одній людині
    content = State()  # що розсилаємо
    button = State()  # кнопка-посилання під розсилкою


# ---------- головний екран ----------

FILTERS = {  # код -> (назва, умова SQL)
    "all": ("Усі", "1"),
    "new": ("Нові за тиждень", "created>=:week"),
    "act": ("Активні за добу", "seen>=:day"),
    "addr": ("З адресою", "id IN (SELECT uid FROM spots WHERE street!='' AND house!='')"),
    "nogrp": ("Без групи", "grp IS NULL"),
    "off": ("Без сповіщень", "notify_on=0 AND blocked=0"),
    "blk": ("Заблокували бота", "blocked=1"),
}


def _times() -> dict:
    now = int(time.time())
    return {"day": now - DAY, "week": now - 7 * DAY}


async def _count(f: str) -> int:
    return (await db._all(f"SELECT COUNT(*) n FROM users WHERE {FILTERS[f][1]}", _times()))[0]["n"]


async def _home() -> tuple[str, object]:
    b = InlineKeyboardBuilder()
    b.button(text="👥 Користувачі", callback_data=Adm(a="list"))
    b.button(text="🔎 Знайти", callback_data=Adm(a="find"))
    b.button(text="📣 Розсилка", callback_data=Bc(a="back"))
    b.button(text="📊 Статистика", callback_data="adm:stats")
    b.button(text="🗂 Довідник адрес", callback_data="adm:db")
    b.adjust(2, 1, 2)
    return (f"🛠 <b>Адмінка</b>\n\nУсього людей: <b>{await _count('all')}</b> · нових за тиждень: {await _count('new')} · "
            f"активних за добу: {await _count('act')}"), b.as_markup()


async def _edit(cb: CallbackQuery, text: str, markup):
    from handlers import edit

    await edit(cb, text, markup)


@router.message(Command("admin"))
async def admin_cmd(m: Message, state: FSMContext):
    await state.clear()
    text, markup = await _home()
    await m.answer(text, reply_markup=markup)


@router.callback_query(Adm.filter(F.a == "home"))
async def home(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    await _edit(cb, *await _home())


# ---------- список і пошук ----------

def _name(u: dict) -> str:
    nick = f"@{u['username']}" if u.get("username") else ""
    return " ".join(x for x in (u.get("name") or "", nick) if x) or f"id {u['id']}"


def _addr(u: dict) -> str:
    return f"{u['street']}, {u['house']}" if u.get("street") and u.get("house") else ""


def _row(u: dict) -> str:
    mark = "🚫 " if u.get("blocked") else "🔕 " if not u.get("notify_on", 1) else ""
    grp = "+".join(db.user_groups(u)) or "—"
    return f"{mark}{_name(u)[:28]} · {'ЦЕК ' if u.get('provider') == 'cek' else ''}{grp}{' · 🏠' if _addr(u) else ''}"[:60]


async def _list(f: str, p: int) -> tuple[str, object]:
    f = f if f in FILTERS else "all"
    n = await _count(f)
    pages = max(1, -(-n // PER_PAGE))
    p = min(max(p, 0), pages - 1)
    rows = await db._all(f"SELECT * FROM users WHERE {FILTERS[f][1]} ORDER BY seen DESC, id LIMIT :lim OFFSET :off",
                         {**_times(), "lim": PER_PAGE, "off": p * PER_PAGE})
    b = InlineKeyboardBuilder()
    for u in rows:
        b.button(text=_row(u), callback_data=Adm(a="card", uid=u["id"], f=f, p=p))
    b.button(text="◀️", callback_data=Adm(a="list", f=f, p=(p - 1) % pages))
    b.button(text=f"{p + 1}/{pages}", callback_data=Adm(a="list", f=f, p=p))
    b.button(text="▶️", callback_data=Adm(a="list", f=f, p=(p + 1) % pages))
    for code, (title, _) in FILTERS.items():
        b.button(text=f"• {title} •" if code == f else title, callback_data=Adm(a="list", f=code))
    b.button(text="🔎 Знайти", callback_data=Adm(a="find"))
    b.button(text="⬅️ Адмінка", callback_data=Adm(a="home"))
    b.adjust(*[1] * len(rows), 3, *[2] * (len(FILTERS) // 2), *([1] if len(FILTERS) % 2 else []), 2)
    return (f"👥 <b>{FILTERS[f][0]}</b>: {n}\n<i>Останні активні — першими. 🔕 сповіщення вимкнені, "
            "🚫 заблокували бота, 🏠 є адреса</i>"), b.as_markup()


@router.callback_query(Adm.filter(F.a == "list"))
async def users_list(cb: CallbackQuery, callback_data: Adm, state: FSMContext):
    await state.clear()
    await _edit(cb, *await _list(callback_data.f, callback_data.p))


def _cancel_kb(to: CallbackData | None = None):
    b = InlineKeyboardBuilder()
    b.button(text="❌ Скасувати", callback_data=to or Adm(a="home"))
    return b.as_markup()


@router.callback_query(Adm.filter(F.a == "find"))
async def find_ask(cb: CallbackQuery, state: FSMContext):
    await state.set_state(St.find)
    await _edit(cb, "🔎 Напиши, кого шукаємо: ім'я, @нік, id, вулицю або групу (<i>14.1</i>).", _cancel_kb())


async def find(q: str) -> list[dict]:
    """Пошук у Python: LIKE в SQLite не знає великих і малих літер кирилиці."""
    q = q.strip().lstrip("@").casefold()
    if not q:
        return []
    spots = await db._all("SELECT * FROM spots")  # робота, батьки… — теж
    if G.is_group(q):
        hit = {u["uid"] for u in spots if q in db.user_groups(u)}
    else:
        hit = {u["uid"] for u in spots if q == str(u["uid"])
               or any(q in (x or "").casefold() for x in (u.get("name"), u.get("username"), _addr(u)))}
    return [u for u in await db._all("SELECT * FROM users ORDER BY seen DESC, id") if u["id"] in hit]


@router.message(St.find, F.text, ~F.text.startswith("/"))
async def find_run(m: Message, state: FSMContext):
    found = await find(m.text)
    b = InlineKeyboardBuilder()
    for u in found[:FIND_MAX]:
        b.button(text=_row(u), callback_data=Adm(a="card", uid=u["id"]))
    b.button(text="⬅️ Адмінка", callback_data=Adm(a="home"))
    b.adjust(1)
    more = f" (показую перших {FIND_MAX})" if len(found) > FIND_MAX else ""
    await m.answer(f"🔎 «{escape(m.text[:60])}»: знайшов {len(found)}{more}. Можеш одразу написати інше.",
                   reply_markup=b.as_markup())


# ---------- картка людини ----------

def _when(ts) -> str:
    return f"{datetime.fromtimestamp(ts, TZ):%d.%m.%Y %H:%M}" if ts else "давно"


async def _get(uid: int) -> dict | None:
    """Людина чи її додаткова адреса (id < 0). Без db.get_user: той створив би людину, якої немає."""
    rows = await db._all("SELECT * FROM spots WHERE id=?", (uid,))
    return rows[0] if rows else None


def _muted_text(u: dict) -> str:
    mute = set((u.get("mute") or "").split(","))
    return ", ".join(label for code, label in kb.NOTIF_TOPICS + kb.NOTIF_DIRS if code in mute)


def _place_lines(u: dict) -> list[str]:
    lines = [f"🏢 {db.PROVIDER_NAME[u.get('provider') or 'dtek']} · група <b>{' + '.join(db.user_groups(u)) or '—'}</b>",
             f"📍 {escape(_addr(u)) or 'адреси немає'}"]
    if u.get("addr_q"):
        lines.append(f"⏳ чекає на сайт ДТЕК: {escape(u['addr_q'].replace('|', ', '))}")
    return lines


async def _show(u: dict, f: str, p: int, note: str = "") -> tuple[str, object]:
    """Картка людини або її додаткової адреси."""
    every = await db.places(u["uid"])
    text, markup = (place_text(u), place_kb(u, f, p)) if u["id"] < 0 else (card_text(u, every), card_kb(u, f, p, every))
    return text + (f"\n\n{note}" if note else ""), markup


def place_text(u: dict) -> str:
    return "\n".join([f"<b>{escape(db.label(u))}</b> · {escape(_name(u))}", "", *_place_lines(u),
                      f"Сповіщення про цю адресу: {'🔔 так' if u.get('push') else '🔕 ні'}"])


def place_kb(u: dict, f: str = "all", p: int = 0):
    b = InlineKeyboardBuilder()
    for text, a, v in (("🔢 Група", "grps", ""), ("📍 Адреса", "addr", ""),
                       ("🔕 Не сповіщати про неї" if u.get("push") else "🔔 Сповіщати про неї", "set", "push"),
                       ("🗑 Видалити цю адресу", "delplace", "")):
        b.button(text=text, callback_data=Adm(a=a, uid=u["id"], v=v, f=f, p=p))
    b.button(text="⬅️ До людини", callback_data=Adm(a="card", uid=u["uid"], f=f, p=p))
    b.adjust(2, 1, 1, 1)
    return b.as_markup()


def card_text(u: dict, every: list[dict] = ()) -> str:
    """every — усі адреси людини: якщо їх кілька, перша підписана («🏠 Дім»), решта — рядками нижче."""
    state = ("🚫 заблокував(-ла) бота" if u.get("blocked") else
             f"🔔 увімкнені, попередження за {u['notify_min']} хв" if u.get("notify_on") else "🔕 вимкнені")
    lines = [f'👤 <b><a href="tg://user?id={u["id"]}">{escape(_name(u))}</a></b> · <code>{u["id"]}</code>', ""]
    if len(every) > 1:
        lines.append(f"<b>{escape(db.label(u))}</b>{'' if u.get('push', 1) else ' 🔕'}")
    lines += _place_lines(u)
    if len(every) > 1:
        for x in every:
            if x["id"] < 0:
                grp = ("ЦЕК " if x["provider"] == "cek" else "") + ("+".join(db.user_groups(x)) or "без групи")
                lines.append(f"<b>{escape(db.label(x))}</b>{'' if x['push'] else ' 🔕'} · {grp}"
                             + (f" · {escape(_addr(x))}" if _addr(x) else ""))
        lines.append("")
    lines.append(f"Сповіщення: {state}")
    if muted := _muted_text(u):
        lines.append(f"Вимкнув(-ла) види: {muted}")
    lines.append(f"🌙 тихі години: {'так' if u.get('quiet') else 'ні'} · ☀️ зведення: {'так' if u.get('digest') else 'ні'}")
    lines += ["", f"З нами з {_when(u.get('created'))} · активність {_when(u.get('seen'))}"]
    if u.get("src"):
        lines.append(f"Прийшов(-ла) за посиланням: {escape(u['src'])}")
    return "\n".join(lines)


def card_kb(u: dict, f: str = "all", p: int = 0, every: list[dict] = ()):
    b = InlineKeyboardBuilder()

    def btn(text, a, v=""):
        b.button(text=text, callback_data=Adm(a=a, uid=u["id"], v=v, f=f, p=p))

    btn("🔢 Група", "grps")
    btn("📍 Адреса", "addr")
    rows = [2]
    if _addr(u) or u.get("addr_q"):
        btn("🗑 Прибрати адресу", "deladdr")
        rows.append(1)
    for x in every:
        if x["id"] < 0:
            b.button(text=f"{db.label(x)} ›"[:40], callback_data=Adm(a="card", uid=x["id"], f=f, p=p))
            rows.append(1)
    btn("🔕 Вимкнути сповіщення" if u.get("notify_on") else "🔔 Увімкнути сповіщення", "set", "notify_on")
    rows.append(1)
    for m in (5, 15, 30, 60):
        btn(f"{'✅ ' if u['notify_min'] == m else ''}{m} хв", "min", str(m))
    rows.append(4)
    btn(f"🌙 Тихі: {'увімк' if u.get('quiet') else 'вимк'}", "set", "quiet")
    btn(f"☀️ Зведення: {'увімк' if u.get('digest') else 'вимк'}", "set", "digest")
    btn("🎛 Види сповіщень", "mutes")
    btn("✍️ Написати", "write")
    rows += [2, 2]
    b.button(text="⬅️ До списку", callback_data=Adm(a="list", f=f, p=p))
    b.adjust(*rows, 1)
    return b.as_markup()


async def _card(cb: CallbackQuery, d: Adm, note: str = ""):
    u = await _get(d.uid)
    if not u:
        await _edit(cb, "Такої людини в базі немає.", _cancel_kb(Adm(a="list")))
        return
    await _edit(cb, *await _show(u, d.f, d.p, note))


@router.callback_query(Adm.filter(F.a == "card"))
async def card(cb: CallbackQuery, callback_data: Adm, state: FSMContext):
    await state.clear()
    await _card(cb, callback_data)


@router.callback_query(Adm.filter(F.a == "set"))
async def toggle(cb: CallbackQuery, callback_data: Adm):
    field, u = callback_data.v, await _get(callback_data.uid)
    if u and field in ("notify_on", "quiet", "digest", "push"):
        new = 0 if u.get(field) else 1
        # self_off: вимкнено свідомо — інакше /start питатиме, чи не ввімкнути
        await db.set_user(u["id"], **{field: new}, **({"self_off": 1 - new} if field == "notify_on" else {}))
    await _card(cb, callback_data)


@router.callback_query(Adm.filter(F.a == "min"))
async def set_min(cb: CallbackQuery, callback_data: Adm):
    if await _get(callback_data.uid) and callback_data.v in ("5", "15", "30", "60"):
        await db.set_user(callback_data.uid, notify_min=int(callback_data.v))
    await _card(cb, callback_data)


@router.callback_query(Adm.filter(F.a.in_({"mutes", "mute"})))
async def mutes(cb: CallbackQuery, callback_data: Adm):
    d, u = callback_data, await _get(callback_data.uid)
    if not u:
        await _card(cb, d)
        return
    topics = kb.NOTIF_TOPICS + kb.NOTIF_DIRS
    mute = set(filter(None, (u.get("mute") or "").split(",")))
    if d.a == "mute" and d.v in {c for c, _ in topics}:
        mute ^= {d.v}
        await db.set_user(u["id"], mute=",".join(sorted(mute)))
    b = InlineKeyboardBuilder()
    for code, label in topics:
        b.button(text=f"{'🔕' if code in mute else '✅'} {label}",
                 callback_data=Adm(a="mute", uid=u["id"], v=code, f=d.f, p=d.p))
    b.button(text="⬅️ До людини", callback_data=Adm(a="card", uid=u["id"], f=d.f, p=d.p))
    b.adjust(1)
    await _edit(cb, f"🎛 <b>Види сповіщень</b> · {escape(_name(u))}", b.as_markup())


# ---------- група й адреса ----------

@router.callback_query(Adm.filter(F.a.in_({"grps", "prov"})))
async def pick_group(cb: CallbackQuery, callback_data: Adm):
    d, u = callback_data, await _get(callback_data.uid)
    if not u:
        await _card(cb, d)
        return
    prov = d.v if d.v in db.PROVIDERS else u.get("provider") or "dtek"  # поки групу не обрали, нічого не міняємо
    cur = u["grp"] if prov == (u.get("provider") or "dtek") else None
    codes = G.sort(G.known() + ([cur] if cur else []))
    b = InlineKeyboardBuilder()
    for code, name in db.PROVIDER_NAME.items():
        b.button(text=f"✅ {name}" if code == prov else name, callback_data=Adm(a="prov", uid=u["id"], v=code, f=d.f, p=d.p))
    for g in codes:
        b.button(text=f"✅ {g}" if g == cur else g, callback_data=Adm(a="grp", uid=u["id"], v=f"{prov}-{g}", f=d.f, p=d.p))
    b.button(text="⬅️ До людини", callback_data=Adm(a="card", uid=u["id"], f=d.f, p=d.p))
    b.adjust(2, *[4] * -(-len(codes) // 4), 1)
    await _edit(cb, f"🔢 <b>Група</b> · {escape(_name(u))}\nЗараз: {db.PROVIDER_NAME[u.get('provider') or 'dtek']} "
                    f"{' + '.join(db.user_groups(u)) or '—'}", b.as_markup())


@router.callback_query(Adm.filter(F.a == "grp"))
async def set_group(cb: CallbackQuery, callback_data: Adm):
    prov, _, grp = callback_data.v.partition("-")
    if await _get(callback_data.uid) and prov in db.PROVIDERS and G.is_group(grp):
        await db.set_user(callback_data.uid, provider=prov, grp=grp, grp_extra="")
        await db.kv_set(f"grp_pin:{callback_data.uid}", "1")  # як у самої людини: сайт вибір не перепише
    await _card(cb, callback_data, "✅ Групу змінено. Людині про це не писав.")


async def _forget_house(uid: int):
    """Стан старого будинку до нового не стосується."""
    await db.kv_set(f"house:{uid}", "")
    await db.kv_set(f"house_seen:{uid}", "")


@router.callback_query(Adm.filter(F.a == "deladdr"))
async def del_addr(cb: CallbackQuery, callback_data: Adm):
    if await _get(callback_data.uid):
        await db.set_user(callback_data.uid, street="", house="", addr_q="")
        await _forget_house(callback_data.uid)
    await _card(cb, callback_data, "🗑 Адресу прибрано, групу лишив.")


@router.callback_query(Adm.filter(F.a == "delplace"))
async def del_place(cb: CallbackQuery, callback_data: Adm):
    d, u = callback_data, await _get(callback_data.uid)
    if not u or u["id"] > 0:
        await _card(cb, d)
        return
    if d.v != "yes":
        b = InlineKeyboardBuilder()
        b.button(text="🗑 Так, видалити", callback_data=Adm(a="delplace", uid=u["id"], v="yes", f=d.f, p=d.p))
        b.button(text="⬅️ Ні", callback_data=Adm(a="card", uid=u["id"], f=d.f, p=d.p))
        await _edit(cb, f"Видалити <b>{escape(db.label(u))}</b> ({escape(_addr(u)) or 'без адреси'}) у людини "
                        f"{escape(_name(u))}?", b.as_markup())
        return
    await db.place_del(u["id"])
    await _card(cb, Adm(a="card", uid=u["uid"], f=d.f, p=d.p), f"🗑 {escape(db.label(u))}: видалено. Людині про це не писав.")


@router.callback_query(Adm.filter(F.a == "addr"))
async def addr_ask(cb: CallbackQuery, callback_data: Adm, state: FSMContext):
    if not (u := await _get(callback_data.uid)):
        await _card(cb, callback_data)
        return
    await state.set_state(St.addr)
    await state.set_data({"uid": u["id"], "f": callback_data.f, "p": callback_data.p})
    await _edit(cb, f"📍 Нова адреса для <b>{escape(_name(u))}</b>\nЗараз: {escape(_addr(u)) or 'немає'}\n\n"
                    "Напиши вулицю й будинок: <i>Яворницького 3</i>. Групу поставлю сам за даними ДТЕК.",
                _cancel_kb(Adm(a="card", uid=u["id"], f=callback_data.f, p=callback_data.p)))


async def set_address(uid: int, text: str) -> tuple[bool, str]:
    """Адреса текстом -> будинок ДТЕК (довідник, інакше сайт) -> адреса й група людини. (чи вийшло, що сказати адміну)."""
    street_q, house = parse_text_address(text)
    if not street_q or not house:
        return False, "Потрібні вулиця й номер будинку, напр. <i>Яворницького 3</i>."
    res = await dtek_site.lookup_cached(street_q, house)
    if not (res and res.house) and not await dtek_site.site_blocked():
        try:
            res = await dtek_site.lookup(street_q, house)
        except dtek_http.ERRORS as e:
            log.warning("адмінка: ДТЕК lookup %r %r: %r", street_q, house, e)
            await dtek_site.mark_blocked(str(e))
    if not res or not res.street:
        opts = street_options(street_q, await db.street_names())
        return False, f"Не знайшов вулицю «{escape(street_q)}»." + (
            " Може, одна з цих: " + "; ".join(escape(o) for o in opts) if opts else "")
    if not res.house:
        from handlers import street_houses

        near = (await street_houses(res.street, near=house))[:15]
        return False, f"На <b>{escape(res.street)}</b> немає будинку {escape(house)}." + (
            " Схожі: " + ", ".join(escape(n) for n in near) if near else "")
    h, where = res.house, f"{escape(res.street)}, {escape(res.house.num)}"
    if h.cek:
        grp = dtek_site.cek_group(h)
        if not grp:
            return False, f"{where}: це ЦЕК, а групу сайт не каже. Постав її вручну кнопкою «🔢 Група»."
        await db.set_user(uid, provider="cek", grp=grp, grp_extra="", street="", house="", addr_q="")
        await _forget_house(uid)
        return True, f"✅ {where} обслуговує ЦЕК: поставив групу {grp}. Адреси ЦЕК бот не зберігає."
    await db.set_user(uid, street=res.street, house=h.num, provider="dtek", addr_q="", **dtek_site.group_fields(h.groups))
    await db.kv_set(f"grp_pin:{uid}", "")
    await _forget_house(uid)
    if not await dtek_site.site_blocked():  # стан нового будинку — позапланово, а не за пів години
        dtek_site.poll_soon(res.street)
        await db.kv_set("site_next_ts", str(int(time.time()) + 30))
    return True, "✅ Адресу змінено. Людині про це не писав."


@router.message(St.addr, F.text, ~F.text.startswith("/"))
async def addr_set(m: Message, state: FSMContext):
    data = await state.get_data()
    uid, f, p = data["uid"], data.get("f", "all"), data.get("p", 0)
    ok, note = await set_address(uid, m.text)
    if not ok:
        await m.answer(f"{note}\n\nНапиши адресу ще раз.", reply_markup=_cancel_kb(Adm(a="card", uid=uid, f=f, p=p)))
        return
    await state.clear()
    u = await _get(uid)
    if not u:  # людина тим часом сама видалила цю адресу
        await m.answer("Цієї адреси вже немає.", reply_markup=_cancel_kb())
        return
    text, markup = await _show(u, f, p, note)
    await m.answer(text, reply_markup=markup)


# ---------- написати одній людині ----------

@router.callback_query(Adm.filter(F.a == "write"))
async def write_ask(cb: CallbackQuery, callback_data: Adm, state: FSMContext):
    if not (u := await _get(callback_data.uid)):
        await _card(cb, callback_data)
        return
    await state.set_state(St.write)
    await state.set_data({"uid": u["uid"]})
    await _edit(cb, f"✍️ Наступне повідомлення піде людині: <b>{escape(_name(u))}</b>. Текст, фото чи файл. "
                    "Прийде від імені «Підтримка», і людина зможе відповісти.",
                _cancel_kb(Adm(a="card", uid=u["id"], f=callback_data.f, p=callback_data.p)))


@router.message(St.write, ~F.text.startswith("/"))
async def write_send(m: Message, state: FSMContext, bot: Bot):
    uid = (await state.get_data())["uid"]
    await state.clear()
    await support.admin_reply(m, bot, uid)  # 👌 на повідомленні — доставлено; ні — напише чому


# ---------- розсилка: чернетка ----------

AUDIENCE = {  # код -> (назва, умова)
    "all": ("Усі", "1"),
    "act": ("Активні за тиждень", "seen>=:week"),
    "addr": ("З адресою", "street!='' AND house!=''"),
    "nogrp": ("Без групи", "grp IS NULL AND id>0"),
    "dtek": ("ДТЕК", "provider='dtek' AND grp IS NOT NULL"),
    "cek": ("ЦЕК", "provider='cek' AND grp IS NOT NULL"),
}
NEWS = "news"  # вид сповіщення в «🎛 Які сповіщення»


def _aud_name(aud: str) -> str:
    return AUDIENCE[aud][0] if aud in AUDIENCE else f"Група {aud}"


async def recipients(aud: str) -> list[int]:
    """Кому піде: без тих, хто заблокував бота, вимкнув сповіщення чи саме новини."""
    cond = AUDIENCE[aud][1] if aud in AUDIENCE else "1"
    rows = await db._all(f"SELECT * FROM spots WHERE {cond} ORDER BY uid", _times())  # група — за будь-якою з адрес
    return [u["uid"] for u in db.once([
        u for u in rows if u["notify_on"] and not u["blocked"] and NEWS not in (u.get("mute") or "").split(",")
        and (aud in AUDIENCE or aud in db.user_groups(u))])]


def _bc_markup(b: dict):
    """Що бачить людина під розсилкою."""
    k = InlineKeyboardBuilder()
    if b["btn_url"]:
        k.button(text=b["btn_text"], url=b["btn_url"])
    k.button(text="🔕 Не надсилати новини", callback_data=kb.Toggle(what="news_off"))
    k.adjust(1)
    return k.as_markup()


STATUS = {"run": "⏳ іде", "done": "✅", "stop": "⏹ зупинено"}


async def _counts(bid: int) -> dict:
    return {r["st"]: r["n"] for r in await db._all("SELECT st, COUNT(*) n FROM broadcast_to WHERE bid=? GROUP BY st", (bid,))}


async def _bc_get(bid: int) -> dict | None:
    rows = await db._all("SELECT * FROM broadcasts WHERE id=?", (bid,))
    return rows[0] if rows else None


@router.callback_query(Bc.filter(F.a == "back"))
async def bc_home(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    lines = ["📣 <b>Розсилка</b>", ""]
    b = InlineKeyboardBuilder()
    b.button(text="✍️ Нова розсилка", callback_data=Bc(a="new"))
    for r in await db._all("SELECT * FROM broadcasts WHERE status!='draft' ORDER BY id DESC LIMIT 5"):
        c = await _counts(r["id"])
        lines.append(f"{_when(r['created'])} · {_aud_name(r['aud'])} · {STATUS[r['status']]} · "
                     f"надіслано {c.get('sent', 0)} з {sum(c.values())}")
        if r["status"] == "run":
            b.button(text="⏹ Зупинити ту, що йде", callback_data=Bc(a="stop", id=r["id"]))
    if len(lines) == 2:
        lines.append("Ще не було жодної.")
    b.button(text="⬅️ Адмінка", callback_data=Adm(a="home"))
    b.adjust(1)
    await _edit(cb, "\n".join(lines), b.as_markup())


@router.callback_query(Bc.filter(F.a == "new"))
async def bc_new(cb: CallbackQuery, state: FSMContext):
    await state.set_state(St.content)
    await _edit(cb, "📣 Надішли повідомлення для розсилки: текст з форматуванням, фото, відео чи файл "
                    "(одне, не альбом). Спершу покажу, як воно виглядатиме, без твого «так» нікому не піде.",
                _cancel_kb(Bc(a="back")))


@router.message(St.content, ~F.text.startswith("/"))
async def bc_content(m: Message, state: FSMContext, bot: Bot):
    if m.media_group_id:
        await m.answer("Альбом розіслати не можна: надішли одне фото чи відео з підписом.")
        return
    await state.clear()
    bid = await db.insert("INSERT INTO broadcasts(admin, msg_id, created) VALUES(?,?,?)",
                          (m.from_user.id, m.message_id, int(time.time())))
    await _preview(bot, bid)


async def _preview(bot: Bot, bid: int) -> bool:
    b = await _bc_get(bid)
    try:
        await bot.copy_message(b["admin"], b["admin"], b["msg_id"], reply_markup=_bc_markup(b))
    except TelegramBadRequest as e:
        await bot.send_message(b["admin"], f"😕 Telegram не дає це надіслати: {escape(str(e))[:200]}",
                               reply_markup=_cancel_kb(Bc(a="new")))
        return False
    text, markup = await _bc_panel(b)
    await bot.send_message(b["admin"], text, reply_markup=markup)
    return True


async def _bc_panel(b: dict) -> tuple[str, object]:
    ids, bid = await recipients(b["aud"]), b["id"]
    k = InlineKeyboardBuilder()
    for code, (title, _) in AUDIENCE.items():
        k.button(text=f"✅ {title}" if code == b["aud"] else title, callback_data=Bc(a="aud", id=bid, v=code))
    k.button(text="🔢 Лише одна група" if b["aud"] in AUDIENCE else f"✅ {_aud_name(b['aud'])}",
             callback_data=Bc(a="grps", id=bid))
    k.button(text="🔗 Змінити кнопку" if b["btn_url"] else "🔗 Додати кнопку з посиланням", callback_data=Bc(a="btn", id=bid))
    if ids:
        k.button(text=f"📣 Надіслати ({len(ids)})", callback_data=Bc(a="ask", id=bid))
    k.button(text="❌ Скасувати", callback_data=Bc(a="drop", id=bid))
    k.adjust(2, 2, 2, 1)
    return (f"👆 Так це побачать люди.\n\nКому: <b>{_aud_name(b['aud'])}</b> · отримають <b>{len(ids)}</b>\n"
            "<i>Не рахую тих, хто заблокував бота, вимкнув сповіщення або новини.</i>"), k.as_markup()


async def _draft(cb: CallbackQuery, bid: int) -> dict | None:
    b = await _bc_get(bid)
    if b and b["status"] == "draft":
        return b
    await _edit(cb, "Ця розсилка вже не чернетка.", _cancel_kb(Bc(a="back")))
    return None


@router.callback_query(Bc.filter(F.a == "aud"))
async def bc_aud(cb: CallbackQuery, callback_data: Bc):
    if not await _draft(cb, callback_data.id):
        return
    if callback_data.v in AUDIENCE or G.is_group(callback_data.v):
        await db._exec("UPDATE broadcasts SET aud=? WHERE id=?", (callback_data.v, callback_data.id))
    await _edit(cb, *await _bc_panel(await _bc_get(callback_data.id)))


@router.callback_query(Bc.filter(F.a == "grps"))
async def bc_groups(cb: CallbackQuery, callback_data: Bc):
    if not (b := await _draft(cb, callback_data.id)):
        return
    k = InlineKeyboardBuilder()
    for g in G.known():
        k.button(text=g, callback_data=Bc(a="aud", id=b["id"], v=g))
    k.button(text="⬅️ Назад", callback_data=Bc(a="aud", id=b["id"], v=b["aud"]))
    k.adjust(*[4] * -(-len(G.known()) // 4), 1)
    await _edit(cb, "🔢 Якій групі надіслати? (ДТЕК і ЦЕК разом)", k.as_markup())


@router.callback_query(Bc.filter(F.a == "btn"))
async def bc_btn_ask(cb: CallbackQuery, callback_data: Bc, state: FSMContext):
    if not (b := await _draft(cb, callback_data.id)):
        return
    await state.set_state(St.button)
    await state.set_data({"bid": b["id"]})
    await _edit(cb, "🔗 Напиши текст кнопки й посилання через «|»:\n<i>Відкрити канал | https://t.me/…</i>\n\n"
                    "Щоб прибрати кнопку, напиши «-».", _cancel_kb(Bc(a="aud", id=b["id"], v=b["aud"])))


@router.message(St.button, F.text, ~F.text.startswith("/"))
async def bc_btn_set(m: Message, state: FSMContext, bot: Bot):
    bid = (await state.get_data())["bid"]
    text, _, url = (x.strip() for x in m.text.partition("|"))
    if m.text.strip() == "-":
        text = url = ""
    elif not text or not url.startswith(("https://", "http://", "tg://")) or " " in url:
        await m.answer("Не розібрав. Приклад: <i>Відкрити канал | https://t.me/…</i>")
        return
    before = await _bc_get(bid)
    if not before or before["status"] != "draft":
        await state.clear()
        await m.answer("Ця розсилка вже не чернетка.")
        return
    await db._exec("UPDATE broadcasts SET btn_text=?, btn_url=? WHERE id=?", (text[:60], url, bid))
    if await _preview(bot, bid):
        await state.clear()
    else:  # Telegram не прийняв посилання — лишаємо попередню кнопку й чекаємо нову
        await db._exec("UPDATE broadcasts SET btn_text=?, btn_url=? WHERE id=?", (before["btn_text"], before["btn_url"], bid))


@router.callback_query(Bc.filter(F.a == "drop"))
async def bc_drop(cb: CallbackQuery, callback_data: Bc, state: FSMContext):
    await db._exec("DELETE FROM broadcasts WHERE id=? AND status='draft'", (callback_data.id,))
    await bc_home(cb, state)


@router.callback_query(Bc.filter(F.a == "ask"))
async def bc_ask(cb: CallbackQuery, callback_data: Bc):
    if not (b := await _draft(cb, callback_data.id)):
        return
    n = len(await recipients(b["aud"]))
    k = InlineKeyboardBuilder()
    k.button(text=f"✅ Так, надіслати {n}", callback_data=Bc(a="go", id=b["id"]))
    k.button(text="⬅️ Назад", callback_data=Bc(a="aud", id=b["id"], v=b["aud"]))
    k.adjust(1)
    await _edit(cb, f"Точно надіслати? <b>{_aud_name(b['aud'])}</b>, людей: <b>{n}</b>.\nВідкликати надіслане бот не вміє.",
                k.as_markup())


# ---------- розсилка: відправка ----------

_tasks: dict[int, asyncio.Task] = {}


@router.callback_query(Bc.filter(F.a == "go"))
async def bc_go(cb: CallbackQuery, callback_data: Bc, bot: Bot):
    bid = callback_data.id
    if not (b := await _draft(cb, bid)):
        return
    if not await db.broadcast_start(bid, await recipients(b["aud"])):  # друге натискання — вже запущено
        return
    await _edit(cb, *await _progress(bid))
    await db._exec("UPDATE broadcasts SET panel_id=? WHERE id=?", (cb.message.message_id, bid))
    _start(bot, bid)


@router.callback_query(Bc.filter(F.a == "stop"))
async def bc_stop(cb: CallbackQuery, callback_data: Bc):
    await db._exec("UPDATE broadcasts SET status='stop' WHERE id=? AND status='run'", (callback_data.id,))
    await _edit(cb, *await _progress(callback_data.id))


async def _progress(bid: int) -> tuple[str, object]:
    b, c = await _bc_get(bid), await _counts(bid)
    total = sum(c.values())
    head = {"run": "⏳ <b>Розсилаю…</b>", "done": "✅ <b>Розсилку завершено</b>", "stop": "⏹ <b>Розсилку зупинено</b>"}
    text = (f"{head[b['status']]}\nКому: {_aud_name(b['aud'])}\nНадіслано {c.get('sent', 0)} з {total}"
            f" · заблокували бота {c.get('blocked', 0)} · помилок {c.get('failed', 0)}")
    k = InlineKeyboardBuilder()
    if b["status"] == "run":
        k.button(text="⏹ Зупинити", callback_data=Bc(a="stop", id=bid))
    k.button(text="⬅️ Розсилка", callback_data=Bc(a="back"))
    k.adjust(1)
    return text, k.as_markup()


async def _show_progress(bot: Bot, bid: int):
    b = await _bc_get(bid)
    if not b["panel_id"]:
        return
    text, markup = await _progress(bid)
    try:
        await bot.edit_message_text(text, chat_id=b["admin"], message_id=b["panel_id"], reply_markup=markup)
    except Exception as e:  # не змінилось / видалили / ліміт — на саму розсилку не впливає
        log.debug("розсилка %s: %r", bid, e)


GONE = ("message to copy not found", "message_id_invalid", "message can't be copied")


async def _send_one(bot: Bot, b: dict, uid: int) -> str:
    """-> sent | blocked | failed | gone (адмін видалив оригінал — далі слати нічого)."""
    import notifier

    for _ in range(3):
        try:
            await bot.copy_message(uid, b["admin"], b["msg_id"], reply_markup=_bc_markup(b),
                                   disable_notification=await notifier.in_quiet(uid))
            return "sent"
        except TelegramRetryAfter as e:
            await asyncio.sleep(e.retry_after + 1)
        except TelegramForbiddenError:
            await db.set_user(uid, blocked=1)
            return "blocked"
        except TelegramBadRequest as e:
            if any(x in str(e).lower() for x in GONE):
                return "gone"
            log.warning("розсилка %s -> %s: %r", b["id"], uid, e)
            return "failed"
        except Exception as e:
            log.warning("розсилка %s -> %s: %r", b["id"], uid, e)
            return "failed"
    return "failed"


async def run(bot: Bot, bid: int):
    """Шле всім, хто ще в черзі; статус розсилки перечитуємо перед кожною пачкою — «Зупинити» діє за секунди."""
    while (b := await _bc_get(bid)) and b["status"] == "run":
        rows = await db._all("SELECT uid FROM broadcast_to WHERE bid=? AND st='' LIMIT ?", (bid, BATCH))
        if not rows:
            await db._exec("UPDATE broadcasts SET status='done' WHERE id=? AND status='run'", (bid,))
            break
        for r in rows:
            await _mark(bid, r["uid"], "sent")  # до відправки: впадемо посередині — краще не дошлемо, ніж двічі
            st = await _send_one(bot, b, r["uid"])
            if st == "gone":
                await _mark(bid, r["uid"], "failed")
                await db._exec("UPDATE broadcasts SET status='stop' WHERE id=?", (bid,))
                await bot.send_message(b["admin"], "⏹ Розсилку зупинено: оригінал повідомлення видалено з цього чату.")
                break
            if st != "sent":
                await _mark(bid, r["uid"], st)
            await asyncio.sleep(SEND_PAUSE)
        await _show_progress(bot, bid)
    await _show_progress(bot, bid)
    log.info("розсилка %s: %s", bid, await _counts(bid))


async def _mark(bid: int, uid: int, st: str):
    await db._exec("UPDATE broadcast_to SET st=? WHERE bid=? AND uid=?", (st, bid, uid))


def _start(bot: Bot, bid: int):
    async def job():
        try:
            await run(bot, bid)
        except Exception:
            log.exception("розсилка %s впала; решту дошле наступний запуск бота", bid)
        finally:
            _tasks.pop(bid, None)

    if bid not in _tasks:
        _tasks[bid] = asyncio.create_task(job())


async def resume(bot: Bot):
    """Після перезапуску: розсилки, що не дійшли до кінця."""
    for r in await db._all("SELECT id FROM broadcasts WHERE status='run'"):
        _start(bot, r["id"])


# ---------- імена ----------

async def fill_names(bot: Bot, pause: float = 1.0):
    """Разово: імена тих, хто був до адмінки (далі їх оновлює db.touch_user). По одному за секунду."""
    if await db.kv_get("names_filled"):
        return
    for u in await db._all("SELECT id FROM users WHERE name='' ORDER BY seen DESC"):
        try:
            c = await bot.get_chat(u["id"])
            await db.set_user(u["id"], name=(c.full_name or "")[:64], username=c.username or "")
        except TelegramRetryAfter as e:
            await asyncio.sleep(e.retry_after)
        except Exception as e:  # видалений акаунт — лишиться id
            log.debug("ім'я %s: %r", u["id"], e)
        await asyncio.sleep(pause)
    await db.kv_set("names_filled", "1")
