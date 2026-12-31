"""Новорічний подарунок: привітання 31 грудня о 23:00 за Києвом і «🔮 Моє передбачення» — жартівливе, про світло, у кожного своє.

Передбачення закріплене за людиною (зерно — її id). Черга відправки — broadcast_to з власним bid: перезапуск не дублює.
Адмін дивиться все заздалегідь командою /newyear.
"""
import asyncio
import logging
import random
from datetime import datetime
from html import escape
from urllib.parse import quote

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

import admin
import db
import keyboards as kb
from config import ADMIN_IDS, NEWYEAR_ENABLED, TZ

log = logging.getLogger(__name__)
router = Router()

YEAR = 2027
START = datetime(YEAR - 1, 12, 31, 23, tzinfo=TZ)  # за годину до півночі: привітання, кнопка в меню, посилання для друга
SEND_UNTIL = datetime(YEAR, 1, 1, 12, tzinfo=TZ)  # бот лежав усю ніч — після полудня вже не вітаємо
MENU_UNTIL = datetime(YEAR, 1, 8, tzinfo=TZ)  # кнопка в меню — по 7 січня включно
BID = -YEAR  # «номер розсилки» в broadcast_to; справжні розсилки адміна — додатні
QUEUED = f"newyear:{YEAR}"  # kv: чергу вже складено
SRC = "ny27"  # t.me/bot?start=ny27 — прийшов від друга
FRAME_SEC = 0.9  # пауза між кадрами 🕯 → 💡 → передбачення

GREETING = (
    f"🎄 <b>З Новим {YEAR} роком, Дніпро!</b>\n\n"
    "Дякую, що цей грудень ми провели разом. Нехай у новому році я буду тобі потрібен якнайрідше 💛\n\n"
    "А ще в мене є подарунок: твоє особисте передбачення на рік 👇"
)
TEASER = f"🎁 Друг ділиться з тобою святом! У мене є передбачення на {YEAR} і для тебе 👇"
FRAMES = ("🕯 <i>Запалюю свічку…</i>", "💡 <i>О, світло дали! Бачу твоє майбутнє…</i>")
FOOTER = "<i>Це жарт. Справжній графік завжди в «⚡ Зараз».</i>"

