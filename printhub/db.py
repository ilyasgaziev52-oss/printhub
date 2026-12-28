"""SQLite-хранилище: принтеры, настройки, материалы, библиотека файлов, история, очередь."""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Optional

from .models import PrinterConfig

SCHEMA = """
CREATE TABLE IF NOT EXISTS printers (
    id TEXT PRIMARY KEY,
    data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS printer_files (    -- что лежит в памяти принтеров (по последнему просмотру)
    printer_id TEXT NOT NULL,
    path TEXT NOT NULL,
    name TEXT NOT NULL,
    PRIMARY KEY (printer_id, path)
);
CREATE TABLE IF NOT EXISTS known_printers (   -- удалённые из списка: добавят снова — код вводить не придётся
    key TEXT PRIMARY KEY,
    data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS materials (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    technology TEXT NOT NULL DEFAULT 'fdm',
    type TEXT NOT NULL DEFAULT 'PLA',
    color TEXT DEFAULT '',
    price REAL DEFAULT 0,          -- за кг (FDM) или за литр (смола)
    density REAL DEFAULT 1.24,     -- г/см³
    diameter REAL DEFAULT 1.75,
    remaining_g REAL DEFAULT 1000,
    notes TEXT DEFAULT '',
    created_at REAL
);
CREATE TABLE IF NOT EXISTS library (
    id TEXT PRIMARY KEY,
    filename TEXT NOT NULL,
    stored_path TEXT NOT NULL,
    kind TEXT NOT NULL,            -- gcode / 3mf / mesh / resin / other
    technology TEXT DEFAULT '',
    size INTEGER,
    uploaded_at REAL,
    analysis TEXT,
    thumbnail TEXT,
    notes TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    printer_id TEXT,
    printer_name TEXT,
    filename TEXT,
    library_id TEXT,
    started_at REAL,
    ended_at REAL,
    status TEXT,                  -- printing / finished / cancelled / error
    duration_s REAL,
    material_g REAL,
    material_ml REAL,
    material_id INTEGER,
    cost REAL,
    notes TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS queue (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    printer_id TEXT,
    library_id TEXT NOT NULL,
    plate INTEGER DEFAULT 1,
    options TEXT DEFAULT '{}',
    status TEXT DEFAULT 'queued', -- queued / uploading / started / failed / done
    position REAL,
    auto_start INTEGER DEFAULT 0,
    message TEXT DEFAULT '',
    created_at REAL
);
"""

# появились позже таблицы jobs: пластина, задание очереди и что было известно при последней связи с принтером
JOB_COLUMNS = {"plate": "INTEGER DEFAULT 1", "queue_id": "INTEGER", "seen_at": "REAL", "eta_at": "REAL",
               "progress": "REAL", "result": "TEXT DEFAULT ''", "reason": "TEXT DEFAULT ''"}

# каталог: папка; из какой модели получен файл, что это (prepared — исправленная модель, sliced — нарезка),
# под какую модель принтера и с какими настройками
LIBRARY_COLUMNS = {"folder": "TEXT DEFAULT ''", "source_id": "TEXT DEFAULT ''", "role": "TEXT DEFAULT ''",
                   "for_model": "TEXT DEFAULT ''", "slice_key": "TEXT DEFAULT ''"}

DEFAULT_SETTINGS: dict[str, Any] = {
    "currency": "₸",
    "electricity_price": 6.0,          # за кВт·ч
    "labor_per_job": 0.0,
    "markup_pct": 0.0,
    "failure_pct": 5.0,                # запас на неудачные печати
    "depreciation_per_hour": 0.0,
    "telegram_token": "",
    "telegram_chat_id": "",
    "notify_events": ["finished", "error", "paused", "offline", "first_layer"],
    "slicer_path": "",
    "slicer_profiles_dir": "",
    "prusaslicer_path": "",
    "uvtools_path": "",
    "resin_profiles_dir": "",
    "auth_password": "",
    "discovery_subnet": "",            # например 192.168.1.0/24; пусто — автоопределение
    "camera_fps": 2,
    "auto_update": True,               # обновляться автоматически (установленная версия)
    "update_repo": "",                 # свой репозиторий GitHub с релизами (если пусто — из сборки)
    "update_url": "",                  # или адрес JSON-манифеста
    "cast_labor_per_hour": 0.0,        # производство из гипса: стоимость часа работы мастера
    "crm_url": "https://crm.rever.kz",  # REVER CRM, раздел «3D-печать»
    "crm_key": "",                     # ключ из CRM: Настройки → REVER 3D (пусто — связь выключена)
}


