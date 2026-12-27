"""Основной FFmpeg-бэкенд для режимов overlay, circle-mask и fade."""

from __future__ import annotations

from pathlib import Path
from typing import Sequence

from .media import ComposerError, MediaInfo, ensure_even, probe_media, run_ffmpeg


POSITION_PRESETS = (
    "center",
    "top-left",
    "top-right",
    "bottom-left",
    "bottom-right",
    "top-center",
    "bottom-center",
    "left-center",
    "right-center",
)


def resolve_overlay_position(position: str, margin: int = 24) -> tuple[str, str]:
    """Преобразует именованную позицию или строку `X:Y` в выражения ffmpeg overlay."""
    pos = position.strip().lower()
    if margin < 0:
        raise ComposerError("Отступ --margin не может быть отрицательным.")

    presets = {
        "center": ("(W-w)/2", "(H-h)/2"),
        "top-left": (str(margin), str(margin)),
        "top-right": (f"W-w-{margin}", str(margin)),
        "bottom-left": (str(margin), f"H-h-{margin}"),
        "bottom-right": (f"W-w-{margin}", f"H-h-{margin}"),
        "top-center": ("(W-w)/2", str(margin)),
        "bottom-center": ("(W-w)/2", f"H-h-{margin}"),
        "left-center": (str(margin), "(H-h)/2"),
        "right-center": (f"W-w-{margin}", "(H-h)/2"),
    }
    if pos in presets:
        return presets[pos]

    if ":" in pos:
        raw_x, raw_y = pos.split(":", 1)
        try:
            x_val = int(raw_x.strip())
            y_val = int(raw_y.strip())
        except ValueError as exc:
            raise ComposerError(
                f"Некорректная позиция '{position}'. Ожидается одно из {', '.join(POSITION_PRESETS)} или формат X:Y."
            ) from exc
        return str(x_val), str(y_val)

    raise ComposerError(
        f"Неизвестная позиция '{position}'. Допустимые значения: {', '.join(POSITION_PRESETS)} или формат X:Y."
    )


def _validate_fade_times(total_duration: float, fade_in: float, fade_out: float) -> tuple[float, float]:
    if fade_in < 0 or fade_out < 0:
        raise ComposerError("Длительность fade-in и fade-out не может быть отрицательной.")
    fi = min(fade_in, total_duration)
    fo = min(fade_out, max(0.0, total_duration - fi))
    return fi, fo


def _append_video_fades(label_in: str, label_out: str, total_duration: float, fade_in: float, fade_out: float) -> str:
    fi, fo = _validate_fade_times(total_duration, fade_in, fade_out)
    filters: list[str] = []
    if fi > 0:
        filters.append(f"fade=t=in:st=0:d={fi:.4f}")
    if fo > 0:
        st_out = max(0.0, total_duration - fo)
        filters.append(f"fade=t=out:st={st_out:.4f}:d={fo:.4f}")
    if not filters:
        return f"[{label_in}]null[{label_out}]"
    return f"[{label_in}]{','.join(filters)}[{label_out}]"


def _append_audio_fades(label_in: str, label_out: str, total_duration: float, fade_in: float, fade_out: float) -> str:
    fi, fo = _validate_fade_times(total_duration, fade_in, fade_out)
    filters: list[str] = []
    if fi > 0:
        filters.append(f"afade=t=in:st=0:d={fi:.4f}")
    if fo > 0:
        st_out = max(0.0, total_duration - fo)
        filters.append(f"afade=t=out:st={st_out:.4f}:d={fo:.4f}")
    if not filters:
        return f"[{label_in}]anull[{label_out}]"
    return f"[{label_in}]{','.join(filters)}[{label_out}]"


def _resolve_audio_choice(
    audio: str,
    bg_info: MediaInfo,
    fg_info: MediaInfo,
) -> int | None:
    mode = audio.lower().strip()
    if mode == "none":
        return None
    if mode == "background":
        return 0 if bg_info.has_audio else None
    if mode == "foreground":
        return 1 if fg_info.has_audio else None
    raise ComposerError(f"Неизвестный режим аудио '{audio}'. Допустимые: background, foreground, none.")


def _common_encode_args(output_path: Path, total_duration: float, has_audio: bool, crf: int = 23) -> list[str]:
    args = [
        "-t",
        f"{total_duration:.4f}",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        str(crf),
        "-pix_fmt",
        "yuv420p",
    ]
    if has_audio:
        args.extend(["-c:a", "aac", "-b:a", "128k"])
    else:
        args.append("-an")
    args.extend(["-movflags", "+faststart", str(output_path)])
    return args


