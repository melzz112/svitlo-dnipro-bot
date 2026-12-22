"""«У всіх є, а в мене нема»: людина натиснула «🕯 Нема світла» — пояснюємо, чому саме в неї, і що робити.

Ідемо від найточнішого: сайт ДТЕК про сам будинок -> екстрені -> графік -> аварія поруч -> датчики й сусіди ->
графік щойно скінчився. Ніхто відключення не бачить — питаємо про світло в під'їзді: воно відрізняє квартиру
(автомат) від будинку (заявка). Нічого нікуди самі не надсилаємо — лише даємо готовий текст.
"""
from dataclasses import dataclass
from datetime import datetime
from html import escape

import db
import dtek_site
import twins
from config import TZ
from providers import get_schedule
from render import hm, now_h
from status import FRESH_SEC, _forecast, _label, _recent_end, house_seen, official_outage, partial_outage, sensors_view

RECHECK_SEC = 10 * 60  # дані сайту про будинок старші — просимо позапланову перевірку вулиці
LATE_SEC = 3600  # стільки після кінця графіка «ще не дали» — звичайне запізнення
LATE_SURE_SEC = 15 * 60  # вмикають поступово: стільки чекаємо, навіть якщо в сусідів уже є
NEIGHBOUR_MIN = 60  # звіти сусідів з будинку — за стільки хвилин


@dataclass
class Diag:
    code: str  # house | emergency | schedule | accident | street | sensor | whole_house | late | local | unknown
    text: str
    ask: bool = False  # причини не видно — питаємо про світло в під'їзді


async def _near_sensors(user: dict, sch: dict, now: float) -> tuple[int, int]:
    """(зі світлом, без світла) серед живих датчиків поруч. Датчик, який без світла за СВОЇМ графіком
    (або графік щойно скінчився), про аварію в нас нічого не каже — не рахуємо."""
    prov, h = user.get("provider") or "dtek", now_h()
    on = off = 0
    for s in (await twins.alive_sensors(now)).values():
        if s.get("provider") != prov or not await twins.near(user["street"], user["house"], s["street"], s["house"],
                                                             prov, prov):
            continue
        if s["status"] == "on":
            on += 1
        elif not any(twins._off_slot({prov: sch}, prov, s.get("grp"), x) for x in (h, h - 1)):
            off += 1
    return on, off


async def _street_outages(street: str, num: str, now: float) -> int:
    """Скільки інших будинків вулиці зараз без світла не за графіком (сайт ДТЕК, обіцяний час ще не минув)."""
    marks = ",".join("?" * len(dtek_site.OUT_KINDS))
    rows = await db._all(f"SELECT end_ FROM site_houses WHERE street=? AND num!=? AND ts>=? AND kind IN ({marks})",
                         (street, num, int(now) - FRESH_SEC, *dtek_site.OUT_KINDS))
    return sum(1 for r in rows if (dtek_site.dt_ts(r["end_"] or "") or now + 1) > now)


