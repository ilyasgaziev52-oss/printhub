import asyncio
import os
import subprocess
import tempfile

import pytest

from printhub.drivers.bambu import (BambuDriver, _cn_from_der, build_ams_mapping, merge_report,
                                    parse_list_line, parse_ssdp)
from printhub.drivers.elegoo import ElegooSdcpDriver
from printhub.drivers.moonraker import MoonrakerDriver
from printhub.models import PrinterConfig, PrinterState

from printhub.emulators import MoonrakerPrinter, SdcpPrinter


async def wait_for(cond, timeout=5.0):
    t = asyncio.get_running_loop().time()
    while not cond():
        if asyncio.get_running_loop().time() - t > timeout:
            raise AssertionError("условие не выполнилось")
        await asyncio.sleep(0.05)


# ------------------------------------------------------------------ Bambu (без сети)
def test_bambu_merge_and_status():
    drv = BambuDriver(PrinterConfig(id="b", name="P1S", kind="bambu", host="1.2.3.4", serial="01P00A000000000",
                                    access_code="12345678"))
    drv.model = "P1S"
    full = {"gcode_state": "RUNNING", "mc_percent": 42, "mc_remaining_time": 75, "layer_num": 10, "total_layer_num": 100,
            "nozzle_temper": 219.5, "nozzle_target_temper": 220, "bed_temper": 60, "bed_target_temper": 60,
            "subtask_name": "Cube", "spd_lvl": 2, "cooling_fan_speed": "15", "fun": "3EC18FFF9CFF",
            "lights_report": [{"node": "chamber_light", "mode": "on"}],
            "ams": {"tray_now": "1", "ams": [{"id": "0", "tray": [{"id": "0"}, {"id": "1", "tray_type": "PLA", "tray_color": "FF0000FF", "remain": 80}]}]}}
    merge_report(drv.report, full)
    # дельта: изменился только один лоток и процент
    merge_report(drv.report, {"mc_percent": 43, "ams": {"ams": [{"id": "0", "tray": [{"id": "1", "remain": 79}]}]}})
    asyncio.run(drv._apply())
    st = drv.status
    assert st.state == PrinterState.PRINTING
    assert st.progress == 43 and st.remaining_s == 75 * 60
    assert st.temps["nozzle"].current == 219.5
    assert "chamber" not in st.temps  # у P1S нет датчика камеры
    assert st.light is True and st.speed_level == "стандарт" and st.fans["part"] == 100
    slots = {m.id: m for m in st.materials}
    assert slots["1"].remain_pct == 79 and slots["1"].color == "#FF0000" and slots["1"].active
    assert drv.dev_mode is True and drv.capabilities().pause


class _FakeFtp:
    """Вместо FTPS принтера: отдаёт data, может оборвать передачу (cut) или ответить 426 в конце."""

    def __init__(self, data: bytes, cut: int | None = None, err426: bool = False, missing: bool = False):
        self.data, self.cut, self.err426, self.missing, self.closed = data, cut, err426, missing, False

    def size(self, path):
        if self.missing:
            import ftplib
            raise ftplib.error_perm("550 Could not get file size.")
        return len(self.data)

    def retr_no_unwrap(self, cmd, cb):
        import ftplib
        if self.missing:
            raise ftplib.error_perm("550 Failed to open file.")
        body = self.data[: self.cut] if self.cut is not None else self.data
        for i in range(0, len(body), 7):
            cb(body[i:i + 7])
        if self.err426:
            raise ftplib.error_temp("426 Failure writing network stream.")
        return "226 Transfer complete."

    def quit(self):
        self.closed = True


def test_bambu_download_file(tmp_path):
    from printhub.drivers.base import DriverError
    drv = BambuDriver(PrinterConfig(id="b", name="A1", kind="bambu", host="h", serial="039", access_code="1"))
    data = b"PK\x03\x04" + os.urandom(1000)
    dest = str(tmp_path / "x.gcode.3mf")
    for ftp, ok in ((_FakeFtp(data), True), (_FakeFtp(data, err426=True), True),       # 426 после полной передачи — норма
                    (_FakeFtp(data, cut=500), False), (_FakeFtp(data, cut=500, err426=True), False),
                    (_FakeFtp(data, missing=True), False)):
        drv._ftp_connect = lambda f=ftp: f
        prog = []
        if ok:
            asyncio.run(drv.download_file("/cache/x.gcode.3mf", dest, lambda s, t: prog.append((s, t))))
            assert open(dest, "rb").read() == data and prog[-1] == (len(data), len(data))
        else:
            with pytest.raises(DriverError):
                asyncio.run(drv.download_file("/cache/x.gcode.3mf", dest))
        assert ftp.closed
    assert drv.capabilities().download


