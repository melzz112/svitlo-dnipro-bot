"""Запити до сайту ДТЕК (сторінка «Відключення» і «Перевірити адресу»).

Клієнт — curl_cffi.requests.AsyncSession(impersonate="chrome"): відбиток TLS/HTTP2 справжнього Chrome, тож
Incapsula не відрізняє бота від браузера за «рукостисканням». Напряму або через DTEK_PROXY. Одна сесія на процес: кукі (Incapsula, csrf)
живуть між запитами, заголовки — як у браузера, AJAX-запити — з X-Requested-With / Origin / Referer.

Бережний режим (сервер): будь-яка помилка чи антибот -> пауза 5 хв (DTEK_BACKOFF_FIRST_SEC), а якщо сайт відмовляє
поспіль — 10, 20 і до 30 хв (DTEK_BACKOFF_SEC); за цей час жоден запит до сайту не йде (Backoff піднімається одразу,
без мережі). Сідер довідника (scripts/seed_streets.py)
ходить з use_backoff=False і сам вирішує, скільки чекати.

Браузерна сесія (DTEK_BROWSER_SESSION_ENABLED): AJAX-ендпоінти хочуть кукі, які Incapsula видає лише після
своєї JS-перевірки (visid_incap_*, incap_ses_*, reese84). refresh_browser_session() на кілька секунд піднімає
headless Chromium (nodriver), відкриває сторінку відключень, бере всі кукі домену, User-Agent і csrf, і в finally
гарантовано закриває браузер і прибирає тимчасовий профіль. Одночасно — не більше одного браузера (asyncio.Lock),
не частіше раза на DTEK_BROWSER_COOLDOWN_SEC. Кукі живуть DTEK_COOKIE_TTL_SEC, кеш — у файлі DTEK_COOKIE_CACHE.
Оновлення: перед запитом, якщо кукі протухли; і коли AJAX/сторінка повернули заглушку замість даних —
кукі позначаються протухлими, браузер оновлює їх, запит повторюється один раз.

Проксі (DTEK_PROXY) — коли IP сервера заблоковано. Сам по собі проксі антибот не рятує: ротаційний IP змінюється
щоразу, і кукі Incapsula (видані для одного IP) не працюють. Тому:

- проксі тримаємо «липучим» — у юзернейм DataImpulse додається `sessid`, тож browser і curl виходять з одного й
  того самого IP ~30 хв (DTEK_PROXY_STICKY_SEC);
- браузер запускаємо й через цей самий проксі (`--proxy-server=...`): саме він доходить до JS-перевірки Incapsula
  і збирає кукі (visid_incap_*, incap_ses_*, reese84) для цього IP;
- кожен новий запуск браузера = новий sessid, тож кукі й IP завжди з однієї пари; curl-сесія після цього
  перестворюється з тими самими куками й тим самим sessid.

Заглушка — нова сесія (нові кукі з браузера), свіжий csrf і один повтор.
"""
import asyncio
import base64
import contextlib
import json as _json
import logging
import os
import random
import re
import shutil
import socket
import tempfile
import time
import uuid
from dataclasses import asdict, dataclass, field

from curl_cffi import CurlError
from curl_cffi.requests import AsyncSession

from config import (CHROME_EXECUTABLE_PATH, DTEK_BACKOFF_FIRST_SEC, DTEK_BACKOFF_SEC, DTEK_BROWSER_COOLDOWN_SEC,
                    DTEK_BROWSER_SESSION_ENABLED, DTEK_BROWSER_TIMEOUT_SEC, DTEK_COOKIE_CACHE, DTEK_COOKIE_TTL_SEC, DTEK_PROXY,
                    DTEK_PROXY_SESS_TTL_MIN)

log = logging.getLogger(__name__)

ORIGIN = "https://www.dtek-dnem.com.ua"
PAGE_URL = f"{ORIGIN}/ua/shutdowns"
AJAX_URL = f"{ORIGIN}/ua/ajax"

