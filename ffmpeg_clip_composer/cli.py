"""Интерфейс командной строки ffmpeg-clip-composer."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from . import __version__
from .ffmpeg_backend import POSITION_PRESETS, render_circle_mask, render_fade, render_overlay
from .media import ComposerError, check_ffmpeg, check_moviepy, select_backend
from .moviepy_backend import render_circle_mask_moviepy, render_fade_moviepy, render_overlay_moviepy
from .synth import VALID_PATTERNS, generate_clip


def _add_common_compose_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("-b", "--background", required=True, help="Путь к фоновому видео.")
    parser.add_argument("-f", "--foreground", required=True, help="Путь к переднему видео или изображению.")
    parser.add_argument("-o", "--output", required=True, help="Путь к выходному MP4-файлу.")
    parser.add_argument(
        "--position",
        default="center",
        help=f"Позиция вставки: {', '.join(POSITION_PRESETS)} или координаты X:Y.",
    )
    parser.add_argument("--margin", type=int, default=24, help="Отступ от краёв в пикселях (по умолчанию 24).")
    parser.add_argument("--start", type=float, default=0.0, help="Секунда начала показа вставки (по умолчанию 0).")
    parser.add_argument("--fg-duration", type=float, default=None, help="Длительность показа вставки в секундах.")
    parser.add_argument("--duration", type=float, default=None, help="Итоговая длительность ролика в секундах.")
    parser.add_argument("--fade-in", type=float, default=0.0, help="Плавное появление в начале (сек).")
    parser.add_argument("--fade-out", type=float, default=0.0, help="Плавное затухание в конце (сек).")
    parser.add_argument("--fps", type=float, default=None, help="Частота кадров на выходе (по умолчанию из фона).")
    parser.add_argument(
        "--audio",
        choices=("background", "foreground", "none"),
        default="background",
        help="Источник аудиодорожки (по умолчанию background).",
    )
    parser.add_argument("--crf", type=int, default=23, help="Качество H.264 CRF для ffmpeg (по умолчанию 23).")
    parser.add_argument(
        "--backend",
        choices=("auto", "ffmpeg", "moviepy"),
        default="auto",
        help="Бэкенд рендеринга (по умолчанию auto).",
    )
    parser.add_argument("--json", action="store_true", help="Вывести результат в формате JSON.")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ffmpeg_clip_composer",
        description="ffmpeg-clip-composer — локальная утилита для сборки коротких видеороликов (overlay, circle-mask, fade).",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")

    subparsers = parser.add_subparsers(dest="command", required=True)

    p_overlay = subparsers.add_parser("overlay", help="Наложить передний клип или изображение на фон.")
    _add_common_compose_args(p_overlay)
    p_overlay.add_argument(
        "--scale",
        type=float,
        default=0.5,
        help="Ширина вставки как доля от ширины фона (по умолчанию 0.5).",
    )
    p_overlay.add_argument("--width", type=int, default=None, help="Точная ширина вставки в пикселях (приоритетнее --scale).")

    p_circle = subparsers.add_parser("circle-mask", help="Наложить передний клип в круглой маске поверх фона.")
    _add_common_compose_args(p_circle)
    p_circle.add_argument(
        "--scale",
        type=float,
        default=0.65,
        help="Диаметр круга как доля от меньшей стороны фона (по умолчанию 0.65).",
    )
    p_circle.add_argument("--diameter", type=int, default=None, help="Точный диаметр круга в пикселях.")
    p_circle.add_argument(
        "--feather",
        type=float,
        default=2.0,
        help="Ширина сглаживания края маски в пикселях (только ffmpeg, по умолчанию 2.0).",
    )

    p_fade = subparsers.add_parser("fade", help="Склеить один или несколько клипов с плавными переходами.")
    p_fade.add_argument("-i", "--inputs", nargs="+", required=True, help="Входные видеофайлы (1 и более).")
    p_fade.add_argument("-o", "--output", required=True, help="Путь к выходному MP4-файлу.")
    p_fade.add_argument(
        "--transition",
        choices=("crossfade", "black"),
        default="crossfade",
        help="Тип перехода между клипами: crossfade (перетекание) или black (через чёрный).",
    )
    p_fade.add_argument(
        "--transition-duration",
        type=float,
        default=0.5,
        help="Длительность перехода между клипами в секундах (по умолчанию 0.5).",
    )
    p_fade.add_argument("--fade-in", type=float, default=0.4, help="Плавное появление в начале ролика (сек).")
    p_fade.add_argument("--fade-out", type=float, default=0.4, help="Плавное затухание в конце ролика (сек).")
    p_fade.add_argument("--width", type=int, default=None, help="Ширина итогового видео (по умолчанию из 1-го клипа).")
    p_fade.add_argument("--height", type=int, default=None, help="Высота итогового видео (по умолчанию из 1-го клипа).")
    p_fade.add_argument("--fps", type=float, default=None, help="FPS итогового видео (по умолчанию из 1-го клипа).")
    p_fade.add_argument("--crf", type=int, default=23, help="Качество H.264 CRF для ffmpeg (по умолчанию 23).")
    p_fade.add_argument(
        "--backend",
        choices=("auto", "ffmpeg", "moviepy"),
        default="auto",
        help="Бэкенд рендеринга (по умолчанию auto).",
    )
    p_fade.add_argument("--json", action="store_true", help="Вывести результат в формате JSON.")

    p_synth = subparsers.add_parser("synth", help="Сгенерировать синтетический тестовый MP4-клип.")
    p_synth.add_argument("-o", "--output", required=True, help="Путь к выходному MP4-файлу.")
    p_synth.add_argument("--duration", type=float, default=2.0, help="Длительность в секундах (по умолчанию 2.0).")
    p_synth.add_argument("--width", type=int, default=640, help="Ширина в пикселях (по умолчанию 640).")
    p_synth.add_argument("--height", type=int, default=360, help="Высота в пикселях (по умолчанию 360).")
    p_synth.add_argument("--fps", type=int, default=24, help="FPS (по умолчанию 24).")
    p_synth.add_argument("--color", default="#2563eb", help="Цвет для шаблона solid (по умолчанию #2563eb).")
    p_synth.add_argument("--pattern", choices=VALID_PATTERNS, default="solid", help="Шаблон кадра (по умолчанию solid).")
    p_synth.add_argument("--with-audio", action="store_true", help="Добавить синусоидальную аудиодорожку.")
    p_synth.add_argument("--audio-freq", type=int, default=440, help="Частота тона в Гц (по умолчанию 440).")
    p_synth.add_argument("--json", action="store_true", help="Вывести результат в формате JSON.")

    p_doctor = subparsers.add_parser("doctor", help="Проверить доступность ffmpeg, ffprobe и опционального moviepy.")
    p_doctor.add_argument("--json", action="store_true", help="Вывести отчёт в формате JSON.")

    return parser


def _print_result(mode: str, backend: str, info, as_json: bool) -> None:
    payload = {"mode": mode, "backend": backend, **info.to_dict()}
    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(
            f"[{mode} | {backend}] {info.path} "
            f"({info.width}x{info.height}, {info.fps:.2f} fps, {info.duration:.2f}s, "
            f"audio={'yes' if info.has_audio else 'no'}, {info.size_bytes} bytes)"
        )


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "doctor":
            ff = check_ffmpeg()
            mp = check_moviepy()
            try:
                default_backend = select_backend("auto")
            except ComposerError:
                default_backend = None
            report = {
                "version": __version__,
                **ff,
                **mp,
                "default_backend": default_backend,
            }
            if args.json:
                print(json.dumps(report, ensure_ascii=False, indent=2))
            else:
                print(f"ffmpeg-clip-composer {__version__}")
                print(f"ffmpeg:  {ff['ffmpeg_version'] or 'не найден'}")
                print(f"ffprobe: {ff['ffprobe_version'] or 'не найден'}")
                print(f"moviepy: {mp['moviepy_version'] if mp['moviepy_available'] else 'не установлен (опционально)'}")
                print(f"Бэкенд по умолчанию: {default_backend or 'нет доступного'}")
            return 0 if default_backend is not None else 1

        if args.command == "synth":
            info = generate_clip(
                Path(args.output),
                duration=args.duration,
                width=args.width,
                height=args.height,
                fps=args.fps,
                color=args.color,
                pattern=args.pattern,
                with_audio=args.with_audio,
                audio_freq=args.audio_freq,
            )
            _print_result("synth", "ffmpeg", info, args.json)
            return 0

        backend = select_backend(args.backend)

        if args.command == "overlay":
            if backend == "moviepy":
                info = render_overlay_moviepy(
                    args.background,
                    args.foreground,
                    args.output,
                    scale=args.scale,
                    width=args.width,
                    position=args.position,
                    margin=args.margin,
                    start=args.start,
                    fg_duration=args.fg_duration,
                    duration=args.duration,
                    fade_in=args.fade_in,
                    fade_out=args.fade_out,
                    fps=args.fps,
                    audio=args.audio,
                )
            else:
                info = render_overlay(
                    args.background,
                    args.foreground,
                    args.output,
                    scale=args.scale,
                    width=args.width,
                    position=args.position,
                    margin=args.margin,
                    start=args.start,
                    fg_duration=args.fg_duration,
                    duration=args.duration,
                    fade_in=args.fade_in,
                    fade_out=args.fade_out,
                    fps=args.fps,
                    audio=args.audio,
                    crf=args.crf,
                )
            _print_result("overlay", backend, info, args.json)
            return 0

        if args.command == "circle-mask":
            if backend == "moviepy":
                info = render_circle_mask_moviepy(
                    args.background,
                    args.foreground,
                    args.output,
                    scale=args.scale,
                    diameter=args.diameter,
                    position=args.position,
                    margin=args.margin,
                    start=args.start,
                    fg_duration=args.fg_duration,
                    duration=args.duration,
                    fade_in=args.fade_in,
                    fade_out=args.fade_out,
                    fps=args.fps,
                    audio=args.audio,
                )
            else:
                info = render_circle_mask(
                    args.background,
                    args.foreground,
                    args.output,
                    scale=args.scale,
                    diameter=args.diameter,
                    feather=args.feather,
                    position=args.position,
                    margin=args.margin,
                    start=args.start,
                    fg_duration=args.fg_duration,
                    duration=args.duration,
                    fade_in=args.fade_in,
                    fade_out=args.fade_out,
                    fps=args.fps,
                    audio=args.audio,
                    crf=args.crf,
                )
            _print_result("circle-mask", backend, info, args.json)
            return 0

        if args.command == "fade":
            if backend == "moviepy":
                info = render_fade_moviepy(
                    args.inputs,
                    args.output,
                    transition_duration=args.transition_duration,
                    fade_in=args.fade_in,
                    fade_out=args.fade_out,
                    fps=args.fps,
                )
            else:
                info = render_fade(
                    args.inputs,
                    args.output,
                    transition=args.transition,
                    transition_duration=args.transition_duration,
                    fade_in=args.fade_in,
                    fade_out=args.fade_out,
                    width=args.width,
                    height=args.height,
                    fps=args.fps,
                    crf=args.crf,
                )
            _print_result("fade", backend, info, args.json)
            return 0

        parser.error(f"Неизвестная команда: {args.command}")
        return 2
    except ComposerError as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 1
