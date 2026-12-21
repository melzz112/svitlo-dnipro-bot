"""Юзербот мовчить понад 5 хв: стани датчиків застаріли — не віримо їм ніде й кажемо адміну."""
import asyncio
import json
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import db
import diagnose
import dtek_site
import health
import notifier
import svitlobot as svb
import twins
import userbot

REAL_ALIVE = health.userbot_alive  # conftest робить юзербота «завжди живим» — тут потрібна справжня перевірка
CH = "svitlobot_kalinova_47"
SENS = {CH: {"provider": "dtek", "grp": "16.1", "street": "вул. Калинова", "house": "47"}}


class Case(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        for p in (patch.object(health, "userbot_alive", REAL_ALIVE), patch.object(twins, "sensors", return_value=SENS),
                  patch.object(svb, "SVITLOBOT_API_URL", ""), patch.object(svb, "SVITLOBOT_TOKEN_SERVICE_URL", "")):
            p.start()
            self.addCleanup(p.stop)
        self.now = int(time.time())

    async def beat(self, ago: int):
        await db.kv_set(health.BEAT_KEY, str(self.now - ago))


class AliveTests(Case):
    async def test_five_minutes(self):
        self.assertFalse(await health.userbot_alive())  # ще жодного разу не відмітився
        await self.beat(240)
        self.assertTrue(await health.userbot_alive())
        await self.beat(310)
        self.assertFalse(await health.userbot_alive())


class BeatTests(Case):
    async def run_beats(self, connected: bool):
        slept = asyncio.Event()

        async def sleep(sec):
            self.assertEqual(sec, 60)
            slept.set()
            await asyncio.Event().wait()

        with patch.object(userbot.asyncio, "sleep", sleep):
            task = asyncio.create_task(userbot.heartbeat(SimpleNamespace(is_connected=lambda: connected)))
            await slept.wait()
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def test_beats_while_connected(self):
        await self.run_beats(True)
        self.assertTrue(await health.userbot_alive())

    async def test_no_beat_without_telegram(self):
        await self.run_beats(False)
        self.assertFalse(await health.userbot_alive())

    async def test_first_beat_only_after_backfill(self):
        """Після довгого простою стани в базі старі: «живий» — лише коли канали перечитано."""
        order = []

        async def step(name):
            order.append(name)

        with patch.object(userbot, "_backfill_svb", lambda *a: step("backfill")), \
                patch.object(userbot, "heartbeat", lambda *a: step("beat")), \
                patch.object(userbot, "_join_missing_svb", AsyncMock(return_value=True)):
            await userbot._svb_background(None, {}, [])
            await asyncio.sleep(0)
        self.assertEqual(order, ["backfill", "beat"])


class DistrustTests(Case):
    async def test_group_state(self):
        await db.kv_set("svb:dtek:16.1", json.dumps({"state": "on", "on": 9, "off": 0, "maint": 0, "ts": self.now}))
        await self.beat(60)
        self.assertEqual((await svb.group_state("dtek", "16.1"))["state"], "on")
        await self.beat(400)
        self.assertIsNone(await svb.group_state("dtek", "16.1"))
        with patch.object(svb, "SVITLOBOT_API_URL", "http://relay"):  # датчики не від юзербота
            self.assertIsNotNone(await svb.group_state("dtek", "16.1"))

    async def test_group_check_waits_without_backoff(self):
        """Юзербот ожив — групи рахуємо за хвилину, а не після паузи 2×, 4×… до години."""
        await self.beat(400)
        with patch.object(notifier, "SVITLOBOT_ENABLED", True), patch.object(notifier, "_svb_next", 0.0), \
                patch.object(notifier, "_svb_fails", 0), patch.object(svb, "fetch_points", AsyncMock()) as fetch:
            await notifier.svitlobot_check(AsyncMock())
            fetch.assert_not_awaited()
            self.assertEqual(notifier._svb_fails, 0)
            self.assertLessEqual(notifier._svb_next - time.monotonic(), 60)
        self.assertFalse((await health.get("svitlobot")).get("down_since"))

    async def test_twin_event_waits_for_userbot(self):
        await db.svitlobot_tg_upsert(CH, "dtek", "16.1", "on", self.now - 3600)
        await self.beat(0)
        await twins.pending_events(self.now)
        await db.svitlobot_tg_upsert(CH, "dtek", "16.1", "off", self.now - 330)
        await self.beat(320)
        self.assertEqual(await twins.pending_events(self.now), [])
        await self.beat(0)
        self.assertEqual([e["status"] for e in await twins.pending_events(self.now)], ["off"])  # подію не загубили

    async def test_alive_sensors_and_picker(self):
        await db.svitlobot_tg_upsert(CH, "dtek", "16.1", "on", self.now - 3600)
        await self.beat(400)
        self.assertEqual(await twins.alive_sensors(self.now), {})
        # вибрати близнюка вручну можна й тоді: список датчиків від пульсу не залежить
        self.assertEqual([i[0] for i in await twins.pick_list("вул. Калинова", "45", "dtek", self.now)], [CH])

    async def test_diagnosis_ignores_stale_twin(self):
        await db.set_user(1, grp="16.1", provider="dtek", street="вул. Калинова", house="45")
        await twins.set_manual("вул. Калинова", "45", CH)
        await db.svitlobot_tg_upsert(CH, "dtek", "16.1", "off", self.now - 3600)
        with patch.object(diagnose, "get_schedule", AsyncMock(return_value={"today": {}})), \
                patch.object(dtek_site, "poll_soon"):
            await self.beat(0)
            self.assertEqual((await diagnose.diagnose(await db.get_user(1))).code, "sensor")
            await self.beat(400)
            self.assertEqual((await diagnose.diagnose(await db.get_user(1))).code, "unknown")

    async def test_dtek_all_clear_is_not_held_by_stale_twin(self):
        await db.svitlobot_tg_upsert(CH, "dtek", "16.1", "off", self.now - 3600)
        u = {"id": 1}
        both = {"src": "twin+dtek", "channel": CH, "start_ts": self.now - 3600}
        await self.beat(400)
        with patch.object(twins, "vote", AsyncMock()) as vote:
            self.assertFalse(await dtek_site._twin_holds(u, both, "вул. Калинова", "45", self.now))
            vote.assert_not_awaited()  # зв'язок не винен, що юзербот лежить
        # ДТЕК цього відключення не показував: «дали» нема звідки знати — не вигадуємо
        self.assertTrue(await dtek_site._twin_holds(u, {**both, "src": "twin"}, "вул. Калинова", "45", self.now))

    async def test_history_check_waits(self):
        await db.house_outage_open("вул. Калинова", "45", "accident", self.now - 7200)
        await db.house_outage_close("вул. Калинова", "45", self.now - 3600)
        await self.beat(400)
        await twins.history_check(self.now)
        self.assertIsNone(await db.kv_get(twins.HIST_KEY))
        await self.beat(0)
        await twins.history_check(self.now)
        self.assertEqual(await db.kv_get(twins.HIST_KEY), str(self.now - 3600))


class AdminAlertTests(Case):
    async def check(self):
        bot = AsyncMock()
        with patch.object(health, "ADMIN_IDS", [77]):
            await health.check(bot)
        return [c.args[1] for c in bot.send_message.await_args_list]

    async def test_alert_after_five_minutes_then_recovery(self):
        await self.beat(60)
        self.assertEqual(await self.check(), [])
        await self.beat(420)
        texts = await self.check()
        self.assertEqual(len(texts), 1)
        self.assertIn("Юзербот", texts[0])
        self.assertIn("7 хв", texts[0])  # рахуємо від останнього пульсу
        self.assertEqual(await self.check(), [])
        await self.beat(0)
        texts = await self.check()
        self.assertEqual(len(texts), 1)
        self.assertIn("знову працює", texts[0])

    async def test_never_started_userbot_gets_grace_then_alert(self):
        self.assertEqual(await self.check(), [])  # щойно викотили: юзербот ще піднімається
        st = await health.get("userbot")
        await db.kv_set("health:userbot", json.dumps({**st, "down_since": self.now - 301}))
        self.assertEqual(len(await self.check()), 1)
