"""Браузерна сесія ДТЕК (nodriver): один браузер за раз, гарантоване закриття, кукі й User-Agent -> curl_cffi."""
import asyncio
import contextlib
import json
import os
import sys
import time
import types
import unittest
from unittest.mock import patch

import dtek_http
from fake_dtek import fake_dtek

UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
HEADLESS_UA = UA.replace("Chrome/", "HeadlessChrome/")
PAGE = '<html><head><meta name="csrf-token" content="browser-tok"></head><body>DisconSchedule</body></html>'


class FakeCookie:
    def __init__(self, name, value, domain=".dtek-dnem.com.ua"):
        self.name, self.value, self.domain = name, value, domain


class FakeNodriver(types.ModuleType):
    """Замість nodriver: рахує запуски, одночасні браузери, закриття і тимчасові профілі."""

    def __init__(self, fail_get: Exception | None = None, cookies=None):
        super().__init__("nodriver")
        self.cdp = types.SimpleNamespace(
            browser=types.SimpleNamespace(get_version=lambda: ("get_version",)),
            network=types.SimpleNamespace(set_user_agent_override=lambda **kw: ("override", kw)))
        self.ua = HEADLESS_UA
        self.registry = set()  # як nodriver.util.__registered__instances__
        self.util = types.SimpleNamespace(get_registered_instances=lambda: self.registry)
        self.fail_get = fail_get
        self.start_sec = 0.05  # браузер стартує не миттєво — інші виклики встигають прийти
        self.start_error: Exception | None = None  # процес є, а nodriver до нього не достукався
        self.exit_sec = 0.0  # скільки Chromium ще живе (і пише у профіль) після terminate()
        self.close_sec = 0.05  # справжній aclose() ще закриває вебсокет — це не миттєво
        self.starts = self.active = self.max_active = self.stops = 0
        self.profiles: list[str] = []
        self.kwargs: list[dict] = []
        self.loops: list[tuple[str, asyncio.AbstractEventLoop]] = []  # на якій петлі йшла кожна дія з браузером
        self.browsers: list["_Browser"] = []
        self.cookie_list = cookies if cookies is not None else [
            FakeCookie("visid_incap_123", "v1"), FakeCookie("incap_ses_45_123", "s1"),
            FakeCookie("reese84", "r1"), FakeCookie("XSRF-TOKEN", "x1"), FakeCookie("_ga", "g", ".google.com")]

    def seen(self, what: str):
        self.loops.append((what, asyncio.get_running_loop()))

    async def start(self, **kw):
        self.seen("start")
        self.starts += 1
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        self.kwargs.append(kw)
        self.profiles.append(kw["user_data_dir"])
        b = _Browser(self, kw["user_data_dir"])
        self.browsers.append(b)
        self.registry.add(b)  # nodriver реєструє браузер одразу з процесом і після stop() сам не прибирає
        await asyncio.sleep(self.start_sec)
        if self.start_error:
            raise self.start_error
        return b


class _Tab:
    def __init__(self, nd):
        self.nd = nd

    async def send(self, cmd):
        self.nd.seen("send")
        if cmd[0] == "get_version":
            return ("1.3", "HeadlessChrome/131.0.0.0", "rev", self.nd.ua, "js")
        self.nd.ua = cmd[1]["user_agent"]  # Network.setUserAgentOverride

    async def get(self, url):
        self.nd.seen("page")
        assert url == dtek_http.PAGE_URL
        if self.nd.fail_get:
            raise self.nd.fail_get
        return self

    async def evaluate(self, expr, return_by_value=False):
        self.nd.seen("evaluate")
        assert expr == "navigator.userAgent" and return_by_value
        return self.nd.ua

    async def get_content(self):
        self.nd.seen("content")
        return PAGE


class _Cookies:
    def __init__(self, nd):
        self.nd = nd

    async def get_all(self, requests_cookie_format=False):
        self.nd.seen("cookies")
        return list(self.nd.cookie_list)


