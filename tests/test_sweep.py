"""Обхід усіх вулиць: стан кожного будинку -> підсумок по всій групі і список адрес без світла."""
import asyncio
import json
import time
from datetime import datetime
from unittest.mock import patch

import db
import dtek_site
import handlers
import keyboards
import status
import sweep
from config import TZ

EM = "Екстренні відключення (Аварійне без застосування графіку погодинних відключень)"
ACC = "Аварійні ремонтні роботи"


def H(street, num, grp="17.1", sub="", end=""):
    return dtek_site.House(street, num, [grp], dtek_site.classify(sub) if sub else None, sub, "", end)


def run(coro):
    return asyncio.run(coro)


def test_summary_counts_whole_group_with_streets():
    async def go():
        await dtek_site.remember("вул. Всесвіту", [H("вул. Всесвіту", str(n), sub=EM, end="17:30 30.11.2026")
                                                   for n in range(1, 6)] + [H("вул. Всесвіту", "50")])
        await dtek_site.remember("вул. Гаражна", [H("вул. Гаражна", "2", sub=ACC, end="18:56 30.11.2026"),
                                                  H("вул. Гаражна", "3")])
        await dtek_site.remember("вул. Інша", [H("вул. Інша", "1", grp="13.1", sub=EM)])
        out = await dtek_site.group_summary()
        s = out["17.1"]
        assert (s["total"], s["off"], s["out"]) == (8, 5, 6)
        assert s["by_street"] == [("вул. Всесвіту", 5), ("вул. Гаражна", 1)]
        assert s["end"] == "18:56 30.11.2026"
        stored = json.loads(await db.kv_get("site_grp:17.1"))
        assert stored["out"] == 6 and stored["n_streets"] == 2
        now = datetime.now(TZ)
        line = await status._group_share("17.1", now, "🚨 Сайт ДТЕК")
        assert line.startswith("🚨 Сайт ДТЕК: 6 з 8 адрес")
        assert "вул. Всесвіту (5), вул. Гаражна (1)" in line and "та ще" not in line

    run(go())


def test_share_prefix_names_outage_kind():
    assert status.share_prefix({"out": 1210, "off": 0}) == "🚧 Аварії"  # самі аварії/ремонти
    assert status.share_prefix({"out": 6, "off": 5}) == "🚨 Екстрені"
    assert status.share_prefix(None) == "🚧 Аварії"


def test_share_line_mentions_rest_of_streets():
    async def go():
        for i in range(5):
            await dtek_site.remember(f"вул. {i}", [H(f"вул. {i}", "1", sub=EM)])
        await dtek_site.group_summary()
        line = await status._group_share("17.1", datetime.now(TZ))
        assert "та ще 2 вулиці" in line
        assert status._streets_word(5) == "вулиць" and status._streets_word(21) == "вулиця"

    run(go())


def test_apply_sees_streets_from_earlier_checks():
    """Наступна перевірка про іншу вулицю не «забуває» аварію на попередній — група рахується повністю."""
    async def go():
        await dtek_site.apply(dtek_site.Probe([H("вул. А", "1", sub=EM), H("вул. А", "2", sub=EM)]))
        await dtek_site.apply(dtek_site.Probe([H("вул. Б", "1"), H("вул. Б", "2")]))
        s = json.loads(await db.kv_get("site_grp:17.1"))
        assert (s["total"], s["off"]) == (4, 2)
        # сайт знову відповів по вулиці А — світло дали: стан замінюється, не накопичується
        await dtek_site.apply(dtek_site.Probe([H("вул. А", "1"), H("вул. А", "2")]))
        s = json.loads(await db.kv_get("site_grp:17.1"))
        assert (s["total"], s["off"], s["out"]) == (4, 0, 0)

    run(go())


def test_old_state_expires():
    async def go():
        await dtek_site.remember("вул. А", [H("вул. А", "1", sub=EM)])
        await db._exec("UPDATE site_houses SET ts=?", (int(time.time()) - dtek_site.DTEK_SWEEP_FRESH_SEC - 5,))
        assert await dtek_site.known_houses() == []

    run(go())


def test_sweep_walks_all_streets_hot_first():
    class FakeSession:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def houses(self, street, cache=True):
            calls.append(street)
            hs = [H(street, "1")]
            await dtek_site.remember(street, hs)
            return hs

    calls = []

    async def go():
        await db.upsert_streets(["вул. А", "вул. Б", "вул. Без будинків"])
        await db.save_houses("вул. А", [("1", ["17.1"], "")])
        await db.save_houses("вул. Б", [("1", ["17.1"], "")])
        with patch.object(dtek_site, "_Session", FakeSession):
            for _ in range(3):
                await sweep.step()
            assert calls == ["вул. А", "вул. Б", "вул. А"]  # вулиця без будинків ДТЕК пропускається, далі — нове коло
            assert (await sweep._state())["round"] == 1
            # на вулиці Б аварія, давно не перевіряли — вона першою, поза чергою
            await dtek_site.remember("вул. Б", [H("вул. Б", "1", sub=EM)])
            await db._exec("UPDATE site_houses SET ts=? WHERE street='вул. Б'", (int(time.time()) - 3600,))
            await sweep.step()
            assert calls[-1] == "вул. Б"
            assert await sweep.hot_streets() == []  # перевірили — світло є, більше не «гаряча»

    run(go())


def test_outages_list_and_button():
    houses = [H("вул. Всесвіту", n, sub=EM, end="17:30 30.11.2026") for n in ("10", "8", "9/А")] + \
             [H("вул. Гаражна", "2", sub=ACC, end="18:56 30.11.2026")]
    text = handlers.outages_text("17.1", houses, datetime(2026, 11, 30, 16, 5, tzinfo=TZ))
    assert "Всього <b>4</b> адрес на 2 вулицях" in text
    assert "📍 <b>вул. Всесвіту</b> — 3 буд. · екстрене до 17:30 30.11\n" in text
    assert "9/А" not in text  # лише вулиці, без номерів будинків
    assert "📍 <b>вул. Гаражна</b> — 1 буд. · аварійні ремонтні роботи до 18:56 30.11" in text
    assert text.index("Всесвіту") < text.index("Гаражна")
    many = [H(f"вул. Довга {i}", str(n), sub=EM) for i in range(500) for n in range(1, 6)]
    long = handlers.outages_text("17.1", many, datetime.now(TZ))
    assert len(long) < 4096 and "… і ще" in long
    assert "зі світлом" in handlers.outages_text("17.1", [], datetime.now(TZ))
    labels = [b.text for r in keyboards.now_kb(153).inline_keyboard for b in r]
    assert "🏠 Які адреси без світла (153)" in labels
    assert not any("Які адреси" in t for r in keyboards.now_kb().inline_keyboard for t in [b.text for b in r])
