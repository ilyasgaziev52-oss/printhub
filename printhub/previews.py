"""Карточки файлов на принтере: картинка, время, граммы — как в Bambu Studio.

Файлы на карте принтера бывают по 20–30 МБ, а картинка и сведения занимают в них несколько
килобайт. Поэтому файл не скачивается целиком: читаем только нужные куски (для .gcode.3mf —
оглавление ZIP в конце файла, slice_info.config и plate_N.png; для .gcode — начало и конец, где
слайсеры пишут картинку, время и граммы). Результат кладётся в кэш на диске.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import logging
import re
import zipfile
from pathlib import Path
from typing import Any, Callable, Optional

from .analysis.gcode import GcodeAnalyzer
from .analysis.threemf import parse_slice_info

log = logging.getLogger("printhub.previews")

Fetch = Callable[[int, int], bytes]          # (смещение, сколько байт) → байты
THUMB_PX = 256
HEAD, TAIL = 192 * 1024, 64 * 1024           # сколько читать из начала и конца .gcode


class RangeReader(io.RawIOBase):
    """Файл «только для чтения», который подкачивает куски по запросу (FTP REST, HTTP Range).
    Куски по BLOCK байт кэшируются: zipfile читает оглавление мелкими порциями."""
    BLOCK = 64 * 1024

    def __init__(self, size: int, fetch: Fetch):
        super().__init__()
        self.size, self.fetch, self.pos = size, fetch, 0
        self.blocks: dict[int, bytes] = {}
        self.fetched = 0                     # сколько байт реально скачано

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self.pos

    def seek(self, offset: int, whence: int = 0) -> int:
        base = {0: 0, 1: self.pos, 2: self.size}[whence]
        self.pos = max(0, min(self.size, base + offset))
        return self.pos

    def _block(self, i: int) -> bytes:
        if i not in self.blocks:
            off = i * self.BLOCK
            n = min(self.BLOCK, self.size - off)
            data = self.fetch(off, n) if n > 0 else b""
            self.fetched += len(data)
            self.blocks[i] = data
        return self.blocks[i]

    def _prefetch(self, start: int, end: int) -> None:
        """Недостающие блоки подряд — одним запросом (каждый запрос к FTP — новое соединение данных)."""
        i, last = start // self.BLOCK, (end - 1) // self.BLOCK
        while i <= last:
            if i in self.blocks:
                i += 1
                continue
            j = i
            while j + 1 <= last and j + 1 not in self.blocks:
                j += 1
            off = i * self.BLOCK
            n = min((j + 1) * self.BLOCK, self.size) - off
            data = self.fetch(off, n) if n > 0 else b""
            self.fetched += len(data)
            for k in range(i, j + 1):
                self.blocks[k] = data[(k - i) * self.BLOCK:(k - i + 1) * self.BLOCK]
            i = j + 1

    def read(self, n: int = -1) -> bytes:
        if n is None or n < 0:
            n = self.size - self.pos
        n = min(n, self.size - self.pos)
        if n > self.BLOCK:
            self._prefetch(self.pos, self.pos + n)
        out = bytearray()
        while n > 0:
            i, o = divmod(self.pos, self.BLOCK)
            b = self._block(i)[o:o + n]
            if not b:
                break
            out += b
            self.pos += len(b)
            n -= len(b)
        return bytes(out)

    def readinto(self, buf: Any) -> int:
        data = self.read(len(buf))
        buf[:len(data)] = data
        return len(data)


def _thumb(png: bytes) -> bytes:
    """Картинку — в квадрат THUMB_PX (меньше трафика в браузер, одинаковые карточки)."""
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(png))
        im.thumbnail((THUMB_PX, THUMB_PX))
        out = io.BytesIO()
        im.save(out, "PNG", optimize=True)
        return out.getvalue()
    except Exception:  # noqa: BLE001 — нет Pillow или картинка необычная: отдаём как есть
        return png


def preview_3mf(reader: RangeReader) -> dict[str, Any]:
    """Сведения и картинка нарезанного .gcode.3mf (Bambu Studio, OrcaSlicer)."""
    res: dict[str, Any] = {}
    with zipfile.ZipFile(reader) as z:
        names = {i.filename: i for i in z.infolist()}
        plate = 1
        if "Metadata/slice_info.config" in names:
            try:
                plates = parse_slice_info(z.read("Metadata/slice_info.config").decode("utf-8", "replace"))
            except Exception:  # noqa: BLE001
                plates = []
            if plates:
                p = plates[0]
                plate = p.index
                res.update(time_s=p.prediction_s, weight_g=p.weight_g, plate=p.index,
                           filaments=[{"type": f.type, "color": f.color, "g": f.used_g} for f in p.filaments],
                           objects=p.objects[:20])
        if res.get("time_s") is None:
            g = next((n for n in names if re.fullmatch(r"Metadata/plate_\d+\.gcode", n)), None)
            if g and names[g].file_size < 8 * 1024 * 1024:       # без slice_info — из заголовка G-code
                with z.open(g) as fh:
                    head = fh.read(HEAD).decode("utf-8", "replace")
                res.update(_gcode_info(head))
        # картинка: plate_N.png (512 px); если тяжёлая — уменьшенная, иначе любая из Metadata
        cands = [f"Metadata/plate_{plate}.png", f"Metadata/plate_{plate}_small.png",
                 *sorted(n for n in names if n.startswith("Metadata/") and n.endswith(".png") and "plate" in n)]
        cands = [c for c in dict.fromkeys(cands) if c in names]
        if cands:
            big = names[cands[0]].compress_size > 600 * 1024 and len(cands) > 1
            res["png"] = _thumb(z.read(cands[1] if big else cands[0]))
    return res


def _gcode_info(text: str) -> dict[str, Any]:
    ga = GcodeAnalyzer(simulate=False).analyze_stream(io.StringIO(text))
    out: dict[str, Any] = {"time_s": ga.time_s or None, "weight_g": ga.filament_g or None}
    if ga.thumbnail_png_b64 and ga.thumbnail_mime == "image/png":
        try:
            out["png"] = _thumb(base64.b64decode(ga.thumbnail_png_b64))
        except ValueError:
            pass
    return out


def preview_gcode(reader: RangeReader) -> dict[str, Any]:
    """Начало (картинка, у Bambu — и время с граммами) и конец (время и граммы у OrcaSlicer/Prusa/Cura)."""
    head = reader.read(HEAD)
    tail = b""
    if reader.size > HEAD:
        reader.seek(max(HEAD, reader.size - TAIL))
        tail = reader.read()
    text = head.decode("utf-8", "replace")
    if tail:
        text += "\n" + tail.decode("utf-8", "replace").split("\n", 1)[-1]     # первая строка хвоста — обрывок
    return _gcode_info(text)


def make_preview(name: str, size: int, fetch: Fetch) -> dict[str, Any]:
    """Сведения о файле по его кускам. Ключи: time_s, weight_g, filaments, objects, png (байты PNG)."""
    reader = RangeReader(size, fetch)
    low = name.lower()
    if low.endswith(".3mf"):
        res = preview_3mf(reader)
    elif low.endswith((".gcode", ".gco", ".g")):
        res = preview_gcode(reader)
    else:
        res = {}
    res["fetched"] = reader.fetched
    return res


class PreviewCache:
    """Кэш карточек на диске: <ключ>.json + <ключ>.png. Ключ — принтер, путь, размер и дата файла:
    изменился файл — карточка пересчитается."""

    def __init__(self, root: Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def key(printer_id: str, path: str, size: Optional[int], modified: Optional[float]) -> str:
        raw = f"{printer_id}|{path}|{size or 0}|{int(modified or 0)}"
        return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:20]

    def get(self, key: str) -> Optional[dict[str, Any]]:
        p = self.root / f"{key}.json"
        if not p.exists():
            return None
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except ValueError:
            return None

    def put(self, key: str, res: dict[str, Any]) -> dict[str, Any]:
        res = dict(res)
        png = res.pop("png", None)
        if png:
            (self.root / f"{key}.png").write_bytes(png)
        res["thumb"] = bool(png)
        res.pop("fetched", None)
        (self.root / f"{key}.json").write_text(json.dumps(res, ensure_ascii=False), encoding="utf-8")
        return res

    def png_path(self, key: str) -> Optional[Path]:
        if not re.fullmatch(r"[0-9a-f]{20}", key):
            return None
        p = self.root / f"{key}.png"
        return p if p.exists() else None
