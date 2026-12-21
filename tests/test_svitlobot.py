"""Світлобот: парсинг рядків, групи, гістерезис, перший прохід без пушів.
Запуск: PYTHONPATH=. python -m unittest discover -s tests -p "test_svitlobot.py"
"""
import json
import tempfile
import time
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import AsyncMock, patch

import db
import notifier
import status
import svitlobot as svb
from svitlobot import SEP, GroupStat


class _CffiResp:
    def __init__(self, status, text, headers):
        self.status_code, self.text, self.headers = status, text, headers


class _FakeCffi:
    """Як curl_cffi.requests.AsyncSession: async with, get(url, params=…)."""

    def __init__(self, respond, **kwargs):
        self.respond, self.kwargs, self.calls, self.closed = respond, kwargs, [], False

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        self.closed = True

    async def get(self, url, params=None, **kw):
        self.calls.append((url, params))
        return _CffiResp(*self.respond(url, params))


@contextmanager
def fake_cffi(respond):
    """svb.AsyncSession -> _FakeCffi(respond); yield — список створених сесій."""
    made = []

    def factory(**kwargs):
        made.append(_FakeCffi(respond, **kwargs))
        return made[-1]

    with patch.object(svb, "AsyncSession", factory):
        yield made


def row(i, code, addr="Дніпро -> Калинова 82", extra="Група 1.2 - Дніпро - ДТЕК"):
    return SEP.join([str(i), str(code), "2026-11-26T10:00:00Z", addr, f"svitlobot_x{i}", "12", extra])


class ParseTests(unittest.TestCase):
    def test_token_formats(self):
        self.assertEqual(svb.parse_token(' "abc123" \n'), "abc123")
        self.assertEqual(svb.parse_token('{"token": "xyz"}'), "xyz")
        self.assertEqual(svb.parse_token('{"t": "q1"}'), "q1")

    def test_row(self):
        p = svb.parse_point(row(7, 1))
        self.assertEqual((p.id, p.status, p.slug, p.subscribers), ("7", "on", "svitlobot_x7", 12))
        self.assertEqual((p.provider, p.grp), ("dtek", "1.2"))
        self.assertEqual(p.address, "Дніпро -> Калинова 82")

    def test_operator_and_group(self):
        self.assertEqual(svb.extract_group("Група 3.1 - Дніпро - ЦЕК"), ("cek", "3.1"))
        self.assertEqual(svb.extract_group("черга 6.2 ДТЭК"), ("dtek", "6.2"))
        self.assertEqual(svb.extract_group("Дніпро 4.1"), ("dtek", "4.1"))  # оператора нема — ДТЕК
        self.assertIsNone(svb.extract_group("Група 9.9"))  # такої групи нема
        self.assertIsNone(svb.extract_group("v 2.15.3"))
        # групи нема в додаткових полях — шукаємо в адресі
        p = svb.parse_point(row(1, 2, addr="Дніпро -> Робоча 5 (гр. 2.1)", extra=""))
        self.assertEqual((p.provider, p.grp, p.status), ("dtek", "2.1", "off"))

    def test_city_filter(self):
        text = "\n".join([row(1, 1), row(2, 1, addr="Київ -> Хрещатик 1"), "", "битий рядок", row(3, 2, addr="ДНІПРО -> Поля 5")])
        self.assertEqual([p.id for p in svb.parse_channels(text, "Дніпро")], ["1", "3"])

    def test_city_not_in_street(self):
        text = "\n".join([
            row(1, 1, addr="Київ -> Дніпровська набережна 3"), row(2, 1, addr="Павлоград -> Дніпровська 18"),
            row(3, 1, addr="Проців -> СТ Дніпро-86"), row(4, 1, addr="М. Дніпро -> Робоча 5"),
            row(5, 1, addr="Дніпро, жм Покровський, 3п. -> 1"), row(6, 1, addr="Дніпропетровськ -> Миру 1"),
        ])
        self.assertEqual([p.id for p in svb.parse_channels(text, "Дніпро")], ["4", "5"])

    def test_groups_map_fills_missing(self):
        text = "\n".join([row(1, 1, extra="-"), row(2, 2, extra="-"), row(3, 1)])
        pts = svb.parse_channels(text, "Дніпро", mapping={"svitlobot_x1": ("cek", "4.1"), "svitlobot_x3": ("cek", "6.2")})
        # без групи (x2) — відкинуто; підпис у даних важливіший за файл (x3)
        self.assertEqual([(p.slug, p.provider, p.grp) for p in pts], [("svitlobot_x1", "cek", "4.1"), ("svitlobot_x3", "dtek", "1.2")])

    def test_region_label(self):
        real = svb.parse_point(row(1, 2, extra="Дніпро (ЦЕК) — група 1.1"))
        self.assertEqual((real.provider, real.grp), ("cek", "1.1"))
        latin_i = svb.parse_point(row(2, 1, extra="Днiпро (ДТЕК) — група 5.1"))
        self.assertEqual((latin_i.provider, latin_i.grp), ("dtek", "5.1"))
        # ті самі номери черг в інших областях — не наші, навіть якщо точка в Дніпрі
        for other in ("Група 1.1", "Київська обл. — група 2.1", "Одеса та обл. — група 3.1"):
            self.assertIsNone(svb.parse_point(row(3, 1, extra=other)).grp, other)
        self.assertEqual(svb.parse_channels(row(4, 1, extra="Група 1.1"), "Дніпро"), [])

    def test_groups_map_file(self):
        import json
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "m.json"
            path.write_text(json.dumps({"a": {"provider": "dtek", "grp": "2.1"}, "b": {"provider": None, "grp": None},
                                        "c": {"provider": "dtek", "grp": "9.9"}}), encoding="utf-8")
            with patch.object(svb, "MAP_PATH", path), patch.object(svb, "_map_cache", (0.0, {})):
                self.assertEqual(svb.groups_map(), {"a": ("dtek", "2.1")})

    def test_aggregate_skips_maintenance(self):
        pts = svb.parse_channels("\n".join([row(1, 1), row(2, 1), row(3, 2), row(4, 3)]), "Дніпро")
        st = svb.aggregate(pts)[("dtek", "1.2")]
        self.assertEqual((st.on, st.off, st.maint, st.alive), (2, 1, 1, 3))


