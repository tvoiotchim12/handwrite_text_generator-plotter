# -*- coding: utf-8 -*-
"""
handwrite.py — генератор рукописного текста на A5/A4 (без фона).
Два режима:
    python handwrite.py "Привет! Это мой почерк."
    python handwrite.py --file letter.txt --out out/letter.pdf
    python handwrite.py                      # интерактивно, по шагам

Настройки из tune.py (data/tune_cfg.json) применяются ПО УМОЛЧАНИЮ.
Чтобы игнорировать конфиг и использовать только CLI — передай --no-cfg.

Пресеты:
    neat    — аккуратный, почти без искажений
    natural — обычный почерк (по умолчанию)
    wild    — свободный, с разбросом
    print   — печатный, без связок

Печать: A5, 100% масштаб (не «по размеру страницы»), на тетрадный лист.
Разметка в тексте (два тега):
    <h>…</h>  — крупнее, заголовок (можно посреди строки)
    <p>       — красная строка, начать абзац с отступа
"""
import argparse
import json
import os
import sys
import render

PRESET_LABEL = {
    "neat":  "аккуратный",
    "natural": "обычный",
    "wild":  "размашистый",
    "print": "печатный",
}

CFG_PATH = os.path.join("data", "tune_cfg.json")

# Параметры, которые есть в tune.py и могут отсутствовать в CLI render.py.
# Для них мы напрямую патчим render.DEFAULT_CFG перед вызовом render.main.
_EXTRA_CFG_KEYS = {
    "warp", "word_rot", "word_scale", "word_shear",
    "jitter_rot", "jitter_scale", "jitter_shear",
    "baseline_jitter", "slope", "line_scale",
    "ink_texture", "ink_breaks",
    "conn_sag", "conn_scale", "conn_soft", "connect_min_gap", "connect_max_gap",
}

# Маппинг: ключ конфига -> имя CLI-аргумента render.py (если есть)
_CLI_MAP = {
    "connect":          "connect",
    "drift":            "drift",
    "line_sag":         "sag",
    "page_margin_jitter": "margin_jitter",
    "heading_scale":    "heading",
    "para_indent":      "indent",
    "para_indent_jitter": "indent_jitter",
    "first":            "first",
    "line":             "line",
    "left":             "left",
    "right":            "right",
    "xh":               "xh",
    "pen":              "pen",
    "gap":              "gap",
    "space":            "space",
}


def ask(prompt, default="", show_default=True):
    if show_default and default:
        prompt = f"{prompt} [{default}]"
    try:
        raw = input(f"{prompt}: ").strip()
    except (EOFError, KeyboardInterrupt):
        print()
        sys.exit(130)
    return raw or default


def load_tune_cfg(path=CFG_PATH):
    """Загружает конфиг tune.py. Возвращает {} если файла нет."""
    if not path or not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def interactive():
    print("=" * 56)
    print("  Рукописный текст — генератор")
    print("=" * 56)
    print()
    print("1. Текст. Строкой, или '@файл.txt', или Enter — пример.")
    raw = ask("   текст")
    if not raw:
        text = "Съешь же ещё этих мягких французских булок, да выпей чаю."
        print(f"   [пример] {text}")
    elif raw.startswith("@"):
        path = raw[1:].strip()
        try:
            with open(path, encoding="utf-8-sig") as f:
                text = " ".join(f.read().split())
            print(f"   [из {path}: {len(text)} символов]")
        except OSError as e:
            print(f"   ! не могу прочитать {path}: {e}")
            sys.exit(1)
    else:
        text = " ".join(raw.split())

    print()
    print("2. Почерк:  [1] аккуратный  [2] обычный  [3] размашистый  [4] печатный")
    ch = ask("   выбор", "2")
    preset = {"1": "neat", "2": "natural", "3": "wild", "4": "print"}.get(ch, "natural")
    print(f"   [{preset} — {PRESET_LABEL[preset]}]")

    print()
    print("3. Лист:  [a] A5  [b] A4")
    ch = ask("   выбор", "a").lower()
    fmt = "a4" if ch == "b" else "a5"
    print(f"   [{fmt.upper()}]")

    print()
    try:
        seed = int(ask("4. Номер «почерка момента» (целое)", "1"))
    except ValueError:
        seed = 1
    print(f"   [seed={seed}]")

    print()
    default_out = f"out/note_{preset}_{seed}.pdf"
    out = ask("5. Куда сохранить", default_out)
    print(f"   [{out}]")

    print()
    print("-" * 56)
    print("Генерирую...")
    print()

    tune_cfg = load_tune_cfg()
    _apply_tune_cfg_to_render(tune_cfg)

    render.main(["--out", out, "--text-str", text, "--format", fmt,
                 "--seed", str(seed), "--preset", preset])

    print()
    print("Готово.")
    print(f"  PDF:    {os.path.abspath(out)}")
    print(f"  Превью: {os.path.abspath(os.path.splitext(out)[0] + '_p1.png')}")
    print()
    print("Печать: масштаб 100% (не «по размеру страницы»).")


