# -*- coding: utf-8 -*-
"""
vector.py — векторный (SVG) вывод того же рукописного текста, что рисует
render.py. Отдельный скрипт: существующие файлы проекта не меняются,
render.py используется как библиотека.

Что делает:
    * берёт те же глифы (data/glyphs/index.json), те же варианты формы;
    * из маски каждого глифа достаёт ОСЕВУЮ линию (скелет) — это то, что
      рисует перо, а не обводка штриха;
    * раскладывает текст тем же движком (переносы, дрейф края, завал строки,
      отступы, наклон/размер слова, связки кубическими Безье);
    * пишет SVG в миллиметрах, страница = физический лист A5/A4.

Такой SVG можно открыть в Inkscape, загрузить в софт плоттера или
скормить vpype/vpype-gcode. Штрих будет одинарной линией — именно то,
что нужно для ручки в держателе 3D-принтера. Обводки (контуры) не
используются: potrace/Inkscape Trace Bitmap здесь не подходят.

Примеры:
    python vector.py --text letter.txt --out out/letter.svg
    python vector.py --text conspect.txt --out out/conspect.svg --pages 1
    python vector.py --text-str "Привет" --preview

Несколько страниц: при N > 1 файлы называются <out>_p1.svg, <out>_p2.svg …
Префикс вывода можно задать как out/conspect (без .svg).

В SVG только штрихи, без фона и без «толщины»: линию рисует сама ручка.
Начало координат — левый верхний угол листа, единицы — миллиметры
(viewBox 0 0 148 210 для A5), поэтому софту плоттера ничего пересчитывать
не нужно. Флаг --frame добавляет тонкую рамку и метки для калибровки
положения листа на столе.

Ender 3 S1 (стол 220×220) вмещает A5 (148×210); A4 (210×297) — нет.
Подъём пера на жёстком держателе должен быть 2–3 мм, иначе при переездах
ручка будет чертить по бумаге.

Настройки берутся из data/tune_cfg.json (как в handwrite.py), CLI их
перекрывает. Для печати на уже отпечатанных линейках поставьте
--margin-jitter 0, чтобы поля не гуляли.
"""

import argparse
import collections
import json
import math
import os
import random

import cv2
import numpy as np
from skimage.morphology import skeletonize

import render

# внутреннее разрешение векторной раскладки: то же 600 dpi, в котором
# render хранит глифы. Всё считается в пикселях, в SVG переводится в мм.
VEC_DPI = 600
K = VEC_DPI / 25.4               # px на мм
PX = render.PX_PER_MM            # = K, но через render — чтобы не разъезжаться

CFG_PATH = os.path.join("data", "tune_cfg.json")

# параметры страницы, которые лежат в tune_cfg.json рядом с параметрами рендера
PAGE_KEYS = ("first", "line", "left", "right", "drift")

# скелет: веточки короче этого (px) считаем шумом скелетонизации
SPUR_MAX = 4
# два сегмента скелета с общим концом ближе этого (px) склеиваем в один штрих
CHAIN_TOL = 1.6
# упрощение полилинии (px); 0.55 px ≈ 0.023 мм
RDP_EPS = 1.15


# ---------------------------------------------------------------- скелет


def _adjacency(sk):
    """8-связный граф пикселей скелета. Координаты — (y, x)."""
    pts = set(map(tuple, np.argwhere(sk)))
    adj = {p: set() for p in pts}
    for (y, x) in pts:
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                if dy == 0 and dx == 0:
                    continue
                q = (y + dy, x + dx)
                if q in adj:
                    adj[(y, x)].add(q)
    return adj


def _prune_spurs(adj, max_len=SPUR_MAX, passes=3):
    """Убирает короткие отростки, оставшиеся от скелетонизации толстого
    штриха. Не трогает отдельные точки (точки над ё/й, знаки препинания)."""
    for _ in range(passes):
        removed = set()
        for p in list(adj.keys()):
            if len(adj[p]) != 1:
                continue
            path = [p]
            prev, cur = None, p
            junction = False
            while len(path) <= max_len:
                nxt = [q for q in adj[cur] if q != prev]
                if len(nxt) != 1:
                    break
                q = nxt[0]
                if len(adj[q]) >= 3:
                    junction = True
                    break
                path.append(q)
                prev, cur = cur, q
            if junction and len(path) <= max_len:
                removed.update(path)
        if not removed:
            break
        for p in removed:
            for q in adj.get(p, ()):
                adj[q].discard(p)
            adj.pop(p, None)


