"""Печать: тираж по столам, качество, ошибки словами, оценка результата и что из неё следует, первый слой."""
import asyncio
import json

import pytest
import trimesh

from printhub import hms, slicer
from printhub.analysis.mesh import copy_spots, make_copies
from printhub.db import Database
from printhub.drivers.bambu import BambuDriver
from printhub.manager import REASONS
from printhub.models import PrinterConfig, PrinterState as S
from tests.test_catalog import cube, shop  # noqa: F401 — shop: каталог, слайсер-заглушка и принтеры


# ------------------------------------------------------------------ копии на столе
def test_copies_fit_and_do_not_touch():
    spots, turn = copy_spots([20, 20], [256, 256])
    assert len(spots) == 81 and not turn
    assert spots[0] == (128, 128)                                          # заполняем от середины
    long, turn = copy_spots([200, 30], [220, 250])
    assert len(long) == 6 and not turn
    assert copy_spots([240, 30], [220, 250])[1] is True                     # войдёт только повёрнутой
    corner = [(0, 0, 18, 28)]
    free = copy_spots([20, 20], [256, 256], blocked=corner)[0]
    assert len(free) == 80 and all(x - 10 >= 18 or y - 10 >= 28 for x, y in free)
    assert copy_spots([300, 300], [256, 256]) == ([], False)
    m = make_copies(trimesh.creation.box((20, 30, 10)), 12, [256, 256, 256])
    parts = m.split()
    assert len(parts) == 12 and m.bounds[0][2] == pytest.approx(0) and m.bounds[0].min() >= 0 and m.bounds[1].max() <= 256
    with pytest.raises(ValueError, match="войдёт 4 шт., а нужно 5"):
        make_copies(trimesh.creation.box((100, 100, 10)), 5, [256, 256, 256])


async def test_batch_is_split_between_printers_and_plates(shop):  # noqa: F811
    lid = await shop.add("Кубик.stl", cube(60))
    c = shop.c

    async def batch(qty, action, *pids):
        r = await c.post(f"/library/{lid}/batch", json={"qty": qty, "action": action, "printers": [{"printer_id": p, "options": {"prep": {}}} for p in pids]})
        assert r.status_code == 200, r.text
        return r.json()
    p = await batch(20, "plan", "a1", "n4pro")
    assert p["capacity"] == {"a1": 9, "n4pro": 9} and shop.runs() == []        # план ничего не печатает
    assert [(x["printer_id"], x["copies"], x["now"]) for x in p["plan"]] == \
        [("a1", 9, True), ("n4pro", 9, True), ("a1", 1, False), ("n4pro", 1, False)]
    assert [x["copies"] for x in (await batch(1, "plan", "a1"))["plan"]] == [1]

    await batch(10, "start", "a1")
    for _ in range(300):
        if shop.d["a1"].started:
            break
        await asyncio.sleep(0.02)
    assert shop.d["a1"].started == ["Кубик x9.gcode.3mf"]
    q = (await c.get("/queue")).json()
    assert len(q) == 1 and q[0]["options"]["prep"]["copies"] == 1 and q[0]["auto_start"]     # остаток ждёт «Стол очищен»
    kids = [x for x in (await shop.cards()).values() if x["role"] == "sliced"]
    assert len(kids) == 1 and list(shop.mgr.data_dir.glob("*.stl")) == []                   # временный стол убран
    # готовый файл без исходной модели: по одной штуке на стол
    g = await shop.add("g.gcode", b"; estimated printing time (normal mode) = 1h 0m 0s\nG1 X1 E1\n")
    r = (await c.post(f"/library/{g}/batch", json={"qty": 3, "action": "plan", "printers": [{"printer_id": "n4"}]})).json()
    assert [x["copies"] for x in r["plan"]] == [1, 1, 1]