def render_overlay(
    background: Path | str,
    foreground: Path | str,
    output: Path | str,
    *,
    scale: float = 0.5,
    width: int | None = None,
    position: str = "center",
    margin: int = 24,
    start: float = 0.0,
    fg_duration: float | None = None,
    duration: float | None = None,
    fade_in: float = 0.0,
    fade_out: float = 0.0,
    fps: float | None = None,
    audio: str = "background",
    crf: int = 23,
) -> MediaInfo:
    """Накладывает передний клип (или изображение) на фоновый ролик."""
    bg_info = probe_media(background)
    fg_info = probe_media(foreground)

    if bg_info.duration <= 0:
        raise ComposerError(f"Не удалось определить длительность фонового видео: {background}")
    if start < 0:
        raise ComposerError("Параметр --start не может быть отрицательным.")
    if fg_duration is not None and fg_duration <= 0:
        raise ComposerError("Параметр --fg-duration должен быть больше 0.")
    if scale <= 0 or scale > 2.0:
        raise ComposerError("Параметр --scale должен находиться в диапазоне (0, 2.0].")

    total_duration = bg_info.duration if duration is None else duration
    if total_duration <= 0:
        raise ComposerError("Итоговая длительность должна быть больше 0.")
    if start >= total_duration:
        raise ComposerError("Параметр --start должен быть меньше итоговой длительности видео.")

    target_fps = fps if fps is not None else bg_info.fps
    if target_fps <= 0:
        raise ComposerError("FPS должен быть больше 0.")

    target_w = ensure_even(width if width is not None else int(round(bg_info.width * scale)), 2)
    x_expr, y_expr = resolve_overlay_position(position, margin)

    out_path = Path(output)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    inputs = ["-i", str(bg_info.path)]
    if fg_info.is_image:
        inputs.extend(["-loop", "1", "-i", str(fg_info.path)])
    else:
        inputs.extend(["-i", str(fg_info.path)])

    fg_chain = [f"scale={target_w}:-2", "setsar=1", "format=rgba"]
    if fg_duration is not None:
        end_time = min(total_duration, start + fg_duration)
    elif fg_info.is_image:
        end_time = total_duration
    else:
        end_time = min(total_duration, start + fg_info.duration) if fg_info.duration > 0 else total_duration

    fg_chain.append(f"setpts=PTS-STARTPTS+{start:.4f}/TB")

    bg_chain = f"[0:v]fps={target_fps:.4f},setsar=1,format=yuv420p[bg]"
    fg_filter = f"[1:v]{','.join(fg_chain)}[fg]"
    enable_expr = f"between(t,{start:.4f},{end_time:.4f})"
    overlay_filter = f"[bg][fg]overlay=x={x_expr}:y={y_expr}:enable='{enable_expr}':eof_action=pass[ov]"
    fade_filter = _append_video_fades("ov", "vout", total_duration, fade_in, fade_out)

    filter_parts = [bg_chain, fg_filter, overlay_filter, fade_filter]

    audio_idx = _resolve_audio_choice(audio, bg_info, fg_info)
    map_args = ["-map", "[vout]"]
    if audio_idx is not None:
        filter_parts.append(_append_audio_fades(f"{audio_idx}:a", "aout", total_duration, fade_in, fade_out))
        map_args.extend(["-map", "[aout]"])

    args = [
        *inputs,
        "-filter_complex",
        ";".join(filter_parts),
        *map_args,
        *_common_encode_args(out_path, total_duration, has_audio=audio_idx is not None, crf=crf),
    ]
    run_ffmpeg(args)
    return probe_media(out_path)


