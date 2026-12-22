"""Казахские брелоки для печати PLA в два цвета (моделируются в Blender).

Шесть штук: қошқар мүйіз, шаңырақ, киіз үй, ту (флаг), домбыра, тұмар.
Каждый — плоская основа 2,4 мм (цвет 1) и рельеф 1 мм строго поверх неё (цвет 2). Цвета нигде не делят
один слой, поэтому на всю пластину нужна ОДНА смена филамента: с AMS — сама, без AMS — пауза на высоте 2,4 мм.

    python models/kazakh_keychains.py [папка]      # по умолчанию dist/keychains

Скрипт сам запускает Blender (переменная BLENDER или blender в PATH), получает STL, .blend и картинку,
затем собирает 3MF. С BAMBU_CLI (путь к bambu-studio) делает проект для A1 и проверяет его нарезкой.
"""
from __future__ import annotations

import json
import math
import os
import subprocess
import sys
from pathlib import Path

BASE_H = 2.4            # толщина основы: 12 слоёв по 0,2
RELIEF_H = 1.0          # высота рельефа: 5 слоёв
TOP = BASE_H + RELIEF_H
CHAMFER = 0.4           # фаска у стола: нет «слоновьей ноги», приятно держать
HOLE_R = 2.5            # отверстие под кольцо
LUG_R = 5.6             # ушко: стенка 3,1 мм
BLUE, GOLD = "#0098B8", "#F5B80C"

TITLES = {
    "muiz": "Қошқар мүйіз", "shanyraq": "Шаңырақ", "kiiz_ui": "Киіз үй",
    "tu": "Ту (флаг)", "dombyra": "Домбыра", "tumar": "Тұмар",
}
# место на столе 256×256, мм (центр габарита)
LAYOUT = {
    "muiz": (52, 190), "shanyraq": (112, 190), "kiiz_ui": (174, 190),
    "tu": (62, 118), "tumar": (128, 118), "dombyra": (186, 104),
}


# ================================================================ 2D-контуры (чистый Python)
def circle(c, r, n=96):
    return [(c[0] + r * math.cos(2 * math.pi * i / n), c[1] + r * math.sin(2 * math.pi * i / n)) for i in range(n)]


def bez(p0, p1, p2, p3, n=20):
    out = []
    for i in range(n + 1):
        t = i / n
        a, b, c, d = (1 - t) ** 3, 3 * (1 - t) ** 2 * t, 3 * (1 - t) * t * t, t ** 3
        out.append((a * p0[0] + b * p1[0] + c * p2[0] + d * p3[0], a * p0[1] + b * p1[1] + c * p2[1] + d * p3[1]))
    return out


def spiral(c, r0, r1, a0, turns, n=48):
    """a0 в градусах; turns < 0 — по часовой."""
    out = []
    for i in range(n + 1):
        t = i / n
        a, r = math.radians(a0) + 2 * math.pi * turns * t, r0 + (r1 - r0) * t
        out.append((c[0] + r * math.cos(a), c[1] + r * math.sin(a)))
    return out


def clean(pts, eps=0.02):
    out = []
    for p in pts:
        if not out or math.dist(p, out[-1]) > eps:
            out.append(p)
    if len(out) > 1 and math.dist(out[0], out[-1]) <= eps:
        out.pop()
    return out


def stroke(pts, w0, w1=None, cap=8):
    """Линия с круглыми концами, ширина плавно w0 → w1."""
    w1 = w0 if w1 is None else w1
    p = clean(pts)
    n = len(p)
    left, right = [], []
    for i in range(n):
        a, b = p[max(i - 1, 0)], p[min(i + 1, n - 1)]
        d = math.dist(a, b)
        nx, ny = -(b[1] - a[1]) / d, (b[0] - a[0]) / d
        h = (w0 + (w1 - w0) * i / (n - 1)) / 2
        left.append((p[i][0] + nx * h, p[i][1] + ny * h))
        right.append((p[i][0] - nx * h, p[i][1] - ny * h))

    def arc(c, start, end):
        a0 = math.atan2(start[1] - c[1], start[0] - c[0])
        r = math.dist(start, c)
        return [(c[0] + r * math.cos(a0 - math.pi * k / cap), c[1] + r * math.sin(a0 - math.pi * k / cap)) for k in range(1, cap)]
    return left + arc(p[-1], left[-1], right[-1]) + right[::-1] + arc(p[0], right[0], left[0])


