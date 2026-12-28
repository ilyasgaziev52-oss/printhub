"""Вход по ПИН-коду: без кода — только этот компьютер, перебор, чужие сайты, запросы через CRM."""
import asyncio
import contextlib
import json

import httpx
import pytest
import uvicorn
import websockets

from printhub.app import create_app
from printhub.auth import COOKIE, FREE_TRIES, NET_LIMIT, TUNNEL_HEADER, Limiter
from printhub.emulators import free_port

PIN = "2580"


@contextlib.asynccontextmanager
async def running(tmp_path):
    app = create_app(str(tmp_path / "data"))
    port = free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    task = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.05)
    try:
        yield app, f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        await task


def remote(app, ip="192.168.1.77"):
    """Клиент «с другого устройства сети»."""
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=(ip, 5000)), base_url="http://192.168.1.10:8080")


async def test_no_pin_only_this_computer(tmp_path):
    async with running(tmp_path) as (app, url), httpx.AsyncClient(base_url=url) as pc, remote(app) as phone:
        assert (await pc.get("/api/auth")).json()["state"] == "ok"
        assert (await pc.get("/api/printers")).status_code == 200
        assert (await phone.get("/api/auth")).json()["state"] == "setup_elsewhere"
        for method, path in (("GET", "/api/printers"), ("PUT", "/api/settings"), ("GET", "/docs"), ("GET", "/openapi.json"),
                             ("POST", "/api/auth/pin")):
            assert (await phone.request(method, path, json={"new": "1111"})).status_code == 403, path
        assert (await phone.get("/")).status_code == 200                       # сама страница открывается — на ней подсказка
        assert set((await phone.get("/api/info")).json()) == {"version", "locked"}
        # чужой домен, указывающий на 127.0.0.1 (DNS rebinding)
        assert (await pc.get("/api/printers", headers={"Host": "evil.example"})).status_code == 403


async def test_pin_flow(tmp_path):
    async with running(tmp_path) as (app, url), httpx.AsyncClient(base_url=url) as pc, remote(app) as phone:
        for bad in ("123", "12ab", "", "1234567890123"):
            assert (await pc.post("/api/auth/pin", json={"new": bad})).status_code == 400
        r = await pc.post("/api/auth/pin", json={"new": PIN})
        assert r.status_code == 200 and COOKIE not in r.cookies
        # на том же компьютере код не спрашивается, но сменить его можно, только зная прежний
        async with httpx.AsyncClient(base_url=url) as other:
            assert (await other.get("/api/printers")).status_code == 200
            assert (await other.get("/api/auth")).json() | {"version": ""} == {
                "state": "ok", "digits": True, "version": "", "pin": True, "trusted": True}
            assert (await other.post("/api/auth/pin", json={"new": "9999"})).status_code == 400
            assert (await other.get("/api/printers", headers={"Host": "evil.example"})).status_code == 401
            # «Host: a/?» не должен увести проверку на другой путь
            r = await other.get("/api/printers", headers={"Host": "x/api/auth?"})
            assert r.status_code in (400, 401, 403)
        assert (await phone.get("/api/printers")).status_code == 401
        assert (await phone.post("/api/auth/login", json={"pin": "0000"})).status_code == 401
        assert (await phone.post("/api/auth/login", json={"pin": PIN})).status_code == 200
        assert (await phone.get("/api/printers")).status_code == 200
        await phone.put("/api/settings", json={"auth_password": ""})                   # в обход старого кода не сбросить
        assert app.state.auth.get_pin() == PIN
        # сменить код — зная прежний; остальные устройства выходят
        assert (await phone.post("/api/auth/pin", json={"current": "1", "new": "9999"})).status_code == 400
        assert (await phone.post("/api/auth/pin", json={"current": PIN, "new": "9999"})).status_code == 200
        assert (await phone.get("/api/printers")).status_code == 200
        assert (await phone.post("/api/auth/logout")).status_code == 200
        assert (await phone.get("/api/printers")).status_code == 401


async def test_programs_and_update_source_only_from_this_computer(tmp_path):
    """Со своей страницы настроек телефон не может подменить программу, которую запустит компьютер."""
    async with running(tmp_path) as (app, url), httpx.AsyncClient(base_url=url) as pc, remote(app) as phone:
        await pc.post("/api/auth/pin", json={"new": PIN})
        await phone.post("/api/auth/login", json={"pin": PIN})
        for k in ("slicer_path", "prusaslicer_path", "uvtools_path", "update_url", "update_repo"):
            assert (await phone.put("/api/settings", json={k: "/tmp/evil"})).status_code == 403
        form = (await phone.get("/api/settings")).json()
        assert (await phone.put("/api/settings", json={**form, "electricity_price": 9})).status_code == 200   # форма целиком
        assert (await pc.put("/api/settings", json={"slicer_path": "/opt/orca"})).status_code == 200
        assert (await pc.put("/api/settings", json={"camera_fps": "abc"})).status_code == 400


