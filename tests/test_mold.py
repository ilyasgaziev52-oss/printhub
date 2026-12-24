"""Опалубка под силикон и разъёмная форма для литья."""
import math

import httpx
import numpy as np
import pytest
import trimesh

from printhub.analysis import mold
from printhub.app import create_app


def vase() -> trimesh.Trimesh:
    """Цилиндр с шаром сверху: самое широкое место — экватор шара на высоте 40 мм."""
    return trimesh.boolean.union([trimesh.creation.cylinder(radius=15, height=30).apply_translation([0, 0, 15]),
                                  trimesh.creation.icosphere(subdivisions=3, radius=18).apply_translation([0, 0, 40])],
                                 engine="manifold")


def walls_of(r):
    """Детали опалубки без печатных скоб (скобы — несколько отдельных тел на одном столе)."""
    return [p for p in r.parts if not p.name.startswith("Скобы")]


def test_silicone_box():
    cyl = trimesh.creation.cylinder(radius=10, height=40, sections=64).apply_translation([5, 7, 20])
    r = mold.make_mold(cyl, "silicone_box", {"gap": 8, "over": 8, "shape": "box"})
    assert [p.name for p in r.parts] == ["Стенка — половина 1", "Стенка — половина 2", "Скобы — 4 шт."]   # без дна
    for p in walls_of(r):
        assert p.mesh.is_watertight and len(p.mesh.split(only_watertight=False)) == 1, p.name
        assert p.mesh.bounds[0][2] == pytest.approx(0, abs=1e-3)                         # ровный низ
    rb = mold.make_mold(cyl, "silicone_box", {"gap": 8, "over": 8, "with_base": True, "shape": "box"})
    assert [p.name for p in rb.parts] == ["Дно опалубки", "Стенка — половина 1", "Стенка — половина 2", "Скобы — 4 шт."]
    assert all(p.mesh.is_watertight for p in rb.parts)
    i = r.info
    assert i["inner_mm"][:2] == [36.0, 36.0] and i["fill_height_mm"] == 48.0
    # короб 36×36 со скруглением 4 мм, высота заливки 48, минус цилиндр
    inner_area = 36 * 36 - (4 - math.pi) * 4 ** 2
    expect = (inner_area * 48 - math.pi * 10 ** 2 * 40) / 1000
    assert i["silicone_cm3"] == pytest.approx(expect, rel=0.02)
    assert i["silicone_g"] == pytest.approx(expect * 1.1, abs=2)


def mushroom() -> trimesh.Trimesh:
    return trimesh.boolean.union([trimesh.creation.cylinder(radius=5, height=30).apply_translation([0, 0, 15]),
                                  trimesh.creation.cylinder(radius=20, height=6).apply_translation([0, 0, 33])],
                                 engine="manifold")


def assembled(r):
    """Половины формы на своих местах в сборе (манифолды) и модель."""
    return [mold.to_manifold(t) for _, t in r.assembly["parts"]], mold.to_manifold(r.assembly["model"])


def test_two_part_auto_seam_and_channels():
    r = mold.make_mold(vase(), "two_part", {"material": "plaster"})
    i = r.info
    assert i["split_auto"] and i["split_axis"] in ("x", "y") and i["split_mm"] == pytest.approx(0, abs=1)  # по оси
    assert not r.warnings and i["undercut_cm2"] < 0.5
    assert i["cast_g"] == pytest.approx(i["cast_cm3"] * 1.2, abs=1)
    assert i["sprues"] == [[0.0, 0.0]] and i["shrinkage_pct"] == 0 and not i["petg"]   # воронка на макушке, по шву
    assert i["mold_mm"][:2] == [44.0, 44.0]                                         # габарит 36 + стенки по 4 мм
    a, b = r.parts
    for p in (a, b):
        assert p.mesh.is_watertight and len(p.mesh.split(only_watertight=False)) == 1, p.name
        assert p.overhang_cm2 < mold.SUPPORT_MIN_CM2, p.name                        # стыком вверх — без поддержек
    # заливка = модель + воронка; половины не пересекаются ни друг с другом, ни с моделью
    assert vase().volume / 1000 < i["pour_cm3"] < vase().volume / 1000 * 1.15
    (ma, mb), model = assembled(r)
    assert (ma ^ mb).volume() < 0.01 and (ma ^ model).volume() < 0.01 and (mb ^ model).volume() < 0.01


