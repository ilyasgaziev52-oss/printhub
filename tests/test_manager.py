"""Очередь и учёт: зависания, пропажа связи, печать не из REVER 3D, смола, уведомления, копии базы."""
import asyncio
import sqlite3
import time

import pytest

from printhub import manager as M
from printhub.db import Database
from printhub.drivers.base import DriverError
from printhub.manager import PrinterManager, _same_file
from printhub.models import Capabilities, FileEntry, MaterialSlot, PrinterConfig, PrinterState as S, PrinterStatus


class Drv:
    title, last_error = "fake", ""

    def __init__(self, cfg, mgr):
        self.cfg, self.mgr, self.status = cfg, mgr, PrinterStatus()
        self.printed, self.files, self.info, self.upload_error = [], [], {}, None
        mgr.drivers[cfg.id] = self

    def capabilities(self):
        return Capabilities(upload=True, start=True, previews=bool(self.files))

    def accepted_extensions(self):
        return (".gcode", ".goo")

    async def upload(self, local, remote, progress=None):
        if self.upload_error:
            raise DriverError(self.upload_error)
        return remote

    async def start_print(self, remote, options=None):
        self.printed.append(remote)

    async def list_files(self):
        return self.files

    async def file_previews(self, files):
        return {f.path: self.info for f in files}

    async def set(self, state, **kw):
        self.status.state = state
        for k, v in kw.items():
            setattr(self.status, k, v)
        await self.mgr._on_update(self)

    async def stop(self):
        pass


class Env:
    def __init__(self, tmp_path):
        self.dir = tmp_path
        self.db = Database(tmp_path / "p.sqlite3")
        self.db.seed_materials()
        self.notes = []
        self.restart()

    def printer(self, pid="p1", **kw):
        cfg = PrinterConfig(**{"id": pid, "kind": "moonraker", "host": pid, "name": pid, **kw})
        self.db.save_printer(cfg)
        return Drv(cfg, self.mgr)

    def restart(self):
        self.mgr = PrinterManager(self.db, self.dir)

        async def note(drv, event):
            self.notes.append(event)
        self.mgr._notify = note
        self.db.recover_queue()

    def item(self, lid, kind="gcode", name=None, **an):
        f = self.dir / (name or f"{lid}.gcode")
        f.write_text("G28")
        a = {"kind": kind, **an} if an else {"kind": "gcode", "gcode": {"time_s": 3600, "filament_g": 50}}
        self.db.add_library_item({"id": lid, "filename": f.name, "stored_path": str(f), "kind": kind, "size": 3, "analysis": a})
        return lid

    def queue(self):
        return {q["library_id"]: (q["status"], q["message"]) for q in self.db.list_queue()}

    def job(self):
        return self.db.list_jobs()[0]


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path)


async def settle():
    await asyncio.sleep(0.05)


async def test_queue_skips_bad_file(env):
    p = env.printer()
    env.item("model", kind="mesh", name="m.stl", mesh={})
    env.item("ok")
    await p.set(S.IDLE)
    for lid in ("model", "ok"):
        env.db.add_queue(lid, "p1", auto_start=True)
    env.mgr.set_ready("p1")
    await env.mgr.check_queue("p1")
    await settle()
    assert env.queue()["model"][0] == "failed" and "3D-модель" in env.queue()["model"][1]
    assert env.queue()["ok"][0] == "started" and p.printed == ["ok.gcode"]
    assert env.mgr.ready_flags["p1"] is False


async def test_queue_item_closes_with_print(env):
    p = env.printer()
    await p.set(S.IDLE)
    for lid, end, want in (("a", S.FINISHED, None), ("b", S.CANCELLED, "failed")):
        env.item(lid)
        env.db.add_queue(lid, "p1", auto_start=True)
        env.mgr.set_ready("p1")
        await env.mgr.check_queue("p1")
        await settle()
        await p.set(S.PRINTING, filename=f"{lid}.gcode", progress=50.0)
        await p.set(end)
        assert (env.queue().get(lid) or (None,))[0] == want


async def test_queue_after_failed_upload_and_restart(env):
    p = env.printer()
    env.item("a")
    await p.set(S.IDLE)
    p.upload_error = "нет места"
    qid = env.db.add_queue("a", "p1", auto_start=True)
    env.mgr.set_ready("p1")
    await env.mgr.check_queue("p1")
    await settle()
    assert env.queue()["a"] == ("failed", "нет места") and env.mgr.ready_flags["p1"]      # стол по-прежнему свободен
    env.db.update_queue(qid, status="uploading")
    env.restart()
    assert env.queue()["a"][0] == "failed"
    # принтер занят — задание не виновато, остаётся ждать
    env.db.update_queue(qid, status="queued")
    p = env.printer()
    await p.set(S.PRINTING, filename="x")
    with pytest.raises(DriverError):
        await env.mgr.start_queue_item(qid)
    assert env.queue()["a"][0] == "queued"


async def test_any_suitable_printer(env):
    a1 = env.printer("a1", model="Bambu Lab A1")
    mini = env.printer("mini", model="Bambu Lab A1 mini")
    env.item("f", gcode={"time_s": 60, "slicer": {"printer_model": "Bambu Lab A1 mini"}})
    env.item("unknown", gcode={"time_s": 60})
    for d in (a1, mini):
        await d.set(S.IDLE)
    assert env.mgr.suggest_printer(env.db.get_library_item("f")) == "mini"
    assert env.mgr.suggest_printer(env.db.get_library_item("unknown")) == ""       # чей файл — неизвестно, не рискуем
    env.db.add_queue("f", None, auto_start=True)
    env.db.add_queue("unknown", None, auto_start=True)
    for d in (a1, mini):
        env.mgr.set_ready(d.cfg.id)
        await env.mgr.check_queue(d.cfg.id)
    await settle()
    assert a1.printed == [] and mini.printed == ["f.gcode"] and env.queue()["unknown"][0] == "queued"


