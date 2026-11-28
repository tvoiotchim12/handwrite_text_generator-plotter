# -*- coding: utf-8 -*-
"""
anchors.py — ручной редактор точек входа/выхода для связок.

Показывает увеличенную букву с базовой линией, линией x-height и
серединой. Для каждой буквы — два drag-а:
    1) от точки ВХОДА в направлении первого штриха,
    2) от точки ВЫХОДА в направлении последнего штриха.

Сохраняет data/glyphs/anchors.json. render.py читает его автоматически.

Управление:
    ЛКМ + тянуть     поставить точку и задать направление пера
    ЛКМ на точке     перетащить уже поставленную (только направление, если
                     потянуть; позиция обновится, если кликнуть рядом)
    ПКМ              отменить текущий drag / сбросить обе точки
    Enter / Space    СОХРАНИТЬ и перейти к следующей букве
    S                сохранить (остаться)
    R                сбросить обе точки у текущей буквы
    P                вернуться к предыдущей букве
    [ / ]            предыдущий / следующий рукописный вариант буквы
    V                своя связка для следующего варианта (кнопка «＋ связка»)
    Q / ESC          сохранить и выйти

Якоря хранятся для каждого рукописного варианта отдельно: «к@1» — вариант 1,
без суффикса — общая связка для всех вариантов буквы.

Запуск:
    python anchors.py                # все буквы набора
    python anchors.py о а б с        # только эти
    python anchors.py --skip-done    # пропустить уже настроенные
"""
import argparse
import json
import os

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

import render

# ---------------------------------------------------------------- пути и константы

ANCHORS_PATH = os.path.join("data", "glyphs", "anchors.json")
WIN = "anchors — редактор точек входа/выхода"
W, H = 960, 720

BG        = (248, 249, 252)
BASE_COL  = (170, 120, 80)
XH_COL    = (140, 175, 210)
MID_COL   = (210, 218, 228)
BBOX_COL  = (215, 215, 220)
ENTRY_COL = (55, 170, 75)      # зелёный — вход
EXIT_COL  = (215, 85, 65)      # красно-оранжевый — выход
ACTIVE_COL = (40, 190, 220)    # циан — активный drag
TEXT_COL  = (32, 32, 38)
HINT_COL  = (110, 110, 120)
DONE_COL  = (50, 110, 200)
DIVIDER   = (220, 224, 230)
INK_RGB   = (40, 45, 62)

# кнопки выбора рукописного варианта буквы (внизу справа)
BTN_Y0, BTN_Y1 = 588, 632
BTN_PREV = (W - 436, BTN_Y0, W - 356, BTN_Y1)
BTN_NEXT = (W - 256, BTN_Y0, W - 176, BTN_Y1)
BTN_ADD  = (W - 166, BTN_Y0, W - 24, BTN_Y1)


# ---------------------------------------------------------------- шрифты и текст (PIL)

_FONT_CACHE = {}


def _find_font(bold):
    name = "arialbd.ttf" if bold else "arial.ttf"
    candidates = [
        os.path.join(r"C:\Windows\Fonts", name),
        os.path.join(r"C:\Windows\Fonts",
                     "calibri" + ("b" if bold else "") + ".ttf"),
        "/usr/share/fonts/truetype/dejavu/DejaVuSans" +
        ("-Bold" if bold else "") + ".ttf",
        "/usr/share/fonts/TTF/DejaVuSans" +
        ("-Bold" if bold else "") + ".ttf",
        "/System/Library/Fonts/Helvetica.ttc",
        "/Library/Fonts/Arial.ttf",
    ]
    for p in candidates:
        if os.path.exists(p):
            return p
    return None


def get_font(size, bold=False):
    key = (size, bold)
    if key in _FONT_CACHE:
        return _FONT_CACHE[key]
    path = _find_font(bold)
    try:
        f = ImageFont.truetype(path, size) if path else ImageFont.load_default()
    except OSError:
        f = ImageFont.load_default()
    _FONT_CACHE[key] = f
    return f


def measure_text_pil(text, size=16, bold=False):
    font = get_font(size, bold)
    dummy = Image.new("RGBA", (1, 1), (0, 0, 0, 0))
    d = ImageDraw.Draw(dummy)
    bbox = d.textbbox((0, 0), text, font=font)
    return bbox[2] - bbox[0], bbox[3] - bbox[1]


