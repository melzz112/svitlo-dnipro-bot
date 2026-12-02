import sqlite3
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import db

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import seed_streets  # noqa: E402


class PruneTests(unittest.IsolatedAsyncioTestCase):
    async def test_import_prunes_renamed_streets_and_moves_user_addresses(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            src, dst = str(Path(tmp) / "seed.db"), str(Path(tmp) / "bot.db")
            fresh = [f"вул. Нова {i}" for i in range(1000)] + ["вул. Скоробогатова Дмитра"]
            for path, streets in ((src, fresh), (dst, ["вул. Дмитра Скоробогатова", "узвіз Турбінний", "вул. Нова 1"])):
                with patch.object(db, "DB_PATH", path):
                    await db.init()
                    await db.upsert_streets(streets)
            with patch.object(db, "DB_PATH", dst):
                await db.save_houses("узвіз Турбінний", [("1", ["2.1"], "")])
                await db.set_user(1, street="вул. Дмитра Скоробогатова", house="5")
                await db.set_user(2, street="узвіз Турбінний", house="1")
            with _quiet():
                seed_streets.import_from(src, dst, prune=True)
            con = sqlite3.connect(dst)
            names = {r[0] for r in con.execute("SELECT raw_name FROM dtek_streets")}
            self.assertNotIn("узвіз Турбінний", names)
            self.assertNotIn("вул. Дмитра Скоробогатова", names)
            self.assertIn("вул. Скоробогатова Дмитра", names)
            self.assertEqual(con.execute("SELECT street FROM users WHERE id=1").fetchone()[0], "вул. Скоробогатова Дмитра")
            self.assertEqual(con.execute("SELECT street FROM users WHERE id=2").fetchone()[0], "узвіз Турбінний")
            self.assertEqual(con.execute("SELECT COUNT(*) FROM dtek_houses").fetchone()[0], 0)
            con.close()


class _quiet:
    def __enter__(self):
        self.p = patch.object(seed_streets, "log", lambda msg: None)
        self.p.start()

    def __exit__(self, *exc):
        self.p.stop()
