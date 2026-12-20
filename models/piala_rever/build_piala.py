"""Гипсовая пиала-подсвечник REVER: цельная модель по TZ.md (мастер-модель под силиконовую форму).

    python3 models/piala_rever/build_piala.py              # dist/piala_rever_v2/piala_rever_v2.stl (+ .ply для Blender)
    python3 models/piala_rever/build_piala.py --seg 720    # гуще по окружности

Тело — сечение из make_refs.section_polygon(), повёрнутое вокруг Z. Логотип и крестик вырезаются,
два орнамента «қошқар мүйіз» прибавляются. Логотип и орнаменты не проецируются плоско, а «облегают»
стенку: x рисунка → дуга по параллели, y → дуга по меридиану, толщина → по нормали к стенке.
Булевы операции — manifold3d (точные, результат замкнутый). Сцену, материалы и рендеры собирает
blender_scene.py (запускается в Blender).
"""
from __future__ import annotations

import argparse
import math
import re
import sys
from pathlib import Path

import numpy as np
import trimesh
from manifold3d import CrossSection, FillRule, JoinType, Manifold, OpType

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import make_refs as R  # noqa: E402

ROOT = HERE.parent.parent
OUT = ROOT / "dist" / f"piala_rever_{R.VERSION}"

LOGO_DEPTH = R.LOGO_DEPTH      # гравировка логотипа
CROSS_DEPTH = R.CROSS_DEPTH    # гравировка крестика
ORN_H = R.ORN_RELIEF           # высота рельефа орнамента
ORN_ROUND = 0.35               # скругление верхней кромки рельефа («подушка»)
ORN_SINK = 0.30                # насколько основание рельефа уходит в стенку


# ---------------------------------------------------------------- логотип из SVG
def _svg_path_contours(d: str, steps: int = 24) -> list[np.ndarray]:
    """Контуры SVG-пути (команды M L H V C Z, абсолютные и относительные); кривые Безье — ломаными."""
    toks = re.findall(r"[MmLlHhVvCcZz]|-?\d*\.?\d+(?:[eE][-+]?\d+)?", d)
    out, cur, pos, start, cmd, i = [], [], np.zeros(2), np.zeros(2), None, 0
    num = lambda: float(toks[i])
    while i < len(toks):
        t = toks[i]
        if re.fullmatch(r"[A-Za-z]", t):
            cmd = t
            i += 1
            if cmd in "Zz":
                if cur:
                    out.append(np.array(cur))
                cur, pos = [], start.copy()
            continue
        rel = cmd.islower()
        c = cmd.upper()
        if c == "M":
            p = np.array([float(toks[i]), float(toks[i + 1])]); i += 2
            pos = pos + p if rel else p
            if cur:
                out.append(np.array(cur))
            cur, start = [pos.copy()], pos.copy()
            cmd = "l" if rel else "L"                      # дальнейшие пары — lineto
        elif c == "L":
            p = np.array([float(toks[i]), float(toks[i + 1])]); i += 2
            pos = pos + p if rel else p
            cur.append(pos.copy())
        elif c in "HV":
            v = num(); i += 1
            k = 0 if c == "H" else 1
            pos = pos.copy()
            pos[k] = pos[k] + v if rel else v
            cur.append(pos.copy())
        elif c == "C":
            pts = np.array([float(x) for x in toks[i:i + 6]]).reshape(3, 2); i += 6
            if rel:
                pts = pts + pos
            p0 = pos.copy()
            for s in np.linspace(0, 1, steps + 1)[1:]:
                cur.append((1 - s) ** 3 * p0 + 3 * (1 - s) ** 2 * s * pts[0] + 3 * (1 - s) * s * s * pts[1] + s ** 3 * pts[2])
            pos = pts[2]
        else:
            raise ValueError(f"команда {cmd} в SVG не поддерживается")
    if cur:
        out.append(np.array(cur))
    return out


