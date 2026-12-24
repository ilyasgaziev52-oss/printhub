"""Производство из гипса: формы и их ресурс, себестоимость изделия, расчёт партии, API."""
import asyncio

import httpx

from printhub.app import create_app
from printhub.db import Database
from printhub.production import ProductionStore, mold_state, plan_batch, product_cost


def _store(tmp_path):
    db = Database(tmp_path / "db.sqlite")
    st = ProductionStore(db)
    mats = {m["type"]: m for m in db.list_materials() if m["technology"] == "casting"}
    # гипс 400 ₸/кг, 20 кг; силикон 9 000 ₸/кг, 2 кг; лак 3 000 ₸/кг, 1 кг
    for t, price, rem in (("гипс", 400, 20000), ("силикон", 9000, 2000), ("лак", 3000, 1000)):
        db.save_material({**mats[t], "price": price, "remaining_g": rem})
    mats = {m["type"]: m for m in db.list_materials() if m["technology"] == "casting"}
    return db, st, mats


def test_seed_casting_materials_once(tmp_path):
    db = Database(tmp_path / "db.sqlite")
    ProductionStore(db)
    ProductionStore(db)
    casting = [m for m in db.list_materials() if m["technology"] == "casting"]
    assert sorted(m["type"] for m in casting) == ["гипс", "лак", "силикон"]


def test_casts_count_wear_and_plaster(tmp_path):
    db, st, mats = _store(tmp_path)
    p = st.save_product({"name": "Шкатулка-асык", "plaster_g": "200", "plaster_material_id": str(mats["гипс"]["id"])})
    m = st.save_mold({"name": "Асык №1", "product_id": str(p["id"]), "cavities": 2, "life": 10, "silicone_g": 450,
                      "silicone_material_id": mats["силикон"]["id"]}, take_silicone=True)
    assert m["product_id"] == p["id"] and m["cavities"] == 2 and m["made_at"]
    assert db.get_material(mats["силикон"]["id"])["remaining_g"] == 2000 - 450      # силикон списан
    m = st.add_casts(m["id"], 7, defects=1, note="смена 1")
    assert m["casts"] == 7 and mold_state(m) == {"wear": 0.7, "left": 3, "state": "ok"}
    assert db.get_material(mats["гипс"]["id"])["remaining_g"] == 20000 - 7 * 2 * 200  # гипс: заливки × гнёзда × г
    m = st.add_casts(m["id"], 1)
    assert mold_state(m)["state"] == "soon"
    m = st.add_casts(m["id"], 2)
    assert mold_state(m)["state"] == "worn" and mold_state(m)["left"] == 0
    assert [r["casts"] for r in st.cast_log(m["id"])] == [2, 1, 7]
    st.save_mold({"id": m["id"], "status": "retired"})
    assert mold_state(st.mold(m["id"]))["state"] == "retired"


def test_product_cost_breakdown(tmp_path):
    db, st, mats = _store(tmp_path)
    p = st.save_product({"name": "Асык", "plaster_g": 200, "plaster_material_id": mats["гипс"]["id"],
                         "paint_g": 10, "paint_material_id": mats["лак"]["id"], "labor_min": 6, "packaging": 150,
                         "defect_pct": 10, "markup_pct": 100})
    st.save_mold({"name": "Ф1", "product_id": p["id"], "cavities": 1, "life": 50, "silicone_g": 500,
                  "silicone_material_id": mats["силикон"]["id"]})
    c = product_cost(p, st.molds(), {m["id"]: m for m in db.list_materials()}, labor_per_hour=1500)
    # гипс 200 г × 0,4 = 80; форма 500 г × 9 = 4500 / 50 = 90; лак 10 × 3 = 30; работа 6 мин = 150; упаковка 150
    assert c["parts"] == {"plaster": 80.0, "mold": 90.0, "paint": 30.0, "labor": 150.0, "packaging": 150.0, "extra": 0.0}
    assert c["cost"] == 550.0 and c["price"] == 1100 and c["missing"] == []
    c0 = product_cost({**p, "labor_min": 6}, [], {}, labor_per_hour=0)
    assert "цена гипса" in c0["missing"] and "ставка работы" in c0["missing"]