@pytest.mark.parametrize("state", [S.FINISHED, S.IDLE])
async def test_finished_while_computer_was_off(env, state):
    p = env.printer()
    await p.set(S.PRINTING, filename="x", progress=50.0, remaining_s=1800.0)
    env.db._exec("UPDATE jobs SET started_at=started_at-54000, seen_at=seen_at-52200, eta_at=eta_at-52200")   # 15 ч назад
    env.restart()
    p = env.printer()
    await p.set(state, progress=100.0 if state == S.FINISHED else 0.0)
    j = env.job()
    assert j["status"] == "finished" and j["duration_s"] == pytest.approx(3600, abs=5)       # 30 мин + обещанные 30
    assert j["ended_at"] == pytest.approx(time.time() - 50400, abs=5)


async def test_really_cancelled_while_offline(env):
    p = env.printer()
    await p.set(S.PRINTING, filename="x", progress=10.0, remaining_s=9000.0)
    await p.set(S.OFFLINE)
    await p.set(S.IDLE, progress=0.0)
    assert env.job()["status"] == "cancelled"


async def test_resin_and_partial_usage(env):
    p = env.printer(technology="resin")
    mat = next(m for m in env.db.list_materials() if m["technology"] == "resin" and m["density"] == 1.10)
    env.item("r", kind="resin", name="r.goo", resin={"print_time_s": 3600, "volume_ml": 100})
    await p.set(S.IDLE)
    await env.mgr.send_file("p1", "r", material_id=mat["id"])
    await settle()
    await p.set(S.PRINTING, filename="r.goo", progress=40.0)
    await p.set(S.CANCELLED, progress=0.0)              # после отмены принтер показывает 0%
    assert env.job()["material_ml"] == pytest.approx(40)
    assert env.db.get_material(mat["id"])["remaining_g"] == pytest.approx(1000 - 44)


async def test_print_started_elsewhere_gets_grams(env, monkeypatch):
    monkeypatch.setattr(M, "USAGE_DELAY_S", 0)
    p = env.printer()
    p.files = [FileEntry("Ваза большая.gcode.3mf", "/Ваза большая.gcode.3mf", 10, 1.0), FileEntry("other.gcode", "/o", 1, 9.0)]
    p.info = {"weight_g": 80.0, "time_s": 100}
    p.status.materials = [MaterialSlot("1", type="PETG", active=True), MaterialSlot("2", type="PLA")]
    await p.set(S.PRINTING, filename="Ваза_большая", progress=1.0)
    await p.set(S.FINISHED, progress=100.0)
    await settle()
    petg = next(m for m in env.db.list_materials() if m["type"] == "PETG")
    j = env.job()
    assert j["material_g"] == 80 and j["cost"] > 100 and j["material_id"] == petg["id"] and petg["remaining_g"] == 920


async def test_notifications_without_noise(env, monkeypatch):
    monkeypatch.setattr(M, "OFFLINE_NOTIFY_S", 0.1)
    for _ in range(3):
        env.restart()
        await env.printer().set(S.ERROR, filename="old")
    assert env.notes == []
    p = env.printer("p2")
    await p.set(S.PRINTING, filename="a")
    for _ in range(3):
        await p.set(S.OFFLINE)
        await p.set(S.PRINTING)
    await asyncio.sleep(0.2)
    assert env.notes == []
    await p.set(S.OFFLINE)
    await asyncio.sleep(0.2)
    assert env.notes == ["offline"]
    await p.set(S.PRINTING)
    await p.set(S.ERROR)
    assert env.notes == ["offline", "error"]


def test_same_file():
    assert _same_file("Ваза большая.gcode.3mf", "Ваза_большая") and _same_file("/gcodes/a.gcode", "A.gcode")
    assert _same_file("box.gcode.3mf", "box_plate_2.gcode")
    assert not _same_file("box.gcode", "gift_box_v2.gcode") and not _same_file("box.gcode", "box_v2.gcode")
    assert not _same_file("", "a.gcode")


def test_backup_and_old_database(tmp_path):
    old = sqlite3.connect(tmp_path / "p.sqlite3")
    old.execute("CREATE TABLE jobs (id INTEGER PRIMARY KEY AUTOINCREMENT, printer_id TEXT, printer_name TEXT, filename TEXT, "
                "library_id TEXT, started_at REAL, ended_at REAL, status TEXT, duration_s REAL, material_g REAL, material_ml REAL, "
                "material_id INTEGER, cost REAL, notes TEXT DEFAULT '')")
    old.execute("INSERT INTO jobs(filename, status) VALUES('старое', 'finished')")
    old.commit()
    old.close()
    db = Database(tmp_path / "p.sqlite3")
    db.start_job("p", "P", "новое", plate=2, queue_id=5)
    assert [(j["filename"], j["plate"]) for j in db.list_jobs()] == [("новое", 2), ("старое", 1)]
    b = tmp_path / "backups"
    b.mkdir()
    for d in range(10, 28):
        (b / f"printhub-2020-01-{d}.sqlite3").write_text("x")
    p = db.backup(b)
    assert len(Database(p).list_jobs()) == 2 and len(list(b.iterdir())) == 14
    assert db.backup(b) is None               # раз в день
