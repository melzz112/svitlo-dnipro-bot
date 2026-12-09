"""Датчики-близнюки: дім без датчика ↔ сусідній датчик Світлобота, який гасне разом з ним."""
import json
import time
import unittest

import db

DAY = 86400


class TwinDbTests(unittest.IsolatedAsyncioTestCase):
    async def test_twin_vote_once_per_house(self):
        self.assertTrue(await db.twin_vote_add("svitlobot_kalinova_47:100", "вул. Калинова", "14", "svitlobot_kalinova_47", 1))
        self.assertFalse(await db.twin_vote_add("svitlobot_kalinova_47:100", "вул. Калинова", "14", "svitlobot_kalinova_47", 0))
        # інший будинок на ту ж подію — свій голос
        self.assertTrue(await db.twin_vote_add("svitlobot_kalinova_47:100", "вул. Калинова", "16", "svitlobot_kalinova_47", 1))

    async def test_twin_link_roundtrip(self):
        await db.twin_link_put({"street": "вул. Нікітіна", "num": "14", "channel": "svitlobot_kalinova_47",
                                "agree": 2, "disagree": 1, "miss_streak": 0, "manual": 0, "state": "candidate"})
        got = await db.twin_link_get("вул. Нікітіна", "14", "svitlobot_kalinova_47")
        self.assertEqual((got["agree"], got["disagree"], got["state"]), (2, 1, "candidate"))
        await db.twin_link_put({**got, "agree": 3, "state": "confirmed"})
        self.assertEqual([r["state"] for r in await db.twin_links_for_house("вул. Нікітіна", "14")], ["confirmed"])
        self.assertEqual(len(await db.twin_links_for_channel("svitlobot_kalinova_47")), 1)

    async def test_twin_cleanup_drops_old(self):
        now = int(time.time())
        await db.sensor_event_add("ch", "off", now - 91 * DAY)
        await db.sensor_event_add("ch", "on", now - DAY)
        await db.house_outage_open("вул. А", "1", "emergency", now - 91 * DAY)
        await db.house_outage_close("вул. А", "1", now - 91 * DAY + 3600)
        await db.twin_cleanup(now)
        self.assertEqual([e["status"] for e in await db.sensor_events_between("ch", 0, now)], ["on"])
        self.assertEqual(await db.house_outages_closed_since(0), [])

    async def test_house_outage_open_close(self):
        await db.house_outage_open("вул. А", "1", "emergency", 1000)
        await db.house_outage_close("вул. А", "1", 5000)
        rows = await db.house_outages_closed_since(4000)
        self.assertEqual([(r["start_ts"], r["end_ts"], r["kind"]) for r in rows], [(1000, 5000, "emergency")])

    async def test_twin_polls_counters(self):
        now = int(time.time())
        await db.twin_poll_add(1, "ch:1", "вул. А", "1", "ch", 55)
        await db.twin_poll_add(2, "ch:1", "вул. А", "1", "ch", 56)
        self.assertEqual(await db.twin_polls_today(1, now - DAY), 1)
        self.assertEqual(await db.twin_polls_for_event_house("ch:1", "вул. А", "1"), 2)
        self.assertEqual((await db.twin_poll_get(2, "ch:1"))["message_id"], 56)

    async def test_house_geo_roundtrip(self):
        await db.house_geo_set("вул. А", "1", 48.4, 35.0)
        await db.house_geo_set("вул. Б", "2", None, None)
        self.assertEqual((await db.house_geo_get("вул. А", "1"))["lat"], 48.4)
        self.assertIsNone((await db.house_geo_get("вул. Б", "2"))["lat"])
        self.assertIsNone(await db.house_geo_get("вул. В", "3"))


class SensorAddressTests(unittest.TestCase):
    def test_slug_address(self):
        import twins

        self.assertEqual(twins.slug_address("svitlobot_kalinova_47"), ("kalinova", "47"))
        self.assertEqual(twins.slug_address("svitlobot_ProspektMyru51"), ("prospekt myru", "51"))
        self.assertEqual(twins.slug_address("svitlobot_Kalynova_11b"), ("kalynova", "11b"))
        self.assertEqual(twins.slug_address("svitlobot_DneprYantarnaya_81_2"), ("yantarnaya", "81/2"))
        self.assertEqual(twins.slug_address("svitlobot_The_Parus"), ("the parus", None))

    def test_sensors_skip_without_address(self):
        import json
        import tempfile
        from pathlib import Path

        import twins

        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "ch.json"
            p.write_text(json.dumps({
                "svitlobot_kalinova_47": {"provider": "dtek", "grp": "3.1", "street": "вул. Калинова", "house": "47"},
                "svitlobot_The_Parus": {"provider": "dtek", "grp": "13.1"},
            }), encoding="utf-8")
            got = twins.sensors(p)
        self.assertEqual(list(got), ["svitlobot_kalinova_47"])
        self.assertEqual(got["svitlobot_kalinova_47"]["street"], "вул. Калинова")


class GeoTests(unittest.IsolatedAsyncioTestCase):
    def test_distance_m(self):
        import twins

        # 0.0045° широти ≈ 500 м
        self.assertAlmostEqual(twins.distance_m((48.45, 35.04), (48.4545, 35.04)), 500, delta=5)

    async def test_near_by_distance(self):
        import twins

        await db.house_geo_set("вул. Нікітіна", "14", 48.4500, 35.0400)
        await db.house_geo_set("вул. Калинова", "47", 48.4530, 35.0400)  # ≈ 330 м
        await db.house_geo_set("вул. Далека", "1", 48.4700, 35.0400)  # ≈ 2.2 км
        self.assertTrue(await twins.near("вул. Нікітіна", "14", "вул. Калинова", "47", "dtek", "dtek"))
        self.assertFalse(await twins.near("вул. Нікітіна", "14", "вул. Далека", "1", "dtek", "dtek"))

    async def test_near_falls_back_to_street(self):
        import twins

        await db.house_geo_set("вул. Калинова", "100", None, None)  # геокодер не знайшов
        self.assertTrue(await twins.near("вул. Калинова", "82", "вул. Калинова", "100", "dtek", "dtek"))
        self.assertFalse(await twins.near("вул. Нікітіна", "14", "вул. Калинова", "100", "dtek", "dtek"))

    async def test_near_other_provider_false(self):
        import twins

        await db.house_geo_set("вул. Нікітіна", "14", 48.4500, 35.0400)
        await db.house_geo_set("вул. Калинова", "47", 48.4501, 35.0400)
        self.assertFalse(await twins.near("вул. Нікітіна", "14", "вул. Калинова", "47", "dtek", "cek"))

    async def test_geo_step_marks_not_found(self):
        from unittest.mock import AsyncMock, patch

        import twins

        sens = {"svitlobot_kalinova_47": {"provider": "dtek", "grp": "3.1", "street": "вул. Калинова", "house": "47"}}
        geo = AsyncMock(return_value=None)
        now = time.time()
        with patch.object(twins, "sensors", return_value=sens), patch("address.forward_geocode", geo):
            self.assertTrue(await twins.geo_step(now))
            self.assertFalse(await twins.geo_step(now + 10 * DAY))  # не знайдено — не питаємо знову 30 днів
            self.assertTrue(await twins.geo_step(now + 31 * DAY))
        self.assertEqual(geo.await_count, 2)
        self.assertIsNone((await db.house_geo_get("вул. Калинова", "47"))["lat"])

    async def test_geo_step_subscriber_houses_after_sensors(self):
        from unittest.mock import AsyncMock, patch

        import twins

        await db.set_user(5, street="вул. Нікітіна", house="14")
        geo = AsyncMock(return_value=(48.45, 35.04))
        with patch.object(twins, "sensors", return_value={}), patch("address.forward_geocode", geo):
            self.assertTrue(await twins.geo_step(time.time()))
        geo.assert_awaited_once_with("вул. Нікітіна", "14")
        self.assertEqual((await db.house_geo_get("вул. Нікітіна", "14"))["lat"], 48.45)


