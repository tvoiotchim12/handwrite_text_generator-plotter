# Рукописный текст из своего почерка

Инструмент, который превращает сканы обычного прописного почерка в готовые
страницы «от руки»: PDF для печати и SVG для плоттера. Буквы не рисуются
шрифтом — они вырезаны из вашего письма, поэтому сохраняют наклон, нажим и
характер линии.

<p align="center">
  <img src="docs/preview.png" alt="Пример страницы, отрендеренной из рукописных глифов" width="760">
</p>

<p align="center"><i>Пример: заголовок и текст, собранные из почерка в <code>data/glyphs/</code>.</i></p>

## Что умеет

- **Печать текста «от руки»** на A5/A4 — с вариантами каждой буквы, связками,
  неровной строкой, дрейфом полей и текстурой чернил.
- **Заголовки и красная строка** простой разметкой `<h>…</h>` и `<p>`.
- **PDF** для принтера и **SVG** с осевыми линиями для плоттера/лазера.
- **Подбор параметров** в живом Tkinter-редакторе и сохранение в JSON.
- **Ручная настройка связок** — точки входа/выхода букв.
- **Полный цикл оцифровки**: бланк → печать → сканы → нарезка глифов → рендер.
- Готовый набор из **285 глифов (88 символов)**, уже лежащий в `data/glyphs/`,
  — можно печатать сразу после установки.

## Что нужно

- **Python 3.10+** и пакеты из `requirements.txt` — для рендера PDF/SVG.
- **Tkinter** — для `tune.py` и `anchors.py`. В Windows входит в Python,
  в Linux может понадобиться пакет `python3-tk`.
- **Inkscape 1.x** — **обязателен только для `auto.py`**: он вызывает
  `inkscape.com` из командной строки, чтобы пересобрать SVG под лист
  плоттера/лазера. Для `handwrite.py`, `render.py` и `vector.py` Inkscape
  не нужен.
- **Расширение J Tech Community Laser Tool** — тоже только для `auto.py`,
  если нужен G-code.
- **vpype** (опционально) — для отправки SVG на плоттер.

## Установка

```bash
git clone <адрес-репозитория>
cd <папка-проекта>

python -m venv .venv
# Windows:
.venv\Scripts\activate
# Linux / macOS:
source .venv/bin/activate

pip install -r requirements.txt
```

### Inkscape для `auto.py`

