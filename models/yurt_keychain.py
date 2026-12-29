"""Брелок «Казахская юрта» из PLA двух цветов, собирается без клея. Войлок — одной деталью со вставками или из двух (split_felt) без вставок.

  * ядро (голубое) — пол с витым кантом, двустворчатая дверь, три объёмных панно (орнаменты слева и справа,
    солнце с беркутом сзади), птицы на скатах крыши и шанырак; дуги шанырака — ушко для кольца;
  * войлок (молочный) — стены с решёткой-кереге, купол с верёвками, кошма над дверью.

Цвета: молочный войлок, голубые солнце, беркут, орнаменты и шанырак.

Войлок надевается на ядро сверху. Всё голубое на стенах выходит через прорези, открытые снизу,
а орнаменты крыши — вертикальные призмы, поэтому рельеф не мешает сборке. Держат четыре защёлки
у пола; кольцо, продетое под дуги шанырака, не даёт войлоку сойти, а нагрузка идёт только через ядро.
Обе детали печатаются стоя, без поддержек, соплом 0,4 мм. Рельеф снизу скошен (relief), своды и канавки на дне
двускатные, верёвки каплевидные. Войлок между птицами и шаныраком стоит на скрытых ножках до самого стола
(roof_legs), в ядре под них карманы. Арки, рулон над дверью и купол держат съёмные вставки (felt_supports): стоят
отдельно, детали не касаются, после печати вынимаются. Поддержки в слайсере не включать.

Орнаменты взяты из каталога REVER (контуры — yurt_ornaments.json, ширина рисунка = 1): 0114 — левое панно,
0095 — правое, 0181 — птица на крыше, 0096 — дверь, 0026 — дно.

    python3 models/yurt_keychain.py            # dist/yurt_*.stl + проверки
"""
from __future__ import annotations

import argparse
import json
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
R_REL = 18.5            # верх рельефа панно
Z_FLOOR = 2.0           # толщина пола
R_FLOOR = 19.3
Z_EAVE = 15.0           # карниз
Z_COLLAR = 25.2         # верх войлока у шанырака
R_NECK = 7.6            # шейка шанырака
Z_RIM = 26.2            # верх обода
Z_TOP = 32.6            # верх дуг
PIT, SADDLE = 2.2, 1.6   # глубина чаши и сёдел под кольцо внутри шанырака
LIFT = 0.65             # насколько орнамент крыши выше войлока
BEAD = 0.5              # выступ защёлки над ядром (натяг = BEAD - GAP)
Z_BEAD = 3.7
DOOR_W, DOOR_Z, DOOR_Y = 9.2, 11.4, 19.2
ORNAMENTS = json.loads((Path(__file__).resolve().parent / "yurt_ornaments.json").read_text())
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


def both(cs: CrossSection) -> CrossSection:
    return cs + cs.mirror((1, 0))


def catalog(name: str, w: float, h: float, y0: float = 0.0, bold: float = 0.05, line: float = 0.42, gap: float = 0.4) -> CrossSection:
    """Орнамент каталога w × h мм, низ на y0. bold — прибавка толщины по контуру; острые кончики тоньше line скругляются,
    щели уже gap заливаются: сопло их не возьмёт."""
    cs = CrossSection([np.array(p) for p in ORNAMENTS[name]], FillRule.EvenOdd)
    b = cs.bounds()
    rnd = JoinType.Round
    cs = cs.scale((w - 2 * bold, (h - 2 * bold) / (b[3] - b[1]))).translate((0, y0 + bold)).offset(bold, rnd)
    return cs.offset(-line / 2, rnd).offset(line / 2 + gap / 2, rnd).offset(-gap / 2, rnd)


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


