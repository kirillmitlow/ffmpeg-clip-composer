"""Интеграционные и модульные тесты ffmpeg-clip-composer."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from ffmpeg_clip_composer import (
    __version__,
    check_ffmpeg,
    generate_clip,
    probe_media,
    render_circle_mask,
    render_fade,
    render_overlay,
)
from ffmpeg_clip_composer.cli import main as cli_main
from ffmpeg_clip_composer.ffmpeg_backend import resolve_overlay_position
from ffmpeg_clip_composer.media import ComposerError, select_backend


def _sample_rgb_pixel(video_path: Path, x: int, y: int, at_sec: float = 0.5) -> tuple[int, int, int]:
    """Считывает RGB-пиксель из кадра видео через ffmpeg."""
    proc = subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-ss",
            f"{at_sec:.3f}",
            "-i",
            str(video_path),
            "-frames:v",
            "1",
            "-vf",
            f"format=rgb24,crop=1:1:{x}:{y}",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "pipe:1",
        ],
        capture_output=True,
        check=True,
    )
    assert len(proc.stdout) == 3, f"Ожидалось 3 байта RGB, получено {len(proc.stdout)}"
    return proc.stdout[0], proc.stdout[1], proc.stdout[2]


def _make_solid_png(path: Path, width: int, height: int, color: str) -> Path:
    subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"color=c={color}:s={width}x{height}",
            "-frames:v",
            "1",
            str(path),
        ],
        check=True,
    )
    return path


def test_environment_has_ffmpeg():
    info = check_ffmpeg()
    assert info["ffmpeg_available"] is True
    assert info["ffprobe_available"] is True
    assert select_backend("auto") == "ffmpeg"


def test_resolve_overlay_position():
    assert resolve_overlay_position("center") == ("(W-w)/2", "(H-h)/2")
    assert resolve_overlay_position("top-left", margin=12) == ("12", "12")
    assert resolve_overlay_position("bottom-right", margin=16) == ("W-w-16", "H-h-16")
    assert resolve_overlay_position("30:45") == ("30", "45")
    with pytest.raises(ComposerError):
        resolve_overlay_position("nowhere")
    with pytest.raises(ComposerError):
        resolve_overlay_position("abc:def")


def test_synth_and_overlay_mode(tmp_path: Path):
    bg = tmp_path / "bg.mp4"
    fg = tmp_path / "fg.mp4"
    out = tmp_path / "overlay.mp4"

    bg_info = generate_clip(bg, duration=2.0, width=320, height=180, fps=20, color="#0000ff", with_audio=True)
    fg_info = generate_clip(fg, duration=1.5, width=160, height=90, fps=20, color="#ff0000")

    assert bg_info.has_audio is True
    assert fg_info.has_audio is False
    assert abs(bg_info.duration - 2.0) < 0.15

    res = render_overlay(
        bg,
        fg,
        out,
        scale=0.5,
        position="center",
        start=0.25,
        fg_duration=1.25,
        fade_in=0.2,
        fade_out=0.2,
        audio="background",
    )

    assert out.is_file()
    assert res.size_bytes > 0
    assert res.width == 320
    assert res.height == 180
    assert res.has_audio is True
    assert abs(res.duration - 2.0) < 0.15

    # В центре на t=0.8 виден красный передний клип, в углу — синий фон
    center_rgb = _sample_rgb_pixel(out, 160, 90, at_sec=0.8)
    corner_rgb = _sample_rgb_pixel(out, 10, 10, at_sec=0.8)
    assert center_rgb[0] > 180 and center_rgb[2] < 80
    assert corner_rgb[2] > 180 and corner_rgb[0] < 80


def test_overlay_with_image_and_no_audio(tmp_path: Path):
    bg = tmp_path / "bg.mp4"
    img = _make_solid_png(tmp_path / "card.png", 120, 120, "#00ff00")
    out = tmp_path / "overlay_img.mp4"

    generate_clip(bg, duration=1.5, width=320, height=180, fps=20, color="#111111", with_audio=False)
    res = render_overlay(bg, img, out, width=80, position="top-left", margin=10, audio="none")

    assert out.is_file()
    assert res.size_bytes > 0
    assert res.width == 320
    assert res.height == 180
    assert res.has_audio is False
    assert abs(res.duration - 1.5) < 0.15

    # Верхний левый угол внутри вставки должен быть зелёным
    inside_rgb = _sample_rgb_pixel(out, 40, 40, at_sec=0.5)
    outside_rgb = _sample_rgb_pixel(out, 280, 150, at_sec=0.5)
    assert inside_rgb[1] > 180 and inside_rgb[0] < 80
    assert outside_rgb[1] < 80


def test_circle_mask_mode(tmp_path: Path):
    bg = tmp_path / "bg.mp4"
    fg = tmp_path / "fg.mp4"
    out = tmp_path / "circle.mp4"

    generate_clip(bg, duration=1.8, width=320, height=240, fps=20, color="#0000ff", with_audio=True)
    generate_clip(fg, duration=1.8, width=200, height=200, fps=20, color="#00ff00")

    res = render_circle_mask(
        bg,
        fg,
        out,
        diameter=160,
        feather=2.0,
        position="center",
        fade_in=0.1,
        fade_out=0.1,
        audio="background",
    )

    assert out.is_file()
    assert res.size_bytes > 0
    assert res.width == 320
    assert res.height == 240
    assert res.has_audio is True
    assert abs(res.duration - 1.8) < 0.15

    # Квадрат маски занимает x=[80..240], y=[40..200], центр=(160,120), радиус=80.
    # Точка (160, 120) — внутри круга (зелёная), угол квадрата (86, 46) — вне круга (синий фон)!
    center_rgb = _sample_rgb_pixel(out, 160, 120, at_sec=0.9)
    mask_corner_rgb = _sample_rgb_pixel(out, 86, 46, at_sec=0.9)
    assert center_rgb[1] > 180 and center_rgb[2] < 80
    assert mask_corner_rgb[2] > 180 and mask_corner_rgb[1] < 80


def test_fade_crossfade_mixed_audio_and_sizes(tmp_path: Path):
    c1 = tmp_path / "c1.mp4"
    c2 = tmp_path / "c2.mp4"
    c3 = tmp_path / "c3.mp4"
    out = tmp_path / "fade_cross.mp4"

    generate_clip(c1, duration=1.5, width=320, height=180, fps=24, color="#ff0000", with_audio=True, audio_freq=440)
    generate_clip(c2, duration=1.5, width=240, height=240, fps=20, color="#00ff00", with_audio=False)
    generate_clip(c3, duration=1.5, width=320, height=180, fps=24, color="#0000ff", with_audio=True, audio_freq=660)

    res = render_fade(
        [c1, c2, c3],
        out,
        transition="crossfade",
        transition_duration=0.5,
        fade_in=0.2,
        fade_out=0.2,
    )

    assert out.is_file()
    assert res.size_bytes > 0
    assert res.width == 320
    assert res.height == 180
    assert res.has_audio is True
    # 1.5 + 1.5 + 1.5 - 2 * 0.5 = 3.5s
    assert abs(res.duration - 3.5) < 0.2


def test_fade_black_transition(tmp_path: Path):
    c1 = tmp_path / "a.mp4"
    c2 = tmp_path / "b.mp4"
    out = tmp_path / "fade_black.mp4"

    generate_clip(c1, duration=1.2, width=320, height=180, fps=20, color="#ff8800")
    generate_clip(c2, duration=1.2, width=320, height=180, fps=20, color="#0088ff")

    res = render_fade(
        [c1, c2],
        out,
        transition="black",
        transition_duration=0.4,
        fade_in=0.1,
        fade_out=0.1,
    )

    assert out.is_file()
    assert res.size_bytes > 0
    assert res.has_audio is False
    # 1.2 + 1.2 = 2.4s
    assert abs(res.duration - 2.4) < 0.2


def test_cli_end_to_end_json(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    bg = tmp_path / "bg.mp4"
    fg = tmp_path / "fg.mp4"
    ov = tmp_path / "ov.mp4"
    cm = tmp_path / "cm.mp4"
    fd = tmp_path / "fd.mp4"

    assert cli_main(["doctor", "--json"]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["version"] == __version__
    assert doc["default_backend"] == "ffmpeg"

    assert cli_main(["synth", "-o", str(bg), "--duration", "1.5", "--width", "320", "--height", "180", "--pattern", "smptebars", "--json"]) == 0
    capsys.readouterr()

    assert cli_main(["synth", "-o", str(fg), "--duration", "1.5", "--width", "180", "--height", "180", "--pattern", "testsrc", "--json"]) == 0
    capsys.readouterr()

    assert cli_main(["overlay", "-b", str(bg), "-f", str(fg), "-o", str(ov), "--scale", "0.4", "--position", "bottom-right", "--json"]) == 0
    ov_data = json.loads(capsys.readouterr().out)
    assert ov_data["mode"] == "overlay"
    assert ov_data["size_bytes"] > 0

    assert cli_main(["circle-mask", "-b", str(bg), "-f", str(fg), "-o", str(cm), "--scale", "0.6", "--json"]) == 0
    cm_data = json.loads(capsys.readouterr().out)
    assert cm_data["mode"] == "circle-mask"
    assert cm_data["size_bytes"] > 0

    assert cli_main(["fade", "-i", str(ov), str(cm), "-o", str(fd), "--transition-duration", "0.4", "--json"]) == 0
    fd_data = json.loads(capsys.readouterr().out)
    assert fd_data["mode"] == "fade"
    assert fd_data["size_bytes"] > 0
    assert abs(fd_data["duration"] - 2.6) < 0.25

    probed = probe_media(fd)
    assert probed.width == 320 and probed.height == 180


def test_error_handling(tmp_path: Path):
    c1 = tmp_path / "short1.mp4"
    c2 = tmp_path / "short2.mp4"
    generate_clip(c1, duration=0.8, width=160, height=120, fps=20)
    generate_clip(c2, duration=0.8, width=160, height=120, fps=20)

    with pytest.raises(ComposerError):
        render_fade([c1, c2], tmp_path / "bad.mp4", transition="crossfade", transition_duration=1.0)

    with pytest.raises(ComposerError):
        render_overlay(tmp_path / "missing.mp4", c1, tmp_path / "bad2.mp4")

    with pytest.raises(ComposerError):
        select_backend("unknown")
