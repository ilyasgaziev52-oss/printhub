"""Принтеры не забываются: новый адрес, другой принтер на старом адресе, повторное добавление, поиск по ходу."""
import asyncio
import json

import httpx
import pytest

import printhub.app as appmod
import printhub.drivers.bambu as B
from printhub.app import create_app
from printhub.db import Database
from printhub.drivers.base import PrinterDriver, find_host
from printhub.manager import PrinterManager
from printhub.models import DiscoveredPrinter, PrinterConfig, PrinterState

SN = "03919A000000001"


@pytest.fixture
def quiet(monkeypatch):
    """Драйверы не ходят в сеть."""
    async def run(self):
        await asyncio.sleep(3600)
    monkeypatch.setattr(B.BambuDriver, "run", run)


async def test_serial_is_saved_when_learned(tmp_path):
    db = Database(tmp_path / "d.sqlite3")
    mgr = PrinterManager(db, tmp_path)
    db.save_printer(PrinterConfig(id="a", name="A1", kind="bambu", host="10.0.0.5", access_code="12345678"))
    drv = mgr.make_driver(db.get_printer("a"))
    drv.cfg.serial, drv.cfg.model = SN, "Bambu Lab A1"
    drv.status.state = PrinterState.IDLE
    await mgr._on_update(drv)
    p = db.get_printer("a")
    assert (p.serial, p.model, p.access_code) == (SN, "Bambu Lab A1", "12345678")


async def test_another_bambu_took_the_address(monkeypatch):
    """Роутер поменял адреса местами: это не «неверный код», принтер ищется по серийному номеру."""
    class Refuses:
        def __init__(self, host, *a, **kw):
            self.host = host

        async def connect(self, timeout=0):
            if self.host == "10.0.0.5":
                raise ConnectionError("Not authorized")

        def subscribe(self, t):
            pass
    cert = {"10.0.0.5": "01P00A000000002"}

    async def serial_at(host, timeout=5.0):
        return cert.get(host, "")
    monkeypatch.setattr(B, "MqttBridge", Refuses)
    monkeypatch.setattr(B, "fetch_serial_from_cert", serial_at)
    drv = B.BambuDriver(PrinterConfig(id="a", name="A1", kind="bambu", host="10.0.0.5", serial=SN, access_code="12345678"))
    with pytest.raises(B.WrongPrinter):
        await drv._connect()
    assert "Код доступа менять не нужно" in B.net_error_text("10.0.0.5", B.WrongPrinter("x"))
    cert["10.0.0.5"] = SN                    # принтер тот же — значит, сменился сам код
    with pytest.raises(B.DriverError, match="сменился"):
        await drv._connect()


async def test_find_host_scans_neighbours(monkeypatch):
    import printhub.drivers.base as base

    class Fake(PrinterDriver):
        kind, default_port = "fake", 1234

        async def run(self):
            pass

        @classmethod
        async def probe(cls, host, timeout=1.5):
            return DiscoveredPrinter(kind="fake", host=host, serial="SN-" + host.rsplit(".", 1)[1])

    async def check(h, port, timeout=3.0):
        return "open" if h in ("10.0.0.20", "10.0.0.57") else "timeout"
    monkeypatch.setattr(base, "tcp_check", check)
    assert await find_host(Fake, "SN-57", "10.0.0.5") == "10.0.0.57"
    assert await find_host(Fake, "SN-99", "10.0.0.5") == ""
    d = Fake(PrinterConfig(id="f", name="F", kind="fake", host="10.0.0.5", serial="sn-57"))
    assert await d._find_moved() and d.cfg.host == "10.0.0.57"
    assert not await d._find_moved()         # не чаще раза в 2 минуты


async def test_discovery_and_re_adding(tmp_path, monkeypatch, quiet):
    app = create_app(str(tmp_path / "data"))
    seen = []

    async def discover_all(scan=True, subnet=None, timeout=4.0, on_found=None):
        for d in seen:
            if on_found:
                on_found(d)
        return list(seen)
    monkeypatch.setattr(appmod, "discover_all", discover_all)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost/api") as c:
        async def stream(q=""):
            r = await c.get("/discover/stream" + q)
            return [json.loads(x) for x in r.text.splitlines()] if r.status_code == 200 else r

        r = await stream("?subnet=офис")
        assert r.status_code == 400 and "192.168.1.0/24" in r.json()["detail"]
        cfg = {"kind": "bambu", "host": "10.0.0.5", "serial": SN, "access_code": "12345678", "name": "Мой A1"}
        pid = (await c.post("/printers", json=cfg)).json()["config"]["id"]

        # поиск нашёл его на новом адресе: адрес поправлен, код прежний, в списке он «уже добавлен»
        seen.append(DiscoveredPrinter(kind="bambu", host="10.0.0.9", serial=SN, model="Bambu Lab A1", needs=["access_code"]))
        lines = await stream()
        assert lines[0]["printer"]["already_added"] and lines[-1]["done"]["printers"][0]["already_added"]
        p = app.state.db.get_printer(pid)
        assert (p.host, p.access_code, p.name) == ("10.0.0.9", "12345678", "Мой A1")

        # добавили ещё раз без кода — тот же принтер, а не второй
        r = (await c.post("/printers", json={"kind": "bambu", "host": "10.0.0.11", "serial": SN, "name": "A1"})).json()
        assert r["config"]["id"] == pid and len(app.state.db.list_printers()) == 1
        assert app.state.db.get_printer(pid).access_code == "12345678"

        # удалили и вернули: код вводить не нужно, наружу он не отдаётся
        await c.delete(f"/printers/{pid}")
        found = (await stream())[-1]["done"]["printers"][0]
        assert found["code_saved"] and found["saved_name"] == "A1" and not found["already_added"] and "12345678" not in json.dumps(found)
        r = (await c.post("/printers", json={"kind": "bambu", "host": "10.0.0.9", "serial": SN, "access_code": ""})).json()
        assert app.state.db.get_printer(r["config"]["id"]).access_code == "12345678"
        # на том же адресе другой принтер — чужой код ему не подставляется
        assert app.state.db.known_printer("bambu", "01P00A000000002", "10.0.0.9") == {}
    await app.state.mgr.stop()
