"""Статуэтка «Көктөбе» — телебашня в Алматы, 238 мм, PLA (FDM), пара к Байтереку. Три детали без клея:
гора со зданием станции и лесом, башня с двумя площадками, антенна. Обе защёлки снимаются с тем же усилием, что и надеваются.

Отметки площадок — с проектного чертежа башни (371,5 м), вид — по фото. По ширине башня на 20 % толще точного
масштаба: иначе ствол 7,5 мм легко ломался бы. Все детали печатаются стоя, без поддержек, сопло 0,4.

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
from yurt_keychain import ROOT, poly, ring_solid, stroke, union2

P0 = 24.0                                                    # вершина горы; высоты башни ниже отсчитаны от неё
TOP = B.TOP + B.DROP - P0
M = TOP / 371.5                                              # мм на метр высоты
W = M / 2 * 1.2                                              # мм радиуса на метр ширины: на 20 % толще точного масштаба, чтобы не ломалась
FOOT, LOW, HIGH = 18.2 * W, 13.6 * W, 10.0 * W               # радиусы ствола: низ, до первой площадки, до второй
DECK, POD = 26.6 * W, 20.8 * W                               # радиусы площадок (по углам двенадцатигранника)
CUP = 0.8                                                    # уклон чаш под площадками, высота на радиус
SEAT = 9.0                                                   # крыша здания, на неё садится башня
DK = (1.3, 2.2, 1.3, 1.6, 0.5, 0.9)                          # первая площадка: панель, иксы, панель, окна ресторана, карниз, крыша
PD = (1.5, 2.2, 2.3, 2.2, 1.7)                               # вторая: панель, иксы, панель, иксы, панель
ROOF = 253.0 * M + 0.6
Z1 = 182.5 * M - sum(DK) - (DECK - LOW) * CUP                # где начинаются чаши площадок
Z2 = ROOF - sum(PD) - (POD - HIGH) * CUP
PLUG, FACE, GAP, OVER, SLOPE = 22.0, 5.35, 0.2, 0.3, 0.364   # хвостовик: длина, до грани, зазор, натяг, скат 20°
TT, TS, TL = 1.8, 0.9, 12.0                                  # язычки хвостовика: толщина, щель, длина до буртика
PIN, PIN_L = 2.7, 11.0                                       # штырь антенны
CLICK, CLICK2 = SEAT - PLUG + 2.0, ROOF - PIN_L + 1.7        # высоты защёлок
DEEP = 0.55                                                  # глубина окон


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


def crosses(r: float, z: float, h: float) -> Manifold:
    """Пояс из 12 иксов, по одному на грань, как на площадках башни."""
    ap, a = r * math.cos(math.pi / 12), r * math.sin(math.pi / 12) - 0.3
    pane = poly([(-a, z), (a, z), (a, z + h), (-a, z + h)])
    bars = [stroke([(-a, z), (a, z + h)], 0.5), stroke([(-a, z + h), (a, z)], 0.5), B.disc(0, z + h / 2, 0.5)]
    return around(on_face(pane - union2(bars), ap, DEEP), 12)


def shaft(r: float, z0: float, z1: float, step: float = 5.2) -> Manifold:
    """Гранёный ствол: 12 рёбер, между ними стыки панелей."""
    m = twelve([(0, z0), (r, z0), (r, z1), (0, z1)])
    rib = Manifold.cube((0.8, 1.2, z1 - z0), False).translate((-0.4, -r - 0.25, z0))
    seams = [ring_solid([(r - 0.35, z), (r + 0.6, z - 0.95), (r + 0.6, z + 0.95)], 96) for z in np.arange(z0 + step, z1 - 2, step)]
    if seams:
        m -= Manifold.batch_boolean(seams, OpType.Add) ^ ring_solid([(0, z0), (r + 0.1, z0), (r + 0.1, z1), (0, z1)], 96)
    return m + around(rib, 12, 0.5)


def balcony(r: float, z: float, out: float = 1.25) -> Manifold:
    """Кольцевой балкон с перилами и антеннами на краю: снизу 45°."""
    m = ring_solid([(0, z - out), (r - 0.2, z - out - 0.2), (r + out, z), (r + out, z + 1.0), (r + out - 0.75, z + 1.0), (r + out - 0.75, z + 0.35), (0, z + 0.35)], 72)
    post = Manifold.cylinder(2.0, 0.5, 0.42, 16).translate((0, -r - out + 0.45, z))
    return m + Manifold.batch_boolean([post.rotate((0, 0, a)) for a in (25, 75, 140, 200, 265, 320)], OpType.Add)


# ================================================================ башня
def levels() -> tuple[float, float, float]:
    """Низ поясов иксов: первая площадка, вторая (два)."""
    x1 = Z1 + (DECK - LOW) * CUP + DK[0]
    x2 = Z2 + (POD - HIGH) * CUP + PD[0]
    return x1, x2, x2 + PD[1] + PD[2]


WINDOWS = (121.5, 50.5)                                      # отметки остеклённых поясов ствола, м


def tower() -> Manifold:
    zb = 39.07 * M                                           # до этой отметки ствол шире
    out = [twelve([(0, SEAT), (FOOT, SEAT), (FOOT, zb), (LOW, zb + 0.01), (0, zb + 0.01)]),
           around(Manifold.cube((0.8, 1.2, zb - SEAT)).translate((-0.4, -FOOT - 0.25, SEAT)), 12, 0.5),
           balcony(FOOT - 0.3, zb, 1.2), balcony(LOW, 44.0 * M + 1.2), shaft(LOW, zb, Z1 + 1), balcony(LOW, 126.62 * M), balcony(LOW, 155.5 * M, 1.1),
           shaft(HIGH, Z1 + 9, Z2 + 1), balcony(HIGH, 213.0 * M), balcony(HIGH, 224.5 * M)]
    x1, x2, x3 = levels()
    r, z, e = DECK, x1 - DK[0], x1 + DK[1]
    out.append(twelve([(0, Z1), (LOW, Z1), (r - 0.3, z - 0.2), (r - 0.15, z + 0.3), (r - 0.15, e), (r + 0.25, e + 0.4), (r + 0.25, e + DK[2]), (r - 0.55, e + DK[2] + 0.05), (r - 0.55, e + DK[2] + DK[3] - 0.7),
                       (r + 0.15, e + DK[2] + DK[3]), (r + 0.15, e + sum(DK[2:5])), (HIGH + 0.8, e + sum(DK[2:])), (0, e + sum(DK[2:]))]))
    pane = r * math.sin(math.pi / 12)                        # окна ресторана: по два на грань
    glass = [on_face(poly([(q - pane / 2 + 0.45, e + DK[2] + 0.15), (q + pane / 2 - 0.45, e + DK[2] + 0.15), (q + pane / 2 - 0.45, e + DK[2] + 1.15), (q - pane / 2 + 0.45, e + DK[2] + 1.15)]),
                     (r - 0.55) * math.cos(math.pi / 12), 0.45) for q in (-pane / 2, pane / 2)]
    cut = [crosses(r - 0.15, x1, DK[1]), around(Manifold.batch_boolean(glass, OpType.Add), 12)]
    r, z, e = POD, x2 - PD[0], x3 + PD[3]
    out.append(twelve([(0, Z2), (HIGH, Z2), (r - 0.4, z - 0.2), (r - 0.15, z + 0.4), (r - 0.15, x2 + PD[1]), (r + 0.2, x2 + PD[1] + 0.4), (r + 0.2, x3 - 0.4), (r - 0.15, x3), (r - 0.15, e), (r + 0.25, e + 0.4),
                       (r + 0.25, ROOF), (r - 0.55, ROOF), (r - 0.55, ROOF - 0.7), (PIN + 1.6, ROOF - 0.7), (PIN + 1.2, ROOF - 0.1), (0, ROOF - 0.1)]))
    cut += [crosses(r - 0.15, x2, PD[1]), crosses(r - 0.15, x3, PD[3])]
    ap = LOW * math.cos(math.pi / 12)
    for q in WINDOWS:                                        # остеклённые пояса ствола
        cut.append(around(on_face(poly([(-0.6, q * M - 1.2), (0.6, q * M - 1.2), (0.6, q * M + 1.2), (-0.6, q * M + 1.2)]), ap, DEEP), 12))
    # стойка с антеннами на верхнем стволе, справа
    rack = Manifold.cube((1.5, 1.3, 214 * M - 190 * M)).translate((-0.75, -HIGH - 0.75, 190 * M))
    rungs = Manifold.batch_boolean([Manifold.cube((3, 1, 0.7), True).rotate((45, 0, 0)).translate((0, -HIGH - 0.95, h)) for h in np.arange(190 * M + 1, 212 * M, 1.5)], OpType.Add)
    out.append((rack - rungs).rotate((0, 0, 30)))
    m = Manifold.batch_boolean(out, OpType.Add) - Manifold.batch_boolean(cut, OpType.Add)
    c, top = PIN + 0.2, ROOF - 0.1                           # гнездо антенны
    hole = ring_solid([(0, ROOF - PIN_L - 0.6), (c, ROOF - PIN_L - 0.6), (c, CLICK2 - 1.3), (c + 0.3, CLICK2 - 0.3), (c + 0.3, CLICK2 + 0.05), (c, CLICK2 + 0.95), (c, top - 0.6), (c + 0.65, top + 0.05), (0, top + 0.05)], 72)
    return m - hole + plug()


def oct_(a: float, z0: float, z1: float) -> Manifold:
    return Manifold.cylinder(z1 - z0, a / math.cos(math.pi / 8), a / math.cos(math.pi / 8), 8).rotate((0, 0, 22.5)).translate((0, 0, z0))


def barrel(a: float, h: float, z: float) -> Manifold:
    d = h / SLOPE
    return Manifold.batch_hull([oct_(a, z - 0.2 - d, z - 0.19 - d), oct_(a + h, z - 0.2, z + 0.2), oct_(a, z + 0.19 + d, z + 0.2 + d)])


def plug() -> Manifold:
    """Хвостовик: восьмигранник, спереди и сзади пружинящие язычки, между ними целый стержень на всю ширину."""
    z0 = SEAT - PLUG
    m = Manifold.batch_hull([oct_(FACE - 0.5, z0, z0 + 0.01), oct_(FACE, z0 + 0.5, SEAT)])
    m += barrel(FACE, GAP + OVER, CLICK) ^ Manifold.cube((3.6, 40, 8), True).translate((0, 0, CLICK))
    m += Manifold.batch_hull([oct_(FACE - 0.05, SEAT - 0.55, SEAT - 0.54), oct_(FACE + 0.45, SEAT - 0.02, SEAT)])          # скос 45° под дном башни
    h = TL + 2.0 + 1.0
    slot = Manifold.cube((40, TS, h), True).translate((0, FACE - TT - TS / 2, z0 - 1 + h / 2))
    return m - slot - slot.mirror((0, 1, 0))


def socket() -> Manifold:
    """Гнездо под хвостовик. Башня опирается дном на крышу здания; канавка ниже буртика на 0,4 мм и тянет её вниз."""
    m = oct_(FACE + GAP, SEAT - PLUG - 0.8, SEAT + 1) + barrel(FACE + GAP, 0.4, CLICK - 0.4)
    return m + Manifold.batch_hull([oct_(FACE + GAP, SEAT - 0.5, SEAT - 0.49), oct_(FACE + GAP + 0.5, SEAT, SEAT + 0.01)])


# ================================================================ антенна
RINGS = (286.8, 315.0, 345.0)                                # кольцевые площадки антенны, м
BANDS = [ROOF - 0.1 + (315.0 * M - ROOF) * k / 11 for k in range(12)]        # красно-серые полосы до второго кольца


def antenna() -> Manifold:
    a, b, c = (q * M for q in RINGS)
    z = ROOF - 0.1
    m = ring_solid([(0, z), (1.8, z), (1.75, a), (1.55, a + 0.3), (1.5, b), (1.3, b + 0.3), (1.25, c), (1.05, c + 0.3), (1.0, TOP - 4.5), (0, TOP - 4.5)], 40)
    m += ring_solid([(0, z), (PIN + 0.55, z), (PIN + 0.55, z + 0.5), (1.78, z + 1.95), (0, z + 1.95)], 40)
    for h, r, o in ((a, 1.75, 1.25), (b, 1.5, 1.2), (c, 1.25, 1.1)):
        m += ring_solid([(0, h - o), (r - 0.1, h - o - 0.1), (r + o, h), (r + o, h + 0.7), (0, h + 0.7)], 40)
    t = TOP - 4.5                                            # корзина на вершине
    m += ring_solid([(0, t - 1.4), (0.95, t - 1.4), (2.3, t), (2.3, t + 0.8), (1.0, t + 0.8), (1.0, t + 2.2), (0.6, t + 2.7), (0.6, TOP), (0, TOP)], 40)
    for q in BANDS[1:-1]:                                    # стыки полос: по ним удобно красить
        m -= ring_solid([(1.35, q), (3, q - 1.65), (3, q + 1.65)], 40) ^ ring_solid([(0, 0), (1.85, 0), (1.85, 400), (0, 400)], 40)
    z0 = ROOF - PIN_L
    pin = ring_solid([(0, z0), (PIN - 0.45, z0), (PIN, z0 + 0.6), (PIN, CLICK2 - 1.1), (PIN + 0.35, CLICK2 - 0.15), (PIN + 0.35, CLICK2 + 0.15), (PIN, CLICK2 + 1.1), (PIN, z - 0.55), (PIN + 0.55, z), (0, z + 0.01)], 60)
    return m + pin - Manifold.cube((1.6, 20, PIN_L - 1.6), True).translate((0, 0, z0 - 1 + (PIN_L - 1.6) / 2))


# ================================================================ основание
def rect(x0, x1, y0, y1) -> CrossSection:
    return poly([(x0, y0), (x1, y0), (x1, y1), (x0, y1)])


def tent(x0, x1, y0, y1, z, over, rise, inset) -> Manifold:
    """Крыша: снизу карниз под 45°, кромка, пологий скат."""
    s = lambda e, h: rect(x0 - e, x1 + e, y0 - e, y1 + e).extrude(0.01).translate((0, 0, h))  # noqa: E731
    return Manifold.batch_hull([s(0, z - over), s(over, z)]) + Manifold.batch_hull([s(over, z), s(over, z + 0.55), s(-inset, z + 0.55 + rise)])


BLOCKS = ((-15.5, 15.5, -14.0, 15.5, 5.9, 1.2, 2.0, 7.0), (-13.5, 7.0, -21.5, -12.0, 3.9, 1.0, 1.1, 3.6),            # корпус и передняя пристройка
          (-22.5, -14.0, 1.0, 7.5, 3.4, 0.9, 0.5, 2.0), (14.0, 22.5, 4.0, 10.0, 3.4, 0.9, 0.5, 2.0))               # переходы слева и справа


def roofs() -> Manifold:
    m = Manifold.batch_boolean([tent(x0, x1, y0, y1, z, o, r, i) for x0, x1, y0, y1, z, o, r, i in BLOCKS], OpType.Add)
    return m + Manifold.cylinder(1.6, FOOT + 1.6, FOOT + 1.2, 12).rotate((0, 0, 15)).translate((0, 0, SEAT - 1.6))


def house() -> Manifold:
    """Здание станции: квадратный корпус, низкая пристройка спереди, крытые переходы. z = 0 — верх барабана."""
    m = Manifold.batch_boolean([rect(x0, x1, y0, y1).extrude(z + 1).translate((0, 0, -1)) for x0, x1, y0, y1, z, *_ in BLOCKS], OpType.Add)

    def row(x0, x1, y, z0, z1, a, w=1.1, step=2.1):          # ряд окон на стене; a — поворот стены
        n = int((x1 - x0 - 1.2) // step)
        xs = (x0 + x1) / 2 + (np.arange(n) - (n - 1) / 2) * step
        return [on_face(rect(x - w / 2, x + w / 2, z0, z1), y, DEEP).rotate((0, 0, a)) for x in xs]
    win = row(-13.5, 7.0, 21.5, 0.8, 2.5, 0) + row(7.5, 15.5, 14, 0.8, 2.4, 0) + row(-15.5, 15.5, 14, 4.0, 4.6, 0, 1.2, 2.2)
    win += row(-14, 3.0, 15.5, 0.8, 2.4, 90) + row(11.0, 15.5, 15.5, 0.8, 2.4, 90) + row(-14, 15.5, 15.5, 3.7, 4.6, 90)
    win += row(-15.5, 15.5, 15.5, 0.8, 2.4, 180) + row(-15.5, 15.5, 15.5, 3.7, 4.6, 180)
    win += row(-15.5, -8.5, 15.5, 0.8, 2.4, 270) + row(0, 14, 15.5, 0.8, 2.4, 270) + row(-15.5, 14, 15.5, 3.7, 4.6, 270)
    m -= Manifold.batch_boolean(win, OpType.Add)
    for i in range(3):                                       # лестница ко входу справа от пристройки
        m += rect(8.6, 14.0, -14 - 1.4 * (3 - i) - 0.6, -13).extrude(0.4 * (i + 1) + 1).translate((0, 0, -1))
    return m + roofs()


RIM, SIGN, SIGN_H = 45.0, 45.6, 10.4                         # подошва горы, радиус и высота таблички с именем
SIGN_A = 33.0                                                # половина угла таблички


def height(x, y):
    """Рельеф горы: плато под станцией, вниз расходятся хребты и лощины. x, y — массивы, z = 0 — дно."""
    q, a = np.hypot(x, y), np.arctan2(y, x)
    away = np.full(np.shape(x), 1e9)                         # расстояние до площадки вокруг здания
    for x0, x1, y0, y1, *_ in (*BLOCKS, (8.0, 14.6, -19.0, -13.0)):
        dx, dy = np.maximum(np.maximum(x0 - 2.0 - x, x - x1 - 2.0), 0), np.maximum(np.maximum(y0 - 2.0 - y, y - y1 - 2.0), 0)
        away = np.minimum(away, np.hypot(dx, dy))
    away = np.sqrt(away ** 2 + 0.8) - 0.8 ** 0.5             # скруглённая бровка
    u = away / (away + np.maximum(RIM - q, 0) + 1e-9)        # 0 у здания, 1 у подошвы
    b = a + 0.16 * np.sin(q / 6.0 + 2 * a) + 0.09 * np.sin(q / 3.1 - 3 * a)              # хребты слегка вьются
    fold = lambda t: np.sqrt(np.sin(t) ** 2 + 0.035)  # noqa: E731    # лощины с округлым дном: ложатся на сетку без зубцов
    rib = 0.62 * fold(4.5 * b + 0.6) + 0.38 * fold(10.5 * b + 1.9 + q / 9)
    bump = np.sin(x / 2.3 + 1.0) * np.sin(y / 2.7 + 0.4) * 0.35 + np.sin(x / 1.3 + y / 1.7) * 0.18
    fall = (1 - u) ** 1.12
    mid = np.clip(4 * u * (1 - u), 0, 1)
    h = 2.2 + (P0 - 2.2) * fall + mid * (7.0 * (rib - 0.66) + bump)
    side = np.abs((np.degrees(a) + 90 + 180) % 360 - 180)    # терраса за табличкой, к краям сходит на нет
    lawn = (SIGN_H - 0.7) * np.clip((SIGN_A + 13 - side) / 13, 0, 1) ** 0.8
    d = h - lawn
    return 0.5 * (h + lawn + np.sqrt(d * d + 1.2)) - 0.12    # плавный максимум


def ground() -> Manifold:
    from manifold3d import Mesh
    na, nr = 640, 120
    a = np.arange(na) * 2 * math.pi / na
    t = np.linspace(0, 1, nr + 1)[1:]
    edge = RIM + 0.7 * np.sin(5 * a + 1) + 0.5 * np.sin(11 * a)                           # подошва не ровный круг
    x, y = np.outer(t, edge * np.cos(a)), np.outer(t, edge * np.sin(a))
    z = np.maximum(height(x, y), 1.8)
    z = np.where((np.hypot(x, y) > SIGN - 1.6) & (np.abs(np.degrees(np.arctan2(y, x)) + 90) < SIGN_A), np.minimum(z, SIGN_H - 1.0), z)
    v = np.concatenate([[[0, 0, P0]], np.stack([x, y, z], -1).reshape(-1, 3), np.stack([x[-1], y[-1], 0 * a], -1), [[0, 0, 0]]])
    i, n = np.arange(na), (np.arange(na) + 1) % na
    f = [np.stack([0 * i, 1 + i, 1 + n], 1)]
    for k in range(nr):                                      # последний пояс — кромка подошвы
        p, q = 1 + k * na, 1 + (k + 1) * na
        f += [np.stack([p + i, q + i, q + n], 1), np.stack([p + i, q + n, p + n], 1)]
    last = 1 + nr * na
    f.append(np.stack([np.full(na, len(v) - 1), last + n, last + i], 1))
    m = Manifold(Mesh(v.astype(np.float32), np.concatenate(f).astype(np.uint32)))
    assert m.volume() > 0
    return m


def sign() -> Manifold:
    """Табличка с именем у подножия, изогнута по кромке горы."""
    m = ring_solid([(SIGN - 4, 0), (SIGN - 0.6, 0), (SIGN, 0.6), (SIGN, SIGN_H - 0.6), (SIGN - 0.6, SIGN_H), (SIGN - 1.9, SIGN_H), (SIGN - 4, SIGN_H - 2.1)], 240)
    w = np.radians(np.linspace(-90 - SIGN_A, -90 + SIGN_A, 40))
    m ^= poly([(0, 0)] + [(80 * math.cos(q), 80 * math.sin(q)) for q in w]).extrude(40).translate((0, 0, -5))
    return m + B.on_wall(B.letters("КӨКТӨБЕ", 6.2, 4.7, 1.5, 2.1).translate((0, 2.1)), 0, 0.8, SIGN)


def trees() -> Manifold:
    """Лес на склонах: конусы с просветом не меньше 0,8 мм. z = 0 — дно горы."""
    rng, spots, out = np.random.default_rng(11), [], []
    for _ in range(9000):
        a, q = rng.uniform(0, 2 * math.pi), math.sqrt(rng.uniform(16.0 ** 2, 41.5 ** 2))
        x, y, r = q * math.cos(a), q * math.sin(a), rng.uniform(1.05, 1.5)
        inside = any(x0 - r - 1.9 < x < x1 + r + 1.9 and y0 - r - 1.9 < y < y1 + r + 1.9 for x0, x1, y0, y1, *_ in BLOCKS)
        path = 6.5 < x < 16.5 and -21 < y < -12              # дорожка ко входу
        front = q > SIGN - 4.5 and abs((math.degrees(a) + 270) % 360 - 180) < SIGN_A + 6                 # не загораживать табличку
        if inside or path or front or any(math.hypot(x - u, y - v) < r + w + 0.8 for u, v, w in spots):
            continue
        spots.append((x, y, r))
        ring = [float(height(np.array(x + r * math.cos(b)), np.array(y + r * math.sin(b)))) for b in np.linspace(0, 6.3, 9)]
        lo, top = min(ring) - 0.6, float(height(np.array(x), np.array(y)))
        h, t = r * rng.uniform(2.5, 3.2), top + 0.15         # крона, под ней со стороны склона короткий ствол, снизу 45°
        out.append(ring_solid([(0, lo), (0.45 * r, lo), (0.45 * r, t - 0.55 * r), (r, t), (0.3, t + h), (0, t + h)], 10).rotate((0, 0, rng.uniform(0, 90))).translate((x, y, 0)))
        if len(out) >= 120:
            break
    return Manifold.batch_boolean(out, OpType.Add)


def base() -> Manifold:
    m = ground() + sign() + trees() + house().translate((0, 0, P0)) - socket().translate((0, 0, P0))
    return max((m - B.bottom("КӨКТӨБЕ")).decompose(), key=lambda c: c.volume())


def build() -> tuple[Manifold, Manifold, Manifold]:
    """Башня и антенна (z = 0 — вершина горы) и основание (z = 0 — дно)."""
    return B.tidy(tower(), 0.005), B.tidy(antenna(), 0.005), B.tidy(base(), 0.005)


def check_fits(t: Manifold, a: Manifold, b: Manifold) -> None:
    b = b.translate((0, 0, -P0))
    for n, m, f, ds in (("башня в основании", t, b, (0, 0.3, 1, 3, 10, 18, 20, 22, 24)), ("антенна в башне", a, t, (0, 0.3, 1, 3, 6, 9, 11, 12, 14, 16))):
        print(f"{n}, пересечение на пути, мм:", [(d, round((m.translate((0, 0, d)) ^ f).volume(), 2)) for d in ds])
    for n, m, f, z1, z0 in (("хвостовик башни", t, b, SEAT + 0.0, CLICK + 2.5), ("штырь антенны", a, t, ROOF + 1, CLICK2 + 2)):          # без буртиков ничего не должно задевать
        stiff = m.trim_by_plane((0, 0, -1), -z1).trim_by_plane((0, 0, 1), z0)
        print(f"{n} без буртика задевает, мм³:", round(max((stiff.translate((0, 0, d)) ^ f).volume() for d in (0.3, 1, 3, 6, 10)), 3))
    for d in (0.0, 0.1, -0.1):
        force = lambda n, k: n * (k + 0.3) / (1 - 0.3 * k)  # noqa: E731
        q = 3 * 2300 * 5.0 * (TT + d / 2) ** 3 / 12 * (OVER + d) / TL ** 3
        h, el = PIN - 0.8 + d / 2, 7.7
        w = 3 * 2300 * 0.6 * 2 * PIN * h ** 3 / 12 * (0.15 + d) / el ** 3
        print(f"печать {d:+.1f} мм: башня {2 * force(q, SLOPE):.1f} Н, язычок {150 * TT * (OVER + d) / TL ** 2:.2f} %; антенна {2 * force(w, 0.35):.1f} Н, штырь {150 * h * (0.15 + d) / el ** 2:.2f} %")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out", nargs="?", default=str(ROOT / "dist"))
    out = Path(ap.parse_args().out)
    out.mkdir(parents=True, exist_ok=True)
    low = (SEAT - PLUG, ROOF - PIN_L, 0.0)
    names = ("Башня", "Антенна", "Основание")
    meshes = [(n, B.remesh(m.translate((0, 0, -z)), q)) for n, m, z, q in zip(names, build(), low, (1.0, 0.8, 1.5))]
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