IMPERSONATE = "chrome"  # останній Chrome, який знає встановлений curl_cffi
TIMEOUT = 20
HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "uk-UA,uk;q=0.9",
}
AJAX_HEADERS = {
    "Accept": "application/json, text/javascript, */*; q=0.01",
    "Accept-Language": "uk-UA,uk;q=0.9",
    "X-Requested-With": "XMLHttpRequest",
    "Origin": ORIGIN,
    "Referer": PAGE_URL,
    "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
}


class DtekError(Exception):
    """Сайт ДТЕК не відповів або відповів не тим."""


class Blocked(DtekError):
    """Антибот (Incapsula), 403 чи 429."""


class Backoff(DtekError):
    """Після помилки сайт не смикаємо, поки триває пауза, — запит навіть не надсилали."""


PROXY_TRIES = 4  # IP проксі часом рвуть з'єднання; повтор іде новим з'єднанням, зазвичай з іншого IP
ERRORS = (DtekError, ValueError)  # що ловити навколо запитів до ДТЕК


@dataclass
class Response:
    status_code: int
    text: str
    headers: dict = field(default_factory=dict)

    def json(self):
        try:
            return _json.loads(self.text)
        except ValueError as e:
            raise ValueError(f"ДТЕК: не JSON ({self.text[:60]!r})") from e


_proxy_session = uuid.uuid4().hex[:12]  # «липучий» ID проксі: змінюється разом з кукі браузера


def new_session() -> AsyncSession:
    """Окрема функція — щоб тести підставляли фейкову сесію."""
    kw = {"proxy": proxy_url()} if proxy_url() else {}
    return AsyncSession(impersonate=IMPERSONATE, headers=dict(HEADERS), timeout=TIMEOUT, **kw)


def _sticky_login(proxy: str, sess: str) -> str:
    """user__cr.ua -> user__cr.ua;sessid.X;sessttl.N (DataImpulse: той самий IP N хв, типово 30).
    Без «__» — user__sessid.X."""
    scheme, _, rest = proxy.partition("://")
    creds, at, host = rest.rpartition("@")
    if not at or ":" not in creds:
        return proxy  # без логіна/пароля — лишаємо як є
    user, _, password = creds.partition(":")
    head, sep, params = user.partition("__")
    tail = f";sessttl.{DTEK_PROXY_SESS_TTL_MIN}" if DTEK_PROXY_SESS_TTL_MIN > 0 else ""
    if "sessid." not in user:
        user = f"{head}{sep or '__'}{params + ';' if sep else ''}sessid.{sess}{tail}"
    return f"{scheme}://{user}:{password}@{host}"


def proxy_url() -> str:
    """Адреса проксі для поточної сесії: той самий вихідний IP і в браузера, і в curl (інакше кукі не паряться)."""
    if not DTEK_PROXY:
        return ""
    return _sticky_login(DTEK_PROXY, _proxy_session)


def rotate_proxy_session():
    """Новий «липучий» IP: викликаємо разом з новими кукі, щоб браузер і curl виходили з однієї пари."""
    global _proxy_session
    _proxy_session = uuid.uuid4().hex[:12]


