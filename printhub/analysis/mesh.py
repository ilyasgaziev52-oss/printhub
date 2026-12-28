"""Подготовка и исправление 3D-моделей (STL / OBJ / 3MF / PLY).

Анализ: размеры, объём, замкнутость, дыры, неманифолдные рёбра, вывернутые нормали,
отдельные тела, нависания, помещается ли в область печати, подозрение на неверные единицы.
Ремонт: склейка вершин, удаление вырожденных/дублирующих граней, исправление нормалей,
заделка дыр, PyMeshFix для тяжёлых случаев, удаление мусорных осколков, объединение тел.
Преобразования: масштаб, поворот, «положить на грань», центрирование, зеркалирование.
"""
from __future__ import annotations

import io
import math
from dataclasses import asdict, dataclass, field
from typing import Any, Optional

import numpy as np
import trimesh

try:  # тяжёлый ремонт
    import pymeshfix  # type: ignore
except Exception:  # noqa: BLE001
    pymeshfix = None

try:  # булевы операции / объединение тел
    import manifold3d  # type: ignore
except Exception:  # noqa: BLE001
    manifold3d = None


SUPPORTED_MESH_EXT = (".stl", ".obj", ".3mf", ".ply", ".off", ".glb", ".gltf")


def load_mesh(path_or_bytes: str | bytes, file_type: Optional[str] = None) -> trimesh.Trimesh:
    """Загружает файл и сводит сцену к одному мешу (в мм)."""
    if isinstance(path_or_bytes, (bytes, bytearray)):
        if not file_type:
            raise ValueError("file_type обязателен для bytes")
        obj = trimesh.load(io.BytesIO(path_or_bytes), file_type=file_type.lstrip("."), force=None,
                           process=False)
    else:
        obj = trimesh.load(path_or_bytes, file_type=file_type, process=False)
    if isinstance(obj, trimesh.Scene):
        geoms = [g for g in obj.dump(concatenate=False) if isinstance(g, trimesh.Trimesh)] \
            if hasattr(obj, "dump") else list(obj.geometry.values())
        if not geoms:
            raise ValueError("В файле нет треугольной геометрии")
        mesh = trimesh.util.concatenate(geoms)
    elif isinstance(obj, trimesh.Trimesh):
        mesh = obj
    else:
        raise ValueError(f"Неподдерживаемый тип геометрии: {type(obj).__name__}")
    if len(mesh.faces) == 0:
        raise ValueError("Пустая модель")
    # Модель меньше миллиметра — почти наверняка сохранена в метрах (SketchUp, Revit, Blender):
    # переводим в мм ДО склейки вершин, иначе склейка «съест» все мелкие детали.
    ext = float(np.max(mesh.extents)) if len(mesh.vertices) else 0.0
    if 0 < ext < 1.0:
        mesh.apply_scale(1000.0)
        mesh.metadata["unit_fix"] = (f"Модель была сохранена в метрах — переведена в миллиметры (×1000): "
                                     f"{' × '.join(f'{v:.0f}' for v in mesh.extents)} мм")
    # STL хранит каждый треугольник отдельно — склеиваем совпадающие вершины,
    # иначе любая модель выглядит как набор отдельных треугольников с «дырами»
    mesh.merge_vertices(digits_vertex=5)
    return mesh


@dataclass
class MeshIssue:
    code: str
    severity: str  # info / warning / error
    text: str
    count: Optional[int] = None


@dataclass
class MeshReport:
    vertices: int = 0
    faces: int = 0
    size_mm: list[float] = field(default_factory=list)
    bbox_min: list[float] = field(default_factory=list)
    bbox_max: list[float] = field(default_factory=list)
    volume_cm3: float = 0.0
    area_cm2: float = 0.0
    watertight: bool = False
    winding_consistent: bool = False
    bodies: int = 1
    boundary_edges: int = 0
    holes: int = 0
    non_manifold_edges: int = 0
    degenerate_faces: int = 0
    duplicate_faces: int = 0
    inverted: bool = False
    overhang_area_cm2: float = 0.0
    overhang_pct: float = 0.0
    bed_contact_cm2: float = 0.0
    fits_build_volume: Optional[bool] = None
    fits_after_rotation: Optional[bool] = None
    units_hint: str = ""
    printable: bool = True
    issues: list[MeshIssue] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _edge_stats(mesh: trimesh.Trimesh) -> tuple[int, int, int]:
    """(boundary_edges, non_manifold_edges, holes) по уникальным рёбрам."""
    edges = np.sort(mesh.edges, axis=1)
    if len(edges) == 0:
        return 0, 0, 0
    _, counts = np.unique(edges, axis=0, return_counts=True)
    boundary = int(np.sum(counts == 1))
    non_manifold = int(np.sum(counts > 2))
    holes = 0
    if boundary:
        try:
            bnd = edges[trimesh.grouping.group_rows(edges, require_count=1)]
            import networkx as nx  # зависимость trimesh
            g = nx.Graph()
            g.add_edges_from(map(tuple, bnd))
            holes = nx.number_connected_components(g)
        except Exception:  # noqa: BLE001
            holes = 0
    return boundary, non_manifold, holes