def draw_text_pil(canvas, text, pos, size=16, color=(30, 30, 34),
                  bold=False, right=False):
    """Рисует кириллицу через PIL (cv2.putText её не умеет)."""
    if not text:
        return
    font = get_font(size, bold)
    dummy = Image.new("RGBA", (1, 1), (0, 0, 0, 0))
    d = ImageDraw.Draw(dummy)
    bbox = d.textbbox((0, 0), text, font=font)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]
    if tw <= 0 or th <= 0:
        return

    img = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.text((-bbox[0], -bbox[1]), text, font=font, fill=color + (255,))
    arr = np.array(img)

    x = int(pos[0]) - (tw if right else 0)
    y = int(pos[1])
    Hc, Wc = canvas.shape[:2]
    if x >= Wc or y >= Hc or x + tw <= 0 or y + th <= 0:
        return
    sx0 = max(0, -x); sy0 = max(0, -y)
    dx0 = max(0, x);  dy0 = max(0, y)
    dx1 = min(Wc, x + tw); dy1 = min(Hc, y + th)
    sx1 = sx0 + (dx1 - dx0); sy1 = sy0 + (dy1 - dy0)
    if sx1 <= sx0 or sy1 <= sy0:
        return
    sub_a = arr[sy0:sy1, sx0:sx1, 3:4].astype(np.float32) / 255.0
    sub_c = arr[sy0:sy1, sx0:sx1, :3].astype(np.float32)
    dst = canvas[dy0:dy1, dx0:dx1].astype(np.float32)
    canvas[dy0:dy1, dx0:dx1] = (dst * (1 - sub_a) + sub_c * sub_a).astype(np.uint8)


# ---------------------------------------------------------------- IO

def load_anchors(path=ANCHORS_PATH):
    if not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_anchors(a, path=ANCHORS_PATH):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(a, f, ensure_ascii=False, indent=1)


# ---------------------------------------------------------------- отрисовка

def glyph_bbox(alpha):
    ys, xs = np.where(alpha > 40)
    if xs.size == 0:
        return None
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def draw_ink(canvas, big, off_x, off_y):
    hb, wb = big.shape
    x_a = max(0, off_x); y_a = max(0, off_y)
    x_b = min(canvas.shape[1], off_x + wb); y_b = min(canvas.shape[0], off_y + hb)
    if x_b <= x_a or y_b <= y_a:
        return
    sx0 = x_a - off_x; sy0 = y_a - off_y
    sx1 = sx0 + (x_b - x_a); sy1 = sy0 + (y_b - y_a)
    sub_a = big[sy0:sy1, sx0:sx1].astype(np.float32) / 255.0
    sub_c = canvas[y_a:y_b, x_a:x_b].astype(np.float32)
    for k in range(3):
        sub_c[..., k] = sub_c[..., k] * (1 - sub_a) + INK_RGB[k] * sub_a
    canvas[y_a:y_b, x_a:x_b] = sub_c.astype(np.uint8)


def draw_anchor(canvas, sp, col, r=8, hovered=False):
    """Точка + стрелка направления с белой обводкой для видимости."""
    if not sp:
        return
    rr = r + 2 if hovered else r
    cv2.circle(canvas, sp["_c"], rr + 3, (255, 255, 255), -1, cv2.LINE_AA)
    cv2.circle(canvas, sp["_c"], rr, col, -1, cv2.LINE_AA)
    cv2.circle(canvas, sp["_c"], rr, (30, 30, 34), 1, cv2.LINE_AA)
    L = 72
    tip = (int(sp["_c"][0] + sp["dx"] * L), int(sp["_c"][1] + sp["dy"] * L))
    cv2.arrowedLine(canvas, sp["_c"], tip, (255, 255, 255), 4,
                    cv2.LINE_AA, tipLength=0.28)
    cv2.arrowedLine(canvas, sp["_c"], tip, col, 2, cv2.LINE_AA, tipLength=0.28)


