"""Адмінка: доступ лише адміну, список і картка людини, правка групи / адреси, розсилка. Через справжній Dispatcher."""
import asyncio
import time
from datetime import datetime

import pytest
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.types import CallbackQuery, Chat, Message, MessageId, Update, User

import admin
import db
import dtek_site
import handlers
import support

ADMIN, STRANGER = 999, 42
DP = Dispatcher()
DP.include_routers(support.router, admin.router, handlers.router)  # порядок — як у bot.py


class FakeBot(Bot):
    def __init__(self):
        super().__init__("123:abc", default=DefaultBotProperties(parse_mode="HTML"))
        self.calls, self.errors, self.mid = [], {}, 1000

    async def __call__(self, method, request_timeout=None):
        name = type(method).__name__
        self.calls.append((name, method))
        err = self.errors.get((name, getattr(method, "chat_id", None)))
        if err:
            if isinstance(err, list):
                if err:
                    raise err.pop(0)
            else:
                raise err
        self.mid += 1
        if name == "CopyMessage":
            return MessageId(message_id=self.mid)
        if name == "SendMessage":
            return Message(message_id=self.mid, date=datetime.now(), chat=Chat(id=method.chat_id, type="private"))
        return True

    def of(self, name, chat=None):
        return [m for n, m in self.calls if n == name and (chat is None or m.chat_id == chat)]

    def screen(self):
        """Останній показаний екран: (текст, {напис кнопки: callback_data})."""
        m = [m for n, m in self.calls if n in ("SendMessage", "EditMessageText") and m.chat_id == ADMIN][-1]
        rows = m.reply_markup.inline_keyboard if m.reply_markup else []
        return m.text, {b.text: b.callback_data for r in rows for b in r}


class Chatting:
    def __init__(self, bot):
        self.bot, self.n = bot, 0

    async def say(self, text, uid=ADMIN, **kw):
        self.n += 1
        await DP.feed_update(self.bot, Update(update_id=self.n, message=Message(
            message_id=self.n, date=datetime.now(), chat=Chat(id=uid, type="private"),
            from_user=User(id=uid, is_bot=False, first_name="x"), text=text, **kw)))

    async def press(self, data, uid=ADMIN):
        self.n += 1
        await DP.feed_update(self.bot, Update(update_id=self.n, callback_query=CallbackQuery(
            id="1", from_user=User(id=uid, is_bot=False, first_name="x"), chat_instance="1", data=data,
            message=Message(message_id=5, date=datetime.now(), chat=Chat(id=uid, type="private"), text="old"))))

    async def tap(self, label):
        """Натиснути кнопку на екрані за початком напису."""
        _, btns = self.bot.screen()
        await self.press(next(d for t, d in btns.items() if t.startswith(label)))
        return self.bot.screen()


@pytest.fixture
def chat(monkeypatch):
    for m in (admin, support, handlers):
        monkeypatch.setattr(m, "ADMIN_IDS", [ADMIN])
    monkeypatch.setattr(admin, "SEND_PAUSE", 0)
    monkeypatch.setattr(admin, "_tasks", {})
    DP.fsm.storage.storage.clear()
    return Chatting(FakeBot())


async def people():
    now = int(time.time())
    await db.set_user(1, grp="14.1", name="Олена Коваль", username="olena", seen=now)
    await db.set_user(2, grp="3.2", provider="cek", name="Петро <b>", seen=now - 60)
    await db.set_user(3, grp="14.1", blocked=1)
    await db.set_user(4, grp="14.1", notify_on=0)
    await db.set_user(5, mute="news")


async def finished():
    while admin._tasks:
        await asyncio.gather(*admin._tasks.values())


def got(bot):
    return sorted(m.chat_id for m in bot.of("CopyMessage") if m.chat_id != ADMIN)