class SensorHistoryTests(unittest.IsolatedAsyncioTestCase):
    async def test_upsert_returns_previous(self):
        self.assertIsNone(await db.svitlobot_tg_upsert("ch", "dtek", "3.1", "on", 100))
        self.assertEqual(await db.svitlobot_tg_upsert("ch", "dtek", "3.1", "off", 200), "on")

    async def test_sensor_event_only_on_change(self):
        await db.svitlobot_tg_record("ch", "dtek", "3.1", "on", 100)
        await db.svitlobot_tg_record("ch", "dtek", "3.1", "on", 150)  # той самий стан — не подія
        await db.svitlobot_tg_record("ch", "dtek", "3.1", "off", 200)
        evs = await db.sensor_events_between("ch", 0, 1000)
        self.assertEqual([(e["status"], e["ts"]) for e in evs], [("on", 100), ("off", 200)])

    async def test_dead_sensor_not_alive(self):
        from unittest.mock import patch

        import twins

        now = int(time.time())
        sens = {"live": {"provider": "dtek", "grp": "3.1", "street": "вул. А", "house": "1"},
                "dead": {"provider": "dtek", "grp": "3.1", "street": "вул. Б", "house": "2"},
                "never": {"provider": "dtek", "grp": "3.1", "street": "вул. В", "house": "3"},
                "steady": {"provider": "dtek", "grp": "3.1", "street": "вул. Г", "house": "4"}}
        await db.svitlobot_tg_upsert("live", "dtek", "3.1", "on", now - 3600)
        # канали Світлобота пишуть лише при зміні: «світло є» тиждень — нормально, а «нема» 3+ доби — датчик лежить
        await db.svitlobot_tg_upsert("steady", "dtek", "3.1", "on", now - 7 * DAY)
        await db.svitlobot_tg_upsert("dead", "dtek", "3.1", "off", now - 3 * DAY - 60)
        with patch.object(twins, "sensors", return_value=sens):
            alive = await twins.alive_sensors(now)
        self.assertEqual(sorted(alive), ["live", "steady"])
        self.assertEqual(alive["live"]["status"], "on")


class LinkTests(unittest.IsolatedAsyncioTestCase):
    H = ("вул. Нікітіна", "14")
    CH = "svitlobot_kalinova_47"

    async def _votes(self, *agrees, start=0):
        import twins

        state = None
        for i, a in enumerate(agrees):
            state = await twins.vote(f"{self.CH}:{start + i}", *self.H, self.CH, a)
        return state

    async def test_confirm_after_three_events(self):
        self.assertEqual(await self._votes(True, True), "candidate")
        self.assertEqual(await self._votes(True, start=10), "confirmed")

    async def test_three_votes_same_event_count_once(self):
        import twins

        for _ in range(3):
            state = await twins.vote(f"{self.CH}:1", *self.H, self.CH, True)
        self.assertEqual(state, "candidate")
        self.assertEqual((await db.twin_link_get(*self.H, self.CH))["agree"], 1)

    async def test_ratio_blocks_confirm(self):
        # 3 збіги, 2 розбіжності: 0.6 < 0.8 — ще не підтверджено
        self.assertEqual(await self._votes(True, False, True, False, True), "candidate")

    async def test_manual_confirmed_immediately(self):
        import twins

        await twins.set_manual(*self.H, self.CH)
        self.assertEqual((await twins.best_link(*self.H))["channel"], self.CH)

    async def test_break_after_two_misses(self):
        await self._votes(True, True, True, True, True)
        self.assertEqual(await self._votes(False, start=10), "confirmed")
        self.assertEqual(await self._votes(False, start=20), "broken")
        import twins

        self.assertIsNone(await twins.best_link(*self.H))
        self.assertEqual(await self._votes(True, start=30), "candidate")  # знову збіглося — кандидат

    async def test_break_by_ratio(self):
        await self._votes(True, True, True)  # 3/3
        # розбіжності через одну (двох поспіль немає): 5/8, 6/10 = 0.6 ще тримається, 7/12 < 0.6 — зламано
        self.assertEqual(await self._votes(False, True, False, True, False, start=10), "confirmed")
        self.assertEqual(await self._votes(True, False, True, start=20), "confirmed")
        self.assertEqual(await self._votes(False, start=30), "broken")

    async def test_manual_survives_first_miss(self):
        import twins

        await twins.set_manual(*self.H, self.CH)
        self.assertEqual(await self._votes(False), "confirmed")  # 0/1, але голосів замало для частки

    async def test_best_link_prefers_more_agree(self):
        import twins

        for i in range(3):
            await twins.vote(f"a:{i}", *self.H, "a", True)
        for i in range(5):
            await twins.vote(f"b:{i}", *self.H, "b", True)
        self.assertEqual((await twins.best_link(*self.H))["channel"], "b")

    async def test_manual_break_queues_notice(self):
        import twins

        await twins.set_manual(*self.H, self.CH)
        await self._votes(False, False)
        self.assertEqual(await db.kv_get(f"twin_notice:{self.H[0]}|{self.H[1]}"), self.CH)
        self.assertIn("двічі не збігся", twins.broke_manual_text("Калинова 47"))

    async def test_set_manual_remove(self):
        import twins

        await twins.set_manual(*self.H, self.CH)
        await twins.set_manual(*self.H, None)
        self.assertIsNone(await twins.best_link(*self.H))


from datetime import datetime  # noqa: E402
from unittest.mock import patch  # noqa: E402

from config import TZ  # noqa: E402
from providers import Slot  # noqa: E402

CH = "svitlobot_kalinova_47"
SENS = {CH: {"provider": "dtek", "grp": "3.1", "street": "вул. Калинова", "house": "47"}}


