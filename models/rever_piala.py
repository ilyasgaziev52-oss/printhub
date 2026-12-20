"""REVER — гипсовая пиала под свечу (мастер-модель для силиконовой формы).

Запуск (Blender 4.x, без окна):
    blender -b -P models/rever_piala.py -- [папка] [--no-render] [--views=3-4,top,side,logo,ornament]

Результат в папке (по умолчанию dist/rever_piala):
    REVER_piala.stl    — модель изделия в мм (мастер для печати и снятия силиконовой формы)
    REVER_piala.blend  — сцена Blender: модель, материал «гипс», свет, камеры
    render_*.png       — превью (Cycles)

Как устроено. Пиала — тело вращения: один замкнутый профиль (дно внутри → стенка → губа → наружная
стенка → ножка → низ) поворачивается вокруг оси. Весь декор сделан смещением поверхности вдоль нормали,
а не булевыми операциями, поэтому края рельефа гладкие и скруглённые — гипс заполняет их без пузырей,
а силикон снимается без надрывов:
  * орнамент (один) — пояс «қошқар мүйіз» (бараний рог) на наружной стенке: тонкая линия-кольцо, из
    которой поднимаются парные завитки; всё одной линией постоянной толщины;
  * логотип REVER — на внутренней стенке у самого края (по центру задней стенки, если смотреть
    спереди); контуры берутся из models/rever_logo.svg и равномерно утолщаются до LOGO_STROKE;
  * крестик в центре дна — тонкие сужающиеся лучи для точной установки фитиля.
Сетка у каждого кольца своя: плотная только на кромках рельефа, редкая на гладких местах; кольца сшиты
треугольниками, тело замкнутое (watertight).
"""
from __future__ import annotations

import math
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent

# ─────────────────────────── параметры (мм) ───────────────────────────
D_RIM = 98.0            # наружный диаметр по верху (не больше 100)
Z_WALL_TOP = 51.0       # высота наружной стенки до начала губы (вся высота ≈ +2,2)
LIP_T = 4.4             # толщина стенки у края = диаметр скруглённой губы
FOOT_R = 23.0           # радиус ножки (Ø46)
FOOT_H = 4.0            # высота ножки до галтели
FOOT_ROUND = 0.8        # скругление нижней кромки ножки
COVE_R = 1.5            # галтель между ножкой и чашей
FLOOR_Z = 8.0           # высота дна внутри (толщина дна под фитилём)
FLOOR_FLAT_R = 15.0     # радиус плоской площадки дна (под фитиль)
BODY_BELLY = 10.0       # насколько «полная» чаша у дна
BODY_FLARE = 5.0        # раскрытие стенки к краю: больше — более открытая пиала

ORN_COUNT = 16          # орнамент «қошқар мүйіз»: сколько мотивов по кругу
ORN_Z_LINE = 28.5       # высота линии-кольца, из которой растут рога
ORN_R0 = 3.8            # радиус завитка (ширина мотива ≈ 3,4·R0 + линия)
ORN_STEM = 4.2          # высота стебля от линии до развилки
ORN_TURNS = 1.25        # оборотов завитка
ORN_R_END = 0.28        # радиус в конце завитка, доля R0
ORN_STROKE = 0.9        # толщина линии орнамента
ORN_DEPTH = 0.6         # глубина (>0 — углублённый, <0 — выпуклый)
ORN_EDGE = 0.2          # полуширина скругления кромки

LOGO_SVG = HERE / "rever_logo.svg"
LOGO_STEM_UNITS = 151.89  # толщина стебля буквы R в единицах SVG (исходное тонкое начертание)
LOGO_CAP = 11.0         # высота логотипа после утолщения
LOGO_STROKE = 1.0       # толщина линии букв после утолщения (в исходнике при этой высоте было бы 0,51)
LOGO_DEPTH = 0.8        # глубина гравировки (>0 — углублённый, <0 — выпуклый)
LOGO_EDGE = 0.18        # полуширина скругления кромки
LOGO_GAP = 3.0          # от верха логотипа до начала губы (по стенке)
LOGO_ANGLE = math.pi / 2  # где на окружности (π/2 — задняя стенка при виде спереди)

