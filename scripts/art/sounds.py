"""Звуки ігор, усе в одному mp3 (стерео). Кубики — модель удару (частоти предмета + шум дотику + луна кімнати).
Карти й шашки — той самий удар крізь сукно: без шипіння вгорі й тихіше за кубики. Гроші, ходи й світло — один інструмент
(повстяне піаніно, piano) в одній тональності, до мажор без фа й сі: хоч би які звуки збіглися, разом вони звучать злагоджено.
python scripts/art/sounds.py — пише games/static/sound.mp3 і таблицю місць у sound.js."""
import hashlib
import json
import re
import subprocess
import tempfile
import wave
from pathlib import Path

import numpy as np
from scipy.signal import butter, fftconvolve, sosfilt

SR = 44100
OUT = Path(__file__).resolve().parents[2] / "games" / "static"
R = np.random.default_rng(7)


def zeros(sec):
    return np.zeros(int(sec * SR))


def band(x, lo, hi, order=2):
    return sosfilt(butter(order, [lo, min(hi, SR / 2.1)], "band", fs=SR, output="sos"), x)


def low(x, hz, order=2):
    return sosfilt(butter(order, hz, "low", fs=SR, output="sos"), x)


def put(buf, x, t=0.0, vol=1.0):
    i = int(t * SR)
    n = min(len(x), len(buf) - i)
    if n > 0:
        buf[i:i + n] += x[:n] * vol
    return buf


def modes(parts, sec, attack=.0008):
    """parts: (частота, гучність, за скільки секунд стихає на 60 дБ)."""
    t = np.arange(int(sec * SR)) / SR
    y = sum(a * np.sin(2 * np.pi * f * t + R.uniform(0, 6.28) * .15) * np.exp(-6.9 * t / d) for f, a, d in parts)
    return y * (1 - np.exp(-t / attack))


def noise(sec, lo, hi, decay, attack=.0005):
    t = np.arange(int(sec * SR)) / SR
    return band(R.standard_normal(len(t)), lo, hi) * np.exp(-6.9 * t / decay) * (1 - np.exp(-t / attack))


def room(x, wet=.16, sec=.35, dark=5200, tail=.3):
    """Луна: ранні відбиття від стін і м'який хвіст."""
    x = np.concatenate([x, zeros(tail)])
    t = np.arange(int(sec * SR)) / SR
    ir = band(R.standard_normal(len(t)), 180, dark) * np.exp(-6.9 * t / sec)
    for d, g in ((.007, .8), (.013, .6), (.021, .45), (.034, .3)):
        ir[int(d * SR)] += g * 4
    ir /= np.sqrt((ir ** 2).sum())
    return x + wet * fftconvolve(x, ir)[:len(x)]


# ---------- матеріали ----------
def wood(f=420, vol=1.0, sec=.16, soft=1.0):  # лише для кубиків; шашки — draught
    """Дерево об дерево: глухий короткий тук."""
    p = [(f, 1, .085), (f * 1.87, .5, .055), (f * 2.76, .3, .04), (f * 4.3, .14 / soft, .022), (f * .52, .55, .1)]
    return vol * (modes(p, sec, .0009 * soft) + noise(sec, 700, 5200 / soft, .014) * .5)


def table(vol=1.0, f=128):
    """Стільниця, що відгукується на удар."""
    return vol * modes([(f, 1, .15), (f * 1.62, .55, .11), (f * 2.4, .3, .08)], .24, .002)


def die(vol=1.0):
    k = R.uniform(.92, 1.1)
    p = [(2350 * k, .5, .02), (3480 * k, .42, .016), (5150 * k, .28, .012), (7300 * k, .12, .009), (1180 * k, .5, .03)]
    return vol * (modes(p, .2, .0003) + noise(.2, 1500, 9000, .008) * .7) + put(zeros(.24), wood(R.uniform(330, 430), .75), 0)[:int(.2 * SR)] * vol + table(.26 * vol)[:int(.2 * SR)]


def rustle(sec, vol=1.0, lo=500, hi=2600, shape=None):
    """Карти ковзають по сукну: рівний м'який шурхіт, нерівності повільні, без тріску й шипіння."""
    n = int(sec * SR)
    wob = np.interp(np.arange(n), np.linspace(0, n, max(4, int(sec * 38))), R.uniform(.55, 1, max(4, int(sec * 38))))
    t = np.linspace(0, 1, n)
    return vol * low(band(R.standard_normal(n), lo, hi), 3000) * wob * (np.sin(np.pi * t) ** 1.3 if shape is None else shape(t))


