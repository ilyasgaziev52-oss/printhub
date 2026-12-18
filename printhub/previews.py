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
import os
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


class _Stream:
    """Чтение потока по порядку с бюджетом байт (сервер без докачки: файл читается только с начала)."""

    def __init__(self, read: Callable[[int], bytes], budget: int):
        self._read, self.budget, self.total = read, budget, 0
        self._back = b""                                         # прочитано лишнее — вернуть в поток

    def unread(self, data: bytes) -> None:
        self._back = data + self._back
        self.total -= len(data)

    def some(self, n: int) -> bytes:
        """До n байт (меньше — только в конце файла)."""
        if self._back:
            out, self._back = self._back[:n], self._back[n:]
            self.total += len(out)
            return out
        chunk = self._read(n)
        self.total += len(chunk)
        if self.total > self.budget:
            raise _Budget()
        return chunk

    def exact(self, n: int) -> bytes:
        out = bytearray()
        while len(out) < n:
            chunk = self.some(min(n - len(out), 1 << 16))
            if not chunk:
                raise EOFError("файл кончился")
            out += chunk
        return bytes(out)

    def skip(self, n: int) -> None:
        while n > 0:
            n -= len(self.exact(min(n, 1 << 16)))


class _Budget(Exception):
    pass


def preview_3mf_stream(read: Callable[[int], bytes], budget: int = 24 << 20) -> dict[str, Any]:
    """.gcode.3mf с начала, запись за записью (заголовки ZIP), пока не найдутся картинка и время/граммы
    (slice_info.config или заголовок G-кода). Читаем не больше budget байт."""
    import struct
    import zlib
    st = _Stream(read, budget)
    res: dict[str, Any] = {}
    pngs: dict[str, bytes] = {}

    def done() -> bool:
        return bool(pngs) and res.get("time_s") is not None

    try:
        while not done():
            hdr = st.exact(30)
            if hdr[:4] != b"PK\x03\x04":
                break                                           # дальше оглавление — записи кончились
            flags, method = struct.unpack("<HH", hdr[6:10])
            csize, usize, nlen, xlen = struct.unpack("<IIHH", hdr[18:30])
            name = st.exact(nlen).decode("utf-8", "replace")
            extra = st.exact(xlen)
            if 0xFFFFFFFF in (csize, usize):                     # zip64: размеры — в доп. поле 0x0001
                i = 0
                while i + 4 <= len(extra):
                    tag, ln = struct.unpack("<HH", extra[i:i + 4])
                    if tag == 1:
                        vals = list(struct.unpack(f"<{ln // 8}Q", extra[i + 4:i + 4 + ln - ln % 8]))
                        if usize == 0xFFFFFFFF and vals:
                            usize = vals.pop(0)
                        if csize == 0xFFFFFFFF and vals:
                            csize = vals.pop(0)
                    i += 4 + ln
            is_png = re.fullmatch(r"Metadata/plate_\d+(_small)?\.png", name) is not None
            is_info = name == "Metadata/slice_info.config"
            is_gcode = re.fullmatch(r"Metadata/plate_\d+\.gcode", name) is not None
            if flags & 8:                                        # размер неизвестен — только для deflate
                if method != 8:
                    break
                d = zlib.decompressobj(-15)
                data = bytearray()
                while not d.eof:
                    chunk = st.some(1 << 14)
                    if not chunk:
                        raise EOFError("файл кончился")
                    out = d.decompress(chunk)
                    if is_png or is_info or (is_gcode and len(data) < HEAD):
                        data += out
                st.unread(d.unused_data)
                sig = st.exact(4)                                # дескриптор: [подпись] crc, размеры
                st.exact(12 if sig == b"PK\x07\x08" else 8)
                if is_gcode:
                    if res.get("time_s") is None:
                        res.update({k: v for k, v in _gcode_info(bytes(data[:HEAD]).decode("utf-8", "replace")).items()
                                    if v is not None})
                    continue
                if not (is_png or is_info):
                    continue
                payload = bytes(data)
            elif is_png or is_info:
                raw = st.exact(csize)
                payload = zlib.decompress(raw, -15) if method == 8 else raw
            elif is_gcode and res.get("time_s") is None:         # время и граммы — из заголовка G-кода
                d = zlib.decompressobj(-15) if method == 8 else None
                head, left = bytearray(), csize
                while left > 0 and len(head) < HEAD:
                    chunk = st.exact(min(left, 1 << 16))
                    left -= len(chunk)
                    head += d.decompress(chunk) if d else chunk
                res.update({k: v for k, v in _gcode_info(head.decode("utf-8", "replace")).items() if v is not None})
                if not done():
                    st.skip(left)
                continue
            else:
                st.skip(csize)
                continue
            if is_png:
                pngs[name] = payload
            elif is_info:
                try:
                    plates = parse_slice_info(payload.decode("utf-8", "replace"))
                except Exception:  # noqa: BLE001
                    plates = []
                if plates:
                    p = plates[0]
                    res.update(time_s=p.prediction_s, weight_g=p.weight_g, plate=p.index,
                               filaments=[{"type": f.type, "color": f.color, "g": f.used_g} for f in p.filaments],
                               objects=p.objects[:20])
    except (_Budget, EOFError):
        if not done():
            res["incomplete"] = True                             # дочитать не дали - в кэш не класть
    if pngs:
        big = sorted(pngs, key=lambda n: ("_small" in n, n))[0]
        res["png"] = _thumb(pngs[big])
    elif "png" in res and not res["png"]:
        res.pop("png")
    res["fetched"] = st.total
    return res


