"""Спільне для рендерів графіки ігор: камера, світло, матеріали. 1 одиниця = 10 px екрана, камера ортогональна з нахилом.

Запуск: blender -b --factory-startup -P scripts/art/<файл>.py -- <тека для кадрів> [що саме]
"""
import math
import random
import sys
from pathlib import Path

import bpy
from mathutils import Vector

ARGS = sys.argv[sys.argv.index("--") + 1:]
OUT, ONLY = Path(ARGS[0]), set(ARGS[1:])
TILT = math.radians(30)
COS, SIN = math.cos(TILT), math.sin(TILT)


def want(name):
    return not ONLY or name in ONLY


def reset(samples=128):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    sc = bpy.context.scene
    sc.render.engine = "CYCLES"
    p = bpy.context.preferences.addons["cycles"].preferences
    p.compute_device_type = "OPTIX"
    p.get_devices()
    for d in p.devices:
        d.use = d.type == "OPTIX"
    c = sc.cycles
    c.device, c.samples, c.use_denoising, c.denoiser = "GPU", samples, True, "OPENIMAGEDENOISE"
    c.max_bounces, c.caustics_reflective, c.caustics_refractive = 6, False, False
    c.sample_clamp_indirect = 4
    sc.view_settings.view_transform = "AgX"
    sc.view_settings.look = "AgX - Medium High Contrast"
    w = bpy.data.worlds.new("w")
    sc.world = w
    world(0.02)
    return sc


def world(k, color=(1, 1, 1)):
    w = bpy.context.scene.world
    w.use_nodes = True
    bg = next(n for n in w.node_tree.nodes if n.type == "BACKGROUND")
    bg.inputs[0].default_value, bg.inputs[1].default_value = (*color, 1), k


def camera(w_units, px, py, at=(0, 0, 0), tilt=TILT):
    """w_units — ширина кадру; at — точка в центрі кадру."""
    cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
    bpy.context.collection.objects.link(cam)
    cam.data.type, cam.data.clip_end = "ORTHO", 2000
    cam.data.ortho_scale = w_units * max(1, py / px)
    cam.rotation_euler = (tilt, 0, 0)
    cam.location = Vector(at) + Vector((0, -math.sin(tilt), math.cos(tilt))) * 300
    sc = bpy.context.scene
    sc.camera = cam
    sc.render.resolution_x, sc.render.resolution_y, sc.render.resolution_percentage = px, py, 100
    return cam


def shoot(name, alpha=False):
    sc = bpy.context.scene
    sc.render.film_transparent = alpha
    sc.render.image_settings.file_format = "PNG"
    sc.render.image_settings.color_mode = "RGBA" if alpha else "RGB"
    sc.render.filepath = str(OUT / f"{name}.png")
    bpy.ops.render.render(write_still=True)


def area(loc, size, power, color=(1, 1, 1), target=(0, 0, 0)):
    li = bpy.data.lights.new("a", "AREA")
    li.energy, li.size, li.color = power, size, color
    o = bpy.data.objects.new("a", li)
    bpy.context.collection.objects.link(o)
    o.location = loc
    o.rotation_euler = (Vector(target) - Vector(loc)).to_track_quat("-Z", "Y").to_euler()
    return o


def point(loc, power, color=(1, 1, 1), r=.5):
    li = bpy.data.lights.new("p", "POINT")
    li.energy, li.color, li.shadow_soft_size = power, color, r
    o = bpy.data.objects.new("p", li)
    bpy.context.collection.objects.link(o)
    o.location = loc
    return o


