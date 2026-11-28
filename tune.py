# -*- coding: utf-8 -*-
"""
tune.py — компактный редактор настроек рендера на Tkinter.
Вкладки по категориям, только настройка и сохранение конфига.
Генерация — через handwrite.py --cfg data/tune_cfg.json
"""
import argparse
import json
import os
import tkinter as tk
from tkinter import ttk

import render

CFG_PATH = os.path.join("data", "tune_cfg.json")

# (ключ, метка, min, max, шаг)
PARAMS = {
    "Почерк": [
        ("connect",            "Связки",            0.0,  1.0,  0.05),
        ("warp",               "Упругая деформ.",   0.0,  0.3,  0.01),
        ("drift",              "Дрейф края, мм",    0.0,  30.0, 1.0),
        ("line_sag",           "Завал строки, мм",  0.0,  10.0, 0.5),
        ("word_rot",           "Наклон слова, °",   0.0,  5.0,  0.2),
        ("jitter_rot",         "Дрожь наклона, °",  0.0,  2.0,  0.05),
        ("jitter_scale",       "Дрожь размера",     0.0,  0.1,  0.005),
        ("jitter_shear",       "Дрожь shear",       0.0,  0.1,  0.005),
        ("baseline_jitter",    "Дрожь базовой",     0.0,  0.5,  0.02),
        ("slope",              "Наклон строки",     0.0,  0.02, 0.001),
        ("line_scale",         "Масштаб строки",    0.0,  0.05, 0.002),
        ("page_margin_jitter", "Сдвиг полей, мм",   0.0,  10.0, 0.5),
    ],
    "Размеры": [
        ("xh",            "Высота строчн., мм", 1.2, 5.0,  0.1),
        ("pen",           "Толщина пера, мм",   0.15, 0.8,  0.02),
        ("gap",           "Зазор между букв",   0.1,  1.5,  0.05),
        ("space",         "Ширина пробела",     1.0,  6.0,  0.2),
        ("para_indent",   "Отступ <p>, мм",     0.0,  30.0, 1.0),
        ("para_indent_jitter", "Разброс отступа, мм", 0.0, 10.0, 0.5),
    ],
    "Чернила": [
        ("ink_texture", "Текстура чернил",  0.0,  0.3,  0.01),
        ("ink_breaks",  "Разрывы штриха",   0.0,  0.3,  0.01),
    ],
    "Страница": [
        ("first", "Первая линейка, мм", 10.0, 40.0, 1.0),
        ("line",  "Шаг линеек, мм",     5.0,  12.0, 0.5),
        ("left",  "Левое поле, мм",     5.0,  40.0, 1.0),
        ("right", "Правое поле, мм",    5.0,  40.0, 1.0),
    ],
}

PRESETS = ["neat", "natural", "wild", "print"]

PAGE_DEFAULTS = {
    "first": 22.0, "line": 8.0, "left": 20.0, "right": 10.0, "drift": 8.0,
}
_DEFAULTS = {**render.DEFAULT_CFG, **PAGE_DEFAULTS}


def default_cfg():
    return {**render.DEFAULT_CFG, **render.PRESETS["natural"], **PAGE_DEFAULTS}


def load_cfg(path=CFG_PATH):
    if not os.path.exists(path):
        return default_cfg()
    try:
        with open(path, encoding="utf-8") as f:
            loaded = json.load(f)
    except Exception:
        return default_cfg()
    cfg = default_cfg()
    cfg.update(loaded)
    return cfg


def save_cfg(cfg, path=CFG_PATH):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


def apply_preset(cfg, preset):
    base = {**render.DEFAULT_CFG, **render.PRESETS.get(preset, {}), **PAGE_DEFAULTS}
    keep_keys = {"xh", "pen", "gap", "space", "first", "line", "left", "right"}
    keep = {k: cfg[k] for k in keep_keys if k in cfg}
    cfg.clear()
    cfg.update(base)
    cfg.update(keep)


def fmt_val(v, step):
    if step < 0.01:
        return f"{v:.3f}"
    if step < 0.1:
        return f"{v:.2f}"
    return f"{v:.1f}"