def test_plan_batch_deadline_wear_and_materials(tmp_path):
    db, st, mats = _store(tmp_path)
    p = st.save_product({"name": "Асык", "plaster_g": 200, "plaster_material_id": mats["гипс"]["id"],
                         "defect_pct": 0, "casts_per_day": 3})
    for i in range(2):
        st.save_mold({"name": f"Ф{i}", "product_id": p["id"], "cavities": 2, "life": 40, "casts": 30, "silicone_g": 500,
                      "silicone_material_id": mats["силикон"]["id"]})
    m = {x["id"]: x for x in db.list_materials()}
    r = plan_batch(p, 120, 5, st.molds(), m, 0)
    # 120 шт / 2 гнезда = 60 заливок; в день 2 формы × 2 × 3 = 12 шт → 10 дней; к 5 дням нужно 4 формы
    assert r["casts"] == 60 and r["days_with_current"] == 10
    assert r["molds_needed_for_deadline"] == 4 and r["molds_to_add_for_deadline"] == 2
    # ресурса осталось 2 × 10 = 20 заливок из 60 → ещё 40 / 40 = 1 форма, но к сроку нужно +2 → 2 новых
    assert r["mold_casts_left"] == 20 and r["new_molds"] == 2
    plaster = next(x for x in r["materials"] if x["what"] == "Гипс")
    assert plaster["need_g"] == 24000 and plaster["have_g"] == 20000 and plaster["buy_g"] == 4000
    sil = next(x for x in r["materials"] if x["what"].startswith("Силикон"))
    assert sil["need_g"] == 1000
    assert any("К сроку не успеть" in w for w in r["warnings"]) and any("Гипс" in w for w in r["warnings"])
    r2 = plan_batch(p, 10, None, st.molds(), m, 0)
    assert r2["new_molds"] == 0 and not r2["warnings"]


def test_production_api(tmp_path):
    async def main():
        app = create_app(str(tmp_path / "data"))
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://localhost/api") as c:
            d = (await c.get("/production")).json()
            gyps = next(m for m in d["materials"] if m["type"] == "гипс")
            await c.post("/materials", json={**gyps, "price": 500, "remaining_g": 10000})
            r = await c.post("/production/products", json={"name": "Асык", "plaster_g": 150,
                                                            "plaster_material_id": gyps["id"], "rever_product_id": "P-77"})
            pid = r.json()["product"]["id"]
            assert (await c.post("/production/products", json={"name": " "})).status_code == 400
            r = await c.post("/production/molds", json={"name": "Асык №1", "product_id": pid, "cavities": 1, "life": 20})
            mid = r.json()["mold"]["id"]
            d = (await c.post(f"/production/molds/{mid}/casts", json={"casts": 4, "defects": 1})).json()
            mold = next(m for m in d["molds"] if m["id"] == mid)
            assert mold["casts"] == 4 and mold["left"] == 16 and mold["state"] == "ok"
            assert next(m for m in d["materials"] if m["id"] == gyps["id"])["remaining_g"] == 10000 - 4 * 150
            assert (await c.get(f"/production/molds/{mid}/log")).json()[0]["defects"] == 1
            plan = (await c.post("/production/plan", json={"product_id": pid, "qty": 30, "days": ""})).json()
            assert plan["casts"] >= 30 and plan["molds_active"] == 1
            s = (await c.get("/production/summary")).json()
            assert s["products"][0]["rever_product_id"] == "P-77" and s["molds"][0]["left"] == 16
            await c.put("/settings", json={"cast_labor_per_hour": 1200})
            assert (await c.get("/production")).json()["labor_per_hour"] == 1200
            assert (await c.delete(f"/production/molds/{mid}")).json()["molds"] == []
    asyncio.run(main())
