"""Опалубки и формы для литья по 3D-модели.

Два режима:
  * ``silicone_box`` — опалубка под силикон вокруг мастер-модели: дно с отметкой, куда ставить модель,
    и две половины стенок, которые стягиваются болтами M3. Считает объём и массу силикона.
  * ``two_part`` — готовая разъёмная форма-негатив из двух половин: плоскость разъёма по самому широкому
    сечению (или заданная), замки-полусферы, литник с воронкой, воздушники, отверстия под болты,
    пазы для разъёма. Предупреждает о поднутрениях, из-за которых отливка застрянет в жёсткой форме.

Результат — 3MF, где каждая деталь отдельным объектом уже разложена на столе для печати
(обе половины формы полостью вверх, без поддержек внутри полости).
"""
from __future__ import annotations

import io
import math
import zipfile
from dataclasses import asdict, dataclass, field
from typing import Any, Optional
from xml.sax.saxutils import quoteattr

import numpy as np
import trimesh
from manifold3d import CrossSection, JoinType, Manifold, Mesh, OpType

try:                                        # manifold3d < 4; в 4.x правило заливки убрали (всегда Positive)
    from manifold3d import FillRule
except ImportError:
    FillRule = None
try:                                        # manifold3d 4.x бросает её на незамкнутой сетке; 3.x — пустое тело
    from manifold3d import ManifoldError
except ImportError:
    ManifoldError = ()                      # except () не ловит ничего

# плотность заливочных материалов, г/см³ (для подсказки, сколько покупать)
CAST_MATERIALS = {
    "silicone": ("Силикон", 1.10),
    "plaster": ("Гипс", 1.20),
    "concrete": ("Бетон / цементная смесь", 2.30),
    "epoxy": ("Эпоксидная смола", 1.15),
    "polyurethane": ("Полиуретан (жидкий пластик)", 1.05),
    "wax": ("Воск", 0.95),
    "soap": ("Мыльная основа", 1.06),
}


# ------------------------------------------------------------------ преобразования
def to_manifold(m: trimesh.Trimesh) -> Manifold:
    mesh = Mesh(vert_properties=np.asarray(m.vertices, dtype=np.float32),
                tri_verts=np.asarray(m.faces, dtype=np.uint32))
    mesh.merge()
    try:
        man = Manifold(mesh)
    except ManifoldError:
        man = Manifold()
    comps = man.decompose()
    if len(comps) > 1:                      # несколько тел (башня, подиум, рёбра…) — сливаем в одно
        man = Manifold.batch_boolean(comps, OpType.Add)
    if man.is_empty() or man.volume() <= 0:
        raise ValueError("Модель не замкнутая — сначала исправьте её («Подготовить к печати» или «Исправить»), "
                         "потом стройте опалубку")
    return man


def to_trimesh(m: Manifold) -> trimesh.Trimesh:
    mm = m.to_mesh()
    return trimesh.Trimesh(np.asarray(mm.vert_properties)[:, :3], np.asarray(mm.tri_verts), process=False)


def box(x0: float, x1: float, y0: float, y1: float, z0: float, z1: float) -> Manifold:
    return Manifold.cube((x1 - x0, y1 - y0, z1 - z0)).translate((x0, y0, z0))


def rrect(w: float, d: float, r: float) -> CrossSection:
    r = max(0.1, min(r, w / 2 - 0.05, d / 2 - 0.05))
    return CrossSection.square((w - 2 * r, d - 2 * r), True).offset(r, JoinType.Round, 2.0, 32)


def rod(axis: str, r: float, a0: float, a1: float, p: float, q: float) -> Manifold:
    """Цилиндр вдоль оси axis от a0 до a1; (p, q) — координаты в двух других осях."""
    c = Manifold.cylinder(a1 - a0, r, r, 32)
    if axis == "x":
        return c.rotate((0, 90, 0)).translate((a0, p, q))
    if axis == "y":
        return c.rotate((-90, 0, 0)).translate((p, a0, q))
    return c.translate((p, q, a0))


def teardrop_x(r: float, a0: float, a1: float, y: float, z: float) -> Manifold:
    """Горизонтальное отверстие вдоль x каплей — острым углом вверх: печатается без поддержек."""
    tip = Manifold.cube((a1 - a0, 2 * r, 2 * r), True).rotate((45, 0, 0)) ^ box(-1e4, 1e4, -1e4, 1e4, 0.0, 1e4)
    return rod("x", r, a0, a1, y, z) + tip.translate(((a0 + a1) / 2, y, z))


def centered(model: Manifold) -> Manifold:
    """Модель по центру XY, низ на z=0."""
    x0, y0, z0, x1, y1, _ = model.bounding_box()
    return model.translate((-(x0 + x1) / 2, -(y0 + y1) / 2, -z0))


# ------------------------------------------------------------------ результат
@dataclass
class MoldPart:
    name: str
    mesh: trimesh.Trimesh
    size_mm: list[float] = field(default_factory=list)
    overhang_cm2: float = 0.0          # сколько печатается «в воздухе» (нужны поддержки), см²
    overhang_z: list[float] = field(default_factory=list)   # на каких высотах, мм от стола


@dataclass
class MoldResult:
    kind: str
    parts: list[MoldPart]
    info: dict[str, Any]
    warnings: list[str]
    assembly: dict[str, Any] = field(default_factory=dict)   # детали на своих местах в сборе (для проверок, не в файл)

    def to_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "info": self.info, "warnings": self.warnings,
                "parts": [{"name": p.name, "size_mm": p.size_mm, "overhang_cm2": p.overhang_cm2,
                           "needs_support": p.overhang_cm2 >= SUPPORT_MIN_CM2, "overhang_z": p.overhang_z}
                          for p in self.parts]}


def _part(name: str, m: Manifold) -> MoldPart:
    # убрать вырожденные (нулевой площади) треугольники, которые оставляют булевы операции:
    # иначе после записи в файл они схлопываются и слайсер/проверка видят «незамкнутую» деталь
    m = m.simplify(1e-3)
    t = to_trimesh(m)
    ov, zs = print_overhang(m)
    return MoldPart(name, t, [round(float(v), 1) for v in t.extents], ov, zs)


SUPPORT_MIN_CM2 = 0.5     # меньше — отдельные пятнышки, принтер их перекидывает мостиком без поддержек


def print_overhang(m: Manifold, layer: float = 0.2, reach: float = 0.3) -> tuple[float, list[float]]:
    """Проверка как в слайсере: деталь режется на слои, «в воздухе» — то, что выступает над предыдущим слоем
    дальше reach мм (0.2–0.3 мм на слой 0.2 мм — скос около 45°, держится без поддержек).
    Возвращает площадь без опоры, см², и высоты (мм от стола) самых больших таких мест."""
    bb = m.bounding_box()
    z0, z1 = bb[2], bb[5]
    if z1 - z0 > 150:                       # высокие детали — слоем потолще, проверка та же по углу
        layer, reach = 0.4, 0.5
    tot, spots = 0.0, []
    prev = None
    z = z0 + layer / 2
    while z < z1:
        cs = m.slice(z)
        if prev is not None:
            a = (cs - prev.offset(reach, JoinType.Round, 2.0, 12)).area()
            if a > 0.5:
                tot += a
                spots.append((a, z - z0))
        prev = cs
        z += layer
    spots.sort(reverse=True)
    return round(tot / 100.0, 2), sorted(round(zz, 1) for _, zz in spots[:3])


def layout(parts: list[MoldPart], gap: float = 8.0, bed: tuple[float, float] = (250.0, 250.0)
           ) -> list[tuple[MoldPart, tuple[float, float]]]:
    """Раскладка деталей на столе рядами (низ каждой — на z=0), всё вместе — по центру в начале координат.
    Длинные детали ставятся вдоль Y; ряд переносится, когда не помещается по ширине стола (bed, мм)."""
    for p in parts:
        ext = p.mesh.extents
        if ext[0] > ext[1] + 1 and ext[0] > bed[0] * 0.5:        # длинной стороной вдоль Y — так больше влезает в ряд
            p.mesh.apply_transform(trimesh.transformations.rotation_matrix(math.pi / 2, (0, 0, 1)))
    order = sorted(parts, key=lambda p: -p.mesh.extents[1])
    rows, row, w = [], [], 0.0
    for p in order:
        pw = p.mesh.extents[0]
        if row and w + gap + pw > bed[0]:
            rows.append(row)
            row, w = [], 0.0
        w += (gap if row else 0.0) + pw
        row.append(p)
    if row:
        rows.append(row)
    placed, y = {}, 0.0
    total_d = sum(max(p.mesh.extents[1] for p in r) for r in rows) + gap * (len(rows) - 1)
    for r in rows:
        d = max(p.mesh.extents[1] for p in r)
        rw = sum(p.mesh.extents[0] for p in r) + gap * (len(r) - 1)
        x = -rw / 2
        for p in r:
            lo, hi = p.mesh.bounds
            cy = total_d / 2 - y - d / 2
            p.mesh.apply_translation((x - lo[0], cy - (lo[1] + hi[1]) / 2, -lo[2]))
            placed[id(p)] = (x + (hi[0] - lo[0]) / 2, cy)
            x += (hi[0] - lo[0]) + gap
        y += d + gap
    return [(p, placed[id(p)]) for p in parts]


