"""Настольные стичницы (пепельницы для использованных стиков IQOS / Ploom) — мастер-модели под литьё из гипса.

Четыре формы: kub, kolonna, mramor, bashnya. Каждая — две отливки: чаша и крышка-воронка.
    python models/stichnitsa.py <папка>      → STL мастер-моделей (печать смолой) и собранный вид

Литьё: и чаша, и крышка — цельная силиконовая форма. Мастер ставят на доску дном, силикон льют сверху,
гипс потом заливают через дно. Поэтому полость сужается ко дну, а у крышки плоский низ без деталей.
"""
from __future__ import annotations

import sys
from math import cos, hypot, pi, sin
from pathlib import Path

import numpy as np
import trimesh
from manifold3d import CrossSection, Manifold, Mesh

SPLIT = 78.0        # высота чаши: на ней лежит крышка
LID = 26.0          # видимая высота крышки
FLOOR = 8.0         # дно
CAVITY = 42.0       # радиус полости у верха
DRAFT = 1.6         # на столько полость уже у дна (уклон под силикон)
SEAT = 5.0          # высота посадочного конуса крышки: ниже него до дна 65 мм свободно
GAP = 0.5           # зазор посадки на сторону: лак и расширение гипса
HOLE = 11.0         # радиус отверстия (Ø22)
MOUTH = 38.0        # радиус воронки сверху; стенка воронки 45°
VENT = 4.0          # радиус отверстия в дне мастера чаши: выпускает воздух при печати, потом заклеить


def cyl(r0: float, r1: float, z0: float, z1: float, n: int = 256) -> Manifold:
    return Manifold.cylinder(z1 - z0, r0, r1, n).translate((0, 0, z0))


def skin(rows: list[np.ndarray]) -> Manifold:
    """Тело по горизонтальным контурам (N×3 каждый, против часовой, снизу вверх)."""
    n, k = len(rows[0]), len(rows)
    v = np.vstack(rows + [rows[0].mean(0)[None], rows[-1].mean(0)[None]])
    j = np.arange(n)
    j1 = (j + 1) % n
    f = []
    for i in range(k - 1):
        a, b, c, d = i * n + j, i * n + j1, (i + 1) * n + j1, (i + 1) * n + j
        f += [np.c_[a, b, c], np.c_[a, c, d]]
    f += [np.c_[np.full(n, k * n), j1, j], np.c_[np.full(n, k * n + 1), (k - 1) * n + j, (k - 1) * n + j1]]
    m = Manifold(Mesh(vert_properties=v.astype(np.float32), tri_verts=np.vstack(f).astype(np.uint32)))
    assert m.volume() > 0, m.status()
    return m


def square(half: float, p: float, z: float, rot: float = 0.0, n: int = 720, circle: float = 0.0, r: float = 0.0) -> np.ndarray:
    """Квадрат со скруглением (суперэллипс); circle=1 — чистый круг радиуса r."""
    a = np.arange(n) * 2 * pi / n
    q = half / (np.abs(np.cos(a - rot)) ** p + np.abs(np.sin(a - rot)) ** p) ** (1 / p)
    q = q * (1 - circle) + r * circle
    return np.c_[q * np.cos(a), q * np.sin(a), np.full(n, z)]


def round_hole(rad: float, z: float) -> np.ndarray:
    return square(1, 2, z, circle=1, r=rad)


def seat(outline, inset: float, gap: float, hollow, up: float = 0.0) -> Manifold:
    """Посадочный конус: от контура стыка внутрь к полости. up — продолжение вверх (нахлёст)."""
    top = outline(inset + gap, SPLIT)
    low = hollow(CAVITY - gap, SPLIT - SEAT)
    rows = [low, top]
    if up:
        rows.append(top + [0, 0, up])
    return skin(rows)


