# -*- coding: utf-8 -*-
"""
render.py — печать текста «от руки» на тетрадном листе A5/A4.

Берёт вырезанные глифы (data/glyphs/index.json) и раскладывает текст по
линейкам. На каждый глиф по 4 варианта формы: исходный скан, мелкая
упругая деформация и два варианта со сдвигом скелета (реальная разность
форм, а не один и тот же скелет, погнутый по-разному).

Связки между строчными буквами — кубическая Безье. Тангентик ограничен
относительно хорды (<= 42°), точки входа/выхода прилипают к гребню
штриха (_snap_to_stroke), поиск якорей ограничен корпусом строки.
После отрисовки — лёгкая текстура чернил (неоднородность плотности и
микропробелы на сгибах). Дрейф левого края строки (--drift) добавляет
естественную неровность страницы: край гуляет, как у живой руки, а не
стоит по линейке. Строка может «заваливаться» к концу (--sag), а поля
листа смещаются от страницы к странице (--margin-jitter).

Разметка в тексте — всего два тега, как в html:
    <h>Заголовок</h>   — слова крупнее обычных, можно посреди строки
    <p>                — начать с красной строки (отступ)

Запуск:
    python render.py --text text.txt --out out/page.pdf
    python render.py --text text.txt --rules --pages 1
    python render.py --text-str "Привет" --preset neat
    python render.py --text-str "Привет" --no-drift
    python render.py --text-str "<p>Абзац с отступом. <h>и заголовок</h>" 
"""

import os
import json
import random
import argparse
import collections
import re

import cv2
import numpy as np
from PIL import Image
from skimage.morphology import skeletonize

GLYPH_DPI = 200
RES = 600
PEN_MM = 0.38
PX_PER_MM = RES / 25.4

FORMATS = {"a5": (148.0, 210.0), "a4": (210.0, 297.0)}

# ---------------------------------------------------------------- cfg

DEFAULT_CFG = {
    "gap": 0.45,
    "space": 3.4,
    "xh": 3.4,
    "pen": 0.38,

    "connect": 0.90,
    "connect_min_gap": 0.04,
    "connect_max_gap": 1.15,

    "conn_scale": 0.92,
    "conn_sag": 0.0,
    "conn_soft": 0.60,

    "word_rot": 1.2,
    "word_scale": 0.025,
    "word_shear": 0.025,
    "jitter_rot": 0.45,
    "jitter_scale": 0.012,
    "jitter_shear": 0.012,

    "warp": 0.085,
    "slope": 0.003,
    "line_scale": 0.015,
    "baseline_jitter": 0.13,

    # завал строки к концу (мм) и случайный сдвиг полей страницы (мм)
    "line_sag": 2.2,
    "page_margin_jitter": 4.0,

    # разметка: <h>…</h> — заголовок (отдельной строкой, по центру),
    # <p> — красная строка
    "heading_scale": 1.0,
    "para_indent": 12.0,
    "para_indent_jitter": 3.0,

    "local_tangent": True,

    "ink_texture": 0.06,
    "ink_breaks": 0.05,
}

PRESETS = {
    "neat": {
        "connect": 0.95,
        "conn_sag": 0.0,
        "word_rot": 0.8, "word_scale": 0.015, "word_shear": 0.015,
        "jitter_rot": 0.30, "jitter_scale": 0.008, "jitter_shear": 0.008,
        "warp": 0.05, "slope": 0.002, "line_scale": 0.010,
        "baseline_jitter": 0.09,
        "ink_texture": 0.03, "ink_breaks": 0.02,
    },
    "natural": {},
    "wild": {
        "connect": 0.78,
        "conn_sag": 0.05,
        "word_rot": 2.2, "word_scale": 0.040, "word_shear": 0.040,
        "jitter_rot": 0.70, "jitter_scale": 0.022, "jitter_shear": 0.022,
        "warp": 0.130, "slope": 0.005, "line_scale": 0.025,
        "baseline_jitter": 0.20,
        "ink_texture": 0.10, "ink_breaks": 0.08,
    },
    "print": {
        "connect": 0.0,
        "gap": 0.55,
        "word_rot": 1.6, "word_scale": 0.030, "word_shear": 0.030,
        "jitter_rot": 0.55, "jitter_scale": 0.018, "jitter_shear": 0.018,
        "warp": 0.10, "slope": 0.004, "line_scale": 0.020,
        "baseline_jitter": 0.16,
        "ink_texture": 0.05, "ink_breaks": 0.04,
    },
}


def _resolve_cfg(cfg):
    c = {**DEFAULT_CFG, **cfg}
    if "rot" in cfg and "jitter_rot" not in cfg:
        c["jitter_rot"] = float(cfg["rot"])
        c["word_rot"] = 0.0
    if "scale" in cfg and "jitter_scale" not in cfg:
        c["jitter_scale"] = float(cfg["scale"])
        c["word_scale"] = 1.0
    if "shear" in cfg and "jitter_shear" not in cfg:
        c["jitter_shear"] = float(cfg["shear"])
        c["word_shear"] = 0.0
    elif "shear" not in cfg and "jitter_shear" not in cfg:
        c["jitter_shear"] = 0.0
        c["word_shear"] = 0.0
    return c


# ---------------------------------------------------------------- нормировка

LOWER_X = "авгдеёжзийклмнопстухчшъыьэюя"
LOWER_ASC = "б"
LOWER_DESC = "друцщ"
LOWER_BOTH = "ф"
UPPER_DESC = "ДЦЩУФ"

LOOP_HEAVY_CHARS = set("бвдзйфъыьэюяБВЗФЪЫЬЭЮЯ")
MULTI_PART_CHARS = set("ёйЁЙ;:!?ij")

# буквы с надстрочным знаком: тело нормируется отдельно, знак ставится
# на фиксированном зазоре над ним (иначе зазор из скана тянется как есть)
DIACRITIC_CHARS = set("ёйЁЙ")
DIACRITIC_GAP = 0.17      # зазор над телом, доля высоты тела

# строчные с x-height без петли ниже строки — для них берём реальный
# разброс высоты из сканов (у руки «и» меньше «е», и это видно)
XHEIGHT_VAR = set(LOWER_X) - set("вз")

NO_EXIT_CONNECT = set("ъьыфрду")

PUNCT = {
    ".": (0.20, 1.05), ",": (0.32, 0.95),
    ":": (0.62, 1.05), ";": (0.72, 0.95),
    "!": (1.65, 1.00), "?": (1.65, 1.00),
    "-": (0.10, 5.6), "—": (0.10, 5.6),
    "(": (1.55, 0.82), ")": (1.55, 0.82),
    "«": (0.55, 1.55), "»": (0.55, 1.55),
}

# ---------------------------------------------------------------- таблицы якорей

DEFAULT_ENTRY = (0.06, 0.15, 0.7, -0.7)
DEFAULT_EXIT = (0.94, 0.15, 1.0, -0.35)

ENTRY_TABLE = {
    "о": (0.15, 0.55, 0.70, -0.20),
    "ё": (0.15, 0.50, 0.70, -0.20),
    "а": (0.15, 0.55, 0.70, -0.20),
    "с": (0.15, 0.50, 0.70, -0.15),
    "э": (0.15, 0.50, 0.70, -0.15),
    "з": (0.15, 0.45, 0.70, -0.25),
    "б": (0.20, 0.50, 0.65, -0.55),
    "д": (0.18, 0.35, 0.75, -0.45),
    "в": (0.15, 0.55, 0.65, -0.50),
    "ю": (0.20, 0.45, 0.75, -0.40),
    "ф": (0.15, 0.50, 0.70, -0.50),
    "л": (0.05, 0.10, 0.80, -0.50),
    "м": (0.05, 0.10, 0.80, -0.50),
    "я": (0.05, 0.10, 0.80, -0.50),
}

