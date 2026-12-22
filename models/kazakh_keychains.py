"""Объёмные казахские брелоки для печати PLA в два цвета (моделируются в Blender).

Шесть фигурок с узором со всех сторон: киіз үй, асық, тұмар, қошқар, бүркіт, домбыра.
Каждая — две детали, которые входят друг в друга без зазора: тело (цвет 1) и узор, рога, клюв, ушко (цвет 2).
Фигурки стоят на плоском дне, домбыра печатается декой вниз.

Как устроено: форма задаётся полем расстояний (SDF) на сетке numpy, поверхность снимает OpenVDB,
встроенный в Blender (4.4+, проверено на 4.5 и 5.2), дальше обычные объекты Blender.

    python models/kazakh_keychains.py [папка]                 # по умолчанию dist/keychains; сам запускает Blender
    ... --one-plate                                           # все шесть на одной пластине, а не по одной
    blender -b -P models/kazakh_keychains.py -- папка         # только Blender: STL, .blend, картинка
    ... --draft                                               # грубо и быстро, --only=asyq,qoshqar — часть набора

С BAMBU_CLI (путь к bambu-studio) собирает проект для A1 и проверяет его нарезкой.
"""
from __future__ import annotations

import json
import math
import os
import subprocess
import sys
from pathlib import Path

import numpy as np

BLUE, GOLD = "#0098B8", "#F5B80C"
TITLES = {"kiiz_ui": "Киіз үй", "asyq": "Асық", "tumar": "Тұмар", "qoshqar": "Қошқар", "burkit": "Бүркіт", "dombyra": "Домбыра"}
LAYOUT = {"kiiz_ui": (80, 150), "asyq": (125, 150), "tumar": (170, 150), "qoshqar": (80, 100), "burkit": (125, 100), "dombyra": (170, 82)}
FAR = 9.0
RAISE, DEPTH = 0.55, 0.9     # узор выступает на 0,55 мм и утоплен в тело на 0,9 мм


# ================================================================ 2D: линии узора и их поле расстояний
def bez(p0, p1, p2, p3, n=14):
    t = np.linspace(0, 1, n + 1)[:, None]
    p0, p1, p2, p3 = map(np.asarray, (p0, p1, p2, p3))
    return (1 - t) ** 3 * p0 + 3 * (1 - t) ** 2 * t * p1 + 3 * (1 - t) * t ** 2 * p2 + t ** 3 * p3


def spiral(c, r0, r1, a0, turns, n=30):
    t = np.linspace(0, 1, n + 1)
    a, r = math.radians(a0) + 2 * math.pi * turns * t, r0 + (r1 - r0) * t
    return np.stack([c[0] + r * np.cos(a), c[1] + r * np.sin(a)], 1)


def circle(c, r, n=48):
    a = np.linspace(0, 2 * math.pi, n, endpoint=False)
    return np.stack([c[0] + r * np.cos(a), c[1] + r * np.sin(a)], 1)


def horns(at=(0, 0), s=1.0, stem=4.0, w=1.2, flip=False):
    """«Қошқар мүйіз»: стебель и два завитка. Ширина 17·s, высота (stem+8,5)·s; w — толщина линии в мм."""
    c, r = (4.6, stem + 4.4), 3.7
    half = np.concatenate([bez((0, 0), (0, stem * 0.6), (c[0] - r, stem), (c[0] - r, c[1]))[:-1], spiral(c, r, 1.15, 180, -1.05)])
    out = []
    for m in (1, -1):
        p = half * [m * s, -s if flip else s] + at
        out.append((p, w * 1.1, w * 0.95))
    return out


class Field2D:
    """Таблица расстояний до линий [(точки, ширина0, ширина1)] и многоугольников; читается билинейно."""

    def __init__(self, strokes=(), polys=(), step=0.1, pad=2.5):
        pts = np.concatenate([np.asarray(s[0], float) for s in strokes] + [np.asarray(p, float) for p in polys])
        self.lo, self.step = pts.min(0) - pad, step
        n = np.ceil((pts.max(0) + pad - self.lo) / step).astype(int) + 1
        u = (self.lo[0] + np.arange(n[0]) * step)[:, None]
        v = (self.lo[1] + np.arange(n[1]) * step)[None, :]
        t = np.full(n, 99.0, np.float32)

        def seg(a, b):
            d = b - a
            k = np.clip(((u - a[0]) * d[0] + (v - a[1]) * d[1]) / max(d @ d, 1e-9), 0, 1)
            return np.hypot(u - a[0] - k * d[0], v - a[1] - k * d[1]), k
        for p, w0, w1 in strokes:
            p = np.asarray(p, float)
            m = len(p) - 1
            for i in range(m):
                dist, k = seg(p[i], p[i + 1])
                np.minimum(t, dist - (w0 + (w1 - w0) * (i + k) / m) / 2, out=t)
        for p in polys:
            p = np.asarray(p, float)
            dist, inside = np.full(n, 99.0), np.zeros(n, bool)
            for a, b in zip(p, np.roll(p, -1, 0)):
                dist = np.minimum(dist, seg(a, b)[0])
                if a[1] != b[1]:
                    inside ^= ((a[1] > v) != (b[1] > v)) & (u < (b[0] - a[0]) * (v - a[1]) / (b[1] - a[1]) + a[0])
            np.minimum(t, np.where(inside, -dist, dist), out=t)
        self.t, self.n = t, n

    def __call__(self, u, v):
        fu, fv = (u - self.lo[0]) / self.step, (v - self.lo[1]) / self.step
        out = (fu < 0) | (fv < 0) | (fu > self.n[0] - 1.01) | (fv > self.n[1] - 1.01)
        fu, fv = np.clip(fu, 0, self.n[0] - 1.01), np.clip(fv, 0, self.n[1] - 1.01)
        i, j = fu.astype(np.int32), fv.astype(np.int32)
        a, b = fu - i, fv - j
        t = self.t
        r = (t[i, j] * (1 - a) + t[i + 1, j] * a) * (1 - b) + (t[i, j + 1] * (1 - a) + t[i + 1, j + 1] * a) * b
        return np.where(out, np.maximum(r, 1.0), r).astype(np.float32)


