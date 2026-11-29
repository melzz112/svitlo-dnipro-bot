"""Адреса людини: геопозиція/текст -> будинок на сайті ДТЕК -> група і точні пуші по будинку.
Запуск: python -m unittest discover -s tests -p "test_address.py" (з PYTHONPATH=.)"""
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage

import address
import db
import dtek_http
import dtek_site
import handlers
import keyboards
import notifier
import status
from fake_dtek import fake_dtek
from test_emergency import EMERGENCY, house

STREETS = ["вул. Соколина", "просп. Дмитра Яворницького", "просп. Петра Калнишевського", "вул. Шевченка",
           "пров. Шевченка", "вул. Березинська", "просп. Олександра Поля", "бульв. Слави"]


class StreetMatchTests(unittest.TestCase):
    def test_osm_and_typed_names(self):
        cases = {
            "Соколина вулиця": "вул. Соколина",  # так пише OSM
            "проспект Дмитра Яворницького": "просп. Дмитра Яворницького",
            "Яворницького": "просп. Дмитра Яворницького",  # люди пишуть коротко
            "провулок Шевченка": "пров. Шевченка",
            "Шевченка": "вул. Шевченка",  # без типу — вулиця
            "Березинская": "вул. Березинська",  # рос./одруківка
            "Олександра Поля проспект": "просп. Олександра Поля",
            "Слави бульвар": "бульв. Слави",
            "Неіснуюча": None,
        }
        for q, exp in cases.items():
            self.assertEqual(address.match_street(q, STREETS), exp, q)

    def test_house_numbers(self):
        for raw, exp in {"14 а": "14А", "14-а": "14А", "14a": "14А", "14/2": "14/2", "буд. 5": "5", "3": "3"}.items():
            self.assertEqual(address.norm_house(raw), exp, raw)
        self.assertEqual(address.find_house({"14А": 1, "3": 2}, "14 а"), ("14А", 1))
        self.assertIsNone(address.find_house({"3": 2}, "4"))
        # «89б» = «89/Б», «134 К1» = «134/К.1»; номери без літер не зливаємо («89/1» ≠ «891»)
        self.assertEqual(address.find_house({"89": 1, "89/Б": 2}, "89б"), ("89/Б", 2))
        self.assertEqual(address.find_house({"134": 1, "134/к.1": 2, "1341": 3}, "134 К1"), ("134/к.1", 2))
        self.assertIsNone(address.find_house({"891": 1}, "89/1"))

    def test_text_address(self):
        cases = {
            "Яворницького 3": ("Яворницького", "3"),
            "вул. Шевченка, 10а": ("вул. Шевченка", "10а"),
            "просп. Гагаріна 5/2": ("просп. Гагаріна", "5/2"),
            "м. Дніпро, вул. Соколина 12 кв 4": ("вул. Соколина", "12"),
            "Соколина": ("Соколина", None),
        }
        for text, exp in cases.items():
            self.assertEqual(address.parse_text_address(text), exp, text)

    def test_guess_names_without_street_list(self):
        self.assertEqual(address.guess_dtek_names("Соколина вулиця"), ["вул. Соколина"])
        self.assertEqual(address.guess_dtek_names("Яворницького")[0], "вул. Яворницького")
        self.assertEqual(address.guess_dtek_names("Орільський тупик"), ["тупик Орільський"])  # як на сайті

    def test_real_dtek_street_names(self):
        real = ["вул. Микитинська", "тупик Орільський", "пров. Янтарний"]
        cases = {"Орільський тупик": "тупик Орільський", "тупик Орільський": "тупик Орільський",
                 "МИКИТИНСЬКА": "вул. Микитинська", "Янтарный переулок": "пров. Янтарний", "янтарний": "пров. Янтарний"}
        for q, exp in cases.items():
            self.assertEqual(address.match_street(q, real), exp, q)


