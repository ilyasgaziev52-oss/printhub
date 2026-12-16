"""Шкатулка-асык: корпус и крышка с рельефными петроглифами в стиле Тамгалы.

Форма — «боб» (почка) в плане, как кость-асык: голова уже и с выпуклым набалдашником на крышке,
другой конец шире. Крышка садится на внутренний бортик корпуса. Рисунки — свои, по мотивам
петроглифов Тамгалы: архар со спиральным рогом, олень, бегущий козёл, конь, орёл, солнечный знак,
человечек, всадник на верблюде, солнцеголовый, бык.

Модель строится полем расстояний (SDF) на воксельной сетке и переводится в сетку marching cubes.

    python3 models/asyk_box.py                 # dist/asyk_box_*.stl
    python3 models/asyk_box.py --wall 5 --vox 0.2
"""
from __future__ import annotations

import argparse
import math
from pathlib import Path

import numpy as np
import trimesh
from PIL import Image, ImageDraw
from scipy import ndimage
from skimage import measure

ROOT = Path(__file__).resolve().parent.parent

# ---------------------------------------------------------------- форма
LENGTH = 105.0          # длина по большой оси, мм
RC = 45.0               # радиус дуги-хребта (чем меньше, тем сильнее изгиб «боба»)
ZS = 33.0               # высота шва крышка/корпус
RT, RB = 15.0, 3.0      # скругление верха крышки и низа корпуса
RELIEF_H = 1.4          # высота рисунков
FOOT = 0.8              # вертикальный поясок у стола: силикон на кромке не сходит «на нет» и не рвётся
BOLD = 1.3              # во сколько раз толще штрихи рисунков


def smin(a, b, k):
    h = np.maximum(k - np.abs(a - b), 0.0) / k
    return np.minimum(a, b) - h * h * k * 0.25


def round_int(a, b, r):
    """Пересечение со скруглённым ребром радиуса r."""
    return np.minimum(-r, np.maximum(a, b)) + np.hypot(np.maximum(a + r, 0.0), np.maximum(b + r, 0.0))


class Spine:
    """Хребет «боба»: кривая с кривизной, растущей к голове (голова загибается крючком к вогнутой стороне),
    вдоль неё круги переменного радиуса. t = 0 — голова (−x), t = 1 — широкий конец (+x)."""

    def __init__(self, n: int = 241, length: float = LENGTH):
        self.t = np.linspace(0.0, 1.0, n)
        self.r = np.interp(self.t, [0, 0.12, 0.3, 0.6, 1.0], [18.5, 20.0, 22.5, 25.0, 25.0])
        kap = -np.interp(self.t, [0, 0.2, 0.42, 1.0], [1 / 20, 1 / 27, 1 / 50, 1 / 60])   # по часовой
        lo, hi = 30.0, 120.0
        for _ in range(40):                                  # длина хребта под нужную длину шкатулки
            ls = (lo + hi) / 2
            x, y, tx, ty = self._curve(kap, ls)
            if (x + self.r).max() - (x - self.r).min() > length:
                hi = ls
            else:
                lo = ls
        cx = ((x + self.r).max() + (x - self.r).min()) / 2
        cy = ((y + self.r).max() + (y - self.r).min()) / 2
        self.x, self.y, self.tx, self.ty = x - cx, y - cy, tx, ty
        self.nx, self.ny = -ty, tx                           # к выпуклой стороне (спинка, +y)

    def _curve(self, kap, ls):
        ds = ls / (len(self.t) - 1)
        phi = np.concatenate([[0.0], np.cumsum((kap[:-1] + kap[1:]) / 2 * ds)])
        x = np.concatenate([[0.0], np.cumsum((np.cos(phi[:-1]) + np.cos(phi[1:])) / 2 * ds)])
        y = np.concatenate([[0.0], np.cumsum((np.sin(phi[:-1]) + np.sin(phi[1:])) / 2 * ds)])
        a = -math.atan2(y[-1], x[-1])                        # хорда голова→конец — вдоль +x
        c, s_ = math.cos(a), math.sin(a)
        return c * x - s_ * y, s_ * x + c * y, np.cos(phi + a), np.sin(phi + a)

    def at(self, t: float):
        i = lambda arr: float(np.interp(t, self.t, arr))
        return (np.array([i(self.x), i(self.y)]), i(self.r), np.array([i(self.tx), i(self.ty)]),
                np.array([i(self.nx), i(self.ny)]))


def top_height(t):
    """Высота верха крышки вдоль хребта: голова выше, посередине седло."""
    return np.interp(t, [0.0, 0.12, 0.34, 0.75, 1.0], [57.0, 57.0, 54.0, 59.0, 57.0])


# ---------------------------------------------------------------- петроглифы (мм, u — вправо, v — вверх)
def _spiral(cx, cy, r0, r1, a0, turns, n=60):
    a = a0 + np.linspace(0, 2 * math.pi * turns, n)
    r = np.linspace(r0, r1, n)
    return list(zip(cx + r * np.cos(a), cy + r * np.sin(a)))


