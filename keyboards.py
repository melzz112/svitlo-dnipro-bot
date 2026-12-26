from aiogram.filters.callback_data import CallbackData
from aiogram.types import CopyTextButton, KeyboardButton, ReplyKeyboardMarkup, WebAppInfo
from aiogram.utils.keyboard import InlineKeyboardBuilder

import groups as G


def _games(b: InlineKeyboardBuilder, text: str, room: str = "") -> bool:
    """Кнопка мінізастосунку з іграми (games/); GAMES_URL порожній — кнопки немає."""
    from config import GAMES_URL

    if GAMES_URL:
        b.button(text=text, web_app=WebAppInfo(url=GAMES_URL.rstrip("/") + "/" + (f"?room={room}" if room else "")))
    return bool(GAMES_URL)


def _donate(b: InlineKeyboardBuilder) -> bool:
    """Посилання на банку; DONATE_URL порожній — кнопки немає."""
    from config import DONATE_URL

    if DONATE_URL:
        b.button(text="☕ Підтримати розробника", url=DONATE_URL)
    return bool(DONATE_URL)


def game_invite_kb(room: str):
    b = InlineKeyboardBuilder()
    _games(b, "🃏 Сісти за стіл", room)
    return b.as_markup()


class Nav(CallbackData, prefix="nav"):
    to: str  # menu | now | sched | chats | report | settings | groups | addr | addr_del | support | outages | fortune
    arg: str = ""


class SetGroup(CallbackData, prefix="grp"):
    code: str


class SetProvider(CallbackData, prefix="prv"):
    code: str  # dtek | cek


class Report(CallbackData, prefix="rep"):
    status: str  # on | off


class Stairs(CallbackData, prefix="str"):
    """Діагностика «чому нема світла»: чи є світло в під'їзді / у сусідів."""
    v: str  # yes | no


class StreetPick(CallbackData, prefix="st"):
    i: int  # номер варіанта (назви — у стані FSM, у кнопку довга назва не влазить)


def street_pick_kb(options: list[str]):
    b = InlineKeyboardBuilder()
    for i, name in enumerate(options):
        b.button(text=name[:60], callback_data=StreetPick(i=i))
    b.adjust(1)
    return b.as_markup()


class HousePick(CallbackData, prefix="hs"):
    i: int  # номер будинку в переліку зі стану FSM; -1 — «мого будинку немає»


class HousePage(CallbackData, prefix="hpg"):
    p: int


HOUSES_PER_PAGE = 40
NO_HOUSE_BTN = "🤷 Мого будинку тут немає"