class DecideTests(unittest.TestCase):
    def d(self, on, off, prev):
        return svb.decide(GroupStat("dtek", "1.2", on, off), prev, 2, 0.65, 0.35)

    def test_thresholds(self):
        self.assertEqual(self.d(14, 2, None), "on")
        self.assertEqual(self.d(2, 14, "on"), "off")
        self.assertEqual(self.d(8, 8, "off"), "off")  # гістерезис
        self.assertEqual(self.d(8, 8, "on"), "on")
        self.assertIsNone(self.d(8, 8, None))
        self.assertEqual(self.d(1, 0, "off"), "off")  # замало точок


class ApplyTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_patch = patch.object(db, "DB_PATH", str(Path(self.tmp.name) / "t.db"))
        self.db_patch.start()
        await db.init()
        svb._initialized = False

    async def asyncTearDown(self):
        self.db_patch.stop()
        self.tmp.cleanup()

    def pts(self, on, off, extra="Група 1.2 - Дніпро - ДТЕК"):
        rows = [row(i, 1, extra=extra) for i in range(on)] + [row(100 + i, 2, extra=extra) for i in range(off)]
        return svb.parse_channels("\n".join(rows), "Дніпро")

    async def test_baseline_then_change(self):
        self.assertEqual(await svb.apply(self.pts(14, 2)), [])  # перший прохід — без пушів
        self.assertEqual(await svb.apply(self.pts(9, 7)), [])  # між порогами — лишається «on»
        self.assertEqual(json.loads(await db.kv_get("svb:dtek:1.2"))["state"], "on")
        ch = await svb.apply(self.pts(2, 14))
        self.assertEqual([(c.provider, c.grp, c.state) for c in ch], [("dtek", "1.2", "off")])
        self.assertIn("світло зникло", svb.notify_text(ch[0], "ДТЕК"))
        ch = await svb.apply(self.pts(14, 2))
        self.assertEqual(svb.notify_text(ch[0], "ДТЕК").splitlines(),
                         ["💡 <b>ДТЕК · група 1.2: світло з'явилось</b>", "📡 За датчиками: 14 з 16 точок зі світлом"])

    async def test_cek_separate(self):
        await svb.apply(self.pts(10, 0) + self.pts(0, 10, "Дніпро (ЦЕК) — група 1.2"))
        self.assertEqual(svb.status_line(await svb.group_state("dtek", "1.2")), "📡 Датчики: 🟢 10 з 10 зі світлом")
        self.assertEqual(svb.status_line(await svb.group_state("cek", "1.2")), "📡 Датчики: 🔴 0 з 10 зі світлом")

    async def test_notifier_push_and_failure(self):
        await db.set_user(1, grp="1.2", provider="dtek")
        await db.set_user(2, grp="1.2", provider="cek")
        await db.set_user(3, grp="2.1", provider="dtek")
        bot = AsyncMock()
        with patch.object(notifier, "SVITLOBOT_ENABLED", True), patch.object(notifier, "_send", AsyncMock()) as send:
            for pts in (self.pts(14, 2), self.pts(1, 15)):
                notifier._svb_next = 0
                with patch.object(svb, "fetch_points", AsyncMock(return_value=pts)):
                    await notifier.svitlobot_check(bot)
            self.assertEqual([c.args[1] for c in send.call_args_list], [1])
            self.assertIn("світло зникло", send.call_args.args[2])
            notifier._svb_next = 0
            with patch.object(svb, "fetch_points", AsyncMock(side_effect=svb.SourceError("429", 300))):
                await notifier.svitlobot_check(bot)  # не падає, лише відкладає
            self.assertGreater(notifier._svb_next, 0)

    async def test_verdict_shows_sensors(self):
        await svb.apply(self.pts(14, 2))
        with patch.object(status, "get_schedule", AsyncMock(return_value={"today": {"1.2": []}})):
            text = await status.verdict("1.2", "dtek")
        self.assertIn("📡 Датчики: 🟢 14 з 16 зі світлом", text)


