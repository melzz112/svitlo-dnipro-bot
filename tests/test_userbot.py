"""Юзербот: канали датчиків Світлобота. Після рестарту Telegram може дати flood wait на вступ (39024 с) —
пости вже підписаних каналів мусять іти в базу одразу, а не через 11 годин."""
import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import db
import userbot


def chan(cid, username, title="Світлобот"):
    return SimpleNamespace(id=cid, username=username, title=title, left=False)


class FakeClient:
    def __init__(self, dialogs, flood_on=()):
        self.dialogs = dialogs
        self.flood_on = set(flood_on)
        self.joined, self.resolved = [], []

    async def iter_dialogs(self):
        for d in self.dialogs:
            yield SimpleNamespace(entity=d)

    async def get_entity(self, name):
        username = name.lstrip("@")
        self.resolved.append(username)
        return chan(1000 + len(self.resolved), username)

    async def __call__(self, request):
        from telethon.errors import FloodWaitError

        username = request.channel.username
        if username in self.flood_on:
            raise FloodWaitError(request=None, capture=39024)
        self.joined.append(username)


class SvbJoinTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = patch.object(db, "DB_PATH", str(Path(self.tmp.name) / "t.db"))
        self.p.start()
        await db.init()
        userbot._svb_id_map.clear()
        self.sleep = patch("userbot.asyncio.sleep", AsyncMock())
        self.sleep.start()

    async def asyncTearDown(self):
        await asyncio.gather(*list(userbot._svb_tasks))  # записи назв каналів у kv — дочекатись
        self.sleep.stop()
        self.p.stop()
        self.tmp.cleanup()

    CHANNELS = {"svitlobot_a": {"provider": "dtek", "grp": "1.1"}, "svitlobot_b": {"street": "вул. Б", "house": "1"},
                "svitlobot_c": {"provider": "dtek", "grp": "2.1"}}

    async def test_already_joined_channels_registered_without_join(self):
        client = FakeClient([chan(1, "svitlobot_a"), chan(2, "svitlobot_b"), chan(3, "other")])
        await userbot._register_joined_svb(client, self.CHANNELS)
        self.assertEqual(set(userbot._svb_id_map.values()), {"svitlobot_a", "svitlobot_b"})
        self.assertEqual(client.joined, [])

    async def test_join_only_missing_and_flood_does_not_block(self):
        client = FakeClient([chan(1, "svitlobot_a")], flood_on={"svitlobot_b"})
        await userbot._register_joined_svb(client, self.CHANNELS)
        done = await userbot._join_missing_svb(client, self.CHANNELS)
        self.assertEqual(client.resolved, ["svitlobot_b"])  # після довгого flood wait далі не йдемо
        self.assertEqual(client.joined, [])
        self.assertFalse(done)
        slept = [c.args[0] for c in userbot.asyncio.sleep.await_args_list]
        self.assertTrue(all(s < 600 for s in slept), slept)  # 11 годин не спимо

    async def test_join_missing_registers_new(self):
        client = FakeClient([chan(1, "svitlobot_a")])
        await userbot._register_joined_svb(client, self.CHANNELS)
        self.assertTrue(await userbot._join_missing_svb(client, self.CHANNELS))
        self.assertEqual(client.joined, ["svitlobot_b", "svitlobot_c"])
        self.assertEqual(set(userbot._svb_id_map.values()), {"svitlobot_a", "svitlobot_b", "svitlobot_c"})

    async def test_post_filter_sees_channels_added_later(self):
        self.assertFalse(userbot._is_svb_chat(SimpleNamespace(chat_id=-1005)))
        userbot._svb_id_map[-1005] = "svitlobot_x"
        self.assertTrue(userbot._is_svb_chat(SimpleNamespace(chat_id=-1005)))


if __name__ == "__main__":
    unittest.main()
