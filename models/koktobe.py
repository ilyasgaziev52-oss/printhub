"""Статуэтка «Көктөбе» — телебашня в Алматы, 238 мм, PLA (FDM), пара к Байтереку на таком же основании. Три детали без клея:
основание со зданием станции, башня с двумя площадками, антенна. Обе защёлки снимаются с тем же усилием, что и надеваются.

Отметки площадок — с проектного чертежа башни (371,5 м), вид — по фото. По ширине башня утолщена примерно в 2 раза: в точном
масштабе ствол вышел бы 7,5 мм. Площадки увеличены вместе с ним. Все детали печатаются стоя, без поддержек, сопло 0,4.

    python3 models/koktobe.py [папка]     # с BAMBU_CLI ещё и проекты Bambu A2L
"""
from __future__ import annotations

import argparse
import math
import os
from pathlib import Path

import baiterek as B
import numpy as np
from manifold3d import CrossSection, Manifold, OpType
from yurt_keychain import ROOT, catalog, poly, ring_solid, stroke, union2

P0 = B.STEP1 + B.DROP                                        # верх барабана; высоты башни ниже отсчитаны от него
TOP = B.TOP + B.DROP - P0
M = TOP / 371.5                                              # мм на метр высоты
FOOT, LOW, HIGH = 9.8, 7.5, 5.6                              # радиусы ствола: низ, до первой площадки, до второй
DECK, POD = 15.4, 11.2                                        # радиусы площадок (по углам двенадцатигранника)
SEAT = 12.0                                                  # крыша здания, на неё садится башня
Z1, Z2 = 84.5, 123.5                                         # где начинаются чаши площадок
PLUG, FACE, GAP, OVER, SLOPE = 22.0, 8.6, 0.2, 0.25, 0.364   # хвостовик: длина, до грани, зазор, натяг, скат 20°
PIN, PIN_L = 3.7, 14.0                                       # штырь антенны


def twelve(profile) -> Manifold:
    """Двенадцатигранник вращения, гранью вперёд. Радиусы — по углам."""
    return ring_solid(profile, 12).rotate((0, 0, 15))


def around(m: Manifold, n: int, shift: float = 0.0) -> Manifold:
    return Manifold.batch_boolean([m.rotate((0, 0, 360 / n * (i + shift))) for i in range(n)], OpType.Add)


def on_face(cs: CrossSection, apothem: float, deep: float) -> Manifold:
    """Вырез на передней грани глубиной deep; верх выреза скошен под 45°, чтобы не нависал."""
    m = cs.extrude(deep + 1).transform(np.array([[1, 0, 0, 0], [0, 0, 1, -apothem - 1], [0, 1, 0, 0]], float))
    if m.volume() < 0:
        raise ValueError
    # сдвиг вниз по мере углубления
    return m ^ m.transform(np.array([[1, 0, 0, 0], [0, 1, 0, 0], [0, -1, 1, -apothem]], float))


def crosses(r: float, z: float, h: float, k: int = 2) -> Manifold:
    """Пояс из иксов, как на площадках башни: k на грань."""
    ap, side = r * math.cos(math.pi / 12), 2 * r * math.sin(math.pi / 12)
    w = (side - 0.5) / k
    holes = []
    for x in (np.arange(k) - (k - 1) / 2) * w:
        a, b = w / 2 - 0.4, h / 2
        pane = poly([(x - a, z), (x + a, z), (x + a, z + h), (x - a, z + h)])
        bars = [stroke([(x - a, z), (x + a, z + h)], 0.7), stroke([(x - a, z + h), (x + a, z)], 0.7), B.disc(x, z + b, 0.75)]
        holes.append(pane - union2(bars))
    return around(on_face(union2(holes), ap, 0.8), 12)