def test_bambu_dev_mode_off_and_cancel():
    drv = BambuDriver(PrinterConfig(id="b", name="X1C", kind="bambu", host="h", serial="00M1", access_code="1"))
    drv.model = "X1 Carbon"
    merge_report(drv.report, {"gcode_state": "FAILED", "print_error": 0x0300400C, "fun": "3EC1AFFF9CFF"})
    asyncio.run(drv._apply())
    assert drv.status.state == PrinterState.CANCELLED
    assert drv.dev_mode is False
    caps = drv.capabilities()
    assert not caps.pause and not caps.start and caps.light and caps.camera
    assert "Режим" in drv.status.message


def test_bambu_h2d_packed_temps():
    drv = BambuDriver(PrinterConfig(id="b", name="H2D", kind="bambu", host="h", serial="0941", access_code="1"))
    drv.model = "H2D"
    packed = lambda cur, tgt: (tgt << 16) | cur  # noqa: E731
    merge_report(drv.report, {"gcode_state": "IDLE", "device": {
        "extruder": {"info": [{"id": 0, "temp": packed(220, 230)}, {"id": 1, "temp": packed(30, 0)}]},
        "bed": {"info": {"temp": packed(55, 60)}}, "ctc": {"info": {"temp": packed(35, 0)}}}})
    asyncio.run(drv._apply())
    t = drv.status.temps
    assert t["nozzle"].current == 220 and t["nozzle"].target == 230
    assert t["nozzle1"].current == 30 and t["bed"].target == 60 and t["chamber"].current == 35


def test_ams_mapping():
    trays = [{"gid": 0, "ams_id": 0, "slot_id": 0, "type": "PLA", "color": "#FFFFFF"},
             {"gid": 1, "ams_id": 0, "slot_id": 1, "type": "PLA", "color": "#FF0000"},
             {"gid": 2, "ams_id": 0, "slot_id": 2, "type": "PETG", "color": "#000000"}]
    fil = [{"id": "1", "type": "PLA", "color": "#F00000", "used_g": 10}, {"id": "3", "type": "PETG", "color": "#111111", "used_g": 2}]
    m, m2 = build_ams_mapping(fil, trays)
    assert m == [1, -1, 2]
    assert m2[0] == {"ams_id": 0, "slot_id": 1} and m2[1] == {"ams_id": 255, "slot_id": 255}


def test_ssdp_parse():
    pkt = ("NOTIFY * HTTP/1.1\r\nHost: 239.255.255.250:1990\r\nLocation: 192.168.1.30\r\n"
           "NT: urn:bambulab-com:device:3dprinter:1\r\nUSN: 22E8BJ610801473\r\nDevModel.bambu.com: N7\r\n"
           "DevName.bambu.com: Мой P2S\r\nDevConnect.bambu.com: cloud\r\nDevVersion.bambu.com: 01.02.00.00\r\n\r\n").encode()
    d = parse_ssdp(pkt, "192.168.1.30")
    assert d and d.host == "192.168.1.30" and d.serial == "22E8BJ610801473"
    assert d.model == "Bambu Lab P2S" and d.name == "Мой P2S" and "LAN Only" in d.notes


def test_ftp_list_parse():
    p = parse_list_line("-rw-r--r-- 1 1000 1000 1632221 Jun 17  2025 Benchy.gcode.3mf")
    assert p and not p[0] and p[1] == 1632221 and p[3] == "Benchy.gcode.3mf"
    assert parse_list_line("drwxr-xr-x 2 1000 1000 4096 Jun 18 00:27 cache")[0] is True


def test_cn_from_cert():
    with tempfile.TemporaryDirectory() as d:
        key, crt, der = (os.path.join(d, n) for n in ("k.pem", "c.pem", "c.der"))
        r = subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", key, "-out", crt,
                            "-days", "1", "-subj", "/O=BBL Technologies/CN=01P00A123456789"], capture_output=True)
        if r.returncode != 0:
            pytest.skip("openssl недоступен")
        subprocess.run(["openssl", "x509", "-in", crt, "-outform", "DER", "-out", der], check=True)
        assert _cn_from_der(open(der, "rb").read()) == "01P00A123456789"


