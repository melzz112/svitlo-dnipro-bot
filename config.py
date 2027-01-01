import os
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
SOURCE = os.getenv("SOURCE", "dtek")
CITY = os.getenv("CITY", "dnipro")
DB_PATH = os.getenv("DB_PATH", "svitlo.db")
TZ = ZoneInfo("Europe/Kyiv")

API_ID = int(os.getenv("API_ID") or 0)
API_HASH = os.getenv("API_HASH", "")
def _list(name):
    return [c.strip() for c in os.getenv(name, "").split(",") if c.strip()]


CHANNELS = _list("CHANNELS")  # канали-агрегатори: пости -> сповіщення; їх коментарі -> звіти людей
CHATS = _list("CHATS")  # додаткові чати, де пишуть люди
ADMIN_IDS = [int(x) for x in _list("ADMIN_IDS") if x.lstrip("-").isdigit()]  # Telegram ID тих, кому доступна /stats
# Жива картка відключення (card.py): admin — лише ADMIN_IDS (обкатка), all — усім, off — вимкнено
CARD_MODE = (os.getenv("CARD_MODE") or "admin").strip().lower()
DISTRICT_ENABLED = (os.getenv("DISTRICT_ENABLED") or "true").strip().lower() in ("1", "true", "yes")  # «гасне твій район» (district.py)
NEWYEAR_ENABLED = (os.getenv("NEWYEAR_ENABLED") or "true").strip().lower() in ("1", "true", "yes")  # привітання й передбачення (newyear.py)
GAMES_URL = os.getenv("GAMES_URL", "").strip()  # https-адреса ігор (games/); порожньо — кнопок ігор немає
# Банка monobank: кнопка «☕ Підтримати розробника» внизу налаштувань і зрідка під спокійними пушами
# (notifier.donate_due); DONATE_URL= (порожньо) — кнопки немає
DONATE_URL = os.getenv("DONATE_URL", "https://send.monobank.ua/jar/62bmDKWwHc").strip()
CROWD_MIN = int(os.getenv("CROWD_MIN") or 3)
# Аварії / «дали» / оголошення з Telegram-каналів (CHANNELS). Вимкнено: аварії по групі беремо лише з сайту ДТЕК.
# Графіки з постів каналів (запасне джерело) і повідомлення людей у чатах працюють і без цього.
CHANNEL_ALERTS = os.getenv("CHANNEL_ALERTS", "false").strip().lower() in ("1", "true", "yes", "on")
QUIET_FROM = int(os.getenv("QUIET_FROM") or 23)  # тихі години (київський час), якщо людина їх увімкнула
QUIET_TO = int(os.getenv("QUIET_TO") or 7)
EVENING_HOUR = int(os.getenv("EVENING_HOUR") or 20)  # «завтра двома словами»: з цієї години, щойно є графік на завтра
DIGEST_HOUR = int(os.getenv("DIGEST_HOUR") or 7)  # ранкове зведення  # скільки різних людей за 15 хв = «люди пишуть, що дали»

from groups import DEFAULT as GROUPS  # noqa: E402 — типові 1.1 … 6.2; реальні черги (до 18.1+) — groups.known()

# Сайт ДТЕК, «Перевірити адресу». Повний довідник вулиць і будинків збирає scripts/seed_streets.py (з ПК з
# українським IP) у таблиці dtek_streets / dtek_houses; на сервері сайт смикаємо бережно:
# - лише вулиці, де є підписники (адреси людей, будинки без черги, адреси «⏳ чекає на сайт»);
# - раз на DTEK_POLL_INTERVAL_SEC (5 хв; більше — то під час аварій DTEK_POLL_FAST_SEC), з паузою DTEK_POLL_PAUSE_MIN…MAX с між запитами;
# - помилка чи антибот -> пауза (жодного запиту до сайту): перша DTEK_BACKOFF_FIRST_SEC, відмовляє поспіль — удвічі
#   довша, до DTEK_BACKOFF_SEC.
DTEK_STREETS = _list("DTEK_STREETS")  # додаткові контрольні вулиці (за замовчуванням — жодної)
DTEK_POLL_INTERVAL_SEC = int(os.getenv("DTEK_POLL_INTERVAL_SEC") or 300)  # 30 вулиць за захід: 110 вулиць — коло за ~20 хв
# екстрені в місті, у когось із підписників зараз нема світла чи аварія по його черзі — раз на 5 хв
DTEK_POLL_FAST_SEC = int(os.getenv("DTEK_POLL_FAST_SEC") or 300)
if os.getenv("DTEK_PROBE_SEC", "").strip() == "0":  # стара змінна: лише «0 — вимкнути»; 900 з неї вже не діє
    DTEK_POLL_INTERVAL_SEC = 0
