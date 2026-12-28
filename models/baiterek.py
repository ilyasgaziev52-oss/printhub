"""Статуэтка «Байтерек», 238 мм, PLA (FDM). Три детали без клея, чтобы красить отдельно: цельное основание, башня, шар со шпилем.
Башня втыкается в основание сверху, шар надевается на башню; обе защёлки снимаются с тем же усилием, что и надеваются. Все детали печатаются стоя, без поддержек.

Пропорции сняты с фото башни (шар 22 м, верх шара 97 м). Детали рассчитаны на сопло 0,4: ни одного элемента и ни одной
канавки тоньше двух линий (0,8 мм), под перемычками решётки свод под 48°, шар стоит на конусе 45°; прямые перемычки только у окошек и входа, до 1,8 мм.
На дне гравировка: БӘЙТЕРЕК и логотип REVER (rever_logo.json). Орнаменты — из каталога REVER (yurt_ornaments.json).

    python3 models/baiterek.py [папка]     # с BAMBU_CLI ещё и проект Bambu A2L
"""
from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path

import numpy as np
import trimesh
from manifold3d import CrossSection, FillRule, JoinType, Manifold, Mesh, OpType
from scipy.interpolate import PchipInterpolator
from scipy.ndimage import distance_transform_edt, gaussian_filter, label, maximum
from skimage.measure import find_contours
from yurt_keychain import ROOT, catalog, disc, poly, ring_solid, rope, stroke, tidy, to_trimesh, union2

RND = JoinType.Round
N = 16                  # рёбер по кругу
P = 2 * math.pi / N
TOP = 212.0             # высота башни со шпилем над пьедесталом: меняются пропорции, а стенки, канавки и защёлка остаются под сопло 0,4
S = TOP / 200
DROP = 26.0             # дно основания ниже нуля башни; вся статуэтка TOP + DROP, не выше 240 мм
BASE = 10.0 * S         # высота постамента
STEP1, STEP2 = 4.2 * S, 7.2 * S  # верх нижней и средней ступени
K = 176 * S / 1175          # мм на пиксель снимка: от земли (1255) до верха шара (80)
T = 2.6 * S                 # толщина решётки
PROUD = 0.7             # главные рёбра выступают над остальной решёткой
SHAFT = 6.8 * S             # внутренний ствол
R_BALL = 22 / 97 * 176 * S / 2                               # шар 22 м при высоте 97 м
Z_BALL = BASE + 176 * S - R_BALL
PROFILE = [(1255, 86), (1180, 80), (1000, 72), (900, 66), (800, 62), (700, 67), (600, 79), (500, 101), (400, 134), (300, 166), (250, 199), (206, 233), (195, 240)]


def zy(y: float) -> float:
    return BASE + (1255 - y) * K


_Z = np.array([zy(y) for y, _ in PROFILE])
_RAD = PchipInterpolator(_Z, [r * K for _, r in PROFILE])


def rad(z):
    """Наружный радиус оболочки на высоте z — гладкая кривая через точки снимка."""
    return _RAD(np.clip(z, _Z[0], _Z[-1]))


def wrap(cs: CrossSection, r0: float, r1: float) -> Manifold:
    """Рисунок (угол × 10, высота) → на оболочку, глубиной от rad+r0 до rad+r1."""
    m = cs.extrude(1.0).refine_to_length(1.0)

    def f(v):
        r = rad(v[:, 1]) + r0 + (r1 - r0) * v[:, 2]
        a = v[:, 0] / 10
        return np.stack([r * np.sin(a), -r * np.cos(a), v[:, 1]], 1)
    return m.warp_batch(f)


def around(m: Manifold, shift: float = 0.0, n: int = N, every: int = 1) -> Manifold:
    return Manifold.batch_boolean([m.rotate((0, 0, 360 / n * (i + shift))) for i in range(0, n, every)], OpType.Add)


def strip(path, width) -> CrossSection:
    """Полоса на оболочке: path — [(z, угол)], width — [(z, мм)]."""
    z = np.unique(np.concatenate([np.linspace(path[0][0], path[-1][0], 40), [q for q, _ in width]]))
    a = np.interp(z, *zip(*path))
    w = np.interp(z, *zip(*width)) / 2 / rad(z)
    return poly(np.concatenate([np.stack([(a - w) * 10, z], 1), np.stack([(a + w) * 10, z], 1)[::-1]]))


