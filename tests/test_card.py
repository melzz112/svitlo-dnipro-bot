"""Жива картка відключення: одне повідомлення, стани, звук лише на «погасло», «дали» і сильний зсув строку."""
import json
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiogram.exceptions import TelegramBadRequest

import card
import db
import handlers
import honest
import keyboards as kb
import notifier
import svitlobot as svb
from providers import Slot
from test_diagnose import G1, NOON, Case, at


class CardCase(Case):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        for p in (patch.object(card, "CARD_MODE", "all"), patch.object(card, "get_schedule", AsyncMock(
                side_effect=lambda **kw: {"today": self.slots})),
                patch.object(card, "TZ", NOON), patch.object(honest, "TZ", NOON), patch.object(notifier, "TZ", NOON)):
            p.start()
            self.addCleanup(p.stop)
        card._checked.clear()
        self.ids = iter(range(100, 200))
        self.bot = AsyncMock()
        self.bot.send_message.side_effect = lambda *a, **k: SimpleNamespace(message_id=next(self.ids))
        self.u = await db.get_user(1)

    def sent(self):
        return [c.args[1] for c in self.bot.send_message.await_args_list]

    def shown(self):
        """Що людина бачить у картці: остання правка або саме повідомлення."""
        e = self.bot.edit_message_text.await_args_list
        return e[-1].args[0] if e else self.sent()[-1]

    def shown_edit(self):
        return self.bot.edit_message_text.await_args_list[-1].args[0]

    async def refresh(self):
        card._checked.clear()
        await card.refresh_all(self.bot)

    async def rec(self):
        return json.loads(await db.kv_get("card:1") or "null")

    async def more(self):
        await card.toggle_more(self.bot, 1)
        return self.shown()

    async def patch_rec(self, **kw):
        await db.kv_set("card:1", json.dumps({**await self.rec(), **kw}))

    async def group_sensors(self, on, off):
        state = "on" if on > off else "off"
        await db.kv_set(f"svb:dtek:{G1}", json.dumps({"state": state, "on": on, "off": off, "ts": int(time.time())}))

    async def house_off(self, end):
        await self.site("accident", end)
        await db.kv_set("house:1", json.dumps({"start": at(-60), "end": end}))
        await notifier.house_push(self.bot, 1, "x", "off")

    async def off(self, src="sensors"):
        return await card.group_event(self.bot, self.u, G1, "off", src)

    async def on(self, src="sensors"):
        return await card.group_event(self.bot, self.u, G1, "on", src)


class OneMessageTests(CardCase):
    async def test_many_sources_one_message(self):
        await self.group_sensors(1, 10)
        self.assertTrue(await self.off())
        self.assertTrue(await self.off("crowd"))
        await notifier.house_push(self.bot, 1, "🏠 нема світла", "off")
        await notifier.house_push(self.bot, 1, "🏠 продовжено", "upd")
        self.assertEqual(len(self.sent()), 1)

    async def test_unchanged_card_is_not_edited(self):
        await self.group_sensors(1, 10)
        await self.off()
        await self.refresh()
        self.bot.edit_message_text.assert_not_awaited()

    async def test_change_is_a_silent_edit(self):
        await self.group_sensors(1, 10)
        await self.off()
        self.assertIn("10 із 11", await self.more())
        await self.group_sensors(3, 8)
        await self.refresh()
        self.assertEqual(len(self.sent()), 1)
        self.assertIn("8 із 11", self.shown())

    async def test_off_for_others_while_rolled_out_to_admin(self):
        with patch.object(card, "CARD_MODE", "admin"), patch.object(card, "ADMIN_IDS", [77]):
            self.assertFalse(await self.off())
            await notifier.house_push(self.bot, 1, "🏠 старий пуш", "off")
        self.assertEqual(self.sent(), ["🏠 старий пуш"])
        self.assertIsNone(await self.rec())

    async def test_mute_is_respected(self):
        await db.set_user(1, mute="off")
        self.u = await db.get_user(1)
        self.assertTrue(await self.off())
        self.assertEqual(self.sent(), [])
        self.assertFalse(await self.on())  # картки не було — «дали» прийде звичайним пушем