DTEK_POLL_PAUSE_MIN = float(os.getenv("DTEK_POLL_PAUSE_MIN") or 3)
DTEK_POLL_PAUSE_MAX = float(os.getenv("DTEK_POLL_PAUSE_MAX") or 5)
DTEK_BACKOFF_FIRST_SEC = int(os.getenv("DTEK_BACKOFF_FIRST_SEC") or 300)  # не менше за DTEK_BROWSER_COOLDOWN_SEC
DTEK_BACKOFF_SEC = int(os.getenv("DTEK_BACKOFF_SEC") or 1800)
# HTTP / SOCKS5-проксі для сайту ДТЕК (http://user:pass@host:port), якщо IP сервера заблоковано. Порожньо — напряму.
# «Липучість» (той самий IP ~30 хв) додається в юзернейм автоматично (sessid у DataImpulse); браузер запускається
# через той самий проксі, щоб кукі Incapsula парилися з вихідним IP. Обхід міста типово вимкнений (платний трафік).
DTEK_PROXY = os.getenv("DTEK_PROXY", "").strip()
DTEK_PROXY_SESS_TTL_MIN = int(os.getenv("DTEK_PROXY_SESS_TTL_MIN") or 30)  # DataImpulse: sessttl 1–120 хв
# Обхід усіх вулиць міста (sweep.py): «Зараз» бачить усі адреси групи, а не лише вулиці підписників.
# Одна вулиця раз на DTEK_SWEEP_PAUSE_SEC (≈2450 вулиць -> ~9 год на коло; частіше не треба — сайт закривається
# антиботом); вулиці, де зараз немає світла, — повторно раз на DTEK_SWEEP_HOT_SEC (вони теж займають кроки обходу).
# Стан будинку вважаємо відомим DTEK_SWEEP_FRESH_SEC — має бути довше за коло, інакше групи рахуються не по всіх адресах.
DTEK_SWEEP_ENABLED = (os.getenv("DTEK_SWEEP_ENABLED") or ("false" if DTEK_PROXY else "true")).strip().lower() in ("1", "true", "yes", "on")
DTEK_SWEEP_PAUSE_SEC = float(os.getenv("DTEK_SWEEP_PAUSE_SEC") or 10)
DTEK_SWEEP_HOT_SEC = int(os.getenv("DTEK_SWEEP_HOT_SEC") or 1800)
DTEK_SWEEP_FRESH_SEC = int(os.getenv("DTEK_SWEEP_FRESH_SEC") or 12 * 3600)

# Браузерна сесія для сайту ДТЕК: AJAX (getStreets / getHomeNum) хоче кукі після JS-перевірки Incapsula.
# Chromium (nodriver, headless) запускається на кілька секунд лише по кукі й User-Agent і одразу закривається.
DTEK_BROWSER_SESSION_ENABLED = os.getenv("DTEK_BROWSER_SESSION_ENABLED", "true").strip().lower() in ("1", "true", "yes", "on")
DTEK_COOKIE_TTL_SEC = int(os.getenv("DTEK_COOKIE_TTL_SEC") or 1200)  # кукі старші за 20 хв — оновлюємо
DTEK_BROWSER_COOLDOWN_SEC = int(os.getenv("DTEK_BROWSER_COOLDOWN_SEC") or 300)  # браузер — не частіше раза на 5 хв
DTEK_BROWSER_TIMEOUT_SEC = int(os.getenv("DTEK_BROWSER_TIMEOUT_SEC") or 60)  # жорсткий ліміт на весь запуск