def render_circle_mask(
    background: Path | str,
    foreground: Path | str,
    output: Path | str,
    *,
    scale: float = 0.65,
    diameter: int | None = None,
    feather: float = 2.0,
    position: str = "center",
    margin: int = 24,
    start: float = 0.0,
    fg_duration: float | None = None,
    duration: float | None = None,
    fade_in: float = 0.0,
    fade_out: float = 0.0,
    fps: float | None = None,
    audio: str = "background",
    crf: int = 23,
) -> MediaInfo:
    """Вырезает передний клип (или изображение) по круглой маске и накладывает на фон."""
    bg_info = probe_media(background)
    fg_info = probe_media(foreground)

    if bg_info.duration <= 0:
        raise ComposerError(f"Не удалось определить длительность фонового видео: {background}")
    if start < 0:
        raise ComposerError("Параметр --start не может быть отрицательным.")
    if fg_duration is not None and fg_duration <= 0:
        raise ComposerError("Параметр --fg-duration должен быть больше 0.")
    if scale <= 0 or scale > 1.5:
        raise ComposerError("Параметр --scale должен находиться в диапазоне (0, 1.5].")
    if feather < 0:
        raise ComposerError("Параметр --feather не может быть отрицательным.")

    total_duration = bg_info.duration if duration is None else duration
    if total_duration <= 0:
        raise ComposerError("Итоговая длительность должна быть больше 0.")
    if start >= total_duration:
        raise ComposerError("Параметр --start должен быть меньше итоговой длительности видео.")

    target_fps = fps if fps is not None else bg_info.fps
    if target_fps <= 0:
        raise ComposerError("FPS должен быть больше 0.")

    base_diam = diameter if diameter is not None else int(round(min(bg_info.width, bg_info.height) * scale))
    diam = ensure_even(base_diam, 16)
    x_expr, y_expr = resolve_overlay_position(position, margin)

    out_path = Path(output)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    inputs = ["-i", str(bg_info.path)]
    if fg_info.is_image:
        inputs.extend(["-loop", "1", "-i", str(fg_info.path)])
    else:
        inputs.extend(["-i", str(fg_info.path)])

    radius = diam / 2.0
    if feather > 0:
        half_f = min(feather / 2.0, radius / 2.0)
        inner_r = radius - half_f
        outer_r = radius + half_f
        span = max(outer_r - inner_r, 0.001)
        alpha_expr = (
            f"if(lte(hypot(X-W/2,Y-H/2),{inner_r:.3f}),255,"
            f"if(lte(hypot(X-W/2,Y-H/2),{outer_r:.3f}),"
            f"255*(1-(hypot(X-W/2,Y-H/2)-{inner_r:.3f})/{span:.3f}),0))"
        )
    else:
        alpha_expr = f"if(lte(hypot(X-W/2,Y-H/2),{radius:.3f}),255,0)"

    if fg_duration is not None:
        end_time = min(total_duration, start + fg_duration)
    elif fg_info.is_image:
        end_time = total_duration
    else:
        end_time = min(total_duration, start + fg_info.duration) if fg_info.duration > 0 else total_duration

    bg_filter = f"[0:v]fps={target_fps:.4f},setsar=1,format=yuv420p[bg]"
    fg_filter = (
        f"[1:v]crop='min(iw,ih)':'min(ih,iw)',"
        f"scale={diam}:{diam},setsar=1,format=rgba,"
        f"geq=r='r(X,Y)':g='g(X,Y)':b='b(X,Y)':a='{alpha_expr}',"
        f"setpts=PTS-STARTPTS+{start:.4f}/TB[fg]"
    )
    enable_expr = f"between(t,{start:.4f},{end_time:.4f})"
    overlay_filter = f"[bg][fg]overlay=x={x_expr}:y={y_expr}:enable='{enable_expr}':eof_action=pass[ov]"
    fade_filter = _append_video_fades("ov", "vout", total_duration, fade_in, fade_out)

    filter_parts = [bg_filter, fg_filter, overlay_filter, fade_filter]

    audio_idx = _resolve_audio_choice(audio, bg_info, fg_info)
    map_args = ["-map", "[vout]"]
    if audio_idx is not None:
        filter_parts.append(_append_audio_fades(f"{audio_idx}:a", "aout", total_duration, fade_in, fade_out))
        map_args.extend(["-map", "[aout]"])

    args = [
        *inputs,
        "-filter_complex",
        ";".join(filter_parts),
        *map_args,
        *_common_encode_args(out_path, total_duration, has_audio=audio_idx is not None, crf=crf),
    ]
    run_ffmpeg(args)
    return probe_media(out_path)