class _LocalProxy:
    """Місток на 127.0.0.1 для браузера: Chromium не вміє логін:пароль у URL проксі (ERR_NO_SUPPORTED_PROXIES),
    а DataImpulse без авторизації з'єднання не приймає. Локальний проксі приймає CONNECT від Chromium і
    додає Proxy-Authorization, коли проксідує його до DataImpulse. curl_cffi йде напряму через DTEK_PROXY."""

    def __init__(self, proxy: str):
        scheme, _, rest = proxy.partition("://")
        creds, at, hostport = rest.rpartition("@")
        self.user, _, self.password = (creds or "").partition(":")
        self.host, _, self.port = hostport.partition(":")
        self.port = int(self.port or 823)
        self._server: asyncio.AbstractServer | None = None
        # Chromium закрив з'єднання — asyncio забуває задачу _client, хоч та ще чекає DataImpulse, і GC знищує її
        # посеред роботи («Task was destroyed but it is pending!»). Тому тримаємо посилання самі, до close().
        self._tasks: set[asyncio.Task] = set()
        self._closed = False

    async def start(self) -> str:
        """Слухати 127.0.0.1 і повернути адресу для --proxy-server."""
        if self._server is None:
            self._server = await asyncio.start_server(self._client, "127.0.0.1", 0)
        return f"http://127.0.0.1:{self._server.sockets[0].getsockname()[1]}"

    async def close(self):
        """Браузер закрито: не слухаємо і обриваємо з'єднання, що лишились (обидва боки закриває _client)."""
        self._closed = True
        if self._server is not None:
            self._server.close()
        tasks = list(self._tasks)
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _client(self, cr, cw):
        task = asyncio.current_task()
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        try:
            if self._closed:  # з'єднання прийняли перед самим close(), а задача почалась уже після нього
                return
            line = await cr.readuntil(b"\r\n")
            if not line.startswith(b"CONNECT"):
                cw.write(b"HTTP/1.1 405 Method Not Allowed\r\n\r\n")
                await cw.drain()
                return
            _, target, _ = line.split()
            while True:
                h = await cr.readuntil(b"\r\n")
                if h in (b"\r\n", b"\n"):
                    break
            auth = b""
            if self.user:
                token = base64.b64encode(f"{self.user}:{self.password}".encode()).decode()
                auth = b"Proxy-Authorization: Basic " + token.encode() + b"\r\n"
            ur, uw = await asyncio.open_connection(self.host, self.port)
            uw.write(b"CONNECT " + target + b" HTTP/1.1\r\nHost: " + self.host.encode() + b":"
                     + str(self.port).encode() + b"\r\n" + auth + b"\r\n")
            await uw.drain()
            resp = await ur.readuntil(b"\r\n\r\n")
            if not resp.startswith(b"HTTP/1.1 200"):
                cw.write(resp)
                await cw.drain()
                return
            cw.write(resp)
            await cw.drain()
            await asyncio.gather(_pipe(cr, uw), _pipe(ur, cw))
        except (asyncio.LimitOverrunError, ConnectionError, asyncio.IncompleteReadError):
            pass
        finally:
            try:
                cw.close()
            except Exception:
                pass
            try:
                uw.close()
            except Exception:
                pass


async def _pipe(src, dst):
    try:
        while True:
            data = await src.read(65536)
            if not data:
                break
            dst.write(data)
            await dst.drain()
    except (ConnectionError, asyncio.LimitOverrunError):
        pass
    finally:
        try:
            dst.write_eof()
        except Exception:
            pass


_session = None
_backoff_until = 0.0
_backoff_reason = ""
_backoff_n = 0  # скільки пауз поспіль


def session():
    global _session
    if _session is None:
        _session = new_session()
        _apply_browser(_session)  # нова сесія curl одразу з кукі й User-Agent браузера
    return _session


# ---------- браузерна сесія (nodriver): кукі Incapsula і User-Agent ----------

BROWSER_ENABLED = DTEK_BROWSER_SESSION_ENABLED  # і з проксі теж: браузер іде тим самим «липучим» IP, тож кукі паряться
BROWSER_ARGS = ["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu", "--lang=uk-UA",
                "--no-first-run", "--no-default-browser-check", "--disable-extensions", "--mute-audio"]
WAIT_SEC = (5.0, 8.0)  # скільки чекати фонову JS-ініціалізацію сторінки
BROWSER_EXIT_SEC = 10  # стільки чекаємо, поки Chromium вийде сам; далі — kill


@dataclass
class BrowserSession:
    cookies: dict[str, str]
    user_agent: str
    ts: float
    csrf: str | None = None
    domains: dict[str, str] = field(default_factory=dict)  # кука -> домен (для curl)
    update: str | None = None  # DisconSchedule.fact.update зі сторінки (поле updateFact у запитах)
    stale: bool = False
    sess: str = ""  # «липучий» sessid проксі, для якого видані кукі (без проксі — порожньо)

    def fresh(self) -> bool:
        return not self.stale and time.time() - self.ts < DTEK_COOKIE_TTL_SEC