# ---------- матеріали ----------
class Mat:
    """Невеликий помічник для вузлів."""

    def __init__(self, name, **kw):
        self.m = bpy.data.materials.new(name)
        self.m.use_nodes = True
        self.t = self.m.node_tree
        self.b = next(n for n in self.t.nodes if n.type == "BSDF_PRINCIPLED")
        for k, v in kw.items():
            self.set(k, v)

    KEYS = {"color": "Base Color", "rough": "Roughness", "metal": "Metallic", "coat": "Coat Weight", "coat_rough": "Coat Roughness",
            "sss": "Subsurface Weight", "sss_r": "Subsurface Radius", "sss_scale": "Subsurface Scale", "emit": "Emission Color", "emit_k": "Emission Strength", "trans": "Transmission Weight",
            "ior": "IOR", "normal": "Normal", "spec": "Specular IOR Level", "alpha": "Alpha", "sheen": "Sheen Weight"}

    def set(self, k, v):
        s = self.b.inputs[self.KEYS[k]]
        if isinstance(v, bpy.types.NodeSocket):
            self.t.links.new(v, s)
        else:
            s.default_value = (*v, 1) if isinstance(v, tuple) and len(v) == 3 and s.type == "RGBA" else v

    def node(self, kind, out=0, props=None, **inputs):
        n = self.t.nodes.new(kind)
        for k, v in (props or {}).items():
            setattr(n, k, v)
        for k, v in inputs.items():
            s = n.inputs[int(k[1:])] if k[0] == "i" and k[1:].isdigit() else n.inputs[k.replace("_", " ")]
            if isinstance(v, bpy.types.NodeSocket):
                self.t.links.new(v, s)
            else:
                s.default_value = v
        return n.outputs[out]

    def ramp(self, fac, stops):
        n = self.t.nodes.new("ShaderNodeValToRGB")
        self.t.links.new(fac, n.inputs[0])
        e = n.color_ramp.elements
        while len(e) < len(stops):
            e.new(.5)
        for el, (p, c) in zip(e, stops):
            el.position, el.color = p, (*c, 1) if len(c) == 3 else c
        return n.outputs[0]

    def math(self, op, a, b=0.0):
        return self.node("ShaderNodeMath", props={"operation": op}, i0=a, i1=b)

    def bump(self, height, strength=.2, dist=.1):
        self.set("normal", self.node("ShaderNodeBump", Height=height, Strength=strength, Distance=dist))


def hexc(h):
    """sRGB #rrggbb -> лінійний колір."""
    v = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    return tuple(c / 12.92 if c <= .04045 else ((c + .055) / 1.055) ** 2.4 for c in v)


def wood(name, stops, axis="Y", scale=1.0, rough=(.32, .5), coat=.0, bump=.25, ring=7.0, wave=.38, spec=.5):
    """Деревина: річні кільця, волокна, пори. Кожен об'єкт має свій зсув візерунка."""
    m = Mat(name)
    co = m.node("ShaderNodeTexCoord", out=3)
    rnd = m.node("ShaderNodeObjectInfo", out=5)
    off = m.node("ShaderNodeCombineXYZ", X=m.math("MULTIPLY", rnd, 91.7), Y=m.math("MULTIPLY", rnd, 37.3), Z=m.math("MULTIPLY", rnd, 53.1))
    co = m.node("ShaderNodeVectorMath", props={"operation": "ADD"}, i0=co, i1=off)
    k = {"Y": (1, .07, 1), "X": (.07, 1, 1)}[axis]
    fine = {"Y": (1, .025, 1), "X": (.025, 1, 1)}[axis]
    a = m.node("ShaderNodeMapping", Vector=co, Scale=tuple(x * scale for x in k))
    n = m.node("ShaderNodeTexNoise", Vector=a, Scale=.28, Detail=3.0, Roughness=.45, Distortion=.35)
    rings = m.math("ADD", m.math("MULTIPLY", m.math("SINE", m.math("MULTIPLY", n, ring * 6.28)), .5), .5)
    b = m.node("ShaderNodeMapping", Vector=co, Scale=tuple(x * scale for x in fine))
    fib = m.node("ShaderNodeTexNoise", Vector=b, Scale=5.0, Detail=6.0, Roughness=.65)
    pores = m.node("ShaderNodeTexNoise", Vector=b, Scale=16.0, Detail=3.0, Roughness=.6)
    f = m.math("ADD", m.math("MULTIPLY", rings, wave), m.math("MULTIPLY", fib, 1 - wave))
    f = m.math("ADD", f, m.math("MULTIPLY", m.math("SUBTRACT", rnd, .5), .16))
    col = m.ramp(f, stops)
    dark = m.ramp(pores, [(.36, (.35, .35, .35)), (.46, (1, 1, 1))])
    mix = m.t.nodes.new("ShaderNodeMix")
    mix.data_type, mix.blend_type = "RGBA", "MULTIPLY"
    mix.inputs[0].default_value = .7
    m.t.links.new(col, mix.inputs[6])
    m.t.links.new(dark, mix.inputs[7])
    m.set("color", mix.outputs[2])
    m.set("rough", m.node("ShaderNodeMapRange", i0=fib, i1=.3, i2=.7, i3=rough[0], i4=rough[1]))
    m.set("coat", coat)
    m.set("spec", spec)
    if bump:
        m.bump(m.math("ADD", pores, m.math("MULTIPLY", fib, .5)), bump, .06)
    return m.m