def relief(cs: CrossSection, r0: float, r1: float, hollow: bool = False) -> Manifold:
    """Рельеф глубиной r0…r1: чем глубже, тем ниже сдвинут контур, поэтому нижние грани идут под 45° и опоры не нужны.
    Снаружи (на r1) рисунок ровно такой, как задан. hollow — для ниши: скошен её потолок."""
    k = 0.72                                                # 36° от горизонта: слой свисает на 0,17 мм — треть линии, PLA держит
    # след контура при сдвиге вниз: снизу скос, сверху полка — кромка чёткая, без канавки позади
    m = cs.extrude(r1 - r0)
    return Manifold.batch_boolean([m.transform(np.array([[1, 0, 0, 0], [0, 1, q, -q * (r1 - r0)], [0, 0, 1, r0]], float))
                                   for q in ([k] if hollow else np.linspace(0, k, 4))], OpType.Add)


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
    nu, nv = n * 8, 16
    u = np.arange(nu) * 2 * math.pi / nu
    v = np.arange(nv) * 2 * math.pi / nv
    U, V = np.meshgrid(u, v, indexing="ij")
    low = np.abs((V - 1.5 * math.pi + math.pi) % (2 * math.pi) - math.pi)          # угол от нижней точки
    drop = np.where(low < math.pi / 4, 1 / np.cos(math.pi / 4 - np.minimum(low, math.pi / 4)), 1)      # капля: книзу острая, 45°
    twist = np.clip((low - 0.9) / 0.7, 0, 1)                                       # витки только на видимой части
    rr = t * drop * (1 + 0.16 * twist * np.cos(n * U + 2 * V))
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
    h = [(8.9, 0), (8.9, 5.6), (8.4, 6.7), (6.4, 8.35), (5.75, 9.5), (0, 14.15)]
    cs = poly(h + [(-x, y) for x, y in h[::-1]][1:])
    top = cs ^ poly([(-3, 11), (3, 11), (3, 20), (-3, 20)])                       # вершина острая: скруглённая легла бы мостом
    return cs.offset(-0.6, JoinType.Round).offset(0.6, JoinType.Round) + top


def panel_eagle() -> CrossSection:
    """Солнце с лучами над парящим беркутом."""
    sun = disc(0, 9.7, 1.55)
    rays = []
    for k in range(12):
        a = 2 * math.pi * (k + 0.5) / 12
        c, s = math.cos(a), math.sin(a)
        p = lambda r, w: (r * c - w * s, 9.7 + r * s + w * c)  # noqa: E731
        if -0.9 < s:                                        # нижние лучи слились бы с головой птицы
            rays.append(poly([p(2.05, -0.36), p(3.15, -0.42), p(3.6, 0), p(3.15, 0.42), p(2.05, 0.36)]))
    wing = [(0.3, 5.3), (2.2, 5.9), (4.4, 6.9), (6.4, 7.6), (8.0, 7.5), (7.0, 6.7), (8.1, 6.1), (6.7, 5.6), (7.5, 4.8),
            (5.8, 4.7), (6.3, 3.8), (4.5, 4.0), (4.6, 3.1), (3.0, 3.7), (1.6, 3.9), (0.3, 3.4)]
    tail = poly([(-0.6, 4.2), (-1.7, 2.35), (-0.7, 2.7), (0, 2.25), (0.7, 2.7), (1.7, 2.35), (0.6, 4.2)])
    body = CrossSection.batch_hull([disc(0, 5.2, 0.95), disc(0, 3.9, 0.7)])
    head = CrossSection.batch_hull([disc(0.25, 6.15, 0.7), poly([(0.6, 6.4), (1.55, 5.95), (0.7, 5.7)])])
    w = poly(wing)
    rnd = JoinType.Round
    # щели уже 0,45 мм закрыты: сопло 0,4 их не возьмёт
    return (union2([sun, *rays, w, w.mirror((1, 0)), tail, body, head])).offset(0.22, rnd).offset(-0.22, rnd)


