"""Каталог — общее хранилище: печать модели на любом принтере, нарезки внутри модели, метки принтеров, папки."""
import asyncio
import json
import stat
import sys
import zipfile

import httpx
import pytest
import trimesh

from printhub.app import create_app
from printhub.db import Database
from printhub.manager import _has_triangles, _same_model
from printhub.models import Capabilities, FileEntry, PrinterConfig, PrinterState as S, PrinterStatus

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="слайсер-заглушка для POSIX")

# слайсер-заглушка: считает запуски и пишет в файл модель принтера из профиля
ORCA = """#!{py}
import sys, json, zipfile, os
a = sys.argv[1:]
out = a[a.index('--outputdir') + 1]; name = a[a.index('--export-3mf') + 1]
m = json.load(open(a[a.index('--load-settings') + 1].split(';')[0]))
log = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'runs')
open(log, 'a').write(m['name'] + '\\n')
with zipfile.ZipFile(os.path.join(out, name), 'w') as z:
    z.writestr('Metadata/plate_1.gcode', '; total estimated time: 42m 0s\\nG1 X1 E1\\n')
    z.writestr('Metadata/project_settings.config', json.dumps({{'printer_model': m['name'].replace(' 0.4 nozzle', '')}}))
    z.writestr('Metadata/slice_info.config', '<config><plate><metadata key="index" value="1"/><metadata key="prediction" value="2520"/><metadata key="weight" value="12.5"/></plate></config>')
"""


class Drv:
    title, last_error, kind = "fake", "", "moonraker"

    def __init__(self, cfg, accepts=(".gcode",), files=()):
        self.cfg, self.accepts, self.files = cfg, accepts, list(files)
        self.status = PrinterStatus(state=S.IDLE)
        self.sent, self.started = [], []

    def capabilities(self):
        return Capabilities(upload=True, start=True, files=True)

    def accepted_extensions(self):
        return self.accepts

    async def upload(self, local, remote, progress=None):
        self.sent.append((remote, open(local, "rb").read()))
        self.files.append(FileEntry(remote, remote))
        return remote

    async def start_print(self, remote, options=None):
        assert "prep" not in options
        self.started.append(remote)

    async def list_files(self):
        return self.files

    async def delete_file(self, path):
        self.files = [f for f in self.files if f.path != path]

    async def stop(self):
        pass


@pytest.fixture
async def shop(tmp_path):
    """Каталог, слайсер и три принтера: A1, Neptune 4 Pro и принтер без профиля в слайсере."""
    prof = tmp_path / "profiles"
    for vendor, model in (("BBL", "Bambu Lab A1"), ("Elegoo", "Elegoo Neptune 4 Pro")):
        for kind in ("machine", "process", "filament"):
            (prof / vendor / kind).mkdir(parents=True)
        nozzle = f"{model} 0.4 nozzle"
        (prof / vendor / "machine" / f"{nozzle}.json").write_text(json.dumps({"name": nozzle, "type": "machine"}))
        (prof / vendor / "process" / "p.json").write_text(json.dumps({"name": f"0.20mm Standard @{model}", "type": "process", "compatible_printers": [nozzle]}))
        (prof / vendor / "filament" / "f.json").write_text(json.dumps({"name": f"Generic PLA @{model}", "type": "filament", "compatible_printers": [nozzle]}))
    orca = tmp_path / "orca-slicer"
    orca.write_text(ORCA.format(py=sys.executable))
    orca.chmod(orca.stat().st_mode | stat.S_IEXEC)
    app = create_app(str(tmp_path / "data"))
    app.state.db.update_settings({"slicer_path": str(orca), "slicer_profiles_dir": str(prof)})
    drv = {}
    for pid, model, accepts, bv in (("a1", "Bambu Lab A1", (".gcode.3mf", ".3mf", ".gcode"), [256, 256, 256]),
                                    ("n4", "Elegoo Neptune 4 / 4 Pro", (".gcode",), [225, 225, 265]),
                                    ("n4pro", "Elegoo Neptune 4 Pro", (".gcode",), [225, 225, 265]), ("vor", "Voron", (".gcode",), [100, 100, 100])):
        cfg = PrinterConfig(id=pid, name=pid.upper(), kind="moonraker", host=pid, model=model, build_volume=bv)
        app.state.db.save_printer(cfg)
        drv[pid] = app.state.mgr.drivers[pid] = Drv(cfg, accepts)

    class Shop:
        db, mgr, d = app.state.db, app.state.mgr, drv
        c = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost/api", timeout=60)

        def runs(self):
            f = tmp_path / "runs"
            return f.read_text().split("\n")[:-1] if f.exists() else []

        async def add(self, name, data, **params):
            return (await self.c.post("/library", params=params, files={"file": (name, data, "model/stl")})).json()["id"]

        async def send(self, lid, pid, start=True, **options):
            r = await self.c.post(f"/library/{lid}/send", json={"printer_id": pid, "start": start, "options": options})
            assert r.status_code == 200, r.text
            for _ in range(400):
                t = self.mgr.transfers[r.json()["transfer_id"]]
                if t["status"] in ("done", "error"):
                    return t
                await asyncio.sleep(0.02)
            raise AssertionError(t)

        async def cards(self):
            return {i["id"]: i for i in (await self.c.get("/library")).json()}
    s = Shop()
    async with s.c:
        yield s
    await app.state.mgr.stop()


