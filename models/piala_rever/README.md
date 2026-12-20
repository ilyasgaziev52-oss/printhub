# Пиала-подсвечник REVER (гипс)

Ø98 × 52 мм. Внутри у края гравировка логотипа REVER, снаружи два орнамента «қошқар мүйіз» (вариант A) друг напротив друга, на дне крестик под фитиль.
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
| `renders/` | превью рендеров |

## Как собрать

Модель (около 10 секунд; результат в `dist/piala_rever/`: STL, PLY и отчёт проверки `check.txt`):

```bash
python3 models/piala_rever/build_piala.py
```

Сцена, рендеры 2048 × 2048 и `piala_rever_v1.blend` (Blender 4.2+, на 4 ядрах CPU около 30 минут):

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