def assemble(body: Manifold, outline, height: float, inset: float = 2.8, hollow=round_hole) -> dict[str, Manifold]:
    """Разрезать сплошное тело на чашу и крышку. outline(отступ, z) — контур тела на высоте стыка,
    hollow(радиус, z) — контур полости."""
    lower = body.trim_by_plane((0, 0, -1), -SPLIT)
    upper = body.trim_by_plane((0, 0, 1), SPLIT)
    cavity = skin([hollow(CAVITY - DRAFT, FLOOR), hollow(CAVITY, SPLIT - SEAT + 0.01)])
    cup = lower - cavity - seat(outline, inset, 0.0, hollow, up=1.0)
    z0 = SPLIT - SEAT
    funnel_z = height - (MOUTH - HOLE)
    funnel = cyl(HOLE, MOUTH + 1, funnel_z, height + 1) + cyl(HOLE, HOLE, z0 - 1, funnel_z + 0.01)
    lid = (upper + seat(outline, inset, GAP, hollow, up=1.0)) - funnel       # с нахлёстом, иначе части лишь касаются
    # мастер крышки пустой снизу: экономит смолу, на доске карман закрыт
    wall, r1 = 4.0, CAVITY - GAP - 4.5
    r0 = HOLE + wall
    top = lambda r: funnel_z + (r - HOLE) - wall * 1.42                              # noqa: E731
    pocket = CrossSection([[(r0, z0 - 1), (r1, z0 - 1), (r1, top(r1)), (max(r0, HOLE + wall * 1.42 + z0 - funnel_z), max(z0 - .5, top(r0)))]])
    lid_master = lid - pocket.revolve(256)
    parts = {"chasha": cup, "kryshka": lid, "master_chasha": cup - cyl(VENT, VENT, -1, FLOOR + 1), "master_kryshka": lid_master}
    for name, m in parts.items():
        assert len(m.decompose()) == 1, f"{name}: деталь распалась на части"
    return parts


# ------------------------------------------------------------------ формы
def kub() -> dict[str, Manifold]:
    p, h = 7, SPLIT + LID
    s = lambda half, z: square(half, p, z)                                            # noqa: E731
    # стенка чуть сужается кверху, у стыка — утопленная полоса под бронзу
    body = skin([s(49.2, 0), s(50.6, 1.4), s(50.0, SPLIT - 2.6), s(48.7, SPLIT - 1.9), s(48.7, SPLIT), s(48.7, SPLIT + 0.4),
                 s(50.0, SPLIT + 1.7), s(49.6, h - 1.6), s(48.2, h)])
    return assemble(body, lambda d, z: s(48.7 - d, z), h, hollow=lambda q, z: square(q, 5, z))


def kolonna() -> dict[str, Manifold]:
    h, n = SPLIT + LID, 24
    prof = [(0, 0), (51.2, 0), (52.4, 1.2), (52.4, 7), (51.6, 8.2), (50.6, 9.6), (50.4, 11), (49.4, SPLIT - 5), (49.4, SPLIT)]
    # капитель: шейка, эхин, плита
    prof += [(49.4, SPLIT + 1.2), (50.2, SPLIT + 2.2), (50.2, SPLIT + 4), (49.4, SPLIT + 5)]
    prof += [(49.4 + 3.4 * (1 - cos(t * pi / 2)) ** .8, SPLIT + 5 + 8.5 * sin(t * pi / 2) ** 1.0) for t in np.linspace(.08, 1, 14)]
    prof += [(53.4, SPLIT + 14.2), (53.4, h - 1.2), (52.2, h), (0, h)]
    body = CrossSection([prof]).revolve(720)
    depth, half = 3.2, 5.3                                                            # желобок: глубина и половина ширины
    rf = (half ** 2 + depth ** 2) / (2 * depth)
    z0, z1 = 12 + half, SPLIT - 5 - half
    one = Manifold.hull(Manifold.sphere(rf, 96).translate((0, 0, z0)) + Manifold.sphere(rf, 96).translate((0, 0, z1)))
    cuts = Manifold()
    for i in range(n):
        cuts += one.translate((49.9 - depth + rf, 0, 0)).rotate((0, 0, 360 / n * (i + .5)))
    return assemble(body - cuts, lambda d, z: square(1, 2, z, circle=1, r=49.4 - d), h)


