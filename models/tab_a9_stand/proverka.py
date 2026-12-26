"""Проверка подставки под Galaxy Tab A9: сетка, посадка планшета, стенки, печать без поддержек, устойчивость.

    openscad -D 'detal="podstavka"' -o podstavka_tab_a9.stl podstavka_tab_a9.scad
    openscad -D 'detal="proba"' -o proba_paza_3_zazora.stl podstavka_tab_a9.scad
    python3 models/tab_a9_stand/proverka.py --ochistit     # с ключом ещё и чистит сетку STL
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import trimesh
from manifold3d import CrossSection, JoinType, Manifold, Mesh

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent))
from printhub.analysis.printcheck import check_print  # noqa: E402

# те же размеры, что в начале .scad
T, GAP, ANG, WIDTH, DEPTH, REST = 8.0, 0.3, 65.0, 140.0, 110.0, 89.0
LIP_T, Z_SLOT, REST_T, ROOT_T, BASE_T, LIP_H = 5.0, 8.0, 6.0, 11.0, 8.0, 3.8
TAB = (211.0, 124.7, 333.0)
BED = (330.0, 320.0, 325.0)          # Bambu Lab A2L
FOOT_D, FOOT_IN = 10.0, 9.5
PLA = 1.24
FILL = 0.53                          # доля пластика при 4 периметрах и 20 %; сверено с нарезкой

c, s = np.cos(np.radians(ANG)), np.sin(np.radians(ANG))
nper = T + GAP + LIP_T
Y0 = nper * s + (Z_SLOT + nper * c) * c / s - 3.0 * (1 / np.tan(np.radians(ANG / 2)) - 1)
bad: list[str] = []


def ok(name: str, cond: bool, val: str) -> None:
    print(f"{'OK    ' if cond else 'ОШИБКА'} {name}: {val}")
    if not cond:
        bad.append(name)


def man(m: trimesh.Trimesh) -> Manifold:
    return Manifold(Mesh(vert_properties=np.asarray(m.vertices, np.float32), tri_verts=np.asarray(m.faces, np.uint32)))


def thin_area(cs: CrossSection, w: float) -> float:
    """Площадь мест тоньше w: что пропадает при размыкании кругом (скруглённые углы не в счёт)."""
    r = w / 2 - 0.05
    core = cs.offset(-r, JoinType.Round, 2.0, 48).offset(r + 0.75, JoinType.Round, 2.0, 48)
    return sum(p.area() for p in (cs - core).decompose() if p.area() > 0.3)


for title, file in (("Подставка", "podstavka_tab_a9.stl"), ("Проба паза", "proba_paza_3_zazora.stl")):
    m = trimesh.load(HERE / file)
    if "--ochistit" in sys.argv:         # убрать нулевые треугольники, которые оставляет OpenSCAD
        q = man(m).simplify(0.002).to_mesh()
        m = trimesh.Trimesh(q.vert_properties[:, :3], q.tri_verts, process=False)
        m.export(HERE / file)
        m = trimesh.load(HERE / file)
    print(f"\n== {title}: {file}, треугольников {len(m.faces)}")
    e = np.unique(np.sort(m.edges, axis=1), axis=0, return_counts=True)[1]
    ok("замкнута, каждое ребро у двух граней", m.is_watertight and bool((e == 2).all()), f"рёбер {len(e)}")
    ok("нормали наружу", m.is_winding_consistent and m.volume > 0, f"объём {m.volume / 1000:.1f} см³")
    n = 1 if file.startswith("pod") else 3
    ok("тел в файле", m.body_count == n, f"{m.body_count} из {n}")
    mm = man(m)
    ok("сетка принята ядром Manifold", mm.status().name == "NoError", mm.status().name)
    # самопересечения: объединение с собой не должно менять объём
    v2 = (mm + Manifold()).volume()
    ok("вырожденных граней нет", bool((m.area_faces > 1e-7).all()), f"мин. площадь {m.area_faces.min():.2g} мм²")
    ok("объём ядра совпадает", abs(v2 - m.volume) < 1, f"{v2 / 1000:.1f} см³")
    ok("помещается на стол A2L", all(m.extents < BED), " × ".join(f"{x:.1f}" for x in m.extents) + " мм")
    r = check_print(m, material="PLA")
    ok("без поддержек", not r.need_support, f"вердикт {r.verdict}")
    for f in r.findings:
        print("       -", vars(f))
    for a in r.advice:
        print("       *", a)
    if file.startswith("pod"):
        stand = m

# --- в рабочее положение: X вправо, Y назад, Z вверх
w = stand.copy()
w.apply_transform(np.array([[0, 0, 1, -WIDTH / 2], [0, 1, 0, 0], [-1, 0, 0, 0], [0, 0, 0, 1]], float))
wm = man(w)
print("\n== Геометрия")
ok("ширина и глубина", np.allclose(w.extents[:2], [WIDTH, DEPTH], atol=0.05), f"{w.extents[0]:.2f} × {w.extents[1]:.2f} мм")
ok("стоит на столе", abs(w.bounds[0][2]) < 1e-3, f"низ Z = {w.bounds[0][2]:.3f}")

A = np.array([[1, 0, 0, 0], [0, c, -s, Y0], [0, s, c, Z_SLOT]])


def on_screen(x0, x1, u0, u1, n0, n1) -> Manifold:
    return Manifold.cube([x1 - x0, u1 - u0, n1 - n0]).translate([x0, u0, n0]).transform(A)


L, H = TAB[0], TAB[1]
clash = [(wm ^ on_screen(-L / 2, L / 2, 0.02, H, g + 0.02, g + T - 0.02)).volume() for g in (0, GAP / 2, GAP)]
# у самого угла паза радиус 0,5 мм; у планшета рёбра скруглены сильнее
ok("планшет входит в паз", max(clash) < 0.12 * WIDTH, "пересечение " + ", ".join(f"{v:.1f}" for v in clash) + " мм³ (только угол паза)")
ok("паз шире планшета", (wm ^ on_screen(-60, 60, 1, 2, 0.02, T + GAP - 0.02)).volume() < 0.01, f"{T + GAP:.1f} мм свободно, зазор {GAP} мм")
hi = (wm ^ on_screen(-WIDTH, WIDTH, -50, 200, T + GAP - 0.5, 60)).transform(np.linalg.inv(np.vstack([A, [0, 0, 0, 1]]))[:3]).bounding_box()
ok("упор не выше 4 мм", hi[4] <= 4, f"{hi[4]:.2f} мм над нижним краем")
ok("середина открыта", (wm ^ on_screen(-37, 37, 0.02, 50, 0.5, 60)).volume() < 1, "74 мм без выступов перед экраном")
top = (wm ^ on_screen(-60, 60, 20, 200, -0.05, 0.05)).bounding_box()[5]
ok("опора касается планшета на высоте ≥ 85 мм", top - Z_SLOT >= 85, f"{top - Z_SLOT:.1f} мм над краем планшета, {top:.1f} мм над столом")
half = L / 2 - WIDTH / 2
ok("бока открыты", half > 30, f"планшет выступает на {half:.1f} мм с каждой стороны")

sl = [thin_area(mm_, 4.0) for mm_ in (man(stand).slice(z) for z in np.arange(3, WIDTH - 3, 1.0))]
print(f"       места тоньше 4 мм по слоям: максимум {max(sl):.2f} мм² на слое {3 + int(np.argmax(sl))} мм")
inv = np.linalg.inv(np.vstack([A, [0, 0, 0, 1]]))[:3]
rest = wm.transform(inv).slice(-REST_T / 2)
ok("перемычки между ромбами ≥ 4 мм", thin_area(rest, 4.0) < 0.3, f"тонких мест {thin_area(rest, 4.0):.2f} мм²")
ok("под ножками ≥ 4 мм", all((Manifold.cube([9, 9, 4], True).translate([x, y, 3.6]) - wm).volume() < 0.5
                              for x in (-60.5, 60.5) for y in (FOOT_IN, DEPTH - FOOT_IN)), "4 места")

print("\n== Устойчивость (опора - по резиновым ножкам, не по краю основания)")
m_st = stand.volume / 1000 * PLA * FILL
cg_st = w.center_mass
cg_t = np.array([0, Y0 + H / 2 * c - T / 2 * s, Z_SLOT + H / 2 * s + T / 2 * c])
cg = (m_st * cg_st + TAB[2] * cg_t) / (m_st + TAB[2])
print(f"       подставка ~{m_st:.0f} г, центр тяжести Y={cg_st[1]:.1f} Z={cg_st[2]:.1f}; планшет Y={cg_t[1]:.1f} Z={cg_t[2]:.1f}")
f0, f1 = FOOT_IN - FOOT_D / 2, DEPTH - FOOT_IN + FOOT_D / 2
ok("общий центр тяжести внутри основания", f0 < cg[1] < f1 and abs(cg[0]) < 40,
   f"X={cg[0]:.1f} Y={cg[1]:.1f} Z={cg[2]:.1f}; до задних ножек {f1 - cg[1]:.0f} мм, до передних {cg[1] - f0:.0f} мм")
g = 9.81e-3
W_ = (m_st + TAB[2]) * g
for name, u in (("верхний край экрана", H), ("5 мм от края", H - 5), ("центр экрана", H / 2)):
    y, z = Y0 + u * c - T * s, Z_SLOT + u * s + T * c
    arm = z * s - (f1 - y) * c                # опрокидывание назад вокруг задних ножек
    F = W_ * (f1 - cg[1]) / arm if arm > 0 else np.inf
    print(f"       нажатие на {name}: опрокинет назад сила {F:.1f} Н ({F / g / 1000:.2f} кгс)" if arm > 0
          else f"       нажатие на {name}: назад не опрокидывается")
    if u == H:
        ok("запас к нажатию пальцем 1,5 Н", F > 2 * 1.5, f"×{F / 1.5:.1f}")
        mu = F * s / (W_ + F * c)
        print(f"       чтобы не поехала при такой силе, трение ножек нужно от {mu:.2f} (резина по столу 0,6-0,9)")
        F2 = 1.5
        ok("не скользит при 1,5 Н", F2 * s / (W_ + F2 * c) < 0.5, f"нужно трение {F2 * s / (W_ + F2 * c):.2f}")
        side = W_ * (60.5 + 5) / (c * (L / 2 - 65.5))
        ok("не кренится вбок при нажатии на край", side > 5, f"нужно {side:.0f} Н")

print("\n== Жёсткость (оценка: балка по сечению, PLA 2500 МПа, 80 % жёсткости сплошного)")
E, PRESS = 2500 * 0.8, 1.5


def flex(root: float, top: float, base: float, gap: float) -> tuple[float, float]:
    """Уход верхнего края экрана при нажатии PRESS: прогиб опоры с основанием и люфт в пазу."""
    lr = REST / s
    x = np.linspace(0, lr - 3, 400)                     # от основания до верха опоры
    t = root + (top - root) * x / lr
    I = WIDTH * 0.72 * t ** 3 / 12                      # 28 % ширины уходит на ромбы
    M = PRESS * (H - x)
    d = np.trapezoid(M / (E * I) * (H - x), x)
    d += PRESS * H * 70 / (3 * E * WIDTH * base ** 3 / 12) * H      # поворот плиты между пазом и задними ножками
    lr -= 3
    return d, gap * (H - lr) / lr


d, play = flex(ROOT_T, REST_T, BASE_T, GAP)
d0, play0 = flex(6, 6, 7, 1.0)
print(f"       нажатие {PRESS} Н на верхний край: прогиб {d:.2f} мм (было {d0:.2f}), люфт паза даёт до {play:.2f} мм (было {play0:.2f})")
ok("верх экрана уходит меньше 0,5 мм", d + play < 0.5, f"{d + play:.2f} мм (было {d0 + play0:.2f})")

print("\nИТОГ:", "все проверки пройдены" if not bad else "НЕ ПРОШЛО: " + ", ".join(bad))
sys.exit(bool(bad))