class StreetListTests(unittest.TestCase):
    def test_exact_page_format(self):
        html = ('<script>DisconSchedule.streets = {"с. Філія":["вул. Лісова"],"с. Новопавлівка":["пров. Незламності",'
                '"пров. Запорізький","вул. Поштова"],"м. Дніпро":["вул. Микитинська","тупик Орільський","пров. Янтарний"]}'
                '</script>')
        self.assertEqual(dtek_site.parse_streets(html), ["вул. Микитинська", "тупик Орільський", "пров. Янтарний"])

    def test_only_dnipro_city_not_similar_names(self):
        self.assertEqual(dtek_site.parse_streets(f"<script>{streets_js()};</script>"), STREETS)  # не «смт Дніпровське»
        no_city = 'DisconSchedule.streets = {"смт Дніпровське":["вул. Степова"],"м. Дніпрорудне":["вул. Шахтарська"]}'
        self.assertEqual(dtek_site.parse_streets(no_city), [])
        self.assertEqual(dtek_site.parse_streets("<html>без переліку</html>"), [])

    def test_exact_ajax_response(self):
        houses = dtek_site.parse_houses("вул. Микитинська", envelope({"1": real_house(
            EMERGENCY, "13:16 20.11.2026", "17:16 20.11.2026")}))
        h = houses[0]
        self.assertEqual((h.num, h.groups, h.kind, h.start, h.end, h.cek),
                         ("1", ["1.2"], "emergency", "13:16 20.11.2026", "17:16 20.11.2026", ""))

    def test_cek_field(self):
        houses = dtek_site.parse_houses("вул. Х", envelope({
            "1": real_house(cek="2.1"), "2": real_house(cek={"group": "GPV1003.2"}), "3": real_house(cek=True)}))
        self.assertEqual([dtek_site.cek_group(h) for h in houses], ["2.1", "3.2", None])
        self.assertTrue(all(h.cek for h in houses))
        self.assertEqual(dtek_site.group_states(houses), {})  # будинки ЦЕК не рахуються в групах ДТЕК


def streets_js(streets=STREETS):
    """Точний формат зі сторінки: населені пункти — ключі; «смт Дніпровське» стоїть ПЕРЕД «м. Дніпро»."""
    data = {"с. Філія": ["вул. Лісова"], "с. Новопавлівка": ["пров. Незламності", "пров. Запорізький", "вул. Поштова"],
            "смт Дніпровське": ["вул. Степова", "вул. Соколина"], "м. Дніпро": streets}
    return "DisconSchedule.streets = " + json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def page(streets=STREETS):
    return ('<html><head><meta name="csrf-token" content="tok"></head><body><script>'
            'DisconSchedule.fact = {"data": {}, "update": "20.11.2026 13:35", "today": 1}</script><script>'
            f'{streets_js(streets)}</script></body></html>')


def real_house(sub="", start="", end="", grp="1.2", cek=None):
    """Будинок точно як у відповіді сайту (разом із voluntarily і cek)."""
    return {**house(sub, start, end, grp), "cek": cek}


def envelope(data: dict) -> dict:
    """Відповідь «Перевірити адресу» з усіма полями, як віддає сайт."""
    return {"result": True, "data": data, "showCurOutageParam": True, "showCurSchedule": True, "showTableSchedule": True,
            "showTablePlan": False, "showTableFact": True, "showUserGroup": True, "updateTimestamp": "15:33 20.11.2026"}


def yavornytskoho(num3=None):
    """Будинки на просп. Яворницького: 3 (група 1.2, стан num3), 5 (1.2, світло є), 14А (3.1)."""
    return envelope({"3": num3 or real_house(), "5": real_house(), "14А": real_house(grp="3.1")})


def mock_site(street_houses: dict, page_html=None):
    posts = []

    def respond(method, url, form):
        if method == "GET":
            return 200, page_html or page()
        posts.append(form["data[1][value]"])
        return 200, street_houses.get(form["data[1][value]"], {"data": {}})

    return posts, fake_dtek(respond)


class DbCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_patch = patch.object(db, "DB_PATH", str(Path(self.tmp.name) / "t.db"))
        self.db_patch.start()
        await db.init()

    async def asyncTearDown(self):
        self.db_patch.stop()
        self.tmp.cleanup()


