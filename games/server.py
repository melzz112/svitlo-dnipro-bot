"""Вебсервер ігор: сторінка мінізастосунку й вебсокет. Окремий процес (`python -m games.server`), за Caddy.

Хто це — перевіряємо підписом Telegram (initData). БД бота лише читаємо: черга людини й відкрита картка відключення.
"""
import asyncio
import hashlib
import json
import logging
import os
import time
from datetime import datetime, timezone
from pathlib import Path

from aiogram import Bot
from aiogram.utils.web_app import safe_parse_webapp_init_data
from aiohttp import WSMsgType, web

import card
import db
from config import BOT_TOKEN
from games.hub import Hub

log = logging.getLogger(__name__)

STATIC = Path(__file__).parent / "static"
SCRIPTS = ("sound.js", "fx.js", "durak.js", "checkers.js", "dnipro.js", "app.js")
TYPES = {"index.html": "text/html", "style.css": "text/css", **dict.fromkeys(SCRIPTS, "text/javascript"),
         "sound.mp3": "audio/mpeg", "oswald.ttf": "font/ttf", **{f"art/{p.name}": "image/webp" for p in (STATIC / "art").glob("*.webp")}}
PACKED = (".webp", ".mp3")  # уже стиснене
AUTH_MAX_SEC = 24 * 3600
HELLO_SEC = 10
TICK_SEC = 0.5
POWER_SEC = 20
MAX_CONNS = 500
RATE = 15  # повідомлень за секунду з одного з'єднання
CSP = ("default-src 'none'; script-src 'self' https://telegram.org; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
       "font-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'")

HUB = web.AppKey("hub", Hub)
SOCKETS = web.AppKey("sockets", set)
BOT_NAME = web.AppKey("bot_name", dict)


def who(init: str, token: str, now: float | None = None):
    """Підписані Telegram дані -> користувач або None."""
    try:
        data = safe_parse_webapp_init_data(token, init)
    except Exception:
        return None
    born = data.auth_date if data.auth_date.tzinfo else data.auth_date.replace(tzinfo=timezone.utc)
    if not data.user or (now or time.time()) - born.timestamp() > AUTH_MAX_SEC:
        return None
    return data.user


async def group_of(uid: int) -> str:
    rows = await db._all("SELECT grp FROM users WHERE id=?", (uid,))  # не get_user: той створює людину
    return (rows[0]["grp"] or "") if rows else ""


async def power_of(uid: int) -> dict:
    """Чи темно — за відкритою карткою відключення: сама гра джерел не питає."""
    rec = await card._get(uid)
    if not rec or card._warning(rec):
        return {"dark": False, "eta": ""}
    hi = rec["eta"][1] if rec.get("eta") else 0
    return {"dark": True, "eta": card.clock(hi) if hi > time.time() else ""}


async def page(request: web.Request):
    name = request.match_info.get("name") or "index.html"
    if name not in TYPES:
        raise web.HTTPNotFound()
    body = (STATIC / name).read_bytes()
    if name == "index.html":  # версія в адресі: код кешується назавжди, а сторінка — ні
        for f in (*SCRIPTS, "style.css"):
            body = body.replace(f.encode(), f"{f}?v={hashlib.sha1((STATIC / f).read_bytes()).hexdigest()[:10]}".encode())
    cache = "no-cache" if name == "index.html" else "public, max-age=31536000, immutable" if "v" in request.query \
        else "public, max-age=604800"
    resp = web.Response(body=body, content_type=TYPES[name], charset="utf-8" if TYPES[name].startswith("text/") else None, headers={
        "Cache-Control": cache, "Content-Security-Policy": CSP, "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer"})
    if not name.endswith(PACKED):
        resp.enable_compression()
    return resp


