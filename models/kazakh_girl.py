"""Фигурка «Девушка с книгой» (QyzARU 1944) для смоляного принтера Anycubic Photon Mono M7.

Исходник — скульптура Meshy (FBX/PLY/STL, одно замкнутое тело). Скрипт:
  * масштабирует девушку до 170 мм и ставит на постамент Ø 82,4 × 31 мм (в сборе 200,6 мм);
  * вешает на мочки серьги (треугольник с подвесками), сзади сращённые с косой, чтобы не отломились;
  * гравирует на обложке книги «Білімді қыз – білімді ұлт кепілі.» с орнаментом;
  * строит постамент: медальон «QyzARU 1944» с геральдическими лилиями, розетки, полосы с шариками,
    пояс «қошқар мүйіз» сверху и цепочку овалов снизу;
  * сохраняет цельную модель и полую (стенка 2,5 мм, сливные отверстия в дне).

Запуск:  python models/kazakh_girl.py <модель.fbx|.ply|.stl> [папка]
FBX читается через Blender (переменная BLENDER или blender в PATH).
"""
from __future__ import annotations

import math
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
import trimesh
from fontTools.pens.basePen import BasePen
from fontTools.ttLib import TTFont
from manifold3d import CrossSection, FillRule, JoinType, Manifold, Mesh, OpType

FONT = "/usr/share/fonts/truetype/liberation/LiberationSerif-Bold.ttf"

GIRL_H = 170.0          # высота девушки, мм
SINK = 0.4              # девушка утоплена в постамент
PED_H = 31.0            # высота постамента
PED_R = 41.2            # радиус постамента по низу (Ø 82,4)
TOP_R = 36.0            # верхняя площадка Ø 72 (запас ~4,5 мм вокруг подола)
WALL = 2.5              # стенка полой версии
SEG = 256


# ================================================================ 2D: кривые, штрихи, полигоны
def bezier(p0, p1, p2, p3, n: int = 24) -> np.ndarray:
    t = np.linspace(0, 1, n)[:, None]
    p0, p1, p2, p3 = map(np.asarray, (p0, p1, p2, p3))
    return (1 - t) ** 3 * p0 + 3 * (1 - t) ** 2 * t * p1 + 3 * (1 - t) * t ** 2 * p2 + t ** 3 * p3


def spiral(c, r0: float, r1: float, a0: float, turns: float, n: int = 60) -> np.ndarray:
    """Спираль от радиуса r0 к r1; turns > 0 — против часовой, < 0 — по часовой; a0 в градусах."""
    t = np.linspace(0, 1, n)
    a = math.radians(a0) + 2 * math.pi * turns * t
    r = r0 + (r1 - r0) * t
    return np.stack([c[0] + r * np.cos(a), c[1] + r * np.sin(a)], 1)


def circle_pts(c, r: float, n: int = 48) -> np.ndarray:
    a = np.linspace(0, 2 * math.pi, n, endpoint=False)
    return np.stack([c[0] + r * np.cos(a), c[1] + r * np.sin(a)], 1)


def poly(pts) -> CrossSection:
    pts = np.asarray(pts, dtype=float)
    cs = CrossSection([pts], FillRule.NonZero)
    if cs.area() <= 0:
        cs = CrossSection([pts[::-1]], FillRule.NonZero)
    return cs


def disc(c, r: float, n: int = 40) -> CrossSection:
    return poly(circle_pts(c, r, n))


def ring2d(c, r_out: float, r_in: float, n: int = 64) -> CrossSection:
    return disc(c, r_out, n) - disc(c, r_in, n)


def union(items) -> CrossSection:
    items = [i for i in items if not i.is_empty()]
    return CrossSection.batch_boolean(items, OpType.Add) if items else CrossSection()