def test_two_part_warns_about_undercuts():
    # горизонтальный шов посередине ножки «гриба»: шляпка нависает над нижней половиной — застрянет
    r = mold.make_mold(mushroom(), "two_part", {"split": 10})
    assert r.info["split_axis"] == "z" and r.warnings and "Зацепы" in r.warnings[0]
    auto = mold.make_mold(mushroom(), "two_part", {})
    assert auto.info["split_axis"] in ("x", "y") and auto.info["undercut_cm2"] < 0.5 and not auto.warnings
    assert auto.info["sprues"] == [[0.0, 0.0]]                       # плоская шляпка — воронка в середине, не у края


def test_two_part_locks_fit_together():
    plain = mold.make_mold(vase(), "two_part", {"lock": "none"})
    for lock in ("tongue", "pins", "both"):
        r = mold.make_mold(vase(), "two_part", {"lock": lock})
        (ma, mb), _ = assembled(r)
        assert (ma ^ mb).volume() < 0.01, lock                        # выступ входит в паз с зазором
        va, vb = r.parts[0].mesh.volume, r.parts[1].mesh.volume
        assert va > plain.parts[0].mesh.volume + 5 and vb < plain.parts[1].mesh.volume - 5, lock
        assert all(p.overhang_cm2 < mold.SUPPORT_MIN_CM2 for p in r.parts), lock
    assert "выступ" in mold.make_mold(vase(), "two_part", {}).info["lock"]


def test_two_part_shrinkage_and_material():
    wax = mold.make_mold(vase(), "two_part", {"material": "wax"})
    plaster = mold.make_mold(vase(), "two_part", {"material": "plaster"})
    assert wax.info["shrinkage_pct"] == 1.0 and wax.info["petg"] and not plaster.info["petg"]
    assert wax.info["cast_cm3"] == plaster.info["cast_cm3"]                  # отливка — по размеру модели
    assert wax.info["pour_cm3"] > plaster.info["pour_cm3"] * 1.02             # полость больше на усадку (~3 % объёма)
    assert any("PETG" in s for s in wax.info["steps"])


def test_two_part_vents_air_traps():
    # брусок с двумя «башенками»: воронка встанет на высокую, под низкой останется воздух
    m = trimesh.boolean.union([trimesh.creation.box((60, 20, 10)).apply_translation([0, 0, 5]),
                               trimesh.creation.cylinder(radius=5, height=20).apply_translation([-20, 0, 20]),
                               trimesh.creation.cylinder(radius=5, height=12).apply_translation([20, 0, 16])],
                              engine="manifold")
    r = mold.make_mold(m, "two_part", {})
    assert r.info["sprues"][0][0] == pytest.approx(-20, abs=2) and r.info["vents"] == 1 and not r.warnings
    assert r.info["air_traps"][0][0] == pytest.approx(20, abs=2)
    r0 = mold.make_mold(m, "two_part", {"vent_d": 0})
    assert r0.info["vents"] == 0 and any("воздух" in w for w in r0.warnings)
    r2 = mold.make_mold(m, "two_part", {"sprue_points": [[-20, 0], [20, 0]]})   # лить в обе — воздуха нет
    assert r2.info["vents"] == 0 and not r2.warnings and len(r2.info["sprues"]) == 2
    bad = mold.make_mold(m, "two_part", {"sprue_points": [[0, 40]]})
    assert any("не над моделью" in w for w in bad.warnings)


def test_two_part_wick_holder_for_candles():
    r = mold.make_mold(vase(), "two_part", {"material": "wax", "wick": True})
    assert [p.name for p in r.parts][-1] == "Держатель фитиля" and r.info["parts_count"] == 3
    assert all(p.mesh.is_watertight for p in r.parts)
    (ma, mb, _holder), model = assembled(r)
    # отверстие под фитиль в дне: снизу формы есть проход в полость
    bottom = mold.box(-1.5, 1.5, -1.5, 1.5, -5, -0.5)
    assert (bottom ^ (ma + mb)).volume() < bottom.volume() * 0.9


def test_open_mesh_is_rejected():
    cyl = trimesh.creation.cylinder(radius=10, height=20)
    broken = trimesh.Trimesh(cyl.vertices, cyl.faces[4:], process=False)
    with pytest.raises(ValueError, match="не замкнутая"):
        mold.make_mold(broken, "silicone_box")