class Database:
    def __init__(self, path: str | Path):
        self.path = str(path)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(self.path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        with self._lock:
            self.conn.executescript(SCHEMA)
            for table, cols in (("jobs", JOB_COLUMNS), ("library", LIBRARY_COLUMNS)):
                have = {r["name"] for r in self.conn.execute(f"PRAGMA table_info({table})")}
                for col, typ in cols.items():         # базы прежних версий
                    if col not in have:
                        self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
            self.conn.commit()

    # ---------------------------------------------------------- утилиты
    def _exec(self, sql: str, args: tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            cur = self.conn.execute(sql, args)
            self.conn.commit()
            return cur

    def _all(self, sql: str, args: tuple = ()) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(r) for r in self.conn.execute(sql, args).fetchall()]

    def _one(self, sql: str, args: tuple = ()) -> Optional[dict[str, Any]]:
        with self._lock:
            r = self.conn.execute(sql, args).fetchone()
            return dict(r) if r else None

    def backup(self, folder: Path, keep: int = 14) -> Optional[Path]:
        """Копия базы за сегодня (одна в день, последние 14). Восстановить: закрыть программу и положить копию
        на место printhub.sqlite3."""
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / f"printhub-{time.strftime('%Y-%m-%d')}.sqlite3"
        if target.exists():
            return None
        part = target.with_suffix(".part")
        part.unlink(missing_ok=True)
        src, dst = sqlite3.connect(self.path), sqlite3.connect(part)   # своё соединение: не держать программу
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        os.replace(part, target)
        for old in sorted(folder.glob("printhub-*.sqlite3"))[:-keep]:
            old.unlink(missing_ok=True)
        return target

    # ---------------------------------------------------------- принтеры
    def list_printers(self) -> list[PrinterConfig]:
        out = []
        for r in self._all("SELECT data FROM printers ORDER BY rowid"):
            d = json.loads(r["data"])
            known = PrinterConfig.__dataclass_fields__.keys()
            out.append(PrinterConfig(**{k: v for k, v in d.items() if k in known}))
        return out

    def get_printer(self, pid: str) -> Optional[PrinterConfig]:
        for p in self.list_printers():
            if p.id == pid:
                return p
        return None

    def save_printer(self, cfg: PrinterConfig) -> None:
        self._exec("INSERT INTO printers(id, data) VALUES(?, ?) ON CONFLICT(id) DO UPDATE SET data=excluded.data",
                   (cfg.id, json.dumps(cfg.to_dict(), ensure_ascii=False)))

    @staticmethod
    def _known_keys(kind: str, serial: str, host: str) -> list[str]:
        return ([f"{kind}:{serial.upper()}"] if serial else []) + [f"{kind}@{host}"]

    def known_printer(self, kind: str, serial: str = "", host: str = "") -> dict[str, Any]:
        """Что помним о принтере, который уже был в списке (код доступа, ключ, имя, размеры)."""
        for k in self._known_keys(kind, serial or "", host or ""):
            r = self._one("SELECT data FROM known_printers WHERE key=?", (k,))
            if r:
                d = json.loads(r["data"])
                # по одному лишь адресу верим, только если серийные номера не спорят: адрес мог перейти другому
                if not (serial and d.get("serial") and serial.upper() != d["serial"].upper()):
                    return d
        return {}

    def delete_printer(self, pid: str) -> None:
        cfg = self.get_printer(pid)
        if cfg:
            for k in self._known_keys(cfg.kind, cfg.serial, cfg.host):
                self._exec("INSERT INTO known_printers(key, data) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET data=excluded.data",
                           (k, json.dumps(cfg.to_dict(), ensure_ascii=False)))
        self._exec("DELETE FROM printers WHERE id=?", (pid,))
        self._exec("DELETE FROM printer_files WHERE printer_id=?", (pid,))

    # ---------------------------------------------------------- настройки
    def get_settings(self) -> dict[str, Any]:
        s = dict(DEFAULT_SETTINGS)
        for r in self._all("SELECT key, value FROM settings"):
            try:
                s[r["key"]] = json.loads(r["value"])
            except ValueError:
                pass
        return s

    def update_settings(self, values: dict[str, Any]) -> dict[str, Any]:
        for k, v in values.items():
            if k in DEFAULT_SETTINGS:
                self._exec("INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                           (k, json.dumps(v, ensure_ascii=False)))
        return self.get_settings()

    # ---------------------------------------------------------- материалы
    def list_materials(self) -> list[dict[str, Any]]:
        return self._all("SELECT * FROM materials ORDER BY technology, type, name")

    def get_material(self, mid: int) -> Optional[dict[str, Any]]:
        return self._one("SELECT * FROM materials WHERE id=?", (mid,))

    def save_material(self, m: dict[str, Any]) -> dict[str, Any]:
        cols = ("name", "technology", "type", "color", "price", "density", "diameter", "remaining_g", "notes")
        vals = tuple(m.get(c) for c in cols)
        if m.get("id"):
            self._exec(f"UPDATE materials SET {', '.join(c + '=?' for c in cols)} WHERE id=?", vals + (m["id"],))
            mid = int(m["id"])
        else:
            cur = self._exec(f"INSERT INTO materials({', '.join(cols)}, created_at) VALUES({', '.join('?' * len(cols))}, ?)",
                             vals + (time.time(),))
            mid = int(cur.lastrowid)
        return self.get_material(mid) or {}

    def consume_material(self, mid: int, grams: float) -> None:
        self._exec("UPDATE materials SET remaining_g = MAX(remaining_g - ?, 0) WHERE id=?", (grams, mid))

    def delete_material(self, mid: int) -> None:
        self._exec("DELETE FROM materials WHERE id=?", (mid,))

    def seed_materials(self) -> None:
        if self._one("SELECT id FROM materials LIMIT 1"):
            return
        for m in (
            {"name": "PLA базовый", "technology": "fdm", "type": "PLA", "color": "#f2f2f2", "price": 1500, "density": 1.24, "diameter": 1.75, "remaining_g": 1000},
            {"name": "PETG", "technology": "fdm", "type": "PETG", "color": "#3a7bd5", "price": 1700, "density": 1.27, "diameter": 1.75, "remaining_g": 1000},
            {"name": "ABS", "technology": "fdm", "type": "ABS", "color": "#222222", "price": 1600, "density": 1.04, "diameter": 1.75, "remaining_g": 1000},
            {"name": "Смола стандартная", "technology": "resin", "type": "Standard", "color": "#9aa0a6", "price": 3500, "density": 1.10, "diameter": 0, "remaining_g": 1000},
            {"name": "Смола ABS-like", "technology": "resin", "type": "ABS-like", "color": "#5f6368", "price": 4500, "density": 1.12, "diameter": 0, "remaining_g": 1000},
        ):
            self.save_material(m)

    # ---------------------------------------------------------- библиотека
    def add_library_item(self, item: dict[str, Any]) -> None:
        self._exec("INSERT OR REPLACE INTO library(id, filename, stored_path, kind, technology, size, uploaded_at, analysis, "
                   "thumbnail, notes, folder, source_id, role, for_model, slice_key) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   (item["id"], item["filename"], item["stored_path"], item["kind"], item.get("technology", ""),
                    item.get("size"), item.get("uploaded_at", time.time()),
                    json.dumps(item.get("analysis") or {}, ensure_ascii=False), item.get("thumbnail", ""),
                    item.get("notes", ""), *(item.get(c) or "" for c in LIBRARY_COLUMNS)))

    def update_library_item(self, lid: str, **fields: Any) -> None:
        cols = [c for c in fields if c in ("filename", "stored_path", *LIBRARY_COLUMNS)]
        if cols:
            self._exec(f"UPDATE library SET {', '.join(c + '=?' for c in cols)} WHERE id=?",
                       tuple(fields[c] for c in cols) + (lid,))

    def library_versions(self, source_id: str) -> list[dict[str, Any]]:
        """Файлы, полученные из этой модели (исправленные копии и нарезки), новые — первыми."""
        rows = self._all("SELECT id, filename, stored_path, kind, role, for_model, slice_key, size, uploaded_at FROM library "
                         "WHERE source_id=? ORDER BY uploaded_at DESC", (source_id,))
        return [r for r in rows if Path(r["stored_path"]).is_file()]

    def update_library_analysis(self, lid: str, analysis: dict[str, Any], thumbnail: Optional[str] = None) -> None:
        if thumbnail is None:
            self._exec("UPDATE library SET analysis=? WHERE id=?", (json.dumps(analysis, ensure_ascii=False), lid))
        else:
            self._exec("UPDATE library SET analysis=?, thumbnail=? WHERE id=?",
                       (json.dumps(analysis, ensure_ascii=False), thumbnail, lid))

    def list_library(self) -> list[dict[str, Any]]:
        rows = self._all("SELECT id, filename, kind, technology, size, uploaded_at, analysis, notes, folder, source_id, role, for_model, "
                         "length(thumbnail) > 0 AS has_thumb FROM library ORDER BY uploaded_at DESC")
        for r in rows:
            r["analysis"] = json.loads(r["analysis"] or "{}")
        return rows

    def library_thumb_sizes(self) -> dict[str, int]:
        """Размер миниатюры каждого файла — по нему CRM понимает, что картинка сменилась."""
        return {r["id"]: int(r["n"] or 0) for r in self._all("SELECT id, length(thumbnail) AS n FROM library")}

    def get_library_item(self, lid: str, with_thumb: bool = False) -> Optional[dict[str, Any]]:
        r = self._one("SELECT * FROM library WHERE id=?", (lid,))
        if r:
            r["analysis"] = json.loads(r["analysis"] or "{}")
            if not with_thumb:
                r.pop("thumbnail", None)
        return r

    def delete_library_item(self, lid: str) -> Optional[dict[str, Any]]:
        r = self.get_library_item(lid)
        self._exec("DELETE FROM library WHERE id=?", (lid,))
        return r

    # ---------------------------------------------------------- файлы на принтерах
    def printer_files(self) -> dict[str, set[str]]:
        """{принтер: имена файлов в его памяти}."""
        out: dict[str, set[str]] = {}
        for r in self._all("SELECT printer_id, name FROM printer_files"):
            out.setdefault(r["printer_id"], set()).add(r["name"])
        return out

    def set_printer_files(self, pid: str, files: list[tuple[str, str]]) -> bool:
        """Полный список (путь, имя) с принтера. True — список изменился."""
        with self._lock:
            old = {(r["path"], r["name"]) for r in self._all("SELECT path, name FROM printer_files WHERE printer_id=?", (pid,))}
            if old == set(files):
                return False
            self.conn.execute("DELETE FROM printer_files WHERE printer_id=?", (pid,))
            self.conn.executemany("INSERT OR REPLACE INTO printer_files(printer_id, path, name) VALUES(?,?,?)",
                                  [(pid, p, n) for p, n in files])
            self.conn.commit()
            return True

    def add_printer_file(self, pid: str, path: str, name: str) -> None:
        self._exec("INSERT OR REPLACE INTO printer_files(printer_id, path, name) VALUES(?,?,?)", (pid, path, name))

    def drop_printer_file(self, pid: str, path: str) -> None:
        self._exec("DELETE FROM printer_files WHERE printer_id=? AND path=?", (pid, path))

    # ---------------------------------------------------------- история
    def start_job(self, printer_id: str, printer_name: str, filename: str, library_id: str = "",
                  material_id: Optional[int] = None, plate: int = 1, queue_id: Optional[int] = None,
                  started_at: Optional[float] = None) -> int:
        cur = self._exec("INSERT INTO jobs(printer_id, printer_name, filename, library_id, started_at, status, material_id, "
                         "plate, queue_id) VALUES(?,?,?,?,?,?,?,?,?)",
                         (printer_id, printer_name, filename, library_id, started_at or time.time(), "printing",
                          material_id, plate, queue_id))
        return int(cur.lastrowid)

    def job_seen(self, printer_id: str, eta_at: Optional[float], progress: Optional[float]) -> None:
        """Принтер на связи и печатает: запомнить, когда ждать конца (пригодится, если связь пропадёт)."""
        self._exec("UPDATE jobs SET seen_at=?, eta_at=?, progress=? WHERE printer_id=? AND status='printing'",
                   (time.time(), eta_at, progress, printer_id))

    def set_job_usage(self, job_id: int, material_g: Optional[float], cost: Optional[float],
                      material_id: Optional[int]) -> None:
        self._exec("UPDATE jobs SET material_g=?, cost=?, material_id=COALESCE(material_id, ?) WHERE id=?",
                   (material_g, cost, material_id, job_id))

    def finish_job(self, job_id: int, status: str, duration_s: Optional[float] = None,
                   material_g: Optional[float] = None, material_ml: Optional[float] = None,
                   cost: Optional[float] = None) -> None:
        job = self._one("SELECT * FROM jobs WHERE id=?", (job_id,))
        if not job:
            return
        now = time.time()
        dur = duration_s if duration_s is not None else now - (job["started_at"] or now)
        if duration_s is not None and job["started_at"]:
            now = min(now, job["started_at"] + duration_s)
        self._exec("UPDATE jobs SET ended_at=?, status=?, duration_s=?, material_g=COALESCE(?, material_g), "
                   "material_ml=COALESCE(?, material_ml), cost=COALESCE(?, cost) WHERE id=?",
                   (now, status, dur, material_g, material_ml, cost, job_id))

    def open_job(self, printer_id: str) -> Optional[dict[str, Any]]:
        return self._one("SELECT * FROM jobs WHERE printer_id=? AND status='printing' ORDER BY id DESC LIMIT 1",
                         (printer_id,))

    def list_jobs(self, limit: int = 200, printer_id: Optional[str] = None) -> list[dict[str, Any]]:
        if printer_id:
            return self._all("SELECT * FROM jobs WHERE printer_id=? ORDER BY id DESC LIMIT ?", (printer_id, limit))
        return self._all("SELECT * FROM jobs ORDER BY id DESC LIMIT ?", (limit,))

    def last_job(self, printer_id: str, within_s: float = 86400.0) -> Optional[dict[str, Any]]:
        """Последняя печать на принтере, если она закончилась недавно."""
        j = self._one("SELECT id, filename, status, ended_at, result, reason FROM jobs WHERE printer_id=? ORDER BY id DESC LIMIT 1", (printer_id,))
        return j if j and j["ended_at"] and time.time() - j["ended_at"] < within_s and j["status"] in ("finished", "error", "cancelled") else None

    def rate_job(self, job_id: int, result: str, reason: str) -> bool:
        return self._exec("UPDATE jobs SET result=?, reason=? WHERE id=? AND status!='printing'", (result, reason, job_id)).rowcount > 0

    def last_verdict(self, library_ids: list[str], printer_ids: list[str]) -> Optional[dict[str, Any]]:
        """Чем кончилась последняя оценённая печать этой модели на этих принтерах."""
        if not library_ids or not printer_ids:
            return None
        q = lambda v: ",".join("?" * len(v))
        return self._one(f"SELECT result, reason, ended_at FROM jobs WHERE result!='' AND library_id IN ({q(library_ids)}) "
                         f"AND printer_id IN ({q(printer_ids)}) ORDER BY id DESC LIMIT 1", (*library_ids, *printer_ids))

    def stats(self) -> dict[str, Any]:
        per_printer = self._all(
            "SELECT printer_id, printer_name, COUNT(*) AS jobs, "
            "SUM(CASE WHEN status='finished' AND COALESCE(result,'')!='bad' THEN 1 ELSE 0 END) AS finished, "
            "SUM(CASE WHEN status IN ('error','cancelled') OR result='bad' THEN 1 ELSE 0 END) AS failed, "
            "COALESCE(SUM(duration_s),0) AS hours_s, COALESCE(SUM(material_g),0) AS material_g, "
            "COALESCE(SUM(material_ml),0) AS material_ml, COALESCE(SUM(cost),0) AS cost "
            "FROM jobs GROUP BY printer_id ORDER BY jobs DESC")
        total = self._one(
            "SELECT COUNT(*) AS jobs, SUM(CASE WHEN status='finished' AND COALESCE(result,'')!='bad' THEN 1 ELSE 0 END) AS finished, "
            "COALESCE(SUM(duration_s),0) AS hours_s, COALESCE(SUM(material_g),0) AS material_g, "
            "COALESCE(SUM(material_ml),0) AS material_ml, COALESCE(SUM(cost),0) AS cost FROM jobs") or {}
        bad = self._all("SELECT printer_name, reason, COUNT(*) AS n FROM jobs WHERE result='bad' GROUP BY printer_name, reason ORDER BY n DESC")
        return {"total": total, "per_printer": per_printer, "bad": bad}

    # ---------------------------------------------------------- очередь
    def list_queue(self, include_done: bool = False) -> list[dict[str, Any]]:
        sql = "SELECT * FROM queue" + ("" if include_done else " WHERE status NOT IN ('done')") + " ORDER BY position, id"
        rows = self._all(sql)
        for r in rows:
            r["options"] = json.loads(r["options"] or "{}")
            r["auto_start"] = bool(r["auto_start"])
        return rows

    def add_queue(self, library_id: str, printer_id: Optional[str], plate: int = 1,
                  options: Optional[dict[str, Any]] = None, auto_start: bool = False) -> int:
        pos = (self._one("SELECT MAX(position) AS p FROM queue") or {}).get("p") or 0
        cur = self._exec("INSERT INTO queue(printer_id, library_id, plate, options, status, position, auto_start, created_at) "
                         "VALUES(?,?,?,?,?,?,?,?)",
                         (printer_id, library_id, plate, json.dumps(options or {}), "queued", pos + 1,
                          1 if auto_start else 0, time.time()))
        return int(cur.lastrowid)

    def update_queue(self, qid: int, **fields: Any) -> None:
        if not fields:
            return
        if "options" in fields:
            fields["options"] = json.dumps(fields["options"])
        if "auto_start" in fields:
            fields["auto_start"] = 1 if fields["auto_start"] else 0
        cols = ", ".join(f"{k}=?" for k in fields)
        self._exec(f"UPDATE queue SET {cols} WHERE id=?", tuple(fields.values()) + (qid,))

    def recover_queue(self) -> None:
        """После перезапуска: отправка оборвалась — в «ошибку» (сама печать не начнётся), отпечатанное — убрать."""
        self._exec("UPDATE queue SET status='failed', message='Программа перезапустилась во время отправки — "
                   "проверьте принтер и запустите ещё раз' WHERE status IN ('uploading', 'uploaded')")
        self._exec("UPDATE queue SET status='done' WHERE status='started' AND printer_id NOT IN "
                   "(SELECT printer_id FROM jobs WHERE status='printing')")

    def delete_queue(self, qid: int) -> None:
        self._exec("DELETE FROM queue WHERE id=?", (qid,))
