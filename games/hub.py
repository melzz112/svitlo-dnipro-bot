"""Лобі, пошук суперника й партії. Стан — у пам'яті; час і відправку дають ззовні, тож тести йдуть без пауз.

Один tick() двічі на секунду робить усе, що залежить від часу: зводить пари, ходить за ботів і за тих, хто зник,
прибирає покинуті партії.
"""
import logging
import random
import secrets
import time
from dataclasses import dataclass, field

from games.checkers import Checkers
from games.dnipro import Dnipro
from games.durak import Durak

log = logging.getLogger(__name__)

GAMES = {"durak": Durak, "checkers": Checkers, "dnipro": Dnipro}
TURN_SEC = 60  # гра може мати власні TURN_SEC і BOT_THINK
MISSES = 2  # стільки пропущених ходів поспіль — далі грає бот, доки людина не повернеться
SAME_GROUP_SEC = 4  # стільки чекаємо сусіда зі своєї черги, перш ніж узяти будь-кого
BOT_THINK = (0.9, 1.8)
EMPTY_SEC = 10 * 60  # у партії нікого на зв'язку
DONE_SEC = 5 * 60
WAIT_SEC = 30 * 60  # запрошення, на яке ніхто не прийшов
BOT_NAMES = ["Бот Іскра", "Бот Вольт", "Бот Ампер"]


@dataclass
class Player:
    uid: int
    name: str = ""  # ім'я з Telegram: видно лише в партії за посиланням
    grp: str = ""
    send: object = None  # функція відправки; None — не на зв'язку
    power: dict = field(default_factory=dict)
    room: "Room | None" = None


@dataclass
class Seat:
    player: Player | None = None  # None — бот
    bot_name: str = ""
    auto: bool = False  # за людину грає бот
    left: bool = False  # пішла сама й не повернеться
    misses: int = 0
    again: bool = False
    think_at: float = 0

    @property
    def human(self) -> bool:
        return self.player is not None and not self.left


@dataclass
class Room:
    code: str
    game_name: str
    kind: str  # match | friends | bot
    seats: list[Seat]
    touched: float
    game: object = None
    deadline: float | None = None
    turn: tuple = ()

    @property
    def phase(self) -> str:
        return "wait" if self.game is None else "over" if self.game.over else "play"