def lattice(z0: float, z1: float, lines, hoops, mask=None, dz: float = 0.08, nu: int = 168) -> CrossSection:
    """Одна ячейка решётки (угол −P/2…P/2). lines — (z, угол/P, z, угол/P, ширина), hoops — (z, высота).
    Под каждым поясом просвет сходится стрельчатой аркой, около 48°."""
    z = np.arange(z0, z1 + dz / 2, dz)
    u = (np.arange(nu) + 0.5) / nu - 0.5
    S = np.zeros((len(z), nu), bool)
    r = rad(z)[:, None] * P
    for a0, u0, a1, u1, w in lines:
        c = u0 + (u1 - u0) * (z - a0) / (a1 - a0)
        w = w * np.hypot(1, (u1 - u0) * r[:, 0] / (a1 - a0))                 # ширина поперёк наклонной
        d = np.abs((u[None] - c[:, None] + 0.5) % 1 - 0.5) * r
        S |= (d < w[:, None] / 2) & (z[:, None] >= a0 - 1e-6) & (z[:, None] <= a1 + 1e-6)
    px = r / nu
    F = np.empty(S.shape)
    for k in range(len(z)):
        t = np.tile(S[k], 3)
        inside = distance_transform_edt(t) if not t.all() else np.full(t.shape, 1e3)
        out = distance_transform_edt(~t) if t.any() else np.full(t.shape, 1e3)
        F[k] = (np.where(t, inside - 0.5, 0.5 - out)[nu:2 * nu]) * px[k, 0]
    for h, b in hoops:
        for k in np.flatnonzero((z > h - 8) & (z <= h + b)):
            e = np.tile(np.maximum(-F[k], 0), 3)                              # расстояние до ближайшего ребра
            lab, m = label(e > 0)
            mid = np.concatenate([[0], maximum(e, lab, range(1, m + 1))]) if m else np.zeros(1)
            deep = (mid[lab] - e)[nu:2 * nu]                                  # насколько далеко от середины просвета
            F[k] = np.maximum(F[k], np.where(z[k] < h, deep - (h - z[k]) * 0.95, 1.0))
    if mask is not None:
        F = np.minimum(F, mask(z[:, None], u[None] * r))
    G = np.pad(np.concatenate([F[:, -3:], F, F[:, :3]], 1), 1, constant_values=-1.0)
    G = gaussian_filter(np.clip(G, -1, 1), 0.8)
    du = P * 10 / nu
    cs = CrossSection([np.stack([(c[:, 1] - 4 + 0.5 - nu / 2) * du, z0 + (c[:, 0] - 1) * dz], 1) for c in find_contours(G, 0.0) if len(c) > 12], FillRule.EvenOdd)
    return cs.simplify(0.012)


# ================================================================ шар
def ball() -> Manifold:
    m = Manifold.sphere(R_BALL, 150)
    cuts, rings = [], []
    for i in range(15):                                      # 30 меридианов, через один доходят до полюса
        c = Manifold.cube((0.8, 3 * R_BALL, 3 * R_BALL), True)
        if i % 2:
            c = c.trim_by_plane((0, 0, -1), -R_BALL * math.sin(math.radians(48)))
        cuts.append(c.rotate((0, 0, 12 * i)))
    for k in range(1, 6):                                    # параллели уголком: верхняя кромка канавки не нависает
        a, d = math.radians(12 * k), 0.62
        x, y = R_BALL * math.cos(a), R_BALL * math.sin(a)
        rings.append(ring_solid([(x - d, y), (x, y - d), (x + d, y), (x, y + d * 1.15)], 150))
    grid = (Manifold.batch_boolean(cuts, OpType.Add) - Manifold.sphere(R_BALL - 0.45, 150)) + Manifold.batch_boolean(rings, OpType.Add)
    a0, a1, e = math.radians(-10), math.radians(5), 0.55         # гладкий пояс посередине, как у настоящего шара
    arc = [(R_BALL + e, a) for a in np.linspace(a0 + 0.03, a1 - 0.03, 8)]
    belt = ring_solid([(R_BALL - 1, R_BALL * math.sin(a0) - 0.4)] + [(R_BALL * math.cos(a0), R_BALL * math.sin(a0))] + [(q * math.cos(a), q * math.sin(a)) for q, a in arc]
                      + [(R_BALL * math.cos(a1), R_BALL * math.sin(a1)), (R_BALL - 1, R_BALL * math.sin(a1))], 150)
    slots = [Manifold.cube((0.8, 3 * R_BALL, 3 * R_BALL), True).rotate((0, 0, 24 * i)) for i in range(15)]
    belt -= Manifold.batch_boolean(slots, OpType.Add) - Manifold.sphere(R_BALL + 0.05, 150)
    pole = Manifold.cylinder(R_BALL, 6.4 * S, 6.4 * S, 64).translate((0, 0, R_BALL * 0.5))
    return (m - (grid - pole) + belt).translate((0, 0, Z_BALL))


def spire() -> Manifold:
    z = Z_BALL + R_BALL
    m = ring_solid([(0, z - 2)] + [(q, z + h * S) for q, h in ((5 * S, -1.6), (5 * S, 0.4), (4.4 * S, 1.0), (2.9, 1.0), (2.9, 2.2), (2.2, 3.0), (1.6, 3.8), (1.4, 6.2),
                    (1.9, 6.8), (1.9, 7.2), (1.3, 7.9))] + [(0.8, TOP - 0.6), (0.45, TOP), (0, TOP)], 48)
    notch = Manifold.cube((0.9, 1.2, 3), True).translate((0, -5.0 * S, z - 0.2))
    return m - around(notch, 0, 12)