def shaft(r: float, z0: float, z1: float) -> Manifold:
    """Гранёный ствол: 12 рёбер, между ними стыки панелей."""
    m = twelve([(0, z0), (r, z0), (r, z1), (0, z1)])
    rib = Manifold.cube((0.95, 1.4, z1 - z0), False).translate((-0.475, -r - 0.4, z0))
    seams = [ring_solid([(r - 0.45, z), (r + 1, z - 1.45), (r + 1, z + 1.45)], 96) for z in np.arange(z0 + 6.5, z1 - 2, 6.5)]
    if seams:
        m -= Manifold.batch_boolean(seams, OpType.Add) ^ ring_solid([(0, z0), (r + 0.1, z0), (r + 0.1, z1), (0, z1)], 96)
    return m + around(rib, 12, 0.5)


def balcony(r: float, z: float, out: float = 1.9) -> Manifold:
    """Кольцевой балкон с перилами: снизу 45°."""
    m = ring_solid([(0, z - out), (r - 0.3, z - out - 0.3), (r + out, z), (r + out, z + 0.5), (r + out - 0.35, z + 0.85), (r + out, z + 1.2), (r + out, z + 1.6), (r + out - 0.9, z + 1.6),
                       (r + out - 0.9, z + 0.5), (0, z + 0.5)], 96)
    return m


# ================================================================ башня
def tower() -> Manifold:
    zb = 39.07 * M                                           # до этой отметки ствол шире
    out = [twelve([(0, SEAT), (FOOT + 0.35, SEAT), (FOOT, SEAT + 3), (FOOT, zb), (LOW, zb + 0.01), (0, zb + 0.01)]),
           around(Manifold.cube((0.95, 1.4, zb - SEAT)).translate((-0.475, -FOOT - 0.4, SEAT)), 12, 0.5),
           balcony(FOOT - 0.4, zb, 1.5), balcony(LOW, 45.5 * M + 1.5, 1.6), shaft(LOW, zb, Z1 + 1), balcony(LOW, 126.62 * M), balcony(LOW, 155 * M, 1.6),
           shaft(HIGH, Z1 + 10, Z2 + 1), balcony(HIGH, 209 * M, 1.7), balcony(HIGH, 219.5 * M, 1.7)]
    # первая площадка: чаша, пояс иксов, ресторан под крышей
    r, z = DECK, Z1 + DECK - LOW
    x1 = z + 1.9
    out.append(twelve([(0, Z1), (LOW, Z1), (r - 0.5, z - 0.5), (r - 0.2, x1), (r - 0.2, x1 + 3.5), (r + 0.3, x1 + 4.0), (r + 0.3, x1 + 5.0), (r - 0.8, x1 + 5.1), (r - 0.8, x1 + 7.0),
                       (r + 0.1, x1 + 7.9), (r + 0.1, x1 + 8.4), (HIGH + 1.5, x1 + 10.2), (0, x1 + 10.2)]))
    glass = Manifold.cube((2.0, 2, 1.7), True).translate((-0.0, -r * math.cos(math.pi / 12) + 0.8 - 0.5 + 0.0, x1 + 6.0))
    cut = [crosses(r - 0.2, x1, 3.5), around(glass.translate((-1.75, 0, 0)) + glass.translate((1.75, 0, 0)), 12)]
    # вторая площадка: два пояса иксов
    r, z = POD, Z2 + POD - HIGH
    x2, x3 = z + 1.7, z + 1.7 + 3.0 + 2.9
    out.append(twelve([(0, Z2), (HIGH, Z2), (r - 0.4, z - 0.4), (r - 0.2, x2), (r - 0.2, x2 + 3.0), (r + 0.2, x2 + 3.4), (r + 0.2, x3 - 0.4), (r - 0.2, x3), (r - 0.2, x3 + 3.0),
                       (r + 0.3, x3 + 3.5), (r + 0.3, ROOF - 0.8), (r - 0.5, ROOF - 0.8), (r - 0.5, ROOF - 1.4), (PIN + 2.6, ROOF - 1.4), (PIN + 2.0, ROOF), (0, ROOF)]))
    cut += [crosses(r - 0.2, x2, 3.0, 1), crosses(r - 0.2, x3, 3.0, 1)]
    # окна в стволе под первой площадкой и у низа
    ap = LOW * math.cos(math.pi / 12)
    for q in (122.0, 53.0):
        cut.append(around(on_face(poly([(-0.75, q * M - 3.4), (0.75, q * M - 3.4), (0.75, q * M - 1.0), (-0.75, q * M - 1.0)]), ap, 0.9), 12))
    m = Manifold.batch_boolean(out, OpType.Add) - Manifold.batch_boolean(cut, OpType.Add)
    # гнездо антенны
    c = PIN + 0.2
    hole = ring_solid([(0, ROOF - PIN_L - 0.6), (c, ROOF - PIN_L - 0.6), (c, CLICK2 - 1.35), (c + 0.3, CLICK2 - 0.35), (c + 0.3, CLICK2 + 0.05), (c, CLICK2 + 0.95), (c, ROOF - 0.7), (c + 0.75, ROOF + 0.05), (0, ROOF + 0.05)], 72)
    return m - hole + plug()


