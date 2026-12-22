"""Брелок «Казахская юрта»: две детали из PLA двух цветов, собирается без клея.

  * ядро (цветное) — пол с витым кантом, двустворчатая дверь, три объёмных панно (қошқар мүйіз слева
    и справа, солнце с беркутом сзади), орнаменты крыши и шанырак; дуги шанырака — ушко для кольца;
  * войлок (светлый) — стены с решёткой-кереге, купол с верёвками, кошма над дверью.

Войлок надевается на ядро сверху. Всё цветное на стенах выходит через прорези, открытые снизу,
а орнаменты крыши — вертикальные призмы, поэтому рельеф не мешает сборке. Держат четыре защёлки
у пола; кольцо, продетое под дуги шанырака, не даёт войлоку сойти, а нагрузка идёт только через ядро.
Обе детали печатаются стоя, без поддержек.

    python3 models/yurt_keychain.py            # dist/yurt_*.stl + проверки
"""
from __future__ import annotations

import argparse
import math
import os
import sys
from pathlib import Path

import fast_simplification
import numpy as np
import trimesh
from manifold3d import CrossSection, FillRule, JoinType, Manifold, Mesh, OpType, set_circular_segments

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
set_circular_segments(160)

# ---------------------------------------------------------------- размеры, мм
R_OUT = 18.0            # стена войлока снаружи
R_IN = 16.4             # стена войлока изнутри
GAP = 0.2               # зазор на сторону между деталями
R_CORE = R_IN - GAP
R_BG = 17.4             # фон цветных панно (чуть глубже войлока)
R_REL = 18.7            # верх рельефа панно
Z_FLOOR = 2.0           # толщина пола
R_FLOOR = 19.3
Z_EAVE = 15.0           # карниз
Z_COLLAR = 25.2         # верх войлока у шанырака
R_NECK = 7.6            # шейка шанырака
Z_RIM = 26.2            # верх обода
Z_TOP = 32.6            # верх дуг
LIFT = 0.65             # насколько орнамент крыши выше войлока
BEAD = 0.5              # выступ защёлки над ядром (натяг = BEAD - GAP)
Z_BEAD = 3.7
DOOR_W, DOOR_Z, DOOR_Y = 9.2, 11.4, 19.2
CLIPS = (40, 135, 225, 320)                     # углы защёлок (в простенках), 0 — дверь


# ================================================================ 2D
def poly(pts) -> CrossSection:
    pts = np.asarray(pts, float)
    cs = CrossSection([pts], FillRule.NonZero)
    return cs if cs.area() > 0 else CrossSection([pts[::-1]], FillRule.NonZero)


def union2(items) -> CrossSection:
    return CrossSection.batch_boolean(list(items), OpType.Add)


def disc(x, y, r, n=40) -> CrossSection:
    a = np.linspace(0, 2 * math.pi, n, endpoint=False)
    return poly(np.stack([x + r * np.cos(a), y + r * np.sin(a)], 1))


def stroke(pts, w0: float, w1: float | None = None) -> CrossSection:
    """Линия со скруглёнными концами; ширина плавно меняется от w0 к w1."""
    pts = np.asarray(pts, float)
    ws = np.linspace(w0, w0 if w1 is None else w1, len(pts))
    out = []
    for a, b, wa, wb in zip(pts[:-1], pts[1:], ws[:-1], ws[1:]):
        out.append(CrossSection.batch_hull([disc(*a, wa / 2, 16), disc(*b, wb / 2, 16)]))
    return union2(out)


def bez(*p, n=16) -> np.ndarray:
    t = np.linspace(0, 1, n)[:, None]
    p = [np.asarray(q, float) for q in p]
    while len(p) > 1:
        p = [(1 - t) * a + t * b for a, b in zip(p[:-1], p[1:])]
    return p[0]