def _decompose(adj):
    """Граф скелета → список пиксельных путей между узлами (ветви).
    Узлы — концы (степень 1) и перекрёстки (степень ≥ 3)."""
    nodes = {p for p in adj if len(adj[p]) != 2}
    used = set()
    paths = []

    def edge(a, b):
        return (a, b) in used

    def mark(a, b):
        used.add((a, b))
        used.add((b, a))

    for n in nodes:
        for nb in adj[n]:
            if edge(n, nb):
                continue
            path = [n, nb]
            mark(n, nb)
            prev, cur = n, nb
            while cur not in nodes:
                nxt = [q for q in adj[cur] if q != prev]
                if not nxt:
                    break
                q = nxt[0]
                path.append(q)
                mark(cur, q)
                prev, cur = cur, q
            paths.append(path)

    # оставшиеся рёбра — чистые замкнутые петли без узлов
    for p in list(adj.keys()):
        for nb in adj[p]:
            if edge(p, nb):
                continue
            path = [p]
            prev, cur = None, p
            while True:
                nxt = [q for q in adj[cur] if q != prev]
                if not nxt:
                    break
                q = nxt[0]
                if q == path[0]:
                    mark(cur, q)
                    break
                path.append(q)
                mark(cur, q)
                prev, cur = cur, q
            if len(path) >= 3:
                paths.append(path)
    return paths


def _smooth(points, sigma=1.1):
    """Лёгкое сглаживание вдоль линии: убирает пиксельную «лесенку»
    скелета, но не форму штриха."""
    n = len(points)
    if n < 4:
        return points
    r = int(math.ceil(3 * sigma))
    x = np.arange(-r, r + 1)
    ker = np.exp(-(x * x) / (2 * sigma * sigma))
    ker /= ker.sum()
    pad = min(r, n - 1)
    out = points.copy()
    for c in range(2):
        v = np.concatenate([np.full(pad, points[0, c]),
                            points[:, c],
                            np.full(pad, points[-1, c])])
        sm = np.convolve(v, ker, mode="same")
        out[:, c] = sm[pad:pad + n]
    out[0], out[-1] = points[0], points[-1]
    return out


def _rdp(points, eps):
    """Ramer–Douglas–Peucker для полилинии (N×2)."""
    if len(points) < 3:
        return points
    keep = np.zeros(len(points), bool)
    keep[0] = keep[-1] = True
    stack = [(0, len(points) - 1)]
    while stack:
        i, j = stack.pop()
        if j <= i + 1:
            continue
        a, b = points[i], points[j]
        ab = b - a
        n = float(np.hypot(*ab))
        if n < 1e-9:
            dist = np.hypot(*(points[i + 1:j] - a).T)
        else:
            d = points[i + 1:j] - a
            dist = np.abs(d[:, 0] * ab[1] - d[:, 1] * ab[0]) / n
        k = int(np.argmax(dist))
        if dist[k] > eps:
            m = i + 1 + k
            keep[m] = True
            stack.append((i, m))
            stack.append((m, j))
    return points[keep]


def _chain(paths, tol=CHAIN_TOL):
    """Склеивает ветви, у которых совпадают концы, чтобы плоттер поднимал
    перо реже. Через сам перекрёсток перо не проезжает — концы только
    соприкасаются."""
    segs = [np.asarray(p, np.float64) for p in paths if len(p)]
    used = [False] * len(segs)
    out = []
    for i in range(len(segs)):
        if used[i]:
            continue
        used[i] = True
        cur = segs[i].copy()
        changed = True
        while changed:
            changed = False
            for j in range(len(segs)):
                if used[j]:
                    continue
                s = segs[j]
                if np.hypot(*(cur[-1] - s[0])) <= tol:
                    cur = np.vstack([cur, s[1:]])
                elif np.hypot(*(cur[-1] - s[-1])) <= tol:
                    cur = np.vstack([cur, s[::-1][1:]])
                elif np.hypot(*(cur[0] - s[-1])) <= tol:
                    cur = np.vstack([s[:-1], cur])
                elif np.hypot(*(cur[0] - s[0])) <= tol:
                    cur = np.vstack([s[::-1][:-1], cur])
                else:
                    continue
                used[j] = True
                changed = True
                break
        out.append(cur)
    cleaned = []
    for pl in out:
        keep = np.ones(len(pl), bool)
        keep[1:] = np.hypot(*(np.diff(pl, axis=0).T)) > 1e-6
        cleaned.append(pl[keep])
    return cleaned


