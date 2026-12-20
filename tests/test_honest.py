"""Чесний графік: слот -> коли датчики справді ввімкнулись -> «вчасно N з M»."""
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import db
import honest
from config import TZ
from providers import Slot

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import seed_slot_history  # noqa: E402


def ts(h, mi=0, day=15):
    return int(datetime(2026, 12, day, h, mi, tzinfo=TZ).timestamp())


def sch(*slots, tomorrow=()):
    return {"today": {"1.2": [Slot(*s) for s in slots]}, "tomorrow": {"1.2": [Slot(*s) for s in tomorrow]} if tomorrow else {}}


class HonestCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = patch.object(db, "DB_PATH", str(Path(self.tmp.name) / "t.db"))
        self.p.start()
        await db.init()

    async def asyncTearDown(self):
        self.p.stop()
        self.tmp.cleanup()

    async def rows(self):
        return await db._all("SELECT * FROM slot_facts ORDER BY start_ts")

    async def facts(self, *delays):
        for i, d in enumerate(delays):
            await db._exec("INSERT INTO slot_facts VALUES('dtek','1.2',?,?,1,?,5)", (ts(1) + i, ts(2) + i, d))

    async def test_open_slot_follows_schedule_changes(self):
        await honest.note("dtek", sch((10, 14)), ts(11))
        await honest.note("dtek", sch((10, 15.5)), ts(12))
        r = await self.rows()
        self.assertEqual([(x["start_ts"], x["end_ts"]) for x in r], [(ts(10), ts(15, 30))])

    async def test_ended_slot_is_frozen(self):
        await honest.note("dtek", sch((10, 14)), ts(13, 58))
        await honest.note("dtek", sch((10, 14), (16, 18)), ts(14, 3))
        self.assertEqual([x["end_ts"] for x in await self.rows()], [ts(14)])

    async def test_cancelled_slot_and_emergency_do_not_count(self):
        await honest.note("dtek", sch((10, 14)), ts(11))
        await honest.note("dtek", sch(), ts(12))
        self.assertEqual(await self.rows(), [])
        await honest.note("dtek", sch((10, 14)), ts(11))
        await honest.note("dtek", sch((10, 14)), ts(12), emergency=True)
        self.assertEqual(await self.rows(), [])

    async def test_schedule_source_hiccup_keeps_slot(self):
        await honest.note("dtek", sch((10, 14)), ts(11))
        await honest.note("dtek", {"today": {}, "tomorrow": {}}, ts(12))
        self.assertEqual(len(await self.rows()), 1)

    async def test_over_midnight_is_one_outage(self):
        await honest.note("dtek", sch((20, 24)), ts(21))
        await honest.note("dtek", sch((20, 24), tomorrow=((0, 4),)), ts(23))
        await honest.note("dtek", sch((0, 4)), ts(0, 4, day=16))
        self.assertEqual([(x["start_ts"], x["end_ts"]) for x in await self.rows()], [(ts(20), ts(4, day=16))])

    async def sensors(self, ons, n_lit=0):
        """ons — хвилини після 14:00, коли датчик увімкнувся (None — так і не дали)."""
        for i, m in enumerate(ons):
            await db.svitlobot_tg_record(f"c{i}", "dtek", "1.2", "off", ts(10, 10))
            await db.sensor_event_add(f"c{i}", "off", ts(10, 10))
            if m is not None:
                await db.sensor_event_add(f"c{i}", "on", ts(14) + m * 60)
        for i in range(n_lit):
            await db.svitlobot_tg_record(f"lit{i}", "dtek", "1.2", "on", ts(1))
            await db.sensor_event_add(f"lit{i}", "on", ts(1))

    async def measured(self):
        await honest.note("dtek", sch((10, 14)), ts(11))
        await honest.settle(ts(18, 1))
        return (await self.rows())[0]

    async def test_settle_takes_median(self):
        await self.sensors([5, 10, 20, None, 8])
        r = await self.measured()
        self.assertEqual((r["settled"], r["delay_min"], r["sensors"]), (1, 10, 5))

    async def test_settle_waits_four_hours(self):
        await self.sensors([5, 10, 20, 8])
        await honest.note("dtek", sch((10, 14)), ts(11))
        self.assertEqual(await honest.settle(ts(17)), 0)
        self.assertEqual((await self.rows())[0]["settled"], 0)

    async def test_not_enough_dark_sensors(self):
        await self.sensors([5, 6, 7], n_lit=9)  # світло було майже в усіх — графік не застосували
        self.assertIsNone((await self.measured())["delay_min"])

    async def test_silent_userbot_is_not_a_delay(self):
        await self.sensors([None] * 5)
        self.assertIsNone((await self.measured())["delay_min"])

    async def test_line_and_summary(self):
        await self.facts(*[-5, 0, 0, 5, 5, 5, 10, 10, 12, 90])
        with patch.object(honest, "DAYS", 36500):
            self.assertEqual(await honest.line("dtek", "1.2", sch((10, 14)), ts(12)),
                             "📊 Зазвичай дають між 14:00 і 14:15 · вчасно 9 з 10")
            self.assertEqual(await honest.line("dtek", "1.2", sch((10, 14)), ts(15)), None)
            self.assertIn("9 з 10", await honest.summary("dtek", "1.2"))
            # завтрашнього графіка ще нема: «до 24:00» може бути не кінцем
            self.assertEqual(await honest.line("dtek", "1.2", sch((20, 24)), ts(21)), "📊 Вчасно 9 з 10")
            self.assertIn("між 04:00 і 04:15",
                          await honest.line("dtek", "1.2", sch((20, 24), tomorrow=((0, 4),)), ts(21)))

    async def test_few_cases_say_nothing(self):
        await self.facts(1, 2, 3)
        with patch.object(honest, "DAYS", 36500):
            self.assertIsNone(await honest.summary("dtek", "1.2"))

    def test_seed_uses_version_in_force(self):
        day = str(ts(0))
        old = {day: {"GPV1.2": {str(h): "no" if 11 <= h <= 14 else "yes" for h in range(1, 25)}}}
        new = {day: {"GPV1.2": {str(h): "no" if 11 <= h <= 15 else "first" if h == 16 else "yes" for h in range(1, 25)}}}
        early = seed_slot_history.slots_from([(ts(0), old), (ts(12), new)], ts(0), ts(23))
        self.assertEqual(early, [["1.2", ts(10), ts(15, 30)]])
        late = seed_slot_history.slots_from([(ts(0), old), (ts(17), new)], ts(0), ts(23))
        self.assertEqual(late, [["1.2", ts(10), ts(14)]])
