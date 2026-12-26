"""Обкладинки ігор для лобі: великі плани з розмитим тлом."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import checkers  # noqa: E402
import props  # noqa: E402
import table  # noqa: E402
from common import *  # noqa: E402,F403

PX, PY = 1086, 480
DECK = Path(ARGS[0]).parent / "deck"


def persp(loc, target, lens, focus, fstop):
    cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
    bpy.context.collection.objects.link(cam)
    cam.location = loc
    cam.rotation_euler = (Vector(target) - Vector(loc)).to_track_quat("-Z", "Y").to_euler()
    d = cam.data
    d.lens, d.clip_end = lens, 1000
    d.dof.use_dof, d.dof.focus_distance, d.dof.aperture_fstop = True, (Vector(focus) - Vector(loc)).length, fstop
    d.dof.aperture_blades = 0
    sc = bpy.context.scene
    sc.camera = cam
    sc.render.resolution_x, sc.render.resolution_y, sc.render.resolution_percentage = PX, PY, 100


def bokeh(n, x, y, z, seed, power=30, r=.42):
    """Далека гірлянда: у розмитті стає кружальцями."""
    rnd = random.Random(seed)
    for i in range(n):
        c = rnd.choice(((1, .5, .15), (1, .6, .25), (1, .42, .1), (1, .7, .4)))
        m = Mat("bk", color=c, emit=c, emit_k=power * rnd.uniform(.4, 1.2)).m
        sphere(r, (rnd.uniform(*x), rnd.uniform(*y), rnd.uniform(*z)), m)


def flame(x, y, z, k=1.0):
    m = Mat("fl", color=(1, .7, .3))
    h = m.node("ShaderNodeSeparateXYZ", out=2, Vector=m.node("ShaderNodeTexCoord", out=0))
    m.set("emit", m.ramp(h, [(0, (.1, .16, .9)), (.16, (1, .3, .05)), (.45, (1, .62, .22)), (.8, (1, .5, .12)), (1, (1, .28, .04))]))
    m.set("emit_k", 7.0)
    o = lathe([(0, 0), (.2, .12), (.33, .45), (.36, .8), (.29, 1.3), (.16, 1.85), (.05, 2.4), (0, 2.6)], (x, y, z - .25), m.m, close=False)
    o.visible_shadow = False
    point((x, y, z + 1.1), 2600 * k, (1, .55, .2), .5)


def card_mat(c):
    m = Mat("card", rough=.6, spec=.2)
    im = bpy.data.images.load(str(DECK / ("back.png" if c == "back" else "deck.png")), check_existing=True)
    uv = m.node("ShaderNodeTexCoord", out=2)
    if c != "back":
        i, j = "6789TJQKA".index(c[0]), "SHDC".index(c[1])
        uv = m.node("ShaderNodeMapping", Vector=uv, Location=(i / 9, 1 - (j + 1) / 4, 0), Scale=(1 / 9, 1 / 4, 1))
    t = m.t.nodes.new("ShaderNodeTexImage")
    t.image, t.interpolation = im, "Cubic"
    m.t.links.new(uv, t.inputs[0])
    m.set("color", t.outputs[0])
    return m.m


def card(c, loc, rot, bend=.0):
    w, h, r, v = 6.3, 8.8, .36, []
    for cx, cy, a0 in ((w / 2 - r, h / 2 - r, 0), (-w / 2 + r, h / 2 - r, 90), (-w / 2 + r, -h / 2 + r, 180), (w / 2 - r, -h / 2 + r, 270)):
        v += [(cx + r * math.cos(math.radians(a0 + k * 15)), cy + r * math.sin(math.radians(a0 + k * 15))) for k in range(7)]
    me = bpy.data.meshes.new("card")
    n = len(v)
    me.from_pydata([(x, y, .02) for x, y in v] + [(x, y, 0) for x, y in v], [],
                   [tuple(range(n)), tuple(range(n, 2 * n))[::-1]] + [((i + 1) % n, i, n + i, n + (i + 1) % n) for i in range(n)])
    lay = me.uv_layers.new()
    for li, loop in enumerate(me.loops):
        x, y, _ = me.vertices[loop.vertex_index].co
        lay.data[li].uv = (x / w + .5, y / h + .5)
    o = link(bpy.data.objects.new("card", me))
    me.materials.append(card_mat(c))
    me.materials.append(Mat("edge", color=(.8, .78, .72)).m)
    for p in me.polygons[1:]:
        p.material_index = 1
    o.location, o.rotation_euler = loc, rot
    return o


def scene():
    reset(260)
    room(.05, 5, (.4, .55, 1))


def durak():
    scene()
    table.planks(110, 150, 10)
    for k, (c, a) in enumerate((("QD", 27), ("KS", 9), ("AH", -10), ("JC", -29))):  # віяло стоїть, трохи відхилене
        r = math.radians(a)
        o = card(c, (3.2 + 7.5 * math.sin(-r), -.05 * k, 4.6 + 7.5 * (math.cos(r) - 1)), (0, 0, 0))
        from mathutils import Matrix
        o.rotation_euler = (Matrix.Rotation(math.radians(74), 3, "X") @ Matrix.Rotation(r, 3, "Z")).to_euler()
    for k in range(9):
        card("back", (15.6, 5 + k * .01, .03 + k * .035), (0, 0, .5 + k * .02))
    card("6H", (14.0, -1.5, .05), (0, 0, -.35))
    table.candle(-11.6, 3.0, False)
    flame(-11.4, 2.95, 7.9, 1.5)
    nd = fir_mat(.3)
    fir((-30, 13), (1, -.06), 34, 3, nd, side=.3, z=1)
    fir((32, 12), (-1, -.12), 24, 6, nd, side=.34, z=1)
    bauble(2.4, (-18, 4.5, 0), "#8e0f1a", .07)
    mandarin(2.2, (-6.3, 6.5, 0), True, 1)
    bauble(1.6, (21, 7.5, 0), "#c99a3f", .3, sparkle=True)
    bokeh(46, (-40, 40), (30, 55), (3, 26), 4)
    area((14, -26, 22), 14, 2600, (1, .72, .46), (3, 0, 4))
    area((-30, -10, 30), 20, 1500, (.45, .6, 1), (3, 0, 4))
    persp((0, -36, 10.5), (0, 0, 5.0), 46, (3, -1, 5), .032)
    shoot("hero_durak")


def men_at(x, y, side, king=False):
    m = MEN[side]
    lathe(checkers.man_profile(), (x, y, 0), m)
    if not king:
        checkers.flake(.835, MEN["g"])
        for o in list(bpy.data.objects):
            if o.name.startswith("box") and abs(o.location.z - .835) < 1e-4 and o.get("at") is None:
                o["at"] = 1
                o.location.x += x
                o.location.y += y
    if king:
        lathe(checkers.man_profile(), (x + .05, y, .92), m)
        g = MEN["g"]
        for q in (0, .92):
            lathe([(1.80, q + .36), (1.885, q + .38), (1.885, q + .56), (1.80, q + .58)], (x + .05 * bool(q), y, 0), g, close=False)
        checkers.star(1.76, g).location = (x + .05, y, 1.76)


MEN = {}


def shashky():
    scene()
    table.planks(120, 150, 10)
    checkers_board()
    MEN["w"] = wood("mw", [(.2, hexc("#c9a676")), (.45, hexc("#e0c497")), (.65, hexc("#ecd7b1")), (.85, hexc("#f5e6c8"))], "X", 2.2, (.22, .34), .6, .04, 5, .16)
    MEN["b"] = wood("mb", [(.2, hexc("#120a08")), (.45, hexc("#25120d")), (.65, hexc("#3a1a12")), (.85, hexc("#4d2418"))], "X", 2.2, (.22, .34), .6, .04, 5, .16)
    MEN["g"] = Mat("g", color=hexc("#efc05a"), metal=1, rough=.3).m
    at = lambda i, j: ((i - 3.5) * 4.4, (j - 3.5) * 4.4)  # noqa: E731
    men_at(*at(4, 1), "w", True)
    for i, j, s in ((1, 0, "w"), (2, 1, "w"), (6, 1, "w"), (3, 2, "b"), (5, 4, "b"), (6, 3, "b"), (1, 4, "b"), (2, 3, "w"), (0, 5, "b"), (2, 5, "b"), (4, 5, "b"), (6, 5, "b"), (3, 6, "b"), (5, 6, "b"), (1, 6, "b"), (7, 6, "b")):
        men_at(*at(i, j), s)
    table.candle(-25, 14, False)
    flame(-24.8, 14, 7.9, 3)
    nd = fir_mat(.3)
    fir((36, 24), (-1, -.05), 50, 3, nd, side=.3, z=1)
    bauble(3, (25, 15, 0), "#8e0f1a", .07)
    bauble(2.2, (-14, 23, 0), "#c99a3f", .3, sparkle=True)
    bokeh(46, (-45, 45), (40, 60), (1, 26), 7)
    area((20, -26, 24), 14, 9000, (1, .74, .5), (2, -8, 1))
    area((-30, -20, 30), 20, 2600, (.45, .6, 1), (2, -8, 1))
    persp((-3.5, -29, 10.5), (1.0, -7.5, 1.0), 42, (2.2, -11, 1.6), .026)
    shoot("hero_checkers")


def checkers_board():
    c = checkers.CELL
    light, dark = wood("maple", MAPLE, "Y", 1.5, (.24, .36), .4, .06, 5, .12), wood("walnut", WALNUT, "X", 1.5, (.24, .36), .4, .1, 6, .16)
    for y in range(8):
        for x in range(8):
            box((c - .03, c - .03, .5), ((x - 3.5) * c, (y - 3.5) * c, -.25), light if (x + y) % 2 else dark, .035, 2)
    rim = wood("rim", MAHOGANY, "X", 1.2, (.28, .42), .4, .1, 6, .14)
    for s in (-1, 1):
        box((8 * c + 3, 1.5, 1.4), (0, s * (4 * c + .76), -.6), rim, .16, 4)
        box((1.5, 8 * c, 1.4), (s * (4 * c + .76), 0, -.6), rim, .16, 4)


def main():
    for n, f in (("durak", durak), ("checkers", shashky)):
        if want(n):
            f()


run(main)
