"""Проверка окружения и чтение метаданных медиафайлов через ffprobe."""

from __future__ import annotations

from dataclasses import dataclass
import importlib.util
import json
import shutil
import subprocess
from pathlib import Path
from typing import Any


IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}


class ComposerError(RuntimeError):
    """Базовая ошибка выполнения ffmpeg-clip-composer."""


@dataclass(frozen=True)
class MediaInfo:
    """Сводные метаданные медиафайла."""

    path: Path
    width: int
    height: int
    duration: float
    fps: float
    has_audio: bool
    is_image: bool
    size_bytes: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": str(self.path),
            "width": self.width,
            "height": self.height,
            "duration": round(self.duration, 4),
            "fps": round(self.fps, 4),
            "has_audio": self.has_audio,
            "is_image": self.is_image,
            "size_bytes": self.size_bytes,
        }


def is_image_path(path: Path | str) -> bool:
    """Проверяет, является ли файл статическим изображением по расширению."""
    return Path(path).suffix.lower() in IMAGE_EXTENSIONS


def check_ffmpeg() -> dict[str, Any]:
    """Возвращает сведения о доступности `ffmpeg` и `ffprobe`."""
    ffmpeg_bin = shutil.which("ffmpeg")
    ffprobe_bin = shutil.which("ffprobe")

    def _first_line(binary: str | None) -> str | None:
        if not binary:
            return None
        try:
            proc = subprocess.run(
                [binary, "-version"],
                capture_output=True,
                text=True,
                check=False,
                timeout=10,
            )
            if proc.returncode == 0 and proc.stdout:
                return proc.stdout.splitlines()[0].strip()
        except OSError:
            return None
        return None

    return {
        "ffmpeg_available": ffmpeg_bin is not None,
        "ffmpeg_path": ffmpeg_bin,
        "ffmpeg_version": _first_line(ffmpeg_bin),
        "ffprobe_available": ffprobe_bin is not None,
        "ffprobe_path": ffprobe_bin,
        "ffprobe_version": _first_line(ffprobe_bin),
    }


def check_moviepy() -> dict[str, Any]:
    """Возвращает сведения о доступности опционального пакета `moviepy`."""
    spec = importlib.util.find_spec("moviepy")
    available = spec is not None
    version: str | None = None
    if available:
        try:
            import moviepy  # type: ignore[import-not-found]

            version = getattr(moviepy, "__version__", "unknown")
        except Exception:
            available = False
    return {
        "moviepy_available": available,
        "moviepy_version": version,
    }


def require_binary(name: str) -> str:
    """Возвращает путь к исполняемому файлу или выбрасывает `ComposerError`."""
    path = shutil.which(name)
    if not path:
        raise ComposerError(
            f"Не найдена утилита '{name}'. Установите FFmpeg и убедитесь, что '{name}' доступен в PATH."
        )
    return path


def select_backend(requested: str = "auto") -> str:
    """Выбирает рабочий бэкенд (`ffmpeg` или `moviepy`)."""
    req = requested.lower().strip()
    if req == "ffmpeg":
        require_binary("ffmpeg")
        require_binary("ffprobe")
        return "ffmpeg"
    if req == "moviepy":
        info = check_moviepy()
        if not info["moviepy_available"]:
            raise ComposerError(
                "Бэкенд 'moviepy' запрошен, но пакет moviepy не установлен. "
                "Используйте '--backend ffmpeg' или установите опциональную зависимость: pip install moviepy numpy"
            )
        return "moviepy"
    if req == "auto":
        ff = check_ffmpeg()
        if ff["ffmpeg_available"] and ff["ffprobe_available"]:
            return "ffmpeg"
        if check_moviepy()["moviepy_available"]:
            return "moviepy"
        raise ComposerError("Не найден ни FFmpeg/ffprobe, ни установленный пакет moviepy.")
    raise ComposerError(f"Неизвестный бэкенд '{requested}'. Допустимые значения: auto, ffmpeg, moviepy.")


def _parse_rate(rate_str: str | None) -> float:
    if not rate_str or rate_str == "0/0":
        return 0.0
    if "/" in rate_str:
        num_s, den_s = rate_str.split("/", 1)
        try:
            num = float(num_s)
            den = float(den_s)
            return num / den if den != 0 else 0.0
        except ValueError:
            return 0.0
    try:
        return float(rate_str)
    except ValueError:
        return 0.0


def probe_media(path: Path | str) -> MediaInfo:
    """Считывает метаданные медиафайла через `ffprobe`."""
    media_path = Path(path)
    if not media_path.is_file():
        raise ComposerError(f"Файл не найден: {media_path}")

    ffprobe = require_binary("ffprobe")
    proc = subprocess.run(
        [
            ffprobe,
            "-v",
            "error",
            "-show_entries",
            "format=duration,size:stream=codec_type,width,height,avg_frame_rate,r_frame_rate,duration",
            "-of",
            "json",
            str(media_path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise ComposerError(f"ffprobe не смог прочитать файл '{media_path}': {proc.stderr.strip()}")

    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise ComposerError(f"Некорректный JSON-вывод ffprobe для '{media_path}': {exc}") from exc

    streams = payload.get("streams", [])
    fmt = payload.get("format", {})

    video_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    if video_stream is None:
        raise ComposerError(f"В файле '{media_path}' отсутствует видеопоток.")

    has_audio = any(s.get("codec_type") == "audio" for s in streams)
    width = int(video_stream.get("width") or 0)
    height = int(video_stream.get("height") or 0)

    fps = _parse_rate(video_stream.get("avg_frame_rate")) or _parse_rate(video_stream.get("r_frame_rate"))
    if fps <= 0.0:
        fps = 30.0

    is_image = is_image_path(media_path)
    raw_duration = video_stream.get("duration") or fmt.get("duration")
    try:
        duration = float(raw_duration) if raw_duration not in (None, "N/A") else 0.0
    except (TypeError, ValueError):
        duration = 0.0

    size_bytes = media_path.stat().st_size

    return MediaInfo(
        path=media_path,
        width=width,
        height=height,
        duration=duration,
        fps=fps,
        has_audio=has_audio,
        is_image=is_image,
        size_bytes=size_bytes,
    )


def ensure_even(value: int, minimum: int = 2) -> int:
    """Приводит целочисленный размер к чётному значению (требование `yuv420p`/`libx264`)."""
    rounded = max(minimum, int(round(value)))
    if rounded % 2 != 0:
        rounded += 1
    return rounded


def run_ffmpeg(args: list[str]) -> None:
    """Запускает ffmpeg с проверкой кода возврата и информативной ошибкой."""
    ffmpeg = require_binary("ffmpeg")
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", *args]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        stderr = proc.stderr.strip() or "неизвестная ошибка ffmpeg"
        raise ComposerError(f"Ошибка ffmpeg (код {proc.returncode}): {stderr}")