# ================================================================ 3D: поле расстояний
def smin(a, b, k):
    h = np.maximum(k - np.abs(a - b), 0) / k
    return np.minimum(a, b) - h * h * k / 4


def smax(a, b, k):
    return -smin(-a, -b, k)


def saw(x, period):
    """Расстояние до ближайшей линии с шагом period."""
    return np.abs((x + period / 2) % period - period / 2)


class Fig:
    def __init__(self, lo, hi, h):
        self.lo, self.h = np.array(lo, float), h
        n = np.ceil((np.array(hi) - lo) / h).astype(int) + 1
        self.X, self.Y, self.Z = np.ogrid[0:n[0], 0:n[1], 0:n[2]]
        self.X, self.Y, self.Z = (np.float32(l + a * h) for l, a in zip(self.lo, (self.X, self.Y, self.Z)))
        self.n = n
        self.body = self.new()
        self.gold = self.new()

    def new(self):
        return np.full(self.n, FAR, np.float32)

    # --- тела
    def sphere(self, c, r):
        return np.sqrt((self.X - c[0]) ** 2 + (self.Y - c[1]) ** 2 + (self.Z - c[2]) ** 2) - r

    def ell(self, c, r, shear=None):
        x, y, z = self.X - c[0], self.Y - c[1], self.Z - c[2]
        if shear:
            x, y = x - shear[0] * z, y - shear[1] * z
        k0 = np.sqrt((x / r[0]) ** 2 + (y / r[1]) ** 2 + (z / r[2]) ** 2)
        k1 = np.sqrt((x / r[0] ** 2) ** 2 + (y / r[1] ** 2) ** 2 + (z / r[2] ** 2) ** 2)
        return k0 * (k0 - 1) / np.maximum(k1, 1e-6)

    def box(self, c, half, r=0.6):
        q = [np.abs(a - c[i]) - half[i] + r for i, a in enumerate((self.X, self.Y, self.Z))]
        o = np.sqrt(np.maximum(q[0], 0) ** 2 + np.maximum(q[1], 0) ** 2 + np.maximum(q[2], 0) ** 2)
        return o + np.minimum(np.maximum(np.maximum(q[0], q[1]), q[2]), 0) - r

    def tube(self, pts, r0, r1=None):
        """Трубка по точкам, радиус r0 → r1; считается только рядом с ней."""
        r1 = r0 if r1 is None else r1
        p = np.asarray(pts, float)
        pad = max(r0, r1) + 3
        a = np.clip(np.floor((p.min(0) - pad - self.lo) / self.h).astype(int), 0, self.n - 1)
        b = np.clip(np.ceil((p.max(0) + pad - self.lo) / self.h).astype(int) + 1, 1, self.n)
        s = tuple(slice(i, j) for i, j in zip(a, b))
        X, Y, Z = self.X[s[0]], self.Y[:, s[1]], self.Z[:, :, s[2]]
        best = np.full(b - a, FAR, np.float32)
        m = len(p) - 1
        for i in range(m):
            d = p[i + 1] - p[i]
            k = np.clip(((X - p[i, 0]) * d[0] + (Y - p[i, 1]) * d[1] + (Z - p[i, 2]) * d[2]) / (d @ d), 0, 1).astype(np.float32)
            q = np.sqrt((X - p[i, 0] - k * d[0]) ** 2 + (Y - p[i, 1] - k * d[1]) ** 2 + (Z - p[i, 2] - k * d[2]) ** 2)
            np.minimum(best, q - (r0 + (r1 - r0) * (i + k) / m), out=best)
        out = self.new()
        out[s] = best
        return out

    def ring(self, c, R=4.0, r=1.65, flat=False):
        """Ушко под кольцо: отверстие 4,7 мм; стоит в плоскости XZ (flat — лежит в XY)."""
        x, y, z = self.X - c[0], self.Y - c[1], self.Z - c[2]
        if flat:
            y, z = z, y
        return np.sqrt((np.sqrt(x ** 2 + z ** 2) - R) ** 2 + y ** 2) - r

    # --- сборка
    def add(self, d, k=0.0):
        self.body = smin(self.body, d, k) if k else np.minimum(self.body, d)

    def add_gold(self, d):
        self.gold = np.minimum(self.gold, d)

    def near(self, fn, band=1.8):
        """fn(x, y, z) только в точках у поверхности тела; остальное — «далеко»."""
        i = np.nonzero(np.abs(self.body) < band)
        o = np.full(self.n, FAR, np.float32)
        o[i] = fn(self.X[i[0], 0, 0], self.Y[0, i[1], 0], self.Z[0, 0, i[2]])
        return o

    def paint(self, fn, up=RAISE, depth=DEPTH):
        """Узор второго цвета: полоса fn < 0 на поверхности тела."""
        o = self.near(fn)
        self.add_gold(np.maximum(np.maximum(o, self.body - up), -(self.body + depth)))

    def emboss(self, fn, h=0.45):
        """Рельеф того же цвета, что тело (h < 0 — канавка)."""
        self.body = self.body - h * np.clip(0.5 - self.near(fn) / 0.5, 0, 1)

    def finish(self, floor=0.0):
        cut = floor - self.Z
        body = np.maximum(np.maximum(self.body, cut), -self.gold)
        return body, np.maximum(self.gold, cut)