def preview_gcode_stream(read: Callable[[int], bytes]) -> dict[str, Any]:
    """.gcode с начала: картинка, а у Bambu и OrcaSlicer — время и граммы в заголовке."""
    st = _Stream(read, HEAD + 1)
    head = bytearray()
    try:
        while len(head) < HEAD:
            head += st.exact(min(1 << 16, HEAD - len(head)))
    except (_Budget, EOFError):
        pass
    res = _gcode_info(head.decode("utf-8", "replace"))
    res["fetched"] = st.total
    return res


STREAM_3MF_MAX = 400 << 20     # .gcode.3mf читаем подряд целиком, если он не больше этого


def make_preview_stream(name: str, read: Callable[[int], bytes], size: Optional[int] = None) -> dict[str, Any]:
    """Как make_preview, но файл читается только с начала (сервер не умеет отдавать кусок с середины).
    В .gcode.3mf от Bambu Studio картинка и slice_info лежат в конце, после моделей и G-кода, -
    поэтому такой файл при известном размере дочитываем до конца."""
    low = name.lower()
    if low.endswith(".3mf"):
        budget = (size + (1 << 16)) if size and size <= STREAM_3MF_MAX else 24 << 20
        return preview_3mf_stream(read, max(budget, 24 << 20))
    if low.endswith((".gcode", ".gco", ".g")):
        return preview_gcode_stream(read)
    return {}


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


def stem_plate(name: str) -> tuple[str, int]:
    """«Основа» имени и номер стола: A_plate_2.gcode → (a, 2); A.gcode.gcode.3mf → (a, 0)."""
    n = os.path.basename(name).lower()
    n = re.sub(r"(\.gcode)*\.3mf$", "", n)
    m = re.fullmatch(r"(.+?)_plate_(\d+)\.gcode", n)
    if m:
        return m.group(1), int(m.group(2))
    return re.sub(r"(\.gcode)+$", "", n), 0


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

    def _alias(self, printer_id: str, stem: str) -> Path:
        return self.root / ("alias_" + hashlib.sha1(f"{printer_id}|{stem}".encode()).hexdigest()[:20] + ".json")

    def remember_3mf(self, printer_id: str, name: str, key: str, plate: Optional[int]) -> None:
        """Картинка .gcode.3mf пригодится его plate_N.gcode из /cache (там картинки нет)."""
        stem, _ = stem_plate(name)
        self._alias(printer_id, stem).write_text(json.dumps({"key": key, "plate": plate or 1}), encoding="utf-8")

    def png_for_plate(self, printer_id: str, name: str) -> Optional[str]:
        stem, plate = stem_plate(name)
        if not plate:
            return None
        try:
            d = json.loads(self._alias(printer_id, stem).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return d["key"] if d.get("plate") == plate and self.png_path(d.get("key", "")) else None

    def png_path(self, key: str) -> Optional[Path]:
        if not re.fullmatch(r"[0-9a-f]{20}", key):
            return None
        p = self.root / f"{key}.png"
        return p if p.exists() else None
