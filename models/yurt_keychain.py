"""Брелок «Казахская юрта»: две детали из PLA двух цветов, собирается без клея.

  * ядро (цветное) — пол с витым кантом, двустворчатая дверь, три объёмных панно (орнаменты слева и справа,
    солнце с беркутом сзади), покрывало-түндік с птицами на четырёх углах и шанырак — он же ушко для кольца;
  * войлок (светлый) — стены с решёткой-кереге, скаты крыши с верёвками, кайма вокруг проёмов.

Войлок надевается на ядро сверху. Всё цветное на стенах выходит через прорези, открытые снизу, а түндік —
вертикальная призма, поэтому рельеф не мешает сборке. Держат четыре защёлки у пола; кольцо, продетое
под шанырак, не даёт войлоку сойти, а нагрузка идёт только через ядро.
Обе детали печатаются стоя, без поддержек: все нависания не положе 45°, мостов нет. Рельеф поэтому сделан косыми
брусками (relief), проёмы — стрельчатые, верёвки — каплевидные в сечении, канавки на дне — с двускатным сводом.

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
R_REL = 18.7            # верх рельефа панно
Z_FLOOR = 2.0           # толщина пола
R_FLOOR = 19.3
Z_EAVE = 15.0           # карниз
Z_COLLAR = 25.2         # верх войлока у шанырака
R_NECK = 7.9            # шейка шанырака
Z_RIM = 26.5            # верх обода
Z_TOP = 35.0            # верх дуг
BAR_W, BAR_P, BAR_T = 1.25, 2.3, 2.2    # прутья шанырака: ширина, шаг, толщина в вершине
SADDLE = 1.7            # глубина сёдел обода под заводное кольцо
SINK = 0.35             # поле түндіка чуть ниже войлока
LIFT = 0.65             # птицы выше войлока
R_COLLAR = 9.8          # верх войлока открыт до этого радиуса, внутри — ядро с верёвкой у шанырака
BEAD = 0.5              # выступ защёлки над ядром (натяг = BEAD - GAP)
Z_BEAD = 3.7
DOOR_W, DOOR_Z, DOOR_Y = 9.2, 13.7, 19.2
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


def relief(cs: CrossSection, r0: float, r1: float) -> Manifold:
    """Рельеф глубиной r0…r1: чем глубже, тем ниже сдвинут контур, поэтому нижние грани идут под 45° и опоры не нужны.
    Снаружи (на r1) рисунок ровно такой, как задан."""
    k = 1.08                                                # чуть круче 45°
    m = cs.extrude(r1 - r0)
    return m.transform(np.array([[1, 0, 0, 0], [0, 1, k, -k * (r1 - r0)], [0, 0, 1, r0]], float))


def on_wall(cs: CrossSection, r0: float, r1: float, ang: float) -> Manifold:
    return warp_cyl(cs.extrude(r1 - r0).translate((0, 0, r0)), R_OUT, ang)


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
def gable(w: float, top: float) -> CrossSection:
    """Стрельчатый проём полушириной w: плечо скругляется, вершина вытянута, но скат нигде не положе 46° —
    свод печатается без моста. Книзу проём только шире: ядро входит снизу."""
    x = np.linspace(0, w, 40)
    a, b = 0.16 * w, 0.09 * w                                # вытянутая вершина и скруглённое плечо
    ang = 46 + 20 * np.clip(1 - x / a, 0, 1) + 34 * np.clip((x - w + b) / b, 0, 1) ** 1.5
    t = np.tan(np.radians(ang))
    z = top - np.concatenate([[0], np.cumsum((t[1:] + t[:-1]) / 2 * np.diff(x))])
    h = list(zip(x, z))
    return poly([(-w, 0), (w, 0)] + h[::-1] + [(-p, q) for p, q in h[1:]])


def bell() -> CrossSection:
    return gable(8.9, 14.1)


def fit(cs: CrossSection, room: CrossSection, y0: float, edge: float = 0.45) -> CrossSection:
    """Наибольший размер рисунка, при котором до края проёма остаётся edge мм; низ рисунка на высоте y0."""
    room = room.offset(-edge, JoinType.Miter) ^ poly([(-30, 1), (30, 1), (30, 30), (-30, 30)])
    k = 1.3
    while (cs.translate((0, -y0)).scale((k, k)).translate((0, y0)) - room).area() > 0.01:
        k -= 0.01
    return cs.translate((0, -y0)).scale((k, k)).translate((0, y0))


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
    bird = union2([w, w.mirror((1, 0)), tail, body, head]).translate((0, -2.25)).scale((0.84, 0.84)).translate((0, 2.25))
    return bird + union2([sun, *rays]).translate((0, -9.7)).scale((0.76, 0.76)).translate((0, 9.0))


def tunduk() -> tuple[CrossSection, CrossSection]:
    """Бирюзовое покрывало у шанырака (түндік) в плане: поле с четырьмя углами и птицы на углах, головой к шаныраку.
    Контур птицы протянут к центру, поэтому вырез в войлоке открыт до самого верха: над ним нет ни одной перемычки,
    и войлок печатается без поддержек."""
    rnd = JoinType.Round
    bird = on_roof(catalog("0181", 12.6, 8.9, 0.35, bold=0.2, line=0.6), 0)
    birds = union2([bird.rotate(a) for a in (0, 90, 180, 270)])

    def sweep(cs):
        return union2([cs.scale((k, k)) for k in np.geomspace(1, 0.5, 70)]).simplify(0.01)
    field = sweep(sweep(birds).offset(0.5, rnd).offset(-0.5, rnd)) + disc(0, 0, R_COLLAR, 160)
    return field, birds


# ================================================================ детали
def snap(extra: float, half_deg: float, grow_z: float) -> Manifold:
    """Валик защёлки (треугольный в сечении) у пола; extra — выступ над стеной ядра."""
    prof = [(R_CORE - 0.8, Z_BEAD - extra - grow_z), (R_CORE, Z_BEAD - extra - grow_z), (R_CORE + extra, Z_BEAD - grow_z),
            (R_CORE + extra, Z_BEAD + 0.15 + grow_z), (R_CORE, Z_BEAD + 0.15 + extra * 1.7 + grow_z),
            (R_CORE - 0.8, Z_BEAD + 0.15 + extra * 1.7 + grow_z)]
    s = poly(prof).revolve(160, 2 * half_deg)
    return Manifold.batch_boolean([s.rotate((0, 0, a - 90 - half_deg)) for a in CLIPS], OpType.Add)


def door() -> tuple[Manifold, CrossSection]:
    """Двустворчатая резная дверь (сықырлауық) со стрельчатым верхом — плоская, выступает вперёд. Тело и прорезь."""
    w = DOOR_W / 2

    def slab(cs, y0, y1):                       # контур (x, z) → плита по −Y от y0 до y1
        return cs.extrude(y1 - y0).rotate((90, 0, 0)).translate((0, -y0, 0))

    def carve(cs, y0, y1):                      # то же, с нижними гранями под 45°
        return relief(cs, y0, y1).rotate((90, 0, 0))
    up = poly([(-20, 0.5), (20, 0.5), (20, 30), (-20, 30)])
    frame = gable(w, DOOR_Z)
    z0, z1 = Z_FLOOR + 0.6, DOOR_Z - 1.33 * w - 0.05                                 # низ и верх створок
    hole = (frame.offset(-1.0, JoinType.Miter) ^ poly([(-20, z0), (20, z0), (20, 30), (-20, 30)]))
    back = DOOR_Y - 1.0
    body = slab(frame ^ up, 12, DOOR_Y) - (slab(hole, back, DOOR_Y + 1) ^ carve(hole, back, DOOR_Y))
    lw = w - 1.0
    # створки, над ними — притолока; рисунок делится пополам между створками
    leaf = poly([(0.2, z0 - 1), (lw, z0 - 1), (lw, z1), (0.2, z1)])
    seam = poly([(-0.2, 0), (0.2, 0), (0.2, z1), (-0.2, z1)])
    inner = slab(hole, 12, DOOR_Y)
    body += slab(both(leaf), 12, DOOR_Y - 0.65) ^ inner
    pic = catalog("0096", 2 * lw - 0.5, z1 - z0 - 0.5, z0 + 0.25, bold=0.0, line=0.4, gap=0.35) - seam
    body += carve(pic, DOOR_Y - 1.0, DOOR_Y - 0.1) ^ inner
    crown = fit(catalog("0181", 3.6, 3.0, z1 + 0.1, bold=0.12, line=0.45, gap=0.3), hole, z1 + 0.1, 0.2)
    body += carve(crown, DOOR_Y - 1.2, DOOR_Y - 0.1) ^ inner
    return body, gable(w + 0.25, DOOR_Z + 0.36)


def shanyrak() -> Manifold:
    """Шанырак: гладкий обод и круглый купол из гнутых прутьев-кульдиреуш, по три крест-накрест, со сквозными просветами.
    Заводное кольцо проходит под перекрестьем по диагонали и ложится в сёдла на ободе; нагрузку делят двенадцать ножек."""
    r_in, pit = 5.6, 24.3
    c = np.linspace(0, math.pi / 2, 40)
    round_ = [(R_NECK - 0.6 + 0.6 * math.cos(t), Z_RIM - 0.6 + 0.6 * math.sin(t)) for t in c[::4]]
    rim = ring_solid([(0, 20), (R_NECK, 20)] + round_ + [(r_in + 0.4, Z_RIM), (r_in, Z_RIM - 0.4), (r_in, pit), (0, pit)])
    # сёдла под кольцо
    dip = (CrossSection.batch_hull([disc(0, Z_RIM - SADDLE + 1.9, 1.9), disc(0, Z_RIM + 6, 4.5)]).extrude(20).translate((0, 0, -10)).rotate((90, 0, 0))
           ^ Manifold.cube((20, 40, 4)).translate((-10, -20, Z_RIM - 2.9)))
    rim -= dip.rotate((0, 0, 45)) + dip.rotate((0, 0, 135))
    # купол: снаружи круглый, изнутри под каждым прутом свой двускатный свод под 46° — без поддержек
    rx, ri, z0 = R_NECK - 0.1, R_NECK - 2.0, Z_RIM - 0.7
    dome_ = ring_solid([(0, 23), (rx, 23)] + [(rx * math.cos(t), z0 + (Z_TOP - z0) * math.sin(t)) for t in c])
    apex = Z_TOP - BAR_T
    prof = poly([(-20, 0), (20, 0), (20, 60), (-20, 60)]) - \
        poly([(-ri, -1), (ri, -1), (ri, apex - ri * 1.036), (0, apex), (-ri, apex - ri * 1.036)])
    bars = Manifold.batch_boolean([prof.extrude(BAR_W).rotate((90, 0, 0)).translate((0, q * BAR_P + BAR_W / 2, 0)) for q in (-1, 0, 1)], OpType.Add)
    return rim + (dome_ ^ (bars + bars.rotate((0, 0, 90))))


def build() -> tuple[Manifold, Manifold]:
    panels = [(270, catalog("0114", 14.6, 10.6, 2.2, bold=0.0)), (180, panel_eagle()), (90, catalog("0095", 12.8, 9.2, 2.2))]
    slot = bell()
    panels = [(ang, fit(pic, slot.offset(-GAP, JoinType.Miter), 2.2)) for ang, pic in panels]
    door_body, door_slot = door()
    field, birds = tunduk()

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
    inside = slot.offset(-GAP - 0.05, JoinType.Miter) ^ poly([(-30, 1), (30, 1), (30, 30), (-30, 30)])
    for ang, pic in panels:
        core += on_wall(inside, R_CORE - 1, R_BG, ang)
        core += warp_cyl(relief(pic ^ inside, R_BG - 0.3, R_REL), R_OUT, ang)
    core += door_body
    # түндік: вертикальные призмы, срезанные по куполу; птицы выше поля, у шанырака — верёвка
    body = field.offset(-GAP, JoinType.Round)
    top = (body.extrude(30) ^ dome_solid(-SINK)) + ((birds ^ body).extrude(30) ^ dome_solid(LIFT))
    core += top ^ ring_solid([(0, 8), (R_CORE, 8), (R_CORE, 40), (0, 40)])
    core += rope(8.95, Z_COLLAR - 0.25, 0.6, 22)
    core += shanyrak() + snap(BEAD, 7.0, 0.0)
    # орнамент на дне
    mark = catalog("0026", 22.0, 22.0, -11.0, line=0.6, gap=0.8)
    # первый слой 0,2 мм, дальше по 0,12: на каждом слое канавка сужается на толщину слоя с каждой стороны — свод 45°, без моста
    core -= mark.extrude(1.32).translate((0, 0, -1.0))
    for i in range(1, 22):
        c = mark.offset(-0.115 * i, JoinType.Round).simplify(0.01)
        if c.area() < 0.05:
            break
        core -= c.extrude(0.14).translate((0, 0, 0.3 + 0.12 * (i - 1)))

    # ---------------------------------------------------- войлок
    d = dome()
    shell = ring_solid([(R_IN, Z_FLOOR), (R_OUT, Z_FLOOR), (R_OUT, Z_EAVE - 0.7)] + d +
                       [(9.0, Z_COLLAR), (9.0, 14.6 + R_IN - 9.0), (R_IN, 14.6)])
    shell += rope(R_OUT + 0.05, 14.15, 0.62, 44)                                                # верёвка под карнизом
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
            u, v = (i * px / 2), 5.75 + j * px * 0.56
            c = rhomb(0, v, px / 2 - bar * 0.707, (px / 2 - bar * 0.707) * 1.15)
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
        shell += on_wall(slot.offset(0.95, JoinType.Miter) ^ poly([(-30, Z_FLOOR), (30, Z_FLOOR), (30, 13.9), (-30, 13.9)]), R_OUT - 0.8, R_OUT + 0.35, ang)
        shell -= on_wall(slot, R_IN - 2, R_OUT + 4, ang)
    shell += slab_front(door_slot.offset(0.95, JoinType.Miter) ^ poly([(-30, Z_FLOOR), (30, Z_FLOOR), (30, 14.4), (-30, 14.4)]))
    shell -= door_slot.extrude(14).rotate((90, 0, 0)).translate((0, -10, 0))
    shell -= field.extrude(40).translate((0, 0, 14.0))
    shell -= snap(BEAD + 0.12, 8.5, 0.12)
    shell -= ring_solid([(R_IN - 1, 1), (R_IN + 0.9, 1), (R_IN + 0.45, Z_FLOOR), (R_IN, Z_FLOOR + 0.55), (R_IN - 1, Z_FLOOR + 0.55)])
    return tidy(core), tidy(shell)


def slab_front(cs: CrossSection) -> Manifold:
    """Войлочная кайма вокруг двери: повторяет стену, выступает на 0,35 мм."""
    return on_wall(cs, R_OUT - 0.8, R_OUT + 0.35, 0)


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