EXIT_TABLE = {
    "о": (0.82, 0.55, 1.0, 0.05),
    "ё": (0.82, 0.55, 1.0, 0.05),
    "в": (0.85, 0.45, 1.0, 0.05),
    "ю": (0.85, 0.45, 1.0, 0.05),
    "б": (0.78, 0.55, 1.0, 0.05),
    "ч": (0.88, 0.45, 1.0, -0.15),
    "с": (0.90, 0.22, 1.0, -0.25),
    "э": (0.90, 0.22, 1.0, -0.25),
    "е": (0.90, 0.20, 1.0, -0.25),
    "з": (0.90, 0.20, 1.0, -0.25),
    "х": (0.90, 0.18, 1.0, -0.25),
    "я": (0.92, 0.15, 1.0, -0.40),
    "а": (0.92, 0.15, 1.0, -0.45),
    "и": (0.92, 0.15, 1.0, -0.45),
    "й": (0.92, 0.15, 1.0, -0.45),
    "л": (0.92, 0.15, 1.0, -0.45),
    "м": (0.92, 0.15, 1.0, -0.45),
    "ц": (0.92, 0.15, 1.0, -0.40),
    "щ": (0.92, 0.15, 1.0, -0.40),
    "ш": (0.92, 0.15, 1.0, -0.45),
}

# ---------------------------------------------------------------- anchors.json

_ANCHORS = None
ANCHORS_PATH = os.path.join("data", "glyphs", "anchors.json")


def _load_anchors():
    global _ANCHORS
    if _ANCHORS is not None:
        return _ANCHORS
    _ANCHORS = {}
    if os.path.exists(ANCHORS_PATH):
        try:
            with open(ANCHORS_PATH, encoding="utf-8") as f:
                _ANCHORS = json.load(f)
        except Exception:
            _ANCHORS = {}
    return _ANCHORS


def source_variant(variant):
    return int(variant) // 4


def anchors_key(ch, svariant):
    return ch if svariant == 0 else f"{ch}@{svariant}"


def _anchors_for(ch, svariant=None):
    a = _load_anchors()
    if svariant is not None and svariant != 0:
        spec = a.get(anchors_key(ch, svariant))
        if spec and (spec.get("entry") or spec.get("exit")):
            return spec
    return a.get(ch) or {}


def entry_spec(ch, svariant=None):
    a = _anchors_for(ch, svariant).get("entry")
    if a:
        return (a["x"], a["y"], a["dx"], a["dy"])
    return ENTRY_TABLE.get(ch, DEFAULT_ENTRY)


def exit_spec(ch, svariant=None):
    a = _anchors_for(ch, svariant).get("exit")
    if a:
        return (a["x"], a["y"], a["dx"], a["dy"])
    return EXIT_TABLE.get(ch, DEFAULT_EXIT)


# ---------------------------------------------------------------- классы

def glyph_class(ch):
    if ch in PUNCT:
        return PUNCT[ch]
    if ch.isdigit():
        return (1.65, 1.00)
    if ch.isupper():
        return (2.05, 0.88) if ch in UPPER_DESC else (1.90, 1.00)
    if ch in LOWER_ASC:
        return (1.55, 1.00)
    if ch in LOWER_DESC:
        return (1.55, 0.68)
    if ch in LOWER_BOTH:
        return (1.80, 0.55)
    return (1.00, 1.00)


def is_letter(ch):
    return ch.isalpha() or ch.isdigit()


# ---------------------------------------------------------------- данные

class Glyph:
    __slots__ = ("char", "variant", "alpha", "base_mm", "w_mm", "h_mm")

    def __init__(self, char, variant, alpha, base_mm):
        self.char = char
        self.variant = variant
        self.alpha = alpha
        self.base_mm = base_mm
        ys, xs = np.where(alpha > 40)
        if xs.size:
            self.w_mm = (xs.max() - xs.min() + 1) / PX_PER_MM
            self.h_mm = (ys.max() - ys.min() + 1) / PX_PER_MM
        else:
            self.h_mm = alpha.shape[0] / PX_PER_MM
            self.w_mm = alpha.shape[1] / PX_PER_MM


def _clean_scan_dust(mask_u8, ch):
    """Удаляет случайные точки/пылинки сканера, оставляя основной штрих
    (и точки над ё/й, и точки у знаков препинания)."""
    n, labels, stats, _ = cv2.connectedComponentsWithStats(mask_u8, connectivity=8)
    if n <= 2:
        return mask_u8
    areas = stats[1:, cv2.CC_STAT_AREA]
    max_area = int(areas.max())
    keep = np.zeros_like(mask_u8)

    for k in range(1, n):
        area = int(stats[k, cv2.CC_STAT_AREA])
        if ch in MULTI_PART_CHARS:
            if area >= max(18, int(max_area * 0.12)):
                keep[labels == k] = 255
        else:
            if area == max_area or area >= max_area * 0.25:
                keep[labels == k] = 255
    return keep


def _pen_from_skeleton(sk):
    sk_bin = sk > 0
    dist = cv2.distanceTransform((~sk_bin).astype(np.uint8), cv2.DIST_L2, 5)
    r_px = PEN_MM * RES / 25.4 / 2.0
    a = np.clip((r_px + 0.9 - dist) / 1.6, 0.0, 1.0)
    return cv2.GaussianBlur((a * 255).astype(np.uint8), (3, 3), 0)


def _deform_skeleton_smooth(sk, nrng, amp_px, grid=3):
    """Плавно деформирует скелет через cv2.remap без склеивания соседних
    петель. Сдвиг поля гладкий (билинейно с сетки grid×grid), после
    remap скелет пересчитывается через skeletonize — это сохраняет
    толщину в 1 px и не даёт петлям слипнуться."""
    h, w = sk.shape
    if h < 8 or w < 8 or amp_px < 0.2:
        return sk

    dx_grid = nrng.uniform(-1.0, 1.0, (grid, grid)).astype(np.float32) * amp_px
    dy_grid = nrng.uniform(-1.0, 1.0, (grid, grid)).astype(np.float32) * amp_px

    mx = cv2.resize(dx_grid, (w, h), interpolation=cv2.INTER_CUBIC)
    my = cv2.resize(dy_grid, (w, h), interpolation=cv2.INTER_CUBIC)

    xx, yy = np.meshgrid(np.arange(w, dtype=np.float32), np.arange(h, dtype=np.float32))
    sk_f = (sk > 0).astype(np.float32)
    warped = cv2.remap(sk_f, xx + mx, yy + my, cv2.INTER_LINEAR, borderValue=0)

    return skeletonize(warped > 0.35)


