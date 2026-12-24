"""Статуэтка «Байтерек», 200 мм, одноцветная, PLA (FDM). Одна деталь, печатается стоя, без поддержек.

Пропорции сняты с фото башни (шар 22 м, верх шара 97 м). Детали упрощены под сопло 0,4: рёбра не тоньше 1,8 мм,
все проёмы стрельчатые, шар стоит на конусе 45°, шпиль короткий.

    python3 models/baiterek.py [папка]     # с BAMBU_CLI ещё и проект Bambu A2L
"""
from __future__ import annotations

import argparse
import math
import os
from pathlib import Path

import numpy as np
from manifold3d import CrossSection, FillRule, JoinType, Manifold, OpType
from yurt_keychain import ROOT, poly, ring_solid, tidy, to_trimesh, union2

N = 16                  # рёбер по кругу
P = 2 * math.pi / N
BASE = 10.0             # высота постамента
K = 176 / 1175          # мм на пиксель снимка: от земли (1255) до верха шара (80)
T = 2.4                 # толщина оболочки
SHAFT = 6.8             # внутренний ствол
R_BALL = 131 * K
Z_BALL = BASE + (1255 - 212) * K
TOP = 200.0
PROFILE = [(1255, 86), (1180, 80), (1000, 72), (900, 66), (800, 62), (700, 67), (600, 79), (500, 101), (400, 134), (300, 166), (185, 220), (150, 236)]


def zy(y: float) -> float:
    return BASE + (1255 - y) * K


_Z = np.array([zy(y) for y, _ in PROFILE])
_R = np.array([r * K for _, r in PROFILE])


def rad(z):
    """Наружный радиус оболочки на высоте z — гладкая кривая через точки снимка."""
    from scipy.interpolate import PchipInterpolator
    return PchipInterpolator(_Z, _R)(np.clip(z, _Z[0], _Z[-1]))


def wrap(cs: CrossSection, r0: float, r1: float) -> Manifold:
    """Рисунок (угол × 10, высота) → на оболочку, глубиной от rad+r0 до rad+r1."""
    m = cs.extrude(1.0).refine_to_length(1.2)

    def f(v):
        r = rad(v[:, 1]) + r0 + (r1 - r0) * v[:, 2]
        a = v[:, 0] / 10
        return np.stack([r * np.sin(a), -r * np.cos(a), v[:, 1]], 1)
    return m.warp_batch(f)


def strip(path, width) -> CrossSection:
    """Ребро: path — [(z, угол)], width — [(z, мм)]."""
    z = np.linspace(path[0][0], path[-1][0], 40)
    a = np.interp(z, *zip(*path))
    w = np.interp(z, *zip(*width)) / 2 / rad(z)
    return poly(np.concatenate([np.stack([(a - w) * 10, z], 1), np.stack([(a + w) * 10, z], 1)[::-1]]))


def around(m: Manifold, shift: float = 0.0) -> Manifold:
    return Manifold.batch_boolean([m.rotate((0, 0, math.degrees(P) * (i + shift))) for i in range(N)], OpType.Add)


def hoop(z: float, band: float, rib: float) -> CrossSection:
    """Пояс между рёбрами; снизу стрельчатый, под 48°."""
    half = P / 2 * rad(z)
    drop = (half - rib / 2) * 1.1
    e = rib / 2 / rad(z)
    return poly([(-P * 5 - 0.02, z), (-e * 10, z - drop), (e * 10, z - drop), (P * 5 + 0.02, z), (P * 5 + 0.02, z + band), (-P * 5 - 0.02, z + band)])


def comb(z: float, band: float) -> CrossSection:
    """Верхний пояс: между ребром и раскосом узкие просветы, каждый закрыт своим уголком."""
    r = rad(z)
    q = P / 4                                                # середина просвета
    g = (P / 4 * r - 0.9) * 1.15                             # высота уголка
    pts = [(-P / 2, z - g), (-q, z), (0, z - g), (q, z), (P / 2, z - g), (P / 2 + 0.002, z + band), (-P / 2 - 0.002, z + band)]
    return poly([(a * 10, b) for a, b in pts])


def pointed(z0: float, z1: float, w: float) -> CrossSection:
    """Окошко w × (z1 − z0) со стрельчатым верхом."""
    e = w / 2 / rad((z0 + z1) / 2) * 10
    return poly([(-e, z0), (e, z0), (e, z1 - w * 0.55), (0, z1), (-e, z1 - w * 0.55)])


def ball() -> Manifold:
    m = Manifold.sphere(R_BALL, 128)
    g = 0.45
    cuts, rings = [], []
    for i in range(12):                                      # меридианы
        cuts.append(Manifold.cube((0.8, 3 * R_BALL, 3 * R_BALL), True).rotate((0, 0, 15 * i)))
    for k in range(-1, 6):                                   # параллели
        a, d = math.radians(15 * k), 0.62                    # уголком: верхняя кромка канавки не нависает
        x, y = R_BALL * math.cos(a), R_BALL * math.sin(a)
        rings.append(ring_solid([(x - d, y), (x, y - d), (x + d, y), (x, y + d * 1.15)], 128))
    grid = (Manifold.batch_boolean(cuts, OpType.Add) - Manifold.sphere(R_BALL - g, 128)) + Manifold.batch_boolean(rings, OpType.Add)
    pole = Manifold.cylinder(R_BALL, 5.2, 5.2, 64).translate((0, 0, R_BALL * 0.5))
    return (m - (grid - pole)).translate((0, 0, Z_BALL))