def horn(x0, y0, cx, cy, r, turns, w0, w1, r_end=0.4, ball=0.0) -> CrossSection:
    """Рог: из точки ствола вверх, через верх завитка наружу, вниз и внутрь (правая половина)."""
    a = math.pi - np.linspace(0, 2 * math.pi * turns, 46)
    rr = np.linspace(r, r * r_end, 46)
    sp = np.stack([cx + rr * np.cos(a), cy + rr * np.sin(a)], 1)
    lead = bez((x0, y0), (x0 + 0.15, cy - r * 0.5), (cx - r, cy - r * 0.9), (cx - r, cy))
    s = stroke(np.concatenate([lead, sp[1:]]), w0, w1)
    return s + disc(*sp[-1], ball) if ball else s


def both(cs: CrossSection) -> CrossSection:
    return cs + cs.mirror((1, 0))


def rhomb(x, y, a, b) -> CrossSection:
    return poly([(x - a, y), (x, y - b), (x + a, y), (x, y + b)])


# ================================================================ 3D
def ring_solid(profile, seg=160) -> Manifold:
    """Тело вращения вокруг Z по профилю (r, z)."""
    return poly(profile).revolve(seg)


def warp_cyl(m: Manifold, r: float, ang: float) -> Manifold:
    """(x, y, z) → на цилиндр: x — по дуге радиуса r, y — высота, z — вдоль радиуса; ang — поворот от двери."""
    a0 = math.radians(ang)

    def f(v):
        th = v[:, 0] / r + a0
        return np.stack([v[:, 2] * np.sin(th), -v[:, 2] * np.cos(th), v[:, 1]], 1)
    return m.refine_to_length(1.0).warp_batch(f)


def on_wall(cs: CrossSection, r0: float, r1: float, ang: float, draft: float = 0.0, steps: int = 4) -> Manifold:
    """Рельеф на стене от радиуса r0 до r1; draft — на сколько контур сужается к верху (фаска без нависаний)."""
    if draft <= 0:
        return warp_cyl(cs.extrude(r1 - r0).translate((0, 0, r0)), R_OUT, ang)
    out = []
    h0 = (r1 - r0) * 0.45
    for i in range(steps):
        c = cs.offset(-draft * i / (steps - 1), JoinType.Round)
        if not c.is_empty():
            out.append(warp_cyl(c.extrude(h0 + (r1 - r0 - h0) * (i + 1) / steps).translate((0, 0, r0)), R_OUT, ang))
    return Manifold.batch_boolean(out, OpType.Add)


def rope(r: float, z: float, t: float, n: int) -> Manifold:
    """Витая верёвка-кольцо: радиус кольца r, толщина t, n витков."""
    nu, nv = n * 8, 14
    u = np.arange(nu) * 2 * math.pi / nu
    v = np.arange(nv) * 2 * math.pi / nv
    U, V = np.meshgrid(u, v, indexing="ij")
    rr = t * (1 + 0.16 * np.cos(n * U + 2 * V))
    p = np.stack([(r + rr * np.cos(V)) * np.cos(U), (r + rr * np.cos(V)) * np.sin(U), z + rr * np.sin(V)], -1).reshape(-1, 3)
    i, j = np.meshgrid(np.arange(nu), np.arange(nv), indexing="ij")
    k = lambda a, b: ((a % nu) * nv + b % nv).ravel()  # noqa: E731
    f = np.concatenate([np.stack([k(i, j), k(i + 1, j), k(i + 1, j + 1)], 1),
                        np.stack([k(i, j), k(i + 1, j + 1), k(i, j + 1)], 1)])
    m = Manifold(Mesh(p.astype(np.float32), f.astype(np.uint32)))
    assert m.volume() > 0
    return m


def dome(extra: float = 0.0) -> list[tuple[float, float]]:
    """Наружный профиль купола: выпуклый, от карниза к шаныраку."""
    c = bez((R_OUT + 0.7, Z_EAVE), (16.4, 19.6), (12.6, 22.6), (9.0, Z_COLLAR - 0.6), n=40)
    d = np.gradient(c, axis=0)
    nrm = np.stack([-d[:, 1], d[:, 0]], 1)
    nrm /= np.linalg.norm(nrm, axis=1)[:, None]
    nrm *= np.sign(nrm[:, 1:2])
    return [tuple(q) for q in c + nrm * extra]