def _compose_diacritic(mask_u8, target_px):
    """Тело буквы нормируется до target_px, а надстрочный знак ставится
    над ним с фиксированным зазором.

    В сканах у «й» между бревисом и телом бывает зазор почти в половину
    высоты тела; если нормировать всю рамку целиком, тело становится
    мелким, а знак улетает вверх. Здесь зазор задаётся нами.
    Возвращает (маска, высота от верха маски до базовой линии).
    """
    n, labels, stats, _ = cv2.connectedComponentsWithStats(mask_u8, 8)
    if n <= 2:
        return None
    comps = sorted(((int(stats[k, cv2.CC_STAT_AREA]), k) for k in range(1, n)),
                   key=lambda t: -t[0])
    body_k = comps[0][1]
    body_h0 = int(stats[body_k, cv2.CC_STAT_HEIGHT])
    if body_h0 < 4:
        return None
    s = target_px / float(body_h0)

    bx = int(stats[body_k, cv2.CC_STAT_LEFT])
    by = int(stats[body_k, cv2.CC_STAT_TOP])
    bw = int(stats[body_k, cv2.CC_STAT_WIDTH])
    body = (labels == body_k).astype(np.uint8)[by:by + body_h0, bx:bx + bw] * 255
    body_w = max(2, int(round(bw * s)))
    body_r = cv2.resize(body, (body_w, target_px), interpolation=cv2.INTER_AREA)

    marks = []
    for a, k in comps[1:]:
        if a < 6:
            continue
        mx = int(stats[k, cv2.CC_STAT_LEFT])
        my = int(stats[k, cv2.CC_STAT_TOP])
        mw = int(stats[k, cv2.CC_STAT_WIDTH])
        mh = int(stats[k, cv2.CC_STAT_HEIGHT])
        mm = (labels == k).astype(np.uint8)[my:my + mh, mx:mx + mw] * 255
        nm = cv2.resize(mm, (max(1, int(round(mw * s))), max(1, int(round(mh * s)))),
                        interpolation=cv2.INTER_AREA)
        # горизонтальный центр знака сохраняем относительно тела
        off = (mx + mw / 2.0 - (bx + bw / 2.0)) * s
        marks.append((nm, off))
    if not marks:
        return None

    gap = int(round(DIACRITIC_GAP * target_px))
    mark_h = max(nm.shape[0] for nm, _ in marks)
    top_margin = max(0, int(round(0.10 * target_px)))
    out_h = top_margin + mark_h + gap + target_px
    out_w = max([body_w] + [nm.shape[1] for nm, _ in marks])
    canvas = np.zeros((out_h, out_w), np.uint8)

    body_top = out_h - target_px
    xoff = (out_w - body_w) // 2
    canvas[body_top:out_h, xoff:xoff + body_w] = np.maximum(
        canvas[body_top:out_h, xoff:xoff + body_w], body_r)

    for nm, off in marks:
        cx = int(round(out_w / 2.0 + off - nm.shape[1] / 2.0))
        cx = min(max(0, cx), max(0, out_w - nm.shape[1]))
        ty = max(0, body_top - gap - nm.shape[0])
        canvas[ty:ty + nm.shape[0], cx:cx + nm.shape[1]] = np.maximum(
            canvas[ty:ty + nm.shape[0], cx:cx + nm.shape[1]], nm)
    return canvas, out_h


def _load_glyphs(path="data/glyphs/index.json", xh_mm=3.2):
    with open(path, encoding="utf-8") as f:
        index = json.load(f)

    r_px = PEN_MM * RES / 25.4 / 2.0
    extra = int(np.ceil(r_px + 8))

    # медианная высота каждой буквы в сканах — чтобы не выравнивать все
    # строчные под один размер (рука пишет «и» мельче, чем «е»)
    acc = collections.defaultdict(list)
    for g in index:
        if g.get("file") and g.get("height"):
            acc[g["char"]].append(float(g["height"]))
    med_h = {ch: float(np.median(v)) for ch, v in acc.items() if v}
    refs = [med_h[c] for c in LOWER_X if c in med_h]
    xh_ref = float(np.median(refs)) if refs else 39.0

    def _hf_for(ch, hf):
        if ch in XHEIGHT_VAR and ch in med_h:
            return float(np.clip(med_h[ch] / xh_ref, 0.86, 1.18))
        # у заглавных высота в руке одинаковая; разброс «высоты чернил»
        # в сканах — это петли и выносные, а не рост буквы
        if ch.isupper() and ch not in UPPER_DESC:
            return 1.82
        return hf

    by_char = {}
    for g in index:
        if not g.get("file"):
            continue
        img = cv2.imread(os.path.join("data/glyphs", g["file"]), cv2.IMREAD_GRAYSCALE)
        if img is None:
            continue
        ch = g["char"]
        hf, bf = glyph_class(ch)
        hf = _hf_for(ch, hf)
        target_h_mm = hf * xh_mm
        target_px = max(4, int(round(target_h_mm * RES / 25.4)))
        w_px = max(2, int(round(img.shape[1] * target_px / img.shape[0])))

        mask = (img < 245).astype(np.uint8) * 255
        mask = _clean_scan_dust(mask, ch)
        composed = None
        if ch in DIACRITIC_CHARS:
            composed = _compose_diacritic(mask, target_px)
        if composed is not None:
            comp, comp_h = composed
            m = comp > 90
            base_mm = (comp_h + extra) / PX_PER_MM
        else:
            m = cv2.resize(mask, (w_px, target_px), interpolation=cv2.INTER_AREA) > 90
            base_mm = bf * target_h_mm + extra / PX_PER_MM
        m = cv2.morphologyEx(m.astype(np.uint8), cv2.MORPH_CLOSE,
                             cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))) > 0

        m_pad = cv2.copyMakeBorder(m.astype(np.uint8) * 255,
                                   extra, extra, extra, extra,
                                   cv2.BORDER_CONSTANT, value=0)
        sk = skeletonize(m_pad > 0)
        alpha = _pen_from_skeleton(sk)

        by_char.setdefault(ch, []).append(
            Glyph(ch, g["variant"], alpha, base_mm))

        # 1) мелкая упругая деформация (тот же скелет, изгибы чуть другие)
        nr = np.random.default_rng(ord(ch) * 977 + g["variant"] * 131)
        amp = 0.015 * RES / 25.4 if ch in LOOP_HEAVY_CHARS else 0.020 * RES / 25.4
        var_fine = elastic(alpha, nr, amp)
        by_char[ch].append(
            Glyph(ch, g["variant"], var_fine, base_mm))

        # 2) два варианта с плавным сдвигом скелета (реальная разность форм)
        skel_scale = 0.45 if ch in LOOP_HEAVY_CHARS else 1.0
        for c in range(2):
            nr = np.random.default_rng(
                ord(ch) * 977 + g["variant"] * 227 + c * 17)
            amp_skel = (2.0 + 1.5 * c) * skel_scale
            sk_var = _deform_skeleton_smooth(sk, nr, amp_skel, grid=3)
            alpha_var = _pen_from_skeleton(sk_var)
            by_char[ch].append(
                Glyph(ch, g["variant"], alpha_var, base_mm))

    for ch, lst in by_char.items():
        for i, gl in enumerate(lst):
            gl.variant = i

    if "»" not in by_char and "«" in by_char:
        for gl in by_char["«"]:
            by_char.setdefault("»", []).append(
                Glyph("»", gl.variant, cv2.flip(gl.alpha, 1), gl.base_mm))
    return by_char


# набор глифов считается из сканов и стоит ~1–2 с; в окне настроек превью
# перерисовывается на каждое движение ползунка, поэтому кэшируем — но только
# пока не поменялись высота строчных и толщина пера (от них зависит нарезка)
_GLYPH_CACHE = collections.OrderedDict()


def load_glyphs(path="data/glyphs/index.json", xh_mm=3.2):
    key = (os.path.abspath(path), round(float(xh_mm), 3), round(float(PEN_MM), 3))
    hit = _GLYPH_CACHE.get(key)
    if hit is not None:
        _GLYPH_CACHE.move_to_end(key)
        return hit
    data = _load_glyphs(path, xh_mm)
    _GLYPH_CACHE[key] = data
    while len(_GLYPH_CACHE) > 3:
        _GLYPH_CACHE.popitem(last=False)
    return data

def elastic(alpha, nrng, amp_px):
    if amp_px < 0.2:
        return alpha
    h, w = alpha.shape[:2]
    if h < 8 or w < 8:
        return alpha
    gh, gw = 4, 4
    dx = nrng.uniform(-1.0, 1.0, (gh, gw)) * amp_px
    dy = nrng.uniform(-1.0, 1.0, (gh, gw)) * amp_px
    mx = cv2.resize(dx, (w, h), interpolation=cv2.INTER_CUBIC).astype(np.float32)
    my = cv2.resize(dy, (w, h), interpolation=cv2.INTER_CUBIC).astype(np.float32)
    xx, yy = np.meshgrid(np.arange(w, dtype=np.float32), np.arange(h, dtype=np.float32))
    return cv2.remap(alpha, xx + mx, yy + my, cv2.INTER_LINEAR, borderValue=0)


