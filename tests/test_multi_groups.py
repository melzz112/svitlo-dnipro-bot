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