class FetchTests(unittest.IsolatedAsyncioTestCase):
    async def test_http_errors_are_soft(self):
        """Токен -> точки через сесію curl_cffi; 429 з Retry-After і мережеві збої — SourceError."""
        from curl_cffi import CurlError

        def respond(url, params):
            if url.endswith("/token"):
                return 200, '"tok"', {}
            if url.endswith("/lim"):
                return 429, "", {"Retry-After": "90"}
            if url.endswith("/down"):
                raise CurlError("connection refused")
            if (params or {}).get("t") != "tok":
                return 403, "", {}
            return 200, row(1, 1) + chr(10) + row(2, 2), {}

        with fake_cffi(respond) as made:
            with (patch.object(svb, "SVITLOBOT_TOKEN_SERVICE_URL", "http://solver/turnstile"),
                  patch.object(svb, "SVITLOBOT_TOKEN_URL", "https://x/token"),
                  patch.object(svb, "SVITLOBOT_CHANNELS_URL", "https://x/ch"),
                  patch.object(svb, "_fetch_turnstile", AsyncMock(return_value="ts"))):
                pts = await svb.fetch_points()
            self.assertEqual([p.status for p in pts], ["on", "off"])
            self.assertEqual(made[-1].calls, [("https://x/token", {"ts": "ts"}), ("https://x/ch", {"t": "tok"})])
            for tok_url, retry in (("https://x/lim", 90), ("https://x/down", None)):
                with (patch.object(svb, "SVITLOBOT_TOKEN_SERVICE_URL", "http://solver/turnstile"),
                      patch.object(svb, "SVITLOBOT_TOKEN_URL", tok_url),
                      patch.object(svb, "SVITLOBOT_CHANNELS_URL", "https://x/ch"),
                      patch.object(svb, "_fetch_turnstile", AsyncMock(return_value="ts"))):
                    with self.assertRaises(svb.SourceError) as e:
                        await svb.fetch_points()
                self.assertEqual(e.exception.retry_after, retry)

    async def test_sticky_proxy(self):
        base = "http://user:pass@proxy.example:1000"
        self.assertEqual(svb.sticky_proxy(base), base)
        with patch.object(svb.secrets, "token_hex", return_value="a1b2c3d4"):
            proxy = svb.sticky_proxy("http://login__cr.ua:pass@proxy.example:1000")
        self.assertEqual(proxy, "http://login__cr.ua__sid.a1b2c3d4:pass@proxy.example:1000")
        self.assertRegex(proxy, r"__sid\.[0-9a-f]{8}")

    async def test_solver_request(self):
        from aiohttp import web
        from aiohttp.test_utils import TestServer

        seen = []

        async def solve(req):
            seen.append(dict(req.query))
            return web.json_response({"value": "turnstile-token"})

        app = web.Application()
        app.add_routes([web.get("/turnstile", solve)])
        async with TestServer(app) as srv:
            with patch.object(svb, "SVITLOBOT_TOKEN_SERVICE_URL", str(srv.make_url("/turnstile"))):
                self.assertEqual(await svb._fetch_turnstile("http://u:p@proxy:1"), "turnstile-token")
        self.assertEqual(seen, [{
            "url": "https://svitlobot.in.ua/maps",
            "sitekey": svb.SVITLOBOT_SITEKEY,
            "proxy": "http://u:p@proxy:1",
        }])

    async def test_get_map_token_receives_ts(self):
        with fake_cffi(lambda url, params: (200, '"map-token"' if url.endswith("/map") else row(1, 1), {})) as made:
            with (
                patch.object(svb, "SVITLOBOT_TOKEN_URL", "https://x/map"),
                patch.object(svb, "SVITLOBOT_CHANNELS_URL", "https://x/ch"),
                patch.object(svb, "_fetch_turnstile", AsyncMock(return_value="ts-value")),
            ):
                await svb.fetch_raw()
        self.assertEqual(made[-1].calls[0], ("https://x/map", {"ts": "ts-value"}))

    async def test_cffi_session_proxy(self):
        """impersonate=chrome, Origin/Referer сайту; SVITLOBOT_PROXY -> proxy=…, порожній — без проксі."""
        with fake_cffi(lambda url, params: (200, '"tok"' if "token" in url else row(1, 1), {})) as made:
            for proxy in ("", "http://u:p@proxy.example:1000"):
                with (patch.object(svb, "SVITLOBOT_PROXY", proxy),
                      patch.object(svb, "SVITLOBOT_API_URL", ""),
                      patch.object(svb, "_fetch_turnstile", AsyncMock(return_value="ts"))):
                    await svb.fetch_raw()
                kw = made[-1].kwargs
                self.assertEqual(kw["impersonate"], "chrome")
                self.assertEqual(kw["headers"]["Origin"], "https://svitlobot.in.ua")
                self.assertNotIn("User-Agent", kw["headers"])
                self.assertEqual(kw.get("proxy"), proxy or None)
            self.assertTrue(made[-1].closed)

    async def test_cffi_session_ipv6(self):
        from curl_cffi import CurlOpt

        with patch.object(svb, "SVITLOBOT_FORCE_IPV6", True), patch.object(svb, "AsyncSession") as cls:
            svb._cffi_session({})
        self.assertEqual(cls.call_args.kwargs["curl_options"], {CurlOpt.IPRESOLVE: 2})
        with patch.object(svb, "SVITLOBOT_FORCE_IPV6", False), patch.object(svb, "AsyncSession") as cls:
            svb._cffi_session({})
        self.assertNotIn("curl_options", cls.call_args.kwargs)

    async def test_custom_api_url_with_redirect(self):
        """SVITLOBOT_API_URL: один GET на релей, 302 -> кінцева адреса (як у Google Apps Script), той самий парсинг."""
        from aiohttp import web
        from aiohttp.test_utils import TestServer

        hits = []

        async def relay(req):
            hits.append(req.path)
            raise web.HTTPFound("/echo")

        async def echo(req):
            hits.append(req.path)
            return web.Response(text=row(1, 1) + chr(10) + row(2, 2) + chr(10) + row(3, 3))

        async def forbidden(_):
            hits.append("/token")
            return web.Response(status=403)

        app = web.Application()
        app.add_routes([web.get("/exec", relay), web.get("/echo", echo), web.get("/token", forbidden)])
        async with TestServer(app) as srv:
            base = str(srv.make_url("/"))
            with patch.object(svb, "SVITLOBOT_API_URL", base + "exec"), patch.object(svb, "SVITLOBOT_TOKEN_URL", base + "token"):
                pts = await svb.fetch_points()
                raw = await svb.fetch_raw()
        self.assertEqual([p.status for p in pts], ["on", "off", "maint"])
        self.assertEqual([p.id for p in pts], [p.id for p in await svb.resolve_points(raw)])
        self.assertNotIn("/token", hits)  # токен не беремо — релей усе робить сам
        self.assertEqual(hits[:2], ["/exec", "/echo"])

    async def test_custom_api_url_errors(self):
        from aiohttp import web
        from aiohttp.test_utils import TestServer

        async def empty(_):
            return web.Response(text="  ")

        async def forbidden(_):
            return web.Response(status=403)

        app = web.Application()
        app.add_routes([web.get("/empty", empty), web.get("/403", forbidden)])
        async with TestServer(app) as srv:
            for path, status_ in (("empty", None), ("403", 403)):
                with patch.object(svb, "SVITLOBOT_API_URL", str(srv.make_url("/" + path))):
                    with self.assertRaises(svb.SourceError) as e:
                        await svb.fetch_raw()
                self.assertEqual(e.exception.status, status_)

    async def test_relay_html_error_is_source_error(self):
        """Google Apps Script віддає 200 зі сторінкою помилки (усередині — 403 від Світлобота) — не «0 точок», а збій."""
        from aiohttp import web
        from aiohttp.test_utils import TestServer

        async def gas_error(_):
            return web.Response(text="<!DOCTYPE html><title>Error</title>Exception: request failed, returned code 403",
                                content_type="text/html")

        app = web.Application()
        app.add_routes([web.get("/exec", gas_error)])
        async with TestServer(app) as srv:
            with patch.object(svb, "SVITLOBOT_API_URL", str(srv.make_url("/exec"))):
                with self.assertRaises(svb.SourceError) as e:
                    await svb.fetch_points()
        self.assertEqual(e.exception.status, 403)
        self.assertIn("HTML", str(e.exception))

    async def test_force_ipv6_connector(self):
        import socket

        with patch.object(svb, "SVITLOBOT_FORCE_IPV6", False):
            self.assertIsNone(svb._connector())
        with patch.object(svb, "SVITLOBOT_FORCE_IPV6", True):
            conn = svb._connector()
            try:
                self.assertEqual(conn._family, socket.AF_INET6)
            finally:
                await conn.close()
            with patch.object(svb.aiohttp, "ClientSession") as cs:
                svb._session({})
            self.assertEqual(cs.call_args.kwargs["connector"]._family, socket.AF_INET6)
            await cs.call_args.kwargs["connector"].close()