async def test_mold_endpoint(tmp_path):
    app = create_app(str(tmp_path / "data"))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost", timeout=120) as c:
        item = (await c.post("/api/library", files={"file": ("vase.stl", vase().export(file_type="stl"), "model/stl")})).json()
        mats = (await c.get("/api/mold/materials")).json()
        assert any(m["id"] == "plaster" for m in mats)
        r = (await c.post(f"/api/library/{item['id']}/mold", json={"kind": "two_part", "options": {"material": "epoxy"}})).json()
        assert r["filename"] == "vase_forma.3mf" and len(r["parts"]) == 2 and r["info"]["cast_g"] > 0
        lib = {x["id"]: x for x in (await c.get("/api/library")).json()}
        assert lib[r["item_id"]]["kind"] == "mesh"
        r2 = (await c.post(f"/api/library/{item['id']}/mold", json={"kind": "silicone_box"})).json()
        assert r2["filename"] == "vase_opalubka.3mf" and r2["info"]["silicone_g"] > 0
        bad = await c.post(f"/api/library/{item['id']}/mold", json={"kind": "nope"})
        assert bad.status_code == 400


def test_silicone_box_fastening():
    """По умолчанию — печатные скобы; прищепки — ушки тоньше и короче; болты — толще и с отверстиями; можно без креплений."""
    cyl = trimesh.creation.cylinder(radius=10, height=30, sections=64).apply_translation([0, 0, 15])
    printed = mold.make_mold(cyl, "silicone_box", {})
    clips = mold.make_mold(cyl, "silicone_box", {"fastening": "clips"})
    bolts = mold.make_mold(cyl, "silicone_box", {"fastening": "bolts"})
    plain = mold.make_mold(cyl, "silicone_box", {"fastening": "none"})
    assert "4 печатные скобы" in printed.info["bolts"] and printed.info["clips"] == 4
    assert "прищепк" in clips.info["bolts"] and "M3" in bolts.info["bolts"] and plain.info["bolts"] == ""
    v = lambda r: r.parts[0].mesh.volume                            # noqa: E731  ушки под болты толще, чем под прищепки
    assert v(bolts) > v(clips) > v(plain)
    assert clips.parts[0].mesh.extents[1] > plain.parts[0].mesh.extents[1] + 15          # ушки торчат с двух сторон
    for r in (printed, clips, bolts, plain):
        assert all(p.mesh.is_watertight and len(p.mesh.split(only_watertight=False)) == 1 for p in walls_of(r))
    assert any("прищепк" in s for s in clips.info["steps"]) and any("скобы" in s for s in printed.info["steps"])
    assert mold.make_mold(cyl, "silicone_box", {"bolts": True}).info["bolts"].startswith("4 болта")   # старый параметр


def test_tiny_model_warns():
    tiny = trimesh.creation.box(extents=[3, 2, 0.5])               # модель «в сантиметрах»
    r = mold.make_mold(tiny, "silicone_box")
    assert r.warnings and "очень маленькая" in r.warnings[0]
    assert not mold.make_mold(vase(), "silicone_box").warnings


def test_contour_mold_saves_silicone():
    """«По контуру»: стенки на отступе от модели и по высоте — силикона заметно меньше, чем в коробе."""
    tower = trimesh.boolean.union([trimesh.creation.box(extents=[60, 60, 10]).apply_translation([0, 0, 5]),
                                   trimesh.creation.cylinder(radius=15, height=80, sections=64).apply_translation([0, 0, 50])],
                                  engine="manifold")
    r = mold.make_mold(tower, "silicone_box", {"gap": 7})
    i = r.info
    assert i["shape"] == "contour" and i["saved_pct"] >= 40 and i["silicone_g"] < i["box_silicone_g"]
    for p in walls_of(r):
        assert p.mesh.is_watertight and len(p.mesh.split(only_watertight=False)) == 1
    # объём силикона ≈ «модель + отступ 7 мм» по слоям минус модель — в разумных пределах
    assert 0.2 * i["box_silicone_g"] < i["silicone_g"] < 0.7 * i["box_silicone_g"]