FORTUNES = [
    "Ліфт жодного разу не зупиниться, коли ти всередині.",
    "Павербанк забуде, навіщо його купували.",
    "Чайник закипатиме рівно за хвилину до відключення. І так увесь рік.",
    "Ти нарешті забудеш, яка в тебе черга.",
    "Сусід із генератором стане твоїм найкращим другом. Або просто купить тихіший.",
    "Пральна машина завжди встигатиме віджати.",
    "Світло даватимуть раніше, ніж ти встигнеш поскаржитися.",
    "Свічки знадобляться лише для торта й романтики.",
    "Роутер отримає стільки безперебійного життя, що почне писати мемуари.",
    "Холодильник працюватиме без вихідних і навіть не попросить відпустку.",
    "Ти зайдеш у ліфт без пакета води й печива «про всяк випадок».",
    "Ліхтарик у телефоні вмикатиметься тільки випадково, в кишені.",
    "Духовка доведе справу до кінця. Пиріг теж.",
    "Годинник на мікрохвильовці цілий рік показуватиме правильний час.",
    "Ти скажеш «о, світло є!» просто так, за звичкою, і всі засміються.",
    "Борщ у холодильнику доживе до третього дня. Якщо його не з'їдять раніше.",
    "Графік відключень стане нуднішим за інструкцію до праски.",
    "Гірлянда світитиме до березня, бо шкода знімати таку красу.",
    "Комп'ютер вимкнеться лише тоді, коли ти натиснеш кнопку.",
    "Усі подовжувачі розплутаються самі. Ну, майже всі.",
    "Зарядка на 1% застане тебе поруч із робочою розеткою.",
    "Під'їзд сяятиме так, що сусіди почнуть вітатися першими.",
    "Ти знайдеш вимикач у темряві з першого разу. І більше не доведеться.",
    "Насос у будинку працюватиме, і душ буде гарячим до останньої краплі.",
    "Кіт перестане полювати на тіні від свічки й візьметься за гірлянду.",
    "Фільм додивишся до титрів. Навіть той, на три години.",
    "Лампочка в коридорі протримається довше, ніж новорічні обіцянки.",
    "Твої «ще п'ять хвилинок» завжди збігатимуться зі світлом.",
    "Кава вранці буде гарячою, а світло стабільним. Або навпаки, але недовго.",
    "Одного вечора ти вимкнеш світло просто так, щоб подивитися на зорі.",
    "Інтернет не зникне на найцікавішому місці.",
    "Акумулятор припадатиме пилом, і це буде найкраща новина року.",
    "Морозиво в морозилці житиме довго й щасливо. Поки не прийдеш ти.",
    "Турпальник поїде в похід, а вечерю готуватиме звичайна плита.",
    "Настільна гра, куплена для темних вечорів, виявиться крутою і при світлі.",
    "Фен висушить обидві половини голови.",
    "Домофон впізнаватиме тебе й відчинятиме без зайвих питань.",
    "Сходи на дев'ятий поверх сумуватимуть за тобою.",
    "Робочий дзвінок ніколи не обірветься. На жаль, навіть той, з якого хотілося втекти.",
    "Твоя гірлянда переможе в негласному конкурсі на найкраще вікно двору.",
    "Мультиварка навчиться новому рецепту, і рецепт буде вдалим.",
    "Електрик прийде вчасно. Так, і таке буває.",
    "Телефон заряджатиметься до 100%, і ти побачиш, як це красиво.",
    "Рахунок за світло прийде менший, ніж очікувалося.",
    "Ти купиш лампочку, і вона підійде до патрона з першого разу.",
    "Сусіди зверху пратимуть лише вдень. Диво року.",
    "Усе важливе збережеться раніше, ніж щось вимкнеться.",
    "Тепла підлога буде теплою, а плани здійсненними.",
    "Хтось принесе тобі світло у прямому сенсі: з подовжувачем через балкон.",
    "Новий рік почнеться з гарної звички: не перевіряти графік перед сном.",
    "Вуличний ліхтар біля дому світитиме саме тоді, коли ти повертаєшся.",
    "Відро води «про запас» нарешті звільнить місце у ванній.",
    "Праска і світло зустрінуться саме тоді, коли треба випрасувати сорочку.",
    "Ти поясниш бабусі, як працює павербанк, і вона пояснюватиме подругам.",
    "Будильник розбудить вчасно, але вихідних буде більше.",
    "Тости підсмажаться з обох боків, а день складеться з першого разу.",
    "Батарейки знайдуться в тій шухляді, де їх і шукатимеш.",
    "Найтемніший вечір року закінчиться найкращою розмовою.",
    "Твої плани матимуть резервне живлення: друзів, які завжди на зв'язку.",
    "У твоєму домі буде світло, тепло і хтось, із ким їх розділити.",
]

DEVICES = [
    "мультиварка", "чайник", "гірлянда", "фен", "тостер", "роутер", "праска", "настільна лампа", "кавоварка", "пилосос",
    "духовка", "холодильник", "блендер", "вафельниця", "пральна машина", "мікрохвильовка", "нічник", "електробритва",
    "павербанк на полиці", "колонка", "телевізор", "зволожувач повітря", "міксер", "ялинка на батарейках", "ліфт",
]

HOURS = [f"{h:02d}:{m:02d}" for h in range(7, 24) for m in (0, 30)]


def menu_on(now: datetime | None = None) -> bool:
    return NEWYEAR_ENABLED and START <= (now or datetime.now(TZ)) < MENU_UNTIL


def fortune(uid: int) -> tuple[str, str, str]:
    """(передбачення, прилад, година) — для однієї людини завжди ті самі."""
    r = random.Random(f"{YEAR}:{uid}")
    return r.choice(FORTUNES), r.choice(DEVICES), r.choice(HOURS)


def fortune_text(uid: int, grps: list[str]) -> str:
    text, device, hour = fortune(uid)
    memo = f", черга {escape(' + '.join(grps))} це запам'ятає" if grps else ""
    return (f"🔮 <b>Твоє передбачення на {YEAR}</b>\n\n{text}\n\n"
            f"🔌 Щасливий прилад року: <b>{device}</b>\n🍀 Щаслива година: <b>{hour}</b>{memo}\n\n{FOOTER}")