def render_fade(
    clips: Sequence[Path | str],
    output: Path | str,
    *,
    transition: str = "crossfade",
    transition_duration: float = 0.5,
    fade_in: float = 0.4,
    fade_out: float = 0.4,
    width: int | None = None,
    height: int | None = None,
    fps: float | None = None,
    crf: int = 23,
) -> MediaInfo:
    """Склеивает один или несколько клипов с плавными переходами (crossfade или через чёрный)."""
    if not clips:
        raise ComposerError("Укажите хотя бы один входной клип для режима fade.")

    mode = transition.lower().strip()
    if mode not in ("crossfade", "black"):
        raise ComposerError(f"Неизвестный тип перехода '{transition}'. Допустимые: crossfade, black.")
    if transition_duration < 0:
        raise ComposerError("Длительность перехода не может быть отрицательной.")

    infos = [probe_media(path) for path in clips]
    for info in infos:
        if info.duration <= 0:
            raise ComposerError(f"Не удалось определить длительность клипа: {info.path}")

    target_w = ensure_even(width if width is not None else infos[0].width, 16)
    target_h = ensure_even(height if height is not None else infos[0].height, 16)
    target_fps = fps if fps is not None else infos[0].fps
    if target_fps <= 0:
        raise ComposerError("FPS должен быть больше 0.")

    if len(infos) > 1 and mode == "crossfade" and transition_duration > 0:
        shortest = min(i.duration for i in infos)
        if transition_duration >= shortest:
            raise ComposerError(
                f"Длительность перехода ({transition_duration:.2f}s) должна быть меньше "
                f"самого короткого клипа ({shortest:.2f}s)."
            )

    out_path = Path(output)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    inputs: list[str] = []
    for info in infos:
        inputs.extend(["-i", str(info.path)])

    any_audio = any(info.has_audio for info in infos)
    filter_parts: list[str] = []

    for idx, info in enumerate(infos):
        v_norm = (
            f"[{idx}:v]scale={target_w}:{target_h}:force_original_aspect_ratio=decrease,"
            f"pad={target_w}:{target_h}:(ow-iw)/2:(oh-ih)/2:color=black,"
            f"fps={target_fps:.4f},setsar=1,format=yuv420p,setpts=PTS-STARTPTS"
        )
        if mode == "black" and len(infos) > 1 and transition_duration > 0:
            half_t = min(transition_duration / 2.0, info.duration / 2.0)
            if idx > 0:
                v_norm += f",fade=t=in:st=0:d={half_t:.4f}"
            if idx < len(infos) - 1:
                st_out = max(0.0, info.duration - half_t)
                v_norm += f",fade=t=out:st={st_out:.4f}:d={half_t:.4f}"
        v_norm += f"[v{idx}]"
        filter_parts.append(v_norm)

        if any_audio:
            if info.has_audio:
                a_norm = (
                    f"[{idx}:a]aformat=sample_rates=44100:channel_layouts=stereo,"
                    f"asetpts=PTS-STARTPTS"
                )
                if mode == "black" and len(infos) > 1 and transition_duration > 0:
                    half_t = min(transition_duration / 2.0, info.duration / 2.0)
                    if idx > 0:
                        a_norm += f",afade=t=in:st=0:d={half_t:.4f}"
                    if idx < len(infos) - 1:
                        st_out = max(0.0, info.duration - half_t)
                        a_norm += f",afade=t=out:st={st_out:.4f}:d={half_t:.4f}"
                a_norm += f"[a{idx}]"
            else:
                a_norm = (
                    f"anullsrc=channel_layout=stereo:sample_rate=44100,"
                    f"atrim=duration={info.duration:.4f},asetpts=PTS-STARTPTS[a{idx}]"
                )
            filter_parts.append(a_norm)

    if len(infos) == 1:
        total_duration = infos[0].duration
        v_joined = "v0"
        a_joined = "a0" if any_audio else None
    elif mode == "crossfade" and transition_duration > 0:
        cur_v = "v0"
        cur_dur = infos[0].duration
        for idx in range(1, len(infos)):
            next_v = f"vx{idx}"
            offset = cur_dur - transition_duration
            filter_parts.append(
                f"[{cur_v}][v{idx}]xfade=transition=fade:duration={transition_duration:.4f}:offset={offset:.4f}[{next_v}]"
            )
            cur_v = next_v
            cur_dur = cur_dur + infos[idx].duration - transition_duration
        total_duration = cur_dur
        v_joined = cur_v

        if any_audio:
            cur_a = "a0"
            for idx in range(1, len(infos)):
                next_a = f"ax{idx}"
                filter_parts.append(
                    f"[{cur_a}][a{idx}]acrossfade=d={transition_duration:.4f}:c1=tri:c2=tri[{next_a}]"
                )
                cur_a = next_a
            a_joined = cur_a
        else:
            a_joined = None
    else:
        total_duration = sum(info.duration for info in infos)
        if any_audio:
            pairs = "".join(f"[v{i}][a{i}]" for i in range(len(infos)))
            filter_parts.append(f"{pairs}concat=n={len(infos)}:v=1:a=1[vc][ac]")
            v_joined = "vc"
            a_joined = "ac"
        else:
            v_labels = "".join(f"[v{i}]" for i in range(len(infos)))
            filter_parts.append(f"{v_labels}concat=n={len(infos)}:v=1:a=0[vc]")
            v_joined = "vc"
            a_joined = None

    filter_parts.append(_append_video_fades(v_joined, "vout", total_duration, fade_in, fade_out))
    map_args = ["-map", "[vout]"]
    if a_joined is not None:
        filter_parts.append(_append_audio_fades(a_joined, "aout", total_duration, fade_in, fade_out))
        map_args.extend(["-map", "[aout]"])

    args = [
        *inputs,
        "-filter_complex",
        ";".join(filter_parts),
        *map_args,
        *_common_encode_args(out_path, total_duration, has_audio=a_joined is not None, crf=crf),
    ]
    run_ffmpeg(args)
    return probe_media(out_path)
