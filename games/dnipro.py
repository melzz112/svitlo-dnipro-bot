"""«Дніпрополія»: коротка економічна гра на 2–4. Компанії й місця Дніпра, оренда, новини й відключення.

Коло з 40 полів. Кинув — купив, заплатив або витяг новину. Уся група в одних руках — оренда подвоюється, компанії можна
покращувати (до 3 рівнів). Транспорт і комунальні без рівнів: там оренда росте з кількістю. Група без світла оренди не приносить.
Після ROUNDS кіл або коли лишився один — рахуємо статки. Події гри — коди з числами, слова додає клієнт.
"""
import random

START_CASH, LAP, ROUNDS, OUT_COST = 1500, 200, 20, 100
DARK_AT, GO_DARK = 7, 27
RENT = (1, 2.5, 4.5, 7)  # множник оренди за рівнем
TRANSPORT, UTIL = 8, 9  # групи без рівнів
RIDE = (30, 60, 120, 240)  # оренда транспорту: скільки його в господаря
METER = (4, 10)  # комунальні: сума кубиків на стільки, якщо служба одна або обидві
# (вид, назва, група, ціна); street — усе, що можна купити
_NEWS = ("news", "Новини", None, 0)
CELLS = [
    ("start", "Старт", None, 0),
    ("street", "АЛЛО", 0, 100), _NEWS, ("street", "COMFY", 0, 110), ("street", "Трамвай", 8, 180),
    ("street", "Парк Шевченка", 1, 130), ("street", "Монастирський острів", 1, 130),
    ("dark", "Без світла", None, 0),
    ("street", "Набережна", 1, 150), _NEWS, ("street", "Цирк", 2, 160), ("street", "ДТЕК", 9, 150), ("street", "Оперний театр", 2, 160),
    ("street", "Дніпро-Арена", 2, 180), ("street", "Метро", 8, 180), ("street", "EVA", 3, 200), _NEWS, ("street", "VARUS", 3, 200),
    ("street", "АТБ", 3, 220), ("bill", "Рахунок за світло", None, 100),
    ("park", "Парк Глоби", None, 0),
    ("street", "Озерка", 4, 240), ("street", "Караван", 4, 240), _NEWS, ("street", "МОСТ-Сіті", 4, 260), ("street", "Вокзал", 8, 180),
    ("street", "Готель «Парус»", 5, 280),
    ("go_dark", "Відключення", None, 0),
    ("street", "Axelhof", 5, 280), ("street", "Водоканал", 9, 150), ("street", "Гранд Готель Україна", 5, 300), _NEWS,
    ("street", "Алюмаш", 6, 320), ("street", "ЮМЗ", 6, 320), ("street", "Інтерпайп", 6, 340), ("street", "Аеропорт", 8, 180), _NEWS,
    ("street", "КБ «Південне»", 7, 360), ("bill", "Рахунок за світло", None, 100), ("street", "Південмаш", 7, 400),
]
STREETS = [i for i, c in enumerate(CELLS) if c[0] == "street"]
AREAS = ["Техніка", "Прогулянки", "Дозвілля", "Магазини", "Торгівля", "Готелі", "Заводи", "Космос", "Транспорт", "Комунальні"]
# (код, гроші); outage — темно в районі на коло, start — на «Старт», gen — генератор
NEWS = [("early", 100), ("recalc", 80), ("cashback", 60), ("neighbour", 120), ("bulbs", -60), ("powerbank", -80),
        ("lift", -50), ("stabilizer", -100), ("outage", 0), ("outage", 0), ("start", 0), ("gen", 0)]