def test_two_part_picks_vertical_split_for_column():
    # колонна с дисками: при горизонтальном шве диски — зацепы, при вертикальном их нет
    parts = [trimesh.creation.cylinder(radius=5, height=80).apply_translation([0, 0, 40])]
    parts += [trimesh.creation.cylinder(radius=12, height=4).apply_translation([0, 0, z]) for z in (20, 40, 60)]
    col = trimesh.boolean.union(parts, engine="manifold")
    r = mold.make_mold(col, "two_part", {"wall": 10})
    i = r.info
    assert i["split_axis"] in ("x", "y") and "вертикальн" in i["split_desc"]
    assert i["undercut_by_axis"]["z"] > 5 and i["undercut_cm2"] < 0.5 and not r.warnings
    assert max(i["mold_mm"]) == pytest.approx(80 + 20, abs=0.5)                     # форма вдоль всей высоты модели
    for p in r.parts:                                                                # замки срослись с половинами
        assert p.mesh.is_watertight and len(p.mesh.split(only_watertight=False)) == 1, p.name
    # можно заставить резать горизонтально — тогда предупредит о зацепах
    rz = mold.make_mold(col, "two_part", {"axis": "z"})
    assert rz.info["split_axis"] == "z" and rz.warnings


def test_contour_walls_print_without_supports():
    # модель расширяется кверху: стенки по контуру идут наружу — должны быть скосом ≤45°, а не ступеньками
    cone = trimesh.creation.cone(radius=25, height=40, sections=64)
    cone.apply_transform(trimesh.transformations.rotation_matrix(math.pi, [1, 0, 0]))   # вершиной вниз
    cone = trimesh.boolean.union([cone, trimesh.creation.cylinder(radius=6, height=8)], engine="manifold")
    r = mold.make_mold(cone, "silicone_box", {"shape": "contour"})
    d = r.to_dict()
    assert all(not p["needs_support"] for p in d["parts"]), d["parts"]
    assert all(p.overhang_cm2 < 0.2 for p in r.parts)


def test_overhang_check_finds_shelf():
    # Т-образная деталь: полка в воздухе — проверка должна её найти
    t = mold.to_manifold(trimesh.boolean.union([trimesh.creation.box((10, 10, 20)).apply_translation([0, 0, 10]),
                                                trimesh.creation.box((40, 10, 3)).apply_translation([0, 0, 21.5])],
                                               engine="manifold"))
    cm2, zs = mold.print_overhang(t)
    assert cm2 == pytest.approx(3.0, abs=0.3) and zs and 19 < zs[0] < 21


@pytest.mark.parametrize("shape", ["box", "contour"])
@pytest.mark.parametrize("fastening", ["clips", "bolts"])
def test_wall_halves_lock_with_tongue_and_groove(shape, fastening):
    r = mold.make_mold(vase(), "silicone_box", {"shape": shape, "fastening": fastening, "with_base": shape == "box"})
    h1, h2 = (p for p in r.parts if p.name.startswith("Стенка"))
    for p in (h1, h2):
        assert p.mesh.is_watertight and len(p.mesh.split(only_watertight=False)) == 1, p.name
        assert p.overhang_cm2 < 0.2, p.name
    # шип половины 1 заходит за стык, но не задевает половину 2 (в пазу зазор)
    assert h1.mesh.bounds[1][0] == pytest.approx(mold.LOCK_D, abs=0.01)
    a, b = mold.to_manifold(h1.mesh), mold.to_manifold(h2.mesh)
    assert (a ^ b).volume() < 0.01
    assert "шип" in " ".join(r.info["steps"])


def hill_with_tower() -> trimesh.Trimesh:
    """Холм и башня со шпилем у края холма (как «Коктобе»): верх модели смещён от центра основания."""
    hill = trimesh.creation.icosphere(subdivisions=4, radius=60.0)
    hill.apply_scale((1.0, 0.8, 0.45))
    tower = trimesh.creation.cylinder(radius=5.0, height=150.0, sections=48)
    tower.apply_translation((12.0, 0, 90.0))
    deck = trimesh.creation.cylinder(radius=11.0, height=6.0, sections=64)
    deck.apply_translation((12.0, 0, 120.0))
    m = mold.to_manifold(hill) + mold.to_manifold(tower) + mold.to_manifold(deck)
    return mold.to_trimesh(m ^ mold.box(-100, 100, -100, 100, 0, 200))


