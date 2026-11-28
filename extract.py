# -*- coding: utf-8 -*-
"""
extract.py — нарезка рукописных глифов из сканов бланка.

Геометрия определяется по самому бланку, без ECC:
  * наклон страницы — по наклону напечатанных базовых линий;
  * вертикальный масштаб и сдвиг — по решётке базовых линий (шаг 31 мм);
  * горизонтальный масштаб и сдвиг — по габаритам печатной шапки,
    которая на всех листах одинакова.

Дальше каждый чернильный компонент относится к той клетке, где лежит
большая его часть, поэтому хвосты и петли, вылезающие за клетку, целы.

Запуск: python extract.py [--debug]
"""

import os
import json
import glob
import argparse

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

import blank

REF_DPI = 200
K = REF_DPI / 25.4              # px на мм
W_PX, H_PX = 1653, 2339         # A4 при 200 dpi
INK_MAX = 135                   # темнее — чернила
LINE_MIN, LINE_MAX = 140, 252   # светлее, но темнее бумаги — линии бланка

GRID_LEFT = 10.5
GRID_TOP = 29.5
CW, CH = blank.CELL_W, blank.CELL_H
BASELINE_IN_CELL = CH - blank.BASELINE_FROM_BOTTOM

OUT_DIR = "data"
GLYPH_DIR = os.path.join(OUT_DIR, "glyphs")


# ------------------------------------------------------------ эталоны

def render_templates():
    tasks = blank.build_tasks()
    per = blank.COLS * blank.ROWS
    n_pages = (len(tasks) + per - 1) // per
    tpl = []
    for i in range(n_pages):
        im = blank.render_glyph_page(tasks[i * per:(i + 1) * per], i + 1, n_pages, "minimal")
        tpl.append(np.array(im.convert("L").resize((W_PX, H_PX), Image.LANCZOS)))
    text_tpl = np.array(blank.render_text_page().convert("L").resize((W_PX, H_PX), Image.LANCZOS))
    return tasks, n_pages, tpl, text_tpl


def title_bbox(img):
    """Габариты заголовка (печатается всегда с 10.5 мм, с 11 мм по вертикали)."""
    y0, y1 = int(5 * K), int(28 * K)
    x0, x1 = int(8 * K), int(70 * K)
    band = img[y0:y1, x0:x1]
    ys, xs = np.where(band < 120)
    if len(xs) < 30:
        return None
    return (int(xs.min() + x0), int(ys.min() + y0),
            int(xs.max() + 1 + x0), int(ys.max() + 1 + y0))


def detect_lines(img):
    """Горизонтальные линии бланка: (y_center, длина, x0, x1, наклон)."""
    m = (img < LINE_MAX).astype(np.uint8) * 255
    m = cv2.dilate(m, np.ones((1, 15), np.uint8))
    hor = cv2.erode(m, np.ones((1, 120), np.uint8))
    n, lab, st, _ = cv2.connectedComponentsWithStats(hor)
    res = []
    for k in range(1, n):
        x, y, w, h, a = st[k]
        if w < img.shape[1] * 0.5:
            continue
        ys, xs = np.where(lab[y:y + h, x:x + w] == k)
        if len(xs) < 100:
            continue
        vx, vy, x0, y0 = cv2.fitLine(np.column_stack([xs + x, ys + y]).astype(np.float32),
                                     cv2.DIST_L2, 0, 0.01, 0.01).ravel()
        slope = float(vy / vx) if abs(vx) > 1e-6 else 0.0
        res.append(((y + h / 2), w, int(x), int(x + w), slope))
    return sorted(res, key=lambda r: r[0])


def fit_lattice(lines):
    """Решётка базовых линий: шаг ~31 мм, 8 линий."""
    cand = [l for l in lines if 30 * K < l[0] < 285 * K]
    if len(cand) < 5:
        return None
    ys = np.array([l[0] for l in cand])
    d = np.diff(ys)
    d = d[(d > 25 * K) & (d < 37 * K)]      # шаг 31 мм, с допуском
    if len(d) == 0:
        return None
    step = float(np.median(d))
    best = None
    for phase in np.linspace(0, step, 60, endpoint=False):
        k = np.round((ys - phase) / step)
        model = phase + k * step
        resid = np.abs(ys - model)
        keep = resid < 0.25 * step
        if keep.sum() < 5:
            continue
        A = np.column_stack([k[keep], np.ones(keep.sum())])
        sol, *_ = np.linalg.lstsq(A, ys[keep], rcond=None)
        pred = A @ sol
        err = float(np.sqrt(np.mean((ys[keep] - pred) ** 2)))
        score = (-keep.sum(), err)
        if best is None or score < best[0]:
            best = (score, sol[0], sol[1], k[keep].astype(int))
    if best is None:
        return None
    return best[1], best[2], best[3]


