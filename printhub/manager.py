"""Менеджер принтеров: драйверы, статусы, история заданий, очередь, камеры, уведомления."""
from __future__ import annotations

import asyncio
import html
import logging
import os
import re
import tempfile
import time
import uuid
import zipfile
from pathlib import Path
from typing import Any, AsyncIterator, Awaitable, Callable, Optional

from .analysis.cost import calc_cost
from .analysis.gcode import format_duration
from .db import Database
from .drivers import get_driver_class
from .drivers.base import DriverError, NotSupported, PrinterDriver
from .models import ACTIVE_STATES, FileEntry, PrinterConfig, PrinterState
from .notify import send_telegram

log = logging.getLogger("printhub.manager")

STATE_RU = {
    "offline": "нет связи", "idle": "готов", "preparing": "подготовка", "printing": "печать",
    "paused": "пауза", "finished": "готово", "cancelled": "отменено", "error": "ошибка",
    "busy": "занят", "unknown": "неизвестно",
}


OFFLINE_NOTIFY_S = 180.0      # короткие обрывы Wi-Fi не повод для уведомления
SEEN_EVERY_S = 30.0
USAGE_DELAY_S = 20.0          # граммы чужого задания читаем с принтера не сразу: сначала пусть уйдёт очередь
BACKUP_CHECK_S = 3600.0
FILES_EVERY_S = 1800.0        # как часто сверять, какие файлы лежат на принтерах (только пока не печатают)


# почему не получилось: текст, чем поправить в следующий раз (настройка подготовки), что сделать руками
REASONS: dict[str, tuple[str, str, str]] = {
    "adhesion": ("отлипла от стола", "brim", "добавлю кайму 8 мм; вымойте пластину с мылом"),
    "sag": ("провисло", "supports", "поставлю больше опор"),
    "support": ("опоры не удержали", "supports", "поставлю больше опор"),
    "weak": ("сломалась", "strong", "напечатаю прочнее: толще стенки и больше заполнение"),
    "clog": ("засор, пластик не шёл", "", "прочистите сопло перед печатью"),
    "string": ("нити и наплывы", "", "просушите пластик"),
    "shift": ("слои сдвинулись", "", "проверьте ремни и что ничто не задевает голову"),
    "other": ("другое", "", ""),
}


class CameraHub:
    """Одно подключение к камере на принтер, кадры раздаются всем зрителям."""

    IDLE_TIMEOUT = 15.0

    def __init__(self, driver: PrinterDriver):
        self.driver = driver
        self.subs: set[asyncio.Queue[bytes]] = set()
        self.latest: Optional[bytes] = None
        self.latest_at = 0.0
        self.error = ""
        self._task: Optional[asyncio.Task] = None
        self._last_sub = time.monotonic()

    def _ensure(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._upstream())

    async def _upstream(self) -> None:
        try:
            async for frame in self.driver.camera_frames():
                self.latest, self.latest_at, self.error = frame, time.time(), ""
                for q in list(self.subs):
                    if q.full():
                        try:
                            q.get_nowait()
                        except asyncio.QueueEmpty:
                            pass
                    q.put_nowait(frame)
                if not self.subs and time.monotonic() - self._last_sub > self.IDLE_TIMEOUT:
                    break
        except NotSupported as e:
            self.error = str(e)
        except Exception as e:  # noqa: BLE001
            self.error = f"{type(e).__name__}: {e}"
            log.info("камера %s: %s", self.driver.cfg.name, self.error)
        finally:
            for q in list(self.subs):
                q.put_nowait(b"")  # сигнал завершения

    async def frames(self) -> AsyncIterator[bytes]:
        q: asyncio.Queue[bytes] = asyncio.Queue(maxsize=2)
        self.subs.add(q)
        self._last_sub = time.monotonic()
        self._ensure()
        try:
            if self.latest and time.time() - self.latest_at < 5:
                yield self.latest
            while True:
                frame = await q.get()
                if not frame:
                    if self.error:
                        break
                    self._ensure()
                    continue
                yield frame
        finally:
            self.subs.discard(q)
            self._last_sub = time.monotonic()

    async def snapshot(self, timeout: float = 8.0) -> Optional[bytes]:
        if self.latest and time.time() - self.latest_at < 3:
            return self.latest
        agen = self.frames()
        try:
            return await asyncio.wait_for(agen.__anext__(), timeout)
        except (asyncio.TimeoutError, StopAsyncIteration):
            return None
        finally:
            await agen.aclose()


