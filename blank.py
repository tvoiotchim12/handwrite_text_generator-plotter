# -*- coding: utf-8 -*-
"""
blank.py — генератор бланка для оцифровки рукописного почерка.

Создаёт PDF: страницы с клетками (каждая буква по 2-4 раза), плюс
страницу со строчками для свободного текста.

Запуск:
    python blank.py
Результат:
    out/blank.pdf        — печатать на A4, 100% масштаб (без "по размеру страницы")
    out/page_N.png       — превью страниц
"""

from PIL import Image, ImageDraw, ImageFont
import os

# ---------------------------------------------------------------- параметры

DPI = 400
PAGE = (210.0, 297.0)          # A4, мм


def mm(v):
    return v * DPI / 25.4


CELL_W, CELL_H = 21.0, 31.0    # клетка, мм
LABEL_H = 3.0                  # полоска с подписью сверху клетки
COLS, ROWS = 9, 8
GRID_TOP = 29.5

BASELINE_FROM_BOTTOM = 8.0     # базовая линия: 8 мм от низа клетки (место под "хвосты")
XH_HEIGHT = 9.0                # высота строчных
MID_HEIGHT = 4.5               # середина строчных (уровень связок)
CAP_HEIGHT = 17.0              # высота прописных

INK = (55, 60, 66)
GUIDE = (150, 162, 175)
GUIDE_SOFT = (200, 208, 216)
BORDER = (222, 226, 231)
LABEL = (140, 146, 154)
PAPER = (255, 255, 255)

LOWER = "абвгдеёжзийклмнопрстуфхцчшщъыьэюя"
UPPER = "АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯ"
DIGITS = "0123456789"
PUNCT = ".,;:!?—-()«»"

VARIANTS = {"lower": 4, "upper": 3, "digit": 3, "punct": 2}

F_DIR = r"C:\Windows\Fonts"
F_LABEL = ImageFont.truetype(os.path.join(F_DIR, "arial.ttf"), int(mm(2.4)))
F_BODY = ImageFont.truetype(os.path.join(F_DIR, "arial.ttf"), int(mm(3.0)))
F_TITLE = ImageFont.truetype(os.path.join(F_DIR, "arialbd.ttf"), int(mm(5.0)))


# ---------------------------------------------------------------- утилиты

def dashed(d, p1, p2, dash=2.0, gap=1.6, fill=GUIDE_SOFT, width=1):
    """Пунктир между двумя точками (координаты в мм)."""
    (x1, y1), (x2, y2) = p1, p2
    length = ((x2 - x1) ** 2 + (y2 - y1) ** 2) ** 0.5
    if length == 0:
        return
    ux, uy = (x2 - x1) / length, (y2 - y1) / length
    t = 0.0
    while t < length:
        a = t
        b = min(t + dash, length)
        d.line([mm(x1 + ux * a), mm(y1 + uy * a), mm(x1 + ux * b), mm(y1 + uy * b)],
               fill=fill, width=width)
        t += dash + gap


def header(d, title, lines):
    y = 11.0
    d.text((mm(10.5), mm(y)), title, font=F_TITLE, fill=INK)
    y += 8.0
    for line in lines:
        d.text((mm(10.5), mm(y)), line, font=F_BODY, fill=(95, 100, 108))
        y += 4.8


def footer(d, text):
    d.text((mm(10.5), mm(287)), text, font=F_LABEL, fill=LABEL)


def build_tasks(var=None):
    var = var or VARIANTS
    out = []
    for ch in LOWER:
        out += [(ch, i + 1, var["lower"]) for i in range(var["lower"])]
    for ch in UPPER:
        out += [(ch, i + 1, var["upper"]) for i in range(var["upper"])]
    for ch in DIGITS:
        out += [(ch, i + 1, var["digit"]) for i in range(var["digit"])]
    for ch in PUNCT:
        out += [(ch, i + 1, var["punct"]) for i in range(var["punct"])]
    return out


def draw_cell(d, x, y, ch, idx, total, guides="full"):
    x0, y0 = mm(x), mm(y)
    x1, y1 = mm(x + CELL_W), mm(y + CELL_H)

    # полоска с подписью
    d.rectangle([x0, y0, x1, mm(y + LABEL_H)], fill=(251, 251, 252))
    label = f"{ch}   {idx}/{total}"
    d.text((mm(x + 1.5), mm(y + 0.55)), label, font=F_LABEL, fill=LABEL)

    d.rectangle([x0, y0, x1, y1], outline=BORDER, width=max(1, int(mm(0.22))))

    base = y + CELL_H - BASELINE_FROM_BOTTOM
    # базовая линия — есть всегда
    d.line([mm(x), mm(base), mm(x + CELL_W), mm(base)], fill=GUIDE,
           width=max(1, int(mm(0.22))))

    if guides == "full":
        # линия строчных (верх) и середина
        dashed(d, (x, base - XH_HEIGHT), (x + CELL_W, base - XH_HEIGHT),
               fill=GUIDE_SOFT, width=max(1, int(mm(0.18))))
        dashed(d, (x, base - MID_HEIGHT), (x + CELL_W, base - MID_HEIGHT),
               dash=1.2, gap=1.2, fill=(224, 229, 235), width=max(1, int(mm(0.15))))
        # линия прописных
        dashed(d, (x, base - CAP_HEIGHT), (x + CELL_W, base - CAP_HEIGHT),
               fill=GUIDE_SOFT, width=max(1, int(mm(0.18))))

        # метки входа/выхода на уровне середины строчных
        for mx, direction in ((x + 0.9, 1), (x + CELL_W - 0.9, -1)):
            d.line([mm(mx), mm(base - MID_HEIGHT), mm(mx + 1.4 * direction), mm(base - MID_HEIGHT)],
                   fill=(196, 204, 213), width=max(1, int(mm(0.25))))
            r = mm(0.35)
            d.ellipse([mm(mx) - r, mm(base - MID_HEIGHT) - r, mm(mx) + r, mm(base - MID_HEIGHT) + r],
                      fill=(196, 204, 213))
    else:
        # минимальный режим: только базовая линия и рамка
        dashed(d, (x, base - XH_HEIGHT), (x + CELL_W, base - XH_HEIGHT),
               dash=1.5, gap=2.5, fill=(236, 240, 244), width=max(1, int(mm(0.15))))


