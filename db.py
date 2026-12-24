import json
import re
import time
from html import escape

import aiosqlite

from config import DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
    id INTEGER PRIMARY KEY,
    grp TEXT,
    notify_on INTEGER DEFAULT 1,
    notify_min INTEGER DEFAULT 15
);
CREATE TABLE IF NOT EXISTS reports(
    user_id INTEGER, grp TEXT, status TEXT, ts INTEGER
);
CREATE TABLE IF NOT EXISTS chat_msgs(
    chat TEXT, text TEXT, district TEXT, event TEXT, ts INTEGER
);
CREATE TABLE IF NOT EXISTS alerts(
    key TEXT PRIMARY KEY, kind TEXT, grp TEXT, until TEXT, text TEXT, ts INTEGER, sent INTEGER DEFAULT 0
);
-- додаткові адреси людини (робота, батьки…); перша адреса живе в users. Усюди в коді адреса — це «людина» з id = -places.id:
-- під цим id лежить її стан (house:, card:, house_seen: …), а кому писати, каже поле uid (див. перегляд spots)
CREATE TABLE IF NOT EXISTS places(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    uid INTEGER NOT NULL,
    label TEXT NOT NULL DEFAULT '',
    provider TEXT NOT NULL DEFAULT 'dtek',
    grp TEXT,
    grp_extra TEXT NOT NULL DEFAULT '',
    street TEXT NOT NULL DEFAULT '',
    house TEXT NOT NULL DEFAULT '',
    addr_q TEXT NOT NULL DEFAULT '',
    push INTEGER NOT NULL DEFAULT 1,
    created INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS places_uid ON places(uid);
CREATE TABLE IF NOT EXISTS sent(key TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY, v TEXT);
-- останній стан кожного будинку на сайті ДТЕК (обхід усіх вулиць + перевірки вулиць підписників):
-- з нього «Зараз» рахує, скільки адрес групи без світла і на яких вулицях
CREATE TABLE IF NOT EXISTS site_houses(
    street TEXT NOT NULL, num TEXT NOT NULL, groups TEXT, kind TEXT, sub_type TEXT, start TEXT, end_ TEXT,
    cek TEXT, ts INTEGER NOT NULL, PRIMARY KEY(street, num)
);
CREATE INDEX IF NOT EXISTS site_houses_ts ON site_houses(ts);
-- довідник сайту ДТЕК: усі вулиці м. Дніпро і всі їх будинки з чергами (збирає scripts/seed_streets.py,
-- доповнює кожна успішна відповідь сайту). Будинок без черги — group_name NULL, is_no_queue = 1.
CREATE TABLE IF NOT EXISTS dtek_streets(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    raw_name TEXT NOT NULL UNIQUE,
    norm_name TEXT NOT NULL,
    last_polled_at INTEGER
);
CREATE INDEX IF NOT EXISTS dtek_streets_norm ON dtek_streets(norm_name);
CREATE TABLE IF NOT EXISTS dtek_houses(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    street_id INTEGER NOT NULL REFERENCES dtek_streets(id),
    house_raw TEXT NOT NULL,
    house_norm TEXT NOT NULL,
    operator TEXT NOT NULL DEFAULT 'dtek',
    group_name TEXT,
    is_no_queue INTEGER NOT NULL DEFAULT 0,
    updated_at INTEGER NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS dtek_houses_street_house ON dtek_houses(street_id, house_norm);
CREATE INDEX IF NOT EXISTS dtek_houses_group ON dtek_houses(group_name);
-- аварія з часом ремонту по черзі: одне зведене сповіщення групі на (черга, причина, кінець)
CREATE TABLE IF NOT EXISTS group_incidents(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    operator TEXT NOT NULL,
    group_name TEXT NOT NULL,
    street_name TEXT,
    reason TEXT NOT NULL,
    start_time INTEGER,
    end_time INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'active',
    notified_group INTEGER NOT NULL DEFAULT 0,
    updated_at INTEGER NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS group_incidents_key ON group_incidents(operator, group_name, reason, end_time);
-- останній графік YASNO по кожній черзі (ДТЕК і ЦЕК): з ним порівнюємо свіжий, щоб пушити зміни
-- завершені відключення з сайту ДТЕК (обхід міста бачить «нема світла», потім «є»): для «зазвичай дають за ~2 год»
CREATE TABLE IF NOT EXISTS outage_log(
    street TEXT NOT NULL, grp TEXT NOT NULL DEFAULT '', kind TEXT NOT NULL, reason TEXT NOT NULL DEFAULT '',
    start_ts INTEGER NOT NULL, end_ts INTEGER NOT NULL, planned_end_ts INTEGER, houses INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY(street, kind, start_ts)
);
CREATE INDEX IF NOT EXISTS outage_log_end ON outage_log(end_ts);
-- самоперевірка: що бот казав про групу і що бачили датчики Світлобота в той самий момент
CREATE TABLE IF NOT EXISTS accuracy(
    ts INTEGER NOT NULL, provider TEXT NOT NULL, grp TEXT NOT NULL, said TEXT NOT NULL, truth TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS accuracy_ts ON accuracy(ts);
CREATE TABLE IF NOT EXISTS schedule_snapshots(
    operator TEXT NOT NULL,
    day TEXT NOT NULL,
    group_name TEXT NOT NULL,
    slots_hash TEXT NOT NULL,
    slots TEXT NOT NULL,
    updated_at INTEGER NOT NULL,
    PRIMARY KEY(operator, day, group_name)
);
-- стан датчиків Світлобота з Telegram-каналів (пише userbot, читає svitlobot_check)
CREATE TABLE IF NOT EXISTS svitlobot_tg(
    channel TEXT PRIMARY KEY,
    provider TEXT,
    grp TEXT,
    status TEXT NOT NULL DEFAULT '',
    changed_at INTEGER NOT NULL DEFAULT 0,
    updated_at INTEGER NOT NULL DEFAULT 0
);
-- датчики-близнюки (twins.py): координати адрес будинків (не людей!) — щоб знайти сусідні датчики
CREATE TABLE IF NOT EXISTS house_geo(
    street TEXT NOT NULL, num TEXT NOT NULL, lat REAL, lon REAL, ts INTEGER NOT NULL, PRIMARY KEY(street, num)
);
-- зв'язок «будинок ↔ датчик, що гасне разом з ним»: candidate -> confirmed -> broken
CREATE TABLE IF NOT EXISTS twin_links(
    street TEXT NOT NULL, num TEXT NOT NULL, channel TEXT NOT NULL,
    agree INTEGER NOT NULL DEFAULT 0, disagree INTEGER NOT NULL DEFAULT 0, miss_streak INTEGER NOT NULL DEFAULT 0,
    manual INTEGER NOT NULL DEFAULT 0, state TEXT NOT NULL DEFAULT 'candidate', updated_at INTEGER,
    PRIMARY KEY(street, num, channel)
);
CREATE INDEX IF NOT EXISTS twin_links_channel ON twin_links(channel);
-- один голос будинку на одну подію датчика (event = «канал:час зміни» або «dtek:вулиця:будинок:початок»)
CREATE TABLE IF NOT EXISTS twin_votes(
    event TEXT NOT NULL, street TEXT NOT NULL, num TEXT NOT NULL, channel TEXT NOT NULL, vote INTEGER NOT NULL,
    ts INTEGER NOT NULL, PRIMARY KEY(event, street, num)
);
CREATE TABLE IF NOT EXISTS twin_polls(
    uid INTEGER NOT NULL, event TEXT NOT NULL, street TEXT NOT NULL, num TEXT NOT NULL, channel TEXT NOT NULL,
    message_id INTEGER, ts INTEGER NOT NULL, PRIMARY KEY(uid, event)
);
-- історія змін стану кожного датчика (пише userbot)
CREATE TABLE IF NOT EXISTS sensor_events(
    channel TEXT NOT NULL, status TEXT NOT NULL, ts INTEGER NOT NULL, PRIMARY KEY(channel, ts)
);
-- історія відключень кожного будинку з сайту ДТЕК (без «за графіком»)
CREATE TABLE IF NOT EXISTS house_outages(
    street TEXT NOT NULL, num TEXT NOT NULL, kind TEXT NOT NULL, start_ts INTEGER NOT NULL, end_ts INTEGER,
    src TEXT NOT NULL DEFAULT 'dtek', PRIMARY KEY(street, num, start_ts)
);
-- чесний графік (honest.py): слот відключення й на скільки хвилин пізніше / раніше кінця датчики побачили світло
CREATE TABLE IF NOT EXISTS slot_facts(
    provider TEXT NOT NULL, grp TEXT NOT NULL, start_ts INTEGER NOT NULL, end_ts INTEGER NOT NULL,
    settled INTEGER NOT NULL DEFAULT 0, delay_min INTEGER, sensors INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(provider, grp, start_ts)
);
CREATE INDEX IF NOT EXISTS house_outages_end ON house_outages(end_ts);
-- розсилки адміна (admin.py): status draft -> run -> done | stop; broadcast_to.st: '' — у черзі, sent | blocked | failed
CREATE TABLE IF NOT EXISTS broadcasts(
    id INTEGER PRIMARY KEY AUTOINCREMENT, admin INTEGER NOT NULL, msg_id INTEGER NOT NULL, aud TEXT NOT NULL DEFAULT 'all',
    btn_text TEXT NOT NULL DEFAULT '', btn_url TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'draft',
    panel_id INTEGER, created INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS broadcast_to(
    bid INTEGER NOT NULL, uid INTEGER NOT NULL, st TEXT NOT NULL DEFAULT '', PRIMARY KEY(bid, uid)
);
"""

# (таблиця, колонка, default) — додаються до існуючої БД
MIGRATIONS = [
    ("chat_msgs", "grp", "''"),
    ("chat_msgs", "street", "''"),
    ("chat_msgs", "who", "''"),
    ("chat_msgs", "provider", "''"),  # '' — не сказано (рахуємо як ДТЕК), 'cek', 'dtek'
    ("users", "provider", "'dtek'"),
    ("reports", "provider", "'dtek'"),
    ("alerts", "provider", "'dtek'"),  # 'dtek' | 'cek' | '*'
    ("alerts", "src", "'channel'"),  # 'channel' — канали-агрегатори, 'dteksite' — перевірка адрес на сайті ДТЕК
    ("users", "created", "0"),  # коли людина вперше написала боту (0 — до появи статистики)
    ("users", "seen", "0"),  # остання активність (натиснула кнопку/написала)
    ("users", "street", "''"),  # адреса людини як на сайті ДТЕК («просп. Дмитра Яворницького») — для точних пушів
    ("users", "house", "''"),  # номер будинку як на сайті («14А»). Координати не зберігаємо.
    ("users", "addr_q", "''"),
    ("users", "quiet", "0"),  # тихі години вночі: лише пуші про аварію в самому будинку
    ("users", "src", "''"),  # звідки прийшла нова людина: параметр /start (t.me/bot?start=ads) — для оцінки реклами
    ("users", "mute", "''"),  # які сповіщення людина вимкнула: sched,warn,group,house,off,on (через кому)
    ("users", "digest", "0"),
    # інші черги будинку через кому: у ~7% будинків на сайті ДТЕК 2–3 черги, і хто в якій — ДТЕК не каже
    ("users", "grp_extra", "''"),
    ("users", "name", "''"),  # ім'я і нік з Telegram — лише для адмінки (admin.py)
    ("users", "username", "''"),
    ("users", "label", "''"),  # назва першої адреси («🏠 Дім»); порожньо — «🏠 Дім»
    ("users", "push", "1"),  # пуші саме по цій адресі (коли їх кілька); notify_on — усі сповіщення людини
    ("users", "cur", "0"),  # яку адресу людина зараз дивиться: 0 — першу, інакше places.id
    ("users", "blocked", "0"),  # Telegram каже, що людина заблокувала бота; знімає /start. notify_on — лише її власний вибір
    ("users", "self_off", "0"),  # сповіщення вимкнула сама людина (0 при notify_on=0 — давній запис, причина невідома)
    ("dtek_houses", "grps", "''"),  # усі черги будинку через кому («13.1,17.1»); group_name — перша з них  # ранкове зведення одним повідомленням  # «вулиця|будинок», поки сайт ДТЕК не відповідав — знайдемо при першій успішній перевірці
]

PROVIDERS = ("dtek", "cek")
PROVIDER_NAME = {"dtek": "ДТЕК", "cek": "ЦЕК"}


async def init():
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("PRAGMA journal_mode=WAL")
        old_houses = await _old_houses(db)
        await db.executescript(SCHEMA)
        for table, col, default in MIGRATIONS:
            try:
                kind = "INTEGER" if default.isdigit() else "TEXT"
                await db.execute(f"ALTER TABLE {table} ADD COLUMN {col} {kind} DEFAULT {default}")
            except aiosqlite.OperationalError:
                pass
        await _spots_view(db)
        await db.commit()
        await _migrate_houses(db, old_houses)
        await _backfill_house_groups(db)
    await load_known_groups()


PLACE_COLS = {"label": "", "provider": "dtek", "grp": None, "grp_extra": "", "street": "", "house": "", "addr_q": "",
              "push": 1}  # своє в кожної адреси (і чисте значення), решта колонок users — самої людини


async def _spots_view(db):
    """spots — усі адреси всіх людей одним списком: рядок users + його додаткові адреси з налаштуваннями тієї ж людини.
    id — адреса (людина або -places.id), uid — кому писати. Колонки users беремо з бази: їх додають міграції."""
    async with db.execute("PRAGMA table_info(users)") as cur:
        cols = [r[1] for r in await cur.fetchall() if r[1] != "id"]
    extra = [f"{'p' if c in PLACE_COLS else 'u'}.{c}" for c in cols]
    sql = (f"CREATE VIEW spots AS SELECT id, id AS uid, {', '.join(cols)} FROM users "
           f"UNION ALL SELECT -p.id, p.uid, {', '.join(extra)} FROM places p JOIN users u ON u.id=p.uid")
    async with db.execute("SELECT sql FROM sqlite_master WHERE name='spots'") as cur:
        old = await cur.fetchone()
    if old and old[0] == sql:
        return  # база спільна з юзерботом: без потреби не прибираємо навіть на мить
    await db.execute("DROP VIEW IF EXISTS spots")
    await db.execute(sql)


async def _backfill_house_groups(db):
    """Разово: усі черги будинків з останньої перевірки сайту (site_houses) -> dtek_houses.grps.
    Раніше довідник тримав лише першу чергу будинку."""
    async with db.execute("SELECT v FROM kv WHERE k='grps_backfill'") as cur:
        if await cur.fetchone():
            return
    await db.execute(
        "UPDATE dtek_houses SET grps=(SELECT sh.groups FROM site_houses sh JOIN dtek_streets s ON s.raw_name=sh.street "
        "WHERE s.id=dtek_houses.street_id AND sh.num=dtek_houses.house_raw AND COALESCE(sh.cek,'')='' AND sh.groups LIKE '%,%') "
        "WHERE grps='' AND operator='dtek' AND EXISTS(SELECT 1 FROM site_houses sh JOIN dtek_streets s "
        "ON s.raw_name=sh.street WHERE s.id=dtek_houses.street_id AND sh.num=dtek_houses.house_raw AND COALESCE(sh.cek,'')='' "
        "AND sh.groups LIKE '%,%')")
    await db.execute("INSERT OR REPLACE INTO kv(k, v) VALUES('grps_backfill', '1')")
    await db.commit()


async def _old_houses(db) -> list[tuple] | None:
    """Стара таблиця dtek_houses(street, num, groups, cek, ts) -> її рядки; саму таблицю прибираємо."""
    async with db.execute("PRAGMA table_info(dtek_houses)") as cur:
        cols = {r[1] for r in await cur.fetchall()}
    if "street" not in cols:
        return None
    async with db.execute("SELECT street, num, groups, cek, ts FROM dtek_houses") as cur:
        rows = list(await cur.fetchall())
    await db.execute("DROP TABLE dtek_houses")
    await db.commit()
    return rows


async def _migrate_houses(db, rows: list[tuple] | None):
    """Перелік вулиць з kv і кеш будинків старого формату -> довідник dtek_streets / dtek_houses."""
    async with db.execute("SELECT v FROM kv WHERE k='dtek_streets'") as cur:
        kv = await cur.fetchone()
    if kv and kv[0]:
        await _upsert_streets(db, json.loads(kv[0]))
    by_street: dict[str, list] = {}
    for street, num, grps, cek, ts in rows or []:
        by_street.setdefault(street, []).append((num, [g for g in (grps or "").split(",") if g], cek or "", ts or 0))
    for street, houses in by_street.items():
        ts = max(h[3] for h in houses) or None
        # старий кеш (черги лише 1.1–6.2) — з його ж часом, щоб свіжий довідник сідера його перезаписав
        await _save_houses(db, street, [h[:3] for h in houses], ts, updated_at=ts or 1)
    await db.commit()


async def _exec(sql, args=()):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(sql, args)
        await db.commit()


async def insert(sql, args=()) -> int:
    """INSERT -> id нового рядка."""
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(sql, args)
        await db.commit()
        return cur.lastrowid


async def broadcast_start(bid: int, uids: list[int]) -> bool:
    """Чернетка -> черга відправки, однією транзакцією. False — її вже запустили (подвійне натискання)."""
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("UPDATE broadcasts SET status='run', created=? WHERE id=? AND status='draft'",
                               (int(time.time()), bid))
        if cur.rowcount != 1:
            return False
        await db.executemany("INSERT OR IGNORE INTO broadcast_to(bid, uid) VALUES(?,?)", [(bid, u) for u in uids])
        await db.commit()
        return True


async def _all(sql, args=()):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(sql, args) as cur:
            return [dict(r) for r in await cur.fetchall()]


def _chat_provider_sql(provider):
    """Повідомлення без згадки постачальника рахуємо як ДТЕК (більшість міста)."""
    return "provider IN ('dtek','')" if provider == "dtek" else "provider='cek'"


# --- users ---
async def get_user(uid):
    """Людина з першою адресою (id > 0; немає — створюємо) або її додаткова адреса (id < 0; немає — None)."""
    rows = await _all("SELECT * FROM spots WHERE id=?", (uid,))
    if rows:
        return rows[0]
    if uid < 0:
        return None
    now = int(time.time())
    await _exec("INSERT INTO users(id, created, seen) VALUES(?,?,?)", (uid, now, now))
    return {"id": uid, "uid": uid, "grp": None, "notify_on": 1, "notify_min": 15, "provider": "dtek", "street": "",
            "house": "", "created": now, "seen": now}


_seen_cache: dict[int, float] = {}


async def touch_user(uid: int, name: str = "", username: str = ""):
    """Остання активність людини (й ім'я з Telegram для адмінки); пишемо в БД не частіше раза на хвилину."""
    now = time.time()
    if now - _seen_cache.get(uid, 0) < 60:
        return
    _seen_cache[uid] = now
    await get_user(uid)
    await _exec("UPDATE users SET seen=? WHERE id=?", (int(now), uid))
    if name:
        await _exec("UPDATE users SET name=?, username=? WHERE id=?", (name[:64], username, uid))


async def bump(name: str, n: int = 1):
    """Лічильник за добу (для /stats): ключ stat:<name>:YYYY-MM-DD за київським часом."""
    from datetime import datetime

    from config import TZ

    key = f"stat:{name}:{datetime.now(TZ):%Y-%m-%d}"
    await kv_set(key, str(int(await kv_get(key) or 0) + n))


async def set_user(uid, **fields):
    """uid < 0 — додаткова адреса: її поля пишемо в places, спільні (сповіщення, тихі години) — самій людині."""
    u = await get_user(uid)
    if not u:
        return  # адресу вже видалили
    for k, v in fields.items():
        if uid < 0 and k in PLACE_COLS:
            await _exec(f"UPDATE places SET {k}=? WHERE id=?", (v, -uid))
        else:
            await _exec(f"UPDATE users SET {k}=? WHERE id=?", (v, u["uid"]))


# --- кілька адрес однієї людини ---
MAX_PLACES = 6
HOME = "🏠 Дім"
PLACE_KEYS = ("house", "house_seen", "house_log", "housemsg", "twin_closed", "grp_pin", "card", "card_done")  # kv адреси


def is_set(u: dict | None) -> bool:
    """Адресу чи групу вже вказали (порожня — людина ще додає її або кинула на півдорозі)."""
    return bool(u and (u.get("grp") or u.get("addr_q") or (u.get("street") and u.get("house"))))


def label(u: dict) -> str:
    return u.get("label") or HOME


async def places(uid: int) -> list[dict]:
    """Адреси людини, перша — з users. Порожніх немає."""
    return [u for u in await _all("SELECT * FROM spots WHERE uid=? ORDER BY id<0, ABS(id)", (uid,)) if is_set(u)]


async def place_target(uid: int) -> dict:
    """Адреса, яку людина зараз дивиться чи додає (додає — ще порожня)."""
    u = await get_user(uid)
    return (await _own(uid, -u["cur"]) if u.get("cur") else None) or u


async def _own(uid: int, pid: int) -> dict | None:
    u = await get_user(pid) if pid < 0 else None
    return u if u and u["uid"] == uid else None


async def place_open(uid: int, pid: int) -> dict:
    """Перейти на адресу pid (чужу чи видалену — на першу)."""
    u = await _own(uid, pid) or await get_user(uid)
    await _exec("UPDATE users SET cur=? WHERE id=?", (max(-u["id"], 0), uid))
    return u


async def place_current(uid: int) -> dict:
    """Те саме для екранів: недодану адресу прибираємо й повертаємось до першої."""
    u = await place_target(uid)
    if u["id"] < 0 and not is_set(u):
        await place_del(u["id"])
        u = await get_user(uid)
    return u


async def place_add(uid: int, name: str) -> dict | None:
    """Нова порожня адреса, одразу поточна. None — адрес уже MAX_PLACES."""
    await place_current(uid)
    have = await places(uid)
    if len(have) >= MAX_PLACES:
        return None
    pid = await insert("INSERT INTO places(uid, label, created) VALUES(?,?,?)",
                       (uid, free_label(name, [label(u) for u in have]), int(time.time())))
    return await place_open(uid, -pid)


def free_label(name: str, taken: list[str]) -> str:
    """«🏠 Дім» зайнято -> «🏠 Дім 2»."""
    n, out = 2, name
    while out in taken:
        out, n = f"{name} {n}", n + 1
    return out


async def place_del(pid: int):
    """Прибрати адресу. Першу — разом з групою; її місце займає наступна (з усім своїм станом)."""
    u = await get_user(pid)
    if not u:
        return
    nxt = next((x for x in await places(u["uid"]) if x["id"] < 0), None) if pid > 0 else None
    async with aiosqlite.connect(DB_PATH) as db:
        for k in PLACE_KEYS:
            await db.execute("DELETE FROM kv WHERE k=?", (f"{k}:{pid}",))
        await db.execute("DELETE FROM reports WHERE user_id=?", (pid,))
        if pid > 0:
            vals = [nxt[c] for c in PLACE_COLS] if nxt else [*PLACE_COLS.values()]
            await db.execute(f"UPDATE users SET {', '.join(f'{c}=?' for c in PLACE_COLS)} WHERE id=?", (*vals, pid))
            if nxt:
                for k in PLACE_KEYS:
                    await db.execute("UPDATE kv SET k=? WHERE k=?", (f"{k}:{pid}", f"{k}:{nxt['id']}"))
                await db.execute("UPDATE reports SET user_id=? WHERE user_id=?", (pid, nxt["id"]))
        if gone := (pid if pid < 0 else nxt["id"] if nxt else 0):
            await db.execute("DELETE FROM places WHERE id=?", (-gone,))
        await db.execute("UPDATE users SET cur=0 WHERE id=?", (u["uid"],))
        if not await (await db.execute("SELECT 1 FROM places WHERE uid=?", (u["uid"],))).fetchone():
            await db.execute("UPDATE users SET push=1 WHERE id=?", (u["uid"],))  # одна адреса — окремого вимикача вже немає
        await db.commit()


async def place_header(u: dict, grp: str | None = None, text: str = "") -> str:
    """Перший рядок пуша: про яку адресу мова. Одна адреса — порожньо. grp — пуш про групу: усі адреси людини в ній
    (крім тих, про чий будинок уже є точніші дані). text — сам пуш: вулицю, яка в ньому вже є, не повторюємо."""
    all_ = await places(u["uid"])
    if len(all_) < 2:
        return ""
    if grp:
        prov = u.get("provider") or "dtek"
        same = [x for x in all_ if grp in user_groups(x) and (x.get("provider") or "dtek") == prov
                and (x["id"] == u["id"] or not await kv_get(f"house:{x['id']}"))]
        if len(same) > 1:
            return f"<b>{escape(', '.join(label(x) for x in same))}</b>\n"
    where = f" · {escape(u['street'])}, {escape(u['house'])}" if u.get("street") and u.get("house") else ""
    return f"<b>{escape(label(u))}</b>{'' if u.get('street') and escape(u['street']) in text else where}\n"


def once(users: list[dict], seen: set | None = None):
    """По одній адресі на людину: дім і робота в одній групі — один пуш, а не два."""
    seen = set() if seen is None else seen
    for u in users:
        if u["uid"] not in seen:
            seen.add(u["uid"])
            yield u


def wants_push(u: dict) -> bool:
    """Чи слати сповіщення по цій адресі: людина не вимкнула всі чи саме ці й не заблокувала бота."""
    return bool(u.get("notify_on", 1)) and bool(u.get("push", 1)) and not u.get("blocked")


def user_groups(u: dict) -> list[str]:
    """Усі черги людини: обрана + інші черги її будинку (у будинку з кількома чергами стежимо за всіма)."""
    out = [u["grp"]] if u.get("grp") else []
    return out + [g for g in (u.get("grp_extra") or "").split(",") if g and g not in out]


async def users_with_group():
    return await _all("SELECT * FROM spots WHERE grp IS NOT NULL ORDER BY id<0, ABS(id)")


async def users_with_address():
    """Абоненти ДТЕК, які вказали адресу, — за їх будинками стежимо на сайті ДТЕК."""
    return await _all("SELECT * FROM spots WHERE street!='' AND house!='' AND provider='dtek' ORDER BY id<0, ABS(id)")


async def users_addr_pending():
    """Адреса чекає на сайт ДТЕК: [{"id", "addr_q": "березинська|45", ...}]."""
    return await _all("SELECT * FROM spots WHERE addr_q!=''")


# --- довідник вулиць і будинків сайту ДТЕК (адреса знаходиться за 0 запитів до сайту) ---
def _house_row(num: str, grps: list[str], cek: str) -> tuple[str, str, str, str | None, int, str]:
    """Будинок з відповіді сайту -> (house_raw, house_norm, operator, group_name, is_no_queue, grps)."""
    import groups as G
    from address import norm_house

    if cek:
        grp, operator, all_ = G.from_cek(cek), "cek", []
    else:
        all_ = G.sort(g for g in grps if G.is_group(g))
        grp, operator = next(iter(all_), None), "dtek"
    return str(num), norm_house(num), operator, grp, int(grp is None), ",".join(all_)


async def _upsert_streets(db, names) -> int:
    from address import street_core

    rows = [(n.strip(), street_core(n)) for n in names if isinstance(n, str) and n.strip()]
    before = db.total_changes
    await db.executemany("INSERT OR IGNORE INTO dtek_streets(raw_name, norm_name) VALUES(?,?)", rows)
    return db.total_changes - before


async def _street_id(db, name: str) -> int:
    from address import street_core

    await db.execute("INSERT OR IGNORE INTO dtek_streets(raw_name, norm_name) VALUES(?,?)", (name, street_core(name)))
    async with db.execute("SELECT id FROM dtek_streets WHERE raw_name=?", (name,)) as cur:
        return (await cur.fetchone())[0]


async def _save_houses(db, street: str, houses, polled_at: int | None, updated_at: int | None = None):
    sid = await _street_id(db, street)
    now = int(updated_at or time.time())
    await db.executemany(
        "INSERT INTO dtek_houses(street_id, house_raw, house_norm, operator, group_name, is_no_queue, grps, updated_at) "
        "VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(street_id, house_norm) DO UPDATE SET house_raw=excluded.house_raw, "
        "operator=excluded.operator, group_name=excluded.group_name, is_no_queue=excluded.is_no_queue, "
        "grps=excluded.grps, updated_at=excluded.updated_at",
        [(sid, *_house_row(num, grps, cek), now) for num, grps, cek in houses],
    )
    if polled_at:
        await db.execute("UPDATE dtek_streets SET last_polled_at=? WHERE id=?", (polled_at, sid))


async def upsert_streets(names) -> int:
    """Перелік вулиць з сайту ДТЕК -> dtek_streets. Повертає, скільки нових."""
    async with aiosqlite.connect(DB_PATH) as db:
        n = await _upsert_streets(db, names)
        await db.commit()
        return n


async def street_names() -> list[str]:
    rows = await _all("SELECT raw_name FROM dtek_streets ORDER BY raw_name")
    if rows:
        return [r["raw_name"] for r in rows]
    return json.loads(await kv_get("dtek_streets") or "[]")


async def save_houses(street: str, houses: list[tuple[str, list[str], str]]):
    """Відповідь сайту по вулиці [(номер, [черги], cek)] -> dtek_houses; вулицю позначаємо опитаною.
    Порожня відповідь теж рахується: вулицю опитали, будинків ДТЕК на ній немає."""
    import groups as G

    async with aiosqlite.connect(DB_PATH) as db:
        await _save_houses(db, street, houses, int(time.time()))
        await db.commit()
    G.register(g for _, grps, cek in houses if not cek for g in grps)


async def unpolled_streets() -> list[str]:
    """Вулиці, яких ще не опитали (докачка сідера після Ctrl+C)."""
    rows = await _all("SELECT raw_name FROM dtek_streets WHERE last_polled_at IS NULL ORDER BY id")
    return [r["raw_name"] for r in rows]


def _cached(r: dict) -> dict:
    cek = r["operator"] == "cek"
    grps = [g for g in (r.get("grps") or "").split(",") if g] or ([r["group_name"]] if r["group_name"] else [])
    return {"num": r["house_raw"], "groups": [] if cek else grps,
            "cek": (f"ЦЕК {r['group_name'] or ''}".strip() if cek else ""), "operator": r["operator"],
            "group_name": r["group_name"], "is_no_queue": r["is_no_queue"], "ts": r["updated_at"]}


_HOUSE_SQL = "SELECT h.* FROM dtek_houses h JOIN dtek_streets s ON s.id=h.street_id WHERE s.raw_name=?"


async def cached_houses(street: str) -> list[dict]:
    """Будинки вулиці з довідника: [{"num", "groups", "cek", "operator", "group_name", "is_no_queue", "ts"}]."""
    return [_cached(r) for r in await _all(_HOUSE_SQL, (street,))]


async def find_house(street: str, house: str) -> dict | None:
    """Будинок з довідника за нормалізованим номером — без жодного запиту до сайту."""
    from address import ENTRANCE_SEP, has_letter, house_key, norm_house

    want = norm_house(house)
    rows = await _all(_HOUSE_SQL + " AND h.house_norm=?", (street, want))
    if not rows and has_letter(want):
        key = house_key(want)  # «89б» -> «89/Б», «134 К1» -> «134/К.1»
        digits = re.match(r"\d*", want).group()
        rows = [r for r in await _all(_HOUSE_SQL + " AND h.house_norm LIKE ?", (street, digits + "%"))
                if house_key(r["house_norm"]) == key]
    if not rows and ENTRANCE_SEP in want:  # ДТЕК не ділить будинок на під'їзди — тоді сам будинок
        return await find_house(street, want.split(ENTRANCE_SEP)[0])
    return _cached(rows[0]) if rows else None


async def street_polled(street: str) -> bool:
    rows = await _all("SELECT last_polled_at FROM dtek_streets WHERE raw_name=?", (street,))
    return bool(rows and rows[0]["last_polled_at"])


async def save_site_houses(street: str, rows: list[tuple]):
    """Свіжа відповідь сайту по вулиці -> site_houses: (num, groups, kind, sub_type, start, end, cek).
    Будинки, яких у відповіді вже немає, прибираємо, щоб не висіли зі старим станом."""
    now = int(time.time())
    before = {r["num"]: r["kind"] for r in await _all("SELECT num, kind FROM site_houses WHERE street=?", (street,))}
    await _log_house_outages(street, before, rows, now)
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("DELETE FROM site_houses WHERE street=?", (street,))
        await db.executemany(
            "INSERT OR REPLACE INTO site_houses(street, num, groups, kind, sub_type, start, end_, cek, ts) "
            "VALUES(?,?,?,?,?,?,?,?,?)", [(street, *r, now) for r in rows])
        await db.commit()


def _is_out(kind) -> bool:
    return bool(kind) and kind != "schedule"  # «за графіком» — не аварія будинку


async def _log_house_outages(street: str, before: dict, rows: list[tuple], now: int):
    """Історія відключень кожного будинку (house_outages) для звірки з датчиками-близнюками. Будинку немає у
    відповіді — нічого не закриваємо (сайт інколи віддає вулицю не повністю)."""
    from dtek_site import dt_ts

    for num, _groups, kind, _sub, start, _end, _cek in rows:
        was, now_out = _is_out(before.get(num)), _is_out(kind)
        if now_out and not was:
            await house_outage_open(street, num, kind, min(dt_ts(start) or now, now))
        elif was and not now_out:
            await house_outage_close(street, num, now)


async def site_houses(since: int) -> list[dict]:
    return await _all("SELECT * FROM site_houses WHERE ts>=?", (since,))


async def site_street_ts() -> dict[str, int]:
    """Коли кожну вулицю востаннє бачили на сайті."""
    return {r["street"]: r["t"] for r in await _all("SELECT street, MAX(ts) t FROM site_houses GROUP BY street")}


async def directory_stats() -> dict:
    return (await _all(
        "SELECT (SELECT COUNT(*) FROM dtek_streets) streets, "
        "(SELECT COUNT(*) FROM dtek_streets WHERE last_polled_at IS NOT NULL) polled, "
        "(SELECT COUNT(*) FROM dtek_houses) houses, "
        "(SELECT COUNT(*) FROM dtek_houses WHERE is_no_queue=1 AND operator='dtek') no_queue"
    ))[0]


async def load_known_groups() -> list[str]:
    """Черги з довідника будинків і знімків YASNO -> реєстр groups (кнопки, розбір текстів з чатів)."""
    import groups as G

    rows = await _all(
        "SELECT DISTINCT group_name g FROM dtek_houses WHERE group_name IS NOT NULL AND operator='dtek' "
        "UNION SELECT DISTINCT group_name FROM schedule_snapshots"
    )
    G.register(r["g"] for r in rows)
    return G.known()


ADDR_FAIL_KEEP = 100


async def log_addr_fail(street: str, house: str, why: str, picked: str = "", uid: int = 0):
    """Адреса, яку бот не знайшов — щоб бачити в /db, чого бракує в пошуку. uid не показуємо, лише щоб
    знати, чи людина потім таки додала адресу (чи обрала чергу вручну)."""
    items = json.loads(await kv_get("addr_fail") or "[]")
    items.append({"ts": int(time.time()), "q": street[:60], "house": house[:12], "why": why, "picked": picked[:60],
                  "u": uid})
    await kv_set("addr_fail", json.dumps(items[-ADDR_FAIL_KEEP:], ensure_ascii=False))
    await bump(f"addr_{why}")


async def log_addr_ok(street: str, house: str, how: str = ""):
    """Адресу знайдено й збережено (ДТЕК чи ЦЕК) — у стрічку /db і лічильник."""
    items = json.loads(await kv_get("addr_ok") or "[]")
    items.append({"ts": int(time.time()), "street": street[:60], "house": house[:12], "how": how[:30]})
    await kv_set("addr_ok", json.dumps(items[-ADDR_FAIL_KEEP:], ensure_ascii=False))
    await bump("addr_ok")


async def addr_oks(limit: int = 10) -> list[dict]:
    return json.loads(await kv_get("addr_ok") or "[]")[-limit:]


async def addr_fails(limit: int = 10) -> list[dict]:
    return json.loads(await kv_get("addr_fail") or "[]")[-limit:]


async def users_in_group(operator: str, grp: str) -> list[dict]:
    return await _all("SELECT * FROM spots WHERE (grp=? OR ','||grp_extra||',' LIKE '%,'||?||',%') "
                      "AND COALESCE(provider,'dtek')=? AND notify_on=1 AND push=1 AND blocked=0 ORDER BY id<0, ABS(id)", (grp, grp, operator))


# --- аварії по чергах: одне зведене сповіщення групі на (черга, причина, кінець) ---
async def upsert_incident(operator: str, grp: str, street: str | None, reason: str,
                          start_ts: int | None, end_ts: int) -> tuple[int, bool]:
    """-> (id, новий?). Той самий (черга, причина, кінець) з сусідньої вулиці чи з каналу — той самий інцидент."""
    now = int(time.time())
    key = (operator, grp, reason, int(end_ts))
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(
            "INSERT OR IGNORE INTO group_incidents(operator, group_name, street_name, reason, start_time, end_time, "
            "status, notified_group, updated_at) VALUES(?,?,?,?,?,?,'active',0,?)",
            (operator, grp, street, reason, start_ts, int(end_ts), now),
        )
        new = cur.rowcount > 0
        if not new:
            await db.execute(
                "UPDATE group_incidents SET updated_at=?, street_name=COALESCE(street_name, ?), "
                "start_time=COALESCE(MIN(start_time, ?), start_time, ?) "
                "WHERE operator=? AND group_name=? AND reason=? AND end_time=?",
                (now, street, start_ts, start_ts, *key),
            )
        async with db.execute(
            "SELECT id FROM group_incidents WHERE operator=? AND group_name=? AND reason=? AND end_time=?", key
        ) as c:
            iid = (await c.fetchone())[0]
        await db.commit()
    return iid, new


async def expire_incidents(now: int | None = None):
    await _exec("UPDATE group_incidents SET status='ended' WHERE status='active' AND end_time<=?",
                (int(now or time.time()),))


async def end_incidents_except(operator: str, streets: set[str], keep: set[int]):
    """Інциденти сайту ДТЕК з цих вулиць, яких у свіжій відповіді вже немає, -> ended."""
    if not streets:
        return
    marks = ",".join("?" * len(streets))
    rows = await _all(f"SELECT id FROM group_incidents WHERE operator=? AND status='active' AND street_name IN ({marks})",
                      (operator, *streets))
    for r in rows:
        if r["id"] not in keep:
            await _exec("UPDATE group_incidents SET status='ended', updated_at=? WHERE id=?", (int(time.time()), r["id"]))


async def pending_incidents() -> list[dict]:
    """Ще не розіслані групі й ще не скінчені."""
    await expire_incidents()
    return await _all("SELECT * FROM group_incidents WHERE notified_group=0 AND status='active'"
                      + _no_channel_incidents_sql() + " ORDER BY id")


async def mark_incident_notified(iid: int):
    await _exec("UPDATE group_incidents SET notified_group=1 WHERE id=?", (iid,))


async def notified_incidents(operator: str, grp: str, reason: str, exclude: int, now: int | None = None) -> list[dict]:
    """Уже розіслані групі інциденти з тією ж причиною, чий час ремонту ще не минув (навіть якщо їх замінив
    новий з іншим кінцем) — щоб «+14 хв» не був новиною, а «+2 год» був «продовжено»."""
    return await _all(
        "SELECT * FROM group_incidents WHERE operator=? AND group_name=? AND reason=? AND notified_group=1 "
        "AND end_time>? AND id!=? ORDER BY updated_at DESC, id DESC",
        (operator, grp, reason, int(now or time.time()), exclude),
    )


async def extensions_today(operator: str, grp: str, reason: str) -> int:
    rows = await _all("SELECT COUNT(*) n FROM group_incidents WHERE operator=? AND group_name=? AND reason=? "
                      "AND notified_group=1 AND updated_at>?", (operator, grp, reason, int(time.time()) - 18 * 3600))
    return max(0, rows[0]["n"] - 1)


async def active_incidents(operator: str, grp: str, now: int | None = None) -> list[dict]:
    return await _all(
        "SELECT * FROM group_incidents WHERE operator=? AND group_name=? AND status='active' AND end_time>? "
        + _no_channel_incidents_sql() + " "
        "ORDER BY end_time DESC", (operator, grp, int(now or time.time())),
    )


# --- знімки графіків YASNO по чергах ---
async def get_snapshots(operator: str, day: str) -> dict[str, dict]:
    rows = await _all("SELECT * FROM schedule_snapshots WHERE operator=? AND day=?", (operator, day))
    return {r["group_name"]: r for r in rows}


async def has_snapshots(operator: str) -> bool:
    return bool(await _all("SELECT 1 FROM schedule_snapshots WHERE operator=? LIMIT 1", (operator,)))


async def save_snapshots(operator: str, day: str, rows: list[tuple[str, str, str]]):
    """rows: [(черга, хеш, слоти JSON)]. Знімки старші за 3 дні прибираємо."""
    from datetime import datetime, timedelta

    from config import TZ

    now = int(time.time())
    old = (datetime.now(TZ).date() - timedelta(days=3)).isoformat()
    async with aiosqlite.connect(DB_PATH) as db:
        await db.executemany(
            "INSERT OR REPLACE INTO schedule_snapshots(operator, day, group_name, slots_hash, slots, updated_at) "
            "VALUES(?,?,?,?,?,?)", [(operator, day, g, h, sl, now) for g, h, sl in rows],
        )
        await db.execute("DELETE FROM schedule_snapshots WHERE operator=? AND day<?", (operator, old))
        await db.commit()


# --- звіти з кнопок бота ---
async def add_report(uid, grp, status, provider="dtek"):
    await _exec("DELETE FROM reports WHERE user_id=?", (uid,))  # один актуальний звіт на людину
    await _exec(
        "INSERT INTO reports(user_id, grp, status, ts, provider) VALUES(?,?,?,?,?)",
        (uid, grp, status, int(time.time()), provider),
    )


async def report_stats(grp, minutes=30, provider="dtek"):
    since = int(time.time()) - minutes * 60
    rows = await _all(
        "SELECT status, COUNT(*) c FROM reports WHERE grp=? AND provider=? AND ts>=? GROUP BY status",
        (grp, provider, since),
    )
    return {r["status"]: r["c"] for r in rows}


async def del_report(uid):
    await _exec("DELETE FROM reports WHERE user_id=?", (uid,))


async def own_report(uid: int, max_age: int) -> tuple[str, int] | None:
    """Що людина сама відмітила за останні max_age секунд: (on | off, коли) або None."""
    rows = await _all("SELECT status, ts FROM reports WHERE user_id=? AND ts>=? ORDER BY ts DESC LIMIT 1",
                      (uid, int(time.time()) - max_age))
    return (rows[0]["status"], rows[0]["ts"]) if rows else None


async def house_reports(street: str, house: str, exclude: int, minutes: int = 60) -> dict[str, int]:
    """Що відмітили інші люди з того самого будинку: {"on": n, "off": n}."""
    rows = await _all("SELECT r.status, COUNT(*) c FROM reports r JOIN spots u ON u.id=r.user_id "
                      "WHERE u.street=? AND u.house=? AND u.uid!=COALESCE((SELECT uid FROM spots WHERE id=?), 0) AND r.ts>=? GROUP BY r.status",
                      (street, house, exclude, int(time.time()) - minutes * 60))
    return {r["status"]: r["c"] for r in rows}


# --- повідомлення з чатів ---
REPEAT_SEC = 12 * 3600  # той самий текст від тієї ж людини за 12 год — спам, не новий звіт


async def add_chat_msg(chat, text, district, event, groups=(), street=None, who="", provider="") -> bool:
    """who — хеш автора (не сам ID): щоб рахувати різних людей, а не повідомлення.
    Емодзі-флуд стискаємо; повтор того самого тексту від тієї ж людини не зберігаємо -> False."""
    from parse import chat_key, clean_chat_text

    text = clean_chat_text(text)
    if who:
        key = chat_key(text)
        for r in await _all("SELECT text FROM chat_msgs WHERE who=? AND ts>=?", (who, int(time.time()) - REPEAT_SEC)):
            if chat_key(r["text"]) == key:
                return False
    await _exec(
        "INSERT INTO chat_msgs(chat, text, district, event, ts, grp, street, who, provider) VALUES(?,?,?,?,?,?,?,?,?)",
        (chat, text, district, event, int(time.time()), ",".join(groups), street or "", who, provider),
    )
    return True


async def crowd(minutes=15, provider="dtek"):
    """По групах: різні люди «є»/«нема» з чатів і з кнопок бота + згадані райони/вулиці.
    {"1.2": {"on": {who,...}, "off": {...}, "places": Counter}}"""
    from collections import Counter

    since = int(time.time()) - minutes * 60
    out: dict = {}

    def slot(g):
        return out.setdefault(g, {"on": set(), "off": set(), "places": Counter()})

    latest: dict[tuple, str] = {}  # (група, людина) -> її ОСТАННІЙ стан: «дали», потім «знову нема» = нема
    rows = await _all(
        f"SELECT * FROM chat_msgs WHERE ts>=? AND grp!='' AND {_chat_provider_sql(provider)} ORDER BY ts", (since,)
    )
    for r in rows:
        who = r["who"] or f"m{r['ts']}{r['text'][:20]}"
        for g in r["grp"].split(","):
            latest[(g, who)] = r["event"]
            for p in (r["district"], r["street"]):
                if p and r["event"] == "on":
                    slot(g)["places"][p] += 1
    for (g, who), ev in latest.items():
        slot(g)[ev].add(who)
    for r in await _all("SELECT * FROM reports WHERE ts>=? AND provider=?", (since, provider)):
        slot(r["grp"])[r["status"]].add(f"bot{r['user_id']}")
    return out


async def crowd_people(grp: str, provider: str, since: float) -> dict[str, tuple[str, int]]:
    """Хто що писав про групу з моменту since: {людина: (останній стан, коли)}. Для екрана «Зараз»."""
    out: dict[str, tuple[str, int]] = {}
    rows = await _all(
        f"SELECT who, event, ts, text FROM chat_msgs WHERE ts>=? AND (','||grp||',') LIKE ? AND "
        f"{_chat_provider_sql(provider)} ORDER BY ts",
        (int(since), f"%,{grp},%"),
    )
    for r in rows:
        out[r["who"] or f"m{r['ts']}{r['text'][:20]}"] = (r["event"], r["ts"])
    for r in await _all(
        "SELECT user_id, status, ts FROM reports WHERE grp=? AND provider=? AND ts>=? ORDER BY ts",
        (grp, provider, int(since)),
    ):
        out[f"bot{r['user_id']}"] = (r["status"], r["ts"])
    return out


def _no_channel_incidents_sql() -> str:
    """Інциденти з каналів — без вулиці (сайт ДТЕК завжди дає вулицю); при CHANNEL_ALERTS=false їх не беремо."""
    import config

    return "" if config.CHANNEL_ALERTS else " AND street_name IS NOT NULL"


def _no_channel_sql() -> str:
    """Аварії з Telegram-каналів вимкнені (CHANNEL_ALERTS=false) — лише сайт ДТЕК."""
    import config

    return "" if config.CHANNEL_ALERTS else " AND COALESCE(src,'channel')!='channel'"


async def off_alerts(grp: str, provider: str, hours=12):
    since = int(time.time()) - hours * 3600
    return await _all(
        "SELECT * FROM alerts WHERE kind='off' AND grp=? AND provider IN (?, '*') AND ts>=?" + _no_channel_sql()
        + " ORDER BY ts", (grp, provider, since),
    )


async def chat_stats(minutes=30, provider="dtek"):
    """{"1.1": {"off": 5, "on": 1}, ...} — скільки різних людей з чатів пишуть «є»/«нема» (від кожної — останнє)."""
    since = int(time.time()) - minutes * 60
    latest: dict[tuple[str, str], str] = {}
    for r in await _all(
        f"SELECT grp, event, who, ts, text FROM chat_msgs WHERE ts>=? AND grp!='' AND {_chat_provider_sql(provider)} "
        "ORDER BY ts", (since,)
    ):
        who = r["who"] or f"m{r['ts']}{r['text'][:20]}"
        for g in r["grp"].split(","):
            latest[(g, who)] = r["event"]
    out: dict[str, dict[str, int]] = {}
    for (g, _), ev in latest.items():
        out.setdefault(g, {}).setdefault(ev, 0)
        out[g][ev] += 1
    return out


async def recent_chat_msgs(grp, provider="dtek", hours=2, limit=10):
    """Лише повідомлення, де згадано саме цю групу, і лише свого постачальника. Той самий текст від тієї ж
    людини — один раз (найсвіжіший), навіть якщо вона вставила його 8 разів."""
    from parse import chat_key

    since = int(time.time()) - hours * 3600
    rows = await _all(
        f"SELECT * FROM chat_msgs WHERE ts>=? AND (','||grp||',') LIKE ? AND {_chat_provider_sql(provider)} "
        "ORDER BY ts DESC LIMIT ?",
        (since, f"%,{grp},%", limit * 10),
    )
    out, seen = [], set()
    for r in rows:
        k = (r["who"], chat_key(r["text"])) if r["who"] else (r["ts"], r["text"])
        if k in seen:
            continue
        seen.add(k)
        out.append(r)
        if len(out) >= limit:
            break
    return out


# --- alerts з каналів ---
async def add_alert(key, kind, grp, until, text, provider="dtek", src="channel", sent=0) -> bool:
    """sent=1 — лише для стану («Зараз», «люди пишуть») без пуша: групі вже пише інцидент (group_incidents)."""
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(
            "INSERT OR IGNORE INTO alerts(key, kind, grp, until, text, ts, provider, src, sent) VALUES(?,?,?,?,?,?,?,?,?)",
            (key, kind, grp, until, text, int(time.time()), provider, src, sent),
        )
        await db.commit()
        return cur.rowcount > 0


async def pending_alerts(max_age_min=30):
    since = int(time.time()) - max_age_min * 60
    await _exec("UPDATE alerts SET sent=1 WHERE sent=0 AND ts<?", (since,))  # старе не розсилаємо
    return await _all("SELECT * FROM alerts WHERE sent=0 ORDER BY ts")


async def mark_alert_sent(key):
    await _exec("UPDATE alerts SET sent=1 WHERE key=?", (key,))


async def last_alert(kind, grp, minutes, provider="dtek", src=None):
    since = int(time.time()) - int(minutes * 60)
    rows = await _all(
        "SELECT * FROM alerts WHERE kind=? AND grp=? AND provider IN (?, '*') AND ts>=?"
        + (" AND src=?" if src else _no_channel_sql()) + " ORDER BY ts DESC LIMIT 1",
        (kind, grp, provider, since) + ((src,) if src else ()),
    )
    return rows[0] if rows else None


async def latest_alert(grp, hours=6, provider="dtek"):
    since = int(time.time()) - hours * 3600
    rows = await _all(
        "SELECT * FROM alerts WHERE (grp=? OR grp='*') AND provider IN (?, '*') AND ts>=?" + _no_channel_sql()
        + " ORDER BY ts DESC LIMIT 1", (grp, provider, since),
    )
    return rows[0] if rows else None


# --- резервні графіки з постів у Telegram-каналах ---
async def save_channel_schedule(provider: str, day: str, groups: dict, updated: str, post_ts: float | None = None):
    """day 'YYYY-MM-DD'; groups {"1.1": [[9.5, 13.0], ...]}. Злиття: коригування може мати не всі групи.
    post_ts — час поста: групу оновлюємо лише новішим постом (вчорашній «графік на завтра» з іншого
    каналу не затре сьогоднішнє «Оновлений графік»)."""
    post_ts = time.time() if post_ts is None else post_ts
    cur = json.loads(await kv_get(f"gpv:{provider}:{day}") or "{}")
    stamps = json.loads(await kv_get(f"gpvts:{provider}:{day}") or "{}")
    fresh = {g: v for g, v in groups.items() if post_ts >= stamps.get(g, 0)}
    if not fresh:
        return False
    cur.update({g: [list(x) for x in v] for g, v in fresh.items()})
    stamps.update({g: post_ts for g in fresh})
    await kv_set(f"gpv:{provider}:{day}", json.dumps(cur))
    await kv_set(f"gpvts:{provider}:{day}", json.dumps(stamps))
    if post_ts >= max(stamps.values()):
        await kv_set(f"gpvupd:{provider}:{day}", updated)
    return True


async def get_channel_schedule(provider: str, day: str) -> tuple[dict, str | None]:
    return json.loads(await kv_get(f"gpv:{provider}:{day}") or "{}"), await kv_get(f"gpvupd:{provider}:{day}")


# --- dedup / kv ---
async def mark_sent(key) -> bool:
    """True якщо ключ новий (ще не відправляли)."""
    try:
        await _exec("INSERT INTO sent VALUES(?)", (key,))
        return True
    except aiosqlite.IntegrityError:
        return False


async def kv_get(k):
    rows = await _all("SELECT v FROM kv WHERE k=?", (k,))
    return rows[0]["v"] if rows else None


async def kv_set(k, v):
    await _exec("INSERT OR REPLACE INTO kv VALUES(?,?)", (k, v))


# --- режим екстрених відключень (стан веде notifier, читає екран «Зараз») ---
async def get_emergency(provider: str) -> dict | None:
    """{"since": ts, "text": офіційний текст, "source": ...} поки діють екстрені, інакше None."""
    v = await kv_get(f"emerg:{provider}")
    return json.loads(v) if v else None


async def set_emergency(provider: str, state: dict | None):
    await kv_set(f"emerg:{provider}", json.dumps(state, ensure_ascii=False) if state else "")


# --- svitlobot TG channels (userbot -> DB -> svitlobot_check) ---
async def svitlobot_tg_upsert(channel: str, provider: str | None, grp: str | None,
                               status: str, changed_at: int) -> str | None:
    """-> попередній стан каналу (None — каналу ще не було)."""
    prev = await _all("SELECT status FROM svitlobot_tg WHERE channel=?", (channel,))
    async with aiosqlite.connect(DB_PATH) as conn:
        await conn.execute(
            "INSERT INTO svitlobot_tg(channel, provider, grp, status, changed_at, updated_at) "
            "VALUES(?,?,?,?,?,?) ON CONFLICT(channel) DO UPDATE SET "
            "status=excluded.status, changed_at=excluded.changed_at, updated_at=excluded.updated_at, "
            "provider=COALESCE(excluded.provider, provider), grp=COALESCE(excluded.grp, grp)",
            (channel, provider, grp, status, changed_at, int(time.time())))
        await conn.commit()
    return prev[0]["status"] if prev else None


async def svitlobot_tg_record(channel: str, provider: str | None, grp: str | None, status: str, ts: int):
    """Пост датчика: стан каналу + подія в історії, якщо стан змінився (для близнюків)."""
    if await svitlobot_tg_upsert(channel, provider, grp, status, ts) != status:
        await sensor_event_add(channel, status, ts)


async def svitlobot_tg_all() -> list[dict]:
    return await _all(
        "SELECT * FROM svitlobot_tg WHERE status != '' AND provider IS NOT NULL AND grp IS NOT NULL")


# --- датчики-близнюки (twins.py) ---
async def house_geo_get(street: str, num: str) -> dict | None:
    rows = await _all("SELECT * FROM house_geo WHERE street=? AND num=?", (street, num))
    return rows[0] if rows else None


async def house_geo_set(street: str, num: str, lat: float | None, lon: float | None):
    await _exec("INSERT OR REPLACE INTO house_geo(street, num, lat, lon, ts) VALUES(?,?,?,?,?)",
                (street, num, lat, lon, int(time.time())))


async def twin_link_get(street: str, num: str, channel: str) -> dict | None:
    rows = await _all("SELECT * FROM twin_links WHERE street=? AND num=? AND channel=?", (street, num, channel))
    return rows[0] if rows else None


async def twin_link_put(row: dict):
    await _exec(
        "INSERT OR REPLACE INTO twin_links(street, num, channel, agree, disagree, miss_streak, manual, state, "
        "updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
        (row["street"], row["num"], row["channel"], row.get("agree", 0), row.get("disagree", 0),
         row.get("miss_streak", 0), row.get("manual", 0), row.get("state", "candidate"), int(time.time())))


async def twin_links_for_house(street: str, num: str) -> list[dict]:
    return await _all("SELECT * FROM twin_links WHERE street=? AND num=?", (street, num))


async def twin_links_for_channel(channel: str) -> list[dict]:
    return await _all("SELECT * FROM twin_links WHERE channel=?", (channel,))


async def twin_vote_add(event: str, street: str, num: str, channel: str, vote: int) -> bool:
    """False — цей будинок уже голосував за цю подію (один голос на будинок на подію)."""
    try:
        await _exec("INSERT INTO twin_votes(event, street, num, channel, vote, ts) VALUES(?,?,?,?,?,?)",
                    (event, street, num, channel, int(vote), int(time.time())))
        return True
    except aiosqlite.IntegrityError:
        return False


async def twin_poll_add(uid: int, event: str, street: str, num: str, channel: str, message_id: int | None):
    await _exec("INSERT OR REPLACE INTO twin_polls(uid, event, street, num, channel, message_id, ts) "
                "VALUES(?,?,?,?,?,?,?)", (uid, event, street, num, channel, message_id, int(time.time())))


async def twin_poll_get(uid: int, event: str) -> dict | None:
    rows = await _all("SELECT * FROM twin_polls WHERE uid=? AND event=?", (uid, event))
    return rows[0] if rows else None


async def twin_polls_today(uid: int, since_ts: float) -> int:
    rows = await _all("SELECT COUNT(*) c FROM twin_polls WHERE uid=? AND ts>=?", (uid, int(since_ts)))
    return rows[0]["c"]


async def twin_polls_for_event_house(event: str, street: str, num: str) -> int:
    rows = await _all("SELECT COUNT(*) c FROM twin_polls WHERE event=? AND street=? AND num=?", (event, street, num))
    return rows[0]["c"]


async def sensor_event_add(channel: str, status: str, ts: int):
    await _exec("INSERT OR REPLACE INTO sensor_events(channel, status, ts) VALUES(?,?,?)", (channel, status, int(ts)))


async def sensor_events_between(channel: str, t0: float, t1: float) -> list[dict]:
    return await _all("SELECT * FROM sensor_events WHERE channel=? AND ts>=? AND ts<=? ORDER BY ts",
                      (channel, int(t0), int(t1)))


async def house_outage_open(street: str, num: str, kind: str, start_ts: int):
    """Відкрите відключення будинку вже є — нове не відкриваємо."""
    if await _all("SELECT 1 FROM house_outages WHERE street=? AND num=? AND end_ts IS NULL", (street, num)):
        return
    await _exec("INSERT OR IGNORE INTO house_outages(street, num, kind, start_ts) VALUES(?,?,?,?)",
                (street, num, kind, int(start_ts)))


async def house_outage_close(street: str, num: str, end_ts: int):
    await _exec("UPDATE house_outages SET end_ts=? WHERE street=? AND num=? AND end_ts IS NULL",
                (int(end_ts), street, num))


async def house_outages_closed_since(ts: float) -> list[dict]:
    return await _all("SELECT * FROM house_outages WHERE end_ts IS NOT NULL AND end_ts>=? ORDER BY end_ts", (int(ts),))


async def twin_cleanup(now: float):
    from config import TWIN_HISTORY_DAYS

    old = int(now - TWIN_HISTORY_DAYS * 86400)
    async with aiosqlite.connect(DB_PATH) as conn:
        await conn.execute("DELETE FROM sensor_events WHERE ts<?", (old,))
        await conn.execute("DELETE FROM house_outages WHERE COALESCE(end_ts, start_ts)<?", (old,))
        await conn.execute("DELETE FROM twin_votes WHERE ts<?", (old,))
        await conn.execute("DELETE FROM twin_polls WHERE ts<?", (old,))
        await conn.commit()