class PrinterManager:
    def __init__(self, db: Database, data_dir: Path):
        self.db = db
        self.data_dir = Path(data_dir)
        self.library_dir = self.data_dir / "library"
        self.library_dir.mkdir(parents=True, exist_ok=True)
        self.drivers: dict[str, PrinterDriver] = {}
        self.clients: set[asyncio.Queue[dict[str, Any]]] = set()
        self.transfers: dict[str, dict[str, Any]] = {}
        self.last_sent: dict[str, dict[str, Any]] = {}
        self.ready_flags: dict[str, bool] = {}
        self.prev_state: dict[str, PrinterState] = {}
        self.cameras: dict[str, CameraHub] = {}
        self._bg: set[asyncio.Task] = set()
        self._seen_at: dict[str, float] = {}
        self._learned: dict[str, tuple[str, str]] = {}      # серийный номер и модель, уже записанные в базу
        self._lost: dict[str, asyncio.Task] = {}
        # заполняет app.py: нарезать модель под принтер — (файл каталога, драйвер, настройки) → готовый файл каталога
        self.slice_for: Optional[Callable[[dict[str, Any], PrinterDriver, dict[str, Any]], Awaitable[dict[str, Any]]]] = None
        self._geometry: dict[str, bool] = {}
        self._files_at: dict[str, float] = {}
        self._first_layer: set[str] = set()       # про первый слой этой печати уже написали

    # ------------------------------------------------------------------ жизненный цикл
    async def start(self) -> None:
        self.db.recover_queue()
        self._spawn(self._backup_loop())
        self._spawn(self._files_loop())
        for cfg in self.db.list_printers():
            if cfg.enabled:
                await self.add_driver(cfg)

    async def stop(self) -> None:
        for d in list(self.drivers.values()):
            await d.stop()
        self.drivers.clear()
        for t in list(self._bg):
            t.cancel()

    async def _files_loop(self) -> None:
        """Метки «уже на принтере» в каталоге: иногда просматриваем память свободных принтеров, по одному."""
        while True:
            await asyncio.sleep(20)
            for pid, drv in list(self.drivers.items()):
                free = drv.status.state in (PrinterState.IDLE, PrinterState.FINISHED, PrinterState.CANCELLED)
                if not free or not drv.capabilities().files or time.monotonic() < self._files_at.get(pid, 0.0):
                    continue
                self._files_at[pid] = time.monotonic() + FILES_EVERY_S
                try:
                    await asyncio.wait_for(self.list_files(pid), 60)
                except Exception as e:  # noqa: BLE001
                    log.info("%s: список файлов не прочитан: %s", drv.cfg.name, str(e) or type(e).__name__)

    async def list_files(self, pid: str) -> list[FileEntry]:
        """Файлы в памяти принтера; заодно обновляются метки в каталоге."""
        files = await self.get(pid).list_files()
        self._files_at[pid] = time.monotonic() + FILES_EVERY_S
        if self.db.set_printer_files(pid, [(f.path, f.name) for f in files if not f.is_dir]):
            await self.broadcast({"type": "library_changed"})
        return files

    def where(self, items: list[dict[str, Any]]) -> dict[str, dict[str, str]]:
        """Для каждой карточки каталога — на каких принтерах она уже есть: {файл: {принтер: on | ready}}.
        on — файл лежит в памяти принтера; ready — нарезка под этот принтер готова в каталоге."""
        stored = {pid: {re.sub(r"plate\d+$", "", _norm_name(n)) for n in names} for pid, names in self.db.printer_files().items()}
        family: dict[str, list[dict[str, Any]]] = {}
        ids = {it["id"] for it in items}
        for it in items:
            family.setdefault(it["id"], []).append(it)
            if it.get("source_id") in ids:
                family.setdefault(it["source_id"], []).append(it)
        out: dict[str, dict[str, str]] = {}
        for lid, group in family.items():
            names = {n for it in group if it.get("role") != "prepared" and (n := _norm_name(it["filename"]))}
            tags = {}
            for pid, drv in self.drivers.items():
                if names & stored.get(pid, set()):
                    tags[pid] = "on"
                elif any(it["kind"] != "mesh" and self.ready_for(drv, it) for it in group):
                    tags[pid] = "ready"
            out[lid] = tags
        return out

    async def _backup_loop(self) -> None:
        while True:
            try:
                p = await asyncio.to_thread(self.db.backup, self.data_dir / "backups")
                if p:
                    log.info("резервная копия базы: %s", p)
            except Exception:  # noqa: BLE001
                log.exception("резервная копия базы не получилась")
            await asyncio.sleep(BACKUP_CHECK_S)

    def _spawn(self, coro: Any) -> asyncio.Task:
        t = asyncio.create_task(coro)
        self._bg.add(t)
        t.add_done_callback(self._bg.discard)
        return t

    def make_driver(self, cfg: PrinterConfig) -> PrinterDriver:
        cls = get_driver_class(cfg.kind)
        if not cls:
            raise DriverError(f"Неизвестный тип принтера: {cfg.kind}")
        drv = cls(cfg, on_update=self._on_update)
        drv.on_config_changed = self._on_config_changed
        return drv

    def _remember(self, drv: PrinterDriver) -> None:
        """Драйвер узнал серийный номер или модель — записать: по номеру принтер найдётся и на новом адресе."""
        cfg = drv.cfg
        now = (cfg.serial, cfg.model)
        if self._learned.get(cfg.id) == now:
            return
        self._learned[cfg.id] = now
        old = self.db.get_printer(cfg.id)
        if old and (old.serial, old.model) != now:
            old.serial, old.model = cfg.serial or old.serial, cfg.model or old.model
            self.db.save_printer(old)

    def known_as(self, kind: str, host: str, serial: str = "", port: int = 0) -> Optional[PrinterConfig]:
        """Уже добавленный принтер: тот же серийный номер (адрес мог смениться) или тот же адрес."""
        same = [p for p in self.db.list_printers() if p.kind == kind]
        if serial and (p := next((p for p in same if p.serial and p.serial.upper() == serial.upper()), None)):
            return p
        return next((p for p in same if p.host == host and (not port or not p.port or port == p.port)
                     and not (serial and p.serial and p.serial.upper() != serial.upper())), None)

    async def moved(self, found: Any) -> bool:
        """Поиск увидел знакомый принтер на новом адресе — поправить адрес, код доступа остаётся прежним."""
        cfg = self.known_as(found.kind, found.host, found.serial or "")
        if not cfg or cfg.host == found.host:
            return False
        drv = self.drivers.get(cfg.id)
        if drv and drv.status.state != PrinterState.OFFLINE:
            return False
        old, cfg.host = cfg.host, found.host
        self.db.save_printer(cfg)
        if cfg.enabled:
            await self.add_driver(cfg)
        await self._on_config_changed(cfg, f"У принтера «{cfg.name}» сменился IP: {old} → {cfg.host}. Адрес обновлён.")
        return True

    async def _on_config_changed(self, cfg: PrinterConfig, message: str) -> None:
        """Драйвер сам поправил настройки (нашёл принтер по новому IP) — сохранить и сообщить."""
        if self.db.get_printer(cfg.id):
            self.db.save_printer(cfg)
        await self.broadcast({"type": "toast", "text": message, "level": "info"})
        await self.broadcast({"type": "printers_changed"})

    async def add_driver(self, cfg: PrinterConfig) -> None:
        await self.remove_driver(cfg.id)
        drv = self.make_driver(cfg)
        self.drivers[cfg.id] = drv
        self.prev_state[cfg.id] = PrinterState.OFFLINE
        await drv.start()
        await self.broadcast({"type": "printers_changed"})

    async def remove_driver(self, pid: str) -> None:
        drv = self.drivers.pop(pid, None)
        self.cameras.pop(pid, None)
        if t := self._lost.pop(pid, None):
            t.cancel()
        if drv:
            await drv.stop()

    def get(self, pid: str) -> PrinterDriver:
        drv = self.drivers.get(pid)
        if not drv:
            raise KeyError(pid)
        return drv

    # ------------------------------------------------------------------ события для UI
    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=500)
        self.clients.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[dict[str, Any]]) -> None:
        self.clients.discard(q)

    async def broadcast(self, msg: dict[str, Any]) -> None:
        for q in list(self.clients):
            if q.full():
                try:
                    q.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            q.put_nowait(msg)

    def snapshot(self, pid: str) -> dict[str, Any]:
        drv = self.drivers.get(pid)
        cfg = drv.cfg if drv else self.db.get_printer(pid)
        if cfg is None:
            raise KeyError(pid)
        d: dict[str, Any] = {"config": cfg.to_dict(hide_secrets=True)}
        if drv:
            d["status"] = drv.status.to_dict()
            d["capabilities"] = drv.capabilities().to_dict()
            d["driver_title"] = drv.title
            d["last_error"] = drv.last_error
            d["accepts"] = list(drv.accepted_extensions())
        else:
            d["status"] = {"state": "offline", "message": "Принтер отключён в настройках"}
            d["capabilities"] = {}
            d["accepts"] = []
        d["last_job"] = self.db.last_job(pid)
        d["ready_for_next"] = self.ready_flags.get(pid, False)
        d["queue"] = [q for q in self.db.list_queue() if q["printer_id"] == pid or
                      (drv and not q["printer_id"] and q["status"] == "queued" and self._fits_queue(drv, q))]
        return d

    def all_snapshots(self) -> list[dict[str, Any]]:
        return [self.snapshot(c.id) for c in self.db.list_printers()]

    # ------------------------------------------------------------------ обработка статусов
    async def _on_update(self, drv: PrinterDriver) -> None:
        pid = drv.cfg.id
        st = drv.status
        prev = self.prev_state.get(pid, PrinterState.OFFLINE)
        self.prev_state[pid] = st.state
        self._remember(drv)
        await self.broadcast({"type": "status", "printer_id": pid, "status": st.to_dict(),
                              "capabilities": drv.capabilities().to_dict()})
        seen = st.state in ACTIVE_STATES and (
            prev != st.state or time.monotonic() - self._seen_at.get(pid, -1e9) > SEEN_EVERY_S)
        if prev != st.state:
            try:
                await self._on_transition(drv, prev, st.state)
            except Exception:  # noqa: BLE001
                log.exception("ошибка обработки смены статуса")
        if st.state == PrinterState.PRINTING and st.layer in (2, 3) and pid not in self._first_layer:
            self._first_layer.add(pid)
            s = self.db.get_settings()
            if drv.capabilities().camera and s.get("telegram_token") and s.get("telegram_chat_id"):
                self._spawn(self._notify(drv, "first_layer"))     # смысл — в снимке, без камеры и Telegram не нужно
        if seen:
            self._seen_at[pid] = time.monotonic()
            eta = time.time() + st.remaining_s if st.state != PrinterState.PAUSED and st.remaining_s else None
            self.db.job_seen(pid, eta, st.progress)

    async def _on_transition(self, drv: PrinterDriver, prev: PrinterState, new: PrinterState) -> None:
        pid, cfg, st = drv.cfg.id, drv.cfg, drv.status
        log.info("%s: %s → %s", cfg.name, prev.value, new.value)
        job = self.db.open_job(pid)
        back = prev == PrinterState.OFFLINE          # пока не было связи, печать могла закончиться без нас
        if new != PrinterState.OFFLINE and (t := self._lost.pop(pid, None)):
            t.cancel()

        if new in (PrinterState.PRINTING, PrinterState.PREPARING):
            fname = st.filename or "(без имени)"
            if job and job["filename"] != fname and st.filename:
                was_done, dur = self._after_gap(job) if back else (False, None)
                self.db.finish_job(job["id"], "finished" if was_done else "cancelled", duration_s=dur)
                self._close_queue(job, "finished" if was_done else "cancelled")
                job = None
            if not job:
                sent = self.last_sent.get(pid, {})
                lib_id = sent.get("library_id", "") if sent.get("remote_name") and \
                    _same_file(sent.get("remote_name", ""), fname) else ""
                # подключились посреди печати — начало считаем по принтеру
                began = time.time() - st.elapsed_s if back and st.elapsed_s and 0 < st.elapsed_s < 14 * 86400 else None
                self.db.start_job(pid, cfg.name, fname, lib_id, sent.get("material_id") if lib_id else None,
                                  plate=int(sent.get("plate") or 1) if lib_id else 1,
                                  queue_id=sent.pop("queue_id", None) if lib_id else None, started_at=began)
                self.ready_flags[pid] = False
                self._first_layer.discard(pid)
            return

        if job and new in (PrinterState.FINISHED, PrinterState.CANCELLED, PrinterState.ERROR, PrinterState.IDLE):
            progress = st.progress or job.get("progress") or 0.0       # после отмены принтер часто показывает 0%
            was_done, dur = self._after_gap(job) if back else (False, None)
            if new == PrinterState.FINISHED or (new == PrinterState.IDLE and (progress >= 99.5 or was_done)):
                status = "finished"
                frac = 1.0
            elif new == PrinterState.ERROR:
                status = "error"
                frac = progress / 100.0
            else:
                status = "cancelled"
                frac = progress / 100.0
            mat_g = mat_ml = cost = None
            est = self._job_estimate(job)
            if est:
                if est.get("material_g") is not None:
                    mat_g = est["material_g"] * frac
                if est.get("material_ml") is not None:
                    mat_ml = est["material_ml"] * frac
                material = self.db.get_material(job["material_id"]) if job.get("material_id") else None
                spent = dur if dur is not None else time.time() - (job["started_at"] or time.time())
                c = calc_cost(technology=cfg.technology, time_s=spent, material_g=mat_g, material_ml=mat_ml,
                              material=material, settings=self.db.get_settings(), power_w=cfg.power_w)
                cost = c["total"]
                if job.get("material_id") and c["material_g"]:
                    self.db.consume_material(job["material_id"], c["material_g"])      # смола: мл × плотность
            self.db.finish_job(job["id"], status, duration_s=dur, material_g=mat_g, material_ml=mat_ml, cost=cost)
            self._close_queue(job, status)
            if not est and drv.capabilities().previews:
                self._spawn(self._usage_from_printer(drv, job, frac))
            if new != PrinterState.IDLE:
                await self._notify(drv, {"finished": "finished", "error": "error", "cancelled": "cancelled"}[status])
            await self.broadcast({"type": "jobs_changed"})

        if new == PrinterState.PAUSED and prev == PrinterState.PRINTING:
            await self._notify(drv, "paused")
        if new == PrinterState.OFFLINE and prev in ACTIVE_STATES:
            self._lost[pid] = self._spawn(self._notify_lost(drv))
        # старая ошибка на экране принтера после перезапуска программы — не новость
        if new == PrinterState.ERROR and not job and not back:
            await self._notify(drv, "error")

        if new in (PrinterState.IDLE, PrinterState.FINISHED, PrinterState.CANCELLED):
            await self.check_queue(pid)

    async def _notify_lost(self, drv: PrinterDriver) -> None:
        await asyncio.sleep(OFFLINE_NOTIFY_S)
        self._lost.pop(drv.cfg.id, None)
        if drv.status.state == PrinterState.OFFLINE:
            await self._notify(drv, "offline")

    def _after_gap(self, job: dict[str, Any]) -> tuple[bool, Optional[float]]:
        """Печать закончилась, пока не было связи (или программа была закрыта): (допечаталась ли, сколько шла).
        Конец — когда его обещал принтер при последней связи, а не когда связь вернулась."""
        now = time.time()
        start = job.get("started_at") or now
        seen = job.get("seen_at") or start
        eta = job.get("eta_at")
        if eta is None and (job.get("seen_at") is None):
            t = (self._job_estimate(job) or {}).get("time_s")
            eta = start + t if t else None
        if eta is None:
            return False, None
        return now >= eta - 60, max(min(now, max(seen, eta)) - start, 0.0)

    def _close_queue(self, job: dict[str, Any], status: str) -> None:
        if not job.get("queue_id"):
            return
        if status == "finished":
            self.db.update_queue(job["queue_id"], status="done", message="")
        else:
            self.db.update_queue(job["queue_id"], status="failed",
                                 message="Печать отменена" if status == "cancelled" else "Печать остановилась с ошибкой")
        self._spawn(self.broadcast({"type": "queue_changed"}))

    async def _usage_from_printer(self, drv: PrinterDriver, job: dict[str, Any], frac: float) -> None:
        """Печать запустили не отсюда (Bambu Studio, экран принтера): граммы берём из файла на самом принтере."""
        slot = next((m for m in drv.status.materials if m.active), None)
        if slot is None and len(drv.status.materials) == 1:
            slot = drv.status.materials[0]
        await asyncio.sleep(USAGE_DELAY_S)
        try:
            files = await asyncio.wait_for(drv.list_files(), 60)
            want = _norm_name(job["filename"])
            # .3mf раньше .gcode: в plate_N.gcode из кэша веса может не быть
            same = sorted((f for f in files if want and _norm_name(f.name) == want),
                          key=lambda f: (not f.name.lower().endswith(".3mf"), -(f.modified or 0)))
            if not same:
                return
            f: FileEntry = same[0]
            info = (await asyncio.wait_for(drv.file_previews([f]), 600)).get(f.path) or {}
        except Exception as e:  # noqa: BLE001
            log.info("%s: расход «%s» узнать не удалось: %s", drv.cfg.name, job["filename"], e)
            return
        if not info.get("weight_g"):
            return
        grams = float(info["weight_g"]) * frac
        # материал — только если на складе ровно один такого типа, иначе это угадывание
        mats = [m for m in self.db.list_materials() if m["technology"] == drv.cfg.technology and slot and slot.type
                and (m["type"] or "").strip().lower() == slot.type.strip().lower()]
        material = mats[0] if len(mats) == 1 else None
        done = next((j for j in self.db.list_jobs(50, drv.cfg.id) if j["id"] == job["id"]), job)
        c = calc_cost(technology=drv.cfg.technology, time_s=done.get("duration_s") or 0, material_g=grams,
                      material=material, settings=self.db.get_settings(), power_w=drv.cfg.power_w)
        if material:
            self.db.consume_material(material["id"], grams)
        self.db.set_job_usage(job["id"], grams, c["total"], material["id"] if material else None)
        await self.broadcast({"type": "jobs_changed"})

    def _job_estimate(self, job: dict[str, Any]) -> Optional[dict[str, Any]]:
        if not job.get("library_id"):
            return None
        item = self.db.get_library_item(job["library_id"])
        if not item:
            return None
        return summarize_analysis(item["analysis"], plate=job.get("plate") or 1)

    async def _notify(self, drv: PrinterDriver, event: str) -> None:
        s = self.db.get_settings()
        if event not in (s.get("notify_events") or []):
            return
        st = drv.status
        icons = {"finished": "✅", "error": "❌", "paused": "⏸", "offline": "📡", "cancelled": "⏹",
                 "first_layer": "👀"}
        names = {"finished": "Печать завершена", "error": "Ошибка", "paused": "Печать на паузе",
                 "offline": "Принтер пропал из сети во время печати", "cancelled": "Печать отменена", "first_layer": "Первый слой готов, проверьте, как лёг"}
        # имена экранируем: из-за «<» в имени файла Telegram отверг бы всё сообщение
        text = f"{icons.get(event, '')} <b>{html.escape(drv.cfg.name)}</b>: {names.get(event, event)}"
        if st.filename:
            text += f"\nФайл: {html.escape(st.filename)}"
        if st.error:
            text += f"\nОшибка: {html.escape(st.error)}"
        if event == "paused" and st.progress is not None:
            text += f"\nПрогресс: {st.progress:.0f}%, осталось {format_duration(st.remaining_s)}"
        if event != "first_layer":
            await self.broadcast({"type": "toast", "level": "error" if event in ("error", "offline") else "info",
                                  "text": html.unescape(re.sub(r"</?b>", "", text))})
        token, chat = s.get("telegram_token"), s.get("telegram_chat_id")
        if token and chat:
            photo = None
            if drv.capabilities().camera and event in ("finished", "error", "paused", "first_layer"):
                try:
                    photo = await self.camera(drv.cfg.id).snapshot(timeout=6)
                except Exception:  # noqa: BLE001
                    photo = None
            self._spawn(send_telegram(token, chat, text, photo))

    # ------------------------------------------------------------------ камера
    def camera(self, pid: str) -> CameraHub:
        drv = self.get(pid)
        hub = self.cameras.get(pid)
        if hub is None or hub.driver is not drv:
            hub = CameraHub(drv)
            self.cameras[pid] = hub
        return hub

    # ------------------------------------------------------------------ отправка файлов
    def prepare_file_for(self, drv: PrinterDriver, item: dict[str, Any], plate: int = 1) -> tuple[str, str, bool]:
        """Возвращает (локальный путь, имя на принтере, временный ли файл)."""
        path = item["stored_path"]
        name = item["filename"]
        low = name.lower()
        accepts = tuple(e.lower() for e in drv.accepted_extensions())
        if low.endswith(accepts):
            return path, name, False
        if low.endswith(".3mf") and ".gcode" in accepts:
            with zipfile.ZipFile(path) as z:
                member = f"Metadata/plate_{plate}.gcode"
                if member not in z.namelist():
                    raise DriverError("В 3MF нет нарезанной пластины №%d — сначала нарежьте проект в слайсере" % plate)
                fd, tmp = tempfile.mkstemp(suffix=".gcode", dir=self.data_dir)
                with os.fdopen(fd, "wb") as out, z.open(member) as src:
                    while chunk := src.read(1 << 20):
                        out.write(chunk)
            base = re.sub(r"(\.gcode)?\.3mf$", "", name, flags=re.I)
            suffix = f"_plate{plate}" if plate != 1 else ""
            return tmp, f"{base}{suffix}.gcode", True
        if item["kind"] == "mesh":
            raise DriverError("Это 3D-модель, а не файл для печати. Нарежьте её в слайсере (вкладка «Подготовка»).")
        raise DriverError(f"Принтер {drv.cfg.name} принимает файлы: {', '.join(accepts)}")

    def source_of(self, item: dict[str, Any]) -> Optional[dict[str, Any]]:
        """3D-модель, из которой можно нарезать этот файл заново: он сам, его исходник или проект 3MF с моделью внутри."""
        if item["kind"] == "mesh":
            return item
        if item.get("source_id"):
            src = self.db.get_library_item(item["source_id"])
            if src and src["kind"] == "mesh":
                return src
        t = (item.get("analysis") or {}).get("threemf") or {}
        if item["kind"] == "3mf" and len(t.get("plates") or []) <= 1:       # на нескольких пластинах модели перепутались бы
            if item["id"] not in self._geometry:
                self._geometry[item["id"]] = _has_triangles(item["stored_path"])
            return item if self._geometry[item["id"]] else None
        return None

    def ready_for(self, drv: PrinterDriver, item: dict[str, Any]) -> Optional[bool]:
        """Файл можно печатать на этом принтере как есть? True — да; None — формат подходит, но под какой принтер
        нарезан, неизвестно; False — нарезан под другой принтер или формат не тот."""
        accepts = tuple(e.lower() for e in drv.accepted_extensions())
        low = item["filename"].lower()
        if item["kind"] == "mesh" or not (low.endswith(accepts) or (low.endswith(".3mf") and ".gcode" in accepts)):
            return False
        model = _file_model(item)
        if not model or not _model_names(drv.cfg.model):
            return None
        return _same_model(model, drv.cfg.model)

    async def send_file(self, pid: str, library_id: str, start: bool = True, plate: int = 1,
                        options: Optional[dict[str, Any]] = None, material_id: Optional[int] = None,
                        queue_id: Optional[int] = None) -> str:
        drv = self.get(pid)
        item = self.db.get_library_item(library_id)
        if not item:
            raise KeyError(library_id)
        options = dict(options or {})
        prep = options.pop("prep", None) or {}
        if start and drv.status.state in ACTIVE_STATES:
            raise DriverError("Принтер уже печатает")
        if start and self.launching(pid):
            raise DriverError("На этот принтер уже отправляется другой файл. Поставьте этот в очередь")
        # модель или файл под другой принтер: сначала нарезать под этот (если есть из чего)
        # или нужно несколько копий на столе
        cut = self.slice_for is not None and (self.ready_for(drv, item) is False or int(prep.get("copies") or 1) > 1) \
            and self.source_of(item) is not None
        local, remote, is_tmp = ("", item["filename"], False) if cut else self.prepare_file_for(drv, item, plate)
        tid = uuid.uuid4().hex[:10]
        tr = {"id": tid, "printer_id": pid, "printer_name": drv.cfg.name, "filename": remote, "sent": 0,
              "total": 0 if cut else os.path.getsize(local), "status": "slicing" if cut else "uploading", "error": "", "start": start}
        self.transfers[tid] = tr
        if start:
            tr["was_ready"] = self.ready_flags.get(pid, False) or bool(queue_id)
            self.ready_flags[pid] = False            # стол занимаем сразу: пока файл готовится, очередь его не займёт
        if cut:
            self._spawn(self._cut_and_send(drv, tr, item, start, prep, options, material_id, queue_id))
        else:
            self._spawn(self._do_send(drv, tr, local, remote, is_tmp, item, start, plate, options, material_id, queue_id))
        await self.broadcast({"type": "transfer", "transfer": tr})
        return tid

    async def _cut_and_send(self, drv: PrinterDriver, tr: dict[str, Any], item: dict[str, Any], start: bool,
                            prep: dict[str, Any], options: dict[str, Any], material_id: Optional[int],
                            queue_id: Optional[int]) -> None:
        """Нарезать под этот принтер (или взять готовую нарезку) и отправить."""
        try:
            assert self.slice_for is not None
            ready = await self.slice_for(item, drv, prep)
            if self.drivers.get(drv.cfg.id) is None:
                raise DriverError("Принтер удалён из списка")
            drv = self.drivers[drv.cfg.id]                   # пока резали, принтер могли перенастроить
            if start and drv.status.state in ACTIVE_STATES:
                raise DriverError("Пока готовился файл, принтер начал другую печать. Нарезка сохранена в каталоге")
            local, remote, is_tmp = self.prepare_file_for(drv, ready, 1)
        except Exception as e:  # noqa: BLE001
            tr["status"], tr["error"] = "error", str(e) or type(e).__name__
            log.warning("подготовка %s для %s: %s", item["filename"], drv.cfg.name, tr["error"])
            if queue_id:
                self.db.update_queue(queue_id, status="failed", message=tr["error"])
            if start:
                self.ready_flags[drv.cfg.id] = tr["was_ready"]          # печать не начиналась — стол как был
            if queue_id:
                await self.broadcast({"type": "queue_changed"})
            await self.broadcast({"type": "transfer", "transfer": dict(tr)})
            return
        tr.update(filename=remote, total=os.path.getsize(local), status="uploading")
        await self.broadcast({"type": "transfer", "transfer": dict(tr)})
        await self._do_send(drv, tr, local, remote, is_tmp, ready, start, 1, options, material_id, queue_id)

    async def _do_send(self, drv: PrinterDriver, tr: dict[str, Any], local: str, remote: str, is_tmp: bool,
                       item: dict[str, Any], start: bool, plate: int, options: dict[str, Any],
                       material_id: Optional[int], queue_id: Optional[int]) -> None:
        loop = asyncio.get_running_loop()
        last = [0.0]

        def progress(sent: int, total: int) -> None:
            tr["sent"], tr["total"] = sent, total
            now = time.monotonic()
            if now - last[0] > 0.5 or sent >= total:
                last[0] = now
                loop.call_soon_threadsafe(lambda: self._spawn(self.broadcast({"type": "transfer", "transfer": dict(tr)})))

        uploaded = False
        try:
            remote_path = await drv.upload(local, remote, progress)
            tr["sent"] = tr["total"]
            uploaded = True
            self.db.add_printer_file(drv.cfg.id, remote_path, os.path.basename(remote_path))
            await self.broadcast({"type": "library_changed"})
            if queue_id:
                self.db.update_queue(queue_id, status="uploaded", message="Файл загружен")
            if start:
                tr["status"] = "starting"
                await self.broadcast({"type": "transfer", "transfer": dict(tr)})
                opts = dict(options)
                opts.setdefault("plate", plate)
                if item["filename"].lower().endswith(".3mf"):
                    plates = ((item.get("analysis") or {}).get("threemf") or {}).get("plates") or []
                    pl = next((x for x in plates if x.get("index") == plate), None)
                    if pl and pl.get("filaments"):
                        opts.setdefault("filaments", pl["filaments"])
                self.last_sent[drv.cfg.id] = {"remote_name": remote_path, "library_id": item["id"],
                                              "material_id": material_id, "plate": plate, "queue_id": queue_id,
                                              "at": time.time()}
                await drv.start_print(remote_path, opts)
                if queue_id:
                    self.db.update_queue(queue_id, status="started", message="Печать запущена")
            tr["status"] = "done"
        except Exception as e:  # noqa: BLE001
            tr["status"] = "error"
            tr["error"] = str(e) or type(e).__name__
            log.warning("отправка %s на %s: %s", remote, drv.cfg.name, tr["error"])
            if queue_id:
                self.db.update_queue(queue_id, status="failed", message=tr["error"])
            if start and not uploaded:
                self.ready_flags[drv.cfg.id] = tr["was_ready"]      # печать не начиналась — стол как был
        finally:
            if is_tmp:
                try:
                    os.unlink(local)
                except OSError:
                    pass
            await self.broadcast({"type": "transfer", "transfer": dict(tr)})
            if queue_id:
                await self.broadcast({"type": "queue_changed"})

    # ------------------------------------------------------------------ очередь
    def set_ready(self, pid: str, ready: bool = True) -> None:
        self.ready_flags[pid] = ready

    def launching(self, pid: str) -> bool:
        """На принтер уже готовится или отправляется файл, который сразу начнёт печататься."""
        return any(t["printer_id"] == pid and t["start"] and t["status"] in ("slicing", "uploading", "starting") for t in self.transfers.values())

    async def check_queue(self, pid: str) -> None:
        drv = self.drivers.get(pid)
        if not drv or not self.ready_flags.get(pid) or self.launching(pid):
            return
        if drv.status.state not in (PrinterState.IDLE, PrinterState.FINISHED, PrinterState.CANCELLED):
            return
        for q in self.db.list_queue():
            if q["status"] != "queued" or not q["auto_start"]:
                continue
            if q["printer_id"] != pid and (q["printer_id"] or not self._fits_queue(drv, q)):
                continue
            try:
                await self.start_queue_item(q["id"], pid)
                break
            except Exception as e:  # noqa: BLE001 — файл не подошёл: отмечен ошибкой, пробуем следующий
                log.warning("очередь, задание %s: %s", q["id"], e)

    async def start_queue_item(self, qid: int, printer_id: Optional[str] = None) -> str:
        q = next((x for x in self.db.list_queue() if x["id"] == qid), None)
        if not q:
            raise KeyError(qid)
        pid = printer_id or q["printer_id"]
        if not pid:
            raise DriverError("Выберите принтер для задания")
        if q["status"] in ("uploading", "uploaded"):
            raise DriverError("Это задание уже отправляется на принтер")
        if self.get(pid).status.state in ACTIVE_STATES or self.launching(pid):       # задание не виновато — остаётся ждать
            raise DriverError("Принтер уже печатает или готовится печатать")
        was_ready = self.ready_flags.get(pid, False)
        self.db.update_queue(qid, status="uploading", printer_id=pid, message="Загрузка файла…")
        self.ready_flags[pid] = False
        opts = q["options"] or {}
        try:
            return await self.send_file(pid, q["library_id"], True, q["plate"] or 1, opts,
                                        opts.get("material_id"), queue_id=qid)
        except Exception as e:
            self.ready_flags[pid] = was_ready
            text = "Файл или принтер удалён" if isinstance(e, KeyError) else str(e) or type(e).__name__
            self.db.update_queue(qid, status="failed", printer_id=q["printer_id"], message=text)
            await self.broadcast({"type": "queue_changed"})
            raise

    def _fits_queue(self, drv: PrinterDriver, q: dict[str, Any]) -> bool:
        item = self.db.get_library_item(q["library_id"])
        return bool(item) and self.fits(drv, item)

    @staticmethod
    def fits(drv: PrinterDriver, item: dict[str, Any]) -> bool:
        """Можно ли отдать файл этому принтеру без вопросов: файл нарезан именно под его модель.
        G-code от другой модели опасен (размер стола, стартовый код), поэтому при сомнении — нет."""
        model = _file_model(item)
        accepts = tuple(e.lower() for e in drv.accepted_extensions())
        low = item["filename"].lower()
        return bool(model) and _same_model(model, drv.cfg.model) and \
            (low.endswith(accepts) or (low.endswith(".3mf") and ".gcode" in accepts))

    def suggest_printer(self, item: dict[str, Any]) -> str:
        """Свободный принтер, под который нарезан файл ('' — такого нет)."""
        free = (PrinterState.IDLE, PrinterState.FINISHED, PrinterState.CANCELLED)
        return next((pid for pid, d in self.drivers.items() if d.status.state in free and self.fits(d, item)), "")


