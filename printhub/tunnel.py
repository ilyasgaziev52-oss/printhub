"""Туннель REVER 3D ↔ REVER CRM: полный интерфейс программы из любого места.

Программа сама держит WebSocket с сервером CRM (wss://<crm>/api/rever3d/tunnel, вход по ключу
CRM), а CRM показывает интерфейс по адресу https://crm.rever.kz/r3d/ (вход по сессии CRM, только
владелец и админ). Все запросы браузера CRM пересылает сюда кадрами, программа выполняет их у себя
(http://127.0.0.1:<порт>) и отдаёт ответ обратно потоком — так работают и видео с камер (MJPEG),
и загрузка/выгрузка больших файлов, и живые обновления (WebSocket /api/ws).

Кадр: [вид 1 байт][номер потока 4 байта BE][данные]. Потоки открывает сервер, до 64 сразу.
1 REQ {method, path, headers}   2 RES {status, headers}   3 DATA байты (≤ 64 КиБ)   4 END
5 RESET {error}   6 WSREQ {path, headers, protocols}   7 WSOK {protocol}   8 WSTEXT   9 WSBIN
10 WSCLOSE {code, reason}   11 CREDIT uint32 BE.
Окно: на поток в каждую сторону 1 МиБ; DATA сверх окна не шлём, получатель возвращает CREDIT,
когда отдал байты дальше.
"""
from __future__ import annotations

import asyncio
import json
import logging
import random
import re
import time
from typing import Any, Callable, Optional

import httpx

from . import __version__
from .auth import TUNNEL_HEADER

log = logging.getLogger("printhub.tunnel")

REQ, RES, DATA, END, RESET, WSREQ, WSOK, WSTEXT, WSBIN, WSCLOSE, CREDIT = range(1, 12)
WINDOW = 1 << 20
CHUNK = 64 * 1024
MAX_STREAMS = 64
PREFIX = "/r3d"
HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "proxy-connection", "te",
       "trailer", "trailers", "transfer-encoding", "upgrade", "host", "http2-settings"}
WS_PASS = {"cookie", "authorization", "user-agent", "accept-language"}
SAFE_PATH = re.compile(r"^/[^\s\x00-\x1f\x7f]*$")


def frame(kind: int, sid: int, payload: bytes = b"") -> bytes:
    return bytes([kind]) + sid.to_bytes(4, "big") + payload


def jbytes(v: Any) -> bytes:
    return json.dumps(v, ensure_ascii=False).encode()


class _Stream:
    def __init__(self, sid: int) -> None:
        self.sid = sid
        self.credit = WINDOW                       # сколько байт можно отправить серверу
        self.credit_ev = asyncio.Event()
        self.inq: asyncio.Queue[Any] = asyncio.Queue()   # тело запроса / сообщения WebSocket от сервера
        self.task: Optional[asyncio.Task] = None
        self.closed = False

    def add_credit(self, n: int) -> None:
        self.credit += n
        self.credit_ev.set()