def rounded(pts, r, n=8):
    """Скругляет углы многоугольника; r — число или список радиусов."""
    out, m = [], len(pts)
    for i, p in enumerate(pts):
        ri = r[i] if isinstance(r, (list, tuple)) else r
        a, b = pts[i - 1], pts[(i + 1) % m]
        if ri <= 0:
            out.append(p)
            continue
        ua = [(a[k] - p[k]) / math.dist(a, p) for k in (0, 1)]
        ub = [(b[k] - p[k]) / math.dist(b, p) for k in (0, 1)]
        ang = math.acos(max(-1, min(1, ua[0] * ub[0] + ua[1] * ub[1])))
        t = ri / math.tan(ang / 2)
        s, e = [p[k] + ua[k] * t for k in (0, 1)], [p[k] + ub[k] * t for k in (0, 1)]
        bis = [ua[k] + ub[k] for k in (0, 1)]
        L = math.hypot(*bis)
        c = [p[k] + bis[k] / L * ri / math.sin(ang / 2) for k in (0, 1)]
        a0, a1 = math.atan2(s[1] - c[1], s[0] - c[0]), math.atan2(e[1] - c[1], e[0] - c[0])
        da = (a1 - a0 + math.pi) % (2 * math.pi) - math.pi
        out += [(c[0] + ri * math.cos(a0 + da * k / n), c[1] + ri * math.sin(a0 + da * k / n)) for k in range(n + 1)]
    return out


def rect(x0, y0, x1, y1):
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def diamond(c, w, h):
    return [(c[0] - w / 2, c[1]), (c[0], c[1] - h / 2), (c[0] + w / 2, c[1]), (c[0], c[1] + h / 2)]


def tf(pts, dx=0.0, dy=0.0, rot=0.0, s=1.0, mirror=False):
    a = math.radians(rot)
    out = []
    for x, y in pts:
        x, y = (-x if mirror else x) * s, y * s
        out.append((x * math.cos(a) - y * math.sin(a) + dx, x * math.sin(a) + y * math.cos(a) + dy))
    return out


def inset(pts, d):
    """Контур внутрь на d (для гладких/скруглённых контуров, где радиусы больше d)."""
    p = clean(pts)
    area = sum(p[i - 1][0] * p[i][1] - p[i][0] * p[i - 1][1] for i in range(len(p)))
    s = 1 if area > 0 else -1
    out = []
    for i in range(len(p)):
        a, b, c = p[i - 1], p[i], p[(i + 1) % len(p)]
        n1 = (-(b[1] - a[1]) / math.dist(a, b) * s, (b[0] - a[0]) / math.dist(a, b) * s)
        n2 = (-(c[1] - b[1]) / math.dist(b, c) * s, (c[0] - b[0]) / math.dist(b, c) * s)
        k = d / max(0.3, 1 + n1[0] * n2[0] + n1[1] * n2[1])
        out.append((b[0] + (n1[0] + n2[0]) * k, b[1] + (n1[1] + n2[1]) * k))
    return out


def horns(w=1.7, s=1.0, stem=5.0):
    """Пара рогов «қошқар мүйіз»: общий стебель снизу, завитки наружу. Стебель от (0,0), высота ≈ stem+9."""
    c, r = (4.75, stem + 4.6), 3.9
    right = bez((0, 0), (0, stem * 0.6), (c[0] - r, stem), (c[0] - r, c[1]), 14)[:-1] + spiral(c, r, 1.25, 180, -1.12)
    parts = []
    for m in (False, True):
        parts += [tf(stroke(right, w / s, 1.35 / s), s=s, mirror=m)]
    return parts


