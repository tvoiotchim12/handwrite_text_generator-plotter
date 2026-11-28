#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
auto.py - конвейер "SVG страница -> страница для плоттера -> G-code".

Шаг 1 (Inkscape CLI). Для каждого SVG из out/ создаётся документ 220 x 220 мм,
содержимое кладётся новым слоем ("Слой 1" -> группа), поворачивается вправо на
90 градусов и ставится в X=3.225, Y=69.794 с размерами 193.030 x 129.967 мм.
Результат: out/plot/<имя>_plot.svg

Шаг 2 (расширение J Tech Community Laser Tool). Для каждой страницы из
out/plot/ генерируется G-code теми же настройками, что в панели расширения.
Y offset: нечётные страницы 0, чётные -10. Чётность берётся из НОМЕРА
в названии файла (page_7 -> нечётная), а не из позиции в списке.

Оригиналы в out/ не изменяются.

Запуск:
    python auto.py                 # все страницы по очереди
    python auto.py --bar           # то же, но прогресс-бар даже при выводе в файл
    python auto.py --force         # пересчитать всё заново
    python auto.py --no-gcode      # только подготовка SVG
    python auto.py --only-gcode    # только G-code (по готовым out/plot)
    python auto.py out\\page_7.svg  # одна страница
"""

import os
import re
import subprocess
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent
SRC_DIR = BASE / "out"
PLOT_DIR = SRC_DIR / "plot"
GCODE_DIR = SRC_DIR / "gcode"

# ------------------------------------------------------------- шаг 1: Inkscape

INKSCAPE = r"D:\inkscape\bin\inkscape.com"
PLOT_SUFFIX = "_plot"

PAGE_W_MM = 220.0
PAGE_H_MM = 220.0

# X, Y, ширина, высота - в мм (значения заданы вручную, искажение допустимо)
TARGET = (3.225, 69.794, 193.030, 129.967)

LAYER_LABEL = "Слой 1"
GROUP_ID = "imported"

TOL_MM = 0.1        # допуск по X/Y/W/H, мм
MAX_PASSES = 5      # максимум попыток доводки на страницу

PX_PER_MM = 96.0 / 25.4
INKSCAPE_TIMEOUT = 240

NAMESPACES = {
    "xmlns": "http://www.w3.org/2000/svg",
    "xmlns:xlink": "http://www.w3.org/1999/xlink",
    "xmlns:inkscape": "http://www.inkscape.org/namespaces/inkscape",
    "xmlns:sodipodi": "http://sodipodi.sourceforge.net/DTD/sodipodi-0.dtd",
}

# ------------------------------------------------- шаг 2: J Tech Laser Tool --
# Значения соответствуют настройкам в панели расширения.

EXT_DIR = Path(r"D:\inkscape\share\inkscape\extensions\laser")
INKEX_DIR = Path(r"D:\inkscape\share\inkscape\extensions")
EXT_PYTHON = r"D:\inkscape\bin\python.exe"
GCODE_TIMEOUT = 600

# Y offset для чётных страниц (нечётные - 0)
Y_OFFSET_ODD = 0.0
Y_OFFSET_EVEN = -10.0

GCODE_SETTINGS = {
    "unit": "mm",
    "travel_speed": "3000",
    "cutting_speed": "2000",
    "passes": "1",
    "pass_depth": "1.0",
    "filename_suffix": "false",        # имя файла = имя страницы, без "1", "2"...
    "tool_power_command": "G1 Z4.70 F300",
    "tool_off_command": "G1 Z5.0 F300",
    "dwell_time": "0",
    "draw_debug": "false",             # debug-слои для печати не нужны
    "debug_line_width": "0.5",
    "debug_arrow_scale": "1.0",
    "approximation_tolerance": "0.01",
    "do_z_axis_start": "false",
    "z_axis_start": "0",
    "move_to_origin_end": "true",
    "do_laser_off_start": "true",
    "do_laser_off_end": "true",
    "machine_origin": "bottom-left",
    "invert_y_axis": "false",
    "bed_width": "220",
    "bed_height": "220",
    "horizontal_offset": "-13",
    "scaling_factor": "1",
}
# vertical_offset подставляется по чётности страницы

# ------------------------------------------------------------------ helpers --


def run_inkscape(args):
    """Запуск Inkscape CLI. LC_ALL=C обязателен: при русской локали
    '2,2' в параметрах экшенов читается как '2.2'."""
    env = dict(os.environ)
    env["LC_ALL"] = "C"
    env["LANG"] = "C"
    return subprocess.run(
        [INKSCAPE, *[str(a) for a in args]],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=INKSCAPE_TIMEOUT,
    )


def query_bbox_mm(path):
    """Габариты всего содержимого файла в мм (по данным самого Inkscape)."""
    proc = run_inkscape([path, "--query-all"])
    boxes = []
    for line in (proc.stdout or "").splitlines():
        parts = line.rsplit(",", 4)
        if len(parts) != 5:
            continue
        try:
            x, y, w, h = (float(v) for v in parts[1:])
        except ValueError:
            continue
        if w <= 0 or h <= 0:
            continue
        boxes.append((x, y, w, h))
    if not boxes:
        raise RuntimeError("Inkscape не вернул габариты:\n" + (proc.stderr or "")[-800:])
    x0 = min(b[0] for b in boxes)
    y0 = min(b[1] for b in boxes)
    x1 = max(b[0] + b[2] for b in boxes)
    y1 = max(b[1] + b[3] for b in boxes)
    return tuple(v / PX_PER_MM for v in (x0, y0, x1 - x0, y1 - y0))


def _num(value):
    return ("%.6f" % value).rstrip("0").rstrip(".") or "0"


def split_source(text):
    """Возвращает (атрибуты_корня, внутреннее содержимое, мм_на_юнит)."""
    m = re.search(r"<svg\b([^>]*)>(.*)</svg\s*>\s*$", text, re.S)
    if not m:
        raise ValueError("не найден корневой <svg>")
    attrs, inner = m.group(1), m.group(2)

    def attr(name):
        found = re.search(name + r'\s*=\s*"([^"]*)"', attrs)
        return found.group(1).strip() if found else None

    def length_mm(raw):
        if not raw:
            return None
        m2 = re.match(r"^([-\d.eE+]+)\s*(mm|cm|in|pt|pc|px)?$", raw.strip())
        if not m2:
            return None
        unit = m2.group(2) or "px"
        return {"mm": 1.0, "cm": 10.0, "in": 25.4, "pt": 25.4 / 72,
                "pc": 25.4 / 6, "px": 25.4 / 96}[unit] * float(m2.group(1))

    unit = 25.4 / 96  # если юнит не определить - считаем как px
    vb = attr("viewBox")
    if vb:
        try:
            vbw = float(vb.split()[2])
        except (IndexError, ValueError):
            vbw = 0.0
        width_mm = length_mm(attr("width"))
        if vbw > 0 and width_mm:
            unit = width_mm / vbw
    return attrs, inner, unit


def compose(source_text, matrix):
    """Собирает целевой документ: 220x220 мм, слой + группа с исходником."""
    root_attrs, inner, unit = split_source(source_text)

    ns = dict(NAMESPACES)
    for name, url in re.findall(r'(xmlns(?::[\w.-]+)?)\s*=\s*"([^"]*)"', root_attrs):
        ns.setdefault(name, url)
    ns_decl = "\n   ".join('%s="%s"' % (k, v) for k, v in ns.items())

    inner_block = inner.strip("\n")
    if abs(unit - 1.0) > 1e-9:
        inner_block = '<g transform="scale(%s)">\n%s\n</g>' % (_num(unit), inner_block)

    transform = ""
    if matrix:
        transform = ' transform="matrix(%s)"' % ",".join(_num(v) for v in matrix)

    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="no"?>\n'
        "<svg\n   %s\n"
        '   width="%smm"\n   height="%smm"\n   viewBox="0 0 %s %s"\n'
        '   version="1.1"\n   id="svg1">\n'
        '  <sodipodi:namedview\n     id="namedview1"\n     pagecolor="#ffffff"\n'
        '     bordercolor="#666666"\n     borderopacity="1.0"\n'
        '     inkscape:showpageshadow="2"\n     inkscape:pageopacity="0.0"\n'
        '     inkscape:pagecheckerboard="0"\n     inkscape:deskcolor="#d1d1d1"\n'
        '     inkscape:document-units="mm"\n     showgrid="false" />\n'
        '  <defs id="defs1" />\n'
        '  <g inkscape:groupmode="layer" inkscape:label="%s" id="layer1">\n'
        '    <g id="%s"%s>\n%s\n    </g>\n  </g>\n</svg>\n'
    ) % (
        ns_decl,
        _num(PAGE_W_MM), _num(PAGE_H_MM), _num(PAGE_W_MM), _num(PAGE_H_MM),
        LAYER_LABEL, GROUP_ID, transform, inner_block,
    )


def matrix_from_bbox(bbox, target=TARGET):
    """Поворот по часовой на 90 + независимый масштаб по осям + сдвиг:
    габарит bbox попадает ровно в target (x, y, w, h)."""
    x0, y0, w, h = bbox
    tx, ty, tw, th = target
    sx = tw / h          # исходная высота -> ширина результата
    sy = th / w          # исходная ширина -> высота результата
    e = tx + sx * (y0 + h)
    f = ty - sy * x0
    # x' = -sx*y + e ; y' = sy*x + f  (поворот по часовой стрелке)
    return (0.0, sy, -sx, 0.0, e, f)


def export_svg(path):
    """Экшен Inkscape: сохранить документ на место."""
    actions = "select-all;export-overwrite:true;export-type:svg;export-do"
    return run_inkscape([path, "--actions=" + actions])


# ---------------------------------------------------------------- шаг 1: main


def make_plot(path, out_path):
    source = path.read_text(encoding="utf-8-sig")
    out_path.parent.mkdir(parents=True, exist_ok=True)

    # замер исходника делаем уже в новом документе: там 1 юнит = 1 мм,
    # поэтому координаты совпадают с исходной страницей
    out_path.write_text(compose(source, None), encoding="utf-8")
    matrix = matrix_from_bbox(query_bbox_mm(out_path))

    measured = None
    for _ in range(MAX_PASSES):
        out_path.write_text(compose(source, matrix), encoding="utf-8")
        proc = export_svg(out_path)
        if not out_path.exists() or out_path.stat().st_size == 0:
            raise RuntimeError("Inkscape не сохранил файл:\n" + (proc.stderr or "")[-800:])

        measured = query_bbox_mm(out_path)
        if max(abs(measured[i] - TARGET[i]) for i in range(4)) <= TOL_MM:
            break

        # доводка: масштаб правим относительно измеренного, сдвиг - по остатку
        sx, sy = -matrix[2], matrix[1]
        e, f = matrix[4], matrix[5]
        sx *= TARGET[2] / measured[2]
        sy *= TARGET[3] / measured[3]
        e += TARGET[0] - measured[0]
        f += TARGET[1] - measured[1]
        matrix = (0.0, sy, -sx, 0.0, e, f)

    return measured, max(abs(measured[i] - TARGET[i]) for i in range(4))


# ---------------------------------------------------------------- шаг 2: main


def make_gcode(svg_path, out_path, y_offset):
    svg_path = Path(svg_path)
    if not svg_path.exists():
        raise RuntimeError("нет входного SVG: %s" % svg_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    params = dict(GCODE_SETTINGS)
    params["directory"] = str(out_path.parent)
    params["filename"] = out_path.name
    params["vertical_offset"] = _num(y_offset)

    args = [EXT_PYTHON, "laser.py"]
    args += ["--%s=%s" % (k, v) for k, v in params.items()]
    args.append(str(svg_path))

    env = dict(os.environ)
    env["PYTHONPATH"] = str(INKEX_DIR)
    env["LC_ALL"] = "C"
    env["LANG"] = "C"

    proc = subprocess.run(
        args,
        cwd=str(EXT_DIR),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=GCODE_TIMEOUT,
    )

    if not out_path.exists() or out_path.stat().st_size == 0:
        raise RuntimeError("G-code не создан:\n" + (proc.stderr or proc.stdout or "")[-1200:])

    return out_path.stat().st_size


# --------------------------------------------------------------------- main --


def natural_key(name):
    """Естественный порядок: page_2 идёт раньше page_10."""
    return [int(part) if part.isdigit() else part.lower()
            for part in re.split(r"(\d+)", name)]


def page_number(*names):
    """Номер страницы из имени файла: page_7 -> 7. Иначе None."""
    for name in names:
        if not name:
            continue
        found = re.search(r"(\d+)", name)
        if found:
            return int(found.group(1))
    return None


class Progress:
    """Прогресс-бар: живая перерисовываемая строка в терминале,
    обычный построчный вывод при перенаправлении в файл."""

    def __init__(self, total, width=28):
        self.total = max(1, total)
        self.done = 0
        self.width = width
        self.tty = sys.stdout.isatty()
        self.t0 = time.monotonic()
        self.text = ""

    def _render(self):
        frac = self.done / self.total
        filled = int(round(self.width * frac))
        bar = "#" * filled + "." * (self.width - filled)
        eta = ""
        if self.done:
            elapsed = time.monotonic() - self.t0
            remain = elapsed / self.done * (self.total - self.done)
            eta = "  ETA %d:%02d" % (remain // 60, remain % 60)
        line = "[%s] %3d%%  %d/%d  %s%s" % (
            bar, int(frac * 100), self.done, self.total, self.text, eta)
        sys.stdout.write("\r" + line[:230] + "\x1b[K")
        sys.stdout.flush()

    def set(self, text):
        self.text = text
        if self.tty:
            self._render()

    def log(self, msg):
        if self.tty:
            sys.stdout.write("\r\x1b[K")
        sys.stdout.write(msg + "\n")
        sys.stdout.flush()
        if self.tty:
            self._render()

    def advance(self, text=None):
        self.done = min(self.total, self.done + 1)
        if text is not None:
            self.text = text
        if self.tty:
            self._render()

    def finish(self):
        if self.tty:
            sys.stdout.write("\n")
            sys.stdout.flush()


def main(argv):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    force = "--force" in argv
    only_gcode = "--only-gcode" in argv
    no_gcode = "--no-gcode" in argv
    force_bar = "--bar" in argv
    files = [Path(a).resolve() for a in argv[1:] if not a.startswith("--")]

    # jobs: (имя_plot_без_расширения, исходник_или_None)
    if files:
        jobs = [(p.stem + PLOT_SUFFIX, p) for p in files]
    elif only_gcode:
        jobs = [(p.stem, None) for p in sorted(PLOT_DIR.glob("*.svg"),
                                               key=lambda p: natural_key(p.name))]
    else:
        sources = sorted(
            (p for p in SRC_DIR.glob("*.svg") if not p.stem.endswith(PLOT_SUFFIX)),
            key=lambda p: natural_key(p.name),
        )
        jobs = [(p.stem + PLOT_SUFFIX, p) for p in sources]

    if not jobs:
        where = PLOT_DIR if only_gcode else SRC_DIR
        print("Нечего обрабатывать: в %s нет *.svg" % where)
        return 1
    if not Path(INKSCAPE).exists():
        print("Не найден Inkscape: %s" % INKSCAPE)
        return 2
    if not no_gcode and not Path(EXT_PYTHON).exists():
        print("Не найден python Inkscape: %s" % EXT_PYTHON)
        return 2

    total = len(jobs)
    failed = 0
    plot_made = 0
    gcode_made = 0
    t_start = time.monotonic()

    pbar = Progress(total)
    if force_bar:
        pbar.tty = True
    pbar.log("Страниц: %d | plot -> %s | gcode -> %s"
             % (total, PLOT_DIR.relative_to(BASE), GCODE_DIR.relative_to(BASE)))

    for index, (plot_name, src) in enumerate(jobs, start=1):
        plot_path = PLOT_DIR / (plot_name + ".svg")
        gcode_path = GCODE_DIR / (plot_name + ".gcode")

        title = src.name if src is not None else plot_path.name

        # чётность - по номеру страницы в имени файла, а не по позиции в списке
        number = page_number(title, plot_name)
        is_odd = (number % 2 == 1) if number is not None else (index % 2 == 1)
        y_offset = Y_OFFSET_ODD if is_odd else Y_OFFSET_EVEN
        parity = "нечётная" if is_odd else "чётная"

        if not pbar.tty:
            print("\n[%d/%d] %s (стр. %s, %s)"
                  % (index, total, title, number if number is not None else "?", parity))

        try:
            # --- шаг 1: страница для плоттера
            if not only_gcode:
                pbar.set("%s | plot" % title)
                fresh = (not force and plot_path.exists()
                         and plot_path.stat().st_mtime >= src.stat().st_mtime)
                if fresh:
                    if not pbar.tty:
                        print("  plot: уже готов (%s)" % plot_path.name)
                else:
                    got, err = make_plot(src, plot_path)
                    plot_made += 1
                    if not pbar.tty:
                        print("  plot: %s -> x=%.1f y=%.1f w=%.1f h=%.1f мм (отклонение %.2f)"
                              % (plot_path.name, got[0], got[1], got[2], got[3], err))

            # --- шаг 2: G-code только из готовой страницы в out\plot
            if not no_gcode:
                if not plot_path.exists():
                    raise RuntimeError("нет %s (сначала нужен шаг plot)" % plot_path)

                pbar.set("%s | gcode, Y %+.0f" % (title, y_offset))
                stale = (force or not gcode_path.exists()
                         or gcode_path.stat().st_mtime < plot_path.stat().st_mtime)
                if stale:
                    size = make_gcode(plot_path, gcode_path, y_offset)
                    gcode_made += 1
                    if not pbar.tty:
                        print("  gcode: %s <- %s (%.0f КБ), %s, Y offset %.0f"
                              % (gcode_path.name, plot_path.name, size / 1024,
                                 parity, y_offset))
                elif not pbar.tty:
                    print("  gcode: уже готов (%s), %s, Y offset %.0f"
                          % (gcode_path.name, parity, y_offset))
        except Exception as exc:  # noqa: BLE001
            failed += 1
            pbar.log("  ОШИБКА [%d/%d] %s: %s" % (index, total, title, exc))

        pbar.advance()

    pbar.finish()
    elapsed = time.monotonic() - t_start
    print("\nГотово: %d из %d страниц за %d:%02d (plot: %d, gcode: %d, ошибок: %d)"
          % (total - failed, total, elapsed // 60, elapsed % 60,
             plot_made, gcode_made, failed))
    return 0 if not failed else 3


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