1. Установите [Inkscape 1.x](https://inkscape.org/release/).
2. Установите расширение **J Tech Community Laser Tool** в Inkscape.
3. Откройте `auto.py` и поправьте пути в начале файла под свою установку:

   ```python
   INKSCAPE = r"D:\inkscape\bin\inkscape.com"
   EXT_PYTHON = r"D:\inkscape\bin\python.exe"
   EXT_DIR = Path(r"D:\inkscape\share\inkscape\extensions\laser")
   INKEX_DIR = Path(r"D:\inkscape\share\inkscape\extensions")
   ```

   Сейчас там стоят пути вида `D:\inkscape\...`. Если Inkscape установлен
   в `C:\Program Files\Inkscape`, укажите свои пути.

Без Inkscape всё остальное работает: PDF-страницы и SVG создаются штатно,
недоступен только шаг `SVG → G-code`.

## Быстрый старт

```bash
# одна строка текста — сразу в PDF
python handwrite.py "Привет! Это написано моим почерком." --out out/hello.pdf

# текст из файла, пресет natural
python handwrite.py --file examples/text.txt --preset natural --out out/letter.pdf

# страница через render.py, с линейками для проверки
python render.py --text examples/text.txt --rules --pages 1 --out out/page.pdf

# SVG для плоттера
python vector.py --text examples/text.txt --pages 1 --out out/page.svg
```

Результаты складываются в `out/`. Для PDF рядом с файлом дополнительно
сохраняется PNG-превью первой страницы (`handwrite.py` и `render.py`).
Эти команды **не требуют Inkscape**.

## Команды

| Файл | Назначение |
| --- | --- |
| `handwrite.py` | Основной способ печати: текст → PDF A5, с настройками из `data/tune_cfg.json`. |
| `render.py` | Движок рендера: текст → PDF A5/A4, гибкие CLI-параметры. |
| `vector.py` | Текст → SVG с осевыми линиями для плоттера. |
| `tune.py` | Tkinter-редактор параметров; сохраняет `data/tune_cfg.json`. |
| `anchors.py` | Tkinter-редактор точек входа/выхода букв; сохраняет `data/glyphs/anchors.json`. |
| `blank.py` | Генератор бланка для оцифровки нового почерка. |
| `extract.py` | Нарезка глифов из сканов бланка → `data/glyphs/`. |
| `auto.py` | SVG → SVG под лазер → G-code. Требует Inkscape и расширение J Tech. |

### `handwrite.py`

```bash
python handwrite.py "Текст одной строкой" --out out/note.pdf
python handwrite.py --file letter.txt --preset wild --seed 7
python handwrite.py --file letter.txt --no-cfg --deform 0.5
```

Пресеты: `neat` (аккуратный), `natural` (обычный), `wild` (разболтанный),
`print` (почти печатный, без связок). Параметры `data/tune_cfg.json`
применяются по умолчанию; `--no-cfg` отключает их.

### `render.py`

```bash
python render.py --text examples/text.txt --format a4 --preset natural
python render.py --text examples/text.txt --rules --pages 1
python render.py --text-str "<h>Заголовок</h><p>Абзац с отступом." --out out/demo.pdf
```

Полезные флаги: `--format a5|a4`, `--pages N`, `--seed N`, `--no-connect`,
`--deform`, `--drift`, `--no-drift`, `--sag`, `--margin-jitter`, `--first`,
`--line`, `--left`, `--right`, `--xh`, `--pen`, `--gap`, `--space`,
`--ink`, `--bg`.

### `vector.py`

```bash
python vector.py --text examples/text.txt --out out/page.svg --pages 1
python vector.py --text-str "Проба пера" --preview
python vector.py --text examples/text.txt --frame --format a5
```

SVG содержит осевые линии (skeleton) — их можно отправлять на плоттер,
например через Inkscape + vpype. **Для самого `vector.py` Inkscape не нужен.**
Inkscape обязателен только для следующего шага — `auto.py`.

### `auto.py` (нужен Inkscape)

```bash
python auto.py                  # все SVG из out/
python auto.py --no-gcode       # только подготовка SVG под лист 220×220
python auto.py --only-gcode     # только G-code по готовым out/plot/
python auto.py out\page_7.svg   # одна страница
```

`auto.py` — Windows/Inkscape-специфичный конвейер:

1. вызывает **Inkscape CLI**, чтобы пересобрать SVG под лист 220×220 мм;
2. вызывает расширение **J Tech Community Laser Tool**, чтобы получить G-code.

Перед запуском установите Inkscape 1.x и расширение J Tech, затем поправьте
пути `INKSCAPE`, `EXT_PYTHON`, `EXT_DIR`, `INKEX_DIR` в начале `auto.py`.
Параметры листа, смещения и мощность лазера тоже заданы константами под
конкретный станок — проверьте их перед первым запуском.

### `tune.py` и `anchors.py`

```bash
python tune.py                  # подобрать параметры, сохранить в JSON
python anchors.py               # настроить вход/выход букв
python anchors.py а б в --skip-done
```

`tune.py` меняет параметры рендера и сохраняет их в `data/tune_cfg.json`;
`handwrite.py` подхватывает файл автоматически. `anchors.py` сохраняет
`data/glyphs/anchors.json`, который `render.py` читает при построении связок.

## Разметка текста

Внутри текста поддерживаются два тега:

- `<h>Заголовок</h>` — крупнее обычного текста;
- `<p>` — начало абзаца с красной строкой.

Остальной текст переносится по словам автоматически.

## Структура проекта

```
.
├── blank.py              # генератор бланка
├── extract.py            # нарезка глифов из сканов
├── anchors.py            # редактор точек входа/выхода
├── render.py             # рендер PDF
├── handwrite.py          # удобная обёртка над render.py
├── tune.py               # редактор настроек
├── vector.py             # рендер SVG для плоттера
├── auto.py               # SVG → G-code через Inkscape
├── data/
│   ├── glyphs/
│   │   ├── index.json    # 285 глифов: координаты, базовая линия, файлы
│   │   ├── anchors.json  # точки входа/выхода для связок
│   │   └── *.png         # сами глифы и их маски
│   └── tune_cfg.json     # текущие настройки рендера
├── examples/             # примеры текстов
├── docs/preview.png      # пример результата
├── scans/                # ваши исходные сканы (не коммитятся)
├── out/
│   └── blank.pdf         # готовый бланк на 5 листов
├── requirements.txt
└── README.md
```

## Как это устроено

1. **`blank.py`** собирает PDF-бланк: клетки под каждую букву (строчные ×4,
   прописные ×3, цифры ×3, пунктуация ×2) и лист со строчками для свободного
   текста. Готовый бланк — `out/blank.pdf`.
2. Бланк печатается на A4 **в масштабе 100 %**, заполняется одной чёрной
   гелевой ручкой и сканируется при 300–600 dpi в цвете.
3. **`extract.py`** находит геометрию страницы по напечатанным линиям,
   привязывает каждую чернильную компоненту к своей клетке и вырезает глифы
   вместе с масками. Результат — `data/glyphs/index.json` и PNG-файлы.
4. **`anchors.py`** помогает расставить точки входа/выхода для красивых
   связок между буквами.
5. **`render.py` / `handwrite.py`** раскладывают текст по строкам: выбирают
   вариант глифа, строят связки кубическими Безье, добавляют деформацию,
   дрейф строки, случайные повороты, масштаб, текстуру чернил.
6. **`vector.py`** повторяет ту же раскладку, но вместо растра отдаёт
   скелетизированные контуры в SVG.

## Свой почерк с нуля

1. Сгенерируйте бланк:

   ```bash
   python blank.py
   ```

   Другие варианты:

   ```bash
   python blank.py --guides minimal --out blank_minimal.pdf
   python blank.py --quick                      # пробный, 2 листа
   python blank.py --lower 6 --upper 4 --digit 4 --punct 3
   ```

2. Напечатайте `out/blank.pdf` на A4 **без масштабирования** и заполните:
   - одна и та же чёрная гелевая ручка 0.5 мм;
   - каждая буква целиком внутри своей клетки;
   - варианты одной буквы пишите подряд, но каждый раз немного иначе;
   - лист свободного текста — 12–15 строк связного текста.

3. Отсканируйте листы в `scans/` (300–600 dpi, цветной режим) и положите
   расшифровку свободного текста в `scans/text.txt`.

4. Вырежьте глифы:

   ```bash
   python extract.py
   ```

5. При необходимости поправьте связки:

   ```bash
   python anchors.py
   ```

6. Подберите параметры и печатайте:

   ```bash
   python tune.py
   python handwrite.py --file examples/text.txt --out out/letter.pdf
   ```

## Настройка рендера

Основные параметры `data/tune_cfg.json` и CLI:

| Параметр | Что делает |
| --- | --- |
| `connect` | вероятность/сила связки между строчными |
| `deform` | общая сила случайных искажений |
| `drift` | дрейф левого края строки, мм |
| `line_sag` | завал строки к концу, мм |
| `page_margin_jitter` | случайный сдвиг полей страницы, мм |
| `word_rot`, `word_scale`, `word_shear` | разброс поворота/масштаба/наклона слов |
| `jitter_rot`, `jitter_scale`, `jitter_shear` | разброс отдельных букв |
| `warp` | упругая деформация контура |
| `baseline_jitter` | колебание базовой линии, мм |
| `ink_texture`, `ink_breaks` | неоднородность чернил и микропробелы |
| `xh`, `pen`, `gap`, `space` | высота строчных, толщина пера, просветы |
| `first`, `line`, `left`, `right` | поля и шаг строк |

## Требования к сканам

- 300–600 dpi, цветной режим (не ч/б).
- Сканер, а не фото с телефона. Если только телефон — строго сверху, без тени
  и вспышки.
- Лист ровно по краю стекла, без наклона.
- Плюс 2–3 скана пустого тетрадного листа — для фона и проверки.

## Ограничения

- **TTF-шрифт не собирается.** Результат — PDF-страницы и SVG, а не шрифт для
  Word/Photoshop. Ровная базовая линия и одинаковые пробелы выдали бы шрифт,
  поэтому основной сценарий — генератор страниц.
- **Нажим и микродрожание** передаются лишь приблизительно: толщина штриха
  слегка модулируется, но реального давления ручки в скане нет.
- **Связки** покрыты не для всех 33×33 пар. Частые пары строятся по якорям,
  редкие могут давать заметные «швы».
- **Неразборчивый почерк останется неразборчивым** — это ожидаемо, если цель
  сохранить характер письма.
- Инструмент предназначен для собственных текстов, конспектов и оформления.
  Не используйте его для подделки подписей и документов.