def card(vol=1.0, f=150):
    """Карта лягає на сукно: коротке ковзання, м'який ляпас і глухий відгук столу."""
    y = zeros(.26)
    put(y, rustle(.09, .5, shape=lambda t: t ** 1.6), 0)
    put(y, low(noise(.11, 350, 2600, .05, .003), 2800), .075, 1.5)
    put(y, modes([(f, 1, .12), (f * 1.7, .4, .08)], .17, .004), .075, .6)
    return vol * y


def draught(f=300, vol=1.0):
    """Шашка на дошці: дерев'яний тук із закругленим початком."""
    p = [(f, 1, .11), (f * 1.93, .34, .06), (f * 2.9, .12, .035), (f * .5, .6, .13)]
    return vol * low(modes(p, .24, .0035) + noise(.24, 400, 2200, .02, .002) * .22, 2600)


# ---------- звуки ----------
def roll():
    y = zeros(1.15)
    for i in range(2):  # два кубики: три удари, як у малюнку, і дріж наприкінці
        ms = .82 + i * .09
        for t, v in ((.42, 1.0), (.7, .62), (.88, .34)):
            put(y, die(v * R.uniform(.85, 1.1)), ms * t + R.uniform(-.006, .006))
            put(y, die(v * .35), ms * t + R.uniform(.028, .05))
        t, gap, v = ms * .92, .03, .2
        while v > .04:
            put(y, die(v), t)
            t, gap, v = t + gap, gap * .8, v * .7
    return room(y, .2)


def piano(f, vol=1.0, sec=2.4):
    """Піаніно з повстю на струнах: три струни трохи врозлад, верхні частоти стихають раніше, молоточок ледь чутно."""
    t = np.arange(int(sec * SR)) / SR
    y, d = np.zeros(len(t)), 2.1 * (262 / f) ** .5
    for k, a, q in ((1, 1, 1), (2, .3, .55), (3, .11, .34), (4, .045, .22), (5, .02, .14)):
        fk = f * k * (1 + .0004 * k * k) ** .5
        for cents, g in ((-1.6, .3), (0, .4), (1.9, .3)):
            y += a * g * np.sin(2 * np.pi * fk * 2 ** (cents / 1200) * t + R.uniform(-.4, .4)) * (.8 * np.exp(-6.9 * t / (d * q * .45)) + .2 * np.exp(-6.9 * t / (d * q)))
    rise = np.sin(np.clip(t / .009, 0, 1) * np.pi / 2) ** 2
    put(y, low(noise(.06, 120, 700, .04, .004), 700), 0, .1)
    return vol * low(y * rise, 3200)


def hall(x, wet=.3, sec=1.5, bright=2600):
    """Простора м'яка луна, різна для лівого й правого вуха."""
    x = np.concatenate([x, zeros(sec * .55)])
    t = np.arange(int(sec * SR)) / SR
    out = []
    for _ in range(2):
        ir = low(band(R.standard_normal(len(t)), 220, bright), bright) * np.exp(-6.9 * t / sec) * np.clip(t / .03, 0, 1)
        out.append(x + wet * fftconvolve(x, np.concatenate([zeros(.014), ir / np.sqrt((ir ** 2).sum())]))[:len(x)])
    return np.column_stack(out)


def tune(notes, wet=.3, sec=1.5, tail=1.5):
    """notes: (коли, нота, гучність). Ноти дзвенять одна крізь одну, як під педаллю."""
    y = zeros(max(t for t, _, _ in notes) + tail)
    for t, n, v in notes:
        put(y, piano(N[n], v * R.uniform(.94, 1.04)), t)
    y[-int(.5 * SR):] *= np.linspace(1, 0, int(.5 * SR)) ** 1.5
    return hall(y, wet, sec)


def felt(f, vol=1.0):
    """Фішка на сукні: тихий округлий дотик, без стуку."""
    t = np.arange(int(.16 * SR)) / SR
    ph = 2 * np.pi * np.cumsum(f * (1 + .22 * np.exp(-t / .018))) / SR
    y = np.sin(ph) * np.exp(-6.9 * t / .11) * np.sin(np.clip(t / .009, 0, 1) * np.pi / 2) ** 2
    return vol * low(put(y, noise(.05, 250, 1100, .03, .006), 0, .25), 1300)