# ---------------------------------------------------------------- локальное направление ink

def _ink_direction(alpha, cx, cy, radius):
    xi, yi = int(round(cx)), int(round(cy))
    r = max(3, int(radius))
    x0 = max(0, xi - r)
    x1 = min(alpha.shape[1], xi + r + 1)
    y0 = max(0, yi - r)
    y1 = min(alpha.shape[0], yi + r + 1)
    if x1 <= x0 or y1 <= y0:
        return None
    sub = alpha[y0:y1, x0:x1]
    m = sub > 50
    if int(m.sum()) < 5:
        return None
    ys, xs = np.where(m)
    xs = xs.astype(np.float64) + x0 - xi
    ys = ys.astype(np.float64) + y0 - yi
    mx = xs.mean()
    my = ys.mean()
    cxx = ((xs - mx) ** 2).mean()
    cyy = ((ys - my) ** 2).mean()
    cxy = ((xs - mx) * (ys - my)).mean()
    tr = cxx + cyy
    det = cxx * cyy - cxy * cxy
    disc = max(0.0, tr * tr / 4.0 - det)
    l1 = tr / 2.0 + disc ** 0.5
    l2 = tr / 2.0 - disc ** 0.5
    if l1 < 1e-6 or (l2 / l1) > 0.60:
        return None
    theta = 0.5 * np.arctan2(2.0 * cxy, cxx - cyy)
    return (float(np.cos(theta)), float(np.sin(theta)))


def _oriented_ink_tangent(alpha, cx, cy, com, anchor_tan, mode, radius):
    local = _ink_direction(alpha, cx, cy, radius)
    if local is None:
        return anchor_tan
    if mode == "entry":
        wx, wy = (com[0] - cx) * 0.5 + 1.0, (com[1] - cy) * 0.5
    else:
        wx, wy = (cx - com[0]) * 0.5 + 1.0, (cy - com[1]) * 0.5
    wn = (wx * wx + wy * wy) ** 0.5
    if wn < 1e-6:
        return anchor_tan
    cos = (local[0] * wx + local[1] * wy) / wn
    if cos < 0:
        local = (-local[0], -local[1])
        cos = -cos
    if cos < 0.35 or local[0] < -0.15:
        return anchor_tan
    bx = 0.70 * local[0] + 0.30 * anchor_tan[0]
    by = 0.70 * local[1] + 0.30 * anchor_tan[1]
    bn = (bx * bx + by * by) ** 0.5 + 1e-9
    return (float(bx / bn), float(by / bn))


def _snap_to_stroke(alpha, pt, x0, y0, radius):
    """Прилипает к гребню штриха (максимум distanceTransform), чтобы
    точка стыка гарантированно лежала на чернилах, а не в поле между
    штрихами."""
    H, W = alpha.shape
    cx = int(round(pt[0] - x0))
    cy = int(round(pt[1] - y0))
    r = max(2, int(radius))
    X0, X1 = max(0, cx - r), min(W, cx + r + 1)
    Y0, Y1 = max(0, cy - r), min(H, cy + r + 1)
    if X1 <= X0 or Y1 <= Y0:
        return pt
    sub = (alpha[Y0:Y1, X0:X1] > 40).astype(np.uint8)
    if int(sub.sum()) < 3:
        return pt
    dt = cv2.distanceTransform(sub, cv2.DIST_L2, 5)
    peak = float(dt.max())
    if peak <= 0.0:
        return pt
    # берём почти самый «толстый» пиксель — это осевая линия штриха;
    # из них ближайший к якорю
    ys, xs = np.where(dt >= 0.95 * peak)
    d2 = (xs + X0 - cx) ** 2 + (ys + Y0 - cy) ** 2
    i = int(d2.argmin())
    return (float(xs[i] + X0 + x0), float(ys[i] + Y0 + y0))


def _stroke_radius_at(alpha, pt, x0, y0, radius):
    """Полутолщина штриха буквы в данной точке (по distance transform).

    По ней конец связки подгоняется под толщину штриха, чтобы круглый
    кончик не выпирал бугром за границу буквы.
    """
    H, W = alpha.shape
    cx = int(round(pt[0] - x0))
    cy = int(round(pt[1] - y0))
    r = max(2, int(radius))
    X0, X1 = max(0, cx - r), min(W, cx + r + 1)
    Y0, Y1 = max(0, cy - r), min(H, cy + r + 1)
    if X1 <= X0 or Y1 <= Y0:
        return None
    sub = (alpha[Y0:Y1, X0:X1] > 40).astype(np.uint8)
    if int(sub.sum()) < 3:
        return None
    dt = cv2.distanceTransform(sub, cv2.DIST_L2, 5)
    py, px = cy - Y0, cx - X0
    h, w = dt.shape
    ys, xs = np.mgrid[max(0, py - 1):min(h, py + 2),
                      max(0, px - 1):min(w, px + 2)]
    if xs.size == 0:
        return None
    val = float(dt[ys, xs].max())
    return val if val > 0.5 else None


def _place_point(gx, gy, x_min, bw_px, xrel, yrel, xh_px, ybase_px, side):
    if gx.size == 0 or bw_px <= 1:
        return None
    target_x = x_min + xrel * bw_px
    target_y = ybase_px - yrel * xh_px
    unit = max(1.0, 0.45 * xh_px)
    dx = (gx - target_x) / unit
    dy = (gy - target_y) / unit
    if side == "left":
        pen = np.maximum(0.0, (gx - target_x) / unit)
    else:
        pen = np.maximum(0.0, (target_x - gx) / unit)
    score = dx * dx + dy * dy + 0.6 * pen
    i = int(score.argmin())
    return (float(gx[i]), float(gy[i]))


