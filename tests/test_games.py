"""Ігри: лобі, пошук, партії (годинник підставний) і вебсервер зі справжнім підписом Telegram."""
import asyncio
import hashlib
import hmac
import json
import random
import re
import time
from urllib.parse import urlencode

import pytest
from aiohttp.test_utils import TestClient, TestServer

import db
from games import hub as H
from games import server

TOKEN = "123:test"


class Person:
    def __init__(self, hub, uid, grp="", name="Оля"):
        self.hub, self.got = hub, []
        self.p = hub.join(uid, name, grp, self.got.append)

    def do(self, t, **kw):
        self.hub.handle(self.p, {"t": t, **kw})

    def last(self, t="room"):
        return next(m for m in reversed(self.got) if m["t"] == t)

    def gone(self):
        self.hub.drop(self.p, self.p.send)

    def back(self):
        self.hub.join(self.p.uid, self.p.name, self.p.grp, self.got.append)


@pytest.fixture
def world():
    now = [1000.0]
    h = H.Hub(clock=lambda: now[0], rng=random.Random(5))

    def wait(sec):
        for _ in range(int(sec * 2)):
            now[0] += 0.5
            h.tick()
    return h, wait


def pair(h, wait):
    a, b = Person(h, 1, "17.1", "Олена"), Person(h, 2, "3.2", "Петро")
    a.do("find", game="durak")
    b.do("find", game="durak")
    wait(H.SAME_GROUP_SEC + 1)
    return a, b


def test_same_group_is_preferred_then_anyone(world):
    h, wait = world
    a, b, c = Person(h, 1, "17.1"), Person(h, 2, "3.2"), Person(h, 3, "17.1")
    for x in (a, b, c):
        x.do("find", game="durak")
    wait(1)
    assert a.p.room and a.p.room is c.p.room and not b.p.room
    d = Person(h, 4, "5.1")
    d.do("find", game="durak")
    wait(1)
    assert not b.p.room
    wait(H.SAME_GROUP_SEC)
    assert b.p.room and b.p.room is d.p.room


def test_stranger_sees_group_not_name_or_cards(world):
    h, wait = world
    a, b = pair(h, wait)
    s = a.last()
    assert s["phase"] == "play" and s["seats"][1]["name"] == "Сусід, черга 3.2"
    assert "Петро" not in str(a.got) and all(f"'{c}'" not in str(s) for c in b.p.room.game.hands[1]
                                              if c != b.p.room.game.deck[0])


def test_friends_room_by_link(world):
    h, wait = world
    a = Person(h, 1, "17.1", "Олена")
    a.do("invite", game="durak")
    code = a.last()["code"]
    a.do("start")
    assert a.last()["phase"] == "wait"  # сама з собою не почне
    b, c = Person(h, 2, "", "Петро"), Person(h, 3, "", "Іра")
    b.do("room", code=code)
    c.do("room", code=code)
    b.do("start")
    assert a.last()["phase"] == "wait"  # починає той, хто кликав
    a.do("start")
    assert c.last()["phase"] == "play" and [s["name"] for s in c.last()["seats"]] == ["Олена", "Петро", "Іра"]
    d = Person(h, 4)
    d.do("room", code=code)
    assert "вже почалася" in d.last("toast")["text"] and not d.p.room


def test_bot_game_reaches_the_end_and_restarts(world):
    h, wait = world
    a = Person(h, 1)
    a.do("bot", game="durak", bots=3)
    assert a.last()["left"] is None  # з ботом не поспішаємо
    g = a.p.room.game
    for _ in range(2000):
        if g.over:
            break
        if 0 in g.actors():
            a.do("move", m=g.think(0))
        else:
            wait(2)
    assert g.over and a.last()["phase"] == "over"
    a.do("again")
    assert a.last()["phase"] == "play" and a.p.room.game is not g


@pytest.mark.parametrize("game", ["checkers", "dnipro"])
def test_other_games_play_through_the_hub(world, game, monkeypatch):
    from games import checkers
    monkeypatch.setattr(checkers, "THINK_SEC", .003)
    h, wait = world
    a, b = Person(h, 1, "17.1"), Person(h, 2, "17.1")
    a.do("find", game=game)
    wait(1)
    assert b.last("lobby")["queue"] == {game: 1}  # у лобі видно, що хтось шукає
    b.do("find", game="durak")
    wait(H.SAME_GROUP_SEC + 1)
    assert not a.p.room  # різні ігри не зводимо
    b.do("find", game=game)
    wait(1)
    room = a.p.room
    assert room is b.p.room and a.last()["name"] == game and a.last()["left"] and a.last()["max"] >= 2
    json.dumps(a.last())
    for _ in range(3000):
        if room.game.over:
            break
        i = min(room.game.actors())
        room.seats[i].player.send and h.handle(room.seats[i].player, {"t": "move", "m": room.game.think(i)})
    assert a.last()["phase"] == b.last()["phase"] == "over"


