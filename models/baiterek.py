"""Статуэтка «Байтерек», 200 мм, одноцветная, PLA (FDM). Одна деталь, печатается стоя, без поддержек.

Пропорции сняты с фото башни (шар 22 м, верх шара 97 м). Детали рассчитаны на сопло 0,4: ни одного элемента и ни одной
канавки тоньше двух линий (0,8 мм), под каждой перемычкой свод под 48°, шар стоит на конусе 45°.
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
from manifold3d import CrossSection, FillRule, JoinType, Manifold, OpType
from scipy.interpolate import PchipInterpolator
from scipy.ndimage import distance_transform_edt, gaussian_filter, label, maximum
from skimage.measure import find_contours
from yurt_keychain import ROOT, catalog, disc, poly, ring_solid, rope, stroke, tidy, to_trimesh, union2

RND = JoinType.Round
N = 16                  # рёбер по кругу
P = 2 * math.pi / N
BASE = 10.0             # высота постамента
STEP1, STEP2 = 4.2, 7.2 # верх нижней и средней ступени
K = 176 / 1175          # мм на пиксель снимка: от земли (1255) до верха шара (80)
T = 2.6                 # толщина решётки
PROUD = 0.7             # главные рёбра выступают над остальной решёткой
SHAFT = 6.8             # внутренний ствол
R_BALL = 131 * K
Z_BALL = BASE + (1255 - 212) * K
TOP = 200.0
PROFILE = [(1255, 86), (1180, 80), (1000, 72), (900, 66), (800, 62), (700, 67), (600, 79), (500, 101), (400, 134), (300, 166), (185, 220), (150, 236)]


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
    z = np.linspace(path[0][0], path[-1][0], 40)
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
    pole = Manifold.cylinder(R_BALL, 6.4, 6.4, 64).translate((0, 0, R_BALL * 0.5))
    return (m - (grid - pole) + belt).translate((0, 0, Z_BALL))


def spire() -> Manifold:
    z = Z_BALL + R_BALL
    m = ring_solid([(0, z - 2), (5.0, z - 1.4), (5.0, z + 0.4), (4.4, z + 1.0), (3.2, z + 1.0), (3.2, z + 2.2), (2.4, z + 3.0), (1.7, z + 3.8), (1.4, z + 6.2),
                    (2.0, z + 6.8), (2.0, z + 7.2), (1.3, z + 7.9), (0.8, TOP - 0.6), (0.45, TOP), (0, TOP)], 48)
    notch = Manifold.cube((0.9, 1.2, 3), True).translate((0, -5.0, z - 0.2))
    return m - around(notch, 0, 12)


# ================================================================ постамент
def base() -> Manifold:
    m = ring_solid([(0, 0), (35.2, 0), (36, 0.8), (36, 1.5), (35.5, 2.0), (35.5, 2.5), (36, 3.0), (36, 3.6), (35.4, STEP1), (0, STEP1)], 240)
    m += ring_solid([(0, 0), (25, 0), (25, STEP2 - 0.6), (24.4, STEP2), (0, STEP2)], 200)
    m += ring_solid([(0, 0), (18.6, 0), (18.6, BASE - 0.6), (18, BASE), (0, BASE)], 200)
    m += rope(25.3, STEP1 + 0.75, 0.85, 76) + rope(18.9, STEP2 + 0.75, 0.85, 58)          # витой кант, как у юрты
    # спереди по кругу надпись, сзади орнаменты каталога REVER: птица 0181 (Самұрық) и 0096; рельеф 0,9 мм
    def raise_(o, a):
        rel = o.extrude(0.75).translate((0, 0, STEP1 - 0.01)) + o.offset(-0.18, RND).extrude(0.17).translate((0, 0, STEP1 + 0.73))
        return rel.rotate((0, 0, a))
    marks = []
    for word, mid, step in (("БӘЙТЕРЕК", -58, 10.8), ("АСТАНА", 58, 13.2)):
        for i, c in enumerate(word):
            marks.append(raise_(letters(c, 5.3, 3.9, 0.95, 0).translate((0, -34.1)), mid + step * (i - (len(word) - 1) / 2)))
    for a, n in ((120, "0181"), (150, "0096"), (180, "0181"), (210, "0096"), (240, "0181")):
        marks.append(raise_(catalog(n, 12.2, 7.6, 0, bold=0.05, line=0.75, gap=0.65).translate((0, -34.7)), a))
    m += Manifold.batch_boolean(marks, OpType.Add)
    # лестница ко входу
    n, y0, y1 = 6, -34.4, -17.5
    for i in range(n):
        z = STEP1 + (BASE - STEP1) * (i + 1) / n
        m += Manifold.cube((8.4, y1 - y0 - 1.7 * i, z)).translate((-4.2, y0 + 1.7 * i, 0))
    for s in (1, -1):
        side = poly([(-35.0, 0), (-17.5, 0), (-17.5, BASE + 0.9), (-24.6, BASE + 0.9), (-33.6, STEP1 + 1.7), (-35.0, STEP1 + 1.7)])
        m += side.extrude(1.3).rotate((90, 0, 90)).translate((4.2 if s > 0 else -5.5, 0, 0))
    return m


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
    out, x = [], 0.0
    for c in text:
        out += [stroke([(x + a * w, b * h) for a, b in s], line) for s in G[c]]
        x += w + gap
    return union2(out).translate((-(x - gap) / 2, 0))


def logo(w: float, line: float) -> CrossSection:
    cs = CrossSection([np.array(c) * w for c in json.loads((Path(__file__).parent / "rever_logo.json").read_text())], FillRule.EvenOdd)
    return cs.offset((line - 0.0127 * w) / 2, JoinType.Miter)


def bottom() -> Manifold:
    """Гравировка дна: канавки 0,85–0,95 мм, сверху двускатный свод. Рисунок зеркальный: читается снизу."""
    cs = letters("БӘЙТЕРЕК", 8.6, 4.9, 0.95, 1.75).translate((0, 1.2)) + logo(34, 0.85).translate((0, -15.6))
    cs += catalog("0095", 20, 12, 14.2, bold=0, line=0.85, gap=0.75) + catalog("0181", 14.5, 8.2, -28.3, bold=0, line=0.85, gap=0.75)
    cs += disc(0, 0, 33.0, 160) - disc(0, 0, 32.1, 160)
    cs += poly([(-17, -3.2), (17, -3.2), (17, -2.3), (-17, -2.3)])
    cs = cs.mirror((1, 0)).simplify(0.01)
    out = [cs.extrude(1.4).translate((0, 0, -1.0))]
    for i in range(1, 14):
        c = cs.offset(-0.13 * i, RND).simplify(0.01)
        if c.area() < 0.05:
            break
        out.append(c.extrude(0.13).translate((0, 0, 0.4 + 0.12 * (i - 1))))
    return Manifold.batch_boolean(out, OpType.Add)


# ================================================================ сборка
def build() -> Manifold:
    z_solid, z_ring = zy(620), zy(308)
    k = R_BALL / math.sqrt(2)
    zc = Z_BALL - k                                          # здесь касательная к шару идёт под 45°
    body = ring_solid([(0, BASE - 1), (SHAFT, BASE - 1), (SHAFT, zc - (k - SHAFT) * 1.05), (k, zc), (k - 2, zc + 3), (0, zc + 3)], 96) + ball() + spire()
    # ---------------------------------------------------- корни, ствол с каннелюрами и окошками
    z = np.linspace(BASE - 0.5, z_solid, 80)
    out = [(float(rad(q)), float(q)) for q in z]
    inn = [(max(float(rad(q)) - T, SHAFT - 0.3), float(q)) for q in z]
    shell = ring_solid(out + inn[::-1], 192)
    gap = strip([(zy(1228), 0), (zy(975), 0)], [(zy(1228), 3.0), (zy(1000), 1.1), (zy(975), 0.15)])
    shell -= around(wrap(gap, -T - 1, 1.5), 0.5)
    flute = strip([(zy(1070), 0), (z_solid + 1, 0)], [(zy(1070), 0.2), (zy(975), 2.1), (z_solid + 1, 2.1)])
    shell -= around(wrap(flute, -0.6, 1.0), 0.5)
    rows = []
    for q in np.linspace(zy(850), zy(640), 9):
        e = 1.35 / 2 / rad(q) * 10                           # заметно уже желобка (2,1 мм): стенки не накладываются
        rows.append(poly([(-e, q - 1.2), (e, q - 1.2), (e, q + 0.8), (e * 0.35, q + 1.2), (-e * 0.35, q + 1.2), (-e, q + 0.8)]))
    shell -= around(wrap(union2(rows), -1.5, 1.0), 0.5)
    e = 2.0 / 2 / rad(BASE) * 10                             # стеклянный вестибюль: проёмы между стойками
    door = poly([(-e, BASE + 0.01), (e, BASE + 0.01), (e, BASE + 1.7), (e * 0.3, BASE + 2.4), (-e * 0.3, BASE + 2.4), (-e, BASE + 1.7)])
    shell -= around(wrap(door, -1.0, 1.0), 0.5)
    # ---------------------------------------------------- решётка: рёбра выступают, раскосы и пояса в глубине
    z0 = z_solid - 1.5
    ribs = lattice(z0, z_ring + 2.3, [(z0, 0, z_ring + 2.3, 0, 1.8)], [])
    lines = [(z0, 0, z_ring + 2.6, 0, 1.9), (zy(545), 0, z_ring, 0.5, 1.5), (zy(545), 0, z_ring, -0.5, 1.5)]
    hoops = [(zy(562), 1.1), (zy(478), 1.1), (zy(392), 1.1), (z_ring, 2.6)]
    body += shell + around(wrap(lattice(z0, z_ring + 2.6, lines, hoops), -T, -PROUD)) + around(wrap(ribs, -T, 0))
    # ---------------------------------------------------- корона: 16 острых копий и кольцо-площадка под шаром
    zb, tip = z_ring + 2.5, zy(150)
    h, w0 = tip - zb, 0.33
    legs = [(zb, w0, tip, 0.02, 1.35), (zb, -w0, tip, -0.02, 1.35), (zb, 0, zb + 0.30 * h, 0, 1.2)]
    bars = [(zb + 0.30 * h, 1.1), (zb + 0.56 * h, 1.1), (zb + 0.80 * h, 1.4)]
    half = lambda zz, x: w0 * P * rad(zz) * (1 - (zz - zb) / h) + 0.62 - np.abs(x)  # noqa: E731
    crown = around(wrap(lattice(zb, tip, legs, bars, half), -T, -PROUD))
    q = float(rad(tip)) - PROUD
    body += crown - ring_solid([(q - 0.35, tip + 0.1), (q - 8, tip - 7.55), (q - 8, tip + 3), (q - 0.35, tip + 3)], 192)      # остриё
    rr = float(rad(z_ring + 1.3))
    body += ring_solid([(rr - 2.2, z_ring + 1.2), (rr - 0.6, z_ring + 1.2), (rr + 1.5, z_ring + 3.4), (rr + 1.5, z_ring + 4.0), (rr + 1.2, z_ring + 4.3), (rr - 2.2, z_ring + 4.3)], 192)
    # восемь косынок держат корону изнутри: растут от ствола под 45°
    ro = float(rad(z_ring)) - T + 0.4
    web = poly([(SHAFT - 1, z_ring - (ro - SHAFT) * 1.08 - 1.08), (ro - 1.2, z_ring), (ro - 1.2, z_ring + 1.6), (k - 3, z_ring + 1.6), (SHAFT - 1, z_ring - 4)])
    web = web.extrude(1.8).translate((0, 0, -0.9)).rotate((90, 0, 0))
    body += around(web, -2, 8)
    return tidy(body.rotate((0, 0, 180 / N)) + base() - bottom(), 0.005)


def check(m: Manifold) -> None:
    t = to_trimesh(m, reduce=False)
    print(f"тел {len(m.decompose())}, замкнута {t.is_watertight}, {t.volume / 1000:.1f} см³, {len(t.faces)} гр., " + "×".join(f"{x:.1f}" for x in np.ptp(t.bounds, axis=0)) + " мм")
    prev, n, isl, worst = None, [], 0, 0.0
    for z in np.arange(1.2, TOP, 0.16):                       # ниже — гравировка дна, её свод шириной 0,95 мм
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


def bambu(out: Path, t) -> None:
    from bambu_project import build as build_project
    from sulzer_pump import write_3mf
    name = "Байтерек 200 мм"
    write_3mf(out / "g.3mf", [(name, [(name, t)], (0.0, 0.0))], "Baiterek")
    spec = {"colors": ["#F3EFE3"], "bed": (330, 320), "bed_type": "Textured PEI Plate", "plate_names": {"1": name},
            "process_overrides": {"wall_loops": "3", "sparse_infill_density": "12%", "wall_generator": "arachne", "outer_wall_speed": "80",
                                  "enable_support": "0", "brim_type": "outer_only", "brim_width": "4", "seam_position": "back"},
            "objects": [{"name": name, "plate": 1, "height": TOP, "parts": [{"name": name, "filament": 1}]}]}
    for p in build_project(out / "g.3mf", out / "Baiterek_A2L.3mf", spec, os.environ["BAMBU_CLI"].split(), "Bambu Lab A2L 0.4 nozzle",
                           "0.16mm Standard @BBL A2L", "Bambu PLA Basic @BBL A2L 0.4 nozzle", sliced_dst=out / "Baiterek_A2L.gcode.3mf"):
        print(f"{p['time_s'] // 60} мин, {p['weight_g']} г, высота {p['max_z']} мм")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out", nargs="?", default=str(ROOT / "dist"))
    out = Path(ap.parse_args().out)
    out.mkdir(parents=True, exist_ok=True)
    m = build()
    t = to_trimesh(m, reduce=False)
    t.export(out / "baiterek.stl")
    check(m)
    if os.environ.get("BAMBU_CLI"):
        bambu(out, t)


if __name__ == "__main__":
    main()
