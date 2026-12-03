import json
import time
import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import db
import dtek_site
import insights
import notifier
from config import TZ

ST = "вул. Тестова"


def H(num, kind=None, start="", end="", groups=("1.1",)):
    return dtek_site.House(ST, num, list(groups), kind, "", start, end, "")


def fmt(ts):
    return datetime.fromtimestamp(ts, TZ).strftime("%H:%M %d.%m.%Y")


class ForecastTests(unittest.IsolatedAsyncioTestCase):
    async def test_ended_outage_is_logged_and_feeds_forecast(self):
        now = int(time.time()) // 60 * 60
        start, planned = now - 3 * 3600, now - 3600
        await dtek_site.remember(ST, [H("1", "emergency", fmt(start), fmt(planned)), H("2", "emergency", fmt(start), fmt(planned))])
        n = await insights.record_ended(ST, [H("1"), H("2", "emergency", fmt(start), fmt(planned))], now=now)
        self.assertEqual(n, 1)  # будинок 1 дали, 2 — ще ні
        rows = await db._all("SELECT * FROM outage_log")
        self.assertEqual((rows[0]["kind"], rows[0]["start_ts"], rows[0]["planned_end_ts"], rows[0]["houses"]),
                         ("emergency", start, planned, 1))

        # ще дві такі ж на цій вулиці: ДТЕК обіцяв на годину раніше, ніж дали
        for i in (1, 2):
            s = start - i * 86400
            await db._exec("INSERT INTO outage_log VALUES(?,?,?,?,?,?,?,?)",
                           (ST, "1.1", "emergency", "", s, s + 3 * 3600, s + 2 * 3600, 5))
        fc = await insights.forecast("emergency", ST, "1.1", fmt(now - 600), fmt(now + 3600), now=now)
        self.assertIn("пізніше, ніж обіцяє ДТЕК", fc)
        self.assertIn(f"≈ <b>{datetime.fromtimestamp(now + 7200, TZ):%H:%M}</b>", fc)
        self.assertIn("за 3 схожими випадками на цій вулиці", fc)
        self.assertIsNone(await insights.forecast("schedule", ST, "1.1"))
        self.assertIsNone(await insights.forecast("planned", ST, "1.1"))  # таких випадків немає

    async def test_stale_previous_state_is_not_logged(self):
        now = int(time.time())
        await dtek_site.remember(ST, [H("1", "emergency", fmt(now - 7200), fmt(now))])
        await db._exec("UPDATE site_houses SET ts=?", (now - 3 * 3600,))  # давно не дивились
        self.assertEqual(await insights.record_ended(ST, [H("1")], now=now), 0)


class AccuracyTests(unittest.IsolatedAsyncioTestCase):
    def test_states(self):
        self.assertEqual(insights.said_state("🟢 <b>Світло є</b>\n..."), "on")
        self.assertEqual(insights.said_state("🟢 <b>Світло є, але не в усіх</b>"), None)
        self.assertEqual(insights.said_state("🔴 <b>Світла немає</b>"), "off")
        self.assertEqual(insights.said_state("🟠 <b>Частина групи без світла</b>"), None)
        self.assertEqual(insights.truth_state({"on": 9, "off": 1}), "on")
        self.assertEqual(insights.truth_state({"on": 1, "off": 9}), "off")
        self.assertIsNone(insights.truth_state({"on": 5, "off": 5}))
        self.assertIsNone(insights.truth_state({"on": 3, "off": 0}))  # мало датчиків
        self.assertIsNone(insights.truth_state({"on": 9, "off": 0, "weak": True}))

    async def test_sample_and_report(self):
        states = {"1.1": {"on": 10, "off": 0}, "2.1": {"on": 0, "off": 10}, "3.1": None}
        verdicts = {"1.1": "🟢 <b>Світло є</b>", "2.1": "🟢 <b>Світло має бути</b>", "3.1": "🔴 x"}
        with patch("svitlobot.group_state", AsyncMock(side_effect=lambda p, g: states[g])), \
                patch("status.verdict", AsyncMock(side_effect=lambda g, p: verdicts[g])):
            n = await insights.accuracy_sample([("dtek", "1.1"), ("dtek", "2.1"), ("dtek", "3.1")], force=True)
        self.assertEqual(n, 2)
        a = await insights.accuracy()
        self.assertEqual((a["n"], a["ok"], a["pct"], a["miss_on"], a["miss_off"]), (2, 1, 50, 1, 0))
        self.assertIsNone(await insights.accuracy_line())  # замало порівнянь, людям не показуємо
        now = int(time.time())
        for _ in range(70):
            await db._exec("INSERT INTO accuracy VALUES(?,?,?,?,?)", (now, "dtek", "1.1", "on", "on"))
        self.assertIn("Точність бота за тиждень: 99%", await insights.accuracy_line())


class Msg(SimpleNamespace):
    pass


class NotifyTests(unittest.IsolatedAsyncioTestCase):
    def bot(self):
        bot = AsyncMock()
        self.n = 100

        async def send_message(uid, text, **kw):
            self.n += 1
            return Msg(message_id=self.n)

        bot.send_message.side_effect = send_message
        return bot

    def test_muted(self):
        u = {"mute": "group,off"}
        self.assertTrue(notifier.muted(u, ("group", "on")))
        self.assertTrue(notifier.muted(u, ("house", "off")))
        self.assertFalse(notifier.muted(u, ("house", "on")))
        self.assertFalse(notifier.muted(u, ("sched", None)))
        self.assertFalse(notifier.muted({"mute": ""}, ("group", "off")))

    async def test_send_respects_mute(self):
        await db.set_user(1, grp="1.1", mute="sched")
        bot = self.bot()
        self.assertIsNone(await notifier._send(bot, 1, "графік", cat=("sched", None)))
        self.assertIsNotNone(await notifier._send(bot, 1, "нагадування", cat=("warn", "off")))
        self.assertEqual(bot.send_message.await_count, 1)

    async def test_house_outage_is_one_message(self):
        await db.set_user(1, grp="1.1")
        bot = self.bot()
        await notifier.house_push(bot, 1, "🏠 нема світла", "off")
        await notifier.house_push(bot, 1, "🏠 продовжено", "upd")
        await notifier.house_push(bot, 1, "🏠 продовжено ще", "upd")
        self.assertEqual(bot.send_message.await_count, 1)
        self.assertEqual(bot.edit_message_text.await_count, 2)
        self.assertEqual(bot.edit_message_text.await_args.kwargs["message_id"], 101)
        await notifier.house_push(bot, 1, "✅ світло мало з'явитися", "on")
        self.assertIn("Світло з'явилося", bot.edit_message_text.await_args.args[0])
        self.assertIn("продовжено ще", bot.edit_message_text.await_args.args[0])
        self.assertEqual(bot.send_message.await_args.kwargs["reply_to_message_id"], 101)
        await notifier.house_push(bot, 1, "🏠 знову нема", "off")  # нове відключення — нове повідомлення
        self.assertEqual(bot.send_message.await_count, 3)
        self.assertEqual(json.loads(await db.kv_get("housemsg:1"))["id"], 103)

    async def test_house_on_only(self):
        await db.set_user(1, grp="1.1", mute="off")
        bot = self.bot()
        await notifier.house_push(bot, 1, "🏠 нема світла", "off")
        await notifier.house_push(bot, 1, "🏠 продовжено", "upd")
        await notifier.house_push(bot, 1, "✅ дали", "on")
        self.assertEqual([c.args[1] for c in bot.send_message.await_args_list], ["✅ дали"])
        bot.edit_message_text.assert_not_awaited()
