"""Проверка подставки под Galaxy Tab A9: сетка, посадка планшета, стенки, печать без поддержек, устойчивость.

    openscad -D 'detal="podstavka"' -o podstavka_tab_a9.stl podstavka_tab_a9.scad
    openscad -D 'detal="klin"' -o klin.stl podstavka_tab_a9.scad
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
T, GAP, ANG, WIDTH, DEPTH = 8.0, 0.3, 65.0, 140.0, 110.0
LIP_T, Z_SLOT, REST_T, LEG_T, BASE_T = 5.0, 8.0, 6.5, 5.5, 8.0
BUTTONS = (44 - 105.5, 88 - 105.5)   # кнопки на верхнем крае, X от середины
TAB = (211.0, 124.7, 333.0)
BED = (330.0, 320.0, 325.0)          # Bambu Lab A2L
FOOT_D, FOOT_IN = 10.0, 9.5
PLA = 1.24
FILL = 0.59                          # доля пластика при 4 периметрах и 20 %; сверено с нарезкой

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


for title, file in (("Подставка", "podstavka_tab_a9.stl"), ("Клин", "klin.stl"), ("Проба паза", "proba_paza_3_zazora.stl")):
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
    n = 3 if file.startswith("proba") else 1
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
    if file.startswith("klin"):
        wedge = m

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
hi = (wm ^ on_screen(-WIDTH, WIDTH, -50, 60, T + GAP - 0.5, 60)).transform(np.linalg.inv(np.vstack([A, [0, 0, 0, 1]]))[:3]).bounding_box()
ok("упор не выше 4 мм", hi[4] <= 4, f"{hi[4]:.2f} мм над нижним краем")
ok("середина открыта", (wm ^ on_screen(-37, 37, 0.02, 50, 0.5, 60)).volume() < 1, "74 мм без выступов перед экраном")
inv = np.linalg.inv(np.vstack([A, [0, 0, 0, 1]]))[:3]
sc = wm.transform(inv)                                    # подставка в осях экрана: X, u, n
top = (wm ^ on_screen(-69, -64, 20, 200, -0.05, 0.05)).bounding_box()[5]
ok("опора касается планшета на высоте ≥ 85 мм даже с краю", top - Z_SLOT >= 85, f"{top - Z_SLOT:.1f} мм над краем планшета")


def box(x0, x1, u0, u1, n0, n1) -> Manifold:
    return Manifold.cube([x1 - x0, u1 - u0, n1 - n0]).translate([x0, u0, n0])


print("\n== Верхний зацеп и клин")
nose = (sc ^ box(-60, 60, 100, H, T + 0.2, 40)).bounding_box()
ok("зацеп заходит на экран не больше 2 мм", 1 <= H - nose[1] <= 2, f"{H - nose[1]:.1f} мм на рамку, ширина {nose[3] - nose[0]:.0f} мм")
over = (sc ^ box(-105, 105, H - 1, 200, 1.5, 6.5)).bounding_box()
ok("кнопки не закрыты", over[0] - BUTTONS[1] >= 3, f"до кнопок {over[0] - BUTTONS[1]:.1f} мм")
wd = man(wedge)
touch = []
for x0 in np.arange(-12, 18, 0.25):                       # вдвигаем клин справа, пока не упрётся
    v = (sc ^ wd.translate([x0, H, 0.35])).volume()
    touch.append((x0, v))
stop = min(x for x, v in touch if v < 0.05)
ok("клин упирается в рабочем месте", -8 < stop < 6, f"левый конец на X = {stop:.1f}, до кнопок {stop - BUTTONS[1]:.1f} мм")
print(f"       запас клина: планшет может быть на {(stop + 12) * np.tan(np.radians(4)):.1f} мм ниже или на {(18 - stop) * np.tan(np.radians(4)):.1f} мм выше расчётного")

# вставка: перебор положений планшета (сдвиг и наклон) от «стоит на месте» до «снят»
S2 = sc.transform([[0, 1, 0, 0], [0, 0, 1, 0], [1, 0, 0, 0]])   # (X, u, n) -> (u, n, X)
sect = CrossSection()
for x in (-60, -40, -16, -12, -8, -4, 0, 4, 8, 12, 16, 40, 60):
    sect = sect + S2.slice(x)
sect = sect.simplify(0.01)
tab2 = CrossSection.square([H - 1.6, T - 1.6]).translate([0.8, 0.8]).offset(0.8, JoinType.Round, 2.0, 16)
from collections import deque  # noqa: E402

DU, DN, DA = 0.25, 0.1, 0.25
seat = (0, 0, 0)
free = {seat: True}


def is_free(k) -> bool:
    if k not in free:
        q = tab2.rotate(-k[2] * DA).translate([k[0] * DU + 0.02, k[1] * DN + 0.12])
        free[k] = (q ^ sect).area() < 0.02
    return free[k]


# наклон: низ уходит вперёд (к пользователю), верх остаётся под зацепом
queue, prev, out = deque([seat]), {seat: None}, None
assert (tab2.translate([0.02, 0.12]) ^ sect).area() < 0.05
while queue:
    k = queue.popleft()
    if k[1] * DN > T + GAP + LIP_T + 1 and k[0] * DU < -7:
        out = k
        break
    for d in ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1), *((a, b, 1) for a in (0, -1) for b in (4, 5, 6)), *((a, -b, -1) for a in (0, 1) for b in (4, 5, 6))):
        q = (k[0] + d[0], k[1] + d[1], k[2] + d[2])
        if q not in prev and -32 < q[0] < 20 and -8 < q[1] < 200 and 0 <= q[2] <= 36 and is_free(q):
            prev[q] = k
            queue.append(q)
if out:
    path, k = [], out
    while k:
        path.append(k)
        k = prev[k]
    ok("без клина планшет вынимается и вставляется", True,
       f"приподнять на {max(p[0] for p in path) * DU:.1f} мм, наклон до {max(p[2] for p in path) * DA:.1f}°")
else:
    ok("без клина планшет вынимается и вставляется", False, f"путь не найден, проверено {len(prev)}")
# с клином: сдвиги на 0,6 мм в любую сторону должны упираться
full = sc + wd.translate([stop, H, 0.35])
tb = box(-L / 2, L / 2, 0.05, H - 0.02, 0.05, T - 0.05)
held = {n: (full ^ tb.translate(d)).volume() for n, d in
        (("вверх", [0, 0.6, 0]), ("вниз", [0, -0.6, 0]), ("вперёд", [0, 0, 0.6]), ("назад", [0, 0, -0.6]))}
ok("с клином сдвинуть нельзя", min(held.values()) > 1, ", ".join(held))

print("\n== Остальное")
half = L / 2 - WIDTH / 2
ok("бока открыты", half > 30, f"планшет выступает на {half:.1f} мм с каждой стороны")

for z in np.arange(3.0, WIDTH - 3, 1.0):
    a = thin_area(man(stand).slice(z), 4.0)
    if a > 1:
        print(f"       слой {z:.0f} мм (X = {z - 70:.0f}): тоньше 4 мм на {a:.1f} мм²")
rest = sc.slice(-REST_T / 2)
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

print("\n== Жёсткость (оценка: плоская рама, PLA 2500 МПа, 80 % жёсткости сплошного)")
E = 2500 * 0.8


def frame(nodes, bars, fixed, load) -> np.ndarray:
    """Плоская рама: узлы [y, z], стержни (i, j, толщина, рабочая ширина); fixed - закреплённые степени свободы."""
    K = np.zeros((3 * len(nodes),) * 2)
    for i, j, t, b in bars:
        (y0, z0), (y1, z1) = nodes[i], nodes[j]
        l = np.hypot(y1 - y0, z1 - z0)
        cc, ss = (y1 - y0) / l, (z1 - z0) / l
        ea, ei = E * b * t / l, E * b * t ** 3 / 12
        k = np.zeros((6, 6))
        k[np.ix_([0, 3], [0, 3])] = [[ea, -ea], [-ea, ea]]
        k[np.ix_([1, 2, 4, 5], [1, 2, 4, 5])] = ei / l ** 3 * np.array(
            [[12, 6 * l, -12, 6 * l], [6 * l, 4 * l * l, -6 * l, 2 * l * l], [-12, -6 * l, 12, -6 * l], [6 * l, 2 * l * l, -6 * l, 4 * l * l]])
        R = np.kron(np.eye(2), np.array([[cc, ss, 0], [-ss, cc, 0], [0, 0, 1]]))
        d = np.r_[3 * i:3 * i + 3, 3 * j:3 * j + 3]
        K[np.ix_(d, d)] += R.T @ k @ R
    fr = np.setdiff1d(np.arange(len(K)), fixed)
    x = np.zeros(len(K))
    x[fr] = np.linalg.solve(K[np.ix_(fr, fr)], load[fr])
    return x


def P_(u, n):
    return [Y0 + u * c - n * s, Z_SLOT + u * s + n * c]


nodes = [[f0, 4], P_(-4, -3), [82, 4], [f1 - 5, 4], P_(76, -4), P_(H, -3)]
W72 = WIDTH * 0.72
bars = [(0, 1, 10, WIDTH), (1, 2, BASE_T, WIDTH), (2, 3, BASE_T, WIDTH), (1, 4, REST_T, W72), (2, 4, LEG_T, W72), (4, 5, REST_T, 60)]
for PRESS in (1.5, 3.0):
    load = np.zeros(18)
    load[15:17] = PRESS * s, -PRESS * c
    x = frame(nodes, bars, [0, 1, 10], load)
    d = x[15] * s - x[16] * c
    print(f"       нажатие {PRESS} Н на верхний край: верх уходит на {d:.2f} мм, люфта нет (клин)")
    if PRESS == 1.5:
        ok("верх экрана уходит меньше 0,2 мм", d < 0.2, f"{d:.2f} мм (без ноги и клина было 0,21)")

print("\nИТОГ:", "все проверки пройдены" if not bad else "НЕ ПРОШЛО: " + ", ".join(bad))
sys.exit(bool(bad))
