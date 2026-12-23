"""Брелок-орнамент «Қошқар мүйіз» (бараньи рога), пара к юрте (yurt_keychain.py). Две детали PLA, без клея и поддержек.

  * пластина (голубая) — гнездо по контуру узора с бортиком и сквозными прорезями;
  * узор (золотой) — вкладывается с лица, его выступы проходят сквозь прорези: рога видны с обеих сторон.

Плотность держат рёбрышки в гнезде, кольцо проходит через ушки обеих деталей и запирает их.
Пластина печатается дном вниз, узор — лицом вниз. Контур — 0095 из каталога REVER (yurt_ornaments.json).

    python3 models/ornament_keychain.py [папка]     # с BAMBU_CLI ещё и проект Bambu A1
"""
from __future__ import annotations

import argparse
import math
import os
from pathlib import Path

import numpy as np
import trimesh
from manifold3d import CrossSection, JoinType, Manifold
from yurt_keychain import ROOT, catalog, disc, poly, tidy, to_trimesh, union2

W, H = 36.0, 27.0       # узор
BORDER = 1.9            # голубой борт вокруг узора
FLOOR = 2.2             # дно пластины
RIM = 5.0               # верх бортика
FACE = 5.6              # лицо узора
GAP = 0.15              # зазор на сторону
RIB = 0.10              # натяг рёбрышек
EYE_Y, EYE_R, HOLE_R = 16.6, 4.4, 2.5
GOLD, BLUE = "#FEC50C", "#00AFCA"
RND = JoinType.Round


def solid(cs: CrossSection, min_hole: float = 1e9) -> CrossSection:
    """Контур без отверстий меньше min_hole мм²."""
    out = cs
    for p in cs.to_polygons():
        a = np.dot(p[:, 0], np.roll(p[:, 1], -1)) - np.dot(p[:, 1], np.roll(p[:, 0], -1))
        if a < 0 and -a / 2 < min_hole:
            out = out + poly(p).offset(0.01, RND)
    return out


def bevel(cs: CrossSection, h: float, c: float = 0.6, n: int = 5) -> Manifold:
    """Призма высотой h с фаской c по верхнему краю."""
    m = cs.extrude(h - c)
    for i in range(n):
        m += cs.offset(-c * (i + 1) / n, JoinType.Miter).extrude(c / n + 0.001).translate((0, 0, h - c + c * i / n - 0.001))
    return m


def build() -> tuple[Manifold, Manifold]:
    """Пластина и узор в собранном виде, лицом вверх."""
    m = catalog("0095", W, H, -H / 2, bold=0.1, line=0.9, gap=0.9)
    lug = CrossSection.batch_hull([disc(0, EYE_Y, EYE_R, 64), poly([(-EYE_R, 8.6), (EYE_R, 8.6), (EYE_R, 9.6), (-EYE_R, 9.6)])])
    hole = disc(0, EYE_Y, HOLE_R, 48).extrude(20).translate((0, 0, -1))
    gold = solid((m + (lug - poly([(-9, 0), (9, 0), (9, 11.2), (-9, 11.2)]))).offset(0.45, RND).offset(-0.45, RND), 3.0)
    outer = solid(m.offset(BORDER + 1.2, RND)).offset(-1.2, RND).offset(1.0, RND).offset(-1.0, RND)
    pins = m.offset(-0.8, RND).offset(-0.25, RND).offset(0.25, RND)
    pins = union2([c for c in pins.decompose() if c.area() > 4])

    plate = (outer + lug).extrude(FLOOR) + bevel(outer, RIM) - outer.offset(-1.5, RND).extrude(9).translate((0, 0, RIM - 0.9))
    plate -= gold.offset(GAP, RND).extrude(9).translate((0, 0, FLOOR)) + pins.offset(GAP, RND).extrude(9).translate((0, 0, -1))
    # рёбрышки: стоят на дне гнезда, заходят в узор на RIB, сверху заострены для захода
    p = max(gold.to_polygons(), key=len)
    q = np.vstack([p, p[:1]])
    s = np.concatenate([[0], np.cumsum(np.linalg.norm(np.diff(q, axis=0), axis=1))])
    at = lambda t: np.array([np.interp(t % s[-1], s, q[:, i]) for i in (0, 1)])  # noqa: E731
    room = outer - gold.offset(GAP, RND)
    for k in range(40):
        t = (k + 0.5) / 40 * s[-1]
        d = at(t + 0.4) - at(t - 0.4)
        c = at(t) + np.array([d[1], -d[0]]) / np.linalg.norm(d) * (0.5 - RIB)
        if c[1] > 9 or np.linalg.norm(c) < 11.5 or k % 2 or (disc(*c, 0.5, 16) ^ room).is_empty():
            continue
        plate += disc(*c, 0.5, 16).extrude(1.5).translate((0, 0, FLOOR - 0.1)) + \
            Manifold.cylinder(0.6, 0.5, 0.2, 16).translate((*c, FLOOR + 1.4))
    top = bevel(gold, FACE - FLOOR - 0.05).translate((0, 0, FLOOR + 0.05)) + pins.extrude(FLOOR + 0.3)
    return tidy(plate - hole), tidy(top - hole)


