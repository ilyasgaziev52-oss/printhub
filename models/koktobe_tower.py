"""Башня Коктобе для Bambu Lab A1: два комплекта (гора, башня, антенна) на одном столе, модель без изменений.

Детали ставятся как есть: башня (247,6 мм) входит в A1 по высоте, стоя. Всё, чтобы печать не сорвалась,
сделано настройками слайсера для отдельных объектов, а не правкой модели:
  * башня — кайма 10 мм и древовидные поддержки под чашами;
  * гора — древовидные поддержки под карнизами площадки и выступами скал;
  * антенна — кайма 8 мм, без поддержек (опоры вокруг тонкого стержня при снятии его ломают);
  * гора и башня — компенсация отверстий +0,15 мм: в исходнике гнездо горы шире ствола всего на 0,15 мм,
    а гнездо антенны в башне по размеру антенны (зазора нет), отверстия на FDM к тому же выходят уже.
Из STL берётся основное замкнутое тело; плоские «наклейки» без толщины слайсер всё равно не печатает.

Запуск:  python models/koktobe_tower.py <гора.stl> <башня.stl> <антенна.stl> [папка]
С переменной BAMBU_CLI собираются проект Bambu Studio и готовый к печати Koktobe_x2_A1.gcode.3mf
(нарезан под Bambu PLA Basic и текстурный стол; на A1 — с флешки или через Bambu Handy/Studio).
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import numpy as np
import trimesh

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sulzer_pump import write_3mf  # noqa: E402

HOLE_FIX = "0.15"   # мм: насколько слайсер расширяет отверстия (на сторону)
# центр детали на столе 256×256 (мм) и настройки печати только для неё. Башни — в противоположных углах:
# древовидные поддержки под чашами расходятся по столу на ~60 мм от оси, им нужен простор
PARTS = {
    "гора": {"place": ((192.0, 64.0), (64.0, 192.0)),
             "settings": {"brim_type": "no_brim", "xy_hole_compensation": HOLE_FIX,
                          "enable_support": "1", "support_type": "tree(auto)"}},
    "башня": {"place": ((64.0, 64.0), (192.0, 192.0)),
              "settings": {"brim_type": "outer_only", "brim_width": "10", "xy_hole_compensation": HOLE_FIX,
                           "enable_support": "1", "support_type": "tree(auto)"}},
    "антенна": {"place": ((116.0, 116.0), (140.0, 140.0)),
                # без поддержек: деревья обвивают тонкий стержень, при снятии его легко сломать; кольца печатаются и так
                "settings": {"brim_type": "outer_only", "brim_width": "8", "enable_support": "0"}},
}


def load_body(path: Path) -> trimesh.Trimesh:
    t = trimesh.load(path, force="mesh")
    body = max(t.split(only_watertight=False), key=lambda p: len(p.faces))
    assert body.is_watertight, f"{path.name}: основное тело не замкнуто"
    lo, hi = body.bounds
    body.apply_translation((-(lo[0] + hi[0]) / 2, -(lo[1] + hi[1]) / 2, -lo[2]))
    return body


def main() -> None:
    if len(sys.argv) < 4:
        sys.exit(__doc__)
    out = Path(sys.argv[4] if len(sys.argv) > 4 else "dist/koktobe")
    (out / "work").mkdir(parents=True, exist_ok=True)
    assemblies, objects, placed = [], [], []
    for (key, cfg), src in zip(PARTS.items(), sys.argv[1:4]):
        t = load_body(Path(src))
        print(f"{key}: {np.round(t.extents, 1)} мм, {t.volume / 1000:.1f} см³")
        for i, (x, y) in enumerate(cfg["place"], 1):
            name = f"Коктобе - {key} ({i})"
            assemblies.append((name, [(name, t)], (x, y)))
            placed.append((t, x, y))
            objects.append({"name": name, "plate": 1, "offset": [x - 128.0, y - 128.0], "height": float(t.extents[2]),
                            "parts": [{"name": name, "filament": 1}], "settings": cfg["settings"]})
    generic = out / "work" / "Koktobe_parts.3mf"
    write_3mf(generic, assemblies, "Koktobe")
    spec = {"bed": [256, 256], "bed_type": "Textured PEI Plate", "colors": ["#FFFFFF"],
            "plate_names": {"1": "Коктобе x2"}, "objects": objects}
    (out / "work" / "Koktobe_spec.json").write_text(json.dumps(spec, ensure_ascii=False, indent=1))
    cli = os.environ.get("BAMBU_CLI")
    if cli:
        from bambu_project import build, plate_thumbnail
        thumb = plate_thumbnail(placed)
        thumb.save(out / "Koktobe_x2_A1_plate.png")
        # проект для Bambu Studio и готовый к печати файл (с кодом принтера A1 и картинкой стола)
        rep = build(generic, out / "Koktobe_x2_A1.3mf", spec, cli.split(), "Bambu Lab A1 0.4 nozzle",
                    "0.20mm Strength @BBL A1", "Bambu PLA Basic @BBL A1",
                    sliced_dst=out / "Koktobe_x2_A1.gcode.3mf", thumbs={1: thumb})
        for p in rep:
            print(f"пластина {p['plate']}: {p['time_s'] // 3600} ч {p['time_s'] % 3600 // 60} мин, {p['weight_g']} г, "
                  f"высота {p['max_z']} мм")


if __name__ == "__main__":
    main()
