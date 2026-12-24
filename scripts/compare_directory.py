"""Новий довідник адрес ДТЕК (зібраний seed_streets.py) проти попереднього: що змінилось, і заміна старого новим.

    python scripts/compare_directory.py              # готовність dtek_next.db і різниця з dtek_fresh.db
    python scripts/compare_directory.py --promote    # те саме + dtek_next.db стає dtek_fresh.db

Збираємо щоразу в чистий dtek_next.db, а не поверх старого: так видно й те, що з сайту ДТЕК зникло.
Попередня копія лишається як dtek_fresh.before-РРРРММДД.db. Сайт ДТЕК цей скрипт не чіпає.
"""
import argparse
import sqlite3
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MIN_POLLED = 0.98  # кілька вулиць сайт не віддає ніколи (result=false) — чекати на 100% немає сенсу


def progress(path: Path) -> tuple[int, int, float]:
    """-> (опитано вулиць, усього, коли опитали останню)."""
    con = sqlite3.connect(path)
    polled, total, last = con.execute(
        "SELECT COUNT(last_polled_at), COUNT(*), COALESCE(MAX(last_polled_at), 0) FROM dtek_streets").fetchone()
    con.close()
    return polled, total, last


def load(path: Path) -> tuple[set[str], dict[tuple[str, str], str]]:
    """-> (вулиці, {(вулиця, номер): «14.1» / «13.1,17.1» / «ЦЕК 1.1» / «без черги»})."""
    con = sqlite3.connect(path)
    streets = {r[0] for r in con.execute("SELECT raw_name FROM dtek_streets")}
    houses = {}
    cols = {r[1] for r in con.execute("PRAGMA table_info(dtek_houses)")}
    grps_col = "h.grps" if "grps" in cols else "''"  # довідник, зібраний до появи кількох черг у будинку
    for street, num, op, grp, grps in con.execute(
            f"SELECT s.raw_name, h.house_norm, h.operator, h.group_name, {grps_col} FROM dtek_houses h "
            "JOIN dtek_streets s ON s.id=h.street_id"):
        houses[street, num] = f"ЦЕК {grp or ''}".strip() if op == "cek" else (grps or grp or "без черги")
    con.close()
    return streets, houses


def report(old: tuple, new: tuple) -> list[str]:
    (old_s, old_h), (new_s, new_h) = old, new
    lines = [f"Вулиць: {len(old_s)} -> {len(new_s)}; будинків: {len(old_h)} -> {len(new_h)}"]
    for title, names in (("Нові вулиці", new_s - old_s), ("Зникли вулиці", old_s - new_s)):
        if names:
            lines.append(f"{title} ({len(names)}): " + ", ".join(sorted(names)))
    lines.append(f"Нових будинків: {len(new_h.keys() - old_h.keys())}, зникло: {len(old_h.keys() - new_h.keys())}")
    moved = Counter((old_h[k], new_h[k]) for k in old_h.keys() & new_h.keys() if old_h[k] != new_h[k])
    lines.append(f"Змінилась черга: {sum(moved.values())} будинків")
    lines += [f"  {a} -> {b}: {n}" for (a, b), n in moved.most_common(15)]
    return lines


def main():
    ap = argparse.ArgumentParser(description="Порівняти новий довідник ДТЕК зі старим")
    ap.add_argument("--new", default=str(ROOT / "dtek_next.db"))
    ap.add_argument("--old", default=str(ROOT / "dtek_fresh.db"))
    ap.add_argument("--promote", action="store_true", help="новий довідник стає основним (--old)")
    args = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    new, old = Path(args.new), Path(args.old)
    if not new.exists():
        sys.exit(f"НЕ ГОТОВО: {new.name} ще немає — спершу обхід сайту (scripts/seed_streets.py)")
    polled, total, last = progress(new)
    print(f"{new.name}: опитано {polled} з {total} вулиць, остання — {time.strftime('%d.%m %H:%M', time.localtime(last))}")
    if not total or polled / total < MIN_POLLED:
        sys.exit("НЕ ГОТОВО: обхід не завершено — та сама команда seed_streets.py докачає решту")
    if old.exists():
        print("\n".join(report(load(old), load(new))))
    if args.promote:
        if old.exists():
            old.replace(old.with_name(f"{old.stem}.before-{time.strftime('%Y%m%d')}.db"))
        new.replace(old)
        print(f"Готово: {new.name} -> {old.name}")


if __name__ == "__main__":
    main()