CROSS_ARM = 9.0         # длина луча крестика от центра
CROSS_W0 = 1.1          # ширина луча у центра
CROSS_W1 = 0.45         # ширина у кончика (кончик круглый)
CROSS_DEPTH = 0.5
CROSS_EDGE = 0.12

FINE = 0.08             # шаг сетки на кромках логотипа и крестика
ORN_FINE = 0.1          # шаг сетки на кромках орнамента
PROBE = 0.14            # шаг, которым кольцо «ощупывается» в поисках кромок рельефа
NEIGHBOURS = 3          # на сколько соседних колец распространяется плотная сетка
STEP = 0.5              # шаг по профилю на гладких местах
STEP_CORNER = 0.15      # шаг на скруглениях
BASE_DEG = 1.5          # шаг по окружности на гладких местах, градусы


# ─────────────────────────── профиль ───────────────────────────
def bez(P, n=1500):
    P = np.asarray(P, float)
    t = np.linspace(0, 1, n)[:, None]
    return (1 - t) ** 3 * P[0] + 3 * (1 - t) ** 2 * t * P[1] + 3 * (1 - t) * t ** 2 * P[2] + t ** 3 * P[3]


def arc(c, R, a0, a1, n=400):
    a = np.linspace(a0, a1, n)
    return np.c_[c[0] + R * np.cos(a), c[1] + R * np.sin(a)]


def line(p, q, n=200):
    return np.linspace(p, q, n)


def build_profile():
    """Плотная полилиния (r, z) и границы участков по длине дуги."""
    r_top = D_RIM / 2
    body0 = np.array([FOOT_R + COVE_R, FOOT_H + COVE_R])          # начало чаши над галтелью
    P = [body0, body0 + [BODY_BELLY, 0.0], [r_top - BODY_FLARE, 30.0], [r_top, Z_WALL_TOP]]
    O = np.array(P[3])
    tdir = np.array(P[3]) - np.array(P[2])
    tdir /= np.linalg.norm(tdir)
    I = O + LIP_T * np.array([-tdir[1], tdir[0]])                   # внутренний край губы
    Q = [[FLOOR_FLAT_R, FLOOR_Z], [FLOOR_FLAT_R + BODY_BELLY + 1.0, FLOOR_Z], I - 21.0 * tdir, I]
    C = (I + O) / 2
    a_i = math.atan2(*(I - C)[::-1])
    a_o = math.atan2(*(O - C)[::-1])
    if a_o > a_i:
        a_o -= 2 * math.pi
    pieces = [
        ("floor", line([0.0, FLOOR_Z], [FLOOR_FLAT_R, FLOOR_Z])),
        ("inner", bez(Q)),
        ("lip", arc(C, LIP_T / 2, a_i, a_o)),
        ("outer", bez(P[::-1])),
        ("cove", arc(body0 - [0, COVE_R], COVE_R, math.pi / 2, math.pi)),
        ("foot", line([FOOT_R, FOOT_H], [FOOT_R, FOOT_ROUND])),
        ("round", arc([FOOT_R - FOOT_ROUND, FOOT_ROUND], FOOT_ROUND, 0.0, -math.pi / 2)),
        ("bottom", line([FOOT_R - FOOT_ROUND, 0.0], [0.0, 0.0])),
    ]
    pts, marks = [pieces[0][1][:1]], {}
    s0 = 0.0
    for name, p in pieces:
        p = p[1:]
        seg = np.r_[pts[-1][-1:], p]
        s1 = s0 + np.linalg.norm(np.diff(seg, axis=0), axis=1).sum()
        marks[name] = (s0, s1)
        s0 = s1
        pts.append(p)
    prof = np.vstack(pts)
    s = np.r_[0, np.cumsum(np.linalg.norm(np.diff(prof, axis=0), axis=1))]
    return prof, s, marks, I, O