# ================================================================ фигурки
def kiiz_ui(h):
    f = Fig((-19.5, -19.5, -1), (19.5, 19.5, 39), h)
    R = 17.2
    side = np.concatenate([[(16.8, 0), (R, 12.4)], bez((R, 12.4), (16.2, 18.5), (10, 23.5), (5.4, 25.6), 20)[1:]])
    prof = Field2D(polys=[np.concatenate([side, side[::-1] * [-1, 1]])], step=0.08)
    rr = np.sqrt(f.X ** 2 + f.Y ** 2)
    f.body = np.broadcast_to(prof(np.broadcast_to(rr, (*f.n[:2], 1)), np.broadcast_to(f.Z, (1, 1, f.n[2]))), f.n).copy()
    f.add(f.ell((0, 0, 25.2), (5.6, 5.6, 2.7)))                          # шаңырақ
    N = 24
    per = 2 * math.pi * R / N

    def ang(x, y):
        return np.arctan2(x, -y) * R                                     # 0 — дверь
    door_half = 5.6

    def kerege(x, y, z):
        u = ang(x, y)
        o = np.minimum(saw(u + z, per), saw(u - z, per)) / math.sqrt(2) - 0.5
        return np.maximum.reduce([o, 1.0 - z, z - 11.4, door_half - np.abs(u)])

    def belts(x, y, z):
        u = ang(x, y)
        lines = np.minimum.reduce([np.maximum(z - 1.2, -z - 1), np.abs(z - 11.6) - 0.6, np.abs(z - 16.4) - 0.6])
        tooth = np.maximum((saw(u, per) - (15.2 - z) * 0.55) * 0.87, 11.9 - z)      # басқұр: зубцы
        return np.where(np.abs(u) < door_half, np.maximum(np.minimum(lines, tooth), 11.0 - z), np.minimum(lines, tooth))

    def uyq(x, y, z):
        r = np.hypot(x, y)
        return np.maximum(saw(np.arctan2(x, -y), 2 * math.pi / 16) * r - 0.55, np.maximum(16.4 - z, r * 0 + z - 26))
    door = Field2D(strokes=horns((0, 1.9), 0.5, 5.0, 1.0), polys=[[(-1.1, 9.0), (0, 7.6), (1.1, 9.0), (0, 10.4)]])

    def door_f(x, y, z):
        u = ang(x, y)
        frame = np.maximum(np.maximum(np.abs(u) - door_half, z - 11.6), -np.maximum(np.maximum(np.abs(u) - 4.4, z - 10.6), 0.9 - z))
        return np.where(y < 0, np.minimum(frame, door(u, z)), FAR)
    for fn in (kerege, belts, uyq):
        f.paint(fn)
    f.paint(door_f, up=0.8)
    f.add_gold(np.sqrt((rr - 5.5) ** 2 + (f.Z - 25.6) ** 2) - 1.15)      # обод шаңырақа
    f.add_gold(f.ring((0, 0, 32.2)))
    f.add_gold(f.ell((0, 0, 27.6), (3.8, 2.9, 1.9)))
    return f.finish()


def asyq(h):
    f = Fig((-15, -12.5, -1), (15, 12.5, 42), h)
    for z, r, x in ((5.2, 7.0, 5.0), (24.6, 6.6, 4.8)):                  # четыре «головки» кости
        for s in (-1, 1):
            f.add(f.tube([(s * x, -3.2, z), (s * x, 3.6, z)], r), 2.0)
    f.add(f.box((0, 0.6, 15), (8.2, 7.0, 11), 4.0), 5.0)
    f.body = smax(f.body, -f.ell((0, -15.5, 15), (8.6, 10.5, 9.5)), 2.5)  # шік — вогнутая сторона
    f.body = smin(f.body, f.ell((0, 5.2, 15), (6.8, 4.6, 9.0)), 3.0)      # бүк — выпуклая
    for s in (-1, 1):
        f.body = smax(f.body, -f.ell((s * 15.6, 0.4, 15), (6.6, 6.5, 6.5)), 2.5)
    front = Field2D(strokes=horns((0, 15.4), 0.62, 2.6, 1.15) + horns((0, 14.6), 0.62, 2.6, 1.15, True),
                    polys=[[(-2.0, 15), (0, 12.6), (2.0, 15), (0, 17.4)]])
    back = Field2D(strokes=horns((0, 15.6), 0.8, 3.0, 1.3) + horns((0, 14.4), 0.8, 3.0, 1.3, True),
                   polys=[[(-2.4, 15), (0, 12.2), (2.4, 15), (0, 17.8)]])
    flank = Field2D(strokes=horns((0, 15.2), 0.5, 2.6, 1.05) + horns((0, 14.8), 0.5, 2.6, 1.05, True))
    f.paint(lambda x, y, z: np.where(y < -0.5, front(x, z), FAR))
    f.paint(lambda x, y, z: np.where(y > 2.5, back(x, z), FAR))
    f.paint(lambda x, y, z: np.where(np.abs(x) > 5.5, flank(y - 0.6, z), FAR))
    f.paint(lambda x, y, z: np.minimum(np.abs(z - 1.7) - 0.6, np.abs(z - 27.4) - 0.55))
    f.add_gold(f.ring((0, 0.2, 34.2)))
    f.add_gold(f.ell((0, 0.2, 29.6), (4.2, 3.2, 1.8)))
    return f.finish()


def rounded_tri(xb, yb, top, r):
    """Треугольник со скруглением: сдвиг внутрь делает поле расстояний (возвращаем вершины и радиус)."""
    k = math.hypot(xb, top - yb)
    rx = xb - r * (k + xb) / (top - yb)
    return [(-rx, yb + r), (rx, yb + r), (0, top - r * k / xb)]