OAK = [(.25, hexc("#1d110a")), (.45, hexc("#38220f")), (.58, hexc("#4b2f18")), (.75, hexc("#614023"))]
CHERRY = [(.2, hexc("#3f2010")), (.45, hexc("#633519")), (.65, hexc("#7f4823")), (.85, hexc("#96592f"))]
WALNUT = [(.2, hexc("#160b06")), (.45, hexc("#331b0f")), (.65, hexc("#4d2c18")), (.85, hexc("#6a4025"))]
MAPLE = [(.2, hexc("#b98d56")), (.45, hexc("#d3ab74")), (.65, hexc("#e2c08d")), (.85, hexc("#edd3a6"))]
MAHOGANY = [(.2, hexc("#2b0d07")), (.45, hexc("#54200f")), (.65, hexc("#74321a")), (.85, hexc("#8d4526"))]


# ---------- форми ----------
def link(o, mat=None, smooth=False):
    if o.name not in bpy.context.collection.objects:
        bpy.context.collection.objects.link(o)
    if mat:
        o.data.materials.clear()
        o.data.materials.append(mat)
    if smooth:
        for p in o.data.polygons:
            p.use_smooth = True
    return o


def box(size, loc, mat=None, bevel=.0, seg=3, name="box"):
    sx, sy, sz = (s / 2 for s in size)
    v = [(x * sx, y * sy, z * sz) for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)]
    f = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
    me = bpy.data.meshes.new(name)
    me.from_pydata(v, [], f)
    o = link(bpy.data.objects.new(name, me), mat)
    o.location = loc
    if bevel:
        b = o.modifiers.new("b", "BEVEL")
        b.width, b.segments, b.limit_method = bevel, seg, "NONE"
        o.modifiers.new("n", "WEIGHTED_NORMAL")
        for p in me.polygons:
            p.use_smooth = True
    return o


def lathe(profile, loc=(0, 0, 0), mat=None, seg=96, name="lathe", close=True):
    """Тіло обертання з профілю [(r, z), ...] знизу догори."""
    v, f = [], []
    n = len(profile)
    for i in range(seg):
        a = 2 * math.pi * i / seg
        v += [(r * math.cos(a), r * math.sin(a), z) for r, z in profile]
    for i in range(seg):
        j = (i + 1) % seg
        f += [(i * n + k, j * n + k, j * n + k + 1, i * n + k + 1) for k in range(n - 1)]
    if close:
        f += [tuple(range(0, seg * n, n))[::-1], tuple(range(n - 1, seg * n, n))]
    me = bpy.data.meshes.new(name)
    me.from_pydata(v, [], f)
    me.validate()
    o = link(bpy.data.objects.new(name, me), mat, True)
    es = o.modifiers.new("e", "EDGE_SPLIT")
    es.split_angle = math.radians(38)
    o.location = loc
    return o


def tube(points, r, mat=None, name="tube", res=8, cyclic=False, bez=True):
    cu = bpy.data.curves.new(name, "CURVE")
    cu.dimensions, cu.bevel_depth, cu.bevel_resolution, cu.use_fill_caps = "3D", r, res, True
    s = cu.splines.new("BEZIER" if bez else "POLY")
    pts = s.bezier_points if bez else s.points
    pts.add(len(points) - 1)
    for p, q in zip(pts, points):
        p.co = q if bez else (*q, 1)
        if bez:
            p.handle_left_type = p.handle_right_type = "AUTO"
    s.use_cyclic_u = cyclic
    o = bpy.data.objects.new(name, cu)
    bpy.context.collection.objects.link(o)
    if mat:
        cu.materials.append(mat)
    return o


def rounded(pts):
    return pts


def catcher(size=400, z=0.0):
    o = box((size, size, .01), (0, 0, z - .005), Mat("catch", color=(.5, .5, .5)).m)
    o.is_shadow_catcher = True
    return o


def done():
    (OUT / "done.txt").write_text("ok")


def run(main):
    import traceback
    OUT.mkdir(parents=True, exist_ok=True)
    try:
        main()
        (OUT / "done.txt").write_text("ok")
    except Exception:
        (OUT / "done.txt").write_text(traceback.format_exc())