def at(h, m=0):
    return datetime(2026, 12, 8, h, m, tzinfo=TZ).timestamp()


def sch(**groups):
    """sch(g3_1=[(10, 14)]) -> {"today": {"3.1": [Slot(10, 14)]}}"""
    return {"dtek": {"today": {k[1:].replace("_", "."): [Slot(a, b) for a, b in v] for k, v in groups.items()}}}


class PlanEventTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.p = patch("twins.sensors", return_value=SENS)
        self.p.start()
        await db.svitlobot_tg_upsert(CH, "dtek", "3.1", "off", int(at(11, 58)))

    async def asyncTearDown(self):
        self.p.stop()

    async def user(self, uid, street="вул. Калинова", house="1", grp="3.1", **kw):
        await db.set_user(uid, street=street, house=house, grp=grp, **kw)

    async def confirm(self, street, house):
        import twins

        await twins.set_manual(street, house, CH)

    def ev(self, status="off", ts=None):
        ts = int(ts or at(11, 58))
        return {"event": f"{CH}:{ts}", "channel": CH, "status": status, "ts": ts}

    async def plan(self, ev, now, schedule=None):
        import twins

        return await twins.plan_event(ev, now, schedule or sch(), await db.users_with_address())

    async def test_off_outside_schedule_pushes_confirmed_and_polls_near(self):
        await self.user(1, house="1")
        await self.confirm("вул. Калинова", "1")
        await self.user(2, house="2")  # та сама вулиця, координат немає — «поруч»
        await self.user(3, street="вул. Далека", house="9")  # не поруч
        pushes, polls = await self.plan(self.ev(), at(12))
        self.assertEqual([(p.uid, p.status) for p in pushes], [(1, "off")])
        self.assertEqual([(p.uid, p.street, p.num) for p in polls], [(2, "вул. Калинова", "2")])

    async def test_off_during_sensor_group_schedule_pushes_twin_no_polls(self):
        await self.user(1, house="1")
        await self.confirm("вул. Калинова", "1")
        await self.user(2, house="2", grp="5.1")
        pushes, polls = await self.plan(self.ev(), at(12), sch(g3_1=[(10, 14)]))
        self.assertEqual([(p.uid, p.status) for p in pushes], [(1, "off")])
        self.assertEqual(polls, [])

    async def test_house_group_on_schedule_pushes_twin_no_polls(self):
        await self.user(1, house="1", grp="3.2")
        await self.confirm("вул. Калинова", "1")
        await self.user(2, house="2", grp="3.2")
        pushes, polls = await self.plan(self.ev(), at(12), sch(g3_2=[(11, 15.5)]))
        self.assertEqual([(p.uid, p.status, p.sched_end) for p in pushes], [(1, "off", 15.5)])
        self.assertEqual(polls, [])

    def test_push_text_mentions_schedule_end(self):
        import twins

        self.assertIn("За графіком — до 15:30", twins.push_text("off", "вул. Калинова", "1", "Калинова 47", 0, 15.5))
        self.assertNotIn("графіком", twins.push_text("off", "вул. Калинова", "1", "Калинова 47", 0))

    async def test_on_push_only_if_house_dark(self):
        await self.user(1, house="1")
        await self.confirm("вул. Калинова", "1")
        await db.kv_set("house:1", json.dumps({"src": "twin", "channel": CH, "start_ts": 1}))
        await self.user(2, house="2")
        await self.confirm("вул. Калинова", "2")  # світла в боті не бракує — «з'явилось» не шлемо
        pushes, polls = await self.plan(self.ev("on", at(12, 30)), at(12, 32))
        self.assertEqual([(p.uid, p.status) for p in pushes], [(1, "on")])
        self.assertEqual(polls, [])

    async def test_on_during_schedule_pushes_even_near_slot_end(self):
        await self.user(1, house="1", grp="3.2")
        await self.confirm("vul", "x")  # шум: інший будинок
        await self.confirm("вул. Калинова", "1")
        early, _ = await self.plan(self.ev("on", at(12)), at(12, 1), sch(g3_2=[(10, 14)]))
        late, _ = await self.plan(self.ev("on", at(13, 54)), at(13, 55), sch(g3_2=[(10, 14)]))
        self.assertEqual([p.uid for p in early], [1])
        self.assertEqual([p.uid for p in late], [1])

    async def test_poll_limits_per_day_and_house_and_event(self):
        ev = self.ev()
        await self.user(1, house="1")
        for i in range(2):  # уже 2 опитування сьогодні
            await db.twin_poll_add(1, f"other:{i}", "вул. Калинова", "1", "other", 1)
        await self.user(2, house="2")
        await self.user(3, house="2")
        await self.user(4, house="2")  # 3 мешканці — опитуємо не більше 2
        _, polls = await self.plan(ev, at(12))
        self.assertEqual(sorted(p.uid for p in polls), [2, 3])

    async def test_poll_max_houses_prefers_fewer_votes(self):
        import twins

        for i in range(25):
            await self.user(100 + i, house=str(100 + i))
        for i in range(5):  # у будинків 100..104 уже є голоси за цей датчик
            await twins.vote(f"{CH}:old{i}", "вул. Калинова", str(100 + i), CH, True)
        _, polls = await self.plan(self.ev(), at(12))
        self.assertEqual(len(polls), 20)
        self.assertFalse({p.num for p in polls} & {"100", "101", "102", "103", "104"})

    async def test_poll_respects_quiet_and_mute_poll(self):
        await self.user(1, house="1", quiet=1)
        await self.user(2, house="2", mute="poll")
        await self.user(3, house="3", mute="house")
        await self.user(4, house="4", notify_on=0)
        await self.user(5, house="5", quiet=1)
        _, night = await self.plan(self.ev(ts=at(23, 30)), at(23, 32))
        _, day = await self.plan(self.ev(), at(12))
        self.assertEqual(night, [])  # 1 і 5 сплять, решта вимкнули
        self.assertEqual(sorted(p.uid for p in day), [1, 5])


class PendingEventsTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.p = patch("twins.sensors", return_value=SENS)
        self.p.start()

    async def asyncTearDown(self):
        self.p.stop()

    async def test_first_run_absorbs_state(self):
        import twins

        await db.svitlobot_tg_upsert(CH, "dtek", "3.1", "on", 1000)
        self.assertEqual(await twins.pending_events(2000), [])
        await db.svitlobot_tg_upsert(CH, "dtek", "3.1", "off", 3000)
        self.assertEqual([(e["status"], e["ts"]) for e in await twins.pending_events(3100)], [("off", 3000)])
        self.assertEqual(await twins.pending_events(3200), [])  # уже оброблено

    async def test_flapping_sensor_ignored(self):
        import twins

        await db.svitlobot_tg_upsert(CH, "dtek", "3.1", "on", 1000)
        await twins.pending_events(1500)
        await db.svitlobot_tg_upsert(CH, "dtek", "3.1", "off", 2000)
        self.assertEqual(await twins.pending_events(2030), [])  # ще не протрималось хвилину
        await db.svitlobot_tg_upsert(CH, "dtek", "3.1", "on", 2040)  # блимнуло назад
        self.assertEqual(await twins.pending_events(2200), [])  # для бота нічого не змінилось

    async def test_old_event_after_restart_ignored(self):
        import twins

        await db.svitlobot_tg_upsert(CH, "dtek", "3.1", "on", 1000)
        await twins.pending_events(1500)
        await db.svitlobot_tg_upsert(CH, "dtek", "3.1", "off", 2000)
        self.assertEqual(await twins.pending_events(2000 + 16 * 60), [])  # бот лежав 16 хв — без пушів
        self.assertEqual(await twins.pending_events(2000 + 17 * 60), [])  # і стан запам'ятали