class ConfigTests(unittest.TestCase):
    def _load(self, **env):
        import importlib
        import os

        import config

        keys = ("SVITLOBOT_ENABLED", "SVITLOBOT_SITEKEY", "SVITLOBOT_TOKEN_SERVICE_URL",
                "SVITLOBOT_POLL_INTERVAL_SEC", "SVITLOBOT_POLL_INTERVAL", "SVITLOBOT_BACKOFF_SEC",
                "SVITLOBOT_API_URL", "SVITLOBOT_FORCE_IPV6", "SVITLOBOT_PROXY")
        clean = {k: v for k, v in os.environ.items() if k not in keys}
        with patch.dict(os.environ, {**clean, **env}, clear=True), patch("dotenv.load_dotenv", lambda *a, **k: False):
            return importlib.reload(config)

    def tearDown(self):
        import importlib

        import config

        importlib.reload(config)

    def test_defaults(self):
        c = self._load()
        self.assertTrue(c.SVITLOBOT_ENABLED)
        self.assertEqual(c.SVITLOBOT_SITEKEY, "0x4AAAAAAGXOB1dcp2HAazro")
        self.assertEqual(c.SVITLOBOT_TOKEN_SERVICE_URL, "")
        self.assertEqual(c.SVITLOBOT_POLL_INTERVAL, 600)
        self.assertEqual(c.SVITLOBOT_BACKOFF_SEC, 3600)
        self.assertEqual(c.SVITLOBOT_API_URL, "")
        self.assertFalse(c.SVITLOBOT_FORCE_IPV6)
        self.assertEqual(c.SVITLOBOT_PROXY, "")

    def test_env_overrides(self):
        c = self._load(SVITLOBOT_ENABLED="false", SVITLOBOT_SITEKEY=" key ",
                       SVITLOBOT_TOKEN_SERVICE_URL=" http://solver/turnstile ", SVITLOBOT_POLL_INTERVAL_SEC="900",
                       SVITLOBOT_BACKOFF_SEC="7200", SVITLOBOT_API_URL=" https://script.google.com/macros/s/X/exec ",
                       SVITLOBOT_FORCE_IPV6="true", SVITLOBOT_PROXY="  socks5://u:p@h:1080 ")
        self.assertFalse(c.SVITLOBOT_ENABLED)
        self.assertEqual((c.SVITLOBOT_SITEKEY, c.SVITLOBOT_TOKEN_SERVICE_URL), ("key", "http://solver/turnstile"))
        self.assertEqual((c.SVITLOBOT_POLL_INTERVAL, c.SVITLOBOT_BACKOFF_SEC), (900, 7200))
        self.assertEqual(c.SVITLOBOT_API_URL, "https://script.google.com/macros/s/X/exec")
        self.assertTrue(c.SVITLOBOT_FORCE_IPV6)
        self.assertEqual(c.SVITLOBOT_PROXY, "socks5://u:p@h:1080")


class BackoffTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        notifier._svb_next = notifier._svb_fails = 0

    async def asyncTearDown(self):
        notifier._svb_next = notifier._svb_fails = 0

    async def _pause(self, err):
        with (
            patch.object(notifier, "SVITLOBOT_ENABLED", True),
            patch.object(notifier.health, "mark", AsyncMock()),
            patch.object(notifier.time, "monotonic", return_value=1000.0),
            patch.object(svb, "fetch_points", AsyncMock(side_effect=err)),
        ):
            notifier._svb_next = 0
            await notifier.svitlobot_check(AsyncMock())
        return notifier._svb_next - 1000.0

    async def test_disabled_skips_poll_without_logging(self):
        with (
            patch.object(notifier, "SVITLOBOT_ENABLED", False),
            patch.object(svb, "fetch_points", AsyncMock()) as fetch,
            patch.object(notifier.health, "mark", AsyncMock()) as mark,
            self.assertNoLogs(notifier.log, level="WARNING"),
        ):
            await notifier.svitlobot_check(AsyncMock())
        fetch.assert_not_awaited()
        mark.assert_not_awaited()
        self.assertEqual((notifier._svb_next, notifier._svb_fails), (0, 0))

    async def test_403_429_hour(self):
        self.assertEqual(await self._pause(svb.SourceError("403", status=403)), 3600)
        self.assertEqual(await self._pause(svb.SourceError("429", 90, status=429)), 3600)
        self.assertEqual(await self._pause(svb.SourceError("429", 7200, status=429)), 7200)  # довший Retry-After

    async def _next_after_ok(self) -> float:
        with (
            patch.object(notifier, "SVITLOBOT_ENABLED", True),
            patch.object(notifier.health, "mark", AsyncMock()),
            patch.object(notifier.time, "monotonic", return_value=1000.0),
            patch.object(svb, "fetch_points", AsyncMock(return_value=[])),
            patch.object(svb, "apply", AsyncMock(return_value=[])),
        ):
            await notifier.svitlobot_check(AsyncMock())
        return notifier._svb_next - 1000.0

    async def test_poll_interval_600_http(self):
        with patch.object(svb, "SVITLOBOT_TOKEN_SERVICE_URL", "http://solver/turnstile"):
            self.assertEqual(await self._next_after_ok(), 600)
            self.assertEqual(await self._pause(svb.SourceError("мережа")), 1200)  # інша біда — 2× інтервалу

    async def test_poll_interval_60_tg(self):
        """TG-режим: стани вже в нашій БД — читаємо щохвилини."""
        with patch.object(svb, "SVITLOBOT_TOKEN_SERVICE_URL", ""), patch.object(svb, "SVITLOBOT_API_URL", ""):
            self.assertEqual(await self._next_after_ok(), 60)


class TgPointsTests(unittest.IsolatedAsyncioTestCase):
    async def test_long_dead_sensors_do_not_count(self):
        """«Нема» понад 3 доби — датчик лежить, а не світло; давнє «є» — нормально (канал пише лише про зміни)."""
        import db

        now, day = int(time.time()), 86400
        for ch, st, ago in (("dead", "off", 3 * day + 60), ("off", "off", 3 * day - 600), ("steady", "on", 30 * day)):
            await db.svitlobot_tg_upsert(ch, "dtek", "3.1", st, now - ago)
        self.assertEqual({p.id for p in await svb.fetch_tg_points()}, {"off", "steady"})


if __name__ == "__main__":
    unittest.main()
