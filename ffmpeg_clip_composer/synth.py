"""Генератор синтетических тестовых видеоклипов через FFmpeg."""

from __future__ import annotations

from pathlib import Path

from .media import ComposerError, MediaInfo, ensure_even, probe_media, run_ffmpeg


VALID_PATTERNS = ("solid", "testsrc", "smptebars")


def generate_clip(
    output: Path | str,
    *,
    duration: float = 2.0,
    width: int = 640,
    height: int = 360,
    fps: int = 24,
    color: str = "#2563eb",
    pattern: str = "solid",
    with_audio: bool = False,
    audio_freq: int = 440,
) -> MediaInfo:
    """Создаёт короткий синтетический MP4-ролик заданной длительности и размера."""
    if duration <= 0:
        raise ComposerError("Длительность клипа должна быть больше 0.")
    if width < 16 or height < 16:
        raise ComposerError("Ширина и высота клипа должны быть не менее 16 пикселей.")
    if fps <= 0:
        raise ComposerError("FPS должен быть больше 0.")
    if pattern not in VALID_PATTERNS:
        raise ComposerError(f"Неизвестный шаблон '{pattern}'. Допустимые: {', '.join(VALID_PATTERNS)}.")

    w = ensure_even(width, 16)
    h = ensure_even(height, 16)
    out_path = Path(output)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    if pattern == "solid":
        video_src = f"color=c={color}:s={w}x{h}:r={fps}:d={duration:.4f}"
    elif pattern == "testsrc":
        video_src = f"testsrc=size={w}x{h}:rate={fps}:duration={duration:.4f}"
    else:
        video_src = f"smptebars=size={w}x{h}:rate={fps}:duration={duration:.4f}"

    args = ["-f", "lavfi", "-i", video_src]
    if with_audio:
        args.extend([
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency={audio_freq}:sample_rate=44100:duration={duration:.4f}",
        ])

    args.extend(["-t", f"{duration:.4f}", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "23", "-pix_fmt", "yuv420p"])
    if with_audio:
        args.extend(["-c:a", "aac", "-b:a", "128k", "-shortest"])
    else:
        args.append("-an")

    args.extend(["-movflags", "+faststart", str(out_path)])
    run_ffmpeg(args)
    return probe_media(out_path)