# ─────────────────────────── логотип REVER из SVG ───────────────────────────
def _flatten_path(d: str, n=16):
    """Подпути SVG-пути (команды M/m, L/l, C/c, Z/z) → список замкнутых полилиний."""
    tok = re.findall(r"[MmLlCcZz]|-?\d*\.?\d+(?:[eE]-?\d+)?", d)
    out, cur, start, pts, cmd, i = [], np.zeros(2), np.zeros(2), [], None, 0

    def num(k):
        return np.array([[float(tok[i + 2 * j]), float(tok[i + 2 * j + 1])] for j in range(k)])

    while i < len(tok):
        if tok[i].isalpha():
            cmd = tok[i]
            i += 1
            if cmd in "Zz":
                out.append(np.array(pts))
                pts, cur = [], start.copy()
            continue
        if cmd in "Mm":
            p = num(1)[0]
            i += 2
            cur = p if cmd == "M" else cur + p
            start, pts = cur.copy(), [cur.copy()]
            cmd = "L" if cmd == "M" else "l"
        elif cmd in "Ll":
            p = num(1)[0]
            i += 2
            cur = p if cmd == "L" else cur + p
            pts.append(cur.copy())
        elif cmd in "Cc":
            c = num(3)
            i += 6
            if cmd == "c":
                c = c + cur
            t = np.linspace(0, 1, n + 1)[1:, None]
            seg = (1 - t) ** 3 * cur + 3 * (1 - t) ** 2 * t * c[0] + 3 * (1 - t) * t ** 2 * c[1] + t ** 3 * c[2]
            pts.extend(seg)
            cur = c[2].copy()
        else:
            raise ValueError(f"команда SVG не поддержана: {cmd}")
    if len(pts) > 1:
        out.append(np.array(pts))
    return out


def load_logo():
    """Рёбра контуров логотипа в мм (x вправо от центра, y вверх от низа букв) и величина утолщения."""
    root = ET.parse(LOGO_SVG).getroot()
    loops = []
    for el in root.iter():
        tag = el.tag.rsplit("}", 1)[-1]
        if tag == "path":
            loops += _flatten_path(el.get("d"))
        elif tag == "polygon":
            loops.append(np.array([[float(v) for v in p.split(",")] for p in el.get("points").split()]))
    allp = np.vstack(loops)
    lo, hi = allp.min(0), allp.max(0)
    sc = (LOGO_CAP - LOGO_STROKE) / (hi[1] - lo[1] - LOGO_STEM_UNITS)
    off = (LOGO_STROKE - LOGO_STEM_UNITS * sc) / 2
    edges = []
    for lp in loops:
        q = np.c_[(lp[:, 0] - (lo[0] + hi[0]) / 2) * sc, (hi[1] - lp[:, 1]) * sc]
        edges.append(np.c_[q, np.roll(q, -1, axis=0)])
    edges = np.vstack(edges)
    edges = edges[np.hypot(edges[:, 2] - edges[:, 0], edges[:, 3] - edges[:, 1]) > 1e-9]
    return edges, off, (hi[1] - lo[1]) * sc, (hi[0] - lo[0]) * sc


def signed_dist(x, y, edges):
    """Расстояние до набора замкнутых контуров: < 0 внутри (правило чёт/нечет)."""
    x1, y1, x2, y2 = (edges[:, k][None, :] for k in range(4))
    px, py = x[:, None], y[:, None]
    vx, vy = x2 - x1, y2 - y1
    t = np.clip(((px - x1) * vx + (py - y1) * vy) / (vx * vx + vy * vy), 0, 1)
    d = np.hypot(px - x1 - t * vx, py - y1 - t * vy).min(1)
    cross = ((y1 > py) != (y2 > py)) & (px < x1 + (py - y1) * vx / np.where(vy == 0, 1e-30, vy))
    return np.where(cross.sum(1) % 2 == 1, -d, d)


