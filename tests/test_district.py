"""Сигнал «схоже, гасне твій район» (district.py) і його стан у живій картці."""
import json
import time
from unittest.mock import AsyncMock, patch

import card
import db
import district
import health
from providers import Slot
from test_card import CardCase
from test_diagnose import G1, NOON, NUM, ST

HOME = (48.45, 35.05)


def geo(m):
    """Точка за m метрів на північ від дому."""
    return {"lat": HOME[0] + m / 111_195, "lon": HOME[1]}


class DistrictCase(CardCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.sensors = {f"s{i}": {"provider": "dtek", "grp": G1, "street": f"вул. {i}", "house": "1", **geo(200 * i)}
                        for i in range(1, 6)}
        self.sensors["far"] = {"provider": "dtek", "grp": G1, "street": "вул. Далека", "house": "1", **geo(9000)}
        self.slots = {G1: []}
        for p in (patch.object(district, "get_schedule", AsyncMock(side_effect=lambda **kw: {"today": self.slots})),
                  patch.object(district, "TZ", NOON)):
            p.start()
            self.addCleanup(p.stop)
        await db.house_geo_set(ST, NUM, *HOME)
        for ch in self.sensors:
            await self.set(ch, "on", 7200)

    async def set(self, ch, st, ago):
        ts = int(time.time()) - ago
        await db._exec("INSERT OR REPLACE INTO svitlobot_tg(channel, provider, grp, status, changed_at, updated_at) "
                       "VALUES(?,?,?,?,?,?)", (ch, "dtek", self.sensors[ch]["grp"], st, ts, ts))

    async def blackout(self, *chans, ago=30):
        for i, ch in enumerate(chans or ("s1", "s2", "s3")):
            await self.set(ch, "off", ago + i * 10)

    async def check(self):
        await district.check(self.bot)


class SignalTests(DistrictCase):
    async def test_three_nearby_sensors_ring_once(self):
        await self.blackout()
        await self.check()
        await self.check()
        self.assertEqual(len(self.sent()), 1)
        self.assertIn("гасне твій район", self.sent()[0])
        self.assertIn("3 датчики", self.sent()[0])
        self.assertNotIn("Коли дадуть", self.sent()[0])

    async def quiet(self):
        await self.check()
        self.assertEqual(self.sent(), [])

    async def test_two_are_not_enough(self):
        await self.blackout("s1", "s2")
        await self.quiet()

    async def test_far_sensor_does_not_count(self):
        await self.blackout("s1", "s2", "far")
        await self.quiet()

    async def test_spread_over_time_does_not_count(self):
        await self.blackout("s1", "s2")
        await self.set("s3", "off", 200)
        await self.quiet()

    async def test_old_events_do_not_count(self):
        await self.blackout(ago=900)
        await self.quiet()

    async def test_schedule_is_not_a_signal(self):
        self.slots = {G1: [Slot(self.t - 0.2, self.t + 3)]}
        await self.blackout()
        await self.quiet()

    async def test_schedule_from_midnight_slot_tomorrow(self):
        base = 1_000_000.0
        with patch.object(district, "_hour", return_value=23.9):
            self.assertTrue(district.planned({"today": {G1: []}, "tomorrow": {G1: [Slot(0, 3)]}}, G1, base))

    async def test_unknown_schedule_and_emergency_are_silent(self):
        await self.blackout()
        self.slots = {}
        await self.quiet()
        self.slots = {G1: []}
        await db.set_emergency("dtek", {"since": 1, "text": "", "source": "dtek"})
        await self.quiet()

    async def test_other_group_is_not_told(self):
        await db.set_user(1, grp="2.1")
        await self.blackout()
        await self.quiet()

    async def test_far_home_is_not_told(self):
        await db.house_geo_set(ST, NUM, HOME[0] + 0.1, HOME[1])
        await self.blackout()
        await self.quiet()

    async def test_already_dark_or_muted_or_twin_lit(self):
        await self.blackout()
        with patch.object(district.status, "dark_now", AsyncMock(return_value=(True, None))):
            await self.quiet()
        await db.kv_set(district.KEY, "")
        with patch.object(district, "_twin_lit", AsyncMock(return_value=True)):
            await self.quiet()
        await db.kv_set(district.KEY, "")
        await db.set_user(1, mute="off")
        await self.quiet()

    async def test_silent_userbot(self):
        await self.blackout()
        with patch.object(health, "userbot_alive", AsyncMock(return_value=False)):
            await self.quiet()

    async def test_card_already_open(self):
        await self.off("crowd")
        await self.blackout()
        await self.check()
        self.assertEqual(len(self.sent()), 1)


class CardStateTests(DistrictCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self.blackout()
        await self.check()

    async def later(self):
        await self.patch_rec(start=int(time.time()) - 1000)
        await self.refresh()

    async def test_group_confirms_silently(self):
        self.assertTrue(await self.off())
        self.assertEqual(len(self.sent()), 1)
        self.assertIn("у твоїй групі", self.shown())

    async def test_not_confirmed_ends_silently(self):
        await self.set("s1", "on", 5)
        await self.set("s2", "on", 5)
        await self.later()
        self.assertEqual(len(self.sent()), 1)
        self.assertIn("обійшлося", self.shown())
        self.assertIsNone(await self.rec())
        self.assertTrue(await self.off())  # справжнє «погасло» після цього дзвонить
        self.assertEqual(len(self.sent()), 2)

    async def test_district_stays_dark_then_power_returns(self):
        await self.later()  # 3 з 5 поруч темні
        self.assertIn("у твоєму районі немає світла", self.shown())
        for ch in ("s1", "s2", "s3"):
            await self.set(ch, "on", 5)
        await self.refresh()
        self.assertEqual(len(self.sent()), 2)
        self.assertIn("датчики поруч", self.sent()[-1])
        self.assertIsNone(await self.rec())

    async def test_i_have_light_does_not_silence_the_real_outage(self):
        await card.said_on(self.bot, 1)
        self.assertIsNone(await self.rec())
        await self.off()
        self.assertEqual(len(self.sent()), 2)

    async def test_warning_does_not_swallow_other_pushes(self):
        self.assertFalse(await card.note_slot(self.bot, self.u, self.t + 0.1, self.t + 2))
        self.assertFalse(await card.known_dark(1))
        await self.off()
        self.assertTrue(await card.known_dark(1))

    async def test_button_makes_it_my_outage(self):
        await card.open_self(self.bot, 1, 55)
        self.assertEqual((await self.rec())["scope"], "self")
        self.assertIn("Світла немає", self.shown())

    async def test_details_do_not_send_to_the_switchboard(self):
        t = await self.more()
        self.assertNotIn("під'їзді", t)
        self.assertIn("може зникнути", t)