def cube(side=20.0):
    return trimesh.creation.box((side, side, side)).export(file_type="stl")


async def test_model_prints_on_any_printer(shop):
    lid = await shop.add("Кубик.stl", cube(), folder="Подарки")
    t = {x["printer_id"]: x for x in (await shop.c.get(f"/library/{lid}/targets")).json()["targets"]}
    assert t["a1"]["mode"] == t["n4pro"]["mode"] == "slice" and t["vor"]["mode"] == "no" and "профил" in t["vor"]["why"]

    assert (await shop.send(lid, "a1"))["status"] == "done"
    assert (await shop.send(lid, "n4pro"))["status"] == "done"
    assert shop.d["a1"].started == ["Кубик.gcode.3mf"] and shop.d["n4pro"].started == ["Кубик.gcode"]
    assert shop.runs() == ["Bambu Lab A1 0.4 nozzle", "Elegoo Neptune 4 Pro 0.4 nozzle"]

    # второй раз с теми же настройками — готовая нарезка; другой пластик — новая
    assert (await shop.send(lid, "a1", prep={"material": "PLA"}))["status"] == "done" and len(shop.runs()) == 2
    await shop.send(lid, "a1", prep={"material": "PETG"})
    assert len(shop.runs()) == 3

    # всё это лежит внутри одной карточки, в той же папке
    cards = await shop.cards()
    kids = [c for c in cards.values() if c["source_id"] == lid]
    assert len(cards) == 1 + len(kids) and sorted(k["role"] for k in kids) == ["prepared", "sliced", "sliced", "sliced"]
    assert {k["folder"] for k in kids} == {"Подарки"}
    # нарезку под A1 отправляют на Neptune — режется заново из исходной модели, а не уходит чужой G-code
    a1_file = next(k["id"] for k in kids if k["for_model"] == "Bambu Lab A1")
    n = len(shop.runs())
    assert (await shop.send(a1_file, "n4pro"))["status"] == "done" and len(shop.runs()) == n      # такая уже была
    # удалили модель — ушли и нарезки, файлы на диске тоже
    await shop.c.delete(f"/library/{lid}")
    assert await shop.cards() == {} and list(shop.mgr.library_dir.iterdir()) == []


async def test_printer_tags(shop):
    lid = await shop.add("Ваза.stl", cube())
    assert (await shop.cards())[lid]["printers"] == {}
    await shop.send(lid, "n4pro")
    # на Neptune файл лежит; «Neptune 4 / 4 Pro» — та же модель, нарезка подойдёт и ей; A1 — ещё нет
    assert (await shop.cards())[lid]["printers"] == {"n4pro": "on", "n4": "ready"}
    # файл с таким именем уже был на A1 (загрузили из Bambu Studio)
    shop.d["a1"].files.append(FileEntry("ваза_plate_1.gcode", "/cache/ваза_plate_1.gcode"))
    await shop.c.get("/printers/a1/files")
    assert (await shop.cards())[lid]["printers"]["a1"] == "on"
    # удалили с принтера — метка сменилась на «нарезка готова»
    await shop.c.delete("/printers/n4pro/files", params={"path": "Ваза.gcode"})
    assert (await shop.cards())[lid]["printers"]["n4pro"] == "ready"