def tumar(h):
    f = Fig((-20.5, -8.5, -1), (20.5, 8.5, 48), h)
    r = 2.6
    tri = Field2D(polys=[rounded_tri(18.5, 9.2, 38.5, r)], pad=6)
    d2 = np.broadcast_to(tri(np.broadcast_to(f.X, (f.n[0], 1, 1)), np.broadcast_to(f.Z, (1, 1, f.n[2]))) - r, (f.n[0], 1, f.n[2]))
    # подушка: к середине треугольник толще
    half = 3.6 + 2.0 * np.sqrt(np.clip(-d2 / 7.5, 0, 1))
    rr = 2.2
    qx, qy = d2 + rr, np.abs(f.Y) - half + rr
    f.body = (np.sqrt(np.maximum(qx, 0) ** 2 + np.maximum(qy, 0) ** 2) + np.minimum(np.maximum(qx, qy), 0) - rr).astype(np.float32)
    f.add(f.box((0, 0, 4.4), (15.6, 3.0, 5.0), 0.8))
    frame = Field2D(polys=[rounded_tri(18.5, 9.2, 38.5, r)], pad=6)
    orn = Field2D(strokes=horns((0, 14.6), 0.78, 2.6, 1.25),
                  polys=[[(-1.6, 27.2), (0, 24.6), (1.6, 27.2), (0, 30.4)], circle((-10.9, 14.7), 1.0), circle((10.9, 14.7), 1.0),
                         [(-7.4, 14.0), (-4.6, 14.0), (-6.0, 16.2)], [(4.6, 14.0), (7.4, 14.0), (6.0, 16.2)]])

    def faces(x, y, z):
        d = frame(x, z) - r
        return np.where(np.abs(y) > 2.0, np.minimum(np.abs(d + 2.5) - 0.6, orn(x, z)), FAR)
    f.paint(faces)
    f.paint(lambda x, y, z: np.where(z > 12.5, np.maximum(np.abs(y) - 0.6, (np.abs(saw(z + x * 0, 4.0)) - 1.3)), FAR))   # строчка по ребру
    f.add_gold(np.maximum(f.box((0, 0, 9.4), (17.2, 4.7, 1.25), 1.0), -f.box((0, 0, 9.4), (14.6, 2.3, 4.0), 0.6)))   # пояс, внутри цельный стержень
    for i in range(8):                                                   # шашақ — бахрома
        x = -14 + 4 * i
        for s in (-1, 1):
            f.add_gold(f.tube([(x, s * 3.0, 3.4), (x, s * 3.0, 8.6)], 1.2, 0.95))
            f.add_gold(f.ell((x, s * 3.0, 1.7), (1.65, 1.75, 2.6)))
    for s in (-1, 1):
        f.add_gold(f.tube([(s * 15.6, 0, 3.4), (s * 15.6, 0, 8.6)], 1.2, 0.95))
        f.add_gold(f.ell((s * 15.6, 0, 1.7), (1.75, 1.65, 2.6)))
    f.add_gold(f.ring((0, 0, 40.4)))
    f.add_gold(f.ell((0, 0, 35.6), (3.9, 3.4, 2.4)))
    return f.finish()


def qoshqar(h):
    """Лежащий баран — как каменные изваяния қойтас. Морда к +X."""
    f = Fig((-23, -14, -1), (25, 14, 36), h)
    f.add(f.ell((-3, 0, 7.8), (16.5, 9.6, 10.6)))
    f.add(f.ell((11, 0, 9), (7.4, 7.2, 10.5)), 4.0)                      # грудь
    f.add(f.tube([(9, 0, 13), (13, 0, 21.5)], 7.0, 5.4), 3.0)            # шея
    for s in (-1, 1):
        f.add(f.ell((-9.5, s * 6.2, 6.4), (7.4, 5.0, 7.0)), 1.6)         # бёдра
        f.add(f.ell((7.5, s * 5.6, 6.4), (5.2, 4.6, 7.2)), 1.6)          # плечи
        f.add(f.tube([(7, s * 4.6, 1.9), (17.5, s * 4.0, 1.9)], 2.6, 2.3), 1.0)
        f.add(f.tube([(-8, s * 9.2, 1.7), (1.8, s * 9.8, 1.7)], 2.5, 2.1), 0.8)
    f.add(f.ell((-19, 0, 7.2), (3.2, 5.0, 6.0)), 2.0)                    # курдюк
    # завитки шерсти на спине, шее и крупе (в развёртке вокруг оси X)
    curls = []
    for i in range(-6, 5):
        for j in range(-4, 5):
            c = (i * 4.3 + (2.15 if j % 2 else 0), j * 3.9)
            curls.append((spiral(c, 1.65, 0.35, 40 * i + 70 * j, 1.25, 14), 0.8, 0.7))
    wool = Field2D(strokes=curls)

    def wool_f(x, y, z):
        v = np.arctan2(y, z - 4.0) * 10.5
        return np.maximum(np.maximum(wool(x, v), np.abs(v) - 13.2), np.maximum(5.0 - z, x - 9.0))
    flank = Field2D(strokes=horns((-1.2, 4.0), 0.62, 2.6, 1.15), polys=[[(-2.3, 12.6), (-1.2, 11.2), (-0.1, 12.6), (-1.2, 14.0)]])
    f.emboss(lambda x, y, z: np.where(flank(x, z) < 1.2, FAR, wool_f(x, y, z)))
    f.add(f.tube([(12.8, 0, 23.2), (18.6, 0, 16.6)], 5.0, 3.3), 1.5)     # голова
    f.add(f.ell((18.7, 0, 16.0), (2.9, 3.3, 2.9)), 1.5)
    f.paint(lambda x, y, z: np.where(np.abs(y) > 5.0, flank(x, z), FAR))
    for s in (-1, 1):
        # рог: от темени назад, вниз и вперёд, к концу тоньше
        n = 44
        t = np.linspace(0, 1, n + 1)
        a = math.radians(75) + 2 * math.pi * 1.3 * t
        r = 6.9 + (1.3 - 6.9) * t ** 0.9
        y = 2.2 + 4.6 * np.clip(t * 5, 0, 1) ** 0.7 + 1.2 * t
        horn = np.stack([11.0 + r * np.cos(a), s * y, 20.4 + r * np.sin(a)], 1)
        d = f.tube(horn, 2.35, 1.15)
        f.add_gold(d)
        f.add(f.ell((11.0, s * 4.6, 19.6), (6.4, 2.6, 6.6)), 1.0)        # опора за завитком
        f.add_gold(f.sphere((17.2, s * 3.75, 20.6), 0.95))               # глаз
        f.add(f.tube([(15.0, s * 4.2, 22.2), (18.0, s * 3.4, 22.1)], 0.75), 0.6)   # веко
        f.body = np.maximum(f.body, -f.sphere((21.4, s * 1.4, 16.9), 0.55))         # ноздря
        for hoof in ((17.5, s * 4.0, 1.9), (1.8, s * 9.8, 1.7)):
            f.add_gold(np.maximum(f.sphere(hoof, 2.75), hoof[0] - 0.2 - f.X))       # копыта
    f.body = np.maximum(f.body, -f.tube([(21.6, 0, 14.6), (20.4, 2.6, 14.4), (17.6, 3.9, 14.9)], 0.35))   # рот
    f.body = np.maximum(f.body, -f.tube([(21.6, 0, 14.6), (20.4, -2.6, 14.4), (17.6, -3.9, 14.9)], 0.35))
    f.add_gold(f.ring((-4.5, 0, 22.3)))
    f.add_gold(f.ell((-4.5, 0, 18.1), (4.0, 3.0, 1.7)))
    return f.finish()