# ================================================================ дизайн: что из чего состоит
# base: контуры основы (объединяются); lug: центр ушка; add/cut/add2: рельеф = (add − cut) + add2, clip — обрезка рельефа
def d_muiz():
    R = 23.0
    add2 = [diamond((0, 0), 7.4, 7.4)]
    for k in range(4):
        add2 += [tf(p, rot=90 * k) for p in horns(w=2.0, s=1.15, stem=7.8)]
        add2 += [tf(diamond((0, 18.2), 2.8, 3.6), rot=45 + 90 * k), tf(diamond((0, 8.6), 2.8, 7.0), rot=45 + 90 * k)]
    return dict(base=[circle((0, 0), R, 160)], lug=(0, R + 2.4), add=[circle((0, 0), R, 160)],
                cut=[circle((0, 0), R - 1.7, 160)], add2=add2, cut2=[diamond((0, 0), 2.6, 2.6)])


def d_shanyraq():
    R = 23.0
    add2 = []
    for k in range(28):                                                  # уықтар
        add2.append(tf(stroke([(0, 15.2), (0, 21.8)], 1.5, 1.7), rot=360 / 28 * (k + 0.5)))
    for rot in (0, 90):                                                  # крестовина из трёх гнутых жердей
        for off, bow in ((-3.1, -1.5), (0, 0), (3.1, 1.5)):
            y = math.sqrt(14.6 ** 2 - off ** 2)
            add2.append(tf(stroke(bez((off, -y), (off + bow, -y / 3), (off + bow, y / 3), (off, y)), 1.4), rot=rot))
    return dict(base=[circle((0, 0), R, 160)], lug=(0, R + 2.4), rings=[(R, R - 1.7), (16.0, 13.8)], add2=add2)


def d_kiiz_ui():
    wall_w, wall_h, dome = 23.0, 15.0, 17.0
    y0, y1, y2 = -17.0, -17.0 + wall_h, -17.0 + wall_h + dome            # низ, верх стен, верх купола
    right = bez((wall_w, y1), (wall_w - 1.5, y1 + 8), (11, y2 - 3), (6.2, y2), 24)
    out = [(-wall_w, y0), (wall_w, y0)] + right + [(-x, y) for x, y in reversed(right)]
    out = rounded(out, [1.6, 1.6] + [0] * (len(out) - 2))
    cap = rounded(rect(-7.4, y2 - 1.2, 7.4, y2 + 2.0), 1.2)
    inner = inset(out, 1.6)
    band = rect(-30, y1 - 1.0, 30, y1 + 4.6)                             # басқұр — тканый пояс
    door = rect(-5.6, y0, 5.6, y1 - 1.0)
    add2 = [cap]
    lattice = []                                                         # кереге
    for k in range(-14, 15):
        x = k * 4.4
        lattice += [stroke([(x - 10, y0 - 4), (x + 14, y0 + 20)], 1.05), stroke([(x + 10, y0 - 4), (x - 14, y0 + 20)], 1.05)]
    uyks = []
    for k in range(-5, 6):
        uyks.append(stroke([(k * 1.15, y2), (k * 4.3, y1 + 4)], 1.05, 1.3))
    belt = [rect(-30, y1 - 1.0, 30, y1 + 0.2), rect(-30, y1 + 3.6, 30, y1 + 4.8)]
    for k in range(-8, 9):
        belt.append([(k * 3.4 - 1.35, y1 + 0.1), (k * 3.4 + 1.35, y1 + 0.1), (k * 3.4, y1 + 2.7)])
    door_p = [tf(p, dy=y0 + 3.0) for p in horns(w=1.2, s=0.46, stem=5.5)] + [diamond((0, y0 + 11.7), 2.0, 2.6)]
    return dict(base=[out, cap], lug=(0, y2 + 5.6), add=[out], cut=[inner],
                groups=[dict(add=lattice, clip=out, cut=[band, door]), dict(add=uyks, clip=out, cut=[band]),
                        dict(add=belt, clip=out),
                        dict(add=[rect(-5.6, y0, 5.6, y1 - 0.4)], cut=[rect(-4.3, y0 + 1.6, 4.3, y1 - 1.0)])],
                add2=add2 + door_p)


