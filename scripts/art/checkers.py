"""Дошка й шашки."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from common import *  # noqa: E402,F403

CELL, RIM = 4.4, 1.6


def rig(flat=False):
    room(.6, 7)
    area((-28, 26, 46), 22, 17000, (1, .9, .76)).visible_glossy = not flat
    area((34, -20, 40), 30, 3500, (.8, .88, 1))


def board():
    reset(200)
    w = 8 * CELL + 2 * RIM
    camera(40, 1200, 1140, (0, 0, 0))
    rig(True)
    light, dark = wood("maple", MAPLE, "Y", 1.5, (.3, .42), .35, .08, 5, .12), wood("walnut", CHERRY, "X", 1.5, (.3, .42), .35, .12, 6, .16)
    for y in range(8):
        for x in range(8):
            box((CELL - .03, CELL - .03, .5), ((x - 3.5) * CELL, (y - 3.5) * CELL, -.25), light if (x + y) % 2 else dark, .035, 2)
    brass = Mat("br", color=hexc("#c79a4c"), metal=1, rough=.3).m
    a = 4 * CELL + .09
    for sx, sy, lx, ly in ((0, a, 2 * a + .18, .18), (0, -a, 2 * a + .18, .18), (a, 0, .18, 2 * a), (-a, 0, .18, 2 * a)):
        box((lx, ly, .5), (sx, sy, -.24), brass)
    rx, ry, m = wood("rimx", MAHOGANY, "X", 1.2, (.28, .42), .4, .1, 6, .14), wood("rimy", MAHOGANY, "Y", 1.2, (.28, .42), .4, .1, 6, .14), a + .09 + (RIM - .18) / 2
    for s in (-1, 1):
        box((w, RIM - .18, 1.5), (0, s * m, -.55), rx, .16, 4)
        box((RIM - .18, w - 2 * (RIM - .18), 1.5), (s * m, 0, -.55), ry, .16, 4)
    box((w - 1, w - 1, 1), (0, 0, -1.0), rx)
    catcher(200, -1.5)
    shoot("board", True)


def man_profile(r=1.86, h=.92):
    p = [(0, 0), (r - .16, 0), (r - .03, .07), (r, .2)]
    for k in range(3):  # насічка по боку
        z = .27 + k * .14
        p += [(r, z), (r - .06, z + .035), (r, z + .07)]
    p += [(r, h - .16), (r - .05, h - .05), (r - .16, h)]
    for q in (1.36,):  # точені кільця згори
        p += [(q + .13, h), (q + .08, h - .1), (q - .02, h - .12), (q - .1, h - .02), (q - .16, h)]
    p += [(1.1, h), (1.04, h - .08), (0, h - .08)]
    return p


def star(z, mat, r=1.05, h=.42):
    """Восьмипроменева гранована зірка."""
    v, f = [(0, 0, h)], []
    for i in range(16):
        a, q = math.pi * i / 8 + math.pi / 2, (r if i % 4 == 0 else r * .74 if i % 2 == 0 else r * .36)
        v.append((q * math.cos(a), q * math.sin(a), 0))
    for i in range(16):
        f.append((0, 1 + i, 1 + (i + 1) % 16))
    me = bpy.data.meshes.new("star")
    me.from_pydata(v, [], f)
    o = link(bpy.data.objects.new("star", me), mat)
    o.location = (0, 0, z)
    return o


def flake(z, mat, r=.98):
    """Сніжинка, інкрустована латунню."""
    def bar(x, y, ln, a):
        o = box((ln, .085, .07), (x, y, z), mat, .02, 2)
        o.rotation_euler.z = a
    for i in range(6):
        a = math.pi * i / 3 + math.pi / 6
        c, s = math.cos(a), math.sin(a)
        bar(c * r / 2, s * r / 2, r, a)
        for at, ln in ((.5, .34), (.76, .26)):
            for q in (1, -1):
                b = a + q * math.pi / 3.2
                bar(c * r * at + math.cos(b) * ln / 2, s * r * at + math.sin(b) * ln / 2, ln, b)


def men():
    kinds = {"w": [(.2, hexc("#c9a676")), (.45, hexc("#e0c497")), (.65, hexc("#ecd7b1")), (.85, hexc("#f5e6c8"))],
             "b": [(.2, hexc("#120a08")), (.45, hexc("#25120d")), (.65, hexc("#3a1a12")), (.85, hexc("#4d2418"))]}
    for k, stops in kinds.items():
        for king in (0, 1):
            reset(200)
            camera(4.4, 264, 300, (0, -.12, .62))
            rig()
            m = wood("m", stops, "X", 2.2, (.22, .34), .6, .04, 5, .16)
            lathe(man_profile(), (0, 0, 0), m)
            if not king:
                flake(.92 - .085, Mat("f", color=hexc("#c9983f"), metal=1, rough=.25).m)
            else:
                o = lathe(man_profile(), (.05, .03, .92), m)
                o.rotation_euler.z = .5
                for q in (0, .92):
                    ring = Mat("g", color=hexc("#efc05a"), metal=1, rough=.34).m
                    lathe([(1.80, q + .36), (1.885, q + .38), (1.885, q + .56), (1.80, q + .58)], (.05 * bool(q), .03 * bool(q), 0), ring, close=False)
                star(.92 * 2 - .1, ring)
            shoot({"w": "w", "b": "b"}[k] + ("k" if king else "m"), True)


def main():
    if want("board"):
        board()
    if want("men"):
        men()


if __name__ == "__main__":
    run(main)