def dist_segments(x, y, seg):
    x1, y1, x2, y2 = (seg[:, k][None, :] for k in range(4))
    px, py = x[:, None], y[:, None]
    vx, vy = x2 - x1, y2 - y1
    t = np.clip(((px - x1) * vx + (py - y1) * vy) / (vx * vx + vy * vy), 0, 1)
    return np.hypot(px - x1 - t * vx, py - y1 - t * vy).min(1)


def smoothstep(e0, e1, x):
    t = np.clip((x - e0) / (e1 - e0), 0, 1)
    return t * t * (3 - 2 * t)


# ─────────────────────────── орнамент «қошқар мүйіз» ───────────────────────────
def horn_strokes():
    """Правая половина мотива (левая — зеркало): стебель и завиток. u вправо, v вверх от линии-кольца."""
    sweep = ORN_TURNS * 2 * math.pi
    a = np.linspace(0, sweep, 160)
    r = ORN_R0 * (1 - (1 - ORN_R_END) * a / sweep)
    pts = np.c_[ORN_R0 + r * np.cos(math.pi - a), ORN_STEM + r * np.sin(math.pi - a)]
    pts = np.vstack([[0.0, 0.0], pts])
    return np.c_[pts[:-1], pts[1:]], float(pts[:, 0].max()), float(pts[:, 1].max())


