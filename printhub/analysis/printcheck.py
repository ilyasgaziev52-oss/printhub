"""Проверка модели перед печатью — послойно, как её увидит принтер.

Модель режется на слои; каждый слой сравнивается с предыдущим:
* остров — кусок слоя, под которым ничего нет: начнётся в воздухе;
* провисание — край, который висит консолью;
* мост — пролёт, опёртый с двух сторон: короткий принтер протянет сам, длинный провиснет;
* крутой склон — нависание положе 30° к столу.
Плюс тонкие стенки, слабые шейки, устойчивость на столе и закрытые полости. По итогам — какие поддержки
нужны (и нужны ли), кайма, и совет словами. Координаты находок — в системе самой модели (для 3D-просмотра).
"""
from __future__ import annotations

import math
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Optional

import numpy as np
import trimesh
from manifold3d import CrossSection, JoinType, Manifold

# сколько мм принтер протянет «по воздуху» между двумя опорами
BRIDGE_MM = {"PLA": 15.0, "PETG": 10.0, "ABS": 10.0, "ASA": 10.0, "TPU": 6.0, "PA": 8.0, "PC": 8.0}
SAG_MM = 1.2              # такой козырёк ещё держится сам
STEEP_TAN = math.tan(math.radians(60))    # угол от вертикали, после которого слой заметно свисает
LAYER_STRENGTH = 25.0     # МПа: прочность пластика на отрыв слоёв
# МПа: чем льём (ключи — как CAST_MATERIALS в mold.py); силикон гнётся и не ломается
CAST_STRENGTH = {"plaster": 3.0, "concrete": 3.0, "wax": 2.0, "soap": 1.0, "epoxy": 40.0, "polyurethane": 40.0, "silicone": 1e6}
HAND_N = 10.0             # с такой силой деталь задевают, снимая поддержки или вынимая из формы, Н
MAX_ITEMS = 12


@dataclass
class Finding:
    kind: str                      # island / sag / bridge / steep / thin / neck / tip / brim / cavity
    severity: str                  # error / warning / info
    text: str
    pos: Optional[list[float]] = None      # где показать, мм
    size: float = 0.0                      # размер места, мм
    z: float = 0.0                         # высота от стола, мм
    support: bool = False                  # здесь нужна поддержка


@dataclass
class PrintCheck:
    checked: bool = True
    technology: str = "fdm"
    material: str = "PLA"
    findings: list[Finding] = field(default_factory=list)
    need_support: bool = False
    support_area_cm2: float = 0.0
    support_type: str = "tree"
    plate_only: bool = False
    brim_mm: float = 0.0
    thin_walls: bool = False
    weak_neck: bool = False
    verdict: str = "ok"                    # ok — печатать; attention — есть на что посмотреть; fix — сначала исправить
    advice: list[str] = field(default_factory=list)
    seconds: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# ------------------------------------------------------------------ геометрия слоя
def _grow(c: CrossSection, d: float) -> CrossSection:
    return c.offset(d, JoinType.Round, 2.0, 16)


def _hull(c: CrossSection) -> CrossSection:
    return c.hull()


def _pts(c: CrossSection) -> np.ndarray:
    ps = c.to_polygons()
    return np.vstack(ps) if ps else np.zeros((0, 2))


def _perimeter(c: CrossSection) -> float:
    return float(sum(np.linalg.norm(np.roll(p, -1, axis=0) - p, axis=1).sum() for p in map(np.asarray, c.to_polygons())))


def _reach(c: CrossSection, base: CrossSection, top: float = 60.0) -> float:
    """Насколько далеко от опоры уходит кусок c: наименьший отступ опоры, который накрывает его целиком."""
    lo, hi = 0.0, 1.0
    while hi < top and (c - _grow(base, hi)).area() > 0.02:
        lo, hi = hi, hi * 2
    for _ in range(5):
        mid = (lo + hi) / 2
        if (c - _grow(base, mid)).area() > 0.02:
            lo = mid
        else:
            hi = mid
    return hi


def _inradius(c: CrossSection, top: float) -> float:
    lo, hi = 0.0, top
    for _ in range(8):
        mid = (lo + hi) / 2
        if c.offset(-mid, JoinType.Miter, 2.0).area() > 1e-3:
            lo = mid
        else:
            hi = mid
    return lo