# ------------------------------------------------------------------ Elegoo SDCP (эмулятор)
async def test_elegoo_sdcp_flow():
    pr = SdcpPrinter()
    await pr.start()
    cfg = PrinterConfig(id="e", name="CC", kind="elegoo_sdcp", host="127.0.0.1", port=pr.ws_port,
                        serial=pr.MBID, extra={"upload_port": pr.http_port})
    updates = []
    drv = ElegooSdcpDriver(cfg, on_update=lambda d: updates.append(d.status.state))
    await drv.start()
    try:
        await wait_for(lambda: drv.status.state == PrinterState.IDLE)
        assert drv.status.temps["nozzle"].current == 26.0
        assert drv.status.firmware == "V1.1.29"
        # загрузка в несколько кусков (>1 МиБ)
        with tempfile.NamedTemporaryFile("wb", suffix=".gcode", delete=False) as f:
            f.write(os.urandom(2_500_000))
        prog = []
        name = await drv.upload(f.name, "part.gcode", lambda s, t: prog.append((s, t)))
        assert name == "part.gcode" and len(pr.uploaded["part.gcode"]) == 2_500_000
        assert prog[-1] == (2_500_000, 2_500_000) and len(prog) == 3
        files = await drv.list_files()
        assert files[0].name == "part.gcode"
        await drv.start_print("part.gcode", {"calibration": False})
        start_cmd = [c for c in pr.received if c["Cmd"] == 128][-1]
        assert start_cmd["Data"] == {"Filename": "part.gcode", "StartLayer": 0, "Calibration_switch": 0,
                                     "PrintPlatformType": 0, "Tlp_Switch": 0, "slot_map": []}
        await wait_for(lambda: drv.status.state == PrinterState.PRINTING)
        assert drv.status.progress == 10 and drv.status.remaining_s == 540
        await drv.pause()
        await wait_for(lambda: drv.status.state == PrinterState.PAUSED)
        await drv.resume()
        await wait_for(lambda: drv.status.state == PrinterState.PRINTING)
        await drv.set_light(True)
        await wait_for(lambda: drv.status.light is True)
        await drv.cancel()
        await wait_for(lambda: drv.status.state == PrinterState.CANCELLED)
        # не было отправлено ни одной незадокументированной команды
        assert {c["Cmd"] for c in pr.received} <= {0, 1, 128, 129, 130, 131, 258, 403, 512}
        os.unlink(f.name)
    finally:
        await drv.stop()
        await pr.stop()


def test_elegoo_resin_status_ms():
    cfg = PrinterConfig(id="r", name="S4U", kind="elegoo_sdcp", host="h", technology="resin", model="Elegoo Saturn 4 Ultra")
    drv = ElegooSdcpDriver(cfg)
    drv.raw_status = {"CurrentStatus": [1], "TempOfUVLED": 40, "PrintInfo": {"Status": 3, "CurrentLayer": 250, "TotalLayer": 1000,
                                                                            "CurrentTicks": 1_800_000, "TotalTicks": 7_200_000, "Filename": "a.goo"}}
    asyncio.run(drv._apply())
    st = drv.status
    assert st.state == PrinterState.PRINTING and st.progress == 25.0
    assert st.elapsed_s == 1800 and st.remaining_s == 5400
    assert drv.accepted_extensions() == (".goo", ".ctb") and not drv.capabilities().light


# ------------------------------------------------------------------ Moonraker (эмулятор)
async def test_moonraker_flow():
    pr = MoonrakerPrinter()
    await pr.start()
    cfg = PrinterConfig(id="m", name="N4", kind="moonraker", host="127.0.0.1", port=pr.port)
    drv = MoonrakerDriver(cfg)
    await drv.start()
    try:
        await wait_for(lambda: drv.status.state == PrinterState.IDLE)
        assert drv.status.temps["bed"].current == 24.0
        with tempfile.NamedTemporaryFile("w", suffix=".gcode", delete=False) as f:
            f.write("G28\n")
        await drv.upload(f.name, "a.gcode")
        assert "a.gcode" in pr.files
        # скачать обратно с принтера
        dest = f.name + ".back"
        prog = []
        await drv.download_file("a.gcode", dest, lambda s, t: prog.append((s, t)))
        assert open(dest).read() == "G28\n" and prog[-1] == (4, 4)
        os.unlink(dest)
        assert drv.capabilities().download
        await drv.start_print("a.gcode")
        await wait_for(lambda: drv.status.state == PrinterState.PRINTING and drv.status.remaining_s is not None)
        assert drv.status.progress == 5.0 and drv.status.remaining_s > 500
        await drv.pause()
        await wait_for(lambda: drv.status.state == PrinterState.PAUSED)
        await drv.send_gcode("M117 hi")
        assert "gcode:M117 hi" in pr.calls
        await drv.cancel()
        await wait_for(lambda: drv.status.state == PrinterState.CANCELLED)
        os.unlink(f.name)
    finally:
        await drv.stop()
        await pr.stop()


# ------------------------------------------------------------------ Bambu: принтер сменил IP
def test_tcp_check_refused_vs_open():
    import socket
    from printhub.drivers.base import tcp_check

    async def main():
        srv = await asyncio.start_server(lambda r, w: w.close(), "127.0.0.1", 0)
        port = srv.sockets[0].getsockname()[1]
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        closed = s.getsockname()[1]
        s.close()
        try:
            assert await tcp_check("127.0.0.1", port) == "open"
            assert await tcp_check("127.0.0.1", closed) == "refused"
        finally:
            srv.close()
    asyncio.run(main())