def roof_ornament() -> CrossSection:
    """Птица головой к шаныраку. Просветы между крылом и хвостом раскрыты к карнизу: войлок входит в них снизу,
    с опорой."""
    return catalog("0181", 13.0, 8.9, 0.3, bold=0.2, line=0.6)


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
    def cut(cs, y0, y1, hollow=False):                        # то же, но нижние грани под 45°; спереди рисунок тот же
        return relief(cs, y0, y1, hollow).rotate((90, 0, 0))
    niche = slab(hole, DOOR_Y - 1.0, DOOR_Y + 1)
    body = slab(frame2, 12, DOOR_Y) - (niche ^ cut(hole, DOOR_Y - 1.0, DOOR_Y, True))
    leaf_w = w - 1.1 - 0.25
    cx = 0.25 + leaf_w / 2
    z0, z1 = Z_FLOOR + 0.6, DOOR_Z - 1.1
    zc = (z0 + z1) / 2
    leaf = poly([(cx - leaf_w / 2, z0), (cx + leaf_w / 2 - 0.35, z0), (cx + leaf_w / 2 - 0.35, z1 - 0.35), (cx - leaf_w / 2, z1 - 0.35)])
    # рисунок делится пополам между створками; один крупный ярус: линии и просветы не тоньше 0,5 мм — их возьмёт сопло 0,4
    carve = catalog("0096", 2 * leaf_w - 0.1, 5.0, zc - 2.6, bold=0.02, line=0.42, gap=0.42) - poly([(-0.25, 0), (0.25, 0), (0.25, 20), (-0.25, 20)])
    body += (cut(both(leaf), DOOR_Y - 1.2, DOOR_Y - 0.65) + cut(carve, DOOR_Y - 1.2, DOOR_Y - 0.1)) ^ slab(hole, 12, DOOR_Y)
    slot = poly([(-w - 0.25, 0), (w + 0.25, 0), (w + 0.25, DOOR_Z + 0.4), (-w - 0.25, DOOR_Z + 0.4)])
    return body, slot


