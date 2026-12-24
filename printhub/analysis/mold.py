"""Опалубки и формы для литья по 3D-модели.

Два режима:
  * ``silicone_box`` — опалубка под силикон вокруг мастер-модели: дно с отметкой, куда ставить модель,
    и две половины стенок, которые стягиваются болтами M3. Считает объём и массу силикона.
  * ``two_part`` — пластиковая форма для литья из двух половин: в неё сразу льют воск, мыло, гипс, бетон, смолу.
    Блок — габарит модели плюс стенка; шов там, где отливка выходит без зацепов (или заданный); по шву рамка
    «выступ — паз» и/или штырьки; воронка на макушке (или в заданных точках), воздушники в «куполах» полости,
    выемки для разъёма, канавки под резинки, поправка на усадку материала, по желанию — держатель фитиля.

Результат — 3MF, где каждая деталь отдельным объектом уже разложена на столе для печати
(обе половины формы стыком и полостью вверх, без поддержек).
"""
from __future__ import annotations

import io
import math
import zipfile
from dataclasses import asdict, dataclass, field, replace
from typing import Any, Optional
from xml.sax.saxutils import quoteattr

import numpy as np
import trimesh
from manifold3d import CrossSection, FillRule, JoinType, Manifold, Mesh, OpType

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
    man = Manifold(mesh)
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
    print_mesh: Optional[trimesh.Trimesh] = None   # как ставить на стол, если не так, как в сборе (вверх ногами, с опорой)

    @property
    def printable(self) -> trimesh.Trimesh:
        """Сетка для печати: перевёрнутая и с опорой, если так задано, иначе — как в сборе."""
        return self.print_mesh if self.print_mesh is not None else self.mesh

    def copy(self) -> "MoldPart":
        return MoldPart(self.name, self.mesh.copy(), list(self.size_mm), self.overhang_cm2, list(self.overhang_z),
                        None if self.print_mesh is None else self.print_mesh.copy())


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


def _part(name: str, m: Manifold, print_m: Optional[Manifold] = None) -> MoldPart:
    # убрать вырожденные (нулевой площади) треугольники, которые оставляют булевы операции:
    # иначе после записи в файл они схлопываются и слайсер/проверка видят «незамкнутую» деталь
    m = m.simplify(1e-3)
    t = to_trimesh(m)
    pm = print_m.simplify(1e-3) if print_m is not None else None
    ov, zs = print_overhang(pm if pm is not None else m)
    pt = to_trimesh(pm) if pm is not None else None
    return MoldPart(name, t, [round(float(v), 1) for v in (pt if pt is not None else t).extents], ov, zs, pt)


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
        ext = p.printable.extents
        if ext[0] > ext[1] + 1 and ext[0] > bed[0] * 0.5:        # длинной стороной вдоль Y — так больше влезает в ряд
            p.printable.apply_transform(trimesh.transformations.rotation_matrix(math.pi / 2, (0, 0, 1)))
    order = sorted(parts, key=lambda p: -p.printable.extents[1])
    rows, row, w = [], [], 0.0
    for p in order:
        pw = p.printable.extents[0]
        if row and w + gap + pw > bed[0]:
            rows.append(row)
            row, w = [], 0.0
        w += (gap if row else 0.0) + pw
        row.append(p)
    if row:
        rows.append(row)
    placed, y = {}, 0.0
    total_d = sum(max(p.printable.extents[1] for p in r) for r in rows) + gap * (len(rows) - 1)
    for r in rows:
        d = max(p.printable.extents[1] for p in r)
        rw = sum(p.printable.extents[0] for p in r) + gap * (len(r) - 1)
        x = -rw / 2
        for p in r:
            lo, hi = p.printable.bounds
            cy = total_d / 2 - y - d / 2
            p.printable.apply_translation((x - lo[0], cy - (lo[1] + hi[1]) / 2, -lo[2]))
            placed[id(p)] = (x + (hi[0] - lo[0]) / 2, cy)
            x += (hi[0] - lo[0]) + gap
        y += d + gap
    return [(p, placed[id(p)]) for p in parts]


def to_3mf(parts: list[MoldPart], title: str, bed_center: tuple[float, float] = (128.0, 128.0)) -> bytes:
    """3MF по базовой спецификации: каждая деталь — отдельный объект, разложены на столе."""
    layout(parts)
    objs, items = [], []
    for i, p in enumerate(parts, start=1):
        v = "".join(f'<vertex x="{a:.5f}" y="{b:.5f}" z="{c:.5f}"/>' for a, b, c in p.printable.vertices)
        t = "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in p.printable.faces)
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
    parts, n_sup = _print_poses(named, Manifold.extrude(inner, H + groove_d + 1.0).translate((0, 0, -groove_d)))
    if clips:
        parts.append(_part(f"Скобы — {clips[1]} шт.", clips[0]))
    extra = {"model_cm3": round(model.volume() / 1000.0, 1), "tiers": n_tiers, "plug_gap_mm": o.plug_gap if plug else 0, "clips": clips[1] if clips else 0}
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
        res.assembly.update(model=to_trimesh(model), fill_h=fill_h)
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
    res.assembly.update(model=to_trimesh(model), fill_h=fill_h)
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
            ", мастер-модель — отдельно" +
            ("; верхние ярусы уже лежат вверх ногами — паз стыка сверху, выходит ровным" if n_walls > 2 else ""),
            *(["Срежьте опору у деталей «с опорой» — пластину и два ребра: она нужна только затем, чтобы высокая "
               "узкая деталь не качалась на столе во время печати"] if any("с опорой" in p.name for p in parts) else []),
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
    part = _part("Заглушка полости", plug, plug.rotate((180, 0, 0)))    # печать планкой на столе, без поддержек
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
    return CrossSection(outer, FillRule.NonZero) if outer else cs


