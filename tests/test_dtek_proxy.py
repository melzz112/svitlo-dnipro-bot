"""DTEK_PROXY: сайт ДТЕК через «липучий» проксі; без браузера — старі кукі не паряться, після блоку — свіжий csrf."""
import base64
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

    def test_session_gets_sticky_proxy(self):
        with patch.object(dtek_http, "AsyncSession") as s:
            dtek_http.new_session()
            proxy = s.call_args.kwargs["proxy"]
            self.assertIn("sessid.", proxy)  # той самий вихідний IP дотримується сесію — інакше кукі Incapsula не паряться
            self.assertTrue(proxy.startswith(f"http://user__sessid.{dtek_http._proxy_session}"))
            with patch.object(dtek_http, "DTEK_PROXY", ""):
                dtek_http.new_session()
            self.assertNotIn("proxy", s.call_args.kwargs)

    def test_sticky_login_keeps_country_and_params(self):
        u = dtek_http._sticky_login("http://u__cr.ua:p@gw.dataimpulse.com:823", "abc123")
        self.assertEqual(u, "http://u__cr.ua;sessid.abc123;sessttl.30:p@gw.dataimpulse.com:823")
        u = dtek_http._sticky_login("http://u__cr.ua;sessid.keep:p@gw.dataimpulse.com:823", "abc123")
        self.assertEqual(u, "http://u__cr.ua;sessid.keep:p@gw.dataimpulse.com:823")  # свій sessid — не чіпаємо

    def test_rotate_proxy_session_changes_ip(self):
        before = dtek_http.proxy_url()
        dtek_http.rotate_proxy_session()
        self.assertNotEqual(dtek_http.proxy_url(), before)

    async def test_local_proxy_adds_basic_auth_to_connect(self):
        """Chromium не вміє логін:пароль у URL проксі: локальний місток слухає 127.0.0.1 і сам
        додає Proxy-Authorization у CONNECT до DataImpulse."""
        import asyncio

        async def fake_upstream(reader, writer):
            line = await reader.readuntil(b"\r\n")
            self.assertTrue(line.startswith(b"CONNECT example.com:443"))
            blob = bytearray(line)
            while True:
                h = await reader.readuntil(b"\r\n")
                blob += h
                if h in (b"\r\n", b"\n"):
                    break
            self.assertIn(b"Proxy-Authorization: Basic " + base64.b64encode(b"u:p"), blob)
            writer.write(b"HTTP/1.1 200 OK\r\n\r\n")
            await writer.drain()
            writer.close()

        up = await asyncio.start_server(fake_upstream, "127.0.0.1", 0)
        host, port = up.sockets[0].getsockname()
        p = dtek_http._LocalProxy(f"http://u:p@{host}:{port}")
        url = await p.start()
        self.assertRegex(url, r"^http://127\.0\.0\.1:\d+$")
        cr, cw = await asyncio.open_connection("127.0.0.1", int(url.rsplit(":", 1)[1]))
        cw.write(b"CONNECT example.com:443 HTTP/1.1\r\nHost: example.com:443\r\n\r\n")
        await cw.drain()
        resp = await cr.readuntil(b"\r\n\r\n")
        self.assertTrue(resp.startswith(b"HTTP/1.1 200"))
        cw.close()
        up.close()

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
