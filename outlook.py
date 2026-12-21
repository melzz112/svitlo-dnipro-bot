"""Що далі за графіком, людськими словами: на скільки дали світло і «завтра двома словами».

Обіцяємо лише те, що каже графік: екстрені (місто чи група), немає даних або за графіком ще мало б бути темно —
часу не називаємо.
"""
import providers
from render import hm, now_h

EARLY_H = 0.5  # дали раніше кінця слоту не більш ніж на стільки — графік ще в силі, рахуємо від наступного слоту
DAY_FROM, DAY_TO = 7, 23  # вікно для прання й бойлера шукаємо, коли люди не сплять
MIN_WINDOW_H = 1


def _merge(spans) -> list[tuple[float, float]]:
    out: list[tuple[float, float]] = []
    for a, b in sorted(spans):
        if out and a <= out[-1][1]:
            out[-1] = (out[-1][0], max(b, out[-1][1]))
        else:
            out.append((a, b))
    return out


def _about(h: float) -> str:
    """3.4 -> «3 год 30 хв», 0.6 -> «35 хв»: точність до пів години (менше години — до 5 хв)."""
    step = 30 if h >= 1 else 5
    m = max(round(h * 60 / step) * step, 5)
    return " ".join(x for x in (f"{m // 60} год" if m >= 60 else "", f"{m % 60} хв" if m % 60 else "") if x)


def lit_text(today: list | None, tomorrow: list | None, h: float) -> str | None:
    """Світло є о h: «приблизно 3 год, до 21:30» — до найближчого відключення, хай і «можливого». None — не обіцяємо."""
    if today is None:
        return None
    spans = _merge([(s.start, s.end) for s in today] + [(s.start + 24, s.end + 24) for s in tomorrow or []])
    if any(a <= h and b - h > EARLY_H for a, b in spans):
        return None
    start = next((a for a, _ in spans if a > h), None)
    if start is None:
        return "до кінця дня відключень немає"
    return f"приблизно {_about(start - h)}, до {hm(start % 24)}" + (" (завтра)" if start > 24 else "")


async def power_line(provider: str, grps: list[str]) -> str:
    """Рядок для пуша «дали світло» (з відступом) або "". Кілька черг у будинку — до найближчого з їхніх відключень."""
    import status

    if not grps or any([await status.emergency_today(g, provider) for g in grps]):
        return ""
    days = await providers.get_schedule_days(provider)

    def slots(day):
        by = days[day].groups if day in days else {}
        return [s for g in grps for s in by[g]] if all(g in by for g in grps) else None

    text = lit_text(slots("today"), slots("tomorrow"), now_h())
    if not text:
        return ""
    return f"\n🗓 За графіком {'світло буде ' if text.startswith('приблизно') else ''}{text}"


def best_window(slots: list) -> tuple[float, float] | None:
    """Найдовше світло без перерви вдень; удень майже темно — то за всю добу."""
    lit, t = [], 0.0
    for a, b in _merge((s.start, s.end) for s in slots):
        lit.append((t, a))
        t = b
    lit.append((t, 24.0))
    day = [(max(a, DAY_FROM), min(b, DAY_TO)) for a, b in lit]
    for spans in (day, lit):
        a, b = max(spans, key=lambda x: x[1] - x[0])
        if b - a >= MIN_WINDOW_H:
            return a, b
    return None


def tomorrow_text(slots: list, grp: str = "") -> str:
    """Два рядки про завтра. grp — підписати чергу (у будинку їх кілька)."""
    head = f"Група {grp}: " if grp else ""
    if not slots:
        return f"✅ {head}{'без' if grp else 'Без'} відключень за графіком"
    off = sum(s.end - s.start for s in slots if s.kind == "off")
    maybe = sum(s.end - s.start for s in slots if s.kind != "off")
    text = f"💡 {head}{'світло' if grp else 'Світло'} буде ≈ {24 - off - maybe:g} год, без світла {off:g} год"
    if maybe:
        text += f", ще {maybe:g} год під питанням"
    if w := best_window(slots):
        text += f"\n🔌 Найкраще вікно: <b>{hm(w[0])}–{hm(w[1])}</b> — прання, бойлер, зарядки"
    return text
