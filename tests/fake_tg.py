"""Фейковий Telegram для тестів екранів: справжній Dispatcher з роутерами бота, FakeBot запам'ятовує всі виклики.

Dispatcher один на процес (роутер можна під'єднати лише раз), тому тести беруть DP звідси, а не створюють свій."""
from datetime import datetime

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.types import CallbackQuery, Chat, Message, MessageId, Update, User

import admin
import handlers
import support

ADMIN = 999
DP = Dispatcher()
DP.include_routers(support.router, admin.router, handlers.router)  # порядок — як у bot.py


class FakeBot(Bot):
    def __init__(self):
        super().__init__("123:abc", default=DefaultBotProperties(parse_mode="HTML"))
        self.calls, self.errors, self.mid = [], {}, 1000

    async def __call__(self, method, request_timeout=None):
        name = type(method).__name__
        self.calls.append((name, method))
        err = self.errors.get((name, getattr(method, "chat_id", None)))
        if err:
            if isinstance(err, list):
                if err:
                    raise err.pop(0)
            else:
                raise err
        self.mid += 1
        if name == "CopyMessage":
            return MessageId(message_id=self.mid)
        if name == "SendMessage":
            return Message(message_id=self.mid, date=datetime.now(), chat=Chat(id=method.chat_id, type="private"))
        return True

    def of(self, name, chat=None):
        return [m for n, m in self.calls if n == name and (chat is None or m.chat_id == chat)]

    def screen(self):
        """Останній показаний екран: (текст, {напис кнопки: callback_data})."""
        m = [m for n, m in self.calls if n in ("SendMessage", "EditMessageText") and m.chat_id == ADMIN][-1]
        rows = m.reply_markup.inline_keyboard if m.reply_markup else []
        return m.text, {b.text: b.callback_data for r in rows for b in r}


class Chatting:
    def __init__(self, bot):
        self.bot, self.n = bot, 0

    async def say(self, text, uid=ADMIN, **kw):
        self.n += 1
        await DP.feed_update(self.bot, Update(update_id=self.n, message=Message(
            message_id=self.n, date=datetime.now(), chat=Chat(id=uid, type="private"),
            from_user=User(id=uid, is_bot=False, first_name="x"), text=text, **kw)))

    async def press(self, data, uid=ADMIN):
        self.n += 1
        await DP.feed_update(self.bot, Update(update_id=self.n, callback_query=CallbackQuery(
            id="1", from_user=User(id=uid, is_bot=False, first_name="x"), chat_instance="1", data=data,
            message=Message(message_id=5, date=datetime.now(), chat=Chat(id=uid, type="private"), text="old"))))

    async def tap(self, label):
        """Натиснути кнопку на екрані за початком напису."""
        _, btns = self.bot.screen()
        await self.press(next(d for t, d in btns.items() if t.startswith(label)))
        return self.bot.screen()