# ================================================================ разъём: шар снимается, его красят отдельно
SEAT_R = 10.0 * S                                                # площадка, на которой стоит шар
_K = R_BALL / math.sqrt(2)
SEAT = Z_BALL - _K - (_K - SEAT_R) * 1.05
PEG, SOCKET, CATCH = 4.5, 4.75, 17.6                         # радиусы штыря и гнезда, высота защёлки над площадкой


def peg() -> Manifold:
    """Штырь башни: разрезан вдоль, половинки пружинят, пологий буртик 0,15 мм мягко защёлкивается
    в канавке шара: снимается и надевается рукой, около 5 Н."""
    z = SEAT
    m = ring_solid([(0, z - 1), (PEG + 0.6, z - 1), (PEG + 0.6, z), (PEG, z + 0.01), (PEG, z + CATCH - 1.4), (PEG + 0.4, z + CATCH - 0.2), (PEG + 0.4, z + CATCH + 0.2),
                    (PEG, z + CATCH + 1.4), (PEG, z + 19.8), (3.4, z + 22), (0, z + 22)], 96)
    return m


def slot() -> Manifold:
    return Manifold.cube((3.0, 30, 30), True).translate((0, 0, SEAT + 15 - 0.2))


def ball_part() -> Manifold:
    """Шар со шпилем: снизу конус 45° и круглое гнездо под штырь, поэтому шар встаёт в любом повороте."""
    z, zc = SEAT, Z_BALL - _K
    m = (ball() + spire()).trim_by_plane((0, 0, 1), z) + ring_solid([(0, z), (SEAT_R - 0.4, z), (SEAT_R, z + 0.4), (_K, zc), (_K - 2, zc + 3), (0, zc + 3)], 150)
    # нижний скат канавки на 0,03 мм выше буртика: защёлка поджимает шар к площадке, он не болтается
    hole = ring_solid([(0, z - 1), (SOCKET + 1.5, z - 1), (SOCKET, z + 0.5), (SOCKET, z + CATCH - 0.62), (SOCKET + 0.3, z + CATCH + 0.28), (SOCKET + 0.3, z + CATCH + 0.6),
                       (SOCKET, z + CATCH + 1.5), (SOCKET, z + 22.6), (0, z + 22.6 + SOCKET)], 96)
    return m - hole


def envelope(gap: float) -> Manifold:
    """Место, которое нужно шару, чтобы опуститься внутрь короны."""
    arc = [(((R_BALL + 0.55 + gap) * math.cos(a)), Z_BALL + (R_BALL + 0.55 + gap) * math.sin(a)) for a in np.linspace(-math.pi / 4, 0, 24)]
    return ring_solid([(0, SEAT), (SEAT_R + gap, SEAT), *arc, (R_BALL + 0.55 + gap, TOP + 5), (0, TOP + 5)], 128)


# ================================================================ основание
def steps() -> Manifold:
    """Верх основания: две ступени с витым кантом, орнаменты по кругу и лестница ко входу."""
    ring = lambda pts, n: ring_solid([(q * S, z * S) for q, z in pts], n)  # noqa: E731
    m = ring([(0, 0), (25, 0), (25, 6.6), (24.4, 7.2), (0, 7.2)], 200)
    m += ring([(0, 0), (18.6, 0), (18.6, 9.4), (18, 10), (0, 10)], 200)
    m += rope(25 * S + 0.3, STEP1 + 0.75, 0.85, round(76 * S)) + rope(18.6 * S + 0.3, STEP2 + 0.75, 0.85, round(58 * S))          # витой кант, как у юрты
    # по кругу орнаменты каталога REVER: птица 0181 (Самұрық) и 0096; рельеф 0,9 мм. Имя и город — на барабане
    def raise_(o, a):
        rel = o.extrude(0.75).translate((0, 0, STEP1 - 0.01)) + o.offset(-0.18, RND).extrude(0.17).translate((0, 0, STEP1 + 0.73))
        return rel.rotate((0, 0, a))
    marks = [raise_(catalog(("0181", "0096")[k % 2], 12.2 * S, 7.6 * S, 0, bold=0.05, line=0.75, gap=0.65).translate((0, -34.7 * S)), 30 * (k + 1)) for k in range(11)]
    m += Manifold.batch_boolean(marks, OpType.Add)
    # лестница ко входу
    n, y0, y1, w = 6, -34.4 * S, -17.5 * S, 4.2 * S
    for i in range(n):
        z = STEP1 + (BASE - STEP1) * (i + 1) / n
        m += Manifold.cube((2 * w, y1 - y0 - 1.7 * S * i, z)).translate((-w, y0 + 1.7 * S * i, 0))
    for s in (1, -1):
        side = poly([(-35.0 * S, 0), (y1, 0), (y1, BASE + 0.9), (-24.6 * S, BASE + 0.9), (-33.6 * S, STEP1 + 1.7), (-35.0 * S, STEP1 + 1.7)])
        m += side.extrude(1.3).rotate((90, 0, 90)).translate((w if s > 0 else -w - 1.3, 0, 0))
    return m


