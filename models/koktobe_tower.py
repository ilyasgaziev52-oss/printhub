"""Башня Коктобе для Bambu Lab A1: два комплекта на одном столе, и чтобы ничего не развалилось.

Исходник — три STL: гора, башня, антенна. В сборе 356,6 мм — в A1 (256 мм) целиком не входит. Башня отдельно —
248 мм на опоре Ø 20 мм: на A1 (стол ездит взад-вперёд) такая раскачивается и падает, а антенна держалась бы
на шипе глубиной 4 мм. Поэтому на комплект две детали, шов спрятан под нижней чашей:

  1. «Гора с башней» — гора и нижний ствол одним телом (основание 115×96 мм — не упадёт), сверху шип Ø 12 с лыской.
  2. «Верх с антенной» — обе чаши и антенна одним телом, снизу гнездо под шип; печатается стоя на дне нижней чаши.

Шип с лыской входит только в правильном положении, зазор 0,2 мм на сторону — под клей. Стыков «гора — башня»
и «башня — антенна» больше нет. Доработки, чтобы печатать без поддержек: дно нижней чаши плоское с фаской 45°,
низ верхней чаши — конус 55° от вертикали (шейка под ней стала короче), под кольцами антенны фаски 45°.

Запуск:  python models/koktobe_tower.py <гора.stl> <башня.stl> <антенна.stl> [папка]
С переменной BAMBU_CLI собирается ещё проект Bambu Studio (2 комплекта на одной пластине) с проверкой нарезкой.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import numpy as np
import trimesh
from manifold3d import CrossSection, Error, Manifold, Mesh

sys.path.insert(0, str(Path(__file__).resolve().parent))
from kazakh_girl import stl_safe  # noqa: E402
from sulzer_pump import write_3mf  # noqa: E402

SEG = 96
CUT_Z = 160.6            # шов: чуть ниже дна нижней чаши (по исходным координатам сборки)
PIN_R, PIN_H, PIN_FLAT = 6.0, 14.0, 4.8   # шип: радиус, высота, лыска (плоскость x = PIN_FLAT)
CLEAR = 0.2              # зазор шип — гнездо на сторону
GLUE_GAP = 0.6           # гнездо глубже шипа: место для клея
SOCKET = (10.2, 9.8, 36.8)    # гнездо горы под башню (r, z0, z1) — заполняем, гора и ствол срастаются
FLANGE = (12.25, 36.3, 37.1)  # щель 0,5 мм между площадкой и фланцем башни — тоже заполняем
ANT_JOINT = (3.5, 253.3, 257.9)   # гнездо антенны в верхушке башни — заполняем, антенна срастается
POD_LOW = (CUT_Z - 0.5, 163.5, 45.0)   # дно нижней чаши: (z0, z1, предельное нависание от вертикали)
POD_UP = (231.0, 238.0, 55.0)          # низ верхней чаши
ANT_RINGS = (258.5, 356.2, 45.0)       # кольца антенны
PLACE = {"A": ((-60.0, 56.0), (60.0, 56.0)), "B": ((-60.0, -62.0), (60.0, -62.0))}   # от центра стола


def load_body(path: Path) -> Manifold:
    """Основное тело STL; плоские «наклейки» без толщины (окна, таблички) слайсер всё равно не печатает."""
    t = trimesh.load(path, force="mesh")
    body = max(t.split(only_watertight=False), key=lambda p: len(p.faces))
    assert body.is_watertight, f"{path.name}: основное тело не замкнуто"
    mesh = Mesh(vert_properties=np.asarray(body.vertices, np.float32), tri_verts=np.asarray(body.faces, np.uint32))
    mesh.merge()
    m = Manifold(mesh)
    assert m.status() == Error.NoError, f"{path.name}: {m.status()}"
    return m


def cyl(r: float, z0: float, z1: float, r_top: float | None = None) -> Manifold:
    return Manifold.cylinder(z1 - z0, r, r if r_top is None else r_top, SEG).translate((0, 0, z0))


def d_shape(r: float, flat: float) -> CrossSection:
    """Круг с лыской: шип входит в гнездо только в одном положении."""
    return CrossSection.circle(r, SEG) - CrossSection.square((2 * r, 4 * r)).translate((flat, -2 * r))


def overhang_fill(m: Manifold, z0: float, z1: float, angle: float, look: float = 10.0, dz: float = 0.05) -> Manifold:
    """Тело вращения, подпирающее снизу выступы в слое [z0, z1] так, чтобы нависание было не круче angle°
    от вертикали. Радиус сечения — эквивалентный по площади (мелкие несимметричные детали не раздувают его)."""
    zs = np.arange(z0, z1 + look, dz)
    r = np.sqrt(np.array([m.slice(z).area() for z in zs]) / np.pi)
    k = np.tan(np.radians(angle))
    need = r.copy()
    for i in range(len(zs) - 2, -1, -1):
        need[i] = max(r[i], need[i + 1] - k * dz)
    sel = zs <= z1
    prof = np.maximum(need[sel] - 0.08, 0.0)   # там, где подпирать нечего, тело чуть внутри модели
    pts = [(0.0, zs[sel][0])] + list(zip(prof, zs[sel])) + [(0.0, zs[sel][-1])]
    return Manifold.revolve(CrossSection([pts]), SEG)


def build(mountain: Manifold, tower: Manifold, antenna: Manifold) -> tuple[Manifold, Manifold]:
    # 1. гора + нижний ствол + шип
    lower = tower.trim_by_plane((0, 0, -1), -CUT_Z)
    pin_body = Manifold.extrude(d_shape(PIN_R, PIN_FLAT), PIN_H - 0.8 + 1.0).translate((0, 0, CUT_Z - 1.0))
    pin_tip = Manifold.extrude(d_shape(PIN_R, PIN_FLAT), 0.8, scale_top=((PIN_R - 0.8) / PIN_R,) * 2)
    pin = pin_body + pin_tip.translate((0, 0, CUT_Z + PIN_H - 0.8))
    part_a = mountain + cyl(SOCKET[0], SOCKET[1], SOCKET[2]) + cyl(FLANGE[0], FLANGE[1], FLANGE[2]) + lower + pin

    # 2. чаши + антенна, снизу гнездо
    upper = (tower + overhang_fill(tower, *POD_LOW) + overhang_fill(tower, *POD_UP)
             + cyl(ANT_JOINT[0], ANT_JOINT[1], ANT_JOINT[2]) + antenna + overhang_fill(antenna, *ANT_RINGS))
    upper = upper.trim_by_plane((0, 0, 1), CUT_Z)
    rs, fs = PIN_R + CLEAR, PIN_FLAT + CLEAR
    depth = PIN_H + GLUE_GAP
    socket = (Manifold.extrude(d_shape(rs, fs), depth + 1.0).translate((0, 0, CUT_Z - 1.0))
              + Manifold.extrude(d_shape(rs, fs), rs, scale_top=(0.0, 0.0)).translate((0, 0, CUT_Z + depth))  # свод 45°
              + cyl(rs + 0.6, CUT_Z - 0.01, CUT_Z + 0.6, rs))                                           # фаска на входе
    part_b = upper - socket
    return part_a, part_b


def keep_main(m: Manifold) -> Manifold:
    return max(m.decompose(), key=lambda c: c.volume())


def overhang_report(t: trimesh.Trimesh, limit: float = 60.0) -> list[tuple[float, float]]:
    """Площадки, нависающие круче limit° от вертикали (кроме дна детали): [(z, площадь мм²)]."""
    n, c, a = t.face_normals, t.triangles_center, t.area_faces
    mask = (n[:, 2] < -np.cos(np.radians(90 - limit))) & (c[:, 2] > t.bounds[0][2] + 0.3)
    zb = np.round(c[mask, 2]).astype(int)
    rows = [(float(z), float(a[mask][zb == z].sum())) for z in np.unique(zb)]
    return [r for r in rows if r[1] > 2.0]


def main() -> None:
    if len(sys.argv) < 4:
        sys.exit(__doc__)
    src = [Path(p) for p in sys.argv[1:4]]
    out = Path(sys.argv[4] if len(sys.argv) > 4 else "dist/koktobe")
    out.mkdir(parents=True, exist_ok=True)
    mountain, tower, antenna = (load_body(p) for p in src)
    part_a, part_b = (keep_main(p) for p in build(mountain, tower, antenna))

    meshes = {}
    for key, title, m in (("A", "Коктобе 1 - гора с башней", part_a), ("B", "Коктобе 2 - верх с антенной", part_b)):
        t = stl_safe(m)
        lo, hi = t.bounds
        t.apply_translation((-(lo[0] + hi[0]) / 2, -(lo[1] + hi[1]) / 2, -lo[2]))
        assert t.is_watertight and t.body_count == 1, f"{title}: сетка с дефектами"
        print(f"{title}: {np.round(t.extents, 1)} мм, {t.volume / 1000:.1f} см³, треугольников {len(t.faces)}")
        steep = overhang_report(t)
        print("   нависания круче 60°:", ", ".join(f"z≈{z:.0f} мм {s:.0f} мм²" for z, s in steep) or "нет")
        t.export(out / f"{title}.stl")
        meshes[key] = (title, t)
    print(f"в сборе: {mountain.bounding_box()[2]:.1f}…{antenna.bounding_box()[5]:.1f} мм, шов на {CUT_Z} мм")

    assemblies, objects = [], []
    for key in ("A", "B"):
        title, t = meshes[key]
        for i, (dx, dy) in enumerate(PLACE[key], 1):
            name = f"{title} ({i})"
            assemblies.append((name, [(name, t)], (128.0 + dx, 128.0 + dy)))
            objects.append({"name": name, "plate": 1, "offset": [dx, dy], "height": float(t.extents[2]),
                            "parts": [{"name": name, "filament": 1}],
                            # высокой детали — кайма 8 мм; у горы широкое плоское дно, кайма не нужна
                            "settings": {"brim_type": "outer_only", "brim_width": "8"} if key == "B"
                            else {"brim_type": "no_brim"}})
    generic = out / "work" / "Koktobe_parts.3mf"
    generic.parent.mkdir(exist_ok=True)
    write_3mf(generic, assemblies, "Koktobe")
    spec = {"bed": [256, 256], "bed_type": "Textured PEI Plate", "colors": ["#FFFFFF"],
            "plate_names": {"1": "Коктобе x2"}, "objects": objects}
    (out / "work" / "Koktobe_spec.json").write_text(json.dumps(spec, ensure_ascii=False, indent=1))
    cli = os.environ.get("BAMBU_CLI")
    if cli:
        from bambu_project import build as build_project
        rep = build_project(generic, out / "Koktobe_x2_A1.3mf", spec, cli.split(), "Bambu Lab A1 0.4 nozzle",
                            "0.20mm Strength @BBL A1", "Bambu PLA Basic @BBL A1")
        for p in rep:
            print(f"пластина {p['plate']}: {p['time_s'] // 3600} ч {p['time_s'] % 3600 // 60} мин, {p['weight_g']} г, "
                  f"высота {p['max_z']} мм")


if __name__ == "__main__":
    main()