def test_silent_person_is_never_traded(world):
    """Час вийшов — відмова: бот за людину майно не роздає, навіть коли пропозиція вигідна."""
    h, wait = world
    a, b = Person(h, 1, "17.1"), Person(h, 2, "17.1")
    a.do("find", game="dnipro")
    b.do("find", game="dnipro")
    wait(1)
    g = a.p.room.game
    i = g.turn
    g.owner = {1: i, 3: 1 - i, 5: 1 - i}
    me, other = (a, b) if a.last()["me"] == i else (b, a)
    me.do("move", m={"a": "offer", "to": 1 - i, "give": [1], "take": [3], "sum": 900})
    assert other.last()["game"]["offer"]["sum"] == 900 and other.last()["game"]["moves"] == [{"a": "yes"}, {"a": "no"}]
    me.do("move", m={"a": "yes"})  # сам собі погодитись не може
    assert g.offer
    wait(g.TURN_SEC + 2)
    assert not g.offer and g.owner[3] == 1 - i and any(e["k"] == "no_deal" for e in g.log)
    me.do("move", m="offer")
    me.do("move", m={"a": "offer"})
    assert a.p.room and not g.offer


def test_checkers_room_is_for_two(world):
    h, wait = world
    a, b, c = Person(h, 1), Person(h, 2), Person(h, 3)
    a.do("invite", game="checkers")
    code = a.last()["code"]
    b.do("room", code=code)
    c.do("room", code=code)
    assert not c.p.room and len(b.p.room.seats) == 2


def test_absent_player_is_replaced_and_can_return(world):
    h, wait = world
    a, b = pair(h, wait)
    room = a.p.room
    b.gone()
    assert a.last()["seats"][1]["away"]
    for _ in range(12):
        if room.seats[1].auto or room.game.over:
            break
        if 0 in room.game.actors():
            a.do("move", m=room.game.think(0))
        else:
            wait(H.TURN_SEC + 1)
    assert room.seats[1].auto
    b.back()
    assert not room.seats[1].auto and b.last()["phase"] == "play"


def test_everybody_gone_game_waits_then_closes(world):
    h, wait = world
    a, b = pair(h, wait)
    room, before = a.p.room, a.p.room.game.view(0)
    a.gone()
    b.gone()
    wait(300)
    assert room.game.view(0) == before  # ніхто не програв через зв'язок
    a.back()
    assert a.last()["phase"] == "play"
    a.gone()
    wait(H.EMPTY_SEC + 2)
    assert not h.rooms and not h.players


def test_leaving_hands_seat_to_bot_and_foreign_moves_ignored(world):
    h, wait = world
    a, b = pair(h, wait)
    room = a.p.room
    for m in ({"a": "play", "c": "ZZ"}, None, 5, [], {"a": "take"}):
        a.do("move", m=m)
        b.do("move", m=m)
    assert not room.game.table  # жоден із цих ходів не пройшов
    assert a.last()["left"]
    b.do("leave")
    assert b.p.room is None and a.last()["seats"][1]["left"]
    assert a.last()["left"] is None  # лишилась з ботом — поспішати нікуди
    for _ in range(2000):
        if room.game.over:
            break
        if 0 in room.game.actors():
            a.do("move", m=room.game.think(0))
        else:
            wait(2)
    assert room.game.over
    a.do("again")
    assert a.p.room is None and "пішов" in a.last("toast")["text"]


def test_rematch_needs_both(world):
    h, wait = world
    a, b = pair(h, wait)
    room = a.p.room
    while not room.game.over:
        i = min(room.game.actors())
        (a, b)[i if room.seats[0].player is a.p else 1 - i].do("move", m=room.game.think(i))
    a.do("again")
    assert b.last()["phase"] == "over" and any(s["again"] for s in b.last()["seats"])
    b.do("again")
    assert a.last()["phase"] == "play"


def test_second_device_takes_over(world):
    h, wait = world
    a = Person(h, 1)
    old = a.p.send
    fresh = []
    h.join(1, "Оля", "", fresh.append)
    assert a.last("moved") and fresh
    h.drop(a.p, old)  # старе з'єднання закрилось пізніше — нове живе
    assert h.players[1].send


# ---------- вебсервер ----------
def signed(uid=7, token=TOKEN, age=0, name="Оля"):
    d = {"auth_date": str(int(time.time()) - age), "query_id": "q", "user": json.dumps({"id": uid, "first_name": name})}
    key = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    d["hash"] = hmac.new(key, "\n".join(f"{k}={v}" for k, v in sorted(d.items())).encode(), hashlib.sha256).hexdigest()
    return urlencode(d)


