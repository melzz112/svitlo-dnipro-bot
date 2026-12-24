"""«📍 Мої адреси»: дім, робота, батьки… Кілька адрес однієї людини (таблиця places, перша — у users).

Тут лише екрани: список, картка адреси, додавання, назва, пуші по адресі, видалення. Саму адресу чи групу ставлять ті самі
екрани, що й для першої (handlers.py): вони працюють з поточною адресою людини (db.place_target).
"""
from html import escape

from aiogram import F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

import card
import db
import keyboards as kb

router = Router()

KINDS = {"home": db.HOME, "work": "💼 Робота", "folks": "👵 Батьки", "kids": "🧒 Садок чи школа", "shop": "🏪 Магазин"}
NAME_MAX = 24


class Naming(StatesGroup):
    new = State()  # назва нової адреси
    rename = State()  # нова назва наявної


def _btn(b: InlineKeyboardBuilder, text: str, a: str, pid: int = 0, v: str = ""):
    b.button(text=text, callback_data=kb.Place(a=a, p=kb.pnum(pid), v=v))


async def _screen(ev: CallbackQuery | Message, text: str, markup):
    from handlers import edit

    if isinstance(ev, CallbackQuery):
        await edit(ev, text, markup)
    else:
        await ev.answer(text, reply_markup=markup)