R_DRUM = 41.0                                                # барабан с именем и орнаментами
PLUG, FACE, GAP = 22.0, 12.0, 0.2                            # хвостовик башни: длина, до грани восьмигранника, зазор
SHELF = 86 * K - 0.03                                        # плечо 45°, которым башня садится на основание
CLICK, OVER, SLOPE = BASE - 20.0, 0.25, 0.364                # защёлка: высота, натяг, скат 20° в обе стороны


def oct_(a: float, z0: float, z1: float) -> Manifold:
    """Восьмигранник: до грани a, грани смотрят по осям."""
    return Manifold.cylinder(z1 - z0, a / math.cos(math.pi / 8), a / math.cos(math.pi / 8), 8).rotate((0, 0, 22.5)).translate((0, 0, z0))


def barrel(a: float, h: float, z: float) -> Manifold:
    """Пояс вокруг восьмигранника: выступает на h, скаты одинаковые вверх и вниз."""
    d = h / SLOPE
    return Manifold.batch_hull([oct_(a, z - 0.2 - d, z - 0.19 - d), oct_(a + h, z - 0.2, z + 0.2), oct_(a, z + 0.19 + d, z + 0.2 + d)])


def plug() -> Manifold:
    """Хвостовик башни: восьмигранный, не прокручивается, встаёт в любом из 8 поворотов. Четыре грани — пружинящие язычки с буртиком,
    внутри целый квадратный стержень."""
    z0 = BASE - PLUG
    m = Manifold.batch_hull([oct_(FACE - 0.6, z0, z0 + 0.01), oct_(FACE, z0 + 0.6, BASE - 1)])
    lug = Manifold.batch_boolean([Manifold.cube((40, 8, 8), True), Manifold.cube((8, 40, 8), True)], OpType.Add).translate((0, 0, CLICK))
    m += barrel(FACE, GAP + OVER, CLICK) ^ lug
    m += ring_solid([(0, BASE - 2.2), (SHELF - 2.2, BASE - 2.2), (SHELF, BASE), (0, BASE)], 192)
    back = Manifold.cube((1.4, 40, PLUG - 4 + 1), True).translate((FACE - 2.0 - 0.7, 0, z0 - 1 + (PLUG - 3) / 2))
    return m - around(back, 0, 4)


def socket() -> Manifold:
    """Гнездо под хвостовик. Канавка на 0,5 мм ниже буртика: язычки тянут башню вниз, на плечо, и она не качается."""
    m = oct_(FACE + GAP, BASE - PLUG - 1, BASE + 1) + barrel(FACE + GAP, 0.35, CLICK - 0.5)
    return m + ring_solid([(0, BASE - 2.6), (SHELF + 0.07 - 2.6, BASE - 2.6), (SHELF + 0.07, BASE), (SHELF + 0.07, BASE + 5), (0, BASE + 5)], 192)


def on_wall(cs: CrossSection, ang: float, h: float = 0.9, wall: float = R_DRUM) -> Manifold:
    """Рельеф на барабане: нижние кромки скошены под 45°, печатаются без поддержек."""
    m = cs.extrude(h + 0.6).translate((0, 0, -0.6))
    m ^= m.transform(np.array([[1, 0, 0, 0], [0, 1, 1, 0], [0, 0, 1, 0]], float))      # выступ → сдвиг вверх
    a0 = math.radians(ang)

    def f(v):
        q, a = wall + v[:, 2], v[:, 0] / wall + a0
        return np.stack([q * np.sin(a), -q * np.cos(a), v[:, 1]], 1)
    return m.refine_to_length(1.2).warp_batch(f)


def drum(front: CrossSection, back: CrossSection) -> Manifold:
    """Профильный барабан основания, общий для серии: имя спереди, город сзади, по бокам орнаменты. z от 0 (дно) до STEP1 + DROP."""
    top = STEP1 + DROP
    ogee = [(45.2 - 3.4 * (1 - math.cos(math.radians(a))), 6.6 + 4.0 * math.sin(math.radians(a))) for a in np.linspace(0, 90, 14)]
    m = ring_solid([(0, 0), (45.7, 0), (46.5, 0.8), (46.5, 5.8), (45.7, 6.6), (45.2, 6.6), *ogee, (R_DRUM, 10.6), (R_DRUM, 22.6), (43.9, 25.5), (43.9, 27.2), (43.1, 28.0),
                    (38.0, 28.0), (38.0, top - 0.6), (37.4, top), (0, top)], 256)
    m += rope(R_DRUM + 0.2, 10.6 + 0.75, 0.85, 98) + rope(38.3, 28.0 + 0.75, 0.85, 92)
    y = 13.2
    out = [on_wall(front.translate((0, y)), 0), on_wall(back.translate((0, y)), 180)]
    for a, n in ((55, "0095"), (80, "0181"), (105, "0095"), (130, "0181")):                # по бокам орнаменты каталога REVER
        out += [on_wall(catalog(n, 13.6, 8.2, y, bold=0.3, line=1.3, gap=0.7), s * a) for s in (1, -1)]
    return m + Manifold.batch_boolean(out, OpType.Add)


