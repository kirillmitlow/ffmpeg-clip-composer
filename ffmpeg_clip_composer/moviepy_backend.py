"""Опциональный MoviePy-бэкенд (используется только если установлены moviepy и numpy)."""

from __future__ import annotations

from pathlib import Path
from typing import Sequence

from .media import ComposerError, MediaInfo, ensure_even, is_image_path, probe_media


def _import_moviepy():
    try:
        import numpy as np  # type: ignore[import-not-found]
        from moviepy import (  # type: ignore[import-not-found]
            CompositeVideoClip,
            ImageClip,
            VideoFileClip,
            concatenate_videoclips,
            vfx,
        )
    except ImportError as exc:
        raise ComposerError(
            "Опциональный бэкенд 'moviepy' недоступен: установите пакеты moviepy и numpy."
        ) from exc
    return np, CompositeVideoClip, ImageClip, VideoFileClip, concatenate_videoclips, vfx


def _make_circle_mask_array(np, width: int, height: int):
    """Векторизованная круглая маска (идея из fermvideo без медленных Python-циклов)."""
    yy, xx = np.ogrid[:height, :width]
    cx, cy = width / 2.0, height / 2.0
    radius = min(cx, cy)
    dist_sq = (xx - cx) ** 2 + (yy - cy) ** 2
    return (dist_sq <= radius**2).astype("float32")


def _position_to_moviepy(position: str, margin: int):
    pos = position.strip().lower()
    mapping = {
        "center": ("center", "center"),
        "top-left": (margin, margin),
        "top-right": lambda t: ("right", "top"),
        "bottom-left": (margin, "bottom"),
        "bottom-right": ("right", "bottom"),
        "top-center": ("center", margin),
        "bottom-center": ("center", "bottom"),
        "left-center": (margin, "center"),
        "right-center": ("right", "center"),
    }
    if pos in mapping:
        return mapping[pos]
    if ":" in pos:
        raw_x, raw_y = pos.split(":", 1)
        return (int(raw_x.strip()), int(raw_y.strip()))
    raise ComposerError(f"Неизвестная позиция для moviepy-бэкенда: '{position}'.")


def _load_fg_clip(ImageClip, VideoFileClip, path: Path, total_duration: float):
    if is_image_path(path):
        return ImageClip(str(path)).with_duration(total_duration)
    return VideoFileClip(str(path))


def render_overlay_moviepy(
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
) -> MediaInfo:
    _, CompositeVideoClip, ImageClip, VideoFileClip, _, vfx = _import_moviepy()
    bg_path = Path(background)
    fg_path = Path(foreground)
    out_path = Path(output)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    bg = VideoFileClip(str(bg_path))
    total_duration = bg.duration if duration is None else min(duration, bg.duration)
    bg = bg.subclipped(0, total_duration)

    fg = _load_fg_clip(ImageClip, VideoFileClip, fg_path, total_duration)
    target_w = ensure_even(width if width is not None else int(round(bg.w * scale)), 2)
    fg = fg.resized(width=target_w)
    if fg_duration is not None:
        fg = fg.with_duration(min(fg_duration, max(0.0, total_duration - start)))
    fg = fg.with_start(start).with_position(_position_to_moviepy(position, margin))

    comp = CompositeVideoClip([bg, fg], size=bg.size).with_duration(total_duration)
    effects = []
    if fade_in > 0:
        effects.append(vfx.FadeIn(min(fade_in, total_duration)))
    if fade_out > 0:
        effects.append(vfx.FadeOut(min(fade_out, total_duration)))
    if effects:
        comp = comp.with_effects(effects)

    if audio == "none":
        comp = comp.without_audio()
    elif audio == "foreground":
        comp = comp.with_audio(fg.audio) if fg.audio is not None else comp.without_audio()

    try:
        comp.write_videofile(
            str(out_path),
            fps=fps or bg.fps or 24,
            codec="libx264",
            audio_codec="aac",
            logger=None,
        )
    finally:
        comp.close()
        fg.close()
        bg.close()

    return probe_media(out_path)