def glyph(name: str) -> dict:
    S, F, E, R = [], [], [], []           # штрихи (точки, ширина), заливки, эллипсы, кольца
    if name == "argali":                  # архар со спиральным рогом, вправо
        S += [([(-9, 0), (-4, .6), (2, .8), (7, 1.2)], 4.4),
              ([(7, 0), (7.8, -4), (8.2, -8.5)], 1.7), ([(3.2, 0), (2.8, -4.2), (2.0, -8.3)], 1.7),
              ([(-8, 0), (-9, -4), (-9.6, -8.5)], 1.7), ([(-4, 0), (-3.6, -4.3), (-3.0, -8.3)], 1.7),
              ([(6.5, 1.5), (9, 4.2)], 3.0), ([(9, 4.6), (12.6, 3.2)], 2.4),
              ([(-9, .8), (-10.6, 2.6)], 1.3),
              (_spiral(6.4, 6.6, 5.0, 1.8, math.radians(-15), 0.9), 1.2)]
    elif name == "deer":                  # олень с ветвистыми рогами, вправо
        S += [([(-8, 0), (-2, .5), (6, .6)], 4.0),
              ([(5.6, 0), (6.4, -4.4), (6.8, -9)], 1.5), ([(1.6, 0), (1.2, -4.4), (.6, -9)], 1.5),
              ([(-7, 0), (-8, -4.4), (-8.4, -9)], 1.5), ([(-3, 0), (-2.6, -4.4), (-2.0, -9)], 1.5),
              ([(6, 1.2), (8.5, 4.6)], 2.6), ([(8.5, 4.8), (12, 4)], 2.2), ([(8.6, 5.8), (7.6, 7.4)], 1.0),
              ([(8.2, 6.2), (6.6, 9.5), (3.5, 12.5), (-1, 14.5), (-5, 15)], 1.3),
              ([(6.9, 9), (8.8, 12.6)], 1.1), ([(4.6, 11.6), (6.0, 15.6)], 1.1),
              ([(1.5, 13.6), (2.4, 17.6)], 1.1), ([(-2, 14.6), (-1.6, 18.2)], 1.1),
              ([(-8, .6), (-9.6, 1.8)], 1.2)]
    elif name == "goat":                  # бегущий козёл, вправо
        S += [([(-8, 0), (0, .6), (6, 1)], 3.8),
              ([(5.5, 0), (9, -2.5), (12, -3.5)], 1.6), ([(4.2, -.5), (6.5, -4), (8.6, -6.5)], 1.6),
              ([(-7, 0), (-10.5, -3), (-13.5, -4)], 1.6), ([(-6, -.5), (-7.5, -4.5), (-9.8, -7)], 1.6),
              ([(5.8, 1.2), (8.2, 3.8)], 2.6), ([(8.2, 4.0), (11.4, 3.6)], 2.2), ([(10.6, 3), (10.6, 1.4)], 1.0),
              ([(7.8, 5), (6.8, 8), (4.4, 10.2), (1.2, 10.8)], 1.4),
              ([(-8, .8), (-9.4, 3.2)], 1.2)]
    elif name == "horse":                 # конь, вправо
        S += [([(-10, 0), (-3, .4), (5, .4), (8, 1)], 4.6),
              ([(7.4, 1.8), (10.5, 6.2)], 3.0), ([(10.6, 6.6), (14.6, 4.2)], 2.6), ([(10.4, 7.6), (10.1, 9.4)], 1.0),
              ([(-9, -.8), (-10, -5), (-10.4, -9.2)], 1.7), ([(-5, -.8), (-4.6, -5), (-4.2, -9.2)], 1.7),
              ([(3.6, -.8), (3.4, -5), (2.8, -9.2)], 1.7), ([(7.6, -.8), (8.4, -5), (9.0, -9.2)], 1.7),
              ([(-10.2, .6), (-12.4, -1.5), (-13.2, -5.5)], 1.6)]
    elif name == "bull":                  # бык, вправо
        S += [([(-9, 0), (0, .8), (6, 1.4)], 6.0),
              ([(6.5, 1.5), (10.5, .5)], 3.2),
              ([(8, 3), (7.2, 6.5), (9.5, 9.2), (11.8, 8.6)], 1.3), ([(8.8, 2.6), (11, 5.2), (13.6, 5.4)], 1.3),
              ([(-8, -2), (-8.6, -8)], 2.0), ([(-3.6, -2), (-3.2, -8)], 2.0),
              ([(2.6, -2), (2.4, -8)], 2.0), ([(6.6, -1.5), (7.4, -7.8)], 2.0),
              ([(-9.5, 1), (-11.4, -2), (-11.2, -6.5)], 1.2)]
        E += [(3, 3.2, 3.5, 2.2), (-11.2, -7, .9, 1.2)]
    elif name == "eagle":                 # орёл с раскинутыми крыльями
        wing = [(-2, 4.5), (-6, 7.5), (-10.5, 11.5), (-14, 14), (-13.2, 11), (-15.2, 10.2), (-13, 8),
                (-14.6, 6.6), (-11.6, 5.6), (-12.8, 3.6), (-9.4, 3.2), (-10, 1.2), (-6, 1.8), (-2.2, .5)]
        F += [wing, [(-x, y) for x, y in wing][::-1],
              [(-2.4, -5.5), (-4.6, -11), (-1.5, -10), (0, -12), (1.5, -10), (4.6, -11), (2.4, -5.5)],
              [(1.2, 8.8), (3.8, 8.0), (1.4, 6.6)]]
        E += [(0, 0, 3.0, 6.5), (0, 8, 2.3, 2.3)]
    elif name == "sun_sign":              # солнечный знак: круг с крестом
        R += [(0, 0, 6, 6, 1.6)]
        S += [([(-5.4, 0), (5.4, 0)], 1.4), ([(0, -5.4), (0, 5.4)], 1.4)]
    elif name == "human":                 # человечек с поднятыми руками
        R += [(0, 12, 3.6, 2.8, 1.4)]
        S += [([(0, 9.2), (0, 1.5)], 2.0),
              ([(-7.5, 10), (-5.5, 6.5), (0, 6.6), (5.5, 6.5), (7.5, 10)], 1.6),
              ([(0, 1.8), (-3.5, -2), (-4.2, -7)], 1.8), ([(0, 1.8), (3.5, -2), (4.2, -7)], 1.8)]
    elif name == "sun_head":              # солнцеголовый
        R += [(0, 11, 3.2, 3.2, 1.3)]
        E += [(0, 11, .9, .9)]
        for a in np.linspace(-10, 190, 7):
            c, s = math.cos(math.radians(a)), math.sin(math.radians(a))
            S.append(([(4.6 * c, 11 + 4.6 * s), (7.6 * c, 11 + 7.6 * s)], 1.2))
        S += [([(0, 7.6), (0, -.4)], 2.2),
              ([(0, 6.0), (-5.2, 5.0), (-5.8, 1.6), (-1.4, .9)], 1.5), ([(0, 6.0), (5.2, 5.0), (5.8, 1.6), (1.4, .9)], 1.5),
              ([(0, -.2), (-4.4, -3.0), (-4.0, -8.2)], 1.7), ([(0, -.2), (4.4, -3.0), (4.0, -8.2)], 1.7)]
    elif name == "camel":                 # всадник на двугорбом верблюде, вправо
        S += [([(-9, 0), (-2, .6), (6, .6)], 4.4),
              ([(6, .8), (9.5, -.5), (11.5, 4), (12.5, 7)], 2.4), ([(12.4, 7.4), (15.2, 6.6)], 2.0),
              ([(-8, -1), (-8.8, -6), (-9, -11)], 1.6), ([(-4, -1), (-3.6, -6), (-3.2, -11)], 1.6),
              ([(3.4, -1), (3.2, -6), (2.8, -11)], 1.6), ([(7, -1), (7.8, -6), (8.4, -11)], 1.6),
              ([(-9.2, .4), (-10.6, -2.6)], 1.2),
              ([(-1.2, 5), (-.4, 8.2), (.6, 10.6)], 1.7),               # всадник: корпус чуть вперёд
              ([(-.2, 8.6), (2.6, 9.4), (4.6, 11.6)], 1.2),              # рука вперёд-вверх
              ([(-1.0, 5.2), (1.6, 3.0)], 1.3)]                          # нога
        E += [(-4.4, 3, 3.0, 2.6), (2.8, 3, 3.0, 2.6), (1.1, 12.4, 1.6, 1.6)]
    else:
        raise KeyError(name)
    return {"strokes": S, "fills": F, "ellipses": E, "rings": R}