def main():
    ap = argparse.ArgumentParser(description="Редактор точек входа/выхода")
    ap.add_argument("letters", nargs="*", help="какие буквы (по умолчанию все)")
    ap.add_argument("--xh", type=float, default=3.4)
    ap.add_argument("--skip-done", action="store_true",
                    help="пропустить уже настроенные буквы")
    args = ap.parse_args()

    print("Загружаю глифы...")
    by_char = render.load_glyphs(xh_mm=args.xh)
    if not by_char:
        print("Нет глифов: проверь data/glyphs/index.json")
        return

    anchors = load_anchors()
    xh_px = args.xh * render.PX_PER_MM

    letters = args.letters or list(by_char.keys())
    letters = [ch for ch in letters if ch in by_char]
    if args.skip_done:
        letters = [ch for ch in letters if not (
            (anchors.get(ch) or {}).get("entry")
            and (anchors.get(ch) or {}).get("exit"))]
    if not letters:
        print("Нечего настраивать.")
        return

    total = len(letters)
    cv2.namedWindow(WIN, cv2.WINDOW_AUTOSIZE)
    idx = 0
    sel_variant = {}          # буква -> выбранный рукописный вариант (0..)
    pending_msg = ""

    while 0 <= idx < total:
        ch = letters[idx]
        variants = by_char[ch]
        n_groups = max(1, (len(variants) + 3) // 4)
        g = min(sel_variant.get(ch, 0), n_groups - 1)
        gl = variants[min(g * 4, len(variants) - 1)]
        alpha = gl.alpha
        bb = glyph_bbox(alpha)
        if bb is None:
            idx += 1
            continue
        x0, y0, x1, y1 = bb
        bw, bh = x1 - x0, y1 - y0
        base_y_px = gl.base_mm * render.PX_PER_MM

        # масштаб: буква занимает ~55% ширины и ~55% высоты окна
        zoom = min(W * 0.55 / max(1, bw), H * 0.55 / max(1, bh))
        zoom = max(2.0, min(14.0, zoom))

        # центрируем bbox чернил в области letter_area
        letter_mid_x = W // 2
        letter_mid_y = 360
        off_x = letter_mid_x - int((x0 + bw / 2) * zoom)
        off_y = letter_mid_y - int((y0 + bh / 2) * zoom)

        def a2c(ax, ay):
            return (int(round(ax * zoom + off_x)),
                    int(round(ay * zoom + off_y)))

        def c2a(cx, cy):
            return ((cx - off_x) / zoom, (cy - off_y) / zoom)

        # Якоря могут быть свои у каждого рукописного варианта буквы:
        # ключ «к@1» для варианта 1, без суффикса — общий для всех.
        akey = render.anchors_key(ch, g)
        raw = anchors.get(akey)
        own = g > 0 and bool(raw and (raw.get("entry") or raw.get("exit")))
        saved = (raw if own else None) or anchors.get(ch) or {}
        msg_now = pending_msg
        pending_msg = ""
        state = {
            "g": g,
            "groups": n_groups,
            "key": akey,
            "own": own,
            "pt": None,
            "vec": None,
            "dragging": False,
            "kind": None,
            "hover": None,
            "ui": None,
            "msg": msg_now,
            "anchors": {
                "entry": dict(saved["entry"]) if saved.get("entry") else None,
                "exit": dict(saved["exit"]) if saved.get("exit") else None,
            },
        }

        def commit():
            """Сохранить текущий набор в свой ключ варианта."""
            a = state["anchors"]
            k = state["key"]
            if state["g"] > 0 and a["entry"] is None and a["exit"] is None:
                # пустой набор у варианта — наследуем общий
                anchors.pop(k, None)
                state["own"] = False
            else:
                anchors[k] = {
                    "entry": dict(a["entry"]) if a["entry"] else None,
                    "exit": dict(a["exit"]) if a["exit"] else None,
                }
                state["own"] = state["g"] > 0
            save_anchors(anchors)

        def need_kind():
            if state["anchors"].get("entry") is None:
                return "entry"
            if state["anchors"].get("exit") is None:
                return "exit"
            return None

        def anchors_for_draw():
            """entry/exit с кэшированными координатами на канве."""
            out = {}
            for kind, col in (("entry", ENTRY_COL), ("exit", EXIT_COL)):
                sp = state["anchors"].get(kind)
                if not sp:
                    continue
                ax = x0 + sp["x"] * bw
                ay = base_y_px - sp["y"] * xh_px
                cx, cy = a2c(ax, ay)
                out[kind] = {
                    "_c": (cx, cy),
                    "dx": sp["dx"],
                    "dy": sp["dy"],
                }
            return out

        def button_at(cx, cy):
            for name, rect in (("prev", BTN_PREV),
                               ("next", BTN_NEXT),
                               ("add", BTN_ADD)):
                if rect[0] <= cx <= rect[2] and rect[1] <= cy <= rect[3]:
                    return name
            return None

        def anchor_at(cx, cy):
            for kind in ("entry", "exit"):
                sp = state["anchors"].get(kind)
                if not sp:
                    continue
                ax = x0 + sp["x"] * bw
                ay = base_y_px - sp["y"] * xh_px
                acx, acy = a2c(ax, ay)
                if (cx - acx) ** 2 + (cy - acy) ** 2 <= 22 * 22:
                    return kind
            return None

        def on_mouse(event, cx, cy, flags, param):
            if event == cv2.EVENT_LBUTTONDOWN:
                btn = button_at(cx, cy)
                if btn is not None:
                    state["ui"] = btn
                    return
                hover = anchor_at(cx, cy)
                kind = hover or need_kind()
                if kind is None:
                    return
                state["kind"] = kind
                state["pt"] = c2a(cx, cy)
                state["vec"] = None
                state["dragging"] = True
            elif event == cv2.EVENT_MOUSEMOVE:
                if state["dragging"] and state["pt"] is not None:
                    ax, ay = c2a(cx, cy)
                    dx = ax - state["pt"][0]
                    dy = ay - state["pt"][1]
                    n = (dx * dx + dy * dy) ** 0.5
                    if n > 1e-6:
                        state["vec"] = (dx / n, dy / n)
                else:
                    state["hover"] = anchor_at(cx, cy)
            elif event == cv2.EVENT_LBUTTONUP and state["dragging"]:
                state["dragging"] = False
                kind = state["kind"]
                if state["pt"] is None or kind is None:
                    return
                if state["vec"] is None:
                    if state["anchors"].get(kind) is not None:
                        # клик по существующей точке без протяжки — не трогаем
                        state["pt"] = None
                        state["kind"] = None
                        return
                    state["vec"] = ((0.5, 1.0) if kind == "entry"
                                    else (1.0, -0.4))
                px, py = state["pt"]
                vx, vy = state["vec"]
                n = (vx * vx + vy * vy) ** 0.5
                if n > 1e-6:
                    vx, vy = vx / n, vy / n
                x_rel = max(0.0, min(1.0, (px - x0) / bw))
                y_rel = max(-0.5, min(1.5, (base_y_px - py) / xh_px))
                state["anchors"][kind] = {
                    "x": float(x_rel),
                    "y": float(y_rel),
                    "dx": float(vx),
                    "dy": float(vy),
                }
                state["pt"] = None
                state["vec"] = None
                state["kind"] = None
            elif event == cv2.EVENT_RBUTTONDOWN:
                if state["dragging"]:
                    state["dragging"] = False
                    state["pt"] = None
                    state["vec"] = None
                    state["kind"] = None
                else:
                    state["anchors"] = {"entry": None, "exit": None}

        def render_view():
            canvas = np.full((H, W, 3), BG, np.uint8)

            # ---- подложка: гайды (рисуем ДО буквы) ----
            ybase_c = int(round(base_y_px * zoom + off_y))
            cv2.line(canvas, (0, ybase_c), (W, ybase_c),
                     BASE_COL, 1, cv2.LINE_AA)
            yxh_c = int(round((base_y_px - xh_px) * zoom + off_y))
            for x in range(0, W, 10):
                cv2.line(canvas, (x, yxh_c), (min(W, x + 5), yxh_c),
                         XH_COL, 1, cv2.LINE_AA)
            ymid_c = int(round((base_y_px - 0.5 * xh_px) * zoom + off_y))
            for x in range(0, W, 10):
                cv2.line(canvas, (x, ymid_c), (min(W, x + 5), ymid_c),
                         MID_COL, 1, cv2.LINE_AA)

            # bbox чернил
            bx0c, by0c = a2c(x0, y0)
            bx1c, by1c = a2c(x1, y1)
            cv2.rectangle(canvas, (bx0c, by0c), (bx1c, by1c),
                          BBOX_COL, 1)

            # ---- буква ----
            big = cv2.resize(alpha,
                             (int(alpha.shape[1] * zoom),
                              int(alpha.shape[0] * zoom)),
                             interpolation=cv2.INTER_NEAREST)
            draw_ink(canvas, big, off_x, off_y)

            # ---- точки ----
            ad = anchors_for_draw()
            for kind, col in (("entry", ENTRY_COL), ("exit", EXIT_COL)):
                if kind in ad:
                    draw_anchor(canvas, ad[kind], col,
                                hovered=(state["hover"] == kind))

            # активный drag
            if state["pt"] is not None and state["dragging"]:
                cxp, cyp = a2c(*state["pt"])
                cv2.circle(canvas, (cxp, cyp), 7, (255, 255, 255), -1, cv2.LINE_AA)
                cv2.circle(canvas, (cxp, cyp), 5, ACTIVE_COL, -1, cv2.LINE_AA)
                if state["vec"] is not None:
                    cv2.arrowedLine(
                        canvas, (cxp, cyp),
                        (int(cxp + state["vec"][0] * 72),
                         int(cyp + state["vec"][1] * 72)),
                        ACTIVE_COL, 3, cv2.LINE_AA, tipLength=0.28)

            # ---- шапка ----
            draw_text_pil(canvas, f"Буква: «{ch}»", (24, 18),
                          size=26, color=TEXT_COL, bold=True)
            draw_text_pil(canvas, f"{idx + 1} / {total}", (W - 24, 22),
                          size=20, color=HINT_COL, right=True)

            step = need_kind()
            if step == "entry":
                label = "ШАГ 1 из 2 — точка ВХОДА"
                col = ENTRY_COL
                sub = "Кликните у левого края буквы и протащите мышь " \
                      "в направлении ПЕРВОГО штриха."
            elif step == "exit":
                label = "ШАГ 2 из 2 — точка ВЫХОДА"
                col = EXIT_COL
                sub = "Кликните у правого края буквы и протащите мышь " \
                      "в направлении ПОСЛЕДНЕГО штриха."
            else:
                label = "ГОТОВО — оба штриха заданы"
                col = DONE_COL
                sub = "Можно поправить любую точку, потянув за неё. " \
                      "Enter — сохранить и перейти к следующей."
            draw_text_pil(canvas, label, (24, 62),
                          size=22, color=col, bold=True)
            draw_text_pil(canvas, sub, (24, 98),
                          size=15, color=HINT_COL)

            # ---- подвал ----
            cv2.line(canvas, (0, 580), (W, 580), DIVIDER, 1, cv2.LINE_AA)

            ey = 596
            draw_text_pil(canvas, "ВХОД:", (24, ey), size=16,
                          color=ENTRY_COL, bold=True)
            sp = state["anchors"].get("entry")
            if sp:
                line = (f"x={sp['x']:.2f}  y={sp['y']:.2f}  "
                        f"направление ({sp['dx']:+.2f}, {sp['dy']:+.2f})")
                draw_text_pil(canvas, line, (110, ey + 2), size=15,
                              color=TEXT_COL)
            else:
                draw_text_pil(canvas, "не задан", (110, ey + 2), size=15,
                              color=HINT_COL)

            ey = 624
            draw_text_pil(canvas, "ВЫХОД:", (24, ey), size=16,
                          color=EXIT_COL, bold=True)
            sp = state["anchors"].get("exit")
            if sp:
                line = (f"x={sp['x']:.2f}  y={sp['y']:.2f}  "
                        f"направление ({sp['dx']:+.2f}, {sp['dy']:+.2f})")
                draw_text_pil(canvas, line, (110, ey + 2), size=15,
                              color=TEXT_COL)
            else:
                draw_text_pil(canvas, "не задан", (110, ey + 2), size=15,
                              color=HINT_COL)

            keys = ("Enter — дальше   ·   S — сохранить   ·   R — сброс   ·   "
                    "P — назад   ·   [ ] — вариант   ·   V — ＋связка   ·   Q — выход")
            draw_text_pil(canvas, keys, (24, 672), size=15, color=HINT_COL)

            # ---- кнопки вариантов ----
            def draw_button(rect, text, active=False, size=15):
                bx0, by0, bx1, by1 = rect
                cv2.rectangle(canvas, (bx0, by0), (bx1, by1),
                              (239, 242, 248), -1, cv2.LINE_AA)
                cv2.rectangle(canvas, (bx0, by0), (bx1, by1),
                              DONE_COL if active else DIVIDER,
                              2 if active else 1, cv2.LINE_AA)
                tw, th = measure_text_pil(text, size, True)
                draw_text_pil(canvas, text,
                              ((bx0 + bx1) // 2 - tw // 2,
                               (by0 + by1) // 2 - th // 2 - 2),
                              size=size, color=TEXT_COL, bold=True)

            draw_button(BTN_PREV, "‹")
            draw_button(BTN_NEXT, "›")
            draw_button(BTN_ADD, "＋ связка", active=not state["own"])

            g_now = state["g"]
            gap_mid = (BTN_PREV[2] + BTN_NEXT[0]) // 2
            vlabel = f"вариант {g_now + 1}/{state['groups']}"
            tw, _th = measure_text_pil(vlabel, 15, True)
            draw_text_pil(canvas, vlabel, (gap_mid - tw // 2, BTN_Y0 + 4),
                          size=15, color=TEXT_COL, bold=True)
            own_label = "своя связка" if state["own"] else "общая связка"
            tw2, _th2 = measure_text_pil(own_label, 12)
            draw_text_pil(canvas, own_label, (gap_mid - tw2 // 2, BTN_Y0 + 26),
                          size=12, color=DONE_COL if state["own"] else HINT_COL)

            if state["msg"]:
                draw_text_pil(canvas, state["msg"], (24, 650), size=14,
                              color=DONE_COL, bold=True)

            return canvas

        cv2.setMouseCallback(WIN, on_mouse)

        while True:
            cv2.imshow(WIN, render_view())
            k = cv2.waitKey(20) & 0xFF

            # ---- кнопки мыши: варианты буквы ----
            if state["ui"]:
                act = state["ui"]
                state["ui"] = None
                if act in ("prev", "next"):
                    commit()
                    d = -1 if act == "prev" else 1
                    sel_variant[ch] = (state["g"] + d) % state["groups"]
                    break
                if act == "add" and state["groups"] > 1:
                    cur = state["anchors"]
                    has = cur["entry"] is not None or cur["exit"] is not None
                    commit()
                    if not has:
                        pending_msg = "сначала поставьте точки — нечего копировать"
                        break
                    tg = (state["g"] + 1) % state["groups"]
                    tkey = render.anchors_key(ch, tg)
                    if tg > 0 and tkey not in anchors:
                        anchors[tkey] = {
                            "entry": dict(cur["entry"]) if cur["entry"] else None,
                            "exit": dict(cur["exit"]) if cur["exit"] else None,
                        }
                        save_anchors(anchors)
                        pending_msg = (f"добавлена своя связка для варианта {tg + 1} — "
                                       "поправьте точки")
                    else:
                        pending_msg = f"вариант {tg + 1}: своя связка уже есть"
                    sel_variant[ch] = tg
                    break

            if k == 255:
                continue
            if k in (ord("q"), 27):
                commit()
                cv2.destroyAllWindows()
                print(f"Выход. Сохранено: {ANCHORS_PATH}")
                return
            if k == ord("s"):
                commit()
                state["msg"] = f"сохранено: {state['key']}"
                print(f"Сохранено: {state['key']}")
            elif k == ord("r"):
                state["anchors"] = {"entry": None, "exit": None}
                state["pt"] = None
                state["vec"] = None
                state["dragging"] = False
                state["kind"] = None
                state["hover"] = None
            elif k in (13, 10, ord(" ")):
                commit()
                idx += 1
                break
            elif k == ord("p"):
                commit()
                idx = max(0, idx - 1)
                break
            elif k == ord("["):
                commit()
                sel_variant[ch] = (state["g"] - 1) % state["groups"]
                break
            elif k == ord("]"):
                commit()
                sel_variant[ch] = (state["g"] + 1) % state["groups"]
                break
            elif k == ord("v"):
                state["ui"] = "add"

    cv2.destroyAllWindows()
    save_anchors(anchors)
    print(f"Готово. Сохранено: {ANCHORS_PATH}")


if __name__ == "__main__":
    main()