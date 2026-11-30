"""Обхід усіх вулиць Дніпра на сайті ДТЕК — щоб «Зараз» показував відключення по всіх адресах групи.

Фонова задача бота: одна вулиця раз на DTEK_SWEEP_PAUSE_SEC (запит getHomeNum з кешованим csrf, як у
перевірці вулиць підписників), по колу за id з довідника. Перед черговою вулицею — «гарячі»: де зараз
екстрене чи аварія, якщо їх не перевіряли довше DTEK_SWEEP_HOT_SEC (щоб швидко побачити, що світло дали).
Стан будинків пише _Session.houses -> site_houses; раз на хвилину — підсумок по групах (kv site_grp:*).
Сайт відмовив — спільна пауза DTEK_BACKOFF_SEC (dtek_http), обхід просто чекає. Пушів групам обхід не шле:
лише показує («Зараз», «Які адреси без світла»); пуші — як і раніше, з перевірки вулиць підписників.
"""
import asyncio
import json
import logging
import time

import db
import dtek_http
import dtek_site
from config import DTEK_SWEEP_ENABLED, DTEK_SWEEP_HOT_SEC, DTEK_SWEEP_PAUSE_SEC

log = logging.getLogger(__name__)

KEY = "sweep"  # {"cursor": id останньої вулиці, "round": коло, "round_started": ts, "last_round_sec": ...}
SUMMARY_EVERY = 60
MAX_HOT = 40  # гарячих вулиць за раз (решта — наступного разу)


async def _state() -> dict:
    return json.loads(await db.kv_get(KEY) or "{}")


async def _next_street(cursor: int) -> tuple[int, str] | None:
    """Наступна вулиця з будинками ДТЕК (у довіднику) після cursor; кінець — None (нове коло)."""
    rows = await db._all(
        "SELECT s.id, s.raw_name FROM dtek_streets s WHERE s.id > ? AND EXISTS "
        "(SELECT 1 FROM dtek_houses h WHERE h.street_id=s.id AND h.operator='dtek') ORDER BY s.id LIMIT 1", (cursor,))
    return (rows[0]["id"], rows[0]["raw_name"]) if rows else None


async def hot_streets(now: float | None = None) -> list[str]:
    """Вулиці, де за останнім станом немає світла (не за графіком), і їх давно не перевіряли."""
    now = now or time.time()
    kinds = ",".join("?" * len(dtek_site.OUT_KINDS))
    rows = await db._all(
        f"SELECT street, MAX(ts) t FROM site_houses WHERE kind IN ({kinds}) GROUP BY street ORDER BY t",
        dtek_site.OUT_KINDS)
    return [r["street"] for r in rows if now - r["t"] >= DTEK_SWEEP_HOT_SEC][:MAX_HOT]


async def pick() -> tuple[str, int | None]:
    """-> (вулиця, новий курсор або None для гарячої)."""
    if hot := await hot_streets():
        return hot[0], None
    st = await _state()
    nxt = await _next_street(st.get("cursor", 0))
    if nxt is None:  # коло завершене — починаємо нове
        now = int(time.time())
        if st.get("round_started"):
            st["last_round_sec"] = now - st["round_started"]
        st.update(cursor=0, round=st.get("round", 0) + 1, round_started=now)
        await db.kv_set(KEY, json.dumps(st))
        nxt = await _next_street(0)
        if nxt is None:
            return "", None
    return nxt[1], nxt[0]


async def step() -> bool:
    """Одна вулиця. True — опитали."""
    if dtek_http.backoff_left():
        return False
    street, cursor = await pick()
    if not street:
        return False
    try:
        async with dtek_site._Session() as s, dtek_site.SITE_LOCK:
            await s.houses(street)  # пише довідник і стан будинків (site_houses)
        log.debug("обхід: %s", street)
    except dtek_http.DtekError as e:  # антибот / мережа: пауза вже стоїть, вулицю — після неї
        log.warning("обхід: %s — %r", street, e)
        return False
    except ValueError as e:  # сайт відповів не тим — вулицю пропускаємо, старий стан не тримаємо
        log.info("обхід: %s — %r", street, e)
        await db._exec("DELETE FROM site_houses WHERE street=?", (street,))
    if cursor is not None:
        st = await _state()
        st.setdefault("round_started", int(time.time()))
        st["cursor"] = cursor
        await db.kv_set(KEY, json.dumps(st))
    return True


async def run():
    """Фонова задача: вулиця за вулицею з паузою; підсумок по групах — раз на хвилину."""
    if not DTEK_SWEEP_ENABLED:
        return
    last_summary = 0.0
    while True:
        try:
            await step()
            if time.monotonic() - last_summary >= SUMMARY_EVERY:
                last_summary = time.monotonic()
                await dtek_site.group_summary()
        except Exception:
            log.exception("обхід: крок впав")
        await asyncio.sleep(max(DTEK_SWEEP_PAUSE_SEC, dtek_http.backoff_left() and 30))
