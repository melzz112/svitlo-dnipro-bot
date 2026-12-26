"""Кубики (кадри кидка), монета, фішки «Дніпрополії»."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from common import *  # noqa: E402,F403
from mathutils import Euler, Matrix, Quaternion  # noqa: E402


def rig(k=1.0):
    room(.6 * k, 8)
    area((-28, 26, 46), 20, 17000 * k, (1, .9, .76))
    area((34, -20, 40), 30, 4000 * k, (.8, .88, 1))


# грань -> напрям нормалі; протилежні в сумі дають 7
FACES = {1: (0, 0, 1), 6: (0, 0, -1), 2: (0, -1, 0), 5: (0, 1, 0), 3: (1, 0, 0), 4: (-1, 0, 0)}
PIPS = {1: [(0, 0)], 2: [(-1, -1), (1, 1)], 3: [(-1, -1), (0, 0), (1, 1)], 4: [(-1, -1), (1, 1), (-1, 1), (1, -1)],
        5: [(-1, -1), (1, 1), (-1, 1), (1, -1), (0, 0)], 6: [(-1, -1), (-1, 0), (-1, 1), (1, -1), (1, 0), (1, 1)]}


def die():
    bone = Mat("bone", color=hexc("#fbfaf6"), rough=.22, sss=.2, sss_r=(.6, .4, .25), sss_scale=.3, coat=.5).m
    ink, red = Mat("ink", color=(.012, .011, .012), rough=.35).m, Mat("red", color=hexc("#a01818"), rough=.3).m
    root = bpy.data.objects.new("die", None)
    bpy.context.collection.objects.link(root)
    b = box((2.6, 2.6, 2.6), (0, 0, 0), bone, .42, 6)
    b.parent = root
    for n, d in FACES.items():
        q = Vector(d).to_track_quat("Z", "Y")
        for x, y in PIPS[n]:
            r = .44 if n == 1 else .27
            p = lathe([(r, -.05), (r, .008), (r * .9, .02), (0, .02)], (0, 0, 0), red if n == 1 else ink, 32, close=False)
            p.parent = root
            p.matrix_local = Matrix.Translation(q @ Vector((x * .68, y * .68, 1.3))) @ q.to_matrix().to_4x4()
    root.rotation_mode = "QUATERNION"
    return root


def dice(n_frames=12):
    """Рядок на кожне число: кубик котиться й лягає ним догори. Останній кадр — спокій."""
    reset(64)
    camera(4.8, 144, 144, (0, 0, 0))
    rig(2.6)
    d = die()
    for n, up in FACES.items():
        flat = Vector(up).rotation_difference(Vector((0, 0, 1)))
        rest = Quaternion((0, 0, 1), math.radians(18 + n * 9)) @ flat
        for f in range(n_frames):
            t = 1 - f / (n_frames - 1)
            turn = 6.9 * t ** 1.25
            d.rotation_quaternion = Quaternion(Vector((.8, .55, .12 * t)).normalized(), turn) @ Quaternion((0, 0, 1), 1.1 * t) @ rest
            shoot(f"die{n}_{f:02d}", True)


def text(s, size, depth, mat):
    cu = bpy.data.curves.new("t", "FONT")
    cu.body, cu.size, cu.extrude, cu.bevel_depth, cu.align_x, cu.align_y = s, size, depth, .015, "CENTER", "CENTER"
    import glob
    p = [f for f in glob.glob(bpy.utils.system_resource("DATAFILES", path="fonts") + "/Inter.woff2")]
    cu.font = bpy.data.fonts.load(p[0])
    o = bpy.data.objects.new("t", cu)
    bpy.context.collection.objects.link(o)
    cu.materials.append(mat)
    return o


def coin(n=10):
    reset(64)
    camera(3.0, 96, 96, (0, 0, 0))
    rig(3.2)
    gold = Mat("gold", color=hexc("#e0ab45"), metal=1, rough=.24).m
    root = bpy.data.objects.new("coin", None)
    bpy.context.collection.objects.link(root)
    c = lathe([(0, -.1), (1.0, -.1), (1.03, -.16), (1.2, -.16), (1.26, -.1), (1.26, .1), (1.2, .16), (1.03, .16), (1.0, .1), (0, .1)], (0, 0, 0), gold)
    c.parent = root
    for s in (1, -1):
        t = text("₴", 2.1, .05, Mat("deep", color=hexc("#7a4a10"), metal=1, rough=.4).m)
        t.parent = root
        t.location, t.rotation_euler = (0, 0, .1 * s), (0 if s > 0 else math.pi, 0, 0)
    for f in range(n):
        root.rotation_euler = (math.pi * f / n + .25, .22, .2)
        shoot(f"coin_{f:02d}", True)


def main():
    for n, f in (("dice", dice), ("coin", coin)):
        if want(n):
            f()


if __name__ == "__main__":
    run(main)