def shanyrak() -> Manifold:
    """Обод и крест из дуг-кульдиреуш (по три прута); под дугами проходит кольцо брелока."""
    rim = ring_solid([(0, 20), (R_NECK, 20), (R_NECK, Z_RIM - 0.4), (R_NECK - 0.4, Z_RIM), (R_NECK - 1.7, Z_RIM),
                      (R_NECK - 2.5, Z_RIM - 0.9), (R_NECK - 2.5, Z_RIM - PIT), (0, Z_RIM - PIT)])
    # сёдла под кольцо по диагоналям, спрятаны под дугами
    dip = (CrossSection.batch_hull([disc(0, Z_RIM - SADDLE + 1.7, 1.7), disc(0, Z_RIM + 5, 3.6)]).extrude(20).translate((0, 0, -10)).rotate((90, 0, 0))
           ^ Manifold.cube((20, 40, 4)).translate((-10, -20, Z_RIM - 2.9)))
    rim -= dip.rotate((0, 0, 45)) + dip.rotate((0, 0, 135))
    a = np.linspace(0, math.pi, 60)
    zb = Z_RIM - 1.0
    def arc(rx, top):
        return poly(np.concatenate([np.stack([rx * np.cos(a), zb + (top - zb) * np.sin(a) ** 0.8], 1), [(-rx, zb - 1), (rx, zb - 1)]]))
    # просвет стрельчатый: свод печатается без поддержек
    inner = poly([(5.0, zb - 2), (5.0, zb + 0.75), (0, zb + 5.35), (-5.0, zb + 0.75), (-5.0, zb - 2)])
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
    panels = [(270, catalog("0114", 15.8, 11.2, 2.3, bold=0.0)), (180, panel_eagle()), (90, catalog("0095", 14.2, 9.9, 2.3))]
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
        core += warp_cyl(relief(pic ^ inside, R_BG - 0.3, R_REL), R_OUT, ang)
    core += door_body
    # орнаменты крыши: вертикальные призмы, срезанные по куполу
    prisms = (roof_all.extrude(30).translate((0, 0, 8)) ^ dome_solid(LIFT)) + \
        (roof_bg.extrude(30).translate((0, 0, 8)) ^ dome_solid(-0.5))
    core += prisms ^ ring_solid([(0, 0), (R_CORE, 0), (R_CORE, 40), (0, 40)])
    core += shanyrak() + snap(BEAD, 7.0, 0.0)
    # орнамент на дне
    mark = catalog("0026", 22.0, 22.0, -11.0, line=0.6, gap=0.8)
    core -= mark.extrude(1.32).translate((0, 0, -1.0))
    for i in range(1, 22):
        c = mark.offset(-0.115 * i, JoinType.Round).simplify(0.01)
        if c.area() < 0.05:
            break
        core -= c.extrude(0.14).translate((0, 0, 0.3 + 0.12 * (i - 1)))

    # карманы под ножки войлока
    legs = roof_legs(roof_bg.offset(GAP, JoinType.Round))
    core -= legs.offset(GAP, JoinType.Miter).extrude(40).translate((0, 0, Z_FLOOR))
    core -= legs.offset(GAP + 0.12, JoinType.Miter).extrude(12).translate((0, 0, Z_FLOOR))      # ниже, где не видно, — свободнее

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
    y0, zt = 16.9, DOOR_Z + 0.4
    wedge = poly([(y0, zt + 0.6), (19.55, zt + 0.6), (19.55, zt), (y0, zt - (19.55 - y0) * 1.05)])
    for x in (-DOOR_W / 2 - 0.25 - 1.0, DOOR_W / 2 + 0.25):
        shell += wedge.extrude(1.0).transform(np.array([[0, 0, 1, x], [-1, 0, 0, 0], [0, 1, 0, 0]], float))
    shell -= door_slot.extrude(14).rotate((90, 0, 0)).translate((0, -10, 0))
    shell -= roof_bg.offset(GAP, JoinType.Round).extrude(40).translate((0, 0, 2)) - \
        ring_solid([(0, 0), (40, 0), (40, 14.0), (0, 14.0)])
    # ножки: войлок между птицей и шаныраком опирается прямо на стол — поддержки там не нужны
    shell += legs.extrude(17.0).translate((0, 0, Z_FLOOR)) + (legs.extrude(40).translate((0, 0, Z_FLOOR)) ^ dome_solid(-1.0))
    shell -= snap(BEAD + 0.12, 8.5, 0.12)
    shell -= ring_solid([(R_IN - 1, 1), (R_IN + 0.9, 1), (R_IN + 0.45, Z_FLOOR), (R_IN, Z_FLOOR + 0.55), (R_IN - 1, Z_FLOOR + 0.55)])
    return tidy(core), tidy(shell)


def roof_legs(win: CrossSection) -> CrossSection:
    """План ножек: войлок, у которого с наружной стороны окно птицы, — его кромка иначе начиналась бы в воздухе."""
    rnd = JoinType.Round
    shade = union2([win.scale((k, k)) for k in np.geomspace(1, 0.4, 90)]) - win
    legs = (shade.offset(0.5, rnd) - win) - disc(0, 0, R_NECK + GAP, 160)
    legs = legs.offset(-0.3, rnd).offset(0.3, rnd).simplify(0.01) - win
    return CrossSection.batch_boolean([c for c in legs.decompose() if c.area() > 8], OpType.Add)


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


Z_CUT = 14.9               # разъём войлока под самым карнизом: шов не виден