def glide(sec, f0, f1, attack=.08):
    """Напруга сідає або піднімається: м'який тон, що сповзає."""
    t = np.arange(int(sec * SR)) / SR
    ph = 2 * np.pi * np.cumsum(f0 * (f1 / f0) ** (t / sec)) / SR
    return low((np.sin(ph) + .25 * np.sin(2 * ph)) * np.sin(np.clip(t / attack, 0, 1) * np.pi / 2) ** 2 * (1 - t / sec) ** 1.6, 1200)


def dark():
    """Світло гасне: гул сідає, лишається одна низька нота."""
    y = zeros(2.0)
    put(y, glide(1.2, 220, 65), 0, .7)
    put(y, piano(N["E4"], .3), .02)
    put(y, piano(N["A3"], .42), .3)
    return hall(y, .34, 1.7, 1700)


def light():
    """Світло дали: гул підіймається, акорд розкривається вгору."""
    y = zeros(2.6)
    put(y, glide(.6, 98, 196, .35), 0, .3)
    for i, n in enumerate(("C4", "G4", "C5", "E5", "G5")):
        put(y, piano(N[n], .42 - i * .03), .16 + i * .085)
    return hall(y, .36, 1.9)


def news():
    y = zeros(1.5)
    put(y, rustle(.26, .5), 0)
    put(y, piano(N["D5"], .3), .15)
    put(y, piano(N["A4"], .24), .15)
    return hall(y, .28, 1.2)


def deal():
    y = zeros(.95)
    for i in range(6):
        put(y, card(R.uniform(.5, .7), R.uniform(150, 175)), i * .1 + R.uniform(0, .016))
    return room(y, .12, .3, 2600)


def take():
    """Карти зі столу згортають до руки."""
    y = zeros(.75)
    for i in range(3):
        put(y, rustle(.2, .7), i * .1)
    return room(put(y, card(.8, 135), .36), .12, .3, 2600)


def done():
    """Бито: одне довге ковзання вбік і купка лягає."""
    y = put(zeros(.8), rustle(.42, .9, 450, 2200, lambda t: np.sin(np.pi * t ** .8) ** 1.2), 0)
    return room(put(y, card(.6, 125), .36), .13, .3, 2400)


N = {"C3": 130.8, "G3": 196.0, "A3": 220.0, "C4": 261.6, "D4": 293.7, "E4": 329.6, "G4": 392.0, "A4": 440.0, "C5": 523.3, "D5": 587.3, "E5": 659.3, "G5": 784.0, "A5": 880.0, "C6": 1046.5}
SOUNDS = {
    "roll": [roll, roll, roll],  # перші: від них міряємо гучність, і саме цей звук схвалено — не міняти
    "step": [lambda f=f: room(felt(f), .1, .2, 2000, .08) for f in (392, 412, 440, 425)],
    "land": [lambda: hall(put(put(zeros(1.2), felt(330), 0), piano(N["G4"], .2), .01), .22, .9, 2000)],
    "tap": [lambda f=f: room(felt(f, .8), .06, .15, 1800, .06) for f in (520, 555)],
    "hop": [lambda f=f: room(draught(f), .1, .25, 2200, .15) for f in (310, 335, 322)],
    "knock": [lambda f=f: room(put(draught(f, 1.1), draught(f * 1.22, .3), .03), .13, .28, 2200, .18) for f in (245, 268)],
    "coin": [lambda: tune([(0, "E5", .4), (.09, "G5", .42)], tail=1.2), lambda: tune([(0, "G5", .38), (.09, "A5", .38)], tail=1.2)],
    "pay": [lambda: tune([(0, "G4", .42), (.13, "E4", .42)], tail=1.2), lambda: tune([(0, "A4", .42), (.13, "G4", .4)], tail=1.2)],
    "buy": [lambda: tune([(0, "C4", .3), (.01, "G4", .36), (.12, "C5", .4), (.22, "E5", .42)])],
    "build": [lambda: tune([(0, "G4", .34), (.1, "C5", .36), (.2, "D5", .36), (.32, "G5", .42), (.33, "C4", .26)])],
    "dark": [dark], "light": [light], "news": [news],
    "turn": [lambda: tune([(0, "G4", .36), (.15, "D5", .4)], tail=1.3)],
    "lap": [lambda: tune([(0, "C5", .34), (.1, "E5", .36), (.2, "G5", .4)], tail=1.3)],
    "crown": [lambda: tune([(0, "C5", .32), (.09, "G5", .36), (.18, "C6", .34)])],
    "win": [lambda: tune([(0, "C4", .36), (.14, "G4", .36), (.28, "C5", .38), (.42, "E5", .42), (.62, "D5", .34), (.82, "G5", .44), (1.12, "C3", .4), (1.13, "C4", .34), (1.15, "G4", .32), (1.17, "E5", .34), (1.2, "C6", .3)], .36, 2.0, 2.2)],
    "lose": [lambda: tune([(0, "E5", .34), (.3, "D5", .33), (.6, "A4", .36), (1.0, "C4", .34), (1.02, "G4", .32)], .36, 2.0, 1.9)],
    "play": [lambda f=f: room(card(1, f), .1, .28, 2600) for f in (150, 165, 140)],
    "beat": [lambda f=f: room(put(card(1.15, f), modes([(f * .62, 1, .16)], .2, .005), .07, .5), .13, .3, 2600) for f in (122, 132)],
    "deal": [deal], "done": [done], "take": [take],
    "slip": [lambda: room(rustle(.1, 1, 500, 2000), .06, .2, 2000, .06)],
}
# гучність на слух, дБ відносно кубиків (loud нижче), а не за піком: піки однакові, а відчуваються по-різному
LEVEL = {"roll": 0, "step": -14, "land": -10, "tap": -15, "hop": -7, "knock": -5, "coin": -7, "pay": -7, "buy": -5, "build": -5, "dark": -5, "light": -4, "news": -9, "turn": -6, "lap": -6,
         "crown": -5, "win": -2, "lose": -4, "play": -6, "beat": -4, "deal": -8, "done": -9, "take": -8, "slip": -15}