class Dnipro:
    MIN, MAX = 2, 4
    TURN_SEC = 45
    BOT_THINK = (2.2, 3.0)  # клієнт устигає показати кубики й фішку

    def __init__(self, n: int, rng: random.Random | None = None):
        if not self.MIN <= n <= self.MAX:
            raise ValueError("players")
        self.rng, self.n = rng or random.SystemRandom(), n
        self.cash, self.pos, self.dark = [START_CASH] * n, [0] * n, [False] * n
        self.gen, self.out = [0] * n, [False] * n  # генератори; хто збанкрутував
        self.owner: dict[int, int] = {}
        self.level = {c: 0 for c in STREETS}
        self.area_dark: dict[int, int] = {}  # район -> на чиєму ході знову дадуть світло (лічильник ходів)
        self.turn, self.round, self.turns = self.rng.randrange(n), 1, 0
        self.first = self.turn
        self.phase, self.dice, self.doubles, self.upped = "roll", None, 0, False
        self.over, self.winner, self.steps = False, None, 0
        self.log: list[dict] = []
        self.deck: list = []

    # ---------- рахунки ----------
    def up_cost(self, c: int) -> int:
        return CELLS[c][3] // 2

    def sell_price(self, c: int) -> int:
        return (CELLS[c][3] + self.level[c] * self.up_cost(c)) // 2

    def full(self, c: int) -> bool:
        """Увесь район в одних руках."""
        return c in self.owner and all(self.owner.get(s) == self.owner[c] for s in STREETS if CELLS[s][2] == CELLS[c][2])

    def rent(self, c: int) -> int:
        """Скільки платить той, хто щойно став сюди (комунальним — за останнім кидком)."""
        area = CELLS[c][2]
        if area in self.area_dark:
            return 0
        if area < TRANSPORT:
            return self.rent_at(c, self.level[c])
        have = sum(self.owner.get(s) == self.owner.get(c) for s in STREETS if CELLS[s][2] == area) if c in self.owner else 1
        return RIDE[have - 1] if area == TRANSPORT else METER[have - 1] * sum(self.dice or (0, 0))

    def rents(self, c: int) -> list[int]:
        """Рядки картки: за рівнями, а в транспорту й комунальних — за кількістю."""
        area = CELLS[c][2]
        return list(RIDE if area == TRANSPORT else METER) if area >= TRANSPORT else [self.rent_at(c, k) for k in range(4)]

    def rent_at(self, c: int, level: int) -> int:
        return round(CELLS[c][3] * .22 * RENT[level] * (2 if self.full(c) else 1) / 5) * 5

    def worth(self, i: int) -> int:
        return self.cash[i] + sum(CELLS[c][3] + self.level[c] * self.up_cost(c) for c, o in self.owner.items() if o == i)

    def _say(self, k: str, i: int, **kw):
        self.log.append({"n": self.steps, "k": k, "i": i, **kw})
        del self.log[:-40]

    # ---------- ходи ----------
    def actors(self) -> set[int]:
        return set() if self.over else {self.turn}

    def turn_key(self):
        return self.steps

    def moves(self, i: int) -> list[dict]:
        if i not in self.actors():
            return []
        mine = sorted(c for c, o in self.owner.items() if o == i)
        if self.phase == "debt":
            return [{"a": "sell", "c": c} for c in mine]
        if self.phase == "buy":
            return [{"a": "buy"}, {"a": "skip"}]
        out = []
        if self.dark[i]:
            if self.cash[i] >= OUT_COST:
                out.append({"a": "pay"})
            if self.gen[i]:
                out.append({"a": "gen"})
            out.append({"a": "wait"})
        else:
            out.append({"a": "roll"})
        if not self.upped:
            out += [{"a": "up", "c": c} for c in mine if CELLS[c][2] < TRANSPORT and self.level[c] < 3 and self.cash[i] >= self.up_cost(c)]
        return out

    def do(self, i: int, move: dict):
        if move not in self.moves(i):
            raise ValueError("move")
        self.steps += 1
        a = move["a"]
        if a == "roll":
            self._roll(i)
        elif a == "buy":
            c = self.pos[i]
            self.cash[i] -= CELLS[c][3]
            self.owner[c] = i
            self._say("buy", i, c=c, sum=CELLS[c][3])
            self._done(i)
        elif a == "skip":
            self._done(i)
        elif a == "up":
            c = move["c"]
            self.cash[i] -= self.up_cost(c)
            self.level[c] += 1
            self.upped = True
            self._say("up", i, c=c, sum=self.up_cost(c))
        elif a == "sell":
            c = move["c"]
            self.cash[i] += self.sell_price(c)
            self._say("sell", i, c=c, sum=self.sell_price(c))
            self._free(c)
            self._settle(i)
        elif a in ("pay", "gen"):
            if a == "pay":
                self.cash[i] -= OUT_COST
            else:
                self.gen[i] -= 1
            self.dark[i] = False
            self._say("out_" + a, i, sum=OUT_COST)
        else:  # перечекати
            self.dark[i] = False
            self._say("wait", i)
            self._next()

    def _free(self, c: int):
        del self.owner[c]
        self.level[c] = 0

    def _roll(self, i: int):
        self.dice = [self.rng.randint(1, 6), self.rng.randint(1, 6)]
        double = self.dice[0] == self.dice[1]
        self.doubles = self.doubles + 1 if double else 0
        self._say("roll", i, dice=self.dice)
        if self.doubles == 3:  # третій дубль поспіль вибиває автомат
            self._say("fuse", i)
            return self._into_dark(i)
        self._go(i, self.pos[i] + sum(self.dice))

    def _go(self, i: int, to: int):
        if to >= len(CELLS):
            self.cash[i] += LAP
            self._say("lap", i, sum=LAP)
        self.pos[i] = c = to % len(CELLS)
        kind, _, _, price = CELLS[c]
        if kind == "street":
            who = self.owner.get(c)
            if who is None and self.cash[i] >= price:
                self.phase = "buy"
                return
            if who is not None and who != i:
                rent = self.rent(c)
                if rent:
                    self._pay(i, rent, who)
                self._say("rent" if rent else "no_rent", i, c=c, to=who, sum=rent)
        elif kind == "bill":
            self._pay(i, price)
            self._say("bill", i, sum=price)
        elif kind == "news":
            if self._news(i):
                return
        elif kind == "go_dark":
            return self._into_dark(i)
        self._settle(i)

    def _news(self, i: int) -> bool:
        """True — хід уже завершено новиною (перехід на «Старт»)."""
        if not self.deck:
            self.deck = NEWS[:]
            self.rng.shuffle(self.deck)
        code, money = self.deck.pop()
        area = self.rng.randrange(len(AREAS)) if code == "outage" else None
        self._say("news", i, code=code, sum=money, area=area)
        if code == "outage":
            self.area_dark[area] = self.turns + sum(not x for x in self.out)
        elif code == "gen":
            self.gen[i] += 1
        elif code == "start":
            self._go(i, len(CELLS))
            return True
        elif money > 0:
            self.cash[i] += money
        else:
            self._pay(i, -money)
        return False

    def _pay(self, i: int, sum_: int, to: int | None = None):
        """Кредитор отримує одразу; якщо в боржника мінус — він продає вулиці (або банкрутує) у _settle."""
        self.cash[i] -= sum_
        if to is not None:
            self.cash[to] += sum_

    def _into_dark(self, i: int):
        self.pos[i], self.dark[i], self.doubles = DARK_AT, True, 0
        self._say("dark", i)
        self._next()

    def _settle(self, i: int):
        if self.cash[i] < 0:
            if any(o == i for o in self.owner.values()):
                self.phase = "debt"
                return
            self.out[i], self.cash[i], self.doubles = True, 0, 0
            self._say("bankrupt", i)
        self._done(i)

    def _done(self, i: int):
        if self.doubles and not self.out[i]:  # дубль — ще кидок
            self.phase = "roll"
            return
        self._next()

    def _next(self):
        alive = [k for k in range(self.n) if not self.out[k]]
        self.phase, self.doubles, self.upped = "roll", 0, False
        self.turns += 1
        for area in [a for a, t in self.area_dark.items() if self.turns > t]:
            del self.area_dark[area]
            self._say("lit", self.turn, area=area)
        before = self.turn
        for k in range(1, self.n + 1):
            nxt = (before + k) % self.n
            if (before + k - self.first) % self.n == 0:
                self.round += 1
            if not self.out[nxt]:
                break
        self.turn = nxt
        if len(alive) == 1 or self.round > ROUNDS:
            self.over, self.round = True, min(self.round, ROUNDS)
            self.winner = max(alive, key=self.worth)

    def view(self, i: int) -> dict:
        return {"cells": CELLS, "areas": AREAS, "cash": self.cash, "worth": [self.worth(k) for k in range(self.n)],
                "pos": self.pos, "dark": self.dark, "gen": self.gen, "out": self.out, "owner": self.owner, "level": self.level,
                "rent": {c: self.rent(c) for c in STREETS}, "rents": {c: self.rents(c) for c in STREETS},
                "full": [c for c in STREETS if CELLS[c][2] < TRANSPORT and self.full(c)],
                "up_cost": {c: self.up_cost(c) for c in STREETS}, "sell": {c: self.sell_price(c) for c in self.owner},
                "area_dark": sorted(self.area_dark), "phase": self.phase, "dice": self.dice, "turn": self.turn,
                "round": self.round, "rounds": ROUNDS, "steps": self.steps, "log": self.log[-14:], "actors": sorted(self.actors()),
                "moves": self.moves(i), "over": self.over, "winner": self.winner, "out_cost": OUT_COST}

    # ---------- бот ----------
    def think(self, i: int) -> dict:
        moves, cash = self.moves(i), self.cash[i]
        kinds = {m["a"] for m in moves}
        if self.phase == "debt":  # продаємо найдешевше з того, що закриває борг; цілі райони — останніми
            enough = [m for m in moves if cash + self.sell_price(m["c"]) >= 0] or moves
            return min(enough, key=lambda m: (self.full(m["c"]), self.sell_price(m["c"])))
        if self.phase == "buy":
            c = self.pos[i]
            area = [s for s in STREETS if CELLS[s][2] == CELLS[c][2]]
            wanted = sum(self.owner.get(s) == i for s in area) or any(self.owner.get(s) not in (None, i) for s in area)
            return {"a": "buy"} if cash - CELLS[c][3] >= (60 if wanted else 160) else {"a": "skip"}
        ups = [m for m in moves if m["a"] == "up" and cash - self.up_cost(m["c"]) >= 260]
        if ups:
            return max(ups, key=lambda m: (self.full(m["c"]), self.rent(m["c"])))
        if "roll" in kinds:
            return {"a": "roll"}
        if "gen" in kinds:
            return {"a": "gen"}
        return {"a": "pay"} if "pay" in kinds and cash > 450 and self.round < 10 else {"a": "wait"}