class GlyphField:
    """Знак → растр знакового расстояния (мм, < 0 внутри), центрированный по габариту."""
    PX = 0.04

    def __init__(self, name: str, scale: float = 1.0, mirror: bool = False, bold: float = BOLD):
        g = glyph(name)
        BOLD = bold
        sx = -scale if mirror else scale
        tr = lambda p: (p[0] * sx, p[1] * scale)
        pts = [tr(p) for s, _ in g["strokes"] for p in s] + [tr(p) for f in g["fills"] for p in f]
        for cx, cy, rx, ry, *wd in g["ellipses"] + g["rings"]:
            e = wd[0] / 2 if wd else 0.0
            pts += [tr((cx - rx - e, cy - ry - e)), tr((cx + rx + e, cy + ry + e))]
        pts = np.array(pts)
        lo, hi = pts.min(0) - 3, pts.max(0) + 3
        self.size = (hi - lo) - 6
        self.center = (lo + hi) / 2
        w, h = np.ceil((hi - lo) / self.PX).astype(int)
        img = Image.new("L", (int(w), int(h)), 0)
        d = ImageDraw.Draw(img)
        P = lambda p: ((tr(p)[0] - lo[0]) / self.PX, (hi[1] - tr(p)[1]) / self.PX)
        k = scale / self.PX

        def ell(cx, cy, rx, ry, col):
            x, y = P((cx, cy))
            d.ellipse((x - rx * k, y - ry * k, x + rx * k, y + ry * k), fill=col)

        for cx, cy, rx, ry, wd in g["rings"]:
            ell(cx, cy, rx + wd * BOLD / 2, ry + wd * BOLD / 2, 255)
            ell(cx, cy, rx - wd * BOLD / 2, ry - wd * BOLD / 2, 0)
        for s, wd in g["strokes"]:
            q = [P(p) for p in s]
            wpx = wd * BOLD * scale / self.PX
            d.line(q, fill=255, width=int(round(wpx)), joint="curve")
            for x, y in (q[0], q[-1]):
                d.ellipse((x - wpx / 2, y - wpx / 2, x + wpx / 2, y + wpx / 2), fill=255)
        for f in g["fills"]:
            d.polygon([P(p) for p in f], fill=255)
        for cx, cy, rx, ry in g["ellipses"]:
            ell(cx, cy, rx, ry, 255)
        m = np.asarray(img) > 127
        sd = (ndimage.distance_transform_edt(~m) - ndimage.distance_transform_edt(m)) * self.PX
        self.sdf = ndimage.gaussian_filter(sd, 0.12 / self.PX).astype(np.float32)   # чуть мягче края
        self.lo, self.hi = lo, hi

    def __call__(self, u, v):
        u = u + self.center[0]
        v = v + self.center[1]
        col = (u - self.lo[0]) / self.PX
        row = (self.hi[1] - v) / self.PX
        return ndimage.map_coordinates(self.sdf, [row, col], order=1, mode="constant", cval=10.0)