class TextTests(CardCase):
    async def test_schedule(self):
        self.slots = {G1: [Slot(self.t - 1, self.t + 2)]}
        await self.group_sensors(1, 10)
        await self.off()
        t = self.shown()
        self.assertIn("немає світла", t)
        self.assertIn(card.clock(card.h_ts(self.t + 2)), t)
        self.assertNotIn("датчиків", t)  # у пуші лише головне, решта — під кнопкою
        t = await self.more()
        self.assertIn("Не лише в тебе: 10 із 11", t)
        self.assertIn("це за графіком", t)

    async def test_honest_window(self):
        self.slots = {G1: [Slot(self.t - 1, self.t + 2)]}
        with patch.object(honest, "stats", AsyncMock(return_value={"n": 20, "ok": 15, "lo": -10, "hi": 20})):
            await self.off()
        self.assertIn("приблизно між", self.shown())

    async def test_emergency_has_no_time(self):
        self.slots = {G1: [Slot(self.t - 1, self.t + 2)]}
        await db.set_emergency("dtek", {"since": 1, "text": "", "source": "dtek"})
        await self.off()
        self.assertIn("невідомо", self.shown())
        self.assertNotIn(card.clock(card.h_ts(self.t + 2)), self.shown())

    async def test_dtek_reason_is_under_details(self):
        await self.house_off(at(90))
        t = self.shown()
        self.assertIn("У твоєму будинку", t)
        self.assertIn(at(90)[:5], t)
        self.assertNotIn("варійн", t)
        t = await self.more()
        self.assertIn("ДТЕК уже знає", t)
        self.assertIn("варійн", t)
        await card.toggle_more(self.bot, 1)
        self.assertNotIn("варійн", self.shown())

    async def test_delayed(self):
        await self.group_sensors(1, 10)
        await self.off()
        await self.patch_rec(eta=[self.now() - 1200, self.now() - 1200, ""])
        await self.refresh()
        self.assertIn("Мали дати", self.shown())
        self.assertIn("ще чекаємо", self.shown())

    async def test_delayed_without_any_sensor_asks_instead_of_claiming(self):
        await self.off("crowd")
        await self.patch_rec(eta=[self.now() - 1200, self.now() - 1200, ""])
        await self.refresh()
        self.assertIn("дали в тебе?", self.shown())

    def now(self):
        return int(time.time())


