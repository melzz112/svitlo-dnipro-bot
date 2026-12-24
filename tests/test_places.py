"""Знайомство з новою людиною, геопозиція з підтвердженням і кілька адрес (дім, робота…). Через справжній Dispatcher."""
import asyncio

import pytest
from aiogram.types import Location

import admin
import db
import dtek_site
import handlers
import keyboards as kb
import nearby
import notifier
from tests.fake_tg import ADMIN, DP, Chatting, FakeBot

ANN = 77
NEAR = [("вул. Тестова", "5", 8), ("вул. Тестова", "7", 31), ("вул. Сусідня", "2", 60)]


class Ann(Chatting):
    """Людина з одним чатом: say / press / tap — її дії, screen() — останнє повідомлення з inline-кнопками."""

    async def say(self, text=None, uid=ANN, **kw):
        await super().say(text, uid=uid, **kw)

    async def press(self, data, uid=ANN):
        await super().press(data if isinstance(data, str) else data.pack(), uid=uid)

    def sent(self):
        return [m for n, m in self.bot.calls if n in ("SendMessage", "EditMessageText") and m.chat_id == ANN]

    def text(self):
        return "\n---\n".join(m.text for m in self.sent())

    def screen(self):
        m = next(m for m in reversed(self.sent()) if getattr(m.reply_markup, "inline_keyboard", None))
        return m.text, {b.text: b.callback_data for r in m.reply_markup.inline_keyboard for b in r}

    async def tap(self, label):
        _, btns = self.screen()
        await self.press(next(d for t, d in btns.items() if t.startswith(label)))
        return self.screen()

    async def here(self, lat=48.46, lon=35.04):
        await self.say(None, location=Location(latitude=lat, longitude=lon))


@pytest.fixture
def ann(monkeypatch):
    async def blocked():
        return True

    monkeypatch.setattr(dtek_site, "site_blocked", blocked)  # без мережі: лише довідник
    monkeypatch.setattr(nearby, "houses", lambda lat, lon: list(NEAR))
    monkeypatch.setattr(handlers, "ADMIN_IDS", [])
    notifier._rate.clear()
    DP.fsm.storage.storage.clear()
    return Ann(FakeBot())


async def directory():
    await db.save_houses("вул. Тестова", [("5", ["17.1"], ""), ("7", ["14.1"], ""), ("9", [], "ЦЕК 2.1")])
    await db.save_houses("вул. Сусідня", [("2", ["14.1"], ""), ("4", ["17.1"], "")])


async def home_and_work():
    """Дім — Тестова 5 (17.1), робота — Сусідня 2 (14.1). -> id робочої адреси."""
    await directory()
    await db.set_user(ANN, street="вул. Тестова", house="5", grp="17.1")
    work = await db.place_add(ANN, "💼 Робота")
    await db.set_user(work["id"], street="вул. Сусідня", house="2", grp="14.1")
    await db.place_open(ANN, ANN)
    return work["id"]


# ---------- знайомство ----------

def test_newcomer_is_asked_for_address_first(ann):
    async def go():
        await directory()
        await ann.say("/start")
        hello = ann.sent()[-1]
        assert "Скажи, де ти живеш" in hello.text and "геопозицію" in hello.text
        rows = [b for r in hello.reply_markup.keyboard for b in r]
        assert rows[0].request_location and rows[1].text == kb.GROUP_BTN
        await ann.say("Тестова 5")
        u = await db.get_user(ANN)
        assert (u["street"], u["house"], u["grp"]) == ("вул. Тестова", "5", "17.1")
        assert "робота чи батьки" in ann.text()  # про другу адресу — лише після першої
    asyncio.run(go())


def test_newcomer_can_pick_only_a_group(ann):
    async def go():
        await ann.say("/start")
        await ann.say(kb.GROUP_BTN)
        await ann.press(kb.SetGroup(code="cek-5.1"))
        u = await db.get_user(ANN)
        assert (u["provider"], u["grp"], u["street"]) == ("cek", "5.1", "")
    asyncio.run(go())