def deskew(img, slope):
    ang = np.degrees(np.arctan(slope))
    M = cv2.getRotationMatrix2D((W_PX / 2, H_PX / 2), ang, 1.0)
    return cv2.warpAffine(img, M, (W_PX, H_PX), flags=cv2.INTER_LINEAR,
                          borderValue=255), M


def register(img, tpl_title):
    """Оценка: наклон, масштабы, сдвиги. Возвращает (transform, info)."""
    lines = detect_lines(img)
    if not lines:
        return None, {"error": "нет линий"}
    slope = float(np.median([l[4] for l in lines]))
    desk, Mrot = deskew(img, slope)

    lines = detect_lines(desk)
    lat = fit_lattice(lines)
    if lat is None:
        return None, {"error": "не нашёл решётку", "lines": len(lines)}
    step, _, idx = lat

    sy = step / (CH * K)
    sx = sy                       # сканер изотропен

    tb = title_bbox(desk)
    if tb is None or tpl_title is None:
        return None, {"error": "не нашёл заголовок"}
    tx = tb[0] - sx * tpl_title[0]
    ty = tb[1] - sy * tpl_title[1]

    A = np.array([[sx, 0, tx], [0, sy, ty]], np.float32)
    total = np.vstack([A, [0, 0, 1]]) @ np.vstack([Mrot, [0, 0, 1]])
    return total[:2].astype(np.float32), {
        "slope_deg": round(np.degrees(np.arctan(slope)), 3),
        "step_mm": round(float(step / K), 3),
        "sx": round(float(sx), 4), "sy": round(float(sy), 4),
        "lines": len(lines), "baselines": int(idx.max() - idx.min() + 1),
    }


# ------------------------------------------------------------ нарезка

def cell_rects(n_cells):
    out = []
    for i in range(n_cells):
        r, c = divmod(i, blank.COLS)
        x0 = (GRID_LEFT + c * CW) * K
        y0 = (GRID_TOP + r * CH) * K
        out.append((x0, y0, x0 + CW * K, y0 + CH * K))
    return out


