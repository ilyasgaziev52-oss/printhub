"""Брелок «Асық»: голубая коробочка и золотая крышка, пара к юрте (yurt_keychain.py). Две детали PLA, без клея.

Форма — по асыку-шкатулке REVER: в плане буква S с двумя выступами по диагонали, крышка седлом с валиком по краю,
бока вогнутые. Пропорции 90 × 60 × 60, длина брелока 36 мм.

  * коробочка (голубая) — бока с выпуклым узором, орнамент на дне, столбики узора крышки и ушко;
  * крышка (золотая) — седло и тело, которое садится внутрь коробочки.

Крышка вставляется сверху, узор и ушко коробочки проходят сквозь неё. Кольцо, продетое в ушко, не даёт крышке выйти.
Обе детали печатаются как стоят, без поддержек.

    python3 models/asyk_keychain.py [папка]
"""
from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path

import numpy as np
from manifold3d import CrossSection, JoinType, Manifold, Mesh, OpType
from scipy.interpolate import splev, splprep
from scipy.ndimage import gaussian_filter
from skimage.draw import polygon2mask
from skimage.measure import marching_cubes

sys.path.insert(0, str(Path(__file__).resolve().parent))
from yurt_keychain import ROOT, catalog, disc, poly, tidy, to_trimesh, union2  # noqa: E402

GAP = 0.2               # зазор на сторону
U = 12.0                # половина ширины: 24 мм; длина 36
Z_SEAM = 13.4           # шов крышки
Z_TOP = 20.4            # валик крышки
FLOOR = 2.4             # дно коробочки
WAIST = 0.8             # вогнутость боков
WALL = 1.25             # стенка в самом тонком месте
RISE = 0.5              # узор выше крышки
RELIEF = 0.7            # узор боков
RIB = 0.12              # натяг рёбрышек
LOBE = (-1.10, -0.58)   # выступ (второй — напротив)
LOOP, LOOP_A, LOOP_Z = (-12.7, -0.6), 76, 23.2     # ушко: место, поворот, высота центра отверстия
RND = JoinType.Round


# ================================================================ форма
def outline() -> CrossSection:
    """Контур сверху: у каждого конца выступ в свою сторону, рядом с ним выемка. Половины повёрнуты на 180°."""
    h = np.array([(-1.50, -0.42), (-1.42, -0.80), (-1.16, -1.00), (-0.88, -0.90), (-0.68, -0.66), (-0.42, -0.56), (-0.05, -0.68),
                  (0.42, -0.86), (0.90, -0.84), (1.27, -0.55), (1.46, -0.10)])
    p = np.vstack([h, -h])
    t, _ = splprep(np.vstack([p, p[:1]]).T * U, s=0.12, per=True)
    return poly(np.stack(splev(np.linspace(0, 1, 360, endpoint=False), t), 1)).simplify(0.005)


def lid_height(x: np.ndarray, y: np.ndarray, m: CrossSection) -> np.ndarray:
    """Высота крышки: скруглённый край, валик вдоль него, седло посередине, выступы повыше."""
    h = x[1] - x[0]
    X, Y = np.meshgrid(x, y, indexing="ij")
    ins = polygon2mask(X.shape, (max(m.to_polygons(), key=len) - [x[0], y[0]]) / h)
    # точное расстояние до контура: по пиксельному валик выходил рябым
    q = max(m.to_polygons(), key=len)
    a, b = q, np.roll(q, -1, 0)
    e = b - a
    G = np.stack([X.ravel(), Y.ravel()], 1)
    d2 = np.full(len(G), 1e9)
    for p0, v in zip(a, e):
        t = np.clip(((G - p0) @ v) / (v @ v), 0, 1)
        d2 = np.minimum(d2, ((G - p0 - t[:, None] * v) ** 2).sum(1))
    d = np.sqrt(d2).reshape(X.shape) * ins
    r = 5.0
    dd = np.clip(d, 0, r)
    edge = np.sqrt(np.maximum(r * r - (r - dd) ** 2, 0)) - r                   # круглый бок крышки
    t = np.clip((gaussian_filter(d, 1.0 / h) - 2.8) / 4.4, 0, 1)
    dish = 1.9 * t * t * (3 - 2 * t)
    lobes = sum(np.exp(-((X - s * LOBE[0] * U) ** 2 + (Y - s * LOBE[1] * U) ** 2) / 2 / 3.8 ** 2) for s in (1, -1))
    sag = 1.3 * (1 - np.clip(np.abs(X) / 13, 0, 1) ** 2)                      # вдоль — прогиб седла
    H = Z_TOP + edge + gaussian_filter(-dish + 1.0 * lobes - sag, 0.6 / h)
    return np.where(ins, H, Z_TOP - r - 3)


