"""«Дали світло» — на скільки; «скоро вимкнуть» не для тих, у кого вже темно; вечірнє «завтра двома словами»."""
import json
import time
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import db
import handlers
import keyboards as kb
import notifier
import outlook
import providers
import svitlobot as svb
import twins
from config import TZ
from providers import DaySchedule, Slot

G1 = "14.1"
REAL_LINE = notifier._power_line  # conftest глушить його, щоб решта тестів не ходила по графік у мережу


class LitTests(unittest.TestCase):
    def lit(self, h, today, tomorrow=None):
        return outlook.lit_text(today, tomorrow, h)

    def test_until_next_outage(self):
        self.assertEqual(self.lit(18.5, [Slot(14, 18), Slot(21.5, 24)]), "приблизно 3 год, до 21:30")
        self.assertEqual(self.lit(18.1, [Slot(21.5, 24)]), "приблизно 3 год 30 хв, до 21:30")
        self.assertEqual(self.lit(20.9, [Slot(21.5, 24)]), "приблизно 35 хв, до 21:30")

    def test_over_midnight(self):
        self.assertEqual(self.lit(22, [Slot(18, 22)], [Slot(3, 7)]), "приблизно 5 год, до 03:00 (завтра)")
        self.assertEqual(self.lit(22, [Slot(18, 22)], [Slot(0, 4)]), "приблизно 2 год, до 00:00")

    def test_possible_outage_also_ends_the_promise(self):
        self.assertEqual(self.lit(12, [Slot(14, 16, "maybe"), Slot(20, 22)]), "приблизно 2 год, до 14:00")

    def test_given_a_bit_early(self):
        self.assertEqual(self.lit(17.75, [Slot(14, 18), Slot(21.75, 24)]), "приблизно 4 год, до 21:45")

    def test_no_promise(self):
        self.assertIsNone(self.lit(12, None))  # графіка немає
        self.assertIsNone(self.lit(15, [Slot(14, 18), Slot(21, 24)]))  # за графіком ще 3 год темно, а світло є
        self.assertIsNone(self.lit(18, [Slot(14, 18), Slot(18, 20, "maybe")]))

    def test_nothing_more_today(self):
        self.assertEqual(self.lit(18, [Slot(14, 18)]), "до кінця дня відключень немає")


class TomorrowTests(unittest.TestCase):
    def test_hours_and_best_window(self):
        t = outlook.tomorrow_text([Slot(0, 4), Slot(8, 12), Slot(18, 20)])
        self.assertIn("💡 Світло буде ≈ 14 год", t)
        self.assertIn("без світла 10 год", t)
        self.assertIn("12:00–18:00", t)

    def test_window_is_in_waking_hours(self):
        self.assertIn("16:00–19:00", outlook.tomorrow_text([Slot(8, 16), Slot(19, 24)]))  # не 00:00–08:00

    def test_possible_hours_are_not_promised(self):
        t = outlook.tomorrow_text([Slot(8, 12), Slot(12, 14, "maybe")])
        self.assertIn("≈ 18 год", t)
        self.assertIn("ще 2 год під питанням", t)
        self.assertIn("14:00–23:00", t)

    def test_dark_day_falls_back_to_night(self):
        self.assertIn("00:00–07:00", outlook.tomorrow_text([Slot(7, 23)]))

    def test_dark_all_day(self):
        self.assertNotIn("вікно", outlook.tomorrow_text([Slot(0, 24)]))