def printable(plate: Manifold, gold: Manifold) -> tuple[trimesh.Trimesh, trimesh.Trimesh]:
    """Как класть на стол: пластина дном вниз, узор лицом вниз."""
    return to_trimesh(plate), to_trimesh(gold.rotate((0, 180, 0)).translate((0, 0, FACE)))


def check(plate: Manifold, gold: Manifold) -> None:
    for n, m in (("пластина", plate), ("узор", gold)):
        t = to_trimesh(m)
        print(f"{n}: тел {len(m.decompose())}, замкнута {t.is_watertight}, {t.volume / 1000:.2f} см³, {len(t.faces)} гр., "
              + "×".join(f"{x:.1f}" for x in np.ptp(t.bounds, axis=0)) + " мм")
        assert t.is_watertight and len(m.decompose()) == 1
    x = plate ^ gold
    print(f"натяг рёбрышек: {x.volume():.2f} мм³ в {sum(p.volume() > 0.01 for p in x.decompose())} местах; "
          "путь вставки %.2f мм³" % max((plate ^ gold.translate((0, 0, z))).volume() for z in np.arange(0, 6, 0.25)))
    both = plate + gold
    for d, w in ((20, 2.0), (25, 2.4), (30, 2.8)):
        k = poly([(d / 2 + w / 2 + w / 2 * math.cos(t), w / 2 * math.sin(t)) for t in np.linspace(0, 2 * math.pi, 24, endpoint=False)]).revolve(120)
        k = k.rotate((90, 0, 90)).translate((0, EYE_Y + d / 2 + w / 2, FACE / 2))
        hit = min((k.translate((0, y, 0)) ^ both).volume() for y in np.arange(-1.2, 1.3, 0.2))
        print(f"кольцо Ø{d} мм, пруток {w} мм: " + ("проходит" if hit < 1e-3 else f"НЕ проходит, {hit:.2f} мм³"))


def bambu(out: Path, plate: trimesh.Trimesh, gold: trimesh.Trimesh) -> None:
    from bambu_project import build as build_project
    from sulzer_pump import write_3mf
    parts = [("Қошқар мүйіз — узор", "Узор — золотой", gold, GOLD), ("Қошқар мүйіз — пластина", "Пластина — голубая", plate, BLUE)]
    generic = out / "ornament_parts.3mf"
    write_3mf(generic, [(o, [(p, t)], (60.0 * i, 0.0)) for i, (o, p, t, _) in enumerate(parts)], "Qoshqar muyiz")
    spec = {"colors": [c for *_, c in parts], "bed": (256, 256), "bed_type": "Textured PEI Plate", "plate_names": {"1": "Узор", "2": "Пластина"},
            "process_overrides": {"wall_loops": "3", "sparse_infill_density": "25%", "seam_position": "back", "wall_generator": "arachne", "outer_wall_speed": "80"},
            "objects": [{"name": o, "plate": i + 1, "height": float(np.ptp(t.bounds[:, 2])), "parts": [{"name": p, "filament": i + 1}]}
                        for i, (o, p, t, _) in enumerate(parts)]}
    for p in build_project(generic, out / "ornament_bambu_A1.3mf", spec, os.environ["BAMBU_CLI"].split(), "Bambu Lab A1 0.4 nozzle",
                           "0.12mm Fine @BBL A1", "Bambu PLA Basic @BBL A1", sliced_dst=out / "ornament_bambu_A1.gcode.3mf"):
        print(f"пластина {p['plate']}: {p['time_s'] // 60} мин, {p['weight_g']} г, высота {p['max_z']} мм")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out", nargs="?", default=str(ROOT / "dist"))
    out = Path(ap.parse_args().out)
    out.mkdir(parents=True, exist_ok=True)
    plate, gold = build()
    check(plate, gold)
    a, b = printable(plate, gold)
    a.export(out / "ornament_plate.stl")
    b.export(out / "ornament_gold.stl")
    if os.environ.get("BAMBU_CLI"):
        bambu(out, a, b)


if __name__ == "__main__":
    main()