def skeleton_strokes(alpha, eps=RDP_EPS):
    """Маска глифа → список осевых полилиний в пикселях (x, y).

    В отличие от трассировки контуров, здесь одна линия на штрих — то,
    что физически рисует ручка.
    """
    mask = alpha > 100
    if not mask.any():
        return []
    sk = skeletonize(mask)
    adj = _adjacency(sk)
    if not adj:
        return []
    _prune_spurs(adj)
    if not adj:
        return []
    paths = _decompose(adj)
    if not paths:
        paths = [[p] for p in adj]
    out = []
    for path in paths:
        pts = np.array([(x, y) for (y, x) in path], np.float64)
        if len(pts) > 3:
            pts = _smooth(pts, 1.1)
        pts = _rdp(pts, eps)
        out.append(pts)
    return _chain(out)


_GLYPH_STROKES = {}


def glyph_strokes(gl):
    """Кэш скелетов: ключ — (символ, номер формы)."""
    key = (gl.char, gl.variant)
    hit = _GLYPH_STROKES.get(key)
    if hit is None:
        hit = skeleton_strokes(gl.alpha)
        _GLYPH_STROKES[key] = hit
    return hit


# ---------------------------------------------------------------- деформация


def _warp_points(pts, nrng, amp, extent):
    """Плавная случайная деформация точек — аналог render.elastic, но для
    полилиний. amp в пикселях, extent = (w, h) в пикселях."""
    if amp < 0.15 or len(pts) < 3:
        return pts
    w, h = max(1.0, extent[0]), max(1.0, extent[1])
    g = 4
    gx = nrng.uniform(-1.0, 1.0, (g, g)) * amp
    gy = nrng.uniform(-1.0, 1.0, (g, g)) * amp

    u = np.clip(pts[:, 0] / w, 0.0, 1.0) * (g - 1)
    v = np.clip(pts[:, 1] / h, 0.0, 1.0) * (g - 1)
    i0 = np.floor(u).astype(int)
    j0 = np.floor(v).astype(int)
    i1 = np.clip(i0 + 1, 0, g - 1)
    j1 = np.clip(j0 + 1, 0, g - 1)
    fu = u - i0
    fv = v - j0

    def sample(field):
        a = field[j0, i0]
        b = field[j0, i1]
        c = field[j1, i0]
        d = field[j1, i1]
        return (a * (1 - fu) + b * fu) * (1 - fv) + (c * (1 - fu) + d * fu) * fv

    dx = sample(gx)
    dy = sample(gy)
    # remap(x + mx, y + my): особенность исходной точки оказывается в p - m(p)
    return pts - np.column_stack([dx, dy])


# ---------------------------------------------------------------- раскладка


def _unit(v):
    n = float(np.hypot(v[0], v[1]))
    if n < 1e-9:
        return np.array([1.0, 0.0])
    return np.asarray(v, float) / n


def _ink_tangent(pts, p, com, anchor, radius):
    """Направление штриха рядом с точкой стыка (PCA по скелету)."""
    d = pts - p
    m = (d * d).sum(axis=1) <= radius * radius
    if int(m.sum()) < 6:
        return anchor
    sub = pts[m]
    sub = sub - sub.mean(axis=0)
    cov = sub.T @ sub / max(1, len(sub) - 1)
    w, v = np.linalg.eigh(cov)
    if w[1] <= 1e-9 or w[0] / w[1] > 0.55:
        return anchor
    loc = _unit(v[:, 1])
    if float(np.dot(loc, p - com)) < 0.0:
        loc = -loc
    cos = float(np.dot(loc, anchor))
    if cos < 0.35 or loc[0] < -0.15:
        return anchor
    return _unit(0.7 * loc + 0.3 * anchor)