# ------------------------------------------------------------------ качество
def test_quality_picks_profile_or_tweaks_standard():
    procs = [{"name": n} for n in ("0.08mm Extra Fine @A1", "0.12mm Fine @A1", "0.20mm Standard @A1", "0.20mm Strength @A1", "0.24mm Draft @A1")]
    assert {q: slicer.pick_process(procs, q)[0]["name"].split(" @")[0] for q in slicer.QUALITY} == \
        {"standard": "0.20mm Standard", "fast": "0.24mm Draft", "fine": "0.12mm Fine", "strong": "0.20mm Strength"}
    only = [{"name": "0.20mm Standard @N4"}]
    p, tweak = slicer.pick_process(only, "fine")
    assert p is only[0] and tweak == {"layer_height": "0.12"}
    assert slicer.pick_process(only, "standard")[1] == {} and slicer.pick_process([], "fast")[0] is None
    assert slicer.exclude_areas({"bed_exclude_area": ["0x0", "18x0", "18x28", "0x28"]}) == [(0, 0, 18, 28)]
    assert slicer.exclude_areas({"bed_exclude_area": []}) == slicer.exclude_areas({"bed_exclude_area": ["0x0"]}) == []


async def test_quality_makes_its_own_slice(shop):  # noqa: F811
    lid = await shop.add("q.stl", cube())
    await shop.send(lid, "a1")
    await shop.send(lid, "a1", prep={"quality": "standard", "copies": 1})
    assert len(shop.runs()) == 1                                            # «обычно» — это и есть по умолчанию
    await shop.send(lid, "a1", prep={"quality": "strong"})
    assert len(shop.runs()) == 2 and shop.d["a1"].started[-1] == "q прочно.gcode.3mf"


# ------------------------------------------------------------------ ошибки словами
def test_errors_in_words(tmp_path):
    hms.set_catalog(None)
    assert hms.explain("0700_8011") == "Закончился пластик, AMS 1. Вставьте новую катушку в то же место. Потом нажмите «Продолжить». [0700_8011]"
    assert "AMS 2, лоток 3" in hms.explain("0701220000020001")
    assert "внешней катушке" in hms.explain("07FF8011") and "AMS" not in hms.explain("07FF8001").split("[")[0]
    assert hms.explain("03001A0000020002").startswith("Сопло забито")
    assert hms.explain("0C0003000003000B") == ""                            # «проверяю первый слой» — не ошибка
    assert hms.explain("0300DEAD") == "Ошибка 0300_DEAD"
    (tmp_path / "hms_ru_22E.json").write_text(json.dumps({"data": {"device_error": {"ver": 1, "ru": [{"ecode": "0300DEAD", "intro": "Что-то\nредкое."}]}}}), "utf-8")
    hms.set_catalog(tmp_path)
    try:
        assert hms.explain("0300dead", "03919A") == "Что-то редкое. [0300_DEAD]"
        (tmp_path / "hms_ru_22E.json").write_text("{", "utf-8")
        hms.set_catalog(None)
        hms.set_catalog(tmp_path)
        assert hms.explain("0300DEAD") == "Ошибка 0300_DEAD"                 # битый справочник не мешает
    finally:
        hms.set_catalog(None)
    codes = [pat for pat, _, _ in hms.KNOWN]
    assert len(codes) == len(set(codes))


async def test_bambu_status_error_text():
    d = BambuDriver(PrinterConfig(id="a", name="A", kind="bambu", host="h", serial="03919A000000001"))
    d.report = {"gcode_state": "PAUSE", "print_error": 0x07008011, "hms": [{"attr": 0x07002000, "code": 0x00020001}, {"attr": 0x0C000300, "code": 0x0003000B}]}
    await d._apply()
    assert d.status.error.count("Закончился пластик") == 2 and "лоток 1" in d.status.error and "0C00" not in d.status.error