class LookupTests(DbCase):
    async def test_db_find_house_loose(self):
        await db.upsert_streets(["вул. Січових Стрільців"])
        await db.save_houses("вул. Січових Стрільців", [("89", ["15.1"], ""), ("89/Б", ["15.1"], ""), ("891", ["3.1"], "")])
        self.assertEqual((await db.find_house("вул. Січових Стрільців", "89б"))["num"], "89/Б")
        self.assertEqual((await db.find_house("вул. Січових Стрільців", "89/Б"))["num"], "89/Б")
        self.assertIsNone(await db.find_house("вул. Січових Стрільців", "89/1"))

    async def test_finds_street_from_page_list_and_house_group(self):
        posts, p = mock_site({"просп. Дмитра Яворницького": yavornytskoho()})
        with p:
            res = await dtek_site.lookup("Яворницького", "14 а")
        self.assertEqual(res.street, "просп. Дмитра Яворницького")
        self.assertEqual((res.house.num, res.house.groups), ("14А", ["3.1"]))
        self.assertEqual(posts, ["просп. Дмитра Яворницького"])  # один запит — на правильну вулицю
        self.assertIn("вул. Соколина", await db.street_names())  # перелік зі сторінки -> довідник dtek_streets

    async def test_house_not_in_dtek(self):
        _, p = mock_site({"просп. Дмитра Яворницького": yavornytskoho()})
        with p:
            res = await dtek_site.lookup("Яворницького", "99")
        self.assertEqual((res.street, res.house), ("просп. Дмитра Яворницького", None))

    async def test_unknown_street(self):
        posts, p = mock_site({})
        with p:
            res = await dtek_site.lookup("Неіснуюча", "1")
        self.assertIsNone(res.street)
        self.assertEqual(posts, [])

    async def test_no_street_list_on_page_guesses_names(self):
        bare = '<meta name="csrf-token" content="tok"><script>DisconSchedule.fact = {"update": "x"}</script>'
        posts, p = mock_site({"вул. Соколина": {"data": {"7": house(grp="5.1")}}}, page_html=bare)
        with p:
            res = await dtek_site.lookup("Соколина вулиця", "7")
        self.assertEqual((res.street, res.house.groups), ("вул. Соколина", ["5.1"]))