class _Process:
    """asyncio.subprocess.Process Chromium: після terminate() ще exit_sec дописує профіль і лише тоді виходить."""

    def __init__(self, nd, profile):
        self.nd, self.profile = nd, profile
        self.returncode = None
        self.exited = asyncio.Event()
        self.killed = False

    def _exit(self, code):
        if self.returncode is None:
            os.makedirs(os.path.join(self.profile, "Default"), exist_ok=True)
            self.returncode = code
            self.nd.active -= 1
            self.exited.set()

    def terminate(self):
        asyncio.get_running_loop().call_later(self.nd.exit_sec, self._exit, -15)

    def kill(self):
        self.killed = True
        self._exit(-9)

    async def wait(self):
        await self.exited.wait()
        return self.returncode


class _Browser:
    def __init__(self, nd, profile):
        self.nd = nd
        self.config = types.SimpleNamespace(user_data_dir=profile)
        self._process = _Process(nd, profile)
        self.cookies = _Cookies(nd)
        self._listener_task = self.listener = asyncio.create_task(asyncio.Event().wait())  # Connection.aopen()
        self.closing: asyncio.Task | None = None

    async def aclose(self):
        """Як Connection.aclose() у nodriver: чекає слухача, тож мусить іти на петлі, де він створений."""
        if self._listener_task is not None:
            self._listener_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._listener_task
            self._listener_task = None
        await asyncio.sleep(self.nd.close_sec)

    async def get(self, url):
        self.nd.seen("get")
        assert url == "about:blank"
        return _Tab(self.nd)

    def stop(self):
        """Як Browser.stop(): синхронна, повертає None, а aclose() лишає задачею на поточній петлі."""
        self.nd.seen("stop")
        self.closing = asyncio.get_event_loop().create_task(self.aclose())
        self.nd.stops += 1
        self._process.terminate()


class BrowserCase(unittest.IsolatedAsyncioTestCase):
    def use(self, nd: FakeNodriver):
        for p in (patch.dict(sys.modules, {"nodriver": nd}), patch.object(dtek_http, "BROWSER_ENABLED", True),
                  patch.object(dtek_http, "CHROME_EXECUTABLE_PATH", "/usr/bin/chromium"),
                  patch.object(dtek_http, "WAIT_SEC", (0.0, 0.0))):
            p.start()
            self.addCleanup(p.stop)
        return nd


class LockTests(BrowserCase):
    async def test_concurrent_refresh_runs_one_browser(self):
        nd = self.use(FakeNodriver())
        results = await asyncio.gather(*(dtek_http.refresh_browser_session() for _ in range(5)))
        self.assertEqual(nd.starts, 1)  # п'ятеро попросили — браузер один
        self.assertEqual(nd.max_active, 1)
        self.assertTrue(all(r is results[0] for r in results))
        self.assertEqual(results[0].user_agent, UA)  # «HeadlessChrome» підмінено на звичайний Chrome
        self.assertEqual(results[0].csrf, "browser-tok")
        self.assertEqual(set(results[0].cookies), {"visid_incap_123", "incap_ses_45_123", "reese84", "XSRF-TOKEN"})
        kw = nd.kwargs[0]
        self.assertTrue(kw["headless"])
        self.assertEqual(kw["browser_executable_path"], "/usr/bin/chromium")
        for arg in ("--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu"):
            self.assertIn(arg, kw["browser_args"])
        self.assertEqual(nd.stops, 1)
        self.assertFalse(os.path.exists(nd.profiles[0]))  # тимчасовий профіль прибрано
        self.assertEqual(nd.registry, set())  # без цього кожен запуск лишав ~10 МБ у пам'яті

    async def test_cooldown_between_launches(self):
        nd = self.use(FakeNodriver())
        await dtek_http.refresh_browser_session()
        dtek_http.mark_browser_stale()
        self.assertIsNone(await dtek_http.refresh_browser_session())  # протухли, але ще 5 хв cooldown
        self.assertEqual(nd.starts, 1)
        with patch.object(dtek_http, "_browser_last_try", time.time() - 301):
            self.assertIsNotNone(await dtek_http.refresh_browser_session())
        self.assertEqual(nd.starts, 2)


