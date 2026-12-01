"""Опалубки под силикон для всех моделей в папке — по одной на каждый файл.

    python models/silicone_molds.py "<папка с моделями>" "<папка для опалубок>" [--gap 3] [--wall 2.0]

Каждый .3mf / .stl / .obj — отдельная опалубка: стенки по контуру модели на отступе gap (толщина силикона
по бокам), две половины с шипом в паз, печатные скобы (fastening=printed), высокая — ярусами. Слой силикона
над моделью — по её высоте (4–8 мм). Сохраняет «<имя>_opalubka.3mf» (детали уже разложены на столе)
и report.json; в консоль — кратко по каждой детали. Исходные файлы не меняются.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from printhub.analysis.mesh import load_mesh, repair_mesh  # noqa: E402
from printhub.analysis.mold import make_mold, to_3mf  # noqa: E402

PLA = 1.24   # г/см³
BED = 256.0  # стол Bambu X1 / P1 / P2S, мм (A1 mini — 180)


def pla_grams(m, shell: float = 1.26, infill: float = 0.15) -> float:
    """Примерно как в слайсере: оболочка 3 периметра по 0,42 мм — сплошная, внутри заполнение 15 %.
    Стенка 2 мм при 3 периметрах печатается сплошной (герметичной), толстые ушки — оболочка + заполнение."""
    v = m.volume
    sh = min(v, m.area * shell)          # площадь поверхности × толщина оболочки
    return (sh + (v - sh) * infill) / 1000.0 * PLA


def build(path: Path, out_dir: Path, opts: dict, bed: float) -> dict:
    t0 = time.time()
    m = load_mesh(str(path))
    fixes: list[str] = []
    if not m.is_watertight:                       # как в программе: дырявую модель сначала чиним
        m, rr = repair_mesh(m)
        fixes += list(rr.steps)
        if not m.is_watertight:
            m, rr = repair_mesh(m, aggressive=True)
            fixes += list(rr.steps)
    res = make_mold(m, "silicone_box", dict(opts))
    out = out_dir / f"{path.stem}_opalubka.3mf"
    out.write_bytes(to_3mf(res.parts, path.stem))
    parts = [{"name": p.name, "mm": p.size_mm, "fits_bed": max(p.size_mm[:2]) <= bed - 6 and p.size_mm[2] <= 250,
              "pla_g": round(pla_grams(p.mesh), 1), "overhang_cm2": p.overhang_cm2,
              "watertight": bool(p.mesh.is_watertight)} for p in res.parts]
    return {"file": path.name, "model_mm": [round(float(v), 1) for v in m.extents], "triangles": int(len(m.faces)),
            "repaired": fixes, "out": str(out), "seconds": round(time.time() - t0, 1),
            "pla_g_total": round(sum(x["pla_g"] for x in parts)), "parts": parts,
            "info": {k: v for k, v in res.info.items() if k != "steps"}, "steps": res.info.get("steps", []),
            "warnings": res.warnings}


def summary(r: dict) -> str:
    i = r["info"]
    lines = [f"\n=== {r['file']} → {Path(r['out']).name}  ({r['seconds']} с)",
             f"модель {' × '.join(map(str, r['model_mm']))} мм, треугольников {r['triangles']}",
             f"полость {' × '.join(map(str, i.get('inner_mm', [])))} мм, заливка до {i.get('fill_height_mm')} мм, "
             f"ярусов {i.get('tiers', 1)}, скоб {i.get('clips', 0)}",
             f"силикон ≈ {i.get('silicone_g')} г (с запасом 10 % — {i.get('silicone_g_with_reserve')} г); "
             f"в прямоугольном коробе было бы {i.get('box_silicone_g')} г",
             f"PLA ≈ {r['pla_g_total']} г"]
    for p in r["parts"]:
        flag = "" if p["fits_bed"] and p["watertight"] and p["overhang_cm2"] < 0.5 else "  ← ПРОВЕРИТЬ"
        lines.append(f"  • {p['name']}: {' × '.join(map(str, p['mm']))} мм, PLA ≈ {p['pla_g']} г, "
                     f"без опоры {p['overhang_cm2']} см²{flag}")
    if r["repaired"]:
        lines.append("модель исправлена: " + "; ".join(r["repaired"])[:300])
    lines += [f"⚠ {w}" for w in r["warnings"]]
    lines += [f"{k + 1}. {s}" for k, s in enumerate(r["steps"])]
    return "\n".join(lines)


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")   # консоль Windows
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("src", help="папка с моделями (.3mf, .stl, .obj)")
    ap.add_argument("dst", help="куда сохранить опалубки")
    ap.add_argument("--gap", type=float, default=3.0, help="толщина силикона по бокам, мм")
    ap.add_argument("--wall", type=float, default=2.0, help="толщина стенки опалубки, мм")
    ap.add_argument("--fastening", default="printed", choices=["printed", "clips", "bolts", "none"])
    ap.add_argument("--bed", type=float, default=BED, help="размер стола принтера, мм")
    a = ap.parse_args()
    src, dst = Path(a.src), Path(a.dst)
    files = sorted(p for p in src.iterdir() if p.suffix.lower() in (".3mf", ".stl", ".obj"))
    if not files:
        sys.exit(f"В папке {src} нет моделей .3mf / .stl / .obj")
    dst.mkdir(parents=True, exist_ok=True)
    opts = {"shape": "contour", "gap": a.gap, "wall": a.wall, "fastening": a.fastening}
    report = []
    for f in files:
        print(f"→ {f.name} …", flush=True)
        r = build(f, dst, opts, a.bed)
        report.append(r)
        print(summary(r), flush=True)
    (dst / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\nГотово: {len(report)} опалубк{'а' if len(report) == 1 else 'и'} в {dst}")


if __name__ == "__main__":
    main()