def test_strangers_get_silence_everywhere(chat):
    async def go():
        await people()
        await chat.say("/admin", uid=STRANGER)
        for data in (admin.Adm(a="home"), admin.Adm(a="list"), admin.Adm(a="card", uid=1),
                     admin.Adm(a="grp", uid=1, v="dtek-1.1"), admin.Adm(a="deladdr", uid=1), admin.Bc(a="new")):
            await chat.press(data.pack(), uid=STRANGER)
        bid = await db.insert("INSERT INTO broadcasts(admin, msg_id, created) VALUES(?,?,?)", (ADMIN, 1, 1))
        await chat.press(admin.Bc(a="go", id=bid).pack(), uid=STRANGER)
        # лише порожня відповідь на натискання (handlers.ack_early, однакова для будь-якої кнопки) — ні тексту, ні даних
        assert all(n == "AnswerCallbackQuery" and not m.text for n, m in chat.bot.calls)
        assert (await db.get_user(1))["grp"] == "14.1" and (await admin._bc_get(bid))["status"] == "draft"
    asyncio.run(go())


def test_list_search_and_card(chat):
    async def go():
        await people()
        await chat.say("/admin")
        text, btns = await chat.tap("👥")
        assert "Усі</b>: 5" in text and next(iter(btns)).startswith("Олена Коваль @olena · 14.1")
        assert any(t.startswith("🚫") for t in btns) and any(t.startswith("🔕") for t in btns)
        text, _ = await chat.tap("Заблокували")
        assert "Заблокували бота</b>: 1" in text
        await chat.tap("🔎")
        await chat.say("ОЛЕНА")
        assert "знайшов 1" in chat.bot.screen()[0]
        await chat.say("3.2")
        text, _ = await chat.tap("Петро")
        assert "Петро &lt;b&gt;" in text and "ЦЕК" in text
        assert await admin._get(777) is None
        await chat.press(admin.Adm(a="card", uid=777).pack())
        assert "немає" in chat.bot.screen()[0] and await admin._get(777) is None  # не створили випадково
    asyncio.run(go())


def test_pages(chat):
    async def go():
        for i in range(1, 24):
            await db.set_user(i, name=f"u{i}", seen=i)
        await chat.press(admin.Adm(a="list", p=2).pack())
        _, btns = chat.bot.screen()
        assert [t.split()[0] for t in btns][:4] == ["u3", "u2", "u1", "◀️"] and "3/3" in btns
    asyncio.run(go())


def test_change_group_and_settings(chat):
    async def go():
        await people()
        await db.set_user(1, grp_extra="17.1")
        await chat.press(admin.Adm(a="card", uid=1).pack())
        await chat.tap("🔢")
        await chat.tap("ЦЕК")
        assert (await db.get_user(1))["provider"] == "dtek"  # поки групу не обрано — нічого
        await chat.tap("2.1")
        u = await db.get_user(1)
        assert (u["provider"], u["grp"], u["grp_extra"]) == ("cek", "2.1", "")
        assert await db.kv_get("grp_pin:1") == "1"
        await chat.tap("🔕 Вимкнути")
        await chat.tap("30 хв")
        await chat.tap("🎛")
        await chat.tap("✅ 📅")
        u = await db.get_user(1)
        assert (u["notify_on"], u["self_off"], u["notify_min"], u["mute"]) == (0, 1, 30, "sched")
        assert not chat.bot.of("SendMessage", 1)  # людині нічого не писали
    asyncio.run(go())


def test_change_address(chat, monkeypatch):
    async def go():
        async def blocked():
            return True

        monkeypatch.setattr(dtek_site, "site_blocked", blocked)  # без мережі: лише довідник
        await people()
        await db.save_houses("вул. Тестова", [("5", ["17.1", "13.1"], ""), ("7", [], "ЦЕК 2.1")])
        await db.kv_set("house:1", "{}")
        await chat.press(admin.Adm(a="card", uid=1).pack())
        await chat.tap("📍")
        await chat.say("Тестова 99")
        assert "немає будинку 99" in chat.bot.screen()[0] and not (await db.get_user(1))["street"]
        await chat.say("Тестова 5")
        u = await db.get_user(1)
        assert (u["street"], u["house"]) == ("вул. Тестова", "5") and set(db.user_groups(u)) == {"17.1", "13.1"}
        assert not await db.kv_get("house:1")
        assert not (await db.get_user(ADMIN)).get("street")  # адреса самого адміна не змінилась
        await chat.tap("🗑")
        assert (await db.get_user(1))["street"] == ""
        assert (await admin.set_address(1, "Тестова 7"))[0]
        assert (await db.get_user(1))["provider"] == "cek"
    asyncio.run(go())