def pedestal() -> Manifold:
    """Цельное основание Байтерека: барабан, ступени, лестница, гнездо башни."""
    m = drum(letters("БӘЙТЕРЕК", 6.9, 4.5, 1.6, 2.0), letters("АСТАНА", 6.9, 4.8, 1.6, 2.3)) + steps().trim_by_plane((0, 0, 1), 1).translate((0, 0, DROP))
    m -= socket().translate((0, 0, DROP))
    return max((m - bottom()).decompose(), key=lambda c: c.volume())       # без крошек от булевых операций


# ================================================================ дно
def letters(text: str, h: float, w: float, line: float, gap: float) -> CrossSection:
    """Надпись одной линией, под стать логотипу. Буквы h × w."""
    arc = [(math.sin(t), math.cos(t)) for t in np.linspace(0, math.pi, 13)]

    def bowl(y0, y1):
        c, r = (y0 + y1) / 2, (y1 - y0) / 2
        return [(0, y1)] + [(1 - r * h / w + x * r * h / w, c + y * r) for x, y in arc] + [(0, y0)]
    schwa = [(0.5 + 0.5 * math.cos(a), 0.5 + 0.5 * math.sin(a)) for a in np.radians(np.linspace(148, -180, 40))] + [(1, 0.5)]
    G = {"Ә": [schwa], "Б": [[(0.92, 1), (0, 1), (0, 0)], bowl(0, 0.56)], "А": [[(0, 0), (0.5, 1), (1, 0)], [(0.18, 0.3), (0.82, 0.3)]],
         "Й": [[(0, 1), (0, 0), (1, 1), (1, 0)], [(0.28, 1.27), (0.4, 1.19), (0.6, 1.19), (0.72, 1.27)]], "Т": [[(0, 1), (1, 1)], [(0.5, 1), (0.5, 0)]],
         "Е": [[(0.92, 1), (0, 1), (0, 0), (0.92, 0)], [(0, 0.52), (0.8, 0.52)]], "Р": [[(0, 0), (0, 1)], bowl(0.42, 1)],
         "К": [[(0, 0), (0, 1)], [(0.95, 1), (0, 0.42)], [(0.3, 0.6), (1, 0)]]}
    G["С"] = [[(0.5 + 0.5 * math.cos(a), 0.5 + 0.5 * math.sin(a)) for a in np.radians(np.linspace(42, 318, 34))]]
    G["Н"] = [[(0, 0), (0, 1)], [(1, 0), (1, 1)], [(0, 0.5), (1, 0.5)]]
    ring = [(0.5 + 0.5 * math.cos(a), 0.5 + 0.5 * math.sin(a)) for a in np.linspace(0, 2 * math.pi, 48)]
    G |= {"Ө": [ring, [(0.03, 0.5), (0.97, 0.5)]], "Л": [[(0, 0), (0.28, 1), (1, 1), (1, 0)]], "М": [[(0, 0), (0, 1), (0.5, 0.3), (1, 1), (1, 0)]],
          "Ы": [[(0, 1), (0, 0)], [(a * 0.56, b) for a, b in bowl(0, 0.56)], [(1, 0), (1, 1)]]}
    wide = {"Ы": 1.5, "М": 1.2}
    out, x = [], 0.0
    for c in text:
        q = w * wide.get(c, 1)
        out += [stroke([(x + a * q, b * h) for a, b in s], line) for s in G[c]]
        x += q + gap
    return union2(out).translate((-(x - gap) / 2, 0))


def logo(w: float, line: float) -> CrossSection:
    cs = CrossSection([np.array(c) * w for c in json.loads((Path(__file__).parent / "rever_logo.json").read_text())], FillRule.EvenOdd)
    return cs.offset((line - 0.0127 * w) / 2, JoinType.Miter)


def bottom(word: str = "БӘЙТЕРЕК") -> Manifold:
    """Гравировка дна: канавки 0,85–0,95 мм, сверху двускатный свод. Рисунок зеркальный: читается снизу."""
    h, line = 6.5, 0.75                                       # высота букв одна у надписи и логотипа; мельче сопло 0,4 перемычки не возьмёт
    lg = logo(1.0, 0.0127)
    b = lg.bounds()
    cs = letters(word, h, 3.85, line, 1.4).translate((0, 0.8))
    cs += logo(h / (b[3] - b[1]), line).translate((0, -10.8))
    horns = catalog("0095", 15.5, 9.6, 11.2, bold=0, line=0.75, gap=0.65)
    cs += max(horns.decompose(), key=lambda c: c.area()) + catalog("0181", 11.5, 6.6, -20.4, bold=0, line=0.75, gap=0.65)
    cs += disc(0, 0, 36.0, 180) - disc(0, 0, 35.1, 180)
    cs += poly([(-11, -2.4), (11, -2.4), (11, -1.6), (-11, -1.6)])
    cs = cs.mirror((0, 1)).simplify(0.01)                     # верх надписи к лестнице: читается, если наклонить статуэтку лицом к себе
    out = [cs.extrude(1.4).translate((0, 0, -1.0))]
    for i in range(1, 14):
        c = cs.offset(-0.13 * i, RND).simplify(0.01)
        if c.area() < 0.05:
            break
        out.append(c.extrude(0.13).translate((0, 0, 0.4 + 0.12 * (i - 1))))
    return Manifold.batch_boolean(out, OpType.Add)


