"""HTTP API и интерфейс REVER 3D (внутреннее имя пакета — printhub)."""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import re
import secrets
import shutil
import tempfile
import time
import uuid
from contextlib import asynccontextmanager
from dataclasses import asdict
from pathlib import Path
from typing import Any, Optional
from urllib.parse import quote

from fastapi import Body, FastAPI, File, HTTPException, Query, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.background import BackgroundTask


class NoCacheStatic(StaticFiles):
    """Интерфейс без кэша: после обновления браузер сразу берёт новые файлы (без Ctrl+F5)."""

    async def get_response(self, path: str, scope):  # type: ignore[no-untyped-def]
        r = await super().get_response(path, scope)
        r.headers["Cache-Control"] = "no-cache"
        return r

from . import __version__
from .auth import Auth, PIN_RE, PinError
from .analysis.lazy import mesh as meshmod
from .analysis.lazy import mold as moldmod
from .analysis.cost import calc_cost
from .crm_sync import DEFAULT_URL as CRM_DEFAULT_URL, CrmSync
from . import backup as backupmod
from .db import DEFAULT_SETTINGS, Database
from .tunnel import Tunnel
from .discovery import default_subnet, discover_all, parse_subnet
from .drivers import all_driver_classes, get_driver_class
from .drivers.base import DriverError, NotSupported
from .library import analyze_path, safe_filename, store_upload
from .manager import REASONS, PrinterManager, _file_model as file_model, _same_model as same_model, summarize_analysis
from .models import FileEntry, PrinterConfig
from .previews import PreviewCache
from . import production as prodmod
from .notify import send_telegram
from . import hms
from . import slicer as slicermod

log = logging.getLogger("printhub.app")


WEB_DIR = Path(__file__).parent / "web"