def place(acv, gl, x_mm, base_y_mm, rng, nrng, dpi, cfg, sline=1.0,
          word_rot=0.0, word_scale=1.0, word_shear=0.0, is_word_start=False):
    c = _resolve_cfg(cfg)
    k = dpi / 25.4
    s = dpi / RES * sline
    a = gl.alpha
    if abs(s - 1.0) > 1e-3:
        a = cv2.resize(a, (max(1, int(round(a.shape[1] * s))),
                           max(1, int(round(a.shape[0] * s)))),
                       interpolation=cv2.INTER_AREA if s < 1 else cv2.INTER_CUBIC)

    warp_scale = 0.65 if gl.char in LOOP_HEAVY_CHARS else 1.0
    warp_amp = c["warp"] * warp_scale * k * rng.uniform(0.7, 1.3)
    a = elastic(a, nrng, warp_amp)
    h0, w0 = a.shape
    pad = int(round(0.30 * max(h0, w0))) + 2
    a = cv2.copyMakeBorder(a, pad, pad, pad, pad, cv2.BORDER_CONSTANT, value=0)

    j_mult = 0.5 if (gl.char.isupper() or is_word_start) else 1.0
    ang = word_rot + rng.uniform(-c["jitter_rot"] * j_mult, c["jitter_rot"] * j_mult)
    sc = word_scale * rng.uniform(1 - c["jitter_scale"] * j_mult,
                                  1 + c["jitter_scale"] * j_mult)
    shear = word_shear + rng.uniform(-c["jitter_shear"] * j_mult,
                                     c["jitter_shear"] * j_mult)
    bx, by = pad + w0 / 2.0, pad + gl.base_mm * k * sline
    M = cv2.getRotationMatrix2D((bx, by), ang, sc)
    M[0, 1] += shear
    a = cv2.warpAffine(a, M, (a.shape[1], a.shape[0]),
                       flags=cv2.INTER_LINEAR, borderValue=0)

    x0 = int(round(x_mm * k)) - pad
    y0 = int(round((base_y_mm - gl.base_mm * sline) * k)) - pad

    H, W = acv.shape[:2]
    x1, y1 = min(W, x0 + a.shape[1]), min(H, y0 + a.shape[0])
    sx0, sy0 = max(0, -x0), max(0, -y0)
    x0c, y0c = max(0, x0), max(0, y0)
    if x1 <= x0c or y1 <= y0c:
        return None
    sub = a[sy0:sy0 + (y1 - y0c), sx0:sx0 + (x1 - x0c)]
    if sub.size:
        np.maximum(acv[y0c:y1, x0c:x1], sub, out=acv[y0c:y1, x0c:x1])

    ys_all, xs_all = np.where(a > 40)
    if xs_all.size == 0:
        return (None, None, None, None, gl.w_mm, None, None, None)

    bbox_w = float(xs_all.max() - xs_all.min() + 1) / k
    ybase_a = pad + gl.base_mm * k * sline
    xh_k = c["xh"] * k * sline

    body_mask = (ys_all >= ybase_a - 1.15 * xh_k) & (ys_all <= ybase_a + 0.15 * xh_k)
    if gl.char.isupper():
        adv_mm = bbox_w
    else:
        strict_body = (ys_all >= ybase_a - 0.85 * xh_k) & (ys_all <= ybase_a - 0.05 * xh_k)
        if strict_body.any():
            body_xs = xs_all[strict_body]
            adv_mm = float(body_xs.max() - body_xs.min() + 1) / k
        else:
            adv_mm = bbox_w

    # у «б» справа остаётся пустое место (петля уходит вверх), поэтому
    # следующую букву тянем ближе — иначе после «б» читается пробел
    if gl.char == "б":
        adv_mm = max(adv_mm * 0.70, 1.5)

    ybase_px = base_y_mm * k
    xh_px = c["xh"] * k * sline

    if not gl.char.isupper() and body_mask.any():
        gx = xs_all[body_mask] + x0
        gy = ys_all[body_mask] + y0
    else:
        gx = xs_all + x0
        gy = ys_all + y0
    gx_min = float(gx.min())
    bw_px = float(gx.max() - gx.min() + 1)

    sv = source_variant(gl.variant)
    efx, efy, edx, edy = entry_spec(gl.char, sv)
    xfx, xfy, xdx, xdy = exit_spec(gl.char, sv)

    entry_pt = _place_point(gx, gy, gx_min, bw_px, efx, efy, xh_px, ybase_px, "left")
    exit_pt = _place_point(gx, gy, gx_min, bw_px, xfx, xfy, xh_px, ybase_px, "right")

    snap_r = max(3, int(round(1.3 * PEN_MM * dpi / 25.4 * sline)))
    if entry_pt is not None:
        entry_pt = _snap_to_stroke(a, entry_pt, x0, y0, snap_r)
    if exit_pt is not None:
        exit_pt = _snap_to_stroke(a, exit_pt, x0, y0, snap_r)

    # толщина штриха буквы ровно в точке стыка — под неё подгоняем связку
    entry_r = _stroke_radius_at(a, entry_pt, x0, y0, 2 * snap_r) if entry_pt else None
    exit_r = _stroke_radius_at(a, exit_pt, x0, y0, 2 * snap_r) if exit_pt else None

    et_anchor = np.array([edx, edy], dtype=float)
    et_anchor /= np.linalg.norm(et_anchor) + 1e-9
    xt_anchor = np.array([xdx, xdy], dtype=float)
    xt_anchor /= np.linalg.norm(xt_anchor) + 1e-9
    entry_tan = (float(et_anchor[0]), float(et_anchor[1]))
    exit_tan = (float(xt_anchor[0]), float(xt_anchor[1]))

    if c["local_tangent"]:
        if body_mask.any():
            com_a = (float(xs_all[body_mask].mean()), float(ys_all[body_mask].mean()))
        else:
            com_a = (float(xs_all.mean()), float(ys_all.mean()))
        r_local = max(4, int(PEN_MM * dpi / 25.4 * 1.8))
        if entry_pt is not None:
            entry_tan = _oriented_ink_tangent(
                a, entry_pt[0] - x0, entry_pt[1] - y0, com_a,
                entry_tan, "entry", r_local)
        if exit_pt is not None:
            exit_tan = _oriented_ink_tangent(
                a, exit_pt[0] - x0, exit_pt[1] - y0, com_a,
                exit_tan, "exit", r_local)

    return (entry_pt, exit_pt, entry_tan, exit_tan, adv_mm,
            entry_r, exit_r, ybase_px)


# ---------------------------------------------------------------- раскладка

# знаки, которых нет в сканах, но которые встречаются в тексте:
# рисуем их похожей буквой, иначе на месте знака остаётся дырка
GLYPH_FALLBACK = {
    "\u2013": "\u2014",   # – → —
    "\u2019": "\u0027",   # ’ → '
}


def _glyphs(ch, by_char):
    return (by_char.get(ch) or by_char.get(ch.lower())
            or by_char.get(GLYPH_FALLBACK.get(ch, "")))


def measure(s, by_char, cfg):
    c = _resolve_cfg(cfg)
    total = 0.0
    for ch in s:
        if ch == " ":
            total += c["space"]
        else:
            gl = _glyphs(ch, by_char)
            if gl:
                w = sum(g.w_mm for g in gl) / len(gl)
                total += w + c["gap"]
            else:
                total += c["space"] * 0.6 + c["gap"]
    return total


TAG_RE = re.compile(r"<(/?)([hp])>", re.IGNORECASE)


def parse_text(raw):
    """Разметка текста: <h>…</h> — заголовок, <p> — красная строка.

    Возвращает токены: ("w", слово, heading) и ("p",).
    Больше тегов нет намеренно.
    """
    toks = []
    state = {"heading": False}

    def push(chunk):
        for w in chunk.split():
            toks.append(("w", w, state["heading"]))

    pos = 0
    for m in TAG_RE.finditer(raw):
        push(raw[pos:m.start()])
        closing, tag = m.group(1), m.group(2).lower()
        if tag == "p":
            if not closing:
                toks.append(("p",))
        else:
            state["heading"] = (tag == "h" and not closing)
            # закрытие заголовка — конец его строки (заголовок не слипается
            # со следующим)
            if tag == "h" and closing:
                toks.append(("br",))
        pos = m.end()
    push(raw[pos:])
    return toks


def measure_line(items, by_char, cfg):
    """Ширина строки из [(слово, heading), …] в мм."""
    c = _resolve_cfg(cfg)
    total = 0.0
    for i, (w, head) in enumerate(items):
        if i:
            total += c["space"]
        total += measure(w, by_char, c)
    return total