_browser: BrowserSession | None = None
_browser_loaded = False  # кеш з файлу вже підтягнули
_browser_last_try = 0.0
_browser_locks: dict = {}


def _lock() -> asyncio.Lock:
    """Lock на поточний event loop (у тестах і в сідері loop буває не один)."""
    loop = asyncio.get_running_loop()
    return _browser_locks.setdefault(id(loop), asyncio.Lock())


def browser_session() -> BrowserSession | None:
    _load_cache()
    return _browser


def _load_cache():
    global _browser, _browser_loaded
    if _browser_loaded:
        return
    _browser_loaded = True
    try:
        with open(DTEK_COOKIE_CACHE, encoding="utf-8") as f:
            data = _json.load(f)
        _browser = BrowserSession(**{k: data[k] for k in ("cookies", "user_agent", "ts", "csrf", "domains", "update", "sess") if k in data})
        if _browser and DTEK_PROXY and _browser.sess != _proxy_session:
            _browser = None  # кукі з кешу видані для минучого sessid (іншого IP) — браузер збере нові
    except (OSError, ValueError, TypeError, KeyError):
        _browser = None


def _save_cache(bs: BrowserSession):
    try:
        os.makedirs(os.path.dirname(DTEK_COOKIE_CACHE) or ".", exist_ok=True)
        tmp = DTEK_COOKIE_CACHE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            _json.dump({k: v for k, v in asdict(bs).items() if k != "stale"}, f, ensure_ascii=False)
        os.replace(tmp, DTEK_COOKIE_CACHE)
    except OSError as e:  # кеш — не привід зламати запити
        log.warning("ДТЕК: кеш кукі не збережено: %r", e)


def _apply_browser(s):
    """Кукі й User-Agent браузера -> сесія curl_cffi."""
    bs = browser_session()
    if not bs or bs.stale:
        return
    for name, value in bs.cookies.items():
        try:
            s.cookies.set(name, value, domain=bs.domains.get(name) or ".dtek-dnem.com.ua")
        except Exception:  # pragma: no cover — формат банки кукі різних версій curl_cffi
            s.cookies[name] = value
    if bs.user_agent:
        s.headers["User-Agent"] = bs.user_agent


def mark_browser_stale():
    if _browser:
        _browser.stale = True


def _csrf(html: str) -> str | None:
    m = re.search(r'<meta[^>]+name="csrf-token"[^>]+content="([^"]+)"', html or "")
    return m.group(1) if m else None


async def _start_browser(profile: str, proxy_arg: str | None):
    """Запуск Chromium. Лише на _loop(): nodriver прив'язує процес і з'єднання до петлі, де його запущено."""
    args = list(BROWSER_ARGS)
    if proxy_arg:
        args.append(f"--proxy-server={proxy_arg}")
    return await nodriver().start(headless=True, browser_executable_path=CHROME_EXECUTABLE_PATH,
                                  browser_args=args, user_data_dir=profile, sandbox=False, lang="uk-UA")


def _loop():
    """Постійна подія для браузера (у окремому потоці) — щоб nodriver і таймаут не конфліктували."""
    global _browser_loop
    if _browser_loop is None or _browser_loop.is_closed():
        import threading
        _browser_loop = asyncio.new_event_loop()
        threading.Thread(target=_browser_loop.run_forever, daemon=True).start()
    return _browser_loop


_browser_loop: asyncio.AbstractEventLoop | None = None


def _on_browser_loop(coro) -> asyncio.Future:
    """Виконати корутину на петлі браузера й дочекатися її з петлі бота (скасування теж передається)."""
    return asyncio.wrap_future(asyncio.run_coroutine_threadsafe(coro, _loop()))