def dome_solid(extra: float) -> Manifold:
    p = dome(extra)
    return ring_solid([(0, 5)] + [(p[0][0], 5)] + p + [(0, p[-1][1])])


def on_roof(cs: CrossSection, ang: float) -> CrossSection:
    """(u, v) → план крыши: u — по дуге, v — вверх по скату от карниза. Возвращает контур в плане."""
    a0 = math.radians(ang)

    def f(p):
        r = 16.3 - 0.74 * p[1]
        th = p[0] / r + a0
        return (r * math.sin(th), -r * math.cos(th))
    dense = []
    for c in cs.to_polygons():
        q = np.vstack([c, c[:1]])
        for a, b in zip(q[:-1], q[1:]):
            n = max(1, int(np.linalg.norm(b - a) / 0.4))
            dense.append([a + (b - a) * i / n for i in range(n)])
        dense.append(None)
    polys, cur = [], []
    for d in dense:
        if d is None:
            polys.append(np.array([f(p) for p in cur]))
            cur = []
        else:
            cur += d
    return CrossSection(polys, FillRule.Positive) if CrossSection(polys, FillRule.Positive).area() > 0 \
        else CrossSection([p[::-1] for p in polys], FillRule.Positive)


# ================================================================ рисунки
def bell() -> CrossSection:
    """Контур прорези под панно: книзу только шире — ядро входит снизу."""
    h = [(8.9, 0), (8.9, 5.9), (8.3, 7.4), (6.1, 9.2), (5.4, 10.6), (0, 14.0)]
    return poly(h + [(-x, y) for x, y in h[::-1]][1:]).offset(-0.6, JoinType.Round).offset(0.6, JoinType.Round)


def panel_horns() -> CrossSection:
    """Қошқар мүйіз в два яруса: «дерево» из бараньих рогов."""
    lo = horn(0.2, 2.6, 5.15, 5.25, 2.25, 1.02, 1.25, 0.95, 0.38, 0.75)
    hi = horn(0.2, 6.6, 2.75, 9.15, 1.6, 0.86, 1.15, 0.9, 0.5, 0.62)
    stem = stroke([(0, 2.4), (0, 11.0)], 1.3, 1.1)
    return union2([both(lo), both(hi), stem, rhomb(0, 11.9, 1.05, 1.35), both(rhomb(1.75, 3.35, 0.8, 0.9))])


def panel_eagle() -> CrossSection:
    """Солнце с лучами над парящим беркутом."""
    sun = disc(0, 9.7, 1.55)
    rays = []
    for k in range(12):
        a = 2 * math.pi * (k + 0.5) / 12
        c, s = math.cos(a), math.sin(a)
        p = lambda r, w: (r * c - w * s, 9.7 + r * s + w * c)  # noqa: E731
        if -0.99 < s:
            rays.append(poly([p(2.05, -0.36), p(3.15, -0.42), p(3.6, 0), p(3.15, 0.42), p(2.05, 0.36)]))
    wing = [(0.3, 5.3), (2.2, 5.9), (4.4, 6.9), (6.4, 7.6), (8.0, 7.5), (7.0, 6.7), (8.1, 6.1), (6.7, 5.6), (7.5, 4.8),
            (5.8, 4.7), (6.3, 3.8), (4.5, 4.0), (4.6, 3.1), (3.0, 3.7), (1.6, 3.9), (0.3, 3.4)]
    tail = poly([(-0.6, 4.2), (-1.7, 2.35), (-0.7, 2.7), (0, 2.25), (0.7, 2.7), (1.7, 2.35), (0.6, 4.2)])
    body = CrossSection.batch_hull([disc(0, 5.2, 0.95), disc(0, 3.9, 0.7)])
    head = CrossSection.batch_hull([disc(0.25, 6.15, 0.7), poly([(0.6, 6.4), (1.55, 5.95), (0.7, 5.7)])])
    w = poly(wing)
    return union2([sun, *rays, w, w.mirror((1, 0)), tail, body, head])