# ================================================================ сборка
def build() -> tuple[Manifold, Manifold, Manifold]:
    """Башня, шар со шпилем и основание, все в собранном положении; дно основания на −DROP."""
    z_solid, z_ring = zy(620), zy(328)
    body = ring_solid([(0, BASE - 0.5), (SHAFT, BASE - 0.5), (SHAFT, SEAT - (SEAT_R - SHAFT) * 1.05), (SEAT_R, SEAT), (0, SEAT)], 96) + peg() - slot()
    # ---------------------------------------------------- корни, ствол с каннелюрами и окошками
    z = np.linspace(BASE, z_solid, 80)
    out = [(float(rad(q)), float(q)) for q in z]
    inn = [(max(float(rad(q)) - T, SHAFT - 0.3), float(q)) for q in z]
    shell = ring_solid(out + inn[::-1], 192)
    gap = strip([(zy(1228), 0), (zy(975), 0)], [(zy(1228), 3.0 * S), (zy(1000), 1.1), (zy(975), 0.15)])
    shell -= around(wrap(gap, -T - 1, 1.5), 0.5)
    zf = zy(950)                                             # желобки начинаются выше проёмов: детали не накладываются
    flute = strip([(zf, 0), (z_solid + 1, 0)], [(zf, 0.3), (zf + 1.0, 2.1 * S), (z_solid + 1, 2.1 * S)])
    shell -= around(wrap(flute, -0.6, 1.0), 0.5)
    rows = []
    for q in np.linspace(zy(850), zy(640), 9):
        e = 1.35 * S / 2 / rad(q) * 10                       # заметно уже желобка (2,1 мм): стенки не накладываются
        rows.append(poly([(-e, q - 1.2 * S), (e, q - 1.2 * S), (e, q + 1.2 * S), (-e, q + 1.2 * S)]))
    shell -= around(wrap(union2(rows), -1.5, 1.0), 0.5)
    e = 1.8 * S / 2 / rad(BASE) * 10                             # стеклянный вестибюль: проёмы между стойками
    door = poly([(-e, BASE), (e, BASE), (e, BASE + 2.3 * S), (-e, BASE + 2.3 * S)])
    shell -= around(wrap(door, -1.0, 1.0), 0.5)
    # ---------------------------------------------------- решётка: рёбра выступают, раскосы и пояса в глубине
    z0 = z_solid - 1.5
    ribs = lattice(z0, z_ring + 2.3, [(z0, 0, z_ring + 2.3, 0, 1.8 * S)], [])
    lines = [(z0, 0, z_ring + 2.6, 0, 1.9 * S), (zy(545), 0, z_ring, 0.5, 1.5 * S), (zy(545), 0, z_ring, -0.5, 1.5 * S)]
    hoops = [(zy(562), 1.1), (zy(478), 1.1), (zy(400), 1.1), (z_ring, 2.6)]
    body += shell + around(wrap(lattice(z0, z_ring + 2.6, lines, hoops), -T, -PROUD)) + around(wrap(ribs, -T, 0))
    # ---------------------------------------------------- корона: 16 острых копий и кольцо-площадка под шаром
    zb, tip = z_ring + 2.5, zy(206)                          # острия на уровне середины шара, как на башне: шар открыт
    h, w0 = tip - zb, 0.33
    legs = [(zb, w0, tip, 0.02, 1.35 * S), (zb, -w0, tip, -0.02, 1.35 * S), (zb, 0, zb + 0.36 * h, 0, 1.2 * S)]
    bars = [(zb + 0.36 * h, 1.1), (zb + 0.70 * h, 0.4 * h)]              # кончик сплошной: просвет там мельче сопла
    half = lambda zz, x: w0 * P * rad(zz) * (1 - (zz - zb) / h) + 0.62 - np.abs(x)  # noqa: E731
    crown = around(wrap(lattice(zb, tip, legs, bars, half), -T, -PROUD))
    q = float(rad(tip)) - PROUD
    body += crown - ring_solid([(q - 0.35, tip + 0.1), (q - 8, tip - 7.55), (q - 8, tip + 3), (q - 0.35, tip + 3)], 192)      # остриё
    rr = float(rad(z_ring + 1.3))
    body += ring_solid([(rr - 2.2, z_ring + 1.2), (rr - 0.6, z_ring + 1.2), (rr + 1.5, z_ring + 3.4), (rr + 1.5, z_ring + 4.0), (rr + 1.2, z_ring + 4.3), (rr - 2.2, z_ring + 4.3)], 192)
    # шар проходит внутрь сверху с зазором 0,6 мм
    body -= envelope(0.6) - Manifold.cylinder(60, SEAT_R + 2, SEAT_R + 2, 64).translate((0, 0, SEAT - 5))
    # восемь косынок держат корону изнутри: растут от ствола под 45°
    ro = float(rad(z_ring)) - T + 0.4
    web = poly([(SHAFT - 1, z_ring - (ro + 0.5 - SHAFT + 1) * 1.05), (ro + 0.5, z_ring), (ro + 0.5, z_ring + 1.6), (SHAFT - 1, z_ring + 1.6)])
    web = web.extrude(1.8).translate((0, 0, -0.9)).rotate((90, 0, 0)) - envelope(0.45)
    body += around(web, -2, 8)
    return tidy(body.rotate((0, 0, 180 / N)) + plug(), 0.005), tidy(ball_part().rotate((0, 0, 180 / N)), 0.005), tidy(pedestal().translate((0, 0, -DROP)), 0.005)


