"""Сцена Blender для пиалы REVER: материал «гипс», студия, камеры по TZ.md, рендеры и .blend.

Сначала соберите модель:   python3 models/piala_rever/build_piala.py
Потом в Blender (4.2+):
    blender -b --factory-startup -P models/piala_rever/blender_scene.py -- [--res 2048] [--samples 160] [--only 01,04]
Результат в dist/piala_rever_v2/: piala_rever_v2.blend и render_01…07.png (07 — со свечой: воск до WAX_MAX и фитиль).
"""
from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path

import bmesh
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import make_refs as R  # noqa: E402  (размеры, профиль, логотип/орнамент — для камер и свечи)

OUT = HERE.parent.parent / "dist" / f"piala_rever_{R.VERSION}"

GYPSUM = "#EDE9E2"      # тёплый белый гипс
BACKDROP = "#D9CFC1"    # тёплый серо-бежевый камень/лён


def lin(hex_color: str, a: float = 1.0):
    """sRGB hex → линейный RGBA (Blender хранит цвета линейно)."""
    c = [int(hex_color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    f = lambda v: v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4
    return (*[f(v) for v in c], a)


def collection(name: str):
    col = bpy.data.collections.new(name)
    bpy.context.scene.collection.children.link(col)
    return col


def link(obj, col):
    for c in obj.users_collection:
        c.objects.unlink(obj)
    col.objects.link(obj)


# ---------------------------------------------------------------- сцена и единицы
def setup_scene(res: int, samples: int):
    sc = bpy.context.scene
    sc.unit_settings.system = "METRIC"
    sc.unit_settings.scale_length = 0.001                 # 1 единица Blender = 1 мм
    sc.unit_settings.length_unit = "MILLIMETERS"
    sc.render.engine = "CYCLES"
    sc.cycles.device = "CPU"
    sc.cycles.samples = samples
    sc.cycles.use_adaptive_sampling = True
    sc.cycles.use_denoising = True
    try:
        sc.cycles.denoiser = "OPENIMAGEDENOISE"
    except TypeError:
        pass
    sc.cycles.max_bounces = 8
    sc.render.resolution_x = sc.render.resolution_y = res
    sc.render.film_transparent = False
    sc.render.image_settings.file_format = "PNG"
    sc.render.image_settings.color_mode = "RGB"
    sc.view_settings.view_transform = "AgX"
    for look in ("AgX - Medium High Contrast", "AgX - Base Contrast", "None"):
        try:
            sc.view_settings.look = look
            break
        except TypeError:
            continue
    world = bpy.data.worlds.new("Studio")
    sc.world = world
    world.use_nodes = True
    bg = world.node_tree.nodes["Background"]
    bg.inputs["Color"].default_value = lin("#EFE9DF")
    bg.inputs["Strength"].default_value = 0.55


# ---------------------------------------------------------------- материалы
def gypsum_material():
    m = bpy.data.materials.new("Gypsum_matte")
    m.use_nodes = True
    nt = m.node_tree
    p = nt.nodes["Principled BSDF"]
    p.inputs["Base Color"].default_value = lin(GYPSUM)
    p.inputs["Roughness"].default_value = 0.88
    p.inputs["Specular IOR Level"].default_value = 0.35
    p.inputs["Subsurface Weight"].default_value = 0.05
    p.inputs["Subsurface Radius"].default_value = (1.0, 0.85, 0.7)
    p.inputs["Subsurface Scale"].default_value = 0.6          # мм: гипс чуть «светится» на кромке
    # едва заметная зернистость гипса (только для рендера, геометрию не меняет)
    tex = nt.nodes.new("ShaderNodeTexNoise")
    tex.inputs["Scale"].default_value = 2.5
    tex.inputs["Detail"].default_value = 8.0
    bump = nt.nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.035
    bump.inputs["Distance"].default_value = 0.02
    nt.links.new(tex.outputs["Fac"], bump.inputs["Height"])
    nt.links.new(bump.outputs["Normal"], p.inputs["Normal"])
    return m


def backdrop_material():
    m = bpy.data.materials.new("Backdrop_stone")
    m.use_nodes = True
    p = m.node_tree.nodes["Principled BSDF"]
    p.inputs["Base Color"].default_value = lin(BACKDROP)
    p.inputs["Roughness"].default_value = 0.8
    return m


# ---------------------------------------------------------------- объекты
def import_piala(path: Path, col):
    bpy.ops.wm.ply_import(filepath=str(path), forward_axis="Y", up_axis="Z")
    obj = bpy.context.selected_objects[0]
    obj.name = obj.data.name = f"Piala_REVER_{R.VERSION}"
    link(obj, col)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.ops.object.shade_smooth_by_angle(angle=math.radians(30), keep_sharp_edges=True)
    obj.data.materials.append(gypsum_material())
    return obj


def mesh_check(obj) -> list[str]:
    """Проверка как в 3D-Print Toolbox: незамкнутые рёбра, самопересечения, габарит.
    Пары треугольников, которые BVH считает пересекающимися, проверяются точнее: если ни один не
    проходит сквозь плоскость другого дальше 0,1 мкм — это касание на уровне округления float, не дефект."""
    from mathutils import geometry
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.faces.ensure_lookup_table()
    non_manifold = sum(1 for e in bm.edges if not e.is_manifold)
    tree = BVHTree.FromBMesh(bm, epsilon=0.0)
    pairs = {tuple(sorted(p)) for p in tree.overlap(tree)}
    crossing = 0
    for a, b in pairs:
        A = [v.co for v in bm.faces[a].verts]
        B = [v.co for v in bm.faces[b].verts]
        dB = [(p - A[0]).dot(geometry.normal(*A)) for p in B]
        dA = [(p - B[0]).dot(geometry.normal(*B)) for p in A]
        if min(dB) < -1e-4 and max(dB) > 1e-4 and min(dA) < -1e-4 and max(dA) > 1e-4:
            crossing += 1
    bm.free()
    d = obj.dimensions
    return [f"Проверка в Blender: незамкнутых (non-manifold) рёбер {non_manifold}, самопересечений {crossing} "
            f"(касаний на уровне округления: {len(pairs) - crossing}), габарит {d.x:.2f} × {d.y:.2f} × {d.z:.2f} мм"]


def make_backdrop(col):
    """Циклорама: пол + плавный изгиб + стена; стена ставится за пиалой для каждого кадра."""
    prof = [(-6000.0, 0.0), (150.0, 0.0)]
    for k in range(1, 25):
        a = k / 24 * math.pi / 2
        prof.append((150.0 + 300.0 * math.sin(a), 300.0 * (1 - math.cos(a))))
    prof.append((450.0, 1200.0))
    me = bpy.data.meshes.new("Backdrop")
    bm = bmesh.new()
    left = [bm.verts.new((-6000.0, y, z)) for y, z in prof]
    right = [bm.verts.new((6000.0, y, z)) for y, z in prof]
    for i in range(len(prof) - 1):
        bm.faces.new((left[i], right[i], right[i + 1], left[i + 1]))
    bm.to_mesh(me)
    bm.free()
    for p in me.polygons:
        p.use_smooth = True
    obj = bpy.data.objects.new("Backdrop", me)
    col.objects.link(obj)
    obj.data.materials.append(backdrop_material())
    return obj


def revolve(name, prof, col, seg=256):
    """Тело вращения из профиля (r, z), r=0 на концах — замкнутая сетка."""
    me = bpy.data.meshes.new(name)
    bm = bmesh.new()
    rings, verts = [], []
    for r, z in prof:
        if r < 1e-6:
            rings.append(bm.verts.new((0.0, 0.0, z)))
        else:
            rings.append([bm.verts.new((r * math.cos(2 * math.pi * k / seg), r * math.sin(2 * math.pi * k / seg), z))
                          for k in range(seg)])
    for a, b in zip(rings, rings[1:]):
        for k in range(seg):
            k2 = (k + 1) % seg
            if isinstance(a, list) and isinstance(b, list):
                bm.faces.new((a[k], a[k2], b[k2], b[k]))
            elif isinstance(a, list):
                bm.faces.new((a[k], a[k2], b))
            else:
                bm.faces.new((a, b[k2], b[k]))
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(me)
    bm.free()
    for poly in me.polygons:
        poly.use_smooth = True
    obj = bpy.data.objects.new(name, me)
    col.objects.link(obj)
    return obj


def make_candle(col):
    """Воск до z = WAX_MAX (с мениском у стенки) и хлопковый фитиль по центру."""
    zs = [R.FLOOR_Z + 0.02 + (R.WAX_MAX - R.FLOOR_Z - 0.4) * k / 60 for k in range(61)]
    side = [(R.inner_r(z) - 0.03, z) for z in zs]
    rt = side[-1][0]
    top = [(rt - 0.03 - 1.6 * (1 - math.cos(a)) , R.WAX_MAX - 0.4 + 0.4 * math.sin(a))
           for a in [k / 12 * math.pi / 2 for k in range(1, 13)]]
    prof = [(0.0, R.FLOOR_Z + 0.02)] + side + top + [(0.0, R.WAX_MAX)]
    wax = revolve("Wax_soy", prof, col)
    m = bpy.data.materials.new("Wax_soy")
    m.use_nodes = True
    p = m.node_tree.nodes["Principled BSDF"]
    p.inputs["Base Color"].default_value = lin("#F1E9DA")
    p.inputs["Roughness"].default_value = 0.55
    p.inputs["Subsurface Weight"].default_value = 0.6
    p.inputs["Subsurface Radius"].default_value = (1.0, 0.8, 0.55)
    p.inputs["Subsurface Scale"].default_value = 3.0
    wax.data.materials.append(m)
    wick_prof = [(0.0, R.WAX_MAX - 2.0)] + [(0.75, R.WAX_MAX - 2.0), (0.75, R.WAX_MAX + 7.0),
                                             (0.6, R.WAX_MAX + 8.6), (0.0, R.WAX_MAX + 9.0)]
    wick = revolve("Wick_cotton", wick_prof, col, seg=24)
    m = bpy.data.materials.new("Wick_cotton")
    m.use_nodes = True
    nt = m.node_tree
    p = nt.nodes["Principled BSDF"]
    p.inputs["Roughness"].default_value = 0.95
    ramp = nt.nodes.new("ShaderNodeValToRGB")                    # белый хлопок → обугленный кончик
    ramp.color_ramp.elements[0].position = 0.78
    ramp.color_ramp.elements[0].color = lin("#E4DCCB")
    ramp.color_ramp.elements[1].position = 0.86
    ramp.color_ramp.elements[1].color = lin("#2A2622")
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    tc = nt.nodes.new("ShaderNodeTexCoord")
    mr = nt.nodes.new("ShaderNodeMapRange")
    mr.inputs["From Min"].default_value = R.WAX_MAX - 2.0
    mr.inputs["From Max"].default_value = R.WAX_MAX + 9.0
    nt.links.new(tc.outputs["Object"], sep.inputs["Vector"])
    nt.links.new(sep.outputs["Z"], mr.inputs["Value"])
    nt.links.new(mr.outputs["Result"], ramp.inputs["Fac"])
    nt.links.new(ramp.outputs["Color"], p.inputs["Base Color"])
    wick.data.materials.append(m)
    wick.rotation_euler = (math.radians(4), 0, 0)               # фитиль чуть наклонён — живее
    wick.location = (0, -(R.WAX_MAX - 2.0) * math.sin(math.radians(4)), 0)
    return [wax, wick]


def look_at(obj, target):
    d = Vector(target) - obj.location
    obj.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()


def sph(az_deg, el_deg, dist, target=(0, 0, 0)):
    az, el = math.radians(az_deg), math.radians(el_deg)
    t = Vector(target)
    return t + Vector((math.cos(el) * math.cos(az), math.cos(el) * math.sin(az), math.sin(el))) * dist


def add_camera(name, col, loc, target, lens=85.0, ortho=None):
    cam = bpy.data.cameras.new(name)
    cam.clip_start, cam.clip_end = 1.0, 40000.0
    if ortho:
        cam.type = "ORTHO"
        cam.ortho_scale = ortho
    else:
        cam.lens = lens
    obj = bpy.data.objects.new(name, cam)
    col.objects.link(obj)
    obj.location = loc
    look_at(obj, target)
    return obj


def add_sun(name, col, az_deg, el_deg, strength=3.2, angle_deg=12.0):
    """Солнце светит С направления (az, el) к центру сцены. Угол 12° — мягкая тень, как от софтбокса."""
    sun = bpy.data.lights.new(name, "SUN")
    sun.energy = strength
    sun.angle = math.radians(angle_deg)
    sun.color = lin("#FFF3E4")[:3]                            # тёплый дневной свет
    obj = bpy.data.objects.new(name, sun)
    col.objects.link(obj)
    obj.location = sph(az_deg, el_deg, 300)
    look_at(obj, (0, 0, 0))
    return obj


# ---------------------------------------------------------------- кадры (см. TZ.md, раздел 9)
_LOGO_Z = R.LOGO_TOP - R.LOGO_H / 2                     # середина логотипа по высоте
_LOGO_T = (0, R.inner_r(_LOGO_Z) - 0.3, _LOGO_Z)         # логотип на внутренней стенке +Y
_ORN_R = float(R.np.interp(R.ORN_ZC, R.outer_profile()[:, 1], R.outer_profile()[:, 0]))
_ORN_T = (0, -_ORN_R, R.ORN_ZC)                         # передний орнамент на −Y

SHOTS = [
    # имя, камера (az, el, dist, target), lens/ortho, солнце (az, el, сила), поворот циклорамы, подпись
    dict(name="01_front_34", cam=(-90, 27, 330, (0, 0, R.H * 0.45)), lens=85, sun=(-140, 48, 3.0), bd=0,
         note="3/4 спереди: орнамент снаружи и логотип внутри на одной оси"),
    dict(name="02_top", cam=(-90, 62, 330, (0, 6, R.H * 0.45)), lens=85, sun=(-150, 64, 3.0), bd=0,
         note="сверху: логотип, крестик, кромка"),
    dict(name="03_side_ortho", cam=(0, 3, 3000, (0, 0, R.H * 0.5 + 4)), ortho=124, sun=(-35, 38, 3.0), bd=90,
         note="сбоку, ортогонально: силуэт и пропорции"),
    dict(name="04_logo_macro", cam=None, loc=(0, _LOGO_T[1] - 100, _LOGO_Z + 62), target=_LOGO_T, lens=75,
         sun=(-20, 35, 3.6), bd=0, note="макро: логотип, скользящий свет"),
    dict(name="05_ornament_macro", cam=None, loc=(0, -_ORN_R - 92, R.ORN_ZC + 3), target=_ORN_T, lens=85,
         sun=(-32, 26, 3.6), bd=0, note="макро: орнамент, скользящий свет"),
    dict(name="06_back", cam=(90, 24, 330, (0, 0, R.H * 0.45)), lens=85, sun=(40, 46, 3.0), bd=180,
         note="сзади: второй орнамент"),
    dict(name="07_candle", cam=(-90, 30, 330, (0, 0, R.H * 0.5)), lens=85, sun=(-140, 48, 3.0), bd=0, candle=True,
         note=f"со свечой: воск до z={R.WAX_MAX:g}, логотип остаётся над воском"),
]


def main():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    ap = argparse.ArgumentParser()
    ap.add_argument("--ply", type=Path, default=OUT / f"piala_rever_{R.VERSION}.ply")
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("--res", type=int, default=2048)
    ap.add_argument("--samples", type=int, default=160)
    ap.add_argument("--only", default="", help="номера кадров через запятую, напр. 01,04")
    ap.add_argument("--no-render", action="store_true")
    a = ap.parse_args(argv)

    bpy.ops.wm.read_factory_settings(use_empty=True)
    setup_scene(a.res, a.samples)
    c_model, c_studio, c_cams = collection("Piala"), collection("Studio"), collection("Cameras")
    piala = import_piala(a.ply, c_model)
    check = mesh_check(piala)
    print("\n".join(check), flush=True)
    a.out.mkdir(parents=True, exist_ok=True)
    rep = a.out / "check.txt"
    lines = [l for l in (rep.read_text(encoding="utf-8").splitlines() if rep.exists() else [])
             if not l.startswith("Проверка в Blender")]
    rep.write_text("\n".join(lines + check) + "\n", encoding="utf-8")
    backdrop = make_backdrop(c_studio)
    c_candle = collection("Candle")
    candle = make_candle(c_candle)

    shots = []
    for s in SHOTS:
        if s.get("cam"):
            az, el, dist, tgt = s["cam"]
            loc, tgt = sph(az, el, dist, tgt), tgt
        else:
            loc, tgt = Vector(s["loc"]), s["target"]
        cam = add_camera("Cam_" + s["name"], c_cams, loc, tgt, s.get("lens", 85), s.get("ortho"))
        sun = add_sun("Sun_" + s["name"], c_studio, *s["sun"])
        shots.append((s, cam, sun))

    only = {x.strip() for x in a.only.split(",") if x.strip()}
    sc = bpy.context.scene
    a.out.mkdir(parents=True, exist_ok=True)

    def activate(s, cam, sun):
        for _, _, other in shots:
            other.hide_render = other.hide_viewport = other is not sun
        sc.camera = cam
        backdrop.rotation_euler = (0, 0, math.radians(s["bd"]))
        for o in candle:
            o.hide_render = o.hide_viewport = not s.get("candle")

    if not a.no_render:
        for s, cam, sun in shots:
            if only and s["name"][:2] not in only:
                continue
            activate(s, cam, sun)
            sc.render.filepath = str(a.out / f"render_{s['name']}.png")
            print(f"[render] {s['name']}: {s['note']}", flush=True)
            bpy.ops.render.render(write_still=True)

    activate(*shots[0])                                   # в .blend активен первый кадр
    blend = a.out / f"piala_rever_{R.VERSION}.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(blend), compress=True)
    print("saved", blend, "tris:", len(piala.data.polygons))


if __name__ == "__main__":
    main()
