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
# Зверху — що зараз (для сьогодні), далі дві смуги по 12 год, минуле бліде, позначка «зараз» з часом,
# унизу весь день списком. Кирилиця — з TTF (у контейнері DejaVu Sans); без нього малюємо лише смуги з цифрами.
IMG_W, PAD, BAR_H = 1200, 48, 92
COLORS = {"off": (229, 72, 77), "maybe": (245, 190, 60), "on": (52, 178, 98)}
PILL = {"off": (253, 232, 233), "maybe": (254, 243, 214), "on": (226, 246, 233), "day": (240, 243, 247)}
BG, TEXT, LABEL, NOW, DONE = (255, 255, 255), (24, 28, 34), (110, 118, 130), (24, 28, 34), (170, 176, 186)
PAST_VEIL = (255, 255, 255, 150)
FONTS = {  # звичайний, жирний: спершу контейнер (Debian), далі Windows — для локального запуску
    False: ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "C:/Windows/Fonts/segoeui.ttf",
            "C:/Windows/Fonts/arial.ttf"),
    True: ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "C:/Windows/Fonts/segoeuib.ttf",
           "C:/Windows/Fonts/arialbd.ttf"),
}
MONTHS = ("січня", "лютого", "березня", "квітня", "травня", "червня", "липня", "серпня", "вересня", "жовтня",
          "листопада", "грудня")


def _font(size: int, bold: bool = False):
    from PIL import ImageFont

    for path in FONTS[bold]:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return None


def day_segments(slots: list[Slot]) -> list[tuple[float, float, str]]:
    """Уся доба по порядку: (початок, кінець, off | maybe | on) — і відключення, і світло між ними."""
    out, t = [], 0.0
    for s in sorted(slots, key=lambda s: s.start):
        a, b = max(s.start, t), min(s.end, 24)
        if b <= a:
            continue
        if a > t:
            out.append((t, a, "on"))
        if out and out[-1][2] == s.kind and out[-1][1] == a:
            out[-1] = (out[-1][0], b, s.kind)
        else:
            out.append((a, b, s.kind))
        t = b
    if t < 24:
        out.append((t, 24.0, "on"))
    return out


def _dur(h: float) -> str:
    m = round(h * 60)
    return f"{m // 60} год {m % 60} хв" if m >= 60 else f"{m} хв"


def _header(segs, now: float | None, title: str) -> tuple[str, str, str]:
    """-> (вид для кольору, великий рядок, дрібний праворуч)."""
    if now is None:
        off = sum(b - a for a, b, k in segs if k == "off")
        return "day", title, f"без світла {off:g} год" if off else "відключень немає"
    cur = next((x for x in segs if x[0] <= now < x[1]), segs[-1])
    nxt = next((x for x in segs if x[0] >= cur[1] and x[2] != cur[2]), None)
    if cur[2] == "off":
        return "off", "Світла немає", f"дадуть о {hm(cur[1])} · через {_dur(cur[1] - now)}"
    if cur[2] == "maybe":
        return "maybe", "Можливе відключення", f"до {hm(cur[1])} · ще {_dur(cur[1] - now)}"
    if nxt is None:
        return "on", "Світло є", "сьогодні більше відключень немає"
    verb = "вимкнуть" if nxt[2] == "off" else "можливе відключення"
    return "on", "Світло є", f"{verb} о {hm(nxt[0])} · через {_dur(nxt[0] - now)}"


def _day_label(title: str, grp: str) -> str:
    from datetime import timedelta

    d = datetime.now(TZ) + timedelta(days=0 if title == "Сьогодні" else 1)
    date = f"{d.day} {MONTHS[d.month - 1]}"
    return (f"{title}, {date}" if title == "Сьогодні" else date) + (f" · група {grp}" if grp else "")


