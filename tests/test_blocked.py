"""Заблокував бота ≠ сам вимкнув сповіщення: перше знімає /start, друге — лише сама людина."""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiogram.exceptions import TelegramForbiddenError

import db
import handlers
import keyboards as kb
import notifier


def forbidden():
    return TelegramForbiddenError(method=None, message="Forbidden: bot was blocked by the user")


def message(text="/start", uid=1):
    return SimpleNamespace(from_user=SimpleNamespace(id=uid), text=text, answer=AsyncMock())


def callbacks(call):
    markup = call.kwargs.get("reply_markup")
    return [b.callback_data for row in getattr(markup, "inline_keyboard", []) for b in row]


class BlockedTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await db.set_user(1, grp="14.1", provider="dtek")
        self.bot = AsyncMock()

    async def start(self, text="/start"):
        m = message(text)
        await handlers.start(m, AsyncMock())
        return m

    async def press(self, handler, data):
        cb = SimpleNamespace(from_user=SimpleNamespace(id=1), answer=AsyncMock(), message=AsyncMock())
        with patch.object(handlers, "edit", AsyncMock()) as edit:
            await handler(cb, data)
        return edit

    async def block(self):
        self.bot.send_message.side_effect = forbidden()
        await notifier._send(self.bot, 1, "привіт")
        self.bot.send_message.side_effect = None

    async def test_block_is_kept_apart_from_the_switch(self):
        await self.block()
        u = await db.get_user(1)
        self.assertEqual((u["notify_on"], u["blocked"]), (1, 1))
        self.assertFalse(db.wants_push(u))
        self.assertEqual(await db.users_in_group("dtek", "14.1"), [])

    async def test_blocked_poll_marks_block(self):
        import twins

        self.bot.send_message.side_effect = forbidden()
        poll = twins.Poll(1, "вул. А", "1", "ch", "ch:1")
        with patch.object(twins, "plan_event", AsyncMock(return_value=([], [poll]))), \
                patch.object(twins, "sensors", return_value={"ch": {"street": "вул. Б", "house": "2"}}):
            await notifier._twin_event(self.bot, {"channel": "ch", "event": "ch:1"}, 0, {}, [])
        u = await db.get_user(1)
        self.assertEqual((u["notify_on"], u["blocked"]), (1, 1))

    async def test_start_brings_pushes_back(self):
        await self.block()
        m = await self.start()
        self.assertTrue(db.wants_push(await db.get_user(1)))
        self.assertEqual(m.answer.await_count, 1)  # лише меню, без пропозиції

    async def test_self_disabled_stays_off(self):
        await self.press(handlers.notify, kb.Notify(value=0))
        await self.block()
        m = await self.start()
        u = await db.get_user(1)
        self.assertEqual((u["notify_on"], u["blocked"]), (0, 0))
        self.assertEqual(m.answer.await_count, 1)  # сам вимкнув — не вмовляємо

    async def test_old_record_with_unknown_reason_gets_a_button(self):
        await db.set_user(1, notify_on=0)  # так виглядають записи до цієї зміни
        m = await self.start()
        self.assertEqual((await db.get_user(1))["notify_on"], 0)  # самі не вмикаємо
        self.assertIn(kb.Toggle(what="push_on").pack(), callbacks(m.answer.await_args))
        for _ in range(2):  # подвійне натискання не вимикає назад
            await self.press(handlers.push_on, kb.Toggle(what="push_on"))
        self.assertTrue(db.wants_push(await db.get_user(1)))
        self.assertEqual((await self.start()).answer.await_count, 1)

    async def test_menu_does_not_nag(self):
        await db.set_user(1, notify_on=0)
        self.assertEqual((await self.start("/menu")).answer.await_count, 1)

    async def test_settings_are_honest_while_blocked(self):
        await self.block()
        u = await db.get_user(1)
        labels = [b.text for row in kb.settings_kb(u).inline_keyboard for b in row]
        self.assertIn("🔕 Сповіщення: вимк", labels)
        await self.press(handlers.notify, kb.Notify(value=0))
        self.assertTrue(db.wants_push(await db.get_user(1)))

    async def test_digest_and_house_pushes_skip_blocked(self):
        import dtek_site

        await db.set_user(1, digest=1, street="вул. А", house="1", blocked=1)
        with patch.object(notifier, "DIGEST_HOUR", notifier.datetime.now(notifier.TZ).hour):
            await notifier.morning_digest(self.bot)
        self.bot.send_message.assert_not_awaited()
        h = dtek_site.House("вул. А", "1", ["14.1"], "emergency", "екстрені", "10:00 22.12.2026", "18:00 22.12.2026")
        out = await dtek_site.apply_users(dtek_site.Probe([h]), await db.users_with_address())
        self.assertEqual([x for x in out if x[2] != "info"], [])
        await db.set_user(1, blocked=0)
        await db.kv_set("house:1", "")
        out = await dtek_site.apply_users(dtek_site.Probe([h]), await db.users_with_address())
        self.assertEqual([x[2] for x in out if x[2] != "info"], ["off"])  # не заблокував — пуш є