def test_address_typed_after_restart_still_works(ann):
    async def go():
        await directory()
        await ann.say("/start")
        DP.fsm.storage.storage.clear()  # бот перезапустили: стан діалогу зник
        await ann.say("Тестова 5")
        assert (await db.get_user(ANN))["grp"] == "17.1"
    asyncio.run(go())


# ---------- геопозиція ----------

def test_location_only_asks_and_saves_after_yes(ann):
    async def go():
        await directory()
        await ann.say("/start")
        await ann.here()
        text, btns = ann.screen()
        assert "Схоже, це <b>вул. Тестова, 5</b>. Правильно?" in text
        assert [t for t in btns][:3] == ["✅ Так, вул. Тестова, 5", "вул. Тестова, 7 · 31 м", "вул. Сусідня, 2 · 60 м"]
        assert not (await db.get_user(ANN))["street"]  # поки не підтвердили — нічого не зберегли
        await ann.tap("✅ Так")
        assert (await db.get_user(ANN))["house"] == "5"
    asyncio.run(go())


def test_location_neighbour_house(ann):
    async def go():
        await directory()
        await ann.say("/start")
        await ann.here()
        await ann.tap("вул. Сусідня, 2")
        u = await db.get_user(ANN)
        assert (u["street"], u["house"], u["grp"]) == ("вул. Сусідня", "2", "14.1")
    asyncio.run(go())


def test_location_other_house_or_typed(ann):
    async def go():
        await directory()
        await ann.say("/start")
        await ann.here()
        await ann.press(kb.GeoPick(i=-1))  # інший будинок на тій самій вулиці — номери на клавіатурі
        keys = [b.text for r in ann.sent()[-1].reply_markup.keyboard for b in r]
        assert {"5", "7", "9"} <= set(keys)
        await ann.say("7")
        assert (await db.get_user(ANN))["house"] == "7"
        await ann.press(kb.Nav(to="addr"))
        await ann.here()
        await ann.press(kb.GeoPick(i=-2))
        await ann.say("Сусідня 4")
        assert (await db.get_user(ANN))["street"] == "вул. Сусідня"
    asyncio.run(go())


def test_old_location_button_does_not_guess(ann):
    async def go():
        await directory()
        await ann.press(kb.GeoPick(i=0))  # список будинків уже забуто
        assert not (await db.get_user(ANN))["street"] and "Напиши адресу" in ann.text()
    asyncio.run(go())


def test_nearby_file_is_sane():
    nearby._load.cache_clear()
    found = nearby.houses(48.4647, 35.0462)
    assert 0 < len(found) <= nearby.LIMIT and [d for *_, d in found] == sorted(d for *_, d in found)
    assert all(d <= nearby.RADIUS_M for *_, d in found)
    assert nearby.houses(50.45, 30.52) == []  # Київ


# ---------- кілька адрес ----------

def test_add_work_through_screens(ann):
    async def go():
        await directory()
        await db.set_user(ANN, street="вул. Тестова", house="5", grp="17.1")
        await ann.press(kb.Nav(to="settings"))
        await ann.tap("➕ Ще одна адреса")
        await ann.press(kb.Place(a="kind", v="work"))
        await ann.say("Сусідня 2")
        mine = await db.places(ANN)
        assert [(db.label(u), u["street"], u["grp"]) for u in mine] == [
            ("🏠 Дім", "вул. Тестова", "17.1"), ("💼 Робота", "вул. Сусідня", "14.1")]
        await ann.press(kb.Nav(to="settings"))
        text, btns = await ann.tap("📍 Мої адреси (2)")
        assert "💼 Робота" in text and "вул. Сусідня, 2" in text and "💼 Робота" in btns
    asyncio.run(go())