# ─────────────────────────── сетка ───────────────────────────
def build_mesh():
    prof, s_dense, marks, I, O = build_profile()
    tang = np.gradient(prof, axis=0)
    tang /= np.linalg.norm(tang, axis=1)[:, None]
    normal = np.c_[-tang[:, 1], tang[:, 0]]                          # наружу из тела

    # логотип: полоса на внутренней стенке под губой
    logo_edges, logo_off, logo_h, logo_w = load_logo()
    s_I = marks["inner"][1]
    s_logo_base = s_I - LOGO_GAP - logo_off - logo_h                # s нижней кромки исходных букв
    logo_band = (s_logo_base - logo_off - 0.6, s_logo_base + logo_h + logo_off + 0.6)
    r_logo = float(np.interp(s_logo_base + logo_h / 2, s_dense, prof[:, 0]))
    logo_half_ang = (logo_w / 2 + logo_off + 1.0) / r_logo

    # орнамент: полоса на наружной стенке (s растёт сверху вниз)
    horn, horn_w, horn_top = horn_strokes()
    om = (s_dense >= marks["outer"][0]) & (s_dense <= marks["outer"][1])
    s_line = float(np.interp(ORN_Z_LINE, prof[om][::-1, 1], s_dense[om][::-1]))
    orn_hw = ORN_STROKE / 2
    orn_band = (s_line - horn_top - orn_hw - 0.6, s_line + orn_hw + 0.6)
    pitch = 2 * math.pi / ORN_COUNT

    cross_band = (0.0, CROSS_ARM + CROSS_W1 + 0.3)
    corners = [marks["lip"], marks["cove"], marks["round"]]

    def spacing(s):
        if cross_band[0] <= s <= cross_band[1] or logo_band[0] <= s <= logo_band[1]:
            return FINE
        if orn_band[0] <= s <= orn_band[1]:
            return ORN_FINE
        if any(a - 0.3 <= s <= b + 0.3 for a, b in corners):
            return STEP_CORNER
        return STEP

    rows = [0.0]
    while rows[-1] < s_dense[-1]:
        rows.append(rows[-1] + spacing(rows[-1]))
    rows[-1] = s_dense[-1]
    rows = np.array(rows)
    R = np.interp(rows, s_dense, prof[:, 0])
    Z = np.interp(rows, s_dense, prof[:, 1])
    N = np.c_[np.interp(rows, s_dense, normal[:, 0]), np.interp(rows, s_dense, normal[:, 1])]
    N /= np.linalg.norm(N, axis=1)[:, None]
    R[0] = R[-1] = 0.0

    def relief(i, th):
        """Рельеф кольца i в углах th: (доля глубины 0…1, глубина, шаг сетки на кромке) или None."""
        r, s = R[i], rows[i]
        if s <= cross_band[1]:                                       # крестик на дне
            px, py = r * np.cos(th), r * np.sin(th)
            dmin = np.full(th.shape, np.inf)
            for ax, ay in ((1, 0), (0, 1), (-1, 0), (0, -1)):
                along = px * ax + py * ay
                perp = np.abs(-px * ay + py * ax)
                w = (CROSS_W0 + (CROSS_W1 - CROSS_W0) * np.clip(along / CROSS_ARM, 0, 1)) / 2
                d = np.where(along <= CROSS_ARM, perp - w, np.hypot(along - CROSS_ARM, perp) - CROSS_W1 / 2)
                d = np.where(along < 0, np.hypot(px, py) - CROSS_W0 / 2, d)
                dmin = np.minimum(dmin, d)
            return 1 - smoothstep(-CROSS_EDGE, CROSS_EDGE, dmin), CROSS_DEPTH, FINE
        if logo_band[0] <= s <= logo_band[1]:                        # логотип
            da = np.angle(np.exp(1j * (th - LOGO_ANGLE)))
            t = np.zeros(th.shape)
            m = np.abs(da) <= logo_half_ang
            if m.any():
                sd = signed_dist(-r * da[m], np.full(m.sum(), s - s_logo_base), logo_edges)
                t[m] = 1 - smoothstep(logo_off - LOGO_EDGE, logo_off + LOGO_EDGE, sd)
            return t, LOGO_DEPTH, FINE
        if orn_band[0] <= s <= orn_band[1]:                          # орнамент
            u = np.abs(r * (np.mod(th + pitch / 2, pitch) - pitch / 2))
            v = np.full(th.shape, s_line - s)
            d = np.abs(v)
            m = u <= horn_w + orn_hw + ORN_EDGE + 0.2
            if m.any():
                d[m] = np.minimum(d[m], dist_segments(u[m], v[m], horn))
            return 1 - smoothstep(orn_hw - ORN_EDGE, orn_hw + ORN_EDGE, d), ORN_DEPTH, ORN_FINE
        return None

    base = np.arange(0, 2 * math.pi - 1e-9, math.radians(BASE_DEG))

    def edge_runs(i):
        """Где на кольце i проходят кромки рельефа: (шаг сетки, [(угол от, угол до), …]) или None."""
        r = R[i]
        if r <= 0:
            return None
        n = max(96, int(math.ceil(2 * math.pi * r / PROBE)))
        tp = np.arange(n) * (2 * math.pi / n)
        res = relief(i, tp)
        if res is None:
            return None
        t, _, fine = res
        edge = (t > 1e-3) & (t < 1 - 1e-3)
        edge |= np.abs(t - np.roll(t, 1)) > 0.3
        for k in (1, 2):
            edge = edge | np.roll(edge, k) | np.roll(edge, -k)
        if not edge.any():
            return fine, []
        dth = 2 * math.pi / n
        idx = np.flatnonzero(edge)
        runs = np.split(idx, np.flatnonzero(np.diff(idx) > 1) + 1)
        return fine, [(run[0] * dth, (run[-1] + 1) * dth) for run in runs]

    all_runs = [edge_runs(i) for i in range(len(rows))]

    def thetas(i):
        # плотная сетка — на кромках этого кольца и соседних: переход «редко ↔ плотно» попадает только
        # на участки, где поверхность гладкая на обоих кольцах, и не даёт заусенцев у рельефа
        spans, fine = [], None
        for j in range(max(0, i - NEIGHBOURS), min(len(rows), i + NEIGHBOURS + 1)):
            if all_runs[j] is not None:
                fine = all_runs[j][0]
                spans += all_runs[j][1]
        if not spans:
            return base
        spans.sort()
        merged = [list(spans[0])]
        for a0, a1 in spans[1:]:
            if a0 <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], a1)
            else:
                merged.append([a0, a1])
        # плотные точки берутся из общей угловой решётки (кратной редкой), чтобы у соседних колец они
        # стояли друг над другом и кромки рельефа получались ровными, без «лесенки»
        step = 2 * math.pi / (len(base) * max(1, math.ceil(2 * math.pi * R[i] / (fine * len(base)))))
        keep = np.ones(base.shape, bool)
        extra = []
        for a0, a1 in merged:
            keep &= (base < a0) | (base > a1)
            extra.append(np.arange(math.floor(a0 / step), math.ceil(a1 / step) + 1) * step)
        th = np.unique(np.round(np.r_[0.0, base[keep], *extra], 12))
        return th[th < 2 * math.pi - 1e-9]

    verts, ring_idx, ring_th = [], [], []
    vcount = 0
    for i in range(len(rows)):
        if i in (0, len(rows) - 1):
            th = np.array([0.0])
            z = Z[i] - (CROSS_DEPTH if i == 0 else 0.0)              # центр крестика тоже углублён
            verts.append(np.array([[0.0, 0.0, z]]))
        else:
            th = thetas(i)
            res = relief(i, th)
            depth = res[0] * res[1] if res is not None else np.zeros(th.shape)
            rr = R[i] - depth * N[i, 0]
            zz = Z[i] - depth * N[i, 1]
            verts.append(np.c_[rr * np.cos(th), rr * np.sin(th), zz])
        ring_idx.append(vcount + np.arange(len(th)))
        ring_th.append(th)
        vcount += len(th)

    faces = []
    for k in range(len(rows) - 1):
        A, a = ring_idx[k].tolist(), ring_th[k].tolist() + [2 * math.pi]
        B, b = ring_idx[k + 1].tolist(), ring_th[k + 1].tolist() + [2 * math.pi]
        n, m = len(A), len(B)
        i = j = 0
        while i < n or j < m:
            if n > 1 and i < n and (j >= m or a[i + 1] <= b[j + 1]):
                faces.append((A[i], A[(i + 1) % n], B[j % m]))
                i += 1
            elif m > 1 and j < m:
                faces.append((A[i % n], B[(j + 1) % m], B[j]))
                j += 1
            else:
                break
    V = np.vstack(verts)
    F = np.array(faces, dtype=np.int64)
    # наружу смотрящие нормали: знаковый объём должен быть > 0
    vol = np.einsum("ij,ij->i", V[F[:, 0]], np.cross(V[F[:, 1]], V[F[:, 2]])).sum() / 6
    if vol < 0:
        F = F[:, ::-1]
    info = {"rows": len(rows), "volume_cm3": abs(vol) / 1000,
            "logo_z": (float(np.interp(s_logo_base - logo_off, s_dense, prof[:, 1])),
                       float(np.interp(s_logo_base + logo_h + logo_off, s_dense, prof[:, 1]))),
            "logo_width": logo_w + 2 * logo_off, "logo_off": logo_off,
            "orn_z": (ORN_Z_LINE, float(np.interp(s_line - horn_top - orn_hw, s_dense, prof[:, 1]))),
            "orn_width": 2 * horn_w + ORN_STROKE,
            "orn_pitch": pitch * float(np.interp(s_line - horn_top / 2, s_dense, prof[:, 0])),
            "height": float(prof[:, 1].max()), "prof": prof, "marks": marks, "s": s_dense}
    im = (s_dense >= marks["inner"][0]) & (s_dense <= marks["inner"][1])
    zi, ri = prof[im][:, 1], prof[im][:, 0]
    z_fill = info["logo_z"][0] - 3.0
    k = zi <= z_fill
    info["fill_z"] = z_fill
    info["fill_ml"] = float(np.sum(math.pi * ((ri[k][1:] + ri[k][:-1]) / 2) ** 2 * np.diff(zi[k]))) / 1000
    return V, F, info


