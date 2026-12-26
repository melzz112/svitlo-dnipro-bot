"""Локальний запуск ігор: тестовий токен, тимчасова БД. /dev/in?u=7 — увійти підписаною людиною, /dev/light?u=7 — «дали світло», /dev/auto.js — автогравець."""
import asyncio
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("GAMES_AUTO", str(Path(__file__).with_name("games_auto.js")))
os.environ.update(BOT_TOKEN="123:test", DB_PATH=str(Path(tempfile.mkdtemp()) / "dev.db"))

from aiohttp import web  # noqa: E402

import db  # noqa: E402
from games import dnipro, server  # noqa: E402
from tests.test_games import signed  # noqa: E402


async def seed():
    await db.init()
    for uid, g in ((7, "17.1"), (8, "3.2")):
        await db.set_user(uid, grp=g)
        await db.kv_set(f"card:{uid}", json.dumps({"scope": "group", "eta": [0, int(time.time()) + 5400, ""]}))


async def enter(request):
    uid, room = int(request.query.get("u", 7)), request.query.get("room", "")
    data = quote(signed(uid, name="Оля" if uid == 7 else "Петро"), safe="")
    url = f"/?room={room}#tgWebAppData={data}&tgWebAppVersion=8.0&tgWebAppPlatform=web"  # HTTPFound псує кодування
    return web.Response(text=f"<script>location.replace({json.dumps(url)})</script>", content_type="text/html")


async def light(request):
    await db.kv_set(f"card:{request.query.get('u', 7)}", "")
    return web.Response(text="ok")


async def auto(request):
    """Автогравець для перевірок: GAMES_AUTO=шлях до js."""
    return web.Response(text=Path(os.environ["GAMES_AUTO"]).read_text(encoding="utf-8"), content_type="text/javascript")


dnipro.ROUNDS = int(os.environ.get("GAMES_ROUNDS", dnipro.ROUNDS))  # коротка партія для перевірок
asyncio.run(seed())
app = server.make_app("svitlo_bot")
app.router.add_get("/dev/in", enter)
app.router.add_get("/dev/light", light)
app.router.add_get("/dev/auto.js", auto)
web.run_app(app, host="127.0.0.1", port=int(os.environ.get("GAMES_PORT", 8099)))