def render_glyph_page(tasks, page_no, pages_total, guides="full", grid_top=GRID_TOP):
    img = Image.new("RGB", (int(mm(PAGE[0])), int(mm(PAGE[1]))), PAPER)
    d = ImageDraw.Draw(img)

    if guides == "full":
        lines = [
            "Чёрная гелевая ручка, по одной букве на клетку. Варианты (1/4, 2/4 …) пишите подряд, но каждый раз немного иначе.",
            "Пишите букву как в середине слова: закруглённый вход слева, выход справа. За пределы клетки не выходите.",
        ]
    else:
        lines = [
            "Чёрная гелевая ручка, по одной букве на клетку. Варианты (1/4, 2/4 …) пишите подряд, но каждый раз немного иначе.",
            "Пишите как обычно, не подстраиваясь под линии. Главное — буква целиком внутри своей клетки.",
        ]
    header(d, f"Бланк почерка — лист {page_no} из {pages_total}", lines)

    grid_left = (PAGE[0] - COLS * CELL_W) / 2
    for r in range(ROWS):
        for c in range(COLS):
            i = r * COLS + c
            if i >= len(tasks):
                break
            ch, idx, total = tasks[i]
            draw_cell(d, grid_left + c * CELL_W, grid_top + r * CELL_H, ch, idx, total, guides)
    footer(d, f"{page_no} / {pages_total}")
    return img


def render_text_page():
    img = Image.new("RGB", (int(mm(PAGE[0])), int(mm(PAGE[1]))), PAPER)
    d = ImageDraw.Draw(img)

    header(d, "Свободный текст — для статистики почерка", [
        "Напишите 12–15 строк любого связного текста своим обычным почерком, в том же темпе, что и всегда.",
        "Не старайтесь: нужен ваш реальный почерк — наклон, нажим, размашистость, связки.",
    ])

    # тетрадные линейки: 8 мм, красное поле
    top, bottom = 45.0, 285.0
    left, right = 10.5, 199.5
    y = top
    while y <= bottom:
        d.line([mm(left), mm(y), mm(right), mm(y)], fill=(196, 205, 218),
               width=max(1, int(mm(0.22))))
        y += 8.0
    field_x = 36.0
    d.line([mm(field_x), mm(top - 4), mm(field_x), mm(bottom + 4)], fill=(214, 168, 176),
           width=max(1, int(mm(0.25))))
    footer(d, "лист свободного текста")
    return img


def main():
    import argparse
    ap = argparse.ArgumentParser(description="Бланк для оцифровки почерка")
    ap.add_argument("--guides", choices=["full", "minimal"], default="full",
                    help="full — все линии-ориентиры, minimal — только базовая линия")
    ap.add_argument("--quick", action="store_true",
                    help="быстрый набор: 2 варианта строчных, 1 вариант остальных")
    ap.add_argument("--lower", type=int, default=VARIANTS["lower"],
                    help="сколько образцов на строчную букву")
    ap.add_argument("--upper", type=int, default=VARIANTS["upper"],
                    help="сколько образцов на прописную букву")
    ap.add_argument("--digit", type=int, default=VARIANTS["digit"],
                    help="сколько образцов на цифру")
    ap.add_argument("--punct", type=int, default=VARIANTS["punct"],
                    help="сколько образцов на знак пунктуации")
    ap.add_argument("--out", default=None, help="имя PDF в папке out")
    args = ap.parse_args()

    var = {"lower": args.lower, "upper": args.upper,
           "digit": args.digit, "punct": args.punct}
    name = f"blank_{args.guides}"
    if args.quick:
        var = {"lower": 2, "upper": 1, "digit": 1, "punct": 1}
        name += "_quick"

    os.makedirs("out", exist_ok=True)
    tasks = build_tasks(var)
    per_page = COLS * ROWS
    total_pages = (len(tasks) + per_page - 1) // per_page

    images = []
    for p in range(total_pages):
        chunk = tasks[p * per_page:(p + 1) * per_page]
        images.append(render_glyph_page(chunk, p + 1, total_pages, args.guides))
    images.append(render_text_page())

    pdf = os.path.join("out", args.out or f"{name}.pdf")
    images[0].save(pdf, "PDF", resolution=DPI, save_all=True, append_images=images[1:])

    for i, im in enumerate(images, start=1):
        im.save(os.path.join("out", f"{name}_page_{i}.png"))

    print(f"символов: {len(tasks)}  (с вариантами)")
    print(f"страниц с клетками: {total_pages} + 1 лист свободного текста")
    print(f"готово: {pdf}")


if __name__ == "__main__":
    main()