class Case(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        p = patch.object(notifier, "_power_line", REAL_LINE)
        p.start()
        self.addCleanup(p.stop)
        self.bot = AsyncMock()
        self.today, self.tomorrow = [], None
        await db.set_user(1, grp=G1, provider="dtek")

    def days(self):
        return {"today": DaySchedule({G1: self.today} if self.today is not None else {}, "channel"),
                "tomorrow": DaySchedule({G1: self.tomorrow} if self.tomorrow is not None else {}, "channel")}

    def at(self, h):
        async def fetch(provider="dtek", *, today=None):
            return self.days() if provider == "dtek" else {"today": DaySchedule(), "tomorrow": DaySchedule()}

        for p in (patch.object(providers, "get_schedule_days", fetch), patch.object(notifier, "now_h", return_value=h),
                  patch.object(outlook, "now_h", return_value=h)):
            p.start()
            self.addCleanup(p.stop)

    def texts(self):
        return [c.args[1] for c in self.bot.send_message.await_args_list]


class PowerOnPushTests(Case):
    async def group_on(self):
        change = svb.Change("dtek", G1, svb.ON, svb.GroupStat("dtek", G1, on=9, off=1))
        with patch.object(notifier, "SVITLOBOT_ENABLED", True), patch.object(notifier, "_svb_next", 0.0), \
                patch.object(svb, "fetch_points", AsyncMock(return_value=[])), \
                patch.object(svb, "apply", AsyncMock(return_value=[change])):
            await notifier.svitlobot_check(self.bot)
        return self.texts()[-1]

    async def test_group_push_says_for_how_long(self):
        self.today = [Slot(14, 18), Slot(21.5, 24)]
        self.at(18.5)
        self.assertIn("приблизно 3 год, до 21:30", await self.group_on())

    async def test_emergency_no_promise(self):
        self.today = [Slot(14, 18), Slot(21.5, 24)]
        self.at(18.5)
        await db.set_emergency("dtek", {"since": 1, "text": "", "source": "dtek"})
        text = await self.group_on()
        self.assertIn("світло з'явилось", text)
        self.assertNotIn("приблизно", text)

    async def test_no_schedule_no_promise(self):
        self.today = None
        self.at(18.5)
        self.assertNotIn("графік", (await self.group_on()).lower())

    async def test_house_push(self):
        self.today = [Slot(14, 18), Slot(21.5, 24)]
        self.at(18.5)
        await notifier.house_push(self.bot, 1, "💡 у будинку світло", "on")
        self.assertIn("приблизно 3 год, до 21:30", self.texts()[-1])
        await notifier.house_push(self.bot, 1, "🕯 нема", "off")
        self.assertNotIn("приблизно", self.texts()[-1])

    async def test_house_in_two_queues_takes_the_nearest_outage(self):
        await db.set_user(1, grp_extra="2.1")
        self.at(18.5)
        days = {"today": DaySchedule({G1: [Slot(21.5, 24)], "2.1": [Slot(20.5, 22)]}), "tomorrow": DaySchedule()}
        with patch.object(providers, "get_schedule_days", AsyncMock(return_value=days)):
            await notifier.house_push(self.bot, 1, "💡 у будинку світло", "on")
        self.assertIn("до 20:30", self.texts()[-1])

    async def test_alert_push(self):
        self.today = [Slot(21.5, 24)]
        self.at(18.5)
        await db.add_alert("k", "on", G1, None, "✅ екстрене закінчилось", "dtek", "dteksite")
        await notifier.send_alerts(self.bot)
        self.assertIn("приблизно 3 год, до 21:30", self.texts()[-1])


class AlreadyDarkTests(Case):
    async def warn(self, h=17.75):
        self.at(h)
        await notifier.tick(self.bot)
        self.assertEqual(len(self.texts()), 1)
        return self.texts()[0]

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.today = [Slot(18, 22)]

    def assertDark(self, text, until="22:00"):
        self.assertNotIn("вимкнуть", text)
        self.assertIn("вже немає", text)
        self.assertIn(until, text)

    async def test_light_is_on(self):
        self.assertIn("Через 15 хв вимкнуть", await self.warn())

    async def test_house_outage_is_open(self):
        await db.kv_set("house:1", json.dumps({"start": "", "end": ""}))
        self.assertDark(await self.warn())

    async def test_house_outage_lasts_longer_than_the_slot(self):
        end = (datetime.now(TZ) + timedelta(days=1)).replace(hour=1, minute=30)
        await db.kv_set("house:1", json.dumps({"start": "", "end": f"{end:%H:%M %d.%m.%Y}"}))
        self.assertDark(await self.warn(), "01:30")

    async def test_person_said_so(self):
        await db.add_report(1, G1, "off", "dtek")
        self.assertDark(await self.warn())

    async def test_old_answer_is_outdated_by_power_return(self):
        await db.add_report(1, G1, "off", "dtek")
        await db._exec("UPDATE reports SET ts=ts-1200")
        await notifier.mark_on("dtek", G1)  # група вже отримала «дали світло»
        self.assertIn("вимкнуть", await self.warn())

    async def test_old_answer_is_outdated_by_house_outage(self):
        now = int(time.time())
        await db.add_report(1, G1, "on", "dtek")
        await db._exec("UPDATE reports SET ts=ts-1200")
        await db.kv_set("house:1", json.dumps({"start": "", "end": ""}))
        await db.kv_set("house_log:1", json.dumps([[now - 300, None]]))
        self.assertDark(await self.warn())

    async def test_person_says_light_is_on_over_group_sensors(self):
        await db.kv_set(f"svb:dtek:{G1}", json.dumps({"state": "off", "on": 0, "off": 9, "ts": int(time.time())}))
        await db.add_report(1, G1, "on", "dtek")
        self.assertIn("вимкнуть", await self.warn())

    async def test_group_sensors_are_dark(self):
        await db.kv_set(f"svb:dtek:{G1}", json.dumps({"state": "off", "on": 0, "off": 9, "ts": int(time.time())}))
        self.assertDark(await self.warn())

    async def test_twin_beats_group(self):
        await db.kv_set(f"svb:dtek:{G1}", json.dumps({"state": "off", "on": 0, "off": 9, "ts": int(time.time())}))
        await db.set_user(1, street="вул. А", house="1")
        with patch.object(twins, "sensors", return_value={"ch": {"street": "вул. Б", "house": "2", "provider": "dtek"}}):
            await twins.set_manual("вул. А", "1", "ch")
            await db.svitlobot_tg_upsert("ch", "dtek", G1, "on", int(time.time()) - 600)
            self.assertIn("вимкнуть", await self.warn())

    async def test_emergency_no_exact_promise(self):
        await db.kv_set("house:1", json.dumps({"start": "", "end": ""}))
        await db.set_emergency("dtek", {"since": 1, "text": "", "source": "dtek"})
        text = await self.warn()
        self.assertDark(text)
        self.assertIn("екстрені", text)

    async def test_unknown_tomorrow_is_at_least(self):
        self.today = [Slot(18, 24)]
        await db.kv_set("house:1", json.dumps({"start": "", "end": ""}))
        self.assertIn("щонайменше до 00:00", (await self.warn()).replace("<b>", "").replace("</b>", ""))


class EveningTests(Case):
    async def tick(self, h=20.1):
        self.at(h)
        await notifier.tick(self.bot)
        return [t for t in self.texts() if "Завтра двома словами" in t]

    async def test_sent_once(self):
        self.tomorrow = [Slot(8, 12)]
        self.assertEqual(len(await self.tick()), 1)
        self.assertEqual(len(await self.tick(21)), 1)
        self.assertIn("≈ 20 год", self.texts()[-1])

    async def test_waits_for_schedule(self):
        self.assertEqual(await self.tick(), [])
        self.tomorrow = [Slot(8, 12)]
        self.assertEqual(len(await self.tick(21.5)), 1)

    async def test_only_in_the_evening(self):
        self.tomorrow = [Slot(8, 12)]
        self.assertEqual(await self.tick(19.9), [])
        self.assertEqual(await self.tick(23.1), [])

    async def test_day_without_outages_is_news_only_after_a_bad_one(self):
        self.tomorrow = []
        self.assertEqual(await self.tick(), [])
        self.today = [Slot(8, 12)]
        await db._exec("DELETE FROM sent")
        self.assertIn("✅ Без відключень", (await self.tick())[0])

    async def test_emergency_is_mentioned(self):
        self.tomorrow = [Slot(8, 12)]
        await db.set_emergency("dtek", {"since": 1, "text": "", "source": "dtek"})
        self.assertIn("екстрені", (await self.tick())[0])

    async def test_can_be_turned_off_from_the_message(self):
        self.tomorrow = [Slot(8, 12)]
        await self.tick()
        markup = self.bot.send_message.await_args.kwargs["reply_markup"]
        data = kb.Toggle(what="evening_off")
        self.assertIn(data.pack(), [b.callback_data for r in markup.inline_keyboard for b in r])
        await db.set_user(1, mute="sched")
        cb = SimpleNamespace(from_user=SimpleNamespace(id=1), answer=AsyncMock(), message=AsyncMock())
        with patch.object(handlers, "edit", AsyncMock()):
            for _ in range(2):  # подвійне натискання не вмикає назад
                await handlers.evening_off(cb, data)
        self.assertEqual((await db.get_user(1))["mute"], "evening,sched")
        await db._exec("DELETE FROM sent")
        self.bot.reset_mock()
        self.assertEqual(await self.tick(), [])

    async def donate(self, **user):
        """Чи є банка під вечірнім пушем (кожен виклик — новий вечір)."""
        await db.set_user(1, **{"created": 0, **user})
        self.tomorrow = [Slot(8, 12)]
        await db._exec("DELETE FROM sent")
        self.bot.reset_mock()
        self.assertEqual(len(await self.tick()), 1)
        markup = self.bot.send_message.await_args.kwargs["reply_markup"]
        return any(b.url for r in markup.inline_keyboard for b in r)

    async def test_donate_once_in_two_weeks(self):
        self.assertTrue(await self.donate())
        self.assertFalse(await self.donate())
        await db.kv_set("donate:1", str(int(time.time()) - notifier.DONATE_GAP - 1))
        self.assertTrue(await self.donate())

    async def test_donate_not_for_newcomers(self):
        self.assertFalse(await self.donate(created=int(time.time()) - 86400))
        self.assertTrue(await self.donate())  # не показали — двотижнева пауза не почалась

    async def test_donate_not_in_the_dark(self):
        await db.kv_set("house:1", json.dumps({"start": "", "end": ""}))
        self.assertFalse(await self.donate())
        await db.kv_set("house:1", "")
        await db.set_emergency("dtek", {"since": 1, "text": "", "source": "dtek"})
        self.assertFalse(await self.donate())

    async def test_donate_under_morning_digest(self):
        await db.set_user(1, digest=1, created=0)
        morning = datetime.now(TZ).replace(hour=notifier.DIGEST_HOUR, minute=3)
        self.at(7.1)
        with patch.object(notifier, "datetime", wraps=datetime) as dt:
            dt.now.return_value = morning
            await notifier.morning_digest(self.bot)
        markup = self.bot.send_message.await_args.kwargs["reply_markup"]
        self.assertTrue(markup.inline_keyboard[-1][0].url)
        self.assertFalse(await self.donate())  # увечері того ж дня — вже ні

    async def test_switch_in_settings(self):
        labels = [b.text for r in kb.notif_kb({"mute": "evening"}).inline_keyboard for b in r]
        self.assertTrue(any(x.startswith("🔕") and "Завтра" in x for x in labels))