def roof_ornament() -> CrossSection:
    """Крупный қошқар мүйіз на скате. Завитки раскрыты к карнизу: войлок входит в них снизу и печатается с опорой."""
    big = horn(0.1, 1.2, 4.25, 3.7, 2.65, 0.70, 1.7, 1.35, 0.80)
    stem = stroke([(0, 0.9), (0, 5.8)], 1.9, 1.4)
    foot = poly([(-1.7, 0.35), (1.7, 0.35), (0.5, 2.6), (-0.5, 2.6)])
    return union2([both(big), stem, foot, rhomb(0, 7.0, 1.3, 1.6)])


# ================================================================ детали
def snap(extra: float, half_deg: float, grow_z: float) -> Manifold:
    """Валик защёлки (треугольный в сечении) у пола; extra — выступ над стеной ядра."""
    prof = [(R_CORE - 0.8, Z_BEAD - extra - grow_z), (R_CORE, Z_BEAD - extra - grow_z), (R_CORE + extra, Z_BEAD - grow_z),
            (R_CORE + extra, Z_BEAD + 0.15 + grow_z), (R_CORE, Z_BEAD + 0.15 + extra * 1.7 + grow_z),
            (R_CORE - 0.8, Z_BEAD + 0.15 + extra * 1.7 + grow_z)]
    s = poly(prof).revolve(160, 2 * half_deg)
    return Manifold.batch_boolean([s.rotate((0, 0, a - 90 - half_deg)) for a in CLIPS], OpType.Add)


def door() -> tuple[Manifold, CrossSection]:
    """Двустворчатая резная дверь (сықырлауық) — плоская, выступает вперёд. Возвращает тело и прорезь."""
    w = DOOR_W / 2

    def slab(cs, y0, y1):                       # контур (x, z) → плита по −Y от y0 до y1
        return cs.extrude(y1 - y0).rotate((90, 0, 0)).translate((0, -y0, 0))
    frame2 = poly([(-w, 0.5), (w, 0.5), (w, DOOR_Z), (-w, DOOR_Z)])
    hole = poly([(-w + 1.1, Z_FLOOR + 0.6), (w - 1.1, Z_FLOOR + 0.6), (w - 1.1, DOOR_Z - 1.1), (-w + 1.1, DOOR_Z - 1.1)])
    body = slab(frame2, 12, DOOR_Y - 1.0) + slab(frame2 - hole, 12, DOOR_Y)
    leaf_w = w - 1.1 - 0.25
    cx = 0.25 + leaf_w / 2
    z0, z1 = Z_FLOOR + 0.6, DOOR_Z - 1.1
    zc = (z0 + z1) / 2
    leaf = poly([(cx - leaf_w / 2, z0), (cx + leaf_w / 2 - 0.35, z0), (cx + leaf_w / 2 - 0.35, z1 - 0.35), (cx - leaf_w / 2, z1 - 0.35)])
    carve = rhomb(cx - 0.17, zc, 1.0, 2.1) - rhomb(cx - 0.17, zc, 0.42, 1.0)
    tri = poly([(cx - 1.0, z0 + 0.5), (cx + 0.66, z0 + 0.5), (cx - 0.17, z0 + 1.5)]) + \
        poly([(cx - 1.0, z1 - 0.85), (cx + 0.66, z1 - 0.85), (cx - 0.17, z1 - 1.85)])
    body += slab(both(leaf), 12, DOOR_Y - 0.65) + slab(both(carve + tri), 12, DOOR_Y - 0.1)
    slot = poly([(-w - 0.25, 0), (w + 0.25, 0), (w + 0.25, DOOR_Z + 0.4), (-w - 0.25, DOOR_Z + 0.4)])
    return body, slot