def create_app(data_dir: Optional[str] = None, demo: bool = False) -> FastAPI:
    data = Path(data_dir or os.environ.get("PRINTHUB_DATA", Path.cwd() / "data")).resolve()
    data.mkdir(parents=True, exist_ok=True)
    restored = backupmod.apply_pending_restore(data)      # перенос с другого компьютера — до открытия базы
    db = Database(data / "printhub.sqlite3")
    db.seed_materials()
    mgr = PrinterManager(db, data)
    backupmod.fix_moved_paths(db, mgr.library_dir)       # пути каталога после переноса папки данных

    demo_obj = None
    if demo:
        from .demo import Demo
        demo_obj = Demo(db, data)

    from .updater import Updater

    updater = Updater(data, db.get_settings,
                      is_busy=lambda: app.state.working > 0 or
                      any(t.get("status") in ("slicing", "uploading", "starting") for t in mgr.transfers.values()),
                      broadcast=mgr.broadcast)

    def find_error_book() -> None:
        """Справочник ошибок Bambu лежит рядом с профилями Bambu Studio (resources/hms)."""
        s = db.get_settings()
        try:
            for x in [{"path": s.get("slicer_path", "")}] + slicermod.find_slicers(""):
                root = slicermod.profiles_root(x["path"], s.get("slicer_profiles_dir", "") if x["path"] == s.get("slicer_path") else "")
                if root and any((root.parent / "hms").glob("hms_ru_*.json")):
                    hms.set_catalog(root.parent / "hms")
                    return
        except OSError as e:
            log.info("справочник ошибок Bambu: %s", e)

    @asynccontextmanager
    async def lifespan(app: FastAPI):  # noqa: ANN202
        if demo_obj:
            await demo_obj.start()
        await asyncio.to_thread(find_error_book)
        await mgr.start()
        if not demo:
            updater.start()
        await app.state.crm.start()
        await app.state.tunnel.start()
        yield
        await app.state.tunnel.stop()
        await app.state.crm.stop()
        await updater.stop()
        await mgr.stop()
        if demo_obj:
            await demo_obj.stop()

    app = FastAPI(title="REVER 3D", version=__version__, lifespan=lifespan)
    app.state.db = db
    app.state.mgr = mgr
    app.state.updater = updater

    app.state.working = 0          # сколько сейчас идёт нарезок, сборок форм, загрузок: обновление их ждёт

    # ------------------------------------------------------------------ вход по ПИН-коду (auth.py)
    auth = Auth(data, lambda: str(db.get_settings().get("auth_password") or ""))
    app.state.auth = auth
    app.state.shutdown_token = ""
    app.state.request_shutdown = None

    @app.post("/api/system/shutdown", include_in_schema=False)
    async def system_shutdown(request: Request) -> dict[str, Any]:
        tok = app.state.shutdown_token
        host = request.client.host if request.client else ""
        if not tok or host not in ("127.0.0.1", "::1") or \
                not secrets.compare_digest(request.headers.get("x-shutdown-token", ""), tok):
            raise HTTPException(403, "Запрещено")
        if app.state.request_shutdown:
            app.state.request_shutdown()
        return {"ok": True}

    # без входа: только состояние входа, сам вход, «жива ли программа» и остановка установщиком (по своему токену)
    open_paths = {"/api/auth", "/api/auth/login", "/api/info", "/api/system/shutdown"}

    @app.middleware("http")
    async def auth_mw(request: Request, call_next):  # noqa: ANN001, ANN202
        path = request.scope["path"]      # не request.url: его путь можно подменить заголовком Host
        guarded = path.startswith(("/api", "/docs", "/redoc", "/openapi"))
        if guarded:
            try:
                if path in open_paths:
                    if request.method != "GET" and auth.foreign_page(request):
                        raise PinError("Запрос с чужого сайта отклонён", 403)
                else:
                    auth.allow(request)
            except PinError as e:
                return pin_response(e)
        work = guarded and not path.startswith(("/api/update", "/api/auth")) and \
            (request.method not in ("GET", "HEAD") or path.endswith("/files/download"))
        app.state.working += work
        try:
            return await call_next(request)
        finally:
            app.state.working -= work

    def pin_response(e: PinError) -> JSONResponse:
        return JSONResponse({"detail": str(e)}, status_code=e.status,
                            headers={"Retry-After": str(e.retry_after)} if e.retry_after else None)

    @app.get("/api/auth")
    async def auth_state(request: Request) -> dict[str, Any]:
        pin = auth.get_pin()
        return {"state": auth.state(request), "digits": not pin or pin.isdigit(), "version": __version__,
                "pin": bool(pin), "trusted": auth.is_trusted(request)}

    @app.post("/api/auth/login")
    async def auth_login(request: Request, body: dict[str, Any] = Body(...)) -> Response:
        try:
            auth.check_pin(request, str(body.get("pin") or ""))
        except PinError as e:
            return pin_response(e)
        resp = JSONResponse({"state": "ok"})
        auth.set_cookies(resp, request, auth.get_pin())
        return resp

    @app.post("/api/auth/pin")
    async def auth_set_pin(request: Request, body: dict[str, Any] = Body(...)) -> Response:
        """Придумать код (только на этом компьютере или из CRM) или сменить его — зная прежний."""
        new = str(body.get("new") or "").strip()
        if not PIN_RE.fullmatch(new):
            raise HTTPException(400, "ПИН-код — от 4 до 12 цифр")
        if auth.get_pin():
            try:
                auth.check_pin(request, str(body.get("current") or ""))
            except PinError as e:
                return JSONResponse({"detail": str(e).replace("Неверный", "Неверный текущий")},
                                    status_code=400 if e.status == 401 else e.status)
        db.update_settings({"auth_password": new})
        await mgr.broadcast({"type": "auth_changed"})      # остальные устройства войдут заново
        resp = JSONResponse({"state": "ok"})
        auth.set_cookies(resp, request, new)
        return resp

    @app.post("/api/auth/logout")
    async def auth_logout(request: Request) -> Response:
        resp = JSONResponse({"state": "locked"})
        auth.set_cookies(resp, request, None)
        return resp

    @app.exception_handler(ValueError)
    async def bad_value(request: Request, e: ValueError) -> JSONResponse:
        log.warning("%s: %s", request.scope["path"], e, exc_info=True)
        return JSONResponse({"detail": f"Неверное значение: {e}"[:300]}, status_code=400)

    # Защита от внедрения скриптов (CSP). Через CRM интерфейс живёт на одном адресе с CRM
    # (crm.rever.kz/r3d/), поэтому чужой скрипт в имени файла или принтера мог бы добраться до входа
    # в CRM. Браузер выполняет только файлы программы и два её встроенных скрипта (по хэшу).
    def _csp() -> str:
        import hashlib
        import re as _re
        try:
            html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
        except OSError:
            html = ""
        hashes = " ".join("'sha256-" + base64.b64encode(hashlib.sha256(m.encode()).digest()).decode() + "'"
                          for m in _re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", html, _re.S))
        return ("default-src 'self'; script-src 'self' " + hashes + "; style-src 'self' 'unsafe-inline'; "
                "img-src 'self' data: blob:; connect-src 'self'; font-src 'self' data:; worker-src 'self' blob:; "
                "object-src 'none'; base-uri 'self'; form-action 'self'")
    csp = _csp()

    @app.middleware("http")
    async def csp_mw(request: Request, call_next):  # noqa: ANN001, ANN202
        resp = await call_next(request)
        if resp.headers.get("content-type", "").startswith("text/html"):
            resp.headers["Content-Security-Policy"] = csp
            resp.headers["X-Content-Type-Options"] = "nosniff"
        return resp

    def err(e: Exception) -> HTTPException:
        if isinstance(e, KeyError):
            return HTTPException(404, "Не найдено")
        if isinstance(e, NotSupported):
            return HTTPException(400, str(e))
        if isinstance(e, (DriverError, ValueError)):
            return HTTPException(400, str(e))
        log.exception("ошибка запроса")
        return HTTPException(500, f"{type(e).__name__}: {e}")

    # ------------------------------------------------------------------ общее
    @app.get("/api/info")
    async def info(request: Request) -> dict[str, Any]:
        try:
            auth.allow(request)
        except PinError:        # без входа — только «программа работает» (проверяют REVER CRM и второй запуск)
            return {"version": __version__, "locked": True}
        s = db.get_settings()
        return {"version": __version__, "data_dir": str(data), "subnet": default_subnet(),
                "update": dict(updater.state),
                "slicers": slicermod.find_slicers(s.get("slicer_path", "")),
                "prusaslicer": slicermod.find_prusaslicer(s.get("prusaslicer_path", "")),
                "uvtools": slicermod.find_uvtools(s.get("uvtools_path", ""))}

    @app.get("/api/drivers")
    async def drivers() -> list[dict[str, Any]]:
        return [c.describe() for c in all_driver_classes()]

    # ------------------------------------------------------------------ принтеры
    @app.get("/api/printers")
    async def printers() -> list[dict[str, Any]]:
        return mgr.all_snapshots()

    def cfg_from_body(body: dict[str, Any], pid: Optional[str] = None) -> PrinterConfig:
        known = PrinterConfig.__dataclass_fields__.keys()
        d = {k: v for k, v in body.items() if k in known}
        d["id"] = pid or d.get("id") or uuid.uuid4().hex[:8]
        if not d.get("kind") or not get_driver_class(d["kind"]):
            raise HTTPException(400, "Неизвестный тип принтера")
        if not d.get("host"):
            raise HTTPException(400, "Укажите IP-адрес принтера")
        d.setdefault("name", d["host"])
        cls = get_driver_class(d["kind"])
        if cls and "technology" not in body:
            d["technology"] = cls.technology
        if d.get("port") is not None:
            try:
                d["port"] = int(d["port"] or 0)
            except (TypeError, ValueError) as e:
                raise HTTPException(400, "Порт — это число") from e
        bv = d.get("build_volume")
        if isinstance(bv, list):
            d["build_volume"] = [float(x or 0) for x in (bv + [0, 0, 0])[:3]]
        return PrinterConfig(**d)

    @app.post("/api/printers")
    async def add_printer(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
        cfg = remembered(cfg_from_body(body))
        old = mgr.known_as(cfg.kind, cfg.host, cfg.serial, cfg.port)
        if old:             # тот же принтер ещё раз — обновляем, а не плодим двойника
            cfg.id = old.id
            cfg.access_code, cfg.api_key = cfg.access_code or old.access_code, cfg.api_key or old.api_key
        db.save_printer(cfg)
        await mgr.add_driver(cfg)
        return mgr.snapshot(cfg.id)

    def remembered(cfg: PrinterConfig) -> PrinterConfig:
        """Принтер уже был в списке, а код не ввели — берём прежний."""
        k = db.known_printer(cfg.kind, cfg.serial, cfg.host)
        for f in ("access_code", "api_key"):
            if getattr(cfg, f) in ("", "••••"):
                setattr(cfg, f, k.get(f) or "")
        return cfg

    @app.put("/api/printers/{pid}")
    async def update_printer(pid: str, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
        old = db.get_printer(pid)
        if not old:
            raise HTTPException(404, "Принтер не найден")
        merged = old.to_dict()
        for k, v in body.items():
            if k in ("access_code", "api_key") and v == "••••":
                continue  # секрет не меняли
            merged[k] = v
        cfg = cfg_from_body(merged, pid)
        db.save_printer(cfg)
        if cfg.enabled:
            await mgr.add_driver(cfg)
        else:
            await mgr.remove_driver(pid)
        return mgr.snapshot(pid)

    @app.delete("/api/printers/{pid}")
    async def delete_printer(pid: str) -> dict[str, Any]:
        await mgr.remove_driver(pid)
        db.delete_printer(pid)
        await mgr.broadcast({"type": "printers_changed"})
        return {"ok": True}

    def with_stored_secrets(body: dict[str, Any]) -> dict[str, Any]:
        """В окне настроек секреты показаны точками — подставляем сохранённые значения."""
        body = dict(body)
        old = db.get_printer(body.get("id", "")) if body.get("id") else None
        for k in ("access_code", "api_key"):
            if body.get(k) == "••••":
                body[k] = getattr(old, k) if old else ""
        return body

    @app.post("/api/printers/diagnose")
    async def diagnose_printer(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
        cfg = remembered(cfg_from_body(with_stored_secrets(body), "diag"))
        drv = mgr.make_driver(cfg)
        drv.on_update = None
        try:
            steps = await asyncio.wait_for(drv.diagnose(), 60)
        except asyncio.TimeoutError:
            steps = [{"step": "Диагностика", "ok": False, "detail": "не уложилась в 60 секунд"}]
        except Exception as e:  # noqa: BLE001
            steps = [{"step": "Диагностика", "ok": False, "detail": str(e) or type(e).__name__}]
        finally:
            await drv.close()
        return {"steps": steps, "ok": all(s["ok"] for s in steps), "suggest_host": getattr(drv, "suggest_host", "")}

    @app.post("/api/printers/test")
    async def test_printer(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
        cfg = remembered(cfg_from_body(with_stored_secrets(body), "test"))
        drv = mgr.make_driver(cfg)
        drv.on_update = None
        try:
            return await asyncio.wait_for(drv.test_connection(), 20)
        except asyncio.TimeoutError:
            return {"ok": False, "error": "Нет ответа за 20 секунд"}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": str(e) or type(e).__name__}
        finally:
            await drv.close()

    @app.get("/api/discover")
    async def discover(scan: bool = True, subnet: str = "") -> dict[str, Any]:
        return await discover_printers(scan, subnet)

    @app.get("/api/discover/stream")
    async def discover_stream(subnet: str = "") -> StreamingResponse:
        """Поиск с показом по ходу: строки JSON — {"printer": …} по мере находок, в конце {"done": …}."""
        if subnet.strip():
            parse_subnet(subnet)           # опечатка в адресе — ошибка сразу, а не «ничего не найдено»
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue()

        async def work() -> None:
            try:
                q.put_nowait({"done": await discover_printers(True, subnet.strip(), lambda x: q.put_nowait({"printer": x}))})
            except Exception as e:  # noqa: BLE001
                log.exception("поиск принтеров")
                q.put_nowait({"error": str(e) or type(e).__name__})

        async def gen():  # noqa: ANN202
            task = asyncio.create_task(work())
            try:
                while True:
                    m = await q.get()
                    yield json.dumps(m, ensure_ascii=False, default=str) + "\n"
                    if "printer" not in m:
                        return
            finally:
                task.cancel()              # окно закрыли — сеть больше не опрашиваем
        return StreamingResponse(gen(), media_type="application/x-ndjson", headers={"Cache-Control": "no-store"})

    async def discover_printers(scan: bool = True, subnet: str = "", on_found: Any = None) -> dict[str, Any]:
        s = subnet or db.get_settings().get("discovery_subnet") or None
        t = time.time()

        def view(d: Any) -> dict[str, Any]:
            k = db.known_printer(d.kind, d.serial, d.host)
            return {**d.__dict__, "already_added": mgr.known_as(d.kind, d.host, d.serial) is not None,
                    "code_saved": bool(k.get("access_code") or k.get("api_key")), "saved_name": k.get("name") or ""}
        found = await discover_all(scan=scan, subnet=s, on_found=(lambda d: on_found(view(d))) if on_found else None)
        for d in found:
            await mgr.moved(d)
        items = [view(d) for d in found]
        return {"subnet": s or default_subnet(), "took_s": round(time.time() - t, 1), "printers": items}

    @app.post("/api/printers/{pid}/action")
    async def action(pid: str, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
        try:
            drv = mgr.get(pid)
            a = body.get("action")
            if a == "pause":
                await drv.pause()
            elif a == "resume":
                await drv.resume()
            elif a == "stop":
                await drv.cancel()
            elif a == "light":
                await drv.set_light(bool(body.get("value")))
            elif a == "speed":
                await drv.set_speed(str(body.get("value")))
            elif a == "gcode":
                await drv.send_gcode(str(body.get("value", "")))
            elif a == "ready":
                mgr.set_ready(pid, bool(body.get("value", True)))
                await mgr.check_queue(pid)
            else:
                raise HTTPException(400, "Неизвестное действие")
            return {"ok": True}
        except HTTPException:
            raise
        except Exception as e:  # noqa: BLE001
            raise err(e) from e

    @app.get("/api/printers/{pid}/files")
    async def printer_files(pid: str) -> list[dict[str, Any]]:
        try:
            files = await asyncio.wait_for(mgr.list_files(pid), 30)
            return [f.__dict__ for f in files]
        except asyncio.TimeoutError as e:
            raise HTTPException(504, "Принтер не ответил") from e
        except Exception as e:  # noqa: BLE001
            raise err(e) from e

    async def pull_from_printer(pid: str, path: str) -> tuple[str, str]:
        """Скачать файл с принтера во временный файл: (путь, имя файла)."""
        name = os.path.basename(path.rstrip("/")) or "file"
        fd, tmp = tempfile.mkstemp(dir=data, suffix=".part")
        os.close(fd)
        try:
            await asyncio.wait_for(mgr.get(pid).download_file(path, tmp), 900)
        except asyncio.TimeoutError as e:
            os.unlink(tmp)
            raise HTTPException(504, "Принтер не отдал файл за 15 минут") from e
        except Exception as e:  # noqa: BLE001
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise err(e) from e
        return tmp, name

    previews = PreviewCache(data / "previews")

    @app.post("/api/printers/{pid}/files/previews")
    async def printer_file_previews(pid: str, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
        """Карточки файлов: [{path, name, size, modified}] → {путь: {time_s, weight_g, thumb, key}}.
        Из кэша — сразу; остальное читается с принтера кусками (до 12 файлов за запрос)."""
        out: dict[str, Any] = {}
        todo: list[tuple[str, FileEntry]] = []
        for f in (body.get("files") or [])[:12]:
            path = str(f.get("path") or "")
            if not path:
                continue
            k = PreviewCache.key(pid, path, f.get("size"), f.get("modified"))
            hit = previews.get(k)
            if hit is not None and not hit.get("thumb") and hit.get("time_s") is None:
                hit = None          # пустая карточка (старые версии кэшировали недочитанные) - пересчитать
            if hit is not None:
                out[path] = {**hit, "key": k}
            else:
                todo.append((k, FileEntry(name=str(f.get("name") or os.path.basename(path)), path=path,
                                          size=f.get("size"), modified=f.get("modified"))))
        if todo:
            try:
                res = await asyncio.wait_for(mgr.get(pid).file_previews([e for _, e in todo]), 900)
            except NotSupported:
                return {"supported": False, "previews": out}
            except asyncio.TimeoutError as e:
                raise HTTPException(504, "Принтер слишком долго отдаёт файлы") from e
            except Exception as e:  # noqa: BLE001
                raise err(e) from e
            for k, e in todo:
                r = res.get(e.path)
                if r is None:
                    continue
                if r.get("error"):
                    out[e.path] = {"error": r["error"], "key": k}
                elif r.get("incomplete") and not r.get("png") and r.get("time_s") is None:
                    out[e.path] = {"error": "Файл не дочитался — попробуйте открыть список ещё раз", "key": k}
                else:
                    r.pop("incomplete", None)
                    out[e.path] = {**await asyncio.to_thread(previews.put, k, r), "key": k}
                    if out[e.path].get("thumb") and e.name.lower().endswith(".3mf"):
                        previews.remember_3mf(pid, e.name, k, r.get("plate"))
        # plate_N.gcode из /cache: картинки в нём нет - берём у его .gcode.3mf
        for path, card in out.items():
            if not card.get("error") and not card.get("thumb"):
                alt = previews.png_for_plate(pid, path)
                if alt:
                    card.update(thumb=True, key=alt)
        return {"supported": True, "previews": out}

    @app.get("/api/previews/{key}.png")
    async def preview_png(key: str) -> FileResponse:
        p = previews.png_path(key)
        if not p:
            raise HTTPException(404, "Картинки нет")
        return FileResponse(p, media_type="image/png", headers={"Cache-Control": "max-age=86400"})

    @app.get("/api/printers/{pid}/files/download")
    async def printer_download_file(pid: str, path: str = Query(...)) -> FileResponse:
        tmp, name = await pull_from_printer(pid, path)
        return FileResponse(tmp, filename=name, media_type="application/octet-stream",
                            background=BackgroundTask(os.unlink, tmp))

    @app.post("/api/printers/{pid}/files/import")
    async def printer_import_file(pid: str, path: str = Query(...)) -> dict[str, Any]:
        tmp, name = await pull_from_printer(pid, path)
        try:
            return await add_to_library(tmp, name, pid)
        except Exception as e:  # noqa: BLE001
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise err(e) from e

    @app.delete("/api/printers/{pid}/files")
    async def printer_delete_file(pid: str, path: str = Query(...)) -> dict[str, Any]:
        try:
            await mgr.get(pid).delete_file(path)
            db.drop_printer_file(pid, path)
            await mgr.broadcast({"type": "library_changed"})
            return {"ok": True}
        except Exception as e:  # noqa: BLE001
            raise err(e) from e

    @app.post("/api/printers/{pid}/print")
    async def printer_print(pid: str, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
        try:
            await mgr.get(pid).start_print(body["path"], body.get("options") or {})
            return {"ok": True}
        except Exception as e:  # noqa: BLE001
            raise err(e) from e

    @app.get("/api/printers/{pid}/camera.mjpg")
    async def camera_mjpg(pid: str) -> StreamingResponse:
        try:
            hub = mgr.camera(pid)
        except KeyError as e:
            raise HTTPException(404, "Принтер не найден") from e
        if not mgr.get(pid).capabilities().camera:
            raise HTTPException(400, "У этого принтера нет доступной камеры")
        fps = float(db.get_settings().get("camera_fps") or 2)

        async def gen():  # noqa: ANN202
            last = 0.0
            async for frame in hub.frames():
                now = time.monotonic()
                if now - last < 1.0 / max(fps, 0.2):
                    continue
                last = now
                yield (b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: " + str(len(frame)).encode()
                       + b"\r\n\r\n" + frame + b"\r\n")
        return StreamingResponse(gen(), media_type="multipart/x-mixed-replace; boundary=frame",
                                 headers={"Cache-Control": "no-store"})

    @app.get("/api/printers/{pid}/camera.jpg")
    async def camera_jpg(pid: str) -> Response:
        try:
            hub = mgr.camera(pid)
        except KeyError as e:
            raise HTTPException(404, "Принтер не найден") from e
        frame = await hub.snapshot()
        if not frame:
            raise HTTPException(503, hub.error or "Камера не отвечает")
        return Response(frame, media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    # ------------------------------------------------------------------ библиотека
    @app.get("/api/library")
    async def library() -> list[dict[str, Any]]:
        items = db.list_library()
        where = mgr.where(items)
        for it in items:
            it["printers"] = where.get(it["id"], {})
            it["summary"] = summarize_analysis(it["analysis"])
            a = it["analysis"]
            it["analysis"] = {k: a[k] for k in ("kind", "technology", "error") if k in a}
            if "threemf" in a:
                it["plates"] = len(a["threemf"].get("plates", []))
        return items

    async def add_to_library(tmp: str, filename: str, printer_id: str = "") -> dict[str, Any]:
        """Временный файл → каталог: перенос, разбор (время, граммы, картинка), запись в базу."""
        item = store_upload(tmp, filename or "file", mgr.library_dir)
        cfg = db.get_printer(printer_id) if printer_id else None
        bv = cfg.build_volume if cfg else None
        tech = cfg.technology if cfg else "fdm"
        analysis, thumb = await asyncio.to_thread(analyze_path, item["stored_path"], item["filename"], bv, tech)
        item.update(kind=analysis["kind"], technology=analysis.get("technology", ""), analysis=analysis,
                    thumbnail=thumb)
        db.add_library_item(item)
        await mgr.broadcast({"type": "library_changed"})
        res = db.get_library_item(item["id"]) or {}
        res["summary"] = summarize_analysis(res.get("analysis") or {})
        return res

    @app.post("/api/library")
    async def library_upload(file: UploadFile = File(...), printer_id: str = Query(""), folder: str = Query("")) -> dict[str, Any]:
        fd, tmp = tempfile.mkstemp(dir=data)
        with os.fdopen(fd, "wb") as out:
            shutil.copyfileobj(file.file, out, 1 << 20)
        item = await add_to_library(tmp, file.filename or "file", printer_id)
        if folder.strip():
            db.update_library_item(item["id"], folder=" ".join(folder.split())[:60])
            item["folder"] = " ".join(folder.split())[:60]
        return item

    @app.get("/api/library/{lid}")
    async def library_item(lid: str) -> dict[str, Any]:
        it = db.get_library_item(lid)
        if not it:
            raise HTTPException(404, "Файл не найден")
        it.pop("stored_path", None)
        it["summary"] = summarize_analysis(it["analysis"])
        return it

    @app.delete("/api/library/{lid}")
    async def library_delete(lid: str) -> dict[str, Any]:
        for v in db.library_versions(lid):          # вместе с моделью уходят её копии и нарезки
            remove_item(v["id"])
        remove_item(lid)
        await mgr.broadcast({"type": "library_changed"})
        return {"ok": True}

    def remove_item(lid: str) -> None:
        it = db.delete_library_item(lid)
        folder = Path(it["stored_path"]).parent if it else None
        if folder and folder.parent == mgr.library_dir and folder.name == lid:      # только своя папка этого файла
            shutil.rmtree(folder, ignore_errors=True)

    @app.put("/api/library/{lid}")
    async def library_update(lid: str, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
        """Переименовать файл или переложить в папку (вместе с его нарезками)."""
        it = db.get_library_item(lid)
        if not it:
            raise HTTPException(404, "Файл не найден")
        if "name" in body:
            low = it["filename"].lower()
            ext = next((e for e in (".gcode.3mf",) if low.endswith(e)), Path(low).suffix)
            stem = str(body["name"] or "").strip()
            if stem.lower().endswith(ext):
                stem = stem[:-len(ext)] if ext else stem
            stem = safe_filename(stem) if stem.strip(" .") else ""
            if not stem:
                raise HTTPException(400, "Введите название")
            old = Path(it["stored_path"])
            new = old.with_name(stem + ext)
            if new != old:
                if new.exists():
                    raise HTTPException(400, "Файл с таким названием уже лежит рядом")
                os.replace(old, new)
                db.update_library_item(lid, filename=new.name, stored_path=str(new))
        if "folder" in body:
            folder = " ".join(str(body["folder"] or "").split())[:60]
            for x in [lid] + [v["id"] for v in db.library_versions(lid)]:
                db.update_library_item(x, folder=folder)
        await mgr.broadcast({"type": "library_changed"})
        return await library_item(lid)

    @app.get("/api/library/{lid}/targets")
    async def library_targets(lid: str) -> dict[str, Any]:
        """Для каждого принтера: можно ли напечатать этот файл и что для этого нужно.
        ready — есть готовый файл; slice — нарежем сами; other — файл под другой принтер, исходной модели нет; no — нельзя."""
        it = db.get_library_item(lid)
        if not it:
            raise HTTPException(404, "Файл не найден")
        src = await asyncio.to_thread(mgr.source_of, it)
        versions = [v for v in db.library_versions(origin(it)) if v["role"] == "sliced"]
        size = (((src or {}).get("analysis") or {}).get("mesh") or {}).get("size_mm") or []
        family = [origin(it), it["id"]] + [v["id"] for v in db.library_versions(origin(it))]
        out = []
        for cfg in db.list_printers():
            drv = mgr.drivers.get(cfg.id)
            if not drv:
                continue
            last = db.last_verdict(family, [cfg.id])
            text, fix, tip = REASONS.get(last["reason"] if last and last["result"] == "bad" else "", ("", "", ""))
            mode, why = "no", ""
            ready = mgr.ready_for(drv, it)
            caps = drv.capabilities()
            made = next((v for v in versions if cfg.model and same_model(v["for_model"], cfg.model)), None)
            if not caps.upload:
                why = "этот принтер не принимает файлы по сети"
            elif ready:
                mode = "ready"
            elif ready is None:
                mode, why = "ready", "файл не говорит, под какой принтер нарезан: проверьте сами"
            elif src is not None:
                why = await cannot_slice(cfg)
                bv = [v for v in cfg.build_volume if v]
                if not why and len(size) == 3 and len(bv) == 3 and any(a > b for a, b in zip(sorted(size), sorted(bv))):
                    why = "модель больше области печати"
                mode = "no" if why else "slice"
            elif it["kind"] != "mesh" and it["filename"].lower().endswith(tuple(drv.accepted_extensions()) + ((".3mf",) if ".gcode" in drv.accepted_extensions() else ())):
                mode, why = "other", f"нарезан под {file_model(it)}, исходной модели в каталоге нет"
            else:
                why = "принимает другие файлы: " + ", ".join(drv.accepted_extensions()[:3])
            out.append({"printer_id": cfg.id, "mode": mode, "why": why, "can_start": caps.start, "made": bool(mode == "slice" and made),
                        "last_bad": {"text": text, "fix": fix if src is not None else "", "tip": tip} if text and text != "другое" else None})
        return {"targets": out, "source_id": src["id"] if src else ""}

    profile_cache: dict[tuple[str, ...], tuple[float, str]] = {}

    async def cannot_slice(cfg: PrinterConfig) -> str:
        """Почему не можем нарезать под этот принтер сами ('' — можем). Профили слайсера читаются долго — помним 10 минут."""
        s = db.get_settings()
        if cfg.technology == "resin":
            ok = slicermod.find_uvtools(s.get("uvtools_path", "")) and slicermod.find_prusaslicer(s.get("prusaslicer_path", ""))
            return "" if ok else "для смолы нужны PrusaSlicer и UVtools"
        if not slicermod.find_slicers(s.get("slicer_path", "")):
            return "установите OrcaSlicer или Bambu Studio — программа будет нарезать сама"
        if not cfg.model:
            return "укажите модель в настройках принтера"
        k = (s.get("slicer_path", ""), s.get("slicer_profiles_dir", ""), cfg.model)
        if k not in profile_cache or time.monotonic() - profile_cache[k][0] > 600:
            prof = await asyncio.to_thread(slicermod.slicer_for, k[0], k[1], cfg.model)
            profile_cache[k] = (time.monotonic(), "" if not prof.get("error") else
                                f"в слайсере нет профиля «{cfg.model}»: проверьте модель в настройках принтера или установите OrcaSlicer")
        return profile_cache[k][1]

    def copy_gap(brim: float) -> float:
        return max(6.0, 2 * brim + 2)

    capacity_cache: dict[str, int] = {}

    async def capacity(src: Optional[dict[str, Any]], cfg: PrinterConfig, o: dict[str, Any]) -> int:
        """Сколько штук войдёт на стол этого принтера — в том положении, в каком деталь будет печататься."""
        if src is None or not all(cfg.build_volume):
            return 1
        k = f"{slice_key(src, {**o, 'copies': None})}:{cfg.model}:{cfg.build_volume}"
        if k not in capacity_cache:
            _, m = await asyncio.to_thread(load_item_mesh, src["id"], True)
            popts = meshmod.PrepareOptions(**{a: v for a, v in o.items() if a in meshmod.PrepareOptions.__dataclass_fields__})
            m2, _, _ = await asyncio.to_thread(meshmod.auto_prepare, m, cfg.build_volume, popts)
            check = await print_check(m2, cfg.technology, str(o.get("material") or "PLA"))
            brim = 8.0 if "brim" in (o.get("fix") or []) else check.brim_mm if o.get("tune", True) else 0.0
            corner = [(0.0, 0.0, 18.0, 28.0)] if re.search(r"\b(X1|P1)", cfg.model or "") else None
            gap = 4.0 if cfg.technology == "resin" else copy_gap(brim)
            capacity_cache[k] = max(1, len(meshmod.copy_spots([float(v) for v in m2.extents[:2]], cfg.build_volume, gap, blocked=corner)[0]))
            for old in list(capacity_cache)[:-100]:
                capacity_cache.pop(old, None)
        return capacity_cache[k]

    @app.post("/api/library/{lid}/batch")
    async def library_batch(lid: str, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
        """Напечатать qty штук на выбранных принтерах: раскладка по столам. Первый стол — сейчас (action=start) или в
        очередь, следующие — в очередь с автозапуском после «Стол очищен». action=plan — только посчитать."""
        it = db.get_library_item(lid)
        if not it:
            raise HTTPException(404, "Файл не найден")
        action = body.get("action") or "plan"
        qty = max(1, min(1000, int(body.get("qty") or 1)))
        jobs_ = [j for j in body.get("printers") or [] if j.get("printer_id") in mgr.drivers]
        if not jobs_:
            raise HTTPException(400, "Выберите принтер")
        src = await asyncio.to_thread(mgr.source_of, it)
        cap = []
        for j in jobs_:
            prep = (j.get("options") or {}).get("prep") or {}
            fixed = {**prep, **MOLD_AS_IS} if src and is_mold_file(src) else prep
            try:
                cap.append(await capacity(src, mgr.drivers[j["printer_id"]].cfg, fixed) if qty > 1 else 1)
            except Exception as e:  # noqa: BLE001
                raise err(e) from e
        plan: list[dict[str, Any]] = []
        left, round_ = qty, 0
        while left > 0:
            for i, j in enumerate(jobs_):
                n = min(cap[i], -(-left // (len(jobs_) - i)))      # поровну на оставшиеся принтеры, но не больше стола
                if n > 0:
                    plan.append({"printer_id": j["printer_id"], "name": mgr.drivers[j["printer_id"]].cfg.name, "copies": n,
                                 "now": round_ == 0 and action != "queue", "i": i})
                    left -= n
            round_ += 1
        if action != "plan":
            for p in plan:
                j = jobs_[p["i"]]
                o = dict(j.get("options") or {})
                o["prep"] = {**(o.get("prep") or {}), "copies": p["copies"]}
                try:
                    if p["now"]:
                        await mgr.send_file(p["printer_id"], lid, action == "start", int(body.get("plate") or 1), o, body.get("material_id"))
                    else:
                        db.add_queue(lid, p["printer_id"], int(body.get("plate") or 1), {**o, "material_id": body.get("material_id")},
                                     action == "start" or len(plan) > len(jobs_))
                except Exception as e:  # noqa: BLE001
                    p["error"] = str(err(e).detail)
            await mgr.broadcast({"type": "queue_changed"})
        return {"qty": qty, "capacity": {j["printer_id"]: c for j, c in zip(jobs_, cap)}, "plan": plan}

    MOLD_AS_IS = {"orient": "none", "merge_bodies": False, "fit_rotate": False, "scale_to_fit": False}

    def is_mold_file(it: dict[str, Any]) -> bool:
        return it["filename"].lower().endswith(("_opalubka.3mf", "_forma.3mf"))

    @app.get("/api/reasons")
    async def reasons() -> list[dict[str, str]]:
        return [{"id": k, "text": v[0], "tip": v[2]} for k, v in REASONS.items()]

    @app.post("/api/jobs/{job_id}/result")
    async def job_result(job_id: int, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
        """Как напечаталось: good / bad (и почему) / пусто — убрать оценку."""
        res, why = str(body.get("result") or ""), str(body.get("reason") or "")
        if res not in ("", "good", "bad") or (why and why not in REASONS):
            raise HTTPException(400, "Неизвестная оценка")
        if not db.rate_job(job_id, res, why if res == "bad" else ""):
            raise HTTPException(404, "Печать не найдена или ещё идёт")
        await mgr.broadcast({"type": "jobs_changed"})
        await mgr.broadcast({"type": "printers_changed"})
        return {"ok": True}

    slicing = asyncio.Lock()          # слайсер занимает весь процессор: режем по одному

    async def slice_for(item: dict[str, Any], drv: Any, o: dict[str, Any]) -> dict[str, Any]:
        """Файл каталога, готовый для этого принтера: прежняя нарезка с теми же настройками или новая."""
        src = await asyncio.to_thread(mgr.source_of, item)
        if not src:
            raise DriverError("В каталоге нет исходной модели — нарезать под этот принтер не из чего")
        cfg = drv.cfg
        o = dict(o)
        force = o.pop("force", False)
        if is_mold_file(src):                    # детали формы уже разложены как надо
            o.update(MOLD_AS_IS)
        async with slicing:
            key = slice_key(src, o)
            for v in db.library_versions(origin(src)):
                if v["role"] == "sliced" and v["slice_key"] == key and cfg.model and same_model(v["for_model"], cfg.model):
                    return db.get_library_item(v["id"]) or {}
            res = await prepare_model(src["id"], cfg, {**o, "slice": True})
        bad = [f["text"] for f in (res.get("check") or {}).get("findings") or [] if f["severity"] == "error"]
        if not res.get("sliced_item_id"):
            fail = next((s["detail"] for s in reversed(res["steps"]) if not s["ok"]), "") or "; ".join(bad)
            raise DriverError(f"Не получилось подготовить модель: {fail or 'откройте «Подготовка» и посмотрите, что не так'}")
        if bad and not force:
            raise DriverError(f"Печать не начата. {bad[0]}. Нарезка сохранена, посмотрите модель в «Подготовке»")
        return db.get_library_item(res["sliced_item_id"]) or {}
    mgr.slice_for = slice_for

    @app.get("/api/library/{lid}/download")
    async def library_download(lid: str) -> FileResponse:
        it = db.get_library_item(lid)
        if not it:
            raise HTTPException(404, "Файл не найден")
        return FileResponse(it["stored_path"], filename=it["filename"])

    @app.get("/api/library/{lid}/thumbnail")
    async def library_thumb(lid: str) -> Response:
        it = db.get_library_item(lid, with_thumb=True)
        if not it or not it.get("thumbnail"):
            raise HTTPException(404, "Нет миниатюры")
        raw = base64.b64decode(it["thumbnail"])
        mime = "image/jpeg" if raw[:2] == b"\xff\xd8" else "image/png"
        return Response(raw, media_type=mime, headers={"Cache-Control": "max-age=3600"})

    @app.post("/api/library/{lid}/thumbnail")
    async def library_set_thumb(lid: str, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
        it = db.get_library_item(lid)
        if not it:
            raise HTTPException(404, "Файл не найден")
        data_url = str(body.get("data_url", ""))
        b64 = data_url.split(",", 1)[1] if "," in data_url else data_url
        if len(b64) > 3_000_000:
            raise HTTPException(400, "Слишком большая миниатюра")
        db.update_library_analysis(lid, it["analysis"], b64)
        return {"ok": True}

    @app.post("/api/library/{lid}/reanalyze")
    async def library_reanalyze(lid: str, printer_id: str = Query("")) -> dict[str, Any]:
        it = db.get_library_item(lid)
        if not it:
            raise HTTPException(404, "Файл не найден")
        cfg = db.get_printer(printer_id) if printer_id else None
        analysis, thumb = await asyncio.to_thread(analyze_path, it["stored_path"], it["filename"],
                                                  cfg.build_volume if cfg else None,
                                                  cfg.technology if cfg else "fdm")
        db.update_library_analysis(lid, analysis, thumb or None)
        return await library_item(lid)

    @app.post("/api/library/{lid}/send")
    async def library_send(lid: str, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
        try:
            tid = await mgr.send_file(body["printer_id"], lid, bool(body.get("start", True)),
                                      int(body.get("plate") or 1), body.get("options") or {},
                                      body.get("material_id"))
            return {"transfer_id": tid}
        except Exception as e:  # noqa: BLE001
            raise err(e) from e

    @app.get("/api/transfers")
    async def transfers() -> list[dict[str, Any]]:
        return sorted(mgr.transfers.values(), key=lambda t: t["id"])[-50:]

    # ------------------------------------------------------------------ подготовка модели
    def load_item_mesh(lid: str, inside_3mf: bool = False) -> tuple[dict[str, Any], Any]:
        it = db.get_library_item(lid)
        if not it:
            raise HTTPException(404, "Файл не найден")
        if it["kind"] != "mesh" and not (inside_3mf and it["kind"] == "3mf"):
            raise HTTPException(400, "Это не 3D-модель")
        m = meshmod.load_mesh(it["stored_path"], file_type=Path(it["filename"]).suffix.lstrip(".").lower())
        return it, m

    def build_volume_for(printer_id: str) -> Optional[list[float]]:
        cfg = db.get_printer(printer_id) if printer_id else None
        return cfg.build_volume if cfg and any(cfg.build_volume) else None

    @app.get("/api/library/{lid}/mesh.stl")
    async def mesh_stl(lid: str) -> Response:
        it, m = await asyncio.to_thread(load_item_mesh, lid)
        data_ = await asyncio.to_thread(meshmod.export_mesh, m, "stl")
        return Response(data_, media_type="model/stl")

    @app.post("/api/library/{lid}/mesh/analyze")
    async def mesh_analyze(lid: str, body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
        it, m = await asyncio.to_thread(load_item_mesh, lid)
        bv = body.get("build_volume") or build_volume_for(body.get("printer_id", ""))
        rep = await asyncio.to_thread(meshmod.analyze_mesh, m, bv, float(body.get("overhang_angle", 45)))
        return rep.to_dict()

    # проверка перед печатью: послойно, доли секунды; повторный вопрос о той же модели — из памяти
    check_cache: dict[str, Any] = {}

    async def print_check(m: Any, tech: str, material: str, key: str = "") -> Any:
        from .analysis import printcheck
        if key and key in check_cache:
            return check_cache[key]
        try:
            r = await asyncio.to_thread(printcheck.check_print, m, technology=tech, material=material)
        except Exception:  # noqa: BLE001 — проверка помогает, но не должна мешать печатать
            log.exception("проверка модели")
            return printcheck.PrintCheck(checked=False, verdict="attention", advice=["Проверить модель послойно не получилось"])
        if key:
            check_cache[key] = r
            for k in list(check_cache)[:-30]:
                check_cache.pop(k, None)
        return r

    @app.post("/api/library/{lid}/mesh/check")
    async def mesh_check(lid: str, body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
        """Что пойдёт не так при печати: места в воздухе, провисания, мосты, тонкие стенки, устойчивость."""
        it, m = await asyncio.to_thread(load_item_mesh, lid)
        cfg = db.get_printer(body.get("printer_id", "")) if body.get("printer_id") else None
        tech, mat = cfg.technology if cfg else "fdm", str(body.get("material") or "PLA")
        return (await print_check(m, tech, mat, f"{lid}:{it.get('size')}:{it.get('uploaded_at')}:{tech}:{mat}")).to_dict()

    @app.get("/api/library/{lid}/mesh/orientations")
    async def mesh_orientations(lid: str, goal: str = "balanced") -> list[dict[str, Any]]:
        it, m = await asyncio.to_thread(load_item_mesh, lid)
        opts = await asyncio.to_thread(meshmod.suggest_orientations, m, goal)
        return [o.__dict__ for o in opts]

    def origin(it: dict[str, Any]) -> str:
        """Исходная модель каталога: копия копии всё равно относится к ней."""
        src = it.get("source_id") or ""
        return src if src and db.get_library_item(src) else it["id"]

    def save_mesh_version(it: dict[str, Any], m: Any, suffix: str, replace: bool,
                          bv: Optional[list[float]]) -> dict[str, Any]:
        stem = Path(it["filename"]).stem
        fmt = "3mf" if it["filename"].lower().endswith(".3mf") else "stl"
        data_ = meshmod.export_mesh(m, fmt)
        if replace:
            Path(it["stored_path"]).write_bytes(data_)
            new = dict(it)
            new["size"] = len(data_)
        else:
            fd, tmp = tempfile.mkstemp(dir=data)
            with os.fdopen(fd, "wb") as f:
                f.write(data_)
            new = store_upload(tmp, f"{stem}{suffix}.{fmt}", mgr.library_dir)
            new["kind"] = "mesh"
            new.update(folder=it.get("folder") or "", source_id=origin(it) if suffix == "_ready" else "",
                       role="prepared" if suffix == "_ready" else "")
        analysis, _ = analyze_path(new["stored_path"], new["filename"], bv)
        new["analysis"] = analysis
        new["kind"] = "mesh"
        new["thumbnail"] = ""
        db.add_library_item(new)
        return new

    @app.post("/api/library/{lid}/mesh/repair")
    async def mesh_repair(lid: str, body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
        it, m = await asyncio.to_thread(load_item_mesh, lid)
        bv = build_volume_for(body.get("printer_id", ""))
        fixed, res = await asyncio.to_thread(meshmod.repair_mesh, m, aggressive=bool(body.get("aggressive")),
                                             remove_debris=bool(body.get("remove_debris", True)),
                                             merge_bodies=bool(body.get("merge_bodies")), build_volume=bv)
        new = await asyncio.to_thread(save_mesh_version, it, fixed, "_fixed", bool(body.get("replace")), bv)
        await mgr.broadcast({"type": "library_changed"})
        return {"steps": res.steps, "before": res.before.to_dict() if res.before else None,
                "after": res.after.to_dict() if res.after else None, "item_id": new["id"]}

    @app.post("/api/library/{lid}/mesh/transform")
    async def mesh_transform(lid: str, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
        it, m = await asyncio.to_thread(load_item_mesh, lid)
        printer_id = body.get("printer_id", "")
        cfg = db.get_printer(printer_id) if printer_id else None
        import numpy as np

        def apply_ops() -> Any:
            for op in body.get("ops", []):
                kind = op.get("op")
                if kind == "scale":
                    meshmod.scale_mesh(m, op.get("value", 1.0))
                elif kind == "scale_to":
                    meshmod.scale_to_size(m, int(op.get("axis", 2)), float(op["size"]))
                elif kind == "rotate":
                    meshmod.rotate_mesh(m, float(op.get("x", 0)), float(op.get("y", 0)), float(op.get("z", 0)))
                elif kind == "lay_flat":
                    meshmod.lay_flat(m, op.get("goal", "balanced"))
                elif kind == "orientation":
                    m.apply_transform(np.array(op["matrix"], dtype=float))
                elif kind == "mirror":
                    meshmod.mirror_mesh(m, int(op.get("axis", 0)))
                elif kind == "center":
                    pass
                else:
                    raise ValueError(f"Неизвестная операция {kind}")
            meshmod.place_on_bed(m, cfg.build_volume[:2] if cfg and any(cfg.build_volume) else None)
            return m

        try:
            await asyncio.to_thread(apply_ops)
        except Exception as e:  # noqa: BLE001
            raise err(e) from e
        new = await asyncio.to_thread(save_mesh_version, it, m, "_edit", bool(body.get("replace")),
                                      cfg.build_volume if cfg else None)
        await mgr.broadcast({"type": "library_changed"})
        return {"item_id": new["id"], "mesh": new["analysis"].get("mesh")}

    # ------------------------------------------------------------------ слайсер
    @app.get("/api/slicer/profiles")
    async def slicer_profiles(vendor: str = "") -> dict[str, Any]:
        s = db.get_settings()
        return await asyncio.to_thread(slicermod.list_profiles, s.get("slicer_path", ""),
                                       s.get("slicer_profiles_dir", ""), vendor)

    @app.post("/api/library/{lid}/slice")
    async def slice_item(lid: str, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
        it = db.get_library_item(lid)
        if not it:
            raise HTTPException(404, "Файл не найден")
        s = db.get_settings()
        try:
            out_path, log_text = await slicermod.slice_with_orca(
                s.get("slicer_path", ""), it["stored_path"], machine=body.get("machine", ""),
                process=body.get("process", ""), filaments=body.get("filaments") or [],
                work_dir=str(data / "slicing"), arrange=bool(body.get("arrange", True)),
                orient=bool(body.get("orient", False)), profiles_dir=s.get("slicer_profiles_dir", ""),
                bed_type=body.get("bed_type", ""), plate=int(body.get("plate") or 0),
                process_overrides=slicermod.support_overrides(
                    body.get("supports") or "on", 0.0, body.get("support_type") or "tree",
                    bool(body.get("support_plate_only")))[0] if body.get("supports") else None)
        except Exception as e:  # noqa: BLE001
            raise err(e) from e
        stem = Path(it["filename"]).stem
        new = store_upload(out_path, f"{stem}.gcode.3mf", mgr.library_dir)
        analysis, thumb = await asyncio.to_thread(analyze_path, new["stored_path"], new["filename"])
        new.update(kind=analysis["kind"], technology="fdm", analysis=analysis, thumbnail=thumb)
        db.add_library_item(new)
        await mgr.broadcast({"type": "library_changed"})
        return {"item_id": new["id"], "summary": summarize_analysis(analysis), "log": log_text[-4000:]}

    @app.get("/api/mold/materials")
    async def mold_materials() -> list[dict[str, Any]]:
        return [{"id": k, "name": v[0], "density": v[1]} for k, v in moldmod.CAST_MATERIALS.items()]

    @app.post("/api/library/{lid}/mold")
    async def make_mold(lid: str, body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
        """Опалубка под силикон или разъёмная форма по 3D-модели — новым файлом в библиотеке."""
        it, m = await asyncio.to_thread(load_item_mesh, lid)
        kind = body.get("kind") or "silicone_box"
        repaired: list[str] = []
        if not m.is_watertight:                       # дырявую модель сначала чиним сами
            m, rr = await asyncio.to_thread(meshmod.repair_mesh, m)
            if not m.is_watertight:
                m, rr = await asyncio.to_thread(meshmod.repair_mesh, m, aggressive=True)
            repaired = list(rr.steps)
        try:
            res = await asyncio.to_thread(moldmod.make_mold, m, kind, body.get("options") or {})
            data_ = await asyncio.to_thread(moldmod.to_3mf, res.parts, Path(it["filename"]).stem)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        except Exception as e:  # noqa: BLE001
            raise err(e) from e
        suffix = "_opalubka" if kind == "silicone_box" else "_forma"
        fd, tmp = tempfile.mkstemp(dir=data)
        with os.fdopen(fd, "wb") as f:
            f.write(data_)
        new = store_upload(tmp, f"{Path(it['filename']).stem}{suffix}.3mf", mgr.library_dir)
        analysis, thumb = await asyncio.to_thread(analyze_path, new["stored_path"], new["filename"])
        new.update(kind=analysis.get("kind", "mesh"), technology="fdm", analysis=analysis, thumbnail=thumb)
        db.add_library_item(new)
        await mgr.broadcast({"type": "library_changed"})
        out = {"item_id": new["id"], "filename": new["filename"], **res.to_dict()}
        if repaired:
            out["warnings"] = [f"Модель сначала исправлена: {'; '.join(repaired)[:300]}"] + out["warnings"]
        return out

    # предпросмотр формы: собирается за секунду-две, показывается в 3D, в каталог — только по кнопке
    mold_previews: dict[str, dict[str, Any]] = {}
    repaired_cache: dict[str, tuple[float, Any, list[str]]] = {}   # модель после ремонта: не чинить при каждой пересборке

    def _watertight(m: Any, key: str = "") -> tuple[Any, list[str]]:
        if m.is_watertight:
            return m, []
        if key in repaired_cache:
            return repaired_cache[key][1].copy(), repaired_cache[key][2]
        m, rr = meshmod.repair_mesh(m)
        if not m.is_watertight:
            m, rr = meshmod.repair_mesh(m, aggressive=True)
        if key:
            repaired_cache[key] = (time.time(), m.copy(), list(rr.steps))
            for k in sorted(repaired_cache, key=lambda k: repaired_cache[k][0])[:-4]:
                repaired_cache.pop(k, None)
        return m, list(rr.steps)

    def _preview(pid: str) -> dict[str, Any]:
        pv = mold_previews.get(pid)
        if not pv:
            raise HTTPException(404, "Предпросмотр устарел — соберите форму заново")
        return pv

    async def cast_advice(m: Any, kind: str, options: dict[str, Any], res: Any, key: str) -> list[dict[str, Any]]:
        """Советы перед заливкой: где отливка сломается, где порвётся силикон, выдержит ли стенка."""
        from .analysis import printcheck
        gap, wall = options.get("gap"), options.get("wall")
        inner = (res.info or {}).get("inner_mm")
        k = f"cast:{key}:{kind}:{options.get('rotate')}:{options.get('material')}:{gap}:{wall}:{inner}:{options.get('shape')}"
        if k not in check_cache:
            try:
                rm = moldmod.rotated(m, options.get("rotate") or [0, 0, 0])
                check_cache[k] = [asdict(f) for f in await asyncio.to_thread(
                    printcheck.check_cast, rm, kind, str((options.get("material") if kind != "silicone_box" else "") or "plaster"),
                    float(gap) if gap else None, inner, float(wall) if wall else None, str(options.get("shape") or "contour"))]
            except Exception:  # noqa: BLE001
                log.exception("советы по отливке")
                return []
        return check_cache[k]

    @app.post("/api/library/{lid}/mold/preview")
    async def mold_preview(lid: str, body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
        it, m = await asyncio.to_thread(load_item_mesh, lid)
        kind = body.get("kind") or "two_part"
        options = body.get("options") or {}
        try:
            key = f"{lid}:{it.get('size')}:{it.get('uploaded_at')}"
            m, repaired = await asyncio.to_thread(_watertight, m, key)
            res = await asyncio.to_thread(moldmod.make_mold, m, kind, options)
            view_ = await asyncio.to_thread(moldmod.preview_view, res)
            advice = await cast_advice(m, kind, options, res, key)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        except Exception as e:  # noqa: BLE001
            raise err(e) from e
        pid = uuid.uuid4().hex[:12]
        mold_previews[pid] = {"it": it, "kind": kind, "res": res, "view": view_, "t": time.time()}
        for old_pid in sorted(mold_previews, key=lambda k: mold_previews[k]["t"])[:-4]:   # держим последние 4
            mold_previews.pop(old_pid, None)
        out = {"preview_id": pid, "advice": advice, **res.to_dict(),
               "view": [{"name": v["name"], "role": v["role"], "pull": v["pull"], "url": f"api/mold/preview/{pid}/{n}.stl"}
                        for n, v in enumerate(view_)],
               "cast_color": moldmod.CAST_COLORS.get(options.get("material") or "", "#efe4c8")}
        if repaired:
            out["warnings"] = [f"Модель сначала исправлена: {'; '.join(repaired)[:300]}"] + out["warnings"]
        return out

    @app.get("/api/mold/preview/{pid}/{n}.stl")
    async def mold_preview_part(pid: str, n: int) -> Response:
        pv = _preview(pid)
        if not 0 <= n < len(pv["view"]):
            raise HTTPException(404, "Нет такой детали")
        data_ = await asyncio.to_thread(pv["view"][n]["mesh"].export, file_type="stl")
        return Response(data_, media_type="model/stl", headers={"Cache-Control": "no-store"})

    @app.get("/api/mold/preview/{pid}/parts.zip")
    async def mold_preview_zip(pid: str) -> Response:
        pv = _preview(pid)
        stem = Path(pv["it"]["filename"]).stem
        data_ = await asyncio.to_thread(moldmod.parts_zip, pv["res"], stem)
        suffix = "_opalubka" if pv["kind"] == "silicone_box" else "_forma"
        return Response(data_, media_type="application/zip",
                        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(stem + suffix)}_stl.zip"})

    @app.post("/api/mold/preview/{pid}/save")
    async def mold_preview_save(pid: str) -> dict[str, Any]:
        pv = _preview(pid)
        if pv.get("item_id") and db.get_library_item(pv["item_id"]):
            return {"item_id": pv["item_id"], "filename": pv["filename"]}
        it, res = pv["it"], pv["res"]
        parts = [p.copy() for p in res.parts]            # раскладка не трогает просмотр
        data_ = await asyncio.to_thread(moldmod.to_3mf, parts, Path(it["filename"]).stem)
        suffix = "_opalubka" if pv["kind"] == "silicone_box" else "_forma"
        fd, tmp = tempfile.mkstemp(dir=data)
        with os.fdopen(fd, "wb") as f:
            f.write(data_)
        new = store_upload(tmp, f"{Path(it['filename']).stem}{suffix}.3mf", mgr.library_dir)
        analysis, thumb = await asyncio.to_thread(analyze_path, new["stored_path"], new["filename"])
        new.update(kind=analysis.get("kind", "mesh"), technology="fdm", analysis=analysis, thumbnail=thumb)
        db.add_library_item(new)
        await mgr.broadcast({"type": "library_changed"})
        pv.update(item_id=new["id"], filename=new["filename"])
        return {"item_id": new["id"], "filename": new["filename"]}

    @app.post("/api/library/{lid}/prepare")
    async def prepare_item(lid: str, body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
        cfg = db.get_printer(body.get("printer_id", "")) if body.get("printer_id") else None
        return await prepare_model(lid, cfg, body.get("options") or {})

    def slice_key(it: dict[str, Any], o: dict[str, Any]) -> str:
        """Отпечаток «эта модель с этими настройками»: совпал — режем один раз, дальше берём готовое."""
        import hashlib
        used = {k: v for k, v in sorted(o.items()) if k not in ("slice", "force") and v not in (None, "", [])
                and (k, v) not in (("copies", 1), ("quality", "standard"))}
        used.setdefault("material", "PLA")
        return hashlib.sha1(json.dumps([it["id"], it.get("size"), it.get("uploaded_at"), used], ensure_ascii=False,
                                       default=str).encode()).hexdigest()[:16]

    async def prepare_model(lid: str, cfg: Optional[PrinterConfig], o: dict[str, Any]) -> dict[str, Any]:
        """Одна кнопка: ремонт → ориентация → размещение → нарезка под выбранный принтер."""
        key, o = o, dict(o)
        fixes = set(o.get("fix") or [])                # «в прошлый раз не получилось»: см. manager.REASONS
        copies = max(1, int(o.get("copies") or 1))
        quality = "strong" if "strong" in fixes else str(o.get("quality") or "standard")
        if "supports" in fixes:
            o.update(supports="on", support_angle=o.get("support_angle") or 40)
        it, m = await asyncio.to_thread(load_item_mesh, lid, True)
        bv = cfg.build_volume if cfg and any(cfg.build_volume) else None
        popts = meshmod.PrepareOptions(**{k: v for k, v in o.items() if k in meshmod.PrepareOptions.__dataclass_fields__})
        try:
            m2, steps, rep = await asyncio.to_thread(meshmod.auto_prepare, m, bv, popts)
        except Exception as e:  # noqa: BLE001
            raise err(e) from e
        old = [v for v in db.library_versions(origin(it)) if v["role"] == "prepared"]
        new = await asyncio.to_thread(save_mesh_version, it, m2, "_ready", False, bv)
        for v in old:                    # прежняя исправленная копия этой модели заменена новой
            if v["id"] != it["id"]:
                remove_item(v["id"])
        tech = cfg.technology if cfg else "fdm"
        check = await print_check(m2, tech, str(o.get("material") or "PLA"))
        if tech == "resin":
            dens = {"light": "лёгкие", "medium": "средние", "heavy": "тяжёлые"}.get(o.get("resin_supports") or "medium", "средние")
            steps.append({"step": "Поддержки", "ok": True, "detail": f"для смолы нужны всегда — плотность: {dens}"})
            sup_ov = {}
        else:
            sup_ov, sup_text = slicermod.support_overrides(
                o.get("supports") or "auto", rep.overhang_area_cm2, o.get("support_type") or "auto",
                bool(o.get("support_plate_only")), o.get("support_angle"), check)
            steps.append({"step": "Поддержки", "ok": True, "detail": sup_text})
            if o.get("tune", True):
                extra, notes = slicermod.check_overrides(check)
                sup_ov.update(extra)
                if "brim" in fixes and not extra.get("brim_width"):
                    sup_ov.update(brim_type="outer_only", brim_width="8")
                    notes.append("кайма 8 мм: в прошлый раз деталь отлипла")
                if notes:
                    steps.append({"step": "Настройки печати", "ok": True, "detail": ", ".join(notes)})
            if o.get("infill"):
                sup_ov["sparse_infill_density"] = f"{min(100, max(0, int(o['infill'])))}%"
        result: dict[str, Any] = {"steps": steps, "mesh_item_id": new["id"], "report": rep.to_dict(),
                                  "printable": rep.printable, "sliced_item_id": None, "summary": None,
                                  "check": check.to_dict()}
        await mgr.broadcast({"type": "library_changed"})
        if not rep.printable or o.get("slice") is False:
            return result
        s = db.get_settings()
        model = (cfg.model if cfg else "") or ""
        to_cut = new["stored_path"]
        many: Optional[str] = None                     # временный файл с копиями на столе

        async def put_copies(gap: float, blocked: Any = None) -> str:
            nonlocal many
            if not bv:
                raise ValueError("укажите размер стола в настройках принтера, чтобы печатать несколько штук")
            full = await asyncio.to_thread(meshmod.make_copies, m2, copies, bv, gap, blocked)
            fd, many = tempfile.mkstemp(dir=data, suffix=".stl")
            with os.fdopen(fd, "wb") as f:
                f.write(await asyncio.to_thread(meshmod.export_mesh, full, "stl"))
            steps.append({"step": "Тираж", "ok": True, "detail": f"{copies} шт. на одном столе"})
            return many
        try:
            if tech == "resin":
                uv = slicermod.find_uvtools(s.get("uvtools_path", ""))
                ps = slicermod.find_prusaslicer(s.get("prusaslicer_path", ""))
                if not (uv and ps):
                    steps.append({"step": "Нарезка", "ok": False, "detail": "для смолы установите PrusaSlicer и UVtools "
                                  "(или нарежьте модель в Chitubox / Photon Workshop)"})
                    return result
                prof = await asyncio.to_thread(slicermod.auto_resin_profiles, uv, s.get("resin_profiles_dir", ""), model,
                                               o.get("resin_supports") or "medium")
                if o.get("resin_printer"):
                    prof = {"printer": {"path": o["resin_printer"], "name": Path(o["resin_printer"]).stem},
                            "print": {"path": o.get("resin_print") or (prof.get("print") or {}).get("path", ""), "name": ""}}
                if prof.get("error"):
                    steps.append({"step": "Нарезка", "ok": False, "detail": prof["error"]})
                    return result
                if copies > 1:
                    to_cut = await put_copies(4.0)
                out, _log = await slicermod.slice_resin(ps, uv, to_cut, printer_ini=prof["printer"]["path"],
                                                        print_ini=prof["print"]["path"], work_dir=str(data / "slicing"),
                                                        exposure_s=o.get("exposure_s"), bottom_exposure_s=o.get("bottom_exposure_s"),
                                                        bottom_layers=o.get("bottom_layers"))
                fname = Path(out).name
            else:
                if not slicermod.find_slicers(s.get("slicer_path", "")):
                    steps.append({"step": "Нарезка", "ok": False, "detail": "слайсер не найден — установите OrcaSlicer "
                                  "(или нарежьте модель в своём слайсере и загрузите G-code / 3MF)"})
                    return result
                prof = await asyncio.to_thread(slicermod.slicer_for, s.get("slicer_path", ""),
                                               s.get("slicer_profiles_dir", ""), model, o.get("material") or "PLA", quality)
                machine = o.get("machine") or (prof.get("machine") or {}).get("path")
                process = o.get("process") or (prof.get("process") or {}).get("path")
                filament = o.get("filament") or (prof.get("filament") or {}).get("path")
                if not (machine and process):
                    steps.append({"step": "Нарезка", "ok": False, "detail": prof.get("error") or "профили не выбраны"})
                    return result
                tweak = dict(prof.get("overrides") or {})
                if quality == "strong" and sup_ov.get("wall_loops"):
                    sup_ov.pop("wall_loops")           # у «прочно» периметров и так больше
                if copies > 1:
                    prof_m = await asyncio.to_thread(slicermod.resolve_profile, machine,
                                                     slicermod.profiles_root(prof["slicer"], prof["profiles_dir"]))
                    brim = float(sup_ov.get("brim_width") or 0)
                    to_cut = await put_copies(copy_gap(brim), slicermod.exclude_areas(prof_m))
                out, _log = await slicermod.slice_with_orca(
                    prof["slicer"], to_cut, machine=machine, process=process,
                    filaments=[filament] if filament else [], work_dir=str(data / "slicing"), arrange=False,
                    orient=False, profiles_dir=prof["profiles_dir"],
                    bed_type=o.get("bed_type") if o.get("bed_type") is not None else prof.get("bed_type", ""),
                    process_overrides={**tweak, **sup_ov})
                label = (f" {slicermod.QUALITY_NAME[quality]}" if quality in slicermod.QUALITY_NAME else "") + (f" x{copies}" if copies > 1 else "")
                fname = f"{Path(it['filename']).stem}{label}.gcode.3mf"
                steps.append({"step": "Профили", "ok": True, "detail": " · ".join(
                    Path(p).stem for p in (machine, process, filament) if p)})
        except Exception as e:  # noqa: BLE001
            steps.append({"step": "Нарезка", "ok": False, "detail": str(e)[:1500]})
            return result
        finally:
            if many and os.path.exists(many):
                os.unlink(many)
        sliced = store_upload(out, fname, mgr.library_dir)
        analysis, thumb = await asyncio.to_thread(analyze_path, sliced["stored_path"], sliced["filename"])
        sliced.update(kind=analysis["kind"], technology=tech, analysis=analysis, thumbnail=thumb, role="sliced",
                      folder=it.get("folder") or "", source_id=origin(it), for_model=model, slice_key=slice_key(it, key))
        db.add_library_item(sliced)
        summ = summarize_analysis(analysis)
        steps.append({"step": "Нарезка", "ok": True, "detail": "файл для печати готов"})
        result.update(sliced_item_id=sliced["id"], summary=summ)
        await mgr.broadcast({"type": "library_changed"})
        return result

    @app.get("/api/slicer/resin-profiles")
    async def resin_profiles() -> dict[str, Any]:
        s = db.get_settings()
        return await asyncio.to_thread(slicermod.resin_profiles,
                                       slicermod.find_uvtools(s.get("uvtools_path", "")), s.get("resin_profiles_dir", ""))

    @app.post("/api/library/{lid}/slice-resin")
    async def slice_resin_item(lid: str, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
        it = db.get_library_item(lid)
        if not it:
            raise HTTPException(404, "Файл не найден")
        s = db.get_settings()
        try:
            out_path, log_text = await slicermod.slice_resin(
                s.get("prusaslicer_path", ""), s.get("uvtools_path", ""), it["stored_path"],
                printer_ini=body.get("printer", ""), print_ini=body.get("print", ""),
                work_dir=str(data / "slicing"), exposure_s=body.get("exposure_s"),
                bottom_exposure_s=body.get("bottom_exposure_s"), bottom_layers=body.get("bottom_layers"),
                target=body.get("target") or "auto")
        except Exception as e:  # noqa: BLE001
            raise err(e) from e
        new = store_upload(out_path, Path(out_path).name, mgr.library_dir)
        analysis, thumb = await asyncio.to_thread(analyze_path, new["stored_path"], new["filename"])
        new.update(kind=analysis["kind"], technology="resin", analysis=analysis, thumbnail=thumb)
        db.add_library_item(new)
        await mgr.broadcast({"type": "library_changed"})
        return {"item_id": new["id"], "summary": summarize_analysis(analysis), "log": log_text[-4000:]}

    # ------------------------------------------------------------------ расчёт стоимости
    @app.post("/api/estimate")
    async def estimate(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
        settings = db.get_settings()
        material = db.get_material(int(body["material_id"])) if body.get("material_id") else None
        cfg = db.get_printer(body.get("printer_id", "")) if body.get("printer_id") else None
        tech = body.get("technology") or (cfg.technology if cfg else (material or {}).get("technology") or "fdm")
        result: dict[str, Any] = {"technology": tech}
        time_s = body.get("time_s")
        mat_g = body.get("material_g")
        mat_ml = body.get("material_ml")
        if body.get("library_id"):
            it = db.get_library_item(body["library_id"])
            if not it:
                raise HTTPException(404, "Файл не найден")
            if it["kind"] == "mesh":
                m = await asyncio.to_thread(meshmod.load_mesh, it["stored_path"],
                                            Path(it["filename"]).suffix.lstrip(".").lower())
                if tech == "resin":
                    rp = meshmod.ResinEstimateParams(**{k: v for k, v in (body.get("resin") or {}).items()
                                                        if k in meshmod.ResinEstimateParams.__dataclass_fields__})
                    if material and material.get("density"):
                        rp.density = float(material["density"])
                    est = meshmod.estimate_resin_from_mesh(m, rp)
                    mat_ml, mat_g = est["resin_ml"], est["resin_g"]
                else:
                    fp = meshmod.FdmEstimateParams(**{k: v for k, v in (body.get("fdm") or {}).items()
                                                      if k in meshmod.FdmEstimateParams.__dataclass_fields__})
                    if material and material.get("density"):
                        fp.density = float(material["density"])
                    est = meshmod.estimate_fdm_from_mesh(m, fp)
                    mat_g = est["filament_g"]
                time_s = est["time_s"]
                result["estimate"] = est
            else:
                summ = summarize_analysis(it["analysis"], int(body.get("plate") or 1))
                time_s = time_s or summ.get("time_s")
                mat_g = mat_g if mat_g is not None else summ.get("material_g")
                mat_ml = mat_ml if mat_ml is not None else summ.get("material_ml")
                result["estimate"] = summ
        if time_s is None:
            raise HTTPException(400, "Нет данных о времени печати")
        result["cost"] = calc_cost(technology=tech, time_s=float(time_s), material_g=mat_g, material_ml=mat_ml,
                                   material=material, settings=settings, power_w=cfg.power_w if cfg else 0,
                                   quantity=int(body.get("quantity") or 1))
        result["time_s"] = time_s
        return result

    # ------------------------------------------------------------------ материалы
    @app.get("/api/materials")
    async def materials() -> list[dict[str, Any]]:
        return db.list_materials()

    @app.post("/api/materials")
    async def save_material(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
        if not body.get("name"):
            raise HTTPException(400, "Укажите название")
        old = db.get_material(int(body["id"])) if body.get("id") else None
        base = old or {"technology": "fdm", "type": "PLA", "color": "", "price": 0, "density": 1.24, "diameter": 1.75,
                       "remaining_g": 1000, "notes": ""}
        return db.save_material({**base, **{k: v for k, v in body.items() if v is not None}})

    @app.delete("/api/materials/{mid}")
    async def delete_material(mid: int) -> dict[str, Any]:
        db.delete_material(mid)
        return {"ok": True}

    # ------------------------------------------------------------------ история и статистика
    @app.get("/api/jobs")
    async def jobs(limit: int = 200, printer_id: str = "") -> list[dict[str, Any]]:
        return db.list_jobs(limit, printer_id or None)

    @app.get("/api/stats")
    async def stats() -> dict[str, Any]:
        return db.stats()

    # ------------------------------------------------------------------ очередь
    @app.get("/api/queue")
    async def queue() -> list[dict[str, Any]]:
        items = db.list_queue(include_done=False)
        lib = {i["id"]: i for i in db.list_library()}
        for q in items:
            li = lib.get(q["library_id"])
            q["filename"] = li["filename"] if li else "(файл удалён)"
            q["summary"] = summarize_analysis(li["analysis"], q["plate"] or 1) if li else {}
            q["suggest_printer_id"] = "" if q["printer_id"] or not li else mgr.suggest_printer(li)
        return items

    @app.post("/api/queue")
    async def queue_add(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
        if not db.get_library_item(body.get("library_id", "")):
            raise HTTPException(404, "Файл не найден")
        qid = db.add_queue(body["library_id"], body.get("printer_id") or None, int(body.get("plate") or 1),
                           body.get("options") or {}, bool(body.get("auto_start")))
        await mgr.broadcast({"type": "queue_changed"})
        if body.get("printer_id"):
            await mgr.check_queue(body["printer_id"])
        return {"id": qid}

    @app.put("/api/queue/{qid}")
    async def queue_update(qid: int, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
        allowed = {k: v for k, v in body.items() if k in ("printer_id", "plate", "options", "auto_start", "position", "status")}
        db.update_queue(qid, **allowed)
        await mgr.broadcast({"type": "queue_changed"})
        return {"ok": True}

    @app.delete("/api/queue/{qid}")
    async def queue_delete(qid: int) -> dict[str, Any]:
        db.delete_queue(qid)
        await mgr.broadcast({"type": "queue_changed"})
        return {"ok": True}

    @app.post("/api/queue/{qid}/start")
    async def queue_start(qid: int, body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
        try:
            tid = await mgr.start_queue_item(qid, body.get("printer_id"))
            return {"transfer_id": tid}
        except Exception as e:  # noqa: BLE001
            raise err(e) from e

    # ------------------------------------------------------------------ обновления
    @app.get("/api/update")
    async def update_state() -> dict[str, Any]:
        return dict(updater.state)

    @app.post("/api/update/check")
    async def update_check() -> dict[str, Any]:
        return dict(await updater.check())

    @app.post("/api/update/install")
    async def update_install() -> dict[str, Any]:
        if updater.state.get("status") not in ("available", "ready", "waiting", "error"):
            await updater.check()
        if updater.state.get("status") == "up_to_date":
            return dict(updater.state)
        if not updater.state.get("installed"):
            raise HTTPException(400, "Автоустановка работает в версии, установленной через установщик REVER 3D")
        try:
            await updater.download()
        except Exception as e:  # noqa: BLE001
            raise HTTPException(400, str(e)) from e
        asyncio.create_task(updater.install_when_safe())
        return dict(updater.state)

    # ------------------------------------------------------------------ перенос на другой компьютер
    def backup_allowed(request: Request) -> None:
        # в копии открытым текстом коды доступа принтеров, ключ CRM, токен Telegram и ПИН-код
        if not auth.is_trusted(request):
            raise HTTPException(403, "Перенос — только на компьютере, где стоит REVER 3D, или из REVER CRM")

    @app.get("/api/backup")
    async def backup_download(request: Request) -> StreamingResponse:
        """Копия всех данных: база (принтеры с кодами, настройки, история, изделия) и каталог файлов."""
        backup_allowed(request)
        name = f"REVER3D-perenos-{time.strftime('%Y-%m-%d')}.zip"
        return StreamingResponse(backupmod.iter_backup(data / "printhub.sqlite3", data), media_type="application/zip",
                                 headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}",
                                          "Cache-Control": "no-store"})

    @app.post("/api/backup/restore")
    async def backup_restore(request: Request, file: UploadFile = File(...)) -> dict[str, Any]:
        """Восстановить из копии: данные заменятся при перезапуске (текущие отложатся в before-restore-*)."""
        backup_allowed(request)
        fd, tmp = tempfile.mkstemp(dir=data, suffix=".zip")
        try:
            with os.fdopen(fd, "wb") as out:
                shutil.copyfileobj(file.file, out, 1 << 20)
            try:
                info = await asyncio.to_thread(backupmod.stage_restore, Path(tmp), data)
            except ValueError as e:
                raise HTTPException(400, str(e)) from e
        finally:
            try:
                os.unlink(tmp)
            except OSError:
                pass
        restart = app.state.request_shutdown is not None
        if restart:   # служба (macOS launchd, программа REVER CRM) поднимет программу снова уже с новыми данными
            asyncio.get_running_loop().call_later(1.5, app.state.request_shutdown)
        return {"ok": True, "restart": restart, "from": info.get("from") or "", "version": info.get("version") or "",
                "files": info.get("files", 0)}

    @app.get("/api/backup/info")
    async def backup_info() -> dict[str, Any]:
        return {"restored_on_start": restored, "pending": (data / backupmod.PENDING).is_dir()}

    # ------------------------------------------------------------------ настройки
    @app.get("/api/support/report")
    async def support_report() -> Response:
        """Архив для разбора проблем: журнал, версии, принтеры (без паролей), диагностика тех, что не на связи.
        Принтеры на связи не трогаем: у A1/P1 мало слотов подключения, лишнее может выбить Bambu Studio."""
        import io
        import platform
        import zipfile
        from datetime import datetime
        secret = ("token", "password", "secret", "api_key", "access_code", "crm_key")

        def mask(d: dict[str, Any]) -> dict[str, Any]:
            return {k: ("••••" if v and any(w in k.lower() for w in secret) else v) for k, v in d.items()}

        printers, offline = [], []
        for cfg in db.list_printers():
            entry: dict[str, Any] = {"config": mask(cfg.to_dict())}
            drv = mgr.drivers.get(cfg.id)
            if drv:
                entry.update(status=drv.status.to_dict() if hasattr(drv.status, "to_dict") else str(drv.status),
                             capabilities=drv.capabilities().to_dict(), last_error=drv.last_error)
                if drv.status.state.value == "offline":
                    offline.append(cfg)
            printers.append(entry)

        async def diag(cfg: PrinterConfig) -> dict[str, Any]:
            d = mgr.make_driver(cfg)
            d.on_update, d.on_config_changed = None, None
            try:
                steps = await asyncio.wait_for(d.diagnose(), 45)
            except Exception as e:  # noqa: BLE001
                steps = [{"step": "Диагностика", "ok": False, "detail": str(e) or type(e).__name__}]
            finally:
                await d.close()
            return {"printer": cfg.name, "host": cfg.host, "steps": steps}

        diags = await asyncio.gather(*(diag(c) for c in offline if c.enabled))
        info = {"version": __version__, "python": platform.python_version(), "os": platform.platform(),
                "created": datetime.now().isoformat(timespec="seconds"), "data_dir": str(data),
                "printers_total": len(printers), "printers_offline": [c.name for c in offline]}
        buf = io.BytesIO()
        dump = lambda o: json.dumps(o, ensure_ascii=False, indent=1, default=str)
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("info.json", dump(info))
            z.writestr("printers.json", dump(printers))
            z.writestr("diagnostics.json", dump(diags))
            z.writestr("settings.json", dump(mask(db.get_settings())))
            for f in sorted(data.glob("printhub.log*")):
                z.write(f, f"logs/{f.name}")
        name = f"printhub-otchet-{datetime.now():%Y%m%d-%H%M}.zip"
        return Response(buf.getvalue(), media_type="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})

    # ------------------------------------------------------------------ производство из гипса
    prod = prodmod.ProductionStore(db)

    def _mats() -> dict[int, dict[str, Any]]:
        return {int(m["id"]): m for m in db.list_materials()}

    def _labor() -> float:
        try:
            return float(db.get_settings().get("cast_labor_per_hour") or 0)
        except (TypeError, ValueError):
            return 0.0

    def _production() -> dict[str, Any]:
        molds, mats, lab = prod.molds(), _mats(), _labor()
        return {
            "molds": [{**m, **prodmod.mold_state(m), "cost": round(prodmod.mold_cost(m, mats), 2)} for m in molds],
            "products": [{**p, "calc": prodmod.product_cost(p, molds, mats, lab)} for p in prod.products()],
            "materials": [m for m in mats.values() if m.get("technology") == "casting"],
            "labor_per_hour": lab, "currency": db.get_settings().get("currency") or "₸",
        }

    @app.get("/api/production")
    async def production_all() -> dict[str, Any]:
        return _production()

    @app.post("/api/production/products")
    async def production_save_product(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
        try:
            p = prod.save_product(body)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        return {"product": p, **_production()}

    @app.delete("/api/production/products/{pid}")
    async def production_delete_product(pid: int) -> dict[str, Any]:
        prod.delete_product(pid)
        return _production()

    @app.post("/api/production/molds")
    async def production_save_mold(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
        try:
            m = prod.save_mold(body, take_silicone=bool(body.get("take_silicone")))
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        return {"mold": m, **_production()}

    @app.delete("/api/production/molds/{mid}")
    async def production_delete_mold(mid: int) -> dict[str, Any]:
        prod.delete_mold(mid)
        return _production()

    @app.post("/api/production/molds/{mid}/casts")
    async def production_casts(mid: int, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
        try:
            prod.add_casts(mid, int(body.get("casts") or 0), int(body.get("defects") or 0), str(body.get("note") or ""))
        except KeyError as e:
            raise HTTPException(404, "Форма не найдена") from e
        except (TypeError, ValueError) as e:
            raise HTTPException(400, "Количество заливок — целое число") from e
        return _production()

    @app.get("/api/production/molds/{mid}/log")
    async def production_log(mid: int) -> list[dict[str, Any]]:
        return prod.cast_log(mid)

    @app.post("/api/production/plan")
    async def production_plan(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
        p = prod.product(int(body.get("product_id") or 0))
        if not p:
            raise HTTPException(404, "Выберите изделие")
        days = int(body["days"]) if str(body.get("days") or "").strip() not in ("", "0") else None
        return prodmod.plan_batch(p, int(body.get("qty") or 1), days, prod.molds(), _mats(), _labor())

    def _production_summary() -> dict[str, Any]:
        d = _production()
        return {
            "products": [{"id": p["id"], "name": p["name"], "rever_product_id": p.get("rever_product_id") or "",
                          "cost": p["calc"]["cost"], "price": p["calc"]["price"], "molds": p["calc"]["molds"]}
                         for p in d["products"]],
            "molds": [{"id": m["id"], "name": m["name"], "product_id": m.get("product_id"), "cavities": m["cavities"],
                       "casts": m["casts"], "life": m["life"], "left": m["left"], "state": m["state"]} for m in d["molds"]],
            "materials": [{"name": m["name"], "remaining_g": m["remaining_g"], "price_per_kg": m["price"]}
                          for m in d["materials"]],
            "currency": d["currency"],
        }

    @app.get("/api/production/summary")
    async def production_summary() -> dict[str, Any]:
        """Сводка для внешних программ (REVER CRM): себестоимость и цена изделий, ресурс форм, склад литья."""
        return _production_summary()

    # ------------------------------------------------------------------ REVER CRM
    crm = CrmSync(db, mgr, _production_summary, summarize_analysis)
    app.state.crm = crm
    # удалённый доступ через CRM: адрес этого сервера задаёт запуск (desktop.py / __main__.py)
    app.state.local_url = None
    tunnel = Tunnel(crm.config, lambda: app.state.local_url, auth.tunnel_token)
    app.state.tunnel = tunnel

    async def crm_add_printer(body: dict[str, Any]) -> dict[str, Any]:
        """Команда CRM «добавить принтер»: проверить связь и только потом сохранить."""
        known = {"kind", "host", "name", "model", "serial", "port", "technology", "access_code", "api_key", "extra"}
        body = {k: v for k, v in (body or {}).items() if k in known and v not in (None, "")}
        body.setdefault("name", body.get("host") or "")
        if any(p.kind == body.get("kind") and p.host == str(body.get("host") or "").strip() for p in db.list_printers()):
            raise ValueError("Принтер уже добавлен")
        cfg = remembered(cfg_from_body(body))
        if old := mgr.known_as(cfg.kind, cfg.host, cfg.serial, cfg.port):
            cfg.id = old.id
            cfg.access_code, cfg.api_key = cfg.access_code or old.access_code, cfg.api_key or old.api_key
        drv = mgr.make_driver(cfg)
        drv.on_update = None
        try:
            r = await asyncio.wait_for(drv.test_connection(), 20)
        except asyncio.TimeoutError:
            r = {"ok": False, "error": "Принтер не ответил за 20 секунд"}
        except Exception as e:  # noqa: BLE001
            r = {"ok": False, "error": str(e) or type(e).__name__}
        finally:
            await drv.close()
        if not r.get("ok"):
            raise ValueError(r.get("error") or "Принтер не отвечает")
        db.save_printer(cfg)
        await mgr.add_driver(cfg)
        crm.kick()
        return {"id": cfg.id, "name": cfg.name}

    crm.on_newer_version = lambda v: updater.kick(min_age=0)
    crm.discover = lambda subnet: discover_printers(True, subnet)
    crm.add_printer = crm_add_printer

    @app.get("/api/crm")
    async def crm_info() -> dict[str, Any]:
        return {**crm.info(), "tunnel": tunnel.state}

    @app.post("/api/crm/connect")
    async def crm_connect(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
        """Сохранить адрес и ключ CRM и сразу проверить связь."""
        key = str(body.get("key") or "").strip()
        if not key or key == "••••":
            raise HTTPException(400, "Вставьте ключ из CRM: Настройки → REVER 3D")
        url = str(body.get("url") or "").strip() or CRM_DEFAULT_URL
        db.update_settings({"crm_url": url, "crm_key": key})
        try:
            await crm.sync_once()
        except Exception:  # noqa: BLE001
            pass   # причина — в crm.info()["message"]
        crm.kick()
        tunnel.kick()
        return await crm_info()

    @app.post("/api/crm/disconnect")
    async def crm_disconnect() -> dict[str, Any]:
        db.update_settings({"crm_key": ""})
        crm.state = {"state": "off", "message": "Связь с CRM выключена", "last_ok": crm.state.get("last_ok", 0.0)}
        crm.kick()
        tunnel.kick()
        return await crm_info()

    @app.get("/api/settings")
    async def get_settings() -> dict[str, Any]:
        s = db.get_settings()
        for k in ("telegram_token", "auth_password", "crm_key"):
            if s.get(k):
                s[k] = "••••"
        return s

    @app.put("/api/settings")
    async def put_settings(request: Request, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
        body = {k: v for k, v in body.items() if v != "••••"}
        body.pop("auth_password", None)          # ПИН-код меняется отдельно, со старым кодом: /api/auth/pin
        cur = db.get_settings()
        # эти строки решают, какие программы запускает компьютер: с телефона и других ПК их не меняем
        exe = ("slicer_path", "slicer_profiles_dir", "prusaslicer_path", "uvtools_path", "resin_profiles_dir",
               "update_repo", "update_url")
        if not auth.is_trusted(request) and any(k in body and (body[k] or "") != (cur.get(k) or "") for k in exe):
            raise HTTPException(403, "Пути к слайсерам и источник обновлений меняются только на компьютере с REVER 3D")
        for k, v in body.items():
            d = DEFAULT_SETTINGS.get(k)
            if isinstance(d, (int, float)) and not isinstance(d, bool):
                try:
                    body[k] = float(v or 0)
                except (TypeError, ValueError) as e:
                    raise HTTPException(400, f"Нужно число: {k}") from e
        db.update_settings(body)
        if "crm_url" in body or "crm_key" in body:
            crm.kick()
            tunnel.kick()
        return await get_settings()

    @app.post("/api/settings/test-telegram")
    async def test_telegram() -> dict[str, Any]:
        s = db.get_settings()
        ok = await send_telegram(s.get("telegram_token", ""), s.get("telegram_chat_id", ""),
                                 "🖨 REVER 3D: тестовое уведомление")
        return {"ok": ok}

    # ------------------------------------------------------------------ события
    @app.websocket("/api/ws")
    async def ws(websocket: WebSocket) -> None:
        try:
            auth.allow(websocket)
        except PinError as e:
            if e.status == 403:
                await websocket.close(code=4403)
                return
            await websocket.accept()           # иначе браузер не увидит код 4401 «нужен ПИН-код»
            await websocket.close(code=4401)
            return
        await websocket.accept()
        if getattr(app.state, "updater", None):
            app.state.updater.kick()          # открыли программу — заодно проверить обновления
        q = mgr.subscribe()
        try:
            await websocket.send_text(json.dumps({"type": "hello", "printers": mgr.all_snapshots()},
                                                 ensure_ascii=False, default=str))
            while True:
                msg = await q.get()
                if msg.get("type") == "auth_changed":
                    await websocket.close(code=4401)
                    break
                await websocket.send_text(json.dumps(msg, ensure_ascii=False, default=str))
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            mgr.unsubscribe(q)

    # ------------------------------------------------------------------ статика
    app.mount("/", NoCacheStatic(directory=WEB_DIR, html=True), name="web")
    return app