class SoundTests(CardCase):
    async def test_big_shift_rings_small_does_not(self):
        await self.house_off(at(60))
        await self.site("accident", at(85))
        for _ in range(3):
            await self.refresh()
        self.assertEqual(len(self.sent()), 1)
        end = at(240)  # один раз: інакше на межі хвилин очікуємо вже інший час
        await self.site("accident", end)
        for _ in range(3):
            await self.refresh()
        self.assertEqual(len(self.sent()), 2)  # один раз зі звуком
        self.assertIn(end[:5], self.sent()[-1])
        self.bot.delete_message.assert_awaited_once()  # стару картку прибрали — вона лишається одна

    async def test_power_back_is_a_new_message_and_card_is_closed(self):
        await self.group_sensors(1, 10)
        await self.off()
        await self.patch_rec(start=int(time.time()) - 3 * 3600 - 40 * 60)
        self.assertTrue(await self.on())
        self.assertEqual(len(self.sent()), 2)
        self.assertIn("дали", self.sent()[-1])
        self.assertIn("3 год 40 хв", self.sent()[-1])
        self.assertIn("✅", self.shown())
        self.assertIsNone(await self.rec())
        self.assertTrue(await self.on("crowd"))  # друге «дали» — вже не новина
        self.assertEqual(len(self.sent()), 2)

    async def crowd_on(self):
        """Чати: 5 людей «дали», 1 «нема» — «почали вмикати» (partial)."""
        for i in range(6):
            await db.add_chat_msg("чат", "дали" if i < 5 else "нема", None, "on" if i < 5 else "off", [G1], who=f"p{i}")
        await db.kv_set(f"crowd:{G1}", "off")
        with patch.object(notifier, "get_schedule", AsyncMock(return_value={"today": {}})):
            await notifier.crowd_check(self.bot)

    async def test_people_writing_after_the_sensor_do_not_ring_again(self):
        """23.12: датчик-близнюк «дали» о 19:13, о 19:17 чати «почали вмикати» — другий пуш про те саме."""
        await self.house_off(at(90))
        await notifier.house_push(self.bot, 1, "x", "on", src="twin")
        await db.kv_set("house:1", "")
        n = len(self.sent())
        await self.crowd_on()
        self.assertEqual(self.sent()[n:], [])

    async def test_late_on_is_not_news_either(self):
        """Чати чи датчики групи доганяють і за годину — нового відключення не було, тож мовчимо."""
        await self.off()
        await self.on()
        done = json.loads(await db.kv_get("card_done:1"))
        await db.kv_set("card_done:1", json.dumps({**done, "ts": done["ts"] - 3600}))
        n = len(self.sent())
        self.assertTrue(await self.on("crowd"))
        self.assertTrue(await card.group_event(self.bot, self.u, G1, "partial", "crowd"))
        self.assertEqual(len(self.sent()), n)

    async def test_on_after_an_outage_without_a_card_is_news(self):
        """«Погасло» не показали (вимкнено / тихі години) — попереднє «дали» вже не рахується."""
        await self.off()
        await self.on()
        await db.set_user(1, mute="off")
        self.u = await db.get_user(1)
        done = json.loads(await db.kv_get("card_done:1"))
        await db.kv_set("card_done:1", json.dumps({**done, "ts": done["ts"] - 3600}))
        await self.off()
        self.assertFalse(await self.on())

    async def test_house_off_by_dtek_is_not_closed_by_group(self):
        await self.house_off(at(90))
        self.assertTrue(await self.on())
        self.assertIsNotNone(await self.rec())
        await notifier.house_push(self.bot, 1, "x", "on")
        self.assertIsNone(await self.rec())
        self.assertIn("мало з'явитися", self.sent()[-1])  # ДТЕК — не датчик, стверджувати не можемо

    async def test_sensors_flip_closes_even_if_the_event_was_swallowed(self):
        await self.group_sensors(1, 10)
        await self.off()
        await self.refresh()
        await self.group_sensors(11, 0)
        await self.refresh()
        self.assertIsNone(await self.rec())
        self.assertEqual(len(self.sent()), 2)


class RolloutTests(CardCase):
    async def test_outage_already_announced_the_old_way_does_not_ring_again(self):
        await db.kv_set("house:1", json.dumps({"start": at(-60), "end": at(90)}))
        await db.kv_set("housemsg:1", json.dumps({"id": 7, "ts": int(time.time()), "text": "стара"}))
        await notifier.house_push(self.bot, 1, "продовжено", "upd")
        self.assertTrue(await self.off("crowd"))
        self.assertEqual(self.sent(), [])
        self.assertEqual(self.shown_edit(), "продовжено")
        await notifier.house_push(self.bot, 1, "дали", "on")
        self.assertEqual(len(self.sent()), 1)
        await db.kv_set("house:1", "")
        await self.off()  # наступне відключення — уже карткою
        self.assertIsNotNone(await self.rec())


