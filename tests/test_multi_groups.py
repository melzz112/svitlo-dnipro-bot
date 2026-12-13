"""Будинки з кількома чергами: на сайті ДТЕК у ~7% будинків 2–3 черги («GPV13.1», «GPV17.1»), і якому під'їзду
яка — ДТЕК не каже. Бот стежить за всіма чергами будинку."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import db
import dtek_site


class MultiGroupTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_patch = patch.object(db, "DB_PATH", str(Path(self.tmp.name) / "t.db"))
        self.db_patch.start()
        await db.init()

    async def asyncTearDown(self):
        self.db_patch.stop()
        self.tmp.cleanup()

    async def test_directory_keeps_all_groups(self):
        await db.upsert_streets(["вул. Слави"])
        await db.save_houses("вул. Слави", [("18", ["17.1", "13.1"], ""), ("1", ["13.1"], ""), ("2", [], "")])
        self.assertEqual((await db.find_house("вул. Слави", "18"))["groups"], ["13.1", "17.1"])
        self.assertEqual((await db.find_house("вул. Слави", "18"))["group_name"], "13.1")
        self.assertEqual((await db.find_house("вул. Слави", "1"))["groups"], ["13.1"])
        self.assertEqual((await db.find_house("вул. Слави", "2"))["groups"], [])
        look = await dtek_site.lookup_cached("Слави", "18")
        self.assertEqual(look.house.groups, ["13.1", "17.1"])

    async def test_backfill_from_site_houses(self):
        await db.upsert_streets(["вул. Слави"])
        await db.save_houses("вул. Слави", [("18", ["13.1"], "")])  # старий довідник — лише перша черга
        await db._exec("UPDATE dtek_houses SET grps=''")
        await db.save_site_houses("вул. Слави", [("18", "13.1,17.1", "", "", "", "", "")])
        await db.kv_set("grps_backfill", "")
        await db._exec("DELETE FROM kv WHERE k='grps_backfill'")
        await db.init()
        self.assertEqual((await db.find_house("вул. Слави", "18"))["groups"], ["13.1", "17.1"])

    async def test_user_groups_and_group_recipients(self):
        await db.get_user(1)
        await db.get_user(2)
        await db.set_user(1, grp="13.1", grp_extra="17.1,18.1")
        await db.set_user(2, grp="17.1")
        u = await db.get_user(1)
        self.assertEqual(db.user_groups(u), ["13.1", "17.1", "18.1"])
        self.assertEqual(sorted(x["id"] for x in await db.users_in_group("dtek", "17.1")), [1, 2])
        self.assertEqual([x["id"] for x in await db.users_in_group("dtek", "18.1")], [1])
        self.assertEqual([x["id"] for x in await db.users_in_group("dtek", "13.1")], [1])
        self.assertEqual(await db.users_in_group("dtek", "7.1"), [])
        self.assertEqual(db.user_groups({"grp": None, "grp_extra": ""}), [])

    async def test_sync_groups(self):
        await db.get_user(1)
        await db.set_user(1, grp="13.1")
        text = await dtek_site.sync_groups(await db.get_user(1), ["13.1", "17.1"], "вул. Слави", "18")
        self.assertIn("<b>13.1</b> і <b>17.1</b>", text)
        self.assertIn("стежу за всіма", text)
        u = await db.get_user(1)
        self.assertEqual(db.user_groups(u), ["13.1", "17.1"])
        self.assertIsNone(await dtek_site.sync_groups(u, ["13.1", "17.1"], "вул. Слави", "18"))  # повторно — тихо

        # обрала другу чергу будинку сама — сайт її не перепише
        await db.set_user(1, grp="17.1", grp_extra="")
        await db.kv_set("grp_pin:1", "1")
        self.assertIsNone(await dtek_site.sync_groups(await db.get_user(1), ["13.1", "17.1"], "вул. Слави", "18"))
        self.assertEqual(db.user_groups(await db.get_user(1)), ["17.1"])

        # без ручного вибору: її черга лишається першою, інші — додаються
        await db.kv_set("grp_pin:1", "")
        await dtek_site.sync_groups(await db.get_user(1), ["13.1", "17.1"], "вул. Слави", "18")
        self.assertEqual(db.user_groups(await db.get_user(1)), ["17.1", "13.1"])

        # ДТЕК переніс будинок в інші черги
        text = await dtek_site.sync_groups(await db.get_user(1), ["5.1"], "вул. Слави", "18")
        self.assertIn("тепер у групі <b>5.1</b> (було 17.1)", text)
        self.assertEqual(db.user_groups(await db.get_user(1)), ["5.1"])

    def test_group_line(self):
        self.assertEqual(dtek_site.group_line(["13.1"]), "🏢 ДТЕК · група <b>13.1</b>")
        self.assertIn("групи <b>13.1</b>, <b>17.1</b> і <b>18.1</b>", dtek_site.group_line(["13.1", "17.1", "18.1"]))
        self.assertIsNone(dtek_site.group_line([]))


if __name__ == "__main__":
    unittest.main()


class NowScreenMultiTests(unittest.IsolatedAsyncioTestCase):
    """Екран «⚡ Зараз» для будинку з кількома чергами."""
    asyncSetUp = MultiGroupTests.asyncSetUp
    asyncTearDown = MultiGroupTests.asyncTearDown

    async def now_text(self, verdicts: dict, counts: dict | None = None):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        import handlers

        await db.get_user(1)
        await db.set_user(1, grp="17.1", grp_extra="18.1", street="вул. Вернадського Володимира", house="20")

        async def fake_verdict(grp, provider, brief=False):
            return verdicts[grp]

        async def fake_count(u, grp=None):
            return (counts or {}).get(grp or u["grp"], 0)

        msg = SimpleNamespace(edit_text=AsyncMock(), photo=None)
        cb = SimpleNamespace(from_user=SimpleNamespace(id=1), message=msg, answer=AsyncMock())
        with patch.object(handlers, "verdict", fake_verdict), \
                patch.object(handlers, "house_block", AsyncMock(return_value="🏠 <b>вул. Вернадського, 20</b>")), \
                patch.object(handlers, "_outages_count", fake_count):
            await handlers.now(cb)
        kw = msg.edit_text.call_args
        markup = kw.kwargs["reply_markup"]
        return kw.args[0], [(b.text, b.callback_data) for row in markup.inline_keyboard for b in row]

    VERD = {"17.1": "<b>Група 17.1</b> · 🟠 Частина\n📡 Датчики\n🚨 У Дніпрі екстрені — графік не діє",
            "18.1": "<b>Група 18.1</b> · 🟠 Частина\n📡 Датчики\n🚨 У Дніпрі екстрені — графік не діє"}

    async def test_groups_same_look_no_double_header(self):
        text, _ = await self.now_text(self.VERD)
        self.assertNotIn("🏢 <b>Група 18.1</b>", text)
        self.assertEqual(text.count("Група 18.1"), 1)
        self.assertIn("<b>Група 17.1</b> · 🟠", text)

    async def test_city_emergency_line_once_at_the_end(self):
        text, _ = await self.now_text(self.VERD)
        self.assertEqual(text.count("🚨 У Дніпрі екстрені — графік не діє"), 1)
        self.assertTrue(text.rstrip().endswith("🚨 У Дніпрі екстрені — графік не діє"))

    async def test_explains_why_several_groups(self):
        text, _ = await self.now_text(self.VERD)
        self.assertIn("Чому дві групи?", text)
        self.assertIn("⚙️ Налаштування", text)  # як лишити одну, якщо знаєш свою

    async def test_outage_button_per_group(self):
        import keyboards as kb

        _, buttons = await self.now_text(self.VERD, {"17.1": 491, "18.1": 98})
        self.assertIn(("🏠 Без світла: 17.1 (491)", kb.Nav(to="outages", arg="17.1").pack()), buttons)
        self.assertIn(("🏠 18.1 (98)", kb.Nav(to="outages", arg="18.1").pack()), buttons)

    async def test_outages_screen_opens_requested_group(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        import handlers
        import keyboards as kb

        await db.get_user(1)
        await db.set_user(1, grp="17.1", grp_extra="18.1", provider="dtek")
        msg = SimpleNamespace(edit_text=AsyncMock(), photo=None)
        cb = SimpleNamespace(from_user=SimpleNamespace(id=1), message=msg, answer=AsyncMock())
        with patch("dtek_site.group_outages", AsyncMock(return_value=[])) as go:
            await handlers.outages(cb, kb.Nav(to="outages", arg="18.1"))
            await handlers.outages(cb, kb.Nav(to="outages", arg="5.2"))  # чужа група — не показуємо
        self.assertEqual([c.args[0] for c in go.await_args_list], ["18.1", "17.1"])

    async def test_now_from_twin_push_sends_new_message(self):
        """Пуш «з'явилося світло»: під «У мене ще нема» — «⚡ Зараз»; вона шле новий екран, пуш не чіпає."""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        import handlers
        import keyboards as kb

        btns = [(b.text, b.callback_data) for row in kb.twin_push_kb("svitlobot_x:1", "on").inline_keyboard for b in row]
        self.assertEqual([t for t, _ in btns], ["🕯 У мене ще нема", "⚡ Зараз"])
        self.assertEqual(btns[1][1], kb.Nav(to="now", arg="new").pack())
        self.assertNotIn("⚡ Зараз", str(kb.twin_push_kb("svitlobot_x:1", "off").inline_keyboard))

        await db.get_user(1)
        await db.set_user(1, grp="17.1")
        msg = SimpleNamespace(edit_text=AsyncMock(), answer=AsyncMock(), photo=None)
        cb = SimpleNamespace(from_user=SimpleNamespace(id=1), message=msg, answer=AsyncMock())
        with patch.object(handlers, "verdict", AsyncMock(return_value="<b>Група 17.1</b> · 🟢 Світло є")), \
                patch.object(handlers, "house_block", AsyncMock(return_value=None)), \
                patch.object(handlers, "_outages_count", AsyncMock(return_value=0)):
            await handlers.now(cb, kb.Nav(to="now", arg="new"))
        msg.edit_text.assert_not_awaited()
        self.assertIn("Група 17.1", msg.answer.call_args.args[0])
