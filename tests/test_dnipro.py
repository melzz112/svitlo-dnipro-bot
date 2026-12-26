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


def test_branches_need_the_whole_group():
    g = game()
    g.owner = {1: 0}
    assert g.moves(0) == [{"a": "roll"}]  # одна клітинка з двох — філій ще немає
    g.owner[3] = 1
    assert g.moves(0) == [{"a": "roll"}]
    g.owner[3] = 0
    assert {"a": "up", "c": 1} in g.moves(0) and {"a": "up", "c": 3} in g.moves(0)
    g.do(0, {"a": "up", "c": 1})
    assert g.level[1] == 1 and g.moves(0) == [{"a": "roll"}]  # одна філія за хід
    assert g.view(0)["rents"][1] == [20, 45, 110, 200, 310] and g.rent(1) == 110 and g.rent(3) == 2 * g.rents(3)[0]
    g.owner[3] = 1  # групу втрачено — філія не працює
    assert g.rent(1) == 20


def offer(**kw):
    return {"a": "offer", "to": 1, "give": [], "take": [], "sum": 0, **kw}


def test_trade_swaps_cells_and_money():
    g = game()
    g.owner = {1: 0, 3: 1, 5: 0}
    before = sum(g.cash)
    g.do(0, offer(give=[5], take=[3], sum=70))
    assert g.actors() == {1} and g.moves(0) == [] and g.view(1)["moves"] == [{"a": "yes"}, {"a": "no"}]
    with pytest.raises(ValueError):
        g.do(0, {"a": "roll"})
    g.do(1, {"a": "yes"})
    assert g.owner == {1: 0, 3: 0, 5: 1} and g.cash == [D.START_CASH - 70, D.START_CASH + 70] and sum(g.cash) == before
    assert g.actors() == {0} and {"a": "up", "c": 1} in g.moves(0)  # група зібрана — одразу можна філію
    g.do(0, offer(give=[1], sum=-50))
    g.do(1, {"a": "no"})
    assert g.owner[1] == 0 and not g.can_offer(0)  # дві пропозиції за хід
    with pytest.raises(ValueError):
        g.do(0, offer(give=[1], sum=-50))


@pytest.mark.parametrize("bad", [
    {}, {"give": [1]}, {"take": [3]}, {"sum": 50}, {"give": [3], "take": [1]}, {"give": [1, 1], "take": [3]}, {"give": [1], "take": [6]},
    {"take": [3], "sum": 1501}, {"give": [1], "sum": -1501}, {"to": 0, "give": [1], "take": [3]}, {"to": 5, "give": [1], "take": [3]},
    {"to": -1, "give": [1], "take": [3]}, {"to": True, "give": [1], "take": [3]}, {"give": [1], "take": [3], "sum": 1.5}, {"give": [1], "take": [3], "sum": True},
    {"give": "1", "take": [3]}, {"give": [[1]], "take": [3]}, {"give": None, "take": [3]}, {"give": [21], "take": [3]}])
def test_bad_offers_refused(bad):
    g = game()
    g.owner, g.level[21] = {1: 0, 3: 1, 21: 0, 22: 0, 24: 0}, 1
    with pytest.raises((ValueError, TypeError)):
        g.do(0, offer(**bad))
    with pytest.raises(ValueError):  # зібрана група з філією не міняється ні цілою, ні частинами
        g.do(0, offer(give=[22], take=[3]))
    assert g.offer is None and g.steps == 0 and g.cash == [D.START_CASH] * 2


def test_offer_only_before_own_roll():
    g = game(1, 2)
    g.owner = {5: 0, 6: 1}
    with pytest.raises(ValueError):
        g.do(1, {**offer(give=[6], take=[5]), "to": 0})
    g.do(0, {"a": "roll"})
    assert g.phase == "buy"
    with pytest.raises(ValueError):
        g.do(0, offer(give=[5], take=[6]))


def test_bot_trades_sensibly_and_silent_person_never_does():
    g = game()
    g.owner = {15: 0, 17: 0, 18: 1, 21: 1, 22: 1, 24: 0}  # кожному бракує однієї клітинки до групи
    o = g.think(0)
    swap = g.owner | {c: 1 for c in o["give"]} | {c: 0 for c in o["take"]}
    assert o["a"] == "offer" and (swap[15] == swap[17] == swap[18] or swap[21] == swap[22] == swap[24])
    assert g.idle(0) == {"a": "roll"}
    g.do(0, o)
    assert g.think(1) == {"a": "yes"} and g.idle(1) == {"a": "no"}
    g.do(1, {"a": "no"})
    assert g.think(0) == {"a": "roll"}  # відмовили — не набридаємо
    g = game()
    g.owner = {15: 0, 17: 0, 18: 1}
    g.do(0, offer(take=[18], sum=100))  # групу за копійки не віддає
    assert g.think(1) == {"a": "no"}


def test_lap_pays():
    g = game()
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
            i = next(iter(g.actors()))
            ms = g.moves(i)
            assert ms and all(not g.moves(j) for j in range(n) if j != i)
            m = g.think(i) if (s + i) % 2 else g.rng.choice(ms)
            assert m in ms or m["a"] == "offer" and g.can_offer(i)
            g.do(i, m)
            assert g.phase == "debt" or all(c >= 0 for c in g.cash)
        assert g.over and not g.out[g.winner]


def test_foreign_moves_refused():
    g = game()
    for i, m in ((1, {"a": "roll"}), (0, {"a": "buy"}), (0, None), (0, {"a": "up", "c": 1}), (0, [])):
        with pytest.raises(ValueError):
            g.do(i, m)