def extract_page(aligned, tasks, page_no, offset, pad_mm=10.0, core_mm=5.0):
    mask = (aligned < INK_MAX).astype(np.uint8)
    mask[:int((GRID_TOP - 2.5) * K), :] = 0
    mask[:, :int((GRID_LEFT - pad_mm) * K)] = 0
    mask[:, int((GRID_LEFT + blank.COLS * CW + pad_mm) * K):] = 0

    n, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    rects = cell_rects(len(tasks))
    H, W = mask.shape

    glyphs = []
    for i, (ch, var, total) in enumerate(tasks):
        cx0, cy0, cx1, cy1 = rects[i]
        # ядро клетки: буква обязана задеть эту область
        kx0, ky0 = cx0 + core_mm * K, cy0 + core_mm * K
        kx1, ky1 = cx1 - core_mm * K, cy1 - core_mm * K

        px0 = max(0, int(cx0 - pad_mm * K))
        py0 = max(0, int(cy0 - pad_mm * K))
        px1 = min(W, int(cx1 + pad_mm * K))
        py1 = min(H, int(cy1 + pad_mm * K))

        sub = labels[py0:py1, px0:px1]
        core = np.zeros_like(sub, bool)
        core[max(0, int(ky0) - py0):max(0, int(ky1) - py0),
             max(0, int(kx0) - px0):max(0, int(kx1) - px0)] = True

        touch_core = set(int(v) for v in np.unique(sub[core & (sub > 0)]))
        # берём: (1) компоненты, задевающие ядро клетки, но не уехавшие
        # далеко в соседнюю; (2) отдельные штрихи, чей центр лежит в клетке
        # (точки над ё/й, оторванные хвостики).
        keep = []
        for k in np.unique(sub[sub > 0]):
            k = int(k)
            x, y, w, h, area = stats[k]
            ccx, ccy = x + w / 2, y + h / 2
            near = (cy0 - 4 * K <= ccy <= cy1 + 4 * K and
                    cx0 - 4 * K <= ccx <= cx1 + 4 * K)
            inside = cx0 <= ccx <= cx1 and cy0 <= ccy <= cy1
            if (k in touch_core and near) or inside:
                keep.append(k)

        # отсекаем мусор: мелкие пятнышки, далеко отстоящие от главного
        # компонента (пылинки сканера), но оставляем точки над ё/й и т.п.
        if len(keep) > 1:
            main = max(keep, key=lambda k: stats[k][4])
            mx, my, mw, mh, _ = stats[main]
            ex, ey = 6.0 * K, 5.0 * K
            keep = [k for k in keep
                    if k == main or (
                        stats[k][4] >= 8 and
                        stats[k][0] < mx + mw + ex and stats[k][0] + stats[k][2] > mx - ex and
                        stats[k][1] < my + mh + ey and stats[k][1] + stats[k][3] > my - ey)]
        ids = np.array(keep, dtype=np.int32)
        if ids.size == 0:
            glyphs.append({"char": ch, "variant": var, "page": page_no,
                           "index": offset + i, "empty": True})
            continue

        m = np.isin(sub, ids)
        ys, xs = np.where(m)
        gy0, gy1, gx0, gx1 = ys.min(), ys.max() + 1, xs.min(), xs.max() + 1
        gx0 += px0
        gx1 += px0
        gy0 += py0
        gy1 += py0

        r, c = divmod(i, blank.COLS)
        baseline = (GRID_TOP + r * CH + BASELINE_IN_CELL) * K

        glyphs.append({
            "char": ch, "variant": var, "total": total, "page": page_no,
            "index": offset + i,
            "cell_row": r, "cell_col": c,
            "bbox": [int(gx0), int(gy0), int(gx1), int(gy1)],
            "cell": [float(v) for v in rects[i]],
            "baseline": float(baseline),
            "baseline_in_glyph": float(baseline - gy0),
            "width": int(gx1 - gx0), "height": int(gy1 - gy0),
            "components": int(ids.size),
            "_crop": aligned[gy0:gy1, gx0:gx1].copy(),
            "_mask": (m[ys.min():ys.max() + 1, xs.min():xs.max() + 1] * 255).astype(np.uint8),
        })
    return glyphs


def save_glyphs(glyphs):
    os.makedirs(GLYPH_DIR, exist_ok=True)
    # папка могла остаться от прошлых прогонов — чистим, чтобы не путаться
    for p in glob.glob(os.path.join(GLYPH_DIR, "*.png")):
        try:
            os.remove(p)
        except OSError:
            pass
    index = []
    for g in glyphs:
        crop = g.pop("_crop", None)
        gm = g.pop("_mask", None)
        if crop is not None:
            code = "u%04x" % ord(g["char"][0])
            name = f"{g['page']}_{code}_{g['variant']}.png"
            ink = np.where(gm > 0, crop, 255).astype(np.uint8)
            Image.fromarray(ink).save(os.path.join(GLYPH_DIR, name))
            Image.fromarray(gm).save(os.path.join(GLYPH_DIR, "mask_" + name))
            g["file"] = name
        index.append(g)
    with open(os.path.join(GLYPH_DIR, "index.json"), "w", encoding="utf-8") as f:
        json.dump(index, f, ensure_ascii=False, indent=1)
    return index