def wrap_lines(text, by_char, avail_mm, cfg):
    """Разбивает текст на строки.

    Возвращает список {"runs": [(слово, heading), …], "indent": bool,
    "align": "left" | "center"}. Заголовок (<h>) всегда занимает свои
    строки, выравнивается по центру и переносится по центру же; размер
    у него такой же, как у обычного текста.
    """
    c = _resolve_cfg(cfg)
    toks = text if isinstance(text, list) else parse_text(text)
    lines = []
    cur = []
    cur_head = False
    cur_indent = False
    # красная строка съедает ширину — переносим с запасом на её максимум,
    # иначе первая строка абзаца выезжает за правое поле
    indent_reserve = float(c.get("para_indent", 0.0)) + \
        float(c.get("para_indent_jitter", 0.0))

    def flush(new_head=False, new_indent=False):
        nonlocal cur, cur_head, cur_indent
        if cur:
            lines.append({
                "runs": cur,
                "indent": bool(cur_indent and not cur_head),
                "align": "center" if cur_head else "left",
            })
        cur, cur_head, cur_indent = [], new_head, new_indent

    for t in toks:
        if t[0] == "p":
            flush(new_indent=True)
            continue
        if t[0] == "br":
            flush()
            continue
        _, w, head = t
        if head != cur_head:
            # заголовок начинается с новой строки и ею же заканчивается
            if cur:
                flush(new_head=head)
            else:
                cur_head = head
        trial = cur + [(w, head)]
        limit = avail_mm - (indent_reserve if cur_indent and not head else 0.0)
        if cur and measure_line(trial, by_char, c) > limit:
            flush(new_head=head)
            trial = [(w, head)]
        cur = trial
    flush()

    if not lines:
        lines.append({"runs": [], "indent": False, "align": "left"})
    return lines


def _limit_tangent(t, chord, max_deg):
    """Ограничивает угол между тангентом и хордой связки."""
    t = np.array(t, dtype=float)
    t /= np.linalg.norm(t) + 1e-9
    chord = np.array(chord, dtype=float)
    chord /= np.linalg.norm(chord) + 1e-9
    dot = float(np.clip(np.dot(t, chord), -1.0, 1.0))
    ang = float(np.arccos(dot))
    mx = float(np.radians(max_deg))
    if ang <= mx:
        return t
    perp = t - chord * dot
    n = np.linalg.norm(perp)
    if n < 1e-6:
        return chord
    perp /= n
    d = ang - mx
    return chord * np.cos(d) + perp * np.sin(d)


def _cubic(p0, p1, p2, p3, n):
    tp = np.linspace(0.0, 1.0, max(2, n))[:, None]
    return ((1 - tp) ** 3 * p0 + 3 * (1 - tp) ** 2 * tp * p1
            + 3 * (1 - tp) * tp ** 2 * p2 + tp ** 3 * p3)


def draw_connector(acv, p0, tan0, p3, tan3, rng, dpi, cfg,
                   r0=None, r3=None, baseline_px=None):
    if p0 is None or p3 is None or tan0 is None or tan3 is None:
        return
    c = _resolve_cfg(cfg)
    k = dpi / 25.4
    xh_px = c["xh"] * k
    x0, y0 = p0
    x1, y1 = p3
    dx = x1 - x0
    dy = y1 - y0
    gap = (dx * dx + dy * dy) ** 0.5
    if gap < 2:
        return
    if gap < c["connect_min_gap"] * xh_px:
        return
    if gap > c["connect_max_gap"] * xh_px:
        return

    chord = np.array([dx, dy]) / gap
    t0 = _limit_tangent(tan0, chord, 42.0)
    t3 = _limit_tangent(tan3, chord, 42.0)

    r_pen = PEN_MM * dpi / 25.4 / 2.0
    P0 = np.array([x0, y0], dtype=float)
    P3 = np.array([x1, y1], dtype=float)

    # Связка мягко провисает под хордой: у букв на строке идёт по низу,
    # а не перекладиной поверх них. Величина провиса от длины связки.
    d = min(0.45 * gap, 0.65 * xh_px)
    d = max(d, 2.0)
    d *= rng.uniform(0.90, 1.10)

    sag = max(c.get("conn_sag", 0.0) * gap, 0.22 * gap)
    sag *= rng.uniform(0.80, 1.20)
    sag = min(sag, 0.55 * d)
    if baseline_px is not None:
        # не проваливаемся заметно ниже строки
        sag = min(sag, max(0.0, baseline_px + 0.15 * xh_px - max(y0, y1)))

    P1 = P0 + t0 * d + np.array([0.0, sag])
    P2 = P3 - t3 * d + np.array([0.0, sag])
    pts_f = _cubic(P0, P1, P2, P3, max(24, int(gap * 2.0)))

    margin = int(np.ceil(r_pen * 3.0)) + 4
    bx0 = max(0, int(pts_f[:, 0].min()) - margin)
    by0 = max(0, int(pts_f[:, 1].min()) - margin)
    bx1 = min(acv.shape[1], int(pts_f[:, 0].max()) + margin + 1)
    by1 = min(acv.shape[0], int(pts_f[:, 1].max()) + margin + 1)
    if bx1 <= bx0 or by1 <= by0:
        return

    # концы подгоняем под фактическую толщину штриха буквы — тогда
    # круглый кончик не вылезает бугром за её границу
    f0 = 1.0 if not r0 else min(1.0, max(0.30, 0.85 * r0 / r_pen))
    f3 = 1.0 if not r3 else min(1.0, max(0.30, 0.85 * r3 / r_pen))

    conn_scale = float(c.get("conn_scale", 0.92))
    profile = np.zeros((by1 - by0, bx1 - bx0), np.uint8)
    N = len(pts_f) - 1
    for i in range(len(pts_f)):
        t = i / max(1, N)
        weight = 1.0 - (1.0 - conn_scale) * (np.sin(np.pi * t) ** 1.3)
        if t < 0.15:
            weight *= f0 + (1.0 - f0) * (t / 0.15)
        elif t > 0.85:
            weight *= f3 + (1.0 - f3) * ((1.0 - t) / 0.15)
        r_cur = max(0.7, r_pen * weight)
        cv2.circle(profile,
                   (int(round(pts_f[i][0] - bx0)),
                    int(round(pts_f[i][1] - by0))),
                   max(1, int(round(r_cur))), 255, -1, cv2.LINE_AA)

    soft = float(c.get("conn_soft", 0.6))
    if soft > 0:
        profile = cv2.GaussianBlur(profile, (3, 3), soft)

    region = acv[by0:by1, bx0:bx1]
    np.maximum(region, profile, out=region)