async def _harvest(browser) -> BrowserSession:
    """Сторінка відключень -> кукі домену, User-Agent, csrf. Лише на _loop(): там живе з'єднання браузера."""
    tab = await browser.get("about:blank")
    await _plain_user_agent(tab)
    tab = await tab.get(PAGE_URL)
    await asyncio.sleep(random.uniform(*WAIT_SEC))  # JS Incapsula ставить reese84 / incap_ses_*
    user_agent = await tab.evaluate("navigator.userAgent", return_by_value=True)
    html = await tab.get_content()
    cookies, domains = {}, {}
    for c in await browser.cookies.get_all():
        if "dtek" in (c.domain or ""):
            cookies[c.name] = c.value
            domains[c.name] = c.domain
    if not cookies:
        raise DtekError("браузер не отримав кукі сайту ДТЕК")
    upd = re.search(r'DisconSchedule\.fact\s*=\s*\{.*?"update"\s*:\s*"([^"]+)"', html or "", re.S)
    return BrowserSession(cookies, str(user_agent or ""), time.time(), _csrf(html), domains, upd and upd.group(1),
                          sess=(_proxy_session if DTEK_PROXY else ""))


async def _close_browser(profile: str):
    """Закрити браузер з цим профілем, якщо процес узагалі з'явився. Лише на _loop(). Шукаємо в реєстрі nodriver,
    бо start() може не повернути браузер (не достукався до Chromium або вийшов час), а процес уже працює."""
    uc = nodriver()
    for browser in [b for b in _registry(uc) if b.config.user_data_dir == profile]:
        try:
            await _stop_browser(browser)
        finally:
            _registry(uc).discard(browser)


async def _stop_browser(browser):
    """stop() синхронна і лишає aclose() задачею на поточній петлі, а та чекає слухача з'єднання, створеного на
    _loop(), — з петлі бота це «attached to a different loop». Далі чекаємо, поки процес справді вийде."""
    process = browser._process  # stop() може його забути
    before = asyncio.all_tasks()
    try:
        browser.stop()
        closing = asyncio.all_tasks() - before  # aclose(): добиває слухача і закриває сокет
        if closing:
            done, _ = await asyncio.wait(closing, timeout=BROWSER_EXIT_SEC)
            for t in done:
                if not t.cancelled() and t.exception():
                    log.warning("ДТЕК: з'єднання з браузером не закрилось чисто: %r", t.exception())
        if process is not None:
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(process.wait(), BROWSER_EXIT_SEC)
    finally:
        if process is not None and process.returncode is None:
            log.warning("ДТЕК: Chromium не вийшов сам — вбиваємо")
            with contextlib.suppress(ProcessLookupError):
                process.kill()


async def _remove_profile(profile: str):
    """Дочірні процеси Chromium можуть ще мить дописувати профіль, тож одного rmtree замало."""
    for _ in range(20):
        shutil.rmtree(profile, ignore_errors=True)
        if not os.path.exists(profile):
            return
        await asyncio.sleep(0.1)
    log.warning("ДТЕК: профіль браузера не прибрано: %s", profile)


async def _launch_browser() -> BrowserSession:
    """Headless Chromium на кілька секунд: сторінка відключень -> кукі домену, User-Agent, csrf.
    Браузер і тимчасовий профіль прибираємо у finally — навіть якщо сторінка не завантажилась."""
    if not CHROME_EXECUTABLE_PATH:
        raise DtekError("браузер не знайдено (CHROME_EXECUTABLE_PATH)")
    # З проксі: новий sessid перед кожним запуском — кукі, які збере браузер, будуть для цього ж вихідного IP,
    # а reset() нижче перестворить curl-сесію з уже новим proxy_url() і тими самими кукі.
    proxy_arg = None
    lproxy = None
    if DTEK_PROXY:
        rotate_proxy_session()
        # Chromium не вміє логін:пароль у URL проксі — тільки Basic-заголовок. Локальний місток
        # додає його, коли проксідує CONNECT до DataImpulse; curl_cffi йде напряму через проксі.
        lproxy = _LocalProxy(DTEK_PROXY)
        proxy_arg = await lproxy.start()
    profile = tempfile.mkdtemp(prefix="dtek-chrome-")
    try:
        async with asyncio.timeout(DTEK_BROWSER_TIMEOUT_SEC):  # закриття — поза лімітом: інакше він обірве прибирання
            browser = await _on_browser_loop(_start_browser(profile, proxy_arg))
            return await _on_browser_loop(_harvest(browser))
    finally:
        # вкладені finally: викликач може скасувати нас посеред закриття (asyncio.timeout у providers.py),
        # а профіль, місток і реєстр nodriver треба прибрати однаково
        try:
            await asyncio.wait_for(_on_browser_loop(_close_browser(profile)), 30)
        except Exception as e:  # pragma: no cover
            log.warning("ДТЕК: браузер не закрився чисто: %r", e)
        finally:
            try:
                if lproxy is not None:
                    await lproxy.close()
            finally:
                await _remove_profile(profile)


