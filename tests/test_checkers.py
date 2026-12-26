"""Шашки: ходи, обов'язкове биття, дамки, кінець партії."""
import random
import time

import pytest

from games import checkers as C


def sq(name):
    return (8 - int(name[1])) * 8 + "abcdefgh".index(name[0])


def board(**men):
    b = ["."] * 64
    for s, p in men.items():
        b[sq(s)] = p
    return b


def paths(b, side):
    return sorted([[f"{'abcdefgh'[n % 8]}{8 - n // 8}" for n in p] for p, _ in C.legal(b, side)])


def table(b, turn_side="w"):
    g = C.Checkers(2, random.Random(1))
    g.board, g.white, g.turn = b, 0, 0 if turn_side == "w" else 1
    g._legal = C.legal(b, turn_side)
    return g


def test_opening_has_seven_moves_and_white_starts():
    g = C.Checkers(2, random.Random(1))
    assert g.actors() == {g.white} and len(g.moves(g.white)) == 7 and g.moves(1 - g.white) == []


def test_capture_is_mandatory_goes_on_and_works_backwards():
    assert paths(board(c3="w", g1="w", d4="b", f4="b"), "w") == [["c3", "e5", "g3"]]


def test_man_becomes_king_in_flight_and_keeps_beating():
    b = board(b6="w", c7="b", f6="b")  # на d8 стає дамкою і б'є f6 здалеку
    assert paths(b, "w") == [["b6", "d8", "g5"], ["b6", "d8", "h4"]]
    g = table(b)
    g.do(0, g.moves(0)[0])
    assert "W" in g.board and g.over and g.winner == 0


def test_king_flies_and_must_land_where_it_can_go_on():
    assert paths(board(a1="W", c3="b", g5="b"), "w") == [["a1", "f6", "h4"]]
    assert ["a1", "h8"] in paths(board(a1="W"), "w")
    assert ["a1", "d4"] not in paths(board(a1="W", b2="b", c3="b"), "w")  # дві поспіль не перестрибнути


def test_same_piece_is_not_taken_twice():
    for p, x in C.captures(board(d2="W", c3="b", c5="b", e5="b", f4="b"), "w"):
        assert len(x) == len(set(x))


def test_foreign_and_wrong_moves_are_refused():
    g = C.Checkers(2, random.Random(1))
    w = g.white
    for i, m in ((1 - w, g.moves(w)[0]), (w, {"a": "go", "p": [0, 1]}), (w, None), (w, {"a": "go"}), (w, {"a": "go", "p": "x"})):
        with pytest.raises(ValueError):
            g.do(i, m)


def test_blocked_side_loses():
    g = table(board(a3="b", b2="w", c1="w", h2="w", a1="w"), "w")
    g.do(0, {"a": "go", "p": [sq("h2"), sq("g3")]})
    assert g.over and g.winner == 0  # чорній a3 ходити нікуди


def test_kings_only_is_a_draw():
    g = table(board(a1="W", h2="B", c1="W"))
    for _ in range(200):
        if g.over:
            break
        g.do(g.turn, g.rng.choice(g.moves(g.turn)))
    assert g.over


def test_bot_beats_random_and_is_quick(monkeypatch):
    monkeypatch.setattr(C, "THINK_SEC", .01)
    won = 0
    for s in range(6):
        g = C.Checkers(2, random.Random(s))
        while not g.over:
            g.do(g.turn, g.think(g.turn) if g.turn == 0 else g.rng.choice(g.moves(g.turn)))
        won += g.winner == 0
    assert won >= 5
    monkeypatch.undo()
    t = time.perf_counter()
    C.Checkers(2, random.Random(1)).think(0)
    assert time.perf_counter() - t < 1
