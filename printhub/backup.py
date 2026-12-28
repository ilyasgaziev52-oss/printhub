"""Перенос REVER 3D на другой компьютер (например, с офисного ПК на Mac mini).

Копия — zip: база (принтеры с кодами доступа, настройки, история, изделия и формы) и каталог файлов.
Картинки карточек и временные файлы не входят: они пересоздаются сами.

Восстановление в два шага, чтобы не подменять базу у работающей программы:
1. POST /api/backup/restore распаковывает копию в data/restore_pending/ и перезапускает программу;
2. при запуске apply_pending_restore() откладывает текущие данные в data/before-restore-<время>/
   и ставит на их место данные из копии. Пути файлов каталога с другого компьютера (C:\\Users\\…)
   поправляет fix_moved_paths() — он же срабатывает и при любом другом переносе папки данных.
"""
from __future__ import annotations

import io
import json
import logging
import os
import platform
import re
import shutil
import sqlite3
import time
import zipfile
from pathlib import Path
from typing import Any, Iterator

from . import __version__

log = logging.getLogger("printhub.backup")

MANIFEST = "rever3d-backup.json"
DB_NAME = "printhub.sqlite3"
PENDING = "restore_pending"
# пути программ с другого компьютера: если их здесь нет — пусть ищутся сами
FOREIGN_PATH_SETTINGS = ("slicer_path", "slicer_profiles_dir", "prusaslicer_path", "uvtools_path", "resin_profiles_dir")


class _Sink(io.RawIOBase):
    """Поток без перемотки для zipfile: накопленное забирается кусками и сразу уходит в ответ."""

    def __init__(self) -> None:
        self.buf = bytearray()
        self.pos = 0

    def writable(self) -> bool:
        return True

    def write(self, b: Any) -> int:
        self.buf += b
        self.pos += len(b)
        return len(b)

    def tell(self) -> int:
        return self.pos

    def take(self) -> Iterator[bytes]:
        if self.buf:
            out, self.buf = bytes(self.buf), bytearray()
            yield out


def iter_backup(db_path: Path, data_dir: Path) -> Iterator[bytes]:
    """Копия данных кусками (для StreamingResponse): каталог может весить гигабайты — в памяти не держим."""
    data_dir = Path(data_dir)
    sink = _Sink()
    snap = data_dir / f"backup-{os.getpid()}.sqlite3"
    src = sqlite3.connect(str(db_path))
    try:
        dst = sqlite3.connect(str(snap))
        with dst:
            src.backup(dst)            # согласованный снимок, даже если программа пишет в базу
        dst.close()
    finally:
        src.close()
    files = sorted(p for p in (data_dir / "library").rglob("*") if p.is_file()) if (data_dir / "library").is_dir() else []
    try:
        with zipfile.ZipFile(sink, "w", zipfile.ZIP_DEFLATED, allowZip64=True, compresslevel=1) as z:
            z.writestr(MANIFEST, json.dumps({
                "app": "REVER 3D", "version": __version__, "created": time.time(),
                "from": platform.node(), "platform": platform.system(), "files": len(files),
            }, ensure_ascii=False))
            for path, arc in [(snap, DB_NAME)] + [(p, "library/" + p.relative_to(data_dir / "library").as_posix()) for p in files]:
                with open(path, "rb") as src_f, z.open(arc, "w", force_zip64=True) as dst_f:
                    while chunk := src_f.read(1 << 20):
                        dst_f.write(chunk)
                        yield from sink.take()
                yield from sink.take()
        yield from sink.take()
    finally:
        snap.unlink(missing_ok=True)


def stage_restore(zip_path: Path, data_dir: Path) -> dict[str, Any]:
    """Проверить копию и распаковать её в data/restore_pending/. Применится при следующем запуске."""
    data_dir = Path(data_dir)
    pending = data_dir / PENDING
    shutil.rmtree(pending, ignore_errors=True)
    try:
        z = zipfile.ZipFile(zip_path)
    except zipfile.BadZipFile as e:
        raise ValueError("Это не копия REVER 3D (файл не zip)") from e
    with z:
        names = set(z.namelist())
        if MANIFEST not in names or DB_NAME not in names:
            raise ValueError("Это не копия REVER 3D: нет базы или описания копии")
        info = json.loads(z.read(MANIFEST) or b"{}")
        pending.mkdir(parents=True)
        root = pending.resolve()
        n = 0
        for m in z.infolist():
            name = m.filename
            if m.is_dir() or name == MANIFEST:
                continue
            if not (name == DB_NAME or name.startswith("library/")):
                continue
            target = (pending / name).resolve()
            if root not in target.parents:          # «../» в имени — мимо папки не пишем
                raise ValueError(f"Подозрительное имя в копии: {name}")
            target.parent.mkdir(parents=True, exist_ok=True)
            with z.open(m) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst, 1 << 20)
            n += 1
    try:                                            # база из копии должна открываться
        c = sqlite3.connect(str(pending / DB_NAME))
        c.execute("SELECT count(*) FROM printers").fetchone()
        c.close()
    except sqlite3.Error as e:
        shutil.rmtree(pending, ignore_errors=True)
        raise ValueError(f"База в копии повреждена: {e}") from e
    (pending / MANIFEST).write_text(json.dumps(info, ensure_ascii=False), encoding="utf-8")
    return {**info, "restored_files": n}


def apply_pending_restore(data_dir: Path) -> bool:
    """При запуске: данные из копии — на место текущих (текущие откладываются, не удаляются)."""
    data_dir = Path(data_dir)
    pending = data_dir / PENDING
    if not (pending / DB_NAME).is_file():
        return False
    keep = data_dir / time.strftime("before-restore-%Y%m%d-%H%M%S")
    keep.mkdir(parents=True, exist_ok=True)
    for name in (DB_NAME, DB_NAME + "-wal", DB_NAME + "-shm", "library", "previews"):
        if (data_dir / name).exists():
            shutil.move(str(data_dir / name), str(keep / name))
    shutil.move(str(pending / DB_NAME), str(data_dir / DB_NAME))
    if (pending / "library").is_dir():
        shutil.move(str(pending / "library"), str(data_dir / "library"))
    shutil.rmtree(pending, ignore_errors=True)
    log.info("данные восстановлены из копии, прежние отложены в %s", keep)
    return True


def fix_moved_paths(db: Any, library_dir: Path) -> int:
    """После переноса: пути файлов каталога — в эту папку; пути программ с другого компьютера — сбросить."""
    library_dir = Path(library_dir)
    fixed = 0
    for r in db._all("SELECT id, filename, stored_path FROM library"):
        sp = str(r["stored_path"] or "")
        if sp and os.path.exists(sp):
            continue
        base = re.split(r"[\\/]", sp)[-1] if sp else (r["filename"] or "")
        for cand in (library_dir / r["id"] / base, library_dir / r["id"] / (r["filename"] or "")):
            if base and cand.is_file():
                db._exec("UPDATE library SET stored_path=? WHERE id=?", (str(cand), r["id"]))
                fixed += 1
                break
    s = db.get_settings()
    stale = {k: "" for k in FOREIGN_PATH_SETTINGS if s.get(k) and not os.path.exists(str(s[k]))}
    if stale:
        db.update_settings(stale)
    if fixed or stale:
        log.info("после переноса поправлено путей каталога: %d, сброшено путей программ: %s", fixed, ", ".join(stale) or "—")
    return fixed
