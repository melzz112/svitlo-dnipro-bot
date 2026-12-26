"""«Дніпрополія»: гроші сходяться, партія завжди закінчується, темрява й борги працюють."""
import json
import random
import re
from pathlib import Path

import pytest

from games import dnipro as D


class Dice(random.Random):
    """Кубики й новини за замовленням."""
    def __init__(self, *rolls):
        super().__init__(1)
        self.rolls = list(rolls)

    def randint(self, a, b):
        return self.rolls.pop(0) if self.rolls else super().randint(a, b)


def game(*rolls, n=2):
    g = D.Dnipro(n, Dice(*rolls))
    g.turn = g.first = 0
    return g


def test_board():
    assert len(D.CELLS) == 40 and len(D.STREETS) == 28 and D.CELLS[D.DARK_AT][0] == "dark" and D.CELLS[D.GO_DARK][0] == "go_dark"
    sizes = [sum(D.CELLS[c][2] == a for c in D.STREETS) for a in range(len(D.AREAS))]
    assert sizes == [2, 3, 3, 3, 3, 3, 3, 2, 4, 2]


def test_every_cell_has_a_picture():
    """Порядок картинок у logos.py і dnipro.js має збігатися, і картинка є для кожної клітинки."""
    root = Path(__file__).resolve().parents[1]
    js, art = ((root / f).read_text(encoding="utf-8") for f in ("games/static/dnipro.js", "scripts/art/logos.py"))
    names = {}
    for k in ("WIDE", "TALL", "NOOK"):
        names[k] = json.loads(re.search(rf"const {k} = (\[.*?\]);", js)[1])
        assert names[k] == re.findall(r'^    "(.+?)": ', art.split(f"\n{k} = {{")[1].split("\n}")[0], re.M)
    for i, (kind, title, *_) in enumerate(D.CELLS):
        where = "NOOK" if i in (0, 7, 20, 27) else "TALL" if i < 7 or 20 < i < 27 else "WIDE"
        assert (title if kind == "street" else kind) in names[where], title


def test_buy_rent_and_double_rent():
    g = game(1, 2)
    g.do(0, {"a": "roll"})
    assert g.phase == "buy" and D.CELLS[3][1] == "COMFY"
    g.do(0, {"a": "buy"})
    assert g.cash[0] == D.START_CASH - 110 and g.turn == 1
    g.rng.rolls = [2, 1]
    one = g.rent(3)
    g.do(1, {"a": "roll"})
    assert g.cash == [D.START_CASH - 110 + one, D.START_CASH - one]
    g.owner[1] = 0
    assert g.full(3) and g.rent(3) == 2 * one
    g.area_dark[0] = 99
    assert g.rent(3) == 0


def test_transport_and_meters():
    g = game(1, 3)
    g.owner = {4: 1, 14: 1, 11: 1}
    g.do(0, {"a": "roll"})
    assert g.cash == [D.START_CASH - 60, D.START_CASH + 60]  # двоє перевезень в одних руках
    assert not any(m["a"] == "up" for m in g.moves(1))  # рівнів там немає
    g.dice = [5, 4]
    assert g.rent(11) == 36
    g.owner[29] = 1
    assert g.rent(11) == 90
    g.owner |= {25: 1, 35: 1}
    assert g.rent(4) == 240 and g.view(0)["full"] == [] and g.view(0)["rents"][11] == [4, 10]


def test_lap_pays_and_upgrade_once_per_turn():
    g = game()
    g.owner = {1: 0, 3: 0}
    assert {"a": "up", "c": 1} in g.moves(0)
    g.do(0, {"a": "up", "c": 1})
    assert g.level[1] == 1 and all(m["a"] == "roll" for m in g.moves(0))
    g.pos[0], g.rng.rolls, cash = 37, [4, 6], g.cash[0]  # клітинка 7 — «Без світла», просто стоїмо
    g.do(0, {"a": "roll"})
    assert g.pos[0] == D.DARK_AT and g.cash[0] == cash + D.LAP and not g.dark[0]


def test_outage_cell_and_ways_out():
    for way in ("pay", "gen", "wait"):
        g = game(1, 2)
        g.pos[0], g.gen[0] = D.GO_DARK - 3, 1
        g.do(0, {"a": "roll"})
        assert g.dark[0] and g.pos[0] == D.DARK_AT and g.turn == 1
        g.turn = 0
        g.do(0, {"a": way})
        assert not g.dark[0] and (g.turn == 1) == (way == "wait")


def test_debt_sells_then_bankrupt():
    g = game(1, 2)
    g.owner, g.cash = {3: 1, 25: 0}, [5, 500]
    g.do(0, {"a": "roll"})
    assert g.phase == "debt" and g.moves(0) == [{"a": "sell", "c": 25}]
    g.do(0, {"a": "sell", "c": 25})
    assert g.cash[0] > 0 and not g.out[0] and g.turn == 1
    g = game(1, 2)
    g.owner, g.cash = {3: 1}, [5, 500]
    g.do(0, {"a": "roll"})
    assert g.out[0] and g.over and g.winner == 1


def test_outage_news_lasts_a_round():
    g = game(1, 2, n=3)
    g.pos[0] = 6  # далі «Новини»
    g.deck = [("outage", 0)]
    g.do(0, {"a": "roll"})
    assert len(g.area_dark) == 1
    g.turns += 3
    g._next()
    assert not g.area_dark


@pytest.mark.parametrize("n", [2, 3, 4])
def test_random_games_always_end(n):
    for s in range(60):
        g = D.Dnipro(n, random.Random(s))
        for k in range(3000):
            if g.over:
                break
            i = g.turn
            ms = g.moves(i)
            assert ms and all(not g.moves(j) for j in range(n) if j != i)
            m = g.think(i) if (s + i) % 2 else g.rng.choice(ms)
            assert m in ms
            g.do(i, m)
            assert g.phase == "debt" or all(c >= 0 for c in g.cash)
        assert g.over and not g.out[g.winner]


def test_foreign_moves_refused():
    g = game()
    for i, m in ((1, {"a": "roll"}), (0, {"a": "buy"}), (0, None), (0, {"a": "up", "c": 1}), (0, [])):
        with pytest.raises(ValueError):
            g.do(i, m)