async def socket(request: web.Request):
    app, hub = request.app, request.app[HUB]
    if len(app[SOCKETS]) >= MAX_CONNS:
        raise web.HTTPServiceUnavailable()
    ws = web.WebSocketResponse(heartbeat=20, max_msg_size=8192)
    await ws.prepare(request)
    app[SOCKETS].add(ws)
    out: asyncio.Queue = asyncio.Queue(maxsize=200)
    player = writer = None

    def send(msg: dict):
        try:
            out.put_nowait(msg)
        except asyncio.QueueFull:  # зв'язок завис — під'єднається наново й отримає свіжий стан
            asyncio.ensure_future(ws.close())

    async def write():
        while True:
            msg = await out.get()
            await ws.send_str(json.dumps(msg, ensure_ascii=False, separators=(",", ":")))
            if msg["t"] == "moved":
                await ws.close()
                return

    try:
        hello = await ws.receive_json(timeout=HELLO_SEC)
        user = who(str(hello.get("init", "")), BOT_TOKEN) if isinstance(hello, dict) else None
        if not user:
            await ws.send_json({"t": "denied"})
            return ws
        grp, power = await group_of(user.id), await power_of(user.id)
        writer = asyncio.create_task(write())
        send({"t": "hello", "bot": app[BOT_NAME].get("name", ""), "grp": grp, "power": power})
        player = hub.join(user.id, (user.first_name or "")[:20], grp, send)
        player.power = power
        if code := hello.get("room"):
            hub.handle(player, {"t": "room", "code": code})
        window, n = 0, 0
        async for m in ws:
            if m.type != WSMsgType.TEXT:
                break
            sec = int(time.monotonic())
            window, n = sec, (n + 1 if sec == window else 1)
            if n > RATE:
                break
            try:
                msg = json.loads(m.data)
            except ValueError:
                break
            if isinstance(msg, dict) and player.send is send:
                hub.handle(player, msg)
    except (asyncio.TimeoutError, TypeError, ValueError, ConnectionError):
        pass  # не назвалася вчасно, прислала не те або зв'язок обірвався
    finally:
        if player:
            hub.drop(player, send)
        if writer:
            writer.cancel()
        app[SOCKETS].discard(ws)
        await ws.close()
    return ws


async def _every(sec: float, job):
    while True:
        try:
            await job()
        except Exception:
            log.exception("%s", job.__name__)
        await asyncio.sleep(sec)


async def _background(app: web.Application):
    hub = app[HUB]

    async def tick():
        hub.tick()

    async def power():
        for p in list(hub.players.values()):
            if p.send:
                hub.set_power(p, await power_of(p.uid))

    async def bot_name():
        if not app[BOT_NAME]:
            async with Bot(BOT_TOKEN) as bot:
                app[BOT_NAME]["name"] = (await bot.get_me()).username

    tasks = [asyncio.create_task(_every(*x)) for x in ((TICK_SEC, tick), (POWER_SEC, power), (60, bot_name))]
    yield
    for t in tasks:
        t.cancel()


async def _bye(app: web.Application):
    for ws in list(app[SOCKETS]):
        await ws.close(code=1012, message=b"restart")


def make_app(bot_name: str = "") -> web.Application:
    app = web.Application()
    app[HUB], app[SOCKETS], app[BOT_NAME] = Hub(), set(), {"name": bot_name} if bot_name else {}
    app.router.add_get("/ws", socket)
    app.router.add_get("/", page)
    app.router.add_get("/{name:.+}", page)
    app.cleanup_ctx.append(_background)
    app.on_shutdown.append(_bye)
    return app


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    logging.getLogger("aiohttp.access").setLevel(logging.WARNING)
    if not BOT_TOKEN:
        raise SystemExit("Вкажи BOT_TOKEN у .env")
    web.run_app(make_app(os.getenv("GAMES_BOT_NAME", "")), host=os.getenv("GAMES_BIND", "0.0.0.0"),
                port=int(os.getenv("GAMES_PORT") or 8080), access_log=None)
