"""Связь с REVER CRM (раздел «3D-печать» в CRM).

Принтеры видны только из офисной сети, поэтому программа сама раз в несколько
секунд пишет в CRM (POST /api/rever3d/sync) и забирает оттуда команды:

* программа → CRM: принтеры (статус, %, сколько осталось), каталог файлов для
  печати, сводку производства (себестоимость, формы), миниатюры по запросу CRM,
  итоги выполненных команд;
* CRM → программа: «пауза», «продолжить», «стоп», «печатать файл из каталога».

Ключ берётся в CRM: Настройки → REVER 3D. Пока ключа нет, связь выключена.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import socket
import time
from collections import OrderedDict
from typing import Any, Awaitable, Callable, Optional

import httpx

from . import __version__

log = logging.getLogger(__name__)

DEFAULT_URL = "https://crm.rever.kz"
FAST_S = 3.0          # кто-то смотрит раздел в CRM или выполняется команда
SLOW_S = 8.0
ERROR_S = 30.0
FULL_EVERY_S = 600.0  # каталог и производство - не реже раза в 10 минут
PRINT_WAIT_S = 30 * 60
THUMBS_BUDGET = 600_000   # байт base64 картинок в одном обмене


class CrmError(Exception):
    pass


def printer_art(cfg: dict[str, Any]) -> str:
    """Какую картинку принтера показать (как printerArt() в web/app.js)."""
    t = f"{cfg.get('model') or ''} {cfg.get('name') or ''}".lower()
    if cfg.get("technology") == "resin" or re.search(r"photon|saturn|mars|sonic|halot", t):
        return "resin"
    if re.search(r"a1 ?mini", t):
        return "a1mini"
    if "p1p" in t:
        return "corexy-open"
    if re.search(r"x1|x2d|p1s|p2s|h2d|h2s|h2c|h3c|centauri|kobra s1|k1|enclosed|qidi|voron", t):
        return "enclosed"
    return "bedslinger"


def library_entry(it: dict[str, Any], summarize: Callable[[dict[str, Any]], dict[str, Any]]) -> Optional[dict[str, Any]]:
    """Файл каталога, который можно сразу отправить на принтер (не 3D-модель для нарезки)."""
    a = it.get("analysis") or {}
    kind = a.get("kind") or it.get("kind")
    plates = 1
    if kind == "3mf":
        t = a.get("threemf") or {}
        if not t.get("is_sliced"):
            return None
        plates = max(1, len(t.get("plates") or []))
    elif kind not in ("gcode", "resin"):
        return None
    s = summarize(a) or {}
    return {
        "id": it["id"], "filename": it.get("filename") or "", "kind": kind,
        "technology": it.get("technology") or a.get("technology") or "",
        "time_s": s.get("time_s"), "weight_g": s.get("material_g"), "plates": plates,
        "thumb": str(it.get("thumb_len") or "") if it.get("has_thumb") else "",
        "uploaded_at": str(it.get("uploaded_at") or ""),
    }


def _hash(v: Any) -> str:
    return hashlib.sha1(json.dumps(v, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


class CrmSync:
    def __init__(self, db: Any, mgr: Any, production: Callable[[], dict[str, Any]],
                 summarize: Callable[[dict[str, Any]], dict[str, Any]],
                 client_factory: Optional[Callable[[], httpx.AsyncClient]] = None):
        self.db = db
        self.mgr = mgr
        self.production = production
        self.summarize = summarize
        self.client_factory = client_factory or (lambda: httpx.AsyncClient(timeout=25))
        self.device = socket.gethostname()[:80]
        self.state: dict[str, Any] = {"state": "off", "message": "Связь с CRM не настроена", "last_ok": 0.0}
        self._acks: list[dict[str, Any]] = []
        self._seen: "OrderedDict[str, Optional[dict[str, Any]]]" = OrderedDict()   # id команды → итог (None - выполняется)
        self._need_thumbs: list[str] = []
        self._sent: dict[str, tuple[str, float]] = {}    # что уже ушло: {"library": (хэш, когда), "production": ...}
        self._want: set[str] = {"library", "production"}
        self._wake = asyncio.Event()
        self._lock = asyncio.Lock()
        self._task: Optional[asyncio.Task] = None
        self._client: Optional[httpx.AsyncClient] = None
        self._jobs: set[asyncio.Task] = set()
        # заполняет app.py: поиск в сети и добавление принтера (те же проверки, что в окне «Добавить»)
        self.discover: Optional[Callable[[str], Awaitable[dict[str, Any]]]] = None
        self.add_printer: Optional[Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]] = None
        # CRM сообщает номер последнего выпуска - если он новее, сразу проверить обновление
        self.on_newer_version: Optional[Callable[[str], None]] = None
        self._newer_kick: Optional[float] = None   # когда последний раз запускали проверку

    # ------------------------------------------------------------------ настройки
    def config(self) -> tuple[str, str]:
        s = self.db.get_settings()
        url = str(s.get("crm_url") or DEFAULT_URL).strip().rstrip("/")
        if url and not re.match(r"^https?://", url):
            url = "https://" + url
        return url, str(s.get("crm_key") or "").strip()

    def info(self) -> dict[str, Any]:
        url, key = self.config()
        return {**self.state, "url": url, "key_set": bool(key), "device": self.device}

    # ------------------------------------------------------------------ цикл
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
        for t in list(self._jobs):
            t.cancel()
        if self._client:
            await self._client.aclose()
            self._client = None

    def kick(self) -> None:
        """Синхронизироваться сейчас (сменили настройки, есть итог команды)."""
        self._wake.set()

    async def _loop(self) -> None:
        while True:
            delay = SLOW_S
            url, key = self.config()
            if not key:
                self.state = {"state": "off", "message": "Связь с CRM не настроена", "last_ok": self.state.get("last_ok", 0.0)}
                delay = 10.0
            else:
                try:
                    fast = await self.sync_once()
                    delay = FAST_S if fast else SLOW_S
                except Exception as e:  # noqa: BLE001
                    delay = ERROR_S
                    if not isinstance(e, CrmError):
                        log.debug("CRM: %s", e)
            try:
                await asyncio.wait_for(self._wake.wait(), delay)
            except asyncio.TimeoutError:
                pass
            self._wake.clear()

    # ------------------------------------------------------------------ один обмен
    def _printers(self) -> list[dict[str, Any]]:
        out = []
        for snap in self.mgr.all_snapshots():
            cfg, st, caps = snap.get("config") or {}, snap.get("status") or {}, snap.get("capabilities") or {}
            temps = st.get("temps") or {}

            def tv(k: str, i: int) -> Any:
                t = temps.get(k) or {}
                return t.get("current") if i == 0 else t.get("target")

            mat = next((m for m in st.get("materials") or [] if m.get("active")), None)
            out.append({
                "id": cfg.get("id"), "name": cfg.get("name") or cfg.get("host") or "", "model": cfg.get("model") or "",
                "kind": cfg.get("kind") or "", "technology": cfg.get("technology") or "", "art": printer_art(cfg),
                "state": st.get("state") or "offline", "progress": st.get("progress"),
                "remaining_s": st.get("remaining_s"), "elapsed_s": st.get("elapsed_s"),
                "layer": st.get("layer"), "total_layers": st.get("total_layers"), "filename": st.get("filename") or "",
                "temps": {"nozzle": tv("nozzle", 0), "nozzle_target": tv("nozzle", 1), "bed": tv("bed", 0),
                          "bed_target": tv("bed", 1), "chamber": tv("chamber", 0)},
                "material": " ".join(x for x in ((mat or {}).get("type"), (mat or {}).get("name")) if x),
                "error": st.get("error") or snap.get("last_error") or "", "message": st.get("message") or "",
                "caps": {"pause": bool(caps.get("pause")), "stop": bool(caps.get("stop")),
                         "print": bool(caps.get("upload") and caps.get("start"))},
                "accepts": snap.get("accepts") or [],
            })
        return out

    def _library(self) -> list[dict[str, Any]]:
        sizes = self.db.library_thumb_sizes()
        out = []
        for it in self.db.list_library():
            it["thumb_len"] = sizes.get(it["id"], 0)
            e = library_entry(it, self.summarize)
            if e:
                out.append(e)
        return out

    def build_payload(self) -> dict[str, Any]:
        body: dict[str, Any] = {"device": self.device, "name": "REVER 3D", "version": __version__,
                                "printers": self._printers()}
        now = time.time()
        for part, make in (("library", self._library), ("production", self.production)):
            try:
                val = make()
            except Exception:  # noqa: BLE001
                log.exception("CRM: %s", part)
                continue
            h = _hash(val)
            last = self._sent.get(part)
            if part in self._want or not last or last[0] != h or now - last[1] > FULL_EVERY_S:
                body[part] = val
                body.setdefault("_hashes", {})[part] = h
        thumbs: dict[str, str] = {}
        budget = THUMBS_BUDGET   # веб-сервер CRM может не принять большой запрос - картинки порциями
        for lid in self._need_thumbs[:6]:
            it = self.db.get_library_item(lid, with_thumb=True)
            data = (it or {}).get("thumbnail") or ""
            if data and (len(data) <= budget or not thumbs) and len(data) < 1_400_000:
                thumbs[lid] = data
                budget -= len(data)
        if thumbs:
            body["thumbs"] = thumbs
        if self._acks:
            body["acks"] = list(self._acks)
        return body

    async def sync_once(self) -> bool:
        async with self._lock:
            url, key = self.config()
            if not key:
                raise CrmError("Нет ключа CRM")
            body = self.build_payload()
            hashes = body.pop("_hashes", {})
            if self._client is None:
                self._client = self.client_factory()
            try:
                r = await self._client.post(f"{url}/api/rever3d/sync", json=body,
                                            headers={"X-Rever3d-Key": key, "User-Agent": f"REVER-3D/{__version__}"})
            except httpx.HTTPError as e:
                self._fail(f"CRM не отвечает ({type(e).__name__}). Проверьте интернет и адрес CRM.")
                raise CrmError(self.state["message"]) from e
            try:
                d = r.json()
            except ValueError:
                d = {}
            if r.status_code in (401, 403):
                self._fail(d.get("error") or "CRM не принимает ключ. Возьмите новый: CRM → Настройки → REVER 3D.")
                raise CrmError(self.state["message"])
            if r.status_code == 404:
                self._fail("В этой CRM нет раздела REVER 3D (адрес CRM указан верно?)")
                raise CrmError(self.state["message"])
            if r.status_code != 200 or not d.get("ok"):
                self._fail(d.get("error") or f"CRM ответила кодом {r.status_code}")
                raise CrmError(self.state["message"])
            # CRM приняла: что ушло - считаем доставленным
            now = time.time()
            for part, h in hashes.items():
                self._sent[part] = (h, now)
                self._want.discard(part)
            sent = body.get("acks") or []
            # по самим записям, а не по id: пока шёл запрос, «выполняется» могло смениться итогом
            self._acks = [a for a in self._acks if not any(a is x for x in sent)]
            sent_thumbs = set(body.get("thumbs") or {})
            left = [x for x in self._need_thumbs if x not in sent_thumbs]   # не влезли в этот обмен
            self._need_thumbs = (left + [str(x) for x in (d.get("need_thumbs") or []) if str(x) not in left])[:12]
            if d.get("want_library"):
                self._want.add("library")
            if d.get("want_production"):
                self._want.add("production")
            self._check_latest(str(d.get("latest_version") or ""))
            for c in d.get("commands") or []:
                self._accept(c)
            self.state = {"state": "ok", "message": "На связи с CRM", "last_ok": now}
            running = any(v is None for v in self._seen.values())
            return bool(d.get("fast")) or running or bool(self._acks) or bool(self._need_thumbs)

    def _check_latest(self, latest: str) -> None:
        """Вышла новая версия - не ждать часовой проверки (не чаще раза в 10 минут)."""
        if not latest or not self.on_newer_version:
            return
        from .updater import parse_version
        if parse_version(latest) <= parse_version(__version__):
            return
        # monotonic() на Windows отсчитывается от включения ПК - сразу после включения он меньше 600
        if self._newer_kick is not None and time.monotonic() - self._newer_kick < 600:
            return
        self._newer_kick = time.monotonic()
        log.info("CRM: вышла версия %s, проверяю обновление", latest)
        try:
            self.on_newer_version(latest)
        except Exception:  # noqa: BLE001
            log.exception("проверка обновления")

    def _fail(self, msg: str) -> None:
        if self.state.get("message") != msg:
            log.warning("CRM: %s", msg)
        self.state = {"state": "error", "message": msg, "last_ok": self.state.get("last_ok", 0.0)}

    # ------------------------------------------------------------------ команды из CRM
    def _accept(self, c: dict[str, Any]) -> None:
        cid = str(c.get("id") or "")
        if not cid:
            return
        if cid in self._seen:
            ack = self._seen[cid]
            if ack is not None and all(a["id"] != cid for a in self._acks):
                self._acks.append(ack)   # итог потерялся по дороге - отправить ещё раз
            return
        self._seen[cid] = None
        while len(self._seen) > 300:
            self._seen.popitem(last=False)
        t = asyncio.create_task(self._run(cid, c))
        self._jobs.add(t)
        t.add_done_callback(self._jobs.discard)

    def _finish(self, cid: str, ack: dict[str, Any]) -> None:
        self._seen[cid] = ack
        self._acks = [a for a in self._acks if a["id"] != cid] + [ack]
        self.kick()

    def _running(self, cid: str) -> None:
        """CRM: команда взята, итог будет позже (не отдавать её повторно)."""
        self._acks = [a for a in self._acks if a["id"] != cid] + [{"id": cid, "status": "running"}]
        self.kick()

    async def _run_setup(self, cid: str, action: str, c: dict[str, Any], who: str) -> None:
        """Поиск и добавление принтеров из CRM (с любого устройства, программа - в офисной сети)."""
        params = c.get("params") if isinstance(c.get("params"), dict) else {}
        by = f" ({who})" if who else ""
        try:
            self._running(cid)
            if action == "discover":
                if not self.discover:
                    raise CrmError("Поиск принтеров недоступен")
                res = await self.discover(str(params.get("subnet") or ""))
                keep = ("kind", "host", "name", "model", "serial", "technology", "firmware", "port", "needs",
                        "notes", "already_added")
                res = {"subnet": res.get("subnet") or "", "took_s": res.get("took_s"),
                       "printers": [{k: p.get(k) for k in keep} for p in (res.get("printers") or [])[:50]]}
                self._finish(cid, {"id": cid, "ok": True, "result": res})
                text = f"CRM{by}: поиск принтеров — найдено {len(res['printers'])}"
            else:
                if not self.add_printer:
                    raise CrmError("Добавление принтеров недоступно")
                body = params.get("printer") if isinstance(params.get("printer"), dict) else {}
                res = await self.add_printer(body)
                self._finish(cid, {"id": cid, "ok": True, "result": res})
                text = f"CRM{by}: добавлен {res.get('name') or ''}"
            await self.mgr.broadcast({"type": "toast", "text": text, "level": "info"})
            if action == "add_printer":
                await self.mgr.broadcast({"type": "printers_changed"})
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            log.warning("команда CRM %s: %s", action, e)   # без params: там может быть код доступа
            msg = getattr(e, "detail", None) or str(e) or type(e).__name__
            self._finish(cid, {"id": cid, "ok": False, "error": str(msg)[:300]})

    async def _run(self, cid: str, c: dict[str, Any]) -> None:
        action = str(c.get("action") or "")
        pid = str(c.get("printer_id") or "")
        who = str(c.get("by") or "").strip()
        names = {"pause": "пауза", "resume": "продолжить", "stop": "стоп", "print": "печать"}
        if action in ("discover", "add_printer"):
            return await self._run_setup(cid, action, c, who)
        try:
            drv = self.mgr.get(pid)
            if action == "pause":
                await drv.pause()
            elif action == "resume":
                await drv.resume()
            elif action == "stop":
                await drv.cancel()
            elif action == "print":
                self._running(cid)
                tid = await self.mgr.send_file(pid, str(c.get("library_id") or ""), True, int(c.get("plate") or 1))
                t0 = time.monotonic()
                while True:
                    tr = self.mgr.transfers.get(tid) or {}
                    if tr.get("status") in ("done", "error"):
                        break
                    if time.monotonic() - t0 > PRINT_WAIT_S:
                        raise CrmError("Файл не успел загрузиться на принтер за 30 минут")
                    await asyncio.sleep(1)
                if tr.get("status") == "error":
                    raise CrmError(tr.get("error") or "Не получилось отправить файл")
            else:
                raise CrmError("Неизвестная команда")
            self._finish(cid, {"id": cid, "ok": True})
            text = f"CRM{f' ({who})' if who else ''}: {names.get(action, action)} — {drv.cfg.name}"
            await self.mgr.broadcast({"type": "toast", "text": text, "level": "info"})
        except asyncio.CancelledError:
            raise
        except KeyError:
            self._finish(cid, {"id": cid, "ok": False, "error": "Принтер или файл не найден в REVER 3D"})
        except Exception as e:  # noqa: BLE001
            log.warning("команда CRM %s %s: %s", action, pid, e)
            self._finish(cid, {"id": cid, "ok": False, "error": (str(e) or type(e).__name__)[:300]})
