"""DTEK_PROXY: сайт ДТЕК через «липучий» проксі; без браузера — старі кукі не паряться, після блоку — свіжий csrf."""
import asyncio
import base64
import gc
import json
import socket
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

    async def _abandoned_connect(self, answer: bytes):
        """Chromium відкрив CONNECT і сам закрив з'єднання, поки DataImpulse ще тримає свій бік."""
        got_connect, gone = asyncio.Event(), asyncio.Event()

        async def silent_upstream(reader, writer):
            await reader.readuntil(b"\r\n\r\n")
            writer.write(answer)
            got_connect.set()
            while await reader.read(100):
                pass
            await gone.wait()  # свій бік не закриваємо: місток має піти сам
            writer.close()

        self.addCleanup(gone.set)
        up = await asyncio.start_server(silent_upstream, "127.0.0.1", 0)
        self.addCleanup(up.close)
        p = dtek_http._LocalProxy(f"http://u:p@127.0.0.1:{up.sockets[0].getsockname()[1]}")
        port = int((await p.start()).rsplit(":", 1)[1])
        _, cw = await asyncio.open_connection("127.0.0.1", port)
        cw.write(b"CONNECT example.com:443 HTTP/1.1\r\n\r\n")
        await asyncio.wait_for(got_connect.wait(), 5)
        await asyncio.sleep(0.05)  # місток дочитує відповідь і стає на очікування
        cw.transport.abort()
        await asyncio.sleep(0.05)
        return p

    async def test_abandoned_connection_task_is_not_garbage_collected(self):
        """asyncio тримає задачу обробника лише поки з'єднання живе; далі посилання має бути в містка, інакше
        GC знищує її посеред очікування: «Task was destroyed but it is pending!»."""
        for answer in (b"", b"HTTP/1.1 200 OK\r\n\r\n"):  # ще чекає на відповідь CONNECT / уже тунель
            with self.subTest(answer=answer):
                errors = []
                asyncio.get_running_loop().set_exception_handler(lambda loop, ctx: errors.append(ctx["message"]))
                p = await self._abandoned_connect(answer)
                gc.collect()
                self.assertEqual(errors, [])
                await p.close()

    async def test_close_leaves_no_tasks(self):
        """Посилання самі по собі збирали б задачі й з'єднання з DataImpulse з кожним запуском браузера."""
        for answer in (b"", b"HTTP/1.1 200 OK\r\n\r\n"):
            with self.subTest(answer=answer):
                p = await self._abandoned_connect(answer)
                await p.close()
                names = [t.get_coro().__qualname__ for t in asyncio.all_tasks()]
                self.assertEqual([n for n in names if n in ("_LocalProxy._client", "_pipe")], [])

    async def test_connection_accepted_just_before_close(self):
        """З'єднання прийняте, але його задача ще не почалась, коли викликають close(): теж не лишається."""
        for steps in range(10):
            with self.subTest(steps=steps):
                p = dtek_http._LocalProxy("http://u:p@127.0.0.1:9")
                port = int((await p.start()).rsplit(":", 1)[1])
                sock = socket.create_connection(("127.0.0.1", port))  # повз петлю: прийме її наступний крок
                self.addCleanup(sock.close)
                for _ in range(steps):
                    await asyncio.sleep(0)
                await p.close()
                await asyncio.sleep(0.05)
                names = [t.get_coro().__qualname__ for t in asyncio.all_tasks()]
                self.assertNotIn("_LocalProxy._client", names)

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
