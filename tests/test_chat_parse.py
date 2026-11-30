"""Звіти людей з чатів: помилки зі скріншотів 29.11.2026 (неправильна група / «нема» замість «є»)."""
import asyncio
import time

import pytest

import db
import groups
import handlers
from parse import parse_user


@pytest.fixture(autouse=True)
def _groups(_isolated):
    groups.register(["14.1", "15.1"])


def test_negated_off_is_not_off():
    """«дали и не отключили» — це «є», а не «нема»."""
    r = parse_user("У нас дали и не отключили, 14.1\nМб и вам сейчас подключат обратно")
    assert (r["event"], r["groups"]) == ("on", ["14.1"])


def test_state_only_for_named_group():
    """«Написали за 14.1, а виключили 15.1» — вимкнули 15.1, до 14.1 не стосується."""
    r = parse_user("Написали за 14.1 ,а виключили 15.1 и забили! Тишина!")
    assert (r["event"], r["groups"]) == ("off", ["15.1"])


def test_old_cases_still_hold():
    assert parse_user("14.1 второй раз дали на минуту и выключили 🙄")["event"] == "off"
    assert parse_user("14.1 дали Амур")["event"] == "on"
    r = parse_user("Не знаю как у 3.2, но у 5.1 выключили только что")
    assert (r["event"], r["groups"]) == ("off", ["5.1"])


def test_street_label_not_doubled():
    assert handlers._street_label("вул. Солончакова") == "вул. Солончакова"
    assert handlers._street_label("с-т Тополь") == "с-т Тополь"
    assert handlers._street_label("Шевченка") == "вул. Шевченка"


def test_chats_feed_hides_bare_plus_and_double_prefix():
    class Msg:
        def __init__(self):
            self.text = None

        async def edit_text(self, text, **kw):
            self.text = text

    class CB:
        from_user = type("U", (), {"id": 7})()
        message = Msg()

        async def answer(self, *a, **kw):
            pass

    async def run():
        await db.set_user(7, grp="14.1")
        now = int(time.time())
        rows = [{"ts": now - 60, "text": "+", "event": "off", "district": "", "street": ""},
                {"ts": now - 60, "text": "Солончакова дали вот минуту назад", "event": "on", "district": "",
                 "street": "вул. Солончакова"}]
        from unittest.mock import AsyncMock, patch
        with patch.object(db, "recent_chat_msgs", AsyncMock(return_value=rows)), \
                patch.object(db, "chat_stats", AsyncMock(return_value={})):
            cb = CB()
            await handlers.chats(cb)
        return cb.message.text

    text = asyncio.run(run())
    assert "вул. вул." not in text and "вул. Солончакова" in text
    assert "<i>+</i>" not in text