def _find_chrome() -> str | None:
    """Docker: /usr/bin/chromium; локально — Chromium/Chrome з PATH або стандартних місць Windows/Linux/macOS."""
    import shutil

    for name in ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable", "chrome"):
        if path := shutil.which(name):
            return path
    candidates = [
        "/usr/bin/chromium", "/usr/bin/chromium-browser", "/usr/bin/google-chrome", "/snap/bin/chromium",
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    ] + [os.path.join(base, "Google", "Chrome", "Application", "chrome.exe")
         for base in filter(None, (os.getenv("PROGRAMFILES"), os.getenv("PROGRAMFILES(X86)"), os.getenv("LOCALAPPDATA")))]
    return next((p for p in candidates if os.path.isfile(p)), None)


CHROME_EXECUTABLE_PATH = os.getenv("CHROME_EXECUTABLE_PATH", "").strip() or _find_chrome()
# кукі й User-Agent з браузера переживають перезапуск бота (поруч із БД)
DTEK_COOKIE_CACHE = os.getenv("DTEK_COOKIE_CACHE", "").strip() or os.path.join(
    os.path.dirname(os.path.abspath(DB_PATH)), "dtek_cookies.json")

# Райони/масиви Дніпра для розпізнавання в чатах (укр + рос + сленг з чатів).
# Ключі — regex, що шукаються з початку слова. Спершу масиви (точніше), потім райони.
DISTRICTS = {
    "Перемога": [r"перемог", r"перемоз", r"победа", r"побед"],
    "Тополя": [r"топол"],
    "Лівобережний": [r"лівобереж", r"левобереж", r"лб-?\d", r"лб(?!\w)"],
    "Сокіл": [r"сокіл", r"сокол"],
    "Фрунзенський": [r"фрунзен", r"фрз(?!\w)"],
    "Березинка": [r"березинк"],
    "Клочко": [r"клочк"],
    "Сонячний": [r"сонячн", r"солнечн"],
    "Парус": [r"парус"],
    "Північний": [r"північн", r"северн"],
    "Червоний Камінь": [r"червон\w* камін", r"красн\w* кам"],
    "Ігрень": [r"ігрен", r"игрен"],
    "Придніпровськ": [r"придніпровськ", r"приднепровск", r"придник"],
    "Самарівка": [r"самарівк", r"самаровк"],
    "Мандриківка": [r"мандриків", r"мандрыков"],
    "Ломівка": [r"ломівк", r"ломовк"],
    "Кайдаки": [r"кайдак"],
    "Діївка": [r"діївк", r"диевк"],
    "Сухачівка": [r"сухачів", r"сухачев"],
    "Шляхівка": [r"шляхівк", r"шляховк"],
    "Краснопілля": [r"краснопіл", r"краснопол"],
    "Центр": [r"центр"],
    "Соборний": [r"соборн", r"нагорк", r"нагірн"],
    "Шевченківський": [r"шевченківськ", r"шевченковск", r"кодак"],
    "Чечелівський": [r"чечелів", r"чечелов"],
    "Новокодацький": [r"новокодац"],
    "АНД": [r"амур", r"анд(?!\w)", r"нижньодніпров", r"нижнеднепров"],
    "Індустріальний": [r"індустріальн", r"индустриальн", r"комунар", r"коммунар"],
    "Самарський": [r"самарськ\w* район", r"самарск\w* район"],
}