def split_felt(shell: Manifold) -> tuple[Manifold, Manifold]:
    """Войлок из двух деталей без вставок: стены печатаются вверх ногами (арки и дверь не нависают), купол стоит на плоском дне.
    Ядро то же самое. Стены держат защёлки у пола, купол — рёбрышки на внутренних ножках: они входят в карманы ядра с натягом 0,08 мм."""
    walls = shell.trim_by_plane((0, 0, -1), -Z_CUT)
    walls = max((walls - Manifold.cylinder(40, 15.9, 15.9, 120)).decompose(), key=lambda q: q.volume())       # без ножек купола
    z, y, r = DOOR_Z + 1.75, 18.3, 1.35                      # рулон над дверью: сверху скат 45°, чтобы встал на стол перевёрнутым
    top = Manifold()
    for q, x0, x1 in ((r, -5.7, 5.7), (1.22 * r, -3.7, -2.7), (1.22 * r, 2.7, 3.7)):
        roof = poly([(-0.707 * q, 0.707 * q), (0, 0), (0.707 * q, 0.707 * q), (0, 1.414 * q)]).extrude(x1 - x0).translate((0, 0, x0))
        top += roof.transform(np.array([[0, 0, 1, 0], [-1, 0, 0, -y], [0, 1, 0, z]], float)) if roof.volume() > 0 else Manifold()
    walls += top.trim_by_plane((0, 0, -1), -Z_CUT)
    dome_ = shell.trim_by_plane((0, 0, 1), Z_CUT)
    plan = (dome_.slice(Z_CUT + 0.05) ^ disc(0, 0, 15.6, 120)).decompose()
    ribs = []
    for leg in plan:                                         # по два рёбрышка на ножку, с боков
        if leg.area() < 3:
            continue
        c = max(leg.to_polygons(), key=len)
        a = np.arctan2(c[:, 1], c[:, 0])
        mid = math.atan2(c[:, 1].mean(), c[:, 0].mean())
        off = (a - mid + math.pi) % (2 * math.pi) - math.pi
        rad = np.hypot(c[:, 0], c[:, 1])
        for k in (np.argmax(off * rad), np.argmin(off * rad)):
            q = c[k] + (c.mean(0) - c[k]) / np.linalg.norm(c.mean(0) - c[k]) * 0.27
            ribs.append(ring_solid([(0, 0), (0.35, 0), (0.55, 0.5), (0.55, 4.0), (0.2, 4.6), (0, 4.6)], 24).translate((q[0], q[1], Z_CUT)))
    dome_ += Manifold.batch_boolean(ribs, OpType.Add) ^ dome_solid(-1.0)
    return tidy(walls), tidy(dome_)


def felt_supports(shell: Manifold) -> Manifold:
    """Съёмные вставки под войлок: тонкие гармошки, стоят на столе отдельно и нигде не касаются детали.
    Две пустые прослойки по 0,12 мм под потолком и 0,35 мм по бокам — после печати вынимаются пальцами."""
    def fold(pts, w=0.85):
        return stroke(np.asarray(pts, float), w)

    def polar(ang, th, rad):                                 # угол от двери в градусах, смещение по дуге, радиус
        t = math.radians(ang - 90) + th / R_OUT
        return rad * math.cos(t), rad * math.sin(t)
    plans, area = [], []
    arch = bell().offset(-0.3, JoinType.Miter).translate((0, -0.1))
    for ang in (90, 180, 270):                               # арки панно
        area.append(on_wall(arch, 14.5, 19.5, ang))
        plans.append(fold([polar(ang, u, 15.9 if i % 2 else 18.15) for i, u in enumerate(np.arange(-8.2, 8.3, 1.64))]))
    plans.append(fold([(u, -16.0 if i % 2 else -19.45) for i, u in enumerate(np.arange(-4.2, 4.3, 1.4))]))      # дверь и рулон
    area.append(Manifold.cube((9.0, 5.0, 30)).translate((-4.5, -20.0, 0)) ^ Manifold.cube((60, 60, DOOR_Z + 0.3), True).translate((0, 0, (DOOR_Z + 0.3) / 2)))
    for ang in (45, 135, 225, 315):                          # под куполом, между ножками
        area.append(ring_solid([(0, 0), (15.95, 0), (15.95, 15.0), (7.6, 23.4), (0, 23.4)]))
        a = math.radians(ang)
        c = [(q, (min(2.6, 0.24 * q) if i % 2 else -min(2.6, 0.24 * q))) for i, q in enumerate(np.arange(8.6, 15.9, 1.4))]
        plans.append(fold([(q * math.cos(a) - t * math.sin(a), q * math.sin(a) + t * math.cos(a)) for q, t in c]))
    keep = [shell.translate((0, 0, -d)) for d in (0.0, 0.08, 0.16, 0.24)]
    for i in range(8):
        a = i * math.pi / 4
        keep += [shell.translate((0.35 * math.cos(a), 0.35 * math.sin(a), -d)) for d in (0.0, 0.12)]
    block = Manifold.batch_boolean(keep, OpType.Add)
    out = []
    for cs, room in zip(plans, area):
        body = (cs.extrude(30).translate((0, 0, Z_FLOOR)) ^ room) - block
        out += [q for q in body.decompose() if q.bounding_box()[2] < Z_FLOOR + 0.01 and q.volume() > 2]
    return Manifold.batch_boolean(out, OpType.Add)


