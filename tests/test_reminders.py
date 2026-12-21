"""Нагадування «через N хв вимкнуть»: відключення рівно опівночі й ті, що тривають через північ."""
import unittest
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, patch

import db
import notifier
import providers
from config import TZ
from providers import DaySchedule, Slot


class MidnightTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.bot = AsyncMock()
        self.today, self.tomorrow = [], []
        await db.set_user(1, grp="14.1", provider="dtek")  # попереджати за 15 хв

    async def tick(self, h: float):
        async def fetch(provider, *, today):
            if provider != "dtek":
                return {"today": DaySchedule(), "tomorrow": DaySchedule()}
            return {"today": DaySchedule({"14.1": self.today}, "channel"),
                    "tomorrow": DaySchedule({"14.1": self.tomorrow}, "channel")}

        with patch.object(providers, "get_schedule_days", fetch), patch.object(notifier, "now_h", return_value=h):
            await notifier.tick(self.bot)
        return [c.args[1] for c in self.bot.send_message.await_args_list]

    async def test_outage_at_midnight_is_warned_the_evening_before(self):
        self.today, self.tomorrow = [Slot(10, 12)], [Slot(0, 4)]
        self.assertEqual(await self.tick(23.5), [])  # ще рано
        texts = await self.tick(23.75)
        self.assertEqual(len(texts), 1)
        self.assertIn("Через 15 хв", texts[0])
        self.assertIn("00:00–04:00", texts[0])
        self.assertEqual(len(await self.tick(23 + 50 / 60)), 1)  # вдруге — ні

    async def test_outage_running_through_midnight_is_not_warned_again(self):
        self.today, self.tomorrow = [Slot(20, 24)], [Slot(0, 4)]
        self.assertEqual(await self.tick(23.75), [])

    async def test_continuation_is_silent_when_the_new_day_starts(self):
        self.today = [Slot(0, 4)]  # о 00:00 «завтра» стало «сьогодні»; учорашнього слота вже не видно
        self.assertEqual(await self.tick(0.0), [])

    async def test_warning_shows_the_real_end_after_midnight(self):
        self.today, self.tomorrow = [Slot(20, 24)], [Slot(0, 4)]
        self.assertIn("20:00–04:00", (await self.tick(19.75))[0])

    async def test_sure_outage_after_a_possible_one_is_warned(self):
        self.today, self.tomorrow = [Slot(22, 24, "maybe")], [Slot(0, 4)]
        self.assertEqual(len(await self.tick(23.75)), 1)

    async def test_no_duplicate_after_midnight(self):
        """00:30 і попередження за 60 хв: сказали о 23:30 — після півночі (новий день) не повторюємо."""
        await db.set_user(1, notify_min=60)
        self.tomorrow = [Slot(0.5, 4)]
        self.assertEqual(len(await self.tick(23.5)), 1)
        self.today, self.tomorrow = [Slot(0.5, 4)], []

        class NextDay(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime.now(TZ) + timedelta(days=1)

        with patch.object(notifier, "datetime", NextDay):
            self.assertEqual(len(await self.tick(0.25)), 1)