def _apply_tune_cfg_to_render(tune_cfg):
    """Применяет параметры tune.py, которых нет в CLI render.main,
    напрямую в render.DEFAULT_CFG. CLI-аргументы render.main имеют
    приоритет (они перезапишут эти значения внутри render.main)."""
    if not tune_cfg:
        return
    for k, v in tune_cfg.items():
        if k in _EXTRA_CFG_KEYS:
            render.DEFAULT_CFG[k] = v


def main():
    ap = argparse.ArgumentParser(description="Рукописный текст (A5/A4)")
    ap.add_argument("text", nargs="?", default=None,
                    help="текст одной строкой (в кавычках)")
    ap.add_argument("--file", "-f", default=None, help="файл с текстом (UTF-8)")
    ap.add_argument("--out", "-o", default="out/note.pdf", help="куда сохранить PDF")
    ap.add_argument("--preset", choices=sorted(PRESET_LABEL), default="natural",
                    help="neat / natural / wild / print — характер почерка")
    ap.add_argument("--no-cfg", action="store_true",
                    help="НЕ загружать настройки из data/tune_cfg.json")
    ap.add_argument("--cfg", default=None,
                    help="путь к JSON с настройками (по умолчанию data/tune_cfg.json)")

    # Все параметры, которые могут быть в конфиге tune.py — default=None,
    # чтобы отличить «не передан» от «передан явно».
    ap.add_argument("--connect", type=float, default=None,
                    help="0..1 — вероятность связки")
    ap.add_argument("--no-connect", action="store_true",
                    help="совсем без связок (печатный вид)")
    ap.add_argument("--deform", type=float, default=None,
                    help="множитель искажений (0 — ровно, 1 — как в пресете)")
    ap.add_argument("--drift", type=float, default=None,
                    help="гуляние левого края строки, мм (0 — выключить)")
    ap.add_argument("--no-drift", action="store_true",
                    help="выключить гуляние левого края")
    ap.add_argument("--sag", type=float, default=None,
                    help="завал строки к концу, мм (0 — выключить)")
    ap.add_argument("--margin-jitter", type=float, default=None,
                    help="случайный сдвиг полей страницы, мм")
    ap.add_argument("--heading", type=float, default=None,
                    help="не используется: заголовок того же размера, что текст")
    ap.add_argument("--indent", type=float, default=None,
                    help="отступ красной строки (<p>), мм")
    ap.add_argument("--indent-jitter", type=float, default=None,
                    help="разброс отступа красной строки, мм")
    ap.add_argument("--first", type=float, default=None,
                    help="первая линейка от верха листа, мм")
    ap.add_argument("--line", type=float, default=None,
                    help="шаг линеек в тетради, мм")
    ap.add_argument("--left", type=float, default=None, help="левое поле, мм")
    ap.add_argument("--right", type=float, default=None, help="правое поле, мм")
    ap.add_argument("--xh", type=float, default=None, help="высота строчных, мм")
    ap.add_argument("--pen", type=float, default=None, help="толщина пера, мм")
    ap.add_argument("--gap", type=float, default=None, help="зазор между букв, мм")
    ap.add_argument("--space", type=float, default=None, help="ширина пробела, мм")

    ap.add_argument("--seed", "-s", type=int, default=None,
                    help="зерно случайности: другое число — другой «почерк момента»")
    ap.add_argument("--rules", action="store_true",
                    help="нарисовать линейки (чтобы проверить попадание в тетрадь)")
    ap.add_argument("--pages", type=int, default=0, help="максимум страниц, 0 — все")

    args = ap.parse_args()

    if not args.file and not args.text:
        if sys.stdin.isatty():
            interactive()
            return
        ap.error("нужен текст: строкой в кавычках, через --file, "
                 "либо запустить без аргументов в терминале (интерактивно)")

    if args.file:
        with open(args.file, encoding="utf-8-sig") as f:
            text = f.read()
    else:
        text = args.text

    # --- Загрузка конфига tune.py ---
    tune_cfg = {}
    if not args.no_cfg:
        cfg_path = args.cfg if args.cfg else CFG_PATH
        tune_cfg = load_tune_cfg(cfg_path)
        if tune_cfg:
            print(f"[tune] загружен конфиг: {cfg_path}")
            _apply_tune_cfg_to_render(tune_cfg)
        else:
            print(f"[tune] конфиг не найден: {cfg_path} (используются дефолты render.py)")

    # --- Сборка команды для render.main ---
    # Базовые обязательные аргументы
    cmd = ["--out", args.out, "--text-str", text,
           "--preset", args.preset, "--format", "a5"]

    # Параметры из конфига tune.py (только те, что есть в CLI render.main)
    for cfg_key, cli_name in _CLI_MAP.items():
        if cfg_key in tune_cfg and not args.no_cfg:
            cli_flag = "--" + cli_name.replace("_", "-")
            cmd.extend([cli_flag, str(tune_cfg[cfg_key])])

    # CLI-аргументы перебивают конфиг (только если переданы явно, т.е. не None)
    if args.seed is not None:
        cmd += ["--seed", str(args.seed)]
    if args.rules:
        cmd.append("--rules")
    if args.pages:
        cmd += ["--pages", str(args.pages)]

    if args.connect is not None:
        cmd += ["--connect", str(args.connect)]
    if args.no_connect:
        cmd.append("--no-connect")
    if args.deform is not None:
        cmd += ["--deform", str(args.deform)]
    if args.drift is not None:
        cmd += ["--drift", str(args.drift)]
    if args.no_drift:
        cmd.append("--no-drift")
    if args.sag is not None:
        cmd += ["--sag", str(args.sag)]
    if args.margin_jitter is not None:
        cmd += ["--margin-jitter", str(args.margin_jitter)]
    if args.heading is not None:
        cmd += ["--heading", str(args.heading)]
    if args.indent is not None:
        cmd += ["--indent", str(args.indent)]
    if args.indent_jitter is not None:
        cmd += ["--indent-jitter", str(args.indent_jitter)]
    if args.first is not None:
        cmd += ["--first", str(args.first)]
    if args.line is not None:
        cmd += ["--line", str(args.line)]
    if args.left is not None:
        cmd += ["--left", str(args.left)]
    if args.right is not None:
        cmd += ["--right", str(args.right)]
    if args.xh is not None:
        cmd += ["--xh", str(args.xh)]
    if args.pen is not None:
        cmd += ["--pen", str(args.pen)]
    if args.gap is not None:
        cmd += ["--gap", str(args.gap)]
    if args.space is not None:
        cmd += ["--space", str(args.space)]

    render.main(cmd)
    print(f"\nPDF: {os.path.abspath(args.out)}")
    print("Печать: A5, 100% (не «по размеру страницы»).")


if __name__ == "__main__":
    main()