def tidy(m: Manifold, tol: float = 0.012) -> Manifold:
    m = m.as_original().simplify(tol)
    parts = [p for p in m.decompose() if p.volume() > 0.05]
    return Manifold.batch_boolean(parts, OpType.Add) if len(parts) > 1 else parts[0]


def to_trimesh(m: Manifold, reduce: bool = True) -> trimesh.Trimesh:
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
    if not reduce:
        return t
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
    props = felt_supports(shell)
    print(f"съёмных вставок {len(props.decompose())}, пересечение с войлоком {(props ^ shell).volume():.3f} мм³")
    loose = trimesh.util.concatenate([to_trimesh(q) for q in props.decompose()])
    trimesh.util.concatenate([to_trimesh(shell), loose]).export(out / "yurt_felt_with_supports.stl")
    walls, top = split_felt(shell)
    flat = [to_trimesh(walls.rotate((180, 0, 0)).translate((0, 0, Z_CUT))), to_trimesh(top.translate((0, 0, -Z_CUT)))]        # как лежат на столе
    for f, t in zip(("walls", "dome"), flat):
        assert t.is_watertight
        t.export(out / f"yurt_{f}.stl")
    print(f"верх из двух деталей: стены задевают ядро {(walls ^ core).volume():.3f} мм³, купол держится рёбрышками {(top ^ core).volume():.2f} мм³")
    if os.environ.get("BAMBU_CLI"):
        bambu(out, to_trimesh(core), to_trimesh(shell), loose)
        bambu_batch(out, "Низ", [("Низ", to_trimesh(core), None)], "#00AFCA")
        bambu_batch(out, "Верх", [("Стены", flat[0], None), ("Купол", flat[1], None)], "#F3EFE3", step=52.0)