def to_3mf(parts: list[MoldPart], title: str, bed_center: tuple[float, float] = (128.0, 128.0)) -> bytes:
    """3MF по базовой спецификации: каждая деталь — отдельный объект, разложены на столе."""
    layout(parts)
    objs, items = [], []
    for i, p in enumerate(parts, start=1):
        v = "".join(f'<vertex x="{a:.5f}" y="{b:.5f}" z="{c:.5f}"/>' for a, b, c in p.mesh.vertices)
        t = "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in p.mesh.faces)
        objs.append(f'<object id="{i}" type="model" name={quoteattr(p.name)}><mesh><vertices>{v}</vertices>'
                    f'<triangles>{t}</triangles></mesh></object>')
        items.append(f'<item objectid="{i}" transform="1 0 0 0 1 0 0 0 1 {bed_center[0]:.3f} {bed_center[1]:.3f} 0"/>')
    model = ('<?xml version="1.0" encoding="UTF-8"?>\n'
             '<model unit="millimeter" xml:lang="ru-RU" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">'
             f'<metadata name="Title">{title}</metadata><metadata name="Application">PrintHub</metadata>'
             f'<resources>{"".join(objs)}</resources><build>{"".join(items)}</build></model>')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml",
                   '<?xml version="1.0" encoding="UTF-8"?>\n<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/></Types>')
        z.writestr("_rels/.rels",
                   '<?xml version="1.0" encoding="UTF-8"?>\n<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Target="/3D/3dmodel.model" Id="rel0" '
                   'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>')
        z.writestr("3D/3dmodel.model", model)
    return buf.getvalue()


# ------------------------------------------------------------------ опалубка под силикон
@dataclass
class SiliconeBoxOptions:
    gap: float = 7.0           # отступ от модели до стенки, мм (толщина силикона по бокам)
    shape: str = "contour"     # contour — стенки по форме модели (меньше силикона); box — прямоугольный короб
    over: Optional[float] = None  # слой силикона над моделью, мм; None — по высоте модели (auto_over)
    wall: float = 2.4          # толщина стенки опалубки
    base: float = 3.0          # толщина дна
    fastening: str = "printed"  # чем стягивать половины: printed — печатные скобы, clips — прищепки/зажимы, bolts — болты M3, none
    bolts: Optional[bool] = None  # старый параметр: True → болты, False → без креплений
    with_base: bool = False    # печатать дно; по умолчанию нет — стенки ставятся на ровный стол/доску
    density: float = 1.10      # плотность силикона, г/см³
    tier_h: float = 120.0      # стенки выше — делятся на ярусы примерно такой высоты (0 — не делить)
    plug_gap: float = 5.0      # полость сверху (стакан, подсвечник) — заглушка с таким зазором до модели (0 — без неё)



WALL_ABOVE = 2.0   # стенки выше уровня заливки на столько, мм


def auto_over(h: float) -> float:
    """Слой силикона над моделью по её высоте: невысокой модели хватает 4–5 мм (у модели 45 мм опалубка
    была на четверть выше самой модели), высокой — до 8 мм."""
    return round(min(8.0, max(4.0, 0.1 * h + 1.0)), 1)

LOCK_D, LOCK_W, LOCK_CL = 1.6, 2.4, 0.2   # шип на стыке половин: выступ, ширина, зазор в пазу, мм


def _lock(yc: float, z0: float, z1: float) -> tuple[Manifold, Manifold]:
    """Шип-паз по высоте стыка (плоскость x = 0): шип растёт из половины 1 (x < 0) в паз половины 2."""
    tongue = box(-0.5, LOCK_D, yc - LOCK_W / 2, yc + LOCK_W / 2, z0, z1)
    groove = box(-0.5, LOCK_D + LOCK_CL, yc - LOCK_W / 2 - LOCK_CL, yc + LOCK_W / 2 + LOCK_CL, z0 - 0.01, z1 + 0.01)
    return tongue, groove


def _apply_locks(halves: list[Manifold], locks: list[tuple[Manifold, Manifold]]) -> list[Manifold]:
    if not locks:
        return halves
    t = Manifold.batch_boolean([a for a, _ in locks], OpType.Add)
    g = Manifold.batch_boolean([b for _, b in locks], OpType.Add)
    return [halves[0] + t, halves[1] - g]


FASTEN_TXT = {"printed": "печатными скобами", "clips": "прищепками или канцелярскими зажимами", "bolts": "болтами M3",
              "none": ""}
EARS = {"printed": (4.0, 14.0), "clips": (4.0, 10.0), "bolts": (6.0, 9.0), "none": (4.0, 10.0)}   # ушки: полутолщина, длина

# печатные скобы: П-образная скоба надевается на пару ушков снаружи; щёки зажимают ушки с натягом,
# выступы-ромбы на щеках входят в V-канавки ушков — скоба не сползает, а скоба через стык ярусов держит и ярусы
CLIP_T, CLIP_PRE, CLIP_REACH, CLIP_GAP = 2.4, 0.15, 9.3, 0.2   # толщина щёк, натяг на сторону, глубина, зазор у торца
BUMP, GROOVE = 0.6, 0.8                                       # выступ на щеке и глубина канавки на ушке, мм


def _clips_word(n: int) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return "печатная скоба"
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return "печатные скобы"
    return "печатных скоб"


def clip_height(tier: float) -> float:
    return min(24.0, max(10.0, tier / 2 - 2))


def _diamond(axis: str, r: float, length: float) -> Manifold:
    """Призма с сечением-ромбом (полудиагональ r, грани под 45°) вдоль оси axis, по центру в начале координат."""
    a = r * math.sqrt(2)
    if axis == "y":
        return Manifold.cube((a, length, a), True).rotate((0, 45, 0))
    return Manifold.cube((a, a, length), True).rotate((0, 0, 45))


def printed_clip(h: float, ear_w: float, pre: float = CLIP_PRE) -> Manifold:
    """Скоба на пару ушков: торец ушков — y = 0, ушки x ∈ [−ear_w, ear_w], середина скобы — z = 0.
    Щёки по бокам ушков (натяг pre на сторону), спинка за торцом; выступы на щеках — на z = ±h/4.
    Печатается стоя, без поддержек (выступы и заходные фаски — под 45°)."""
    xi, y0 = ear_w - pre, -CLIP_REACH
    xo = xi + CLIP_T
    c = box(-xo, xo, y0, CLIP_GAP + CLIP_T, -h / 2, h / 2) - box(-xi, xi, y0 - 1, CLIP_GAP, -h / 2 - 1, h / 2 + 1)
    for sx in (-1, 1):
        c -= _diamond("z", 0.8, h + 2).translate((sx * xi, y0, 0))                    # заходная фаска
        for sz in (-1, 1):
            c += _diamond("y", BUMP, CLIP_GAP - y0 - 1.2).translate((sx * xi, (y0 + 1.2 + CLIP_GAP) / 2, sz * h / 4))
    return c


def _clip_spots(tiers: list[float], h: float, top_reserve: float = 0.0) -> list[float]:
    """Где скобы по высоте (середины): по одной через каждый стык ярусов, и в каждом ярусе по две на стык половин
    (одна, если ярус низкий) — так, чтобы скобы не наезжали друг на друга."""
    joints = tiers[1:-1]
    zs = list(joints)
    for za, zb in zip(tiers[:-1], tiers[1:]):
        lo = za + (h + 1.0 if za in joints else h / 2 + 0.5)
        hi = zb - (h + 1.0 if zb in joints else h / 2 + 0.5 + (top_reserve if zb == tiers[-1] else 0.0))
        if hi - lo >= 2 * (h + 1.0):
            zs += [lo + (hi - lo) / 4, lo + 3 * (hi - lo) / 4] if (hi - lo) / 2 >= h + 1.0 else [lo, hi]
        elif hi - lo >= h + 1.0:
            zs += [lo, hi]
        else:
            zs.append((lo + hi) / 2 if hi >= lo else (za + zb) / 2)
    return sorted(zs)