def mramor() -> dict[str, Manifold]:
    h, n, rows = SPLIT + LID, 16, 3
    pitch, valley, apex = SPLIT / rows, 48.6, 53.6
    lev = []
    for m in range(-1, 2 * rows + 2):                                                  # алмазная огранка: пирамидки вершинами наружу
        a = np.arange(2 * n) * pi / n
        r = np.where((np.arange(2 * n) + m) % 2 == 0, apex, valley)
        lev.append(np.c_[r * np.cos(a), r * np.sin(a), np.full(2 * n, m * pitch / 2 + 0.06)])     # +0,06: ряды не совпадают с плоскостями реза
    k = 2 * n
    v = np.vstack(lev + [[[0, 0, lev[0][0, 2]]], [[0, 0, lev[-1][0, 2]]]])
    f = []
    for i in range(len(lev) - 1):
        for j in range(k):
            a, b, c, d = i * k + j, i * k + (j + 1) % k, (i + 1) * k + (j + 1) % k, (i + 1) * k + j
            f += [(a, b, d), (b, c, d)] if (j + i - 1) % 2 == 0 else [(a, b, c), (a, c, d)]
    e, t = len(lev) * k, (len(lev) - 1) * k
    f += [(e, (j + 1) % k, j) for j in range(k)] + [(e + 1, t + j, t + (j + 1) % k) for j in range(k)]
    gem = Manifold(Mesh(vert_properties=v.astype(np.float32), tri_verts=np.array(f, np.uint32)))
    assert gem.volume() > 0, gem.status()
    # острые вершины срезаны площадками: гипс на них не крошится
    keep = cyl(49.6, 52.3, 0, 2.7, 512) + cyl(52.3, 52.3, 2.69, SPLIT - 2.0, 512) + cyl(52.3, 50.3, SPLIT - 2.01, SPLIT, 512)
    keep = keep.rotate((0, 0, 0.31))                                                   # и рёбра не ложатся на рёбра
    low = (gem ^ keep).trim_by_plane((0, 0, -1), -SPLIT)
    ap = 1 / cos(pi / n)
    band = Manifold.cylinder(LID - 1.2, 51.6 * ap, 51.6 * ap, n).translate((0, 0, SPLIT)) + \
        Manifold.cylinder(1.2, 51.6 * ap, 50.4 * ap, n).translate((0, 0, h - 1.2)) + cyl(47, 47, SPLIT - 1, SPLIT + 1)
    band = band.rotate((0, 0, 180 / n))
    return assemble(low + band.trim_by_plane((0, 0, 1), SPLIT), lambda d, z: square(1, 2, z, circle=1, r=48.4 - d), h, inset=2.4)


def bashnya() -> dict[str, Manifold]:
    p, half, turn, low_n, top_n = 4.5, 49.6, 6.5 * pi / 180, 8, 3
    t = SPLIT / low_n
    rows, groove = [], 1.9
    for i in range(low_n + top_n):                                                    # пластины, каждая повёрнута на 6,5°
        a, z = i * turn, i * t
        last = i == low_n + top_n - 1
        rows += [square(half - (1.2 if i == 0 else groove), p, z + (0 if i == 0 else .25), a), square(half, p, z + (1.2 if i == 0 else 1.7), a),
                 square(half, p, z + t - (1.2 if last else 1.7), a), square(half - (1.2 if last else groove), p, z + t - (0 if last else .25), a)]
    a = (low_n - .5) * turn
    # стык точно по канавке между пластинами
    return assemble(skin(rows), lambda d, z: square(half - groove - d, p, z, a), (low_n + top_n) * t, inset=2.0)


FORMS = {"kub": kub, "kolonna": kolonna, "mramor": mramor, "bashnya": bashnya}


def to_mesh(m: Manifold, tol: float = 0.01) -> trimesh.Trimesh:
    g = m.simplify(tol).to_mesh()
    return trimesh.Trimesh(np.asarray(g.vert_properties)[:, :3], np.asarray(g.tri_verts), process=False)


def save(m: Manifold, path: Path) -> trimesh.Trimesh:
    """STL хранит вершины врозь: слипшиеся при записи рвут сетку. Подбираем упрощение и проверяем сам файл."""
    for tol in (0.01, 0.015, 0.02, 0.03, 0.04):
        g = to_mesh(m, tol)
        g.apply_translation((0, 0, -g.vertices[:, 2].min()))
        g.export(path)
        back = trimesh.load(path)
        if back.is_watertight and back.body_count == 1:
            return back
    raise RuntimeError(f"{path.name}: сетка не замкнута")


def main(out: Path) -> None:
    for name, make in FORMS.items():
        parts = make()
        d = out / name
        d.mkdir(parents=True, exist_ok=True)
        cup, lid = parts["chasha"], parts["kryshka"]
        clash = (cup ^ lid).volume()
        whole = to_mesh(cup + lid.translate((0, 0, 0.002)))
        whole.export(d / f"{name}_v_sbore.stl")
        print(f"{name}: {np.ptp(whole.vertices, axis=0).round(1)} мм, гипс {(cup.volume() + lid.volume()) / 1000:.0f} см³, пересечение {clash:.3f}")
        for k in ("master_chasha", "master_kryshka"):
            m = save(parts[k], d / f"{name}_{k}.stl")
            print(f"   {k}: {m.extents.round(1)} смола {m.volume / 1000:.0f} см³ граней {len(m.faces)}")


if __name__ == "__main__":
    main(Path(sys.argv[1] if len(sys.argv) > 1 else "stichnitsa"))
