# ffmpeg-clip-composer

CLI-утилита на Python для сборки коротких видеороликов по пресетам: наложение вставки на фон, круглая маска и склейка клипов с переходами.

По умолчанию использует системный `ffmpeg`/`ffprobe` без сторонних Python-пакетов. MoviePy подключается опционально.

## Режимы работы

- `overlay` — наложение видео или изображения поверх фона с позиционированием, масштабом и выбором аудиодорожки.
- `circle-mask` — вырезка вставки в круглую маску с мягким краем (`--feather`) и наложением на фон.
- `fade` — склейка нескольких клипов с переходом `crossfade` или через чёрный кадр (`black`).
- `synth` — генератор синтетических тестовых клипов для проверки пайплайна без исходного видео.
- `doctor` — проверка доступности `ffmpeg`, `ffprobe` и опционального `moviepy`.

## Структура

- `ffmpeg_clip_composer/cli.py` — интерфейс командной строки.
- `ffmpeg_clip_composer/ffmpeg_backend.py` — основной бэкенд на `ffmpeg`.
- `ffmpeg_clip_composer/moviepy_backend.py` — опциональный бэкенд на MoviePy.
- `ffmpeg_clip_composer/media.py`, `synth.py` — проверка файлов через `ffprobe` и генератор тестовых клипов.
- `tests/test_composer.py` — модульные и интеграционные тесты с проверкой выходного MP4.

## Запуск и тесты

```bash
python3 -m ffmpeg_clip_composer doctor
python3 -m ffmpeg_clip_composer synth -o out/bg.mp4 --duration 3 --width 640 --height 360 --pattern smptebars --with-audio
python3 -m ffmpeg_clip_composer synth -o out/fg.mp4 --duration 2.5 --width 360 --height 360 --pattern testsrc
python3 -m ffmpeg_clip_composer overlay --bg out/bg.mp4 --fg out/fg.mp4 --out out/overlay.mp4
```

Тесты (требуют `ffmpeg`, `ffprobe` и `pytest`):

```bash
pytest -v
```

## Ограничения

Бэкенд `--backend moviepy` проверен только синтаксически — в основном окружении всё работает напрямую через `ffmpeg`.
