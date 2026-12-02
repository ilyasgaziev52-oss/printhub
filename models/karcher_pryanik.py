"""Пряник «Kärcher 2027» — макет печати на круглом прянике (по образцу Ø 10 см, здесь Ø 70 мм).

Выход:
  Pryanik_Karcher_2027_D70.pdf        стр. 1 — чистый макет 1:1 (70×70 мм, CMYK, текст в кривых),
                                      стр. 2 — технический лист A4 (обрез, безопасная зона, цвета, ×2)
  Pryanik_Karcher_2027_D70_600dpi.png тот же макет растром 600 dpi с прозрачным фоном
  Pryanik_Karcher_2027_preview.png    как будет выглядеть на прянике (для согласования)

Надпись KÄRCHER набрана шрифтом Inter Black — это заглушка на месте логотипа: перед печатью
её стоит заменить официальным векторным логотипом из фирменных материалов.

Запуск:  python models/karcher_pryanik.py [папка]
Нужны: reportlab, fonttools, uharfbuzz, pymupdf, pillow.
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

import uharfbuzz as hb
from fontTools.pens.basePen import BasePen
from fontTools.pens.boundsPen import BoundsPen
from fontTools.pens.transformPen import TransformPen
from fontTools.ttLib import TTFont
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont as RLTTFont
from reportlab.pdfgen import canvas as rl_canvas
from reportlab.pdfgen.canvas import FILL_NON_ZERO

FONT_DIR = Path("/usr/share/fonts/opentype/inter")
WORD_FONT = FONT_DIR / "Inter-Black.otf"
YEAR_FONT = FONT_DIR / "Inter-Bold.otf"
SHEET_FONT = Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")
SHEET_FONT_B = Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")

D = 70.0             # диаметр пряника / поля печати, мм
R = D / 2
SAFE = 4.0           # от края до надписей, мм

# Цвета CMYK (0..1)
BLACK = (0, 0, 0, 1)
YELLOW = (0, 0.07, 1, 0)        # жёлтый Kärcher ≈ #FFED00
YEAR = (0, 0, 0, 0.85)
FLAKE_GREY = (0, 0, 0, 0.32)
FLAKE_YELLOW = (0, 0.10, 1, 0)

# Раскладка по образцу (мм от центра круга, ось Y вверх)
WORD_W = 52.0        # ширина надписи
WORD_CAP = 7.4       # высота прописных
WORD_BASE = 1.4      # базовая линия надписи
BAR_H = 3.0          # жёлтая полоса под надписью
BAR_GAP = 1.6
YEAR_CAP = 5.0
YEAR_GAP = 3.4
FLAKES = [((-15.0, 21.5), 3.6, FLAKE_GREY),
          ((15.0, 22.0), 3.6, FLAKE_YELLOW),
          ((1.5, -23.0), 3.4, FLAKE_GREY)]


# ---------------------------------------------------------------- текст в кривые
class CanvasPathPen(BasePen):
    """Контуры глифа → путь reportlab (кубические кривые; квадратичные BasePen переводит сам)."""

    def __init__(self, glyphset, path):
        super().__init__(glyphset)
        self.p = path

    def _moveTo(self, pt):
        self.p.moveTo(*pt)

    def _lineTo(self, pt):
        self.p.lineTo(*pt)

    def _curveToOne(self, p1, p2, p3):
        self.p.curveTo(*p1, *p2, *p3)

    def _closePath(self):
        self.p.close()

    _endPath = _closePath


class Line:
    """Строка, набранная HarfBuzz (кернинг, лигатуры) с разрядкой tracking (доля em)."""

    def __init__(self, text: str, font_path: Path, tracking: float = 0.0):
        self.font = TTFont(str(font_path))
        self.gs = self.font.getGlyphSet()
        self.upem = self.font["head"].unitsPerEm
        blob = hb.Blob.from_file_path(str(font_path))
        hbfont = hb.Font(hb.Face(blob))
        buf = hb.Buffer()
        buf.add_str(text)
        buf.guess_segment_properties()
        hb.shape(hbfont, buf, {"kern": True, "liga": True})
        order = self.font.getGlyphOrder()
        self.glyphs = []
        x = 0.0
        for info, pos in zip(buf.glyph_infos, buf.glyph_positions):
            self.glyphs.append((order[info.codepoint], x + pos.x_offset, pos.y_offset))
            x += pos.x_advance + tracking * self.upem
        b = BoundsPen(self.gs)
        for name, gx, gy in self.glyphs:
            self.gs[name].draw(TransformPen(b, (1, 0, 0, 1, gx, gy)))
        self.bounds = b.bounds  # xmin, ymin, xmax, ymax в единицах шрифта
        self.cap = self.font["OS/2"].sCapHeight

    def draw(self, c, x0: float, base: float, cap_h: float, width: float | None = None):
        """Рисует строку: левый край по контуру = x0, базовая линия = base (мм); высота прописных cap_h.
        width — растянуть/сжать по ширине до точного размера."""
        s = cap_h / self.cap
        xmin, _, xmax, _ = self.bounds
        sx = s if width is None else width / (xmax - xmin)
        p = c.beginPath()
        pen = CanvasPathPen(self.gs, p)
        for name, gx, gy in self.glyphs:
            t = (sx, 0, 0, s, x0 + (gx - xmin) * sx, base + gy * s)
            self.gs[name].draw(TransformPen(pen, t))
        c.drawPath(p, stroke=0, fill=1, fillMode=FILL_NON_ZERO)
        return (xmax - xmin) * sx

    def width(self, cap_h: float) -> float:
        return (self.bounds[2] - self.bounds[0]) * cap_h / self.cap


# ---------------------------------------------------------------- снежинка
def snowflake(c, cx: float, cy: float, r: float, color, lw: float):
    """Шестилучевая снежинка: луч, две пары веточек и шестиугольник в центре."""
    c.setStrokeColorCMYK(*color)
    c.setLineWidth(lw)
    c.setLineCap(1)
    c.setLineJoin(1)
    p = c.beginPath()
    for k in range(6):
        a = math.radians(90 + 60 * k)
        ux, uy = math.cos(a), math.sin(a)
        p.moveTo(cx + ux * r * 0.22, cy + uy * r * 0.22)
        p.lineTo(cx + ux * r, cy + uy * r)
        for at, ln in ((0.50, 0.34), (0.76, 0.22)):
            bx, by = cx + ux * r * at, cy + uy * r * at
            for side in (-1, 1):
                b = a + side * math.radians(48)
                p.moveTo(bx, by)
                p.lineTo(bx + math.cos(b) * r * ln, by + math.sin(b) * r * ln)
    for k in range(7):
        a = math.radians(90 + 60 * k)
        x, y = cx + math.cos(a) * r * 0.22, cy + math.sin(a) * r * 0.22
        if k == 0:
            p.moveTo(x, y)
        else:
            p.lineTo(x, y)
    c.drawPath(p, stroke=1, fill=0)


# ---------------------------------------------------------------- макет
WORD = Line("KÄRCHER", WORD_FONT, tracking=0.015)
YEAR_LINE = Line("2027", YEAR_FONT, tracking=0.02)


def draw_design(c, cx_mm: float, cy_mm: float, k: float = 1.0):
    """Макет с центром в (cx_mm, cy_mm) на странице; k — масштаб (1 = натуральный размер)."""
    c.saveState()
    c.translate(cx_mm * mm, cy_mm * mm)
    c.scale(k * mm, k * mm)          # дальше всё в миллиметрах макета

    # надпись + жёлтая полоса той же ширины (выравнивание по левому краю надписи)
    x0 = -WORD_W / 2
    c.setFillColorCMYK(*BLACK)
    WORD.draw(c, x0, WORD_BASE, WORD_CAP, width=WORD_W)
    c.setFillColorCMYK(*YELLOW)
    bar_top = WORD_BASE - BAR_GAP
    c.rect(x0, bar_top - BAR_H, WORD_W, BAR_H, stroke=0, fill=1)

    # год
    yw = YEAR_LINE.width(YEAR_CAP)
    c.setFillColorCMYK(*YEAR)
    YEAR_LINE.draw(c, -yw / 2, bar_top - BAR_H - YEAR_GAP - YEAR_CAP, YEAR_CAP)

    for (x, y), r, col in FLAKES:
        snowflake(c, x, y, r, col, lw=0.42 if col is FLAKE_GREY else 0.5)
    c.restoreState()


def check_layout():
    """Все элементы внутри безопасной зоны."""
    safe = R - SAFE
    top = WORD_BASE + WORD_CAP * (WORD.bounds[3] / WORD.cap)   # с точками над Ä
    for x, y in ((-WORD_W / 2, top), (WORD_W / 2, top),
                 (-WORD_W / 2, WORD_BASE - BAR_GAP - BAR_H), (WORD_W / 2, WORD_BASE - BAR_GAP - BAR_H)):
        assert math.hypot(x, y) <= safe, f"надпись выходит из безопасной зоны: {x:.1f},{y:.1f}"
    for (x, y), r, _ in FLAKES:
        assert math.hypot(x, y) + r <= safe, "снежинка выходит из безопасной зоны"


# ---------------------------------------------------------------- PDF
def dashed_circle(c, cx, cy, r, color, dash=None, lw=0.3):
    c.saveState()
    c.setStrokeColorCMYK(*color)
    c.setLineWidth(lw)
    if dash:
        c.setDash(*dash)
    c.circle(cx * mm, cy * mm, r * mm, stroke=1, fill=0)
    c.restoreState()


MAGENTA = (0, 1, 0, 0)
CYAN = (1, 0, 0, 0)


def tech_sheet(c):
    W, H = A4
    c.setPageSize(A4)
    ink = (0, 0, 0, 0.9)
    soft = (0, 0, 0, 0.55)
    c.setFillColorCMYK(*ink)
    c.setFont("SheetB", 16)
    c.drawString(20 * mm, H - 22 * mm, "Пряник «Kärcher 2027» — макет печати")
    c.setFont("Sheet", 10)
    c.setFillColorCMYK(*soft)
    c.drawString(20 * mm, H - 29 * mm, f"Круглый пряник Ø {D:.0f} мм · стр. 1 файла — чистый макет в масштабе 1:1")

    # 1:1 с направляющими
    cx, cy = 57, 214
    c.setFont("SheetB", 9)
    c.setFillColorCMYK(*ink)
    c.drawString(20 * mm, (cy + R + 7) * mm, "Масштаб 1:1")
    draw_design(c, cx, cy)
    dashed_circle(c, cx, cy, R, MAGENTA, lw=0.4)
    dashed_circle(c, cx, cy, R - SAFE, CYAN, dash=(2, 2), lw=0.4)

    # легенда
    lx, ly = 108, cy + 28
    rows = [
        (MAGENTA, None, f"Ø {D:.0f} мм — край пряника (поле печати)"),
        (CYAN, (2, 2), f"Ø {D - 2 * SAFE:.0f} мм — безопасная зона: все элементы внутри"),
    ]
    for col, dash, text in rows:
        c.saveState()
        c.setStrokeColorCMYK(*col)
        c.setLineWidth(0.8)
        if dash:
            c.setDash(*dash)
        c.line(lx * mm, (ly + 1.2) * mm, (lx + 8) * mm, (ly + 1.2) * mm)
        c.restoreState()
        c.setFillColorCMYK(*ink)
        c.setFont("Sheet", 8.5)
        c.drawString((lx + 11) * mm, ly * mm, text)
        ly -= 6
    ly -= 3
    c.setFont("SheetB", 9)
    c.drawString(lx * mm, ly * mm, "Цвета (CMYK)")
    ly -= 6
    swatches = [(BLACK, "Надпись KÄRCHER", "C0 M0 Y0 K100"),
                (YELLOW, "Полоса, жёлтая снежинка", "C0 M7 Y100 K0"),
                (YEAR, "2027", "C0 M0 Y0 K85"),
                (FLAKE_GREY, "Серые снежинки", "C0 M0 Y0 K32")]
    for col, name, val in swatches:
        c.setFillColorCMYK(*col)
        c.setStrokeColorCMYK(0, 0, 0, 0.3)
        c.setLineWidth(0.3)
        c.rect(lx * mm, (ly - 0.6) * mm, 6 * mm, 3.6 * mm, stroke=1, fill=1)
        c.setFillColorCMYK(*ink)
        c.setFont("Sheet", 8.5)
        c.drawString((lx + 9) * mm, ly * mm, name)
        c.setFillColorCMYK(*soft)
        c.drawString((lx + 55) * mm, ly * mm, val)
        ly -= 5.5
    ly -= 3
    c.setFillColorCMYK(*ink)
    c.setFont("Sheet", 8.5)
    for line in ["Фон белый — не печатается (цвет глазури).",
                 "Весь текст переведён в кривые, шрифты не нужны.",
                 "Если поле печати меньше 70 мм — масштабировать",
                 "макет целиком, пропорционально (файл векторный)."]:
        c.drawString(lx * mm, ly * mm, line)
        ly -= 4.8

    # увеличенный вид
    k = 2.0
    cx2, cy2 = 105, 92
    c.setFont("SheetB", 9)
    c.drawString(20 * mm, (cy2 + R * k + 6) * mm, "Увеличено ×2")
    draw_design(c, cx2, cy2, k)
    dashed_circle(c, cx2, cy2, R * k, MAGENTA, lw=0.4)
    dashed_circle(c, cx2, cy2, (R - SAFE) * k, CYAN, dash=(2, 2), lw=0.4)
    # размерная линия диаметра
    yd = cy2 - R * k - 7
    c.saveState()
    c.setStrokeColorCMYK(*soft)
    c.setLineWidth(0.4)
    c.line((cx2 - R * k) * mm, yd * mm, (cx2 + R * k) * mm, yd * mm)
    for sx in (-1, 1):
        c.line((cx2 + sx * R * k) * mm, (yd - 2) * mm, (cx2 + sx * R * k) * mm, (yd + 2) * mm)
    c.restoreState()
    c.setFillColorCMYK(*ink)
    c.setFont("Sheet", 9)
    c.drawCentredString(cx2 * mm, (yd - 4.5) * mm, f"Ø {D:.0f} мм")


def build_pdf(path: Path):
    pdfmetrics.registerFont(RLTTFont("Sheet", str(SHEET_FONT)))
    pdfmetrics.registerFont(RLTTFont("SheetB", str(SHEET_FONT_B)))
    # шрифт по умолчанию — встраиваемый, чтобы в файле не было ссылки на невстроенный Helvetica
    c = rl_canvas.Canvas(str(path), pagesize=(D * mm, D * mm), initialFontName="Sheet")
    c.setTitle("Пряник Kärcher 2027 — макет Ø 70 мм")
    c.setAuthor("SEBE 3D")
    draw_design(c, R, R)
    c.showPage()
    tech_sheet(c)
    c.showPage()
    c.save()


# ---------------------------------------------------------------- PNG и превью
def render_png(pdf: Path, png: Path, dpi: int = 600):
    import fitz
    doc = fitz.open(str(pdf))
    pix = doc[0].get_pixmap(dpi=dpi, alpha=True)
    pix.save(str(png))
    return pix.width


def preview(png: Path, out: Path, size: int = 1400):
    """Как на образце: коричневый пряник, белая глазурь, на ней печать."""
    from PIL import Image, ImageDraw, ImageFilter
    import random

    img = Image.new("RGB", (size, size), (238, 233, 226))
    cx = cy = size // 2
    r_cake = int(size * 0.44)
    r_ice = int(r_cake * 0.9)

    shadow = Image.new("L", (size, size), 0)
    ImageDraw.Draw(shadow).ellipse((cx - r_cake + 14, cy - r_cake + 26, cx + r_cake + 14, cy + r_cake + 26), fill=110)
    shadow = shadow.filter(ImageFilter.GaussianBlur(28))
    img.paste((150, 130, 110), (0, 0), shadow)

    cake = Image.new("RGB", (size, size), (176, 112, 62))
    rnd = random.Random(7)
    dc = ImageDraw.Draw(cake)
    for _ in range(9000):   # пористая поверхность пряника
        x, y = rnd.randint(0, size), rnd.randint(0, size)
        t = rnd.randint(-22, 18)
        dc.point((x, y), fill=(176 + t, 112 + t, 62 + t // 2))
    cake = cake.filter(ImageFilter.GaussianBlur(1.2))
    shade = Image.new("L", (size, size), 0)
    ds = ImageDraw.Draw(shade)
    for i in range(40):     # объём: край темнее
        rr = r_cake - i * 2
        ds.ellipse((cx - rr, cy - rr, cx + rr, cy + rr), fill=int(255 * (i / 40) ** 0.6))
    dark = Image.new("RGB", (size, size), (120, 70, 35))
    cake = Image.composite(cake, dark, shade)
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).ellipse((cx - r_cake, cy - r_cake, cx + r_cake, cy + r_cake), fill=255)
    img.paste(cake, (0, 0), mask)

    ice = Image.new("L", (size, size), 0)
    ImageDraw.Draw(ice).ellipse((cx - r_ice, cy - r_ice, cx + r_ice, cy + r_ice), fill=255)
    ice_soft = ice.filter(ImageFilter.GaussianBlur(3))
    img.paste((252, 251, 248), (0, 0), ice_soft)

    art = Image.open(png).convert("RGBA").resize((2 * r_ice, 2 * r_ice), Image.LANCZOS)
    img.paste(art, (cx - r_ice, cy - r_ice), art)
    img.save(out)


def main():
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("out_pryanik")
    out.mkdir(parents=True, exist_ok=True)
    check_layout()
    pdf = out / "Pryanik_Karcher_2027_D70.pdf"
    png = out / "Pryanik_Karcher_2027_D70_600dpi.png"
    build_pdf(pdf)
    w = render_png(pdf, png)
    preview(png, out / "Pryanik_Karcher_2027_preview.png")
    print(f"{pdf}\n{png} ({w}×{w} px)\n{out / 'Pryanik_Karcher_2027_preview.png'}")


if __name__ == "__main__":
    main()