def day_image(slots: list[Slot] | None, now: float | None = None, title: str = "Сьогодні",
              grp: str = "") -> bytes | None:
    """PNG графіка на добу, точність — до хвилини; now — позначка «зараз» і рядок «що зараз» (для сьогодні).
    None — графіка немає або Pillow недоступний (тоді шлемо текст із квадратиками)."""
    if not slots:
        return None
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        return None
    try:
        segs = day_segments(slots)
        big, mid, sm, xs, smb = _font(50, True), _font(30, True), _font(28), _font(24), _font(28, True)
        cyr = all((big, mid, sm, xs, smb))  # немає TTF — лише смуги з цифрами годин
        if not cyr:
            xs = smb = ImageFont.load_default(size=26)
        P, x0, x1 = PAD, PAD, IMG_W - PAD
        hw = (x1 - x0) / 12
        top0 = P + 230 if cyr else P + 36
        tops = (top0, top0 + 180)
        rows = (len(segs) + 3) // 4
        H = (tops[1] + BAR_H + 70 + 52 + rows * 62 + 60) if cyr else tops[1] + BAR_H + 70
        img = Image.new("RGB", (IMG_W, H), BG)
        d = ImageDraw.Draw(img, "RGBA")

        if cyr:  # що зараз
            kind, head, sub = _header(segs, now, title)
            d.rounded_rectangle((P, P, x1, P + 150), radius=28, fill=PILL[kind])
            if kind != "day":
                d.ellipse((P + 36, P + 47, P + 92, P + 103), fill=COLORS[kind])
            tx = P + 120 if kind != "day" else P + 40
            d.text((tx, P + 40), head, font=big, fill=TEXT)
            hx = tx + d.textlength(head, font=big) + 24
            if hx + d.textlength(sub, font=sm) > x1 - 24:  # не влізло праворуч — другим рядком
                d.text((tx, P + 106), sub, font=sm, fill=LABEL)
            else:
                d.text((hx, P + 62), sub, font=sm, fill=LABEL)
                d.text((tx, P + 106), _day_label(title, grp), font=xs, fill=LABEL)

        for r, a in enumerate((0, 12)):
            top = tops[r]
            # смужка окремо: «світло є» підкладкою, поверх «можливо» і «немає» з точністю до хвилини
            bar = Image.new("RGBA", (x1 - x0, BAR_H), COLORS["on"])
            bd = ImageDraw.Draw(bar)
            for s, e, k in segs:
                if k != "on" and e > a and s < a + 12:
                    sa, sb = max(s, a) - a, min(e, a + 12) - a
                    bd.rectangle((round(sa * hw), 0, round(sb * hw) - 1, BAR_H), fill=COLORS[k])
            for h in range(1, 12):
                bd.line((round(h * hw), 0, round(h * hw), BAR_H), fill=(255, 255, 255), width=2)
            if now is not None and now > a:  # минуле — бліде
                veil = Image.new("RGBA", bar.size, (0, 0, 0, 0))
                ImageDraw.Draw(veil).rectangle((0, 0, round(min(now - a, 12) * hw), BAR_H), fill=PAST_VEIL)
                bar = Image.alpha_composite(bar, veil)
            mask = Image.new("L", bar.size, 0)
            ImageDraw.Draw(mask).rounded_rectangle((0, 0, bar.width - 1, BAR_H - 1), radius=18, fill=255)
            img.paste(bar, (x0, top), mask)
            for h in range(13):
                d.text((x0 + h * hw, top - 12), f"{a + h:02d}", font=xs, fill=LABEL, anchor="ms")
            for s, _, _ in segs:  # перехід не на рівну годину — підписати під смугою
                if a < s < a + 12 and s % 1 and (now is None or abs(s - now) > 0.8):
                    x = x0 + (s - a) * hw
                    d.line((x, top + BAR_H, x, top + BAR_H + 10), fill=LABEL, width=2)
                    d.text((x, top + BAR_H + 14), hm(s), font=xs, fill=LABEL, anchor="mt")
            if now is not None and a <= now < a + 12:  # позначка «зараз» з часом
                x = x0 + (now - a) * hw
                d.line((x, top - 4, x, top + BAR_H + 4), fill=NOW, width=5)
                lbl = hm(now)
                tw = d.textlength(lbl, font=smb)
                bx = min(max(x - tw / 2 - 14, x0), x1 - tw - 28)
                by = top + BAR_H + 14
                d.rounded_rectangle((bx, by, bx + tw + 28, by + 44), radius=12, fill=NOW)
                d.polygon(((x - 9, by + 1), (x + 9, by + 1), (x, by - 9)), fill=NOW)
                d.text((bx + 14, by + 22), lbl, font=smb, fill=(255, 255, 255), anchor="lm")

        if cyr:  # уся доба списком: минуле закреслене, поточне в рамці
            y = tops[1] + BAR_H + 70
            d.text((P, y), "Протягом дня", font=mid, fill=TEXT)
            y += 52
            cw = (x1 - x0) / 4
            for i, (s, e, k) in enumerate(segs):
                cx, cy = P + (i % 4) * cw, y + (i // 4) * 62
                past = now is not None and e <= now
                cur = now is not None and s <= now < e
                label = f"{hm(s)}–{hm(e)}"
                if cur:
                    d.rounded_rectangle((cx - 8, cy - 8, cx + cw - 16, cy + 46), radius=12, outline=COLORS[k], width=3)
                d.ellipse((cx + 4, cy + 10, cx + 22, cy + 28), fill=DONE if past else COLORS[k])
                d.text((cx + 34, cy + 19), label, font=smb if cur else sm, fill=DONE if past else TEXT, anchor="lm")
                if past:
                    d.line((cx + 34, cy + 20, cx + 34 + d.textlength(label, font=sm), cy + 20), fill=DONE, width=2)
            off = sum(b - a for a, b, k in segs if k == "off")
            d.text((P, H - P + 10), f"Без світла {off:g} год · зі світлом {24 - off:g} год", font=xs,
                   fill=LABEL, anchor="ls")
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
    png = day_image(slots, now, title, grp)
    return Pic(png, day_text(grp, slots, title), day_text(grp, slots, title, grid=True)) if png else None