# ---------- новорічне ----------
def room(k=.5, glow=9.0, tint=(.9, .94, 1), only_glossy=True):
    """Кімната з вогниками довкола: метал і скло мають що відбивати."""
    w = bpy.context.scene.world
    w.use_nodes = True
    t = w.node_tree
    t.nodes.clear()
    N, L = t.nodes.new, t.links.new
    out, add = N("ShaderNodeOutputWorld"), N("ShaderNodeAddShader")
    base, dots, co, vo, lt, mul, lp = N("ShaderNodeBackground"), N("ShaderNodeBackground"), N("ShaderNodeTexCoord"), N("ShaderNodeTexVoronoi"), N("ShaderNodeMath"), N("ShaderNodeMath"), N("ShaderNodeLightPath")
    sep, rp = N("ShaderNodeSeparateXYZ"), N("ShaderNodeValToRGB")
    L(co.outputs[0], sep.inputs[0])
    L(sep.outputs[2], rp.inputs[0])
    e = rp.color_ramp.elements
    e[0].position, e[0].color = .35, (.05, .035, .025, 1)
    e[1].position, e[1].color = .95, (*tint, 1)
    L(rp.outputs[0], base.inputs[0])
    base.inputs[1].default_value = k
    vo.inputs["Scale"].default_value = 3.2
    L(co.outputs[0], vo.inputs["Vector"])
    lt.operation, lt.inputs[1].default_value = "LESS_THAN", .13
    L(vo.outputs["Distance"], lt.inputs[0])
    mul.operation = "MULTIPLY"
    L(lt.outputs[0], mul.inputs[0])
    if only_glossy:
        L(lp.outputs["Is Glossy Ray"], mul.inputs[1])
    else:
        mul.inputs[1].default_value = 1
    k2 = N("ShaderNodeMath")
    k2.operation, k2.inputs[1].default_value = "MULTIPLY", glow
    L(mul.outputs[0], k2.inputs[0])
    dots.inputs[0].default_value = (1, .62, .28, 1)
    L(k2.outputs[0], dots.inputs[1])
    L(base.outputs[0], add.inputs[0])
    L(dots.outputs[0], add.inputs[1])
    L(add.outputs[0], out.inputs[0])


def fir_mat(snow=.0):
    m = Mat("fir", rough=.5, spec=.35)
    rnd = m.node("ShaderNodeTexNoise", Vector=m.node("ShaderNodeTexCoord", out=3), Scale=1.6, Detail=4.0)
    col = m.ramp(rnd, [(.32, hexc("#0d2414")), (.5, hexc("#1d4526")), (.68, hexc("#3a6b35"))])
    if snow:
        z = m.node("ShaderNodeSeparateXYZ", out=2, Vector=m.node("ShaderNodeNewGeometry", out=1))
        n = m.node("ShaderNodeTexNoise", Vector=m.node("ShaderNodeTexCoord", out=3), Scale=.5, Detail=3.0)
        f = m.math("MULTIPLY", m.math("GREATER_THAN", z, .35), m.math("MULTIPLY", m.math("GREATER_THAN", n, 1 - snow), .85))
        mix = m.t.nodes.new("ShaderNodeMix")
        mix.data_type = "RGBA"
        m.t.links.new(f, mix.inputs[0])
        m.t.links.new(col, mix.inputs[6])
        mix.inputs[7].default_value = (.82, .88, .95, 1)
        col = mix.outputs[2]
    m.set("color", col)
    return m.m