# ---------------------------------------------------------------- поле формы
class Box:
    def __init__(self, vox: float = 0.25, wall: float = 4.0, clr: float = 0.2, lip_h: float = 5.0, floor: float = 3.5,
                 relief_h: float = RELIEF_H, bold: float = BOLD, draft: float = 0.0):
        self.vox, self.wall, self.clr, self.lip_h, self.floor = vox, wall, clr, lip_h, floor
        self.relief_h, self.bold, self.draft = relief_h, bold, math.tan(math.radians(draft))
        self.sp = Spine()
        m = 4.0
        xs = np.arange(self.sp.x.min() - 30 - m, self.sp.x.max() + 30 + m, vox)
        ys = np.arange(self.sp.y.min() - 30 - m, self.sp.y.max() + 30 + m, vox)
        zs = np.arange(-2.0, 70.0, vox)
        self.xs, self.ys, self.zs = xs, ys, zs
        X, Y = np.meshgrid(xs, ys, indexing="ij")
        # план: объединение кругов вдоль хребта, t — ближайшая точка хребта
        d2 = np.full(X.shape, 1e9, np.float32)
        ti = np.zeros(X.shape, np.float32)
        for i in range(len(self.sp.t)):
            d = np.hypot(X - self.sp.x[i], Y - self.sp.y[i]) - self.sp.r[i]
            better = d < d2
            d2[better] = d[better]
            ti[better] = self.sp.t[i]
        self.d2 = d2
        H = top_height(ti)
        self.H = ndimage.gaussian_filter(H, 3.0 / vox).astype(np.float32)
        Z = zs.astype(np.float32)[None, None, :]
        bulge = 1.0 * np.sin(np.pi * np.clip(Z / ZS, 0, 1))          # корпус чуть «бочкой»
        a = d2[:, :, None] - bulge
        f = round_int(a, Z - self.H[:, :, None], RT)
        f = np.minimum(round_int(f, FOOT - Z + 0.0 * a, RB),                # скругление низа кончается на FOOT,
                       np.maximum(np.maximum(-Z, Z - FOOT - 0.3), a + RB))   # ниже — ровный «поясок» до стола
        # набалдашник головы: эллипсоид, чуть выдвинут к вогнутой (передней) стороне
        c, r, tng, nrm = self.sp.at(0.06)
        kc = np.array([c[0] - 2.0 * tng[0] - 4.0 * nrm[0], c[1] - 2.0 * tng[1] - 4.0 * nrm[1], 53.5])
        kr = np.array([15.0, 14.0, 11.0])
        px = (X[:, :, None] - kc[0]) / kr[0]
        py = (Y[:, :, None] - kc[1]) / kr[1]
        pz = (Z - kc[2]) / kr[2]
        k0 = np.sqrt(px ** 2 + py ** 2 + pz ** 2)
        k1 = np.sqrt((px / kr[0]) ** 2 + (py / kr[1]) ** 2 + (pz / kr[2]) ** 2)
        knob = k0 * (k0 - 1.0) / np.maximum(k1, 1e-6)
        f = smin(f, knob, 6.0)
        # складка между набалдашником и крышкой: мягкая канавка наискось
        ca, _, _, na = self.sp.at(0.13)
        cb, _, _, nb = self.sp.at(0.27)
        A = np.array([*(ca - 28 * na), 58.5])
        B = np.array([*(cb + 28 * nb), 57.5])
        ab = B - A
        P = [X[:, :, None] - A[0], Y[:, :, None] - A[1], Z - A[2]]
        h = np.clip((P[0] * ab[0] + P[1] * ab[1] + P[2] * ab[2]) / (ab @ ab), 0, 1)
        tube = np.sqrt((P[0] - h * ab[0]) ** 2 + (P[1] - h * ab[1]) ** 2 + (P[2] - h * ab[2]) ** 2) - 4.5
        f = -smin(-f, tube, 3.0)
        self.f0 = f.astype(np.float32)          # форма без рисунков — от неё считаются полости
        cs = measure.find_contours(d2, 0.0)
        c = max(cs, key=len)
        c = np.column_stack([xs[0] + c[:, 0] * vox, ys[0] + c[:, 1] * vox])
        if np.sum(c[:-1, 0] * c[1:, 1] - c[1:, 0] * c[:-1, 1]) < 0:      # против часовой
            c = c[::-1]
        c = np.roll(c[:-1], -int(np.argmin(c[:-1, 0])), axis=0)          # от кончика головы, сначала перед
        c = np.vstack([c, c[:1]])
        seg = np.hypot(*np.diff(c, axis=0).T)
        self.outline, self.s = c, np.concatenate([[0], np.cumsum(seg)])
        self.perimeter = float(self.s[-1])
        self.f = self.f0.copy()                 # с рисунками

    # -- выборка поля в произвольных точках (линейная интерполяция)
    def sample(self, field, p):
        p = np.atleast_2d(p)
        idx = [(p[:, 0] - self.xs[0]) / self.vox, (p[:, 1] - self.ys[0]) / self.vox, (p[:, 2] - self.zs[0]) / self.vox]
        return ndimage.map_coordinates(field, idx, order=1, mode="nearest")

    def grad(self, p):
        e = 0.5
        g = np.array([self.sample(self.f0, p + d)[0] - self.sample(self.f0, p - d)[0]
                      for d in np.eye(3) * e])
        return g / np.linalg.norm(g)

    def surface(self, start, direction):
        """Точка поверхности по лучу из start (внутри) в направлении direction."""
        direction = np.asarray(direction, float) / np.linalg.norm(direction)
        a, b = 0.0, 0.0
        while self.sample(self.f0, start + b * direction)[0] < 0 and b < 80:
            a, b = b, b + 1.0
        for _ in range(30):
            m = (a + b) / 2
            if self.sample(self.f0, start + m * direction)[0] < 0:
                a = m
            else:
                b = m
        return start + a * direction

    # -- рисунки
    def side_point(self, s: float, z: float):
        """Точка на боку: s — мм по контуру от кончика головы (сначала перед — вогнутая сторона), z — высота."""
        s = s % self.perimeter
        q = np.array([np.interp(s, self.s, self.outline[:, 0]), np.interp(s, self.s, self.outline[:, 1])])
        q2 = np.array([np.interp(s + 2, self.s, self.outline[:, 0]), np.interp(s + 2, self.s, self.outline[:, 1])])
        q1 = np.array([np.interp(s - 2, self.s, self.outline[:, 0]), np.interp(s - 2, self.s, self.outline[:, 1])])
        tng = (q2 - q1) / np.linalg.norm(q2 - q1)
        n2 = np.array([tng[1], -tng[0]])                                 # наружу (контур против часовой)
        st = q - 10 * n2
        return self.surface(np.array([st[0], st[1], z]), [n2[0], n2[1], 0.0])

    def top_point(self, t: float, off: float = 0.0):
        c, r, tng, nrm = self.sp.at(t)
        p = c + nrm * off
        return self.surface(np.array([p[0], p[1], 20.0]), [0, 0, 1.0])

    def emboss(self, g: GlyphField, center, normal=None, up=None, rot: float = 0.0, depth: float = 7.0, h: float | None = None):
        h = self.relief_h if h is None else h
        n = self.grad(center) if normal is None else np.asarray(normal, float)
        n /= np.linalg.norm(n)
        up = np.array([0, 0, 1.0]) if up is None else np.asarray(up, float)
        up = up - n * (up @ n)
        up /= np.linalg.norm(up)
        right = np.cross(up, n)
        if rot:
            c, s = math.cos(math.radians(rot)), math.sin(math.radians(rot))
            up, right = c * up - s * right, s * up + c * right
        R = float(np.hypot(*g.size)) / 2 + 3.0
        lo = center - R
        hi = center + R
        i0 = [max(0, int((lo[k] - ax[0]) / self.vox)) for k, ax in enumerate((self.xs, self.ys, self.zs))]
        i1 = [min(len(ax), int((hi[k] - ax[0]) / self.vox) + 2) for k, ax in enumerate((self.xs, self.ys, self.zs))]
        sl = tuple(slice(a, b) for a, b in zip(i0, i1))
        X, Y, Z = np.meshgrid(self.xs[sl[0]], self.ys[sl[1]], self.zs[sl[2]], indexing="ij")
        rel = np.stack([X - center[0], Y - center[1], Z - center[2]], -1)
        u = rel @ right
        v = rel @ up
        w = rel @ n
        gd = g(u.ravel(), v.ravel()).reshape(u.shape)
        base = self.f0[sl]
        relief = round_int(base - h, gd, 0.35 if h < 1.6 else 0.5)
        relief = np.maximum(relief, np.abs(w) - depth)
        self.f[sl] = smin(self.f[sl], relief.astype(np.float32), 0.5)

    def G(self, name: str, scale: float = 1.0, mirror: bool = False) -> GlyphField:
        return GlyphField(name, scale, mirror, self.bold)

    def decorate(self):
        zb = 18.0                     # середина пояса рисунков на корпусе
        zl = ZS + 9.5                 # на боку крышки
        P = self.perimeter            # мм по контуру от кончика головы: 0…~120 перед, ~137 широкий торец, дальше спинка
        # крышка, сверху (смотреть спереди: верх рисунка — к спинке)
        for name, sc, mir, t, off in (("argali", 0.9, False, 0.84, 0.0), ("deer", 0.72, True, 0.42, 1.0)):
            c, r, tng, nrm = self.sp.at(t)
            self.emboss(GlyphField(name, sc, mirror=mir), self.top_point(t, off), up=[nrm[0], nrm[1], 0.0])
        # крышка, бока и торцы
        self.emboss(self.G("goat", 0.78), self.side_point(0.22 * P, zl), depth=6)
        self.emboss(self.G("eagle", 0.62), self.side_point(0.50 * P, zl + 1.0), depth=6)
        self.emboss(self.G("horse", 0.72, mirror=True), self.side_point(0.75 * P, zl), depth=6)
        self.emboss(self.G("sun_sign", 0.85), self.side_point(0.985 * P, 50.0), depth=6)
        # корпус, перед (вогнутая сторона)
        self.emboss(self.G("human", 0.92), self.side_point(0.13 * P, zb))
        self.emboss(self.G("camel", 0.78), self.side_point(0.26 * P, zb))
        self.emboss(self.G("goat", 0.7), self.side_point(0.385 * P, zb))
        # корпус, широкий торец и спинка
        self.emboss(self.G("sun_head", 0.84), self.side_point(0.505 * P, zb))
        self.emboss(self.G("bull", 0.82, mirror=True), self.side_point(0.63 * P, zb))
        self.emboss(self.G("deer", 0.7, mirror=True), self.side_point(0.755 * P, zb - 1.5))
        self.emboss(self.G("sun_head", 0.84), self.side_point(0.88 * P, zb))

    # -- детали
    def parts(self):
        W, clr, LH = self.wall, self.clr, self.lip_h
        Z = self.zs.astype(np.float32)[None, None, :]
        f, f0 = self.f, self.f0
        ch = 0.5
        s2 = math.sqrt(2)
        # корпус: до шва + внутренний бортик, полость открыта сверху
        base = np.maximum(f, Z - ZS)
        base = np.maximum(base, ((Z - ZS) + f0 + ch) / s2)                 # фаска по шву
        lip = np.maximum(np.maximum(ZS - 1.0 - Z, Z - (ZS + LH)), np.maximum(-(f0 + W), f0 + W / 2))
        lip = np.maximum(lip, ((Z - ZS - LH) + (f0 + W / 2) + 0.6) / s2)  # фаска бортика — легче надеть
        base = np.minimum(base, lip)
        cav_b = round_int(f0 + W, self.floor - Z, 2.5)
        base = np.maximum(base, -cav_b)
        # крышка: от шва, полость с «крышей» 45° у стенок (печать крышкой вверх), паз под бортик
        lid = np.maximum(f, ZS - Z)
        lid = np.maximum(lid, ((ZS - Z) + f0 + ch) / s2)
        zr = ZS + LH + 0.4
        # потолок паза — тоже под 45°, без горизонтальной полки (печать без поддержек)
        recess = np.maximum(f0 + W / 2 - clr, ((Z - zr) + f0 + W / 2 - clr) / s2)
        roof = ((Z - zr - (W / 2 + clr)) + self.d2[:, :, None] + W) / s2
        cav_l = np.maximum(f0 + W, roof)
        lid = np.maximum(lid, -np.minimum(cav_l, recess))
        return base, lid

    # ------------------------------------------------ под гипс и силикон
    KEY_R, KEY_OFF, FLANGE_T = 2.5, 4.0, 3.0          # ключи-конусы: радиус, отступ от края крышки; толщина фланца
    KEYS = (0.10, 0.36, 0.61, 0.86)                   # где ключи — доля периметра от кончика головы
    SPOKES = (0.23, 0.485, 0.735, 0.98)               # перемычки сердечника — между ключами
    PINS = (0.3, 0.75)                                # штифты подложки и винты в сердечнике — t вдоль хребта

    def outline_at(self, frac: float, off: float = 0.0):
        """Точка контура (доля периметра) и наружная нормаль; off — сдвиг наружу, мм."""
        s = (frac * self.perimeter) % self.perimeter
        at = lambda v: np.array([np.interp(v, self.s, self.outline[:, 0]), np.interp(v, self.s, self.outline[:, 1])])
        t = at(s + 2) - at(s - 2)
        t /= np.linalg.norm(t)
        n2 = np.array([t[1], -t[0]])
        return at(s) + off * n2, n2

    def parts_cast(self):
        """Мастер-модели под силикон и сердечник крышки. Корпус льётся в «чулок» (силикон снаружи и внутри,
        гипс — через низ), крышка — в силиконовую форму снаружи, полость даёт печатный сердечник.
        Возвращает поля: корпус, крышка (сплошная), сердечник, крышка-отливка (для объёма)."""
        W, clr, LH, dr = self.wall, self.clr, self.lip_h, self.draft
        Z = self.zs.astype(np.float32)[None, None, :]
        f, f0, d2 = self.f, self.f0, self.d2[:, :, None]
        s2, ch = math.sqrt(2), 0.5
        kz = lambda z: int(np.searchsorted(self.zs, z))
        X, Y = np.meshgrid(self.xs, self.ys, indexing="ij")
        # корпус: полость с уклоном и без поднутрений — силиконовый «керн» выходит из отливки вверх
        base = np.maximum(f, Z - ZS)
        base = np.maximum(base, ((Z - ZS) + f0 + ch) / s2)
        lip = np.maximum(np.maximum(ZS - 1.0 - Z, Z - (ZS + LH)), np.maximum(-(f0 + W), f0 + W / 2))
        lip = np.maximum(lip, ((Z - ZS - LH) + (f0 + W / 2) + 0.6) / s2)
        base = np.minimum(base, lip)
        cav = round_int(np.maximum(f0 + W, d2 + W + (ZS + LH - Z) * dr), self.floor - Z, 2.5)
        k_rim = kz(ZS + LH + 1.0)
        cav[:, :, k_rim:] = cav[:, :, k_rim:k_rim + 1]
        for k in range(k_rim - 1, -1, -1):                       # ниже — сечение не шире, чем выше
            np.maximum(cav[:, :, k], cav[:, :, k + 1], out=cav[:, :, k])
        base = np.maximum(base, -cav)
        del cav, lip
        # крышка: мастер сплошной (его полость в силикон не попадает), снизу — отверстия под штифты подложки
        lid = np.maximum(f, ZS - Z)
        lid = np.maximum(lid, ((ZS - Z) + f0 + ch) / s2)
        zr = ZS + LH + 0.6
        recess = np.maximum(f0 + W / 2 - clr, ((Z - zr) + f0 + W / 2 - clr) / s2)
        inner = np.minimum(np.maximum(f0 + W, d2 + W + (Z - ZS) * dr), recess)
        del recess
        k0 = kz(ZS)
        inner[:, :, :k0] = inner[:, :, k0:k0 + 1]
        for k in range(k0 + 1, len(self.zs)):                     # выше — не шире: сердечник выходит вниз
            np.maximum(inner[:, :, k], inner[:, :, k - 1], out=inner[:, :, k])
        lid_cast = np.maximum(lid, -inner)
        for t in self.PINS:
            c = self.sp.at(t)[0]
            r = np.hypot(X - c[0], Y - c[1])[:, :, None]
            lid = np.maximum(lid, -np.maximum(r - 2.2, Z - (ZS + 4.0)))
        # сердечник: полость крышки + фланец на плоскости кромки (кольцо с гнёздами ключей, перемычки, центр)
        cen = self.d2 < -(W / 2 - clr)
        ring = (self.d2 > 1.5) & (self.d2 < self.KEY_OFF + self.KEY_R + 1.5)
        mask = cen | ring
        for fr in self.SPOKES:
            q, n2 = self.outline_at(fr)
            rx, ry = X - q[0], Y - q[1]
            along, across = rx * n2[0] + ry * n2[1], np.abs(rx * n2[1] - ry * n2[0])
            mask |= (across < 2.5) & (along > -(W / 2 - clr) - 4) & (along < 3.0)
        fl2 = (ndimage.distance_transform_edt(~mask) - ndimage.distance_transform_edt(mask)) * self.vox
        fl2 = ndimage.gaussian_filter(fl2, 0.5).astype(np.float32)
        flange = np.maximum(fl2[:, :, None], np.maximum(Z - ZS, (ZS - self.FLANGE_T) - Z))
        core = np.minimum(np.maximum(inner, ZS - Z), flange)
        del inner, flange
        for fr in self.KEYS:                                       # гнёзда под конусы силикона
            q, _ = self.outline_at(fr, self.KEY_OFF)
            r = np.hypot(X - q[0], Y - q[1])[:, :, None]
            cone = np.maximum((r - (self.KEY_R + 0.15 - (ZS - Z))) / s2, Z - (ZS + 0.5))
            core = np.maximum(core, -cone)
        for t in self.PINS:                                        # под саморезы — вытаскивать сердечник
            c = self.sp.at(t)[0]
            r = np.hypot(X - c[0], Y - c[1])[:, :, None]
            core = np.maximum(core, -np.maximum(r - 1.65, np.maximum(Z - (ZS + 12.0), (ZS - self.FLANGE_T - 1) - Z)))
        return base, lid, core, lid_cast

    def key_points(self):
        return [self.outline_at(fr, self.KEY_OFF)[0] for fr in self.KEYS]

    def pin_points(self):
        return [self.sp.at(t)[0] for t in self.PINS]

    def mesh(self, field) -> trimesh.Trimesh:
        v, fc, _, _ = measure.marching_cubes(field, 0.0, spacing=(self.vox,) * 3, allow_degenerate=False)
        v += np.array([self.xs[0], self.ys[0], self.zs[0]])
        m = trimesh.Trimesh(v, fc[:, ::-1], process=True)
        m = max(m.split(only_watertight=False), key=lambda c: len(c.faces))   # без крошек-островков
        if m.volume < 0:
            m.invert()
        return m