def place_glyph(gl, x_mm, base_y_mm, rng, nrng, cfg, sline=1.0,
                word_rot=0.0, word_scale=1.0, word_shear=0.0,
                is_word_start=False):
    """Кладёт глиф и возвращает его осевые линии в пикселях страницы +
    точки/направления стыков и ширину продвижения — контракт render.place()."""
    c = render._resolve_cfg(cfg)
    a = gl.alpha
    s = VEC_DPI / render.RES * sline

    w_scaled = a.shape[1] * s
    h_scaled = a.shape[0] * s
    pad = int(round(0.30 * max(h_scaled, w_scaled))) + 2

    warp_scale = 0.65 if gl.char in render.LOOP_HEAVY_CHARS else 1.0
    amp_px = c["warp"] * warp_scale * K * rng.uniform(0.7, 1.3)

    strokes = []
    for st in glyph_strokes(gl):
        p = st * s
        p = _warp_points(p, nrng, amp_px, (w_scaled, h_scaled))
        p = p + pad
        strokes.append(p)

    bx = pad + w_scaled / 2.0
    by = pad + gl.base_mm * K * sline
    j_mult = 0.5 if (gl.char.isupper() or is_word_start) else 1.0
    ang = word_rot + rng.uniform(-c["jitter_rot"] * j_mult, c["jitter_rot"] * j_mult)
    sc = word_scale * rng.uniform(1 - c["jitter_scale"] * j_mult,
                                  1 + c["jitter_scale"] * j_mult)
    shear = word_shear + rng.uniform(-c["jitter_shear"] * j_mult,
                                     c["jitter_shear"] * j_mult)

    rad = math.radians(ang)
    A = sc * math.cos(rad)
    B = sc * math.sin(rad)
    tx = (1.0 - A) * bx - B * by
    ty = B * bx + (1.0 - A) * by

    def xf(p):
        x = A * p[:, 0] + (B + shear) * p[:, 1] + tx
        y = -B * p[:, 0] + A * p[:, 1] + ty
        return np.column_stack([x, y])

    x0 = round(x_mm * K) - pad
    y0 = round((base_y_mm - gl.base_mm * sline) * K) - pad

    page = []
    for p in strokes:
        q = xf(p)
        q[:, 0] += x0
        q[:, 1] += y0
        page.append(q)

    if not page:
        return (None, None, None, None, gl.w_mm, None, None, None, [])

    allp = np.vstack(page)
    xs_all, ys_all = allp[:, 0], allp[:, 1]
    xh_px = c["xh"] * K * sline
    ybase_px = base_y_mm * K

    body = ((ys_all >= ybase_px - 1.15 * xh_px) &
            (ys_all <= ybase_px + 0.15 * xh_px))
    if gl.char.isupper() or not body.any():
        body = np.ones(len(xs_all), bool)

    gx = xs_all[body]
    gy = ys_all[body]
    gx_min = float(gx.min())
    bw_px = float(gx.max() - gx.min() + 1.0)

    # ширина продвижения — как в render.place: по «телу» буквы
    bbox_w = float(xs_all.max() - xs_all.min() + 1.0) / K
    if gl.char.isupper():
        adv = bbox_w
    else:
        strict = ((ys_all >= ybase_px - 0.85 * xh_px) &
                  (ys_all <= ybase_px - 0.05 * xh_px))
        if strict.any():
            sx = xs_all[strict]
            adv = float(sx.max() - sx.min() + 1.0) / K
        else:
            adv = bbox_w
    if gl.char == "б":
        adv = max(adv * 0.70, 1.5)

    sv = render.source_variant(gl.variant)
    efx, efy, edx, edy = render.entry_spec(gl.char, sv)
    xfx, xfy, xdx, xdy = render.exit_spec(gl.char, sv)

    entry = render._place_point(gx, gy, gx_min, bw_px, efx, efy,
                                xh_px, ybase_px, "left")
    exit_ = render._place_point(gx, gy, gx_min, bw_px, xfx, xfy,
                                xh_px, ybase_px, "right")

    com = (float(gx.mean()), float(gy.mean()))
    entry_tan = _unit((edx, edy))
    exit_tan = _unit((xdx, xdy))
    if c.get("local_tangent", True):
        r_local = max(4.0, c["pen"] * K * 1.8)
        if entry is not None:
            entry_tan = _ink_tangent(allp, np.asarray(entry), com,
                                     entry_tan, r_local)
        if exit_ is not None:
            exit_tan = _ink_tangent(allp, np.asarray(exit_), com,
                                    exit_tan, r_local)

    return entry, exit_, entry_tan, exit_tan, adv, None, None, ybase_px, page


def connector(p0, tan0, p3, tan3, rng, cfg, ybase_px):
    """Осевая линия связки в пикселях страницы (кубический Безье)."""
    if p0 is None or p3 is None:
        return None
    c = render._resolve_cfg(cfg)
    xh_px = c["xh"] * K
    dx = p3[0] - p0[0]
    dy = p3[1] - p0[1]
    gap = math.hypot(dx, dy)
    if gap < 2.0:
        return None
    if gap < c["connect_min_gap"] * xh_px:
        return None
    if gap > c["connect_max_gap"] * xh_px:
        return None

    chord = np.array([dx, dy]) / gap
    t0 = render._limit_tangent(tan0, chord, 42.0)
    t3 = render._limit_tangent(tan3, chord, 42.0)

    P0 = np.asarray(p0, float)
    P3 = np.asarray(p3, float)
    d = min(0.45 * gap, 0.65 * xh_px)
    d = max(d, 2.0) * rng.uniform(0.90, 1.10)
    sag = max(c.get("conn_sag", 0.0) * gap, 0.22 * gap)
    sag *= rng.uniform(0.80, 1.20)
    sag = min(sag, 0.55 * d)
    if ybase_px is not None:
        sag = min(sag, max(0.0, ybase_px + 0.15 * xh_px - max(p0[1], p3[1])))
    P1 = P0 + t0 * d + np.array([0.0, sag])
    P2 = P3 - t3 * d + np.array([0.0, sag])
    return render._cubic(P0, P1, P2, P3, max(8, int(gap * 0.35)))