def _norm_model(s: str) -> str:
    s = re.sub(r"\(.*?\)|\b0\.\d+\s*(mm)?\s*nozzle\b|bambu\s*lab|elegoo|anycubic|creality", " ", (s or "").lower())
    return re.sub(r"[\s_\-]+", "", s)


def _file_model(item: dict[str, Any]) -> str:
    """Под какую модель принтера нарезан файл ('' — неизвестно)."""
    a = item.get("analysis") or {}
    return item.get("for_model") or (a.get("threemf") or {}).get("printer_model") or \
        ((a.get("gcode") or {}).get("slicer") or {}).get("printer_model") or (a.get("resin") or {}).get("machine") or ""


def _model_names(s: str) -> set[str]:
    """«Elegoo Neptune 4 / 4 Pro» → {neptune4, neptune4pro}. Пусто — модель не названа (просто «Klipper»)."""
    parts = [p.strip() for p in (s or "").split("/") if p.strip()]
    if not parts:
        return set()
    first = parts[0]
    out = {_norm_model(first)}
    series = re.sub(r"\s*\S*\d\S*(\s.*)?$", "", first)               # «Elegoo Neptune 4» → «Elegoo Neptune»
    for p in parts[1:]:
        out |= {_norm_model(p), _norm_model(f"{series} {p}")}
    return out - {"", "klipper", "octoprint", "marlin"}