# --- Світлобот: датчики світла (кожна точка — чийсь будинок) -> фактичний стан групи ---
SVITLOBOT_ENABLED: bool = os.getenv("SVITLOBOT_ENABLED", "true").strip().lower() in ("1", "true", "yes", "on")
SVITLOBOT_SITEKEY: str = os.getenv("SVITLOBOT_SITEKEY", "0x4AAAAAAGXOB1dcp2HAazro").strip()
SVITLOBOT_TOKEN_SERVICE_URL: str = os.getenv(
    "SVITLOBOT_TOKEN_SERVICE_URL", ""
).strip()
SVITLOBOT_TOKEN_URL = os.getenv("SVITLOBOT_TOKEN_URL", "https://api.svitlobot.in.ua/website/getMapToken")
SVITLOBOT_CHANNELS_URL = os.getenv("SVITLOBOT_CHANNELS_URL", "https://api.svitlobot.in.ua/website/getChannelsForMap")
# штатний опит раз на 10 хв (старе SVITLOBOT_POLL_INTERVAL більше не читаємо — там лишались 120 с)
SVITLOBOT_POLL_INTERVAL = int(os.getenv("SVITLOBOT_POLL_INTERVAL_SEC") or 600)
# 403 / 429 від джерела — пауза на годину (довший Retry-After теж поважаємо)
SVITLOBOT_BACKOFF_SEC = int(os.getenv("SVITLOBOT_BACKOFF_SEC") or 3600)
# Релей / дзеркало (напр. Google Apps Script): один GET, у відповіді — той самий список точок, що й
# getChannelsForMap; редиректи (302) слідуємо. Порожньо — ходимо напряму токен -> точки.
SVITLOBOT_API_URL = os.getenv("SVITLOBOT_API_URL", "").strip()
SVITLOBOT_FORCE_IPV6 = os.getenv("SVITLOBOT_FORCE_IPV6", "false").strip().lower() in ("1", "true", "yes", "on")
# HTTP / SOCKS5-проксі для запитів до Світлобота (http://user:pass@host:port, socks5://…). Порожньо — напряму
SVITLOBOT_PROXY = os.getenv("SVITLOBOT_PROXY", "").strip()
# регіон у підписі групи точки: «Дніпро (ДТЕК) — група 5.1». «Група 1.1» без регіону — інші області
SVITLOBOT_REGION = os.getenv("SVITLOBOT_REGION", "Дніпро")
# лише точки цього міста (слово в адресі до «->»: «Дніпро -> Калинова 82»)
SVITLOBOT_CITY_FILTER = os.getenv("SVITLOBOT_CITY_FILTER", "Дніпро")
SVITLOBOT_MIN_SENSORS = int(os.getenv("SVITLOBOT_MIN_SENSORS") or 2)
SVITLOBOT_ON_THRESHOLD = float(os.getenv("SVITLOBOT_ON_THRESHOLD") or 0.65)
SVITLOBOT_OFF_THRESHOLD = float(os.getenv("SVITLOBOT_OFF_THRESHOLD") or 0.35)

# --- Датчики-близнюки (twins.py): будинок без датчика ↔ сусідній датчик Світлобота, що гасне разом з ним ---
def _i(name: str, default: int) -> int:
    return int(os.getenv(name) or default)


TWIN_NEAR_M = _i("TWIN_NEAR_M", 1500)  # «поруч» — ближче за стільки метрів (реальний близнюк власника — 1.25 км) (без координат — та сама вулиця)
TWIN_CONFIRM_AGREE = _i("TWIN_CONFIRM_AGREE", 3)  # стільки різних подій збіглося -> зв'язок підтверджено
TWIN_CONFIRM_RATIO = float(os.getenv("TWIN_CONFIRM_RATIO") or 0.8)
TWIN_BREAK_RATIO = float(os.getenv("TWIN_BREAK_RATIO") or 0.6)
TWIN_BREAK_STREAK = _i("TWIN_BREAK_STREAK", 2)  # стільки розбіжностей поспіль -> зв'язок зламано
TWIN_POLLS_PER_DAY = _i("TWIN_POLLS_PER_DAY", 2)  # опитувань на людину за добу
TWIN_POLL_MAX_HOUSES = _i("TWIN_POLL_MAX_HOUSES", 20)  # будинків на одну подію датчика
TWIN_POLL_PER_HOUSE = _i("TWIN_POLL_PER_HOUSE", 2)  # мешканців одного будинку на одну подію
TWIN_EVENT_MAX_AGE_SEC = _i("TWIN_EVENT_MAX_AGE_SEC", 900)  # старіші зміни датчика (рестарт, бекфіл) — без пушів
TWIN_SETTLE_SEC = _i("TWIN_SETTLE_SEC", 60)  # стан датчика має протриматися стільки, щоб не реагувати на «блимання»
TWIN_VOTE_WINDOW_SEC = _i("TWIN_VOTE_WINDOW_SEC", 1800)  # відповідь на опитування приймаємо стільки після події
TWIN_MATCH_WINDOW_SEC = _i("TWIN_MATCH_WINDOW_SEC", 5400)  # початок за ДТЕК і за датчиком ±90 хв — те саме відключення
TWIN_WAIT_SENSOR_MAX_SEC = _i("TWIN_WAIT_SENSOR_MAX_SEC", 10800)  # ДТЕК каже «дали», датчик ні — чекаємо не довше
TWIN_HISTORY_DAYS = _i("TWIN_HISTORY_DAYS", 90)
TWIN_PICK_MAX = _i("TWIN_PICK_MAX", 8)  # датчиків у ручному виборі