def nodriver():
    import nodriver as uc
    return uc


def _registry(uc) -> set:
    """nodriver кладе кожен браузер у глобальний util.__registered__instances__ і після stop() не прибирає:
    з ним у пам'яті лишаються вкладки, з'єднання й розібрана сторінка — ~10 МБ на запуск (за добу — сотні МБ)."""
    try:
        return uc.util.get_registered_instances()
    except AttributeError:
        from nodriver.core import util as nd_util
        return nd_util.get_registered_instances()


async def _plain_user_agent(tab):
    """Headless Chrome представляється «HeadlessChrome» — найявніша ознака бота. До відкриття сторінки
    підміняємо на звичайний «Chrome» тієї ж версії: і перевірка Incapsula, і curl далі — з тим самим UA."""
    try:
        from nodriver import cdp

        real = (await tab.send(cdp.browser.get_version()))[3]
        if "HeadlessChrome" in real:
            await tab.send(cdp.network.set_user_agent_override(
                user_agent=real.replace("HeadlessChrome", "Chrome"), accept_language="uk-UA,uk;q=0.9"))
    except Exception as e:  # не вийшло — працюємо з тим, що є
        log.warning("ДТЕК: User-Agent браузера не підмінено: %r", e)


async def refresh_browser_session(force: bool = False) -> BrowserSession | None:
    """Нові кукі з браузера. Одночасно — лише один браузер: решта чекає на Lock і отримує його результат.
    Не частіше DTEK_BROWSER_COOLDOWN_SEC (force — лише для ручного запуску). Не вдалось — None."""
    global _browser, _browser_last_try
    if not BROWSER_ENABLED:
        return None
    asked = time.time()
    async with _lock():
        bs = browser_session()
        if bs and bs.ts >= asked and not bs.stale:
            return bs  # поки чекали, інший виклик уже оновив
        if not force and time.time() - _browser_last_try < DTEK_BROWSER_COOLDOWN_SEC:
            return bs if bs and not bs.stale else None
        _browser_last_try = time.time()
        started = time.monotonic()
        try:
            new = await _launch_browser()
        except Exception as e:
            log.warning("ДТЕК: браузерна сесія не вдалась: %r", e)
            return None
        _browser = new
        _save_cache(new)
        await reset(keep_page=True)  # наступний запит — нова сесія curl з цими кукі
        if new.csrf:  # токен зі сторінки браузера — під його кукі; сторінку curl'ом не тягнемо
            remember_page(new.csrf, new.update)
        log.info("ДТЕК: браузерна сесія оновлена за %.1f с (%d кукі: %s)", time.monotonic() - started,
                 len(new.cookies), ", ".join(sorted(new.cookies))[:200])
        return new


# ---------- сторінка відключень: csrf під поточні кукі (сторінку ~800 КБ тягнемо не щоциклу) ----------

_page: dict | None = None  # {"ts", "csrf", "update"} — з останньої сторінки curl або браузера


def remember_page(csrf: str, update: str | None = None):
    global _page
    _page = {"ts": time.time(), "csrf": csrf, "update": update if update is not None else (_page or {}).get("update")}