class ProxyBrowserTests(BrowserCase):
    async def test_browser_and_curl_share_one_sticky_ip(self):
        """Браузер іде через локальний місток (Chromium не вміє creds у URL проксі); curl — напряму через
        DataImpulse з тим самим sessid: інакше Incapsula побачить кукі одного IP і запит з іншого."""
        nd = self.use(FakeNodriver())
        with patch.object(dtek_http, "DTEK_PROXY", "http://u__cr.ua:p@gw.dataimpulse.com:823"):
            before = dtek_http._proxy_session
            bs = await dtek_http.refresh_browser_session()
            self.assertIsNotNone(bs)
            self.assertNotEqual(dtek_http._proxy_session, before)  # кожен запуск браузера — свіжий «липучий» IP
            self.assertEqual(bs.sess, dtek_http._proxy_session)
            expected = "http://u__cr.ua;sessid." + dtek_http._proxy_session + ";sessttl.30:p@gw.dataimpulse.com:823"
            # браузер бачить лише локальний місток, який додає Proxy-Authorization замість нього
            self.assertRegex(nd.kwargs[0]["browser_args"][-1], r"--proxy-server=http://127\.0\.0\.1:\d+$")
            self.assertEqual(dtek_http.proxy_url(), expected)  # і curl-сесія виходить з того самого IP

    async def test_proxy_connections_end_with_the_browser(self):
        """З'єднання, яке лишилось після браузера, місток закриває сам, а не лишає висіти до кінця процесу."""
        class Nodriver(FakeNodriver):
            async def start(self, **kw):
                port = int(kw["browser_args"][-1].rsplit(":", 1)[1])
                self.reader, self.writer = await asyncio.open_connection("127.0.0.1", port)
                return await super().start(**kw)

        nd = self.use(Nodriver())
        with patch.object(dtek_http, "DTEK_PROXY", "http://u__cr.ua:p@gw.dataimpulse.com:823"):
            self.assertIsNotNone(await dtek_http.refresh_browser_session())
        try:
            self.assertEqual(await dtek_http._on_browser_loop(asyncio.wait_for(nd.reader.read(1), 2)), b"")
        finally:
            dtek_http._loop().call_soon_threadsafe(nd.writer.close)

    async def test_cached_cookies_of_other_proxy_session_are_dropped(self):
        nd = self.use(FakeNodriver())
        with patch.object(dtek_http, "DTEK_PROXY", "http://u__cr.ua:p@gw.dataimpulse.com:823"):
            await dtek_http.refresh_browser_session()
            dtek_http.rotate_proxy_session()  # restart/process: сесія проксі вже минуща
            dtek_http._browser_loaded = False
            self.assertIsNone(dtek_http.browser_session())


class CleanupTests(BrowserCase):
    async def test_browser_stopped_when_page_fails(self):
        nd = self.use(FakeNodriver(fail_get=RuntimeError("net::ERR_CONNECTION_RESET")))
        with self.assertLogs("dtek_http", "WARNING"):
            self.assertIsNone(await dtek_http.refresh_browser_session())
        self.assertEqual((nd.starts, nd.stops, nd.active), (1, 1, 0))
        self.assertFalse(os.path.exists(nd.profiles[0]))
        self.assertIsNone(dtek_http.browser_session())
        self.assertEqual(nd.registry, set())  # і при помилці теж

    async def test_browser_stopped_when_no_cookies(self):
        nd = self.use(FakeNodriver(cookies=[]))
        with self.assertLogs("dtek_http", "WARNING"):
            self.assertIsNone(await dtek_http.refresh_browser_session())
        self.assertEqual(nd.stops, 1)

    async def test_browser_stopped_on_timeout(self):
        nd = self.use(FakeNodriver())
        with patch.object(dtek_http, "WAIT_SEC", (5.0, 5.0)), patch.object(dtek_http, "DTEK_BROWSER_TIMEOUT_SEC", 1), \
                self.assertLogs("dtek_http", "WARNING"):
            self.assertIsNone(await dtek_http.refresh_browser_session())
        self.assertEqual((nd.stops, nd.active), (1, 0))
        self.assertFalse(os.path.exists(nd.profiles[0]))


