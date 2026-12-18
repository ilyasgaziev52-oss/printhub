"""Туннель в REVER CRM: настоящий сервер REVER 3D + поддельный сервер CRM с тем же протоколом кадров."""
import asyncio
import io
import json
import os

import httpx
import uvicorn
from websockets.asyncio.server import serve

from printhub import tunnel as tmod
from printhub.app import create_app
from printhub.emulators import free_port

KEY = "r3d_good"


class FakeCrmTunnel:
    def __init__(self) -> None:
        self.port = free_port()
        self.conns: asyncio.Queue = asyncio.Queue()
        self.frames: dict[int, list] = {}
        self.events: dict[int, asyncio.Event] = {}
        self.versions: list[str] = []
        self.ws = None

    async def start(self):
        def check(conn, request):
            if request.headers.get("X-Rever3d-Key") != KEY:
                return conn.respond(401, "bad key\n")
            self.versions.append(request.headers.get("X-Rever3d-Version", ""))
            return None

        async def handler(ws):
            self.ws = ws
            await self.conns.put(ws)
            async for m in ws:
                kind, sid, payload = m[0], int.from_bytes(m[1:5], "big"), m[5:]
                self.frames.setdefault(sid, []).append((kind, payload))
                self.events.setdefault(sid, asyncio.Event()).set()

        self.server = await serve(handler, "127.0.0.1", self.port, process_request=check, max_size=None)

    async def send(self, kind, sid, payload=b""):
        await self.ws.send(tmod.frame(kind, sid, payload))

    async def wait_kind(self, sid, kind, timeout=10.0):
        loop = asyncio.get_running_loop()
        end = loop.time() + timeout
        while True:
            for k, p in self.frames.get(sid, []):
                if k == kind:
                    return p
            ev = self.events.setdefault(sid, asyncio.Event())
            ev.clear()
            left = end - loop.time()
            if left <= 0:
                raise AssertionError(f"поток {sid}: нет кадра {kind}, есть {[k for k, _ in self.frames.get(sid, [])]}")
            try:
                await asyncio.wait_for(ev.wait(), left)
            except asyncio.TimeoutError:
                pass

    def body(self, sid):
        return b"".join(p for k, p in self.frames.get(sid, []) if k == tmod.DATA)

    async def request(self, sid, method, path, headers=None, body=b"", credit=True):
        await self.send(tmod.REQ, sid, json.dumps({"method": method, "path": path, "headers": headers or {}}).encode())
        for i in range(0, len(body), tmod.CHUNK):
            await self.send(tmod.DATA, sid, body[i:i + tmod.CHUNK])
        await self.send(tmod.END, sid)
        res = json.loads(await self.wait_kind(sid, tmod.RES))
        if credit:
            await self.wait_kind(sid, tmod.END, 20)
        return res


async def test_tunnel(tmp_path):
    crm = FakeCrmTunnel()
    await crm.start()
    app = create_app(str(tmp_path / "data"))
    port = free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    task = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.05)
    app.state.local_url = f"http://127.0.0.1:{port}"
    big = os.urandom(3 * (1 << 20) + 12345)
    try:
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}/api", timeout=30) as c:
            # неверный ключ: понятная ошибка, соединения нет
            await c.put("/settings", json={"crm_url": f"http://127.0.0.1:{crm.port}", "crm_key": "r3d_bad"})

            async def tunnel_state():
                return (await c.get("/crm")).json()["tunnel"]
            for _ in range(100):
                if (await tunnel_state())["state"] == "error":
                    break
                await asyncio.sleep(0.1)
            st = await tunnel_state()
            assert st["state"] == "error" and "ключ" in st["message"]
            assert crm.conns.empty()

            await c.put("/settings", json={"crm_key": KEY})
            await asyncio.wait_for(crm.conns.get(), 15)
            assert crm.versions[-1]
            for _ in range(50):
                if (await tunnel_state())["state"] == "ok":
                    break
                await asyncio.sleep(0.1)
            assert (await tunnel_state())["state"] == "ok"

            # обычный запрос
            res = await crm.request(1, "GET", "/api/info", {"accept": "application/json"})
            assert res["status"] == 200
            assert json.loads(crm.body(1))["version"]
            # главная страница отдаётся с относительными путями
            res = await crm.request(2, "GET", "/")
            html = crm.body(2).decode()
            assert res["status"] == 200 and 'src="app.js"' in html and "/api" not in html
            # защита от внедрения скриптов: только файлы программы и её встроенные скрипты по хэшу
            csp = res["headers"]["content-security-policy"]
            assert "script-src 'self' 'sha256-" in csp and "unsafe-inline" not in csp.split("style-src")[0]

            # загрузка файла кадрами DATA: окно возвращается CREDIT-ами
            req = httpx.Request("POST", "http://x/api/library", files={"file": ("big.gcode", io.BytesIO(big), "text/plain")})
            body = req.read()
            res = await crm.request(3, "POST", "/api/library",
                                    {"content-type": req.headers["content-type"], "content-length": str(len(body))}, body)
            assert res["status"] == 200, crm.body(3)[:300]
            lid = json.loads(crm.body(3))["id"]
            credit = sum(int.from_bytes(p, "big") for k, p in crm.frames[3] if k == tmod.CREDIT)
            assert credit == len(body)

            # выгрузка: без CREDIT больше 1 МиБ не приходит
            await crm.send(tmod.REQ, 4, json.dumps({"method": "GET", "path": f"/api/library/{lid}/download", "headers": {}}).encode())
            await crm.send(tmod.END, 4)
            res = json.loads(await crm.wait_kind(4, tmod.RES))
            assert res["status"] == 200 and int(res["headers"]["content-length"]) == len(big)
            await asyncio.sleep(1.0)
            assert len(crm.body(4)) == tmod.WINDOW
            assert all(len(p) <= tmod.CHUNK for k, p in crm.frames[4] if k == tmod.DATA)
            assert not any(k == tmod.END for k, _ in crm.frames[4])
            await crm.send(tmod.CREDIT, 4, (8 << 20).to_bytes(4, "big"))
            await crm.wait_kind(4, tmod.END, 20)
            assert crm.body(4) == big

            # живые обновления: WebSocket /api/ws
            await crm.send(tmod.WSREQ, 5, json.dumps({"path": "/api/ws", "headers": {}, "protocols": []}).encode())
            await crm.wait_kind(5, tmod.WSOK)
            hello = json.loads(await crm.wait_kind(5, tmod.WSTEXT))
            assert hello["type"] == "hello"
            await crm.send(tmod.WSCLOSE, 5, json.dumps({"code": 1000, "reason": "bye"}).encode())
            await crm.wait_kind(5, tmod.WSCLOSE)

            # путь, который увёл бы запрос на другой адрес, не принимается
            await crm.send(tmod.REQ, 6, json.dumps({"method": "GET", "path": "http://evil/", "headers": {}}).encode())
            err = json.loads(await crm.wait_kind(6, tmod.RESET))
            assert err["error"]

            # сервер оборвал соединение - программа подключается снова
            await crm.ws.close()
            await asyncio.wait_for(crm.conns.get(), 15)
            res = await crm.request(7, "GET", "/api/info")
            assert res["status"] == 200
    finally:
        server.should_exit = True
        await task
        crm.server.close()
