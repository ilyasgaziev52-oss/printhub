"""Фигурка «Девушка с книгой» на постаменте: шея и помпон, которые ломаются при извлечении отливки из силикона.

Отливка ломается в тонких местах с острыми внутренними углами — там собирается напряжение, когда
силикон тянет. Скрипт добавляет материал только в щели и внутренние углы (морфологическое «закрытие»
радиусом r: всё, что уже 2r, заполняется скруглением), а выпуклые места, лицо и рельеф не трогает:

  * шея — на затылке между косами угол под волосами и угол у воротника заполняются скруглением (острый
    внутренний угол — то место, где отливка трескается); плетение кос, серёжки, лицо и горло не меняются,
    на вид незаметно. --roll 3 добавляет за шеей валик волос (+⅔ к сечению шеи), но он заметен — выключен;
  * помпон — уменьшается (по умолчанию на 15 %) от места крепления, а переход от шапки к помпону
    получает скругление: тонкая «шейка» помпона — второе место, где отливка ломалась.

Запуск:  python models/qyz_neck_pompon.py <модель.stl> [папка] [--pompon 0.85] [--neck-r 3.0] [--roll 0]
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import trimesh
from manifold3d import CrossSection, Manifold, Mesh, OpType
from PIL import Image, ImageDraw
from scipy import ndimage
from skimage.measure import marching_cubes

sys.path.insert(0, str(Path(__file__).resolve().parent))
from kazakh_girl import export_stl  # noqa: E402

DZ = 0.5            # шаг поиска тонкого места, мм
GROW = 2.2          # граница участка: площадь среза больше самой тонкой во столько раз
PITCH = 0.2         # шаг вокселей для скругления, мм


def to_manifold(t: trimesh.Trimesh) -> Manifold:
    mesh = Mesh(vert_properties=np.asarray(t.vertices, np.float32), tri_verts=np.asarray(t.faces, np.uint32))
    mesh.merge()
    return Manifold(mesh)


def to_trimesh(m: Manifold) -> trimesh.Trimesh:
    mm = m.to_mesh()
    return trimesh.Trimesh(np.asarray(mm.vert_properties)[:, :3], np.asarray(mm.tri_verts), process=False)


def thinnest(m: Manifold, z0: float, z1: float) -> tuple[float, float, float, float]:
    """Самое тонкое место по высоте в [z0, z1] и участок вокруг него, где сечение меньше GROW×минимума:
    (z тонкого места, его площадь, низ участка, верх участка)."""
    zs = np.arange(z0, z1, DZ)
    a = np.array([m.slice(float(z)).area() for z in zs])
    i = int(np.argmin(a))
    lo = i
    while lo > 0 and a[lo - 1] < GROW * a[i]:
        lo -= 1
    hi = i
    while hi < len(zs) - 1 and a[hi + 1] < GROW * a[i]:
        hi += 1
    return float(zs[i]), float(a[i]), float(zs[lo]), float(zs[hi])


def voxels(m: Manifold, lo: np.ndarray, hi: np.ndarray, p: float) -> np.ndarray:
    """Модель внутри коробки [lo, hi] — воксели с шагом p (срезы манифолда, заливка чёт-нечет)."""
    n = np.ceil((hi - lo) / p).astype(int) + 1
    vol = np.zeros((n[2], n[1], n[0]), bool)
    for k in range(n[2]):
        z = lo[2] + k * p
        acc = np.zeros((n[1], n[0]), bool)
        for poly in m.slice(float(z)).to_polygons():
            img = Image.new("1", (int(n[0]), int(n[1])), 0)
            pts = [((x - lo[0]) / p, (y - lo[1]) / p) for x, y in poly]
            if len(pts) >= 3:
                ImageDraw.Draw(img).polygon(pts, fill=1)
                acc ^= np.asarray(img, bool)
        vol[k] = acc
    return vol


def close_gaps(m: Manifold, lo: np.ndarray, hi: np.ndarray, r: float, keep=None) -> Manifold:
    """Скругление щелей и внутренних углов радиусом r в коробке [lo, hi]: закрытие (наращивание на r,
    потом снятие r). keep(X, Y, Z) — где добавлять можно (маска). Возвращает только добавку,
    слегка заходящую в модель, чтобы срослась."""
    p = PITCH
    pad = r + 2 * p
    lo, hi = lo - pad, hi + pad
    inside = voxels(m, lo, hi, p)
    d_out = ndimage.distance_transform_edt(~inside) * p
    dil = d_out <= r
    closed = ndimage.distance_transform_edt(dil) * p > r
    add = closed & ~inside
    if keep is not None:
        k_, j_, i_ = np.indices(inside.shape)
        add &= keep(lo[0] + i_ * p, lo[1] + j_ * p, lo[2] + k_ * p)
    # не трогаем края коробки (там закрытие неверно) и мелкие крошки
    b = int(np.ceil(pad / p))
    add[:b], add[-b:], add[:, :b], add[:, -b:], add[:, :, :b], add[:, :, -b:] = False, False, False, False, False, False
    lab, nl = ndimage.label(add)
    if nl:
        sizes = ndimage.sum(add, lab, range(1, nl + 1))
        add = np.isin(lab, 1 + np.nonzero(sizes * p ** 3 > 0.05)[0])
    if not add.any():
        return Manifold()
    grow = ndimage.binary_dilation(add, iterations=3) & inside          # заходит в модель на ~0.6 мм — срастается
    field = ndimage.gaussian_filter((add | grow).astype(np.float32), 1.3)   # гладко, без комков
    field = np.pad(field, 1)
    v, f, _, _ = marching_cubes(field, 0.5, spacing=(p, p, p))
    v = v[:, ::-1] + (lo - p)                                         # (z, y, x) → (x, y, z)
    t = trimesh.Trimesh(v, f[:, ::-1], process=True)
    if t.volume < 0:
        t.invert()
    patch = to_manifold(t)
    return patch.simplify(0.02)


def loft(sections: list[tuple[float, CrossSection]]) -> Manifold:
    """Гладкое тело через выпуклые срезы: соседние соединяются выпуклой оболочкой — без ступенек."""
    pieces = []
    for (za, ca), (zb, cb) in zip(sections[:-1], sections[1:]):
        pts = [(x, y, za) for poly in ca.to_polygons() for x, y in poly] + \
              [(x, y, zb) for poly in cb.to_polygons() for x, y in poly]
        if len(pts) >= 4:
            pieces.append(Manifold.hull_points(pts))
    return Manifold.batch_boolean(pieces, OpType.Add)


def hair_roll(m: Manifold, z0: float, z1: float, depth: float, y_cut: float, front_sign: float) -> Manifold:
    """Валик волос за шеей, между косами: в каждом срезе задняя половина шеи с косами, вытянутая назад
    на depth·sin(π·t) — плавно сходит на нет к затылку и к воротнику."""
    big = 1e4
    back = CrossSection.square((2 * big, big)).translate((-big, y_cut)) if front_sign < 0 else \
        CrossSection.square((2 * big, big)).translate((-big, y_cut - big))
    secs = []
    for z in np.arange(z0, z1 + DZ / 2, DZ):
        t = (z - z0) / max(z1 - z0, 1e-6)
        d = depth * float(np.sin(np.pi * t))
        cs = m.slice(float(z)) ^ back
        if cs.is_empty():
            continue
        cs = (cs + cs.translate((0.0, -front_sign * d))).hull() ^ back
        secs.append((float(z), cs))
    return loft(secs)


def reinforce_neck(m: Manifold, r: float = 3.0, front_sign: float = -1.0, depth: float = 0.0) -> tuple[Manifold, dict]:
    """Шея + косы: за шеей — валик волос между косами (выступает назад до depth мм), щели и углы у затылка
    и воротника — скруглением r; всё позади линии горла, спереди шея не меняется."""
    H = m.bounding_box()[5]
    zn, an, z0, z1 = thinnest(m, 0.70 * H, 0.86 * H)
    z0, z1 = z0 - 2.0, z1 + 2.0                    # и углы у воротника и под затылком
    nb = m.slice(zn).bounds()
    y_cut = (nb[1] + nb[3]) / 2 - front_sign * 1.0  # на 1 мм позади середины шеи: серёжки (висят перед косами),
    #                                                 горло и лицо спереди остаются как были
    secs = [m.slice(float(z)).bounds() for z in np.arange(z0, z1, 1.0)]
    lo = np.array([min(b[0] for b in secs), min(b[1] for b in secs), z0])
    hi = np.array([max(b[2] for b in secs), max(b[3] for b in secs), z1])

    xc = (nb[0] + nb[2]) / 2

    def keep(X, Y, Z):
        # только затылок между косами (не ближе 5 мм к середине по сторонам): плетение кос, серёжки,
        # лицо и горло не трогаем — заполнение бороздок плетения выглядит как оплывшая коса
        return ((Y - y_cut) * (-front_sign) >= 0) & (np.abs(X - xc) < 5.0)
    roll = hair_roll(m, z0 + 1.0, z1 - 1.0, depth, y_cut, front_sign) if depth > 0 else Manifold()
    m2 = m + roll
    patch = close_gaps(m2, lo - np.array([0, 0, 0]), hi + np.array([0, depth, 0]) * (-front_sign > 0), r, keep)
    out = m2 + patch
    patch = patch + roll
    after = min(out.slice(float(z)).area() for z in np.arange(z0 + 2, z1 - 2, DZ))
    return out, {"neck_z": round(zn, 1), "zone": [round(z0, 1), round(z1, 1)], "area_before": round(an, 1),
                 "area_after": round(after, 1), "added_cm3": round(patch.volume() / 1000, 2)}


def shrink_pompon(m: Manifold, k: float, r: float = 3.0) -> tuple[Manifold, dict]:
    """Помпон (всё выше самой тонкой «шейки» над шапкой) — в k раз меньше от места крепления;
    переход от шапки к помпону — скруглением радиусом r."""
    H = m.bounding_box()[5]
    zj, aj, _, _ = thinnest(m, 0.88 * H, 0.97 * H)
    big = 1e4
    top = m ^ Manifold.cube((2 * big, 2 * big, big)).translate((-big, -big, zj))
    rest = m ^ Manifold.cube((2 * big, 2 * big, big)).translate((-big, -big, zj - big))
    jb = m.slice(zj).bounds()
    cx, cy = (jb[0] + jb[2]) / 2, (jb[1] + jb[3]) / 2
    small = top.translate((-cx, -cy, -zj)).scale((k, k, k)).translate((cx, cy, zj))
    body = rest + small
    secs = [body.slice(float(z)).bounds() for z in np.arange(zj - 5, zj + 5, 1.0)]
    lo = np.array([min(b[0] for b in secs), min(b[1] for b in secs), zj - 5])
    hi = np.array([max(b[2] for b in secs), max(b[3] for b in secs), zj + 5])
    out = body + close_gaps(body, lo, hi, r)
    sb, sa = np.array(top.bounding_box()).reshape(2, 3), np.array(small.bounding_box()).reshape(2, 3)
    return out, {"pompon_z": round(zj, 1), "neck_area_before": round(aj, 1),
                 "neck_area_after": round(min(out.slice(float(z)).area() for z in np.arange(zj - 2, zj + 2, 0.25)), 1),
                 "scale": k, "size_before": [round(float(v), 1) for v in sb[1] - sb[0]],
                 "size_after": [round(float(v), 1) for v in sa[1] - sa[0]]}


def main() -> None:
    argv = sys.argv[1:]
    opt = {}
    for key in ("--pompon", "--neck-r", "--roll"):
        if key in argv:
            i = argv.index(key)
            opt[key] = float(argv[i + 1])
            del argv[i:i + 2]
    if not argv:
        sys.exit(__doc__)
    src = Path(argv[0])
    out = Path(argv[1] if len(argv) > 1 else "dist")
    out.mkdir(parents=True, exist_ok=True)
    m = to_manifold(trimesh.load(src))
    print(f"модель: {m.volume() / 1000:.1f} см³, высота {m.bounding_box()[5]:.1f} мм")
    m, n = reinforce_neck(m, opt.get("--neck-r", 2.5), depth=opt.get("--roll", 0.0))
    print(f"шея на {n['neck_z']} мм: сечение {n['area_before']} → {n['area_after']} мм², "
          f"добавлено {n['added_cm3']} см³ (участок {n['zone'][0]}–{n['zone'][1]} мм)")
    m, p = shrink_pompon(m, opt.get("--pompon", 0.85))
    print(f"помпон ×{p['scale']}: {p['size_before']} → {p['size_after']} мм; "
          f"шейка помпона на {p['pompon_z']} мм: {p['neck_area_before']} → {p['neck_area_after']} мм²")
    dst = out / f"{src.stem}_shea_pompon.stl"
    m = m.simplify(0.002)                           # без вырожденных треугольников после булевых операций
    export_stl(m, dst)
    print(f"готово: {dst} — {m.volume() / 1000:.1f} см³")


if __name__ == "__main__":
    main()
