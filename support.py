"""Техпідтримка без «режимів»: людина пише -> повідомлення приходить адміну (ADMIN_IDS) -> адмін, коли зможе,
відповідає реплаєм -> людині просто приходить відповідь. Відповісти ще раз людина може реплаєм на відповідь
або кнопкою «✍️ Відповісти» під нею.

kv: «sup:<адмін>:<id повідомлення в адміна>» -> id людини (куди слати відповідь адміна);
«sup_ans:<людина>:<id відповіді в людини>» -> «1» (реплай людини на відповідь іде адміну);
«sup_last:<людина>» -> час останнього звернення (картку «хто це» шлемо, лише якщо давно не писала).
"""
import logging
import time
from html import escape

from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (CallbackQuery, KeyboardButton, Message, ReactionTypeEmoji, ReplyKeyboardMarkup,
                           ReplyKeyboardRemove)
from aiogram.utils.keyboard import InlineKeyboardBuilder

import db
import keyboards as kb
from config import ADMIN_IDS

log = logging.getLogger(__name__)
router = Router()

RATE_MAX = 10  # звернень від людини за годину — від спаму
RATE_WINDOW = 3600
CARD_GAP = 6 * 3600  # картку з даними людини — якщо не писала стільки часу
_sent: dict[int, list[float]] = {}

SUPPORT_HEAD = "💬 <b>Підтримка</b>"
ASK_TEXT = (
    "🆘 <b>Підтримка</b>\n\n"
    "Напиши, що сталося або що хочеш запропонувати. Можна зі скріншотом.\n"
    "Розробник відповість сюди, в цей чат."
)
NO_ADMIN_TEXT = "🆘 Підтримка поки не налаштована. Спробуй пізніше 🙏"
SENT_TEXT = "✅ Передав розробнику. Відповідь прийде сюди."
LIMIT_TEXT = "⏳ Забагато повідомлень за годину — дочекайся відповіді 🙏"
FAIL_TEXT = "😕 Не вдалось передати повідомлення. Спробуй трохи згодом."


class Support(StatesGroup):
    waiting = State()  # чекаємо одне повідомлення для підтримки


def _answer_kb():
    b = InlineKeyboardBuilder()
    b.button(text="✍️ Відповісти", callback_data=kb.Nav(to="support"))
    return b.as_markup()


def _allowed(uid: int) -> bool:
    now = time.time()
    _sent[uid] = [t for t in _sent.get(uid, []) if now - t < RATE_WINDOW]
    return len(_sent[uid]) < RATE_MAX


async def _react(bot: Bot, m: Message):
    try:
        await bot.set_message_reaction(m.chat.id, m.message_id, [ReactionTypeEmoji(emoji="👌")])
    except Exception:  # реакції вимкнені — не страшно
        pass


# ---------- людина -> адмін ----------

async def _ask(message: Message, state: FSMContext):
    if not ADMIN_IDS:
        await message.answer(NO_ADMIN_TEXT)
        return
    await state.set_state(Support.waiting)
    await message.answer(ASK_TEXT, reply_markup=ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text=kb.CANCEL_BTN)]], resize_keyboard=True,
        input_field_placeholder="повідомлення для підтримки"))


@router.message(Command("support"))
async def support_cmd(m: Message, state: FSMContext):
    await _ask(m, state)


@router.callback_query(kb.Nav.filter(F.to == "support"))
async def support_btn(cb: CallbackQuery, state: FSMContext):
    try:
        await cb.answer()
    except Exception:
        pass
    await _ask(cb.message, state)


async def _to_menu(m: Message, text: str):
    from handlers import _menu_text

    await m.answer(text, reply_markup=ReplyKeyboardRemove())
    await m.answer(_menu_text(await db.get_user(m.from_user.id)), reply_markup=kb.main_menu())


@router.message(Support.waiting, F.text == kb.CANCEL_BTN)
async def support_cancel(m: Message, state: FSMContext):
    await state.clear()
    await _to_menu(m, "Скасовано.")