def build() -> Manifold:
    z_solid, z_mid, z_ring = zy(610), zy(470), zy(305)
    # ---------------------------------------------------- ствол, конус под шар, шар, шпиль
    k = R_BALL / math.sqrt(2)
    zc = Z_BALL - k                                          # здесь касательная к шару идёт под 45°
    core = ring_solid([(0, BASE - 1), (SHAFT, BASE - 1), (SHAFT, zc - (k - SHAFT) * 1.05), (k, zc), (k - 2, zc + 3), (0, zc + 3)], 96)
    zt = Z_BALL + R_BALL
    spire = ring_solid([(0, zt - 1), (4.0, zt - 1), (4.0, zt + 0.6), (2.6, zt + 1.6), (1.7, zt + 2.6), (0.9, TOP - 0.6), (0.4, TOP), (0, TOP)], 48)
    body = core + ball() + spire
    # ---------------------------------------------------- нижняя сплошная часть
    z = np.linspace(BASE - 0.5, z_solid, 60)
    out = [(float(rad(q)), float(q)) for q in z]
    inn = [(max(float(rad(q)) - T, SHAFT - 0.3), float(q)) for q in z]
    shell = ring_solid(out + inn[::-1], 192)
    gap = strip([(zy(1225), 0), (zy(985), 0)], [(zy(1225), 2.9), (zy(1000), 1.0), (zy(985), 0.15)])
    shell -= around(wrap(gap, -T - 1, 1.5), 0.5)             # проёмы между «корнями»
    line = strip([(zy(1010), 0), (zy(835), 0)], [(zy(1010), 0.9), (zy(850), 0.9), (zy(835), 0.1)])
    shell -= around(wrap(line, -0.6, 1.0), 0.5)              # ложбинки ствола
    rows = [pointed(zy(y), zy(y) + 3.4, 1.5) for y in np.linspace(822, 652, 6)]
    shell -= around(wrap(union2(rows), -1.1, 1.0), 0.5)      # окошки
    # ---------------------------------------------------- решётка и корона
    rib = strip([(z_solid - 2, 0), (z_ring + 1, 0)], [(z_solid - 2, 2.4), (z_ring, 2.2)])
    arm = [strip([(zy(520), 0), (z_ring + 1, s * P / 2)], [(zy(520), 1.9), (z_ring, 1.9)]) for s in (1, -1)]
    lace = union2([rib, *arm, hoop(z_mid, 1.8, 2.2), comb(z_ring, 2.6)])
    body += shell + around(wrap(lace, -T, 0))
    for i, tip in ((0, 160), (1, 200)):                      # зубцы короны, через один выше
        zt_ = zy(tip)
        w = [(z_ring, 0.92 * P * rad(z_ring)), (zt_ - 0.8, 1.9), (zt_, 1.1)]
        s = strip([(z_ring, 0), (zt_, 0)], w)
        zh = z_ring + (zt_ - z_ring) * 0.62
        s -= strip([(z_ring + 3.4, 0), (zh, 0)], [(z_ring + 3.4, 0.92 * P * rad(z_ring) * 0.80 - 4.0), (zh, 0.1)])
        t = wrap(s, -T, 0)
        body += Manifold.batch_boolean([t.rotate((0, 0, math.degrees(P) * (2 * j + i))) for j in range(N // 2)], OpType.Add)
    # восемь косынок держат корону изнутри: растут от ствола под 45°
    ro = float(rad(z_ring)) - T + 0.4
    web = poly([(SHAFT - 1, z_ring - (ro - SHAFT) * 1.08 - 1.08), (ro - 1.2, z_ring), (ro - 1.2, z_ring + 1.6), (k - 3, z_ring + 1.6), (SHAFT - 1, z_ring - 4)])
    web = web.extrude(1.8).translate((0, 0, -0.9)).rotate((90, 0, 0))
    body += Manifold.batch_boolean([web.rotate((0, 0, 45 * i - 90)) for i in range(8)], OpType.Add)
    # ---------------------------------------------------- постамент: три ступени
    body += ring_solid([(0, 0), (35.2, 0), (36, 0.8), (36, 3.4), (35.2, 4.2), (29.6, 4.2), (29.6, 6.6), (28.9, 7.3), (20, 7.3), (20, BASE - 0.5),
                        (19.5, BASE), (0, BASE)], 192)
    return tidy(body)


def check(m: Manifold) -> None:
    t = to_trimesh(m)
    print(f"тел {len(m.decompose())}, замкнута {t.is_watertight}, {t.volume / 1000:.1f} см³, {len(t.faces)} гр., " + "×".join(f"{x:.1f}" for x in np.ptp(t.bounds, axis=0)) + " мм")
    prev, n, isl, worst = None, 0, 0, 0.0
    for z in np.arange(0.1, TOP, 0.2):
        c = m.slice(float(z))
        if prev is not None:
            for p in (c - prev.offset(0.3, JoinType.Round)).decompose():
                if p.area() > 0.3:
                    n, worst = n + 1, max(worst, p.area())
            isl += sum((p ^ prev).is_empty() and p.area() > 0.05 for p in c.decompose())
        prev = c
    print(f"нависаний больше 0,3 мм за слой: {n}, самое большое {worst:.2f} мм²; островов в воздухе: {isl}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out", nargs="?", default=str(ROOT / "dist"))
    out = Path(ap.parse_args().out)
    out.mkdir(parents=True, exist_ok=True)
    m = build()
    t = to_trimesh(m)
    t.export(out / "baiterek.stl")
    check(m)
    if os.environ.get("BAMBU_CLI"):
        bambu(out, t)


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

if __name__ == "__main__":
    main()
