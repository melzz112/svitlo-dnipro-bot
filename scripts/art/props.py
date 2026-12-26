"""Монета: кадри обертання."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from common import *  # noqa: E402,F403


def rig(k=1.0):
    room(.6 * k, 8)
    area((-28, 26, 46), 20, 17000 * k, (1, .9, .76))
    area((34, -20, 40), 30, 4000 * k, (.8, .88, 1))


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
    for n, f in (("coin", coin),):
        if want(n):
            f()


if __name__ == "__main__":
    run(main)