def draw_line_vec(line, by_char, rng, nrng, cfg, left_mm, base_mm,
                  indent_mm=0.0, sag_mm=0.0):
    """Возвращает список осевых линий строки в пикселях страницы."""
    c = render._resolve_cfg(cfg)
    runs = [(line, False)] if isinstance(line, str) else list(line)
    chars = []
    for i, (w, head) in enumerate(runs):
        if i:
            chars.append((" ", False))
        for ch in w:
            chars.append((ch, head))
    line_w = max(1.0, render.measure_line(runs, by_char, c))

    x = left_mm + indent_mm + rng.uniform(-0.4, 1.2)
    slope = rng.uniform(-c["slope"], c["slope"])
    sline = rng.uniform(1 - c["line_scale"], 1 + c["line_scale"])
    recent = collections.deque(maxlen=3)
    prev_exit = prev_tan = prev_r = None
    prev_ch = " "
    sag_off_scale = sag_mm * rng.uniform(0.8, 1.2)
    word_bj = 0.0

    def new_word():
        nonlocal word_bj
        word_bj = rng.uniform(-c["baseline_jitter"], c["baseline_jitter"])
        return (rng.uniform(-c["word_rot"], c["word_rot"]),
                rng.uniform(1 - c["word_scale"], 1 + c["word_scale"]),
                rng.uniform(-c["word_shear"], c["word_shear"]))

    w_rot, w_scale, w_shear = new_word()
    paths = []

    for ch, is_head in chars:
        if ch == " ":
            x += c["space"] * rng.uniform(0.8, 1.35)
            prev_exit = prev_tan = prev_r = None
            prev_ch = " "
            w_rot, w_scale, w_shear = new_word()
            continue
        variants = render._glyphs(ch, by_char)
        if not variants:
            x += c["space"] * 0.6
            prev_exit = prev_tan = prev_r = None
            prev_ch = ch
            continue

        is_word_start = (prev_ch == " ")
        can_connect = (prev_exit is not None
                       and prev_ch.isalpha() and ch.isalpha()
                       and prev_ch.islower() and ch.islower()
                       and prev_ch not in render.NO_EXIT_CONNECT)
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
        res = place_glyph(gl, x, base_y, rng, nrng, c, sline,
                          word_rot=w_rot, word_scale=w_scale,
                          word_shear=w_shear, is_word_start=is_word_start)
        (entry, exit_, entry_tan, exit_tan, adv,
         _r1, _r2, ybase_px, glyph_paths) = res
        if glyph_paths is None:
            prev_exit = prev_tan = prev_r = None
            x += gl.w_mm * sline
            continue

        if will_connect and entry is not None:
            conn = connector(prev_exit, prev_tan, entry, entry_tan,
                             rng, c, ybase_px)
            if conn is not None:
                paths.append(conn)
        paths.extend(glyph_paths)
        prev_exit, prev_tan = exit_, exit_tan
        prev_ch = ch
        x += adv

    return paths


# ---------------------------------------------------------------- страница