def decimate(m: trimesh.Trimesh, faces: int, tol: float = 0.01) -> trimesh.Trimesh:
    """Упростить сетку: сначала manifold3d с допуском tol мм (гладкие места — крупными треугольниками,
    сетка остаётся замкнутой), если треугольников всё ещё больше faces — fast_simplification."""
    try:
        t = _tm(_manifold(m).simplify(tol))
        if t.is_watertight and len(t.split(only_watertight=False)) == 1:
            m = t
    except Exception:
        pass
    if len(m.faces) <= faces:
        return m
    import fast_simplification
    for k in range(14):                     # упрощение изредка «защемляет» ребро — тогда чуть другая цель
        n = int(faces * (1 - 0.05 * k))
        v, f = fast_simplification.simplify(np.asarray(m.vertices, np.float32), np.asarray(m.faces, np.int32),
                                            target_reduction=1 - n / len(m.faces))
        out = trimesh.Trimesh(v, f, process=True)
        if out.is_watertight and len(out.split(only_watertight=False)) == 1:
            trimesh.repair.fix_normals(out)
            return out
    return m


def _manifold(m: trimesh.Trimesh):
    from manifold3d import Manifold, Mesh
    return Manifold(Mesh(vert_properties=np.asarray(m.vertices, np.float32), tri_verts=np.asarray(m.faces, np.uint32)))