def burkit(h):
    """Беркут на подставке, крылья сложены. Смотрит в сторону −Y."""
    f = Fig((-14, -14, -1), (14, 14, 45), h)
    f.add(f.ell((0, 0.4, 14.5), (8.4, 7.6, 13.0)))
    f.add(f.ell((0, -2.4, 17), (6.4, 6.2, 8.5)), 3.0)                    # грудь
    f.add(f.ell((0, 6.4, 8.0), (5.2, 3.0, 9.5), shear=(0, -0.22)), 1.5)   # хвост
    for s in (-1, 1):
        f.add(f.ell((s * 3.6, -3.6, 5.4), (3.2, 3.4, 4.6)), 1.5)         # «штаны»
    chest = []
    for j in range(8):
        for i in range(-3, 4):
            c = (i * 2.9 + (1.45 if j % 2 else 0), 8.6 + j * 2.0)
            chest.append((spiral(c, 1.45, 1.45, 180, 0.5, 8), 0.6, 0.6))
    scale = Field2D(strokes=chest)
    f.emboss(lambda x, y, z: np.where((y < 0) & (np.abs(x) < 7.2), scale(x, z), FAR), 0.4)
    nape = Field2D(strokes=[(spiral((i * 2.6 + (1.3 if j % 2 else 0), 17.5 + j * 1.9), 1.3, 1.3, 180, 0.5, 8), 0.55, 0.55)
                            for j in range(9) for i in range(-3, 4)])
    # крылья
    wings = f.new()
    for s in (-1, 1):
        wings = np.minimum(wings, f.ell((s * 7.4, 1.8, 14.6), (3.0, 6.6, 12.2), shear=(s * 0.10, -0.24)))
    f.body = smin(f.body, wings, 0.5)
    rows = []
    for j in range(3):                                                   # кроющие перья — дуги
        for i in range(-3, 4):
            c = (i * 3.0 + (1.5 if j % 2 else 0), 22.6 - j * 2.6)
            rows.append((spiral(c, 1.5, 1.5, 180, 0.5, 8), 0.95, 0.95))
    quills = [(np.array([(-5.4 + 2.05 * i, 14.6 - 0.25 * abs(i - 2)), (-4.4 + 1.75 * i, 3.2 + 0.7 * abs(i - 3.4))]), 1.05, 0.9) for i in range(6)]
    feathers = Field2D(strokes=rows + quills)

    def wing_f(x, y, z):
        v = y - 1.8 + (z - 14.6) * 0.24                                  # поперёк крыла; на рёбрах узор не тянем
        return np.where(np.abs(x) > 6.0 + (z - 14) * 0.10, np.maximum(feathers(v, z), np.abs(v) - np.where(z > 17.5, 3.9, 4.9)), FAR)
    f.paint(wing_f)
    tail = Field2D(strokes=[(np.array([(x * 0.75, 13.0), (x, 4.0)]), 0.95, 1.1) for x in (-3.4, -1.15, 1.15, 3.4)])
    f.paint(lambda x, y, z: np.where((y > 5.2) & (np.abs(x) < 4.6), tail(x, z), FAR))
    backo = Field2D(strokes=horns((0, 14.4), 0.52, 2.6, 1.05))
    f.paint(lambda x, y, z: np.where((y > 3.0) & (np.abs(x) < 5.2), backo(x, z), FAR))
    # голова
    f.add(f.ell((0, -1.4, 28.4), (5.5, 5.9, 5.6)), 3.0)
    f.emboss(lambda x, y, z: np.where((y > 0.5) & (np.abs(x) < 6.4) & (z > 20.6), nape(x, z), FAR), 0.35)
    for s in (-1, 1):
        f.add(f.tube([(s * 1.2, -7.0, 29.9), (s * 5.0, -4.2, 31.0)], 0.95, 0.8), 0.8)   # надбровье
        f.add_gold(f.sphere((s * 3.35, -5.7, 28.9), 1.15))
    beak = [(0, -5.4, 28.4), (0, -7.2, 28.3), (0, -8.6, 27.4), (0, -9.0, 25.9)]
    f.add_gold(smin(f.tube(beak, 2.3, 0.75), f.ell((0, -6.2, 27.4), (2.5, 2.0, 2.2)), 0.8))
    f.body = np.where(f.gold < 0.0, np.maximum(f.body, -f.gold), f.body)
    # подставка и лапы
    f.add(np.maximum(np.sqrt(f.X ** 2 + (f.Y - 0.6) ** 2) - 10.6, np.abs(f.Z - 1.4) - 1.9))
    f.paint(lambda x, y, z: np.where(z < 3.0, np.maximum(np.abs(z - 1.5) - 0.7, np.hypot(x, y - 0.6) * -1 + 9.4), FAR))
    for s in (-1, 1):
        for dx in (-1.9, 0, 1.9):
            f.add_gold(f.tube([(s * 3.7, -5.2, 4.4), (s * 3.7 + dx * 0.7, -7.0, 4.3), (s * 3.7 + dx, -8.6, 3.6)], 1.15, 0.8))
    f.add_gold(f.ring((0, -0.8, 37.4)))
    f.add_gold(f.ell((0, -0.8, 33.4), (3.6, 2.8, 1.6)))
    return f.finish()