class LoopTests(BrowserCase):
    """Увесь браузер живе на dtek_http._loop(): інакше aclose() чекає слухача з чужої петлі і падає з
    RuntimeError «attached to a different loop»."""

    def assert_closed_cleanly(self, nd):
        b = nd.browsers[0]
        self.assertTrue(b.listener.done())  # слухач добитий ще до повернення з refresh_browser_session()
        self.assertTrue(b.closing.done())
        self.assertIsNone(b.closing.exception())
        self.assertEqual({what for what, loop in nd.loops if loop is not dtek_http._loop()}, set())

    async def test_whole_browser_life_on_its_own_loop(self):
        nd = self.use(FakeNodriver())
        self.assertIsNotNone(await dtek_http.refresh_browser_session())
        self.assertLessEqual({"start", "get", "page", "evaluate", "content", "cookies", "stop"},
                             {what for what, _ in nd.loops})
        self.assert_closed_cleanly(nd)

    async def test_closed_on_its_own_loop_after_timeout(self):
        nd = self.use(FakeNodriver())
        with patch.object(dtek_http, "WAIT_SEC", (5.0, 5.0)), patch.object(dtek_http, "DTEK_BROWSER_TIMEOUT_SEC", 1), \
                self.assertLogs("dtek_http", "WARNING"):
            self.assertIsNone(await dtek_http.refresh_browser_session())
        self.assert_closed_cleanly(nd)
        self.assertNotIn("content", {what for what, _ in nd.loops})  # збір зі сторінки скасовано, а не покинуто


class CleanupInterruptedTests(BrowserCase):
    """Скасування посеред закриття браузера не сміє лишати профіль, місток до проксі й браузер у реєстрі."""

    def assert_nothing_left(self, nd):
        self.assertFalse(os.path.exists(nd.profiles[0]))
        self.assertEqual(nd.registry, set())

    async def test_slow_close_does_not_eat_the_session(self):
        nd = self.use(FakeNodriver())
        nd.close_sec = 1.5
        with patch.object(dtek_http, "DTEK_BROWSER_TIMEOUT_SEC", 1):  # ліміт — на запуск і збір, не на закриття
            self.assertIsNotNone(await dtek_http.refresh_browser_session())
        self.assert_nothing_left(nd)

    async def test_cancelled_by_caller_while_closing(self):
        nd = self.use(FakeNodriver())
        nd.close_sec = 1
        with patch.object(dtek_http, "DTEK_PROXY", "http://u__cr.ua:p@gw.dataimpulse.com:823"):
            task = asyncio.create_task(dtek_http.refresh_browser_session())
            async with asyncio.timeout(5):
                while not nd.stops:
                    await asyncio.sleep(0.01)
            task.cancel()  # так робить asyncio.timeout у providers.py
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assert_nothing_left(nd)
        port = int(nd.kwargs[0]["browser_args"][-1].rsplit(":", 1)[1])
        with self.assertRaises(OSError):
            await asyncio.open_connection("127.0.0.1", port)


class NothingLeftTests(BrowserCase):
    """Після запуску не лишається ні процесу Chromium, ні профілю — хоч би як запуск закінчився."""

    async def assert_nothing_left(self, nd):
        await asyncio.sleep(0.5)  # запізнілий запис у профіль теж мав би вже статися
        self.assertEqual((nd.starts, nd.stops, nd.active), (1, 1, 0))
        self.assertEqual(nd.registry, set())
        self.assertFalse(os.path.exists(nd.profiles[0]))

    async def test_profile_removed_only_after_chromium_exits(self):
        nd = self.use(FakeNodriver())
        nd.exit_sec = 0.3
        self.assertIsNotNone(await dtek_http.refresh_browser_session())
        await self.assert_nothing_left(nd)
        self.assertFalse(nd.browsers[0]._process.killed)  # вийшов сам — не вбиваємо

    async def test_chromium_ignoring_terminate_is_killed(self):
        nd = self.use(FakeNodriver())
        nd.exit_sec = 3600
        with patch.object(dtek_http, "BROWSER_EXIT_SEC", 0.2):
            self.assertIsNotNone(await dtek_http.refresh_browser_session())
        await self.assert_nothing_left(nd)
        self.assertTrue(nd.browsers[0]._process.killed)

    async def test_start_slower_than_the_limit(self):
        nd = self.use(FakeNodriver())
        nd.start_sec = 1
        with patch.object(dtek_http, "DTEK_BROWSER_TIMEOUT_SEC", 0.7), self.assertLogs("dtek_http", "WARNING"):
            self.assertIsNone(await dtek_http.refresh_browser_session())
        await self.assert_nothing_left(nd)

    async def test_nodriver_could_not_connect(self):
        """nodriver здається («Failed to connect to browser»), а процес за собою не закриває."""
        nd = self.use(FakeNodriver())
        nd.start_error = Exception("Failed to connect to browser")
        with self.assertLogs("dtek_http", "WARNING"):
            self.assertIsNone(await dtek_http.refresh_browser_session())
        await self.assert_nothing_left(nd)


