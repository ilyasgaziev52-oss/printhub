"""Брелок «Асық»: золотая косточка в голубой оправе, пара к юрте (yurt_keychain.py). Две детали PLA, без клея.

  * оправа (голубая) — низ асыка с витым кантом, орнамент на дне и вертикальные столбики узора;
  * асық (золотой) — сама косточка: гребни, ложбинка, талия. Узор оправы выходит сквозь неё на лицевую сторону.

Асық вставляется в оправу сверху. Плотность держат рёбрышки на посадке, а кольцо проходит сразу через ушки обеих
деталей и запирает их. Обе детали печатаются как лежат, без поддержек: полостей и мостов нет, низ расширяется под 45°.
Орнаменты каталога REVER: 0095 (бараньи рога) — лицо, 0026 — дно.

    python3 models/asyk_keychain.py [папка]
"""
from __future__ import annotations

import argparse
import math
import os
import sys
from pathlib import Path

import numpy as np
import trimesh
from manifold3d import CrossSection, FillRule, JoinType, Manifold, Mesh, OpType
from scipy.ndimage import distance_transform_edt
from skimage.measure import find_contours, marching_cubes

sys.path.insert(0, str(Path(__file__).resolve().parent))
from yurt_keychain import ROOT, catalog, disc, poly, tidy, to_trimesh, union2  # noqa: E402

GAP = 0.2               # зазор на сторону
Z_MID = 7.2             # верх оправы, самое широкое место асыка
FLOOR = 2.6             # дно оправы
WALL = 1.5              # стенка оправы у посадки
RISE = 0.5              # узор выше поверхности асыка
RIB = 0.12              # натяг рёбрышек
EYE_Y, EYE_R, HOLE_R = 19.2, 4.5, 2.6
RND = JoinType.Round


# ================================================================ форма косточки
def smin(a, b, k):
    h = np.clip(0.5 + 0.5 * (b - a) / k, 0, 1)
    return b + (a - b) * h - k * h * (1 - h)


def ell(X, Y, Z, c, r):
    q = np.sqrt(((X - c[0]) / r[0]) ** 2 + ((Y - c[1]) / r[1]) ** 2 + ((Z - c[2]) / r[2]) ** 2)
    g = np.sqrt(((X - c[0]) / r[0] ** 2) ** 2 + ((Y - c[1]) / r[1] ** 2) ** 2 + ((Z - c[2]) / r[2] ** 2) ** 2)
    return q * (q - 1) / np.maximum(g, 1e-6)


def bone(X, Y, Z):
    """Таранная кость барана: сверху два крупных гребня с ложбинкой, талия, снизу два малых. Z — от середины вверх."""
    # верхние гребни — два «колеса» чуть разной величины, между ними глубокая ложбинка
    d = smin(ell(X, Y, Z, (-6.3, 8.0, 0), (5.0, 9.3, 9.6)), ell(X, Y, Z, (6.4, 7.2, 0), (4.8, 8.9, 8.8)), 0.8)
    d = smin(d, ell(X, Y, Z, (0, 6.6, 0), (6.0, 7.2, 6.9)), 1.6)
    # нижние — меньше и ближе друг к другу
    low = smin(ell(X, Y, Z, (-5.2, -9.8, 0), (5.2, 6.6, 7.8)), ell(X, Y, Z, (5.3, -9.2, 0), (5.0, 6.2, 7.2)), 1.2)
    low = smin(low, ell(X, Y, Z, (0, -8.8, 0), (5.5, 5.6, 5.9)), 1.6)
    q = [np.abs(X) - 4.6, np.abs(Y + 1.2) - 5.5, np.abs(Z) - 2.6]                        # тело с округлыми краями
    body = np.sqrt(sum(np.maximum(a, 0) ** 2 for a in q)) + np.minimum(np.maximum.reduce(q), 0) - 4.2
    d = smin(smin(d, low, 3.0), body, 3.0)
    return d


def surface(grow: float = 0.0, h: float = 0.3) -> Manifold:
    ax = [np.arange(-15, 15.01, h), np.arange(-20, 20.01, h), np.arange(-3, 13.01, h)]
    F = bone(*np.meshgrid(*ax, indexing="ij")) - grow
    F[0], F[-1], F[:, 0], F[:, -1], F[:, :, 0], F[:, :, -1] = [np.maximum(f, 0.1) for f in (F[0], F[-1], F[:, 0], F[:, -1], F[:, :, 0], F[:, :, -1])]
    v, f, *_ = marching_cubes(F, 0, spacing=(h, h, h))
    v = v + [a[0] for a in ax] + [0, 0, Z_MID]
    m = Manifold(Mesh(v.astype(np.float32), f.astype(np.uint32)))
    if m.volume() < 0:
        m = Manifold(Mesh(v.astype(np.float32), f[:, ::-1].astype(np.uint32)))
    return m.simplify(0.015)