def d_tu():
    W, H = 33.0, 19.0
    out = rounded(rect(-W, -H, W, H), 3.0)
    cx, cy = 4.5, 5.2
    add2 = [circle((cx, cy), 5.9)]
    for k in range(32):                                                  # 32 луча-зерна, как на флаге
        ray = [(-0.3, 6.9), (0.3, 6.9), (0.56, 8.9), (0.3, 10.8), (-0.3, 10.8), (-0.56, 8.9)]
        add2.append(tf(ray, dx=cx, dy=cy, rot=360 / 32 * k))
    # беркут: верх крыльев повторяет дугу солнца, снизу — ступени маховых перьев
    up, lo, n = [], [], 26
    for i in range(n + 1):
        t = i / n
        a = math.radians(-86 + 72 * t)
        r = 12.0 + 6.6 * t ** 1.6
        up.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    feathers = 6
    for i in range(feathers + 1):
        t = 0.1 + 0.9 * i / feathers
        a = math.radians(-86 + 72 * t)
        th = 5.4 * (1 - t) ** 0.55 + 0.2
        r = 12.0 + 6.6 * t ** 1.6 + th
        q = (cx + r * math.cos(a), cy + r * math.sin(a))
        if i:                                                            # вырез между перьями
            r2 = r - (0.9 if i < feathers else 0.2)
            lo.append((cx + (r2 + 0.9) * math.cos(a - 0.07), cy + (r2 + 0.9) * math.sin(a - 0.07)))
            lo.append((cx + r2 * math.cos(a - 0.05), cy + r2 * math.sin(a - 0.05)))
        else:
            lo.append(q)
    wing = up + lo[::-1]
    body = [(cx - 1.5, -7.6), (cx - 0.4, -6.9), (cx + 0.7, -6.9), (cx + 2.6, -8.0), (cx + 1.5, -8.5), (cx + 2.2, -11), (cx + 1.3, -13.6),
            (cx + 3.2, -16.3), (cx + 1.2, -15.9), (cx, -16.6), (cx - 1.2, -15.9), (cx - 3.2, -16.3), (cx - 1.3, -13.6), (cx - 2.2, -11)]
    add2 += [wing, [(2 * cx - x, y) for x, y in wing], body]
    # национальный орнамент у древка
    x = -26.4
    orn = []
    for k in range(4):
        y = -13.4 + 8.93 * k
        for m in (False, True):
            hook = bez((0, -3.4), (0, -1.2), (0.55, -0.6), (0.55, 0.6), 8)[:-1] + spiral((2.05, 0.6), 1.5, 0.75, 180, -0.72, 20)
            orn.append(tf(stroke(hook, 1.1, 0.95), dx=x, dy=y, mirror=m))
        orn.append(diamond((x, y + 4.2), 2.3, 2.4))
    line = rect(x + 4.4, -H + 0.5, x + 5.5, H - 0.5)
    return dict(base=[out], lug=(-W + 2.6, H + 2.4), add=[out], cut=[inset(out, 1.4)], add2=add2,
                groups=[dict(add=orn + [line], clip=inset(out, 0.6))])