def logo_shape(width: float = R.LOGO_W, stroke: float = R.LOGO_STROKE) -> CrossSection:
    """Логотип REVER: x по центру, низ y=0, ширина width мм, линии утолщены контуром до stroke мм
    (пропорции и положение букв сохраняются, углы остаются острыми). Ось y вверх."""
    svg = (HERE / "logo_rever.svg").read_text(encoding="utf-8")
    parts = []
    for d in re.findall(r'<path[^>]*\sd="([^"]+)"', svg):
        parts.append(CrossSection(_svg_path_contours(d), FillRule.EvenOdd))
    for pts in re.findall(r'<polygon[^>]*\spoints="([^"]+)"', svg):
        xy = np.array([float(v) for v in re.split(r"[\s,]+", pts.strip())]).reshape(-1, 2)
        parts.append(CrossSection([xy], FillRule.EvenOdd))
    cs = CrossSection.batch_boolean(parts, OpType.Add).scale((1, -1))        # в SVG ось y вниз
    x0, y0, x1, y1 = cs.bounds()
    k = (width - stroke) / (x1 - x0 - 151.89)                                 # 151,89 — штрих в файле
    cs = cs.translate((-(x0 + x1) / 2, -y0)).scale((k, k))
    grow = (stroke - 151.89 * k) / 2
    if grow > 0:
        cs = cs.offset(grow, JoinType.Miter, miter_limit=2.0)
    x0, y0, x1, y1 = cs.bounds()
    return cs.translate((-(x0 + x1) / 2, -y0))


# ---------------------------------------------------------------- стенка как поверхность для «облегания»
class Meridian:
    """Кривая профиля (r, z) снизу вверх с длиной дуги s и нормалью."""

    def __init__(self, pts: np.ndarray, normal_sign: float):
        pts = pts[np.argsort(pts[:, 1])]
        self.r, self.z = pts[:, 0], pts[:, 1]
        self.s = np.concatenate([[0], np.cumsum(np.hypot(np.diff(self.r), np.diff(self.z)))])
        dr, dz = np.gradient(self.r, self.s), np.gradient(self.z, self.s)
        n = np.hypot(dr, dz)
        # normal_sign=+1: наружу (от оси), −1: в полость чаши
        self.nr, self.nz = normal_sign * dz / n, -normal_sign * dr / n

    def s_at_z(self, z: float) -> float:
        return float(np.interp(z, self.z, self.s))

    def at(self, s):
        return (np.interp(s, self.s, self.r), np.interp(s, self.s, self.z),
                np.interp(s, self.s, self.nr), np.interp(s, self.s, self.nz))


def wrap(m: Manifold, mer: Meridian, s0: float, w0: float, side: float, xsign: float) -> Manifold:
    """Плоская деталь (x, y, w) → на стенку: y — дуга по меридиану от s0, x — дуга по параллели,
    w (+ сдвиг w0) — по нормали меридиана. side: ±1 — рисунок на +Y или −Y; xsign: куда идёт +x рисунка
    по оси X (так, чтобы рисунок читался, если смотреть на него)."""
    def f(v):
        x, y, w = v[:, 0], v[:, 1], v[:, 2] + w0
        r, z, nr, nz = mer.at(s0 + y)
        rr, zz = r + w * nr, z + w * nz
        phi = x / r
        return np.stack([xsign * rr * np.sin(phi), side * rr * np.cos(phi), zz], 1)
    return m.warp_batch(f)


def pillow(cs: CrossSection, h: float, rf: float, sink: float) -> Manifold:
    """Рельеф-«подушка»: контур рисунка сохраняется, верхняя кромка гладко скруглена радиусом rf
    (сумма Минковского вдавленного на rf контура и шара rf). Основание уходит в стенку на sink."""
    core = cs.offset(-rf, JoinType.Round, circular_segments=32).simplify(0.002)
    slab = Manifold.extrude(core, h - 2 * rf + sink).translate((0, 0, -sink + rf))
    return slab.minkowski_sum(Manifold.sphere(rf, 20))