class HouseWatchTests(DbCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        await db.set_user(1, grp="1.2", provider="dtek", street="просп. Дмитра Яворницького", house="3")
        await db.set_user(2, grp="1.2", provider="dtek")  # без адреси — особистих пушів немає
        self.users = await db.users_with_address()

    async def run_probe(self, num3):
        houses = dtek_site.parse_houses("просп. Дмитра Яворницького", yavornytskoho(num3))
        return await dtek_site.apply_users(dtek_site.Probe(houses), self.users)

    async def test_off_extended_and_back(self):
        em = lambda end: house(EMERGENCY, "13:16 20.11.2026", end)  # noqa: E731
        out = await self.run_probe(em("18:05 20.11.2026"))
        self.assertEqual([uid for uid, _ in out], [1])
        self.assertIn("У твоєму будинку зараз немає світла", out[0][1])
        self.assertIn("просп. Дмитра Яворницького, 3", out[0][1])
        self.assertIn("екстрене відключення", out[0][1])
        self.assertIn("до <b>18:05 20.11</b>", out[0][1])
        self.assertEqual(await self.run_probe(em("18:05 20.11.2026")), [])  # без змін — тиша
        self.assertEqual(await self.run_probe(em("18:20 20.11.2026")), [])  # +15 хв — не новина
        self.assertEqual(await self.run_probe(em("19:00 20.11.2026")), [])  # +55 хв від показаного — ще ні
        out = await self.run_probe(em("19:10 20.11.2026"))  # дрібні зсуви склались у +65 хв — пуш
        self.assertIn("продовжено", out[0][1])
        self.assertNotIn("раз)", out[0][1])
        out = await self.run_probe(em("20:30 20.11.2026"))
        self.assertIn("продовжено (вже 2-й раз)", out[0][1])
        self.assertEqual(await self.run_probe(None), [])  # перший раз «світло є» — ще чекаємо (сайт блимає)
        out = await self.run_probe(None)
        self.assertIn("світло мало з'явитися", out[0][1])
        self.assertEqual(await self.run_probe(None), [])

    async def test_cek_house_is_not_watched(self):
        self.assertEqual(await self.run_probe(real_house(EMERGENCY, "13:16 20.11.2026", "18:05 20.11.2026", cek="1.2")), [])
        self.assertIsNone(await db.kv_get("house_seen:1"))

    async def test_schedule_outage_is_not_pushed_but_seen(self):
        sched = house("Стабілізаційне відключення (Згідно графіку погодинних відключень)", "16:30 20.11.2026", "20:30 20.11.2026")
        self.assertEqual(await self.run_probe(sched), [])
        seen = json.loads(await db.kv_get("house_seen:1"))
        self.assertEqual(seen["kind"], "schedule")

    async def test_group_moved_by_dtek(self):
        out = await self.run_probe(house(grp="2.1"))
        self.assertIn("тепер у групі <b>2.1</b>", out[0][1])
        self.assertEqual((await db.get_user(1))["grp"], "2.1")

    async def test_now_screen_house_block(self):
        await self.run_probe(house(EMERGENCY, "13:16 20.11.2026", "18:05 20.11.2026"))
        block = await status.house_block(await db.get_user(1))
        self.assertIn("🏠 <b>", block)
        self.assertIn("🔴 Екстрене відключення до <b>18:05", block)
        self.assertIn("сайт ДТЕК", block)
        await db.kv_set("house_seen:1", json.dumps({"kind": None, "ts": int(time.time())}))
        self.assertIn("✅ Відключень немає", await status.house_block(await db.get_user(1)))
        # опитування раз на 10 хв: дані 15-хвилинної давності — ще свіжі (інтервал + 10 хв запасу)
        await db.kv_set("house_seen:1", json.dumps({"kind": None, "ts": int(time.time()) - 15 * 60}))
        self.assertIn("✅ Відключень немає", await status.house_block(await db.get_user(1)))
        await db.kv_set("house_seen:1", json.dumps({"kind": None, "ts": int(time.time()) - 3600}))
        await db.kv_set("site_probe", json.dumps({"ok": True, "ts": int(time.time()) - 10 * 60}))
        block = await status.house_block(await db.get_user(1))
        self.assertIn("Ще не перевіряв", block)  # сайт працює — просто ще не дійшла черга
        self.assertNotIn("не відповідає", block)
        await db.kv_set("site_probe", json.dumps({"ok": False, "ts": int(time.time())}))
        self.assertIn("не відповідає", await status.house_block(await db.get_user(1)))
        self.assertIsNone(await status.house_block(await db.get_user(2)))  # без адреси

    async def test_partial_group_share_on_now(self):
        payload = {"data": {str(n): house(EMERGENCY, "10:11 20.11.2026", "18:05 20.11.2026") if n <= 3 else house()
                            for n in range(1, 21)}}  # 3 з 20 = 15% — нижче порогу пуша
        await dtek_site.apply(dtek_site.Probe(dtek_site.parse_houses("вул. Х", payload)))
        self.assertIsNone(await db.last_alert("off", "1.2", 60, "dtek"))  # групі пуша немає
        with patch.object(status, "get_schedule", AsyncMock(return_value={"today": {"1.2": []}})):
            text = await status.verdict("1.2", "dtek")
        self.assertIn("🚧 Аварія: 3 з 20 адрес до <b>18:05", text)
        self.assertIn("🟢 <b>Світло має бути</b>", text)  # 3 з 20 — не вся група
        self.assertIn("· вул. Х", text)
        self.assertNotIn("та ін.", text)
        # у мого будинку чисто, а по групі є екстрене — блок будинку лише про будинок, група — один раз нижче
        await db.kv_set("house_seen:1", json.dumps({"kind": None, "ts": int(time.time())}))
        block = await status.house_block(await db.get_user(1))
        self.assertIn("✅ Відключень немає", block)
        self.assertNotIn("3 з 20", block)
        # канал теж пише про відключення — рядок сайту не ховаємо
        await db.add_alert("ch1", "off", "1.2", "13:30", "🚨 <b>Аварійне відключення</b>", "dtek", "channel")
        with patch.object(status, "get_schedule", AsyncMock(return_value={"today": {"1.2": []}})):
            text = await status.verdict("1.2", "dtek")
        self.assertIn("3 з 20 адрес", text)  # головне — сайт
        self.assertIn("📢 Канали: аварійне відключення до 13:30", text)  # канали — другим рядком
        self.assertIn("до <b>18:05", text)

    async def test_site_check_probes_user_streets_and_pushes(self):
        bot = AsyncMock()
        houses = dtek_site.parse_houses("просп. Дмитра Яворницького",
                                        yavornytskoho(house(EMERGENCY, "13:16 20.11.2026", "18:05 20.11.2026")))
        probe = AsyncMock(return_value=dtek_site.Probe(houses))
        with patch.object(dtek_site, "probe", probe), patch.multiple(notifier, _site_next=0.0, SOURCE="dtek", CITY="dnipro"), \
                patch.object(notifier.providers, "set_notice"):
            await notifier.site_check(bot)
        streets = probe.await_args.args[0]
        self.assertEqual(streets[0], "просп. Дмитра Яворницького")  # вулиці людей — першими
        sent = [c.args for c in bot.send_message.await_args_list]
        self.assertEqual([s[0] for s in sent], [1])
        self.assertIn("У твоєму будинку зараз немає світла", sent[0][1])


class FakeMsg:
    def __init__(self, text=None, location=None):
        self.text, self.location = text, location
        self.from_user = type("U", (), {"id": 1})()
        self.answers = []

    async def answer(self, text, reply_markup=None, **kw):
        self.answers.append((text, reply_markup))


class DialogTests(DbCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        await db.set_user(1)
        self.state = FSMContext(storage=MemoryStorage(), key=StorageKey(bot_id=1, chat_id=1, user_id=1))

    async def test_text_address_sets_group_and_address(self):
        res = dtek_site.Lookup("просп. Дмитра Яворницького",
                               dtek_site.parse_houses("просп. Дмитра Яворницького", yavornytskoho())[0], 3)
        await self.state.set_state(handlers.Addr.waiting)
        m = FakeMsg("Яворницького 3")
        with patch.object(dtek_site, "lookup", AsyncMock(return_value=res)) as lk:
            await handlers.addr_text(m, self.state)
        lk.assert_awaited_once_with("Яворницького", "3")
        u = await db.get_user(1)
        self.assertEqual((u["street"], u["house"], u["grp"], u["provider"]), ("просп. Дмитра Яворницького", "3", "1.2", "dtek"))
        self.assertIsNone(await self.state.get_state())
        self.assertTrue(any("Знайшов" in t and "група <b>1.2</b>" in t for t, _ in m.answers))

    async def test_location_without_house_asks_number(self):
        await self.state.set_state(handlers.Addr.waiting)
        loc = type("L", (), {"latitude": 48.46, "longitude": 35.04})()
        m = FakeMsg(location=loc)
        with patch.object(handlers, "reverse_geocode", AsyncMock(return_value=("Соколина вулиця", None, "Дніпро"))):
            await handlers.addr_location(m, self.state)
        self.assertEqual(await self.state.get_state(), handlers.Addr.house.state)
        self.assertIn("номер будинку", m.answers[-1][0])
        res = dtek_site.Lookup("вул. Соколина", dtek_site.parse_houses("вул. Соколина", {"data": {"12": house(grp="5.1")}})[0])
        m2 = FakeMsg("12")
        with patch.object(dtek_site, "lookup", AsyncMock(return_value=res)) as lk:
            await handlers.addr_house(m2, self.state)
        lk.assert_awaited_once_with("Соколина вулиця", "12")
        self.assertEqual((await db.get_user(1))["grp"], "5.1")

    async def test_house_not_in_dtek_suggests_cek(self):
        await self.state.set_state(handlers.Addr.waiting)
        m = FakeMsg("Яворницького 99")
        with patch.object(dtek_site, "lookup", AsyncMock(return_value=dtek_site.Lookup("просп. Дмитра Яворницького", None, 3))):
            await handlers.addr_text(m, self.state)
        self.assertTrue(any("ЦЕК" in t for t, _ in m.answers))
        self.assertEqual((await db.get_user(1))["street"], "")

    async def test_cek_house_by_dtek_site(self):
        h = dtek_site.parse_houses("вул. Соколина", envelope({"12": real_house(cek="2.1")}))[0]
        await self.state.set_state(handlers.Addr.waiting)
        m = FakeMsg("Соколина 12")
        with patch.object(dtek_site, "lookup", AsyncMock(return_value=dtek_site.Lookup("вул. Соколина", h, 1))):
            await handlers.addr_text(m, self.state)
        u = await db.get_user(1)
        self.assertEqual((u["provider"], u["grp"], u["street"]), ("cek", "2.1", ""))
        self.assertTrue(any("обслуговує <b>ЦЕК</b>" in t for t, _ in m.answers))

    async def test_site_down(self):
        """Сайт закрився антиботом, будинку в кеші немає — адресу запам'ятовуємо і знайдемо при наступній перевірці."""
        await db.kv_set("dtek_streets", json.dumps(["просп. Дмитра Яворницького"], ensure_ascii=False))
        await self.state.set_state(handlers.Addr.waiting)
        m = FakeMsg("Яворницького 3")
        with patch.object(dtek_site, "lookup", AsyncMock(side_effect=ValueError("антибот"))):
            await handlers.addr_text(m, self.state)
        self.assertTrue(any("запам'ятав" in t and "просп. Дмитра Яворницького, 3" in t for t, _ in m.answers))
        self.assertEqual((await db.get_user(1))["addr_q"], "Яворницького|3")
        self.assertIsNone(await self.state.get_state())

    async def test_blocked_site_not_asked_again(self):
        """Перша спроба натрапила на антибот — наступні 15 хв адреса йде одразу в кеш / «чекає», без запиту до сайту."""
        await db.kv_set("dtek_streets", json.dumps(["просп. Дмитра Яворницького"], ensure_ascii=False))
        with patch.object(dtek_site, "lookup", AsyncMock(side_effect=ValueError("антибот"))) as lk:
            for text in ("Яворницького 3", "Яворницького 5"):
                await self.state.set_state(handlers.Addr.waiting)
                await handlers.addr_text(FakeMsg(text), self.state)
        self.assertEqual(lk.await_count, 1)
        self.assertTrue(await dtek_site.site_blocked())
        self.assertEqual((await db.get_user(1))["addr_q"], "Яворницького|5")

    async def test_site_down_house_from_cache(self):
        """Сайт закрився антиботом, але вулицю бот уже бачив — будинок і чергу беремо з кешу, а без черги — без неї."""
        await db.kv_set("dtek_streets", json.dumps(["вул. Березинська"], ensure_ascii=False))
        await db.save_houses("вул. Березинська", [("45", [], ""), ("43", ["2.1"], "")])
        await self.state.set_state(handlers.Addr.waiting)
        m = FakeMsg("березинська 45")
        with patch.object(dtek_site, "lookup", AsyncMock(side_effect=ValueError("антибот"))):
            await handlers.addr_text(m, self.state)
        u = await db.get_user(1)
        self.assertEqual((u["street"], u["house"], u["addr_q"]), ("вул. Березинська", "45", ""))
        self.assertTrue(any("Знайшов" in t and "черги немає" in t for t, _ in m.answers))

    async def _street_dir(self):
        await db.upsert_streets(["вул. Січових Стрільців", "вул. Шевченка", "пров. Шевченка"])
        await db.save_houses("вул. Січових Стрільців",
                             [("89", ["15.1"], ""), ("89/Б", ["15.1"], ""), ("12", ["3.1"], ""), ("100", ["15.1"], "")])
        await db.save_houses("вул. Шевченка", [("5", ["1.1"], "")])
        await db.save_houses("пров. Шевченка", [("7", ["2.1"], "")])

    def cb(self, i, kind=None):
        msg = FakeMsg()
        data = (kind or keyboards.HousePick)(**({"i": i} if kind is not keyboards.HousePage else {"p": i}))
        return type("CB", (), {"message": msg, "from_user": msg.from_user, "answer": AsyncMock()})(), data

    async def test_street_only_offers_houses_then_button_sets_address(self):
        await self._street_dir()
        await self.state.set_state(handlers.Addr.waiting)
        m = FakeMsg("Січових Стрільців")
        await handlers.addr_text(m, self.state)
        text, markup = m.answers[-1]
        self.assertIn("обери свій будинок (4)", text)
        labels = [b.text for row in markup.inline_keyboard for b in row]
        self.assertEqual(labels[:4], ["12", "89", "89/Б", "100"])  # за числом, не за алфавітом
        self.assertIn(keyboards.NO_HOUSE_BTN, labels)
        self.assertEqual(await self.state.get_state(), handlers.Addr.house.state)
        cb, data = self.cb(2)
        with patch.object(dtek_site, "site_blocked", AsyncMock(return_value=True)):
            await handlers.addr_house_pick(cb, data, self.state)
        u = await db.get_user(1)
        self.assertEqual((u["street"], u["house"], u["grp"]), ("вул. Січових Стрільців", "89/Б", "15.1"))
        self.assertTrue(any("Знайшов" in t for t, _ in cb.message.answers))

    async def test_wrong_number_offers_street_houses_near_first(self):
        await self._street_dir()
        await self.state.set_state(handlers.Addr.waiting)
        m = FakeMsg("Січових Стрільців 89К")
        with patch.object(dtek_site, "site_blocked", AsyncMock(return_value=True)):
            await handlers.addr_text(m, self.state)
        text, markup = m.answers[-1]
        self.assertIn("не знайшов", text)
        self.assertEqual([b.text for b in markup.inline_keyboard[0]][:2], ["89", "89/Б"])  # те саме число — першими
        self.assertEqual((await db.get_user(1))["street"], "")
        cb, data = self.cb(-1)  # «мого будинку тут немає» -> ЦЕК вручну
        await handlers.addr_house_pick(cb, data, self.state)
        self.assertTrue(any("ЦЕК" in t for t, _ in cb.message.answers))
        self.assertIsNone(await self.state.get_state())

    async def test_street_twins_ask_which_then_houses(self):
        await self._street_dir()
        await self.state.set_state(handlers.Addr.waiting)
        m = FakeMsg("Шевченка")
        await handlers.addr_text(m, self.state)
        self.assertEqual(await self.state.get_state(), handlers.Addr.pick.state)
        names = [b.text for row in m.answers[-1][1].inline_keyboard for b in row]
        self.assertEqual(set(names), {"вул. Шевченка", "пров. Шевченка"})
        cb = type("CB", (), {"message": FakeMsg(), "from_user": FakeMsg().from_user, "answer": AsyncMock()})()
        await handlers.addr_pick(cb, keyboards.StreetPick(i=names.index("пров. Шевченка")), self.state)
        self.assertIn("пров. Шевченка", cb.message.answers[-1][0])
        self.assertEqual(cb.message.answers[-1][1].inline_keyboard[0][0].text, "7")

    def test_house_kb_pages(self):
        nums = [str(i) for i in range(1, 101)]
        mk = keyboards.house_pick_kb(nums, page=1)
        rows = mk.inline_keyboard
        self.assertEqual(rows[0][0].text, "41")
        self.assertEqual([b.text for b in rows[-2]], ["◀️", "2/3", "▶️"])
        self.assertEqual(rows[-1][0].text, keyboards.NO_HOUSE_BTN)
        self.assertEqual(sum(len(r) for r in rows), 40 + 3 + 1)

    async def test_other_city(self):
        await self.state.set_state(handlers.Addr.waiting)
        loc = type("L", (), {"latitude": 50.45, "longitude": 30.52})()
        m = FakeMsg(location=loc)
        with patch.object(handlers, "reverse_geocode", AsyncMock(return_value=("Хрещатик", "1", "Київ"))):
            await handlers.addr_location(m, self.state)
        self.assertIn("не Дніпро", m.answers[-1][0])


if __name__ == "__main__":
    unittest.main()