@pytest.mark.parametrize("fastening", ["clips", "bolts"])
def test_contour_walls_of_off_center_tower_stay_in_one_piece(fastening):
    # раньше разрез шёл через центр основания: у одной половины выше холма оставались
    # отдельно стоящие ушки-пластины и полоска стенки — на печати они ломались
    r = mold.make_mold(hill_with_tower(), "silicone_box", {"shape": "contour", "fastening": fastening, "tier_h": 0})
    assert not r.info["wall_breaks_mm"] and not r.warnings
    h1, h2 = r.parts
    for p in (h1, h2):
        m = mold.to_manifold(p.mesh)
        assert p.mesh.is_watertight and len(p.mesh.split(only_watertight=False)) == 1, p.name
        assert not mold.wall_breaks(m), p.name
        assert p.overhang_cm2 < mold.SUPPORT_MIN_CM2, p.name
        # у башни стенка с ушками узкая: ушки не тянутся пластинами до края холма
        top = m.slice(m.bounding_box()[5] - 5).bounds()
        assert top[3] - top[1] < 60, p.name
    assert (mold.to_manifold(h1.mesh) ^ mold.to_manifold(h2.mesh)).volume() < 0.01


@pytest.mark.parametrize("shape", ["contour", "box"])
@pytest.mark.parametrize("fastening", ["clips", "bolts"])
def test_tall_walls_are_split_into_tiers_that_stack(shape, fastening):
    # высокие тонкие стенки на A1 (стол ездит) раскачиваются и к концу печати трескаются:
    # программа делит их на ярусы, верхний входит в бортик нижнего
    r = mold.make_mold(hill_with_tower(), "silicone_box", {"shape": shape, "fastening": fastening})
    n = r.info["tiers"]
    assert n == 2 and len(r.parts) == 4 and not r.warnings
    assert "ярус" in " ".join(r.info["steps"]) and "паз верхнего" in " ".join(r.info["steps"])
    ms = [mold.to_manifold(p.mesh) for p in r.parts]
    for p, m in zip(r.parts, ms):
        assert p.mesh.is_watertight and len(p.mesh.split(only_watertight=False)) == 1, p.name
        assert p.size_mm[2] <= 120, p.name
        assert p.overhang_cm2 < mold.SUPPORT_MIN_CM2, p.name
        assert not mold.wall_breaks(m), p.name
    # детали в сборе нигде не пересекаются; ярусы стоят фланец на фланец, шип нижнего — в пазу верхнего
    for i in range(4):
        for j in range(i + 1, 4):
            assert (ms[i] ^ ms[j]).volume() < 0.01, (r.parts[i].name, r.parts[j].name)
    zt = min(m.bounding_box()[2] for m in ms[2:])
    low_top = max(m.bounding_box()[5] for m in ms[:2])
    assert low_top - zt == pytest.approx(mold.RIDGE_H, abs=0.2)
    for lo_, up_ in ((ms[0], ms[2]), (ms[1], ms[3])):
        a, b = lo_.slice(zt - 0.5), up_.slice(zt + 0.5)
        assert (a ^ b).area() > 200                                  # фланцы лежат друг на друге — есть что зажать
        ridge = lo_.slice(zt + 0.5)
        assert ridge.area() > 100                                    # шип идёт по всему стыку
        assert (ridge ^ b).area() < 0.01                             # и сидит в пазу верхнего фланца
    # и без щелей: в сборе на любой высоте стенка — замкнутое кольцо вокруг полости
    whole = mold.Manifold.batch_boolean(ms, mold.OpType.Add)
    bb = whole.bounding_box()
    z = 1.0
    while z < bb[5] - 4:
        holes = 0
        for poly in whole.slice(z).to_polygons():
            x, y = poly[:, 0], poly[:, 1]
            holes += 0.5 * float((x * (np.roll(y, -1)) - y * (np.roll(x, -1))).sum()) < -100
        assert holes >= 1, z
        z += 3.0


def cup() -> trimesh.Trimesh:
    """Стакан-подсвечник: Ø60 × 50, полость Ø40 глубиной 35 со скруглённым дном."""
    body = mold.Manifold.cylinder(50, 30, 30, 96)
    hole = mold.Manifold.cylinder(35, 20, 20, 96).translate((0, 0, 15 + 5)) + \
        mold.Manifold.sphere(20, 96).scale((1, 1, 0.5)).translate((0, 0, 20))
    return mold.to_trimesh(body - hole)


