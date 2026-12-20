"""Референсы к ТЗ «Гипсовая пиала-подсвечник REVER»: орнамент, крестик, чертёж профиля (SVG, мм 1:1).

    python3 models/piala_rever/make_refs.py        # пишет SVG рядом со скриптом

ornament_koshkar_muyiz.svg — выбранный мотив «қошқар мүйіз» (бараний рог) в размер изделия, 1:1.
cross_center.svg           — крестик разметки центра под фитиль (гравировка на дне).
profile.svg                — разрез по оси Y и вид сверху с размерами.
Размеры пиалы — в константах ниже; они же записаны в TZ.md.
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np
try:
    from manifold3d import CrossSection, FillRule
except ImportError:      # Python внутри Blender: доступен только профиль (section_polygon, inner_profile)
    CrossSection = FillRule = None

OUT = Path(__file__).resolve().parent

# ---------------------------------------------------------------- размеры пиалы, мм (r — радиус, z — высота)
FOOT_R, FOOT_H = 24.0, 4.0                  # ножка Ø48 × 4
BODY = [(24.0, 4.0), (37.0, 8.5), (48.3, 26.0), (49.0, 50.0)]   # внешний профиль, кубическая Безье
RIM_R, RIM_T, H = 49.0, 4.0, 52.0           # кромка Ø98, толщина 4, полное скругление R2, верх z=52
WALL = 5.0                                  # стенка, к кромке плавно 4
FLOOR_Z, FLOOR_FLAT_R = 10.0, 20.0          # дно внутри на z=10, плоская зона Ø40
LOGO_W, LOGO_TOP = 31.0, 49.0               # логотип 31 мм по дуге (с утолщением), верх на z=49
LOGO_STROKE = 0.85                          # толщина линий логотипа на изделии (в файле 151,89 ед.)
# рисунок в logo_rever.svg: x 30,7…10970,9; y 453,6…3580,7; линии утолщаются контуром на (STROKE − штрих)/2
LOGO_K = (LOGO_W - LOGO_STROKE) / (10940.2 - 151.89)        # мм на единицу SVG
LOGO_H = 3127.05 * LOGO_K + (LOGO_STROKE - 151.89 * LOGO_K)
WAX_MAX = 34.0                              # максимальный уровень воска
ORN_W, ORN_ZC = 26.0, 28.0                  # орнамент 26 мм по ширине, центр на z=28


# ---------------------------------------------------------------- 2D-примитивы
def bez(p0, p1, p2, p3, n=40):
    t = np.linspace(0, 1, n)[:, None]
    p0, p1, p2, p3 = map(np.asarray, (p0, p1, p2, p3))
    return (1 - t) ** 3 * p0 + 3 * (1 - t) ** 2 * t * p1 + 3 * (1 - t) * t * t * p2 + t ** 3 * p3


def spiral(c, r0, r1, a0, turns, n=90):
    t = np.linspace(0, 1, n)
    a = math.radians(a0) + 2 * math.pi * turns * t
    r = r0 + (r1 - r0) * t
    return np.stack([c[0] + r * np.cos(a), c[1] + r * np.sin(a)], 1)


def poly(pts) -> CrossSection:
    pts = np.asarray(pts, float)
    cs = CrossSection([pts], FillRule.NonZero)
    return cs if cs.area() > 0 else CrossSection([pts[::-1]], FillRule.NonZero)


def disc(c, r, n=48) -> CrossSection:
    a = np.linspace(0, 2 * math.pi, n, endpoint=False)
    return poly(np.stack([c[0] + r * np.cos(a), c[1] + r * np.sin(a)], 1))


def stroke(pts, w0, w1) -> CrossSection:
    """Штрих переменной толщины w0 → w1 по осевой линии, концы круглые."""
    pts = np.asarray(pts, float)
    d = np.gradient(pts, axis=0)
    d /= np.linalg.norm(d, axis=1)[:, None]
    nrm = np.stack([-d[:, 1], d[:, 0]], 1)
    s = np.concatenate([[0], np.cumsum(np.linalg.norm(np.diff(pts, axis=0), axis=1))])
    w = (w0 + (w1 - w0) * (s / s[-1]) ** 0.8)[:, None] / 2
    cs = poly(np.vstack([pts + nrm * w, (pts - nrm * w)[::-1]]))
    return cs + disc(pts[0], w[0, 0]) + disc(pts[-1], w[-1, 0])


# ---------------------------------------------------------------- орнамент и крестик
def koshkar_muyiz(lw=1.15) -> CrossSection:
    """«Қошқар мүйіз»: стебель, два больших рога, закрученных наружу и вниз, два малых завитка у основания,
    ромб-почка между рогами. Низ y≈0, ширина ≈ 23,4, высота ≈ 13,5 (масштабируется к ORN_W)."""
    r0, top = 4.4, (7.6, 13.0)
    horn = np.vstack([bez((0.0, 6.2), (0.9, 9.6), (3.6, 13.05), top),
                      spiral((top[0], top[1] - r0), r0, 0.75, 90, -1.22)[1:]])
    f0, fr = (2.7, 0.35), 1.35
    foot = np.vstack([bez((0.0, 2.6), (0.25, 1.0), (1.4, 0.3), f0)[:-1],
                      spiral((f0[0], f0[1] + fr), fr, 0.55, -90, 0.72, 60)])
    half = stroke(horn, lw, lw * 0.5) + stroke(foot, lw * 0.8, lw * 0.45)
    cs = half + half.scale((-1, 1)) + stroke([(0.0, 0.95), (0.0, 6.6)], lw, lw)
    return cs + poly([(0, 9.55), (0.8, 10.95), (0, 12.35), (-0.8, 10.95)])


# ---------------------------------------------------------------- варианты орнамента (на выбор)
def logspiral(c, r0, r1, a0, turns, n=200):
    t = np.linspace(0, 1, n)
    a = math.radians(a0) + 2 * math.pi * turns * t
    r = r0 * (r1 / r0) ** t
    return np.stack([c[0] + r * np.cos(a), c[1] + r * np.sin(a)], 1)

def lead_spiral(p_start, t_start, c, r0, r1, a0, turns, k1=0.35, k2=0.35, nb=60):
    """Подводка Безье из p_start (касательная t_start) в начало логарифмической спирали с совпадением касательной."""
    sp = logspiral(c, r0, r1, a0, turns)
    P, T = sp[0], sp[1] - sp[0]
    T = T / np.linalg.norm(T)
    L = np.linalg.norm(P - np.asarray(p_start))
    t0 = np.asarray(t_start, float) / np.linalg.norm(t_start)
    b = bez(p_start, np.asarray(p_start) + t0 * L * k1, P - T * L * k2, P, nb)
    return np.vstack([b, sp[1:]])

def smooth(y, k=9):
    if len(y) < k: return y
    ker = np.ones(k) / k
    pad = np.concatenate([np.full(k // 2, y[0]), y, np.full(k // 2, y[-1])])
    return np.convolve(pad, ker, 'valid')

def taper(pts, prof, cap0=True, cap1=True):
    """Штрих переменной толщины: prof — [(u, ширина)], u — доля длины 0..1."""
    pts = np.asarray(pts, float)
    d = np.gradient(pts, axis=0); d /= np.linalg.norm(d, axis=1)[:, None]
    nrm = np.stack([-d[:, 1], d[:, 0]], 1)
    s = np.concatenate([[0], np.cumsum(np.linalg.norm(np.diff(pts, axis=0), axis=1))]); u = s / s[-1]
    pu, pw = zip(*prof)
    w = smooth(np.interp(u, pu, pw), 15)[:, None] / 2
    cs = poly(np.vstack([pts + nrm * w, (pts - nrm * w)[::-1]]))
    if cap0: cs = cs + disc(pts[0], w[0, 0], 32)
    if cap1: cs = cs + disc(pts[-1], w[-1, 0], 32)
    return cs

def leaf(y0, y1, wmax, at=0.4, n=60):
    """Заострённый лист/почка по оси x=0 от y0 до y1."""
    t = np.linspace(0, 1, n)
    w = wmax / 2 * np.sin(math.pi * t) ** 0.9 * (1 + 0.35 * np.cos(math.pi * (t - at)))
    w = w / w.max() * wmax / 2
    y = y0 + (y1 - y0) * t
    return poly(np.vstack([np.stack([w, y], 1), np.stack([-w, y], 1)[::-1]]))

def mirror(cs): return cs + cs.scale((-1, 1))

def ornament_a() -> CrossSection:
    """Классика с растяжкой штриха: стебель, рога-полумесяцы (толще в дуге, к спирали тоньше), малые завитки, почка."""
    top = (0.0, 5.4)
    horn = lead_spiral(top, (0.5, 1.0), (9.0, 8.6), 4.6, 1.05, 100, -1.16, k1=0.45, k2=0.42)
    h = taper(horn, [(0, 1.05), (0.14, 1.45), (0.33, 1.9), (0.55, 1.5), (0.8, 0.95), (1, 0.6)], cap0=False)
    foot = lead_spiral((0.0, 1.9), (0.8, -1.0), (3.0, 0.75), 1.25, 0.66, -110, 0.72, k1=0.4, k2=0.45)
    f = taper(foot, [(0, 1.0), (0.4, 0.95), (1, 0.58)], cap0=False)
    stem = taper(np.array([(0, 0.4), (0, 5.6)]), [(0, 1.15), (1, 1.15)], cap1=False)
    cs = mirror(h + f) + stem + leaf(8.6, 12.6, 1.1, at=0.4) + leaf(-1.6, 0.6, 0.95, at=0.8)
    return cs

def ornament_b() -> CrossSection:
    """Аппликация (как на текемете): лента постоянной ширины, концы рогов острые «крючком», ромб и стрелка."""
    W = 1.2
    top = (0.0, 5.2)
    horn = lead_spiral(top, (0.45, 1.0), (8.6, 8.3), 4.3, 1.25, 98, -1.08, k1=0.5, k2=0.45)
    h = taper(horn, [(0, W), (0.86, W), (1, 0.5)], cap0=False, cap1=False)
    foot = lead_spiral((0.0, 1.8), (0.9, -1.0), (3.0, 0.8), 1.3, 0.7, -110, 0.74)
    f = taper(foot, [(0, 1.0), (0.8, 1.0), (1, 0.5)], cap0=False, cap1=False)
    stem = taper(np.array([(0, 0.2), (0, 5.4)]), [(0, W), (1, W)], cap0=False, cap1=False)
    cs = mirror(h + f) + stem
    cs = cs + poly([(0, 8.5), (1.15, 10.3), (0, 12.1), (-1.15, 10.3)]) - poly([(0, 9.45), (0.5, 10.3), (0, 11.15), (-0.5, 10.3)])
    cs = cs + poly([(0, -1.4), (0.6, 0.25), (-0.6, 0.25)])
    return cs

def ornament_c() -> CrossSection:
    """Қос мүйіз: две пары рогов из центрального ромба — верхние завиваются вниз, нижние вверх. Спокойно и уравновешенно."""
    horn = lead_spiral((0.0, 1.45), (0.55, 1.0), (8.9, 3.15), 3.05, 0.8, 100, -1.12, k1=0.5, k2=0.45)
    h = taper(horn, [(0, 1.15), (0.3, 1.55), (0.6, 1.15), (1, 0.6)], cap0=False)
    q = h + h.scale((1, -1))
    cs = mirror(q)
    cs = cs + poly([(0, -1.9), (1.25, 0), (0, 1.9), (-1.25, 0)]) - poly([(0, -0.98), (0.64, 0), (0, 0.98), (-0.64, 0)])
    cs = cs + mirror(poly([(3.0, 0), (4.3, 0.7), (5.6, 0), (4.3, -0.7)]))
    return cs

ORNAMENTS = {
    "v1": ("Первый вариант: тонкий штрих, ромб", koshkar_muyiz),
    "a": ("A — классика, штрих с растяжкой", ornament_a),
    "b": ("B — аппликация, как на текемете", ornament_b),
    "c": ("C — қос мүйіз, две пары рогов", ornament_c),
}
ORNAMENT = "a"           # выбранный вариант (A — классика, штрих с растяжкой)


def ornament(key: str = None) -> CrossSection:
    """Выбранный орнамент, отцентрованный, шириной ORN_W мм."""
    cs = ORNAMENTS[key or ORNAMENT][1]()
    x0, y0, x1, y1 = cs.bounds()
    k = ORN_W / (x1 - x0)
    return cs.translate((-(x0 + x1) / 2, -(y0 + y1) / 2)).scale((k, k))


def center_cross(arm=14.0, w=1.0) -> CrossSection:
    """Четыре луча-ланцета (острие на 14 мм от центра) и кольцо Ø2,6 (линия 0,5) в центре."""
    r_in, r_mw = 2.2, 4.0
    rs = np.concatenate([np.linspace(r_in, r_mw, 12), np.linspace(r_mw, arm, 40)[1:]])
    ws = np.where(rs <= r_mw, np.sin((rs - r_in) / (r_mw - r_in) * math.pi / 2),
                  np.cos((rs - r_mw) / (arm - r_mw) * math.pi / 2) ** 0.9) * w / 2
    ray = poly(np.vstack([np.stack([rs, ws], 1), np.stack([rs, -ws], 1)[::-1]]))
    cs = ray + ray.rotate(90) + ray.rotate(180) + ray.rotate(270)
    return cs + (disc((0, 0), 1.3, 64) - disc((0, 0), 0.8, 64))


def write_shape_svg(cs: CrossSection, path: Path, note: str, pad=1.0):
    x0, y0, x1, y1 = cs.bounds()
    W, Hh = x1 - x0 + 2 * pad, y1 - y0 + 2 * pad
    d = " ".join("M" + " L".join(f"{x - x0 + pad:.3f},{y1 - y + pad:.3f}" for x, y in ring) + " Z"
                 for ring in cs.to_polygons())
    path.write_text(
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W:.2f}mm" height="{Hh:.2f}mm" viewBox="0 0 {W:.3f} {Hh:.3f}">\n'
        f'  <!-- {note}. Масштаб 1:1, мм; фигура {x1 - x0:.2f} × {y1 - y0:.2f} -->\n'
        f'  <path fill="#000" fill-rule="nonzero" d="{d}"/>\n</svg>\n', encoding="utf-8")
    return x1 - x0, y1 - y0


# ---------------------------------------------------------------- профиль (сечение одной стенки, r ≥ 0)
PROFILE_N = 400            # точек на внешней кривой: шаг ≈ 0,15 мм, огранка профиля не видна


def outer_profile(n=PROFILE_N) -> np.ndarray:
    return bez(*BODY, n=n)


def wall_at(z):
    """Толщина стенки: 5 мм до z=36, к кромке плавно (smoothstep, без излома) до 4 мм на z=50."""
    t = np.clip((np.asarray(z, float) - 36.0) / (50.0 - 36.0), 0.0, 1.0)
    return WALL - (WALL - RIM_T) * t * t * (3 - 2 * t)


def inner_profile() -> np.ndarray:
    """Внутренняя поверхность сверху вниз: от кромки до плоского дна (включая скругление R≈6 и дно до оси)."""
    outer = outer_profile()
    d = np.gradient(outer, axis=0)
    d /= np.linalg.norm(d, axis=1)[:, None]
    nrm = np.stack([-d[:, 1], d[:, 0]], 1)                      # внутрь чаши
    inner = outer + nrm * wall_at(outer[:, 1])[:, None]
    inner = inner[inner[:, 1] >= 14.0][::-1]                    # ниже z=14 — скругление в плоское дно
    p = inner[-1]
    tan = (inner[-1] - inner[-2]) / np.linalg.norm(inner[-1] - inner[-2])   # касательная стенки: без излома
    fillet = bez(p, p + tan * 3.6, (FLOOR_FLAT_R + 3.0, FLOOR_Z), (FLOOR_FLAT_R, FLOOR_Z), 40)
    return np.vstack([inner, fillet[1:], [(0, FLOOR_Z)]])


def section_polygon() -> np.ndarray:
    """Замкнутое сечение стенки (r ≥ 0): низ ножки → ножка → скругление R1 → корпус → кромка R2 → внутри → дно."""
    a = np.linspace(0, math.pi, 48)
    rim = np.stack([RIM_R - 2 + 2 * np.cos(a), 50 + 2 * np.sin(a)], 1)
    outer = outer_profile()
    # скругление R≈1 во внутреннем углу ножка/корпус: от вертикали ножки к касательной корпуса
    k = int(np.searchsorted(np.cumsum(np.linalg.norm(np.diff(outer, axis=0), axis=1)), 1.0)) + 1
    corner = bez((FOOT_R, FOOT_H - 1.0), (FOOT_R, FOOT_H - 0.45), outer[0] + (outer[k] - outer[0]) * 0.45, outer[k], 12)
    return np.vstack([[(0, 0), (FOOT_R, 0)], corner[:-1], outer[k:], rim[1:-1], inner_profile()])


def inner_r(z: float) -> float:
    pts = inner_profile()[:-1]
    pts = pts[np.argsort(pts[:, 1])]
    return float(np.interp(z, pts[:, 1], pts[:, 0]))


def wax_volume(z_top=WAX_MAX) -> float:
    zs = np.linspace(FLOOR_Z, z_top, 400)
    return float(np.trapezoid([math.pi * inner_r(z) ** 2 for z in zs], zs) / 1000)


# ---------------------------------------------------------------- чертёж
def profile_svg(path: Path):
    S = 5.0                                                     # px на мм
    cx1, base = 370, 380                                        # разрез: ось и стол
    cx2, cy2 = 960, 238                                         # вид сверху: центр
    X = lambda r: cx1 + r * S
    Y = lambda z: base - z * S
    sec = section_polygon()
    pts = lambda arr: " ".join(f"{X(r):.1f},{Y(z):.1f}" for r, z in arr)
    right = pts(sec)
    left = pts(sec * [-1, 1])
    zl0 = LOGO_TOP - LOGO_H
    ri_top, ri_bot = inner_r(LOGO_TOP), inner_r(zl0)
    ro = lambda z: float(np.interp(z, outer_profile(200)[:, 1], outer_profile(200)[:, 0]))
    oh = ornament().bounds()[3] - ornament().bounds()[1]
    oz0, oz1 = ORN_ZC - oh / 2, ORN_ZC + oh / 2
    vol = wax_volume()
    e = []
    a = e.append
    a(f'<svg xmlns="http://www.w3.org/2000/svg" width="1260" height="520" viewBox="0 0 1260 520" '
      f'font-family="Helvetica, Arial, sans-serif" font-size="13">')
    a('<defs><pattern id="h" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">'
      '<line x1="0" y1="0" x2="0" y2="6" stroke="#9a948a" stroke-width="1"/></pattern>'
      '<marker id="ar" viewBox="0 0 10 10" refX="5" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">'
      '<path d="M0,0 L10,5 L0,10 z" fill="#333"/></marker></defs>')
    a('<rect width="1260" height="520" fill="#fbfaf7"/>')
    a('<text x="40" y="34" font-size="17" font-weight="bold">Разрез по оси Y (вид сбоку)</text>')
    a('<text x="40" y="54" fill="#666">слева −Y: сторона к зрителю; справа +Y: логотип внутри. Орнамент снаружи с обеих сторон, друг напротив друга</text>')
    for p in (left, right):
        a(f'<polygon points="{p}" fill="url(#h)" stroke="#222" stroke-width="1.6"/>')
    a(f'<line x1="{cx1}" y1="{Y(-4)}" x2="{cx1}" y2="{Y(58)}" stroke="#888" stroke-dasharray="10 4 2 4"/>')
    a(f'<line x1="{X(-62)}" y1="{base}" x2="{X(62)}" y2="{base}" stroke="#bbb"/>')
    # уровень воска
    rw = inner_r(WAX_MAX)
    a(f'<line x1="{X(-rw)}" y1="{Y(WAX_MAX)}" x2="{X(rw)}" y2="{Y(WAX_MAX)}" stroke="#d08a2c" stroke-width="1.4" stroke-dasharray="6 4"/>')
    a(f'<text x="{X(-30)}" y="{Y(WAX_MAX) + 17}" fill="#b0701a">макс. уровень воска z={WAX_MAX:g} (≈{vol:.0f} см³)</text>')
    # логотип на внутренней стенке +Y
    a(f'<line x1="{X(ri_bot) - 2}" y1="{Y(zl0)}" x2="{X(ri_top) - 2}" y2="{Y(LOGO_TOP)}" stroke="#c0392b" stroke-width="5" stroke-linecap="butt"/>')
    a(f'<text x="{X(10)}" y="{Y(45.5)}" fill="#c0392b" text-anchor="start">логотип REVER {LOGO_W:g}×{LOGO_H:.1f}</text>')
    a(f'<text x="{X(10)}" y="{Y(45.5) + 16}" fill="#c0392b">линия 0,85, гравировка 0,5,</text>')
    a(f'<text x="{X(10)}" y="{Y(45.5) + 32}" fill="#c0392b">верх на z={LOGO_TOP:g}, низ z={zl0:.1f}</text>')
    # два орнамента снаружи: −Y и +Y
    for sg in (-1, 1):
        a(f'<line x1="{X(sg * ro(oz0)) + 3 * sg}" y1="{Y(oz0)}" x2="{X(sg * ro(oz1)) + 3 * sg}" y2="{Y(oz1)}" stroke="#1f6f8b" stroke-width="5"/>')
    a(f'<text x="{X(-ro(ORN_ZC)) - 12}" y="{Y(ORN_ZC) - 4}" fill="#1f6f8b" text-anchor="end">орнамент ×2</text>')
    a(f'<text x="{X(-ro(ORN_ZC)) - 12}" y="{Y(ORN_ZC) + 12}" fill="#1f6f8b" text-anchor="end">{ORN_W:g}×{oh:.1f}, на −Y и +Y,</text>')
    a(f'<text x="{X(-ro(ORN_ZC)) - 12}" y="{Y(ORN_ZC) + 28}" fill="#1f6f8b" text-anchor="end">рельеф +0,6</text>')
    a(f'<text x="{X(-ro(ORN_ZC)) - 12}" y="{Y(ORN_ZC) + 44}" fill="#1f6f8b" text-anchor="end">центр z={ORN_ZC:g}</text>')
    # крестик на дне
    a(f'<line x1="{X(-14)}" y1="{Y(FLOOR_Z) - 1}" x2="{X(14)}" y2="{Y(FLOOR_Z) - 1}" stroke="#6c3483" stroke-width="3"/>')
    a(f'<text x="{cx1}" y="{Y(FLOOR_Z) - 8}" fill="#6c3483" text-anchor="middle">крестик 28×28, гравировка 0,3</text>')
    # размеры
    def dim_h(x1, x2, y, txt, dy=-6):
        a(f'<line x1="{x1}" y1="{y}" x2="{x2}" y2="{y}" stroke="#333" marker-start="url(#ar)" marker-end="url(#ar)"/>')
        a(f'<text x="{(x1 + x2) / 2}" y="{y + dy}" text-anchor="middle">{txt}</text>')

    def dim_v(x, y1, y2, txt, dx=8):
        a(f'<line x1="{x}" y1="{y1}" x2="{x}" y2="{y2}" stroke="#333" marker-start="url(#ar)" marker-end="url(#ar)"/>')
        a(f'<text x="{x + dx}" y="{(y1 + y2) / 2 + 4}">{txt}</text>')

    dim_h(X(-RIM_R), X(RIM_R), Y(H) - 18, f"Ø{2 * RIM_R:g} (габарит, ≤ 100)")
    dim_h(X(-(RIM_R - RIM_T)), X(RIM_R - RIM_T), Y(H) + 14, f"Ø{2 * (RIM_R - RIM_T):g} внутри", dy=14)
    dim_h(X(-FOOT_R), X(FOOT_R), base + 22, f"ножка Ø{2 * FOOT_R:g} × {FOOT_H:g}", dy=16)
    dim_v(X(RIM_R) + 30, Y(H), Y(0), f"H {H:g}")
    dim_v(X(-FOOT_R) - 40, Y(FLOOR_Z), Y(0), f"дно {FLOOR_Z:g}", dx=-58)
    a(f'<text x="{X(RIM_R) + 40}" y="{Y(H) + 4}" fill="#444">кромка 4, R2</text>')
    a(f'<text x="{X(RIM_R) - 8}" y="{Y(18)}" fill="#444" text-anchor="end">стенка 5</text>')
    a(f'<text x="{cx1}" y="{Y(FLOOR_Z) + 22}" fill="#444" text-anchor="middle">плоское дно Ø{2 * FLOOR_FLAT_R:g}</text>')
    # вид сверху
    a(f'<text x="{cx2 - 210}" y="34" font-size="17" font-weight="bold">Вид сверху</text>')
    T = lambda x, y: (cx2 + x * 3.4, cy2 - y * 3.4)
    for r, style in ((RIM_R, 'stroke="#222" stroke-width="1.6"'), (RIM_R - RIM_T, 'stroke="#222"'),
                     (FOOT_R, 'stroke="#999" stroke-dasharray="5 4"'), (FLOOR_FLAT_R, 'stroke="#bbb" stroke-dasharray="2 3"')):
        a(f'<circle cx="{cx2}" cy="{cy2}" r="{r * 3.4}" fill="none" {style}/>')
    cross = center_cross()
    d = " ".join("M" + " L".join("{:.1f},{:.1f}".format(*T(x, y)) for x, y in ring) + " Z" for ring in cross.to_polygons())
    a(f'<path d="{d}" fill="#6c3483"/>')
    half = math.degrees(LOGO_W / ((ri_top + ri_bot) / 2) / 2)
    rr = (ri_top + ri_bot) / 2 - 1.5
    arc = " ".join("{:.1f},{:.1f}".format(*T(rr * math.sin(math.radians(t)), rr * math.cos(math.radians(t))))
                   for t in np.linspace(-half, half, 40))
    a(f'<polyline points="{arc}" fill="none" stroke="#c0392b" stroke-width="5"/>')
    a('<text x="{:.0f}" y="{:.0f}" fill="#c0392b" text-anchor="middle">REVER — дуга {:.0f}° на +Y</text>'.format(*T(0, rr - 8), 2 * half))
    ohalf = math.degrees(ORN_W / ro(ORN_ZC) / 2)
    for sg in (-1, 1):
        arc = " ".join("{:.1f},{:.1f}".format(*T((RIM_R + 2.5) * math.sin(math.radians(t)), sg * (RIM_R + 2.5) * math.cos(math.radians(t))))
                       for t in np.linspace(-ohalf, ohalf, 30))
        a(f'<polyline points="{arc}" fill="none" stroke="#1f6f8b" stroke-width="5"/>')
    a('<text x="{:.0f}" y="{:.0f}" fill="#1f6f8b" text-anchor="middle">орнамент снаружи на −Y ({:.0f}°)</text>'.format(*T(0, -RIM_R - 9), 2 * ohalf))
    a('<text x="{:.0f}" y="{:.0f}" fill="#1f6f8b" text-anchor="middle">орнамент снаружи на +Y (напротив)</text>'.format(*T(0, RIM_R + 6)))
    a('<text x="{:.0f}" y="{:.0f}" fill="#666" text-anchor="middle">↓ к зрителю (−Y)</text>'.format(*T(0, -RIM_R - 17)))
    a('<text x="{:.0f}" y="{:.0f}" fill="#666" text-anchor="start">+X</text>'.format(*T(RIM_R + 3, -1)))
    a(f'<text x="40" y="505" fill="#666">Все размеры в мм. z — от стола (низ ножки z=0). Профиль: Безье '
      f'{" → ".join(f"({r:g}; {z:g})" for r, z in BODY)}; затем кромка R2 до z=52.</text>')
    a('</svg>')
    path.write_text("\n".join(e) + "\n", encoding="utf-8")
    return vol, ri_top, ri_bot


if __name__ == "__main__":
    w, h = write_shape_svg(ornament(), OUT / "ornament_koshkar_muyiz.svg",
                           f"Орнамент «қошқар мүйіз» для пиалы REVER, {ORNAMENTS[ORNAMENT][0]}, в размер изделия")
    print(f"орнамент {ORNAMENTS[ORNAMENT][0]}: {w:.2f} × {h:.2f} мм (1:1)")
    w, h = write_shape_svg(center_cross(), OUT / "cross_center.svg", "Крестик разметки центра под фитиль")
    print(f"крестик {w:.2f} × {h:.2f} мм")
    vol, rt, rb = profile_svg(OUT / "profile.svg")
    print(f"логотип {LOGO_W:g} × {LOGO_H:.2f} мм, штрих {LOGO_STROKE:g} мм; "
          f"внутр. Ø на высоте логотипа {2 * rb:.1f}–{2 * rt:.1f} мм")
    print(f"воск до z={WAX_MAX:g}: {vol:.1f} см³ ≈ {vol * 0.9:.0f} г")