def lid_top(m: CrossSection, grow: float = 0.0, h: float = 0.2) -> Manifold:
    x, y, z = np.arange(-19.5, 19.51, h), np.arange(-13.5, 13.51, h), np.arange(Z_SEAM - 1.5, Z_TOP + 3, h)
    H = lid_height(x, y, m.offset(0.12, RND)) + grow
    F = np.minimum(np.minimum(H[:, :, None] - z[None, None], 1.0), (z - z[0])[None, None] - 0.01)
    F[0], F[-1], F[:, 0], F[:, -1], F[:, :, -1] = -1, -1, -1, -1, -1
    v, f, *_ = marching_cubes(F, 0, spacing=(h, h, h))
    v = v + [x[0], y[0], z[0]]
    t = Manifold(Mesh(v.astype(np.float32), f.astype(np.uint32)))
    return (t if t.volume() > 0 else Manifold(Mesh(v.astype(np.float32), f[:, ::-1].astype(np.uint32)))).simplify(0.012)


def loft(cs: CrossSection, prof, h: float = 0.12) -> Manifold:
    """Тело из слоёв: на высоте z контур сдвинут на prof(z)."""
    z0, z1 = prof[0][0], prof[-1][0]
    n = max(1, round((z1 - z0) / h))
    out = []
    for i in range(n):
        a, b = z0 + (z1 - z0) * i / n, z0 + (z1 - z0) * (i + 1) / n
        c = cs.offset(float(np.interp((a + b) / 2, *zip(*prof))), RND).simplify(0.008)
        out.append(c.extrude(b - a + (0.01 if i < n - 1 else 0)).translate((0, 0, a)))
    return Manifold.batch_boolean(out, OpType.Add)


# ================================================================ детали
def build() -> tuple[Manifold, Manifold]:
    m = outline()
    inner = -(WAIST + WALL)                                                             # гнездо: стенка в талии WALL
    # ---------------------------------------------------- коробочка
    z = np.linspace(0, Z_SEAM - 0.35, 24)
    side = [-WAIST * math.sin(math.pi * min(1, max(0, (q - 2.6) / (Z_SEAM - 2.6)))) ** 1.3 - 1.6 * max(0, 1 - q / 2.6) ** 1.2 for q in z]
    box = loft(m, list(zip(z, side)))
    zb = Z_SEAM + 0.3 + inner - GAP                                                      # фаска под крышку 45°
    # выпуклый узор на длинных боках; снизу скошен, чтобы печатался без опор
    figs = [(catalog(n, 15.4, 8.2, 3.7, bold=0.05, line=0.6, gap=0.6), turn) for n, turn in (("0095", 0), ("0181", 180))]
    for t in np.linspace(0.1, RELIEF, 6):
        wall = loft(m, [(a, b + float(t)) for a, b in zip(z, side) if 1.8 < a], 0.24)
        for c, turn in figs:
            f = union2([c.translate((0, -(RELIEF - t) * q)) for q in (0, 0.5, 1.0, 1.4)]).simplify(0.01)
            f = f.extrude(12).rotate((90, 0, 0)).translate((0, -2, 0)).rotate((0, 0, 8)).translate((6.4, -2.4, 0)).rotate((0, 0, turn))
            box += f ^ wall
    box -= loft(m, [(FLOOR, inner), (zb, inner), (Z_SEAM - 0.35, -0.42), (Z_SEAM + 0.5, -0.42)])
    # столбики узора крышки
    seat = m.offset(inner, RND)
    motif = catalog("0095", 14.0, 10.6, -5.2, bold=-0.13, line=0.7, gap=0.5).rotate(-16).translate((1.2, -0.4)) ^ seat.offset(-1.1, RND)
    motif = union2([c for c in motif.offset(-0.3, RND).offset(0.3, RND).decompose() if c.area() > 2.0])
    box += motif.extrude(30).translate((0, 0, FLOOR - 0.4)) ^ lid_top(m, RISE) + seat.extrude(Z_SEAM)
    # ушко: стойка сквозь крышку у выступа, отверстие каплей
    ex, ey = LOOP
    zc = LOOP_Z
    prof = CrossSection.batch_hull([disc(0, zc, 4.0, 48), poly([(-4.0, FLOOR - 0.4), (4.0, FLOOR - 0.4), (4.0, FLOOR), (-4.0, FLOOR)])])
    eye = CrossSection.batch_hull([disc(0, zc, 2.35, 40), poly([(-0.1, zc + 3.25), (0.1, zc + 3.25), (0, zc + 3.3)])])
    post = lambda c, t: c.extrude(t).translate((0, 0, -t / 2)).rotate((90, 0, 0)).rotate((0, 0, LOOP_A)).translate((ex, ey, 0))  # noqa: E731
    box += post(prof, 3.0) - post(eye, 9)
    # орнамент на дне: двускатные канавки
    mark = catalog("0026", 11.4, 11.4, -5.7, line=0.6, gap=0.7).rotate(-16)
    box -= mark.extrude(1.32).translate((0, 0, -1.0))
    for i in range(1, 16):
        c = mark.offset(-0.115 * i, RND).simplify(0.01)
        if c.area() < 0.05:
            break
        box -= c.extrude(0.14).translate((0, 0, 0.3 + 0.12 * (i - 1)))

    # ---------------------------------------------------- крышка
    z0 = FLOOR + GAP / 2
    lid = lid_top(m) ^ m.extrude(40).translate((0, 0, Z_SEAM + 0.28))
    lid += loft(m, [(z0, inner - GAP), (zb, inner - GAP), (Z_SEAM + 0.3, 0.0)])
    ring = seat.offset(-GAP, RND)
    p = max(ring.to_polygons(), key=len)
    s = np.concatenate([[0], np.cumsum(np.linalg.norm(np.diff(np.vstack([p, p[:1]]), axis=0), axis=1))])
    for k in range(10):
        q = np.array([np.interp((k + 0.5) / 10 * s[-1], s, np.append(p[:, i], p[0, i])) for i in (0, 1)])
        rib = disc(*q, 0.1 + GAP + RIB, 16).extrude(3.0).translate((0, 0, z0 + 1.0)) + disc(*q, 0.05, 8).extrude(0.05).translate((0, 0, z0 + 0.2))
        lid += rib.hull()
    lid -= motif.offset(0.17, RND).extrude(40)
    lid -= post(poly([(-4.0 - GAP, 0), (4.0 + GAP, 0), (4.0 + GAP, 60), (-4.0 - GAP, 60)]), 3.0 + 2 * GAP)
    lid = Manifold.batch_boolean([q for q in lid.decompose() if q.volume() > 5], OpType.Add)
    return tidy(box), tidy(lid)