def dombyra(h):
    """Печатается декой вниз: лицо со струнами — первые слои у стола, выпуклая спинка сверху."""
    f = Fig((-14, -24, -1), (14, 56, 11), h)
    f.add(f.ell((0, -9.4, 0), (11.8, 12.4, 9.4)))
    f.add(f.tube([(0, -4, -0.5), (0, 11, 0.4)], 8.0, 3.4), 3.0)
    f.add(f.box((0, 22, 0.6), (3.1, 16.5, 4.3), 2.4), 2.0)               # гриф
    f.add(f.box((0, 41.0, 0.6), (4.6, 5.2, 4.3), 2.0), 2.5)              # головка
    # канавки между клёпками спинки
    f.emboss(lambda x, y, z: np.where((z > 1.6) & (y < 8), saw(np.arctan2(x, z + 3) * np.hypot(x, z + 3), 3.3) - 0.3 + np.clip(-19 - y, 0, 1), FAR), -0.4)
    back = Field2D(strokes=horns((0, -9.0), 0.74, 3.0, 1.35) + horns((0, -10.2), 0.62, 2.4, 1.3, True),
                   polys=[[(-1.7, -9.6), (0, -11.8), (1.7, -9.6), (0, -7.4)], [(-1.2, 5.4), (0, 2.6), (1.2, 5.4), (0, 8.2)]])
    f.paint(lambda x, y, z: np.where(z > 2.0, back(x, y), FAR), up=0.6)
    f.paint(lambda x, y, z: np.where((z > 1.6) & (y > 12) & (y < 35), np.maximum(saw(y - 14, 4.4) - 0.55, np.abs(y - 23) - 11), FAR), up=0.35, depth=0.6)
    # лицо: вклад в первые 3 слоя
    side = []
    for m in (1, -1):
        hook = np.concatenate([bez((7.0, -15.6), (9.0, -11), (8.2, -5.6), (5.4, -5.4)), spiral((5.6, -7.4), 2.0, 0.9, 95, 0.75, 14)])
        side.append((hook * [m, 1], 1.1, 1.0))
    lines = [([(-1.2, -14.6), (-1.2, 39.6), (-3.8, 39.6)], 0.9, 0.9), ([(1.2, -14.6), (1.2, 42.8), (3.8, 42.8)], 0.9, 0.9),
             ([(-3.8, -14.9), (3.8, -14.9)], 1.5, 1.5), (np.concatenate([circle((0, -3.4), 2.7), [(2.7, -3.4)]]), 1.0, 1.0)]
    lines += [([(-2.6, y), (2.6, y)], 0.85, 0.85) for y in (10.5, 14.6, 18.2, 21.4, 24.4, 27.2, 29.8, 35.6)]
    face = Field2D(strokes=side + lines + horns((0, -20.0), 0.36, 2.2, 0.95))
    F = np.broadcast_to(face(np.broadcast_to(f.X, (*f.n[:2], 1)), np.broadcast_to(f.Y, (*f.n[:2], 1))), (*f.n[:2], 1))
    f.add_gold(np.maximum(np.maximum(F, f.Z - 0.55), f.body + 0.5).astype(np.float32))
    for a, b in (((-4.2, 39.6), (-9.6, 39.6)), ((4.2, 42.8), (9.6, 42.8))):   # құлақ — колки
        f.add_gold(f.tube([(*a, 1.3), (*b, 1.3)], 1.5, 1.9))
    f.add_gold(f.ring((0, 49.2, 1.3), flat=True))
    return f.finish()


FIGURES = {"kiiz_ui": kiiz_ui, "asyq": asyq, "tumar": tumar, "qoshqar": qoshqar, "burkit": burkit, "dombyra": dombyra}


def overhang(solid, h) -> str:
    """Где печать повиснет в воздухе: клетки слоя, под которыми нет опоры в пределах ~60° от вертикали."""
    r = 2
    worst, total, where = 0.0, 0.0, None
    for k in range(1, solid.shape[2]):
        cur, prev = solid[:, :, k], solid[:, :, k - 1]
        if not cur.any() or not prev.any():
            continue
        d = prev.copy()
        for i in range(1, r + 1):
            d[i:] |= prev[:-i]
            d[:-i] |= prev[i:]
        e = d.copy()
        for i in range(1, r + 1):
            e[:, i:] |= d[:, :-i]
            e[:, :-i] |= d[:, i:]
        bad = cur & ~e
        a = bad.sum() * h * h
        total += a
        if a > worst:
            worst, where = a, (k, np.argwhere(bad).mean(0))
    return f"нависания {total:.0f} мм², худший слой {worst:.1f} мм²" + (f" @ {where[0]}, {where[1].round()}" if where else "")


