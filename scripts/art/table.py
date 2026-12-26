"""Стіл при свічці й при лампі: тло всіх ігор."""
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from common import *  # noqa: E402,F403

UP = 2.4  # кадр трохи вище, щоб ялина не обрізалася
CANDLE = (-13.6, 37.5)  # де стоїть свічка


def planks(w=66, h=150, n=6):
    m = wood("oak", OAK, "Y", 1.0, (.5, .68), 0, .5, 9, .16, .28)
    rnd, pw = random.Random(4), w / n
    for i in range(n):
        box((pw - .12, h, 2), (-w / 2 + pw * (i + .5) + 1.7, 0, -1 + rnd.uniform(-.03, .03)), m, .16, 3, f"plank{i}")
    box((w, h, 1), (0, 0, -2.2), Mat("gap", color=(.004, .002, .001), rough=1).m)


def candle(x, y, lit):
    brass = Mat("brass", color=hexc("#b98a3e"), metal=1, rough=.28)
    n = brass.node("ShaderNodeTexNoise", Scale=1.4, Detail=5.0)
    brass.set("rough", brass.node("ShaderNodeMapRange", i0=n, i1=.35, i2=.7, i3=.18, i4=.46))
    lathe([(0, .0), (4.3, .0), (4.75, .25), (5.0, .8), (5.1, 1.0), (4.95, 1.05), (4.6, .55), (4.0, .4), (2.2, .42), (1.75, .7), (1.7, 2.2),
           (1.95, 2.35), (1.95, 2.55), (1.4, 2.6)], (x, y, 0), brass.m)
    tube([(x - 4.7, y - .6, .9), (x - 6.6, y - 1.6, 1.4), (x - 7.4, y, 1.6), (x - 6.6, y + 1.6, 1.4), (x - 4.7, y + .6, .9)], .28, brass.m)
    wax = Mat("wax", color=hexc("#efe2c4"), rough=.42, sss=.6, sss_r=(1.0, .5, .25), sss_scale=.35)
    if not lit:  # віск світиться зсередини біля полум'я
        z = wax.node("ShaderNodeSeparateXYZ", out=2, Vector=wax.node("ShaderNodeNewGeometry"))
        wax.set("emit", wax.ramp(wax.node("ShaderNodeMapRange", i0=z, i1=1.0, i2=7.6), [(0, (.10, .02, .002)), (.55, (.55, .17, .03)), (1, (1, .56, .2))]))
        wax.set("emit_k", 1.5)
    o = lathe([(0, 1.0), (1.42, 1.0), (1.42, 6.9), (1.36, 7.35), (1.2, 7.5), (1.02, 7.35), (.8, 7.0), (0, 6.85)], (x, y, 0), wax.m)
    rnd = random.Random(9)
    for k in range(6):  # патьоки
        a, z = rnd.uniform(-2.9, .3), rnd.uniform(3.2, 5.6)
        px, py = x + 1.43 * math.cos(a), y + 1.43 * math.sin(a)
        tube([(px, py, 7.3), (px * 1.0, py, (7.3 + z) / 2), (px, py, z)], .17 + rnd.random() * .09, wax.m)
    tube([(x, y, 6.8), (x + .03, y, 7.6), (x + .2, y - .05, 8.0)], .09, Mat("wick", color=(.01, .008, .006), rough=1).m)
    return o


def soft(o):
    """Без відблиску самого світильника на лаку."""
    o.visible_glossy = True
    return o


def decor(lit):
    needles = fir_mat(.36)
    fir((23, 47.5), (-1, -.06), 25, 3, needles, side=.34, z=1.0)
    fir((23.5, 46), (-.42, -1), 19, 5, needles, side=.36, z=.8)
    fir((-23, 49.5), (1, -.1), 21, 8, needles, side=.3, z=.8)
    fir((22, 52), (-.7, -.55), 17, 12, needles, side=.4, z=1.8)
    bauble(2.7, (15.2, 41.2, 0), "#8e0f1a", .07, (.7, -.6))
    bauble(1.9, (10.6, 43.6, 0), "#c99a3f", .3, (.9, .5), True)
    bauble(1.7, (17.6, 36.2, 0), "#c9ccd2", .1, (.6, .7))
    mandarin(2.5, (6.0, 46.6, 0), True, 1)
    mandarin(2.3, (18.0, 30.6, 0), True, 2.6)
    return garland([(-24, 45, .4), (-17, 46.6, 1.5), (-9.5, 45.4, 1.4), (-2.5, 47.0, .6), (3.5, 43.2, .5), (9.4, 40.4, .5), (13.0, 45.6, 2.2), (19.0, 43.6, 2.6),
                    (15.0, 36.8, 1.0), (18.2, 33.4, 1.2), (14.8, 29.0, .4), (17.6, 24.6, .3), (21.0, 21.0, .3)],
                   3.0, 14 if lit else 26, light=60 if lit else 170)


def main():
    import json
    for lit in (False, True):
        name = "bg_lit" if lit else "bg_dark"
        if not want(name):
            continue
        reset(300)
        camera(39, 1080, 2340, (0, UP, 0))
        planks()
        candle(*CANDLE, lit)
        spots = decor(lit)
        x, y = CANDLE
        if lit:
            room(.55, 6)
            soft(area((-6, 34, 80), 46, 90000, (1, .92, .8), (0, 6, 0)))
        else:
            room(.03, 5, (.4, .55, 1))
            soft(point((x, y - .3, 16), 26000, (1, .6, .26), 1.2))  # вище за справжнє полум'я: світла пляма ширша
            point((x, y - .2, 8.9), 500, (1, .6, .25), .3)
            soft(area((60, -50, 70), 60, 42000, (.4, .56, 1), (0, -20, 0)))
            soft(area((0, -10, 90), 60, 30000, (1, .62, .32), (0, 4, 0)))
        # місця лампочок і вогника у частках ширини кадру (від лівого верхнього кута)
        flat = [[round((a + 19.5) / 39, 4), round((84.5 / 2 - ((b - UP) * COS + c * SIN)) / 39, 4)] for a, b, c in spots + [(x + .2, y - .05, 8.0)]]
        (OUT / "spots.json").write_text(json.dumps(flat))
        shoot(name)


if __name__ == "__main__":
    run(main)
