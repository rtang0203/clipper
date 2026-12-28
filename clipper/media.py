"""FFmpeg / FFprobe helpers for trimming and editor-friendly normalization."""

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from clipper.timestamps import TimeRange


class MediaError(RuntimeError):
    """Raised when ffmpeg or ffprobe fails or is unavailable."""


@dataclass(frozen=True)
class MediaInfo:
    """Summary metadata extracted from a media file via ffprobe."""

    duration: float | None
    width: int | None
    height: int | None
    fps: float | None
    video_codec: str | None
    audio_codec: str | None


def require_ffmpeg() -> tuple[str, str]:
    """Return paths to ffmpeg and ffprobe, raising MediaError if missing."""
    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    missing = [name for name, path in (("ffmpeg", ffmpeg), ("ffprobe", ffprobe)) if not path]
    if missing:
        raise MediaError(
            f"Missing required tool(s): {', '.join(missing)}. Install with: brew install ffmpeg"
        )
    assert ffmpeg is not None and ffprobe is not None
    return ffmpeg, ffprobe


def probe_media(path: Path) -> MediaInfo:
    """Inspect a media file with ffprobe."""
    _, ffprobe = require_ffmpeg()
    cmd = [
        ffprobe,
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise MediaError(f"ffprobe failed for {path}: {proc.stderr.strip()}")

    data = json.loads(proc.stdout)
    streams = data.get("streams", [])
    fmt = data.get("format", {})

    duration: float | None = None
    if "duration" in fmt:
        try:
            duration = float(fmt["duration"])
        except (TypeError, ValueError):
            duration = None

    video_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)

    width = int(video_stream["width"]) if video_stream and video_stream.get("width") else None
    height = int(video_stream["height"]) if video_stream and video_stream.get("height") else None
    fps = _parse_rate(video_stream.get("avg_frame_rate") or video_stream.get("r_frame_rate")) if video_stream else None

    return MediaInfo(
        duration=duration,
        width=width,
        height=height,
        fps=fps,
        video_codec=video_stream.get("codec_name") if video_stream else None,
        audio_codec=audio_stream.get("codec_name") if audio_stream else None,
    )


def build_ffmpeg_command(
    ffmpeg: str,
    src: Path,
    dst: Path,
    *,
    time_range: TimeRange | None = None,
    fps: float | None = None,
    raw: bool = False,
    audio_only: bool = False,
) -> list[str]:
    """Construct the ffmpeg command for trimming and/or normalizing a clip."""
    cmd: list[str] = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y"]

    if time_range is not None and raw:
        # Input seeking for fast stream copy.
        cmd.extend(["-ss", f"{time_range.start:.3f}"])
        if time_range.end is not None:
            cmd.extend(["-to", f"{time_range.end:.3f}"])
        cmd.extend(["-i", str(src)])
    else:
        # Place -ss after -i (or combine fast seek + accurate trim) for frame-accurate re-encoding.
        if time_range is not None and time_range.start > 0:
            cmd.extend(["-ss", f"{time_range.start:.3f}"])
        cmd.extend(["-i", str(src)])
        if time_range is not None and time_range.duration is not None:
            cmd.extend(["-t", f"{time_range.duration:.3f}"])

    if audio_only:
        cmd.extend(
            [
                "-vn",
                "-c:a",
                "pcm_s16le",
                "-ar",
                "48000",
                "-ac",
                "2",
                str(dst),
            ]
        )
        return cmd

    if raw:
        cmd.extend(["-c", "copy", "-avoid_negative_ts", "make_zero", str(dst)])
        return cmd

    # Editor-friendly constant-frame-rate H.264 + 48kHz AAC MP4.
    cmd.extend(
        [
            "-map",
            "0:v:0",
            "-map",
            "0:a:0?",
            # Convert full-range sources, which would otherwise come out as yuvj420p.
            "-vf",
            "scale=out_range=tv",
            "-c:v",
            "libx264",
            "-crf",
            "18",
            "-preset",
            "fast",
            "-pix_fmt",
            "yuv420p",
            "-fps_mode",
            "cfr",
        ]
    )
    if fps is not None:
        cmd.extend(["-r", f"{fps:g}"])

    cmd.extend(
        [
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-ar",
            "48000",
            "-movflags",
            "+faststart",
            str(dst),
        ]
    )
    return cmd


def process_clip(
    src: Path,
    dst: Path,
    *,
    time_range: TimeRange | None = None,
    fps: float | None = None,
    raw: bool = False,
    audio_only: bool = False,
) -> Path:
    """Trim and/or transcode `src` into `dst`."""
    ffmpeg, _ = require_ffmpeg()
    dst.parent.mkdir(parents=True, exist_ok=True)

    if raw and time_range is None and not audio_only:
        shutil.copy2(src, dst)
        return dst

    cmd = build_ffmpeg_command(
        ffmpeg,
        src,
        dst,
        time_range=time_range,
        fps=fps,
        raw=raw,
        audio_only=audio_only,
    )
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise MediaError(f"ffmpeg failed: {proc.stderr.strip()}")
    return dst


def _parse_rate(raw: str | None) -> float | None:
    if not raw or raw in {"0/0", "N/A"}:
        return None
    if "/" in raw:
        num_s, den_s = raw.split("/", 1)
        try:
            num, den = float(num_s), float(den_s)
        except ValueError:
            return None
        return round(num / den, 3) if den else None
    try:
        return round(float(raw), 3)
    except ValueError:
        return None
