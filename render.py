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
IMG_W, PAD, BAR_H = 1200, 56, 80
# цвета по смыслу: без света — тёмный, свет — жёлтый как лампа, «можливо» — жёлтый в тёмную косую штриховку
NIGHT, LAMP = (31, 38, 52), (255, 196, 46)
COLORS = {"off": NIGHT, "maybe": LAMP, "on": LAMP}
BG, TEXT, LABEL, DONE = (255, 255, 255), (31, 38, 52), (112, 119, 132), (178, 183, 192)
STATE = {"off": "без світла", "maybe": "можливо", "on": "світло"}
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


def _header(segs, now: float | None, title: str) -> tuple[str, str]:
    """-> (великий рядок, дрібний під ним)."""
    if now is None:
        off = sum(b - a for a, b, k in segs if k == "off")
        return title, f"без світла {off:g} год, зі світлом {24 - off:g} год" if off else "відключень не заплановано"
    cur = next((x for x in segs if x[0] <= now < x[1]), segs[-1])
    nxt = next((x for x in segs if x[0] >= cur[1] and x[2] != cur[2]), None)
    left = f"ще {_dur(cur[1] - now)}"
    if cur[2] == "off":
        return f"Світла немає до {hm(cur[1])}", left
    if cur[2] == "maybe":
        return f"Можливе відключення до {hm(cur[1])}", left
    if nxt is None:
        return "Світло є", "до кінця дня відключень немає"
    return f"Світло є до {hm(nxt[0])}", left + (", далі можливе відключення" if nxt[2] == "maybe" else "")


def _day_label(title: str, grp: str) -> str:
    from datetime import timedelta

    d = datetime.now(TZ) + timedelta(days=0 if title == "Сьогодні" else 1)
    date = f"{d.day} {MONTHS[d.month - 1]}"
    return (f"{title}, {date}" if title == "Сьогодні" else date) + (f" · група {grp}" if grp else "")


def _hatch(img, box, color=NIGHT, step=14, width=3):
    """Косі смуги поверх жовтого — «можливо»; малюємо на окремому шматку, щоб не вилазили за межі."""
    from PIL import Image, ImageDraw

    x0, y0, x1, y1 = (round(v) for v in box)
    w, h = x1 - x0, y1 - y0
    if w <= 0 or h <= 0:
        return
    tile = img.crop((x0, y0, x1, y1))
    td = ImageDraw.Draw(tile)
    for x in range(-h, w, step):
        td.line((x, h, x + h, 0), fill=color, width=width)
    img.paste(tile, (x0, y0))


def day_image(slots: list[Slot] | None, now: float | None = None, title: str = "Сьогодні",
              grp: str = "") -> bytes | None:
    """PNG графіка на добу, точність — до хвилини; now — позначка «зараз» і рядок «що зараз» (для сьогодні).
    Минуле стискається в тонку лінію внизу смуги. None — графіка немає або Pillow недоступний."""
    if not slots:
        return None
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        return None
    try:
        segs = day_segments(slots)
        big, sm, xs, smb = _font(54, True), _font(30), _font(23), _font(26, True)
        body = _font(26)
        cyr = all((big, sm, xs, smb, body))  # немає TTF — лише смуги з цифрами годин
        if not cyr:
            xs = smb = ImageFont.load_default(size=24)
        P, x0, x1 = PAD, PAD, IMG_W - PAD
        hw = (x1 - x0) / 12
        tops = (P + 250, P + 420) if cyr else (P + 36, P + 206)
        half = (len(segs) + 1) // 2
        list_top = tops[1] + BAR_H + 78
        H = (list_top + half * 52 + 70) if cyr else tops[1] + BAR_H + 64
        img = Image.new("RGB", (IMG_W, H), BG)
        d = ImageDraw.Draw(img)

        if cyr:
            head, sub = _header(segs, now, title)
            d.text((P, P + 22), _day_label(title, grp).replace(" · ", ", "), font=xs, fill=LABEL, anchor="ls")
            d.text((P, P + 100), head, font=big, fill=TEXT, anchor="ls")
            d.text((P, P + 148), sub, font=sm, fill=LABEL, anchor="ls")

        for r, a in enumerate((0, 12)):
            top, bot = tops[r], tops[r] + BAR_H
            cut = None if now is None else min(max(now - a, 0), 12)  # скільки годин рядка вже минуло
            for s, e, k in segs:
                if e <= a or s >= a + 12:
                    continue
                sa, sb = max(s, a) - a, min(e, a + 12) - a
                col = COLORS[k]
                if cut and sa < cut:  # минуле — тонка бліда лінія внизу
                    pb = min(sb, cut)
                    d.rectangle((x0 + sa * hw, bot - 16, x0 + pb * hw, bot), fill=_mix(col, BG, 0.5))
                    sa = pb
                if sb > sa:
                    box = (x0 + sa * hw, top, x0 + sb * hw, bot)
                    d.rectangle(box, fill=col)
                    if k == "maybe":
                        _hatch(img, box)
            for h in range(13):
                x = x0 + h * hw
                d.line((x, bot + 2, x, bot + 9), fill=DONE, width=2)
                if now is None or abs(a + h - now) > 0.55:
                    d.text((x, top - 12), f"{a + h:02d}", font=xs, fill=LABEL, anchor="ms")
            for s, _, _ in segs:  # перехід не на рівну годину — підписати під смугою
                if a < s < a + 12 and s % 1 and (now is None or abs(s - now) > 0.45):
                    d.text((x0 + (s - a) * hw, bot + 14), hm(s), font=xs, fill=TEXT, anchor="mt")
            if now is not None and a <= now < a + 12:  # «зараз»: лінія і час над смугою
                x = x0 + (now - a) * hw
                d.line((x, top - 6, x, bot + 10), fill=TEXT, width=4)
                d.text((x, top - 12), hm(now), font=smb, fill=TEXT, anchor="ms")

        if cyr:  # уся доба таблицею у дві колонки: мітка, час, стан, тривалість
            cw = (x1 - x0 + 48) / 2
            for i, (s, e, k) in enumerate(segs):
                cx, cy = x0 + (i // half) * cw, list_top + (i % half) * 52
                past = now is not None and e <= now
                cur = now is not None and s <= now < e
                ink = DONE if past else TEXT
                sw = (cx, cy - 10, cx + 30, cy + 10)
                d.rectangle(sw, fill=_mix(COLORS[k], BG, 0.5) if past else COLORS[k])
                if k == "maybe":
                    _hatch(img, sw, _mix(NIGHT, BG, 0.5) if past else NIGHT, step=9, width=2)
                d.text((cx + 44, cy), f"{hm(s)}–{hm(e)}", font=smb if cur else body, fill=ink, anchor="lm")
                d.text((cx + 244, cy), "зараз" if cur else STATE[k], font=smb if cur else body,
                       fill=ink if cur or past else LABEL, anchor="lm")
                d.text((cx + cw - 72, cy), f"{e - s:g} год", font=body, fill=ink if past else LABEL, anchor="rm")
            off = sum(b - a for a, b, k in segs if k == "off")
            if now is not None:  # для завтра це вже сказано в заголовку
                d.text((P, H - 34), f"Без світла {off:g} год, зі світлом {24 - off:g} год", font=xs,
                       fill=LABEL, anchor="ls")
        buf = io.BytesIO()
        img.save(buf, "PNG", optimize=True)
        return buf.getvalue()
    except Exception:
        logging.getLogger(__name__).exception("day_image failed")
        return None


def _mix(c, bg, k):
    return tuple(round(a + (b - a) * k) for a, b in zip(c, bg))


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