class CurlTests(BrowserCase):
    async def test_cookies_and_user_agent_go_to_curl(self):
        """Кукі ще немає -> перед першим запитом браузер; далі curl_cffi з його кукі, User-Agent і csrf."""
        nd = self.use(FakeNodriver())
        with fake_dtek(lambda m, u, f: (200, {"result": True, "data": {"1": {}}})) as s:
            payload = await dtek_http.ajax(dtek_http.ajax_form("getHomeNum", [("street", "вул. Робоча")]), "tok")
        self.assertEqual(payload["data"], {"1": {}})
        self.assertEqual(nd.starts, 1)
        self.assertEqual(s.cookies["reese84"], "r1")
        self.assertEqual(s.cookies["incap_ses_45_123"], "s1")
        self.assertNotIn("_ga", s.cookies)  # чужі домени не беремо
        self.assertEqual(s.headers["User-Agent"], UA)
        _, _, _, headers = s.calls[-1]
        self.assertEqual(headers["User-Agent"], UA)
        self.assertEqual(headers["X-Requested-With"], "XMLHttpRequest")
        cache = json.load(open(dtek_http.DTEK_COOKIE_CACHE, encoding="utf-8"))
        self.assertEqual((cache["user_agent"], cache["cookies"]["reese84"]), (UA, "r1"))

    async def test_stub_instead_of_json_refreshes_and_retries(self):
        nd = self.use(FakeNodriver())
        # кукі з кешу свіжі, але сайт їх уже не приймає
        with open(dtek_http.DTEK_COOKIE_CACHE, "w", encoding="utf-8") as f:
            json.dump({"cookies": {"reese84": "old"}, "user_agent": "OldUA", "ts": time.time(), "csrf": "old"}, f)
        answers = iter([(200, '<html><iframe src="/_Incapsula_Resource?x"></iframe></html>'),
                        (200, {"result": True, "data": {"7": {}}})])
        with fake_dtek(lambda m, u, f: next(answers)) as s:
            payload = await dtek_http.ajax({"method": "getHomeNum"}, "page-tok")
        self.assertEqual(payload["data"], {"7": {}})
        self.assertEqual(nd.starts, 1)  # заглушка -> рівно один браузер
        (_, _, _, first), (_, _, _, second) = s.calls
        self.assertEqual(first["User-Agent"], "OldUA")
        self.assertEqual(first["X-CSRF-Token"], "page-tok")
        self.assertEqual(second["User-Agent"], UA)  # повтор — з новими кукі, UA і csrf зі сторінки браузера
        self.assertEqual(second["X-CSRF-Token"], "browser-tok")
        self.assertEqual(s.cookies["reese84"], "r1")
        self.assertEqual(dtek_http.backoff_left(), 0)

    async def test_still_stub_after_refresh_is_blocked(self):
        nd = self.use(FakeNodriver())
        with fake_dtek(lambda m, u, f: (200, "<html>not json</html>")) as s:
            with self.assertRaises(dtek_http.Blocked):
                await dtek_http.ajax({"method": "getHomeNum"}, "tok")
            self.assertAlmostEqual(dtek_http.backoff_left(), 300, delta=10)
        self.assertEqual(nd.starts, 1)  # браузер раз на старті; повторний — cooldown 5 хв
        self.assertEqual(len(s.calls), 1)

    async def test_fresh_cache_skips_browser_stale_cache_refreshes(self):
        nd = self.use(FakeNodriver())
        with open(dtek_http.DTEK_COOKIE_CACHE, "w", encoding="utf-8") as f:
            json.dump({"cookies": {"reese84": "cached"}, "user_agent": UA, "ts": time.time() - 60}, f)
        with fake_dtek(lambda m, u, f: (200, "<html>" + "x" * 30000 + "</html>")) as s:
            await dtek_http.request("GET", dtek_http.PAGE_URL)
        self.assertEqual(nd.starts, 0)  # кукі молодші за DTEK_COOKIE_TTL_SEC — браузер не потрібен
        self.assertEqual(s.cookies["reese84"], "cached")
        with patch.object(dtek_http, "_browser", None), patch.object(dtek_http, "_browser_loaded", False):
            with open(dtek_http.DTEK_COOKIE_CACHE, "w", encoding="utf-8") as f:
                json.dump({"cookies": {"reese84": "cached"}, "user_agent": UA, "ts": time.time() - 1300}, f)
            with fake_dtek(lambda m, u, f: (200, "<html>" + "x" * 30000 + "</html>")) as s:
                await dtek_http.request("GET", dtek_http.PAGE_URL)
            self.assertEqual(nd.starts, 1)  # старші за 20 хв — новий браузер
            self.assertEqual(s.cookies["reese84"], "r1")