ROOF = Z2 + POD - HIGH + 1.7 + 3.0 + 2.9 + 3.0 + 2.6         # крыша верхней площадки
CLICK, CLICK2 = SEAT - 20.0, ROOF - PIN_L + 1.9              # высоты защёлок


def oct_(a: float, z0: float, z1: float) -> Manifold:
    return Manifold.cylinder(z1 - z0, a / math.cos(math.pi / 8), a / math.cos(math.pi / 8), 8).rotate((0, 0, 22.5)).translate((0, 0, z0))


def barrel(a: float, h: float, z: float) -> Manifold:
    d = h / SLOPE
    return Manifold.batch_hull([oct_(a, z - 0.2 - d, z - 0.19 - d), oct_(a + h, z - 0.2, z + 0.2), oct_(a, z + 0.19 + d, z + 0.2 + d)])


def plug() -> Manifold:
    """Хвостовик, как у Байтерека: восьмигранник с четырьмя язычками, квадратный стержень внутри."""
    z0 = SEAT - PLUG
    m = Manifold.batch_hull([oct_(FACE - 0.6, z0, z0 + 0.01), oct_(FACE, z0 + 0.6, SEAT - 1)])
    m += barrel(FACE, GAP + OVER, CLICK) ^ (Manifold.cube((40, 5.6, 8), True) + Manifold.cube((5.6, 40, 8), True)).translate((0, 0, CLICK))
    m += ring_solid([(0, SEAT - 2), (FOOT - 2.1, SEAT - 2), (FOOT - 0.1, SEAT), (0, SEAT)], 96)
    back = Manifold.cube((1.2, 40, PLUG - 3), True).translate((FACE - 1.9 - 0.6, 0, z0 - 1 + (PLUG - 3) / 2))
    return m - around(back, 4)


def socket() -> Manifold:
    m = oct_(FACE + GAP, SEAT - PLUG - 1, SEAT + 1) + barrel(FACE + GAP, 0.35, CLICK - 0.5)
    return m + ring_solid([(0, SEAT - 2.4), (FOOT - 0.03 - 2.4, SEAT - 2.4), (FOOT - 0.03, SEAT), (FOOT - 0.03, SEAT + 5), (0, SEAT + 5)], 96)


