import io
from dataclasses import dataclass
import logging
import re
from html import unescape
from datetime import datetime

from config import TZ
from providers import Slot


def hm(h: float) -> str:
    m = round(h * 60)
    return f"{m // 60:02d}:{m % 60:02d}"


def now_h() -> float:
    n = datetime.now(TZ)
    return n.hour + n.minute / 60


def _cell(slots: list[Slot], h: int) -> str:
    kinds = {s.kind for s in slots if s.start < h + 1 and s.end > h}
    return "🟥" if "off" in kinds else "🟨" if "maybe" in kinds else "🟩"


def timeline(slots: list[Slot]) -> str:
    rows = []
    for a in (0, 12):
        rows.append(f"<code>{a:02d}</code> " + "".join(_cell(slots, h) for h in range(a, a + 12)))
    return "\n".join(rows)


def day_text(grp: str, slots: list[Slot] | None, title: str, grid: bool = False) -> str:
    """Текст графіка. grid — смужка з квадратиків у тексті: лише коли картинку графіка не надіслати."""
    head = f"📅 <b>{title}</b> · група <b>{grp}</b>\n\n"
    if slots is None:
        return head + "Графіка ще немає (або джерело недоступне)."
    if not slots:
        return head + "✅ Відключень не заплановано."
    lines = [
        f"{'🔴' if s.kind == 'off' else '🟡'} {hm(s.start)}–{hm(s.end)}"
        for s in sorted(slots, key=lambda s: s.start)
    ]
    off = sum(s.end - s.start for s in slots if s.kind == "off")
    body = "\n".join(lines) + f"\n\nБез світла: ~{off:g} год"
    if grid:
        return head + timeline(slots) + "\n\n" + body + "\n🟥 точно  🟨 можливо  🟩 є"
    return head + body


CAPTION_MAX = 1024  # ліміт Telegram на підпис до фото — рахується без HTML-тегів


def caption_fits(html: str) -> bool:
    plain = unescape(re.sub(r"<[^>]+>", "", html))
    return len(plain) <= CAPTION_MAX


# ---------- картинка графіка (замість квадратиків у тексті) ----------
# Лише цифри годин: шрифт вбудований у Pillow, кирилиця не потрібна — підпис з назвою групи йде текстом.
IMG_W, PAD, BAR_H, ROW_H = 1200, 40, 84, 170
COLORS = {"off": (229, 72, 77), "maybe": (245, 190, 60), "on": (61, 184, 104)}
BG, GRID, LABEL, NOW = (255, 255, 255), (255, 255, 255), (90, 98, 110), (25, 28, 33)


def day_image(slots: list[Slot] | None, now: float | None = None) -> bytes | None:
    """PNG графіка на добу: два ряди по 12 год, точність — до хвилини; now — позначка «зараз» (для сьогодні).
    None — графіка немає або Pillow недоступний (тоді шлемо текст із квадратиками)."""
    if not slots:
        return None
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        return None
    try:
        font = ImageFont.load_default(size=26)
        img = Image.new("RGB", (IMG_W, PAD + 2 * ROW_H), BG)
        d = ImageDraw.Draw(img)
        x0, x1 = PAD, IMG_W - PAD
        hw = (x1 - x0) / 12
        for r, a in enumerate((0, 12)):
            top = PAD + r * ROW_H + 36
            # смужка окремо: «світло є» підкладкою, поверх «можливо» і «немає» з точністю до хвилини
            bar = Image.new("RGB", (x1 - x0, BAR_H), COLORS["on"])
            bd = ImageDraw.Draw(bar)
            for kind in ("maybe", "off"):
                for s in slots:
                    if s.kind == kind and s.end > a and s.start < a + 12:
                        sa, sb = max(s.start, a) - a, min(s.end, a + 12) - a
                        bd.rectangle((round(sa * hw), 0, round(sb * hw) - 1, BAR_H), fill=COLORS[kind])
            for h in range(1, 12):
                bd.line((round(h * hw), 0, round(h * hw), BAR_H), fill=GRID, width=3)
            mask = Image.new("L", bar.size, 0)
            ImageDraw.Draw(mask).rounded_rectangle((0, 0, bar.width - 1, BAR_H - 1), radius=16, fill=255)
            img.paste(bar, (x0, top), mask)
            for h in range(13):
                d.text((x0 + h * hw, top - 10), f"{a + h:02d}", font=font, fill=LABEL, anchor="ms")
            if now is not None and a <= now < a + 12:
                x = x0 + (now - a) * hw
                d.line((x, top - 6, x, top + BAR_H + 6), fill=NOW, width=5)
                d.ellipse((x - 10, top + BAR_H + 4, x + 10, top + BAR_H + 24), fill=NOW)
        buf = io.BytesIO()
        img.save(buf, "PNG", optimize=True)
        return buf.getvalue()
    except Exception:
        logging.getLogger(__name__).exception("day_image failed")
        return None


def now_status(slots: list[Slot] | None) -> str:
    if slots is None:
        return "❔ Графік невідомий"
    t = now_h()
    cur = next((s for s in slots if s.start <= t < s.end and s.kind == "off"), None)
    if cur:
        return f"🕯 За графіком світла <b>немає</b> до <b>{hm(cur.end)}</b>"
    nxt = min((s for s in slots if s.start > t and s.kind == "off"), key=lambda s: s.start, default=None)
    if nxt:
        left = nxt.start - t
        return f"💡 За графіком світло <b>є</b>. Вимкнуть о <b>{hm(nxt.start)}</b> (через {int(left)} год {round(left % 1 * 60)} хв)"
    return "💡 За графіком світло <b>є</b>, сьогодні більше відключень немає"


@dataclass
class Pic:
    """Картинка графіка для пуша: png, текст графіка без квадратиків і з ними (якщо підпис не влізе у фото)."""
    png: bytes
    plain: str
    grid: str
    file_id: str | None = None  # після першого надсилання — шлемо вже завантажене

    def fallback(self, text: str) -> str:
        return text.replace(self.plain, self.grid, 1)


def schedule_pic(grp: str, slots: list[Slot] | None, title: str, now: float | None = None) -> Pic | None:
    png = day_image(slots, now)
    return Pic(png, day_text(grp, slots, title), day_text(grp, slots, title, grid=True)) if png else None