def cached_page() -> dict | None:
    """Свіжий (< DTEK_COOKIE_TTL_SEC) токен під поточні кукі — AJAX можна слати без завантаження сторінки."""
    if _page and _page.get("csrf") and time.time() - _page["ts"] < DTEK_COOKIE_TTL_SEC:
        return _page
    return None


def current_csrf(default: str | None) -> str | None:
    """Кукі могли оновитись посеред циклу (браузер) — тоді й токен беремо новий."""
    return (cached_page() or {}).get("csrf") or default


async def ensure_browser_session():
    """Перед запитом: кукі немає чи вони старші за DTEK_COOKIE_TTL_SEC — оновлюємо (з урахуванням cooldown)."""
    if not BROWSER_ENABLED:
        return
    bs = browser_session()
    if bs is None or not bs.fresh():
        await refresh_browser_session()


async def reset(keep_page: bool = False):
    """Антибот — наступного разу починаємо з чистими кукі (нова сесія). Кукі нові — і csrf під них теж
    потрібен новий (keep_page — лише коли щойно взяли і кукі, і токен з браузера)."""
    global _session, _page
    if not keep_page:
        _page = None
    s, _session = _session, None
    if s is not None:
        try:
            await s.close()
        except Exception:  # pragma: no cover — закриття не важливе
            pass


def backoff_left() -> float:
    return max(0.0, _backoff_until - time.time())


def backoff(reason: str):
    """Сайт відмовив — пауза. Перша коротка: зазвичай не пощастило з одним IP. Відмовив знову менш ніж за
    DTEK_BACKOFF_SEC після минулої паузи — удвічі довша. Відмови під час паузи — ті самі запити, що були в дорозі."""
    global _backoff_until, _backoff_reason, _backoff_n, _page
    if backoff_left():
        return
    _backoff_n = _backoff_n + 1 if time.time() - _backoff_until < DTEK_BACKOFF_SEC else 1
    sec = min(DTEK_BACKOFF_FIRST_SEC * 2 ** (_backoff_n - 1), DTEK_BACKOFF_SEC)
    _backoff_until = time.time() + sec
    _backoff_reason = reason[:120]
    # пауза коротша за DTEK_COOKIE_TTL_SEC: без цього після неї пішли б з тією самою сесією, що не спрацювала
    mark_browser_stale()
    _page = None
    log.warning("ДТЕК: пауза %d с — %s", sec, _backoff_reason)


def clear_backoff():
    global _backoff_until, _backoff_reason, _backoff_n
    _backoff_until, _backoff_reason, _backoff_n = 0.0, "", 0


def is_antibot(text: str) -> bool:
    """Заглушка Incapsula — коротка сторінка з її iframe/скриптом. Справжня сторінка (~800 КБ) теж тягне
    скрипт /_Incapsula_Resource, тож сам маркер ще не антибот."""
    t = text or ""
    if "Incapsula incident" in t or "Request unsuccessful. Incapsula" in t:
        return True
    return "_Incapsula_Resource" in t and len(t) < 20_000


async def request(method: str, url: str, *, data=None, headers=None, tries: int | None = None,
                  use_backoff: bool = True, _retry: bool = True) -> Response:
    """Запит через спільну сесію. Заглушка антибота — оновлюємо кукі браузером і пробуємо ще раз;
    далі помилка / антибот -> DtekError (і пауза, якщо use_backoff)."""
    if use_backoff and backoff_left():
        raise Backoff(f"пауза ще {int(backoff_left())} с ({_backoff_reason})")
    tries = tries or (PROXY_TRIES if DTEK_PROXY else 2)
    await ensure_browser_session()
    headers = _with_ua(headers)

    def fail(err: DtekError):
        if use_backoff:
            backoff(str(err))
        raise err

    for attempt in range(tries):
        try:
            r = await session().request(method, url, data=data, headers=headers, allow_redirects=True)
        except (CurlError, asyncio.TimeoutError, OSError) as e:
            if attempt < tries - 1:
                await asyncio.sleep(2 + random.random() * 2)
                continue
            if use_backoff:  # після паузи — новим з'єднанням, навіть якщо браузер не дасть нової сесії
                await reset()
            fail(DtekError(f"мережа: {e!r}"))
        status, text = r.status_code, r.text
        if status >= 500 and attempt < tries - 1:
            await asyncio.sleep(2 + random.random() * 2)
            continue
        if status in (403, 429) or is_antibot(text):
            await reset()
            if _retry and await _refresh_after_block(url):
                bs = browser_session()
                token = current_csrf(bs and bs.csrf)
                if headers and "X-CSRF-Token" in headers and token:  # csrf прив'язаний до кукі сесії
                    headers = {**headers, "X-CSRF-Token": token}
                return await request(method, url, data=data, headers=headers, tries=tries,
                                     use_backoff=use_backoff, _retry=False)
            fail(Blocked(f"антибот / HTTP {status}"))
        if status >= 400:
            fail(DtekError(f"HTTP {status}"))
        return Response(status, text, dict(r.headers or {}))
    raise AssertionError("unreachable")


