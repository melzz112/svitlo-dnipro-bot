"""Техпідтримка: людина пише -> адміну; адмін відповідає реплаєм -> людині просто приходить відповідь."""
import asyncio
import time
from types import SimpleNamespace

from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage

import db
import keyboards
import support

ADMIN, USER = 999, 42


class Msg:
    def __init__(self, uid, text="", mid=1, reply_to=None, username="petro", **media):
        self.from_user = SimpleNamespace(id=uid, full_name="Петро <Тест>", username=username)
        self.chat = SimpleNamespace(id=uid)
        self.text, self.message_id, self.reply_to_message = text, mid, reply_to
        self.html_text = text or media.get("caption", "")
        self.caption = media.get("caption")
        for k in ("photo", "video", "document", "animation", "audio", "voice"):
            setattr(self, k, media.get(k))
        self.answers, self.replies = [], []

    async def answer(self, text, reply_markup=None, **kw):
        self.answers.append((text, reply_markup))

    async def reply(self, text, **kw):
        self.replies.append(text)


def fake_bot():
    bot = SimpleNamespace(id=1, sent=[], copied=[], forwarded=[], reactions=[])
    ids = iter(range(100, 300))

    async def send_message(chat, text, **kw):
        bot.sent.append((chat, text, kw.get("reply_markup")))
        return SimpleNamespace(message_id=next(ids))

    async def copy_message(chat, from_chat, mid, **kw):
        bot.copied.append((chat, from_chat, mid, kw))
        return SimpleNamespace(message_id=next(ids))

    async def forward_message(chat, from_chat, mid, **kw):
        bot.forwarded.append((chat, from_chat, mid))
        return SimpleNamespace(message_id=next(ids))

    async def set_message_reaction(chat, mid, reaction):
        bot.reactions.append((chat, mid, reaction[0].emoji))

    bot.send_message, bot.copy_message, bot.forward_message = send_message, copy_message, forward_message
    bot.set_message_reaction = set_message_reaction
    return bot


def ctx(uid):
    return FSMContext(MemoryStorage(), StorageKey(bot_id=1, chat_id=uid, user_id=uid))


def test_write_once_then_answer_arrives(monkeypatch):
    monkeypatch.setattr(support, "ADMIN_IDS", [ADMIN])
    monkeypatch.setattr(support, "_sent", {})

    async def run():
        await db.set_user(USER, grp="14.1")
        bot, user = fake_bot(), ctx(USER)

        await support.support_cmd(Msg(USER, "/support"), user)
        assert await user.get_state() == support.Support.waiting.state

        # людина написала — і все: «передав», меню, жодного режиму
        q = Msg(USER, "Не можу додати адресу", mid=7)
        await support.support_message(q, user, bot)
        assert await user.get_state() is None
        assert q.answers[0][0] == support.SENT_TEXT
        chat, card, _ = bot.sent[0]  # картка з даними людини
        assert chat == ADMIN and "@petro" in card and "<code>42</code>" in card and "ДТЕК 14.1" in card
        assert "Петро &lt;Тест&gt;" in card
        assert bot.forwarded == [(ADMIN, USER, 7)]

        # адмін колись потім відповідає реплаєм — людині просто приходить повідомлення
        a = Msg(ADMIN, "Напиши з номером будинку", mid=50, reply_to=SimpleNamespace(message_id=101))
        found = await support._admin_target(a)
        assert found == {"target": USER}
        await support.admin_reply(a, bot, **found)
        to, text, markup = bot.sent[-1]
        assert to == USER and text == "💬 <b>Підтримка</b>\nНапиши з номером будинку"
        assert markup.inline_keyboard[0][0].text == "✍️ Відповісти"
        assert bot.reactions[-1] == (ADMIN, 50, "👌")  # доставлено — реакцією, без зайвого тексту
        assert await user.get_state() is None  # у людини нічого не «відкривається»

        # людина відповіла реплаєм на відповідь — іде адміну без картки (писала нещодавно)
        answer_id = 102
        r = Msg(USER, "Тополь 1, дякую", mid=9, reply_to=SimpleNamespace(message_id=answer_id))
        assert await support._user_reply(r)
        n_sent = len(bot.sent)
        await support.user_reply(r, bot)
        assert bot.forwarded[-1] == (ADMIN, USER, 9) and len(bot.sent) == n_sent
        assert bot.reactions[-1] == (USER, 9, "👌")

        # фото від адміна — з підписом «Підтримка»
        p = Msg(ADMIN, "", mid=51, reply_to=SimpleNamespace(message_id=103), photo=[1], caption="ось так")
        await support.admin_reply(p, bot, **await support._admin_target(p))
        assert bot.copied[-1][0] == USER and bot.copied[-1][3]["caption"] == "💬 <b>Підтримка</b>\nось так"

        # чужі реплаї — не підтримка
        assert await support._admin_target(Msg(ADMIN, "x", reply_to=SimpleNamespace(message_id=5))) is False
        assert await support._admin_target(Msg(USER, "x", reply_to=SimpleNamespace(message_id=101))) is False
        assert not await support._user_reply(Msg(USER, "x", reply_to=SimpleNamespace(message_id=5)))

    asyncio.run(run())