def loud(y):
    """Найгучніші 60 мс після корекції на чутливість вуха (спрощена K-крива: низ слабший, верх сильніший)."""
    y = y.mean(1)
    k = sosfilt(butter(1, 200, "high", fs=SR, output="sos"), y)
    k = k + .6 * sosfilt(butter(1, 1800, "high", fs=SR, output="sos"), y)
    w = int(.06 * SR)
    return np.sqrt(np.convolve(np.pad(k * k, (0, w)), np.ones(w) / w).max())


def main():
    gap = np.zeros((int(.09 * SR), 2))
    track, spots, at, base = [np.zeros((int(.1 * SR), 2))], {}, .1, None
    for name, variants in SOUNDS.items():
        for make in variants:
            y = make()
            y = np.column_stack([y, y]) if y.ndim == 1 else y
            y = sosfilt(butter(2, 45, "high", fs=SR, output="sos"), y, axis=0)
            y = y[:np.flatnonzero(np.abs(y).max(1) > .004 * np.abs(y).max())[-1] + 1]  # тишу в хвості не веземо
            fade = min(int(.12 * SR), len(y) // 4)
            y[-fade:] *= np.linspace(1, 0, fade)[:, None]
            if base is None:  # перший — кубики: від них і міряємо
                base = loud(y) / np.abs(y).max() * .62
            y *= base * 10 ** (LEVEL[name] / 20) / loud(y)
            assert np.abs(y).max() < .95, name
            spots.setdefault(name, []).append([round(at, 3), round(len(y) / SR, 3)])
            track += [y, gap]
            at += len(y) / SR + .09
    pcm = (np.concatenate(track) * 32000).astype("<i2")
    with tempfile.TemporaryDirectory() as d:
        wav = Path(d) / "s.wav"
        with wave.open(str(wav), "wb") as w:
            w.setnchannels(2), w.setsampwidth(2), w.setframerate(SR)
            w.writeframes(pcm.tobytes())
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(wav), "-c:a", "libmp3lame", "-b:a", "96k", str(OUT / "sound.mp3")], check=True)
    body = (OUT / "sound.mp3").read_bytes()
    js = OUT / "sound.js"
    s = js.read_text(encoding="utf-8")
    line = f'  const FILE = "sound.mp3?v={hashlib.sha1(body).hexdigest()[:10]}", SPOTS = {json.dumps(spots, separators=(",", ":"))};'
    s, n = re.subn(r"^  const FILE = .*$", lambda _: line, s, flags=re.M)
    assert n == 1
    js.write_text(s, encoding="utf-8")
    print(f"{at:.1f} с, {len(body) // 1024} КБ, звуків {sum(map(len, spots.values()))}")


if __name__ == "__main__":
    main()