def _solid(mesh: trimesh.Trimesh) -> Manifold:
    from .mold import to_manifold
    return to_manifold(mesh)


class _Slices:
    def __init__(self, man: Manifold, layers: int, min_dz: float):
        x0, y0, z0, x1, y1, z1 = man.bounding_box()
        self.z0, self.h = z0, z1 - z0
        self.dz = max(min_dz, self.h / layers)
        n = max(2, int(self.h / self.dz))
        self.z = [min(self.dz * (i + 0.5), self.h - 1e-3) for i in range(n)]
        self.z[0] = min(0.1, self.h / 2)               # первый слой — то, что ляжет на стол
        self.s = [man.slice(z0 + z).simplify(0.01) for z in self.z]


@dataclass
class _Spot:
    kind: str
    z: float
    x0: float
    y0: float
    x1: float
    y1: float
    area: float
    reach: float
    over_model: bool
    pt: tuple[float, float]


def _overhangs(sl: _Slices) -> list[_Spot]:
    spots: list[_Spot] = []
    below = sl.s[0]                      # всё, что уже напечатано под слоем (проекция): можно ли поставить опору со стола
    for i in range(1, len(sl.s)):
        cur, prev = sl.s[i], sl.s[i - 1]
        step = sl.z[i] - sl.z[i - 1]
        if cur.is_empty():
            continue
        rest = cur - _grow(prev, step * STEEP_TAN + 0.02) if not prev.is_empty() else cur
        if rest.area() > 0.1:
            for c in rest.decompose():
                a = c.area()
                if a < 0.1:
                    continue
                island = (_grow(c, step * STEEP_TAN + 0.1) ^ prev).is_empty()
                x0, y0, x1, y1 = c.bounds()
                if island:
                    kind, reach = "island", 0.0
                else:
                    reach = _reach(c, prev)
                    kind = "steep" if reach < max(SAG_MM, step * STEEP_TAN * 2.2) else "sag"
                    if kind == "sag":
                        rim = _grow(c, step * STEEP_TAN + 0.2) ^ prev
                        if not rim.is_empty() and (c - _hull(rim)).area() < 0.2 * a:
                            kind = "bridge"          # опоры охватывают кусок с разных сторон
                if a < 0.4 and kind != "island":
                    continue
                p = _pts(c)
                m = p.mean(axis=0)
                m = p[np.argmin(np.linalg.norm(p - m, axis=1))] if len(p) else m
                spots.append(_Spot(kind, sl.z[i], x0, y0, x1, y1, a, reach, (c ^ below).area() > 0.1 * a,
                                   (float(m[0]), float(m[1]))))
        below = (below + cur).simplify(0.05)
    return spots


def _cluster(spots: list[_Spot], dz: float) -> list[list[_Spot]]:
    """Соседние находки одного вида на соседних слоях — одно место."""
    groups: list[list[_Spot]] = []
    for s in sorted(spots, key=lambda s: s.z):
        near = [g for g in groups if g[0].kind == s.kind and s.z - max(q.z for q in g[-8:]) <= max(2.5, 2.2 * dz) and any(
            s.x0 - 2 <= q.x1 and q.x0 - 2 <= s.x1 and s.y0 - 2 <= q.y1 and q.y0 - 2 <= s.y1 for q in g[-8:])]
        if s.kind != "island" and near:
            near[0].append(s)
        else:
            groups.append([s])
    return groups