def test_card_again_after_long_pause(monkeypatch):
    monkeypatch.setattr(support, "ADMIN_IDS", [ADMIN])
    monkeypatch.setattr(support, "_sent", {})

    async def run():
        bot, user = fake_bot(), ctx(USER)
        await db.kv_set(f"sup_last:{USER}", str(int(time.time()) - support.CARD_GAP - 1))
        await user.set_state(support.Support.waiting)
        await support.support_message(Msg(USER, "знову я"), user, bot)
        assert bot.sent and bot.sent[0][0] == ADMIN

    asyncio.run(run())


def test_rate_limit_and_no_admin(monkeypatch):
    monkeypatch.setattr(support, "_sent", {})
    monkeypatch.setattr(support, "ADMIN_IDS", [])

    async def run():
        user = ctx(USER)
        m = Msg(USER)
        await support.support_cmd(m, user)
        assert m.answers[-1][0] == support.NO_ADMIN_TEXT and await user.get_state() is None

        monkeypatch.setattr(support, "ADMIN_IDS", [ADMIN])
        bot = fake_bot()
        for i in range(support.RATE_MAX + 1):
            await user.set_state(support.Support.waiting)
            q = Msg(USER, f"питання {i}", mid=i)
            await support.support_message(q, user, bot)
        assert q.answers[-1][0] == support.LIMIT_TEXT
        assert len(bot.forwarded) == support.RATE_MAX

    asyncio.run(run())


def test_menu_has_support_button():
    labels = [b.text for row in keyboards.main_menu().inline_keyboard for b in row]
    assert "🆘 Підтримка" in labels


def test_donate_button_in_settings(monkeypatch):
    """Банка — передостанній рядок налаштувань (і з кількома адресами); у меню, що йде під пушами про відключення, її немає."""
    import config

    url = "https://send.monobank.ua/jar/x"
    u = {"grp": "1.1", "notify_on": 1, "notify_min": 15, "street": "вул. Робоча", "house": "1"}
    monkeypatch.setattr(config, "DONATE_URL", url)
    for places in (1, 2):
        rows = keyboards.settings_kb(u, places).inline_keyboard
        assert [b.url for b in rows[-2]] == [url] and [b.text for b in rows[-1]] == ["⬅️ Меню"]
    assert not any(b.url for row in keyboards.main_menu().inline_keyboard for b in row)
    monkeypatch.setattr(config, "DONATE_URL", "")
    assert not any(b.url for row in keyboards.settings_kb(u).inline_keyboard for b in row)


def test_commands_not_eaten_by_support_state():
    """Поки бот чекає звернення, /menu лишається командою, а фото — йде в підтримку."""
    flt = ~support.F.text.startswith("/")
    assert flt.resolve(SimpleNamespace(text="/menu")) is False
    assert flt.resolve(SimpleNamespace(text="привіт"))
    assert flt.resolve(SimpleNamespace(text=None, photo=[1]))
