"""Звуки ігор: фізична модель удару (власні частоти предмета + шум дотику + луна кімнати), усе в одному mp3.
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
def wood(f=420, vol=1.0, sec=.16, soft=1.0):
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


def metal(vol=1.0, f=2650, d=.32):
    k = R.uniform(.95, 1.07)
    p = [(f * k * r, a, d * q) for r, a, q in ((1, .5, 1), (1.005, .4, .9), (1.58, .55, .8), (2.24, .42, .62), (2.92, .3, .5), (3.75, .16, .35))]
    return vol * (modes(p, .5, .0004) + noise(.5, 4500, 13000, .008) * .35)


def marimba(f, vol=1.0, sec=.9):
    return vol * (modes([(f, 1, .75 * (440 / f) ** .4), (f * 3.93, .16, .16), (f * 9.2, .04, .05)], sec, .0025) + noise(sec, 300, 1800, .012) * .12)


def bell(f, vol=1.0, sec=1.6):
    return vol * modes([(f, 1, 1.5), (f * 1.003, .5, 1.3), (f * 2.0, .3, .9), (f * 2.997, .16, .6), (f * 4.2, .07, .35), (f * 5.4, .04, .2)], sec, .002)


def paper(sec, lo=1200, hi=7500, crackle=26, vol=1.0, shape=None):
    """Папір: шурхіт із дрібних зламів, а не рівний шум."""
    n = int(sec * SR)
    y = band(R.standard_normal(n), lo, hi) * .16
    for _ in range(int(crackle * sec * 10)):
        put(y, noise(.02, lo, hi, R.uniform(.003, .014)), R.uniform(0, sec - .02), R.uniform(.05, .5) ** 1.5)
    t = np.linspace(0, 1, n)
    return vol * y * (np.sin(np.pi * t ** .7) if shape is None else shape(t))


def card(vol=1.0, low=150):
    y = zeros(.2)
    put(y, paper(.07, 1800, 9000, 30, 1.0, lambda t: t ** 2), 0, .5)
    put(y, noise(.1, 900, 7000, .03), .06, 1.7)
    put(y, table(1, low), .06, .55)
    return vol * y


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


def coins(n, spread, f, vol=.55):
    y = zeros(spread + .5)
    for i in range(n):
        t = spread * (i / n) ** 1.15 + R.uniform(0, .02)
        put(y, metal(R.uniform(.45, 1) * (1 - .4 * i / n), f * R.uniform(.88, 1.22), R.uniform(.16, .36)), t, vol)
    return room(y, .16)


def tune(notes, voice, wet=.3, sec=1.0):
    y = zeros(max(t for t, _, _ in notes) + 1.7)
    for t, f, v in notes:
        put(y, voice(f, v), t)
    return room(y, wet, sec, 4200, .5)


def buy():
    y = zeros(.9)  # печатка на папір, тоді пара монет
    put(y, paper(.09, 1500, 7000, 20, .5), 0)
    put(y, wood(210, 1.1, .2, 1.6), .07)
    put(y, table(1.2, 96), .07)
    put(y, metal(.35, 2500, .4), .2)
    put(y, metal(.28, 2950, .45), .275)
    return room(y, .2)


def build():
    y = zeros(1.5)
    for t, v in ((0, .8), (.13, 1.0)):
        put(y, wood(560, v), t)
        put(y, metal(.16 * v, 1750, .1), t)
        put(y, table(.6 * v), t)
    for k, f in enumerate((1318.5, 1760)):
        put(y, bell(f, .2, 1.1), .27 + k * .09)
    return room(y, .24, .7)


def hum(sec, f0, f1, env):
    t = np.arange(int(sec * SR)) / SR
    ph = 2 * np.pi * np.cumsum(f0 * (f1 / f0) ** (t / sec)) / SR
    return (np.sin(ph) + .5 * np.sin(2 * ph) + .22 * np.sin(3 * ph) + .1 * np.sin(5 * ph)) * env(t / sec)


def breaker(vol=1.0):
    y = zeros(.35)
    put(y, metal(.3, 1350, .05), 0)
    put(y, noise(.1, 900, 6500, .02), 0, .9)
    put(y, wood(260, .9, .16), .012)
    put(y, table(1.2, 78), .014)
    return vol * y


def dark():
    y = zeros(1.3)
    put(y, breaker(1.1), 0)
    put(y, hum(1.1, 118, 34, lambda q: (1 - q) ** 2.2), .03, .34)
    return room(y, .3, .8, 2600)


def light():
    y = zeros(2.1)
    put(y, breaker(.75), 0)
    put(y, hum(.5, 60, 100, lambda q: np.sin(np.pi * q) ** 2), .04, .14)
    for i, f in enumerate((659.3, 830.6, 987.8, 1318.5)):
        put(y, bell(f, .24, 1.5), .16 + i * .085)
    return room(y, .3, 1.0)


def deal():
    y = zeros(.8)
    for i in range(6):
        put(y, card(R.uniform(.45, .65), 170), i * .085)
    return room(y, .12)


def take():
    y = zeros(1.0)
    for i in range(4):
        put(y, paper(.13, 1200, 6500, 26, .8), .42 + i * .075)
    return room(put(y, table(.4), .75), .12)


def done():
    return room(put(zeros(1.0), paper(.42, 900, 6500, 24, .9, lambda t: np.sin(np.pi * t) * (.4 + .6 * t)), .48), .14)


N = {"C4": 261.6, "E4": 329.6, "F4": 349.2, "G4": 392.0, "A4": 440.0, "C5": 523.3, "D5": 587.3, "E5": 659.3, "G5": 784.0, "A5": 880.0, "C6": 1046.5, "E6": 1318.5}
SOUNDS = {
    "roll": [roll, roll, roll],
    "step": [lambda f=f: room(wood(f, .55, .14, 1.3) + 0, .14, .25, tail=.1) for f in (610, 660, 700, 640)],
    "hop": [lambda f=f: room(put(put(zeros(.22), wood(f, .7), 0), table(.4), 0), .15) for f in (430, 465)],
    "knock": [lambda f=f: room(put(put(zeros(.25), wood(f, 1.1), 0), table(.9, 112), 0), .18) for f in (350, 385)],
    "coin": [lambda: coins(7, .34, 2650), lambda: coins(8, .38, 2780)],
    "pay": [lambda: coins(4, .3, 1950, .42), lambda: coins(5, .32, 2050, .42)],
    "buy": [buy], "build": [build], "dark": [dark], "light": [light],
    "news": [lambda: room(paper(.34, 1000, 7000, 30, 1.1), .12)],
    "turn": [lambda: tune([(0, N["D5"], .5), (.12, N["A5"], .55)], marimba, .26, .8)],
    "lap": [lambda: tune([(0, N["G4"], .4), (.08, N["C5"], .45), (.16, N["E5"], .5), (.24, N["G5"], .5)], marimba, .26, .8)],
    "crown": [lambda: tune([(0, N["A5"], .3), (.09, N["E6"], .3)], bell, .3)],
    "win": [lambda: tune([(i * .13, N[n], .5) for i, n in enumerate(("C5", "E5", "G5", "C6", "G5", "C6"))] + [(.8, N["E5"], .4), (.8, N["G5"], .4), (.8, N["C6"], .5)], marimba, .34, 1.2)
],
    "lose": [lambda: tune([(0, N["A4"], .5), (.24, N["F4"], .5), (.48, N["E4"], .5), (.78, N["C4"], .6)], marimba, .34, 1.2)],
    "play": [lambda: room(card(.95), .12), lambda: room(card(.9, 165), .12), lambda: room(card(1.0, 140), .12)],
    "beat": [lambda: room(card(1.15, 118), .16)],
    "deal": [deal], "done": [done], "take": [take],
    "slip": [lambda: room(paper(.11, 1800, 8000, 24, .5), .08, tail=.08)],
}
# гучність відносно найгучнішого, щоб нічого не різало вухо
LOUD = {"roll": .8, "step": .42, "hop": .55, "knock": .75, "coin": .5, "pay": .45, "buy": .75, "build": .6, "dark": .85, "light": .6, "news": .45, "turn": .45, "lap": .5,
        "crown": .5, "win": .65, "lose": .6, "play": .6, "beat": .75, "deal": .5, "done": .5, "take": .5, "slip": .28}


def main():
    track, spots, at = [zeros(.1)], {}, .1
    for name, variants in SOUNDS.items():
        for make in variants:
            y = make()
            y = sosfilt(butter(2, 45, "high", fs=SR, output="sos"), y)
            y = y[:np.flatnonzero(np.abs(y) > .0022 * np.abs(y).max())[-1] + 1]  # тишу в хвості не веземо
            fade = int(.03 * SR)
            y[-fade:] *= np.linspace(1, 0, fade)
            y *= LOUD[name] / np.abs(y).max()
            spots.setdefault(name, []).append([round(at, 3), round(len(y) / SR, 3)])
            track += [y, zeros(.09)]
            at += len(y) / SR + .09
    pcm = (np.concatenate(track) * 32000).astype("<i2")
    with tempfile.TemporaryDirectory() as d:
        wav = Path(d) / "s.wav"
        with wave.open(str(wav), "wb") as w:
            w.setnchannels(1), w.setsampwidth(2), w.setframerate(SR)
            w.writeframes(pcm.tobytes())
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(wav), "-c:a", "libmp3lame", "-b:a", "80k", str(OUT / "sound.mp3")], check=True)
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
