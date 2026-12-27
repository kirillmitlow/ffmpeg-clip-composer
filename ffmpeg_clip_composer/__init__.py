"""ffmpeg-clip-composer — локальный CLI-инструмент для сборки коротких видеороликов."""

from .media import MediaInfo, check_ffmpeg, check_moviepy, probe_media, select_backend
from .ffmpeg_backend import render_circle_mask, render_fade, render_overlay
from .synth import generate_clip

__all__ = [
    "__version__",
    "MediaInfo",
    "check_ffmpeg",
    "check_moviepy",
    "probe_media",
    "select_backend",
    "render_overlay",
    "render_circle_mask",
    "render_fade",
    "generate_clip",
]

__version__ = "1.0.0"