def house_pick_kb(nums: list[str], page: int = 0, per: int = HOUSES_PER_PAGE):
    """Будинки вулиці кнопками по 5 у ряд, сторінками по per (у Telegram до 100 кнопок на повідомлення)."""
    pages = max(1, -(-len(nums) // per))
    page = min(max(page, 0), pages - 1)
    chunk = range(page * per, min(len(nums), (page + 1) * per))
    b = InlineKeyboardBuilder()
    for i in chunk:
        b.button(text=nums[i][:16], callback_data=HousePick(i=i))
    nav = 0
    if pages > 1:
        if page > 0:
            b.button(text="◀️", callback_data=HousePage(p=page - 1))
            nav += 1
        b.button(text=f"{page + 1}/{pages}", callback_data=HousePage(p=page))
        nav += 1
        if page < pages - 1:
            b.button(text="▶️", callback_data=HousePage(p=page + 1))
            nav += 1
    b.button(text=NO_HOUSE_BTN, callback_data=HousePick(i=-1))
    b.adjust(*([5] * -(-len(chunk) // 5)), *([nav] if nav else []), 1)
    return b.as_markup()


HOUSE_KB_MAX = 150  # більше кнопок Telegram може не показати; решту людина напише номером
HOUSE_ROW_WIDTH = 25  # «ширина» ряду в символах: 5 коротких номерів або 2 довгих («108/к.10»)


def house_reply_kb(nums: list[str]) -> ReplyKeyboardMarkup:
    """Будинки — звичайною клавіатурою під полем вводу: номер видно повністю (ряд ширшає під довгі номери),
    список гортається, натискання надсилає номер як текст. Унизу — «мого будинку немає» і «скасувати»."""
    rows: list[list[KeyboardButton]] = []
    row: list[KeyboardButton] = []
    width = 0
    for n in nums[:HOUSE_KB_MAX]:
        w = max(len(n), 3) + 2
        if row and (len(row) >= 5 or width + w > HOUSE_ROW_WIDTH):
            rows.append(row)
            row, width = [], 0
        row.append(KeyboardButton(text=n))
        width += w
    if row:
        rows.append(row)
    rows += [[KeyboardButton(text=NO_HOUSE_BTN)], [KeyboardButton(text=CANCEL_BTN)]]
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True, one_time_keyboard=False,
                               input_field_placeholder="обери будинок або напиши номер: 14А")


class Toggle(CallbackData, prefix="tgl"):
    what: str  # quiet | digest | push_on | evening_off | news_off | m_<вид сповіщення> (sched, warn, evening, group, house, news, off, on)


class TwinVote(CallbackData, prefix="tw"):
    """Відповідь про світло на подію датчика-близнюка. ev — подія з «@» замість «:» (двокрапка — роздільник)."""
    ev: str
    v: str  # off — теж нема, on — у мене є, away — не вдома; під пушем: has — у мене є світло, none — ще нема


class Place(CallbackData, prefix="plc"):
    """Кілька адрес: a — now | sched | report | chats (той самий екран для іншої адреси) або дія в «📍 Мої адреси» (places.py)."""
    a: str
    p: int = 0  # 0 — перша адреса, інакше places.id
    v: str = ""


def pnum(pid: int) -> int:
    """id адреси (людина або -places.id) -> число для кнопки."""
    return max(-pid, 0)


def with_place(a: str, pid: int) -> str:
    """Дія кнопки картки разом з адресою: «on» — перша, «on~12» — додаткова (старі кнопки без адреси теж працюють)."""
    return f"{a}~{-pid}" if pid < 0 else a


def split_place(a: str, uid: int) -> tuple[str, int]:
    a, _, n = a.partition("~")
    return a, -int(n) if n.isdigit() else uid


def _tabs(b: InlineKeyboardBuilder, places: list[dict], cur: int, a: str, dark: set[int] = frozenset()) -> list[int]:
    """Перемикач адрес угорі екрана -> розкладка рядів. Одна адреса — перемикача немає."""
    from db import label

    if len(places) < 2:
        return []
    for u in places:
        name = label(u)[:24] + (" 🕯" if u["id"] in dark else "")
        b.button(text=f"• {name} •" if u["id"] == cur else name, callback_data=Place(a=a, p=pnum(u["id"])))
    per = 2 if len(places) in (2, 4) else 3
    return [min(per, len(places) - i) for i in range(0, len(places), per)]


def twin_poll_kb(event: str):
    b = InlineKeyboardBuilder()
    ev = event.replace(":", "@")
    b.button(text="🕯 Теж нема", callback_data=TwinVote(ev=ev, v="off"))
    b.button(text="💡 У мене є", callback_data=TwinVote(ev=ev, v="on"))
    b.button(text="🚶 Я не вдома", callback_data=TwinVote(ev=ev, v="away"))
    b.adjust(2, 1)
    return b.as_markup()


def twin_push_kb(event: str, status: str):
    b = InlineKeyboardBuilder()
    ev = event.replace(":", "@")
    if status == "off":
        b.button(text="💡 У мене є світло", callback_data=TwinVote(ev=ev, v="has"))
    else:
        b.button(text="🕯 У мене ще нема", callback_data=TwinVote(ev=ev, v="none"))
        b.button(text="⚡ Зараз", callback_data=Nav(to="now", arg="new"))  # новим повідомленням, пуш лишається
        b.adjust(1)
    return b.as_markup()


class TwinPick(CallbackData, prefix="twp"):
    ch: str  # "" — прибрати ручного близнюка


def _dist(m: int | None) -> str:
    if m is None:
        return ""
    return f" · {m} м" if m < 1000 else f" · {m / 1000:.1f} км"


class TwinPage(CallbackData, prefix="twpg"):
    page: int


def twin_pick_kb(items: list[tuple[str, str, int | None]], current: str | None, page: int = 0, more: bool = False):
    b = InlineKeyboardBuilder()
    for ch, name, dist in items:
        b.button(text=f"{'✅ ' if ch == current else ''}{name}{_dist(dist)}"[:60], callback_data=TwinPick(ch=ch))
    if more:
        b.button(text="Ще датчики ➡️", callback_data=TwinPage(page=page + 1))
    if page:
        b.button(text="⬅️ Ближчі", callback_data=TwinPage(page=0))
    if current:
        b.button(text="🗑 Прибрати близнюка", callback_data=TwinPick(ch=""))
    b.button(text="⬅️ Налаштування", callback_data=Nav(to="settings"))
    b.adjust(1)
    return b.as_markup()


class Notify(CallbackData, prefix="ntf"):
    value: int  # 0 = вимк/увімк, інакше хвилини


def _back(b: InlineKeyboardBuilder):
    b.button(text="⬅️ Меню", callback_data=Nav(to="menu"))


def main_menu(pid: int | None = None, gift: bool = False, games: bool = False, donate: bool = False):
    """pid — меню під пушем про конкретну адресу людини, у якої їх кілька: «Зараз» і «Графік» — саме її.
    gift — новорічне передбачення (newyear.py): лише на екрані меню, не під пушами про відключення.
    games — «🎲 Ігри», теж лише на екрані меню. donate — банка, лише зрідка під ранковим зведенням."""
    b = InlineKeyboardBuilder()
    if gift:
        b.button(text="🔮 Моє передбачення", callback_data=Nav(to="fortune"))
    b.button(text="⚡ Зараз", callback_data=Nav(to="now") if pid is None else Place(a="now", p=pnum(pid)))
    b.button(text="📅 Графік", callback_data=Nav(to="sched", arg="today") if pid is None else Place(a="sched", p=pnum(pid)))
    b.button(text="💬 Що пишуть у чатах", callback_data=Nav(to="chats"))
    b.button(text="🙋 У мене є / нема світла", callback_data=Nav(to="report"))
    b.button(text="⚙️ Налаштування", callback_data=Nav(to="settings"))
    b.button(text="🆘 Підтримка", callback_data=Nav(to="support"))
    games = games and _games(b, "🎲 Ігри")
    donate = donate and _donate(b)
    b.adjust(*([1] if gift else []), 2, 1, 1, 2, *([1] if games else []), *([1] if donate else []))
    return b.as_markup()


def groups_kb(current: str | None, provider: str = "dtek", groups: list[str] | None = None, back: bool | None = None):
    """Кнопки черг будуються з даних (groups.known(): 1.1 … 18.1+), по 4 в ряд; поточна — завжди є."""
    codes = G.sort(list(groups or G.known()) + ([current] if current and G.is_group(current) else []))
    b = InlineKeyboardBuilder()
    for code, name in (("dtek", "ДТЕК"), ("cek", "ЦЕК")):
        b.button(text=f"✅ {name}" if code == provider else name, callback_data=SetProvider(code=code))
    for g in codes:
        # ЦЕК — разом з номером: екран «твій будинок обслуговує ЦЕК» показує ці кнопки людині, в якої в базі ще ДТЕК
        b.button(text=f"✅ {g}" if g == current else g, callback_data=SetGroup(code=f"cek-{g}" if provider == "cek" else g))
    b.button(text="📍 Не знаю групу — визначити за адресою", callback_data=Nav(to="addr"))
    back = bool(current) if back is None else back
    if back:
        _back(b)
    b.adjust(2, *[4] * ((len(codes) + 3) // 4), 1, *([1] if back else []))
    return b.as_markup()


def location_kb(new: bool = False):
    """Звичайна (не inline) клавіатура: лише вона вміє попросити геопозицію. new — людина щойно прийшла:
    скасовувати нічого, натомість можна обрати групу без адреси."""
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text=LOCATION_BTN, request_location=True)],
                  [KeyboardButton(text=GROUP_BTN if new else CANCEL_BTN)]],
        resize_keyboard=True, one_time_keyboard=True, input_field_placeholder="напиши вулицю або адресу: Яворницького 3",
    )


LOCATION_BTN = "📍 Надіслати геопозицію"
CANCEL_BTN = "❌ Скасувати"
GROUP_BTN = "🔢 Без адреси, оберу групу"


class GeoPick(CallbackData, prefix="geo"):
    i: int  # номер будинку поруч (перелік — у стані FSM); -1 — інший будинок на цій вулиці, -2 — напишу адресу


def geo_kb(near: list[tuple[str, str, int | None]]):
    """Після геопозиції: найближчий будинок — «так, це він», далі сусідні з відстанню."""
    b = InlineKeyboardBuilder()
    street, num, _ = near[0]
    b.button(text=f"✅ Так, {street}, {num}"[:60], callback_data=GeoPick(i=0))
    for i, (st, n, m) in enumerate(near[1:], 1):
        b.button(text=f"{f'{st}, {n}'[:48]}{_dist(m)}", callback_data=GeoPick(i=i))
    b.button(text=f"🏘 Інший будинок: {street}"[:60], callback_data=GeoPick(i=-1))
    b.button(text="✍️ Напишу адресу", callback_data=GeoPick(i=-2))
    b.adjust(1)
    return b.as_markup()


def sched_kb(day: str, places: list[dict] = (), cur: int = 0):
    b = InlineKeyboardBuilder()
    rows = _tabs(b, places, cur, "sched")
    b.button(text="• Сьогодні •" if day == "today" else "Сьогодні", callback_data=Nav(to="sched", arg="today"))
    b.button(text="• Завтра •" if day == "tomorrow" else "Завтра", callback_data=Nav(to="sched", arg="tomorrow"))
    b.button(text="🔄 Оновити", callback_data=Nav(to="sched", arg=day + "-r"))
    _back(b)
    b.adjust(*rows, 2, 2)
    return b.as_markup()


def now_kb(outages: int | list[tuple[str, int]] = 0, admin: bool = False, ask_dark: bool = False,
           places: list[dict] = (), cur: int = 0, dark: set[int] = frozenset()):
    """outages — скільки адрес групи зараз без світла: тоді кнопка зі списком вулиць і будинків.
    Список [(група, к-сть)] — будинок з кількома чергами: кнопка на кожну групу, де є адреси без світла."""
    multi = isinstance(outages, list)
    shown = [(g, n) for g, n in (outages if multi else [("", outages)]) if n]
    b = InlineKeyboardBuilder()
    tabs = _tabs(b, places, cur, "now", dark)
    b.button(text="🔄 Оновити", callback_data=Nav(to="now"))
    b.button(text="📅 Графік", callback_data=Nav(to="sched", arg="today"))
    for i, (g, n) in enumerate(shown):
        if not multi:
            text = f"🏠 Які адреси без світла ({n})"
        else:
            text = f"🏠 Без світла: {g} ({n})" if i == 0 else f"🏠 {g} ({n})"
        b.button(text=text, callback_data=Nav(to="outages", arg=g))
    if ask_dark:
        b.button(text="🕯 А в мене нема — чому?", callback_data=Report(status="off"))
    if admin:
        b.button(text="🚦 Світлофор групи", callback_data=Nav(to="svitlofor"))
    _back(b)
    b.adjust(*tabs, 2, *([len(shown)] if shown else []), *([1] if ask_dark else []), *([1] if admin else []), 1)
    return b.as_markup()


def simple_kb(refresh_to: str, places: list[dict] = (), cur: int = 0):
    b = InlineKeyboardBuilder()
    tabs = _tabs(b, places, cur, refresh_to)
    b.button(text="🔄 Оновити", callback_data=Nav(to=refresh_to))
    _back(b)
    if tabs:
        b.adjust(*tabs, 2)
    return b.as_markup()


def report_kb(places: list[dict] = (), cur: int = 0):
    b = InlineKeyboardBuilder()
    tabs = _tabs(b, places, cur, "report")
    b.button(text="💡 Є світло", callback_data=Report(status="on"))
    b.button(text="🕯 Нема світла", callback_data=Report(status="off"))
    _back(b)
    b.adjust(*tabs, 2, 1)
    return b.as_markup()


def diag_kb(ask: bool):
    """Під поясненням «чому нема світла»; ask — причини не видно, питаємо про під'їзд."""
    b = InlineKeyboardBuilder()
    if ask:
        b.button(text="💡 Так, у них є", callback_data=Stairs(v="yes"))
        b.button(text="🕯 Ні, теж нема", callback_data=Stairs(v="no"))
    b.button(text="🔄 Перевірити ще раз", callback_data=Report(status="off"))
    b.button(text="💡 Уже дали", callback_data=Report(status="on"))
    _back(b)
    b.adjust(*([2] if ask else []), 2, 1)
    return b.as_markup()


class CardBtn(CallbackData, prefix="crd"):
    a: str  # on | more | yes | no | still; додаткова адреса — «on~12» (with_place)


def _now_new(pid: int) -> Nav:
    """«⚡ Зараз» під пушем: нове повідомлення про адресу цього пуша."""
    return Nav(to="now", arg=with_place("new", pid))


def card_kb(fresh: bool, more: bool, ask: bool, claim: str, url: str | None, name: str, pid: int = 0):
    """Під живою карткою. fresh — щойно відкрита не самою людиною: «у мене є», а не «уже дали». pid — чия адреса."""
    b, rows = InlineKeyboardBuilder(), []

    def act(a):
        return CardBtn(a=with_place(a, pid))

    if ask:
        b.button(text="💡 Так, у них є", callback_data=act("yes"))
        b.button(text="🕯 Ні, теж нема", callback_data=act("no"))
        rows.append(2)
    if claim:
        b.button(text="📋 Скопіювати текст заявки", copy_text=CopyTextButton(text=claim))
        b.button(text=f"🌐 Сайт {name}", url=url)
        rows += [1, 1]
    b.button(text="💡 У мене є світло" if fresh else "💡 Уже дали", callback_data=act("on"))
    b.button(text="Згорнути" if more else "Чому нема світла?", callback_data=act("more"))
    rows.append(2 if more else 1)
    if more:
        b.button(text="⚡ Зараз", callback_data=_now_new(pid))
    _games(b, "🎲 Пограти, поки темно")
    b.adjust(*rows, 1)
    return b.as_markup()


def card_on_kb(pid: int = 0):
    b = InlineKeyboardBuilder()
    b.button(text="🕯 У мене ще нема", callback_data=CardBtn(a=with_place("still", pid)))
    b.button(text="⚡ Зараз", callback_data=_now_new(pid))
    b.adjust(1)
    return b.as_markup()


def claim_kb(text: str, url: str, name: str):
    b = InlineKeyboardBuilder()
    b.button(text="📋 Скопіювати текст заявки", copy_text=CopyTextButton(text=text))
    b.button(text=f"🌐 Сайт {name}", url=url)
    b.button(text="🔄 Перевірити ще раз", callback_data=Report(status="off"))
    _back(b)
    b.adjust(1)
    return b.as_markup()


# (код, текст кнопки) — вид сповіщення, який людина може вимкнути (users.mute)
NOTIF_TOPICS = [
    ("house", "🏠 Мій будинок (сайт ДТЕК)"),
    ("group", "👥 Аварії, датчики й чати по групі"),
    ("sched", "📅 Графік з'явився / змінився"),
    ("warn", "⏰ Нагадування перед відключенням"),
    ("evening", "🌙 Завтра двома словами (ввечері)"),
    ("poll", "❓ Опитування для навчання бота"),
    ("news", "📣 Новини й оголошення"),
]
NOTIF_DIRS = [("off", "🕯 Коли вимикають"), ("on", "💡 Коли дають світло")]


def notif_kb(user: dict):
    mute = set(filter(None, (user.get("mute") or "").split(",")))
    b = InlineKeyboardBuilder()
    for code, label in NOTIF_TOPICS:
        if code in ("house", "poll") and not (user.get("street") and user.get("house")):
            continue  # без адреси пушів по будинку й опитувань немає
        b.button(text=f"{'🔕' if code in mute else '✅'} {label}", callback_data=Toggle(what=f"m_{code}"))
    for code, label in NOTIF_DIRS:
        b.button(text=f"{'🔕' if code in mute else '✅'} {label}", callback_data=Toggle(what=f"m_{code}"))
    b.button(text="⬅️ Налаштування", callback_data=Nav(to="settings"))
    b.adjust(1)
    return b.as_markup()


def evening_kb(donate: bool = False):
    b = InlineKeyboardBuilder()
    b.button(text="📅 Графік на завтра", callback_data=Nav(to="sched", arg="tomorrow"))
    b.button(text="🔕 Не надсилати вечорами", callback_data=Toggle(what="evening_off"))
    if donate:
        _donate(b)
    b.adjust(1)
    return b.as_markup()


def push_on_kb():
    b = InlineKeyboardBuilder()
    b.button(text="🔔 Увімкнути сповіщення", callback_data=Toggle(what="push_on"))
    return b.as_markup()


def _settings_end(b: InlineKeyboardBuilder, rows: list[int]):
    """Низ налаштувань: тихе посилання на банку і «⬅️ Меню»."""
    if _donate(b):
        rows = rows + [1]
    _back(b)
    b.adjust(*rows, 1)
    return b.as_markup()


def settings_kb(user: dict, places: int = 1):
    """places — скільки адрес у людини: кілька — група, адреса й близнюк кожної живуть у «📍 Мої адреси»."""
    b = InlineKeyboardBuilder()
    prov = "ЦЕК" if user.get("provider") == "cek" else "ДТЕК"
    grp = user["grp"] or ("без черги" if user.get("street") and user.get("house") else "—")
    if places > 1:
        b.button(text=f"📍 Мої адреси ({places})", callback_data=Place(a="list"))
    else:
        b.button(text=f"🔢 {prov} · група {grp}", callback_data=Nav(to="groups"))
    b.button(
        text="🔔 Сповіщення: увімк" if user["notify_on"] and not user.get("blocked") else "🔕 Сповіщення: вимк",
        callback_data=Notify(value=0),
    )
    for m in (5, 15, 30, 60):
        mark = "✅ " if user["notify_min"] == m else ""
        b.button(text=f"{mark}{m} хв", callback_data=Notify(value=m))
    from config import DIGEST_HOUR, QUIET_FROM, QUIET_TO

    b.button(text=f"🌙 Тихі години {QUIET_FROM:02d}–{QUIET_TO:02d}: {'увімк' if user.get('quiet') else 'вимк'}",
             callback_data=Toggle(what="quiet"))
    b.button(text=f"☀️ Зведення о {DIGEST_HOUR:02d}:00: {'увімк' if user.get('digest') else 'вимк'}",
             callback_data=Toggle(what="digest"))
    b.button(text="🎛 Які сповіщення надсилати", callback_data=Nav(to="notif"))
    rows = [1, 1, 4, 1, 1, 1]
    if places > 1:
        return _settings_end(b, rows)
    if user.get("street") and user.get("house"):
        b.button(text=f"📍 {user['street']}, {user['house']}"[:60], callback_data=Nav(to="addr"))
        b.button(text="🔗 Мій датчик-близнюк", callback_data=Nav(to="twin"))
        b.button(text="🗑 Видалити адресу", callback_data=Nav(to="addr_del"))
        rows += [1, 1, 1]
    else:
        b.button(text="📍 Вказати адресу — сповіщення по будинку", callback_data=Nav(to="addr"))
        rows += [1]
    if grp != "—":
        b.button(text="➕ Ще одна адреса: робота, батьки…", callback_data=Place(a="new"))
        rows += [1]
    return _settings_end(b, rows)