def test_same_address_is_not_added_twice(ann):
    async def go():
        await directory()
        await db.set_user(ANN, street="вул. Тестова", house="5", grp="17.1")
        await ann.press(kb.Place(a="kind", v="work"))
        await ann.say("Тестова 5")
        assert "у тебе вже є: <b>🏠 Дім</b>" in ann.text() and len(await db.places(ANN)) == 1
    asyncio.run(go())


def test_abandoned_address_disappears(ann):
    async def go():
        await directory()
        await db.set_user(ANN, street="вул. Тестова", house="5", grp="17.1")
        await ann.press(kb.Place(a="kind", v="work"))
        await ann.say("/start")
        assert not await db._all("SELECT * FROM places") and (await db.place_target(ANN))["id"] == ANN
        await ann.press(kb.Place(a="kind", v="work"))
        await ann.say(kb.CANCEL_BTN)
        assert not await db._all("SELECT * FROM places")
        assert (await db.get_user(ANN))["house"] == "5"  # перша адреса ціла
    asyncio.run(go())


def test_group_and_labels_belong_to_the_chosen_address(ann):
    async def go():
        work = await home_and_work()
        await ann.press(kb.Place(a="open", p=-work))
        await ann.tap("🔢 Група")
        await ann.press(kb.SetGroup(code="3.1"))
        assert (await db.get_user(ANN))["grp"] == "17.1" and (await db.get_user(work))["grp"] == "3.1"
        await ann.press(kb.Place(a="name", p=-work))
        await ann.say("Майстерня <3")
        assert db.label(await db.get_user(work)) == "Майстерня <3" and "Майстерня &lt;3" in ann.text()
        await db.place_add(ANN, db.HOME)
        assert db.label(await db.place_target(ANN)) == "🏠 Дім 2"
    asyncio.run(go())


def test_limit(ann):
    async def go():
        await db.set_user(ANN, grp="17.1")
        for _ in range(db.MAX_PLACES - 1):
            await db.set_user((await db.place_add(ANN, "💼 Робота"))["id"], grp="14.1")
        assert await db.place_add(ANN, "💼 Робота") is None
        await ann.press(kb.Place(a="new"))
        assert f"Більше {db.MAX_PLACES}" in ann.text()
    asyncio.run(go())


def test_deleting_first_moves_the_next_one_up(ann):
    async def go():
        work = await home_and_work()
        await db.kv_set(f"house:{work}", '{"end": "x"}')
        await db.kv_set(f"house:{ANN}", '{"end": "old"}')
        await db.set_user(ANN, push=0)
        await ann.press(kb.Place(a="del", p=0))
        await ann.tap("🗑 Так")
        mine = await db.places(ANN)
        assert [(u["id"], db.label(u), u["street"], u["push"]) for u in mine] == [(ANN, "💼 Робота", "вул. Сусідня", 1)]
        assert await db.kv_get(f"house:{ANN}") == '{"end": "x"}' and not await db.kv_get(f"house:{work}")
        await ann.press(kb.Place(a="open", p=-work))  # кнопка з давнього повідомлення
        assert "Мої адреси" in ann.screen()[0]
    asyncio.run(go())


def test_strangers_button_cannot_open_my_address(ann):
    async def go():
        work = await home_and_work()
        await db.set_user(5, grp="1.1")
        await ann.press(kb.Place(a="del_yes", p=-work), uid=5)
        await ann.press(kb.Place(a="push", p=-work), uid=5)
        u = await db.get_user(work)
        assert u and u["push"] == 1 and u["uid"] == ANN
    asyncio.run(go())


