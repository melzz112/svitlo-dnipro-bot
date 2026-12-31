"""DTEK_PROXY: сайт ДТЕК через проксі — без браузера і старих кукі; після блоку — нова сесія і новий csrf."""
import json
import time
import unittest
from unittest.mock import patch

import dtek_http
from fake_dtek import fake_dtek

PROXY = "http://user:pass@proxy.example:823"
STUB = '<script src="/_Incapsula_Resource?x"></script>'


def page(token):
    return f'<meta name="csrf-token" content="{token}">DisconSchedule'


class ProxyTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        p = patch.object(dtek_http, "DTEK_PROXY", PROXY)
        p.start()
        self.addCleanup(p.stop)

    def test_session_gets_proxy(self):
        with patch.object(dtek_http, "AsyncSession") as s:
            dtek_http.new_session()
            self.assertEqual(s.call_args.kwargs["proxy"], PROXY)
            with patch.object(dtek_http, "DTEK_PROXY", ""):
                dtek_http.new_session()
            self.assertNotIn("proxy", s.call_args.kwargs)

    async def test_cookies_of_blocked_ip_are_not_reused(self):
        with open(dtek_http.DTEK_COOKIE_CACHE, "w", encoding="utf-8") as f:
            json.dump({"cookies": {"incap_ses_1": "old"}, "user_agent": "OldUA", "ts": time.time()}, f)
        with fake_dtek(lambda *a: (200, page("t"))) as s:
            await dtek_http.page()
        self.assertEqual(s.cookies, {})
        self.assertNotIn("User-Agent", s.calls[0][3])

    async def test_blocked_page_is_tried_once_more(self):
        answers = [(403, STUB), (200, page("t"))]
        with fake_dtek(lambda *a: answers.pop(0)) as s:
            r = await dtek_http.page()
            self.assertEqual(r.status_code, 200)
            self.assertEqual(dtek_http.backoff_left(), 0)
        self.assertEqual(len(s.calls), 2)

    async def test_blocked_ajax_takes_new_csrf(self):
        for stub in ((403, STUB), (200, "<html>не JSON</html>")):
            answers = [stub, (200, page("new")), (200, {"result": True})]
            with self.subTest(stub=stub), fake_dtek(lambda *a: answers.pop(0)) as s:
                dtek_http.remember_page("old")
                self.assertEqual(await dtek_http.ajax({"method": "getStreets"}, "old"), {"result": True})
                self.assertEqual([c[0] for c in s.calls], ["POST", "GET", "POST"])
                self.assertEqual(s.calls[-1][3]["X-CSRF-Token"], "new")
                self.assertEqual(dtek_http.backoff_left(), 0)

    async def test_still_blocked_backs_off_without_storm(self):
        with fake_dtek(lambda *a: (403, STUB)) as s:
            with self.assertRaises(dtek_http.Blocked):
                await dtek_http.ajax({"method": "getStreets"}, "old")
            self.assertGreater(dtek_http.backoff_left(), 0)
        self.assertLessEqual(len(s.calls), 2)

    async def test_dropped_connections_are_retried(self):
        """Домашні IP проксі часом рвуть з'єднання: три обриви поспіль — ще не привід мовчати пів години."""
        answers = [OSError("reset")] * 3 + [(200, page("t"))]

        def respond(*a):
            r = answers.pop(0)
            if isinstance(r, Exception):
                raise r
            return r

        async def no_sleep(_):
            pass

        with fake_dtek(respond), patch.object(dtek_http.asyncio, "sleep", no_sleep):
            self.assertEqual((await dtek_http.page()).status_code, 200)
            self.assertEqual(dtek_http.backoff_left(), 0)
