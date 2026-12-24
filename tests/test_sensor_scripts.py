"""Скрипти /sensors: новий довідник проти старого, нові датчики з карти Світлобота, звірка черг без сайту."""
import contextlib
import io
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import db
from scripts import check_sensor_groups, compare_directory
from scripts.fill_sensor_addresses import map_js, map_only_hints, merge_points

HOUSES = {
    "вул. Калинова": [("47", ["14.1"], ""), ("11/Б", ["16.1"], "")],
    "вул. Передова": [("48", ["14.1"], "")],
    "вул. Рєпіна": [("6", ["14.1"], "")],
    "вул. Титова": [("11", ["15.1"], "")],
    "вул. Донцова Дмитра": [("7", ["17.1", "18.1"], "")],
    "вул. Інженерна": [("9", [], "ЦЕК 1.1")],
}


class Base(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.path = self.dir / "dtek.db"
        await self.make(self.path, HOUSES)

    async def make(self, path, houses):
        with patch.object(db, "DB_PATH", str(path)):
            await db.init()
            await db.upsert_streets(list(houses))
            for street, rows in houses.items():
                await db.save_houses(street, rows)


class MergePointsTests(Base):
    def merge(self, channels, *lines):
        points = self.dir / "points.txt"
        points.write_text("\n".join(lines), encoding="utf-8")
        conn = sqlite3.connect(self.path)
        self.addCleanup(conn.close)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            merge_points(channels, str(points), list(HOUSES), conn)
        return out.getvalue()

    def test_new_sensor_takes_dtek_address_and_queue_not_the_map_label(self):
        ch = {}
        self.merge(ch, "~t|вул. Титова 11|48.4|35.0|C5.2", "~k|вул. Калинова 11Б|48.5|35.1|-")
        self.assertEqual((ch["svitlobot_t"]["provider"], ch["svitlobot_t"]["grp"]), ("dtek", "15.1"))
        self.assertEqual((ch["svitlobot_k"]["house"], ch["svitlobot_k"]["grp"]), ("11/Б", "16.1"))

    def test_flat_number_after_dash_is_dropped(self):
        ch = {}
        self.merge(ch, "~r|вул. Рєпіна 6-30|48.5|35.0|D14.1")
        self.assertEqual((ch["svitlobot_r"]["street"], ch["svitlobot_r"]["house"]), ("вул. Рєпіна", "6"))

    def test_same_street_in_another_town_is_not_a_dnipro_house(self):
        ch = {}
        self.merge(ch, "~p|с. Любимівка -> вул. Передова 48|48.37|35.18|D13.1")
        self.assertEqual((ch["svitlobot_p"]["grp"], ch["svitlobot_p"]["addr_src"]), ("13.1", "map"))

    def test_map_label_picks_one_of_several_queues(self):
        ch = {}
        self.merge(ch, "~d|Дмитра Донцова 7|48.4|35.0|D18.1")
        self.assertEqual(ch["svitlobot_d"]["grp"], "18.1")

    def test_known_sensor_keeps_checked_address_and_queue(self):
        ch = {"Svitlobot_K47": {"provider": "dtek", "grp": "14.1", "street": "вул. Калинова", "house": "47"}}
        out = self.merge(ch, "~k47|Калинова 11Б|48.5|35.1|D16.1")
        self.assertEqual(list(ch), ["Svitlobot_K47"])
        self.assertEqual((ch["Svitlobot_K47"]["house"], ch["Svitlobot_K47"]["grp"], ch["Svitlobot_K47"]["lat"]),
                         ("47", "14.1", 48.5))
        self.assertNotIn("НОВИЙ", out)

    def test_map_only_sensor_is_only_hinted(self):
        ch = {"svitlobot_x": {"grp": "13.1", "street": "вул. Передова", "house": "48", "addr_src": "map"}}
        conn = sqlite3.connect(self.path)
        self.addCleanup(conn.close)
        self.assertEqual(len(map_only_hints(ch, conn, list(HOUSES))), 1)
        self.assertEqual(ch["svitlobot_x"]["grp"], "13.1")

    def test_js_knows_channels_by_coordinates(self):
        js = map_js({"Svitlobot_kanatna128": {"lat": 48.5, "lon": 35.1}})
        self.assertIn('[["kanatna128", 48.5, 35.1]]', js)
        self.assertIn("split('\\n')", js)  # екранування дожило до браузера

    def test_point_without_channel_name_is_skipped(self):
        ch = {}
        self.assertIn("ПРОПУСТИВ", self.merge(ch, "?|вул. Титова 11|48.4|35.0|D15.1"))
        self.assertEqual(ch, {})


class DirectoryTests(Base):
    async def test_offline_check_gives_the_site_verdicts(self):
        channels = {
            "ok": {"provider": "dtek", "grp": "14.1", "street": "вул. Калинова", "house": "47"},
            "diff": {"provider": "cek", "grp": "5.2", "street": "вул. Титова", "house": "11"},
            "many": {"provider": "dtek", "grp": "18.1", "street": "вул. Донцова Дмитра", "house": "7"},
            "cek": {"provider": "cek", "grp": "1.1", "street": "вул. Інженерна", "house": "9"},
        }
        path = self.dir / "channels.json"
        path.write_text(json.dumps(channels), encoding="utf-8")
        with patch.object(check_sensor_groups, "CHANNELS_PATH", path), contextlib.redirect_stdout(io.StringIO()):
            await check_sensor_groups._main(True, 0, str(self.dir / "out.json"), str(self.path))
        rows = json.loads((self.dir / "out.json").read_text(encoding="utf-8"))
        self.assertEqual({r["ch"]: r["verdict"] for r in rows}, {k: k for k in channels})
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["diff"],
                         {"provider": "dtek", "grp": "15.1", "street": "вул. Титова", "house": "11"})

    async def test_compare_counts_new_gone_and_moved(self):
        new = {**HOUSES, "вул. Титова": [("11", ["16.1"], ""), ("13", ["16.1"], "")], "вул. Нова": [("1", ["1.1"], "")]}
        del new["вул. Рєпіна"]
        await self.make(self.dir / "next.db", new)
        text = "\n".join(compare_directory.report(compare_directory.load(self.path),
                                                  compare_directory.load(self.dir / "next.db")))
        self.assertIn("Нові вулиці (1): вул. Нова", text)
        self.assertIn("Зникли вулиці (1): вул. Рєпіна", text)
        self.assertIn("Нових будинків: 2, зникло: 1", text)
        self.assertIn("15.1 -> 16.1: 1", text)

    async def test_unfinished_walk_never_replaces_the_old_directory(self):
        nxt = self.dir / "next.db"
        with patch.object(db, "DB_PATH", str(nxt)):
            await db.init()
            await db.upsert_streets(["вул. Ще не опитана"])
        with patch("sys.argv", ["x", "--new", str(nxt), "--old", str(self.path), "--promote"]), \
                patch("sys.stdout", io.TextIOWrapper(io.BytesIO(), encoding="utf-8")):
            with self.assertRaises(SystemExit):
                compare_directory.main()
        self.assertTrue(nxt.exists())
        self.assertEqual(len(compare_directory.load(self.path)[0]), len(HOUSES))


if __name__ == "__main__":
    unittest.main()