def remesh(m: Manifold, size: float = 1.6) -> trimesh.Trimesh:
    """Ровные треугольники вместо иголок, которые оставляют булевы операции: просмотрщики сглаживают такую сетку чисто.
    Кромки острее 25° сохраняются, отклонение формы до 0,03 мм."""
    import tempfile

    import pymeshlab as pm
    with tempfile.TemporaryDirectory() as d:
        to_trimesh(m, reduce=False).export(d + "/a.stl")
        for weld in (0.0005, 0.002, 0.0001, 0.005):          # при неудачном пороге слипаются соседние вершины — берём следующий
            s = pm.MeshSet()
            s.load_new_mesh(d + "/a.stl")
            s.meshing_merge_close_vertices(threshold=pm.PureValue(weld))
            s.meshing_isotropic_explicit_remeshing(iterations=6, adaptive=False, targetlen=pm.PureValue(size), featuredeg=25, checksurfdist=True,
                                                   maxsurfdist=pm.PureValue(0.03), reprojectflag=True)
            s.save_current_mesh(d + "/b.stl")
            t = trimesh.load(d + "/b.stl")
            if t.is_watertight and len(t.split(only_watertight=False)) == 1:
                return t
    raise RuntimeError("сетка не замкнулась")


def solid(t: trimesh.Trimesh) -> Manifold:
    return Manifold(Mesh(t.vertices.astype(np.float32), t.faces.astype(np.uint32)))


def check(name: str, m: Manifold, z0: float = 0.1) -> None:
    t = to_trimesh(m, reduce=False)
    print(f"{name}: тел {len(m.decompose())}, замкнута {t.is_watertight}, {t.volume / 1000:.1f} см³, {len(t.faces)} гр., " + "×".join(f"{x:.1f}" for x in np.ptp(t.bounds, axis=0)) + " мм")
    prev, n, isl, worst = None, [], 0, 0.0
    for z in np.arange(z0, m.bounding_box()[5], 0.16):
        c = m.slice(float(z))
        if prev is not None:
            for p in (c - prev.offset(0.3, RND)).decompose():
                if p.area() > 0.3:
                    b = p.bounds()
                    n.append((round(float(z), 1), round(math.hypot((b[0] + b[2]) / 2, (b[1] + b[3]) / 2), 1)))
                    worst = max(worst, p.area())
            isl += sum((p ^ prev).is_empty() and p.area() > 0.05 for p in c.decompose())
        prev = c
    print(f"нависаний больше 0,3 мм за слой: {len(n)} {sorted(set(n))[:12]}, самое большое {worst:.2f} мм²; островов в воздухе: {isl}")


def check_fit(tower: Manifold, ball: Manifold) -> None:
    """Шар на месте не задевает башню; сверху вниз ему мешает только буртик защёлки."""
    print(f"собрано: пересечение {(tower ^ ball).volume():.3f} мм³, наименьший зазор у короны {tower.trim_by_plane((0, 0, 1), SEAT + 23).min_gap(ball, 5):.2f} мм")
    path = [(round(float(d), 1), round((tower ^ ball.translate((0, 0, d))).volume(), 2)) for d in np.arange(0, 40, 0.5)]
    print("по пути вниз мешает:", [q for q in path if q[1] > 0.01])


