# Пиала-подсвечник REVER (гипс)

Версия 2: Ø96 × 44 мм, стенка 6, толстая круглая кромка R3, низкий широкий подстав Ø56. Внутри у края гравировка логотипа REVER (31 мм), снаружи два орнамента «қошқар мүйіз» (вариант A, 34 мм) друг напротив друга, на дне крестик под фитиль.
Версия 1 (Ø98 × 52, стенка 5, ножка Ø48) — коммит 7410ca8, её рендеры в `renders/v1/`.
Требования к модели описаны в [TZ.md](TZ.md).

| Файл | Что это |
|---|---|
| `TZ.md` | техническое задание (оно же промт для моделлера или ИИ) |
| `profile.svg` | чертёж: разрез и вид сверху с размерами |
| `logo_rever.svg` | логотип, исходник |
| `ornament_koshkar_muyiz.svg` | выбранный орнамент, 1:1 |
| `cross_center.svg` | крестик разметки центра, 1:1 |
| `make_refs.py` | размеры, профиль, рисунки орнаментов (A, B, C и первый вариант), генерация SVG |
| `build_piala.py` | сборка модели: STL для печати мастер-модели и PLY для Blender |
| `blender_scene.py` | сцена Blender: материал «гипс», студия, 7 камер, рендеры, `.blend` |
| `renders/v2/`, `renders/v1/` | превью рендеров по версиям |

## Как собрать

Модель (около 20 секунд; результат в `dist/piala_rever_v2/`: STL, PLY и отчёт проверки `check.txt`):

```bash
python3 models/piala_rever/build_piala.py
```

Сцена, рендеры 2048 × 2048 и `piala_rever_v2.blend` (Blender 4.2+, на 4 ядрах CPU около 35 минут):

```bash
blender -b --factory-startup -P models/piala_rever/blender_scene.py -- --res 2048 --samples 64
```

Быстрый черновик отдельных кадров:

```bash
blender -b --factory-startup -P models/piala_rever/blender_scene.py -- --res 600 --samples 24 --only 01,05
```

Другой орнамент (`v1`, `a`, `b`, `c`; по умолчанию `a`, задаётся в `make_refs.ORNAMENT`):

```bash
python3 models/piala_rever/build_piala.py --ornament c
```

После правки размеров в `make_refs.py` обновите чертёж и SVG:

```bash
python3 models/piala_rever/make_refs.py
```