def wall_report(info):
    prof, s, m = info["prof"], info["s"], info["marks"]
    inner = prof[(s >= m["floor"][0]) & (s <= m["inner"][1])]
    outer = prof[(s >= m["outer"][0]) & (s <= m["bottom"][1])]
    out = []
    for z in (FLOOR_Z, 15, 25, 35, 45, Z_WALL_TOP - 1):
        k = np.argmin(np.abs(inner[:, 1] - z))
        p = inner[k]
        d = np.min(np.linalg.norm(outer - p, axis=1))
        out.append((z, d))
    return out


# ─────────────────────────── Blender ───────────────────────────
def blender_scene(V, F, out: Path, render: bool, only=()):
    import bpy
    from mathutils import Vector

    bpy.ops.wm.read_factory_settings(use_empty=True)
    sc = bpy.context.scene
    sc.unit_settings.system = "METRIC"
    sc.unit_settings.scale_length = 0.001
    sc.unit_settings.length_unit = "MILLIMETERS"

    me = bpy.data.meshes.new("REVER_piala")
    me.vertices.add(len(V))
    me.vertices.foreach_set("co", V.astype(np.float32).ravel())
    me.loops.add(F.size)
    me.loops.foreach_set("vertex_index", F.astype(np.int32).ravel())
    me.polygons.add(len(F))
    me.polygons.foreach_set("loop_start", np.arange(0, F.size, 3, dtype=np.int32))
    me.update(calc_edges=True)
    me.validate()
    ob = bpy.data.objects.new("REVER_piala", me)
    sc.collection.objects.link(ob)
    bpy.context.view_layer.objects.active = ob
    ob.select_set(True)
    bpy.ops.object.shade_smooth()   # острых рёбер в модели нет: всё скруглено

    bpy.ops.wm.stl_export(filepath=str(out / "REVER_piala.stl"), export_selected_objects=True,
                          global_scale=1.0, apply_modifiers=True)

    # материал «гипс»: тёплый белый, матовый, лёгкое подповерхностное рассеяние
    mat = bpy.data.materials.new("Гипс")
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (0.90, 0.88, 0.85, 1)
    bsdf.inputs["Roughness"].default_value = 0.9
    bsdf.inputs["Subsurface Weight"].default_value = 0.08
    bsdf.inputs["Subsurface Radius"].default_value = (1.0, 0.9, 0.8)
    bsdf.inputs["Subsurface Scale"].default_value = 0.6
    ob.data.materials.append(mat)

    # подиум и фон
    bpy.ops.mesh.primitive_plane_add(size=4000, location=(0, 0, -0.01))
    floor = bpy.context.active_object
    floor.name = "Подиум"
    fm = bpy.data.materials.new("Подиум")
    fm.use_nodes = True
    fb = fm.node_tree.nodes["Principled BSDF"]
    fb.inputs["Base Color"].default_value = (0.50, 0.44, 0.38, 1)
    fb.inputs["Roughness"].default_value = 0.85
    floor.data.materials.append(fm)

    world = bpy.data.worlds.new("World")
    sc.world = world
    world.use_nodes = True
    world.node_tree.nodes["Background"].inputs["Color"].default_value = (0.78, 0.74, 0.69, 1)
    world.node_tree.nodes["Background"].inputs["Strength"].default_value = 0.55

    # скользящий мягкий свет слева-спереди: на белом гипсе рельеф читается только тенью
    sun = bpy.data.lights.new("Солнце", "SUN")
    sun.energy, sun.angle, sun.color = 3.2, math.radians(18), (1.0, 0.96, 0.9)
    so = bpy.data.objects.new("Солнце", sun)
    so.rotation_euler = Vector((0.55, 0.62, -0.56)).to_track_quat("-Z", "Y").to_euler()
    sc.collection.objects.link(so)

    sc.render.engine = "CYCLES"
    sc.cycles.device = "CPU"
    sc.cycles.samples = 64
    sc.cycles.use_denoising = True
    sc.render.resolution_x, sc.render.resolution_y = 1400, 1050
    sc.view_settings.view_transform = "AgX"
    sc.view_settings.look = "AgX - Medium High Contrast"

    views = {
        "3-4": ((0, -215, 175), (0, 4, 20), 50),
        "top": ((0, -6, 290), (0, 0, 8), 50),
        "side": ((0, -330, 30), (0, 0, 26), 50),
        "logo": ((0, -55, 115), (0, 40, 38), 60),
        "ornament": ((-40, -150, 52), (0, -45, 31), 85),
    }
    cams = {}
    for name, (loc, tgt, lens) in views.items():
        cd = bpy.data.cameras.new(name)
        cd.lens = lens
        cd.clip_start, cd.clip_end = 1, 5000
        co = bpy.data.objects.new("Камера " + name, cd)
        co.location = loc
        co.rotation_euler = (Vector(tgt) - Vector(loc)).to_track_quat("-Z", "Y").to_euler()
        sc.collection.objects.link(co)
        cams[name] = co
    sc.camera = cams["3-4"]
    bpy.ops.wm.save_as_mainfile(filepath=str((out / "REVER_piala.blend").resolve()))

    if render:
        for name, co in cams.items():
            if only and name not in only:
                continue
            sc.camera = co
            sc.render.filepath = str((out / f"render_{name}.png").resolve())
            bpy.ops.render.render(write_still=True)
        sc.camera = cams["3-4"]