def _tm(m) -> trimesh.Trimesh:
    g = m.to_mesh()
    return trimesh.Trimesh(np.asarray(g.vert_properties)[:, :3], np.asarray(g.tri_verts), process=True)


CAST_README = """Шкатулка-асык — набор для отливки из гипса в силиконовых формах
==================================================================

Корпус и крышка отливаются отдельно, у каждой детали своя силиконовая форма.
Стенки отливки 6 мм, бортик корпуса 3 мм, зазор крышки на бортике 0,4 мм (с учётом лака).

ЧТО ПЕЧАТАТЬ (PLA, слой 0,12–0,16 мм для мастеров — от него зависит гладкость отливки)
  1_korpus_master.stl          — мастер-модель корпуса, печать как лежит
  2_kryshka_master.stl         — мастер-модель крышки (сплошная), печать кромкой вниз
  3_kryshka_podlozhka.stl      — подложка: на неё ставится мастер крышки (на 2 штифта) и опалубка;
                                 4 конусных углубления дают в силиконе ключи для сердечника
  4_kryshka_serdechnik.stl     — сердечник: формирует полость крышки при заливке гипса,
                                 печать фланцем на столе
  korpus_opalubka/*.stl        — опалубка корпуса (PrintHub): 2 половины стенки, скобы, заглушка полости
  kryshka_opalubka/*.stl       — опалубка крышки (PrintHub): 2 половины стенки, скобы

Мастера и сердечник зашкурить, загрунтовать (или покрыть лаком) — силикон повторит каждый слой печати.
Платиновый силикон не застывает рядом с серой: обычный пластилин и некоторые грунты для него не годятся —
щели заделывайте термоклеем или пластилином без серы.

КОРПУС — «чулок» с заглушкой (заливка гипса через низ)
{base_steps}
  Отливка: выньте мастер, переверните форму вместе с опалубкой — проём (дно корпуса) окажется сверху.
  Лейте гипс в проём, постукивая форму, чтобы вышли пузыри, и ровняйте шпателем по краю — это дно
  шкатулки. Внутренний силикон толщиной 5 мм держит форму сам; если силикон мягкий (Shore A < 20),
  перед переворотом верните в него заглушку с грузом — форма встанет на её планку.

КРЫШКА — форма снаружи + печатный сердечник (заливка гипса через кромку)
  1. Подложку положите на ровный стол, наденьте мастер крышки на штифты (кромкой вниз).
  2. Вокруг поставьте опалубку крышки на подложку, щели снизу промажьте пластилином.
  3. Залейте силикон {lid_sil} г (с запасом) до верха опалубки: {lid_fill} мм от подложки.
  4. После отверждения снимите с подложки, переверните, выньте мастер. На силиконе вокруг проёма
     остались 4 конуса-ключа.
  5. Сердечник смажьте разделителем (вазелин, воск), опустите в форму полостью вниз так,
     чтобы конусы вошли в гнёзда фланца. Гипс лейте в открытые окна между перемычками фланца,
     постукивая форму, чтобы вышли пузыри.
  6. Когда гипс схватится, вкрутите в 2 отверстия фланца саморезы и за них вытяните сердечник.

СКОЛЬКО ГИПСА (объём отливки; на 1 см³: гипс высокой прочности при В/Г≈0,3 — ~1,5 г порошка и
0,45 мл воды; Г-16 при В/Г≈0,6 — ~1 г порошка и 0,6 мл воды), +10 % на потери
  корпус  {base_cm3} см³  → ~{base_g} г высокопрочного гипса + {base_w} мл воды
  крышка  {lid_cm3} см³  → ~{lid_g} г высокопрочного гипса + {lid_w} мл воды
  готовая шкатулка из высокопрочного гипса весит около {total_g} г

СИЛИКОН: корпус ~{base_sil} г, крышка ~{lid_sil} г (Shore A 15–25, на основе олова/платины).
"""