def shanyrak() -> Manifold:
    """Обод и крест из дуг-кульдиреуш (по три прута); под дугами проходит кольцо брелока."""
    rim = ring_solid([(0, 20), (R_NECK, 20), (R_NECK, Z_RIM - 0.4), (R_NECK - 0.4, Z_RIM), (R_NECK - 1.7, Z_RIM),
                      (R_NECK - 2.5, Z_RIM - 0.9), (0, Z_RIM - 0.9)])
    a = np.linspace(0, math.pi, 60)
    zb = Z_RIM - 1.0
    def arc(rx, top):
        return poly(np.concatenate([np.stack([rx * np.cos(a), zb + (top - zb) * np.sin(a) ** 0.8], 1), [(-rx, zb - 1), (rx, zb - 1)]]))
    # просвет стрельчатый: свод печатается без поддержек
    inner = poly([(5.0, zb - 2), (5.0, zb + 1.4), (4.3, zb + 2.6), (0, zb + 5.3), (-4.3, zb + 2.6), (-5.0, zb + 1.4), (-5.0, zb - 2)])
    bars = (arc(R_NECK - 0.15, Z_TOP) - inner)
    groove = arc(R_NECK - 0.15, Z_TOP) - arc(R_NECK - 0.8, Z_TOP - 0.65)
    band = bars.extrude(4.2).translate((0, 0, -2.1))
    for s in (-0.8, 0.8):
        band -= groove.extrude(0.6).translate((0, 0, s - 0.3))
    band = band.rotate((90, 0, 0))
    # пересечение дуг: канавки одной дуги не режут другую
    m = rim + band + band.rotate((0, 0, 90))
    notch = [Manifold.cube((0.7, 1.4, 3)).translate((-0.35, R_NECK - 0.45, Z_COLLAR + 0.1)).rotate((0, 0, i * 15 + 7.5)) for i in range(24)]
    return (m ^ ring_solid([(0, 0), (R_NECK, 0), (R_NECK, 50), (0, 50)])) - Manifold.batch_boolean(notch, OpType.Add)