def add_ink_texture(acv, nrng, texture_strength=0.06,
                    break_density=0.05, break_attenuation=0.45):
    if texture_strength <= 0 and break_density <= 0:
        return acv
    if acv.max() == 0:
        return acv
    h, w = acv.shape
    out = acv.astype(np.float32)

    if texture_strength > 0:
        sh = max(4, h // 20)
        sw = max(4, w // 20)
        noise_small = nrng.normal(0, 1, (sh, sw)).astype(np.float32)
        noise = cv2.resize(noise_small, (w, h), interpolation=cv2.INTER_CUBIC)
        peak = np.abs(noise).max() + 1e-6
        noise = noise / peak * texture_strength
        out *= (1.0 + noise)

    if break_density > 0:
        ys, xs = np.where(acv > 100)
        n_total = len(ys)
        if n_total > 100:
            lap = cv2.Laplacian(acv, cv2.CV_32F)
            weight = np.abs(lap[ys, xs]) + 0.1
            weight /= (weight.sum() + 1e-9)
            n_breaks = max(1, int(break_density * n_total / 60))
            n_breaks = min(n_breaks, n_total)
            idx = nrng.choice(n_total, size=n_breaks, replace=False, p=weight)
            for i in idx:
                cy, cx = int(ys[i]), int(xs[i])
                r = int(nrng.integers(1, 3))
                y0, y1 = max(0, cy - r), min(h, cy + r + 1)
                x0, x1 = max(0, cx - r), min(w, cx + r + 1)
                yy, xx = np.mgrid[y0:y1, x0:x1]
                dist = ((yy - cy) ** 2 + (xx - cx) ** 2) ** 0.5
                fade = np.clip(1.0 - dist / (r + 0.5), 0.0, 1.0)
                out[y0:y1, x0:x1] *= (1.0 - break_attenuation * fade)

    return np.clip(out, 0, 255).astype(np.uint8)


def draw_line(acv, line, by_char, rng, nrng, dpi, cfg, left_mm, base_mm,
              indent_mm=0.0, sag_mm=0.0):
    c = _resolve_cfg(cfg)
    runs = [(line, False)] if isinstance(line, str) else list(line)
    chars = []
    for i, (w, head) in enumerate(runs):
        if i:
            chars.append((" ", False))
        for ch in w:
            chars.append((ch, head))
    line_w = max(1.0, measure_line(runs, by_char, c))

    x = left_mm + indent_mm + rng.uniform(-0.4, 1.2)
    slope = rng.uniform(-c["slope"], c["slope"])
    sline = rng.uniform(1 - c["line_scale"], 1 + c["line_scale"])
    recent = collections.deque(maxlen=3)
    prev_exit = None
    prev_exit_tan = None
    prev_exit_r = None
    prev_ch = " "

    # завал к концу строки: уровень задаётся на весь лист (см. main), как
    # и гуляние левого края — строка лишь повторяет текущий наклон руки
    sag_off_scale = sag_mm * rng.uniform(0.8, 1.2)

    word_bj = 0.0

    def new_word():
        nonlocal word_bj
        # общий сдвиг всей строки на слово, а не каждой буквы отдельно:
        # иначе строка «плывёт» волной внутри слова
        word_bj = rng.uniform(-c["baseline_jitter"], c["baseline_jitter"])
        return (rng.uniform(-c["word_rot"], c["word_rot"]),
                rng.uniform(1 - c["word_scale"], 1 + c["word_scale"]),
                rng.uniform(-c["word_shear"], c["word_shear"]))

    w_rot, w_scale, w_shear = new_word()

    for ch, is_head in chars:
        if ch == " ":
            x += c["space"] * rng.uniform(0.8, 1.35)
            prev_exit = None
            prev_exit_tan = None
            prev_exit_r = None
            prev_ch = " "
            w_rot, w_scale, w_shear = new_word()
            continue
        variants = _glyphs(ch, by_char)
        if not variants:
            x += c["space"] * 0.6
            prev_exit = None
            prev_exit_tan = None
            prev_exit_r = None
            prev_ch = ch
            continue

        is_word_start = (prev_ch == " ")
        can_connect = (
            prev_exit is not None
            and prev_ch.isalpha()
            and ch.isalpha()
            and prev_ch.islower()
            and ch.islower()
            and prev_ch not in NO_EXIT_CONNECT
        )
        if prev_ch == ch:
            will_connect = can_connect and (rng.random() < c["connect"] * 0.35)
        else:
            will_connect = can_connect and (rng.random() < c["connect"])

        if prev_ch != " " and prev_ch.isalpha() and ch.isalpha():
            if will_connect:
                x += c["gap"] * rng.uniform(1.05, 1.30)
            else:
                x += c["gap"] * rng.uniform(1.20, 1.55)
        elif prev_ch != " ":
            x += c["gap"] * rng.uniform(0.95, 1.35)

        pool = [g for g in variants if g.variant not in recent] or list(variants)
        gl = rng.choice(pool)
        recent.append(gl.variant)

        bj_mult = 0.5 if (ch.isupper() or is_word_start) else 1.0
        if sag_off_scale != 0.0:
            prog = min(1.0, max(0.0, (x - left_mm) / line_w))
            sag_off = sag_off_scale * (prog ** 1.5)
        else:
            sag_off = 0.0
        base_y = (base_mm + slope * (x - left_mm) + sag_off
                  + word_bj * bj_mult
                  + rng.uniform(-0.3, 0.3) * c["baseline_jitter"] * bj_mult)
        res = place(acv, gl, x, base_y, rng, nrng, dpi, c, sline,
                    word_rot=w_rot,
                    word_scale=w_scale,
                    word_shear=w_shear,
                    is_word_start=is_word_start)
        if res is None:
            prev_exit = None
            prev_exit_tan = None
            prev_exit_r = None
            x += gl.w_mm * sline
        else:
            (entry_pt, exit_pt, entry_tan, exit_tan, adv,
             entry_r, exit_r, ybase_px) = res
            if will_connect and entry_pt is not None:
                draw_connector(acv, prev_exit, prev_exit_tan,
                               entry_pt, entry_tan, rng, dpi, c,
                               r0=prev_exit_r, r3=entry_r,
                               baseline_px=ybase_px)
            prev_exit = exit_pt
            prev_exit_tan = exit_tan
            prev_exit_r = exit_r
            x += adv
        prev_ch = ch
    return acv


# ---------------------------------------------------------------- фон

def rules_background(w_mm, h_mm, dpi, line_mm, first_mm):
    W, H = int(w_mm * dpi / 25.4), int(h_mm * dpi / 25.4)
    img = np.full((H, W, 3), 255, np.uint8)
    k = dpi / 25.4
    y = first_mm
    while y < h_mm - 5:
        cv2.line(img, (0, int(y * k)), (W, int(y * k)), (214, 214, 214),
                 max(1, int(0.22 * k)))
        y += line_mm
    return img


def background_file(path, dpi, w_mm, h_mm):
    img = cv2.imread(path, cv2.IMREAD_GRAYSCALE)
    if img is None:
        raise SystemExit(f"не могу открыть фон: {path}")
    W, H = int(w_mm * dpi / 25.4), int(h_mm * dpi / 25.4)
    if img.shape[::-1] != (W, H):
        img = cv2.resize(img, (W, H), interpolation=cv2.INTER_AREA)
    return cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)


# ---------------------------------------------------------------- main

def main(argv=None):
    ap = argparse.ArgumentParser(description="Рукописный текст без фона")
    ap.add_argument("--text", default="examples/text.txt")
    ap.add_argument("--text-str", default=None)
    ap.add_argument("--out", default="out/page.pdf")
    ap.add_argument("--format", choices=sorted(FORMATS), default="a5")
    ap.add_argument("--dpi", type=int, default=300)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--preset", choices=sorted(PRESETS), default="natural")
    ap.add_argument("--connect", type=float, default=None)
    ap.add_argument("--no-connect", action="store_true")
    ap.add_argument("--deform", type=float, default=None)
    ap.add_argument("--no-local-tangent", action="store_true",
                    help="не использовать локальное направление ink")
    ap.add_argument("--first", type=float, default=22.0)
    ap.add_argument("--line", type=float, default=8.0)
    ap.add_argument("--left", type=float, default=20.0)
    ap.add_argument("--drift", type=float, default=8.0,
                    help="гуляние левого края строки, мм (0 — выключить)")
    ap.add_argument("--no-drift", action="store_true",
                    help="выключить гуляние левого края")
    ap.add_argument("--sag", type=float, default=None,
                    help="завал строки к концу, мм (0 — выключить)")
    ap.add_argument("--margin-jitter", type=float, default=None,
                    help="случайный сдвиг полей страницы, мм")
    ap.add_argument("--heading", type=float, default=None,
                    help="оставлено для совместимости: заголовок теперь "
                         "того же размера, что и текст")
    ap.add_argument("--indent", type=float, default=None,
                    help="отступ красной строки (<p>), мм")
    ap.add_argument("--indent-jitter", type=float, default=None,
                    help="разброс отступа красной строки, мм")
    ap.add_argument("--right", type=float, default=10.0)
    ap.add_argument("--bottom", type=float, default=10.0)
    ap.add_argument("--xh", type=float, default=3.4)
    ap.add_argument("--pen", type=float, default=0.38)
    ap.add_argument("--gap", type=float, default=0.45)
    ap.add_argument("--space", type=float, default=3.4)
    ap.add_argument("--ink", default="38,45,62")
    ap.add_argument("--pages", type=int, default=0)
    ap.add_argument("--rules", action="store_true")
    ap.add_argument("--bg", default=None)
    args = ap.parse_args(argv)

    global PEN_MM
    PEN_MM = args.pen

    by_char = load_glyphs(xh_mm=args.xh)
    print(f"букв в наборе: {len(by_char)}, форм: {sum(len(v) for v in by_char.values())}")

    rng = random.Random(args.seed)
    nrng = np.random.default_rng(args.seed)
    ink = np.array([int(v) for v in args.ink.split(",")], np.float32)

    cfg = {**DEFAULT_CFG, **PRESETS[args.preset]}
    cfg["gap"] = args.gap
    cfg["space"] = args.space
    cfg["xh"] = args.xh
    if args.connect is not None:
        cfg["connect"] = max(0.0, min(1.0, args.connect))
    if args.no_connect:
        cfg["connect"] = 0.0
    if args.no_local_tangent:
        cfg["local_tangent"] = False
    if args.deform is not None:
        for key in ("warp", "jitter_rot", "jitter_scale", "jitter_shear",
                    "word_rot", "word_scale", "word_shear", "baseline_jitter"):
            cfg[key] = cfg[key] * args.deform
    if args.sag is not None:
        cfg["line_sag"] = max(0.0, args.sag)
    if args.margin_jitter is not None:
        cfg["page_margin_jitter"] = max(0.0, args.margin_jitter)
    if args.heading is not None:
        # размер заголовка больше не масштабируется — оставлено, чтобы
        # старые конфиги tune.py не падали
        cfg["heading_scale"] = 1.0
    if args.indent is not None:
        cfg["para_indent"] = max(0.0, args.indent)
    if args.indent_jitter is not None:
        cfg["para_indent_jitter"] = max(0.0, args.indent_jitter)
    cfg = _resolve_cfg(cfg)

    if args.text_str is not None:
        text = " ".join(args.text_str.split())
    else:
        with open(args.text, encoding="utf-8-sig") as f:
            text = " ".join(f.read().split())

    w_mm, h_mm = FORMATS[args.format]
    avail = w_mm - args.left - args.right - 2.5
    all_lines = wrap_lines(text, by_char, avail, cfg)

    per_page = max(1, int((h_mm - args.bottom - args.first) // args.line) + 1)
    n_pages = (len(all_lines) + per_page - 1) // per_page
    if args.pages:
        n_pages = min(n_pages, args.pages)
    print(f"строк: {len(all_lines)}, на страницу: {per_page}, страниц: {n_pages}")

    drift_max = 0.0 if args.no_drift else max(0.0, args.drift)
    drift = 0.0
    vel = 0.0
    # завал концов строк — медленный процесс: рука «не заметила», как концы
    # поехали вниз, потом выправлялась. Тот же случайный ход с возвратом к
    # нулю, что у дрейфа края, только шаг — на строку. Начало у каждого листа своё.
    sag_max = max(0.0, float(cfg.get("line_sag", 0.0)))
    first_line = True
    pages = []
    for p in range(n_pages):
        chunk = all_lines[p * per_page:(p + 1) * per_page]
        if args.bg:
            base_img = background_file(args.bg, args.dpi, w_mm, h_mm)
        elif args.rules:
            base_img = rules_background(w_mm, h_mm, args.dpi, args.line, args.first)
        else:
            base_img = np.full((int(h_mm * args.dpi / 25.4),
                                int(w_mm * args.dpi / 25.4), 3), 255, np.uint8)

        acv = np.zeros(base_img.shape[:2], np.uint8)
        # каждый лист начинается с собственного сдвига полей: тетрадь
        # не лежит в сканере идеально ровно
        mj = float(cfg.get("page_margin_jitter", 0.0))
        top_off = rng.uniform(-mj, mj) if mj > 0.0 else 0.0
        lo = -(args.first - 10.0)
        hi = h_mm - args.bottom - args.first - (len(chunk) - 1) * args.line
        if hi > lo:
            top_off = max(lo, min(hi, top_off))
        # завал строк на новом листе начинается заново, со своим характером
        sag = 0.0
        svel = 0.0
        for i, line in enumerate(chunk):
            if drift_max > 0.0 and not first_line:
                if rng.random() < 0.16:
                    vel = -vel * rng.uniform(0.45, 1.0)
                vel += -0.085 * drift + rng.uniform(-0.45, 0.45)
                vel = max(-2.0, min(2.0, vel))
                drift += vel
                drift = max(-drift_max, min(drift_max, drift))
            first_line = False
            if sag_max > 0.0:
                if rng.random() < 0.15:
                    svel = -svel * rng.uniform(0.4, 1.0)
                # «потуга исправить»: завал стал заметным — рука тянет концы
                # обратно, иногда перегибая в другую сторону
                if abs(sag) > 0.45 * sag_max and rng.random() < 0.45:
                    svel += -np.sign(sag) * rng.uniform(0.25, 0.7)
                svel += -0.045 * sag + rng.uniform(-0.40, 0.40)
                svel = max(-0.8, min(0.8, svel))
                sag += svel
                # у края не залипаем, а мягко отталкиваемся — иначе
                # несколько строк подряд получают ровно один и тот же завал
                if sag > sag_max:
                    sag = sag_max - (sag - sag_max) * 0.5
                    svel = -abs(svel) * 0.3
                elif sag < -0.6 * sag_max:
                    sag = -0.6 * sag_max - (sag + 0.6 * sag_max) * 0.5
                    svel = abs(svel) * 0.3
            base = args.first + top_off + i * args.line
            # красная строка: отступ каждый раз чуть свой, как у живой руки
            if line["indent"]:
                jit = float(cfg.get("para_indent_jitter", 0.0))
                ind = cfg["para_indent"] + (rng.uniform(-jit, jit) if jit > 0 else 0.0)
                ind = max(2.0, ind)
            else:
                ind = 0.0
            if line.get("align") == "center":
                # заголовок: рисуем в отдельный слой и ставим по центру
                # полосы набора — по фактическим чернилам, а не по оценке
                layer = np.zeros_like(acv)
                draw_line(layer, line["runs"], by_char, rng, nrng, args.dpi,
                          cfg, 0.0, base, indent_mm=0.0, sag_mm=0.0)
                ys, xs = np.where(layer > 0)
                if xs.size:
                    cx = (args.left + avail / 2.0) * args.dpi / 25.4
                    shift = int(round(cx - (xs.min() + xs.max()) / 2.0))
                    if shift > 0:
                        acv[:, shift:] = np.maximum(acv[:, shift:],
                                                    layer[:, :layer.shape[1] - shift])
                    elif shift < 0:
                        acv[:, :layer.shape[1] + shift] = np.maximum(
                            acv[:, :layer.shape[1] + shift], layer[:, -shift:])
                    else:
                        np.maximum(acv, layer, out=acv)
            else:
                draw_line(acv, line["runs"], by_char, rng, nrng, args.dpi, cfg,
                          args.left + drift, base,
                          indent_mm=ind, sag_mm=sag)

        acv = add_ink_texture(
            acv, nrng,
            texture_strength=cfg.get("ink_texture", 0.06),
            break_density=cfg.get("ink_breaks", 0.05),
        )

        a = (acv.astype(np.float32) / 255.0)[..., None]
        canvas = (base_img.astype(np.float32) * (1 - a) + ink * a).astype(np.uint8)
        pages.append(canvas)

    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    ims = [Image.fromarray(p) for p in pages]
    ims[0].save(args.out, "PDF", resolution=args.dpi, save_all=True,
                append_images=ims[1:])
    stem = os.path.splitext(args.out)[0]
    for i, im in enumerate(ims, 1):
        im.save(f"{stem}_p{i}.png")
    print("готово:", args.out, f"(превью: {stem}_p1.png)")


if __name__ == "__main__":
    main()