# ------------------------------------------------------------------ оценка результата
async def test_bad_result_changes_next_print(shop):  # noqa: F811
    lid = await shop.add("v.stl", cube())
    d, c = shop.d["a1"], shop.c
    await shop.send(lid, "a1")

    async def state(s, **kw):
        d.status.state = s
        for k, v in kw.items():
            setattr(d.status, k, v)
        await shop.mgr._on_update(d)
    await state(S.PRINTING, filename="v", progress=10.0)
    assert shop.mgr.snapshot("a1")["last_job"] is None
    await state(S.FINISHED, progress=100.0)
    job = shop.mgr.snapshot("a1")["last_job"]
    assert job["status"] == "finished" and not job["result"]
    assert (await c.post(f"/jobs/{job['id']}/result", json={"result": "bad", "reason": "чушь"})).status_code == 400
    assert (await c.post("/jobs/999/result", json={"result": "good"})).status_code == 404
    assert (await c.post(f"/jobs/{job['id']}/result", json={"result": "bad", "reason": "adhesion"})).status_code == 200
    st = (await c.get("/stats")).json()
    assert st["total"]["finished"] == 0 and st["bad"] == [{"printer_name": "A1", "reason": "adhesion", "n": 1}]
    t = {x["printer_id"]: x["last_bad"] for x in (await c.get(f"/library/{lid}/targets")).json()["targets"]}
    assert t["a1"]["fix"] == "brim" and "кайму" in t["a1"]["tip"] and t["n4pro"] is None
    await state(S.IDLE)
    assert (await shop.send(lid, "a1", prep={"fix": ["brim"]}))["status"] == "done" and len(shop.runs()) == 2     # нарезано заново, с каймой
    # следующая печать удалась — предупреждать больше не о чем
    await state(S.PRINTING, filename="v")
    await state(S.FINISHED, progress=100.0)
    await c.post(f"/jobs/{shop.mgr.snapshot('a1')['last_job']['id']}/result", json={"result": "good"})
    assert next(x for x in (await c.get(f"/library/{lid}/targets")).json()["targets"] if x["printer_id"] == "a1")["last_bad"] is None
    assert {r["id"] for r in (await c.get("/reasons")).json()} == set(REASONS)


async def test_first_layer_photo_once(tmp_path, shop):  # noqa: F811
    from printhub.models import Capabilities
    d, sent = shop.d["n4"], []

    async def note(drv, event):
        sent.append(event)
    shop.mgr._notify = note
    d.capabilities = lambda: Capabilities(camera=True)

    async def layer(n, state=S.PRINTING):
        d.status.state, d.status.layer, d.status.filename = state, n, "x"
        await shop.mgr._on_update(d)
        await asyncio.sleep(0)
    for n in (0, 1, 2, 3):
        await layer(n)
    assert sent == []                                                       # Telegram не настроен — снимать незачем
    shop.db.update_settings({"telegram_token": "t", "telegram_chat_id": "1"})
    await layer(100, S.FINISHED)
    sent.clear()
    for n in (1, 2, 2, 3, 4):
        await layer(n)
    assert sent == ["first_layer"]


def test_verdict_uses_last_rated_job(tmp_path):
    db = Database(tmp_path / "d.sqlite3")
    for res in ("bad", "good", ""):
        j = db.start_job("p", "P", "f", "lib")
        assert not db.rate_job(j, "good", "")                               # ещё печатается
        db.finish_job(j, "finished")
        db.rate_job(j, res, "")
    assert db.last_verdict(["lib"], ["p"])["result"] == "good" and db.last_verdict(["lib"], ["x"]) is None and db.last_verdict([], ["p"]) is None


async def test_queue_waits_while_file_is_being_prepared(shop):  # noqa: F811
    """Модель ещё режется, а человек уже нажал «Стол очищен»: второе задание на тот же стол не уходит."""
    lid = await shop.add("w.stl", cube())
    real, gate = shop.mgr.slice_for, asyncio.Event()

    async def slow(*a):
        await gate.wait()
        return await real(*a)
    shop.mgr.slice_for = slow
    shop.db.add_queue(lid, "a1", auto_start=True)
    tid = await shop.mgr.send_file("a1", lid)
    shop.mgr.set_ready("a1")
    await shop.mgr.check_queue("a1")
    assert len(shop.mgr.transfers) == 1 and shop.db.list_queue()[0]["status"] == "queued"
    with pytest.raises(Exception, match="уже отправляется"):
        await shop.mgr.send_file("a1", lid)
    gate.set()
    for _ in range(300):
        if shop.mgr.transfers[tid]["status"] == "done":
            break
        await asyncio.sleep(0.02)
    assert len(shop.d["a1"].started) == 1
    # не вышло подготовить — стол остаётся таким, каким был
    async def broken(*a):
        raise RuntimeError("нет")
    shop.mgr.slice_for = broken
    for was in (True, False):
        shop.mgr.set_ready("n4pro", was)
        await shop.mgr.send_file("n4pro", lid)
        await asyncio.sleep(0.05)
        assert shop.mgr.ready_flags["n4pro"] is was