def build() -> tuple[Manifold, Manifold]:
    panels = [(90, panel_horns()), (180, panel_eagle()), (270, panel_horns())]
    slot = bell()
    door_body, door_slot = door()
    roof_o = [on_roof(roof_ornament(), a) for a in (0, 90, 180, 270)]
    roof_all = union2(roof_o)
    # узкие просветы орнамента войлок не заполняет (вышла бы плёнка) — там фон ядра чуть ниже кошмы
    roof_bg = roof_all.offset(0.7, JoinType.Round).offset(-0.7, JoinType.Round) + roof_all

    # ---------------------------------------------------- ядро
    zc = 14.6 - 0.4                                            # запас под нависающий свод войлока: где стена переходит в конус 45°
    core = ring_solid([(0, 0.5), (R_CORE, 0.5), (R_CORE, zc), (R_NECK, zc + R_CORE - R_NECK), (0, zc + R_CORE - R_NECK)])
    # пол с витым кантом
    n, seg = 44, 44 * 10
    a = np.arange(seg) * 2 * math.pi / seg
    edge = poly(np.stack([(R_FLOOR + 0.3 * np.cos(n * a)) * np.cos(a), (R_FLOOR + 0.3 * np.cos(n * a)) * np.sin(a)], 1))
    twist = edge.extrude(Z_FLOOR, 8, 360 / n * 0.8)
    lim = ring_solid([(0, 0), (R_FLOOR - 0.3, 0), (R_FLOOR + 0.35, 0.65), (R_FLOOR + 0.35, 1.5), (R_FLOOR - 0.15, Z_FLOOR), (0, Z_FLOOR)])
    core += twist ^ lim
    step = poly([(-DOOR_W / 2 - 0.6, 0), (DOOR_W / 2 + 0.6, 0), (DOOR_W / 2 + 0.6, Z_FLOOR), (-DOOR_W / 2 - 0.6, Z_FLOOR)])
    core += (step.extrude(5.9).rotate((90, 0, 0)).translate((0, -14.6, 0)))                     # порог
    # панно
    inside = slot.offset(-GAP - 0.05, JoinType.Round) ^ poly([(-30, 1), (30, 1), (30, 30), (-30, 30)])
    for ang, pic in panels:
        core += on_wall(inside, R_CORE - 1, R_BG, ang)
        core += on_wall(pic ^ inside, R_CORE - 1, R_REL, ang, draft=0.22)
    core += door_body
    # орнаменты крыши: вертикальные призмы, срезанные по куполу
    prisms = (roof_all.extrude(30).translate((0, 0, 8)) ^ dome_solid(LIFT)) + \
        (roof_bg.extrude(30).translate((0, 0, 8)) ^ dome_solid(-0.5))
    core += prisms ^ ring_solid([(0, 0), (R_CORE, 0), (R_CORE, 40), (0, 40)])
    core += shanyrak() + snap(BEAD, 7.0, 0.0)
    # тамга-шанырак на дне
    ring = disc(0, 0, 11, 90) - disc(0, 0, 9.6, 90)
    bars = union2([poly([(-10.3, y - 0.55), (10.3, y - 0.55), (10.3, y + 0.55), (-10.3, y + 0.55)]) for y in (-2.6, 0, 2.6)])
    mark = ring + (bars + bars.rotate(90) ^ disc(0, 0, 10.3, 90))
    core -= mark.extrude(1.6).translate((0, 0, -1.0))

    # ---------------------------------------------------- войлок
    d = dome()
    shell = ring_solid([(R_IN, Z_FLOOR), (R_OUT, Z_FLOOR), (R_OUT, Z_EAVE - 0.7)] + d +
                       [(9.0, Z_COLLAR), (8.6, Z_COLLAR + 0.4), (R_NECK + GAP + 0.3, Z_COLLAR + 0.4), (R_NECK + GAP, Z_COLLAR + 0.1),
                        (R_NECK + GAP, 14.6 + R_IN - R_NECK - GAP), (R_IN, 14.6)])
    shell += rope(R_OUT + 0.05, 14.15, 0.62, 44)                                                # верёвка под карнизом
    shell += rope(9.0, Z_COLLAR - 0.15, 0.62, 22)                                               # верёвка у шанырака
    # верёвки, прижимающие кошму: по две на каждом углу крыши, сходятся к шаныраку
    straps = []
    for q in (45, 135, 225, 315):
        for s in (-1, 1):
            line = [(r, math.radians(q + s * (3.0 + (r - 9.5) * 0.85) - 90)) for r in np.linspace(8.6, 17.0, 12)]
            straps.append(stroke([(r * math.cos(t), r * math.sin(t)) for r, t in line], 1.1))
    shell += (union2(straps).extrude(30).translate((0, 0, Z_EAVE + 0.1)) ^ (dome_solid(0.55) - dome_solid(-1.0)))
    # шнур по низу крыши, к нему привязаны верёвки
    hem = disc(0, 0, 17.6, 160) - disc(0, 0, 16.6, 160)
    shell += hem.extrude(30).translate((0, 0, Z_EAVE + 0.1)) ^ (dome_solid(0.55) - dome_solid(-1.0))
    # решётка-кереге в простенках
    openings = {0: door_slot.offset(1.5, JoinType.Round), 90: slot.offset(1.5, JoinType.Round)}
    p, bar = 3.3, 0.95                                                                         # шаг и ширина планок
    cells = []
    circ = 2 * math.pi * R_OUT
    nx = round(circ / p)
    px = circ / nx
    for i in range(nx * 2):
        for j in range(12):
            if (i + j) % 2:
                continue
            u, v = (i * px / 2), 5.75 + j * px / 2
            c = rhomb(0, v, px / 2 - bar * 0.707, px / 2 - bar * 0.707)
            if v + px / 2 > 13.5:
                continue
            free = True
            for ang, op in ((0, openings[0]), (90, openings[90]), (180, openings[90]), (270, openings[90])):
                du = (u - math.radians(ang) * R_OUT + circ / 2) % circ - circ / 2
                if not (c.translate((du, 0)) ^ op).is_empty():
                    free = False
            if free:
                cells.append(warp_cyl(c.extrude(6).translate((0, 0, R_IN - 2)), R_OUT, math.degrees(u / R_OUT)))
    shell -= Manifold.batch_boolean(cells, OpType.Add)
    # прорези под панно, дверь, орнаменты крыши
    for ang in (90, 180, 270):
        shell += on_wall(slot.offset(0.95, JoinType.Round) ^ poly([(-30, Z_FLOOR), (30, Z_FLOOR), (30, 13.9), (-30, 13.9)]), R_OUT - 0.8, R_OUT + 0.35, ang, draft=0.25)
        shell -= on_wall(slot, R_IN - 2, R_OUT + 4, ang)
    shell += door_roll()
    shell -= door_slot.extrude(14).rotate((90, 0, 0)).translate((0, -10, 0))
    shell -= roof_bg.offset(GAP, JoinType.Round).extrude(40).translate((0, 0, 2)) - \
        ring_solid([(0, 0), (40, 0), (40, 14.0), (0, 14.0)])
    shell -= snap(BEAD + 0.12, 8.5, 0.12)
    shell -= ring_solid([(R_IN - 1, 1), (R_IN + 0.9, 1), (R_IN + 0.45, Z_FLOOR), (R_IN, Z_FLOOR + 0.55), (R_IN - 1, Z_FLOOR + 0.55)])
    return tidy(core), tidy(shell)


