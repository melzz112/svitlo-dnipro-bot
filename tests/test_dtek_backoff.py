"""Пауза після відмови сайту ДТЕК: перша коротка, далі довша, якщо сайт відмовляє поспіль."""
import json
import time
import unittest
from unittest.mock import AsyncMock, patch

import db
import directory_refresh
import dtek_http
import dtek_site
import notifier
from fake_dtek import fake_dtek
from test_browser_session import BrowserCase, FakeNodriver


def pause_ended(ago: float = 0):
    """Пауза скінчилась ago секунд тому."""
    dtek_http._backoff_until = time.time() - ago


class GrowthTests(unittest.TestCase):
    def refuse(self) -> int:
        dtek_http.backoff("антибот")
        return round(dtek_http.backoff_left())

    def test_first_is_short_then_grows_to_the_limit(self):
        got = []
        for _ in range(6):
            got.append(self.refuse())
            pause_ended()
        self.assertEqual(got, [300, 600, 1200, 1800, 1800, 1800])

    def test_forgiven_after_half_an_hour_without_refusals(self):
        self.refuse()
        pause_ended(1200)
        self.assertEqual(self.refuse(), 600)  # 20 хв попрацював і знову відмовив — це ще поспіль
        pause_ended(1900)
        self.assertEqual(self.refuse(), 300)

    def test_refusals_during_the_pause_count_once(self):
        """Кілька запитів були в дорозі, коли сайт відмовив: це одна відмова."""
        self.refuse()
        self.assertEqual(self.refuse(), 300)
        pause_ended()
        self.assertEqual(self.refuse(), 600)

    def test_limit_below_the_first_pause(self):
        with patch.object(dtek_http, "DTEK_BACKOFF_SEC", 60):
            self.assertEqual(self.refuse(), 60)


class SessionAfterPauseTests(BrowserCase):
    async def test_dead_connection_does_not_survive_the_pause(self):
        """Зависло з'єднання через IP проксі: пауза коротша за життя кукі, тож сесію треба взяти нову явно."""
        nd = self.use(FakeNodriver())
        answers = [(200, {"result": True}), OSError("timed out"), OSError("timed out"), (200, {"result": True})]

        def respond(*a):
            r = answers.pop(0)
            if isinstance(r, Exception):
                raise r
            return r

        with fake_dtek(respond), patch.object(dtek_http.random, "random", lambda: -1):  # без очікування між спробами
            await dtek_http.ajax({"method": "getHomeNum"}, None)
            with self.assertRaises(dtek_http.DtekError):
                await dtek_http.ajax({"method": "getHomeNum"}, None)
            self.assertIsNone(dtek_http.cached_page())  # токен старої сесії теж не потрібен
            pause_ended()
            dtek_http._browser_last_try -= 301
            await dtek_http.ajax({"method": "getHomeNum"}, None)
        self.assertEqual(nd.starts, 2)

    async def test_dead_connection_dropped_even_without_the_browser(self):
        """Chromium після паузи може й не запуститись — curl однаково не має йти через завислий IP."""
        def dead(*a):
            raise OSError("timed out")

        with fake_dtek(dead), patch.object(dtek_http, "BROWSER_ENABLED", False), \
                patch.object(dtek_http.random, "random", lambda: -1):
            with self.assertRaises(dtek_http.DtekError):
                await dtek_http.ajax({"method": "getHomeNum"}, None)
            self.assertIsNone(dtek_http._session)


class SiteCheckTests(unittest.IsolatedAsyncioTestCase):
    async def test_next_round_right_after_the_pause(self):
        await db.set_user(1, grp="14.1", provider="dtek", street="вул. Березинська", house="43")
        with fake_dtek(lambda *a: (403, "blocked")), \
                patch.multiple(notifier, _site_next=0.0, SOURCE="dtek", CITY="dnipro", DTEK_POLL_INTERVAL_SEC=600):
            await notifier.site_check(AsyncMock())
            self.assertAlmostEqual(notifier._site_next - time.monotonic(), 300, delta=5)

    async def test_rest_of_streets_right_after_the_pause(self):
        """Сайт відмовив посеред обходу: решта вулиць — одразу після паузи, а не через звичайні 10 хв."""
        for n, street in enumerate(("вул. Березинська", "вул. Робоча"), 1):
            await db.set_user(n, grp="14.1", provider="dtek", street=street, house="43")
        answers = [(200, {"result": True, "data": {"43": {}}}), (403, "blocked")]
        with fake_dtek(lambda *a: answers.pop(0)), patch.object(dtek_site.asyncio, "sleep", AsyncMock()), \
                patch.object(dtek_http, "BROWSER_ENABLED", False), \
                patch.multiple(notifier, _site_next=0.0, SOURCE="dtek", CITY="dnipro", DTEK_POLL_INTERVAL_SEC=600):
            dtek_http.remember_page("tok")
            await notifier.site_check(AsyncMock())
            self.assertEqual(json.loads(await db.kv_get("site_probe"))["ok"], True)
            self.assertAlmostEqual(notifier._site_next - time.monotonic(), 300, delta=5)

    async def test_silent_site_without_a_pause_waits_for_the_usual_round(self):
        await db.set_user(1, grp="14.1", provider="dtek", street="вул. Березинська", house="43")
        with patch.object(dtek_site, "probe", AsyncMock(side_effect=ValueError("порожньо"))), \
                patch.multiple(notifier, _site_next=0.0, SOURCE="dtek", CITY="dnipro", DTEK_POLL_INTERVAL_SEC=600):
            await notifier.site_check(AsyncMock())
            self.assertAlmostEqual(notifier._site_next - time.monotonic(), 600, delta=5)

    async def test_people_are_let_in_when_the_pause_is_over(self):
        for ago, blocked in ((60, True), (310, False)):
            await db.kv_set("site_probe", json.dumps({"ok": False, "ts": int(time.time()) - ago, "err": "антибот"}))
            self.assertEqual(await dtek_site.site_blocked(), blocked, ago)


class DirectoryTests(unittest.IsolatedAsyncioTestCase):
    async def test_street_is_not_skipped_during_an_hour_of_refusals(self):
        """Паузи стали короткі: вулицю пропускаємо, лише коли сайт відмовляє близько години, а не 15 хв."""
        await db.upsert_streets(["вул. Березинська"])
        await directory_refresh.start("fast")
        waited, st = 0, {}
        with fake_dtek(lambda *a: (403, "blocked")):
            for _ in range(10):
                await db.kv_set(directory_refresh.KEY, json.dumps(
                    {**await directory_refresh.state(), "last": 0, "streets_synced": True}))
                await directory_refresh.step(AsyncMock())
                st = await directory_refresh.state()
                if st["failed"]:
                    break
                waited += dtek_http.backoff_left()
                pause_ended()
        self.assertEqual(st["failed"], 1)
        self.assertGreater(waited, 3000)