async def test_foreign_file_and_limits(shop, tmp_path):
    g = await shop.add("чужой.gcode", b"; printer_model = Bambu Lab A1\n; estimated printing time (normal mode) = 1h 0m 0s\nG1 X1 E1\n")
    t = {x["printer_id"]: x for x in (await shop.c.get(f"/library/{g}/targets")).json()["targets"]}
    assert t["a1"]["mode"] == "ready" and t["n4pro"]["mode"] == "other" and "исходной модели" in t["n4pro"]["why"]
    big = await shop.add("большой.stl", cube(300))
    assert "больше области" in {x["printer_id"]: x for x in (await shop.c.get(f"/library/{big}/targets")).json()["targets"]}["a1"]["why"]
    # не получилось подготовить — понятная ошибка, на принтер ничего не ушло
    r = await shop.send(big, "a1")
    assert r["status"] == "error" and "не помещается" in r["error"] and shop.d["a1"].sent == []


async def test_queue_accepts_models(shop):
    lid = await shop.add("m.stl", cube())
    await shop.c.post("/queue", json={"library_id": lid, "printer_id": "a1", "auto_start": True})
    shop.mgr.set_ready("a1")
    await shop.mgr.check_queue("a1")
    for _ in range(300):
        if shop.d["a1"].started:
            break
        await asyncio.sleep(0.02)
    assert shop.d["a1"].started == ["m.gcode.3mf"]


async def test_rename_and_folders(shop):
    lid = await shop.add("a.stl", cube())
    r = (await shop.c.put(f"/library/{lid}", json={"name": "Слон/../х.stl", "folder": "  Для   Асель "})).json()
    assert r["filename"].endswith(".stl") and "/" not in r["filename"] and r["folder"] == "Для Асель"
    assert (await shop.c.get(f"/library/{lid}/download")).status_code == 200
    assert (await shop.c.put(f"/library/{lid}", json={"name": " .. "})).status_code == 400


def test_same_model():
    assert _same_model("Elegoo Neptune 4 Pro", "Elegoo Neptune 4 / 4 Pro") and _same_model("Bambu Lab A1", "A1")
    assert _same_model("Anycubic Kobra 3 V2", "Anycubic Kobra 3 / 3 V2") and _same_model("Bambu Lab A1 0.4 nozzle", "Bambu Lab A1")
    assert not _same_model("Bambu Lab A1", "Bambu Lab A1 mini") and not _same_model("Klipper", "Klipper") and not _same_model("", "")


def test_old_database_and_3mf_geometry(tmp_path):
    import sqlite3
    c = sqlite3.connect(tmp_path / "p.sqlite3")
    c.execute("CREATE TABLE library (id TEXT PRIMARY KEY, filename TEXT NOT NULL, stored_path TEXT NOT NULL, kind TEXT NOT NULL, "
              "technology TEXT DEFAULT '', size INTEGER, uploaded_at REAL, analysis TEXT, thumbnail TEXT, notes TEXT DEFAULT '')")
    c.execute("INSERT INTO library(id, filename, stored_path, kind) VALUES('x', 'a.stl', '/a.stl', 'mesh')")
    c.commit()
    c.close()
    assert Database(tmp_path / "p.sqlite3").list_library()[0]["folder"] == ""
    for name, body, want in (("full", "<mesh><triangles><triangle v1='0'/></triangles></mesh>", True), ("cut", "<model/>", False)):
        with zipfile.ZipFile(tmp_path / name, "w") as z:
            z.writestr("3D/3dmodel.model", body)
        assert _has_triangles(str(tmp_path / name)) is want


def test_second_slicer_is_used_when_first_does_not_know_printer(tmp_path, monkeypatch):
    from printhub import slicer

    def profiles(path, folder, model, material="PLA", quality="standard"):
        return {"machine": {"path": "m"}} if path == "/orca" and "Centauri" in model else {"error": "нет профиля"}
    monkeypatch.setattr(slicer, "auto_profiles", profiles)
    monkeypatch.setattr(slicer, "find_slicers", lambda custom="": [{"path": "/bambu"}, {"path": "/orca"}])
    r = slicer.slicer_for("/bambu", "/свои-профили", "Elegoo Centauri Carbon")
    assert r["slicer"] == "/orca" and r["profiles_dir"] == "" and "error" not in r
    r = slicer.slicer_for("/bambu", "/свои-профили", "Неизвестный")
    assert r["error"] and r["slicer"] == "/bambu"