async def diagnose(user: dict, recheck: bool = True) -> Diag:
    """recheck=False — лише порахувати (картка раз на хвилину), сайт ДТЕК позапланово не смикати."""
    now = datetime.now(TZ)
    ts = now.timestamp()
    prov = user.get("provider") or "dtek"
    grps = db.user_groups(user)
    has_addr = bool(user.get("street") and user.get("house"))

    # 1) сайт ДТЕК про сам будинок
    seen = await house_seen(user) if has_addr and prov == "dtek" else None
    age = ts - (seen or {}).get("ts", 0)
    kind = seen.get("kind") if seen and age <= FRESH_SEC else None
    tail = ""
    if recheck and has_addr and prov == "dtek" and age > RECHECK_SEC and not await dtek_site.site_blocked():
        dtek_site.poll_soon(user["street"])
        tail = "\n\n⏳ Питаю сайт ДТЕК про твій будинок. За хвилину натисни «🔄 Перевірити ще раз»."
    end = dtek_site.dt_ts(seen.get("end") or "") if kind else None
    if kind and not (kind == "schedule" and end and end <= ts):
        what = seen.get("reason") or "відключення"
        text = f"🏠 <b>{escape(what[:1].upper() + what[1:])}</b>\nТак каже сайт ДТЕК саме про твій будинок."
        if end and end > ts:
            text += f"\n⏱ Обіцяють дати до <b>{escape(dtek_site.short_dt(seen['end']))}</b>"
            if fc := await _forecast(seen, user):
                text += f"\n{fc}"
        elif end:
            text += "\n⏱ Обіцяний час уже минув, нового ДТЕК поки не назвав."
        return Diag("house", text + tail)

    # 2) екстрені в місті: графік не діє
    if await db.get_emergency(prov):
        return Diag("emergency", "🚨 <b>У місті екстрені відключення</b>\nГрафік зараз не діє, коли дадуть — "
                                 "наперед не кажуть. Швидше за все, справа не в твоїй квартирі." + tail)

    # 3) графік чи аварія на всю чергу (будинок може бути в кількох)
    sch = await get_schedule(provider=prov)
    for g in grps:
        alert, slot, _, until = await official_outage(g, prov, sch, now)
        if slot:
            return Diag("schedule", f"🗓 <b>Це відключення за графіком</b>\nГрупа {g}: світла немає до "
                                    f"<b>{hm(slot.end)}</b>. З твоєю проводкою це не пов'язано." + tail)
        if alert and not await partial_outage(g, prov, alert, slot, now):
            till = f" до <b>{escape(until)}</b>" if until else ""
            return Diag("accident", f"🚧 <b>Відключення в групі {g}</b>\n{escape(_label(alert['text']))}{till}" + tail)

    # 4) що видно навколо будинку
    on_facts = []
    if has_addr:
        if prov == "dtek" and (n := await _street_outages(user["street"], user["house"], ts)):
            return Diag("street", f"🚧 <b>Схоже, аварія поруч</b>\nСайт ДТЕК показує відключення ще на {n} "
                                  f"{'адресі' if n % 10 == 1 and n % 100 != 11 else 'адресах'} твоєї вулиці. "
                                  "Твій будинок може з'явитися там пізніше." + tail)
        link = await twins.best_link(user["street"], user["house"])
        twin = (await twins.alive_sensors(ts)).get(link["channel"]) if link else None
        near_on, near_off = await _near_sensors(user, sch, ts)
        same = await db.house_reports(user["street"], user["house"], user["id"], NEIGHBOUR_MIN)
    else:
        twin, near_on, near_off, same = None, 0, 0, {}
    views = [await sensors_view(g, prov) for g in grps]

    ended = max([e for g in grps if (e := await _recent_end(g, prov, sch, now))], default=None)
    lit = bool((twin and twin["status"] == "on") or near_on > near_off or "on" in views or same.get("on"))
    if ended and (ts - ended <= LATE_SURE_SEC or (ts - ended <= LATE_SEC and not lit)):
        at = datetime.fromtimestamp(ended, TZ).strftime("%H:%M")
        return Diag("late", f"⏳ <b>Схоже, дають із запізненням</b>\nВідключення мало скінчитися о <b>{at}</b>. "
                            "Вмикають не всіх одразу, тож зачекай ще трохи." + tail)

    if same.get("off", 0) > same.get("on", 0):
        return Diag("whole_house", "🏢 <b>Справа не лише в тобі</b>\nСусіди з твого будинку теж пишуть, що світла "
                                   "немає. Офіційної причини поки не видно — варто повідомити постачальника." + tail)
    if twin and twin["status"] == "off" or near_off > near_on or (not lit and "off" in views):
        who = (f"Датчик-близнюк {escape(twins.sensor_name(twin))}" if twin and twin["status"] == "off"
               else "Датчики в сусідніх будинках" if near_off > near_on else "Датчики твоєї групи")
        return Diag("sensor", f"📡 <b>Схоже, це відключення, а не твоя квартира</b>\n{who} теж без світла. "
                              "Офіційно про це ще не написали, таке буває в перші хвилини." + tail)

    # 5) відключення ніхто не бачить
    if same.get("on"):
        on_facts.append("сусід з твого будинку пише, що світло є")
    if twin and twin["status"] == "on":
        on_facts.append(f"датчик-близнюк {escape(twins.sensor_name(twin))} зі світлом")
    elif near_on > near_off:
        on_facts.append("датчики поруч зі світлом")
    elif "on" in views:
        on_facts.append("у більшості датчиків твоєї групи світло є")
    if lit and on_facts:
        facts = "\n".join(f"• {x}" for x in on_facts)
        return Diag("local", f"🔎 <b>Навколо світло, схоже, є</b>\n{facts}\n\nОтже, причина може бути в квартирі "
                             f"або в самому будинку.{tail}\n\n<b>Глянь: у під'їзді чи в сусідів світло є?</b>", True)
    hint = "" if has_addr else "\nВкажи адресу в налаштуваннях — тоді перевірю саме твій будинок."
    return Diag("unknown", "🔎 <b>Причини поки не бачу</b>\nЗа графіком світло має бути, про аварію не написали, "
                           f"але даних про твій будинок замало.{hint}{tail}\n\n"
                           "<b>Глянь: у під'їзді чи в сусідів світло є?</b>", True)


FLAT_TEXT = (
    "🏠 <b>Схоже, справа у твоїй квартирі</b>\n\n"
    "1. Вимкни з розеток потужне: обігрівач, чайник, бойлер.\n"
    "2. Глянь на автомати у щитку. Якщо якийсь опущений, підніми його один раз.\n"
    "3. Знову вибиває — більше не вмикай, клич електрика.\n\n"
    "⚠️ Пахне горілим, щиток гарячий або іскрить — не торкайся його. Є дим чи вогонь — дзвони <b>101</b>.\n\n"
    "<i>Автомати ввімкнені, а світла немає? Можливо, зникла одна з ліній будинку — "
    "тоді пиши в ОСББ чи управителю.</i>"
)


def house_text(user: dict) -> str:
    who = db.PROVIDER_NAME[user.get("provider") or "dtek"]
    return (f"🏢 <b>Схоже, без світла весь під'їзд або будинок</b>\n\nПовідом {who}: поки ніхто не написав, там можуть "
            "не знати про аварію. Кнопкою нижче скопіюй готовий текст і встав його у заявку.\n\n"
            "Ще напиши в ОСББ чи управителю: причина може бути в щитовій будинку.\n\n"
            "⚠️ Бачиш обірваний дріт — не підходь ближче ніж на 8 метрів і дзвони <b>101</b>.")


def claim(user: dict) -> str:
    """Текст заявки для кнопки «скопіювати» (Telegram дозволяє до 256 символів)."""
    where = f"{user['street']}, {user['house']}" if user.get("street") and user.get("house") else "[вкажіть адресу]"
    grp = ", ".join(db.user_groups(user))
    return (f"Немає світла: м. Дніпро, {where}. Станом на {datetime.now(TZ):%H:%M %d.%m.%Y}, весь під'їзд або будинок."
            + (f" Черга {grp}." if grp else "") + " Прошу перевірити.")[:256]