class Tunnel:
    def __init__(self, config: Callable[[], tuple[str, str]], local_url: Callable[[], Optional[str]],
                 token: str = "") -> None:
        self.token = token                        # по нему программа узнаёт запросы из CRM (auth.py)
        self.config = config                      # → (адрес CRM, ключ)
        self.local_url = local_url                # → http://127.0.0.1:<порт> или None, пока сервер не поднят
        self.state: dict[str, Any] = {"state": "off", "message": "", "since": 0.0}
        self._task: Optional[asyncio.Task] = None
        self._ws: Any = None
        self._send_lock = asyncio.Lock()
        self._streams: dict[int, _Stream] = {}
        self._http: Optional[httpx.AsyncClient] = None
        self._wake = asyncio.Event()
        self._opened = False

    # ------------------------------------------------------------------ жизненный цикл
    async def start(self) -> None:
        if not self._task:
            self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
            self._task = None
        if self._http:
            await self._http.aclose()
            self._http = None

    def kick(self) -> None:
        """Переподключиться сейчас (сменили ключ или адрес CRM)."""
        self._wake.set()
        ws = self._ws
        if ws is not None:
            asyncio.ensure_future(ws.close())

    async def _sleep(self, s: float) -> None:
        try:
            await asyncio.wait_for(self._wake.wait(), s)
        except asyncio.TimeoutError:
            pass
        self._wake.clear()

    async def _loop(self) -> None:
        pause = 1.0
        while True:
            url, key = self.config()
            local = self.local_url()
            if not key or not url or not local:
                self.state = {"state": "off", "message": "", "since": 0.0}
                await self._sleep(5)
                continue
            t0 = time.monotonic()
            self._opened = False
            try:
                code = await self._session(url, key, local)
                if code != 4000:
                    pause = 1.0
                if code == 4000:
                    self.state = {"state": "error", "message": "Подключился другой компьютер с этим ключом", "since": time.time()}
                    pause = 30.0
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                msg = self._why(e)
                if self.state.get("message") != msg:
                    log.warning("туннель в CRM: %s", msg)
                self.state = {"state": "error", "message": msg, "since": time.time()}
                if "ключ" in msg:
                    pause = 30.0
            finally:
                await self._drop_streams()
                self._ws = None
                if self.state.get("state") == "ok":
                    self.state = {"state": "error", "message": "связь с CRM прервалась, подключаюсь снова", "since": time.time()}
            if (self._opened and pause < 30) or time.monotonic() - t0 > 60:
                pause = 1.0         # связь была - переподключаемся сразу
            await self._sleep(pause * (0.8 + random.random() * 0.4))
            pause = min(30.0, pause * 2)

    @staticmethod
    def _why(e: Exception) -> str:
        status = getattr(getattr(e, "response", None), "status_code", None)
        if status == 401 or status == 403:
            return "CRM не принимает ключ для удалённого доступа"
        if status == 404:
            return "В CRM ещё нет удалённого доступа (/api/rever3d/tunnel)"
        if status:
            return f"CRM ответила кодом {status}"
        return f"нет связи с CRM ({type(e).__name__})"

    async def _session(self, url: str, key: str, local: str) -> Optional[int]:
        from websockets.asyncio.client import connect

        ws_url = re.sub(r"^http", "ws", url.rstrip("/")) + "/api/rever3d/tunnel"
        tls = None
        if ws_url.startswith("wss:"):
            # сертификаты certifi (как у httpx): Python на macOS (uv) может не видеть системные
            import ssl
            try:
                import certifi
                tls = ssl.create_default_context(cafile=certifi.where())
            except ImportError:
                tls = ssl.create_default_context()
        async with connect(ws_url, additional_headers={"X-Rever3d-Key": key, "X-Rever3d-Version": __version__},
                           max_size=None, open_timeout=20, ping_interval=30, ping_timeout=60, ssl=tls,
                           user_agent_header=f"REVER-3D/{__version__}") as ws:
            self._ws = ws
            self._opened = True
            self.state = {"state": "ok", "message": "Удалённый доступ через CRM включён", "since": time.time()}
            log.info("туннель в CRM открыт")
            async for msg in ws:
                if isinstance(msg, (bytes, bytearray)) and len(msg) >= 5:
                    await self._on_frame(bytes(msg), local)
        return getattr(ws, "close_code", None)

    async def _drop_streams(self) -> None:
        for st in list(self._streams.values()):
            st.closed = True
            if st.task:
                st.task.cancel()
        self._streams.clear()

    # ------------------------------------------------------------------ кадры
    async def send(self, kind: int, sid: int, payload: bytes = b"") -> None:
        ws = self._ws
        if ws is None:
            raise ConnectionError("туннель закрыт")
        async with self._send_lock:
            await ws.send(frame(kind, sid, payload))

    async def _reset(self, sid: int, error: str) -> None:
        try:
            await self.send(RESET, sid, jbytes({"error": error[:300]}))
        except Exception:  # noqa: BLE001
            pass

    async def _on_frame(self, b: bytes, local: str) -> None:
        kind, sid, payload = b[0], int.from_bytes(b[1:5], "big"), b[5:]
        st = self._streams.get(sid)
        if kind in (REQ, WSREQ):
            if st or len(self._streams) >= MAX_STREAMS:
                await self._reset(sid, "слишком много запросов" if not st else "поток уже открыт")
                return
            try:
                req = json.loads(payload or b"{}")
            except ValueError:
                await self._reset(sid, "плохой запрос")
                return
            st = _Stream(sid)
            self._streams[sid] = st
            run = self._http_stream if kind == REQ else self._ws_stream
            st.task = asyncio.create_task(run(st, req, local))
            st.task.add_done_callback(lambda _t, s=sid: self._streams.pop(s, None))
            return
        if st is None:
            return
        if kind == DATA:
            st.inq.put_nowait(payload)
        elif kind == END:
            st.inq.put_nowait(None)
        elif kind == CREDIT and len(payload) >= 4:
            st.add_credit(int.from_bytes(payload[:4], "big"))
        elif kind == WSTEXT:
            st.inq.put_nowait(("text", payload.decode("utf-8", "replace")))
        elif kind == WSBIN:
            st.inq.put_nowait(("bin", payload))
        elif kind == WSCLOSE:
            try:
                d = json.loads(payload or b"{}")
            except ValueError:
                d = {}
            st.inq.put_nowait(("close", int(d.get("code") or 1000), str(d.get("reason") or "")))
        elif kind == RESET:
            st.closed = True
            if st.task:
                st.task.cancel()

    async def _send_data(self, st: _Stream, data: bytes) -> None:
        """DATA с учётом окна: больше, чем разрешил сервер, не отправляем."""
        view = memoryview(data)
        while view:
            while st.credit <= 0:
                st.credit_ev.clear()
                await st.credit_ev.wait()
            n = min(len(view), CHUNK, st.credit)
            await self.send(DATA, st.sid, bytes(view[:n]))
            st.credit -= n
            view = view[n:]

    # ------------------------------------------------------------------ HTTP
    def _client(self) -> httpx.AsyncClient:
        if self._http is None:
            self._http = httpx.AsyncClient(trust_env=False, timeout=httpx.Timeout(None, connect=10),
                                           limits=httpx.Limits(max_connections=MAX_STREAMS + 8),
                                           follow_redirects=False)
        return self._http

    async def _http_stream(self, st: _Stream, req: dict[str, Any], local: str) -> None:
        method = str(req.get("method") or "GET").upper()
        path = str(req.get("path") or "/")
        if not SAFE_PATH.match(path):
            await self._reset(st.sid, "плохой путь")
            return
        src = {str(k).lower(): str(v) for k, v in (req.get("headers") or {}).items()}
        headers = {k: v for k, v in src.items() if k not in HOP}
        headers["x-forwarded-prefix"] = PREFIX
        headers["x-forwarded-proto"] = "https"
        headers[TUNNEL_HEADER] = self.token
        has_body = method not in ("GET", "HEAD", "OPTIONS") or "content-length" in src or "transfer-encoding" in src

        async def body():  # тело запроса кадрами DATA, окно возвращаем по мере отправки
            while True:
                chunk = await st.inq.get()
                if chunk is None:
                    return
                yield chunk
                await self.send(CREDIT, st.sid, len(chunk).to_bytes(4, "big"))

        try:
            async with self._client().stream(method, local + path, headers=headers,
                                             content=body() if has_body else None) as r:
                rh: dict[str, Any] = {}
                for k, v in r.headers.multi_items():
                    k = k.lower()
                    if k in HOP:
                        continue
                    if k == "set-cookie":
                        rh.setdefault(k, []).append(v)     # несколько cookie - списком
                    else:
                        rh[k] = f"{rh[k]}, {v}" if k in rh else v
                await self.send(RES, st.sid, jbytes({"status": r.status_code, "headers": rh}))
                async for chunk in r.aiter_raw():
                    if chunk:
                        await self._send_data(st, chunk)
            await self.send(END, st.sid)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            log.debug("туннель %s %s: %s", method, path, e)
            await self._reset(st.sid, f"{type(e).__name__}: {e}"[:300])

    # ------------------------------------------------------------------ WebSocket
    async def _ws_stream(self, st: _Stream, req: dict[str, Any], local: str) -> None:
        from websockets.asyncio.client import connect

        path = str(req.get("path") or "/")
        if not SAFE_PATH.match(path):
            await self._reset(st.sid, "плохой путь")
            return
        src = {str(k).lower(): str(v) for k, v in (req.get("headers") or {}).items()}
        headers = {k: v for k, v in src.items() if k in WS_PASS}
        headers["X-Forwarded-Prefix"] = PREFIX
        headers["X-Forwarded-Proto"] = "https"
        headers[TUNNEL_HEADER] = self.token
        protos = [str(p) for p in (req.get("protocols") or []) if p] or None
        try:
            lws = await connect(re.sub(r"^http", "ws", local) + path, additional_headers=headers,
                                subprotocols=protos, max_size=None, open_timeout=10, proxy=None)
        except Exception as e:  # noqa: BLE001
            await self._reset(st.sid, f"WebSocket не открылся: {e}"[:300])
            return
        await self.send(WSOK, st.sid, jbytes({"protocol": lws.subprotocol or ""}))

        async def down() -> None:   # программа → браузер
            async for m in lws:
                await self.send(WSTEXT if isinstance(m, str) else WSBIN, st.sid,
                                m.encode() if isinstance(m, str) else bytes(m))

        async def up() -> None:     # браузер → программа
            while True:
                m = await st.inq.get()
                if m is None or m[0] == "close":
                    await lws.close(*(m[1:3] if m else (1000, "")))
                    return
                await lws.send(m[1])

        t_down, t_up = asyncio.create_task(down()), asyncio.create_task(up())
        try:
            await asyncio.wait({t_down, t_up}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for t in (t_down, t_up):
                t.cancel()
            code, reason = lws.close_code or 1000, lws.close_reason or ""
            await lws.close()
            if not st.closed:
                try:
                    await self.send(WSCLOSE, st.sid, jbytes({"code": code, "reason": reason}))
                except Exception:  # noqa: BLE001
                    pass