def door_roll() -> Manifold:
    """Скатанная кошма над дверью (киіз есік) с двумя завязками; низ скошен под 45°."""
    z, y, r = DOOR_Z + 1.75, 18.3, 1.35
    a = np.radians(np.arange(-45, 226, 9))
    prof = [(r * math.cos(t), r * math.sin(t)) for t in a] + [(0, -r * 1.414)]
    big = [(1.22 * p, 1.22 * q) for p, q in prof]
    roll = poly(prof).extrude(11.4).translate((0, 0, -5.7))
    for s in (-3.2, 3.2):
        roll += poly(big).extrude(1.0).translate((0, 0, s - 0.5))
    roll -= Manifold.cube((8, 4, 20), True).translate((0, DOOR_Z + 0.4 - z - 2, 0))              # плоский низ — мост над дверью
    # сечение (x, y) → (−Y, Z), длина → X
    m = roll.transform(np.array([[0, 0, 1, 0], [-1, 0, 0, -y], [0, 1, 0, z]], float))
    return m if m.volume() > 0 else Manifold()


def tidy(m: Manifold) -> Manifold:
    m = m.as_original().simplify(0.012)
    parts = [p for p in m.decompose() if p.volume() > 0.05]
    return Manifold.batch_boolean(parts, OpType.Add) if len(parts) > 1 else parts[0]


def to_trimesh(m: Manifold) -> trimesh.Trimesh:
    """Сетка для STL. Вершины, совпавшие в точке касания двух поверхностей, чуть разводятся внутрь тела —
    иначе после записи в STL они сольются и сетка перестанет быть замкнутой."""
    k = m.to_mesh()
    v = np.array(k.vert_properties, float)[:, :3]
    f = np.asarray(k.tri_verts)
    for _ in range(6):
        t = trimesh.Trimesh(v, f, process=False)
        _, inv, cnt = np.unique(np.round(v, 4), axis=0, return_inverse=True, return_counts=True)
        dup = cnt[inv.ravel()] > 1
        if not dup.any():
            break
        v[dup] -= t.vertex_normals[dup] * 0.004 + np.random.default_rng(1).normal(0, 0.0005, (dup.sum(), 3))
    t = trimesh.Trimesh(v, f, process=True)
    # булевы операции оставляют треугольники-иголки; отклонение формы при этой чистке меньше 0,01 мм
    v2, f2 = fast_simplification.simplify(t.vertices.astype(np.float32), t.faces.astype(np.int32), target_reduction=0.3, agg=3)
    q = trimesh.Trimesh(v2, f2)
    return q if q.is_watertight and len(q.split(only_watertight=False)) == 1 else t