def plug_clearance(model: mold.Manifold, plug: mold.Manifold, d: float) -> int:
    """Сколько раз заглушка, раздутая «шаром» радиуса d, задевает модель (по срезам)."""
    from manifold3d import JoinType
    hits = 0
    bb = plug.bounding_box()
    for z in np.arange(bb[2] - d, model.bounding_box()[5], 0.5):
        ms = model.slice(z)
        for t in np.arange(-d, d + 0.01, 0.5):
            ps = plug.slice(z + t)
            if ps.is_empty():
                continue
            if (ps.offset(math.sqrt(max(0.0, d * d - t * t)), JoinType.Round, 2.0, 16) ^ ms).area() > 0.05:
                hits += 1
    return hits


@pytest.mark.parametrize("shape", ["contour", "box"])
def test_cup_gets_plug_with_5mm_gap(shape):
    # полость сверху: заглушка на 5 мм меньше полости со всех сторон и до дна — силикон затекает в зазор
    r = mold.make_mold(cup(), "silicone_box", {"shape": shape})
    assert r.info["plug_gap_mm"] == 5 and not r.warnings
    plug = next(p for p in r.parts if p.name == "Заглушка полости")
    assert plug.mesh.is_watertight and len(plug.mesh.split(only_watertight=False)) == 1
    assert plug.overhang_cm2 < mold.SUPPORT_MIN_CM2
    assert "заглушк" in " ".join(r.info["steps"]) and "5 мм" in " ".join(r.info["steps"])
    P = mold.to_manifold(plug.mesh)                              # в сборе; для печати — перевёрнута (printable)
    assert plug.print_mesh is not None and plug.printable.bounds[1][2] - plug.printable.bounds[0][2] > 0
    for w in walls_of(r):
        if w is not plug:
            assert (P ^ mold.to_manifold(w.mesh)).volume() < 0.01, w.name
    assert (P ^ r.assembly["clips"]).volume() < 0.01          # вилки планки и печатные скобы не мешают друг другу
    M = mold.centered(mold.to_manifold(cup()))
    p2 = mold.cup_plug(M, 5.0, M.bounding_box()[5] + 11, None, 4.0)
    assert plug_clearance(M, p2, 4.9) == 0          # нигде не ближе 5 мм
    assert plug_clearance(M, p2, 5.5) > 0           # и не больше, чем нужно: 5 мм
    # силикона меньше на объём заглушки
    r0 = mold.make_mold(cup(), "silicone_box", {"shape": shape, "plug_gap": 0})
    assert len(walls_of(r0)) == len(walls_of(r)) - 1
    assert r.info["silicone_cm3"] < r0.info["silicone_cm3"] - 10


def test_solid_model_has_no_plug_and_thin_cover_warns():
    r = mold.make_mold(vase(), "silicone_box", {"shape": "contour"})
    assert not any(p.name.startswith("Заглушка") for p in r.parts) and r.info["plug_gap_mm"] == 0
    r = mold.make_mold(cup(), "silicone_box", {"shape": "contour", "over": 1})
    assert any("не соединится" in w for w in r.warnings)


@pytest.mark.parametrize("shape", ["contour", "box"])
def test_printed_clips_hold_halves_and_tiers(shape):
    # без канцелярских зажимов: печатные скобы на ушках; скоба через стык ярусов держит и ярусы
    r = mold.make_mold(hill_with_tower(), "silicone_box", {"shape": shape})
    assert r.info["tiers"] == 2 and 2 * 2 * 1 + 2 <= r.info["clips"] <= 2 * 2 * 2 + 2   # 1–2 на стык половин в ярусе + через стык
    clips = next(p for p in r.parts if p.name.startswith("Скобы"))
    assert clips.mesh.is_watertight and len(clips.mesh.split(only_watertight=False)) == r.info["clips"]
    assert clips.overhang_cm2 < mold.SUPPORT_MIN_CM2 and clips.size_mm[2] <= 24.5
    at = r.assembly["clips"]                                                # скобы на местах, без натяга
    walls = [mold.to_manifold(p.mesh) for p in walls_of(r)]
    for w, p in zip(walls, walls_of(r)):
        assert (at ^ w).volume() < 0.05, p.name                             # садятся на ушки, ничего не задевают
    # выступы скоб — в канавках ушков: скоба, раздутая на выступ, без канавок задевала бы ушки
    whole = mold.Manifold.batch_boolean(walls, mold.OpType.Add)
    assert len(at.decompose()) == r.info["clips"]                            # скобы не наезжают друг на друга
    # скоба через стык охватывает оба яруса
    zt = min(m.bounding_box()[2] for m, p in zip(walls, walls_of(r)) if p.name.startswith("Ярус 2"))
    across = [c for c in at.decompose() if c.bounding_box()[2] < zt - 3 and c.bounding_box()[5] > zt + 3]
    assert len(across) == 2
    for c in across:
        lo = whole ^ mold.box(-1e4, 1e4, -1e4, 1e4, -1e4, zt)
        up = whole ^ mold.box(-1e4, 1e4, -1e4, 1e4, zt, 1e4)
        grow = c.scale((0.95, 1.0, 1.0))                                    # щёки чуть внутрь — касаются ушков обоих ярусов
        assert (grow ^ lo).volume() > 1 and (grow ^ up).volume() > 1