def test_signature_is_required():
    assert server.who(signed(), TOKEN).id == 7
    assert server.who(signed(token="1:other"), TOKEN) is None
    assert server.who(signed(age=server.AUTH_MAX_SEC + 5), TOKEN) is None
    assert server.who(signed().replace("%22id%22%3A+7", "%22id%22%3A+8"), TOKEN) is None
    assert server.who("", TOKEN) is None


def test_page_and_socket(monkeypatch):
    monkeypatch.setattr(server, "BOT_TOKEN", TOKEN)

    async def go():
        await db.set_user(7, grp="17.1")
        await db.kv_set("card:7", json.dumps({"scope": "group", "eta": [0, int(time.time()) + 3600, ""]}))
        async with TestClient(TestServer(server.make_app("svitlo_bot"))) as c:
            r = await c.get("/")
            assert r.status == 200 and "app.js?v=" in await r.text() and "Content-Security-Policy" in r.headers
            code = "".join((server.STATIC / f).read_text(encoding="utf-8") for f in (*server.SCRIPTS, "style.css", "index.html"))
            arts = {f"art/{n}.webp" for n in re.findall(r"art/(\w+)\.webp", code)} | {f"art/win_{g}.webp" for g in H.GAMES}
            for f in arts:  # усі малюнки, на які посилається код, є й важать небагато
                pic = await c.get("/" + f)
                assert pic.status == 200 and pic.content_type == "image/webp" and len(await pic.read()) < 350_000, f
            font = await c.get("/oswald.ttf")
            assert font.status == 200 and font.content_type == "font/ttf" and "font-src 'self'" in r.headers["Content-Security-Policy"]
            snd = await c.get("/sound.mp3")
            assert snd.status == 200 and snd.content_type == "audio/mpeg"
            page = await r.text()
            for f in server.SCRIPTS:
                js = await c.get("/" + f)
                assert f"{f}?v=" in page and js.status == 200 and js.content_type == "text/javascript"
            for bad in ("/server.py", "/..%2fserver.py", "/.env", "/art/..%2findex.html", "/art/"):
                assert (await c.get(bad)).status == 404
            async with c.ws_connect("/ws") as ws:
                await ws.send_json({"init": "user=x&hash=1"})
                assert (await ws.receive_json())["t"] == "denied"
            async with c.ws_connect("/ws") as ws:
                await ws.send_json({"init": signed()})
                hello = await ws.receive_json()
                assert hello["bot"] == "svitlo_bot" and hello["grp"] == "17.1"
                assert hello["power"]["dark"] and hello["power"]["eta"]
                assert (await ws.receive_json())["t"] == "lobby"
                await ws.send_json({"t": "bot", "game": "durak", "bots": 1})
                s = await ws.receive_json()
                assert s["phase"] == "play" and len(s["game"]["hand"]) == 6
        assert not await db._all("SELECT 1 FROM users WHERE id=8")
    asyncio.run(go())


# ---------- кнопки в боті ----------
def texts(markup):
    return [b.text for row in markup.inline_keyboard for b in row]


def test_bot_buttons_follow_games_url(monkeypatch):
    import config
    import keyboards as kb

    def both():
        return texts(kb.main_menu(games=True)) + texts(kb.card_kb(True, False, False, "", None, "ДТЕК"))
    monkeypatch.setattr(config, "GAMES_URL", "")
    assert not any("🎲" in t for t in both())
    monkeypatch.setattr(config, "GAMES_URL", "https://g.example")
    assert sum("🎲" in t for t in both()) == 2
    assert not any("🎲" in t for t in texts(kb.main_menu()))  # під звичайними пушами — ні
    assert kb.game_invite_kb("ab12").inline_keyboard[0][0].web_app.url == "https://g.example/?room=ab12"


def test_invite_link_opens_table(monkeypatch):
    import config
    import handlers
    from tests.fake_tg import DP, Chatting, FakeBot

    monkeypatch.setattr(config, "GAMES_URL", "https://g.example")
    monkeypatch.setattr(handlers, "GAMES_URL", "https://g.example")
    DP.fsm.storage.storage.clear()
    chat = Chatting(FakeBot())

    async def go():
        await chat.say("/start g_0123456789", uid=60)
        sent = chat.bot.of("SendMessage", 60)
        assert sent[-1].text == handlers.GAME_TEXT
        assert sent[-1].reply_markup.inline_keyboard[0][0].web_app.url.endswith("/?room=0123456789")
        assert (await db.get_user(60))["src"] == "game"
        await chat.say("/start g_<b>evil", uid=61)
        assert all(m.text != handlers.GAME_TEXT for m in chat.bot.of("SendMessage", 61))
    asyncio.run(go())
