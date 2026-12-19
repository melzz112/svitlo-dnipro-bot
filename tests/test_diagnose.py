"""«🕯 Нема світла» -> чому саме в тебе: графік, запізнення, аварія, датчики, твоя квартира (diagnose.py)."""
import json
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

import config
import db
import diagnose
import dtek_site
import handlers
import keyboards as kb
import render
import status
import twins
from providers import Slot

ST, NUM, G1 = "вул. Калинова", "10", "1.2"
NEAR = {"ch_near": {"provider": "dtek", "grp": "3.1", "street": ST, "house": "47"}}


# пояс, у якому зараз полудень: слоти «відносно зараз» не перелазять через північ, коли б тести не запустили
NOON = timezone(timedelta(hours=12 - datetime.now(timezone.utc).hour))


def at(minutes: float) -> str:
    return (datetime.now(NOON) + timedelta(minutes=minutes)).strftime("%H:%M %d.%m.%Y")


class Case(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.slots, self.sensors = {}, dict(NEAR)
        self.patches = [
            patch.object(db, "DB_PATH", str(Path(self.tmp.name) / "t.db")),
            patch.object(twins, "sensors", lambda *a: self.sensors),
            patch.object(dtek_site, "poll_soon"),
        ]
        sch = AsyncMock(side_effect=lambda **kw: {"today": self.slots})
        self.patches += [patch.object(diagnose, "get_schedule", sch), patch.object(status, "get_schedule", sch)]
        self.patches += [patch.object(m, "TZ", NOON) for m in (config, diagnose, dtek_site, handlers, render, status)]
        self.poll = [p.start() for p in self.patches][2]
        self.t = render.now_h()
        await db.init()
        await db.set_user(1, grp=G1, provider="dtek", street=ST, house=NUM)

    async def asyncTearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    async def site(self, kind=None, end="", num=NUM, ago=0):
        await db.save_site_houses(ST, [(num, G1, kind or "", "", at(-60) if kind else "", end, "")])
        await db._exec("UPDATE site_houses SET ts=ts-? WHERE num=?", (ago, num))

    async def sensor(self, st, ch="ch_near", ago=600):
        ts = int(time.time()) - ago
        await db._exec("INSERT OR REPLACE INTO svitlobot_tg(channel, provider, grp, status, changed_at, updated_at) "
                       "VALUES(?,?,?,?,?,?)", (ch, "dtek", "3.1", st, ts, ts))

    async def run_(self):
        return await diagnose.diagnose(await db.get_user(1))


class ReasonTests(Case):
    async def test_schedule(self):
        self.slots = {G1: [Slot(self.t - 1, self.t + 0.5)]}
        d = await self.run_()
        self.assertEqual((d.code, d.ask), ("schedule", False))
        self.assertIn("за графіком", d.text)

    async def test_schedule_ignored_during_city_emergency(self):
        self.slots = {G1: [Slot(self.t - 1, self.t + 0.5)]}
        await db.set_emergency("dtek", {"text": "екстрені", "ts": int(time.time())})
        self.assertEqual((await self.run_()).code, "emergency")

    async def test_second_queue_of_the_house(self):
        await db.set_user(1, grp_extra="2.1")
        self.slots = {G1: [], "2.1": [Slot(self.t - 1, self.t + 0.5)]}
        d = await self.run_()
        self.assertEqual(d.code, "schedule")
        self.assertIn("2.1", d.text)

    async def test_late_after_schedule(self):
        self.slots = {G1: [Slot(self.t - 3, self.t - 0.3)]}
        self.assertEqual((await self.run_()).code, "late")

    async def test_late_is_over_when_neighbours_have_power(self):
        self.slots = {G1: [Slot(self.t - 3, self.t - 0.7)]}
        await self.sensor("on")
        self.assertEqual((await self.run_()).code, "local")

    async def test_house_accident_on_site(self):
        await self.site("accident", at(90))
        d = await self.run_()
        self.assertEqual(d.code, "house")
        self.assertIn("варійн", d.text)
        self.assertFalse(d.ask)

    async def test_expired_site_outage_is_not_promised(self):
        await self.site("accident", at(-30))
        d = await self.run_()
        self.assertEqual(d.code, "house")
        self.assertIn("минув", d.text)

    async def test_stale_site_is_not_trusted_and_rechecked(self):
        await self.site("accident", at(90), ago=6 * 3600)
        d = await self.run_()
        self.assertNotEqual(d.code, "house")
        self.poll.assert_called_once_with(ST)
        self.assertIn("Питаю сайт ДТЕК", d.text)

    async def test_fresh_site_is_not_bothered(self):
        await self.site()
        await self.run_()
        self.poll.assert_not_called()

    async def test_accident_on_my_street(self):
        await self.site()
        await self.site("accident", at(90), num="12")
        self.assertEqual((await self.run_()).code, "street")

    async def test_twin_off(self):
        await self.sensor("off")
        await twins.set_manual(ST, NUM, "ch_near")
        d = await self.run_()
        self.assertEqual((d.code, d.ask), ("sensor", False))

    async def test_near_sensor_off(self):
        await self.sensor("off")
        self.assertEqual((await self.run_()).code, "sensor")

    async def test_near_sensor_off_by_its_own_schedule_proves_nothing(self):
        self.slots = {G1: [], "3.1": [Slot(self.t - 1, self.t + 1)]}
        await self.sensor("off")
        d = await self.run_()
        self.assertEqual((d.code, d.ask), ("unknown", True))

    async def test_neighbour_in_my_house_also_dark(self):
        await db.set_user(2, grp=G1, provider="dtek", street=ST, house=NUM)
        await db.add_report(2, G1, "off")
        self.assertEqual((await self.run_()).code, "whole_house")

    async def test_own_report_is_not_a_neighbour(self):
        await db.add_report(1, G1, "off")
        self.assertEqual((await self.run_()).code, "unknown")

    async def test_everyone_else_has_power(self):
        await self.sensor("on")
        d = await self.run_()
        self.assertEqual((d.code, d.ask), ("local", True))

    async def test_no_address_group_only(self):
        await db.set_user(1, street="", house="")
        d = await self.run_()
        self.assertEqual((d.code, d.ask), ("unknown", True))
        self.assertIn("адрес", d.text)
        self.poll.assert_not_called()


class ScreenTests(Case):
    def cb(self):
        msg = type("M", (), {"photo": None, "edit_text": AsyncMock(), "answer": AsyncMock()})()
        return type("C", (), {"from_user": type("U", (), {"id": 1})(), "message": msg, "answer": AsyncMock()})()

    async def test_off_shows_reason_and_question(self):
        cb = self.cb()
        await handlers.report(cb, kb.Report(status="off"))
        markup = cb.message.edit_text.await_args.kwargs["reply_markup"]
        data = [b.callback_data for r in markup.inline_keyboard for b in r]
        self.assertIn(kb.Stairs(v="yes").pack(), data)
        self.assertEqual(await db.report_stats(G1), {"off": 1})

    async def test_only_my_flat_is_not_counted_for_the_group(self):
        await db.add_report(1, G1, "off")
        cb = self.cb()
        await handlers.stairs(cb, kb.Stairs(v="yes"))
        self.assertIn("автомат", cb.message.edit_text.await_args.args[0])
        self.assertEqual(await db.report_stats(G1), {})

    async def test_whole_house_gives_text_to_copy(self):
        cb = self.cb()
        await handlers.stairs(cb, kb.Stairs(v="no"))
        markup = cb.message.edit_text.await_args.kwargs["reply_markup"]
        copy = [b.copy_text.text for r in markup.inline_keyboard for b in r if b.copy_text]
        self.assertEqual(len(copy), 1)
        self.assertIn(f"{ST}, {NUM}", copy[0])
        self.assertLessEqual(len(copy[0]), 256)

    async def test_house_without_queue_can_ask_too(self):
        await db.set_user(1, grp=None)
        cb = self.cb()
        await handlers.report(cb, kb.Report(status="off"))
        self.assertIn("🔎", cb.message.edit_text.await_args.args[0])

    def test_now_screen_button(self):
        def data(**k):
            return [b.callback_data for r in kb.now_kb(**k).inline_keyboard for b in r]
        off = kb.Report(status="off").pack()
        self.assertIn(off, data(ask_dark=True))
        self.assertNotIn(off, data())
