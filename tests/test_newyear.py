"""Новорічне привітання й передбачення: сталість, тексти, відправка без дублів, меню за датами."""
import asyncio
from datetime import datetime, timedelta

import pytest
from aiogram.exceptions import TelegramForbiddenError
from aiogram.types import User

import admin
import db
import keyboards as kb
import newyear
from tests.fake_tg import ADMIN, DP, Chatting, FakeBot

SEND_AT = newyear.START


@pytest.fixture
def chat(monkeypatch):
    monkeypatch.setattr(newyear, "ADMIN_IDS", [ADMIN])
    monkeypatch.setattr(newyear, "FRAME_SEC", 0)
    monkeypatch.setattr(admin, "SEND_PAUSE", 0)
    DP.fsm.storage.storage.clear()
    bot = FakeBot()
    bot._me = User(id=1, is_bot=True, first_name="b", username="svitlo_bot")
    return Chatting(bot)


def test_fortune_is_fixed_and_varied():
    assert newyear.fortune(7) == newyear.fortune(7)
    assert len({newyear.fortune(i) for i in range(1000)}) > 950
    assert len(set(newyear.FORTUNES)) == len(newyear.FORTUNES) == 60 and len(set(newyear.DEVICES)) == 25


def test_greeting_is_at_23_kyiv():
    assert newyear.START.isoformat() == "2026-12-31T23:00:00+02:00"


def test_menu_button_from_greeting_to_january_7():
    assert not newyear.menu_on(SEND_AT - timedelta(seconds=1))
    assert newyear.menu_on(SEND_AT) and newyear.menu_on(newyear.MENU_UNTIL - timedelta(seconds=1))
    assert not newyear.menu_on(newyear.MENU_UNTIL)
    texts = [b.text for row in kb.main_menu().inline_keyboard for b in row]
    assert not any("🔮" in t for t in texts)  # під пушами про відключення — без жартів


def test_button_reveals_fortune(chat):
    async def go():
        await db.set_user(ADMIN, grp="3.2")
        await chat.press(kb.Nav(to="fortune").pack())
        shown = [m.text for m in chat.bot.of("EditMessageText")]
        assert shown[:2] == list(newyear.FRAMES)
        assert newyear.fortune(ADMIN)[0] in shown[-1] and "черга 3.2" in shown[-1]
        share = chat.bot.of("EditMessageText")[-1].reply_markup.inline_keyboard[0][0].url
        assert "svitlo_bot%3Fstart%3Dny27" in share and "3.2" not in share
        assert all(len(b.url or "") < 2048 for b in [chat.bot.of("EditMessageText")[-1].reply_markup.inline_keyboard[0][0]])
    asyncio.run(go())


def test_friend_link_gives_teaser(chat, monkeypatch):
    async def go():
        monkeypatch.setattr(newyear, "menu_on", lambda now=None: True)
        await chat.say("/start ny27", uid=50)
        sent = [m.text for m in chat.bot.of("SendMessage", 50)]
        assert len(sent) == 2 and sent[-1] == newyear.TEASER
        assert (await db.get_user(50))["src"] == "ny27"
        chat.bot.calls.clear()
        await chat.say("/start", uid=51)
        assert len(chat.bot.of("SendMessage", 51)) == 1
    asyncio.run(go())


def test_preview_is_admin_only(chat):
    async def go():
        await chat.say("/newyear")
        assert chat.bot.screen()[0] == newyear.GREETING
        await chat.say("/newyear", uid=42)
        assert not chat.bot.of("SendMessage", 42)
    asyncio.run(go())


def test_sent_once_silently_and_only_to_willing(chat):
    async def go():
        for uid, kw in ((1, {}), (2, {"notify_on": 0}), (3, {"mute": "news"}), (4, {"blocked": 1}), (5, {})):
            await db.set_user(uid, grp="1.1", **kw)
        chat.bot.errors[("SendMessage", 5)] = TelegramForbiddenError(method=None, message="blocked")
        night = lambda: SEND_AT  # noqa: E731
        await newyear.send_all(chat.bot, night)
        await newyear.send_all(chat.bot, night)  # перезапуск уночі
        assert sorted(m.chat_id for m in chat.bot.of("SendMessage")) == [1, 5]
        assert all(m.disable_notification for m in chat.bot.of("SendMessage"))
        assert (await db.get_user(5))["blocked"] == 1
    asyncio.run(go())


def test_nothing_after_noon(chat):
    async def go():
        await db.set_user(1, grp="1.1")
        await newyear.send_all(chat.bot, lambda: newyear.SEND_UNTIL)
        assert not chat.bot.of("SendMessage")
    asyncio.run(go())


@pytest.mark.parametrize("start,sends", [(SEND_AT - timedelta(minutes=25), 1), (SEND_AT + timedelta(hours=3), 1),
                                         (newyear.SEND_UNTIL, 0)])
def test_run_waits_for_start(monkeypatch, start, sends):
    clock, at = [start], []

    class Now(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock[0]

    async def sleep(s):
        clock[0] += timedelta(seconds=s)

    async def send_all(bot):
        at.append(clock[0])

    monkeypatch.setattr(newyear, "datetime", Now)
    monkeypatch.setattr(newyear.asyncio, "sleep", sleep)
    monkeypatch.setattr(newyear, "send_all", send_all)
    asyncio.run(newyear.run(None))
    assert len(at) == sends and all(t >= SEND_AT for t in at)
