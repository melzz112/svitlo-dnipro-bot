"""Датчики-близнюки: дім без датчика ↔ сусідній датчик Світлобота, який гасне разом з ним."""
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