def outline() -> CrossSection:
    """Самый широкий контур — на высоте Z_MID."""
    h = 0.1
    x, y = np.arange(-15, 15.01, h), np.arange(-20, 20.01, h)
    F = bone(*np.meshgrid(x, y, [0.0], indexing="ij"))[:, :, 0]
    cs = union2([poly(c * h + [x[0], y[0]]) for c in find_contours(F, 0)])
    return cs.offset(-1.2, RND).offset(2.0, RND).offset(-0.8, RND).simplify(0.01)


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


def rope(cs: CrossSection, z: float, t: float, pitch: float) -> Manifold:
    """Витой кант вдоль контура: косые бусины каплевидного сечения."""
    p = max(cs.to_polygons(), key=len)
    p = np.vstack([p, p[:1]])
    s = np.concatenate([[0], np.cumsum(np.linalg.norm(np.diff(p, axis=0), axis=1))])
    n = round(s[-1] / pitch)
    nu, nv = n * 8, 14
    u = np.arange(nu) / nu * s[-1]
    P = np.stack([np.interp(u, s, p[:, 0]), np.interp(u, s, p[:, 1])], 1)
    T = np.roll(P, -2, 0) - np.roll(P, 2, 0)
    N = np.stack([T[:, 1], -T[:, 0]], 1) / np.linalg.norm(T, axis=1)[:, None]
    v = np.arange(nv) * 2 * math.pi / nv
    low = np.abs((v - 1.5 * math.pi + math.pi) % (2 * math.pi) - math.pi)
    drop = np.where(low < math.pi / 4, 1 / np.cos(math.pi / 4 - np.minimum(low, math.pi / 4)), 1)
    tw = np.clip((low - 0.8) / 0.6, 0, 1)
    rr = t * drop * (1 + 0.17 * tw * np.cos(np.arange(nu)[:, None] / 8 * 2 * math.pi + 2 * v))
    V = np.concatenate([P[:, None] + N[:, None] * (rr * np.cos(v))[..., None], (z + rr * np.sin(v))[..., None]], -1).reshape(-1, 3)
    i, j = np.meshgrid(np.arange(nu), np.arange(nv), indexing="ij")
    k = lambda a, b: ((a % nu) * nv + b % nv).ravel()  # noqa: E731
    F = np.concatenate([np.stack([k(i, j), k(i + 1, j), k(i + 1, j + 1)], 1), np.stack([k(i, j), k(i + 1, j + 1), k(i, j + 1)], 1)])
    m = Manifold(Mesh(V.astype(np.float32), F.astype(np.uint32)))
    return m if m.volume() > 0 else Manifold(Mesh(V.astype(np.float32), F[:, ::-1].astype(np.uint32)))