def check_plug(tower: Manifold, foot: Manifold) -> None:
    """Башня идёт в гнездо прямо вниз и так же выходит; мешать должен только буртик."""
    t = tower.trim_by_plane((0, 0, -1), -(BASE + 30))
    v = lambda d, a=0, x=0: round((t.rotate((0, 0, a)).translate((x, 0, d)) ^ foot).volume(), 2)  # noqa: E731
    print("башня вниз и вверх, мм:", [(d, v(d)) for d in (0, 0.1, 0.3, 0.6, 1, 2, 3, 5, 10, 15, 18, 20, 21, 22, 24)])
    stiff = tower.trim_by_plane((0, 0, -1), -(BASE + 3)).trim_by_plane((0, 0, 1), CLICK + 2.5)          # хвостовик без буртика: ничего не должен задевать
    print("хвостовик без буртика задевает, мм³:", round(max((stiff.translate((0, 0, d)) ^ foot).volume() for d in (0.3, 1, 3, 8, 15)), 3))
    print("поворот на 45°:", v(0, 45), " прокрутить, °:", [(a, v(0, a)) for a in (1, 2, 4)], " сдвиг 0,2 мм вбок:", v(0, 0, 0.2))


def forces() -> None:
    """Усилия защёлок, одинаковые в обе стороны (балочный расчёт, трение 0,3), при печати в размер, толще и тоньше на 0,1 мм."""
    out = lambda n, k: n * (k + 0.3) / (1 - 0.3 * k)  # noqa: E731
    for name, d in (("в размер", 0.0), ("толще", 1.0), ("тоньше", -1.0)):
        x, el, t, w = OVER + 0.1 * d, 16.0, 2.0 + 0.05 * d, 12.0
        n = 3 * 2300 * w * t ** 3 / 12 * x / el ** 3
        y, tp = 0.15 + 0.1 * d, 3.0 + 0.05 * d
        q = 3 * 2300 * 8.4 * tp ** 3 / 12 * y / CATCH ** 3
        print(f"{name}: башня {4 * out(n, SLOPE):.1f} Н, язычок гнётся на {150 * t * x / el ** 2:.2f} %; шар {2 * out(q, 1 / 3):.1f} Н, штырь {150 * tp * y / CATCH ** 2:.2f} %")


def bambu(out: Path, parts, together: bool = False, title: str = "Baiterek", process: dict | None = None) -> None:
    """Проект Bambu A2L: три детали статуэтки на трёх пластинах или, если together, все на одном столе."""
    from bambu_project import build as build_project
    from sulzer_pump import write_3mf
    spots = ((45.0, -30.0), (38.0, 52.0), (-60.0, 0.0)) if together else ((0.0, 0.0),) * 3           # между деталями не меньше 20 мм
    plate = lambda i: 1 if together else i + 1  # noqa: E731
    name = f"{title}_A2L_all" if together else f"{title}_A2L"
    write_3mf(out / "g.3mf", [(n, [(n, t)], (90.0 * i, 0.0)) for i, (n, t) in enumerate(parts)], title)
    spec = {"colors": ["#F3EFE3"], "bed": (330, 320), "bed_type": "Textured PEI Plate",
            "plate_names": {"1": "Статуэтка целиком"} if together else {str(i + 1): n for i, (n, _) in enumerate(parts)},
            "process_overrides": {"wall_loops": "3", "sparse_infill_density": "12%", "wall_generator": "arachne", "outer_wall_speed": "80",
                                  "enable_support": "0", "brim_type": "outer_only", "brim_width": "8", "seam_position": "back", **(process or {})},
            "objects": [{"name": n, "plate": plate(i), "offset": spots[i], "height": float(np.ptp(t.bounds[:, 2])), "parts": [{"name": n, "filament": 1}]}
                        for i, (n, t) in enumerate(parts)]}
    for p in build_project(out / "g.3mf", out / f"{name}.3mf", spec, os.environ["BAMBU_CLI"].split(), "Bambu Lab A2L 0.4 nozzle",
                           "0.16mm Standard @BBL A2L", "Bambu PLA Basic @BBL A2L 0.4 nozzle", sliced_dst=out / f"{name}.gcode.3mf"):
        print(f"{name}, пластина {p['plate']}: {p['time_s'] // 60} мин, {p['weight_g']} г, высота {p['max_z']} мм")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out", nargs="?", default=str(ROOT / "dist"))
    out = Path(ap.parse_args().out)
    out.mkdir(parents=True, exist_ok=True)
    parts = build()
    low = (BASE - PLUG, SEAT, -DROP)
    meshes = [(n, remesh(m.translate((0, 0, -z)), q)) for n, m, z, q in zip(("Башня", "Шар со шпилем", "Основание"), parts, low, (1.6, 1.2, 1.6))]
    flat = [solid(t) for _, t in meshes]                     # дальше проверяется ровно то, что пойдёт в файл
    tower, ball, foot = (m.translate((0, 0, z)) for m, z in zip(flat, low))
    for (n, t), m, f, z in zip(meshes, flat, ("tower", "ball", "base"), (0.1, 0.1, 1.2)):          # у основания ниже — гравировка дна
        t.export(out / f"baiterek_{f}.stl")
        check(n, m, z)
    check_fit(tower, ball)
    check_plug(tower, foot)
    forces()
    if os.environ.get("BAMBU_CLI"):
        bambu(out, meshes)
        bambu(out, meshes, together=True)


if __name__ == "__main__":
    main()
