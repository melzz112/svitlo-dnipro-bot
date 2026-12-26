"""Підкидний дурень, 36 карт, 2–4 гравці. Лише правила: без мережі, часу й імен.

Карта — рядок «ранг + масть»: 6S, TH, AC. Стіл — пари [чим ходять, чим побито або None].
Поки є небита карта, думає захисник; усе побито (або він бере) — решта підкидає чи пасує, у будь-якому порядку.
Кому підкинути нічого, того не чекаємо.
"""
import random

RANKS = "6789TJQKA"
SUITS = "SCHD"
HAND = 6
TABLE_MAX = 6


def rank(c: str) -> int:
    return RANKS.index(c[0])


class Durak:
    MIN, MAX = 2, 4

    def __init__(self, n: int, rng: random.Random | None = None):
        if not self.MIN <= n <= self.MAX:
            raise ValueError("players")
        rng = rng or random.SystemRandom()
        self.n = n
        self.deck = [r + s for r in RANKS for s in SUITS]  # беремо з кінця; [0] — козир, що лежить під колодою
        rng.shuffle(self.deck)
        self.trump = self.deck[0][1]
        self.hands = [[self.deck.pop() for _ in range(HAND)] for _ in range(n)]
        self.table: list[list] = []
        self.taking = False
        self.passed: set[int] = set()
        self.over, self.loser = False, None  # loser None після кінця — нічия
        self.last, self.bouts = None, 0  # чим скінчився попередній кін — для анімації
        lowest = [(min((rank(c) for c in h if c[1] == self.trump), default=99), i) for i, h in enumerate(self.hands)]
        self.attacker = min(lowest)[1] if min(lowest)[0] < 99 else rng.randrange(n)
        self.defender = self._next(self.attacker)

    # ---------- хто й що може ----------
    def _next(self, i: int) -> int:
        """Наступний за колом, у кого ще є карти."""
        for k in range(1, self.n + 1):
            if self.hands[(i + k) % self.n]:
                return (i + k) % self.n
        return i

    def _open(self) -> list[int]:
        return [k for k, (_, d) in enumerate(self.table) if d is None]

    def beats(self, d: str, a: str) -> bool:
        return rank(d) > rank(a) if d[1] == a[1] else d[1] == self.trump

    def _throws(self, i: int) -> list[str]:
        """Що гравець може підкинути: ранги зі столу, не більше шести пар і не більше, ніж карт у захисника."""
        if len(self.table) >= TABLE_MAX or len(self._open()) + 1 > len(self.hands[self.defender]):
            return []
        ranks = {c[0] for pair in self.table for c in pair if c}
        return [c for c in self.hands[i] if c[0] in ranks]

    def turn_key(self):
        return self.bouts, len(self.table), sum(1 for _, d in self.table if d), self.taking, tuple(sorted(self.actors()))

    def actors(self) -> set[int]:
        if self.over:
            return set()
        if not self.table:
            return {self.attacker}
        if self._open() and not self.taking:
            return {self.defender}
        return {i for i in range(self.n) if i != self.defender and i not in self.passed and self._throws(i)}

    def moves(self, i: int) -> list[dict]:
        if i not in self.actors():
            return []
        if not self.table:
            return [{"a": "play", "c": c} for c in self.hands[i]]
        if i == self.defender:
            return [{"a": "beat", "c": c, "on": k} for k in self._open() for c in self.hands[i]
                    if self.beats(c, self.table[k][0])] + [{"a": "take"}]
        return [{"a": "play", "c": c} for c in self._throws(i)] + [{"a": "pass"}]

    # ---------- хід ----------
    def do(self, i: int, move: dict):
        """ValueError — такого ходу зараз немає."""
        if move not in self.moves(i):
            raise ValueError("move")
        a = move["a"]
        if a == "play":
            self.hands[i].remove(move["c"])
            self.table.append([move["c"], None])
            self.passed.clear()
        elif a == "beat":
            self.hands[i].remove(move["c"])
            self.table[move["on"]][1] = move["c"]
        elif a == "take":
            self.taking = True
        else:
            self.passed.add(i)
        if self.table and not self.actors():
            self._end_bout()

    def _end_bout(self):
        a, d, took = self.attacker, self.defender, self.taking
        self.bouts += 1
        self.last = {"n": self.bouts, "took": took, "who": d, "table": self.table}
        if took:
            self.hands[d] += [c for pair in self.table for c in pair if c]
        self.table, self.taking, self.passed = [], False, set()
        order = [(a + k) % self.n for k in range(self.n)]
        order.remove(d)
        for i in order + [d]:  # добирає спершу той, хто ходив, захисник — останнім
            while self.deck and len(self.hands[i]) < HAND:
                self.hands[i].append(self.deck.pop())
        alive = [i for i, h in enumerate(self.hands) if h]
        if len(alive) <= 1:
            self.over, self.loser = True, alive[0] if alive else None
            return
        self.attacker = self._next(d) if took or not self.hands[d] else d
        self.defender = self._next(self.attacker)

    # ---------- що бачить гравець ----------
    def view(self, i: int) -> dict:
        """Чужих карт тут немає — лише кількість."""
        key = lambda c: (c[1] == self.trump, SUITS.index(c[1]), rank(c))  # noqa: E731
        return {"hand": sorted(self.hands[i], key=key), "counts": [len(h) for h in self.hands], "table": self.table,
                "deck": len(self.deck), "trump": self.trump, "trump_card": self.deck[0] if self.deck else None,
                "attacker": self.attacker, "defender": self.defender, "taking": self.taking,
                "actors": sorted(self.actors()), "moves": self.moves(i), "last": self.last,
                "over": self.over, "loser": self.loser}

    # ---------- бот ----------
    def think(self, i: int) -> dict:
        """Хід бота: бачить лише свої карти й стіл."""
        moves, hand, late = self.moves(i), self.hands[i], len(self.deck) <= 4

        def cost(c):
            return rank(c) + (20 if c[1] == self.trump else 0)

        plays = sorted((m for m in moves if m["a"] == "play"), key=lambda m: cost(m["c"]))
        if not self.table:  # перший хід: дешева карта, охочіше — та, що має пару
            def lead(m):
                c = m["c"]
                return cost(c) - (1.5 if c[1] != self.trump and sum(x[0] == c[0] for x in hand) > 1 else 0)
            return min(plays, key=lead)
        if i == self.defender:
            left, plan = set(hand), []
            for k in self._open():
                fit = min((c for c in left if self.beats(c, self.table[k][0])), key=cost, default=None)
                if fit is None:
                    return {"a": "take"}
                left.discard(fit)
                plan.append((fit, k))
            if not late and len(self.table) <= 2 and any(cost(c) >= 20 + RANKS.index("Q") for c, _ in plan):
                return {"a": "take"}  # старший козир на початку гри дорожчий за дві карти
            return {"a": "beat", "c": plan[0][0], "on": plan[0][1]}
        limit = 19 if late else RANKS.index("9" if self.taking else "Q")
        if plays and cost(plays[0]["c"]) <= limit:
            return plays[0]
        return {"a": "pass"}