def fir(start, direction, length, seed=1, mat=None, needle=1.25, r=.05, side=.42, z=.7, density=30, lift=.5):
    """Ялинова гілка: стебло, бічні гілочки, тисячі голок однією сіткою."""
    rnd = random.Random(seed)
    v, f = [], []
    d = Vector((*direction, 0)).normalized()
    perp = Vector((-d.y, d.x, 0))
    bark = Mat("bark", color=hexc("#4a3220"), rough=.8).m
    twigs = []

    def twig(p0, d0, ln, bend, zz):
        pts, p, q = [], Vector(p0), d0.copy()
        n = max(4, int(ln * 1.5))
        for i in range(n + 1):
            pts.append(p.copy())
            q = (q + perp * bend / n + Vector((0, 0, rnd.uniform(-.03, .03)))).normalized()
            p = p + q * ln / n
        twigs.append((pts, zz))
        return pts

    main = twig((*start, z), d, length, rnd.uniform(-.25, .25), 1)
    k, s = 0, 1
    for i in range(1, len(main) - 1):
        t = i / (len(main) - 1)
        if i % 2 == 0:
            continue
        s = -s
        a = math.radians(rnd.uniform(42, 58)) * s
        dd = (Matrix_rot(a) @ d)
        ln = length * side * (1 - t) ** .8 * rnd.uniform(.75, 1.05) + 1.2
        sub = twig(main[i], dd, ln, -s * .25, .8)
        if ln > 5:
            for j in range(2, len(sub) - 1, 3):
                a2 = math.radians(48) * (1 if j % 2 else -1)
                twig(sub[j], Matrix_rot(a2) @ dd, ln * .35 * (1 - j / len(sub)) + .9, 0, .7)
    for pts, th in twigs:
        tube([tuple(p) for p in pts], .13 * th, bark, res=2, bez=False)
        for a, b in zip(pts, pts[1:]):
            ax = (b - a)
            ln = ax.length
            ax.normalize()
            u = ax.orthogonal().normalized()
            w = ax.cross(u)
            for _ in range(int(ln * density)):
                ang = rnd.uniform(0, 2 * math.pi)
                out = u * math.cos(ang) + w * math.sin(ang)
                if out.z < -.5:
                    out.z *= -.4
                nd = (out * rnd.uniform(.75, 1.05) + ax * rnd.uniform(.55, .95) + Vector((0, 0, rnd.uniform(0, .25)))).normalized()
                ln2 = needle * rnd.uniform(.7, 1.1)
                p = a + ax * rnd.uniform(0, ln)
                o1 = nd.orthogonal().normalized() * r
                o2 = nd.cross(o1)
                m = p + nd * ln2 * .55
                n = len(v)
                v += [tuple(p + o1 * .7), tuple(p + o2 * .7), tuple(p - o1 * .7 - o2 * .7), tuple(m + o1), tuple(m + o2), tuple(m - o1 - o2), tuple(p + nd * ln2)]
                f += [(n, n + 1, n + 4, n + 3), (n + 1, n + 2, n + 5, n + 4), (n + 2, n, n + 3, n + 5), (n + 3, n + 4, n + 6), (n + 4, n + 5, n + 6), (n + 5, n + 3, n + 6)]
    me = bpy.data.meshes.new("needles")
    me.from_pydata(v, [], f)
    return link(bpy.data.objects.new("needles", me), mat or fir_mat())


def Matrix_rot(a):
    from mathutils import Matrix
    return Matrix.Rotation(a, 3, "Z")


def sphere(r, loc, mat, squash=1.0):
    bpy.ops.mesh.primitive_uv_sphere_add(segments=72, ring_count=40, radius=r, location=loc)
    o = bpy.context.object
    o.scale.z = squash
    return link(o, mat, True)


def bauble(r, loc, color, rough=.08, tilt=(.9, .5), sparkle=False):
    m = Mat("bauble", color=hexc(color), metal=.92, rough=rough, coat=1.0, coat_rough=.02)
    if sparkle:  # матова з дрібними блискітками
        vo = m.t.nodes.new("ShaderNodeTexVoronoi")
        vo.inputs["Scale"].default_value = 26
        m.set("normal", m.node("ShaderNodeBump", Height=vo.outputs["Distance"], Strength=.9, Distance=.12))
    x, y, _ = loc
    o = sphere(r, (x, y, r), m.m)
    g = Mat("cap", color=hexc("#d9b25a"), metal=1, rough=.22).m
    from mathutils import Euler, Matrix
    e = Euler((tilt[0], tilt[1], 0)).to_matrix().to_4x4()
    at = Matrix.Translation((x, y, r)) @ e
    c = lathe([(0, .0), (r * .27, 0), (r * .27, r * .2), (r * .2, r * .26), (0, r * .28)], (0, 0, 0), g)
    c.matrix_world = at @ Matrix.Translation((0, 0, r * .95))
    ring = tube([(r * .13 * math.cos(a), 0, r * .13 * math.sin(a)) for a in [i * math.pi / 4 for i in range(8)]], r * .03, g, cyclic=True)
    ring.matrix_world = at @ Matrix.Translation((0, 0, r * 1.32))
    return o