class TuneApp:
    def __init__(self, root, cfg_path=CFG_PATH):
        self.root = root
        self.cfg_path = cfg_path
        self.cfg = load_cfg(cfg_path)
        self.widgets = {}  # key -> {"var", "label"}

        root.title("Настройки рендера")
        root.geometry("420x520")
        root.resizable(False, False)

        # --- пресеты ---
        preset_frame = ttk.LabelFrame(root, text="Пресет", padding=(6, 4))
        preset_frame.pack(fill=tk.X, padx=8, pady=(8, 4))
        for preset in PRESETS:
            ttk.Button(preset_frame, text=preset, width=8,
                       command=lambda p=preset: self.set_preset(p)).pack(
                side=tk.LEFT, expand=True, padx=2)

        # --- вкладки ---
        self.notebook = ttk.Notebook(root)
        self.notebook.pack(fill=tk.BOTH, expand=True, padx=8, pady=4)

        for cat, plist in PARAMS.items():
            tab = ttk.Frame(self.notebook, padding=(6, 4))
            self.notebook.add(tab, text=cat)

            for i, (key, label, lo, hi, step) in enumerate(plist):
                val = self.cfg.get(key, _DEFAULTS.get(key, 0.0))
                var = tk.DoubleVar(value=val)

                row_frame = ttk.Frame(tab)
                row_frame.pack(fill=tk.X, pady=2)

                ttk.Label(row_frame, text=label, width=20, anchor="w").pack(
                    side=tk.LEFT)

                scale = ttk.Scale(row_frame, from_=lo, to=hi, variable=var,
                                  orient=tk.HORIZONTAL)
                scale.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=4)

                val_label = ttk.Label(row_frame, text=fmt_val(val, step),
                                      width=6, anchor="e")
                val_label.pack(side=tk.LEFT)

                def on_change(v, key=key, lbl=val_label, step=step,
                              lo=lo, hi=hi):
                    new = round(float(v), 6)
                    new = max(lo, min(hi, new))
                    var.set(new)
                    lbl.configure(text=fmt_val(new, step))
                    self.cfg[key] = new

                var.trace_add("write",
                              lambda *a, v=var, cb=on_change: cb(v.get()))

                self.widgets[key] = {"var": var, "label": val_label}

        # --- кнопки ---
        btn_frame = ttk.Frame(root, padding=6)
        btn_frame.pack(fill=tk.X, padx=8, pady=(4, 6))
        for text, cmd in [("Сохранить", self.save),
                          ("Сбросить", self.reset),
                          ("Загрузить", self.load)]:
            ttk.Button(btn_frame, text=text, command=cmd).pack(
                side=tk.LEFT, expand=True, padx=2)

        self.status = ttk.Label(root, text="", relief="sunken", anchor="w")
        self.status.pack(fill=tk.X, padx=8, pady=(0, 6))

    def set_preset(self, preset):
        apply_preset(self.cfg, preset)
        self._sync_widgets()
        self.status.configure(text=f"Пресет: {preset}")

    def _sync_widgets(self):
        for key, w in self.widgets.items():
            val = self.cfg.get(key, _DEFAULTS.get(key, 0.0))
            w["var"].set(val)

    def save(self):
        save_cfg(self.cfg, self.cfg_path)
        self.status.configure(text=f"Сохранено: {self.cfg_path}")

    def reset(self):
        # Возвращает к дефолтным значениям из render.py (DEFAULT_CFG + natural preset)
        self.cfg = default_cfg()
        self._sync_widgets()
        self.status.configure(text="Сброшено к дефолтным значениям")

    def load(self):
        self.cfg = load_cfg(self.cfg_path)
        self._sync_widgets()
        self.status.configure(text=f"Загружено: {self.cfg_path}")


def main():
    ap = argparse.ArgumentParser(description="Редактор настроек рендера")
    ap.add_argument("--cfg", default=CFG_PATH, help="путь к конфиг JSON")
    ap.add_argument("--save", default=None, help="сохранить под этим путём")
    args = ap.parse_args()

    root = tk.Tk()
    app = TuneApp(root, cfg_path=args.cfg)
    if args.save:
        app.cfg_path = args.save
    root.mainloop()

    if args.save:
        save_cfg(app.cfg, args.save)
        print(f"Сохранено: {args.save}")


if __name__ == "__main__":
    main()