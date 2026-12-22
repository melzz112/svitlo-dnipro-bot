"""Обхід сайту ДТЕК (хвилини) не затримує термінові пуші; розбір відповіді й пуші датчиків — по черзі."""
import asyncio
import unittest
from unittest.mock import AsyncMock, patch

import dtek_site
import notifier

JOBS = ("svitlobot_check", "send_alerts", "send_incidents", "crowd_check", "emergency_check", "morning_digest",
        "accuracy_check", "twin_history", "twin_geo", "honest_step", "district_check", "card_refresh", "tick")


class LoopTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        ps = [patch.object(notifier, j, AsyncMock(__name__=j)) for j in JOBS]
        ps += [patch.object(notifier.health, "check", AsyncMock(__name__="check")),
               patch.object(notifier.directory_refresh, "run", AsyncMock()), patch.object(notifier.sweep, "run", AsyncMock()),
               patch.object(notifier, "_STATE_LOCK", asyncio.Lock())]
        for p in ps:
            p.start()
            self.addCleanup(p.stop)

    async def run_loop(self, until: asyncio.Event):
        task = asyncio.create_task(notifier.loop(None, every=0))
        try:
            await asyncio.wait_for(until.wait(), 5)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def test_twin_push_does_not_wait_for_site(self):
        pushed, never = asyncio.Event(), asyncio.Event()

        async def slow_site(bot):
            await never.wait()

        async def twin(bot):
            pushed.set()

        with patch.object(notifier, "site_check", slow_site), patch.object(notifier, "twin_check", twin):
            await self.run_loop(pushed)

    async def test_emergency_waits_for_the_first_site_pass(self):
        """До першої відповіді ДТЕК є лише YASNO по всій області — «екстрені в Дніпрі» з нього не шлемо."""
        site_done, checked, rounds, early = asyncio.Event(), asyncio.Event(), [], []

        async def site(bot):
            await site_done.wait()

        async def emergency(bot):
            early.append(not site_done.is_set())
            checked.set()

        async def twin(bot):
            rounds.append(1)
            if len(rounds) == 3:
                site_done.set()

        with patch.object(notifier, "site_check", site), patch.object(notifier, "emergency_check", emergency), \
                patch.object(notifier, "twin_check", twin):
            await self.run_loop(checked)
        self.assertFalse(any(early))

    async def test_failed_site_pass_is_retried(self):
        again, calls = asyncio.Event(), []

        async def site(bot):
            calls.append(1)
            if len(calls) > 1:
                again.set()
            raise RuntimeError("сайт упав")

        with patch.object(notifier, "site_check", site), patch.object(notifier, "twin_check", AsyncMock(__name__="t")), \
                self.assertLogs("notifier", "ERROR"):
            await self.run_loop(again)

    async def test_loop_stop_stops_site_task(self):
        started, stopped = asyncio.Event(), asyncio.Event()

        async def site(bot):
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()

        with patch.object(notifier, "site_check", site), patch.object(notifier, "twin_check", AsyncMock(__name__="t")):
            await self.run_loop(started)
            await asyncio.wait_for(stopped.wait(), 1)

    async def test_lock_only_after_the_site_answered(self):
        """Під час обходу замок вільний; розбір відповіді чекає, поки датчики допишуть стан будинку."""
        order, asked = [], asyncio.Event()

        async def probe(streets):
            order.append(("probe", notifier._STATE_LOCK.locked()))
            asked.set()
            return dtek_site.Probe(page_fetched=False)

        async def apply_users(p, users):
            order.append(("apply", notifier._STATE_LOCK.locked()))
            return []

        none = AsyncMock(return_value=None)
        with patch.object(dtek_site, "probe", probe), patch.object(dtek_site, "apply_users", apply_users), \
                patch.object(dtek_site, "apply", AsyncMock(return_value=[])), \
                patch.object(dtek_site, "record_incidents", AsyncMock(return_value=0)), \
                patch.object(notifier, "subscriber_streets", AsyncMock(return_value=(["вул. А"], [], [], {}))), \
                patch.object(notifier, "_mark_checked", none), patch.object(notifier, "_set_next", none), \
                patch.object(notifier, "poll_interval", AsyncMock(return_value=600)), \
                patch.object(notifier.health, "mark", none), patch.object(notifier.db, "kv_set", none), \
                patch.object(notifier, "DTEK_POLL_INTERVAL_SEC", 600), patch.object(notifier, "SOURCE", "dtek"), \
                patch.object(notifier, "CITY", "dnipro"), patch.object(notifier, "_site_next", -1e9), \
                patch.object(notifier.dtek_http, "backoff_left", return_value=0):
            async with notifier._STATE_LOCK:  # датчик саме зараз шле пуш
                task = asyncio.create_task(notifier.site_check(None))
                await asyncio.wait_for(asked.wait(), 2)
                await asyncio.sleep(0)
                order.append(("twin done", True))
            await asyncio.wait_for(task, 2)
        self.assertEqual([x[0] for x in order], ["probe", "twin done", "apply"])
        self.assertTrue(order[-1][1])