def open_kb():
    b = InlineKeyboardBuilder()
    b.button(text="🔮 Відкрити моє передбачення", callback_data=kb.Nav(to="fortune"))
    return b.as_markup()


def fortune_kb(uid: int, username: str, menu: bool):
    """menu — кнопка меню; нова людина без адреси ще відповідає на вітання, їй меню ні до чого."""
    text, device, _ = fortune(uid)
    share = f"🔮 Моє передбачення на {YEAR}: {text}\n🔌 Щасливий прилад року: {device}\n\nА що чекає на тебе?"
    b = InlineKeyboardBuilder()
    b.button(text="📤 Надіслати другу",
             url=f"https://t.me/share/url?url={quote(f'https://t.me/{username}?start={SRC}', safe='')}&text={quote(share, safe='')}")
    if menu:
        b.button(text="⬅️ Меню", callback_data=kb.Nav(to="menu"))
    b.adjust(1)
    return b.as_markup()


@router.callback_query(kb.Nav.filter(F.to == "fortune"))
async def show(cb: CallbackQuery, bot: Bot):
    from handlers import edit

    uid = cb.from_user.id
    for frame in FRAMES:
        try:
            await edit(cb, frame, None)
        except Exception as e:  # анімація — прикраса, саме передбачення важливіше
            log.debug("кадр: %r", e)
        await asyncio.sleep(FRAME_SEC)
    places = await db.places(uid)
    grps = db.user_groups(places[0]) if places else []
    await edit(cb, fortune_text(uid, grps), fortune_kb(uid, (await bot.me()).username, bool(places)))
    await db.bump("fortune")


@router.message(Command("newyear"), lambda m: m.from_user and m.from_user.id in ADMIN_IDS)
async def preview(m: Message):
    """Адміну: саме те, що люди отримають о 23:00."""
    await m.answer(GREETING, reply_markup=open_kb())


async def _send_one(bot: Bot, uid: int) -> str:
    """-> sent | blocked | failed. Завжди без звуку: о 23:00 хтось уже спить."""
    for _ in range(3):
        try:
            await bot.send_message(uid, GREETING, reply_markup=open_kb(), disable_notification=True)
            return "sent"
        except TelegramRetryAfter as e:
            await asyncio.sleep(e.retry_after + 1)
        except TelegramForbiddenError:
            await db.set_user(uid, blocked=1)
            return "blocked"
        except Exception as e:
            log.warning("новорічне -> %s: %r", uid, e)
            return "failed"
    return "failed"


async def send_all(bot: Bot, now=lambda: datetime.now(TZ)):
    """Складає чергу (один раз) і шле всім, хто в ній лишився."""
    if not await db.kv_get(QUEUED):
        for uid in await admin.recipients("all"):
            await db._exec("INSERT OR IGNORE INTO broadcast_to(bid, uid) VALUES(?,?)", (BID, uid))
        await db.kv_set(QUEUED, "1")
    for r in await db._all("SELECT uid FROM broadcast_to WHERE bid=? AND st=''", (BID,)):
        if now() >= SEND_UNTIL:
            break
        await admin._mark(BID, r["uid"], "sent")  # до відправки: впадемо посередині — краще не дошлемо, ніж двічі
        if (st := await _send_one(bot, r["uid"])) != "sent":
            await admin._mark(BID, r["uid"], st)
        await asyncio.sleep(admin.SEND_PAUSE)
    log.info("новорічне: %s", await admin._counts(BID))


async def run(bot: Bot):
    """Фонова задача bot.py: чекає START (23:00) й вітає. Перезапуск уночі — дошле решті."""
    while NEWYEAR_ENABLED and (now := datetime.now(TZ)) < SEND_UNTIL:
        if now >= START:
            try:
                await send_all(bot)
                return
            except Exception:
                log.exception("новорічна розсилка впала, пробую ще")
                await asyncio.sleep(60)
        else:
            await asyncio.sleep(min(600.0, max(0.1, (START - now).total_seconds())))