# ---------------------------------------------------------------- сборка
def build(seg: int = 512, refine: float = 0.5, ornament: str | None = None) -> tuple[Manifold, dict]:
    sec = R.section_polygon()
    body = Manifold.revolve(CrossSection([sec], FillRule.NonZero), circular_segments=seg)

    ri = R.inner_profile()[:-1]
    inner = Meridian(ri[ri[:, 1] >= R.FILLET_Z], -1.0)
    outer = Meridian(R.outer_profile(), +1.0)

    # логотип: гравировка в внутреннюю стенку на +Y, верх на z = LOGO_TOP
    logo = logo_shape()
    lh = logo.bounds()[3]
    cutter = Manifold.extrude(logo, LOGO_DEPTH + 1.0).refine_to_length(refine)
    s_top = inner.s_at_z(R.LOGO_TOP)
    # нормаль inner смотрит в полость: w<0 — в тело стенки
    logo_cut = wrap(cutter, inner, s_top - lh, -LOGO_DEPTH, +1.0, +1.0)   # читается изнутри, со стороны −Y

    # орнаменты: −Y (к зрителю) и +Y (напротив), центр на z = ORN_ZC
    orn = R.ornament(ornament)
    x0, y0, x1, y1 = orn.bounds()
    k = 1.0
    relief = pillow(orn, ORN_H, ORN_ROUND, ORN_SINK).refine_to_length(refine)
    s_c = outer.s_at_z(R.ORN_ZC)
    orn_front = wrap(relief, outer, s_c, 0.0, -1.0, +1.0)
    orn_back = orn_front.rotate((0.0, 0.0, 180.0))           # второй — тот же, повёрнутый на 180° вокруг Z (точно)

    # крестик: гравировка на плоском дне, лучи по X и Y
    cross = Manifold.extrude(R.center_cross(), CROSS_DEPTH + 1.0).translate((0, 0, R.FLOOR_Z - CROSS_DEPTH))

    piala = Manifold.batch_boolean([body, orn_front, orn_back], OpType.Add)
    piala = Manifold.batch_boolean([piala, logo_cut, cross], OpType.Subtract)
    piala = piala.simplify(0.003)       # убрать «щепки» от булевых операций (≤ 3 мкм, на форму не влияет)
    info = {"logo_h": lh, "logo_w": logo.bounds()[2] - logo.bounds()[0], "orn_scale": k, "orn_size": ((x1 - x0) * k, (y1 - y0) * k)}
    return piala, info


def to_trimesh(m: Manifold) -> trimesh.Trimesh:
    mesh = m.to_mesh()
    return trimesh.Trimesh(np.asarray(mesh.vert_properties)[:, :3], np.asarray(mesh.tri_verts), process=False)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seg", type=int, default=512, help="сегментов по окружности")
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("--ornament", default=R.ORNAMENT, choices=sorted(R.ORNAMENTS), help="вариант орнамента")
    a = ap.parse_args()
    piala, info = build(a.seg, ornament=a.ornament)
    tm = to_trimesh(piala)
    a.out.mkdir(parents=True, exist_ok=True)
    stl = a.out / f"piala_rever_{R.VERSION}.stl"
    tm.export(stl)
    tm.export(a.out / f"piala_rever_{R.VERSION}.ply")                     # с общими вершинами — для Blender
    lo, hi = tm.bounds
    report = [
        f"Пиала REVER {R.VERSION} — проверка модели",
        f"Габарит X × Y × Z: {hi[0] - lo[0]:.2f} × {hi[1] - lo[1]:.2f} × {hi[2] - lo[2]:.2f} мм (низ z = {lo[2]:.2f})",
        f"Замкнутая (watertight): {tm.is_watertight}; ориентация согласована: {tm.is_winding_consistent}",
        f"Тел: {len(piala.decompose())}; род (genus): {piala.genus()}; ошибки manifold3d: {'нет' if str(piala.status()).endswith('NoError') else piala.status()}",
        f"Объём гипса: {piala.volume() / 1000:.1f} см³ (≈ {piala.volume() / 1000 * 1.2:.0f}–{piala.volume() / 1000 * 1.6:.0f} г)",
        f"Треугольников: {len(tm.faces)}; вершин: {len(tm.vertices)}; сегментов по окружности: {a.seg}",
        f"Логотип: {info['logo_w']:.2f} × {info['logo_h']:.2f} мм, линия {R.LOGO_STROKE} мм, гравировка {LOGO_DEPTH} мм, верх на z = {R.LOGO_TOP:g}",
        f"Орнамент ×2 ({R.ORNAMENTS[a.ornament][0]}): {info['orn_size'][0]:.2f} × {info['orn_size'][1]:.2f} мм, рельеф +{ORN_H} мм, центр z = {R.ORN_ZC:g}",
        f"Крестик: 28 × 28 мм, гравировка {CROSS_DEPTH} мм на z = {R.FLOOR_Z:g}",
        f"Воск до z = {R.WAX_MAX:g}: ≈ {R.wax_volume():.0f} см³",
    ]
    (a.out / "check.txt").write_text("\n".join(report) + "\n", encoding="utf-8")
    print("\n".join(report))
    print(f"→ {stl}")


if __name__ == "__main__":
    main()