def test_formwork_height_scales_with_model():
    # небольшая модель: силикона над ней 4–5 мм, стенки на 2 мм выше заливки — не «на четверть выше модели»
    small = trimesh.creation.box(extents=[40, 30, 44]).apply_translation([0, 0, 22])
    r = mold.make_mold(small, "silicone_box", {"shape": "contour"})
    H = r.info["inner_mm"][2]
    assert r.info["fill_height_mm"] == pytest.approx(44 + mold.auto_over(44), abs=0.05)
    assert H - 44 <= 7.5 and H / 44 < 1.18
    # высокая — как раньше 8 мм; заданное вручную — как задано
    assert mold.auto_over(150) == 8.0 and mold.auto_over(20) == 4.0
    r2 = mold.make_mold(small, "silicone_box", {"shape": "contour", "over": 10})
    assert r2.info["fill_height_mm"] == pytest.approx(54, abs=0.05)


async def test_mold_preview_endpoints(tmp_path):
    import io
    import zipfile
    app = create_app(str(tmp_path / "data"))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost", timeout=120) as c:
        item = (await c.post("/api/library", files={"file": ("vase.stl", vase().export(file_type="stl"), "model/stl")})).json()
        n0 = len((await c.get("/api/library")).json())
        r = (await c.post(f"/api/library/{item['id']}/mold/preview",
                          json={"kind": "two_part", "options": {"material": "wax", "wick": True, "rotate": [0, 0, 90]}})).json()
        assert [v["role"] for v in r["view"]] == ["cast", "part", "part", "part"] and r["info"]["petg"]
        assert r["view"][1]["pull"] != [0.0, 0.0, 0.0] and r["cast_color"]
        assert len((await c.get("/api/library")).json()) == n0                   # предпросмотр не попадает в каталог
        for v in r["view"]:
            stl = await c.get(v["url"])
            assert stl.status_code == 200 and trimesh.load(io.BytesIO(stl.content), file_type="stl").volume > 0
        z = zipfile.ZipFile(io.BytesIO((await c.get(f"/api/mold/preview/{r['preview_id']}/parts.zip")).content))
        names = z.namelist()
        assert len([n for n in names if n.endswith(".stl")]) == 3 and "print-settings.txt" in names
        assert "PETG" in z.read("print-settings.txt").decode()
        s1 = (await c.post(f"/api/mold/preview/{r['preview_id']}/save")).json()
        s2 = (await c.post(f"/api/mold/preview/{r['preview_id']}/save")).json()      # повторно — тот же файл
        assert s1 == s2 and s1["filename"] == "vase_forma.3mf"
        assert len((await c.get("/api/library")).json()) == n0 + 1
        sil = (await c.post(f"/api/library/{item['id']}/mold/preview", json={"kind": "silicone_box"})).json()
        # опалубка — в сборе вокруг мастер-модели: половины расходятся в стороны
        assert sil["view"][0]["role"] == "cast" and sil["info"]["silicone_g"] > 0
        pulls = {v["name"]: v["pull"] for v in sil["view"][1:]}
        assert any(pl[0] < 0 for n, pl in pulls.items() if "половина 1" in n)
        assert any(pl[0] > 0 for n, pl in pulls.items() if "половина 2" in n)
        assert (await c.get("/api/mold/preview/nope/0.stl")).status_code == 404