# ================================================================ антенна
def antenna() -> Manifold:
    steps = [(ROOF, 2.7), (ROOF + 16, 2.7), (ROOF + 16.6, 2.3), (ROOF + 31, 2.3), (ROOF + 31.5, 1.9), (ROOF + 46, 1.9), (ROOF + 46.4, 1.5), (TOP - 3.0, 1.5)]
    m = ring_solid([(0, ROOF), *[(r, z) for z, r in steps], (0.7, TOP - 1.8), (0.7, TOP), (0, TOP)], 48)
    m += ring_solid([(0, ROOF), (PIN + 0.65, ROOF), (PIN + 0.65, ROOF + 0.6), (2.7, ROOF + 2.4), (0, ROOF + 2.4)], 48)          # опорная юбка
    for z, r, o in ((ROOF + 15.0, 2.7, 1.8), (ROOF + 30.0, 2.3, 1.7), (ROOF + 45.0, 1.9, 1.6), (TOP - 5.2, 1.5, 1.7)):         # кольцевые площадки
        ring = ring_solid([(0, z - o), (r - 0.2, z - o - 0.2), (r + o, z), (r + o, z + 1.1), (r + 0.4, z + 1.1), (0, z + 1.1)], 48)
        m += ring
    for a, b, r in ((4.5, 12.0, 2.7), (18.5, 27.0, 2.3), (33.5, 42.0, 1.9)):               # панели излучателей: неглубокие пояски
        m -= Manifold.batch_boolean([ring_solid([(r - 0.35, ROOF + q), (r + 1, ROOF + q - 1.35), (r + 1, ROOF + q + 1.35)], 48) ^ ring_solid([(0, 0), (r + 0.05, 0), (r + 0.05, 400), (0, 400)], 48)
                                     for q in np.arange(a, b, 2.5)], OpType.Add)
    # разрезной штырь
    z0 = ROOF - PIN_L
    pin = ring_solid([(0, z0), (PIN - 0.5, z0), (PIN, z0 + 0.7), (PIN, CLICK2 - 1.2), (PIN + 0.35, CLICK2 - 0.2), (PIN + 0.35, CLICK2 + 0.2), (PIN, CLICK2 + 1.2), (PIN, ROOF - 0.7), (PIN + 0.65, ROOF), (0, ROOF + 0.01)], 72)
    return m + pin - Manifold.cube((2.6, 20, PIN_L - 2), True).translate((0, 0, z0 - 1 + (PIN_L - 2) / 2))


# ================================================================ основание
def house() -> Manifold:
    """Здание станции: два яруса с окнами, широкие крыши, лестница. z = 0 — верх барабана."""
    def block(a, c, z0, z1):
        return poly([(-a, -a + c), (-a + c, -a), (a - c, -a), (a, -a + c), (a, a - c), (a - c, a), (-a + c, a), (-a, a - c)]).extrude(z1 - z0).translate((0, 0, z0))

    def roof(a, c, z, over, t):
        lo, hi = block(a, c, z - over, z - over + 0.01), block(a + over, c + 0.4, z, z + 0.01)
        return Manifold.batch_hull([lo, hi]) + block(a + over, c + 0.4, z, z + t)
    a1, a2 = 21.0, 14.0
    m = block(a1, 4, -1, 6.2) + roof(a1, 4, 5.6, 1.6, 1.4) + block(a2, 3, 6, SEAT - 0.9) + roof(a2, 3, SEAT - 1.0, 1.3, 1.0)
    win = []
    for x in np.arange(-15, 15.1, 2.5):                      # окна: узкие ниши, верх скошен
        if abs(x) > 3.5:
            win.append(on_face(poly([(x - 0.65, 0.9), (x + 0.65, 0.9), (x + 0.65, 3.6), (x - 0.65, 3.6)]), a1, 0.8))
    for x in np.arange(-10, 10.1, 2.5):
        win.append(on_face(poly([(x - 0.65, 7.7), (x + 0.65, 7.7), (x + 0.65, 9.6), (x - 0.65, 9.6)]), a2, 0.8))
    side = [on_face(poly([(x - 0.65, 0.9), (x + 0.65, 0.9), (x + 0.65, 3.6), (x - 0.65, 3.6)]), a1, 0.8) for x in (-2.5, 0, 2.5)]
    m -= around(Manifold.batch_boolean(win, OpType.Add), 4) + Manifold.batch_boolean([q.rotate((0, 0, 90 * k)) for q in side for k in (1, 2, 3)], OpType.Add)
    # вход: портал и лестница
    m += Manifold.cube((8.4, 3.0, 5.6)).translate((-4.2, -a1 - 2.2, -1)) - on_face(poly([(-2.2, 1.4), (2.2, 1.4), (2.2, 2.2), (0, 4.0), (-2.2, 2.2)]), a1 + 2.2, 1.2)
    for i in range(4):
        m += Manifold.cube((10.4, 1.5 * (4 - i) + 0.5, 0.35 * (i + 1) + 1)).translate((-5.2, -a1 - 2.0 - 1.5 * (4 - i), -1))
    for k in (1, 2, 3):                                      # свободные края: Самұрық из каталога
        b = catalog("0181", 14.0, 8.6, 0, bold=0.2, line=0.9, gap=0.65).translate((0, -a1 - 12.6))
        m += b.extrude(1.75).translate((0, 0, -1)).rotate((0, 0, 90 * k))
    return m