def contact_sheet(index, path=os.path.join(OUT_DIR, "contact_sheet.png")):
    cells = [g for g in index if g.get("file")]
    if not cells:
        return None
    cols, cw, chh, pad = 14, 96, 116, 6
    rows = (len(cells) + cols - 1) // cols
    img = Image.new("RGB", (cols * cw, rows * chh), (255, 255, 255))
    d = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype(r"C:\Windows\Fonts\arial.ttf", 13)
    except OSError:
        font = ImageFont.load_default()
    for i, g in enumerate(cells):
        r, c = divmod(i, cols)
        x, y = c * cw, r * chh
        im = Image.open(os.path.join(GLYPH_DIR, g["file"]))
        k = min((cw - 2 * pad) / max(1, im.width), (chh - 2 * pad - 16) / max(1, im.height), 2.0)
        im = im.resize((max(1, int(im.width * k)), max(1, int(im.height * k))), Image.LANCZOS)
        img.paste(im, (x + pad + (cw - 2 * pad - im.width) // 2,
                       y + 18 + (chh - 18 - 2 * pad - im.height) // 2))
        d.rectangle([x, y, x + cw - 1, y + chh - 1], outline=(226, 229, 233))
        d.text((x + 4, y + 3), f"{g['char']} {g['variant']}", font=font, fill=(90, 95, 100))
    img.save(path)
    return path


def reconstruct(index, path):
    """Собрать страницу обратно из вырезанных глифов — для сверки с оригиналом."""
    page = np.full((H_PX, W_PX), 255, np.uint8)
    for g in index:
        if not g.get("file"):
            continue
        im = cv2.imread(os.path.join(GLYPH_DIR, g["file"]), cv2.IMREAD_GRAYSCALE)
        msk = cv2.imread(os.path.join(GLYPH_DIR, "mask_" + g["file"]), cv2.IMREAD_GRAYSCALE)
        im = np.where(msk > 0, im, 255).astype(np.uint8)   # только чернила, без линий бланка
        x0, y0, x1, y1 = g["bbox"]
        h, w = im.shape
        page[y0:y0 + h, x0:x0 + w] = np.minimum(page[y0:y0 + h, x0:x0 + w], im)
    cv2.imwrite(path, page)
    return path


def overlay(aligned, tasks, path):
    out = cv2.cvtColor(aligned, cv2.COLOR_GRAY2BGR)
    rects = cell_rects(len(tasks))
    for (x0, y0, x1, y1) in rects:
        cv2.rectangle(out, (int(x0), int(y0)), (int(x1), int(y1)), (0, 140, 255), 1)
    cv2.imwrite(path, out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--debug", action="store_true")
    args = ap.parse_args()

    os.makedirs(os.path.join(OUT_DIR, "pages"), exist_ok=True)
    tasks, n_pages, tpl, text_tpl = render_templates()
    tpl_title = title_bbox(tpl[0])
    print("шапка эталона:", tpl_title)

    scans = sorted(glob.glob(os.path.join("scans", "*.jpg")),
                   key=lambda p: os.path.getmtime(p))
    print(f"сканов: {len(scans)}")

    glyph_pages = []
    for path in scans:
        name = os.path.basename(path)
        img = cv2.imread(path, cv2.IMREAD_GRAYSCALE)
        if img is None:
            continue
        if img.shape != (H_PX, W_PX):
            img = cv2.resize(img, (W_PX, H_PX), interpolation=cv2.INTER_AREA)

        M, info = register(img, tpl_title)
        print(f"{name}: {info}")
        if M is None:
            cv2.imwrite(os.path.join(OUT_DIR, "pages", f"text_{name}.png"), img)
            print("  -> лист свободного текста (без регистрации)")
            continue
        aligned = cv2.warpAffine(img, M, (W_PX, H_PX),
                                 flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
                                 borderValue=255)

        if info.get("baselines", 0) >= 6 and 30.0 <= info.get("step_mm", 0) <= 32.0:
            glyph_pages.append((path, aligned))
        else:
            cv2.imwrite(os.path.join(OUT_DIR, "pages", f"text_{name}.png"), aligned)
            print("  -> лист свободного текста")

    if len(glyph_pages) != n_pages:
        print(f"ВНИМАНИЕ: страниц с клетками {len(glyph_pages)}, ожидалось {n_pages}")

    glyphs = []
    per = blank.COLS * blank.ROWS
    for i, (path, aligned) in enumerate(glyph_pages[:n_pages]):
        cv2.imwrite(os.path.join(OUT_DIR, "pages", f"page_{i + 1}.png"), aligned)
        chunk = tasks[i * per:(i + 1) * per]
        if args.debug:
            overlay(aligned, chunk, os.path.join(OUT_DIR, f"overlay_{i + 1}.png"))
        glyphs += extract_page(aligned, chunk, i + 1, i * per)

    index = save_glyphs(glyphs)
    filled = [g for g in index if g.get("file")]
    empty = [g for g in index if g.get("empty")]

    if args.debug:
        for p in range(1, n_pages + 1):
            sub = [g for g in index if g.get("file") and g["page"] == p]
            reconstruct(sub, os.path.join(OUT_DIR, f"check_page_{p}.png"))

    print(f"вырезано: {len(filled)}   пустых: {len(empty)}")
    if empty:
        print("пустые:", ", ".join(f"U+{ord(g['char'][0]):04X}({g['variant']})" for g in empty[:60]))
    print("контактный лист:", contact_sheet(index))


if __name__ == "__main__":
    main()
