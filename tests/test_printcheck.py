"""Послойная проверка модели: что провиснет, что сломается, какие поддержки нужны."""
import httpx
import numpy as np
import pytest
import trimesh

from printhub import slicer
from printhub.analysis import mesh as M
from printhub.analysis.printcheck import check_cast, check_print, support_cost
from printhub.app import create_app

cat, C = trimesh.util.concatenate, trimesh.creation


def box(x, y, z, at):
    return C.box((x, y, z)).apply_translation(at)


def table(span):
    side = span / 2 + 2.5
    return cat([box(5, 20, 20, (-side, 0, 10)), box(5, 20, 20, (side, 0, 10)), box(span + 10, 20, 4, (0, 0, 21.9))])


NECK = cat([C.cylinder(12, 20).apply_translation((0, 0, 10)), C.cylinder(1.5, 10).apply_translation((0, 0, 24)),
            C.icosphere(3, 10).apply_translation((0, 0, 37))])


def kinds(r, support=None):
    return {f.kind for f in r.findings if support is None or f.support == support}


def test_simple_cube_is_ok():
    r = check_print(box(20, 20, 20, (0, 0, 10)))
    assert r.verdict == "ok" and not r.need_support and not r.findings and r.brim_mm == 0


def test_bridges_depend_on_length_and_material():
    short = check_print(table(8))
    assert kinds(short) == {"bridge"} and not short.need_support      # углы граней сказали бы «90° — нужны поддержки»
    assert not check_print(table(12)).need_support and check_print(table(12), material="PETG").need_support
    long = check_print(table(30))
    f = next(f for f in long.findings if f.kind == "bridge")
    assert long.need_support and long.plate_only and "30 мм" in f.text and f.pos[2] == pytest.approx(20, abs=0.5)


def test_ledge_and_island():
    t = check_print(cat([box(10, 10, 30, (0, 0, 15)), box(30, 10, 5, (0, 0, 32.4))]))
    assert "sag" in kinds(t, True) and "10 мм" in t.findings[0].text
    hook = check_print(cat([box(10, 10, 40, (0, 0, 20)), box(30, 10, 5, (10, 0, 38)), box(4, 4, 20, (22, 0, 27))]))
    isl = [f for f in hook.findings if f.kind == "island"]
    assert len(isl) == 1 and isl[0].z == pytest.approx(17, abs=0.5) and isl[0].pos[0] == pytest.approx(22, abs=2.1)
    assert hook.support_type == "tree"


def test_support_type_and_where_it_stands():
    big = check_print(cat([box(20, 20, 20, (0, 0, 10)), box(80, 60, 4, (0, 0, 21.9))]))
    assert big.support_type == "normal" and big.plate_only            # большое плоское нависание, под ним стол
    shelf = check_print(cat([box(60, 60, 5, (0, 0, 2.5)), box(10, 60, 40, (-25, 0, 24)), box(50, 60, 4, (-5, 0, 42))]))
    assert shelf.need_support and not shelf.plate_only                # под полкой — сама модель


def test_weak_spots():
    n = check_print(NECK)
    necks = [f for f in n.findings if f.kind == "neck"]
    assert len(necks) == 1 and n.weak_neck and n.verdict == "attention"
    thin = check_print(cat([box(30, 30, 3, (0, 0, 1.5)), box(30, 0.3, 25, (0, 0, 15))]))
    assert thin.thin_walls and thin.verdict == "fix"
    assert not check_print(cat([box(30, 30, 3, (0, 0, 1.5)), box(30, 1.6, 25, (0, 0, 15))])).thin_walls
    tower = check_print(box(6, 6, 90, (0, 0, 45)))
    assert tower.brim_mm == 8 and "tip" in kinds(tower)
    leaning = check_print(cat([box(6, 6, 20, (0, 0, 10)), box(60, 6, 10, (27, 0, 24.9))]))
    assert any(f.kind == "tip" and f.severity == "error" for f in leaning.findings)
    hollow, inner = C.box((30, 30, 30)), C.box((20, 20, 20))
    inner.invert()
    r = check_print(cat([hollow, inner]), technology="resin")
    assert any(f.kind == "cavity" and "слива" in f.text for f in r.findings) and r.need_support


