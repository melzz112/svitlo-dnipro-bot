"""«⚡ Зараз» оновлюється сам, коли позапланова перевірка будинку готова."""
import asyncio
import json
import time

import pytest

import db
import dtek_site
import handlers
import keyboards as kb
import live
from tests.fake_tg import Chatting, FakeBot

UID, STREET = 1, "вул. Березинська"


class Man(Chatting):
    async def press(self, data, uid=UID):
        await super().press(data if isinstance(data, str) else data.pack(), uid=uid)

    def edits(self):
        return [m.text for m in self.bot.of("EditMessageText", UID)]


@pytest.fixture
def man(monkeypatch):
    async def verdict(g, prov, brief=False):
        return f"вердикт {g}"

    monkeypatch.setattr(handlers, "verdict", verdict)
    monkeypatch.setattr(live, "STEP_SEC", 0.01)
    monkeypatch.setattr(live, "_waiting", {})
    return Man(FakeBot())


async def checked(minutes: float, kind=None):
    """Сайт ДТЕК бачив будинок стільки хвилин тому."""
    await db.kv_set("house_seen:1", json.dumps({"kind": kind, "reason": "аварія", "ts": int(time.time() - minutes * 60)}))


async def start(minutes: float | None):
    await db.set_user(UID, grp="14.1", provider="dtek", street=STREET, house="43")
    await db.kv_set("site_probe", json.dumps({"ok": True, "ts": int(time.time())}))
    if minutes is not None:
        await checked(minutes)


async def settle():
    """Дочекатися, поки ніхто не чекає на сайт."""
    async with asyncio.timeout(3):
        while live._waiting:
            await asyncio.sleep(0.01)


def test_screen_changes_itself_when_the_check_is_done(man):
    async def go():
        await start(24)
        await man.press(kb.Nav(to="now"))
        first, = man.edits()
        assert "Востаннє перевіряв" in first and "екран оновиться сам" in first
        assert dtek_site.take_urgent(30) == [STREET]
        await asyncio.sleep(0.05)
        assert len(man.edits()) == 1  # відповіді ще немає — екран не чіпаємо
        await checked(0, "accident")
        await settle()
        _, second = man.edits()
        assert "щойно" in second and "🔴 Аварія" in second and "вердикт 14.1" in second
        assert dtek_site.take_urgent(30) == []  # вдруге сайт не питаємо
        last = man.bot.of("EditMessageText", UID)[-1]
        assert last.message_id == 5 and last.reply_markup.inline_keyboard
    asyncio.run(go())


def test_fifteen_minutes_old_too(man):
    async def go():
        await start(15)
        await man.press(kb.Nav(to="now"))
        assert "15 хв тому, оновлюю" in man.edits()[0]
        await checked(0)
        await settle()
        assert "щойно" in man.edits()[-1] and "оновлюю" not in man.edits()[-1]
    asyncio.run(go())


def test_fresh_data_no_waiting(man):
    async def go():
        await start(2)
        await man.press(kb.Nav(to="now"))
        assert not live._waiting
    asyncio.run(go())


def test_person_went_to_another_screen(man):
    """У тому самому повідомленні вже інший екран — його не затираємо."""
    async def go():
        await start(24)
        await man.press(kb.Nav(to="now"))
        await man.press(kb.Nav(to="groups"))
        assert not live._waiting
        await checked(0)
        await asyncio.sleep(0.05)
        assert len(man.edits()) == 2 and "Обери свого" in man.edits()[-1]
    asyncio.run(go())


def test_other_button_pressed_while_the_screen_is_being_drawn(man, monkeypatch):
    """Екран уже видно, а обробник «Зараз» ще не закінчив: людина встигла піти далі — чекати теж не починаємо."""
    async def go():
        await start(24)
        shown = handlers.edit

        async def slow_edit(cb, text, markup):
            msg = await shown(cb, text, markup)
            if "Востаннє перевіряв" in text:
                await man.press(kb.Nav(to="groups"))
            return msg

        monkeypatch.setattr(handlers, "edit", slow_edit)
        await man.press(kb.Nav(to="now"))
        assert not live._waiting and "Обери свого" in man.edits()[-1]
    asyncio.run(go())


def test_second_press_keeps_one_waiting(man):
    async def go():
        await start(24)
        await man.press(kb.Nav(to="now"))
        await man.press(kb.Nav(to="now"))
        assert len(live._waiting) == 1
        await checked(0)
        await settle()
        assert len(man.edits()) == 3
    asyncio.run(go())


def test_new_message_from_a_push_is_updated_itself(man):
    async def go():
        await start(24)
        await man.press(kb.Nav(to="now", arg="new"))
        await checked(0)
        await settle()
        edit, = man.bot.of("EditMessageText", UID)
        assert edit.message_id != 5 and "щойно" in edit.text  # пуш (5) не чіпаємо
    asyncio.run(go())


def test_site_refused_says_so(man):
    """Сайт відмовив, поки людина чекала, — не лишаємо «оновлюю» назавжди."""
    async def go():
        await start(15)
        await man.press(kb.Nav(to="now"))
        await db.kv_set("site_probe", json.dumps({"ok": False, "ts": int(time.time())}))
        await settle()
        assert "15 хв тому" in man.edits()[-1] and "оновлюю" not in man.edits()[-1]
    asyncio.run(go())


def test_gives_up_after_a_while(man, monkeypatch):
    monkeypatch.setattr(live, "WAIT_SEC", 0.05)

    async def go():
        await start(15)
        await man.press(kb.Nav(to="now"))
        await settle()
        assert len(man.edits()) == 2 and "оновлюю" not in man.edits()[-1]
    asyncio.run(go())


def test_deleted_message_is_not_a_problem(man, caplog):
    from aiogram.exceptions import TelegramBadRequest

    async def go():
        await start(24)
        await man.press(kb.Nav(to="now"))
        man.bot.errors[("EditMessageText", UID)] = TelegramBadRequest(method=None, message="message to edit not found")
        await checked(0)
        await settle()
        assert not [r for r in caplog.records if r.levelname == "ERROR"]
    asyncio.run(go())