def test_write_to_one_person(chat):
    async def go():
        await people()
        await chat.press(admin.Adm(a="card", uid=1).pack())
        await chat.tap("✍️")
        await chat.say("Привіт")
        assert "Привіт" in chat.bot.of("SendMessage", 1)[0].text
        await chat.say("ще")  # режим одноразовий
        assert len(chat.bot.of("SendMessage", 1)) == 1
    asyncio.run(go())


def test_broadcast_only_after_confirm_and_only_to_willing(chat):
    async def go():
        await people()
        await chat.say("/admin")
        await chat.tap("📣")
        await chat.tap("✍️")
        await chat.say("Реклама")
        text, btns = chat.bot.screen()
        assert "отримають <b>2</b>" in text and got(chat.bot) == []  # заблокований, без сповіщень, без новин — ні
        await chat.tap("🔗")
        await chat.say("без посилання")
        await chat.say("Канал | https://t.me/x")
        assert chat.bot.of("CopyMessage", ADMIN)[-1].reply_markup.inline_keyboard[0][0].url == "https://t.me/x"
        await chat.tap("📣")
        go_data = chat.bot.screen()[1]["✅ Так, надіслати 2"]
        assert got(chat.bot) == []
        await chat.press(go_data)
        await chat.press(go_data)  # подвійне натискання
        await finished()
        assert got(chat.bot) == [1, 2]
        assert "Надіслано 2 з 2" in [m.text for m in chat.bot.of("EditMessageText") if "завершено" in m.text][-1]
    asyncio.run(go())


def test_broadcast_to_group(chat):
    async def go():
        await people()
        await db.set_user(6, grp="1.1", grp_extra="14.1")
        assert await admin.recipients("14.1") == [1, 6]
        assert await admin.recipients("cek") == [2]
    asyncio.run(go())


async def started(uids):
    bid = await db.insert("INSERT INTO broadcasts(admin, msg_id, created) VALUES(?,?,?)", (ADMIN, 7, 1))
    assert await db.broadcast_start(bid, uids)
    assert not await db.broadcast_start(bid, uids)
    return bid


def test_broadcast_errors_and_flood_wait(chat, monkeypatch):
    async def go():
        waits, real = [], asyncio.sleep

        async def sleep(s):
            waits.append(s)
            await real(0)

        monkeypatch.setattr(admin.asyncio, "sleep", sleep)
        chat.bot.errors = {("CopyMessage", 1): TelegramForbiddenError(None, "bot was blocked"),
                           ("CopyMessage", 2): [TelegramRetryAfter(None, "flood", 7)],
                           ("CopyMessage", 3): TelegramBadRequest(None, "chat not found")}
        bid = await started([1, 2, 3, 4])
        await admin.run(chat.bot, bid)
        assert await admin._counts(bid) == {"blocked": 1, "sent": 2, "failed": 1}
        assert 8 in waits and (await db.get_user(1))["blocked"] == 1
        assert (await admin._bc_get(bid))["status"] == "done"
    asyncio.run(go())


def test_restart_continues_without_duplicates(chat):
    async def go():
        bid = await started([1, 2, 3])
        await admin._mark(bid, 1, "sent")  # бот перезапустили після першої людини
        await admin.resume(chat.bot)
        await finished()
        assert got(chat.bot) == [2, 3]
    asyncio.run(go())


def test_stop_and_deleted_original(chat):
    async def go():
        bid = await started([1, 2])
        await chat.press(admin.Bc(a="stop", id=bid).pack())
        await admin.run(chat.bot, bid)
        assert got(chat.bot) == []
        chat.bot.errors = {("CopyMessage", 1): TelegramBadRequest(None, "message to copy not found")}
        bid = await started([1, 2])
        await admin.run(chat.bot, bid)
        assert (await admin._bc_get(bid))["status"] == "stop" and got(chat.bot) == [1]
    asyncio.run(go())


def test_person_turns_news_off(chat):
    async def go():
        await people()
        await chat.press(handlers.kb.Toggle(what="news_off").pack(), uid=1)
        assert (await db.get_user(1))["mute"] == "news"
        assert await admin.recipients("all") == [2]
    asyncio.run(go())