# ================================================================ Blender
def blender_main(out: Path, draft: bool, only: list[str], fast: bool = False) -> None:
    import time

    import bmesh
    import bpy
    import openvdb
    from mathutils import Matrix

    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.preferences.filepaths.save_version = 0
    scene = bpy.context.scene
    scene.name = "Печать"
    scene.unit_settings.system, scene.unit_settings.scale_length, scene.unit_settings.length_unit = "METRIC", 0.001, "MILLIMETERS"
    h = 0.32 if draft else 0.16

    def material(name, hexc, rough=0.38):
        m = bpy.data.materials.new(name)
        m.use_nodes = True
        b = m.node_tree.nodes["Principled BSDF"]
        srgb = [int(hexc[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        b.inputs["Base Color"].default_value = (*[c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in srgb], 1)
        b.inputs["Roughness"].default_value = rough
        m.diffuse_color = b.inputs["Base Color"].default_value
        return m
    mats = {"1_telo": material("PLA 1 — тело", BLUE), "2_uzor": material("PLA 2 — узор", GOLD)}

    def mesh(field, lo, name):
        for ax in range(3):                                              # лёгкое сглаживание: нет касаний «ребро в ребро»
            f1, f2 = [slice(None)] * 3, [slice(None)] * 3
            f1[ax], f2[ax] = slice(2, None), slice(None, -2)
            mid = [slice(None)] * 3
            mid[ax] = slice(1, -1)
            sm = field.copy()
            sm[tuple(mid)] = 0.7 * field[tuple(mid)] + 0.15 * (field[tuple(f1)] + field[tuple(f2)])
            field = sm
        g = openvdb.FloatGrid(1.0)
        g.copyFromArray(field)
        p, t, q = g.convertToPolygons(0.0, 0.0)
        me = bpy.data.meshes.new(name)
        me.from_pydata(p * h + lo, [], [tuple(f) for f in t.tolist()] + [tuple(f) for f in q.tolist()])
        ob = bpy.data.objects.new(name, me)
        scene.collection.objects.link(ob)
        bm = bmesh.new()
        bm.from_mesh(me)
        for v in bm.verts:                                               # дно ровно на столе
            if abs(v.co.z) < h * 0.6:
                v.co.z = 0.0
        # крошки мельче 0,3 мм³ не печатаются — убираем
        seen, junk = set(), []
        for v in bm.verts:
            if v in seen:
                continue
            comp, todo = [], [v]
            seen.add(v)
            while todo:
                a = todo.pop()
                comp.append(a)
                for e in a.link_edges:
                    b = e.other_vert(a)
                    if b not in seen:
                        seen.add(b)
                        todo.append(b)
            size = np.ptp(np.array([c.co for c in comp]), axis=0)
            if size.prod() < 0.3 or size.max() < 0.8:
                junk += comp
        bmesh.ops.delete(bm, geom=junk, context="VERTS")
        bm.normal_update()
        if bm.calc_volume(signed=True) < 0:
            bmesh.ops.reverse_faces(bm, faces=bm.faces)
        bmesh.ops.triangulate(bm, faces=bm.faces)
        bm.to_mesh(me)
        n0 = len(bm.faces)
        bm.free()
        if not draft:                                                    # лишние треугольники убираем, форма та же
            md = ob.modifiers.new("d", "DECIMATE")
            md.ratio = min(1.0, max(0.22, 40000 / n0))
            dm = bpy.data.meshes.new_from_object(ob.evaluated_get(bpy.context.evaluated_depsgraph_get()))
            ob.modifiers.clear()
            ob.data = me = dm
        me.name = name
        me.polygons.foreach_set("use_smooth", [True] * len(me.polygons))
        me.set_sharp_from_angle(angle=math.radians(35))
        return ob

    stl = out / "stl"
    stl.mkdir(parents=True, exist_ok=True)
    parts = {}
    for key in only:
        t0 = time.time()
        body, gold = FIGURES[key](h)
        lo = {"kiiz_ui": (-19.5, -19.5, -1), "asyq": (-15, -12.5, -1), "tumar": (-20.5, -8.5, -1), "qoshqar": (-23, -14, -1),
              "burkit": (-14, -14, -1), "dombyra": (-14, -24, -1)}[key]
        print(f"[{key}] {overhang(np.minimum(body, gold) < 0, h)}")
        for kind, fld in (("1_telo", body), ("2_uzor", gold)):
            ob = mesh(fld, np.array(lo), f"{key}_{kind}")
            ob.data.materials.append(mats[kind])
            parts[(key, kind)] = ob
            bpy.ops.object.select_all(action="DESELECT")
            ob.select_set(True)
            bpy.ops.wm.stl_export(filepath=str(stl / f"{key}_{kind}.stl"), export_selected_objects=True, forward_axis="Y", up_axis="Z")
        print(f"[{key}] {time.time() - t0:.0f} с, треугольников {[len(parts[(key, k)].data.polygons) for k in mats]}")
    for (key, _), ob in parts.items():
        ob.location = (*LAYOUT[key], 0)

    # вторая сцена — показ: верхний ряд лицом, нижний спиной
    show = bpy.data.scenes.new("Показ")
    order = [k for k in ("kiiz_ui", "asyq", "dombyra", "tumar", "burkit", "qoshqar") if k in only]
    width = {"kiiz_ui": 42, "asyq": 30, "dombyra": 32, "tumar": 42, "burkit": 32, "qoshqar": 50}
    total = sum(width[k] for k in order)
    for row in (0, 1):
        x = -total / 2
        for key in order:
            x += width[key] / 2
            turn = {0: 14 if key != "qoshqar" else -16, 1: 194 if key != "qoshqar" else 160}[row]
            m = Matrix.Translation((x, row * -135, 0)) @ Matrix.Rotation(math.radians(turn), 4, "Z")
            if key == "dombyra":                                         # поставить на торец, декой к зрителю
                m = m @ Matrix.Translation((0, 0, 21.8)) @ Matrix.Rotation(math.radians(180), 4, "Z") @ Matrix.Rotation(math.radians(90), 4, "X")
            for kind in mats:
                o = bpy.data.objects.new(f"показ_{key}_{kind}_{row}", parts[(key, kind)].data)
                o.matrix_world = m
                show.collection.objects.link(o)
            x += width[key] / 2
    me = bpy.data.meshes.new("table")
    me.from_pydata([(-900, -900, -0.02), (900, -900, -0.02), (900, 900, -0.02), (-900, 900, -0.02)], [], [(0, 1, 2, 3)])
    me.materials.append(material("Фон", "#E9E5DD", 0.8))
    show.collection.objects.link(bpy.data.objects.new("фон", me))
    show.world = bpy.data.worlds.new("w")
    show.world.use_nodes = True
    show.world.node_tree.nodes["Background"].inputs[0].default_value = (1, 1, 1, 1)
    show.world.node_tree.nodes["Background"].inputs[1].default_value = 0.5
    for rot, e in (((50, 0, -40), 2.4), ((60, 0, 55), 0.7)):
        li = bpy.data.lights.new("sun", "SUN")
        li.energy, li.angle = e, 0.15
        lo_ = bpy.data.objects.new("sun", li)
        lo_.rotation_euler = [math.radians(a) for a in rot]
        show.collection.objects.link(lo_)
    cam = bpy.data.cameras.new("cam")
    cam.type, cam.ortho_scale, cam.clip_end = "ORTHO", max(total, 120) + 6, 3000
    co = bpy.data.objects.new("cam", cam)
    el = math.radians(62)
    aim = np.array([0, -67, 28 if "dombyra" in only else 18])
    co.location = aim + 800 * np.array([0, -math.sin(el), math.cos(el)])
    co.rotation_euler = (el, 0, 0)
    show.collection.objects.link(co)
    show.camera = co
    show.render.engine = "CYCLES"
    show.cycles.device, show.cycles.samples, show.cycles.use_denoising = "CPU", 16 if draft or fast else 96, True
    show.view_settings.view_transform = "Standard"
    show.render.resolution_x, show.render.resolution_y = (1500, 1000) if draft or fast else (2400, 1600)
    show.render.filepath = str(out / "preview.png")
    bpy.ops.wm.save_as_mainfile(filepath=str(out / "kazakh_keychains.blend"))
    bpy.ops.render.render(write_still=True, scene=show.name)


# ================================================================ проверка и 3MF
def check(name: str, body, gold) -> tuple[str, float]:
    out = []
    for part, t in (("тело", body), ("узор", gold)):
        assert t.is_watertight and t.is_winding_consistent and t.volume > 0, f"{name}: {part} не замкнуто"
        out.append(f"{part} {t.volume / 1000:.1f} см³")
    top = max(body.bounds[1][2], gold.bounds[1][2])
    assert abs(min(body.bounds[0][2], gold.bounds[0][2])) < 0.02, f"{name}: не стоит на столе"
    w, d = np.maximum(body.bounds[1], gold.bounds[1])[:2] - np.minimum(body.bounds[0], gold.bounds[0])[:2]
    return f"{TITLES[name]}: {w:.1f} × {d:.1f} × {top:.1f} мм, " + ", ".join(out), float(top)


def main() -> None:
    import trimesh
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from sulzer_pump import write_3mf
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    flags = [a for a in sys.argv[1:] if a.startswith("--")]
    out = Path(args[0] if args else "dist/keychains").resolve()
    out.mkdir(parents=True, exist_ok=True)
    if "--no-blender" not in flags:
        r = subprocess.run([os.environ.get("BLENDER", "blender"), "-b", "--python-exit-code", "1", "-P", __file__, "--", str(out), *flags],
                           capture_output=True, text=True)
        print("\n".join(x for x in r.stdout.splitlines() if x.startswith("[")))
        if r.returncode:
            raise SystemExit("Blender не справился:\n" + (r.stdout + r.stderr)[-3000:])
    if any(f.startswith("--only") for f in flags):
        return
    assemblies, objs = [], []
    together = "--one-plate" in flags                                    # все на одной пластине; обычно — каждому своя
    for i, (name, title) in enumerate(TITLES.items(), 1):
        b, g = (trimesh.load(out / "stl" / f"{name}_{s}.stl") for s in ("1_telo", "2_uzor"))
        line, top = check(name, b, g)
        print(line)
        lo, hi = np.minimum(b.bounds[0], g.bounds[0]), np.maximum(b.bounds[1], g.bounds[1])
        c = (lo + hi) / 2
        for m in (b, g):
            m.apply_translation([-c[0], -c[1], 0])
        x, y = LAYOUT[name]
        assemblies.append((title, [("Тело — цвет 1", b), ("Узор — цвет 2", g)], (x, y)))
        objs.append({"name": title, "plate": 1 if together else i, "offset": (x - 128, y - 128) if together else (0, 0), "height": top,
                     "parts": [{"name": "Тело — цвет 1", "filament": 1}, {"name": "Узор — цвет 2", "filament": 2}]})
    generic = out / "kazakh_keychains.3mf"
    write_3mf(generic, assemblies, "Казахские брелоки")
    if os.environ.get("BAMBU_CLI"):
        from bambu_project import build
        spec = {"colors": [BLUE, GOLD], "plate_names": {"1": "Брелоки"} if together else {str(i): t for i, t in enumerate(TITLES.values(), 1)}, "objects": objs}
        rep = build(generic, out / f"kazakh_keychains_A1{'' if together else '_po_odnomu'}.3mf", spec, os.environ["BAMBU_CLI"].split(),
                    "Bambu Lab A1 0.4 nozzle", "0.16mm Optimal @BBL A1", "Bambu PLA Basic @BBL A1")
        (out / "slice_report.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1))
        for p in rep:
            print(f"A1, пластина {p['plate']}: {p['time_s'] // 3600} ч {p['time_s'] % 3600 // 60} мин, {p['weight_g']} г,", p["filaments"])


if __name__ == "__main__":
    if "bpy" in sys.modules:
        a = sys.argv[sys.argv.index("--") + 1:]
        pick = [x.split("=", 1)[1].split(",") for x in a if x.startswith("--only=")]
        blender_main(Path(a[0]), "--draft" in a, pick[0] if pick else list(FIGURES), "--fast-render" in a)
    else:
        main()
