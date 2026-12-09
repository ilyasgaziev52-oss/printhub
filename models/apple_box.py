"""Шкатулка «Яблоко» из гипса: корпус и крышка с хвостиком и листиком — мастер-модели для опалубок.

Диаметр 90 мм (по характеристикам изделия). Форма и пропорции сняты с фото (контур подогнан с учётом
наклона камеры): тело почти круглое — высота тела ≈ 0.88 диаметра, верх полнее низа, ямка у хвостика,
плоское донце Ø46; разъём чуть выше самого широкого места, кромки у разъёма скруглены (видна «линия»).
В сборе с хвостиком — 93 мм: с «высотой 8.5 см» из характеристик фото при диаметре 90 не сходится
(при необходимости — общий масштаб).

Обе детали — оболочки со стенкой 7.5 мм: так выходит вес изделия (285 г) из высокопрочного гипса
(35 МПа, ≈1.55 г/см³). Полости без поднутрений (не расширяются вглубь — сердечник/заглушку вынимают
через вход). Крышка снизу — с пояском-кольцом, входит в корпус с зазором 0.6 мм. Хвостик — толстый
обрубок со срезанным верхом; листик с жилками стоит наклонно у хвостика, снизу заполнен до крышки
(без поднутрений, гипсовый лист не отломится).

Запуск: python models/apple_box.py [папка]   (по умолчанию dist/apple)
Пишет STL корпуса, крышки (поясок на столе), сборки и 3MF с обеими деталями.
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np
import trimesh
from manifold3d import CrossSection, FillRule, JoinType, Manifold, OpType

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sulzer_pump import write_3mf  # noqa: E402

SEG = 256                  # сегментов по окружности: гладкая поверхность для силикона

# ---------------------------------------------------------------- размеры, мм
D = 90.0                   # диаметр
H_TOTAL = 93.0             # высота в сборе, до верха хвостика (пропорции фото: тело ≈ 0.88 диаметра)
R = D / 2
H_WIDE = 34.0              # высота самого широкого места
R_BASE = 23.0              # радиус плоского донца
TOP = 79.0                 # верх тела (без ямки), у хвостика
N_TOP, N_BOT = 2.6, 2.4    # «полнота» верха и низа (суперэллипс): 2 — шар, больше — плотнее
DIMPLE, DIMPLE_R = 2.5, 10.0   # ямка под хвостиком: глубина и радиус
SEAM = 44.5                # высота разъёма корпус / крышка
EDGE_R = 1.5               # скругление кромок у разъёма (видимая «линия» между крышкой и корпусом)
FOOT_R = 2.0               # скругление кромки донца

WALL = 7.5                 # толщина стенок корпуса и крышки (подобрана под вес изделия)
BOTTOM = 7.0               # толщина дна корпуса
BOWL_R = 14.0              # скругление дна полости корпуса (гладкая чаша, как на фото)
LID_BOWL_R = 8.0           # скругление свода полости крышки
CAV_R = 1.0                # скругление внутренних кромок у входа в полость
LIP_H = 6.0                # поясок крышки: высота
LIP_WALL = 4.0             # поясок крышки: толщина кольца
LIP_GAP = 0.6              # зазор пояска в полости по радиусу (краска + лак)
LIP_CH = 1.0               # фаска внизу пояска

PLASTER = 1.55             # плотность высокопрочного гипса (35 МПа, как в характеристиках), г/см³
WEIGHT = 285.0             # вес изделия по характеристикам, г

B_BOT = H_WIDE / (1 - (R_BASE / R) ** N_BOT) ** (1 / N_BOT)   # полуось низа: донце ровно R_BASE
B_TOP = TOP - H_WIDE


# ---------------------------------------------------------------- профиль тела
def radius_at(h: float) -> float:
    """Радиус тела на высоте h (без ямки)."""
    n = N_BOT if h <= H_WIDE else N_TOP
    t = (H_WIDE - h) / B_BOT if h <= H_WIDE else (h - H_WIDE) / B_TOP
    t = min(1.0, max(0.0, t))
    return R * (1 - t ** n) ** (1 / n)


def top_at(r: float) -> float:
    """Высота верха тела на радиусе r (с ямкой под хвостиком)."""
    t = min(1.0, max(0.0, r / R))
    h = H_WIDE + B_TOP * (1 - t ** N_TOP) ** (1 / N_TOP)
    return h - DIMPLE * math.exp(-(r / DIMPLE_R) ** 2)


def body_profile(n: int = 600) -> np.ndarray:
    """Полный (зеркальный) контур тела в плоскости (x, z): снизу вверх по правой стороне и обратно по левой."""
    pts = []
    # правая сторона: от донца до разъёма — по высоте, выше — по радиусу (верх пологий)
    for h in np.linspace(0.0, H_WIDE + 0.75 * B_TOP, n):
        pts.append((radius_at(h), h))
    r_turn = pts[-1][0]
    for r in np.linspace(r_turn, 0.0, n)[1:]:
        pts.append((r, top_at(r)))
    right = np.array(pts)
    left = right[::-1].copy()
    left[:, 0] *= -1
    return np.vstack([right, left[1:-1]])


def section(pts: np.ndarray) -> CrossSection:
    cs = CrossSection([pts], FillRule.NonZero)
    return cs if cs.area() > 0 else CrossSection([pts[::-1]], FillRule.NonZero)


def rect(x0: float, x1: float, z0: float, z1: float) -> CrossSection:
    return CrossSection.square((x1 - x0, z1 - z0)).translate((x0, z0))


def round_convex(cs: CrossSection, r: float) -> CrossSection:
    return cs.offset(-r, JoinType.Round, 2.0, 64).offset(r, JoinType.Round, 2.0, 64)


def revolve(cs: CrossSection) -> Manifold:
    return Manifold.revolve(cs.simplify(0.005), SEG)


# ---------------------------------------------------------------- полости
def half_width(cs: CrossSection, z: float) -> float:
    band = cs ^ rect(0, R + 1, z - 0.01, z + 0.01)
    return band.bounds()[2] if not band.is_empty() else 0.0


def open_cavity(wall: float, z_open: float, step: float, r_open: float, z_stop: float, bowl_r: float) -> CrossSection:
    """Сечение полости, открытой на высоте z_open: стенка wall от наружной поверхности тела, от входа вглубь
    (step < 0 — вниз, > 0 — вверх) до z_stop. Вглубь полость не расширяется (без поднутрений: заглушку или
    сердечник вынимают через вход). Снаружи входа продлена на 20 мм — чтобы прорезать деталь насквозь."""
    inner = section(body_profile()).offset(-wall, JoinType.Round, 2.0, 64)
    pts, r_run, z = [], r_open, z_open
    while (z - z_stop) * step < 0:
        r_run = min(r_run, half_width(inner, z))
        if r_run <= 0.5:
            break
        pts.append((r_run, z))
        z += step
    z_end = pts[-1][1]
    right = np.array([(0.0, z_open - 20 * np.sign(step)), (r_open, z_open - 20 * np.sign(step))] + pts + [(0.0, z_end)])
    left = right[::-1].copy()
    left[:, 0] *= -1
    return round_convex(section(np.vstack([right, left[1:-1]])), bowl_r)


def round_rim(shell: CrossSection, r: float, z0: float, z1: float) -> CrossSection:
    """Скруглить кромки сечения только в полосе высот z0..z1 (у входа в полость)."""
    band = rect(-R - 1, R + 1, z0, z1)
    return (round_convex(shell, r) ^ band) + (shell - band)


# ---------------------------------------------------------------- корпус и крышка
def build() -> dict[str, Manifold]:
    body = section(body_profile())
    lower = body ^ rect(-R - 1, R + 1, -1, SEAM)
    upper = body ^ rect(-R - 1, R + 1, SEAM, TOP + 5)
    lower = round_convex(lower, EDGE_R)                   # кромка разъёма и кромка донца
    lower = round_convex(lower, FOOT_R) + (lower ^ rect(-R, R, FOOT_R, SEAM))
    upper = round_convex(upper, EDGE_R)

    # корпус: чаша, стенка WALL, дно BOTTOM
    r_rim = half_width(body.offset(-WALL, JoinType.Round, 2.0, 64), SEAM)
    cav = open_cavity(WALL, SEAM, -0.25, r_rim, BOTTOM, BOWL_R) ^ rect(-R, R, BOTTOM, SEAM + 30)
    corpus = revolve(round_rim(lower - cav, CAV_R, SEAM - 4, SEAM + 1))

    # крышка: оболочка той же толщины, снизу поясок-фиксатор (кольцо), входит в корпус с зазором
    lip_r = r_rim - LIP_GAP
    z0 = SEAM - LIP_H
    lip = section(np.array([(-lip_r + LIP_CH, z0), (lip_r - LIP_CH, z0), (lip_r, z0 + LIP_CH), (lip_r, SEAM + 0.5),
                            (-lip_r, SEAM + 0.5), (-lip_r, z0 + LIP_CH)]))          # фаска внизу пояска
    lid_cav = open_cavity(WALL, z0, 0.25, lip_r - LIP_WALL, TOP, LID_BOWL_R)
    lid_shell = round_rim((upper + lip) - lid_cav, CAV_R, z0 - 1, z0 + 4)
    lid = revolve(lid_shell) + stem() + leaf()
    return {"корпус": corpus, "крышка": lid, "_cav_rim": r_rim, "_lip_r": lip_r}


# ---------------------------------------------------------------- хвостик
STEM_LEAN = (-1.6, 0.4)    # смещение верха хвостика, мм (на фото — чуть наклонён)


def stem() -> Manifold:
    """Толстый хвостик-обрубок: расширяется к крышке, у верха — небольшой «срез» шире ствола."""
    z0 = top_at(0.0)
    z1 = H_TOTAL
    # (доля высоты, радиус)
    prof = [(-0.30, 6.0), (0.00, 7.6), (0.07, 6.4), (0.18, 5.6), (0.45, 5.2), (0.72, 5.3), (0.86, 5.9),
            (0.95, 6.2), (0.985, 5.9), (1.0, 5.3)]
    parts, discs = [], []
    for f, r in prof:
        z = z0 + f * (z1 - z0)
        k = max(0.0, f) ** 1.6
        x, y = STEM_LEAN[0] * k, STEM_LEAN[1] * k
        discs.append(Manifold.cylinder(0.01, r, r, 96).translate((x, y, z - 0.005)))
    for a, b in zip(discs, discs[1:]):
        parts.append(Manifold.batch_hull([a, b]))
    return Manifold.batch_boolean(parts, OpType.Add)


# ---------------------------------------------------------------- листик
LEAF_L, LEAF_W = 27.0, 19.0     # длина и ширина листика
LEAF_DIR = math.radians(6.0)    # направление от хвостика (0 — по +X)
LEAF_TILT = math.radians(42.0)  # наклон пластины вокруг средней жилки: задний край выше
LEAF_ROOT = 3.5                 # начало листика от оси хвостика
LEAF_T = 1.6                    # толщина переднего края над крышкой


def leaf_halfwidth(s: np.ndarray) -> np.ndarray:
    s = np.clip(s, 0.0, 1.0)
    w = (np.sin(math.pi * s ** 0.8)) ** 0.85 * LEAF_W / 2
    return np.maximum(w, 1.6 * (1 - s) ** 4)        # черешок у хвостика


def leaf() -> Manifold:
    """Листик-«клин»: верх — наклонная пластина с прожилками, низ заполнен до крышки."""
    ss = np.linspace(0, 1, 160)
    hw = leaf_halfwidth(ss)
    u = LEAF_ROOT + ss * LEAF_L
    cb = math.cos(LEAF_TILT)
    outline = np.vstack([np.column_stack([u, -hw * cb]), np.column_stack([u[::-1], (hw * cb)[::-1]])])
    c, s_ = math.cos(LEAF_DIR), math.sin(LEAF_DIR)
    rot = np.array([[c, -s_], [s_, c]])
    plan = outline @ rot.T
    fp = section(plan).simplify(0.01)
    slab = Manifold.extrude(fp, 1.0).refine_to_length(0.35)

    def surf(xy: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        loc = xy @ rot                       # обратно в (u, v·cos)
        uu = loc[:, 0]
        vv = loc[:, 1] / cb                  # поперёк листа, в его плоскости
        sl = (uu - LEAF_ROOT) / LEAF_L
        w = leaf_halfwidth(sl)
        r = np.hypot(xy[:, 0], xy[:, 1])
        lid = np.array([top_at(float(q)) for q in r])
        # передний край лежит на крышке, задний поднят наклоном
        front_y = -w * cb
        fr = np.hypot(*(np.column_stack([uu, front_y]) @ rot.T).T)
        base = np.array([top_at(float(q)) for q in fr])
        z = base + LEAF_T + (vv + w) * math.sin(LEAF_TILT)
        # лист чуть сложен вдоль жилки (желобком) и выгнут по длине
        z += 0.10 * np.abs(vv) + 1.2 * np.sin(math.pi * np.clip(sl, 0, 1)) * (1 - np.abs(vv) / (w + 1e-6)) * 0.5
        # средняя жилка — желобок, боковые жилки — бороздки ёлочкой к кончику
        z -= 0.55 * np.exp(-(vv / 0.55) ** 2) * (sl > 0.04) * (1 - sl * 0.5)
        for k in range(1, 7):
            s0 = 0.10 + 0.13 * k
            d_along = sl * LEAF_L - (s0 * LEAF_L + np.abs(vv) * 0.95)       # линия под углом ~45° к кончику
            fade = np.clip(1 - np.abs(vv) / (w + 1e-6), 0, 1) ** 0.7 * (np.abs(vv) > 0.8)
            z -= 0.32 * np.exp(-(d_along / 0.45) ** 2) * fade * (sl < 0.95)
        # кромка листа чуть скруглена: у самого края опускаем на 0.4 мм
        edge = np.clip((w - np.abs(vv)) / 1.2, 0, 1)
        z -= 0.4 * (1 - edge)
        return z, lid - 2.0

    def warp(v: np.ndarray) -> np.ndarray:
        v = np.array(v, dtype=float)
        top, bot = surf(v[:, :2])
        top = np.maximum(top, bot + 0.6)
        out = v.copy()
        out[:, 2] = bot + v[:, 2] * (top - bot)
        return out

    return slab.warp_batch(warp)


# ---------------------------------------------------------------- вывод
def to_trimesh(m: Manifold) -> trimesh.Trimesh:
    mm = m.to_mesh()
    return trimesh.Trimesh(np.asarray(mm.vert_properties)[:, :3], np.asarray(mm.tri_verts), process=True)


def main(out_dir: str) -> None:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    parts = build()
    corpus, lid = parts["корпус"], parts["крышка"]
    t_c, t_l = to_trimesh(corpus), to_trimesh(lid)
    for name, t in (("корпус", t_c), ("крышка", t_l)):
        assert t.is_watertight and t.is_winding_consistent and t.volume > 0, f"{name}: не замкнута"
    vol = (t_c.volume + t_l.volume) / 1000
    print(f"Корпус: {t_c.extents.round(1)} мм, {t_c.volume / 1000:.1f} см³")
    print(f"Крышка: {t_l.extents.round(1)} мм, {t_l.volume / 1000:.1f} см³")
    print(f"Полость у края Ø{2 * parts['_cav_rim']:.1f} мм, поясок крышки Ø{2 * parts['_lip_r']:.1f} мм")
    asm = trimesh.util.concatenate([t_c, t_l])
    print(f"В сборе: {asm.extents.round(1)} мм, гипс {vol:.1f} см³ ≈ {vol * PLASTER:.0f} г "
          f"(при {PLASTER} г/см³; изделие — {WEIGHT:.0f} г)")

    t_c.export(out / "Яблоко_корпус.stl")
    lid_flat = t_l.copy()
    lid_flat.apply_translation((0, 0, -lid_flat.bounds[0][2]))         # поясок на столе
    lid_flat.export(out / "Яблоко_крышка.stl")
    closed = to_trimesh(corpus + lid)
    closed.export(out / "Яблоко_в_сборе.stl")
    write_3mf(out / "Яблоко_шкатулка.3mf", [
        ("Яблоко - корпус", [("Корпус", t_c)], (75.0, 128.0)),
        ("Яблоко - крышка", [("Крышка", lid_flat)], (180.0, 128.0)),
    ], "Яблоко-шкатулка")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "dist/apple")
