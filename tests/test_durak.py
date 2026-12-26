"""Дурень: правила й бот. Повні партії — на випадкових ходах і на ботах."""
import random

import pytest

from games.durak import RANKS, SUITS, Durak

ALL = sorted(r + s for r in RANKS for s in SUITS)


def table(hands, trump="S", deck=(), attacker=0, defender=1):
    """Заданий стан замість випадкової роздачі."""
    g = Durak(len(hands), random.Random(1))
    g.hands, g.deck, g.trump = [list(h) for h in hands], list(deck), trump
    g.attacker, g.defender = attacker, defender
    return g


def play(c):
    return {"a": "play", "c": c}


@pytest.mark.parametrize("n", [2, 3, 4])
@pytest.mark.parametrize("bots", [True, False])
def test_every_game_ends_and_keeps_all_cards(n, bots):
    for seed in range(60):
        rng = random.Random(seed)
        g, gone, seen = Durak(n, rng), [], 0
        for _ in range(3000):
            if g.over:
                break
            i = rng.choice(sorted(g.actors()))
            g.do(i, g.think(i) if bots else rng.choice(g.moves(i)))
            if g.last and g.last["n"] != seen:
                seen = g.last["n"]
                if not g.last["took"]:
                    gone += [c for pair in g.last["table"] for c in pair if c]
            on_table = [c for pair in g.table for c in pair if c]
            assert sorted(sum(g.hands, []) + g.deck + on_table + gone) == ALL
        assert g.over and sum(bool(h) for h in g.hands) <= 1 and not g.deck


def test_lowest_trump_goes_first():
    for seed in range(30):
        g = Durak(3, random.Random(seed))
        low = [min((RANKS.index(c[0]) for c in h if c[1] == g.trump), default=99) for h in g.hands]
        if min(low) < 99:
            assert g.attacker == low.index(min(low))


def test_beating_rules():
    g = table([["6H"], ["7H"]], trump="S")
    assert g.beats("7H", "6H") and not g.beats("6H", "7H")
    assert g.beats("6S", "AH") and not g.beats("AD", "6H") and not g.beats("6S", "7S")


def test_beaten_defender_attacks_next():
    g = table([["6H", "KD"], ["7H", "QD"]])
    g.do(0, play("6H"))
    assert g.actors() == {1}
    g.do(1, {"a": "beat", "c": "7H", "on": 0})  # підкинути нічого — кін скінчився сам
    assert not g.table and g.last["took"] is False and g.attacker == 1 and g.defender == 0


def test_take_skips_turn_and_lets_others_add():
    g = table([["6H", "6D", "KD"], ["9C", "8C", "JC"], ["6C", "AD"]])
    g.do(0, play("6H"))
    g.do(1, {"a": "take"})
    assert g.actors() == {0, 2}
    g.do(2, play("6C"))
    g.do(0, {"a": "pass"})  # у другого шісток більше нема
    assert sorted(g.hands[1]) == ["6C", "6H", "8C", "9C", "JC"] and g.attacker == 2 and g.defender == 0


def test_cannot_throw_more_than_defender_holds():
    g = table([["6H", "6D", "KD"], ["9C"]])
    g.do(0, play("6H"))
    g.do(1, {"a": "take"})
    assert g.last["took"] and "6D" in g.hands[0]  # одна карта в захисника — друга вже не лізе


def test_foreign_and_impossible_moves_are_rejected():
    g = table([["6H", "KD"], ["7H", "QD"]])
    for i, m in ((1, play("7H")), (0, play("7H")), (0, {"a": "take"}), (0, {"a": "x"}), (0, {})):
        with pytest.raises(ValueError):
            g.do(i, m)
    g.do(0, play("6H"))
    with pytest.raises(ValueError):
        g.do(1, {"a": "beat", "c": "QD", "on": 0})


def test_last_with_cards_loses_and_draw():
    g = table([["6H"], ["7H", "QD"]])
    g.do(0, play("6H"))
    g.do(1, {"a": "beat", "c": "7H", "on": 0})
    assert g.over and g.loser == 1
    g = table([["6H"], ["7H"]])
    g.do(0, play("6H"))
    g.do(1, {"a": "beat", "c": "7H", "on": 0})
    assert g.over and g.loser is None


def test_view_hides_other_hands():
    g = Durak(3, random.Random(3))
    seen = str(g.view(0))
    assert all(c not in seen for c in g.hands[1] + g.hands[2])
    assert all(c not in seen for c in g.deck[1:])