if __name__ == "__main__":
    unittest.main()


class PageCacheTests(BrowserCase):
    """Сторінку (~800 КБ) тягнемо раз на DTEK_COOKIE_TTL_SEC, а не щоциклу: csrf під поточні кукі вже є."""

    async def test_second_probe_skips_page(self):
        import dtek_site
        from test_queues_directory import dtek_house, page

        def respond(method, url, form):
            if method == "GET":
                return 200, page(["вул. Робоча"])
            return 200, {"result": True, "data": {"5": dtek_house("14.1")}}

        with fake_dtek(respond) as s, patch.object(dtek_site.asyncio, "sleep"):
            first = await dtek_site.probe(["вул. Робоча"])
            second = await dtek_site.probe(["вул. Робоча"])
        self.assertEqual([m for m, *_ in s.calls], ["GET", "POST", "POST"])
        self.assertTrue(first.page_fetched)
        self.assertFalse(second.page_fetched)
        self.assertEqual(s.calls[-1][2]["data[2][value]"], "20.11.2026 13:35")  # updateFact з кешу сторінки
        self.assertEqual(s.calls[-1][3]["X-CSRF-Token"], "tok")
        with patch.object(dtek_http, "_page", {**dtek_http._page, "ts": time.time() - 1300}), \
                fake_dtek(respond) as s2, patch.object(dtek_site.asyncio, "sleep"):
            await dtek_site.probe(["вул. Робоча"])
        self.assertEqual([m for m, *_ in s2.calls], ["GET", "POST"])  # токен старший за 20 хв — нова сторінка

    async def test_browser_csrf_means_no_page_at_all(self):
        import dtek_site

        nd = self.use(FakeNodriver())
        with fake_dtek(lambda m, u, f: (200, {"result": True, "data": {"1": {}}})) as s, \
                patch.object(dtek_site.asyncio, "sleep"):
            await dtek_site.probe(["вул. Робоча"])
        self.assertEqual(nd.starts, 1)
        self.assertEqual([m for m, *_ in s.calls], ["POST"])  # кукі й csrf — з браузера, сторінку curl не тягне
        self.assertEqual(s.calls[0][3]["X-CSRF-Token"], "browser-tok")

    async def test_antibot_drops_cached_csrf(self):
        dtek_http.remember_page("tok", "upd")
        with fake_dtek(lambda m, u, f: (200, '<iframe src="/_Incapsula_Resource">')):
            with self.assertRaises(dtek_http.Blocked):
                await dtek_http.ajax({"method": "getHomeNum"}, "tok", use_backoff=False)
        self.assertIsNone(dtek_http.cached_page())  # нові кукі — потрібен і новий токен
