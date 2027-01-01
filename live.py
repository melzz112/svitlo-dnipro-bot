"""«⚡ Зараз» оновлюється сам: людина відкрила екран зі старими даними, бот позапланово питає сайт ДТЕК, і щойно
відповідь є (чи сайт відмовив, чи вийшов час) — той самий екран перемальовується. Натиснула будь-що в цьому
повідомленні — там уже інший екран, чекати нема на що. Лише в пам'яті: після перезапуску бота екран просто лишається."""
import asyncio
import itertools
import logging
import time

from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError

log = logging.getLogger(__name__)

STEP_SEC = 3  # як часто дивимось у БД, чи є вже відповідь
WAIT_SEC = 6 * 60  # позапланова перевірка чекає кінця обходу, що йде (до 3–4 хв)

_waiting: dict[tuple[int, int], asyncio.Task] = {}  # (чат, повідомлення) -> хто чекає
_clock = itertools.count(1)  # порядок подій: натискання і початок малювання екрана
_taps: dict[tuple[int, int], int] = {}  # (чат, повідомлення) -> останнє натискання
MAX_TAPS = 1000  # старіші натискання вже ні на що не впливають


def mark() -> int:
    """Мить, коли почали малювати екран: натиснули щось пізніше — чекати вже не треба."""
    return next(_clock)


def _key(msg) -> tuple[int, int] | None:
    chat, mid = getattr(getattr(msg, "chat", None), "id", None), getattr(msg, "message_id", None)
    return (chat, mid) if isinstance(chat, int) and isinstance(mid, int) else None


def stop(msg):
    """У повідомленні щось натиснули: там буде вже інший екран."""
    if (key := _key(msg)) is None:
        return
    _taps.pop(key, None)  # щоб порядок ключів був за часом натискання
    _taps[key] = next(_clock)
    if len(_taps) > MAX_TAPS:
        del _taps[next(iter(_taps))]
    if task := _waiting.pop(key, None):
        task.cancel()


def watch(bot, msg, since: int, ready, render):
    """Коли await ready() стане правдою або вийде час — показати в повідомленні await render() -> (текст, кнопки) | None.
    since — mark() перед малюванням екрана."""
    if (key := _key(msg)) is None or _taps.get(key, 0) > since:
        return
    task = _waiting[key] = asyncio.create_task(_wait(bot, key, ready, render))
    task.add_done_callback(lambda t: _waiting.pop(key) if _waiting.get(key) is t else None)


async def _wait(bot, key: tuple[int, int], ready, render):
    try:
        until = time.monotonic() + WAIT_SEC
        while time.monotonic() < until:
            await asyncio.sleep(STEP_SEC)
            if await ready():
                break
        if screen := await render():
            text, markup = screen
            await bot.edit_message_text(text, chat_id=key[0], message_id=key[1], reply_markup=markup,
                                        disable_web_page_preview=True)
    except (TelegramBadRequest, TelegramForbiddenError) as e:  # видалили повідомлення, заблокували бота, нічого не змінилось
        log.info("«Зараз» не оновлено: %s", e)
    except Exception:
        log.exception("«Зараз» не оновлено")