def render_circle_mask_moviepy(
    background: Path | str,
    foreground: Path | str,
    output: Path | str,
    *,
    scale: float = 0.65,
    diameter: int | None = None,
    position: str = "center",
    margin: int = 24,
    start: float = 0.0,
    fg_duration: float | None = None,
    duration: float | None = None,
    fade_in: float = 0.0,
    fade_out: float = 0.0,
    fps: float | None = None,
    audio: str = "background",
) -> MediaInfo:
    np, CompositeVideoClip, ImageClip, VideoFileClip, _, vfx = _import_moviepy()
    bg_path = Path(background)
    fg_path = Path(foreground)
    out_path = Path(output)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    bg = VideoFileClip(str(bg_path))
    total_duration = bg.duration if duration is None else min(duration, bg.duration)
    bg = bg.subclipped(0, total_duration)

    fg = _load_fg_clip(ImageClip, VideoFileClip, fg_path, total_duration)
    side = min(fg.w, fg.h)
    fg = fg.cropped(x_center=fg.w / 2, y_center=fg.h / 2, width=side, height=side)
    diam = ensure_even(diameter if diameter is not None else int(round(min(bg.w, bg.h) * scale)), 16)
    fg = fg.resized((diam, diam))
    if fg_duration is not None:
        fg = fg.with_duration(min(fg_duration, max(0.0, total_duration - start)))

    mask_arr = _make_circle_mask_array(np, diam, diam)
    mask_clip = ImageClip(mask_arr, is_mask=True).with_duration(fg.duration)
    fg = fg.with_mask(mask_clip).with_start(start).with_position(_position_to_moviepy(position, margin))

    comp = CompositeVideoClip([bg, fg], size=bg.size).with_duration(total_duration)
    effects = []
    if fade_in > 0:
        effects.append(vfx.FadeIn(min(fade_in, total_duration)))
    if fade_out > 0:
        effects.append(vfx.FadeOut(min(fade_out, total_duration)))
    if effects:
        comp = comp.with_effects(effects)

    if audio == "none":
        comp = comp.without_audio()
    elif audio == "foreground":
        comp = comp.with_audio(fg.audio) if fg.audio is not None else comp.without_audio()

    try:
        comp.write_videofile(
            str(out_path),
            fps=fps or bg.fps or 24,
            codec="libx264",
            audio_codec="aac",
            logger=None,
        )
    finally:
        comp.close()
        mask_clip.close()
        fg.close()
        bg.close()

    return probe_media(out_path)


def render_fade_moviepy(
    clips: Sequence[Path | str],
    output: Path | str,
    *,
    transition_duration: float = 0.5,
    fade_in: float = 0.4,
    fade_out: float = 0.4,
    fps: float | None = None,
) -> MediaInfo:
    _, _, _, VideoFileClip, concatenate_videoclips, vfx = _import_moviepy()
    if not clips:
        raise ComposerError("Укажите хотя бы один входной клип.")

    out_path = Path(output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    loaded = [VideoFileClip(str(p)) for p in clips]
    try:
        if transition_duration > 0 and len(loaded) > 1:
            prepared = [loaded[0]]
            for clip in loaded[1:]:
                prepared.append(clip.with_effects([vfx.CrossFadeIn(transition_duration)]))
            final = concatenate_videoclips(prepared, padding=-transition_duration, method="compose")
        else:
            final = concatenate_videoclips(loaded, method="compose")

        effects = []
        if fade_in > 0:
            effects.append(vfx.FadeIn(min(fade_in, final.duration)))
        if fade_out > 0:
            effects.append(vfx.FadeOut(min(fade_out, final.duration)))
        if effects:
            final = final.with_effects(effects)

        final.write_videofile(
            str(out_path),
            fps=fps or loaded[0].fps or 24,
            codec="libx264",
            audio_codec="aac",
            logger=None,
        )
        final.close()
    finally:
        for clip in loaded:
            clip.close()

    return probe_media(out_path)