def overhang_stats(mesh: trimesh.Trimesh, angle_deg: float = 45.0) -> tuple[float, float]:
    """Площадь граней, которым нужны поддержки (мм²), и площадь контакта со столом (мм²)."""
    normals = mesh.face_normals
    areas = mesh.area_faces
    zmin = mesh.bounds[0][2]
    tri_z = mesh.triangles[:, :, 2]
    on_bed = np.all(np.abs(tri_z - zmin) < 0.05, axis=1) & (normals[:, 2] < -0.99)
    thr = -math.sin(math.radians(angle_deg))
    over = (normals[:, 2] < thr) & ~on_bed
    return float(areas[over].sum()), float(areas[on_bed].sum())


def analyze_mesh(mesh: trimesh.Trimesh, build_volume: Optional[list[float]] = None,
                 overhang_angle: float = 45.0) -> MeshReport:
    r = MeshReport()
    r.vertices = int(len(mesh.vertices))
    r.faces = int(len(mesh.faces))
    b = mesh.bounds
    r.bbox_min = [round(float(v), 3) for v in b[0]]
    r.bbox_max = [round(float(v), 3) for v in b[1]]
    size = (b[1] - b[0]).astype(float)
    r.size_mm = [round(float(v), 3) for v in size]
    r.area_cm2 = round(float(mesh.area) / 100.0, 3)
    r.watertight = bool(mesh.is_watertight)
    r.winding_consistent = bool(mesh.is_winding_consistent)
    try:
        r.bodies = int(mesh.body_count)
    except Exception:  # noqa: BLE001
        r.bodies = len(mesh.split(only_watertight=False))
    r.boundary_edges, r.non_manifold_edges, r.holes = _edge_stats(mesh)
    r.degenerate_faces = int(len(mesh.faces) - int(np.count_nonzero(mesh.nondegenerate_faces())))
    r.duplicate_faces = int(len(mesh.faces) - int(np.count_nonzero(mesh.unique_faces())))
    vol = float(mesh.volume) if r.watertight or r.winding_consistent else float(abs(mesh.volume))
    r.inverted = bool(r.watertight and vol < 0)
    r.volume_cm3 = round(abs(vol) / 1000.0, 4)
    over, contact = overhang_stats(mesh, overhang_angle)
    r.overhang_area_cm2 = round(over / 100.0, 3)
    r.overhang_pct = round(100.0 * over / max(float(mesh.area), 1e-9), 2)
    r.bed_contact_cm2 = round(contact / 100.0, 3)

    mx = float(size.max())
    if mx < 10:
        r.units_hint = "Модель очень маленькая (<10 мм) — возможно, она в сантиметрах или дюймах: попробуйте ×10 или ×25.4."
    elif mx > 2000:
        r.units_hint = "Модель больше 2 м — возможно, единицы не мм: попробуйте ×0.1 или ×0.001."

    if build_volume and all(v > 0 for v in build_volume):
        bv = np.array(build_volume, dtype=float)
        r.fits_build_volume = bool(np.all(size <= bv + 1e-6))
        if not r.fits_build_volume:
            r.fits_after_rotation = bool(np.all(np.sort(size) <= np.sort(bv) + 1e-6))

    iss = r.issues
    if r.degenerate_faces:
        iss.append(MeshIssue("degenerate", "warning", "Вырожденные (нулевой площади) грани", r.degenerate_faces))
    if r.duplicate_faces:
        iss.append(MeshIssue("duplicate", "warning", "Дублирующиеся грани", r.duplicate_faces))
    if r.holes:
        iss.append(MeshIssue("holes", "error", "Дыры в поверхности (модель не замкнута)", r.holes))
    elif not r.watertight:
        iss.append(MeshIssue("not_watertight", "error", "Поверхность не замкнута"))
    if r.non_manifold_edges:
        iss.append(MeshIssue("non_manifold", "error", "Неманифолдные рёбра (общие для 3+ граней)", r.non_manifold_edges))
    if not r.winding_consistent:
        iss.append(MeshIssue("winding", "warning", "Несогласованные нормали (часть граней вывернута)"))
    if r.inverted:
        iss.append(MeshIssue("inverted", "error", "Модель вывернута наизнанку (отрицательный объём)"))
    if r.bodies > 1:
        iss.append(MeshIssue("bodies", "info", "Несколько отдельных тел", r.bodies))
    if r.units_hint:
        iss.append(MeshIssue("units", "warning", r.units_hint))
    if mesh.metadata.get("unit_fix"):
        iss.append(MeshIssue("units_fixed", "info", str(mesh.metadata["unit_fix"])))
    if r.fits_build_volume is False:
        txt = "Не помещается в область печати"
        if r.fits_after_rotation:
            txt += " (поместится, если повернуть)"
        iss.append(MeshIssue("too_big", "error", txt))
    if r.overhang_pct > 5:
        iss.append(MeshIssue("overhangs", "info", f"Нависания > {overhang_angle:.0f}°: {r.overhang_pct}% поверхности — нужны поддержки"))
    if r.bed_contact_cm2 < 0.5 and r.size_mm[2] > 20:
        iss.append(MeshIssue("small_contact", "warning", "Маленькая площадь контакта со столом — попробуйте «Положить на грань» или кайму (brim)"))
    r.printable = not any(i.severity == "error" for i in iss)
    return r