def stroke(pts, w0: float, w1: float | None = None) -> CrossSection:
    """Штрих вдоль ломаной с круглыми концами; ширина меняется от w0 к w1 (сужение к концу завитка)."""
    pts = np.asarray(pts, dtype=float)
    w1 = w0 if w1 is None else w1
    n = len(pts)
    ws = np.linspace(w0, w1, n) / 2
    t = np.gradient(pts, axis=0)
    t /= np.linalg.norm(t, axis=1, keepdims=True) + 1e-12
    nrm = np.stack([-t[:, 1], t[:, 0]], 1)
    left = pts + nrm * ws[:, None]
    right = pts - nrm * ws[:, None]
    body = CrossSection([np.vstack([left, right[::-1]])], FillRule.NonZero)
    if body.area() < 0:
        body = CrossSection([np.vstack([left, right[::-1]])[::-1]], FillRule.NonZero)
    # самопересечения тела (крутой завиток) лечим объединением кусков
    pieces = [body, disc(pts[0], ws[0], 16), disc(pts[-1], ws[-1], 16)]
    step = max(1, n // 12)
    for i in range(0, n - 1, step):
        j = min(n - 1, i + step)
        seg = np.vstack([left[i:j + 1], right[i:j + 1][::-1]])
        pieces.append(poly(seg))
    return union(pieces)


def mirror_x(cs: CrossSection) -> CrossSection:
    return cs.mirror((1, 0))


def sym(cs: CrossSection) -> CrossSection:
    return cs + mirror_x(cs)


# ================================================================ текст
class _FlatPen(BasePen):
    def __init__(self, glyphset, tol: float = 8.0):
        super().__init__(glyphset)
        self.contours, self.cur, self.tol = [], [], tol

    def _moveTo(self, p):
        self.cur = [p]

    def _lineTo(self, p):
        self.cur.append(p)

    def _curveToOne(self, p1, p2, p3):
        p0 = self.cur[-1]
        for t in np.linspace(0, 1, 9)[1:]:
            self.cur.append(tuple(bezier(p0, p1, p2, p3, 9)[int(round(t * 8))]))

    def _qCurveToOne(self, p1, p2):
        p0 = self.cur[-1]
        for t in np.linspace(0, 1, 7)[1:]:
            self.cur.append(((1 - t) ** 2 * p0[0] + 2 * (1 - t) * t * p1[0] + t * t * p2[0],
                             (1 - t) ** 2 * p0[1] + 2 * (1 - t) * t * p1[1] + t * t * p2[1]))

    def _closePath(self):
        if len(self.cur) > 2:
            self.contours.append(self.cur)
        self.cur = []

    _endPath = _closePath


def text_cs(text: str, cap: float, font: str = FONT, tracking: float = 0.0, bold: float = 0.0) -> CrossSection:
    """Строка текста: базовая линия y=0, по центру x=0, высота заглавных = cap; bold — утолщение контура, мм."""
    f = TTFont(font)
    gs, cmap = f.getGlyphSet(), f.getBestCmap()
    capu = getattr(f["OS/2"], "sCapHeight", 0) or f["head"].unitsPerEm * 0.66
    k = cap / capu
    contours, x = [], 0.0
    for ch in text:
        name = cmap[ord(ch)]
        pen = _FlatPen(gs)
        gs[name].draw(pen)
        contours += [np.array([(x + px * k, py * k) for px, py in c]) for c in pen.contours]
        x += f["hmtx"][name][0] * k + tracking
    cs = CrossSection(contours, FillRule.NonZero)
    if bold:
        cs = cs.offset(bold, JoinType.Round)
    x0, _, x1, _ = cs.bounds()
    return cs.translate((-(x0 + x1) / 2, 0))


# ================================================================ орнаменты (2D)
def fleur(h: float) -> CrossSection:
    """Геральдическая лилия высотой h: низ на y=0, верх на y=h, по центру x=0."""
    up = np.vstack([bezier((0, 0.40), (-0.21, 0.55), (-0.15, 0.84), (0, 1.0)),
                    bezier((0, 1.0), (0.15, 0.84), (0.21, 0.55), (0, 0.40))[1:]])
    centre = poly(up)
    side = stroke(np.vstack([bezier((0.07, 0.40), (0.13, 0.62), (0.30, 0.80), (0.45, 0.70), 30),
                             bezier((0.45, 0.70), (0.58, 0.62), (0.55, 0.44), (0.44, 0.47), 20)[1:]]), 0.17, 0.05)
    band = poly([(-0.24, 0.31), (0.24, 0.31), (0.24, 0.40), (-0.24, 0.40)])
    low = poly(np.vstack([bezier((0, 0.31), (-0.10, 0.25), (-0.06, 0.10), (0, 0.0)),
                          bezier((0, 0.0), (0.06, 0.10), (0.10, 0.25), (0, 0.31))[1:]]))
    lowside = stroke(bezier((0.05, 0.31), (0.20, 0.30), (0.30, 0.16), (0.21, 0.09), 20), 0.10, 0.04)
    cs = union([centre, sym(side), band, low, sym(lowside)])
    return cs.scale((h, h))


def rosette(d: float) -> CrossSection:
    """Розетка из четырёх лепестков-сердечек и четырёх острых листиков, диаметр d."""
    petals, leaves = [], []
    for k in range(4):
        petal = poly(np.vstack([bezier((0.18, 0), (0.30, 0.30), (0.95, 0.42), (0.98, 0.0), 24),
                                bezier((0.98, 0.0), (0.95, -0.42), (0.30, -0.30), (0.18, 0), 24)[1:]]))
        petal = petal - disc((1.02, 0), 0.16)                     # выемка — «сердечко»
        petals.append(petal.rotate(90 * k))
        leaf = poly(np.vstack([bezier((0.30, 0), (0.45, 0.10), (0.70, 0.07), (0.86, 0), 16),
                               bezier((0.86, 0), (0.70, -0.07), (0.45, -0.10), (0.30, 0), 16)[1:]]))
        leaves.append(leaf.rotate(90 * k + 45))
    cs = union(petals + leaves) - disc((0, 0), 0.26)
    cs = cs + ring2d((0, 0), 0.24, 0.17) + disc((0, 0), 0.11)
    return cs.scale((d / 2, d / 2))


def ram_horn(h: float, lw: float = 0.16) -> CrossSection:
    """«Қошқар мүйіз»: стебель и два рога, закрученных вниз. Низ y=0, высота h, ширина ≈ 2h."""
    arm = spiral((0.46, 0.55), 0.42, 0.08, 180, -1.15, 70)
    foot = spiral((0.24, 0.13), 0.20, 0.05, 180, 0.9, 40)
    stem = np.array([(0, 0.0), (0, 0.6)])
    cs = union([stroke(arm, lw * 1.15, lw * 0.6), stroke(foot, lw * 0.9, lw * 0.5)])
    cs = sym(cs) + stroke(stem, lw)
    cs = cs + poly([(0, 0.62), (0.07, 0.72), (0, 0.84), (-0.07, 0.72)])   # ромбик над стеблем
    return cs.scale((h, h))


def oval_link(w: float, h: float, lw: float) -> CrossSection:
    o = poly(np.stack([w / 2 * np.cos(np.linspace(0, 2 * math.pi, 48, endpoint=False)),
                       h / 2 * np.sin(np.linspace(0, 2 * math.pi, 48, endpoint=False))], 1))
    inner = o.offset(-lw, JoinType.Round)
    return (o - inner) + disc((0, 0), min(w, h) * 0.17)


def scroll(w: float, lw: float) -> CrossSection:
    """Завиток (правый): от центра вдоль низа наружу и вверх, спираль внутрь. Ширина ≈ w, низ y≈0."""
    a = bezier((0.0, 0.05), (0.35, -0.02), (0.78, 0.02), (0.86, 0.32), 24)
    c = (0.66, 0.34)
    r0 = math.hypot(0.86 - c[0], 0.32 - c[1])
    s = spiral(c, r0, 0.05, math.degrees(math.atan2(0.32 - c[1], 0.86 - c[0])), 0.95, 40)
    return stroke(np.vstack([a, s[1:]]), lw / w, lw / w * 0.6).scale((w, w))


def book_ornament(w: float, lw: float) -> CrossSection:
    """Орнамент для книги: лилия в центре, по бокам завитки и точки (как на образце)."""
    h = w * 0.42
    f = fleur(h).translate((0, -h * 0.05))
    sc = scroll(w * 0.36, lw).translate((h * 0.30, h * 0.05))
    dot = disc((w * 0.47, h * 0.12), lw * 0.75)
    return union([f, sym(sc), sym(dot)])


# ================================================================ превью 2D
def preview(cs: CrossSection, path: str, px_per_mm: float = 60.0) -> None:
    """Чёрно-белая картинка 2D-рисунка (для проверки орнаментов: python … --ornaments <папка>)."""
    from PIL import Image, ImageDraw
    x0, y0, x1, y1 = cs.bounds()
    W, H = int((x1 - x0) * px_per_mm) + 20, int((y1 - y0) * px_per_mm) + 20
    img = Image.new("L", (W, H), 0)
    for p in cs.to_polygons():
        tmp = Image.new("L", (W, H), 0)
        ImageDraw.Draw(tmp).polygon([((x - x0) * px_per_mm + 10, (y1 - y) * px_per_mm + 10) for x, y in p], fill=255)
        img = Image.fromarray(np.asarray(img) ^ np.asarray(tmp))
    Image.fromarray(255 - np.asarray(img)).save(path)


# ================================================================ 3D: рельеф, обёртка на цилиндр
def pillow(cs: CrossSection, h: float, d: float, n: int = 4, base: float = 0.3) -> Manifold:
    """Рельеф высотой h со скруглённой кромкой (ширина скругления d): ступеньки по четверти окружности.
    Низ уходит на base ниже нуля — чтобы рельеф врос в поверхность. Слои внахлёст и без общих плоскостей:
    совпадающие грани при объединении дают вырожденные треугольники, которые ломают STL."""
    parts = []
    z_prev = -base
    for k in range(1, n + 1):
        inset = d * (k - 1) / n
        z = h * math.sqrt(max(0.0, 1 - (1 - k / n) ** 2))
        c = cs.offset(-inset, JoinType.Round) if inset > 0 else cs
        if c.is_empty() or c.area() < 1e-4:
            break
        z0 = -base if k == 1 else z_prev - 0.03
        parts.append(Manifold.extrude(c, z - z0).translate((0, 0, z0)))
        z_prev = z
    return Manifold.batch_boolean(parts, OpType.Add)


def to_wall(m: Manifold) -> Manifold:
    """Плоский рельеф (2D x,y; высота по z) → стенка: x вдоль, y 2D → высота Z, высота рельефа → наружу (+Y)."""
    return m.mirror((0, 1, 0)).rotate((-90, 0, 0))


def wrap(flat: Manifold, R: float, theta: float = 0.0, z0: float = 0.0, edge: float = 0.45) -> Manifold:
    """Стенку (x — дуга по окружности, y — наружу от поверхности, z — высота) наворачиваем на цилиндр радиуса R.
    theta = 0 — спереди (−Y), положительные углы — вправо, если смотреть спереди."""
    flat = flat.refine_to_length(edge)
    t0 = math.radians(theta)

    def warp(v):
        v = np.asarray(v, dtype=float)
        a = t0 + v[:, 0] / R
        rho = R + v[:, 1]
        return np.stack([rho * np.sin(a), -rho * np.cos(a), v[:, 2] + z0], 1)
    return flat.warp_batch(warp)


def relief_on_cyl(cs: CrossSection, R: float, theta: float, zc: float, h: float, d: float, n: int = 4,
                  base: float = 0.3) -> Manifold:
    """2D-рисунок (x — по дуге, y — вверх) выпуклым рельефом на цилиндре, центр рисунка на высоте zc.
    У рельефов, которые накладываются друг на друга, base должен различаться (иначе совпадут донышки)."""
    return wrap(to_wall(pillow(cs, h, d, n, base)), R, theta, zc)


def engrave_on_cyl(cs: CrossSection, R: float, theta: float, zc: float, depth: float) -> Manifold:
    """Резец для гравировки 2D-рисунка в цилиндр (вычитать)."""
    cut = Manifold.extrude(cs, depth + 1.5).translate((0, 0, -depth))
    return wrap(to_wall(cut), R, theta, zc, 0.35)


def sphere(c, r: float, seg: int = 24) -> Manifold:
    return Manifold.sphere(r, seg).translate(tuple(c))


# ================================================================ постамент
def pedestal_profile() -> CrossSection:
    """Сечение постамента (x — радиус, y — высота) для вращения."""
    def arc(c, r, a0, a1, n=10):
        a = np.radians(np.linspace(a0, a1, n))
        return [(c[0] + r * math.cos(t), c[1] + r * math.sin(t)) for t in a]
    pts = [(0, 0), (40.7, 0), (41.2, 0.5), (41.2, 1.3)]
    pts += arc((40.4, 1.3), 0.8, 0, 90, 8)[1:]                  # скругление цоколя
    pts += [(40.2, 2.1), (40.2, 5.2)]
    pts += arc((40.2, 5.9), 0.7, -90, 90, 12)                   # нижний валик
    pts += [(39.4, 6.6), (39.4, 6.9), (38.8, 7.1), (38.8, 26.1), (39.4, 26.3), (39.4, 26.6)]
    pts += arc((39.4, 27.1), 0.5, -90, 90, 10)                  # верхний валик
    pts += [(37.8, 27.6), (37.8, 29.8), (37.3, 30.2), (36.2, 30.2), (36.0, 30.4), (36.0, 30.6), (35.6, 31.0), (0, 31.0)]
    return CrossSection([np.array(pts)], FillRule.NonZero)


MEDALLION = ("QyzARU", "1944")
DRUM_R = 38.8
DRUM_ZC = 16.6
LOW_BAND = (40.2, 3.65)    # радиус и центр нижнего пояса (овалы)
TOP_BAND = (37.8, 28.7)    # верхний пояс (қошқар мүйіз)


def pedestal() -> tuple[Manifold, Manifold]:
    """Постамент и резец надписи медальона. Возвращает (тело, резец)."""
    body = Manifold.revolve(pedestal_profile(), SEG)
    reliefs = []
    # нижний пояс: цепочка овалов с точкой
    n = 64
    link = oval_link(3.0, 2.6, 0.42)
    for k in range(n):
        reliefs.append(relief_on_cyl(link, LOW_BAND[0], 360 * k / n, LOW_BAND[1], 0.5, 0.15, 3))
    # верхний пояс: бараньи рога
    n = 48
    horn = ram_horn(1.9, 0.17)
    _, y0, _, y1 = horn.bounds()
    horn = horn.translate((0, -(y0 + y1) / 2))
    for k in range(n):
        reliefs.append(relief_on_cyl(horn, TOP_BAND[0], 360 * (k + 0.5) / n, TOP_BAND[1], 0.45, 0.12, 3))
    # медальон спереди: кольцо, лилии сверху/снизу/по бокам
    ring_r = 7.0
    reliefs.append(relief_on_cyl(ring2d((0, 0), ring_r, ring_r - 1.25, 96), DRUM_R, 0, DRUM_ZC, 1.0, 0.5, 5, base=0.36))
    fl = fleur(2.8)                       # острия лилий не доходят до фасок валиков (касание → дефект сетки)
    reliefs.append(relief_on_cyl(fl.translate((0, ring_r - 0.45)), DRUM_R, 0, DRUM_ZC, 0.9, 0.3, 4, base=0.31))
    reliefs.append(relief_on_cyl(fl.rotate(180).translate((0, -(ring_r - 0.45))), DRUM_R, 0, DRUM_ZC, 0.9, 0.3, 4, base=0.31))
    small = fleur(2.6)
    reliefs.append(relief_on_cyl(small.rotate(-90).translate((ring_r - 0.3, 0)), DRUM_R, 0, DRUM_ZC, 0.8, 0.25, 4, base=0.26))
    reliefs.append(relief_on_cyl(small.rotate(90).translate((-(ring_r - 0.3), 0)), DRUM_R, 0, DRUM_ZC, 0.8, 0.25, 4, base=0.26))
    # розетки
    ros = rosette(10.0)
    for th in (60, 120, 180, -120, -60):
        reliefs.append(relief_on_cyl(ros, DRUM_R, th, DRUM_ZC, 0.9, 0.3, 4))
    # полосы с шариками на концах (между медальоном и розетками)
    arc_per_deg = DRUM_R * math.pi / 180
    segs = [(9.6, 60 * arc_per_deg - 6.4), (60 * arc_per_deg + 6.4, 120 * arc_per_deg - 6.4),
            (120 * arc_per_deg + 6.4, 180 * arc_per_deg - 6.4)]
    for zline in (DRUM_ZC - 5.6, DRUM_ZC + 5.6):
        for s0, s1 in segs:
            for sgn in (1, -1):
                rod = Manifold.cylinder(s1 - s0, 0.42, 0.42, 16).rotate((0, 90, 0)).translate((s0, 0, 0))
                rod = rod + sphere((s0, 0, 0), 0.75, 20) + sphere((s1, 0, 0), 0.75, 20)
                rod = rod.translate((0, 0.0, 0))
                if sgn < 0:
                    rod = rod.mirror((1, 0, 0))
                reliefs.append(wrap(rod, DRUM_R - 0.15, 0, zline, 0.6))
    body = Manifold.batch_boolean([body] + reliefs, OpType.Add)
    # надпись медальона (гравировка): две строки внутри кольца
    cutter = engrave_on_cyl(medallion_text(ring_r - 1.25 - 0.4), DRUM_R, 0, DRUM_ZC, 0.5)
    return body, cutter


def medallion_text(limit: float, lines: tuple[str, str] = MEDALLION, cap: float = 1.9, gap: float = 0.55) -> CrossSection:
    """Две строки по центру круга радиуса limit. Если первая не влезает — буквы сужаются по ширине
    (не ниже 75 %), высота остаётся крупной."""
    t1, t2 = text_cs(lines[0], cap, bold=0.05), text_cs(lines[1], cap, bold=0.05)
    _, y0, _, y1 = t1.bounds()
    _, c0, _, c1 = t2.bounds()
    b1 = 0.3                                                  # базовая линия первой строки над центром
    b2 = b1 + y0 - gap - c1
    t1, t2 = t1.translate((0, b1)), t2.translate((0, b2))

    def fits(k: float) -> bool:
        return all(math.hypot(abs(x) * k, y) <= limit for t in (t1, t2) for poly_ in t.to_polygons() for x, y in poly_)
    k = 1.0
    while not fits(k) and k > 0.75:
        k -= 0.01
    print(f"   медальон: «{lines[0]} / {lines[1]}», заглавные {cap} мм, ширина букв {k * 100:.0f} %")
    return (t1 + t2).scale((k, 1.0))


# ================================================================ серьга
def earring_local() -> Manifold:
    """Серьга в своих координатах: u — поперёк, v — вверх (колечко в начале координат), w — наружу.
    Тыльная сторона w=0; за ней «подложка» на 1,4 мм назад — срастается с косой."""
    outer = poly([(0, -0.95), (2.45, -5.0), (-2.45, -5.0)]).offset(-0.35, JoinType.Round).offset(0.35, JoinType.Round)
    frame = outer - outer.offset(-0.45, JoinType.Round)
    inner = outer.offset(-0.3, JoinType.Round)
    bar = poly([(-3, -4.35), (3, -4.35), (3, -4.02), (-3, -4.02)]) ^ inner
    heart = sym(stroke(np.vstack([bezier((0, -4.05), (-0.95, -3.35), (-1.05, -2.30), (-0.38, -2.22), 20),
                                  bezier((-0.38, -2.22), (-0.12, -2.20), (0, -2.45), (0, -2.70), 10)[1:]]), 0.32))
    apex = disc((0, -1.75), 0.26)
    loop = ring2d((0, -0.15), 0.62, 0.30, 40)
    neck = stroke(np.array([(0, -0.62), (0, -1.55)]), 0.36)          # перемычка колечко → вершина треугольника
    flat = union([frame, bar, heart, apex, loop, neck])
    xs, ext = (-1.85, 0.0, 1.85), (0.0, 0.85, 0.0)
    stems, beads = [], []
    for x, e in zip(xs, ext):
        y = -5.0 - e
        stems.append(stroke(np.array([(x, -4.62), (x, y - 2.6)]), 0.32))   # начало внутри рамки, не по касательной
        for dy, r in ((0.45, 0.30), (1.12, 0.42), (1.80, 0.30)):
            beads.append(((x, y - dy), r))
        beads.append(((x, y - 2.70), 0.55))
    m = pillow(flat, 0.55, 0.18, 3, base=0.0)
    m = m + Manifold.extrude(union(stems), 0.34).translate((0, 0, -0.02))
    for (x, y), r in beads:
        m = m + sphere((x, y, r * 0.72), r, 20)
    # капли: шарик + конус вверх
    for x, e in zip(xs, ext):
        yc = -5.0 - e - 2.70
        cone = Manifold.cylinder(0.85, 0.50, 0.0, 20).rotate((-90, 0, 0)).translate((x, yc + 0.1, 0.40))
        m = m + cone
    sil = union([flat, union(stems)] + [disc(c, r * 0.8) for c, r in beads])
    backing = Manifold.extrude(sil, 1.43).translate((0, 0, -1.4))      # внахлёст с пластиной, без общей плоскости
    return m + backing


def place_earring(girl: trimesh.Trimesh, ring_c: np.ndarray, side: int) -> Manifold:
    """Подбирает наклон плоскости серьги так, чтобы она легла на косу, и переносит её на место.
    side = −1 — правое ухо (x < 0), +1 — левое."""
    best = None
    pts2d = [(u, v) for v in np.arange(-1.6, -8.6, -0.5) for u in np.arange(-2.2, 2.21, 0.55)
             if abs(u) <= 2.45 * (-(v + 0.95) / 4.05) + 0.4]
    pts2d = np.array(pts2d)
    for tilt in np.arange(0, 41, 2.0):
        for yaw in np.arange(0, 61, 3.0):
            t, y = math.radians(tilt), math.radians(yaw)
            N = np.array([side * math.cos(t) * math.cos(y), -math.cos(t) * math.sin(y) * 1.0, math.sin(t)])
            N /= np.linalg.norm(N)
            V = np.array([0, 0, 1.0]) - N[2] * N
            V /= np.linalg.norm(V)
            U = np.cross(V, N)
            P = ring_c + np.outer(pts2d[:, 0], U) + np.outer(pts2d[:, 1], V)
            orig = P + N * 6.0
            loc, ri, _ = girl.ray.intersects_location(orig, np.tile(-N, (len(P), 1)), multiple_hits=False)
            h = np.full(len(P), -9.0)
            h[ri] = 6.0 - np.linalg.norm(loc - orig[ri], axis=1)     # >0 — поверхность выше тыла серьги
            off = max(0.0, h.max() - 0.25)                           # тыл не должен уходить в косу глубже 0,25 мм
            gap = off - h
            # прилегание к косе + не отходить от мочки + повернуть лицом к зрителю (как на концепте)
            score = np.mean(np.minimum(gap, 3.0)) + 0.6 * off - 0.012 * min(yaw, 45)
            if best is None or score < best[0]:
                best = (score, tilt, yaw, off, N, U, V, np.mean(gap < 1.4))
    score, tilt, yaw, off, N, U, V, frac = best
    print(f"   серьга {'правая' if side < 0 else 'левая'}: наклон {tilt:.0f}°, поворот {yaw:.0f}°, "
          f"отступ {off:.2f} мм, прилегает {frac * 100:.0f}% площади")
    m = earring_local()
    o = ring_c + N * off
    M = np.column_stack([U, V, N, o])                                 # 3×4: локальные (u, v, w) → мир
    m = m.transform(M)
    if off > 0.2:                                                      # колечко отошло от мочки — дужка в мочку
        a, b = ring_c + V * 0.47 - N * 0.6, o + V * 0.47 + N * 0.2
        L = np.linalg.norm(b - a)
        d = (b - a) / L
        rod = Manifold.cylinder(L, 0.24, 0.24, 16)
        ax = np.cross([0, 0, 1], d)
        ang = math.degrees(math.acos(np.clip(d[2], -1, 1)))
        R3 = trimesh.transformations.rotation_matrix(math.radians(ang), ax if np.linalg.norm(ax) > 1e-9 else [1, 0, 0])
        m = m + rod.transform(np.column_stack([R3[:3, :3], a]))
    return m


# ================================================================ книга
def book_cutter(y_face: float, x0: float, x1: float, z0: float, z1: float, depth: float = 0.32) -> Manifold:
    """Гравировка обложки (плоскость y = y_face, обращена к −Y): рамка, орнаменты, три строки текста."""
    w = x1 - x0
    xc = (x0 + x1) / 2
    lw = 0.22
    inset = 0.55
    lines = []
    # рамка: слева, справа, сверху (снизу её закрывают руки)
    L, Rr, T, B = x0 + inset, x1 - inset, z1 - inset, z0 + 0.9
    lines.append(stroke(np.array([(L, B), (L, T), (Rr, T), (Rr, B)]), lw))
    # орнаменты сверху и снизу, текст — посередине между ними
    top = book_ornament(2.7 / 0.42, 0.25)
    _, oy0, _, oy1 = top.bounds()
    top = top.translate((xc, T - 0.75 - oy1))
    bot = book_ornament(2.3 / 0.42, 0.24).rotate(180)
    _, by0, _, by1 = bot.bounds()
    bot = bot.translate((xc, B + 0.7 - by0))
    cap = 1.28
    pitch = cap * 1.55
    texts = ["Білімді қыз –", "білімді ұлт", "кепілі."]
    room_top, room_bot = top.bounds()[1], bot.bounds()[3]
    block = cap + 2 * pitch                                   # от верха 1-й строки до базовой линии 3-й
    t_top = (room_top + room_bot) / 2 + block / 2 - cap       # базовая линия первой строки
    tl = [text_cs(t, cap, bold=0.04).translate((xc, t_top - i * pitch)) for i, t in enumerate(texts)]
    cs = union(lines + [top, bot] + tl)
    print(f"   книга: обложка {w:.1f} × {z1 - z0:.1f} мм, заглавные {cap} мм, строка {tl[0].bounds()[2] - tl[0].bounds()[0]:.1f} мм; "
          f"зазоры: орнамент–текст {room_top - (t_top + cap):.2f} / {tl[2].bounds()[1] - room_bot:.2f} мм")
    cut = Manifold.extrude(cs.mirror((0, 1)), depth + 1.0).rotate((-90, 0, 0))     # 2D y → Z, выдавливание → +Y
    return cut.translate((0, y_face - 1.0, 0))


# ================================================================ полая версия
def hollow(model: Manifold, wall: float = WALL, pitch: float = 0.4, holes=((-12.0, 0.0), (12.0, 0.0)),
           hole_d: float = 3.5) -> tuple[Manifold, dict]:
    """Полость на расстоянии wall от поверхности (сетка вокселей + изоповерхность), только связная с дном;
    отдельные «карманы» не делаем (в них осталась бы жидкая смола). Сливные отверстия — в дне постамента."""
    from PIL import Image, ImageDraw
    from scipy import ndimage
    from skimage.measure import marching_cubes

    x0, y0, z0, x1, y1, z1 = model.bounding_box()
    pad = 2
    nx, ny, nz = (int(math.ceil((b - a) / pitch)) + 2 * pad for a, b in ((x0, x1), (y0, y1), (z0, z1)))
    ox, oy, oz = x0 - pad * pitch, y0 - pad * pitch, z0 - pad * pitch
    inside = np.zeros((nx, ny, nz), dtype=bool)
    for k in range(nz):
        z = oz + (k + 0.5) * pitch
        if z <= z0 or z >= z1:
            continue
        img = np.zeros((ny, nx), dtype=bool)
        for poly_ in model.slice(z).to_polygons():
            im = Image.new("1", (nx, ny), 0)
            ImageDraw.Draw(im).polygon([((px - ox) / pitch - 0.5, (py - oy) / pitch - 0.5) for px, py in poly_], fill=1)
            img ^= np.asarray(im, dtype=bool)
        inside[:, :, k] = img.T
    dist = ndimage.distance_transform_edt(inside) * pitch
    cav = dist > wall
    lab, n = ndimage.label(cav)
    if n == 0:
        return model, {"cavity_cm3": 0}
    sizes = ndimage.sum(cav, lab, range(1, n + 1))
    # связная с дном полость: та, что содержит точку над первым отверстием на высоте стенки
    i0 = int((holes[0][0] - ox) / pitch)
    j0 = int((holes[0][1] - oy) / pitch)
    col = lab[i0, j0, :]
    keep = int(col[col > 0][0]) if (col > 0).any() else int(np.argmax(sizes)) + 1
    lost = float(sizes.sum() - sizes[keep - 1]) * pitch ** 3 / 1000
    mask = lab == keep
    # потолок полости под верхом постамента (кольцо вокруг подола) печатался бы «в воздух»:
    # сверху вниз полость может расширяться не больше чем на воксель за слой — скос 45°
    k_top = int((PED_H + 1.0 - oz) / pitch)
    ring = ndimage.generate_binary_structure(2, 2)
    for k in range(k_top - 1, -1, -1):
        mask[:, :, k] &= ndimage.binary_dilation(mask[:, :, k + 1], structure=ring)
    field = np.where(mask, dist, np.minimum(dist, wall * 0.5))
    field = ndimage.gaussian_filter(field, 0.8)
    verts, faces, _, _ = marching_cubes(field, level=wall, spacing=(pitch, pitch, pitch))
    verts += np.array([ox, oy, oz]) + pitch / 2
    cavity = trimesh.Trimesh(verts, faces, process=True)
    try:
        import fast_simplification
        v2, f2 = fast_simplification.simplify(cavity.vertices, cavity.faces, target_reduction=0.75)
        simp = trimesh.Trimesh(v2, f2, process=True)
        if simp.is_watertight:
            cavity = simp
    except ImportError:
        pass
    if cavity.volume < 0:
        cavity.invert()
    cav_m = to_manifold(cavity)
    parts = [cav_m]
    for hx, hy in holes:
        parts.append(Manifold.cylinder(wall + 3.0, hole_d / 2, hole_d / 2, 32).translate((hx, hy, z0 - 1.0)))
    res = model - Manifold.batch_boolean(parts, OpType.Add)
    info = {"cavity_cm3": cav_m.volume() / 1000, "lost_pockets_cm3": lost, "pockets": n - 1}
    return res, info


# ================================================================ сборка
def to_manifold(m: trimesh.Trimesh) -> Manifold:
    mesh = Mesh(vert_properties=np.asarray(m.vertices, dtype=np.float32), tri_verts=np.asarray(m.faces, dtype=np.uint32))
    mesh.merge()
    return Manifold(mesh)


def to_trimesh(m: Manifold) -> trimesh.Trimesh:
    mm = m.to_mesh()
    return trimesh.Trimesh(np.asarray(mm.vert_properties)[:, :3], np.asarray(mm.tri_verts), process=False)


def stl_safe(m: Manifold, step: float = 2e-4) -> trimesh.Trimesh:
    """Сетка для записи в STL (float32). Разные вершины, попавшие после округления в одну точку, STL «склеит»
    в защемлённое ребро; раздвигаем их на доли микрона внутрь их же поверхности (на печать не влияет)."""
    mm = m.to_mesh()
    v32 = np.asarray(mm.vert_properties, dtype=np.float32)[:, :3]
    t = trimesh.Trimesh(v32.astype(np.float64), np.asarray(mm.tri_verts), process=False)
    _, inv, cnt = np.unique(v32, axis=0, return_inverse=True, return_counts=True)
    inv = inv.ravel()
    dup = np.nonzero(cnt[inv] > 1)[0]
    if len(dup):
        order = dup[np.argsort(inv[dup], kind="stable")]
        g = inv[order]
        first = np.r_[True, g[1:] != g[:-1]]
        idx = np.arange(len(order))
        rank = idx - np.maximum.accumulate(np.where(first, idx, 0))
        vn = t.vertex_normals[order]
        v = t.vertices.copy()
        v[order] -= vn * (step * rank)[:, None]
        t = trimesh.Trimesh(v, t.faces, process=False)
    # внутренние «пузырьки» долей кубического миллиметра (остатки касаний рельефов) слайсеру не нужны
    bodies = t.split(only_watertight=False)
    if len(bodies) > 1:
        t = trimesh.util.concatenate([b for b in bodies if abs(b.volume) > 1.0])
    return t


def export_stl(m: Manifold, path: Path) -> None:
    """STL с проверкой: после записи (float32) модель должна остаться замкнутой, без вырожденных граней."""
    stl_safe(m).export(path)
    back = trimesh.load(path)
    bad = int((~back.nondegenerate_faces()).sum())
    print(f"   {path.name}: {len(back.faces)} треугольников, замкнута после записи: {back.is_watertight}, "
          f"вырожденных граней: {bad}, тел: {back.body_count}")


def load_source(src: Path) -> trimesh.Trimesh:
    if src.suffix.lower() == ".fbx":
        tmp = Path(tempfile.mkdtemp()) / "girl.ply"
        script = ("import bpy,sys\nbpy.ops.wm.read_factory_settings(use_empty=True)\n"
                  f"bpy.ops.import_scene.fbx(filepath={str(src)!r})\n"
                  "bpy.ops.object.select_all(action='SELECT')\n"
                  f"bpy.ops.wm.ply_export(filepath={str(tmp)!r}, export_selected_objects=True, apply_modifiers=True,"
                  " export_uv=False, export_normals=False, export_colors='NONE', ascii_format=False)\n")
        subprocess.run([os.environ.get("BLENDER", "blender"), "-b", "--python-expr", script],
                       check=True, capture_output=True)
        src = tmp
    m = trimesh.load(src, process=False, force="mesh")
    m.merge_vertices()
    return m


def place_girl(m: trimesh.Trimesh) -> tuple[trimesh.Trimesh, np.ndarray]:
    """Масштаб до GIRL_H, подол по центру постамента, низ на высоте PED_H − SINK.
    Возвращает модель и сдвиг (для пересчёта координат, заданных в системе «девушка 170 мм, низ на 0»)."""
    lo, hi = m.bounds
    m.apply_translation([0, 0, -lo[2]])
    m.apply_scale(GIRL_H / (hi[2] - lo[2]))
    foot = to_manifold(m).slice(0.3).bounds()
    shift = np.array([-(foot[0] + foot[2]) / 2, -(foot[1] + foot[3]) / 2, PED_H - SINK])
    m.apply_translation(shift)
    r = max(np.hypot(p[:, 0], p[:, 1]).max() for p in to_manifold(m).slice(PED_H - SINK + 0.3).to_polygons())
    print(f"   девушка: {m.extents.round(1)} мм, подол до R {r:.1f} мм (площадка R {TOP_R})")
    return m, shift


def build(src: Path, out: Path) -> dict[str, Path]:
    out.mkdir(parents=True, exist_ok=True)
    print("модель:", src.name)
    girl, sh = place_girl(load_source(src))
    # точки заданы в системе «девушка 170 мм, низ подола на z=0, исходный центр» и сдвигаются вместе с ней
    pt = lambda x, y, z: np.array([x, y, z]) + sh                           # noqa: E731
    gm = to_manifold(girl)
    print("постамент…")
    ped, ped_text = pedestal()
    print("серьги…")
    ears = [place_earring(girl, pt(s * 6.9, 0.6, 134.5), s) for s in (-1, 1)]
    print("книга…")
    probe = pt(0, -40, 108)
    loc, _, _ = girl.ray.intersects_location([probe], [[0, 1, 0]], multiple_hits=False)
    y_face = float(loc[0][1])
    c0, c1 = pt(-7.4, 0, 98.0), pt(7.4, 0, 114.1)
    book = book_cutter(y_face, c0[0], c1[0], c0[2], c1[2])
    print("сборка…")
    model = Manifold.batch_boolean([gm, ped] + ears, OpType.Add)
    model = model - book - ped_text
    comps = model.decompose()
    if len(comps) > 1:
        vols = sorted((c.volume() for c in comps), reverse=True)
        print(f"   внимание: тел {len(comps)}, мелкие объёмы {vols[1:6]}")
        model = max(comps, key=lambda c: c.volume())
    model = model.simplify(0.002)
    t = to_trimesh(model)
    print(f"   итог: {t.extents.round(1)} мм, {len(t.faces)} треугольников, замкнута: {t.is_watertight}, "
          f"объём {t.volume / 1000:.0f} см³")
    paths = {"solid": out / "QyzARU_girl_M7_solid.stl", "hollow": out / "QyzARU_girl_M7_hollow.stl"}
    export_stl(model, paths["solid"])
    print("полая версия…")
    hol, info = hollow(model)
    hol = hol.simplify(0.002)
    th = to_trimesh(hol)
    print(f"   полость {info['cavity_cm3']:.0f} см³; смолы {th.volume / 1000:.0f} см³ вместо {t.volume / 1000:.0f}; "
          f"отдельных карманов не вскрыто: {info.get('pockets', 0)} ({info.get('lost_pockets_cm3', 0):.1f} см³); "
          f"замкнута: {th.is_watertight}")
    export_stl(hol, paths["hollow"])
    return paths


if __name__ == "__main__":
    if sys.argv[1] == "--ornaments":
        d = Path(sys.argv[2])
        d.mkdir(parents=True, exist_ok=True)
        for name, cs in {"fleur": fleur(10), "rosette": rosette(10), "ram_horn": ram_horn(10),
                         "book_ornament": book_ornament(10, 0.4), "oval": oval_link(3.4, 3.0, 0.4)}.items():
            preview(cs, str(d / f"{name}.png"))
    else:
        build(Path(sys.argv[1]), Path(sys.argv[2] if len(sys.argv) > 2 else "dist/qyzpu_girl"))
