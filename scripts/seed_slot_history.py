"""Разово: старі слоти графіка -> slot_facts, щоб «чесний графік» мав історію з першого дня.

Архів версій графіка — git-історія https://github.com/cr1ma/dnipro-outages (MIT), data/dnipro.json:
    git clone https://github.com/cr1ma/dnipro-outages arch
    python scripts/seed_slot_history.py --archive arch --since 2026-12-09 > slots.json
    python scripts/seed_slot_history.py --import-from slots.json --db-path /data/svitlo.db
Кінець слоту беремо з версії, яка діяла за 30 хв до нього. Повторний імпорт нічого не дублює.
"""
import argparse
import asyncio
import json
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config import TZ  # noqa: E402

HALF = 1800


def slots_from(versions: list[tuple[float, dict]], since: float, until: float) -> list[list]:
    """[(час версії, fact.data)] -> [[черга, початок, кінець]] слотів, що скінчились у since…until."""
    versions = sorted(versions, key=lambda v: v[0])
    out = set()
    for grp in sorted({g for _, data in versions for day in data.values() for g in day}):
        cells: dict[int, bool] = {}
        for i, (ts, data) in enumerate(versions):
            for day, groups in data.items():
                for h, v in (groups.get(grp) or {}).items():
                    b = int(day) + (int(h) - 1) * 3600
                    cells[b], cells[b + HALF] = v in ("no", "first"), v in ("no", "second")
            next_ts = versions[i + 1][0] if i + 1 < len(versions) else float("inf")
            start = None
            for b in sorted(cells):
                if cells[b] and start is None:
                    start = b
                if cells[b] and not cells.get(b + HALF):
                    end = b + HALF
                    if ts <= end - HALF < next_ts and since <= end <= until and (b + HALF) in cells:
                        out.add((grp.removeprefix("GPV"), start, end))
                    start = None
    return [list(x) for x in sorted(out)]


def read_archive(path: str) -> list[tuple[float, dict]]:
    def git(*a):
        return subprocess.run(["git", "-C", path, *a], capture_output=True, check=True).stdout.decode("utf-8")

    out = []
    for rev in git("log", "--format=%H", "--", "data/dnipro.json").split():
        fact = json.loads(git("show", f"{rev}:data/dnipro.json"))["fact"]
        out.append((datetime.strptime(fact["update"], "%d.%m.%Y %H:%M").replace(tzinfo=TZ).timestamp(), fact["data"]))
    return out


async def load(rows: list[list]) -> tuple[int, int]:
    import db
    import honest

    await db.init()
    for grp, a, b in rows:
        # слот уже є (бот записав сам) — не чіпаємо
        if not await db._all("SELECT 1 FROM slot_facts WHERE provider='dtek' AND grp=? AND start_ts<? AND end_ts>?", (grp, b, a)):
            await db._exec("INSERT OR IGNORE INTO slot_facts(provider, grp, start_ts, end_ts) VALUES('dtek',?,?,?)", (grp, a, b))
    return len(rows), await honest.settle(time.time())


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--archive")
    p.add_argument("--since", default="2026-12-09")
    p.add_argument("--import-from")
    p.add_argument("--db-path")
    a = p.parse_args()
    if a.archive:
        since = datetime.strptime(a.since, "%Y-%m-%d").replace(tzinfo=TZ).timestamp() + 6 * 3600
        print(json.dumps(slots_from(read_archive(a.archive), since, time.time() - 4 * 3600)))
    elif a.import_from:
        if a.db_path:
            import db
            db.DB_PATH = a.db_path
        raw = sys.stdin.read() if a.import_from == "-" else Path(a.import_from).read_text(encoding="utf-8")
        print("слотів %d, виміряно %d" % asyncio.run(load(json.loads(raw))))
    else:
        p.error("--archive або --import-from")