def _page_paths(all_lines, by_char, rng, nrng, cfg, args, w_mm, h_mm, n_pages):
    avail = w_mm - args.left - args.right - 2.5
    per_page = max(1, int((h_mm - args.bottom - args.first) // args.line) + 1)
    drift_max = 0.0 if args.no_drift else max(0.0, args.drift)
    drift = 0.0
    vel = 0.0
    sag_max = max(0.0, float(cfg.get("line_sag", 0.0)))
    first_line = True
    pages = []

    for p in range(n_pages):
        chunk = all_lines[p * per_page:(p + 1) * per_page]
        page_paths = []
        mj = float(cfg.get("page_margin_jitter", 0.0))
        top_off = rng.uniform(-mj, mj) if mj > 0.0 else 0.0
        lo = -(args.first - 10.0)
        hi = h_mm - args.bottom - args.first - (len(chunk) - 1) * args.line
        if hi > lo:
            top_off = max(lo, min(hi, top_off))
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
                if abs(sag) > 0.45 * sag_max and rng.random() < 0.45:
                    svel += -np.sign(sag) * rng.uniform(0.25, 0.7)
                svel += -0.045 * sag + rng.uniform(-0.40, 0.40)
                svel = max(-0.8, min(0.8, svel))
                sag += svel
                if sag > sag_max:
                    sag = sag_max - (sag - sag_max) * 0.5
                    svel = -abs(svel) * 0.3
                elif sag < -0.6 * sag_max:
                    sag = -0.6 * sag_max - (sag + 0.6 * sag_max) * 0.5
                    svel = abs(svel) * 0.3
            base = args.first + top_off + i * args.line

            if line["indent"]:
                jit = float(cfg.get("para_indent_jitter", 0.0))
                ind = cfg["para_indent"] + (rng.uniform(-jit, jit) if jit > 0 else 0.0)
                ind = max(2.0, ind)
            else:
                ind = 0.0

            if line.get("align") == "center":
                layer = draw_line_vec(line["runs"], by_char, rng, nrng, cfg,
                                      0.0, base, indent_mm=0.0, sag_mm=0.0)
                if layer:
                    allp = np.vstack(layer)
                    cx = (args.left + avail / 2.0) * K
                    shift = cx - (allp[:, 0].min() + allp[:, 0].max()) / 2.0
                    layer = [pl + np.array([shift, 0.0]) for pl in layer]
                    page_paths.extend(layer)
            else:
                page_paths.extend(draw_line_vec(
                    line["runs"], by_char, rng, nrng, cfg,
                    args.left + drift, base, indent_mm=ind, sag_mm=sag))

        pages.append(page_paths)
    return pages


# ---------------------------------------------------------------- SVG


def _polyline_mm(pl):
    """Пиксели страницы → мм, округление, защита от одиночных точек."""
    p = np.asarray(pl, float) / K
    p = np.round(p, 3)
    if len(p) == 1:
        # одиночная точка (точка над ё, точка в конце) — крошечный штрих,
        # иначе перо просто не опустится
        p = np.vstack([p, p + np.array([0.12, 0.0])])
    return p


def _svg_path_data(pl):
    p = _polyline_mm(pl)
    d = [f"M{p[0,0]:.3f} {p[0,1]:.3f}"]
    d += [f"L{x:.3f} {y:.3f}" for x, y in p[1:]]
    return " ".join(d)


def write_svg(path, paths_px, w_mm, h_mm, pen_mm, args, seed, preset):
    parts = ['<?xml version="1.0" encoding="UTF-8"?>']
    parts.append(
        f'<svg xmlns="http://www.w3.org/2000/svg" '
        f'width="{w_mm:.3f}mm" height="{h_mm:.3f}mm" '
        f'viewBox="0 0 {w_mm:.3f} {h_mm:.3f}">')
    parts.append(
        f'<!-- vector.py: рукописный текст осевыми линиями. '
        f'seed={seed} preset={preset} pen={pen_mm}mm -->')
    if args.frame:
        m = 5.0
        parts.append(
            f'<rect x="{m}" y="{m}" width="{w_mm - 2 * m:.3f}" '
            f'height="{h_mm - 2 * m:.3f}" fill="none" stroke="#999" '
            f'stroke-width="0.1"/>')
        parts.append(
            f'<path d="M{w_mm / 2:.3f} {m:.3f}V{m + 12:.3f}'
            f'M{w_mm / 2:.3f} {h_mm - m:.3f}V{h_mm - m - 12:.3f}'
            f'M{m:.3f} {h_mm / 2:.3f}H{m + 12:.3f}'
            f'M{w_mm - m:.3f} {h_mm / 2:.3f}H{w_mm - m - 12:.3f}" '
            f'stroke="#999" stroke-width="0.1" fill="none"/>')
    parts.append(
        '<g fill="none" stroke="#1a1a1a" '
        f'stroke-width="{pen_mm:.3f}" stroke-linecap="round" '
        'stroke-linejoin="round">')
    for pl in paths_px:
        if len(pl) == 0:
            continue
        parts.append(f'<path d="{_svg_path_data(pl)}"/>')
    parts.append("</g></svg>")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(parts))
    return path


def write_preview(path, paths_px, w_mm, h_mm, pen_mm, dpi=300):
    W = int(round(w_mm * dpi / 25.4))
    Hh = int(round(h_mm * dpi / 25.4))
    img = np.full((Hh, W, 3), 255, np.uint8)
    sc = dpi / VEC_DPI
    th = max(1, int(round(pen_mm * dpi / 25.4)))
    for pl in paths_px:
        if len(pl) < 2:
            continue
        p = np.round(np.asarray(pl) * sc).astype(np.int32)
        cv2.polylines(img, [p.reshape(-1, 1, 2)], False, (26, 26, 26),
                      th, cv2.LINE_AA)
    cv2.imwrite(path, img)
    return path


# ---------------------------------------------------------------- конфиг


def load_cfg(path):
    if not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def build_parser():
    ap = argparse.ArgumentParser(
        description="Векторный (SVG) рукописный текст — осевые линии для плоттера")
    ap.add_argument("text", nargs="?", default=None,
                    help="текст одной строкой")
    ap.add_argument("--text-str", default=None, help="текст одной строкой (явно)")
    ap.add_argument("--text-file", "--text", "--file", dest="text_file",
                    default="examples/text.txt", help="файл с текстом (UTF-8)")
    ap.add_argument("--out", "-o", default="out/vector.svg",
                    help="SVG; при нескольких страницах добавляется _pN")
    ap.add_argument("--format", choices=sorted(render.FORMATS), default="a5")
    ap.add_argument("--landscape", action="store_true",
                    help="альбомная ориентация (A5: 210x148 вместо 148x210)")
    ap.add_argument("--reserve-lines", type=int, default=0,
                    help="оставить пустыми N нижних строк на странице: они "
                         "уедут на следующую (для недоступного низа листа)")
    ap.add_argument("--preset", choices=sorted(render.PRESETS), default="natural")
    ap.add_argument("--seed", "-s", type=int, default=1)
    ap.add_argument("--cfg", default=CFG_PATH,
                    help="JSON с настройками (по умолчанию data/tune_cfg.json)")
    ap.add_argument("--no-cfg", action="store_true")

    ap.add_argument("--connect", type=float, default=None)
    ap.add_argument("--no-connect", action="store_true")
    ap.add_argument("--deform", type=float, default=None,
                    help="множитель искажений (0 — ровно, 1 — как в пресете)")
    ap.add_argument("--first", type=float, default=None, help="первая линейка, мм")
    ap.add_argument("--line", type=float, default=None, help="шаг линеек, мм")
    ap.add_argument("--left", type=float, default=None, help="левое поле, мм")
    ap.add_argument("--right", type=float, default=None, help="правое поле, мм")
    ap.add_argument("--bottom", type=float, default=10.0,
                    help="нижнее поле, мм")
    ap.add_argument("--drift", type=float, default=None, help="гуляние края, мм")
    ap.add_argument("--no-drift", action="store_true")
    ap.add_argument("--sag", type=float, default=None, help="завал строки, мм")
    ap.add_argument("--margin-jitter", type=float, default=None,
                    help="сдвиг полей страницы, мм (для печати на готовых "
                         "линейках поставьте 0)")
    ap.add_argument("--indent", type=float, default=None, help="отступ <p>, мм")
    ap.add_argument("--indent-jitter", type=float, default=None)
    ap.add_argument("--xh", type=float, default=None, help="высота строчных, мм")
    ap.add_argument("--pen", type=float, default=None, help="толщина пера, мм")
    ap.add_argument("--gap", type=float, default=None, help="зазор между букв, мм")
    ap.add_argument("--space", type=float, default=None, help="ширина пробела, мм")
    ap.add_argument("--pages", type=int, default=0, help="максимум страниц, 0 — все")
    ap.add_argument("--frame", action="store_true",
                    help="тонкая рамка и метки для калибровки положения листа")
    ap.add_argument("--preview", action="store_true",
                    help="дополнительно сохранить PNG-превью")
    return ap


def prepare(args):
    """Текст + конфиг + раскладка -> страницы с осевыми линиями в пикселях.
    Вынесено отдельно, чтобы этим пользовался и gcode.py."""
    # --- текст
    if args.text_str is not None:
        text = " ".join(args.text_str.split())
    elif args.text is not None:
        text = " ".join(args.text.split())
    else:
        with open(args.text_file, encoding="utf-8-sig") as f:
            text = " ".join(f.read().split())

    # --- конфиг
    tune = {} if args.no_cfg else load_cfg(args.cfg)
    cfg = {**render.DEFAULT_CFG, **render.PRESETS[args.preset], **tune}
    page = {
        "first": tune.get("first", 22.0),
        "line": tune.get("line", 8.0),
        "left": tune.get("left", 20.0),
        "right": tune.get("right", 10.0),
        "drift": tune.get("drift", 8.0),
    }

    # --- явные CLI
    if args.connect is not None:
        cfg["connect"] = max(0.0, min(1.0, args.connect))
    if args.no_connect:
        cfg["connect"] = 0.0
    if args.deform is not None:
        for key in ("warp", "jitter_rot", "jitter_scale", "jitter_shear",
                    "word_rot", "word_scale", "word_shear", "baseline_jitter"):
            cfg[key] = cfg[key] * args.deform
    if args.sag is not None:
        cfg["line_sag"] = max(0.0, args.sag)
    if args.margin_jitter is not None:
        cfg["page_margin_jitter"] = max(0.0, args.margin_jitter)
    if args.indent is not None:
        cfg["para_indent"] = max(0.0, args.indent)
    if args.indent_jitter is not None:
        cfg["para_indent_jitter"] = max(0.0, args.indent_jitter)
    if args.pen is not None:
        cfg["pen"] = args.pen
    if args.gap is not None:
        cfg["gap"] = args.gap
    if args.space is not None:
        cfg["space"] = args.space
    if args.xh is not None:
        cfg["xh"] = args.xh

    for key in PAGE_KEYS:
        val = getattr(args, key, None)
        if val is not None:
            page[key] = val
    if args.no_drift:
        page["drift"] = 0.0

    # render хранит PEN_MM глобально; ставим до загрузки глифов
    render.PEN_MM = cfg["pen"]
    cfg = render._resolve_cfg(cfg)

    args.first, args.line = page["first"], page["line"]
    args.left, args.right = page["left"], page["right"]
    args.drift = page["drift"]
    if getattr(args, "reserve_lines", 0) > 0:
        # недоступный низ: последние N строк не ставим на этой странице,
        # они естественно перейдут в начало следующей
        args.bottom = args.bottom + args.reserve_lines * args.line

    print("Загружаю глифы...")
    by_char = render.load_glyphs(xh_mm=cfg["xh"])
    print(f"букв: {len(by_char)}, форм: {sum(len(v) for v in by_char.values())}")

    w_mm, h_mm = render.FORMATS[args.format]
    if getattr(args, "landscape", False):
        w_mm, h_mm = h_mm, w_mm
    avail = w_mm - args.left - args.right - 2.5
    all_lines = render.wrap_lines(text, by_char, avail, cfg)

    per_page = max(1, int((h_mm - args.bottom - args.first) // args.line) + 1)
    n_pages = (len(all_lines) + per_page - 1) // per_page
    if args.pages:
        n_pages = min(n_pages, args.pages)
    print(f"строк: {len(all_lines)}, на страницу: {per_page}, страниц: {n_pages}")

    rng = random.Random(args.seed)
    nrng = np.random.default_rng(args.seed)
    pages = _page_paths(all_lines, by_char, rng, nrng, cfg, args,
                        w_mm, h_mm, n_pages)
    return {"text": text, "cfg": cfg, "by_char": by_char,
            "w_mm": w_mm, "h_mm": h_mm, "all_lines": all_lines,
            "pages": pages}


def main():
    ap = build_parser()
    args = ap.parse_args()
    data = prepare(args)
    cfg = data["cfg"]
    w_mm, h_mm = data["w_mm"], data["h_mm"]
    pages = data["pages"]

    out_dir = os.path.dirname(args.out) or "."
    os.makedirs(out_dir, exist_ok=True)
    stem, ext = os.path.splitext(args.out)
    ext = ext if ext.lower() == ".svg" else ".svg"
    if args.pages == 0 and len(pages) > 1:
        names = [f"{stem}_p{i}{ext}" for i in range(1, len(pages) + 1)]
    else:
        names = [args.out if args.out.lower().endswith(".svg")
                 else args.out + ext]
        if len(pages) > 1:
            names = [f"{stem}_p{i}{ext}" for i in range(1, len(pages) + 1)]

    total_len = 0.0
    for i, (paths, name) in enumerate(zip(pages, names), 1):
        for pl in paths:
            if len(pl) > 1:
                total_len += float(np.hypot(*np.diff(np.asarray(pl), axis=0).T).sum())
        write_svg(name, paths, w_mm, h_mm, cfg["pen"], args, args.seed,
                  args.preset)
        print(f"  стр. {i}: штрихов {len(paths)} -> {name}")
        if args.preview:
            prev = os.path.splitext(name)[0] + ".png"
            write_preview(prev, paths, w_mm, h_mm, cfg["pen"])
            print(f"          превью -> {prev}")

    length_mm = total_len / K
    print(f"\nвсего штрихов: {sum(len(p) for p in pages)}")
    print(f"длина линии: {length_mm / 1000:.2f} м")
    for speed in (1200, 1800):
        print(f"  при {speed} мм/мин рисования: ~{length_mm / speed:.0f} мин "
              f"(без переездов и подъёмов пера)")
    print(f"\nSVG: {os.path.abspath(names[0])}")
    print("Дальше: Inkscape / vpype+vype-gcode / софт плоттера.")


if __name__ == "__main__":
    main()