def bambu(out: Path, core: trimesh.Trimesh, felt: trimesh.Trimesh, loose: trimesh.Trimesh) -> None:
    """Проект Bambu Studio на двух пластинах — по одному цвету на пластину, AMS не нужен. Нарезка — проверка."""
    from bambu_project import build as build_project
    from sulzer_pump import write_3mf
    # поворот на 45°: шов («сзади») ложится на решётку, а не на панно
    turn = trimesh.transformations.rotation_matrix(math.pi / 4, (0, 0, 1))
    core, felt, loose = core.copy(), felt.copy(), loose.copy()
    loose.apply_transform(turn)
    core.apply_transform(turn)
    felt.apply_transform(turn)
    drop = (0, 0, -felt.bounds[0][2])
    felt.apply_translation(drop)
    loose.apply_translation(drop)
    parts = [("Юрта — ядро", "Ядро — голубой", core, "#00AFCA"), ("Юрта — войлок", "Войлок — молочный", felt, "#F3EFE3")]
    generic = out / "yurt_parts.3mf"
    write_3mf(generic, [(o, [(p, t)] + ([("Съёмные вставки", loose)] if i else []), (60.0 * i, 0.0)) for i, (o, p, t, _) in enumerate(parts)], "Yurt")
    spec = {"colors": [c for *_, c in parts], "bed": (256, 256), "bed_type": "Textured PEI Plate",
            "plate_names": {"1": "Ядро", "2": "Войлок"},
            "process_overrides": {"wall_loops": "4", "sparse_infill_density": "25%", "seam_position": "back",
                                  "wall_generator": "arachne", "outer_wall_speed": "80"},
            "objects": [{"name": o, "plate": i + 1, "height": float(np.ptp(t.bounds[:, 2])), "parts": [{"name": p, "filament": i + 1}] + ([{"name": "Съёмные вставки", "filament": 2}] if i else [])}
                        for i, (o, p, t, _) in enumerate(parts)]}
    rep = build_project(generic, out / "yurt_bambu_A1.3mf", spec, os.environ["BAMBU_CLI"].split(), "Bambu Lab A1 0.4 nozzle",
                        "0.12mm Fine @BBL A1", "Bambu PLA Basic @BBL A1", sliced_dst=out / "yurt_bambu_A1.gcode.3mf")
    for p in rep:
        print(f"пластина {p['plate']}: {p['time_s'] // 60} мин, {p['weight_g']} г, высота {p['max_z']} мм")


def bambu_batch(out: Path, name: str, kinds, color: str, n: int = 10, step: float = 58.0) -> None:
    """Проект Bambu A2L: по n штук каждой детали из kinds — [(название, сетка, вставки или None)] — на одном столе, один цвет."""
    from bambu_project import build as build_project
    from sulzer_pump import write_3mf
    kit = []
    for kind, part, loose in kinds:
        turn = trimesh.transformations.rotation_matrix(math.pi / 4, (0, 0, 1))
        turn[2, 3] = -part.bounds[0][2]
        bodies = [(kind, part.copy())] + ([("Съёмные вставки", loose.copy())] if loose is not None else [])
        for _, t in bodies:
            t.apply_transform(turn)
        kit += [(f"{kind} {i + 1}", bodies) for i in range(n)]
    cols = 4 if len(kit) <= 12 else 5
    rows = [min(cols, len(kit) - k) for k in range(0, len(kit), cols)]
    spots = [((c - (m - 1) / 2) * step, ((len(rows) - 1) / 2 - r) * step) for r, m in enumerate(rows) for c in range(m)]
    write_3mf(out / f"{name}_g.3mf", [(o, b, (60.0 * i, 0.0)) for i, (o, b) in enumerate(kit)], "Yurt")
    spec = {"colors": [color], "bed": (330, 320), "bed_type": "Textured PEI Plate", "plate_names": {"1": f"{name}, {n} шт."},
            "process_overrides": {"wall_loops": "4", "sparse_infill_density": "25%", "seam_position": "back", "wall_generator": "arachne",
                                  "outer_wall_speed": "80", "enable_support": "0"},
            "objects": [{"name": o, "plate": 1, "offset": q, "height": float(np.ptp(b[0][1].bounds[:, 2])), "parts": [{"name": k, "filament": 1} for k, _ in b]}
                        for (o, b), q in zip(kit, spots)]}
    for p in build_project(out / f"{name}_g.3mf", out / f"{name}_{n}_A2L.3mf", spec, os.environ["BAMBU_CLI"].split(), "Bambu Lab A2L 0.4 nozzle",
                           "0.12mm High Quality @BBL A2L", "Bambu PLA Basic @BBL A2L 0.4 nozzle", sliced_dst=out / f"{name}_{n}_A2L.gcode.3mf"):
        print(f"{name}, {n} шт.: {p['time_s'] // 60} мин, {p['weight_g']} г, высота {p['max_z']} мм")


if __name__ == "__main__":
    main()