def check(base: Manifold, asyk: Manifold) -> None:
    for n, m in (("коробочка", base), ("крышка", asyk)):
        t = to_trimesh(m)
        print(f"{n}: тел {len(m.decompose())}, замкнута {t.is_watertight}, {t.volume / 1000:.2f} см³, {len(t.faces)} гр., "
              + "×".join(f"{x:.1f}" for x in np.ptp(t.bounds, axis=0)) + " мм")
        if not (t.is_watertight and len(m.decompose()) == 1):
            print("!! объёмы частей:", [round(q.volume(), 1) for q in m.decompose()], [np.round(q.bounding_box(), 1).tolist() for q in m.decompose()][:4])
    x = base ^ asyk
    print(f"натяг рёбрышек: {x.volume():.2f} мм³", [(round(q.volume(), 2), np.round(q.bounding_box(), 1).tolist()) for q in x.decompose() if q.volume() > 0.3])
    for d, w in ((20, 2.0), (25, 2.4), (30, 2.8)):
        k = poly([(d / 2 + w / 2 + w / 2 * math.cos(t), w / 2 * math.sin(t)) for t in np.linspace(0, 2 * math.pi, 24, endpoint=False)]).revolve(120)
        both = base + asyk
        hit = 9.0
        for tilt in range(-60, 61, 15):                                                  # кольцо висит в ушке под разным наклоном
            for dz in (-0.9, -0.5, 0, 0.5):
                q = k.translate((d / 2 + w / 2, 0, 0)).rotate((90, 0, 0)).rotate((0, -90 + tilt, 0)).rotate((0, 0, LOOP_A + 90))
                hit = min(hit, (q.translate((*LOOP, LOOP_Z + dz)) ^ both).volume())
        print(f"кольцо Ø{d} мм, пруток {w} мм: " + ("проходит" if hit < 1e-3 else f"НЕ проходит, {hit:.2f} мм³"))
    print("путь вставки: наибольшее пересечение %.2f мм³" % max((base ^ asyk.translate((0, 0, z))).volume() for z in np.arange(0, 26, 0.5)))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out", nargs="?", default=str(ROOT / "dist"))
    out = Path(ap.parse_args().out)
    out.mkdir(parents=True, exist_ok=True)
    base, asyk = build()
    to_trimesh(base).export(out / "asyk_box.stl")
    to_trimesh(asyk).export(out / "asyk_lid.stl")
    check(base, asyk)


if __name__ == "__main__":
    main()