class SelfTests(CardCase):
    async def test_neighbours_have_light_stairs_flat(self):
        await self.sensor("on")
        await self.group_sensors(10, 1)
        await card.open_self(self.bot, 1, 55)
        self.assertEqual(self.sent(), [])  # картка — у натиснутому повідомленні, без пуша
        self.assertIn("У сусідів світло", self.shown())
        self.assertIn("під'їзді", self.shown())
        await self.refresh()
        self.assertIsNotNone(await self.rec())  # у групі світло було й до того — це не «дали»
        await card.stairs(self.bot, 1, "yes")
        self.assertIn("автомат", self.shown())
        await card.stairs(self.bot, 1, "no")
        self.assertIn("заявк", self.shown())

    async def test_button_after_push_moves_the_card_without_sound(self):
        await self.off()
        await card.open_self(self.bot, 1, 55)
        self.assertEqual(len(self.sent()), 1)
        self.bot.delete_message.assert_awaited_once_with(1, 100)
        self.assertEqual((await self.rec())["id"], 55)

    async def test_neighbours_light_is_visible_in_the_short_push(self):
        await self.off("crowd")
        self.assertNotIn("У сусідів", self.shown())
        await self.group_sensors(10, 1)
        await self.refresh()
        self.assertIn("У сусідів світло є", self.shown())

    async def test_said_on_closes_quietly_and_silences_the_group(self):
        await self.off()
        self.assertTrue(await card.said_on(self.bot, 1))
        self.assertEqual(len(self.sent()), 1)
        self.assertIsNone(await self.rec())
        self.assertTrue(await self.on())
        self.assertEqual(len(self.sent()), 1)

    async def test_still_dark_reopens_with_the_same_start(self):
        await self.off()
        start = int(time.time()) - 7200
        await self.patch_rec(start=start)
        await self.on()
        await card.still_dark(self.bot, 1, 101)
        self.assertEqual(len(self.sent()), 2)  # погасло + дали; картка — на місці «дали»
        self.assertEqual((await self.rec())["start"], start)

    async def test_forgotten_card_expires(self):
        await self.off("crowd")
        await self.patch_rec(start=int(time.time()) - 13 * 3600, eta=None)
        await self.refresh()
        self.assertIsNone(await self.rec())
        self.assertIn("Новин", self.shown())
        self.assertEqual(len(self.sent()), 1)

    async def test_deleted_message_does_not_break_updates(self):
        await self.group_sensors(1, 10)
        await self.off()
        await self.more()
        self.bot.edit_message_text.reset_mock()
        self.bot.edit_message_text.side_effect = TelegramBadRequest(method=None, message="message to edit not found")
        for n in (9, 8, 7, 6, 5):
            await self.group_sensors(1, n)
            await self.refresh()
        self.assertEqual(self.bot.edit_message_text.await_count, 3)
        await self.on()
        self.assertEqual(len(self.sent()), 2)

    async def test_refresh_does_not_ask_dtek_site(self):
        await self.off()
        self.poll.reset_mock()
        await self.refresh()
        self.poll.assert_not_called()


class RoutingTests(CardCase):
    async def test_group_sensor_push(self):
        change = svb.Change("dtek", G1, svb.OFF, svb.GroupStat("dtek", G1, on=1, off=10))
        await self.group_sensors(1, 10)
        with patch.object(notifier, "SVITLOBOT_ENABLED", True), patch.object(notifier, "_svb_next", 0.0), \
                patch.object(svb, "fetch_points", AsyncMock(return_value=[])), \
                patch.object(svb, "apply", AsyncMock(return_value=[change])):
            await notifier.svitlobot_check(self.bot)
        self.assertEqual(len(self.sent()), 1)
        self.assertIsNotNone(await self.rec())

    async def test_incident_does_not_add_a_message_to_open_card(self):
        await self.off()
        await db.set_user(1, street="", house="")
        await db.upsert_incident("dtek", G1, "вул. Інша", "аварія", None, int(time.time()) + 7200)
        await notifier.send_incidents(self.bot)
        self.assertEqual(len(self.sent()), 1)

    async def test_no_reminder_while_card_is_open(self):
        """Темно вже зараз, а за 10 хв починається графік: не окреме повідомлення, а рядок у картці."""
        from providers import DaySchedule

        self.slots = {G1: [Slot(self.t + 1 / 6, self.t + 3)]}
        await self.off()
        days = {"today": DaySchedule(self.slots, "channel"), "tomorrow": DaySchedule()}
        with patch.object(notifier.providers, "get_schedule_days", AsyncMock(return_value=days)):
            await notifier.tick(self.bot)
        self.assertEqual(len(self.sent()), 1)
        self.assertIn(f"темно до <b>{card.clock(card.h_ts(self.t + 3))}", self.shown())

    async def test_report_button_opens_card(self):
        cb = SimpleNamespace(from_user=SimpleNamespace(id=1), answer=AsyncMock(), message=AsyncMock(message_id=55),
                             bot=self.bot)
        await handlers.report(cb, kb.Report(status="off"))
        self.assertEqual((await self.rec())["id"], 55)
        self.assertEqual(self.sent(), [])
        self.assertEqual((await db.own_report(1, 60))[0], "off")
        await handlers.card_button(cb, kb.CardBtn(a="on"))
        self.assertIsNone(await self.rec())