def cast_kit(a) -> None:
    """Набор под гипс и силикон: мастера, сердечник крышки, подложка с ключами и опалубка из PrintHub."""
    import io
    import sys
    import zipfile
    sys.path.insert(0, str(ROOT))
    from manifold3d import CrossSection, JoinType, Manifold, OpType
    from printhub.analysis import mold as M

    box = Box(a.vox, wall=6.0, clr=0.4, floor=5.0, relief_h=1.8, bold=1.5, draft=1.5)
    box.decorate()
    base_f, lid_f, core_f, cast_f = box.parts_cast()
    base = decimate(box.mesh(base_f), a.faces)
    lid = decimate(box.mesh(lid_f), a.faces)
    core = decimate(box.mesh(core_f), a.faces)
    lid_cast = box.mesh(cast_f)
    del base_f, lid_f, core_f, cast_f
    lid.apply_translation((0, 0, -ZS))            # кадр крышки: плоскость кромки z = 0
    core.apply_translation((0, 0, -ZS))
    out = Path(a.out) / "asyk_cast"
    out.mkdir(parents=True, exist_ok=True)

    # опалубка PrintHub; детали в сборе переводим в наши координаты (PrintHub центрирует модель)
    def formwork(m, opt):
        r = M.make_mold(m, "silicone_box", opt)
        am = r.assembly["model"]
        assert np.allclose(am.extents, m.extents, atol=0.3), "опалубка повернула модель"
        off = am.bounds[0] - m.bounds[0]
        return r, off

    rb, _ = formwork(base, {"shape": "contour", "gap": 7, "plug_gap": 5})
    rl, off_l = formwork(lid, {"shape": "contour", "gap": 9, "plug_gap": 0})
    for r, sub in ((rb, "korpus_opalubka"), (rl, "kryshka_opalubka")):
        d = out / sub
        d.mkdir(exist_ok=True)
        for n, p in enumerate(r.parts, 1):
            nm = "".join(ch if ch.isalnum() else "_" for ch in p.name).strip("_")
            p.printable.export(d / f"{n}_{nm}.stl")

    # подложка крышки: под опалубкой и мастером, с конусными углублениями-ключами и штифтами
    walls = [p.mesh.copy() for p in rl.parts if p.name.startswith("Стенка")]
    for w in walls:
        w.apply_translation(-off_l)
    foot = CrossSection.batch_boolean([_manifold(w).project() for w in walls], OpType.Add)
    plate2d = CrossSection.hull(foot).offset(6.0, JoinType.Round, 2.0, 32)
    plate = Manifold.extrude(plate2d, 3.0).translate((0, 0, -3.0))
    for q in box.key_points():
        plate -= Manifold.cylinder(2.6, 0.01, box.KEY_R + 0.1, 48).translate((q[0], q[1], -2.5))
    for q in box.pin_points():
        plate += Manifold.cylinder(2.8, 2.0, 2.0, 32).translate((q[0], q[1], -0.01))
        plate += Manifold.cylinder(0.6, 2.0, 1.4, 32).translate((q[0], q[1], 2.79))
    plate_tm = _tm(plate)

    base.export(out / "1_korpus_master.stl")
    lid.export(out / "2_kryshka_master.stl")
    plate_tm.apply_translation((0, 0, 3.0))
    plate_tm.export(out / "3_kryshka_podlozhka.stl")
    core_p = core.copy()
    core_p.apply_translation((0, 0, -core_p.bounds[0][2]))
    core_p.export(out / "4_kryshka_serdechnik.stl")

    # инструкция и расчёт
    v_b, v_l = base.volume / 1000, lid_cast.volume / 1000
    fmt = lambda v: f"{v:.0f}"
    base_steps = "\n".join(f"  {i}. {t}" for i, t in enumerate(rb.info.get("steps", []), 1))
    txt = CAST_README.format(
        base_steps=base_steps, lid_sil=fmt(rl.info.get("silicone_g_with_reserve", rl.info.get("silicone_g", 0))),
        lid_fill=fmt(rl.info.get("fill_height_mm", 0)), base_cm3=fmt(v_b), lid_cm3=fmt(v_l),
        base_g=fmt(v_b * 1.5 * 1.1), base_w=fmt(v_b * 0.45 * 1.1), lid_g=fmt(v_l * 1.5 * 1.1), lid_w=fmt(v_l * 0.45 * 1.1),
        total_g=fmt((v_b + v_l) * 1.9),
        base_sil=fmt(rb.info.get("silicone_g_with_reserve", rb.info.get("silicone_g", 0))))
    (out / "README.txt").write_text(txt, encoding="utf-8")
    # для просмотра: отливка крышки (в сборе с корпусом), сердечник и подложка в кадре крышки
    lid_cast.export(Path(a.out) / "asyk_cast_lid_cast_preview.stl")
    zpath = Path(a.out) / "asyk_cast_kit.zip"
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(out.rglob("*")):
            if f.is_file():
                z.write(f, f.relative_to(out.parent))
    print("корпус", round(v_b, 1), "см³, крышка", round(v_l, 1), "см³; силикон корпус", rb.info.get("silicone_g"),
          "г, крышка", rl.info.get("silicone_g"), "г")
    for nm, m in (("корпус", base), ("крышка-мастер", lid), ("сердечник", core_p), ("подложка", plate_tm)):
        print(f"  {nm}: {len(m.faces)} гр., замкнута {m.is_watertight}, {np.round(m.extents, 1).tolist()} мм")
    print("набор:", zpath)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--vox", type=float, default=0.25, help="шаг сетки, мм (меньше — точнее и дольше)")
    ap.add_argument("--wall", type=float, default=4.0, help="толщина стенок, мм")
    ap.add_argument("--clr", type=float, default=0.2, help="зазор крышки на бортике, мм")
    ap.add_argument("--faces", type=int, default=400_000, help="треугольников на деталь после упрощения")
    ap.add_argument("--out", default=str(ROOT / "dist"))
    ap.add_argument("--cast", action="store_true", help="набор под гипс и силикон (мастера, сердечник, опалубка)")
    a = ap.parse_args()
    if a.cast:
        cast_kit(a)
        return
    box = Box(a.vox, a.wall, a.clr)
    box.decorate()
    base_f, lid_f = box.parts()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    base = decimate(box.mesh(base_f), a.faces)
    lid = decimate(box.mesh(lid_f), a.faces)
    for nm, m in (("base", base), ("lid", lid)):
        print(nm, "faces", len(m.faces), "watertight", m.is_watertight, "volume cm3", round(m.volume / 1000, 1),
              "extents", m.extents.round(1).tolist())
    base.export(out / "asyk_box_base.stl")
    lid.export(out / "asyk_box_lid.stl")
    trimesh.util.concatenate([base, lid]).export(out / "asyk_box_assembled.stl")
    # для печати: крышка стоит на кромке (как в сборе), обе детали — на столе
    lid_p = lid.copy()
    lid_p.apply_translation((0, 0, -lid_p.bounds[0][2]))
    lid_p.export(out / "asyk_box_lid_print.stl")


if __name__ == "__main__":
    main()