def test_two_part_contour_saves_plastic():
    """Форма по форме модели: оболочка со стенкой по модели, фланец с ушками под стяжки — пластика заметно
    меньше, чем у блока; печатается стыком вверх без поддержек. Блок остаётся вариантом (под резинки)."""
    m = mushroom()
    r = mold.make_mold(m, "two_part", {})
    i = r.info
    assert i["shape"] == "contour" and i["ears"] >= 3 and not i["bands"]
    assert i["plastic_cm3"] < i["block_plastic_cm3"] * 0.6
    assert all(p.overhang_cm2 < mold.SUPPORT_MIN_CM2 for p in r.parts)
    assert all(p.mesh.is_watertight and len(p.mesh.split(only_watertight=False)) == 1 for p in r.parts)
    assert any("стяжками" in s for s in i["steps"])
    (ma, mb), model = assembled(r)
    assert (ma ^ mb).volume() < 0.01 and (ma ^ model).volume() < 0.01
    b = mold.make_mold(m, "two_part", {"shape": "box"})
    assert b.info["shape"] == "box" and b.info["ears"] == 0 and "резинки" in b.info["bands"]
    assert b.info["plastic_cm3"] == pytest.approx(b.info["block_plastic_cm3"], rel=0.1)


def test_upper_tiers_print_upside_down_with_support():
    """Фигурка на постаменте: верхний ярус печатается вверх ногами (паз стыка сверху), а раз он высокий
    и узкий — с опорой: пластина во всю ширину и рёбра под 45°, чтобы деталь не качалась на столе A1."""
    m = trimesh.boolean.union([trimesh.creation.cylinder(radius=40, height=30).apply_translation([0, 0, 15]),
                               trimesh.creation.cylinder(radius=12, height=170).apply_translation([0, 0, 115])],
                              engine="manifold")
    r = mold.make_mold(m, "silicone_box", {})
    assert r.info["tiers"] == 2
    ups = [p for p in r.parts if p.name.startswith("Ярус 2")]
    assert len(ups) == 2 and all("с опорой, печать вверх ногами" in p.name for p in ups)
    for p in ups:
        pm = p.printable
        assert p.print_mesh is not None and pm.is_watertight and len(pm.split(only_watertight=False)) == 1, p.name
        assert pm.bounds[0][2] == pytest.approx(0, abs=1e-3) and p.overhang_cm2 < mold.SUPPORT_MIN_CM2, p.name
        foot = mold.to_manifold(pm).slice(0.5).area()
        assert foot > 4 * mold.to_manifold(p.mesh).slice(p.mesh.bounds[1][2] - 0.5).area(), p.name   # стоит на пластине
    lows = [p for p in r.parts if p.name.startswith("Ярус 1")]
    assert all(p.print_mesh is None for p in lows)                       # нижний ярус — как стоит
    assert any("Срежьте опору" in s for s in r.info["steps"])
    data = mold.to_3mf([p.copy() for p in r.parts], "t")                # в файл идут детали для печати
    import io, zipfile
    model = zipfile.ZipFile(io.BytesIO(data)).read("3D/3dmodel.model").decode()
    assert "с опорой, печать вверх ногами" in model


def test_thin_spire_with_3mm_gap():
    # антенна/шпиль: кончик в сечении — доли миллиметра; упрощение контура стирало его, полость над моделью
    # пропадала, и при отступе 3 мм одна половина стенок выходила пустой (TypeError в _part)
    spire = trimesh.util.concatenate([trimesh.creation.cone(radius=1.6, height=60, sections=32),
                                      trimesh.creation.cylinder(radius=4, height=3, sections=32).apply_translation([0, 0, 1.5])])
    spire = mold.to_trimesh(mold.to_manifold(spire))
    r = mold.make_mold(spire, "silicone_box", {"shape": "contour", "gap": 3, "wall": 2.0})
    walls = walls_of(r)
    assert len(walls) == 2
    H = r.info["inner_mm"][2]
    for p in walls:
        assert p.mesh.is_watertight and len(p.mesh.split(only_watertight=False)) == 1, p.name
        assert p.mesh.extents[2] == pytest.approx(H, abs=0.1), p.name          # стенка до самого верха
        assert p.overhang_cm2 < 0.2, p.name
    assert r.info["silicone_cm3"] > 0