def _card(m: Message, u: dict) -> str:
    who = m.from_user
    link = f'<a href="tg://user?id={who.id}">{escape(who.full_name or "без імені")}</a>'
    nick = f" @{escape(who.username)}" if who.username else ""
    prov = db.PROVIDER_NAME.get(u.get("provider") or "dtek", "ДТЕК")
    addr = f" · {escape(u['street'])}, {escape(u['house'])}" if u.get("street") and u.get("house") else ""
    return (f"🆘 {link}{nick} · <code>{who.id}</code>\n{prov} {u.get('grp') or '—'}{addr}\n"
            "↩️ Відповідай реплаєм на повідомлення")


async def _forward(m: Message, bot: Bot) -> bool:
    """Повідомлення людини -> адмінам (картка, якщо давно не писала, і саме повідомлення як пересилання)."""
    uid = m.from_user.id
    last = int(await db.kv_get(f"sup_last:{uid}") or 0)
    card = _card(m, await db.get_user(uid)) if time.time() - last > CARD_GAP else None
    delivered = 0
    for admin in ADMIN_IDS:
        try:
            if card:
                await bot.send_message(admin, card)
            fwd = await bot.forward_message(admin, m.chat.id, m.message_id)
        except Exception as e:  # адмін не запускав бота — пробуємо інших
            log.warning("support: не вдалось переслати адміну %s: %r", admin, e)
            continue
        await db.kv_set(f"sup:{admin}:{fwd.message_id}", str(uid))
        delivered += 1
    if delivered:
        _sent.setdefault(uid, []).append(time.time())
        await db.kv_set(f"sup_last:{uid}", str(int(time.time())))
        await db.bump("support")
    return bool(delivered)


@router.message(Support.waiting, ~F.text.startswith("/"))  # /menu, /start — у звичайні обробники
async def support_message(m: Message, state: FSMContext, bot: Bot):
    if not _allowed(m.from_user.id):
        await m.answer(LIMIT_TEXT)
        return
    if not await _forward(m, bot):
        await m.answer(FAIL_TEXT)
        return
    await state.clear()
    await _to_menu(m, SENT_TEXT)


async def _user_reply(m: Message) -> bool:
    """Фільтр: людина відповіла реплаєм на відповідь підтримки."""
    if not m.reply_to_message or not m.from_user or m.from_user.id in ADMIN_IDS:
        return False
    return bool(await db.kv_get(f"sup_ans:{m.from_user.id}:{m.reply_to_message.message_id}"))


@router.message(_user_reply, ~F.text.startswith("/"))
async def user_reply(m: Message, bot: Bot):
    if not _allowed(m.from_user.id):
        await m.answer(LIMIT_TEXT)
        return
    if await _forward(m, bot):
        await _react(bot, m)
    else:
        await m.answer(FAIL_TEXT)


# ---------- адмін -> людина ----------

async def _admin_target(m: Message) -> dict | bool:
    """Фільтр: адмін відповів реплаєм на звернення -> {"target": id людини}."""
    if not m.reply_to_message or not m.from_user or m.from_user.id not in ADMIN_IDS:
        return False
    uid = await db.kv_get(f"sup:{m.from_user.id}:{m.reply_to_message.message_id}")
    return {"target": int(uid)} if uid else False


@router.message(_admin_target, ~F.text.startswith("/"))
async def admin_reply(m: Message, bot: Bot, target: int):
    """Відповідь адміна -> людині одним повідомленням з позначкою «Підтримка»; доставку підтверджує 👌."""
    markup = _answer_kb()
    try:
        if m.text:
            sent = await bot.send_message(target, f"{SUPPORT_HEAD}\n{m.html_text}", reply_markup=markup)
        elif m.photo or m.video or m.document or m.animation or m.audio or m.voice:
            cap = SUPPORT_HEAD + (f"\n{m.html_text}" if m.caption else "")
            sent = await bot.copy_message(target, m.chat.id, m.message_id, caption=cap, reply_markup=markup)
        else:  # стікер, кружечок — без підпису
            await bot.send_message(target, SUPPORT_HEAD)
            sent = await bot.copy_message(target, m.chat.id, m.message_id, reply_markup=markup)
    except Exception as e:  # людина заблокувала бота
        log.warning("support: відповідь %s не доставлена: %r", target, e)
        await m.reply(f"😕 Не доставлено: {escape(str(e))[:200]}")
        return
    await db.kv_set(f"sup_ans:{target}:{sent.message_id}", "1")
    await _react(bot, m)