# ================================================================ проверки
def check(core: Manifold, shell: Manifold) -> None:
    for name, m in (("ядро", core), ("войлок", shell)):
        t, bb = to_trimesh(m), m.bounding_box()
        print(f"{name}: тел {len(m.decompose())}, замкнута {t.is_watertight}, {m.volume() / 1000:.2f} см³, {len(t.faces)} гр., "
              f"{bb[3] - bb[0]:.1f}×{bb[4] - bb[1]:.1f}×{bb[5] - bb[2]:.1f} мм")
        assert t.is_watertight and len(m.decompose()) == 1
    print(f"пересечение в сборе: {(core ^ shell).volume():.4f} мм³")
    free = core - snap(BEAD + 0.02, 7.5, 0.05)
    worst = max((free ^ shell.translate((0, 0, dz))).volume() for dz in np.arange(0, 26, 0.5))
    print(f"путь сборки без защёлок: наибольшее пересечение {worst:.4f} мм³")
    on = max((core ^ shell.translate((0, 0, dz))).volume() for dz in np.arange(0, 6, 0.25))
    print(f"защёлки на пути: {on:.2f} мм³, натяг {BEAD - GAP:.2f} мм")
    # заводное кольцо под дугами шанырака, по диагонали между ними; войлок оно не пропускает вверх
    for d_in, w in ((20, 2.0), (25, 2.4), (30, 2.8)):
        ring = poly([(d_in / 2 + w / 2 + w / 2 * math.cos(t), w / 2 * math.sin(t)) for t in np.linspace(0, 2 * math.pi, 24, endpoint=False)]).revolve(120)
        ring = ring.rotate((90, 0, 45))
        zs = [z for z in np.arange(Z_COLLAR - 1, Z_TOP - 2 - w, 0.1) if (ring.translate((0, 0, z + d_in / 2 + w)) ^ (core + shell)).volume() < 1e-3]
        print(f"кольцо Ø{d_in} мм, пруток {w} мм: " + (f"проходит, ход вверх-вниз {zs[-1] - zs[0]:.1f} мм" if zs else "НЕ проходит"))
    print(f"мин. зазор деталей: {(core - snap(BEAD + 0.3, 9, 0.3) - ring_solid([(0, -1), (40, -1), (40, 2.3), (0, 2.3)])).min_gap(shell, 1.0):.3f} мм")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out", nargs="?", default=str(ROOT / "dist"))
    out = Path(ap.parse_args().out)
    out.mkdir(parents=True, exist_ok=True)
    core, shell = build()
    to_trimesh(core).export(out / "yurt_core.stl")
    to_trimesh(shell).export(out / "yurt_felt.stl")
    check(core, shell)
    if os.environ.get("BAMBU_CLI"):
        bambu(out, to_trimesh(core), to_trimesh(shell))


def bambu(out: Path, core: trimesh.Trimesh, felt: trimesh.Trimesh) -> None:
    """Проект Bambu Studio на двух пластинах — по одному цвету на пластину, AMS не нужен. Нарезка — проверка."""
    from bambu_project import build as build_project
    from sulzer_pump import write_3mf
    felt = felt.copy()
    felt.apply_translation((0, 0, -felt.bounds[0][2]))
    parts = [("Юрта — ядро", "Ядро — бирюзовый", core, "#0086B3"), ("Юрта — войлок", "Войлок — молочный", felt, "#F3EFE3")]
    generic = out / "yurt_parts.3mf"
    write_3mf(generic, [(o, [(p, t)], (60.0 * i, 0.0)) for i, (o, p, t, _) in enumerate(parts)], "Yurt")
    spec = {"colors": [c for *_, c in parts], "bed": (256, 256), "bed_type": "Textured PEI Plate",
            "plate_names": {"1": "Ядро", "2": "Войлок"},
            "process_overrides": {"wall_loops": "4", "sparse_infill_density": "25%", "seam_position": "back"},
            "objects": [{"name": o, "plate": i + 1, "height": float(np.ptp(t.bounds[:, 2])), "parts": [{"name": p, "filament": i + 1}]}
                        for i, (o, p, t, _) in enumerate(parts)]}
    rep = build_project(generic, out / "yurt_bambu_A1.3mf", spec, os.environ["BAMBU_CLI"].split(), "Bambu Lab A1 0.4 nozzle",
                        "0.12mm Fine @BBL A1", "Bambu PLA Basic @BBL A1", sliced_dst=out / "yurt_bambu_A1.gcode.3mf")
    for p in rep:
        print(f"пластина {p['plate']}: {p['time_s'] // 60} мин, {p['weight_g']} г, высота {p['max_z']} мм")


if __name__ == "__main__":
    main()