def _with_printed_clips(named: list[tuple[str, Manifold]], tiers: list[float], ear_w: float,
                        ear_end, top_reserve: float = 0.0) -> tuple[list[tuple[str, Manifold]], Manifold, int, Manifold]:
    """Канавки на ушках под выступы скоб и сами скобы. ear_end(sy, z) — где торец ушка (y) на высоте z.
    Возвращает (детали с канавками, скобы для печати — сеткой, сколько скоб, скобы на местах без натяга — для проверки)."""
    h = clip_height(min(b - a for a, b in zip(tiers[:-1], tiers[1:])))
    clip = printed_clip(h, ear_w)
    clip0 = printed_clip(h, ear_w, pre=0.0)
    grooves, placed = [], []
    for zc in _clip_spots(tiers, h, top_reserve):
        for sy in (-1, 1):
            ends = [ear_end(sy, z) for z in np.linspace(zc - h / 2, zc + h / 2, 13)]   # спинка — за самым длинным местом
            ye = max(ends) if sy > 0 else min(ends)
            placed.append((clip0 if sy > 0 else clip0.mirror((0, 1, 0))).translate((0, ye, zc)))
            for dz in (-h / 4, h / 4):
                for sx in (-1, 1):
                    grooves.append(_diamond("y", GROOVE, CLIP_REACH + 1.7)
                                   .translate((sx * ear_w, ye - sy * (CLIP_REACH + 1.7) / 2 + sy * 1.0, zc + dz)))
    g = Manifold.batch_boolean(grooves, OpType.Add)
    named = [(nm, m - g) for nm, m in named]
    n = len(placed)
    cols = max(1, int(math.ceil(math.sqrt(n))))
    bb = clip.bounding_box()
    w, d = bb[3] - bb[0] + 4, bb[4] - bb[1] + 4
    grid = Manifold.batch_boolean([clip.translate((k % cols * w, k // cols * d, h / 2)) for k in range(n)], OpType.Add)
    return named, grid, n, Manifold.batch_boolean(placed, OpType.Add)



def silicone_box(model_tm: trimesh.Trimesh, o: SiliconeBoxOptions | None = None) -> MoldResult:
    o = o or SiliconeBoxOptions()
    if o.bolts is not None:
        o.fastening = "bolts" if o.bolts else "none"
    if o.fastening not in FASTEN_TXT:
        o.fastening = "clips"
    if o.shape == "contour":
        return contour_box(model_tm, o)
    model = centered(to_manifold(model_tm))
    x0, y0, _, x1, y1, h = model.bounding_box()
    iw, idp = (x1 - x0) + 2 * o.gap, (y1 - y0) + 2 * o.gap              # внутренний размер короба
    if o.over is None:
        o.over = auto_over(h)
    fill_h = h + o.over                                                 # уровень заливки
    H = fill_h + WALL_ABOVE                                             # стенки чуть выше уровня заливки
    r_in = min(4.0, o.gap)
    inner = rrect(iw, idp, r_in)
    outer = inner.offset(o.wall, JoinType.Round, 2.0, 32)
    groove_d, cl = (1.6 if o.with_base else 0.0), 0.25

    # стенки: кольцо, нижние 1.6 мм входят в паз дна
    ring = Manifold.extrude(outer - inner, H + groove_d).translate((0, 0, -groove_d))
    ow, od = iw + 2 * o.wall, idp + 2 * o.wall
    # «ушки» на стыках половин (x=0): под прищепки — гладкие (вместе 8 мм), с шипом и пазом, под болты — толще и с отверстиями
    ear_w, ear_l = EARS[o.fastening]
    locks, ear_rects = [], []
    if o.fastening != "none":
        for sy in (-1, 1):
            yb = sy * od / 2
            ys = (yb - sy * o.wall * 0.6, yb + sy * ear_l)            # заходит в стенку — одно целое с ней
            ring += box(-ear_w, ear_w, min(ys), max(ys), (-groove_d + 0.01) if groove_d else 0.0, H)
            ear_rects.append(CrossSection.square((2 * ear_w, abs(ys[1] - ys[0]))).translate((-ear_w, min(ys))))
            locks.append(_lock(yb + sy * ear_l / 2, (-groove_d + 0.01) if groove_d else 0.0, H))

    def holes(za: float, zb: float) -> Optional[Manifold]:      # под болты — на ¼ и ¾ высоты яруса
        if o.fastening != "bolts":
            return None
        return Manifold.batch_boolean([teardrop_x(1.75, -ear_w - 1, ear_w + 1, sy * od / 2 + sy * ear_l / 2, za + (zb - za) * zf)
                                       for zf in (0.25, 0.75) for sy in (-1, 1)], OpType.Add)

    n_tiers = tier_count(H, o.tier_h)
    er = CrossSection.batch_boolean(ear_rects, OpType.Add) if ear_rects else None
    cuts = [(round(k * H / n_tiers, 2), inner, er) for k in range(1, n_tiers)]
    named = _tiered(ring, cuts, o.wall, locks, holes, -groove_d, H)
    plug = _with_plug(model, o, H, fill_h, {1: (od / 2 + ear_l, od / 2), -1: (-od / 2 - ear_l, -od / 2)}
                      if o.fastening != "none" else None, ear_w)
    clips = None
    if o.fastening == "printed":
        named, grid, n_clips, at = _with_printed_clips(named, [0.0] + [c[0] for c in cuts] + [H], ear_w,
                                                       lambda sy, z: sy * (od / 2 + ear_l),
                                                       FORK_D + 1.0 if plug else 0.0)
        clips = (grid, n_clips, at)
    parts = [_part(nm, m) for nm, m in named]
    if clips:
        parts.append(_part(f"Скобы — {clips[1]} шт.", clips[0]))
    extra = {"tiers": n_tiers, "plug_gap_mm": o.plug_gap if plug else 0, "clips": clips[1] if clips else 0}
    steps_place = ["Поставьте мастер-модель на ровную гладкую поверхность (стекло, пластик, ламинат) и приклейте "
                   "термоклеем, чтобы не всплыла",
                   "Поставьте вокруг половины стенок, вставив шип одной в паз другой" + _fasten_step(o.fastening) +
                   "; низ стенок промажьте пластилином или термоклеем, чтобы силикон не подтекал" + _tier_steps(n_tiers, o.fastening)]
    box_cm3 = (inner.area() * fill_h - model.volume()) / 1000.0 - (plug[1] if plug else 0.0)
    if plug:
        parts.append(plug[0])
        steps_place.append(plug[2])
    if not o.with_base:
        res = _silicone_result(o, box_cm3, [iw, idp], H, fill_h, parts, steps_place, extra)
        res.warnings += plug[3] if plug else []
        if clips:
            res.assembly["clips"] = clips[2]
        return res
    # дно: плита с пазом под стенки и отметкой контура модели
    margin = 5.0 + (ear_l if o.fastening != "none" else 0.0)
    plate = Manifold.extrude(rrect(ow + 2 * margin, od + 2 * margin, r_in + o.wall + margin), o.base).translate((0, 0, -o.base))
    slot = Manifold.extrude(outer.offset(cl, JoinType.Round, 2.0, 32) - inner.offset(-cl, JoinType.Round, 2.0, 32),
                            groove_d + 0.01).translate((0, 0, -groove_d))
    plate -= slot
    if o.fastening != "none":                                           # вырезы в дне под ушки
        for sy in (-1, 1):
            yb = sy * od / 2
            ys = (yb, yb + sy * ear_l)
            plate -= box(-ear_w - cl, ear_w + cl, min(ys) - cl, max(ys) + cl, -groove_d, 0.01)
    foot = model.project()                                              # контур модели — куда ставить мастер
    if foot.area() > 1:
        mark = (foot.offset(0.6, JoinType.Round, 2.0, 32) - foot.offset(-0.6, JoinType.Round, 2.0, 32))
        plate -= Manifold.extrude(mark, 0.5).translate((0, 0, -0.45))
    plate += box(-1, 1, -idp / 2 + 1.5, -idp / 2 + 5, 0, 0.6)           # стрелка «перед»

    parts.insert(0, _part("Дно опалубки", plate))
    steps_place = ["Приклейте мастер-модель к дну по отметке (термоклей или двусторонний скотч), стрелка — перед модели",
                   "Вставьте половины стенок в паз дна, шип одной — в паз другой" + _fasten_step(o.fastening) + _tier_steps(n_tiers, o.fastening)]
    if plug:
        steps_place.append(plug[2])
    res = _silicone_result(o, box_cm3, [iw, idp], H, fill_h, parts, steps_place, extra)
    res.warnings += plug[3] if plug else []
    if clips:
        res.assembly["clips"] = clips[2]
    return res


def _silicone_result(o: "SiliconeBoxOptions", cavity_cm3: float, inner_mm: list[float], H: float,
                     fill_h: float, parts: list[MoldPart], steps_place: list[str],
                     extra: Optional[dict[str, Any]] = None) -> MoldResult:
    n_walls = sum(1 for p in parts if p.name.startswith(("Стенка", "Ярус")))
    has_plug = any(p.name.startswith("Заглушка") for p in parts)
    n_clips = sum(int(p.name.split("— ")[1].split()[0]) for p in parts if p.name.startswith("Скобы"))
    warnings = []
    if o.gap < 5:
        warnings.append("Отступ меньше 5 мм — силиконовая форма будет тонкой и может порваться при извлечении")
    info = {
        "shape": o.shape,
        "inner_mm": [round(v, 1) for v in inner_mm] + [round(H, 1)],
        "fill_height_mm": round(fill_h, 1),
        "silicone_cm3": round(cavity_cm3, 1),
        "silicone_g": round(cavity_cm3 * o.density, 0),
        "silicone_g_with_reserve": round(cavity_cm3 * o.density * 1.1, 0),
        "bolts": {"clips": "4 прищепки или канцелярских зажима (по 2 на каждый стык)" if n_walls <= 2 else
                  f"{2 * n_walls} прищепок или зажимов (по 2 на каждый стык половин) и зажимы или скотч на стыки ярусов",
                  "bolts": f"{2 * n_walls} болта M3×16 с гайками" if n_walls <= 2 else f"{2 * n_walls} болтов M3×16 с гайками",
                  "printed": f"{n_clips} {_clips_word(n_clips)} — печатаются вместе со стенками, покупать ничего не нужно",
                  "none": ""}[o.fastening],
        "steps": [
            "Напечатайте " + ("дно, " if o.with_base else "") +
            ("две половины стенок" if n_walls == 2 else f"{n_walls // 2} яруса стенок (по две половины)" if n_walls < 10
             else f"{n_walls // 2} ярусов стенок (по две половины)") + (" и заглушку" if has_plug else "") +
            (f", скобы ({n_clips} шт.)" if n_clips else "") +
            ", мастер-модель — отдельно",
            *steps_place,
            "Промажьте стенки и модель разделителем (вазелин или спрей-разделитель)",
            f"Залейте силикон до уровня {fill_h:.0f} мм от дна — модель будет покрыта на {o.over:.0f} мм",
            "После отверждения разберите опалубку, " + ("выньте заглушку и " if has_plug else "") +
            "извлеките модель из силикона",
        ],
    }
    info.update(extra or {})
    return MoldResult("silicone_box", parts, info, warnings)


# ---------------------------------------------------------------- заглушка в открытую сверху полость
PLUG_WALL, BAR_W, BAR_T, FORK_D, FORK_CL = 2.4, 14.0, 3.0, 9.0, 0.3


def cup_cavity(model: Manifold, dz: float = 0.5, min_r: float = 3.0) -> tuple[float, list[tuple[float, CrossSection]]]:
    """Полость, открытая сверху (стакан, подсвечник, ваза): воздух, в сечении со всех сторон окружённый моделью,
    сверху ничем не накрытый, и ниже — только то, что под этим входом. Возвращает (высоту края, [(z, сечение)])
    сверху вниз или (0, []), если такой полости нет (min_r — вход не уже 2·min_r мм)."""
    bb = model.bounding_box()
    big = 1e4

    def opening(z: float) -> CrossSection:
        s = model.slice(z)
        air = _outer_only(s) - s
        air = [c for c in air.decompose() if not c.offset(-min_r, JoinType.Round, 2.0, 12).is_empty()]
        if not air:
            return CrossSection()
        above = model ^ box(-big, big, -big, big, z, big)
        air = CrossSection.batch_boolean(air, OpType.Add)
        return air - above.project() if not above.is_empty() else air

    z, step, rim = bb[5] - dz / 2, 2.0, None              # вход ищем крупным шагом, потом уточняем
    while z > bb[2]:
        if opening(z).area() > 1.0:
            rim = z
            break
        z -= step
    if rim is None:
        return 0.0, []
    z = min(bb[5] - dz / 2, rim + step)
    while z > rim and opening(z).area() <= 1.0:
        z -= dz
    out, prev = [], opening(z)
    out.append((z, prev))
    z -= dz
    while z > bb[2]:
        s = model.slice(z)
        air = (_outer_only(s) - s) ^ prev
        if air.area() < 1.0:
            break
        prev = air
        out.append((z, air))
        z -= dz
    return out[0][0], out


def plug_sections(model: Manifold, gap: float, dz: float = 0.5) -> list[tuple[float, CrossSection]]:
    """Сечения заглушки: полость, «сжатая шаром» радиуса gap — до модели не ближе gap ни сбоку, ни до дна,
    ни у края. Выше края полость считается продолжающейся вверх тем же контуром."""
    rim, cav = cup_cavity(model, dz)
    if not cav:
        return []
    zs = [z for z, _ in cav]
    by = dict(cav)
    gap += 0.2                                   # запас на шаг срезов: зазор нигде не меньше заданного
    k = int(math.ceil(gap / dz))
    out = []
    for z in zs:
        cs = None
        for t in range(-k, k + 1):
            zz = round(z + t * dz, 6)
            if zz > rim + 1e-6:
                c = cav[0][1]
            else:
                c = by.get(zz)
                if c is None:
                    c = next((c_ for z_, c_ in cav if abs(z_ - zz) < dz / 2), None)
            if c is None:
                cs = None
                break
            r = math.sqrt(max(0.0, gap * gap - (t * dz) ** 2))
            c = c.offset(-r, JoinType.Round, 2.0, 16) if r > 0 else c
            cs = c if cs is None else cs ^ c
            if cs.is_empty():
                break
        if cs is not None and not cs.is_empty() and cs.area() > 1.0:
            out.append((z, cs.simplify(0.05)))
    return out


def cup_plug(model: Manifold, gap: float, top: float, ears: Optional[dict[int, tuple[float, float]]], ear_w: float,
             dz: float = 0.5) -> Optional[Manifold]:
    """Заглушка в полость с зазором gap и планка, которая кладётся на верх стенок опалубки (top) и вилками
    надевается на ушки (ушки по обе стороны стыка x = 0; ears[±1] = (конец ушка по y, докуда по y стенка) —
    на глубину вилки): заглушка встаёт по центру. Заглушка полая и открыта сверху — внутрь кладут груз,
    иначе она всплывёт в силиконе."""
    top += 0.05                                  # планка — чуть выше стенок, не врезается в них
    secs = plug_sections(model, gap, dz)
    if len(secs) < max(2, int(gap / dz)) or secs[0][1].area() < 50.0:
        return None
    big = 1e4
    rim = secs[0][0]
    head = secs[0][1]
    slabs = [Manifold.extrude(c, dz + 0.01).translate((0, 0, z - dz / 2)) for z, c in secs]
    slabs.append(Manifold.extrude(head, top + BAR_T - rim).translate((0, 0, rim)))
    plug = Manifold.batch_boolean(slabs, OpType.Add)
    # полость внутри: стенки PLUG_WALL, дно изнутри — конусом 45° (печать вверх ногами без поддержек)
    z_bot = secs[-1][0] - dz / 2
    hs = [Manifold.extrude(c.offset(-PLUG_WALL, JoinType.Round, 2.0, 16), dz + 0.01).translate((0, 0, z - dz / 2))
          for z, c in secs if not c.offset(-PLUG_WALL, JoinType.Round, 2.0, 16).is_empty()]
    inner_head = head.offset(-PLUG_WALL, JoinType.Round, 2.0, 16)
    if not inner_head.is_empty():
        hs.append(Manifold.extrude(inner_head, top + BAR_T - rim + 2).translate((0, 0, rim)))
    if hs:
        cx, cy = (lambda b: ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2))(secs[-1][1].bounds())
        apex = z_bot + PLUG_WALL
        hgt = top + BAR_T + 2 - apex
        cone = Manifold.cylinder(hgt, 0.01, hgt, 64).translate((cx, cy, apex))
        plug -= Manifold.batch_boolean(hs, OpType.Add) ^ cone
    # планка: от ушка до ушка по стыку, низ — на верху стенок; ступица связывает её с заглушкой
    hb = head.bounds()
    y_lo, y_hi = (ears[-1][0] - 3.0, ears[1][0] + 3.0) if ears else (hb[1] - 3.0, hb[3] + 3.0)
    bar = box(-BAR_W / 2, BAR_W / 2, y_lo, y_hi, top, top + BAR_T)
    hub = Manifold.extrude(CrossSection.batch_hull([head, CrossSection.square((BAR_W, hb[3] - hb[1]))
                                                    .translate((-BAR_W / 2, hb[1]))]), BAR_T).translate((0, 0, top))
    if not inner_head.is_empty():
        hub -= Manifold.extrude(inner_head, BAR_T + 2).translate((0, 0, top - 1)) - bar
    part = plug + bar + hub
    if ears:                                 # вилки: охватывают ушки сверху, прорезь открыта к стенке
        for sy in (1, -1):
            yend, ywall = ears[sy]
            y_in, y_out = ywall + sy * 0.5, yend + sy * 3.0          # от стенки — с зазором
            fork = box(-BAR_W / 2, BAR_W / 2, min(y_in, y_out), max(y_in, y_out), top - FORK_D, top + BAR_T)
            s0, s1 = y_in - sy * 1.0, yend + sy * FORK_CL
            fork -= box(-ear_w - FORK_CL, ear_w + FORK_CL, min(s0, s1), max(s0, s1), top - FORK_D - 1, top)
            part += fork
    return part


def _with_plug(model: Manifold, o: "SiliconeBoxOptions", H: float, fill_h: float,
               ears: Optional[dict[int, tuple[float, float]]], ear_w: float) -> Optional[tuple[MoldPart, float, str, list[str]]]:
    """Заглушка, если у модели открытая сверху полость: (деталь для печати, сколько см³ силикона она занимает,
    шаг инструкции, предупреждения)."""
    if not o.plug_gap or o.plug_gap <= 0:
        return None
    plug = cup_plug(model, o.plug_gap, H, ears, ear_w)
    if plug is None:
        return None
    big = 1e4
    cm3 = (plug ^ box(-big, big, -big, big, -big, fill_h)).volume() / 1000.0
    part = _part("Заглушка полости", plug.rotate((180, 0, 0)))          # печать планкой на столе, без поддержек
    g = f"{o.plug_gap:g}"
    step = (f"Вставьте заглушку в полость модели: планку положите на верх стенок" +
            (", вилками на ушки" if ears else "") + f" — заглушка встанет по центру, с зазором {g} мм до модели "
            "со всех сторон и до дна, туда затечёт силикон. Положите внутрь заглушки груз (гайки, саморезы), "
            "иначе она всплывёт")
    warn = []
    if o.over < 3:
        warn.append(f"Слой силикона над моделью {o.over:g} мм: силикон в полости не соединится с остальной формой — "
                    "сделайте хотя бы 3 мм")
    return part, cm3, step, warn


# ---------------------------------------------------------------- опалубка по контуру модели
def _outer_only(cs: CrossSection) -> CrossSection:
    """Только внешние контуры (внутренние «дворики» заполняем — силикон всё равно туда затечёт)."""
    polys = [np.asarray(p) for p in cs.to_polygons()]
    outer = []
    for p in polys:
        if len(p) < 3:
            continue
        x, y = p[:, 0], p[:, 1]
        if 0.5 * float(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1))) > 0:
            outer.append(p)
    if not outer:
        return cs
    # все контуры против часовой — NonZero (3.x) и Positive (4.x) заливают одинаково
    return CrossSection(outer, FillRule.NonZero) if FillRule is not None else CrossSection(outer)


def _bands(model: Manifold, h: float, H: float, dz: float, gap: float) -> tuple[list[float], list[CrossSection]]:
    """Контур полости по высоте: силуэт модели в каждом слое dz + отступ gap; переходы между слоями не круче 45°."""
    zs = [i * dz for i in range(int(math.ceil(H / dz)))]
    big = 1e4
    raw: list[Optional[CrossSection]] = []
    for za in zs:
        if za >= h:
            raw.append(None)
            continue
        band = model ^ box(-big, big, -big, big, za - 1e-3, min(za + dz, h) + 1e-3)
        fp = band.project() if not band.is_empty() else CrossSection()
        raw.append(fp if fp.area() > 1e-6 else None)
    # над моделью (слой силикона сверху) и в «пустых» слоях — контур ближайшего слоя с моделью
    last = None
    for i in range(len(raw)):
        if raw[i] is None:
            raw[i] = last
        else:
            last = raw[i]
    first = next((c for c in raw if c is not None), None)
    raw = [c if c is not None else first for c in raw]
    # сглаживание, чтобы стенка не повторяла окна и балконы:
    # по высоте — объединяем соседние слои в пределах ±6 мм; в плане — «перешагиваем» выемки уже 12 мм
    k = max(1, int(round(6.0 / dz)))
    raw = [CrossSection.batch_boolean(raw[max(0, i - k): i + k + 1], OpType.Add).simplify(0.05) for i in range(len(raw))]
    R = 6.0
    C = [_outer_only(c.offset(gap + R, JoinType.Round, 2.0, 16).offset(-R, JoinType.Round, 2.0, 16)).simplify(0.1)
         for c in raw]
    # не круче 45°: соседние слои отличаются не больше чем на dz (только наращиваем)
    # после каждого шага упрощаем контур, иначе число точек растёт лавинообразно
    return zs, _limit_45(C, dz)


def _limit_45(C: list[CrossSection], dz: float) -> list[CrossSection]:
    """Соседние слои отличаются не больше чем на dz (только наращиваем) — стенка не круче 45°.
    После каждого шага упрощаем контур, иначе число точек растёт лавинообразно."""
    C = list(C)
    for _ in range(2):
        for i in range(1, len(C)):
            C[i] = (C[i] + C[i - 1].offset(-dz, JoinType.Round, 2.0, 12)).simplify(0.05)
        for i in range(len(C) - 2, -1, -1):
            C[i] = (C[i] + C[i + 1].offset(-dz, JoinType.Round, 2.0, 12)).simplify(0.05)
    return [c.simplify(0.05) for c in C]


# ярусы высокой опалубки: на стыке у обоих ярусов фланцы наружу — их стягивают зажимами; по всему стыку
# на фланце нижнего яруса — шип (гребень), снизу во фланце верхнего — паз по нему: стык садится в паз
TIER_F, TIER_T, TIER_TU = 4.5, 3.0, 4.0   # ширина полки за стенкой (дальше на ушках — щёки скоб); толщина полки нижнего и верхнего яруса, мм
TIER_K = TIER_F + TIER_T                  # снизу стенка нижнего яруса утолщается к фланцу под 45° — без поддержек
RIDGE_W, RIDGE_V, RIDGE_CL = 2.8, 1.0, 0.3   # шип: ширина, высота прямой части (дальше — скос 45° до острия), зазор
RIDGE_H = RIDGE_V + RIDGE_W / 2


def tier_count(H: float, tier_h: float) -> int:
    """Сколько ярусов: высокие тонкие стенки на принтере со столом, который ездит (A1, A1 mini),
    раскачиваются и к концу печати трескаются по слоям; низкие ярусы печатаются надёжно."""
    if not tier_h or H <= tier_h + 10:
        return 1
    return int(math.ceil(H / tier_h))


def _ridge(ci: CrossSection, wall: float, z0: float, half_w: float, v: float) -> Manifold:
    """Кольцевой гребень по середине фланца: прямая часть высотой v, сверху — скос 45° с обеих сторон до острия."""
    mid = wall + TIER_F / 2

    def ring(hw: float) -> CrossSection:
        return ci.offset(mid + hw, JoinType.Round, 2.0, 24) - ci.offset(mid - hw, JoinType.Round, 2.0, 24)
    parts = [Manifold.extrude(ring(half_w), v + 0.01).translate((0, 0, z0))]
    k, hw = 0, half_w - SUB
    while hw > 0.05:
        parts.append(Manifold.extrude(ring(hw), SUB + 0.01).translate((0, 0, z0 + v + k * SUB)))
        k, hw = k + 1, hw - SUB
    return Manifold.batch_boolean(parts, OpType.Add)


def _joint(ci: CrossSection, wall: float, zt: float) -> tuple[Manifold, Manifold, Manifold, Manifold]:
    """Стык ярусов на высоте zt для контура полости ci: (нижнему ярусу — утолщение и фланец, нижнему — шип,
    верхнему — фланец, из верхнего вырезать — паз). Нижний: стенка под 45° утолщается наружу до фланца TIER_F.
    Верхний: фланец печатается на столе, паз снизу — с крышей 45°, тоже без поддержек."""
    n = int(math.ceil(TIER_F / SUB))
    parts = []
    z0 = zt - TIER_K
    for k in range(n):
        w = wall + TIER_F * (k + 1) / n
        parts.append(Manifold.extrude(ci.offset(w, JoinType.Round, 2.0, 24) - ci, SUB + 0.01).translate((0, 0, z0 + k * SUB)))
    ring = ci.offset(wall + TIER_F, JoinType.Round, 2.0, 24) - ci
    parts.append(Manifold.extrude(ring, TIER_T).translate((0, 0, zt - TIER_T)))
    lower = Manifold.batch_boolean(parts, OpType.Add)
    ridge = _ridge(ci, wall, zt - 0.01, RIDGE_W / 2, RIDGE_V + 0.01)
    upper = Manifold.extrude(ring, TIER_TU).translate((0, 0, zt))
    groove = _ridge(ci, wall, zt - 0.5, RIDGE_W / 2 + RIDGE_CL, RIDGE_V + RIDGE_CL + 0.5)
    return lower, ridge, upper, groove


def _tiered(walls: Manifold, cuts: list[tuple[float, CrossSection, Optional[CrossSection]]], wall: float,
            locks: list[tuple[Manifold, Manifold]], holes, z_lo: float, z_hi: float) -> list[tuple[str, Manifold]]:
    """Делит стенки на ярусы по высотам cuts (z, контур полости там, ушки там), каждый ярус — на половины
    по x = 0 с шипом-пазом; на стыках ярусов — фланцы и кольцевой шип-паз (_joint); holes(z0, z1) — отверстия
    под болты. Возвращает [(имя, деталь)]."""
    big = 1e4
    zs = [z_lo - 1.0] + [c[0] for c in cuts] + [z_hi + 1.0]
    n = len(zs) - 1
    joints = [_joint(ci, wall, zt) for zt, ci, _ in cuts]
    tongue = Manifold.batch_boolean([a for a, _ in locks], OpType.Add) if locks else None
    groove = Manifold.batch_boolean([b for _, b in locks], OpType.Add) if locks else None
    side = [box(-big, 0, -big, big, -big, big), box(0, big, -big, big, -big, big)]
    out = []
    for k in range(n):
        za, zb = zs[k], zs[k + 1]
        slab = box(-big, big, -big, big, za, zb)
        tier = walls ^ slab
        if k < n - 1:
            tier = tier + joints[k][0]
        if k > 0:
            tier = tier + (joints[k - 1][2] ^ slab)
        halves = [tier ^ side[0], tier ^ side[1]]
        if tongue is not None:
            halves = [halves[0] + (tongue ^ slab), halves[1] - groove]
        if k < n - 1:                                   # шип стыка — поверх, чтобы паз шип-паза половин его не резал
            rid = [joints[k][1] ^ sd for sd in side]
            if tongue is not None:                      # не заходит в шип половины 1
                rid[1] = rid[1] - tongue
            halves = [h_ + r_ for h_, r_ in zip(halves, rid)]
        if k > 0:                                       # паз стыка — в последнюю очередь, сквозь шип половин
            halves = [h_ - joints[k - 1][3] for h_ in halves]
        hs = holes(max(za, 0.0), min(zb, z_hi))
        if hs:
            halves = [h_ - hs for h_ in halves]
        name = "Стенка" if n == 1 else f"Ярус {k + 1} из {n}" + (" (низ)" if k == 0 else " (верх)" if k == n - 1 else "")
        out += [(f"{name} — половина 1", halves[0]), (f"{name} — половина 2", halves[1])]
    return out


def _tier_steps(n: int, fastening: str) -> str:
    if n == 1:
        return ""
    hold = ("на стык ярусов с каждой стороны наденьте печатную скобу — половиной на нижний ярус, половиной на верхний"
            if fastening == "printed" else "стык ярусов стяните зажимами за полки или обмотайте малярным скотчем")
    return (f"; стенки из {n} ярусов: соберите каждый ярус отдельно и поставьте ярусы друг на друга — шип на полке "
            f"нижнего входит в паз верхнего по всему кругу; {hold}; стык снаружи промажьте пластилином")


def _fasten_step(fastening: str) -> str:
    if fastening == "printed":
        return (", на ушки снаружи наденьте печатные скобы до упора — выступы скобы войдут в канавки ушков "
                "(по 2 скобы на каждый стык половин)")
    return f", стяните {FASTEN_TXT[fastening]} за ушки" if fastening != "none" else ""


SUB = 0.25   # шаг скоса стенки по высоте, мм — не больше слоя печати, чтобы слайсер не видел уступов


def _morph(a: CrossSection, b: CrossSection, t: float, d: float) -> CrossSection:
    """Промежуточный контур между a (t=0) и b (t=1), если они отличаются не больше чем на d:
    растёт от a не больше t·d и убывает к b — шаг между соседними t не больше (Δt)·d."""
    u = a + b
    return (u ^ a.offset(t * d, JoinType.Round, 2.0, 12) ^ b.offset((1 - t) * d, JoinType.Round, 2.0, 12)).simplify(0.02)


def _chord(c: CrossSection, w: float = 0.2) -> CrossSection:
    """Часть контура на линии разреза x = 0 (узкая полоса шириной w)."""
    return c ^ CrossSection.square((w, 2e4), True)


def _split_plane(C: list[CrossSection]) -> tuple[bool, float, int]:
    """Где делить стенки на половины. Плоскость x = c (или y = c — тогда модель поворачивается на 90°)
    должна на каждой высоте пересекать контур полости ровно в двух местах и подальше от его краёв.
    Иначе у одной половины наверху (башня, шпиль не по центру основания) остаются отдельно стоящие
    тонкие полоски — при печати они раскачиваются и ломаются. Возвращает (повернуть, c, сколько слоёв плохо)."""
    uniq = []
    for c in C:
        if not uniq or uniq[-1] is not c:
            uniq.append(c)
    best = None
    for rot in (False, True):
        cs = [c.rotate(90) for c in uniq] if rot else uniq
        bs = [c.bounds() for c in cs]
        lo, hi = max(b[0] for b in bs), min(b[2] for b in bs)
        if hi - lo < 1.0:                            # одной плоскостью все слои не пересечь — ищем по всей ширине
            lo, hi = min(b[0] for b in bs), max(b[2] for b in bs)
        for x in np.linspace(lo, hi, 13)[1:-1]:
            bad = sum(1 for c in cs if len(_chord(c.translate((-x, 0))).decompose()) != 1)
            margin = min(min(x - b[0], b[2] - x) for b in bs)
            key = (bad, -round(margin, 1), rot, abs(x))
            if best is None or key < best[0]:
                best = (key, rot, float(x), bad)
    return best[1], best[2], best[3]


def wall_breaks(m: Manifold, step: float = 1.0, min_area: float = 2.0, min_run: float = 6.0) -> list[float]:
    """Высоты (мм от низа), где сечение детали распадается на несколько кусков подряд на min_run мм и больше:
    такие куски стоят отдельно и при печати высоких стенок ломаются (короткие разрывы — отверстия под болты)."""
    bb = m.bounding_box()
    hits, z = [], bb[2] + step / 2
    while z < bb[5]:
        if sum(1 for c in m.slice(z).decompose() if c.area() > min_area) > 1:
            hits.append(round(z - bb[2], 1))
        z += step
    out, run = [], []
    for zz in hits + [None]:
        if zz is not None and run and zz - run[-1] <= step + 1e-6:
            run.append(zz)
            continue
        if run and run[-1] - run[0] + step >= min_run:
            out.extend(run)
        run = [zz] if zz is not None else []
    return out


def contour_box(model_tm: trimesh.Trimesh, o: "SiliconeBoxOptions") -> MoldResult:
    model = centered(to_manifold(model_tm))
    h = model.bounding_box()[5]
    if o.over is None:
        o.over = auto_over(h)
    fill_h = h + o.over
    H = fill_h + WALL_ABOVE
    dz = 1.0 if H <= 120 else 2.0
    zs, C = _bands(model, h, H, dz, o.gap)
    # высокие стенки — ярусами; у каждого стыка контур постоянный, чтобы бортик нижнего яруса
    # охватывал низ верхнего
    n_tiers = tier_count(H, o.tier_h)
    cut_i = []
    for k in range(1, n_tiers):
        i = int(round(k * H / n_tiers / dz))
        lo, hi = max(0, i - int(math.ceil((TIER_K + 3) / dz))), min(len(C) - 1, i + int(math.ceil((TIER_TU + 3) / dz)))
        U = CrossSection.batch_boolean(C[lo:hi + 1], OpType.Add).simplify(0.05)
        C[lo:hi + 1] = [U] * (hi + 1 - lo)
        cut_i.append(i)
    if cut_i:
        C = _limit_45(C, dz)
    # линия разреза — через середину контура на всех высотах сразу, а не только у основания
    rot, xc, bad = _split_plane(C)
    if rot:
        model = model.rotate((0, 0, 90))
        C = [c.rotate(90) for c in C]
    model = model.translate((-xc, 0, 0))
    C = [c.translate((-xc, 0)) for c in C]
    x0, y0, _, x1, y1, h = model.bounding_box()
    groove_d, cl = (1.6 if o.with_base else 0.0), 0.25
    ear_w, ear_l = EARS[o.fastening]
    big = 1e4
    allsegs = []
    for i, (za, c) in enumerate(zip(zs, C)):
        top = min(za + dz, H)
        z0 = za - (groove_d if i == 0 else 0.0)
        outer = c.offset(o.wall, JoinType.Round, 2.0, 24)
        # переход к следующему слою — не ступенькой dz (слайсер видит плоский уступ и ставит поддержки),
        # а мелкими шагами ≤ SUB мм: настоящий скос 45°, печатается без поддержек
        segs = [(z0, top, c, outer)]
        nxt = C[i + 1] if i + 1 < len(C) else None
        if nxt is not None and top - za > dz - 1e-6 and (c - nxt).area() + (nxt - c).area() > 0.5:
            n = max(1, int(math.ceil(dz / SUB)))
            segs = [(z0, za + dz / n, c, outer)]
            for k in range(1, n):
                sc = _morph(c, nxt, k / n, dz)
                segs.append((za + k * dz / n, za + (k + 1) * dz / n, sc, sc.offset(o.wall, JoinType.Round, 2.0, 24)))
        allsegs.extend(segs)
    # ушки — по обе стороны стыка (x = 0). Внутренний край — от полости (ушко всегда срастается со стенкой
    # этой половины), внешний — ровный: на ear_l дальше самой широкой стенки на этой высоте и выше.
    # Край никогда не выходит наружу с высотой (печать без поддержек) и не уходит к основанию,
    # если модель кверху сужается: у башни ушки остаются у её стенки, а не висят пластинами в 5 см.
    chords = []
    for zb, zt, sc, ou in allsegs:
        ch_o, ch_c = _chord(ou), _chord(sc)
        bo = ch_o.bounds() if not ch_o.is_empty() else None
        bc = ch_c.bounds() if not ch_c.is_empty() else bo
        chords.append((bo, bc))
    edge = {1: [0.0] * len(allsegs), -1: [0.0] * len(allsegs)}
    run = {1: -big, -1: big}
    for j in range(len(allsegs) - 1, -1, -1):
        bo = chords[j][0]
        if bo is not None:
            run[1], run[-1] = max(run[1], bo[3]), min(run[-1], bo[1])
        edge[1][j], edge[-1][j] = run[1] + ear_l, run[-1] - ear_l
    pieces, locks, ear_cs = [], [], [None] * len(allsegs)
    for j, (zb, zt, sc, ou) in enumerate(allsegs):
        sec = ou - sc
        bo, bc = chords[j]
        if o.fastening != "none" and bc is not None:
            rects = CrossSection.batch_boolean(
                [CrossSection.square((2 * ear_w, edge[1][j] - bc[3] + 0.3)).translate((-ear_w, bc[3] - 0.3)),
                 CrossSection.square((2 * ear_w, bc[1] - edge[-1][j] + 0.3)).translate((-ear_w, edge[-1][j]))],
                OpType.Add)
            ears = rects - sc
            ear_cs[j] = ears
            if zb < 0:                               # в паз дна уходит только стенка, без ушек
                pieces.append(Manifold.extrude(sec, -zb + 0.01).translate((0, 0, zb)))
                zb = 0.0
            sec = sec + ears
        pieces.append(Manifold.extrude(sec, zt - zb + 0.01).translate((0, 0, zb)))
    if o.fastening != "none":                        # шип-паз по середине ушка; где край ушка сдвигается — сдвигается и шип
        has = [ch[1] is not None for ch in chords]
        for sy in (-1, 1):
            j0 = 0
            for j in range(1, len(allsegs) + 1):
                if j == len(allsegs) or has[j] != has[j0] or abs(edge[sy][j] - edge[sy][j0]) > 1e-6:
                    if has[j0]:
                        zb, zt = max(allsegs[j0][0], 0.0), allsegs[j - 1][1] + (0.01 if j == len(allsegs) else 0.02)
                        locks.append(_lock(edge[sy][j0] - sy * ear_l / 2, zb, zt))
                    j0 = j
    walls = Manifold.batch_boolean(pieces, OpType.Add)

    def seg_at(z: float) -> int:
        return next((k for k, s_ in enumerate(allsegs) if s_[0] <= z + 1e-6 < s_[1]), len(allsegs) - 1)

    def holes(za: float, zb: float) -> Optional[Manifold]:      # под болты — на ¼ и ¾ высоты яруса
        if o.fastening != "bolts":
            return None
        hs = []
        for zf in (0.25, 0.75):
            z = za + (zb - za) * zf
            j = seg_at(z)
            hs += [teardrop_x(1.75, -ear_w - 1, ear_w + 1, edge[sy][j] - sy * ear_l / 2, z) for sy in (-1, 1)]
        return Manifold.batch_boolean(hs, OpType.Add)

    cuts = [(zs[i], C[i], ear_cs[seg_at(zs[i])]) for i in cut_i]
    named = _tiered(walls, cuts, o.wall, locks, holes, -groove_d, H)
    ears_top = None
    if o.fastening != "none":                # где ушки и стенка на глубину вилки планки заглушки
        band = CrossSection.square((BAR_W + 1.0, 2 * big), True)
        near = [j for j, s_ in enumerate(allsegs) if s_[1] > H - FORK_D - 0.5]
        wb = [(allsegs[j][3] ^ band).bounds() for j in near]
        ears_top = {1: (max(edge[1][j] for j in near), max(b[3] for b in wb)),
                    -1: (min(edge[-1][j] for j in near), min(b[1] for b in wb))}
    plug = _with_plug(model, o, H, fill_h, ears_top, ear_w)
    clips = None
    if o.fastening == "printed":
        named, grid, n_clips, at = _with_printed_clips(named, [0.0] + [c[0] for c in cuts] + [H], ear_w,
                                                       lambda sy, z: edge[sy][seg_at(z)],
                                                       FORK_D + 1.0 if plug else 0.0)
        clips = (grid, n_clips, at)
    parts = [_part(nm, m) for nm, m in named]
    breaks = sorted({z for _, m in named for z in wall_breaks(m)})

    vol = sum(c.area() * max(0.0, min(dz, fill_h - za)) for za, c in zip(zs, C))
    cavity_cm3 = (vol - model.volume()) / 1000.0 - (plug[1] if plug else 0.0)
    iw, idp = (x1 - x0) + 2 * o.gap, (y1 - y0) + 2 * o.gap
    box_cm3 = (rrect(iw, idp, min(4.0, o.gap)).area() * fill_h - model.volume()) / 1000.0
    cb = C[0].bounds()
    fasten = _fasten_step(o.fastening)
    steps_place = ["Поставьте мастер-модель на ровную гладкую поверхность (стекло, пластик, ламинат) и приклейте "
                   "термоклеем, чтобы не всплыла",
                   "Поставьте вокруг половины стенок, вставив шип одной в паз другой" + fasten +
                   "; низ стенок промажьте пластилином или термоклеем, чтобы силикон не подтекал" + _tier_steps(n_tiers, o.fastening)]
    if o.with_base:
        foot = C[0]
        plate = Manifold.extrude(foot.offset(o.wall + 6.0, JoinType.Round, 2.0, 24), o.base).translate((0, 0, -o.base))
        slot = Manifold.extrude(foot.offset(o.wall + cl, JoinType.Round, 2.0, 24) - foot.offset(-cl, JoinType.Round, 2.0, 24),
                                groove_d + 0.01).translate((0, 0, -groove_d))
        plate -= slot
        mp = model.project()
        if mp.area() > 1:
            plate -= Manifold.extrude(mp.offset(0.6, JoinType.Round, 2.0, 24) - mp.offset(-0.6, JoinType.Round, 2.0, 24),
                                      0.5).translate((0, 0, -0.45))
        parts.insert(0, _part("Дно опалубки", plate))
        steps_place = ["Приклейте мастер-модель к дну по отметке (термоклей или двусторонний скотч)",
                       "Вставьте половины стенок в паз дна, шип одной — в паз другой" + fasten + _tier_steps(n_tiers, o.fastening)]
    if plug:
        parts.append(plug[0])
        steps_place.append(plug[2])
    if clips:
        parts.append(_part(f"Скобы — {clips[1]} шт.", clips[0]))
    extra = {"tiers": n_tiers, "plug_gap_mm": o.plug_gap if plug else 0, "clips": clips[1] if clips else 0, "box_silicone_g": round(box_cm3 * o.density, 0),
             "saved_pct": round(max(0.0, (1 - cavity_cm3 / box_cm3)) * 100) if box_cm3 > 0 else 0}
    res = _silicone_result(o, cavity_cm3, [cb[2] - cb[0], cb[3] - cb[1]], H, fill_h, parts, steps_place, extra)
    res.info["wall_breaks_mm"] = breaks[:5]
    if clips:
        res.assembly["clips"] = clips[2]
    if plug:
        res.warnings += plug[3]
    if breaks:
        res.warnings.append(f"Стенка на высоте {breaks[0]:.0f}–{breaks[-1]:.0f} мм разделена на отдельные куски: "
                            "сложная форма в плане. Лучше выбрать «прямоугольный короб» — он печатается надёжнее")
    return res


# ------------------------------------------------------------------ разъёмная форма
@dataclass
class TwoPartOptions:
    wall: float = 10.0               # толщина формы вокруг модели
    split: Optional[float] = None    # высота разъёма от низа модели, мм (горизонтальный разъём); None — авто
    axis: str = "auto"               # направление разъёма: auto — с наименьшими поднутрениями; z — горизонтальный;
                                     # vertical — вертикальный (x или y, что лучше)
    sprue_d: float = 6.0             # диаметр литника
    vents: bool = True               # воздушники от верхних точек модели
    keys: bool = True                # замки-полусферы
    bolts: bool = False              # отверстия под болты M4 (обычно хватает резинок или струбцин)
    clearance: float = 0.25          # зазор в замках
    density: float = 1.20            # плотность заливки, г/см³


def widest_split(model: Manifold, h: float) -> float:
    """Высота с наибольшей площадью горизонтального сечения — по ней разъём даёт меньше всего поднутрений."""
    best_z, best_a = h / 2, -1.0
    for z in np.linspace(h * 0.06, h * 0.94, 45):
        a = model.slice(float(z)).area()
        if a > best_a + 1e-6:
            best_z, best_a = float(z), a
    return best_z


def undercut_area(tm: trimesh.Trimesh, split: float) -> float:
    """Площадь поверхности, «прячущейся» за жёсткой формой: снизу от разъёма — грани, смотрящие вверх,
    сверху — смотрящие вниз (на изделии). Такие места не дадут вынуть отливку. Возвращает см²."""
    c = tm.triangles_center[:, 2]
    nz = tm.face_normals[:, 2]
    a = tm.area_faces
    bad = ((c < split - 0.3) & (nz > 0.15)) | ((c > split + 0.3) & (nz < -0.15))
    return float(a[bad].sum()) / 100.0


def _peaks(tm: trimesh.Trimesh, split: float, cells: int = 4) -> list[np.ndarray]:
    """Локальные вершины модели (кандидаты для литника и воздушников), сверху вниз."""
    v = tm.vertices
    lo, hi = v[:, :2].min(0), v[:, :2].max(0)
    span = np.maximum(hi - lo, 1e-6)
    ij = np.minimum(((v[:, :2] - lo) / span * cells).astype(int), cells - 1)
    best: dict[tuple[int, int], np.ndarray] = {}
    for k, (i, j) in enumerate(map(tuple, ij)):
        if (i, j) not in best or v[k, 2] > best[(i, j)][2]:
            best[(i, j)] = v[k]
    out = []
    for (i, j), p in best.items():
        nb = [best.get((i + di, j + dj)) for di in (-1, 0, 1) for dj in (-1, 0, 1) if (di or dj)]
        if p[2] > split + 2 and all(q is None or q[2] <= p[2] + 1e-6 for q in nb):
            out.append(p)
    return sorted(out, key=lambda p: -p[2])


# направления разъёма: поворот модели, после которого плоскость разъёма горизонтальна (ось → z),
# матрица этого поворота и куда после него смотрит «верх» модели (для литника)
SPLIT_AXES = {
    "z": ((0, 0, 0), np.eye(3), np.array([0.0, 0.0, 1.0]), "horizontal"),
    "x": ((0, 90, 0), np.array([[0, 0, 1], [0, 1, 0], [-1, 0, 0]], float), np.array([1.0, 0.0, 0.0]), "vertical"),
    "y": ((-90, 0, 0), np.array([[1, 0, 0], [0, 0, 1], [0, -1, 0]], float), np.array([0.0, 1.0, 0.0]), "vertical"),
}


def _oriented(model: Manifold, axis: str) -> tuple[Manifold, np.ndarray, np.ndarray]:
    """Модель в системе, где разъём горизонтален; возвращает (модель, матрица, сдвиг) для пересчёта точек."""
    rot, R, _, _ = SPLIT_AXES[axis]
    m = model.rotate(rot) if axis != "z" else model
    bb = m.bounding_box()
    shift = np.array([-(bb[0] + bb[3]) / 2, -(bb[1] + bb[4]) / 2, -bb[2]])
    return m.translate(tuple(shift)), R, shift


def _choose_axis(model: Manifold, o: "TwoPartOptions") -> tuple[str, float, float, dict[str, float]]:
    """Перебор направлений: для каждого — разъём по самому широкому сечению и площадь поднутрений.
    Горизонтальный предпочитаем при почти равных поднутрениях (его проще заливать)."""
    want = o.axis if o.axis in SPLIT_AXES else "auto"
    cands = ["z"] if (want == "z" or o.split is not None) else (["x", "y"] if want == "vertical"
                                                                 else [want] if want in ("x", "y") else ["z", "x", "y"])
    scores: dict[str, float] = {}
    best: Optional[tuple[str, float, float]] = None
    for ax in cands:
        m, _, _ = _oriented(model, ax)
        h = m.bounding_box()[5]
        sp = float(o.split) if (o.split is not None and ax == "z") else widest_split(m, h)
        sp = min(max(sp, 1.0), h - 1.0)
        und = undercut_area(to_trimesh(m), sp)
        scores[ax] = round(und, 2)
        if best is None or und < best[2] - max(0.3, best[2] * 0.15):
            best = (ax, sp, und)
    assert best is not None
    return best[0], best[1], best[2], scores


def two_part(model_tm: trimesh.Trimesh, o: TwoPartOptions | None = None) -> MoldResult:
    o = o or TwoPartOptions()
    model0 = centered(to_manifold(model_tm))
    tm0 = to_trimesh(model0)
    h0 = model0.bounding_box()[5]
    axis, split, und, scores = _choose_axis(model0, o)
    model, R, shift = _oriented(model0, axis)
    up = SPLIT_AXES[axis][2]                           # «верх» модели в системе формы
    k_up = int(np.argmax(np.abs(up)))
    to_mold = lambda pt: R @ np.asarray(pt, float) + shift   # noqa: E731
    x0, y0, _, x1, y1, h = model.bounding_box()
    W, D = (x1 - x0) + 2 * o.wall, (y1 - y0) + 2 * o.wall
    z_lo, z_hi = -o.wall, h + o.wall
    block = Manifold.extrude(rrect(W, D, 3.0), z_hi - z_lo).translate((0, 0, z_lo))
    cav = block - model
    lim_hi = np.array([W / 2, D / 2, z_hi])

    # литник с воронкой — от самой высокой точки модели (как её будут заливать), воздушники — от других вершин
    peaks = _peaks(tm0, split if axis == "z" else h0 * 0.45)
    top0 = peaks[0] if peaks else tm0.vertices[np.argmax(tm0.vertices[:, 2])]
    sr = o.sprue_d / 2
    names = "xyz"

    vmold = tm0.vertices @ R.T + shift

    def entry(p0: np.ndarray) -> np.ndarray:
        """Точка входа канала в системе формы. При вертикальном разъёме канал кладём прямо на линию разъёма
        (половина канала в каждой половине формы — легко вынуть и почистить), если верх модели её пересекает."""
        pt = to_mold(p0)
        if k_up == 2:
            return pt
        near = vmold[(np.abs(vmold[:, k_up] - pt[k_up]) < 1.5) & (np.linalg.norm(vmold[:, :2] - pt[:2], axis=1) < 25)]
        if len(near) and near[:, 2].min() <= split <= near[:, 2].max():
            on = near[np.argmin(np.abs(near[:, 2] - split))]
            pt = np.array([on[0], on[1], split])
        return pt

    def channel(pt: np.ndarray, r: float) -> Manifold:
        a0, a1 = pt[k_up] - 1.0, lim_hi[k_up] + 1.0
        q = [pt[t] for t in range(3) if t != k_up]
        return rod(names[k_up], r, float(a0), float(a1), float(q[0]), float(q[1]))

    tp = entry(top0)
    channels = channel(tp, sr)
    cone = Manifold.cylinder(6.0, sr, sr * 2.2, 48)
    if k_up == 0:
        funnel = cone.rotate((0, 90, 0)).translate((lim_hi[0] - 5.99, float(tp[1]), float(tp[2])))
    elif k_up == 1:
        funnel = cone.rotate((-90, 0, 0)).translate((float(tp[0]), lim_hi[1] - 5.99, float(tp[2])))
    else:
        funnel = cone.translate((float(tp[0]), float(tp[1]), z_hi - 5.99))
    channels += funnel
    vents = []
    if o.vents:
        for pk in peaks[1:]:
            if np.linalg.norm(pk[:2] - top0[:2]) > 8 and len(vents) < 4:
                vents.append(pk)
                channels += channel(entry(pk), 1.0)
    cav -= channels

    big = 10 * (W + D + h)
    bottom = cav ^ box(-big, big, -big, big, -big, split)
    upper = cav ^ box(-big, big, -big, big, split, big)

    # замки по углам: полусферы на нижней половине, гнёзда в верхней
    kx, ky = W / 2 - o.wall / 2, D / 2 - o.wall / 2
    if o.keys and o.wall >= 7:
        kr = min(4.0, o.wall / 2 - 1.0)
        for sx in (-1, 1):
            for sy in (-1, 1):
                sph = Manifold.sphere(kr, 32).translate((sx * kx, sy * ky, split))
                bottom += sph ^ box(-big, big, -big, big, split - 0.3, big)       # чуть утоплена — срастается с формой
                upper -= Manifold.sphere(kr + o.clearance, 32).translate((sx * kx, sy * ky, split))
    # болты M4 насквозь: посередине длинных сторон
    bolt_txt = ""
    if o.bolts and o.wall >= 8:
        n = 0
        for sx in ((-0.25, 0.25) if W > 60 else (0.0,)):
            for sy in (-1, 1):
                hole = rod("z", 2.2, z_lo - 1, z_hi + 1, sx * W, sy * ky)
                bottom -= hole
                upper -= hole
                n += 1
        L = int(math.ceil((z_hi - z_lo + 8) / 5) * 5)
        bolt_txt = (f"{n} болта M4×{L} с гайками" if L <= 60 else f"{n} шпильки M4 длиной {L} мм с гайками") + \
            " — или просто струбцины / резинки"
    # пазы для разъёма отвёрткой — на двух торцах по линии разъёма (не там, где выходит литник)
    for sgn in (-1, 1):
        if k_up == 0:
            notch = box(-5, 5, sgn * D / 2 - 3, sgn * D / 2 + 3, split - 1.0, split + 1.0)
        else:
            notch = box(sgn * W / 2 - 3, sgn * W / 2 + 3, -5, 5, split - 1.0, split + 1.0)
        bottom -= notch
        upper -= notch
    # верхняя половина печатается разъёмом вверх — полость открыта, поддержки внутри не нужны
    upper = upper.rotate((180, 0, 0))

    total = float(tm0.area) / 100.0
    warnings = []
    if und > max(0.5, total * 0.02):
        warnings.append(f"Поднутрения {und:.1f} см² ({und / total * 100:.0f}% поверхности) при лучшем направлении разъёма: "
                        "отливка может застрять в жёсткой форме. Для такой модели лучше силиконовая форма.")
    vertical = SPLIT_AXES[axis][3] == "vertical"
    desc = (f"вертикальный, поперёк оси {axis.upper()} — модель режется вдоль высоты" if vertical
            else f"горизонтальный, на высоте {split:.1f} мм")
    vol_cm3 = model.volume() / 1000.0
    info = {
        "split_mm": round(split, 1),
        "split_auto": o.split is None,
        "split_axis": axis,
        "split_desc": desc,
        "undercut_by_axis": scores,
        "mold_mm": [round(W, 1), round(D, 1), round(z_hi - z_lo, 1)],
        "cast_cm3": round(vol_cm3, 1),
        "cast_g": round(vol_cm3 * o.density, 0),
        "cast_g_with_reserve": round(vol_cm3 * o.density * 1.15, 0),
        "undercut_cm2": round(und, 1),
        "vents": len(vents),
        "bolts": bolt_txt,
        "steps": [
            "Напечатайте обе половины (они уже лежат полостью вверх)",
            "Обработайте полость разделителем (вазелин, воск или спрей-разделитель)",
            "Сложите половины по замкам и стяните " + ("болтами, резинками или струбцинами" if bolt_txt
                                                       else "резинками, струбцинами или прищепками"),
            ("Поставьте форму воронкой вверх (модель стоит вертикально) и заливайте" if vertical else "Заливайте") +
            (f" через воронку литника до появления материала в воздушниках ({len(vents)} шт.)" if vents
             else " через воронку литника медленно, постукивая по форме, чтобы вышел воздух"),
            "После застывания разнимите форму отвёрткой через пазы по линии разъёма и срежьте литник",
        ],
    }
    parts = [_part("Форма — половина 1" if vertical else "Форма — низ", bottom),
             _part("Форма — половина 2" if vertical else "Форма — верх", upper)]
    return MoldResult("two_part", parts, info, warnings)


def size_warnings(model_tm: trimesh.Trimesh) -> list[str]:
    """Подозрительно маленькая или плоская модель — частая ошибка единиц (файл в сантиметрах/метрах/дюймах)."""
    ext = [float(v) for v in model_tm.extents]
    txt = " × ".join(f"{v:.1f}" for v in ext)
    if max(ext) < 10:
        return [f"Модель очень маленькая: {txt} мм. Если в жизни она больше — файл, скорее всего, сохранён "
                "в сантиметрах или метрах: увеличьте её в «Подготовке» (масштаб ×10 или ×1000) и сделайте опалубку заново."]
    if min(ext) < 1.0:
        return [f"Модель почти плоская: {txt} мм — проверьте масштаб и толщину."]
    return []


def make_mold(model_tm: trimesh.Trimesh, kind: str, options: dict[str, Any] | None = None) -> MoldResult:
    res = _make_mold(model_tm, kind, options)
    res.warnings = size_warnings(model_tm) + res.warnings
    return res


def _make_mold(model_tm: trimesh.Trimesh, kind: str, options: dict[str, Any] | None = None) -> MoldResult:
    options = dict(options or {})
    mat = options.pop("material", None)
    if mat in CAST_MATERIALS:
        options["density"] = CAST_MATERIALS[mat][1]
    if kind == "silicone_box":
        fields_ = SiliconeBoxOptions.__dataclass_fields__
        return silicone_box(model_tm, SiliconeBoxOptions(**{k: v for k, v in options.items() if k in fields_}))
    if kind == "two_part":
        fields_ = TwoPartOptions.__dataclass_fields__
        o = {k: v for k, v in options.items() if k in fields_}
        if o.get("split") in ("", "auto"):
            o["split"] = None
        return two_part(model_tm, TwoPartOptions(**o))
    raise ValueError(f"Неизвестный тип опалубки: {kind}")


__all__ = ["CAST_MATERIALS", "SiliconeBoxOptions", "TwoPartOptions", "MoldResult", "make_mold",
           "silicone_box", "two_part", "to_3mf", "asdict"]