# ------------------------------------------------------------------ тонкие места
def _thin(sl: _Slices, width: float, min_len: float = 3.0) -> list[tuple[float, float, tuple[float, float], float]]:
    """Стенки тоньше width: (высота, толщина, точка, площадь). Стенка — то, что тянется вверх хотя бы на два
    соседних среза: тонкий серпик на вершине пологой поверхности стенкой не считается."""
    out = []
    prev: list[tuple[float, float, float, float]] = []
    stride = max(1, len(sl.s) // 50)
    for i in range(0, len(sl.s), stride):
        s = sl.s[i]
        last, prev = prev, []
        if s.area() < 0.5:
            continue
        core = s.offset(-width / 2 + 0.02, JoinType.Miter, 2.0)
        rest = s - _grow(core, width / 2 + 0.25) if not core.is_empty() else s
        for c in rest.decompose():
            a, p = c.area(), _perimeter(c)
            if p <= 0 or a < 0.6 or p / 2 < min_len:
                continue
            q = _pts(c)
            x0, y0, x1, y1 = c.bounds()
            prev.append((x0, y0, x1, y1))
            if any(min(x1, b[2]) - max(x0, b[0]) > -0.3 and min(y1, b[3]) - max(y0, b[1]) > -0.3 and
                   max(min(x1, b[2]) - max(x0, b[0]), min(y1, b[3]) - max(y0, b[1])) > 0.5 * max(x1 - x0, y1 - y0) for b in last):
                out.append((sl.z[i], 2 * a / p, (float(q[0][0]), float(q[0][1])), a))
    return out


def _necks(sl: _Slices, strength: float) -> list[tuple[float, float, tuple[float, float], float]]:
    """Шейки, которые сломаются от руки: (высота, толщина, точка, напряжение/прочность)."""
    areas = np.array([s.area() for s in sl.s])
    n = len(areas)
    if n < 8:
        return []
    out = []
    vol = areas.sum()
    for i in range(1, n - 1):
        up = areas[i + 1:]
        if areas[i] <= 0 or areas[i] > areas[i - 1] or areas[i] > areas[i + 1]:
            continue
        if up.sum() < 0.03 * vol or areas[i] > 0.6 * up.max() or areas[i] > 0.6 * areas[:i].max():
            continue
        comps = [c for c in sl.s[i].decompose() if c.area() > 0.2]
        if not comps or len(comps) > 6:
            continue
        ds = [2 * _inradius(c, math.sqrt(c.area())) for c in comps]
        modulus = sum(math.pi * d ** 3 / 32 * max(1.0, c.area() / (math.pi * d * d / 4 + 1e-6)) for d, c in zip(ds, comps) if d > 0)
        lever = sl.h - sl.z[i]
        k = HAND_N * lever / max(modulus, 1e-6) / strength
        if k > 1:
            p = _pts(comps[0]).mean(axis=0)
            out.append((sl.z[i], max(ds), (float(p[0]), float(p[1])), k))
    keep: list[tuple[float, float, tuple[float, float], float]] = []
    z = np.array(sl.z)

    def same(a: float, b: float) -> bool:          # одна длинная шейка: между точками она не расширяется
        part = areas[(z >= min(a, b)) & (z <= max(a, b))]
        return abs(a - b) <= max(3.0, sl.h * 0.05) or part.max() <= 1.6 * max(part.min(), 1e-6)
    for t in sorted(out, key=lambda t: -t[3]):
        if not any(same(t[0], q[0]) for q in keep):
            keep.append(t)
    return keep[:3]


def _stability(mesh: trimesh.Trimesh, sl: _Slices) -> tuple[float, float, float]:
    """(угол опрокидывания в градусах, площадь опоры мм², наименьшая ширина опоры мм)."""
    foot = sl.s[0]
    if foot.is_empty():
        return 0.0, 0.0, 0.0
    hull = np.asarray(_hull(foot).to_polygons()[0])
    com = mesh.center_mass if mesh.is_watertight else mesh.centroid
    e = np.roll(hull, -1, axis=0) - hull
    ln = np.linalg.norm(e, axis=1)
    ok = ln > 1e-6
    nrm = np.stack([-e[ok, 1], e[ok, 0]], axis=1) / ln[ok, None]       # внутрь (обход против часовой)
    margin = float(((np.asarray(com[:2]) - hull[ok]) * nrm).sum(axis=1).min())
    width = float(min(np.ptp(hull @ d) for d in nrm)) if len(nrm) else 0.0
    zc = max(float(com[2]) - sl.z0, 0.1)
    return math.degrees(math.atan2(margin, zc)), foot.area(), width


# ------------------------------------------------------------------ вся проверка
def _mm(v: float) -> str:
    return f"{v:.0f}" if v >= 10 else f"{v:.1f}".rstrip("0").rstrip(".").replace(".", ",")


def _plural(n: int, one: str, few: str, many: str) -> str:
    a, b = n % 100, n % 10
    return many if 10 < a < 20 else one if b == 1 else few if 2 <= b <= 4 else many


def check_print(mesh: trimesh.Trimesh, *, technology: str = "fdm", material: str = "PLA", nozzle: float = 0.4,
                layers: int = 240) -> PrintCheck:
    t0 = time.monotonic()
    material = (material or "PLA").upper()
    r = PrintCheck(technology=technology, material=material)
    try:
        man = _solid(mesh)
    except ValueError:
        man = None
    if man is None or man.is_empty():
        r.checked = False
        r.advice.append("Модель не замкнута, послойно проверить её нельзя. Нажмите «Подготовить к печати»: сначала исправлю её")
        r.verdict = "fix"
        return r
    sl = _Slices(man, layers if len(mesh.faces) < 400_000 else layers // 2, 0.2)
    resin = technology == "resin"
    F = r.findings
    z0 = sl.z0

    # --- что висит в воздухе
    spots = _overhangs(sl)
    limit = BRIDGE_MM.get(material, 10.0)
    groups = _cluster(spots, sl.dz)
    need: list[_Spot] = []
    steep_area = 0.0
    per: dict[str, list[Finding]] = {"island": [], "sag": [], "bridge": [], "steep": []}
    for g in groups:
        k, area = g[0].kind, sum(s.area for s in g)
        big = max(g, key=lambda s: (s.reach, s.area))
        size = max(max(s.x1 for s in g) - min(s.x0 for s in g), max(s.y1 for s in g) - min(s.y0 for s in g))
        f = Finding(k, "warning", "", [big.pt[0], big.pt[1], z0 + big.z], round(size, 1), round(big.z, 1))
        if k == "island":
            f.text = f"Начинается в воздухе на высоте {_mm(big.z)} мм (кусок {_mm(size)} мм)"
            f.severity, f.support = "warning", True
        elif k == "sag":
            f.text = f"Без опоры провиснет край длиной {_mm(big.reach)} мм на высоте {_mm(big.z)} мм"
            f.support = big.reach > SAG_MM
        elif k == "bridge":
            span = 2 * big.reach
            f.support = span > limit
            f.text = (f"Мост {_mm(span)} мм на высоте {_mm(big.z)} мм — длинный для {material}, провиснет" if f.support else
                      f"Мост {_mm(span)} мм на высоте {_mm(big.z)} мм — принтер протянет сам")
            f.severity = "warning" if f.support else "info"
        else:
            steep_area += area
            f.text = f"Пологий склон на высоте {_mm(g[0].z)}–{_mm(g[-1].z)} мм: низ будет шершавым"
            f.support = area > 60
            f.severity = "warning" if f.support else "info"
        if f.support:
            need += g
        if k != "steep" or area > 15:
            per[k].append(f)
    if steep_area > 150 and not any(f.support for f in per["steep"]):
        need += [s for s in spots if s.kind == "steep"]
    r.support_area_cm2 = round(sum(s.area for s in need) / 100, 2)
    r.need_support = resin or bool(need)
    for k in ("island", "sag", "bridge", "steep"):
        items = sorted(per[k], key=lambda f: (not f.support, -f.size))
        F += items[:MAX_ITEMS]
        if len(items) > MAX_ITEMS:
            F.append(Finding(k, "info", f"…и ещё {len(items) - MAX_ITEMS} таких мест"))
    if need:
        flat = max((s.area for s in need if s.kind in ("sag", "bridge")), default=0.0)
        r.support_type = "normal" if flat > 600 else "tree"
        # опоры только от стола, если под всеми местами до стола пусто: на самой модели следов не останется
        r.plate_only = not any(s.over_model for s in need)

    # --- тонкие стенки
    line = 0.6 if resin else nozzle * 1.05
    thin = _thin(sl, max(line * 2, 0.8) if not resin else 0.6)
    if len({t[0] for t in thin}) >= 2:
        worst = min(thin, key=lambda t: t[1])
        lost = worst[1] < line * 0.9
        r.thin_walls = True
        F.append(Finding("thin", "error" if lost else "warning",
                         f"Стенка около {_mm(worst[1])} мм: " + ("тоньше одной линии, может не напечататься" if lost else
                                                                "тонкая, получится хрупкой"),
                         [worst[2][0], worst[2][1], z0 + worst[0]], 4.0, round(worst[0], 1)))

    # --- слабые шейки
    for z, d, p, _k in _necks(sl, LAYER_STRENGTH if not resin else 40.0):
        r.weak_neck = True
        F.append(Finding("neck", "warning", f"Тонкое место {_mm(d)} мм на высоте {_mm(z)} мм: легко сломать, снимая поддержки",
                         [p[0], p[1], z0 + z], max(d * 2, 4.0), round(z, 1)))

    # --- устойчивость
    if not resin:
        tip, foot, width = _stability(mesh, sl)
        slender = sl.h / max(width, 0.1)
        if tip <= 0:
            F.append(Finding("tip", "error", "Не стоит на столе: центр тяжести вне опоры. Положите модель на другую грань"))
            r.brim_mm = 8.0
        elif tip < 8 or slender > 8 or (foot < 50 and sl.h > 20):
            F.append(Finding("tip", "warning", f"Стоит неустойчиво: опора {_mm(width)} мм при высоте {_mm(sl.h)} мм, сопло может сбить"))
            r.brim_mm = 8.0
        elif slender > 4 or foot < 150 and sl.h > 20:
            r.brim_mm = 5.0
        if material in ("ABS", "ASA", "PA", "PC") and foot > 5000:
            F.append(Finding("brim", "warning", f"{material} и большое дно ({foot / 100:.0f} см²): углы может оторвать от стола"))
            r.brim_mm = max(r.brim_mm, 8.0)

    # --- закрытые полости
    cav = [c for c in _cavities(mesh) if c[0] > 20]
    if cav:
        v = sum(c[0] for c in cav) / 1000
        what = "внутри останется жидкая смола: сделайте отверстия для слива" if resin else "поддержки оттуда не достать"
        F.append(Finding("cavity", "warning", f"Закрытая полость {v:.1f} см³ внутри: {what}".replace(".", ",", 1), cav[0][1], 6.0))

    order = {"error": 0, "warning": 1, "info": 2}
    F.sort(key=lambda f: order[f.severity])        # сначала то, из-за чего печатать не стоит
    _advise(r)
    r.seconds = round(time.monotonic() - t0, 2)
    return r


def _cavities(mesh: trimesh.Trimesh) -> list[tuple[float, list[float]]]:
    """Пустоты, замкнутые внутри тела: оболочки, вывернутые внутрь. [(объём мм³, центр)]."""
    if mesh.body_count < 2 or mesh.body_count > 200:
        return []
    out = []
    for p in mesh.split(only_watertight=False, repair=False):
        if p.is_watertight and p.volume < 0:
            out.append((-float(p.volume), [float(v) for v in p.bounds.mean(axis=0)]))
    return sorted(out, reverse=True)


def _advise(r: PrintCheck) -> None:
    n = {k: sum(1 for f in r.findings if f.kind == k and f.support) for k in ("island", "sag", "bridge", "steep")}
    a = r.advice
    if r.technology == "resin":
        a.append("Для смолы поддержки нужны всегда. " + (f"Проверьте, что под {n['island']} "
                 f"{_plural(n['island'], 'местом, которое начинается', 'местами, которые начинаются', 'местами, которые начинаются')} в воздухе, стоит опора"
                 if n["island"] else "Мест, которые начинаются в воздухе, нет"))
    elif r.need_support:
        kind = "обычные: нависание большое и плоское" if r.support_type == "normal" else "древовидные: легко снимаются"
        a.append(f"Нужны поддержки, {kind}" + ("; хватит опор от стола, на модели следов не будет" if r.plate_only else ""))
    else:
        a.append("Поддержки не нужны: всё, что нависает, принтер напечатает сам")
    if r.brim_mm:
        a.append(f"Кайма {r.brim_mm:.0f} мм, чтобы модель не оторвалась от стола")
    if r.weak_neck:
        a.append("Больше периметров, чтобы тонкое место стало прочнее. Ещё надёжнее утолстить его в модели")
    if r.thin_walls:
        a.append("Включить печать тонких стенок или увеличить модель")
    r.verdict = "fix" if any(f.severity == "error" for f in r.findings) else \
        "attention" if any(f.severity == "warning" and not f.support for f in r.findings) else "ok"


def support_cost(mesh: trimesh.Trimesh, matrix: Any = None) -> Optional[float]:
    """Быстрая оценка положения: сколько поддержек понадобится (см³ опор; остров дороже). Для выбора ориентации."""
    m = mesh.copy()
    if matrix is not None:
        m.apply_transform(np.array(matrix, dtype=float))
    try:
        man = _solid(m)
    except ValueError:
        return None
    if man.is_empty():
        return None
    sl = _Slices(man, 70, 0.4)
    cost = 0.0
    for s in _overhangs(sl):
        if s.kind == "bridge" and 2 * s.reach <= 12:
            continue
        cost += s.area * s.z * (0.5 if s.kind == "steep" else 1.0) * (1.5 if s.over_model else 1.0) / 1000 + (0.3 if s.kind == "island" else 0)
    return cost


# ------------------------------------------------------------------ перед заливкой в форму
def check_cast(mesh: trimesh.Trimesh, kind: str, material: str = "plaster", gap: Optional[float] = None,
               inner_mm: Optional[list[float]] = None, wall: Optional[float] = None, shape: str = "contour") -> list[Finding]:
    """Что пойдёт не так при отливке: сломанные шейки, тонкие места, порванный силикон, распёртая опалубка."""
    try:
        sl = _Slices(_solid(mesh), 160, 0.4)
    except ValueError:
        return []
    F: list[Finding] = []
    silicone = kind == "silicone_box"
    z0 = sl.z0
    for z, d, p, _k in _necks(sl, CAST_STRENGTH.get(material, 3.0)):
        F.append(Finding("neck", "warning", f"Тонкое место {_mm(d)} мм на высоте {_mm(z)} мм: отливка здесь сломается, когда будете вынимать. "
                         "Утолстите его или вставьте проволоку", [p[0], p[1], z0 + z], max(4.0, 2 * d), round(z, 1)))
    if material not in ("epoxy", "polyurethane", "silicone"):
        thin = _thin(sl, 2.5, 5.0)
        if len({t[0] for t in thin}) >= 2:
            w = min(thin, key=lambda t: t[1])
            F.append(Finding("thin", "warning", f"Тонкие детали около {_mm(w[1])} мм: в отливке крошатся и плохо заполняются",
                             [w[2][0], w[2][1], z0 + w[0]], 5.0, round(w[0], 1)))
    if silicone:
        worst = None
        stride = max(1, len(sl.s) // 40)
        for i in range(0, len(sl.s), stride):
            s = sl.s[i]
            slots = _grow(s, 1.0).offset(-1.0, JoinType.Round, 2.0, 16) - _grow(s, 0.05)
            for c in slots.decompose():
                a, p = c.area(), _perimeter(c)
                if a > 6 and p > 0 and (worst is None or a > worst[2]):
                    q = _pts(c)[0]
                    worst = (sl.z[i], 2 * a / p, a, q)
        if worst:
            F.append(Finding("slot", "warning", f"Узкая щель около {_mm(worst[1])} мм: тонкий силикон в ней порвётся через несколько отливок",
                             [float(worst[3][0]), float(worst[3][1]), z0 + worst[0]], 5.0, round(worst[0], 1)))
        big = float(np.max(mesh.extents))
        want = min(12.0, max(5.0, big * 0.06))
        if gap is not None and gap < 0.75 * want:
            F.append(Finding("gap", "info", f"Для модели {big:.0f} мм лучше слой силикона {want:.0f} мм: с {_mm(gap)} мм форма будет мягкой и отливку поведёт"))
        if inner_mm and wall and shape == "box":
            # плоская стенка под давлением силикона (1,1 г/см³), закреплённая по краям
            w, h = max(inner_mm[:2]), inner_mm[2]
            w = min(w, h * 1.5)
            bend = 0.0138 * (1.1e-5 * h / 2) * w ** 4 / (2300 * wall ** 3)
            if bend > 0.8:
                F.append(Finding("wall", "warning", f"Стенку {_mm(wall)} мм силикон выгнет примерно на {_mm(bend)} мм: сделайте её "
                                 f"{_mm(math.ceil(wall * (bend / 0.5) ** (1 / 3) * 2) / 2)} мм или обвяжите опалубку скотчем"))
    return F