async def _list(ev: CallbackQuery | Message, note: str = ""):
    from handlers import place_line

    await db.place_current(ev.from_user.id)  # недодану адресу прибираємо
    mine = await db.places(ev.from_user.id)
    b = InlineKeyboardBuilder()
    blocks = []
    for u in mine:
        name = db.label(u) + ("" if u["push"] else " 🔕")
        blocks.append(f"<b>{escape(name)}</b>\n{place_line(u)}")
        _btn(b, name, "open", u["id"])
    if len(mine) < db.MAX_PLACES:
        _btn(b, "➕ Додати адресу", "new")
    b.button(text="⬅️ Налаштування", callback_data=kb.Nav(to="settings"))
    b.adjust(*[2] * (len(mine) // 2), *[1] * (len(mine) % 2), 1)
    await _screen(ev, "📍 <b>Мої адреси</b>\n\n" + ("\n\n".join(blocks) or "Поки жодної.")
                  + "\n\n<i>Стежу за кожною. У сповіщенні першим рядком буде, про яку мова.</i>"
                  + (f"\n\n{note}" if note else ""), b.as_markup())


async def _open(ev: CallbackQuery | Message, u: dict, note: str = ""):
    addr = bool(u["street"] and u["house"])
    grps = " + ".join(db.user_groups(u)) or "—"
    where = (f"{escape(u['street'])}, {escape(u['house'])}" if addr
             else f"⏳ {escape(u['addr_q'].replace('|', ', '))}: чекаю на сайт ДТЕК" if u["addr_q"]
             else "не вказана, стежу лише за групою")
    text = (f"<b>{escape(db.label(u))}</b>\n\n📍 {where}\n🔢 {db.PROVIDER_NAME[u['provider']]} · група {grps}\n"
            + ("🔔 Сповіщення по цій адресі надсилаю" if u["push"] else "🔕 Сповіщення по цій адресі вимкнені"))
    b = InlineKeyboardBuilder()
    b.button(text="📍 Змінити адресу" if addr else "📍 Вказати адресу", callback_data=kb.Nav(to="addr"))
    b.button(text="🔢 Група", callback_data=kb.Nav(to="groups"))
    _btn(b, "✏️ Назва", "name", u["id"])
    _btn(b, "🔕 Не сповіщати" if u["push"] else "🔔 Сповіщати", "push", u["id"])
    rows = [2, 2]
    if addr:
        b.button(text="🔗 Датчик-близнюк", callback_data=kb.Nav(to="twin"))
        rows.append(1)
    _btn(b, "🗑 Видалити", "del", u["id"])
    _btn(b, "⬅️ Мої адреси", "list")
    b.adjust(*rows, 2)
    await _screen(ev, text + (f"\n\n{note}" if note else ""), b.as_markup())


@router.callback_query(kb.Place.filter(F.a == "list"))
async def show_list(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    await _list(cb)


@router.callback_query(kb.Place.filter(F.a.in_({"now", "sched", "report", "chats"})))
async def switch(cb: CallbackQuery, callback_data: kb.Place):
    """Перемикач угорі екрана: той самий екран для іншої адреси."""
    import handlers

    await db.place_open(cb.from_user.id, -callback_data.p or cb.from_user.id)
    nav = kb.Nav(to=callback_data.a, arg="today" if callback_data.a == "sched" else "")
    if callback_data.a in ("now", "sched"):
        await getattr(handlers, callback_data.a)(cb, nav)
    else:
        await {"report": handlers.report_menu, "chats": handlers.chats}[callback_data.a](cb)


@router.callback_query(kb.Place.filter(F.a.in_({"open", "push", "del", "del_yes", "name"})))
async def act(cb: CallbackQuery, callback_data: kb.Place, state: FSMContext):
    await state.clear()
    uid, a = cb.from_user.id, callback_data.a
    pid = -callback_data.p or uid
    u = await db.place_open(uid, pid)
    if u["id"] != pid or not db.is_set(u):  # кнопка з давнього повідомлення: адреси вже немає
        await _list(cb)
    elif a == "open":
        await _open(cb, u)
    elif a == "push":
        await db.set_user(pid, push=0 if u["push"] else 1)
        await _open(cb, await db.get_user(pid))
    elif a == "name":
        await state.set_state(Naming.rename)
        await state.set_data({"pid": pid})
        b = InlineKeyboardBuilder()
        _btn(b, "❌ Скасувати", "open", pid)
        await _screen(cb, f"✏️ Як назвати <b>{escape(db.label(u))}</b>? Напиши, напр. <i>🏡 Дача</i>.", b.as_markup())
    elif a == "del":
        b = InlineKeyboardBuilder()
        _btn(b, "🗑 Так, видалити", "del_yes", pid)
        _btn(b, "⬅️ Ні", "open", pid)
        b.adjust(2)
        await _screen(cb, f"Видалити <b>{escape(db.label(u))}</b>? Сповіщень по цій адресі більше не буде.", b.as_markup())
    else:
        async with card._LOCK:  # цикл карток саме зараз може правити картку цієї адреси
            await db.place_del(pid)
        await _list(cb, f"🗑 <b>{escape(db.label(u))}</b> видалено.")


@router.callback_query(kb.Place.filter(F.a == "new"))
async def new(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    await db.place_current(cb.from_user.id)
    mine = await db.places(cb.from_user.id)
    if len(mine) >= db.MAX_PLACES:
        await _list(cb, f"Більше {db.MAX_PLACES} адрес не додаю. Видали непотрібну.")
        return
    b = InlineKeyboardBuilder()
    for code, name in KINDS.items():
        _btn(b, name, "kind", v=code)
    _btn(b, "✏️ Своя назва", "kind", v="own")
    b.button(text="❌ Скасувати", callback_data=kb.Nav(to="settings"))
    b.adjust(2, 2, 2, 1)
    await _screen(cb, "➕ <b>Нова адреса</b>\n\nЩо це за місце? Можна й друге «Дім» чи «Робота».", b.as_markup())


async def _add(ev: CallbackQuery | Message, state: FSMContext, name: str):
    """Порожня адреса стає поточною, а далі — звичайний екран «напиши адресу або надішли геопозицію»."""
    from handlers import ADDR_TEXT, Addr

    u = await db.place_add(ev.from_user.id, name)
    if not u:
        await _list(ev, f"Більше {db.MAX_PLACES} адрес не додаю.")
        return
    await state.set_state(Addr.waiting)
    m = ev.message if isinstance(ev, CallbackQuery) else ev
    await m.answer(f"<b>{escape(db.label(u))}</b>\n{ADDR_TEXT}", reply_markup=kb.location_kb())


@router.callback_query(kb.Place.filter(F.a == "kind"))
async def kind(cb: CallbackQuery, callback_data: kb.Place, state: FSMContext):
    if callback_data.v in KINDS:
        await _add(cb, state, KINDS[callback_data.v])
        return
    await state.set_state(Naming.new)
    b = InlineKeyboardBuilder()
    b.button(text="❌ Скасувати", callback_data=kb.Nav(to="settings"))
    await _screen(cb, "✏️ Напиши назву, напр. <i>🏡 Дача</i>.", b.as_markup())


@router.message(StateFilter(Naming), F.text, ~F.text.startswith("/"))
async def named(m: Message, state: FSMContext):
    name = " ".join(m.text.split())[:NAME_MAX]
    if await state.get_state() == Naming.new.state:
        await _add(m, state, name)
        return
    pid = (await state.get_data()).get("pid", m.from_user.id)
    await state.clear()
    others = [db.label(u) for u in await db.places(m.from_user.id) if u["id"] != pid]
    await db.set_user(pid, label=db.free_label(name, others))
    await _open(m, await db.place_open(m.from_user.id, pid))


# ---------- людина без адреси й групи пише поза екраном адреси (бот перезапустили посеред знайомства) ----------

async def _nobody(ev: Message) -> bool:
    return not await db.places(ev.from_user.id)


@router.message(StateFilter(None), F.location, _nobody)
async def hello_location(m: Message, state: FSMContext):
    from handlers import addr_location

    await addr_location(m, state)


@router.message(StateFilter(None), F.text, ~F.text.startswith("/"), _nobody)
async def hello_text(m: Message, state: FSMContext):
    from handlers import Addr, addr_skip, addr_text

    if m.text == kb.GROUP_BTN:
        await addr_skip(m, state)
        return
    await state.set_state(Addr.waiting)
    await addr_text(m, state)