def d_dombyra():
    half = bez((3.4, 9.5), (4.4, 4.5), (12.6, 1.5), (13.2, -9), 24)[:-1] + bez((13.2, -9), (13.6, -20), (7, -25.5), (0, -25.5), 24)
    body = half + [(-x, y) for x, y in reversed(half[:-1])]
    neck = rect(-3.4, 8.0, 3.4, 44.0)
    head = rounded([(-3.4, 43), (3.4, 43), (5.2, 47), (5.2, 55), (-5.2, 55), (-5.2, 47)], [0, 0, 2, 2, 2, 2])
    pegs = [rounded(rect(3.6, 51.0, 9.4, 53.8), 1.2), rounded(rect(-9.4, 47.6, -3.6, 50.4), 1.2)]   # құлақ — два колка
    add2 = [circle((0, -4.0), 3.3)]
    strings = [stroke([(-1.25, -15.6), (-1.25, 49.0), (-4.2, 49.0)], 0.95), stroke([(1.25, -15.6), (1.25, 52.4), (4.2, 52.4)], 0.95)]
    frets = [rect(-3.4, y, 3.4, y + 0.95) for y in (12.0, 16.6, 20.8, 24.6, 28.0, 31.2, 34.2, 37.0, 42.6)]
    bridge = [rounded(rect(-4.6, -16.6, 4.6, -14.8), 0.8)]
    orn = [tf(p, dy=-22.7) for p in horns(w=1.15, s=0.42, stem=3.2)]
    side = []
    for m in (False, True):
        side.append(tf(stroke(bez((8.6, -17.2), (11.2, -11.5), (9.4, -5), (5.6, -5.4), 16)[:-1] + spiral((6.4, -8.0), 2.7, 1.1, 107, 0.62, 24), 1.3, 1.1), mirror=m))
    return dict(base=[body, neck, head] + pegs, lug=(0, 58.6), add=[body], cut=[inset(body, 1.5)],
                add2=strings + frets + bridge + orn + side,
                groups=[dict(add=add2, cut=[circle((0, -4.0), 2.1)]), dict(add=pegs, cut=[])])


def d_tumar():
    apex, xb, yb = (0, 21.0), 25.0, -13.0
    out = rounded([(-xb, yb), (xb, yb), apex], [4.0, 4.0, 5.0], 14)
    inner = rounded([(-14.6, yb + 4.7), (14.6, yb + 4.7), (0, 12.3)], 1.0)
    drops, dots = [], []
    for x, L in ((-16.5, 8.5), (-8.25, 10.5), (0, 12.5), (8.25, 10.5), (16.5, 8.5)):   # салпыншақ — подвески
        y = yb - L
        d = bez((x + 1.9, yb + 1.0), (x + 1.9, y + 5), (x + 3.4, y + 3.4), (x + 3.4, y), 10)[:-1] + \
            [(x + 3.4 * math.cos(a), y + 3.4 * math.sin(a)) for a in [-math.pi * k / 16 for k in range(17)]]
        d += [(2 * x - px, py) for px, py in reversed(d[:-17])]
        drops.append(d)
        dots += [circle((x, y), 2.0, 40), stroke([(x, y + 3.4), (x, yb - 0.6)], 1.3)]
    orn = [tf(p, dy=yb + 6.6) for p in horns(w=1.35, s=0.86, stem=3.2)] + [diamond((0, 6.0), 2.6, 4.4)]
    return dict(base=[out] + drops, lug=(0, apex[1] - 0.6), add=[out], cut=[inset(out, 1.5)],
                groups=[dict(add=[inner], cut=[inset(inner, 1.15)])], add2=orn + dots)


DESIGNS = {"muiz": d_muiz, "shanyraq": d_shanyraq, "kiiz_ui": d_kiiz_ui, "tu": d_tu, "dombyra": d_dombyra, "tumar": d_tumar}