class MapCoordsTests(unittest.IsolatedAsyncioTestCase):
    async def test_geo_step_uses_map_coords(self):
        from unittest.mock import AsyncMock

        import twins

        sens = {CH: {"provider": "dtek", "grp": "16.1", "street": "вул. Калинова", "house": "47",
                     "lat": 48.5124, "lon": 35.0635}}
        geo = AsyncMock(return_value=(1.0, 1.0))
        with patch.object(twins, "sensors", return_value=sens), patch("address.forward_geocode", geo):
            self.assertTrue(await twins.geo_step(time.time()))
        geo.assert_not_awaited()  # координати з карти Світлобота — Nominatim не потрібен
        self.assertEqual((await db.house_geo_get("вул. Калинова", "47"))["lat"], 48.5124)

    async def test_sensor_without_provider_is_near_any(self):
        import twins

        await db.house_geo_set("вул. Микитинська", "14", 48.5105, 35.0468)
        await db.house_geo_set("вул. Калинова", "47", 48.5124, 35.0635)
        # реальний випадок власника: 1.25 км, датчик без підпису постачальника
        self.assertTrue(await twins.near("вул. Микитинська", "14", "вул. Калинова", "47", "dtek", None))


class TwinCheckTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        self.p = [patch("twins.sensors", return_value=SENS),
                  patch("notifier.get_schedule", AsyncMock(return_value={"today": {}}))]
        for p in self.p:
            p.start()
        self.bot = AsyncMock()
        self.bot.send_message.return_value = SimpleNamespace(message_id=77)
        self.now = time.time()
        await db.svitlobot_tg_upsert(CH, "dtek", "16.1", "on", int(self.now - 3600))
        import twins

        await twins.pending_events(self.now - 600)  # бот уже бачив «світло є»

    async def asyncTearDown(self):
        for p in self.p:
            p.stop()

    def texts(self):
        return [c.args[1] for c in self.bot.send_message.call_args_list]

    async def test_off_then_on_opens_and_closes_house(self):
        import notifier
        import twins

        await db.set_user(1, street="вул. Микитинська", house="14", grp="14.1")
        await twins.set_manual("вул. Микитинська", "14", CH)
        await db.svitlobot_tg_upsert(CH, "dtek", "16.1", "off", int(self.now - 120))
        await notifier.twin_check(self.bot, self.now)
        self.assertIn("зникло світло", self.texts()[-1])
        self.assertIn("Калинова 47", self.texts()[-1])
        rec = json.loads(await db.kv_get("house:1"))
        self.assertEqual((rec["src"], rec["channel"], rec["start_ts"]), ("twin", CH, int(self.now - 120)))

        await db.svitlobot_tg_upsert(CH, "dtek", "16.1", "on", int(self.now + 600))
        await notifier.twin_check(self.bot, self.now + 700)
        self.assertIn("з'явилося світло", self.texts()[-1])
        self.assertFalse(await db.kv_get("house:1"))
        closed = json.loads(await db.kv_get("twin_closed:1"))
        self.assertEqual((closed["start_ts"], closed["end_ts"]), (int(self.now - 120), int(self.now + 600)))

    async def test_poll_sent_with_buttons_and_recorded(self):
        import notifier

        await db.set_user(2, street="вул. Калинова", house="51", grp="16.1")
        await db.svitlobot_tg_upsert(CH, "dtek", "16.1", "off", int(self.now - 120))
        await notifier.twin_check(self.bot, self.now)
        call = self.bot.send_message.call_args
        self.assertIn("А у вас?", call.args[1])
        self.assertIn("вчать бота", call.args[1])
        buttons = [b.text for row in call.kwargs["reply_markup"].inline_keyboard for b in row]
        self.assertEqual(buttons, ["🕯 Теж нема", "💡 У мене є", "🚶 Я не вдома"])
        poll = await db.twin_poll_get(2, f"{CH}:{int(self.now - 120)}")
        self.assertEqual((poll["street"], poll["num"], poll["message_id"]), ("вул. Калинова", "51", 77))

    async def test_broken_manual_notice_sent_once(self):
        import notifier

        await db.set_user(3, street="вул. Микитинська", house="14", grp="14.1")
        await db.kv_set("twin_notice:вул. Микитинська|14", CH)
        await notifier.twin_check(self.bot, self.now)
        await notifier.twin_check(self.bot, self.now + 15)
        notices = [t for t in self.texts() if "двічі не збігся" in t]
        self.assertEqual(len(notices), 1)


class AnswerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.p = patch("twins.sensors", return_value=SENS)
        self.p.start()
        self.ts = int(time.time()) - 60
        self.ev = f"{CH}:{self.ts}"
        await db.set_user(2, street="вул. Калинова", house="51", grp="16.1")
        await db.twin_poll_add(2, self.ev, "вул. Калинова", "51", CH, 77)

    async def asyncTearDown(self):
        self.p.stop()

    async def test_answer_counts_vote(self):
        import twins

        text = await twins.answer(2, self.ev.replace(":", "@"), "off", time.time())
        self.assertIn("Дякую", text)
        self.assertEqual((await db.twin_link_get("вул. Калинова", "51", CH))["agree"], 1)

    async def test_answer_confirms_link_message(self):
        import twins

        for i in range(2):
            await twins.vote(f"{CH}:{i}", "вул. Калинова", "51", CH, True)
        text = await twins.answer(2, self.ev, "off", time.time())
        self.assertIn("Тепер повідомлятиму тобі одразу за датчиком Калинова 47", text)

    async def test_answer_after_window_closed(self):
        import twins

        text = await twins.answer(2, self.ev, "off", self.ts + 31 * 60)
        self.assertIn("закрите", text)
        self.assertIsNone(await db.twin_link_get("вул. Калинова", "51", CH))

    async def test_answer_away_no_vote(self):
        import twins

        await twins.answer(2, self.ev, "away", time.time())
        self.assertIsNone(await db.twin_link_get("вул. Калинова", "51", CH))

    async def test_answer_uses_poll_address_not_current(self):
        import twins

        await db.set_user(2, street="вул. Інша", house="1")  # переїхав між опитуванням і відповіддю
        await twins.answer(2, self.ev, "on", time.time())
        self.assertEqual((await db.twin_link_get("вул. Калинова", "51", CH))["disagree"], 1)
        self.assertIsNone(await db.twin_link_get("вул. Інша", "1", CH))

    async def test_push_button_has_light_disagrees(self):
        import twins

        await db.set_user(3, street="вул. Микитинська", house="14", grp="14.1")
        await twins.set_manual("вул. Микитинська", "14", CH)
        await db.kv_set("house:3", json.dumps({"src": "twin", "channel": CH, "event": self.ev, "start_ts": self.ts}))
        text = await twins.answer(3, self.ev, "has", time.time())
        self.assertIn("врахую", text)
        self.assertEqual((await db.twin_link_get("вул. Микитинська", "14", CH))["disagree"], 1)
        self.assertFalse(await db.kv_get("house:3"))  # світло є — відключення від близнюка закрили

    def test_notif_kb_has_poll_toggle_only_with_address(self):
        import keyboards as kb

        def labels(u):
            return [b.text for row in kb.notif_kb(u).inline_keyboard for b in row]

        self.assertTrue(any("Опитування" in t for t in labels({"street": "вул. А", "house": "1", "mute": ""})))
        self.assertFalse(any("Опитування" in t for t in labels({"street": "", "house": "", "mute": ""})))