def test_now_has_switcher_and_marks_dark_address(ann, monkeypatch):
    async def go():
        work = await home_and_work()

        async def days(prov):
            import providers

            return {d: providers.Schedule(groups={}, source="dtek") for d in ("today", "tomorrow")}

        async def dark(u):
            return u["id"] == work

        monkeypatch.setattr(handlers, "get_schedule_days", days)
        monkeypatch.setattr(handlers, "_dark", dark)

        async def verdict(g, prov, brief=False):
            return f"вердикт {g}"

        monkeypatch.setattr(handlers, "verdict", verdict)
        await ann.press(kb.Nav(to="now"))
        text, btns = ann.screen()
        assert text.startswith("<b>🏠 Дім</b>") and "17.1" in text
        assert list(btns)[:2] == ["• 🏠 Дім •", "💼 Робота 🕯"]
        text, _ = await ann.tap("💼 Робота")
        assert text.startswith("<b>💼 Робота</b>") and "14.1" in text
    asyncio.run(go())


# ---------- пуші ----------

def test_push_goes_to_the_person_with_address_header(ann):
    async def go():
        work = await home_and_work()
        await notifier._send(ann.bot, work, "💡 Світло повернулось")
        await notifier._send(ann.bot, ANN, "💡 Світло повернулось")
        a, b = ann.sent()
        assert a.text.startswith("<b>💼 Робота</b> · вул. Сусідня, 2\n") and b.text.startswith("<b>🏠 Дім</b>")
        await db.place_del(work)
        await notifier._send(ann.bot, ANN, "💡 Світло повернулось")
        assert ann.sent()[-1].text.startswith("💡")  # одна адреса — без зайвого рядка
        assert await notifier._send(ann.bot, work, "x") is None  # адресу щойно видалили
    asyncio.run(go())


def test_two_addresses_in_one_group_one_push(ann):
    async def go():
        work = await home_and_work()
        await db.set_user(work, grp="17.1")
        users = await db.users_in_group("dtek", "17.1")
        assert len(users) == 2 and len(list(db.once(users))) == 1
        await notifier._send(ann.bot, ANN, "Графік змінився", grp="17.1")
        assert ann.sent()[-1].text.startswith("<b>🏠 Дім, 💼 Робота</b>\n")
        await db.set_user(ANN, push=0)  # пуші про дім вимкнено — лишається робота
        assert [u["id"] for u in await db.users_in_group("dtek", "17.1")] == [work]
    asyncio.run(go())


# ---------- адмінка ----------

def test_admin_sees_and_edits_extra_address(monkeypatch):
    async def go():
        for m in (admin, handlers):
            monkeypatch.setattr(m, "ADMIN_IDS", [ADMIN])

        async def blocked():
            return True

        monkeypatch.setattr(dtek_site, "site_blocked", blocked)
        DP.fsm.storage.storage.clear()
        work = await home_and_work()
        await db.set_user(ANN, name="Анна")
        chat = Chatting(FakeBot())
        assert [u["id"] for u in await admin.find("сусідня")] == [ANN] == [u["id"] for u in await admin.find("14.1")]
        await chat.press(admin.Adm(a="card", uid=ANN).pack())
        text, _ = chat.bot.screen()
        assert "<b>🏠 Дім</b>" in text and "<b>💼 Робота</b> · 14.1 · вул. Сусідня, 2" in text
        text, btns = await chat.tap("💼 Робота")
        assert "Анна" in text and "🗑 Видалити цю адресу" in btns
        await chat.tap("📍 Адреса")
        await chat.say("Тестова 7")
        assert (await db.get_user(work))["street"] == "вул. Тестова" and (await db.get_user(ANN))["house"] == "5"
        await chat.press(admin.Adm(a="grp", uid=work, v="dtek-3.1").pack())
        assert (await db.get_user(work))["grp"] == "3.1" and (await db.get_user(ANN))["grp"] == "17.1"
        assert await admin.recipients("3.1") == [ANN] and await admin.recipients("all") == [ANN]
        await chat.press(admin.Adm(a="delplace", uid=work).pack())
        assert await db.get_user(work)  # спершу питає
        await chat.tap("🗑 Так")
        assert await db.get_user(work) is None and "Анна" in chat.bot.screen()[0]
    asyncio.run(go())