def _same_model(a: str, b: str) -> bool:
    return bool(_model_names(a) & _model_names(b))


def _has_triangles(path: str) -> bool:
    """Есть ли в 3MF сама модель: в «только нарезанном» файле её обычно нет."""
    try:
        with zipfile.ZipFile(path) as z:
            for n in z.namelist():
                if n.lower().startswith("3d/") and n.lower().endswith(".model"):
                    with z.open(n) as f:
                        tail = b""
                        while chunk := f.read(1 << 20):
                            if b"<triangle " in tail + chunk:
                                return True
                            tail = chunk[-16:]
    except (OSError, zipfile.BadZipFile):
        pass
    return False


def _norm_name(s: str) -> str:
    s = os.path.basename((s or "").replace("\\", "/")).lower()
    s = re.sub(r"(\.gcode)?\.3mf$|\.(gcode|gco|g|goo|ctb|pwmx|pm\w+|stl|obj|ply|off|glb|gltf)$", "", s)
    return re.sub(r"[\s_\-]+", "", s)


def _same_file(remote: str, reported: str) -> bool:
    """Принтер печатает то, что мы отправили? Он может обрезать длинное имя или дописать номер пластины."""
    a, b = sorted((_norm_name(remote), _norm_name(reported)), key=len)
    if not a:
        return False
    return a == b or (b.startswith(a) and (len(a) >= 24 or re.fullmatch(r"plate\d+", b[len(a):]) is not None))


def summarize_analysis(analysis: dict[str, Any], plate: int = 1) -> dict[str, Any]:
    """Сводка «время/материал» из сохранённого анализа файла библиотеки."""
    if not analysis:
        return {}
    kind = analysis.get("kind")
    if kind == "gcode":
        g = analysis.get("gcode", {})
        return {"time_s": g.get("time_s"), "material_g": g.get("filament_g"), "material_m": (g.get("filament_mm") or 0) / 1000}
    if kind == "3mf":
        plates = analysis.get("threemf", {}).get("plates", [])
        p = next((x for x in plates if x.get("index") == plate), plates[0] if plates else None)
        if p:
            return {"time_s": p.get("prediction_s"), "material_g": p.get("weight_g"), "gcode_md5": p.get("gcode_md5")}
    if kind == "resin":
        r = analysis.get("resin", {})
        return {"time_s": r.get("print_time_s"), "material_ml": r.get("volume_ml"), "material_g": r.get("weight_g")}
    if kind == "mesh":
        est = analysis.get("estimate", {})
        return {"time_s": est.get("time_s"), "material_g": est.get("filament_g") or est.get("resin_g"),
                "material_ml": est.get("resin_ml")}
    return {}