# ---------------------------------------------------------------- ремонт

def _fan_safe(pts: np.ndarray, model_diag: float) -> bool:
    """Можно ли закрыть дыру «веером» из центра, не исказив модель: контур почти плоский и «звёздный»
    из центра (все треугольники веера смотрят в одну сторону) — тогда веер точно ложится в плоскость дыры."""
    c = pts.mean(axis=0)
    diag = float(np.linalg.norm(np.ptp(pts, axis=0)))
    _, _, vt = np.linalg.svd(pts - c, full_matrices=False)
    if float(np.abs((pts - c) @ vt[2]).max()) > 0.12 * diag + 1e-6:
        return False
    P = (pts - c) @ vt[:2].T
    cross = P[:, 0] * np.roll(P[:, 1], -1) - P[:, 1] * np.roll(P[:, 0], -1)
    return bool((cross > 0).all() or (cross < 0).all())


def fill_holes_fan(mesh: trimesh.Trimesh, max_loop: int = 2000) -> int:
    """Заделывает простые дыры «веером» из центра с правильной ориентацией граней.

    Граничное полуребро u→v принадлежит существующей грани, значит новая грань должна
    содержать v→u. Неоднозначные (неманифолдные) контуры пропускаются — их чинит MeshFix.
    Большие, изогнутые и «невыпуклые» дыры тоже пропускаются: веер через них исказил бы модель.
    """
    faces = np.asarray(mesh.faces, dtype=np.int64)
    if len(faces) == 0:
        return 0
    n = int(faces.max()) + 1
    he = np.concatenate([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]])
    key = he[:, 0] * n + he[:, 1]
    rkey = he[:, 1] * n + he[:, 0]
    boundary = he[~np.isin(key, rkey)]
    if len(boundary) == 0:
        return 0
    nxt: dict[int, int] = {}
    ambiguous: set[int] = set()
    for u, v in boundary.tolist():
        if u in nxt:
            ambiguous.add(u)
        nxt[u] = v
    verts = [np.asarray(mesh.vertices, dtype=float)]
    V = verts[0]
    model_diag = float(np.linalg.norm(np.ptp(V, axis=0))) or 1.0
    new_faces: list[list[int]] = []
    next_index = len(mesh.vertices)
    visited: set[int] = set()
    filled = 0
    for start in list(nxt):
        if start in visited or start in ambiguous:
            continue
        loop = [start]
        visited.add(start)
        cur = nxt[start]
        ok = True
        while cur != start:
            if cur in visited or cur not in nxt or cur in ambiguous or len(loop) > max_loop:
                ok = False
                break
            loop.append(cur)
            visited.add(cur)
            cur = nxt[cur]
        if not ok or len(loop) < 3:
            continue
        if len(loop) > 3 and not _fan_safe(V[loop], model_diag):
            continue
        if len(loop) == 3:
            a, b, c = loop
            new_faces.append([a, c, b])
        else:
            center = np.asarray(mesh.vertices)[loop].mean(axis=0)
            verts.append(center[None, :])
            ci = next_index
            next_index += 1
            for i, u in enumerate(loop):
                v = loop[(i + 1) % len(loop)]
                new_faces.append([v, u, ci])
        filled += 1
    if not new_faces:
        return 0
    mesh.vertices = np.vstack(verts)
    mesh.faces = np.vstack([faces, np.asarray(new_faces, dtype=np.int64)])
    return filled


@dataclass
class RepairResult:
    steps: list[str] = field(default_factory=list)
    destructive: bool = False          # ремонт был бы разрушительным — модель оставлена без больших заплаток
    before: Optional[MeshReport] = None
    after: Optional[MeshReport] = None