def mandarin(r, loc, leaf=True, seed=1):
    m = Mat("mandarin", rough=.38, sss=.4, sss_r=(1, .35, .08), sss_scale=.35, coat=.15)
    co = m.node("ShaderNodeTexCoord", out=3)
    n = m.node("ShaderNodeTexNoise", Vector=co, Scale=.9 / r * 2, Detail=3.0)
    m.set("color", m.ramp(n, [(.35, hexc("#d9620c")), (.6, hexc("#ee7d12")), (.8, hexc("#f59a2a"))]))
    p = m.t.nodes.new("ShaderNodeTexVoronoi")
    p.inputs["Scale"].default_value = 7
    m.t.links.new(co, p.inputs["Vector"])
    m.set("normal", m.node("ShaderNodeBump", Height=m.ramp(p.outputs["Distance"], [(.05, (0, 0, 0)), (.3, (1, 1, 1))]), Strength=.28, Distance=.06))
    x, y, _ = loc
    o = sphere(r, (x, y, r * .84), m.m, .84)
    for vtx in o.data.vertices:  # ямка біля хвостика
        q = vtx.co
        d = math.hypot(q.x, q.y) / r
        if q.z > 0 and d < .4:
            q.z -= r * .16 * (1 - d / .4) ** 2
    o.rotation_euler = (.42, -.3, seed)
    g = Mat("stem", color=hexc("#3d5a22"), rough=.6).m
    from mathutils import Vector as V
    top = V((x, y, r * .84)) + o.rotation_euler.to_matrix() @ V((0, 0, r * .72))
    s = lathe([(0, 0), (r * .1, 0), (r * .13, .06), (r * .05, .1), (r * .05, r * .16), (0, r * .17)], tuple(top), g, 16)
    s.rotation_euler = o.rotation_euler
    if leaf:
        lm = Mat("leaf", color=hexc("#24551f"), rough=.32, coat=.3).m
        vv, ff, ln = [], [], r * 1.35
        for i in range(13):
            t = i / 12
            w = math.sin(math.pi * t ** .85) * r * .33
            z = math.sin(t * 2.6) * r * .16
            vv += [(t * ln, -w, z + w * .3), (t * ln, 0, z), (t * ln, w, z + w * .3)]
        for i in range(12):
            ff += [(i * 3, i * 3 + 3, i * 3 + 4, i * 3 + 1), (i * 3 + 1, i * 3 + 4, i * 3 + 5, i * 3 + 2)]
        me = bpy.data.meshes.new("leaf")
        me.from_pydata(vv, [], ff)
        lo = link(bpy.data.objects.new("leaf", me), lm, True)
        lo.location, lo.rotation_euler = top, (.2, -.1, seed * 2.1)
        lo.modifiers.new("s", "SOLIDIFY").thickness = .05
    return o


def garland(points, step=3.4, power=26, seed=3, bulb=.36, light=70):
    """Дріт із теплими лампочками; повертає їхні місця."""
    wire = Mat("wire", color=hexc("#12301c"), rough=.5).m
    tube(points, .1, wire, res=4)
    glow = Mat("glow", color=(1, .8, .5), emit=(1, .52, .16), emit_k=power).m
    sock = Mat("sock", color=hexc("#173a22"), rough=.4).m
    cu = bpy.context.scene.collection.objects[-1] if False else None
    rnd, out, acc = random.Random(seed), [], 0.0
    # проходимо ламаною Кетмулла — Рома крізь ті самі точки
    pts = [Vector(p) for p in points]
    dense = []
    for i in range(len(pts) - 1):
        p0, p1, p2, p3 = pts[max(0, i - 1)], pts[i], pts[i + 1], pts[min(len(pts) - 1, i + 2)]
        for k in range(24):
            t = k / 24
            dense.append(.5 * ((2 * p1) + (p2 - p0) * t + (2 * p0 - 5 * p1 + 4 * p2 - p3) * t * t + (3 * p1 - p0 - 3 * p2 + p3) * t ** 3))
    for a, b in zip(dense, dense[1:]):
        acc += (b - a).length
        if acc >= step:
            acc = 0
            ang = rnd.uniform(0, 6.28)
            d = Vector((math.cos(ang), math.sin(ang), .35)).normalized()
            c = lathe([(0, 0), (.2, 0), (.23, .1), (.23, .5), (0, .52)], tuple(a), sock, 20)
            c.rotation_euler = d.to_track_quat("Z", "Y").to_euler()
            pos = a + d * .85
            s = sphere(bulb, tuple(pos), glow, 1.35)
            s.rotation_euler = c.rotation_euler
            if light:
                point(tuple(pos + Vector((0, 0, .7))), light, (1, .55, .2), .35)
            out.append(tuple(pos))
    return out