# ================================================================ детали
def build() -> tuple[Manifold, Manifold]:
    m = outline()
    eye = CrossSection.batch_hull([disc(0, EYE_Y, EYE_R, 64), poly([(-EYE_R, 11), (EYE_R, 11), (EYE_R, 12), (-EYE_R, 12)])])
    hole = disc(0, EYE_Y, HOLE_R, 48)
    motif = catalog("0095", 14.2, 12.2, -7.2, bold=-0.16, line=0.7, gap=0.5)
    motif = union2([c for c in motif.decompose() if c.area() > 2.5])                    # точки под рогами — столбики тоньше, чем устоят

    # ---------------------------------------------------- оправа
    base = loft(m, [(0, -3.1), (1.4, -1.85), (3.1, -0.65), (4.8, 0.0), (Z_MID, 0.0)])
    base += loft(m, [(Z_MID - 2.3, -0.1), (Z_MID - 0.95, 0.85), (Z_MID - 0.6, 0.85)])        # скос под кантом
    base += rope(m.offset(0.2, RND), Z_MID - 0.72, 0.72, 2.4)
    seat = m.offset(-WALL, RND)
    base -= loft(m, [(FLOOR, -WALL), (Z_MID - 2.0, -WALL), (Z_MID, 0.35), (Z_MID + 0.6, 0.35)])          # гнездо, кверху раскрыто под 45°
    base += eye.extrude(FLOOR)
    base -= eye.offset(GAP, RND).extrude(20).translate((0, 0, FLOOR))
    over = surface(RISE)
    pins = motif.extrude(30).translate((0, 0, FLOOR - 0.5)) ^ (over + seat.extrude(Z_MID))
    base += pins
    base -= hole.extrude(40).translate((0, 0, -5))
    # орнамент на дне: первый слой 0,2, дальше канавка сходится двускатным сводом
    mark = catalog("0026", 14.6, 14.6, -8.2, line=0.6, gap=0.8)
    base -= mark.extrude(1.32).translate((0, 0, -1.0))
    for i in range(1, 16):
        c = mark.offset(-0.115 * i, RND).simplify(0.01)
        if c.area() < 0.05:
            break
        base -= c.extrude(0.14).translate((0, 0, 0.3 + 0.12 * (i - 1)))

    # ---------------------------------------------------- асық
    z0 = FLOOR + GAP / 2
    top = surface() ^ m.extrude(40).translate((0, 0, Z_MID))
    asyk = top + loft(m, [(z0, -WALL - GAP), (Z_MID - 1.85, -WALL - GAP), (Z_MID + 0.06, 0.0)])
    asyk += eye.extrude(Z_MID - 0.4 - z0).translate((0, 0, z0))
    # рёбрышки натяга: клин снизу, чтобы вставлялось легко
    ring = seat.offset(-GAP, RND)
    p = max(ring.to_polygons(), key=len)
    s = np.concatenate([[0], np.cumsum(np.linalg.norm(np.diff(np.vstack([p, p[:1]]), axis=0), axis=1))])
    for k in range(10):
        q = np.array([np.interp((k + 0.5) / 10 * s[-1], s, np.append(p[:, i], p[0, i])) for i in (0, 1)])
        if q[1] > 12 and abs(q[0]) < EYE_R + 1.5:
            continue
        zt, r = Z_MID - 2.1, 0.1 + GAP + RIB
        rib = disc(*q, r, 16).extrude(zt - z0 - 1.0).translate((0, 0, z0 + 1.0)) + disc(*q, 0.05, 8).extrude(0.05).translate((0, 0, z0 + 0.2))
        asyk += rib.hull()
    asyk -= motif.offset(0.17, RND).extrude(40)
    asyk -= hole.extrude(40).translate((0, 0, -5))
    return tidy(base), tidy(asyk)


def check(base: Manifold, asyk: Manifold) -> None:
    for n, m in (("оправа", base), ("асық", asyk)):
        t = to_trimesh(m)
        print(f"{n}: тел {len(m.decompose())}, замкнута {t.is_watertight}, {t.volume / 1000:.2f} см³, {len(t.faces)} гр., "
              + "×".join(f"{x:.1f}" for x in np.ptp(t.bounds, axis=0)) + " мм")
        if not (t.is_watertight and len(m.decompose()) == 1):
            print("!! объёмы частей:", [round(q.volume(), 1) for q in m.decompose()], [np.round(q.bounding_box(), 1).tolist() for q in m.decompose()][:4])
    print(f"натяг рёбрышек: {(base ^ asyk).volume():.2f} мм³")
    for d, w in ((20, 2.0), (25, 2.4), (30, 2.8)):
        k = poly([(d / 2 + w / 2 + w / 2 * math.cos(t), w / 2 * math.sin(t)) for t in np.linspace(0, 2 * math.pi, 24, endpoint=False)]).revolve(120)
        k = k.rotate((90, 0, 90)).translate((0, EYE_Y + d / 2 + w / 2, (Z_MID - 0.4) / 2))
        both = base + asyk
        hit = min((k.translate((0, y, 0)) ^ both).volume() for y in np.arange(-1.2, 1.3, 0.2))
        print(f"кольцо Ø{d} мм, пруток {w} мм: " + ("проходит" if hit < 1e-3 else f"НЕ проходит, {hit:.2f} мм³"))
    print("путь вставки: наибольшее пересечение %.2f мм³" % max((base ^ asyk.translate((0, 0, z))).volume() for z in np.arange(0, 16, 0.5)))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out", nargs="?", default=str(ROOT / "dist"))
    out = Path(ap.parse_args().out)
    out.mkdir(parents=True, exist_ok=True)
    base, asyk = build()
    to_trimesh(base).export(out / "asyk_frame.stl")
    to_trimesh(asyk).export(out / "asyk_bone.stl")
    check(base, asyk)


if __name__ == "__main__":
    main()