def repair_mesh(mesh: trimesh.Trimesh, *, aggressive: bool = False, remove_debris: bool = True,
                merge_bodies: bool = False, build_volume: Optional[list[float]] = None
                ) -> tuple[trimesh.Trimesh, RepairResult]:
    res = RepairResult(before=analyze_mesh(mesh, build_volume))
    m = mesh.copy()

    nv = len(m.vertices)
    m.merge_vertices(digits_vertex=5)
    if len(m.vertices) != nv:
        res.steps.append(f"Склеено вершин: {nv - len(m.vertices)}")

    nf = len(m.faces)
    m.update_faces(m.nondegenerate_faces())
    m.update_faces(m.unique_faces())
    m.remove_unreferenced_vertices()
    if len(m.faces) != nf:
        res.steps.append(f"Удалено вырожденных и дублирующихся граней: {nf - len(m.faces)}")

    if remove_debris:
        parts = m.split(only_watertight=False, repair=False)
        if len(parts) > 1:
            sizes = np.array([p.area for p in parts])
            keep = [p for p, a in zip(parts, sizes) if a >= sizes.max() * 0.001 and len(p.faces) >= 4]
            if len(keep) < len(parts):
                res.steps.append(f"Удалено мелких осколков: {len(parts) - len(keep)}")
                m = trimesh.util.concatenate(keep)

    trimesh.repair.fix_normals(m, multibody=True)
    area0 = float(m.area)
    safe_copy = m.copy()
    holes0 = _edge_stats(m)[2]
    if not m.is_watertight:
        fill_holes_fan(m)
        holes1 = _edge_stats(m)[2]
        if holes1 < holes0:
            res.steps.append(f"Заделано дыр: {holes0 - holes1}")

    if (not m.is_watertight or _edge_stats(m)[1]) and pymeshfix is not None:
        try:
            parts = m.split(only_watertight=False, repair=False) if not aggressive else [m]
            fixed = []
            for p in parts:
                if p.is_watertight and p.is_winding_consistent:
                    fixed.append(p)
                    continue
                mf = pymeshfix.MeshFix(np.asarray(p.vertices, dtype=float), np.asarray(p.faces, dtype=np.int32))
                mf.repair(joincomp=aggressive, remove_smallest_components=False)
                pts, fcs = np.asarray(mf.points), np.asarray(mf.faces)
                if len(fcs):
                    fixed.append(trimesh.Trimesh(pts, fcs, process=True))
            if fixed:
                m = trimesh.util.concatenate(fixed)
                res.steps.append("Глубокий ремонт (MeshFix): заделка дыр, удаление самопересечений")
        except Exception as e:  # noqa: BLE001
            res.steps.append(f"MeshFix не справился: {e}")

    # защита: ремонт не должен «выдумывать» много новой поверхности (большие заплатки через всю модель)
    if area0 > 0 and float(m.area) > area0 * 1.5:
        res.steps = [s for s in res.steps if not s.startswith("Глубокий ремонт")]
        m = safe_copy
        res.destructive = True
        res.steps.append("В модели большие сложные дыры: автоматическая заделка исказила бы её, поэтому они оставлены "
                         "как есть. Слайсер обычно справляется сам; лучше исправить модель в программе, где её сделали.")

    trimesh.repair.fix_normals(m, multibody=True)
    if m.is_watertight and m.volume < 0:
        m.invert()
        res.steps.append("Вывернутая модель развёрнута")

    if merge_bodies:
        merged = union_bodies(m)
        if merged is not None:
            m = merged
            res.steps.append("Пересекающиеся тела объединены в одно")

    res.after = analyze_mesh(m, build_volume)
    b, a = res.before, res.after
    if b.non_manifold_edges and a.non_manifold_edges < b.non_manifold_edges:
        res.steps.append(f"Исправлено неманифолдных рёбер: {b.non_manifold_edges - a.non_manifold_edges}")
    if not b.winding_consistent and a.winding_consistent:
        res.steps.append("Нормали согласованы")
    if not res.steps:
        res.steps.append("Ошибок не найдено — модель не изменена")
    return m, res


def union_bodies(mesh: trimesh.Trimesh) -> Optional[trimesh.Trimesh]:
    if manifold3d is None:
        return None
    parts = mesh.split(only_watertight=False)
    mans = []
    for p in parts:
        if not p.is_watertight:
            return None
        mm = manifold3d.Manifold(manifold3d.Mesh(
            vert_properties=np.asarray(p.vertices, dtype=np.float32),
            tri_verts=np.asarray(p.faces, dtype=np.uint32)))
        if mm.status() != manifold3d.Error.NoError:
            return None
        mans.append(mm)
    if not mans:
        return None
    out = manifold3d.Manifold.batch_boolean(mans, manifold3d.OpType.Add) if len(mans) > 1 else mans[0]
    om = out.to_mesh()
    return trimesh.Trimesh(np.asarray(om.vert_properties)[:, :3], np.asarray(om.tri_verts), process=True)