async def test_foreign_pages_rejected(tmp_path):
    async with running(tmp_path) as (app, url), httpx.AsyncClient(base_url=url) as pc:
        evil = {"Origin": "https://evil.example"}
        assert (await pc.post("/api/crm/disconnect", headers=evil)).status_code == 403
        assert (await pc.post("/api/auth/login", json={"pin": "1"}, headers=evil)).status_code == 403
        assert (await pc.get("/api/printers", headers={"Sec-Fetch-Site": "cross-site"})).status_code == 403
        assert (await pc.post("/api/crm/disconnect", headers={"Origin": url})).status_code == 200
        ws = url.replace("http", "ws") + "/api/ws"
        with pytest.raises(websockets.exceptions.InvalidStatus):
            async with websockets.connect(ws, origin="https://evil.example"):
                pass
        async with websockets.connect(ws, origin=url) as w:
            assert json.loads(await w.recv())["type"] == "hello"
            await pc.post("/api/auth/pin", json={"new": PIN})      # код сменился — открытые окна подключаются заново
            with pytest.raises(websockets.exceptions.ConnectionClosed) as e:
                while True:
                    await asyncio.wait_for(w.recv(), 5)
            assert e.value.rcvd.code == 4401
        async with websockets.connect(ws, origin=url) as w:        # на этом компьютере — без кода
            assert json.loads(await w.recv())["type"] == "hello"
        # не этот компьютер (имя сайта чужое) — нужен код
        async with websockets.connect("ws://192.168.1.10:8080/api/ws", host="127.0.0.1", port=int(url.rsplit(":", 1)[1]),
                                      proxy=None) as w:
            with pytest.raises(websockets.exceptions.ConnectionClosed) as e:
                await w.recv()
            assert e.value.rcvd.code == 4401


async def test_bruteforce(tmp_path):
    async with running(tmp_path) as (app, url), httpx.AsyncClient(base_url=url) as pc, remote(app) as phone:
        await pc.post("/api/auth/pin", json={"new": PIN})
        codes = [(await phone.post("/api/auth/login", json={"pin": f"{i:04}"})).status_code for i in range(FREE_TRIES)]
        assert codes == [401] * (FREE_TRIES - 1) + [429]
        r = await phone.post("/api/auth/login", json={"pin": PIN})                   # пауза: даже верный код не проверяется
        assert r.status_code == 429 and int(r.headers["retry-after"]) > 0
        assert (await phone.get("/api/printers", auth=("x", PIN))).status_code == 429     # и через Basic
        assert (await pc.get("/api/printers")).status_code == 200                      # кто уже вошёл — работает
        # подобрать cookie по коду нельзя: в подписи случайный ключ этого компьютера
        for c in ("99999999999.0", "0.0", "", "x.y", "9999999999999999.a"):
            phone.cookies.set(COOKIE, c)
            assert (await phone.get("/api/printers")).status_code in (401, 403)


def test_limiter_growing_pause_and_network_cap():
    now = [0.0]
    lim = Limiter(lambda: now[0])
    for _ in range(FREE_TRIES):
        lim.fail("a", True)
    assert lim.wait_s("a", True) == 60
    now[0] += 61
    lim.fail("a", True)
    assert lim.wait_s("a", True) == 120
    lim.ok("a")
    assert lim.wait_s("a", True) == 0
    for i in range(NET_LIMIT):
        lim.fail(f"ip{i}", False)                     # каждый раз новый адрес
    assert lim.wait_s("новый", False) > 0
    assert lim.wait_s("local", True) == 0             # сам компьютер чужой перебор не блокирует


async def test_crm_tunnel_requests(tmp_path):
    """Из CRM (узнаётся по секрету туннеля) ПИН-код не нужен, а с чужим секретом и с чужой страницы — отказ."""
    async with running(tmp_path) as (app, url), remote(app) as net, httpx.AsyncClient(base_url=url) as pc:
        assert (await net.get("/api/printers", headers={TUNNEL_HEADER: "угадал".encode()})).status_code == 403
        crm = {TUNNEL_HEADER: app.state.auth.tunnel_token, "Origin": "https://crm.rever.kz", "Sec-Fetch-Site": "same-origin"}
        await pc.post("/api/auth/pin", json={"new": PIN})
        async with httpx.AsyncClient(base_url=url) as c:
            assert (await c.get("/api/printers", headers=crm)).status_code == 200
            assert (await c.get("/api/auth", headers=crm)).json()["state"] == "ok"
            assert (await c.get("/api/printers", headers={**crm, "Sec-Fetch-Site": "cross-site"})).status_code == 403
        assert (await net.get("/api/printers", headers=crm)).status_code == 200
        assert (await net.get("/api/printers", headers={TUNNEL_HEADER: "0" * 32})).status_code == 401
        assert (await net.get("/api/printers")).status_code == 401


async def test_bad_values_are_400(tmp_path):
    async with running(tmp_path) as (app, url), httpx.AsyncClient(base_url=url) as pc:
        assert (await pc.post("/api/estimate", json={"material_id": "abc"})).status_code == 400
        assert (await pc.post("/api/production/plan", json={"product_id": "a"})).status_code == 400
        assert (await pc.post("/api/printers", json={"kind": "moonraker", "host": "1.2.3.4", "port": "abc"})).status_code == 400
        m = (await pc.post("/api/materials", json={"name": "Новый"})).json()
        assert m["technology"] == "fdm" and m["density"] == 1.24
        m2 = (await pc.post("/api/materials", json={"id": m["id"], "name": "Новый", "price": 5})).json()
        assert m2["price"] == 5 and m2["remaining_g"] == m["remaining_g"]