def main():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    render = "--no-render" not in argv
    only = next((a.split("=", 1)[1].split(",") for a in argv if a.startswith("--views=")), ())
    argv = [a for a in argv if not a.startswith("--")]
    out = Path(argv[0] if argv else "dist/rever_piala")
    out.mkdir(parents=True, exist_ok=True)
    V, F, info = build_mesh()
    print(f"вершин {len(V):,}, треугольников {len(F):,}, колец {info['rows']}")
    print(f"высота {info['height']:.1f} мм, Ø по верху {D_RIM:.1f} мм, объём {info['volume_cm3']:.1f} см³ "
          f"(гипс ≈ {info['volume_cm3'] * 1.5:.0f} г сухого веса)")
    print(f"логотип: {info['logo_width']:.1f} × {LOGO_CAP} мм, линия {LOGO_STROKE} мм "
          f"(утолщение +{info['logo_off']:.2f} мм на сторону), z {info['logo_z'][0]:.1f}…{info['logo_z'][1]:.1f} мм")
    print(f"орнамент: {ORN_COUNT} мотивов по {info['orn_width']:.1f} мм, шаг {info['orn_pitch']:.1f} мм, "
          f"z {info['orn_z'][0]:.1f}…{info['orn_z'][1]:.1f} мм")
    print(f"воск: заливать не выше z = {info['fill_z']:.1f} мм (на 3 мм ниже логотипа) — это ≈ {info['fill_ml']:.0f} мл")
    for z, d in wall_report(info):
        print(f"  стенка у z={z:4.1f}: {d:.2f} мм")
    try:
        import bpy  # noqa: F401
    except ImportError:
        np.savez(out / "mesh.npz", V=V, F=F)
        print("bpy нет — сохранён только mesh.npz")
        return
    blender_scene(V, F, out, render, only)
    print("готово:", out.resolve())


if __name__ == "__main__":
    main()