class TwinVoteHandlerTests(unittest.IsolatedAsyncioTestCase):
    async def test_handler_appends_answer_and_drops_buttons(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        import handlers
        import keyboards as kb

        ts = int(time.time()) - 60
        await db.set_user(2, street="вул. Калинова", house="51")
        await db.twin_poll_add(2, f"{CH}:{ts}", "вул. Калинова", "51", CH, 77)
        msg = SimpleNamespace(html_text="💡 Датчик на Калинова 47 …", edit_text=AsyncMock())
        cb = SimpleNamespace(from_user=SimpleNamespace(id=2), message=msg, answer=AsyncMock())
        with patch("twins.sensors", return_value=SENS):
            await handlers.twin_vote(cb, kb.TwinVote(ev=f"{CH}@{ts}", v="off"))
        text = msg.edit_text.call_args.args[0]
        self.assertTrue(text.startswith("💡 Датчик на Калинова 47 …\n\n✅ Дякую"))
        self.assertIsNone(msg.edit_text.call_args.kwargs["reply_markup"])
        longest = max(SENS | {"svitlobot_HeroyvRytuvalnikiv35": 0}, key=len)
        self.assertLessEqual(len(kb.TwinVote(ev=f"{longest}@{ts}", v="away").pack()), 64)  # ліміт Telegram


class TwinVsDtekTests(unittest.IsolatedAsyncioTestCase):
    """Спека п. 5а: при підтвердженому близнюку пріоритет у датчика; ДТЕК лише доповнює."""
    ST, NUM = "вул. Микитинська", "14"

    async def asyncSetUp(self):
        import twins

        self.p = patch("twins.sensors", return_value=SENS)
        self.p.start()
        await db.set_user(1, street=self.ST, house=self.NUM, grp="14.1")
        await twins.set_manual(self.ST, self.NUM, CH)
        self.now = int(time.time()) // 60 * 60

    async def asyncTearDown(self):
        self.p.stop()

    def fmt(self, ts):
        return datetime.fromtimestamp(ts, TZ).strftime("%H:%M %d.%m.%Y")

    async def site(self, kind=None, start=None, end=None):
        import dtek_site

        h = dtek_site.House(self.ST, self.NUM, ["14.1"], kind, "", self.fmt(start) if start else "",
                            self.fmt(end) if end else "")
        return await dtek_site.apply_users(dtek_site.Probe([h]), await db.users_with_address())

    async def twin_open(self, start):
        await db.kv_set("house:1", json.dumps({"src": "twin", "channel": CH, "event": f"{CH}:{start}",
                                               "start_ts": start, "start": "", "end": "", "told": "", "ext": 0,
                                               "miss": 0, "hist": []}))
        await db.svitlobot_tg_upsert(CH, "dtek", "16.1", "off", start)

    async def test_dtek_confirms_twin_outage_edits_same_message(self):
        await self.twin_open(self.now - 3600)
        out = await self.site("emergency", self.now - 3500, self.now + 7200)
        self.assertEqual([(uid, mode) for uid, _, mode in out], [(1, "upd")])
        self.assertIn("ДТЕК підтвердив", out[0][1])
        rec = json.loads(await db.kv_get("house:1"))
        self.assertEqual((rec["src"], rec["channel"]), ("twin+dtek", CH))

    async def test_dtek_clean_does_not_close_twin_outage(self):
        await self.twin_open(self.now - 600)
        for _ in range(3):
            self.assertEqual(await self.site(), [])
        self.assertTrue(await db.kv_get("house:1"))

    async def test_dtek_late_same_outage_after_twin_on_silent(self):
        await db.kv_set("twin_closed:1", json.dumps({"start_ts": self.now - 7200, "end_ts": self.now - 1800}))
        out = await self.site("emergency", self.now - 6000, self.now + 3600)  # ДТЕК лише зараз показав те саме
        self.assertEqual(out, [])
        self.assertFalse(await db.kv_get("house:1"))
        await self.site()  # ДТЕК чистий — свіжу пам'ять про закрите не стираємо (він може показати ще раз)
        self.assertTrue(await db.kv_get("twin_closed:1"))

    async def test_dtek_new_outage_after_window_pushes(self):
        await db.kv_set("twin_closed:1", json.dumps({"start_ts": self.now - 6 * 3600, "end_ts": self.now - 5 * 3600}))
        out = await self.site("emergency", self.now - 600, self.now + 3600)
        self.assertEqual([mode for _, _, mode in out], ["off"])

    async def test_sensor_stuck_off_closes_by_dtek_after_3h(self):
        await self.twin_open(self.now - 5 * 3600)
        await self.site("emergency", self.now - 5 * 3600, self.now - 600)  # ДТЕК підтвердив, потім прибрав
        with patch("time.time", return_value=self.now):
            self.assertEqual(await self.site(), [])  # ДТЕК чистий, датчик «нема» — чекаємо
        with patch("time.time", return_value=self.now + 3 * 3600 + 60):
            await self.site()
            out = await self.site()
        self.assertEqual([mode for _, _, mode in out], ["on"])
        self.assertEqual((await db.twin_link_get(self.ST, self.NUM, CH))["disagree"], 1)

    async def test_group_push_skipped_when_house_open(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        import notifier
        import svitlobot

        await db.set_user(2, grp="14.1")
        await db.kv_set("house:1", '{"src": "twin"}')
        change = SimpleNamespace(provider="dtek", grp="14.1", state=svitlobot.OFF, stat=SimpleNamespace(on=0, alive=4))
        bot = AsyncMock()
        with patch("svitlobot.fetch_points", AsyncMock(return_value=[])), \
                patch("svitlobot.apply", AsyncMock(return_value=[change])), \
                patch("svitlobot.notify_text", return_value="група"), \
                patch.object(notifier, "_svb_next", 0):
            await notifier.svitlobot_check(bot)
        self.assertEqual([c.args[0] for c in bot.send_message.call_args_list], [2])

    async def test_restart_twin_on_replies_to_same_message(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        import notifier

        bot = AsyncMock()
        bot.send_message.return_value = SimpleNamespace(message_id=77)
        import twins

        push = twins.Push(1, self.ST, self.NUM, CH, "off")
        await notifier._twin_push(bot, push, {"event": f"{CH}:{self.now}", "ts": self.now}, "Калинова 47")
        # «рестарт»: у пам'яті процесу нічого, лише kv
        await notifier._twin_push(bot, twins.Push(1, self.ST, self.NUM, CH, "on"),
                                  {"event": f"{CH}:{self.now + 600}", "ts": self.now + 600}, "Калинова 47")
        self.assertEqual(bot.send_message.call_args_list[-1].kwargs.get("reply_to_message_id"), 77)


class PickTests(unittest.IsolatedAsyncioTestCase):
    async def test_pick_list_sorted_and_limited(self):
        import twins

        now = int(time.time())
        sens = {}
        for i in range(12):
            ch = f"svitlobot_s{i}"
            sens[ch] = {"provider": "dtek", "grp": "1.1", "street": "вул. Т", "house": str(i),
                        "lat": 48.50 + i * 0.001, "lon": 35.0}
            await db.svitlobot_tg_upsert(ch, "dtek", "1.1", "on", now - 60)
        sens["svitlobot_cek"] = {"provider": "cek", "grp": "1.1", "street": "вул. Т", "house": "99", "lat": 48.5, "lon": 35.0}
        await db.svitlobot_tg_upsert("svitlobot_cek", "cek", "1.1", "on", now - 60)
        await db.house_geo_set("вул. Дім", "1", 48.511, 35.0)  # найближчий — s11
        with patch.object(twins, "sensors", return_value=sens):
            await twins.geo_step(now)
            items = await twins.pick_list("вул. Дім", "1", "dtek", now)
        self.assertEqual(len(items), 8)
        self.assertEqual(items[0][0], "svitlobot_s11")
        self.assertEqual(items[0][1], "Т 11")
        self.assertLess(items[0][2], items[1][2])
        self.assertNotIn("svitlobot_cek", [i[0] for i in items])

    async def test_pick_sets_manual_confirmed(self):
        import twins

        await twins.set_manual("вул. Дім", "1", CH)
        self.assertEqual((await twins.best_link("вул. Дім", "1"))["manual"], 1)

    def test_twin_pick_kb_marks_current_and_has_remove(self):
        import keyboards as kb

        m = kb.twin_pick_kb([("a", "Калинова 47", 1247), ("b", "Калинова 100", None)], current="a")
        texts = [b.text for row in m.inline_keyboard for b in row]
        self.assertEqual(texts[:2], ["✅ Калинова 47 · 1.2 км", "Калинова 100"])
        self.assertIn("🗑 Прибрати близнюка", texts)

    def test_settings_has_twin_button_with_address(self):
        import keyboards as kb

        u = {"grp": "14.1", "notify_on": 1, "notify_min": 15, "street": "вул. А", "house": "1"}
        texts = [b.text for row in kb.settings_kb(u).inline_keyboard for b in row]
        self.assertIn("🔗 Мій датчик-близнюк", texts)


class PickHandlerTests(unittest.IsolatedAsyncioTestCase):
    async def test_pick_handler_sets_manual_and_redraws(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        import handlers
        import keyboards as kb
        import twins

        await db.set_user(1, street="вул. Микитинська", house="14", grp="14.1")
        await db.svitlobot_tg_upsert(CH, "dtek", "16.1", "on", int(time.time()) - 60)
        msg = SimpleNamespace(edit_text=AsyncMock(), photo=None)
        cb = SimpleNamespace(from_user=SimpleNamespace(id=1), message=msg, answer=AsyncMock())
        with patch("twins.sensors", return_value=SENS):
            await handlers.twin_pick(cb, kb.TwinPick(ch=CH))
        self.assertEqual((await twins.best_link("вул. Микитинська", "14"))["channel"], CH)
        markup = msg.edit_text.call_args.kwargs["reply_markup"]
        self.assertTrue(any(b.text.startswith("✅ Калинова 47") for row in markup.inline_keyboard for b in row))


class HouseHistoryTests(unittest.IsolatedAsyncioTestCase):
    ST = "вул. Микитинська"

    def fmt(self, ts):
        return datetime.fromtimestamp(ts, TZ).strftime("%H:%M %d.%m.%Y")

    async def test_save_site_houses_opens_and_closes_outage(self):
        start = int(time.time()) // 60 * 60 - 3600
        await db.save_site_houses(self.ST, [("14", "14.1", "", "", "", "", "")])
        await db.save_site_houses(self.ST, [("14", "14.1", "emergency", "", self.fmt(start), "", "")])
        await db.save_site_houses(self.ST, [("14", "14.1", "emergency", "", self.fmt(start), "", "")])  # те саме
        await db.save_site_houses(self.ST, [("14", "14.1", "", "", "", "", "")])
        rows = await db.house_outages_closed_since(0)
        self.assertEqual([(r["num"], r["kind"], r["start_ts"]) for r in rows], [("14", "emergency", start)])
        self.assertIsNotNone(rows[0]["end_ts"])

    async def test_schedule_kind_not_logged(self):
        await db.save_site_houses(self.ST, [("14", "14.1", "schedule", "", "", "", "")])
        await db.save_site_houses(self.ST, [("14", "14.1", "", "", "", "", "")])
        self.assertEqual(await db._all("SELECT * FROM house_outages"), [])

    async def test_missing_house_in_answer_does_not_close(self):
        await db.save_site_houses(self.ST, [("14", "14.1", "emergency", "", "", "", "")])
        await db.save_site_houses(self.ST, [("16", "14.1", "", "", "", "", "")])  # 14 у відповіді немає
        self.assertEqual(await db.house_outages_closed_since(0), [])

    async def test_history_check_agree_and_disagree(self):
        import twins

        now = int(time.time())
        for num, ch in (("14", "a"), ("16", "b")):
            await db.twin_link_put({"street": self.ST, "num": num, "channel": ch})
        await db.sensor_event_add("a", "on", now - 9 * 3600)
        await db.sensor_event_add("b", "on", now - 9 * 3600)
        await db.sensor_event_add("a", "off", now - 5 * 3600 + 600)  # датчик a погас разом із будинком 14
        for num in ("14", "16"):
            await db.house_outage_open(self.ST, num, "emergency", now - 5 * 3600)
            await db.house_outage_close(self.ST, num, now - 3600)
        await twins.history_check(now)
        self.assertEqual((await db.twin_link_get(self.ST, "14", "a"))["agree"], 1)
        self.assertEqual((await db.twin_link_get(self.ST, "16", "b"))["disagree"], 1)
        await twins.history_check(now + 60)  # ті самі відключення вдруге не рахуємо
        self.assertEqual((await db.twin_link_get(self.ST, "14", "a"))["agree"], 1)

    async def test_history_check_skips_sensor_without_history(self):
        import twins

        now = int(time.time())
        await db.twin_link_put({"street": self.ST, "num": "14", "channel": "new"})
        await db.house_outage_open(self.ST, "14", "emergency", now - 5 * 3600)
        await db.house_outage_close(self.ST, "14", now - 3600)
        await twins.history_check(now)
        link = await db.twin_link_get(self.ST, "14", "new")
        self.assertEqual((link["agree"], link["disagree"]), (0, 0))

    async def test_history_check_no_double_vote_with_poll(self):
        import twins

        now = int(time.time())
        off_ts = now - 5 * 3600 + 600
        await db.twin_link_put({"street": self.ST, "num": "14", "channel": "a"})
        await db.sensor_event_add("a", "on", now - 9 * 3600)
        await db.sensor_event_add("a", "off", off_ts)
        await twins.vote(f"a:{off_ts}", self.ST, "14", "a", True)  # уже відповіли на опитування
        await db.house_outage_open(self.ST, "14", "emergency", now - 5 * 3600)
        await db.house_outage_close(self.ST, "14", now - 3600)
        await twins.history_check(now)
        self.assertEqual((await db.twin_link_get(self.ST, "14", "a"))["agree"], 1)


class ReviewFixTests(unittest.IsolatedAsyncioTestCase):
    """Правки після фінального рев'ю."""
    ST, NUM = "вул. Микитинська", "14"

    async def asyncSetUp(self):
        import twins

        self.p = patch("twins.sensors", return_value=SENS)
        self.p.start()
        await db.set_user(1, street=self.ST, house=self.NUM, grp="14.1")
        await twins.set_manual(self.ST, self.NUM, CH)
        self.now = int(time.time()) // 60 * 60

    async def asyncTearDown(self):
        self.p.stop()

    def fmt(self, ts):
        return datetime.fromtimestamp(ts, TZ).strftime("%H:%M %d.%m.%Y")

    async def site(self, kind=None, start=None):
        import dtek_site

        h = dtek_site.House(self.ST, self.NUM, ["14.1"], kind, "", self.fmt(start) if start else "", "")
        return await dtek_site.apply_users(dtek_site.Probe([h]), await db.users_with_address())

    async def test_late_dtek_after_clean_check_stays_silent(self):
        # близнюк відкрив о 10:00 і закрив о 10:40; ДТЕК спершу чистий, а показує аварію з 10:00 лише згодом
        await db.kv_set("twin_closed:1", json.dumps({"start_ts": self.now - 3600, "end_ts": self.now - 1200}))
        self.assertEqual(await self.site(), [])
        self.assertEqual(await self.site("emergency", self.now - 3600), [])

    async def test_pure_twin_outage_waits_past_3h_while_sensor_off(self):
        await db.kv_set("house:1", json.dumps({"src": "twin", "channel": CH, "start_ts": self.now - 5 * 3600}))
        await db.svitlobot_tg_upsert(CH, "dtek", "16.1", "off", self.now - 5 * 3600)
        with patch("time.time", return_value=self.now):
            await self.site()
        with patch("time.time", return_value=self.now + 4 * 3600):
            await self.site()
            self.assertEqual(await self.site(), [])  # ДТЕК так і не показав — «дали» скаже лише датчик
        self.assertTrue(await db.kv_get("house:1"))
        self.assertEqual((await db.twin_link_get(self.ST, self.NUM, CH))["disagree"], 0)

    async def test_sensor_on_does_not_close_dtek_opened_outage(self):
        import twins

        await db.kv_set("house:1", json.dumps({"start": self.fmt(self.now - 3600), "end": "", "told": "", "miss": 0}))
        pushes, _ = await twins.plan_event({"event": f"{CH}:{self.now}", "channel": CH, "status": "on",
                                            "ts": self.now}, self.now + 60, sch(), await db.users_with_address())
        self.assertEqual(pushes, [])

    async def test_no_poll_for_house_already_out(self):
        import twins

        await db.set_user(2, street="вул. Калинова", house="51", grp="16.1")
        await db.kv_set("house:2", json.dumps({"start": self.fmt(self.now - 3 * 3600), "miss": 0}))
        await db.svitlobot_tg_upsert(CH, "dtek", "16.1", "off", self.now - 120)
        _, polls = await twins.plan_event({"event": f"{CH}:{self.now - 120}", "channel": CH, "status": "off",
                                           "ts": self.now - 120}, self.now, sch(), await db.users_with_address())
        self.assertEqual(polls, [])

    async def test_schedule_failure_keeps_events_for_next_tick(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        import notifier
        import twins

        bot = AsyncMock()
        bot.send_message.return_value = SimpleNamespace(message_id=77)
        await db.svitlobot_tg_upsert(CH, "dtek", "16.1", "on", self.now - 3600)
        await twins.pending_events(self.now - 600)
        await db.svitlobot_tg_upsert(CH, "dtek", "16.1", "off", self.now - 120)
        with patch("notifier.get_schedule", AsyncMock(side_effect=RuntimeError("yasno down"))):
            with self.assertRaises(RuntimeError):
                await notifier.twin_check(bot, self.now)
        with patch("notifier.get_schedule", AsyncMock(return_value={"today": {}})):
            await notifier.twin_check(bot, self.now + 15)
        self.assertTrue(any("зникло світло" in c.args[1] for c in bot.send_message.call_args_list))

    async def test_upsert_updates_provider_and_group(self):
        await db.svitlobot_tg_upsert("svitlobot_Inzhenerna3", "dtek", "15.1", "on", 100)
        await db.svitlobot_tg_upsert("svitlobot_Inzhenerna3", "cek", "1.1", "on", 200)
        row = (await db._all("SELECT provider, grp FROM svitlobot_tg WHERE channel='svitlobot_Inzhenerna3'"))[0]
        self.assertEqual((row["provider"], row["grp"]), ("cek", "1.1"))

    async def test_best_link_once_per_house(self):
        import twins

        for uid in range(10, 30):
            await db.set_user(uid, street="вул. Калинова", house="51", grp="16.1")
        real = twins.best_link
        calls = []

        async def counting(street, num):
            calls.append((street, num))
            return await real(street, num)

        with patch.object(twins, "best_link", counting):
            await twins.plan_event({"event": f"{CH}:{self.now}", "channel": CH, "status": "on", "ts": self.now},
                                   self.now + 60, sch(), await db.users_with_address())
        self.assertEqual(len(calls), len(set(calls)))

    async def test_twin_geo_rests_when_nothing_to_do(self):
        from unittest.mock import AsyncMock

        import notifier

        step = AsyncMock(return_value=False)
        with patch("twins.geo_step", step), patch.object(notifier, "_twin_geo_next", 0):
            await notifier.twin_geo(None)
            await notifier.twin_geo(None)
        self.assertEqual(step.await_count, 1)


class PickPagingTests(unittest.IsolatedAsyncioTestCase):
    """Власник не бачив свого близнюка (Калинова 47) у списку: будинок ще не мав координат, а список — лише 8."""

    def sens(self, n=12):
        return {f"svitlobot_s{i:02d}": {"provider": "dtek", "grp": "14.1", "street": "вул. Т", "house": str(i),
                                        "lat": 48.50 + i * 0.001, "lon": 35.0} for i in range(n)}

    async def alive(self, sens):
        for s in sens.values():
            await db.house_geo_set(s["street"], s["house"], s["lat"], s["lon"])
        for ch in sens:
            await db.svitlobot_tg_upsert(ch, "dtek", "14.1", "on", int(time.time()) - 60)

    async def test_pick_list_offset_gives_the_rest(self):
        import twins

        sens = self.sens()
        await self.alive(sens)
        await db.house_geo_set("вул. Дім", "1", 48.50, 35.0)
        with patch.object(twins, "sensors", return_value=sens):
            await twins.geo_step()
            first = await twins.pick_list("вул. Дім", "1", "dtek", time.time())
            rest = await twins.pick_list("вул. Дім", "1", "dtek", time.time(), offset=8)
        self.assertEqual([i[0] for i in first + rest], [f"svitlobot_s{i:02d}" for i in range(12)])

    async def test_geo_house_on_demand(self):
        from unittest.mock import AsyncMock

        import twins

        with patch("address.forward_geocode", AsyncMock(return_value=(48.4, 35.0))) as fg:
            await twins.geo_house("вул. Микитинська", "14")
            await twins.geo_house("вул. Микитинська", "14")  # уже є — вдруге не питаємо
        self.assertEqual(fg.await_count, 1)
        self.assertEqual((await db.house_geo_get("вул. Микитинська", "14"))["lat"], 48.4)

    def test_kb_has_more_and_back(self):
        import keyboards as kb

        m = kb.twin_pick_kb([("a", "A", 10)], None, page=1, more=True)
        cbs = {b.text: b.callback_data for row in m.inline_keyboard for b in row}
        self.assertEqual(cbs["Ще датчики ➡️"], kb.TwinPage(page=2).pack())
        self.assertEqual(cbs["⬅️ Ближчі"], kb.TwinPage(page=0).pack())

    async def test_screen_geocodes_and_pages(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        import handlers
        import keyboards as kb
        import twins

        sens = self.sens()
        await self.alive(sens)
        await db.set_user(1, street="вул. Дім", house="1", grp="14.1")
        msg = SimpleNamespace(edit_text=AsyncMock(), photo=None)
        cb = SimpleNamespace(from_user=SimpleNamespace(id=1), message=msg, answer=AsyncMock())
        with patch.object(twins, "sensors", return_value=sens), \
                patch("address.forward_geocode", AsyncMock(return_value=(48.511, 35.0))):
            await handlers.twin_page(cb, kb.TwinPage(page=0))
            texts0 = [b.text for row in msg.edit_text.call_args.kwargs["reply_markup"].inline_keyboard for b in row]
            await handlers.twin_page(cb, kb.TwinPage(page=1))
            texts1 = [b.text for row in msg.edit_text.call_args.kwargs["reply_markup"].inline_keyboard for b in row]
        self.assertTrue(texts0[0].startswith("Т 11"))  # координати будинку взяли одразу — найближчий перший
        self.assertIn("Ще датчики ➡️", texts0)
        self.assertEqual(sum(t.startswith("Т ") for t in texts1), 4)

    async def test_current_twin_always_shown(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        import handlers
        import keyboards as kb
        import twins

        sens = self.sens()
        await self.alive(sens)
        await db.set_user(1, street="вул. Дім", house="1", grp="14.1")
        await db.house_geo_set("вул. Дім", "1", 48.50, 35.0)
        await twins.set_manual("вул. Дім", "1", "svitlobot_s11")  # далекий, на другій сторінці
        msg = SimpleNamespace(edit_text=AsyncMock(), photo=None)
        cb = SimpleNamespace(from_user=SimpleNamespace(id=1), message=msg, answer=AsyncMock())
        with patch.object(twins, "sensors", return_value=sens):
            await handlers.twin_page(cb, kb.TwinPage(page=0))
        texts = [b.text for row in msg.edit_text.call_args.kwargs["reply_markup"].inline_keyboard for b in row]
        self.assertTrue(texts[0].startswith("✅ Т 11"))


class SyncGroupsTests(unittest.TestCase):
    def test_mismatch_reported_fixed_only_on_request(self):
        import sqlite3

        from scripts.fill_sensor_addresses import sync_groups

        conn = sqlite3.connect(":memory:")
        conn.executescript("""
            CREATE TABLE dtek_streets(id INTEGER PRIMARY KEY, raw_name TEXT);
            CREATE TABLE dtek_houses(street_id INTEGER, house_norm TEXT, group_name TEXT);
            INSERT INTO dtek_streets VALUES (1, 'вул. Калинова');
            INSERT INTO dtek_houses VALUES (1, '47', '14.1'), (1, '1', '3.1');
        """)
        channels = {
            "svitlobot_kalinova_47": {"provider": "dtek", "grp": "16.1", "street": "вул. Калинова", "house": "47"},
            "svitlobot_same": {"provider": "dtek", "grp": "3.1", "street": "вул. Калинова", "house": "1"},
            "svitlobot_map": {"provider": "dtek", "grp": "5.1", "street": "вул. Калинова", "house": "47",
                              "addr_src": "map"},
            "svitlobot_cek": {"provider": "cek", "grp": "1.1", "street": "вул. Калинова", "house": "47"},
            "svitlobot_noaddr": {"provider": "dtek", "grp": "2.1"},
        }
        self.assertEqual(sync_groups(channels, conn), [("svitlobot_kalinova_47", "16.1", "14.1")])
        self.assertEqual(channels["svitlobot_kalinova_47"]["grp"], "16.1")  # без --fix-groups лише показуємо
        sync_groups(channels, conn, {"svitlobot_kalinova_47"})
        self.assertEqual(channels["svitlobot_kalinova_47"]["grp"], "14.1")
        self.assertEqual(channels["svitlobot_map"]["grp"], "5.1")