def test_bambu_net_error_text():
    from printhub.drivers.bambu import net_error_text
    assert "сменился IP" in net_error_text("192.168.0.110", ConnectionRefusedError(10061, "refused"))
    assert "не отвечает" in net_error_text("192.168.0.110", asyncio.TimeoutError())


def test_bambu_find_by_serial(monkeypatch):
    import printhub.drivers.bambu as B
    from printhub.models import DiscoveredPrinter

    async def ssdp(cls, timeout=4.0):
        return [DiscoveredPrinter(kind="bambu", host="192.168.0.57", serial="03919A000000001")]
    monkeypatch.setattr(B.BambuDriver, "discover", classmethod(ssdp))
    assert asyncio.run(B.find_by_serial("03919a000000001", "192.168.0.110")) == "192.168.0.57"

    # широковещание не дошло (брандмауэр) — перебор соседних адресов по порту 8883 и сертификату
    async def nothing(cls, timeout=4.0):
        return []
    seen = []

    async def check(h, port, timeout=3.0):
        seen.append(h)
        return "open" if h in ("192.168.0.20", "192.168.0.57") else "timeout"

    async def cert(h, timeout=5.0):
        return {"192.168.0.20": "01P00A000000002", "192.168.0.57": "03919A000000001"}.get(h, "")
    monkeypatch.setattr(B.BambuDriver, "discover", classmethod(nothing))
    monkeypatch.setattr(B, "tcp_check", check)
    monkeypatch.setattr(B, "fetch_serial_from_cert", cert)
    assert asyncio.run(B.find_by_serial("03919A000000001", "192.168.0.110")) == "192.168.0.57"
    assert len(seen) == 253 and "192.168.0.110" not in seen
    assert asyncio.run(B.find_by_serial("03919A000000009", "192.168.0.110")) == ""


def test_bambu_relocate_updates_and_persists(monkeypatch, tmp_path):
    import printhub.drivers.bambu as B
    from printhub.db import Database
    from printhub.manager import PrinterManager

    async def found(sn, near, timeout=5.0):
        return "192.168.0.57"
    monkeypatch.setattr(B, "find_by_serial", found)

    async def main():
        db = Database(tmp_path / "db.sqlite")
        mgr = PrinterManager(db, tmp_path)
        cfg = PrinterConfig(id="a1", name="A1", kind="bambu", host="192.168.0.110", serial="03919A000000001",
                            access_code="12345678")
        db.save_printer(cfg)
        msgs = []
        q = mgr.subscribe()
        drv = mgr.make_driver(cfg)
        assert await drv._relocate() == "192.168.0.57"
        assert drv.cfg.host == "192.168.0.57" and db.get_printer("a1").host == "192.168.0.57"
        while not q.empty():
            msgs.append(q.get_nowait())
        assert any(m["type"] == "toast" and "192.168.0.110 → 192.168.0.57" in m["text"] for m in msgs)
        drv.cfg.host = "192.168.0.110"
        assert await drv._relocate() == ""          # не чаще раза в 2 минуты
        assert await drv._relocate(force=True) == "192.168.0.57"
    asyncio.run(main())


def test_bambu_connection_refused_relocates(monkeypatch):
    import printhub.drivers.bambu as B
    drv = BambuDriver(PrinterConfig(id="b", name="A1", kind="bambu", host="192.168.0.110", serial="03919A000000001",
                                    access_code="1"))
    hosts = []

    async def connect():
        hosts.append(drv.cfg.host)
        if drv.cfg.host == "192.168.0.110":
            raise ConnectionRefusedError(10061, "refused")
        raise RuntimeError("подключились к новому адресу")

    async def found(sn, near, timeout=5.0):
        return "192.168.0.57"
    monkeypatch.setattr(drv, "_connect", connect)
    monkeypatch.setattr(B, "find_by_serial", found)
    with pytest.raises(RuntimeError):
        asyncio.run(drv.run())
    assert hosts == ["192.168.0.110", "192.168.0.57"]

    async def nowhere(sn, near, timeout=5.0):
        return ""
    monkeypatch.setattr(B, "find_by_serial", nowhere)
    drv.cfg.host = "192.168.0.110"
    drv._last_relocate = -1e9
    with pytest.raises(B.DriverError, match="сменился IP"):
        asyncio.run(drv.run())
    r = asyncio.run(drv.test_connection())
    assert not r["ok"] and "сменился IP" in r["error"]


def test_bambu_empty_access_code_message():
    drv = BambuDriver(PrinterConfig(id="b", name="A1", kind="bambu", host="192.168.0.112", serial="03919D582904511",
                                    access_code=""))
    from printhub.drivers.base import DriverError
    with pytest.raises(DriverError, match="код доступа"):
        asyncio.run(drv.test_connection())