# ================================================================ Blender
def blender_main(out: Path, samples: int, res: float) -> None:
    import bmesh
    import bpy

    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    bpy.context.preferences.filepaths.save_version = 0       # без копий .blend1
    scene.unit_settings.system, scene.unit_settings.scale_length, scene.unit_settings.length_unit = "METRIC", 0.001, "MILLIMETERS"

    def link(me, name):
        ob = bpy.data.objects.new(name, me)
        scene.collection.objects.link(ob)
        return ob

    def prism(pts, z0, z1, chamfer=0.0):
        p = clean(pts)
        if sum(p[i - 1][0] * p[i][1] - p[i][0] * p[i - 1][1] for i in range(len(p))) < 0:
            p = p[::-1]
        bm = bmesh.new()
        lo = [bm.verts.new((x, y, z0)) for x, y in p]
        hi = [bm.verts.new((x, y, z1)) for x, y in p]
        rings = [lo, hi]
        if chamfer:
            mid = [bm.verts.new((x, y, z0 + chamfer)) for x, y in p]
            for v, (x, y) in zip(lo, inset(p, chamfer)):
                v.co = (x, y, z0)
            rings = [lo, mid, hi]
        n = len(p)
        for a, b in zip(rings, rings[1:]):
            for i in range(n):
                bm.faces.new((a[i], a[(i + 1) % n], b[(i + 1) % n], b[i]))
        caps = [bm.faces.new(lo[::-1]), bm.faces.new(hi)]
        bm.normal_update()                       # без нормалей невыпуклые крышки триангулируются неверно
        bmesh.ops.triangulate(bm, faces=caps, ngon_method="EAR_CLIP")
        me = bpy.data.meshes.new("p")
        bm.to_mesh(me)
        bm.free()
        return link(me, "p")

    def boolean(a, others, op):
        """Модификатор Boolean (решатель Manifold) сразу для списка деталей."""
        others = [o for o in others if o]
        if not others:
            return a
        col = bpy.data.collections.new("ops")
        for o in others:
            col.objects.link(o)
        md = a.modifiers.new("b", "BOOLEAN")
        md.operation, md.solver, md.operand_type, md.collection = op, "MANIFOLD", "COLLECTION", col
        dg = bpy.context.evaluated_depsgraph_get()
        me = bpy.data.meshes.new_from_object(a.evaluated_get(dg))
        assert len(me.polygons), f"пустой результат {op}"
        a.modifiers.clear()
        a.data = me
        for o in others:
            bpy.data.objects.remove(o)
        bpy.data.collections.remove(col)
        return a

    def union(polys, z0, z1, chamfer=0.0):
        obs = [prism(p, z0, z1, chamfer) for p in polys]
        return boolean(obs[0], obs[1:], "UNION")

    def cutters(polys):
        return [prism(p, -1, TOP + 1) for p in polys]

    def material(name, hexc):
        m = bpy.data.materials.new(name)
        m.use_nodes = True
        b = m.node_tree.nodes["Principled BSDF"]
        srgb = [int(hexc[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        b.inputs["Base Color"].default_value = (*[c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in srgb], 1)
        b.inputs["Roughness"].default_value = 0.42
        m.diffuse_color = b.inputs["Base Color"].default_value
        return m

    mats = {"base": material("PLA 1 — основа", BLUE), "relief": material("PLA 2 — рельеф", GOLD)}
    parts = {}
    for key, fn in DESIGNS.items():
        d = fn()
        lug = d["lug"]
        hole = [circle(lug, HOLE_R, 48)]
        base = union(d["base"] + [circle(lug, LUG_R, 72)], 0, BASE_H, CHAMFER)
        base = boolean(base, cutters(hole), "DIFFERENCE")

        def ring(o, i):
            return boolean(prism(o, BASE_H, TOP), cutters([i]), "DIFFERENCE")
        pieces = []
        for ro, ri in d.get("rings", []):
            pieces.append(ring(circle((0, 0), ro, 160), circle((0, 0), ri, 160)))
        if "add" in d:
            pieces.append(boolean(union(d["add"], BASE_H, TOP), cutters(d["cut"]), "DIFFERENCE"))
        for g in d.get("groups", []):
            o = union(g["add"], BASE_H, TOP)
            if g.get("clip"):
                o = boolean(o, cutters([g["clip"]]), "INTERSECT")
            pieces.append(boolean(o, cutters(g.get("cut", [])), "DIFFERENCE"))
        pieces.append(union(d["add2"], BASE_H, TOP))
        pieces.append(ring(circle(lug, LUG_R, 72), circle(lug, HOLE_R + 1.4, 48)))      # ободок ушка
        relief = boolean(pieces[0], pieces[1:], "UNION")
        relief = boolean(relief, cutters(hole + d.get("cut2", [])), "DIFFERENCE")
        for kind, ob in (("base", base), ("relief", relief)):
            me = ob.data
            bm = bmesh.new()
            bm.from_mesh(me)
            bm.normal_update()
            bmesh.ops.triangulate(bm, faces=bm.faces, ngon_method="EAR_CLIP")
            bm.normal_update()
            # версии Blender по-разному режут грани с дырками: проверяем результат, а не верим ему
            z0, z1 = (0, BASE_H) if kind == "base" else (BASE_H, TOP)
            assert all(e.is_manifold for e in bm.edges), f"{key}_{kind}: сетка не замкнута"
            top = [f for f in bm.faces if all(abs(v.co.z - z1) < 1e-4 for v in f.verts)]
            assert all(f.normal.z > 0 for f in top if f.calc_area() > 1e-3), f"{key}_{kind}: вывернутые грани"
            if kind == "relief":
                area, vol = sum(f.calc_area() for f in top), bm.calc_volume(signed=True)
                assert abs(area * (z1 - z0) - vol) < 0.05, f"{key}_{kind}: перекрытые грани, {area:.2f} мм² / {vol:.2f} мм³"
            bm.to_mesh(me)
            bm.free()
            ob.name = me.name = f"{key}_{kind}"
            me.materials.clear()
            me.materials.append(mats[kind])
            parts[(key, kind)] = ob

    stl = out / "stl"
    stl.mkdir(parents=True, exist_ok=True)
    for (key, kind), ob in parts.items():
        bpy.ops.object.select_all(action="DESELECT")
        ob.select_set(True)
        n = 1 if kind == "base" else 2
        bpy.ops.wm.stl_export(filepath=str(stl / f"{key}_{n}_{'osnova' if n == 1 else 'relief'}.stl"), export_selected_objects=True,
                              apply_modifiers=True, forward_axis="Y", up_axis="Z")
    # раскладка как на столе
    for key in DESIGNS:
        vs = [v.co for v in parts[(key, "base")].data.vertices]
        cx, cy = (min(v.x for v in vs) + max(v.x for v in vs)) / 2, (min(v.y for v in vs) + max(v.y for v in vs)) / 2
        for kind in ("base", "relief"):
            parts[(key, kind)].location = (LAYOUT[key][0] - cx, LAYOUT[key][1] - cy, 0)

    # сцена для картинки
    me = bpy.data.meshes.new("table")
    me.from_pydata([(-600, -600, -0.02), (900, -600, -0.02), (900, 900, -0.02), (-600, 900, -0.02)], [], [(0, 1, 2, 3)])
    me.materials.append(material("Стол", "#ECE9E3"))
    link(me, "Стол (не печатать)")
    world = bpy.data.worlds.new("w")
    scene.world = world
    world.use_nodes = True
    world.node_tree.nodes["Background"].inputs[0].default_value = (1, 1, 1, 1)
    world.node_tree.nodes["Background"].inputs[1].default_value = 0.45
    sun = bpy.data.lights.new("sun", "SUN")
    sun.energy, sun.angle = 2.6, 0.12
    so = bpy.data.objects.new("sun", sun)
    so.rotation_euler = (math.radians(48), 0, math.radians(-38))
    scene.collection.objects.link(so)
    cam = bpy.data.cameras.new("cam")
    cam.type, cam.ortho_scale, cam.clip_end = "ORTHO", 212, 3000
    co = bpy.data.objects.new("cam", cam)
    tilt = math.radians(14)
    co.location = (118, 144 - 600 * math.sin(tilt), 600 * math.cos(tilt))
    co.rotation_euler = (tilt, 0, 0)
    scene.collection.objects.link(co)
    scene.camera = co
    scene.render.engine = "CYCLES"
    scene.cycles.device, scene.cycles.samples, scene.cycles.use_denoising = "CPU", samples, True
    scene.view_settings.view_transform = "Standard"
    scene.render.resolution_x, scene.render.resolution_y = int(1800 * res), int(1420 * res)
    bpy.ops.wm.save_as_mainfile(filepath=str(out / "kazakh_keychains.blend"))
    scene.render.filepath = str(out / "preview.png")
    bpy.ops.render.render(write_still=True)


# ================================================================ сборка 3MF и проверка
def check(name: str, base, relief) -> str:
    for part, t in (("основа", base), ("рельеф", relief)):
        assert t.is_watertight and t.is_winding_consistent and t.volume > 0, f"{name}: {part} не замкнута"
    assert len(base.split()) == 1, f"{name}: основа из нескольких кусков"
    assert abs(base.bounds[0][2]) < 1e-3 and abs(base.bounds[1][2] - BASE_H) < 1e-3, f"{name}: высота основы"
    assert abs(relief.bounds[0][2] - BASE_H) < 1e-3 and abs(relief.bounds[1][2] - TOP) < 1e-3, f"{name}: высота рельефа"
    # рельеф нигде не свисает за край основы
    import manifold3d as mf
    import numpy as np

    def cs(t, z):
        m = mf.Manifold(mf.Mesh(np.asarray(t.vertices, np.float32), np.asarray(t.faces, np.uint32)))
        return m.slice(z)
    over = (cs(relief, BASE_H + 0.5) - cs(base, BASE_H - 0.5)).area()
    assert over < 0.05, f"{name}: рельеф свисает, {over:.2f} мм²"
    w, h = base.extents[:2]
    r = cs(relief, BASE_H + 0.5)
    thin = (r - r.offset(-0.2, mf.JoinType.Round).offset(0.21, mf.JoinType.Round)).area() / r.area()   # тоньше сопла 0,4
    return f"{TITLES[name]}: {w:.1f} × {h:.1f} × {TOP:.1f} мм, тоньше 0,4 мм — {thin:.1%} рельефа"


def main() -> None:
    import trimesh
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from sulzer_pump import write_3mf
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    out = Path(args[0] if args else "dist/keychains").resolve()
    out.mkdir(parents=True, exist_ok=True)
    extra = ["--draft"] if "--draft" in sys.argv else []
    r = subprocess.run([os.environ.get("BLENDER", "blender"), "-b", "--python-exit-code", "1", "-P", __file__, "--", str(out), *extra],
                       capture_output=True, text=True)
    if r.returncode:
        raise SystemExit("Blender не справился:\n" + (r.stdout + r.stderr)[-3000:])
    assemblies, spec_objs = [], []
    for name, title in TITLES.items():
        b, t = (trimesh.load(out / "stl" / f"{name}_{s}.stl") for s in ("1_osnova", "2_relief"))
        print(check(name, b, t))
        c = b.bounds.mean(axis=0)
        for m in (b, t):
            m.apply_translation([-c[0], -c[1], 0])
        x, y = LAYOUT[name]
        assemblies.append((title, [("Основа — цвет 1", b), ("Рельеф — цвет 2", t)], (x, y)))
        spec_objs.append({"name": title, "plate": 1, "offset": (x - 128, y - 128), "height": TOP,
                          "parts": [{"name": "Основа — цвет 1", "filament": 1}, {"name": "Рельеф — цвет 2", "filament": 2}]})
    generic = out / "kazakh_keychains.3mf"
    write_3mf(generic, assemblies, "Казахские брелоки")
    if os.environ.get("BAMBU_CLI"):
        from bambu_project import build
        spec = {"colors": [BLUE, GOLD], "plate_names": {"1": "Брелоки"}, "objects": spec_objs}
        rep = build(generic, out / "kazakh_keychains_A1.3mf", spec, os.environ["BAMBU_CLI"].split(),
                    "Bambu Lab A1 0.4 nozzle", "0.20mm Standard @BBL A1", "Bambu PLA Basic @BBL A1")
        (out / "slice_report.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1))
        for p in rep:
            print(f"A1: {p['time_s'] // 3600} ч {p['time_s'] % 3600 // 60} мин, {p['weight_g']} г,", p["filaments"])


if __name__ == "__main__":
    if "bpy" in sys.modules:
        a = sys.argv[sys.argv.index("--") + 1:]
        draft = "--draft" in a
        blender_main(Path(a[0]), 12 if draft else 96, 0.8 if draft else 1.0)
    else:
        main()