def _simplify_keep(cs: CrossSection, eps: float) -> CrossSection:
    """simplify, который не стирает мелкий контур целиком: сечение кончика шпиля или антенны — доли миллиметра,
    simplify(eps) превращает его в пустоту, и над моделью полость опалубки пропадает."""
    s = cs.simplify(eps)
    return cs if s.is_empty() and not cs.is_empty() else s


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
    raw = [_simplify_keep(CrossSection.batch_boolean(raw[max(0, i - k): i + k + 1], OpType.Add), 0.05)
           for i in range(len(raw))]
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
    Верхний печатается вверх ногами: паз — сверху, над фланцем стенка утолщается под 45°, как у нижнего."""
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
    # верхний ярус печатается вверх ногами: над его фланцем стенка тоже сходит на нет под 45° — фланец не висит
    up = [Manifold.extrude(ring, TIER_TU).translate((0, 0, zt))]
    for k in range(n):
        w = wall + TIER_F * (n - k) / n
        up.append(Manifold.extrude(ci.offset(w, JoinType.Round, 2.0, 24) - ci, SUB + 0.01).translate((0, 0, zt + TIER_TU + k * SUB)))
    upper = Manifold.batch_boolean(up, OpType.Add)
    groove = _ridge(ci, wall, zt - 0.5, RIDGE_W / 2 + RIDGE_CL, RIDGE_V + RIDGE_CL + 0.5)
    return lower, ridge, upper, groove


PLATE_T, FIN_T = 2.0, 2.0          # опора верхнего яруса: толщина пластины и рёбер, мм


def _flip_with_support(m: Manifold, cavity: Manifold) -> tuple[Manifold, bool]:
    """Ярус выше первого — для печати вверх ногами: паз стыка ярусов оказывается сверху и выходит ровным.
    Высокую узкую деталь (полутруба вокруг головы фигурки) на столе A1 раскачивает — ей опора: пластина
    во всю ширину детали (кроме проёма внутри стенки) и два ребра под 45° от пластины к стенке.
    cavity — полость опалубки в сборе (туда не должны заходить рёбра). Возвращает (деталь для печати, с опорой ли)."""
    p, cav = m.rotate((180, 0, 0)), cavity.rotate((180, 0, 0))
    z0 = p.bounding_box()[2]
    p, cav = p.translate((0, 0, -z0)), cav.translate((0, 0, -z0))
    x0, y0, _, x1, y1, H = p.bounding_box()
    foot = p.slice(0.3)
    if foot.is_empty():
        return p, False
    fb = foot.bounds()
    if H <= 1.4 * min(fb[2] - fb[0], fb[3] - fb[1]) and foot.area() >= 0.15 * (x1 - x0) * (y1 - y0):
        return p, False                                 # стоит устойчиво и так
    a = -1.0 if (x0 + x1) / 2 < 0 else 1.0              # в какую сторону от шва (x = 0) лежит половина
    ext = -x0 if a < 0 else x1
    M = min(35.0, max(15.0, 0.24 * H))
    far = a * (ext + M)
    plate2d = rrect(abs(far), (y1 - y0) + 2 * M, 8.0).translate((far / 2, (y0 + y1) / 2))
    plate2d = plate2d ^ CrossSection.square((abs(far), 1e4)).translate((min(0.0, far), -5e3))   # не за шов
    inner = cav.slice(0.3)                              # проём внутри стенки — пластина его не закрывает
    if not inner.is_empty():
        plate2d = plate2d - inner
    support = [Manifold.extrude(plate2d, PLATE_T)]
    fpts = np.vstack([np.asarray(q, float) for q in foot.to_polygons()])
    for sy in (-1.0, 1.0):
        d = np.array([a, sy]) / math.sqrt(2)
        p0 = fpts[np.argmax(fpts @ d)]
        pc = np.array([far - a * 4.0, (y1 + M - 4.0) if sy > 0 else (y0 - M + 4.0)])
        L = float(np.linalg.norm(pc - p0))
        hf = min(L, 0.8 * H)
        top = p.slice(hf)
        pt = np.vstack([np.asarray(q, float) for q in top.to_polygons()]) if not top.is_empty() else None
        p_top = pt[np.argmax(pt @ d)] if pt is not None else p0
        t = (pc - p0) / max(L, 1e-6)
        nrm = np.array([-t[1], t[0]]) * FIN_T / 2
        pts = []
        for q, z in ((p0, 0.0), (pc, 0.0), (pc, PLATE_T), (p_top, hf)):
            pts += [(q[0] + nrm[0], q[1] + nrm[1], z), (q[0] - nrm[0], q[1] - nrm[1], z)]
        support.append(Manifold.hull_points(pts))
    sup = Manifold.batch_boolean(support, OpType.Add) - cav
    return p + sup, True


def _print_poses(named: list[tuple[str, Manifold]], cavity: Manifold) -> tuple[list[MoldPart], int]:
    """Детали опалубки: в сборе (для проверок и 3D) и как их ставить на стол. Ярусы выше первого печатаются
    вверх ногами, высокие узкие — с опорой. Возвращает (детали, сколько с опорой)."""
    import re as _re
    parts, n_sup = [], 0
    for nm, m in named:
        mt = _re.match(r"Ярус (\d+) из (\d+)", nm)
        if mt and int(mt.group(1)) > 1:
            pm, sup = _flip_with_support(m, cavity)
            n_sup += sup
            parts.append(_part(nm + (" (с опорой, печать вверх ногами)" if sup else " (печать вверх ногами)"), m, pm))
        else:
            parts.append(_part(nm, m))
    return parts, n_sup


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
        if sec.is_empty():             # выдавливание пустого сечения портит всё объединение стенок
            continue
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
    cavity = Manifold.batch_boolean([Manifold.extrude(sc, zt - zb + 0.01).translate((0, 0, zb))
                                     for zb, zt, sc, _ou in allsegs], OpType.Add)
    parts, n_sup = _print_poses(named, cavity)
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
    extra = {"model_cm3": round(model.volume() / 1000.0, 1), "tiers": n_tiers, "plug_gap_mm": o.plug_gap if plug else 0, "clips": clips[1] if clips else 0, "box_silicone_g": round(box_cm3 * o.density, 0),
             "saved_pct": round(max(0.0, (1 - cavity_cm3 / box_cm3)) * 100) if box_cm3 > 0 else 0}
    res = _silicone_result(o, cavity_cm3, [cb[2] - cb[0], cb[3] - cb[1]], H, fill_h, parts, steps_place, extra)
    res.info["wall_breaks_mm"] = breaks[:5]
    if clips:
        res.assembly["clips"] = clips[2]
    res.assembly.update(model=to_trimesh(model), fill_h=fill_h)
    if plug:
        res.warnings += plug[3]
    if breaks:
        res.warnings.append(f"Стенка на высоте {breaks[0]:.0f}–{breaks[-1]:.0f} мм разделена на отдельные куски: "
                            "сложная форма в плане. Лучше выбрать «прямоугольный короб» — он печатается надёжнее")
    return res


# ------------------------------------------------------------------ пластиковая форма для литья
# Жёсткая печатная форма из двух половин: заливают воск, мыло, гипс, бетон, смолу прямо в неё.
# Блок = габарит модели + стенка; шов — вертикальная (или горизонтальная) плоскость через модель там, где отливка
# выходит без зацепов; по шву рамка «выступ — паз» (не даёт материалу протечь) и/или штырьки; сверху воронка
# заливки, в «куполах» полости — воздушники; по бокам выемки для разъёма, снаружи канавки под резинки.
# Половины печатаются стыком вверх: полость открыта кверху, поддержки не нужны.

SHRINKAGE = {"wax": 1.0, "concrete": 0.5, "epoxy": 0.2, "polyurethane": 0.3}   # усадка при застывании, %
HOT_MATERIALS = {"wax", "soap", "epoxy", "polyurethane"}   # греются выше 60 °C — форму печатать из PETG
AXIS_INDEX = {"x": 0, "y": 1, "z": 2}
SEAM_RIDGE_W, SEAM_RIDGE_H, SEAM_RIDGE_GAP = 1.6, 1.5, 1.0     # выступ рамки: ширина, высота, отступ от края полости, мм
SEAM_PIN_R, SEAM_PIN_H = 2.0, 3.5                          # штырьки
GROOVE_D = 1.6                                   # глубина канавки под резинку (V 90°: ширина — вдвое больше)


@dataclass
class TwoPartOptions:
    wall: float = 4.0                # стенка: от модели до наружной грани, мм (под бетон — от 4)
    shape: str = "contour"           # contour — по форме модели (меньше пластика, ушки под стяжки); box — блок под резинки
    axis: str = "auto"               # шов: auto; x / y — вертикальный, поперёк оси; z — горизонтальный; vertical — x или y
    offset: Optional[float] = None   # плоскость шва вдоль её оси, мм от центра модели (для z — от низа); None — авто
    split: Optional[float] = None    # старое имя: высота горизонтального разъёма от низа модели
    sprue_points: Optional[list] = None   # [[x, y], …] куда лить, мм от центра модели; None — авто, на макушке
    funnel_d: float = 18.0           # ширина воронки снаружи формы
    sprue_d: float = 6.0             # отверстие воронки в полость
    flare: float = 2.0               # как раскрывается воронка: 1 — прямой конус, больше — узкая почти до верха
    vent_d: float = 2.5              # воздушники в «куполах» полости, где иначе останется пузырь; 0 — без них
    vents: bool = True               # старое: False — без воздушников
    lock: str = "tongue"             # tongue — выступ и паз по рамке; pins — штырьки; both — оба; none
    keys: bool = True                # старое: False — без замков
    bolts: bool = False              # старое, не используется: половины стягивают резинками
    clearance: float = 0.3           # зазор в замках, мм
    pry: bool = True                 # выемки для разъёма по бокам шва
    bands: bool = True               # канавки под резинки снаружи
    chamfer: float = 1.0             # фаска по наружным кромкам
    shrinkage: Optional[float] = None   # усадка материала, %; None — по материалу
    material: str = ""               # чем заливают (ключ CAST_MATERIALS): усадка, вес, советы
    density: float = 1.20            # плотность заливки, г/см³
    wick: bool = False               # свеча: отверстие под фитиль в дне и держатель фитиля на воронке
    wick_d: float = 2.0              # толщина фитиля, мм


def chamfered_box(x0: float, x1: float, y0: float, y1: float, z0: float, z1: float, c: float) -> Manifold:
    if c <= 0:
        return box(x0, x1, y0, y1, z0, z1)
    return Manifold.batch_hull([box(x0 + c, x1 - c, y0 + c, y1 - c, z0, z1), box(x0, x1, y0 + c, y1 - c, z0 + c, z1 - c),
                                box(x0 + c, x1 - c, y0, y1, z0 + c, z1 - c)])


# повороты: ось шва → z (чтобы взять сечение по шву) и обратно
_TO_Z = {"x": (0, -90, 0), "y": (90, 0, 0), "z": (0, 0, 0)}
_FROM_Z = {"x": (0, 90, 0), "y": (-90, 0, 0), "z": (0, 0, 0)}
# укладка половин стыком вверх: «+» — половина по положительную сторону шва, «−» — по отрицательную
_PRINT_ROT = {("x", 1): (0, 90, 0), ("x", -1): (0, -90, 0), ("y", 1): (-90, 0, 0), ("y", -1): (90, 0, 0),
              ("z", 1): (180, 0, 0), ("z", -1): (0, 0, 0)}


def _rot(m: Manifold, r: tuple[float, float, float]) -> Manifold:
    return m if not any(r) else m.rotate(r)


def undercut_by_offset(tm: trimesh.Trimesh, axis: str, offsets: np.ndarray, tol_deg: float = 1.0) -> np.ndarray:
    """Площадь зацепов (см²) для каждого положения шва: грань по одну сторону от шва, повёрнутая к нему,
    прячется за своей половиной формы — половина не снимется. Грани у самого шва не считаются."""
    i = AXIS_INDEX[axis]
    p = tm.triangles_center[:, i]
    nz = tm.face_normals[:, i]
    a = tm.area_faces
    s = math.sin(math.radians(tol_deg))
    out = []
    for c in offsets:
        bad = ((p > c + 0.5) & (nz < -s)) | ((p < c - 0.5) & (nz > s))
        out.append(a[bad].sum() / 100.0)
    return np.array(out)


def choose_seam(tm: trimesh.Trimesh, o: TwoPartOptions) -> tuple[str, float, float, dict[str, float]]:
    """Ось и положение шва. Авто: перебор вертикальных швов (поперёк X и Y) и горизонтального, у каждого —
    положение с наименьшими зацепами (при равных — ближе к середине модели). Горизонтальный берём, только
    если он заметно лучше: в вертикальную форму проще заливать. Возвращает (ось, координата, зацепы, по осям)."""
    want = o.axis if o.axis in ("x", "y", "z", "vertical") else "auto"
    if o.split is not None and want in ("auto", "z"):
        want = "z"
    cands = {"auto": ["y", "x", "z"], "vertical": ["y", "x"]}.get(want, [want])
    lo, hi = tm.bounds
    ext = hi - lo
    if ext[0] < ext[1] and cands[:2] == ["y", "x"]:          # шов вдоль длинной стороны — первым кандидатом
        cands[:2] = ["x", "y"]
    best: Optional[tuple[str, float, float]] = None
    scores: dict[str, float] = {}
    for ax in cands:
        i = AXIS_INDEX[ax]
        mid = (lo[i] + hi[i]) / 2
        fixed = o.split if (ax == "z" and o.split is not None) else o.offset
        if fixed is not None:
            c = float(fixed) if ax == "z" else mid + float(fixed)
            c = min(max(c, lo[i] + 0.5), hi[i] - 0.5)
            und = float(undercut_by_offset(tm, ax, np.array([c]))[0])
        else:
            cs = np.linspace(lo[i] + ext[i] * 0.06, hi[i] - ext[i] * 0.06, 41)
            u = undercut_by_offset(tm, ax, cs)
            ok = u <= u.min() + max(0.05, u.min() * 0.05)
            c = float(cs[ok][np.argmin(np.abs(cs[ok] - mid))])
            und = float(u[ok].min())
        scores[ax] = round(und, 2)
        if best is None:
            best = (ax, c, und)
        else:
            margin = max(0.3, best[2] * 0.15) * (3 if ax == "z" and want == "auto" else 1)
            if und < best[2] - margin:
                best = (ax, c, und)
    assert best is not None
    return best[0], best[1], best[2], scores


def heightmap(tm: trimesh.Trimesh, cell: float) -> tuple[np.ndarray, np.ndarray, float]:
    """Верх модели сверху вниз: наибольшая высота в каждой клетке сетки (−inf, где модели нет)."""
    v, f = trimesh.remesh.subdivide_to_size(tm.vertices, tm.faces, max_edge=cell * 0.7, max_iter=8)
    lo = tm.bounds[0][:2]
    n = np.ceil((tm.bounds[1][:2] - lo) / cell).astype(int) + 1
    ij = np.minimum(((v[:, :2] - lo) / cell).astype(int), n - 1)
    H = np.full((n[1], n[0]), -np.inf)
    np.maximum.at(H, (ij[:, 1], ij[:, 0]), v[:, 2])
    return H, lo, cell


def top_at(H: np.ndarray, lo: np.ndarray, cell: float, x: float, y: float, r: float = 0.0) -> Optional[float]:
    """Высота верха модели в точке (x, y) — наибольшая в круге радиуса r."""
    i0, i1 = int((y - r - lo[1]) // cell), int((y + r - lo[1]) // cell)
    j0, j1 = int((x - r - lo[0]) // cell), int((x + r - lo[0]) // cell)
    sub = H[max(0, i0):max(0, i1 + 1), max(0, j0):max(0, j1 + 1)]
    if sub.size == 0 or not np.isfinite(sub).any():
        return None
    return float(sub[np.isfinite(sub)].max())


def air_traps(H: np.ndarray, lo: np.ndarray, cell: float, height: float) -> list[tuple[float, float, float]]:
    """«Купола» полости — местные вершины верха модели, заметно (на 5 % высоты) выше окрестности:
    под ними остаётся воздух, если там нет воронки или воздушника. Сверху вниз: [(x, y, z)]."""
    from scipy import ndimage
    fin = np.isfinite(H)
    Hf = np.where(fin, H, -1e9)
    peak = fin & (Hf >= ndimage.maximum_filter(Hf, size=3, mode="constant", cval=-1e9) - 1e-6)
    lab, n = ndimage.label(peak, structure=np.ones((3, 3)))
    out = []
    for k in range(1, n + 1):
        reg = lab == k
        top = Hf[reg].max()
        ring = ndimage.binary_dilation(reg, iterations=3) & ~reg & fin
        if not ring.any() or top - Hf[ring].min() < 0.05 * height:
            continue
        yy, xx = np.nonzero(reg)
        out.append((float(lo[0] + (xx.mean() + 0.5) * cell), float(lo[1] + (yy.mean() + 0.5) * cell), float(top)))
    return sorted(out, key=lambda p: -p[2])


def _channel(x: float, y: float, z0: float, z1: float, r0: float, r1: float, flare: float,
             axis: str, c: float) -> Manifold:
    """Вертикальный канал от полости (z0, радиус r0) к верху формы (z1, радиус r1) с раскрытием t^flare.
    Если канал не на шве — сечение «капля» острым краем к шву: в половине, лежащей стыком вверх,
    канал горизонтален и свод 45° печатается без поддержек."""
    zs = np.linspace(z0, z1, 12 if r1 > r0 + 0.5 else 2)
    rs = r0 + (r1 - r0) * ((zs - z0) / max(z1 - z0, 1e-6)) ** max(flare, 1.0)
    prof = [(0.0, z0)] + [(float(r), float(z)) for r, z in zip(rs, zs)] + [(0.0, z1)]
    ch = Manifold.revolve(CrossSection([prof]), 48).translate((x, y, 0))
    if axis == "z":
        return ch
    i = AXIS_INDEX[axis]
    side = (x, y)[i] - c
    if abs(side) < r0 * 0.3:
        return ch
    tip = np.zeros(3)
    tip[i] = -math.copysign(1.0, side)                     # к шву
    segs = []
    for (za, ra), (zb, rb) in zip(zip(zs[:-1], rs[:-1]), zip(zs[1:], rs[1:])):
        pts = []
        for z, r in ((za, ra), (zb, rb)):
            for t in np.linspace(0, 2 * math.pi, 16, endpoint=False):
                pts.append((x + r * math.cos(t), y + r * math.sin(t), z))
            pts.append(tuple(np.array([x, y, z]) + tip * r * math.sqrt(2)))
        segs.append(Manifold.hull_points(pts))
    drop = Manifold.batch_boolean(segs, OpType.Add)
    big = 1e4
    lim = [(-big, big)] * 3
    lim[i] = (c, big) if side > 0 else (-big, c)             # «капля» не переходит шов
    own = box(lim[0][0], lim[0][1], lim[1][0], lim[1][1], lim[2][0], lim[2][1])
    return ch + (drop ^ own)


def _seam_ring(model: Manifold, axis: str, c: float, a_in: float, width: float, clip: CrossSection) -> CrossSection:
    """Рамка вокруг сечения модели плоскостью шва (в координатах «шов → z»)."""
    sec = _rot(model, _TO_Z[axis]).slice(c)
    outer = sec.offset(a_in + width, JoinType.Round, 2.0, 32)
    inner = sec.offset(a_in, JoinType.Round, 2.0, 32)
    return (outer - inner) ^ clip


def _plane_rect(axis: str, bounds: tuple[float, float, float, float, float, float], inset: float) -> CrossSection:
    """Прямоугольник грани шва в координатах «шов → z», с отступом от краёв."""
    x0, y0, z0, x1, y1, z1 = bounds
    b = _rot(box(x0 + inset, x1 - inset, y0 + inset, y1 - inset, z0 + inset, z1 - inset), _TO_Z[axis]).bounding_box()
    return CrossSection.square((b[3] - b[0], b[4] - b[1])).translate((b[0], b[1]))


def _plane_slab(cs: CrossSection, axis: str, z0: float, z1: float) -> Manifold:
    """2D-фигура в плоскости шва, выдавленная вдоль оси шва от z0 до z1, — в координатах формы."""
    return _rot(Manifold.extrude(cs, z1 - z0).translate((0, 0, z0)), _FROM_Z[axis])


def _v_groove(ax: int, at: float, bounds: tuple[float, float, float, float, float, float], d: float) -> Manifold:
    """Кольцевая V-канавка под резинку вокруг блока поперёк оси ax на координате at. Стенки под 45°:
    на любой грани (и на той, что лежит на столе) печатается без мостов и поддержек."""
    lo, hi = bounds[:3], bounds[3:]

    def slab(a0: float, a1: float, inset: float, pad: float = 0.0) -> Manifold:
        l = [a0 if i == ax else v + inset - pad for i, v in enumerate(lo)]
        h = [a1 if i == ax else v - inset + pad for i, v in enumerate(hi)]
        return box(l[0], h[0], l[1], h[1], l[2], h[2])
    zone = slab(at - d - 0.01, at + d + 0.01, 0.0, pad=5.0)
    core = Manifold.batch_hull([slab(at - 0.01, at + 0.01, d), slab(at - d - 0.02, at - d, 0.0),
                                slab(at + d, at + d + 0.02, 0.0)])
    return zone - core


def band_length_hint(perimeter: float) -> str:
    rest = int(round(perimeter * 0.6 / 5) * 5)
    return f"резинки длиной около {rest} мм в покое (обхват формы по канавке — {perimeter:.0f} мм)"


EAR_R, EAR_OUT, EAR_IN, EAR_HOLE, EAR_T = 5.0, 6.0, 12.0, 2.3, 3.0   # ушки: радиус, вылет, вглубь, отверстие, толщина


def _assembled_z(axis: str, px: float, py: float) -> Optional[float]:
    """Высота в сборе для точки плоскости шва (координаты «шов → z»)."""
    return -py if axis == "y" else -px if axis == "x" else None


def _ear_spots(seam: CrossSection, axis: str, zmin: float, zmax: float, n_hint: int = 0
               ) -> list[tuple[np.ndarray, np.ndarray]]:
    """Где поставить ушки по краю фланца: равномерно по периметру, не у воронки сверху и не у дна
    (форма стоит на дне ровно). Возвращает [(точка края, наружная нормаль)]."""
    polys = [np.asarray(p, float) for p in seam.to_polygons()]
    if not polys:
        return []
    poly = max(polys, key=lambda p: abs(0.5 * np.sum(p[:, 0] * np.roll(p[:, 1], -1) - np.roll(p[:, 0], -1) * p[:, 1])))
    area = 0.5 * np.sum(poly[:, 0] * np.roll(poly[:, 1], -1) - np.roll(poly[:, 0], -1) * poly[:, 1])
    seg = np.roll(poly, -1, axis=0) - poly
    L = np.linalg.norm(seg, axis=1)
    per = float(L.sum())
    n = n_hint or int(min(8, max(4, round(per / 70))))
    # точки через ~2 мм по периметру
    pts, nrm, s_at = [], [], []
    acc = 0.0
    for p, d, l in zip(poly, seg, L):
        if l < 1e-9:
            continue
        t = d / l
        out = np.array([t[1], -t[0]]) if area > 0 else np.array([-t[1], t[0]])   # наружу для обхода против часовой
        k = max(1, int(l // 2))
        for j in range(k):
            pts.append(p + d * j / k)
            nrm.append(out)
            s_at.append(acc + l * j / k)
        acc += l
    pts, nrm, s_at = np.array(pts), np.array(nrm), np.array(s_at)
    ok = np.ones(len(pts), bool)
    if axis != "z":
        zz = np.array([_assembled_z(axis, p[0], p[1]) for p in pts])
        ok = (zz > zmin + EAR_R + 4) & (zz < zmax - EAR_R - 4)
    if not ok.any():
        return []
    idx = np.nonzero(ok)[0]
    out = []
    for i in range(n):                       # равномерно по длине среди разрешённых мест
        target = (i + 0.5) / n * per
        j = idx[np.argmin(np.abs(((s_at[idx] - target + per / 2) % per) - per / 2))]
        if all(np.linalg.norm(pts[j] - q[0]) > 2.5 * EAR_R for q in out):
            out.append((pts[j], nrm[j]))
    return out


def _contour_bodies(model: Manifold, bosses: Manifold, axis: str, c: float, W: float, zmin: float, zmax: float,
                    dz: float = 1.0) -> tuple[Manifold, Manifold, CrossSection, list[tuple[float, float]]]:
    """Половины формы «по форме модели»: каждая — слоями от шва вглубь, контур слоя = силуэт модели
    в слое (± стенка по глубине) плюс стенка W, плюс утолщения вокруг воронок. По шву — общий фланец
    с ушками под стяжки. Переходы между слоями не круче 45° от стола: половина печатается стыком вверх
    без поддержек. Возвращает (половина «+», половина «−», контур грани шва, центры ушек)."""
    rot = _TO_Z[axis]
    m, b = _rot(model, rot), _rot(bosses, rot)
    bbm, bbb = m.bounding_box(), (b.bounding_box() if not b.is_empty() else m.bounding_box())
    big = 1e4
    nW = max(1, int(round(W / dz)))
    layers: dict[int, list[CrossSection]] = {}
    for s in (1, -1):
        depth = (max(bbm[5], bbb[5]) - c) if s > 0 else (c - min(bbm[2], bbb[2]))
        K = max(2, int(math.ceil((depth + W) / dz)) + 1)
        fm, fb = [], []
        for k in range(K):
            d0, d1 = k * dz, (k + 1) * dz
            z0, z1 = (c + d0, c + d1) if s > 0 else (c - d1, c - d0)
            sl = box(-big, big, -big, big, z0 - 1e-3, z1 + 1e-3)
            a, q = m ^ sl, b ^ sl
            fm.append(a.project() if not a.is_empty() else CrossSection())
            fb.append(q.project() if not q.is_empty() else CrossSection())
        O = []
        for k in range(K):
            near = [f for f in fm[max(0, k - nW): k + nW + 1] if not f.is_empty()]
            u = CrossSection.batch_boolean(near, OpType.Add) if near else CrossSection()
            o_k = u.offset(W, JoinType.Round, 2.0, 24) if not u.is_empty() else CrossSection()
            O.append((o_k + fb[k]).simplify(0.05))
        layers[s] = O
    seam = _outer_only((layers[1][0] + layers[-1][0]).simplify(0.05))
    spots = _ear_spots(seam, axis, zmin, zmax)
    # ушки — в слоях фланца; внутрь корпуса уходят на EAR_IN, чтобы их подпорка под 37° (сужение слоёв
    # вглубь) оставалась сцеплённой с корпусом и не повисала островком там, где корпус к глубине сужается
    ears = [CrossSection.batch_hull([CrossSection.circle(EAR_R, 32).translate(tuple(p_ + nv * EAR_OUT)),
                                     CrossSection.circle(EAR_R, 32).translate(tuple(p_ - nv * EAR_IN))])
            for p_, nv in spots]
    flange = CrossSection.batch_boolean([seam] + ears, OpType.Add) if ears else seam
    step = dz * 0.75                                    # склон ~37° — с запасом к 45°, на ступеньках слоёв тоже
    solids = {}
    for s in (1, -1):
        O = _limit_45([(o + flange if k * dz < EAR_T else o) for k, o in enumerate(layers[s])], step)
        segs = []
        for k in range(len(O)):
            a = O[k]
            nxt = O[k + 1] if k + 1 < len(O) else None
            parts = [(0.0, 1.0, a)]
            if nxt is not None and (a - nxt).area() + (nxt - a).area() > 0.5:
                n = max(1, int(math.ceil(dz / SUB)))
                parts = [(0.0, 1.0 / n, a)] + [(j / n, (j + 1) / n, _morph(a, nxt, j / n, step)) for j in range(1, n)]
            for t0, t1, cs in parts:
                if cs.is_empty():
                    continue
                d0, d1 = (k + t0) * dz, (k + t1) * dz + 0.01
                z0, z1 = (c + d0, c + d1) if s > 0 else (c - d1, c - d0)
                segs.append(Manifold.extrude(cs, z1 - z0).translate((0, 0, z0)))
        body = Manifold.batch_boolean(segs, OpType.Add)
        body = body ^ (box(-big, big, -big, big, c, big) if s > 0 else box(-big, big, -big, big, -big, c))
        solids[s] = _rot(body, _FROM_Z[axis]) ^ box(-big, big, -big, big, zmin, zmax)
    holes = [(float(p_[0] + nv[0] * EAR_OUT), float(p_[1] + nv[1] * EAR_OUT)) for p_, nv in spots]
    return solids[1], solids[-1], flange, holes


def wick_holder(r_out: float, wick_d: float) -> Manifold:
    """Держатель фитиля: шайба с перекладиной поверх воронки. Фитиль продевают в ушко у края
    и сдвигают по прорези к центру — там он зажат и стоит по оси отливки."""
    t = 2.0
    disc = Manifold.cylinder(t, r_out + 4, r_out + 4, 64)
    hole = Manifold.cylinder(t + 2, r_out, r_out, 64).translate((0, 0, -1))
    bar = box(-r_out - 1, r_out + 1, -3.0, 3.0, 0, t)
    holder = (disc - hole) + bar
    slot_w = max(0.4, wick_d * 0.7)
    holder -= box(-r_out * 0.6, 0, -slot_w / 2, slot_w / 2, -1, t + 1)
    holder -= Manifold.cylinder(t + 2, wick_d * 0.45, wick_d * 0.45, 32).translate((0, 0, -1))
    holder -= Manifold.cylinder(t + 2, wick_d / 2 + 0.8, wick_d / 2 + 0.8, 32).translate((-r_out * 0.6, 0, -1))
    return holder


def two_part(model_tm: trimesh.Trimesh, o: TwoPartOptions | None = None) -> MoldResult:
    o = o or TwoPartOptions()
    shrink = float(o.shrinkage) if o.shrinkage is not None else SHRINKAGE.get(o.material, 0.0)
    model = centered(to_manifold(model_tm))
    cast_cm3 = model.volume() / 1000.0
    if shrink:
        k = 1 + shrink / 100.0
        model = model.scale((k, k, k))
    else:
        k = 1.0
    tm = to_trimesh(model)
    x0, y0, _, x1, y1, h = model.bounding_box()
    if k != 1.0:                       # точки и сдвиг заданы по модели без усадки — в координаты увеличенной полости
        o = replace(o, offset=None if o.offset is None else o.offset * k, split=None if o.split is None else o.split * k,
                    sprue_points=None if not o.sprue_points else [[float(a) * k, float(b) * k] for a, b, *_ in o.sprue_points])
    axis, c, und, scores = choose_seam(tm, o)
    ia = AXIS_INDEX[axis]
    W = max(1.5, float(o.wall))
    lock = o.lock if o.keys else "none"
    warnings: list[str] = []

    cell = max(0.8, max(x1 - x0, y1 - y0) / 80)
    H, hlo, _ = heightmap(tm, cell)
    rh, ro = o.sprue_d / 2, max(o.funnel_d, o.sprue_d) / 2
    top = h + max(W, min(ro, 12.0))                         # над макушкой место под воронку
    bot = -W
    bx0, bx1, by0, by1 = x0 - W, x1 + W, y0 - W, y1 + W
    contour = o.shape != "box"
    bosses: list[Manifold] = []                             # утолщения вокруг воронок и воздушников (форма по форме)

    # куда лить: заданные точки или макушка — лучше на шве (канал делится между половинами, легко чистить)
    pts: list[tuple[float, float, float]] = []
    if o.sprue_points:
        for p in list(o.sprue_points)[:4]:
            x, y = float(p[0]), float(p[1])
            z = top_at(H, hlo, cell, x, y, rh)
            if z is None:
                warnings.append(f"Точка заливки ({x:.0f}; {y:.0f}) мм не над моделью — перенесите её на модель")
                continue
            pts.append((x, y, z))
    if not pts:
        v = tm.vertices
        on = v[np.abs(v[:, ia] - c) < max(rh * 0.5, 1.0)] if axis != "z" else v
        cand = on if len(on) and on[:, 2].max() >= h * 0.85 else v
        crown = cand[cand[:, 2] >= cand[:, 2].max() - 0.5]          # плоская макушка — в её середину, не на край
        p = crown[np.argmin(np.linalg.norm(crown[:, :2] - crown[:, :2].mean(0), axis=1))]
        x, y = float(p[0]), float(p[1])
        if axis != "z" and len(on) and on[:, 2].max() >= h * 0.85:
            x, y = (c, y) if axis == "x" else (x, c)
        pts.append((float(x), float(y), top_at(H, hlo, cell, x, y, rh) or float(p[2])))
    channels = []
    for x, y, z in pts:
        room = min(x - bx0, bx1 - x, y - by0, by1 - y) - 1.0
        r_top = max(rh, min(ro, room))
        if r_top < ro - 0.5:
            warnings.append("Воронка не помещается у края формы — она сужена; сдвиньте точку заливки к центру")
        channels.append(_channel(x, y, z - 0.6, top + 0.5, rh, r_top, o.flare, axis, c))
        bosses.append(_channel(x, y, z - 1.0, top, rh + W, r_top + W, o.flare, "z", 0.0))
    if len(pts) > 1 and any(math.hypot(a[0] - b[0], a[1] - b[1]) < 2 * ro for a, b in
                            ((pts[i], pts[j]) for i in range(len(pts)) for j in range(i + 1, len(pts)))):
        warnings.append("Воронки стоят слишком близко и сливаются — разнесите точки заливки")
    # воздушники в «куполах», которые не накрыты воронкой
    traps = [t for t in air_traps(H, hlo, cell, h)
             if all(math.hypot(t[0] - p[0], t[1] - p[1]) > rh + 1.0 for p in pts)]
    vent_d = o.vent_d if o.vents else 0.0
    vents = []
    if vent_d > 0:
        for t in traps[:4]:
            vents.append(t)
            channels.append(_channel(t[0], t[1], t[2] - 0.6, top + 0.5, vent_d / 2, vent_d / 2, 1.0, axis, c))
            bosses.append(_channel(t[0], t[1], t[2] - 1.0, top, vent_d / 2 + W * 0.75, vent_d / 2 + W * 0.75, 1.0, "z", 0.0))
    elif traps:
        where = "«куполом» полости" if len(traps) == 1 else f"{len(traps)} «куполами» полости"
        warnings.append(f"Под {where} останется воздух: включите воздушники или поставьте туда точку заливки")
    if o.wick:
        wx, wy, _ = pts[0]
        channels.append(_channel(wx, wy, bot - 1.0, 0.6, o.wick_d / 2 + 0.3, o.wick_d / 2 + 0.3, 1.0, axis, c))

    chan = Manifold.batch_boolean(channels, OpType.Add)
    big = 10 * (bx1 - bx0 + by1 - by0 + top - bot)
    bounds = (bx0, by0, bot, bx1, by1, top)
    block_cm3 = (bx1 - bx0) * (by1 - by0) * (top - bot) / 1000.0
    ear_holes: list[tuple[float, float]] = []
    if contour:
        body_pos, body_neg, seam_face, ear_holes = _contour_bodies(
            model, Manifold.batch_boolean(bosses, OpType.Add), axis, c, W, bot, top)
        pour_cm3 = (model.volume() + (chan ^ (body_pos + body_neg)).volume()) / 1000.0
        half_pos = body_pos - model - chan
        half_neg = body_neg - model - chan
    else:
        block = chamfered_box(bx0, bx1, by0, by1, bot, top, min(o.chamfer, W * 0.6))
        cav = block - model - chan
        pour_cm3 = (block.volume() - cav.volume()) / 1000.0
        lim_pos = [(-big, big)] * 3
        lim_neg = [(-big, big)] * 3
        lim_pos[ia], lim_neg[ia] = (c, big), (-big, c)
        half_pos = cav ^ box(*lim_pos[0], *lim_pos[1], *lim_pos[2])
        half_neg = cav ^ box(*lim_neg[0], *lim_neg[1], *lim_neg[2])
        seam_face = _plane_rect(axis, bounds, 0.0)

    # замки: рамка «выступ — паз» вокруг полости и/или штырьки по углам; выступ — на «+», паз — в «−»
    lock_txt = []
    if lock in ("tongue", "both"):
        clip = seam_face.offset(-1.0, JoinType.Round, 2.0, 16)
        a_in = min(SEAM_RIDGE_GAP, max(0.6, W * 0.3))
        ring = _seam_ring(model, axis, c, a_in, SEAM_RIDGE_W, clip)
        if ring.area() > 1.0:
            ridge = _plane_slab(ring, axis, c - SEAM_RIDGE_H, c + 0.4) - model
            groove = _plane_slab(ring.offset(o.clearance, JoinType.Round, 2.0, 16), axis,
                                 c - SEAM_RIDGE_H - o.clearance, c + 0.01) - model
            if axis == "z":                                  # для горизонтального шва выступ — снизу вверх
                ridge = _plane_slab(ring, axis, c - 0.4, c + SEAM_RIDGE_H) - model
                groove = _plane_slab(ring.offset(o.clearance, JoinType.Round, 2.0, 16), axis,
                                     c - 0.01, c + SEAM_RIDGE_H + o.clearance) - model
                half_neg += ridge
                half_pos -= groove
            else:
                half_pos += ridge
                half_neg -= groove
            lock_txt.append("рамка «выступ — паз» по шву")
    if lock in ("pins", "both"):
        keep_out = _rot(model, _TO_Z[axis]).slice(c).offset(SEAM_PIN_R + 1.2, JoinType.Round, 2.0, 16)
        cands = [np.asarray(q, float) for poly in seam_face.offset(-(SEAM_PIN_R + 2.2), JoinType.Miter, 2.0, 8).to_polygons()
                 for q in poly]
        cands = [q for q in cands if (keep_out ^ CrossSection.circle(SEAM_PIN_R, 24).translate(tuple(q))).area() < 0.01
                 and all(math.hypot(q[0] - e[0], q[1] - e[1]) > SEAM_PIN_R + EAR_HOLE + 3 for e in ear_holes)]
        chosen: list[np.ndarray] = []
        while cands and len(chosen) < 4:               # каждый следующий — подальше от уже выбранных
            q = max(cands, key=lambda q: min((np.linalg.norm(q - r) for r in chosen), default=np.linalg.norm(q)))
            if chosen and min(np.linalg.norm(q - r) for r in chosen) < 15:
                break
            chosen.append(q)
        n_pins = 0
        for px, py in chosen:
            pin2d = CrossSection.circle(SEAM_PIN_R, 32).translate((px, py))
            hole2d = CrossSection.circle(SEAM_PIN_R + o.clearance, 32).translate((px, py))
            if axis == "z":
                half_neg += _plane_slab(pin2d, axis, c - 0.4, c + SEAM_PIN_H)
                half_pos -= _plane_slab(hole2d, axis, c - 0.01, c + SEAM_PIN_H + o.clearance)
            else:
                half_pos += _plane_slab(pin2d, axis, c - SEAM_PIN_H, c + 0.4)
                half_neg -= _plane_slab(hole2d, axis, c - SEAM_PIN_H - o.clearance, c + 0.01)
            n_pins += 1
        if n_pins:
            lock_txt.append(f"{n_pins} штырька" if n_pins < 5 else f"{n_pins} штырьков")

    # канавки под резинки: вокруг формы по горизонтали (для горизонтального шва — через верх и низ)
    grooves_z: list[float] = []
    band_hint = ""
    gd = min(GROOVE_D, W * 0.4)
    if o.bands and not contour:
        Hm = top - bot
        if axis == "z":
            span = bx1 - bx0
            for gx in (bx0 + span * 0.25, bx1 - span * 0.25):
                g = _v_groove(0, gx, (bx0, by0, bot, bx1, by1, top), gd)
                half_pos -= g
                half_neg -= g
            per = 2 * ((by1 - by0 - 2 * gd) + (Hm - 2 * gd))
        else:
            n = max(2, int(round(Hm / 45)))
            grooves_z = [bot + Hm * (i + 0.5) / n for i in range(n)]
            for gz in grooves_z:
                g = _v_groove(2, gz, (bx0, by0, bot, bx1, by1, top), gd)
                half_pos -= g
                half_neg -= g
            per = 2 * ((bx1 - bx0 - 2 * gd) + (by1 - by0 - 2 * gd))
        band_hint = band_length_hint(per)
    for ex, ey in ear_holes:                        # ушки: сквозные отверстия под стяжку или болт M4
        hole = _plane_slab(CrossSection.circle(EAR_HOLE, 32).translate((ex, ey)), axis, c - 60, c + 60)
        half_pos -= hole
        half_neg -= hole
    # выемки для разъёма: по шву на двух боковых гранях, между канавками
    if o.pry and not contour:
        dep = min(2.5, W * 0.6)
        side_ax = 0 if axis in ("y", "z") else 1
        zn = c
        if axis != "z":
            v = tm.vertices
            near = v[np.abs(v[:, ia] - c) < 4.0]
            lo_s, hi_s = (bx0, bx1) if side_ax == 0 else (by0, by1)
            best_m = -1e9
            for z in np.linspace(bot + 8, top - 8, 25):
                if any(abs(z - gz) < 6 + GROOVE_D + 1 for gz in grooves_z):
                    continue
                sl = near[np.abs(near[:, 2] - z) < 6.5][:, side_ax]
                m_ = min(sl.min() - lo_s, hi_s - sl.max()) if len(sl) else W * 10
                if m_ > best_m + 0.2:
                    best_m, zn = m_, float(z)
        for sgn in (-1, 1):
            lo_, hi_ = [-big] * 3, [big] * 3
            if side_ax == 0:
                edge = bx0 if sgn < 0 else bx1
                lo_[0], hi_[0] = (edge - 1, edge + dep) if sgn < 0 else (edge - dep, edge + 1)
            else:
                edge = by0 if sgn < 0 else by1
                lo_[1], hi_[1] = (edge - 1, edge + dep) if sgn < 0 else (edge - dep, edge + 1)
            lo_[ia], hi_[ia] = c - 3.0, c + 3.0
            lo_[2], hi_[2] = (zn - 6.0, zn + 6.0) if axis != "z" else (c - 3.0, c + 3.0)
            if axis == "z":
                lo_[1], hi_[1] = -6.0, 6.0
            notch = box(lo_[0], hi_[0], lo_[1], hi_[1], lo_[2], hi_[2])
            half_pos -= notch
            half_neg -= notch

    half_pos -= chan
    half_neg -= chan

    # отливка не выйдет, если полость прячется за половиной формы
    total = float(tm.area) / 100.0
    if und > max(0.5, total * 0.02):
        warnings.append(f"Зацепы {und:.1f} см² ({und / total * 100:.0f}% поверхности): отливка может застрять "
                        "в жёсткой форме. Поверните модель, сдвиньте шов или возьмите силиконовую форму.")
    hot = o.material in HOT_MATERIALS
    pos_rot, neg_rot = _PRINT_ROT[(axis, 1)], _PRINT_ROT[(axis, -1)]
    if axis == "z":
        names = ("Форма — верх", "Форма — низ")
    else:
        names = ("Форма — половина А", "Форма — половина Б")
    parts = [_part(names[0], _rot(half_pos, pos_rot)), _part(names[1], _rot(half_neg, neg_rot))]
    assembly = {"model": tm, "parts": [(names[0], to_trimesh(half_pos)), (names[1], to_trimesh(half_neg))],
                "pull": [list(np.eye(3)[ia]), list(-np.eye(3)[ia])]}
    if o.wick:
        holder = wick_holder(max(ro, rh + 2), o.wick_d)
        parts.append(_part("Держатель фитиля", holder))
        assembly["parts"].append(("Держатель фитиля", to_trimesh(holder.translate((pts[0][0], pts[0][1], top)))))
        assembly["pull"].append([0.0, 0.0, 1.0])
    vertical = axis != "z"
    desc = (f"вертикальный, поперёк оси {axis.upper()}" if vertical else f"горизонтальный, на высоте {c:.1f} мм")
    steps = [
        "Напечатайте половины" + (" из PETG: PLA размягчается около 60 °C" if hot else " (PLA подойдёт)") +
        " — они уже лежат стыком вверх, полостью кверху: поддержки не нужны. Полость — слоем 0.1 мм и тоньше: "
        "отливка повторит каждый слой",
        "Обработайте полость разделителем (вазелин, воск, спрей-разделитель)" +
        ("" if o.material != "wax" else "; для свечи — силиконовый спрей или мыльный раствор"),
        (f"Сложите половины по замку и стяните через ушки ({len(ear_holes)} шт.) стяжками-хомутами или болтами M4"
         if ear_holes else "Сложите половины по замку и стяните резинками или струбцинами") if contour
        else "Сложите половины по замку и наденьте резинки в канавки снаружи" if o.bands
        else "Сложите половины по замку и стяните резинками или струбцинами",
    ]
    if o.wick:
        steps.append("Протяните фитиль снизу через отверстие в дне и сверху через держатель на воронке; "
                     "сдвиньте его по прорези к центру — он встанет натянутым по оси")
    steps.append("Поставьте форму воронкой вверх и лейте тонкой струёй до края воронки" +
                 (f"; воздушники ({len(vents)} шт.) должны заполниться" if vents else ""))
    steps.append("Когда застынет: " + ("снимите стяжки, разведите половины за ушки" if contour
                                         else "снимите резинки, разведите половины за выемки по бокам") +
                 " и срежьте литник")
    info = {
        "shape": "contour" if contour else "box",
        "plastic_cm3": round((half_pos.volume() + half_neg.volume()) / 1000.0, 1),
        "block_plastic_cm3": round(block_cm3 - pour_cm3, 1),
        "ears": len(ear_holes),
        "split_mm": round(c, 1),
        "split_auto": o.offset is None and o.split is None,
        "split_axis": axis,
        "split_desc": desc,
        "undercut_by_axis": scores,
        "undercut_cm2": round(und, 2),
        "mold_mm": [round(bx1 - bx0, 1), round(by1 - by0, 1), round(top - bot, 1)],
        "cast_cm3": round(cast_cm3, 1),
        "cast_g": round(cast_cm3 * o.density, 0),
        "pour_cm3": round(pour_cm3, 1),
        "pour_g": round(pour_cm3 * o.density, 0),
        "cast_g_with_reserve": round(pour_cm3 * o.density * 1.1, 0),
        "shrinkage_pct": shrink,
        "wall_mm": W,
        "lock": ", ".join(lock_txt) or "без замков",
        "sprues": [[round(p[0], 1), round(p[1], 1)] for p in pts],
        "vents": len(vents),
        "air_traps": [[round(t[0], 1), round(t[1], 1), round(t[2], 1)] for t in traps],
        "bands": band_hint,
        "petg": hot,
        "bolts": "",
        "parts_count": len(parts),
        "steps": steps,
    }
    res = MoldResult("two_part", parts, info, warnings)
    res.assembly = assembly
    return res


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


def rotated(model_tm: trimesh.Trimesh, rot: Any) -> trimesh.Trimesh:
    """Модель, повёрнутая на углы (°) вокруг X, потом Y, потом Z — так её поворачивает и 3D-просмотр."""
    rx, ry, rz = (float(v) for v in (list(rot) + [0, 0, 0])[:3])
    if not (rx or ry or rz):
        return model_tm
    R = trimesh.transformations.euler_matrix(math.radians(rx), math.radians(ry), math.radians(rz), "sxyz")
    return model_tm.copy().apply_transform(R)


def _make_mold(model_tm: trimesh.Trimesh, kind: str, options: dict[str, Any] | None = None) -> MoldResult:
    options = dict(options or {})
    rot = options.pop("rotate", None)
    if rot:
        model_tm = rotated(model_tm, rot)
    mat = options.pop("material", None)
    if mat in CAST_MATERIALS:
        options["density"] = CAST_MATERIALS[mat][1]
        if kind == "two_part":
            options["material"] = mat
    if kind == "silicone_box":
        fields_ = SiliconeBoxOptions.__dataclass_fields__
        return silicone_box(model_tm, SiliconeBoxOptions(**{k: v for k, v in options.items() if k in fields_}))
    if kind == "two_part":
        fields_ = TwoPartOptions.__dataclass_fields__
        o = {k: v for k, v in options.items() if k in fields_}
        for k in ("split", "offset", "shrinkage"):
            if o.get(k) in ("", "auto"):
                o[k] = None
        return two_part(model_tm, TwoPartOptions(**o))
    raise ValueError(f"Неизвестный тип опалубки: {kind}")


CAST_COLORS = {"wax": "#efe4c8", "soap": "#f2b8c6", "plaster": "#f3f2ec", "concrete": "#9d9d98",
               "epoxy": "#e0a33c", "polyurethane": "#e9e3d3", "silicone": "#5bbfbd"}


def preview_view(res: MoldResult) -> list[dict[str, Any]]:
    """Что показать в 3D: отливку и детали формы на своих местах в сборе (с направлением, куда деталь снимается),
    а если сборки нет (опалубка под силикон) — детали, как они лягут на стол."""
    out: list[dict[str, Any]] = []
    a = res.assembly
    if res.kind == "silicone_box" and a.get("model") is not None:
        # опалубка в сборе: мастер-модель внутри, «Раздвинуть» — половины в стороны, ярусы выше, заглушка вверх
        import re as _re
        out.append({"name": "Мастер-модель", "role": "cast", "pull": [0.0, 0.0, 0.0], "mesh": a["model"]})
        for p in res.parts:
            if p.name.startswith("Скобы"):
                continue
            pull = [0.0, 0.0, 0.0]
            if "половина 1" in p.name:
                pull[0] = -1.0
            elif "половина 2" in p.name:
                pull[0] = 1.0
            mt = _re.match(r"Ярус (\d+) из", p.name)
            if mt:
                pull[2] = 0.3 * (int(mt.group(1)) - 1)
            if p.name.startswith("Заглушка"):
                pull = [0.0, 0.0, 1.2]
            elif p.name.startswith("Дно"):
                pull = [0.0, 0.0, -0.5]
            out.append({"name": p.name, "role": "part", "pull": pull, "mesh": p.mesh})
        if a.get("clips") is not None:
            out.append({"name": "Скобы", "role": "part", "pull": [0.0, 0.0, 0.0], "mesh": to_trimesh(a["clips"])})
        return out
    if a.get("parts"):
        out.append({"name": "Отливка", "role": "cast", "pull": [0.0, 0.0, 0.0], "mesh": a["model"]})
        for (name, t), pull in zip(a["parts"], a["pull"]):
            out.append({"name": name, "role": "part", "pull": [float(v) for v in pull], "mesh": t})
        return out
    parts = [p.copy() for p in res.parts]
    layout(parts)
    for p in parts:
        out.append({"name": p.name, "role": "part", "pull": [0.0, 0.0, 0.0], "mesh": p.printable})
    return out


def print_settings_text(res: MoldResult) -> str:
    """Памятка к файлам формы: что печатать и как, сколько лить."""
    i = res.info
    lines = [f"Форма: {' × '.join(f'{v:g}' for v in i.get('mold_mm', []))} мм, деталей: {len(res.parts)}"]
    if "pour_g" in i:
        lines.append(f"Заливка: около {i['pour_g']:g} г ({i['pour_cm3']:g} см³), с запасом {i['cast_g_with_reserve']:g} г")
    elif "silicone_g" in i:
        lines.append(f"Силикон: около {i['silicone_g']:g} г, с запасом {i['silicone_g_with_reserve']:g} г")
    if i.get("bands"):
        lines.append(f"Стяжка: {i['bands']}")
    lines += ["", "Печать (Bambu Studio / Orca Slicer):",
              "  детали уже лежат как надо — стыком и полостью вверх, поддержки не нужны;",
              "  полость формы: слой 0.08–0.12 мм (отливка повторит слои), 3 периметра, заполнение 10–15 %;",
              "  зазор в замках рассчитан на 0.3 мм: если половины не сходятся — напечатайте с зазором 0.4;",
              "  " + ("PETG: воск, мыло и смола греют форму выше 60 °C, PLA поплывёт" if i.get("petg")
                     else "PLA подойдёт (гипс, бетон, силикон — без нагрева)"), "", "Как пользоваться:"]
    lines += [f"  {n}. {t}" for n, t in enumerate(i.get("steps", []), 1)]
    if res.warnings:
        lines += ["", "Внимание:"] + [f"  — {w}" for w in res.warnings]
    return "\n".join(lines) + "\n"


def parts_zip(res: MoldResult, title: str) -> bytes:
    """STL каждой детали (как она ляжет на стол) и памятка print-settings.txt — одним архивом."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for n, p in enumerate(res.parts, 1):
            t = p.printable.copy()
            lo, hi = t.bounds
            t.apply_translation((-(lo[0] + hi[0]) / 2, -(lo[1] + hi[1]) / 2, -lo[2]))
            safe = "".join(ch if ch.isalnum() or ch in " -_" else "_" for ch in p.name).strip().replace("  ", " ")
            z.writestr(f"{title}_{n}_{safe}.stl", t.export(file_type="stl"))
        z.writestr("print-settings.txt", print_settings_text(res).encode("utf-8"))
    return buf.getvalue()


__all__ = ["CAST_MATERIALS", "CAST_COLORS", "SiliconeBoxOptions", "TwoPartOptions", "MoldResult", "make_mold",
           "silicone_box", "two_part", "to_3mf", "preview_view", "parts_zip", "print_settings_text", "asdict"]