# ---------------------------------------------------------------- преобразования

def place_on_bed(mesh: trimesh.Trimesh, bed_size: Optional[list[float]] = None) -> trimesh.Trimesh:
    """Опускает на z=0 и центрирует по XY (в центр стола, если размер известен, иначе в 0,0)."""
    b = mesh.bounds
    cx, cy = (b[0][0] + b[1][0]) / 2, (b[0][1] + b[1][1]) / 2
    tx = (bed_size[0] / 2 if bed_size and bed_size[0] else 0.0) - cx
    ty = (bed_size[1] / 2 if bed_size and bed_size[1] else 0.0) - cy
    mesh.apply_translation([tx, ty, -b[0][2]])
    return mesh


def copy_spots(size: list[float], bed: list[float], gap: float = 6.0, margin: float = 5.0,
               blocked: Optional[list[tuple[float, float, float, float]]] = None) -> tuple[list[tuple[float, float]], bool]:
    """Где на столе встанут копии детали size (X, Y): центры мест от середины стола к краям и надо ли повернуть
    деталь на 90°. blocked — запретные прямоугольники стола (у Bambu X1/P1 — угол для чистки сопла)."""
    best: tuple[list[tuple[float, float]], bool] = ([], False)
    for turn in (False, True):
        w, d = (size[1], size[0]) if turn else (size[0], size[1])
        fw, fd = bed[0] - 2 * margin, bed[1] - 2 * margin
        if w > bed[0] or d > bed[1] or w <= 0 or d <= 0:
            continue
        nx, ny = max(1, int((fw + gap) // (w + gap))), max(1, int((fd + gap) // (d + gap)))
        spots = []
        for i in range(nx):
            for j in range(ny):
                x = bed[0] / 2 + (i - (nx - 1) / 2) * (w + gap)
                y = bed[1] / 2 + (j - (ny - 1) / 2) * (d + gap)
                if not any(x + w / 2 > b[0] and x - w / 2 < b[2] and y + d / 2 > b[1] and y - d / 2 < b[3] for b in blocked or []):
                    spots.append((x, y))
        if len(spots) > len(best[0]):
            best = (spots, turn)
    best[0].sort(key=lambda p: (p[0] - bed[0] / 2) ** 2 + (p[1] - bed[1] / 2) ** 2)
    return best


def make_copies(mesh: trimesh.Trimesh, n: int, bed: list[float], gap: float = 6.0,
                blocked: Optional[list[tuple[float, float, float, float]]] = None) -> trimesh.Trimesh:
    """n копий детали на одном столе. Не помещаются — ValueError с тем, сколько войдёт."""
    spots, turn = copy_spots([float(v) for v in mesh.extents[:2]], bed, gap, blocked=blocked)
    if len(spots) < n:
        raise ValueError(f"на стол войдёт {len(spots)} шт., а нужно {n}")
    m = mesh.copy()
    if turn:
        rotate_mesh(m, z=90)
    lo, hi = m.bounds
    m.apply_translation([-(lo[0] + hi[0]) / 2, -(lo[1] + hi[1]) / 2, -lo[2]])
    parts = []
    for x, y in spots[:n]:
        c = m.copy()
        c.apply_translation([x, y, 0])
        parts.append(c)
    return trimesh.util.concatenate(parts)


def scale_mesh(mesh: trimesh.Trimesh, factor: float | list[float]) -> trimesh.Trimesh:
    f = np.array(factor if isinstance(factor, (list, tuple)) else [factor] * 3, dtype=float)
    if np.any(f <= 0):
        raise ValueError("Масштаб должен быть > 0")
    mesh.apply_transform(np.diag([f[0], f[1], f[2], 1.0]))
    return mesh


def scale_to_size(mesh: trimesh.Trimesh, axis: int, size_mm: float) -> trimesh.Trimesh:
    cur = float(mesh.extents[axis])
    if cur <= 0:
        raise ValueError("Нулевой размер по оси")
    return scale_mesh(mesh, size_mm / cur)


def rotate_mesh(mesh: trimesh.Trimesh, x: float = 0, y: float = 0, z: float = 0) -> trimesh.Trimesh:
    c = mesh.bounds.mean(axis=0)
    for ang, axis in ((x, [1, 0, 0]), (y, [0, 1, 0]), (z, [0, 0, 1])):
        if ang:
            mesh.apply_transform(trimesh.transformations.rotation_matrix(math.radians(ang), axis, c))
    return mesh


def mirror_mesh(mesh: trimesh.Trimesh, axis: int) -> trimesh.Trimesh:
    s = [1.0, 1.0, 1.0]
    s[axis] = -1.0
    mesh.apply_transform(np.diag(s + [1.0]))
    mesh.invert()  # после зеркалирования нормали надо развернуть
    return mesh


@dataclass
class Orientation:
    matrix: list[list[float]]
    contact_cm2: float
    overhang_cm2: float
    height_mm: float
    score: float
    label: str = ""


def _align_to_down(normal: np.ndarray) -> np.ndarray:
    n = normal / np.linalg.norm(normal)
    down = np.array([0.0, 0.0, -1.0])
    v = np.cross(n, down)
    c = float(np.dot(n, down))
    if np.linalg.norm(v) < 1e-9:
        if c > 0:
            return np.eye(4)
        return trimesh.transformations.rotation_matrix(math.pi, [1, 0, 0])
    angle = math.acos(max(-1.0, min(1.0, c)))
    return trimesh.transformations.rotation_matrix(angle, v)


def suggest_orientations(mesh: trimesh.Trimesh, goal: str = "balanced", top: int = 6,
                         overhang_angle: float = 45.0) -> list[Orientation]:
    """Варианты ориентации: кладём модель на крупнейшие грани выпуклой оболочки.

    goal: balanced — баланс поддержек и контакта; supports — минимум поддержек;
          contact — максимум площади на столе; height — минимальная высота (быстрее).
    """
    hull = mesh.convex_hull
    facets_area = np.asarray(hull.facets_area)
    limit = 200 if len(mesh.faces) < 300_000 else 60
    order = np.argsort(facets_area)[::-1][:limit]
    fn = np.asarray(mesh.face_normals)
    fa = np.asarray(mesh.area_faces)
    tri = np.asarray(mesh.triangles)
    verts = np.asarray(mesh.vertices)
    thr = math.sin(math.radians(overhang_angle))
    candidates: list[Orientation] = []
    seen: list[np.ndarray] = []
    for idx in order:
        normal = np.asarray(hull.facets_normal[idx], dtype=float)
        if any(np.dot(normal, s) > 0.999 for s in seen):
            continue
        seen.append(normal)
        # грань оболочки кладём на стол: новая высота точки v = -(v·n)
        d = verts @ normal
        top_plane = d.max()
        h = float(top_plane - d.min())
        dots = fn @ normal                     # новая z-нормаль грани = -dots
        tri_d = tri @ normal                   # (F, 3)
        on_bed = (dots > 0.99) & np.all(np.abs(tri_d - top_plane) < 0.05, axis=1)
        over = float(fa[(dots > thr) & ~on_bed].sum())
        contact = float(fa[on_bed].sum())
        T = _align_to_down(normal)
        candidates.append(Orientation(T.tolist(), round(contact / 100, 3), round(over / 100, 3), round(h, 2), 0.0))
    if not candidates:
        return []
    max_over = max(c.overhang_cm2 for c in candidates) or 1.0
    max_contact = max(c.contact_cm2 for c in candidates) or 1.0
    max_h = max(c.height_mm for c in candidates) or 1.0
    w = {"balanced": (1.0, 0.6, 0.3), "supports": (1.0, 0.15, 0.05),
         "contact": (0.3, 1.0, 0.1), "height": (0.3, 0.2, 1.0)}.get(goal, (1.0, 0.6, 0.3))
    for c in candidates:
        c.score = round(w[0] * (1 - c.overhang_cm2 / max_over) + w[1] * (c.contact_cm2 / max_contact)
                        + w[2] * (1 - c.height_mm / max_h), 4)
    candidates.sort(key=lambda c: c.score, reverse=True)
    for i, c in enumerate(candidates[:top]):
        c.label = f"Вариант {i + 1}: контакт {c.contact_cm2} см², нависания {c.overhang_cm2} см², высота {c.height_mm} мм"
    return candidates[:top]


def lay_flat(mesh: trimesh.Trimesh, goal: str = "balanced") -> trimesh.Trimesh:
    opts = suggest_orientations(mesh, goal=goal, top=1)
    if opts:
        mesh.apply_transform(np.array(opts[0].matrix))
    return mesh


def export_mesh(mesh: trimesh.Trimesh, fmt: str = "stl") -> bytes:
    fmt = fmt.lower().lstrip(".")
    data = mesh.export(file_type=fmt)
    return data if isinstance(data, bytes) else data.encode()


# ---------------------------------------------------------------- оценки без слайсинга

@dataclass
class FdmEstimateParams:
    density: float = 1.24          # г/см³
    infill_pct: float = 15.0
    wall_mm: float = 1.2           # суммарная толщина периметров
    top_bottom_mm: float = 1.0
    volumetric_flow: float = 12.0  # мм³/с — средняя реальная скорость экструзии
    overhead_pct: float = 25.0     # перемещения, ретракты, разгон
    support_factor: float = 0.35   # доля объёма поддержек от площади нависаний × 1 мм


@dataclass
class ResinEstimateParams:
    density: float = 1.10          # г/мл
    layer_height_mm: float = 0.05
    exposure_s: float = 2.5
    bottom_exposure_s: float = 25.0
    bottom_layers: int = 5
    lift_cycle_s: float = 5.0      # подъём + опускание + пауза на слой
    supports_pct: float = 15.0     # добавка на поддержки
    lift_height_mm: float = 0.0    # высота подъёма платформы над моделью при печати на поддержках
    hollow: bool = False
    wall_mm: float = 2.0           # толщина стенки при полой печати


def estimate_fdm_from_mesh(mesh: trimesh.Trimesh, p: FdmEstimateParams) -> dict[str, Any]:
    vol = abs(float(mesh.volume)) if mesh.is_watertight else float(mesh.convex_hull.volume) * 0.6
    area = float(mesh.area)
    shell = min(vol, area * (p.wall_mm + p.top_bottom_mm) / 2.0)
    inner = max(vol - shell, 0.0)
    over, _ = overhang_stats(mesh)
    support = over * p.support_factor * 3.0
    plastic = shell + inner * p.infill_pct / 100.0 + support  # мм³
    grams = plastic / 1000.0 * p.density
    length_m = plastic / (math.pi * (1.75 / 2) ** 2) / 1000.0
    time_s = plastic / max(p.volumetric_flow, 0.1) * (1 + p.overhead_pct / 100.0)
    return {
        "method": "mesh-heuristic",
        "plastic_cm3": round(plastic / 1000, 2),
        "filament_g": round(grams, 1),
        "filament_m": round(length_m, 2),
        "support_cm3": round(support / 1000, 2),
        "time_s": round(time_s),
        "note": "Приблизительно, ±30%. Точные значения — после нарезки в слайсере.",
    }


def estimate_resin_from_mesh(mesh: trimesh.Trimesh, p: ResinEstimateParams) -> dict[str, Any]:
    vol_mm3 = abs(float(mesh.volume)) if mesh.is_watertight else float(mesh.convex_hull.volume) * 0.7
    if p.hollow:
        shell = float(mesh.area) * p.wall_mm
        vol_mm3 = min(vol_mm3, shell)
    ml = vol_mm3 / 1000.0 * (1 + p.supports_pct / 100.0)
    height = float(mesh.extents[2]) + p.lift_height_mm
    layers = max(int(math.ceil(height / max(p.layer_height_mm, 0.001))), 1)
    bl = min(p.bottom_layers, layers)
    time_s = bl * (p.bottom_exposure_s + p.lift_cycle_s) + (layers - bl) * (p.exposure_s + p.lift_cycle_s)
    return {
        "method": "mesh-heuristic",
        "resin_ml": round(ml, 2),
        "resin_g": round(ml * p.density, 1),
        "layers": layers,
        "height_mm": round(height, 2),
        "time_s": round(time_s),
        "note": "Время фотополимерной печати зависит только от высоты, а не от количества моделей на платформе.",
    }


# ---------------------------------------------------------------- автоподготовка
@dataclass
class PrepareOptions:
    repair: bool = True
    aggressive: bool = False
    merge_bodies: bool = True
    orient: str = "auto"          # auto — только если текущая ориентация явно хуже; none; balanced/supports/contact/height
    fit_rotate: bool = True       # развернуть по Z, если иначе не помещается
    scale_to_fit: bool = False    # уменьшить, если не помещается даже с поворотом
    overhang_angle: float = 45.0
    compare_supports: bool = True  # сравнить положения послойно, а не только по углам граней


def auto_prepare(mesh: trimesh.Trimesh, build_volume: Optional[list[float]],
                 o: PrepareOptions) -> tuple[trimesh.Trimesh, list[dict[str, Any]], MeshReport]:
    """Ремонт → ориентация → вписывание в стол → центрирование. Возвращает (меш, шаги, итоговый отчёт)."""
    steps: list[dict[str, Any]] = []

    def step(name: str, ok: bool, detail: str) -> None:
        steps.append({"step": name, "ok": ok, "detail": detail})

    m = mesh
    before = analyze_mesh(m, build_volume, o.overhang_angle)
    if o.repair:
        geom_errors = [i for i in before.issues if i.severity == "error" and i.code != "too_big"]
        if not geom_errors and before.bodies <= 1 and not before.degenerate_faces and not before.duplicate_faces:
            step("Проверка модели", True, "ошибок не найдено")
        else:
            m, res = repair_mesh(m, aggressive=o.aggressive, merge_bodies=o.merge_bodies and before.bodies > 1,
                                 build_volume=build_volume)
            ok = bool(res.after and res.after.watertight)
            step("Исправление модели", ok, "; ".join(res.steps) if ok else
                 "; ".join(res.steps) + ". Модель осталась незамкнутой — попробуйте «Глубокий ремонт»")
    if before.units_hint:
        step("Единицы измерения", False, before.units_hint)

    if o.orient != "none":
        goal = "balanced" if o.orient == "auto" else o.orient
        smart = goal in ("balanced", "supports") and o.compare_supports and len(m.faces) < 400_000
        opts = suggest_orientations(m, goal=goal, top=6 if smart else 1, overhang_angle=o.overhang_angle)
        now_cost = None
        if smart and opts:
            # углы граней не всё решают: сравниваем лучшие положения послойно — сколько опор уйдёт на самом деле
            from .printcheck import support_cost
            now_cost = support_cost(m)
            costs = [support_cost(m, x.matrix) for x in opts]
            if now_cost is not None and all(c is not None for c in costs):
                # опоры — главное; при близком расходе выбираем, где модель стоит на большей площади и ниже
                w = (0.15 if goal == "supports" else 1.0) * (0.3 + 0.03 * abs(m.volume) / 1000)
                now_contact = overhang_stats(place_on_bed(m.copy()), o.overhang_angle)[1] / 100
                top_c = max([now_contact] + [x.contact_cm2 for x in opts]) or 1.0
                top_h = max([float(m.extents[2])] + [x.height_mm for x in opts]) or 1.0

                def rank(cost: float, contact: float, height: float) -> float:
                    return cost + w * ((1 - contact / top_c) + 0.5 * height / top_h)
                ranks = [rank(c, x.contact_cm2, x.height_mm) for c, x in zip(costs, opts)]
                k = int(np.argmin(ranks))
                opts, best_cost = [opts[k]], costs[k]
                better = rank(now_cost, now_contact, float(m.extents[2])) > 1.25 * ranks[k] + 0.1
            else:
                now_cost = None
        if opts:
            best = opts[0]
            cur_over, cur_contact = overhang_stats(place_on_bed(m.copy()), o.overhang_angle)
            cur_over, cur_contact = cur_over / 100, cur_contact / 100
            worse = (cur_contact < 0.3 * best.contact_cm2) or (cur_over > 1.5 * best.overhang_cm2 + 1.0)
            if now_cost is not None:
                worse = better
            if o.orient != "auto" or worse:
                m.apply_transform(np.array(best.matrix))
                step("Ориентация", True, f"модель положена на грань: контакт со столом {best.contact_cm2:.1f} см², "
                                         f"нависания {best.overhang_cm2:.1f} см²"
                     + (f"; опор уйдёт меньше: {best_cost:.1f} см³ вместо {now_cost:.1f}"
                        if now_cost is not None and best_cost < now_cost - 0.1 else ""))
            else:
                step("Ориентация", True, "текущая ориентация подходит — оставлена как есть")

    if build_volume and all(v > 0 for v in build_volume):
        bv = np.array(build_volume, dtype=float)

        def fits() -> bool:
            return bool(np.all(m.extents <= bv + 1e-6))
        if not fits() and o.fit_rotate:
            for ang in (90, 45, 30, 60):
                trial = rotate_mesh(m.copy(), z=ang)
                if np.all(trial.extents <= bv + 1e-6):
                    m = trial
                    step("Размещение", True, f"модель развёрнута на {ang}°, чтобы поместиться на стол")
                    break
        if not fits():
            if o.scale_to_fit:
                k = float(np.min(bv / np.maximum(m.extents, 1e-9))) * 0.98
                scale_mesh(m, k)
                step("Масштаб", True, f"модель уменьшена до {k * 100:.0f}%, чтобы поместиться")
            else:
                ext = " × ".join(f"{v:.0f}" for v in m.extents)
                step("Размещение", False, f"модель {ext} мм не помещается в область печати "
                                          f"{' × '.join(f'{v:.0f}' for v in bv)} мм — включите «Уменьшить, если не помещается»")
    place_on_bed(m, build_volume[:2] if build_volume and any(build_volume) else None)
    rep = analyze_mesh(m, build_volume, o.overhang_angle)
    return m, steps, rep