def test_broken_model_is_not_checked():
    b = box(20, 20, 20, (0, 0, 10))
    r = check_print(trimesh.Trimesh(b.vertices, b.faces[3:], process=False))
    assert not r.checked and r.verdict == "fix" and r.advice


def test_overrides():
    ov, text = slicer.support_overrides("auto", 5.0, "auto", check=check_print(table(8)))
    assert ov == {"enable_support": "0"} and "мосты короткие" in text
    ov, _ = slicer.support_overrides("auto", 0.0, "auto", check=check_print(table(30)))
    assert ov["enable_support"] == "1" and ov["support_on_build_plate_only"] == "1" and ov["support_type"] == "tree(auto)"
    assert slicer.support_overrides("on", 0.0, "auto", check=check_print(table(8)))[0]["enable_support"] == "1"     # просили — ставим
    ov, notes = slicer.check_overrides(check_print(NECK))
    assert ov["wall_loops"] == "4" and notes


def test_orientation_compares_real_supports():
    """Стол ножками вниз: опор почти нет в перевёрнутом виде — его и выбираем."""
    m = table(60)
    up = m.copy().apply_transform(trimesh.transformations.rotation_matrix(np.pi, [1, 0, 0]))
    assert support_cost(up) < 0.1 < support_cost(m)
    out, steps, rep = M.auto_prepare(m, [250, 250, 250], M.PrepareOptions())
    assert support_cost(out) < 0.1 and "опор уйдёт меньше" in next(s for s in steps if s["step"] == "Ориентация")["detail"]
    _, steps, _ = M.auto_prepare(box(20, 20, 20, (0, 0, 10)), [250, 250, 250], M.PrepareOptions())
    assert "оставлена" in next(s for s in steps if s["step"] == "Ориентация")["detail"]


def test_cast_advice():
    f = {x.kind: x.text for x in check_cast(NECK, "silicone_box", gap=3)}
    assert "сломается" in f["neck"] and "gap" in f
    assert "neck" not in {x.kind for x in check_cast(NECK, "two_part", material="silicone")}
    comb = cat([box(40, 20, 5, (0, 0, 2.5))] + [box(4, 20, 30, (x, 0, 19)) for x in (-8, -2.8, 8)])
    assert "slot" in {x.kind for x in check_cast(comb, "silicone_box", gap=8)}
    w = [x for x in check_cast(box(230, 40, 180, (0, 0, 90)), "silicone_box", gap=10, inner_mm=[250, 60, 200], wall=2.4, shape="box")]
    assert "wall" in {x.kind for x in w}
    assert not check_cast(C.icosphere(3, 25), "silicone_box", gap=7)


async def test_endpoints(tmp_path):
    app = create_app(str(tmp_path / "data"))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost/api", timeout=60) as c:
        it = (await c.post("/library", files={"file": ("t.stl", table(12).export(file_type="stl"), "model/stl")})).json()
        assert not (await c.post(f"/library/{it['id']}/mesh/check", json={})).json()["need_support"]
        assert (await c.post(f"/library/{it['id']}/mesh/check", json={"material": "TPU"})).json()["need_support"]
        n = (await c.post("/library", files={"file": ("n.stl", NECK.export(file_type="stl"), "model/stl")})).json()
        r = (await c.post(f"/library/{n['id']}/mold/preview", json={"kind": "silicone_box", "options": {"gap": 7}})).json()
        assert any(a["kind"] == "neck" for a in r["advice"])
        p = (await c.post(f"/library/{n['id']}/prepare", json={"options": {"slice": False, "orient": "none"}})).json()
        assert p["check"]["weak_neck"] and any(s["step"] == "Настройки печати" for s in p["steps"])