def base() -> Manifold:
    m = B.drum(B.letters("КӨКТӨБЕ", 6.9, 5.0, 1.6, 2.2), B.letters("АЛМАТЫ", 6.9, 4.6, 1.6, 2.2)) + house().translate((0, 0, P0)) - socket().translate((0, 0, P0))
    return max((m - B.bottom("КӨКТӨБЕ")).decompose(), key=lambda c: c.volume())


def build() -> tuple[Manifold, Manifold, Manifold]:
    """Башня и антенна (z = 0 — верх барабана) и основание (z = 0 — дно)."""
    return B.tidy(tower(), 0.005), B.tidy(antenna(), 0.005), B.tidy(base(), 0.005)


def check_fits(t: Manifold, a: Manifold, b: Manifold) -> None:
    b = b.translate((0, 0, -P0))
    for n, m, f, ds in (("башня в основании", t, b, (0, 0.3, 1, 3, 10, 18, 20, 22, 24)), ("антенна в башне", a, t, (0, 0.3, 1, 3, 6, 9, 11, 12, 14, 16))):
        print(f"{n}, пересечение на пути, мм:", [(d, round((m.translate((0, 0, d)) ^ f).volume(), 2)) for d in ds])
    for n, m, f, z1, z0 in (("хвостовик башни", t, b, SEAT + 3, CLICK + 2.5), ("штырь антенны", a, t, ROOF + 1, CLICK2 + 2)):          # без буртиков ничего не должно задевать
        stiff = m.trim_by_plane((0, 0, -1), -z1).trim_by_plane((0, 0, 1), z0)
        print(f"{n} без буртика задевает, мм³:", round(max((stiff.translate((0, 0, d)) ^ f).volume() for d in (0.3, 1, 3, 6, 10)), 3))
    for d in (0.0, 0.1, -0.1):
        force = lambda n, k: n * (k + 0.3) / (1 - 0.3 * k)  # noqa: E731
        q = 3 * 2300 * 8.4 * (1.9 + d / 2) ** 3 / 12 * (OVER + d) / 16.0 ** 3
        h, el = PIN - 1.3 + d / 2, 10.5
        w = 3 * 2300 * 0.6 * 2 * PIN * h ** 3 / 12 * (0.15 + d) / el ** 3
        print(f"печать {d:+.1f} мм: башня {4 * force(q, SLOPE):.1f} Н, язычок {150 * 1.9 * (OVER + d) / 256:.2f} %; антенна {2 * force(w, 0.35):.1f} Н, штырь {150 * h * (0.15 + d) / el ** 2:.2f} %")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out", nargs="?", default=str(ROOT / "dist"))
    out = Path(ap.parse_args().out)
    out.mkdir(parents=True, exist_ok=True)
    low = (SEAT - PLUG, ROOF - PIN_L, 0.0)
    names = ("Башня", "Антенна", "Основание")
    meshes = [(n, B.remesh(m.translate((0, 0, -z)), q)) for n, m, z, q in zip(names, build(), low, (1.3, 0.9, 1.5))]
    flat = [B.solid(t) for _, t in meshes]                   # проверяется ровно то, что пойдёт в файл
    for (n, t), m, f, z in zip(meshes, flat, ("tower", "antenna", "base"), (0.1, 0.1, 1.2)):
        t.export(out / f"koktobe_{f}.stl")
        B.check(n, m, z)
    check_fits(*(m.translate((0, 0, z)) for m, z in zip(flat, low)))
    if os.environ.get("BAMBU_CLI"):
        for together in (False, True):
            B.bambu(out, meshes, together, "Koktobe", {"wall_loops": "4", "sparse_infill_density": "15%"})


if __name__ == "__main__":
    main()