class Hub:
    def __init__(self, clock=time.monotonic, rng: random.Random | None = None):
        self.clock, self.rng = clock, rng or random.SystemRandom()
        self.players: dict[int, Player] = {}
        self.rooms: dict[str, Room] = {}
        self.waiting: list[tuple[Player, str, float]] = []
        self.queue: dict[str, int] = {}  # скільки людей шукають кожну гру — показано в лобі

    # ---------- зв'язок ----------
    def join(self, uid: int, name: str, grp: str, send) -> Player:
        """Людина відкрила застосунок (або зв'язок відновився): повертаємо її в партію, якщо та ще триває."""
        p = self.players.setdefault(uid, Player(uid))
        if p.send:
            p.send({"t": "moved"})  # відкрила на іншому пристрої
        p.name, p.grp, p.send = name, grp, send
        if p.room:
            self._back(p)
            self._show(p.room)
        else:
            self._lobby(p)
        return p

    def drop(self, p: Player, send):
        if p.send is not send:
            return  # уже під'єдналася наново
        p.send = None
        self._unwait(p)
        if p.room:
            self._show(p.room)
        else:
            self.players.pop(p.uid, None)

    def _tell(self, p: Player | None, msg: dict):
        if p and p.send:
            p.send(msg)

    def online(self) -> int:
        return sum(1 for p in self.players.values() if p.send)

    def _lobby(self, p: Player):
        self._tell(p, {"t": "lobby", "online": self.online(), "queue": self.queue,
                       "waiting": next((w[1] for w in self.waiting if w[0] is p), "")})

    def _queue(self):
        """Хтось почав чи перестав шукати — ті, хто в лобі, бачать це одразу."""
        q = {g: n for g in GAMES if (n := sum(w[1] == g for w in self.waiting))}
        if q != self.queue:
            self.queue = q
            for p in list(self.players.values()):
                if not p.room:
                    self._lobby(p)

    def set_power(self, p: Player, power: dict):
        if power != p.power:
            p.power = power
            self._tell(p, {"t": "power", **power})

    # ---------- команди людини ----------
    def handle(self, p: Player, msg: dict):
        """Чуже чи неможливе — мовчки повертаємо людині справжній стан."""
        t = msg.get("t")
        if p.room:
            self._back(p)
        if t == "move" and p.room and p.room.phase == "play":
            self._move(p.room, self._seat(p), msg.get("m"))
        elif t == "leave":
            self._leave(p)
        elif t == "again" and p.room and p.room.phase == "over":
            self._again(p)
        elif t == "start" and p.room and p.room.phase == "wait" and p.room.seats[0].player is p and len(p.room.seats) > 1:
            self._start(p.room)
        elif t == "cancel":
            self._unwait(p)
            self._lobby(p)
        elif t in ("find", "invite", "bot", "room"):
            self._enter(p, t, msg)

    def _enter(self, p: Player, t: str, msg: dict):
        if p.room and p.room.phase == "play":
            if t == "room" and msg.get("code") != p.room.code:
                self._tell(p, {"t": "toast", "text": "Спершу заверши цю партію"})
            self._show(p.room)
            return
        if t == "room":
            room = self.rooms.get(str(msg.get("code")))
            if room and room is p.room:
                return self._show(room)
            if not room or room.phase != "wait" or len(room.seats) >= GAMES[room.game_name].MAX:
                self._tell(p, {"t": "toast", "text": "Ця партія вже почалася або закінчилася"})
                return self._show(p.room) if p.room else self._lobby(p)
            self._leave(p, quiet=True)
            room.seats.append(Seat(p))
            p.room, room.touched = room, self.clock()
            return self._show(room)
        name = msg.get("game")
        if name not in GAMES:
            return
        self._leave(p, quiet=True)
        if t == "find":
            self.waiting.append((p, name, self.clock()))
            self._lobby(p)
        elif t == "invite":
            self._show(self._room(name, "friends", [Seat(p)]))
        else:
            n = msg.get("bots")
            n = n if type(n) is int and 1 <= n < GAMES[name].MAX else 1
            self._start(self._room(name, "bot", [Seat(p)] + [Seat(bot_name=b) for b in BOT_NAMES[:n]]))

    def _unwait(self, p: Player):
        self.waiting = [w for w in self.waiting if w[0] is not p]

    def _seat(self, p: Player) -> int:
        return next(i for i, s in enumerate(p.room.seats) if s.player is p and not s.left)

    def _back(self, p: Player):
        s = p.room.seats[self._seat(p)]
        if s.auto:  # керування повернулося — даємо повний час на хід
            s.auto, p.room.turn = False, ()
        s.misses = 0

    def _leave(self, p: Player, quiet: bool = False):
        self._unwait(p)
        room, p.room = p.room, None
        if room:
            i = next(i for i, s in enumerate(room.seats) if s.player is p and not s.left)
            if room.phase == "wait":
                del room.seats[i]
            else:
                room.seats[i].left = room.seats[i].auto = True
                room.turn = ()  # лишилась сама з ботами — годинник більше не потрібен
            if any(s.human for s in room.seats):
                self._show(room)
            else:
                self.rooms.pop(room.code, None)
        if not quiet:
            self._lobby(p)

    # ---------- партія ----------
    def _room(self, game: str, kind: str, seats: list[Seat]) -> Room:
        room = Room(secrets.token_hex(5), game, kind, seats, self.clock())
        self.rooms[room.code] = room
        for s in seats:
            if s.player:
                s.player.room = room
        return room

    def _start(self, room: Room):
        for s in room.seats:
            s.again, s.misses, s.auto, s.think_at = False, 0, False, 0
        room.game, room.turn = GAMES[room.game_name](len(room.seats), self.rng), ()
        self._show(room)

    def _again(self, p: Player):
        room = p.room
        room.seats[self._seat(p)].again = True
        keep = [s for s in room.seats if s.human or s.player is None]
        if len(keep) < 2:
            self._tell(p, {"t": "toast", "text": "Суперник пішов. Знайди нового"})
            return self._leave(p)
        if all(s.again for s in keep if s.human):
            room.seats = keep
            return self._start(room)
        self._show(room)

    def _move(self, room: Room, i: int, move):
        try:
            room.game.do(i, move)
        except (ValueError, KeyError, TypeError):
            pass  # натиснули двічі або стіл уже змінився: _show поверне справжній
        self._show(room)

    def _clock(self, room: Room):
        """Годинник ходу: перезапускаємо, щойно змінилось, кого чекаємо. Людина сама з ботами — без годинника."""
        g, now = room.game, self.clock()
        turn = (g.turn_key(),)
        if turn == room.turn:
            return
        room.turn = turn
        alone = sum(s.human for s in room.seats) < 2
        room.deadline = None if alone or g.over else now + getattr(g, "TURN_SEC", TURN_SEC)
        for i in g.actors():
            room.seats[i].think_at = now + self.rng.uniform(*getattr(g, "BOT_THINK", BOT_THINK))

    def _show(self, room: Room):
        room.touched = self.clock()
        if room.game:
            self._clock(room)
        for i, s in enumerate(room.seats):
            if s.human:
                self._tell(s.player, self._state(room, i))

    def _state(self, room: Room, me: int) -> dict:
        def seat(s: Seat):
            p = s.player
            name = s.bot_name if p is None else (p.name if room.kind == "friends" else "") or \
                (f"Сусід, черга {p.grp}" if p.grp else "Сусід")
            return {"name": name, "bot": p is None, "left": s.left, "auto": s.auto and not s.left,
                    "away": s.human and p.send is None, "again": s.again}

        left = None if room.deadline is None or room.phase != "play" else max(0, round(room.deadline - self.clock()))
        return {"t": "room", "code": room.code, "name": room.game_name, "kind": room.kind, "phase": room.phase, "me": me,
                "seats": [seat(s) for s in room.seats], "left": left,
                "turn_sec": getattr(GAMES[room.game_name], "TURN_SEC", TURN_SEC), "max": GAMES[room.game_name].MAX,
                "game": room.game.view(me) if room.game else None}

    # ---------- час ----------
    def tick(self):
        self._match()
        self._queue()
        for room in list(self.rooms.values()):
            try:
                self._step(room)
            except Exception:  # одна зламана партія не зупиняє решту
                log.exception("партія %s", room.code)
                self._close(room, "У партії сталася помилка, починай нову")

    def _match(self):
        now = self.clock()
        for a in list(self.waiting):
            rest = [w for w in self.waiting if w[0] is not a[0] and w[1] == a[1]]
            if not any(w[0] is a[0] for w in self.waiting) or not rest:
                continue
            b = next((w for w in rest if a[0].grp and w[0].grp == a[0].grp), None)
            if not b and now - a[2] >= SAME_GROUP_SEC:
                b = rest[0]
            if b:
                self._unwait(a[0])
                self._unwait(b[0])
                self._start(self._room(a[1], "match", [Seat(a[0]), Seat(b[0])]))

    def _step(self, room: Room):
        now = self.clock()
        here = any(s.human and s.player.send for s in room.seats)
        limit = {"wait": WAIT_SEC, "over": DONE_SEC, "play": EMPTY_SEC}[room.phase]
        if here and room.phase == "play":
            room.touched = now
        elif now - room.touched > limit:
            return self._close(room, "Партію закрито: надто довго нікого не було" if room.phase != "over" else "")
        if room.phase != "play" or not here:
            return  # усі зникли — партія чекає
        for i in sorted(room.game.actors()):
            s = room.seats[i]
            late = room.deadline is not None and now >= room.deadline
            if s.player is None or s.auto:
                if now < s.think_at:
                    continue
            elif late:
                s.misses += 1
                s.auto = s.misses >= MISSES
            else:
                continue
            think = room.game.think if not s.human else getattr(room.game, "idle", room.game.think)  # людина мовчить: за неї лише необхідне
            room.game.do(i, think(i))
            self._show(room)
            return  # по одному ходу за такт: люди мають устигнути побачити

    def _close(self, room: Room, why: str):
        self.rooms.pop(room.code, None)
        for s in room.seats:
            if s.human:
                s.player.room = None
                if why:
                    self._tell(s.player, {"t": "toast", "text": why})
                self._lobby(s.player)
                if not s.player.send:
                    self.players.pop(s.player.uid, None)