def _with_ua(headers: dict | None) -> dict | None:
    """User-Agent браузера — і в кожен запит явно (curl з impersonate інакше ставить свій)."""
    bs = browser_session()
    if not bs or bs.stale or not bs.user_agent:
        return headers
    return {**(headers or {}), "User-Agent": bs.user_agent}


async def _refresh_after_block(url: str = AJAX_URL) -> bool:
    """Замість даних прийшла заглушка: кукі протухли -> браузер (не частіше раза на 5 хв),
    він і через проксі йде — нові кукі одразу з новим «липучим» IP. Без браузера — свіжий csrf простою сторінкою."""
    if BROWSER_ENABLED:
        mark_browser_stale()
        return await refresh_browser_session() is not None
    if DTEK_PROXY:
        return url == PAGE_URL or await _renew_csrf()
    return False


async def _renew_csrf() -> bool:
    try:
        r = await request("GET", PAGE_URL, use_backoff=False, _retry=False)
    except DtekError as e:
        log.warning("ДТЕК: сторінка для нового csrf: %r", e)
        return False
    token = _csrf(r.text)
    if token:
        remember_page(token)
    return bool(token)


async def page() -> Response:
    return await request("GET", PAGE_URL)


def ajax_form(method: str, fields: list[tuple[str, str]]) -> dict[str, str]:
    """Як jQuery serializeArray: method=getHomeNum&data[0][name]=city&data[0][value]=м. Дніпро…"""
    data = {"method": method}
    for i, (name, value) in enumerate(fields):
        data[f"data[{i}][name]"] = name
        data[f"data[{i}][value]"] = value
    return data


async def ajax(form: dict, csrf: str | None, *, use_backoff: bool = True) -> dict:
    """POST /ua/ajax -> JSON. Замість JSON прийшла сторінка (антибот) -> Blocked."""
    if use_backoff and backoff_left():
        raise Backoff(f"пауза ще {int(backoff_left())} с ({_backoff_reason})")
    await ensure_browser_session()  # кукі оновлюємо до того, як обрати csrf під них
    headers = dict(AJAX_HEADERS)
    if token := current_csrf(csrf):
        headers["X-CSRF-Token"] = token
    r = await request("POST", AJAX_URL, data=form, headers=headers, use_backoff=use_backoff)
    try:
        payload = r.json()
    except ValueError:
        await reset()
        payload = None
        if await _refresh_after_block():  # нові кукі -> той самий запит ще раз, з csrf зі сторінки браузера
            bs = browser_session()
            if token := current_csrf(bs and bs.csrf):
                headers["X-CSRF-Token"] = token
            r = await request("POST", AJAX_URL, data=form, headers=headers, use_backoff=use_backoff, _retry=False)
            try:
                payload = r.json()
            except ValueError:
                await reset()
        if payload is None:
            if use_backoff:
                backoff("AJAX без JSON — схоже, антибот")
            raise Blocked("AJAX без JSON — схоже, антибот") from None
    if not isinstance(payload, dict):
        raise DtekError("AJAX: неочікувана відповідь")
    return payload
